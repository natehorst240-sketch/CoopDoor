import json, sys
import pcbnew as p
b = p.LoadBoard(sys.argv[1])
mm = p.ToMM
def chain(c):
    return [mm(c.CPoint(i)) for i in range(c.PointCount())]
d = {'tracks': [], 'pads': [], 'zones': []}
for t in b.GetTracks():
    d['tracks'].append(dict(start=mm(t.GetStart()),end=mm(t.GetEnd()),width=mm(t.GetWidth(p.F_Cu) if isinstance(t,p.PCB_VIA) else t.GetWidth()),
                            layer=t.GetLayer(),net=t.GetNetname(),via=isinstance(t,p.PCB_VIA)))
for f in b.GetFootprints():
    for x in f.Pads():
        d['pads'].append(dict(pos=mm(x.GetPosition()),size=mm(x.GetSize()),angle=x.GetOrientationDegrees(),
                              ref=f.GetReference(),number=x.GetNumber(),net=x.GetNetname(),
                              hole=mm(x.GetDrillSize()),shape=x.GetShape()))
for z in b.Zones():
    for layer in [p.F_Cu,p.B_Cu]:
        if not z.IsOnLayer(layer): continue
        ps=z.GetFilledPolysList(layer)
        for i in range(ps.OutlineCount()):
            d['zones'].append(dict(layer=layer,net=z.GetNetname(),outer=chain(ps.COutline(i)),
                                  holes=[chain(ps.CHole(i,j)) for j in range(ps.HoleCount(i))]))
json.dump(d,open(sys.argv[2],'w'))
