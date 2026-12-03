# 해커톤 안내서 (단일 페이지)

`data/hackathon.json` 하나만 바꾸면 어떤 해커톤이든 설명하는 정적 페이지다. 빌드와 의존성이 없다.
내용(개요·일정·규칙·금지 사항·심사 기준·제출 방법·FAQ)은 모두 JSON에서 읽고, 코드에는 해커톤 내용이 없다.

기능: 섹션 표시, 현재 일정 단계와 다음 마감까지 남은 시간(1초 갱신), 키워드 검색(공백 구분 AND, 섹션명 포함),
점수 계산기 (A+B+C)×D, 로드 실패·필수 필드 누락 시 오류 안내. 렌더링은 `textContent`만 쓴다.

## 실행

```
python -m http.server 8931
```

브라우저에서 `http://localhost:8931/` 를 연다 (`file://`로는 fetch가 막힐 수 있다).

## 데이터 교체

`?data=data/example2.json` 처럼 쿼리로 지정한다. 값은 `data/이름.json` 형태의 상대 경로만 허용하고
그 외(절대 URL, `..`, 하위 폴더 등)는 거부한다. 기본은 `data/hackathon.json`.
필드: `title, overview[], schedule{start,end,deadline,sessionMin,breakMin,items[{time,text}]}, rules[], prohibited[], criteria[{id,name,desc}], scoreNote, submission[], faq[{q,a}]`.
일정은 날짜 없이 `HH:MM`이고 오늘 날짜에 적용된다. A·B·C 만점은 데이터에 없으며 계산기는 0 이상 숫자만 요구한다.

## 시험

```
node --test
```

실제 출력(Node v24.20.0):

```
✔ score 경계와 정상값 (0.7179ms)
✔ score 거부: D 범위, 비숫자, 음수 (0.103ms)
✔ search 일치·불일치·빈 검색어 (0.9632ms)
✔ scheduleStatus 세션 전·중·후·마감 이후 (0.6814ms)
✔ validate 정상·누락 (0.3012ms)
✔ example2는 교체 가능: 제목·검색 입력이 다름 (0.1511ms)
✔ resolveDataPath는 data/*.json만 허용 (0.1215ms)
ℹ tests 7
ℹ suites 0
ℹ pass 7
ℹ fail 0
```

## 검색 측정 (`node tests/measure.js`)

정해진 질문 5개를 검색어로 바꿔 `search`를 돌려, 전체 원문 대비 결과 글자 수를 센다. 실제 출력:

```
질문 | 검색어 | 전체 글자 수 | 결과 항목 수 | 결과 글자 수
제출 마감 시각 | 제출 마감 | 756 | 2 | 33
점수 계산식 | × | 756 | 1 | 66
금지 사항 | 금지 | 756 | 3 | 153
17시 이후 가능한 일 | 17:00 이후 | 756 | 3 | 169
사람 확인 시간 | 사람 확인 | 756 | 4 | 192
```

이 표는 글자 수만 잰 것이다. 사람이 답을 찾는 시간은 측정하지 않았다.
검색어 5개는 작성자가 고른 것이라 다른 질문에서는 결과가 다를 수 있다.

## 서버 확인

`python -m http.server 8931`로 띄워 `index.html`, `logic.js`, `app.js`, `data/hackathon.json`, `data/example2.json`이 모두 HTTP 200으로 내려오는 것을 확인했다. 띄운 프로세스만 PID로 종료했다.

## 한계

- 브라우저에서 화면을 직접 열어 보는 수동 확인은 하지 않았다. `app.js`(DOM 렌더링, 1초 갱신, 접근성, 반응형 CSS)는 자동 시험 대상이 아니다. 시험은 `logic.js`의 순수 함수와 데이터 파일만 다룬다.
- 시각은 브라우저의 로컬 시간대를 쓴다.
- 데이터 속 해커톤 사실은 제공된 항목만 담았고, A·B·C 만점과 행사 이름은 데이터에 없다.
- `example2.json`은 교체 시연용 가상 예시이며 실제 행사가 아니다.
