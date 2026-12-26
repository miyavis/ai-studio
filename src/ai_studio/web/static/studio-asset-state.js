// Read-only candidate observation: a historical approval is not a current registered asset.
import {list,own} from "./studio-dom.js";
const HASH=/^[a-f0-9]{64}$/;
const TAKE=/^[a-f0-9]{32}$/;
const pin=(a,b)=>typeof a?.path==="string" && a.path.length>0 && a.path===b?.path && HASH.test(a.sha256??"") && a.sha256===b?.sha256;
function samePins(a,b) {
  if (!a || !b || typeof a!=="object" || typeof b!=="object" || Array.isArray(a) || Array.isArray(b)) return false;
  return Object.keys(a).length===Object.keys(b).length && Object.keys(a).every(k=>own(b,k)&&pin(a[k],b[k]));
}
export function currentAssetCandidate(task,row) {
  if (!task || task.status!=="pending" || row?.type!=="asset" || row.task_id!==task.task_id ||
      !HASH.test(task.fingerprint??"") || row.fingerprint!==task.fingerprint || !TAKE.test(row.attempt_id??"") ||
      !["needs_review","approved","promoted"].includes(row.status)) return false;
  const facts=row.evidence?.facts;
  const attempt=list(task.history?.attempts).find(a=>a.attempt_id===row.attempt_id);
  if (!attempt || attempt.status!=="candidate") return false;
  const bound = data=>data?.task?.task_id===task.task_id && data.task.fingerprint===task.fingerprint &&
    samePins(data.dependency_pins,task.dependency_pins) && pin(data.candidate,row);
  if (!bound(attempt)) return false;
  // The ledger can have a current unreviewed candidate before review evidence is frozen.
  // Its media is observed, not yet approved. A registration count always needs frozen proof.
  if (row.status==="needs_review" && !row.evidence && !row.approval_id) return true;
  if (row.evidence?.complete!==true || !HASH.test(row.approval_id??"") ||
      facts?.attempt_id!==row.attempt_id || !bound(facts)) return false;
  if (row.status==="needs_review") return true;
  return list(task.history?.approvals).some(a=>a.attempt_id===row.attempt_id &&
    a.approval_id===row.approval_id && pin(a.candidate,row) && (row.status!=="promoted" || a.promoted===true));
}
