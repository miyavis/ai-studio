"""Read-only environment and workflow dependency diagnosis (no GPU submission)."""
from __future__ import annotations

import argparse
import json
import sys
from functools import cache
from pathlib import Path
from ai_studio.core.comfy import client
from ai_studio.core.comfy.environment import inspect_graph, hardware_profile, loopback

def diagnose(workflows):
    report = {"comfy_url": client.COMFY_URL, "studio_python": sys.executable, "service": "unavailable",
              "layout": None, "layout_error": None, "hardware": {}, "workflows": {}, "error": None}
    try:
        caps = client.object_info()
        report["comfy_url"] = client.COMFY_URL
        report["service"] = "reachable"
    except (ValueError, RuntimeError, OSError) as exc:
        report["error"] = str(exc)
        return report
    try:
        stats = client.system_stats()
        report["hardware"] = hardware_profile(stats)
        report["layout"] = client.runtime_layout(stats).as_dict()
    except (ValueError, RuntimeError, OSError) as exc:
        report["layout_error"] = str(exc)
    @cache
    def sage_dependency():
        return client._h3_sage_runtime_status()

    for path in workflows:
        label = str(path.relative_to(client.BASE_DIR)) if path.is_relative_to(client.BASE_DIR) else str(path)
        try:
            graph = client.load_json_tolerant(path)
            item = inspect_graph(graph, caps)
            dependency = client.inspect_h3_attention(graph, probe=sage_dependency)
            if dependency is not None:
                item["runtime_dependency"] = dependency
                if dependency["status"] == "observed_failed":
                    item["status"] = "blocked"
                elif dependency["status"] == "unknown" and item["status"] == "ready" and loopback(client.endpoint()):
                    item["status"] = "needs_check"
            report["workflows"][label] = item
        except (ValueError, RuntimeError, OSError) as exc:
            report["workflows"][label] = {"status":"blocked","error":str(exc)}
    return report

def main(argv=None):
    parser=argparse.ArgumentParser(description="检测已配置的 ComfyUI 实例；仅 GET，不上传、不入队、不安装节点")
    parser.add_argument("--workflow", action="append", type=Path, help="指定 API JSON；默认报告仓库所有图")
    parser.add_argument("--json", action="store_true", help="输出结构化 JSON")
    args=parser.parse_args(argv)
    paths=[p.resolve() for p in args.workflow] if args.workflow else sorted((client.BASE_DIR/"workflows").rglob("*.json"))
    report=diagnose(paths)
    if args.json:
        print(json.dumps(report,ensure_ascii=False,indent=2))
    else:
        print(f"ComfyUI: {report['comfy_url']} [{report['service']}]")
        print(f"AI Studio Python: {report['studio_python']}")
        if report["error"]:print(report["error"])
        if report["layout"]:
            layout=report["layout"]
            print(f"版本/布局: {layout['version'] or '未知'} / {layout['kind']} ({layout['source']})")
            print(f"输入: {layout['input_dir'] or '需配置'}\n输出: {layout['output_dir']}")
        if report["layout_error"]:print(f"路径待确认: {report['layout_error']}")
        hw=report["hardware"]
        if hw:
            print(f"PyTorch: {hw.get('pytorch_version','未知')} | RAM: {hw.get('ram_gib','未知')} GiB")
            for d in hw.get("devices",[]):
                print(f"GPU: {d.get('name','未知')} | VRAM: {d.get('vram_gib','未知')} GiB (free {d.get('vram_free_gib','未知')})")
            print("已识别的启动优化参数: "+" ".join(hw.get("known_startup_flags",[])))
            for item in hw.get("recommendations",[]):print("  建议: "+item)
        for name,item in report["workflows"].items():
            print(f"[{item['status']}] {name}")
            for missing in item.get("missing_nodes",[]):print(f"  缺节点: {missing}")
            for missing in item.get("missing_models",[]):print(f"  缺模型: {missing['node']}.{missing['field']}={missing['value']}")
            for item2 in item.get("unverified_models",[]):print(f"  无法从节点枚举验证: {item2['node']}.{item2['field']}={item2['value']}")
            if item.get("runtime_dependency"):print(f"  {item['runtime_dependency']['hint']}")
            if item.get("error"):print(f"  {item['error']}")
    if report["service"]!="reachable" or report["layout_error"]:
        return 2
    if args.workflow and any(x["status"]!="ready" for x in report["workflows"].values()):
        return 2
    return 0
if __name__=="__main__":
    sys.exit(main())
