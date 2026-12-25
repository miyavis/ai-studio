"""Experimental manually dispatched native SeedVR2 visual candidate route."""
from __future__ import annotations

from contextlib import contextmanager
import re
from pathlib import Path
import tempfile

from ai_studio.core.asset_tasks.ledger import storage
from ai_studio.core.comfy import client as comfy
from ai_studio.core.postprocess.evidence import export_record
from ai_studio.core.postprocess import media as base_media

from . import graph, media

BASE = "output/video_sr"
MAX_FRAMES = 96
MAX_AREA = 1920 * 1080
MAX_PIXEL_FRAMES = 100_000_000
_JOB = re.compile(r"[A-Za-z0-9_-]{1,96}\Z")


class LocalClient:
    """Direct loopback GET only; operator runs the prepared graph manually."""
    def __init__(self):
        from ai_studio.core.comfy.transport import LoopbackTransport
        self.transport = LoopbackTransport(comfy.endpoint())
        self.identity = self.transport.base

    @contextmanager
    def scope(self):
        with comfy.scoped_transport(self.identity, self.transport):
            yield

    def paths(self):
        with self.scope():
            return storage.root_path(comfy.input_dir()), storage.root_path(comfy.output_dir())

    def capabilities(self):
        with self.scope():
            return comfy.object_info()

    def history(self, prompt_id):
        with self.scope():
            return comfy._get_json(f"{self.identity}/history/{prompt_id}", timeout=10,
                                   operation="核验已运行视觉超分原作业", retries=0)


def _client(api):
    from ai_studio.core.comfy.environment import loopback
    api = api if api is not None else LocalClient()
    if not loopback(api.identity):
        raise ValueError("仅支持已配置的独立本机 ComfyUI")
    return api


def _id(record):
    return storage.sha(storage.encoded(record))


def _spec(root, export_id, shot_id, width, height, offset, frames, seed, *, source=None):
    source = export_record(root, export_id) if source is None else source
    if type(shot_id) is not int or type(offset) is not int or offset < 0:
        raise ValueError("镜号与镜内偏移必须为非负整数")
    cut = next((row for row in source["cuts"] if row["shot_id"] == shot_id), None)
    if cut is None:
        raise ValueError("源正式成片无该已批准镜头")
    start = cut["start_frame"] + offset
    count = cut["end_frame"] - start if frames is None else frames
    if type(count) is not int or not 5 <= count <= MAX_FRAMES or start + count > cut["end_frame"]:
        raise ValueError("原型一次仅接受同一已批准镜内 5–96 帧；更长须明确指定帧窗")
    w, h = source["size"]
    if (type(width) is not int or type(height) is not int or width % 2 or height % 2
            or width <= w or height <= h or width * h != height * w
            or max(width,height) > 1920 or width * height > MAX_AREA
            or width * height * count > MAX_PIXEL_FRAMES):
        raise ValueError("目标须保持画幅比例、偶数尺寸、更高清且符合 1920x1080/1亿像素帧上限；不裁剪")
    if type(seed) is not int or not 0 <= seed < 2 ** 53:
        raise ValueError("随机种无效")
    value = {"schema_version": 1, "source": source, "shot_id": shot_id, "start_frame": start,
             "frames": count, "fps": 24, "size": [width, height], "seed": seed, "route": graph.VERSION,
             "weights": [graph.MODEL, graph.VAE],
             "native_recipe": {"pixel_frames_per_chunk": graph.CHUNK_FRAMES,
                               "latent_overlap": graph.CHUNK_OVERLAP, "color": "lab",
                               "steps": 1, "cfg": 1, "sampler": "euler", "scheduler": "simple"}}
    return {**value, "plan_id": _id(value)}


def preflight(project_dir, export_id, shot_id, width, height, *, offset=0, frames=None, seed=42, client=None):
    root = storage.root_path(project_dir)
    record = _spec(root, export_id, shot_id, width, height, offset, frames, seed)
    api = _client(client)
    checked = graph.check_capabilities(graph.native_graph(record), api.capabilities())
    return {**record, "status": "manual_preflight_only", "capabilities": checked,
            "gpu_inference_verified": False, "warnings": ["experimental_manual_review_required",
                "native_periodic_stutter_report_issue_16591", "native_int8_black_output_report"]}


def _directory(plan_id):
    return f"{BASE}/plans/{storage.ident(plan_id,64,'SeedVR2 plan ID')}"


def _recheck(root, plan):
    source = plan["source"]
    verified = export_record(root, source["export_id"])
    if verified != source:
        raise ValueError("批准导演源成片已变化")
    cut = next(r for r in source["cuts"] if r["shot_id"] == plan["shot_id"])
    recomputed = _spec(root, source["export_id"], plan["shot_id"], *plan["size"],
                       plan["start_frame"] - cut["start_frame"], plan["frames"], plan["seed"], source=verified)
    if recomputed != plan:
        raise ValueError("超分计划已变化或超出支持范围")


