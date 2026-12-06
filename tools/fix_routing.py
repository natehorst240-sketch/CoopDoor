"""Apply routing repairs to a review copy; run with KiCad 10's Python."""
from pathlib import Path
import shutil
import pcbnew as pcb

ROOT = Path(__file__).resolve().parent.parent
REVIEW = ROOT / 'routing_review'
WORK = REVIEW / 'working'
WORK.mkdir(exist_ok=True)
SOURCE = ROOT / 'coop_carrierrevD.kicad_pcb'
TARGET = WORK / SOURCE.name
backup = REVIEW / 'coop_carrierrevD.before-routing.kicad_pcb'
if not backup.exists():
    shutil.copyfile(SOURCE, backup)
shutil.copyfile(REVIEW / 'backup_project.kicad_pro', TARGET.with_suffix('.kicad_pro'))
board = pcb.LoadBoard(str(backup))
ground_net = next(n.GetNetCode() for n in board.GetNetInfo().NetsByNetcode().values()
                  if n.GetNetname() == '/GND')
changes = []
thermal_ids = []
for track in list(board.GetTracks()):
    if not isinstance(track, pcb.PCB_VIA) and track.GetWidth() < pcb.FromMM(0.2):
        track.SetWidth(pcb.FromMM(0.2))
        changes.append(f'Widened {track.m_Uuid.AsString()} to 0.20 mm')

# These pads have too little space for the board-wide 0.5 mm thermal gap.
# Keep thermal reliefs and the two-spoke rule; use local, narrower reliefs.
for ref, number in [('U3', '4'), ('U3', '7'), ('Q2', '2'),
                    ('A4', 'J2.2'), ('A3', 'EXT2.12'), ('C5', '2')]:
    pad = next(p for p in board.FindFootprintByReference(ref).Pads()
               if p.GetNumber() == number)
    thermal_ids.append(pad.m_Uuid.AsString())
    if (ref, number) == ('A4', 'J2.2'):
        pad.SetThermalSpokeAngleDegrees(0)
    changes.append(f'Set {ref}.{number} thermal gap/spokes to 0.25 mm')

# Two vias duplicate plated pad holes; two others have no layer transition.
duplicate_vias = {'bf2a8498-e0b8-4315-98d1-99db80117eeb',
                  '14d6b918-03e7-470c-b420-9ee39a2b2d6f',
                  '49c2a92b-eef8-43e3-8983-099ffdeaf466',
                  'b614ba93-212f-40d9-bd7b-1188f0c52682'}
for track in list(board.GetTracks()):
    if track.m_Uuid.AsString() in duplicate_vias:
        board.Remove(track)
        changes.append(f'Removed redundant via {track.m_Uuid.AsString()}')

def trace(points, layer=pcb.F_Cu, width=0.3):
    for start, end in zip(points, points[1:]):
        t = pcb.PCB_TRACK(board)
        t.SetStart(pcb.VECTOR2I(*(pcb.FromMM(v) for v in start)))
        t.SetEnd(pcb.VECTOR2I(*(pcb.FromMM(v) for v in end)))
        t.SetWidth(pcb.FromMM(width))
        t.SetLayer(layer)
        t.SetNetCode(ground_net)
        board.Add(t)

def via(x, y):
    v = pcb.PCB_VIA(board)
    v.SetPosition(pcb.VECTOR2I(pcb.FromMM(x), pcb.FromMM(y)))
    v.SetWidth(pcb.FromMM(0.6))
    v.SetDrill(pcb.FromMM(0.3))
    v.SetViaType(pcb.VIATYPE_THROUGH)
    v.SetLayerPair(pcb.F_Cu, pcb.B_Cu)
    v.SetNetCode(ground_net)
    board.Add(v)

trace([(69.86, 52.16), (69.86, 56.1)], pcb.B_Cu, 0.4)
trace([(67.805,115.165), (67.805,113.5)], width=0.4)
trace([(59.27, 63.415), (57.8, 63.415)])
trace([(59.27, 67.225), (57.8, 67.225)])
trace([(59.27, 71.035), (59.27, 71.8)])
for pos in [(57.8,63.415), (57.8,67.225), (59.27,71.8)]:
    via(*pos)
trace([(57.8,63.415), (57.8,70.33), (59.27,71.8)], pcb.B_Cu)
trace([(82.025,63.795), (82.545,63.795), (82.85,64.1)])
trace([(82.025,67.595), (82.8,67.595)])
for pos in [(82.85,64.1), (82.8,67.595)]:
    via(*pos)
trace([(82.85,64.1), (82.85,67.545), (82.8,67.595)], pcb.B_Cu)
changes.append('Added explicit ground routes for A3.EXT2.12, U3.4/U3.7, C5.2, and A4.J2.2')
pcb.SaveBoard(str(TARGET), board)
text = TARGET.read_text(encoding='utf-8')
for uid in thermal_ids:
    marker = f'\n\t\t\t(uuid "{uid}")'
    assert text.count(marker) == 1
    text = text.replace(marker, '\n\t\t\t(thermal_gap 0.25)\n\t\t\t(thermal_bridge_width 0.25)' + marker)
TARGET.write_text(text, encoding='utf-8')
(REVIEW / 'routing_changes.txt').write_text('\n'.join(changes) + '\n')
print('\n'.join(changes))
print(TARGET)
