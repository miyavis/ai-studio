// Local-only camera sandbox. No writes, new requests, or media generation.
import {element as e, button, list} from "./studio-dom.js";

const palette = ["#9aafff","#f0ba80","#72d4bf","#dc9adc"];
const add = (a,b) => a.map((n,i) => n+b[i]);
const sub = (a,b) => a.map((n,i) => n-b[i]);
const mul = (a,k) => a.map(n => n*k);
const dot = (a,b) => a.reduce((s,n,i) => s+n*b[i],0);
const unit = a => mul(a,1/Math.hypot(...a));
const cross = ([a,b,c],[d,f,g]) => [b*g-c*f,c*d-a*g,a*f-b*d];
const vec = p => Array.isArray(p) && p.length===3 && p.every(Number.isFinite);
const rad = n => n*Math.PI/180;

export function projector(camera,w,h,near,far) {
  const forward = unit(sub(camera.target,camera.position));
  const right = unit(cross(forward,Math.abs(forward[2])<.999999 ? [0,0,1] : [0,1,0]));
  const up = cross(right,forward), a=rad(camera.roll_deg??0), c=Math.cos(a), s=Math.sin(a);
  const focal = w*camera.focal_length_mm/camera.sensor_width_mm;
  return point => {
    const v = sub(point,camera.position), z = dot(v,forward);
    if (!(z>=near && z<=far)) return null;
    const x = dot(v,right), y=dot(v,up);
    return [w/2+focal*(c*x-s*y)/z,h/2-focal*(s*x+c*y)/z,z,focal/z];
  };
}

function line(ctx,a,b,color,thickness=2) {
  if (!a || !b) return;
  ctx.beginPath(); ctx.strokeStyle=color; ctx.lineWidth=thickness; ctx.lineCap="round";
  ctx.moveTo(a[0],a[1]); ctx.lineTo(b[0],b[1]); ctx.stroke();
}
function disc(ctx,p,r,color) {
  if (!p) return;
  ctx.beginPath(); ctx.arc(p[0],p[1],r,0,2*Math.PI); ctx.fillStyle=color; ctx.fill();
}
function label(ctx,p,text,color) {
  ctx.fillStyle=color; ctx.font="600 16px system-ui"; ctx.textAlign="center";
  ctx.fillText(text,p[0],p[1],138);
}
function box(ctx,project,o) {
  const pts = Array.from({length:8},(_,i) =>
    project(o.center.map((v,j)=>v+((i>>j)&1 ? .5 : -.5)*o.size[j])));
  pts.forEach((p,i)=>{for (const d of [1,2,4]) if (!(i&d)) line(ctx,p,pts[i+d],"#64748c",2);});
}
const limbs = [["nose","neck"],...["left","right"].flatMap(side =>
  [["neck","shoulder"],["shoulder","elbow"],["elbow","wrist"],["neck","hip"],
   ["hip","knee"],["knee","ankle"]].map(([a,b])=>[a==="neck"?a:side+"_"+a,side+"_"+b]))];

function joints(actor) {
  if (actor.joints) return actor.joints;
  const t=rad(actor.facing_deg??0), h=actor.height??1.7;
  const sitting=actor.pose==="seated", walk=actor.pose==="walking", shift=sitting ? .23 : 0;
  const point=(x,y,z)=>add(actor.position,mul([Math.cos(t)*x+Math.sin(t)*y,Math.cos(t)*y-Math.sin(t)*x,z],h));
  const out={nose:point(0,.065,.925-shift),neck:point(0,0,.84-shift)};
  for (const k of [-1,1]) {
    const side=k>0?"right_":"left_";
    out[side+"shoulder"]=point(k*.125,0,.81-shift);
    out[side+"elbow"]=point(k*.16,.01-(walk?k*.06:0),.63-shift);
    out[side+"wrist"]=point(k*.17,.025-(walk?k*.11:0),.47-shift);
    out[side+"hip"]=point(k*.075,0,.52-shift);
    out[side+"knee"]=point(k*.08,sitting ? .2 : .013+(walk?(k>0 ? .09 : -.06):0),sitting ? .28 : .285);
    out[side+"ankle"]=point(k*.095,sitting ? .2 : (walk?(k>0 ? .16 : -.14):0),.045);
  }
  return out;
}
const center = a => a.position ?? a.joints.neck ?? Object.values(a.joints)[0];

