import {stagePanel} from "./studio-stage.js";
import {
  button, details, element as e, empty, fact, formatBytes, formatTime, labeled, list,
  media, imageZoom, own, record, same, sectionTitle, selectInput, status, val,
} from "./studio-dom.js";

import {currentAssetCandidate} from "./studio-asset-state.js";
import {assetName, orderedAssets, orderedMedia, orderedShots, shotEvidence, candidateEvidence, exportedSelection, qcLabel, currentProductionTake} from "./studio-order.js";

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
  return orderedAssets(snapshot);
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
  const isMV = snapshot.kind === "mv";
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
  return e("div", {className:isMV ? "timeline-layout section-gap" : "section-gap"},
    e("article", {className:"panel"}, e("h3", {}, isMV ? "时间轴" : "分镜时间轴"), e("p", {className:"muted"}, !isMV && snapshot.storyboard?.formal_status !== "approved" ? description + "（未批准分镜预案）" : description),
      initial ? [frame, frameLabel] : null,
      player ? e("div", {className:"media-frame audio"}, player) : null,
      timing.length ? e("ol", {className:"timeline"}, timing) : null,
      rows.length > 512 ? e("small", {}, `仅显示前 512 条，共 ${rows.length} 条。`) : null),
    isMV ? e("article", {className:"panel"}, e("h3", {}, "项目歌词"),
      text ? e("pre", {}, text) : e("p", {className:"muted"}, "项目未提供歌词，不自动推断。")) : null);
}

export function assetDisplayName(task,snapshot) {return assetName(task,snapshot);}

// Render the author text through text nodes; support its ordinary bold spans
// without interpreting embedded HTML or speculative Markdown links.
function scriptInline(value) {
  return String(value ?? "").split(/(\*\*[^*\n]+\*\*)/).filter(Boolean).map(part =>
    part.startsWith("**") && part.endsWith("**") ? e("strong", {}, part.slice(2,-2)) : part);
}
function scriptNotes(value) {
  return String(value ?? "").split(/\r?\n\s*\r?\n/).filter(Boolean).map(part =>
    e("p", {className:"script-note"}, scriptInline(part)));
}

