// Viewer-only layout. Production, approval and delivery still use the MV records.
import {element as e, empty, endpoint, formatTime, list, media, sectionTitle} from "./studio-dom.js";
import {deliveryProof} from "./studio-timeline.js";
import {exportPreview} from "./studio-monitor.js";
import {renderMusic} from "./studio-music.js";

export function filmPreview(snapshot) {
  const proof=deliveryProof(snapshot), final=proof.currentFinal;
  const master=final ? proof.formal.find(row=>row.export_id===final.export_id) : proof.currentFormal;
  const movie=final||master;
  if (movie?.verified && master?.cuts?.length && movie.frames && movie.fps && movie.size) {
    const shots=master.cuts.map(cut=>{
      const still=list(snapshot.production?.shots).find(s=>s.shot_id===cut.shot_id)?.visual_review_route?.director_source;
      const pick=list(master.selection).find(s=>s.shot_id===cut.shot_id);
      const video=pick && list(snapshot.candidates).find(c=>c.stage==="video" && c.shot_id===cut.shot_id &&
        c.attempt_id===pick.attempt_id && c.sha256===pick.artifact_sha256);
      return {...cut,still:still?.path && {...still,kind:"image"},video};
    });
    return {...movie,formal:true,video:{...movie,kind:"video"},shots,covers:list(movie.covers),
      audio:movie.remix_audio,manifest_sha256:movie.report_sha256||movie.sha256};
  }
  const d=snapshot?.delivery;
  return d?.preview_status==="verified" && d.preview?.verified===true ? d.preview : null;
}

const labels={concept:"创意与风格",music:"配乐与节奏",shots:"分镜",stills:"首帧",
  video:"镜头视频",delivery:"成片",post:"封面与交付"};
const subtitles={concept:"主题 · 光影",music:"试听 · 节拍",media:"人物 · 场景",shots:"画面 · 运镜",
  stills:"构图 · 色彩",video:"动作 · 衔接",delivery:"播放 · 切点",post:"封面 · 版本"};
const clock=seconds=>formatTime(seconds).replace(/\.00$/,"");

export function filmTimeline(model,snapshot,records) {
  if (records) return {...model,filmTitle:"小短片 · 正式制作记录"};
  const p=filmPreview(snapshot), count=list(snapshot?.shots).length;
  const notes=p ? {
    concept:snapshot.project?.creative_brief?.theme?"已有构思":null,music:p.audio?"已有配乐":null,shots:count+" 镜",
    stills:p.shots.length+"/"+count+" 张样片首帧",video:p.shots.length+"/"+count+" 镜样片",
    delivery:clock(p.frames/p.fps)+" 样片",post:p.covers.length?p.covers.length+" 张封面":null
  } : {};
  if (p?.formal) {
    const stills=p.shots.filter(s=>s.still).length, videos=p.shots.filter(s=>s.video).length;
    notes.stills=stills?stills+"/"+count+" 张首帧":null;
    notes.video=videos?videos+"/"+count+" 镜视频":null;
    notes.delivery=clock(p.frames/p.fps)+" 成片";
    notes.music=p.audio?"已换配乐":"已有配乐";
  }
  if (!p && snapshot?.delivery?.preview_status==="blocked") notes.delivery="样片失效";
  const stages=model.stages.filter(row=>row.id!=="media" || list(snapshot?.asset_tasks?.tasks).length ||
    snapshot?.asset_tasks?.status==="blocked" || row.state==="running" || row.state==="complete").map(row=>{
    const result={...row,label:labels[row.id]??row.label};
    // The default viewer represents verified available media. The formal
    // timeline retains its original gates and failures via the records toggle.
    if (p?.formal && notes[row.id] && row.state==="complete") {
      result.statusText=notes[row.id];
    } else if (!p?.formal && notes[row.id] && row.state!=="complete") {
      result.state=p?"sample":"blocked";
      result.statusText=notes[row.id];
      result.note=p?"已有样片成果。正式制作状态为「"+row.statusText+"」。":"样片文件或登记记录已变化。";
    }
    return result;
  });
  return {...model,stages,next:null,filmTitle:"小短片制作时间线",filmSubtitles:subtitles};
}

