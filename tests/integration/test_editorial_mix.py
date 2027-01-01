"""One frozen comic and real FFmpeg; only model output/review voices are test fixtures."""
from copy import deepcopy
import struct
import tempfile
import unittest
import wave
from unittest.mock import patch
from pathlib import Path

from ai_studio.core.production import editorial_mix as mix, director_compose as dc
from ai_studio.web.reads.model import project_snapshot
from tests.integration import test_director_011_delivery as fixture


def pcm(path, count, *, level=4000, hz=48000):
    with wave.open(str(path), "wb") as stream:
        stream.setparams((2, 2, hz, 0, "NONE", "NONE"))
        stream.writeframes((struct.pack("<hh", level, -level) + struct.pack("<hh", -level, level)) * (count // 2))


class CompleteMix(unittest.TestCase):
    def test_approved_full_mix_stale_evidence_and_single_audio_mapping(self):
        fx = fixture.DirectorEndToEnd("test_animation_voiceover_and_authorized_bgm_mix")
        fx.setUp()
        self.addCleanup(fx.doCleanups)
        root = fx.root
        voice = fx.audio("voice.wav", 2)
        shot = fx.shot(1) | {"narration":"Original test narration", "no_anchor":True,
              "production":{"dialogue":{"mode":"voiceover","speaker":"narrator","mouth_visible":False,
              "audio":{"path":voice.name, "sha256":fixture.bytes_sha(voice), "offset_seconds":0.25,
                       "duration_seconds":1.5,"approved":True},
              "windows":[{"start_seconds":0.2,"end_seconds":1.2}]}}}
        fx.init("comic", {"title":"Complete mix test", "music":{"duration":4,"lyrics":"[Instrumental]"},
                "production":{"flow":{"scenes":[{"id":"scene","shot_ids":[1]}]}},"shots":[shot]})
        fx.audio("music.wav", 4, mode="instrumental")
        fx.render_stills_then_advance()
        plan, picks = fx.render_videos()
        pid = plan["plan_id"]
        track = dc._comic_track(root, {"music":True})
        master = root / "final-mix.wav"
        pcm(master, 192000)
        ambience = root / "air.wav"
        pcm(ambience, 48000, level=200)
        spec = {"mix":{"path":master.name, "sha256":fixture.bytes_sha(master)},
                "dialogue":[{"shot_id":1,"sha256":fixture.bytes_sha(voice),"start_sample":24000,"pan":"left"}],
                "cues":[{"kind":"music","path":track["relpath"],"sha256":track["sha256"],"rights":"original","start_frame":0,"end_frame":96},
                        {"kind":"ambience","path":ambience.name,"sha256":fixture.bytes_sha(ambience),"rights":"licensed","start_frame":0,"end_frame":24}],
                "review":{"listened":True,"reviewer":"test primary","notes":"simulated primary listening evidence",
                          "independent_listener":"test independent","independent_notes":"simulated second listening evidence"}}
        with self.assertRaises((ValueError, RuntimeError)):
            mix.register(root,pid,picks,spec)
        fx.approve_visuals(plan,picks)
        for label,edit in (
            ("no second ear",lambda s:s["review"].update(independent_listener="test primary")),
            ("no listening",lambda s:s["review"].update(listened=False)),
            ("unapproved cue",lambda s:s["cues"][0].update(sha256="f"*64)),
            ("missing music",lambda s:s["cues"].pop(0)),
            ("missing rights",lambda s:s["cues"][1].update(rights="unknown")),
            ("outside shot",lambda s:s["dialogue"][0].update(start_sample=190000)),
            ("wrong source",lambda s:s["dialogue"][0].update(sha256="a"*64)),
            ("duplicate voice",lambda s:s["dialogue"].append(s["dialogue"][0])),
            ("missing dialogue",lambda s:s["dialogue"].clear()),
            ("voice masquerading as cue",lambda s:s["cues"][1].update(path=voice.name,sha256=fixture.bytes_sha(voice))),
        ):
            with self.subTest(label=label):
                changed = deepcopy(spec)
                edit(changed)
                with self.assertRaises((ValueError, RuntimeError)):
                    mix.register(root,pid,picks,changed)
        for count, rate, peak in ((191998,48000,3000),(192000,44100,3000),(192000,48000,32767),(192000,48000,0)):
            with self.subTest(count=count,rate=rate,peak=peak):
                pcm(master,count,level=peak,hz=rate)
                changed=deepcopy(spec)
                changed["mix"]["sha256"]=fixture.bytes_sha(master)
                with self.assertRaises((ValueError, RuntimeError)):
                    mix.register(root,pid,picks,changed)
        pcm(master,192000)
        mid=mix.register(root,pid,picks,spec)["mix_id"]
        self.assertEqual(mix.register(root,pid,picks,spec)["mix_id"],mid)
        binding=dc.compose_binding(root,pid,picks,"output/final.mp4",mix_id=mid)
        auth_plan = dc.p._context(root, _reuse_asset_snapshot=True)[2]
        scoped = deepcopy(auth_plan)
        scoped["shots"][0]["dialogue"]["mouth_visible"] = True
        with self.assertRaisesRegex(mix.p.Blocked, "lip sync"):
            mix._body(root,scoped,binding["selection"],binding["visual_review_proofs"],spec,track)
        for bad_pid, bad_picks in (("c"*64,picks),(pid,{"1":"f"*32})):
            with self.assertRaises((ValueError, RuntimeError, OSError)):
                dc.compose_binding(root,bad_pid,bad_picks,"output/invalid.mp4",mix_id=mid)
        for candidate in (master,ambience):
            original=candidate.read_bytes()
            try:
                candidate.write_bytes(original+b"changed")
                with self.assertRaises((ValueError, RuntimeError)):
                    dc.compose_binding(root,pid,picks,"output/changed.mp4",mix_id=mid)
            finally:
                candidate.write_bytes(original)
        with patch.object(dc,"_voice_slot",side_effect=AssertionError("dialogue was added twice")):
            out=dc.compose(root,pid,picks,"output/final.mp4",mix_id=mid)
        self.assertEqual(out["soundtrack"],binding["soundtrack"])
        self.assertEqual(out["frames"],96)
        self.assertIn("00:00:00,700 --> 00:00:01,700",(root/next(iter(out["sidecars"].values()))).read_text("utf-8"))
        def current():
            return next(e for e in project_snapshot(root)["delivery"]["formal_exports"] if e["export_id"]==out["export_id"])
        self.assertTrue(current()["current_soundtrack"])
        for rel in (binding["selection"][0]["artifact"]["path"],binding["visual_review_proofs"][0]["path"]):
            dependency = root / rel
            before = dependency.read_bytes()
            try:
                dependency.write_bytes(before+b"changed")
                self.assertTrue(current()["verified"])
                self.assertFalse(current()["current_soundtrack"])
            finally:
                dependency.write_bytes(before)
        original_receipt = root / mix._receipt(pid,mid)
        prior = original_receipt.read_bytes()
        try:
            original_receipt.write_bytes(prior + b" ")
            self.assertFalse(current()["verified"])
        finally:
            original_receipt.write_bytes(prior)
        ambience.write_bytes(ambience.read_bytes()+b"stale")
        self.assertTrue(current()["verified"])
        self.assertFalse(current()["current_soundtrack"])
        self.assertEqual(dc.compose_binding(root,pid,picks,"output/legacy.mp4")["soundtrack"],track)


    def test_true_peak_rejects_intersample_overload_despite_clean_pcm(self):
        # Fs/4 offset sine: samples stay at 0.83 FS but interpolation peaks near +1.4 dBTP.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wav = root / "near-full.wav"
            values = (27000,27000,-27000,-27000)
            with wave.open(str(wav), "wb") as out:
                out.setparams((2,2,48000,0,"NONE",""))
                out.writeframes(b"".join(struct.pack("<hh",v,v) for v in values)*12000)
            pin = {"path":wav.name, "sha256":fixture.bytes_sha(wav)}
            self.assertEqual(mix._fingerprints(root,[],pin,24,measure=True)["sample_peak"], 27000)
            with self.assertRaises((ValueError, RuntimeError)):
                mix._true_peak(root,pin)


    def test_editorial_picture_plus_mix_and_changed_edit_recipe(self):
        from tests.integration.test_editorial_replacement import EditorialReplacement
        from ai_studio.web.reads.delivery import delivery_view
        fx = EditorialReplacement("test_real_media_formal_review_and_stale_source")
        fx.setUp()
        self.addCleanup(fx.doCleanups)
        fx.make_project()
        take = fx.register()
        aid = take["attempt_id"]
        fx.cli("video-visual-review",1,aid,"--sha256",take["artifact"]["sha256"],"--notes","Synthetic reviewed edited take",
               "--independent-notes","Synthetic second look at retained ending")
        root,picks=fx.root,{"1":aid}
        master, source=root/"master.wav",root/"quiet.wav"
        pcm(master,192000)
        pcm(source,24000,level=200)
        spec={"mix":fx.pin(master),"dialogue":[],
              "cues":[dict(fx.pin(source),kind="ambience",rights="original",start_frame=0,end_frame=12)],
              "review":{"listened":True,"reviewer":"primary","notes":"simulated near-field check",
                        "independent_listener":"second","independent_notes":"simulated independent monitor pass"}}
        out=fx.cli("mix-register", fx.pid, "--selection", fixture.dump(picks), "--spec", fixture.dump(spec))
        self.assertLess(out["loudness"]["true_peak_dbtp"],0)
        with patch("ai_studio.core.soundtrack.enabled",return_value=True):
            with self.assertRaises((RuntimeError,ValueError)):
                mix.register(root,fx.pid,picks,spec)
            with self.assertRaises((RuntimeError,ValueError)):
                dc.compose_binding(root,fx.pid,picks,"output/wrong.mp4",mix_id=out["mix_id"])
        result=fx.cli("compose", fx.pid, "--selection", fixture.dump(picks), "--destination", "output/edited.mp4",
                      "--mix-id", out["mix_id"])
        pid, eid=fx.pid,result["export_id"]
        def view():
            return delivery_view(root,{"plan_id":pid},{"exports":[{"export_id":eid}]},project={"production":{"kind":"comic"}},
                                 music={"status":"ready"})["formal_exports"][0]
        self.assertTrue(view()["current_soundtrack"])
        # Keep ordinary exports strictly bounded, but allow a full episode's editorial pins
        # their separate shared allowance. Scale limits down rather than write 1+ GiB.
        receipt=root / f"output/production/director/exports/{eid}/export.json"
        ordinary=(root/result["destination"]).stat().st_size + 2*receipt.stat().st_size + 4096
        self.assertLess(ordinary,master.stat().st_size)
        with patch("ai_studio.web.reads.delivery.MAX_VERIFY_BYTES", ordinary):
            observed = view()
            self.assertTrue(observed["current_soundtrack"], observed)
        with patch.object(mix,"VIEW_BUDGET", 256 << 10):
            self.assertFalse(view()["current_soundtrack"])
        with patch("ai_studio.web.reads.delivery.MAX_VERIFY_BYTES", 256):
            self.assertFalse(view()["verified"])
        fx.notes.write_text("Changed visual recipe without a new approval",encoding="utf-8")
        current=view()
        self.assertTrue(current["verified"])
        self.assertFalse(current["current_soundtrack"])
