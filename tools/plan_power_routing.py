"""Clearance-aware two-layer power-route planner; writes a candidate plan only."""
from pathlib import Path
import json, math, heapq, sys, itertools
import numpy as np
import shapely
from shapely.geometry import Polygon, Point, LineString, box
from shapely.ops import unary_union
from scipy.ndimage import distance_transform_edt

ROOT=Path(__file__).resolve().parent.parent
WORK=ROOT/'power_routing_review'
d=json.loads((WORK/'route_geometry.json').read_text())
PHASES={'/L_A1','/L_A2','/L_B1','/L_B2','/R_A1','/R_A2','/R_B1','/R_B2'}
REMOVE=PHASES|{'/VM12','/PACK_PLUS','/VBAT','/S_EN_R_N','/S_STEP_R','/S_DIR_R','/DIAG_L','/DIAG_R','/VIO_SW','/TMC_UART','/3V3'}
removed_ground={t['uuid'] for t in d['tracks'] if t['net']=='/GND' and
    (min(t['start'][1],t['end'][1])>100 or
     (not t['via'] and t['layer']==2 and max(t['start'][1],t['end'][1])>80 and max(t['start'][0],t['end'][0])<46))}
base=[t for t in d['tracks'] if t['net'] not in REMOVE and t['uuid'] not in removed_ground]
new=[]
QUIET=False
removed_extra=set()
signal_repair=[]
# Free a battery corridor on the back. Only the portions of existing signal
# tracks inside this corridor are rerouted; the rest retain their geometry.
corridor=box(17,88,46,101)
for t in list(base):
 if t['via'] or t['layer']!=2 or t['net'] in {'/VBAT','/BOOST_IN','/VM12_RAW'}: continue
 line=LineString([t['start'],t['end']])
 cut=line.intersection(corridor)
 if cut.is_empty or cut.geom_type!='LineString' or cut.length<.01: continue
 base.remove(t);removed_extra.add(t['uuid'])
 rest=line.difference(corridor)
 pieces=list(rest.geoms) if rest.geom_type=='MultiLineString' else [rest]
 for piece in pieces:
  if piece.is_empty or piece.length<.01: continue
  a,b=list(piece.coords)[0],list(piece.coords)[-1]
  stub=dict(t,start=list(a),end=list(b))
  base.append(stub);new.append(stub)
 if t['net']!='/GND':
  a,b=list(cut.coords)[0],list(cut.coords)[-1]
  signal_repair.append((t['net'],list(a),list(b),t['width']))
print('Battery corridor signal repairs:',[(n,a,b) for n,a,b,w in signal_repair],flush=True)
STEP=.2; X0=5.275; Y0=17.1
NX=NY=501
xs=X0+np.arange(NX)*STEP; ys=Y0+np.arange(NY)*STEP
XX,YY=np.meshgrid(xs,ys)
def ix(pos): return (round((pos[0]-X0)/STEP),round((pos[1]-Y0)/STEP))
def xy(x,y): return [round(float(xs[x]),6),round(float(ys[y]),6)]
def pad(ref,num):
 return next(p for p in d['pads'] if p['ref']==ref and p['num']==num)
def add_line(net,pts,layer,width):
 for a,b in zip(pts,pts[1:]):
  if math.dist(a,b)>1e-5:
   new.append(dict(net=net,start=list(a),end=list(b),layer=layer,width=width,via=False,drill=0))

def obstacles(net,width,via=False):
 radius=(max(width,1.0) if via else width)/2
 obs=[[],[]]
 for p in d['pads']:
  if p['net']==net: continue
  for li,layer in enumerate([0,2]):
   for poly in p['polygons'].get(str(layer),[]):
    if len(poly)>2:
     gap=.27 if p['net']=='' and max(p['drill']) else .23
     obs[li].append(Polygon(poly).buffer(radius+gap,quad_segs=8))
 for t in base+new:
  if t['net']==net: continue
  shape=Point(t['start']) if t['via'] else LineString([t['start'],t['end']])
  shape=shape.buffer(t['width']/2+radius+.23,quad_segs=8)
  for li,layer in enumerate([0,2]):
   if t['via'] or t['layer']==layer: obs[li].append(shape)
 for k in d['keepouts']:
  for li,layer in enumerate([0,2]):
   if layer in k['layers']:
    obs[li].extend(Polygon(poly).buffer(radius+.05) for poly in k['polygons'])
 geoms=[unary_union(v) for v in obs]
 mask=np.array([shapely.contains_xy(g,XX,YY) for g in geoms])
 border=(XX<X0+.53+radius)|(XX>X0+100-.53-radius)|(YY<Y0+.53+radius)|(YY>Y0+100-.53-radius)
 mask |= border
 return mask,geoms