function filmPlayer(ctx,p) {
  const {projectId,snapshot}=ctx.state;
  const video=media(projectId,p.video,{preload:"none"});
  const poster=p.shots[0].still;
  video.setAttribute("poster",endpoint("/api/media",{project:projectId,path:poster.path,sha256:poster.sha256}));
  const names=new Map(list(snapshot.shots).map(row=>[row.shot_id,row.title||row.description]));
  const buttons=p.shots.map(row=>{
    const seconds=row.start_frame/p.fps;
    return e("button",{type:"button",className:"film-cut",on:{click:()=>{
      if (video.readyState===0) video.preload="metadata";
      video.currentTime=seconds;
    }}},media(projectId,row.still),
    e("span",{},e("small",{},"镜 "+String(row.shot_id).padStart(2,"0")),
      e("strong",{},names.get(row.shot_id)||"镜头画面")),
    e("time",{},clock(seconds)));
  });
  const highlight=()=>{
    const frame=Math.floor(video.currentTime*p.fps);
    const index=p.shots.findIndex(row=>row.start_frame<=frame && frame<row.end_frame);
    buttons.forEach((button,i)=>button.setAttribute("aria-current",i===index?"true":"false"));
  };
  video.ontimeupdate=highlight;
  video.onseeked=highlight;
  highlight();
  return e("section",{className:"panel film-screen","data-shape":p.size[1]>p.size[0]?"portrait":"wide"},
    e("div",{className:"media-frame"},video),
    e("div",{className:"film-cuts"},e("div",{className:"head-line"},e("h3",{},"镜头导航"),
      e("span",{className:"muted"},p.shots.length+" 镜 · "+clock(p.frames/p.fps))),
      buttons));
}

export function filmStage(ctx) {
  const {snapshot,projectId,view}=ctx.state;
  const p=filmPreview(snapshot);
  if (view==="concept") {
    const project=snapshot.project??{}, brief=project.creative_brief??{};
    const idea=[brief.theme,brief.perspective,brief.story,project.synopsis,project.description,project.theme,
      brief.style,brief.visual_direction,project.style_suffix,brief.edit_design].filter(t=>typeof t==="string" && t.trim());
    return e("div",{},sectionTitle(labels.concept),e("article",{className:"panel"},
      e("h3",{},snapshot.title),idea.length?idea.map(t=>e("p",{},t)):e("p",{className:"muted"},"暂无独立创意说明。"),
      list(snapshot.shots).map(row=>e("p",{},"镜 "+row.shot_id+" · "+(row.description||row.title||"待补充")))));
  }
  if (view==="delivery") {
    const proof=deliveryProof(snapshot);
    const formal=proof.currentFinal || proof.currentFormal;
    return e("div",{className:"production-view"},sectionTitle("成片",formal?"正式版本":p?"样片 · 文件已核验，尚未正式验收":null),
      formal && !p?.formal?exportPreview(ctx,false):null,
      p?(p.formal ? (p.shots.every(row=>row.still)?filmPlayer(ctx,p):exportPreview(ctx,false)) :
        formal?e("details",{className:"panel"},e("summary",{},"查看样片"),filmPlayer(ctx,p)):filmPlayer(ctx,p)):
        snapshot.delivery?.preview_status==="blocked"?empty("样片暂不可用","工程或文件已变化，请核对登记记录。"):
        formal?null:empty("暂无可播放成片","可在时间线查看分镜、首帧和镜头视频。"));
  }
  if (view==="post") {
    const versions=exportPreview(ctx,true);
    return e("div",{className:"production-view"},sectionTitle(labels.post),
      p?.covers.length?e("div",{className:"short-preview-grid"},p.covers.map(row=>
        e("figure",{className:"panel"},media(projectId,row),e("figcaption",{},row.name)))):empty("暂无已核验封面"),
      versions?e("details",{className:"panel"},e("summary",{},"正式交付版本"),versions):e("p",{className:"muted"},"暂无正式交付版本。"));
  }
  if (!p) return null;
  if (view==="music" && p.formal && p.audio)
    return e("div",{},sectionTitle(labels.music),e("section",{className:"panel"},e("h3",{},"成片配乐"),media(projectId,p.audio,{preload:"none"})),
      e("details",{className:"panel"},e("summary",{},"原配乐与制作记录"),renderMusic(ctx)));
  if (view==="music" && snapshot.music?.status==="approved" && p.audio)
    return e("div",{},renderMusic(ctx),e("details",{className:"panel"},e("summary",{},"样片配乐"),media(projectId,p.audio,{preload:"none"})));
  if (view==="music" && p.audio) return e("div",{className:"short-film-preview"},sectionTitle(labels.music),
    e("section",{className:"panel"},e("h3",{},"样片配乐"),media(projectId,p.audio,{preload:"none"})),
    e("details",{className:"panel"},e("summary",{},"其他候选与正式音乐记录"),renderMusic(ctx)));
  if (view!=="video" && view!=="stills") return null;
  if (!p.shots.every(row=>row.still && (view==="stills" || row.video))) return null;
  return e("div",{},sectionTitle(labels[view],(p.formal?"正式素材":"样片素材")+" · 点击镜号查看对应分镜"),
    e("div",{className:"short-preview-grid"},p.shots.map(row=>{
      const item=view==="video"?row.video:row.still;
      const player=media(projectId,item,{preload:"none"});
      if (view==="video") player.setAttribute("poster",endpoint("/api/media",{project:projectId,path:row.still.path,sha256:row.still.sha256}));
      return e("article",{className:"panel"},e("button",{type:"button",className:"button",on:{click:()=>ctx.showShot(row.shot_id)}},
        "镜 "+row.shot_id+" · "+clock(row.start_frame/p.fps)+" – "+clock(row.end_frame/p.fps)),player);
    })));
}
