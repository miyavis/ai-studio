import {button, details, element as e, empty, endpoint, fact, labeled, list, media, record, sectionTitle, selectInput, status, val} from "./studio-dom.js";
import {shotLabel, taskRows, assetDisplayName} from "./studio-views.js";
import {orderedShots} from "./studio-order.js";
import {formalReviewRecords, renderCandidates, validPlan} from "./studio-review.js";
import {renderSoundtrackStage} from "./studio-music.js";
import {deliveryProof, shotProgress} from "./studio-timeline.js";

const JOB = {
  production_render:"生成正式镜头", production_new_take:"生成另一条正式候选", production_recover:"恢复已提交的正式镜头",
  asset_render_plan:"准备素材渲染计划", asset_render:"生成素材", asset_recover:"恢复已提交的素材",
  quality_render_images:"旧版图片阶段（历史）", music_preflight:"只读音乐预检",
  postprocess_render:"成片放大／运动插帧", soundtrack_mix:"本机 Cue 混音", analysis_create:"本机音乐分析草稿", music_render:"生成音乐候选", music_recover:"恢复原音乐候选",
  director_compose:"合成正式成片",
};
const OBSERVE = {
  resolve_flow_intent:"流程、镜头或音轨资料不完整", resolve_requirements:"素材需求不完整",
  inspect_plan:"正式计划待核验", explicit_approve:"正式计划尚未批准", wait_for_attempt:"等待当前尝试",
  recover_attempt:"已有尝试等待恢复", propose_candidate:"素材候选尚待准备", inspect_submission:"作业提交尚未核验",
  prepare_review:"审核证据尚待准备", review:"审核证据待核对", approve:"尚未批准",
  render_approved_shot:"已批准镜头待渲染", qc_candidate:"候选待质检", apply_promotion:"素材候选待登记",
  resolve_registration_conflict:"素材登记存在冲突", check_existing_attempt:"已有任务待核验",
  inspect_candidate_history:"候选历史待核对", render_plan:"渲染计划尚待准备", review_plan:"正式计划待审核",
  review_candidates:"候选待审核", review_storyboard:"正式分镜待审核", inspect_asset_dag:"素材依赖待核验",
  inspect_quality:"质量闸门待核验", inspect_missing_images:"首帧记录尚不齐全",
  review_music_candidate:"音乐候选待试听与定稿", recover_music_candidate:"音乐原作业待恢复",
  prepare_music:"原创音乐候选或授权音频尚缺", review_music_timeline:"歌曲时间轴待审核",
  edit_music_timeline:"音乐时间轴编排未完成", director_select_stills:"正式首帧待选择",
  director_select_final:"正式视频待选择与导出", director_initialize:"统一导演台尚未初始化",
  review_analysis_draft:"音频分析草稿待核对", review_soundtrack:"声音 Cue 计划待复核",
  mix_soundtrack:"混音未完成", prepare_derivative:"后期派生尚待规划", director_strict_take:"演唱／对白严格 take 尚待准备",
  inspect_flow:"当前流程待核验", inspect_ledger:"任务回执待核验", render_plan_blocked:"素材渲染计划受阻",
};
function dateLabel(value) {
  if (value == null) return "未知";
  const date = new Date(typeof value === "number" ? value * 1000 : value);
  return Number.isFinite(date.valueOf()) ? date.toLocaleString("zh-CN", {hour12:false}) : "未知";
}

function count(value) { return Number.isInteger(value) && value >= 0 ? String(value) : "未知"; }

function capacity(bytes) {
  return Number.isFinite(bytes) && bytes >= 0 ? `${(bytes / 1073741824).toFixed(2)} GiB` : "未知";
}

