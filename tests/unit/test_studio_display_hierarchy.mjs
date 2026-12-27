import assert from "node:assert/strict";
import {assetName, candidateEvidence, candidateScope, shotEvidence} from "../../src/ai_studio/web/static/studio-order.js";
import {renderMedia, renderShots} from "../../src/ai_studio/web/static/studio-views.js";
import {renderCandidates} from "../../src/ai_studio/web/static/studio-review.js";
class NodeMock {
  constructor(tag,text=""){Object.assign(this,{tag,text,children:[],attrs:{},handlers:{}});}
  get textContent(){return this.text+this.children.map(c=>c.textContent).join("");}
  set textContent(t){this.text=t;this.children=[];}
  append(...c){this.children.push(...c);}
  replaceChildren(...c){this.children=c;}
  setAttribute(k,v){this.attrs[k]=String(v);if(k==="width"||k==="height")this[k]=Number(v);}
  addEventListener(k,v){this.handlers[k]=v;}
  all(tag){return this.children.flatMap(c=>[...(c.tag===tag?[c]:[]),...c.all(tag)]);}
}
globalThis.document={createElement:t=>new NodeMock(t),createTextNode:t=>new NodeMock("#text",t),getElementById:()=>null};
const h=n=>n.repeat(64), take=n=>n.repeat(32), plan=h("a"), old=h("b");
const asset=(kind,id,letter,label)=>({task_id:h(letter),kind,asset_id:id,label,variant:{},status:"approved",reference:{path:`refs/${letter}.png`,sha256:h(letter)}});
const assets=[asset("scene","rail_room","1","Harbor"),asset("wardrobe","other","2","Jacket"),asset("character","boy","3","Nadia"),asset("prop","phone","4","Lantern")];
const media=assets.map(x=>({path:x.reference.path,sha256:x.reference.sha256,kind:"image"}));
const shot=(id,description)=>({shot_id:id,duration:5,description,keyframe_t2i_prompt:"image",h3_motion_prompt:"motion",post_note:"Original post note"});
const candidates=[{id:"old",type:"production",stage:"video",shot_id:1,plan_id:old,attempt_id:take("1"),status:"stale",path:"output/old.mp4",sha256:h("b")},{id:"current",type:"production",stage:"video",shot_id:1,plan_id:plan,attempt_id:take("2"),status:"needs_human_qc",path:"output/current.mp4",sha256:h("c")}];
const snapshot={kind:"mv",project:{production:{enabled:true}},asset_tasks:{tasks:assets},shots:[shot(2,"Second scene"),shot(1,"First scene")],media:[...media,...candidates.map(c=>({path:c.path,kind:"video",sha256:c.sha256})),{kind:"video",path:"output/master.mp4"},{kind:"image",path:"keyframes/001.png",sha256:h("d")}],candidates,production:{plan_id:plan,approval_status:"approved",shots:[{shot_id:1,status:"ready",latest_attempt:{attempt_id:take("2")},candidate_status:"needs_human_qc"},{shot_id:2,status:"ready"}],evidence:{facts:{plan_id:plan,shots:[{shot_id:1,route:{director_source:{path:"keyframes/001.png",sha256:h("d")}}}]}}},shot_progress:{proof_status:"verified",plan_id:plan,shots:[{shot_id:1,attempt_id:take("2"),artifact_sha256:h("c"),selected:true,qc_status:"pass",postproduction_required:{action:"Add friend",target:"display"},visual_notes:"Actual visual review"}]},music_timeline:{timeline:{shots:[{shot_id:1,start_seconds:0,end_seconds:5},{shot_id:2,start_seconds:5,end_seconds:10}]}}};
const ctx={viewer:true,state:{snapshot,projectId:"mv/demo",mediaFilter:"all",mediaLimit:36,editorKind:"shot",candidateGroups:new Map(),candidatePair:new Map(),view:"video"},showShot(){},render(){}};
assert.equal(assetName({kind:"character",asset_id:"boy"},{project:{}}),"boy","must not hardcode MV role names for unrelated author");
assert.equal(assetName(assets[2],snapshot),"Nadia");
let page=renderMedia(ctx);
assert.match(page.textContent,/人物.*服装.*场景.*道具/s);
assert.equal(page.all("video").length,0,"formal current visual asset page must not auto-load video takes or final output");
const history=page.all("details").find(n=>n.attrs["data-view-key"]==="asset-history");assert.ok(history&&typeof history.restoreContents==="function","historical material can restore synchronous viewport");history.restoreContents();assert.match(history.textContent,/历史/);
assert.equal(page.all("img").length,4,"bound production first frame not same as registered visual asset");
page=renderShots(ctx);assert.match(page.textContent,/First scene/);assert.match(page.textContent,/Second scene/);assert.match(page.textContent,/00:00.*00:05/s);assert.match(page.textContent,/Original post note/);assert.match(page.textContent,/Add friend/);assert.match(page.textContent,/Actual visual review/);assert.ok(page.all("img").length>=1);assert.match(page.textContent,/未知/);
page=renderCandidates(ctx,{mediaType:"video"});assert.match(page.textContent,/已选/);assert.match(page.textContent,/Actual visual review/);assert.match(page.textContent,/Add friend/);assert.equal(page.all("video").length,1,"historical version not default comparison");assert.match(page.textContent,/历史/);
const second={...candidates[1],attempt_id:take("3"),sha256:h("e")};
const missing={shot_id:1,attempt_id:second.attempt_id,artifact_sha256:second.sha256,selected:false,qc_status:"missing"};
const multiple={...snapshot,shot_progress:{...snapshot.shot_progress,shots:[missing,...snapshot.shot_progress.shots]}};
assert.equal(shotEvidence(multiple,1).visual_notes,"Actual visual review");
assert.equal(candidateEvidence(multiple,second).qc_status,"missing");
assert.equal(candidateEvidence(multiple,candidates[1]).qc_status,"pass");
assert.equal(candidateEvidence(multiple,{...second,sha256:h("f")}),null);
for(const [qc_status,label] of [["missing","暂无质检记录"],["mismatch","质检记录不匹配"]]){
  const row={...snapshot.shot_progress.shots[0],qc_status,visual_notes:null};
  ctx.state.snapshot={...snapshot,shot_progress:{...snapshot.shot_progress,shots:[row]}};
  assert.ok(renderShots(ctx).textContent.includes(label));
  assert.ok(renderCandidates(ctx,{mediaType:"video"}).textContent.includes(label));
}
// A new attempt without a matching candidate cannot inherit an older unselected GO.
const retry=structuredClone(snapshot);
const rendered=retry.candidates[1], card=retry.production.shots[0], proof=retry.shot_progress.shots[0];
proof.selected=false;card.attempt_id=rendered.attempt_id;
for(const latest of [
  {attempt_id:take("3"),status:"submitted",plan_id:plan},
  {attempt_id:take("3"),status:"failed",plan_id:plan},
  {attempt_id:take("3"),status:"rendered",plan_id:plan},
  {attempt_id:rendered.attempt_id,status:"rendered",plan_id:old},
  {attempt_id:rendered.attempt_id,status:"failed",plan_id:plan},
  {}, null,
]) {
  card.latest_attempt=latest;
  assert.equal(shotEvidence(retry,1),null);
  assert.equal(candidateScope(retry,rendered),"historical");
  assert.equal(candidateEvidence(retry,rendered).qc_status,"pass","exact old candidate review stays visible");
}
card.latest_attempt={attempt_id:take("3"),status:"failed",plan_id:plan};
const retryCtx={...ctx,state:{...ctx.state,snapshot:retry,candidateGroups:new Map(),candidatePair:new Map(),editorId:1}};
page=renderShots(retryCtx);
assert.equal(page.all("video").length,0,"unselected old render is not the default shot preview after a newer failure");
assert.doesNotMatch(page.textContent,/Actual visual review/);
page=renderCandidates(retryCtx,{mediaType:"video"});
assert.doesNotMatch(page.textContent,/Actual visual review/);
page.all("button").find(b=>b.textContent==="历史候选（2）").handlers.click();
page=renderCandidates(retryCtx,{mediaType:"video"});
assert.match(page.textContent,/Actual visual review/);
proof.selected=true;
assert.equal(shotEvidence(retry,1).qc_status,"pass","formal selection survives a later attempt");
assert.equal(candidateScope(retry,rendered),"selected");
assert.equal(renderShots(retryCtx).all("video").length,1,"exact formally selected render is still previewable");
proof.selected=false;
card.latest_attempt={attempt_id:rendered.attempt_id,status:"rendered",plan_id:plan};
assert.equal(shotEvidence(retry,1).qc_status,"pass");
assert.equal(candidateScope(retry,rendered),"current");
delete card.latest_attempt;
assert.equal(shotEvidence(retry,1).qc_status,"pass","legacy candidate identity is preserved when latest is absent");
const oldOnly={...snapshot,kind:"comic",shot_progress:undefined,candidates:[candidates[0]],delivery:{formal_exports:[{verified:true,selection:[{shot_id:1,attempt_id:take("1"),artifact_sha256:h("b"),source_plan_id:old}]}]}};
ctx.state.snapshot=oldOnly;page=renderCandidates(ctx,{mediaType:"video"});assert.doesNotMatch(page.textContent,/已正式选定/);assert.match(page.textContent,/历史/);
page.all("button").find(b=>b.textContent==="历史候选（1）").handlers.click();page=renderCandidates(ctx,{mediaType:"video"});assert.match(page.textContent,/曾正式导出选择（历史）/);assert.doesNotMatch(page.textContent,/已正式选定/);
oldOnly.delivery.formal_exports[0].selection[0].artifact_sha256=h("f");assert.doesNotMatch(renderCandidates(ctx,{mediaType:"video"}).textContent,/曾正式导出选择/);

