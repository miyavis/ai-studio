import {
  button, details, element as e, empty, fact, labeled, list, media, mediaKind, imageZoom,
  record, sectionTitle, selectInput, status, val,
} from "./studio-dom.js";
import {shotLabel, shotContext, taskRows, assetDisplayName} from "./studio-views.js";
import {assetMediaState, orderedShots, candidateScope, candidateEvidence, exportedSelection, qcLabel} from "./studio-order.js";

const HASH = /^[0-9a-f]{64}$/;
const TAKE = /^[0-9a-f]{32}$/;
const LABEL = {quality:"镜头", asset:"素材", production:"正式产物"};
const STAGES = {anchor:"角色锚点", preview:"低分预览", image:"首帧", tail:"尾帧", video:"视频", asset:"素材"};
const REASONS = [["identity","角色或服装不一致"],["composition","构图不对"],["motion","动作或运镜不对"],
  ["lip_sync","口型问题"],["artifact","画面瑕疵"],["other","其他"]];
const validHash = value => typeof value === "string" && HASH.test(value);
export const validTake = value => typeof value === "string" && TAKE.test(value);
export const validPlan = validHash;

function previewFrame(projectId, item, options = {}) {
  const preview = media(projectId, item, options);
  return e("div", {className:"media-frame"}, preview ?? e("span", {className:"unavailable"}, "没有安全可读的预览"));
}

function digestItem(item) {
  const kind = mediaKind(item?.path, item?.kind);
  return typeof item?.path === "string" && item.path && validHash(item.sha256) && ["image","audio","video"].includes(kind);
}

// Approving is a separate click after the server has rendered/located the evidence.
// No review HTML is loaded, linked or injected into the page.
async function approveEvidence(ctx, title, evidence, payload, revision, options = {}) {
  const {projectId} = ctx.state;
  const rows = list(evidence?.media);
  const noMedia = evidence?.facts?.source_media_count === 0 && options.allowNoMedia === true;
  const usable = evidence?.complete !== false && rows.length <= 256 && rows.every(digestItem) &&
    (rows.length > 0 || noMedia);
  const checked = e("input", {type:"checkbox", disabled:true});
  let waiting = rows.length;
  let failed = !usable;
  const confirm = button(options.label ?? "确认批准", async () => {
    if (failed || waiting || !checked.checked || ctx.state.projectId !== projectId) return;
    confirm.disabled = true;
    const result = await ctx.run("action", payload, {revision, quiet:true});
    if (result) {
      ctx.closeDialog();
      if (options.onSuccess) options.onSuccess(result);
      else ctx.notify(options.success ?? "此证据版本已明确批准。没有自动渲染。");
    } else {
      confirm.disabled = false;
    }
  }, {primary:true, disabled:true});
  const gate = e("p", {className:"muted", role:"status"});
  function update() {
    checked.disabled = failed || waiting > 0;
    confirm.disabled = checked.disabled || !checked.checked;
    gate.textContent = failed ? "没有完整、可核对的绑定证据，批准已停用。可在项目原有工作流中检查。" :
      waiting > 0 ? `等待 ${waiting} 项绑定媒体完成校验…` : "证据可预览。核对内容后才能确认。";
  }
  checked.addEventListener("change", update);
  const frames = usable ? rows.map(item => {
    const kind = mediaKind(item.path, item.kind);
    const player = media(projectId, item, {eager:true, sha256:item.sha256});
    const loaded = () => { waiting--; update(); };
    // GET checks the pinned digest; a decoder failure cannot quietly enable approval.
    player.addEventListener(kind === "image" ? "load" : "loadedmetadata", loaded, {once:true});
    player.addEventListener("error", () => {failed = true; update();}, {once:true});
    return e("article", {className:"media-card"}, e("h3", {}, val(item.name ?? item.path)),
      e("div", {className:"media-frame"}, player),
      e("dl", {className:"fact-list"}, fact("SHA-256", item.sha256, true)),
      details("技术路径", item.path));
  }) : [];
  update();
  ctx.openDialog(title, [
    e("p", {className:"muted"}, "必须核对本次绑定的证据；打开审核不会自动批准。"),
    gate,
    noMedia ? e("p", {className:"muted"}, "这是无源输入媒体的文生图计划。请核对绑定提示词与实际参数。") : null,
    frames.length ? e("div", {className:"evidence-grid"}, frames) : null,
    details("计划参数、时间轴与审核记录", evidence?.facts, {open:true}),
    e("label", {className:"check-row"}, checked, e("span", {}, options.ack ?? "我已核对以上证据，并确认此确切版本。")),
    e("div", {className:"actions"}, confirm),
  ]);
}

