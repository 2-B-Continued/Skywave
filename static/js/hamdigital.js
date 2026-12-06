/* Skywave - Ham digital, the third kind on the Messages page: FT8 and WSPR decodes from the amateur bands, live, with
   the stations heard and where they are. H.MODES lists the modes (each one's dl_msg kind is its id), each band lists
   its dial frequency per mode, and the heard list reads the fields every mode shares (t, snr, call, grid). FT8 rows
   are messages; WSPR rows are beacon reports (call, grid, power, drift, distance). */
(function () {
  'use strict';
  const RS = window.RS, $ = RS.$, esc = RS.esc;
  const Ms = RS.pages.messages;
  const H = Ms.ham = {};
  // slot: seconds per transmit period; digits: how the dial frequency is written
  H.MODES = [{ id: 'ft8', name: 'FT8', ready: true, slot: 15, digits: 3 }, { id: 'wspr', name: 'WSPR', ready: true, slot: 120, digits: 4 }];
  // band, dial frequency in MHz per mode (a band without a mode's dial is not offered for that mode)
  H.BANDS = [['2200m', { wspr: 0.136 }], ['630m', { wspr: 0.4742 }],
    ['160m', { ft8: 1.840, wspr: 1.8366 }], ['80m', { ft8: 3.573, wspr: 3.5686 }], ['60m', { ft8: 5.357, wspr: 5.2872 }],
    ['40m', { ft8: 7.074, wspr: 7.0386 }], ['30m', { ft8: 10.136, wspr: 10.1387 }], ['20m', { ft8: 14.074, wspr: 14.0956 }],
    ['17m', { ft8: 18.100, wspr: 18.1046 }], ['15m', { ft8: 21.074, wspr: 21.0946 }], ['12m', { ft8: 24.915, wspr: 24.9246 }],
    ['10m', { ft8: 28.074, wspr: 28.1246 }], ['6m', { ft8: 50.313, wspr: 50.293 }], ['2m', { ft8: 144.174, wspr: 144.489 }]];
  H.mode = RS.store.get('ham_mode', 'ft8') === 'wspr' ? 'wspr' : 'ft8';
  const bandKey = m => m === 'ft8' ? 'ham_band' : 'ham_band_' + m;
  H.band = RS.store.get(bandKey(H.mode), '20m');
  H.cqOnly = false;
  H.heard = new Map();          // mode:call -> { call, grid, snr, t, n, text, dbm, km }
  const M = () => H.MODES.find(m => m.id === H.mode);
  const dial = (b, m) => { const e = H.BANDS.find(x => x[0] === b); return e ? e[1][m || H.mode] : undefined; };
  const dialTxt = (b, m) => { const d = dial(b, m); return d == null ? '' : d.toFixed(H.MODES.find(x => x.id === (m || H.mode)).digits); };
  const isHF = b => (dial(b) || 99) < 24;
  if (dial(H.band) == null) H.band = '20m';        // a saved band this mode has no dial frequency for
  const label = b => b.replace(/m$/, ' m');
  const utc = t => Number.isFinite(+t) ? new Date(t * 1000).toISOString().slice(11, H.mode === 'wspr' ? 16 : 19) : '';
  const sgn = v => (v > 0 ? '+' : v < 0 ? '−' : '') + Math.abs(v);
  const secs = v => { const r = Math.round((+v || 0) * 10) / 10; return (r < 0 ? '−' : '') + Math.abs(r).toFixed(1); };
  const ago = t => { const s = Math.max(0, Date.now() / 1000 - t); return s < 90 ? 'just now' : s < 3600 ? Math.round(s / 60) + ' min ago' : Math.round(s / 3600) + ' h ago'; };
  const clock = s => s >= 60 ? Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0') : s + ' s';
  const watts = dbm => { const w = Math.pow(10, (dbm - 30) / 10); return w >= 1 ? (w < 10 ? w.toFixed(1).replace(/\.0$/, '') : Math.round(w)) + ' W' : (w * 1000 < 10 ? (w * 1000).toFixed(1).replace(/\.0$/, '') : Math.round(w * 1000)) + ' mW'; };
  // the centre of a 4-character Maidenhead grid square
  const gridLL = g => {
    if (!/^[A-R]{2}\d{2}/.test(g || '')) return null;
    return { lon: (g.charCodeAt(0) - 65) * 20 - 180 + (+g[2]) * 2 + 1, lat: (g.charCodeAt(1) - 65) * 10 - 90 + (+g[3]) + 0.5 };
  };
  const kmTo = h => {
    if (h.km != null) return +h.km;
    const p = gridLL(h.grid), c = RS.cfg || {};
    if (!p || !RS.dist || c.lat == null || (!c.lat && !c.lon)) return null;
    return RS.dist(c.lat, c.lon, p.lat, p.lon).km;
  };
  const far = h => { const k = kmTo(h); return k == null || !RS.fmtDist ? '' : RS.fmtDist(k); };
  const distNum = h => { const k = kmTo(h); if (k == null) return ''; const v = RS.imperial && RS.imperial() ? k * 0.621371 : k; return String(Math.round(v)); };
  const distUnit = () => RS.imperial && RS.imperial() ? 'mi' : 'km';
  const mine = m => m.kind === H.mode;
  H.tracking = () => RS.st.tap === H.mode;

  const HELP = {
    ft8: `<summary>New to FT8? How to read this</summary>
      <div class="hd-help-body">
        <p>FT8 is a digital mode hams use for weak-signal contacts; each line is one transmission. Stations take turns in fixed 15-second slots that start on the quarter minute, so new lines arrive in batches four times a minute.</p>
        <dl class="hd-keys">
          <dt>UTC</dt><dd>When the slot started, in world time.</dd>
          <dt>dB</dt><dd>How far the signal stood above the noise. FT8 still works around −20; +5 or more is loud.</dd>
          <dt>DT</dt><dd>How early or late the signal started, in seconds. Large numbers usually mean the sender's clock is off.</dd>
          <dt>Hz</dt><dd>Where it sits in the 3 kHz above the dial frequency. Many stations share one dial frequency this way.</dd>
        </dl>
        <p>Reading a contact: <span class="mono">CQ K1ABC FN42</span> is K1ABC calling anyone, from grid square FN42. <span class="mono">K1ABC W9XYZ EN37</span> is W9XYZ answering. Then come signal reports (<span class="mono">−11</span>, <span class="mono">R−09</span>: "received, and you are −9 dB") and the goodbye (<span class="mono">RR73</span>, <span class="mono">73</span>). A grid square is a block about 100 by 200 km; the Heard list turns it into a distance from you.</p>
        <p>A callsign in angle brackets, like <span class="mono">&lt;PJ4/K1ABC&gt;</span>, was sent as a short code and matched to a call heard earlier; <span class="mono">&lt;...&gt;</span> means it has not been heard in full yet.</p>
        <p>Listening needs no licence. Sending does: Skywave only receives.</p>
      </div>`,
    wspr: `<summary>New to WSPR? How to read this</summary>
      <div class="hd-help-body">
        <p>WSPR stations are low-power beacons; each line says who was heard, where they are and how strong. A beacon sends for almost two minutes, starting just after each even minute, so new lines arrive once every two minutes, a few seconds after the slot ends. Many beacons send on a fraction of a watt and still cross oceans.</p>
        <dl class="hd-keys">
          <dt>UTC</dt><dd>When the two-minute slot started, in world time.</dd>
          <dt>dB</dt><dd>How far the signal stood above the noise. WSPR still works around −28; −10 or more is loud.</dd>
          <dt>DT</dt><dd>How early or late the beacon started, in seconds. Large numbers usually mean its clock is off.</dd>
          <dt>Hz</dt><dd>Where it sits above the dial frequency. All beacons share a strip 200 Hz wide around 1500 Hz.</dd>
          <dt>Drift</dt><dd>How far the beacon's frequency wandered during the transmission, in Hz. Small home-built beacons drift most.</dd>
          <dt>Grid</dt><dd>The beacon's grid square, a block about 100 by 200 km (or 4 by 5 km with six characters). The distance is from you to its centre.</dd>
          <dt>Power</dt><dd>What the beacon says it transmits, in dBm: 30 is 1 W, 23 is 200 mW, 37 is 5 W.</dd>
        </dl>
        <p>A call in angle brackets, like <span class="mono">&lt;PJ4/K1ABC&gt;</span>, was sent as a short code alongside a six-character grid and matched to the same call heard in full earlier; <span class="mono">&lt;...&gt;</span> means it has not been heard in full yet.</p>
        <p>Listening needs no licence. Sending does: Skywave only receives.</p>
      </div>`
  };
  const HEAD = {
    ft8: [['UTC', 'hd-utc'], ['dB', 'num'], ['DT', 'num'], ['Hz', 'num'], ['Message', '']],
    wspr: [['UTC', 'hd-utc'], ['dB', 'num'], ['DT', 'num'], ['Hz', 'num'], ['Drift', 'num'], ['Call', ''], ['Grid', ''], ['Power', 'num'], ['', 'num hd-km']]
  };

  H.mount = el => {
    el.innerHTML = `
    <div class="card hd-bar">
      <div class="hd-ctl">
        <div class="seg hd-mode" id="hd-mode" role="group" aria-label="Digital mode">${H.MODES.map(m => '<button type="button" data-m="' + m.id + '" aria-pressed="' + (m.id === H.mode) + '"' + (m.ready ? '' : ' disabled') + '>' + m.name + '</button>').join('')}</div>
        <label class="field hd-band">Band<select id="hd-band"></select></label>
        <button class="btn primary" data-act="hd-go" type="button" id="hd-go">Start listening</button>
      </div>
      <div class="hd-clock">
        <div class="hd-cycle" aria-hidden="true"><i id="hd-bar"></i></div>
        <div class="hd-status small" id="hd-status" role="status">Not listening.</div>
      </div>
    </div>
    <div class="banner warn hide" id="hd-hf"><div class="txt" id="hd-hf-t"></div></div>
    <div class="hd-grid">
      <div class="card hd-dec">
        <div class="card-head"><div><h3 id="hd-cap">Decodes</h3><div class="sub" id="hd-sub">Each line is one transmission. Newest at the top.</div></div>
          <div class="ms-tools" id="hd-tools"><label class="check"><input type="checkbox" id="hd-cq"><span>CQ calls only</span></label></div></div>
        <div class="hd-wrap" tabindex="0" role="region" aria-labelledby="hd-cap">
          <table class="tbl hd-tbl"><thead><tr id="hd-head"></tr></thead><tbody id="hd-rows"></tbody></table>
        </div>
        <div class="empty" id="hd-empty"><strong>Nothing yet</strong><span id="hd-empty-t"></span></div>
      </div>
      <div class="card hd-heard">
        <h3>Heard</h3><div class="sub" id="hd-heard-sub">Stations that sent their callsign, latest first.</div>
        <ol class="hd-calls" id="hd-calls"></ol>
        <div class="empty" id="hd-calls-empty"><span>Callsigns show up here as they are decoded.</span></div>
      </div>
    </div>
    <details class="card hd-help" id="hd-help"></details>`;
    $('#hd-mode').onclick = e => { const b = e.target.closest('button'); if (!b || b.disabled || b.dataset.m === H.mode) return; H.setMode(b.dataset.m); };
    $('#hd-band').onchange = e => {
      if (e.target.value === H.band) return;
      H.band = e.target.value; RS.store.set(bandKey(H.mode), H.band); H.update();
      if (H.tracking()) RS.send({ cmd: 'tap', name: H.mode, freq: H.band });
    };
    $('#hd-cq').onchange = e => { H.cqOnly = e.target.checked; H.render(); };
    H.shape();
  };

  // build the parts that differ per mode: band list, table head, help, CQ filter
  H.shape = () => {
    const sel = $('#hd-band'); if (!sel) return;
    if (sel._m === H.mode) return; sel._m = H.mode;
    sel.innerHTML = H.BANDS.filter(b => b[1][H.mode] != null).map(b => '<option value="' + b[0] + '">' + label(b[0]) + ' · ' + dialTxt(b[0]) + ' MHz</option>').join('');
    sel.value = H.band;
    $('#hd-head').innerHTML = HEAD[H.mode].map(c => '<th scope="col"' + (c[1] ? ' class="' + c[1] + '"' : '') + '>' + (c[1].includes('hd-km') ? distUnit() : c[0]) + '</th>').join('');
    $('.hd-tbl').classList.toggle('wspr', H.mode === 'wspr');
    $('#hd-help').innerHTML = HELP[H.mode];
    $('#hd-tools').classList.toggle('hide', H.mode !== 'ft8');
  };

  H.setMode = m => {
    const was = H.tracking();
    H.mode = m; RS.store.set('ham_mode', m);
    H.band = RS.store.get(bandKey(m), '20m');
    if (dial(H.band) == null) H.band = '20m';
    H.seen = null; Ms.tap = {};
    H.update();
    if (was || (RS.st.tap === 'ft8' || RS.st.tap === 'wspr')) { Ms.stopped = false; RS.send({ cmd: 'tap', name: m, freq: H.band }); }
  };

  H.go = () => {
    if (H.tracking()) { Ms.stopped = true; RS.send({ cmd: 'tap' }); return; }
    Ms.stopped = false; RS.send({ cmd: 'tap', name: H.mode, freq: H.band });
  };
  RS.act['hd-go'] = () => H.go();

  H.update = () => {
    if (!$('#hd-go')) return;
    const on = H.tracking(), t = Ms.tap || {};
    if (on && t.band && t.name === H.mode && t.band !== H.seen && dial(t.band) != null) { H.seen = t.band; H.band = t.band; }     // follow the band the server reports, once per change
    RS.$$('#hd-mode button').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.m === H.mode)));
    H.shape();
    $('#hd-go').textContent = on ? 'Stop' : 'Start listening';
    if ($('#hd-band').value !== H.band) $('#hd-band').value = H.band;
    const hf = isHF(H.band);
    $('#hd-hf').classList.toggle('hide', !hf);
    if (hf) {
      $('#hd-hf-t').innerHTML = '<strong>' + esc(label(H.band)) + ' is ' + (dial(H.band) < 1 ? 'a long-wave or medium-wave band' : 'a shortwave band') + '</strong>' + (t.sim ? 'The simulator plays it anyway. ' : '') +
        'Below 24 MHz most dongles need direct sampling (Settings, HF reception' + (RS.cfg.hf_mode === 'off' ? ', now off' : '') + ') or an upconverter; an RTL-SDR Blog V4 tunes it directly. A long outdoor wire helps a lot.';
    }
    H.tick(); H.render();
  };

  // the slot clock: a bar that fills over each slot (15 s for FT8, two minutes for WSPR), and a line on what happened last
  H.tick = () => {
    const bar = $('#hd-bar'); if (!bar) return;
    const per = M().slot, now = Date.now() / 1000, into = now % per, on = H.tracking(), t = Ms.tap || {};
    bar.style.transform = 'scaleX(' + (on ? (into / per).toFixed(4) : 0) + ')';
    bar.parentNode.classList.toggle('on', on);
    let s;
    if (!on) s = Ms.stopped ? 'Listening is stopped.' : 'Not listening.';
    else {
      const last = t.last, nxt = Math.ceil(per - into);
      s = 'Listening on ' + label(t.band || H.band) + ', dial ' + (t.dial ? (t.dial / 1e6).toFixed(M().digits) : dialTxt(H.band)) + ' MHz USB. ';
      s += last ? 'Slot ' + utc(last.t) + ': ' + (last.n ? last.n + ' decode' + (last.n === 1 ? '' : 's') : 'nothing decoded') + '. ' :
        H.mode === 'wspr' ? 'First results a few seconds after the first full two-minute slot. ' : 'First results after the next full slot. ';
      s += 'Next slot in ' + clock(nxt) + '.';
    }
    const st = $('#hd-status');
    if (st._s !== s) { st._s = s; st.textContent = s; }
  };

  H.learn = m => {
    if (!m.call) return;
    const key = m.kind + ':' + m.call;
    const h = H.heard.get(key) || { call: m.call, kind: m.kind, n: 0, t: 0 };
    h.n += 1;
    if (m.t >= h.t) { h.t = m.t; h.snr = m.snr; h.text = m.text; h.band = m.band; if (m.dbm != null) h.dbm = m.dbm; }
    if (m.grid) { h.grid = m.grid; h.km = m.km; }
    H.heard.set(key, h);
  };
  H.rebuild = () => { H.heard.clear(); Ms.list.slice().reverse().filter(m => m.kind === 'ft8' || m.kind === 'wspr').forEach(H.learn); };
  H.add = m => { if (m.kind === 'ft8' || m.kind === 'wspr') H.learn(m); };

  // a message with the calls and grid marked up; everything is escaped first
  const msgHtml = m => {
    const words = String(m.text || '').split(' ');
    return words.map(w => {
      const e = esc(w);
      if (m.cq && (w === 'CQ')) return '<b class="hd-cqw">CQ</b>';
      if (m.call && (w === m.call || w === '<' + m.call + '>')) return '<b>' + e + '</b>';
      if (m.grid && w === m.grid) return '<span class="hd-grid-sq">' + e + '</span>';
      return e;
    }).join(' ');
  };
  const wsprCall = m => { const w = String(m.text || '').split(' ')[0]; return esc(w); };
  const rowFt8 = m => '<td class="hd-utc">' + utc(m.t) + '</td><td class="num">' + sgn(m.snr) + '</td><td class="num">' + secs(m.dt) + '</td><td class="num">' + Math.round(m.freq) + '</td><td class="hd-msg">' + msgHtml(m) + '</td>';
  const rowWspr = m => '<td class="hd-utc">' + utc(m.t) + '</td><td class="num hd-db">' + sgn(m.snr) + '</td><td class="num hd-dt">' + secs(m.dt) + '</td><td class="num hd-hz">' + Math.round(m.freq) + '</td>' +
    '<td class="num hd-dr">' + sgn(Math.round(+m.drift || 0)) + '</td><th scope="row" class="hd-wcall">' + wsprCall(m) + '</th><td class="hd-wgrid">' + (m.grid ? '<span class="hd-grid-sq">' + esc(m.grid) + '</span>' : '<span class="muted">no grid</span>') + '</td>' +
    '<td class="num hd-pw" title="' + esc(watts(+m.dbm)) + '">' + esc(m.dbm) + '<span class="hd-unit"> dBm</span></td><td class="num hd-km">' + (distNum(m) ? distNum(m) + '<span class="hd-ku"> ' + distUnit() + '</span>' : '') + '</td>';

  H.render = flash => {
    const rows = $('#hd-rows'); if (!rows) return;
    const wspr = H.mode === 'wspr';
    const L = Ms.list.filter(m => mine(m) && (wspr || !H.cqOnly || m.cq) && (!Ms.q || String(m.text).toLowerCase().includes(Ms.q))).slice(0, 300);
    const newest = L.length ? L[0].t : 0;
    let prev = null;
    rows.innerHTML = L.map(m => {
      const split = prev !== null && m.t !== prev; prev = m.t;
      const cls = [!wspr && m.cq ? 'cq' : '', m.hit && m.hit.length ? 'hit' : '', split ? 'split' : '', flash && m.t === newest ? 'fresh' : ''].filter(Boolean).join(' ');
      return '<tr' + (cls ? ' class="' + cls + '"' : '') + '>' + (wspr ? rowWspr(m) : rowFt8(m)) + '</tr>';
    }).join('');
    const on = H.tracking();
    $('#hd-empty').classList.toggle('hide', L.length > 0);
    $('#hd-empty-t').textContent = !on ? 'Pick a band and press Start listening.' : !wspr && H.cqOnly && Ms.list.some(mine) ? 'No CQ calls yet. Untick CQ calls only to see everything.' :
      wspr ? 'Listening. Beacon reports arrive once every two minutes, a few seconds after each even minute.' : 'Listening. Decodes arrive in batches a few seconds after each quarter minute.';
    const n = Ms.list.filter(mine).length, unit = wspr ? 'report' : 'decode';
    $('#hd-sub').textContent = (n ? n + ' ' + unit + (n === 1 ? '' : 's') + '. ' : '') + (wspr ? 'Each line is one beacon heard in one slot, newest at the top.' : 'Each line is one transmission, newest at the top.');
    const calls = [...H.heard.values()].filter(h => h.kind === H.mode).sort((a, b) => b.t - a.t || b.snr - a.snr).slice(0, 60);
    $('#hd-calls').innerHTML = calls.map(h => {
      const d = far(h);
      return '<li><span class="hd-call">' + esc(h.call) + '</span><span class="hd-where">' + (h.grid ? esc(h.grid) + (d ? ' · ' + esc(d) : '') : '<span class="muted">no grid yet</span>') + '</span>' +
        '<span class="hd-meta">' + sgn(h.snr) + ' dB' + (h.dbm != null ? ' · ' + esc(watts(+h.dbm)) : '') + ' · ' + ago(h.t) + (h.n > 1 ? ' · ' + h.n + '×' : '') + '</span></li>';
    }).join('');
    $('#hd-calls-empty').classList.toggle('hide', calls.length > 0);
    $('#hd-heard-sub').textContent = calls.length ? calls.length + ' station' + (calls.length === 1 ? '' : 's') + ', latest first.' : wspr ? 'Beacons heard, latest first.' : 'Stations that sent their callsign, latest first.';
  };

  setInterval(() => { if (RS.page === 'messages' && Ms.kind === 'ham' && document.visibilityState === 'visible') H.tick(); }, 1000);
})();
