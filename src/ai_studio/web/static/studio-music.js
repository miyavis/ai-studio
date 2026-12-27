import {
  button, details, element as e, empty, formatTime, labeled, list,
  media, record, sectionTitle, selectInput, status, val,
} from "./studio-dom.js";

import {soundtrackControls} from "./studio-soundtrack.js";
import {audioConfirm} from "./studio-audio-confirm.js";
import {analysisControls} from "./studio-music-analysis.js";
import {loraControls} from "./studio-music-lora.js";
import {orderedShots} from "./studio-order.js";

const SHA = /^[0-9a-f]{64}$/;
const ID = /^[0-9a-f]{32}$/;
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

function generateControls(ctx) {
  const snapshot = ctx.state.snapshot;
  const routes = list(snapshot.music?.routes);
  const pick = selectInput(routes.map(r => [r.route_id, val(r.label ?? r.route_id)]), routes[0]?.route_id);
  const mode = selectInput([], null);
  const seed = e("input", {type:"number", min:"0", max:String(Number.MAX_SAFE_INTEGER), step:"1",
    placeholder:"留空由生产流程决定"});
  const original = e("input", {type:"checkbox"});
  const license = e("input", {type:"checkbox"});
  const description = e("div", {className:"muted"});
  const loraHost = e("div");
  const edit = button("编辑音乐提示词与歌词", () => {
    if (route()) editRecipe(ctx, snapshot, route(), mode.value);
  });
  const check = button("只预检模型和节点", () => send(false));
  const render = button("生成一个候选", () => send(true), {primary:true});
  function route() {return routes.find(row => row.route_id === pick.value) ?? routes[0];}
  function update() {
    const chosen = route();
    original.checked = license.checked = false;
    const modes = list(chosen?.modes).filter(m => Object.hasOwn(MODE, m));
    mode.replaceChildren(...modes.map(m => e("option", {value:m, text:MODE[m]})));
    mode.value = modes[0] ?? "";
    description.replaceChildren(...[
      e("p", {}, "目录收录不代表本机可用；请先做节点和权重预检。"),
      chosen?.duration_semantics ? e("p", {}, val(chosen.duration_semantics)) : null,
      chosen?.route_id === "ace-music-flash" ?
        e("p", {}, "由 ", external("ACE Music", "https://acemusic.ai"), " 提供这一生成路线。") : null,
      chosen?.route_id === "minimax-music-3" ?
        e("p", {}, external("MiniMax-Music3", "https://huggingface.co/MiniMaxAI/MiniMax-Music3"),
          " 为 AI 生成；审核发布时保留适用的 AI 标识。") : null,
      e("div", {className:"actions"}, external(`${val(chosen?.label, "模型")} 许可`, chosen?.license_url),
        external("官方工作流", chosen?.template_url), external("权重说明", chosen?.weights_url)),
      details("所需权重", chosen?.weights),
    ].filter(Boolean));
    loraHost.replaceChildren(loraControls(ctx, snapshot, chosen, mode.value));
    edit.disabled = check.disabled = !modes.length;
    render.disabled = !modes.length;
  }
  function send(generating) {
    const chosen = route();
    const n = seed.value.trim() === "" ? null : Number(seed.value);
    if (!chosen || !list(chosen.modes).includes(mode.value) ||
      (n !== null && (!Number.isSafeInteger(n) || n < 0))) {
      ctx.notify("请选择一个受支持的模型、用途和有效种子。", "warn");
      return;
    }
    if (generating && (!original.checked || !license.checked)) {
      ctx.notify("请先明确原创用途，并核对所选模型的独立许可。", "warn");
      return;
    }
    const payload = {type:generating ? "music_render" : "music_preflight", route_id:chosen.route_id, mode:mode.value,
      seed:n, ...(generating ? {confirm_original:true, accept_license:true} : {})};
    void ctx.run("jobs", payload, {revision:snapshot.revision, stateRevision:snapshot.state_revision,
      message:generating ? "只提交一个音乐候选。结果需要试听和确认，不会自动定稿。" :
        "已提交只读预检，结果见生产监控；不会下载文件或提交生成。"});
  }
  pick.addEventListener("change", update);
  mode.addEventListener("change", () => loraHost.replaceChildren(loraControls(ctx, snapshot, route(), mode.value)));
  update();
  return e("article", {className:"panel"},
    e("h3", {}, "本机生成候选"), routes.length ? [
      e("div", {className:"inline-fields"}, labeled("模型", pick), labeled("用途", mode), labeled("种子", seed)),
      description,
      e("label", {className:"check-row"}, original, "这次只生成原创音乐或音效。"),
      e("label", {className:"check-row"}, license, "我已核对当前模型许可，并接受与本用途相关的条件。"),
      e("div", {className:"actions"}, edit, check, render), loraHost,
    ] : empty("没有可选择的模型路线", "刷新工程或检查本机音乐模块。"));
}

