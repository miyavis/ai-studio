"""Native fixed action catalogue. No authored command strings are executable."""
from __future__ import annotations

import uuid
from ai_studio.core.asset_tasks.gate import load_project
from ai_studio.core.asset_tasks.ledger import storage
from .engine import Step


def _block(reason, **details):
    return None, {"status": "blocked", "reason": str(reason), **details}


def _choice(action, **details):
    return None, {"status": "needs_choice", "choice_action": action, **details}


def _step(action, binding, subject="", evidence=None):
    return Step(action, binding, subject, evidence), {"status": "ready"}


def _match(choice, action, keys):
    return choice is not None and choice.get("action") == action and set(choice) == {"action", *keys}


def _check_choice(choice, action, keys):
    if not _match(choice, action, keys):
        raise ValueError(f"expected exact typed choice {action}: {sorted(keys)}")


def _sha_choice(row, key):
    return storage.ident(row[key], 64, key)


def _safe_retry(rows, action, key, value):
    # Repeated operations across different plan/fingerprint revisions are never
    # inferred just because a prior job's outcome went missing.
    return not any(e["kind"]=="reserve" and e["action"]==action and e["binding"].get(key)==value
                   for e in rows)


def _submitted_visual_client():
    from ai_studio.core.comfy.client import require_h3_attention
    from ai_studio.core.production.routing import LocalVisualClient
    class SubmitOnly(LocalVisualClient):
        def preflight_runtime(self, graph):
            require_h3_attention(graph, require_observed_success=True)

        def wait(self, job):
            # Native durable DispatchClient already recorded accepted job ID.
            raise TimeoutError("runner yields immediately after accepted job; resume uses original GET")
    return SubmitOnly()


def _submitted_music_client():
    from ai_studio.core.music.comfy_api import LocalMusicClient
    class SubmitOnly(LocalMusicClient):
        def wait(self, prompt):
            return None
    return SubmitOnly()


