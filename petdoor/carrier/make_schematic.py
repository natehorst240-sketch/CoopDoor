#!/usr/bin/env python3
"""Writes petdoor_carrier.kicad_sch: the dog door carrier board (Pi Zero 2 W,
Pico 2 W, two BTT TMC2209 V1.3, 12 V solenoid lock, IR light, paw buttons).

Every pin gets a short wire and a net label (or a power symbol); parts that
share a label name are connected. Symbols are copied from the KiCad 9 system
libraries, the repo's CoopCarrier.kicad_sym and PetCarrier.kicad_sym, so the
.kicad_sch opens on its own. Run:  python3 make_schematic.py
then check it with:  kicad-cli sch erc petdoor_carrier.kicad_sch
"""
import copy
import os
import re
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
SYSLIB = os.environ.get("KICAD_SYMBOL_DIR", "/usr/share/kicad/symbols")
OUT = os.path.join(HERE, "petdoor_carrier.kicad_sch")
PROJECT = "petdoor_carrier"

# ---------------------------------------------------------------- s-expr
TOK = re.compile(r'\(|\)|"(?:[^"\\]|\\.)*"|[^\s()"]+')


class Sym(str):
    """A bare (unquoted) token."""


def parse(text):
    stack = [[]]
    for m in TOK.finditer(text):
        s = m.group(0)
        if s == "(":
            stack.append([])
        elif s == ")":
            if len(stack) == 1:
                continue  # stray ")" (CoopCarrier.kicad_sym has one at the end)
            x = stack.pop()
            stack[-1].append(x)
        elif s[0] == '"':
            stack[-1].append(re.sub(r'\\(.)', lambda m: {"n": "\n", "t": "\t"}.get(m.group(1), m.group(1)), s[1:-1]))
        else:
            stack[-1].append(Sym(s))
    return stack[0]


def num(v):
    s = ("%.4f" % v).rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def dump(x, ind=0):
    if isinstance(x, list):
        if all(not isinstance(e, list) for e in x):
            return "(" + " ".join(dump(e) for e in x) + ")"
        out = "(" + dump(x[0])
        for e in x[1:]:
            if isinstance(e, list):
                out += "\n" + "\t" * (ind + 1) + dump(e, ind + 1)
            else:
                out += " " + dump(e)
        return out + "\n" + "\t" * ind + ")"
    if isinstance(x, Sym):
        return str(x)
    if isinstance(x, bool):
        return "yes" if x else "no"
    if isinstance(x, (int, float)):
        return num(float(x))
    return '"' + x.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def find(x, key):
    return [e for e in x if isinstance(e, list) and e and e[0] == key]


def S(*a):
    return [Sym(a[0])] + list(a[1:])


# ---------------------------------------------------------------- libraries
_libs = {}


def lib_file(lib):
    if lib == "CoopCarrier":
        return os.path.join(REPO, "CoopCarrier.kicad_sym")
    if lib == "PetCarrier":
        return os.path.join(HERE, "PetCarrier.kicad_sym")
    return os.path.join(SYSLIB, lib + ".kicad_sym")


def lib_symbols(lib):
    if lib not in _libs:
        root = parse(open(lib_file(lib)).read())[0]
        _libs[lib] = {e[1]: e for e in find(root, "symbol")}
    return _libs[lib]


def flat_symbol(lib_id):
    """The library symbol with any (extends) resolved, named lib:name."""
    lib, name = lib_id.split(":")
    syms = lib_symbols(lib)
    s = copy.deepcopy(syms[name])
    ext = find(s, "extends")
    if ext:
        base = flat_symbol(lib + ":" + ext[0][1])
        own = {p[1]: p for p in find(s, "property")}
        out = [Sym("symbol"), name]
        for e in base[2:]:
            if isinstance(e, list) and e[0] == "property" and e[1] in own:
                out.append(own.pop(e[1]))
            elif isinstance(e, list) and e[0] == "symbol":
                u = copy.deepcopy(e)
                u[1] = name + u[1][len(base[1].split(":")[-1]):]
                out.append(u)
            else:
                out.append(e)
        # properties only the child has go before the unit symbols
        extra = list(own.values())
        idx = next(i for i, e in enumerate(out) if isinstance(e, list) and e[0] == "symbol")
        out[idx:idx] = extra
        s = out
    s[1] = lib_id
    return s


