from pathlib import Path
import json
import pcbnew as p
W=Path(__file__).resolve().parent.parent/'power_routing_review'
b=p.LoadBoard(str(W/'candidate.kicad_pcb'))
code=next(n.GetNetCode() for n in b.GetNetInfo().NetsByNetcode().values() if n.GetNetname()=='/GND')
for ref in ['C2','J6']:
 for q in b.FindFootprintByReference(ref).Pads():
  if q.GetNetname()=='/GND':q.SetLocalZoneConnection(p.ZONE_CONNECTION_FULL)
def point(a):return p.VECTOR2I(*(p.FromMM(v) for v in a))
stitches=json.loads((W/'ground_stitches.json').read_text())
vias=stitches['vias']
for pos in vias:
 v=p.PCB_VIA(b);v.SetPosition(point(pos));v.SetWidth(p.FromMM(.6));v.SetDrill(p.FromMM(.3))
 v.SetViaType(p.VIATYPE_THROUGH);v.SetLayerPair(p.F_Cu,p.B_Cu);v.SetNetCode(code);b.Add(v)
segments=list(zip(stitches['r2_path'],stitches['r2_path'][1:]))
segments+=list(zip(stitches['q2_path'],stitches['q2_path'][1:]))
for a,c in segments:
 t=p.PCB_TRACK(b);t.SetStart(point(a));t.SetEnd(point(c));t.SetWidth(p.FromMM(.3));t.SetLayer(p.F_Cu);t.SetNetCode(code);b.Add(t)
p.SaveBoard(str(W/'candidate.kicad_pcb'),b)
print('Ground stitches and explicit return added')