export function renderScreenplay(ctx) {
  const {snapshot} = ctx.state;
  const script = record(snapshot.project?.screenplay);
  const rows = list(script.shots).filter(item => item && typeof item === "object");
  if (!rows.length) return e("div", {}, sectionTitle("本集剧本", ctx.viewer ? "当前本集剧本与镜头顺序记录。" : "导演流程第一步：确认剧本与完整镜头顺序。"),
    empty("尚未登记剧本", "由创作 Agent 在本集工程登记 screenplay，之后可在这里阅读。"));
  const planned = new Map(list(snapshot.shots).filter(shot=>Number.isInteger(shot?.shot_id) && shot.shot_id>0)
    .map(shot => [String(shot.shot_id),shot]));
  const matchShot=row=>planned.get(String(row.number));
  const scenes = [...new Set(rows.map(row=>matchShot(row)?.scene_id).filter(name=>typeof name==="string" && name.trim()))];
  const scene=scenes.includes(ctx.state.scriptScene) ? ctx.state.scriptScene : "";
  const visible=scene ? rows.filter(row=>matchShot(row)?.scene_id===scene) : rows;
  return e("div", {},
    sectionTitle("本集剧本", ctx.viewer ? "按台本顺序阅读，点击镜号查看对应画面与提示词。" : "导演流程第一步：核对原台本，再确认人物、资产及其他制作阶段。",
      scenes.length ? selectInput([["","全部场景 · "+rows.length+" 镜"],...scenes.map(name=>[name,name])],scene,
        {"aria-label":"按台本场景筛选",className:"script-scenes",on:{change:event=>{
          ctx.state.scriptScene=event.target.value;
          ctx.render();
        }}}) : null),
    e("article", {className:"panel"}, e("h3", {}, val(script.title ?? snapshot.title)),
      e("p", {className:"muted"}, [`${rows.length} 镜`, Number.isFinite(script.duration_seconds) ? `${script.duration_seconds} 秒` : null,
        script.source ? `来源：${script.source}` : null].filter(Boolean).join(" · ")),
      ctx.viewer ? e("p",{className:"muted"},script.status==="review_required" ? "剧本尚未记录确认；当前仍为台本预案。" : ["confirmed","approved"].includes(script.status) ? "当前工程已记录剧本确认；不代表正式生产已批准。" : "当前剧本确认状态未核验。") : script.status === "review_required" ? e("p", {className:"muted"}, "剧本待确认。请阅读完整台本后向导演 Agent 明确确认，由 Agent 依据当前版本记录确认结果；此页只读，不会自动批准，也不代表既有素材已批准。") : e("p", {className:"muted"}, "此页只读。请与导演 Agent 核对台本版本和正式生产审批。"),
      details("原台本版本", script.source_sha256),
      script.notes ? scriptNotes(script.notes) : null,
      planned.size && planned.size !== rows.length ? e("p", {className:"muted"}, `当前工程仅登记 ${planned.size} 镜预案；下方 ${rows.length} 镜为完整原台本。`) : null),
    e("div", {className:"screenplay-list section-gap"}, visible.slice(0,512).map(row => {
      const shot=matchShot(row);
      const label="镜 "+String(row.number ?? "—").padStart(2,"0");
      const speaker=shot?.production?.dialogue?.speaker ?? shot?.speaker;
      return e("article", {className:"panel screenplay-row","data-view-key":"script:"+row.number},
        e("div", {className:"script-shot"}, shot && ctx.showShot ?
          button(label,()=>ctx.showShot(shot.shot_id),{title:"查看"+label+"的分镜与提示词"}) : e("strong",{},label),
          e("small", {}, val(row.time, "未标注"))),
        e("div",{},shot ? e("div",{className:"script-context"},
          shot.title ? e("strong",{},shot.title) : null,
          e("small",{},[shot.scene_id,...list(shot.cast)].filter(Boolean).join(" · "))) : null,
        e("p", {}, scriptInline(val(row.description))),
        shot?.narration ? e("p",{className:"script-line"},e("strong",{},speaker || "台词 / 旁白"),shot.narration) : null));
    })),
    visible.length>512 ? e("p",{className:"muted"},`当前显示前 512 / ${visible.length} 镜；完整台本仍保存在项目文件。`) : null,
    script.production_notes ? e("article", {className:"panel section-gap"}, e("h3", {}, "导演备注"),
      scriptNotes(script.production_notes)) : null);
}

const ASSET_GROUPS = [
  ["人物定妆与三视图", ["character","expression"]],
  ["服装", ["wardrobe"]],
  ["场景", ["scene"]],
  ["道具", ["prop"]],
  ["画风", ["style"]],
];

function assetTaskOverview(ctx) {
  const snapshot=ctx.state.snapshot;
  const tasks = taskRows(snapshot);
  if (!tasks.length) return null;
  const other = tasks.filter(task => !ASSET_GROUPS.some(([,kinds]) => kinds.includes(task.kind)));
  const groups = ASSET_GROUPS.map(([label,kinds]) => [label,tasks.filter(task => kinds.includes(task.kind))]);
  if (other.length) groups.push(["其他素材",other]);
  const candidateRows = list(snapshot.candidates).filter(row => row.type === "asset");
  return e("details", {className:"panel asset-index","data-view-key":"asset-index"},
    e("summary", {}, "素材制作清单",
      e("span",{className:"pill","data-tone":tasks.every(task=>task.status==="approved")?"good":"neutral"},
        tasks.filter(task=>task.status==="approved").length+" / "+tasks.length+" 已登记")),
    e("div", {className:"asset-task-groups"}, groups.filter(([,rows]) => rows.length).map(([label,rows]) =>
      e("article", {className:"asset-task-group"}, e("h3", {}, label),
        rows.map(task => {
          const candidates = candidateRows.filter(row => row.task_id === task.task_id);
          const current=candidates.filter(row=>currentAssetCandidate(task,row));
          const pendingReview=current.some(row=>row.status==="needs_review");
          const pendingRegistration=current.some(row=>["approved","promoted"].includes(row.status));
          const historical=candidates.some(row=>["approved","promoted"].includes(row.status)&&!current.includes(row));
          const note=pendingRegistration?"当前候选已批准，尚未登记":
            pendingReview?"当前候选待审核":historical&&task.status!=="approved"?"存在历史批准候选，当前效力未核验":null;
          const first=list(task.required_by).filter(id=>Number.isInteger(id)&&id>0).sort((a,b)=>a-b)[0];
          const label=assetDisplayName(task,snapshot);
          return e("div", {className:"asset-task-row","data-view-key":"task:"+task.task_id},
            e("span", {title:task.asset_id},label,
              first!=null ? e("small",{className:"asset-use muted"},"首次使用 · 镜 "+String(first).padStart(2,"0")) : null),
            status(task.status),
            note ? e("small", {className:"muted"}, note) : null);
        })))));
}

