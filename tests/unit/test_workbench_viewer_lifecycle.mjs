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
let first=fixture("comic","Synthetic A",[
 {path:"audio/foo.wav",name:"Foo",kind:"audio",size:20,version:"1"},
 {path:"audio/bar.wav",name:"Bar",kind:"audio",size:20,version:"1"}
]);
const second=fixture("mv","Synthetic B",[{path:"refs/still.png",name:"Second image",kind:"image",size:10,version:"1"}]);
let projects=[{id,title:first.title,kind:"comic",status:"ready"},{id:mv,title:second.title,kind:"mv",status:"ready"}];
let failed=false, delayedJobs=[], delayJobs=false, posted=0;
const response=(json,status=200)=>({ok:status <400,status,json:async()=>structuredClone(json)});
globalThis.fetch=async(url,config)=>{
 const request=new URL(url,"http://localhost");
 if(config.method==="POST"){posted++; throw Error("unexpected write");}
 switch(request.pathname){
 case "/api/projects": return response({projects});
 case "/api/project": return failed ? response({error:"synthetic failure"},500) : response(request.searchParams.get("project")===id?first:second);
 case "/api/monitor": return response({status:"online",queue:{pending:0,running:null}});
 case "/api/jobs": return delayJobs ? new Promise(resolve=>delayedJobs.push(resolve)) : response({jobs:[]});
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
 open("Synthetic A"); await waitUntil(()=>host.textContent.includes("Synthetic script"));
 tab("media"); const audio=host.querySelectorAll("audio");
 assert.equal(audio.length,2); audio[0].currentTime=1.25;audio[0].paused=false; audio[1].currentTime=.5;audio[1].paused=true;
 const rail=()=>nav.querySelectorAll("ol").find(node=>node.className==="production-rail"||node.getAttribute("class")==="production-rail");
 rail().scrollLeft=150;
 streams[0].emit("open");
 first={...first,media_revision:"media-2",observation_revision:"observation-2",
 media:[...first.media,{path:"refs/new.png",name:"Unrelated new image",kind:"image",version:"1",size:20}]};
 streams[0].emit("change",{data:JSON.stringify({observation_revision:first.observation_revision})});
 await waitUntil(()=>host.textContent.includes("Unrelated new image"));
 const after=host.querySelectorAll("audio"); assert.equal(after[0].currentTime,1.25);assert.equal(after[0].playCalls,1);
 assert.equal(after[1].currentTime,.5);assert.equal(after[1].playCalls,undefined);
 first={...first,media_revision:"media-3",observation_revision:"observation-3",
 media:first.media.map(row=>row.name==="Foo"?{...row,version:"2"}:row)};
 streams[0].emit("change",{data:JSON.stringify({observation_revision:first.observation_revision})});
 await waitUntil(()=>host.querySelectorAll("audio")[0].getAttribute("src").includes("v=2"));
 assert.equal(host.querySelectorAll("audio")[0].currentTime,undefined);
 assert.equal(host.querySelectorAll("audio")[0].playCalls,undefined);
 assert.equal(host.querySelectorAll("audio")[1].currentTime,.5);
 tab("candidates"); assert.equal(rail().scrollLeft,150);
 tab("media"); button("音频").click();
 open("Synthetic B"); await waitUntil(()=>summary.textContent.includes("Synthetic B") && host.textContent.length>0);
 tab("media"); await waitUntil(()=>host.textContent.includes("Second image")); assert.equal(host.querySelectorAll("img").length,1);
 tab("monitor");
 await pause(30);
 delayJobs=true;
 document.getElementById("refresh").click(); await waitUntil(()=>delayedJobs.length===1);
 document.getElementById("refresh").click(); await waitUntil(()=>delayedJobs.length===2);
 delayedJobs[1](response({jobs:[{type:"latest-marker",job_id:"newer",state:"running"}]}));
 await waitUntil(()=>host.textContent.includes("latest-marker"));
 delayedJobs[0](response({jobs:[{type:"obsolete-marker",job_id:"older",state:"succeeded"}]}));
 await pause(30); assert.match(host.textContent,/latest-marker/); assert.doesNotMatch(host.textContent,/obsolete-marker/);
 delayJobs=false;
 failed=true; document.getElementById("refresh").click();
 await waitUntil(()=>summary.textContent.includes("上次缓存"));
 assert.match(document.getElementById("connection").textContent,/受阻/);
 streams.at(-1).emit("open"); assert.match(document.getElementById("connection").textContent,/受阻/);
 failed=false; document.getElementById("refresh").click();
 await waitUntil(()=>!summary.textContent.includes("上次缓存"));
 projects=[]; document.getElementById("refresh").click();
 await waitUntil(()=>summary.textContent.includes("选择一个项目查看进度"));
 assert.equal(host.children.length,0);assert.equal(nav.hidden,true);assert.equal(streams.at(-1).closed,true);
 assert.doesNotMatch(summary.textContent,/审核与制作/);assert.equal(posted,0);
 console.log("viewer lifecycle: unchanged playing+paused sources, rail, project filter, stale data, removal");
} finally {await rm(temp,{recursive:true,force:true});}
