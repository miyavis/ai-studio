"""Fixtures for portable/native/AKI layout and read-only capability preflight."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from ai_studio.core.comfy import client
from ai_studio.core.comfy import environment as env

def make_root(path):
    path.mkdir(parents=True, exist_ok=True)
    for file in ("main.py", "folder_paths.py"):
        (path / file).write_text("# fixture", encoding="utf-8")
    for name in ("input", "output"):
        (path / name).mkdir()
    return path

def make_python(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()
    return path

class EnvironmentTests(unittest.TestCase):
    def test_active_portable_and_aki_interpreter_disambiguate_relative_main(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for dirname, py_dir, expected in (("portable","python_embeded","portable"),("ComfyUI-aki-v3.2","python","aki")):
                pkg=root/dirname
                comfy=make_root(pkg/"ComfyUI")
                exe=make_python(pkg/py_dir/"python.exe")
                stats={"system":{"argv":["ComfyUI/main.py"],"comfyui_version":"0.50.0"}}
                layout=env.resolve_layout({}, {}, stats, [exe])
                self.assertEqual(layout.root, comfy.resolve())
                self.assertEqual(layout.output_dir, (comfy/"output").resolve())
                self.assertEqual(layout.input_dir, (comfy/"input").resolve())
                self.assertEqual(layout.kind, expected)

    def test_native_absolute_main_and_separate_input_output_flags(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            comfy=make_root(root/"native")
            custom_in=root/"source";custom_in.mkdir()
            custom_out=root/"results";custom_out.mkdir()
            stats={"system":{"argv":[str(comfy/"main.py"),"--input-directory",str(custom_in),"--output-directory="+str(custom_out)]}}
            layout=env.resolve_layout({}, {}, stats, [])
            self.assertEqual(layout.kind,"native")
            self.assertEqual(layout.input_dir,custom_in.resolve())
            self.assertEqual(layout.output_dir,custom_out.resolve())

    def test_multiple_active_roots_never_guess(self):
        with tempfile.TemporaryDirectory() as tmp:
            a,b=[Path(tmp)/x for x in ("A","B")]
            for root in (a,b):make_root(root/"ComfyUI")
            py=[make_python(x/"python_embeded"/"python.exe") for x in (a,b)]
            with self.assertRaises(ValueError):
                env.resolve_layout({}, {}, {"system":{"argv":["ComfyUI/main.py"]}}, py)

    def test_explicit_config_does_not_invent_input_sibling(self):
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp)/"rendered"; out.mkdir()
            layout=env.resolve_layout({"comfy_output":str(out)}, {}, {}, [])
            self.assertEqual(layout.output_dir,out.resolve())
            self.assertIsNone(layout.input_dir)
            self.assertIsNone(layout.root)

    def test_relative_custom_output_without_process_cwd_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=make_root(Path(tmp)/"ComfyUI")
            with self.assertRaises(ValueError):
                env.resolve_layout({}, {}, {"system":{"argv":[str(root/"main.py"),"--output-directory","other"]}}, [])

    def test_no_root_fails_instead_of_treating_repo_as_output(self):
        with self.assertRaises(ValueError):env.resolve_layout({}, {}, {"system":{"argv":["main.py"]}}, [])

    def test_explicit_input_and_output_paths_and_conflicts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=make_root(Path(tmp)/"ComfyUI")
            other=Path(tmp)/"other";other.mkdir()
            cfg={"comfy_root":str(root),"comfy_input":str(root/"input"),"comfy_output":str(root/"output")}
            self.assertEqual(env.resolve_layout(cfg, {}, {}, []).root,root.resolve())
            with self.assertRaises(ValueError):
                env.resolve_layout(cfg, {}, {"system":{"argv":[str(root/"main.py"),"--output-directory",str(other)]}}, [])

    def test_missing_nodes_and_weights_reported_without_post(self):
        graph={"1":{"class_type":"UNETLoader","inputs":{"unet_name":"wanted.safetensors"}},"2":{"class_type":"MiniMaxH3Director","inputs":{}}}
        caps={"UNETLoader":{"input":{"required":{"unet_name":[["other.safetensors"]]}}}}
        result=env.inspect_graph(graph,caps)
        self.assertIn("MiniMaxH3Director",result["missing_nodes"])
        self.assertEqual(result["missing_models"][0]["value"],"wanted.safetensors")
        with patch.object(client,"_get_json",return_value=caps),patch.object(client,"_read_response") as post:
            with self.assertRaises(ValueError):client.queue_prompt(graph)
            post.assert_not_called()

    def test_dynamic_model_options_and_node_module(self):
        graph={"1":{"class_type":"UNETLoader","inputs":{"unet_name":"wanted.safetensors"}}}
        caps={"UNETLoader":{"python_module":"nodes","input":{"required":{"unet_name":["COMBO",{"options":["wanted.safetensors"]}]}}}}
        result=env.inspect_graph(graph,caps)
        self.assertEqual(result["status"],"ready")
        self.assertEqual(result["node_modules"]["UNETLoader"],"nodes")


    def test_desktop_build_shared_paths_and_hardware(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/"Comfy-Desktop"
            server=make_root(root/"ComfyUI-Installs"/"Production"/"ComfyUI")
            share=root/"ComfyUI-Shared";share.mkdir()
            source=share/"input";source.mkdir()
            target=share/"output";target.mkdir()
            stats={"system":{"comfyui_version":"0.50.0","pytorch_version":"2.9+cu130","ram_total":32*2**30,
                             "argv":[str(server/"main.py"),"--input-directory",str(source),"--output-directory",str(target),
                                     "--use-sage-attention","--use-pytorch-cross-attention","--reserve-vram","1.5",
                                     "--secret-token","private-token"]},
                   "devices":[{"name":"NVIDIA RTX 5070","type":"cuda","vram_total":12*2**30,"vram_free":9*2**30}]}
            layout=env.resolve_layout({}, {}, stats, [])
            self.assertEqual(layout.kind,"desktop-layout")
            self.assertEqual(layout.output_dir,target.resolve())
            self.assertEqual(layout.input_dir,source.resolve())
            hw=env.hardware_profile(stats)
            self.assertEqual(hw["devices"][0]["vram_gib"],12)
            self.assertIn("--reserve-vram=1.5", hw["known_startup_flags"])
            self.assertNotIn("private-token",str(hw))
            self.assertTrue(any("互斥" in x for x in hw["recommendations"]))

    def test_default_or_desktop_alternate_port_only_if_unique(self):
        def stats(url):
            if url.endswith(":8289"):return {"system":{"comfyui_version":"0.50.0"}}
            raise OSError("not reachable")
        self.assertEqual(env.choose_local_endpoint([8289],stats),"http://127.0.0.1:8289")
        with self.assertRaises(ValueError):
            env.choose_local_endpoint([8289],lambda _:{"system":{"comfyui_version":"0.50.0"}})
        self.assertEqual(env.choose_local_endpoint([],stats),"http://127.0.0.1:8188")

    def test_wrong_explicit_output_against_active_default_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=make_root(Path(tmp)/"native")
            other=Path(tmp)/"other";other.mkdir()
            with self.assertRaises(ValueError):
                env.resolve_layout({"comfy_output":str(other)}, {}, {"system":{"argv":[str(root/"main.py")]}}, [])

    def test_queue_refuses_unknown_output_before_post(self):
        graph={"1":{"class_type":"SaveImage","inputs":{}}}
        caps={"SaveImage":{"input":{"required":{}}}}
        with patch.object(client,"_get_json",return_value=caps),patch.object(client,"output_dir",side_effect=ValueError("ambiguous")),patch.object(client,"_read_response") as post:
            with self.assertRaises(ValueError):client.queue_prompt(graph)
            post.assert_not_called()

    def test_doctor_cli_readonly_and_selected_workflow_missing_node(self):
        import contextlib,io,json
        from ai_studio.cli import comfy_doctor
        with tempfile.TemporaryDirectory() as tmp:
            root=make_root(Path(tmp)/"ComfyUI")
            stats={"system":{"comfyui_version":"0.50.0","argv":[str(root/"main.py")]}}
            graph=Path(tmp)/"graph.json";graph.write_text(json.dumps({"1":{"class_type":"MissingCustomNode","inputs":{}}}))
            layout=env.resolve_layout({}, {}, stats, [])
            with patch.object(client,"object_info",return_value={"SaveImage":{}}),patch.object(client,"system_stats",return_value=stats),patch.object(client,"runtime_layout",return_value=layout),patch.object(client,"queue_prompt") as post,contextlib.redirect_stdout(io.StringIO()) as out:
                result=comfy_doctor.main(["--workflow",str(graph),"--json"])
                self.assertEqual(result,2)
                self.assertEqual(json.loads(out.getvalue())["workflows"][str(graph)]["missing_nodes"],["MissingCustomNode"])
                post.assert_not_called()

if __name__=="__main__":unittest.main()
