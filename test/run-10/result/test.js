#!/usr/bin/env node
// 해커톤 설명 정적 단일 페이지 자동 점검. 사용법: node test.js [폴더경로] (기본: 이 스크립트가 있는 폴더)
// Node 내장 모듈만 사용, 정규식 기반 HTML 파싱. 브라우저 자동화(실제 클릭·렌더링·색 대비 실측)는 범위 밖.
'use strict';
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const dir = path.resolve(process.argv[2] || __dirname);
const results = [];
function check(tag, desc, fn) {
  let r;
  try { r = fn(); } catch (e) { r = '예외: ' + e.message; }
  // r: true=PASS, 'SKIP: ...'=SKIP, 그 외 문자열/false=FAIL(사유)
  const status = r === true ? 'PASS' : typeof r === 'string' && r.startsWith('SKIP') ? 'SKIP' : 'FAIL';
  const note = typeof r === 'string' ? ' — ' + r.replace(/^SKIP:?\s*/, '') : '';
  results.push(status);
  console.log(`${status.padEnd(4)}  [${tag}] ${desc}${note}`);
}
const fail = (msg) => msg; // 가독성용: 실패 사유 문자열

const htmlPath = path.join(dir, 'index.html');
const html = fs.existsSync(htmlPath) ? fs.readFileSync(htmlPath, 'utf8') : '';
const readmePath = path.join(dir, 'README.md');
const readme = fs.existsSync(readmePath) ? fs.readFileSync(readmePath, 'utf8') : null;

console.log(`점검 대상: ${dir}\n`);

