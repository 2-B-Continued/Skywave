"""The "Only hearing noise?" helper: each beginner cause found from synthetic evidence, nothing said when the evidence is
missing, the debounce, the spectrum features, and the engine publishing a tip in the simulator."""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from harness import *  # noqa: F401,F403  (sets the import path and quiets warnings)
import numpy as np
import noisehelp as nh

ok = True


def check(n, c, extra=""):
    global ok
    print(("PASS " if c else "FAIL ") + n, extra if not c else "")
    ok = ok and bool(c)


def base(**kw):
    """A calm moment: listening to a clear FM station, nothing wrong."""
    s = {"job": "listen", "scanning": False, "busy": False, "freq": 100.0e6, "mode": "wfm", "bw": 200000, "snr": 30.0,
         "floor": -70.0, "gate": True, "squelch": 0.0, "sq_mode": "level", "gain_auto": False, "gain_db": 28.0,
         "direct": False, "sim": False, "fixed": False, "fm": (87.5e6, 108e6), "narrow": [(144e6, 146e6), (446.0e6, 446.2e6)],
         "feats": {"band": 40.0, "here": 30.0, "wide": {"snr": 30.0, "bw": 150000, "off": 0},
                   "near": {"snr": 30.0, "bw": 150000, "off": 0, "at": True}}}
    s.update(kw)
    return s


def ids(s):
    return [t["id"] for t in nh.advise_all(s)]


quiet = {"band": 4.0, "here": 1.0, "wide": {"snr": 1.0, "bw": 1000, "off": 0}, "near": {"snr": 2.0, "bw": 600, "off": 5000, "at": False}}
narrow_sig = {"band": 30.0, "here": 20.0, "wide": {"snr": 20.0, "bw": 14000, "off": 0}, "near": {"snr": 22.0, "bw": 12000, "off": 0, "at": True}}

# ---- nothing to say
check("a clear station: no tip", ids(base()) == [])
check("not listening: no tip", ids(base(job="sweep", mode="nfm")) == [])
check("scanning: no tip", ids(base(scanning=True, mode="nfm")) == [])
check("gain finder or a pass recording running: no tip", ids(base(busy=True, mode="nfm")) == [])
check("advise with no tip gives None", nh.advise(base()) is None)

# ---- 1. wrong mode for the band
t = nh.advise(base(mode="nfm", bw=12500))
check("narrow FM on an FM station: switch to wide FM", t and t["id"] == "mode-wfm" and t["fix"] == {"kind": "mode", "mode": "wfm"}, t)
check("AM on an FM station too", ids(base(mode="am", bw=10000))[:1] == ["mode-wfm"])
check("narrow FM in the FM band with only a narrow signal: no mode tip",
      "mode-wfm" not in ids(base(mode="nfm", bw=12500, feats=narrow_sig)))
check("narrow FM in the FM band with nothing there: no mode tip", "mode-wfm" not in ids(base(mode="nfm", bw=12500, feats=quiet)))
check("Japan's FM band from the region plan", ids(base(freq=80.0e6, fm=(76e6, 95e6), mode="nfm", bw=12500))[:1] == ["mode-wfm"])
check("outside the region's FM band: no FM tip", "mode-wfm" not in ids(base(freq=80.0e6, mode="nfm", bw=12500)))
t = nh.advise(base(freq=118.1e6, feats=quiet, snr=1.0))
check("wide FM on the airband: switch to AM", t and t["id"] == "mode-am" and t["fix"]["mode"] == "am", t)
check("narrow FM on the airband with a signal: AM", ids(base(freq=118.1e6, mode="nfm", bw=12500, feats=narrow_sig))[:1] == ["mode-am"])
check("narrow FM on the airband in silence: no tip", "mode-am" not in ids(base(freq=118.1e6, mode="nfm", bw=12500, feats=quiet, snr=1.0)))
check("AM on the airband: no tip", ids(base(freq=118.1e6, mode="am", bw=10000, feats=narrow_sig)) == [])
t = nh.advise(base(freq=145.5e6, feats=narrow_sig))
check("wide FM on a ham channel with a narrow signal: narrow FM", t and t["id"] == "mode-nfm" and t["fix"]["mode"] == "nfm", t)
check("wide FM on marine channel 16 with a signal: narrow FM", ids(base(freq=156.8e6, feats=narrow_sig))[:1] == ["mode-nfm"])
check("wide FM on a walkie channel from the region plan", ids(base(freq=446.00625e6, feats=narrow_sig))[:1] == ["mode-nfm"])
check("wide FM on a two-way band but silent: no tip", ids(base(freq=145.5e6, feats=quiet, snr=1.0)) == [])
check("wide FM somewhere unlisted: no narrow tip", "mode-nfm" not in ids(base(freq=300e6, feats=narrow_sig)))
check("short wave: no mode tips", [i for i in ids(base(freq=7.1e6, mode="nfm", feats=narrow_sig)) if i.startswith("mode")] == [])

