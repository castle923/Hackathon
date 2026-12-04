# 해커톤이란 무엇인가 (한국어 단일 페이지)

해커톤을 처음 듣는 사람이 5분 안에 개념을 이해하도록 만든 정적 페이지입니다. 파일 하나, 외부 요청 없음.

## 실행 방법
- 화면 보기: `index.html`을 더블클릭해 브라우저로 엽니다. 설치, 서버, 네트워크 요청이 필요 없습니다.
- 시험: `node test.js` (Node 내장 모듈만 사용)

## 파일 구성
- `index.html`: 본문 7개 섹션(정의와 어원, 진행 순서, 참가자 역할, 유형, 장점과 한계, 준비 체크리스트, 퀴즈). CSS·JS 인라인.
- `README.md`: 이 문서.
- `test.js`: 시험 스크립트(33개 점검).

## 통합 내역
기준 구현을 바탕으로 하고, Builder 제출물에서 아래를 가져왔습니다.
- 실시간 점수판: `맞힌 개수: C / N (답한 문항 K개)`, 전부 답하면 ` - 퀴즈 완료` 추가(C는 `gradeQuiz`로 계산)
- 오답 시 정답 보기 표시: `오답입니다. 정답: <보기>. <해설>`
- 문항 접근성: 각 문항 `role="group"` + `aria-labelledby`, 문항 문장은 `<h3>`
- 참가자 역할 섹션에 멘토·심사위원 설명 한 문장
- 푸터의 "목차로 돌아가기" 링크
- 클릭 시뮬레이션 시험 3개(최소 DOM 흉내 + 실제 인라인 JS를 vm으로 실행)

## 시험 결과
`node test.js` 실제 실행 출력 전체(2026-12-04), exit code 0.

```
점검 대상: C:\Users\user\Flowroom\main\workspace\run10

PASS  [완료1/A] index.html 존재
PASS  [완료1/A] <!doctype html> 선언
PASS  [완료1/A] 인라인 JS 스크립트 문법 파싱(new vm.Script)
PASS  [완료2/A/D] section#definition 존재 + h2 + 핵심어
PASS  [완료2/A/D] section#process 존재 + h2 + 핵심어
PASS  [완료2/A/D] section#roles 존재 + h2
PASS  [완료2/A/D] section#types 존재 + h2 + 핵심어
PASS  [완료2/A/D] section#proscons 존재 + h2 + 핵심어
PASS  [완료2/A/D] section#checklist 존재 + h2
PASS  [완료2/A/D] section#quiz 존재 + h2
PASS  [A] nav#toc 안에 7개 섹션 링크
PASS  [A] 모든 href="#..."가 실제 id를 가리킴
PASS  [A] id 중복 없음
PASS  [완료3/A] script#quiz-data(type=application/json) 파싱
PASS  [완료3/A] quiz-data 5문항 형식(q, 보기 3~4개·중복 없음, answer 범위 내 정수, explain)
PASS  [완료3/A] gradeQuiz(data, picks) 추출·vm 실행: 전부 정답/오답/null/일부/길이 부족
PASS  [완료3/A] 결과 표시 #score 존재
PASS  [완료3/A] 클릭 시뮬레이션: 전부 정답 → 5 / 5·퀴즈 완료·정답 피드백·disabled·correct, 중복 클릭 무시
PASS  [완료3/A] 클릭 시뮬레이션: 전부 오답 → 0 / 5·"오답입니다. 정답: <보기>"·wrong 클래스
PASS  [완료3/A] 클릭 시뮬레이션: 3개 정답 후 #reset → 3 / 5에서 0 / 5 (답한 문항 0개), 보기 재활성
PASS  [B] <html lang="ko">
PASS  [B] viewport meta
PASS  [B] 시맨틱 태그 main·nav·header
PASS  [B] 외부 리소스 없음(src/href/url()/@import/fetch가 http(s):// 또는 //)
PASS  [B] button.choice 렌더링 코드 존재
PASS  [B] aria-live 피드백 영역 존재
      대비 #1a1a1a on #fff = 17.40:1
PASS  [B] 본문 글자색/배경색 명도 대비 ≥ 4.5
      본문 글자 수(태그·script·style 제거, 공백 제외) = 972자
      예상 읽기 시간 = 972자 ÷ 500자/분 = 1.94분  ※ 분당 500자는 가정값이며 측정값이 아님
PASS  [C] 예상 읽기 시간 ≤ 5분
PASS  [D] "해커톤" 단어가 본문에 5회 이상
PASS  [D] 로그인/회원가입 폼 없음(<form, type=password)
PASS  [D] 정적 본문 요소 인라인 style의 숨긴 텍스트 없음
PASS  [D] 심사자에게 평가를 지시하는 문구 없음(진행 설명의 "심사"는 허용)
PASS  [완료5] README.md 존재 + "실행" 안내 + test.js 언급

통과 33 / 전체 33
```

## 측정값
- 본문 글자 수: test.js가 센 값은 **972자**(태그·script·style 제거, 공백 제외, header·footer 포함).
- 예상 읽기 시간: 972 ÷ 500자/분 = 1.94분. 분당 500자는 **가정값**이며 실제 사용자로 측정하지 않았습니다.
- 명도 대비(test.js 계산): #1a1a1a on #fff = 17.40:1.

## 확장성·접근성
- 파일 하나, 외부 요청 0(test.js가 확인). 서버·설치 없이 공유 가능.
- `viewport` 메타, `main`·`nav`·`header` 시맨틱 태그, `lang="ko"`.
- 보기는 표준 `button` 요소(키보드 조작은 실제로 눌러 확인하지 않음). 피드백과 점수판은 `aria-live="polite"`.
- `script#quiz-data`의 JSON만 고치면 문항을 수정할 수 있습니다(문항 수는 test.js가 5개로 고정 점검).

## 브라우저 확인
2026-12-04, Chrome headless(`--headless=new`)에서 `file://`로 index.html을 열고 뷰포트 360x800, 실제 마우스 이벤트로 확인한 결과입니다.
- 콘솔 오류·예외 0건. 요청은 index.html(file://) 1건뿐이고 외부 요청은 없었습니다.
- 퀴즈 렌더링: 문항 5개, 보기 버튼 16개, 초기 점수판 `맞힌 개수: 0 / 5 (답한 문항 0개)`.
- 1번 정답 클릭 → `정답입니다. …`, 점수판 `맞힌 개수: 1 / 5 (답한 문항 1개)`.
- 2번 오답 클릭 → `오답입니다. 정답: 팀 구성, 주제 공개, 기획, 구현, 발표·심사. …`. 같은 문항을 다시 눌러도 점수는 그대로였습니다.
- 나머지를 정답으로 답한 뒤 `맞힌 개수: 4 / 5 (답한 문항 5개) - 퀴즈 완료`. `다시 풀기` 후 `0 / 5`로 돌아가고 보기 16개가 다시 활성화됐습니다.
- 목차 링크 7개 모두 클릭 시 주소의 `#id`가 바뀌고 해당 섹션이 화면 맨 위로 왔습니다.
- 360px 폭에서 문서 가로 폭(scrollWidth)이 360이라 가로 스크롤이 없었습니다.

확인하지 않은 것: Edge 등 다른 브라우저, 키보드(Tab/Enter)만으로의 조작, 화면 낭독기 실제 낭독, 360px 외의 폭.
