import {
  button, details, element as e, empty, formatTime, list,
  media, record, sectionTitle, status, val,
} from "./studio-dom.js";

import {soundtrackControls} from "./studio-soundtrack.js";
import {analysisControls} from "./studio-music-analysis.js";
import {orderedShots} from "./studio-order.js";

const SHA = /^[0-9a-f]{64}$/;
const MODE = {song:"完整歌曲", instrumental:"器乐 / 配乐", sfx:"音效"};
const CUE = {beat:"拍点", bar:"小节", phrase:"乐句", cue:"情绪 / 切点"};
const MAX_CUES = 800;
const validAudio = row => typeof row?.relpath === "string" && SHA.test(row.sha256 ?? "");

function listen(project, row, preload = "metadata") {
  return validAudio(row)
    ? media(project, {path:row.relpath, kind:"audio", name:row.route_id ?? row.relpath}, {sha256:row.sha256, preload})
    : null;
}

function publishedUrl(value) {
  try {
    const url = new URL(value);
    return url.protocol === "https:" && !url.username && !url.password ? url.href : null;
  } catch {return null;}
}

function external(label, value) {
  const href = publishedUrl(value);
  return href ? e("a", {href, target:"_blank", rel:"noopener noreferrer"}, label) : null;
}

const lines = value => typeof value === "string" ? value.trim() : list(value).filter(x=>typeof x==="string").join("\n").trim();
const clock = seconds => formatTime(seconds).replace(/\.00$/, "");

function musicRecipe(ctx) {
  const {lyrics, ...spec} = record(ctx.state.snapshot.project?.music);
  return Object.keys(spec).length ? details("音乐参数与 LoRA",spec) : null;
}

function songFacts(spec) {
  const facts = [spec.duration > 0 && Number.isFinite(spec.duration) && `目标 ${clock(spec.duration)}`,
    spec.bpm > 0 && `${spec.bpm} BPM`, lines(spec.keyscale)].filter(Boolean);
  return facts.length ? e("div",{className:"song-facts"},facts.map(item=>e("span",{},item))) : null;
}

function lyricsView(words) {
  const parts = [];
  for (const line of words.split(/\r?\n/)) {
    if (/^\s*\[[^\]]+\]\s*$/.test(line)) parts.push({title:line.trim().slice(1,-1), body:[]});
    else {
      if (!parts.length) parts.push({body:[]});
      parts.at(-1).body.push(line);
    }
  }
  return e("section",{className:"panel song-lyrics"},e("h3",{},"歌词 / 器乐意图"),
    parts.map(({title,body},index)=>e("div",{"data-view-key":`lyric-${index}`},
      title ? e("strong",{},title) : null,e("p",{},body.join("\n").trim()))));
}

function creativeView(snapshot) {
  const project = record(snapshot.project), brief = record(project.creative_brief), spec = record(project.music);
  const words = lines(spec.lyrics) || lines(project.lyrics);
  const characters = Object.entries(record(brief.characters)).filter(([,value])=>lines(value));
  const story = lines(brief.story).split("\n").filter(Boolean);
  const visual = lines(brief.visual_direction) || lines(project.style_suffix);
  const idea = lines(brief.perspective) || lines(project.synopsis) || lines(project.description) || lines(project.theme);
  const meeting = record(brief.meeting);
  const setting = [meeting.date,meeting.game,meeting.map,meeting.location].map(lines).filter(Boolean);
  return e("div",{className:"song-view"},sectionTitle("创意与歌词",null,songFacts(spec)),
    e("div",{className:"song-columns"},
      e("article",{className:"panel song-brief"},
        e("h3",{},val(snapshot.title,"作品构思")),
        idea ? e("p",{},idea) : null,
        setting.length ? e("p",{className:"muted"},setting.join(" · ")) : null,
        characters.length ? e("dl",{},characters.map(([key,value])=>[
          e("dt",{},key==="male"?"男主":key==="female"?"女主":key),e("dd",{},lines(value))])) : null,
        story.length ? [e("h3",{},"故事脉络"),e("ol",{},story.map((step,i)=>{
          const split = step.indexOf("｜");
          return e("li",{},e("strong",{},split>0?step.slice(0,split):String(i+1)),e("span",{},step.slice(split+1)));
        }))] : null,
        visual ? [e("h3",{},"画面设计"),e("p",{},visual)] : null,
        lines(brief.ending) ? [e("h3",{},"尾镜"),e("p",{},lines(brief.ending))] : null,
        lines(brief.rituals) ? details("日常细节",lines(brief.rituals)) : null,
        lines(spec.tags) ? e("details",{className:"raw-details",open:!story.length && !idea ? "" : null},
          e("summary",{},"曲风与演唱"),e("p",{},lines(spec.tags))) : null),
      words ? lyricsView(words) : null));
}

