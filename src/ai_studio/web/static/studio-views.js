import {
  button, details, element as e, empty, fact, formatBytes, formatTime, labeled, list,
  media, own, record, same, sectionTitle, selectInput, status, val,
} from "./studio-dom.js";

const MEDIA_FILTERS = [["all","全部"],["image","图片"],["audio","音频"],["video","视频"]];
const ROLE = {source:"源素材", output:"已有产物", voice:"配音", keyframe:"关键帧",
  quality_candidate:"镜头候选", asset_candidate:"素材候选", production_candidate:"正式候选", storyboard:"分镜证据"};
const PARAMS = [
  ["duration","镜头时长（秒）","0.1","120","0.01"],
  ["seed","正式镜头种子","0",String(Number.MAX_SAFE_INTEGER),"1"],
  ["width","画面宽度","64","2048","16"],
  ["height","画面高度","64","2048","16"],
  ["control_strength","控制强度","0.01","10","0.01"],
  ["control_start_percent","控制起点","0","1","0.01"],
  ["control_end_percent","控制终点","0","1","0.01"],
];
const PROMPTS = [
  ["keyframe_t2i_prompt","首帧提示词"], ["keyframe_end_t2i_prompt","尾帧提示词"], ["h3_motion_prompt","动作／运镜提示词"],
];
const QUALITY_STAGES = [["anchor","角色锚点"],["preview","低成本预览"],["image","首帧"],["tail","尾帧"],["video","视频"]];

export function shotLabel(shot) {
  const id = shot.shot_id;
  return `镜头 ${Number.isInteger(id) ? String(id).padStart(2, "0") : val(id)}`;
}

export function taskRows(snapshot) {
  return list(snapshot.asset_tasks?.tasks).filter(task => task?.task_id != null);
}

function editableTasks(snapshot) {
  // Authored requirement must be unique; the write boundary independently verifies this.
  const tasks = taskRows(snapshot);
  const authored = list(snapshot.project?.production?.asset_tasks?.requirements);
  return tasks.flatMap(task => {
    if (typeof task.editable_prompt === "string") return [{...task, authored:task.editable_prompt}];
    const matches = authored.filter(req => same(req?.task_id, task.task_id));
    const prompt = matches.length === 1 ? matches[0].prompt : null;
    return typeof prompt === "string" ? [{...task, authored:prompt}] : [];
  });
}

function timelineRows(snapshot) {
  const storyboard = snapshot.storyboard?.timeline;
  const flow = snapshot.flow?.intent?.timeline;
  if (list(storyboard?.shots).length) return [storyboard.shots, "已导出的分镜时间轴"];
  if (list(flow).length) return [flow, "项目流程内的时间轴"];
  if (list(flow?.markers).length) return [flow.markers, "项目音轨的时间标记"];
  if (list(flow?.shots).length) return [flow.shots, "项目流程内的时间轴"];
  return [[], "暂无既有时间轴"];
}

