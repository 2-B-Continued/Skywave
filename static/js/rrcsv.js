/* rrcsv.js - reads a scanner channel list exported as CSV (RadioReference conventional frequencies and similar
   exports from scanner programming tools) into scanner-list channels. Runs in the browser only; nothing is uploaded.
   Pure functions, so the same file also loads under Node for tests.

   - RFC 4180 fields: quotes, doubled quotes, line breaks inside quotes; CRLF, LF or CR line ends; a leading BOM.
   - Delimiter: comma, semicolon or tab, whichever splits the first lines most consistently.
   - The header row is found by name (case and punctuation ignored) within the first 20 rows. Without one, the first
     column whose values read as frequencies is used.
   - Digital and encrypted channels are skipped and listed with the reason: the scanner only plays analogue speech. */
(function () {
  'use strict';
  const LIMITS = { bytes: 2 * 1024 * 1024, rows: 20000, fmin: 24e6, fmax: 1766e6, name: 40, channels: 20000 };
  const DIGITAL = 'digital/encrypted, not supported';

  // header names, compared after lower-casing and dropping everything but letters and digits; earlier entries win
  const COLS = {
    freq: ['frequencyoutput', 'outputfrequency', 'outputfreq', 'freqoutput', 'frequency', 'frequencymhz', 'freqmhz', 'freq',
      'rxfrequency', 'rxfreq', 'receivefrequency', 'downlink', 'output', 'mhz'],
    name: ['alphatag', 'alpha', 'name', 'channelname', 'chname', 'label', 'displayname'],
    desc: ['description', 'desc', 'comment', 'comments', 'notes', 'note'],
    mode: ['mode', 'modulation', 'emission'],
    enc: ['encrypted', 'encryption', 'enc', 'encrypt'],
    tone: ['tone', 'pltone', 'ctcss', 'dcs', 'ctcssdcs', 'tonesquelch', 'squelchtone', 'rxtone'],
  };
  const norm = s => String(s == null ? '' : s).toLowerCase().replace(/[^a-z0-9]/g, '');

  // modes the scanner can play, with the filter width to use
  const ANALOGUE = {
    fm: ['nfm', 16000], fmw: ['nfm', 16000], fmwide: ['nfm', 16000],
    fmn: ['nfm', 12500], nfm: ['nfm', 12500], nbfm: ['nfm', 12500], fmnb: ['nfm', 12500], fmnarrow: ['nfm', 12500], narrowfm: ['nfm', 12500], fmnarrowband: ['nfm', 12500],
    am: ['am', 12000], amn: ['am', 8000], nam: ['am', 8000],
    wfm: ['wfm', 180000], wbfm: ['wfm', 180000], bfm: ['wfm', 180000], fmbroadcast: ['wfm', 180000], broadcastfm: ['wfm', 180000],
    usb: ['usb', 2800], lsb: ['lsb', 2800], cw: ['cw', 500],
  };
  // digital voice and data modes (and their encrypted variants, usually the same name with an E on the end)
  const DIGITAL_RE = /^(p25|p25e|p25p2|p25p2e|p25ph2|apco25|phase(1|2|i|ii)|dmr|dmre|mototrbo|trbo|nxdn|nxdne|nxdn48|nxdn96|dstar|dstare|tetra|dpmr|dpmre|tdma|tdmae|de|dig|digital|digitale|ysf|fusion|c4fm|provoice|edacs|edacse|opensky|lte|idas|dmrt|dmrc|telm|data|pocsag|flex|pager|tetrae)$/;
  const looksEncrypted = s => /\bencrypt(ed|ion)?\b|\(e\)|\benc\b/i.test(s || '');
  // a P25 NAC, a DMR colour code or an NXDN RAN in the tone column marks a digital channel: "NAC 293", "293 NAC", "RAN1", "CC 1"
  const DIGITAL_TONE = /(^|[^a-z])(nac|ran|dcc)([^a-z]|$)|(^|[^a-z])cc\s*\d/i;
  const truthy = s => /^(y|yes|true|1|e|enc|encrypted|x)$/i.test(String(s || '').trim());

  // ------------------------------------------------------------------ CSV text to rows of fields
  function pickDelimiter(text) {
    const sample = text.slice(0, 20000), cands = [',', ';', '\t'];
    let best = ',', bestScore = -1;
    for (const d of cands) {
      const rows = splitRows(sample, d, 12).filter(r => r.length > 1 || r[0] !== '');
      if (!rows.length) continue;
      const counts = rows.map(r => r.length);
      const most = counts.slice().sort((a, b) => counts.filter(x => x === b).length - counts.filter(x => x === a).length)[0];
      const score = most > 1 ? counts.filter(x => x === most).length * 100 + most : 0;
      if (score > bestScore) { bestScore = score; best = d; }
    }
    return best;
  }
  // RFC 4180, forgiving: a quote inside an unquoted field is kept as text
  function splitRows(text, delim, maxRows) {
    const rows = []; let row = [], field = '', i = 0, quoted = false, atStart = true;
    const n = text.length, limit = maxRows || Infinity;
    while (i < n) {
      const c = text[i];
      if (quoted) {
        if (c === '"') { if (text[i + 1] === '"') { field += '"'; i += 2; continue; } quoted = false; i++; continue; }
        field += c; i++; continue;
      }
      if (c === '"' && atStart) { quoted = true; atStart = false; i++; continue; }
      if (c === delim) { row.push(field); field = ''; atStart = true; i++; continue; }
      if (c === '\r' || c === '\n') {
        row.push(field); rows.push(row); row = []; field = ''; atStart = true;
        i += (c === '\r' && text[i + 1] === '\n') ? 2 : 1;
        if (rows.length >= limit) return rows;
        continue;
      }
      field += c; atStart = false; i++;
    }
    if (field !== '' || row.length) { row.push(field); rows.push(row); }
    return rows;
  }

  // ------------------------------------------------------------------ one value
  function parseFreq(v, delim) {
    let s = String(v == null ? '' : v).trim().toLowerCase().replace(/\s+/g, '');
    if (!s) return null;
    let unit = '';
    const u = /(ghz|mhz|khz|hz)$/.exec(s); if (u) { unit = u[1]; s = s.slice(0, -unit.length); }
    if (delim !== ',' && /^\d+,\d+$/.test(s)) s = s.replace(',', '.');      // decimal comma in semicolon or tab files
    if (!/^\d+(\.\d+)?$|^\.\d+$/.test(s)) return null;
    let x = parseFloat(s); if (!isFinite(x) || x <= 0) return null;
    if (unit === 'ghz') x *= 1e9; else if (unit === 'mhz') x *= 1e6; else if (unit === 'khz') x *= 1e3;
    else if (unit !== 'hz') x = x < 3000 ? x * 1e6 : x < 3e6 ? x * 1e3 : x;      // bare numbers: MHz, then kHz, then Hz
    return Math.round(x);
  }
  const clean = s => String(s == null ? '' : s).replace(/[\u0000-\u001f\u007f-\u009f\u200b-\u200f\u2028-\u202e\u2066-\u2069\ufeff]/g, ' ').replace(/\s+/g, ' ').trim();
  const cap = (s, n) => { s = clean(s); return s.length > n ? s.slice(0, n - 1).trimEnd() + '\u2026' : s; };
  function guessMode(f) {
    if (f >= 108e6 && f < 137e6) return ['am', 12000];
    if (f >= 87.5e6 && f < 108e6) return ['wfm', 180000];
    return ['nfm', 12500];
  }
  function modeFor(raw, f) {
    const m = norm(raw);
    if (!m) return { mode: guessMode(f) };
    if (ANALOGUE[m]) return { mode: ANALOGUE[m] };
    if (DIGITAL_RE.test(m) || /^(p25|dmr|nxdn|dstar|tetra|tdma|dpmr|edacs)/.test(m)) return { skip: DIGITAL };
    if (/^(fm|nfm)/.test(m) && /e$/.test(m)) return { skip: DIGITAL };          // FM with an encryption flag
    return { skip: 'mode "' + cap(raw, 16) + '" not supported' };
  }

  // ------------------------------------------------------------------ the header row
  function findColumns(cells) {
    const keys = cells.map(norm), out = {};
    for (const k in COLS) {
      for (const want of COLS[k]) { const i = keys.indexOf(want); if (i >= 0) { out[k] = i; break; } }
    }
    // "Frequency Input" (a repeater's input) must never be taken for the output
    if (out.freq == null) { const i = keys.findIndex(x => /freq/.test(x) && !/input|tx|uplink|offset|step/.test(x)); if (i >= 0) out.freq = i; }
    return out;
  }

  // ------------------------------------------------------------------ the whole file
  function parse(text, opts) {
    opts = opts || {};
    const L = Object.assign({}, LIMITS, opts.limits || {});
    const res = { channels: [], skipped: [], merged: 0, rows: 0, truncated: false, delimiter: ',', columns: {}, header: false, error: '' };
    text = String(text || '');
    if (text.charCodeAt(0) === 0xfeff) text = text.slice(1);
    if (/\u0000/.test(text.slice(0, 4096))) { res.error = 'This does not look like a text file. Export the list as CSV and try again.'; return res; }
    if (!text.trim()) { res.error = 'The file is empty.'; return res; }
    const delim = res.delimiter = pickDelimiter(text);
    let rows = splitRows(text, delim, L.rows + 21);
    // header: the first of the first 20 rows that names a frequency column
    let start = 0, cols = null;
    for (let i = 0; i < Math.min(rows.length, 20); i++) {
      const c = findColumns(rows[i]);
      if (c.freq != null) { cols = c; start = i + 1; res.header = true; break; }
    }
    if (!cols) {
      // no header: the first column where most values read as frequencies in range, and the next text column as the name
      const sample = rows.slice(0, 50), width = Math.max(0, ...sample.map(r => r.length));
      for (let c = 0; c < width && !cols; c++) {
        const ok = sample.filter(r => { const f = parseFreq(r[c], delim); return f && f >= L.fmin && f <= L.fmax; }).length;
        if (ok >= Math.max(1, Math.ceil(sample.filter(r => r.join('').trim()).length * 0.6))) {
          cols = { freq: c };
          for (let d = 0; d < width; d++) if (d !== c && sample.some(r => clean(r[d]) && parseFreq(r[d], delim) == null)) { cols.name = d; break; }
        }
      }
      if (!cols) { res.error = 'No frequency column found. The first row should name the columns, for example "Frequency Output" and "Alpha Tag".'; return res; }
    }
    const names = rows[start - 1] || [];
    for (const k in cols) res.columns[k] = res.header ? clean(names[cols[k]]) : 'column ' + (cols[k] + 1);
    let data = rows.slice(start);
    if (data.length > L.rows) { res.truncated = true; data = data.slice(0, L.rows); }
    const seen = new Map(), have = new Set((opts.existing || []).map(f => Math.round(f)));
    const room = Math.max(0, opts.room != null ? opts.room : L.channels);
    const get = (r, k) => cols[k] != null ? r[cols[k]] : '';
    data.forEach((r, i) => {
      const rowNo = start + i + 1;
      if (!r.some(x => String(x).trim())) return;                      // blank line
      res.rows++;
      const label = cap(get(r, 'name') || get(r, 'desc'), L.name);
      const shown = label || clean(get(r, 'freq')).slice(0, 24);
      const skip = reason => res.skipped.push({ row: rowNo, label: shown, reason: reason });
      const f = parseFreq(get(r, 'freq'), delim);
      if (f == null) return skip(clean(get(r, 'freq')) ? 'frequency "' + cap(get(r, 'freq'), 20) + '" is not a number' : 'no frequency');
      if (f < L.fmin || f > L.fmax) return skip('frequency outside ' + L.fmin / 1e6 + '\u2013' + L.fmax / 1e6 + ' MHz');
      if (truthy(get(r, 'enc')) || looksEncrypted(get(r, 'name')) || looksEncrypted(get(r, 'desc')) || DIGITAL_TONE.test(clean(get(r, 'tone')))) return skip(DIGITAL);
      const m = modeFor(get(r, 'mode'), f);
      if (m.skip) return skip(m.skip);
      if (seen.has(f) || have.has(f)) { res.merged++; const c = seen.get(f); if (c && !c.label && label) c.label = label; return; }
      if (res.channels.length >= room) return skip('the list is full (' + L.channels + ' channels at most)');
      const c = { f: f, label: label, mode: m.mode[0], bw: m.mode[1], row: rowNo };
      seen.set(f, c); res.channels.push(c);
    });
    if (!res.rows) res.error = 'No channels found under the header row.';
    return res;
  }

  // a list name from the file name: "ca_sacramento-county (1).csv" -> "Ca sacramento county"
  function listName(file) {
    let s = clean(String(file || '').replace(/\.[a-z0-9]{1,5}$/i, '').replace(/\(\d+\)\s*$/, '').replace(/[_-]+/g, ' '));
    if (!s) s = 'Imported list';
    s = s.charAt(0).toUpperCase() + s.slice(1);
    return s.length > 60 ? s.slice(0, 59).trimEnd() + '\u2026' : s;
  }

  const api = { parse: parse, listName: listName, parseFreq: parseFreq, splitRows: splitRows, LIMITS: LIMITS, DIGITAL: DIGITAL };
  if (typeof window !== 'undefined' && window.RS) window.RS.rrcsv = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})();
