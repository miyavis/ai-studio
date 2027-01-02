"""Only synthetic project trees and existing immutable review builders."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

from ai_studio.core.review.quality import CandidateStore, QualityPending, approve_storyboard, ensure_storyboard_review
from ai_studio.core.review.storyboard import export_storyboard
from tests.integration import test_asset_commands, test_production_integration
from tests.link_fixtures import linked_path
from ai_studio.web.reads.model import (
    discover_projects, load_project, observation_revision, open_media, project_outline, project_snapshot, resolve_media,
    resolve_project, state_revision,
)


def tree(root):
    """Compare bytes and names, not access times, to catch writes made by GET."""
    return {p.relative_to(root).as_posix(): p.read_bytes() if p.is_file() else None
            for p in root.rglob("*")}


class WorkbenchReadTests(unittest.TestCase):
    def setUp(self):
        store = tempfile.TemporaryDirectory()
        self.addCleanup(store.cleanup)
        self.sandbox = Path(store.name)
        self.projects = self.sandbox / "projects"
        self.project = self.projects / "mv" / "歌曲"
        self.data = {"title": "合成测试", "shots": [{"shot_id": 1, "duration": 2}]}
        self.write(self.project, self.data)

    def write(self, project, data):
        project.mkdir(parents=True, exist_ok=True)
        (project / "project.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def test_only_directory_determines_short_category(self):
        self.write(self.project, dict(self.data, creative_brief={"format": "short-film"}))
        folder = self.project / "output/delivery"
        folder.mkdir(parents=True)
        (folder / "short-preview.json").write_bytes(b"{}")
        row = discover_projects(self.projects)[0]
        self.assertEqual(row["category"], "mv")
        self.assertNotIn("short_film", row)
        self.assertEqual(project_outline(self.project)["category"], "mv")
        self.assertEqual(project_snapshot(self.project)["category"], "mv")
        episode = self.projects / "comic/short/episode"
        self.write(episode, self.data)
        self.assertEqual(project_snapshot(episode)["category"], "comic")

    def test_short_have_their_own_directory_and_share_mv_production(self):
        from ai_studio.cli.workbench_status import _summary
        short = self.projects / "short" / "歌曲"
        self.write(short, self.data)
        original = tree(self.projects)
        rows = {r["id"]: r for r in discover_projects(self.projects)}
        self.assertEqual(rows["mv/歌曲"]["category"], "mv")
        self.assertEqual(rows["short/歌曲"]["category"], "short")
        self.assertEqual(project_outline(short)["category"], "short")
        snapshot = project_snapshot(resolve_project(self.projects, "short/歌曲"))
        summary = _summary(snapshot)
        self.assertEqual((summary["category"],summary["kind"]), ("short","mv"))
        self.assertEqual(summary["timeline_evidence"]["delivery"],snapshot["timeline_evidence"]["delivery"])
        self.assertEqual(summary["delivery"]["formal_status"],"none")
        self.assertEqual(tree(self.projects),original)
        with self.assertRaises(ValueError):
            resolve_project(self.projects, "short/歌曲/第一集")
        with self.assertRaises(ValueError):
            resolve_project(self.projects, "shorts/歌曲")

    def picture(self, rel, color="steelblue", project=None):
        media = (project or self.project) / rel
        media.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (8, 8), color).save(media)
        return media

    def test_outline_is_authored_text_without_media_or_planning(self):
        self.data.update(creative_brief={"story": ["scene one"], "meeting": {"token": "private", "map": "coast"},
                                         "unrelated": "omitted"},
                         music={"lyrics": "verse", "path": "C:/outside/song.wav"})
        self.write(self.project, self.data)
        before = tree(self.project)
        with patch("ai_studio.web.reads.model._observed", side_effect=AssertionError), \
                patch("ai_studio.web.reads.paths.inventory", side_effect=AssertionError):
            outline = project_outline(self.project)
        self.assertTrue(outline["outline"])
        self.assertEqual(outline["counts"], {"shots": 1})
        self.assertEqual(outline["shots"], self.data["shots"])
        self.assertEqual(outline["project"]["creative_brief"], {"story": ["scene one"], "meeting": {"map": "coast"}})
        self.assertNotIn("outside", json.dumps(outline))
        self.assertFalse({"media", "production", "candidates", "observation_revision"} & outline.keys())
        self.assertEqual(tree(self.project), before)

    def test_screenplay_confirmation_is_bound_to_exact_authored_script(self):
        project = self.projects / "comic" / "series" / "episode"
        script = {"title": "episode", "status": "review_required", "duration_seconds": 2,
                  "source_sha256": "a" * 64, "shots": [{"number": 1, "description": "first scene"}]}
        data = {**self.data, "screenplay": script}
        self.write(project, data)
        raw = (project / "project.json").read_bytes()
        self.assertEqual(project_snapshot(project)["project"]["screenplay"]["status"], "review_required")
        previous = observation_revision(project)
        digest = hashlib.sha256(json.dumps(script, sort_keys=True, ensure_ascii=True,
                                           separators=(",", ":"), allow_nan=False).encode("ascii")).hexdigest()
        receipt = project / "output" / "director" / "screenplay" / (digest + ".json")
        receipt.parent.mkdir(parents=True)
        record = {"schema_version": 1, "screenplay_sha256": digest, "decision": "confirmed",
                  "confirmed_at": "2026-12-27T07:28:25Z", "source_message_id": "explicit-user-reply"}
        receipt.write_text(json.dumps(record), encoding="utf-8")
        before = tree(project)
        snapshot = project_snapshot(project)
        self.assertEqual(snapshot["project"]["screenplay"]["status"], "confirmed")
        self.assertEqual(project_outline(project)["project"]["screenplay"]["status"], "confirmed")
        self.assertNotEqual(snapshot["observation_revision"], previous)
        self.assertEqual(tree(project), before)
        self.assertEqual((project / "project.json").read_bytes(), raw)
        receipt.write_text(json.dumps({**record, "screenplay_sha256": "b" * 64}), encoding="utf-8")
        self.assertEqual(project_snapshot(project)["project"]["screenplay"]["status"], "review_required")
        receipt.write_text(json.dumps(record), encoding="utf-8")
        script["shots"][0]["description"] = "revised scene"
        self.write(project, data)
        self.assertEqual(project_outline(project)["project"]["screenplay"]["status"], "review_required")

    def test_project_depth_and_project_id_validation(self):
        self.write(self.projects / "comic" / "剧", self.data)
        self.write(self.projects / "comic" / "剧" / "第一集", self.data)
        self.write(self.projects / "comic" / "剧" / "第一集" / "extra", self.data)
        self.write(self.projects / "mv" / "歌曲" / "extra", self.data)
        self.write(self.projects / "other" / "name", self.data)
        self.assertEqual([row["id"] for row in discover_projects(self.projects)],
                         ["comic/剧", "comic/剧/第一集", "mv/歌曲"])
        self.assertEqual(resolve_project(self.projects, "mv/歌曲"), self.project)
        for path in ("./mv/歌曲", "mv/../comic/剧", "mv//歌曲", "mv/歌曲/",
                     "mv\\歌曲", "C:/mv/歌曲", "/mv/歌曲", "mv/歌曲/extra", "mv/NUL"):
            with self.subTest(path=path), self.assertRaises((ValueError, OSError)):
                resolve_project(self.projects, path)

    def test_project_directory_and_manifest_symlinks(self):
        linked_path(self.projects / "mv" / "link", self.project)
        elsewhere = self.sandbox / "elsewhere"
        self.write(elsewhere, self.data)
        (self.projects / "mv" / "other").mkdir()
        linked_path(self.projects / "mv" / "other" / "project.json", elsewhere / "project.json", fixed_file=True)
        self.assertEqual([row["id"] for row in discover_projects(self.projects)], ["mv/歌曲"])
        for name in ("mv/link", "mv/other"):
            with self.assertRaises(ValueError):
                resolve_project(self.projects, name)

    def test_strict_json_and_original_hash(self):
        source = self.project / "project.json"
        raw = b'\xef\xbb\xbf{"shots": [], "title": "utf8"}\n'
        source.write_bytes(raw)
        data, revision = load_project(self.project)
        self.assertEqual(revision, hashlib.sha256(raw).hexdigest())
        self.assertEqual(data["title"], "utf8")
        for bad in (b'{"same":0,"same":1}', b'{"bad":NaN}', b'{"bad":1e999}', b'{"bad":"\\ud800"}',
                    b'[]', b'{"bad":' + b"["*60 + b"0" + b"]"*60 + b"}", b"\xff",
                    b" " * ((8 << 20) + 8)):
            with self.subTest(bad_len=len(bad)):
                source.write_bytes(bad)
                with self.assertRaises(ValueError):
                    load_project(self.project)

    def test_media_inventory_allowlist_and_no_writes(self):
        reference = self.picture("refs/参考图.png")
        explicit = self.picture("custom/视角.png")
        self.picture("private/unknown.png")
        self.picture("refs/api_key.png")
        (self.project / "refs" / "fake.png").write_text("<script>alert(1)</script>")
        (self.project / "refs" / "source.py").write_text("print('no')")
        (self.project / "refs" / "vector.svg").write_text("<svg/>")
        self.data["visual_assets"] = {"scenes": {"lobby": {"references": [{"path": "custom\\视角.png"}]}}}
        self.write(self.project, self.data)
        before = tree(self.projects)
        snap = project_snapshot(self.project)
        self.assertEqual({row["path"] for row in snap["media"]}, {"refs/参考图.png", "custom/视角.png"})
        self.assertEqual(snap["project"]["visual_assets"]["scenes"]["lobby"]["references"][0]["path"], "custom/视角.png")
        self.assertEqual(resolve_media(self.project, "refs/参考图.png"), reference)
        with open_media(self.project, "custom/视角.png") as (stream, stat):
            self.assertEqual(stream.read(), explicit.read_bytes())
            self.assertEqual(stat.st_size, explicit.stat().st_size)
        for rel in ("/etc/thing.png", "../elsewhere.png", "C:/foo.png", "refs\\参考图.png",
                    "refs/./参考图.png", "refs/", "refs/source.py", "refs/vector.svg", "refs/fake.png",
                    "refs/api_key.png", "private/unknown.png"):
            with self.subTest(rel=rel), self.assertRaises((ValueError, OSError)):
                resolve_media(self.project, rel)
        self.assertEqual(before, tree(self.projects))

    def test_media_rejects_symlink_and_hardlink(self):
        source = self.picture("refs/source.png")
        linked_path(self.project / "refs" / "regular-looking.png", source, fixed_file=True)
        linked_path(self.project / "assets", source.parent)
        hard = self.project / "refs" / "hard.png"
        try:
            os.link(source, hard)
        except (NotImplementedError, OSError):
            self.skipTest("hard links unavailable on this test host")
        for rel in ("refs/source.png", "assets/source.png", "refs/regular-looking.png", "refs/hard.png"):
            with self.subTest(rel=rel), self.assertRaises(ValueError):
                resolve_media(self.project, rel)
        self.assertEqual(project_snapshot(self.project)["media"], [])

    def test_external_legacy_reference_is_not_read_and_not_disclosed(self):
        external = self.picture("outside.png", project=self.sandbox)
        self.data.update({
            "quality": {"enabled": True, "storyboard_review": True},
            "character_ref_image": str(external),
            "production": {"api_key": "do-not-publish", "note": "report at D:\\private folder\\source.log"},
        })
        self.write(self.project, self.data)
        with patch("ai_studio.core.review.quality._resolve_reference", side_effect=AssertionError("external read")):
            snap = project_snapshot(self.project)
        rendered = json.dumps(snap)
        self.assertNotIn(str(self.sandbox), rendered)
        self.assertNotIn("private folder", rendered)
        self.assertNotIn("do-not-publish", rendered)
        self.assertEqual(snap["quality"]["status"], "blocked")

    def real_still_record(self, store, stage, candidate_source, *, shot=None, anchor=None):
        from ai_studio.core.cache.render import workflow_signature
        from ai_studio.core.comfy.client import BASE_DIR
        from ai_studio.core.review.quality import _frame_context

        wf = BASE_DIR / "workflows" / "image" / "t2i_comic_api.json"
        shot = shot if shot is not None else self.data["shots"][0]
        sid, context, base_seed, params, *_ = _frame_context(
            self.data, shot, store.root / "keyframes", "comic", stage, store, workflow_signature(wf), anchor
        )
        _, jobs = store.plan(stage, sid, context, base_seed)
        return store.save(stage, sid, jobs[0], candidate_source, {**params, "render": {"seed": jobs[0]["seed"]}})

    def test_quality_selection_and_real_existing_preview_timeline(self):
        self.data["quality"] = {"enabled": True}
        self.write(self.project, self.data)
        preview = self.picture("refs/cell.png")
        store = CandidateStore(self.project)
        row = self.real_still_record(store, "preview", preview)
        snap = project_snapshot(self.project)
        self.assertEqual(snap["candidates"][0]["status"], "needs_review")
        self.assertEqual(snap["candidates"][0]["request_attempt"], 0)
        self.assertTrue(snap["candidates"][0]["selectable"])
        self.assertEqual(snap["storyboard"]["status"], "not_generated")
        store.select("preview", 1, row["id"])
        export_storyboard(self.data, self.project)
        before = tree(self.projects)
        snap = project_snapshot(self.project)
        self.assertEqual(snap["candidates"][0]["status"], "selected")
        self.assertEqual(snap["storyboard"]["status"], "available")
        self.assertTrue(snap["storyboard"]["timeline"]["shots"][0]["image"].startswith("output/storyboard/assets/"))
        self.assertEqual(snap["state_revision"], state_revision(self.project))
        self.assertEqual(before, tree(self.projects))
        store.retry("preview", 1, "composition")
        stale = project_snapshot(self.project)
        self.assertEqual(stale["revision"], snap["revision"])
        self.assertNotEqual(stale["state_revision"], snap["state_revision"])
        self.assertEqual(stale["candidates"][0]["status"], "history")
        self.assertEqual(next(x for x in stale["quality"]["stages"] if x["stage"] == "preview")["status"], "stale")
        row["path"].write_bytes(b"tampered")
        self.assertEqual(project_snapshot(self.project)["candidates"][0]["status"], "invalid_or_unavailable")

    def test_generated_anchor_tail_video_verified_and_selectable(self):
        from ai_studio.core.cache.render import fingerprint, stable_seed, workflow_signature
        from ai_studio.core.comfy import client as comfy
        from ai_studio.core.comfy.runner.video_plan import plan_shot
        from ai_studio.core.review.quality import context_id

        comic = self.projects / "comic" / "剧" / "一集"
        shot = self.data["shots"][0]
        shot.update(keyframe_t2i_prompt="Silver courier in a quiet hall",
                    keyframe_end_t2i_prompt="Silver courier looks at a window",
                    h3_motion_prompt="The courier looks toward the window")
        self.data.update({"production_kind": "comic", "h3_backend": "pi_h3_fl2va",
                          "character_anchor": "silver courier", "quality": {"enabled": True}})
        self.write(comic, self.data)
        source = self.picture("refs/cell.png", project=comic)
        store = CandidateStore(comic)

        def card(stage):
            return next(row for row in project_snapshot(comic)["candidates"] if row["stage"] == stage)

        anchor = self.real_still_record(store, "anchor", source)
        self.assertTrue(card("anchor")["selectable"])
        store.select("anchor", 0, anchor["id"])
        anchor_file = store.promote(anchor, comic / "character_ref.png")
        store.approve_reference(anchor_file)
        self.assertEqual(card("anchor")["status"], "selected")
        preview = self.real_still_record(store, "preview", source, anchor=anchor_file)
        store.select("preview", 1, preview["id"])
        image = self.real_still_record(store, "image", source, anchor=anchor_file)
        store.select("image", 1, image["id"])
        store.promote(image, comic / "keyframes" / "001.png")
        tail = self.real_still_record(store, "tail", source)
        self.assertTrue(card("tail")["selectable"])
        store.select("tail", 1, tail["id"])
        store.promote(tail, comic / "keyframes" / "001_end.png")
        self.assertEqual(card("tail")["status"], "selected")
        (comic / "output" / "镜头时长.json").write_text("[2]", encoding="utf-8")
        video_sig = workflow_signature(comfy.BASE_DIR / "workflows" / "video" / "h3_api.json")
        video_plan = plan_shot(
            shot, project=self.data, dur=2.0, video_mode="fl2va", keyframes_dir=comic / "keyframes",
            out_dir=comic / "output", quality_store=store, character_anchor=self.data["character_anchor"],
            character_ref_path=anchor_file, identity_image_sig="", wf_sig=video_sig,
            refine_sig=fingerprint(json.dumps(comfy.REFINE_CFG, sort_keys=True, ensure_ascii=False)),
            reference_audio_path=None, reference_audio_relation={}, shot_audio_offset=0,
        )
        base = stable_seed("quality-video", 1)
        _, jobs = store.plan("video", 1, context_id(video_plan.fingerprint, base), base)
        synthetic = comic / "refs" / "test.mp4"
        synthetic.write_bytes(b"\x00\x00\x00\x18ftypisom" + b"synthetic container header")
        video = store.save("video", 1, jobs[0], synthetic, video_plan.quality)
        self.assertTrue(card("video")["selectable"])
        store.select("video", 1, video["id"])
        self.assertEqual(card("video")["status"], "selected")
        shot["h3_motion_prompt"] = "Different motion brief"
        self.write(comic, self.data)
        self.assertFalse(card("video")["selectable"])
        self.assertEqual(card("video")["status"], "stale")

    def test_formal_storyboard_freeze_readiness_uses_strict_shared_gate(self):
        self.data["quality"] = {"enabled": True, "storyboard_review": True}
        self.data["shots"][0]["keyframe_t2i_prompt"] = "Courier walks"
        self.write(self.project, self.data)
        missing = project_snapshot(self.project)["storyboard"]
        self.assertFalse(missing["can_review"])
        self.assertEqual(missing["formal_status"], "not_generated")
        self.assertIn("实际镜长", missing["blocked_reasons"][0])

        source = self.picture("refs/cell.png")
        store = CandidateStore(self.project)
        row = self.real_still_record(store, "preview", source)
        timing = self.project / "output" / "镜头时长.json"
        timing.write_text("[2]", encoding="utf-8")
        waiting = project_snapshot(self.project)["storyboard"]
        self.assertFalse(waiting["can_review"])
        self.assertIn("已选分镜图", waiting["blocked_reasons"][0])
        store.select("preview", 1, row["id"])
        before = tree(self.project)
        ready = project_snapshot(self.project)["storyboard"]
        self.assertTrue(ready["can_review"])
        self.assertEqual(ready["formal_status"], "not_generated")
        self.assertNotIn("review_id", ready)
        self.assertEqual(before, tree(self.project))

        source_mtime = (self.project / "project.json").stat().st_mtime
        os.utime(timing, (source_mtime - 1, source_mtime - 1))
        stale_timing = project_snapshot(self.project)["storyboard"]
        self.assertFalse(stale_timing["can_review"])
        self.assertIn("早于", stale_timing["blocked_reasons"][0])
        timing.write_text("[2]", encoding="utf-8")
        from ai_studio.core.review import quality
        from ai_studio.web.reads.evidence.storyboard import prepare_workbench_storyboard
        result = prepare_workbench_storyboard(self.project, self.data)
        with self.assertRaises(quality.QualityPending):
            quality.ensure_storyboard_review(self.data, self.project, [2])
        frozen = project_snapshot(self.project)["storyboard"]
        self.assertEqual(frozen["review_id"], result.review_id)
        self.assertEqual(frozen["formal_status"], "awaiting_approval")
        self.assertFalse(frozen["can_review"])
        self.assertFalse((self.project / "output/review/quality/storyboard.json").exists())

        # Changing the actual duration creates a new review ID, not an approval.
        timing.write_text("[3]", encoding="utf-8")
        stale = project_snapshot(self.project)["storyboard"]
        self.assertEqual(stale["formal_status"], "stale")
        self.assertTrue(stale["can_review"])

    def test_formal_storyboard_requires_exact_local_frozen_timeline(self):
        self.data["quality"] = {"enabled": True, "storyboard_review": True}
        self.write(self.project, self.data)
        source = self.picture("refs/cell.png")
        store = CandidateStore(self.project)
        _, jobs = store.plan("preview", 1, "test-context", 42)
        row = store.save("preview", 1, jobs[0], source)
        store.select("preview", 1, row["id"])
        with self.assertRaises(QualityPending):
            ensure_storyboard_review(self.data, self.project)
        waiting = project_snapshot(self.project)["storyboard"]
        self.assertEqual(waiting["status"], "awaiting_approval")
        self.assertFalse(waiting["can_review"])
        self.assertTrue(waiting["evidence"]["complete"])
        image = waiting["evidence"]["media"][0]["path"]
        self.assertEqual(waiting["timeline"]["shots"][0]["image"], image)
        proof = resolve_media(self.project, image)
        self.assertEqual(hashlib.sha256(proof.read_bytes()).hexdigest(), waiting["evidence"]["media"][0]["sha256"])
        approve_storyboard(self.data, self.project, waiting["review_id"])
        self.assertEqual(project_snapshot(self.project)["storyboard"]["status"], "approved")
        (self.project / waiting["source"]).write_text('{"shots":[]}')
        changed = project_snapshot(self.project)["storyboard"]
        self.assertEqual(changed["status"], "stale")
        self.assertNotIn("evidence", changed)

    def test_mv_and_comic_flow_use_real_intent(self):
        comic = self.projects / "comic" / "剧" / "一集"
        self.data["production"] = {"enabled": True, "kind": "mv", "asset_tasks": {"enabled": True}, "flow": {"enabled": True, "mode": "mv",
            "sections": [{"id": "intro", "start_seconds": 0, "end_seconds": 2, "label": "just staging"}]}}
        self.write(self.project, self.data)
        snapshot = project_snapshot(self.project)
        self.assertEqual(snapshot["kind"], "mv")
        self.assertEqual(snapshot["flow"]["mode"], "mv")
        self.assertFalse(snapshot["flow"]["intent"]["formal_ready"])
        self.assertTrue(snapshot["flow"]["intent"]["blocked_reasons"])
        self.assertNotIn(str(self.sandbox), json.dumps(snapshot))
        self.data["production"] = {"enabled": True, "kind": "comic", "asset_tasks": {"enabled": True}, "flow": {"enabled": True, "mode": "animation",
            "scenes": [{"id": "intro", "label": "A set", "shot_ids": [1]}]}}
        self.data["shots"][0]["production"] = {"dialogue": {"mode": "none"}}
        self.write(comic, self.data)
        snapshot = project_snapshot(comic)
        self.assertEqual(snapshot["kind"], "comic")
        self.assertEqual(snapshot["flow"]["mode"], "animation")
        self.assertEqual(snapshot["flow"]["intent"]["timeline"]["scenes"][0]["shot_ids"], [1])

    def test_evidence_scan_checks_each_leaf_and_rejects_nested_projects(self):
        from ai_studio.web.reads import paths
        folder = self.project / "output/production/reviews"
        folder.mkdir(parents=True)
        leaf = folder / "approval.json"
        leaf.write_text("{}", encoding="utf-8")
        sources = [("output/production", True)]
        versions = dict(paths.check_evidence(self.project, sources))
        self.assertEqual(versions["output/production/reviews/approval.json"], paths._version(leaf.lstat()))
        (folder / "project.json").write_text("{}", encoding="utf-8")
        with self.assertRaises(paths.ReadBoundary):
            paths.check_evidence(self.project, sources)

    def test_nested_project_media_cannot_escape_its_own_namespace(self):
        self.write(self.project / "assets" / "nested", self.data)
        self.picture("assets/nested/cell.png")
        with self.assertRaises(ValueError):
            resolve_media(self.project, "assets/nested/cell.png")
        self.assertNotIn("assets/nested/cell.png", {row["path"] for row in project_snapshot(self.project)["media"]})

    def test_read_existing_asset_attempt_and_approval_then_invalid_state(self):
        fixture = test_asset_commands.AssetWorkflowTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        tid = fixture.ids()["hero"]
        record = fixture.render(tid, "lightsteelblue")
        aid = record["attempt_id"]
        base = project_snapshot(fixture.root)
        candidate = next(row for row in base["candidates"] if row["id"] == aid)
        self.assertEqual(candidate["status"], "needs_review")
        task = next(row for row in base["asset_tasks"]["tasks"] if row["task_id"] == tid)
        self.assertIn("editable_prompt", task)
        self.assertNotIn("approval_id", candidate)
        review = fixture.command("review", tid, aid)
        before = tree(fixture.root)
        pending = next(row for row in project_snapshot(fixture.root)["candidates"] if row["id"] == aid)
        self.assertEqual(pending["approval_id"], review["approval_id"])
        self.assertEqual(before, tree(fixture.root))
        fixture.command("approve", tid, aid, review["approval_id"])
        approved = project_snapshot(fixture.root)
        self.assertEqual(approved["candidates"][0]["status"], "approved")
        self.assertNotEqual(base["state_revision"], approved["state_revision"])

    def test_existing_production_candidate_and_stale_plan(self):
        fx = test_production_integration.ProductionIntegrationTests()
        fx.setUp()
        self.addCleanup(fx.doCleanups)
        idle = project_snapshot(fx.root)
        self.assertEqual(idle["production"]["shots"][0]["candidate_status"], "not_generated")
        self.assertEqual(idle["production"]["approval_status"], "review_required")
        pid = fx.approve()
        with patch("ai_studio.core.production.routing.LocalVisualClient", return_value=fx.service):
            receipt = fx.cli("render", 1, pid)
        before = tree(fx.root)
        stored = project_snapshot(fx.root)
        self.assertEqual(stored["production"]["approval_status"], "approved")
        self.assertEqual(stored["production"]["evidence"]["media"][0]["path"], "frame.png")
        cand = next(row for row in stored["candidates"] if row["type"] == "production")
        self.assertEqual(cand["attempt_id"], receipt["attempt_id"])
        self.assertEqual(cand["status"], "needs_human_qc")
        self.assertEqual(before, tree(fx.root))
        fx.project["title"] = "Snapshot revision changed"
        fx.save()
        stale = project_snapshot(fx.root)
        self.assertNotEqual(stale["production"]["plan_id"], pid)
        self.assertEqual(stale["candidates"][0]["status"], "stale")

    def test_submitted_is_recoverable_only_under_current_approved_plan(self):
        from ai_studio.core.production.pipeline import render_shot
        fx = test_production_integration.ProductionIntegrationTests()
        fx.setUp()
        self.addCleanup(fx.doCleanups)
        pid = fx.approve()
        with patch.object(fx.service, "wait", side_effect=OSError("offline after accepting job")):
            accepted = render_shot(fx.root, 1, pid, client=fx.service)
        self.assertEqual(accepted["status"], "submitted")
        before = tree(fx.root)
        state = project_snapshot(fx.root)["production"]
        self.assertEqual(state["shots"][0]["latest_attempt"]["attempt_id"], accepted["attempt_id"])
        self.assertTrue(state["shots"][0]["recoverable"])
        self.assertTrue(state["unresolved_attempts"][0]["recoverable"])
        self.assertEqual(before, tree(fx.root))
        fx.project["title"] = "New plan, same effect"
        fx.save()
        fx.approve()
        state = project_snapshot(fx.root)["production"]
        self.assertNotEqual(state["plan_id"], pid)
        self.assertEqual(state["unresolved_attempts"][0]["plan_id"], pid)
        self.assertFalse(state["unresolved_attempts"][0]["recoverable"])

    def test_unavailable_output_symlink_does_not_run_flow_planner(self):
        self.data["production"] = {"enabled": True, "flow": {"enabled": True, "mode": "mv"}}
        self.write(self.project, self.data)
        outside = self.sandbox / "outside"
        outside.mkdir()
        (self.project / "output").mkdir()
        linked_path(self.project / "output" / "production", outside)
        with patch("ai_studio.core.asset_tasks.flows.plan_flow", side_effect=AssertionError("unsafe reads")):
            overview = project_snapshot(self.project)
        self.assertEqual(overview["production"]["status"], "blocked")
        self.assertEqual(overview["flow"]["status"], "blocked")

    def test_media_observation_tracks_add_edit_delete_without_opening_bytes(self):
        previous = project_snapshot(self.project)
        media = self.picture("refs/sub/angle.png")
        added = project_snapshot(self.project)
        self.assertEqual(previous["state_revision"], added["state_revision"])
        self.assertNotEqual(previous["media_revision"], added["media_revision"])
        self.assertEqual(added["observation_revision"], observation_revision(self.project))
        self.picture("refs/sub/angle.png", color="lime")
        changed = project_snapshot(self.project)
        self.assertNotEqual(added["media_revision"], changed["media_revision"])
        self.assertNotEqual(added["media"][0]["version"], changed["media"][0]["version"])
        with patch("ai_studio.web.reads.paths.open_media_file", side_effect=AssertionError("poll must not open media")), \
             patch("ai_studio.web.reads.paths.file_digest", side_effect=AssertionError("poll must not hash media")):
            self.assertEqual(changed["observation_revision"], observation_revision(self.project))
            media.unlink()
            self.assertEqual(previous["observation_revision"], observation_revision(self.project))

    def test_declared_reference_approval_and_derived_anchor_boundary(self):
        self.data.update(quality={"enabled": True}, character_anchor="courier",
                         character_ref_image="refs/hero.png")
        self.write(self.project, self.data)
        media = self.picture("refs/hero.png")
        record = project_snapshot(self.project)["quality"]["reference"]
        self.assertTrue(record["needs_approval"])
        self.assertFalse(record["approved"])
        self.assertEqual(record["status"], "awaiting_approval")
        self.assertEqual(record["path"], "refs/hero.png")
        self.assertEqual(record["sha256"], hashlib.sha256(media.read_bytes()).hexdigest())
        store = CandidateStore(self.project)
        store.approve_reference(media)
        current = project_snapshot(self.project)["quality"]["reference"]
        self.assertTrue(current["approved"])
        self.assertFalse(current["needs_approval"])
        self.picture("refs/hero.png", color="coral")
        self.assertTrue(project_snapshot(self.project)["quality"]["reference"]["needs_approval"])
        del self.data["character_ref_image"]
        self.write(self.project, self.data)
        self.picture("character_ref.png")
        self.assertTrue(project_snapshot(self.project)["quality"]["reference"]["needs_approval"])
        store.plan("anchor", 0, "prior-generated-context", 1)
        self.assertNotIn("reference", project_snapshot(self.project)["quality"])

    def test_metadata_polling_does_not_hash_candidates_or_call_planners(self):
        self.picture("keyframes/001.png")
        first = state_revision(self.project)
        self.picture("keyframes/001.png", color="red")
        with patch("ai_studio.web.reads.paths.file_digest", side_effect=AssertionError("do not hash media")), \
             patch("ai_studio.core.asset_tasks.flows.plan_flow", side_effect=AssertionError("do not plan")):
            self.assertNotEqual(first, state_revision(self.project))


if __name__ == "__main__":
    unittest.main()
