// Read-only projection of actual project evidence. No node performs work or grants approval.
import {element as e, list} from "./studio-dom.js";
import {currentAssetCandidate} from "./studio-asset-state.js";

const LABELS = {complete:"已完成", running:"制作中", needs_review:"待核验", blocked:"等待前序任务", pending:"未开始", unknown:"未核验"};
const HASH = /^[a-f0-9]{64}$/;
const hasHash = value => typeof value === "string" && HASH.test(value);
const text = value => typeof value === "string" && value.trim().length > 0;
const openStates = new Set(["running","queued"]);
const currentCandidates = (s, type, stage) => list(s.candidates).filter(row =>
  row?.type === type && (!stage || row.stage === stage));
const liveJob = (jobs, types, test = () => true) => list(jobs).some(row =>
  types.includes(row?.type) && openStates.has(row.state) && test(row));
const node = (id, label, state, note, actionable = false, statusText = LABELS[state]) =>
  ({id,label,state,note,actionable,statusText});
const shortReason = (value, fallback) => {
  if (!text(value)) return fallback;
  if (/dialogue.*(audio|windows)|approved.*audio|audio.*(approved|verified)|发声|对白/i.test(value)) return "请核验台词录音、哈希与发声时间窗。";
  if (/frames_id|首帧|frames.*selection|reopen/i.test(value)) return "请重新核对已选择的正式首帧。";
  if (/素材|asset/i.test(value)) return "请先完成需要的素材依赖与登记。";
  if (/timeline|时间轴|song|歌曲/i.test(value)) return "请核对定稿音轨与实际时间轴。";
  return value.length > 92 ? value.slice(0,89) + "…" : value;
};
const reason = (source, fallback) => shortReason(list(source?.blocked_reasons)[0] ?? source?.reason, fallback);

// Only backend-verified current records complete a stage. Historical records stay visible.
export function deliveryProof(s) {
  const delivery=s?.delivery??{};
  const formal=list(delivery.formal_exports).filter(row=>row?.verified===true && hasHash(row.sha256) && text(row.path));
  const independent=list(delivery.independent).filter(row=>row?.verified===true && hasHash(row.sha256) && text(row.path));
  const currentPlan=row=>delivery.status==="verified" && row.current_plan===true && hasHash(s?.production?.plan_id) && row.plan_id===s.production.plan_id && s.production?.status!=="blocked" && s.production?.approval_status==="approved";
  const comic=["comic","animation"].includes(s?.kind);
  const currentAudio=row=>currentPlan(row) && (!comic || row.current_soundtrack===true);
  const currentVisualFormal=formal.find(currentPlan)??null;
  const currentVisualFinal=independent.find(row=>currentPlan(row) && row.visual_qc_go===true)??null;
  const currentFormal=formal.find(currentAudio)??null;
  const currentFinal=independent.find(row=>currentAudio(row) && row.visual_qc_go===true)??null;
  return {formal,independent,currentFormal,currentFinal,currentVisualFormal,currentVisualFinal,recorded:delivery.status==="recorded"||formal.length>0||independent.length>0,blocked:delivery.status==="blocked"};
}

const progressCount = value => Number.isInteger(value)&&value>=0?value:
  Array.isArray(value)&&value.every(id=>Number.isInteger(id)&&id>0)?new Set(value).size:null;
export function shotProgress(s,stage=s?.project?.production?.director?.phase) {
  const p=s?.shot_progress;
  if (s?.production?.status==="blocked" || !p || p.stage!==stage || p.proof_status!=="verified" || !hasHash(p.plan_id) || p.plan_id!==s.production?.plan_id) return null;
  const total=progressCount(p.total);
  if (!total || total!==list(s.shots).length) return null;
  const fields={go:"go_shots",selected:"selected_shots",candidate:"candidate_shots",repair:"needs_repair_shots",post:"postproduction_required_shots",failed:"failed_shots",running:"inflight_shots",review:"review_required_shots",pending:"pending_shots"};
  const counts=Object.fromEntries(Object.entries(fields).map(([key,field])=>[key,progressCount(p[field])]));
  if (Object.values(counts).some(value=>value!==null&&value>total)) return null;
  return {total,...counts};
}
const progressText = p => [
  p.go==null?null:`质检通过 ${p.go}/${p.total}`,
  p.selected==null?null:`已选 ${p.selected}/${p.total}`,
  p.repair==null?null:`待修 ${p.repair}`,
  !p.post?null:`待后期 ${p.post}`,
  p.failed==null?null:`失败 ${p.failed}`,
  p.running==null?null:`进行 ${p.running}`,
  p.review==null?null:`待审 ${p.review}`,
  p.pending==null?null:`未生成 ${p.pending}`,
].filter(Boolean).join(" · ");

