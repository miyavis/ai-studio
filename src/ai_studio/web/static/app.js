import {button, element as e, empty, endpoint, eq, list, status, val} from "./studio-dom.js";
import {editorModel, renderMedia, renderShots, renderScreenplay} from "./studio-views.js";
import {assetCandidateActions, renderCandidates} from "./studio-review.js";
import {renderMonitor, renderVisualStage, renderDeliveryStage, renderPostprocessStage} from "./studio-monitor.js";
import {renderMusic, renderConcept, renderDialogueStage} from "./studio-music.js";
import {deriveTimeline, renderTimeline} from "./studio-timeline.js";

const byId = id => document.getElementById(id);
// Explicit development/operator UI only; this is not a server permission boundary.
const viewer = true;
const state = {
  projects:[], projectId:null, snapshot:null, view:"media", mediaFilter:"all", mediaLimit:36,
  editorKind:"shot", editorId:null, drafts:new Map(), candidateGroup:null, candidatePair:new Map(),
  jobs:null, monitor:null, source:null, live:false, writePending:false, projectMessage:null,
  collapsedProjectGroups:new Set(), snapshotStale:false,
};
const renders = {script:renderScreenplay, concept:renderConcept, media:renderMedia, music:renderMusic, shots:renderShots,
  dialogue:renderDialogueStage, stills:ctx=>renderVisualStage(ctx,"stills"), video:ctx=>renderVisualStage(ctx,"video"),
  delivery:renderDeliveryStage, post:renderPostprocessStage, candidates:renderCandidates, monitor:renderMonitor};
const nav = byId("studio-nav");
const notice = byId("notice");
const dialog = byId("studio-dialog");

let snapshotSerial = 0;
let projectListSerial = 0;
let monitoringSerial = 0;
let activeRequest = null;
let projectTimer = null;
let lastView = null;
let summaryKey = null;
let timelineKey = null;

const api = async (path, values, options = {}) => {
  if (!["GET","HEAD"].includes((options.method ?? "GET").toUpperCase())) throw new Error("查看模式不允许写入。");
  const response = await fetch(endpoint(path, values), {cache:"no-store", credentials:"same-origin", ...options});
  let payload;
  try {payload = await response.json();} catch {payload = {};}
  if (!response.ok) {
    const detail = [payload.error?.message, payload.error, payload.detail, payload.message].find(value => typeof value === "string");
    const error = new Error(typeof detail === "string" ? detail : `本机服务返回 ${response.status}`);
    error.status = response.status;
    throw error;
  }
  return payload;
};

function notify(text, tone = "good") {
  notice.textContent = text ?? "";
  notice.dataset.tone = tone;
  notice.hidden = !text;
  const inner = byId("dialog-notice");
  if (inner) {
    inner.textContent = text ?? "";
    inner.dataset.tone = tone;
    inner.hidden = !text;
  }
}

function connection(text, tone) {
  const node = byId("connection");
  if (node.textContent !== text) node.textContent = text;
  node.dataset.tone = tone;
}

function kindName(kind, id) {
  if (kind === "mv") return "MV";
  if (kind === "comic" || kind === "animation") return id?.split("/").length > 2 ? "漫剧 · 单集" : "漫剧";
  return "类型未知";
}

function projectGroupKey(row) {
  if (row.kind === "mv") return "mv";
  if (row.kind === "comic" || row.kind === "animation") return "comic";
  return "other";
}

function projectItem(row) {
  return e("button", {
    type:"button", className:"project-item", title:val(row.title ?? row.id), "aria-current":row.id === state.projectId ? "page" : undefined,
    on:{click:() => openProject(row.id)},
  }, e("span", {className:"project-icon", "aria-hidden":"true"}, projectGroupKey(row) === "mv" ? "MV" : projectGroupKey(row) === "comic" ? "漫" : "·"),
  e("span", {}, e("strong", {}, val(row.title ?? row.id)), e("small", {},
    kindName(row.kind, row.id), status(row.status))));
}

function projectSeries(row) {
  const parts = row.id.split("/");
  return projectGroupKey(row) === "comic" && parts.length > 2 ? parts.slice(0,2).join("/") : null;
}

