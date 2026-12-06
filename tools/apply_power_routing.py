"""Apply a reviewed plan to the candidate, preserving the original backup."""
from pathlib import Path
import json,shutil,uuid
import pcbnew as p
ROOT=Path(__file__).resolve().parent.parent
WORK=ROOT/'power_routing_review'
plan=json.loads((WORK/'route_plan.json').read_text())
b=p.LoadBoard(str(WORK/'before.kicad_pcb'))
netcodes={n.GetNetname():n.GetNetCode() for n in b.GetNetInfo().NetsByNetcode().values()}
for ref,(dx,dy) in plan.get('footprint_moves',{}).items():
    b.FindFootprintByReference(ref).Move(p.VECTOR2I(p.FromMM(dx),p.FromMM(dy)))
zones_to_remove=[z for z in b.Zones() if z.GetNetname()=='/3V3']
for f in b.GetFootprints():
    if f.GetReference() in {'J1','A2','A4','A5','C4','C8','C9','D1'}:
        for pad in f.Pads():
            if pad.GetNetname()=='/GND':pad.SetLocalZoneConnection(p.ZONE_CONNECTION_FULL)
    if f.GetReference() in {'U4','C5'}:
        for pad in f.Pads():
            if pad.GetNetname()=='/GND':pad.SetLocalZoneConnection(p.ZONE_CONNECTION_FULL)
for z in zones_to_remove:b.Remove(z)
print('Footprints prepared',flush=True)
remove=set(plan['remove_tracks'])
for t in list(b.GetTracks()):
    if t.GetNetname() in plan['remove_nets'] or t.m_Uuid.AsString() in remove:
        b.Remove(t)
    elif t.GetNetname()=='/VM12_RAW' and not isinstance(t,p.PCB_VIA):
        t.SetWidth(p.FromMM(1.0))
print('Old tracks removed',flush=True)
for t in plan['tracks']:
    if t['via']:
        item=p.PCB_VIA(b)
        item.SetPosition(p.VECTOR2I(*(p.FromMM(v) for v in t['start'])))
        item.SetWidth(p.FromMM(t['width']))
        item.SetDrill(p.FromMM(t['drill']))
        item.SetViaType(p.VIATYPE_THROUGH)
        item.SetLayerPair(p.F_Cu,p.B_Cu)
    else:
        item=p.PCB_TRACK(b)
        item.SetStart(p.VECTOR2I(*(p.FromMM(v) for v in t['start'])))
        item.SetEnd(p.VECTOR2I(*(p.FromMM(v) for v in t['end'])))
        item.SetLayer(t['layer'])
        item.SetWidth(p.FromMM(t['width']))
    item.SetNetCode(netcodes[t['net']]);b.Add(item)
print('New tracks added',flush=True)
target=WORK/'candidate.kicad_pcb'
p.SaveBoard(str(target),b)
text=target.read_text(encoding='utf-8')
ground='''
 (zone
  (net "/GND") (layer "B.Cu") (uuid "%s")
  (name "Motor and battery ground return") (hatch edge 0.5) (priority 2)
  (connect_pads yes (clearance 0.25)) (min_thickness 0.25)
  (fill yes (thermal_gap 0.25) (thermal_bridge_width 0.8))
  (polygon (pts (xy 5.775 17.6) (xy 104.775 17.6)
                (xy 104.775 116.6) (xy 5.775 116.6)))
 )
'''%uuid.uuid4()
pos=text.rfind(')');text=text[:pos]+ground+text[pos:]
target.write_text(text,encoding='utf-8')
shutil.copyfile(WORK/'before.kicad_pro',target.with_suffix('.kicad_pro'))
print(target)