function scriptStage(s) {
  const script = s.project?.screenplay;
  const count = list(script?.shots).length;
  if (!count) return node("script","剧本","pending","请由导演 Agent 整理并登记本集台本。",true);
  if (["confirmed","approved"].includes(script.status))
    return node("script","剧本","complete",`${count} 镜 · 作者已记录确认；非正式生产批准。`);
  return node("script","剧本","needs_review",`${count} 镜 · ${Number.isFinite(script.duration_seconds) ? script.duration_seconds+" 秒 · " : ""}请核对原台本并明确回复 Agent。`,true,"待确认");
}

function conceptStage(s) {
  const music = s.project?.music;
  const lyrics = music?.lyrics;
  const drafted = text(lyrics) || list(lyrics).length || text(music?.tags);
  if (s.music?.status === "approved" && s.music.selected)
    return node("concept","创意与歌词","complete","当前歌曲已试听定稿；并非新歌词自动批准。");
  return node("concept","创意与歌词",drafted ? "needs_review" : "pending",
    drafted ? "已有作者音乐配方；请确认主题、曲风、词及目标时长。" : "请由 Agent 整理音乐与视觉创意。",true,drafted?"待确认":"未开始");
}

function musicStage(s, jobs) {
  const music = s.music ?? {};
  const timeline = s.music_timeline ?? {};
  if (liveJob(jobs,["music_render","music_recover","analysis_create"])) return node("music","音乐与节拍","running","本项目有音乐候选或分析作业进行中。");
  if (music.status === "blocked") return node("music","音乐与节拍","blocked",reason(music,"音乐证据不可安全读取。"));
  if (music.status === "approved" && music.selected) {
    if (timeline.status === "approved" && timeline.timeline) return node("music","音乐与节拍","complete","当前音轨与时间轴已批准。");
    if (timeline.status === "blocked") return node("music","音乐与节拍","blocked",reason(timeline,"定稿后请修正实际音频时间轴。"));
    return node("music","音乐与节拍","needs_review","已有定稿歌曲；编排并批准实际音轨的段落、节拍、乐句与字幕。",true,"待定时间轴");
  }
  const n = list(music.candidates).filter(row => row?.state === "ready" && row.stale !== true && hasHash(row.sha256) && text(row.relpath)).length;
  return node("music","音乐与节拍",n ? "needs_review" : "pending",n ? `${n} 个可核对候选；试听确认定稿后再编排时间轴。` : "生成原创候选或导入授权音轨；先定稿再做分镜。",true,
    n ? `待选曲 · ${n} 版` : conceptStage(s).state==="needs_review" ? "待生成" : "未开始");
}

function assetStage(s,jobs,comic) {
  const label = comic ? "资产与定妆" : "视觉资产";
  const assets = s.asset_tasks ?? {};
  const tasks = list(assets.tasks);
  const approved = tasks.filter(t => t.status === "approved").length;
  const current = currentCandidates(s,"asset").filter(c=>currentAssetCandidate(tasks.find(t=>t.task_id===c.task_id),c));
  const pending = current.filter(c=>c.status==="needs_review").length;
  const toRegister = current.filter(c=>["approved","promoted"].includes(c.status)).length;
  const blocked = tasks.filter(t => t.status === "blocked").length;
  const count = `${approved}/${tasks.length} 项已登记`;
  if (liveJob(jobs,["asset_render","asset_recover"])) return node("media",label,"running",count+" · 有本项目素材作业。");
  if (tasks.length && assets.enabled === true && assets.status !== "blocked" && assets.all_approved === true && approved === tasks.length)
    return node("media",label,"complete",count+" · 当前依赖已验证。");
  if (pending || toRegister) return node("media",label,"needs_review",count+` · ${pending} 个待审，${toRegister} 个待登记。`,true,
    `已登记 ${approved}/${tasks.length}`);
  if (assets.status === "blocked" || (tasks.length && blocked === tasks.length))
    return node("media",label,"blocked",reason(assets,"素材依赖尚未满足。"));
  if (!tasks.length && assets.enabled !== true) return node("media",label,"unknown","尚未登记统一素材任务；历史参考不代表批准。",true);
  if (tasks.some(t=>t.status==="stale" || t.history_error))
    return node("media",label,"needs_review",count+" · 部分素材记录已失效。",true,"记录待核对");
  if (tasks.length) return node("media",label,"needs_review",`已列出 ${tasks.length} 项素材 · ${count} · ${blocked} 项等待上游素材。`,true,
    approved ? `已登记 ${approved}/${tasks.length}` : `待生成 0/${tasks.length}`);
  return node("media",label,"pending","尚未列出素材任务。",true,"暂无任务");
}

