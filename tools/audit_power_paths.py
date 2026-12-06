"""Read-only trace resistance and current screening for the saved PCB.

Run with KiCad 10's bundled Python. No board or schematic is modified.
"""
from pathlib import Path
from collections import defaultdict
import heapq
import json
import math
import sys
import pcbnew as p

ROOT = Path(__file__).resolve().parent.parent
board = p.LoadBoard(str(Path(sys.argv[1]) if len(sys.argv)>1 else ROOT / 'coop_carrierrevD.kicad_pcb'))
OUT = Path(sys.argv[2]) if len(sys.argv)>2 else ROOT / 'routing_review'
RHO = 1.72e-8
THICKNESS_MM = 0.035  # Both outer copper layers in this board's stackup.

def width_for(current, rise=10):
    # Brooks/Adam fit to IPC-2152, outer layer; dimensions in mils.
    return (215.3 * current**2 / (rise * (THICKNESS_MM / .0254)))**(1 / 1.15) * .0254

def current_for(width, rise=10):
    return math.sqrt(rise * (width / .0254)**1.15 * (THICKNESS_MM / .0254) / 215.3)

def temperature(current, width):
    return 215.3 * current**2 * (width / .0254)**-1.15 / (THICKNESS_MM / .0254)

def route(net, start, finish):
    tracks = [t for t in board.GetTracks() if t.GetNetname() == net]
    graph = defaultdict(list)
    ends = set()
    def node(point, layer):
        return (point.x, point.y, layer)
    def edge(a, b, resistance, detail=None):
        graph[a].append((b, resistance, detail))
        graph[b].append((a, resistance, detail))
    for t in tracks:
        if isinstance(t, p.PCB_VIA):
            a, b = node(t.GetPosition(), p.F_Cu), node(t.GetPosition(), p.B_Cu)
            # Nominal barrel resistance, 25 um plating and 1.6 mm board.
            resistance = RHO * .0016 / (math.pi * (p.ToMM(t.GetDrillValue()) + .025) * .025 * 1e-6)
            edge(a, b, resistance, {'via': t.m_Uuid.AsString()})
            ends.update([a, b])
        else:
            ends.update([node(t.GetStart(), t.GetLayer()), node(t.GetEnd(), t.GetLayer())])
    for t in tracks:
        if isinstance(t, p.PCB_VIA):
            continue
        a, b = node(t.GetStart(), t.GetLayer()), node(t.GetEnd(), t.GetLayer())
        dx, dy = b[0] - a[0], b[1] - a[1]
        length = math.hypot(dx, dy)
        points = []
        for n in ends:
            if n[2] != a[2] or not length:
                continue
            along = ((n[0]-a[0])*dx + (n[1]-a[1])*dy) / length**2
            perpendicular = abs((n[0]-a[0])*dy - (n[1]-a[1])*dx) / length
            if -1e-9 <= along <= 1+1e-9 and perpendicular < 2:
                points.append((along, n))
        points.sort()
        for (_, n1), (_, n2) in zip(points, points[1:]):
            mm_length = math.hypot(n1[0]-n2[0], n1[1]-n2[1]) / 1e6
            width = p.ToMM(t.GetWidth())
            resistance = RHO * mm_length * .001 / (width * THICKNESS_MM * 1e-6)
            edge(n1, n2, resistance, dict(uuid=t.m_Uuid.AsString(), width_mm=width, length_mm=mm_length,
                                        layer=t.GetLayerName(), start_mm=p.ToMM(t.GetStart()), end_mm=p.ToMM(t.GetEnd())))
    for f in board.GetFootprints():
        for pad in f.Pads():
            if pad.GetNetname() != net:
                continue
            pad_node = ('pad', f.GetReference(), pad.GetNumber())
            for n in ends:
                if pad.IsOnLayer(n[2]) and pad.HitTest(p.VECTOR2I(n[0], n[1])):
                    edge(pad_node, n, 0)
    src, dst = ('pad', *start), ('pad', *finish)
    dist, parent, queue = {src: 0}, {}, [(0, 0, src)]
    counter = 0
    while queue:
        r, _, n = heapq.heappop(queue)
        if r != dist[n]:
            continue
        if n == dst:
            break
        for nxt, weight, detail in graph[n]:
            candidate = r + weight
            if candidate < dist.get(nxt, float('inf')):
                dist[nxt] = candidate
                parent[nxt] = (n, detail)
                counter += 1
                heapq.heappush(queue, (candidate, counter, nxt))
    if dst not in dist:
        return dict(net=net, start=start, finish=finish, error='No path in track/pad-only graph')
    details, n = [], dst
    while n != src:
        n, item = parent[n]
        if item:
            details.append(item)
    details.reverse()
    return dict(net=net, start=start, finish=finish, resistance_ohm=dist[dst],
                length_mm=sum(x.get('length_mm', 0) for x in details),
                min_width_mm=min(x['width_mm'] for x in details if 'width_mm' in x), segments=details)

pairs = [('/PACK_PLUS', ('J1', '1'), ('F1', '1')),
         ('/VBAT', ('F1', '2'), ('Q1', '1')),
         ('/VBAT', ('F1', '2'), ('A1', '5')),
         ('/BOOST_IN', ('Q1', '5'), ('A2', '1')),
         ('/VM12_RAW', ('A2', '4'), ('F2', '1')),
         ('/VM12', ('F2', '2'), ('A4', 'J2.1')),
         ('/VM12', ('F2', '2'), ('A5', 'J2.1'))]
for net, driver, pin, connector, terminal in [('/L_A2','A4','J2.3','J3','2'),('/L_A1','A4','J2.4','J3','1'),
        ('/L_B1','A4','J2.5','J3','3'),('/L_B2','A4','J2.6','J3','4'),
        ('/R_A2','A5','J2.3','J4','2'),('/R_A1','A5','J2.4','J4','1'),
        ('/R_B1','A5','J2.5','J4','3'),('/R_B2','A5','J2.6','J4','4')]:
    pairs.append((net, (driver,pin), (connector,terminal)))
paths = [route(*pair) for pair in pairs]
screen = [dict(width_mm=w, current_A_10C=current_for(w), rise_C_at_2A=temperature(2,w),
               rise_C_at_5A=temperature(5,w)) for w in [.2,.3,.4,.8,1,1.2,2,2.5,4.6]]
required = [dict(current_A=i, width_mm_10C=width_for(i), width_mm_20C=width_for(i,20))
            for i in [.1,.3,.5,1,1.4,1.5,2,3,5,7,9.4]]
result = dict(copper_mm=THICKNESS_MM, model='Brooks/Adam IPC-2152 outer-layer fit',
              assumptions='Isolated traces; no credit for nearby pours. DC cold-copper resistance; nominal 25 um via plating.',
              paths=paths, screening=screen, required_widths=required)
(OUT / 'power_path_audit.json').write_text(json.dumps(result, indent=2))
for row in paths:
    brief = {k:v for k,v in row.items() if k != 'segments'}
    print(json.dumps(brief))
print('WIDTH SCREEN', json.dumps(screen))
print('REQUIRED WIDTHS', json.dumps(required))
