"""Enforce provenance for controls inside the director's reserved output namespace."""
import json
from pathlib import PureWindowsPath
import re
import stat

from .export import _checked, _digest, _encoded, _no_dups, plan_shot_previs


_NAMESPACE=('output','director','previs')


def _reserved(parts):
    return tuple(part.rstrip(' .').casefold() for part in parts[:3])==_NAMESPACE


def verify_previs_binding(root, raw, path, spec, binding, project, shot):
    """Return manifest-bound metadata; ordinary controls retain their existing rules.

    Path and approval checks run before the control image is opened; the caller
    checks measured dimensions and content SHA against the returned record.
    """
    parts=PureWindowsPath(raw).parts
    resolved=path.relative_to(root).parts
    # Also detect aliases which resolve into the reserved directory.
    if not (_reserved(parts) or _reserved(resolved)):
        return None
    expected=plan_shot_previs(project,shot)
    intent=expected['intent_sha256']
    sid=expected['shot_id']
    if (len(parts)!=6 or parts[:3]!=_NAMESPACE or parts[3]!=str(sid)
            or binding not in ('pose','depth') or parts[-1]!=binding+'.png'
            or not re.fullmatch(intent[:16]+r'-[a-f0-9]{32}',parts[4])):
        raise ValueError('previs control path or intent differs from this shot; export and approve again')
    relative='/'.join(parts)
    if raw.replace('\\','/')!=relative or tuple(resolved)!=parts:
        raise ValueError('previs controls must use the canonical export path; aliases are not allowed')
    # Check each component for links, junctions, mount/reparse redirections.
    current=root
    for part in parts[:-1]:
        current=current/part
        if not stat.S_ISDIR(_checked(current).st_mode):
            raise ValueError('unsafe previs control directory')
    if not stat.S_ISREG(_checked(current/parts[-1]).st_mode):
        raise ValueError('previs control must be a regular file')
    manifest_path=current/'manifest.json'
    try:
        if not stat.S_ISREG(_checked(manifest_path).st_mode):
            raise ValueError('previs manifest must be a regular file')
        with manifest_path.open('rb') as f:
            data=f.read(1024*1024+1)
        if len(data)>1024*1024:
            raise ValueError('previs manifest exceeds size limit')
        manifest=json.loads(data.decode('utf-8'),object_pairs_hook=_no_dups)
    except (OSError,ValueError) as exc:
        raise ValueError('missing or unsafe previs manifest; export and approve again') from exc
    if (not isinstance(manifest,dict) or manifest.get('status')!='exported'
            or type(manifest.get('shot_id')) is not int or manifest['shot_id']!=sid
            or manifest.get('manifest_path')!=manifest_path.relative_to(root).as_posix()
            or manifest.get('intent_sha256')!=intent
            or _encoded(manifest.get('intent'))!=_encoded(expected['intent'])):
        raise ValueError('previs manifest does not match current shot intent; export and approve again')
    if (spec.get('approved') is not True or not isinstance(spec.get('sha256'),str)
            or not re.fullmatch('[a-f0-9A-F]{64}',spec['sha256'])):
        raise ValueError('previs control needs explicit approved:true and its SHA-256 pin')
    sha=spec['sha256'].lower()
    artifact={'path':relative,'sha256':sha}
    artifacts=manifest.get('artifacts')
    controls=manifest.get('suggested_controls')
    if (not isinstance(artifacts,dict) or artifacts.get(binding)!=artifact
            or not isinstance(controls,dict) or controls.get(binding)!={**artifact,'approved':False}
            or controls[binding].get('approved') is not False):
        raise ValueError('previs control or approval pin differs from the manifest; export and approve again')
    return {**artifact,**expected['intent']['previs']['canvas'],'intent_sha256':intent,
            'manifest_sha256':_digest(data)}