// Draft prompts cannot replace a recorded still selection.
function verifiedStills(s) {
  const director=s.project?.production?.director;
  const proof=s.flow?.visual?.director_stills;
  const ids=list(s.shots).map(row=>row.shot_id), chosen=list(proof?.shot_ids), chosenSet=new Set(chosen);
  if(director?.phase!=="video" || !hasHash(director.frames_id) || proof?.verified!==true ||
     proof.frames_id!==director.frames_id || !hasHash(proof.still_plan_id) || !ids.length ||
     proof.selected_count!==ids.length || chosen.length!==ids.length || chosenSet.size!==ids.length ||
     new Set(ids).size!==ids.length || !ids.every(id=>Number.isInteger(id)&&id>0&&chosenSet.has(id))) return null;
  return {count:ids.length,ids:new Set(ids)};
}

function boardsStage(s,comic) {
  const shots = list(s.shots);
  const draft = list(s.flow?.intent?.timeline?.shots).length;
  const final = s.production?.approval_status === "approved" && hasHash(s.production.plan_id)
    && shots.length > 0 && list(s.production.shots).length === shots.length;
  const legacy = s.storyboard?.status === "approved" && hasHash(s.storyboard.review_id);
  const musicReady = s.music?.status === "approved" && Boolean(s.music?.selected) && s.music_timeline?.status === "approved";
  const selected=(comic || musicReady) && verifiedStills(s);
  if (selected) return node("shots",comic ? "镜头设计" : "分镜","complete",`${selected.count} 镜 · 已核验正式分镜和首帧选择凭据。`);
  if ((comic || musicReady) && s.project?.production?.director?.phase!=="video" && (final || legacy)) return node("shots",comic ? "镜头设计" : "分镜","complete",`${shots.length} 镜 · 有当前正式计划/分镜批准凭据。`);
  const written = shots.filter(row=>text(row?.keyframe_t2i_prompt) && text(row?.h3_motion_prompt)).length;
  if (written || shots.some(row=>text(row?.keyframe_t2i_prompt) || text(row?.h3_motion_prompt))) {
    const waiting = !comic && !musicReady ? "歌曲与时间轴尚未定稿。" :
      comic && s.flow?.intent?.formal_ready!==true ? "对白及发声时窗尚未核验。" : "正式分镜尚未批准。";
    return node("shots",comic?"镜头设计":"分镜","needs_review",
      `${written}/${shots.length} 镜已写首帧和运镜提示词。${waiting}`,comic ? s.flow?.intent?.formal_ready===true : musicReady,
      written===shots.length?"草案已完成":written ? `草案 ${written}/${shots.length}` : "草案编写中");
  }
  if (!comic && !musicReady) return node("shots","分镜","blocked","前置：试听定稿，核对歌曲真实末帧与时间轴。");
  if (comic && (shots.length || draft) && s.flow?.intent?.formal_ready!==true) return node("shots","镜头设计","pending",`${shots.length || draft} 镜草案已登记；对白及发声时窗核验后再确认正式分镜。`,false,"已列镜头");
  if (shots.length || draft) return node("shots",comic ? "镜头设计" : "分镜","needs_review",`${shots.length || draft} 镜草案 · 核对镜长、机位、构图及提示词。`,true);
  return node("shots",comic ? "镜头设计" : "分镜","pending","请登记镜号、时长与镜头提示。",true);
}

