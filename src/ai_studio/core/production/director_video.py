"""Compiler for the pinned, local visual-only H3 I2V director workflow."""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from pathlib import Path
from ai_studio.paths import REPO_ROOT

from ai_studio.core.comfy.h3_grid import (
    DIRECTOR_MIN_EDIT_SECONDS, H3_MAX_FRAMES, H3_MIN_GENERATION_FRAMES, director_render_frames,
)
from ai_studio.core.media.metadata import measured

WORKFLOW_ID = "h3-director-i2v"
FL2VA_ID = "h3-director-fl2va"
FL2VA_SHA256 = "a7262d99ff5c2a47e55b65d45f94b81558805f4028f5ab87ee43f9f0fd32ad80"
TEMPLATE = REPO_ROOT / "workflows/video/production_director_i2v_api.json"
TEMPLATE_SHA256 = "0d730dc4288e8b21bd248cf5dfb5c8829a928d9839d9dd30453c4325b32b8ff1"
_BINDING = {"source": {"node": "10", "input": "image"}}
_OUTPUT = {"node": "14", "key": "images", "media_type": "video"}


def registration():
    """Immutable versioned graph registration used by project initialization."""
    return {
        "version": "0.11.0-local-h3-i2v-visual",
        "path": f"workflows/{TEMPLATE.name}",
        "sha256": TEMPLATE_SHA256,
        "bindings": deepcopy(_BINDING),
        "output": dict(_OUTPUT),
    }


def fl2va_registration():
    return {"version": "0.11.0-local-h3-fl2va-visual", "path": "workflows/production_mv_fl2va_api.json",
            "sha256": FL2VA_SHA256, "bindings": deepcopy(_BINDING) | {"tail": {"node": "18", "input": "image"}},
            "output": dict(_OUTPUT)}


def compile_graph(data, spec, asset, shot, prod, timing, seed, *, tail=None):
    from .routing import _need

    reference = registration() if tail is None else fl2va_registration()
    _need(spec == reference and hashlib.sha256(data).hexdigest() == reference["sha256"],
          "导演 H3 仅接受登记的项目内固定版本模板；不会加载未知 H3 节点")
    graph = json.loads(data)
    target_frames = timing["frames"]
    fps = timing["fps"]
    frames = director_render_frames(target_frames)
    _need(fps == 24 and DIRECTOR_MIN_EDIT_SECONDS * fps <= target_frames <= 15 * fps and frames <= H3_MAX_FRAMES,
          "导演 H3 需要 24fps、1.5–15 秒剪辑时槽，并满足 4–15 秒请求时长及 17k+5 生成帧格")
    width, height = asset["width"], asset["height"]
    _need(256 <= min(width, height) <= max(width, height) <= 1536
          and width % 32 == height % 32 == 0 and width * height <= 1_100_000,
          "H3 画幅要求：每边 256–1536 且为 32 倍数，总像素不超过 110 万；不会缩放已批准首帧")
    motion = shot.get("h3_motion_prompt")
    _need(isinstance(motion, str) and 0 < len(motion.strip()) <= 8192, "本镜需要明确且有界的动作提示词")
    director = graph["12"]["inputs"]
    duration = round(frames / fps, 6)
    director.update(global_prompt=motion, seed=seed, width=width, height=height,
                    ref_max_size=max(width, height), frame_rate=float(fps), total_frames=frames)
    graph["11"]["inputs"].update(prompt=motion, duration_sec=duration)
    graph["13"]["inputs"]["fps"] = float(fps)
    timeline = json.loads(director["timeline_data"])
    timeline.update(width=width, height=height, refMaxSize=max(width, height),
                    frameRate=fps, totalFrames=frames, durationSec=duration)
    director["timeline_data"] = json.dumps(timeline, ensure_ascii=False, separators=(",", ":"))
    if tail is not None:
        from ai_studio.core.comfy.runner.mv_endpoints import validate_visual_graph
        validate_visual_graph(graph, fps)
    return graph, deepcopy(reference["bindings"]), dict(_OUTPUT), frames


