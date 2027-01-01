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
const id = "comic/合成项目/A01";
const r1 = "1".repeat(64), r2 = "2".repeat(64), r3 = "3".repeat(64), r4 = "4".repeat(64), r5 = "5".repeat(64);
const sha = "a".repeat(64), sha2 = "b".repeat(64), planId = "c".repeat(64), context = "d".repeat(24);
const storyboardId = "0".repeat(64);
const taskId = "e".repeat(64), attempt = "f".repeat(32), assetApproval = "f".repeat(64);
const path = "output/review/quality/video/001/live/asset.mp4";
const shot = n => ({shot_id:n, keyframe_t2i_prompt:`原稿 ${n}`, h3_motion_prompt:`动作 ${n}`, duration:1.25});
const pendingAsset = {type:"asset", id:"9".repeat(32), attempt_id:"9".repeat(32), task_id:taskId, status:"needs_review", asset_id:"合成素材", path:`output/asset_tasks/${taskId}/${sha}/attempts/${"9".repeat(32)}/candidate.png`, sha256:sha2};
const asset = {type:"asset", id:attempt, attempt_id:attempt, task_id:taskId, status:"approved",
  asset_id:"合成素材", approval_id:assetApproval, path:"output/asset_tasks/demo.png", sha256:sha2};
let snapshot = {
  revision:r1, state_revision:r1, kind:"comic", title:"脚本 <img src=x>", project:{quality:{enabled:true,storyboard_review:true}, music:{lyrics:"测试歌词"}, screenplay:{title:"第一集剧本", notes:"**原台本说明**", shots:[{number:1,time:"0–4",description:"首镜台词"}]}},
  shots:[shot(1),shot(2)], counts:{shots:2,media:1,candidates:3},
  media:[{path:"keyframes/外部?#.png", name:"测试图片", kind:"image", size:12},
    {path:"keyframes/next.png", name:"另一镜", kind:"image", size:13},
    {path:"audio/test.wav", name:"测试音频", kind:"audio", size:45},
    {path:`output/asset_tasks/${taskId}/${sha}/attempts/${attempt}/candidate.png`, name:"candidate.png", kind:"image", size:66},
    {path:pendingAsset.path, name:"candidate.png", kind:"image", size:66},
    {path:asset.path, name:"candidate.png", kind:"image", size:66}],
  production:{plan_id:planId, status:"needs_review", approval_status:"review_required", shots:[]},
  storyboard:{status:"available",formal_status:"not_generated",can_review:false,blocked_reasons:["缺少可信镜头时长"], timeline:{audio:"audio/test.wav",shots:[{shot_id:1,start:0,end:1.25,image:"keyframes/外部?#.png"},
    {shot_id:2,start:1.25,end:2.5,image:"keyframes/next.png"}]}},
  quality:{enabled:true, editable:true, reference:{kind:"image",path:"refs/pinned.png",sha256:sha2,status:"awaiting_approval",needs_approval:true}, stages:[{stage:"video",shot_id:1,status:"needs_review",request_attempt:3}]},
  asset_tasks:{tasks:[{task_id:taskId, asset_id:"合成素材",kind:"character",status:"pending",variant:{view:"front"},editable_prompt:"素材原稿"}]},
  candidates:[
    {type:"quality", id:"a-take", status:"needs_review", stage:"video", shot_id:1, path, sha256:sha,
      context, request_attempt:3, candidate_attempt:3, selectable:true},
    {type:"quality", id:"b-take", status:"history", stage:"video", shot_id:1,
      path:"output/review/quality/video/001/old/asset.mp4", sha256:sha2, context, request_attempt:3, candidate_attempt:2},
    asset,pendingAsset,
  ],
};
const posted = [];
const respond = (json, status = 200) => ({status, ok:status < 400, json:async () => structuredClone(json)});
globalThis.fetch = async (url, config) => {
  const request = new URL(url, "http://localhost");
  const target = request.pathname;
  if (!["GET","HEAD"].includes(config?.method ?? "GET")) {
    posted.push(target);
    throw Error("Unexpected mutation");
  }
  if (target === "/api/projects") return respond({projects:[
    {id, title:snapshot.title, kind:"comic", revision:snapshot.revision, status:"ready"},
    {id:"mv/另一个", title:"另一个", kind:"mv", revision:r1, status:"ready"},
    {id:"short/云海",title:"云海",kind:"mv",category:"short",revision:r1,status:"ready"},
  ]});
  if (target === "/api/project") {
    if(request.searchParams.get("project")==="short/云海"){
      const file=(name,kind)=>({path:"output/delivery/preview-"+name,name,kind,sha256:sha});
      return respond({...snapshot,kind:"mv",category:"short",id:"short/云海",title:"云海",project:{music:{}},asset_tasks:{tasks:[]},
        delivery:{preview_status:"verified",preview:{verified:true,frames:96,fps:24,size:[1080,1920],
          video:file("film.mp4","video"),covers:[file("cover.png","image")],audio:file("audio.flac","audio"),
          shots:[1,2].map(i=>({shot_id:i,start_frame:(i-1)*48,end_frame:i*48,
            still:file(i+".png","image"),video:file(i+".mp4","video")}))}}});
    }
    if (request.searchParams.get("project") === "mv/另一个") return respond({...snapshot,kind:"mv",id:"mv/另一个",project:{music:{lyrics:"星光"}}});
    assert.equal(request.searchParams.get("project"), id);
    return respond(snapshot);
  }
  if (target === "/api/monitor") return respond({status:"online", queue:{pending:0,running:null}, progress:{reason:"进度未提供"}});
  if (target === "/api/next") return respond({next_actions:[]});
  if (target === "/api/jobs" && config.method !== "POST") return respond({jobs:[
    {type:"production_render", state:"running", job_id:attempt, progress:{status:"queued",queue_position:2}},
  ]});
  throw Error(`Unexpected GET ${target}`);
};

