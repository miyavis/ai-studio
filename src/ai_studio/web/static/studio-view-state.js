// Per-tab viewer state only. Never store production evidence or modify a project.
const KEY = "ai-studio-viewer-v2";
const number = value => Number.isFinite(value) && value >= 0 ? value : 0;
export function loadBrowsing(storage) {
  try {
    const value = JSON.parse((storage??globalThis.sessionStorage)?.getItem(KEY) || "{}");
    return {active:typeof value.active==="string" ? value.active : null,
      projects:Object.assign(Object.create(null), value.projects && typeof value.projects==="object" ? value.projects : {}),
      collapsed:Array.isArray(value.collapsed) ? value.collapsed.filter(x=>typeof x==="string") : [],
      query:typeof value.query==="string" ? value.query : "", sidebar:number(value.sidebar)};
  } catch {return {active:null, projects:Object.create(null), collapsed:[],query:"",sidebar:0};}
}
export function saveBrowsing(value, storage) {
  try {(storage??globalThis.sessionStorage)?.setItem(KEY,JSON.stringify(value));} catch { /* private/quota-restricted sessions remain usable */ }
}
export function projectBrowsing(browsing,id) {
  return Object.hasOwn(browsing.projects,id) ? browsing.projects[id] : (browsing.projects[id] = {views:{}});
}

function detailsKeys(host) {
  const seen=new Map();
  return [...host.querySelectorAll("details")].map(el=>{
    const label=el.querySelectorAll("summary")[0]?.textContent ?? "";
    const owner=el.closest?.("[data-view-key]")?.getAttribute("data-view-key") ?? "";
    const own=el.getAttribute("data-view-key");
    const key=JSON.stringify(own?["details",own]:[owner,label]);
    const n=seen.get(key)??0; seen.set(key,n+1);
    return [JSON.stringify([key,n]),el];
  });
}
export function captureViewport(host, scroll=globalThis) {
  const y=number(scroll.scrollY), details=detailsKeys(host).map(([key,el])=>[key,el.open===true || (el.open==null && el.getAttribute("open")!==null)]);
  // Preserve the nearest visible card across inserts ahead of it; fall back to
  // the numeric offset if the candidate/card disappears in the new snapshot.
  const anchor=[...host.querySelectorAll("[data-view-key]")].map(el=>[el,el.getBoundingClientRect?.()])
    .filter(([,box])=>box && box.bottom>0 && box.top<(scroll.innerHeight??Infinity))
    .sort((a,b)=>Math.abs(a[1].top)-Math.abs(b[1].top))[0];
  return {y,details,anchor:anchor ? {key:anchor[0].getAttribute("data-view-key"),top:anchor[1].top} : null};
}
export function restoreViewport(host, saved, scroll=globalThis) {
  if (!saved) {scroll.scrollTo?.({top:0,left:0,behavior:"instant"}); return;}
  const details=new Map(Array.isArray(saved.details)?saved.details:[]);
  // Restore stable outer details before looking for lazily rendered descendants.
  for(let pass=0;pass<2;pass++) for (const [key,el] of detailsKeys(host)) {
    if(details.has(key)) el.open=details.get(key)===true;
    if(el.open) el.restoreContents?.();
  }
  let y=number(saved.y);
  if (saved.anchor && Number.isFinite(saved.anchor.top)) {
    const el=[...host.querySelectorAll("[data-view-key]")].find(node=>node.getAttribute("data-view-key")===saved.anchor.key);
    const box=el?.getBoundingClientRect?.();
    if(box) y=Math.max(0,number(scroll.scrollY)+box.top-saved.anchor.top);
  }
  scroll.scrollTo?.({top:y,left:0,behavior:"instant"});
}

// Stable focus identity within the same project/view. Never focus a different
// control simply because an item was inserted ahead of the previous one.
function focusNodes(host) {
  return [...new Set(["button","a","input","textarea","select","summary","[tabindex]"].flatMap(selector=>[...host.querySelectorAll(selector)]))];
}
function focusKey(node) {
  const owner=node.closest?.("[data-view-key]")?.getAttribute("data-view-key")??"";
  const key=node.getAttribute("data-focus-key")||node.id||node.name||node.getAttribute("data-view")||node.getAttribute("data-project-group")||node.getAttribute("aria-label")||node.textContent;
  return JSON.stringify([owner,node.tagName,key]);
}
export function captureFocus(host) {
  const active=document.activeElement;
  if(!active)return null;
  const nodes=focusNodes(host);
  if(!nodes.includes(active))return null;
  const key=focusKey(active),match=nodes.filter(node=>focusKey(node)===key);
  return {key,index:match.indexOf(active),start:active.selectionStart,end:active.selectionEnd};
}
export function restoreFocus(host,saved) {
  if(!saved)return;
  const target=focusNodes(host).filter(node=>focusKey(node)===saved.key)[saved.index];
  if(!target||target.disabled)return;
  target.focus?.({preventScroll:true});
  if(Number.isInteger(saved.start)&&Number.isInteger(saved.end))try{target.setSelectionRange?.(saved.start,saved.end);}catch{/* not a supported input */}
}
