"""Right-handed world, forward-positive view, explicit perspective and frustum clipping."""
import math


def sub(a,b): return tuple(x-y for x,y in zip(a,b))
def add(a,b): return tuple(x+y for x,y in zip(a,b))
def scale(a,k): return tuple(x*k for x in a)
def dot(a,b): return sum(x*y for x,y in zip(a,b))
def cross(a,b): return (a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0])


def unit(v):
    n=math.hypot(*v)
    if n<1e-12 or not math.isfinite(n):
        raise ValueError('degenerate camera direction or geometry')
    return scale(v,1/n)


class Lens:
    def __init__(self, camera, width, height, near, far):
        self.width,self.height,self.near,self.far=width,height,near,far
        self.eye=camera['position']; self.forward=unit(sub(camera['target'],self.eye))
        up=(0,0,1) if abs(self.forward[2])<.999999 else (0,1,0)
        right=unit(cross(self.forward,up)); up=cross(right,self.forward)
        t=math.radians(camera['roll_deg']); c,s=math.cos(t),math.sin(t)
        self.right=add(scale(right,c),scale(up,-s)); self.up=add(scale(right,s),scale(up,c))
        self.f=width*camera['focal_length_mm']/camera['sensor_width_mm']
        self.planes=((0,0,1,-near),(0,0,-1,far),(1,0,width/(2*self.f),0),
                     (-1,0,width/(2*self.f),0),(0,1,height/(2*self.f),0),
                     (0,-1,height/(2*self.f),0))

    def local(self,p):
        v=sub(p,self.eye)
        return (dot(v,self.right),dot(v,self.up),dot(v,self.forward))

    def pixel(self,p):
        x,y,z=p
        return (self.width/2+self.f*x/z, self.height/2-self.f*y/z, 1/z)

    def polygon(self,points):
        points=[self.local(p) for p in points]
        for a,b,c,d in self.planes:
            if not points: break
            out=[]; prev=points[-1]; dp=a*prev[0]+b*prev[1]+c*prev[2]+d
            for p in points:
                ds=a*p[0]+b*p[1]+c*p[2]+d
                if (ds<0)!=(dp<0):
                    out.append(add(prev,scale(sub(p,prev),dp/(dp-ds))))
                if ds>=0: out.append(p)
                prev,dp=p,ds
            points=out
        return [self.pixel(p) for p in points]

    def segment(self,a,b):
        a,b=self.local(a),self.local(b)
        for x,y,z,k in self.planes:
            da=x*a[0]+y*a[1]+z*a[2]+k; db=x*b[0]+y*b[1]+z*b[2]+k
            if da<0 and db<0: return None
            if (da<0)!=(db<0):
                hit=add(a,scale(sub(b,a),da/(da-db)))
                if da<0: a=hit
                else: b=hit
        return self.pixel(a),self.pixel(b)


def box_faces(box):
    x,y,z=box['center']; w,d,h=(v/2 for v in box['size'])
    v=[(x+i*w,y+j*d,z+k*h) for k in (-1,1) for j in (-1,1) for i in (-1,1)]
    return [[v[i] for i in face] for face in ((0,1,3,2),(4,5,7,6),(0,1,5,4),
                                               (2,3,7,6),(0,2,6,4),(1,3,7,5))]


def body_faces(pts,h):
    """Simple shoulders/hips and head volumes, for staging only."""
    if all(k in pts for k in (2,5,8,11)):
        ring=[pts[i] for i in (2,5,11,8)]
        direction=cross(sub(ring[1],ring[0]),sub(ring[3],ring[0]))
        if math.hypot(*direction)>1e-8:
            offset=scale(unit(direction),h*.057)
            a=[add(p,offset) for p in ring]; b=[sub(p,offset) for p in ring]
            yield a; yield b
            for i in range(4): yield [a[i],a[(i+1)%4],b[(i+1)%4],b[i]]
    if all(k in pts for k in (0,1,14,15,16,17)):
        center=scale(add(pts[16],pts[17]),.5)
        # Two rings around the head proxy, eight sides.
        rings=[[(center[0]+h*.058*math.cos(i*math.pi/4),center[1]+h*.059*math.sin(i*math.pi/4),
                 center[2]+h*dz) for i in range(8)] for dz in (-.034,.036)]
        bottom=add(center,(0,0,-h*.087)); top=add(center,(0,0,h*.068))
        for i in range(8):
            j=(i+1)%8
            yield [bottom,rings[0][i],rings[0][j]]
            yield [rings[0][i],rings[0][j],rings[1][j],rings[1][i]]
            yield [rings[1][i],rings[1][j],top]


def limb_faces(a,b,r):
    # Closed four-sided body proxy, not clothing or reconstructed anatomy.
    v=unit(sub(b,a))
    e=scale(unit(cross(v,(0,0,1) if abs(v[2])<.95 else (0,1,0))),r)
    f=cross(v,e)
    offsets=(e,f,scale(e,-1),scale(f,-1))
    A=[add(a,t) for t in offsets]; B=[add(b,t) for t in offsets]
    return [A,B]+[[A[i],A[(i+1)%4],B[(i+1)%4],B[i]] for i in range(4)]