def live_checks(capabilities, graph):
    """Normalize documented H3 UI labels; never relax actual input/weight checks."""
    from .routing import _live_checks, _need

    caps = dict(capabilities)
    node = caps.get("MiniMaxH3Director")
    _need(isinstance(node, dict), "ComfyUI 缺少 MiniMaxH3Director")
    director = deepcopy(node)
    fields = graph["12"]["inputs"]
    for group in ("required", "optional"):
        for name, spec in director["input"].get(group, {}).items():
            if not (isinstance(spec, (tuple, list)) and spec and spec[0] == "BDGROUP"):
                continue
            _need(len(spec) > 1 and fields.get(name) == spec[1].get("default"),
                  f"导演台 UI 分组与本机不匹配：{name}")
            director["input"][group][name] = ["STRING"]
    for item in graph.values():
        cls = item["class_type"]
        _need(cls == "SaveVideo" or not caps.get(cls, {}).get("output_node"),
              "导演台只允许单一 SaveVideo 图输出")
    caps["MiniMaxH3Director"] = director
    _live_checks(caps, graph)


def prepare_route(root, project, shot, st, settings, plan, source, camera, caps, intent, *, _carry_recipe=None):
    """Compile only recognized local visual graphs; dialogue uses the strict Pika packet."""
    from ai_studio.core.director.dialogue import plan_dialogue
    from ai_studio.core.asset_tasks.ledger import storage
    from . import routing as r

    prod = project["production"]
    timing = plan["timing"]
    r._need(source["approved_frames"] == timing["frames"],
            "首帧计划绑定的帧窗已变化；请重新审核")
    from ai_studio.core.comfy.h3_backend import select_h3_backend
    backend = select_h3_backend(project)[0] if project.get("h3_backend") else None
    wid = settings["video_workflow"]
    pika_selected = wid == "pika-dialogue-take"
    direct_motion = "drama" in st or timing["frames"] < H3_MIN_GENERATION_FRAMES
    if prod["kind"] in ("comic", "mv") and not pika_selected and direct_motion:
        from ai_studio.core.director.drama import motion_prompt
        shot = {**shot, "h3_motion_prompt": motion_prompt(
            shot, shot.get("h3_motion_prompt"), timing=timing, endpoints=wid == FL2VA_ID)}
    if backend is not None:
        r._need((backend == "pika_h3_ref2va") == pika_selected
                and not (backend == "pi_h3_fl2va" and prod["kind"] == "comic" and wid != FL2VA_ID),
                "显式 h3_backend 与已配置导演视频路线冲突；请明确选择，不能默换后端")
    if project.get("mv_frame_mode") is not None:
        r._need(project["mv_frame_mode"] == "fl2va" and wid == "h3-director-fl2va",
                "旧 MV 首尾帧设置必须用明确的导演 FL2VA 路线与批准尾帧，不能默换")
    design = plan_dialogue(project, shot, root)
    if design is not None:
        r._need(design["status"] != "blocked", "未批准或无法验证对白/演唱音频")
    mode = design["mode"] if design is not None else None
    if shot.get("lip_sync") is True:
        r._need(mode in ("dialogue", "singing"), "画内对白/演唱需要明确 production.dialogue 和原声绑定")
    audio_guided = mode in ("dialogue", "singing")
    if design and design["audio"] is not None:
        r._need(design["audio"]["duration_seconds"] <= timing["frames"] / timing["fps"] + 1e-9,
                "已批准音频区间超过量化后的本镜时槽；请调整原始台词窗或切点")
    if audio_guided and prod["kind"] == "mv":
        audio = design["audio"]
        track = (intent or {}).get("soundtrack") or {}
        r._need(mode == "singing" and audio["path"] == track.get("path") and audio["sha256"] == track.get("sha256")
                and abs(audio["offset_seconds"] - timing["start_frame"] / timing["fps"]) <= 1 / 48000,
                "演唱口型必须用同一首已锁定歌曲，并从当前镜头切点截取参考音频")
    if camera is not None:
        plan["director_camera"] = {"camera": camera, "mode": "review_only", "approved_prompt": None}

    assets = {"source": source}
    if audio_guided:
        r._need(pika_selected, "当前路线不消费已批准口型参考；请明确选择 Pika 或设计画外音")
    if audio_guided or pika_selected:
        from ai_studio.core.comfy.runner import video_dialogue as take
        r._need(timing["fps"] == 24 and DIRECTOR_MIN_EDIT_SECONDS * 24 <= timing["frames"] <= 360,
                "严格口型路线需要 24fps、1.5–15 秒剪辑时槽，仍按 H3 生成下限渲染")
        r._need(source["format"] == "PNG", "严格口型路线需审核通过的 PNG 首帧")
        if audio_guided:
            raw_path = design["audio"]["path"]
            r._need(Path(raw_path).suffix.lower() in take.DIRECTOR_AUDIO_FORMATS,
                    "导演严格口型路线不支持该原声音频格式")
        width, height = source["width"], source["height"]
        if "pika_portrait_size" in settings:
            r._need(not audio_guided and shot.get("lip_sync") is not True,
                    "portrait resize is restricted to silent/voiceover shots")
            original = storage.bounded(root, source["path"], 32 << 20)
            size = settings["pika_portrait_size"]
            digest = hashlib.sha256(original).hexdigest()
            r._need(digest == source["sha256"], "portrait opening source changed")
            # Cache only the deterministic binding. The submitted packet still derives its own PNG.
            key = ("portrait-opening", digest, width, height, tuple(size))
            resize = deepcopy(measured(key, lambda: take.portrait_opening(original, source, size)[1]))
            plan["pika_opening_resize"] = resize
            width, height = resize["width"], resize["height"]
        r._need(min(width, height) >= 256 and max(width, height) <= 1536
                and width * height <= 1_100_000 and width % 32 == height % 32 == 0,
                "严格口型路线要求每边 256–1536、32 倍数且不超过 110 万像素")
        lowvram=settings.get("pika_attention_backend") == "lowvram-8"
        native_mv_portrait = (prod["kind"] == "mv" and [prod.get("width"), prod.get("height")] == [480, 864]
                              and (width, height) == (480, 864))
        portrait_lowvram = lowvram and not audio_guided and ("pika_opening_resize" in plan or native_mv_portrait)
        r._need(not lowvram or width > height or portrait_lowvram,
                "lowvram-8 requires a landscape source, native silent MV portrait, or approved silent portrait resize")
        template, template_sha = ((take._PORTRAIT_LOWVRAM, take._PORTRAIT_LOWVRAM_SHA) if portrait_lowvram else
                                  (take._LANDSCAPE_LOWVRAM, take._LANDSCAPE_LOWVRAM_SHA) if lowvram else
                                  (take._LANDSCAPE, take._LANDSCAPE_SHA) if width > height else
                                  (take._TEMPLATE, take._TEMPLATE_SHA))
        # The packet runner pins canonical JSON, not whitespace. Bind the
        # actual template during planning too, without building or running it.
        r._need(take._hash(take._json(json.loads(take._read(template, 2 << 20)))) == template_sha,
                "Pika 模板与已审查绑定结构不匹配")
        plan.update(status="ready", capability_status="manual_packet_preflight",
                    workflow_id="pika-dialogue-take", workflow_type="video", media_type="video",
                    workflow_sha256=template_sha, workflow_version="director-strict-take-lowvram8-v1" if lowvram else "director-strict-take-v1",
                    render_mode="pika-dialogue-take", render_frames=director_render_frames(timing["frames"]),
                    director_source=source, audio_guide=design if audio_guided else None,
                    opening_binding="approved-image-reference-not-pixel-exact",
                    next_step="批准视觉计划后显式 render；也可准备 Pika 包并核验人工运行的原作业")
        override = settings.get("video_overrides", {}).get(str(shot["shot_id"]), _carry_recipe)
        if override is not None:
            plan["pika_recipe_override"] = override
        if direct_motion:
            from ai_studio.core.director.drama import motion_prompt
            motion_prompt(shot, (override or {}).get("motion", shot.get("h3_motion_prompt")), timing=timing)
        # Manual packet generation and verification dispatch no unreviewed
        # backend requests. No generic visual adapter may pretend to run it.
        compiled = (root, None, {}, assets, {"media_type": "video"})
    else:
        workflow = r._obj(r._obj(prod.get("workflows"), "workflows").get(wid), "video workflow")
        version = r._text(workflow.get("version"), "workflow version")
        path = storage.checked(root, workflow.get("path"))
        r._need(path.suffix.lower() == ".json", "视频工作流必须为本地 API JSON")
        data = storage.bounded(root, path.relative_to(root).as_posix(), 2 << 20)
        digest = hashlib.sha256(data).hexdigest()
        r._need(workflow.get("sha256") == digest, "视频工作流的文件摘要已变化")
        if wid in (WORKFLOW_ID, FL2VA_ID):
            seed = r._scalar("seed", project, shot, st, timing)
            tail = None
            if wid == FL2VA_ID:
                from .assets import _read_image
                tail_pin = st.get("tail_frame")
                r._need(isinstance(tail_pin, dict) and set(tail_pin) == {"path", "sha256", "approved"}
                        and tail_pin["approved"] is True, "FL2VA 必须显式绑定已批准尾帧及 SHA-256")
                storage.ident(tail_pin["sha256"], 64, "approved tail SHA")
                tail_path = storage.checked(root, tail_pin["path"])
                r._need(tail_path.stat().st_nlink == 1, "尾帧不能是硬链接")
                tail = _read_image(root, tail_pin, "tail", require_upright=True)
                r._need(tail["path"] != source["path"] and tail["sha256"] != source["sha256"]
                        and (tail["width"], tail["height"]) == (source["width"], source["height"]),
                        "已批准尾帧必须与首帧不同，并拥有相同画布")
                assets["tail"] = tail
                plan["director_tail"] = tail
            graph, binds, out, frames = compile_graph(data, workflow, source, shot, prod, timing, seed, tail=tail)
            graph_recipe = deepcopy(graph)
            if caps is not None:
                live_checks(caps, graph)
        else:
            graph = r._obj(json.loads(data.decode("utf-8-sig")), "video API graph")
            binds, out = workflow.get("bindings"), workflow.get("output")
            r._need(isinstance(binds, dict) and isinstance(out, dict) and out.get("media_type") == "video",
                    "显式视频路由必须声明单一静音视频输出")
            r._graph_checks(graph, out, binds, assets)
            for label, loc in binds.items():
                if label not in assets:
                    fields = graph[loc["node"]]["inputs"]
                    if label == "prompt":
                        fields[loc["input"]] = r._text(shot.get("h3_motion_prompt"), "motion prompt")
                    else:
                        fields[loc["input"]] = r._scalar(label, project, shot, st, timing, fields[loc["input"]])
            frames = timing["frames"]
            graph_recipe = deepcopy(graph)
            if caps is not None:
                r._live_checks(caps, graph)
        classes = sorted({n["class_type"] for n in graph.values()})
        plan.update(status="ready", workflow_id=wid, workflow_type="video", media_type="video",
                    workflow_sha256=digest, workflow_version=version, required_nodes=classes,
                    verified_nodes=classes if caps is not None else [],
                    capability_status="checked" if caps is not None else "unchecked",
                    render_mode=wid if wid in (WORKFLOW_ID, FL2VA_ID) else "registered-visual",
                    render_frames=frames, director_source=source, estimate=r._estimate(workflow))
        compiled = (root, graph, binds, assets, out)
    plan["route_id"] = r._canonical({"execution": {k: v for k, v in plan.items()
                                                if k not in ("capability_status", "verified_nodes", "route_id")},
                                    "shot": shot, "graph": graph_recipe if not (audio_guided or pika_selected) else None})
    return plan, compiled