function draw(frame,top,camera,scene) {
  const {width:w,height:h}=frame, view=frame.getContext("2d"), map=top.getContext("2d");
  const project=projector(camera,w,h,scene.near??.1,scene.far??30);
  const {actors,objects}=scene;
  view.fillStyle="#101621"; view.fillRect(0,0,w,h);
  for(let i=-8;i<=8;i++) for(let j=-8;j<8;j++) {
    line(view,project([i,j,0]),project([i,j+1,0]),"#273446",1);
    line(view,project([j,i,0]),project([j+1,i,0]),"#273446",1);
  }
  objects.forEach(o=>box(view,project,o));
  const cast=actors.map((actor,i)=>({actor,color:palette[i%palette.length]}));
  cast.sort((a,b)=>Math.hypot(...sub(center(b.actor),camera.position))-Math.hypot(...sub(center(a.actor),camera.position)));
  for (const {actor,color} of cast) {
    const pts=joints(actor), get=k=>pts[k] && project(pts[k]);
    for (const [a,b] of limbs) {
      const p=get(a), q=get(b);
      if (p && q) line(view,p,q,color,Math.min(80,Math.max(2,p[3]*(actor.height??1.7)*.038)));
    }
    const head=get("nose");
    if (head) {
      const r=Math.min(190,head[3]*(actor.height??1.7)*.065);
      disc(view,head,r,color); label(view,[head[0],head[1]-r-9],actor.id,color);
    }
    for (const point of Object.values(pts)) disc(view,project(point),3,"#e1edff");
  }
  for(const k of [1/3,2/3]) {
    line(view,[0,h*k],[w,h*k],"#ffffff21",1);
    line(view,[w*k,0],[w*k,h],"#ffffff21",1);
  }
  const {position:eye,target}=camera, {width:mw,height:mh}=top;
  const radius=Math.max(2,...[eye,...actors.map(center),...objects.map(o=>o.center)]
    .map(p=>Math.hypot(...sub(p,target).slice(0,2))));
  const scale=(Math.min(mw,mh)/2-36)/radius;
  const xy=p=>[mw/2+(p[0]-target[0])*scale,mh/2-(p[1]-target[1])*scale];
  map.fillStyle="#101621";map.fillRect(0,0,mw,mh);
  const origin=xy(eye), aim=xy(target);
  const angle=Math.atan2(aim[1]-origin[1],aim[0]-origin[0]);
  const half=Math.atan(camera.sensor_width_mm/(2*camera.focal_length_mm));
  map.fillStyle="#93b4ff20";map.beginPath();map.moveTo(...origin);
  map.arc(...origin,Math.hypot(...sub(aim,origin))+scale,angle-half,angle+half);map.fill();
  line(map,origin,aim,"#7290c0");disc(map,origin,7,"#d2dcec");label(map,[origin[0],origin[1]+24],"机位","#d2dcec");
  if(camera.dialogue_axis?.length===2 && camera.dialogue_axis.every(vec))
    line(map,...camera.dialogue_axis.map(xy),"#e48c76");
  for(const o of objects) {
    const [x,y]=xy(o.center);
    map.strokeStyle="#64748c";map.strokeRect(x-o.size[0]*scale/2,y-o.size[1]*scale/2,o.size[0]*scale,o.size[1]*scale);
  }
  // Separate labels for nearby marks, including a dialogue close-up on a shared axis.
  const occupied=[];
  actors.forEach((actor,i)=>{
    const p=xy(center(actor)), color=palette[i%palette.length], a=rad(actor.facing_deg??0);
    disc(map,p,9,color);
    if(!actor.joints) line(map,p,add(p,[Math.sin(a)*18,-Math.cos(a)*18]),color,3);
    const halfLabel=Math.min(69,8*actor.id.length+8);
    const x=Math.max(halfLabel,Math.min(mw-halfLabel,p[0]));
    const free=y=>y>=18 && y<=mh-6 && !occupied.some(o=>
      Math.abs(o.x-x)<o.halfLabel+halfLabel && Math.abs(o.y-y)<20);
    const y=Array.from({length:actors.length+1},(_,j)=>[p[1]-22*(1+j),p[1]+30+22*j])
      .flat().find(free) ?? p[1]-22;
    occupied.push({x,y,halfLabel});
    label(map,[x,y],actor.id,color);
  });
}

