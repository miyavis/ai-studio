import {button, element as e, empty, endpoint, eq, list, status, val, reuseMedia} from "./studio-dom.js";
import {editorModel, renderMedia, renderShots, renderScreenplay} from "./studio-views.js";
import {assetCandidateActions, renderCandidates} from "./studio-review.js";
import {renderMonitor, renderVisualStage, renderDeliveryStage, renderPostprocessStage} from "./studio-monitor.js";
import {renderMusic, renderConcept, renderDialogueStage} from "./studio-music.js";
import {deriveTimeline, readyMusicCount, renderTimeline} from "./studio-timeline.js";
import {captureViewport, restoreViewport, captureFocus, restoreFocus, loadBrowsing, saveBrowsing, projectBrowsing} from "./studio-view-state.js";
import {orderedAssets,assetName} from "./studio-order.js";
import {filmTimeline, filmStage, filmPreview} from "./studio-short-film.js";

const byId = id => document.getElementById(id);
// Explicit development/operator UI only; this is not a server permission boundary.
const viewer = true;
const browsing = loadBrowsing();
const state = {
  projects:[], projectId:null, snapshot:null, view:"media", mediaFilter:"all", mediaLimit:36,
  editorKind:"shot", editorId:null, drafts:new Map(), candidateGroup:null, candidateGroups:new Map(), candidatePair:new Map(),
  jobs:null, monitor:null, source:null, live:false, writePending:false, projectMessage:null,
  collapsedProjectGroups:new Set(browsing.collapsed), snapshotStale:false, jobsStale:false, monitorStale:false,
};
const renders = {script:renderScreenplay, concept:renderConcept, media:renderMedia, music:renderMusic, shots:renderShots,
  dialogue:renderDialogueStage, stills:ctx=>renderVisualStage(ctx,"stills"), video:ctx=>renderVisualStage(ctx,"video"),
  delivery:renderDeliveryStage, post:renderPostprocessStage, candidates:renderCandidates, monitor:renderMonitor};
const nav = byId("studio-nav");
const stagePicker = byId("jump-stage");
const libraryToggle = byId("switch-project");
const notice = byId("notice");
const dialog = byId("studio-dialog");

let snapshotSerial = 0;
let projectSelectionSerial = 0;
let projectListSerial = 0;
let monitoringSerial = 0;
let listRequest = null;
let monitorRequest = null;
let noticeOwner = null;
let activeRequest = null;
let projectTimer = null;
let lastView = null;
let lastProject = null;
let locateNext = false;
let firstProjectsRender = true;
let summaryKey = null;
let timelineKey = null;
// Short-lived, per-tab display copies only. Never put project data in sessionStorage.
const recentViews=new Map();

const api = async (path, values, options = {}) => {
  if (!["GET","HEAD"].includes((options.method ?? "GET").toUpperCase())) throw new Error("查看模式不执行写入。");
  const {signal, timeoutMs=path==="/api/project"?90000:12000, ...requestOptions}=options;
  const controller=new AbortController();
  const abort=()=>controller.abort(signal?.reason);
  if(signal?.aborted) abort(); else signal?.addEventListener("abort",abort,{once:true});
  let expired=false;
  const timer=setTimeout(()=>{expired=true;controller.abort();},timeoutMs);
  try {
    const response = await fetch(endpoint(path, values), {cache:"no-store", credentials:"same-origin", ...requestOptions,signal:controller.signal});
    let payload;
    try {payload = await response.json();} catch {
      if (controller.signal.aborted) throw new Error("请求已取消");
      if (response.ok) throw new Error("本地服务返回的数据不可用，请刷新。");
      payload = {};
    }
    if (!response.ok) {
      const detail = [payload.error?.message, payload.error, payload.detail, payload.message].find(value => typeof value === "string");
      const error = new Error(typeof detail === "string" ? detail : `本地服务返回 ${response.status}`);
      error.status = response.status;
      throw error;
    }
    return payload;
  } catch(error) {
    if(expired) throw new Error("读取超时，请稍后重试。");
    throw error;
  } finally {clearTimeout(timer);signal?.removeEventListener("abort",abort);}
};