def route(net,start,finish,width=1.0,layers=(0,2),start_layers=None,finish_layers=None,allow_vias=True):
 """A* routes exact endpoints; no footprint, net, or design rule is changed."""
 blocked,geoms=obstacles(net,width)
 via_block,_=obstacles(net,width,True) if allow_vias else (None,None)
 if net in PHASES:
  xmin=min(start[0],finish[0])-4; xmax=max(start[0],finish[0])+4
  outside=(XX<xmin)|(XX>xmax)|(YY<100)
  blocked |= outside
  if via_block is not None:via_block |= outside
 s=ix(start); e=ix(finish)
 sl=[0 if l==0 else 1 for l in (start_layers or layers)]
 el=[0 if l==0 else 1 for l in (finish_layers or layers)]
 seeds=[]; goals=set()
 for li in sl:
  if not blocked[li,s[1],s[0]] and not geoms[li].intersects(LineString([start,xy(*s)])):
   seeds.append((li,s[1],s[0]))
 for li in el:
  if not blocked[li,e[1],e[0]] and not geoms[li].intersects(LineString([finish,xy(*e)])):
   goals.add((li,e[1],e[0]))
 if not seeds or not goals:
  for t in base+new:
   if t['net']==net:continue
   shape=Point(t['start']) if t['via'] else LineString([t['start'],t['end']])
   if shape.distance(Point(xy(*e))) < (t['width']+width)/2+.24:
    print('End obstacle',t,flush=True)
  raise RuntimeError(f'Blocked endpoints {net}: {start}/{finish}; seeds={seeds}, goals={goals}')
 dist=np.full((2,NY,NX),np.inf,dtype=np.float32)
 parents={}; queue=[]; count=0
 for n in seeds:
  dist[n]=0
  heapq.heappush(queue,(math.hypot(n[2]-e[0],n[1]-e[1]),0,count,n));count+=1
 dirs=[(1,0,1),(0,1,1),(-1,0,1),(0,-1,1),(1,1,math.sqrt(2)),(1,-1,math.sqrt(2)),(-1,1,math.sqrt(2)),(-1,-1,math.sqrt(2))]
 allowed_li={0 if l==0 else 1 for l in layers}
 end=None; visits=0
 while queue:
  _,g,_,n=heapq.heappop(queue)
  if g>dist[n]+.001: continue
  if n in goals: end=n;break
  li,y,x=n; visits+=1
  for dx,dy,cost in dirs:
   xx=x+dx; yy=y+dy
   if xx<0 or yy<0 or xx>=NX or yy>=NY or blocked[li,yy,xx]: continue
   if dx and dy and (blocked[li,yy,x] or blocked[li,y,xx]): continue
   nxt=(li,yy,xx); gg=g+cost
   if gg<dist[nxt]-.0001:
    dist[nxt]=gg;parents[nxt]=n
    h=math.hypot(xx-e[0],yy-e[1]);count+=1
    heapq.heappush(queue,(gg+h,gg,count,nxt))
  other=1-li
  if allow_vias and other in allowed_li and not via_block[li,y,x] and not via_block[other,y,x]:
   nxt=(other,y,x);gg=g+8
   if gg<dist[nxt]-.0001:
    dist[nxt]=gg;parents[nxt]=n;count+=1
    heapq.heappush(queue,(gg+math.hypot(x-e[0],y-e[1]),gg,count,nxt))
 if end is None:
  np.savez(WORK/'failed_route_mask.npz',mask=blocked,xs=xs,ys=ys,start=start,finish=finish)
  raise RuntimeError(f'No {width} mm route for {net} {start} -> {finish}; visited {visits}')
 nodes=[end]
 while nodes[-1] in parents: nodes.append(parents[nodes[-1]])
 nodes.reverse()
 segments=[]; run=[list(start)]; li=nodes[0][0]
 for node_i,n in enumerate(nodes):
  if n[0]!=li:
   segments.append((li,run)); pos=xy(n[2],n[1])
   new.append(dict(net=net,start=pos,end=pos,layer=0,width=1.0,drill=.5,via=True))
   run=[pos]; li=n[0]
  pos=xy(n[2],n[1])
  if run[-1]!=pos:run.append(pos)
 run.append(list(finish));segments.append((li,run))
 length=0
 for li,points in segments:
  # Pull the raster path into long 45-degree/orthogonal sections while
  # retaining the same exact copper-clearance obstacle geometry.
  compressed=[points[0]];i=0
  while i<len(points)-1:
   found=False
   a=points[i]
   for j in range(len(points)-1,i,-1):
    c=points[j];dx=c[0]-a[0];dy=c[1]-a[1];diag=min(abs(dx),abs(dy))
    sx=1 if dx>=0 else -1;sy=1 if dy>=0 else -1
    candidates=[[a,[a[0]+sx*diag,a[1]+sy*diag],c],
                [a,[c[0]-sx*diag,c[1]-sy*diag],c]]
    for candidate in candidates:
     candidate=[v for k,v in enumerate(candidate) if k==0 or math.dist(v,candidate[k-1])>1e-7]
     if all(not geoms[li].intersects(LineString([u,v])) for u,v in zip(candidate,candidate[1:])):
      compressed.extend(candidate[1:]);i=j;found=True;break
    if found:break
   if not found:compressed.append(points[i+1]);i+=1
  add_line(net,compressed,0 if li==0 else 2,width)
  length+=sum(math.dist(a,b) for a,b in zip(compressed,compressed[1:]))
 if not QUIET:print(f'{net}: {width:.2f} mm, {length:.1f} mm, {len(segments)-1} vias',flush=True)
 return length,len(segments)-1

