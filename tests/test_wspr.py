"""WSPR: message packing (types 1, 2 and 3), the hash, the convolutional code against the Fano decoder, and the slot
decoder against synthetic slots (weak, offset in time, frequency and drift, crowded, pure noise), plus the live tap fed
through a 48 kHz channel with its own clock and the simulator's beacons."""
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import wspr  # noqa: E402

ok = True


def check(name, cond, extra=""):
    global ok
    print(("PASS " if cond else "FAIL ") + name, extra)
    ok = ok and bool(cond)


rng = np.random.default_rng(5)
FS = 375

# ---- constants
check("162-bit sync vector (63 ones, starts 1100000010001110)", len(wspr.SYNC) == 162 and int(wspr.SYNC.sum()) == 63
      and "".join(map(str, wspr.SYNC[:16])) == "1100000010001110", int(wspr.SYNC.sum()))
check("interleave is a permutation of 162 positions", sorted(wspr.PERM.tolist()) == list(range(162)))
check("interleave starts with the bit-reversed indices 0, 128, 64, 32, 160",
      wspr.PERM[:5].tolist() == [0, 128, 64, 32, 160], wspr.PERM[:5].tolist())
check("tone spacing and symbol length", abs(wspr.TONE_HZ - 1.46484375) < 1e-9 and abs(wspr.SYMBOL_S * 162 - 110.592) < 1e-3)

# ---- lookup3 hash: the published test values of hashlittle(), and the 15-bit form used for calls
check("lookup3 of an empty key", wspr.lookup3(b"", 0) == 0xDEADBEEF)
check("lookup3 'Four score...' seed 0", wspr.lookup3(b"Four score and seven years ago", 0) == 0x17770551)
check("lookup3 'Four score...' seed 1", wspr.lookup3(b"Four score and seven years ago", 1) == 0xCD628161)
check("15-bit call hash", 0 <= wspr.hash15("K1ABC") < 32768 and wspr.hash15("K1ABC") != wspr.hash15("K1ABD"))

# ---- packing: the example message worked out by hand from the protocol
#   " K1ABC": 36, 20, 1, A=0, B=1, C=2 -> ((((36*36+20)*10+1)*27+0)*27+1)*27+2 = 259047992
#   FN42: (179 - 10*5 - 4)*180 + 10*13 + 2 = 22632; *128 + 37 + 64 = 2896997
v = wspr.pack("K1ABC FN42 37")
check("K1ABC FN42 37 packs to the hand-worked numbers", v >> 22 == 259047992 and v & 0x3FFFFF == 2896997, (v >> 22, v & 0x3FFFFF))
tones = wspr.encode(v)
check("162 symbols, 0-3, sync bit in the low bit", len(tones) == 162 and tones.min() >= 0 and tones.max() <= 3
      and ((tones & 1) == wspr.SYNC).all())
# an independent encoder, written from the protocol description: shift register, two parities, bit-reversal order
st, coded = 0, []
for b in [(v >> (49 - i)) & 1 for i in range(50)] + [0] * 31:
    st = ((st << 1) | b) & 0xFFFFFFFF
    coded += [bin(st & 0xF2D05351).count("1") % 2, bin(st & 0xE4613C47).count("1") % 2]
chan, p = [0] * 162, 0
for i in range(256):
    j = int(format(i, "08b")[::-1], 2)
    if j < 162:
        chan[j] = coded[p]
        p += 1
check("encoder agrees with a second, plain implementation", [int(wspr.SYNC[i]) + 2 * chan[i] for i in range(162)] == tones.tolist())

cases = [("K1ABC FN42 37", 1), ("W1AW FN31 0", 1), ("G4ABC IO91 23", 1), ("VK2DEF QF56 60", 1), ("JA1XYZ PM95 3", 1),
         ("PJ4/K1ABC 37", 2), ("G/K1ABC 10", 2), ("K1ABC/P 30", 2), ("K1ABC/7 20", 2), ("K1ABC/12 27", 2), ("ZS6/W1AW 33", 2)]