function groups(candidates, snapshot) {
  const result = new Map(), tasks=candidates.some(row=>row?.type==="asset") ? taskRows(snapshot) : [];
  const byTask=new Map(tasks.map((task,index)=>[task.task_id,{task,index}]));
  const byShot=new Map(list(snapshot.shots).map(shot=>[shot.shot_id,shot]));
  for (const row of candidates) {
    if (!row || !Object.hasOwn(LABEL, row.type) || typeof row.id !== "string") continue;
    const key = JSON.stringify([row.type, row.stage, row.shot_id, row.task_id]);
    const shot=byShot.get(row.shot_id);
    if (!result.has(key)) result.set(key, {key, task:byTask.get(row.task_id)?.task, label:row.type === "asset" ?
      `素材 · ${assetDisplayName(byTask.get(row.task_id)?.task ?? row,snapshot)}` :
      [LABEL[row.type], row.shot_id === 0 ? "锚点" : shotLabel(row), STAGES[row.stage] ?? row.stage,
        shot?.title || shot?.scene_id, Number.isFinite(shot?.duration) ? shot.duration+" 秒" : null].filter(Boolean).join(" · "), rows:[]});
    result.get(key).rows.push(row);
  }
  function order(group) {
    const row=group.rows[0];
    return row.type==="asset" ? [0,byTask.get(row.task_id)?.index??Infinity,0] :
      [row.type==="production"?1:2,Number.isInteger(Number(row.shot_id))?Number(row.shot_id):Infinity,["anchor","preview","image","tail","video"].indexOf(row.stage)];
  }
  function candidateOrder(row) {
    return {selected:0,current:1,historical:2,failed:3}[candidateScope(snapshot,row,byTask.get(row.task_id)?.task)];
  }
  for(const group of result.values()) group.rows.sort((a,b)=>candidateOrder(a)-candidateOrder(b));
  return [...result.values()].sort((a,b)=>{
    const x=order(a),y=order(b);return x[0]-y[0]||x[1]-y[1]||x[2]-y[2];
  });
}

function rowFacts(row) {
  return e("dl", {className:"fact-list"}, fact("候选 ID", row.id, true),
    fact("SHA-256", row.sha256, true),
    row.seed != null ? fact("种子", row.seed) : null,
    row.attempt_id != null ? fact("尝试 ID", row.attempt_id, true) : null,
    row.candidate_attempt != null ? fact("尝试批次", row.candidate_attempt) : null,
    row.approval_id != null ? fact("审批 ID", row.approval_id, true) : null,
    row.plan_id != null ? fact("正式计划", row.plan_id, true) : null);
}

function qualitySelectable(row) {
  return digestItem(row) && /^[0-9a-f]{24}$/.test(val(row.context, "")) &&
    Number.isInteger(row.request_attempt) && Number.isInteger(row.candidate_attempt) &&
    row.selectable === true && ["needs_review","history"].includes(row.status);
}

function selectQuality(ctx, row) {
  return approveEvidence(ctx, "确认选择镜头候选", {media:[row], facts:{
    id:row.id, shot_id:row.shot_id, stage:row.stage, context:row.context,
    candidate_attempt:row.candidate_attempt, request_attempt:row.request_attempt, sha256:row.sha256,
  }}, {
    type:"quality_select", stage:row.stage, shot_id:row.shot_id, candidate_id:row.id,
    context:row.context, request_attempt:row.request_attempt, candidate_attempt:row.candidate_attempt,
    sha256:row.sha256, ...(row.status === "history" ? {from_history:true} : {}),
  }, ctx.state.snapshot.revision, {
    label: row.status === "history" ? "明确选用历史候选" : "确认选中", success:"已选中该版本的候选。未自动批准正式计划。",
  });
}