function editRecipe(ctx, snapshot, route, mode) {
  const values = record(snapshot.project?.music);
  const fields = [
    ["tags", "曲风、人声、乐器与情绪", "text", ""],
    ["tags_extra", "补充音乐提示词", "text", ""],
    ["lyrics", "原创歌词（器乐可填 [Instrumental]）", "area", mode === "song" ? "" : "[Instrumental]"],
    ["duration", "目标时长（秒）", "number", ""],
    ["bpm", "节拍 BPM（0 表示未指定）", "number", 0],
    ["keyscale", "调式", "text", ""],
  ].map(([key, label, type, fallback]) => ({
    key, label, type,
    input:e(type === "area" ? "textarea" : "input", {
      ...(type !== "area" ? {type} : {}),
      value:String(values[key] ?? fallback), step:type === "number" ? "any" : null,
    }),
  }));
  const save = button("校验并保存", async () => {
    const payload = {};
    for (const {key,type,input} of fields) {
      if (type === "number" && (!input.value.trim() || !Number.isFinite(Number(input.value)))) {
        ctx.notify("时长与 BPM 需要有效数字。", "warn");
        return;
      }
      payload[key] = type === "number" ? Number(input.value) : input.value;
    }
    save.disabled = true;
    if (await ctx.run("action", {type:"edit_music_recipe", route_id:route.route_id, mode, fields:payload},
      {revision:snapshot.revision, message:"音乐草稿已保存；不自动生成，也不改变现有候选文件。"})) ctx.closeDialog();
    else save.disabled = false;
  }, {primary:true});
  ctx.openDialog(`音乐草稿 · ${val(route.label)}`, [
    e("p", {className:"muted"}, "只修改项目内的音乐配方。改动相关提示词后，基于旧配方生成的候选或定稿可能需要重新审批。"),
    ...fields.map(({label,input}) => labeled(label,input)), e("div", {className:"actions"}, save),
  ]);
}

