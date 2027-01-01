"""Opt-in, local-only 2x native Kandinsky ImageSR derivative workflow.

Uses ComfyUI 0.50.0's #18511 graph. The fixed graph is not a general
custom-node escape hatch and cannot generate video or use a text prompt.
"""
from __future__ import annotations

import copy
import io
import json
import tempfile
import uuid
from pathlib import Path
from ai_studio.core.media.publication import publish_file
from ai_studio.paths import REPO_ROOT

from PIL import Image

from ai_studio.core.asset_tasks.ledger import storage
from . import durable, pipeline as p, routing
from .image_contract import require_canvas
from .qc import inspect_shot
from .shot_recovery import approved_context, lock_dir

MODEL = "Kandinsky-ImageSR-2.0-INT8-ConvRot.safetensors"
VAE = "ae.safetensors"
# Official Kandinsky SHA256SUMS and Comfy-Org FLUX autoencoder LFS metadata.
WEIGHTS = {"diffusion_models/" + MODEL: "0235bdb16fa3c6c1169975b247f70f52127ceecae76b58399955a2172ddaf084",
           "vae/" + VAE: "afc8e28272cd15db3919bacdb6918ce9c1ed22e96cb12c4d5ed0fba823529e38"}
TEMPLATE = REPO_ROOT / "workflows/image/production_kandinsky_imagesr_2x_api.json"
TEMPLATE_SHA256 = "0d9812307d69f169eb2de3f46747bf0e11dbe5d2cc9191a6aad963c257260d62"
OUT = {"node": "16", "key": "images", "media_type": "image"}


def _context(project_dir, sid, aid, creativity):
    p._id(aid, 32, "parent attempt_id")
    if type(creativity) is not int or not 0 <= creativity <= 4:
        raise p.Blocked("初期仅允许 0–4 整数 creativity；更高强度可能改变人物细节")
    contracts = {}
    root, _, plan = p._context(project_dir, _image_contracts=contracts)
    root, project, _, row = approved_context(root, sid, plan["plan_id"])
    if row["route"]["media_type"] != "image":
        raise p.Blocked("仅静帧超分，不可处理视频")
    attempts = p._receipts(root, plan["plan_id"], sid)
    parent = next((r for r in attempts if r["attempt_id"]==aid and r["status"]=="rendered"), None)
    if parent is None:
        raise p.Blocked("没有当前计划下成功的原始静帧")
    source = parent["artifact"]
    path = p._artifact(root, source)
    qc = p._inspect(root, project, row, attempts, parent, contracts.get(sid))
    if qc["metrics"]["objective_status"] != "pass" or qc["status"] in ("blocked","failed"):
        raise p.Blocked("原图技术 QC 未通过")
    _, data, _ = storage.image(root, source)
    with Image.open(io.BytesIO(data)) as im:
        # No alpha flattening or unreviewed orientation change at the source boundary.
        if im.mode != "RGB" or im.getexif().get(274,1) != 1:
            raise p.Blocked("超分源图须为已审核的 upright RGB 静帧")
        w,h = im.size
    # Initial bounded production recipe targets ~2 MP; larger/misaligned
    # inputs require a new evaluated graph, not implicit pad/crop.
    if any(v < 512 or v > 1024 or v % 16 for v in (w,h)):
        raise p.Blocked("当前 2× 路线要求原图每边 512–1024 且为 16 的倍数")
    raw = TEMPLATE.read_bytes()
    if storage.sha(raw) != TEMPLATE_SHA256:
        raise p.Blocked("内置超分图摘要不符，禁止执行")
    graph = json.loads(raw)
    graph["10"]["inputs"]["creativity"] = float(creativity)
    recipe = {"schema_version":1,"plan_id":plan["plan_id"],"shot_id":sid,
              "parent_attempt_id":aid,"parent_route_id":parent["route_id"],"source":source,
              "source_canvas":[w,h],"canvas":[w*2,h*2],"scale":2,"creativity":creativity,
              "tile":[1024,1024],"overlap":256,"noise":"disabled",
              "template_sha256":TEMPLATE_SHA256,"weights":WEIGHTS,
              "graph_sha256":storage.sha(storage.encoded(graph))}
    recipe["upscale_id"] = storage.sha(storage.encoded(recipe))
    return root, project, row, recipe, graph


def plan_upscale(project_dir, sid, aid, *, creativity=2):
    _, _, _, recipe, _ = _context(project_dir,sid,aid,creativity)
    return {"status":"ready","capability_status":"unchecked","recipe":recipe,
            "next_step":"review source visually, then explicitly render with upscale_id and --accept-source-review"}


def _base(sid, aid, uid):
    return f"output/production/upscales/{p._shot_id(sid)}/{p._id(aid,32,'attempt_id')}/{p._id(uid,64,'upscale_id')}"


