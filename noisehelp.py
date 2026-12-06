"""noisehelp.py - "Only hearing noise?": spots the usual reasons a beginner hears only hiss and says what to change.

Three parts, each small enough to test on its own:
  features(spec, fs, off, mode, bw)  the few numbers the advice needs, from one spectrum (numpy, no state)
  advise_all(state) / advise(state)  the tips that apply to one moment, most useful first (pure: dicts in, dicts out)
  NoiseHelper                        debounce: a tip is only offered after several seconds of the same evidence,
                                     and the evidence starts again whenever the frequency, mode, squelch or gain changes

Tips (id, then what it needs):
  mode-wfm      narrow mode on the broadcast FM band while a wide FM station is right here (wider than any
                two-way or AM signal: 30 kHz and up)
  mode-am       Wide FM on the airband (118-137 MHz), or Narrow FM there with a signal present
  mode-nfm      Wide FM on a two-way radio band (walkie-talkies, ham, marine, weather) with a narrow signal present
  offtune       a strong signal just beside the tuned frequency, not on it
  squelch-sig   a signal is present but the squelch is set above it, so it stays silent
  gain          manual gain near the minimum and a noise floor down at the converter's own limit
  squelch-high  squelch so high that nothing has opened it for a minute
  antenna       nothing at all across the FM band for half a minute (the stock antenna, or where it stands)
  antenna-hf    nothing at all on short wave for a minute (short wave needs a long wire)
"""
import numpy as np

AIR = (118.0e6, 137.0e6)
MARINE = (156.0e6, 162.6e6)
HF_TOP = 30.0e6

NARROW_MODES = ("nfm", "am", "dsb", "usb", "lsb", "cw", "raw")
MODE_NAME = {"wfm": "Wide FM", "nfm": "Narrow FM", "am": "AM", "dsb": "DSB", "usb": "USB", "lsb": "LSB", "cw": "CW",
             "raw": "RAW"}

SIG_DB = 12.0          # a signal stands this far above the noise
STRONG_DB = 15.0       # a clear, strong signal
QUIET_DB = 10.0        # nothing anywhere in the picture rises this far above the noise
LOW_GAIN_DB = 10.0     # manual gain at or below this is "near the minimum"
LOW_FLOOR_DB = -78.0   # noise floor (engine estimate) this low: the converter hears almost nothing (its own limit is about -86)
SQ_HIGH_DB = 20.0
DEFAULT_GAIN = 28.0

# seconds of steady evidence before each tip is shown
HOLD = {"mode-wfm": 4, "mode-am": 6, "mode-nfm": 5, "offtune": 4, "squelch-sig": 5, "gain": 6, "squelch-high": 60,
        "antenna": 0, "antenna-hf": 0}
GRACE_S = 2.5          # a tip already shown survives this long without evidence (no flicker at the edge)
ANTENNA_FM_S = 30.0    # quiet time on the FM band before the antenna tip
ANTENNA_HF_S = 60.0


# ---------------------------------------------------------------------------------------------- spectrum features
def _smooth_db(spec, k):
    """Moving average in power (not dB), so a wide signal's hump reads as one block."""
    p = 10.0 ** (np.asarray(spec, dtype=np.float64) / 10.0)
    if k > 1:
        p = np.convolve(p, np.ones(k) / k, mode="same")
    return 10.0 * np.log10(np.maximum(p, 1e-30))


def _region(sm, nfloor, lo, hi):
    """The strongest signal between bins lo and hi: (peak bin, peak dB over the noise, first bin, last bin)."""
    seg = sm[lo:hi]
    if len(seg) < 3:
        return None
    k = lo + int(np.argmax(seg))
    peak = float(sm[k])
    thr = max(nfloor + 6.0, peak - 20.0)
    a = k
    while a > 0 and sm[a - 1] > thr:
        a -= 1
    b = k
    while b < len(sm) - 1 and sm[b + 1] > thr:
        b += 1
    return k, peak - nfloor, a, b


