"""tmc2209.py against the coop firmware's C implementation (compiled here with ctypes)."""
import ctypes
import os
import random
import shutil
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import tmc2209 as T  # noqa: E402

REPO = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
CSRC = os.path.join(REPO, "firmware", "components", "coop_core", "tmc2209_proto.c")
CINC = os.path.join(REPO, "firmware", "components", "coop_core", "include")


class Cur(ctypes.Structure):
    _fields_ = [("cs", ctypes.c_uint8), ("vsense", ctypes.c_bool), ("actual_ma_rms", ctypes.c_uint32)]


@pytest.fixture(scope="module")
def clib(tmp_path_factory):
    cc = shutil.which("cc") or shutil.which("gcc")
    if not cc or not os.path.exists(CSRC):
        pytest.skip("no C compiler or coop firmware source")
    so = str(tmp_path_factory.mktemp("c") / "tmc.so")
    subprocess.check_call([cc, "-shared", "-fPIC", "-O1", "-I", CINC, CSRC, "-o", so])
    lib = ctypes.CDLL(so)
    lib.tmc_crc8.restype = ctypes.c_uint8
    lib.tmc_parse_reply.restype = ctypes.c_bool
    lib.tmc_current_from_ma.restype = ctypes.c_bool
    lib.tmc_mres_from_microsteps.restype = ctypes.c_bool
    for f in ("tmc_gconf_value", "tmc_ihold_irun_value", "tmc_chopconf_value"):
        getattr(lib, f).restype = ctypes.c_uint32
    return lib


def test_crc_and_datagrams_match_c(clib):
    rnd = random.Random(1)
    for _ in range(3000):
        n = rnd.randint(1, 8)
        data = bytes(rnd.randrange(256) for _ in range(n))
        assert T.crc8(data) == clib.tmc_crc8(data, n)
    for _ in range(500):
        addr, reg, val = rnd.randrange(4), rnd.randrange(128), rnd.getrandbits(32)
        out = (ctypes.c_uint8 * 8)()
        clib.tmc_build_write(out, addr, reg, ctypes.c_uint32(val))
        assert T.build_write(addr, reg, val) == bytes(out)
        req = (ctypes.c_uint8 * 4)()
        clib.tmc_build_read_req(req, addr, reg)
        assert T.build_read_req(addr, reg) == bytes(req)


def test_parse_reply_matches_c(clib):
    rnd = random.Random(2)
    for _ in range(500):
        reg, val = rnd.randrange(128), rnd.getrandbits(32)
        d = bytearray([0x05, 0xFF, reg, val >> 24 & 255, val >> 16 & 255, val >> 8 & 255, val & 255, 0])
        d[7] = T.crc8(d[:7])
        if rnd.random() < 0.3:
            d[rnd.randrange(8)] ^= 1 << rnd.randrange(8)
        cval = ctypes.c_uint32()
        ok = clib.tmc_parse_reply((ctypes.c_uint8 * 8)(*d), reg, ctypes.byref(cval))
        got = T.parse_reply(bytes(d), reg)
        assert (got is not None) == ok
        if ok:
            assert got == cval.value


def test_current_and_registers_match_c(clib):
    for rs in (75, 100, 110, 150, 220):
        for ma in range(0, 2001, 7):
            c = Cur()
            ok = clib.tmc_current_from_ma(ma, rs, ctypes.byref(c))
            py = T.current_from_ma(ma, rs)
            assert (py is not None) == ok, (ma, rs)
            if ok:
                assert py == (c.cs, c.vsense, c.actual_ma_rms)
    for ms in (1, 2, 3, 4, 8, 16, 32, 64, 128, 256, 300):
        m = ctypes.c_uint8()
        ok = clib.tmc_mres_from_microsteps(ms, ctypes.byref(m))
        assert (T.mres_from_microsteps(ms) is not None) == ok
        if ok:
            assert T.mres_from_microsteps(ms) == m.value
    for sc in (False, True):
        for sh in (False, True):
            assert T.gconf_value(sc, sh) == clib.tmc_gconf_value(sc, sh)
    for mres in range(9):
        for vs in (False, True):
            assert T.chopconf_value(mres, vs) == clib.tmc_chopconf_value(mres, vs)
    assert T.ihold_irun_value(9, 17, 4) == clib.tmc_ihold_irun_value(9, 17, 4)


class FakeBus:
    """Single-wire bus: everything written echoes back; a read request gets a reply."""

    def __init__(self, regs=None, version=0x21):
        self.rx = b""
        self.regs = regs if regs is not None else {}
        self.regs.setdefault(T.IOIN, version << 24)
        self.ifcnt = 0
        self.writes = []

    def write(self, data):
        self.rx += data
        if len(data) == 8 and data[2] & 0x80:
            reg = data[2] & 0x7F
            val = int.from_bytes(data[3:7], "big")
            self.writes.append((data[1], reg, val))
            self.regs[reg] = val
            self.ifcnt = (self.ifcnt + 1) & 0xFF
        elif len(data) == 4:
            reg = data[2]
            val = self.ifcnt if reg == T.IFCNT else self.regs.get(reg, 0)
            r = bytearray([0x05, 0xFF, reg]) + val.to_bytes(4, "big") + b"\0"
            r[7] = T.crc8(r[:7])
            self.rx += bytes(r)

    def any(self):
        return len(self.rx)

    def read(self, n):
        d, self.rx = self.rx[:n], self.rx[n:]
        return d


def test_driver_configure_writes_and_verifies():
    bus = FakeBus()
    d = T.Driver(bus, 1, lambda ms: None)
    rep = d.configure(500, 250, 110, 16, True, 60)
    regs = {r: v for _, r, v in bus.writes}
    assert regs[T.GCONF] & T.GCONF_SHAFT and not regs[T.GCONF] & T.GCONF_EN_SPREADCYCLE
    assert (regs[T.CHOPCONF] >> 24) & 0xF == 4            # 16 microsteps
    assert regs[T.SGTHRS] == 60 and regs[T.TCOOLTHRS] == 0xFFFFF
    irun = (regs[T.IHOLD_IRUN] >> 8) & 0x1F
    ihold = regs[T.IHOLD_IRUN] & 0x1F
    assert irun == rep["cs"] and ihold < irun
    assert rep["run_ma"] <= 500 and rep["hold_ma"] <= 250
    assert all(a == 1 for a, _, _ in bus.writes)


def test_driver_rejects_wrong_chip_and_silence():
    with pytest.raises(T.TmcError):
        T.Driver(FakeBus(version=0x20), 0, lambda ms: None).configure(500, 250, 110, 16, False, 60)

    class Dead(FakeBus):
        def write(self, data):
            pass
    with pytest.raises(T.TmcError):
        T.Driver(Dead(), 0, lambda ms: None, timeout_ms=2).read(T.IOIN)
