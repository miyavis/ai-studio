"""Synthetic director source; mocked native Comfy graph and real FFmpeg validation."""
from __future__ import annotations

from contextlib import redirect_stdout
from copy import deepcopy
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from ai_studio.core.asset_tasks.ledger import storage
from ai_studio.core.media.utils import ffmpeg_bin, ffprobe_bin
from ai_studio.core.postprocess import media
from ai_studio.core.production.pipeline import _bytes, _sha
from ai_studio.core.video_sr import preflight, prepare, import_candidate
from ai_studio.core.video_sr import graph


def combo(*options):
    return [list(options)]


def dynamic(options):
    return [graph.DYNAMIC, {"options": [{"key": key, "inputs": val} for key,val in options.items()]}]


def caps(files=()):
    """Synthetic /object_info mirrors the documented required node contracts."""
    outputs={"1":["VIDEO"],"2":["IMAGE","AUDIO","FLOAT"],"3":["IMAGE"],"4":["IMAGE"],
             "5":["VAE"],"6":["MODEL"],"7":["LATENT"],"8":["LATENT","INT"],
             "9":["CONDITIONING","CONDITIONING"],"10":["LATENT"],"11":["LATENT"],
             "12":["IMAGE"],"13":["IMAGE"],"15":["VIDEO"],"14":["VIDEO"]}
    g=graph.native_graph({"plan_id":"a"*64,"size":[640,512],"seed":42})
    result={}
    for ident,node in g.items():
        fields={}
        cls=node["class_type"]
        for key,value in node["inputs"].items():
            if isinstance(value,list):
                fields[key]=[outputs[value[0]][value[1]]]
            elif type(value) is int:
                fields[key]=["INT",{"min":0,"max":100000}]
            elif type(value) is float:
                fields[key]=["FLOAT",{"min":0,"max":100}]
            elif isinstance(value,str):
                fields[key]=["STRING"] if key=="filename_prefix" else combo(value)
        result[cls]={"input":{"required":fields,"optional":{}},"output":outputs[ident],
                     "output_node":ident==graph.SINK}
    result["SeedVR2TemporalChunk"]["output_is_list"]=[True,False]
    result["SeedVR2TemporalMerge"]["is_input_list"]=True
    result["LoadVideo"]["input"]["required"]["file"]=["COMBO",{"options":list(files)}]
    chunk=result["SeedVR2TemporalChunk"]["input"]["required"]
    del chunk["chunking_mode.frames_per_chunk"]
    chunk["chunking_mode"]=dynamic({"auto":{},"manual":{"required":{"frames_per_chunk":["INT",{"min":1,"max":16384}]}}})
    sink=result["SaveVideo"]["input"]["required"]
    for key in list(sink):
        if key.startswith("format."):
            del sink[key]
    encoding=dynamic({"auto":{},"re-encode":{"required":{"crf":["FLOAT",{"min":0,"max":51}]}}})
    codec=dynamic({"h264":{"required":{"encoding":encoding}},"auto":{}})
    sink["format"]=dynamic({"mp4":{"required":{"codec":codec}}})
    return result


class FakeAPI:
    identity="http://127.0.0.1:8188"
    def __init__(self, root):
        self.inputs=root/"in";self.outputs=root/"out"
        self.inputs.mkdir(); self.outputs.mkdir()
        self.records={}
    def paths(self):
        return self.inputs,self.outputs
    def capabilities(self):
        return caps([p.name for p in self.inputs.iterdir()])
    def history(self, prompt_id):
        return {prompt_id:self.records[prompt_id]} if prompt_id in self.records else {}


class SeedVR2GraphTests(unittest.TestCase):
    def test_real_native_model_chunking_and_single_silent_sink(self):
        g=graph.native_graph({"plan_id":"a"*64,"size":[640,512],"seed":42})
        result=graph.check_capabilities(g,caps())
        self.assertEqual(13,result["manual_chunk_pixel_frames"])
        self.assertNotIn("audio",g["15"]["inputs"])
        self.assertEqual(["8",1],g["11"]["inputs"]["temporal_overlap"])
        self.assertEqual(["8",0],g["9"]["inputs"]["vae_conditioning"])
        self.assertFalse(result["input_verified"])
        with self.assertRaises(ValueError):
            graph.check_capabilities(g,caps(),input_staged=True)
        invalid=caps()
        invalid["UNETLoader"]["input"]["required"]["unet_name"]=combo("unknown")
        with self.assertRaises(ValueError):
            graph.check_capabilities(g,invalid)
        invalid=caps()
        invalid["SeedVR2TemporalChunk"]["input"]["required"]["chunking_mode"]=combo("manual")
        with self.assertRaises(ValueError):
            graph.check_capabilities(g,invalid)


