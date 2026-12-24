"""Plan and export immutable, hash-bound, local-only camera previs candidates."""
import hashlib
import io
import json
from pathlib import Path
import stat
import uuid

from ..camera import normalize_camera
from .render import render_with_visibility
from .scene import normalize_previs


def _encoded(v):
    return (json.dumps(v,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)+'\n').encode('utf-8')


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _checked(path):
    # Windows junctions and other reparse points are not all reported is_symlink().
    info=path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info,'st_file_attributes',0)&stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError('previs refuses symlinks and reparse points: '+path.name)
    return info


def _no_dups(pairs):
    o={}
    for key,value in pairs:
        if key in o:
            raise ValueError('duplicate JSON key: '+key)
        o[key]=value
    return o


def _context(project_dir,shot_id):
    if type(shot_id) is not int or not 1<=shot_id<2**63:
        raise ValueError('shot_id must be a positive 64-bit integer')
    root=Path(project_dir).absolute()
    if not stat.S_ISDIR(_checked(root).st_mode):
        raise ValueError('project must be a directory')
    root=root.resolve(strict=True)
    src=root/'project.json'
    if not stat.S_ISREG(_checked(src).st_mode):
        raise ValueError('project.json must be a regular file')
    with src.open('rb') as f: raw=f.read(8*1024*1024+1)
    if len(raw)>8*1024*1024: raise ValueError('project.json exceeds 8 MiB')
    project=json.loads(raw.decode('utf-8-sig'),object_pairs_hook=_no_dups)
    if not isinstance(project,dict) or not isinstance(project.get('shots'),list):
        raise ValueError('project.shots must be an array')
    known=set(); shot=None
    for item in project['shots']:
        sid=item.get('shot_id') if isinstance(item,dict) else None
        if type(sid) is not int or sid<1 or sid in known:
            raise ValueError('project shots need unique positive integer shot_id')
        known.add(sid)
        if sid==shot_id: shot=item
    if shot is None: raise ValueError(f'shot_id {shot_id} not found')
    return root, plan_shot_previs(project, shot)


def plan_shot_previs(project, shot):
    """Compute the same intent using an already-loaded project/shot snapshot."""
    shot_id=shot.get('shot_id') if isinstance(shot,dict) else None
    if type(shot_id) is not int or not 1<=shot_id<2**63:
        raise ValueError('shot_id must be a positive 64-bit integer')
    settings=shot.get('production')
    if not isinstance(settings,dict):
        raise ValueError('shot.production object is required')
    project_prod=project.get('production',{})
    if not isinstance(project_prod,dict):
        raise ValueError('project.production must be an object')
    canvas={key:source[key] for source in (project_prod,shot,settings) for key in ('width','height') if key in source}
    camera=normalize_camera(settings.get('camera'))
    if 'position' not in camera:
        raise ValueError('previs requires camera.position and camera.target in world metres')
    scene=normalize_previs(settings.get('previs'),canvas)
    intent={'schema_version':1,'renderer':'cpu-proxy-pinhole-v1','shot_id':shot_id,'camera':camera,'previs':scene}
    return {'status':'planned','shot_id':shot_id,'intent_sha256':_digest(_encoded(intent)),'intent':intent}


def plan_previs(project_dir,shot_id):
    """Read and validate only. No image rendering, files, service or GPU calls."""
    return _context(project_dir,shot_id)[1]


def _directories(root,parts):
    parent=root
    for name in parts:
        parent=parent/name
        parent.mkdir(exist_ok=True)
        if not stat.S_ISDIR(_checked(parent).st_mode) or not parent.resolve(strict=True).is_relative_to(root):
            raise ValueError('unsafe previs directory')
    return parent


def _new_file(path,data):
    with path.open('xb') as stream:
        stream.write(data)


def export_previs(project_dir,shot_id):
    root,plan=_context(project_dir,shot_id)
    camera,scene=plan['intent']['camera'],plan['intent']['previs']
    images,visibility=render_with_visibility(camera,scene)
    if images['depth'].getbbox() is None:
        raise ValueError('no geometry visible in the camera frustum; check placement, clipping and canvas')
    parent=_directories(root,['output','director','previs',str(shot_id)])
    directory=parent/(plan['intent_sha256'][:16]+'-'+uuid.uuid4().hex)
    directory.mkdir()  # exclusive; never reuse or overwrite a prior result
    prefix=directory.relative_to(root)
    manifest={**plan,'status':'exported','manifest_path':(prefix/'manifest.json').as_posix(),
              'artifacts':{},'suggested_controls':{},'visibility':visibility,
              'projection':'world +Z up, +X right, +Y forward; metres; horizontal sensor fit',
              'depth_encoding':'black background; visible camera-space Z linear, near 255 to far 1',
              'limitations':['Static proxy only; no mesh, lens blur, movement, face detail or identity.',
                             'Body-only COCO-18 style pose; no hand/facial landmarks or inferred action.'],
              'warnings':[item['id']+': fully occluded or outside camera frustum' for item in visibility
                          if not item['visible_pixels']]}
    for name,image in images.items():
        buffer=io.BytesIO(); image.save(buffer,'PNG',compress_level=6)
        data=buffer.getvalue(); filename=name+'.png'
        _new_file(directory/filename,data)
        artifact={'path':(prefix/filename).as_posix(),'sha256':_digest(data)}
        manifest['artifacts'][name]=artifact
        if name in ('pose','depth') and image.getbbox():
            manifest['suggested_controls'][name]={**artifact,'approved':False}
    if 'pose' not in manifest['suggested_controls']:
        manifest['warnings'].append('No visible actor skeleton; empty pose.png is not a control candidate.')
    # Publish the manifest last; an incomplete export is never presented as ready.
    _new_file(directory/'manifest.json',_encoded(manifest))
    return manifest
