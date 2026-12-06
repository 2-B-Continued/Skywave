"""wspr.py - WSPR, the amateur radio weak-signal beacon mode, in pure Python and numpy.

  pack / unpack      50-bit messages: type 1 (callsign, 4-character grid, power in dBm), type 2 (callsign with a
                     prefix or suffix, power) and type 3 (hashed callsign, 6-character grid, power)
  encode             K=32 rate 1/2 convolutional code, bit-reversal interleave, sync vector: 162 four-level symbols
  synth              continuous-phase 4-FSK (complex baseband), with optional linear frequency drift
  fano               soft-decision sequential (Fano) decoder for the convolutional code
  Decoder            one 2-minute slot of 375 Hz complex baseband: averaged spectrum, candidates, sync search over
                     time, frequency and drift, fine tuning, soft symbols, deinterleave, Fano, unpack, sanity checks,
                     subtract and search again
  CallHashes         15-bit hashes of calls heard in type 1 and 2 messages, so type 3 messages can be named
  WsprTap            the live decoder: 48 kHz channel in, cut to 375 Hz, gathered into even-minute UTC slots, each slot
                     decoded on a worker thread so the radio loop never waits

A WSPR transmission starts 1 s after an even UTC minute and lasts about 110.6 s: 162 symbols of 8192/12000 s, each
one of 4 tones 12000/8192 Hz apart (about 6 Hz in all). Each symbol is the sum of one sync bit (a fixed
pseudo-random vector) and twice one coded data bit. Stations sit within 100 Hz either side of 1500 Hz above the dial.
"""
import collections
import math
import queue
import threading
import time

import numpy as np
from scipy import special

import dsp

SYMBOL_S = 8192 / 12000.0       # symbol length, seconds (about 0.683)
TONE_HZ = 12000 / 8192.0        # tone spacing (about 1.465 Hz)
NSYM = 162                      # channel symbols
SLOT_S = 120.0                  # one transmit/receive period (even UTC minutes)
START_S = 1.0                   # transmissions start this long after the slot boundary
POLY1, POLY2 = 0xF2D05351, 0xE4613C47      # convolutional code, K=32 rate 1/2
NBITS = 81                      # 50 message bits + 31 zero tail bits

# Standard WSPR dial frequencies (USB): the signals sit 1400-1600 Hz above these.
BANDS = (
    ("2200m", 0.136e6), ("630m", 0.4742e6), ("160m", 1.8366e6), ("80m", 3.5686e6), ("60m", 5.2872e6),
    ("40m", 7.0386e6), ("30m", 10.1387e6), ("20m", 14.0956e6), ("17m", 18.1046e6), ("15m", 21.0946e6),
    ("12m", 24.9246e6), ("10m", 28.1246e6), ("6m", 50.293e6), ("2m", 144.489e6),
)
BAND_DIAL = dict(BANDS)

# The 162-bit sync vector of the WSPR protocol (from the WSPR reference implementation, WSJT-X wsprd).
SYNC = np.array((
    1, 1, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 1, 1, 1, 0, 0, 0, 1, 0, 0, 1, 0, 1, 1, 1, 1, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 1, 0, 1,
    0, 0, 0, 0, 0, 0, 1, 0, 1, 1, 0, 0, 1, 1, 0, 1, 0, 0, 0, 1, 1, 0, 1, 0, 0, 0, 0, 1, 1, 0, 1, 0, 1, 0, 1, 0, 1, 0, 0, 1,
    0, 0, 1, 0, 1, 1, 0, 0, 0, 1, 1, 0, 1, 0, 1, 0, 0, 0, 1, 0, 0, 0, 0, 0, 1, 0, 0, 1, 0, 0, 1, 1, 1, 0, 1, 1, 0, 0, 1, 1,
    0, 1, 0, 0, 0, 1, 1, 1, 0, 0, 0, 0, 0, 1, 0, 1, 0, 0, 1, 1, 0, 0, 0, 0, 0, 0, 0, 1, 1, 0, 1, 0, 1, 1, 0, 0, 0, 1, 1, 0,
    0, 0), dtype=np.int8)


def _bitrev8(i):
    return int("{:08b}".format(i)[::-1], 2)


# interleave: the p-th coded bit goes to channel position PERM[p], the p-th 8-bit bit-reversed index below 162
PERM = np.array([j for j in (_bitrev8(i) for i in range(256)) if j < NSYM], dtype=np.int64)

_PWR_OK = (0, 3, 7)
_CALL_CH = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ "
_N_CALLS = 37 * 36 * 10 * 27 * 27 * 27