export function renderMedia(ctx) {
  const {state} = ctx, snapshot=state.snapshot;
  const rows=orderedMedia(snapshot);
  const comic=snapshot.kind!=="mv";
  const kinds={cast:["character","expression"],wardrobe:["wardrobe"],scene:["scene"],prop:["prop"]};
  const filters=[...MEDIA_FILTERS,...[["cast",comic?"角色":"人物"],["wardrobe","服装"],["scene","场景"],["prop","道具"]]
    .filter(([key])=>rows.some(row=>kinds[key].includes(row.task?.kind)))];
  const active=filters.some(([key])=>state.mediaFilter===key)?state.mediaFilter:"all";
  const filtered=rows.filter(row=>active==="all"||active===row.item.kind||kinds[active]?.includes(row.task?.kind));
  const primary=filtered.filter(row=>row.scope!=="historical" && row.task);
  const history=filtered.filter(row=>row.scope==="historical");
  const activeOther=filtered.filter(row=>row.scope!=="historical" && !row.task);
  const production=activeOther.filter(row=>row.candidate?.type==="production" || row.scope==="bound" ||
    ["production_candidate","quality_candidate","keyframe","storyboard","output"].includes(row.item.role) ||
    /^(?:output|keyframes)\//.test(row.item.path??""));
  const others=activeOther.filter(row=>!production.includes(row));
  const fallbackImages=!primary.length?production.filter(row=>row.item.kind==="image"):[];
  const outputItems=production.filter(row=>!fallbackImages.includes(row));
  const formal=taskRows(snapshot).length>0;
  const groups=ASSET_GROUPS.map(([name,kinds])=>[name,primary.filter(row=>kinds.includes(row.task?.kind))]);
  groups.push(["其他素材",primary.filter(row=>!ASSET_GROUPS.some(([,kinds])=>kinds.includes(row.task?.kind)))]);
  const shots=new Map(list(snapshot.shots).map(shot=>[shot.shot_id,shot]));
  function card(row) {
    const {item,candidate,task,scope}=row;
    const pinned=scope==="registered"?task?.reference?.sha256:candidate?.sha256;
    const exactItem=pinned?{...item,sha256:pinned}:item;
    const player=media(state.projectId,exactItem,{preload:"none"});
    const shot=candidate?.type==="production" ? shots.get(candidate.shot_id) : null;
    const stage={image:"首帧",tail:"尾帧",video:"视频"}[candidate?.stage];
    const title=shot?[shotLabel(shot),shot.title??shot.scene_id,stage].filter(Boolean).join(" · "):
      task?assetDisplayName(task,snapshot):val(candidate?.asset_id??item.name??item.path);
    const zoom=imageZoom(ctx,exactItem,player,title);
    const actions=!ctx.viewer&&candidate?ctx.assetCandidateActions(ctx,candidate):[];
    const label={registered:"正式登记",current:"当前候选",bound:"计划已绑定",historical:"历史候选"}[scope];
    return e("article",{className:"media-card","data-view-key":"media:"+item.path,"data-asset-scope":scope},
      e("div",{className:"media-frame "+(item.kind==="audio"?"audio":"")},
        player??e("span",{className:"unavailable"},"暂不支持在线预览")),
      e("h3",{},title),
      label?e("div",{className:"asset-card-state"},
        e("span",{className:"pill","data-tone":scope==="registered"?"good":scope==="current"?"warn":"neutral"},label),
        scope==="current"&&candidate?status(candidate.status):null):null,
      e("p",{className:"muted"},[ROLE[item.role]??"素材",formatBytes(item.size)].filter(Boolean).join(" · ")),
      zoom,shot && ctx.showShot ? button("查看分镜",()=>ctx.showShot(shot.shot_id)) : null,
      actions.length?e("div",{className:"actions"},actions):null,
      details("技术路径",item.path),
      scope==="historical"&&candidate?details("历史记录（非当前登记）",candidate.status):null);
  }
  const grid=rows=>e("div",{className:"card-grid asset-card-grid"},rows.slice(0,state.mediaLimit).map(card));
  const more=rows=>rows.length>state.mediaLimit?e("div",{className:"actions"},
    button("显示更多（已显示 "+state.mediaLimit+" / "+rows.length+"）",()=>{state.mediaLimit+=36;ctx.render();})):null;
  function collapsedPanel(key,label,items) {
    if (!items.length) return null;
    const body=e("div",{className:"section-gap"});
    let loaded=false;
    const load=()=>{if (!loaded) {loaded=true;body.replaceChildren(...[grid(items),more(items)].filter(Boolean));}};
    const panel=e("details",{className:"panel section-gap asset-history","data-view-key":key,
      on:{toggle:event=>{if(event.target.open) load();}}},e("summary",{},label),body);
    panel.restoreContents=load;
    return panel;
  }
  function historyPanel() {return collapsedPanel("asset-history","历史候选（"+history.length+"） · 不作为当前登记依据",history);}
  const shown=formal?primary:primary.concat(activeOther);
  return e("div",{},
    sectionTitle(comic?"角色定妆与场景":"视觉素材与媒体",comic?"按角色、服装和场景查找参考图。":"按人物、场景或媒体类型浏览。双击图片可放大。",
      e("span",{className:"muted"},shown.length+" 项 · 历史 "+history.length+" 项")),
    assetTaskOverview(ctx),
    e("div",{className:"media-filter","aria-label":"素材类型"},filters.map(([value,label])=>
      button(label,()=>{state.mediaFilter=value;state.mediaLimit=36;ctx.render();},{"aria-pressed":String(active===value)}))),
    formal ? [groups.filter(([,items])=>items.length).map(([label,items])=>e("section",{className:"section-gap asset-category"},
      e("h3",{},label+"（"+items.length+"）"),grid(items),more(items))),
      !primary.length&&!others.length&&!production.length?empty("没有符合筛选的当前素材","历史候选可在下方展开；生成或添加后这里会更新。"):null,
      others.length?e("section",{className:"section-gap asset-category"},e("h3",{},"其他工程媒体"),grid(others),more(others)):null,
      fallbackImages.length?e("section",{className:"section-gap asset-category"},e("h3",{},"现有镜头图片（非定妆资产）"),grid(fallbackImages),more(fallbackImages)):null,
      collapsedPanel("asset-production","镜头与成片产物（"+outputItems.length+"） · 非定妆资产",outputItems)]:
      shown.length?[grid(shown),more(shown)]:empty("没有符合筛选的当前素材","历史候选可在下方展开；生成或添加后这里会更新。"),
    historyPanel(),
    timelineRows(snapshot)[0].length ? e("details",{className:"panel section-gap asset-history","data-view-key":"storyboard"},
      e("summary",{},"分镜时间轴"),timingCard(ctx,snapshot)) : null);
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

function editorRows(state) {
  return state.editorKind === "asset" ? editableTasks(state.snapshot) :
    orderedShots(state.snapshot.shots).filter(shot => Number.isInteger(shot?.shot_id) && shot.shot_id > 0);
}

export function editorModel(state, rows = state.snapshot && editorRows(state)) {
  if (!state.snapshot) return null;
  if (state.editorKind === "asset") {
    const task = rows.find(row => same(row.task_id, state.editorId)) ?? rows[0];
    return task ? {key:`asset:${task.task_id}`, id:task.task_id, idField:"task_id", action:"edit_asset_task",
      label:val(task.asset_id ?? task.task_id), values:{prompt:task.authored}, task} : null;
  }
  const shot = rows.find(row => same(row.shot_id, state.editorId)) ?? rows[0];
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

function promptBlock(label, value) {
  const text = e("pre", {}, value || "未登记");
  const reply = e("small", {role:"status"});
  const copy = button("复制", async () => {
    try {
      await navigator.clipboard.writeText(value);
      reply.textContent = "已复制";
    } catch {
      globalThis.getSelection?.()?.selectAllChildren(text);
      reply.textContent = "请手动复制下方文本";
    }
  }, {"aria-label":"复制" + label});
  return e("section", {className:"shot-prompt"},
    e("div", {className:"head-line"}, e("h4", {}, label), value ? e("div", {className:"tag-row"}, reply, copy) : null),
    text);
}

export function shotContext(snapshot, shot, frame) {
  const mv = snapshot.kind === "mv";
  const music = snapshot.music_timeline?.timeline;
  const byId = row => same(row?.shot_id, shot.shot_id);
  const timing = (mv && list(music?.shots).find(byId)) || list(snapshot.flow?.intent?.timeline?.shots).find(byId) || frame;
  const start = timing?.start_seconds ?? timing?.start, end = timing?.end_seconds ?? timing?.end;
  const timed = Number.isFinite(start) && Number.isFinite(end) && end > start;
  const script = !mv && list(snapshot.project?.screenplay?.shots).find(row => same(row?.number, shot.shot_id));
  const time = timed ? formatTime(start) + " – " + formatTime(end) : script?.time;
  const info = [time, Number.isFinite(shot.duration) ? shot.duration + " 秒" : null, shot.title && shot.scene_id, ...list(shot.cast)];
  const overlaps = row => timed && row?.start_seconds < end && row?.end_seconds > start;
  if (mv) {
    const sections = list(music?.sections ?? snapshot.project?.production?.flow?.sections)
      .filter(row => list(timing?.section_ids).includes(row?.id) || overlaps(row));
    info.push(...sections.map(row => row.label ?? row.id));
  }
  const lines = mv ? list(music?.captions).filter(overlaps).map(row => row.text) : [];
  const speaker = shot.production?.dialogue?.speaker ?? shot.speaker;
  const evidence=shotEvidence(snapshot,shot.shot_id);
  const post=evidence?.postproduction_required;
  return e("div", {className:"shot-context"},
    e("p", {className:"muted"}, info.filter(Boolean).join(" · ")),
    lines.length ? e("p", {}, lines.join("\n")) : null,
    shot.description && shot.description!==script?.description ? e("p",{},scriptInline(shot.description)) : null,
    script?.description ? e("p", {}, scriptInline(script.description)) : null,
    shot.narration ? e("p", {}, [speaker, shot.narration].filter(Boolean).join(" · ")) : null,
    shot.post_note ? e("p",{className:"muted"},"导演后期备注："+val(shot.post_note)):null,
    typeof evidence?.visual_notes==="string"?e("p",{},"质检记录："+evidence.visual_notes):null,
    post?.action?e("p",{},"质检后期要求："+[post.target,post.action].filter(Boolean).join(" · ")):null);
}

function shotPreviews(ctx, model, frame) {
  const {projectId, snapshot} = ctx.state;
  if (snapshot.outline) return e("small", {role:"status"}, "正在核对媒体与时间轴…");
  const inventory = new Map(list(snapshot.media).map(item => [item.path, item]));
  function preview(label, path, kind, sha256) {
    const item = inventory.get(path);
    if (!item || item.kind !== kind || (sha256 && item.sha256 && sha256 !== item.sha256)) return null;
    const source = sha256 ? {...item,sha256} : item;
    const player = media(projectId, source);
    if (!player) return null;
    return e("div", {className:"shot-preview"},
      e("div", {className:"head-line"}, e("strong", {}, label), imageZoom(ctx, source, player, model.label + " · " + label)),
      e("div", {className:"media-frame"}, player));
  }
  if (model.task) {
    const pin = model.task.reference;
    return model.task.status === "approved" && pin?.sha256 ? preview("已登记素材", pin.path, "image", pin.sha256) : null;
  }
  const formal = snapshot.production;
  const row = list(formal?.shots).find(item => same(item.shot_id, model.id));
  const facts = formal?.evidence?.facts;
  const route = same(facts?.plan_id, formal?.plan_id) ? list(facts.shots).find(item => same(item.shot_id, model.id))?.route : null;
  const attempt = currentProductionTake(row,formal?.plan_id);
  const files = list(snapshot.candidates).filter(item => same(item.shot_id, model.id) && item.sha256 && item.path);
  const number = String(model.id).padStart(3, "0");
  function pick(stage, label, path) {
    const kind = stage === "video" ? "video" : "image";
    const pin = stage === "image" ? route?.director_source : stage === "tail" ? route?.director_tail : null;
    if (pin?.sha256) return preview(label + " · 已绑定", pin.path, kind, pin.sha256);
    // A planned take must belong to the current plan and attempt. Never promote a historical file by name.
    const takes = files.filter(item => item.type === "production" && item.stage === stage && same(item.plan_id, formal?.plan_id));
    const candidate = takes.find(item=>candidateEvidence(snapshot,item)?.selected===true) ??
      takes.find(item=>attempt!=null && item.status === "needs_human_qc" && same(item.attempt_id, attempt));
    if (candidate) return preview(label + "候选", candidate.path, kind, candidate.sha256);
    const selected = files.find(item => item.type === "quality" && item.stage === stage && item.status === "selected");
    if (selected) return preview(label + " · 已选", selected.path, kind, selected.sha256);
    if (snapshot.project?.quality?.enabled || snapshot.project?.production?.enabled) return null;
    return preview(label + "文件", path, kind);
  }
  const cards = [
    pick("image", "首帧", `keyframes/${number}.png`) ?? preview("分镜参考", frame?.image, "image"),
    pick("tail", "尾帧", `keyframes/${number}_end.png`),
    pick("video", "视频", `output/shot_${number}.mp4`),
  ].filter(Boolean);
  return cards.length ? e("div", {className:"shot-previews"}, cards) : null;
}

function shotDetails(ctx, model) {
  const {snapshot} = ctx.state;
  const frame = list(snapshot.storyboard?.timeline?.shots).find(row => same(row.shot_id, model.id));
  const prompts = model.task ? [["prompt","素材提示词"]] : PROMPTS;
  const fields = [...PARAMS, ...QUALITY_STAGES.map(([stage,label]) => ["quality_seeds." + stage, label + "种子"])]
    .filter(([field]) => own(model.values, field) && model.values[field]);
  return [
    model.shot ? shotContext(snapshot, model.shot, frame) : null,
    shotPreviews(ctx, model, frame),
    snapshot.kind === "comic" && model.shot?.production?.drama
      ? details("表演与接戏", { ...model.shot.production.drama,
          findings:list(snapshot.production?.evidence?.facts?.drama_review?.findings)
            .filter(item=>same(item.shot_id,model.id)).map(item=>item.message) }) : null,
    snapshot.kind === "comic" && model.shot ? stagePanel(model.shot, snapshot.project?.production) : null,
    prompts.filter(([field]) => field !== "keyframe_end_t2i_prompt" || model.values[field])
      .map(([field,label]) => promptBlock(label, model.values[field])),
    fields.length ? details("镜头参数", fields.map(([field,label]) => label + "  " + model.values[field]).join("\n")) : null,
    details("机位与运镜", model.shot?.production?.camera),
  ];
}

export function renderShots(ctx) {
  const {state} = ctx;
  const records = editorRows(state);
  const model = editorModel(state, records);
  const asset = state.editorKind === "asset";
  const rows = records.map(row => asset ? [row.task_id, assetName(row,state.snapshot)] :
    [row.shot_id, [shotLabel(row), row.title || row.scene_id].filter(Boolean).join(" · ")]);
  const index = rows.findIndex(([id]) => same(model?.id, id));
  const jump = value => {
    if (same(model?.id, value)) return;
    state.editorId = value;
    ctx.render();
  };
  const selector = selectInput([["shot","镜头"],["asset","素材"]], state.editorKind, {
    id:"editor-kind", name:"editor-kind", "aria-label":"提示词对象",
    on:{change:event => {state.editorKind = event.target.value; state.editorId = null; ctx.render();}},
  });
  // Keep a small neighborhood of buttons and offer direct access to the full list.
  const pageSize=asset?9:60;
  const first = Math.max(0, Math.min(index - Math.floor(pageSize/2), rows.length - pageSize));
  const options = rows.map(([id,label]) => [id, asset ? label : label.replace(/^镜头 /, "")]);
  const snapshot=state.snapshot, formal=snapshot.production, facts=formal?.evidence?.facts;
  const inventory=new Map(list(snapshot.media).map(item=>[item.path,item]));
  function compact(id,label) {
    if (asset) return button(label,()=>jump(id),{title:label,name:"shot-item-"+id,"aria-current":String(same(model?.id,id))});
    const shot=records.find(row=>same(row.shot_id,id)), row=list(formal?.shots).find(r=>same(r.shot_id,id));
    const proof=shotEvidence(snapshot,id);
    const route=same(facts?.plan_id,formal?.plan_id)?list(facts.shots).find(r=>same(r.shot_id,id))?.route:null;
    const pin=route?.director_source, item=inventory.get(pin?.path);
    const thumbnail=pin?.sha256&&item?.kind==="image"&&(!item.sha256||item.sha256===pin.sha256)?media(state.projectId,{...item,sha256:pin.sha256}):null;
    const timing=list(snapshot.music_timeline?.timeline?.shots).find(r=>same(r.shot_id,id))||list(snapshot.flow?.intent?.timeline?.shots).find(r=>same(r.shot_id,id));
    const st=timing?.start_seconds??timing?.start, end=timing?.end_seconds??timing?.end;
    const script=list(snapshot.project?.screenplay?.shots).find(r=>same(r.number,id));
    const time=Number.isFinite(st)&&Number.isFinite(end)&&end>st?formatTime(st)+" – "+formatTime(end):script?.time;
    const historical=list(snapshot.candidates).some(c=>same(c.shot_id,id)&&exportedSelection(snapshot,c));
    const labelState=[proof?.selected?"已选定":null,qcLabel(proof)].filter(Boolean).join(" · ") ||
      (row?.candidate_status?status(row.candidate_status).textContent:historical?"未知（历史已导出）":"未知");
    return button(e("span",{className:"compact-shot-content"},thumbnail,
      e("span",{className:"compact-shot-text"},e("strong",{},label),e("small",{},[time,labelState].filter(Boolean).join(" · ")),
        e("small",{},String(shot?.description??script?.description??"").slice(0,68)))),()=>jump(id),
      {className:"button compact-shot-button",title:label,name:"shot-item-"+id,"aria-current":String(same(model?.id,id)),"data-view-key":"shot-row:"+id});
  }
  return e("div", {className:"shot-viewer"}, sectionTitle("镜头与提示词", null, selector),
    e("div", {className:"editor-layout"},
      e("aside", {className:"panel", "aria-label":"选择对象", hidden:!model},
        model ? labeled(asset ? "跳转素材" : "跳转镜头", selectInput(options, model.id, {
          name:"shot-jump", on:{change:event => jump(event.target.value)},
        })) : null,
        e("div", {className:"row-list section-gap"}, rows.slice(first, first + pageSize).map(([id,label]) => compact(id,label)))),
      e("article", {className:"panel shot-details", "data-view-key":model?.key}, model ? [
        e("div", {className:"head-line"}, e("h3", {"aria-live":"polite"}, rows[index][1]),
          e("div", {className:"tag-row"},
            button(asset ? "上一项" : "上一镜", () => jump(rows[index-1][0]), {name:"shot-prev", disabled:index === 0}),
            e("small", {}, `${index+1} / ${rows.length}`),
            button(asset ? "下一项" : "下一镜", () => jump(rows[index+1][0]), {name:"shot-next", disabled:index === rows.length-1}))),
        ctx.viewer ? shotDetails(ctx, model) : editorForm(ctx, model)] :
        state.snapshot.outline ? e("p", {className:"muted", role:"status"}, "正在读取完整记录…") :
        empty(state.editorKind === "asset" ? (ctx.viewer?"暂无可查看的素材提示词":"暂无可在此编辑的素材提示词") : (ctx.viewer?"项目没有已登记镜头":"项目没有可编辑镜头"),
          ctx.viewer ? "现有记录会随工程更新。" : state.editorKind === "asset" ? "仅允许修改能够唯一定位的作者素材需求。" : "添加镜头后再来这里编辑。"))));
}
