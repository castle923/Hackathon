(function () {
  const L = window.Logic;
  const $ = (id) => document.getElementById(id);
  const DEF = 'data/hackathon.json';
  const hms = (s) => [Math.floor(s / 3600), Math.floor(s / 60) % 60, s % 60].map((n) => String(n).padStart(2, '0')).join(':');

  function fail(msg) {
    $('title').textContent = '안내서를 표시할 수 없습니다';
    $('error').textContent = msg;
    $('error').hidden = false;
  }

  function renderList(data) {
    const box = $('sections');
    box.replaceChildren();
    const q = $('q').value;
    const hits = L.search(data, q);
    $('empty').hidden = hits.length > 0;
    const groups = new Map();
    hits.forEach((h) => { if (!groups.has(h.section)) groups.set(h.section, []); groups.get(h.section).push(h.text); });
    groups.forEach((items, name) => {
      const s = document.createElement('section');
      const h = document.createElement('h2'); h.textContent = name;
      const ul = document.createElement('ul');
      items.forEach((t) => { const li = document.createElement('li'); li.textContent = t; ul.append(li); });
      s.append(h, ul); box.append(s);
    });
  }

  const LABEL = { before: '세션 시작 전', during: '세션 진행 중', after: '세션 종료, 제출 마감 전', closed: '제출 마감 이후' };
  const NEXT = { before: '세션 시작까지', during: '세션 종료까지', after: '제출 마감까지' };
  function tick(data) {
    const r = L.scheduleStatus(data.schedule, new Date());
    let t = LABEL[r.phase];
    if (r.slot) t += ' (' + (r.slot === 'work' ? '작업 시간' : '사람 확인 시간') + ', 구간 종료까지 ' + hms(r.slotRemainingSec) + ')';
    if (r.remainingSec != null) t += ' · ' + NEXT[r.phase] + ' ' + hms(r.remainingSec);
    $('status').textContent = t;
  }

  async function main() {
    const path = L.resolveDataPath(new URLSearchParams(location.search).get('data'), DEF);
    if (!path) return fail('data 값은 data/ 아래 .json 상대 경로만 허용됩니다.');
    let data;
    try {
      const res = await fetch(path);
      if (!res.ok) throw new Error('HTTP ' + res.status);
      data = await res.json();
    } catch (e) { return fail('데이터를 불러오지 못했습니다: ' + path + ' (' + e.message + ')'); }
    const v = L.validate(data);
    if (!v.ok) return fail('필수 필드 누락 또는 형식 오류: ' + v.errors.join(', '));

    document.title = data.title;
    $('title').textContent = data.title;
    $('scoreNote').textContent = data.scoreNote;
    $('content').hidden = false;
    renderList(data);
    $('q').addEventListener('input', () => renderList(data));
    tick(data); setInterval(() => tick(data), 1000);
    $('calc').addEventListener('submit', (e) => {
      e.preventDefault();
      const [a, b, c, d] = ['a', 'b', 'c', 'd'].map((k) => { const s = $(k).value.trim(); return s === '' ? NaN : Number(s); });
      const r = L.score(a, b, c, d);
      $('result').textContent = r.ok ? '총점 = (' + a + ' + ' + b + ' + ' + c + ') × ' + d + ' = ' + r.value : '오류: ' + r.error;
    });
  }
  main();
})();