function timingCard(ctx, snapshot) {
  const [rows, description] = timelineRows(snapshot);
  const lyrics = snapshot.project?.music?.lyrics;
  const text = typeof lyrics === "string" ? lyrics : (list(lyrics).every(x => typeof x === "string") ? list(lyrics).join("\n") : "");
  const indexed = new Map(list(snapshot.media).map(item => [item.path, item]));
  const audioItem = indexed.get(snapshot.storyboard?.timeline?.audio ?? snapshot.flow?.intent?.soundtrack?.path);
  const player = audioItem?.kind === "audio" ? media(ctx.state.projectId, audioItem) : null;
  const frame = e("div", {className:"media-frame storyboard-frame"});
  const frameLabel = e("p", {className:"muted", role:"status"});
  let pendingSeek = null;
  function seek() {
    if (!player || !Number.isFinite(pendingSeek) || !Number.isFinite(player.duration)) return;
    try {player.currentTime = Math.max(0, Math.min(pendingSeek, player.duration));} catch { /* unavailable timing */ }
  }
  player?.addEventListener("loadedmetadata", seek);
  function show(row, label) {
    const item = indexed.get(row?.image);
    frame.replaceChildren(item?.kind === "image" ? media(ctx.state.projectId, item) :
      e("span", {className:"unavailable"}, "此镜没有已生成的可见分镜帧"));
    frameLabel.textContent = label;
  }
  const active = [];
  const timing = rows.slice(0, 512).map(row => {
    if (!row || typeof row !== "object") return null;
    const start = row.start ?? row.start_sec ?? row.start_seconds ?? row.at ?? row.time ?? row.time_sec;
    const end = row.end ?? row.end_sec ?? row.end_seconds;
    const label = row.shot_id != null ? shotLabel(row) : val(row.label ?? row.name ?? row.section, "时间标记");
    const content = [label, row.narration ?? row.lyric ?? row.text].filter(Boolean).join(" · ");
    const time = e("time", {}, Number.isFinite(end) ? `${formatTime(start)}–${formatTime(end)}` : formatTime(start));
    if (!row.image && (!player || !Number.isFinite(start))) return e("li", {}, time, e("span", {}, content));
    const jump = button(content, () => {
      for (const option of active) option.setAttribute("aria-pressed", String(option === jump));
      if (row.image || row.shot_id != null) show(row, label);
      pendingSeek = start;
      seek();
    }, {"aria-pressed":"false"});
    active.push(jump);
    return e("li", {}, time, jump);
  });
  const initial = rows.find(row => indexed.get(row?.image)?.kind === "image");
  if (initial) show(initial, initial.shot_id != null ? shotLabel(initial) : "分镜帧");
  else show(null, "");
  return e("div", {className:"timeline-layout section-gap"},
    e("article", {className:"panel"}, e("h3", {}, "时间轴"), e("p", {className:"muted"}, description),
      initial ? [frame, frameLabel] : null,
      player ? e("div", {className:"media-frame audio"}, player) : null,
      timing.length ? e("ol", {className:"timeline"}, timing) : null,
      rows.length > 512 ? e("small", {}, `仅显示前 512 条，共 ${rows.length} 条。`) : null),
    e("article", {className:"panel"}, e("h3", {}, "项目歌词"),
      text ? e("pre", {}, text) : e("p", {className:"muted"}, "项目未提供歌词，不自动推断。")));
}

export function renderMedia(ctx) {
  const {state} = ctx;
  const all = list(state.snapshot.media);
  const filtered = all.filter(row => state.mediaFilter === "all" || state.mediaFilter === row.kind);
  const visible = filtered.slice(0, state.mediaLimit);
  const content = e("div", {},
    sectionTitle("素材库", "浏览项目已有的图像、配音、音频和视频。"),
    e("div", {className:"media-filter", "aria-label":"素材类型"}, MEDIA_FILTERS.map(([value,label]) =>
      button(label, () => {state.mediaFilter = value; state.mediaLimit = 36; ctx.render();},
        {"aria-pressed":String(state.mediaFilter === value)}))),
    filtered.length ? e("div", {className:"card-grid"}, visible.map(item => {
      const player = media(state.projectId, item);
      return e("article", {className:"media-card"},
        e("div", {className:`media-frame ${item.kind === "audio" ? "audio" : ""}`},
          player ?? e("span", {className:"unavailable"}, "暂不支持在线预览")),
        e("h3", {}, val(item.name ?? item.path)),
        e("p", {className:"muted"}, [ROLE[item.role] ?? "素材", formatBytes(item.size)].filter(Boolean).join(" · ")),
        e("p", {className:"path-label"}, val(item.path)));
    })) : empty("没有符合筛选的素材", "生成或添加到项目后，这里会自动更新。"),
    filtered.length > visible.length ? e("div", {className:"actions"},
      button(`显示更多（已显示 ${visible.length} / ${filtered.length}）`,
        () => {state.mediaLimit += 36; ctx.render();})) : null,
    timingCard(ctx, state.snapshot));
  return content;
}