def pins_of(sym):
    """[(number, name, x, y, angle, type)] in symbol coordinates (y up)."""
    out = []
    for u in find(sym, "symbol"):
        m = re.search(r"_(\d+)_(\d+)$", u[1])
        if m and m.group(1) not in ("0", "1"):
            continue  # only unit 1 (every symbol used here has one unit)
        for p in find(u, "pin"):
            at = find(p, "at")[0]
            out.append((str(find(p, "number")[0][1]), find(p, "name")[0][1],
                        float(at[1]), float(at[2]), int(float(at[3])), str(p[1])))
    return out


# ---------------------------------------------------------------- sheet
NS = uuid.UUID("6f1d3c3e-6a2b-4e55-9d0a-2b7f0c1d9e41")
ROOT_UUID = str(uuid.uuid5(NS, "root"))
_n = [0]


def uid(tag=""):
    _n[0] += 1
    return str(uuid.uuid5(NS, "%d:%s" % (_n[0], tag)))


POWER = {"GND": "power:GND", "+12V": "power:+12V", "+5V": "power:+5V", "+3V3": "power:+3V3"}
STUB = 2.54
used_lib = {}
items = []
refs = {}
pwr_count = [0]


def g(v):
    """Snap to the 1.27 mm connection grid."""
    return round(v / 1.27) * 1.27


def fx(size=1.27, hide=False, justify=None):
    e = [Sym("effects"), S("font", S("size", size, size))]
    if justify:
        e.append(S("justify", *[Sym(j) for j in justify.split()]))
    if hide:
        e.append(S("hide", Sym("yes")))
    return e


def prop(name, value, x, y, hide=False, ang=0, justify=None):
    return S("property", name, value, S("at", x, y, ang), fx(hide=hide, justify=justify))


def need(lib_id):
    if lib_id not in used_lib:
        used_lib[lib_id] = flat_symbol(lib_id)
    return used_lib[lib_id]


def symbol(lib_id, ref, value, x, y, footprint="", rot=0, fields=None, ref_at=None, val_at=None,
           val_just="left", val_ang=0):
    sym = need(lib_id)
    x, y = g(x), g(y)
    is_pwr = ref.startswith("#")
    e = S("symbol", S("lib_id", lib_id), S("at", x, y, rot), S("unit", 1),
          S("exclude_from_sim", Sym("no")), S("in_bom", Sym("no" if is_pwr else "yes")),
          S("on_board", Sym("no" if is_pwr else "yes")), S("dnp", Sym("no")),
          S("uuid", uid(ref)))
    rx, ry = ref_at or (x + 2.54, y - 1.27)
    vx, vy = val_at or (x + 2.54, y + 1.27)
    e.append(prop("Reference", ref, rx, ry, hide=is_pwr, justify="left"))
    e.append(prop("Value", value, vx, vy, justify=val_just, ang=val_ang))
    e.append(prop("Footprint", footprint, x, y, hide=True))
    ds = next((p[2] for p in find(sym, "property") if p[1] == "Datasheet"), "")
    e.append(prop("Datasheet", ds, x, y, hide=True))
    for k, v in (fields or {}).items():
        e.append(prop(k, v, x, y, hide=True))
    for number in sorted({p[0] for p in pins_of(sym)}):
        e.append(S("pin", number, S("uuid", uid(ref + number))))
    e.append(S("instances", S("project", PROJECT, S("path", "/" + ROOT_UUID,
                                                    S("reference", ref), S("unit", 1)))))
    items.append(e)
    return x, y, sym


def wire(x1, y1, x2, y2):
    items.append(S("wire", S("pts", S("xy", x1, y1), S("xy", x2, y2)),
                   S("stroke", S("width", 0), S("type", Sym("default"))), S("uuid", uid("w"))))


