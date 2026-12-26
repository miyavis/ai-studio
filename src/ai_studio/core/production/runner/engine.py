"""Bounded runner. Observations are evidence, not executable commands."""
from __future__ import annotations

from dataclasses import dataclass
import time
from copy import deepcopy

from ai_studio.core.asset_tasks.gate import load_project
from ai_studio.core.asset_tasks.ledger import storage
from . import ledger

# Every effect is a registered Python operation, never a shell/argv.
EFFECTS = frozenset({
    "initialize", "prepare_asset", "render_asset", "recover_asset", "review_asset",
    "approve_asset", "promote_asset", "render_music", "recover_music", "approve_music",
    "import_music", "analyze_music", "apply_music_analysis", "approve_timeline",
    "prepare_voice", "render_voice", "recover_voice", "approve_voice", "import_voice",
    "render_shot", "recover_shot", "new_take", "review_plan", "approve_plan", "select_stills",
    "select_final", "approve_soundtrack", "mix_soundtrack", "postprocess",
})
JOBS = frozenset({"render_asset", "render_music", "render_voice", "render_shot", "new_take"})
NEUTRAL_DECISIONS = frozenset({"approve_asset","promote_asset","approve_music","approve_timeline","apply_music_analysis"})
DECISIONS = frozenset({"approve_asset", "approve_music", "apply_music_analysis", "approve_timeline",
                       "approve_voice", "approve_plan", "select_stills", "select_final", "approve_soundtrack",
                       "promote_asset", "new_take", "postprocess"})


@dataclass(frozen=True)
class Step:
    action: str
    binding: dict
    subject: str = ""
    evidence: dict | None = None

    def __post_init__(self):
        if self.action not in EFFECTS or not isinstance(self.binding, dict):
            raise ValueError("invalid runner operation")
        if self.action in JOBS and not self.subject:
            raise ValueError("job reservations require a stable subject")

    def packet(self):
        return {"action": self.action, "binding": self.binding, "evidence": self.evidence or {},
                "decision_required": self.action in DECISIONS}


def revisions(root):
    # Core-owned freshness observation; runner's own ledger is excluded.
    from .observation import state_revision
    _, _, raw = load_project(root)
    return storage.sha(raw), state_revision(root)


def _packet(root, run_id, rows, observation, step=None):
    pr, sr = revisions(root)
    history=[{"actor":"delegated_agent","action":rows[e["reservation"]]["action"],
              "decision_ref":rows[e["reservation"]]["decision_ref"],"native_links":e.get("native_links",[]),
              "result":{k:v for k,v in e.get("result",{}).items() if k in
                        {"status","state","approval_id","candidate_id","attempt_id","export_id","plan_id","project_revision","registered","sha256"}}}
             for e in rows if e["kind"]=="result" and rows[e["reservation"]].get("decision_ref")]
    return {"run_id": run_id, "project_revision": pr, "state_revision": sr,
            "recent_decisions":history[-16:],
            "jobs_reserved": ledger.reserve_count(rows),
            "steps_reserved": sum(e["kind"] == "reserve" for e in rows),
            **observation, **({"next": step.packet()} if step else {})}


def _verify_history(root,rows):
    from ai_studio.core.project import decision
    for i,event in enumerate(rows):
        if event["kind"]!="result":
            continue
        prior=rows[i-1]
        if prior["kind"]!="reserve" or event["reservation"]!=prior["seq"]:
            raise ValueError("runner result does not match reservation")
        action=prior["action"]
        if action in DECISIONS:
            decision.verify_decision(root,prior["decision_ref"],action=action,binding=prior["binding"],
                                     conclusion="retry" if action=="new_take" else "approve")
        if action in NEUTRAL_DECISIONS and not event.get("native_links"):
            raise ValueError("missing native neutral receipt link")
        for link in event.get("native_links",[]):
            if storage.sha(storage.bounded(root,link["path"],64<<20))!=link["sha256"]:
                raise ValueError("native receipt linked to Agent decision has changed")