@unittest.skipUnless(ffmpeg_bin() and ffprobe_bin(),"真实 FFmpeg / ffprobe required")
class SeedVR2ImportTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.api=FakeAPI(self.root)
        self.size=[320,256]
        source=self.root/"output/master.mp4"
        source.parent.mkdir()
        media.ff(["-f","lavfi","-i","testsrc2=size=320x256:rate=24:duration=4",
                  "-f","lavfi","-i","anullsrc=channel_layout=stereo:sample_rate=48000",
                  "-t","4","-map","0:v:0","-map","1:a:0","-c:v","libx264","-threads","2",
                  "-pix_fmt","yuv420p","-video_track_timescale","60000","-c:a","aac",source],timeout=30)
        self.source=source
        self.source_digest=_sha(source.read_bytes())
        body={"director_phase":"video","status":"ready","shots":[{"shot_id":1,
              "route":{"media_type":"video","timing":{"fps":24,"start_frame":0,"end_frame":96}}}]}
        pid=_sha(_bytes(body))
        plan={**body,"plan_id":pid}; page=b"<html>synthetic review</html>"
        review=f"output/production/reviews/{pid}"
        storage.publish(self.root,review+"/plan.json",_bytes(plan))
        storage.publish(self.root,review+"/index.html",page)
        storage.publish(self.root,review+"/approval.json",_bytes({"plan_id":pid,"page_sha256":_sha(page),
            "plan_sha256":_sha(_bytes(plan)),"decision":"explicit-human-approval"}))
        export={"production_plan_id":pid,"selection":[{"shot_id":1,"attempt_id":"2"*32,
                 "artifact":{"sha256":"3"*64,"kind":"video"}}],"destination":"output/master.mp4",
                 "decision":"explicit-human-video-selection","size":self.size,"frames":96,"fps":24,"soundtrack":None}
        self.ident=_sha(_bytes(export))
        storage.publish(self.root,f"output/production/director/exports/{self.ident}/export.json",
                        _bytes({**export,"sha256":self.source_digest,"sidecars":{}}))

    def ready(self, *, offset=0, frames=None, sar=None):
        args=(self.root,self.ident,1,640,512)
        plan=preflight(*args,offset=offset,frames=frames,client=self.api)
        self.assertFalse((self.root/"output/video_sr").exists())
        stage=prepare(*args,plan["plan_id"],offset=offset,frames=frames,client=self.api)
        g=json.loads((self.root/stage["graph_path"]).read_bytes())
        source=self.api.inputs/stage["input_file"]
        filename=g[graph.SINK]["inputs"]["filename_prefix"]+"_00001_.mp4"
        dest=self.api.outputs/filename
        filt="scale=640:512" + (f",setsar={sar}" if sar is not None else "")
        media.ff([*media.movie_input(source),"-map","0:v:0","-an","-vf",filt,
                  "-c:v","libx264","-pix_fmt","yuv420p","-threads",2,
                  "-video_track_timescale",60000,dest],timeout=30)
        self.api.records["job1"]={"status":{"completed":True,"status_str":"success"},
            "prompt":[1,"job1",g],"outputs":{"1":{"images":[{"filename":stage["input_file"],"subfolder":"","type":"input"}]},
            graph.SINK:{"images":[{"filename":filename,"subfolder":"","type":"output"}]}}}
        return plan,stage,dest

    def test_whole_source_aac_copy_and_independent_candidate(self):
        plan,stage,dest=self.ready()
        result=import_candidate(self.root,plan["plan_id"],"job1",_sha(dest.read_bytes()),client=self.api)
        self.assertEqual("candidate_needs_review",result["status"])
        self.assertEqual("exact_original_aac_packets_preserved",result["audio_status"])
        self.assertEqual(96,result["frames"])
        self.assertEqual(self.source_digest,_sha(self.source.read_bytes()))
        self.assertEqual(media.audio_signature(self.source,True),
                         media.audio_signature(self.root/result["path"],True))

    def test_cli_preflight_and_prepare_do_not_submit(self):
        from ai_studio.cli import video_sr
        def call(args):
            out=io.StringIO()
            with patch("ai_studio.core.video_sr.LocalClient",return_value=self.api),redirect_stdout(out):
                code=video_sr.main([str(self.root),*args])
            value=json.loads(out.getvalue())
            self.assertEqual(0,code,value)
            return value
        args=[self.ident,"1","640","512","--frames","12"]
        plan=call(["preflight",*args])
        self.assertEqual("manual_preflight_only",plan["status"])
        stage=call(["prepare",*args,"--plan-id",plan["plan_id"]])
        self.assertEqual("inputs_staged_not_submitted",stage["status"])
        self.assertEqual({},self.api.records)

    def test_limits_and_stale_source_fail_closed(self):
        for args in [(640,512,80,30),(640,480,0,20),(640,512,0,97)]:
            width,height,offset,frames=args
            with self.assertRaises(ValueError):
                preflight(self.root,self.ident,1,width,height,offset=offset,frames=frames,client=self.api)
        plan=preflight(self.root,self.ident,1,640,512,client=self.api)
        with self.source.open("ab") as stream:
            stream.write(b"changed")
        with self.assertRaises(ValueError):
            prepare(self.root,self.ident,1,640,512,plan["plan_id"],client=self.api)
        self.assertFalse(any(self.api.inputs.iterdir()))

    def test_changed_stage_bytes_cannot_be_disguised_as_approved_window(self):
        plan,stage,dest=self.ready(offset=12,frames=18)
        original_input=self.api.inputs/stage["input_file"]
        original_input.unlink()
        media.ff(["-f","lavfi","-i","color=c=red:size=320x256:rate=24",
                  "-frames:v",18,"-an","-c:v","libx264","-pix_fmt","yuv420p",
                  "-video_track_timescale",60000,original_input],timeout=30)
        path=self.root/f"output/video_sr/plans/{plan['plan_id']}/manifest.json"
        manifest=json.loads(path.read_bytes())
        manifest["input_sha256"]=_sha(original_input.read_bytes())
        path.write_bytes(storage.encoded(manifest))
        # The editable manifest's digest matches the substituted input, but
        # real source-window pixel comparison must still reject it.
        with self.assertRaisesRegex(ValueError,"解码像素"):
            import_candidate(self.root,plan["plan_id"],"job1",_sha(dest.read_bytes()),client=self.api)

    def test_native_output_missing_sar_normalized_with_same_pixels(self):
        from ai_studio.core.video_sr.media import _pixel_hashes
        plan,stage,dest=self.ready(offset=12,frames=12,sar="0")
        raw=media._probe(dest,["-show_streams"])["streams"][0]
        self.assertIn(raw.get("sample_aspect_ratio"),(None,"N/A","0:1"))
        expected=_pixel_hashes(dest,12)
        result=import_candidate(self.root,plan["plan_id"],"job1",_sha(dest.read_bytes()),client=self.api)
        final=self.root/result["path"]
        self.assertEqual("missing_sar_normalized_metadata_only_pixel_hash_verified",result["sar_status"])
        self.assertEqual("1:1",media._probe(final,["-show_streams"])["streams"][0]["sample_aspect_ratio"])
        self.assertEqual(expected,_pixel_hashes(final,12))

    def test_native_output_explicit_non_square_sar_rejected(self):
        plan,stage,dest=self.ready(offset=12,frames=12,sar="2")
        self.assertEqual("2:1",media._probe(dest,["-show_streams"])["streams"][0]["sample_aspect_ratio"])
        with self.assertRaisesRegex(ValueError,"非方像素"):
            import_candidate(self.root,plan["plan_id"],"job1",_sha(dest.read_bytes()),client=self.api)

    def test_partial_candidate_silent_and_reject_nonmatching_history(self):
        plan,stage,dest=self.ready(offset=12,frames=18)
        digest=_sha(dest.read_bytes())
        saved=deepcopy(self.api.records["job1"])
        self.api.records["job1"]["prompt"][2]["10"]["inputs"]["steps"]=2
        with self.assertRaises(ValueError):
            import_candidate(self.root,plan["plan_id"],"job1",digest,client=self.api)
        self.api.records["job1"]=saved
        result=import_candidate(self.root,plan["plan_id"],"job1",digest,client=self.api)
        self.assertEqual("silent_partial_picture_original_master_unchanged",result["audio_status"])
        self.assertEqual(12,result["start_frame"])
        self.assertIsNone(result["audio_signature"])
        self.assertEqual(self.source_digest,_sha(self.source.read_bytes()))


if __name__=="__main__":
    unittest.main()