def label(name, x, y, d):
    ang, just = {(-1, 0): (180, "right bottom"), (1, 0): (0, "left bottom"),
                 (0, -1): (90, "left bottom"), (0, 1): (270, "right bottom")}[d]
    items.append(S("label", name, S("at", x, y, ang), fx(justify=just), S("uuid", uid("l" + name))))


def power(net, x, y, d):
    pwr_count[0] += 1
    ref = "#PWR%03d" % pwr_count[0]
    # Point the symbol away from the pin it sits on. At rot 0 GND hangs below
    # its point and a supply stands above it; KiCad turns symbols
    # counter-clockwise.
    gnd = net == "GND"
    if d == (0, 1):
        rot, va, j = (0 if gnd else 180), (x - 2, y + 5.5), "left"
    elif d == (0, -1):
        rot, va, j = (180 if gnd else 0), (x - 2, y - 5.5), "left"
    elif d == (1, 0):
        rot, va, j = (90 if gnd else 270), (x + (6.5 if gnd else 5), y + 0.6), "left"
    else:
        rot, va, j = (270 if gnd else 90), (x - (6.5 if gnd else 5), y + 0.6), "right"
    symbol(POWER[net], ref, net, x, y, rot=rot, val_at=va, val_just=j, val_ang=90 if rot in (90, 270) else 0)


def no_connect(x, y):
    items.append(S("no_connect", S("at", x, y), S("uuid", uid("nc"))))


def text(s, x, y, size=1.5):
    items.append(S("text", s, S("exclude_from_sim", Sym("no")), S("at", x, y, 0),
                   fx(size=size, justify="left top"), S("uuid", uid("t"))))


def pin_dir(angle):
    # direction from the pin's connection point away from the body, sheet coords (y down)
    return {0: (-1, 0), 180: (1, 0), 90: (0, 1), 270: (0, -1)}[angle]


def part(lib_id, ref, value, x, y, nets, footprint="", fields=None, stub=STUB, stubs=None, **kw):
    """Place a part (rotation 0) and wire every pin to its net.
    nets: {pin number: net name, or None for no-connect}. Pins at the same
    point (stacked) share one stub. A pin missing from nets is an error."""
    x, y, sym = symbol(lib_id, ref, value, x, y, footprint, fields=fields, **kw)
    done = {}
    for number, name, px, py, ang, _ in pins_of(sym):
        if number not in nets:
            raise SystemExit("%s pin %s (%s) has no net" % (ref, number, name))
        net = nets[number]
        X, Y = round(x + px, 4), round(y - py, 4)
        if (X, Y) in done:
            if done[(X, Y)] != net:
                raise SystemExit("%s stacked pins disagree at %s" % (ref, name))
            continue
        done[(X, Y)] = net
        if net is None:
            no_connect(X, Y)
            continue
        dx, dy = pin_dir(ang)
        sl = (stubs or {}).get(number, stub)
        bend = 0
        if isinstance(sl, tuple):  # (length, -1 up / +1 down): turn the corner first
            sl, bend = sl
        ex, ey = X + dx * sl, Y + dy * sl
        wire(X, Y, ex, ey)
        if bend:
            wire(ex, ey, ex, ey + bend * 5.08)
            ey += bend * 5.08
            dx, dy = 0, bend
        if net in POWER:
            power(net, ex, ey, (dx, dy))
        else:
            label(net, ex, ey, (dx, dy))
    refs[ref] = (value, footprint)


def flag(net, x, y):
    """PWR_FLAG: tells ERC this net is driven from off the sheet."""
    pwr_count[0] += 1
    x, y = g(x), g(y)
    symbol("power:PWR_FLAG", "#FLG%03d" % pwr_count[0], "PWR_FLAG", x, y,
           val_at=(x, y - 3.2))
    wire(x, y, x, y + STUB)
    if net in POWER:
        power(net, x, y + STUB, (0, 1))
    else:
        label(net, x, y + STUB, (0, 1))