async function reviewAsset(ctx, row) {
  const revision = ctx.state.snapshot.revision;
  const keys = {task_id:row.task_id, attempt_id:row.attempt_id};
  const result = await ctx.run("action", {type:"asset_review", ...keys}, {revision, quiet:true});
  if (!result || result.revision !== revision || ctx.state.snapshot?.revision !== revision) return;
  const candidate = result.candidate;
  const items = list(result.evidence?.media);
  const bound = candidate?.sha256 === row.sha256 && candidate?.path === row.path && validHash(result.approval_id) &&
    items.some(item => item.path === row.path && item.sha256 === row.sha256);
  return approveEvidence(ctx, "素材候选审核", {
    media:bound ? items : [],
    facts:{...record(result.evidence?.facts), ...keys, approval_id:result.approval_id},
  }, {type:"asset_approve", ...keys, approval_id:result.approval_id}, revision);
}

function promoteAsset(ctx, row) {
  const revision = ctx.state.snapshot.revision;
  const keys = {task_id:row.task_id, attempt_id:row.attempt_id, approval_id:row.approval_id};
  // Even apply:false records a real promotion decision in the core ledger.
  return approveEvidence(ctx, "确认晋升批准素材", {media:[row], facts:keys},
    {type:"asset_promote", ...keys, apply:false}, revision, {
      label:"记录晋升并读取拟登记条目", ack:"我确认晋升此确切版本。此步骤不会修改项目注册表。",
      onSuccess(result) {
        if (result.revision !== revision || ctx.state.snapshot?.revision !== revision ||
          result.registry_entry?.reference?.path !== row.path ||
          result.registry_entry?.reference?.sha256 !== row.sha256) {
          ctx.notify("晋升操作已返回，但无法核对当前登记条目。请刷新后确认。", "warn");
          return;
        }
        void approveEvidence(ctx, "确认写入项目素材注册表", {media:[row], facts:result.registry_entry},
          {type:"asset_promote", ...keys, apply:true}, revision, {
            label:"确认写入注册表", ack:"我已核对素材和拟登记条目，确认写入，不覆盖已有参考。",
            success:"已明确登记该素材版本。",
          });
      },
    });
}

export function assetCandidateActions(ctx, row) {
  if (ctx.viewer || row?.type !== "asset" || !validHash(row.task_id) || !validTake(row.attempt_id) || !digestItem(row)) return [];
  const task = taskRows(ctx.state.snapshot).find(task => task.task_id === row.task_id);
  const registered = task?.status === "approved" && task.reference?.path === row.path &&
    task.reference?.sha256 === row.sha256;
  return [
    row.status === "needs_review" ? button("打开素材审核", () => reviewAsset(ctx, row), {primary:true}) : null,
    ["approved","promoted"].includes(row.status) && validHash(row.approval_id) && !registered ?
      button("晋升与登记", () => promoteAsset(ctx, row), {primary:true}) : null,
  ].filter(Boolean);
}

// The receipt is technically valid, but an image still needs selection as part
// of the complete stills set. Do not alter the underlying review status.
function awaitingStillSelection(row, snapshot) {
  return row?.type === "production" && row.stage === "image" &&
    !!row.plan_id && row.plan_id === snapshot.production?.plan_id &&
    ["needs_human_qc", "needs_review"].includes(row.status);
}

function candidateStatus(row, snapshot) {
  const proof=candidateEvidence(snapshot,row);
  if(row?.type==="production"&&candidateScope(snapshot,row)==="selected") return e("span",{className:"pill","data-tone":"good"},"已正式选定");
  if(qcLabel(proof)) return e("span",{className:"pill","data-tone":proof.qc_status==="pass"?"good":proof.qc_status==="missing"?"neutral":"bad"},qcLabel(proof));
  return awaitingStillSelection(row,snapshot) ?
    e("span",{className:"pill","data-tone":"warn"},"候选待统一选帧") : status(row.status);
}

