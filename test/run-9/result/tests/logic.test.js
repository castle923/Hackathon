const test = require('node:test');
const assert = require('node:assert');
const fs = require('fs');
const path = require('path');
const L = require('../logic.js');
const load = (n) => JSON.parse(fs.readFileSync(path.join(__dirname, '..', 'data', n), 'utf8'));
const h = load('hackathon.json');
const ex = load('example2.json');

test('score 경계와 정상값', () => {
  assert.deepStrictEqual(L.score(1, 2, 3, 1), { ok: true, value: 6 });
  assert.strictEqual(L.score(1, 2, 3, 10).value, 60);
  assert.strictEqual(L.score(0, 0, 0, 5).value, 0);
});
test('score 거부: D 범위, 비숫자, 음수', () => {
  [0, 11, NaN, '5', null, undefined].forEach((d) => assert.strictEqual(L.score(1, 1, 1, d).ok, false));
  assert.strictEqual(L.score('x', 1, 1, 5).ok, false);
  assert.strictEqual(L.score(-1, 1, 1, 5).ok, false);
  assert.strictEqual(L.score(1, -1, 1, 5).ok, false);
  assert.strictEqual(L.score(1, 1, -0.5, 5).ok, false);
});

test('search 일치·불일치·빈 검색어', () => {
  assert.ok(L.search(h, '17:30').length > 0);
  assert.strictEqual(L.search(h, 'zzzz없는말').length, 0);
  assert.strictEqual(L.search(h, '').length, L.entries(h).length);
  assert.strictEqual(L.search(h, '   ').length, L.entries(h).length);
  assert.ok(L.search(h, '제출 마감').every((x) => x.text.includes('제출') && x.text.includes('마감')));
});

const at = (hh, mm, ss = 0) => new Date(2026, 0, 1, hh, mm, ss);
test('scheduleStatus 세션 전·중·후·마감 이후', () => {
  const s = h.schedule;
  assert.deepStrictEqual(L.scheduleStatus(s, at(13, 0)), { phase: 'before', remainingSec: 3600 });
  const d = L.scheduleStatus(s, at(14, 10));
  assert.strictEqual(d.phase, 'during'); assert.strictEqual(d.slot, 'work'); assert.strictEqual(d.slotRemainingSec, 30 * 60);
  assert.strictEqual(L.scheduleStatus(s, at(14, 45)).slot, 'check');
  assert.strictEqual(L.scheduleStatus(s, at(16, 59, 59)).phase, 'during');
  assert.deepStrictEqual(L.scheduleStatus(s, at(17, 0)), { phase: 'after', remainingSec: 1800 });
  assert.strictEqual(L.scheduleStatus(s, at(17, 30)).phase, 'closed');
  assert.strictEqual(L.scheduleStatus(s, at(17, 30)).remainingSec, null);
});

test('validate 정상·누락', () => {
  assert.strictEqual(L.validate(h).ok, true);
  assert.strictEqual(L.validate(ex).ok, true);
  const bad = JSON.parse(JSON.stringify(h)); delete bad.faq; delete bad.scoreNote;
  const r = L.validate(bad);
  assert.strictEqual(r.ok, false); assert.ok(r.errors.includes('faq') && r.errors.includes('scoreNote'));
  const bad2 = JSON.parse(JSON.stringify(h)); bad2.schedule.deadline = '25:99';
  assert.ok(L.validate(bad2).errors.includes('schedule.deadline'));
  assert.strictEqual(L.validate(null).ok, false);
  assert.strictEqual(L.validate({}).ok, false);
});

test('example2는 교체 가능: 제목·검색 입력이 다름', () => {
  assert.notStrictEqual(ex.title, h.title);
  assert.notDeepStrictEqual(L.entries(ex), L.entries(h));
  assert.ok(L.search(ex, '최대 3명').length > 0);
  assert.strictEqual(L.search(h, '최대 3명').length, 0);
});

test('resolveDataPath는 data/*.json만 허용', () => {
  assert.strictEqual(L.resolveDataPath(null, 'data/hackathon.json'), 'data/hackathon.json');
  assert.strictEqual(L.resolveDataPath('data/example2.json', 'x'), 'data/example2.json');
  ['http://evil.com/a.json', '//evil.com/data/a.json', '../data/a.json', 'data/../a.json', '/data/a.json', 'data/a.txt', 'data/x/a.json'].forEach((p) =>
    assert.strictEqual(L.resolveDataPath(p, 'x'), null, p));
});