function projectTreeGroup(key, label, members, rows, children, query, nested = false) {
  const expanded = Boolean(query) || !state.collapsedProjectGroups.has(key);
  const childId = "project-group-" + encodeURIComponent(key);
  const items = e("div", {id:childId, className:"project-group-items", hidden:!expanded},
    children.length ? children : e("p", {className:"project-group-empty muted"}, query ? "无匹配项目" : "暂无项目"));
  const toggle = e("button", {
    type:"button", className:"project-group-toggle", "data-project-group":key,
    "data-active":members.some(row => row.id === state.projectId) ? "true" : undefined,
    "aria-controls":childId, "aria-expanded":String(expanded),
    on:{click:() => {
      items.hidden = !items.hidden;
      toggle.setAttribute("aria-expanded", String(!items.hidden));
      if (!query) {
        if (items.hidden) state.collapsedProjectGroups.add(key);
        else state.collapsedProjectGroups.delete(key);
      }
    }},
  }, e("span", {className:"project-group-arrow", "aria-hidden":"true"}, "▾"),
  e("strong", {}, label),
  e("span", {className:"counter"}, query ? `${rows.length}/${members.length}` : String(members.length)));
  return e("section", {className:nested ? "project-group project-series" : "project-group"}, toggle, items);
}

function renderProjects() {
  const query = byId("project-filter").value.trim().toLocaleLowerCase();
  const nodes = [];
  for (const [key, label] of [["mv", "MV"], ["comic", "漫剧"], ["other", "其他"]]) {
    const members = state.projects.filter(row => projectGroupKey(row) === key);
    if (key === "other" && !members.length) continue;
    const rows = members.filter(row =>
      `${row.title ?? ""} ${row.id} ${kindName(row.kind, row.id)} ${label}`.toLocaleLowerCase().includes(query));
    const children = [];
    const seen = new Set();
    for (const row of rows) {
      const series = projectSeries(row);
      if (!series) {children.push(projectItem(row)); continue;}
      if (seen.has(series)) continue;
      seen.add(series);
      const allEpisodes = members.filter(member => projectSeries(member) === series);
      const episodes = rows.filter(member => projectSeries(member) === series);
      children.push(projectTreeGroup(series, series.split("/")[1], allEpisodes, episodes,
        episodes.map(projectItem), query, true));
    }
    nodes.push(projectTreeGroup(key, label, members, rows, children, query));
  }
  if (!state.projects.length && state.projectMessage) nodes.push(e("p", {className:"muted"}, state.projectMessage));
  byId("project-count").textContent = String(state.projects.length);
  byId("project-list").replaceChildren(...nodes);
}

async function readProjects(showError = false) {
  const serial = ++projectListSerial;
  try {
    const data = await api("/api/projects");
    if (serial !== projectListSerial) return;
    if (!Array.isArray(data.projects)) throw new Error("项目列表读取不完整。");
    const projects = list(data.projects).filter(row => typeof row?.id === "string");
    const rawMessage = typeof data.message === "string" ? data.message : null;
    if (!eq(projects, state.projects) || rawMessage !== state.projectMessage || showError) {
      state.projects = projects;
      state.projectMessage = rawMessage;
      renderProjects();
    }
    if (state.projectId && !rawMessage && !projects.some(row => row.id === state.projectId)) {
      clearProject();
      notify("所选项目已不在项目列表中。","warn");
      return;
    }
    if (!state.projectId && projects.length === 1 && projects[0].status === "ready") {
      await openProject(projects[0].id);
    }
    if (!state.projectId) connection("本机在线", "good");
  } catch (error) {
    if (serial !== projectListSerial) return;
    if (!state.projectId) connection("无法读取本机服务", "bad");
    if (showError) notify(error.message, "bad");
  }
}

function renderSummary() {
  const item = state.projects.find(item => item.id === state.projectId);
  const summary = byId("project-summary");
  const snapshot = state.snapshot;
  const identity = JSON.stringify([state.projectId, item?.title, item?.status, snapshot?.title, snapshot?.revision, snapshot?.production?.status, snapshot?.counts,state.snapshotStale]);
  if (summaryKey === identity) return;
  summaryKey = identity;
  if (!state.projectId) {
    summary.replaceChildren(e("div", {className:"summary-main"},
      e("span", {className:"eyebrow"}, "制作工作台"),
      e("h1", {}, "选择一个项目查看进度"),
      e("p", {}, "从左侧项目库进入 MV 或漫剧，查看进度、素材、镜头和成片。")),
      e("div", {className:"welcome-steps"},
        [["01","选择项目"], ["02","预览素材与镜头"], ["03",viewer ? "查看制作进度" : "审核与制作"]].map(([n,label]) =>
          e("div", {}, e("span", {"aria-hidden":"true"}, n), e("strong", {}, label)))));
    return;
  }
  const counts = snapshot?.counts ?? {};
  const metrics = [["shots","镜头"], ["media","素材"], ["candidates","候选"]];
  summary.replaceChildren(
    e("div", {className:"summary-main"},
      e("div", {className:"summary-meta"},
        e("span", {className:"eyebrow"}, kindName(snapshot?.kind ?? item?.kind, state.projectId)),
        state.snapshotStale ? e("span",{className:"pill", "data-tone":"warn"},"上次缓存 · 更新失败") :
          snapshot ? status(snapshot.production?.status ?? item?.status) : e("span",{className:"pill"},"读取中")),
      e("h1", {}, [projectSeries({id:state.projectId, kind:snapshot?.kind ?? item?.kind})?.split("/")[1], val(snapshot?.title ?? item?.title ?? state.projectId)].filter(Boolean).join(" · ")),
      e("p", {className:"path-label"}, state.projectId,
        snapshot?.revision ? ` · 版本 ${snapshot.revision.slice(0,12)}` : null)),
    e("div", {className:"summary-metrics", "aria-label":"项目概览"},
      metrics.map(([key,label]) => e("div", {className:"summary-metric", "data-metric":key},
        e("strong", {}, Number.isInteger(counts[key]) ? String(counts[key]) : "—"),
        e("span", {}, label)))));
}

