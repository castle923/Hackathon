// 실행: node --test tests/timer.test.js  (Node 18 이상 내장 시험 실행기, 의존성 없음)
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const T = require('../timer.js');

const MIN = 60000;
const S = T.sanitizeSettings(null); // 25/5/15분, 4회마다 긴 휴식
const SEC = T.sanitizeSettings({ focus: 10, short: 3, long: 7, unit: 'sec', longEvery: 4 });

test('기본 설정은 25/5/15분, 4회 주기', () => {
  assert.deepEqual(S, { focus: 25, short: 5, long: 15, unit: 'min', longEvery: 4 });
  assert.equal(T.createState(S).remainingMs, 25 * MIN);
});

test('집중 4회 완료 뒤 긴 휴식, 그 외에는 짧은 휴식', () => {
  let st = T.createState(S);
  let now = 0;
  const seen = [];
  for (let i = 0; i < 8; i++) {
    st = T.start(st, now);
    now = st.endAt;
    const r = T.tick(st, S, now);
    seen.push(r.completed + '->' + r.state.phase);
    st = r.state;
  }
  assert.deepEqual(seen, [
    'focus->short', 'short->focus', 'focus->short', 'short->focus',
    'focus->short', 'short->focus', 'focus->long', 'long->focus'
  ]);
  assert.equal(st.cycleCount, 4);
});

test('일시정지 후 남은 시간이 보존되고, 멈춘 동안은 줄지 않는다', () => {
  let st = T.start(T.createState(S), 1000);
  st = T.pause(st, 1000 + 7 * MIN + 1234);
  const left = 25 * MIN - 7 * MIN - 1234;
  assert.equal(st.status, 'paused');
  assert.equal(T.remaining(st, 999999999), left);
  st = T.start(st, 5000000);
  assert.equal(st.endAt, 5000000 + left);
  assert.equal(T.remaining(st, 5000000 + 1000), left - 1000);
});

test('남은 시간은 종료 시각 기준이라 tick 간격과 무관하다(백그라운드 탭)', () => {
  const st = T.start(T.createState(S), 0);
  assert.equal(T.remaining(st, 10 * MIN), 15 * MIN);
  assert.equal(T.tick(st, S, 25 * MIN - 1).completed, null);
});

test('장시간 경과 후 한 번의 tick으로 전환되고 기록 끝 시각은 실제 종료 시각', () => {
  const t0 = Date.UTC(2026, 11, 3, 1, 0, 0);
  let st = T.createState(S);
  st.task = '  보고서 작성  ';
  st = T.start(st, t0);
  const r = T.tick(st, S, t0 + 3 * 60 * MIN); // 3시간 뒤 돌아옴
  assert.equal(r.completed, 'focus');
  assert.equal(r.state.phase, 'short');
  assert.equal(r.state.status, 'idle');
  assert.deepEqual(r.record, { task: '보고서 작성', start: t0, end: t0 + 25 * MIN, minutes: 25 });
  // 전환 뒤 같은 시각에 다시 tick해도 추가 전환·기록 없음
  const again = T.tick(r.state, S, t0 + 3 * 60 * MIN);
  assert.equal(again.record, null);
  assert.equal(again.completed, null);
  assert.equal(again.state.phase, 'short');
  assert.equal(again.state.cycleCount, 1);
});

test('휴식 종료, 재설정, 건너뛰기, 미완료 집중은 기록하지 않는다', () => {
  let st = T.start(T.createState(S), 0);
  assert.equal(T.tick(st, S, 10 * MIN).record, null);           // 미완료
  const reset = T.reset(T.pause(st, 10 * MIN), S);
  assert.equal(reset.remainingMs, 25 * MIN);
  assert.equal(reset.cycleCount, 0);
  const skipped = T.skip(st, S);
  assert.equal(skipped.phase, 'short');
  assert.equal(skipped.cycleCount, 0);                           // 건너뛴 집중은 횟수 미포함
  const brk = T.start(skipped, 0);
  const r = T.tick(brk, S, brk.endAt);
  assert.equal(r.completed, 'short');
  assert.equal(r.record, null);                                  // 휴식 종료
  assert.equal(T.skip(skipped, S).phase, 'focus');
});

