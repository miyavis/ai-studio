import {button, element as e, empty, endpoint, eq, list, status, val} from "./studio-dom.js";
import {editorModel, renderMedia, renderShots} from "./studio-views.js";
import {renderCandidates} from "./studio-review.js";
import {renderMonitor} from "./studio-monitor.js";
import {renderMusic} from "./studio-music.js";

const byId = id => document.getElementById(id);
const state = {
  projects:[], projectId:null, snapshot:null, view:"media", mediaFilter:"all", mediaLimit:36,
  editorKind:"shot", editorId:null, drafts:new Map(), candidateGroup:null, candidatePair:new Map(),
  jobs:null, monitor:null, source:null, live:false, writePending:false, projectMessage:null,
  collapsedProjectGroups:new Set(),
};
const renders = {media:renderMedia, music:renderMusic, shots:renderShots, candidates:renderCandidates, monitor:renderMonitor};
const nav = byId("studio-nav");
const notice = byId("notice");
const dialog = byId("studio-dialog");
let token = null;
let snapshotSerial = 0;
let activeRequest = null;
let projectTimer = null;
let lastView = null;
let summaryKey = null;

const api = async (path, values, options = {}) => {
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

function renderProjects() {
  const query = byId("project-filter").value.trim().toLocaleLowerCase();
  const nodes = [];
  for (const [key, label] of [["mv", "MV"], ["comic", "漫剧"], ["other", "其他"]]) {
    const members = state.projects.filter(row => projectGroupKey(row) === key);
    if (key === "other" && !members.length) continue;
    const rows = members.filter(row =>
      `${row.title ?? ""} ${row.id} ${kindName(row.kind, row.id)} ${label}`.toLocaleLowerCase().includes(query));
    const expanded = Boolean(query) || !state.collapsedProjectGroups.has(key);
    const childId = "project-group-" + key;
    const items = e("div", {id:childId, className:"project-group-items", hidden:!expanded},
      rows.length ? rows.map(projectItem) : e("p", {className:"project-group-empty muted"}, query ? "无匹配项目" : "暂无项目"));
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
    nodes.push(e("section", {className:"project-group"}, toggle, items));
  }
  if (!state.projects.length && state.projectMessage) nodes.push(e("p", {className:"muted"}, state.projectMessage));
  byId("project-count").textContent = String(state.projects.length);
  byId("project-list").replaceChildren(...nodes);
}

async function readProjects(showError = false) {
  try {
    const data = await api("/api/projects");
    const projects = list(data.projects).filter(row => typeof row?.id === "string");
    const rawMessage = typeof data.message === "string" ? data.message : null;
    if (!eq(projects, state.projects) || rawMessage !== state.projectMessage || showError) {
      state.projects = projects;
      state.projectMessage = rawMessage;
      renderProjects();
    }
    if (!state.projectId && projects.length === 1 && projects[0].status === "ready") {
      await openProject(projects[0].id);
    }
    if (!state.projectId) connection("本机在线", "good");
  } catch (error) {
    if (!state.projectId) connection("无法读取本机服务", "bad");
    if (showError) notify(error.message, "bad");
  }
}

function renderSummary() {
  const item = state.projects.find(item => item.id === state.projectId);
  const summary = byId("project-summary");
  const snapshot = state.snapshot;
  const identity = JSON.stringify([state.projectId, item?.title, item?.status, snapshot?.title, snapshot?.revision, snapshot?.production?.status, snapshot?.counts]);
  if (summaryKey === identity) return;
  summaryKey = identity;
  if (!state.projectId) {
    summary.replaceChildren(e("div", {className:"summary-main"},
      e("span", {className:"eyebrow"}, "制作工作台"),
      e("h1", {}, "选择一个项目开始创作"),
      e("p", {}, "从左侧项目库进入 MV 或漫剧，管理素材、编辑镜头和审核成片。")),
      e("div", {className:"welcome-steps"},
        [["01","选择项目"], ["02","预览与编辑"], ["03","审核与制作"]].map(([n,label]) =>
          e("div", {}, e("span", {"aria-hidden":"true"}, n), e("strong", {}, label)))));
    return;
  }
  const counts = snapshot?.counts ?? {};
  const metrics = [["shots","镜头"], ["media","素材"], ["candidates","候选"]];
  summary.replaceChildren(
    e("div", {className:"summary-main"},
      e("div", {className:"summary-meta"},
        e("span", {className:"eyebrow"}, kindName(snapshot?.kind ?? item?.kind, state.projectId)),
        status(snapshot?.production?.status ?? item?.status)),
      e("h1", {}, val(snapshot?.title ?? item?.title ?? state.projectId)),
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

function render() {
  renderSummary();
  nav.hidden = !state.projectId;
  for (const node of nav.querySelectorAll("[data-view]")) {
    if (node.dataset.view === state.view) node.setAttribute("aria-current", "page");
    else node.removeAttribute("aria-current");
  }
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
  host.replaceChildren(renders[state.view](ctx));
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
      state.snapshot = result;
      if (showError || !state.live) connection(state.live ? "实时连接" : "定期更新", state.live ? "good" : "neutral");
      const revisionChanged = previous?.revision !== result.revision;
      const changed = revisionChanged || !previous || previous.media_revision !== result.media_revision ||
        (result.state_revision ? previous.state_revision !== result.state_revision : !eq(previous, result));
      if (!changed && !showError) return;
      if (state.view === "shots" && revisionChanged && previous) {
        const draft = draftIfCurrent();
        if (dirtyKeys(draft).length && draft.revision !== result.revision) {
          notify("项目版本已更新。你的草稿已保留，核对后可重新保存。", "warn");
        }
      }
      const visibleChanged = state.view === "media" ? !eq(mediaIdentity(previous), mediaIdentity(result)) :
        state.view === "shots" ? revisionChanged || !previous : changed;
      if (visibleChanged) render();
      else renderSummary();
    } catch (error) {
      if (serial !== snapshotSerial || state.projectId !== project) return;
      if (!state.snapshot) render();
      if (showError || !state.snapshot) notify(error.message, "bad");
      connection("项目更新受阻", "warn");
    }
  })();
  activeRequest = {project,promise};
  try {await promise;} finally {if (activeRequest?.promise === promise) activeRequest = null;}
}

function mediaIdentity(data) {
  if (!data) return null;
  return [data.media, data.project?.music?.lyrics, data.flow?.intent?.timeline, data.storyboard?.timeline];
}

async function readMonitoring(project = state.projectId) {
  const [monitor, jobs] = await Promise.allSettled([
    api("/api/monitor"),
    project ? api("/api/jobs", {project}) : null,
  ]);
  if (project !== state.projectId) return;
  const observed = monitor.status === "fulfilled" ? monitor.value : null;
  const newJobs = jobs.status === "fulfilled" && jobs.value ? list(jobs.value.jobs) : null;
  const changed = !eq(observed, state.monitor) || !eq(newJobs, state.jobs);
  state.monitor = observed;
  state.jobs = newJobs;
  if (changed && state.view === "monitor" && !dialog.open && !state.writePending) render();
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
    connection("实时连接", "good");
  });
  source.addEventListener("error", () => {
    if (!current()) return;
    state.live = false;
    connection("定期更新", "neutral");
  });
  const changed = event => {
    if (!current() || document.hidden) return;
    let payload;
    try {payload = JSON.parse(event.data);} catch {payload = {};}
    if (payload?.observation_revision && payload.observation_revision === state.snapshot?.observation_revision) return;
    if (!payload?.observation_revision && payload?.media_revision &&
      payload.media_revision === state.snapshot?.media_revision && payload.state_revision === state.snapshot?.state_revision) return;
    clearTimeout(projectTimer);
    projectTimer = setTimeout(() => readSnapshot(project), 330);
  };
  source.addEventListener("change", changed);
  source.addEventListener("snapshot", changed);
}