function monitorPanel(monitor, refresh) {
  const queue = record(monitor?.queue);
  const system = record(monitor?.system);
  const gpu = record(monitor?.gpu);
  return e("section", {className:"panel"},
    sectionTitle("ComfyUI 全局队列", null, button("更新监控", refresh)),
    e("div", {className:"stats"},
      e("div", {className:"stat"}, e("span", {className:"muted"}, "连接"), e("strong", {}, status(monitor?.status))),
      e("div", {className:"stat"}, e("span", {className:"muted"}, "全局执行中"), e("strong", {}, count(queue.running))),
      e("div", {className:"stat"}, e("span", {className:"muted"}, "全局等待"), e("strong", {}, count(queue.pending)))),
    e("p", {className:"muted section-gap"}, [dateLabel(monitor?.checked_at),system.comfyui_version].filter(Boolean).join(" · ")),
    monitor?.progress?.reason ? e("p", {className:"muted"}, val(monitor.progress.reason)) : null,
    list(system.devices).map(device => e("p", {className:"muted"},
      `${val(device.name ?? device.type)}：可用显存 ${capacity(device.vram_free_bytes)} / ${capacity(device.vram_total_bytes)}`)),
    list(gpu.devices).map(device => {
      const utilization = Number.isFinite(device.utilization_percent) ? `${device.utilization_percent}%` : "未知";
      return e("p", {className:"muted"}, `GPU ${val(device.index)} 利用率：${utilization}（不是任务进度）`);
    }),
  );
}

function progressPanel(snapshot,phase) {
  const p=shotProgress(snapshot,phase);
  const metrics=p?[
    ["总镜数",p.total],["质检通过（GO）",p.go],["正式已选",p.selected],["待修",p.repair],
    ["失败",p.failed],["原作业进行/待恢复",p.running],[phase==="video"?"无匹配质检记录":"待质检",p.review],["未生成",p.pending],
  ]:[["计划镜头",list(snapshot.shots).length||null],["质检通过（GO）",null],["待修",null],["进行",null],["待质检",null],["未生成",null]];
  return e("section",{className:"panel section-gap"},sectionTitle("当前计划逐镜进度",p?(phase==="video"?"读取已有质检记录。每镜优先统计正式选用的版本，其次统计当前候选。":"按唯一镜号统计，不累计重复候选。"):"当前计划逐镜证据尚未核验；不以历史候选代替。"),
    e("div",{className:"stats"},metrics.map(([label,value])=>e("div",{className:"stat"},e("span",{className:"muted"},label),e("strong",{},value==null?"—":String(value))))));
}

function nativeJobPanel(snapshot) {
  const jobs=snapshot?.native_jobs;
  if (!Array.isArray(jobs)) return e("section",{className:"panel section-gap"},sectionTitle("导演 Agent 原作业"),
    empty("当前原作业证据尚未读取","全局队列不代表本项目。"));
  return e("section",{className:"panel section-gap"},sectionTitle("导演 Agent 原作业","以下为已记录的具体原作业，不推断 GPU 正在运行。"),
    jobs.length?jobs.map(job=>e("article",{className:"job"},
      e("div",{className:"head-line"},e("h3",{},Number.isInteger(job.shot_id)?shotLabel(job):"项目原作业"),status(job.state??job.status)),
      e("p",{className:"muted"},job.current_plan===true?"当前计划记录":"非当前计划记录",job.recoverable===true?" · 可恢复原作业":""),
      details("原作业技术信息",{attempt_id:job.attempt_id,job_id:job.job_id,plan_id:job.plan_id,status:job.status}))):
      empty("无已记录待处理的 Agent 原作业","本项目记录为空；与全局 GPU 队列分开显示。"));
}

function logs(job) {
  const listed = list(job.logs).map(line => typeof line === "string" ? line : val(line?.message, ""));
  if (job.error) listed.push(typeof job.error === "string" ? job.error : val(job.error.message, ""));
  return listed.filter(Boolean).join("\n");
}