def _graph_preflight(api, graph):
    # Require all the native API fields/types/choices. Known names are only
    # admitted in this dedicated graph, never the normal visual allowlist.
    caps = api.capabilities()
    routing._live_checks(caps,graph)
    for name, module in {"KandinskyImageSRScheduler":"comfy_extras.nodes_kandinsky5",
                         "SplitImageToTileList":"comfy_extras.nodes_images",
                         "ImageMergeTileList":"comfy_extras.nodes_images"}.items():
        if caps[name].get("python_module") != module:
            raise p.Blocked(f"需要原生 ComfyUI 0.50.0 节点 {name}")


def _verify_weights(api):
    """Check local on-disk bytes, then recheck identity/stat before dispatch."""
    try:
        models = storage.root_path(api.output_root.parent / "models")
    except FileNotFoundError as exc:
        raise p.Blocked("缺少本地 ComfyUI models 目录，未下载任何文件") from exc
    states = {}
    for path, digest in WEIGHTS.items():
        file = storage.checked(models,path)
        if not file.is_file():
            raise p.Blocked(f"缺少已固定权重：models/{path}，不会自动下载")
        state = storage.version(models,path)
        if p._file_sha(file) != digest or storage.version(models,path)!=state:
            raise p.Blocked(f"模型 SHA-256 不符或读取期间改变：{path}")
        states[path] = state
    def verify():
        if any(storage.version(models,k)!=v for k,v in states.items()):
            raise p.Blocked("预检后模型文件改变，重新验证")
    return verify


def _start(root, base):
    try:
        return storage.document(root,base+"/started.json")
    except FileNotFoundError:
        return None


def _result(root, base, start):
    try:
        envelope = storage.document(root,base+"/result.json")
    except FileNotFoundError:
        return None
    record = envelope.get("receipt")
    if (not isinstance(record,dict) or envelope.get("sha256") != storage.sha(storage.encoded(record))
            or any(record.get(k)!=v for k,v in start.items() if k!="status")):
        raise p.Blocked("超分结果记录不匹配")
    durable.validate_terminal(root,base,start,record)
    if record["status"]=="rendered":
        artifact = record["artifact"]
        if artifact["path"]!=base+"/candidate.png":
            raise p.Blocked("超分候选路径不匹配")
        p._artifact(root,artifact)
    return record


def _publish(root, base, start, submitted, history, api, recipe, current):
    state = durable.history_state(history,submitted)
    result = start | {"job_id":submitted["job_id"]}
    if state.get("status_str")=="error":
        result.update(status="failed",error="ComfyUI confirmed terminal execution error")
    elif state.get("status_str")=="success" and state.get("completed") is True:
        current()
        data,suffix = durable.history_output(api,history,submitted)
        if suffix!=".png":
            raise p.Blocked("超分必须返回单张无损 PNG")
        require_canvas(routing._check_image(data,suffix),recipe["canvas"])
        path=base+"/candidate.png"
        storage.publish(root,path,data,guard=current)
        result.update(status="rendered",artifact={"path":path,"sha256":storage.sha(data),"kind":"image"},
                      canvas=recipe["canvas"], human_review_required=True)
    else:
        return durable.unresolved(root,base,start)|{"note":"原作业尚未确认完成"}
    durable.save_result(root,base,result,guard=current)
    return result


def render_upscale(project_dir, sid, aid, uid, *, creativity=2, accept_source_review=False, client=None):
    if accept_source_review is not True:
        raise p.Blocked("请先检查原候选，并明确 --accept-source-review")
    root,_,_,recipe,graph = _context(project_dir,sid,aid,creativity)
    if uid!=recipe["upscale_id"]:
        raise p.Blocked("超分计划已变更")
    base = _base(sid,aid,uid)
    def current():
        if _context(root,sid,aid,creativity)[3]!=recipe:
            raise p.Blocked("超分原图或批准计划已改变")
    with storage.claim(root,lock_dir(sid),create=True) as acquired:
        if not acquired: raise p.Blocked("镜头正在执行")
        current()
        start = _start(root,base)
        if start is not None:
            if start["recipe"]!=recipe: raise p.Blocked("超分记录与当前计划不匹配")
            done = _result(root,base,start)
            if done is not None:return done
            pending = durable.unresolved(root,base,start)
            if pending["status"]!="interrupted_before_dispatch": return pending
        api = routing.LocalVisualClient() if client is None else client
        _graph_preflight(api,graph)
        verify_model_files = _verify_weights(api)
        current()
        if start is None:
            start={"status":"pending","recipe":recipe,"submission_protocol":1}
            storage.publish(root,base+"/started.json",storage.encoded(start),guard=current)
        def pre_post():
            current()
            verify_model_files()
        guarded = durable.DispatchClient(api,root,base,start,OUT,pre_post)
        try:
            with tempfile.TemporaryDirectory(prefix="upscale-") as folder:
                source,data,_=storage.image(root,recipe["source"])
                local=Path(folder)/("upscale_"+uuid.uuid4().hex+Path(source["path"]).suffix)
                local.write_bytes(data)
                name=guarded.upload_image(local)
                if routing._relative(name).name!=name or "[" in name or "]" in name:
                    raise p.Blocked("无效上传文件名")
                graph["3"]["inputs"]["image"]=name
                graph["16"]["inputs"]["filename_prefix"]="production_"+uuid.uuid4().hex
                job=guarded.submit(graph)
                _,submitted=durable.read_dispatch(root,base,start)
                return _publish(root,base,start,submitted,guarded.wait(job),api,recipe,current)
        except routing._ERRORS as exc:
            pending=durable.unresolved(root,base,start)
            return pending|{"note":str(exc)[:4096]}


