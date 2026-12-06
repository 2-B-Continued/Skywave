// The Lab's Hydrogen tab: it opens, an observation runs with progress and draws the simulator's hydrogen hump, the result
// says what was found, the picture and CSV download, the sky table offers pointings, no page errors, and it fits a phone in
// every style. SHOTS=<dir> also saves screenshots of the tab in every style at desktop and phone width.
const { chromium } = require('playwright'); const { spawn } = require('child_process'); const fs = require('fs'), os = require('os'), path = require('path');
const STYLES = ['skywave', 'depth', 'relief', 'walnut', 'riot', 'bento', 'folio', 'terminal', 'brut', 'ticket'];
(async () => {
  const d = fs.mkdtempSync(path.join(os.tmpdir(), 'hline-'));
  const srv = spawn('python3', ['-W', 'ignore', 'server.py'], { cwd: path.join(__dirname, '..'), env: { ...process.env, SIM: '1', PORT: '18161', DATA_DIR: d, NO_NET: '1', SETUP_DONE: '1', LAT: '-33.87', LON: '151.21' } });
  await new Promise(r => setTimeout(r, 4000));
  let ok = true; const errs = [];
  const chk = (n, c, x) => { console.log((c ? 'ok   ' : 'FAIL ') + n, c ? '' : JSON.stringify(x)); ok = ok && !!c; };
  const shots = process.env.SHOTS; if (shots) fs.mkdirSync(shots, { recursive: true });
  const b = await chromium.launch();
  const open = async vp => {
    const ctx = await b.newContext({ viewport: vp, acceptDownloads: true }); const p = await ctx.newPage(); p.on('pageerror', e => errs.push(e.message));
    await p.goto('http://127.0.0.1:18161/#home'); await p.waitForTimeout(2500);
    await p.click('#mode-adv'); await p.waitForTimeout(300); await p.evaluate(() => RS.go('lab')); await p.waitForTimeout(2000);
    await p.click('#lx-t-hyd'); await p.waitForTimeout(800);
    return p;
  };
  const p = await open({ width: 1280, height: 900 });
  chk('Hydrogen tab shows its panel', await p.evaluate(() => !document.getElementById('lx-d-hyd').hidden && !!document.getElementById('hl-cv')));
  chk('no leftover More tab', !(await p.$('#lx-d-more')));
  chk('stock antenna warning and equipment list', await p.evaluate(() => /stock antenna/i.test(document.getElementById('lx-d-hyd').textContent) && document.querySelectorAll('.hl-need li').length >= 3));
  await p.waitForTimeout(800);
  chk('pointing explained in galactic terms', await p.evaluate(() => /galactic l/.test(document.getElementById('hl-pt').textContent)), await p.textContent('#hl-pt'));
  chk('sky table lists the Milky Way now', await p.evaluate(() => document.querySelectorAll('#hl-sky tbody tr').length === 12));
  const aim = await p.$('#hl-sky [data-act="hl-aim"]');
  if (aim) { const want = await aim.getAttribute('data-az'); await aim.click(); await p.waitForTimeout(300); chk('Use fills the pointing', (await p.inputValue('#hl-az')) === want); }
  await p.selectOption('#hl-dur', '10');
  await p.click('#hl-go'); await p.waitForTimeout(4500);
  const mid = await p.evaluate(() => ({ job: RS.st.job, prog: document.getElementById('hl-prog').value, st: document.getElementById('hl-st').textContent, btn: document.getElementById('hl-go').textContent }));
  chk('observation running with progress', mid.job === 'hline' && mid.prog > 0 && mid.prog < 100 && /Averaging/.test(mid.st) && /Stop/.test(mid.btn), mid);
  const drawn = () => p.evaluate(() => { const c = document.getElementById('hl-cv'), g = c.getContext('2d').getImageData(0, 0, c.width, c.height).data; let n = 0; for (let i = 3; i < g.length; i += 4) if (g[i]) n++; return n; });
  chk('the running average draws', (await drawn()) > 2000);
  await p.waitForFunction(() => RS.st.job === 'listen' && RS.pages.lab.hline.cur, null, { timeout: 20000 }).catch(() => { });
  const res = await p.evaluate(() => ({ s: RS.pages.lab.hline.cur && RS.pages.lab.hline.cur.stats, txt: document.getElementById('hl-res').textContent, aria: document.getElementById('hl-cv').getAttribute('aria-label'), frame: RS.pages.lab.hline.cur && RS.pages.lab.hline.cur.frame }));
  chk('the simulator hump is found', res.s && res.s.detected && Math.abs(res.s.peak_v) < 20, res.s);
  chk('result read-out says so', /Hydrogenfound/.test(res.txt) && /km\/s/.test(res.txt), res.txt);
  chk('plot described for screen readers', /hump/.test(res.aria), res.aria);
  chk('velocities relative to the LSR', res.frame === 'lsr', res.frame);
  const [png] = await Promise.all([p.waitForEvent('download'), p.click('[data-act="hl-png"]')]);
  chk('picture saved as PNG', /^hydrogen-line-.*\.png$/.test(png.suggestedFilename()));
  const [csv] = await Promise.all([p.waitForEvent('download'), p.click('[data-act="hl-csv"]')]);
  const text = fs.readFileSync(await csv.path(), 'utf8');
  chk('CSV with velocity, frequency and the line', /velocity_kms,frequency_hz,line_percent/.test(text) && text.trim().split('\n').length > 500);
  // a second run: the first becomes the one to compare with
  await p.click('#hl-go'); await p.waitForTimeout(3000); await p.click('#hl-go');
  await p.waitForFunction(() => RS.st.job === 'listen' && RS.pages.lab.hline.prev, null, { timeout: 8000 }).catch(() => { });
  chk('previous capture kept for comparing', await p.evaluate(() => !!(RS.pages.lab.hline.prev && RS.pages.lab.hline.prev.line && document.getElementById('hl-cmp').checked)));
  await p.click('[data-act="hl-method"][data-m="ref"]');
  await p.click('#hl-go'); await p.waitForTimeout(600);
  chk('cold-sky baseline asks for a reference first', await p.evaluate(() => RS.st.job !== 'hline'));
  await p.click('[data-act="hl-method"][data-m="switch"]');
  const fit = async (pg, label) => {
    const r = await pg.evaluate(() => { const m = document.getElementById('hl-main'), pn = document.getElementById('lx-d-hyd'); const over = [...m.querySelectorAll('*')].filter(e => e.getBoundingClientRect().right > pn.getBoundingClientRect().right + 1 && e.getClientRects().length).map(e => e.id || e.className).slice(0, 3); return { sx: document.documentElement.scrollWidth > innerWidth + 1, over }; });
    chk(label + ': fits', !r.sx && !r.over.length, r);
  };
  const clear = pg => shots && pg.addStyleTag({ content: '#toasts, .soundbar, .mobile-nav { visibility: hidden !important; }' });   // only for the pictures
  await clear(p);
  for (const s of STYLES) {
    await p.evaluate(st => RS.setStyle(st), s); await p.waitForTimeout(500); await p.evaluate(() => RS.fire('labpane', 'hline'));
    await fit(p, 'desktop ' + s);
    if (shots) { await p.evaluate(() => { const t = document.querySelector('.topbar'), top = t && /sticky|fixed/.test(getComputedStyle(t).position) ? t.getBoundingClientRect().height : 0; document.getElementById('lx-d-hyd').scrollTop = 0; scrollTo(0, document.querySelector('.lx-tabs').getBoundingClientRect().top + scrollY - top - 8); }); await p.waitForTimeout(200); await p.screenshot({ path: path.join(shots, 'desk-' + s + '.png') }); }
  }
  const m = await open({ width: 390, height: 844 });
  await clear(m);
  const last = await p.evaluate(() => RS.pages.lab.hline.cur);
  await m.evaluate(c => { RS.pages.lab.hline.cur = c; }, last);      // the same result, drawn at phone width
  for (const s of STYLES) {
    await m.evaluate(st => RS.setStyle(st), s); await m.waitForTimeout(500); await m.evaluate(() => RS.fire('labpane', 'hline'));
    await fit(m, 'phone ' + s);
    if (shots) { await m.$eval('#hl-cv', e => e.scrollIntoView({ block: 'start' })); await m.waitForTimeout(150); await m.screenshot({ path: path.join(shots, 'phone-' + s + '.png') }); await m.$eval('#hl-go', e => e.scrollIntoView({ block: 'center' })); await m.waitForTimeout(100); await m.screenshot({ path: path.join(shots, 'phone-' + s + '-ctl.png') }); }
  }
  chk('phone: plot uses the width', await m.evaluate(() => { const c = document.getElementById('hl-cv').getBoundingClientRect(); return c.width > 280 && c.right <= innerWidth; }));
  chk('no page errors', !errs.length, errs.slice(0, 3));
  await b.close(); srv.kill(); console.log(ok ? 'PASS' : 'FAIL'); process.exit(ok ? 0 : 1);
})();
