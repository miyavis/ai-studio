import assert from "node:assert/strict";
import {cp, mkdtemp, rm, writeFile} from "node:fs/promises";
import {tmpdir} from "node:os";
import {join} from "node:path";
import {pathToFileURL} from "node:url";
import {setTimeout as pause} from "node:timers/promises";

// Deliberately small DOM double: executes the unchanged browser modules and
// exercises DOM output and event handlers, not CSS, media decoding or layout.
class NodeMock {
  constructor(tag, value = "") {
    this.tagName = tag;
    this.ownText = value;
    this.children = [];
    this.attributes = {};
    this.dataset = {};
    this.listeners = {};
    this.value = "";
  }
  get textContent() {return this.ownText + this.children.map(child => child.textContent).join("");}
  set textContent(value) {this.ownText = String(value); this.children = [];}
  setAttribute(name, value) {
    this.attributes[name] = String(value);
    if (name === "id" || name === "name") this[name] = String(value);
    if (name.startsWith("data-")) this.dataset[name.slice(5)] = String(value);
  }
  removeAttribute(name) {delete this.attributes[name];}
  getAttribute(name) {return this.attributes[name] ?? null;}
  addEventListener(name, handler, config) {(this.listeners[name] ??= []).push([handler, config?.once]);}
  removeEventListener(name,handler) {this.listeners[name]=(this.listeners[name]??[]).filter(([callback])=>callback!==handler);}
  append(...children) {for (const child of children) {child.parent = this; this.children.push(child);}}
  replaceChildren(...children) {this.children = []; this.ownText = ""; this.append(...children);}
  replaceWith(node) {
    const index = this.parent.children.indexOf(this);
    this.parent.children[index] = node;
    node.parent = this.parent;
  }
  matches(selector) {
    if (selector.startsWith("#")) return this.id === selector.slice(1);
    const match = /^([\w-]*)(?:\[([\w-]+)\])?$/.exec(selector);
    if (!match) throw Error(`Unknown selector ${selector}`);
    return (!match[1] || this.tagName === match[1]) && (!match[2] || Object.hasOwn(this.attributes, match[2]));
  }
  closest(selector) {return this.matches(selector) ? this : this.parent?.closest(selector);}
  querySelectorAll(selector) {return this.children.flatMap(child =>
    [...(child.matches(selector) ? [child] : []), ...child.querySelectorAll(selector)]);}
  emit(type, override = {}) {
    (this.listeners[type] ?? []).slice().forEach(([handler, once]) => {
      if (once) this.listeners[type] = this.listeners[type].filter(([callback]) => callback !== handler);
      void handler({target:this, preventDefault(){}, ...override});
    });
  }
  click() {if (!this.disabled) this.emit("click");}
  focus() {document.activeElement = this;}
  setSelectionRange(start, end) {this.selectionStart = start; this.selectionEnd = end;}
  play() {this.paused=false; this.playCalls=(this.playCalls ?? 0)+1; return Promise.resolve();}
  showModal() {this.open = true;}
  close() {this.open = false;}
}

const root = new NodeMock("body");
const ids = ["studio-nav","notice","studio-dialog","connection","project-filter","project-count","project-list",
  "project-summary","view-content","refresh"];
for (const id of ids) {
  const node = new NodeMock(id === "studio-dialog" ? "dialog" : "div");
  node.setAttribute("id", id);
  root.append(node);
}
const doc = new NodeMock("document");
globalThis.document = Object.assign(doc, {
  hidden:false, getElementById:id => root.querySelectorAll(`#${id}`)[0],
  createElement:tag => new NodeMock(tag), createTextNode:text => new NodeMock("#text", text),
});
const host = document.getElementById("view-content");
const nav = document.getElementById("studio-nav");
const dialog = document.getElementById("studio-dialog");
for (const view of ["script","media","music","shots","candidates","monitor"]) {
  const item = new NodeMock("button");
  item.setAttribute("data-view", view);
  nav.append(item);
}
globalThis.setInterval = () => null;
const session=new Map(), windowEvents={};
globalThis.sessionStorage={getItem:k=>session.get(k)??null,setItem:(k,v)=>session.set(k,v)};
globalThis.scrollY=0;globalThis.innerHeight=1000;
globalThis.scrollTo=({top})=>{globalThis.scrollY=top;};
globalThis.addEventListener=(name,handler)=>{(windowEvents[name]??=[]).push(handler);};
globalThis.history={scrollRestoration:"auto"};
const streams = [];
globalThis.EventSource = class extends NodeMock {
  constructor(url) {super("events"); this.url = url; streams.push(this);}
  close() {this.closed = true;}
};
function tab(view) {nav.emit("click", {target:nav.querySelectorAll("button[data-view]").find(node => node.dataset.view === view)});}
function button(text, within = host) {
  const found = within.querySelectorAll("button").find(node => node.textContent === text);
  assert.ok(found, `button not found: ${text} | ${within.textContent}`);
  return found;
}
function field(name) {return host.querySelectorAll("[name]").find(input => input.name === name);}
async function waitUntil(test, message) {
  for (let n = 0; n < 80; n++) {
    if (test()) return;
    await pause(12);
  }
  assert.fail(message ?? "timed out");
}

