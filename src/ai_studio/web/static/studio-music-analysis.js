import {details, element as e, list, record, sectionTitle, status, val} from "./studio-dom.js";

export function analysisControls(snapshot) {
  if (snapshot.kind !== "mv") return null;
  const analysis = record(snapshot.music_analysis);
  const ready = snapshot.music?.selected;
  return e("section", {className:"panel section-gap"},
    sectionTitle("本机音乐分析", "查看已生成的节拍、结构及实际授权转录分析草稿。"),
    e("div", {className:"tag-row"}, status(analysis.status), ready ? e("span", {}, "已锁定音轨") : "歌曲尚未定稿"),
    analysis.reason ? e("p", {}, val(analysis.reason)) : null,
    e("p", {className:"muted"}, "自动检测只是建议，尤其是乐句和歌词对轴需要人工复核；可通过 CLI 显式使用已安装本地 ASR。"),
    list(analysis.analyses).slice(0,12).map(renderDraft));
}

function renderDraft(draft) {
  return e("article", {className:"job"},
    e("h3", {}, "待复核分析草稿"),
    e("p", {className:"muted"}, "估计 BPM：", val(draft.tempo?.bpm), " · 置信度：", val(draft.tempo?.confidence)),
    list(draft.warnings).length ? e("ul", {}, list(draft.warnings).map(w => e("li", {}, val(w)))) : null,
    details("分析细节及建议时间点", {tempo:draft.tempo,asr:draft.asr,proposed:draft.proposed,preserved_fields:list(draft.preserved_fields)}));
}