function dialogueStage(s) {
  const shots = list(s.shots);
  const intent = s.flow?.intent ?? {};
  const lines = shots.filter(row => text(row?.narration) || ["dialogue","voiceover","singing"].includes(row?.production?.dialogue?.mode));
  const proof = new Map(list(intent.timeline?.shots).map(item=>[item.shot_id,item.dialogue]));
  const checked = lines.filter(row => {
    const d = proof.get(row.shot_id);
    return d?.audio?.approved === true && hasHash(d.audio.sha256) && list(d.windows).length > 0;
  }).length;
  if (lines.length && checked === lines.length && intent.formal_ready === true)
    return node("dialogue","对白与配音","complete",`${checked} 镜录音及发声时窗已核验；非视频口型验收。`);
  if (!lines.length && shots.length && intent.formal_ready === true)
    return node("dialogue","对白与配音","complete","现行流程已核验，本集没有待绑定的对白。");
  if (lines.length) {
    const bound = lines.filter(row=>{
      const audio = proof.get(row.shot_id)?.audio;
      return text(row.production?.dialogue?.audio?.path) || text(audio?.path) || hasHash(audio?.sha256);
    }).length;
    return node("dialogue","对白与配音","needs_review",
      `${lines.length} 镜已登记台词或旁白，${bound} 镜已绑定录音，${checked} 镜已有录音和发声时间窗核验记录。`,true,
      bound<lines.length ? `待配音 ${bound}/${lines.length}` : "待核对录音");
  }
  return node("dialogue","对白与配音",shots.length ? "unknown" : "pending","明确说话人、台词和音频时窗后核听批准。",true);
}

function visualStages(s,jobs,comic) {
  const current = s.project?.production?.director;
  const phase = current?.phase;
  const p = s.production ?? {};
  const matches = type => currentCandidates(s,"production",type).filter(c=>c.plan_id === p.plan_id && c.status === "needs_human_qc" && hasHash(c.sha256));
  const stage = (id,label,kind) => {
    const isCurrent = phase === id;
    const selected=verifiedStills(s);
    if (id === "stills" && phase === "video") {
      if (selected) return node(id,label,"complete",`${selected.count}/${selected.count} 镜 · 正式首帧已选定，当前证据已核验。`);
      return node(id,label,"unknown","没有核验通过的全部当前首帧选择凭据。");
    }
    if (!isCurrent) return node(id,label,phase ? "pending" : "unknown",
      phase ? "等待当前首帧计划审查、选择和阶段切换。" : "旧工程需显式初始化统一导演台；不沿用历史审批。");
    if (liveJob(jobs,["production_render","production_new_take","production_recover"],
      row=>hasHash(p.plan_id) && row.target?.plan_id === p.plan_id)) return node(id,label,"running","当前正式计划有本项目生成作业。");
    const n = new Set(matches(kind).map(row=>row.shot_id).filter(Number.isInteger)).size;
    const progress=shotProgress(s,id);
    if (p.status === "blocked") return node(id,label,"blocked",reason(p,"正式计划前置尚未满足。"));
    if (id==="video" && (deliveryProof(s).currentVisualFormal || deliveryProof(s).currentVisualFinal)) {
      if (!progress) return node(id,label,"unknown","已有成片，当前计划的逐镜选片与质检证据尚未核验。");
      if (progress.running>0) return node(id,label,"unknown",progressText(progress)+" · 原作业尚待确认或恢复，未推断 GPU 正在运行。",true);
      if (progress.repair>0 || progress.review>0 || progress.failed>0) return node(id,label,"needs_review",progressText(progress),true);
      if (s.shot_progress.selection_status === "multiple_exports" || progress.selected!==progress.total ||
          progress.go!==progress.total || [progress.repair,progress.review,progress.failed,progress.running,progress.pending].some(n=>n!==0))
        return node(id,label,"unknown","已有成片，部分镜头缺少匹配的选片或质检记录。");
      return node(id,label,"complete",`质检记录通过 ${progress.go}/${progress.total} 镜 · 已正式选片并合成。`);
    }
    if (comic && id==="video" && selected && p.approval_status==="approved" &&
        progress && progress.go===progress.total && progress.candidate===progress.total &&
        [progress.running,progress.repair,progress.failed,progress.review,progress.pending].every(n=>n===0) &&
        !list(p.unresolved_attempts).length && s.shot_progress.selection_status!=="multiple_exports")
      return node(id,label,"complete",progressText(progress)+" · 全部镜头质检通过，最终选片在合成时记录。",false,"质检通过");
    if (progress?.running>0) return node(id,label,"unknown",progressText(progress)+" · 原作业尚待确认或恢复，未推断 GPU 正在运行。",true);
    if (progress && (progress.review>0 || progress.repair>0 || progress.failed>0 || progress.candidate>0)) return node(id,label,"needs_review",progressText(progress)||`${progress.candidate} 镜有当前候选。`,true);
    if (n) return node(id,label,"needs_review",`${n} 镜有当前计划候选；等待质检与逐镜选择。`,true);
    if (["needs_review","review_required","awaiting_approval"].includes(p.approval_status) || p.status === "needs_review") {
      if (id==="video" && selected) {
        const bound=new Set(list(p.shots).filter(row=>row.director_source_bound===true&&selected.ids.has(row.shot_id)).map(row=>row.shot_id)).size;
        const note=bound===selected.count ? `${bound}/${selected.count} 镜源帧绑定已核验；视频计划尚待正式复核批准。`:
          `${bound}/${selected.count} 镜 · 视频计划尚未核验全部源帧绑定。`;
        return node(id,label,"needs_review",note,true);
      }
      return node(id,label,"needs_review","生成并明确批准当前正式计划。",true);
    }
    if (p.approval_status === "approved") {
      if (id==="video" && !selected) return node(id,label,"unknown","当前正式首帧选择尚未核验，不能继续视频制作。",true);
      if (list(p.unresolved_attempts).length) return node(id,label,"unknown","存在未确认/已提交作业；先核查原作业，不重投。",true);
      return node(id,label,"pending","当前计划已批准；按镜头生成并逐镜核对。",true);
    }
    return node(id,label,"unknown","需核对正式计划与当前阶段。",true);
  };
  return [stage("stills","正式首帧","image"),stage("video","视频制作","video")];
}

