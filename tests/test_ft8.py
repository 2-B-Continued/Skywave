"""FT8: CRC, message packing, LDPC, and the decoder against synthetic slots (weak, crowded, pure noise), plus the live
tap fed through a 48 kHz channel with its own clock."""
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ft8  # noqa: E402

ok = True


def check(name, cond, extra=""):
    global ok
    print(("PASS " if cond else "FAIL ") + name, extra)
    ok = ok and bool(cond)


rng = np.random.default_rng(11)
FS = 4000


def crc_bytewise(p77):
    """A second, byte-at-a-time CRC-14 written the way the reference C code does it (zero-extended to 82 bits)."""
    b = (p77 << 3).to_bytes(10, "big") + b"\x00\x00"
    rem, idx = 0, 0
    for bit in range(82):
        if bit % 8 == 0:
            rem ^= b[idx] << 6
            idx += 1
        rem = ((rem << 1) ^ 0x2757) if rem & 0x2000 else (rem << 1)
        rem &= 0xFFFF
    return rem & 0x3FFF


# ---- CRC
p = ft8.pack("CQ K1ABC FN42")
check("CRC known vector for CQ K1ABC FN42", ft8.crc77(p) == 0x0B2E, hex(ft8.crc77(p)))
check("CRC of a zero payload is zero", ft8.crc77(0) == 0)
same = all(ft8.crc77(v) == crc_bytewise(v) for v in (int(rng.integers(0, 2 ** 62)) << 15 | int(rng.integers(0, 2 ** 15)) for _ in range(300)))
check("bitwise CRC matches the byte-wise form on 300 payloads", same)
bits = list(ft8.int_to_bits(p << 5, 82)) + list(ft8.int_to_bits(ft8.crc77(p), 14))
check("payload followed by its CRC leaves no remainder", ft8.crc14(bits) == 0)

# ---- LDPC: every generated codeword satisfies all 83 parity checks of the separate check table
good = True
for _ in range(50):
    m = rng.integers(0, 2, ft8.LDPC_K).astype(np.uint8)
    cw = ft8.ldpc_encode(m)
    for row, n in zip(ft8._NM, ft8._NUM_ROWS):
        if sum(int(cw[i - 1]) for i in row[:n]) % 2:
            good = False
check("generator and parity-check tables agree (50 random messages)", good)
tones = ft8.encode(p)
check("79 tones, Costas sync at 0, 36 and 72", len(tones) == 79 and list(tones[:7]) == list(ft8.COSTAS) == list(tones[36:43]) == list(tones[72:79]))
check("tones are 0-7", tones.min() >= 0 and tones.max() <= 7)
llr = (2.0 * ft8.ldpc_encode(ft8.int_to_bits((p << 14) | ft8.crc77(p), 91)) - 1.0) * 4.0
llr[rng.choice(174, 20, replace=False)] *= -0.3            # 20 bits wrong but unsure
dec, err = ft8.bp_decode(llr[None, :])
check("belief propagation repairs 20 shaky bits", err[0] == 0 and ft8.bits_to_int(dec[0][:77]) == p)

# ---- pack / unpack for each message type
cases = [
    ("CQ K1ABC FN42", "std"), ("CQ DX K1ABC FN42", "std"), ("CQ 123 K1ABC FN42", "std"), ("K1ABC W9XYZ EN37", "std"),
    ("W9XYZ K1ABC -11", "std"), ("K1ABC W9XYZ R-09", "std"), ("K1ABC W9XYZ +05", "std"), ("K1ABC W9XYZ R+12", "std"),
    ("W9XYZ K1ABC RRR", "std"), ("K1ABC W9XYZ RR73", "std"), ("W9XYZ K1ABC 73", "std"), ("K1ABC W9XYZ", "std"),
    ("K1ABC/P W9XYZ JO22", "std"), ("K1ABC W9XYZ/R EN37", "std"), ("3DA0XYZ K1ABC -03", "std"),
    ("CQ PJ4/K1ABC", "nonstd"), ("TNX BOB 73 GL", "free"), ("HELLO WORLD", "free"), ("0123456789ABC", "free"),
]
for text, kind in cases:
    h = ft8.CallHashes()
    u = ft8.unpack(ft8.pack(text, h), h)
    check("round trip: " + text, u and u["text"] == text and u["type"] == kind, u and (u["text"], u["type"]))
