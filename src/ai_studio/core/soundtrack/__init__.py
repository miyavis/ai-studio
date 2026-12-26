"""Project-local audio assets, explicit sound timeline approval and offline mix."""
from __future__ import annotations

from pathlib import Path
import math
import tempfile

from ai_studio.core.asset_tasks.ledger import storage
from ai_studio.core.project import decision as delegation
from ai_studio.core.music.storage import sha_object, verify_audio
from .library import (BASE,MAX_AUDIO,assets,approve_asset,import_asset,import_candidate,
                      claim,doc,root_path,write)
from .timeline import plan,enabled,validate_edit
from .mixer import render_mix,_verify_wav

__all__=["import_asset","import_candidate","approve_asset","validate_edit","status","plan","approve","mix","require_mix","enabled"]


def _approval_path(pid):
    return f"{BASE}/plans/{storage.ident(pid,64,'sound plan ID')}/approval.json"


def _decision_binding(value):
    sources = {(row["source"]["path"], row["source"]["sha256"]) for row in
               value["cues"] + value["dialogue"] if row.get("role") != "silence"}
    return {"plan_id": value["plan_id"], "plan_sha256": sha_object(value),
            "sources": [{"path": path, "sha256": digest} for path, digest in sorted(sources)]}


def approval_binding(project_dir, plan_id):
    """Read-only binding of the current exact sound Cue plan."""
    value = plan(root_path(project_dir))
    storage.fail(value["plan_id"] == storage.ident(plan_id, 64, "sound plan ID"),
                 "声音时间轴已变化")
    return _decision_binding(value)


def _approval(value, fields=None):
    fields = fields if fields is not None else {"decision": "human-approved-sound-timeline"}
    return {"schema_version": 2 if "decision_ref" in fields else 1, "plan": value, **fields}


def _checked_approval(root,value,*,required):
    rel=_approval_path(value["plan_id"])
    path=storage.checked(root,rel)
    if not path.exists():
        storage.fail(not required,"声音 Cue 时间轴尚未批准，请核对 plan 后明确 approve")
        return None
    row=doc(root,rel)
    fields = delegation.check_approval_fields(root, row, _decision_binding(value),
                                              "approve_soundtrack", "human-approved-sound-timeline")
    storage.fail(row == _approval(value, fields), "声音 Cue 时间轴批准凭据已变化")
    return sha_object(row)


def approve(project_dir,plan_id,*,guard=None,decision_ref=None):
    root=root_path(project_dir)
    with claim(root):
        value=plan(root)
        storage.fail(storage.ident(plan_id,64,"sound plan ID")==value["plan_id"],"声音时间轴已变化，请重新规划")
        binding = _decision_binding(value)
        fields = delegation.approval_fields(root, binding, "approve_soundtrack",
                                             "human-approved-sound-timeline", decision_ref)
        def current():
            if guard:
                guard()
            if decision_ref is not None:
                delegation.verify_decision(root, decision_ref, action="approve_soundtrack",
                                           binding=binding, for_apply=True)
            storage.fail(plan(root)==value,"批准期间声音时间轴发生变化")
        write(root,_approval_path(plan_id),storage.encoded(_approval(value, fields)),current)
        return {"status":"approved","plan_id":plan_id,"approval_id":_checked_approval(root,value,required=True)}


def _mix_base(pid):
    return f"{BASE}/mixes/{storage.ident(pid,64,'sound plan ID')}"


def _receipt(root,value,approval_id,*,required):
    base=_mix_base(value["plan_id"])
    file=storage.checked(root,base+"/mix.json")
    if not file.exists():
        storage.fail(not required,"尚无当前已批准声音时间轴的混音")
        return None
    envelope=doc(root,base+"/mix.json")
    row=envelope.get("record")
    storage.fail(isinstance(row,dict) and set(envelope)=={"record","sha256"}
                 and envelope["sha256"]==sha_object(row),"混音凭据校验和不匹配")
    storage.fail(row["schema_version"]==1 and row["plan_id"]==value["plan_id"]
                 and row["approval_id"]==approval_id and row["path"]==base+"/mix.wav"
                 and row["duration_seconds"]==value["duration_seconds"]
                 and row["metrics"]["total_samples"]==value["total_samples"]
                 and row["metrics"]["clipping"] is False,
                 "混音凭据与当前声音时间轴不匹配")
    metrics=row["metrics"]
    peak=metrics.get("sample_peak")
    true_peak=metrics.get("true_peak_dbtp")
    loud=metrics.get("integrated_lufs")
    storage.fail(type(peak) in (int,float) and math.isfinite(peak) and 0<=peak<=1
                 and (true_peak is None or type(true_peak) in (int,float) and math.isfinite(true_peak) and true_peak<=0)
                 and (loud is None or type(loud) in (int,float) and math.isfinite(loud)),
                 "混音真实峰值或响度凭据无效")
    verify_audio(root,row["path"],row["sha256"])
    _verify_wav(storage.checked(root,row["path"]),value["total_samples"])
    return row | {"status":"mixed"}


def mix(project_dir,plan_id,*,guard=None):
    root=root_path(project_dir)
    with claim(root):
        value=plan(root)
        storage.fail(storage.ident(plan_id,64,"sound plan ID")==value["plan_id"],"声音时间轴已变化")
        approval_id=_checked_approval(root,value,required=True)
        previous=_receipt(root,value,approval_id,required=False)
        if previous is not None:
            return previous
        def current():
            if guard:
                guard()
            storage.fail(plan(root)==value and _checked_approval(root,value,required=True)==approval_id,
                         "混音期间音频或当前批准时间轴已变化")
        current()
        with tempfile.TemporaryDirectory(prefix="ai-studio-soundtrack-") as scratch:
            audio,metrics=render_mix(root,value,Path(scratch))
            data=audio.read_bytes()
            storage.fail(0<len(data)<=MAX_AUDIO,"交付声音文件超出安全大小限制")
            prefix=_mix_base(plan_id)
            row={"schema_version":1,"plan_id":plan_id,"approval_id":approval_id,
                 "path":prefix+"/mix.wav","sha256":storage.sha(data),
                 "duration_seconds":value["duration_seconds"],"metrics":metrics}
            write(root,row["path"],data,current)
            write(root,prefix+"/mix.json",storage.encoded({"record":row,"sha256":sha_object(row)}),current)
        return _receipt(root,value,approval_id,required=True)


def require_mix(project_dir):
    """Reverify the actual approved, current mix before use in video composition."""
    root=root_path(project_dir)
    value=plan(root)
    approval_id=_checked_approval(root,value,required=True)
    result=_receipt(root,value,approval_id,required=True)
    storage.fail(plan(root)==value,"混音复核期间当前输入发生变化")
    return result


def status(project_dir):
    root=root_path(project_dir)
    from ai_studio.core.project.director_init import _read,_parse
    project=_parse(_read(root,"project.json",8<<20))
    result={"assets":assets(root)}
    try:
        if not enabled(project):
            result["timeline"]={"status":"disabled"}
            return result
        value=plan(root)
        approval_id=_checked_approval(root,value,required=False)
        existing=_receipt(root,value,approval_id,required=False) if approval_id is not None else None
        result["timeline"]={"status":"mixed" if existing else "approved" if approval_id else "needs_approval",
                            "plan_id":value["plan_id"],"plan":value,"approval_id":approval_id,"mix":existing}
    except (OSError,ValueError,RuntimeError,KeyError,TypeError,OverflowError) as exc:
        result["timeline"]={"status":"blocked","reason":str(exc)}
    return result