function candidateCard(ctx, row, group, label, selectedId, choose, reservedId) {
  const {projectId, snapshot} = ctx.state;
  const {task,rows} = group;
  const choices = [["","不显示"], ...rows.map((item,index)=>{
    const description=item.type==="asset"?
      {registered:"正式登记",current:status(item.status).textContent,historical:"历史候选"}[assetMediaState(task,item,item.path)]:
      item.type==="production"&&candidateScope(snapshot,item)==="historical"?(exportedSelection(snapshot,item)?"曾正式导出选择":"历史计划"):candidateStatus(item,snapshot).textContent;
    return [item.id,"候选 "+(index+1)+" · "+description];
  }).filter(([id])=>id!==reservedId)];
  const keyboardLabel = `${label}选择候选`;
  const player = row ? media(projectId, row, {preload:rows.length===1?"metadata":"none"}) : null;
  const verifiedTask = validHash(row?.task_id) && validTake(row?.attempt_id) && digestItem(row) ? task : null;
  const asset = row?.type==="asset" ? assetMediaState(verifiedTask,row,row.path) : null;
  const proof=candidateEvidence(snapshot,row);
  const scope=candidateScope(snapshot,row,task);
  return e("article", {className:"candidate-card","data-view-key":"candidate:"+label+":"+selectedId},
    rows.length > 1 ? labeled(label, selectInput(choices, selectedId, {"aria-label":keyboardLabel, on:{change:event => choose(event.target.value)}})) : null,
    row ? [
      e("div", {className:"media-frame"}, player ?? e("span", {className:"unavailable"}, "没有安全可读的预览")),
      e("div", {className:"tag-row"},
        asset?e("span",{className:"pill","data-tone":asset==="registered"?"good":"neutral"},
          {registered:"正式登记",current:"当前候选",historical:"历史候选"}[asset]):
          row.type==="production"&&row.plan_id!==snapshot.production?.plan_id?
            e("span",{className:"pill","data-tone":"neutral"},exportedSelection(snapshot,row)?"曾正式导出选择（历史）":"历史计划候选"):candidateStatus(row,snapshot),
        scope==="selected" && qcLabel(proof) ? e("span",{className:"pill","data-tone":proof.qc_status==="pass"?"good":"warn"},qcLabel(proof)) : null,
        asset==="current"?status(row.status):null, imageZoom(ctx,row,player,group.label)),
      e("details", {className:"raw-details"}, e("summary", {}, "技术详情"), rowFacts(row), row.type==="asset"?e("p",{},"原记录状态："+val(row.status)):null,e("p", {className:"path-label"}, val(row.path))),
      row.reason ? e("small", {}, val(row.reason)) : null,
      typeof proof?.visual_notes==="string"?e("p",{},"质检记录："+proof.visual_notes):null,
      proof?.postproduction_required?.action?e("p",{},"质检后期要求："+[proof.postproduction_required.target,proof.postproduction_required.action].filter(Boolean).join(" · ")):null,
      row.type==="production"&&!proof?e("small",{className:"muted"},exportedSelection(snapshot,row)?"曾用于历史导出，暂无当前质检记录。":"暂无与此文件匹配的质检记录。"):null,
      e("div", {className:"actions"},
        !ctx.viewer && row.type === "quality" && qualitySelectable(row) ? button("复核并选中", () => selectQuality(ctx, row), {primary:true}) : null,
        ...assetCandidateActions(ctx, row),
        awaitingStillSelection(row,snapshot) ?
          e("small", {}, "候选已生成，Agent 完成全部镜头视觉核查后统一选帧登记；当前尚未正式选定。") :
        !ctx.viewer && row.type === "production" && row.status === "needs_human_qc" && proof?.qc_status!=="pass" && scope!=="selected" ?
          e("small", {}, "已生成不是已验收。请预览并进行独立成片质检。") : null,
      ),
    ] : empty("未选择预览", "可选择同组的另一个版本进行对照。"));
}

function retryPanel(ctx) {
  if (ctx.viewer) return null;
  const {state} = ctx;
  const rows = list(state.snapshot.quality?.stages).filter(row => Number.isInteger(row.request_attempt) &&
    row.status !== "blocked" && row.retryable !== false);
  if (state.snapshot.quality?.editable !== true || !rows.length) return null;
  const pick = selectInput(rows.map((row, i) => [i, `${STAGES[row.stage]} · ${row.shot_id === 0 ? "锚点" : shotLabel(row)} · 第 ${row.request_attempt} 批`]),
    0, {name:"retry_target"});
  const reason = selectInput(REASONS, "composition", {name:"reason"});
  const count = e("input", {type:"number", min:"1", max:"3", value:"1", required:true, name:"count"});
  const seed = e("input", {type:"number", min:"1", max:"4294967295", step:"1", name:"seed"});
  const revision = state.snapshot.revision;
  return e("section", {className:"panel section-gap"}, sectionTitle("定向重试", "只更新选定镜头和阶段的候选需求，会使其下游旧证据失效；不会立即发给 ComfyUI。"),
    e("form", {on:{submit:event => {
      event.preventDefault();
      const row = rows[Number(pick.value)];
      const n = Number(count.value);
      if (!row || !Number.isInteger(n) || n < 1 || n > 3 || (seed.value && n !== 1)) {
        ctx.notify("固定种子只能请求 1 个候选。", "warn");
        return;
      }
      ctx.ask("登记一次定向重试？",
        `${row.shot_id === 0 ? "锚点" : shotLabel(row)} · ${STAGES[row.stage]}。确定后，已有下游复核可能需要重做。`, "登记重试",
        () => ctx.run("action", {type:"quality_retry", stage:row.stage, shot_id:row.shot_id,
          request_attempt:row.request_attempt, reason:reason.value, count:n, ...(seed.value ? {seed:Number(seed.value)} : {})},
        {revision, message:row.stage === "video" ? "已登记视频重试。请从原生产流程继续；网页未启动视频作业。" :
          "已登记定向重试。可在生产监控中主动开始旧版图片阶段。"}));
    }}}, e("div", {className:"inline-fields"},
      labeled("目标镜头和阶段", pick), labeled("重试原因", reason),
      labeled("候选数量（1–3）", count), labeled("固定种子（选填）", seed)),
    e("div", {className:"actions"}, e("button", {type:"submit", className:"button"}, "检查后登记重试"))));
}

