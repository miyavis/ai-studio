import assert from "node:assert/strict";
import {cp,mkdtemp,rm,writeFile} from "node:fs/promises";
import {tmpdir} from "node:os";
import {join} from "node:path";
import {pathToFileURL} from "node:url";

const temp=await mkdtemp(join(tmpdir(),"studio-timeline-"));
try {
  await cp(new URL("../../src/ai_studio/web/static", import.meta.url),temp,{recursive:true});
  await writeFile(join(temp,"package.json"),'{"type":"module"}');
  const {deriveTimeline}=await import(pathToFileURL(join(temp,"studio-timeline.js")));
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
  assert.equal(deriveTimeline(comic,[{type:"asset_render",state:"running"}]).next.id,"media");
  assert.equal(status(comic,"script").state,"needs_review");
  assert.equal(status(comic,"media").state,"needs_review");
  assert.equal(status(comic,"media",[{type:"asset_render",state:"running"}]).state,"running");
  assert.equal(status(comic,"dialogue").state,"blocked");
  assert.match(status(comic,"dialogue").note,/发声时间窗/);
  assert.equal(status(comic,"stills").state,"blocked");
  assert.equal(status(comic,"video").state,"pending");
  assert.notEqual(status({...comic,postprocess:{exports:[{verification:"recorded_manifest_only"}]}},"delivery").state,"complete");
  const unfrozen=structuredClone(comic);
  delete unfrozen.candidates[0].approval_id; delete unfrozen.candidates[0].evidence;
  assert.match(status(unfrozen,"media").note,/1 个待审，0 个待登记/);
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
  assert.equal(status(approved,"stills").state,"complete");
  assert.equal(status(approved,"video",[{type:"production_render",state:"running",target:{plan_id:"b".repeat(64)}}]).state,"pending");
  assert.equal(status(approved,"video",[{type:"production_render",state:"running",target:{plan_id:hash}}]).state,"running");
  const mv={kind:"mv",project:{music:{lyrics:"[Instrumental]"}},music:{status:"ready",candidates:[]},
    music_timeline:{status:"disabled"},shots:[{shot_id:1}],asset_tasks:{enabled:false,all_approved:true,tasks:[]}};
  assert.equal(deriveTimeline(mv).next.id,"concept");
  assert.equal(status(mv,"media").state,"unknown");
  assert.equal(status(mv,"shots").state,"blocked");
  mv.music.candidates=[{state:"ready",sha256:hash,relpath:"output/music/track.wav",stale:true}];
  assert.equal(status(mv,"music").state,"pending");
  mv.music.candidates[0].stale=false;
  assert.equal(status(mv,"music").state,"needs_review");
  mv.music={status:"approved",selected:{sha256:hash}};
  assert.equal(status(mv,"music").state,"needs_review");
  mv.music_timeline={status:"approved",timeline:{}};
  assert.equal(status(mv,"music").state,"complete");
  assert.equal(status(mv,"shots").state,"needs_review");
  console.log("timeline contracts: evidence-only states, next step, verified dialogue/assets, stale plans, legacy MV");
} finally {await rm(temp,{recursive:true,force:true});}
