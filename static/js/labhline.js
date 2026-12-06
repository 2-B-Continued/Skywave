/* labhline.js - the Lab's Hydrogen tab: observe the 21 cm line of neutral hydrogen in the Milky Way. The server averages
   thousands of spectra near 1420.4 MHz and divides by a reference (another frequency, or a patch of empty sky), so the faint
   hump left over is the galaxy's gas. This draws it against velocity, says what was found, and saves or compares captures. */
(function () {
  'use strict';
  const RS = window.RS, $ = RS.$, esc = RS.esc, Lab = RS.pages.lab;
  if (!Lab || !Lab.panes) return;
  const { card, tog } = Lab.ui;
  const REST = 1420405751.768, C = 299792.458;
  const DURS = [[10, '10 seconds'], [30, '30 seconds'], [60, '1 minute'], [120, '2 minutes'], [300, '5 minutes'], [600, '10 minutes'], [1800, '30 minutes'], [3600, '1 hour']];
  const METHODS = [['switch', 'Frequency switching', 'Alternates every 2 s between 1420.4 MHz and a quiet frequency 2.5 MHz higher, then divides one by the other. Works anywhere, nothing to prepare.', 'Switching'],
    ['ref', 'Cold-sky reference', 'Divides by a reference you took earlier with the antenna pointed away from the Milky Way. Cleaner, but take a new reference if anything changes.', 'Cold sky'],
    ['none', 'None', 'The plain average. Shows the radio\'s own bandpass shape as well; only for checking the set-up.', 'None']];
  const SMOOTH = [[1, 'None'], [5, 'Light'], [9, 'Medium'], [17, 'Strong']];
  const O = Object.assign({ dur: 60, method: 'switch', gain: 40, az: 180, el: 45, sm: 9, cmp: true }, RS.store.get('hl_opts', {}));
  const H = Lab.hline = { cur: RS.store.get('hl_last', null), prev: RS.store.get('hl_prev', null), live: null, running: false, ref: null, sky: null };
  const fmt = (v, d) => v == null || !isFinite(v) ? '-' : (+v).toFixed(d == null ? 1 : d);
  const sgn = (v, d) => { if (v == null || !isFinite(v)) return '-'; const t = Math.abs(v).toFixed(d == null ? 1 : d); return (+t === 0 ? '' : v > 0 ? '+' : '−') + t; };
  const kv = (k, v) => '<div class="lb-kv"><span>' + esc(k) + '</span><b>' + esc(v) + '</b></div>';
  const field = (id, label, ctl, help) => '<div class="lb-row"><div class="lb-l"><label for="' + id + '">' + esc(label) + '</label>' + (help ? '<div class="small muted" id="' + id + '-h">' + esc(help) + '</div>' : '') + '</div><div class="lb-c">' + ctl + '</div></div>';
  const opts = (list, v) => list.map(o => '<option value="' + o[0] + '"' + (String(o[0]) === String(v) ? ' selected' : '') + '>' + esc(o[1]) + '</option>').join('');
  const save = () => RS.store.set('hl_opts', O);

  // ---------------------------------------------------------------- the groups
  Lab.panes.hline = () => card('Hydrogen line', 'Point a dish or horn at the Milky Way and see its hydrogen gas: a faint hump near 1420.4 MHz, shifted by how fast the gas moves toward or away from us.',
    '<div class="hl">' +
      '<div class="hl-ctl">' +
        field('hl-dur', 'Integration time', '<select id="hl-dur" aria-describedby="hl-dur-h">' + opts(DURS, O.dur) + '</select>', 'Longer is smoother. A small dish shows the line in about a minute.') +
        '<div class="lb-row"><div class="lb-l"><span class="hl-lab" id="hl-m-l">Baseline</span><div class="small muted hl-keep" id="hl-m-h"></div></div><div class="lb-c"><div class="seg hl-seg" role="group" aria-labelledby="hl-m-l" aria-describedby="hl-m-h" id="hl-m">' +
          METHODS.map(m => '<button type="button" data-act="hl-method" data-m="' + m[0] + '" aria-pressed="' + (O.method === m[0]) + '" title="' + esc(m[1]) + '">' + esc(m[3]) + '</button>').join('') + '</div></div></div>' +
        field('hl-gain', 'Gain', '<input type="number" id="hl-gain" min="0" max="49.6" step="0.1" inputmode="decimal" value="' + fmt(O.gain, 1) + '" aria-describedby="hl-gain-h"> <span class="muted small">dB</span>', 'With an LNA in front, 30 to 40 dB is usual. Too high and the noise floor flattens.') +
        '<div class="lb-row"><div class="lb-l"><span class="hl-lab" id="hl-pt-l">Pointing</span><div class="small muted hl-keep" id="hl-pt">Azimuth from north, elevation above the horizon.</div></div><div class="lb-c hl-pt">' +
          '<span class="hl-f"><label for="hl-az">Azimuth</label><span class="hl-u"><input type="number" id="hl-az" min="0" max="360" step="1" inputmode="decimal" value="' + fmt(O.az, 0) + '" aria-describedby="hl-pt"><span class="muted small" aria-hidden="true">°</span></span></span>' +
          '<span class="hl-f"><label for="hl-el">Elevation</label><span class="hl-u"><input type="number" id="hl-el" min="0" max="90" step="1" inputmode="decimal" value="' + fmt(O.el, 0) + '" aria-describedby="hl-pt"><span class="muted small" aria-hidden="true">°</span></span></span></div></div>' +
        '<div class="row tight hl-go"><button type="button" class="btn primary" data-act="hl-go" id="hl-go">Start observation</button><button type="button" class="btn" data-act="hl-ref" id="hl-refb">Take reference</button></div>' +
        '<progress id="hl-prog" class="hl-prog" max="100" value="0" aria-labelledby="hl-st"></progress><p class="hl-st small" id="hl-st" role="status"></p>' +
      '</div>' +
      '<div class="hl-plot">' +
        '<canvas class="lp-cv hl-cv" id="hl-cv" role="img" aria-label="Hydrogen line: strength against velocity"></canvas>' +
        '<div class="hl-under"><span class="small muted hl-hover" id="hl-hover" aria-hidden="true"></span>' +
          '<label class="check small"><input type="checkbox" id="hl-cmp"' + (O.cmp ? ' checked' : '') + '><span>Compare with the previous one</span></label>' +
          '<label class="field small hl-sm" for="hl-sm">Smoothing <select id="hl-sm">' + opts(SMOOTH, O.sm) + '</select></label></div>' +
        '<div class="lb-meas" id="hl-res"></div>' +
        '<div class="row tight"><button type="button" class="btn small" data-act="hl-png">Save picture</button><button type="button" class="btn small" data-act="hl-csv">Save CSV</button></div>' +
      '</div>' +
    '</div>', 'hl-main') +
    card('Where the Milky Way is now', 'The plane of the galaxy (galactic latitude 0) at your location right now. Most hydrogen lies along it; aim anywhere on it above the horizon.',
      '<div id="hl-sky" class="hl-sky"></div>') +
    card('What you need', 'The stock antenna that comes with a dongle will show nothing here: the line is far too faint.',
      '<ul class="hl-need small">' +
        '<li><b>An antenna that looks at one patch of sky.</b> A horn made from a box and foil, or a dish of 60 cm or more, with a 21 cm feed.</li>' +
        '<li><b>A hydrogen-line LNA with a filter</b> right at the antenna. It amplifies the faint signal before the cable loses it and keeps phone and TV signals out.</li>' +
        '<li><b>Power for the LNA.</b> Most take it up the cable from the dongle\'s bias tee (below). Only switch it on when the LNA is connected.</li>' +
        '<li><b>What to expect:</b> a hump a few percent high and 100 to 400 kHz wide near 1420.4 MHz, strongest along the Milky Way and changing shape as the galaxy turns past. Away from the Milky Way it almost disappears.</li></ul>' +
      tog('cfg', 'bias_t', 'Bias tee (4.5 V on antenna port)', 'Powers the LNA. Never enable it with a plain antenna that is DC-grounded.'));

  // ---------------------------------------------------------------- the data behind the plot
  // an observation from the server, or a stored one: velocity per point, the line in percent, and what was found
  const vel = r => { const n = r.line.length, out = new Float64Array(n); for (let i = 0; i < n; i++) { const f = r.f_lo + i * r.df; out[i] = C * (r.f0 - f) / r.f0 + (r.v_corr || 0); } return out; };
  const smooth = (a, k) => { if (k <= 1) return Array.from(a); const h = k >> 1, n = a.length, out = new Array(n); let s = 0, c = 0; for (let i = -h; i < n + h; i++) { if (i + h < n) { s += a[i + h]; c++; } if (i - h - 1 >= 0) { s -= a[i - h - 1]; c--; } if (i >= 0 && i < n) out[i] = s / c; } return out; };
  const keep = r => ({ t: r.t, f0: r.f0, f_lo: r.f_lo, df: r.df, v_corr: r.v_corr || 0, frame: r.frame, pointing: r.pointing, method: r.method, dur: r.elapsed, stats: r.stats, line: r.line, sig_db: r.sig_db, ref_db: r.ref_db });
  const shown = () => H.live && H.live.line ? H.live : H.cur;

  // ---------------------------------------------------------------- drawing
  const css = (el, n, d) => (getComputedStyle(el).getPropertyValue(n) || '').trim() || d;
  function draw(g, w, h, r, prev, k, cv, solid) {
    const ink = '#c9d6dc', dim = '#8ba3ad', grid = '#ffffff17', sig = css(cv, '--sig', '#ffb52e'), mark = css(cv, '--teal', '#7ee0ff');
    g.clearRect(0, 0, w, h);
    if (solid) { g.fillStyle = '#071318'; g.fillRect(0, 0, w, h); }
    const mono = '11px "Geist Mono", ui-monospace, monospace';
    g.font = mono; g.textBaseline = 'alphabetic';
    if (!r || !r.line) {
      g.fillStyle = dim; g.textAlign = 'center';
      g.fillText(H.running ? 'Averaging... the first picture comes in a second or two.' : 'No observation yet. Press Start observation.', w / 2, h / 2);
      return null;
    }
    const L = 46, R = 12, T = 24, B = 34, W = w - L - R, PH = h - T - B;
    const v = vel(r), y = smooth(r.line, k), pv = prev && prev.line ? vel(prev) : null, py = pv ? smooth(prev.line, k) : null;
    let vlo = Math.max(-260, Math.min(v[0], v[v.length - 1])), vhi = Math.min(260, Math.max(v[0], v[v.length - 1]));
    const inView = (arr, vv) => arr.filter((_, i) => vv[i] >= vlo && vv[i] <= vhi && i > 4 && i < arr.length - 5);
    const all = inView(y, v).concat(py ? inView(py, pv) : []).concat([0]);
    let lo = Math.min(...all), hi = Math.max(...all); const pad = Math.max(0.5, (hi - lo) * 0.12); lo -= pad; hi += pad;
    const X = vv => L + (vv - vlo) / (vhi - vlo) * W, Y = q => T + (hi - q) / (hi - lo) * PH;
    // grid: velocity every 50 km/s (frequency above it), percent at a tidy step
    g.lineWidth = 1; g.textAlign = 'center';
    const px50 = 50 / (vhi - vlo) * W, vEvery = px50 >= 40 ? 50 : 100, fEvery = px50 >= 70 ? 50 : px50 >= 35 ? 100 : 150;   // labels never overlap
    for (let vv = Math.ceil(vlo / 50) * 50; vv <= vhi; vv += 50) {
      const x = Math.round(X(vv)) + 0.5; g.strokeStyle = vv === 0 ? '#ffffff38' : grid; g.beginPath(); g.moveTo(x, T); g.lineTo(x, T + PH); g.stroke();
      g.fillStyle = dim;
      if (vv % vEvery === 0) g.fillText(sgn(vv, 0), x, T + PH + 14);
      const f = r.f0 * (1 - (vv - (r.v_corr || 0)) / C); if (vv % fEvery === 0 && x > L + 30) g.fillText((f / 1e6).toFixed(3), x, T - 8);
    }
    const st = Math.pow(10, Math.floor(Math.log10((hi - lo) / 4))), step = [1, 2, 5, 10].map(m => m * st).find(s => (hi - lo) / s <= 6) || st * 10;
    g.textAlign = 'right';
    for (let q = Math.ceil(lo / step) * step; q <= hi; q += step) { const yy = Math.round(Y(q)) + 0.5; g.strokeStyle = Math.abs(q) < step / 2 ? '#ffffff38' : grid; g.beginPath(); g.moveTo(L, yy); g.lineTo(L + W, yy); g.stroke(); g.fillStyle = dim; g.fillText(fmt(q, step < 1 ? 1 : 0), L - 6, yy + 4); }
    g.save(); g.translate(11, T + PH / 2); g.rotate(-Math.PI / 2); g.textAlign = 'center'; g.fillStyle = dim; g.fillText(g.measureText('% above background').width < PH - 8 ? '% above background' : '% above bg', 0, 0); g.restore();
    const xt = ['Velocity, km/s ' + (r.frame === 'lsr' ? '(relative to the local standard of rest)' : '(topocentric: add pointing and your location for LSR)'), 'Velocity, km/s ' + (r.frame === 'lsr' ? '(LSR)' : '(topocentric)')];
    g.textAlign = 'center'; g.fillText(g.measureText(xt[0]).width < W ? xt[0] : xt[1], L + W / 2, h - 4);
    g.textAlign = 'left'; g.fillText('MHz', 4, T - 8);
    // the rest frequency: where gas standing still relative to the antenna would show
    const vr = r.v_corr || 0;
    if (vr >= vlo && vr <= vhi) { const x = Math.round(X(vr)) + 0.5; g.save(); g.strokeStyle = mark; g.setLineDash([4, 4]); g.beginPath(); g.moveTo(x, T); g.lineTo(x, T + PH); g.stroke(); g.restore(); g.fillStyle = mark; g.textAlign = x > L + W - 120 ? 'right' : 'left'; g.fillText('rest 1420.406', x + (g.textAlign === 'right' ? -4 : 4), T + PH - 6); }
    const trace = (vv, yy, col, wd, dash) => { g.save(); g.strokeStyle = col; g.lineWidth = wd; if (dash) g.setLineDash(dash); g.beginPath(); let on = false; for (let i = 3; i < yy.length - 3; i++) { if (vv[i] < vlo || vv[i] > vhi) continue; const x = X(vv[i]), q = Y(yy[i]); on ? g.lineTo(x, q) : g.moveTo(x, q); on = true; } g.stroke(); g.restore(); };
    g.save(); g.beginPath(); g.rect(L, T, W, PH); g.clip();
    if (py) trace(pv, py, '#9fb6bfaa', 1.25, [5, 4]);
    if (k > 1) trace(v, r.line, sig + '40', 1);
    trace(v, y, sig, 1.75);
    const s = r.stats;
    if (s && s.detected && s.peak_v != null) { const x = X(s.peak_v), q = Y(s.peak); g.fillStyle = sig; g.beginPath(); g.arc(x, q, 3.5, 0, 7); g.fill(); g.fillStyle = ink; g.textAlign = x > L + W - 90 ? 'right' : 'left'; g.fillText(sgn(s.peak_v, 0) + ' km/s', x + (g.textAlign === 'right' ? -8 : 8), Math.max(T + 12, q - 6)); }
    g.restore();
    return { X, Y, L, W, T, PH, vlo, vhi, v, y };
  }
  let geo = null;
  function plot() {
    const cv = $('#hl-cv'); if (!cv) return; const c = RS.fit(cv); if (!c) return;
    const r = shown(), k = +O.sm || 1, cmp = O.cmp ? (H.live && H.live.line ? H.cur : H.prev) : null;
    geo = draw(c.g, c.w, c.h, r, cmp, k, cv, false);
    cv.setAttribute('aria-label', summary(r));
  }
  const summary = r => {
    if (!r || !r.line) return 'Hydrogen line plot: no observation yet.';
    const s = r.stats || {};
    return 'Hydrogen line plot. ' + (s.detected ? 'A hump ' + fmt(s.peak, 1) + ' percent high at ' + sgn(s.peak_v, 0) + ' km/s, about ' + fmt(s.fwhm, 0) + ' km/s wide.' : 'No clear hump above the noise.');
  };

  // ---------------------------------------------------------------- read-outs
  function readout() {
    const r = shown(), st = $('#hl-st'), pr = $('#hl-prog'), go = $('#hl-go'), rb = $('#hl-refb');
    if (go) { go.textContent = H.running ? 'Stop and keep' : 'Start observation'; go.classList.toggle('primary', !H.running); }
    if (rb) rb.disabled = H.running;
    const L = H.live;
    if (pr) pr.value = H.running && L ? Math.round((L.progress || 0) * 100) : (r && r.line ? 100 : 0);
    if (st) st.textContent = H.running && L ? (L.kind === 'ref' ? 'Taking the reference' : 'Averaging') + ': ' + RS.dur(L.elapsed || 0) + ' of ' + RS.dur(L.dur || 0) + (L.n_sig ? ', ' + (L.n_sig + (L.n_ref || 0)).toLocaleString() + ' spectra' : '') + '.'
      : H.running ? 'Starting the radio at 1420.4 MHz...' : r && r.line ? 'Finished ' + (r.t ? new Date(r.t * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : '') + ' after ' + RS.dur(r.dur || r.elapsed || 0) + '.' : 'Ready.';
    const res = $('#hl-res'); if (!res) return;
    if (!r || !r.line) { res.innerHTML = kv('Result', 'none yet') + kv('Reference', H.ref ? 'taken ' + RS.ago(H.ref.t) : 'none'); return; }
    const s = r.stats || {}, p = r.pointing;
    res.innerHTML = kv('Hydrogen', s.detected ? 'found' : H.running ? 'not yet' : 'not seen') +
      kv('Height', s.peak != null ? fmt(s.peak, 1) + ' %' : '-') + kv('Centre velocity', s.peak_v != null ? sgn(s.peak_v, 1) + ' km/s' : '-') +
      kv('Width (half height)', s.fwhm != null ? fmt(s.fwhm, 0) + ' km/s' : '-') + kv('Signal to noise', s.snr != null ? fmt(s.snr, 1) : '-') +
      kv('Galactic l, b', p ? fmt(p.l, 1) + '°, ' + fmt(p.b, 1) + '°' : 'unknown') + kv('Velocity frame', r.frame === 'lsr' ? 'LSR (' + sgn(r.v_corr, 1) + ' km/s applied)' : 'topocentric') +
      kv('Baseline', (METHODS.find(m => m[0] === r.method) || ['', 'None'])[1]) + kv('Reference', H.ref ? 'taken ' + RS.ago(H.ref.t) : 'none');
  }
  // what the pointing means: the galactic position, and whether the line will be strong there
  const where = RS.deb(() => {
    const az = parseFloat($('#hl-az') && $('#hl-az').value), el = parseFloat($('#hl-el') && $('#hl-el').value);
    RS.api('hline/sky' + (isFinite(az) && isFinite(el) ? '?az=' + encodeURIComponent(az) + '&el=' + encodeURIComponent(el) : '')).then(d => { H.sky = d; if (d.ref) H.ref = d.ref; skyFill(); readout(); }).catch(() => { });
  }, 250);
  function skyFill() {
    const d = H.sky, pt = $('#hl-pt'), box = $('#hl-sky'); if (!d) return;
    if (pt) {
      const p = d.pointing;
      pt.textContent = !d.located ? 'Set your location in Settings to see where this points and to get velocities relative to the galaxy.'
        : !p ? 'Azimuth from north, elevation above the horizon.'
          : 'That is galactic l ' + fmt(p.l, 1) + '°, b ' + sgn(p.b, 1) + '°. ' + (Math.abs(p.b) < 10 ? 'On the Milky Way: a good place for the line.' : Math.abs(p.b) > 40 ? 'Far from the Milky Way: little hydrogen, a good spot for a cold-sky reference.' : 'Near the Milky Way: a weaker line.');
    }
    if (box) {
      const NOTE = { 0: 'galactic centre', 30: 'inner arms, wide', 60: 'two or three peaks', 90: 'Cygnus', 180: 'anticentre, narrow', 270: 'Vela', 300: 'inner arms, south' };
      box.innerHTML = !d.located ? '<p class="small muted">Set your location in Settings to see this.</p>' :
        '<table class="tbl small hl-tbl"><thead><tr><th scope="col">Galactic l</th><th scope="col">Azimuth</th><th scope="col">Elevation</th><th scope="col"><span class="sr-only">Use</span></th></tr></thead><tbody>' +
        d.plane.map(q => '<tr' + (q.el < 5 ? ' class="hl-down"' : '') + '><td>' + esc(String(q.l)) + '°' + (NOTE[q.l] ? ' <span class="muted">' + esc(NOTE[q.l]) + '</span>' : '') + '</td><td>' + esc(fmt(q.az, 0)) + '°</td><td>' + esc(fmt(q.el, 0)) + '°</td><td>' +
          (q.el >= 5 ? '<button type="button" class="btn small ghost" data-act="hl-aim" data-az="' + esc(fmt(q.az, 0)) + '" data-el="' + esc(fmt(q.el, 0)) + '" aria-label="Point at galactic longitude ' + esc(String(q.l)) + '">Use</button>' : '<span class="muted">below</span>') + '</td></tr>').join('') + '</tbody></table>';
    }
  }

  // ---------------------------------------------------------------- actions
  const num = (id, lo, hi, d) => { const v = parseFloat(($('#' + id) || {}).value); return isFinite(v) ? Math.min(hi, Math.max(lo, v)) : d; };
  const readOpts = () => { O.dur = +($('#hl-dur') || {}).value || O.dur; O.gain = num('hl-gain', 0, 49.6, O.gain); O.az = num('hl-az', 0, 360, O.az); O.el = num('hl-el', 0, 90, O.el); save(); };
  const start = kind => {
    readOpts();
    if (kind !== 'ref' && O.method === 'ref' && !H.ref) { RS.toast('Take a reference first: point the antenna well away from the Milky Way and press Take reference.', 'bad'); return; }
    H.running = true; H.t0 = Date.now(); H.live = { kind: kind || 'measure', progress: 0, elapsed: 0, dur: O.dur };
    if (kind !== 'ref') { H.prev = H.cur; RS.store.set('hl_prev', H.prev); }
    RS.send({ cmd: 'job', name: 'hline', params: { kind: kind || 'measure', dur: O.dur, method: O.method, gain: O.gain, az: O.az, el: O.el } });
    readout(); plot();
  };
  RS.act['hl-go'] = () => { if (H.running) RS.send({ cmd: 'hline_stop' }); else start(); };
  RS.act['hl-ref'] = () => { if (!H.running) start('ref'); };
  RS.act['hl-method'] = b => { O.method = b.dataset.m; save(); RS.$$('#hl-m button').forEach(x => x.setAttribute('aria-pressed', x === b)); methodHelp(); };
  RS.act['hl-aim'] = b => { $('#hl-az').value = b.dataset.az; $('#hl-el').value = b.dataset.el; readOpts(); where(); RS.toast('Pointing set to azimuth ' + b.dataset.az + '°, elevation ' + b.dataset.el + '°. Aim the antenna there.'); };
  const methodHelp = () => { const h = $('#hl-m-h'), m = METHODS.find(x => x[0] === O.method); if (h && m) h.textContent = m[2]; };
  const stamp = () => new Date().toISOString().slice(0, 19).replace(/[:T]/g, '-');
  const download = (blob, name) => { const a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = name; document.body.appendChild(a); a.click(); setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 500); };
  RS.act['hl-png'] = () => {
    const r = shown(); if (!r || !r.line) { RS.toast('Nothing to save yet.', 'bad'); return; }
    const c = document.createElement('canvas'), w = 1200, h = 600; c.width = w; c.height = h; const g = c.getContext('2d');
    draw(g, w, h - 28, r, O.cmp ? (H.live && H.live.line ? H.cur : H.prev) : null, +O.sm || 1, $('#hl-cv') || document.documentElement, true);
    g.fillStyle = '#071318'; g.fillRect(0, h - 28, w, 28); g.fillStyle = '#9fb6bf'; g.font = '13px ui-monospace, monospace'; g.textAlign = 'left';
    const p = r.pointing, s = r.stats || {};
    g.fillText('Hydrogen line, ' + new Date((r.t || Date.now() / 1000) * 1000).toISOString().slice(0, 16).replace('T', ' ') + ' UTC, ' + RS.dur(r.dur || r.elapsed || 0) + (p ? ', az ' + fmt(p.az, 0) + ' el ' + fmt(p.el, 0) + ', l ' + fmt(p.l, 1) + ' b ' + fmt(p.b, 1) : '') + (s.detected ? ', peak ' + sgn(s.peak_v, 1) + ' km/s' : ''), 12, h - 10);
    c.toBlob(b => b && download(b, 'hydrogen-line-' + stamp() + '.png'), 'image/png');
  };
  RS.act['hl-csv'] = () => {
    const r = shown(); if (!r || !r.line) { RS.toast('Nothing to save yet.', 'bad'); return; }
    const v = vel(r), p = r.pointing, pv = H.prev && H.prev.line && H.prev.line.length === r.line.length ? H.prev.line : null;
    const head = '# hydrogen line ' + new Date((r.t || 0) * 1000).toISOString() + ' frame=' + r.frame + ' v_corr_kms=' + fmt(r.v_corr || 0, 3) + (p ? ' az=' + p.az + ' el=' + p.el + ' l=' + p.l + ' b=' + p.b : '') + ' baseline=' + r.method + '\n';
    download(new Blob([head + 'velocity_kms,frequency_hz,line_percent,signal_db,reference_db' + (pv ? ',previous_line_percent' : '') + '\n' + r.line.map((y, i) => [v[i].toFixed(2), (r.f_lo + i * r.df).toFixed(0), y.toFixed(3), r.sig_db ? r.sig_db[i].toFixed(3) : '', r.ref_db ? r.ref_db[i].toFixed(3) : ''].concat(pv ? [pv[i].toFixed(3)] : []).join(',')).join('\n') + '\n'], { type: 'text/csv' }), 'hydrogen-line-' + stamp() + '.csv');
  };

  // ---------------------------------------------------------------- live updates from the server
  RS.on('hline', m => {
    if (m.state === 'starting' || m.state === 'running') { H.running = true; H.live = m.line ? m : Object.assign(H.live || {}, m); }
    else if (m.state === 'done') {
      H.running = false; H.live = null;
      if (m.kind === 'ref') RS.toast('Reference taken. Point the antenna at the Milky Way and start an observation with the cold-sky baseline.');
      else if (m.line) { H.cur = keep(m); RS.store.set('hl_last', H.cur); }
    } else if (m.state === 'cancelled') { H.running = false; H.live = null; }
    if (Lab.shown('hl-cv')) { readout(); plot(); }
  });
  RS.on('hline_ref', m => { H.ref = m.ref; readout(); });
  // the server's state is the truth (another browser may have started or ended an observation); a moment's grace after Start
  RS.on('state', st => {
    if (!st || !st.job || Date.now() - (H.t0 || 0) < 3000) return;
    if (H.running && st.job !== 'hline') { H.running = false; H.live = null; readout(); plot(); } else if (!H.running && st.job === 'hline') { H.running = true; readout(); }
  });

  RS.on('labpane', p => {
    if (p !== 'hline') return;
    const root = $('#hl-main'); if (!root) return;
    methodHelp(); readout(); plot(); where();
    if (!root._b) {
      root._b = true;
      root.addEventListener('change', e => { const id = e.target.id; if (id === 'hl-cmp') { O.cmp = e.target.checked; save(); plot(); } else if (id === 'hl-sm') { O.sm = +e.target.value; save(); plot(); } else if (/^hl-(dur|gain|az|el)$/.test(id)) { readOpts(); if (id === 'hl-az' || id === 'hl-el') where(); } });
      root.addEventListener('input', e => { if (e.target.id === 'hl-az' || e.target.id === 'hl-el') where(); });
      const cv = $('#hl-cv'), hov = $('#hl-hover');
      cv.addEventListener('pointermove', e => {
        if (!geo) return; const b = cv.getBoundingClientRect(), x = e.clientX - b.left; if (x < geo.L || x > geo.L + geo.W) { hov.textContent = ''; return; }
        const vv = geo.vlo + (x - geo.L) / geo.W * (geo.vhi - geo.vlo), r = shown(); let i = 0, best = 1e9; for (let j = 0; j < geo.v.length; j++) { const d = Math.abs(geo.v[j] - vv); if (d < best) { best = d; i = j; } }
        hov.textContent = sgn(geo.v[i], 1) + ' km/s · ' + ((r.f_lo + i * r.df) / 1e6).toFixed(4) + ' MHz · ' + fmt(geo.y[i], 2) + ' %';
      });
      cv.addEventListener('pointerleave', () => { hov.textContent = ''; });
      new ResizeObserver(RS.deb(() => { if (Lab.shown('hl-cv')) plot(); }, 60)).observe(cv);
    }
  });
  setInterval(() => { if (Lab.shown('hl-sky')) where(); }, 60000);    // the sky turns: refresh where the Milky Way is
})();
