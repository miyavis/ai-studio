"""Immutable storyboard documents, local media copies and offline player."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

from ai_studio.core.media.publication import publish_tree
from .storyboard_assets import _hash_file


def _copy_asset(source: Path, directory: Path, approved_hash=None) -> str:
  digest = _hash_file(source)
  if approved_hash and approved_hash != digest:
    raise ValueError("复制前已选素材已变化，请重新审核")
  name = digest + source.suffix.lower()
  dest = directory / name
  # Content-addressed immutable assets; never overwrite an existing differing file.
  if dest.is_symlink():
    raise ValueError(f"拒绝写入符号链接：{dest.name}")
  if dest.exists():
    if not dest.is_file() or _hash_file(dest) != digest:
      raise ValueError(f"已有预览资产内容冲突：{dest.name}")
  else:
    fd, temp_name = tempfile.mkstemp(prefix=".asset-", dir=directory)
    os.close(fd)
    temp = Path(temp_name)
    try:
      shutil.copyfile(source, temp)
      if _hash_file(temp) != digest:
        raise RuntimeError("复制期间源文件已变化，请重新导出预览")
      os.replace(temp, dest)
    finally:
      temp.unlink(missing_ok=True)
  return "assets/" + name


def _write_text(path: Path, text: str):
  if path.is_symlink():
    raise ValueError(f"拒绝写入符号链接：{path.name}")
  fd, name = tempfile.mkstemp(prefix=".storyboard-", dir=path.parent)
  temp = Path(name)
  try:
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
      fh.write(text)
    os.replace(temp, path)
  finally:
    temp.unlink(missing_ok=True)


def _documents(timeline, review_id=None):
  # Canonical UTF-8 bytes let the CLI verify the same page the reviewer opens.
  encoded = json.dumps(timeline, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False)
  safe = encoded.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
  if review_id is None:
    banner = "草稿预演（仅供对照；不是正式审批页面）"
  else:
    banner = ("正式分镜审核版本：" + review_id +
              "<br>请在完整查看此版本后运行：<code>python -m ai_studio.cli.review_shots "
              "&lt;工程目录&gt; approve-storyboard " + review_id + "</code>")
  return {
      "timeline.json": encoded + "\n",
      "continuity.json": json.dumps(timeline["continuity"], ensure_ascii=False, indent=2,
                                    sort_keys=True, allow_nan=False) + "\n",
      "index.html": _HTML.replace("<!--__REVIEW__-->", banner, 1).replace("/*__TIMELINE__*/", safe, 1),
  }


def _text_hash(value):
  return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _serialize(value):
  return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


@dataclass
class FormalStoryboard:
  """Expected contents calculated from the live production inputs, never from a saved page."""
  review_id: str
  folder: Path
  documents: dict
  sources: dict
  checksums: dict

  @property
  def record(self):
    return {"version": 2, "review_id": self.review_id, "manifest_sha256": self.checksums["manifest.json"]}

  def verify(self):
    # Do not read file names from on-disk metadata. Snapshot identity and every
    # expected byte (including the embedded player and assets) must match.
    if self.folder.is_symlink() or (self.folder / "assets").is_symlink():
      raise ValueError("正式分镜版本无效：审核文件不可使用符号链接")
    for name, expected in self.checksums.items():
      path = self.folder / name
      if path.is_symlink() or not path.is_file() or _hash_file(path) != expected:
        raise ValueError(f"正式分镜版本损坏或缺失（{name}）；请移走该版本目录后重新运行生产线")

  def publish(self):
    # Build privately, then atomically publish an immutable version. Other
    # reviewers never see a half-written HTML/timeline/image combination.
    if not self.folder.exists():
      parent = self.folder.parent
      parent.mkdir(parents=True, exist_ok=True)
      with tempfile.TemporaryDirectory(prefix=".stage-", dir=parent) as stage:
        # Rename a child, not the TemporaryDirectory itself (Windows cleanup).
        folder = Path(stage) / "snapshot"
        assets = folder / "assets"
        assets.mkdir(parents=True)
        for name, source in self.sources.items():
          actual = _copy_asset(source, assets, self.checksums[name])
          if actual != name:
            raise ValueError("正式分镜素材在导出时发生变化，请重新审核")
        for name, content in self.documents.items():
          _write_text(folder / name, content)
        try:
          publish_tree(folder, self.folder)
        except OSError:
          # Another process may have published the identical revision.
          if not self.folder.is_dir():
            raise
    self.verify()


_HTML = r"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Storyboard</title>
<style>
:root{color-scheme:dark;font-family:system-ui,sans-serif;background:#141820;color:#e9eef8}
body{max-width:1100px;margin:2rem auto;padding:0 1rem} h1{margin-bottom:.5rem}
#stage{height:min(54vh,520px);background:#252c39;display:grid;place-items:center;position:relative;border-radius:12px;overflow:hidden}
#stage img{width:100%;height:100%;object-fit:contain}#empty{position:absolute;color:#aab7c8}
.controls{display:flex;gap:.7rem;align-items:center;margin:1rem 0;flex-wrap:wrap}button{background:#344359;color:white;padding:.6rem 1rem;cursor:pointer;border:0;border-radius:6px}
input[type=range]{flex:1;min-width:150px}#timeline{display:grid;grid-template-columns:repeat(auto-fill,minmax(145px,1fr));gap:.6rem}
.shot{text-align:left;padding:.6rem;background:#253046;min-height:72px}.shot.active{outline:2px solid #7cd5b6}
.shot img{display:block;width:100%;height:85px;object-fit:contain}.minor{color:#abbad0;white-space:pre-wrap}
.error{color:#ffb4ad}
</style></head><body>
<p class="minor" style="overflow-wrap:anywhere"><!--__REVIEW__--></p>
<h1 id="title"></h1><p id="subtitle" class="minor"></p>
<div id="stage"><img id="frame" alt="" hidden><span id="empty">缺少首帧（本镜保留时长）</span></div>
<div class="controls"><button id="play" type="button">播放</button><input id="seek" type="range" min="0" step="0.01" value="0" aria-label="时间轴"><span id="clock"></span></div>
<div id="current"></div><p id="action" class="minor"></p><p id="audio-status" class="minor"></p>
<div id="timeline"></div><h2>连续性检查</h2><ul id="issues"></ul>
<script type="application/json" id="data">/*__TIMELINE__*/</script>
<script>
"use strict";
const data=JSON.parse(document.getElementById("data").textContent);
const el=id=>document.getElementById(id);
el("title").textContent=data.title;
el("subtitle").textContent=data.shots.length+" 镜 · "+data.total_duration.toFixed(2)+" 秒";
const range=el("seek"), frame=el("frame"), clock=el("clock"), play=el("play");
const audio=data.audio?new Audio(data.audio):null;
range.max=data.total_duration;
let t=0, running=false, start=0, stamp=0, active=-1, raf=0, mediaClock=false, generation=0;
const buttons=data.shots.map((s,index)=>{
  const b=document.createElement("button");
  b.className="shot"; b.type="button";
  if(s.image){const i=document.createElement("img");i.src=s.image;i.alt="";i.loading="lazy";b.appendChild(i);}
  b.appendChild(document.createTextNode("镜 "+s.shot_id+" · "+s.duration.toFixed(2)+"s"));
  b.addEventListener("click",()=>seek(s.start));el("timeline").appendChild(b);return b;
});
for(const issue of data.continuity.issues){
  const li=document.createElement("li");
  li.textContent=(issue.shot_id===null?"":("镜 "+issue.shot_id+": "))+issue.message;
  if(issue.severity==="error")li.className="error";el("issues").appendChild(li);
}
function draw(){
  range.value=t;clock.textContent=t.toFixed(2)+" / "+data.total_duration.toFixed(2)+"s";
  let i=data.shots.findIndex(s=>t<s.end);if(i<0)i=data.shots.length-1;
  if(i===active)return;active=i;const s=data.shots[i];
  if(s.image){frame.src=s.image;frame.hidden=false;el("empty").hidden=true;}
  else{frame.removeAttribute("src");frame.hidden=true;el("empty").hidden=false;}
  el("current").textContent="镜 "+s.shot_id+" · "+s.start.toFixed(2)+"–"+s.end.toFixed(2)+"s · "+(s.scene_id||"未声明场景")+" · "+(s.cast.join(", ")||"未声明角色");
  el("action").textContent=s.action;if(s.narration)el("action").appendChild(document.createTextNode("\n"+s.narration));
  buttons.forEach((b,j)=>b.classList.toggle("active",j===i));
}
function wallClock(now){mediaClock=false;start=t;stamp=now;}
function audioSeek(){
  if(audio&&audio.readyState>=1)audio.currentTime=Number.isFinite(audio.duration)?Math.min(t,audio.duration):t;
}
function startAudio(){
  if(!audio||audio.error)return;
  const token=++generation;
  audioSeek();
  if(Number.isFinite(audio.duration)&&t>=audio.duration){audio.pause();return;}
  mediaClock=true;
  audio.play().catch(()=>{
    if(!running||token!==generation)return;
    wallClock(performance.now());
    el("audio-status").textContent="音频无法在当前浏览器播放，静态预演继续。";
  });
}
function seek(v){
  t=Math.max(0,Math.min(data.total_duration,Number(v)));wallClock(performance.now());
  if(running&&t>=data.total_duration){stop();audioSeek();}
  else if(running)startAudio();else audioSeek();
  draw();
}
function stop(){running=false;mediaClock=false;++generation;cancelAnimationFrame(raf);if(audio)audio.pause();play.textContent="播放";}
function tick(now){if(!running)return;
  if(mediaClock){
    // Audio is the master clock. Paused decoding or buffering must not advance the cut.
    if(audio.readyState>=1&&!audio.seeking)t=Math.min(data.total_duration,audio.currentTime);
    if(audio.ended)wallClock(now);
  }else t=Math.min(data.total_duration,start+Math.max(0,now-stamp)/1000);
  draw();
  if(t>=data.total_duration){stop();return;}raf=requestAnimationFrame(tick);}
play.addEventListener("click",()=>{if(running){stop();return;}if(t>=data.total_duration)seek(0);
  running=true;wallClock(performance.now());play.textContent="暂停";startAudio();raf=requestAnimationFrame(tick);});
range.addEventListener("input",()=>seek(range.value));
if(audio){el("audio-status").textContent="使用明确指定的已有音轨；长度不足时仅继续画面。";
  audio.addEventListener("loadedmetadata",()=>{audioSeek();if(mediaClock&&Number.isFinite(audio.duration)&&t>=audio.duration){
    ++generation;audio.pause();wallClock(performance.now());}});
  audio.addEventListener("error",()=>{++generation;wallClock(performance.now());el("audio-status").textContent="音频不可播放，预演仍可使用。";});}
else el("audio-status").textContent="静音预演（未指定已有音频）";
draw();
</script></body></html>"""
