import {button, details, element as e, empty, fact, list, record, same, sectionTitle, status, val} from "./studio-dom.js";
import {shotLabel, taskRows} from "./studio-views.js";
import {formalReviewActions, validPlan, validTake} from "./studio-review.js";
import {postprocessControls} from "./studio-postprocess.js";
import {directorControls} from "./studio-director.js";

const JOB = {
  production_render:"生成正式镜头", production_new_take:"生成另一条正式候选", production_recover:"恢复已提交的正式镜头",
  asset_render_plan:"准备素材渲染计划", asset_render:"生成素材", asset_recover:"恢复已提交的素材",
  quality_render_images:"旧版图片阶段（历史）", music_preflight:"只读音乐预检",
  postprocess_render:"成片放大／运动插帧", soundtrack_mix:"本机 Cue 混音", analysis_create:"本机音乐分析草稿", music_render:"生成音乐候选", music_recover:"恢复原音乐候选",
  director_compose:"合成正式成片",
};
const NEXT = {
  resolve_flow_intent:"补全流程、镜头或音轨资料", resolve_requirements:"补全素材需求", inspect_plan:"检查正式计划",
  explicit_approve:"查看证据后明确批准", wait_for_attempt:"等待当前尝试", recover_attempt:"恢复已有尝试",
  propose_candidate:"准备素材候选", inspect_submission:"到 ComfyUI 核对是否已经提交",
  prepare_review:"准备审核证据", review:"查看审核证据", approve:"明确批准",
  render_approved_shot:"渲染已批准的镜头", qc_candidate:"人工质检候选", apply_promotion:"核对后写入登记",
  resolve_registration_conflict:"处理已有素材登记冲突", check_existing_attempt:"检查已有任务",
  inspect_candidate_history:"检查候选历史", render_plan:"准备渲染计划",
  review_plan:"查看正式生产计划", review_candidates:"复核当前候选", review_storyboard:"查看正式分镜",
  inspect_asset_dag:"检查素材依赖", inspect_quality:"核对质量闸门", inspect_missing_images:"检查待生成首帧",
  review_music_candidate:"试听并人工选定歌曲", recover_music_candidate:"恢复原音乐作业",
  prepare_music:"生成原创候选或导入授权音频", review_music_timeline:"审核歌曲时间轴",
  edit_music_timeline:"编排章节、乐句、字幕与镜头", director_select_stills:"逐镜选择正式首帧",
  director_select_final:"逐镜选择正式视频并导出", director_initialize:"初始化统一导演台",
  review_analysis_draft:"核对本机音频分析草稿", review_soundtrack:"复核声音 Cue 计划",
  mix_soundtrack:"显式混音", prepare_derivative:"从已交付成片规划派生",
  director_strict_take:"为演唱／对白准备严格 take",
  inspect_flow:"检查当前流程", inspect_ledger:"检查真实任务回执", render_plan_blocked:"素材渲染计划受阻",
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
    sectionTitle("ComfyUI 与本机队列", "队列数来自 ComfyUI 全局，不等同于当前项目。", button("更新监控", refresh)),
    e("div", {className:"stats"},
      e("div", {className:"stat"}, e("span", {className:"muted"}, "连接"), e("strong", {}, status(monitor?.status))),
      e("div", {className:"stat"}, e("span", {className:"muted"}, "全局执行中"), e("strong", {}, count(queue.running))),
      e("div", {className:"stat"}, e("span", {className:"muted"}, "全局等待"), e("strong", {}, count(queue.pending))),
      e("div", {className:"stat"}, e("span", {className:"muted"}, "渲染进度"), e("strong", {}, "未知"))),
    e("p", {className:"muted section-gap"}, `检查时间：${dateLabel(monitor?.checked_at)} · ComfyUI 版本：${val(system.comfyui_version)}`),
    monitor?.progress?.reason ? e("p", {className:"muted"}, val(monitor.progress.reason)) : null,
    list(system.devices).map(device => e("p", {className:"muted"},
      `${val(device.name ?? device.type)}：可用显存 ${capacity(device.vram_free_bytes)} / ${capacity(device.vram_total_bytes)}`)),
    list(gpu.devices).map(device => {
      const utilization = Number.isFinite(device.utilization_percent) ? `${device.utilization_percent}%` : "未知";
      return e("p", {className:"muted"}, `GPU ${val(device.index)} 利用率：${utilization}（不是任务进度）`);
    }),
  );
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
    sectionTitle("当前项目任务", "恢复只查询或等待已有提交，不会重新提交。"),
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
    )) : empty(Array.isArray(jobs) ? "应用未记录当前项目的网页任务" : "当前项目任务状态未知",
      Array.isArray(jobs) ? "从命令行或其他服务发起的任务不会被伪装成本网页任务；可参考全局队列。" : "等待状态服务，或尝试手动更新。"));
}