function notify(text, tone = "good", owner = null) {
  noticeOwner = text ? owner : null;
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

// Browser-only preferences: per-project and per-stage, including the user's
// scroll anchor. New projects start at their actual next stage; a polling
// refresh never changes the stage being inspected.
function sidebar() {return document.querySelector?.(".sidebar") ?? byId("project-list");}
function prefs() {return state.projectId ? projectBrowsing(browsing,state.projectId) : null;}
function railNode() {return [...nav.querySelectorAll("ol")].find(node=>node.className==="production-rail"||node.getAttribute("class")==="production-rail");}
function savePrefs() {
  const current=prefs();
  if(current) Object.assign(current,{view:state.view, mediaFilter:state.mediaFilter, mediaLimit:state.mediaLimit,scriptScene:state.scriptScene,
    speaker:state.speaker,songGroup:state.songGroup,
    editorKind:state.editorKind,editorId:state.editorId,candidateGroup:state.candidateGroup,candidateGroups:[...state.candidateGroups],candidatePair:[...state.candidatePair]});
  browsing.active=state.projectId;
  browsing.collapsed=[...state.collapsedProjectGroups];
  browsing.query=byId("project-filter").value;
  browsing.sidebar=sidebar()?.scrollTop??0;
  saveBrowsing(browsing);
}
function rememberView() {
  if(state.snapshot && lastProject===state.projectId && lastView===state.view) {
    const current=prefs();
    (current.views??={})[state.view]=captureViewport(byId("view-content"));
    current.rail=railNode()?.scrollLeft??0;
  }
  savePrefs();
}
function restorePrefs(project) {
  const previous=projectBrowsing(browsing,project);
  const valid=["all","image","audio","video","cast","scene","prop"];
  state.scriptScene=typeof previous.scriptScene==="string"?previous.scriptScene:"";
  state.speaker=typeof previous.speaker==="string"?previous.speaker:null;
  state.songGroup=typeof previous.songGroup==="string"?previous.songGroup:null;
  state.view=Object.hasOwn(renders,previous.view)?previous.view:project.startsWith("comic/")?"script":"concept";
  locateNext=!Object.hasOwn(renders,previous.view);
  state.filmRecords=false;
  if (isFilm()) {
    state.view="delivery";
    locateNext=false;
  }
  state.editorKind=previous.editorKind==="asset"?"asset":"shot";
  state.editorId=previous.editorId??null;
  state.candidateGroup=previous.candidateGroup??null;
  state.candidateGroups=new Map(Array.isArray(previous.candidateGroups)?previous.candidateGroups.filter(x=>Array.isArray(x)&&x.length===2):[]);
  if(!state.candidateGroups.size&&state.candidateGroup&&["candidates","stills","video","delivery"].includes(previous.view))
    state.candidateGroups.set(previous.view,state.candidateGroup);
  state.candidatePair=new Map(Array.isArray(previous.candidatePair)?previous.candidatePair.filter(x=>Array.isArray(x)&&x.length===2):[]);
  // Migrate prior unscoped A/B comparisons only into the previously saved stage.
  if(["candidates","stills","video","delivery"].includes(previous.view)) {
    for(const [key,pair] of state.candidatePair) {
      try {
        if(JSON.parse(key).length===4) {
          state.candidatePair.set(JSON.stringify([previous.view,key]),pair);
          state.candidatePair.delete(key);
        }
      } catch { /* ignore malformed old preference keys */ }
    }
  }
  state.mediaFilter=valid.includes(previous.mediaFilter)?previous.mediaFilter:"all";
  state.mediaLimit=Number.isInteger(previous.mediaLimit)?Math.max(36,Math.min(5000,previous.mediaLimit)):36;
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
  if (row.category==="short") return "short";
  if (row.kind === "mv") return "mv";
  if (row.kind === "comic" || row.kind === "animation") return "comic";
  return "other";
}

function isFilm() {
  return state.snapshot?.category==="short" || state.projects.some(row=>row.id===state.projectId && projectGroupKey(row)==="short");
}

function projectItem(row) {
  return e("button", {
    type:"button", className:"project-item", "data-focus-key":row.id, title:val(row.title ?? row.id), "aria-current":row.id === state.projectId ? "page" : undefined,
    on:{click:() => openProject(row.id)},
  }, e("span", {className:"project-icon", "aria-hidden":"true"}, ({short:"短",mv:"MV",comic:"漫"})[projectGroupKey(row)] ?? "·"),
  e("span", {}, e("strong", {}, val(row.title ?? row.id)), e("small", {},
    row.category==="short"?"小短片":kindName(row.kind, row.id), status(row.status))));
}

function projectSeries(row) {
  const parts = row.id.split("/");
  return projectGroupKey(row) === "comic" && parts.length > 2 ? parts.slice(0,2).join("/") : null;
}

function projectHeading(row, title) {
  const series = projectSeries(row)?.split("/")[1]?.trim();
  const name = val(title).trim();
  if (!series) return name;
  const prefix = name.slice(0, series.length);
  const included = prefix.toLowerCase() === series.toLowerCase() &&
    (!name.slice(series.length) || /^[\s·•:：—–_\-《（(【]/u.test(name.slice(series.length)));
  return included ? name : series + " · " + name;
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
        savePrefs();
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
  for (const [key, label] of [["mv", "MV"], ["short","小短片"], ["comic", "漫剧"], ["other", "其他"]]) {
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
  const scroll=firstProjectsRender?browsing.sidebar:sidebar()?.scrollTop;
  firstProjectsRender=false;
  const host=byId("project-list"), focus=captureFocus(host);
  host.replaceChildren(...nodes);
  restoreFocus(host,focus);
  if(Number.isFinite(scroll)) sidebar().scrollTop=scroll;
}

function readProjects(showError = false) {
  if(listRequest) {listRequest.showError ||= showError;return listRequest.promise;}
  const request={showError,promise:null};listRequest=request;
  request.promise=readProjectList(request).finally(()=>{if(listRequest===request)listRequest=null;});
  return request.promise;
}
async function readProjectList(request) {
  const serial = ++projectListSerial;
  try {
    const data = await api("/api/projects");
    if (serial !== projectListSerial) return;
    if (!Array.isArray(data.projects)) throw new Error("项目列表读取不完整。");
    if(noticeOwner==="projects") notify(null);
    const projects = list(data.projects).filter(row => typeof row?.id === "string");
    const rawMessage = typeof data.message === "string" ? data.message : null;
    if (!eq(projects, state.projects) || rawMessage !== state.projectMessage || firstProjectsRender) {
      state.projects = projects;
      state.projectMessage = rawMessage;
      renderProjects();
    }
    if (state.projectId && !rawMessage && !projects.some(row => row.id === state.projectId)) {
      clearProject();
      notify("所选项目已不在项目列表中。","warn");
      return;
    }
    if (!state.projectId && browsing.active && projects.some(row=>row.id===browsing.active)) {
      await openProject(browsing.active);
    } else if (!state.projectId && projects.length === 1 && projects[0].status === "ready") {
      await openProject(projects[0].id);
    }
    if (!state.projectId) connection("本机在线", "good");
  } catch (error) {
    if (serial !== projectListSerial) return;
    if (!state.projectId) connection("无法读取本机服务", "bad");
    if (request.showError) notify(error.message, "bad", "projects");
  }
}

function projectFacts(snapshot) {
  const shots=list(snapshot?.shots);
  const facts=[];
  if (shots.length && shots.every(row=>Number.isFinite(row.duration) && row.duration>0)) {
    const seconds=Math.round(shots.reduce((sum,row)=>sum+row.duration,0));
    facts.push("分镜 "+Math.floor(seconds/60)+":"+String(seconds%60).padStart(2,"0"));
  }
  if (snapshot?.kind==="mv") {
    const bpm=snapshot.project?.music?.bpm;
    if (Number.isFinite(bpm) && bpm>0) facts.push("设定 "+bpm+" BPM");
  } else {
    const cast=new Set(shots.flatMap(row=>list(row.cast)).filter(person=>typeof person==="string" && person.trim()));
    if (cast.size) facts.push(cast.size+" 位角色");
    const scenes=new Set(shots.map(row=>row.scene_id).filter(Boolean));
    if (scenes.size) facts.push(scenes.size+" 个场景");
  }
  const spec=snapshot?.project?.production;
  if (Number.isInteger(spec?.width) && Number.isInteger(spec?.height)) facts.push(spec.width+" × "+spec.height);
  if (Number.isFinite(spec?.fps)) facts.push(spec.fps+" fps");
  return facts.join("  ·  ");
}

function renderSummary() {
  const item = state.projects.find(item => item.id === state.projectId);
  const summary = byId("project-summary");
  const snapshot = state.snapshot;
  const sample=isFilm() && !state.filmRecords && filmPreview(snapshot);
  const identity = JSON.stringify([state.projectId, item?.title, item?.status, item?.category, state.filmRecords, sample?.manifest_sha256, snapshot?.title, snapshot?.revision, snapshot?.state_revision, snapshot?.outline,snapshot?.recent, snapshot?.counts,state.snapshotStale,state.jobsStale,state.monitorStale,state.view]);
  if (summaryKey === identity) return;
  summaryKey = identity;
  const focus=captureFocus(summary);
  if (!state.projectId) {
    summary.replaceChildren(e("div", {className:"summary-main"},
      e("span", {className:"eyebrow"}, "制作工作台"),
      e("h1", {}, "选择一个项目查看进度"),
      e("p", {}, "从左侧项目库进入 MV、小短片或漫剧，查看进度、素材、镜头和成片。")),
      e("div", {className:"welcome-steps"},
        [["01","选择项目"], ["02","预览素材与镜头"], ["03",viewer ? "查看制作进度" : "审核与制作"]].map(([n,label]) =>
          e("div", {}, e("span", {"aria-hidden":"true"}, n), e("strong", {}, label)))));
    return;
  }
  const counts = snapshot?.counts ?? {};
  const comic=state.projectId.startsWith("comic/");
  const voiced=list(snapshot?.shots).filter(row=>row.narration ||
    ["dialogue","voiceover","singing"].includes(row.production?.dialogue?.mode)).length;
  const sections=snapshot?.music_timeline?.timeline?.sections;
  const lead=comic ? ["dialogue","有声镜",snapshot ? voiced : null] :
    Array.isArray(sections) && sections.length ? ["music","歌曲段落",sections.length] :
    ["music","可试听候选",Array.isArray(snapshot?.music?.candidates) ? readyMusicCount(snapshot.music) : null];
  const metrics = sample ? [["delivery","样片秒数",Math.round(sample.frames/sample.fps*100)/100],
    ["shots","镜头",counts.shots],["post","封面",sample.covers.length]] :
    [lead, ["shots","镜头",counts.shots], ["media","媒体",counts.media]];
  const path = state.projectId + (snapshot?.revision ? " · 版本 "+snapshot.revision.slice(0,12) : "");
  summary.replaceChildren(
    e("div", {className:"summary-main"},
      e("div", {className:"summary-meta"},
        e("span", {className:"eyebrow"}, isFilm()?"小短片":kindName(snapshot?.kind ?? item?.kind, state.projectId)),
        state.snapshotStale ? e("span",{className:"pill", "data-tone":"warn"}, snapshot?.outline ? "仅有文稿 · 记录读取失败" : snapshot ? "上次缓存 · 更新失败" : "读取失败") :
          snapshot?.recent ? e("span",{className:"pill","data-tone":"live"},"上次读取 · 后台更新中") :
          snapshot && !snapshot.outline ? null : e("span",{className:"pill","data-tone":"live"}, snapshot ? "文稿已就绪 · 正在读取制作记录" : "读取中")),
      (state.jobsStale || (state.view==="monitor"&&state.monitorStale)) ? e("span",{className:"pill","data-tone":"warn",role:"status"},"监控记录可能过期") : null,
      e("h1", {}, projectHeading({id:state.projectId, kind:snapshot?.kind ?? item?.kind}, snapshot?.title ?? item?.title ?? state.projectId)),
      e("p", {className:"project-facts"},sample?"样片 · "+sample.size.join(" × ")+" · "+sample.fps+" fps · "+sample.frames+" 帧":projectFacts(snapshot)),
      e("small", {className:"path-label",title:path}, path)),
    e("div", {className:"summary-metrics", "aria-label":"项目概览"},
      metrics.map(([key,label,count]) => e("button", {type:"button",className:"summary-metric", "data-metric":key,
        "aria-current":state.view===key?"page":undefined, title:"查看"+label,
        disabled:!Number.isFinite(count), on:{click:()=>switchView(key)}},
        e("strong", {}, Number.isFinite(count) ? String(count) : "—"),
        e("span", {}, label)))));
  restoreFocus(summary,focus);
}


function renderNavigation() {
  nav.hidden = !state.projectId;
  if (libraryToggle) libraryToggle.hidden=!state.projectId;
  if (!state.projectId && stagePicker) stagePicker.hidden=true;
  if (!state.projectId) return;
  const kind = state.projectId.startsWith("comic/") ? "comic" : "mv";
  const full=state.snapshot && !state.snapshot.outline;
  let model=deriveTimeline(full ? state.snapshot : null,full && !state.snapshotStale ? state.jobs : null,kind);
  if (isFilm()) model=filmTimeline(model,full ? state.snapshot : null,state.filmRecords);
  // A missing response says nothing about the evidence for any individual stage.
  if (!full || state.snapshotStale || state.snapshot.recent) {
    model.next=null;
    model.readState=state.snapshotStale ? (full ? "stale" : "failed") : full ? "recent" : "loading";
    model.shotCount=state.snapshot?.counts?.shots;
  }
  const identity = JSON.stringify([state.projectId,state.view,model,state.snapshotStale]);
  if (timelineKey === identity) return;
  const previousProject = timelineKey ? JSON.parse(timelineKey)[0] : null;
  const rail=railNode();
  const scrollLeft=previousProject===state.projectId ? rail?.scrollLeft : prefs()?.rail??0;
  timelineKey = identity;
  const focus=captureFocus(nav);
  nav.replaceChildren(...renderTimeline(model,state.view,viewer));
  restoreFocus(nav,focus);
  if (stagePicker) {
    const options=[...model.stages,{id:"candidates",label:"候选对比"},{id:"monitor",label:"生产监控"}];
    stagePicker.replaceChildren(...options.map(row=>e("option",{value:row.id},row.label)));
    stagePicker.value=state.view;
  }
  const nextRail = [...nav.querySelectorAll("ol")].find(node => node.className === "production-rail" || node.getAttribute("class") === "production-rail");
  if (nextRail && Number.isFinite(scrollLeft)) nextRail.scrollLeft = scrollLeft;
  if (nextRail && (previousProject!==state.projectId || lastView!==state.view)) {
    const selected=[...nextRail.querySelectorAll("button[data-view]")].find(node=>node.dataset.view===state.view);
    const viewport=nextRail.getBoundingClientRect?.(), box=selected?.getBoundingClientRect?.();
    if(viewport&&box) {
      if(box.left<viewport.left) nextRail.scrollLeft+=box.left-viewport.left;
      else if(box.right>viewport.right) nextRail.scrollLeft+=box.right-viewport.right;
    }
  }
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
        if (value.playing && node.paused !== false && typeof node.play === "function") node.play()?.catch?.(() => {});
      } catch { /* browser may decline seeking/playback */ }
    };
    if (node.readyState === 0) node.addEventListener("loadedmetadata",restore,{once:true});
    else restore();
  }
}
function render(preservePlayback = false) {
  const host = byId("view-content");
  const sameView=lastProject===state.projectId&&lastView===state.view&&Boolean(state.snapshot);
  if(sameView) rememberView();
  const saved=prefs()?.views?.[state.view];
  const focus=sameView?captureFocus(host):null;
  renderSummary();
  renderNavigation();
  lastView=state.view;
  const waiting = state.snapshot?.outline && (!["script","concept","shots"].includes(state.view) ||
    (state.view==="shots" && state.editorKind==="asset"));
  lastProject=state.snapshot && !waiting ? state.projectId:null;
  if (!state.projectId) {
    host.replaceChildren();
    return;
  }
  if (!state.snapshot || waiting) {
    if (state.snapshotStale) {
      host.replaceChildren(e("div",{className:"panel reading-progress"},empty("未能核验当前记录","点击右上角刷新可重新读取。"),button("重新读取",refreshNow)));
    } else {
      const comic=state.projectId.startsWith("comic/");
      host.replaceChildren(e("div",{className:"panel reading-progress",role:"status"},
        e("strong",{},waiting?"正在读取媒体与制作记录…":"正在读取工程…"),
        waiting ? e("div",{className:"actions"},
          button(comic?"先看剧本":"先看创意与歌词",()=>switchView(comic?"script":"concept")),
          button("浏览镜头",()=>showShot(state.snapshot.shots[0]?.shot_id))) : null));
    }
    return;
  }
  const playback = preservePlayback === true ? capturePlayback(host) : null;
  const spec=state.snapshot.project?.production;
  host.dataset.orientation=spec?.height>spec?.width ? "portrait" : "landscape";
  const draw=()=> (isFilm() && !state.filmRecords ? filmStage(ctx) : null) ?? renders[state.view](ctx);
  const view=preservePlayback===true && sameView ? reuseMedia(host,draw) : draw();
  host.replaceChildren(view);
  if (playback) restorePlayback(host,playback);
  restoreFocus(host,focus);
  restoreViewport(host,saved);
  savePrefs();
}

