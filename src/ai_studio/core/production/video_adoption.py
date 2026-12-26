"""Explicit reuse of original Pika protocol-1 outputs, never a new render receipt."""
from __future__ import annotations

import json
from contextlib import ExitStack
from pathlib import Path

from ai_studio.core.asset_tasks.ledger import storage
from ai_studio.core.comfy.runner import video_dialogue as packet
from ai_studio.core.comfy.environment import loopback
from . import durable, pipeline as p
from .qc import qc_toolchain, qc_toolchain_pin, use_qc_toolchain
from .still_adoption import _Evidence, _checked_manifest, _path


class _VideoEvidence(_Evidence):
    phase = "video"

    def __init__(self, root, project, plan):
        self.project = project
        self.histories = {}
        self.absent_reviews = set()
        try:
            self.qc_tools = qc_toolchain()
            self.qc_pin = qc_toolchain_pin(self.qc_tools)
        except OSError as exc:
            raise p.Blocked(f"video adoption QC toolchain unavailable: {exc}") from exc
        super().__init__(root,plan)

    def read(self, rel, limit):
        self._pin(rel)
        if storage.checked(self.root,rel).stat().st_nlink != 1:
            raise p.Blocked("video adoption evidence must be a single-link file")
        return storage.bounded(self.root,rel,limit)

    def history(self,sid):
        folder=storage.directory(self.root,"output/production/attempts")
        return {path.name:p._receipts(self.root,path.name,sid) for path in sorted(folder.iterdir())} if folder.exists() else {}

    def recheck(self):
        super().recheck()
        try:
            current_tools = qc_toolchain()
            if current_tools != self.qc_tools or qc_toolchain_pin(current_tools) != self.qc_pin:
                raise p.Blocked("video QC toolchain changed during adoption")
        except OSError as exc:
            raise p.Blocked(f"video adoption QC toolchain unavailable: {exc}") from exc
        if any(storage.checked(self.root,rel).exists() for rel in self.absent_reviews):
            raise p.Blocked("new original visual QC record appeared during adoption")
        if any(self.history(sid)!=before for sid,before in self.histories.items()):
            raise p.Blocked("video attempt history changed during adoption")
        for pid,plan in self.plans.items():
            if self._read_plan(self.root,pid)!=plan:
                raise p.Blocked("video approval changed during adoption")

    def verify(self,sid,pin,*,record_toolchain=True):
        tid=self.target["plan_id"]
        source_pid,aid=pin["plan_id"],pin["attempt_id"]
        if (source_pid==tid or self.target.get("video_carry_forward",{}).get(str(sid))!=pin):
            raise p.Blocked("video adoption requires an explicitly approved original carry-forward pin")
        old=self.plan(source_pid)
        source,target=p._select(old,sid),p._select(self.target,sid)
        if (old.get("director_phase")!="video" or str(sid) in old.get("video_carry_forward",{})
                or old.get("production_flow")!=self.target.get("production_flow")
                or old.get("director_storyboard")!=self.target.get("director_storyboard")
                or old.get("asset_task_review")!=self.target.get("asset_task_review")
                or source!=target or source.get("status")!="ready"
                or source["shot_sha256"]!=p._sha(p._bytes(source["shot"]))
                or source["route"].get("render_mode")!="pika-dialogue-take"):
            raise p.Blocked(f"shot {sid} original video intent, assets, timing or route changed")
        history=self.history(sid);self.histories[sid]=history
        if history.get(tid) or any(c["status"] in {"submitted","unconfirmed"} for attempts in history.values() for c in attempts):
            raise p.Blocked(f"shot {sid} has conflicting current or unresolved historical attempts")
        receipt=next((c for c in history.get(source_pid,[]) if c["attempt_id"]==aid),None)
        if (receipt is None or receipt.get("status")!="rendered" or receipt.get("submission_protocol")!=1
                or receipt.get("workflow_id")!="pika-dialogue-take" or receipt.get("route_id")!=source["route"]["route_id"]
                or receipt.get("artifact",{}).get("kind")!="video"):
            raise p.Blocked(f"shot {sid} missing original terminal Pika candidate")
        prefix=f"output/production/attempts/{source_pid}/{sid}/{aid}"
        receipts={name:self.read(f"{prefix}/{name}.json",1<<20) for name in ("started","dispatch","submitted","result")}
        if (p._sha(receipts["result"])!=pin["result_sha256"]
                or receipt["artifact"]["sha256"]!=pin["artifact_sha256"]):
            raise p.Blocked("original terminal result or reviewed video bytes differ from approved carry-forward pin")
        start=json.loads(receipts["started"])
        # Use the original ledger policy for both synchronous and explicitly
        # recovered candidates; recovered render_id is a deterministic derivative
        # of the same accepted prefix/attempt, never a new POST or arbitrary ID.
        durable.validate_terminal(self.root,prefix,start,receipt,is_shot=True)
        _,accepted=durable.read_dispatch(self.root,prefix,start)
        if (accepted is None or accepted.get("graph_sha256")!=pin["graph_sha256"]
                or accepted["output_node"]!="7" or accepted["output_key"]!="images" or accepted["media_type"]!="video"):
            raise p.Blocked("video carry-forward does not bind the original accepted dispatch")
        self.visual_review(source_pid, sid, source, receipt, pin["review"])
        packet_proof=self.packet_proof(old,source,accepted,pin["seed"])
        artifact=receipt["artifact"]
        self._pin(artifact["path"])
        if storage.checked(self.root,artifact["path"]).stat().st_nlink!=1:
            raise p.Blocked("adopted video may not be a hardlink")
        p._artifact(self.root,artifact)
        with use_qc_toolchain(self.qc_tools):
            qc=p._inspect(self.root,self.project,target,[receipt],receipt)
        if qc["status"] not in {"pass","needs_review"} or qc["metrics"]["objective_status"]!="pass":
            raise p.Blocked(f"shot {sid} failed current video objective QC")
        entry={"shot_id":sid,"source_plan_id":source_pid,"attempt_id":aid,"pin":pin,
               "row_sha256":p._sha(p._bytes(source)),"route_id":receipt["route_id"],"artifact":artifact,
               "source_approval_sha256":self.approvals[source_pid],"target_approval_sha256":self.approvals[tid],
               "packet":packet_proof,"qc_sha256":p._sha(p._bytes(qc)),
               **({"qc_toolchain":self.qc_pin} if record_toolchain else {}),
               **{name+"_sha256":p._sha(raw) for name,raw in receipts.items()}}
        return entry,receipt

    def visual_review(self,pid,sid,row,receipt,review):
        rel=f"output/production/video_visual_qc/{pid}/{sid:02d}-{receipt['attempt_id']}.json"
        path=storage.checked(self.root,rel)
        if not path.exists():
            if "record_sha256" in review:
                raise p.Blocked("original visual QC record is missing")
            self.absent_reviews.add(rel)
            return  # No existing visual ledger; new approved explicit notes bind the clip.
        raw=self.read(rel,1<<20);record=json.loads(raw)
        source=row["route"]["director_source"]["sha256"]
        note=record.get("visual_notes") or record.get("actual_observation")
        # Legacy schema 1 contains a combined observer attestation, not
        # independent identity proof. The new plan approves its exact text.
        supported_record=(record.get("dual_agent_visual") is True or
              (record.get("schema_version")==1 and "dual_agent_visual" not in record and
               isinstance(record.get("actual_observation"),str)))
        if (review.get("record_sha256")!=p._sha(raw) or review["notes"]!=[note]
                or record.get("visual_result")!="pass" or not supported_record
                or (record.get("plan_id"),record.get("shot_id"),record.get("attempt_id"),record.get("job_id"))
                    !=(pid,sid,receipt["attempt_id"],receipt.get("job_id"))
                or record.get("artifact")!=receipt["artifact"]
                or record.get("source_sha256",record.get("source_still_sha256"))!=source
                or record.get("generated_frames")!=row["route"]["render_frames"]
                or record.get("edit_frames")!=row["route"]["timing"]["frames"]):
            raise p.Blocked(f"shot {sid} original visual QC record is not the exact approved GO evidence")

    def packet_proof(self,old,row,accepted,seed):
        sid=row["shot_id"];route=row["route"]
        # The unchanged complete row, frames manifest and production flow were
        # authenticated above. Rebuild with the true historical plan identity,
        # not the new project hash or a seed inferred from the new plan.
        self._pin(route["director_source"]["path"])
        if route.get("audio_guide"):
            self._pin(route["audio_guide"]["audio"]["path"])
        _,take,files=packet._build_packet(self.root,self.project,old["project_sha256"],sid,packet._editor(old,route),route)
        _,base,manifest,files=packet._packet_from_build(self.root,take,files,take["plan_id"])
        for name,data in files.items():
            if self.read(f"{base}/{name}",len(data))!=data:
                raise p.Blocked("historical Pika packet differs from rebuilt approved recipe")
        graph=json.loads(files["graph_api.json"])
        if graph["12"]["inputs"]["seed"]!=seed:
            raise p.Blocked("video carry-forward seed differs from original recipe")
        stage_dir=storage.directory(self.root,base+"/staging")
        matches=[]
        if stage_dir.exists():
            for stamp in sorted(stage_dir.glob("*.json")):
                if stamp.name.endswith(".graph_api.json"):
                    continue
                rel=stamp.relative_to(self.root).as_posix()
                raw=self.read(rel,1<<20);data=json.loads(raw)
                graph_rel=stamp.with_suffix(".graph_api.json").relative_to(self.root).as_posix()
                execution=self.read(graph_rel,2<<20)
                if not loopback(data.get("endpoint")) or not Path(data.get("input_dir","")).is_absolute():
                    raise p.Blocked("invalid original Pika stage endpoint")
                _,expected=packet.stage_evidence(self.root,self.root/base,manifest,files,data["endpoint"],Path(data["input_dir"]),graph=execution)
                if raw!=expected or stamp.stem!=packet._hash(raw):
                    raise p.Blocked("original Pika stage proof differs from packet")
                executed=json.loads(execution)
                if execution!=packet._json(executed):
                    raise p.Blocked("original staged execution graph is not canonical")
                _normalized_graph(graph,executed)
                executed["7"]["inputs"]["filename_prefix"]=accepted["output_prefix"]
                if storage.sha(storage.encoded(executed))==accepted["graph_sha256"]:
                    matches.append({"take_plan_id":take["plan_id"],"manifest_sha256":packet._hash(files["manifest.json"]),
                                    "stamp":rel,"stamp_sha256":packet._hash(raw),"graph_sha256":packet._hash(execution)})
        if len(matches)!=1:
            raise p.Blocked("original accepted Pika execution graph must match one exact stage proof")
        return matches[0]


