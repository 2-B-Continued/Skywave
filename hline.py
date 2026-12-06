"""hline.py - the 21 cm hydrogen line: long spectrum averages, baseline subtraction and the velocity axis.

Neutral hydrogen in the Milky Way radiates at 1420.405751 MHz. Its motion around the galaxy shifts that by up to about a
megahertz either way (the Doppler effect), so the line shows as a faint, wide hump a fraction of a decibel above the noise.
Seeing it takes three things done here: averaging thousands of spectra, dividing by a reference spectrum taken where there is
no hydrogen (another frequency, or a patch of empty sky) so the radio's own bandpass ripple cancels, and turning frequency
into velocity, corrected for the observer's own motion (Earth's spin, its orbit and the Sun's drift through the galaxy) so
the answer is relative to the local standard of rest (LSR).
"""
import math

import numpy as np

REST_HZ = 1420405751.768          # the hyperfine transition of neutral hydrogen
C_KMS = 299792.458
SOLAR_APEX = (270.9595, 30.0047)  # where the Sun heads relative to the LSR (J2000 degrees), at 20 km/s
SOLAR_KMS = 20.0
EARTH_ORBIT_KMS = 29.785
EARTH_SPIN_KMS = 0.46510          # at the equator
# J2000 equatorial to galactic rotation
_GAL = np.array([[-0.0548755604, -0.8734370902, -0.4838350155],
                 [0.4941094279, -0.4448296300, 0.7469822445],
                 [-0.8676661490, -0.1980763734, 0.4559837762]])

METHODS = ("switch", "ref", "none")


# ---------------------------------------------------------------- velocity axis
def freq_to_vel(f, f0=REST_HZ):
    """Radial velocity in km/s (radio convention, positive = moving away) for observed frequency f."""
    return C_KMS * (f0 - np.asarray(f, dtype=float)) / f0


def vel_to_freq(v, f0=REST_HZ):
    return f0 * (1.0 - np.asarray(v, dtype=float) / C_KMS)


# ---------------------------------------------------------------- sky positions
def julian_day(t):
    return t / 86400.0 + 2440587.5


def lst_deg(t, lon):
    """Local sidereal time in degrees."""
    d = julian_day(t) - 2451545.0
    return (280.46061837 + 360.98564736629 * d + lon) % 360.0


def _unit(ra, dec):
    a, d = math.radians(ra), math.radians(dec)
    return np.array([math.cos(d) * math.cos(a), math.cos(d) * math.sin(a), math.sin(d)])


def _angles(v):
    return math.degrees(math.atan2(v[1], v[0])) % 360.0, math.degrees(math.asin(max(-1.0, min(1.0, v[2]))))


def altaz_to_radec(az, el, lat, lon, t):
    """Azimuth (from north through east) and elevation in degrees to right ascension and declination."""
    A, h, p = math.radians(az), math.radians(el), math.radians(lat)
    sd = math.sin(p) * math.sin(h) + math.cos(p) * math.cos(h) * math.cos(A)
    H = math.atan2(-math.cos(h) * math.sin(A), math.cos(p) * math.sin(h) - math.sin(p) * math.cos(h) * math.cos(A))
    return (lst_deg(t, lon) - math.degrees(H)) % 360.0, math.degrees(math.asin(max(-1.0, min(1.0, sd))))


def radec_to_altaz(ra, dec, lat, lon, t):
    H, d, p = math.radians(lst_deg(t, lon) - ra), math.radians(dec), math.radians(lat)
    se = math.sin(p) * math.sin(d) + math.cos(p) * math.cos(d) * math.cos(H)
    az = math.atan2(-math.cos(d) * math.sin(H), math.sin(d) * math.cos(p) - math.cos(d) * math.cos(H) * math.sin(p))
    return math.degrees(az) % 360.0, math.degrees(math.asin(max(-1.0, min(1.0, se))))


def radec_to_gal(ra, dec):
    return _angles(_GAL @ _unit(ra, dec))


def gal_to_radec(l, b):
    return _angles(_GAL.T @ _unit(l, b))


# ---------------------------------------------------------------- the observer's motion
def sun_longitude(t):
    """The Sun's apparent ecliptic longitude and the obliquity, in degrees (good to about 0.01 degree)."""
    n = julian_day(t) - 2451545.0
    L = 280.460 + 0.9856474 * n
    g = math.radians(357.528 + 0.9856003 * n)
    return (L + 1.915 * math.sin(g) + 0.020 * math.sin(2 * g)) % 360.0, 23.439 - 0.0000004 * n