function deliveryStage(s,jobs,comic,videoReady) {
  const label = comic ? "配乐与合成" : "合成成片";
  const soundtrack = s.soundtrack?.timeline;
  if (liveJob(jobs,["director_compose","soundtrack_mix"])) return node("delivery",label,"running","本项目混音或合成作业进行中。");
  const proof=deliveryProof(s);
  if (proof.currentFormal || proof.currentFinal) return node("delivery",label,"complete","当前正式合成文件及选片凭据已核验；最终视觉交付另行确认。");
  if (proof.blocked) return node("delivery",label,"blocked","当前交付证据未通过核验；历史版本仍可浏览。");
  if (comic && (proof.currentVisualFormal || proof.currentVisualFinal) && videoReady)
    return node("delivery",label,"needs_review","当前配乐与历史成片不匹配；已核验的视频可复用，核对新批准音轨后重新合成。",true,"待重新合成");
  if (proof.recorded || list(s.postprocess?.exports).length) return node("delivery",label,"needs_review","发现历史正式导出记录；须核对当前成片与实际媒体摘要。",true);
  if (comic && !videoReady) return node("delivery",label,"pending","逐镜视频质检通过后，再按实际画面和对白安排配乐。");
  if (comic && soundtrack?.status === "blocked") return node("delivery",label,"blocked",reason(soundtrack,"声音 Cue 尚未满足条件。"));
  if (comic && ["needs_approval","approved"].includes(soundtrack?.status))
    return node("delivery",label,"needs_review","按画面和对白时间窗核对分段配乐与混音。",true,
      soundtrack.status==="approved"?"待混音":"配乐待确认");
  if (comic && soundtrack?.status!=="mixed" && Object.keys(s.project?.music ?? {}).length) {
    if (liveJob(jobs,["music_render","music_recover"])) return node("delivery",label,"running","本集配乐制作中。");
    if (s.music?.status==="blocked" || s.music?.reason || (s.music?.selected && s.music.selected.mode!=="instrumental"))
      return node("delivery",label,"needs_review","本集配乐记录或器乐类型需核对。",true,"配乐待核对");
    if (!s.music?.selected) return node("delivery",label,"pending","本集已声明配乐，尚未选定器乐音轨。",true,"待配乐");
  }
  if (comic) return node("delivery",label,"pending","视频质检已通过，等待正式选片与合成。",true,"待合成");
  const canCompose = list(s.next_actions).some(row=>row.action==="director_select_final");
  if (canCompose) return node("delivery",label,"needs_review","逐镜核对视频候选及批准音轨，明确选择后合成。",true);
  return node("delivery",label,"pending","逐镜选定视频后，使用批准音轨与新输出路径合成。");
}

