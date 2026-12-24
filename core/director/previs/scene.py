"""Strict, bounded staging schema. Coordinates are *world* metres, not pixels."""
import math

# COCO-18 order used by conventional OpenPose body control images.
JOINTS = ('nose','neck','right_shoulder','right_elbow','right_wrist',
          'left_shoulder','left_elbow','left_wrist','right_hip','right_knee',
          'right_ankle','left_hip','left_knee','left_ankle','right_eye',
          'left_eye','right_ear','left_ear')
LIMBS = ((1,2),(1,5),(2,3),(3,4),(5,6),(6,7),(1,8),(8,9),(9,10),
         (1,11),(11,12),(12,13),(1,0),(0,14),(14,16),(0,15),(15,17))
COLORS = ((255,0,0),(255,85,0),(255,170,0),(255,255,0),(170,255,0),
          (85,255,0),(0,255,0),(0,255,85),(0,255,170),(0,255,255),(0,170,255),
          (0,85,255),(0,0,255),(85,0,255),(170,0,255),(255,0,255),
          (255,0,170),(255,0,85))
# Local x to actor's right, local y forwards; origin is the floor between feet.
_STAND = ((0,.065,.925),(0,0,.84),(.125,0,.81),(.16,.01,.63),
          (.17,.025,.47),(-.125,0,.81),(-.16,.01,.63),(-.17,.025,.47),
          (.075,0,.52),(.08,.013,.285),(.095,0,.045),(-.075,0,.52),
          (-.08,.013,.285),(-.095,0,.045),(.023,.053,.95),
          (-.023,.053,.95),(.055,0,.93),(-.055,0,.93))


def obj(value, keys, name):
    if not isinstance(value, dict) or set(value) - set(keys):
        raise ValueError(f'{name}: expected object with supported fields {sorted(keys)}')
    return value


def number(value, lo, hi, name):
    if type(value) not in (int, float) or not lo <= value <= hi:
        raise ValueError(f'{name}: finite number in [{lo},{hi}] required')
    return float(value)


def vec(value, name, lo=-10000, hi=10000):
    if not isinstance(value, (list,tuple)) or len(value) != 3:
        raise ValueError(f'{name}: three coordinates required')
    return [number(x,lo,hi,name) for x in value]


def name_id(item):
    name = item.get('id')
    if not isinstance(name,str) or not name.strip() or len(name)>80 or any(ord(c)<32 for c in name):
        raise ValueError('actor/object id needs 1..80 printable characters')
    return name.strip()


def normalize_actor(item):
    obj(item, ('id','position','height','pose','facing_deg','joints'), 'actor')
    name = name_id(item)
    if 'joints' in item:
        if set(item) != {'id','joints'}:
            raise ValueError('world-space joints cannot be combined with template pose/placement')
        joints=obj(item['joints'], JOINTS, 'joints')
        points={k:vec(v,k) for k,v in joints.items()}
        connected = {k for a,b in LIMBS if JOINTS[a] in points and JOINTS[b] in points
                     and points[JOINTS[a]] != points[JOINTS[b]] for k in (JOINTS[a],JOINTS[b])}
        if any(math.dist(points[JOINTS[a]],points[JOINTS[b]])<1e-6 for a,b in LIMBS
               if JOINTS[a] in points and JOINTS[b] in points):
            raise ValueError('adjacent explicit joints must be at least one micrometre apart')
        if not points or connected != set(points):
            raise ValueError('every explicit joint needs a nonzero connected anatomical limb')
        return {'id':name,'joints':points}
    pos=vec(item.get('position'),'actor.position')
    height=number(item.get('height',1.7),.1,5,'actor.height')
    facing=number(item.get('facing_deg',0),-360,360,'facing_deg')
    pose=item.get('pose','standing')
    if pose not in ('standing','seated','walking'):
        raise ValueError('pose must be standing, seated or walking')
    return {'id':name,'position':pos,'height':height,'facing_deg':facing,'pose':pose}


def skeleton(actor):
    if 'joints' in actor:
        return {i:actor['joints'][k] for i,k in enumerate(JOINTS) if k in actor['joints']}
    pts=list(_STAND)
    if actor['pose']=='seated':
        pts=[(x,y,z-.23) for x,y,z in pts]
        for i in (9,10,12,13):
            x,y,z=pts[i]; pts[i]=(x,.20,.28 if i in (9,12) else .045)
    elif actor['pose']=='walking':
        for i,d in ((3,-.06),(4,-.11),(6,.06),(7,.11),(9,.09),(10,.16),
                    (12,-.06),(13,-.14)):
            x,y,z=pts[i]; pts[i]=(x,y+d,z)
    theta=math.radians(actor['facing_deg'])
    c,s=math.cos(theta),math.sin(theta)
    # Positive facing is clockwise from +Y when viewed from above.
    X,Y,Z=actor['position']; h=actor['height']
    return {i:(X+h*(c*x+s*y),Y+h*(-s*x+c*y),Z+h*z) for i,(x,y,z) in enumerate(pts)}


def normalize_previs(value, production_canvas):
    spec=obj(value, ('canvas','near','far','actors','objects'), 'previs')
    canvas=obj(spec.get('canvas',production_canvas),('width','height'),'canvas')
    w,h=canvas.get('width'),canvas.get('height')
    if any(type(n) is not int or not 16<=n<=4096 or n%16 for n in (w,h)) or w*h>2097152:
        raise ValueError('canvas sides must be positive multiples of 16, <=4096; max 2097152 pixels')
    if any(k in production_canvas and (type(production_canvas[k]) is not int or production_canvas[k]!=v)
           for k,v in (('width',w),('height',h))):
        raise ValueError('previs canvas must match the shot production canvas exactly')
    near=number(spec.get('near',.1),.001,10000,'near')
    far=number(spec.get('far',30),.001,20000,'far')
    if far<=near:
        raise ValueError('far must exceed near')
    actors=spec.get('actors',[]); objects=spec.get('objects',[])
    if any(not isinstance(v,list) for v in (actors,objects)) or not 1<=len(actors)+len(objects)<=32 or len(actors)>12:
        raise ValueError('supply 1..32 actors/objects, at most 12 actors')
    actors=[normalize_actor(x) for x in actors]
    boxes=[]
    for x in objects:
        obj(x, ('id','size','center'), 'box')
        boxes.append({'id':name_id(x),'center':vec(x.get('center'),'box.center'),
                      'size':vec(x.get('size'),'box.size',.001,1000)})
    ids=[x['id'] for x in actors+boxes]
    if len(ids)!=len(set(ids)):
        raise ValueError('actor/object ids must be unique')
    return {'canvas':{'width':w,'height':h},'near':near,'far':far,'actors':actors,'objects':boxes}
