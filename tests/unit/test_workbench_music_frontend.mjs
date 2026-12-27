import assert from "node:assert/strict";
import {cp, mkdtemp, rm, writeFile} from "node:fs/promises";
import {tmpdir} from "node:os";
import {join} from "node:path";
import {pathToFileURL} from "node:url";

class Node {
  constructor(tag, content = "") {Object.assign(this, {tag, content, children:[], attrs:{}, handlers:{}, value:"", checked:false});}
  get textContent() {return this.content + this.children.map(node => node.textContent).join("");}
  set textContent(value) {this.content = String(value); this.children.length = 0;}
  setAttribute(name, value) {this.attrs[name] = String(value);}
  append(...items) {for (const item of items) {item.parent = this; this.children.push(item);}}
  remove() {this.parent.children = this.parent.children.filter(child => child !== this);}
  replaceChildren(...items) {this.children = []; this.content = ""; this.append(...items);}
  replaceWith(node) {node.parent = this.parent; this.parent.children[this.parent.children.indexOf(this)] = node;}
  addEventListener(name, fn) {(this.handlers[name] ??= []).push(fn);}
  async emit(name) {for (const fn of this.handlers[name] ?? []) await fn({target:this});}
  click() {return this.disabled ? Promise.resolve() : this.emit("click");}
  all(tag) {return this.children.flatMap(c => [...(c.tag === tag ? [c] : []), ...c.all(tag)]);}
  findButton(label) {const result = this.all("button").find(n => n.textContent === label); assert.ok(result, label); return result;}
}
globalThis.document = {createElement:name => new Node(name), createTextNode:text => new Node("#text", text)};
const tmp = await mkdtemp(join(tmpdir(),"studio-music-dom-"));
try {
  await cp(new URL("../../src/ai_studio/web/static", import.meta.url), tmp, {recursive:true});
  await writeFile(join(tmp,"package.json"), JSON.stringify({type:"module"}));
  const {renderMusic,renderConcept} = await import(pathToFileURL(join(tmp,"studio-music.js")));
  const hash = "1".repeat(64), cid = "a".repeat(32), approval = "b".repeat(32);
  const relpath = `output/music/candidates/${cid}.wav`;
  const posted = [], notices = [];
  let dialog;
  const snapshot = {
    kind:"mv", revision:hash, state_revision:"2".repeat(64),
    music:{
      routes:[{route_id:"ace-music-flash", label:"ACE Music V1 Flash", license_url:"https://example.org/license",
        modes:["song"], template_url:"https://example.org/template"}],
      candidates:[{candidate_id:cid, state:"ready", route_id:"ace-music-flash",
        relpath,sha256:hash,mode:"song",duration:12}], selected:null, active_approval_id:approval,
    },
    media:[], music_timeline:{status:"disabled"}, shots:[],
  };
  const ctx = {
    state:{projectId:"mv/测试", snapshot},
    notify(text) {notices.push(text);},
    async run(route, payload, options) {posted.push({route,payload,options});return {status:"recorded"};},
    openDialog(_title, body) {dialog = new Node("dialog");dialog.append(...body.filter(Boolean));},
    closeDialog() {dialog = null;},
  };
  let page = renderMusic(ctx);
  assert.match(page.textContent,/ACE Music/);
  assert.ok(page.all("a").some(a => a.attrs.href === "https://acemusic.ai/"));
  await page.findButton("只预检模型和节点").click();
  assert.equal(posted[0].payload.type,"music_preflight");
  assert.equal(posted[0].options.stateRevision,snapshot.state_revision);
  await page.findButton("生成一个候选").click();
  assert.equal(posted.length,1,"render requires explicit rights and license");
  assert.match(notices.at(-1),/许可/);
  for (const input of page.all("input").filter(n => n.attrs.type === "checkbox")) input.checked = true;
  await page.findButton("生成一个候选").click();
  assert.equal(posted[1].payload.type,"music_render");
  assert.equal(posted[1].payload.confirm_original,true);
  assert.equal(posted[1].payload.accept_license,true);
  await page.findButton("替换项目定稿").click();
  const candidate = dialog.all("audio")[0];
  assert.ok(candidate.attrs.src.includes(`sha256=${hash}`));
  const confirm = dialog.findButton("明确批准");
  assert.equal(confirm.disabled,true);
  await confirm.click();
  assert.equal(posted.length,2);
  await candidate.emit("loadedmetadata");
  const box = dialog.all("input")[0];
  box.checked = true;
  await box.emit("change");
  await confirm.click();
  assert.deepEqual(posted[2].payload, {type:"music_approve",candidate_id:cid,sha256:hash,
    replace:true,expected_approval_id:approval});
  assert.equal(dialog,null);

  const viewerPage = renderMusic({...ctx,viewer:true});
  assert.ok(viewerPage.all("audio").length);
  assert.equal(viewerPage.all("input").length,0);
  assert.equal(viewerPage.all("textarea").length,0);
  assert.equal(viewerPage.all("button").length,0);
  assert.equal(posted.length,3);
  // Server is the authority for approved state; no draft or preview auto-approves.
  snapshot.music.selected = {...snapshot.music.candidates[0],approval_id:approval};
  snapshot.music_timeline = {status:"needs_approval",timeline:{timeline_id:hash,captions:[
    {start_seconds:1,end_seconds:2,text:"独立歌词"}], shots:[{shot_id:1,start_seconds:0,end_seconds:12}]}};
  page = renderMusic(ctx);
  assert.match(page.textContent,/独立歌词/);
  assert.match(page.textContent,/正式镜头/);
  assert.ok(page.findButton("核对并批准时间轴"));
  assert.equal(posted.length,3);

  // The quick view only has the author's document. Avoid any dependency on the full read.
  const project = {creative_brief:{perspective:"第一人称",story:["相识｜第一次组队","分别｜独行"],
    characters:{male:"热心男孩",female:"安静女孩"},visual_direction:"暮色中的海港"},
    music:{lyrics:"[verse]\nA new line\n[chorus]\nA refrain",duration:228,bpm:80,keyscale:"G major"}};
  const concept = renderConcept({viewer:true,state:{snapshot:{kind:"mv",project,shots:[],title:"故事"}}});
  for (const text of ["第一人称","第一次组队","安静女孩","暮色中的海港","A new line","A refrain","03:48","80 BPM"]) {
    assert.ok(concept.textContent.includes(text),text);
  }
  assert.doesNotMatch(concept.textContent,/\[object Object\]|undefined/);
  assert.equal(concept.all("audio").length,0);
  let viewedShot=null;
  const listening={...ctx,viewer:true,showShot:id=>{viewedShot=id;},
    state:{...ctx.state,snapshot:{...snapshot,shots:[{shot_id:1,title:"灯火"}]}}};
  const timed = renderMusic(listening);
  const [player] = timed.all("audio");
  assert.equal(timed.all("audio").length,1,"one selected track shared with the timeline");
  assert.equal(player.attrs.preload,"none");
  assert.match(player.attrs.src,new RegExp("sha256="+hash));
  let plays = 0;
  player.play = async ()=>{plays++;};
  const caption = timed.all("button").find(el=>el.textContent.includes("独立歌词"));
  await caption.click();
  assert.equal(player.currentTime,1);
  assert.equal(caption.attrs["aria-current"],"time");
  assert.equal(plays,1);
  await timed.findButton("正式镜头 1").click();
  assert.match(timed.textContent,/镜 01/);
  await timed.findButton("看分镜").click();
  assert.equal(viewedShot,1);
  assert.match(renderMusic(listening).textContent,/灯火/);
  assert.doesNotMatch(timed.textContent,/独立歌词/);
  assert.equal(posted.length,3);
  // ACE-Step only, explicitly authorized exact adapter and no silent fallback.
  snapshot.music.routes=[{route_id:"ace-step-turbo",label:"ACE-Step Turbo",modes:["song"],lora_supported:true}];
  snapshot.project={music:{}};
  page=renderMusic(ctx);
  await page.findButton("配置本地 LoRA").click();
  const loraInputs=dialog.all("input");
  loraInputs[0].value="generic-style.safetensors"; loraInputs[1].value=hash; loraInputs[2].value="0.5";
  await dialog.findButton("保存适配器绑定").click();
  assert.equal(posted.length,3);
  loraInputs[3].checked=loraInputs[4].checked=true;
  await dialog.findButton("保存适配器绑定").click();
  assert.deepEqual(posted[3].payload.fields.lora,{name:"generic-style.safetensors",sha256:hash,strength:0.5,
    base_route:"ace-step-turbo",authorize_original_style:true,accept_adapter_license:true});

  // An analysis draft is not an approval. Select only an empty field.
  snapshot.music_analysis={status:"ready",analyses:[{analysis_id:hash,project_revision:hash,
    proposed:{sections:[{id:"part",start_seconds:0,end_seconds:12}],captions:[]},preserved_fields:[]}]};
  page=renderMusic(ctx);
  await page.findButton("核对后应用空白字段").click();
  dialog.all("input")[0].checked=true;
  await dialog.findButton("仅保存所选草稿字段").click();
  assert.deepEqual(posted[4].payload,{type:"analysis_apply",analysis_id:hash,fields:["sections"]});

  const {renderDialogueStage}=await import(pathToFileURL(join(tmp,"studio-music.js")));
  const voicePath="audio/voice.wav";
  const dialogueSnapshot={kind:"comic",shots:[{shot_id:1,narration:"真实台词",production:{dialogue:{mode:"dialogue",speaker:"角色"}}}],
    flow:{intent:{timeline:{shots:[{shot_id:1,dialogue:{audio:{path:voicePath,sha256:hash,approved:true,duration_seconds:2},
      windows:[{start_seconds:0.25,end_seconds:1.5}]}}]}}},
    media:[{path:voicePath,sha256:hash,kind:"audio"}]};
  const voiceCtx={...ctx,viewer:true,state:{projectId:"comic/series/episode",snapshot:dialogueSnapshot}};
  let voicePage=renderDialogueStage(voiceCtx);
  assert.match(voicePage.textContent,/录音已绑定并与素材摘要一致/);
  assert.match(voicePage.textContent,/已记录发声时窗/);
  assert.match(voicePage.textContent,/录音片段 2 秒/);
  assert.match(voicePage.textContent,/0\.25–1\.5 秒/);
  assert.match(voicePage.all("audio")[0].attrs.src,new RegExp("sha256="+hash));
  // The normal media inventory carries file metadata only. Playback still requires the approved binding.
  delete dialogueSnapshot.media[0].sha256;
  voicePage=renderDialogueStage(voiceCtx);
  const deferred=voicePage.all("audio")[0];
  assert.equal(deferred.attrs.preload,"none");
  assert.match(deferred.attrs.src,new RegExp("sha256="+hash));
  assert.match(voicePage.textContent,/播放时核验/);
  assert.doesNotMatch(voicePage.textContent,/摘要一致|已核验/);
  await deferred.emit("loadedmetadata");
  assert.match(voicePage.textContent,/录音已核验/);
  await deferred.emit("error");
  assert.equal(voicePage.all("audio").length,0);
  assert.match(voicePage.textContent,/媒体不能预览/);
  assert.doesNotMatch(voicePage.textContent,/录音已核验/);
  const binding=dialogueSnapshot.flow.intent.timeline.shots[0].dialogue.audio;
  binding.approved=false;
  assert.equal(renderDialogueStage(voiceCtx).all("audio").length,0);
  binding.approved=true;
  dialogueSnapshot.media[0].sha256="b".repeat(64);
  voicePage=renderDialogueStage(voiceCtx);
  assert.match(voicePage.textContent,/录音未核验/);
  assert.equal(voicePage.all("audio").length,0);
  dialogueSnapshot.shots.unshift({shot_id:2,speaker:"旁白",emotion:"低声",narration:"另一句"});
  voicePage=renderDialogueStage(voiceCtx);
  const lines=voicePage.all("article");
  assert.match(lines[0].textContent,/真实台词/);
  assert.match(lines[1].textContent,/低声/);
  await voicePage.findButton("旁白").click();
  assert.equal(lines[0].hidden,true);
  assert.equal(lines[1].hidden,false);
  await voicePage.findButton("全部").click();
  assert.equal(lines[0].hidden,false);
  assert.equal(posted.length,5);
  // A series source uses its own scoped route and preview, not the episode audio.
  const {soundtrackControls}=await import(pathToFileURL(join(tmp,"studio-soundtrack.js")));
  snapshot.kind="comic";snapshot.soundtrack={assets:[],timeline:{status:"disabled"}};
  ctx.state.projectId="comic/series/episode";
  ctx.api=async route=>route==="/api/soundtrack/series" ? {audio:[{path:"audio/theme.wav"}]} :
    route==="/api/soundtrack/series-source"?{relpath:"audio/theme.wav",sha256:hash,series:true}:null;
  page=soundtrackControls(ctx,snapshot);
  await page.findButton("列出系列共用音频").click();
  page.all("input")[0].value="theme";
  page.all("select")[0].value="series:0";
  await page.findButton("试听并导入").click();
  const seriesPlayer=dialog.all("audio")[0];
  assert.ok(seriesPlayer.attrs.src.startsWith("/api/soundtrack/series-media?"));
  await seriesPlayer.emit("loadedmetadata");
  const seriesCheck=dialog.all("input")[0];seriesCheck.checked=true;await seriesCheck.emit("change");
  await dialog.findButton("导入待审声音素材").click();
  assert.deepEqual(posted[5].payload,{type:"soundtrack_import_asset",asset_id:"theme",path:"audio/theme.wav",sha256:hash,
    authorized:true,series:true});

  // Derivative rendering uses exactly the authenticated plan from the backend.
  const {postprocessControls}=await import(pathToFileURL(join(tmp,"studio-postprocess.js")));
  snapshot.postprocess={exports:[{export_id:hash,source:"output/master.mp4",source_sha256:hash}],derivatives:[]};
  ctx.run=async(route,payload,options)=>{posted.push({route,payload,options});return {status:"ready",plan_id:hash};};
  page=postprocessControls(ctx,snapshot);
  await page.findButton("核验成片并生成加工计划").click();
  assert.equal(posted[6].payload.type,"postprocess_plan");
  await dialog.findButton("执行已核验派生计划").click();
  assert.equal(posted[7].payload.type,"postprocess_render");
  assert.equal(posted[7].payload.plan_id,hash);
} finally {
  await rm(tmp, {recursive:true, force:true});
}