def _project_change(root,step,result,pr,before):
    after=revisions(root)[0]
    if after==pr:
        return after
    if step.action in {"initialize","apply_music_analysis","approve_voice","select_stills"}:
        if result.get("project_revision")!=after:
            raise ValueError("native returned project revision does not match current transition")
        return after
    if step.action=="promote_asset":
        # Asset registration returns a concrete entry and backup, not a revision.
        # Precisely reconstruct its permitted no-overwrite mutation.
        if result.get("registered") is not True or not result.get("project_backup"):
            raise ValueError("asset promotion did not prove registry write")
        if storage.sha(storage.bounded(root,result["project_backup"],8<<20))!=pr:
            raise ValueError("asset registry backup revision mismatch")
        proposed=deepcopy(before)
        entry=result["registry_entry"]
        if entry["reference"]["path"]!=step.binding["path"] or entry["reference"]["sha256"]!=step.binding["sha256"]:
            raise ValueError("registered asset differs from authorized observation")
        cards=proposed.setdefault("visual_assets",{}).setdefault(entry["collection"],{})
        card=cards.setdefault(entry["asset_id"],{"references":[]})
        if entry["reference"] not in card["references"]:
            card["references"].append(entry["reference"])
        if load_project(root)[1]!=proposed:
            raise ValueError("unexpected external mutation during registry registration")
        return after
    raise ValueError("unexpected project mutation during operation")


def _expected_project(auth,rows):
    return next((e["project_revision_after"] for e in reversed(rows)
                 if e["kind"]=="result" and "project_revision_after" in e),auth["initial_revision"])


def _compact(result):
    if not isinstance(result,dict):
        raise ValueError("native operation did not return a structured result")
    if len(storage.encoded(result)) <= 512 * 1024:
        return result
    keep={"status","state","plan_id","render_plan_id","candidate_id","attempt_id","approval_id","export_id",
          "shot_id","task_id","path","sha256","destination","registered","project_revision","job_id","prompt_id"}
    return {k:v for k,v in result.items() if k in keep} | {"truncated":True}


def _budget(spec, rows, step):
    limits = spec["limits"]
    if sum(e["kind"] == "reserve" for e in rows) >= limits["max_steps"]:
        return "authorization step budget exhausted"
    if step.action in JOBS:
        if ledger.reserve_count(rows) >= limits["max_jobs"]:
            return "authorization job budget exhausted"
        category = step.subject.split(":", 1)[0]
        limit = limits.get("max_attempts_per_" + category)
        if limit is not None and ledger.reserve_count(rows, step.subject) >= limit:
            return f"authorization attempt budget exhausted for {step.subject}"
    return None


def status(project_dir, run_id, *, adapter=None):
    from ai_studio.core.project import decision
    root, _, _ = load_project(project_dir)
    auth = decision.read_authorization(root, run_id, active=False)
    rows = ledger.events(root, run_id)
    _verify_history(root,rows)
    expired=time.time()>=auth["spec"]["expires_at"]
    revoked=decision._revocation(root,auth)
    if revoked is not None or expired:
        return _packet(root,run_id,rows,{"status":"revoked" if revoked is not None else "expired",
                                        "authorization_state":"revoked" if revoked is not None else "expired",
                                        "reason":"historical receipts remain readable; execution is not permitted"})
    try:
        decision.read_authorization(root,run_id,active=True)
    except ValueError as exc:
        return _packet(root,run_id,rows,{"status":"blocked","authorization_state":"invalid","reason":str(exc)})
    if adapter is None:
        from .native import Native
        adapter = Native()
    outstanding = ledger.unresolved(rows)
    step, observation = adapter.observe(root, auth["spec"], rows, None)
    if revisions(root)[0]!=_expected_project(auth,rows):
        observation={"status":"blocked","reason":"project changed outside this run; explicit new authorization required"}
    if outstanding:
        observation = {**observation, "status": "interrupted", "unresolved_reservation": outstanding}
    return _packet(root, run_id, rows, observation, step)


