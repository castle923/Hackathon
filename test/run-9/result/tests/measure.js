const fs = require('fs');
const path = require('path');
const L = require('../logic.js');
const d = JSON.parse(fs.readFileSync(path.join(__dirname, '..', 'data', 'hackathon.json'), 'utf8'));
const total = L.entries(d).reduce((n, e) => n + e.text.length, 0);
const qs = [
  ['제출 마감 시각', '제출 마감'],
  ['점수 계산식', '×'],
  ['금지 사항', '금지'],
  ['17시 이후 가능한 일', '17:00 이후'],
  ['사람 확인 시간', '사람 확인'],
];
console.log('질문 | 검색어 | 전체 글자 수 | 결과 항목 수 | 결과 글자 수');
for (const [q, k] of qs) {
  const hits = L.search(d, k);
  console.log([q, k, total, hits.length, hits.reduce((n, e) => n + e.text.length, 0)].join(' | '));
}