# ---- 2. tuned just beside a strong signal
f2 = {"band": 40.0, "here": 3.0, "wide": {"snr": 2.0, "bw": 1000, "off": 0}, "near": {"snr": 40.0, "bw": 150000, "off": 100000, "at": False}}
t = nh.advise(base(freq=96.8e6, feats=f2, snr=3.0))
check("off-channel wide FM: tune to the station", t and t["id"] == "offtune" and t["fix"] == {"kind": "tune", "freq": 96900000, "mode": "wfm"}, t)
check("the label names the frequency", t and "96.9 MHz" in t["label"], t and t["label"])
f2b = dict(f2, near={"snr": 40.0, "bw": 180000, "off": 52000, "at": True}, here=25.0)
check("on the edge of a station 50 kHz out: tune", nh.advise(base(freq=96.85e6, feats=f2b))["fix"]["freq"] == 96900000)
f2c = dict(f2, near={"snr": 40.0, "bw": 400000, "off": 100000, "at": True}, here=25.0)
check("a stronger neighbour while a station plays here: no tip", ids(base(feats=f2c)) == [])
f2d = dict(f2, near={"snr": 40.0, "bw": 150000, "off": 100000, "at": False}, here=12.0)
check("a different station beside one that is here: no tip", ids(base(feats=f2d)) == [])
fn = {"band": 30.0, "here": 8.0, "wide": {"snr": 10.0, "bw": 12000, "off": 0}, "near": {"snr": 30.0, "bw": 11000, "off": 6000, "at": True}}
t = nh.advise(base(freq=118.094e6, mode="am", bw=10000, feats=fn, snr=8.0))
check("airband 6 kHz off: tune to the 5 kHz channel", t and t["id"] == "offtune" and t["fix"]["freq"] == 118100000, t)
check("narrow, a little off but within 3 kHz: no tip",
      ids(base(freq=145.5e6, mode="nfm", bw=12500, feats=dict(fn, near=dict(fn["near"], off=1500)))) == [])
check("narrow, quiet channel next to a busy one 12.5 kHz away: no tip",
      ids(base(freq=446.0e6, mode="nfm", bw=12500, feats=dict(quiet, near={"snr": 30.0, "bw": 11000, "off": 12500, "at": False}), snr=1.0)) == [])
check("weak beside signal: no tip", ids(base(freq=96.8e6, feats=dict(f2, near=dict(f2["near"], snr=11.0)), snr=3.0)) == [])
check("wrong mode wins over off-tune", ids(base(freq=96.8e6, mode="nfm", feats=dict(f2, wide={"snr": 30, "bw": 120000, "off": 0})))[0] == "mode-wfm")

# ---- 3. squelch above a signal that is here
t = nh.advise(base(freq=145.5e6, mode="nfm", bw=12500, feats=narrow_sig, snr=9.0, squelch=14.0, gate=False))
check("squelch above the signal: lower it", t and t["id"] == "squelch-sig" and t["fix"] == {"kind": "squelch", "db": 7}, t)
check("squelch open: no tip", ids(base(freq=145.5e6, mode="nfm", bw=12500, feats=narrow_sig, snr=9.0, squelch=14.0, gate=True)) == [])
check("nothing there: no squelch tip", ids(base(freq=145.5e6, mode="nfm", bw=12500, feats=quiet, snr=2.0, squelch=8.0, gate=False)) == [])
check("noise reading a few dB over the floor (passband roll-off): no squelch tip",
      ids(base(freq=145.5e6, mode="nfm", bw=12500, feats=quiet, snr=7.0, squelch=8.0, gate=False)) == [])