async function readOutline(project, serial, signal) {
  let outline;
  const visit=recentViews.get(project);
  const cached=visit && performance.now()-visit.at<60000 ? visit.snapshot : null;
  try {outline=await api("/api/project/outline",{project,recent:!cached},{signal});}
  catch {return;} // The complete read remains authoritative, including any error.
  if (serial!==snapshotSerial || project!==state.projectId || state.snapshot || state.snapshotStale || !outline?.outline) return;
  const previous=cached ?? outline.recent;
  if (previous?.revision && previous.revision===outline.revision) {
    state.snapshot={...previous,recent:true};
    if (locateNext) state.view=deriveTimeline(previous,[],previous.kind).next?.id ?? state.view;
    locateNext=false;
  } else {
    state.snapshot={...outline,media:[],candidates:[]};
  }
  render();
}

async function readSnapshot(project = state.projectId, {force = false, showError = false, checkOnly = false, reuse = false} = {}) {
  if (!project || project !== state.projectId) return;
  const running=activeRequest?.project===project && activeRequest.selection===projectSelectionSerial && !activeRequest.controller.signal.aborted ? activeRequest : null;
  if (running) {
    // Browser abort does not cancel an already executing synchronous API
    // read. Reuse an in-flight fresh read, rather than making it compete
    // with a duplicate full evidence check.
    running.showError ||= showError;
    if (!force) return running.promise;
    // A conditional observation is not a forced fresh verification. Queue
    // exactly one full read after it finishes. A joined failed full read
    // can also be retried once by the user's explicit refresh request.
    if (!running.followup) running.followup=(async()=>{
      await running.promise;
      if (state.projectId!==project || projectSelectionSerial!==running.selection) return;
      if (!running.observed && !running.reuse && !state.snapshotStale) return;
      if (activeRequest===running) activeRequest=null;
      return readSnapshot(project,{force:true,showError:true});
    })();
    return running.followup;
  }
  activeRequest?.controller.abort();
  const controller=new AbortController();
  const serial = ++snapshotSerial;
  const observed=checkOnly && !state.snapshotStale ? state.snapshot?.observation_revision : null;
  const request={project,controller,selection:projectSelectionSerial,observed,showError,reuse,promise:null,followup:null};
  if (!state.snapshot) void readOutline(project,serial,controller.signal);
  const started=Date.now();
  const elapsed=!state.snapshot || state.snapshot.outline ? setInterval(()=>{
    if (serial!==snapshotSerial || project!==state.projectId) return;
    const clock=byId("timeline-elapsed");
    if (clock) clock.textContent="已等待 "+Math.floor((Date.now()-started)/1000)+" 秒";
  },1000) : null;
  const promise = (async () => {
    try {
      const result = await api("/api/project", {project,if_observed:observed,reuse},{signal:controller.signal});
      if (serial !== snapshotSerial || state.projectId !== project) return;
      if (observed && result?.unchanged && result.observation_revision===observed) return;
      if (!result?.revision || !Array.isArray(result.shots)) throw new Error("工程记录不完整，请刷新。");
      const previous = state.snapshot;
      const wasStale = state.snapshotStale;
      state.snapshot = result;
      state.snapshotStale = false;
      recentViews.delete(project);
      if (!result.warnings?.length && result.observation_revision) {
        recentViews.set(project,{at:performance.now(),snapshot:result});
        if (recentViews.size>2) recentViews.delete(recentViews.keys().next().value);
      }
      if(noticeOwner==="snapshot") notify(null);
      if(!previous || previous.outline) {
        const model=deriveTimeline(result,state.jobs,result.kind);
        const available=[...model.stages.map(stage=>stage.id),"candidates","monitor"];
        if(locateNext||!available.includes(state.view)) {
          const next=model.next?.id??available[0];
          if(Object.hasOwn(renders,next)) state.view=next;
        }
        locateNext=false;
      }
      if (request.showError || !state.live || wasStale) connection(state.live ? "实时连接" : "定期更新", state.live ? "good" : "neutral");
      const revisionChanged = previous?.revision !== result.revision;
      const changed = revisionChanged || !previous || previous.outline || previous.media_revision !== result.media_revision ||
        (result.state_revision ? previous.state_revision !== result.state_revision : !eq(previous, result));
      if (!changed && !request.showError && !wasStale && !previous?.recent) return;
      if (state.view === "shots" && revisionChanged && previous && !previous.outline) {
        const draft = draftIfCurrent();
        if (dirtyKeys(draft).length && draft.revision !== result.revision) {
          notify("项目版本已更新。你的草稿已保留，核对后可重新保存。", "warn");
        }
      }
      const visibleChanged = !previous || previous.outline || (previous.recent && !eq({...previous,recent:undefined},result)) ||
        visibleChange(previous,result,revisionChanged,changed);
      if (visibleChanged) render(true);
      else {renderSummary(); renderNavigation();}
    } catch (error) {
      if (serial !== snapshotSerial || state.projectId !== project) return;
      state.snapshotStale = true;
      recentViews.delete(project);
      state.live = false;
      if (!state.snapshot || state.snapshot.outline) render();
      else {renderSummary(); renderNavigation();}
      if (request.showError || !state.snapshot) notify(error.message, "bad", "snapshot");
      connection("项目更新受阻", "warn");
    }
  })();
  request.promise=promise;
  activeRequest=request;
  try {await promise;} finally {
    clearInterval(elapsed);
    if (activeRequest===request) activeRequest=null;
  }
}