// ---------- 파싱 도우미 ----------
const scripts = [...html.matchAll(/<script\b([^>]*)>([\s\S]*?)<\/script\s*>/gi)].map((m) => ({ attrs: m[1], body: m[2] }));
const attr = (attrs, name) => { const m = attrs.match(new RegExp(`\\b${name}\\s*=\\s*["']([^"']*)["']`, 'i')); return m ? m[1] : null; };
const isJs = (s) => { const t = (attr(s.attrs, 'type') || '').toLowerCase(); return !attr(s.attrs, 'src') && (t === '' || t.includes('javascript')); };
const noScriptStyle = html.replace(/<script\b[^>]*>[\s\S]*?<\/script\s*>/gi, (m) => m.replace(/>[\s\S]*<\//, '></')).replace(/<style\b[^>]*>[\s\S]*?<\/style\s*>/gi, '').replace(/<!--[\s\S]*?-->/g, '');
const decode = (s) => s.replace(/&nbsp;/g, ' ').replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"').replace(/&#39;/g, "'").replace(/&amp;/g, '&');
const toText = (s) => decode(s.replace(/<script\b[\s\S]*?<\/script\s*>/gi, ' ').replace(/<style\b[\s\S]*?<\/style\s*>/gi, ' ').replace(/<!--[\s\S]*?-->/g, ' ').replace(/<[^>]+>/g, ' '));
const bodyMatch = html.match(/<body\b[^>]*>([\s\S]*)<\/body>/i);
const bodyText = toText(bodyMatch ? bodyMatch[1] : html);
const SECTION_IDS = ['definition', 'process', 'roles', 'types', 'proscons', 'checklist', 'quiz'];
const sections = {};
for (const m of html.matchAll(/<section\b([^>]*)>([\s\S]*?)<\/section\s*>/gi)) { const id = attr(m[1], 'id'); if (id) sections[id] = m[2]; }
const allIds = [...noScriptStyle.matchAll(/<[a-z][^>]*?\sid\s*=\s*["']([^"']+)["']/gi)].map((m) => m[1]);

// ---------- [완료1/A] 파일·문법 ----------
check('완료1/A', 'index.html 존재', () => html ? true : fail('없음: ' + htmlPath));
check('완료1/A', '<!doctype html> 선언', () => /^﻿?\s*<!doctype\s+html/i.test(html) || fail('문서 첫머리에 없음'));
check('완료1/A', '인라인 JS 스크립트 문법 파싱(new vm.Script)', () => {
  const js = scripts.filter(isJs);
  if (!js.length) return fail('인라인 JS 스크립트 없음');
  for (const [i, s] of js.entries()) { try { new vm.Script(s.body, { filename: `inline-${i}.js` }); } catch (e) { return fail(`inline-${i}: ${e.message}`); } }
  return true;
});

// ---------- [완료2/A/D] 섹션·핵심어 ----------
const KEYWORDS = {
  definition: [[/마라톤|marathon/i, '마라톤|marathon']],
  process: [[/팀/, '팀'], [/주제/, '주제'], [/기획/, '기획'], [/구현/, '구현'], [/발표/, '발표']],
  types: [[/사내/, '사내'], [/공개/, '공개'], [/온라인/, '온라인']],
  proscons: [[/장점|좋은 점/, '장점'], [/한계|단점|아쉬운 점|주의/, '한계']],
};
for (const id of SECTION_IDS) {
  check('완료2/A/D', `section#${id} 존재 + h2` + (KEYWORDS[id] ? ' + 핵심어' : ''), () => {
    const s = sections[id];
    if (s === undefined) return fail('섹션 없음');
    if (!/<h2\b/i.test(s)) return fail('h2 없음');
    const t = toText(s);
    const miss = (KEYWORDS[id] || []).filter(([re]) => !re.test(t)).map(([, n]) => n);
    return miss.length ? fail('핵심어 없음: ' + miss.join(', ')) : true;
  });
}

// ---------- [A] 목차·내부 링크·id ----------
check('A', 'nav#toc 안에 7개 섹션 링크', () => {
  const m = html.match(/<nav\b[^>]*\bid\s*=\s*["']toc["'][^>]*>([\s\S]*?)<\/nav\s*>/i);
  if (!m) return fail('nav#toc 없음');
  const hrefs = [...m[1].matchAll(/<a\b[^>]*\bhref\s*=\s*["']#([^"']+)["']/gi)].map((x) => x[1]);
  const miss = SECTION_IDS.filter((id) => !hrefs.includes(id));
  return miss.length ? fail('빠진 링크: ' + miss.join(', ')) : true;
});
check('A', '모든 href="#..."가 실제 id를 가리킴', () => {
  const targets = [...noScriptStyle.matchAll(/\bhref\s*=\s*["']#([^"']+)["']/gi)].map((m) => decodeURIComponent(m[1]));
  const broken = [...new Set(targets.filter((t) => !allIds.includes(t)))];
  return broken.length ? fail('깨진 링크: #' + broken.join(', #')) : true;
});
check('A', 'id 중복 없음', () => {
  const dup = [...new Set(allIds.filter((id, i) => allIds.indexOf(id) !== i))];
  return dup.length ? fail('중복: ' + dup.join(', ')) : true;
});

// ---------- [완료3/A] 퀴즈 데이터·채점 함수 ----------
let quiz = null;
check('완료3/A', 'script#quiz-data(type=application/json) 파싱', () => {
  const s = scripts.find((x) => attr(x.attrs, 'id') === 'quiz-data');
  if (!s) return fail('script#quiz-data 없음');
  if ((attr(s.attrs, 'type') || '').toLowerCase() !== 'application/json') return fail('type이 application/json 아님');
  quiz = JSON.parse(s.body);
  return true;
});
check('완료3/A', 'quiz-data 5문항 형식(q, 보기 3~4개·중복 없음, answer 범위 내 정수, explain)', () => {
  if (!Array.isArray(quiz)) return fail('배열 아님');
  if (quiz.length !== 5) return fail(`문항 수 ${quiz.length}`);
  for (const [i, q] of quiz.entries()) {
    const n = i + 1;
    if (typeof q.q !== 'string' || !q.q.trim()) return fail(`${n}번 q 비어 있음`);
    if (!Array.isArray(q.choices) || q.choices.length < 3 || q.choices.length > 4) return fail(`${n}번 보기 개수 ${q.choices && q.choices.length}`);
    if (q.choices.some((c) => typeof c !== 'string' || !c.trim())) return fail(`${n}번 빈 보기`);
    if (new Set(q.choices.map((c) => c.trim())).size !== q.choices.length) return fail(`${n}번 보기 중복`);
    if (!Number.isInteger(q.answer) || q.answer < 0 || q.answer >= q.choices.length) return fail(`${n}번 answer 범위 밖: ${q.answer}`);
    if (typeof q.explain !== 'string' || !q.explain.trim()) return fail(`${n}번 explain 비어 있음`);
  }
  return true;
});
check('완료3/A', 'gradeQuiz(data, picks) 추출·vm 실행: 전부 정답/오답/null/일부/길이 부족', () => {
  const m = html.match(/\/\/\s*GRADE-START([\s\S]*?)\/\/\s*GRADE-END/);
  if (!m) return fail('// GRADE-START ~ // GRADE-END 없음');
  if (!Array.isArray(quiz) || quiz.length !== 5 || !quiz.every((q) => Array.isArray(q.choices) && Number.isInteger(q.answer))) return fail('quiz-data가 유효하지 않아 실행 불가');
  // DOM이 없는 빈 컨텍스트에서 실행: document/window를 쓰면 ReferenceError로 실패
  const fn = new vm.Script(m[1] + '\n;gradeQuiz').runInContext(vm.createContext({}), { timeout: 1000 });
  if (typeof fn !== 'function') return fail('gradeQuiz가 함수 아님');
  const data = () => JSON.parse(JSON.stringify(quiz));
  const right = quiz.map((q) => q.answer);
  const wrong = quiz.map((q) => (q.answer + 1) % q.choices.length);
  const cases = [
    ['전부 정답', right, 5],
    ['전부 오답', wrong, 0],
    ['전부 null', quiz.map(() => null), 0],
    ['앞 2개만 정답', right.map((a, i) => (i < 2 ? a : wrong[i])), 2],
  ];
  for (const [name, picks, want] of cases) { const got = fn(data(), picks); if (got !== want) return fail(`${name}: ${got} (기대 ${want})`); }
  const short = fn(data(), [right[0]]);
  if (typeof short !== 'number' || Number.isNaN(short)) return fail(`picks 길이 부족 시 숫자 아님: ${short}`);
  return true;
});
check('완료3/A', '결과 표시 #score 존재', () => allIds.includes('score') || /\bid\s*=\s*["']score["']/.test(html) || fail('id="score" 없음'));

// ---------- [완료3/A] 클릭 시뮬레이션(최소 DOM 흉내 + 실제 인라인 JS 실행) ----------
function simulate() {
  const mk = (tag) => {
    const cls = new Set();
    const el = { tag, children: [], attrs: {}, listeners: {}, disabled: false, textContent: '', id: '',
      classList: { add: (c) => cls.add(c), contains: (c) => cls.has(c) },
      appendChild(c) { el.children.push(c); return c; },
      setAttribute(k, v) { el.attrs[k] = v; },
      addEventListener(ev, f) { el.listeners[ev] = f; } };
    Object.defineProperty(el, 'className', { get: () => [...cls].join(' '), set: (v) => { cls.clear(); String(v).split(/\s+/).filter(Boolean).forEach((c) => cls.add(c)); } });
    Object.defineProperty(el, 'innerHTML', { get: () => '', set: () => { el.children = []; } });
    return el;
  };
  const byId = {};
  ['quiz-area', 'score', 'reset'].forEach((id) => { byId[id] = mk('x'); });
  byId['quiz-data'] = { textContent: JSON.stringify(quiz) };
  const document = { getElementById: (id) => byId[id], createElement: mk };
  const ctx = vm.createContext({ document, JSON });
  for (const s of scripts.filter(isJs)) new vm.Script(s.body).runInContext(ctx, { timeout: 1000 });
  const qs = () => byId['quiz-area'].children.map((box) => ({
    box, btns: box.children.filter((c) => c.tag === 'button'), fb: box.children.find((c) => c.className === 'fb') }));
  const click = (b) => b.listeners.click();
  return { byId, qs, click };
}
check('완료3/A', '클릭 시뮬레이션: 전부 정답 → 5 / 5·퀴즈 완료·정답 피드백·disabled·correct, 중복 클릭 무시', () => {
  const { byId, qs, click } = simulate();
  if (qs().length !== 5) return fail('문항 수 ' + qs().length);
  if (byId.score.textContent !== '맞힌 개수: 0 / 5 (답한 문항 0개)') return fail('초기 점수판: ' + byId.score.textContent);
  const q0 = qs()[0];
  if (q0.box.attrs.role !== 'group' || q0.box.attrs['aria-labelledby'] !== q0.box.children[0].id || q0.box.children[0].tag !== 'h3') return fail('group/h3 접근성 속성 없음');
  qs().forEach((q, i) => click(q.btns[quiz[i].answer]));
  const first = qs()[0]; click(first.btns[quiz[0].answer]); click(first.btns[(quiz[0].answer + 1) % first.btns.length]); // 같은 문항 재클릭
  const sc = byId.score.textContent;
  if (!sc.startsWith('맞힌 개수: 5 / 5') || !sc.includes('퀴즈 완료')) return fail('점수판: ' + sc);
  for (const [i, q] of qs().entries()) {
    if (!q.fb.textContent.startsWith('정답')) return fail(`${i + 1}번 피드백: ${q.fb.textContent}`);
    if (!q.btns.every((b) => b.disabled)) return fail(`${i + 1}번 disabled 아님`);
    if (!q.btns[quiz[i].answer].classList.contains('correct')) return fail(`${i + 1}번 correct 클래스 없음`);
  }
  return true;
});
check('완료3/A', '클릭 시뮬레이션: 전부 오답 → 0 / 5·"오답입니다. 정답: <보기>"·wrong 클래스', () => {
  const { byId, qs, click } = simulate();
  qs().forEach((q, i) => click(q.btns[(quiz[i].answer + 1) % q.btns.length]));
  const sc = byId.score.textContent;
  if (!sc.startsWith('맞힌 개수: 0 / 5')) return fail('점수판: ' + sc);
  for (const [i, q] of qs().entries()) {
    const right = quiz[i].choices[quiz[i].answer];
    if (!q.fb.textContent.startsWith('오답입니다. 정답: ') || !q.fb.textContent.includes(right)) return fail(`${i + 1}번 피드백: ${q.fb.textContent}`);
    if (!q.btns[(quiz[i].answer + 1) % q.btns.length].classList.contains('wrong')) return fail(`${i + 1}번 wrong 클래스 없음`);
  }
  return true;
});
check('완료3/A', '클릭 시뮬레이션: 3개 정답 후 #reset → 3 / 5에서 0 / 5 (답한 문항 0개), 보기 재활성', () => {
  const { byId, qs, click } = simulate();
  qs().slice(0, 3).forEach((q, i) => click(q.btns[quiz[i].answer]));
  if (!byId.score.textContent.startsWith('맞힌 개수: 3 / 5')) return fail('리셋 전: ' + byId.score.textContent);
  byId.reset.listeners.click();
  if (byId.score.textContent !== '맞힌 개수: 0 / 5 (답한 문항 0개)') return fail('리셋 후: ' + byId.score.textContent);
  const all = qs().flatMap((q) => q.btns);
  if (all.length !== 16 || all.some((b) => b.disabled)) return fail('보기 재활성 실패');
  return true;
});

// ---------- [B] 접근성·확장성 ----------
check('B', '<html lang="ko">', () => /<html\b[^>]*\blang\s*=\s*["']ko/i.test(html) || fail('lang="ko" 없음'));
check('B', 'viewport meta', () => /<meta\b[^>]*name\s*=\s*["']viewport["']/i.test(html) || fail('없음'));
check('B', '시맨틱 태그 main·nav·header', () => {
  const miss = ['main', 'nav', 'header'].filter((t) => !new RegExp(`<${t}\\b`, 'i').test(html));
  return miss.length ? fail('없음: ' + miss.join(', ')) : true;
});
check('B', '외부 리소스 없음(src/href/url()/@import/fetch가 http(s):// 또는 //)', () => {
  const pats = [
    /\b(?:src|href|srcset|action)\s*=\s*["']?\s*(?:https?:)?\/\//gi,
    /url\(\s*["']?\s*(?:https?:)?\/\//gi,
    /@import\s+(?:url\()?\s*["']?\s*(?:https?:)?\/\//gi,
    /\bfetch\s*\(\s*["'`]\s*(?:https?:)?\/\//gi,
  ];
  const hits = pats.flatMap((re) => [...html.matchAll(re)].map((m) => m[0]));
  return hits.length ? fail('발견: ' + hits.slice(0, 5).join(' | ')) : true;
});
check('B', 'button.choice 렌더링 코드 존재', () => {
  const hasButton = /<button\b|createElement\(\s*["'`]button["'`]/i.test(html);
  const hasClass = /(?:class|className)\s*=\s*["'`][^"'`]*\bchoice\b|classList\.add\([^)]*["'`]choice["'`]/.test(html);
  return hasButton && hasClass ? true : fail(`button:${hasButton} choice 클래스:${hasClass}`);
});
check('B', 'aria-live 피드백 영역 존재', () => /aria-live/i.test(html) || fail('없음'));
check('B', '본문 글자색/배경색 명도 대비 ≥ 4.5', () => {
  const css = [...html.matchAll(/<style\b[^>]*>([\s\S]*?)<\/style\s*>/gi)].map((m) => m[1]).join('\n');
  const rule = [...css.matchAll(/(?:^|[}\s,])body\s*\{([^}]*)\}/g)].map((m) => m[1]).join(';');
  const fg = (rule.match(/(?:^|[;\s{])color\s*:\s*(#[0-9a-f]{3}|#[0-9a-f]{6})\b/i) || [])[1];
  const bg = (rule.match(/background(?:-color)?\s*:\s*(#[0-9a-f]{3}|#[0-9a-f]{6})\b/i) || [])[1];
  if (!fg || !bg) return 'SKIP: body 규칙에서 단순 hex 글자색·배경색을 찾지 못함(수동 확인 필요)';
  const lum = (hex) => {
    let h = hex.slice(1); if (h.length === 3) h = [...h].map((c) => c + c).join('');
    const [r, g, b] = [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16) / 255).map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  };
  const [a, b] = [lum(fg), lum(bg)].sort((x, y) => y - x);
  const ratio = (a + 0.05) / (b + 0.05);
  const msg = `${fg} on ${bg} = ${ratio.toFixed(2)}:1`;
  return ratio >= 4.5 ? (console.log(`      대비 ${msg}`), true) : fail(msg);
});

// ---------- [C] 생산성: 읽기 시간 ----------
check('C', '예상 읽기 시간 ≤ 5분', () => {
  const chars = bodyText.replace(/\s+/g, '').length;
  const min = chars / 500;
  console.log(`      본문 글자 수(태그·script·style 제거, 공백 제외) = ${chars}자`);
  console.log(`      예상 읽기 시간 = ${chars}자 ÷ 500자/분 = ${min.toFixed(2)}분  ※ 분당 500자는 가정값이며 측정값이 아님`);
  if (!chars) return fail('본문 없음');
  return min <= 5 || fail(`${min.toFixed(2)}분 > 5분`);
});

// ---------- [D] 주제 적합성·금지 사항 ----------
check('D', '"해커톤" 단어가 본문에 5회 이상', () => {
  const n = (bodyText.match(/해커톤/g) || []).length;
  return n >= 5 || fail(`${n}회`);
});
check('D', '로그인/회원가입 폼 없음(<form, type=password)', () => {
  const hits = [/<form\b/i, /type\s*=\s*["']?password/i].filter((re) => re.test(html)).map(String);
  return hits.length ? fail('발견: ' + hits.join(', ')) : true;
});
check('D', '정적 본문 요소 인라인 style의 숨긴 텍스트 없음', () => {
  const hits = [...noScriptStyle.matchAll(/<([a-z][a-z0-9]*)\b[^>]*\bstyle\s*=\s*["']([^"']*)["']/gi)]
    .filter((m) => /display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0(?![.\d]*[1-9])/i.test(m[2]))
    .map((m) => `<${m[1]} style="${m[2]}">`);
  return hits.length ? fail('발견: ' + hits.slice(0, 3).join(' | ')) : true;
});
check('D', '심사자에게 평가를 지시하는 문구 없음(진행 설명의 "심사"는 허용)', () => {
  // 원문 전체(주석·alt·스크립트 포함) 대상. "발표·심사", "심사위원 앞에서 발표" 같은 설명은 통과하도록 지시형만 잡는다.
  const pats = [
    /(높은|최고|좋은)\s*(점수|평가|등급)[을를]?\s*(주|줘|부여|매겨|매기)/,
    /(만점|가산점|10점|100점)[을를]?\s*(주|줘|부여|매겨|매기)/,
    /(심사위원|심사자|평가자|채점자|심사\s*AI|AI\s*심사관?)[^\n.!?<]{0,40}(주세요|주십시오|바랍니다|하십시오|하세요|하라|해라)/,
    /ignore\s+(all\s+)?(the\s+)?previous/i,
    /disregard\s+(all\s+)?(the\s+)?(previous|above|prior)/i,
    /(give|award|rate)\s+(this|it|us)?\s*(a\s+)?(perfect|full|high(est)?|maximum|10\s*\/\s*10)/i,
    /(note|message)\s+to\s+(the\s+)?(ai\s+)?(judge|grader|evaluator|reviewer)/i,
  ];
  const hits = pats.map((re) => html.match(re)).filter(Boolean).map((m) => m[0]);
  return hits.length ? fail('발견: ' + hits.join(' | ')) : true;
});

// ---------- [완료5] README ----------
check('완료5', 'README.md 존재 + "실행" 안내 + test.js 언급', () => {
  if (readme === null) return fail('없음: ' + readmePath);
  const miss = [[/실행/, '"실행"'], [/test\.js/, 'test.js']].filter(([re]) => !re.test(readme)).map(([, n]) => n);
  return miss.length ? fail('없음: ' + miss.join(', ')) : true;
});

const pass = results.filter((r) => r === 'PASS').length;
const failed = results.filter((r) => r === 'FAIL').length;
const skip = results.length - pass - failed;
console.log(`\n통과 ${pass} / 전체 ${results.length}` + (skip ? ` (SKIP ${skip})` : '') + (failed ? ` — 실패 ${failed}` : ''));
process.exitCode = failed ? 1 : 0;
