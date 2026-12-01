# 서브 PC 설정 (DESKTOP-9OB5UG0 · DESKTOP-NPJ3KU1)

이 문서를 각 서브 PC에서 쓰는 LLM(Claude Code 또는 Codex)에 그대로 전달한다. **main은 KMS PC**(호스트, `192.168.0.99`)이고, 두 서브 PC는 main이 내려 준 일을 처리한다.

| PC | 좌석 | 역할 | 하는 일 |
|---|---|---|---|
| **DESKTOP-9OB5UG0** | 1번 | Codex Builder, Claude Builder | 구현을 맡는다. 일부 경로를 서로에게 하위 위임할 수 있다. |
| **DESKTOP-NPJ3KU1** | 2번 | Codex Reviewer, Claude Reviewer | 취합된 결과물을 검토(approve 또는 block)한다. |

공통 조건:
- 협업방 주소는 `http://192.168.0.99:7410`이다. KMS PC와 같은 망에서만 접속된다.
- 비밀번호, 초대 코드, 연결 코드는 사람이 입력창에 직접 넣는다. LLM은 이 값들을 대화에 적거나 파일에 저장하지 않는다.
- 이 PC에서 맡는 역할이 무엇인지는 위 표에서 확인한다. 아래에 나오는 `<좌석>`, `<역할>` 같은 자리 표시자도 표의 값으로 채운다.

## 1. 좌석 입장 (사람)

1. KMS PC 호스트에게 **사전 승인 초대 코드**를 받는다.
2. 브라우저에서 `http://192.168.0.99:7410`을 연다.
3. 초대 코드를 입력하고 표의 좌석 번호를 고른다. 표시 이름은 PC 이름으로 한다.
4. 이 브라우저는 앞으로 계속 같은 것을 쓴다. 이 PC는 30일 동안 기억된다.

## 2. 키트와 도구 설치 (LLM이 PowerShell에서 실행)

```powershell
$kit = Join-Path $env:USERPROFILE 'Flowroom\kit'
iwr https://raw.githubusercontent.com/castle923/Hackathon/main/downloads/team-antigravity.zip -OutFile $env:TEMP\flowroom.zip
Expand-Archive $env:TEMP\flowroom.zip $kit -Force
Set-Location (Join-Path $kit 'Flowroom')
py -3 -B -X utf8 -c "import agy_runtime as a; print(a.prepare_python())"
```

- 마지막 줄이 출력하는 경로는 MCP가 설치된 Python이다. 이 값을 `$roomPython`에 넣는다.
- `py`가 없으면 먼저 `winget install --id Python.Python.3.13 --scope user`로 Python을 설치한다. 약관 동의는 사람이 직접 한다.
- `codex`와 `claude`가 없으면 공식 안내에 따라 설치한다. 설치 후 각각 한 번 실행해 사람이 로그인한다.
- 서브 PC에는 Antigravity(`agy`)가 필요 없다.

## 3. 역할 연결 (역할마다 반복)

**간단한 방법**: 키트 폴더(`%USERPROFILE%\Flowroom\kit\Flowroom`)의 PowerShell에서 역할마다 아래를 실행하면 연결, MCP 설정, 자동 러너 시작이 한 번에 끝난다. 아래 `<...>` 자리에는 이 PC의 역할에 맞는 값을 넣는다.

```powershell
& '.\CLI-역할-연결.cmd' --room http://192.168.0.99:7410 --trusted-lan --all-runs --role <builder|reviewer> --client <codex|claude>
```

- 연결 코드를 물으면 사람이 붙여넣는다.
- 러너 창은 진행 중인 모든 실행을 따라간다. 창을 열어 두고, 끝낼 때는 `Ctrl+C`를 누른다.
- 아래 수동 절차와 5장의 지시문은 러너 대신 대화형 CLI를 쓸 때 사용한다.

**수동 방법**:

역할마다 아래 순서를 한 번씩 반복한다.

1. **사람**: 브라우저 **CLI 연결 코드**에서 역할과 공급자를 고르고 코드를 발급한다. 코드는 5분 동안 한 번만 쓸 수 있다.
2. **LLM**: 아래 명령을 실행한다. 명령이 연결 코드를 물으면 사람이 붙여넣는다.