function importController(ctx) {
  const {snapshot, projectId} = ctx.state;
  const sources = list(snapshot.media).filter(x => x.kind === "audio" &&
    /\.(flac|wav|mp3)$/i.test(x.path ?? "") && x.size <= 128 * 1024 * 1024 && !/^output\/(music|soundtrack)\//.test(x.path));
  const picker = selectInput(sources.map(x => [x.path, x.path]), sources[0]?.path);
  return e("article", {className:"panel"}, e("h3", {}, "导入已有授权音频"),
    sources.length ? [labeled("项目内音频", picker), e("div", {className:"actions"},
      button("核对并试听", async () => {
        const path = picker.value;
        if (!sources.some(item => item.path === path)) return;
        try {
          const source = await ctx.api("/api/music/source", {project:projectId, path});
          if (ctx.state.projectId !== projectId || ctx.state.snapshot?.revision !== snapshot.revision || !validAudio(source)) return;
          confirmImport(ctx, source, snapshot.revision);
        } catch (error) {ctx.notify(error.message, "bad");}
      }))] : e("p", {className:"muted"}, "将你拥有使用权的 WAV、FLAC 或 MP3 放进项目的 audio 文件夹，再刷新。"),
  );
}


function confirmImport(ctx, source, revision) {
  const mode = selectInput(Object.entries(MODE), "song");
  audioConfirm(ctx, "确认导入这份本机音频", source, "导入候选", [labeled("用途", mode)],
    () => ctx.run("action", {type:"music_import", path:source.relpath, sha256:source.sha256,
      mode:mode.value, authorized:true}, {revision, message:"音频已登记为候选，尚未设为工程定稿。"}));
}

function confirmAbandon(ctx, row, snapshot) {
  const checked = e("input", {type:"checkbox"});
  const reason = e("input", {type:"text", maxlength:"300", placeholder:"为何本地结束该尝试"});
  const submit = button("只结束本地记录", async () => {
    if (!checked.checked || !reason.value.trim()) {
      ctx.notify("请先核对原作业，并写明原因。", "warn");
      return;
    }
    submit.disabled = true;
    if (await ctx.run("action", {type:"music_abandon", candidate_id:row.candidate_id,
      pending_sha256:row.pending_sha256, checked_queue_history:true, reason:reason.value.trim()},
      {revision:snapshot.revision, message:"该尝试已在本地结束。没有取消远端作业、没有重投，也没有批准音频。"})) {
      ctx.closeDialog();
    } else submit.disabled = false;
  }, {primary:true});
  ctx.openDialog("确认结束这个未确认尝试？", [
    e("p", {className:"muted"}, "通常先尝试只读恢复。只有在核对原本机 ComfyUI 队列与历史后仍无法继续时使用。"
      + "这只结束工程中的本地记录，不会取消远端任务，也不会重新提交。"),
    e("p", {className:"path-label"}, row.candidate_id),
    e("label", {className:"check-row"}, checked, "我已核对原队列与历史，理解作业仍可能存在。"),
    labeled("结束原因", reason), e("div", {className:"actions"}, submit),
  ]);
}

function musicCandidates(ctx) {
  const {snapshot, projectId} = ctx.state;
  const model = record(snapshot.music);
  const selected = model.selected;
  const oldApproval = model.active_approval_id ?? selected?.approval_id ?? null;
  const rows = list(model.candidates);
  return e("section", {className:"panel section-gap"},
    sectionTitle("试听与定稿", ctx.viewer?"查看当前音频候选、已记录定稿和候选试听。":"批准只锁定这个项目的音频版本。更换定稿会使依赖旧音频的时间轴和生产审批失效。"),
    e("div", {className:"tag-row"}, status(selected ? "approved" : oldApproval ? "stale" : "missing"),
      e("span", {}, selected ? `当前定稿：${val(selected.route_id)} · ${formatTime(selected.duration)}` : "尚无可用定稿")),
    model.reason ? e("p", {className:"muted"}, val(model.reason)) : null,
    rows.length ? e("div", {className:"card-grid section-gap"}, rows.slice(0, 100).map(row => {
      const audio = listen(projectId, row, "none");
      const current = selected?.candidate_id === row.candidate_id;
      const choose = !current && !row.stale && row.mode !== "sfx" && row.state === "ready" && audio && ID.test(row.candidate_id);
      const pending = ["submitted","unconfirmed"].includes(row.state) && ID.test(row.candidate_id);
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
        !ctx.viewer && choose ? e("div", {className:"actions"}, button(oldApproval ? "替换项目定稿" : "选为项目定稿", () =>
          audioConfirm(ctx, oldApproval ? "确认替换定稿？" : "确认锁定歌曲？", row, "明确批准",
            [e("p", {className:"muted"}, oldApproval ?
              "现有依赖上一版音频的时间轴和生产审批将失效；历史候选不会删除。" : "之后可基于此原音制作时间轴。")],
            () => ctx.run("action", {type:"music_approve", candidate_id:row.candidate_id, sha256:row.sha256,
              replace:oldApproval !== null, expected_approval_id:oldApproval},
            {revision:snapshot.revision, message:"已锁定当前音频版本。还需要核对时间轴。"})))) : null,
        !ctx.viewer && pending ? e("div", {className:"actions"}, button(row.state === "submitted" ? "恢复原已提交作业" : "仅查询历史并尝试恢复", () =>
          ctx.ask("恢复这条音乐作业？", "只查询已有原作业，不会再发生成请求。", "恢复原作业",
            () => ctx.run("jobs", {type:"music_recover", candidate_id:row.candidate_id},
              {revision:snapshot.revision, stateRevision:snapshot.state_revision}))),
          SHA.test(row.pending_sha256 ?? "") ? button("本地结束（人工核对后）", () => confirmAbandon(ctx, row, snapshot)) : null) : null,
        ["unconfirmed","interrupted"].includes(row.state) ? e("small", {}, ctx.viewer?"提交或结果仍未确认，原作业尚待核验。":"提交或结果未确认。请核对原回执与 ComfyUI 历史，不要直接重投。") : null);
    })) : empty("暂无候选", ctx.viewer?"尚无可试听的音乐候选记录。":"按上方模型生成一个候选或导入授权音频。"));
}