# footprints (all checked to exist in the KiCad 9 footprint library or this repo)
# Through-hole only.
RAX = "Resistor_THT:R_Axial_DIN0207_L6.3mm_D2.5mm_P10.16mm_Horizontal"
CDISC = "Capacitor_THT:C_Disc_D5.0mm_W2.5mm_P5.00mm"
TO92 = "Package_TO_SOT_THT:TO-92_Inline"
TO220 = "Package_TO_SOT_THT:TO-220-3_Vertical"
DO41 = "Diode_THT:D_DO-41_SOD81_P10.16mm_Horizontal"
XH2 = "Connector_JST:JST_XH_B2B-XH-A_1x02_P2.50mm_Vertical"
XH3 = "Connector_JST:JST_XH_B3B-XH-A_1x03_P2.50mm_Vertical"
XH4 = "Connector_JST:JST_XH_B4B-XH-A_1x04_P2.50mm_Vertical"


def R(ref, val, x, y, a, b, **kw):
    part("Device:R", ref, val, x, y, {"1": a, "2": b}, RAX, **kw)


def C(ref, val, x, y, a, b, fp=CDISC, pol=False):
    part("Device:C_Polarized" if pol else "Device:C", ref, val, x, y, {"1": a, "2": b}, fp)


def box(title, x, y):
    text(title, x, y, size=2.2)


# ================================================================ the board
# A2 sheet (594 x 420 mm). Title block is bottom right (x > 410, y > 375).

# ---- 12 V input -----------------------------------------------------------
box("12 V INPUT  (12 V DC adapter, centre positive)", 20, 22)
part("Connector:Barrel_Jack", "J1", "12V DC jack", 30, 50, {"1": "VIN_RAW", "2": "GND"},
     "Connector_BarrelJack:BarrelJack_Horizontal", ref_at=(22, 42), val_at=(22, 58))
part("Device:Fuse", "F1", "3A mini blade", 60, 50, {"1": "VIN_RAW", "2": "VIN_F"},
     "Fuse:Fuseholder_Blade_Mini_Keystone_3568")
part("Transistor_FET:IRF9540N", "Q1", "IRF9540N", 95, 50,
     {"1": "Q1_GATE", "2": "VIN_F", "3": "+12V"}, TO220,
     fields={"Note": "reverse-polarity switch: drain to input, source to load"})
R("R1", "10k", 120, 50, "Q1_GATE", "GND")
part("Device:D_Zener", "D1", "1N4744A", 145, 50, {"1": "+12V", "2": "Q1_GATE"},
     DO41, ref_at=(141, 45), val_at=(141, 55.5),
     fields={"Note": "gate-source clamp"})
part("Device:D_TVS", "D2", "P6KE18CA", 175, 50, {"1": "+12V", "2": "GND"}, "Diode_THT:D_DO-15_P10.16mm_Horizontal",
     ref_at=(171, 45), val_at=(171, 55.5))
C("C1", "470uF 35V", 200, 50, "+12V", "GND", fp="Capacitor_THT:CP_Radial_D10.0mm_P5.00mm", pol=True)
C("C2", "100nF", 218, 50, "+12V", "GND")
R("R2", "100k", 236, 45, "+12V", "VIN_SENSE")
R("R3", "22k", 236, 82, "VIN_SENSE", "GND")
C("C3", "100nF", 252, 82, "VIN_SENSE", "GND")
flag("+12V", 60, 68)
text("Q1: P-FET, drain to the input, source to the load; R1 turns it on,\n"
     "D1 keeps Vgs under 15 V (IRF9540N: 20 V max). Reverse the adapter and Q1 stays off.\n"
     "12 V sense: 100k/22k gives 2.16 V at 12 V, 2.70 V at 15 V (Pico ADC0).", 90, 74, 1.27)

# ---- 5 V buck module ------------------------------------------------------
box("5 V  (Pololu D36V28F5 step-down module)", 285, 22)
part("PetCarrier:Pololu_D36V28Fx", "U1", "D36V28F5", 305, 50,
     {"1": "+5V", "2": "GND", "3": "GND", "4": "+12V", "5": None, "6": None},
     "PetCarrier:Pololu_D36V28Fx", ref_at=(298, 40), val_at=(298, 42.5),
     fields={"Note": "pinout from Pololu's D36V28Fx dimension drawing (26 Mar 2019)"})
