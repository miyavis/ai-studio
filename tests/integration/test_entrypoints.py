"""Archive regressions for 0.10 media orchestration; current launchers tested separately."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.fixtures import legacy_comic as run_comic
from tests.fixtures import legacy_mv as run_mv


def _mv_project():
    return {
        "review": {"enabled": False},
        "music": {"duration": 9.0, "lyrics": "[verse]\n一句歌词"},
        "shots": [
            {"shot_id": 1, "duration": 4.0, "h3_motion_prompt": "pan"},
            {"shot_id": 2, "duration": 5.0, "h3_motion_prompt": "zoom", "narration": "一句歌词"},
        ],
    }


def _comic_project():
    return {
        "music": {"duration": 120, "lyrics": "[Instrumental]"},
        "shots": [
            {"shot_id": 1, "duration": 5.0, "h3_motion_prompt": "pan"},
            {"shot_id": 2, "duration": 5.0, "h3_motion_prompt": "zoom", "narration": "台词"},
        ],
    }


class EntryPointSmokeTests(unittest.TestCase):
    def test_mv_main_runs_all_stages(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "project.json").write_text(
                json.dumps(_mv_project(), ensure_ascii=False), encoding="utf-8"
            )
            with patch.object(run_mv.sys, "argv", ["ai_studio.cli.run_mv", str(work)]), \
                 patch.object(run_mv, "resolve_target_dir", return_value=work), \
                 patch.object(run_mv, "BASE_DIR", work), \
                 patch("builtins.input", return_value=""), \
                 patch.object(run_mv, "step1_generate_song") as gen, \
                 patch.object(run_mv, "step1c_qc_song") as qc, \
                 patch.object(run_mv, "step1b_prepare", return_value=(Path("song.flac"), [4.0, 5.0])) as prep, \
                 patch.object(run_mv, "render_keyframes") as frames, \
                 patch.object(run_mv, "render_h3_videos") as videos, \
                 patch.object(run_mv, "step4_compose") as compose:
                run_mv._legacy_main()
            gen.assert_called_once()
            qc.assert_called_once()
            prep.assert_called_once()
            frames.assert_called_once()
            videos.assert_called_once()
            compose.assert_called_once()
            self.assertEqual(videos.call_args.args[4], [4.0, 5.0])

    def test_comic_main_runs_all_stages(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "project.json").write_text(
                json.dumps(_comic_project(), ensure_ascii=False), encoding="utf-8"
            )
            with patch.object(run_comic.sys, "argv", ["ai_studio.cli.run_comic"]), \
                 patch.object(run_comic, "resolve_target_dir", return_value=work), \
                 patch.object(run_comic, "BASE_DIR", work), \
                 patch("builtins.input", return_value=""), \
                 patch.object(run_comic, "step1_generate_bgm") as bgm, \
                 patch.object(run_comic, "step1b_generate_voices", return_value=[5.0, 5.0]) as voices, \
                 patch.object(run_comic, "render_keyframes") as frames, \
                 patch.object(run_comic, "render_h3_videos") as videos, \
                 patch.object(run_comic, "_write_comic_subtitles") as subs, \
                 patch.object(run_comic, "step4_compose") as compose:
                run_comic._legacy_main()
            bgm.assert_called_once()
            voices.assert_called_once()
            frames.assert_called_once()
            videos.assert_called_once()
            subs.assert_called_once()
            compose.assert_called_once()

    def test_invalid_project_stops_before_rendering(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "project.json").write_text(json.dumps({"shots": []}), encoding="utf-8")
            with patch.object(run_mv.sys, "argv", ["ai_studio.cli.run_mv", str(work)]), \
                 patch.object(run_mv, "resolve_target_dir", return_value=work), \
                 patch.object(run_mv, "BASE_DIR", work), \
                 patch("builtins.input", return_value=""), \
                 patch.object(run_mv, "step1_generate_song") as gen:
                with self.assertRaises(SystemExit) as ctx:
                    run_mv._legacy_main()
            self.assertEqual(ctx.exception.code, 1)
            gen.assert_not_called()


    def test_failed_shot_returns_nonzero_exit_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "project.json").write_text(
                json.dumps(_mv_project(), ensure_ascii=False), encoding="utf-8"
            )
            with patch.object(run_mv.sys, "argv", ["ai_studio.cli.run_mv", str(work)]), \
                 patch.object(run_mv, "resolve_target_dir", return_value=work), \
                 patch.object(run_mv, "BASE_DIR", work), \
                 patch("builtins.input", return_value=""), \
                 patch.object(run_mv, "step1_generate_song"), \
                 patch.object(run_mv, "step1c_qc_song"), \
                 patch.object(run_mv, "step1b_prepare", return_value=(Path("song.flac"), [4.0, 5.0])), \
                 patch.object(run_mv, "render_keyframes", return_value={1: "success", 2: "success"}), \
                 patch.object(run_mv, "render_h3_videos", return_value={1: "failed", 2: "success"}), \
                 patch.object(run_mv, "step4_compose"):
                with self.assertRaises(SystemExit) as ctx:
                    run_mv._legacy_main()
            self.assertEqual(ctx.exception.code, 1)

    def test_compose_missing_material_raises_instead_of_silent_skip(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(RuntimeError, "缺少"):
                run_mv.step4_compose({}, [{"shot_id": 1}], Path(tmp), [4.0], None)


class ComicBgmCaptionTests(unittest.TestCase):
    """漫剧 BGM 已靠 lyrics=[Instrumental] 声明器乐，caption 里不得再堆否定词。"""

    def test_no_negative_vocal_tags(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(run_comic, "run_acestep", return_value=True) as backend:
                run_comic.step1_generate_bgm(
                    {"duration": 120, "lyrics": "[Instrumental]",
                     "tags": "cinematic orchestral score, warm string swells"},
                    Path(tmp),
                )
        tags = backend.call_args.args[1].lower()
        for banned in ("no vocals", "no singing", "instrumental only"):
            self.assertNotIn(banned, tags)
        self.assertIn("warm string swells", tags)

    def test_music_seed_is_forwarded(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(run_comic, "run_acestep", return_value=True) as backend:
                run_comic.step1_generate_bgm(
                    {"duration": 120, "lyrics": "[Instrumental]", "seed": 20261213},
                    Path(tmp),
                )
        self.assertEqual(backend.call_args.kwargs.get("seed"), 20261213)


if __name__ == "__main__":
    unittest.main()