test('초 단위 설정: 집중 3초 완료 시 0.05분 기록', () => {
  const sec = T.sanitizeSettings({ focus: 3, short: 2, long: 4, unit: 'sec', longEvery: 2 });
  let st = T.start(T.createState(sec), 0);
  assert.equal(st.endAt, 3000);
  const r = T.tick(st, sec, 3000);
  assert.equal(r.record.minutes, 0.05);
});

test('진행 중 설정 변경은 진행 중인 집중의 기록 길이를 바꾸지 않는다', () => {
  let st = T.start(T.createState(S), 0);
  const changed = T.sanitizeSettings({ focus: 50 });
  const r = T.tick(st, changed, 25 * MIN);
  assert.equal(r.record.minutes, 25);
});

test('오늘 통계: 오늘 끝난 기록만 집계, 최근 기록은 최신순 10건', () => {
  const now = new Date(2026, 11, 3, 15, 0, 0).getTime();
  const today = new Date(2026, 11, 3, 9, 0, 0).getTime();
  const yesterday = new Date(2026, 11, 2, 23, 0, 0).getTime();
  const recs = [];
  for (let i = 0; i < 12; i++) recs.push({ task: 't' + i, start: today + i * MIN, end: today + (i + 25) * MIN, minutes: 25 });
  recs.push({ task: 'y', start: yesterday, end: yesterday + 25 * MIN, minutes: 25 });
  recs.push({ task: 'sec', start: today, end: today + 3000, minutes: 0.05 });
  assert.deepEqual(T.todayStats(recs, now), { count: 13, minutes: 300.05 });
  const recent = T.recentRecords(recs, 10);
  assert.equal(recent.length, 10);
  assert.equal(recent[0].task, 't11');
  assert.deepEqual(T.todayStats([], now), { count: 0, minutes: 0 });
});

test('오늘 통계 경계: 오늘 00:00:01·23:59는 포함, 어제 23:59:59·내일 00:00은 제외', () => {
  const now = new Date(2026, 11, 3, 10, 0, 0).getTime();
  const rec = (end, minutes) => ({ task: '', start: end - minutes * MIN, end, minutes });
  const recs = [
    rec(new Date(2026, 11, 3, 0, 0, 1).getTime(), 25),
    rec(new Date(2026, 11, 3, 23, 59, 0).getTime(), 1),
    rec(new Date(2026, 11, 2, 23, 59, 59).getTime(), 25),
    rec(new Date(2026, 11, 4, 0, 0, 0).getTime(), 25)
  ];
  assert.deepEqual(T.todayStats(recs, now), { count: 2, minutes: 26 });
});

test('깨진 저장값은 기본값으로 복구', () => {
  assert.equal(T.parseJSON('{깨짐'), null);
  assert.equal(T.parseJSON(null), null);
  assert.deepEqual(T.sanitizeSettings(T.parseJSON('{깨짐')), S);
  assert.deepEqual(T.sanitizeSettings([1, 2]), S);
  assert.deepEqual(T.sanitizeSettings({ focus: -3, short: 'x', long: 1.5, unit: 'hour', longEvery: 0 }), S);
  assert.deepEqual(T.sanitizeSettings({ focus: 10, unit: 'sec' }), { focus: 10, short: 5, long: 15, unit: 'sec', longEvery: 4 });
  assert.deepEqual(T.sanitizeRecords('nope'), []);
  assert.deepEqual(T.sanitizeRecords([null, { task: 1 }, { task: 'a', start: 5, end: 1, minutes: 1 },
    { task: 'ok', start: 1, end: 2, minutes: 1, extra: true }]), [{ task: 'ok', start: 1, end: 2, minutes: 1 }]);
  const st = T.sanitizeState({ phase: 'party', status: 'running' }, S);
  assert.deepEqual(st, T.createState(S));
  const paused = T.sanitizeState({ phase: 'short', status: 'paused', remainingMs: 99 * MIN, cycleCount: 2 }, S);
  assert.equal(paused.status, 'idle');
  assert.equal(paused.remainingMs, 5 * MIN);
  assert.equal(paused.cycleCount, 2);
});

