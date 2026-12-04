// 실행: node test.js  (의존성 없음)
const fs = require('fs');
const path = require('path');
const assert = require('assert');
const html = fs.readFileSync(path.join(__dirname, 'index.html'), 'utf8');
let pass = 0;
const ok = (cond, msg) => { assert(cond, 'FAIL: ' + msg); pass++; console.log('PASS', msg); };

// 1) 7개 섹션 존재
const sections = ['definition', 'process', 'roles', 'types', 'pros-cons', 'checklist', 'quiz'];
sections.forEach(id => ok(html.includes(`<section id="${id}">`), `섹션 #${id} 존재`));

// 2) 내부 링크가 모두 실제 id를 가리킴
const ids = new Set([...html.matchAll(/\sid="([^"]+)"/g)].map(m => m[1]));
const hrefs = [...html.matchAll(/href="#([^"]+)"/g)].map(m => m[1]);
ok(hrefs.length >= 7 && hrefs.every(h => ids.has(h)), `내부 링크 ${hrefs.length}개 모두 유효`);

// 3) 외부 요청 없음
ok(!/(src|href)="(https?:)?\/\//.test(html), '외부 리소스(CDN 등) 참조 없음');

// 4) 퀴즈 데이터 5문항, 정답 인덱스 유효
const data = JSON.parse(html.match(/<script id="quiz-data" type="application\/json">([\s\S]*?)<\/script>/)[1]);
ok(data.length === 5, '퀴즈 5문항');
ok(data.every(d => d.choices[d.answer] !== undefined && d.explain), '모든 문항의 정답·해설 유효');

// 5) 채점 로직: 최소 DOM 흉내로 실제 스크립트를 실행해 클릭 시뮬레이션
function run(pickFn) {
  const els = {};
  const mk = (tag) => ({ tag, children: [], attrs: {}, textContent: '', disabled: false, listeners: {},
    classList: { s: new Set(), add(c) { this.s.add(c); }, contains(c) { return this.s.has(c); } },
    appendChild(c) { this.children.push(c); }, setAttribute(k, v) { this.attrs[k] = v; },
    addEventListener(t, f) { this.listeners[t] = f; } });
  els['quiz-data'] = { textContent: JSON.stringify(data) };
  els['quiz-list'] = mk('div'); els['score'] = mk('p');
  const document = { getElementById: id => els[id], createElement: mk };
  const code = html.match(/<script>([\s\S]*?)<\/script>/)[1];
  new Function('document', code)(document);
  const boxes = els['quiz-list'].children;
  boxes.forEach((box, i) => {
    const btns = box.children.filter(c => c.tag === 'button');
    const j = pickFn(i);
    btns[j].listeners.click();
    btns[j].listeners.click && btns.forEach(b => assert(b.disabled, 'answered buttons disabled'));
    const fb = box.children.find(c => c.className === 'fb').textContent;
    assert(fb.startsWith(j === data[i].answer ? '정답' : '오답'), 'feedback text');
    assert(btns[data[i].answer].classList.contains('correct'), 'correct choice highlighted');
  });
  return els['score'].textContent;
}
const allRight = run(i => data[i].answer);
ok(allRight.startsWith('맞힌 개수: 5 / 5') && allRight.includes('퀴즈 완료'), `전부 정답 → "${allRight}"`);
const allWrong = run(i => (data[i].answer + 1) % data[i].choices.length);
ok(allWrong.startsWith('맞힌 개수: 0 / 5'), `전부 오답 → "${allWrong}"`);
const mixed = run(i => (i < 3 ? data[i].answer : (data[i].answer + 1) % 4));
ok(mixed.startsWith('맞힌 개수: 3 / 5'), `3개 정답 → "${mixed}"`);

// 6) 읽기 시간 측정: <main> 본문의 공백 제외 글자 수 (퀴즈 문항은 JS로 그려지므로 제외)
const mainText = html.match(/<main>([\s\S]*?)<\/main>/)[1].replace(/<[^>]+>/g, '').replace(/\s+/g, '');
const chars = mainText.length;
console.log(`본문 글자 수(공백 제외): ${chars}자, 분당 500자 기준 예상 읽기 시간: ${(chars / 500).toFixed(1)}분`);
console.log(`\n${pass}개 점검 모두 통과`);