function jobPanel(ctx) {
  const {state} = ctx;
  const jobs = state.jobs;
  return e("section", {className:"panel section-gap"},
    sectionTitle("本站发起的项目任务"),
    jobs?.length ? jobs.map(job => e("article", {className:"job"},
      e("div", {className:"head-line"}, e("h3", {}, JOB[job.type] ?? val(job.type)), status(job.state)),
      e("dl", {className:"fact-list"}, fact("作业 ID", job.job_id, true), fact("开始时间", dateLabel(job.started_at)),
        job.finished_at ? fact("结束时间", dateLabel(job.finished_at)) : null),
      ["queued","running"].includes(job.progress?.status) ? e("p", {className:"muted"},
        `已验证原作业：${job.progress.status === "queued" ? "在 ComfyUI 全局队列中等待" : "在 ComfyUI 中运行"}`,
        Number.isInteger(job.progress.queue_position) ? ` · 全局位置 ${job.progress.queue_position}` : "") : null,
      job.progress?.reason ? e("small", {}, val(job.progress.reason)) : null,
      logs(job) ? details("任务日志与错误", logs(job), {open:job.state === "failed"}) : null,
      job.result && Object.keys(record(job.result)).length ? details("任务结果", job.result) : null,
    )) : empty(Array.isArray(jobs) ? "暂无本站任务记录" : "当前项目任务状态未知",
      Array.isArray(jobs) ? "本站未记录任务；另看导演 Agent 原作业。" : "等待状态服务，或尝试手动更新。"));
}

function assetTask(ctx, task) {
  const {state} = ctx;
  const latest = list(task.history?.attempts).at(-1);
  return e("article", {className:"job","data-view-key":"monitor-asset:"+task.task_id}, e("div", {className:"head-line"}, e("h3", {}, assetDisplayName(task,state.snapshot)), status(task.status)),
    details("任务技术编号",task.task_id),
    latest ? e("p", {className:"muted"}, "最近记录：", status(latest.status)) : null,
    list(task.reasons).length ? e("p", {className:"muted"}, task.reasons.map(value => val(value)).join("；")) : null);
}

function productionRecord(ctx, shot) {
  const latest = shot.latest_attempt;
  const strictTake = shot.render_mode === "pika-dialogue-take";
  return e("article", {className:"job shot-status-card","data-view-key":"shot:"+shot.shot_id},
    e("div", {className:"head-line"}, e("h3", {}, shotLabel(shot)), status(shot.candidate_status ?? shot.status)),
    e("p", {className:"muted"}, `路由：${val(shot.workflow_id)} · 尝试：${count(shot.attempt_count)}`),
    latest ? details("最近尝试",latest) : null,
    strictTake ? e("p", {className:"muted"}, ["comic","animation"].includes(ctx.state.snapshot.kind)?"视频候选静音；有对白时结合最终混音核对口型。":"视频候选静音；最终合成使用定稿歌曲。") : null,
    list(shot.blocked_reasons).length ? e("p", {className:"muted"}, shot.blocked_reasons.map(value => val(value)).join("；")) : null,
  );
}

function nextActions(ctx) {
  const flow = record(ctx.state.snapshot.flow);
  const warnings = [...list(ctx.state.snapshot.warnings), ...list(flow.blocked_reasons)];
  const actions = list(ctx.state.snapshot.next_actions);
  return e("section", {className:"panel section-gap"}, sectionTitle("项目待办与阻断"),
    warnings.length ? e("ul", {className:"warning-list"}, [...new Set(warnings)].map(warning => e("li", {}, val(warning)))) : null,
    actions.length ? e("ol", {className:"timeline"}, actions.map(item =>
      e("li", {}, e("span", {}, OBSERVE[item.action] ?? val(item.action)), e("span", {className:"muted"},
        [Number.isInteger(item.shot_id) ? shotLabel(item) : "", item.reason ?? item.note ?? list(item.reasons).join("；")].filter(Boolean).join(" · "))))) :
      warnings.length ? null : e("p", {className:"muted"}, "暂无待办记录。"));
}

