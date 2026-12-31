import hashlib, json, os, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path

from ai_studio.web.reads.delivery import delivery_view
from ai_studio.web.reads.model import open_media, observation_revision, project_snapshot
from ai_studio.web.reads.paths import ReadBoundary
from ai_studio.web.reads.timeline import timeline_evidence


class ShortPreviewTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.folder = self.root / "output/delivery"
        self.folder.mkdir(parents=True)
        self.project = {"type":"mv", "title":"Mini", "shots":[{"shot_id":1}, {"shot_id":2}]}
        raw = json.dumps(self.project).encode()
        (self.root/"project.json").write_bytes(raw)
        def media(name, content):
            (self.folder/name).write_bytes(content)
            return {"name":name, "sha256":hashlib.sha256(content).hexdigest()}
        clip = b"\0\0\0\x18ftypisomtest fixture"
        image = b"\x89PNG\r\n\x1a\nfixture"
        self.manifest = {"schema_version":1, "kind":"short-film-preview",
            "project_sha256":hashlib.sha256(raw).hexdigest(),
            "video":media("preview-film.mp4",clip), "frames":48, "fps":24, "size":[1080,1920],
            "covers":[media("preview-cover.png",image)],
            "audio":media("preview-audio.flac",b"fLaCfixture"),
            "shots":[{"shot_id":i, "start_frame":24*(i-1),"end_frame":24*i,
                      "still":media(f"preview-{i}.png",image),
                      "video":media(f"preview-{i}.mp4",clip)} for i in (1,2)]}
        self.save()

    def save(self):
        (self.folder/"short-preview.json").write_text(json.dumps(self.manifest),encoding="utf-8")

    def view(self):
        return delivery_view(self.root, {"status":"blocked"}, {}, project=self.project)

    def test_snapshot_reuses_only_unchanged_preview_members(self):
        from unittest.mock import patch
        from ai_studio.web.reads import short_preview
        with patch.object(short_preview, "_open_member", wraps=short_preview._open_member) as verify:
            self.assertEqual(self.view()["preview_status"], "verified")
            count = verify.call_count
            self.assertEqual(count, 7)
            self.assertEqual(self.view()["preview_status"], "verified")
            self.assertEqual(verify.call_count, count)
            cover = self.folder / "preview-cover.png"
            replacement = self.folder / "updated.png"
            replacement.write_bytes(cover.read_bytes()[:-1] + b"x")
            replacement.replace(cover)
            self.assertEqual(self.view()["preview_status"], "blocked")
            self.assertEqual(verify.call_count, count + 1)

    def test_range_hashes_the_open_video_once_even_after_snapshot(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from ai_studio.web.media_http import serve_media
        raw = (self.folder / "preview-film.mp4").read_bytes() + bytes(4 << 20)
        (self.folder / "preview-film.mp4").write_bytes(raw)
        digest = hashlib.sha256(raw).hexdigest()
        self.manifest["video"]["sha256"] = digest
        self.save()
        self.assertEqual(self.view()["preview_status"], "verified")
        hashed = []
        sha = hashlib.sha256

        class Counter:
            def __init__(self, *args):
                self.hash = sha(*args)
            def update(self, block):
                hashed.append(len(block))
                self.hash.update(block)
            def hexdigest(self):
                return self.hash.hexdigest()

        with patch("hashlib.sha256", Counter):
            request = SimpleNamespace(method="HEAD", headers={"range":"bytes=0-1"})
            result = serve_media(request, self.root, "output/delivery/preview-film.mp4", digest)
        self.assertEqual(result.status_code, 206)
        self.assertEqual(result.headers["content-length"], "2")
        self.assertEqual(sum(hashed), len(raw))

    def test_preview_in_blocked_project_does_not_grant_formal_delivery(self):
        delivery=self.view()
        self.assertEqual(delivery["preview_status"],"verified")
        preview=delivery["preview"]
        self.assertEqual([s["shot_id"] for s in preview["shots"]],[1,2])
        self.assertEqual(preview["video"]["path"],"output/delivery/preview-film.mp4")
        self.assertEqual(delivery["status"],"none")
        self.assertEqual(delivery["independent"],[])
        self.assertEqual(delivery["formal_exports"],[])
        snapshot={"kind":"mv","delivery":delivery,"production":{"status":"blocked"},"shots":self.project["shots"]}
        self.assertIsNone(timeline_evidence(snapshot)["video_completion"])
        self.assertIsNone(timeline_evidence(snapshot)["delivery"]["currentFinal"])

    def test_preview_media_is_bound_to_manifest_and_digest(self):
        for entry in (self.manifest["video"],self.manifest["covers"][0],self.manifest["audio"],self.manifest["shots"][0]["video"]):
            path="output/delivery/"+entry["name"]
            with open_media(self.root,path,expected_sha256=entry["sha256"]) as (stream,_):
                self.assertEqual(stream.read(),(self.root/path).read_bytes())
            for digest in ("f"*64,None):
                with self.assertRaises(ReadBoundary):
                    with open_media(self.root,path,expected_sha256=digest):pass
        other=self.folder/"preview-unlisted.png"
        other.write_bytes(b"\x89PNG\r\n\x1a\nnot registered")
        with self.assertRaises(ReadBoundary):
            with open_media(self.root,"output/delivery/"+other.name,expected_sha256=hashlib.sha256(other.read_bytes()).hexdigest()):pass
        still=self.manifest["shots"][0]["still"]
        (self.folder/still["name"]).write_bytes(b"\x89PNG\r\n\x1a\nchanged")
        self.assertEqual(self.view()["preview_status"],"blocked")
        with self.assertRaises(ReadBoundary):
            with open_media(self.root,"output/delivery/"+still["name"],expected_sha256=still["sha256"]):pass

    def test_preview_rejects_traversal_missing_duplicate_intervals_and_header(self):
        mutations = [
            lambda m:m["covers"][0].update(name="../outside.png"),
            lambda m:m["covers"][0].update(name="preview-missing.png"),
            lambda m:m["shots"][1].update(start_frame=25),
            lambda m:m["shots"][1].update(shot_id=1),
            lambda m:m.update(project_sha256="d"*64),
            lambda m:m["video"].update(name="preview-audio.flac"),
            lambda m:m.update(fps=True),
            lambda m:m["covers"][0].update(name="preview-token.png"),
        ]
        original = json.dumps(self.manifest)
        for mutate in mutations:
            with self.subTest(mutate=mutate):
                self.manifest=json.loads(original)
                mutate(self.manifest);self.save()
                self.assertEqual(self.view()["preview_status"],"blocked")
        self.manifest=json.loads(original)
        audio=self.folder/self.manifest["audio"]["name"]
        audio.write_bytes(b"bad media")
        self.manifest["audio"]["sha256"]=hashlib.sha256(audio.read_bytes()).hexdigest()
        self.save()
        self.assertEqual(self.view()["preview_status"],"blocked")

    def test_observation_revision_notices_manifest_and_audio_changes(self):
        old=observation_revision(self.root)
        audio=self.folder/self.manifest["audio"]["name"]
        audio.write_bytes(b"fLaCchanged")
        self.assertNotEqual(observation_revision(self.root),old)
        old=observation_revision(self.root)
        self.manifest["audio"]["sha256"]=hashlib.sha256(audio.read_bytes()).hexdigest()
        self.save()
        self.assertNotEqual(observation_revision(self.root),old)



    def test_preview_revision_change_blocks_media_even_with_original_hash(self):
        path="output/delivery/"+self.manifest["video"]["name"]
        digest=self.manifest["video"]["sha256"]
        (self.root/"project.json").write_text(json.dumps({**self.project,"title":"New revision"}),encoding="utf-8")
        self.assertEqual(self.view()["preview_status"],"blocked")
        with self.assertRaises(ReadBoundary):
            with open_media(self.root,path,expected_sha256=digest):pass

    def test_preview_clips_do_not_break_formal_independent_output(self):
        from tests.unit.test_web_delivery_projection import DeliveryProjectionTest
        from unittest.mock import patch
        proof,post,_,_,folder=DeliveryProjectionTest().fixture(self.root)
        for f in (self.root/folder).iterdir():
            shutil.copyfile(f,self.folder/f.name)
        # More than four registered preview videos must not create ambiguity.
        for i in range(3,7):
            self.project["shots"].append({"shot_id":i})
            shot={"shot_id":i,"start_frame":24*(i-1),"end_frame":24*i}
            for key,suffix in (("still","png"),("video","mp4")):
                name=f"preview-{i}.{suffix}"
                raw=(self.folder/f"preview-1.{suffix}").read_bytes()
                (self.folder/name).write_bytes(raw)
                shot[key]={"name":name,"sha256":hashlib.sha256(raw).hexdigest()}
            self.manifest["shots"].append(shot)
        raw=json.dumps(self.project).encode()
        (self.root/"project.json").write_bytes(raw)
        self.manifest.update(frames=144,project_sha256=hashlib.sha256(raw).hexdigest())
        self.save()
        with patch("ai_studio.core.postprocess.evidence.export_record",return_value=proof), \
                patch("ai_studio.web.reads.delivery.LOCAL_DELIVERY_DIRS",("output/delivery",)):
            result=delivery_view(self.root,{},post,project=self.project)
            (self.folder/"preview-cover.png").write_bytes(b"changed")
            stale=delivery_view(self.root,{},post,project=self.project)
            self.assertEqual(stale["preview_status"],"blocked")
            self.assertEqual(stale["independent_status"],"verified")
            self.assertEqual(stale["independent"],result["independent"])
        self.assertEqual(result["preview_status"],"verified")
        self.assertEqual(result["independent_status"],"verified")
        self.assertEqual(result["independent"][0]["path"],"output/delivery/renamed.mp4")


    def test_legacy_independent_prefixed_filename_without_preview_manifest(self):
        from tests.unit.test_web_delivery_projection import DeliveryProjectionTest
        from unittest.mock import patch
        proof,post,_,_,folder=DeliveryProjectionTest().fixture(self.root)
        for f in (self.root/folder).iterdir():
            shutil.copyfile(f,self.folder/f.name)
        (self.folder/"short-preview.json").unlink()
        (self.folder/"renamed.mp4").rename(self.folder/"preview-final.mp4")
        raw=(self.folder/"preview-final.mp4").read_bytes()
        digest=hashlib.sha256(raw).hexdigest()
        # Remove synthetic preview copies, as this is a legacy-only directory.
        for item in self.folder.iterdir():
            if item.name.startswith("preview-") and item.name!="preview-final.mp4":
                item.unlink()
        with patch("ai_studio.core.postprocess.evidence.export_record",return_value=proof), \
                patch("ai_studio.core.postprocess.status",return_value=post), \
                patch("ai_studio.web.reads.delivery.LOCAL_DELIVERY_DIRS",("output/delivery",)):
            result=delivery_view(self.root,{},post)
            self.assertEqual(result["preview_status"],"none")
            self.assertEqual(result["independent_status"],"verified")
            with open_media(self.root,"output/delivery/preview-final.mp4",expected_sha256=digest) as (stream,_):
                self.assertEqual(stream.read(),raw)


    def test_invalid_preview_cannot_hide_an_ambiguous_independent_final_copy(self):
        from tests.unit.test_web_delivery_projection import DeliveryProjectionTest
        from unittest.mock import patch
        proof,post,_,_,folder=DeliveryProjectionTest().fixture(self.root)
        for f in (self.root/folder).iterdir():
            shutil.copyfile(f,self.folder/f.name)
        # Put a byte-identical copy of the formal final at a bogus preview
        # path, with a mismatching declared preview digest.
        shutil.copyfile(self.folder/"renamed.mp4",self.folder/"preview-film.mp4")
        with patch("ai_studio.core.postprocess.evidence.export_record",return_value=proof), \
                patch("ai_studio.web.reads.delivery.LOCAL_DELIVERY_DIRS",("output/delivery",)):
            result=delivery_view(self.root,{},post,project=self.project)
        self.assertEqual(result["preview_status"],"blocked")
        self.assertEqual(result["independent_status"],"blocked")
        self.assertEqual(result["independent"],[])

    @unittest.skipUnless(shutil.which("node"),"Node.js unavailable")
    def test_preview_frontend_render(self):
        script=Path(__file__).with_suffix(".mjs")
        result=subprocess.run(["node",str(script)],timeout=30,capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)


if __name__ == "__main__":
    unittest.main()