class Native:
    """All operations call existing APIs; test clients may be injected."""
    def __init__(self, *, visual_client=None, music_client=None, voice_client=None,
                 history_client=None):
        self.visual_client = visual_client
        self.music_client = music_client
        self.voice_client = voice_client
        self.history_client = history_client

    def observe(self, root, spec, rows, choice):
        try:
            return self._observe(root, spec, rows, choice)
        except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
            return _block(exc)

    def _observe(self, root, spec, rows, choice):
        from ai_studio.core.production.director_phase import settings
        from ai_studio.core.asset_tasks.flows.intent import flow_intent
        from ai_studio.core.production import pipeline
        from ai_studio.core.postprocess import status as exports
        root, project, raw = load_project(root)
        kind = spec["kind"]
        rev = storage.sha(raw)
        cfg = settings(project)
        if cfg is None:
            return _step("initialize", {"kind": kind, "project_revision": rev})
        if project.get("production", {}).get("kind") != kind:
            return _block("authorization kind does not match project")
        destination = spec["output"]["destination"]
        # A real export receipt, not a filename, establishes success.
        from ai_studio.core.postprocess.evidence import export_record, EXPORTS, fingerprint
        records = exports(root)
        prior = [x for x in records["exports"] if x["source"] == destination]
        if prior:
            if len(prior) != 1:
                return _block("ambiguous export receipts for authorized destination")
            source = export_record(root, prior[0]["export_id"])
            # Current run must have recorded the exact final selection; arbitrary
            # historical exports at this destination are not a new completion.
            matching = [e for e in rows if e["kind"]=="reserve" and e["action"]=="select_final"
                        and e["binding"].get("destination")==destination]
            manifest=storage.document(root,f"{EXPORTS}/{source['export_id']}/export.json")
            if not any(all(manifest.get(k)==v for k,v in e["binding"].items())
                       and manifest.get("decision_ref")==e.get("decision_ref") for e in matching):
                return _block("authorized destination already occupied by prior export", export=source)
            request = spec["output"].get("postprocess")
            if not request:
                return None, {"status": "completed", "export": source}
            from ai_studio.core import postprocess
            plan = postprocess.plan(root, source["export_id"], **request)
            if plan["status"]=="destination_exists":
                # Native render validates and reuses exact result or fails closed.
                observed=next((e["result"] for e in reversed(rows) if e["kind"]=="result" and
                            e["result"].get("plan_id")==plan["plan_id"] and e["result"].get("status")=="derived"),None)
                if observed is not None and observed.get("destination")==request["destination"] and fingerprint(root,request["destination"])==observed.get("sha256"):
                    return None,{"status":"completed","export":source,"postprocess":observed}
                return _block("postprocess destination already occupied without a matching verified runner result")
            return _step("postprocess", {"export_id":source["export_id"], **request, "plan_id":plan["plan_id"]}, evidence=plan)
        if storage.checked(root,destination).exists():
            return _block("authorized destination exists without a verified export; never overwrite")
        if kind=="mv":
            from ai_studio.core.music.config import _lyrics
            lyrics=project.get("music",{}).get("lyrics","")
            mode="song" if _lyrics(lyrics.strip()) else "instrumental"
            part=self.music(root, spec, rows, choice, rev, mode=mode)
            if part is not None:
                return part
        part=self.assets(root, project, rows, choice, rev)
        if part is not None:
            return part
        if kind=="comic" and cfg["phase"]=="stills":
            part=self.voice(root, spec, rows, choice, project, rev)
            if part is not None:
                return part
        intent = flow_intent(project,root)
        if not intent or not intent.get("formal_ready"):
            return _block("authoring, approved audio or timeline incomplete", intent=intent)
        contracts={}
        root, project, plan=pipeline._context(root, _image_contracts=contracts, _reuse_asset_snapshot=True)
        if plan["project_sha256"]!=rev:
            return _block("project changed during observation")
        if plan["status"]!="ready":
            return _block("formal visual plan blocked", plan=plan)
        pid=plan["plan_id"]
        try:
            pipeline._review(root, plan, "check")
        except pipeline.Blocked as exc:
            if str(exc)=="尚未明确批准本计划":
                from ai_studio.core.production.shot_pipeline.review import review_binding
                binding=review_binding(root,pid)
                return _step("approve_plan",binding,evidence={"files":[
                    {"path":f"output/production/reviews/{pid}/plan.json","sha256":binding["plan_sha256"]},
                    {"path":f"output/production/reviews/{pid}/index.html","sha256":binding["page_sha256"]}]})
            return _step("review_plan", {"plan_id":pid}, evidence={"plan_id":pid})
        approval_path=f"output/production/reviews/{pid}/approval.json"
        approval=storage.bounded(root,approval_path,4096)
        historical=storage.directory(root,"output/production/attempts")
        history_names=sorted(p.name for p in historical.iterdir()) if historical.exists() else []
        observed_receipts={}
        checked_artifacts=[]
        observed_layers={}
        from ai_studio.core.production.video_adoption import adopted_candidates
        adopted=adopted_candidates(root,project,plan)

        def read_receipts(plan_id,sid):
            attempts=pipeline._receipts(root,plan_id,sid)
            observed_receipts[plan_id,sid]=attempts
            return attempts

        # All cached inputs are scoped to this one read-only observation. The
        # final fresh plan and evidence check must succeed before exposing any
        # selection or next action, including early returns in the scan.
        try:
            return self._observe_approved_shots(root, spec, rows, choice, project, cfg,
                                                plan, contracts, read_receipts, history_names,
                                                checked_artifacts, destination, adopted, observed_layers)
        finally:
            current=pipeline.plan_project(root)
            if current!=plan or storage.bounded(root,approval_path,4096)!=approval:
                raise pipeline.Blocked("approved plan changed during observation")
            pipeline._review(root,current,"check")
            if adopted_candidates(root,project,current)!=adopted:
                raise pipeline.Blocked("candidate adoption evidence changed during observation")
            current_names=sorted(p.name for p in historical.iterdir()) if historical.exists() else []
            if current_names!=history_names or any(pipeline._receipts(root,p,s)!=r
                                                   for (p,s),r in observed_receipts.items()):
                raise pipeline.Blocked("shot receipts changed during observation")
            if observed_layers:
                from ai_studio.core.production.layer_candidates import for_shot
                for row in plan["shots"]:
                    sid = row["shot_id"]
                    if sid in observed_layers:
                        invalid = []
                        valid = for_shot(root, current, row, observed_receipts[pid, sid], invalid=invalid)
                        if (valid, invalid) != observed_layers[sid]:
                            raise pipeline.Blocked("layer candidates changed during observation")
            for artifact in checked_artifacts:
                pipeline._artifact(root,artifact)

    def _observe_approved_shots(self,root,spec,rows,choice,project,cfg,plan,contracts,
                                read_receipts,history_names,checked_artifacts,destination,adopted,observed_layers):
        from ai_studio.core.production import pipeline
        kind=spec["kind"]
        pid=plan["plan_id"]
        options={}
        visual_options={}
        visual_proofs={}
        missing=[]
        for shot in plan["shots"]:
            sid=shot["shot_id"]
            attempts=read_receipts(pid,sid)
            # Observation must block any unresolved historical effect (even on a
            # different route). Unlike dispatch, it never acknowledges an old job.
            # Read each plan's receipts once; the finally block re-reads them fresh.
            pending=[r for r in attempts if r["status"] in ("submitted","unconfirmed")]
            for prior in history_names:
                if prior==pid: continue
                for old in read_receipts(prior,sid):
                    if old["status"] in ("submitted","unconfirmed"):
                        return _block("historical shot job unresolved across plan/route",receipt=old)
            if pending:
                receipt=pending[0]
                if receipt["status"]=="submitted" and receipt["plan_id"]==pid:
                    return _step("recover_shot",{"shot_id":sid,"attempt_id":receipt["attempt_id"],"plan_id":pid})
                return _block("unresolved original shot job; use original inspect-job; no resubmission", receipt=receipt)
            eligible=[]
            imported=adopted.get(sid)
            if str(sid) in plan.get("video_carry_forward",{}) and (imported is None or attempts):
                return _block("explicit original video adoption required for approved carry-forward shot",shot_id=sid)
            native=([imported] if imported else [])+attempts
            candidates=native
            if kind == "comic" and cfg["phase"] == "video" and imported is None:
                from ai_studio.core.production.layer_candidates import for_shot
                invalid = []
                valid = for_shot(root, plan, shot, attempts, invalid=invalid)
                observed_layers[sid] = (valid, invalid)
                candidates = native + valid
            for attempt in candidates:
                if attempt["status"]!="rendered":
                    continue
                if attempt["route_id"]!=shot["route"]["route_id"]:
                    return _block("shot receipt route differs from current plan",receipt=attempt)
                qc=pipeline._inspect(root,project,shot,native,attempt,contracts.get(sid))
                if 'adoption' in attempt:
                    qc['adoption']=attempt['adoption']
                if qc["status"] in ("pass","needs_review") and qc["metrics"]["objective_status"]=="pass":
                    checked_artifacts.append(attempt["artifact"])
                    eligible.append({"attempt_id":attempt["attempt_id"],"artifact":attempt["artifact"],"qc":qc,
                                     **{k: attempt[k] for k in ("adoption", "layer") if k in attempt}})
            if eligible:
                options[str(sid)]=eligible
                if kind=="comic" and cfg["phase"]=="video":
                    from ai_studio.core.production.visual_review import visual_go_proof
                    eligible_ids = {x["attempt_id"] for x in eligible}
                    for a in candidates:
                        if a["attempt_id"] not in eligible_ids:
                            continue
                        proof = visual_go_proof(root,plan,shot,a,verified_adoption=(a is imported and imported is not None))
                        if proof is not None:
                            visual_proofs[str(sid),a["attempt_id"]] = proof
                    visual_options[str(sid)] = [x for x in eligible if (str(sid),x["attempt_id"]) in visual_proofs]
            else:
                missing.append(sid)
            if choice and choice.get("action")=="new_take" and choice.get("shot_id")==sid:
                _check_choice(choice,"new_take",{"shot_id"})
                if not attempts or attempts[-1]["status"] not in ("rendered","failed"):
                    return _block("new take requires a terminal known original attempt")
                return _step("new_take",{"shot_id":sid,"plan_id":pid,"previous_attempt_id":attempts[-1]["attempt_id"]},f"shot:{sid}",evidence=attempts[-1])
            if not attempts and not eligible:
                if imported:
                    return _block("adopted still failed current objective QC; choose a new approved plan")
                return _step("render_shot",{"shot_id":sid,"plan_id":pid},f"shot:{sid}")
            if not eligible:
                if attempts[-1]["status"]=="failed":
                    return _choice("new_take",shot_id=sid,reason="prior terminal attempt failed; Agent may choose an authorized retry")
                if attempts[-1]["status"]=="rendered":
                    return _choice("new_take",shot_id=sid,reason="objective QC failed; no selection permitted")
                last = attempts[-1]
                if (last["status"] == "blocked" and last.get("runtime_preflight") in
                        {"h3_sage_observed_failed", "h3_sage_unknown"}
                        and not last.get("job_id") and last.get("submission_protocol") == 1):
                    from ai_studio.core.production.durable import read_dispatch
                    prefix = (pipeline._attempt_dir(root, pid, sid) / last["attempt_id"]).relative_to(root).as_posix()
                    initial = storage.document(root, prefix + "/started.json")
                    if read_dispatch(root, prefix, initial) == (None, None):
                        return _block("SageAttention 预检拦截且未提交；确认实例并重新预检后，经明确授权可用 production render 对本镜/本计划显式验证，再恢复 Runner。",
                                      receipt=last)
                return _block("unverified shot attempt",receipt=last)
        if missing:
            return _block("missing objective-pass candidates",shot_ids=missing)
        phase=cfg["phase"]
        if phase=="video" and kind=="comic":
            pending_visual = [int(sid) for sid, candidates in visual_options.items() if not candidates]
            if pending_visual:
                return _block("actual visual GO is required before soundtrack and composition",
                              pending_visual_review=pending_visual, plan_id=pid, options=options)
            options=visual_options
            from ai_studio.core import soundtrack
            if project.get("music") and not soundtrack.enabled(project):
                part=self.music(root,spec,rows,choice,plan["project_sha256"],mode="instrumental")
                if part is not None:
                    return part
            sound=soundtrack.status(root)["timeline"]
            if sound["status"]=="blocked":
                return _block("soundtrack blocked",soundtrack=sound)
            if sound["status"]=="needs_approval":
                # Native binding exported by the decision implementation.
                return _step("approve_soundtrack",soundtrack.approval_binding(root,sound["plan_id"]),evidence=sound)
            if sound["status"]=="approved":
                return _step("mix_soundtrack",{"plan_id":sound["plan_id"]},evidence=sound)
        action="select_stills" if phase=="stills" else "select_final"
        if not _match(choice,action,{"selection"}):
            return _choice(action,plan_id=pid,options=options)
        selection=choice["selection"]
        if not isinstance(selection,dict) or set(selection)!=set(options) or any(
                value not in [x["attempt_id"] for x in options[sid]] for sid,value in selection.items()):
            return _block("selection must choose one objective-pass candidate for every current shot")
        if phase=="stills":
            from ai_studio.core.production.director_phase import selection_binding
            binding=selection_binding(root,pid,selection)
        else:
            from ai_studio.core.production.director_compose import compose_binding
            binding=compose_binding(root,pid,selection,destination)
        evidence = {"options": options}
        if phase == "video" and kind == "comic":
            evidence["visual_review_proofs"] = [visual_proofs[sid, aid] for sid, aid in selection.items()]
        return _step(action,binding,evidence=evidence)

    def music(self,root,spec,rows,choice,rev,*,mode="song"):
        from ai_studio.core import music, music_timeline, music_analysis
        status=music.status(root)
        candidates=status["candidates"]
        pending=[c for c in candidates if c["state"] in ("submitted","unconfirmed")]
        if pending:
            row=pending[0]
            if row["state"]=="unconfirmed":
                if _match(choice,"recover_music",{"candidate_id"}) and choice["candidate_id"]==row["candidate_id"]:
                    return _step("recover_music",{"candidate_id":row["candidate_id"]})
                return _block("unknown music submission; original candidate recovery is GET-only; do not create a new job",
                              candidate=row,choice_action="recover_music")
            return _step("recover_music",{"candidate_id":row["candidate_id"]})
        if status.get("selection_error"):
            return _block("music selection needs explicit repair",reason_detail=status["selection_error"])
        if not status["selected"]:
            ready=[c for c in candidates if c["state"]=="ready" and not c.get("stale") and c["mode"]==mode]
            if choice and choice.get("action")=="import_music":
                _check_choice(choice,"import_music",{"path","sha256"})
                return _step("import_music",{"path":storage.relative(choice["path"]),"sha256":_sha_choice(choice,"sha256"),"mode":mode})
            if choice and choice.get("action")=="render_music":
                _check_choice(choice,"render_music",{"route_id","seed"})
                if type(choice["seed"]) is not int or not 0<=choice["seed"]<2**53:
                    return _block("invalid explicit music seed")
                return _step("render_music",{"route_id":choice["route_id"],"seed":choice["seed"],"mode":mode},"music:main")
            if ready:
                if not _match(choice,"approve_music",{"candidate_id"}):
                    return _choice("approve_music",candidates=ready,other_allowed=["render_music","import_music"])
                selected=next((c for c in ready if c["candidate_id"]==choice["candidate_id"]),None)
                if selected is None:
                    return _block("selected song is stale or missing")
                from ai_studio.core.project.decision import music_approval_binding
                return _step("approve_music",music_approval_binding(root,selected["candidate_id"]),evidence=selected)
            routes=spec["rights"]["music_routes"]
            return _choice("render_music",routes=routes,other_allowed=["import_music"],reason="no usable approved song; specify route and seed")
        if spec["kind"]=="comic" and status["selected"]["mode"]!="instrumental":
            return _block("selected music mode does not match authorized project purpose")
        if spec["kind"]=="comic":
            return None
        timeline=music_timeline.timeline_status(root)
        if timeline["status"]=="approved":
            return None
        if timeline["status"]=="needs_approval":
            return _step("approve_timeline",{"timeline_id":timeline["timeline"]["timeline_id"]},evidence=timeline["timeline"])
        if choice and choice.get("action")=="apply_music_analysis":
            _check_choice(choice,"apply_music_analysis",{"analysis_id","fields"})
            draft=music_analysis.read_analysis(root,_sha_choice(choice,"analysis_id"))
            if not isinstance(choice["fields"],list) or not choice["fields"]:
                return _block("analysis application requires an explicit field list")
            return _step("apply_music_analysis",{"analysis_id":choice["analysis_id"],"fields":choice["fields"],"project_revision":rev},evidence=draft)
        analysis=music_analysis.analysis_status(root)
        if "analyze_music" in spec["actions"] and not analysis.get("analyses") and _safe_retry(rows,"analyze_music","project_revision",rev):
            return _step("analyze_music",{"project_revision":rev})
        return _block("music timeline requires authoring against actual approved audio",timeline=timeline,analysis=analysis,
                      choice_action="apply_music_analysis")

    def voice(self,root,spec,rows,choice,project,rev):
        from ai_studio.core.project import director_voice as voice, director_voice_jobs as jobs
        from ai_studio.core.director.dialogue import normalize_dialogue
        for shot in project.get("shots",[]):
            draft=shot.get("production",{}).get("dialogue",{})
            if draft.get("mode") not in ("dialogue","voiceover"):
                continue
            sid=shot["shot_id"]
            if draft.get("audio"):
                try:
                    normalized=normalize_dialogue(project,shot)
                    voice.require_voice_binding(root,project,shot,normalized)
                    continue
                except (OSError,ValueError,RuntimeError,KeyError,TypeError) as exc:
                    return _block("existing voice binding invalid; no automatic replacement",shot_id=sid,detail=str(exc))
            imported=[e["result"] for e in rows if e["kind"]=="result" and
                      rows[e["reservation"]]["action"]=="import_voice" and
                      e["result"].get("shot_id")==sid and e["result"].get("candidate_id")]
            if imported:
                candidate=voice._candidate(root,imported[-1]["candidate_id"])
                return self._voice_choice(sid,candidate,choice)
            prepares=[e for e in rows if e["kind"]=="reserve" and e["action"]=="prepare_voice" and e["binding"]["shot_id"]==sid]
            if prepares:
                last=prepares[-1]["binding"]
                pid=last["plan_id"]
                state=jobs.status(root,pid)
                status=state["status"]
                if status=="unconfirmed":
                    if _match(choice,"recover_voice",{"plan_id"}) and choice["plan_id"]==pid:
                        return _step("recover_voice",{"plan_id":pid})
                    return _block("voice original submission unconfirmed; GET-only exact graph recovery, no new nonce",
                                  voice=state,choice_action="recover_voice")
                if status=="submitted":
                    return _step("recover_voice",{"plan_id":pid})
                if status in ("prepared","ready"):
                    return _step("render_voice",{"plan_id":pid,"voice_route":last["voice_route"]},f"voice:{sid}")
                if status in ("imported","candidate","needs_review"):
                    candidate=voice._candidate(root,state["candidate_id"])
                    return self._voice_choice(sid,candidate,choice)
                if status!="failed":
                    return _block("unknown voice job status",voice=state)
            # Across all runs/intent versions, never start a new voice effect
            # over an unresolved dispatch for this shot.
            directory=storage.directory(root,f"output/tts/director/jobs/{sid}")
            if directory.exists():
                for prior in directory.iterdir():
                    old=storage.ident(prior.name,64,"old voice plan")
                    base=f"output/tts/director/jobs/{sid}/{old}"
                    if storage.checked(root,base+"/dispatch.json").exists() and not (
                        storage.checked(root,base+"/terminal.json").exists() or storage.checked(root,base+"/imported.json").exists()):
                        return _block("historical voice job unresolved across intent/run; no new nonce",plan_id=old)
            if _match(choice,"import_voice",{"shot_id","path","sha256"}):
                if choice["shot_id"]!=sid:
                    return _block("voice import not for current missing shot")
                return _step("import_voice",{"shot_id":sid,"path":storage.relative(choice["path"]),
                    "sha256":_sha_choice(choice,"sha256"),"project_revision":rev})
            if not _match(choice,"prepare_voice",{"shot_id","model_dir","voice_route","seed"}):
                return _choice("prepare_voice",shot_id=sid,voice_routes=spec["rights"]["voice_routes"],other_allowed=["import_voice"])
            if choice["shot_id"]!=sid:
                return _block("voice preparation is not for current missing shot")
            nonce=uuid.uuid4().hex
            info=voice.plan(root,sid,choice["model_dir"],choice["voice_route"],
                            seed=choice["seed"],attempt_nonce=nonce)
            return _step("prepare_voice",{"shot_id":sid,"model_dir":choice["model_dir"],"voice_route":choice["voice_route"],
                    "seed":choice["seed"],"attempt_nonce":nonce,"plan_id":info["plan_id"],"project_revision":rev},evidence=info)
        return None

    def _voice_choice(self,sid,candidate,choice):
        if not _match(choice,"approve_voice",{"candidate_id","offset_seconds","duration_seconds","windows"}):
            return _choice("approve_voice",candidate=candidate,shot_id=sid)
        if choice["candidate_id"]!=candidate["candidate_id"]:
            return _block("voice selection differs from original job")
        binding={"shot_id":sid,"candidate_id":choice["candidate_id"],"sha256":candidate["audio"]["sha256"],
                 "offset_seconds":choice["offset_seconds"],"duration_seconds":choice["duration_seconds"],
                 "windows":choice["windows"]}
        return _step("approve_voice",binding,evidence=candidate)

    def assets(self,root,project,rows,choice,rev):
        from ai_studio.core.asset_tasks.gate import asset_status
        from ai_studio.core.asset_tasks.render import plan_asset_render
        from ai_studio.core.asset_tasks.flows.status import _frozen_review, _registration_conflict
        report=asset_status(project,root,include_ledger=True)
        if report["status"]!="ready":
            return _block("asset graph not ready",assets=report)
        for task in report["tasks"]:
            if task["status"]=="approved":
                continue
            if task["status"]=="blocked":
                continue
            if task.get("history_error"):
                return _block(task["history_error"],task_id=task["task_id"])
            tid=task["task_id"]
            scope=storage.directory(root,f"output/asset_tasks/{tid}")
            if scope.exists():
                for fingerprint in scope.iterdir():
                    if fingerprint.name==task["fingerprint"]: continue
                    storage.ident(fingerprint.name,64,"asset fingerprint")
                    attempt_dir=storage.directory(root,f"output/asset_tasks/{tid}/{fingerprint.name}/attempts")
                    if not attempt_dir.exists(): continue
                    for old in attempt_dir.iterdir():
                        aid=storage.ident(old.name,32,"historical asset attempt")
                        base=f"output/asset_tasks/{tid}/{fingerprint.name}/attempts/{aid}"
                        if not storage.checked(root,base+"/result.json").exists():
                            return _block("historical asset job unresolved across recipe fingerprint",task_id=tid,attempt_id=aid)
            history=task.get("history",{})
            attempts=history.get("attempts",[])
            current=[a for a in attempts if a.get("dependency_pins")==task["dependency_pins"]]
            for a in attempts:
                if a["status"] in ("submitted","unconfirmed","pending"):
                    if a["status"]=="submitted" and a in current and a.get("render_plan_id"):
                        return _step("recover_asset",{"task_id":tid,"attempt_id":a["attempt_id"],"render_plan_id":a["render_plan_id"]})
                    return _block("asset original job unresolved; no resubmission",receipt=a)
            approvals=history.get("approvals",[])
            if approvals:
                a=approvals[-1]
                if _registration_conflict(project,task):
                    return _block("registration conflict; no automatic overwrite",task_id=tid)
                return _step("promote_asset",{"task_id":tid,"attempt_id":a["attempt_id"],"approval_id":a["approval_id"],
                       "project_revision":rev,"fingerprint":task["fingerprint"],"candidate":a["candidate"],"sha256":a["candidate"]["sha256"],"path":a["candidate"]["path"]},evidence=a)
            candidates=[a for a in current if a["status"]=="candidate"]
            if candidates:
                chosen=candidates[-1]
                if choice and choice.get("action")=="approve_asset":
                    _check_choice(choice,"approve_asset",{"attempt_id"})
                    chosen=next((a for a in candidates if a["attempt_id"]==choice["attempt_id"]),None)
                    if chosen is None:
                        return _block("asset candidate not current")
                evidence=_frozen_review(root,task,chosen)
                binding={"task_id":tid,"attempt_id":chosen["attempt_id"]}
                if not evidence:
                    return _step("review_asset",binding)
                binding|={"approval_id":evidence["approval_id"],"fingerprint":task["fingerprint"],
                         "project_revision":rev,"candidate":chosen["candidate"],"sha256":chosen["candidate"]["sha256"],"path":chosen["candidate"]["path"],"dependency_pins":task["dependency_pins"]}
                return _step("approve_asset",binding,evidence=evidence)
            plan=plan_asset_render(root,tid)
            if plan["status"]!="ready":
                return _block("asset render plan blocked",plan=plan)
            if current and current[-1]["status"]=="failed":
                return _block("failed asset effect requires new authored seed/recipe; cumulative budget retained",task_id=tid)
            return _step("render_asset",{"task_id":tid,"render_plan_id":plan["render_plan_id"],
                         "fingerprint":task["fingerprint"]},f"asset:{tid}",evidence=plan)
        if not report["all_approved"]:
            return _block("asset dependencies incomplete",assets=report)
        return None

    def execute(self,root,step,ref,deadline,guard=None):
        from ai_studio.core.production import pipeline
        from ai_studio.core.production import director_job
        from ai_studio.core.asset_tasks import commands
        from ai_studio.core.asset_tasks.render import render_asset
        from ai_studio.core.asset_tasks.recovery import recover_asset
        from ai_studio.core.project import director_voice as voice, director_voice_jobs as voice_jobs
        from ai_studio.core import music, music_timeline, music_analysis, soundtrack, postprocess
        from ai_studio.core.music.comfy_api import LocalMusicClient
        a,b=step.action,step.binding
        if guard: guard()
        class DispatchGuard:
            def __init__(self,client): self.client=client
            def __getattr__(self,name): return getattr(self.client,name)
            def submit(self,graph):
                if guard: guard()
                return self.client.submit(graph)
            def upload_image(self,path):
                if guard: guard()
                return self.client.upload_image(path)
        if a=="initialize":
            from ai_studio.core.project.director_init import initialize
            return initialize(root,b["kind"],project_revision=b["project_revision"])
        if a=="render_asset":
            return render_asset(root,b["task_id"],b["render_plan_id"],client=DispatchGuard(self.visual_client or _submitted_visual_client()))
        if a=="recover_asset":
            return recover_asset(root,b["task_id"],b["attempt_id"],b["render_plan_id"],client=self.history_client)
        if a=="review_asset":
            return commands.candidate_action(root,b["task_id"],b["attempt_id"],"review")
        if a=="approve_asset":
            return commands.candidate_action(root,b["task_id"],b["attempt_id"],"approve",b["approval_id"],expected_project_sha256=b["project_revision"])
        if a=="promote_asset":
            return commands.candidate_action(root,b["task_id"],b["attempt_id"],"promote",b["approval_id"],
                                             apply=True,expected_project_sha256=b["project_revision"])
        if a=="render_music":
            # require_action already verified explicit original rights and exact
            # licensed route from the project-level authorization.
            return music.render(root,b["route_id"],mode=b["mode"],seed=b["seed"],confirm_original=True,
                                accept_license=True,guard=guard,api=DispatchGuard(self.music_client or _submitted_music_client()))
        if a=="recover_music":
            return music.recover(root,b["candidate_id"],guard=guard,api=self.music_client)
        if a=="import_music":
            return music.import_audio(root,b["path"],b["sha256"],authorized=True,mode=b["mode"],guard=guard)
        if a=="approve_music":
            return music.approve(root,b["candidate_id"],b["sha256"],guard=guard)
        if a=="analyze_music":
            return music_analysis.analyze(root,expected_revision=b["project_revision"],guard=guard)
        if a=="apply_music_analysis":
            return music_analysis.apply_analysis(root,b["analysis_id"],b["project_revision"],fields=b["fields"])
        if a=="approve_timeline":
            return music_timeline.approve_timeline(root,b["timeline_id"])
        if a=="import_voice":
            return voice.import_audio(root,b["shot_id"],b["path"],b["sha256"],project_revision=b["project_revision"],authorized=True)
        if a=="prepare_voice":
            return voice.prepare(root,b["shot_id"],b["model_dir"],b["voice_route"],project_revision=b["project_revision"],
                                 plan_id=b["plan_id"],confirm_authorized=True,seed=b["seed"],
                                 attempt_nonce=b["attempt_nonce"],api=self.voice_client)
        if a=="render_voice":
            return voice_jobs.submit(root,b["plan_id"],api=DispatchGuard(self.voice_client or LocalMusicClient()))
        if a=="recover_voice":
            return voice_jobs.recover(root,b["plan_id"],api=self.voice_client)
        if a=="approve_voice":
            _,_,raw=load_project(root)
            return voice.approve(root,b["candidate_id"],b["sha256"],project_revision=storage.sha(raw),
                                 offset_seconds=b["offset_seconds"],duration_seconds=b["duration_seconds"],
                                 windows=b["windows"],decision_ref=ref)
        if a=="review_plan":
            return pipeline.review_project(root,b["plan_id"])
        if a=="approve_plan":
            return pipeline.review_project(root,b["plan_id"],approve=True,decision_ref=ref)
        if a in ("render_shot","new_take"):
            return pipeline.render_shot(root,b["shot_id"],b["plan_id"],new_take=a=="new_take",
                                        client=DispatchGuard(self.visual_client or _submitted_visual_client()))
        if a=="recover_shot":
            from ai_studio.core.production.shot_recovery import recover_shot
            return recover_shot(root,b["shot_id"],b["attempt_id"],b["plan_id"],client=self.history_client)
        if a in ("select_stills","select_final"):
            selection={str(row["shot_id"]):row["attempt_id"] for row in b["selection"]}
            if a=="select_stills":
                return director_job.advance(root,b["plan_id"],selection,decision_ref=ref)
            proofs = (step.evidence or {}).get("visual_review_proofs")
            def final_guard():
                if guard: guard()
                if proofs is not None:
                    from ai_studio.core.production.visual_review import check_proofs
                    check_proofs(root, proofs)
            return director_job.compose(root,b["production_plan_id"],selection,b["destination"],decision_ref=ref,guard_external=final_guard)
        if a=="approve_soundtrack":
            return soundtrack.approve(root,b["plan_id"],decision_ref=ref)
        if a=="mix_soundtrack":
            return soundtrack.mix(root,b["plan_id"],guard=guard)
        if a=="postprocess":
            return postprocess.render(root,b["export_id"],profile=b["profile"],fps=b["fps"],method=b["method"],
                                      destination=b["destination"],plan_id=b["plan_id"],guard_external=guard)
        raise ValueError("unsupported native runner action")

    def audit_links(self,root,step,result):
        a,b=step.action,step.binding
        if a in ("approve_asset","promote_asset"):
            prefix=f"output/asset_tasks/{b['task_id']}/{b['fingerprint']}/reviews/{b['approval_id']}"
            paths=[prefix+"/review.json",prefix+"/approved.json"]
            if result.get("approval_id")!=b["approval_id"]:
                raise ValueError("native asset approval ID differs from Agent binding")
            if a=="promote_asset":
                if result.get("registered") is not True:
                    raise ValueError("native registry promotion not confirmed")
                paths.append(prefix+"/promoted.json")
                if result.get("project_backup"):
                    paths.append(result["project_backup"])
        elif a=="approve_music":
            if result.get("candidate_id")!=b["candidate_id"] or result.get("sha256")!=b["sha256"]:
                raise ValueError("native music approval differs from Agent binding")
            paths=[f"output/music/approvals/{storage.ident(result['approval_id'],32,'music approval ID')}.json"]
        elif a=="approve_timeline":
            from ai_studio.core.music_timeline.evidence import _receipt_path
            if result.get("timeline",{}).get("timeline_id")!=b["timeline_id"]:
                raise ValueError("native timeline approval differs from Agent binding")
            paths=[_receipt_path(b["timeline_id"])]
        elif a=="apply_music_analysis":
            from ai_studio.core.music_analysis import _path
            if result.get("applied_fields")!=b["fields"] or not result.get("project_backup"):
                raise ValueError("analysis application differs from reviewed fields")
            paths=[_path(b["analysis_id"]),result["project_backup"]]
        else:
            return []
        return [{"path":p,"sha256":storage.sha(storage.bounded(root,p,64<<20))} for p in paths]

    def reconcile(self,root,reservation):
        """Only recognize existing native receipts, never repeat the interrupted POST."""
        a,b=reservation["action"],reservation["binding"]
        try:
            if a=="select_final":
                from ai_studio.core.project import decision
                from ai_studio.core.postprocess.evidence import EXPORTS, export_record
                from ai_studio.core.production import pipeline
                ref=reservation.get("decision_ref")
                if ("sidecar_sha256" not in b or not isinstance(ref,dict)
                        or storage.sha(load_project(root)[2])!=reservation["project_revision"]):
                    return None
                decision.require_action(root,ref["run_id"],a,b)
                record=decision.verify_decision(root,ref,action=a,binding=b,for_apply=True)
                if (record["project_revision"]!=reservation["project_revision"] or
                        record["state_revision"]!=reservation["state_revision"]):
                    return None
                fields=decision.approval_fields(root,b,a,"explicit-human-video-selection",ref,for_apply=False)
                export_id=pipeline._sha(pipeline._bytes(b|fields))
                rel=f"{EXPORTS}/{export_id}/export.json"
                raw=storage.bounded(root,rel,16<<20)
                import json
                manifest=json.loads(raw)
                if (storage.checked(root,rel).stat().st_nlink!=1 or pipeline._bytes(manifest)!=raw
                        or {k:v for k,v in manifest.items() if k not in ("sha256","sidecars")}!=b|fields):
                    return None
                if "visual_review_proofs" in b:
                    from ai_studio.core.production.visual_review import check_proofs
                    check_proofs(root,b["visual_review_proofs"])
                    if any("adoption" in proof for proof in b["visual_review_proofs"]):
                        from ai_studio.core.production.video_adoption import adopted_videos
                        plan=pipeline.plan_project(root)
                        originals=adopted_videos(root,load_project(root)[1],plan)
                        for choice in b["selection"]:
                            if "adoption" in choice and any(originals[choice["shot_id"]][key]!=choice[key]
                                    for key in ("attempt_id","artifact","adoption")):
                                return None
                if any("layer" in item for item in b["selection"]):
                    from ai_studio.core.production.layer_candidates import check_selected
                    check_selected(root, pipeline.plan_project(root), b["selection"])
                verified=export_record(root,export_id)
                if (verified["relpath"]!=b["destination"] or verified["sha256"]!=manifest["sha256"]
                        or verified["production_plan_id"]!=b["production_plan_id"]):
                    return None
                return {**manifest,"status":"composed","export_id":export_id}
            if a=="approve_music":
                from ai_studio.core import music
                track=music.selected_track(root,required=False)
                if track and track["candidate_id"]==b["candidate_id"] and track["sha256"]==b["sha256"]:
                    return track
            if a=="approve_timeline":
                from ai_studio.core.music_timeline import require_approved_timeline
                timeline=require_approved_timeline(root,expected_timeline_id=b["timeline_id"])
                return {"status":"approved","timeline":timeline}
            if a in ("approve_asset","promote_asset"):
                from ai_studio.core.asset_tasks.gate import asset_status
                from ai_studio.core.asset_tasks.flows.status import _frozen_review
                project=load_project(root)[1]
                task=next(t for t in asset_status(project,root,include_ledger=True)["tasks"] if t["task_id"]==b["task_id"])
                history=task.get("history",{})
                approval=next(x for x in history["approvals"] if x["approval_id"]==b["approval_id"] and x["attempt_id"]==b["attempt_id"])
                receipt=next(x for x in history["attempts"] if x["attempt_id"]==b["attempt_id"])
                evidence=_frozen_review(root,task,receipt,decision="promoted" if a=="promote_asset" else "approved")
                if evidence["approval_id"]!=b["approval_id"] or approval["candidate"]["sha256"]!=b["sha256"]:
                    return None
                if a=="approve_asset":
                    return {"status":"approved","approval_id":b["approval_id"],"candidate":approval["candidate"]}
                promoted=storage.document(root,f"output/asset_tasks/{b['task_id']}/{b['fingerprint']}/reviews/{b['approval_id']}/promoted.json")
                if task["status"]=="approved" and task["reference"]["sha256"]==b["sha256"] and task["reference"]["path"]==b["path"]:
                    return {"status":"promoted","registered":True,"approval_id":b["approval_id"],
                           "registry_entry":promoted["registry_entry"],
                           "project_backup":f"output/asset_tasks/registry/backups/{reservation['project_revision']}.project.json"}
            if a in ("prepare_voice","render_voice","recover_voice"):
                from ai_studio.core.project import director_voice_jobs as jobs
                row=jobs.status(root,b["plan_id"])
                if a=="prepare_voice" or row["status"]!="prepared":
                    return row
            if a in ("render_shot","new_take","recover_shot"):
                from ai_studio.core.production import pipeline
                rows=pipeline._receipts(root,b["plan_id"],b["shot_id"])
                matching=[r for r in rows if r.get("started_ns",0)>=reservation.get("reserved_ns",2**63)]
                if a=="recover_shot":
                    matching=[r for r in rows if r["attempt_id"]==b["attempt_id"]]
                if len(matching)==1:
                    return matching[0]
            if a in ("render_music","recover_music"):
                from ai_studio.core import music
                rows=music.status(root)["candidates"]
                # An interrupted render has no known candidate ID; do not
                # guess by route/seed. The original native ledger can be read
                # by the operator; an existing recover command has an exact ID.
                if a=="recover_music":
                    return next((r for r in rows if r["candidate_id"]==b["candidate_id"]),None)
            if a in ("render_asset","recover_asset"):
                from ai_studio.core.asset_tasks.commands import plan
                task=next(t for t in plan(root,history=True)["tasks"] if t["task_id"]==b["task_id"])
                matching=[r for r in task.get("history",{}).get("attempts",[]) if
                          r.get("render_plan_id")==b["render_plan_id"] and
                          (r.get("attempt_id")==b.get("attempt_id") if a=="recover_asset" else
                           r.get("started_ns",0)>=reservation.get("reserved_ns",2**63))]
                if len(matching)==1:
                    return matching[0]
        except (OSError,ValueError,RuntimeError,KeyError,StopIteration,TypeError):
            return None
        return None