def earth_orbit_velocity(t):
    """Earth's velocity around the Sun (km/s, equatorial x y z), on its slightly elliptical orbit: at right angles to the
    Sun's direction, plus the eccentricity term (about 0.5 km/s, pointing along the perihelion's normal)."""
    lam, eps = sun_longitude(t)
    n = julian_day(t) - 2451545.0
    le = math.radians(lam + 180.0)                    # Earth's heliocentric longitude
    pi = math.radians(102.937 + 0.0000470684 * n)    # longitude of perihelion
    e = 0.016709 - 1.151e-9 * n
    k = EARTH_ORBIT_KMS / math.sqrt(1.0 - e * e)
    x, y = -k * (math.sin(le) + e * math.sin(pi)), k * (math.cos(le) + e * math.cos(pi))
    o = math.radians(eps)
    return np.array([x, y * math.cos(o), y * math.sin(o)])


def solar_velocity():
    return SOLAR_KMS * _unit(*SOLAR_APEX)


def spin_velocity(lat, lon, t):
    """The observer carried east by Earth's rotation (km/s, equatorial)."""
    return EARTH_SPIN_KMS * math.cos(math.radians(lat)) * _unit(lst_deg(t, lon) + 90.0, 0.0)


def lsr_correction(ra, dec, lat, lon, t):
    """km/s to add to a topocentric velocity to get it relative to the LSR: the observer's velocity toward the source."""
    v = solar_velocity() + earth_orbit_velocity(t) + spin_velocity(lat, lon, t)
    return float(v @ _unit(ra, dec))


def pointing(az, el, lat, lon, t):
    """Everything about where the antenna points: RA/Dec, galactic l/b and the LSR correction."""
    ra, dec = altaz_to_radec(az, el, lat, lon, t)
    gl, gb = radec_to_gal(ra, dec)
    return {"az": round(az, 2), "el": round(el, 2), "ra": round(ra, 3), "dec": round(dec, 3), "l": round(gl, 2), "b": round(gb, 2),
            "v_corr": round(lsr_correction(ra, dec, lat, lon, t), 3)}


def plane_now(lat, lon, t, step=30):
    """Where the Milky Way's plane (b = 0) is in the sky now, every `step` degrees of galactic longitude."""
    out = []
    for gl in range(0, 360, step):
        ra, dec = gal_to_radec(gl, 0.0)
        az, el = radec_to_altaz(ra, dec, lat, lon, t)
        out.append({"l": gl, "az": round(az, 1), "el": round(el, 1)})
    return out


# ---------------------------------------------------------------- spectra
def power_spectra(iq, nfft, max_blocks=None, win=None):
    """Mean power spectrum (linear, centre frequency in the middle) of up to max_blocks evenly spread blocks of iq."""
    nb = len(iq) // nfft
    if nb == 0:
        return None, 0
    blocks = np.asarray(iq[:nb * nfft]).reshape(nb, nfft)
    if max_blocks and nb > max_blocks:
        blocks = blocks[np.linspace(0, nb - 1, max_blocks).astype(int)]
    if win is None:
        win = np.hanning(nfft).astype(np.float32)
    X = np.fft.fft(blocks * win, axis=1)
    p = (X.real * X.real + X.imag * X.imag).mean(axis=0)
    return np.fft.fftshift(p), len(blocks)


def fix_dc(p, half=2):
    """Bridge the bins around the centre (the tuner's DC spike) with a straight line."""
    p = np.array(p, dtype=float)
    c = len(p) // 2
    lo, hi = c - half - 1, c + half + 1
    p[lo + 1:hi] = np.linspace(p[lo], p[hi], hi - lo + 1)[1:-1]
    return p


def decimate(p, out):
    k = len(p) // out
    return np.asarray(p[:out * k], dtype=float).reshape(out, k).mean(axis=1)


def subtract(sig, ref):
    """The line as a percentage above the reference: (sig / ref - 1) x 100. The bandpass shape divides out."""
    sig, ref = np.asarray(sig, dtype=float), np.asarray(ref, dtype=float)
    return (sig / np.maximum(ref, 1e-30) - 1.0) * 100.0


