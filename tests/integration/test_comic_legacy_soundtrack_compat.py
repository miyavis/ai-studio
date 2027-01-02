"""Regression of pre-upgrade comic audio-bound still/video/export contracts."""
import json
import unittest
from unittest.mock import patch

from ai_studio.core.asset_tasks.flows import flow_intent
from ai_studio.core.media.utils import ffmpeg_bin, ffprobe_bin
from ai_studio.core.music import selected_track
from ai_studio.core.production.pipeline import plan_project
from ai_studio.core.production.director_compose import compose_binding
from ai_studio.web.reads.model import project_snapshot
from ai_studio.web.reads.monitoring.next_actions import next_actions
from tests.integration import test_director_011_delivery as fixtures


@unittest.skipUnless(ffmpeg_bin() and ffprobe_bin(), "requires FFmpeg")
class ComicLegacySoundtrackCompatibility(unittest.TestCase):
    def test_frozen_pre_upgrade_stills_video_and_export_remain_current(self):
        fx = fixtures.DirectorEndToEnd("test_animation_voiceover_and_authorized_bgm_mix")
        fx.setUp()
        self.addCleanup(fx.doCleanups)
        fx.init("comic", {"title": "Legacy", "music": {"duration": 4, "lyrics": "[Instrumental]"},
                          "production": {"flow": {"scenes": [{"id": "s", "shot_ids": [1]}]}},
                          "shots": [fx.shot(1)]})
        fx.audio("bgm.wav", 4, mode="instrumental")
        historical_track = selected_track(fx.root)

        def old_flow(project, root=None):
            flow = flow_intent(project, root)
            if flow and flow["mode"] == "animation" and root is not None:
                flow["background_music"] = selected_track(root, required=False)
            return flow

        with patch("ai_studio.core.asset_tasks.flows.flow_intent", side_effect=old_flow):
            still = fx.render_stills_then_advance()
            video, choices = fx.render_videos()
            fx.approve_visuals(video, choices)
            export = fx.cli("compose", video["plan_id"], "--selection", fixtures.dump(choices),
                            "--destination", "output/legacy.mp4")
            old_binding = compose_binding(fx.root, video["plan_id"], choices, "output/next.mp4")
        self.assertEqual(still["production_flow"]["background_music"], historical_track)
        self.assertEqual(video["production_flow"]["background_music"], historical_track)
        self.assertEqual(flow_intent(json.loads(fx.path.read_bytes()), fx.root)["background_music"], None)

        pinned = [fx.path, fx.root / "output/production/reviews" / still["plan_id"] / "plan.json",
                  fx.root / "output/production/reviews" / video["plan_id"] / "approval.json",
                  fx.root / "output/legacy.mp4"]
        hashes = [fixtures.bytes_sha(f) for f in pinned]
        self.assertEqual(plan_project(fx.root), video)
        self.assertEqual(compose_binding(fx.root, video["plan_id"], choices, "output/next.mp4"), old_binding)
        snapshot = project_snapshot(fx.root)
        self.assertEqual(snapshot["production"]["plan_id"], video["plan_id"])
        self.assertTrue(snapshot["flow"]["visual"]["director_stills"]["verified"])
        self.assertTrue(any(x.get("verified") and x.get("plan_id") == video["plan_id"] and
                            x.get("sha256") == export["sha256"] and x.get("current_soundtrack") is True
                            for x in snapshot["delivery"]["formal_exports"]))
        self.assertEqual([fixtures.bytes_sha(f) for f in pinned], hashes)

        # Replacing music only selects a new approved composition input. The
        # frozen visual contract and old visual art remain exactly the same.
        fx.audio("replacement.wav", 3.5, mode="instrumental", replace=historical_track["approval_id"])
        self.assertEqual(plan_project(fx.root), video)
        next_binding = compose_binding(fx.root, video["plan_id"], choices, "output/next.mp4")
        self.assertNotEqual(next_binding["soundtrack"]["approval_id"], historical_track["approval_id"])
        self.assertEqual(next_binding["selection"], old_binding["selection"])
        self.assertEqual([fixtures.bytes_sha(f) for f in pinned], hashes)

        replaced = project_snapshot(fx.root)
        self.assertEqual(replaced["production"]["plan_id"], video["plan_id"])
        previous = next(x for x in replaced["delivery"]["formal_exports"] if x["sha256"] == export["sha256"])
        self.assertTrue(previous["verified"])
        self.assertTrue(previous["current_plan"])
        self.assertFalse(previous["current_soundtrack"])
        self.assertTrue(any(x["action"] == "director_select_final" for x in next_actions(replaced, fx.root)))
        final = fx.cli("compose", video["plan_id"], "--selection", fixtures.dump(choices),
                       "--destination", "output/new-music.mp4")
        current = project_snapshot(fx.root)
        versions = {x["export_id"]: x for x in current["delivery"]["formal_exports"]}
        self.assertTrue(versions[final["export_id"]]["current_soundtrack"])
        self.assertFalse(versions[export["export_id"]]["current_soundtrack"])
        self.assertFalse(any(x["action"] == "director_select_final" for x in next_actions(current, fx.root)))

    def test_no_music_comic_export_remains_current(self):
        fx = fixtures.DirectorEndToEnd("test_explicit_pi_fl2va_uses_approved_tail_and_preserves_complete_delivery")
        fx.setUp()
        self.addCleanup(fx.doCleanups)
        fx.init("comic", {"title": "No music", "production": {"flow": {"scenes": [{"id": "s", "shot_ids": [1]}]}},
                          "shots": [fx.shot(1)]})
        fx.render_stills_then_advance()
        video, choices = fx.render_videos()
        fx.approve_visuals(video, choices)
        result = fx.cli("compose", video["plan_id"], "--selection", fixtures.dump(choices),
                        "--destination", "output/no-music.mp4")
        snapshot = project_snapshot(fx.root)
        export = next(x for x in snapshot["delivery"]["formal_exports"] if x["sha256"] == result["sha256"])
        self.assertTrue(export["verified"])
        self.assertTrue(export["current_plan"])
        self.assertTrue(export["current_soundtrack"])

    def test_cue_mix_replacement_preserves_visuals_and_historical_export(self):
        from ai_studio.core import soundtrack
        from ai_studio.core.music import import_audio, approve
        from tests.integration.test_soundtrack_011 import cue, fixture

        fx = fixtures.DirectorEndToEnd("test_animation_voiceover_and_authorized_bgm_mix")
        fx.setUp()
        self.addCleanup(fx.doCleanups)
        first = cue("theme", "bgm", "0" * 64, 0, 4)
        first["source"] = {"selected": True}
        fx.init("comic", {"title": "Mix", "music": {"duration": 4, "lyrics": "[Instrumental]"},
                          "production": {"flow": {"scenes": [{"id": "s", "shot_ids": [1]}]},
                                         "soundtrack": {"enabled": True, "cues": [first]}},
                          "shots": [fx.shot(1)]})
        original = fx.audio("theme.wav", 4, mode="instrumental")
        first_mix_plan = soundtrack.plan(fx.root)
        soundtrack.approve(fx.root, first_mix_plan["plan_id"])
        first_mix = soundtrack.mix(fx.root, first_mix_plan["plan_id"])
        fx.render_stills_then_advance()
        video, choices = fx.render_videos()
        fx.approve_visuals(video, choices)
        old = fx.cli("compose", video["plan_id"], "--selection", fixtures.dump(choices),
                     "--destination", "output/old-mix.mp4")
        initial = project_snapshot(fx.root)
        self.assertTrue(initial["delivery"]["formal_exports"][0]["current_soundtrack"])

        replacement = fx.root / "other-tone.wav"
        replacement.write_bytes(fixture(4, 1234))
        candidate = import_audio(fx.root, replacement.name, fixtures.bytes_sha(replacement),
                                 authorized=True, mode="instrumental")
        approve(fx.root, candidate["candidate_id"], candidate["sha256"], replace=True,
                expected_approval_id=original["approval_id"])
        self.assertEqual(plan_project(fx.root), video)
        pending = project_snapshot(fx.root)
        historical = next(x for x in pending["delivery"]["formal_exports"] if x["export_id"] == old["export_id"])
        self.assertTrue(historical["verified"] and historical["current_plan"])
        self.assertFalse(historical["current_soundtrack"])
        self.assertEqual(pending["soundtrack"]["timeline"]["status"], "needs_approval")
        next_mix_plan = soundtrack.plan(fx.root)
        soundtrack.approve(fx.root, next_mix_plan["plan_id"])
        next_mix = soundtrack.mix(fx.root, next_mix_plan["plan_id"])
        self.assertNotEqual(first_mix["sha256"], next_mix["sha256"])
        self.assertEqual(plan_project(fx.root), video)
        new = fx.cli("compose", video["plan_id"], "--selection", fixtures.dump(choices),
                     "--destination", "output/new-mix.mp4")
        versions = {x["export_id"]: x for x in project_snapshot(fx.root)["delivery"]["formal_exports"]}
        self.assertTrue(versions[old["export_id"]]["verified"])
        self.assertFalse(versions[old["export_id"]]["current_soundtrack"])
        self.assertTrue(versions[new["export_id"]]["current_soundtrack"])