function routeBindings(snapshot, shot) {
  const cfg = record(snapshot.project?.production);
  const formal = list(snapshot.production?.shots).find(row => same(row?.shot_id, shot?.shot_id));
  const kind = record(shot.production);
  const route = kind.workflow ?? formal?.workflow_id ?? formal?.route?.workflow_id ??
    cfg.routes?.[String(shot.shot_id)] ?? cfg.routes?.default;
  return record(record(cfg.workflows)[route]?.bindings);
}

function shotModel(snapshot, shot) {
  const values = Object.fromEntries(PROMPTS.map(([field]) => [field, typeof shot[field] === "string" ? shot[field] : ""]));
  const bindings = routeBindings(snapshot, shot);
  const formal = snapshot.project?.production?.enabled === true;
  for (const [field] of PARAMS) {
    const actual = own(shot.production, field) ? shot.production[field] : shot[field];
    if (field === "duration" || (formal && own(bindings, field))) {
      values[field] = Number.isFinite(actual) ? String(actual) : "";
    }
  }
  if (!formal && snapshot.project?.quality?.enabled === true) {
    for (const [stage] of QUALITY_STAGES) {
      if (stage === "anchor") continue;
      values[`quality_seeds.${stage}`] = Number.isInteger(shot.quality_seeds?.[stage]) ? String(shot.quality_seeds[stage]) : "";
    }
  }
  return {key:`shot:${shot.shot_id}`, id:shot.shot_id, values,
    label:shotLabel(shot), action:"edit_shot", idField:"shot_id", shot};
}

export function editorModel(state) {
  if (!state.snapshot) return null;
  if (state.editorKind === "asset") {
    const tasks = editableTasks(state.snapshot);
    const task = tasks.find(row => same(row.task_id, state.editorId)) ?? tasks[0];
    return task ? {key:`asset:${task.task_id}`, id:task.task_id, idField:"task_id", action:"edit_asset_task",
      label:val(task.asset_id ?? task.task_id), values:{prompt:task.authored}} : null;
  }
  const shots = list(state.snapshot.shots).filter(shot => Number.isInteger(shot?.shot_id) && shot.shot_id > 0);
  const shot = shots.find(row => same(row.shot_id, state.editorId)) ?? shots[0];
  return shot ? shotModel(state.snapshot, shot) : null;
}

function fieldsFromDraft(model, draft) {
  const fields = {};
  for (const [field, value] of Object.entries(draft.values)) {
    if (draft.origin[field] === value) continue;
    if (!own(model.values, field)) throw new Error("此字段的配置已变化，请保留草稿并刷新后重试。");
    if (field.startsWith("quality_seeds.")) {
      if (!value) throw new Error("不能用空值移除已配置的种子。");
      (fields.quality_seeds ??= {})[field.split(".")[1]] = Number(value);
    } else if (PARAMS.some(row => row[0] === field)) {
      if (!value) throw new Error("数值不能为空，未修改的空字段不会提交。");
      fields[field] = Number(value);
    } else fields[field] = value;
  }
  return fields;
}

