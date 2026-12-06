"""Re-place coop_carrierrevD.kicad_pcb onto a 100 x 100 mm outline.

Run with KiCad's Python:
  "C:/Program Files/KiCad/10.0/bin/python.exe" tools/place_100mm.py [--write]

Without --write it only reports courtyard overlaps. With --write it backs up
the board (.pre-100mm.bak), moves footprints, deletes all tracks/vias (they
cannot survive the move), redraws Edge.Cuts and marks reserved spots on
User.Comments for parts that arrive with Update PCB from Schematic (F8).
"""
import shutil
import sys
from pathlib import Path

import pcbnew

BOARD = Path(__file__).resolve().parent.parent / "coop_carrierrevD.kicad_pcb"
X0, Y0, W, H = 5.275, 17.1, 100.0, 100.0
MM = pcbnew.FromMM

# ref: (rotation deg, ("crt", left, top) | ("pos", x, y))
PLACE = {
    # corner holes, 5 mm in from each edge
    "H1": (0, ("pos", 10.3, 22.9)), "H3": (0, ("pos", 100.25, 22.9)),
    "H2": (0, ("pos", 10.3, 111.6)), "H4": (0, ("pos", 100.25, 111.6)),
    # top band
    "A1": (0, ("crt", 5.6, 27.7)),
    "A3": (-90, ("pos", 97.8, 29.3)),          # antenna keep-out stays over the right edge
    "J7": (0, ("crt", 76.5, 18.0)),
    "R10": (0, ("crt", 86.0, 18.2)),
    "C2": (180, ("crt", 90.5, 24.3)),
    "J2": (90, ("crt", 64.0, 58.3)),            # next to A3 MCU_BAT pad
    # middle band, upper: boost + logic
    "A2": (0, ("crt", 5.6, 62.3)),
    "C6": (180, ("crt", 49.5, 60.0)),
    "U4": (0, ("crt", 49.0, 62.6)),
    "C7": (180, ("crt", 58.5, 60.0)),
    "U3": (0, ("crt", 58.0, 62.6)),
    "R4": (0, ("crt", 67.0, 63.0)),
    "R5": (0, ("crt", 67.0, 65.6)),
    "R6": (0, ("crt", 67.0, 68.2)),
    "R7": (0, ("crt", 67.0, 70.8)),
    "U2": (0, ("crt", 75.0, 63.0)),
    "C5": (90, ("crt", 81.0, 63.0)),
    "C11": (90, ("crt", 81.0, 67.2)),
    "J5": (180, ("crt", 94.1, 60.0)),           # Hall L, right edge
    "J6": (180, ("crt", 94.1, 67.5)),           # Hall R, right edge
    # middle band, lower: battery switch + 12 V
    "C3": (90, ("crt", 5.6, 79.0)),
    "Q1": (90, ("crt", 13.5, 79.0)),
    "R1": (-90, ("crt", 19.5, 79.0)),
    "Q2": (90, ("crt", 19.5, 83.2)),
    "R2": (-90, ("crt", 23.4, 83.2)),
    "F1": (0, ("crt", 18.0, 90.0)),
    "F2": (0, ("crt", 30.0, 79.0)),
    "D1": (0, ("crt", 36.0, 88.0)),
    "C4": (0, ("crt", 47.5, 79.0)),
    # battery: anchor where the J1 screw terminal will land after F8
    "BT1": (0, ("pos", 8.8, 94.9)),
    # bottom band: drivers, motor connectors on bottom edge
    "A5": (-90, ("crt", 15.5, 100.9)),
    "C8": (0, ("crt", 37.0, 102.0)),
    "J4": (180, ("crt", 37.0, 110.0)),
    "A4": (-90, ("crt", 51.0, 100.9)),
    "C9": (0, ("crt", 72.5, 102.0)),
    "J3": (180, ("crt", 72.5, 110.0)),
}

# spots for parts that F8 will add (left, top, right, bottom, label)
RESERVED = [
    (5.6, 89.0, 17.2, 100.7, "J1 screw terminal (replaces BT1), wire entry to left edge"),
    (23.4, 79.0, 29.4, 82.9, "R13 4.7k"),
    (26.0, 83.2, 29.4, 87.2, "C13 22nF"),
    (94.1, 75.2, 105.1, 82.2, "J8 manual button"),
    (84.0, 72.5, 93.6, 82.2, "R11 R12 C12"),
]
UNMOVED_OK = set()