function musicCandidates(ctx) {
  const {snapshot, projectId} = ctx.state;
  const model = record(snapshot.music);
  const selected = model.selected;
  const oldApproval = model.active_approval_id ?? selected?.approval_id ?? null;
  const rows = list(model.candidates);
  return e("section", {className:"panel section-gap"},
    sectionTitle("试听与定稿", "查看当前音频候选、已记录定稿和候选试听。"),
    e("div", {className:"tag-row"}, status(selected ? "approved" : oldApproval ? "stale" : "missing"),
      e("span", {}, selected ? `当前定稿：${val(selected.route_id)} · ${formatTime(selected.duration)}` : "尚无可用定稿")),
    model.reason ? e("p", {className:"muted"}, val(model.reason)) : null,
    rows.length ? e("div", {className:"card-grid section-gap"}, rows.slice(0, 100).map(row => {
      const audio = listen(projectId, row, "none");
      const current = selected?.candidate_id === row.candidate_id;
      return e("article", {className:"candidate-card"},
        e("div", {className:"head-line"}, e("h3", {}, val(row.route_id, "导入音频")),
          status(current ? "approved" : row.stale ? "stale" : row.state)),
        e("p", {className:"path-label"}, row.candidate_id),
        row.route_id === "ace-music-flash" ?
          e("small", {}, "由 ", external("ACE Music", "https://acemusic.ai"), " 生成") :
          row.route_id === "minimax-music-3" ?
            e("small", {}, "由 ", external("MiniMax-Music3", "https://huggingface.co/MiniMaxAI/MiniMax-Music3"), " 生成") : null,
        audio ? e("div", {className:"media-frame audio"}, audio) : null,
        row.duration ? e("p", {className:"muted"}, formatTime(row.duration), " · ", val(MODE[row.mode] ?? row.mode)) : null,
        row.lora ? details("本次 LoRA 版本", {adapter:row.lora,evidence:row.lora_evidence}) : null,
        ["unconfirmed","interrupted"].includes(row.state) ? e("small", {}, "提交或结果仍未确认，原作业尚待核验。") : null);
    })) : empty("暂无候选", "尚无可试听的音乐候选记录。"));
}

function songTimeline(ctx,audio) {
  const {snapshot}=ctx.state;
  const mode = record(snapshot.music_timeline), timeline = record(mode.timeline);
  const shots = new Map(list(snapshot.shots).map(row=>[row.shot_id,row]));
  const groups = [
    ["歌词",timeline.captions,r=>r.text],
    ["乐句",timeline.phrases,r=>r.label ?? r.id],
    ["拍点与情绪",timeline.markers,r=>r.label ?? CUE[r.kind]],
    ["正式镜头",timeline.shots,r=>{
      const shot = shots.get(r.shot_id);
      return [`镜 ${String(r.shot_id).padStart(2,"0")}`,lines(shot?.title) || lines(shot?.description)].filter(Boolean).join(" · ");
    }],
  ].filter(([,rows])=>list(rows).length);
  const sections = list(timeline.sections);
  const panel = e("div"), picks = e("div",{className:"song-switch","aria-label":"时间轴内容",role:"group"});
  let chapterRows = [], cueRows = [];
  function highlight() {
    const now = audio?.currentTime ?? 0;
    for (const cue of [...chapterRows,...cueRows]) {
      const active = now>=cue.start && now<cue.end;
      if (cue.active!==active) {
        cue.active = active;
        cue.node.setAttribute("aria-current",active?"time":"false");
      }
    }
  }
  function cues(rows,title,host) {
    return e("ol",{className:"song-cues"},rows.slice(0,MAX_CUES).map((row,i)=>{
      const start = row.start_seconds ?? row.time;
      const end = row.end_seconds ?? rows[i+1]?.time ?? Infinity;
      const canSeek = audio && Number.isFinite(start);
      const node = e(canSeek?"button":"div",canSeek?{type:"button",title:Number.isFinite(end)?`试听 ${clock(start)}–${clock(end)}`:"从这里试听",on:{click:()=>{
        audio.currentTime = start;
        highlight();
        audio.play()?.catch(()=>{});
      }}}:{},e("time",{},clock(start)),e("span",{},val(title(row),"时间点")));
      host.push({start,end,node});
      const jump=row.shot_id!=null && shots.has(row.shot_id) && ctx.showShot;
      return e("li",{className:jump?"with-shot":undefined},node,
        jump ? button("看分镜",()=>ctx.showShot(row.shot_id),{"aria-label":"查看镜头 "+row.shot_id}) : null);
    }));
  }
  const chapters = sections.length ? e("div",{},e("h3",{},`章节 · ${sections.length}`),
    cues(sections,r=>r.label ?? r.id,chapterRows)) : null;
  function select(index) {
    const [label,rows,title] = groups[index];
    ctx.state.songGroup=label;
    buttons.forEach((node,i)=>node.setAttribute("aria-pressed",String(i===index)));
    cueRows = [];
    panel.replaceChildren(cues(rows,title,cueRows));
    highlight();
  }
  const buttons = groups.map(([label,rows],i)=>button(`${label} ${rows.length}`,()=>select(i)));
  picks.append(...buttons);
  if (groups.length) select(Math.max(0,groups.findIndex(([label])=>label===ctx.state.songGroup)));
  if (audio) audio.addEventListener("timeupdate",highlight);
  return e("section",{className:"panel"},
    sectionTitle("乐句、节拍和分镜",null,mode.status ? status(mode.status) : null),
    mode.reason ? e("p",{className:"muted"},val(mode.reason)) : null,
    sections.length || groups.length ? e("div",{className:"song-columns song-timing"},chapters,
      groups.length ? e("div",{},picks,panel) : null)
      : !mode.reason ? e("p",{className:"muted"},"尚无可查看的音乐时间轴。") : null);
}