export function stagePanel(shot,prod) {
  const host=e("details",{className:"stage-panel"},e("summary",{},"3D 导演台 · 构图预演"));
  const container=e("div",{className:"stage-body"});
  host.append(container);
  let ready=false;
  function build() {
    const spec=shot.production??{}, cam=spec.camera??{}, raw=spec.previs;
    if (Boolean(cam.position)!==Boolean(cam.target)) throw Error("incomplete camera");
    const camera={focal_length_mm:50,sensor_width_mm:36,position:[0,-4,1.3],target:[0,0,1],...cam};
    const ids=shot.no_anchor ? [] : list(shot.cast);
    const fallback=ids.slice(0,12).map((id,i)=>({id,position:[(i-(Math.min(12,ids.length)-1)/2)*.85,0,0],facing_deg:180}));
    const scene=JSON.parse(JSON.stringify(raw??{actors:fallback}));
    scene.actors??=[]; scene.objects??=[];
    const canvas=scene.canvas??spec;
    const width=canvas.width??shot.width??prod?.width??720, height=canvas.height??shot.height??prod?.height??1280;
    if (!vec(camera.position)||!vec(camera.target)||Math.hypot(...sub(camera.position,camera.target))<1e-6 ||
        ![width,height,camera.focal_length_mm,camera.sensor_width_mm].every(v=>Number.isFinite(v)&&v>0) ||
        !Number.isFinite(camera.roll_deg??0) || !Number.isFinite(scene.near??.1) ||
        !Number.isFinite(scene.far??30) || (scene.near??.1)<=0 || (scene.far??30)<=(scene.near??.1) ||
        !Array.isArray(scene.actors)||!Array.isArray(scene.objects)||scene.actors.length>12||scene.objects.length>32||
        !scene.actors.every(a=>typeof a?.id==="string" && Number.isFinite(a.facing_deg??0) &&
            Number.isFinite(a.height??1.7) && (a.height??1.7)>0 && (a.joints?
            Object.values(a.joints).length>0 && Object.values(a.joints).every(vec):vec(a.position)))||
        !scene.objects.every(o=>vec(o?.center)&&vec(o?.size)&&o.size.every(n=>n>0))) throw Error("invalid");
    const max=Math.max(width,height);
    const frame=e("canvas",{width:Math.max(1,Math.round(720*width/max)),height:Math.max(1,Math.round(720*height/max)),"aria-label":"透视取景器"});
    const top=e("canvas",{width:480,height:352,"aria-label":"站位俯视图"});
    const output=e("pre",{className:"stage-output"}), controls=e("div",{className:"stage-controls"});
    const refresh=()=>{
      draw(frame,top,camera,scene);
      output.textContent=JSON.stringify({camera,previs:scene},(_,v)=>typeof v==="number"?Number(v.toFixed(6)):v,2);
    };
    const slider=(name,initial,min,max,step,change,suffix="")=>{
      const value=e("output",{},String(initial)+suffix);
      const input=e("input",{type:"range",min,max,step,value:initial,"aria-label":name,
        on:{input:ev=>{const n=Number(ev.target.value);value.textContent=String(n)+suffix;change(n);refresh();}}});
      controls.append(e("label",{},name,value,input));
    };
    const offset=sub(camera.position,camera.target), dist=Math.hypot(...offset);
    let orbit=0, pitch=Math.asin(offset[2]/dist), distance=dist;
    const rotate=()=>{
      const a=Math.atan2(offset[1],offset[0])+rad(orbit), r=distance*Math.cos(pitch);
      camera.position=add(camera.target,[r*Math.cos(a),r*Math.sin(a),distance*Math.sin(pitch)]);
    };
    slider("环绕",0,-180,180,1,n=>{orbit=n;rotate();},"°");
    slider("俯仰",Number((pitch*180/Math.PI).toFixed(1)),-90,90,.1,n=>{pitch=rad(n);rotate();},"°");
    slider("机距",Number(dist.toFixed(2)),.01,Math.max(20,Math.ceil(dist)),.01,n=>{distance=n;rotate();}," m");
    slider("焦距",camera.focal_length_mm,12,150,.5,n=>camera.focal_length_mm=n," mm");
    for(const actor of scene.actors) if(!actor.joints) {
      const base=[...actor.position];
      for(const i of [0,1]) slider(actor.id+(i?" · 前后":" · 左右"),0,-4,4,.05,n=>actor.position[i]=base[i]+n," m");
      slider(actor.id+" · 朝向",actor.facing_deg??0,-360,360,1,n=>actor.facing_deg=n,"°");
    }
    container.replaceChildren(e("div",{className:"stage-grid"},
      e("figure",{},frame,e("figcaption",{},"取景器 · "+width+" × "+height)),
      e("div",{},e("figure",{},top,e("figcaption",{},"俯视 · 水平视场示意")),controls)),
      e("div",{className:"stage-actions"},e("small",{},raw&&cam.position?"仅在本页试调，原工程不变":"含临时机位或站位 · 未绑定工程"),
        button("复位",build,{className:"button compact"})),
      e("details",{},e("summary",{},"查看试调参数"),output));
    refresh();
  }
  host.addEventListener("toggle",()=>{
    if (!host.open || ready) return;
    try { build(); ready=true; }
    catch {container.replaceChildren(e("p",{className:"muted"},"无法预演，请检查机位、画幅和站位参数。"));}
  });
  return host;
}
