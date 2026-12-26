"""Explicit adoption of original still candidates between equivalent approved plans.

This is not a render or a selection approval. Only the immutable adoption
manifest changes; evidence still points to the ORIGINAL attempt and artifact.
"""
from __future__ import annotations

from contextlib import ExitStack

from ai_studio.core.asset_tasks.ledger import storage
from .shot_pipeline.evidence import Blocked, _bytes, _sha, _id, _shot_id, _artifact, _receipts
from .shot_pipeline.planning import _select

BASE = "output/production/adoptions"


def _path(pid):
    return f"{BASE}/{_id(pid,64,'plan_id')}/manifest.json"


class _Evidence:
    """Cache the two historical approved plans within a single verification."""
    phase = "stills"

    def __init__(self, root, target, *, frozen_selection=False):
        from .director_phase import _approved_review
        self.root, self.target = root, target
        self.frozen_selection = frozen_selection
        self.plans = {}
        self.approvals = {}
        self.versions = {}
        self._read_plan = _approved_review
        if self.plan(target["plan_id"]) != target:
            raise Blocked("adoption target differs from frozen approved plan")
        if target.get("director_phase") != self.phase or target.get("production_flow") is None:
            raise Blocked("adoption requires an approved unified still plan")

    def plan(self, pid):
        if pid not in self.plans:
            folder=f"output/production/reviews/{pid}"
            self._pin(*(f"{folder}/{name}" for name in ("plan.json","index.html","approval.json")))
            self.plans[pid] = self._read_plan(self.root, pid)
            self.approvals[pid] = _sha(storage.bounded(self.root,folder+"/approval.json",4096))
        return self.plans[pid]

    def _pin(self,*paths):
        for path in paths:
            version=storage.version(self.root,path)
            if path in self.versions and self.versions[path]!=version:
                raise Blocked("adoption evidence changed while checking")
            self.versions[path]=version

    def recheck(self):
        if any(storage.version(self.root,path)!=version for path,version in self.versions.items()):
            raise Blocked("adoption evidence changed while checking")

    def _attempts(self, sid, source_pid):
        folder = storage.directory(self.root, "output/production/attempts")
        source = []
        if self.frozen_selection:
            # The explicitly approved still selection is already sealed. Its
            # source/target still receipts remain authoritative, but a new video
            # job must not invalidate its own input while publishing started or
            # dispatch records. Video submission/recovery has its own strict
            # current/historical attempt checks; admission below stays global.
            plans = (source_pid, self.target["plan_id"])
        else:
            plans = (_id(path.name,64,"historical plan_id") for path in sorted(folder.iterdir())) if folder.exists() else ()
        for pid in plans:
            attempts = _receipts(self.root,pid,sid)
            if any(a["status"] in {"submitted","unconfirmed"} for a in attempts):
                raise Blocked(f"shot {sid} has an unresolved original submission")
            if pid == source_pid:
                source = attempts
        return source

    def verify(self, sid, source_pid, aid):
        from . import durable
        _shot_id(sid)
        _id(source_pid,64,"source plan id")
        _id(aid,32,"source attempt id")
        tid = self.target["plan_id"]
        if source_pid == tid:
            raise Blocked("adoption must bind a different original plan")
        old = self.plan(source_pid)
        if (old.get("director_phase") != "stills"
                or old.get("production_flow") != self.target["production_flow"]):
            raise Blocked("adoption cannot change the approved editorial flow")
        source, target = _select(old,sid), _select(self.target,sid)
        if (source != target or source.get("status") != "ready"
                or source["route"].get("media_type") != "image"
                or source["shot_sha256"] != _sha(_bytes(source["shot"]))):
            raise Blocked(f"shot {sid} changed intent, route, inputs or timing; render a new candidate")
        prefix = f"output/production/attempts/{source_pid}/{sid}/{aid}"
        receipt_paths={key:f"{prefix}/{key}.json" for key in ("started","dispatch","submitted","result")}
        self._pin(*receipt_paths.values())
        attempts = self._attempts(sid,source_pid)
        c = next((r for r in attempts if r["attempt_id"] == aid),None)
        if (not c or c.get("status") != "rendered" or c.get("submission_protocol") != 1
                or c.get("route_id") != source["route"]["route_id"]
                or c.get("artifact",{}).get("kind") != "image"):
            raise Blocked(f"shot {sid} requires its original terminal still receipt")
        start = storage.document(self.root,receipt_paths["started"])
        _, accepted = durable.read_dispatch(self.root,prefix,start)
        if accepted is None:
            raise Blocked("adoption requires accepted original dispatch")
        artifact = c["artifact"]
        self._pin(artifact["path"])
        if storage.checked(self.root,artifact["path"]).stat().st_nlink != 1:
            raise Blocked("adopted still may not be a hardlink")
        _artifact(self.root,artifact)
        entry = {"shot_id":sid, "source_plan_id":source_pid, "attempt_id":aid,
                 "row_sha256":_sha(_bytes(source)), "route_id":c["route_id"],
                 "source_approval_sha256":self.approvals[source_pid],
                 "target_approval_sha256":self.approvals[tid], "artifact":artifact,
                 **{key+"_sha256":_sha(storage.bounded(self.root,path,1<<20))
                    for key,path in receipt_paths.items()}}
        return entry,c


