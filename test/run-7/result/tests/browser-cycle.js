// 브라우저 한 주기 시험: 헤드리스 Chrome/Edge 를 CDP 로 조종한다. 외부 라이브러리 없음(Node 의 fetch·WebSocket).
// 실행: node tests/browser-cycle.js   (node --test 에 잡히지 않도록 *.test.js 가 아니다)
'use strict';
const { spawn } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { pathToFileURL } = require('node:url');

const CANDIDATES = [
  process.env.BROWSER,
  'C:/Program Files/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
  'C:/Program Files/Microsoft/Edge/Application/msedge.exe',
].filter(Boolean);
const browserPath = CANDIDATES.find((p) => fs.existsSync(p));
const pageUrl = pathToFileURL(path.join(__dirname, '..', 'index.html')).href;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const REC = 'pomodoro.records.v1', SET = 'pomodoro.settings.v1', STATE = 'pomodoro.state.v1';

const results = [];
function check(name, ok, detail) {
  results.push(ok);
  console.log(`${ok ? 'PASS' : 'FAIL'} ${name}${detail !== undefined ? ' — ' + detail : ''}`);
}

async function main() {
  if (!browserPath) throw new Error('Chrome/Edge 를 찾지 못함');
  const userDir = fs.mkdtempSync(path.join(os.tmpdir(), 'pomo-cdp-'));
  // 포트 0: 브라우저가 빈 포트를 골라 DevToolsActivePort 파일에 적는다.
  const child = spawn(browserPath, [
    '--headless=new', '--remote-debugging-port=0', `--user-data-dir=${userDir}`,
    '--no-first-run', '--no-default-browser-check', '--disable-extensions', 'about:blank',
  ], { stdio: 'ignore' });
  const exited = new Promise((r) => child.once('exit', r));
  let ws;
  try {
    console.log(`browser: ${browserPath} (pid ${child.pid})`);
    let port;
    for (let i = 0; i < 100 && !port; i++) {
      await sleep(100);
      try { port = fs.readFileSync(path.join(userDir, 'DevToolsActivePort'), 'utf8').split('\n')[0].trim(); } catch {}
    }
    if (!port) throw new Error('DevToolsActivePort 없음');
    const ver = await (await fetch(`http://127.0.0.1:${port}/json/version`)).json();
    console.log(`version: ${ver.Browser}`);
    const target = (await (await fetch(`http://127.0.0.1:${port}/json/list`)).json()).find((t) => t.type === 'page');

    ws = new WebSocket(target.webSocketDebuggerUrl);
    await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
    let id = 0;
    const pending = new Map();
    const listeners = [];
    const exceptions = [];
    const consoleErrors = [];
    ws.onmessage = (m) => {
      const msg = JSON.parse(m.data);
      if (msg.id && pending.has(msg.id)) {
        const { res, rej } = pending.get(msg.id);
        pending.delete(msg.id);
        msg.error ? rej(new Error(JSON.stringify(msg.error))) : res(msg.result);
      } else if (msg.method) {
        if (msg.method === 'Runtime.exceptionThrown') exceptions.push(msg.params.exceptionDetails.exception?.description || msg.params.exceptionDetails.text);
        if (msg.method === 'Runtime.consoleAPICalled' && msg.params.type === 'error') consoleErrors.push(JSON.stringify(msg.params.args));
        listeners.slice().forEach((l) => l(msg));
      }
    };
    const send = (method, params = {}) => new Promise((res, rej) => {
      const i = ++id;
      pending.set(i, { res, rej });
      ws.send(JSON.stringify({ id: i, method, params }));
    });
    const waitEvent = (method, ms = 10000) => new Promise((res, rej) => {
      const t = setTimeout(() => rej(new Error('timeout ' + method)), ms);
      const l = (msg) => { if (msg.method === method) { clearTimeout(t); listeners.splice(listeners.indexOf(l), 1); res(msg.params); } };
      listeners.push(l);
    });
    const ev = async (expr) => {
      const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true });
      if (r.exceptionDetails) throw new Error('eval: ' + r.exceptionDetails.text + ' :: ' + expr);
      return r.result.value;
    };
    const waitFor = async (expr, ms) => {
      const end = Date.now() + ms;
      while (Date.now() < end) { if (await ev(expr)) return true; await sleep(50); }
      return false;
    };
    const load = async (fn) => { const p = waitEvent('Page.loadEventFired'); await fn(); await p; await sleep(300); };
    const text = (sel) => ev(`document.querySelector(${JSON.stringify(sel)}).textContent`);
    const nRec = () => ev(`document.querySelectorAll('#record-list li').length`);
    const click = (sel) => ev(`document.querySelector(${JSON.stringify(sel)}).click()`);
    const stored = (key) => ev(`JSON.parse(localStorage.getItem(${JSON.stringify(key)}) || 'null')`);
    const space = async () => {
      await ev('document.activeElement && document.activeElement.blur()');
      await send('Input.dispatchKeyEvent', { type: 'keyDown', key: ' ', code: 'Space', windowsVirtualKeyCode: 32 });
      await send('Input.dispatchKeyEvent', { type: 'keyUp', key: ' ', code: 'Space', windowsVirtualKeyCode: 32 });
    };

    await send('Page.enable');
    await send('Runtime.enable');

    // 1. 초기 화면
    await load(() => send('Page.navigate', { url: pageUrl }));
    const t0 = await text('#time'), p0 = await text('#phase-label');
    check('초기 #time 25:00', t0 === '25:00', t0);
    check("초기 #phase-label '집중'", p0 === '집중', p0);

    // 2. 설정: 초 단위, 3/2/2
    await ev(`(() => { const f = document.getElementById('settings-form').elements;
      f.unit.value = 'sec'; f.focus.value = '3'; f.short.value = '2'; f.long.value = '2';
      document.getElementById('settings-form').requestSubmit(); })()`);
    const t1 = await text('#time');
    check('설정 저장 후 #time 00:03', t1 === '00:03', t1);

    // 3. 시작 → 일시정지 → 재개 → 자동 전환
    const TASK = '브라우저 시험 작업';
    await ev(`document.getElementById('task').value = ${JSON.stringify(TASK)}`);
    await click('#start');
    await sleep(1200);
    await click('#start'); // 일시정지
    const tp = await text('#time'), bp = await text('#start');
    await sleep(1500);
    const tp2 = await text('#time');
    check('일시정지 중 남은 시간 멈춤', tp === tp2 && tp === '00:02' && bp === '계속', `${tp} → 1.5초 뒤 ${tp2}, 버튼=${bp}`);
    await click('#start'); // 재개
    const toShort = await waitFor(`document.getElementById('phase-label').textContent === '짧은 휴식'`, 4000);
    check("0 도달 후 '짧은 휴식' 자동 전환", toShort, await text('#phase-label'));
    const c2 = await text('#today-count'), r2 = await nRec(), li = await text('#record-list li');
    check('#today-count 1', c2 === '1', c2);
    check('#record-list li 1건', r2 === 1, r2);
    check('기록에 작업 이름과 0.05분 표시', li.includes(TASK) && li.includes('0.05분'), li);
    check('기록 li에 시작·종료 시각(시:분 2개)', (li.match(/\d{1,2}:\d{2}/g) || []).length >= 2, li);
    const rec1 = ((await stored(REC)) || [])[0] || {};
    check('저장 기록이 task·start·end·minutes 포함, minutes 0.05',
      rec1.task === TASK && Number.isFinite(rec1.start) && Number.isFinite(rec1.end) && rec1.start < rec1.end && rec1.minutes === 0.05, JSON.stringify(rec1));
    check('일시정지가 낀 기록의 시작 시각은 처음 시작한 시각(끝-시작 > 단계 길이 3초)', rec1.end - rec1.start > 3000 + 1000, `${rec1.end - rec1.start}ms`);

    // 4. 휴식 끝 → 집중 복귀, 기록 수 불변 (휴식은 대기 상태로 시작되므로 시작 버튼을 누른다)
    await click('#start');
    const toFocus = await waitFor(`document.getElementById('phase-label').textContent === '집중'`, 4000);
    const c3 = await text('#today-count');
    check("휴식 종료 후 '집중' 복귀", toFocus, await text('#phase-label'));
    check('휴식은 기록 안 됨(#today-count 1 유지)', c3 === '1' && (await nRec()) === 1, `count=${c3}`);

    // 5. 집중 중 재설정·건너뛰기 → 기록 수 불변
    await click('#start');
    await sleep(500);
    await click('#reset');
    await sleep(3500); // 재설정이 타이머를 멈추지 않았다면 이 사이에 완료 기록이 생긴다
    check('집중 중 재설정 → 기록 수 불변', (await nRec()) === 1 && (await text('#today-count')) === '1', `li=${await nRec()}, phase=${await text('#phase-label')}`);
    await click('#start');
    await sleep(500);
    await click('#skip');
    await sleep(2500);
    check('집중 중 건너뛰기 → 기록 수 불변', (await nRec()) === 1 && (await text('#today-count')) === '1', `li=${await nRec()}, phase=${await text('#phase-label')}`);
    check('재설정·건너뛰기 뒤 localStorage 기록 1건 유지', ((await stored(REC)) || []).length === 1);

    // 6. Space 단축키: 시작/일시정지 (지금은 건너뛰기로 짧은 휴식 대기 상태)
    const b0 = await text('#start');
    await space();
    await sleep(150);
    const b1 = await text('#start');
    await space();
    await sleep(150);
    const b2 = await text('#start');
    check('Space 로 시작/일시정지 전환', b0 === '시작' && b1 === '일시정지' && b2 === '계속', `${b0} → ${b1} → ${b2}`);
    await click('#reset');

    // 7. 새로고침 후 유지
    await load(() => send('Page.reload'));
    const c6 = await text('#today-count'), r6 = await nRec(), t6 = await text('#time');
    check('새로고침 후 #today-count 유지', c6 === '1', c6);
    check('새로고침 후 기록 목록 유지', r6 === 1, r6);
    check('새로고침 후 설정 유지(짧은 휴식 00:02)', t6 === '00:02', t6);
    const form6 = await ev(`(() => { const f = document.getElementById('settings-form').elements;
      return [f.unit.value, f.focus.value, f.short.value, f.long.value].join(','); })()`);
    check('새로고침 후 설정 폼 유지(sec,3,2,2)', form6 === 'sec,3,2,2', form6);

    // 8. 360px 가로 넘침 (기록 1건 있는 상태, 설정 펼침)
    await send('Emulation.setDeviceMetricsOverride', { width: 360, height: 740, deviceScaleFactor: 1, mobile: true });
    await ev(`document.querySelector('details').open = true`);
    await sleep(200);
    const sw = await ev('document.documentElement.scrollWidth');
    check('360px 폭 가로 넘침 없음', sw <= 360, `scrollWidth=${sw}`);
    await ev(`document.querySelector('details').open = false`);

    // 9. Tab 포커스: 속성 + 실제 Tab 키 이동
    const attrs = await ev(`['start','reset','skip','task'].map(id => { const e = document.getElementById(id); return id + ':' + e.tabIndex + ':' + e.disabled; })`);
    check('버튼 3개·입력 tabIndex>=0, disabled 아님', attrs.every((a) => { const [, ti, d] = a.split(':'); return +ti >= 0 && d === 'false'; }), attrs.join(' '));
    await ev('document.activeElement && document.activeElement.blur()');
    const seen = [];
    for (let i = 0; i < 6; i++) {
      await send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Tab', code: 'Tab', windowsVirtualKeyCode: 9 });
      await send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Tab', code: 'Tab', windowsVirtualKeyCode: 9 });
      seen.push(await ev('document.activeElement.id || document.activeElement.tagName'));
    }
    check('실제 Tab 키로 start·reset·skip·task 순회', ['start', 'reset', 'skip', 'task'].every((x) => seen.includes(x)), seen.join(' > '));

    // 9b. 접근 가능한 이름: input/select 는 연결된 label(또는 aria-label), button 은 텍스트(또는 aria-label)
    const unnamed = await ev(`[...document.querySelectorAll('input, select, button')].filter(e => {
      const aria = (e.getAttribute('aria-label') || '').trim();
      if (e.tagName === 'BUTTON') return !(e.textContent.trim() || aria);
      return !(aria || [...(e.labels || [])].some(l => l.textContent.trim()));
    }).map(e => e.tagName + '#' + (e.id || e.name || '?'))`);
    const nCtl = await ev(`document.querySelectorAll('input, select, button').length`);
    check('모든 input/select/button 에 접근 가능한 이름(label 연결)', unnamed.length === 0, unnamed.length ? unnamed.join(' ') : `${nCtl}개 모두 있음`);

    // 10. 기록 전체 삭제: confirm 취소 → 유지
    check('#clear 버튼 존재', await ev(`!!document.getElementById('clear')`));
    await ev(`window.confirm = () => false`);
    await click('#clear');
    await sleep(200);
    const keepLs = ((await stored(REC)) || []).length;
    check('confirm 취소 → 기록 유지(화면 1건, 저장 1건)', (await nRec()) === 1 && keepLs === 1 && (await text('#today-count')) === '1', `li=${await nRec()}, ls=${keepLs}`);

    // 10b. 최근 10건만 표시: 12건 심고 새로고침
    await ev(`(() => { const now = Date.now(), a = [];
      for (let i = 0; i < 12; i++) a.push({ task: 'seed' + i, start: now - (12 - i) * 120000 - 60000, end: now - (12 - i) * 120000, minutes: 1 });
      localStorage.setItem(${JSON.stringify(REC)}, JSON.stringify(a)); })()`);
    await load(() => send('Page.reload'));
    const n12 = await nRec(), first12 = await text('#record-list li');
    check('12건 저장 → 최근 기록 10건만 표시', n12 === 10, n12);
    check('최근 기록 첫 줄이 가장 최신(seed11)', first12.includes('seed11'), first12);
    check('오늘 완료 수는 12건 모두 반영', (await text('#today-count')) === '12', await text('#today-count'));

    // 10c. confirm 확인 → 화면 0건, 저장 [], 타이머 상태 그대로, 새로고침 뒤에도 0건
    const tB = await text('#time'), pB = await text('#phase-label');
    await ev(`window.confirm = () => true`);
    await click('#clear');
    await sleep(200);
    const lsClear = await ev(`localStorage.getItem(${JSON.stringify(REC)})`);
    check('confirm 확인 → 화면 0건, localStorage []', (await nRec()) === 0 && lsClear === '[]' && (await text('#today-count')) === '0', `li=${await nRec()}, ls=${lsClear}`);
    const tA = await text('#time'), pA = await text('#phase-label');
    check('기록 삭제는 타이머 상태를 바꾸지 않음', tA === tB && pA === pB, `${tB}/${pB} → ${tA}/${pA}`);
    await load(() => send('Page.reload'));
    check('삭제 후 새로고침 → 0건 유지', (await nRec()) === 0 && (await text('#today-count')) === '0', `li=${await nRec()}`);

    // 11. 손상된 저장값(설정·기록·진행 상태 모두)
    const excBefore = exceptions.length;
    await ev(`localStorage.setItem(${JSON.stringify(SET)}, '{깨진'); localStorage.setItem(${JSON.stringify(REC)}, '[{"end":'); localStorage.setItem(${JSON.stringify(STATE)}, '{x')`);
    await load(() => send('Page.reload'));
    const t9 = await text('#time'), c9 = await text('#today-count');
    check('손상 저장값 → 예외 없이 25:00 기본값·기록 0건', t9 === '25:00' && c9 === '0' && exceptions.length === excBefore && consoleErrors.length === 0, `time=${t9}, count=${c9}, 새 예외=${exceptions.length - excBefore}`);

    // 12. 전체 페이지 예외
    check('Runtime.exceptionThrown 0건', exceptions.length === 0, exceptions.length ? exceptions.join(' | ') : '0');
    if (consoleErrors.length) console.log('INFO console.error: ' + consoleErrors.join(' | '));

    try { await send('Browser.close'); } catch {}
  } finally {
    try { ws && ws.close(); } catch {}
    // 자기가 띄운 child 만 정리한다. 정상 종료를 먼저 기다리고, 안 되면 그 pid 만 종료.
    const done = await Promise.race([exited.then(() => true), sleep(5000).then(() => false)]);
    if (!done && child.exitCode === null) { child.kill(); await Promise.race([exited, sleep(5000)]); }
    for (let i = 0; i < 20; i++) {
      try { fs.rmSync(userDir, { recursive: true, force: true }); break; } catch { await sleep(250); }
    }
    console.log(`cleanup: child exited=${child.exitCode !== null || child.signalCode !== null}, userDir removed=${!fs.existsSync(userDir)}`);
  }
}

main().then(() => {
  const pass = results.filter(Boolean).length;
  console.log(`\n결과: PASS ${pass} / FAIL ${results.length - pass} / 총 ${results.length}`);
  process.exitCode = pass === results.length ? 0 : 1;
}, (e) => { console.error('ERROR', e); process.exitCode = 2; });