def flatten(vel, y, exclude=150.0, edge=0.04, order=1):
    """Remove a slow slope (drift, filter tilt) fitted only where there is no hydrogen (|v| > exclude, away from the edges)."""
    y = np.asarray(y, dtype=float)
    n = len(y)
    keep = np.abs(vel) > exclude
    e = int(n * edge)
    keep[:e] = False
    keep[n - e:] = False
    if keep.sum() < 24:
        return y - np.median(y)
    c = np.polyfit(vel[keep], y[keep], order)
    return y - np.polyval(c, vel)


def smooth(y, k):
    if k <= 1:
        return np.asarray(y, dtype=float)
    return np.convolve(y, np.ones(k) / k, mode="same")


def noise_sigma(y):
    """Per-bin noise from neighbouring differences, so a wide hump hardly affects it."""
    d = np.diff(np.asarray(y, dtype=float))
    return float(np.median(np.abs(d)) / 0.9539) if len(d) else 0.0


def hump_stats(vel, y, k=7, span=220.0):
    """Peak of the smoothed line within +-span km/s, the noise level and whether it clearly stands out."""
    vel, y = np.asarray(vel, dtype=float), np.asarray(y, dtype=float)
    s = smooth(y, k)
    sig = noise_sigma(y) / math.sqrt(k)
    edge = max(k, len(y) // 40)
    m = np.zeros(len(y), bool)
    m[edge:len(y) - edge] = True
    m &= np.abs(vel) <= span
    if not m.any():
        return {"peak": None, "peak_v": None, "noise": round(sig, 4), "snr": 0.0, "detected": False}
    i = int(np.flatnonzero(m)[np.argmax(s[m])])
    snr = float(s[i] / sig) if sig > 0 else 0.0
    # width at half the peak, a rough measure of how spread out the gas is
    half = s[i] / 2.0
    a = i
    while a > 0 and s[a] > half:
        a -= 1
    b = i
    while b < len(s) - 1 and s[b] > half:
        b += 1
    w = np.clip(s[a:b + 1], 0, None)                 # centre of the hump: the weighted middle of its upper half
    pv = float((vel[a:b + 1] * w).sum() / w.sum()) if w.sum() > 0 else float(vel[i])
    return {"peak": round(float(s[i]), 3), "peak_v": round(pv, 1), "noise": round(sig, 4), "snr": round(snr, 1),
            "fwhm": round(abs(float(vel[b] - vel[a])), 1), "detected": bool(snr >= 5.0)}


class Accumulator:
    """Running sums of power spectra for the signal and reference phases. Light on CPU: at most `rate` FFTs per second."""

    def __init__(self, fs, nfft=4096, out=512, rate=300):
        self.fs, self.nfft, self.out, self.rate = int(fs), int(nfft), int(out), rate
        self.win = np.hanning(self.nfft).astype(np.float32)
        self.sum = {"sig": None, "ref": None}
        self.n = {"sig": 0, "ref": 0}

    def feed(self, iq, phase="sig"):
        cap = max(1, int(round(self.rate * len(iq) / float(self.fs))))
        p, k = power_spectra(iq, self.nfft, cap, self.win)
        if p is None:
            return 0
        s = self.sum[phase]
        self.sum[phase] = p * k if s is None else s + p * k
        self.n[phase] += k
        return k

    def mean(self, phase):
        if self.sum[phase] is None or not self.n[phase]:
            return None
        return decimate(fix_dc(self.sum[phase] / self.n[phase]), self.out)


def analyse(sig, ref, center, fs, v_corr=0.0, level=True, f0=REST_HZ):
    """Turn averaged spectra into the plotted line: frequencies, velocities, the line in percent, and its statistics.
    ref may be None (no baseline): the spectrum is then shown against its own median, which keeps the bandpass shape."""
    n = len(sig)
    df = fs / float(n)
    freqs = center - fs / 2.0 + (np.arange(n) + 0.5) * df
    vel = freq_to_vel(freqs, f0) + v_corr
    y = subtract(sig, ref) if ref is not None else subtract(sig, np.full(n, float(np.median(sig))))
    if level:
        y = flatten(vel, y)
    return {"f_lo": float(freqs[0]), "df": df, "vel": vel, "line": y, "stats": hump_stats(vel, y)}


def db(p):
    return 10.0 * np.log10(np.maximum(np.asarray(p, dtype=float), 1e-30))