function launch(ctx, title, payload, message) {
  const snapshot = ctx.state.snapshot;
  return () => ctx.ask(title, message, "确认提交", () =>
    ctx.run("jobs", payload, {revision:snapshot.revision, stateRevision:snapshot.state_revision}));
}

function durablePending(attempt) {
  return attempt?.status === "submitted" && validTake(attempt?.attempt_id);
}

function assetTask(ctx, task) {
  const {state} = ctx;
  const latest = list(task.history?.attempts).at(-1);
  const matching = state.jobs?.filter(job => job.type === "asset_render_plan" &&
    job.state === "succeeded" && same(job.result?.task_id, task.task_id)).at(0);
  const planId = matching?.result?.render_plan_id;
  const compatible = validPlan(task.task_id);
  const buttons = [];
  if (compatible && latest?.status === "submitted" && validTake(latest.attempt_id) && validPlan(latest.render_plan_id)) {
    buttons.push(button("恢复已提交素材作业", launch(ctx, "恢复这个素材作业？", {
      type:"asset_recover", task_id:task.task_id, attempt_id:latest.attempt_id, render_plan_id:latest.render_plan_id,
    }, "只继续等待已有作业，不会重新提交到 ComfyUI。")));
  } else if (compatible && task.status !== "blocked" && task.status !== "approved" &&
    !["candidate","submitted","unconfirmed"].includes(latest?.status) && task.history?.status !== "rendering") {
    buttons.push(button("准备渲染计划", launch(ctx, "准备这个素材的渲染计划？",
      {type:"asset_render_plan", task_id:task.task_id}, "只准备素材参数，不提交 GPU 作业。")));
    if (validPlan(planId)) buttons.push(button("按此计划生成素材", launch(ctx, "开始生成素材候选？",
      {type:"asset_render", task_id:task.task_id, render_plan_id:planId}, "使用这条确切计划发起生成，结果仍需复核。"),
      {primary:true}));
  }
  return e("article", {className:"job"}, e("div", {className:"head-line"}, e("h3", {}, val(task.asset_id ?? task.task_id)), status(task.status)),
    e("p", {className:"path-label"}, val(task.task_id)),
    latest ? e("p", {className:"muted"}, "最近记录：", status(latest.status)) : null,
    list(task.reasons).length ? e("p", {className:"muted"}, task.reasons.map(value => val(value)).join("；")) : null,
    buttons.length ? e("div", {className:"actions"}, buttons) : null);
}