# Duplicate 2.5 mm battery-feed conductors on both copper layers share the
# 5 A input current through the existing plated terminal and fuse pads.
for pin in ['1','2','3']:
 a=pad('Q1',pin)['pos'];add_line('/VBAT',[a,[a[0],89.4],[15.61,89.4]],0,1.0)
for pin in ['5','6','7','8']:
 a=pad('Q1',pin)['pos'];add_line('/BOOST_IN',[a,[a[0],77.6]],0,1.0)
add_line('/BOOST_IN',[[14.34,77.6],[18.15,77.6]],0,2.4)
for net,point in [('/VBAT',[15.61,89.4]),('/BOOST_IN',[15.61,77.6])]:
 for dx in [-1,0,1]:
  pos=[point[0]+dx,point[1]]
  new.append(dict(net=net,start=pos,end=pos,layer=0,width=1.0,drill=.5,via=True))
for layer in [0,2]:
 route('/VBAT',pad('F1','2')['pos'],[15.61,89.4],2.4,layers=(layer,),allow_vias=False)
 add_line('/VBAT',[[31.255,91.965],[31.255,95.365]],layer,2.4)
 route('/BOOST_IN',pad('A2','1')['pos'],[15.61,77.6],2.4,layers=(layer,),allow_vias=False)
for layer in [0,2]:
 route('/PACK_PLUS',pad('J1','1')['pos'],pad('F1','1')['pos'],2.5,layers=(layer,),allow_vias=False)
a2_return=max([q for q in d['pads'] if q['ref']=='A2' and q['net']=='/GND'],key=lambda q:q['pos'][0])
add_line('/GND',[pad('J1','2')['pos'],[38.295,96.1]],2,2.8)
route('/GND',[38.295,96.1],a2_return['pos'],2.8,layers=(2,),allow_vias=False)
route('/VBAT',pad('Q1','1')['pos'],pad('A1','5')['pos'],1.0,start_layers=(0,))
route('/VBAT',pad('A1','5')['pos'],pad('J2','1')['pos'],.4)
route('/VBAT',pad('Q1','3')['pos'],pad('R1','1')['pos'],.3,start_layers=(0,),finish_layers=(0,))

# 12 V power distribution; reserve the 1 mm trunks before logic-only taps.
pairs=[(('F2','2'),('C4','1')), (('F2','2'),('C8','1')),
       (('C8','1'),('C9','1')), (('F2','2'),('D1','1'))]
for a,b in pairs: route('/VM12',pad(*a)['pos'],pad(*b)['pos'])
for cap,driver,point in [('C8','A5',[37.3,104]),('C9','A4',[72.8,104])]:
 route('/VM12',pad(cap,'1')['pos'],point,1.0,layers=(0,),allow_vias=False)
 new.append(dict(net='/VM12',start=point,end=point,layer=0,width=1.0,drill=.5,via=True))
 target=pad(driver,'J2.1')['pos']
 add_line('/VM12',[point,[point[0],target[1]-(point[0]-target[0])],target],2,1.0)