function captureEditorFocus() {
  const focus = document.activeElement;
  if (lastView !== "shots" || state.view !== "shots" || !focus?.name || !focus.closest("#view-content")) return null;
  return {name:focus.name, start:focus.selectionStart, end:focus.selectionEnd};
}

function renderNavigation() {
  nav.hidden = !state.projectId;
  if (!state.projectId) return;
  const kind = state.projectId.startsWith("comic/") ? "comic" : "mv";
  const model = deriveTimeline(state.snapshotStale ? null : state.snapshot,state.snapshotStale ? null : state.jobs,kind);
  const identity = JSON.stringify([state.projectId,state.view,model,state.snapshotStale]);
  if (timelineKey === identity) return;
  const previousProject = timelineKey ? JSON.parse(timelineKey)[0] : null;
  const rail = [...nav.querySelectorAll("ol")].find(node => node.className === "production-rail" || node.getAttribute("class") === "production-rail");
  const scrollLeft = previousProject === state.projectId ? rail?.scrollLeft : 0;
  timelineKey = identity;
  nav.replaceChildren(...renderTimeline(model,state.view,viewer));
  const nextRail = [...nav.querySelectorAll("ol")].find(node => node.className === "production-rail" || node.getAttribute("class") === "production-rail");
  if (nextRail && Number.isFinite(scrollLeft)) nextRail.scrollLeft = scrollLeft;
}

// Preserve only identical versioned resources during data-driven refreshes.
// New URLs (including changed hashes/versions) never inherit playback state.
function mediaPlayers(host) {
  return [...host.querySelectorAll("audio"), ...host.querySelectorAll("video")];
}
function mediaKey(node) {
  const src = node.getAttribute("src");
  // No immutable version or file digest: we cannot safely reuse playback.
  if (!src) return null;
  const url = new URL(src,"http://localhost");
  if (!url.searchParams.get("v") && !url.searchParams.get("sha256")) return null;
  return JSON.stringify([node.tagName,src,node.getAttribute("aria-label")]);
}
function capturePlayback(host) {
  const states = new Map();
  for (const node of mediaPlayers(host)) {
    const key = mediaKey(node);
    if (!key) continue;
    const items = states.get(key) ?? [];
    items.push({time:node.currentTime, playing:node.paused === false && node.ended !== true});
    states.set(key,items);
  }
  return states;
}
function restorePlayback(host, states) {
  for (const node of mediaPlayers(host)) {
    const value = states.get(mediaKey(node))?.shift();
    if (!value || !Number.isFinite(value.time)) continue;
    const restore = () => {
      // A late metadata callback must not restart a detached player.
      if (!mediaPlayers(host).includes(node)) return;
      try {
        node.currentTime = Number.isFinite(node.duration) ? Math.min(value.time,node.duration) : value.time;
        if (value.playing && typeof node.play === "function") node.play()?.catch?.(() => {});
      } catch { /* browser may decline seeking/playback */ }
    };
    if (node.readyState === 0) node.addEventListener("loadedmetadata",restore,{once:true});
    else restore();
  }
}
function render(preservePlayback = false) {
  renderSummary();
  renderNavigation();
  const host = byId("view-content");
  const focus = captureEditorFocus();
  lastView = state.view;
  if (!state.projectId) {
    host.replaceChildren();
    return;
  }
  if (!state.snapshot) {
    host.replaceChildren(empty("尚未取得项目内容", "正在读取本机工程，或可点击刷新重新连接。"));
    return;
  }
  const playback = preservePlayback === true ? capturePlayback(host) : null;
  host.replaceChildren(renders[state.view](ctx));
  if (playback) restorePlayback(host,playback);
  if (focus) {
    const target = [...host.querySelectorAll("[name]")].find(node => node.name === focus.name);
    target?.focus({preventScroll:true});
    if (target && focus.start != null) target.setSelectionRange(focus.start, focus.end);
  }
}

