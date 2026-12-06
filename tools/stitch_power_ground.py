from pathlib import Path
import json
from shapely.geometry import Polygon,Point,LineString
from shapely.ops import unary_union
import shapely

W=Path(__file__).resolve().parent.parent/'power_routing_review'
d=json.loads((W/'candidate_geometry.json').read_text())
ground=[[],[]];obstacles=[]
for q in d['pads']:
 for key,polys in q['polygons'].items():
  li=0 if key=='0' else 1
  for poly in polys:
   if len(poly)<3:continue
   shape=Polygon(poly)
   if q['net']=='/GND':ground[li].append(shape)
   # No additional drill in any pad, even on the same net.
   obstacles.append(shape.buffer(.53))
for t in d['tracks']:
 shape=Point(t['start']) if t['via'] else LineString([t['start'],t['end']])
 shape=shape.buffer(t['width']/2)
 for li,layer in enumerate([0,2]):
  if t['via'] or t['layer']==layer:
   if t['net']=='/GND':ground[li].append(shape)
   else:obstacles.append(shape.buffer(.53))
 if t['via']:obstacles.append(Point(t['start']).buffer(t['drill']/2+.4))
for z in d['zones']:
 if z['net']=='/GND':
  ground[0 if z['layer']==0 else 1].append(Polygon(z['outer'],z['holes']))
combined=[unary_union(shapes).buffer(.0005) for shapes in ground]
parts=[]
for li,g in enumerate(combined):
 for poly in g.geoms if g.geom_type=='MultiPolygon' else [g]:
  parts.append((li,poly))
parent=list(range(len(parts)))
def find(x):
 while parent[x]!=x:parent[x]=parent[parent[x]];x=parent[x]
 return x
def join(a,b):parent[find(a)]=find(b)
for pos in [q['pos'] for q in d['pads'] if q['net']=='/GND' and max(q['drill'])]+[t['start'] for t in d['tracks'] if t['net']=='/GND' and t['via']]:
 ids=[i for i,(li,poly) in enumerate(parts) if poly.covers(Point(pos))]
 for i in ids[1:]:join(ids[0],i)
forbidden=unary_union(obstacles)
vias=[]
print('Initial ground components',len({find(i) for i in range(len(parts))}),flush=True)
while True:
 options=[]
 for i,(li,a) in enumerate(parts):
  for j,(lj,b) in enumerate(parts):
   if li>=lj or find(i)==find(j):continue
   overlap=a.intersection(b).buffer(-.32).difference(forbidden)
   if overlap.is_empty:continue
   pieces=list(overlap.geoms) if overlap.geom_type=='MultiPolygon' else [overlap]
   chosen=max(pieces,key=lambda p:p.area)
   if chosen.area<.0001:continue
   point=shapely.maximum_inscribed_circle(chosen,tolerance=.02).coords[0]
   options.append((chosen.area,i,j,list(point)))
 if not options:break
 _,i,j,pos=max(options,key=lambda o:o[0]);join(i,j);vias.append(pos)
 forbidden=forbidden.union(Point(pos).buffer(.6))
 print('Ground stitch',pos,flush=True)
groups={}
for i,(li,poly) in enumerate(parts):groups.setdefault(find(i),[]).append((li,poly.area,list(poly.representative_point().coords)[0]))
print('Remaining groups',groups,flush=True)
front_obstacles=[]
for q in d['pads']:
 if q['net']=='/GND':continue
 for poly in q['polygons'].get('0',[]):
  if len(poly)>2:front_obstacles.append(Polygon(poly).buffer(.38))
for t in d['tracks']:
 if t['net']=='/GND' or not(t['via'] or t['layer']==0):continue
 shape=Point(t['start']) if t['via'] else LineString([t['start'],t['end']])
 front_obstacles.append(shape.buffer(t['width']/2+.38))
front_block=unary_union(front_obstacles)
back_main=max([poly for li,poly in parts if li==1],key=lambda p:p.area).buffer(-.32)
start=next(q['pos'] for q in d['pads'] if q['ref']=='R2' and q['num']=='2')
choices=[]
for ix in range(-60,61):
 for iy in range(-60,61):
  pos=[round(start[0]+ix*.1,6),round(start[1]+iy*.1,6)]
  choices.append((ix*ix+iy*iy,pos))
extra_path=None
for _,pos in sorted(choices):
 point=Point(pos)
 if forbidden.covers(point) or not back_main.covers(point):continue
 dx=pos[0]-start[0];dy=pos[1]-start[1];length=min(abs(dx),abs(dy));sx=1 if dx>=0 else -1;sy=1 if dy>=0 else -1
 for corner in [[start[0]+sx*length,start[1]+sy*length],[pos[0]-sx*length,pos[1]-sy*length]]:
  path=[start,corner,pos]
  path=[p for k,p in enumerate(path) if k==0 or Point(p).distance(Point(path[k-1]))>1e-6]
  if all(not front_block.intersects(LineString([a,b])) for a,b in zip(path,path[1:])):
   extra_path=path;vias.append(pos);break
 if extra_path:break
if extra_path is None:raise RuntimeError('No clear ground connection for R2')
print('R2 ground return',extra_path,flush=True)
q2=next(q['pos'] for q in d['pads'] if q['ref']=='Q2' and q['num']=='2')
q2_paths=[[q2,[q2[0]+(q2[1]-start[1]),start[1]],start],
          [q2,[start[0],q2[1]-(start[0]-q2[0])],start]]
q2_path=next((path for path in q2_paths if all(not front_block.intersects(LineString([a,b])) for a,b in zip(path,path[1:]))),None)
if q2_path is None:raise RuntimeError('No clear Q2 ground connection')
(W/'ground_stitches.json').write_text(json.dumps({'vias':vias,'groups':groups,'r2_path':extra_path,'q2_path':q2_path},indent=2))
