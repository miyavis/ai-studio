import {button, details, element as e, formatTime, labeled, list, media, record, sectionTitle, selectInput, status, val} from "./studio-dom.js";
import {audioConfirm} from "./studio-audio-confirm.js";

const HASH = /^[a-f0-9]{64}$/;
const ID = /^[a-f0-9]{32}$/;
const ROLES = {op:"片头",ed:"片尾",theme:"主题",character:"角色动机",bgm:"场景配乐",ambience:"环境声",sfx:"镜头音效",silence:"有意留白"};
const valid = row => typeof row?.path === "string" && HASH.test(row.sha256 ?? "");
const asAudio = row => ({...row,relpath:row.path});

function addSounds(ctx, snap, assets) {
  const sources = list(snap.media).filter(row => row.kind === "audio" && !/^output\/(music|soundtrack)\//.test(row.path) && /\.(wav|flac|mp3)$/i.test(row.path));
  const candidates = list(snap.music?.candidates).filter(row => row.state === "ready" && !row.stale &&
    HASH.test(row.sha256 ?? "") && ID.test(row.candidate_id ?? ""));
  const source = selectInput([["","选择项目音频"], ...sources.map((r,i)=>[`source:${i}`,r.path]),
    ...candidates.map((r,i)=>[`candidate:${i}`,`音乐候选 · ${val(r.route_id)} · ${r.candidate_id.slice(0,8)}`])],"");
  let seriesSources=[];
  const seriesLoad=button("列出系列共用音频",async()=>{
    try {
      const origin=ctx.state.projectId;
      const response=await ctx.api("/api/soundtrack/series",{project:origin});
      if(ctx.state.projectId!==origin)return;
      seriesSources=list(response.audio);
      // Replace only the known series entries on repeat.
      source.replaceChildren(e("option",{value:"",text:"选择项目或系列音频"}),
        ...sources.map((r,i)=>e("option",{value:`source:${i}`,text:r.path})),
        ...candidates.map((r,i)=>e("option",{value:`candidate:${i}`,text:`音乐候选 · ${val(r.route_id)} · ${r.candidate_id.slice(0,8)}`})),
        ...seriesSources.map((r,i)=>e("option",{value:`series:${i}`,text:`系列共用 · ${r.path}`})));
      if(!seriesSources.length)ctx.notify("未找到该系列 audio/ 或 assets/audio/ 中的可用音频。","warn");
    } catch(err){ctx.notify(err.message,"bad");}
  });
  const assetId = e("input", {type:"text", placeholder:"theme-01 / rain_01 / footsteps 等唯一标识"});
  async function importAudio() {
    const id = assetId.value.trim();
    const [kind,index] = source.value.split(":");
    const row = (kind === "candidate" ? candidates : kind === "series" ? seriesSources : sources)[Number(index)];
    if (!/^[a-z0-9][a-z0-9_-]{0,63}$/.test(id) || !row) {ctx.notify("输入素材 ID，并选择本机音频或真实候选。", "warn");return;}
    try {
      const bound = kind === "candidate" ? row : await ctx.api(kind==="series"?"/api/soundtrack/series-source":"/api/music/source",
        {project:ctx.state.projectId,path:row.path});
      if (!HASH.test(bound.sha256 ?? "") || !bound.relpath || snap.revision !== ctx.state.snapshot.revision) return;
      audioConfirm(ctx,"核对声音素材",bound,"导入待审声音素材",[
        e("p",{},id), kind === "series" ? e("p",{},"明确从系列共用音频目录复制并固定此版本。") : null
      ].filter(Boolean),()=>ctx.run("action",kind === "candidate" ? {
        type:"soundtrack_import_candidate",asset_id:id,candidate_id:row.candidate_id,sha256:bound.sha256,authorized:true
      } : {type:"soundtrack_import_asset",asset_id:id,path:bound.relpath,sha256:bound.sha256,
        authorized:true,series:kind==="series"}, {revision:snap.revision}));
    } catch (err) {ctx.notify(err.message,"bad");}
  }
  return e("div", {className:"inline-fields"}, labeled("素材 ID",assetId),labeled("授权音频来源",source),
    seriesLoad, button("试听并导入",importAudio));
}

function assetCards(ctx,snap,assets) {
  return e("div",{className:"card-grid"},
    assets.slice(0,100).map(row=>e("article",{className:"candidate-card"},
      e("div",{className:"head-line"},e("h3",{},val(row.asset_id)),status(row.status)),
      valid(row)?media(ctx.state.projectId,{path:row.path,kind:"audio"},{sha256:row.sha256,preload:"none"}):null,
      e("p",{className:"muted"},formatTime(row.duration_seconds),row.source?.kind === "authorized-series-copy" ? " · 系列素材" : ""),
      !ctx.viewer&&row.status==="candidate"&&valid(row)?button("试听并批准版本",()=>audioConfirm(ctx,"批准声音素材",asAudio(row),
        "明确批准素材",[],()=>ctx.run("action",{type:"soundtrack_approve_asset",asset_id:row.asset_id,sha256:row.sha256},
        {revision:snap.revision}))):null)));
}

function editCues(ctx,snap,assets) {
  const authored=record(snap.project?.production?.soundtrack);
  const approved=assets.filter(row=>row.status==="approved"&&valid(row));
  const enabled=e("input",{type:"checkbox",checked:authored.enabled ?? true});
  const db=(value, fallback)=>e("input",{type:"number",step:"0.5",value:String(value ?? fallback)});
  const gainFields={duck_db:db(authored.duck_db,-12),dialogue_gain_db:db(authored.dialogue_gain_db,0),master_gain_db:db(authored.master_gain_db,-3)};
  const host=e("div",{className:"row-list"});const rows=[];
  function add(old={}) {
    if(rows.length>=128)return;
    const id=e("input",{type:"text",value:old.id ?? ""});
    const role=selectInput(Object.entries(ROLES),old.role ?? "bgm");
    const sources=[["","选择已批准素材"], ...(snap.music?.selected ? [["selected","当前锁定歌曲"]] : []),
      ...approved.map((a,i)=>[`asset:${i}`,`${a.asset_id} · ${a.sha256.slice(0,8)}`])];
    const index=approved.findIndex(a=>a.asset_id===old.source?.asset_id&&a.sha256===old.source?.sha256);
    if(old.source?.asset_id && index<0) sources.push(["stale","原素材版本已无效"]);
    const source=selectInput(sources,old.source?.selected ? "selected" : index<0?(old.source?.asset_id?"stale":""):`asset:${index}`);
    function number(key, fallback) {return e("input",{type:"number",step:"any",value:String(old[key] ?? fallback)});}
    const nums={start_seconds:number("start_seconds",0),end_seconds:number("end_seconds",4),
      offset_seconds:number("offset_seconds",0),gain_db:number("gain_db",-14),
      fade_in_seconds:number("fade_in_seconds",0.2),fade_out_seconds:number("fade_out_seconds",0.2)};
    const scene=e("input",{type:"text",value:old.scene_id??""});
    const shot=e("input",{type:"number",step:"1",value:old.shot_id==null?"":String(old.shot_id)});
    const more=e("div",{className:"inline-fields"},labeled("音源",source),labeled("源偏移秒",nums.offset_seconds),
      labeled("音量 dB",nums.gain_db),labeled("淡入秒",nums.fade_in_seconds),labeled("淡出秒",nums.fade_out_seconds));
    function update(){more.hidden=role.value==="silence";}
    role.addEventListener("change",update);update();
    const entry=e("article",{className:"panel"},e("div",{className:"inline-fields"},
      labeled("Cue ID",id),labeled("用途",role),labeled("起秒",nums.start_seconds),labeled("止秒",nums.end_seconds),
      labeled("场次（可选）",scene),labeled("镜号（音效必须填写）",shot)),
      more,button("移除此 Cue",()=>{rows.splice(rows.findIndex(x=>x.entry===entry),1);entry.remove();}));
    rows.push({entry,read:()=>{
      const numberValue=key=>{const raw=nums[key].value.trim(),n=Number(raw);
        if(!raw||!Number.isFinite(n))throw Error("Cue 时间与音量需有效数字");return n;};
      const cue={id:id.value.trim(),role:role.value,start_seconds:numberValue("start_seconds"),end_seconds:numberValue("end_seconds")};
      if(scene.value.trim())cue.scene_id=scene.value.trim();
      if(shot.value.trim()) {const n=Number(shot.value);if(!Number.isInteger(n)||n<1)throw Error("镜号无效");cue.shot_id=n;}
      if(role.value!=="silence") {
        if(source.value==="selected")cue.source={selected:true};
        else {const chosen=approved[Number(source.value.split(":")[1])];
          if(!chosen||!source.value.startsWith("asset:"))throw Error("请选择当前批准的音源");
          cue.source={asset_id:chosen.asset_id,sha256:chosen.sha256};}
        for(const key of ["offset_seconds","gain_db","fade_in_seconds","fade_out_seconds"])cue[key]=numberValue(key);
      }
      return cue;
    }});
    host.append(entry);
  }
  if(list(authored.cues).length>128){ctx.notify("Cue 超出网页编辑上限，请用导演台 CLI。","warn");return;}
  list(authored.cues).forEach(add);
  const submit=button("校验并保存 Cue 草稿",async()=>{
    try{
      const gains=Object.fromEntries(Object.entries(gainFields).map(([k,input])=>{
        const n=Number(input.value);if(!input.value.trim()||!Number.isFinite(n))throw Error("音量参数无效");return [k,n];}));
      if(await ctx.run("action",{type:"edit_soundtrack",settings:{enabled:enabled.checked,...gains,cues:rows.map(r=>r.read())}},
        {revision:snap.revision,message:"Cue 草稿已保存；请核对计划后明确批准。"}))ctx.closeDialog();
    }catch(err){ctx.notify(err.message,"warn");}
  },{primary:true});
  ctx.openDialog("编辑声音 Cue 时间轴",[
    e("p",{className:"muted"},"以节目时间轴为准。不同镜头间连续配乐可用同一 Cue，避免每次切镜重复生成音乐；有意留白会压静重叠的配乐与音效，但不会删除对白。"),
    e("label",{className:"check-row"},enabled,"启用声音设计"),
    e("div",{className:"inline-fields"},labeled("对白时压低音乐 dB",gainFields.duck_db),
      labeled("对白增益 dB",gainFields.dialogue_gain_db),labeled("母带增益 dB",gainFields.master_gain_db)),
    host, e("div",{className:"actions"},button("添加 Cue",()=>add()),submit)
  ]);
}

function cuePreview(plan) {
  if (!plan || !Number.isFinite(plan.sample_rate) || plan.sample_rate <= 0) return null;
  const mark=sample=>Number.isFinite(sample)?formatTime(sample/plan.sample_rate):"未标注";
  return e("div",{className:"timeline-layout section-gap"},
    e("article",{className:"panel"},e("h3",{},"声音 Cue"),
      e("ol",{className:"timeline"},list(plan.cues).map(row=>e("li",{},
        e("time",{},mark(row.start_sample),"–",mark(row.end_sample)),
        e("span",{},val(ROLES[row.role] ?? row.role)," · ",val(row.id)))))),
    e("article",{className:"panel"},e("h3",{},"对白压低与留白窗"),
      e("ol",{className:"timeline"},[...list(plan.duck_windows).map(row=>["压低配乐",row]),
        ...list(plan.silence_windows).map(row=>["配乐/音效留白",row])].map(([label,window])=>
          e("li",{},e("time",{},mark(window[0]),"–",mark(window[1])),e("span",{},label))))));
}

export function soundtrackControls(ctx,snap) {
  if(snap.kind !== "comic")return null;
  const design=record(snap.soundtrack);
  const timeline=record(design.timeline),assets=list(design.assets);
  const enabled=snap.project?.production?.enabled===true;
  const pid=timeline.plan_id;
  const mix=timeline.mix;
  return e("section",{className:"panel section-gap"},sectionTitle("声音素材与 Cue 配乐",ctx.viewer?"查看已登记的场景音乐、角色主题、片头片尾、音效、留白及混音记录。":"场景音乐、角色主题、片头片尾、音效和留白。独立版本审核，不覆盖原音轨。"),
    ctx.viewer?null:addSounds(ctx,snap,assets),assetCards(ctx,snap,assets),
    e("div",{className:"tag-row section-gap"},status(timeline.status),e("span",{},val(timeline.reason ?? design.reason,"当前时间轴"))),
    cuePreview(timeline.plan), details("当前声音计划",timeline.plan,{open:true}),
    valid(mix)?e("div",{className:"media-frame audio"},media(ctx.state.projectId,{path:mix.path,kind:"audio"},{sha256:mix.sha256})):null,
    mix?.metrics?details("实际混音响度与峰值核验",mix.metrics):null,
    ctx.viewer?null:e("div",{className:"actions"},button("编辑 Cue 时间轴",()=>editCues(ctx,snap,assets),{disabled:!enabled}),
      timeline.status==="needs_approval"&&HASH.test(pid??"")?button("明确批准配乐计划",()=>ctx.ask("核对声音设计后批准？","只批准本版本及所选的确切声音素材。","批准当前计划",()=>ctx.run("action",{type:"soundtrack_approve",plan_id:pid},{revision:snap.revision}))):null,
      timeline.status==="approved"&&HASH.test(pid??"")?button("生成本地混音",()=>ctx.ask("按此批准计划混音？","只处理已有批准音频，不生成新音乐，不覆盖原素材。","生成混音",()=>ctx.run("jobs",{type:"soundtrack_mix",plan_id:pid},{revision:snap.revision,stateRevision:snap.state_revision})),{primary:true}):null));
}