async function readSnapshot(project = state.projectId, {force = false, showError = false} = {}) {
  if (!project || project !== state.projectId) return;
  if (!force && activeRequest?.project === project) return activeRequest.promise;
  const serial = ++snapshotSerial;
  const promise = (async () => {
    try {
      const result = await api("/api/project", {project});
      if (serial !== snapshotSerial || state.projectId !== project) return;
      const previous = state.snapshot;
      const wasStale = state.snapshotStale;
      state.snapshot = result;
      state.snapshotStale = false;
      if (showError || !state.live || wasStale) connection(state.live ? "实时连接" : "定期更新", state.live ? "good" : "neutral");
      const revisionChanged = previous?.revision !== result.revision;
      const changed = revisionChanged || !previous || previous.media_revision !== result.media_revision ||
        (result.state_revision ? previous.state_revision !== result.state_revision : !eq(previous, result));
      if (!changed && !showError && !wasStale) return;
      if (state.view === "shots" && revisionChanged && previous) {
        const draft = draftIfCurrent();
        if (dirtyKeys(draft).length && draft.revision !== result.revision) {
          notify("项目版本已更新。你的草稿已保留，核对后可重新保存。", "warn");
        }
      }
      const visibleChanged = state.view === "media" ? !eq(mediaIdentity(previous), mediaIdentity(result)) :
        state.view === "shots" ? revisionChanged || !previous : changed;
      if (visibleChanged) render(true);
      else {renderSummary(); renderNavigation();}
    } catch (error) {
      if (serial !== snapshotSerial || state.projectId !== project) return;
      state.snapshotStale = true;
      state.live = false;
      if (!state.snapshot) render();
      else {renderSummary(); renderNavigation();}
      if (showError || !state.snapshot) notify(error.message, "bad");
      connection("项目更新受阻", "warn");
    }
  })();
  activeRequest = {project,promise};
  try {await promise;} finally {if (activeRequest?.promise === promise) activeRequest = null;}
}

function mediaIdentity(data) {
  if (!data) return null;
  return [data.media, data.project?.music?.lyrics, data.flow?.intent?.timeline, data.storyboard?.timeline, data.asset_tasks, data.candidates];
}

async function readMonitoring(project = state.projectId) {
  const serial = ++monitoringSerial;
  const [monitor, jobs] = await Promise.allSettled([
    api("/api/monitor"),
    project ? api("/api/jobs", {project}) : null,
  ]);
  if (project !== state.projectId || serial !== monitoringSerial) return;
  const observed = monitor.status === "fulfilled" ? monitor.value : null;
  const newJobs = jobs.status === "fulfilled" && jobs.value ? list(jobs.value.jobs) : null;
  const changed = !eq(observed, state.monitor) || !eq(newJobs, state.jobs);
  state.monitor = observed;
  state.jobs = newJobs;
  if (changed) {
    if (state.view === "monitor" && !dialog.open && !state.writePending) render();
    else renderNavigation();
  }
}

function openEvents(project) {
  state.source?.close();
  state.source = null;
  state.live = false;
  clearTimeout(projectTimer);
  if (!project || typeof EventSource !== "function") return;
  const source = new EventSource(endpoint("/api/events", {project}));
  state.source = source;
  function current() {return state.source === source && state.projectId === project;}
  source.addEventListener("open", () => {
    if (!current()) return;
    state.live = true;
    if (state.snapshotStale || !state.snapshot) {void readSnapshot(project); return;}
    connection("实时连接", "good");
  });
  source.addEventListener("error", () => {
    if (!current()) return;
    state.live = false;
    connection(state.snapshotStale ? "项目更新受阻" : "定期更新", state.snapshotStale ? "warn" : "neutral");
  });
  const changed = event => {
    if (!current() || document.hidden) return;
    let payload;
    try {payload = JSON.parse(event.data);} catch {payload = {};}
    if (!state.snapshotStale && payload?.observation_revision && payload.observation_revision === state.snapshot?.observation_revision) return;
    if (!state.snapshotStale && !payload?.observation_revision && payload?.media_revision &&
      payload.media_revision === state.snapshot?.media_revision && payload.state_revision === state.snapshot?.state_revision) return;
    clearTimeout(projectTimer);
    projectTimer = setTimeout(() => readSnapshot(project), 330);
  };
  source.addEventListener("change", changed);
  source.addEventListener("snapshot", changed);
}