for text, kind in cases:
    h = wspr.CallHashes()
    u = wspr.unpack(wspr.pack(text, h), h)
    check("round trip: " + text, u and u["text"] == text and u["type"] == kind, u)
h = wspr.CallHashes()
t3 = wspr.pack("<PJ4/K1ABC> FK52UD 37")
check("type 3 unknown hash shows <...>", wspr.unpack(t3, h)["text"] == "<...> FK52UD 37", wspr.unpack(t3, h))
wspr.unpack(wspr.pack("PJ4/K1ABC 37"), h)                 # hearing the type 2 message teaches the hash
u = wspr.unpack(t3, h)
check("type 3 named once the call was heard", u["text"] == "<PJ4/K1ABC> FK52UD 37" and u["call"] == "PJ4/K1ABC" and u["grid"] == "FK52UD", u)
h.save("PA0SKT/2")
n4 = ((((24 * 36 + 3) * 10 + 3) * 27 + 26) * 27 + 26) * 27 + 9      # "O33  J": grid "JO33" with two blank characters
u = wspr.unpack((n4 << 22) | (128 * wspr.hash15("PA0SKT/2") - 41 + 64), h)
check("type 3 with a 4-character grid (sent padded with blanks)", u and u["text"] == "<PA0SKT/2> JO33 40" and u["grid"] == "JO33", u)
# whole channel symbol sequences worked out from the reference encoder's steps, message by message
REF_TONES = {
    "K1ABC FN42 37": "3300200010201312221003231332202000320123220022321102332102213212220330303012102120321320033230322030202010"
                     "23021112330231212221332000010320132222202332323320031222",
    "F/PE0FKO 30": "3122222030223330021001031312022020100303200020101120112302231210000110303232102100103120213030100010000210"
                   "21223110332233232201312022232320310200222110301302033020",
}
for text, want in REF_TONES.items():
    check("reference channel symbols: " + text, "".join(map(str, wspr.encode(wspr.pack(text)).tolist())) == want)
check("power moved to an allowed value", wspr.unpack(wspr.pack("K1ABC FN42 35"))["dbm"] == 37 and wspr.unpack(wspr.pack("K1ABC FN42 99"))["dbm"] == 60)
for bad in ("K1ABC", "HELLO WORLD 37", "K1ABC ZZ99 37", "ABCDEFG FN42 37", "<K1ABC> FN42 37", "ABCD/K1ABC 37"):
    try:
        wspr.pack(bad)
        check("rejects " + bad, False)
    except ValueError:
        check("rejects " + bad, True)
check("unpack refuses a grid past RR99", wspr.unpack((259047992 << 22) | (32400 * 128 + 37 + 64)) is None)
check("grid centre and distance", wspr.grid_latlon("FN42") == (42.5, -71.0)
      and abs(wspr.distance_km(-33.92, 151.2, *wspr.grid_latlon("QF56")) - 50) < 60)

# ---- convolutional code and Fano: hard bits, then soft bits with noise
bits = wspr.message_bits(v)
c = wspr.conv_encode(bits)
perfect = [((-9.0, 0.9) if b else (0.9, -9.0)) for b in c]
check("Fano decodes a clean codeword", wspr.fano(perfect) == bits)
fails = wrong = 0
for trial in range(20):
    m = int(rng.integers(0, 2 ** 50))
    bits = wspr.message_bits(m)
    c = wspr.conv_encode(bits).astype(float)
    llr = (2 * c - 1) * 4.0 + rng.standard_normal(162) * np.sqrt(8.0)   # Eb/N0 3 dB: about 8% of the signs wrong
    pr = 1 / (1 + np.exp(-llr))
    metric = list(zip((np.log2(2 * (1 - pr) + 1e-12) - 0.5).tolist(), (np.log2(2 * pr + 1e-12) - 0.5).tolist()))
    out = wspr.fano(metric)
    fails += out != bits
    wrong += int(((llr > 0) != (c > 0)).sum())