# ---------------------------------------------------------------------------------------------- message packing
def _rot(x, k):
    return ((x << k) | (x >> (32 - k))) & 0xFFFFFFFF


def lookup3(data, initval=0):
    """Bob Jenkins' lookup3 hashlittle() (public domain) on a bytes object: a 32-bit value."""
    M = 0xFFFFFFFF
    n = len(data)
    a = b = c = (0xDEADBEEF + n + initval) & M
    k = bytes(data)
    while n > 12:
        a = (a + int.from_bytes(k[0:4], "little")) & M
        b = (b + int.from_bytes(k[4:8], "little")) & M
        c = (c + int.from_bytes(k[8:12], "little")) & M
        a = (a - c) & M; a ^= _rot(c, 4); c = (c + b) & M          # noqa: E702  (mix, as published)
        b = (b - a) & M; b ^= _rot(a, 6); a = (a + c) & M          # noqa: E702
        c = (c - b) & M; c ^= _rot(b, 8); b = (b + a) & M          # noqa: E702
        a = (a - c) & M; a ^= _rot(c, 16); c = (c + b) & M         # noqa: E702
        b = (b - a) & M; b ^= _rot(a, 19); a = (a + c) & M         # noqa: E702
        c = (c - b) & M; c ^= _rot(b, 4); b = (b + a) & M          # noqa: E702
        k, n = k[12:], n - 12
    if n == 0:
        return c
    k = k + bytes(12 - n)
    a = (a + int.from_bytes(k[0:4], "little")) & M
    b = (b + int.from_bytes(k[4:8], "little")) & M
    c = (c + int.from_bytes(k[8:12], "little")) & M
    c ^= b; c = (c - _rot(b, 14)) & M          # noqa: E702  (final)
    a ^= c; a = (a - _rot(c, 11)) & M          # noqa: E702
    b ^= a; b = (b - _rot(a, 25)) & M          # noqa: E702
    c ^= b; c = (c - _rot(b, 16)) & M          # noqa: E702
    a ^= c; a = (a - _rot(c, 4)) & M           # noqa: E702
    b ^= a; b = (b - _rot(a, 14)) & M          # noqa: E702
    c ^= b; c = (c - _rot(b, 24)) & M          # noqa: E702
    return c


def hash15(call):
    """The 15-bit callsign hash that type 3 messages carry."""
    return lookup3(call.encode("ascii"), 146) & 0x7FFF


class CallHashes:
    """Calls heard in full recently, by their 15-bit hash."""

    def __init__(self, size=2000):
        self.size = size
        self.by_hash = collections.OrderedDict()

    def save(self, call):
        h = hash15(call)
        self.by_hash.pop(h, None)
        self.by_hash[h] = call
        while len(self.by_hash) > self.size:
            self.by_hash.popitem(last=False)

    def lookup(self, h):
        return self.by_hash.get(h)


HASHES = CallHashes()


