"""Mock ComfyUI transport, real CLI, image bytes, QC and immutable publication."""
import hashlib
import io
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from PIL import Image
from tests.integration import test_production_integration as fixture
from ai_studio.core.production import upscale


def png(size, color="#6684a2"):
    buf=io.BytesIO();Image.new("RGB",size,color).save(buf,"PNG");return buf.getvalue()


class Service:
    outputs={"UNETLoader":["MODEL"],"VAELoader":["VAE"],"LoadImage":["IMAGE","MASK"],
             "ImageScaleBy":["IMAGE"],"SplitImageToTileList":["IMAGE"],"GetImageSize":["INT","INT","INT"],
             "VAEEncode":["LATENT"],"ConditioningEmpty":["CONDITIONING"],"BasicGuider":["GUIDER"],
             "KandinskyImageSRScheduler":["SIGMAS"],"KSamplerSelect":["SAMPLER"],"DisableNoise":["NOISE"],
             "SamplerCustomAdvanced":["LATENT","LATENT"],"VAEDecode":["IMAGE"],"ImageMergeTileList":["IMAGE"],
             "SaveImage":[]}
    def __init__(self,root):
        self.output_root=root/"comfy"/"output";self.output_root.mkdir(parents=True)
        self.jobs=[];self.uploads=0;self.lookups=0;self.data=png((1152,2048))
    def capabilities(self):
        import json
        graph=json.loads(upscale.TEMPLATE.read_text());caps={}
        for node in graph.values():
            cls=node["class_type"];schema={}
            for k,v in node["inputs"].items():
                if isinstance(v,list):schema[k]=[self.outputs[graph[v[0]]["class_type"]][v[1]]]
                elif isinstance(v,str):schema[k]=["STRING"] if k=="filename_prefix" else [[v]]
                else:schema[k]=["INT" if isinstance(v,int) else "FLOAT"]
            caps[cls]={"input":{"required":schema},"output":self.outputs[cls],"output_node":cls=="SaveImage"}
        for k,n in {"KandinskyImageSRScheduler":"nodes_kandinsky5","SplitImageToTileList":"nodes_images","ImageMergeTileList":"nodes_images"}.items():
            caps[k]["python_module"]="comfy_extras."+n
        return caps
    def upload_image(self,path):
        self.uploads+=1;return "source.png"
    def submit(self,graph):
        self.jobs.append(graph);return "job001"
    def wait(self,job):
        graph=self.jobs[-1]
        return {"prompt":[0,job,graph,{}],"status":{"status_str":"success","completed":True},
                "outputs":{"16":{"images":[{"type":"output","subfolder":"",
                "filename":graph["16"]["inputs"]["filename_prefix"]+"_00001_.png"}]}}}
    def lookup(self,job):
        self.lookups+=1;return self.wait(job)
    def read_output(self,entry):
        return self.data


