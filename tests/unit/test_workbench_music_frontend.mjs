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
  // The page renders the backend's recorded state and never edits or approves it.
  const ctx = {state:{projectId:"mv/测试", snapshot},render() {}};
  function readOnly(page) {
    for (const tag of ["form","input","textarea"]) assert.equal(page.all(tag).length,0,tag);
    for (const button of page.all("button"))
      assert.doesNotMatch(button.textContent,/批准|生成|保存|应用|配置|导入|恢复|提交/);
  }
  let page = renderMusic(ctx);
  assert.match(page.textContent,/ACE Music V1 Flash/);
  assert.match(page.all("audio")[0].attrs.src,new RegExp("sha256="+hash));
  assert.match(page.textContent,/过期|失效/);
  readOnly(page);
  assert.equal(page.all("button").length,0);
  snapshot.music.candidates[0].sha256="not-verified";
  assert.equal(renderMusic(ctx).all("audio").length,0);
  snapshot.music.candidates[0].sha256=hash;

  snapshot.music.selected = {...snapshot.music.candidates[0],approval_id:approval};
  snapshot.music_timeline = {status:"needs_approval",timeline:{timeline_id:hash,captions:[
    {start_seconds:1,end_seconds:2,text:"独立歌词"}], shots:[{shot_id:1,start_seconds:0,end_seconds:12}]}};
  page = renderMusic(ctx);
  assert.match(page.textContent,/独立歌词/);
  assert.match(page.textContent,/正式镜头/);
  assert.match(page.textContent,/待确认|待批准|待审核/);
  readOnly(page);

  // The quick view only has the author's document. Avoid any dependency on the full read.
  const project = {creative_brief:{perspective:"第一人称",story:["相识｜第一次组队","分别｜独行"],
    characters:{male:"热心男孩",female:"安静女孩"},visual_direction:"暮色中的海港"},
    music:{lyrics:"[verse]\nA new line\n[chorus]\nA refrain",duration:228,bpm:80,keyscale:"G major"}};
  const concept = renderConcept({state:{snapshot:{kind:"mv",project,shots:[],title:"故事"}}});
  for (const text of ["第一人称","第一次组队","安静女孩","暮色中的海港","A new line","A refrain","03:48","80 BPM"]) {
    assert.ok(concept.textContent.includes(text),text);
  }
  assert.doesNotMatch(concept.textContent,/\[object Object\]|undefined/);
  assert.equal(concept.all("audio").length,0);
  let viewedShot=null;
  const listening={...ctx,showShot:id=>{viewedShot=id;},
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
  // Existing recipes and analysis drafts are inspectable without exposing actions.
  snapshot.project={music:{lora:{name:"generic-style.safetensors",sha256:hash,strength:0.5,
    base_route:"ace-step-turbo",authorize_original_style:true,accept_adapter_license:true}}};
  snapshot.music_analysis={status:"ready",analyses:[{analysis_id:hash,project_revision:hash,tempo:{bpm:123},
    asr:{kind:"local"},warnings:["需要人工复核"],proposed:{sections:[{id:"part",start_seconds:0,end_seconds:12}]},
    preserved_fields:["captions"]}]};
  page=renderMusic(ctx);
  assert.match(page.textContent,/音乐参数与 LoRA/);
  assert.match(page.textContent,/generic-style.safetensors/);
  assert.match(page.textContent,/待复核分析草稿/);
  assert.match(page.textContent,/123/);
  assert.match(page.textContent,/需要人工复核/);
  assert.match(page.textContent,/preserved_fields/);
  readOnly(page);

  const {renderDialogueStage}=await import(pathToFileURL(join(tmp,"studio-music.js")));
  const voicePath="audio/voice.wav";
  const dialogueSnapshot={kind:"comic",shots:[{shot_id:1,narration:"真实台词",production:{dialogue:{mode:"dialogue",speaker:"角色"}}}],
    flow:{intent:{timeline:{shots:[{shot_id:1,dialogue:{audio:{path:voicePath,sha256:hash,approved:true,duration_seconds:2},
      windows:[{start_seconds:0.25,end_seconds:1.5}]}}]}}},
    media:[{path:voicePath,sha256:hash,kind:"audio"}]};
  const voiceCtx={...ctx,state:{projectId:"comic/series/episode",snapshot:dialogueSnapshot}};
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
  readOnly(voicePage);
  dialogueSnapshot.media.push({path:"output/tts/director/records/test/candidate.flac",role:"voice",kind:"audio",
    voice_preview:{shot_id:2,sha256:hash,duration:1.5}});
  const audition=renderDialogueStage(voiceCtx);
  assert.match(audition.textContent,/待试听 1 镜 · 录音绑定 0 镜/);
  assert.equal(audition.all("audio").length,1);
  assert.match(audition.all("audio")[0].attrs.src,new RegExp("sha256="+hash));
  assert.equal(audition.all("audio")[0].attrs.preload,"none");
  readOnly(audition);

  // An already authorized series copy plays only its registered episode path and digest.
  const {renderSoundtrackStage}=await import(pathToFileURL(join(tmp,"studio-music.js")));
  const seriesAsset={asset_id:"theme",status:"approved",path:"audio/theme-copy.wav",sha256:hash,
    duration_seconds:12,source:{kind:"authorized-series-copy"}};
  dialogueSnapshot.soundtrack={assets:[seriesAsset,{asset_id:"unbound",path:"audio/unbound.wav"}],timeline:{
    status:"approved",plan:{sample_rate:48000,cues:[{role:"theme",id:"theme",start_sample:0,end_sample:48000}],
      duck_windows:[[0,48000]],silence_windows:[[48000,96000]]},
    mix:{path:"audio/mix.wav",sha256:hash,metrics:{peak_db:-3}}}};
  page=renderSoundtrackStage(voiceCtx);
  assert.match(page.textContent,/系列素材/);
  assert.match(page.textContent,/压低配乐/);
  assert.match(page.textContent,/配乐\/音效留白/);
  assert.match(page.textContent,/实际混音响度与峰值核验/);
  assert.equal(page.all("audio").length,2,"unbound sound is never playable");
  for (const audio of page.all("audio")) {
    const url=new URL(audio.attrs.src,"http://localhost");
    assert.equal(url.pathname,"/api/media");
    assert.equal(url.searchParams.get("project"),voiceCtx.state.projectId);
    assert.equal(url.searchParams.get("sha256"),hash);
  }
  readOnly(page);

  // An existing derivative is historical evidence, not a new task or approval.
  const {renderPostprocessStage}=await import(pathToFileURL(join(tmp,"studio-monitor.js")));
  snapshot.postprocess={exports:[],derivatives:[{plan_id:hash,destination:"output/old-1080.mp4",sha256:hash}]};
  ctx.state.candidateGroups=new Map();
  page=renderPostprocessStage(ctx);
  assert.match(page.textContent,/历史后期记录/);
  assert.match(page.textContent,/播放时核验摘要/);
  assert.match(page.all("video")[0].attrs.src,new RegExp("sha256="+hash));
  readOnly(page);
} finally {
  await rm(tmp, {recursive:true, force:true});
}