check("tone squelch on narrow FM is left alone",
      ids(base(freq=145.5e6, mode="nfm", bw=12500, feats=narrow_sig, snr=9.0, squelch=14.0, gate=False, sq_mode="ctcss")) == [])
check("squelch off: no tip", ids(base(freq=145.5e6, mode="nfm", bw=12500, feats=narrow_sig, snr=9.0, squelch=0.0, gate=False)) == [])

# ---- 4. gain near the minimum
lowg = base(freq=300e6, mode="nfm", bw=12500, feats=quiet, snr=1.0, gain_db=0.0, floor=-85.0)
t = nh.advise(lowg)
check("gain at minimum, floor at the converter's limit: raise it", t and t["id"] == "gain" and t["fix"]["db"] == 28.0 and t["alt"] == {"kind": "gain", "auto": True}, t)
check("automatic gain: no tip", ids(dict(lowg, gain_auto=True)) == [])
check("ordinary gain: no tip", ids(dict(lowg, gain_db=28.0)) == [])
check("low gain but a lively floor: no tip", ids(dict(lowg, floor=-60.0)) == [])
check("low gain while a station comes in fine: no tip", ids(dict(lowg, snr=25.0)) == [])
check("direct sampling (gain does nothing there): no tip", ids(dict(lowg, direct=True, freq=7.1e6)) == [])
check("playing a recording: no tip", ids(dict(lowg, fixed=True)) == [])

# ---- 5. squelch so high nothing opens
t = nh.advise(base(freq=145.5e6, mode="nfm", bw=12500, feats=quiet, snr=2.0, squelch=26.0, gate=False))
check("squelch very high: bring it to 8 dB", t and t["id"] == "squelch-high" and t["fix"]["db"] == 8, t)
check("squelch moderate: no tip", ids(base(freq=145.5e6, mode="nfm", bw=12500, feats=quiet, snr=2.0, squelch=12.0, gate=False)) == [])

# ---- 6. nothing anywhere: the antenna
ant = base(feats=quiet, snr=1.0, quiet_fm_s=40.0)
t = nh.advise(ant)
check("silent FM band for a while: antenna tip with an FM first win", t and t["id"] == "antenna" and t["fix"] == {"kind": "fm"}, t)
check("not long enough: no tip", ids(dict(ant, quiet_fm_s=10.0)) == [])
check("simulator: no antenna tip", ids(dict(ant, sim=True)) == [])
check("a station here: no antenna tip", ids(dict(ant, snr=20.0)) == [])
check("quiet off the FM band does not count", ids(dict(ant, freq=300e6, quiet_fm_s=0.0)) == [])
hf = base(freq=7.1e6, mode="am", bw=10000, feats=quiet, snr=1.0, quiet_hf_s=70.0)
t = nh.advise(hf)
check("silent short wave: long-wire tip", t and t["id"] == "antenna-hf" and t["fix"]["kind"] == "fm", t)
check("low gain is the likelier cause: gain tip, not antenna", ids(dict(ant, gain_db=0.0, floor=-85.0)) == ["gain"])

# ---- one tip at a time, skipping dismissed ones
multi = base(freq=145.5e6, feats=narrow_sig, snr=9.0, squelch=26.0, gate=False)
check("several causes: most useful first", ids(multi)[0] == "mode-nfm" and "squelch-sig" in ids(multi), ids(multi))
check("dismissed tips are skipped", nh.advise(multi, skip={"mode-nfm"})["id"] == "squelch-sig")
check("every tip has plain words and a fix", all(t.get("title") and t.get("text") and t.get("label") and t.get("fix")
                                                 for s in (multi, lowg, ant, hf, base(mode="nfm"), base(freq=96.8e6, feats=f2, snr=3.0))
                                                 for t in nh.advise_all(s)))

