import {button, element as e, fact, media} from "./studio-dom.js";

export function audioConfirm(ctx, title, row, label, content, send) {
  const player = media(ctx.state.projectId, {path:row.relpath,kind:"audio"}, {sha256:row.sha256,series:row.series===true});
  if (!player) return;
  const accepted = e("input", {type:"checkbox", disabled:true});
  const confirm = button(label, async () => {
    if (confirm.disabled || !accepted.checked) return;
    confirm.disabled = true;
    if (await send()) ctx.closeDialog();
    else confirm.disabled = !accepted.checked || accepted.disabled;
  }, {disabled:true, primary:true});
  player.addEventListener("loadedmetadata", () => {accepted.disabled = false;}, {once:true});
  player.addEventListener("error", () => {accepted.disabled = confirm.disabled = true;}, {once:true});
  accepted.addEventListener("change", () => {confirm.disabled = accepted.disabled || !accepted.checked;});
  ctx.openDialog(title, [
    e("div", {className:"media-frame audio"}, player), e("dl", {className:"fact-list"}, fact("SHA-256", row.sha256, true)),
    ...content, e("label", {className:"check-row"}, accepted, "我已核对这个确切音频版本，且有权在当前项目使用。"),
    e("div", {className:"actions"}, confirm),
  ]);
}