C("C4", "100uF 10V", 340, 50, "+5V", "GND", fp="Capacitor_THT:CP_Radial_D6.3mm_P2.50mm", pol=True)
C("C5", "100nF", 358, 50, "+5V", "GND")
part("Diode:1N5819", "D3", "1N5819", 380, 50, {"1": "VSYS", "2": "+5V"}, DO41,
     ref_at=(376, 45), val_at=(376, 55.5),
     fields={"Note": "5 V to Pico VSYS; blocks Pico USB from back-feeding the 5 V rail"})
flag("VSYS", 372, 66)
text("EN and PG left open. Pololu does not say on this drawing that EN floating = on: check it.\n"
     "+5V feeds the Pi (header pins 2/4), the IR light (JP1) and the Pico via D3.", 285, 72, 1.27)

# ---- Pi Zero 2 W header ---------------------------------------------------
box("PI ZERO 2 W  (2x20 socket; camera, recognition, Wi-Fi)", 20, 100)
pi = {str(n): None for n in range(1, 41)}
pi.update({"1": "PI_3V3", "17": "PI_3V3", "2": "+5V", "4": "+5V",
           "8": "PI_TXD", "10": "PI_RXD", "11": "PAW_OUT", "16": "PAW_IN",
           "13": "IR_EN", "15": "PICO_RESET"})
for n in ("6", "9", "14", "20", "25", "30", "34", "39"):
    pi[n] = "GND"
part("Connector:Raspberry_Pi_2_3", "J2", "Pi Zero 2 W", 70, 180, pi,
     "Connector_PinSocket_2.54mm:PinSocket_2x20_P2.54mm_Vertical", ref_at=(50, 138), val_at=(50, 141))
flag("PI_3V3", 105, 125)
text("Pi pins used: 8 TXD, 10 RXD, 11 GPIO17 paw outside,\n"
     "16 GPIO23 paw inside, 13 GPIO27 IR light, 15 GPIO22 Pico reset.\n"
     "PI_3V3 is the Pi's own 3.3 V: it is NOT joined to the Pico's +3V3.", 20, 228, 1.27)

# ---- Pico 2 W -------------------------------------------------------------
box("PICO 2 W  (motors, lock, door sensors)", 165, 100)
pico = {str(n): None for n in range(1, 41)}
pico.update({
    "1": "PICO_TX", "2": "PICO_RX",              # GP0 UART0 TX, GP1 UART0 RX  -> Pi
    "4": "AUX_SDA", "5": "AUX_SCL",              # GP2, GP3 (I2C1) spare header
    "6": "TMC_TX", "7": "TMC_RX",                # GP4 UART1 TX, GP5 UART1 RX  -> drivers
    "9": "STEP_L", "10": "DIR_L", "11": "EN_L_N",  # GP6-8
    "12": "STEP_R", "14": "DIR_R", "15": "EN_R_N",  # GP9-11
    "16": "DIAG_L", "17": "DIAG_R",              # GP12, GP13
    "19": "LOCK_EN",                             # GP14
    "20": "TMR_L", "21": "TMR_R",                # GP15, GP16
    "24": "STATUS_LED",                          # GP18
    "31": "VIN_SENSE",                           # GP26 ADC0
    "30": "PICO_RUN", "39": "VSYS", "36": "+3V3",
})
for n in ("3", "8", "13", "18", "23", "28", "33", "38"):
    pico[n] = "GND"
part("MCU_Module:RaspberryPi_Pico_W", "A1", "Pico 2 W", 215, 180, pico,
     "Module:RaspberryPi_Pico_Common_THT", ref_at=(185, 136), val_at=(185, 139))