function productionOps(ctx, shot, production) {
  const approved = production.approval_status === "approved";
  const planId = production.plan_id;
  const latest = shot.latest_attempt;
  const buttons = [];
  const advisory = list(ctx.state.snapshot.next_actions).find(row => same(row.shot_id, shot.shot_id) &&
    ["recover_attempt","inspect_submission"].includes(row.action) && row.stage === "visual");
  const unresolved = list(production.unresolved_attempts).some(row => same(row.shot_id, shot.shot_id));
  const recoveryId = advisory?.action === "recover_attempt" && advisory.plan_id === planId ? advisory.attempt_id : null;
  const strictTake = shot.render_mode === "pika-dialogue-take";
  if (approved && validPlan(planId) && shot.status === "ready") {
    if (validTake(recoveryId) || (!advisory && durablePending(latest) && shot.recoverable === true)) {
      buttons.push(button("恢复已提交镜头", launch(ctx, "恢复这个镜头的已有作业？", {
        type:"production_recover", shot_id:shot.shot_id, plan_id:planId, attempt_id:recoveryId ?? latest.attempt_id,
      }, "将等待这条已记录作业，不会重新提交。")));
    } else if (!advisory && !unresolved && ["rendered","failed"].includes(latest?.status) && validTake(latest.attempt_id)) {
      buttons.push(button("另起正式候选", launch(ctx, "另起这个镜头的新候选？", {
        type:"production_new_take", shot_id:shot.shot_id, plan_id:planId, attempt_id:latest.attempt_id,
      }, "基于当前批准的正式计划另起一条 GPU 作业，不改写现有候选。")));
    } else if (!advisory && !unresolved && (shot.attempt_count === 0 || (!latest &&
      ["missing","not_generated"].includes(shot.candidate_status)))) {
      buttons.push(button("生成这一镜", launch(ctx, "开始生成这个正式镜头？", {
        type:"production_render", shot_id:shot.shot_id, plan_id:planId,
      }, "仅渲染该镜头，使用当前已批准的计划。"), {primary:true}));
    }
  }
  return e("article", {className:"job"},
    e("div", {className:"head-line"}, e("h3", {}, shotLabel(shot)), status(shot.candidate_status ?? shot.status)),
    e("p", {className:"muted"}, `路由：${val(shot.workflow_id)} · 尝试：${count(shot.attempt_count)}`),
    latest ? e("p", {className:"path-label"}, `最近尝试：${val(latest.attempt_id)}`) : null,
    latest && !buttons.length && ["pending","submitted","uncertain","unconfirmed"].includes(latest.status) ?
      e("small", {}, "未确认可恢复。请先核对原提交，不要重发。") : null,
    strictTake ? e("p", {className:"muted"}, "Pika 严格导演路线。按已审批的音频参考计划渲染，静音视频候选留待最终混音；需要实际验收口型，不能保证精确同步。") : null,
    list(shot.blocked_reasons).length ? e("p", {className:"muted"}, shot.blocked_reasons.map(value => val(value)).join("；")) : null,
    buttons.length ? e("div", {className:"actions"}, buttons) : null,
  );
}

function nextActions(ctx) {
  const flow = record(ctx.state.snapshot.flow);
  const warnings = [...list(ctx.state.snapshot.warnings), ...list(flow.blocked_reasons)];
  const actions = list(ctx.state.snapshot.next_actions);
  return e("section", {className:"panel section-gap"}, sectionTitle("下一步", "建议以实际依赖和审核状态为准。"),
    warnings.length ? e("ul", {className:"warning-list"}, [...new Set(warnings)].map(warning => e("li", {}, val(warning)))) : null,
    actions.length ? e("ol", {className:"timeline"}, actions.slice(0,24).map(item =>
      e("li", {}, e("span", {}, NEXT[item.action] ?? val(item.action)), e("span", {className:"muted"},
        [Number.isInteger(item.shot_id) ? shotLabel(item) : "", item.reason ?? item.note ?? list(item.reasons).join("；")].filter(Boolean).join(" · "))))) :
      e("p", {className:"muted"}, "当前没有可确认的后续动作。"));
}

export function renderMonitor(ctx) {
  const {state} = ctx;
  const formal = record(state.snapshot.production);
  const tasks = taskRows(state.snapshot);
  const shots = list(formal.shots);
  return e("div", {}, sectionTitle("生产监控", "看见真实队列、作业和审核闸门。未观测到的数据始终显示未知。"),
    monitorPanel(state.monitor, () => ctx.refreshNow()),
    jobPanel(ctx),
    nextActions(ctx),
    directorControls(ctx),
    postprocessControls(ctx,state.snapshot),
    formalReviewActions(ctx),
    e("section", {className:"panel section-gap"}, sectionTitle("正式镜头", "先批准正式计划；恢复和新候选都绑定确切尝试。"),
      shots.length ? shots.map(shot => productionOps(ctx, shot, formal)) : empty("暂无可以操作的正式镜头")),
    e("section", {className:"panel section-gap"}, sectionTitle("素材任务", "生成只产生候选，不会自动审批或登记。"),
      tasks.length ? tasks.map(task => assetTask(ctx, task)) : empty("暂无素材任务")));
}