route('/VM12',pad('C4','1')['pos'],pad('U2','3')['pos'],.3)
route('/VM12',pad('U2','3')['pos'],pad('C11','1')['pos'],.3)
# Route motor leads in the lower board band. All endpoints are PTH.
(WORK/'pre_motor_routes.json').write_text(json.dumps(new))
for prefix,driver,connector in [('L','A4','J3'),('R','A5','J4')]:
 dx=0 if prefix=='L' else -35.5
 def pts(values):return [[x+dx,y] for x,y in values]
 def wire(suffix,values,layer):add_line('/'+prefix+'_'+suffix,pts(values),layer,1.0)
 def motor_via(suffix,x,y):
  pos=[x+dx,y]
  new.append(dict(net='/'+prefix+'_'+suffix,start=pos,end=pos,layer=0,width=1.0,drill=.5,via=True))
 wire('B2',[(57.645,115.165),(57.645,112),(60.445,109.2),(75.495,109.2),(75.495,108.945)],0)
 wire('B1',[(60.185,115.165),(60.185,113.6),(62.985,110.8),(77.995,110.8),(77.995,108.945)],0)
 wire('A1',[(62.725,115.165),(62.725,113.9),(64.425,112.2),(70.6,112.2)],2)
 motor_via('A1',70.6,112.2)
 wire('A1',[(70.6,112.2),(83.6,112.2)],0)
 motor_via('A1',83.6,112.2)
 wire('A1',[(83.6,112.2),(83.6,109.55),(82.995,108.945)],2)
 wire('A2',[(65.265,115.165),(66.8,113.63),(66.8,113.5)],2)
 motor_via('A2',66.8,113.5)
 wire('A2',[(66.8,113.5),(80.495,113.5)],0)
 motor_via('A2',80.495,113.5)
 wire('A2',[(80.495,113.5),(80.495,108.945)],2)
 print(prefix,'four motor phases routed at 1.00 mm',flush=True)
(WORK/'partial_routes.json').write_text(json.dumps(new))
for net,a,b,width in signal_repair:
 route(net,a,b,width,start_layers=(2,),finish_layers=(2,))
route('/S_EN_R_N',pad('U4','8')['pos'],pad('A5','J1.1')['pos'],.3,start_layers=(0,))
route('/S_STEP_R',pad('U4','3')['pos'],pad('A5','J1.7')['pos'],.3,start_layers=(0,))
route('/S_DIR_R',pad('U4','6')['pos'],pad('A5','J1.8')['pos'],.3,start_layers=(0,))
route('/DIAG_L',pad('A3','EXT1.3')['pos'],pad('A4','17')['pos'],.2)
route('/DIAG_R',pad('A3','EXT1.6')['pos'],pad('A5','17')['pos'],.3)
for a,b in [(('U2','1'),('C5','1')),(('U2','1'),('U3','14')),
            (('U3','14'),('C7','1')),(('U3','14'),('U4','14')),
            (('U4','14'),('C6','1')),(('U4','14'),('A5','J1.2')),
            (('A5','J1.2'),('A5','J2.7')),(('U4','14'),('A4','J2.7'))]:
 route('/VIO_SW',pad(*a)['pos'],pad(*b)['pos'],.3,
       start_layers=tuple(int(l) for l in pad(*a)['polygons']),finish_layers=tuple(int(l) for l in pad(*b)['polygons']))
for a,b in [(('R6','2'),('R7','1')),(('R7','1'),('A4','J1.4')),(('A4','J1.4'),('A5','J1.4'))]:
 route('/TMC_UART',pad(*a)['pos'],pad(*b)['pos'],.3,
       start_layers=tuple(int(l) for l in pad(*a)['polygons']),finish_layers=tuple(int(l) for l in pad(*b)['polygons']))
connected=[pad('A3','EXT1.1')]
remaining=[q for q in d['pads'] if q['net']=='/3V3' and q['uuid']!=connected[0]['uuid']]
while remaining:
 _,a,b=min((math.dist(a['pos'],b['pos']),a,b) for a in connected for b in remaining)
 route('/3V3',a['pos'],b['pos'],.3,
       start_layers=tuple(int(l) for l in a['polygons']),finish_layers=tuple(int(l) for l in b['polygons']))
 connected.append(b);remaining.remove(b)

plan=dict(remove_nets=sorted(REMOVE),remove_tracks=sorted(removed_ground|removed_extra),tracks=new,
          footprint_moves={'C8':[0,-4.8],'C9':[0,-4.8],'J3':[0,-5.0],'J4':[0,-5.0]})
(WORK/'route_plan.json').write_text(json.dumps(plan,indent=2))
print('Plan saved',len(new),'tracks/vias',flush=True)
