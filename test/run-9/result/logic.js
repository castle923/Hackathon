(function (root, f) { if (typeof module === 'object' && module.exports) module.exports = f(); else root.Logic = f(); })(this, function () {
  const HM = /^([01]\d|2[0-3]):[0-5]\d$/;
  const toMin = (s) => { const [h, m] = s.split(':').map(Number); return h * 60 + m; };
  const isStr = (v) => typeof v === 'string' && v.trim() !== '';
  const isArr = (v) => Array.isArray(v);

  // 쿼리 값은 data/*.json 상대 경로만 허용 (그 외는 null)
  function resolveDataPath(q, def) {
    if (q == null || q === '') return def;
    return /^data\/[A-Za-z0-9_-]+\.json$/.test(q) ? q : null;
  }

  function validate(d) {
    const e = [];
    if (!d || typeof d !== 'object') return { ok: false, errors: ['데이터가 객체가 아님'] };
    if (!isStr(d.title)) e.push('title');
    ['overview', 'rules', 'prohibited', 'submission', 'faq', 'criteria'].forEach((k) => { if (!isArr(d[k])) e.push(k); });
    if (!isStr(d.scoreNote)) e.push('scoreNote');
    const s = d.schedule;
    if (!s || typeof s !== 'object') e.push('schedule');
    else {
      ['start', 'end', 'deadline'].forEach((k) => { if (!HM.test(s[k] || '')) e.push('schedule.' + k); });
      if (!isArr(s.items)) e.push('schedule.items');
    }
    if (isArr(d.criteria)) {
      if (!d.criteria.length) e.push('criteria(빈 배열)');
      d.criteria.forEach((c, i) => { if (!c || !isStr(c.id) || !isStr(c.name) || !isStr(c.desc)) e.push('criteria[' + i + ']'); });
    }
    if (isArr(d.faq)) d.faq.forEach((f, i) => { if (!f || !isStr(f.q) || !isStr(f.a)) e.push('faq[' + i + ']'); });
    return { ok: e.length === 0, errors: e };
  }

  // 검색 대상 항목 전체: [{section, text}]
  function entries(d) {
    const out = [];
    const add = (section, text) => out.push({ section, text });
    d.overview.forEach((t) => add('개요', t));
    d.schedule.items.forEach((i) => add('일정', i.time + ' ' + i.text));
    d.rules.forEach((t) => add('규칙', t));
    d.prohibited.forEach((t) => add('금지 사항', t));
    d.criteria.forEach((c) => add('심사 기준', c.id + '. ' + c.name + ': ' + c.desc));
    add('심사 기준', d.scoreNote);
    d.submission.forEach((t) => add('제출 방법', t));
    d.faq.forEach((f) => add('FAQ', f.q + ' ' + f.a));
    return out;
  }

  // 공백 구분 키워드를 모두 포함하는 항목만 (대소문자 무시). 빈 검색어는 전체.
  function search(d, query) {
    const all = entries(d);
    const toks = String(query || '').toLowerCase().split(/\s+/).filter(Boolean);
    if (!toks.length) return all;
    return all.filter((x) => toks.every((t) => (x.section + ' ' + x.text).toLowerCase().includes(t)));
  }

  // phase: before | during | after | closed. remainingSec: 다음 경계까지(closed는 null).
  // during이면 slot: work | check (sessionMin 작업 + breakMin 확인 반복)
  function scheduleStatus(s, now) {
    const sec = now.getHours() * 3600 + now.getMinutes() * 60 + now.getSeconds();
    const st = toMin(s.start) * 60, en = toMin(s.end) * 60, dl = toMin(s.deadline) * 60;
    if (sec < st) return { phase: 'before', remainingSec: st - sec };
    if (sec < en) {
      const r = { phase: 'during', remainingSec: en - sec };
      const w = (s.sessionMin || 0) * 60, b = (s.breakMin || 0) * 60;
      if (w && b) {
        const o = (sec - st) % (w + b);
        r.slot = o < w ? 'work' : 'check';
        r.slotRemainingSec = o < w ? w - o : w + b - o;
      }
      return r;
    }
    if (sec < dl) return { phase: 'after', remainingSec: dl - sec };
    return { phase: 'closed', remainingSec: null };
  }

  // 입력은 number만. 거부 시 {ok:false,error}
  function score(a, b, c, d) {
    const num = (v) => typeof v === 'number' && Number.isFinite(v);
    if (![a, b, c, d].every(num)) return { ok: false, error: '숫자만 입력할 수 있습니다.' };
    if (a < 0 || b < 0 || c < 0) return { ok: false, error: 'A·B·C는 0 이상이어야 합니다.' };
    if (d < 1 || d > 10) return { ok: false, error: 'D는 1~10 사이여야 합니다.' };
    return { ok: true, value: (a + b + c) * d };
  }

  return { validate, search, entries, scheduleStatus, score, resolveDataPath };
});
