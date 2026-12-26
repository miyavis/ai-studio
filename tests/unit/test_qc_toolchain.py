"""QC tools are independent of encode settings and fail closed on provenance change."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ai_studio.core.media import utils
from ai_studio.core.production import qc, director_compose

class QCToolchainTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.ff = self.base / "decoder"
        self.fp = self.base / "probe"
        self.enc = self.base / "encoder"
        self.other = self.base / "alternative"
        for path, data in ((self.ff,b"decoder"),(self.fp,b"probe"),(self.enc,b"encoder"),(self.other,b"second")):
            path.write_bytes(data)
        self.env = {"AI_STUDIO_QC_FFMPEG":str(self.ff), "AI_STUDIO_QC_FFPROBE":str(self.fp), "AI_STUDIO_ENCODE_FFMPEG":str(self.enc)}

    def test_default_existing_discovery_without_environment_override(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(qc,"ffmpeg_bin",return_value="old-ffmpeg"), patch.object(qc,"ffprobe_bin",return_value="old-ffprobe"), patch.object(utils,"ffmpeg_bin",return_value="old-ffmpeg"):
            self.assertEqual(qc.qc_toolchain(), ("old-ffmpeg","old-ffprobe"))
            self.assertEqual(utils.encoding_ffmpeg_bin(),"old-ffmpeg")

    def test_separate_decode_encode_and_exact_scope(self):
        with patch.dict(os.environ, self.env, clear=True), patch.object(qc, "_run", return_value=b"x"*(64*36)) as run:
            tools=qc.qc_toolchain()
            self.assertEqual(tools,(str(self.ff.resolve()),str(self.fp.resolve())))
            original_pin=qc.qc_toolchain_pin(tools)
            with patch.object(director_compose,"run_ffmpeg") as encode:
                director_compose._ff(["-version"])
                self.assertEqual(encode.call_args.kwargs["binary"],str(self.enc.resolve()))
            with qc.use_qc_toolchain(tools), patch.dict(os.environ,{"AI_STUDIO_QC_FFMPEG":str(self.other)}):
                qc._sample_video(self.base/"source.mp4",1.0,3)
                self.assertEqual(run.call_args.args[0][0],str(self.ff.resolve()))
                self.assertNotEqual(original_pin,qc.qc_toolchain_pin(qc.qc_toolchain()))
            qc._sample_video(self.base/"source.mp4",1.0,1)
            self.assertEqual(run.call_args.args[0][0],str(self.ff.resolve()))

    def test_invalid_explicit_tool_is_not_silently_replaced(self):
        with patch.dict(os.environ,self.env|{"AI_STUDIO_QC_FFMPEG":"relative"},clear=True):
            with self.assertRaisesRegex(FileNotFoundError,"AI_STUDIO_QC_FFMPEG"):
                qc.qc_toolchain()
        with patch.dict(os.environ,self.env|{"AI_STUDIO_ENCODE_FFMPEG":str(self.base/"absent")},clear=True):
            with self.assertRaisesRegex(FileNotFoundError,"AI_STUDIO_ENCODE_FFMPEG"):
                utils.encoding_ffmpeg_bin()

if __name__ == "__main__":
    unittest.main()
