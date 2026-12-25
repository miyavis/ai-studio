"""Real FFmpeg derivatives of an actual approved director export (no models)."""
import contextlib
import io
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

from ai_studio.cli import postprocess as cli
from ai_studio.core import postprocess as api
from ai_studio.core.media.utils import ffmpeg_bin, ffprobe_bin, run_ffmpeg
from ai_studio.core.production.pipeline import _bytes, _sha
from ai_studio.core.music_timeline import approve_timeline, plan_timeline
from tests.integration import test_director_011_delivery as delivery


class Rounding(unittest.TestCase):
    def test_cumulative_half_up_without_drift(self):
        self.assertEqual([api._ticks(v,60) for v in (0,97,193)], [0,243,483])
        self.assertEqual([api._ticks(v,48) for v in (0,97,193)], [0,194,386])


@unittest.skipUnless(ffmpeg_bin() and ffprobe_bin(), "需要真实 FFmpeg")
class PostprocessTests(unittest.TestCase):
    def setUp(self):
        self.fixture = delivery.DirectorEndToEnd("test_mv_shots_compose_exact_cuts_and_independent_lyrics")
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        f = self.fixture
        self.root = f.root
        f.init("mv", {"title":"Color cut test", "music":{"lyrics":"[Instrumental]", "duration":8},
                      "production":{"flow":{"sections":[{"id":"a","start_seconds":0,"end_seconds":8}]}},
                      "shots":[f.shot(1),f.shot(2)]})
        f.audio("music.wav", 8, mode="instrumental")
        approve_timeline(self.root, plan_timeline(self.root)["timeline_id"])
        f.render_stills_then_advance()
        plan = f.plan_and_approve()
        picks = {}
        for row,color in zip(plan["shots"], ("red","blue")):
            shot = row["shot_id"]
            clip = self.root/f"clip-{shot}.mp4"
            count = row["route"]["render_frames"]
            run_ffmpeg(["-v","error","-y","-f","lavfi","-i",f"color=c={color}:size=320x256:rate=24",
                        "-frames:v",str(count),"-an","-c:v","libx264","-threads","1","-pix_fmt","yuv420p",clip])
            service = f.fake("workflows/production_director_i2v_api.json", movie=clip.read_bytes())
            with patch("ai_studio.core.production.routing.LocalVisualClient",return_value=service):
                picks[str(shot)] = f.cli("render",shot,plan["plan_id"])["attempt_id"]
        export = f.cli("compose", plan["plan_id"], "--selection", delivery.dump(picks),
                       "--destination", "output/master.mp4")
        exports = api.status(self.root)["exports"]
        self.assertEqual(len(exports),1)
        self.export_id=exports[0]["export_id"]
        self.source_hash=delivery.bytes_sha(self.root/"output/master.mp4")
        self.assertEqual(export["sha256"],self.source_hash)

    def cli(self,*args,success=True):
        output=io.StringIO()
        with contextlib.redirect_stdout(output):
            code=cli.main([str(self.root),*map(str,args)])
        data=json.loads(output.getvalue())
        self.assertEqual(code==0,success,data)
        return data

    def test_motion_60_hard_cut_exact_and_audio_packet_copy(self):
        common=(self.export_id,"--profile","source","--fps","60","--method","motion","--destination","output/motion.mp4")
        plan=self.cli("plan",*common)
        self.assertFalse((self.root/"output/postprocess").exists())
        self.assertEqual(plan["output"]["frames"],480)
        self.assertEqual(plan["cuts"][0]["output_end_frame"],240)
        self.cli("render",*common,"--plan-id","0"*64,success=False)
        out=self.cli("render",*common,"--plan-id",plan["plan_id"])
        self.assertEqual(out["frames"],480)
        self.assertEqual(out["audio"],plan["audio"])
        self.assertEqual(delivery.bytes_sha(self.root/"output/master.mp4"),self.source_hash)
        video=self.root/"output/motion.mp4"
        # At adjacent boundary frames, the real decoded color must remain
        # on its original side. No blended cross-shot interpolation.
        for frame,channel in ((239,0),(240,2)):
            rgb=subprocess.run([ffmpeg_bin(),"-v","error","-i",str(video),"-vf",
                                f"select=eq(n\\,{frame}),scale=1:1,format=rgb24",
                                "-frames:v","1","-f","rawvideo","pipe:1"],
                               capture_output=True,check=True).stdout
            self.assertEqual(len(rgb),3)
            self.assertGreater(rgb[channel],200,rgb)
            self.assertTrue(all(value<30 for i,value in enumerate(rgb) if i!=channel),rgb)
        again=self.cli("render",*common,"--plan-id",plan["plan_id"])
        self.assertEqual(out,again)

    def test_upscale_1080p_and_existing_destination_guard(self):
        args=(self.export_id,"--profile","1080p","--destination","output/lanczos.mp4")
        plan=self.cli("plan",*args)
        self.assertEqual(plan["output"]["size"],[1920,1080])
        sentinel=self.root/"output/lanczos.mp4"
        sentinel.write_bytes(b"existing unrelated file")
        self.cli("render",*args,"--plan-id",plan["plan_id"],success=False)
        self.assertEqual(sentinel.read_bytes(),b"existing unrelated file")
        sentinel.unlink()
        out=self.cli("render",*args,"--plan-id",plan["plan_id"])
        self.assertEqual(out["frames"],192)
        self.assertEqual(out["audio"],plan["audio"])
        self.assertEqual(delivery.bytes_sha(self.root/"output/master.mp4"),self.source_hash)
        self.assertEqual(api.status(self.root)["derivatives"][0]["sha256"],out["sha256"])

    def test_motion_48_and_larger_profile_preview(self):
        for name, dimensions in (("2k",[2560,1440]),("4k",[3840,2160])):
            preview=self.cli("plan",self.export_id,"--profile",name,"--destination",f"output/{name}.mp4")
            self.assertEqual(preview["output"]["size"],dimensions)
        args=(self.export_id,"--fps","48","--method","motion","--destination","output/48fps.mp4")
        plan=self.cli("plan",*args)
        out=self.cli("render",*args,"--plan-id",plan["plan_id"])
        self.assertEqual(out["frames"],384)
        self.assertEqual(out["audio"],plan["audio"])
        self.assertEqual(delivery.bytes_sha(self.root/"output/master.mp4"),self.source_hash)

    def test_mutated_master_blocks_new_derivative(self):
        args=(self.export_id,"--profile","1080p","--destination","output/invalid.mp4")
        plan=self.cli("plan",*args)
        with (self.root/"output/master.mp4").open("ab") as stream:
            stream.write(b"tampered")
        self.cli("render",*args,"--plan-id",plan["plan_id"],success=False)
        self.assertFalse((self.root/"output/invalid.mp4").exists())
