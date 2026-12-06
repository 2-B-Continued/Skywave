// Messages > Ham digital > WSPR: the simulator's 20 m beacons. SIM_WSPR_PRIME=1 makes the simulator hand the decoder its
// last full slot as soon as listening starts (a real slot takes two minutes; the live path is covered by test_wspr.py).
// Checks the mode switch, WSPR band list, retune, beacon table, heard list with distance, the two-minute slot clock,
// the help, switching back to FT8, and that it fits a phone. SHOTS=<folder> also saves the view in every style.
const { chromium } = require('playwright'); const { spawn } = require('child_process'); const fs = require('fs'), os = require('os'), path = require('path');
const PORT = '18241';
const STYLES = ['skywave', 'depth', 'relief', 'walnut', 'riot', 'bento', 'folio', 'terminal', 'brut', 'ticket'];
(async () => {
  const d = fs.mkdtempSync(path.join(os.tmpdir(), 'wspr-'));
  const srv = spawn('python3', ['-W', 'ignore', 'server.py'], { cwd: path.join(__dirname, '..'), env: { ...process.env, SIM: '1', SIM_WSPR_PRIME: '1', PORT, DATA_DIR: d, NO_NET: '1', SETUP_DONE: '1', LAT: '-33.92', LON: '151.2' } });
  await new Promise(r => setTimeout(r, 4000));
  let ok = true; const chk = (n, c, x) => { console.log(c ? 'ok  ' : 'FAIL', n, x === undefined ? '' : JSON.stringify(x)); if (!c) ok = false; };
  const b = await chromium.launch();
  const shot = process.env.SHOTS;
  for (const mobile of [false, true]) {
    console.log(mobile ? '--- phone' : '--- desktop');
    const ctx = await b.newContext(mobile ? { viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true } : { viewport: { width: 1280, height: 900 } });
    const p = await ctx.newPage(); const errs = []; p.on('pageerror', e => errs.push(e.message)); p.on('console', m => { if (m.type() === 'error') errs.push(m.text()); });
    await p.goto('http://127.0.0.1:' + PORT + '/#messages'); await p.waitForTimeout(2000);
    await p.click('#ms-kind button[data-k="ham"]'); await p.waitForTimeout(1500);
    chk('WSPR can be chosen', await p.evaluate(() => { const w = document.querySelector('#hd-mode button[data-m="wspr"]'); return !!w && !w.disabled; }));
    await p.click('#hd-mode button[data-m="wspr"]'); await p.waitForTimeout(300);
    chk('WSPR pressed, FT8 not', await p.evaluate(() => [...document.querySelectorAll('#hd-mode button')].map(b => b.getAttribute('aria-pressed')).join() === 'false,true'));
    const opts = await p.$$eval('#hd-band option', o => o.map(x => x.textContent));
    await p.click('#hd-mode button[data-m="ft8"]'); await p.waitForTimeout(200);
    chk('FT8 band list leaves out the WSPR-only bands', !(await p.$$eval('#hd-band option', o => o.map(x => x.value))).some(v => v === '2200m' || v === '630m'));
    await p.selectOption('#hd-band', '40m'); await p.click('#hd-mode button[data-m="wspr"]'); await p.selectOption('#hd-band', '2200m'); await p.waitForTimeout(300);
    await p.click('#hd-mode button[data-m="ft8"]'); await p.waitForTimeout(200);
    chk('FT8 keeps its own band after WSPR picked a WSPR-only one', await p.$eval('#hd-band', s => s.value) === '40m', await p.$eval('#hd-band', s => s.value));
    await p.click('#hd-mode button[data-m="wspr"]'); await p.waitForTimeout(300);
    chk('WSPR band list with its own dials, 2200 m to 2 m', opts.length === 14 && opts.some(o => /2200 m · 0\.1360 MHz/.test(o)) && opts.some(o => /20 m · 14\.0956 MHz/.test(o)), opts.slice(0, 3));
    chk('WSPR help in plain words', /low-power beacons; each line says who was heard, where they are and how strong/.test(await p.textContent('#hd-help')));
    chk('no CQ filter for WSPR', !(await p.isVisible('#hd-cq')));
    await p.selectOption('#hd-band', '20m'); await p.waitForTimeout(2500);
    if (!(await p.evaluate(() => RS.st.tap === 'wspr'))) { await p.click('#hd-go'); await p.waitForTimeout(2000); }
    chk('wspr tap running on 20 m', await p.evaluate(() => RS.st.tap === 'wspr' && RS.pages.messages.tap.band === '20m'), await p.evaluate(() => [RS.st.tap, RS.pages.messages.tap.band]));
    chk('radio on the 20 m WSPR dial in USB', await p.evaluate(() => Math.abs(RS.st.vfo - 14.0956e6) < 1 && RS.st.mode === 'usb'), await p.evaluate(() => [RS.st.vfo, RS.st.mode]));
    chk('shortwave note shown for 20 m', await p.isVisible('#hd-hf'));
    chk('Morse auto-decoding stays off on the WSPR tones', await p.evaluate(() => !(RS.st.morse && RS.st.morse.on)), await p.evaluate(() => RS.st.morse));
    await p.waitForFunction(() => document.querySelectorAll('#hd-rows tr').length >= 4, null, { timeout: 30000 }).catch(() => {});
    const rows = await p.$$eval('#hd-rows tr', r => r.map(x => x.textContent));
    chk('beacon reports listed', rows.length >= 4, rows.length);
    chk('known beacons decoded', ['K1ABC', 'G4ABC', 'VK2DEF'].every(c => rows.some(r => r.includes(c))), rows.slice(0, 5));
    if (!mobile) chk('columns UTC dB DT Hz Drift Call Grid Power km', (await p.$$eval('.hd-tbl thead th', t => t.map(x => x.textContent))).join() === 'UTC,dB,DT,Hz,Drift,Call,Grid,Power,km');
    chk('call is the row header', rows.length > 0 && (await p.$$('#hd-rows tr th[scope="row"]')).length === rows.length);
    const k1 = rows.find(r => /\dK1ABCFN42/.test(r)) || '';
    chk('grid, power and distance in the row', /FN42/.test(k1) && /37/.test(k1) && /16[,.]?2\d\d/.test(k1), k1);
    const heard = await p.$$eval('#hd-calls li', l => l.map(x => x.textContent));
    chk('heard list with grid, distance and power', heard.some(h => /K1ABC.*FN42 · 16[,.]?2\d\d km.*5 W/.test(h)), heard.slice(0, 3));
    chk('status shows the two-minute slot clock', /Next slot in (\d:\d\d|\d+ s)\./.test(await p.textContent('#hd-status')), await p.textContent('#hd-status'));
    chk('no FT8 rows in the WSPR table', !rows.some(r => /CQ /.test(r)));
    const over = await p.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    chk('no sideways scrolling', over <= 1, over);
    if (mobile) {
      const w = await p.$eval('#hd-rows tr', r => r.getBoundingClientRect().width).catch(() => 0);
      chk('rows fit the phone width', w > 0 && w <= 390, w);
      const hidden = await p.$eval('.hd-tbl thead', t => getComputedStyle(t).display);
      chk('stacked rows on the phone (no header row)', hidden === 'none', hidden);
    }
    if (shot) {
      fs.mkdirSync(shot, { recursive: true });
      for (const st of STYLES) {
        await p.evaluate(s => RS.setStyle(s), st); await p.waitForTimeout(900);
        await p.evaluate(() => document.querySelector('#ms-ham').scrollIntoView()); await p.waitForTimeout(200);
        await p.screenshot({ path: path.join(shot, st + (mobile ? '-phone' : '-desktop') + '.png') });
      }
      await p.evaluate(() => RS.setStyle('skywave'));
    }
    await p.click('#hd-mode button[data-m="ft8"]'); await p.waitForTimeout(2000);
    chk('switching back to FT8 retunes to its own band (40 m)', await p.evaluate(() => RS.st.tap === 'ft8' && Math.abs(RS.st.vfo - 7.074e6) < 1), await p.evaluate(() => [RS.st.tap, RS.st.vfo]));
    chk('FT8 table head back', (await p.$$eval('.hd-tbl thead th', t => t.map(x => x.textContent))).join() === 'UTC,dB,DT,Hz,Message');
    await p.evaluate(() => RS.go('radio')); await p.waitForTimeout(1500);
    chk('stops listening on leaving', await p.evaluate(() => RS.st.tap == null), await p.evaluate(() => RS.st.tap));
    chk('no page errors', errs.length === 0, errs); await ctx.close();
  }
  await b.close(); srv.kill(); console.log(ok ? 'PASS' : 'FAIL'); process.exit(ok ? 0 : 1);
})();
