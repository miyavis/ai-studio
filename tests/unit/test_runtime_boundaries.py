import subprocess
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import MagicMock, patch

from ai_studio.core.comfy import client, environment, h3_backend, h3_grid, template, transport
from ai_studio.core.music_analysis import local_asr
from ai_studio.core.postprocess import media


class BoundaryTests(unittest.TestCase):
    def test_explicit_endpoint_uses_process_lock(self):
        with patch.object(client, "COMFY_URL", "http://127.0.0.1:9999"):
            self.assertEqual(client.endpoint(), "http://127.0.0.1:9999")

    def test_history_shape(self):
        for data in ([], None, {"p": None}, {"p": {"status": []}}):
            with self.subTest(data=data), patch.object(client, "endpoint", return_value="http://localhost"), \
                    patch.object(client, "_get_json", return_value=data):
                with self.assertRaises(client.ComfyRequestError):
                    client.wait_for_completion("p", 1)

    def test_upload_headers_and_limit(self):
        path = MagicMock()
        path.name = 'a"\r\nb.png'
        path.read_bytes.return_value = b"image"
        with patch.object(client, "endpoint", return_value="http://localhost"), \
                patch.object(client, "_read_response", return_value=b'{"name":"saved"}') as read:
            self.assertEqual(client.upload_image(path), "saved")
            self.assertIn(b'a%22%0D%0Ab.png', read.call_args.args[0].data)
            self.assertEqual(read.call_args.kwargs["max_bytes"], 1 << 20)

    def test_https_ipv6(self):
        url = "https://[::1]:8188"
        def probe(candidate):
            return {"system": {"comfyui_version": "1"}} if candidate == url else {}
        self.assertEqual(environment.choose_local_endpoint([], probe), url)

    def test_timeout_shrinks_across_reads(self):
        http = transport.LoopbackTransport("http://127.0.0.1:8188")
        conn = MagicMock()
        response = conn.getresponse.return_value
        response.status = 200
        response.isclosed.return_value = False
        response.getheader.return_value = None
        response.read1.side_effect = [b"{}", b""]
        with patch.object(http, "_connect", return_value=conn), \
                patch.object(transport.time, "monotonic", side_effect=range(10)):
            self.assertEqual(http(urllib.request.Request(http.base + "/history/p"), 10, "test"), b"{}")
        self.assertEqual([c.args[0] for c in conn.sock.settimeout.call_args_list], [9, 8, 7, 6])

    def test_connection_close_after_exact_length(self):
        from http.server import BaseHTTPRequestHandler, HTTPServer
        from threading import Thread

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response_only(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"{}")

        with HTTPServer(("127.0.0.1", 0), Handler) as server:
            server.timeout = 3
            worker = Thread(target=server.handle_request)
            worker.start()
            http = transport.LoopbackTransport(f"http://127.0.0.1:{server.server_port}")
            result = http(urllib.request.Request(http.base + "/history/p"), 3, "test")
            worker.join(4)
            self.assertEqual(result, b"{}")

    def test_grid_backend_and_roles(self):
        for snap in (h3_grid.snap_h3_frames, h3_grid.snap_h3_frames_nearest, h3_grid.director_render_frames):
            self.assertEqual(snap(999), 362)
        self.assertEqual(h3_backend.select_mv_backend({"shots": None, "mv_frame_mode": None}),
                         h3_backend.select_mv_backend(None))
        for role, bad in (("acestep", "LoadAudio"), ("text_encode", "CR Text"), ("save", "VHS_LoadVideo")):
            self.assertFalse(template.matches({"class_type": bad}, role))

    def test_media_stderr(self):
        failure = subprocess.CalledProcessError(1, "ffmpeg", stderr=b"x"*800 + b"\ninvalid video")
        with patch.object(media.subprocess, "run", side_effect=failure):
            with self.assertRaisesRegex(ValueError, "invalid video") as error:
                media._run("ffmpeg", [])
        self.assertLess(len(str(error.exception)), 500)

    def test_asr_failure_preserves_output(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(local_asr.os.environ):
            model = Path(folder)
            for name in ("config.json", "model.bin", "tokenizer.json"):
                (model / name).touch()
            pcm, output = model / "audio.wav", model / "output.json"
            output.write_bytes(b"old")
            with self.assertRaisesRegex(SystemExit, "PCM"):
                local_asr.main([model, pcm, output])
            pcm.touch()
            fake = MagicMock()
            fake.WhisperModel.return_value.transcribe.side_effect = RuntimeError("offline")
            with patch.dict("sys.modules", faster_whisper=fake):
                with self.assertRaisesRegex(SystemExit, "offline"):
                    local_asr.main([model, pcm, output])
                self.assertEqual(output.read_bytes(), b"old")
                fake.WhisperModel.return_value.transcribe.side_effect = None
                fake.WhisperModel.return_value.transcribe.return_value = ([], None)
                local_asr.main([model, pcm, output])
                self.assertEqual(output.read_bytes(), b"[]")
