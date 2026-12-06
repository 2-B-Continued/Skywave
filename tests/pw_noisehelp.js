// "Only hearing noise?" on the Radio page: narrow FM on an FM music station brings the tip after a few seconds, its fix
// button switches to Wide FM, "Don't show this again" sticks across a reload, and the tips can be brought back.
// Run: node tests/pw_noisehelp.js   (SHOTS=dir also saves the tip in every style at desktop and phone width)
const { chromium } = require('playwright'); const { spawn } = require('child_process'); const fs = require('fs'), os = require('os'), path = require('path');
const STYLES = ['skywave', 'depth', 'relief', 'walnut', 'riot', 'bento', 'folio', 'terminal', 'brut', 'ticket'];
(async () => {
  const d = fs.mkdtempSync(path.join(os.tmpdir(), 'nht-')); let bad = 0; const ok = (c, m) => { console.log((c ? 'ok   ' : 'FAIL ') + m); if (!c) bad++; };
  const srv = spawn('python3', ['-W', 'ignore', 'server.py'], { cwd: path.join(__dirname, '..'), env: { ...process.env, SIM: '1', PORT: '18233', DATA_DIR: d, NO_NET: '1', SETUP_DONE: '1' } });
  await new Promise(r => setTimeout(r, 4000));
  const b = await chromium.launch(); const ctx = await b.newContext({ viewport: { width: 1280, height: 900 } }); const p = await ctx.newPage();
  const errs = []; p.on('pageerror', e => errs.push(e.message));
  await p.goto('http://127.0.0.1:18233/#radio'); await p.waitForTimeout(3000);
  ok(await p.$('#rd-noise[role="status"][aria-live="polite"]'), 'the tip area is a polite status region');
  ok(await p.$eval('#rd-noise', e => e.childElementCount === 0 && getComputedStyle(e).display === 'none'), 'nothing shown on a clear station');

  const wrongMode = async () => { await p.evaluate(() => { RS.autoMode = false; RS.tune(100.0e6, { mode: 'nfm' }); }); };
  const tipUp = () => p.waitForSelector('#rd-noise .rdx-noise-card[data-tip="mode-wfm"]', { timeout: 15000 }).then(() => true, () => false);
  await wrongMode();
  await p.waitForTimeout(1500);
  ok(!(await p.$('#rd-noise .rdx-noise-card')), 'no tip in the first moments (debounce)');
  ok(await tipUp(), 'narrow FM on an FM station: the tip appears');
  const txt = await p.textContent('#rd-noise');
  ok(/Only hearing noise\?/.test(txt) && /Wide FM/.test(txt), 'it says what is wrong in plain words');
  ok(await p.$$eval('#rd-noise .btn', l => l.every(x => x.getBoundingClientRect().height >= 32)), 'buttons are a comfortable size');
  if (process.env.SHOTS) {
    fs.mkdirSync(process.env.SHOTS, { recursive: true });
    for (const [w, h, tag] of [[1280, 900, 'desktop'], [390, 844, 'phone']]) {
      await p.setViewportSize({ width: w, height: h });
      for (const s of STYLES) {
        await p.evaluate(s => RS.setStyle(s), s); await p.waitForTimeout(700);
        await p.$eval('#rd-stage', e => e.scrollIntoView({ block: 'start' })); await p.waitForTimeout(200);
        const el = await p.$('#rd-stage'); if (el) await el.screenshot({ path: path.join(process.env.SHOTS, tag + '-' + s + '.png') });
        const over = await p.evaluate(() => document.documentElement.scrollWidth > innerWidth + 1);
        ok(!over, tag + ' ' + s + ': no sideways scroll');
      }
    }
    await p.setViewportSize({ width: 1280, height: 900 }); await p.evaluate(() => RS.setStyle('skywave'));
  }
  await p.click('#rd-noise [data-act="nh-fix"]'); await p.waitForTimeout(2500);
  ok(await p.evaluate(() => RS.st.mode === 'wfm'), 'the fix button switches to Wide FM');
  ok(!(await p.$('#rd-noise .rdx-noise-card')), 'and the tip goes away');

  // back to the wrong mode: dismiss for good
  await wrongMode();
  ok(await tipUp(), 'the tip comes back for the same mistake');
  await p.click('#rd-noise [data-act="nh-never"]'); await p.waitForTimeout(400);
  ok(!(await p.$('#rd-noise .rdx-noise-card')), '"Don\'t show this again" hides it');
  ok(await p.evaluate(() => (RS.store.get('nh_off', []) || []).includes('mode-wfm')), 'remembered on this device');
  await p.reload(); await p.waitForTimeout(3000);
  await wrongMode(); await p.waitForTimeout(8000);
  ok(await p.evaluate(() => (RS.st.noise || []).some(t => t.id === 'mode-wfm')), 'the server still sees the cause');
  ok(!(await p.$('#rd-noise .rdx-noise-card')), 'but after a reload the dismissed tip stays hidden');
  ok(await p.$eval('#rd-nh-back', e => !e.hidden && /hidden/.test(e.textContent)), 'Sound and tuning says a tip is hidden');
  await p.evaluate(() => document.querySelector('#rd-nh-back [data-act="nh-back"]').click()); await p.waitForTimeout(1500);
  ok(await p.$('#rd-noise .rdx-noise-card[data-tip="mode-wfm"]'), '"Show them again" brings it back');
  await p.click('#rd-noise [data-act="nh-later"]'); await p.waitForTimeout(1500);
  ok(!(await p.$('#rd-noise .rdx-noise-card')), '"Not now" hides it for a while');
  ok(await p.evaluate(() => document.activeElement && document.activeElement.id === 'rd-listen'), 'keyboard focus moves to Listen, not lost on the page');

  // reduced motion: the tip appears without its entrance animation
  const p2 = await (await b.newContext({ viewport: { width: 390, height: 844 }, reducedMotion: 'reduce' })).newPage();
  await p2.goto('http://127.0.0.1:18233/#radio'); await p2.waitForTimeout(3000);
  await p2.evaluate(() => { RS.autoMode = false; RS.tune(100.0e6, { mode: 'am' }); });
  const up2 = await p2.waitForSelector('#rd-noise .rdx-noise-card', { timeout: 15000 }).then(() => true, () => false);
  ok(up2, 'phone: AM on an FM station shows the tip too');
  if (up2) ok(await p2.$eval('#rd-noise .rdx-noise-card', e => getComputedStyle(e).animationName === 'none'), 'reduced motion: no entrance animation');
  ok(await p2.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), 'phone: no sideways scroll');
  await p2.evaluate(() => RS.setMode('wfm')); await p2.waitForTimeout(300);
  ok(!errs.length, 'no page errors ' + errs.slice(0, 2).join(' | '));
  await b.close(); srv.kill(); console.log(bad ? bad + ' failed' : 'all passed'); process.exit(bad ? 1 : 0);
})();