C("C8", "10uF 16V", 270, 140, "+3V3", "GND", fp="Capacitor_THT:CP_Radial_D5.0mm_P2.00mm", pol=True)
R("R13", "1k", 270, 170, "STATUS_LED", "LED_A")
part("Device:LED", "D4", "green", 285, 185, {"1": "GND", "2": "LED_A"}, "LED_THT:LED_D3.0mm",
     ref_at=(281, 180), val_at=(281, 190.5))
part("Connector_Generic:Conn_01x04", "J6", "AUX I2C", 285, 215,
     {"1": "+3V3", "2": "AUX_SDA", "3": "AUX_SCL", "4": "GND"},
     "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical",
     stubs={"1": (5.08, -1), "4": (5.08, 1)})
text("A1 uses KiCad's Pico W symbol (its description covers Pico 2 W).\n"
     "ERC flags A1 pins 3 (GND) and 33 (AGND) as two power outputs joined:\n"
     "that comes from KiCad's symbol; both are ground on the module.", 165, 228, 1.27)

# ---- Drivers --------------------------------------------------------------
box("STEPPER DRIVERS  (BTT TMC2209 V1.3, UART)", 420, 22)
R("R14", "1k", 430, 50, "TMC_TX", "TMC_UART")
R("R15", "1k", 448, 50, "TMC_UART", "TMC_RX")
R("R16", "100k", 466, 50, "+3V3", "EN_L_N")
R("R17", "100k", 484, 50, "+3V3", "EN_R_N")
text("Single-wire UART: Pico TX through 1k onto the bus, RX through 1k.\n"
     "EN pull-ups keep both drivers off until the Pico drives EN low.\n"
     "Address straps: left MS1/MS2 = 0/0 (addr 0), right = 1/0 (addr 1).\n"
     "Set current by UART for the 17HE08-1004S (1.0 A rated).", 425, 68, 1.27)
for side, y, ms1 in (("L", 135, "GND"), ("R", 235, "+3V3")):
    part("CoopCarrier:BTT_TMC2209_StepStick", "A%d" % (2 if side == "L" else 3),
         "BTT TMC2209 V1.3 (%s)" % ("left" if side == "L" else "right"), 460, y,
         {"J1.1": "EN_%s_N" % side, "J1.2": ms1, "J1.3": "GND", "J1.4": "TMC_UART",
          "J1.5": None, "J1.6": "GND", "J1.7": "STEP_" + side, "J1.8": "DIR_" + side,
          "J2.1": "+12V", "J2.2": "GND", "J2.3": side + "_A2", "J2.4": side + "_A1",
          "J2.5": side + "_B1", "J2.6": side + "_B2", "J2.7": "+3V3", "J2.8": "GND",
          "17": "DIAG_" + side, "18": None, "19": None},
         "CoopCarrier:BTT_TMC2209_StepStick", ref_at=(422, y - 36), val_at=(422, y - 33.5))
    part("Connector_Generic:Conn_01x04", "J%d" % (7 if side == "L" else 8),
         "MOTOR_" + side, 525, y, {"1": side + "_A1", "2": side + "_A2", "3": side + "_B1",
                                   "4": side + "_B2"}, XH4)
    C("C%d" % (9 if side == "L" else 11), "100uF 25V", 550, y, "+12V", "GND",
      fp="Capacitor_THT:CP_Radial_D6.3mm_P2.50mm", pol=True)
    C("C%d" % (10 if side == "L" else 12), "100nF", 568, y, "+12V", "GND")
text("MOTOR_L / MOTOR_R: A1-A2 is one coil, B1-B2 the other.", 505, 280, 1.27)

# ---- Small circuits row ---------------------------------------------------
# Pi <-> Pico serial (1k in series both ways: protects either side when the other is unpowered)
box("PI <-> PICO SERIAL", 20, 300)
R("R4", "1k", 30, 322, "PI_TXD", "PICO_RX")
R("R5", "1k", 48, 322, "PICO_TX", "PI_RXD")
text("115200 8N1", 22, 340, 1.27)

