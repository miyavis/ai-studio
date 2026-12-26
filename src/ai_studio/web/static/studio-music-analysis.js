import {button, details, element as e, labeled, list, record, sectionTitle, status, val} from "./studio-dom.js";

const FIELDS = {sections:"章节", phrases:"乐句", markers:"拍点", captions:"歌词 / 字幕"};
const HASH = /^[a-f0-9]{64}$/;

export function analysisControls(ctx, snapshot) {
  if (snapshot.kind !== "mv") return null;
  const analysis = record(snapshot.music_analysis);
  const ready = snapshot.music?.selected;
  const transcript = e("input", {type:"text", placeholder:"留空只分析本机音轨，或填已有转录 JSON 工程相对路径"});
  const drafts = list(analysis.analyses);
  return e("section", {className:"panel section-gap"},
    sectionTitle("本机音乐分析", ctx.viewer?"查看已生成的节拍、结构及实际授权转录分析草稿。":"生成节拍、结构和已有授权转录的时间轴草稿，不进行自动审批或覆盖已编排内容。"),
    e("div", {className:"tag-row"}, status(analysis.status), ready ? e("span", {}, "已锁定音轨") : ctx.viewer?"歌曲尚未定稿":"先锁定歌曲"),
    analysis.reason ? e("p", {}, val(analysis.reason)) : null,
    ctx.viewer ? null : e("div", {className:"inline-fields"}, labeled("可选已有本机转录", transcript)),
    ctx.viewer ? null : e("div", {className:"actions"}, button("分析所选音轨", () => ctx.ask("开始本机只读素材分析？",
      "会写入一份项目内分析草稿，但不会修改分镜、生成音乐、上传音频或批准任何阶段。",
      "生成分析草稿", () => ctx.run("jobs", {type:"analysis_create", transcript:transcript.value.trim() || null},
        {revision:snapshot.revision,stateRevision:snapshot.state_revision})), {disabled:!ready || analysis.status === "blocked"})),
    e("p", {className:"muted"}, "自动检测只是建议，尤其是乐句和歌词对轴需要人工复核；可通过 CLI 显式使用已安装本地 ASR。"),
    drafts.slice(0,12).map(draft => renderDraft(ctx, snapshot, draft)));
}

function renderDraft(ctx, snapshot, draft) {
  const preserved = list(draft.preserved_fields);
  const proposed = record(draft.proposed);
  const options = Object.keys(FIELDS).filter(key => list(proposed[key]).length && !preserved.includes(key));
  return e("article", {className:"job"},
    e("h3", {}, "待复核分析草稿"),
    e("p", {className:"muted"}, "估计 BPM：", val(draft.tempo?.bpm), " · 置信度：", val(draft.tempo?.confidence)),
    list(draft.warnings).length ? e("ul", {}, list(draft.warnings).map(w => e("li", {}, val(w)))) : null,
    details("分析细节及建议时间点", {tempo:draft.tempo,asr:draft.asr,proposed:draft.proposed,preserved_fields:preserved}),
    !ctx.viewer && options.length && HASH.test(draft.analysis_id ?? "") && draft.project_revision === snapshot.revision ?
      button("核对后应用空白字段", () => {
        const choices = options.map(key => [key,e("input", {type:"checkbox"})]);
        const submit = button("仅保存所选草稿字段", async () => {
          const chosen = choices.filter(([,input]) => input.checked).map(([key]) => key);
          if (!chosen.length) {ctx.notify("至少选择一个空白时间轴字段。","warn"); return;}
          if (await ctx.run("action", {type:"analysis_apply", analysis_id:draft.analysis_id,fields:chosen},
            {revision:snapshot.revision,message:"分析草稿已写入项目；请编辑、核对并另行批准时间轴。"})) ctx.closeDialog();
        }, {primary:true});
        ctx.openDialog("明确应用分析草稿", [
          e("p", {className:"muted"}, "只写入你选中的当前空白字段。已有作者内容与批准音轨不会被覆盖，也不会自动批准时间轴。"),
          details("拟写入内容",proposed,{open:true}),
          ...choices.map(([key,input]) => e("label", {className:"check-row"},input,FIELDS[key])),
          e("div", {className:"actions"},submit)
        ]);
      }) : null);
}
