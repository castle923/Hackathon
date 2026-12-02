# Flowroom · 해커톤 협업방

팀원 네 명이 각자의 Gemini(Planner)로 명령을 내리면 호스트 PC의 **Main Agent**가 요청을 하나의 명세로 병합하고, Builder·Tester·Reviewer 에이전트에게 작업을 나눠 맡긴 뒤 결과를 직접 대조해 확정하거나 재작업을 지시하는 협업방입니다. 이 문서가 저장소의 유일한 안내서이며, 팀원 ZIP의 `README.md`도 이 파일입니다.

**[팀원용 ZIP 다운로드](https://raw.githubusercontent.com/castle923/Hackathon/main/downloads/team-antigravity.zip)**

## 1. 구조

```
Planner 1~4 (팀원 Gemini) ──room_start──▶ Main Agent (호스트 PC, seat 0)
                                              │ ① 요청 병합 → spec
                                              │ ② room_delegate
                                              ▼
                                   Builder (Codex·Claude) ──하위 위임──▶ 하위 Builder
                                              │ ③ room_artifact_put → room_submit
                                              ▼
                              Main: candidate_build → verify → candidate
                                              │ ④ Tester: 후보 시험 → test_report
                                              │ ⑤ Reviewer: Builder 제출·시험 보고 취합 → review
                                              ▼
                              Main 최종 대조 ── 다르면 room_revise 후 재배정 (최대 10회)
                                              │ 일치하면
                                              ▼
                                       ⑥ decide accepted → 결과물 ZIP
```

| 자리 | 누가 | 역할 |
|---|---|---|
| Main (seat 0) | 호스트 PC의 Claude Code | 요청 병합, 명세, 배분, 취합, 최종 판정. 좌석 밖에 있으며 호스트만 연결할 수 있습니다. |
| 1~4번 좌석 | 팀원 각자의 PC | 모두 Gemini Planner를 연결합니다. 여기에 Builder·Tester·Reviewer 중 맡은 역할을 Codex 또는 Claude Code로 추가합니다. |

해커톤 배치 예시입니다. 같은 실행에서 구현을 맡은 좌석은 그 실행을 시험·검토할 수 없으므로 Tester·Reviewer는 구현하지 않는 좌석에 둡니다.

| 좌석 | 공통 | 추가 역할 |
|---|---|---|
| 1 | Gemini Planner | Codex Builder |
| 2 | Gemini Planner | Claude Builder |
| 3 | Gemini Planner | Codex Tester |
| 4 | Gemini Planner | Claude Reviewer |

## 2. 작업 흐름 규칙

1. **요청 병합**: Planner가 `room_start(topic)`을 보내면 직접 요청 실행(v3)이 생깁니다. Main이 명세를 쓰기 전에 다른 Planner가 보낸 요청은 같은 실행에 `input`으로 합쳐집니다(`merged=true`). Main은 네 좌석이 모두 요청하거나 마지막 요청 후 90초가 지나면 모인 요청을 하나의 명세로 병합합니다.
2. **명령마다 실행 1개**: 명세가 나온 뒤의 새 `room_start`는 새 실행이 됩니다. 병합 없이 바로 따로 실행하려면 `mode='direct'`, 예전 4좌석 제안·반론 방식은 `mode='proposal'`을 넣습니다.
3. **배분**: Main이 겹치지 않는 경로로 Builder에게 `room_delegate`합니다. Builder는 `room_claim`으로 300초 임대를 받고 `room_renew`로 연장하며, 큰 작업은 `parent_id`와 `lease`로 하위 Builder에게 다시 나눕니다. 연결이 끊긴 좌석의 작업은 Main이 `task_id`로 다른 Builder에게 재배정합니다.
4. **취합**: 모든 작업이 끝나면 Main이 `room_candidate_build → room_verify → room_candidate`로 후보를 엽니다.
5. **시험 → 검토**: Tester가 `room_artifact_get`으로 후보를 받아 시험하고 `test_report(passed, sentences)`를 냅니다. 그다음 Reviewer가 Builder 제출과 시험 보고를 취합해 `review(approve|block)`로 Main에게 보고합니다. Tester·Reviewer도 자기 하위 에이전트로 의견을 모을 수 있습니다.
6. **최종 판정**: Main이 결과물을 요청 목표와 대조합니다. `decide`는 현재 라운드의 test_report와 review를 모두 참조해야 하며, `passed=false` 시험이나 `block` 검토가 있으면 accepted가 불가능합니다. 다르면 `room_revise(task_ids)`로 되돌려 고칠 점을 적어 다시 배정합니다. 후보는 실행당 10회까지 다시 낼 수 있습니다.
7. 발언은 마침표로 끝나는 1~20문장입니다. 상태를 바꾸는 호출에는 새 `request_id`를 쓰고 재시도할 때만 같은 값을 씁니다. 사람의 결정이 필요하면 `room_ask`로 호스트에게 묻습니다.

## 3. 호스트 (Main PC)

### 한 번에 시작

```powershell
& 'src\host-start.cmd'
```

`host-start.cmd`(`host_start.py`)가 아래를 순서대로 시작하고, 꺼진 구성 요소는 10초 뒤 다시 띄웁니다. 창에서 `Ctrl+C`를 누르면 모두 정상 종료합니다. 각 구성 요소의 출력은 `src\.room-state\logs\<이름>.log`에 남습니다.

| 이름 | 내용 |
|---|---|
| `server` | 방 서버와 관리자 화면 `http://127.0.0.1:8787` |
| `lan` | 같은 Wi-Fi 팀원용 `http://<이 PC 사설 IP>:7410` |
| `share` | 다른 네트워크 팀원용 공인 IP HTTPS (`ip_share.py`, Caddy) |
| `main` | Main Agent 러너. 차례가 올 때마다 `%USERPROFILE%\Flowroom\main`에서 `claude -p`를 실행합니다. |

- **Main 연결**은 자동입니다. `main` 프로필이 없거나 무효이면 호스트 DB에서 일회용 Main 코드를 발급해 바로 페어링합니다. `%USERPROFILE%\Flowroom\main`에 `.mcp.json`과 Main 지시문 `CLAUDE.md`도 준비합니다. Claude Code는 이 PC에서 한 번 로그인해 두어야 합니다.
- **공인 IP 공유**는 처음 한 번 열리는 창에서 공인 IP·포트를 확인하고 Let's Encrypt 약관에 `PUBLIC`으로 직접 동의합니다. 그 뒤로는 저장된 동의(`ip-share.json`의 `accepted_terms`)로 창 없이 다시 엽니다. 공유기에서 외부 TCP 80 → 이 PC 80, 외부 443 → 이 PC 443 전달과 Windows 방화벽 허용이 필요합니다.
- 필요 없는 구성 요소는 `--no-lan`, `--no-share`, `--no-main`으로 끕니다.

### 처음부터 다시 세팅하기

1. 기존 연결을 모두 끊습니다. 관리자 화면 **좌석 연결 끊기**에서 0(Main)~4번을 차례로 끊거나, 호스트 폴더에서 `py -3 server.py --db .room-state\room.sqlite3 revoke <좌석>`을 실행합니다.
2. `host-start.cmd`로 호스트를 시작합니다. 끊긴 Main은 자동으로 다시 연결됩니다.
3. 좌석마다 사전 승인 초대 코드를 발급합니다: 관리자 화면 **초대**, 또는 `py -3 server.py --db .room-state\room.sqlite3 invite <좌석> --preapproved`. 코드는 20분간 1회 유효합니다.
4. 각자 협업방 주소에서 초대 코드로 좌석에 입장한 뒤 4장의 팀원 접속 순서대로 Gemini Planner와 맡은 역할을 연결합니다. 호스트도 좌석 하나를 맡으면 같은 방법으로 연결합니다.

### 관리자 화면에서 하는 일

- **초대**: 좌석별 초대 코드를 발급해 팀원에게 주소와 함께 전달합니다.
- **좌석 연결 끊기**: 0(Main)~4번 좌석의 세션·기기·브리지 연결을 끊습니다. 호스트 PC에서만 됩니다. 끊긴 좌석의 작업은 Main이 재배정합니다.
- **요청 입력**: 새 실행 주제를 직접 입력할 수 있습니다.
- 한 번 입장한 브라우저는 30일 기기 쿠키로 기억되고, 작업 상태는 `src\.room-state\room.sqlite3`에 계속 남습니다.

## 4. 팀원 접속

1. 호스트에게 **협업방 주소**, **개인 초대 코드**, **좌석과 역할**을 받습니다. 브라우저에서 주소를 열고 초대 코드로 좌석에 입장합니다.
2. Claude Code·Codex처럼 명령을 실행할 수 있는 LLM에 아래처럼 요청합니다. 스크립트가 키트를 `%USERPROFILE%\Flowroom\kit`에 풀고 Python·MCP·Antigravity CLI를 준비한 뒤 승인 창과 로그인 창을 띄웁니다.

   > https://github.com/castle923/Hackathon 의 `setup.ps1`을 받아서 `-Room <협업방 주소>`로 실행해 줘.

   ```powershell
   iwr https://raw.githubusercontent.com/castle923/Hackathon/main/setup.ps1 -OutFile $env:TEMP\flowroom-setup.ps1
   powershell -ExecutionPolicy Bypass -File $env:TEMP\flowroom-setup.ps1 -Room <협업방 주소>
   ```

   직접 할 때는 ZIP을 풀고 `Antigravity-연결.cmd`를 실행해 주소를 입력합니다. 브라우저에서 **Gemini Planner 연결 승인**을 10분 안에 누르고, 열린 Antigravity(`agy`)에 본인 Google 계정으로 로그인합니다.

   실행기는 기본 브라우저를 엽니다. 좌석에 입장한 브라우저가 기본 브라우저와 다르면 승인 버튼이 보이지 않습니다. 이때는 실행기 창에 출력된 승인 주소를 입장한 브라우저에 붙여넣거나, 좌석 화면 **CLI 연결 코드**에서 `Planner · 계획`·`Gemini`로 코드를 발급한 뒤 `Antigravity-연결.cmd --code`로 실행해 그 코드를 붙여넣습니다. Antigravity가 `team_room` 도구 사용을 처음 물으면 허용합니다.
3. 맡은 Builder·Tester·Reviewer 역할마다 `CLI-역할-연결.cmd`를 실행합니다. 역할과 CLI(Claude Code·Codex)를 고르고, 협업방의 **CLI 연결 코드**에서 같은 역할로 발급한 일회용 코드(5분)를 붙여넣은 뒤 **진행 중인 모든 실행 따라가기**를 고릅니다. 러너 창을 열어 두면 차례가 올 때마다 CLI가 자동으로 일합니다.

   ```powershell
   & '.\CLI-역할-연결.cmd' --role builder --client claude --all-runs
   ```

   같은 Wi-Fi 주소(`http://192.168.x.x:7410`)는 한 번 신뢰 여부를 묻습니다. `--trusted-lan`을 붙이면 묻지 않습니다. 잘못 연결했으면 `--reconnect`로 다시 연결합니다.
4. 요청은 Antigravity에서 보냅니다. 실행기는 터미널 Antigravity CLI(작업 폴더의 `.agents\mcp_config.json`)와 Antigravity 데스크톱 앱(전역 `%USERPROFILE%\.gemini\config\mcp_config.json`) 모두에 `team_room`을 등록하므로 어느 쪽에서든 요청할 수 있습니다. 데스크톱 앱이 이미 열려 있었다면 다시 시작합니다. 예: “team_room의 room_start로 topic=`<요청 내용>`을 보내 줘.” 확인은 “room_read로 실행 목록을 읽어 줘”, “실행 N에 room_next를 호출해 줘”로 합니다.

계정 비밀번호와 초대·연결 코드는 본인이 입력창에 직접 입력합니다. 모델 호출은 각자의 계정과 한도를 사용합니다.

## 5. 결과물

채택된 실행의 대시보드에서 **채택한 소스 받기 (.zip)**를 누르면 소스를 받을 수 있습니다. 실행마다 사건·작업·산출물 SHA가 대시보드와 `room_read`에 남습니다.

## 6. 저장소 구성과 시험

| 폴더 | 내용 |
|---|---|
| `src/` | 방 서버(`server.py`·`engine.py`·`auth.py`·`artifacts.py`), 웹 화면, 브리지·러너, 호스트 런처, 팀원 실행기(`.cmd`) |
| `tests/` | 회귀 시험과 시험 기록(`tests/records/`) |
| `downloads/` | 팀원용 ZIP (`py -3 src\package_kit.py`로 생성) |
| `projects/`, `csv-verifier/` | 예제 프로젝트와 독립 검증기 |
| 루트 `bridge.py`, `runner.py` | 이전 경로로 저장된 MCP 설정·러너 스크립트용 호환 파일 (실제 코드는 `src/`) |

```powershell
py -3 -B -m unittest discover -s tests -t .
```

## 7. 현재 상태 (2026-12-02)

**동작**
- 직접 요청(v3)이 기본입니다. Main이 명세를 쓰기 전에 들어온 Planner 요청은 한 실행으로 병합되고, 명세 뒤의 새 요청은 새 실행이 됩니다.
- 검토는 Tester 시험 보고 → Reviewer 취합 보고 → Main 최종 대조 순서이며, 다르면 Main이 재작업을 지시합니다(최대 10회).
- 호스트는 `host-start.cmd` 하나로 방 서버·LAN·공인 IP 공유·Main 러너를 시작하고, 끊긴 Main은 자동으로 다시 연결합니다.
- 팀원 실행기는 Antigravity CLI와 데스크톱 앱 모두에 `team_room`을 등록합니다. 브라우저 승인이 어려우면 `--code`로 좌석 화면의 CLI 연결 코드를 씁니다.
- 대시보드는 직접 요청 실행을 요청 병합 · 구현 · 시험·검토 · Main 판정 단계로 표시하고, 일하는 에이전트 노드가 빛납니다.

**검증**
- 회귀 시험 `py -3 -B -m unittest discover -s tests -t .`: 219개 중 217개 통과. 실패 2건(`test_real_cmd_*`)은 이 호스트에서 한글 이름 `.cmd`를 직접 실행하는 환경 문제이며 기능과 무관합니다.
- 종단 시험(격리된 시험 방, 이 PC의 실제 claude·codex): Planner 4명 요청 병합 → Main 명세·배정 → Codex·Claude Builder 제출 → Codex Tester 통과 → Claude Reviewer 승인 → Main accepted. 2026-12-01 7.7분, 2026-12-02 약 7분, 모두 사람 개입 없이 완료했고 채택 결과물의 독립 시험도 통과했습니다. 기록은 `tests/records/E2E-*.md`, 단계별 대시보드 화면은 `tests/records/demo-20261202/`에 있습니다.
- 다시 돌리려면 `py -3 -B tests\e2e_live.py --src src`를 실행합니다. `--watch 45`를 붙이면 시험 방 관리자 화면 주소가 출력되어 대시보드로 지켜볼 수 있습니다.
- 외부 접근: 공인 IP HTTPS를 외부 점검 서비스의 4개국 노드에서 확인했습니다(TCP 443 4/4, HTTPS 200 4/4).
- 실제 방: 호스트 PC의 1번 좌석 Gemini(Antigravity 앱) 요청 → Main 명세 → 작업 배정까지 확인했습니다.

**아직 확인하지 않은 것**
- 이번 변경 뒤 다른 PC(서브 PC·팀원 PC)에서 좌석 입장 → Gemini 연결 → 역할 러너 실행까지 실제로 해 보는 것, 휴대폰 접속.
- 실제 방에서 Builder·Tester·Reviewer까지 연결해 끝까지 진행하는 것(지금까지는 격리된 시험 방에서만 확인).
- 실행 1~4번은 예전 4좌석 방식(v2) 기록이고, 5·6번은 시험 후 중단한 실행입니다.
