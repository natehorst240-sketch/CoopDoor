from pathlib import Path
import pcbnew as p
import json
ROOT=Path(__file__).resolve().parent.parent
W=ROOT/'power_routing_review'
b=p.LoadBoard(str(W/'candidate.kicad_pcb'))
def chain(c):return [p.ToMM(c.CPoint(i)) for i in range(c.PointCount())]
d={'tracks':[],'pads':[],'zones':[]}
for t in b.GetTracks():
 via=isinstance(t,p.PCB_VIA)
 d['tracks'].append(dict(uuid=t.m_Uuid.AsString(),net=t.GetNetname(),layer=t.GetLayer(),start=p.ToMM(t.GetStart()),end=p.ToMM(t.GetEnd()),width=p.ToMM(t.GetWidth(p.F_Cu) if via else t.GetWidth()),via=via,drill=p.ToMM(t.GetDrillValue()) if via else 0))
for f in b.GetFootprints():
 for q in f.Pads():
  polys={}
  for layer in [0,2]:
   if q.IsOnLayer(layer):
    ps=p.SHAPE_POLY_SET();q.TransformShapeToPolygon(ps,layer,0,p.FromMM(.002),p.ERROR_OUTSIDE)
    polys[str(layer)]=[chain(ps.COutline(i)) for i in range(ps.OutlineCount())]
  d['pads'].append(dict(uuid=q.m_Uuid.AsString(),ref=f.GetReference(),num=q.GetNumber(),net=q.GetNetname(),pos=p.ToMM(q.GetPosition()),drill=p.ToMM(q.GetDrillSize()),polygons=polys))
for z in b.Zones():
 for layer in [0,2]:
  if not z.IsOnLayer(layer):continue
  ps=z.GetFilledPolysList(layer)
  for i in range(ps.OutlineCount()):
   d['zones'].append(dict(net=z.GetNetname(),layer=layer,outer=chain(ps.COutline(i)),holes=[chain(ps.CHole(i,j)) for j in range(ps.HoleCount(i))]))
(W/'candidate_geometry.json').write_text(json.dumps(d))
print('Copper geometry dumped')
