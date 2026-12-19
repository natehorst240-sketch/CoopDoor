"""TMC2209 UART datagrams and register values.

The datagram, CRC, current and CHOPCONF/GCONF code is a port of the coop
firmware's firmware/components/coop_core/tmc2209_proto.c (tests/test_tmc.py
checks it against that C file). The StallGuard registers (TCOOLTHRS, SGTHRS,
SG_RESULT) are not used by the coop firmware: their addresses below were NOT
checked against the datasheet here (it could not be downloaded). Confirm them
with the INFO / SG console commands during commissioning (SETUP.md).

Pure Python apart from the Driver class, which only needs a UART-like object
with write(), read(n) and any().
"""

SYNC = 0x05

GCONF = 0x00
GSTAT = 0x01
IFCNT = 0x02
IOIN = 0x06
IHOLD_IRUN = 0x10
TPOWERDOWN = 0x11
CHOPCONF = 0x6C
DRV_STATUS = 0x6F
PWMCONF = 0x70
# StallGuard (not verified against the datasheet, see the module docstring)
TCOOLTHRS = 0x14
SGTHRS = 0x40
SG_RESULT = 0x41

IOIN_VERSION_2209 = 0x21

GCONF_I_SCALE_ANALOG = 1 << 0
GCONF_INTERNAL_RSENSE = 1 << 1
GCONF_EN_SPREADCYCLE = 1 << 2
GCONF_SHAFT = 1 << 3
GCONF_INDEX_OTPW = 1 << 4
GCONF_INDEX_STEP = 1 << 5
GCONF_PDN_DISABLE = 1 << 6
GCONF_MSTEP_REG_SEL = 1 << 7
GCONF_MULTISTEP_FILT = 1 << 8


def crc8(data):
    """CRC8 from the TMC2209 datasheet (poly x^8+x^2+x+1, each byte LSB first)."""
    crc = 0
    for b in data:
        for _ in range(8):
            if ((crc >> 7) ^ (b & 1)) != 0:
                crc = ((crc << 1) ^ 0x07) & 0xFF
            else:
                crc = (crc << 1) & 0xFF
            b >>= 1
    return crc


def build_write(addr, reg, value):
    d = bytearray([SYNC, addr & 0xFF, (reg | 0x80) & 0xFF,
                   (value >> 24) & 0xFF, (value >> 16) & 0xFF, (value >> 8) & 0xFF, value & 0xFF, 0])
    d[7] = crc8(d[:7])
    return bytes(d)


def build_read_req(addr, reg):
    d = bytearray([SYNC, addr & 0xFF, reg & 0x7F, 0])
    d[3] = crc8(d[:3])
    return bytes(d)


def parse_reply(data, expect_reg):
    """Value from an 8-byte reply, or None if it is not a valid reply for expect_reg."""
    if len(data) != 8:
        return None
    if (data[0] & 0x0F) != SYNC or data[1] != 0xFF or data[2] != (expect_reg & 0x7F):
        return None
    if crc8(data[:7]) != data[7]:
        return None
    return (data[3] << 24) | (data[4] << 16) | (data[5] << 8) | data[6]


def current_ma(cs, vsense, rsense_mohm):
    """I_rms = (CS+1)/32 * VFS/(Rsense + 20 mOhm) / sqrt(2), integer mA as in the C code."""
    vfs_mv = 180 if vsense else 325
    return ((cs + 1) * vfs_mv * 1000000) // (32 * (rsense_mohm + 20) * 1414)


def _best_cs(ma, vsense, rsense):
    for cs in range(31, -1, -1):
        if current_ma(cs, vsense, rsense) <= ma:
            return cs
    return None


def current_from_ma(ma_rms, rsense_mohm):
    """(cs, vsense, actual_ma) never above the request, or None.
    Prefers vsense=0 when that gives CS >= 16."""
    if rsense_mohm <= 0 or ma_rms <= 0:
        return None
    cs = _best_cs(ma_rms, False, rsense_mohm)
    if cs is not None and cs >= 16:
        return cs, False, current_ma(cs, False, rsense_mohm)
    cs = _best_cs(ma_rms, True, rsense_mohm)
    if cs is None:
        return None
    return cs, True, current_ma(cs, True, rsense_mohm)


def cs_for_ma(ma_rms, vsense, rsense_mohm):
    """Largest CS at a fixed vsense not above ma_rms (for the hold current)."""
    cs = _best_cs(ma_rms, vsense, rsense_mohm)
    return 0 if cs is None else cs


