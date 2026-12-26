import {button,details,element as e,labeled,list,media,sectionTitle,selectInput,val} from "./studio-dom.js";
const HASH=/^[a-f0-9]{64}$/;
export function postprocessControls(ctx,snapshot) {
  const data=snapshot.postprocess??{};
  const exports=list(data.exports).filter(row=>HASH.test(row.export_id??""));
  if(!exports.length&&!list(data.derivatives).length)return null;
  const source=selectInput(exports.map(row=>[row.export_id,val(row.source)]),exports[0]?.export_id);
  const preview=e("div",{className:"media-frame"});
  const selectPreview=()=>{
    const item=exports.find(row=>row.export_id===source.value);
    const player=item&&typeof item.source==="string"&&HASH.test(item.source_sha256??"")?
      media(ctx.state.projectId,{path:item.source,kind:"video"},{sha256:item.source_sha256,preload:"none"}):null;
    preview.replaceChildren(...(player?[player]:[]));
  };
  source.addEventListener("change",selectPreview);selectPreview();
  const profile=selectInput([["source","原分辨率"],["1080p","1080p"],["2k","2K"],["4k","4K"]],"1080p");
  const fps=selectInput([["source","原帧率"],["48","48 fps"],["60","60 fps"]],"source");
  const destination=e("input",{type:"text",value:"output/高清成片_01.mp4"});
  const prepare=button("核验成片并生成加工计划",async()=>{
    const item=exports.find(row=>row.export_id===source.value);
    if(!item)return;
    const rate=fps.value==="source"?"source":Number(fps.value);
    const payload={export_id:item.export_id,profile:profile.value,fps:rate,
      method:rate==="source"?"lanczos":"motion",destination:destination.value.trim()};
    const frozen=await ctx.run("action",{type:"postprocess_plan",...payload},{revision:snapshot.revision,quiet:true});
    if(!frozen||!HASH.test(frozen.plan_id??""))return;
    ctx.openDialog("确认成片派生方案",[
      e("p",{},"仅基于已交付且经过当前摘要和媒体验证的成片。空间放大为普通 Lanczos 重采样，不声称生成真实细节；高帧率使用运动估计插值，需要人工检查伪影。"),
      details("当前精确计划",frozen,{open:true}),
      button("执行已核验派生计划",async()=>{
        // Re-read job state revision after the preview. Native plan_id
        // independently binds source digest, parameters and destination.
        const current=ctx.state.snapshot;
        if(await ctx.run("jobs",{type:"postprocess_render",...payload,plan_id:frozen.plan_id},
          {revision:snapshot.revision,stateRevision:current?.state_revision}))ctx.closeDialog();
      },{primary:true})]);
  },{disabled:!exports.length});
  return e("section",{className:"panel section-gap"},sectionTitle("最终成片派生",ctx.viewer?"已有正式导出及派生视频的预览记录。":"独立输出超分尺寸或插帧成片；保留原始导出，不覆盖。"),
    exports.length?e("div",{className:"inline-fields"},labeled(ctx.viewer?"历史正式导出记录（选择预览）":"历史正式导出记录（选择后复核）",source),
      ctx.viewer ? null : [labeled("分辨率",profile),labeled("帧率",fps),labeled("新输出文件",destination),prepare]):null,
    exports.length?preview:null,
    list(data.derivatives).slice(0,25).map(row=>e("article",{className:"job"},e("h3",{},val(row.destination)),
      typeof row.destination==="string"&&HASH.test(row.sha256??"") ?
        media(ctx.state.projectId,{path:row.destination,kind:"video"},{sha256:row.sha256,preload:"none"}):null,
      e("p",{className:"muted"},"历史派生记录；播放时核验实际文件摘要。"))));
}