function editorForm(ctx, model) {
  const {state} = ctx;
  const draft = ctx.getDraft(model);
  const stale = state.snapshot.revision !== draft.revision;
  const changed = Object.keys(draft.values).filter(key => draft.values[key] !== draft.origin[key]);
  const save = e("button", {type:"submit", className:"button primary", disabled:stale || !changed.length}, "保存当前项");
  const reset = button("放弃这项草稿", () => {ctx.dropDraft(model); ctx.notify("已放弃这项草稿。"); ctx.render();},
    {disabled:!changed.length});
  const dirty = e("span", {id:"editor-dirty", className:"muted"}, changed.length ? "有未保存修改" : "没有待保存修改");
  function bind(input, field) {
    input.addEventListener("input", () => {
      draft.values[field] = input.value;
      const touched = Object.keys(draft.values).some(key => draft.origin[key] !== draft.values[key]);
      save.disabled = stale || state.snapshot.revision !== draft.revision || !touched;
      reset.disabled = !touched;
      dirty.textContent = touched ? "有未保存修改" : "没有待保存修改";
    });
    return input;
  }
  const textFields = model.action === "edit_asset_task" ? [["prompt","素材提示词"]] : PROMPTS;
  const component = e("form", {className:"editor", on:{submit:async event => {
    event.preventDefault();
    if (state.snapshot.revision !== draft.revision) {
      ctx.notify("项目已变化，草稿仍保留。请先核对当前版本。", "warn");
      return;
    }
    try {
      const fields = fieldsFromDraft(model, draft);
      if (!Object.keys(fields).length) return;
      await ctx.run("action", {type:model.action, [model.idField]:model.id, fields},
        {revision:draft.revision, quiet:true, onSuccess:() => {
          ctx.dropDraft(model);
          ctx.notify(`已保存 ${model.label}；不会自动批准或开始生成。`);
        }});
    } catch (error) { ctx.notify(error.message, "bad"); }
  }}},
    stale ? e("div", {className:"conflict", role:"alert"}, e("p", {}, "项目版本发生变化，请核对当前文件；草稿仍保留。"),
      details("核对当前项目字段", Object.fromEntries(changed.map(key => [key, model.values[key] ?? null]))),
      button("以当前版本为基准保留我的修改", () => {ctx.rebaseDraft(model); ctx.render();})) : null,
    textFields.map(([field, label]) => labeled(label,
      bind(e("textarea", {name:field, spellcheck:"false", value:draft.values[field] ?? ""}), field))),
    e("div", {className:"inline-fields"}, PARAMS.filter(([field]) => own(model.values, field)).map(([field,label,min,max,step]) =>
      labeled(label, bind(e("input", {type:"number", name:field, min, max, step, value:draft.values[field] ?? ""}), field)))),
    e("div", {className:"inline-fields"}, QUALITY_STAGES.filter(([stage]) => own(model.values, `quality_seeds.${stage}`)).map(([stage,label]) => {
      const field = `quality_seeds.${stage}`;
      return labeled(`${label}种子`, bind(e("input", {type:"number", min:"1", max:"4294967295", step:"1", name:field,
        value:draft.values[field] ?? ""}), field));
    })),
    e("div", {className:"actions"}, save, reset, dirty),
    e("small", {}, "只提交当前项里改过的字段。渲染、选中候选和批准是独立步骤。"));
  return component;
}

export function renderShots(ctx) {
  const {state} = ctx;
  const model = editorModel(state);
  const rows = state.editorKind === "asset" ? editableTasks(state.snapshot).map(task => [task.task_id, val(task.asset_id ?? task.task_id)]) :
    list(state.snapshot.shots).filter(shot => Number.isInteger(shot?.shot_id) && shot.shot_id > 0)
      .map(shot => [shot.shot_id, [shotLabel(shot), shot.title].filter(Boolean).join(" · ")]);
  const selector = selectInput([["shot","镜头"],["asset","可编辑素材"]], state.editorKind, {
    id:"editor-kind", "aria-label":"提示词编辑对象",
    on:{change:event => {state.editorKind = event.target.value; state.editorId = null; ctx.render();}},
  });
  return e("div", {}, sectionTitle("镜头与提示词", "先选对象，改稿不会影响其他镜头。"),
    e("div", {className:"editor-layout"},
      e("aside", {className:"panel", "aria-label":"选择编辑对象"}, selector,
        e("div", {className:"row-list section-gap"}, rows.map(([id,label]) =>
          button(label, () => {state.editorId = id; ctx.render();}, {"aria-current":String(same(model?.id, id))})))),
      e("article", {className:"panel"}, model ? [e("h3", {}, model.label), editorForm(ctx, model)] :
        empty(state.editorKind === "asset" ? "暂无可在此编辑的素材提示词" : "项目没有可编辑镜头",
          state.editorKind === "asset" ? "仅允许修改能够唯一定位的作者素材需求。" : "添加镜头后再来这里编辑。"))));
}