def _normalized_graph(recipe,execution):
    """Only the same known cosmetic/performance ports may differ at staging."""
    from copy import deepcopy
    a,b=deepcopy(recipe),deepcopy(execution)
    codecs={name for name in ("codec","format.codec") if name in b["7"]["inputs"]}
    if len(codecs)!=1:
        raise p.Blocked("original staged SaveVideo codec binding is invalid")
    before,after=a["12"]["inputs"],b["12"]["inputs"]
    for name in ("clear_vram_between_segments","clear_vram_before_refine","clear_vram_before_face_refine","clear_vram_before_decode"):
        if name in after and after[name]!=before.get(name) and type(after[name]) is not bool:
            raise p.Blocked("invalid historical performance port normalization")
    for name in ("bd_grp_sample","bd_grp_advanced","bd_grp_perf","minimax_director_ui"):
        if name in after and after[name]!=before.get(name) and not isinstance(after[name],str):
            raise p.Blocked("invalid historical UI port normalization")
    for graph in (a,b):
        fields=graph["7"]["inputs"]
        for name in ("codec","format.codec"):
            if name in fields and fields[name]!=recipe["7"]["inputs"].get(name):
                raise p.Blocked("original SaveVideo codec changed")
            fields.pop(name,None)
        director=graph["12"]["inputs"]
        for name in ("clear_vram_between_segments","clear_vram_before_refine","clear_vram_before_face_refine","clear_vram_before_decode",
                     "bd_grp_sample","bd_grp_advanced","bd_grp_perf","minimax_director_ui"):
            director.pop(name,None)
    if a!=b:
        raise p.Blocked("original staged Pika graph changes approved executable recipe")


