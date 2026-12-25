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
for (const view of ["media","shots","candidates","monitor"]) {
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
function tab(view) {nav.emit("click", {target:nav.children.find(node => node.dataset.view === view)});}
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
const asset = {type:"asset", id:attempt, attempt_id:attempt, task_id:taskId, status:"approved",
  asset_id:"合成素材", approval_id:assetApproval, path:"output/asset_tasks/demo.png", sha256:sha2};
let snapshot = {
  revision:r1, state_revision:r1, kind:"comic", title:"脚本 <img src=x>", project:{quality:{enabled:true,storyboard_review:true}, music:{lyrics:"测试歌词"}},
  shots:[shot(1),shot(2)], counts:{shots:2,media:1,candidates:3},
  media:[{path:"keyframes/外部?#.png", name:"测试图片", kind:"image", size:12},
    {path:"keyframes/next.png", name:"另一镜", kind:"image", size:13},
    {path:"audio/test.wav", name:"测试音频", kind:"audio", size:45}],
  production:{plan_id:planId, status:"needs_review", approval_status:"review_required", shots:[]},
  storyboard:{status:"available",formal_status:"not_generated",can_review:false,blocked_reasons:["缺少可信镜头时长"], timeline:{audio:"audio/test.wav",shots:[{shot_id:1,start:0,end:1.25,image:"keyframes/外部?#.png"},
    {shot_id:2,start:1.25,end:2.5,image:"keyframes/next.png"}]}},
  quality:{enabled:true, editable:true, reference:{kind:"image",path:"refs/pinned.png",sha256:sha2,status:"awaiting_approval",needs_approval:true}, stages:[{stage:"video",shot_id:1,status:"needs_review",request_attempt:3}]},
  asset_tasks:{tasks:[{task_id:taskId, asset_id:"合成素材",editable_prompt:"素材原稿"}]},
  candidates:[
    {type:"quality", id:"a-take", status:"needs_review", stage:"video", shot_id:1, path, sha256:sha,
      context, request_attempt:3, candidate_attempt:3, selectable:true},
    {type:"quality", id:"b-take", status:"history", stage:"video", shot_id:1,
      path:"output/review/quality/video/001/old/asset.mp4", sha256:sha2, context, request_attempt:3, candidate_attempt:2},
    asset,
  ],
};
const posted = [];
let conflict = false;
let uncertainWrite = false;
const respond = (json, status = 200) => ({status, ok:status < 400, json:async () => structuredClone(json)});
globalThis.fetch = async (url, config) => {
  const request = new URL(url, "http://localhost");
  const target = request.pathname;
  if (target === "/api/projects") return respond({projects:[
    {id, title:snapshot.title, kind:"comic", revision:snapshot.revision, status:"ready"},
    {id:"mv/另一个", title:"另一个", kind:"mv", revision:r1, status:"ready"},
  ]});
  if (target === "/api/session") return respond({token:"mock-token"});
  if (target === "/api/project") {
    assert.equal(request.searchParams.get("project"), id);
    return respond(snapshot);
  }
  if (target === "/api/monitor") return respond({status:"online", queue:{pending:0,running:null}, progress:{reason:"进度未提供"}});
  if (target === "/api/next") return respond({next_actions:[]});
  if (target === "/api/jobs" && config.method !== "POST") return respond({jobs:[
    {type:"production_render", state:"running", job_id:attempt, progress:{status:"queued",queue_position:2}},
  ]});
  if (config.method !== "POST") throw Error(`Unexpected GET ${target}`);
  assert.equal(request.searchParams.get("project"), id);
  assert.equal(config.headers["X-Studio-Token"], "mock-token");
  const data = JSON.parse(config.body);
  posted.push(data);
  if (conflict && data.type === "edit_shot") {
    snapshot = {...snapshot, revision:r4, state_revision:r4};
    conflict = false;
    return respond({error:"模拟其他窗口修改"}, 409);
  }
  if (uncertainWrite && data.type === "edit_shot") {
    uncertainWrite = false;
    snapshot = {...snapshot, revision:r5, state_revision:r5,
      shots:snapshot.shots.map(shot => shot.shot_id === data.shot_id ? {...shot,...data.fields} : shot)};
    return respond({error:"已写入但无法核验当前文件"}, 409);
  }
  assert.equal(data.revision, snapshot.revision);
  if (data.type === "edit_shot") snapshot = {...snapshot, revision:r3, state_revision:r3,
    shots:snapshot.shots.map(shot => shot.shot_id === data.shot_id ? {...shot,...data.fields} : shot)};
  if (data.type === "storyboard_review") {
    const evidence = {complete:true,media:[{path:"output/review/storyboards/proof.png",sha256:sha2,kind:"image",name:"冻结首帧"}],
      facts:{review_id:storyboardId}};
    snapshot = {...snapshot,state_revision:r3,storyboard:{...snapshot.storyboard,status:"awaiting_approval",
      formal_status:"awaiting_approval",review_id:storyboardId,evidence}};
    return respond({revision:snapshot.revision,status:"needs_review",review_id:storyboardId,evidence});
  }
  if (data.type === "storyboard_approve") snapshot = {...snapshot,state_revision:r2,
    storyboard:{...snapshot.storyboard,status:"approved",formal_status:"approved"}};
  if (data.type === "production_review") return respond({revision:snapshot.revision, evidence:{
    media:[{path:"keyframes/proof.png",sha256:sha,kind:"image",name:"冻结参考"}],
    facts:{plan_id:planId, source_media_count:1},
  }});
  if (data.type === "production_approve") snapshot = {...snapshot, state_revision:r1,
    production:{...snapshot.production, approval_status:"approved", shots:[
      {shot_id:1,status:"ready",recoverable:true, latest_attempt:{status:"submitted",attempt_id:attempt}},
    ]}};
  if (data.type === "asset_promote" && !data.apply) return respond({revision:snapshot.revision, registry_entry:{asset_id:"合成素材", reference:{path:asset.path, sha256:asset.sha256}}});
  if (target === "/api/jobs") return respond({job_id:attempt, state:"running"}, 202);
  return respond({revision:snapshot.revision, status:"ok"});
};

const temp = await mkdtemp(join(tmpdir(), "studio-dom-"));
try {
  await cp(new URL("../../src/ai_studio/web/static", import.meta.url), temp, {recursive:true});
  await writeFile(join(temp, "package.json"), '{"type":"module"}');
  await import(pathToFileURL(join(temp, "app.js")));
  const tree = document.getElementById("project-list");
  await waitUntil(() => tree.children.length === 2);
  const projectGroup = key => tree.querySelectorAll("button[data-project-group]").find(node => node.dataset.projectGroup === key || node.getAttribute("data-project-group") === key);
  const projectPanel = key => document.getElementById(projectGroup(key).getAttribute("aria-controls"));
  assert.ok(projectGroup("mv") && projectGroup("comic"), "MV and comic group nodes exist");
  assert.match(projectPanel("mv").textContent, /另一个/);
  assert.match(projectPanel("comic").textContent, /脚本/);
  assert.equal(projectPanel("mv").querySelectorAll("button").length, 1);
  assert.equal(projectPanel("comic").querySelectorAll("button").length, 1);
  projectGroup("comic").click();
  assert.equal(projectGroup("comic").getAttribute("aria-expanded"), "false");
  assert.equal(projectPanel("comic").hidden, true);
  const projectFilter = document.getElementById("project-filter");
  projectFilter.value = "合成项目"; projectFilter.emit("input");
  assert.equal(projectGroup("comic").getAttribute("aria-expanded"), "true");
  assert.equal(projectPanel("comic").hidden, false);
  assert.equal(projectPanel("mv").querySelectorAll("button").length, 0);
  projectFilter.value = ""; projectFilter.emit("input");
  assert.equal(projectGroup("comic").getAttribute("aria-expanded"), "false");
  projectGroup("comic").click();
  button("漫脚本 <img src=x>漫剧 · 单集就绪", tree).click();
  await waitUntil(() => host.textContent.includes("测试歌词"));
  assert.equal(projectPanel("comic").querySelectorAll("button")[0].getAttribute("aria-current"), "page");
  assert.match(host.textContent, /00:01.25/);
  const summary = document.getElementById("project-summary");
  assert.equal(summary.querySelectorAll("img").length, 0);
  const metrics = summary.querySelectorAll("div[data-metric]");
  assert.deepEqual(metrics.map(node => [node.getAttribute("data-metric"), node.textContent]),
    [["shots","2镜头"],["media","1素材"],["candidates","3候选"]]);
  const mediaUrl = new URL(host.querySelectorAll("img")[0].getAttribute("src"), "http://localhost");
  assert.equal(mediaUrl.pathname, "/api/media");
  assert.equal(mediaUrl.searchParams.get("path"), "keyframes/外部?#.png");
  const timelinePlayer = host.querySelectorAll("audio").at(-1);
  timelinePlayer.duration = 2.5;
  button("镜头 02").click();
  assert.equal(timelinePlayer.currentTime, 1.25);
  const storyboardFrame = host.querySelectorAll("img").at(-1);
  assert.equal(new URL(storyboardFrame.getAttribute("src"), "http://localhost").searchParams.get("path"), "keyframes/next.png");

  streams[0].emit("open");
  snapshot = {...snapshot, media_revision:"media-v2", observation_revision:"observation-v2",
    media:[{...snapshot.media[0], version:"replacement"}, ...snapshot.media.slice(1),
      {path:"refs/angle.png",name:"刚新增的参考",kind:"image",size:80}]};
  streams[0].emit("change", {data:JSON.stringify({state_revision:r1, observation_revision:"observation-v2"})});
  await waitUntil(() => host.textContent.includes("刚新增的参考"));
  assert.equal(new URL(host.querySelectorAll("img")[0].getAttribute("src"), "http://localhost").searchParams.get("v"), "replacement");

  tab("shots");
  const input = field("keyframe_t2i_prompt");
  input.value = "只改当前镜头";
  input.emit("input");
  streams[0].emit("open");
  snapshot = {...snapshot, revision:r2, state_revision:r2, shots:[{...shot(1), duration:2}, shot(2)]};
  streams[0].emit("change", {data:JSON.stringify({state_revision:r2})});
  await waitUntil(() => host.textContent.includes("草稿仍保留"));
  assert.equal(field("keyframe_t2i_prompt").value, "只改当前镜头");
  assert.equal(button("保存当前项").disabled, true);
  button("以当前版本为基准保留我的修改").click();
  assert.equal(field("duration").value, "2");
  host.querySelectorAll("form")[0].emit("submit");
  await waitUntil(() => snapshot.revision === r3);
  assert.deepEqual(posted[0], {type:"edit_shot", shot_id:1, revision:r2, fields:{keyframe_t2i_prompt:"只改当前镜头"}});
  assert.equal(snapshot.shots[1].keyframe_t2i_prompt, "原稿 2");
  await pause(25);
  field("keyframe_t2i_prompt").value = "失败后也保留";
  field("keyframe_t2i_prompt").emit("input");
  conflict = true;
  host.querySelectorAll("form")[0].emit("submit");
  await waitUntil(() => host.textContent.includes("草稿仍保留"));
  assert.equal(field("keyframe_t2i_prompt").value, "失败后也保留");
  assert.match(document.getElementById("notice").textContent, /模拟其他窗口修改/);
  button("以当前版本为基准保留我的修改").click();
  uncertainWrite = true;
  host.querySelectorAll("form")[0].emit("submit");
  await waitUntil(() => document.getElementById("notice").textContent.includes("已写入但无法核验"));
  assert.doesNotMatch(document.getElementById("notice").textContent, /未写入/);
  assert.equal(field("keyframe_t2i_prompt").value, "失败后也保留");
  assert.equal(snapshot.shots[0].keyframe_t2i_prompt, "失败后也保留");

  tab("candidates");
  assert.equal(host.querySelectorAll("video").length, 2);
  assert.match(host.textContent, new RegExp(sha));
  button("查看并批准定妆参考").click();
  assert.equal(button("确认批准", dialog).disabled,true);
  dialog.querySelectorAll("img")[0].emit("load");
  dialog.querySelectorAll("input")[0].checked = true;
  dialog.querySelectorAll("input")[0].emit("change");
  button("确认批准", dialog).click();
  await waitUntil(() => dialog.open === false);
  assert.equal(posted.at(-1).type, "quality_approve_reference");
  assert.equal(posted.at(-1).sha256, sha2);
  button("复核并选中").click();
  const qualityConfirm = button("确认选中", dialog);
  assert.equal(qualityConfirm.disabled, true);
  const video = dialog.querySelectorAll("video")[0];
  assert.equal(new URL(video.getAttribute("src"), "http://localhost").searchParams.get("sha256"), sha);
  video.emit("loadedmetadata");
  assert.equal(qualityConfirm.disabled, true);
  const check = dialog.querySelectorAll("input")[0];
  check.checked = true;
  check.emit("change");
  qualityConfirm.click();
  await waitUntil(() => dialog.open === false);
  assert.equal(posted.at(-1).candidate_id, "a-take");
  assert.equal(posted.at(-1).stage, "video");
  assert.equal(posted.at(-1).sha256, sha);
  host.querySelectorAll("form")[0].emit("submit");
  button("登记重试", dialog).click();
  await waitUntil(() => dialog.open === false);
  assert.equal(posted.at(-1).type, "quality_retry");
  assert.equal(posted.at(-1).stage, "video");
  assert.equal(posted.at(-1).request_attempt, 3);
  assert.equal(posted.at(-1).shot_id, 1);

  // Missing timing prompts preparation, never a fabricated freeze.
  assert.match(host.textContent, /缺少可信镜头时长/);
  assert.doesNotMatch(host.textContent, /冻结正式分镜审核稿/);
  snapshot = {...snapshot,state_revision:r2,storyboard:{...snapshot.storyboard,can_review:true,blocked_reasons:[]}};
  streams[0].emit("change", {data:JSON.stringify({state_revision:r2})});
  await waitUntil(() => host.textContent.includes("冻结正式分镜审核稿"));
  assert.equal(posted.some(item => item.type === "storyboard_review"),false);
  button("冻结正式分镜审核稿").click();
  await waitUntil(() => dialog.open);
  assert.deepEqual(posted.at(-1),{type:"storyboard_review",revision:r5});
  assert.equal(posted.some(item => item.type === "storyboard_approve"),false);
  const storyboardConfirm = button("确认批准", dialog);
  assert.equal(storyboardConfirm.disabled,true);
  const frozenFrame = dialog.querySelectorAll("img")[0];
  assert.equal(new URL(frozenFrame.getAttribute("src"), "http://localhost").searchParams.get("sha256"),sha2);
  frozenFrame.emit("load");
  assert.equal(storyboardConfirm.disabled,true);
  dialog.querySelectorAll("input")[0].checked = true;
  dialog.querySelectorAll("input")[0].emit("change");
  storyboardConfirm.click();
  await waitUntil(() => dialog.open === false);
  assert.deepEqual(posted.at(-1),{type:"storyboard_approve",revision:r5,review_id:storyboardId});

  button("生成并查看计划证据").click();
  await waitUntil(() => dialog.open);
  assert.equal(posted.at(-1).type, "production_review");
  assert.equal(button("确认批准", dialog).disabled, true);
  dialog.querySelectorAll("img")[0].emit("error");
  assert.equal(button("确认批准", dialog).disabled, true);
  button("关闭", dialog).click();
  button("生成并查看计划证据").click();
  await waitUntil(() => dialog.open);
  dialog.querySelectorAll("img")[0].emit("load");
  dialog.querySelectorAll("input")[0].checked = true;
  dialog.querySelectorAll("input")[0].emit("change");
  button("确认批准", dialog).click();
  await waitUntil(() => dialog.open === false);
  assert.equal(posted.at(-1).type, "production_approve");
  assert.equal(posted.at(-1).plan_id, planId);

  const group = document.getElementById("candidate-group");
  group.value = group.children.find(item => item.textContent.includes("合成素材")).value;
  group.emit("change");
  const promotionCount = () => posted.filter(item => item.type === "asset_promote").length;
  button("晋升与登记").click();
  assert.equal(promotionCount(), 0);
  dialog.querySelectorAll("img")[0].emit("load");
  dialog.querySelectorAll("input")[0].checked = true;
  dialog.querySelectorAll("input")[0].emit("change");
  button("记录晋升并读取拟登记条目", dialog).click();
  await waitUntil(() => dialog.textContent.includes("确认写入项目素材注册表"));
  assert.equal(promotionCount(), 1);
  assert.equal(posted.at(-1).apply, false);
  assert.equal(button("确认写入注册表", dialog).disabled, true);
  button("关闭", dialog).click();
  assert.equal(promotionCount(), 1);

  tab("monitor");
  await waitUntil(() => host.textContent.includes("全局位置 2"));
  assert.match(host.textContent, /渲染进度未知/);
  assert.doesNotMatch(host.textContent, /[0-9]+%/);
  button("恢复已提交镜头").click();
  button("确认提交", dialog).click();
  await waitUntil(() => posted.some(item => item.type === "production_recover"));
  const sent = posted.at(-1);
  assert.equal(sent.attempt_id, attempt);
  assert.equal(sent.plan_id, planId);
  assert.equal(sent.state_revision, r1);
  assert.equal(sent.shot_id, 1);
  await waitUntil(() => dialog.open === false);
  snapshot = {...snapshot, state_revision:r2, production:{...snapshot.production, shots:[{
    ...snapshot.production.shots[0], recoverable:false, latest_attempt:{status:"unconfirmed",attempt_id:attempt},
  }]}};
  streams[0].emit("change", {data:JSON.stringify({state_revision:r2})});
  await waitUntil(() => host.textContent.includes("未确认可恢复"));
  assert.doesNotMatch(host.textContent, /恢复已提交镜头|另起正式候选/);
  snapshot = {...snapshot, state_revision:r3, production:{...snapshot.production, shots:[{
    ...snapshot.production.shots[0], latest_attempt:{status:"failed",attempt_id:attempt},
  }]}};
  streams[0].emit("change", {data:JSON.stringify({state_revision:r3})});
  await waitUntil(() => host.textContent.includes("另起正式候选"));
  button("另起正式候选").click();
  button("确认提交", dialog).click();
  await waitUntil(() => posted.some(item => item.type === "production_new_take"));
  assert.equal(posted.at(-1).attempt_id, attempt);
  assert.equal(posted.at(-1).state_revision, r3);
  console.log("frontend DOM contracts: project/media, draft + conflict, video selection, formal approval, isolated promotion, exact job recovery");
} finally {
  await rm(temp, {recursive:true, force:true});
}