async function openProject(project) {
  if (state.projectId === project && state.snapshot) return;
  closeDialog();
  state.projectId = project;
  state.snapshot = null;
  state.jobs = null;
  state.editorId = null;
  state.candidateGroup = null;
  state.candidatePair.clear();
  state.mediaLimit = 36;
  ++snapshotSerial;
  notify(null);
  renderProjects();
  render();
  openEvents(project);
  await Promise.all([readSnapshot(project, {force:true, showError:true}),
    state.view === "monitor" ? readMonitoring(project) : null]);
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

async function run(route, data, options = {}) {
  if (state.writePending) {
    notify("正在提交上一项操作，请等待结果。", "warn");
    return null;
  }
  const project = state.projectId;
  const revision = options.revision ?? state.snapshot?.revision;
  const stateRevision = options.stateRevision ?? state.snapshot?.state_revision;
  if (!project || !revision || revision !== state.snapshot?.revision ||
    (route === "jobs" && (!stateRevision || stateRevision !== state.snapshot?.state_revision))) {
    notify("记录已变化。请核对最新数据后再提交。", "warn");
    return null;
  }
  state.writePending = true;
  try {
    token ??= (await api("/api/session")).token;
    if (typeof token !== "string" || !token) throw new Error("本机写入会话不可用。");
    if (state.projectId !== project || state.snapshot?.revision !== revision) {
      return null;
    }
    const result = await api(`/api/${route}`, {project}, {
      method:"POST", headers:{"Content-Type":"application/json","X-Studio-Token":token},
      body:JSON.stringify({...data, revision, ...(route === "jobs" ? {state_revision:stateRevision} : {})}),
    });
    if (state.projectId !== project) return null;
    options.onSuccess?.(result);
    if (!options.quiet) notify(options.message ?? (route === "jobs" ? "后台作业已接收。请查看实际队列状态。" : "操作已记录。"));
    await readSnapshot(project, {force:true});
    return state.projectId === project ? result : null;
  } catch (error) {
    if ([401,403].includes(error.status)) token = null;
    if (state.projectId === project) {
      if (error.status === 409) await readSnapshot(project, {force:true});
      if (state.projectId === project) notify(error.status === 409 ? `${error.message}。请核对当前状态，草稿会保留。` : error.message,
        error.status === 409 ? "warn" : "bad");
    }
    return null;
  } finally {
    state.writePending = false;
    if (route === "jobs" && state.projectId === project) void readMonitoring(project);
  }
}

const ctx = {state, api, render, notify, run, refreshNow, openDialog, closeDialog, ask, getDraft, dropDraft, rebaseDraft};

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
    if (state.view === "monitor") void readMonitoring();
  }
});
setInterval(() => {if (!document.hidden && !state.live) void readSnapshot();}, 18000);
setInterval(() => {if (!document.hidden && state.view === "monitor") void readMonitoring();}, 12000);
setInterval(() => {if (!document.hidden) void readProjects();}, 35000);
renderSummary();
void readProjects(true);
