from pathlib import Path
import pcbnew as p
W=Path(__file__).resolve().parent.parent/'power_routing_review'
b=p.LoadBoard(str(W/'candidate.kicad_pcb'))
seen=set();duplicates=[];track_seen=set()
for t in b.GetTracks():
 if not isinstance(t,p.PCB_VIA):
  ends=sorted([(t.GetStart().x,t.GetStart().y),(t.GetEnd().x,t.GetEnd().y)])
  key=(t.GetNetCode(),t.GetLayer(),t.GetWidth(),tuple(ends))
  if key in track_seen:duplicates.append(t)
  else:track_seen.add(key)
  continue
 key=(t.GetNetCode(),t.GetPosition().x,t.GetPosition().y,t.GetDrillValue(),t.GetWidth(p.F_Cu))
 if key in seen:duplicates.append(t)
 else:seen.add(key)
for t in duplicates:b.Remove(t)
p.SaveBoard(str(W/'candidate.kicad_pcb'),b)
print('Removed duplicate vias:',len(duplicates))
