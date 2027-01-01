export const list = value => Array.isArray(value) ? value : [];
export const record = value => value && typeof value === "object" && !Array.isArray(value) ? value : {};
export const val = (value, fallback = "未知") => value == null || value === "" ? fallback : String(value);
export const same = (a, b) => a != null && b != null && String(a) === String(b);
export const eq = (a, b) => JSON.stringify(a) === JSON.stringify(b);
export const own = (object, key) => Object.hasOwn(record(object), key);

export function element(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value == null) continue;
    if (key === "className") node.className = value;
    else if (key === "text") node.textContent = String(value);
    else if (key === "on") {
      for (const [event, callback] of Object.entries(value)) node.addEventListener(event, callback);
    } else if (["value", "checked", "disabled", "hidden", "selected", "required", "controls"].includes(key)) {
      node[key] = value;
    } else node.setAttribute(key, value);
  }
  for (const child of children.flat(Infinity)) {
    if (child != null) node.append(typeof child === "string" || typeof child === "number" ? document.createTextNode(String(child)) : child);
  }
  return node;
}

export function button(label, callback, options = {}) {
  const {primary, disabled, title, ...attrs} = options;
  return element("button", {
    type:"button", className:primary ? "button primary" : "button",
    on:{ click: callback }, disabled, title, ...attrs,
  }, label);
}

const STATUS = {
  approved:["已批准","good"], selected:["已选中","good"], applied:["已写入","good"],
  succeeded:["已完成","good"], success:["已完成","good"], complete:["已完成","good"],
  completed:["已完成","good"], finished:["已完成","good"], ready:["就绪","good"],
  online:["已连接","good"], connected:["已连接","good"], usable:["可用","good"],
  running:["运行中","live"], active:["运行中","live"], processing:["处理中","live"],
  queued:["已排队","live"], pending:["待处理","neutral"], available:["可用","good"],
  candidate:["候选","neutral"], awaiting_approval:["待批准","warn"], review:["待复核","warn"],
  needs_approval:["待批准","warn"], mixed:["已混音","good"], rendering:["渲染中","live"], archived:["已归档","neutral"],
  needs_review:["待审核","warn"], pending_review:["待审核","warn"], unreviewed:["待审核","warn"],
  blocked:["受阻","warn"], interrupted:["已中断","warn"], recoverable:["可恢复","warn"],
  failed:["失败","bad"], error:["异常","bad"], offline:["离线","bad"],
  disconnected:["离线","bad"], stale:["已过期","warn"], historical:["历史","neutral"],
  superseded:["已被替代","neutral"], cancelled:["已取消","neutral"], abandoned:["本地已结束","warn"],
  invalid:["不可用","bad"], unavailable:["不可用","bad"], disabled:["未启用","neutral"],
  unknown:["未知","neutral"], empty:["暂无","neutral"], scoreless:["无分值","neutral"],
  promoted:["已晋升","good"], up_to_date:["最新","good"], history:["历史版本","neutral"],
  review_required:["需要生成审核","warn"], not_generated:["未生成","neutral"], missing:["未生成","neutral"],
  invalid_or_unavailable:["无效或不可读","bad"], invalid_review_evidence:["审核证据无效","bad"],
  needs_human_qc:["待人工质检","warn"], context_recorded:["上下文未重新核对","warn"],
  uncertain:["提交不确定","warn"], unconfirmed:["提交未确认","warn"], submitted:["已提交","live"],
  degraded:["部分可用","warn"], unchecked:["尚未核验","neutral"], enabled:["已启用","good"],
};

export function status(value, fallback = "未知") {
  const original = typeof value === "object" ? value?.state ?? value?.status : value;
  const [label, tone] = Object.hasOwn(STATUS, original) ? STATUS[original] : [val(original, fallback), "neutral"];
  return element("span", {className:"pill", "data-tone":tone}, label);
}

export function sectionTitle(label, description, action) {
  return element("header", {className:"section-head"}, element("div", {},
    element("h2", {}, label), description ? element("p", {}, description) : null), action ?? null);
}

export function empty(label, description) {
  return element("div", {className:"empty"}, element("p", {className:"empty-label"}, label),
    description ? element("p", {className:"muted"}, description) : null);
}

export function endpoint(path, values = {}) {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(values)) if (value != null) query.set(key, value);
  return query.size ? `${path}?${query.toString()}` : path;
}

export function mediaKind(path, explicit) {
  if (["image","audio","video","text"].includes(explicit)) return explicit;
  if (typeof path !== "string") return "file";
  const ext = path.toLowerCase().split(".").pop();
  if (["png","jpg","jpeg","gif","webp","bmp","avif"].includes(ext)) return "image";
  if (["wav","mp3","flac","ogg","opus","m4a","aac"].includes(ext)) return "audio";
  if (["mp4","webm","mov","mkv"].includes(ext)) return "video";
  if (["txt","lrc","srt","vtt","md"].includes(ext)) return "text";
  return "file";
}