def prepare(project_dir, export_id, shot_id, width, height, expected_plan_id, *, offset=0, frames=None,
            seed=42, client=None):
    """Stage only content-bound approved picture and exact native graph. No POST."""
    root = storage.root_path(project_dir)
    checked = preflight(root, export_id, shot_id, width, height, offset=offset, frames=frames, seed=seed,
                        client=client)
    plan = {k:v for k,v in checked.items() if k not in {"status", "capabilities", "gpu_inference_verified", "warnings"}}
    if expected_plan_id != plan["plan_id"]:
        raise ValueError("必须明确指定已核对的当前 plan_id")
    api = _client(client)
    input_dir, output_dir = api.paths()
    base = _directory(plan["plan_id"])
    g = graph.native_graph(plan)
    name = g["1"]["inputs"]["file"]
    if input_dir != storage.root_path(input_dir) or output_dir != storage.root_path(output_dir):
        raise ValueError("不接受重定向本机 ComfyUI 输入/输出目录")
    with storage.claim(root, "output/workbench/jobs", create=True) as acquired:
        if not acquired:
            raise ValueError("该工程其他工作正在执行")
        with tempfile.TemporaryDirectory(prefix="studio-seedvr2-") as tmp:
            work = Path(tmp)
            original, clip = work/"original.mp4", work/"clip.mp4"
            media.copy_master(root, plan, original)
            media.extract(original, clip, plan)
            data = clip.read_bytes()
            digest = storage.sha(data)
            def guard():
                _recheck(root, plan)
                if api.paths() != (input_dir, output_dir):
                    raise ValueError("本机运行时目录已改变")
            storage.publish(input_dir, name, data, guard=guard)
            def stage_guard():
                guard()
                if storage.sha(storage.bounded(input_dir, name, media.MAX_OUTPUT)) != digest:
                    raise ValueError("本机绑定的超分输入已改变")
            graph.check_capabilities(g, api.capabilities(), input_staged=True)
            manifest = {"schema_version":1, "plan":plan, "input_file":name, "input_sha256":digest,
                        "graph_sha256":_id(g), "endpoint":api.identity,
                        "input_dir":str(input_dir), "output_dir":str(output_dir)}
            storage.publish(root, base+"/graph_api.json", storage.encoded(g), guard=stage_guard)
            storage.publish(root, base+"/manifest.json", storage.encoded(manifest), guard=stage_guard)
    return {**manifest, "status":"inputs_staged_not_submitted", "graph_path":f"{base}/graph_api.json",
            "next":"在同一个本机 ComfyUI 手动提交该 API graph，之后用原 prompt_id 导入；不自动下载/提交/替换"}


def _stage_scope(root, plan_id, api):
    base = _directory(plan_id)
    manifest = storage.document(root, base+"/manifest.json")
    plan = manifest["plan"]
    if plan["plan_id"] != plan_id:
        raise ValueError("超分准备凭据不匹配当前计划")
    _recheck(root, plan)
    g = graph.native_graph(plan)
    actual = storage.bounded(root, base+"/graph_api.json", 2 << 20)
    if actual != storage.encoded(g) or manifest["graph_sha256"] != _id(g):
        raise ValueError("准备后的超分 API graph 已被替换")
    input_dir, output_dir = api.paths()
    if (api.identity, str(input_dir), str(output_dir)) != (manifest["endpoint"],manifest["input_dir"],manifest["output_dir"]):
        raise ValueError("只允许核验原本地实例的输入和作业")
    if (manifest["input_file"] != g["1"]["inputs"]["file"] or
            storage.sha(storage.bounded(input_dir, manifest["input_file"], media.MAX_OUTPUT)) != manifest["input_sha256"]):
        raise ValueError("准备的本机输入已经改变")
    return manifest, plan, g, input_dir, output_dir


