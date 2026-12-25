import {button, element as e, fact, labeled, record, val} from "./studio-dom.js";

export function loraControls(ctx, snapshot, route, mode) {
  const active = snapshot.project?.music?.lora;
  const supported = typeof route?.route_id === "string" && route.lora_supported === true;
  function save(fields) {
    return ctx.run("action", {type:"edit_music_recipe", route_id:route.route_id, mode, fields},
      {revision:snapshot.revision});
  }
  return e("section", {className:"panel section-gap"},
    e("h3", {}, "ACE-Step 本地 LoRA"),
    e("p", {className:"muted"}, "仅用已安装且拥有使用权的通用原创风格适配器；不模仿指定歌手或作品，不自动下载。"),
    active ? e("dl", {className:"fact-list"}, fact("适配器", active.name), fact("基座", active.base_route),
      fact("强度", active.strength), fact("SHA-256", active.sha256, true)) : e("p", {className:"muted"}, "未启用 LoRA"),
    !supported && active ? e("p", {className:"muted"}, "当前音乐模型不支持此适配器。必须明确移除或选择匹配的基座；不会静默忽略。") : null,
    e("div", {className:"actions"},
      supported ? button("配置本地 LoRA", () => edit()) : null,
      active ? button("移除当前 LoRA", () => ctx.ask("从音乐配方移除 LoRA？",
        "只解除工程中的绑定，不删除本机权重；基于旧配方的候选可能失效。", "明确移除",
        () => save({lora:null}))) : null));
  function edit() {
    const old = record(active);
    const name = e("input", {type:"text", placeholder:"模型目录中的相对名称", value:old.name ?? ""});
    const sha = e("input", {type:"text", maxlength:"64", value:old.sha256 ?? ""});
    const strength = e("input", {type:"number", min:"0.01", max:"1", step:"0.05", value:String(old.strength ?? 0.6)});
    const authorized = e("input", {type:"checkbox"});
    const licensed = e("input", {type:"checkbox"});
    const submit = button("保存适配器绑定", async () => {
      const weight = Number(strength.value);
      if (!name.value.trim() || !/^[a-f0-9]{64}$/.test(sha.value.trim()) || !strength.value.trim() ||
          !Number.isFinite(weight) || weight <= 0 || weight > 1 || !authorized.checked || !licensed.checked) {
        ctx.notify("请填入实际本地权重名称、SHA-256、有效强度，并核对原创权利和适配器许可。", "warn");
        return;
      }
      submit.disabled = true;
      if (await save({lora:{name:name.value.trim(),sha256:sha.value.trim(),strength:weight,
        base_route:route.route_id,authorize_original_style:true,accept_adapter_license:true}})) ctx.closeDialog();
      else submit.disabled = false;
    }, {primary:true});
    ctx.openDialog("绑定本地原创风格 LoRA", [
      e("p", {className:"muted"}, "基座固定为 " + val(route.label ?? route.route_id) + "。生成前会验证本机权重、节点及兼容性。"),
      labeled("本地权重名称", name), labeled("SHA-256", sha), labeled("适配器强度", strength),
      e("label", {className:"check-row"}, authorized, "确认使用获授权的通用原创风格，不复刻现有歌曲或指定艺人。"),
      e("label", {className:"check-row"}, licensed, "已核对并接受该适配器独立许可。"),
      e("div", {className:"actions"}, submit),
    ]);
  }
}