const cueSpecs = {
  sections:["歌曲章节", [["id","段落 ID"],["label","标题"],["start_seconds","起秒",1],["end_seconds","止秒",1]]],
  phrases:["乐句窗口", [["id","乐句 ID"],["label","标题"],["start_seconds","起秒",1],["end_seconds","止秒",1]]],
  captions:["歌词 / 字幕", [["start_seconds","起秒",1],["end_seconds","止秒",1],["text","字幕"]]],
  markers:["拍点与情绪标记", [["time","时间（秒）",1],["label","标签"],["kind","类型","cue"]]],
};

function editRows(key, existing) {
  const [label, spec] = cueSpecs[key];
  const host = e("div", {className:"row-list"});
  const rows = [];
  const add = row => {
    if (rows.length >= MAX_CUES) return;
    const inputs = spec.map(([field, caption, numeric]) => {
      const input = numeric === "cue" ? selectInput(Object.entries(CUE), row[field] ?? "beat") :
        e("input", {type:numeric ? "number" : "text", min:numeric ? "0" : null,
          step:numeric ? "any" : null, value:row[field] == null ? "" : String(row[field])});
      return {field, numeric, caption, input};
    });
    const item = e("div", {className:"inline-fields cue-row"},
      inputs.map(({caption,input}) => labeled(caption, input)), button("移除", () => {
        const idx = rows.findIndex(current => current.item === item);
        if (idx !== -1) rows.splice(idx, 1);
        item.remove();
      }));
    rows.push({item, inputs});
    host.append(item);
  };
  for (const row of existing) add(record(row));
  return {element:e("section", {className:"panel"}, e("h3", {}, label), host,
    e("div", {className:"actions"}, button("添加一行", () => add({})))), read:() => rows.map(({inputs}) =>
    Object.fromEntries(inputs.flatMap(({field,numeric,input}) => {
      const value = input.value.trim();
      if (!value && field === "label" && key !== "markers") return [];
      if (numeric === 1 && (!value || !Number.isFinite(Number(value)))) throw new Error(`${label}需要有效时间。`);
      return [[field, numeric === 1 ? Number(value) : value]];
    })))};
}

function editTimeline(ctx) {
  const snap = ctx.state.snapshot;
  const selected = snap.music.selected;
  if (!selected || !ID.test(selected.approval_id ?? "")) return;
  const production = record(snap.project?.production);
  const authored = record(production.timeline);
  const arrays = {sections:list(production.flow?.sections), phrases:list(authored.phrases),
    markers:list(authored.markers), captions:list(authored.captions)};
  if (Object.values(arrays).some(items => items.length > MAX_CUES)) {
    ctx.notify("时间轴条目超过网页编辑上限。请通过导演台命令行核对。", "warn");
    return;
  }
  const editors = Object.fromEntries(Object.entries(arrays).map(([key,rows]) => [key, editRows(key, rows)]));
  const durations = list(snap.shots).map(shot => [String(shot.shot_id),
    e("input", {type:"number", min:"4", max:"15", step:"any", value:val(shot.duration, "")})]);
  const legacy = production.flow?.audio != null || snap.project?.music?.source_file != null;
  const removeLegacy = e("input", {type:"checkbox"});
  const save = button("校验并保存", async () => {
    save.disabled = true;
    try {
      const fields = Object.fromEntries(Object.entries(editors).map(([key, editor]) => [key, editor.read()]));
      const shot_durations = Object.fromEntries(durations.map(([id,input]) => {
        if (!input.value.trim() || !Number.isFinite(Number(input.value))) throw new Error(`镜头 ${id} 需要有效时长。`);
        return [id, Number(input.value)];
      }));
      const saved = await ctx.run("action", {type:"edit_music_timeline", fields:{...fields, shot_durations, remove_legacy_audio_mirrors:legacy && removeLegacy.checked},
        approval_id:selected.approval_id}, {revision:snap.revision, message:"时间轴草稿已保存；批准之前不会开始视觉生产。"});
      if (saved) ctx.closeDialog();
    } catch (error) {ctx.notify(error.message, "warn");}
    finally {save.disabled = false;}
  }, {primary:true});
  ctx.openDialog("编辑歌曲时间轴", [
    e("p", {className:"muted"}, "章节需首尾相接覆盖歌曲全长。字幕与镜头可独立编排；分镜镜长应合计为已选音轨的长度。"),
    e("section", {className:"panel"}, e("h3", {}, "正式镜头时长（秒）"),
      e("div", {className:"inline-fields"}, durations.map(([id,input]) => labeled(`镜头 ${id}`,input)))),
    legacy ? e("label", {className:"check-row"}, removeLegacy,
      "只以当前定稿为准：移除工程中的旧音轨路径镜像（不删除素材文件）。") : null,
    ...Object.values(editors).map(editor => editor.element),
    e("div", {className:"actions"}, save),
  ]);
}

