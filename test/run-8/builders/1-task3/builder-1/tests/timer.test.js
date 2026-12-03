// 실행: node --test tests/  (Node 18 이상 내장 시험 실행기, 의존성 없음)
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const T = require('../timer.js');

const MIN = 60000;
const S = T.sanitizeSettings(null); // 25/5/15분, 4회마다 긴 휴식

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
