from pathlib import Path
import pcbnew as p
W=Path(__file__).resolve().parent.parent/'power_routing_review'
b=p.LoadBoard(str(W/'candidate.kicad_pcb'))
for q in b.FindFootprintByReference('A3').Pads():
 if q.GetNetname()=='/GND':q.SetLocalZoneConnection(p.ZONE_CONNECTION_FULL)
net=next(q.GetNetCode() for q in b.FindFootprintByReference('F2').Pads() if q.GetNumber()=='2')
t=p.PCB_TRACK(b);t.SetStart(p.VECTOR2I(p.FromMM(43.255),p.FromMM(80.965)));t.SetEnd(p.VECTOR2I(p.FromMM(43.255),p.FromMM(84.365)))
t.SetWidth(p.FromMM(1.0));t.SetLayer(p.F_Cu);t.SetNetCode(net);b.Add(t)
p.SaveBoard(str(W/'candidate.kicad_pcb'),b)