def adopted_videos(root,project,plan,*,only_ids=None):
    root=storage.root_path(root)
    pins=plan.get("video_carry_forward",{})
    if plan.get("director_phase")!="video" or not pins:
        return {}
    data=_checked_manifest(root,plan)
    if data is None:
        return {}
    if {str(row["shot_id"]) for row in data["entries"]}!=set(pins):
        raise p.Blocked("video adoption manifest differs from approved carry-forward pins")
    evidence=_VideoEvidence(root,project,plan);evidence._pin(_path(plan["plan_id"]))
    out={}
    for entry in data["entries"]:
        sid=entry["shot_id"]
        if only_ids is not None and sid not in only_ids:
            continue
        pinned = "qc_toolchain" in entry
        if pinned and entry["qc_toolchain"] != evidence.qc_pin:
            raise p.Blocked("original video QC toolchain differs; configure the exact approved QC executables")
        actual,receipt=evidence.verify(sid,pins[str(sid)],record_toolchain=pinned)
        if actual!=entry:
            if not pinned and actual.get("qc_sha256") != entry.get("qc_sha256"):
                raise p.Blocked("original video adoption/QC evidence changed; configure the original QC executables to reproduce its exact evidence")
            raise p.Blocked("original video adoption/QC evidence changed")
        out[sid]={**receipt,"adoption":{"adoption_id":data["adoption_id"],"source_plan_id":entry["source_plan_id"]}}
    evidence.recheck()
    if _checked_manifest(root,plan)!=data:
        raise p.Blocked("video adoption manifest changed during verification")
    return out