h = ft8.CallHashes()
u = ft8.unpack(ft8.pack("PJ4/K1ABC W9XYZ RR73", h), h)
check("type 4 with the partner as a hash, known", u["text"] == "PJ4/K1ABC <W9XYZ> RR73", u["text"])
u = ft8.unpack(ft8.pack("PJ4/K1ABC W9XYZ RR73"), None)
check("unknown hash shows <...>", u["text"] == "PJ4/K1ABC <...> RR73", u["text"])
h1, h2 = ft8.CallHashes(), ft8.CallHashes()
pay = ft8.pack("W9XYZ PJ4/K1ABC -10", h1)
check("std message with a compound call: <...> before it is heard", ft8.unpack(pay, h2)["text"] == "W9XYZ <...> -10")
ft8.unpack(ft8.pack("CQ PJ4/K1ABC"), h2)                      # hearing its CQ teaches the hash
check("... and the call after it is heard", ft8.unpack(pay, h2)["text"] == "W9XYZ <PJ4/K1ABC> -10")
check("grid and report fields", ft8.unpack(ft8.pack("CQ K1ABC FN42"))["grid"] == "FN42" and ft8.unpack(ft8.pack("W9XYZ K1ABC -11"))["report"] == -11)
for bad in ("THIS MESSAGE IS FAR TOO LONG FOR FT8", "K1ABC W9XYZ HELLO THERE", "ÄÖ"):
    try:
        ft8.pack(bad)
        check("rejects " + bad, False)
    except ValueError:
        check("rejects " + bad, True)
info = ft8.info({"to": "CQ", "de": "K1ABC", "grid": "FN42"})
check("info: CQ, call and grid", info == {"cq": True, "call": "K1ABC", "to": None, "grid": "FN42"}, info)


# ---- decoding synthetic slots
def slot(sigs, n=15 * FS):
    x = np.zeros(n, dtype=np.complex128)
    for text, f, dt, snr in sigs:
        w = ft8.synth(ft8.encode(ft8.pack(text)), FS, f - 1500.0, 10 ** (snr / 20.0), phase=rng.uniform(0, 6.3))
        i = int(round((0.5 + dt) * FS))
        a, b = max(i, 0), min(i + len(w), n)
        x[a:b] += w[a - i:b - i]
    # unit signal power at 0 dB SNR in 2500 Hz: noise power over the full 4 kHz is 4000 / 2500
    return x + (rng.standard_normal(n) + 1j * rng.standard_normal(n)) * np.sqrt(FS / 2500.0 / 2)


D = ft8.Decoder(FS, 1500.0)
for snr, need in ((0, 6), (-10, 6), (-15, 6), (-17, 2)):
    hits, errs = 0, []
    for k in range(6):
        f, dt = 300 + 400 * k + rng.uniform(0, 50), rng.uniform(-1.0, 1.5)
        r = D.decode(slot([("CQ K1ABC FN42", f, dt, snr)]))
        m = [d for d in r if d["text"] == "CQ K1ABC FN42"]
        if m and abs(m[0]["freq"] - f) < 4 and abs(m[0]["dt"] - dt) < 0.1:
            hits += 1
            errs.append(m[0]["snr"] - snr)
        if any(d["text"] != "CQ K1ABC FN42" for d in r):
            hits = -99
    check("decode at %d dB SNR: %d of 6 (frequency and DT right)" % (snr, hits), hits >= need, "snr error %s" % errs)
    if snr <= -10 and errs:
        check("  SNR estimate within 3 dB at %d dB" % snr, max(abs(e) for e in errs) <= 3, errs)

msgs = ["CQ K1ABC FN42", "K1ABC W9XYZ EN37", "W9XYZ K1ABC -11", "CQ DX G4ABC IO91", "JA1XYZ VK2DEF R-07",
        "VK2DEF JA1XYZ RR73", "TNX BOB 73 GL", "CQ PJ4/K1ABC", "W1XYZ G4ABC 73"]