# Pi GPIO22 holds the Pico in reset (open collector, so a booting Pi can't)
box("PICO RESET", 75, 300)
R("R30", "10k", 86, 322, "PICO_RESET", "RST_B")
R("R6", "100k", 86, 349, "RST_B", "GND")
part("Transistor_BJT:2N3904", "Q2", "2N3904", 108, 325,
     {"1": "GND", "2": "RST_B", "3": "PICO_RUN"}, TO92,
     ref_at=(114, 323), val_at=(114, 327.5))
part("Switch:SW_Push", "SW1", "RESET", 125, 350, {"1": "PICO_RUN", "2": "GND"},
     "Button_Switch_THT:SW_PUSH_6mm", ref_at=(121, 345), val_at=(121, 356))

# Paw buttons (to the Pi; switch closes to GND)
box("PAW BUTTONS  (to Pi; switch to GND)", 150, 300)
for i, side in enumerate(("OUT", "IN")):
    x = 160 + i * 68
    n = 7 + i * 3
    part("Connector_Generic:Conn_01x02", "J%d" % (3 + i), "PAW_" + side, x, 322,
         {"1": "PAW_%s_SW" % side, "2": "GND"}, XH2)
    R("R%d" % n, "1k", x + 20, 322, "PAW_%s_SW" % side, "PAW_" + side)
    R("R%d" % (n + 1), "10k", x + 38, 322, "PI_3V3", "PAW_" + side)
    C("C%d" % (6 + i), "100nF", x + 38, 354, "PAW_" + side, "GND")


# ---- Load drivers (IR light, lock) -----------------------------------------
# GPIO high: NPN on, PNP on, MOSFET gate at 12 V, load on. GPIO low, floating
# or unpowered: the 100k keeps the NPN off, the 10k keeps the PNP off, the
# gate 10k holds the MOSFET off. Non-inverting, so firmware is unchanged.
def driver(p, en, x0, y0, sw, refs):
    rb, rbe, qn, rc, rpu, qp, rg, qm = refs
    R(rb, "4.7k", x0 + 40, y0, en, p + "_B")
    R(rbe, "100k", x0 + 50, y0 + 16, p + "_B", "GND")
    part("Transistor_BJT:2N3904", qn, "2N3904", x0 + 70, y0 + 4,
         {"1": "GND", "2": p + "_B", "3": p + "_NC"}, TO92,
         ref_at=(x0 + 76, y0 + 2), val_at=(x0 + 76, y0 + 6.5))
    R(rc, "2.2k", x0 + 88, y0, p + "_NC", p + "_PB")
    R(rpu, "10k", x0 + 104, y0, "+12V", p + "_PB")
    part("Transistor_BJT:2N3906", qp, "2N3906", x0 + 128, y0 + 4,
         {"1": "+12V", "2": p + "_PB", "3": p + "_GATE"}, TO92,
         ref_at=(x0 + 134, y0 + 2), val_at=(x0 + 134, y0 + 6.5))
    R(rg, "10k", x0 + 146, y0 + 16, p + "_GATE", "GND")
    part("Transistor_FET:IRF540N", qm, "IRF540N", x0 + 170, y0 + 4,
         {"1": p + "_GATE", "2": sw, "3": "GND"}, TO220,
         ref_at=(x0 + 176, y0 + 2), val_at=(x0 + 176, y0 + 6.5))


# IR illuminator (Pi GPIO27)
box("IR LIGHT  (Pi GPIO27, low-side switch)", 20, 243)
part("Connector_Generic:Conn_01x02", "J5", "IR_LIGHT", 32, 264, {"1": "IR_V", "2": "IR_SW"}, XH2)
part("Jumper:Jumper_3_Open", "JP1", "IR 5V/12V", 37, 284, {"1": "+5V", "2": "IR_V", "3": "+12V"},
     "Connector_PinHeader_2.54mm:PinHeader_1x03_P2.54mm_Vertical", ref_at=(30, 276), val_at=(30, 278.5),
     fields={"Note": "3-pin header + shunt: pick the voltage your IR board needs"})
driver("IR", "IR_EN", 20, 262, "IR_SW", ("R9", "R12", "Q3", "R24", "R25", "Q5", "R26", "Q6"))

