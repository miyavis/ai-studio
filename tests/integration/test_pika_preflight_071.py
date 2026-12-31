"""Offline ComfyUI capability checks used by the formal visual route."""
import unittest

from ai_studio.core.production.routing import _live_checks


class VideoCapabilityTests(unittest.TestCase):
    def test_missing_model_and_node_are_actionable(self):
        graph = {"1": {"class_type": "UNETLoader", "inputs": {"unet_name": "bound-model"}}}
        for spec in ([["bound-model"]], ["COMBO", {"options": ["bound-model"]}]):
            with self.subTest(spec=spec):
                caps = {"UNETLoader": {"input": {"required": {"unet_name": spec}}}}
                _live_checks(caps, graph)
                graph["1"]["inputs"]["unet_name"] = "not-installed"
                try:
                    with self.assertRaisesRegex(ValueError, r"UNETLoader.unet_name"):
                        _live_checks(caps, graph)
                finally:
                    graph["1"]["inputs"]["unet_name"] = "bound-model"
        with self.assertRaisesRegex(ValueError, "missing ComfyUI capability UNETLoader"):
            _live_checks({}, graph)


if __name__ == "__main__":
    unittest.main()
