"""Small deterministic CPU rasterizer for boxes and articulated body proxies."""
from array import array
import math

from PIL import Image, ImageChops, ImageDraw

from .geometry import Lens, body_faces, box_faces, cross, dot, limb_faces, sub, unit
from .scene import COLORS, LIMBS, skeleton


class Raster:
    def __init__(self,lens):
        self.lens=lens; self.w,self.h=lens.width,lens.height
        n=self.w*self.h
        self.z=array('d',[0])*n  # reciprocal depth, greater = nearer
        self.owner=bytearray(n); self.depth=bytearray(n); self.shade=bytearray(n)
        self.remaining=36_000_000  # bounded work even for pathologically intersecting proxies

    def face(self,vertices,owner):
        p=self.lens.polygon(vertices)
        if len(p)<3:
            return
        n=cross(sub(vertices[1],vertices[0]),sub(vertices[2],vertices[0]))
        if math.hypot(*n)<1e-12: return
        normal=unit(n)
        shade=round(130+100*abs(dot(normal,(.36,-.48,.8))))
        for i in range(1,len(p)-1): self.triangle(p[0],p[i],p[i+1],owner,shade)

    def triangle(self,a,b,c,owner,shade):
        # At pixel centres, reciprocal depth is affine after perspective projection.
        # Scan spans, not a full bounding rectangle. A half-open edge rule avoids holes.
        w=self.w; near,far=self.lens.near,self.lens.far
        ez=self.z; dep=self.depth; own=self.owner; lum=self.shade
        edges=[(u,v) if u[1]<v[1] else (v,u) for u,v in ((a,b),(b,c),(c,a)) if u[1]!=v[1]]
        ymin=max(0,math.ceil(min(a[1],b[1],c[1])-.5))
        ymax=min(self.h,math.ceil(max(a[1],b[1],c[1])-.5))
        lut_scale=254/(far-near)
        for row in range(ymin,ymax):
            y=row+.5; hits=[]
            for u,v in edges:
                if u[1]<=y<v[1]:
                    t=(y-u[1])/(v[1]-u[1])
                    hits.append((u[0]+t*(v[0]-u[0]),u[2]+t*(v[2]-u[2])))
            if len(hits)!=2: continue
            (lx,lz),(rx,rz)=sorted(hits)
            lo=max(0,math.ceil(lx-.5)); hi=min(w,math.ceil(rx-.5))
            if lo>=hi: continue
            self.remaining-=hi-lo
            if self.remaining<0:
                raise ValueError('previs overdraw budget exceeded; reduce canvas or proxy overlap')
            step=(rz-lz)/(rx-lx)
            q=lz+(lo+.5-lx)*step
            for i in range(row*w+lo,row*w+hi):
                if q>ez[i]:
                    ez[i]=q; own[i]=owner; lum[i]=shade
                    dep[i]=max(1,min(255,1+round((far-1/q)*lut_scale)))
                q+=step


def _bones(scene):
    for i,actor in enumerate(scene['actors'],1):
        points=skeleton(actor)
        if 'height' in actor: h=actor['height']
        else:
            # Sparse custom rigs may contain only a hand/arm or a seated subject.
            h=max(.45,min(3.,max(x[2] for x in points.values())-min(x[2] for x in points.values())))
        yield i,points,h


def _pose_layer(lens,pts):
    image=Image.new('RGB',(lens.width,lens.height)); draw=ImageDraw.Draw(image)
    lw=max(2,round(min(lens.width,lens.height)/125)); r=max(1,round(lw*.72))
    for i,(a,b) in enumerate(LIMBS):
        if a not in pts or b not in pts: continue
        seg=lens.segment(pts[a],pts[b])
        if seg:
            draw.line([tuple(round(t) for t in p[:2]) for p in seg],fill=COLORS[i],width=lw)
    for i,p in pts.items():
        p=lens.local(p)
        if not lens.near<=p[2]<=lens.far: continue
        x,y,_=lens.pixel(p)
        if -r<=x<lens.width+r and -r<=y<lens.height+r:
            x,y=round(x),round(y)
            draw.ellipse((x-r,y-r,x+r,y+r),fill=COLORS[i])
    return image


def render_with_visibility(camera,scene):
    size=(scene['canvas']['width'],scene['canvas']['height'])
    lens=Lens(camera,*size,scene['near'],scene['far'])
    ras=Raster(lens)
    bones=list(_bones(scene))
    for i,pts,h in bones:
        for face in body_faces(pts,h): ras.face(face,i)
        for j,(a,b) in enumerate(LIMBS):
            if a not in pts or b not in pts or pts[a]==pts[b]: continue
            r=h*(.08 if (a,b)==(1,0) else .051 if (a,b) in ((1,8),(1,11)) else .018 if j>=13 else .031)
            for face in limb_faces(pts[a],pts[b],r): ras.face(face,i)
    for i,box in enumerate(scene['objects'],len(bones)+1):
        for face in box_faces(box): ras.face(face,i)
    owners=Image.frombytes('L',size,bytes(ras.owner))
    depth=Image.frombytes('L',size,bytes(ras.depth)).convert('RGB')
    pose=Image.new('RGB',size)
    for i,pts,_ in bones:
        mask=owners.point([255 if k==i else 0 for k in range(256)])
        pose.paste(_pose_layer(lens,pts),mask=mask)
    colors=((76,169,223),(235,157,82),(104,195,164),(205,133,205),(210,194,111))
    palette=owners.convert('P')
    palette.putpalette([ch for i in range(256) for ch in ((0,0,0) if i==0 else colors[(i-1)%len(colors)])])
    layout=ImageChops.multiply(palette.convert('RGB'),Image.frombytes('L',size,bytes(ras.shade)).convert('RGB'))
    layout.paste((22,28,38),(0,0,*size),owners.point([255]+[0]*255))
    guides=ImageDraw.Draw(layout)
    for n in (1,2):
        x=round(size[0]*n/3); y=round(size[1]*n/3)
        # Guide dots appear only on the human preview, never on control maps.
        for s in range(0,size[1],7): guides.point((x,s),fill=(108,117,125))
        for s in range(0,size[0],7): guides.point((s,y),fill=(108,117,125))
    hist=owners.histogram(); visibility=[]
    for i,entry in enumerate(scene['actors']+scene['objects'],1):
        kind='actor' if i<=len(bones) else 'object'
        bounds=owners.point([255 if k==i else 0 for k in range(256)]).getbbox() if hist[i] else None
        label=('A'+str(i) if kind=='actor' else 'B'+str(i-len(bones)))
        visibility.append({'id':entry['id'],'kind':kind,'label':label,'visible_pixels':hist[i],
                           'visible_bbox_xyxy':list(bounds) if bounds else None})
        if bounds:
            x=max(0,min(size[0]-18,bounds[0])); y=max(0,min(size[1]-13,bounds[1]-13))
            guides.rectangle((x,y,x+17,y+12),fill=(22,28,38))
            guides.text((x+1,y),label,fill=(245,241,220))
    return {'layout':layout,'pose':pose,'depth':depth},visibility


def render(camera,scene):
    return render_with_visibility(camera,scene)[0]
