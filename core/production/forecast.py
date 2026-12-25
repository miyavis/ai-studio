"""Read-only, paired Qwen *research* benchmark. Cannot submit a formal job.

ForecastCache is experimental in ComfyUI 0.50.0 and may trade fidelity for
speed. The generated API graphs are intentionally not registered routes.
"""
from __future__ import annotations

import copy
from pathlib import PureWindowsPath
from . import pipeline, routing


def benchmark_plan(project_dir,sid):
    root,project,plan=pipeline._context(project_dir)
    row=pipeline._select(plan,sid)
    if row["status"]!="ready":
        raise pipeline.Blocked("先解决当前镜头规划阻断")
    route,prepared=routing._prepare(project,row["shot"],root,row["assets"],None)
    if prepared is None:
        raise pipeline.Blocked("无可用研究工作流")
    _,graph,binds,assets,out=prepared
    if out["media_type"]!="image" or assets or not route["workflow_id"].endswith("-research"):
        raise pipeline.Blocked("仅显式 Qwen 研究文生图预览，无参考、控制或修复素材")
    classes={n["class_type"] for n in graph.values()}
    if classes!={"UNETLoader","CLIPLoader","VAELoader","TextEncodeQwenImage21","EmptyLatentImage",
                 "KSampler","VAEDecode","SaveImage"} or len(graph)!=8:
        raise pipeline.Blocked("只允许已知单采样器 Qwen 研究静帧图")
    sampler_id,sampler=next((k,n["inputs"]) for k,n in graph.items() if n["class_type"]=="KSampler")
    base=graph[sampler["model"][0]]
    if (base["class_type"]!="UNETLoader" or
        PureWindowsPath(base["inputs"]["unet_name"]).name!="qwen_image_2.1_bf16.safetensors"
        or sampler["steps"]!=40 or sampler["cfg"]<=1 or sampler["denoise"]!=1):
        raise pipeline.Blocked("仅允许 Qwen Image 2.1 基座 40 步研究图")
    canvas=graph[sampler["latent_image"][0]]["inputs"]
    if canvas["batch_size"]!=1 or any(v>1024 or v%16 or v<256 for v in (canvas["width"],canvas["height"])):
        raise pipeline.Blocked("基准仅限单图 256–1024 且为16倍数的预览画幅")
    source=copy.deepcopy(graph)
    routing._qwen_wire(source)
    source[out["node"]]["inputs"]["filename_prefix"]="forecast_benchmark_baseline"
    forecast=copy.deepcopy(source)
    nid=str(max(int(k) for k in graph)+1)
    params={"model":sampler["model"],"reuse_threshold":0.1,"start_percent":0.15,"end_percent":0.9,"max_skip":1}
    forecast[nid]={"class_type":"ForecastCache","inputs":params}
    forecast[sampler_id]["inputs"]["model"]=[nid,0]
    forecast[out["node"]]["inputs"]["filename_prefix"]="forecast_benchmark_experiment"
    # Deliberately separate from production: ordinary plan_route will reject
    # ForecastCache via the visual allowlist, so no final approval can inherit it.
    return {"status":"experimental_plan_only","research_only":True,"formal_submission":False,
            "plan_id":plan["plan_id"],"route_id":route["route_id"],"shot_id":sid,
            "graphs":{"baseline":source,"forecast":forecast},"parameters":params,
            "method":"人工独立 ComfyUI 研究工程中验证节点及权重，多个镜头/种子固定提示和画幅，分开冷热跑",
            "acceptance":"热跑中位数至少快20%且人工质量、一致性验收通过率不下降；不保证实际收益",
            "next_step":"需另行人工验证实验，正常 render 不接收此图，不能晋升正式候选"}
