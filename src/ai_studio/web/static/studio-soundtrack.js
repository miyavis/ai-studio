import {details, element as e, formatTime, list, media, record, sectionTitle, status, val} from "./studio-dom.js";

const HASH = /^[a-f0-9]{64}$/;
const ROLES = {op:"片头",ed:"片尾",theme:"主题",character:"角色动机",bgm:"场景配乐",ambience:"环境声",sfx:"镜头音效",silence:"有意留白"};
const valid = row => typeof row?.path === "string" && HASH.test(row.sha256 ?? "");

function assetCards(projectId,assets) {
  return e("div",{className:"card-grid"},
    assets.slice(0,100).map(row=>e("article",{className:"candidate-card"},
      e("div",{className:"head-line"},e("h3",{},val(row.asset_id)),status(row.status)),
      valid(row)?media(projectId,{path:row.path,kind:"audio"},{sha256:row.sha256,preload:"none"}):null,
      e("p",{className:"muted"},formatTime(row.duration_seconds),row.source?.kind === "authorized-series-copy" ? " · 系列素材" : ""))));
}

function cuePreview(plan) {
  if (!plan || !Number.isFinite(plan.sample_rate) || plan.sample_rate <= 0) return null;
  const mark=sample=>Number.isFinite(sample)?formatTime(sample/plan.sample_rate):"未标注";
  return e("div",{className:"timeline-layout section-gap"},
    e("article",{className:"panel"},e("h3",{},"声音 Cue"),
      e("ol",{className:"timeline"},list(plan.cues).map(row=>e("li",{},
        e("time",{},mark(row.start_sample),"–",mark(row.end_sample)),
        e("span",{},val(ROLES[row.role] ?? row.role)," · ",val(row.id)))))),
    e("article",{className:"panel"},e("h3",{},"对白压低与留白窗"),
      e("ol",{className:"timeline"},[...list(plan.duck_windows).map(row=>["压低配乐",row]),
        ...list(plan.silence_windows).map(row=>["配乐/音效留白",row])].map(([label,window])=>
          e("li",{},e("time",{},mark(window[0]),"–",mark(window[1])),e("span",{},label))))));
}

export function soundtrackControls(ctx,snap) {
  if(snap.kind !== "comic")return null;
  const design=record(snap.soundtrack);
  const timeline=record(design.timeline),assets=list(design.assets);
  const mix=timeline.mix;
  return e("section",{className:"panel section-gap"},sectionTitle("声音素材与 Cue 配乐","查看已登记的场景音乐、角色主题、片头片尾、音效、留白及混音记录。"),
    assetCards(ctx.state.projectId,assets),
    e("div",{className:"tag-row section-gap"},status(timeline.status),e("span",{},val(timeline.reason ?? design.reason,"当前时间轴"))),
    cuePreview(timeline.plan), details("当前声音计划",timeline.plan,{open:true}),
    valid(mix)?e("div",{className:"media-frame audio"},media(ctx.state.projectId,{path:mix.path,kind:"audio"},{sha256:mix.sha256})):null,
    mix?.metrics?details("实际混音响度与峰值核验",mix.metrics):null);
}