test('깨진 저장값: 필드별 보정과 JSON 문자열 복구(throw 금지)', () => {
  for (const bad of ['{', 'null', '"x"', '', '123', '[]', 'undefined', '{"focus": NaN}', null, undefined]) {
    let out;
    assert.doesNotThrow(() => { out = T.sanitizeSettings(T.parseJSON(bad)); }, `입력 ${String(bad)}`);
    assert.deepEqual(out, S, `입력 ${String(bad)}`);
    assert.doesNotThrow(() => { out = T.sanitizeRecords(T.parseJSON(bad)); }, `입력 ${String(bad)}`);
    assert.deepEqual(out, [], `입력 ${String(bad)}`);
  }
  const mixed = T.sanitizeSettings(T.parseJSON('{"focus":-5,"short":"abc","long":1e999,"longEvery":2}'));
  assert.deepEqual(mixed, { focus: 25, short: 5, long: 15, unit: 'min', longEvery: 2 });
  const good = { task: 'a', start: 1, end: 2, minutes: 1 };
  const out = T.sanitizeRecords(T.parseJSON(JSON.stringify([good, 5, null, 'x', {}, { task: 'b', start: 'x', end: 2, minutes: 1 },
    { task: 'c', start: 1, end: 1e999, minutes: 1 }])));
  assert.deepEqual(out, [good]);
});

test('새로고침 복원: 실행 중 상태를 저장했다 읽어도 종료 시각이 유지된다', () => {
  const st = T.start(T.createState(S), 1000);
  const back = T.sanitizeState(JSON.parse(JSON.stringify(st)), S);
  assert.equal(back.status, 'running');
  assert.equal(back.endAt, st.endAt);
  assert.equal(T.tick(back, S, back.endAt).record.minutes, 25);
});

test('시간 표시 형식', () => {
  assert.equal(T.formatTime(25 * MIN), '25:00');
  assert.equal(T.formatTime(61001), '01:02');
  assert.equal(T.formatTime(-5), '00:00');
});

// ---- 기준 구현의 인수 시험에서 옮긴 항목 ----

test('종료 시각을 넘겨 pause하면 남은 시간은 0, 정지 중 tick은 전환하지 않는다', () => {
  const s = T.pause(T.start(T.createState(SEC), 0), 50000);
  assert.equal(s.remainingMs, 0);
  const idle = T.createState(SEC);
  const out = T.tick(idle, SEC, 10 ** 9);
  assert.equal(out.record, null);
  assert.equal(out.state.phase, 'focus');
  assert.equal(out.state.remainingMs, 10000);
});

test('재설정은 휴식 단계에서도 그 단계 전체 길이로 정지하고 집중 횟수를 유지한다', () => {
  const done = T.tick(T.start(T.createState(SEC), 0), SEC, 10000); // short
  const running = T.start(done.state, 20000);
  const r = T.reset(running, SEC);
  assert.equal(r.phase, 'short');
  assert.equal(r.status, 'idle');
  assert.equal(r.remainingMs, 3000);
  assert.equal(r.cycleCount, 1);
});

test('이미 실행 중일 때 start는 종료 시각을 바꾸지 않는다', () => {
  const s = T.start(T.createState(SEC), 0);
  assert.equal(T.start(s, 2000).endAt, 10000);
});

test('startedAt 수명주기: 첫 start에 설정, 재개 뒤 유지, reset·skip·단계 전환 뒤 null', () => {
  const s0 = T.createState(SEC);
  assert.equal(s0.startedAt, null);
  const s1 = T.start(s0, 5000);
  assert.equal(s1.startedAt, 5000);
  const paused = T.pause(s1, 8000);
  assert.equal(paused.startedAt, 5000);
  const s2 = T.start(paused, 60000);
  assert.equal(s2.startedAt, 5000);
  assert.equal(T.reset(s2, SEC).startedAt, null);
  assert.equal(T.skip(s2, SEC).startedAt, null);
  const done = T.tick(s2, SEC, s2.endAt);
  assert.equal(done.state.startedAt, null);
  assert.equal(T.start(done.state, 100000).startedAt, 100000);
});