def run(project_dir, run_id, *, choice=None, decision_ref=None, steps=20, wall_seconds=60,
        adapter=None):
    """Drive fixed actions, pausing for truthful evidence, no new POST after uncertainty."""
    from ai_studio.core.project import decision
    if type(steps) is not int or not 1 <= steps <= 100:
        raise ValueError("runner steps must be in 1..100")
    if type(wall_seconds) is not int or not 1 <= wall_seconds <= 600:
        raise ValueError("runner wall_seconds must be in 1..600")
    if choice is not None and (not isinstance(choice, dict) or choice.get("action") not in EFFECTS):
        raise ValueError("runner choice must be a typed object")
    if decision_ref is not None and (not isinstance(decision_ref, dict) or
                                     decision_ref.get("run_id") != run_id):
        raise ValueError("decision does not belong to this run")
    root, _, _ = load_project(project_dir)
    auth = decision.read_authorization(root, run_id, active=True)
    if adapter is None:
        from .native import Native
        adapter = Native()
    deadline = time.monotonic() + wall_seconds
    with storage.claim(root, ledger.BASE + "/claim", create=True) as acquired:
        if not acquired:
            raise ValueError("another project runner is active")
        rows = ledger.events(root, run_id)
        _verify_history(root,rows)
        spec = auth["spec"]
        outstanding = ledger.unresolved(rows)
        if revisions(root)[0]!=_expected_project(auth,rows) and not outstanding:
            return _packet(root,run_id,rows,{"status":"blocked","reason":"project changed outside verified runner transition; new authorization required"})
        if outstanding:
            # Reconcile only from an original immutable native receipt, not from
            # an assumed timeout, changed project, or new action proposed by caller.
            observation = adapter.reconcile(root, outstanding)
            if observation is None:
                return _packet(root, run_id, rows, {
                    "status": "interrupted", "reason": "Cannot prove original operation outcome; inspect original receipts; no resubmission.",
                    "unresolved_reservation": outstanding})
            # Changed project after a crash is accepted only for a native
            # transition reconstructed from the exact pre-effect backup.
            step=Step(outstanding["action"],outstanding["binding"],outstanding["subject"])
            before_rev=outstanding["project_revision"]
            if revisions(root)[0]!=before_rev:
                backup=observation.get("project_backup")
                if not backup:
                    return _packet(root,run_id,rows,{"status":"interrupted","reason":"interrupted project update has no verified backup"})
                raw=storage.bounded(root,backup,8<<20)
                if storage.sha(raw)!=before_rev:
                    raise ValueError("interrupted native backup revision mismatch")
                import json
                before=json.loads(raw.decode("utf-8-sig"))
            else:
                before=load_project(root)[1]
            after=_project_change(root,step,observation,before_rev,before)
            links=adapter.audit_links(root,step,observation) if step.action in NEUTRAL_DECISIONS else []
            ledger.append(root, run_id, rows, {"kind": "result", "reservation": outstanding["seq"],
                "result": _compact(observation), "reconciled": True,"project_revision_after":after,"native_links":links})
        for _ in range(steps):
            auth = decision.read_authorization(root, run_id, active=True)
            pr, sr = revisions(root)
            if pr!=_expected_project(auth,rows):
                return _packet(root,run_id,rows,{"status":"blocked","reason":"project changed between runner effects; new authorization required"})
            before=load_project(root)[1]
            step, observation = adapter.observe(root, auth["spec"], rows, choice)
            if revisions(root) != (pr, sr):
                return _packet(root, run_id, rows, {"status": "blocked", "reason": "native state changed during observation"})
            if step is None:
                return _packet(root, run_id, rows, observation)
            if choice and choice["action"] != step.action:
                return _packet(root,run_id,rows,{"status":"blocked","reason":"choice is not current operation"},step)
            if step.action not in auth["spec"]["actions"]:
                return _packet(root, run_id, rows, {**observation, "status": "blocked",
                                                   "reason": f"action not authorized: {step.action}"}, step)
            decision.require_action(root, run_id, step.action, step.binding)
            if step.action in DECISIONS:
                if decision_ref is None:
                    return _packet(root, run_id, rows, {**observation, "status": "needs_decision"}, step)
                # Native decision implementations also revalidate inside their locks.
                record=decision.verify_decision(root, decision_ref, action=step.action, binding=step.binding, for_apply=True,
                                                conclusion="retry" if step.action=="new_take" else "approve")
                exact_media=step.action in {"approve_asset","promote_asset","approve_music"}
                if exact_media and not any(x["path"]==step.binding["path"] and x["sha256"]==step.binding["sha256"]
                                           for x in record["observation"]["evidence"]):
                    raise ValueError("decision did not observe the exact native candidate path and digest")
                if step.action=="approve_timeline":
                    audio=step.evidence["audio"]
                    if record["observation"]["method"] not in {"audio_listen","mixed_review"} or not any(
                      x["path"]==audio["relpath"] and x["sha256"]==audio["sha256"] for x in record["observation"]["evidence"]):
                        raise ValueError("timeline decision requires actual selected audio observation")
                if record["state_revision"]!=sr:
                    return _packet(root,run_id,rows,{"status":"blocked","reason":"decision native state revision changed"},step)
            elif decision_ref is not None:
                raise ValueError("unexpected decision for a non-decision operation")
            stop = _budget(spec, rows, step)
            if stop or time.monotonic() >= deadline:
                return _packet(root, run_id, rows, {"status": "paused", "reason": stop or "wall budget reached"}, step)
            if revisions(root) != (pr, sr):
                return _packet(root, run_id, rows, {"status": "blocked", "reason": "native state changed before reservation"})
            reservation = {"kind": "reserve", "action": step.action, "binding": step.binding,
                           "subject": step.subject, "job": step.action in JOBS, "reserved_ns": time.time_ns(),
                           "project_revision": pr, "state_revision": sr, "decision_ref": decision_ref}
            ledger.append(root, run_id, rows, reservation)
            seq = rows[-1]["seq"]
            try:
                decision.require_action(root, run_id, step.action, step.binding)
                if revisions(root) != (pr, sr):
                    raise ValueError("native state changed before effect")
                def guard():
                    if time.monotonic()>=deadline:
                        raise ValueError("wall deadline reached before native effect")
                    decision.require_action(root,run_id,step.action,step.binding)
                    if revisions(root)[0]!=pr:
                        raise ValueError("project revision changed during native operation")
                result = adapter.execute(root, step, decision_ref, deadline, guard=guard)
                after=_project_change(root,step,result,pr,before)
                links=adapter.audit_links(root,step,result) if step.action in NEUTRAL_DECISIONS else []
            except (OSError, ValueError, RuntimeError, TypeError, KeyError) as exc:
                # Deliberately leave reservation durable. The next resume is
                # allowed only if adapter can prove original outcome.
                return _packet(root, run_id, rows, {"status": "interrupted", "reason": str(exc),
                                                   "unresolved_reservation": rows[-1]})
            ledger.append(root, run_id, rows, {"kind": "result", "reservation": seq, "result": _compact(result),
                                             "project_revision_after":after,"native_links":links})
            choice, decision_ref = None, None
            if result.get("state", result.get("status")) in {"submitted", "pending", "unconfirmed", "blocked",
                    "failed", "interrupted_before_dispatch", "interrupted"}:
                return _packet(root, run_id, rows, {"status": "waiting" if result.get("state", result.get("status")) in
                    {"submitted","pending"} else "blocked", "last_result": result})
        return _packet(root, run_id, rows, {"status": "paused", "reason": "step batch finished"})