const id="comic/synthetic/A01", mv="mv/second";
const hash="a".repeat(64);
const fixture=(kind,title,media)=>({kind,title,revision:hash,state_revision:"state-1",observation_revision:"observation-1",media_revision:"media-1",
 project:{music:{lyrics:"synthetic"},screenplay:{title:"Synthetic screenplay",shots:[{number:1,description:"Synthetic script"}]}},
 shots:[],media,candidates:[],counts:{shots:0,media:media.length,candidates:0}});
let first=fixture("comic","Synthetic·静默七秒 Synthetic A",[
 {path:"audio/foo.wav",name:"Foo",kind:"audio",size:20,version:"1"},
 {path:"audio/bar.wav",name:"Bar",kind:"audio",size:20,version:"1"}
]);
const second=fixture("mv","Synthetic B",[{path:"refs/still.png",name:"Second image",kind:"image",size:10,version:"1"}]);
let projects=[{id,title:first.title,kind:"comic",status:"ready"},{id:mv,title:second.title,kind:"mv",status:"ready"}];
let monitorReason="";
let failed=false, delayedJobs=[], delayJobs=false, posted=0, delayProjects=false, pendingProjects=[], timeoutProjects=false;
let projectReads=0,delaySnapshot=false,pendingSnapshots=[],monitorReads=0,checks=0,delayCheck=false,pendingChecks=[],observations=[],failedJobs=false;
const response=(json,status=200)=>({ok:status <400,status,json:async()=>structuredClone(json)});
globalThis.fetch=async(url,config)=>{
 const request=new URL(url,"http://localhost");
 if(config.method==="POST"){posted++; throw Error("unexpected write");}
 switch(request.pathname){
 case "/api/projects": if(timeoutProjects)return new Promise((resolve,reject)=>config.signal.addEventListener("abort",()=>reject(new Error("aborted")),{once:true}));return delayProjects?new Promise(resolve=>pendingProjects.push(resolve)):response({projects});
 case "/api/project/outline": {
   const {revision,title,kind,project,shots}=request.searchParams.get("project")===id?first:second;
   return response({outline:true,revision,title,kind,project,shots,counts:{shots:shots.length}});
 }
 case "/api/project": {
   observations.push(request.searchParams.get("if_observed"));
   const selected=request.searchParams.get("project")===id?first:second;
   if(request.searchParams.get("if_observed")===selected.observation_revision) {
     checks++;
     const unchanged=response({unchanged:true,observation_revision:selected.observation_revision});
     if(delayCheck) return new Promise(resolve=>pendingChecks.push(()=>resolve(unchanged)));
     return unchanged;
   }
   projectReads++;
   const data=failed ? response({error:"synthetic failure"},500) : response(selected);
   if(delaySnapshot) return new Promise(resolve=>pendingSnapshots.push(()=>resolve(data)));
   return data;
 }
 case "/api/monitor": monitorReads++;return response({status:"online",queue:{pending:0,running:null},progress:{reason:monitorReason}});
 case "/api/jobs": return delayJobs ? new Promise(resolve=>delayedJobs.push(resolve)) : failedJobs ? response({error:"jobs unavailable"},500) : response({jobs:[]});
 default: throw Error(request.pathname);
 }
};
const temp=await mkdtemp(join(tmpdir(),"studio-lifecycle-"));
try {
 await cp(new URL("../../src/ai_studio/web/static",import.meta.url),temp,{recursive:true});
 await writeFile(join(temp,"package.json"),'{"type":"module"}');
 await import(pathToFileURL(join(temp,"app.js")));
 const tree=document.getElementById("project-list"),summary=document.getElementById("project-summary");
 await waitUntil(()=>tree.textContent.includes("Synthetic A"));
 function open(name){tree.querySelectorAll("button").find(x=>x.textContent.includes(name)).click();}
 delaySnapshot=true;
 open("Synthetic A");await waitUntil(()=>pendingSnapshots.length===1);
 await waitUntil(()=>host.textContent.includes("Synthetic script"));
 assert.match(summary.textContent,/文稿已就绪/);
 assert.match(nav.textContent,/正在读取制作进度/);
 assert.doesNotMatch(nav.textContent,/未核验|待核验|已完成|等待前序任务/);
 assert.ok(nav.querySelectorAll("button[data-stage]").every(node=>!node.getAttribute("aria-label").includes("未核验")));
 assert.equal(monitorReads,0,"no global queue read outside the monitor");
 streams[0].emit("open");
 streams[0].emit("change",{data:JSON.stringify({observation_revision:first.observation_revision})});
 delaySnapshot=false;pendingSnapshots.shift()();
 await waitUntil(()=>!summary.textContent.includes("文稿已就绪"));
 assert.doesNotMatch(nav.textContent,/正在读取制作进度/);
 assert.match(nav.textContent,/剧本 · 待确认/);
 assert.match(summary.textContent,/Synthetic·静默七秒 Synthetic A/);
 assert.doesNotMatch(summary.textContent,/synthetic · Synthetic·/i);
 await pause(380);
 assert.equal(projectReads,1,"initial SSE event already covered by detail response must not request a duplicate");
 const initial=projectReads;
 delaySnapshot=true;document.getElementById("refresh").click();
 await waitUntil(()=>pendingSnapshots.length===1);
 // The synchronous server may continue a fetch even after browser abort.
 // Rapid manual refreshes should share this already fresh full request.
 document.getElementById("refresh").click();document.getElementById("refresh").click();
 await pause(30);assert.equal(pendingSnapshots.length,1,"manual refresh joins existing full evidence request");
 assert.equal(projectReads,initial+1);
 first={...first,revision:"e".repeat(64),observation_revision:"during-read",project:{...first.project,screenplay:{...first.project.screenplay,notes:"newer revision while detail pending"}}};
 streams[0].emit("change",{data:JSON.stringify({observation_revision:first.observation_revision})});
 await pause(380); // timer observes the in-flight detail; update is not lost
 delaySnapshot=false;pendingSnapshots.shift()();
 await waitUntil(()=>host.textContent.includes("newer revision while detail pending"));
 assert.equal(projectReads,initial+2,"a newer SSE change during detail read gets exactly one follow-up");
 // A late event can describe an older revision than the full response.
 // Ask the existing observation endpoint before doing another heavy read.
 const lateStart=projectReads,lateChecks=checks;
 first={...first,observation_revision:"newer-than-late-event",revision:"f".repeat(64)};
 delaySnapshot=true;document.getElementById("refresh").click();await waitUntil(()=>pendingSnapshots.length===1);
 streams[0].emit("change",{data:JSON.stringify({observation_revision:"older-than-request"})});
 await pause(380);delaySnapshot=false;pendingSnapshots.shift()();
 await waitUntil(()=>checks===lateChecks+1,"late event reuses the cheap observation check");
 assert.equal(projectReads,lateStart+1,"late SSE event must not trigger a redundant full request");
 tab("media"); const audio=host.querySelectorAll("audio");
 assert.equal(audio.length,2); audio[0].currentTime=1.25;audio[0].paused=false; audio[1].currentTime=.5;audio[1].paused=true;
 const assetOne={task_id:"1".repeat(64),kind:"scene",asset_id:"asset-one",variant:{},status:"pending"};
 const assetTwo={task_id:"2".repeat(64),kind:"scene",asset_id:"asset-two",variant:{},status:"pending"};
 const reqOne={kind:"scene",asset_id:"asset-one",variant:{},label:"First Asset"};
 const reqTwo={kind:"scene",asset_id:"asset-two",variant:{},label:"Second Asset"};
 const author=(reqs,visual={})=>({...first.project,production:{asset_tasks:{requirements:reqs}},visual_assets:visual});
 first={...first,revision:"b".repeat(64),observation_revision:"author-1",asset_tasks:{tasks:[assetOne,assetTwo]},project:author([reqOne,reqTwo])};
 streams[0].emit("change",{data:JSON.stringify({observation_revision:first.observation_revision})});
 await waitUntil(()=>host.textContent.includes("First Asset"));
 assert.ok(observations.at(-1),"background SSE always sends the existing observation revision");
 assert.ok(host.textContent.indexOf("First Asset")<host.textContent.indexOf("Second Asset"));
 first={...first,revision:"c".repeat(64),observation_revision:"author-2",project:author([reqTwo,{...reqOne,label:undefined}],{scenes:{"asset-one":{label:"Renamed Asset"}}})};
 streams[0].emit("change",{data:JSON.stringify({observation_revision:first.observation_revision})});
 await waitUntil(()=>host.textContent.includes("Renamed Asset"));
 assert.ok(host.textContent.indexOf("Second Asset")<host.textContent.indexOf("Renamed Asset"),"author-only rename/reorder refreshes asset list");
 assert.doesNotMatch(host.textContent,/First Asset/);
 const rail=()=>nav.querySelectorAll("ol").find(node=>node.className==="production-rail"||node.getAttribute("class")==="production-rail");
 rail().scrollLeft=150;
 globalThis.scrollY=310;
 const firstDetails=host.querySelectorAll("details")[0];
 firstDetails.open=true;
 streams[0].emit("open");
 first={...first,media_revision:"media-2",observation_revision:"observation-2",
 media:[...first.media,{path:"refs/new.png",name:"Unrelated new image",kind:"image",version:"1",size:20}]};
 streams[0].emit("change",{data:JSON.stringify({observation_revision:first.observation_revision})});
 await waitUntil(()=>host.textContent.includes("Unrelated new image"));
 const after=host.querySelectorAll("audio"); assert.equal(after[0],audio[0],"unchanged versioned media node survives refresh"); assert.equal(after[0].currentTime,1.25);assert.equal(after[0].playCalls,undefined,"already-playing identical media should not restart");
 assert.equal(after[1].currentTime,.5);assert.equal(after[1].playCalls,undefined);
 assert.equal(globalThis.scrollY,310,"SSE refresh preserves window scroll position");
 assert.equal(host.querySelectorAll("details")[0].open,true,"technical details stay expanded");
 first={...first,media_revision:"media-3",observation_revision:"observation-3",
 media:first.media.map(row=>row.name==="Foo"?{...row,version:"2"}:row)};
 streams[0].emit("change",{data:JSON.stringify({observation_revision:first.observation_revision})});
 await waitUntil(()=>host.querySelectorAll("audio")[0].getAttribute("src").includes("v=2"));
 assert.equal(host.querySelectorAll("audio")[0].currentTime,undefined);
 assert.equal(host.querySelectorAll("audio")[0].playCalls,undefined);
 assert.equal(host.querySelectorAll("audio")[1].currentTime,.5);
 const take=(id,shot_id)=>({type:"production",stage:"image",shot_id,id,path:"output/"+id+".png",sha256:hash,status:"needs_human_qc",plan_id:hash});
 first={...first,production:{plan_id:hash},observation_revision:"observation-4",state_revision:"state-4",candidates:[take("a-10",10),take("b-10",10),take("c-10",10),{...take("video-10",10),stage:"video",path:"output/video.mp4"}]};
 streams[0].emit("change",{data:JSON.stringify({observation_revision:first.observation_revision})});
 tab("candidates"); assert.equal(rail().scrollLeft,150);
 const group=()=>host.querySelectorAll("select").find(x=>x.id==="candidate-group");
 const cardA=()=>host.querySelectorAll("select").find(x=>x.getAttribute("aria-label")==="A 版本选择候选");
 await waitUntil(()=>group()?.value?.includes("10"));
 assert.match(host.textContent,/候选待统一选帧/);
 assert.doesNotMatch(host.textContent,/待人工质检/);
 tab("video"); assert.match(host.textContent,/待人工质检/);
 tab("candidates");
 cardA().value="c-10";cardA().emit("change");cardA().focus();
 assert.equal(cardA().value,"c-10");
 first={...first,observation_revision:"observation-5",state_revision:"state-5",candidates:[take("early",1),...first.candidates]};
 streams[0].emit("change",{data:JSON.stringify({observation_revision:first.observation_revision})});
 await waitUntil(()=>group()?.querySelectorAll("option").length===3);
 assert.match(group().value,/10/,"SSE earlier group cannot steal chosen/default comparison");
 assert.equal(cardA().value,"c-10");assert.equal(document.activeElement,cardA(),"candidate select keeps keyboard focus on live refresh");
 tab("stills");assert.match(group().value,/1,/,"different viewer stage starts at its own first group");
 tab("candidates");assert.match(group().value,/10/);assert.equal(cardA().value,"c-10");
 tab("media"); button("音频").click(); globalThis.scrollY=280;
 open("Synthetic B"); await waitUntil(()=>summary.textContent.includes("Synthetic B") && host.textContent.length>0);
 tab("media"); await waitUntil(()=>host.textContent.includes("Second image")); assert.equal(host.querySelectorAll("img").length,1);
 assert.equal(globalThis.scrollY,0,"new project does not inherit scroll");
 globalThis.scrollY=90;
 delaySnapshot=true;
 open("Synthetic A"); await waitUntil(()=>summary.textContent.includes("Synthetic A") && host.querySelectorAll("audio").length===2);
 assert.match(summary.textContent,/上次读取 · 后台更新中/);
 assert.doesNotMatch(nav.textContent,/正在读取制作进度/);
 assert.equal(pendingSnapshots.length,1);
 delaySnapshot=false;pendingSnapshots.shift()();
 await waitUntil(()=>!summary.textContent.includes("后台更新中"));
 assert.equal(host.querySelectorAll("img").length,0,"A restores audio filter");
 assert.equal(globalThis.scrollY,280,"A restores its own position");
 open("Synthetic B"); await waitUntil(()=>summary.textContent.includes("Synthetic B") && host.textContent.includes("Second image"));
 assert.equal(globalThis.scrollY,90,"B restores its own position");
 tab("monitor");
 await pause(30);
 delayJobs=true; monitorReason="latest-monitor-marker";
 document.getElementById("refresh").click(); await waitUntil(()=>delayedJobs.length===1);
 document.getElementById("refresh").click(); await pause(30);
 assert.equal(delayedJobs.length,1,"monitor/jobs refresh is single flight");
 delayedJobs[0](response({jobs:[{type:"latest-marker",job_id:"newer",state:"running"}]}));
 await waitUntil(()=>host.textContent.includes("latest-monitor-marker"));
 assert.doesNotMatch(host.textContent,/latest-marker|本站发起的项目任务/);
 delayJobs=false;failedJobs=true;document.getElementById("refresh").click();
 await waitUntil(()=>summary.textContent.includes("监控记录可能过期"));
 assert.match(host.textContent,/latest-monitor-marker/,"failed jobs refresh does not hide the global monitor");
 failedJobs=false;document.getElementById("refresh").click();
 await waitUntil(()=>!summary.textContent.includes("监控记录可能过期"));
 failed=true; document.getElementById("refresh").click();
 await waitUntil(()=>summary.textContent.includes("上次缓存"));
 assert.match(nav.textContent,/上次成功读取/);
 assert.doesNotMatch(nav.textContent,/正在读取制作进度/);
 assert.match(document.getElementById("connection").textContent,/受阻/);
 streams.at(-1).emit("open"); assert.match(document.getElementById("connection").textContent,/受阻/);
 failed=false; document.getElementById("refresh").click();
 await waitUntil(()=>!summary.textContent.includes("上次缓存"));
 assert.doesNotMatch(document.getElementById("notice").textContent,/synthetic failure/,"successful refresh clears its own previous error");
 // Reopening the same stale project creates a new selection generation.
 // Its valid fresh response must not join or be discarded with the old retry.
 failed=true;document.getElementById("refresh").click();
 await waitUntil(()=>summary.textContent.includes("上次缓存"));
 failed=false;delaySnapshot=true;document.getElementById("refresh").click();
 await waitUntil(()=>pendingSnapshots.length===1);
 open("Synthetic B");await waitUntil(()=>pendingSnapshots.length===2,"stale same-project reopen starts a new request");
 const staleRetry=pendingSnapshots.shift(),freshReopen=pendingSnapshots.shift();
 delaySnapshot=false;freshReopen();await pause(40);
 staleRetry();await waitUntil(()=>summary.textContent.includes("Synthetic B")&&!summary.textContent.includes("上次缓存"));
 tab("media");globalThis.scrollY=412;host.querySelectorAll("details")[0].open=true;
 for(const callback of windowEvents.pagehide) callback();
 const stored=session.get("ai-studio-viewer-v2");
 assert.equal(JSON.parse(stored).active,mv);
 assert.equal(JSON.parse(stored).projects[mv].views.media.y,412);
 projects=[]; document.getElementById("refresh").click();
 await waitUntil(()=>summary.textContent.includes("选择一个项目查看进度"));
 assert.equal(host.children.length,0);assert.equal(nav.hidden,true);assert.equal(streams.at(-1).closed,true);
 assert.doesNotMatch(summary.textContent,/审核与制作/);assert.equal(posted,0);
 console.log("viewer lifecycle: SSE scroll/details, independent project browsing, manual refresh, stale data, removal");
 // Simulate a fresh document/module as F5 would. Only the per-tab saved viewer preferences cross the reload.
 session.set("ai-studio-viewer-v2",stored);globalThis.scrollY=0;projects=[{id,title:first.title,kind:"comic",status:"ready"},{id:mv,title:second.title,kind:"mv",status:"ready"}];
 root.replaceChildren(...ids.map(id=>{const node=new NodeMock(id==="studio-dialog"?"dialog":"div");node.setAttribute("id",id);return node;}));
 await import(pathToFileURL(join(temp,"app.js")).href+"?reload=1");
 await waitUntil(()=>document.getElementById("view-content").textContent.includes("Second image"));
 assert.match(document.getElementById("project-summary").textContent,/Synthetic B/);
 assert.equal(globalThis.scrollY,412,"F5 restores stage/project and vertical position");
 assert.equal(document.getElementById("view-content").querySelectorAll("details")[0].open,true);
 const {orderedAssets,orderedShots,orderedMedia,assetName,assetMediaState}=await import(pathToFileURL(join(temp,"studio-order.js")));
 const oldHash="b".repeat(64), mk=(kind,asset_id,task_id,extra={})=>({kind,asset_id,task_id,variant:{},status:"pending",...extra});
 const boy=mk("character","boy","1".repeat(64),{status:"approved",reference:{path:"refs/boy.png",sha256:hash}});
 const girl=mk("character","girl","2".repeat(64)), coat=mk("wardrobe","boy","3".repeat(64),{variant:{outfit:"navy"}}),
  roof=mk("scene","roof","4".repeat(64),{required_by:[8]}), coast=mk("scene","coast","5".repeat(64),{required_by:[1]}),
  phone=mk("prop","phone","6".repeat(64));
 const oldPath="output/asset_tasks/"+boy.task_id+"/"+hash+"/attempts/"+"c".repeat(32)+"/candidate.png";
 const rows=[phone,roof,girl,coat,boy,coast], orderFixture={
  project:{production:{asset_tasks:{requirements:[boy,girl,coat,coast,roof,phone]}}},
  asset_tasks:{tasks:rows},
  media:[{path:oldPath,kind:"image"},{path:"refs/boy.png",kind:"image"},{path:"audio/foo.wav",kind:"audio"}],
  candidates:[{type:"asset",task_id:boy.task_id,path:oldPath,sha256:oldHash,status:"promoted"}]};
 assert.deepEqual(orderedAssets(orderFixture).map(x=>x.task_id),[boy,girl,coat,coast,roof,phone].map(x=>x.task_id));
 assert.equal(assetName(coat,orderFixture),"boy · navy");
 assert.equal(assetName({...coat,label:"Costume B"},orderFixture),"Costume B · navy","authored labels override generic id");
 assert.deepEqual(orderedShots([{shot_id:10},{shot_id:2},{shot_id:1}]).map(x=>x.shot_id),[1,2,10]);
 assert.deepEqual(orderedMedia(orderFixture).map(x=>x.scope),["registered","other","historical"]);
 assert.equal(assetMediaState(boy,{path:"refs/boy.png",sha256:oldHash},"refs/boy.png"),"historical","hash mismatch cannot be promoted by UI");
 const mediaRows=["frame","retired","video"].map(path=>({path,kind:path==="video"?"video":"image"}));
 const shotMedia={media:mediaRows,production:{plan_id:hash,evidence:{facts:{plan_id:hash,shots:[
   {shot_id:1,route:{director_source:{path:"frame",sha256:oldHash}}}
 ]}}},candidates:mediaRows.map(({path,kind})=>({type:"production",stage:kind,path,shot_id:1,sha256:oldHash,
   plan_id:kind==="image"?oldHash:hash,status:kind==="image"?"stale":"needs_human_qc"}))};
 assert.deepEqual(orderedMedia(shotMedia).map(row=>[row.item.path,row.scope]),
   [["video","current"],["frame","bound"],["retired","historical"]]);
 shotMedia.production.evidence.facts.plan_id=oldHash;
 assert.equal(orderedMedia(shotMedia).find(row=>row.item.path==="frame").scope,"historical");
 assert.deepEqual(orderedAssets({...orderFixture,project:{}}).filter(x=>x.kind==="scene").map(x=>x.asset_id),["coast","roof"],"fallback uses first actual shot");
 assert.equal(rows[0],phone,"sorting never mutates source array");
 assert.equal(posted,0);
 // Manual refresh must still run a real full read if a conditional-only
 // observation is currently waiting, and repeated clicks must coalesce.
 delayCheck=true;document.hidden=true;document.emit("visibilitychange");document.hidden=false;document.emit("visibilitychange");
 await waitUntil(()=>pendingChecks.length===1);const conditionalStart=projectReads;
 // Register an older SSE waiter before manual refresh. Its own conditional
 // request must not silently supersede the explicitly requested fresh read.
 streams.at(-1).emit("change",{data:JSON.stringify({observation_revision:"older-conditional-event"})});
 await pause(380);
 document.getElementById("refresh").click();document.getElementById("refresh").click();
 await pause(30);assert.equal(projectReads,conditionalStart,"wait for conditional request without concurrent full");
 delayCheck=false;pendingChecks.shift()();await waitUntil(()=>projectReads===conditionalStart+1);
 await pause(40);assert.equal(projectReads,conditionalStart+1,"one forced full after conditional, not multiple");
 // Switching projects must discard a queued manual refresh and a late full
 // response from the old project, even when the server ignores abort.
 const newSummary=document.getElementById("project-summary");
 const openNew=name=>document.getElementById("project-list").querySelectorAll("button").find(x=>x.textContent.includes(name)).click();
 delayCheck=true;document.hidden=true;document.emit("visibilitychange");document.hidden=false;document.emit("visibilitychange");
 await waitUntil(()=>pendingChecks.length===1);
 document.getElementById("refresh").click();const switching=projectReads;
 openNew("Synthetic A");await waitUntil(()=>newSummary.textContent.includes("Synthetic A")&&projectReads===switching+1);
 delayCheck=false;pendingChecks.shift()();await pause(40);
 assert.equal(projectReads,switching+1,"queued fresh from prior project was discarded");
 assert.match(newSummary.textContent,/Synthetic A/);
 delaySnapshot=true;document.getElementById("refresh").click();await waitUntil(()=>pendingSnapshots.length===1);
 openNew("Synthetic B");await waitUntil(()=>pendingSnapshots.length===2);
 const oldResponse=pendingSnapshots.shift(),newResponse=pendingSnapshots.shift();
 delaySnapshot=false;newResponse();await waitUntil(()=>document.getElementById("view-content").textContent.includes("Second image"));
 oldResponse();await pause(40);assert.match(newSummary.textContent,/Synthetic B/);
 const tabHost=document.getElementById("view-content"),seen=tabHost.children[0];
 const checksBeforeLast=checks;
 document.hidden=true;document.emit("visibilitychange");
 assert.equal(streams.at(-1).closed,true);
 document.hidden=false;document.emit("visibilitychange");
 await pause(30);
 assert.equal(checks,checksBeforeLast+1);
 assert.equal(tabHost.children[0],seen,"unchanged observation keeps existing view");
 // Every resource retry remains exact and only refreshes the current media.
 const {media}=await import(pathToFileURL(join(temp,"studio-dom.js")));
 const holder=new NodeMock("section");const item={path:"refs/exact.png",kind:"image",version:"3",sha256:hash};
 const original=media(mv,item);holder.append(original);const url=original.getAttribute("src");original.emit("error");
 const retry=holder.querySelectorAll("button")[0];assert.ok(retry);retry.click();
 assert.equal(holder.querySelectorAll("img")[0].getAttribute("src"),url,"preview retry preserves project/path/version/SHA");
 const {captureViewport,restoreViewport}=await import(pathToFileURL(join(temp,"studio-view-state.js")));
 const oldDetails=new NodeMock("details");oldDetails.setAttribute("data-view-key","asset-history");oldDetails.open=true;
 oldDetails.append(new NodeMock("summary","History 100"));const oldCard=new NodeMock("article");oldCard.setAttribute("data-view-key","history-card");oldCard.getBoundingClientRect=()=>({top:10,bottom:120});oldDetails.append(oldCard);
 const oldHost=new NodeMock("section");oldHost.append(oldDetails);globalThis.scrollY=200;const saved=captureViewport(oldHost);
 const newHost=new NodeMock("section"),newDetails=new NodeMock("details");newDetails.setAttribute("data-view-key","asset-history");newDetails.append(new NodeMock("summary","History 101"));newHost.append(newDetails);
 newDetails.restoreContents=()=>{if(newDetails.querySelectorAll("article").length)return;const card=new NodeMock("article");card.setAttribute("data-view-key","history-card");card.getBoundingClientRect=()=>({top:90,bottom:200});newDetails.append(card);};
 restoreViewport(newHost,saved);assert.equal(newDetails.open,true,"count change does not close historical details");assert.equal(globalThis.scrollY,280,"history loads synchronously before anchor restoration");
 delayProjects=true;document.getElementById("refresh").click();await waitUntil(()=>pendingProjects.length===1);
 document.getElementById("refresh").click();await pause(30);assert.equal(pendingProjects.length,1,"project list refresh single flight");
 delayProjects=false;pendingProjects.shift()(response({projects}));await pause(40);
 const oldTimeout=globalThis.setTimeout;timeoutProjects=true;
 globalThis.setTimeout=(fn,ms,...args)=>oldTimeout(fn,ms===12000?25:ms,...args);
 try {
   document.getElementById("refresh").click();await waitUntil(()=>document.getElementById("notice").textContent.includes("读取超时"));
   assert.match(document.getElementById("project-list").textContent,/Synthetic B/,"list timeout preserves previous project tree");
 } finally {timeoutProjects=false;globalThis.setTimeout=oldTimeout;}
 document.getElementById("refresh").click();await waitUntil(()=>!document.getElementById("notice").textContent.includes("读取超时"));
 const many=Array.from({length:108},(_,i)=>({path:`output/fixture-${i}.png`,kind:"image",name:`Fixture ${i}`,version:"1",size:10}));
 Object.assign(second,{revision:"d".repeat(64),observation_revision:"large-observation",media_revision:"large-media",state_revision:"large-state",shots:Array.from({length:36},(_,i)=>({shot_id:i+1,duration:4})),media:many,candidates:many.slice(0,100).map((item,i)=>({...item,id:`take-${i}`,type:"production",stage:"image",shot_id:1+i%36,plan_id:hash,sha256:hash,status:"needs_human_qc"})),production:{plan_id:hash},counts:{shots:36,media:108,candidates:100}});
 streams.at(-1).emit("change",{data:JSON.stringify({observation_revision:second.observation_revision})});
 await waitUntil(()=>tabHost.querySelectorAll("img").length===36,"large 36-shot/108-media/100-candidate fixture is limited to one visible page");
 const more=tabHost.querySelectorAll("button").find(x=>x.textContent.includes("显示更多"));assert.ok(more);more.click();assert.equal(tabHost.querySelectorAll("img").length,72);

 console.log("F5 project/stage and scroll/details restore; assets declaration/first-shot stable ordering, historical pin and numeric shots");
} finally {await rm(temp,{recursive:true,force:true});}