function shotGrid(ctx, formal) {
  const shots=orderedShots(formal.shots);
  if (!shots.length) return null;
  return e("details",{className:"panel production-fold section-gap"},
    e("summary",{},"正式镜头 · "+shots.length+" 镜"),
    e("div",{className:"shot-status-grid"},shots.map(shot=>productionRecord(ctx,shot))));
}

export function renderMonitor(ctx) {
  const {state} = ctx;
  const formal = record(state.snapshot.production);
  const tasks = taskRows(state.snapshot);
  return e("div", {className:"production-view"}, sectionTitle("生产监控"),
    e("div",{className:"monitor-columns"},
      monitorPanel(state.monitor, () => ctx.refreshNow()),
      jobPanel(ctx)),
    nativeJobPanel(state.snapshot),progressPanel(state.snapshot,state.snapshot.project?.production?.director?.phase),
    nextActions(ctx),
    shotGrid(ctx,formal),
    tasks.length ? e("details",{className:"panel production-fold section-gap"},
      e("summary",{},"素材任务 · "+tasks.length+" 项"),
      e("div",{className:"shot-status-grid"},tasks.map(task=>assetTask(ctx,task)))) : null);
}

export function renderVisualStage(ctx, phase) {
  const {snapshot} = ctx.state;
  const current = snapshot.project?.production?.director?.phase;
  const formal = record(snapshot.production);
  const mediaType = phase === "stills" ? "image" : "video";
  const active=current===phase;
  const rows=list(snapshot.candidates).filter(row=>row.type==="production" && row.stage===mediaType);
  const shots=new Set(rows.map(row=>row.shot_id)).size;
  const summary=rows.length ? "候选记录覆盖 "+shots+" 镜 · "+rows.length+" 个版本" : null;
  return e("div",{className:"production-view"},
    sectionTitle(phase==="stills"?"正式首帧":"视频制作",summary,
      active ? e("div",{className:"tag-row"},"当前计划",status(formal.approval_status??formal.status)) : null),
    active ? progressPanel(snapshot,phase) : null,
    active && list(formal.blocked_reasons).length ? e("ul",{className:"warning-list"},
      formal.blocked_reasons.map(reason=>e("li",{},val(reason)))) : null,
    renderCandidates(ctx,{mediaType}),
    active ? [shotGrid(ctx,formal),formalReviewRecords(ctx)] : null);
}