class UpscaleTests(TestCase):
    def setUp(self):
        self.c=fixture.ProductionIntegrationTests();self.c.setUp();self.addCleanup(self.c.doCleanups)
        self.root=self.c.root
        source=png((576,1024));(self.root/"frame.png").write_bytes(source)
        self.c.service.png=source
        self.pid=self.c.approve()
        with patch("ai_studio.core.production.routing.LocalVisualClient",return_value=self.c.service):
            self.parent=self.c.cli("render",1,self.pid)
        self.aid=self.parent["attempt_id"]
        self.api=Service(self.root)
        weights={}
        for key in upscale.WEIGHTS:
            data=("not_real_model:"+key).encode();path=self.api.output_root.parent/"models"/key
            path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data);weights[key]=hashlib.sha256(data).hexdigest()
        x=patch.object(upscale,"WEIGHTS",weights);x.start();self.addCleanup(x.stop)
        x=patch("ai_studio.core.production.routing.LocalVisualClient",return_value=self.api);x.start();self.addCleanup(x.stop)
        x=patch("ai_studio.core.production.durable.HistoryClient",return_value=self.api);x.start();self.addCleanup(x.stop)
        self.plan=self.c.cli("upscale-plan",1,self.aid)["recipe"];self.uid=self.plan["upscale_id"]

    def render(self,ok=True,*extra):
        return self.c.cli("upscale-render",1,self.aid,self.uid,"--accept-source-review",*extra,ok=ok)

    def test_derive_review_export_no_repeat_no_overwrite(self):
        self.assertEqual(self.plan["canvas"],[1152,2048])
        self.c.cli("upscale-render",1,self.aid,self.uid,ok=False)
        self.assertEqual(len(self.api.jobs),0)
        result=self.render()
        self.assertEqual(result["status"],"rendered")
        self.assertEqual(self.render(),result)
        self.assertEqual(len(self.api.jobs),1)
        self.assertEqual(self.api.jobs[0]["10"]["inputs"],{"scale":2.0,"creativity":2.0})
        self.c.cli("upscale-qc",1,self.aid,self.uid,ok=False)
        self.c.cli("upscale-finish",1,self.aid,self.uid,"delivery/x.png",ok=False)
        self.c.cli("upscale-finish",1,self.aid,self.uid,"delivery/x.png","--accept-review","--width",1080,"--height",1920)
        with Image.open(self.root/"delivery/x.png") as delivered:
            self.assertEqual(delivered.size,(1080,1920))
        self.c.cli("upscale-finish",1,self.aid,self.uid,"delivery/x.png","--accept-review",ok=False)
        self.assertEqual(hashlib.sha256((self.root/self.parent["artifact"]["path"]).read_bytes()).hexdigest(),
                         self.parent["artifact"]["sha256"])

    def test_timeout_recover_original_and_no_repeat(self):
        with patch.object(self.api,"wait",side_effect=RuntimeError("timeout")):
            result=self.render(False)
        self.assertEqual(result["status"],"submitted")
        self.assertEqual(self.render(False)["status"],"submitted")
        self.assertEqual(self.c.cli("upscale-recover",1,self.aid,self.uid)["status"],"rendered")
        self.assertEqual((len(self.api.jobs),self.api.lookups),(1,1))

    def test_wrong_model_or_missing_node_blocks_before_upload(self):
        path=self.api.output_root.parent/"models"/next(iter(upscale.WEIGHTS))
        original=path.read_bytes();path.write_bytes(b"wrong")
        self.render(False)
        self.assertEqual((self.api.uploads,len(self.api.jobs)),(0,0))
        path.write_bytes(original)
        caps=self.api.capabilities();del caps["KandinskyImageSRScheduler"]
        with patch.object(self.api,"capabilities",return_value=caps):self.render(False)
        self.assertEqual((self.api.uploads,len(self.api.jobs)),(0,0))

    def test_wrong_size_and_source_revocation_cannot_publish(self):
        self.api.data=png((1024,1024));result=self.render(False)
        self.assertEqual(result["status"],"submitted")
        self.assertFalse(any((self.root/"output/production/upscales").rglob("candidate.png")))
        self.api.data=png((1152,2048))
        next(self.root.rglob("approval.json")).unlink()
        self.c.cli("upscale-recover",1,self.aid,self.uid,ok=False)
        self.assertEqual(self.api.lookups,0)

    def test_terminal_submission_receipt_corruption_blocks_reuse_qc_and_delivery(self):
        self.render()
        next((self.root/"output/production/upscales").rglob("submitted.json")).write_bytes(b"{}")
        blocked=self.render(False)
        self.assertEqual(blocked["status"],"blocked")
        self.assertEqual(self.c.cli("upscale-qc",1,self.aid,self.uid,ok=False)["status"],"blocked")
        self.c.cli("upscale-finish",1,self.aid,self.uid,"delivery/unsafe.png","--accept-review",ok=False)
        self.assertFalse((self.root/"delivery/unsafe.png").exists())
        self.assertEqual(len(self.api.jobs),1)
