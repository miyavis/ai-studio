"""Reviewed built-in still recipes for director project initialization.

Registration is not a model license, approval or claim of hardware availability.
Only the exact bundled graph bytes are installable; no remote templates are read.
"""
from __future__ import annotations


def _binding(node, field):
    return {"node": str(node), "input": field}


def _image(file, digest, version, *, qwen=False, negative=False,
           images=None, control=None):
    binds = {
        "prompt": _binding(4, "prompt" if qwen else "text"),
        "width": _binding(5, "width"),
        "height": _binding(5, "height"),
        "seed": _binding(6, "seed"),
    }
    if negative:
        binds["negative_prompt"] = _binding(4, "negative_prompt")
    for name, node in (images or {}).items():
        binds[name] = _binding(node, "image")
    if control is not None:
        for label, port in (("control_strength", "strength"),
                            ("control_start_percent", "start_percent"),
                            ("control_end_percent", "end_percent")):
            binds[label] = _binding(control, port)
    return {"version": version, "path": "workflows/" + file + ".json",
            "sha256": digest, "bindings": binds,
            "output": {"node": "8", "key": "images", "media_type": "image"}}


def pruna_registrations():
    """PrunaAI v0.2 standard adapter, restricted to the reviewed 0–3 input graphs."""
    pins = (
        "d910f218c947d5fbcecdde2bf34f213af57af78a58679244fccfa07155630390",
        "7f31b90ad3ccaecc97dfba4b002caf6ef7e7e0640d7990947d7602b593aaa621",
        "270f833b1c275bbe046c0bc35070974c85f6fb0f97a642a25cc0bbf4242a65af",
        "8f4de8f02b87d681121bb1c8afb80273f6e65246142cf38b23ffad34e7b2dc46",
    )
    routes = {}
    for count, pin in enumerate(pins):
        name = f"ref-{count}" if count else "still"
        recipe = _image(f"production_qwen_pruna_6step_ref_{count}_api", pin, "pruna-v0.2-6step",
                        qwen=True, images={f"ref_{i}": 8+i for i in range(1, count+1)})
        recipe["bindings"]["seed"] = _binding(6, "noise_seed")
        routes[f"qwen-{name}-6step-research"] = recipe
    return routes


def still_registrations():
    # Existing example IDs retain precisely the reviewed 0.8 recipe bindings
    # and pins, so initializing an authored director example does not re-pin it.
    z = "zimage-primary-development"
    q = "0.7.1"
    routes = {
        "zimage-still": _image("production_zimage_t2i_api",
            "7dbec5b25e78e0c81bbe94946c1a8bbe1001c7e9a470940f372061a663c51e67", z),
        "krea-art": _image("production_krea2_turbo_api",
            "530f51106b0ee964c3c5e7645d2b2a34b6ea4cd6e6a2b1f5790d13c9fd01b32c",
            "krea2-art-development"),
        "zimage-fun-repair": _image("production_zimage_fun_inpaint_api",
            "6af7700bc0b63520531c8679081bd94627eae7c343f59dbb7f5a378ec6aea332", z,
            images={"source": 9, "mask": 10}, control=13),
        "qwen-still-research": _image("t2i_comic_api",
            "b9c0d570cac775816af80ce42df436c0e672c8c0111129b4e972b9e948a0df5b", q,
            qwen=True, negative=True),
        "qwen-repair-research": _image("production_qwen_masked_repair_api",
            "32f1a3b60d6e5440a54587da5c7a5f33a86f09378cf5bf6ff6b0b9643c886061", q,
            qwen=True, images={"source": 9, "mask": 10}),
        "qwen-native-inpaint-research": _image("production_qwen_fun_inpaint_api",
            "d683df3c630e2c21db3c9b7010f9c174a8a0de86fc3be6f5ced49ec050f6f7c6", q,
            qwen=True, images={"source": 9, "mask": 10}),
    }
    for name in ("pose", "depth", "canny"):
        routes[f"zimage-fun-{name}"] = _image("production_control_zimage_fun_api",
            "7fd1aa96cdc3b0f3cdd44f81b5fd3a847947016dd6c159c2c39aaa47529048a9", z,
            images={name: 9}, control=11)
        routes[f"qwen-fun-{name}-research"] = _image("production_control_qwen_fun_api",
            "8fdb2e01a2a940eb73f1e132608f61522f52c3a1fce6d57bb32b189c971976ce", q,
            qwen=True, negative=name == "pose", images={name: 9}, control=11)
    ref_pins = (
        "6138b50a9e2f5e74201d5f13a218d617e9b7ff5b27683ac644d6f930aadefea0",
        "c959bd2f100c77c812caa34092fa47be3bd6ef55b6571fe5a10c65a90d8fdc88",
        "a072ec960dee7b0d62f5c503b97a9d8571bfbfe2cdbc75a1e1ba962055349df0",
        "89938d3caadcd8107e7f038271d2f36a095fe2dfb51b0be3bf7b70d359dabdf9",
    )
    for count, digest in enumerate(ref_pins, 1):
        routes[f"qwen-ref-{count}-research"] = _image(
            "production_qwen_ref" + (f"_{count}" if count > 1 else "") + "_api",
            digest, q if count > 1 else "asset-development", qwen=True,
            images={f"ref_{i}":8+i for i in range(1, count+1)})
    for count, digest in enumerate((
            "f6423f9d80ff22917531e4fc9371722572bd20fc36fbb6a7c6d50e8d29f740a1",
            "b37efcb7dd96cc62c30dab2f349d89cf0329ae097c48175a3d6c64dc867fc823"), 1):
        for name in ("pose", "depth", "canny"):
            routes[f"qwen-fun-{name}-ref{count}-research"] = _image(
                f"production_qwen_fun_ref_{count}_api", digest, "director-0.11.0",
                qwen=True, negative=True, control=11,
                images={name: 9, **{f"ref_{i}":11+i for i in range(1,count+1)}})
    routes.update(pruna_registrations())
    return routes