function timedRows(label, entries, jump, titleFor) {
  return list(entries).length ? e("section", {},
    e("h3", {}, label), e("ol", {className:"timeline"}, entries.slice(0, 120).map(row => {
      const start = row.start_seconds ?? row.time;
      const end = row.end_seconds;
      const title = val(titleFor(row), "时间点");
      return e("li", {}, e("time", {}, formatTime(start), Number.isFinite(end) ? `–${formatTime(end)}` : ""),
        Number.isFinite(start) ? button(title, () => jump(start)) : e("span", {}, title));
    })), entries.length > 120 ? e("small", {}, `共 ${entries.length} 条，预览前 120 条。`) : null) : null;
}

function musicTimeline(ctx) {
  const {snapshot, projectId} = ctx.state;
  const mode = snapshot.music_timeline;
  const timeline = mode?.timeline;
  const selected = snapshot.music?.selected;
  if (snapshot.kind !== "mv") return null;
  const audio = listen(projectId, selected);
  function jump(start) {
    if (!audio || !Number.isFinite(audio.duration)) return;
    audio.currentTime = Math.max(0, Math.min(start, audio.duration));
  }
  const canEdit = !ctx.viewer && mode?.status !== "disabled" && selected;
  const canApprove = !ctx.viewer && mode?.status === "needs_approval" && SHA.test(timeline?.timeline_id ?? "");
  const approval = canApprove ? button("核对并批准时间轴", () => ctx.ask("批准当前时间轴？",
    `核对所选音轨与节拍、镜头和字幕后，确认批准版本 ${timeline.timeline_id.slice(0,12)}；不会自动提交渲染。`,
    "批准确切版本", () => ctx.run("action", {type:"music_timeline_approve", timeline_id:timeline.timeline_id},
      {revision:snapshot.revision})), {primary:true}) : null;
  return e("section", {className:"panel section-gap"},
    sectionTitle("乐句、节拍和分镜", ctx.viewer?"查看已有音轨章节、节拍、歌词与画面时窗。":"章节、节拍、歌词与画面分开编排。不要为了凑歌词行数强制切镜。"),
    e("div", {className:"tag-row"}, status(mode?.status), mode?.reason ? e("span", {className:"muted"}, val(mode.reason)) : null),
    canEdit || approval ? e("div", {className:"actions"}, canEdit ? button("编辑时间轴", () => editTimeline(ctx)) : null, approval) : null,
    timeline ? [audio ? e("div", {className:"media-frame audio section-gap"}, audio) : null,
      e("div", {className:"timeline-layout section-gap"},
        timedRows("章节", timeline.sections, jump, r => r.label ?? r.id),
        timedRows("乐句", timeline.phrases, jump, r => r.label ?? r.id),
        timedRows("拍点与情绪", timeline.markers, jump, r => r.label),
        timedRows("歌词 / 字幕", timeline.captions, jump, r => r.text),
        timedRows("正式镜头", timeline.shots, jump, r => `镜头 ${r.shot_id}`)),
      e("p", {className:"path-label"}, timeline.timeline_id)] : mode?.status === "disabled"
      ? e("p", {className:"muted"}, ctx.viewer?"歌曲时间轴尚未启用。":"在生产监控初始化导演台后，此处可编辑歌曲时间轴。")
      : e("p", {className:"muted"}, ctx.viewer ? (selected?"当前定稿尚无可核验时间轴。":"授权音频定稿尚未记录。") : selected ? "可保留草稿，先修正章节覆盖或镜长。" : "先试听并锁定一首完整授权音频。"));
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
      e("details",{className:"panel"},e("summary",{},"音乐分析草稿"),analysisControls(ctx,snapshot)) : null);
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
    const recording = ctx.viewer && voiceRecording(ctx.state.projectId,files.get(audio?.path),audio);
    const windows = list(bound?.windows).map(w=>`${w.start_seconds}–${w.end_seconds} 秒`);
    const mode = {voiceover:"画外音",dialogue:"对白",singing:"演唱"}[dialogue.mode];
    const label="镜 "+String(shot.shot_id).padStart(2,"0");
    const node = e("article",{className:"voice-line","data-view-key":`voice-${shot.shot_id}`},
      e("div",{},ctx.showShot && Number.isInteger(shot.shot_id) ?
        button(label,()=>ctx.showShot(shot.shot_id),{title:"查看分镜"}) : e("small",{},label),e("strong",{},speaker)),
      e("div",{},e("p",{},val(shot.narration,"未登记台词")),
        e("small",{},[mode,lines(shot.emotion),shot.duration>0?`镜长 ${shot.duration} 秒`:null,
          audio?.approved && audio.duration_seconds>0 ? `录音片段 ${audio.duration_seconds} 秒` : null].filter(Boolean).join(" · ")),
        ctx.viewer && windows.length ? e("small",{},"已记录发声时窗 · ",windows.join("、")) : null),
      ctx.viewer ? recording || e("small",{},audio?"录音未核验":"暂无录音") : null);
    return {node,speaker,recording};
  });
  const speakers = [...new Set(cards.map(row=>row.speaker))];
  const current=speakers.length>1 && speakers.includes(ctx.state.speaker) ? ctx.state.speaker : null;
  for (const row of cards) row.node.hidden=current!==null && row.speaker!==current;
  const filters = [null,...speakers].map((speaker,index)=>button(speaker ?? "全部",()=>{
    ctx.state.speaker=speaker;
    filters.forEach((btn,i)=>btn.setAttribute("aria-pressed",String(i===index)));
    for (const row of cards) {
      row.node.hidden = speaker!==null && row.speaker!==speaker;
      if (row.node.hidden) row.node.querySelector?.("audio")?.pause();
    }
  },{"aria-pressed":String(speaker===current)}));
  return e("section",{className:"panel song-view"},
    sectionTitle("对白与配音",null,cards.length ? e("span",{className:"muted"},
      `${speakers.length} 位说话人 · ${cards.length} 镜`,ctx.viewer?` · 录音绑定 ${cards.filter(row=>row.recording).length} 镜`:"") : null),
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
    e("details",{className:"panel section-gap"},e("summary",{},ctx.viewer?"音乐与音效候选":"音乐、音效候选与授权导入"),
      ctx.viewer ? musicRecipe(ctx) : e("div",{className:"timeline-layout"},generateControls(ctx),importController(ctx)), musicCandidates(ctx)));
}

export function renderMusic(ctx) {
  if (ctx.viewer && ctx.state.snapshot.kind==="mv") return listeningView(ctx);
  if (["comic","animation"].includes(ctx.state.snapshot.kind)) return e("div", {},
    sectionTitle("声音与配乐", "漫剧按已确认的镜头和对白安排配乐、片头片尾与音效，不使用整首 MV 歌词分镜。"),
    dialogueOverview(ctx),
    ctx.viewer ? musicRecipe(ctx) : e("div", {className:"timeline-layout"}, generateControls(ctx), importController(ctx)),
    musicCandidates(ctx), soundtrackControls(ctx,ctx.state.snapshot));
  return e("div", {}, sectionTitle("音乐与节拍", ctx.viewer?"查看音乐候选、试听、当前定稿及乐句分镜。":"候选生成、试听、显式定稿和乐句分镜。"),
    ctx.viewer ? musicRecipe(ctx) : e("div", {className:"timeline-layout"}, generateControls(ctx), importController(ctx)),
    musicCandidates(ctx), analysisControls(ctx,ctx.state.snapshot), musicTimeline(ctx), soundtrackControls(ctx,ctx.state.snapshot));
}
