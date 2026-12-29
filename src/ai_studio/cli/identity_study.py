"""Build and compare isolated Qwen stills. Only an explicitly approved run can dispatch."""
from __future__ import annotations

import argparse
import csv
import json
from datetime import datetime
from html import escape
from pathlib import Path

from ai_studio.core.production import pipeline
from ai_studio.core.production.shot_pipeline.evidence import (
    _artifact, _bytes, _new, _path, _receipts, _sha,
)
from ai_studio.paths import REPO_ROOT


ROOT = REPO_ROOT / "output" / "identity-study"
CASES = REPO_ROOT / "examples" / "identity-study" / "cases.json"
REGISTRY = REPO_ROOT / "examples" / "production-zimage" / "project.json"
KINDS = ("mv", "comic")


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def freeze(path, data):
    _new(path, (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))


def workflow(count):
    return f"qwen-ref-{count}-research" if count else "qwen-still-research"


def register(root, counts):
    library = read(REGISTRY)["production"]["workflows"]
    result = {}
    for count in sorted(counts):
        key = workflow(count)
        spec = library[key]
        data = (REPO_ROOT / "workflows" / "image" / Path(spec["path"]).name).read_bytes()
        if _sha(data) != spec["sha256"] or spec["output"]["media_type"] != "image":
            raise ValueError(f"Unexpected study workflow: {key}")
        _new(_path(root, spec["path"]), data)
        result[key] = spec
    return result


def layout(lead, cast, variant):
    if variant == "A":
        return []
    slots = [dict(role="identity", asset_id=actor, view="front") for actor in cast]
    if variant == "C":
        slots.extend([dict(role="identity", asset_id=lead, view="side"),
                      dict(role="wardrobe", asset_id=lead, view="back", outfit="original")])
    return slots


def prompt(cases, cast, scene, slots):
    view = scene["name"] in cases["views"]
    if scene["name"] == "side" and "profile" in cases["actors"][cast[0]]:
        actor = cast[0]
        ref = (f"Use <image1> for {actor}'s identity and hair only. Move the camera a quarter turn "
               "around the standing subject to photograph her directly from the side. " if slots else "")
        return ref + " ".join((scene["direction"], cases["actors"][actor]["profile"], cases["studio"]))
    parts = []
    if slots:
        for i, slot in enumerate(slots, 1):
            role = {"front": "primary facial identity and hair", "side": "profile of the same person",
                    "back": "rear garment construction only"}[slot["view"]]
            parts.append(f"Use <image{i}> for {slot['asset_id']}'s {role}.")
        parts.append("Keep identities distinct. Follow the shot for viewpoint, pose, framing and light.")
    parts.append(cases["studio"] if view else "Photorealistic live-action film still, natural skin, no lettering.")
    for actor in cast:
        card = cases["actors"][actor]
        parts.append(f"{actor}, adult East Asian woman." if scene["name"] == "back" else card["face"])
        parts.append(card["upper"])
        if view:
            parts.append(card["lower"])
    parts.append(scene["direction"])
    return " ".join(parts)


def project(root, kind, cases, sources, extra=None):
    """A uses text, B uses each original, C adds the lead's reviewed profile and rear."""
    lead = cases[kind]["lead"]
    shots, cards, counts, groups = [], {}, set(), {}
    scenes = [dict(name=k, direction=v) for k, v in cases["views"].items()] if not extra else []
    for scene in scenes + cases[kind]["shots"]:
        name = scene["name"]
        studio = name in cases["views"]
        cast = [lead] + ([scene["guest"]] if "guest" in scene else [])
        width, height = (720, 1280) if studio or kind == "comic" else (1280, 720)
        for seed in cases["seeds"]:
            for variant in (("C",) if extra else ("A", "B")):
                slots = layout(lead, cast, variant)
                counts.add(len(slots))
                settings = dict(workflow=workflow(len(slots)), seed=seed, width=width, height=height)
                if slots:
                    group = f"{kind}-{variant}"
                    groups[group] = {"reference_slots": layout(lead, sources, variant)}
                    settings["continuity"] = {"group": group}
                shots.append(dict(shot_id=len(shots)+1, duration=5, cast=cast if slots else [],
                                  keyframe_t2i_prompt=prompt(cases, cast, scene, slots),
                                  production=settings, study=dict(scene=name, variant=variant, seed=seed,
                                                                cast=cast, studio=studio)))
    for actor, front in sources.items():
        images = {"front": front}
        if actor == lead and extra:
            images.update(extra)
        refs = []
        for view, data in images.items():
            path = f"refs/{actor}-{view}.png"
            _new(_path(root, path), data)
            refs.append(dict(path=path, sha256=_sha(data), view=view, approved=True, outfit="original"))
        cards[actor] = {"references": refs}
    return dict(title=f"Identity study | {kind} | {'C' if extra else 'AB'}",
                production=dict(enabled=True, kind=kind, fps=24, workflows=register(root, counts),
                                continuity={"groups": groups}),
                visual_assets={"characters": cards}, shots=shots)