if (process.argv.includes("--legacy-operator-query")) globalThis.location={search:"?mode=operator"};
const temp = await mkdtemp(join(tmpdir(), "studio-dom-"));
try {
  await cp(new URL("../../src/ai_studio/web/static", import.meta.url), temp, {recursive:true});
  await writeFile(join(temp, "package.json"), '{"type":"module"}');
  await import(pathToFileURL(join(temp, "app.js")));
  const {media} = await import(pathToFileURL(join(temp, "studio-dom.js")));
  const artifact = {path:"layers/candidate.mkv", sha256:"a".repeat(64), kind:"video"};
  const preview = {path:"layers/preview.mp4", sha256:"b".repeat(64), kind:"video"};
  const player = media("comic", {...artifact, layer:{artifact, preview}});
  const playback = new URL(player.getAttribute("src"), "http://localhost");
  assert.equal(playback.searchParams.get("path"), preview.path);
  assert.equal(playback.searchParams.get("sha256"), preview.sha256);
  assert.equal(artifact.path, "layers/candidate.mkv");
  const {currentProductionTake} = await import(pathToFileURL(join(temp, "studio-order.js")));
  const parent = "a".repeat(32), take = "b".repeat(32);
  const card = {attempt_id:take, layer:{parent_attempt_id:parent, plan_id:"active"},
    latest_attempt:{status:"rendered", attempt_id:parent, plan_id:"active"}};
  assert.equal(currentProductionTake(card,"active"), take);
  assert.equal(currentProductionTake({...card,layer_status:"invalid_or_unchecked"},"active"), null);
  assert.equal(currentProductionTake(card,"other"), null);
  const tree = document.getElementById("project-list");
  await waitUntil(() => tree.children.length === 3);
  const projectGroup = key => tree.querySelectorAll("button[data-project-group]").find(node => node.dataset.projectGroup === key || node.getAttribute("data-project-group") === key);
  const projectPanel = key => document.getElementById(projectGroup(key).getAttribute("aria-controls"));
  assert.ok(projectGroup("mv") && projectGroup("comic"), "MV and comic group nodes exist");
  assert.match(projectPanel("mv").textContent, /另一个/);
  assert.match(projectPanel("comic").textContent, /脚本/);
  assert.equal(projectPanel("mv").querySelectorAll("button").length, 1);
  assert.equal(projectPanel("comic").querySelectorAll("button").length, 2);
  const seriesKey = "comic/合成项目";
  assert.ok(projectGroup(seriesKey));
  assert.match(projectGroup(seriesKey).textContent, /合成项目/);
  assert.match(projectPanel(seriesKey).textContent, /脚本/);
  projectGroup(seriesKey).click();
  assert.equal(projectPanel(seriesKey).hidden, true);
  projectGroup("comic").click();
  assert.equal(projectGroup("comic").getAttribute("aria-expanded"), "false");
  assert.equal(projectPanel("comic").hidden, true);
  const projectFilter = document.getElementById("project-filter");
  projectFilter.value = "合成项目"; projectFilter.emit("input");
  assert.equal(projectGroup("comic").getAttribute("aria-expanded"), "true");
  assert.equal(projectPanel("comic").hidden, false);
  assert.equal(projectPanel(seriesKey).hidden, false);
  assert.equal(projectPanel("mv").querySelectorAll("button").length, 0);
  projectFilter.value = ""; projectFilter.emit("input");
  assert.equal(projectGroup("comic").getAttribute("aria-expanded"), "false");
  projectGroup("comic").click();
  assert.equal(projectPanel(seriesKey).hidden, true);
  projectGroup(seriesKey).click();
  button("漫脚本 <img src=x>漫剧 · 单集就绪", tree).click();
  await waitUntil(() => host.textContent.includes("第一集剧本"));
  assert.match(host.textContent, /首镜台词/);
  assert.match(host.textContent, /原台本说明/);
  assert.ok(!host.textContent.includes("**"));
  assert.deepEqual(nav.querySelectorAll("button[data-stage]").map(node => node.dataset.view), ["script","media","dialogue","shots","stills","video","delivery","post"]);
  assert.match(nav.textContent,/制作时间线/);
  assert.match(nav.textContent,/当前生产状态：剧本 · 待确认/);
  const scriptNode = nav.querySelectorAll("button[data-stage]").find(node=>node.dataset.view==="script");
  assert.equal(scriptNode.getAttribute("aria-current"),"page");
  assert.match(scriptNode.textContent,/待确认/);
  {
    assert.match(nav.textContent,/剧本确认尚未记录/);
    assert.match(nav.textContent,/候选对比/);
    assert.doesNotMatch(nav.textContent,/集中审核|建议下一步/);
    assert.match(scriptNode.getAttribute("title"),/剧本确认尚未记录/);
    assert.doesNotMatch(host.textContent,/向导演 Agent 明确确认/);
    for (const view of ["script","media","dialogue","shots","stills","video","delivery","post","candidates","monitor"]) {
      tab(view);
      assert.ok(host.textContent.length > 0, view);
      assert.doesNotMatch(host.textContent,/支持本页审核|可直接审核|本页直接审核|请与导演 Agent 核对|集中审核页|按上方模型生成|在生产监控初始化导演台后|暂无可以操作的正式镜头/,view);
      assert.equal(host.querySelectorAll("form").length,0,view);
      assert.equal(host.querySelectorAll("textarea").length,0,view);
      assert.equal(host.querySelectorAll("input").length,0,view);
      for (const item of host.querySelectorAll("button"))
        assert.doesNotMatch(item.textContent,/批准|审核|晋升|生成|保存|提交|恢复|回退|编辑|锁定|初始化|复核并选中/,view);
    }
    tab("shots"); assert.match(host.textContent,/原稿 1/);
    tab("media"); assert.ok(host.querySelectorAll("img").length); assert.ok(host.querySelectorAll("audio").length);
    button("放大预览").click(); assert.equal(dialog.open,true); button("关闭",dialog).click();
    const history=host.querySelectorAll("details").find(node=>node.getAttribute("data-view-key")==="asset-history");
    assert.ok(history);assert.equal(history.querySelectorAll("img").length,0,"history does not preload");
    history.restoreContents();assert.ok(history.querySelectorAll("img").length,"historical evidence remains accessible");
    button("放大预览",history).click();assert.equal(dialog.open,true);button("关闭",dialog).click();
    tab("candidates");assert.ok(host.querySelectorAll("select").length>=1,"default current group independently navigable");
    assert.match(host.textContent,/已选与当前（1）/);
    button("历史候选（3）").click();assert.ok(host.querySelectorAll("select").length>=1,"historical groups explicitly viewable");
    button("全部对比（4）").click();assert.ok(host.querySelectorAll("select").length>=3,"explicit comparison still supports A/B selectors");
    button("更新监控", (tab("monitor"),host)).click();
    await pause(50); assert.equal(posted.length,0);
    assert.doesNotMatch(host.textContent,/本站发起的项目任务/);
    assert.match(host.textContent,/导演 Agent 原作业/);
    assert.match(host.textContent,/ComfyUI 全局队列/);
    console.log("default viewer DOM: every comic stage, prompts, media, comparison, refresh, no POST");
  }
  projectPanel("mv").querySelectorAll("button")[0].click();
  await waitUntil(() => nav.querySelectorAll("button[data-stage]").some(item=>item.dataset.view==="music"));
  for (const view of ["concept","music","media","shots","stills","video","delivery","post","candidates","monitor"]) {
    tab(view);
    assert.ok(host.textContent.length, view);
    for (const tag of ["form","textarea","input"]) assert.equal(host.querySelectorAll(tag).length,0,view);
    for (const item of host.querySelectorAll("button"))
      assert.doesNotMatch(item.textContent,/批准|审核|晋升|生成|保存|提交|恢复|回退|编辑|锁定|初始化/,view);
  }
  assert.equal(posted.length,0);
  await waitUntil(()=>host.textContent.includes("ComfyUI 全局队列"));
  assert.doesNotMatch(host.textContent,/本站发起的项目任务/);
  assert.match(host.textContent,/导演 Agent 原作业/);
  console.log("MV viewer DOM: no editing or submissions");
  assert.doesNotMatch(projectPanel("mv").textContent,/云海/);
  projectPanel("short").querySelectorAll("button")[0].click();
  await waitUntil(()=>host.textContent.includes("镜头导航"));
  assert.match(nav.textContent,/小短片制作时间线/);
  assert.doesNotMatch(nav.textContent,/创意与歌词|待选曲/);
  assert.deepEqual(nav.querySelectorAll("button[data-stage]").map(n=>n.dataset.view),
    ["concept","music","shots","stills","video","delivery","post"]);
  host.querySelectorAll("button")[1].click();
  assert.equal(host.querySelectorAll("video")[0].currentTime,2);
  tab("stills");assert.equal(host.querySelectorAll("img").length,2);
  tab("video");assert.equal(host.querySelectorAll("video").length,2);
  tab("post");assert.match(host.textContent,/cover.png/);
  tab("film-toggle");assert.match(nav.textContent,/返回小短片/);
  tab("film-toggle");assert.match(host.textContent,/镜头导航/);
  assert.equal(posted.length,0);
} finally {
  await rm(temp, {recursive:true, force:true});
}
