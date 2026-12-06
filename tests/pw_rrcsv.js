// Scanner: importing a channel list from a CSV file (RadioReference-style export). The file is read in the browser,
// the preview shows what will be added and what was skipped and why, and the channels land in a new or an existing list.
const { chromium } = require('playwright'); const { spawn } = require('child_process'); const fs = require('fs'), os = require('os'), path = require('path');
(async () => {
  const d = fs.mkdtempSync(path.join(os.tmpdir(), 'rrcsv-')); let bad = 0;
  const chk = (n, ok, x) => { if (!ok) bad++; console.log((ok ? 'ok   ' : 'FAIL ') + n, ok ? '' : JSON.stringify(x)); };
  const srv = spawn('python3', ['-W', 'ignore', 'server.py'], { cwd: path.join(__dirname, '..'), env: { ...process.env, SIM: '1', PORT: '18196', DATA_DIR: d, NO_NET: '1', SETUP_DONE: '1' } });
  await new Promise(r => setTimeout(r, 4000));
  const b = await chromium.launch();
  const URL = 'http://127.0.0.1:18196/#scanner';

  // a RadioReference conventional export: BOM, CRLF, quoted fields with commas, doubled quotes and a line break,
  // a P25 row, an encrypted analogue row, a bad frequency, one out of range, a duplicate, and a name that is markup
  const sample = '\ufeff"Frequency Output","Frequency Input","FCC Callsign","Agency/Category","Description","Alpha Tag","PL Tone","Mode","Class Station Code","Tag"\r\n' +
    '"154.43000","","KA1234","Fire","Fire Dispatch, ""Main""","FD DISPATCH","156.7 PL","FM","BM","Fire Dispatch"\r\n' +
    '"154.28000","","","Fire","Mutual aid","FD MUTUAL","","FMN","FB","Fire-Tac"\r\n' +
    '"460.12500","465.12500","","Police","Police Tac","PD TAC","NAC 293","P25","RM","Law Tac"\r\n' +
    '"460.20000","","","Police","Encrypted ops","PD OPS","","FMN","RM","Law Tac"\r\n' +
    '"15x.2","","","","Typo","BAD FREQ","","FM","",""\r\n' +
    '"3000.5","","","","Too high","HIGH","","FM","",""\r\n' +
    '"154.4300","","","","Same as dispatch","DUP","","FM","",""\r\n' +
    '"162.55000","","","","NOAA\nWeather","WX1","","FMN","",""\r\n' +
    '"121.50000","","","","Guard","AIR GUARD","","AM","",""\r\n' +
    '"155.34000","","","","Hospitals","<img src=x id=pwn>","","FMN","",""\r\n';
  const file = (name, text, type) => ({ name, mimeType: type || 'text/csv', buffer: Buffer.from(text, 'utf8') });

  // ---- desktop: new list from the rail
  let p = await (await b.newContext({ viewport: { width: 1280, height: 900 } })).newPage(); const errs = []; p.on('pageerror', e => errs.push(e.message));
  await p.goto(URL); await p.waitForTimeout(2500);
  await p.click('.scn-rail [data-act="sc-import"]'); await p.waitForTimeout(500);
  chk('import dialog opens', await p.evaluate(() => !!document.querySelector('.modal.ri-modal #ri-file')));
  chk('file picker accepts CSV', await p.evaluate(() => /\.csv/.test(document.getElementById('ri-file').accept) && /text\/csv/.test(document.getElementById('ri-file').accept)));
  chk('confirm is disabled before a file is chosen', await p.evaluate(() => document.getElementById('ri-go').disabled));
  await p.setInputFiles('#ri-file', file('county_fire-ems.csv', sample)); await p.waitForTimeout(400);
  const pv = await p.evaluate(() => {
    const n = [...document.querySelectorAll('.ri-n b')].map(x => +x.textContent);
    return { n, rows: [...document.querySelectorAll('.ri-prev tbody tr')].map(r => r.textContent), skip: [...document.querySelectorAll('.ri-skip li')].map(l => l.textContent),
      go: document.getElementById('ri-go').textContent, dis: document.getElementById('ri-go').disabled, name: document.getElementById('ri-name').value,
      pwn: !!document.getElementById('pwn'), meta: document.querySelector('.ri-meta').textContent };
  });
  chk('counts: 5 to add, 4 skipped, 1 merged', pv.n.join() === '5,4,1', pv.n);
  chk('preview shows the first rows with names and types', pv.rows.length === 5 && /FD DISPATCH/.test(pv.rows[0]) && /Two-way FM/.test(pv.rows[0]) && pv.rows.some(r => /AIR GUARD/.test(r) && /AM/.test(r)), pv.rows);
  chk('quoted line break read as one field', pv.rows.some(r => /WX1/.test(r)), pv.rows);
  const why = s => pv.skip.find(x => x.includes(s)) || '';
  chk('P25 row skipped as digital', /digital\/encrypted, not supported/.test(why('PD TAC')), pv.skip);
  chk('encrypted row skipped as digital/encrypted', /digital\/encrypted, not supported/.test(why('PD OPS')), pv.skip);
  chk('bad frequency skipped with its reason', /not a number/.test(why('BAD FREQ')), pv.skip);
  chk('out-of-range frequency skipped', /outside/.test(why('HIGH')), pv.skip);
  chk('skipped rows give their row number', /^Row 4/.test(why('PD TAC')), why('PD TAC'));
  chk('markup in a name is shown as text, never run', !pv.pwn && pv.rows.some(r => r.includes('<img src=x id=pwn>')), pv.rows);
  chk('list name comes from the file name', pv.name === 'County fire ems', pv.name);
  chk('columns used are listed', /Frequency Output/.test(pv.meta) && /Alpha Tag/.test(pv.meta), pv.meta);
  chk('confirm says how many', !pv.dis && /Add 5 channels/.test(pv.go), pv.go);
  await p.click('#ri-go'); await p.waitForTimeout(1200);
  const saved = await p.evaluate(() => { const bk = RS.banks.find(x => x.name === 'County fire ems'); return bk && { id: bk.id, ch: bk.channels.map(c => [c.f, c.label, c.mode]), sel: RS.pages.scanner.bankId, open: !!document.querySelector('.ri-modal') }; });
  chk('new list saved and selected', saved && saved.sel === saved.id && !saved.open, saved);
  const fs_ = saved ? saved.ch.map(c => c[0]) : [];
  chk('saved list has the 5 analogue channels', fs_.length === 5 && fs_.includes(154430000) && fs_.includes(121500000) && fs_.includes(162550000), saved && saved.ch);
  chk('no digital, encrypted or bad rows saved', !fs_.includes(460125000) && !fs_.includes(460200000), fs_);
  chk('modes mapped (FM->nfm, AM->am)', saved && saved.ch.find(c => c[0] === 121500000)[2] === 'am' && saved.ch.find(c => c[0] === 154430000)[2] === 'nfm');
  chk('strip shows the imported channels', await p.evaluate(() => document.querySelectorAll('#sc-chans .scn-ch').length === 5));
  const disk = JSON.parse(fs.readFileSync(path.join(d, 'banks.json'), 'utf8'));
  chk('list written to banks.json', disk.some(x => x.name === 'County fire ems' && x.channels.length === 5));

  // ---- into the existing list, from the editor: one frequency already there is merged, a tab file with a decimal comma
  await p.evaluate(() => { document.getElementById('sc-edit').open = true; }); await p.waitForTimeout(200);
  await p.click('#sc-editor [data-act="sc-import"]'); await p.waitForTimeout(400);
  await p.setInputFiles('#ri-file', file('more.txt', 'Name\tFrequency\tMode\nDispatch again\t154,4300\tFM\nYard\t151,6250\tNFM\nTrunk\t851,0125\tP25 Phase II\n', 'text/plain')); await p.waitForTimeout(300);
  const pv2 = await p.evaluate(() => ({ n: [...document.querySelectorAll('.ri-n b')].map(x => +x.textContent), to: document.querySelector('input[name="ri-to"]:checked').value + (document.getElementById('ri-bank').value === RS.pages.scanner.bankId ? '' : '-wrong'), go: document.getElementById('ri-go').textContent }));
  chk('existing list chosen, overlap merged (1 new, 1 skipped, 1 merged)', pv2.to === 'old' && pv2.n.join() === '1,1,1' && /Add 1 channel$/i.test(pv2.go), pv2);
  // switching to "a new list" re-counts without the overlap
  await p.check('input[name="ri-to"][value="new"]'); await p.waitForTimeout(200);
  chk('switching to a new list re-counts', await p.evaluate(() => [...document.querySelectorAll('.ri-n b')].map(x => +x.textContent).join() === '2,1,0'));
  await p.check('input[name="ri-to"][value="old"]'); await p.waitForTimeout(200);
  await p.click('#ri-go'); await p.waitForTimeout(1200);
  const s2 = await p.evaluate(() => RS.banks.find(x => x.name === 'County fire ems').channels.map(c => c.f));
  chk('existing list grew by one', s2.length === 6 && s2.includes(151625000), s2);

  // ---- refusals
  await p.click('.scn-rail [data-act="sc-import"]'); await p.waitForTimeout(400);
  await p.setInputFiles('#ri-file', { name: 'huge.csv', mimeType: 'text/csv', buffer: Buffer.alloc(2 * 1024 * 1024 + 10, 0x41) }); await p.waitForTimeout(300);
  chk('file over 2 MB refused', await p.evaluate(() => /MB/.test((document.querySelector('.ri-err') || {}).textContent || '') && document.getElementById('ri-go').disabled));
  await p.setInputFiles('#ri-file', file('notes.csv', 'hello,world\nfoo,bar\n')); await p.waitForTimeout(300);
  chk('file without a frequency column explained', await p.evaluate(() => /No frequency column/.test((document.querySelector('.ri-err') || {}).textContent || '')));
  await p.keyboard.press('Escape'); await p.waitForTimeout(400);

  // ---- the parser on its own
  const u = await p.evaluate(() => {
    const P = RS.rrcsv.parse;
    const semi = P('Alpha Tag;Frequency;Mode\r\nA;146,520;NFM\r\nB;446,00625;FM\r\n');
    const head = P('146.52,Calling\n147.000,Repeater\n');
    const enc = P('Frequency,Alpha Tag,Mode,Encrypted\n155.1,X,FM,Yes\n155.2,Y,DMR,\n155.3,Z,FMNE,\n155.4,W,USB,\n');
    const inp = P('Frequency Input,Frequency Output,Alpha Tag\n465.125,460.125,RPT\n');
    const big = P('Frequency\n' + Array.from({ length: 30 }, (_, i) => (150 + i / 100).toFixed(2)).join('\n'), { room: 10 });
    const tone = P('Frequency,Alpha Tag,PL Tone\n151.1,A,NAC 293\n151.2,B,293 NAC\n151.3,C,RAN1\n151.4,D,CC1\n151.5,E,100.0 PL\n151.6,F,D023N\n');
    const longName = P('Frequency,Alpha Tag\n150.1,' + 'N'.repeat(80) + '\n');
    return { semi: semi.channels.map(c => c.f), sd: semi.delimiter, head: head.channels.map(c => c.label), enc: enc.skipped.map(s => s.reason), encOk: enc.channels.map(c => c.mode),
      inp: inp.channels.map(c => c.f), room: [big.channels.length, big.skipped.length], ln: longName.channels[0].label.length, tone: tone.channels.map(c => c.label).join() };
  });
  chk('semicolon file with decimal commas', u.sd === ';' && u.semi.join() === '146520000,446006250', u);
  chk('file without a header row', u.head.join() === 'Calling,Repeater', u.head);
  chk('NAC, RAN and colour-code tones mark a row as digital', u.tone === 'E,F', u.tone);
  chk('Encrypted column, DMR and FM-encrypted all skipped', u.enc.length === 3 && u.enc.every(r => r === 'digital/encrypted, not supported') && u.encOk.join() === 'usb', u);
  chk('Frequency Output wins over Frequency Input', u.inp.join() === '460125000', u.inp);
  chk('a list never goes past its room', u.room.join() === '10,20', u.room);
  chk('names are length-capped', u.ln <= 40, u.ln);
  chk('no page errors (desktop)', !errs.length, errs.slice(0, 3));

  // ---- phone: from the list editor (the rail is hidden), dialog fits the screen
  p = await (await b.newContext({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true })).newPage(); const e2 = []; p.on('pageerror', e => e2.push(e.message));
  await p.goto(URL); await p.waitForTimeout(2500);
  await p.evaluate(() => { document.getElementById('sc-edit').open = true; document.getElementById('sc-edit').scrollIntoView(); }); await p.waitForTimeout(300);
  await p.click('#sc-editor [data-act="sc-import"]'); await p.waitForTimeout(600);
  await p.setInputFiles('#ri-file', file('Phone list.csv', sample)); await p.waitForTimeout(400);
  const fit = await p.evaluate(() => { const m = document.querySelector('.ri-modal'); const r = m.getBoundingClientRect();
    const over = [...m.querySelectorAll('*')].filter(e => { const q = e.getBoundingClientRect(); return q.width && (q.right > r.right + 1 || q.left < r.left - 1) && !e.closest('.ri-prev'); }).map(e => e.className || e.tagName);
    return { w: r.width, sw: m.scrollWidth, cw: m.clientWidth, over: over.slice(0, 5), go: document.getElementById('ri-go').getBoundingClientRect().height }; });
  chk('phone dialog has no sideways overflow', fit.sw <= fit.cw + 1 && !fit.over.length, fit);
  chk('phone confirm button is a usable size', fit.go >= 40, fit.go);
  await p.click('#ri-go'); await p.waitForTimeout(1200);
  chk('phone import saved', await p.evaluate(() => RS.banks.some(x => x.name === 'Phone list' && x.channels.length === 5)));
  chk('no page errors (phone)', !e2.length, e2.slice(0, 3));

  await b.close(); srv.kill(); console.log(bad ? 'SOME FAILED' : 'ALL PASS'); process.exit(bad ? 1 : 0);
})();