def prepare(base, selected=None, *, side_only=False):
    cases = read(base / "cases.json") if (base / "cases.json").exists() else read(CASES)
    if side_only:
        cases["views"] = {"side": cases["views"]["side"]}
        for kind in KINDS:
            cases[kind]["shots"] = []
        for name in ["sources.json", *(f"{actor}.png" for actor in cases["actors"])]:
            _new(_path(base, f"inputs/{name}"), _path(ROOT, f"inputs/{name}").read_bytes())
    freeze(base / "cases.json", cases)
    sources = read(base / "inputs" / "sources.json")
    fronts = {actor: (base / "inputs" / f"{actor}.png").read_bytes() for actor in cases["actors"]}
    if len(set(fronts.values())) != len(fronts) or any(
            _sha(data) != sources[actor]["sha256"] for actor, data in fronts.items()):
        raise ValueError("The original portraits changed or are identical")
    for kind in KINDS:
        lead = cases[kind]["lead"]
        roles = dict.fromkeys([lead] + [s["guest"] for s in cases[kind]["shots"] if "guest" in s])
        root = _path(base, kind + ("-multi" if selected else ""))
        definition = project(root, kind, cases, {a: fronts[a] for a in roles},
                             selected[kind] if selected else None)
        freeze(root / "project.json", definition)
        plan = pipeline.plan_project(root)
        if plan["status"] != "ready":
            raise ValueError([s["blocked_reasons"] for s in plan["shots"] if s["blocked_reasons"]])
        review = pipeline.review_project(root, plan["plan_id"])
        freeze(root / "study.json", review)


def plans(base, multi=False):
    batch = {}
    sources = read(base / "inputs" / "sources.json")
    pins = {a: _sha((base / "inputs" / f"{a}.png").read_bytes()) for a in read(base / "cases.json")["actors"]}
    for kind in KINDS:
        root = _path(base, kind + ("-multi" if multi else ""))
        plan = pipeline.plan_project(root)
        if plan["status"] != "ready" or plan["plan_id"] != read(root / "study.json")["plan_id"]:
            raise ValueError(f"Plan drift or blocked inputs in {root.name}, stop before dispatch")
        for row in plan["shots"]:
            for ref in row["assets"]["refs"]:
                actor = ref["asset_id"]
                if ref["view"] == "front" and not (ref["sha256"] == pins[actor] == sources[actor]["sha256"]):
                    raise ValueError(f"Displayed original differs from bound {actor} reference")
        batch[kind] = (root, plan)
    return batch


def fingerprint(batch):
    return _sha(_bytes({k: p["plan_id"] for k, (_, p) in batch.items()}))[:16]


def evidence(root, plan, row):
    receipts = _receipts(root, plan["plan_id"], row["shot_id"])
    if not receipts:
        return {"status": "pending"}
    record = next((r for r in reversed(receipts) if r["status"] == "rendered"), receipts[-1])
    if record["route_id"] != row["route"]["route_id"]:
        raise ValueError("Receipt is for a different route")
    if record["status"] == "rendered":
        _artifact(root, record["artifact"])
    return {k: record[k] for k in ("status", "attempt_id", "job_id", "artifact", "wall_seconds") if k in record}


def approved_views(base, choices):
    """Only explicitly selected, complete original-conditioned sets may feed C."""
    selected = {}
    for kind, (root, plan) in plans(base).items():
        views = {}
        for row in plan["shots"]:
            tag = row["shot"]["study"]
            if not tag["studio"] or tag["variant"] != "B" or tag["seed"] != choices[kind]:
                continue
            record = evidence(root, plan, row)
            if record["status"] != "rendered":
                raise ValueError(f"Missing reviewed {kind} view: {tag['scene']}")
            image = _artifact(root, record["artifact"])
            views[tag["scene"]] = image.read_bytes()
        if set(views) != {"front", "side", "back"} or len(set(views.values())) != 3:
            raise ValueError(f"Need three distinct {kind} views, seed {choices[kind]}")
        selected[kind] = {k: views[k] for k in ("side", "back")}
    return selected