test('입력 state는 변형되지 않는다', () => {
  const base = T.createState(SEC);
  const runningS = T.start(base, 0);
  const pausedS = T.pause(runningS, 1000);
  const cases = [
    ['start', base, (s) => T.start(s, 0)],
    ['pause', runningS, (s) => T.pause(s, 2000)],
    ['reset', runningS, (s) => T.reset(s, SEC)],
    ['skip', runningS, (s) => T.skip(s, SEC)],
    ['tick(미완료)', runningS, (s) => T.tick(s, SEC, 3000)],
    ['tick(완료)', runningS, (s) => T.tick(s, SEC, 10 ** 7)],
    ['start(재개)', pausedS, (s) => T.start(s, 5000)]
  ];
  for (const [name, input, fn] of cases) {
    const snap = JSON.parse(JSON.stringify(input));
    fn(input);
    assert.deepEqual(input, snap, `${name}가 입력을 변형`);
  }
  const recs = [{ task: 'a', start: 0, end: 10, minutes: 1 }];
  const snap = JSON.parse(JSON.stringify(recs));
  T.todayStats(recs, 10); T.recentRecords(recs, 10); T.sanitizeRecords(recs);
  assert.deepEqual(recs, snap);
});

// ---- 이번 통합에서 바꾼 동작 ----

test('일시정지를 낀 집중의 기록 시작 시각은 처음 시작한 시각, 끝은 실제 종료 시각', () => {
  const T0 = 1000000;
  let s = T.start(T.createState(SEC), T0);
  s = T.pause(s, T0 + 4000);
  s = T.start(s, T0 + 30000);                 // 남은 6000 -> endAt T0+36000
  s = T.pause(s, T0 + 31000);
  s = T.start(s, T0 + 50000);                 // 남은 5000 -> endAt T0+55000
  const out = T.tick(s, SEC, T0 + 99999);
  assert.deepEqual(out.record, { task: '', start: T0, end: T0 + 55000, minutes: 0.17 });
  // startedAt이 없거나 endAt보다 뒤이면 endAt - 단계 길이
  const noStart = Object.assign({}, T.start(T.createState(SEC), T0), { startedAt: null });
  assert.equal(T.tick(noStart, SEC, T0 + 10000).record.start, T0);
  const late = Object.assign({}, T.start(T.createState(SEC), T0), { startedAt: T0 + 999999 });
  assert.equal(T.tick(late, SEC, T0 + 10000).record.start, T0);
});

test('totalMs 복원: 설정을 바꾼 뒤 새로고침해도 실행 중·일시정지 집중의 기록 길이가 유지된다', () => {
  const st = T.start(T.createState(S), 1000);             // 25분으로 시작
  const changed = T.sanitizeSettings({ focus: 50 });      // 실행 중 설정 변경 후 새로고침
  const back = T.sanitizeState(JSON.parse(JSON.stringify(st)), changed);
  assert.equal(back.status, 'running');
  assert.equal(back.totalMs, 25 * MIN);
  assert.equal(T.tick(back, changed, back.endAt).record.minutes, 25);

  const paused = T.pause(st, 1000 + 10 * MIN);            // 남은 15분, 설정 50분
  const pBack = T.sanitizeState(JSON.parse(JSON.stringify(paused)), changed);
  assert.equal(pBack.status, 'paused');
  assert.equal(pBack.totalMs, 25 * MIN);
  // 저장된 totalMs(25분)보다 큰 남은 시간은 버린다
  const bad = T.sanitizeState({ phase: 'focus', status: 'paused', remainingMs: 30 * MIN, totalMs: 25 * MIN }, changed);
  assert.equal(bad.status, 'idle');
  // totalMs가 없거나 깨지면 현재 설정 길이를 쓴다
  const none = T.sanitizeState({ phase: 'focus', status: 'paused', remainingMs: 30 * MIN, totalMs: -1 }, changed);
  assert.equal(none.status, 'paused');
  assert.equal(none.totalMs, 50 * MIN);
  // 설정 최댓값(600분)을 넘는 totalMs는 버린다
  const huge = T.sanitizeState({ phase: 'focus', status: 'running', endAt: 5, startedAt: 0, totalMs: 1e13 }, S);
  assert.equal(T.tick(huge, S, 10).record.minutes, 25);
  // 남은 시간 0으로 일시정지된 집중은 복원되어, 재개하면 바로 완료·기록된다
  const zero = T.sanitizeState({ phase: 'focus', status: 'paused', remainingMs: 0, startedAt: 0, totalMs: 25 * MIN }, S);
  assert.equal(zero.status, 'paused');
  assert.equal(T.tick(T.start(zero, 25 * MIN), S, 25 * MIN).record.minutes, 25);
});