function visibleChange(previous,result,revisionChanged,changed) {
  if (state.view==="media") return !eq(mediaIdentity(previous),mediaIdentity(result));
  if (["script","concept"].includes(state.view)) return revisionChanged;
  if (isFilm() && !state.filmRecords) return changed;
  if (state.view==="music") {
    return revisionChanged || ["music","music_timeline","music_analysis"].some(key=>!eq(previous[key],result[key]));
  }
  if (state.view==="dialogue") {
    const voice=data=>[data.flow?.intent?.timeline?.shots,list(data.media).filter(row=>row.kind==="audio")];
    return revisionChanged || !eq(voice(previous),voice(result));
  }
  return changed;
}

function mediaIdentity(data) {
  if (!data) return null;
  return [data.media, data.project?.music?.lyrics, data.flow?.intent?.timeline, data.storyboard?.timeline, data.asset_tasks, data.candidates,
    data.revision,data.production?.plan_id,data.production?.evidence?.facts?.shots,
    data.project?.production?.height, data.project?.production?.width,
    // Author declaration ordering and display labels can change even when the
    // task fingerprint/media state don't: compare the actual rendered projection.
    orderedAssets(data).map(task=>[task.task_id,assetName(task,data)])];
}

function readMonitoring(project = state.projectId) {
  const wantMonitor=state.view==="monitor";
  const current=monitorRequest;
  if(current && current.project===project && !current.controller.signal.aborted) {
    if(wantMonitor&&!current.wantMonitor&&!current.followup) {
      current.followup=current.promise.then(()=> state.projectId===project && state.view==="monitor" ? readMonitoring(project) : null);
    }
    return current.followup??current.promise;
  }
  current?.controller.abort();
  const request={project,wantMonitor,controller:new AbortController(),promise:null,followup:null};monitorRequest=request;
  request.promise=readMonitoringOnce(request).finally(()=>{if(monitorRequest===request)monitorRequest=null;});
  return request.promise;
}
async function readMonitoringOnce(request) {
  const {project,wantMonitor,controller}=request;
  const serial = ++monitoringSerial;
  const [monitor, jobs] = await Promise.allSettled([
    wantMonitor ? api("/api/monitor",{}, {signal:controller.signal}) : state.monitor,
    project ? api("/api/jobs", {project},{signal:controller.signal}) : null,
  ]);
  if (project !== state.projectId || serial !== monitoringSerial || controller.signal.aborted) return;
  const observed = monitor.status === "fulfilled" ? monitor.value : state.monitor;
  const newJobs = jobs.status === "fulfilled" && jobs.value ? list(jobs.value.jobs) : state.jobs;
  const jobsStale=Boolean(project) && jobs.status!=="fulfilled";
  const monitorStale=wantMonitor ? monitor.status!=="fulfilled" : state.monitorStale;
  const changed = !eq(observed, state.monitor) || !eq(newJobs, state.jobs) || jobsStale!==state.jobsStale || monitorStale!==state.monitorStale;
  state.monitor = observed;
  state.jobs = newJobs;
  state.jobsStale=jobsStale;
  state.monitorStale=monitorStale;
  if (changed) {
    if (state.view === "monitor" && !dialog.open && !state.writePending) render(true);
    else {renderSummary();renderNavigation();}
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
  let eventSerial=0;
  const changed = event => {
    if (!current() || document.hidden) return;
    let payload;
    try {payload = JSON.parse(event.data);} catch {payload = {};}
    const upToDate=()=>!state.snapshotStale && (payload?.observation_revision ?
      payload.observation_revision===state.snapshot?.observation_revision :
      payload?.media_revision && payload.media_revision===state.snapshot?.media_revision &&
      payload.state_revision===state.snapshot?.state_revision);
    const serial=++eventSerial;
    clearTimeout(projectTimer);
    if(upToDate()) return;
    projectTimer=setTimeout(async()=>{
      // The initial detail fetch may already include this SSE change. Wait
      // for it, then compare the observation again before fetching a second
      // expensive snapshot. If the event is newer, do not lose the update.
      const waited=activeRequest?.project===project;
      if(waited) await activeRequest.promise;
      if(!current()||document.hidden||serial!==eventSerial||upToDate()) return;
      // Hashes are unordered: the delayed event can be older than the
      // latest completed read. Ask the cheap observation endpoint only
      // in this race; a real new revision still takes the full fresh path.
      void readSnapshot(project,{checkOnly:true});
    },330);
  };
  source.addEventListener("change", changed);
  source.addEventListener("snapshot", changed);
}

function clearProject() {
  rememberView();
  toggleLibrary(true);
  activeRequest?.controller.abort();
  monitorRequest?.controller.abort();monitorRequest=null;
  closeDialog();
  openEvents(null);
  ++snapshotSerial;
  ++monitoringSerial;
  ++projectSelectionSerial;
  state.projectId = null;
  state.snapshot = null;
  state.snapshotStale = false;
  state.jobs = null;state.jobsStale=false;state.monitorStale=false;
  state.editorId = null;
  state.candidateGroup = null;
  state.candidateGroups.clear();
  state.candidatePair.clear();
  state.mediaFilter = "all";
  state.mediaLimit = 36;
  timelineKey = null;
  savePrefs();
  renderProjects();
  render();
}
async function openProject(project) {
  toggleLibrary(false);
  if (state.projectId === project && (state.snapshot || activeRequest) && !state.snapshotStale) return;
  rememberView();
  closeDialog();
  ++projectSelectionSerial;
  state.projectId = project;
  state.snapshot = null;
  state.snapshotStale = false;
  restorePrefs(project);
  monitorRequest?.controller.abort();monitorRequest=null;
  state.jobs = null;state.jobsStale=false;state.monitorStale=false;
  state.monitor = null;
  ++snapshotSerial;
  notify(null);
  connection("读取项目中", "neutral");
  renderProjects();
  render();
  openEvents(project);
  await Promise.all([readSnapshot(project, {force:true, showError:true, reuse:true}),
    readMonitoring(project)]);
}

async function refreshNow() {
  if (!state.projectId) notify(null);
  const project=state.projectId;
  if (!project) return readProjects(true);
  connection("正在刷新", "neutral");
  await Promise.all([readProjects(true),readSnapshot(project, {force:true, showError:true}), readMonitoring(project)]);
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

const ctx = {viewer, state, api, render, notify, run, refreshNow, openDialog, closeDialog, ask, getDraft, dropDraft, rebaseDraft, assetCandidateActions, showShot};

function showShot(id) {
  state.editorKind="shot";
  state.editorId=id;
  if (state.view==="shots") return render();
  switchView("shots");
  document.querySelector?.(".shot-details")?.scrollIntoView?.({block:"start"});
}
function switchView(view) {
  if (!view || !Object.hasOwn(renders, view)) return;
  locateNext=false;
  if (state.view===view) return;
  rememberView();
  state.view = view;
  render();
  if (view === "monitor") void readMonitoring();
}
nav.addEventListener("click", event => {
  const view=event.target.closest("button[data-view]")?.dataset.view;
  if (view==="film-toggle" && isFilm()) {
    state.filmRecords=!state.filmRecords;
    if (state.view==="delivery") render();
    else switchView("delivery");
    return;
  }
  switchView(view);
});
function toggleLibrary(open) {
  libraryToggle?.setAttribute("aria-expanded",String(open));
  byId("library")?.setAttribute("data-folded",String(!open));
}
libraryToggle?.addEventListener("click",()=>{
  const opening=libraryToggle.getAttribute("aria-expanded")!=="true";
  toggleLibrary(opening);
  if (opening) byId("project-filter").focus();
});
stagePicker?.addEventListener("change",()=>{
  switchView(stagePicker.value);
  byId("view-content").scrollIntoView?.({block:"start"});
});
if (stagePicker && typeof IntersectionObserver==="function") {
  new IntersectionObserver(([entry])=>{
    stagePicker.hidden=!state.projectId || entry.isIntersecting || entry.boundingClientRect.bottom>60;
  },{rootMargin:"-60px 0px 0px 0px"}).observe(nav);
}
// Keep the page being read if the user starts interacting with the early text.
for (const event of ["pointerdown","wheel","keydown"]) {
  byId("view-content").addEventListener(event,()=>{if (state.snapshot?.outline) locateNext=false;},{passive:true});
}
byId("project-filter").value=browsing.query;
byId("project-filter").addEventListener("input",()=>{renderProjects();savePrefs();});
globalThis.addEventListener?.("pagehide",rememberView);
globalThis.addEventListener?.("beforeunload",rememberView);
if(globalThis.history && "scrollRestoration" in globalThis.history) globalThis.history.scrollRestoration="manual";
if(sidebar()) sidebar().scrollTop=browsing.sidebar;
byId("refresh").addEventListener("click", refreshNow);
document.addEventListener("visibilitychange", () => {
  if (!state.projectId) return;
  if (document.hidden) {
    openEvents(null);
  } else {
    openEvents(state.projectId);
    void readSnapshot(state.projectId,{checkOnly:true});
    void readMonitoring();
  }
});
setInterval(() => {if (!document.hidden && !state.live) void readSnapshot(state.projectId,{checkOnly:true});}, 18000);
setInterval(() => {if (!document.hidden && state.projectId) void readMonitoring();}, 12000);
setInterval(() => {if (!document.hidden) void readProjects();}, 35000);
renderSummary();
void readProjects(true);
