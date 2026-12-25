"""Content-addressed, approval-bound inputs for visual MV endpoint rendering."""
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
import hashlib


class MVFrameChanged(RuntimeError):
  """The render must be replanned; never publish a result using stale approvals."""


def _read_exact(path):
  # Resolve and check both sides of the read, reject symlinks/junction redirects.
  # Hashes below bind bytes from this very read, never a later live-path read.
  if path.resolve() != path or not path.is_file():
    raise RuntimeError(f"MV 首尾帧缺失或路径已变化：{path.name}")
  data = path.read_bytes()
  if path.resolve() != path or not data:
    raise RuntimeError(f"MV 首尾帧无效或路径已变化：{path.name}")
  return data


def _sha(data):
  return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True)
class MVFrameProof:
  opening: Path
  tail: Path
  digests: tuple[str,str]
  approval: tuple | None
  project: dict
  shot: dict
  quality_store: object | None
  review_dir: Path

  def current_approval(self):
    if self.quality_store:
      from ai_studio.core.review.quality import approved_opening
      first = approved_opening(self.quality_store,self.project,self.shot,self.opening)
      last = self.quality_store.selected("tail",self.shot["shot_id"])
      if not first or not last:
        raise ValueError("MV 首尾帧必须都有当前已选候选")
      return tuple((row["sha256"],row.get("id"),row.get("context")) for row in (first,last))
    if self.project.get("review",{}).get("enabled",True):
      marker = f"{self.shot['shot_id']:03d}.ok"
      return tuple((_read_exact(self.review_dir / kind / marker).decode("ascii").strip(),)
                   for kind in ("images","tails"))
    return None

  def checked_bytes(self):
    try:
      data = (_read_exact(self.opening),_read_exact(self.tail))
      current = self.current_approval()
      if tuple(_sha(b) for b in data) != self.digests or current != self.approval:
        raise ValueError("首尾帧或审批证明已变化")
      return data
    except Exception as exc:
      raise MVFrameChanged(f"第 {self.shot['shot_id']:03d} 镜首尾帧/审核已变化，需重新审核：{exc}") from exc

  def require_current(self):
    self.checked_bytes()

  def upload(self,uploader):
    """Upload exact approved/fingerprinted bytes, not the active keyframe paths."""
    data = self.checked_bytes()
    with TemporaryDirectory(prefix="mv-frame-") as folder:
      root=Path(folder)
      names=[]
      for label,sha,b in zip(("first","last"),self.digests,data):
        path=root / f"{root.name}-{label}-{sha[:16]}.png"
        path.write_bytes(b)
        self.require_current()
        names.append(uploader(path))
      self.require_current()
    return tuple(names)


def capture_mv_frames(project,shot,opening,tail,review_dir,quality_store=None):
  opening,tail = Path(opening).absolute(),Path(tail).absolute()
  # Canonicalize the directory once (including Windows 8.3 aliases), but never
  # canonicalize the individual input files: they must stay direct children.
  folder=opening.parent.resolve()
  if tail.parent.resolve()!=folder or not folder.is_relative_to(opening.parent.parent.resolve()):
    raise ValueError("MV 首尾帧路径不在同一个工程目录")
  opening,tail=folder/opening.name,folder/tail.name
  digests=tuple(_sha(_read_exact(path)) for path in (opening,tail))
  review_dir=Path(review_dir).absolute()
  review_dir=review_dir.parent.resolve()/review_dir.name
  provisional=MVFrameProof(opening,tail,digests,None,project,shot,quality_store,review_dir)
  approval=provisional.current_approval()
  if approval is not None and tuple(item[0] for item in approval)!=digests:
    raise ValueError(f"第 {shot['shot_id']:03d} 镜首尾帧未批准或正式素材已变化")
  proof=MVFrameProof(opening,tail,digests,approval,project,shot,quality_store,review_dir)
  proof.require_current()
  return proof
