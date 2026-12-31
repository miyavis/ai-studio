import {filmTimeline,filmPreview} from "../../src/ai_studio/web/static/studio-short-film.js";
import assert from "node:assert/strict";
import {deriveTimeline,readyMusicCount} from "../../src/ai_studio/web/static/studio-timeline.js";
import {renderDeliveryStage,renderPostprocessStage} from "../../src/ai_studio/web/static/studio-monitor.js";
class NodeMock {
  constructor(tag,text=""){Object.assign(this,{tag,text,children:[],attrs:{},handlers:{}});}
  get textContent(){return this.text+this.children.map(c=>c.textContent).join("");}
  set textContent(t){this.text=t;this.children=[];}
  append(...c){this.children.push(...c);}
  setAttribute(k,v){this.attrs[k]=String(v);}
  addEventListener(k,v){this.handlers[k]=v;}
  all(tag){return this.children.flatMap(c=>[...(c.tag===tag?[c]:[]),...c.all(tag)]);}
}
globalThis.document={createElement:t=>new NodeMock(t),createTextNode:t=>new NodeMock("#text",t),getElementById:()=>null};
const h="a".repeat(64), entry=(name,kind)=>({name,kind,path:"output/delivery/"+name,sha256:h});
const snapshot={kind:"mv",project:{production:{director:{phase:"stills"}}},shots:[{shot_id:1}],production:{status:"blocked"},
  delivery:{status:"none",preview_status:"verified",formal_exports:[],independent:[],preview:{verified:true,
    video:entry("preview-film.mp4","video"),frames:48,fps:24,size:[1080,1920],
    covers:[entry("preview-cover.png","image")],audio:entry("preview-audio.flac","audio"),
    shots:[{shot_id:1,start_frame:0,end_frame:48,still:entry("preview-still.png","image"),video:entry("preview-clip.mp4","video")}]}},
  candidates:[],music:{status:"ready"}};
const ctx={state:{snapshot,projectId:"mv/demo",candidateGroups:new Map()},render(){}};
const ready={state:"ready",sha256:h,relpath:"song.flac"};
assert.equal(readyMusicCount({candidates:[ready,{...ready,stale:true},{state:"submitted"},{state:"abandoned"}]}),1);
for(const kind of ["mv","comic"]){
 const model=deriveTimeline(snapshot,[],kind);
 const stage=id=>model.stages.find(row=>row.id===id);
 assert.equal(stage("delivery").statusText,"未开始");
 assert.equal(stage("delivery").state,"pending");
 if(kind==="mv"){
   const sample=filmTimeline(model,snapshot,false);
   const master={verified:true,export_id:h,frames:48,fps:24,size:[1080,1920],cuts:[{shot_id:1,start_frame:0,end_frame:48}],
     selection:[{shot_id:1,attempt_id:"take",artifact_sha256:h}]};
   const accepted={...snapshot,production:{shots:[{shot_id:1,visual_review_route:{director_source:entry("still.png","image")}}]},
     candidates:[{shot_id:1,stage:"video",attempt_id:"take",sha256:h,path:"selected.mp4"}],
     timeline_evidence:{version:1,delivery:{formal:[0],currentFormal:0,currentFinal:0}},
     delivery:{...snapshot.delivery,formal_exports:[master],independent:[{...master,path:"final.mp4",
       covers:[entry("cover-3x4.png","image"),entry("cover-4x3.png","image")]}]}};
   const done={stages:["stills","video","delivery","post"].map(id=>({id,state:"complete",statusText:"已完成"}))};
   assert.deepEqual(filmTimeline(done,accepted,false).stages.map(s=>s.statusText),
     ["1/1 张首帧","1/1 镜视频","00:02 成片","2 张封面"]);
   assert.equal(filmPreview(accepted).shots[0].video.path,"selected.mp4");
   assert.deepEqual(filmTimeline(done,accepted,true).stages,done.stages);
   const waiting={stages:[{id:"media",state:"complete"},{id:"stills",state:"blocked",statusText:"等待前序任务"},
     {id:"video",state:"failed",statusText:"生成失败"},{id:"delivery",state:"blocked",statusText:"待核验"}]};
   const mixed=filmTimeline(waiting,snapshot,false);
   assert.deepEqual(mixed.stages.map(s=>s.state),["complete","sample","sample","sample"]);
   assert.equal(mixed.stages[1].statusText,"1/1 张样片首帧");
   assert.equal(mixed.stages[2].statusText,"1/1 镜样片");
   assert.match(mixed.stages[1].note,/等待前序任务/);
   assert.deepEqual(filmTimeline(waiting,snapshot,true).stages,waiting.stages);
   assert.deepEqual(waiting.stages.map(s=>s.state),["complete","blocked","failed","blocked"]);
   const invalid=filmTimeline(waiting,{...snapshot,delivery:{preview_status:"blocked"}},false);
   assert.equal(invalid.stages[1].state,"blocked");
   assert.equal(invalid.stages[3].statusText,"样片失效");
   assert.equal(sample.stages.find(row=>row.id==="video").statusText,"1/1 镜样片");
   assert.equal(filmTimeline(model,snapshot,true).stages.find(row=>row.id==="video").statusText,"未开始");
 }
 assert.deepEqual(model.next,deriveTimeline({...snapshot,delivery:{}},[],kind).next);
 const formal=deriveTimeline({...snapshot,delivery:{...snapshot.delivery,formal_exports:[{}]},
   timeline_evidence:{version:1,delivery:{currentFormal:0}}},[],kind);
 assert.equal(formal.stages.find(row=>row.id==="delivery").state,"complete");
}
for(const render of [renderDeliveryStage,renderPostprocessStage]){
 const page=render(ctx);
 assert.match(page.textContent,/样片/);
 assert.match(page.textContent,/非正式验收/);
 assert.equal(page.all("video").length,2);
 const poster=new URL(page.all("video")[0].attrs.poster,"http://localhost");
 assert.equal(poster.searchParams.get("path"),snapshot.delivery.preview.shots[0].still.path);
 assert.equal(poster.searchParams.get("sha256"),h);
 assert.ok(page.all("div").some(el=>el.className?.includes("sample-portrait")));
 assert.equal(page.all("img").length,2);
 assert.equal(page.all("audio").length,1);
 for (const item of [...page.all("video"),...page.all("img"),...page.all("audio")]){
   const query=new URL(item.attrs.src,"http://localhost").searchParams;
   assert.equal(query.get("sha256"),h);
 }
}
snapshot.delivery.preview_status="blocked";snapshot.delivery.preview=null;
assert.equal(deriveTimeline(snapshot).stages.find(row=>row.id==="delivery").statusText,"未开始");
const page=renderDeliveryStage(ctx);
assert.equal(page.all("video").length,0);
assert.match(page.textContent,/样片证据/);
console.log("Short preview UI contract verified.");
