"""Hydrogen line: averaging, baseline subtraction, the velocity axis and sky maths with known values, the simulator's hump,
and a whole observation through the engine."""
import calendar
import math
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from harness import make_engine, Collector  # noqa: E402
import hline as H  # noqa: E402
from sim import SimSource  # noqa: E402

ok = True


def check(name, cond, extra=""):
    global ok
    print(("PASS " if cond else "FAIL ") + name, extra)
    ok = ok and bool(cond)


rng = np.random.default_rng(3)
FS = 2400000

# ---------------------------------------------------------------- averaging
acc = H.Accumulator(FS, nfft=4096, out=512, rate=10 ** 6)
for _ in range(20):
    acc.feed((rng.standard_normal(FS // 20) + 1j * rng.standard_normal(FS // 20)).astype(np.complex64), "sig")
m = acc.mean("sig")
spread = float(np.std(m[10:-10]) / np.mean(m[10:-10]))
expect = 1 / math.sqrt(acc.n["sig"] * 8)
check("average of white noise is flat", len(m) == 512 and spread < 2 * expect, "%.4f vs %.4f" % (spread, expect))
check("spread falls like 1/sqrt(N)", spread > 0.5 * expect, acc.n["sig"])
light = H.Accumulator(FS, rate=300)
k = light.feed(np.zeros(FS // 20, np.complex64), "sig")
check("CPU cap: about 300 FFTs a second", k == 15, k)
check("nothing averaged yet gives no spectrum", light.mean("ref") is None)
sp = np.ones(64)
sp[32] = 50.0
check("DC spike bridged", np.allclose(H.fix_dc(sp), 1.0))

# ---------------------------------------------------------------- baseline subtraction
x = np.linspace(-1, 1, 512)
band = 1.0 - 0.4 * x ** 2 + 0.05 * np.sin(20 * x)            # a lumpy receiver bandpass
line = 0.12 * np.exp(-0.5 * (x / 0.08) ** 2)
pct = H.subtract(band * (1 + line), band)
check("dividing by the reference leaves the line only", np.allclose(pct, line * 100, atol=1e-9))
vel = np.linspace(-250, 250, 512)
tilted = 0.12 * 100 * np.exp(-0.5 * (vel / 20) ** 2) + 0.01 * vel + 3.0
flat = H.flatten(vel, tilted)
check("slope fitted away from the line and removed", abs(flat[0]) < 0.05 and abs(flat[-1]) < 0.05 and abs(flat[256] - 12) < 0.2, (flat[0], flat[256]))

# ---------------------------------------------------------------- velocity axis
check("rest frequency is 0 km/s", abs(float(H.freq_to_vel(H.REST_HZ))) < 1e-9)
check("1 km/s is 4.738 kHz", abs(float(H.REST_HZ - H.vel_to_freq(1.0)) - 4737.97) < 0.05, H.REST_HZ - H.vel_to_freq(1.0))
check("100 km/s away is 473.8 kHz lower", abs(float(H.freq_to_vel(H.REST_HZ - 473797.0)) - 100.0) < 0.01)
check("approaching gas is above the rest frequency", float(H.freq_to_vel(H.REST_HZ + 1e5)) < 0)
check("frequency and velocity round trip", abs(float(H.freq_to_vel(H.vel_to_freq(-87.3))) + 87.3) < 1e-6)

# ---------------------------------------------------------------- sky maths
l, b = H.radec_to_gal(266.40499, -28.93617)
check("galactic centre is l = 0, b = 0", min(l, 360 - l) < 0.1 and abs(b) < 0.1, (l, b))
_, b = H.radec_to_gal(192.85948, 27.12825)
check("north galactic pole is b = +90", b > 89.95, b)
ra, dec = H.gal_to_radec(90.0, 0.0)
l, b = H.radec_to_gal(ra, dec)
check("galactic to equatorial round trip", abs(l - 90) < 1e-6 and abs(b) < 1e-6)
t = calendar.timegm((2026, 6, 1, 12, 0, 0))
ra, dec = H.altaz_to_radec(123.0, 37.0, -33.9, 151.2, t)
az, el = H.radec_to_altaz(ra, dec, -33.9, 151.2, t)
check("az/el to RA/Dec round trip", abs(az - 123.0) < 1e-6 and abs(el - 37.0) < 1e-6, (az, el))
ra, dec = H.altaz_to_radec(0.0, 90.0, 51.5, -0.1, t)
check("the zenith is at declination = latitude, RA = local sidereal time", abs(dec - 51.5) < 1e-6 and abs((ra - H.lst_deg(t, -0.1) + 180) % 360 - 180) < 1e-6)
check("sidereal time at J2000.0 is 280.46 degrees", abs(H.lst_deg(946728000.0, 0.0) - 280.46061837) < 1e-6)
check("Sun's motion is 20 km/s toward the apex", abs(H.solar_velocity() @ H._unit(*H.SOLAR_APEX) - 20.0) < 1e-9)
eq = calendar.timegm((2026, 3, 20, 14, 46, 0))                 # March equinox: the Sun at ecliptic longitude 0
lam, _ = H.sun_longitude(eq)
check("Sun's longitude at the equinox is 0", min(lam, 360 - lam) < 0.05, lam)
vo = H.earth_orbit_velocity(eq)
check("Earth heads for RA 18 h, Dec -23.4 at the equinox at about 29.8 km/s", np.degrees(np.arccos(vo @ H._unit(270.0, -23.439) / np.linalg.norm(vo))) < 1.1 and 29.7 < np.linalg.norm(vo) < 30.1, vo)
fast = np.linalg.norm(H.earth_orbit_velocity(calendar.timegm((2026, 1, 3, 17, 0, 0))))
slow = np.linalg.norm(H.earth_orbit_velocity(calendar.timegm((2026, 7, 6, 18, 0, 0))))
check("Earth is fastest at perihelion (30.29 km/s) and slowest at aphelion (29.29 km/s)", abs(fast - 30.29) < 0.02 and abs(slow - 29.29) < 0.02, (fast, slow))
check("Earth's spin is 0.465 km/s at the equator, nothing at the poles", abs(np.linalg.norm(H.spin_velocity(0, 0, t)) - 0.4651) < 1e-4 and np.linalg.norm(H.spin_velocity(90, 0, t)) < 1e-9)
c = H.lsr_correction(270.9595, 30.0047, 0, 0, eq)
want = 20.0 + vo @ H._unit(270.9595, 30.0047) + H.spin_velocity(0, 0, eq) @ H._unit(270.9595, 30.0047)
check("LSR correction adds the three motions", abs(c - want) < 1e-9 and 20 < c < 50, c)
pt = H.pointing(180.0, 60.0, -33.9, 151.2, t)
check("pointing gives l, b and a correction", set(pt) >= {"l", "b", "ra", "dec", "v_corr"} and abs(pt["v_corr"]) < 52, pt)
pl = H.plane_now(-33.9, 151.2, t)
check("the Milky Way's plane listed every 30 degrees", len(pl) == 12 and all(-90 <= p["el"] <= 90 for p in pl))

# ---------------------------------------------------------------- the line finder
vel = np.linspace(-250, 250, 512)
noise = rng.standard_normal(512) * 1.0
st = H.hump_stats(vel, noise)
check("plain noise is not a detection", not st["detected"], st)
st = H.hump_stats(vel, noise + 8 * np.exp(-0.5 * ((vel - 30) / 15) ** 2))
check("a hump is found at its velocity", st["detected"] and abs(st["peak_v"] - 30) < 6 and 25 < st["fwhm"] < 50, st)

# ---------------------------------------------------------------- the simulator's hump, frequency switched by hand
src = SimSource(fs=FS, freq=H.REST_HZ, gain=30.0, stations=[], aircraft=[])
acc = H.Accumulator(FS)
LUT = (np.arange(256, dtype=np.float32) - 127.5) / 127.5


def grab(phase, secs):
    for _ in range(int(secs * 20)):
        raw = np.frombuffer(src.read_samples(FS // 20), np.uint8)
        iq = (LUT[raw[0::2]] + 1j * LUT[raw[1::2]]).astype(np.complex64)
        acc.feed(iq - iq.mean(), phase)


t0 = time.time()
grab("sig", 2.5)
src.set_freq(H.REST_HZ + 2.5e6)
grab("ref", 2.5)
a = H.analyse(acc.mean("sig"), acc.mean("ref"), H.REST_HZ, FS)
st = a["stats"]
check("simulator: hump detected in 5 s", st["detected"] and st["snr"] > 8, st)
check("simulator: peak near -4 km/s, about 15 % high", abs(st["peak_v"] + 4) < 10 and 8 < st["peak"] < 22, st)
far = np.abs(a["vel"]) > 150
check("simulator: flat away from the line", abs(float(np.mean(a["line"][far]))) < 1.0)
src.set_freq(100e6)
check("simulator: no hydrogen far from 1420 MHz", isinstance(src._hydrogen(1000), float))

# ---------------------------------------------------------------- through the engine
eng, cfg, d = make_engine(env={"LAT": "-33.92", "LON": "18.42"})
col = Collector(eng)
time.sleep(1.5)
before = eng.vfo
eng.command({"cmd": "job", "name": "hline", "params": {"dur": 8, "method": "switch", "az": 180, "el": 70, "gain": 30}})
time.sleep(1.0)
check("engine: job running at 1420.4 MHz", eng.job == "hline" and abs(eng.center - H.REST_HZ) < 1, (eng.job, eng.center))
run = col.wait_for("hline", 6, lambda e: e.get("state") == "running" and e.get("line"))
check("engine: running average with progress", run and 0 < run["progress"] < 1 and len(run["line"]) == 512, run and run.get("progress"))
done = col.wait_for("hline", 15, lambda e: e.get("state") == "done")
check("engine: finishes with the hump found", done and done["stats"]["detected"] and done["n_ref"] > 0, done and done.get("stats"))
check("engine: LSR frame with pointing", done and done["frame"] == "lsr" and done["pointing"] and "l" in done["pointing"], done and done.get("pointing"))
time.sleep(1.0)
check("engine: back to listening on the frequency tuned before", eng.job == "listen" and abs(eng.vfo - before) < 1, (eng.vfo, before))
eng.command({"cmd": "job", "name": "hline", "params": {"method": "ref", "dur": 5}})
time.sleep(1.0)
check("engine: baseline from a reference needs one first", eng.job == "listen" and col.wait_for("hline", 2, lambda e: e.get("state") == "cancelled"))
eng.command({"cmd": "job", "name": "hline", "params": {"kind": "ref", "dur": 5, "gain": "auto"}})
check("engine: reference captured", col.wait_for("hline_ref", 12, lambda e: e.get("ref")) and eng.hl_ref is not None)
eng.command({"cmd": "job", "name": "hline", "params": {"method": "ref", "dur": 30}})
time.sleep(4)
eng.command({"cmd": "hline_stop"})
dn = col.wait_for("hline", 5, lambda e: e.get("state") == "done" and e.get("method") == "ref")
check("engine: stopping early keeps the result", dn and dn.get("early") and dn.get("line"), dn and dn.get("elapsed"))
eng.command({"cmd": "job", "name": "hline", "params": {"dur": 60}})
time.sleep(1.5)
n_cancel = len([e for e in col.find("hline") if e.get("state") == "cancelled"])
eng.command({"cmd": "tune", "freq": 100e6})
time.sleep(1.0)
check("engine: tuning away cancels it", len([e for e in col.find("hline") if e.get("state") == "cancelled"]) == n_cancel + 1 and eng.job == "listen")
eng.command({"cmd": "job", "name": "hline", "params": {"dur": "nan", "gain": 1e9, "offset": -5, "az": "x", "el": None}})
time.sleep(1.0)
check("engine: junk parameters are clamped", eng.job == "hline" and eng.hl["dur"] == 60.0 and eng.hl["gain"] == 49.6 and eng.hl["off"] == 1.5e6 and eng.hl["az"] is None, eng.hl)
eng.command({"cmd": "job", "name": "listen"})
check("no engine errors", not [e for e in col.events if e.get("type") == "notice" and e.get("level") == "error"])
print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