// Export records describe historical files. The media endpoint checks the
// recorded hash on playback; a manifest alone never marks a delivery complete.
export function exportPreview(ctx, includeDerivatives) {
  const {snapshot,projectId,candidateGroups}=ctx.state;
  const data=record(snapshot.postprocess), proof=deliveryProof(snapshot);
  const basename=path=>typeof path==="string"?path.split(/[\\/]/).at(-1):"未登记文件";
  // Current accepted delivery or master takes precedence over historical versions.
  let rows=[];
  if (snapshot.delivery) {
    rows=[...proof.independent.slice().sort((a,b)=>Number(b===proof.currentFinal)-Number(a===proof.currentFinal)||Number(b.visual_qc_go===true)-Number(a.visual_qc_go===true)).map(row=>({...row,id:"independent:"+row.sha256,label:row.visual_qc_go===true?"最终交付 · 独立验收通过":"独立后期 · 文件已核验",
      scope:(row===proof.currentFinal || row===proof.currentFormal)?"当前计划":"已核验历史/当前计划未核验"})),
      ...proof.formal.slice().sort((a,b)=>Number(b===proof.currentFormal)-Number(a===proof.currentFormal)).map(row=>({...row,id:"formal:"+row.export_id,label:"正式合成基准",scope:(row===proof.currentFinal || row===proof.currentFormal)?"当前计划":"已核验历史/当前计划未核验"}))];
  }
  if (proof.currentFormal && !proof.currentFinal) {
    const index=rows.findIndex(row=>row.id==="formal:"+proof.currentFormal.export_id);
    if (index>0) rows.unshift(...rows.splice(index,1));
  }
  if (includeDerivatives) {
    for (const row of list(data.derivatives)) if (validPlan(row.plan_id)) rows.push({...row,id:row.plan_id,path:row.destination,label:"历史后期记录",scope:"播放时核验摘要"});
  }
  if (snapshot.delivery) {
    for(const row of [...list(snapshot.delivery.formal_exports),...list(snapshot.delivery.independent)]) if(row?.verified!==true && typeof row.path==="string") rows.push({...row,id:"recorded:"+row.path,label:"历史记录 · 尚未核验",scope:"记录未核验",previewBlocked:true});
  }
  if (!rows.length) return null;
  const key=includeDerivatives?"post":"delivery";
  const selected=rows.find(row=>row.id===candidateGroups.get(key))??rows[0];
  candidateGroups.set(key,selected.id);
  const picker=selectInput(rows.map(row=>[row.id,row.label+" · "+basename(row.path)]),selected.id,
    {on:{change:event=>{candidateGroups.set(key,event.target.value);ctx.render();}}});
  const size=list(selected.size);
  const info=[size.length===2?size.join(" × "):null, Number.isFinite(selected.fps)?selected.fps+" fps":null,
    Number.isInteger(selected.frames)?selected.frames+" 帧":null,Number.isInteger(selected.frames)&&Number.isFinite(selected.fps)&&selected.fps>0?Math.round(selected.frames/selected.fps)+" 秒":null].filter(Boolean);
  const player=!selected.previewBlocked&&validPlan(selected.sha256)?media(projectId,{...selected,kind:"video"},{preload:"none"}):null;
  return e("section",{className:"panel export-preview"},
    e("div",{className:"head-line"},e("h3",{},selected.label),e("span",{className:"pill","data-tone":selected.verified===true&&selected.visual_qc_go===true?"good":"neutral"},selected.scope)),
    labeled("查看成片版本",picker),
    e("div",{className:"media-frame"},player??"暂无可核验的预览"),
    e("p",{className:"muted"},[...info,"播放时核对文件摘要"].join(" · ")),
    list(selected.sidecars).length?e("div",{},e("h4",{},"交付附件"),e("ul",{},list(selected.sidecars).map(row=>e("li",{},basename(row.path))))):null,
    details("技术路径及证据",{path:selected.path,sha256:selected.sha256,verification:selected.verification,sidecars:selected.sidecars}));
}

function shortPreview(ctx) {
  const {snapshot,projectId}=ctx.state;
  const data=snapshot.delivery, preview=data?.preview;
  if (data?.preview_status==="blocked") return e("section",{className:"panel"},
    e("h3",{},"样片证据不可核验"),e("p",{className:"muted"},"文件、工程版本或登记证据已变化；重新核对后才可预览。"));
  if (data?.preview_status!=="verified" || preview?.verified!==true) return null;
  const play=(item)=>item && validPlan(item.sha256) ? media(projectId,item,{preload:"none"}) : null;
  const frame=(item)=>e("div",{className:"media-frame"},play(item));
  const player=play(preview.video), first=preview.shots?.[0]?.still;
  if (player && first?.path && validPlan(first.sha256))
    player.setAttribute("poster",endpoint("/api/media",{project:projectId,path:first.path,sha256:first.sha256}));
  const portrait=preview.size?.[1]>preview.size?.[0];
  return e("section",{className:"panel export-preview short-film-preview"},
    e("div",{className:"head-line"},e("h3",{},"短片样片 · 文件已核验"),
      e("span",{className:"pill","data-tone":"neutral"},"非正式验收")),
    e("p",{className:"muted"},"登记规格："+list(preview.size).join(" × ")+" · "+preview.fps+" fps · "+
      preview.frames+" 帧 · "+Math.round(preview.frames/preview.fps*100)/100+" 秒 · SHA-256 与文件签名已核验，未代替解码质检或正式进度"),
    e("div",{className:portrait?"sample-layout sample-portrait":"sample-layout"},
      e("div",{className:"media-frame sample-player"},player),
      list(preview.covers).length || preview.audio ? e("div",{className:"sample-extras"},
        list(preview.covers).length?e("div",{},e("h4",{},"发布封面"),e("div",{className:"short-preview-grid"},list(preview.covers).map(frame))):null,
        preview.audio?e("div",{},e("h4",{},"样片配乐"),play(preview.audio)):null) : null),
    e("details",{className:"production-fold"},e("summary",{},"逐镜样片素材（"+list(preview.shots).length+" 镜）"),
      e("div",{className:"short-preview-grid"},list(preview.shots).map(shot=>e("article",{className:"panel"},
        e("h4",{},"镜 "+shot.shot_id+" · "+(shot.end_frame-shot.start_frame)+" 帧"),
        frame(shot.still),frame(shot.video))))));
}