# Lock solenoid (Adafruit 412, 12 V; Pico GP14)
box("LOCK SOLENOID  (Adafruit 412, 12 V; Pico GP14)", 215, 243)
part("Connector_Generic:Conn_01x02", "J9", "LOCK", 227, 264, {"1": "+12V", "2": "LOCK_SW"}, XH2,
     stubs={"1": (5.08, -1)})
part("Diode:1N5819", "D5", "1N5819", 232, 284, {"1": "+12V", "2": "LOCK_SW"}, DO41,
     ref_at=(228, 279), val_at=(228, 289.5), fields={"Note": "flyback across the coil"})
driver("LOCK", "LOCK_EN", 215, 262, "LOCK_SW", ("R18", "R19", "Q4", "R27", "R28", "Q7", "R29", "Q8"))

# Closed sensors (TMR) to the Pico
box("DOOR SENSORS  (TMR, to Pico)", 300, 300)
for i, side in enumerate(("L", "R")):
    x = 314 + i * 56
    part("Connector_Generic:Conn_01x03", "J%d" % (10 + i), "TMR_" + side, x, 325,
         {"1": "+3V3", "2": "TMR_%s_IN" % side, "3": "GND"}, XH3,
         stubs={"1": (5.08, -1), "3": (5.08, 1)})
    R("R%d" % (20 + i * 2), "1k", x + 16, 325, "TMR_%s_IN" % side, "TMR_" + side)
    R("R%d" % (21 + i * 2), "10k", x + 30, 325, "+3V3", "TMR_" + side)

# ---- Notes ----------------------------------------------------------------
box("NOT VERIFIED  (check before ordering a board)", 20, 370)
text("1. U1 pinout comes from Pololu's dimension drawing (silkscreen + hole positions); module sits component-side up.\n"
     "   EN is left open: confirm the module runs with EN floating before relying on it.\n"
     "2. A1: confirm your Waveshare Pico 2 W has the standard Pico 40-pin layout.\n"
     "3. TMR sensor (54100): output type and supply range unknown. The 3V3 supply and 10k pull-up suit an\n"
     "   open-drain or a 3.3 V push-pull output only.\n"
     "4. J1: pin 1 is taken as the centre (+) pin; check the jack you use.\n"
     "5. Through-hole parts. IRF540N/IRF9540N gates get the 12 V rail; a spike over 20 V on +12V would exceed\n"
     "   their Vgs rating (D2 clamps it, but only to roughly 25 V at full surge). Q1 runs warm at high current.\n"
     "6. IR light: put the JP1 shunt on 5 V or 12 V to suit your IR board. IR and lock drivers: GPIO high = on;\n"
     "   GPIO low, floating or Pico/Pi unpowered = off (2N3904 -> 2N3906 -> IRF540N, 12 V gate drive).\n"
     "7. Pico 2 W antenna end: keep copper and parts out from under it.\n"
     "8. Nothing here has been built or tested.", 20, 378, 1.5)


# ================================================================ write
def main():
    lib = S("lib_symbols", *[used_lib[k] for k in sorted(used_lib)])
    sch = S("kicad_sch", S("version", 20250114), S("generator", "eeschema"),
            S("generator_version", "9.0"), S("uuid", ROOT_UUID), S("paper", "A2"),
            S("title_block", S("title", "Dog door carrier"), S("date", "2026-12-18"),
              S("rev", "A - draft, not built"),
              S("comment", 1, "Pi Zero 2 W (camera) + Pico 2 W (motors, lock) + 2x BTT TMC2209 V1.3"),
              S("comment", 2, "12 V adapter in; Adafruit 412 solenoid lock; 2x 17HE08-1004S"),
              S("comment", 3, "Generated by make_schematic.py; edit the script, not this file")),
            lib, *items,
            S("sheet_instances", S("path", "/", S("page", "1"))),
            S("embedded_fonts", Sym("no")))
    with open(OUT, "w") as f:
        f.write(dump(sch) + "\n")
    print("wrote", OUT, "-", len(refs), "parts")


if __name__ == "__main__":
    main()