function listeningView(ctx) {
  const {snapshot,projectId} = ctx.state;
  const model = record(snapshot.music), selected = model.selected;
  const alternatives = list(model.candidates).filter(row=>!selected || row.candidate_id!==selected.candidate_id);
  const audio = listen(projectId,selected,"none");
  const route = row=>list(model.routes).find(r=>r.route_id===row.route_id)?.label ?? val(row.route_id,"导入音频");
  const choices = alternatives.slice(0,100).map(row=>e("div",{className:"song-choice","data-view-key":row.candidate_id},
    e("div",{className:"tag-row"},e("strong",{},route(row)), status(row.stale?"stale":row.state),
      row.duration ? e("span",{className:"muted"},clock(row.duration)) : null),
    listen(projectId,row,"none"),details("版本信息",{candidate_id:row.candidate_id,seed:row.seed,mode:row.mode,lora:row.lora})));
  return e("div",{className:"song-view"},sectionTitle("音乐与节拍",null,songFacts(record(snapshot.project?.music))),
    e("section",{className:"panel"},
      e("div",{className:"song-choice"},
        e("div",{className:"tag-row"},e("h3",{},selected?"当前定稿":"试听与定稿"),
          selected ? [e("span",{},route(selected)),e("strong",{},clock(selected.duration))] :
            status(model.active_approval_id?"stale":model.status==="blocked"?"blocked":"missing")),
        audio),
      model.reason ? e("p",{className:"muted"},val(model.reason)) : null,
      choices.length ? (selected ? e("details",{className:"raw-details"},e("summary",{},`其他候选 · ${choices.length}`),choices) : choices)
        : !selected && !model.reason ? e("p",{className:"muted"},"暂无可试听的音乐候选。") : null,
      musicRecipe(ctx)),
    songTimeline(ctx,audio),
    list(snapshot.music_analysis?.analyses).length || snapshot.music_analysis?.reason ?
      e("details",{className:"panel"},e("summary",{},"音乐分析草稿"),analysisControls(snapshot)) : null);
}

function voiceRecording(project,file,audio) {
  if (!file || audio?.approved!==true || !SHA.test(audio.sha256??"") ||
      (file.sha256!=null && file.sha256!==audio.sha256)) return null;
  const player = media(project,file,{sha256:audio.sha256,preload:"none"});
  if (!player) return null;
  const state = e("small",{},file.sha256?"录音已绑定并与素材摘要一致":"录音已绑定，播放时核验");
  player.addEventListener("loadedmetadata",()=>{state.textContent="录音已核验";});
  player.addEventListener("error",()=>{state.textContent="";});
  return e("div",{},player,state);
}