// One synchronous render only: preserve the actual versioned media element,
// never an unversioned URL or a resource from another project. No disk cache.
let reusableMedia=null;
const zoomHandlers=new WeakMap();
function resourceKey(kind,url,label) {
  const parsed=new URL(url,"http://localhost");
  if(!parsed.searchParams.get("v")&&!parsed.searchParams.get("sha256"))return null;
  return JSON.stringify([kind,url,label]);
}
export function reuseMedia(host,render) {
  const previous=reusableMedia;reusableMedia=new Map();
  for(const kind of ["img","audio","video"]) for(const node of host.querySelectorAll(kind)) {
    const url=node.getAttribute("src");if(!url)continue;
    const key=resourceKey(kind,url,node.getAttribute(kind==="img"?"alt":"aria-label"));
    if(!key)continue;
    const nodes=reusableMedia.get(key)??[];nodes.push(node);reusableMedia.set(key,nodes);
  }
  try{return render();}finally{reusableMedia=previous;}
}
export function media(project, item, options = {}) {
  const layer = item?.layer;
  if (layer?.preview && layer.artifact?.path === item.path &&
      layer.artifact.sha256 === (options.sha256 ?? item.sha256)) {
    return media(project, layer.preview, {...options, sha256:layer.preview.sha256});
  }
  const path = item?.path;
  if (typeof path !== "string" || !path) return null;
  const kind = mediaKind(path, item.kind ?? item.media_kind);
  const url = endpoint(options.series === true ? "/api/soundtrack/series-media" : "/api/media", {project, path, sha256:options.sha256 ?? item.sha256, v:item.version});
  const tag=kind==="image"?"img":kind;
  const label=kind==="image"?val(item.name??item.id??path,"图片"):val(item.name??path);
  if(!["img","audio","video"].includes(tag))return null;
  const key=resourceKey(tag,url,label);
  const old=key&&reusableMedia?.get(key)?.shift();
  if(old)return old;
  const player=tag==="img"?element("img",{alt:label,decoding:"async",loading:options.eager?"eager":"lazy",src:url}):
    element(tag,{controls:true,preload:options.preload??"metadata",playsinline:"","aria-label":label,src:url});
  player.addEventListener("error",()=>{
    const failure=element("div",{className:"media-unavailable",role:"status"},
      element("span",{className:"unavailable"},tag==="img"?"图片不可读或已变化":"媒体不能预览"),
      element("small",{},"请重试，若文件或审核证据已改变，请刷新项目。"));
    failure.append(button("重新预览",()=>{
      // Retain the original project/path/version/SHA, so retry never bypasses
      // the server media boundary or silently falls back to an unpinned file.
      const retry=media(project,item,options);if(retry)failure.replaceWith(retry);
    }));
    player.replaceWith(failure);
  },{once:true});
  return player;
}

// The original media URL retains the candidate hash and version bindings.
export function imageZoom(ctx, item, player, title) {
  if (!player || mediaKind(item?.path, item?.kind ?? item?.media_kind) !== "image") return null;
  const show = () => {
    const original = media(ctx.state.projectId, {...item, name:title}, {eager:true});
    if (original) ctx.openDialog(title ?? "图片预览", [
      element("div", {className:"image-zoom"}, original),
      element("p", {className:"muted"}, "原图预览 · 按 Esc 或关闭返回"),
    ]);
  };
  player.setAttribute("title", "双击放大预览");
  player.setAttribute("data-zoomable", "true");
  const prior=zoomHandlers.get(player);
  if(prior)player.removeEventListener?.("dblclick",prior);
  player.addEventListener("dblclick", show);zoomHandlers.set(player,show);
  return button("放大预览", show, {"aria-label":`放大预览 ${title ?? "图片"}`});
}

export const formatBytes = bytes => !Number.isFinite(bytes) || bytes < 0 ? null :
  bytes < 1024 ? `${bytes} B` :
  bytes < 1048576 ? `${(bytes / 1024).toFixed(1)} KB` : `${(bytes / 1048576).toFixed(1)} MB`;

export function formatTime(seconds) {
  if (!Number.isFinite(seconds)) return "未标注";
  if (seconds < 0) return `${seconds.toFixed(2)} s`;
  const minutes = Math.floor(seconds / 60);
  return `${String(minutes).padStart(2, "0")}:${(seconds - minutes * 60).toFixed(2).padStart(5, "0")}`;
}

export function fact(label, value, mono = false) {
  return [element("dt", {}, label), element("dd", {className:mono ? "mono" : undefined}, val(value))];
}

export function details(label, value, options = {}) {
  if (value == null || (Array.isArray(value) && !value.length)) return null;
  const output = typeof value === "string" ? value : JSON.stringify(value, null, 2);
  return element("details", {className:"raw-details", ...(options.open ? {open:""} : {})},
    element("summary", {}, label), element("pre", {}, output));
}

export function labeled(label, input, description) {
  return element("label", {className:"field"}, element("span", {}, label), input,
    description ? element("small", {}, description) : null);
}

export function selectInput(options, selected, attrs = {}) {
  const node = element("select", attrs);
  for (const [value, label] of options) node.append(element("option", {value, text:label}));
  if (selected != null) node.value = String(selected);
  return node;
}
