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
const validHash = value => typeof value === "string" && HASH.test(value);
const validTake = value => typeof value === "string" && TAKE.test(value);
export const validPlan = validHash;

function previewFrame(projectId, item, options = {}) {
  const preview = media(projectId, item, options);
  return e("div", {className:"media-frame"}, preview ?? e("span", {className:"unavailable"}, "没有安全可读的预览"));
}

function digestItem(item) {
  const kind = mediaKind(item?.path, item?.kind);
  return typeof item?.path === "string" && item.path && validHash(item.sha256) && ["image","audio","video"].includes(kind);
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
    const editorial=item.candidate_kind==="editorial-replacement"?" · 整镜返工":"";
    return [item.id,"候选 "+(index+1)+editorial+" · "+description];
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
        row.candidate_kind==="editorial-replacement" ? e("span",{className:"pill","data-tone":"neutral"},"整镜返工候选") : null,
        scope==="selected" && qcLabel(proof) ? e("span",{className:"pill","data-tone":proof.qc_status==="pass"?"good":"warn"},qcLabel(proof)) : null,
        asset==="current"?status(row.status):null, imageZoom(ctx,row,player,group.label)),
      e("details", {className:"raw-details"}, e("summary", {}, "技术详情"), rowFacts(row), row.type==="asset"?e("p",{},"原记录状态："+val(row.status)):null,e("p", {className:"path-label"}, val(row.path))),
      row.reason ? e("small", {}, val(row.reason)) : null,
      typeof proof?.visual_notes==="string"?e("p",{},"质检记录："+proof.visual_notes):null,
      proof?.postproduction_required?.action?e("p",{},"质检后期要求："+[proof.postproduction_required.target,proof.postproduction_required.action].filter(Boolean).join(" · ")):null,
      row.type==="production"&&!proof?e("small",{className:"muted"},exportedSelection(snapshot,row)?"曾用于历史导出，暂无当前质检记录。":"暂无与此文件匹配的质检记录。"):null,
      awaitingStillSelection(row,snapshot) ? e("div", {className:"actions"},
        e("small", {}, "候选已生成，Agent 完成全部镜头视觉核查后统一选帧登记；当前尚未正式选定。")) : null,
    ] : empty("未选择预览", "可选择同组的另一个版本进行对照。"));
}

function formalStoryboard(snapshot, storyboard) {
  const state = storyboard.formal_status ?? storyboard.status;
  const legacyFormal = snapshot.quality?.editable === true &&
    snapshot.project?.quality?.storyboard_review === true;
  const eligible = legacyFormal && storyboard.can_review === true;
  return e("div", {},
    e("div", {className:"head-line"}, e("h3", {}, "正式分镜"), status(state)),
    storyboard.review_id ? details("分镜记录编号",storyboard.review_id) : null,
    storyboard.evidence ? details("现有分镜证据",storyboard.evidence):null,
    legacyFormal && state !== "approved" && state !== "awaiting_approval" ?
      e("p", {className:"muted"}, "仅冻结已批准真实帧与原流水线提供的真实镜头时长；不会自动补帧、推算时长或批准。") : null,
    list(storyboard.blocked_reasons).length ? e("ul", {className:"warning-list"},
      storyboard.blocked_reasons.map(reason => e("li", {}, val(reason)))) : null,
    legacyFormal && !eligible && state !== "approved" && state !== "awaiting_approval" ?
      e("p", {className:"muted"}, "当前镜头与时长证据尚不足，正式分镜不可用。") : null);
}

export function formalReviewRecords(ctx) {
  const {snapshot} = ctx.state;
  const plan = record(snapshot.production);
  const storyboard = record(snapshot.storyboard);
  return e("section", {className:"panel section-gap"},
    sectionTitle("正式计划与分镜记录"),
    e("div", {className:"comparison"},
      e("div", {},
        e("div", {className:"head-line"}, e("h3", {}, "正式生产计划"), status(plan.approval_status ?? plan.status)),
        plan.plan_id ? details("计划编号",plan.plan_id) : null,
        plan.evidence ? details("现有计划证据",plan.evidence):null,
      ),
      formalStoryboard(snapshot, storyboard),
    ));
}

function legacyReference(ctx) {
  const {snapshot,projectId} = ctx.state;
  const quality = snapshot.quality;
  const ref = quality?.reference;
  if (quality?.editable !== true || !ref) return null;
  return e("section", {className:"panel section-gap"},
    sectionTitle("已有定妆参考", "旧版质量流程中声明的已有参考，不等同于正式素材依赖审批。"),
    e("div", {className:"comparison"},
      previewFrame(projectId, ref),
      e("div", {}, status(ref.status), e("dl", {className:"fact-list"},
        fact("参考路径", ref.path, true), fact("SHA-256", ref.sha256, true)),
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
  if (options.mediaType && !rows.length) all.push(...legacyFiles(state.snapshot,options.mediaType));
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
    options.mediaType ? null : sectionTitle("候选对比", all.length+" 组 · "+rows.length+" 个版本"),
    e("div",{className:"media-filter candidate-filter","aria-label":"候选状态"},filters.map(([key,label,items])=>
      button(label+"（"+items.length+"）",()=>{state.candidateGroups.set(filterKey,key);ctx.render();},{"aria-pressed":String(filter[0]===key)}))),
    content, options.mediaType ? null : [legacyReference(ctx), formalReviewRecords(ctx)]);
}