def _load_context(project_dir,sid,aid,uid):
    root=Path(project_dir).resolve(strict=True)
    base=_base(sid,aid,uid)
    start=_start(root,base)
    if start is None:raise p.Blocked("不存在该超分尝试")
    root,project,row,recipe,_=_context(root,sid,aid,start["recipe"]["creativity"])
    if recipe!=start["recipe"] or uid!=recipe["upscale_id"]:
        raise p.Blocked("原图或批准计划已改变")
    def current():
        if _context(root,sid,aid,recipe["creativity"])[3]!=recipe:
            raise p.Blocked("原图或批准计划已改变")
    return root,project,row,base,start,recipe,current


def recover_upscale(project_dir,sid,aid,uid,*,client=None):
    root,_,_,base,start,recipe,current=_load_context(project_dir,sid,aid,uid)
    with storage.claim(root,lock_dir(sid),create=True) as acquired:
        if not acquired:raise p.Blocked("镜头正在执行")
        current()
        done=_result(root,base,start)
        if done is not None:return done
        _,submitted=durable.read_dispatch(root,base,start)
        if not submitted:raise p.Blocked("无已确认的 job ID；人工检查原任务，禁止盲目重投")
        api=durable.HistoryClient() if client is None else client
        history=api.lookup(submitted["job_id"])
        if history is None:return durable.unresolved(root,base,start)|{"note":"原作业尚无历史"}
        return _publish(root,base,start,submitted,history,api,recipe,current)


def qc_upscale(project_dir,sid,aid,uid):
    root,project,row,base,start,recipe,current=_load_context(project_dir,sid,aid,uid)
    done=_result(root,base,start)
    if done is None or done["status"]!="rendered":raise p.Blocked("超分候选尚未完成")
    qc_project = copy.deepcopy(project)
    # A derivative has a different expected geometry from its source; use
    # the derived exact canvas, not source/delivery width and height settings.
    qc_shot=copy.deepcopy(row["shot"])
    for target in (qc_project,qc_shot):
        qc=target.get("production",{}).get("qc")
        if isinstance(qc,dict):
            for k in ("width","height"):qc.pop(k,None)
    result=inspect_shot(qc_project,qc_shot,root,[done["artifact"]],route=row["route"],
                        image_contract={"canvas":recipe["canvas"],"stage":"candidate"})
    current()
    return {"status":"needs_review" if result["metrics"]["objective_status"]=="pass" else "failed",
            "technical":result,"artifact":done["artifact"],"review":["脸/身份、眼睛和手、服装道具、文字、分块接缝、色彩、原构图"]}


def finish_upscale(project_dir,sid,aid,uid,destination,*,accept_review=False,width=None,height=None,look="neutral"):
    from .finish import finish_visual
    root,project,row,base,start,recipe,current=_load_context(project_dir,sid,aid,uid)
    if not accept_review:raise p.Blocked("超分效果必须人工明确验收")
    result=qc_upscale(root,sid,aid,uid)
    if result["status"]!="needs_review" or result["technical"]["metrics"]["objective_status"]!="pass":
        raise p.Blocked("超分候选技术 QC 未通过")
    destination=storage.relative(destination)
    dst=storage.checked(root,destination)
    if any(dst.is_relative_to(root/folder) for folder in ("output/production","output/review","output/asset_tasks")):
        raise p.Blocked("交付不得写入内部候选或审核目录")
    if dst.exists() or dst.is_symlink():raise p.Blocked("目标已存在，不会覆盖")
    dst=storage.checked(root,destination,mkdir=True)
    with tempfile.TemporaryDirectory(prefix=".upscale-finish-",dir=dst.parent) as tmp:
        temp=Path(tmp)/("delivery"+dst.suffix.lower())
        delivered=finish_visual(root,result["artifact"]["path"],temp.relative_to(root).as_posix(),
                                 width=width,height=height,look=look)
        contract={"canvas":[width or recipe["canvas"][0],height or recipe["canvas"][1]]}
        quality=inspect_shot(project,row["shot"],root,[delivered],route=row["route"],image_contract=contract)
        if quality["metrics"]["objective_status"]!="pass":raise p.Blocked("交付后技术 QC 未通过")
        def guard():
            p._artifact(root,result["artifact"]);p._artifact(root,delivered);current()
            storage.checked(root,destination)
        publish_file(temp, dst, delivered["sha256"], guard=guard)
    delivered["path"]=destination
    record={"status":"finished","upscale_id":uid,"parent_attempt_id":aid,"human_review_acknowledged":True,
            "result":delivered}
    storage.publish(root,base+"/finish_"+storage.sha(storage.encoded(record))+".json",storage.encoded(record))
    return record
