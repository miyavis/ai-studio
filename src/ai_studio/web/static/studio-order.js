// Pure read-only presentation ordering and asset identity projection.
import {list,val,record} from "./studio-dom.js";
import {currentAssetCandidate} from "./studio-asset-state.js";
const GROUPS=["character","expression","wardrobe","scene","prop","style"];
const rank=kind=>GROUPS.includes(kind)?GROUPS.indexOf(kind):GROUPS.length;
const firstUse=task=>Math.min(Infinity,...list(task?.required_by).filter(n=>Number.isInteger(n)&&n>0));
const variantKey=variant=>JSON.stringify(Object.entries(record(variant)).sort(([a],[b])=>a.localeCompare(b)));
const match=(a,b)=>a?.kind===b?.kind&&a?.asset_id===b?.asset_id&&variantKey(a?.variant)===variantKey(b?.variant);
export function authoredAsset(snapshot,task) {
  return list(snapshot?.project?.production?.asset_tasks?.requirements).find(req=>
    (typeof req?.task_id==="string"&&req.task_id===task?.task_id)||match(req,task));
}
export function orderedAssets(snapshot) {
  const authored=list(snapshot?.project?.production?.asset_tasks?.requirements);
  function order(task) {
    const index=authored.indexOf(authoredAsset(snapshot,task)); return index<0 ? Infinity:index;
  }
  return list(snapshot?.asset_tasks?.tasks).filter(task=>task?.task_id!=null).slice().sort((a,b)=>
    rank(a.kind)-rank(b.kind)||order(a)-order(b)||firstUse(a)-firstUse(b)||String(a.task_id).localeCompare(String(b.task_id)));
}
export function orderedShots(rows) {
  return list(rows).slice().sort((a,b)=>{
    const x=Number(a?.shot_id),y=Number(b?.shot_id);
    return (Number.isInteger(x)&&x>0?x:Infinity)-(Number.isInteger(y)&&y>0?y:Infinity);
  });
}
export function assetName(task,snapshot) {
  const req=authoredAsset(snapshot,task), category={character:"characters",expression:"characters",wardrobe:"characters",scene:"scenes",prop:"props",style:"styles"}[task?.kind];
  const card=snapshot?.project?.visual_assets?.[category]?.[task?.asset_id];
  const explicit=[req?.label,req?.name,req?.title,card?.label,card?.name,card?.title,task?.label,task?.name,task?.title]
    .find(x=>typeof x==="string"&&x.trim());
  const base=explicit??val(task?.asset_id,"素材");
  const variant=record(task?.variant), views={front:"正面定妆",side:"侧面",back:"背面",wide:"全景",three_quarter:"45°视角",
    turnaround:"三视图",portrait:"肖像",closeup:"特写",master:"主场景",clean:"空景",hero:"主视图",detail:"细节",rolling:"滚动姿态",desk:"桌面",tip:"尖端特写"};
  const label=views[variant.view]??variant.view??variant.expression??variant.outfit??
    (variant.state==="reference"?"参考图":variant.state)??variant.version;
  return [base,label].filter(Boolean).join(" · ");
}
const HASH=/^[a-f0-9]{64}$/;
export function assetMediaState(task,row,path) {
  // Task status + exact backend reference are the only authority for current registration.
  if(task?.status==="approved" && task.reference?.path===path && HASH.test(task.reference.sha256??"") &&
      (!row || row.sha256===task.reference.sha256)) return "registered";
  return currentAssetCandidate(task,row)?"current":"historical";
}
export function orderedMedia(snapshot) {
  const tasks=orderedAssets(snapshot);
  const candidates=new Map(list(snapshot?.candidates).filter(row=>row?.type==="asset").map(row=>[row.path,row]));
  const production=new Map(list(snapshot?.candidates).filter(row=>row?.type==="production" && row.path).map(row=>[row.path,row]));
  const plan=snapshot?.production, facts=plan?.evidence?.facts;
  const bindings=new Map();
  if (HASH.test(plan?.plan_id??"") && facts?.plan_id===plan.plan_id) {
    for (const shot of list(facts.shots)) {
      for (const pin of [shot.route?.director_source,shot.route?.director_tail]) {
        if (pin?.path && HASH.test(pin.sha256)) bindings.set(pin.path,pin.sha256);
      }
    }
  }
  const taskById=new Map(tasks.map((task,index)=>[task.task_id,{task,index}]));
  const refs=new Map(tasks.filter(t=>t.status==="approved"&&t.reference?.path).map(t=>[t.reference.path,t.task_id]));
  return list(snapshot?.media).map((item,index)=>{
    const take=production.get(item.path);
    if (take) {
      const bound=bindings.has(item.path) && bindings.get(item.path)===take.sha256;
      const current=take.plan_id===plan?.plan_id && HASH.test(take.plan_id) && take.status==="needs_human_qc";
      return {item,candidate:take,scope:bound?"bound":current?"current":"historical",order:take.shot_id,index};
    }
    const candidate=candidates.get(item.path), match=/^output\/asset_tasks\/([a-f0-9]{64})\//.exec(item.path??"");
    const info=taskById.get(candidate?.task_id??match?.[1]??refs.get(item.path));
    const asset=!!(candidate||match||info);
    const scope=asset?assetMediaState(info?.task,candidate??(item.sha256?item:null),item.path):"other";
    return {item,candidate,task:info?.task,scope,order:info?.index??Infinity,index};
  }).sort((a,b)=>{
    const bucket={registered:0,current:1,bound:2,other:3,historical:4};
    return bucket[a.scope]-bucket[b.scope]||a.order-b.order||a.index-b.index;
  });
}