ctx.state.snapshot={kind:"comic",project:{},media:[],shots:[],candidates:[]};assert.doesNotThrow(()=>renderMedia(ctx));assert.doesNotThrow(()=>renderShots(ctx));assert.doesNotThrow(()=>renderCandidates(ctx));
console.log("Display hierarchy: authored labels, formal assets, compact shots, selected/current vs historical and explicit unknown");

// No scene mutation or rendering on opening a project. Exercise manual trial and reset.
const {projector} = await import("../../src/ai_studio/web/static/studio-stage.js");
const camera={position:[0,-5,1],target:[0,0,1],focal_length_mm:36,sensor_width_mm:36};
const project=projector(camera,160,96,.1,15);
assert.deepEqual(project([0,0,1]).slice(0,2),[80,48]);
assert.equal(project([1,-6,1]),null);
assert.equal(project([1,0,1])[0],112);
let strokes=0;
NodeMock.prototype.getContext=()=>({beginPath(){},moveTo(){},lineTo(){},arc(){},fill(){},stroke(){strokes++;},fillRect(){},fillText(){},strokeRect(){}});
assert.doesNotMatch(renderShots(ctx).textContent,/3D 导演台/);
const sceneShot = {...shot(1,"desk"),production:{camera,previs:{canvas:{width:160,height:96},
    actors:[{id:"lin",position:[0,0,0]}],objects:[{id:"box",center:[1,0,1],size:[.6,.6,.6]}]}}};
for(const phase of ["active","finished"]) {
  for (const kind of ["comic","mv"]) {
    const s={...snapshot,kind,shots:[sceneShot],delivery:phase==="finished"?{formal_exports:[{verified:true}]}:{}};
    ctx.state.snapshot=s;
    const initial=JSON.stringify(s);
    const view=renderShots(ctx);
    const panel=view.all("details").find(el=>el.className==="stage-panel");
    if(kind==="mv"){assert.equal(panel,undefined);continue;}
    assert.equal(panel.all("canvas").length,0);
    panel.open=true;panel.handlers.toggle();
    assert.equal(panel.all("canvas").length,2);
    assert.ok(strokes>10);
    panel.all("input").find(el=>el.attrs["aria-label"]==="环绕").handlers.input({target:{value:"45"}});
    assert.ok(JSON.parse(panel.all("pre")[0].textContent).camera.position[0]>3);
    panel.all("button")[0].handlers.click();
    assert.deepEqual(JSON.parse(panel.all("pre")[0].textContent).camera.position,camera.position);
    assert.equal(initial,JSON.stringify(s));
  }
}