function postStage(s,jobs) {
  if (liveJob(jobs,["postprocess_render"])) return node("post","后期与交付","running","本项目后期派生作业进行中。");
  const proof=deliveryProof(s);
  if (proof.currentFinal) return node("post","后期与交付","complete","最终创意版已通过独立验收，文件摘要与正式合成绑定已核验。");
  if (proof.blocked) return node("post","后期与交付","blocked","最终交付证据尚未核验；不影响已验证历史文件。");
  const exports = list(s.postprocess?.exports), deriv = list(s.postprocess?.derivatives);
  if (deriv.length) return node("post","后期与交付","needs_review",`${deriv.length} 条历史派生记录；需核验媒体和人工质检。`,true);
  if (exports.length) return node("post","后期与交付","pending","有历史导出记录；核验实际成片后才可选择后期方案。",true);
  if (s.postprocess?.status === "blocked") return node("post","后期与交付","blocked","派生证据不可安全读取。");
  return node("post","后期与交付","pending","等待正式成片；不默认超分或补帧。");
}

export function deriveTimeline(snapshot,jobs = [], kind = snapshot?.kind) {
  const s = snapshot ?? {};
  const comic = ["comic","animation"].includes(kind);
  const visual = visualStages(s,jobs,comic);
  const stages = comic ?
    [scriptStage(s),assetStage(s,jobs,true),dialogueStage(s),boardsStage(s,true),...visual,deliveryStage(s,jobs,true,visual[1].state==="complete"),postStage(s,jobs)] :
    [conceptStage(s),musicStage(s,jobs),assetStage(s,jobs,false),boardsStage(s,false),...visual,deliveryStage(s,jobs,false),postStage(s,jobs)];
  // Suggest an actual supported next step in script order, not a navigation lock.
  // Pending upstream work may coexist with already prepared later candidates.
  const next = stages.find(row=>row.state==="running") ??
    stages.find(row=>row.state==="blocked" || (row.state!=="complete" && row.actionable)) ??
    stages.find(row=>row.state==="unknown") ?? null;
  return {stages,next};
}

const DISPLAY = {
  script:["▤","场次 · 台词 · 旁白"],
  concept:["✎","主题 · 曲风 · 歌词"],
  music:["♫","听选定稿 · 节拍"],
  media:["▧","人物 · 场景 · 道具"],
  shots:["▣","镜头 · 机位 · 节奏"],
  dialogue:["◖","音色 · 实测时长"],
  stills:["▱","正式计划 · 选帧"],
  video:["▶","逐镜生成 · 质检"],
  delivery:["≋","批准音轨 · 合成"],
  post:["↗","核验 · 后期 · 交付"],
};

const observerNote = stage => stage.note
  .replace("请由导演 Agent 整理并登记本集台本。","本集尚无登记台本。")
  .replace("请核对原台本并明确回复 Agent。","剧本确认尚未记录。")
  .replace("已有作者音乐配方；请确认主题、曲风、词及目标时长。","已有音乐配方，创意确认尚未记录。")
  .replace("请由 Agent 整理音乐与视觉创意。","尚未登记音乐及视觉创意。")
  .replace("定稿后请修正实际音频时间轴。","当前定稿时间轴存在阻断。")
  .replace("编排并批准实际音轨的段落、节拍、乐句与字幕。","实际音轨时间轴尚未批准。")
  .replace("试听确认定稿后再编排时间轴。","歌曲定稿尚未记录。")
  .replace("生成原创候选或导入授权音轨；先定稿再做分镜。","尚无已定稿的授权音轨。")
  .replace("从可准备的素材开始。","等待素材任务推进。")
  .replace("前置：试听定稿，核对歌曲真实末帧与时间轴。","前置未满足：歌曲定稿及实际音轨时间轴。")
  .replace("核对镜长、机位、构图及提示词。","正式镜头设计尚未批准。")
  .replace("请登记镜号、时长与镜头提示。","镜号、时长及提示词尚未登记。")
  .replace("明确说话人、台词和音频时窗后核听批准。","说话人、台词或核验音频时窗尚缺。")
  .replace("需冻结并明确批准当前正式计划。","当前正式计划尚未冻结或批准。")
  .replace("先核查原作业，不重投。","原作业结果仍未核验。")
  .replace("按镜头生成并逐镜核对。","等待镜头产物及质检记录。")
  .replace("需核对正式计划与当前阶段。","正式计划状态尚未核验。")
  .replace("须核对当前成片与实际媒体摘要。","当前成片摘要尚未核验。")
  .replace("逐镜核对视频候选及批准音轨，明确选择后合成。","视频候选已具备选择条件，合成尚未完成。")
  .replace("试听批准 Cue、执行混音；不替代对白录音。","Cue 配乐尚待批准或混音；不替代对白。")
  .replace("逐镜选定视频后，使用批准音轨与新输出路径合成。","等待视频选择、已批准音轨及合成输出。")
  .replace("核验实际成片后才可选择后期方案。","实际成片核验及后期记录尚缺。")
  .replace("请核验台词录音、哈希与发声时间窗。","台词录音、哈希或发声时间窗尚未核验。")
  .replace("请重新核对已选择的正式首帧。","正式首帧绑定尚未核验。")
  .replace("请先完成需要的素材依赖与登记。","素材依赖或登记尚未满足。")
  .replace("请核对定稿音轨与实际时间轴。","定稿音轨或实际时间轴尚未核验。");