check("Fano repairs noisy soft bits (20 random messages, %d of 3240 bits wrong, %d failed)" % (wrong, fails), fails <= 1 and wrong > 150)


# ---- decoding synthetic slots
def slot(sigs, n=120 * FS, noise=1.0):
    """sigs: (text, offset from 1500 Hz, DT, SNR in 2500 Hz, drift Hz). Unit noise power in 2500 Hz."""
    x = np.zeros(n, dtype=np.complex128)
    for text, f, dt, snr, drift in sigs:
        w = wspr.synth(wspr.encode(wspr.pack(text)), FS, f, 10 ** (snr / 20.0), drift, rng.uniform(0, 6.3))
        i = int(round((1.0 + dt) * FS))
        a, b = max(i, 0), min(i + len(w), n)
        x[a:b] += w[a - i:b - i]
    return x + noise * (rng.standard_normal(n) + 1j * rng.standard_normal(n)) * np.sqrt(FS / 2500.0 / 2)


D = wspr.Decoder(FS, 1500.0)
for snr, need in ((-10, 6), (-20, 6), (-24, 6), (-26, 5)):
    hits, errs = 0, []
    for k in range(6):
        f, dt, drift = rng.uniform(-95, 95), rng.uniform(-1.8, 3.0), rng.uniform(-3, 3)
        r = D.decode(slot([("K1ABC FN42 37", f, dt, snr, drift)]))
        m = [d for d in r if d["text"] == "K1ABC FN42 37"]
        if m and abs(m[0]["freq"] - 1500 - f) < 0.5 and abs(m[0]["dt"] - dt) < 0.2 and abs(m[0]["drift"] - drift) <= 1.5:
            hits += 1
            errs.append(m[0]["snr"] - snr)
        if any(d["text"] != "K1ABC FN42 37" for d in r):
            hits = -99
    check("decode at %d dB SNR in 2500 Hz: %d of 6 (frequency, DT and drift right)" % (snr, hits), hits >= need, "snr error %s" % errs)
    if errs:
        check("  SNR estimate within 2 dB at %d dB" % snr, max(abs(e) for e in errs) <= 2, errs)

msgs = ["K1ABC FN42 37", "G4ABC IO91 23", "VK2DEF QF56 30", "JA1XYZ PM95 33", "W9XYZ EN37 40", "PJ4/K1ABC 37",
        "DL1AB JO62 20", "ZL2CD RE78 27"]
got = tot = 0
for trial in range(3):
    sigs = [(m, -90 + 24 * i + rng.uniform(-3, 3), rng.uniform(-1.5, 2.5), rng.uniform(-24, -5), rng.uniform(-2, 2))
            for i, m in enumerate(msgs)]
    t = time.perf_counter()
    r = D.decode(slot(sigs))
    secs = time.perf_counter() - t
    texts = {d["text"] for d in r}
    got += sum(s[0] in texts for s in sigs)
    tot += len(sigs)
    check("busy slot %d: no wrong messages" % trial, texts <= set(msgs), texts - set(msgs))
check("busy slots: %d of %d decoded" % (got, tot), got >= tot - 1)
check("a busy slot decodes quickly (%.2f s here)" % secs, secs < 10.0)
r = D.decode(slot([("K1ABC FN42 37", 10.0, 0.0, -10, 0.0), ("G4ABC IO91 23", 14.5, 0.7, -16, 0.0)]))
check("two signals 4.5 Hz apart (overlapping tones)", {d["text"] for d in r} == {"K1ABC FN42 37", "G4ABC IO91 23"}, [d["text"] for d in r])
h = wspr.CallHashes()
D3 = wspr.Decoder(FS, 1500.0, hashes=h)
r = D3.decode(slot([("<PJ4/K1ABC> FK52UD 37", -40.0, 0.2, -12, 0.0), ("PJ4/K1ABC 37", 40.0, 0.0, -12, 0.0)]))
check("type 2 and 3 in one slot: the hashed call is named", sorted(d["text"] for d in r) == ["<PJ4/K1ABC> FK52UD 37", "PJ4/K1ABC 37"], [d["text"] for d in r])

