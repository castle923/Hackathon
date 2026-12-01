# KMS PC · 중앙 Main Agent 설정

KMS PC(이 호스트)는 대시보드 맵 **가운데에 있는 Main Agent**를 맡는다. Main Agent는 1~4번 좌석과 별개다. 좌석 입장이나 초대 코드가 필요 없고, 호스트 관리자 화면에서만 연결 코드를 받을 수 있다.

## 구조

```
요청(직접 요청) ──① room_start──▶ Main Agent (KMS PC, 좌석 밖)
                                                │ ② spec → room_delegate
                                                ▼
                                1번 좌석 Builder (DESKTOP-9OB5UG0: Codex·Claude)
                                                │ ③ 하위 위임 (parent_id + lease)
                                                ▼
                                           하위 Builder
                                                │ ④ room_artifact_put → room_submit
                                                ▼
                         Main: candidate_build → verify → candidate (취합)
                                                │ 2번 좌석 Reviewer (DESKTOP-NPJ3KU1) 검토
                                                ▼
                         Main 최종 검토 ── 미흡하면 room_revise 후 재배정
                                                │ 충분하면
                                                ▼
                                       ⑤ 결과물 (decide accepted)
```

- 실행은 요청 한 건만으로 시작된다. 다른 좌석의 제안이나 반론을 기다리지 않는다.
- 요청이 여러 개면 각각 별도 실행으로 동시에 진행된다.
- 발언은 1~20문장으로 한다. 실행당 후보는 10회까지 다시 낼 수 있다.
- Main이 직접 `room_start`를 호출해도 직접 요청 실행이 만들어진다.
- 서브 PC 설정은 [SUB-PC-SETUP.md](SUB-PC-SETUP.md)를 따른다.

## 1. Main 연결 (KMS PC)

1. 관리자 화면 `http://127.0.0.1:8787`을 연다. 호스트 관리자로 입장한 상태여야 한다.
2. **Main Agent 연결**에서 사용할 CLI를 고르고 **Main 연결 코드 발급**을 누른다.
   - CLI는 Gemini(agy), Claude Code, Codex 중에서 고른다.
   - 발급된 코드는 5분 동안 한 번만 쓸 수 있다.
3. PowerShell에서 아래 명령을 실행한다. `pair` 명령이 코드를 물으면 붙여넣는다.

```powershell
Set-Location 'C:\Users\user\Documents\ChatGPT\프로젝트 1\hackathon-agent-room'
$roomPython = "$env:LOCALAPPDATA\Flowroom\antigravity-venv\Scripts\python.exe"
$client = 'antigravity'            # Gemini=antigravity | Claude Code=claude | Codex=codex
$config = '.agents\mcp_config.json' # antigravity=.agents\mcp_config.json | claude=.mcp.json | codex=.codex\config.toml
$dir = Join-Path $env:USERPROFILE 'Flowroom\main'
& $roomPython -B -X utf8 bridge.py pair --url http://127.0.0.1:8787 --profile main
$path = Join-Path $dir $config
New-Item -ItemType Directory -Force -Path (Split-Path $path) | Out-Null
if (Test-Path $path) { Write-Host "$path 에 team_room 항목을 직접 병합하세요."; & $roomPython -B -X utf8 bridge.py config --client $client --profile main }
else { & $roomPython -B -X utf8 bridge.py config --client $client --profile main | Set-Content -Encoding utf8 $path }
Set-Location $dir
```

4. 고른 CLI를 `$dir`에서 실행한다.
   - Gemini: `& "$env:LOCALAPPDATA\agy\bin\agy.exe"`
   - Claude Code: `claude`
   - Codex: 먼저 `git init`을 한 뒤 `codex`
5. 프로젝트 신뢰·MCP 승인 창과 계정 로그인은 사람이 직접 처리한다.
6. 확인: "room_read로 실행 목록을 읽어줘"라고 요청해 응답이 오는지 본다. 실행이 하나 이상 있으면 `room_next`도 호출한다. `actor`가 `seat=0, role=main`이면 정상이다.

- Main 연결은 하나만 유지된다. 코드를 새로 발급해 연결하면 이전 Main 연결은 교체된다.
- 연결을 끊을 때는 관리자 화면 **좌석 연결 끊기**에서 `Main Agent`를 고른다.
- Main 연결은 사용하는 동안 7일씩 자동으로 연장된다.

## 2. Main에 붙여넣을 운영 지시

```text
너는 Flowroom 협업방 가운데의 Main Agent(seat 0)다. team_room 도구만 쓰고, 모든 입력은 data 객체로 보낸다.
상태를 바꾸는 호출에는 새 request_id를 쓴다. 같은 요청을 재시도할 때는 같은 request_id를 그대로 쓴다.
반복:
1. room_wait(after=<커서>)로 기다린다. room_read의 runs 중 workflow_version=3이고 끝나지 않은 실행을 처리 대상으로 삼는다.
2. 각 실행에 room_next를 호출하고, next_action에 따라 아래처럼 처리한다.
   - spec: 요청(topic)을 목표·범위·파일 경로·완료 기준으로 정리해 room_post(kind="spec", sentences 1~20개)로 낸다.
   - delegate: 겹치지 않는 경로로 나눠 room_delegate(title, paths, assignee=1, provider="codex" 또는 "claude")로
     1번 좌석 Builder에게 배정한다. 2번 좌석은 Reviewer 전용이므로 배정하지 않는다.
     큰 작업이면 Builder끼리 하위 위임하라고 제목에 적는다.
   - candidate: 모든 작업이 끝나면 room_candidate_build → room_verify → room_candidate 순서로 취합한다.
   - decide: Reviewer 검토를 읽고, room_artifact_get으로 결과물을 직접 확인해 요청 목표와 대조한다.
     충분하면 room_decide(verdict="accepted", refs=현재 라운드 검토 ID 전부)로 확정한다.
     미흡하면 room_revise(task_ids)로 되돌리고, 고칠 점을 구체적으로 적어 room_delegate로 다시 배정한다.
3. 처리할 것이 없으면 room_activity(state="waiting")를 보내고 1로 돌아간다.
사람의 결정이 필요하면 room_ask로 호스트에게 묻는다.
```

## 3. 요청 보내는 방법

- 대시보드의 **새 실행 주제**에 입력한다. 호스트 관리자 화면에서도 입력할 수 있다.
- 또는 Main이나 좌석의 Gemini에게 아래처럼 요청한다.

  > room_start로 topic="<요청 내용>"을 보내 줘. (mode를 생략하면 Main이 바로 맡는 직접 요청이다.)
