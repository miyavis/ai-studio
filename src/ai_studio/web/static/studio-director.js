import {
  button, element as e, list, media, record, sectionTitle, selectInput, status, val,
} from "./studio-dom.js";
import {validPlan, validTake} from "./studio-review.js";
import {shotLabel} from "./studio-views.js";

function deliverSelection(ctx, formal, phase) {
  const snap = ctx.state.snapshot;
  const candidates = list(snap.candidates).filter(row => row.type === "production" &&
    row.plan_id === formal.plan_id && row.status === "needs_human_qc" && validTake(row.attempt_id) &&
    validPlan(row.sha256) && typeof row.path === "string" && row.stage === (phase === "stills" ? "image" : "video"));
  const shots = list(formal.shots);
  const project = ctx.state.projectId;
  const selection = Object.create(null);
  const mediaVerified = new Set();
  const checked = e("input", {type:"checkbox", disabled:true});
  const destination = e("input", {type:"text", value:"output/正式成片_01.mp4"});
  const update = () => {
    checked.disabled = mediaVerified.size !== shots.length;
    action.disabled = checked.disabled || !checked.checked;
  };
  const action = button(phase === "stills" ? "锁定首帧并前往视频" : "合成并保存到新文件", async () => {
    if (action.disabled || ctx.state.projectId !== project) return;
    if (phase === "stills") {
      action.disabled = true;
      const result = await ctx.run("action", {type:"director_advance", plan_id:formal.plan_id, selection},
        {revision:snap.revision, message:"已锁定这一组首帧。仍需冻结并批准新的正式视频计划。"});
      if (result) ctx.closeDialog();
      else update();
      return;
    }
    const target = destination.value.trim();
    if (!/^output\/[^/\\]+\.mp4$/i.test(target)) {
      ctx.notify("请输入 output/ 下一个新的 MP4 文件名。", "warn");
      return;
    }
    action.disabled = true;
    const result = await ctx.run("jobs", {type:"director_compose", plan_id:formal.plan_id, selection,
      destination:target}, {revision:snap.revision, stateRevision:snap.state_revision,
      message:"合成任务已记录。只使用本次确认的候选与当前获批音轨；不发起 GPU 生成，不覆盖旧成片。"});
    if (result) ctx.closeDialog();
    else update();
  }, {primary:true, disabled:true});
  checked.addEventListener("change", update);
  const entries = shots.map(shot => {
    const id = shot.shot_id;
    const rows = candidates.filter(row => row.shot_id === id);
    const picker = selectInput([["", "核对后选择一个候选"],
      ...rows.map(row => [row.attempt_id, row.attempt_id])], "");
    const preview = e("div", {className:"media-frame"},
      e("span", {className:"unavailable"}, "选择后显示该确切产物"));
    const note = e("p", {className:"path-label"});
    picker.addEventListener("change", () => {
      const row = rows.find(candidate => candidate.attempt_id === picker.value);
      mediaVerified.delete(id);
      delete selection[String(id)];
      checked.checked = false;
      update();
      const player = row ? media(project, {path:row.path, kind:row.stage},
        {sha256:row.sha256, eager:true}) : null;
      note.textContent = row?.sha256 ?? "";
      if (!player) {
        preview.replaceChildren(e("span", {className:"unavailable"}, "该产物尚不可预览"));
        return;
      }
      player.addEventListener(row.stage === "image" ? "load" : "loadedmetadata", () => {
        if (picker.value !== row.attempt_id) return;
        selection[String(id)] = row.attempt_id;
        mediaVerified.add(id);
        update();
      }, {once:true});
      player.addEventListener("error", () => {
        if (picker.value !== row.attempt_id) return;
        delete selection[String(id)];
        mediaVerified.delete(id);
        update();
      }, {once:true});
      preview.replaceChildren(player);
    });
    return e("article", {className:"candidate-card"}, e("h3", {}, shotLabel(shot)), picker, preview, note);
  });
  ctx.openDialog(phase === "stills" ? "逐镜选定正式首帧" : "逐镜选定正式视频", [
    e("p", {className:"muted"}, "保持当前审核版本；所有镜头都必须明确选中并成功读取绑定产物。"),
    e("div", {className:"evidence-grid"}, entries),
    e("label", {className:"check-row"}, checked, "我已逐镜核对以上候选，同意这些确切版本。"),
    phase === "video" ? e("label", {className:"field"}, e("span", {}, "新成片路径"), destination,
      e("small", {}, "仅用获批音轨与已选画面。任务结果可在生产监控查看。")) : null,
    e("div", {className:"actions"}, action),
  ]);
}

export function directorControls(ctx) {
  const {snapshot} = ctx.state;
  const authored = record(snapshot.project?.production);
  const phase = authored.director?.phase;
  const kind = snapshot.kind;
  const formal = record(snapshot.production);
  if (!phase) {
    if (!["mv","comic"].includes(kind)) return null;
    return e("section", {className:"panel section-gap"},
      sectionTitle("统一导演台", "旧图像生成入口不再提交作业。历史候选、素材和审核记录仍可查阅。"),
      ctx.viewer ? null : e("div", {className:"actions"}, button("初始化导演台", () => ctx.ask("将工程接入统一导演台？",
        "显式保存当前项目的导演配置，原 project.json 会备份，现有产物不会覆盖。缺少素材、音乐或许可时仍无法渲染。",
        "确认初始化", () => ctx.run("action", {type:"director_init", kind}, {revision:snapshot.revision})))));
  }
  const actions = list(snapshot.next_actions);
  const choice = actions.some(row => row.action === (phase === "stills" ? "director_select_stills" : "director_select_final"));
  const properPhase = ["stills", "video"].includes(phase);
  return e("section", {className:"panel section-gap"},
    sectionTitle("统一导演台", ctx.viewer ? (phase==="stills"?"当前正式首帧阶段及审批状态。":"当前正式视频阶段及审批状态。") : phase === "stills" ? "通过当前计划生成并审核每一镜的正式首帧。" :
      "从已锁定首帧规划、审批和生成视频；演唱或对白镜需严格口型路径。"),
    e("div", {className:"tag-row"}, status(formal.approval_status), e("span", {}, phase === "stills" ? "首帧阶段" : "视频阶段")),
    ctx.viewer ? null : e("div", {className:"actions"}, properPhase && choice && validPlan(formal.plan_id) ?
      button(phase === "stills" ? "逐镜选定首帧" : "逐镜选定视频", () => deliverSelection(ctx, formal, phase),
        {primary:true}) : null,
      phase === "video" ? button("返回首帧阶段", () => ctx.ask("返回首帧阶段？",
        "重新核对改动后再冻结新计划。现有视频回执和文件不会删除。", "明确重新规划",
        () => ctx.run("action", {type:"director_reopen"}, {revision:snapshot.revision}))) : null));
}
