import assert from "node:assert/strict";
import {renderShots,renderScreenplay} from "../../src/ai_studio/web/static/studio-views.js";

class NodeMock {
  constructor(tag, text = "") { Object.assign(this, {tag, text, children:[], attrs:{}, handlers:{}}); }
  get textContent() { return this.text + this.children.map(child => child.textContent).join(""); }
  set textContent(text) { this.text = text; }
  append(child) { this.children.push(child); }
  setAttribute(name, value) { this.attrs[name] = String(value); }
  addEventListener(name, fn) { this.handlers[name] = fn; }
  all(tag) { return this.children.flatMap(child => [...(child.tag === tag ? [child] : []), ...child.all(tag)]); }
}
globalThis.document = {createElement:tag => new NodeMock(tag), createTextNode:text => new NodeMock("#text", text)};
let copied, page;
const proseView=renderScreenplay({state:{snapshot:{project:{screenplay:{
  status:"confirmed",title:"夜班",target_seconds:150,text:"## 第一场\n\n**林见** <img src=x>"
}}}}});
assert.match(proseView.textContent,/剧本已确认.*150 秒.*第一场.*林见/);
assert.equal(proseView.all("img").length,0);
assert.equal(proseView.all("strong").length,1);
Object.defineProperty(globalThis, "navigator", {value:{clipboard:{writeText:text => { copied = text; }}}});
const shot = id => ({shot_id:id, duration:5, keyframe_t2i_prompt:"frame " + id, h3_motion_prompt:"motion " + id});
const snapshot = {
  kind:"mv", project:{}, shots:[shot(12), shot(3)],
  media:[{kind:"image", path:"keyframes/003.png"}, {kind:"video", path:"output/shot_003.mp4"},
    {kind:"image", path:"keyframes/012.png"}],
  music_timeline:{timeline:{
    shots:[{shot_id:3,start_seconds:0,end_seconds:5,section_ids:["intro"]}],
    sections:[{id:"intro",label:"Opening"}],
    captions:[{start_seconds:1,end_seconds:5,text:"first line"}, {start_seconds:5,end_seconds:9,text:"next line"}],
  }},
};
const ctx = {state:{snapshot,projectId:"mv/demo",editorKind:"shot"},render() { page = renderShots(ctx); }};
const control = name => page.all("button").find(node => node.attrs.name === name);
ctx.render();
assert.match(page.textContent, /Opening/);
assert.match(page.textContent, /first line/);
assert.doesNotMatch(page.textContent, /next line/);
assert.equal(page.all("img").length, 1);
assert.equal(page.all("video").length, 1);
assert.equal(control("shot-prev").disabled, true);
const original = page;
await page.all("button").find(b => b.attrs["aria-label"] === "复制动作／运镜提示词").handlers.click();
assert.equal(copied, "motion 3");
assert.equal(page, original);
control("shot-next").handlers.click();
assert.equal(control("shot-next").disabled, true);
assert.equal(page.all("video").length, 0);
assert.match(page.all("img")[0].attrs.src, /012.png/);
snapshot.kind = "comic";
snapshot.project.screenplay = {shots:[{number:3, description:"Scene text"}]};
snapshot.project.production = {enabled:true};
const plan="c".repeat(64),take="b".repeat(32);
snapshot.production = {plan_id:plan,shots:[{shot_id:3,latest_attempt:{attempt_id:take,status:"rendered",plan_id:plan}}]};
snapshot.candidates = [{type:"production",shot_id:3,stage:"video",status:"needs_human_qc",plan_id:"d".repeat(64),
  attempt_id:take,path:"output/shot_003.mp4",sha256:"a".repeat(64)}];
page.all("select").find(n => n.attrs.name === "shot-jump").handlers.change({target:{value:"3"}});
assert.match(page.textContent, /Scene text/);
assert.doesNotMatch(page.textContent, /Opening|first line/);
assert.equal(page.all("video").length, 0);
snapshot.candidates[0].plan_id = plan;
ctx.render();
assert.match(page.all("video")[0].attrs.src, /sha256=a{64}/);
snapshot.outline = true;
ctx.render();
assert.equal(page.all("video").length, 0);
assert.match(page.textContent, /motion 3/);
console.log("Shot viewer: timing, copy, navigation, isolated media and production plan bindings");