function clearProject() {
  closeDialog();
  openEvents(null);
  ++snapshotSerial;
  ++monitoringSerial;
  state.projectId = null;
  state.snapshot = null;
  state.snapshotStale = false;
  state.jobs = null;
  state.editorId = null;
  state.candidateGroup = null;
  state.candidatePair.clear();
  state.mediaFilter = "all";
  state.mediaLimit = 36;
  timelineKey = null;
  renderProjects();
  render();
}
async function openProject(project) {
  if (state.projectId === project && state.snapshot && !state.snapshotStale) return;
  closeDialog();
  state.projectId = project;
  state.snapshot = null;
  state.snapshotStale = false;
  state.view = project.startsWith("comic/") ? "script" : "concept";
  state.jobs = null;
  state.editorId = null;
  state.candidateGroup = null;
  state.candidatePair.clear();
  state.mediaFilter = "all";
  state.mediaLimit = 36;
  ++snapshotSerial;
  notify(null);
  connection("读取项目中", "neutral");
  renderProjects();
  render();
  openEvents(project);
  await Promise.all([readSnapshot(project, {force:true, showError:true}),
    readMonitoring(project)]);
}

async function refreshNow() {
  if (!state.projectId) notify(null);
  await readProjects(true);
  await Promise.all([readSnapshot(state.projectId, {force:true, showError:true}), readMonitoring()]);
}

function draftKey(model) {return JSON.stringify([state.projectId, model.key]);}
function dirtyKeys(draft) {
  return draft ? Object.keys(draft.values).filter(key => draft.values[key] !== draft.origin[key]) : [];
}
function draftIfCurrent() {
  const model = editorModel(state);
  return model && state.drafts.get(draftKey(model));
}
function getDraft(model) {
  const key = draftKey(model);
  let current = state.drafts.get(key);
  if (!current || (current.revision !== state.snapshot?.revision && !dirtyKeys(current).length)) {
    current = {origin:{...model.values}, values:{...model.values}, revision:state.snapshot.revision};
    state.drafts.set(key, current);
  }
  return current;
}
function dropDraft(model) {state.drafts.delete(draftKey(model));}
function rebaseDraft(model) {
  const draft = getDraft(model);
  const touched = Object.fromEntries(dirtyKeys(draft).map(key => [key, draft.values[key]]));
  draft.origin = {...model.values};
  draft.values = {...model.values, ...touched};
  draft.revision = state.snapshot.revision;
  notify("已以当前项目版本为基准保留草稿。尚未保存。");
}

function closeDialog() {if (dialog.open) dialog.close();}
function openDialog(title, children) {
  closeDialog();
  dialog.replaceChildren(
    e("header", {className:"section-head"}, e("h2", {id:"dialog-heading"}, title),
      button("关闭", closeDialog, {"aria-label":"关闭对话框"})),
    e("div", {id:"dialog-notice", className:"notice", role:"status", hidden:true}),
    e("div", {className:"dialog-body"}, children));
  dialog.showModal();
}
function ask(title, description, label, callback) {
  const confirm = button(label, async () => {
    confirm.disabled = true;
    const result = await callback();
    if (result) closeDialog();
    else confirm.disabled = false;
  }, {primary:true});
  openDialog(title, [e("p", {}, description), e("div", {className:"actions"}, confirm)]);
}

async function run() {
  notify("工作台仅供查看，请在对话中告诉 Agent 需要的操作。", "warn");
  return null;
}

const ctx = {viewer, state, api, render, notify, run, refreshNow, openDialog, closeDialog, ask, getDraft, dropDraft, rebaseDraft, assetCandidateActions};

nav.addEventListener("click", event => {
  const view = event.target.closest("button[data-view]")?.dataset.view;
  if (!view || !Object.hasOwn(renders, view) || state.view === view) return;
  state.view = view;
  render();
  if (view === "monitor") void readMonitoring();
});
byId("project-filter").addEventListener("input", renderProjects);
byId("refresh").addEventListener("click", refreshNow);
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) {
    void readSnapshot();
    if (state.projectId) void readMonitoring();
  }
});
setInterval(() => {if (!document.hidden && !state.live) void readSnapshot();}, 18000);
setInterval(() => {if (!document.hidden && state.projectId) void readMonitoring();}, 12000);
setInterval(() => {if (!document.hidden) void readProjects();}, 35000);
renderSummary();
void readProjects(true);
