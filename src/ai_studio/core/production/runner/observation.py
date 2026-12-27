"""Bounded read-only fingerprint of local production evidence, independent of Web.

This is a freshness observation, not an approval or content signature. Native
effect validators and decision receipts continue to verify actual file bytes.
"""
from __future__ import annotations

from itertools import islice
import re
import stat

from ai_studio.core.asset_tasks.gate import load_project
from ai_studio.core.asset_tasks.ledger import storage

_TREES = (
    "output/review/quality", "output/asset_tasks", "output/production",
    "output/music", "output/music_timeline", "output/music_analysis",
    "output/soundtrack", "output/tts", "output/postprocess",
    "output/storyboard", "output/review/storyboards", "output/review/images",
    "output/review/tails", "output/review/videos", "output/previs",
    "output/director", "keyframes",
)
_FILES = ("output/镜头时长.json", "character_ref.png", "character_ref.jpg",
          "character_ref.webp")
_AUTHOR_CONTEXTS = {"music", "visual_assets", "quality", "production", "shots",
                    "characters", "scenes", "character_ref_image", "character_anchor",
                    "screenplay"}
_PATH_KEYS = {"path", "file", "source_file", "reference_image", "reference_file",
              "reference_path", "manifest_path", "audio_path", "image_path", "video_path",
              "mask_path", "source_image", "source_path", "ref_image", "reference",
              "references", "bgm_path", "control_image", "character_ref_image",
              "visual_ref_image", "audio_file", "image_file", "video_file"}
_SENSITIVE = re.compile(r"(?:^|[ ._-])(?:api[_-]?key|credentials?|secrets?|passwords?|private[_-]?key|tokens?)(?:[ ._-]|$)",re.I)
_TEMP_PREFIXES = (".asset-", ".quality-", ".stage-", ".director-init-")
_MAX_ENTRIES = 16000
_MAX_CHILDREN = 2048
_MAX_DEPTH = 12


def _version(info):
    return (info.st_dev,info.st_ino,info.st_mode,info.st_nlink,info.st_size,
            info.st_mtime_ns,info.st_ctime_ns)


def _authored(project):
    pending=[(v,k.casefold(),0) for k,v in project.items() if k in _AUTHOR_CONTEXTS]
    refs=set()
    scanned=0
    while pending:
        value,key,depth=pending.pop()
        scanned+=1
        if scanned>100000 or depth>48:
            raise ValueError("authored evidence exceeds runner observation limit")
        if isinstance(value,dict):
            pending.extend((v,k.casefold(),depth+1) for k,v in value.items() if not _SENSITIVE.search(k))
        elif isinstance(value,list):
            pending.extend((v,key,depth+1) for v in value)
        elif key in _PATH_KEYS and isinstance(value,str):
            try:
                rel=storage.relative(value)
            except ValueError:
                continue  # Never open an absolute/unsafe authored path.
            if rel!="output/runner" and not rel.startswith("output/runner/"):
                refs.add(rel)
        if len(refs)>4096:
            raise ValueError("too many authored evidence references")
    return refs


def _reject_project(folder):
    try:
        (folder/"project.json").lstat()
    except FileNotFoundError:
        return
    raise ValueError("runner evidence crosses nested project boundary")


def state_revision(root):
    root, project, raw=load_project(root)
    revision=storage.sha(raw)
    values={}
    def observe(rel,depth=0,recursive=False,child=None):
        if rel in values:
            return
        if depth>_MAX_DEPTH or len(values)>=_MAX_ENTRIES:
            raise ValueError("runner evidence observation exceeds bounds")
        # Recursive children share the checked parent for metadata only. No file is opened.
        parts=rel.split("/") if child is None else ()
        if parts:
            parent=storage.directory(root,"/".join(parts[:-1])) if len(parts)>1 else root
            child=parent/parts[-1]
        try:
            info=storage._info(child)
        except FileNotFoundError:
            values[rel]=None
            return
        if parts:
            ancestor=root
            for part in parts[:-1]:
                ancestor/=part
                _reject_project(ancestor)
        if stat.S_ISDIR(info.st_mode):
            folder=storage.directory(root,rel)
            _reject_project(folder)
            if recursive:
                before=_version(info)
                children=list(islice(folder.iterdir(),_MAX_CHILDREN+1))
                if len(children)>_MAX_CHILDREN:
                    raise ValueError("runner evidence directory exceeds entry limit")
                for entry in sorted(children,key=lambda p:p.name):
                    if entry.name.startswith(_TEMP_PREFIXES):
                        continue
                    name=storage.relative(rel+"/"+entry.name)
                    if name!=rel+"/"+entry.name:
                        raise ValueError("noncanonical runner evidence path")
                    observe(name,depth+1,True,entry)
                if _version(storage._info(storage.directory(root,rel)))!=before:
                    raise ValueError("evidence directory changed during observation")
                _reject_project(folder)
            values[rel]=_version(info)
        elif stat.S_ISREG(info.st_mode) and info.st_nlink==1:
            checked=storage.checked(root,rel)
            if _version(storage._info(checked))!=_version(info):
                raise ValueError("evidence file changed during observation")
            values[rel]=_version(info)
        else:
            raise ValueError("runner evidence is not an unlinked regular file or directory")
    for rel in _TREES:
        observe(rel,recursive=True)
    for rel in (*_FILES,*sorted(_authored(project))):
        observe(rel)
    # Include legacy top-level song files without observing output/runner or the
    # output directory metadata (which changes when the runner logs itself).
    output=storage.directory(root,"output")
    if output.exists():
        entries=list(islice(output.iterdir(),_MAX_CHILDREN+1))
        if len(entries)>_MAX_CHILDREN:
            raise ValueError("runner output observation exceeds entry limit")
        for item in sorted(entries,key=lambda p:p.name):
            if item.name.startswith("song."):
                observe("output/"+item.name)
    if load_project(root)[2]!=raw:
        raise ValueError("project changed while observing runner evidence")
    return storage.sha(storage.encoded([revision,sorted(values.items())]))