def run(batch, token, stage, client=None, *, cutoff=None):
    if token != fingerprint(batch):
        raise ValueError("Explicit research approval must match the reviewed batch ID")
    for root, plan in batch.values():
        pipeline.review_project(root, plan["plan_id"], approve=True)
    for kind, (root, plan) in batch.items():
        if stage == "smoke":
            first = next(r["shot"]["study"] for r in plan["shots"] if not r["shot"]["study"]["studio"])
        for row in plan["shots"]:
            tag = row["shot"]["study"]
            if stage == "side" and tag["scene"] != "side":
                continue
            if stage == "smoke" and (tag["scene"], tag["seed"]) != (first["scene"], first["seed"]):
                continue
            if stage in ("views", "shots") and tag["studio"] != (stage == "views"):
                continue
            prior = evidence(root, plan, row)
            if prior["status"] == "rendered":
                continue
            if prior["status"] != "pending":
                raise ValueError(f"Inspect existing attempt before continuing: {prior}")
            if cutoff and datetime.now().time() >= cutoff:
                print("Local submission cutoff reached", flush=True)
                return
            receipt = pipeline.render_shot(root, row["shot_id"], plan["plan_id"], client=client)
            print(kind, tag["scene"], tag["seed"], tag["variant"], receipt["status"],
                  receipt.get("job_id", ""), flush=True)
            if receipt["status"] != "rendered":
                raise ValueError(f"Stopped without resubmission: {receipt}")


def preview(path, label):
    url = escape(path, quote=True)
    return f'<a href="{url}"><img loading="lazy" alt="{escape(label)}" src="{url}"></a>'


def sequences(items):
    """Keep a whole turnaround or sequence in view without scrolling between shots."""
    strips = {}
    for item in items:
        if "artifact" in item:
            key = (item["project"], item["seed"], item["studio"], item["variant"])
            strips.setdefault(key, []).append(item)
    page = []
    for (project_name, seed, studio, variant), group in strips.items():
        if len(group) < 2:
            continue
        lead = group[0]["cast"][0]
        label = "三视图" if studio else "剧情连看"
        page.append(f"<details><summary>{project_name} · {label} · {seed} · {variant}</summary><div>")
        page.append(preview(f"inputs/{lead}.png", lead))
        for item in group:
            page.append(preview(item["project"] + "/" + item["artifact"]["path"], item["scene"]))
        page.append("</div></details>")
    return "".join(page)


def score_sheet(base, items):
    # Always regenerate the blank template, never overwrite the reviewer's copy.
    with (base / "review-template.csv").open("w", newline="", encoding="utf-8-sig") as handle:
        sheet = csv.writer(handle)
        sheet.writerow(["project", "scene", "seed", "variant", "actor", "shot_id", "job_id", "sha256",
                        "face", "hair", "outfit", "proportions", "pose_action", "image_quality",
                        "swapped", "cross_shot", "notes"])
        for item in items:
            if item["status"] != "rendered":
                continue
            for actor in item["cast"]:
                sheet.writerow([item["project"], item["scene"], item["seed"], item["variant"], actor,
                                item["shot_id"], item.get("job_id"), item["artifact"]["sha256"],
                                "NA" if item["scene"] == "back" else "", "", "", "", "", "",
                                "NA" if len(item["cast"]) == 1 else "", "", ""])