def features(spec, fs, off, mode, bw):
    """What is at and around the tuned frequency (off: Hz from the window centre) in one spectrum.

    band:  how far the strongest thing anywhere in the picture stands above the noise (the dongle's own spike at the
           centre and the roll-off at the edges are left out)
    here:  level at the tuned frequency above the noise
    wide:  the signal around the tuned frequency seen through a wide-FM-sized window: {snr, bw, off}
    near:  the strongest signal within reach of the tuned frequency for this mode: {snr, bw, off, at}
           (off: its centre relative to the tuned frequency; at: whether the tuned frequency lies on it)
    """
    spec = np.asarray(spec, dtype=np.float64)
    n = len(spec)
    if n < 64:
        return None
    binw = fs / float(n)
    c = int(round(n / 2 + off / binw))
    edge = int(n * 0.05)
    body = np.concatenate([spec[edge:n // 2 - 4], spec[n // 2 + 5:n - edge]])
    sm_n = _smooth_db(spec, max(1, int(round(2e3 / binw))))
    sm_w = _smooth_db(spec, max(1, int(round(10e3 / binw))))
    nfl_n = float(np.median(sm_n[edge:n - edge]))
    nfl_w = float(np.median(sm_w[edge:n - edge]))
    out = {"band": round(float(np.max(_smooth_db(body, 3))) - float(np.median(_smooth_db(body, 3))), 1),
           "here": None, "wide": None, "near": None}
    if not edge <= c < n - edge:
        return out
    out["here"] = round(float(sm_n[c]) - nfl_n, 1)
    # the wide view: is a broadcast FM station sitting right here?
    r = _region(sm_w, nfl_w, max(edge, c - int(60e3 / binw)), min(n - edge, c + int(60e3 / binw) + 1))
    if r:
        k, snr, a, b = r
        out["wide"] = {"snr": round(snr, 1), "bw": int(round((b - a + 1) * binw / 1e3) * 1e3),
                       "off": int(round(((a + b) / 2.0 - c) * binw))}
    # the strongest signal within reach: wide FM looks a station either side, narrow modes a little either side
    reach = 150e3 if mode == "wfm" else min(max(2 * float(bw or 12.5e3), 15e3), 20e3)
    sm, nfl = (sm_w, nfl_w) if mode == "wfm" else (sm_n, nfl_n)
    r = _region(sm, nfl, max(edge, c - int(reach / binw)), min(n - edge, c + int(reach / binw) + 1))
    if r:
        k, snr, a, b = r
        centre = k if mode == "am" else (a + b) / 2.0      # an AM carrier is the exact centre
        out["near"] = {"snr": round(snr, 1), "bw": int(round((b - a + 1) * binw / 100.0) * 100),
                       "off": int(round((centre - c) * binw)), "at": bool(a <= c <= b)}
    return out


# ---------------------------------------------------------------------------------------------- the advice
def _mhz(f):
    s = "%.4f" % (f / 1e6)
    s = s.rstrip("0")
    if s.endswith("."):
        s += "0"
    return s + " MHz"


def _in(f, rng):
    return rng is not None and rng[0] <= f <= rng[1]


def _snap(f, mode):
    if mode == "wfm":
        return round(f / 50e3) * 50e3
    if _in(f, AIR):
        return round(f / 5e3) * 5e3
    return round(f / 500.0) * 500.0


def advise_all(s):
    """Every tip that applies to one moment, most useful first. s is a plain dict:

    job, scanning, busy, freq, mode, bw, snr, floor, gate, squelch, sq_mode, gain_auto, gain_db, direct, sim, fixed,
    fm (lo, hi), narrow [(lo, hi), ...], feats (from features()), quiet_fm_s, quiet_hf_s
    """
    if s.get("job") != "listen" or s.get("scanning") or s.get("busy"):
        return []
    f = float(s.get("freq") or 0)
    mode = s.get("mode") or "wfm"
    ft = s.get("feats") or {}
    wide, near = ft.get("wide") or {}, ft.get("near") or {}
    snr = float(s.get("snr") or 0)
    fm = s.get("fm") or (87.5e6, 108e6)
    hf = f < HF_TOP
    tips = []

    # 1. the wrong kind of radio for the band
    if not hf:
        if mode in NARROW_MODES and _in(f, fm) and wide.get("snr", 0) >= STRONG_DB and wide.get("bw", 0) >= 30e3:
            tips.append({"id": "mode-wfm", "title": "This is an FM music station",
                         "text": "It needs Wide FM, but the radio is set to %s, so it comes out as hiss or mush." % MODE_NAME.get(mode, mode),
                         "fix": {"kind": "mode", "mode": "wfm"}, "label": "Switch to Wide FM"})
        elif _in(f, AIR) and (mode == "wfm" or (mode == "nfm" and near.get("snr", 0) >= SIG_DB)):
            tips.append({"id": "mode-am", "title": "Aircraft talk in AM",
                         "text": "Pilots and the tower use AM on this band, but the radio is set to %s, so voices come out as noise." % MODE_NAME.get(mode, mode),
                         "fix": {"kind": "mode", "mode": "am"}, "label": "Switch to AM"})
        elif (mode == "wfm" and not _in(f, fm) and not _in(f, AIR)
              and any(_in(f, r) for r in (s.get("narrow") or []) + [MARINE])
              and near.get("snr", 0) >= SIG_DB and 0 < near.get("bw", 0) <= 30e3):
            tips.append({"id": "mode-nfm", "title": "Two-way radio needs Narrow FM",
                         "text": "Walkie-talkies, ham and marine radio use Narrow FM. In Wide FM their voices are faint and buried in hiss.",
                         "fix": {"kind": "mode", "mode": "nfm"}, "label": "Switch to Narrow FM"})

    # 2. tuned just beside a strong signal
    if near and near.get("snr", 0) >= STRONG_DB and not any(t["id"].startswith("mode-") for t in tips):
        lim, other = (40e3, 75e3) if mode == "wfm" else (3e3, 7.5e3)
        away = abs(near.get("off", 0))
        here = ft.get("here") or 0
        # on the edge of it (but not so far that it is the next channel over), or on empty air right beside it; in the
        # narrow modes a quiet channel next to a busy one (8.33 kHz and up) is a normal place to listen, not a mistake
        beside = not near.get("at") and here < 6 and (mode == "wfm" or away < other)
        if away >= lim and ((near.get("at") and (away < other or here < SIG_DB)) or beside):
            to = _snap(f + near["off"], mode)
            if abs(to - f) >= (25e3 if mode == "wfm" else 1e3):
                tips.append({"id": "offtune", "title": "A strong signal is just beside you",
                             "text": "There is a clear signal at %s, a little away from where you are tuned. Off-centre, it sounds noisy or not at all." % _mhz(to),
                             "fix": {"kind": "tune", "freq": int(to), "mode": mode}, "label": "Tune to %s" % _mhz(to)})

    # 3. squelch set above a signal that is here
    sq = float(s.get("squelch") or 0)
    level_sq = (s.get("sq_mode") or "level") == "level" or mode != "nfm"
    # the channel level alone can read several dB over the floor on pure noise (a real dongle's passband rolls off at
    # the edges, which drags the floor estimate down), so the spectrum must also show a signal on the tuned frequency
    if (sq > 0 and level_sq and not s.get("gate") and SIG_DB * 0.5 <= snr < sq
            and near.get("at") and near.get("snr", 0) >= SIG_DB * 0.75):
        to = max(2, int(snr) - 2)
        tips.append({"id": "squelch-sig", "title": "A signal is here, but the squelch is holding it back",
                     "text": "It is %d dB above the noise and “Quiet between stations” waits for %d dB, so you hear nothing." % (int(snr), int(sq)),
                     "fix": {"kind": "squelch", "db": to}, "label": "Lower it to %d dB" % to})

    # 4. gain near the minimum
    g = s.get("gain_db")
    floor = s.get("floor")
    if (not s.get("gain_auto") and not s.get("direct") and not s.get("fixed") and g is not None and float(g) <= LOW_GAIN_DB
            and floor is not None and floor <= LOW_FLOOR_DB and snr < 10):
        tips.append({"id": "gain", "title": "The gain is turned almost all the way down",
                     "text": "At %g dB the dongle barely hears its antenna, so most stations sit under the noise." % float(g),
                     "fix": {"kind": "gain", "db": DEFAULT_GAIN}, "label": "Raise the gain to %g dB" % DEFAULT_GAIN,
                     "alt": {"kind": "gain", "auto": True}, "alt_label": "Use automatic gain"})

    # 5. squelch so high nothing ever opens it
    if sq >= SQ_HIGH_DB and level_sq and not s.get("gate") and not any(t["id"] == "squelch-sig" for t in tips):
        tips.append({"id": "squelch-high", "title": "The squelch is set very high",
                     "text": "“Quiet between stations” waits for %d dB, which only very strong, close signals reach. Most of the time nothing gets through." % int(sq),
                     "fix": {"kind": "squelch", "db": 8}, "label": "Set it to 8 dB"})

    # 6. nothing anywhere: the antenna
    if not s.get("sim") and not s.get("fixed") and not any(t["id"] == "gain" for t in tips) and snr < 6:
        if hf and float(s.get("quiet_hf_s") or 0) >= ANTENNA_HF_S:
            tips.append({"id": "antenna-hf", "title": "Short wave needs a long wire",
                         "text": "Nothing is coming in down here. The stock antenna is far too short for short wave: try several metres of wire out of a window, ideally at night. FM radio is a good check that the dongle itself works.",
                         "fix": {"kind": "fm"}, "label": "Try FM radio"})
        elif _in(f, fm) and float(s.get("quiet_fm_s") or 0) >= ANTENNA_FM_S:
            tips.append({"id": "antenna", "title": "Nothing is reaching the dongle",
                         "text": "No FM station shows up anywhere near here, and FM stations are the strongest signals around. Check the antenna is screwed on, pull its rods out, and put it near a window, up high and away from computers. Then search the band again.",
                         "fix": {"kind": "fm"}, "label": "Find FM stations"})
    return tips


def advise(s, skip=()):
    """The single most useful tip for this moment, leaving out any in skip, or None."""
    for t in advise_all(s):
        if t["id"] not in skip:
            return t
    return None


# ---------------------------------------------------------------------------------------------- debounce
class NoiseHelper:
    """Turns one-moment advice into tips worth showing: each needs HOLD seconds of steady evidence, a tip being shown
    survives a short gap, and everything starts again when the listener changes something that matters."""

    def __init__(self):
        self.reset()
        self.quiet_fm_s = 0.0
        self.quiet_hf_s = 0.0
        self._qt = None

    def reset(self):
        self.first, self.last, self.shown, self.kept, self.ctx = {}, {}, set(), {}, None

    def step(self, s, now):
        ft = s.get("feats") or {}
        f = float(s.get("freq") or 0)
        # quiet time across the band survives retuning (that is the point), but any signal ends it
        dt = 0.0 if self._qt is None else min(2.0, max(0.0, now - self._qt))
        self._qt = now
        band = ft.get("band")
        if band is None or s.get("job") != "listen":
            pass
        elif band >= QUIET_DB + 3:
            self.quiet_fm_s = self.quiet_hf_s = 0.0
        elif band < QUIET_DB:
            fm = s.get("fm") or (87.5e6, 108e6)
            if _in(f, fm):
                self.quiet_fm_s += dt
            elif f < HF_TOP:
                self.quiet_hf_s += dt
        s = dict(s, quiet_fm_s=self.quiet_fm_s, quiet_hf_s=self.quiet_hf_s)
        ctx = (round(f / 1e3), s.get("mode"), round(float(s.get("squelch") or 0)), bool(s.get("gain_auto")),
               s.get("gain_db"), s.get("job"))
        if ctx != self.ctx:
            self.first, self.last, self.shown, self.kept, self.ctx = {}, {}, set(), {}, ctx
        tips = advise_all(s)
        ids = [t["id"] for t in tips]
        for i in ids:
            self.first.setdefault(i, now)
            self.last[i] = now
        out = []
        for i in list(self.first):
            if i not in ids and (i not in self.shown or now - self.last[i] > GRACE_S):
                self.first.pop(i, None)
                self.last.pop(i, None)
                self.shown.discard(i)
                self.kept.pop(i, None)
        latest = {t["id"]: t for t in tips}
        for i in self.first:
            if i in self.shown or now - self.first[i] >= HOLD.get(i, 5):
                self.shown.add(i)
                if i in latest:
                    self.kept[i] = latest[i]
                t = self.kept.get(i)
                if t:
                    out.append(t)
        order = {t["id"]: n for n, t in enumerate(tips)}
        out.sort(key=lambda t: order.get(t["id"], 99))
        return out