def adopted_candidates(root,project,plan,*,only_ids=None):
    from .still_adoption import adopted_stills
    if plan.get("director_phase")=="video":
        return adopted_videos(root,project,plan,only_ids=only_ids)
    return adopted_stills(root,plan,only_ids=only_ids)


def adopt_videos(project_dir,target_pid,selection):
    """Explicit candidate admission, not dispatch or final selection approval."""
    from .shot_recovery import lock_dir
    from .director_phase import PROJECT_CLAIM,REGISTRY_CLAIM
    root=storage.root_path(project_dir)
    with ExitStack() as stack:
        for lock in (PROJECT_CLAIM,REGISTRY_CLAIM):
            if not stack.enter_context(storage.claim(root,lock,create=True)):
                raise p.Blocked("a project/asset action is in progress")
        _,project,plan=p._context(root,_reuse_asset_snapshot=True)
        p._match(plan,target_pid);p._review(root,plan,"check")
        pins=plan.get("video_carry_forward",{})
        if not pins or selection!=pins:
            raise p.Blocked("adopt-videos must exactly name the approved original carry-forward selections")
        for sid in sorted(map(int,pins)):
            if not stack.enter_context(storage.claim(root,lock_dir(sid),create=True)):
                raise p.Blocked("a shot is in progress")
        def evaluate():
            evidence=_VideoEvidence(root,project,plan)
            entries=[evidence.verify(sid,pins[str(sid)])[0] for sid in sorted(map(int,pins))]
            evidence.recheck()
            return entries
        entries=evaluate()
        body={"schema_version":1,"target_plan_id":target_pid,"entries":entries}
        record={**body,"adoption_id":p._sha(p._bytes(body))}
        def guard():
            if p.plan_project(root)!=plan:
                raise p.Blocked("current approved video plan changed during adoption")
            p._review(root,plan,"check")
            if evaluate()!=entries:
                raise p.Blocked("original video adoption evidence changed during publishing")
        storage.publish(root,_path(target_pid),p._bytes(record),guard=guard)
        return {"status":"adopted","adopted_count":len(entries),**record}
