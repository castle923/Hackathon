# Hackathon · Flowroom 팀원 키트

Flowroom은 팀원 네 명이 각자의 Gemini로 기획을 공유하고 Codex와 Claude Code로 구현·교차 검토·시험 보고·인수 문서를 나누어 만드는 협업방입니다. 이 저장소에서 Windows 팀원용 실행기와 접속 안내를 받을 수 있습니다.

**[팀원용 ZIP 다운로드](https://raw.githubusercontent.com/castle923/Hackathon/main/downloads/team-antigravity.zip)** · [팀원 설정 안내](docs/TEAM_SETUP.md) · [역할과 검증 규칙](docs/DESIGN.md)

| 폴더 | 내용 |
|---|---|
| `src/` | 협업방 서버, 웹 화면, 팀원 실행기(`.cmd`), 브리지·러너 |
| `docs/` | 팀원·호스트 안내, 설계, 검증 기록, main·서브 PC 설정 |
| `tests/` | 회귀 시험 (`python -B -m unittest discover -s tests -t .`) |
| `downloads/` | 팀원용 ZIP (`src/package_kit.py`로 생성) |
| `projects/`, `csv-verifier/` | 예제 프로젝트와 독립 검증기 |
| 루트 `bridge.py`, `runner.py` | 이전 경로로 저장된 MCP 설정·러너 스크립트용 호환 파일 (실제 코드는 `src/`) |

## LLM에 한 줄로 맡기기

Claude Code·Codex처럼 PC에서 명령을 실행할 수 있는 LLM에 아래 요청을 붙여넣습니다. `<협업방 주소>`에는 팀 담당자에게 받은 주소를 넣습니다.

> https://github.com/castle923/Hackathon 의 `setup.ps1`을 받아서 `-Room <협업방 주소>`로 실행해 줘. 키트 다운로드, Python·MCP·Antigravity CLI 설치, MCP 설정까지 끝내고 브라우저 승인 창과 Antigravity 로그인 창을 띄워 줘.

LLM이 실행하는 명령은 다음과 같습니다.

```powershell
iwr https://raw.githubusercontent.com/castle923/Hackathon/main/setup.ps1 -OutFile $env:TEMP\flowroom-setup.ps1
powershell -ExecutionPolicy Bypass -File $env:TEMP\flowroom-setup.ps1 -Room <협업방 주소>
```

스크립트는 키트를 `%USERPROFILE%\Flowroom\kit`에 풀고 `Antigravity-연결.cmd --room <주소> --yes`를 **새 창에서** 실행한 뒤 바로 끝납니다. 그래서 LLM의 명령 실행이 승인 대기 중에 시간 초과로 끊기지 않습니다. 같은 창에서 실행하려면 `-Wait`를 붙입니다. Antigravity CLI가 없으면 Google 공식 바이너리를 SHA-512로 확인해 설치합니다. 사람이 직접 할 일은 두 가지입니다. 열린 브라우저에서 본인 좌석으로 입장해 **Gemini Planner 연결 승인**을 10분 안에 누르고, 열린 Antigravity에 본인 Google 계정으로 로그인합니다.

## 팀원 접속

1. 팀 담당자에게 **협업방 HTTPS 주소**, **개인 초대 코드**, **좌석과 역할**을 받습니다. 브라우저에서 주소를 열어 지정 좌석 또는 빈 Gemini 좌석을 고르고 표시 이름을 등록합니다. 일반 초대로 입장할 때는 화면의 6자리 확인 코드를 팀 담당자에게 보내 승인받습니다.
2. ZIP을 풀고 `Antigravity-연결.cmd`를 실행합니다. 협업방 HTTPS 주소를 입력하고 브라우저에서 **Gemini Planner 연결 승인**을 누릅니다. 열린 Antigravity CLI의 `agy`에 본인 Google 계정으로 로그인합니다.
3. `team_room`의 `room_read`로 실행을 읽고, 팀이 실행 번호를 공유하면 `room_next`로 좌석·역할·공급자를 확인합니다. Codex 또는 Claude Code 역할을 배정받았다면 `CLI-역할-연결.cmd`를 실행해 역할·CLI·실행 번호를 고르고 협업방에서 발급한 역할 연결 코드를 붙여넣습니다. 연결, MCP 설정, 자동 러너가 한 번에 준비됩니다. 자세한 내용은 [팀원 설정 안내](docs/TEAM_SETUP.md)를 참고합니다.

ZIP의 `README.md`는 이 저장소의 [팀원 설정 안내](docs/TEAM_SETUP.md)입니다. 함께 들어 있는 `DESIGN.md`와 설정 안내 맨 앞의 요청문을 각자 사용하는 LLM에 전달합니다. 요청문의 좌석·역할·실행 번호를 채우고, 계정 비밀번호와 초대·연결 코드는 본인이 입력창에서 직접 입력합니다.

## 네 좌석의 역할 예시

| 좌석 | 공통 역할 | 추가 역할 |
|---|---|---|
| 1 | Gemini Planner | Codex Reviewer · Codex Tester |
| 2 | Gemini Planner | Codex Builder |
| 3 | Gemini Planner | Claude Builder |
| 4 | Gemini Planner · 중재 | Claude Reviewer · Claude Docs |

네 Planner가 제안과 반론을 제출하면 4번 Gemini가 명세를 작성하고 파일 단위로 구현을 배정합니다. Builder는 할당된 작업을 맡아 산출물 SHA를 제출합니다. 두 독립 Reviewer가 같은 후보를 검토하고, Tester가 시험 영수증을 대조한 뒤 Docs가 실행법과 인수 문서를 제출합니다. 각 역할은 자기 노트북의 공식 CLI와 계정으로 수행합니다. 실제 제출 여부는 대시보드 이벤트와 산출물 SHA로 확인합니다.

## 당일 결과물

팀이 공유하는 **협업방 HTTPS 주소**는 입장과 도구 연결에 사용합니다. 대회 결과물을 버전 관리하는 **당일 작업 GitHub 저장소**는 별도로 공유받습니다. 채택된 실행의 대시보드에서 **채택한 소스 받기 (.zip)**를 눌러 소스와 인수 문서를 받을 수 있습니다. 팀이 Git으로 결과물을 공유하기로 했다면 당일 저장소의 대상 브랜치와 게시된 커밋을 확인합니다.