def courtyard(fp):
    layer = pcbnew.B_CrtYd if fp.IsFlipped() else pcbnew.F_CrtYd
    c = fp.GetCourtyard(layer)
    return c.BBox() if c.OutlineCount() else fp.GetBoundingBox(False, False)


def place(board):
    for ref, (rot, (mode, x, y)) in PLACE.items():
        fp = board.FindFootprintByReference(ref)
        if fp is None:
            raise SystemExit(f"{ref} not on board")
        if fp.IsFlipped():
            fp.Flip(fp.GetPosition(), pcbnew.FLIP_DIRECTION_LEFT_RIGHT)
        fp.SetOrientationDegrees(rot)
        if mode == "pos":
            fp.SetPosition(pcbnew.VECTOR2I(MM(x), MM(y)))
        else:
            r = courtyard(fp)
            fp.Move(pcbnew.VECTOR2I(MM(x) - r.GetLeft(), MM(y) - r.GetTop()))
    missing = {f.GetReference() for f in board.GetFootprints()} - set(PLACE) - UNMOVED_OK
    if missing:
        raise SystemExit(f"no placement for {sorted(missing)}")


def check(board):
    boxes = {f.GetReference(): courtyard(f) for f in board.GetFootprints()}
    edge = pcbnew.BOX2I(pcbnew.VECTOR2I(MM(X0), MM(Y0)), pcbnew.VECTOR2I(MM(W), MM(H)))
    problems = []
    refs = sorted(boxes)
    for i, a in enumerate(refs):
        ba = boxes[a]
        if not edge.Contains(ba) and a != "A3":
            problems.append(f"{a} leaves the outline")
        for b in refs[i + 1:]:
            if ba.Intersects(boxes[b]) and "BT1" not in (a, b):
                problems.append(f"{a} overlaps {b}")
        for l, t, r, bt, lab in RESERVED:
            rb = pcbnew.BOX2I(pcbnew.VECTOR2I(MM(l), MM(t)), pcbnew.VECTOR2I(MM(r - l), MM(bt - t)))
            if a != "BT1" and ba.Intersects(rb):
                problems.append(f"{a} sits in reserved spot '{lab}'")
    return problems


def finish(board):
    # collect first: in KiCad 10 GetDrawings() fails after tracks are removed
    edges = [d for d in board.GetDrawings() if d.GetLayer() == pcbnew.Edge_Cuts]
    tracks = list(board.GetTracks())
    for d in edges:
        board.Remove(d)
    for t in tracks:
        board.Remove(t)
    rect = pcbnew.PCB_SHAPE(board, pcbnew.SHAPE_T_RECTANGLE)
    rect.SetLayer(pcbnew.Edge_Cuts)
    rect.SetWidth(MM(0.05))
    rect.SetStart(pcbnew.VECTOR2I(MM(X0), MM(Y0)))
    rect.SetEnd(pcbnew.VECTOR2I(MM(X0 + W), MM(Y0 + H)))
    board.Add(rect)
    for l, t, r, bt, lab in RESERVED:
        box = pcbnew.PCB_SHAPE(board, pcbnew.SHAPE_T_RECTANGLE)
        box.SetLayer(pcbnew.Cmts_User)
        box.SetWidth(MM(0.1))
        box.SetStart(pcbnew.VECTOR2I(MM(l), MM(t)))
        box.SetEnd(pcbnew.VECTOR2I(MM(r), MM(bt)))
        board.Add(box)
        txt = pcbnew.PCB_TEXT(board)
        txt.SetLayer(pcbnew.Cmts_User)
        txt.SetText(lab)
        txt.SetTextSize(pcbnew.VECTOR2I(MM(0.8), MM(0.8)))
        txt.SetTextThickness(MM(0.1))
        txt.SetHorizJustify(pcbnew.GR_TEXT_H_ALIGN_LEFT)
        txt.SetPosition(pcbnew.VECTOR2I(MM(l + 0.2), MM(t + 0.8)))
        board.Add(txt)


def main():
    board = pcbnew.LoadBoard(str(BOARD))
    place(board)
    problems = check(board)
    print("\n".join(problems) if problems else "no courtyard overlaps")
    if "--write" in sys.argv:
        if problems:
            raise SystemExit("not writing: fix overlaps first")
        bak = BOARD.with_name(BOARD.name + ".pre-100mm.bak")
        if not bak.exists():
            shutil.copy2(BOARD, bak)
        finish(board)
        board.Save(str(BOARD))
        print("written", BOARD)


if __name__ == "__main__":
    main()