false, worst = 0, 0.0
for k in range(30):
    r = D.decode(slot([], noise=1 + k % 3))
    false += len(r)
    worst = max(worst, D.last_secs)
check("no false decodes in 30 slots of pure noise", false == 0, false)
x = slot([]) + 0.3 * np.exp(2j * np.pi * 37.0 * np.arange(120 * FS) / FS)      # a steady carrier in the band
check("a steady carrier is not decoded", D.decode(x) == [])
check("decode of an empty slot is cheap (%.2f s)" % worst, worst < 3.0)
check("info: distance from the receiver", wspr.info({"call": "K1ABC", "grid": "FN42"}, -33.92, 151.2)["km"] > 15000
      and wspr.info({"call": "K1ABC", "grid": "FN42"})["km"] is None)


# ---- the live tap: 48 kHz channel in, slots cut on its own clock, decoded in the background
class Clock:
    t = 1_800_000_000.0 - 3.0                               # three seconds before an even-minute boundary

    def __call__(self):
        return self.t


check("test clock sits before an even minute", (Clock.t + 3.0) % 120 == 0)
clk = Clock()
tap = wspr.WsprTap(14.0956e6, "20m", hashes=wspr.CallHashes(), clock=clk, lat=-33.92, lon=151.2)
base = np.concatenate((slot([], n=3 * FS), slot([("K1ABC FN42 37", 30.0, 0.2, -18, 0.5), ("VK2DEF QF56 30", -50.0, -0.3, -22, 0.0)]),
                       slot([], n=3 * FS)))
src = np.arange(len(base))
out = []
CH = 4800
for i in range(0, int((len(base) - 2) / FS * 48000) // CH * CH, CH):
    pos = np.arange(i, i + CH) * (FS / 48000.0)
    x48 = np.interp(pos, src, base.real) + 1j * np.interp(pos, src, base.imag)
    clk.t += CH / 48000.0
    out += tap.process(x48.astype(np.complex64))
t_end = time.time() + 30
while time.time() < t_end and not tap.fresh:
    time.sleep(0.05)
out += tap.process(np.zeros(0, dtype=np.complex64))
texts = sorted(d["text"] for d in out)
check("live tap decodes the slot", texts == ["K1ABC FN42 37", "VK2DEF QF56 30"], texts)
if out:
    d = [d for d in out if d["call"] == "K1ABC"][0]
    check("live decode carries slot time, band, dial, call, grid, power and distance",
          d["t"] == 1_800_000_000.0 and d["band"] == "20m" and d["mode"] == "WSPR" and d["grid"] == "FN42" and d["dbm"] == 37
          and abs(d["f"] - (14.0956e6 + d["freq"])) < 1 and d["km"] > 15000, d)
    check("live DT and frequency near what was sent", abs(d["dt"] - 0.2) < 0.3 and abs(d["freq"] - 1530.0) < 1.0, (d["dt"], d["freq"]))
check("partial first slot was not decoded as a slot of its own", tap.last and tap.last["t"] == 1_800_000_000.0, tap.last)
tap.close()

# ---- the simulator's beacons decode
import sim  # noqa: E402
s = sim.WsprSim(14.0956e6, seed=28)
for k in (0, 1):
    t0 = 1_800_000_000.0 + 120 * k
    r = wspr.Decoder(FS, 1500.0, hashes=wspr.CallHashes()).decode(s.slot_baseband(t0, noise=True))
    want = {m[k % len(m)] for m, *_ in s.SCRIPT}
    got = {d["text"].replace("<...>", "<PJ4/K1ABC>") for d in r}
    check("simulated beacons, slot %d: %d of %d" % (k, len(got & want), len(want)), got == want, sorted(got))

print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