def _checked_manifest(root, plan):
    path = storage.checked(root, _path(plan["plan_id"]))
    if not path.exists():
        return None
    data = storage.document(root,_path(plan["plan_id"]))
    if (set(data) != {"schema_version","target_plan_id","entries","adoption_id"}
            or type(data["schema_version"]) is not int or data["schema_version"] != 1
            or data["target_plan_id"] != plan["plan_id"]
            or data["adoption_id"] != _sha(_bytes({k:v for k,v in data.items() if k!="adoption_id"}))
            or not isinstance(data["entries"],list) or not data["entries"]):
        raise Blocked("invalid or changed still adoption manifest")
    known = {row["shot_id"] for row in plan["shots"]}
    seen = set()
    for row in data["entries"]:
        sid = _shot_id(row["shot_id"])
        if sid in seen or sid not in known:
            raise Blocked("duplicate or unknown adopted shot")
        seen.add(sid)
    return data


def adopted_stills(root, plan, *, only_ids=None, _frozen_selection=False):
    """Meaningful current-plan candidate views, never new attempt receipts."""
    if plan.get("director_phase") != "stills":
        return {}
    data = _checked_manifest(root,plan)
    if data is None:
        return {}
    evidence = _Evidence(root,plan,frozen_selection=_frozen_selection)
    out = {}
    for entry in data["entries"]:
        sid = entry["shot_id"]
        if only_ids is not None and sid not in only_ids:
            continue
        actual, receipt = evidence.verify(sid,entry["source_plan_id"],entry["attempt_id"])
        if actual != entry:
            raise Blocked("original still adoption evidence changed")
        if any(r["attempt_id"] == receipt["attempt_id"] for r in _receipts(root,plan["plan_id"],sid)):
            raise Blocked("adopted attempt collides with a current attempt")
        out[sid] = {**receipt,"adoption":{"adoption_id":data["adoption_id"],
                      "source_plan_id":entry["source_plan_id"]}}
    evidence.recheck()
    return out


def adopt_stills(project_dir, target_pid, selection):
    """Explicitly admit one chosen ORIGINAL successful still per requested shot.

    The containing plan must already be approved; this does not approve final
    still selection, mutate the project, or dispatch a job.
    """
    from . import pipeline as p
    from .shot_recovery import lock_dir
    from .director_phase import PROJECT_CLAIM, REGISTRY_CLAIM
    root = storage.root_path(project_dir)
    if not isinstance(selection,dict) or not selection:
        raise Blocked("adopt-stills requires a nonempty explicit shot mapping")
    requested = {}
    for key,value in selection.items():
        if (not isinstance(key,str) or not key.isascii() or not key.isdigit() or key != str(int(key))
                or not isinstance(value,dict) or set(value)!={"plan_id","attempt_id"}):
            raise Blocked("invalid adoption selection mapping")
        requested[_shot_id(int(key))]=(_id(value["plan_id"],64,"source plan id"),
                                        _id(value["attempt_id"],32,"source attempt id"))
    contracts = {}
    with ExitStack() as stack:
        for lock in (PROJECT_CLAIM,REGISTRY_CLAIM,*(lock_dir(sid) for sid in sorted(requested))):
            if not stack.enter_context(storage.claim(root,lock,create=True)):
                raise Blocked("a project, asset or shot action is in progress")
        _,project,plan=p._context(root,_image_contracts=contracts,_reuse_asset_snapshot=True)
        p._match(plan,target_pid)
        p._review(root,plan,"check")
        def evaluate():
            evidence = _Evidence(root,plan)
            entries = []
            for sid,(source_pid,aid) in sorted(requested.items()):
                entry,c=evidence.verify(sid,source_pid,aid)
                if any(r["attempt_id"] == aid for r in _receipts(root,target_pid,sid)):
                    raise Blocked("adopted attempt collides with a current attempt")
                qc=p._inspect(root,project,_select(plan,sid),[c],c,contracts.get(sid))
                if qc["status"] not in {"pass","needs_review"} or qc["metrics"]["objective_status"]!="pass":
                    raise Blocked(f"shot {sid} failed current still QC")
                entries.append(entry)
            evidence.recheck()
            return entries
        entries=evaluate()
        body={"schema_version":1,"target_plan_id":target_pid,"entries":entries}
        record={**body,"adoption_id":_sha(_bytes(body))}
        def guard():
            if p.plan_project(root)!=plan:
                raise Blocked("current plan changed while adopting stills")
            p._review(root,plan,"check")
            if evaluate()!=entries:
                raise Blocked("original adoption evidence changed while publishing")
        storage.publish(root,_path(target_pid),_bytes(record),guard=guard)
        return {"status":"adopted","adopted_count":len(entries),**record}