function dialogueOverview(ctx) {
  const snapshot=ctx.state.snapshot;
  const rows = orderedShots(snapshot.shots).filter(shot => shot?.narration ||
    ["dialogue","voiceover","singing"].includes(shot?.production?.dialogue?.mode));
  const bindings = new Map(list(snapshot.flow?.intent?.timeline?.shots).map(row=>[row.shot_id,row.dialogue]));
  const files = new Map(list(snapshot.media).filter(row=>row.kind==="audio").map(row=>[row.path,row]));
  const cards = rows.map(shot=>{
    const dialogue = record(shot.production?.dialogue);
    const speaker = val(dialogue.speaker ?? shot.speaker,"未标说话人");
    const bound = bindings.get(shot.shot_id), audio = bound?.audio;
    const recording = voiceRecording(ctx.state.projectId,files.get(audio?.path),audio);
    const takes = [...files.values()].filter(file=>file.voice_preview?.shot_id===shot.shot_id &&
      file.role==="voice" && SHA.test(file.voice_preview?.sha256??""))
      .sort((a,b)=>String(b.version).localeCompare(String(a.version)));
    const preview = (file,index)=>e("div",{},
      e("small",{},index===0?"待试听 · 最新候选":"历史候选",` · ${file.voice_preview.duration} 秒`),
      media(ctx.state.projectId,file,{preload:"none",sha256:file.voice_preview.sha256}));
    const windows = list(bound?.windows).map(w=>`${w.start_seconds}–${w.end_seconds} 秒`);
    const mode = {voiceover:"画外音",dialogue:"对白",singing:"演唱"}[dialogue.mode];
    const label="镜 "+String(shot.shot_id).padStart(2,"0");
    const node = e("article",{className:"voice-line","data-view-key":`voice-${shot.shot_id}`},
      e("div",{},ctx.showShot && Number.isInteger(shot.shot_id) ?
        button(label,()=>ctx.showShot(shot.shot_id),{title:"查看分镜"}) : e("small",{},label),e("strong",{},speaker)),
      e("div",{},e("p",{},val(shot.narration,"未登记台词")),
        e("small",{},[mode,lines(shot.emotion),shot.duration>0?`镜长 ${shot.duration} 秒`:null,
          audio?.approved && audio.duration_seconds>0 ? `录音片段 ${audio.duration_seconds} 秒` : null].filter(Boolean).join(" · ")),
        windows.length ? e("small",{},"已记录发声时窗 · ",windows.join("、")) : null),
      recording || (audio ? e("small",{},"录音未核验") : takes.length ?
        e("div",{},preview(takes[0],0),takes.length>1 ? e("details",{},
          e("summary",{},`其他候选（${takes.length-1}）`),...takes.slice(1).map(file=>preview(file,1))) : null)
        : e("small",{},"暂无录音")));
    return {node,speaker,recording,pending:!audio && takes.length>0};
  });
  const speakers = [...new Set(cards.map(row=>row.speaker))];
  const current=speakers.length>1 && speakers.includes(ctx.state.speaker) ? ctx.state.speaker : null;
  for (const row of cards) row.node.hidden=current!==null && row.speaker!==current;
  const filters = [null,...speakers].map((speaker,index)=>button(speaker ?? "全部",()=>{
    ctx.state.speaker=speaker;
    filters.forEach((btn,i)=>btn.setAttribute("aria-pressed",String(i===index)));
    for (const row of cards) {
      row.node.hidden = speaker!==null && row.speaker!==speaker;
      if (row.node.hidden) row.node.querySelectorAll?.("audio").forEach(player=>player.pause());
    }
  },{"aria-pressed":String(speaker===current)}));
  return e("section",{className:"panel song-view"},
    sectionTitle("对白与配音",null,cards.length ? e("span",{className:"muted"},
      `${speakers.length} 位说话人 · ${cards.length} 镜`,` · 待试听 ${cards.filter(row=>row.pending).length} 镜 · 录音绑定 ${cards.filter(row=>row.recording).length} 镜`) : null),
    speakers.length>1 ? e("div",{className:"song-switch",role:"group","aria-label":"按说话人筛选"},filters) : null,
    cards.length ? cards.map(row=>row.node) : e("p", {className:"muted"}, "当前没有需要配音的已登记镜头。"));
}

export function renderDialogueStage(ctx) {
  return dialogueOverview(ctx);
}

export function renderConcept(ctx) {
  return creativeView(ctx.state.snapshot);
}

export function renderSoundtrackStage(ctx) {
  return e("div",{},sectionTitle("配乐与音效","逐镜视频质检通过后，按画面节奏和对白空隙安排配乐、环境声与音效。"),
    soundtrackControls(ctx,ctx.state.snapshot),
    e("details",{className:"panel section-gap"},e("summary",{},"音乐与音效候选"),
      musicRecipe(ctx), musicCandidates(ctx)));
}

export function renderMusic(ctx) {
  if (ctx.state.snapshot.kind==="mv") return listeningView(ctx);
  if (["comic","animation"].includes(ctx.state.snapshot.kind)) return e("div", {},
    sectionTitle("声音与配乐", "漫剧按已确认的镜头和对白安排配乐、片头片尾与音效，不使用整首 MV 歌词分镜。"),
    dialogueOverview(ctx),
    musicRecipe(ctx),
    musicCandidates(ctx), soundtrackControls(ctx,ctx.state.snapshot));
  return e("div", {}, sectionTitle("音乐与节拍", "查看音乐候选、试听、当前定稿及乐句分镜。"),
    musicRecipe(ctx),
    musicCandidates(ctx));
}