def report(base):
    """Build an offline comparison from existing receipts. Never infer identity from a hash."""
    items, links, grid = [], [], {}
    batches = [("AB", plans(base))]
    if (base / "comic-multi" / "study.json").exists():
        batches.append(("C", plans(base, True)))
    for label, batch in batches:
        print(f"{label} review ID: {fingerprint(batch)}")
        for kind, (root, plan) in batch.items():
            review = read(root / "study.json")
            links.append(f'<a href="{root.name}/{escape(review["path"])}">{kind} {label} 计划</a>')
            for row in plan["shots"]:
                tag = row["shot"]["study"]
                receipt = evidence(root, plan, row)
                item = dict(**tag, project=root.name, shot_id=row["shot_id"], plan_id=plan["plan_id"],
                            refs=row["assets"]["refs"], **receipt)
                items.append(item)
                grid.setdefault((kind, tag["scene"], tag["seed"]), {})[tag["variant"]] = item
    total = len(items)
    done = sum(i["status"] == "rendered" for i in items)
    print(f"Verified local candidates: {done}/{total}. Visual review is separate.")
    page = ["""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<title>跨镜角色对照</title><style>body{background:#14161c;color:#e9edf1;font:16px/1.55 system-ui;
max-width:1680px;margin:auto;padding:24px}a{color:#a5cffa}table{border-collapse:collapse;width:100%;
table-layout:fixed}td,th{padding:9px;text-align:center;background:#222631;border:2px solid #14161c}
th{position:sticky;top:0}img{display:block;max-height:450px;width:100%;object-fit:contain}
td:first-child img{width:49%;display:inline-block;max-height:300px}td:first-child a:only-of-type img{width:100%}
details{margin:10px 0}summary{cursor:pointer;color:#a5cffa}details div{display:flex;align-items:center}
details a{flex:1;min-width:0}</style>""",
            f"<h1>跨镜角色对照 · 已出图 {done}/{total}</h1>", "　".join(links),
            '　<a href="review-template.csv" download>评分表模板</a>',
            "<p>点图查看原尺寸。先与原图比，再在同一组内跨镜比。正面和侧面看脸型、五官及发际线，"
            "背面只看发型、体态、衣装与鞋。双人镜分别检查身份、衣装归属、视线和递票。出图数不代表视觉通过。</p>",
            sequences(items),
            "<table><tr><th>角色原图</th><th>A · 纯文字</th><th>B · 每人一张原图</th><th>C · 另加已选侧背图</th></tr>"]
    for (kind, scene, seed), group in grid.items():
        cast = group["A"]["cast"]
        refs = "".join(preview(f"inputs/{a}.png", a) for a in cast)
        page.append(f"<tr><td>{kind.upper()} · {escape(scene)} · {seed}<br>{refs}<br>{' / '.join(cast)}</td>")
        for key in ("A", "B", "C"):
            item = group.get(key)
            if item and "artifact" in item:
                body = preview(item["project"] + "/" + item["artifact"]["path"], key)
            elif item:
                body = "待出图" if item["status"] == "pending" else escape(item["status"])
            else:
                body = "不适用" if group["A"]["studio"] else "待选定三视图"
            page.append(f"<td>{body}</td>")
        page.append("</tr>")
    (base / "results.json").write_bytes(_bytes(items))
    score_sheet(base, items)
    (base / "comparison.html").write_text("\n".join(page) + "</table></html>", encoding="utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--side-only", action="store_true", help="Isolated profile retest with the original portraits")
    commands = parser.add_subparsers(dest="action")
    commands.add_parser("prepare", help="Freeze the staged portraits and local A/B projects offline")
    commands.add_parser("status", help="Rebuild the offline contact sheet from local receipts")
    multi = commands.add_parser("prepare-multi", help="Select two reviewed B sets for C, without rendering")
    multi.add_argument("--accept-views", type=int, nargs=2, metavar=("MV_SEED", "COMIC_SEED"), required=True)
    render = commands.add_parser("run", help="Only for explicitly authorized local Qwen research")
    render.add_argument("stage", choices=("smoke", "views", "shots", "all", "multi", "side"))
    render.add_argument("--submit-before", type=lambda value: datetime.strptime(value, "%H:%M").time())
    render.add_argument("--approve-research", required=True, metavar="REVIEW_ID")
    args = parser.parse_args(argv)
    base = ROOT.with_name(ROOT.name + "-side-v2") if args.side_only else ROOT
    if args.side_only and (args.action == "prepare-multi" or args.action == "run" and args.stage != "side"):
        parser.error("Use run side for the isolated profile retest")
    if base.resolve() != base or ROOT.resolve() != ROOT:
        raise ValueError("Study directory must not redirect outside the checkout")
    if args.action == "prepare":
        prepare(base, side_only=args.side_only)
    elif args.action == "prepare-multi":
        choices = dict(zip(KINDS, args.accept_views))
        prepare(ROOT, approved_views(ROOT, choices))
        freeze(ROOT / "selected-views.json", choices)
    elif args.action == "run":
        try:
            run(plans(base, args.stage == "multi"), args.approve_research, args.stage, cutoff=args.submit_before)
        finally:
            report(base)
        return
    report(base)


if __name__ == "__main__":
    main()