function showStoryboardEvidence(ctx, storyboard, revision) {
  const evidence = storyboard.evidence;
  const reviewId = storyboard.review_id;
  const bound = validPlan(reviewId) && evidence?.complete === true &&
    evidence.facts?.review_id === reviewId;
  return approveEvidence(ctx, "正式分镜审核", bound ?
    {...evidence, facts:{...record(evidence.facts), timeline:storyboard.timeline ?? evidence.facts.timeline}} : null,
    {type:"storyboard_approve", review_id:reviewId}, revision);
}

async function freezeStoryboard(ctx, snapshot) {
  const revision = snapshot.revision;
  const result = await ctx.run("action", {type:"storyboard_review"}, {revision, quiet:true});
  if (!result || result.revision !== revision || ctx.state.snapshot?.revision !== revision) return;
  const current = ctx.state.snapshot.storyboard;
  if (!validPlan(result.review_id) || current?.review_id !== result.review_id) {
    ctx.notify("分镜审核请求已返回，但未取得一致的冻结证据。请刷新后核对；没有批准。", "warn");
    return;
  }
  if (result.status === "approved" && current.formal_status === "approved") {
    ctx.notify("此分镜版本已批准，不需要重复确认。");
    return;
  }
  ctx.notify("已冻结正式分镜审核稿，等待人工核对后批准。");
  return showStoryboardEvidence(ctx, current, revision);
}

function formalStoryboard(ctx, snapshot, storyboard) {
  const state = storyboard.formal_status ?? storyboard.status;
  const legacyFormal = snapshot.quality?.editable === true &&
    snapshot.project?.quality?.storyboard_review === true;
  const eligible = legacyFormal && storyboard.can_review === true;
  return e("div", {},
    e("div", {className:"head-line"}, e("h3", {}, "正式分镜"), status(state)),
    storyboard.review_id ? details("分镜记录编号",storyboard.review_id) : null,
     ctx.viewer && storyboard.evidence ? details("现有分镜证据",storyboard.evidence):null,
    legacyFormal && state !== "approved" && state !== "awaiting_approval" ?
      e("p", {className:"muted"}, "仅冻结已批准真实帧与原流水线提供的真实镜头时长；不会自动补帧、推算时长或批准。") : null,
    list(storyboard.blocked_reasons).length ? e("ul", {className:"warning-list"},
      storyboard.blocked_reasons.map(reason => e("li", {}, val(reason)))) : null,
    legacyFormal && !eligible && state !== "approved" && state !== "awaiting_approval" ?
      e("p", {className:"muted"}, ctx.viewer ? "当前镜头与时长证据尚不足，正式分镜不可用。" : "请在原生产流程准备或修复已有镜头与实际时长，再刷新工作台。") : null,
    !ctx.viewer && eligible && state !== "awaiting_approval" && state !== "approved" ?
      e("div", {className:"actions"}, button("冻结正式分镜审核稿", () => freezeStoryboard(ctx, snapshot), {primary:true})) : null,
    !ctx.viewer && state === "awaiting_approval" && validPlan(storyboard.review_id) ?
      e("div", {className:"actions"}, button("查看正式分镜证据", () =>
        showStoryboardEvidence(ctx, storyboard, snapshot.revision), {primary:true})) : null);
}