got = tot = 0
for trial in range(3):
    sigs = []
    for i, m in enumerate(msgs):
        f = 300 + 280 * i + rng.uniform(-20, 20)
        if i == 4:
            f = sigs[3][1] + 25                              # half on top of the one before it
        sigs.append((m, f, rng.uniform(-1.0, 1.5), rng.uniform(-14, -2)))
    t = time.perf_counter()
    r = D.decode(slot(sigs))
    secs = time.perf_counter() - t
    texts = {d["text"] for d in r}
    got += sum(s[0] in texts for s in sigs)
    tot += len(sigs)
    check("crowded slot %d: no wrong messages" % trial, texts <= set(msgs), texts - set(msgs))
check("crowded slots: %d of %d decoded, including the overlapping pair" % (got, tot), got >= tot - 1)
check("a crowded slot decodes quickly (%.2f s here)" % secs, secs < 2.0)
r = D.decode(slot([("CQ K1ABC FN42", 1000, 0.0, -6), ("CQ G4ABC IO91", 1000 + 12.5, 0.6, -10)]))
check("two signals 12.5 Hz apart, different timing", {d["text"] for d in r} == {"CQ K1ABC FN42", "CQ G4ABC IO91"}, [d["text"] for d in r])

false = 0
for k in range(40):
    n = 15 * FS
    false += len(D.decode((rng.standard_normal(n) + 1j * rng.standard_normal(n)) * (1 + k % 3)))
check("no false decodes in 40 slots of pure noise", false == 0, false)
check("decode of an empty slot is cheap (%.2f s)" % D.last_secs, D.last_secs < 1.0)


# ---- the live tap: 48 kHz channel in, slots cut on its own clock, decoded in the background
class Clock:
    t = 1_800_000_000.0 - 3.0                               # three seconds before a slot boundary

    def __call__(self):
        return self.t


clk = Clock()
tap = ft8.Ft8Tap(14.074e6, "20m", hashes=ft8.CallHashes(), clock=clk)
x4 = slot([("CQ K1ABC FN42", 1200, 0.1, -8), ("K1ABC W9XYZ EN37", 800, -0.2, -12)])
# 3 s of noise, the slot, then 2 s more; brought up to 48 kHz complex (signals are within +/-1.5 kHz of 0 Hz)
pre = (rng.standard_normal(3 * FS) + 1j * rng.standard_normal(3 * FS)) * np.sqrt(FS / 2500.0 / 2)
post = (rng.standard_normal(2 * FS) + 1j * rng.standard_normal(2 * FS)) * np.sqrt(FS / 2500.0 / 2)
x48 = np.interp(np.arange(20 * 48000) / 12.0, np.arange(20 * FS), np.concatenate((pre, x4, post)).real) + \
    1j * np.interp(np.arange(20 * 48000) / 12.0, np.arange(20 * FS), np.concatenate((pre, x4, post)).imag)
out = []
for i in range(0, len(x48), 2400):
    clk.t += 2400 / 48000.0
    out += tap.process(x48[i:i + 2400].astype(np.complex64))
t_end = time.time() + 10
while time.time() < t_end and not tap.fresh:
    time.sleep(0.05)
out += tap.process(np.zeros(0, dtype=np.complex64))
texts = sorted(d["text"] for d in out)
check("live tap decodes the slot", texts == ["CQ K1ABC FN42", "K1ABC W9XYZ EN37"], texts)
if out:
    d = [d for d in out if d["text"].startswith("CQ")][0]
    check("live decode carries slot time, band, dial and parsed call",
          d["t"] == 1_800_000_000.0 and d["utc"] == time.strftime("%H%M%S", time.gmtime(1_800_000_000)) and d["band"] == "20m"
          and d["cq"] and d["call"] == "K1ABC" and d["grid"] == "FN42" and abs(d["f"] - (14.074e6 + d["freq"])) < 1, d)
    check("live DT is near the sent offset", abs(d["dt"] - 0.1) < 0.15, d["dt"])
check("partial first slot was not decoded as a slot of its own", tap.last and tap.last["t"] == 1_800_000_000.0, tap.last)
tap.close()

print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
