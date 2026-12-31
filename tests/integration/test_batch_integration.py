"""Tests for ComfyUI save-node output prefixes."""
import unittest

from ai_studio.core.comfy import client as cc


class OutputPrefixTests(unittest.TestCase):
    def test_sets_only_save_nodes(self):
        wf = {
            "1": {"class_type": "SaveImage", "inputs": {"filename_prefix": "old"}},
            "2": {"class_type": "SaveAudioAdvanced", "inputs": {"filename_prefix": "old"}},
            "3": {"class_type": "VHS_VideoCombine", "inputs": {"filename_prefix": "old"}},
            "4": {"class_type": "KSampler", "inputs": {"filename_prefix": "keep"}},
        }
        cc.set_output_prefix(wf, "keyframe/001_")
        self.assertEqual(wf["1"]["inputs"]["filename_prefix"], "keyframe/001_")
        self.assertEqual(wf["2"]["inputs"]["filename_prefix"], "keyframe/001_")
        self.assertEqual(wf["3"]["inputs"]["filename_prefix"], "keyframe/001_")
        self.assertEqual(wf["4"]["inputs"]["filename_prefix"], "keep")
