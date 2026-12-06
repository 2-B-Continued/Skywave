// Messages > Ham digital: FT8 on 20 m from the simulator. Decodes arrive within two slots, CQ calls are marked, the heard
// list fills with callsigns and grid squares, the shortwave note shows, listening stops on leaving, and it fits a phone.
const { chromium } = require('playwright'); const { spawn } = require('child_process'); const fs = require('fs'), os = require('os'), path = require('path');
const PORT = '18237';
(async () => {
  const d = fs.mkdtempSync(path.join(os.tmpdir(), 'ft8-'));
  const srv = spawn('python3', ['-W', 'ignore', 'server.py'], { cwd: path.join(__dirname, '..'), env: { ...process.env, SIM: '1', PORT, DATA_DIR: d, NO_NET: '1', SETUP_DONE: '1', LAT: '-33.92', LON: '151.2' } });
  await new Promise(r => setTimeout(r, 4000));
  let ok = true; const chk = (n, c, x) => { console.log(c ? 'ok  ' : 'FAIL', n, x === undefined ? '' : JSON.stringify(x)); if (!c) ok = false; };
  const b = await chromium.launch();
  for (const mobile of [false, true]) {
    console.log(mobile ? '--- phone' : '--- desktop');
    const ctx = await b.newContext(mobile ? { viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true } : { viewport: { width: 1280, height: 900 } });
    const p = await ctx.newPage(); const errs = []; p.on('pageerror', e => errs.push(e.message)); p.on('console', m => { if (m.type() === 'error') errs.push(m.text()); });
    await p.goto('http://127.0.0.1:' + PORT + '/#messages'); await p.waitForTimeout(2000);
    await p.click('#ms-kind button[data-k="ham"]'); await p.waitForTimeout(300);
    chk('ham view shown, aircraft view hidden', await p.isVisible('#ms-ham') && !(await p.isVisible('#ms-std')));
    chk('WSPR is listed next to FT8', await p.evaluate(() => { const w = document.querySelector('#hd-mode button[data-m="wspr"]'); return !!w && !w.disabled; }));
    chk('beginner help present', /weak-signal contacts; each line is one transmission/.test(await p.textContent('.hd-help')));
    await p.selectOption('#hd-band', '20m'); await p.waitForTimeout(2500);
    chk('ft8 tap running on 20 m', await p.evaluate(() => RS.st.tap === 'ft8' && RS.pages.messages.tap.band === '20m'), await p.evaluate(() => [RS.st.tap, RS.pages.messages.tap.band]));
    chk('radio on the 20 m FT8 dial in USB', await p.evaluate(() => Math.abs(RS.st.vfo - 14.074e6) < 1 && RS.st.mode === 'usb'), await p.evaluate(() => [RS.st.vfo, RS.st.mode]));
    chk('shortwave note shown for 20 m', await p.isVisible('#hd-hf') && /24 MHz/.test(await p.textContent('#hd-hf')));
    const t0 = Date.now();
    if (!mobile) await p.waitForFunction(() => document.querySelectorAll('#hd-rows tr').length >= 2, null, { timeout: 47000 }).catch(() => {});
    const rows = await p.$$eval('#hd-rows tr', r => r.map(x => x.textContent));
    chk('decodes listed' + (mobile ? ' (from history)' : ' within two slots'), rows.length >= 2, { n: rows.length, secs: Math.round((Date.now() - t0) / 1000) });
    chk('a known simulated message decoded', rows.some(r => /CQ (K1ABC FN42|G4ABC IO91|VK2DEF QF56|DX JA1XYZ PM95|PJ4\/K1ABC)|K1ABC W9XYZ|W9XYZ K1ABC/.test(r)), rows.slice(0, 4));
    chk('Morse auto-decoding stays off on the FT8 tones', await p.evaluate(() => !(RS.st.morse && RS.st.morse.on)), await p.evaluate(() => RS.st.morse));
    chk('CQ rows highlighted',(await p.$$('#hd-rows tr.cq')).length > 0);
    chk('columns UTC dB DT Hz Message', (await p.$$eval('.hd-tbl thead th', t => t.map(x => x.textContent))).join() === 'UTC,dB,DT,Hz,Message');
    const heard = await p.$$eval('#hd-calls li', l => l.map(x => x.textContent));
    chk('heard list with a grid square', heard.length > 0 && heard.some(h => /[A-R]{2}\d\d/.test(h)), heard.slice(0, 3));
    chk('status shows the slot clock', /Next slot in \d+ s/.test(await p.textContent('#hd-status')), await p.textContent('#hd-status'));
    await p.selectOption('#hd-band', '2m'); await p.waitForTimeout(1500);
    chk('band change retunes', await p.evaluate(() => Math.abs(RS.st.vfo - 144.174e6) < 1), await p.evaluate(() => RS.st.vfo));
    chk('no shortwave note on 2 m', !(await p.isVisible('#hd-hf')));
    const over = await p.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    chk('no sideways scrolling', over <= 1, over);
    if (mobile) {
      const w = await p.$eval('#hd-rows tr', r => r.getBoundingClientRect().width).catch(() => 0);
      chk('rows fit the phone width', w > 0 && w <= 390, w);
      const tgt = await p.$eval('#hd-go', e => e.getBoundingClientRect().height);
      chk('start button is a big enough target', tgt >= 44, tgt);
    }
    await p.screenshot({ path: path.join(os.tmpdir(), 'ft8-' + (mobile ? 'phone' : 'desktop') + '.png') });
    await p.evaluate(() => RS.go('radio')); await p.waitForTimeout(1500);
    chk('stops listening on leaving', await p.evaluate(() => RS.st.tap == null), await p.evaluate(() => RS.st.tap));
    chk('no page errors', errs.length === 0, errs); await ctx.close();
  }
  await b.close(); srv.kill(); console.log(ok ? 'PASS' : 'FAIL'); process.exit(ok ? 0 : 1);
})();