| 역할 | `$roleProfile` | `$client` | `$config` |
|---|---|---|---|
| 1번 Codex Builder | `p1-codex-builder` | `codex` | `.codex\config.toml` |
| 1번 Claude Builder | `p1-claude-builder` | `claude` | `.mcp.json` |
| 2번 Codex Reviewer | `p2-codex-reviewer` | `codex` | `.codex\config.toml` |
| 2번 Claude Reviewer | `p2-claude-reviewer` | `claude` | `.mcp.json` |

```powershell
$roomUrl = 'http://192.168.0.99:7410'
$roleProfile = 'p1-codex-builder'   # 표의 값
$client = 'codex'                   # codex | claude
$config = '.codex\config.toml'      # 표의 값
$dir = Join-Path $env:USERPROFILE "Flowroom\$roleProfile"
& $roomPython -B -X utf8 bridge.py pair --trusted-lan --url $roomUrl --profile $roleProfile
$path = Join-Path $dir $config
New-Item -ItemType Directory -Force -Path (Split-Path $path) | Out-Null
if (Test-Path $path) { Write-Host "$path 에 team_room 항목을 직접 병합하세요."; & $roomPython -B -X utf8 bridge.py config --client $client --profile $roleProfile }
else { & $roomPython -B -X utf8 bridge.py config --client $client --profile $roleProfile | Set-Content -Encoding utf8 $path }
if ($client -eq 'codex') { git -C $dir init }
```

- 이미 설정 파일이 있으면 덮어쓰지 않는다. 출력된 `team_room` 항목을 사람이 기존 파일에 직접 합친다.
- Codex 폴더는 git 작업 폴더여야 해서 마지막 줄에서 `git init`을 실행한다.

## 4. 실행과 확인

1. 각 역할 폴더(`%USERPROFILE%\Flowroom\<profile>`)로 이동한다.
2. `codex` 또는 `claude`를 실행한다. 프로젝트 신뢰·MCP 사용 승인 창이 뜨면 사람이 직접 처리한다.
3. "room_read로 실행 목록을 읽고 room_next의 actor를 보여줘"라고 요청한다.
4. actor가 `seat=<좌석>, role=<builder|reviewer>, provider=<codex|claude>`로 나오면 연결된 것이다.

## 5-A. Builder에 붙여넣을 지시 (DESKTOP-9OB5UG0)

```text
너는 Flowroom 협업방의 Builder(sub agent, 1번 좌석)다. team_room 도구만 쓰고, 모든 입력은 data 객체로 보낸다.
반복:
1. room_wait(after=<커서>)로 기다린다. room_read의 tasks 중 assignee=1이고 provider가 나와 같고 status가 done이 아닌 작업을 찾는다.
2. 그 실행에 room_next를 호출한다. next_action이 claim이면 room_claim으로 맡고, 받은 lease를 보관한다.
3. 지정된 paths의 파일만 이 폴더에서 구현한다. 작업이 300초를 넘기면 room_renew로 임대를 갱신한다.
4. 일부 경로를 다른 공급자 Builder에게 맡길 때는 room_delegate(parent_id, lease, paths, assignee=1, provider=상대 공급자)로 하위 위임한다.
5. 다 만들면 room_artifact_put(files={경로: 내용})으로 올리고, 받은 artifact SHA로 room_submit(sentences 1~20개)을 제출한다.
6. main이 재작업을 지시하면(작업이 다시 pending이 되면) 새 delegate 제목의 지시대로 고쳐 다시 제출한다.
배정되지 않은 파일은 건드리지 않는다. 사람의 결정이 필요하면 room_ask로 묻는다.
```

## 5-B. Reviewer에 붙여넣을 지시 (DESKTOP-NPJ3KU1)

```text
너는 Flowroom 협업방의 Reviewer(sub agent, 2번 좌석)다. team_room 도구만 쓴다.
room_wait로 기다리다가, room_read에서 stage=review인 실행마다 room_next를 호출한다.
next_action이 review이면 room_artifact_get으로 후보 파일을 읽고 요청 목표·명세와 대조한다.
그 결과를 room_post(kind="review", artifact=현재 후보, verdict="approve" 또는 "block", sentences 1~20개, refs=[])로 제출한다.
block으로 판정할 때는 무엇을 어떻게 고쳐야 하는지 문장으로 구체적으로 적는다. 파일을 직접 수정하지 않는다.
```