# ---- debounce
h = nh.NoiseHelper()
s = base(mode="nfm", bw=12500)
seen = [(t0, [x["id"] for x in h.step(s, t0)]) for t0 in range(0, 8)]
check("not shown at once", seen[0][1] == [] and seen[2][1] == [])
check("shown after steady evidence", seen[5][1] == ["mode-wfm"], seen)
check("a single missing second does not hide it", [x["id"] for x in h.step(dict(s, feats=quiet), 8)] == ["mode-wfm"])
check("gone once the evidence has been away a while", h.step(dict(s, feats=quiet), 12) == [])
h = nh.NoiseHelper()
for t0 in range(0, 6):
    h.step(s, t0)
check("changing the mode starts again", h.step(dict(s, mode="am"), 6) == [])
h = nh.NoiseHelper()
flick = [h.step(s if t0 % 2 else base(), t0) for t0 in range(0, 12)]
check("evidence that keeps coming and going never shows", all(x == [] for x in flick))
h = nh.NoiseHelper()
q = base(feats=quiet, snr=1.0)
for t0 in range(0, 40):
    out = h.step(q, t0)
check("quiet time on the FM band adds up to the antenna tip", [x["id"] for x in out] == ["antenna"], out)
check("quiet time survives retuning within the band", h.quiet_fm_s >= 30)
h.step(base(), 41)
check("any signal clears the quiet time", h.quiet_fm_s == 0)

# ---- spectrum features
n, fs = 4096, 2.4e6
rng = np.random.default_rng(1)
noise = 10 * np.log10(rng.exponential(1.0, n)) - 80
binw = fs / n


def hump(spec, centre_off, width, db):
    s = spec.copy()
    c = int(n / 2 + centre_off / binw)
    w = int(width / 2 / binw)
    s[c - w:c + w] = np.maximum(s[c - w:c + w], -80 + db + rng.normal(0, 1, 2 * w))
    return s


off = -400e3
sp = hump(noise, off, 150e3, 40)
ft = nh.features(sp, fs, off, "nfm", 12500)
check("features: wide station seen as wide", ft["wide"]["snr"] > 30 and ft["wide"]["bw"] >= 100e3, ft)
check("features: band shows a signal", ft["band"] > 25, ft["band"])
sp = hump(noise, off + 100e3, 150e3, 40)
ft = nh.features(sp, fs, off, "wfm", 200000)
check("features: station 100 kHz away found with its centre", ft["near"] and abs(ft["near"]["off"] - 100e3) < 10e3 and not ft["near"]["at"], ft)
ft = nh.features(noise, fs, off, "nfm", 12500)
check("features: noise only is quiet", ft["band"] < nh.QUIET_DB and ft["here"] < 6, ft)
sp = hump(noise, off + 6e3, 10e3, 30)
ft = nh.features(sp, fs, off, "nfm", 12500)
check("features: narrow signal 6 kHz off", ft["near"]["snr"] > 20 and abs(ft["near"]["off"] - 6e3) < 1.5e3, ft["near"])
check("features: DC spike in the middle is ignored", nh.features(np.where(np.arange(n) == n // 2, -20.0, noise), fs, off, "nfm", 12500)["band"] < nh.QUIET_DB)

# ---- in the engine (simulator): narrow FM on an FM station gets the tip, and Wide FM clears it
eng, cfg, d = make_engine()
col = Collector(eng)
eng.command({"cmd": "tune", "freq": 100.0e6, "mode": "nfm"})
t0 = time.time()
tip = None
while time.time() - t0 < 15:
    st = col.last_state() or {}
    if st.get("noise"):
        tip = st["noise"][0]
        break
    time.sleep(0.5)
check("engine: wrong-mode tip published in the state", tip and tip["id"] == "mode-wfm", tip)
check("engine: not before the debounce", tip is None or time.time() - t0 >= 3.5)
eng.tap_name = "ft8"                      # a decoder tap picked this tuning itself: no advice about it
time.sleep(2.5)
check("engine: silent while a decoder tap runs", not eng.noise_tips, eng.noise_tips)
eng.tap_name = None
eng.command({"cmd": "mode", "mode": "wfm"})
time.sleep(2.5)
st = col.last_state() or {}
check("engine: the fix clears it", not st.get("noise"), st.get("noise"))
eng.stop()

print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