export function renderTimeline(model,view,viewer=false) {
  const {stages,next,readState} = model;
  const viewed = stages.find(row=>row.id===view);
  const comic = stages[0]?.id==="script";
  const awaiting=readState==="loading" || readState==="failed";
  const hint=readState==="loading" ? "正在读取制作进度" : readState==="failed" ? "制作进度读取失败" : "上次读取";
  const progress=readState==="loading" ?
    "正在读取"+(model.shotCount ? " "+model.shotCount+" 镜的" : "")+"素材和制作记录，完成后自动更新。" :
    readState==="recent" ? "正在后台读取最新记录，可以继续浏览。" :
    readState==="failed" ? "请点击右上角刷新，重新读取制作记录。" : "更新失败，以下状态来自上次成功读取的记录。";
  const subtitles = comic ? {shots:"台本 · 场景 · 表演",video:"动作 · 口型 · 连戏",delivery:"对白 · 配乐 · 混音"} :
    {media:"人物 · 场景 · 意象",shots:"段落 · 歌词 · 运镜",video:"节拍 · 连贯性",delivery:"音轨 · 画面 · 字幕"};
  return [
    e("header",{className:"timeline-top"},
      e("div",{},e("strong",{},comic?"漫剧制作时间线":"MV 制作时间线")),
      e("div",{className:"timeline-utilities"},
        e("button",{type:"button","data-view":"candidates","aria-current":view==="candidates"?"page":undefined},viewer?"候选对比":"集中审核"),
        e("button",{type:"button","data-view":"monitor","aria-current":view==="monitor"?"page":undefined},"生产监控"))),
    e("ol",{className:"production-rail"},stages.map((stage,index)=>
      e("li",{"data-stage-state":awaiting ? readState : stage.state},
        e("button",{type:"button","data-view":stage.id,"data-stage":stage.id,"aria-current":stage.id===view?"page":undefined,
          "aria-label":stage.label+"，"+(awaiting ? hint : (readState ? hint+" · " : "")+stage.statusText),
          title:awaiting ? hint : viewer?observerNote(stage):stage.note},
          e("span",{className:"stage-icon","aria-hidden":"true"},DISPLAY[stage.id]?.[0] ?? "·"),
          e("strong",{},stage.label),e("small",{className:"stage-subtitle"},subtitles[stage.id] ?? DISPLAY[stage.id]?.[1] ?? ""),
          awaiting ? null : e("small",{className:"stage-state"},stage.state==="complete" ? "✓ " : "",stage.statusText))))),
    readState ? e("div",{className:"timeline-viewed","data-read-state":readState},
      e("strong",{role:"status"},hint),e("small",{},progress),
      readState==="loading" || readState==="recent" ? e("small",{id:"timeline-elapsed","aria-hidden":"true"}) : null) :
    viewed && viewed.id!==next?.id ? e("div",{className:"timeline-viewed"},e("strong",{},"当前查看："+viewed.label+" · "+viewed.statusText),
      e("small",{},viewer?observerNote(viewed):viewed.note)) : null,
    next ? e("div",{className:"timeline-next",role:"status"},
      e("div",{},e("strong",{},viewer?`当前生产状态：${next.label} · ${next.statusText}`:`建议下一步：${next.label}`),e("p",{},viewer?observerNote(next):next.note)),
      next.id!==view ? e("button",{type:"button","data-view":next.id},"查看") : e("span",{className:"muted"},"正在查看")) : null,
  ].filter(Boolean);
}
