"""Prepare a backed-up PCB routing candidate and its exact copper geometry."""
from pathlib import Path
import pcbnew as p
import json
import shutil

ROOT=Path(__file__).resolve().parent.parent
WORK=ROOT/'power_routing_review'
SOURCE=WORK/'before.kicad_pcb'
TARGET=WORK/'candidate.kicad_pcb'
b=p.LoadBoard(str(SOURCE))
for ref,dy in [('C8',-4.8),('C9',-4.8),('J3',-5.0),('J4',-5.0)]:
    b.FindFootprintByReference(ref).Move(p.VECTOR2I(0,p.FromMM(dy)))
phases={'/L_A1','/L_A2','/L_B1','/L_B2','/R_A1','/R_A2','/R_B1','/R_B2'}
for t in b.GetTracks():
    if not isinstance(t,p.PCB_VIA) and t.GetNetname() in phases|{'/VM12','/VM12_RAW'}:
        t.SetWidth(p.FromMM(1.0))
p.SaveBoard(str(TARGET),b)
shutil.copyfile(WORK/'before.kicad_pro',TARGET.with_suffix('.kicad_pro'))

def chain(c):
    return [p.ToMM(c.CPoint(i)) for i in range(c.PointCount())]
d={'tracks':[], 'pads':[], 'keepouts':[], 'footprints':[]}
for t in b.GetTracks():
    via=isinstance(t,p.PCB_VIA)
    d['tracks'].append(dict(uuid=t.m_Uuid.AsString(),net=t.GetNetname(),layer=t.GetLayer(),
        start=p.ToMM(t.GetStart()),end=p.ToMM(t.GetEnd()),width=p.ToMM(t.GetWidth(p.F_Cu) if via else t.GetWidth()),
        via=via,drill=p.ToMM(t.GetDrillValue()) if via else 0))
for f in b.GetFootprints():
    d['footprints'].append(dict(ref=f.GetReference(),pos=p.ToMM(f.GetPosition()),angle=f.GetOrientationDegrees()))
    for pad in f.Pads():
        polys={}
        for layer in [p.F_Cu,p.B_Cu]:
            if pad.IsOnLayer(layer):
                ps=p.SHAPE_POLY_SET()
                pad.TransformShapeToPolygon(ps,layer,0,p.FromMM(.002),p.ERROR_OUTSIDE)
                polys[str(layer)]=[chain(ps.COutline(i)) for i in range(ps.OutlineCount())]
        d['pads'].append(dict(ref=f.GetReference(),num=pad.GetNumber(),uuid=pad.m_Uuid.AsString(),net=pad.GetNetname(),
            pos=p.ToMM(pad.GetPosition()),size=p.ToMM(pad.GetSize()),drill=p.ToMM(pad.GetDrillSize()),polygons=polys))
    for z in f.Zones():
        if z.GetIsRuleArea() and z.GetDoNotAllowTracks():
            ps=z.Outline()
            d['keepouts'].append(dict(layers=[l for l in [p.F_Cu,p.B_Cu] if z.IsOnLayer(l)],polygons=[chain(ps.COutline(i)) for i in range(ps.OutlineCount())]))
(WORK/'route_geometry.json').write_text(json.dumps(d))
print('candidate',TARGET)
print('Power pads',[(x['ref'],x['num'],x['net'],x['pos'],x['size']) for x in d['pads'] if x['ref'] in {'Q1','F1','F2','J1','A2'}])