def _result_file(api, prompt_id, graph_data, output_dir):
    if not isinstance(prompt_id, str) or not _JOB.fullmatch(prompt_id):
        raise ValueError("原作业 ID 无效")
    history = api.history(prompt_id)
    if not isinstance(history,dict) or set(history) != {prompt_id}:
        raise ValueError("找不到唯一原作业；不重新提交")
    record = history[prompt_id]
    if not isinstance(record,dict):
        raise ValueError("原作业历史结构无效")
    status,prompt,outputs = record.get("status",{}),record.get("prompt",[]),record.get("outputs",{})
    if (not isinstance(status,dict) or status.get("completed") is not True or status.get("status_str") != "success"
            or not isinstance(prompt,list) or len(prompt) < 3 or prompt[1] != prompt_id
            or storage.encoded(prompt[2]) != storage.encoded(graph_data)
            or not isinstance(outputs,dict) or not {graph.SINK} <= set(outputs) <= {"1",graph.SINK}):
        raise ValueError("原作业未成功且精确执行准备的 API graph，拒绝导入")
    if "1" in outputs:
        preview = outputs["1"]
        if not isinstance(preview,dict):
            raise ValueError("输入预览记录异常")
        active = [value for key,value in preview.items() if key in {"videos","images","gifs"} and value]
        if (len(active)!=1 or not isinstance(active[0],list) or len(active[0])!=1
                or not isinstance(active[0][0],dict)
                or active[0][0].get("filename")!=graph_data["1"]["inputs"]["file"]
                or active[0][0].get("subfolder")!="" or active[0][0].get("type")!="input"):
            raise ValueError("不能证明额外历史记录只是当前输入预览")
    sink = outputs[graph.SINK]
    if not isinstance(sink,dict):
        raise ValueError("原输出记录无效")
    active = [v for k,v in sink.items() if k in {"images","videos","gifs"} and v]
    if (set(sink)-{"images","videos","gifs","animated"} or len(active)!=1
            or not isinstance(active[0],list) or len(active[0])!=1):
        raise ValueError("SeedVR2 原作业未产生唯一视频结果")
    item = active[0][0]
    if not isinstance(item,dict):
        raise ValueError("原输出路径无效")
    prefix = graph_data[graph.SINK]["inputs"]["filename_prefix"]
    filename = item.get("filename")
    if (item.get("type")!="output" or item.get("subfolder")!="" or not isinstance(filename,str)
            or not re.fullmatch(re.escape(prefix)+r"_[0-9]+_?\.mp4",filename)):
        raise ValueError("原视频不是已绑定的 SeedVR2 单一输出")
    path = storage.checked(output_dir, filename)
    if path.stat().st_nlink != 1:
        raise ValueError("超分输出不能是硬链接")
    return filename


def import_candidate(project_dir, plan_id, prompt_id, expected_sha256, *, client=None):
    """GET exact history, verify decoded picture/timings, preserve approved audio."""
    root, api = storage.root_path(project_dir), _client(client)
    digest = storage.ident(expected_sha256,64,"reviewed SeedVR2 video SHA-256")
    manifest, plan, g, input_dir, output_dir = _stage_scope(root,plan_id,api)
    filename = _result_file(api,prompt_id,g,output_dir)
    candidate_body = {"plan_id":plan_id,"prompt_id":prompt_id,"output_sha256":digest,"graph_sha256":_id(g)}
    candidate_id = _id(candidate_body)
    base = _directory(plan_id)+"/candidates/"+candidate_id
    def guard():
        current,*_rest = _stage_scope(root,plan_id,api)
        if current != manifest or _result_file(api,prompt_id,g,output_dir) != filename:
            raise ValueError("原作业或输入凭据发生变化")
        if storage.sha(storage.bounded(output_dir,filename,media.MAX_OUTPUT)) != digest:
            raise ValueError("经核对的 ComfyUI 输出发生变化")
    with storage.claim(root,"output/workbench/jobs",create=True) as acquired:
        if not acquired:
            raise ValueError("该工程有其他操作")
        with tempfile.TemporaryDirectory(prefix="studio-seedvr2-result-") as tmp:
            work = Path(tmp)
            original,silent,clip,final = (work/n for n in ("original.mp4","silent.mp4","clip.mp4","final.mp4"))
            data = storage.bounded(output_dir,filename,media.MAX_OUTPUT)
            if storage.sha(data)!=digest:
                raise ValueError("明确指定的视频摘要与原作业产物不一致")
            silent.write_bytes(data)
            clip.write_bytes(storage.bounded(input_dir,manifest["input_file"],media.MAX_OUTPUT))
            if storage.sha(clip.read_bytes()) != manifest["input_sha256"]:
                raise ValueError("本机分析输入已改变")
            source_info = media.copy_master(root,plan,original)
            media.verify_window(original,clip,plan)
            pins = media.finish(original,silent,final,plan,source_info)
            qc = media.motion_review(clip,silent,plan["frames"])
            if final.stat().st_size > media.MAX_OUTPUT:
                raise ValueError("超分候选超出独立产物上限")
            result = final.read_bytes()
            receipt = {**candidate_body, **pins, "candidate_id":candidate_id, "path":base+"/candidate.mp4",
                       "sha256":storage.sha(result), "status":"candidate_needs_review",
                       "source":plan["source"],"start_frame":plan["start_frame"],"frames":plan["frames"],
                       "size":plan["size"],"fps":24,"qc":qc,"gpu_inference_verified":False,
                       "provenance":"matching_history_and_current_staged_bytes_not_runtime_attestation"}
            storage.publish(root, receipt["path"], result, guard=guard)
            storage.publish(root,base+"/receipt.json",storage.encoded(receipt),guard=guard)
    return receipt