export function formalReviewActions(ctx) {
  const {snapshot} = ctx.state;
  const plan = record(snapshot.production);
  const storyboard = record(snapshot.storyboard);
  return e("section", {className:"panel section-gap"},
    sectionTitle("正式计划与分镜记录"),
    e("div", {className:"comparison"},
      e("div", {},
        e("div", {className:"head-line"}, e("h3", {}, "正式生产计划"), status(plan.approval_status ?? plan.status)),
        plan.plan_id ? details("计划编号",plan.plan_id) : null,
         ctx.viewer && plan.evidence ? details("现有计划证据",plan.evidence):null,
        !ctx.viewer && ["awaiting_approval","review_required","needs_review"].includes(plan.approval_status) && validPlan(plan.plan_id) ?
          e("div", {className:"actions"}, button("生成并查看计划证据", async () => {
            const revision = snapshot.revision;
            const result = await ctx.run("action", {type:"production_review", plan_id:plan.plan_id}, {revision, quiet:true});
            if (!result || result.revision !== revision || ctx.state.snapshot?.revision !== revision) return;
            const current = ctx.state.snapshot.production;
            const evidence = result.evidence ?? (current?.plan_id === plan.plan_id ? current.evidence : null);
            const bound = evidence?.facts?.plan_id === plan.plan_id &&
              (!evidence.facts.project_sha256 || evidence.facts.project_sha256 === revision);
            return approveEvidence(ctx, "正式生产计划审核", bound ? evidence : null,
              {type:"production_approve", plan_id:plan.plan_id}, revision, {allowNoMedia:true});
          }, {primary:true})) : null,
      ),
      formalStoryboard(ctx, snapshot, storyboard),
    ));
}

function legacyReference(ctx) {
  const {snapshot,projectId} = ctx.state;
  const quality = snapshot.quality;
  const ref = quality?.reference;
  if (quality?.editable !== true || !ref) return null;
  return e("section", {className:"panel section-gap"},
    sectionTitle("已有定妆参考", ctx.viewer?"旧版质量流程中声明的已有参考，不等同于正式素材依赖审批。":"这里只核对旧版质量流程声明的已有参考，不用于正式素材依赖审批。"),
    e("div", {className:"comparison"},
      previewFrame(projectId, ref),
      e("div", {}, status(ref.status), e("dl", {className:"fact-list"},
        fact("参考路径", ref.path, true), fact("SHA-256", ref.sha256, true)),
        !ctx.viewer && ref.needs_approval === true && ref.status === "awaiting_approval" && digestItem(ref) ? e("div", {className:"actions"},
          button("查看并批准定妆参考", () => approveEvidence(ctx, "审核已有定妆参考",
            {media:[ref], facts:{path:ref.path, sha256:ref.sha256}},
            {type:"quality_approve_reference", path:ref.path, sha256:ref.sha256}, snapshot.revision))) : null,
      )));
}

function groupPicker(ctx, all, group, pin) {
  const index=all.indexOf(group);
  const shotId=group.shotId??group.rows?.[0]?.shot_id;
  const shot=ctx.showShot && list(ctx.state.snapshot.shots).find(shot=>shot.shot_id===shotId);
  function move(key) {
    pin(key);
    ctx.render();
    document.getElementById("candidate-group")?.focus?.({preventScroll:true});
  }
  return e("div",{className:"take-picker"},
    labeled(group.file ? "工程文件" : "候选组",selectInput(all.map(item=>[item.key,item.label]),group.key,
      {id:"candidate-group",on:{change:event=>move(event.target.value)}})),
    shot ? button("查看分镜",()=>ctx.showShot(shotId)) : null,
    e("div",{className:"take-stepper"},
      button("上一组",()=>move(all[index-1].key),{disabled:index===0}),
      e("span",{"aria-live":"polite"},(index+1)+" / "+all.length),
      button("下一组",()=>move(all[index+1].key),{disabled:index===all.length-1})),
    shot ? shotContext(ctx.state.snapshot,shot) : null);
}