// Reviewed backend facts only; a render receipt alone is not a formal selection.
function shotRecords(snapshot,id) {
  const production=snapshot?.production, progress=snapshot?.shot_progress;
  if (!HASH.test(production?.plan_id??"") || progress?.plan_id!==production.plan_id) return [];
  return list(progress.shots).filter(x=>String(x?.shot_id)===String(id) &&
    HASH.test(x.artifact_sha256??"") && /^[a-f0-9]{32}$/.test(x.attempt_id??""));
}
// undefined allows the legacy no-receipt fallback; null bars fallback when
// a newer receipt exists but is not a rendered candidate for this plan.
export function currentProductionTake(card,plan) {
  if (card?.layer_status === "invalid_or_unchecked") return null;
  if (!card || !Object.hasOwn(card,"latest_attempt")) return card?.attempt_id??undefined;
  const latest=card.latest_attempt;
  if (card.layer) {
    return latest?.status==="rendered" && latest.plan_id===plan && card.layer.plan_id===plan &&
      latest.attempt_id===card.layer.parent_attempt_id && /^[a-f0-9]{32}$/.test(card.attempt_id??"")
      ? card.attempt_id : null;
  }
  return latest?.status==="rendered" && /^[a-f0-9]{32}$/.test(latest.attempt_id??"") &&
    (latest.plan_id===undefined || latest.plan_id===plan) ? latest.attempt_id : null;
}
export function shotEvidence(snapshot,id) {
  const rows=shotRecords(snapshot,id), production=snapshot?.production;
  const card=list(production?.shots).find(x=>String(x.shot_id)===String(id));
  const current=currentProductionTake(card,production?.plan_id);
  return rows.find(x=>x.selected===true) ?? (current===undefined?rows.at(-1):rows.find(x=>x.attempt_id===current)) ?? null;
}
export function candidateEvidence(snapshot,row) {
  if (row?.type!=="production" || row.plan_id!==snapshot?.production?.plan_id) return null;
  const source=row.adoption?.source_plan_id??row.plan_id;
  return shotRecords(snapshot,row.shot_id).find(fact=>fact.attempt_id===row.attempt_id &&
    fact.artifact_sha256===row.sha256 && (!fact.source_plan_id || fact.source_plan_id===source)) ?? null;
}
export function qcLabel(proof) {
  return {pass:"质检通过",fail:"待返工",needs_repair:"待返工",missing:"暂无质检记录",mismatch:"质检记录不匹配",needs_review:"待独立复审",postproduction_required:"底片待后期"}[proof?.qc_status];
}
export function candidateScope(snapshot,row,task) {
  if (["failed","error","invalid_or_unavailable","invalid","rejected","cancelled"].includes(row?.status)) return "failed";
  if (row?.type==="asset") {
    const state=assetMediaState(task,row,row.path);
    return state==="registered"?"selected":state==="current"?"current":"historical";
  }
  if (row?.type==="production") {
    const proof=candidateEvidence(snapshot,row);
    if (proof?.qc_status==="fail" || proof?.qc_status==="needs_repair") return "failed";
    if (proof?.selected===true) return "selected";
    const formal=snapshot?.production, facts=formal?.evidence?.facts;
    if (HASH.test(formal?.plan_id??"") && facts?.plan_id===formal.plan_id) {
      const route=list(facts.shots).find(x=>String(x.shot_id)===String(row.shot_id))?.route;
      const pin=row.stage==="image"?route?.director_source:row.stage==="tail"?route?.director_tail:null;
      if(pin?.path===row.path&&HASH.test(pin.sha256??"")&&pin.sha256===row.sha256) return "selected";
    }
    const shot=list(formal?.shots).find(x=>String(x.shot_id)===String(row.shot_id));
    const attempt=currentProductionTake(shot,formal?.plan_id);
    if(attempt!==undefined&&attempt!==row.attempt_id) return "historical";
    return row.plan_id===formal?.plan_id && ["needs_human_qc","needs_review","approved","selected"].includes(row.status) ? "current":"historical";
  }
  if (row?.type==="quality") return row.status==="selected"?"selected":
    ["needs_review","candidate","approved","unreviewed"].includes(row.status)?"current":"historical";
  return "historical";
}

// Historical final-export proof is useful context, never current selection authority.
export function exportedSelection(snapshot,row) {
  if(row?.type!=="production" || !HASH.test(row.plan_id??"") || !HASH.test(row.sha256??"") ||
      !/^[a-f0-9]{32}$/.test(row.attempt_id??"")) return false;
  const source=row.adoption?.source_plan_id??row.plan_id;
  return list(snapshot?.delivery?.formal_exports).some(exp=>exp?.verified===true&&list(exp.selection).some(pin=>
    String(pin.shot_id)===String(row.shot_id)&&pin.attempt_id===row.attempt_id&&pin.artifact_sha256===row.sha256&&pin.source_plan_id===source));
}