def _fix_power(dbm):
    """Nearest allowed power (0-60 dBm, ending 0, 3 or 7); halfway goes up."""
    p = max(0, min(60, int(dbm)))
    ok = [10 * (p // 10) + e for e in _PWR_OK + (10,)]
    return min(ok, key=lambda q: (abs(q - p), -q))


def _pack_call(call):
    """A standard callsign (up to 6 characters, digit in the 2nd or 3rd place) -> 28-bit number."""
    call = call.upper()
    if not 3 <= len(call) <= 6 or not all(ch in _CALL_CH[:36] for ch in call):
        raise ValueError("not a standard callsign: " + call)
    if len(call) > 2 and call[2].isdigit():
        c6 = call
    elif call[1].isdigit():
        c6 = " " + call
    else:
        raise ValueError("not a standard callsign: " + call)
    if len(c6) > 6:
        raise ValueError("not a standard callsign: " + call)
    c6 = c6.ljust(6)
    v = [_CALL_CH.index(ch) for ch in c6]
    if v[1] == 36 or v[2] > 9 or any(0 <= x <= 9 for x in v[3:]):
        raise ValueError("not a standard callsign: " + call)
    n = v[0]
    n = n * 36 + v[1]
    n = n * 10 + v[2]
    for x in v[3:]:
        n = n * 27 + (x - 10)
    return n


def _unpack_call(n):
    if not 0 <= n < _N_CALLS:
        return None
    s = []
    for _ in range(3):
        s.append(_CALL_CH[n % 27 + 10])
        n //= 27
    s.append(_CALL_CH[n % 10])
    n //= 10
    s.append(_CALL_CH[n % 36])
    n //= 36
    s.append(_CALL_CH[n])
    return "".join(reversed(s))


def _grid_code(g):
    g = g.upper()
    if len(g) != 4 or not ("A" <= g[0] <= "R" and "A" <= g[1] <= "R" and g[2].isdigit() and g[3].isdigit()):
        raise ValueError("not a 4-character grid: " + g)
    g0, g1, g2, g3 = ord(g[0]) - 65, ord(g[1]) - 65, int(g[2]), int(g[3])
    return (179 - 10 * g0 - g2) * 180 + 10 * g1 + g3


def _grid_from(ng):
    if not 0 <= ng < 32400:
        return None
    q, r = divmod(ng, 180)
    return chr(65 + (179 - q) // 10) + chr(65 + r // 10) + str((179 - q) % 10) + str(r % 10)


def _pack_prefix(call):
    """A callsign with a prefix (PJ4/K1ABC) or a suffix (K1ABC/P, K1ABC/12) -> (call number, 15-bit extra, nadd)."""
    base_pfx, _, rest = call.partition("/")
    if len(rest) == 1:                                   # one-character suffix
        n = _pack_call(base_pfx)
        c = rest
        m = int(c) if c.isdigit() else (ord(c) - 55 if "A" <= c <= "Z" else 38)
        return n, 60000 - 32768 + m, 1
    if len(rest) == 2 and rest.isdigit():                # two-digit suffix
        return _pack_call(base_pfx), 60000 + 26 + int(rest) - 32768, 1
    pfx, base = base_pfx, rest
    if not 1 <= len(pfx) <= 3 or not all(ch in _CALL_CH[:36] for ch in pfx):
        raise ValueError("prefix must be 1 to 3 letters or digits")
    n = _pack_call(base)
    m = (37 * 36 + 36) if len(pfx) == 1 else 36 if len(pfx) == 2 else 0
    for ch in pfx:
        m = 37 * m + _CALL_CH.index(ch)
    nadd = 0
    if m > 32768:
        m, nadd = m - 32768, 1
    return n, m, nadd


def _unpack_prefix(n3, call):
    if n3 < 60000:
        p = []
        for _ in range(3):
            p.append(_CALL_CH[n3 % 37])
            n3 //= 37
        pfx = "".join(reversed(p)).strip()
        return pfx + "/" + call if pfx and " " not in pfx else None
    nc = n3 - 60000
    if 0 <= nc <= 35:
        return call + "/" + _CALL_CH[nc]
    if 36 <= nc <= 125:
        return call + "/" + str((nc - 26) // 10) + str((nc - 26) % 10)
    return None


def pack(text, hashes=None):
    """'K1ABC FN42 37' (type 1), 'PJ4/K1ABC 37' (type 2) or '<PJ4/K1ABC> FK52UD 37' (type 3) -> 50-bit number.
    Powers are moved to the nearest allowed value (0-60 dBm, ending in 0, 3 or 7). Calls packed in full are added to
    `hashes` so their type 3 messages can be named."""
    parts = text.upper().split()
    if len(parts) == 3 and parts[0].startswith("<") and parts[0].endswith(">"):
        call, grid, dbm = parts[0][1:-1], parts[1], _fix_power(int(parts[2]))
        if len(grid) != 6 or not (grid[4].isalpha() and grid[5].isalpha() and "A" <= grid[4] <= "X" and "A" <= grid[5] <= "X"):
            raise ValueError("type 3 needs a 6-character grid")
        _grid_code(grid[:4])
        n = _pack_call(grid[1:] + grid[0])
        m = 128 * hash15(call) + (-(dbm + 1)) + 64
    elif len(parts) == 3:
        call, grid, dbm = parts[0], parts[1], _fix_power(int(parts[2]))
        n = _pack_call(call)
        m = _grid_code(grid) * 128 + dbm + 64
    elif len(parts) == 2 and "/" in parts[0]:
        call, dbm = parts[0], _fix_power(int(parts[1]))
        n, ng, nadd = _pack_prefix(call)
        m = 128 * ng + dbm + 1 + nadd + 64
    else:
        raise ValueError("not a WSPR message: " + text)
    if hashes is not None and not parts[0].startswith("<"):
        hashes.save(parts[0])
    return (n << 22) | m


def unpack(v, hashes=None):
    """50-bit number -> dict(text, call, grid, dbm, type), or None if it is not a valid message."""
    n, m = v >> 22, v & 0x3FFFFF
    s = _unpack_call(n)
    if s is None:
        return None
    ntype = (m & 127) - 64
    if 0 <= ntype <= 62:
        nu = ntype % 10
        call = s.strip()
        if " " in call or not call:
            return None
        if nu in _PWR_OK:
            grid = _grid_from(m >> 7)
            if grid is None or ntype > 60:
                return None
            if hashes is not None:
                hashes.save(call)
            return {"type": 1, "call": call, "grid": grid, "dbm": ntype, "text": "%s %s %d" % (call, grid, ntype)}
        nadd = nu if nu < 3 else nu - 3 if nu < 7 else nu - 7
        full = _unpack_prefix((m >> 7) + 32768 * (nadd - 1), call)
        dbm = ntype - nadd
        if full is None or dbm % 10 not in _PWR_OK or not 0 <= dbm <= 60:
            return None
        if hashes is not None:
            hashes.save(full)
        return {"type": 2, "call": full, "grid": None, "dbm": dbm, "text": "%s %d" % (full, dbm)}
    dbm = -(ntype + 1)
    grid6 = (s[5] + s[:5])
    if dbm % 10 not in _PWR_OK or not 0 <= dbm <= 60 or ntype == -64:
        return None
    if not ("A" <= grid6[0] <= "R" and "A" <= grid6[1] <= "R" and grid6[2].isdigit() and grid6[3].isdigit()):
        return None
    if grid6[4:] == "  ":                                  # a station with only a 4-character grid sends it padded
        grid6 = grid6[:4]
    elif not ("A" <= grid6[4] <= "X" and "A" <= grid6[5] <= "X"):
        return None
    h = m >> 7
    call = hashes.lookup(h) if hashes is not None else None
    shown = "<%s>" % call if call else "<...>"
    return {"type": 3, "call": call, "grid": grid6, "dbm": dbm, "text": "%s %s %d" % (shown, grid6, dbm)}


# ------------------------------------------------------------------------------------------------- channel code
def _parity(x):
    return x.bit_count() & 1


def conv_encode(bits):
    """Message bits (tail included) -> 2 coded bits each, POLY1's first."""
    out, st = [], 0
    for b in bits:
        st = ((st << 1) | int(b)) & 0xFFFFFFFF
        out.append(_parity(st & POLY1))
        out.append(_parity(st & POLY2))
    return np.array(out, dtype=np.int8)


def message_bits(v):
    return [(v >> (49 - i)) & 1 for i in range(50)] + [0] * (NBITS - 50)


def encode(v):
    """50-bit message -> 162 channel symbols (0-3)."""
    coded = conv_encode(message_bits(v))
    chan = np.zeros(NSYM, dtype=np.int8)
    chan[PERM] = coded
    return (SYNC + 2 * chan).astype(np.int8)


def fano(metric, delta=6.0, max_cycles=3000):
    """Fano sequential decoding of the K=32 rate 1/2 code (the stack-free tree search of Fano, 1963, as set out in
    Lin and Costello, "Error Control Coding", chapter on sequential decoding).

    metric[j] = (m0, m1) is the per-bit Fano metric of coded bit j being 0 or 1 (162 rows): log2 P(r|v)/P(r) minus
    the code rate. The search walks the code tree one information bit at a time with a running path metric and a
    threshold T that moves in steps of delta:
      - forward, along the better untried branch, while the new path metric stays at or above T; on reaching a node
        for the first time T is raised as far as it goes in whole steps without passing the new path metric;
      - otherwise back, to try the other branch of an earlier node, if the earlier path metric is still at or above T;
      - otherwise T drops by delta and the search goes forward again from the best branch.
    The last 31 information bits are the zero tail, so those depths have a single branch.
    Returns the 81 information bits, or None after max_cycles moves per bit."""
    n = NBITS
    branching = n - 31
    m = np.asarray(metric, dtype=float)
    a, b = m[0::2], m[1::2]
    # metric of one tree branch for each coded pair, indexed by 2 * (POLY1 bit) + (POLY2 bit)
    pair = np.stack((a[:, 0] + b[:, 0], a[:, 0] + b[:, 1], a[:, 1] + b[:, 0], a[:, 1] + b[:, 1]), axis=1).tolist()

    def options(depth, reg):
        """Branches out of a node, best first: (branch metric, input bit, register after the bit)."""
        out = []
        for bit in ((0, 1) if depth < branching else (0,)):
            r = ((reg << 1) | bit) & 0xFFFFFFFF
            out.append((pair[depth][2 * _parity(r & POLY1) + _parity(r & POLY2)], bit, r))
        out.sort(key=lambda o: -o[0])                      # stable: on a tie the 0 branch comes first
        return out

    path = [0] * n                                         # information bits chosen so far
    mu = [0.0] * (n + 1)                                   # path metric at each depth
    opts = [None] * n                                      # ranked branches out of each node on the path
    pick = [0] * n                                         # which of them the path takes (0 best, 1 second)
    opts[0] = options(0, 0)
    depth, T = 0, 0.0
    for move in range(max_cycles * n):
        if move % 1024 == 1023:
            time.sleep(0.0001)                             # let other threads (the radio loop) run
        here = opts[depth]
        bm, bit, reg = here[pick[depth]]
        ahead = mu[depth] + bm
        if ahead >= T:
            fresh = mu[depth] < T + delta                  # first visit under this threshold
            path[depth] = bit
            depth += 1
            mu[depth] = ahead
            if depth == n:
                return path
            if fresh:
                T += delta * math.floor((ahead - T) / delta)
            opts[depth] = options(depth, reg)
            pick[depth] = 0
            continue
        while True:
            if depth == 0 or mu[depth - 1] < T:
                T -= delta
                pick[depth] = 0
                break
            depth -= 1
            if pick[depth] + 1 < len(opts[depth]):
                pick[depth] += 1
                break
    return None


# ------------------------------------------------------------------------------------------------------- synth
def synth(tones, fs, f0, amp=1.0, drift=0.0, phase=0.0):
    """Continuous-phase 4-FSK, complex baseband. f0 is the centre of the four tones (between tones 1 and 2) at the
    middle of the transmission; drift is the total frequency change over the transmission, in Hz."""
    sps = int(round(fs * SYMBOL_S))
    n = len(tones) * sps
    i = np.arange(n)
    sym = i / sps
    f = f0 + (np.repeat(np.asarray(tones, dtype=np.float64), sps) - 1.5) * fs / sps + drift / 2.0 * (sym - 81) / 81.0
    ph = phase + 2 * np.pi * np.cumsum(f) / fs
    return amp * np.exp(1j * ph)


def grid_latlon(g):
    """Centre of a 4- or 6-character Maidenhead square."""
    if not g or len(g) < 4:
        return None
    g = g.upper()
    lon = (ord(g[0]) - 65) * 20 - 180 + int(g[2]) * 2
    lat = (ord(g[1]) - 65) * 10 - 90 + int(g[3])
    if len(g) >= 6:
        lon += (ord(g[4]) - 65) * (2 / 24.0) + 1 / 24.0
        lat += (ord(g[5]) - 65) * (1 / 24.0) + 0.5 / 24.0
    else:
        lon += 1.0
        lat += 0.5
    return lat, lon


def distance_km(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 6371.0 * 2 * math.asin(min(1.0, math.sqrt(a)))


# ------------------------------------------------------------------------------------------------------ decoder
class Decoder:
    """Decode every WSPR signal in one 2-minute slot of complex baseband.

    fs       sample rate; 375 Hz gives exactly 256 samples per symbol and a tone spacing of fs/256
    f_base   the audio frequency (Hz above the dial) at 0 Hz in the baseband (1500)
    span     signals are searched within this many Hz either side of f_base
    budget   seconds of Fano searching allowed per slot, so a busy slot cannot run on into the next one
    """

    def __init__(self, fs=375, f_base=1500.0, span=110.0, hashes=None, max_cand=40, min_sync=0.16,
                 delta=6.0, max_cycles=3000, budget=40.0):
        self.fs, self.f_base, self.span = int(fs), float(f_base), float(span)
        self.sps = int(round(self.fs * SYMBOL_S))
        if abs(self.sps - self.fs * SYMBOL_S) > 1e-6:
            raise ValueError("fs * 8192 / 12000 must be a whole number")
        self.nfft = 2 * self.sps              # bins half a tone apart
        self.hop = self.sps // 4              # frames a quarter symbol apart
        self.binw = self.fs / self.nfft
        self.pad = int(2 * self.fs)           # zeros in front so early starts (DT down to -2 s) can be searched
        self.hashes = hashes
        self.max_cand, self.min_sync, self.delta, self.max_cycles, self.budget = max_cand, min_sync, delta, max_cycles, budget
        self.sgn = (2.0 * SYNC - 1.0)
        self.last_secs, self.last_cands = 0.0, 0

    # -- spectrum and candidates
    def _frames(self, x):
        n = (len(x) - self.sps) // self.hop + 1
        idx = np.arange(self.sps)[None, :] + self.hop * np.arange(n)[:, None]
        X = np.fft.fftshift(np.fft.fft(x[idx], self.nfft, axis=1), axes=1)
        return (X.real ** 2 + X.imag ** 2).astype(np.float32)

    def _candidates(self, P):
        avg = P.mean(axis=0)
        sm = np.convolve(avg, np.ones(7), mode="same")
        mid = self.nfft // 2
        lo, hi = mid + int(-self.span / self.binw), mid + int(self.span / self.binw)
        noise = float(np.percentile(sm[max(0, lo - 40):hi + 40], 30)) or 1e-12
        r = sm / noise
        out = []
        for k in range(lo + 1, hi):
            if r[k] > 1.08 and r[k] >= r[k - 1] and r[k] >= r[k + 1]:
                out.append((float(r[k]), k))
        out.sort(reverse=True)
        return [k for _, k in out[:self.max_cand]], noise / 7.0

    def _coarse(self, P, kc):
        """Best (sync, tone-0 bin, drift Hz, start frame) near a spectrum peak at bin kc (centre of the 4 tones)."""
        nf = P.shape[0]
        s = np.arange(NSYM)
        j_lo = int((self.pad + (START_S - 2.0) * self.fs) / self.hop)
        j_hi = min(int((self.pad + (START_S + 4.0) * self.fs) / self.hop), nf - 4 * (NSYM - 1) - 4)
        J = np.arange(max(0, j_lo), j_hi + 1)
        rows = J[:, None] + 4 * s[None, :]
        best = (-1.0, 0, 0.0, 0)
        tone = 2 * np.arange(4)
        for drift in (-4.0, -2.0, 0.0, 2.0, 4.0):
            dbin = np.rint(drift / 2.0 * (s - 81) / 81.0 / self.binw).astype(int)
            for dk in (-2, -1, 0, 1, 2):
                k0 = kc - 3 + dk
                cols = k0 + dbin[:, None] + tone[None, :]
                if cols.min() < 0 or cols.max() >= P.shape[1]:
                    continue
                Q = P[rows[:, :, None], cols[None, :, :]]        # (lags, 162, 4)
                num = ((Q[:, :, 1] + Q[:, :, 3] - Q[:, :, 0] - Q[:, :, 2]) * self.sgn[None, :]).sum(axis=1)
                den = Q.sum(axis=(1, 2)) + 1e-30
                ss = num / den
                i = int(np.argmax(ss))
                if ss[i] > best[0]:
                    best = (float(ss[i]), k0, drift, int(J[i]))
        return best

    # -- fine demodulation
    def _demod(self, x, start, f0, drift):
        """Complex tone correlations (162, 4) for a signal whose tone 0 is at f0 Hz (mid transmission)."""
        n = NSYM * self.sps
        if start < 0 or start + n > len(x):
            return None
        i = np.arange(n)
        f = f0 + drift / 2.0 * (i / self.sps - 81) / 81.0
        ph = 2 * np.pi * np.cumsum(f) / self.fs
        seg = (x[start:start + n] * np.exp(-1j * ph)).reshape(NSYM, self.sps)
        return np.fft.fft(seg, axis=1)[:, :4]

    def _sync(self, C):
        p = C.real ** 2 + C.imag ** 2
        return float(((p[:, 1] + p[:, 3] - p[:, 0] - p[:, 2]) * self.sgn).sum() / (p.sum() + 1e-30))

    def _fine(self, x, start, f0, drift):
        best = (self._sync(self._demod(x, start, f0, drift)), start, f0, drift)
        for step_t, step_f, step_d in ((16, 0.15, 1.0), (4, 0.05, 0.5), (1, 0.02, 0.25)):
            for _ in range(2):
                _, st, ff, dd = best
                for cand in [(st + step_t * k, ff, dd) for k in (-2, -1, 1, 2)] + \
                            [(st, ff + step_f * k, dd) for k in (-2, -1, 1, 2)] + \
                            [(st, ff, dd + step_d * k) for k in (-1, 1)]:
                    C = self._demod(x, *cand)
                    if C is None:
                        continue
                    v = self._sync(C)
                    if v > best[0]:
                        best = (v,) + cand
        return best

    def _llr(self, C):
        """Soft data bits from the tone correlations: the sync bit picks the pair of tones, the data bit the tone
        within it. Noise comes from the other pair; the log-likelihood ratio is that of a tone of unknown phase."""
        p = C.real ** 2 + C.imag ** 2
        s = np.arange(NSYM)
        sb = SYNC.astype(int)
        p0, p1 = p[s, sb], p[s, sb + 2]
        q = p[s, 1 - sb] + p[s, 3 - sb]
        N = max(float(np.mean(q)) / 2.0, 1e-30)
        a2 = max(float(np.mean(p0 + p1)) - 2 * N, N * 0.05)
        sig2 = N / 2.0
        a = math.sqrt(a2)
        z0, z1 = a * np.sqrt(p0) / sig2, a * np.sqrt(p1) / sig2
        llr = (np.log(special.i0e(z1)) + z1) - (np.log(special.i0e(z0)) + z0)
        snr = a2 / N / self.sps * self.fs / 2500.0          # signal power over noise in 2500 Hz
        return np.clip(llr, -30, 30), snr, N

    def _try(self, C):
        llr, snr, N = self._llr(C)
        coded = llr[PERM]                                   # back into coding order
        pr1 = 1.0 / (1.0 + np.exp(-coded))
        m1 = np.log2(np.maximum(2 * pr1, 1e-12)) - 0.5
        m0 = np.log2(np.maximum(2 * (1 - pr1), 1e-12)) - 0.5
        metric = list(zip(m0.tolist(), m1.tolist()))
        bits = fano(metric, self.delta, self.max_cycles)
        if bits is None or any(bits[50:]):
            return None
        v = 0
        for b in bits[:50]:
            v = (v << 1) | b
        hard = (coded > 0).astype(np.int8)
        errs = int((conv_encode(bits) != hard).sum())
        if errs > 58:                                        # noise would disagree on about half (81) of them
            return None
        return v, snr, errs

    def _subtract(self, x, start, f0, drift, tones):
        C = self._demod(x, start, f0, drift)
        n = NSYM * self.sps
        i = np.arange(n)
        f = f0 + drift / 2.0 * (i / self.sps - 81) / 81.0
        ph = 2 * np.pi * np.cumsum(f) / self.fs
        k = np.arange(self.sps)
        amp = C[np.arange(NSYM), tones] / self.sps
        w = (amp[:, None] * np.exp(2j * np.pi * np.asarray(tones)[:, None] * k[None, :] / self.sps)).reshape(-1)
        x[start:start + n] -= w * np.exp(1j * ph)

    def decode(self, x, passes=2):
        """x: samples starting at the even-minute slot boundary (about 120 s). Returns a list of decode dicts."""
        t_start = time.perf_counter()
        x = np.asarray(x)
        need = int(SLOT_S * self.fs)
        x = np.concatenate((np.zeros(self.pad), x[:need], np.zeros(max(0, need - len(x)) + self.sps))).astype(np.complex128)
        found, ncand = [], 0
        for p in range(passes):
            new, nc = self._pass(x, found, t_start)
            ncand += nc
            found += new
            if not new or p == passes - 1:
                break
            x = x.copy()
            for d in new:
                self._subtract(x, d["_start"], d["_f0"], d["_drift"], d["_tones"])
        res = []
        for d in found:
            u = unpack(d["_v"], self.hashes)
            if u:
                d.update(u)
                res.append(d)
        for d in res:                                       # a type 3 heard before its type 1 or 2 in the same slot
            if d["type"] == 3 and d["call"] is None:
                d.update(unpack(d["_v"], self.hashes) or {})
        for d in res:
            for k in [k for k in d if k.startswith("_")]:
                del d[k]
        self.last_secs = time.perf_counter() - t_start
        self.last_cands = ncand
        return sorted(res, key=lambda d: d["freq"])

    def _pass(self, x, found, t_start):
        P = self._frames(x)
        cands, _ = self._candidates(P)
        out = []
        for kc in cands:
            if time.perf_counter() - t_start > self.budget:
                break
            ss, k0, drift, j = self._coarse(P, kc)
            if ss < self.min_sync:
                continue
            start = j * self.hop
            f0 = (k0 - self.nfft // 2) * self.binw
            ss, start, f0, drift = self._fine(x, start, f0, drift)
            if ss < self.min_sync:
                continue
            fc = f0 + 1.5 * TONE_HZ
            if any(abs(d["_fc"] - fc) < 1.5 * TONE_HZ for d in found + out):
                continue                                    # this signal is already decoded
            r = self._try(self._demod(x, start, f0, drift))
            if r is None:
                continue
            v, snr, errs = r
            if unpack(v) is None and unpack(v, CallHashes()) is None:
                continue
            dt = (start - self.pad) / self.fs - START_S
            out.append({"_v": v, "_start": start, "_f0": f0, "_drift": drift, "_fc": fc, "_tones": encode(v).astype(int),
                        "freq": round(self.f_base + fc, 1), "dt": round(dt, 1), "drift": int(round(drift)),
                        "snr": int(round(max(-33.0, min(30.0, 10 * math.log10(max(snr, 1e-6)))))),
                        "sync": round(ss, 2), "errs": errs})
        return out, len(cands)


def info(d, lat=None, lon=None):
    """The fields every ham mode shares, plus the distance from the receiver when its position is known."""
    out = {"cq": False, "call": d.get("call"), "grid": d.get("grid"), "to": None, "km": None}
    if lat is not None and lon is not None and (lat or lon) and d.get("grid"):
        p = grid_latlon(d["grid"])
        if p:
            out["km"] = int(round(distance_km(lat, lon, p[0], p[1])))
    return out


# ----------------------------------------------------------------------------------------------------- live tap
class WsprTap:
    """Live WSPR on one band. Takes the 48 kHz complex channel centred 1500 Hz above the dial (see datalink.Channel),
    cuts it to 375 Hz in two steps, collects the samples of each even-minute UTC slot and decodes the slot on a
    worker thread. process() returns the decodes that finished since the last call; it never waits for a decode."""

    FS_IN = 48000
    FS = 375

    def __init__(self, dial, band="", hashes=HASHES, clock=time.time, lat=None, lon=None, mode="WSPR"):
        self.dial, self.band, self.mode = float(dial), band, mode
        self.lat, self.lon = lat, lon
        self.clock = clock
        self.dec1 = dsp.FirDecimator(dsp.lowpass_taps(200.0, 1300.0, self.FS_IN, 60.0, mult=16), 16)     # 3000 Hz
        self.dec2 = dsp.FirDecimator(dsp.lowpass_taps(165.0, 205.0, 3000.0, 60.0, mult=8), 8)             # 375 Hz
        self.decoder = Decoder(self.FS, 1500.0, hashes=hashes)
        self.rest = np.zeros(0, dtype=np.complex64)
        self.t_next = None
        self.slot = None
        self.buf = np.zeros(int(SLOT_S * self.FS), dtype=np.complex64)
        self.first = None
        self.filled = 0
        self.q = queue.Queue(maxsize=1)
        self.done = collections.deque()
        self.fresh = False
        self.last = None
        self.closed = False
        self.th = threading.Thread(target=self._work, name="wspr", daemon=True)
        self.th.start()

    def close(self):
        self.closed = True
        self.decoder.budget = 0.0               # a slot being decoded stops at its next candidate
        try:
            self.q.put_nowait(None)
        except queue.Full:
            pass

    def submit(self, slot, x):
        """Queue one slot of 375 Hz samples for decoding (skipped if the worker is still busy)."""
        try:
            self.q.put_nowait((slot, np.asarray(x, dtype=np.complex64)))
            return True
        except queue.Full:
            return False

    def _work(self):
        while True:
            job = self.q.get()
            if job is None or self.closed:
                return
            slot, x = job
            try:
                res = self.decoder.decode(x)
            except Exception:                   # a bad slot must never stop the decoder
                res = []
            if self.closed:
                return
            stamp = time.strftime("%H%M", time.gmtime(slot))
            for d in res:
                d.update(info(d, self.lat, self.lon))
                d.update({"t": slot, "utc": stamp, "mode": self.mode, "band": self.band, "dial": self.dial,
                          "f": self.dial + d["freq"]})
                self.done.append(d)
            self.last = {"t": slot, "utc": stamp, "n": len(res), "secs": round(self.decoder.last_secs, 1)}
            self.fresh = True

    def _flush(self):
        """The slot is over: hand it to the worker if the whole transmission time was heard."""
        if self.slot is not None and self.first is not None and self.first <= 2.0 * self.FS and self.filled > 113.0 * self.FS:
            self.submit(self.slot, self.buf.copy())
        self.buf[:] = 0
        self.first, self.filled = None, 0

    def process(self, x48):
        now = self.clock()
        x = np.concatenate((self.rest, np.asarray(x48, dtype=np.complex64)))
        n = (len(x) // 128) * 128
        self.rest = x[n:]
        y = self.dec2.process(self.dec1.process(x[:n])) if n else np.zeros(0, dtype=np.complex64)
        m = len(y)
        if m:
            if self.t_next is None or abs(self.t_next + m / self.FS - now) > 1.0:
                self.t_next = now - m / self.FS          # first chunk, or a gap (retune, stall): line up again
            else:
                self.t_next += 0.02 * (now - (self.t_next + m / self.FS))
            t0 = self.t_next
            self.t_next = t0 + m / self.FS
            pos = 0
            while pos < m:
                t = t0 + pos / self.FS
                slot = math.floor(t / SLOT_S + 1e-9) * SLOT_S
                if self.slot is None or slot != self.slot:
                    if self.slot is not None:
                        self._flush()
                    self.slot = slot
                i = int(round((t - slot) * self.FS))
                take = min(m - pos, len(self.buf) - i)
                if take <= 0:
                    pos += 1
                    continue
                self.buf[i:i + take] = y[pos:pos + take]
                if self.first is None:
                    self.first = i
                self.filled += take
                pos += take
        out = []
        while self.done:
            out.append(self.done.popleft())
        return out
