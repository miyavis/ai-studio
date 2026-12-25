import base64
import hashlib
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_studio.core.review.storyboard import (build_timeline, continuity_report, export_storyboard,
                             resolve_shot_references, visual_review_key)
from ai_studio.cli.storyboard import main


PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/z1sAAAAASUVORK5CYII=")


class StoryboardTests(unittest.TestCase):
  def setUp(self):
    self.temp = tempfile.TemporaryDirectory()
    self.addCleanup(self.temp.cleanup)
    self.root = Path(self.temp.name)
    self.project = {
        "title": "夜景",
        "visual_assets": {
            "characters": {
                "hero": {"references": [
                    {"path": "refs/hero.png", "approved": True},
                    {"path": "refs/ignored.png", "approved": False},
                    {"path": "refs/hero.png", "approved": True},
                ]},
                "friend": {"references": ["refs/friend.png"], "approved": True},
            },
            "scenes": {"stage": {"references": [{"path": "refs/stage.png", "approved": True}]}},
        },
        "shots": [
            {"shot_id": 2, "duration": 5.25, "cast": ["hero"], "scene_id": "stage",
             "continuity_group": "dialogue", "h3_motion_prompt": "Action"},
            {"shot_id": 1, "duration": 4, "cast": ["friend", "hero"], "scene_id": "stage",
             "continuity_group": "dialogue"},
        ],
    }
    for relative in ("refs/hero.png", "refs/friend.png", "refs/stage.png", "keyframes/001.png"):
      p = self.root / relative
      p.parent.mkdir(parents=True, exist_ok=True)
      p.write_bytes(PNG)

  def test_resolve_refs_approved_deduped_and_ordered(self):
    paths = resolve_shot_references(self.project, self.project["shots"][1], self.root)
    self.assertEqual([p.relative_to(self.root).as_posix() for p in paths],
                     ["refs/friend.png", "refs/hero.png", "refs/stage.png"])

  def test_unapproved_and_unknown_asset_fail_closed(self):
    shot = {"cast": ["missing", "hero"]}
    with self.assertRaisesRegex(ValueError, "未知资产"):
      resolve_shot_references(self.project, shot, self.root)
    self.assertEqual(resolve_shot_references(self.project, shot, self.root, strict=False),
                     [self.root / "refs/hero.png"])
    self.project["visual_assets"]["characters"]["hero"]["references"] = [
        {"path": "refs/hero.png", "approved": False},
    ]
    with self.assertRaisesRegex(ValueError, "尚无已批准"):
      resolve_shot_references(self.project, {"cast": ["hero"]}, self.root)

  def test_escape_absolute_and_dotdot(self):
    asset = self.project["visual_assets"]["characters"]["hero"]
    for name in ("../secret.png", "/tmp/secret.png", r"C:\secret.png", r"..\secret.png"):
      with self.subTest(name=name):
        asset["references"] = [{"path": name, "approved": True}]
        with self.assertRaises(ValueError):
          resolve_shot_references(self.project, {"cast": ["hero"]}, self.root)

  def test_symlink_escape_is_rejected(self):
    with tempfile.TemporaryDirectory() as outside:
      source = Path(outside) / "secret.png"
      source.write_bytes(PNG)
      link = self.root / "refs/escape.png"
      try:
        link.symlink_to(source)
      except OSError:
        self.skipTest("平台不允许符号链接")
      self.project["visual_assets"]["characters"]["hero"]["references"] = [{"path": "refs/escape.png", "approved": True}]
      with self.assertRaisesRegex(ValueError, "超出工程目录"):
        resolve_shot_references(self.project, {"cast": ["hero"]}, self.root)

  def test_continuity_flags_group_and_source_order(self):
    report = continuity_report(self.project, self.root)
    self.assertTrue(report["ok"])
    refs = report["asset_definitions"]["characters"]["hero"]["references"]
    self.assertEqual(refs[0], {"path": "refs/hero.png", "approved": True, "available": True})
    self.assertFalse(refs[1]["approved"])
    self.assertFalse(refs[1]["available"])
    codes = [issue["code"] for issue in report["issues"]]
    self.assertIn("shot_order", codes)
    self.assertIn("cast_change", codes)
    self.project["shots"][0]["continuity_reset"] = True
    codes = [issue["code"] for issue in continuity_report(self.project, self.root)["issues"]]
    self.assertNotIn("cast_change", codes)
    self.project["shots"][0]["scene_id"] = "unknown"
    self.assertFalse(continuity_report(self.project, self.root)["ok"])

  def test_timeline_sorted_override_and_missing_frames(self):
    timeline = build_timeline(self.project, self.root, {"1": 3.5, "2": 5.5})
    self.assertEqual([(shot["shot_id"], shot["start"], shot["end"]) for shot in timeline["shots"]],
                     [(1, 0., 3.5), (2, 3.5, 9.)])
    self.assertEqual(timeline["total_duration"], 9.)
    self.assertEqual(timeline["shots"][0]["image"], "keyframes/001.png")
    self.assertIsNone(timeline["shots"][1]["image"])
    self.assertIn("frame_missing", {issue["code"] for issue in timeline["continuity"]["issues"]})

  def test_invalid_duration_and_ids(self):
    for durations in ([1], [0, 2], [float("nan"), 2], [True, 2], {3: 3, 4: 4}):
      with self.subTest(durations=durations), self.assertRaises(ValueError):
        build_timeline(self.project, self.root, durations)
    self.project["shots"][0]["shot_id"] = 1
    with self.assertRaises(ValueError):
      build_timeline(self.project, self.root)

  def test_export_immutable_images_and_xss(self):
    self.project["title"] = '</script><script>alert(1)</script>'
    timeline = export_storyboard(self.project, self.root)
    folder = self.root / "output/storyboard"
    path = folder / timeline["shots"][0]["image"]
    self.assertEqual(path.read_bytes(), (self.root / "keyframes/001.png").read_bytes())
    self.assertIsNone(timeline["audio"])
    page = (folder / "index.html").read_text()
    self.assertNotIn(self.project["title"], page)
    self.assertIn(r"\u003c/script\u003e", page)
    self.assertEqual(json.loads((folder / "timeline.json").read_text())["title"], self.project["title"])
    self.assertTrue((folder / "continuity.json").is_file())
    # Re-export is allowed; the copy remains content-addressed.
    second = export_storyboard(self.project, self.root)
    self.assertEqual(second["shots"][0]["image"], timeline["shots"][0]["image"])
    path.write_bytes(b"collision")
    with self.assertRaisesRegex(ValueError, "内容冲突"):
      export_storyboard(self.project, self.root)
    self.assertEqual(path.read_bytes(), b"collision")

  def test_output_escape_and_existing_unrelated_file(self):
    with self.assertRaises(ValueError):
      export_storyboard(self.project, self.root, output_dir="../elsewhere")
    existing = self.root / "existing"
    existing.mkdir()
    (existing / "index.html").write_text("my file")
    with self.assertRaisesRegex(ValueError, "已有非预演文件"):
      export_storyboard(self.project, self.root, output_dir="existing")
    self.assertEqual((existing / "index.html").read_text(), "my file")

  def test_missing_audio_is_rejected_without_output(self):
    with self.assertRaises(ValueError):
      export_storyboard(self.project, self.root, audio_path="missing.wav")
    self.assertFalse((self.root / "output/storyboard").exists())

  def test_cli_uses_measured_timing_and_report_only(self):
    path = self.root / "project.json"
    path.write_text(json.dumps(self.project))
    (self.root / "output").mkdir()
    (self.root / "output/镜头时长.json").write_text("[4.5, 6.5]")
    with patch("builtins.print"):
      self.assertEqual(main([str(path), "--report-only"]), 0)
      self.assertFalse((self.root / "output/storyboard").exists())
      self.assertEqual(main([str(path)]), 0)
    timeline = json.loads((self.root / "output/storyboard/timeline.json").read_text())
    self.assertEqual(timeline["total_duration"], 11.)

  def _candidate(self, store, stage, sid=1):
    _, jobs = store.plan(stage, sid, f"context-{stage}", 123)
    source = self.root / "refs/hero.png"
    row = store.save(stage, sid, jobs[0], source)
    store.select(stage, sid, row["id"])
    return row

  def test_quality_ignores_stale_canonical_without_selection(self):
    self.project["quality"] = {"enabled": True}
    timeline = build_timeline(self.project, self.root)
    self.assertIsNone(timeline["shots"][0]["image"])
    self.assertEqual(timeline["shots"][0]["frame_source"], "missing")

  def test_quality_selected_preview_fallback_and_retry(self):
    from ai_studio.core.review.quality import CandidateStore
    self.project["quality"] = {"enabled": True}
    store = CandidateStore(self.root)
    row = self._candidate(store, "preview")
    shot = build_timeline(self.project, self.root)["shots"][0]
    self.assertEqual(shot["image"], row["path"].relative_to(self.root).as_posix())
    self.assertEqual(shot["frame_source"], "preview")
    exported = export_storyboard(self.project, self.root)
    self.assertTrue((self.root / "output/storyboard" / exported["shots"][0]["image"]).is_file())
    store.retry("preview", 1, "other")
    self.assertIsNone(build_timeline(self.project, self.root)["shots"][0]["image"])

  def test_quality_prefers_matching_canonical_and_rejects_corruption(self):
    from ai_studio.core.review.quality import CandidateStore
    self.project["quality"] = {"enabled": True}
    store = CandidateStore(self.root)
    preview = self._candidate(store, "preview")
    image = self._candidate(store, "image")
    shot = build_timeline(self.project, self.root)["shots"][0]
    self.assertEqual(shot["image"], "keyframes/001.png")
    self.assertEqual(shot["frame_source"], "canonical")
    (self.root / "keyframes/001.png").write_bytes(b"edited")
    shot = build_timeline(self.project, self.root)["shots"][0]
    self.assertEqual(shot["frame_source"], "preview")
    self.assertEqual(shot["image"], preview["path"].relative_to(self.root).as_posix())
    preview["path"].write_bytes(b"corrupt")
    image["path"].write_bytes(b"corrupt")
    self.assertIsNone(build_timeline(self.project, self.root)["shots"][0]["image"])

  def test_quality_changed_context_invalidates_selected_preview(self):
    from ai_studio.core.review.quality import CandidateStore
    self.project["quality"] = {"enabled": True}
    store = CandidateStore(self.root)
    self._candidate(store, "preview")
    store.plan("preview", 1, "new inputs", 123)
    self.assertIsNone(build_timeline(self.project, self.root)["shots"][0]["image"])

  def test_old_project_without_assets_is_supported(self):
    project = {"shots": [{"shot_id": 1, "duration": 5}]}
    self.assertEqual(resolve_shot_references(project, project["shots"][0], self.root), [])
    self.assertTrue(continuity_report(project, self.root)["ok"])
    self.assertEqual(build_timeline(project, self.root)["total_duration"], 5)

  def test_project_path_portability_pin_and_reference_limits(self):
    hero = self.project["visual_assets"]["characters"]["hero"]
    hero["references"] = [{"path": r"refs\hero.png", "approved": True,
                           "sha256": hashlib.sha256(PNG).hexdigest().upper()}]
    self.assertEqual(resolve_shot_references(self.project, {"cast": ["hero"]}, self.root),
                     [self.root / "refs/hero.png"])
    hero["references"][0]["path"] = r"\outside.png"
    with self.assertRaises(ValueError):
      resolve_shot_references(self.project, {"cast": ["hero"]}, self.root)
    hero["references"][0]["path"] = "refs/hero.png"
    (self.root / "refs/hero.png").write_bytes(b"replaced after approval")
    with self.assertRaisesRegex(ValueError, "重新审核"):
      resolve_shot_references(self.project, {"cast": ["hero"]}, self.root)
    report = continuity_report(self.project, self.root)
    self.assertFalse(report["ok"])
    self.assertFalse(report["asset_definitions"]["characters"]["hero"]["references"][0]["available"])
    (self.root / "refs/hero.png").write_bytes(PNG)
    hero["references"].append({"path": "keyframes/001.png", "approved": True})
    self.assertIn("reference_limit", {issue["code"] for issue in continuity_report(self.project, self.root)["issues"]})

  def test_legacy_no_duration_accepts_measured_timing_not_a_guessed_default(self):
    project = {"shots": [{"shot_id": 1}]}
    self.assertTrue(build_timeline(project, self.root, [3.125])["continuity"]["ok"])
    with self.assertRaisesRegex(ValueError, "--timing"):
      build_timeline(project, self.root)
    with self.assertRaisesRegex(ValueError, "镜号"):
      build_timeline(project, self.root, {1: 3, "1": 9})
    with self.assertRaisesRegex(ValueError, "对象"):
      build_timeline([], self.root)
    self.project["shots"][0]["continuity_reset"] = "false"
    report = continuity_report(self.project, self.root)
    self.assertFalse(report["ok"])
    self.assertIn("cast_change", {i["code"] for i in report["issues"]})

  def _rendered_selection(self, store, stage, shot, preview=None):
    from ai_studio.core.review.quality import _shot_refs
    refs = _shot_refs(self.project, shot, self.root, None)
    if preview:
      refs = [preview["path"], *refs]
    params = {"shot": {"shot_id": shot["shot_id"]},
              "visual_review_key": visual_review_key(self.project, shot, stage),
              "refs": [{"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()} for path in refs]}
    sid = shot["shot_id"]
    _, jobs = store.plan(stage, sid, stage, 123)
    row = store.save(stage, sid, jobs[0], self.root / "refs/hero.png", params)
    store.select(stage, sid, row["id"])
    return row

  def test_visual_brief_and_reference_are_rechecked_without_rerender(self):
    from ai_studio.core.review.quality import CandidateStore
    store = CandidateStore(self.root)
    self.project["quality"] = {"enabled": True}
    shot = self.project["shots"][1]
    prev = self._rendered_selection(store, "preview", shot)
    self._rendered_selection(store, "image", shot, prev)
    first = lambda: build_timeline(self.project, self.root)["shots"][0]
    self.assertEqual(first()["frame_source"], "canonical")
    shot["keyframe_t2i_prompt"] = "New composition"
    self.assertIsNone(first()["image"])
    del shot["keyframe_t2i_prompt"]
    self.project["quality"]["preview_steps"] = 12
    self.assertIsNone(first()["image"])
    del self.project["quality"]["preview_steps"]
    self.assertEqual(first()["frame_source"], "canonical")
    (self.root / "refs/stage.png").write_bytes(b"replacement")
    self.assertIsNone(first()["image"])
    self.assertIn("visual_brief_changed", {i["code"] for i in build_timeline(self.project, self.root)["continuity"]["issues"]})

  def test_export_rechecks_selection_after_timeline_build(self):
    from ai_studio.core.review.quality import CandidateStore
    store = CandidateStore(self.root)
    self.project["quality"] = {"enabled": True}
    self._candidate(store, "image")
    def raced(*args):
      result = build_timeline(*args)
      (self.root / "keyframes/001.png").write_bytes(b"changed during export")
      return result
    with patch("ai_studio.core.review.storyboard.build_timeline", side_effect=raced), self.assertRaisesRegex(ValueError, "重新审核"):
      export_storyboard(self.project, self.root)

  def test_audio_probe_warnings_and_no_implicit_source(self):
    audio = self.root / "track.mp3"
    audio.write_bytes(b"opaque fixture for copy test only")
    self.project["music"] = {"path": str(audio)}
    with patch("ai_studio.core.media.utils.media_dur") as probe:
      timeline = export_storyboard(self.project, self.root)
      probe.assert_not_called()
      self.assertIsNone(timeline["audio"])
    with patch("ai_studio.core.media.utils.media_dur", return_value=10.0):
      timeline = export_storyboard(self.project, self.root, audio_path=audio)
      self.assertEqual(timeline["audio_timing"], {"duration": 10., "difference": .75})
      self.assertIn("audio_timing_mismatch", {i["code"] for i in timeline["continuity"]["issues"]})
      self.assertEqual((self.root / "output/storyboard" / timeline["audio"]).read_bytes(), audio.read_bytes())
    for probe_result in (float("inf"), TimeoutError()):
      with self.subTest(probe=probe_result), patch("ai_studio.core.media.utils.media_dur",
          side_effect=probe_result if isinstance(probe_result, Exception) else None, return_value=probe_result):
        timeline = export_storyboard(self.project, self.root, audio_path=audio)
        self.assertIn("audio_duration_unknown", {i["code"] for i in timeline["continuity"]["issues"]})

  def test_cli_legacy_json_and_invalid_root(self):
    p = self.root / "project.json"
    p.write_text('{"shots":[{"shot_id":1,"duration":4,},],}')
    with patch("builtins.print"):
      self.assertEqual(main([str(self.root), "--report-only"]), 0)
      p.write_text('[]')
      self.assertEqual(main([str(self.root)]), 1)

  @unittest.skipUnless(shutil.which("node"), "requires Node for offline player event simulation")
  def test_player_uses_audio_clock_with_silent_tail_and_seeking(self):
    from ai_studio.core.review.storyboard import _HTML
    timeline = build_timeline(self.project, self.root)
    timeline["audio"] = "fake-audio"
    script = _HTML.rsplit("<script>", 1)[1].split("</script>", 1)[0]
    harness = """
const assert=require("node:assert/strict");
const elements={};let wall=0,nextTick=null,media;
global.performance={now:()=>wall};
global.requestAnimationFrame=f=>{nextTick=f;return 1;};
global.cancelAnimationFrame=()=>{nextTick=null;};
class Element{
  constructor(){this.events={};this.classList={toggle(){}};}
  addEventListener(k,f){this.events[k]=f;}
  appendChild(){} removeAttribute(){}
}
global.document={getElementById:id=>elements[id]??=new Element(),
  createElement:()=>new Element(),createTextNode:x=>x};
global.Audio=class extends Element{
  constructor(){super();this.currentTime=0;this.readyState=0;this.duration=NaN;this.ended=false;media=this;}
  play(){this.ended=false;return Promise.resolve();}pause(){}
};
function advance(delta){wall+=delta;const f=nextTick;nextTick=null;if(f)f(wall);}
"""
    checks = """
range.value=4.5;range.events.input();play.events.click();advance(1000);
assert.equal(t,4.5); // waiting for metadata: no animation drift
media.readyState=1;media.duration=6;media.events.loadedmetadata();assert.equal(media.currentTime,4.5);
advance(3000);assert.equal(t,4.5); // stalled decoder stays on the same frame
media.currentTime=5;advance(50);assert.equal(t,5);assert.equal(active,1);
media.currentTime=6;media.ended=true;advance(100);advance(500);assert.equal(t,6.5);
buttons[0].events.click();assert.equal(t,0);assert.equal(media.currentTime,0);
media.currentTime=2;advance(20);assert.equal(t,2);play.events.click();
advance(4000);assert.equal(t,2);range.value=8;range.events.input();assert.equal(media.currentTime,6);
play.events.click();advance(500);assert.equal(t,8.5);
advance(1000);assert.equal(t,data.total_duration);assert.equal(running,false);
play.events.click();assert.equal(t,0);media.error={};media.events.error();advance(500);assert.equal(t,.5);
"""
    result = subprocess.run([shutil.which("node"), "-"], input=harness +
        "document.getElementById('data').textContent=" + json.dumps(json.dumps(timeline)) +
        ";\n" + script + checks, text=True, capture_output=True, timeout=10)
    self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
  unittest.main()