// Legacy output files are viewable only through the server's media inventory.
// They carry neither a candidate ID nor any approval or selection status.
function legacyFiles(snapshot, kind) {
  if (snapshot.project?.quality?.enabled || snapshot.project?.production?.enabled ||
      snapshot.project?.production?.director?.phase || snapshot.production?.plan_id) return [];
  const files=new Map(list(snapshot.media).filter(item=>item.kind===kind).map(item=>[item.path,item]));
  return orderedShots(snapshot.shots).flatMap(shot=>{
    if (!Number.isInteger(shot.shot_id) || shot.shot_id <= 0) return [];
    const number=String(shot.shot_id).padStart(3,"0");
    const file=files.get(kind==="image"?"keyframes/"+number+".png":"output/shot_"+number+".mp4");
    return file ? [{key:file.path,file,shotId:shot.shot_id,label:[shotLabel(shot),shot.title||shot.scene_id].filter(Boolean).join(" · ")}] : [];
  });
}

export function renderCandidates(ctx, options = {}) {
  const {state} = ctx;
  const rows = list(state.snapshot.candidates).filter(row=>!options.mediaType || (row.type==="production" && row.stage===options.mediaType));
  const scope=state.view??options.mediaType??"candidates";
  const filterKey=scope+":candidate-filter", taskById=new Map(taskRows(state.snapshot).map(t=>[t.task_id,t]));
  const bucket=row=>candidateScope(state.snapshot,row,taskById.get(row.task_id));
  const selectedRows=rows.filter(row=>["selected","current"].includes(bucket(row)));
  const historicalRows=rows.filter(row=>bucket(row)==="historical");
  const failedRows=rows.filter(row=>bucket(row)==="failed");
  const filters=[["current","已选与当前",selectedRows],["historical","历史候选",historicalRows],["failed","失败与返工",failedRows],["all","全部对比",rows]];
  const filter=filters.find(([k])=>k===state.candidateGroups.get(filterKey))??filters[0];
  const all = groups(filter[2], state.snapshot);
  if (ctx.viewer && options.mediaType && !rows.length) all.push(...legacyFiles(state.snapshot,options.mediaType));
  const filterScope=scope+":"+filter[0];
  const group = all.find(group => group.key === state.candidateGroups.get(filterScope)) ?? all.find(group=>group.key===state.candidateGroups.get(scope)) ?? all[0];
  const name=options.mediaType ? STAGES[options.mediaType] : "";
  let content = empty("暂无"+name+"候选", "新的候选记录会随项目更新出现在这里。");
  // Keep each stage on its chosen group when an earlier shot arrives.
  function pin(key) {state.candidateGroup=key;state.candidateGroups.set(scope,key);state.candidateGroups.set(filterScope,key);}
  if (group) pin(group.key);
  if (group?.file) {
    const player=media(state.projectId,group.file,{preload:"none"});
    content=[groupPicker(ctx,all,group,pin),
      e("article",{className:"candidate-card section-gap"},
        e("div",{className:"media-frame"},player),
        e("div",{className:"tag-row"},e("span",{className:"muted"},group.file.path+" · 仅供预览，未登记为正式候选"),
          imageZoom(ctx,group.file,player,group.label)))];
  } else if (group) {
    const pairKey=JSON.stringify([filterScope,group.key]);
    const choice = state.candidatePair.get(pairKey) ?? [];
    const ids = group.rows.map(item => item.id);
    const single = ids.length === 1;
    const a = !single && (choice[0] === "" || ids.includes(choice[0])) ? choice[0] : ids[0] ?? "";
    const b = (choice[1] === "" || ids.includes(choice[1])) && choice[1] !== a ? choice[1] : ids.find(id => id !== a) ?? "";
    function choose(pair) {pin(group.key);state.candidatePair.set(pairKey,pair);ctx.render();}
    content = [
      groupPicker(ctx,all,group,pin),
      e("div", {className:single?"section-gap":"comparison section-gap"},
        candidateCard(ctx, group.rows.find(row => row.id === a), group, "A 版本", a, next => choose([next,b]), b),
        single ? null : candidateCard(ctx, group.rows.find(row => row.id === b), group, "B 版本", b, next => choose([a,next]), a)),
    ];
  }
  return e("div", {className:"take-viewer"},
    options.mediaType ? null : sectionTitle(ctx.viewer?"候选对比":"候选与审核", all.length+" 组 · "+rows.length+" 个版本"),
    e("div",{className:"media-filter candidate-filter","aria-label":"候选状态"},filters.map(([key,label,items])=>
      button(label+"（"+items.length+"）",()=>{state.candidateGroups.set(filterKey,key);ctx.render();},{"aria-pressed":String(filter[0]===key)}))),
    content, options.mediaType ? null : [legacyReference(ctx), retryPanel(ctx), formalReviewActions(ctx)]);
}
