import assert from "node:assert/strict";
import {cp,mkdtemp,rm,writeFile} from "node:fs/promises";
import {tmpdir} from "node:os";
import {join} from "node:path";
import {pathToFileURL,fileURLToPath} from "node:url";
import {spawnSync} from "node:child_process";

const temp=await mkdtemp(join(tmpdir(),"studio-timeline-"));
try {
  await cp(new URL("../../src/ai_studio/web/static", import.meta.url),temp,{recursive:true});
  await writeFile(join(temp,"package.json"),'{"type":"module"}');
  const ui=await import(pathToFileURL(join(temp,"studio-timeline.js")));
  assert.equal(ui.shotProgress({}),null,"missing phase and backend projection must not crash");
  // Exercise every existing stale/invalid evidence case through the real Python
  // projection, then the JS display. Cache identical observations to avoid
  // repeatedly launching Python for the same immutable test input.
  const cache=new Map();
  const projected=s=>{
    const body=JSON.stringify(s);
    if(!cache.has(body)){
      const code="import json,sys; from ai_studio.web.reads.timeline import timeline_evidence; sys.stdout.write(json.dumps(timeline_evidence(json.load(sys.stdin))))";
      const python=spawnSync(process.env.AI_STUDIO_TEST_PYTHON??"python",["-c",code],{
        input:body,encoding:"utf-8",env:{...process.env,PYTHONPATH:fileURLToPath(new URL("../../src",import.meta.url)),PYTHONUTF8:"1"}
      });
      assert.equal(python.status,0,python.stderr);
      cache.set(body,JSON.parse(python.stdout));
    }
    return {...s,timeline_evidence:cache.get(body)};
  };
  const deriveTimeline=(s,jobs,kind)=>ui.deriveTimeline(projected(s),jobs,kind);
  const deliveryProof=s=>ui.deliveryProof(projected(s));
  const shotProgress=(s,stage)=>ui.shotProgress(projected(s),stage);
  const hash="a".repeat(64);
  const comic={kind:"comic",project:{screenplay:{status:"review_required",duration_seconds:150,shots:[{number:1}]},
    production:{director:{phase:"stills"}}},shots:[{shot_id:1,narration:"Hello"}],
    asset_tasks:{enabled:true,status:"ready",all_approved:false,tasks:[{task_id:"a",status:"pending"}]},
    candidates:[{type:"asset",task_id:"a",status:"needs_review"}],flow:{intent:{status:"blocked",formal_ready:false,
      blocked_reasons:["dialogue.audio must have approved and windows"],timeline:{shots:[{shot_id:1}]}}},
    production:{status:"blocked"},postprocess:{exports:[],derivatives:[]}};
  const candidate=comic.candidates[0],task=comic.asset_tasks.tasks[0];
  const attemptId="b".repeat(32), approval="c".repeat(64), path="output/assets/candidate.png";
  Object.assign(task,{fingerprint:hash,dependency_pins:{},history:{attempts:[],approvals:[]}});
  const facts={task:{task_id:"a",fingerprint:hash},attempt_id:attemptId,dependency_pins:{},candidate:{path,sha256:hash}};
  task.history.attempts.push({...facts,status:"candidate"});
  Object.assign(candidate,{attempt_id:attemptId,approval_id:approval,fingerprint:hash,path,sha256:hash,evidence:{complete:true,facts}});
  const status=(s,id,jobs)=>deriveTimeline(s,jobs).stages.find(row=>row.id===id);
  assert.equal(deriveTimeline(comic).next.id,"script");
  const prose = structuredClone(comic);
  prose.project.screenplay = {status:"confirmed",text:"第一场  雨夜"};
  prose.shots = [];
  assert.equal(status(prose,"script").state,"complete");
  assert.equal(deriveTimeline(prose).next.id,"media");
  prose.project.screenplay.status="review_required";
  assert.equal(status(prose,"script").state,"needs_review");
  prose.project.screenplay.text="  ";
  assert.equal(status(prose,"script").state,"pending");
  assert.equal(deriveTimeline(comic,[{type:"asset_render",state:"running"}]).next.id,"media");
  assert.equal(status(comic,"script").state,"needs_review");
  assert.equal(status(comic,"media").state,"needs_review");
  assert.equal(status(comic,"media",[{type:"asset_render",state:"running"}]).state,"running");
  assert.equal(status(comic,"script").statusText,"待确认");
  assert.equal(status(comic,"dialogue").statusText,"待配音 0/1");
  const prompts={keyframe_t2i_prompt:"Still",h3_motion_prompt:"Motion"};
  const draftComic=structuredClone(comic);
  draftComic.candidates=[];
  Object.assign(draftComic.shots[0],prompts);
  assert.equal(status(draftComic,"media").statusText,"待生成 0/1");
  assert.equal(status(draftComic,"shots").statusText,"草案已完成");
  assert.notEqual(status(draftComic,"shots").state,"complete");
  draftComic.shots.push({shot_id:2,narration:"Line",production:{dialogue:{audio:{path:"line.wav"}}}});
  assert.equal(status(draftComic,"dialogue").statusText,"待配音 1/2");
  assert.equal(status(draftComic,"shots").statusText,"草案 1/2");
  assert.match(status(comic,"dialogue").note,/发声时间窗/);
  assert.equal(status(comic,"stills").state,"blocked");
  assert.equal(status(comic,"video").state,"pending");
  assert.notEqual(status({...comic,postprocess:{exports:[{verification:"recorded_manifest_only"}]}},"delivery").state,"complete");
  const unfrozen=structuredClone(comic);
  delete unfrozen.candidates[0].approval_id; delete unfrozen.candidates[0].evidence;
  assert.match(status(unfrozen,"media").note,/1 张候选图，尚未正式登记素材/);
  assert.equal(status(unfrozen,"media").statusText,"1 张候选");
  const current=structuredClone(comic);
  current.candidates[0].status="approved";
  current.asset_tasks.tasks[0].history.approvals=[{attempt_id:attemptId,approval_id:approval,candidate:{path,sha256:hash},promoted:false}];
  assert.match(status(current,"media").note,/1 个待登记/);
  for(const corrupt of [
    s=>s.asset_tasks.tasks[0].status="stale",
    s=>s.candidates[0].evidence.facts.dependency_pins={old:{path,sha256:hash}},
    s=>s.candidates[0].evidence.facts.task.fingerprint="d".repeat(64),
    s=>s.candidates[0].path="different.png",
    s=>s.candidates[0].sha256="d".repeat(64),
    s=>s.candidates[0].evidence.complete=false,
    s=>s.asset_tasks.tasks[0].history.approvals=[]
  ]) {
    const stale=structuredClone(current); corrupt(stale);
    assert.doesNotMatch(status(stale,"media").note,/1 个待登记/);
    assert.notEqual(status(stale,"media").state,"complete");
  }
  const approved=structuredClone(comic);
  approved.project.screenplay.status="confirmed";
  approved.asset_tasks.all_approved=true;
  approved.asset_tasks.tasks[0].status="approved";
  approved.candidates=[];
  approved.flow.intent={formal_ready:true,status:"ready",timeline:{shots:[{shot_id:1,dialogue:{audio:{approved:true,sha256:hash},windows:[{}]}}]}};
  assert.equal(status(approved,"script").state,"complete");
  assert.equal(status(approved,"media").state,"complete");
  assert.equal(status(approved,"dialogue").state,"complete");
  approved.project.production.director={phase:"video",frames_id:hash};
  approved.production={status:"blocked"};
  assert.equal(status(approved,"stills").state,"unknown");
  approved.production={status:"ready",approval_status:"approved",plan_id:hash,shots:[{director_source_bound:true}]};
  assert.notEqual(status(approved,"stills").state,"complete","a raw frames ID and route flag are not a verified selection");
  approved.flow.visual={director_stills:{verified:true,frames_id:hash,still_plan_id:hash,shot_ids:[1],selected_count:1}};
  const scoring=structuredClone(approved);
  scoring.project.music={duration:4};
  assert.equal(status(scoring,"delivery").statusText,"未开始");
  scoring.shot_progress={stage:"video",plan_id:hash,total:1,candidate_shots:1,selected_shots:0,go_shots:1,
    needs_repair_shots:0,failed_shots:0,inflight_shots:0,review_required_shots:0,pending_shots:0,proof_status:"verified"};
  assert.equal(status(scoring,"video").statusText,"质检通过");
  assert.equal(deriveTimeline(scoring).next.id,"delivery");
  assert.equal(status(scoring,"delivery").statusText,"待配乐");
  scoring.music={status:"approved",selected:{mode:"instrumental"}};
  assert.equal(status(scoring,"delivery").statusText,"待合成");
  scoring.soundtrack={timeline:{status:"approved"}};
  assert.equal(status(scoring,"delivery").statusText,"待混音");
  scoring.shot_progress.go_shots=0;
  assert.equal(status(scoring,"delivery").statusText,"未开始");
  assert.equal(status(approved,"stills").state,"complete");
  assert.equal(status(approved,"video",[{type:"production_render",state:"running",target:{plan_id:"b".repeat(64)}}]).state,"pending");
  assert.equal(status(approved,"video",[{type:"production_render",state:"running",target:{plan_id:hash}}]).state,"running");
  const mv={kind:"mv",project:{music:{lyrics:"[Instrumental]"}},music:{status:"ready",candidates:[]},
    music_timeline:{status:"disabled"},shots:[{shot_id:1}],asset_tasks:{enabled:false,all_approved:true,tasks:[]}};
  assert.equal(deriveTimeline(mv).next.id,"concept");
  assert.equal(status(mv,"media").state,"unknown");
  assert.equal(status(mv,"shots").state,"blocked");
  assert.equal(status(mv,"concept").statusText,"待确认");
  assert.equal(status(mv,"music").statusText,"待生成");
  const draftMV={...mv,shots:[{shot_id:1,...prompts}],asset_tasks:draftComic.asset_tasks};
  assert.equal(status(draftMV,"shots").statusText,"草案已完成");
  assert.equal(status(draftMV,"media").statusText,"待生成 0/1");
  assert.notEqual(status(draftMV,"shots").state,"complete");
  mv.music.candidates=[{state:"ready",sha256:hash,relpath:"output/music/track.wav",stale:true}];
  assert.equal(status(mv,"music").state,"pending");
  mv.music.candidates[0].stale=false;
  assert.equal(status(mv,"music").statusText,"待选曲 · 1 版");
  assert.equal(status(mv,"music").state,"needs_review");
  mv.music={status:"approved",selected:{sha256:hash}};
  assert.equal(status(mv,"music").statusText,"待定时间轴");
  assert.equal(status(mv,"music").state,"needs_review");
  mv.music_timeline={status:"approved",timeline:{}};
  assert.equal(status(mv,"music").state,"complete");
  assert.equal(status(mv,"shots").state,"needs_review");
  // A formal landscape MV may explicitly have no separate asset tasks.
  const emptyAssets=structuredClone(mv);
  emptyAssets.project.production={enabled:true,asset_tasks:{enabled:true,requirements:[]}};
  emptyAssets.asset_tasks={enabled:true,status:"ready",all_approved:true,tasks:[]};
  assert.equal(status(emptyAssets,"media").state,"complete");
  assert.equal(status(emptyAssets,"media").statusText,"无需独立素材");
  assert.equal(deriveTimeline(emptyAssets).next.id,"shots");
  for (const invalidate of [
    s=>s.kind="comic",
    s=>delete s.project.production.asset_tasks,
    s=>s.project.production.asset_tasks.enabled=false,
    s=>s.asset_tasks.enabled=false,
    s=>s.asset_tasks.status="blocked",
    s=>s.asset_tasks.all_approved=false,
    s=>delete s.asset_tasks.tasks,
    s=>s.asset_tasks.tasks=null,
    s=>s.asset_tasks.tasks=[{task_id:"needs-ref",status:"pending"}]
  ]) {
    const invalid=structuredClone(emptyAssets); invalidate(invalid);
    assert.notEqual(status(invalid,"media").state,"complete");
  }
  assert.equal(status(emptyAssets,"media",[{type:"asset_render",state:"running"}]).state,"running");
  // A complete 36-shot selection is independent of the new video's approval.
  const shotIds=Array.from({length:36},(_,index)=>index+1), frozen=structuredClone(mv);
  frozen.shots=shotIds.map(shot_id=>({shot_id}));
  frozen.project.production={director:{phase:"video",frames_id:hash}};
  frozen.flow={intent:{formal_ready:true,timeline:{shots:frozen.shots}},visual:{director_stills:{verified:true,frames_id:hash,still_plan_id:hash,shot_ids:shotIds,selected_count:36}}};
  frozen.production={status:"needs_review",approval_status:"review_required",plan_id:hash,shots:shotIds.map(shot_id=>({shot_id,director_source_bound:false}))};
  assert.equal(status(frozen,"shots").state,"complete");assert.equal(status(frozen,"stills").state,"complete");
  assert.equal(status(frozen,"video").state,"needs_review");assert.match(status(frozen,"video").note,/0\/36/);
  assert.equal(status(frozen,"delivery").state,"pending");assert.equal(status(frozen,"post").state,"pending");
  for (const change of [p=>p.verified=false,p=>p.frames_id="b".repeat(64),p=>p.selected_count=35,p=>p.shot_ids[35]=1]) {
    const stale=structuredClone(frozen);change(stale.flow.visual.director_stills);
    assert.notEqual(status(stale,"stills").state,"complete");assert.notEqual(status(stale,"shots").state,"complete");
  }
  frozen.production.shots.forEach(row=>row.director_source_bound=true);
  assert.equal(status(frozen,"video").state,"needs_review");
  frozen.production.approval_status="approved";frozen.production.status="ready";
  assert.equal(status(frozen,"video").state,"pending");
  assert.equal(status(frozen,"video",[{type:"production_render",state:"running",target:{plan_id:hash}}]).state,"running");
  // Explicit current evidence, not filenames/counts or stale/historical GO, completes delivery.
  const finished=structuredClone(frozen);
  finished.delivery={status:"verified",formal_exports:[{export_id:hash,path:"output/base.mp4",sha256:hash,verified:true,current_plan:true,current_soundtrack:true,plan_id:hash}],
    independent:[{export_id:hash,path:"output/final.mp4",sha256:hash,verified:true,visual_qc_go:true,current_plan:true,current_soundtrack:true,plan_id:hash,sidecars:[{path:"output/subtitles.srt",sha256:hash}]}]};
  finished.shot_progress={stage:"video",plan_id:hash,total:36,candidate_shots:36,selected_shots:36,go_shots:36,needs_repair_shots:0,failed_shots:0,inflight_shots:0,review_required_shots:0,pending_shots:0,proof_status:"verified"};
  assert.equal(status(finished,"video").state,"complete");
  assert.equal(status(finished,"delivery").state,"complete");
  assert.equal(status(finished,"post").state,"complete");
  assert.equal(shotProgress(finished).go,36);
  assert.notEqual(ui.deriveTimeline(finished).stages.find(row=>row.id==="video").state,"complete","missing backend projection must not manufacture a GO");
  const rescored=structuredClone(finished);
  rescored.kind="comic";
  rescored.delivery.formal_exports[0].current_soundtrack=true;
  rescored.delivery.independent[0].current_soundtrack=true;
  assert.equal(status(rescored,"delivery").state,"complete");
  rescored.delivery.formal_exports[0].current_soundtrack=false;
  rescored.delivery.independent[0].current_soundtrack=false;
  assert.equal(deliveryProof(rescored).formal.length,1);
  assert.equal(deliveryProof(rescored).independent.length,1);
  assert.equal(deliveryProof(rescored).currentFormal,null);
  assert.equal(deliveryProof(rescored).currentFinal,null);
  assert.equal(status(rescored,"video").state,"complete");
  assert.equal(status(rescored,"delivery").statusText,"待重新合成");
  assert.notEqual(status(rescored,"post").state,"complete");
  // No audio-current proof is not equivalent to an approved absence of audio.
  delete rescored.delivery.formal_exports[0].current_soundtrack;
  delete rescored.delivery.independent[0].current_soundtrack;
  assert.notEqual(status(rescored,"delivery").state,"complete");
  // A finished MV can have required post-processing on the original takes.
  // Backend independently verifies the exact same current formal export and final GO.
  const postReviewed=structuredClone(finished);
  postReviewed.shot_progress.selection_status="verified";
  Object.assign(postReviewed.shot_progress,{go_shots:19,postproduction_required_shots:16,review_required_shots:1});
  postReviewed.shot_progress.shots=shotIds.map((shot_id,i)=>({shot_id,selected:true,current:true,
    qc_status:i===0?"needs_review":i<20?"pass":"postproduction_required"}));
  assert.equal(status(postReviewed,"video").state,"complete");
  assert.match(status(postReviewed,"video").note,/独立.*GO/);
  assert.match(status(postReviewed,"video").note,/19\/36.*待后期 16.*待审 1/);
  assert.equal(shotProgress(postReviewed).go,19,"keep the original candidate review counts");
  for (const adjust of [
    s=>{s.kind="comic";},
    s=>{s.kind="unknown";},
    s=>{s.delivery.independent[0].verified=false;},
    s=>{s.delivery.independent[0].visual_qc_go=false;},
    s=>{s.delivery.independent[0].export_id="b".repeat(64);},
    s=>{s.delivery.independent[0].current_plan=false;},
    s=>{s.delivery.independent[0].plan_id="b".repeat(64);},
    s=>{s.delivery.formal_exports[0].verified=false;},
    s=>{s.delivery.formal_exports[0].current_plan=false;},
    s=>{s.delivery.formal_exports[0].plan_id="b".repeat(64);},
    s=>{s.shot_progress.selection_status="multiple_exports";},
    s=>{s.shot_progress.selected_shots=35;},
    s=>{s.shot_progress.shots[0].selected=false;},
    s=>{s.shot_progress.shots[0].qc_status="mismatch";},
    s=>{s.shot_progress.inflight_shots=1;},
    s=>{s.shot_progress.failed_shots=1;},
    s=>{s.shot_progress.pending_shots=1;},
    s=>{s.shot_progress.needs_repair_shots=1;},
  ]) {
    const invalid=structuredClone(postReviewed);adjust(invalid);
    assert.notEqual(status(invalid,"video").state,"complete");
  }
  const missingQc=structuredClone(finished);
  missingQc.shot_progress.go_shots=35;missingQc.shot_progress.review_required_shots=1;
  assert.notEqual(status(missingQc,"video").state,"complete");
  assert.match(status(missingQc,"video").note,/35\/36/);
  for(const adjust of [
    s=>{delete s.shot_progress;},
    s=>{s.shot_progress.proof_status="blocked";},
    s=>{s.shot_progress.proof_status="unknown";},
    s=>{s.shot_progress.plan_id="b".repeat(64);},
    s=>{s.shot_progress.selection_status="multiple_exports";s.shot_progress.selected_shots=null;},
    s=>{s.shot_progress.selected_shots=35;},
    s=>{s.shot_progress.go_shots=35;},
    s=>{s.shot_progress.inflight_shots=1;},
    s=>{s.shot_progress.failed_shots=1;},
    s=>{s.shot_progress.needs_repair_shots=1;},
    s=>{s.shot_progress.pending_shots=1;},
    s=>{delete s.shot_progress.review_required_shots;},
  ]) {
    const bad=structuredClone(finished);adjust(bad);
    assert.notEqual(status(bad,"video").state,"complete");
    assert.equal(deliveryProof(bad).currentFormal?.verified,true,"do not hide the verified export");
    assert.equal(status(bad,"post").state,"complete","finished delivery is independent of current progress");
  }
  const deniedMaster=structuredClone(finished);
  deniedMaster.delivery.status="blocked";
  deniedMaster.delivery.formal_exports[0].verification="permission_denied";
  deniedMaster.delivery.formal_exports[0].verified=false;
  assert.equal(status(deniedMaster,"delivery").statusText,"读取权限不足");
  const blockedCurrent=structuredClone(finished);blockedCurrent.production.status="blocked";blockedCurrent.production.approval_status="unchecked";
  assert.equal(status(blockedCurrent,"video").state,"blocked");
  assert.notEqual(status(blockedCurrent,"delivery").state,"complete");
  assert.notEqual(status(blockedCurrent,"post").state,"complete");
  assert.equal(deliveryProof(blockedCurrent).independent.length,1,"verified historical output survives current blockage");
  assert.equal(shotProgress(blockedCurrent),null);
  for(const adjust of [
    d=>{d.formal_exports[0].current_plan=false;d.independent[0].current_plan=false;},
    d=>{d.formal_exports[0].verified=false;d.independent[0].verified=false;},
    d=>{d.formal_exports[0].plan_id="b".repeat(64);d.independent[0].plan_id="b".repeat(64);},
    d=>{d.status="blocked";},
  ]) {
    const bad=structuredClone(finished);adjust(bad.delivery);
    for(const key of ["video","delivery","post"]) assert.notEqual(status(bad,key).state,"complete");
  }
  const noFinal=structuredClone(finished);noFinal.delivery.independent[0].visual_qc_go=false;
  assert.equal(status(noFinal,"video").state,"complete");
  assert.equal(status(noFinal,"delivery").state,"complete");
  assert.notEqual(status(noFinal,"post").state,"complete");
  const unresolved=structuredClone(finished);delete unresolved.delivery;unresolved.shot_progress.inflight_shots=1;
  assert.equal(status(unresolved,"video").state,"unknown");
  assert.match(status(unresolved,"video").note,/未推断 GPU/);
  const invalidCounts=structuredClone(finished);invalidCounts.shot_progress.go_shots=37;
  assert.equal(shotProgress(invalidCounts),null);
  const staleCounts=structuredClone(finished);staleCounts.shot_progress.plan_id="b".repeat(64);
  assert.equal(shotProgress(staleCounts),null);
  const partial=structuredClone(finished);delete partial.delivery;partial.shot_progress.go_shots=4;partial.shot_progress.selected_shots=0;
  partial.shot_progress.needs_repair_shots=2;partial.shot_progress.review_required_shots=3;partial.shot_progress.pending_shots=27;
  assert.match(status(partial,"video").note,new RegExp("质检通过 4/36.*待修 2.*待审 3.*未生成 27"));
  const beforeVoice=structuredClone(approved);beforeVoice.project.production.director={phase:"stills"};beforeVoice.production={status:"blocked"};
  beforeVoice.flow.intent={status:"blocked",formal_ready:false,timeline:{shots:[{shot_id:1}]}};
  assert.equal(status(beforeVoice,"shots").state,"pending");
  assert.equal(deriveTimeline(beforeVoice).next.id,"dialogue");

  // Real renderer functions using a minimal static DOM (no browser interaction).
  class FakeNode {
    constructor(tag,text=""){this.tagName=tag;this._text=text;this.children=[];this.attrs={};}
    setAttribute(k,v){this.attrs[k]=String(v);}
    addEventListener(){}
    append(...xs){this.children.push(...xs);}
    get textContent(){return this._text+this.children.map(x=>x.textContent).join(" ");}
    set textContent(v){this._text=String(v);this.children=[];}
  }
  globalThis.document={createElement:tag=>new FakeNode(tag),createTextNode:text=>new FakeNode("#text",text)};
  const {renderDeliveryStage,renderPostprocessStage,renderMonitor}=await import(pathToFileURL(join(temp,"studio-monitor.js")));
  const ctx={state:{snapshot:projected(finished),projectId:"mv/demo",candidateGroups:new Map(),jobs:[],monitor:null},render(){},refreshNow(){}};
  const finalView=renderPostprocessStage(ctx);
  assert.match(finalView.textContent,/最终交付 · 独立验收通过/);
  assert.match(finalView.textContent,/正式合成基准/);
  assert.match(finalView.textContent,/subtitles.srt/);
  const walk=(node,tag)=>[...(node.tagName===tag?[node]:[]),...node.children.flatMap(child=>walk(child,tag))];
  assert.equal(walk(finalView,"video").length,1);
  assert.match(walk(finalView,"video")[0].attrs.src,/sha256=/);
  const blockedCtx={...ctx,state:{...ctx.state,snapshot:projected(blockedCurrent),candidateGroups:new Map()}};
  assert.match(renderDeliveryStage(blockedCtx).textContent,/当前生产计划存在阻断/);
  assert.match(renderDeliveryStage(blockedCtx).textContent,/已核验历史/);
  const unverified=structuredClone(finished);unverified.delivery.formal_exports[0].verified=false;unverified.delivery.independent[0].verified=false;
  const unverifiedView=renderPostprocessStage({...ctx,state:{...ctx.state,snapshot:projected(unverified),candidateGroups:new Map()}});
  assert.match(unverifiedView.textContent,/历史记录 · 尚未核验/);
  assert.equal(walk(unverifiedView,"video").length,0);
  finished.native_jobs=[{shot_id:1,plan_id:hash,attempt_id:"a".repeat(32),state:"submitted",current_plan:true,recoverable:true}];
  ctx.state.snapshot=projected(finished);
  const monitor=renderMonitor(ctx);
  assert.match(monitor.textContent,/ComfyUI 全局队列/);
  for (const jobs of [[], null, [{job_id:"legacy-site-job",type:"production_render",state:"running"}]]) {
    const view=renderMonitor({...ctx,state:{...ctx.state,jobs}});
    assert.doesNotMatch(view.textContent,/本站发起的项目任务|暂无本站任务记录|当前项目任务状态未知|legacy-site-job/);
  }
  assert.match(monitor.textContent,/导演 Agent 原作业/);
  assert.match(monitor.textContent,/不推断 GPU 正在运行/);
  assert.match(monitor.textContent,/质检通过（GO） 36/);
  console.log("timeline contracts: evidence-only states, next step, verified dialogue/assets, stale plans, legacy MV");
} finally {await rm(temp,{recursive:true,force:true});}