def mres_from_microsteps(microsteps):
    for m in range(9):
        if (256 >> m) == microsteps:
            return m
    return None


def gconf_value(spreadcycle, shaft):
    """VREF ignored, PDN_UART used as UART, microsteps from MRES."""
    v = GCONF_PDN_DISABLE | GCONF_MSTEP_REG_SEL | GCONF_MULTISTEP_FILT
    if spreadcycle:
        v |= GCONF_EN_SPREADCYCLE
    if shaft:
        v |= GCONF_SHAFT
    return v


def ihold_irun_value(ihold, irun, iholddelay):
    return (ihold & 0x1F) | ((irun & 0x1F) << 8) | ((iholddelay & 0x0F) << 16)


def chopconf_value(mres, vsense):
    """toff=3, hstrt=5, hend=0, tbl=2, intpol=1 (same as the coop firmware)."""
    v = 3 | (5 << 4) | (0 << 7) | (2 << 15) | (1 << 28)
    if vsense:
        v |= 1 << 17
    v |= (mres & 0x0F) << 24
    return v


class TmcError(Exception):
    pass


class Driver:
    """One driver on the shared single-wire bus. Our own bytes echo back on
    RX (TX goes onto the bus through 1k), so every send reads its echo first."""

    def __init__(self, uart, addr, sleep_ms, timeout_ms=20, retries=3):
        self.uart, self.addr = uart, addr
        self.sleep_ms, self.timeout_ms, self.retries = sleep_ms, timeout_ms, retries

    def _read_exact(self, n):
        buf = b""
        waited = 0
        while len(buf) < n and waited <= self.timeout_ms:
            chunk = self.uart.read(n - len(buf)) if self.uart.any() else None
            if chunk:
                buf += chunk
            else:
                self.sleep_ms(1)
                waited += 1
        return buf

    def _drain(self):
        while self.uart.any():
            self.uart.read(self.uart.any())

    def _send(self, data):
        self._drain()
        self.uart.write(data)
        echo = self._read_exact(len(data))
        if echo != data:
            raise TmcError("bus echo mismatch (addr %d)" % self.addr)

    def write(self, reg, value):
        self._send(build_write(self.addr, reg, value))

    def read(self, reg):
        req = build_read_req(self.addr, reg)
        err = "no reply"
        for _ in range(self.retries):
            try:
                self._send(req)
            except TmcError as e:
                err = str(e)
                continue
            v = parse_reply(self._read_exact(8), reg)
            if v is not None:
                return v
            err = "bad reply"
        raise TmcError("addr %d reg 0x%02x: %s" % (self.addr, reg, err))

    def configure(self, run_ma, hold_ma, rsense_mohm, microsteps, shaft, sgthrs):
        """Program and verify the driver. Returns a dict for the INFO report.
        StealthChop throughout (StallGuard4 needs it)."""
        cur = current_from_ma(run_ma, rsense_mohm)
        mres = mres_from_microsteps(microsteps)
        if cur is None or mres is None:
            raise TmcError("bad current or microsteps setting")
        cs, vsense, actual = cur
        ihold = cs_for_ma(hold_ma, vsense, rsense_mohm)
        version = (self.read(IOIN) >> 24) & 0xFF
        if version != IOIN_VERSION_2209:
            raise TmcError("addr %d: version 0x%02x is not a TMC2209" % (self.addr, version))
        n0 = self.read(IFCNT)
        gconf = gconf_value(False, shaft)
        chop = chopconf_value(mres, vsense)
        writes = [(GCONF, gconf), (CHOPCONF, chop), (IHOLD_IRUN, ihold_irun_value(ihold, cs, 4)),
                  (TCOOLTHRS, 0xFFFFF), (SGTHRS, sgthrs & 0xFF), (GSTAT, 0x7)]
        for reg, val in writes:
            self.write(reg, val)
        n1 = self.read(IFCNT)
        got_g, got_c = self.read(GCONF), self.read(CHOPCONF)
        if ((n1 - n0) & 0xFF) != len(writes) or (got_g & 0x3FF) != (gconf & 0x3FF) or got_c != chop:
            raise TmcError("addr %d: verify failed (writes=%d gconf=0x%x chop=0x%x)"
                           % (self.addr, (n1 - n0) & 0xFF, got_g, got_c))
        return {"cs": cs, "vsense": vsense, "run_ma": actual,
                "hold_ma": current_ma(ihold, vsense, rsense_mohm), "mres": mres}

    def was_reset(self):
        """True if the driver has reset (lost its settings) since the last GSTAT clear."""
        return bool(self.read(GSTAT) & 0x1)