export function renderDeliveryStage(ctx) {
  const {snapshot} = ctx.state;
  const comic = ["comic","animation"].includes(snapshot.kind);
  const current = snapshot.project?.production?.director?.phase;
  const music=snapshot.music;
  const track=music?.status==="approved" ? music.selected : null;
  const audio=track?.relpath && validPlan(track.sha256) ?
    media(ctx.state.projectId,{kind:"audio",path:track.relpath,sha256:track.sha256},{preload:"none"}) : null;
  const preview=exportPreview(ctx,false), sample=shortPreview(ctx);
  const ids=new Set(list(snapshot.shots).map(shot=>shot.shot_id));
  const videos=list(snapshot.candidates).filter(row=>row.type==="production" && row.stage==="video" &&
    current==="video" && validPlan(row.plan_id) && row.plan_id===snapshot.production?.plan_id &&
    row.status==="needs_human_qc" && validPlan(row.sha256) && ids.has(row.shot_id));
  const count=new Set(videos.map(row=>row.shot_id)).size;
  return e("div",{className:"production-view"},
    sectionTitle(comic?"配乐与合成":"合成成片",preview||sample?null:
      snapshot.delivery?.status==="blocked"||snapshot.postprocess?.status==="blocked"?"交付记录尚未核验":"暂未登记正式成片"),
    sample,preview,
    snapshot.production?.status==="blocked" && preview ? e("p",{className:"muted"},"当前生产计划存在阻断；上方已核验历史输出独立显示。") : null,
    progressPanel(snapshot,current),
    e("section",{className:"panel composition-inputs"},
      e("div",{className:"head-line"},e("h3",{},"当前视频计划"),
        current==="video" ? status(snapshot.production?.approval_status) : status("pending")),
      e("p",{className:"muted"},current==="video"?
        "当前候选覆盖 "+count+" / "+ids.size+" 镜（不等同质检通过）":"尚未进入视频阶段"),
      comic ? null : [e("div",{className:"head-line"},e("h3",{},"歌曲"),status(music?.status),
        "时间轴",status(snapshot.music_timeline?.status)),audio]),
    comic ? renderSoundtrackStage(ctx) : null);
}

function snapshotDeliveryLabel(snapshot) {
  const proof=deliveryProof(snapshot);
  if(snapshot.delivery) return proof.formal.length+" 个已核验正式基准 · "+proof.independent.length+" 个已核验独立版本";
  const data=record(snapshot.postprocess);
  return data.status==="blocked"?null:list(data.exports).length+" 个历史导出 · "+list(data.derivatives).length+" 个历史后期版本";
}

export function renderPostprocessStage(ctx) {
  const data=record(ctx.state.snapshot.postprocess);
  const sample=shortPreview(ctx), preview=exportPreview(ctx,true);
  return e("div",{className:"production-view"},sectionTitle("后期与交付",snapshotDeliveryLabel(ctx.state.snapshot)),
    sample,preview??(sample?null:empty(data.status==="blocked"||ctx.state.snapshot.delivery?.status==="blocked"?"交付记录尚未核验":"暂未登记正式成片")));
}
