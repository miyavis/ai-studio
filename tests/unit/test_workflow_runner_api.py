"""The two active backends own their routing. No hidden audio-driven branch."""
import inspect
import unittest
from ai_studio.core.comfy.runner import render_h3_videos


class WorkflowRunnerApiTests(unittest.TestCase):
    def test_route_chosen_by_backend_not_obsolete_keyword(self):
        params = inspect.signature(render_h3_videos).parameters
        self.assertIn("video_mode", params)
        self.assertNotIn("audio_driven", params)


if __name__ == "__main__":
    unittest.main()
