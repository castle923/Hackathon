# Flowroom 팀원 설정 안내

이 파일은 팀원 한 명이 자기 Windows 노트북에서 Gemini와 담당 Codex·Claude를 같은 협업방에 연결할 때 사용한다. 팀원 ZIP에서는 이 문서의 이름이 `README.md`다. 역할·상태 전이·검증 규칙은 함께 제공하는 [상세설계](DESIGN.md)에 있다.

## 내 LLM에 전달할 요청

아래 문장을 이 문서와 함께 로컬 프로젝트 파일을 읽을 수 있는 LLM에 전달한다. 대괄호 세 곳은 호스트에게 받은 값으로 바꾼다. 초대 코드, 역할 연결 코드, 계정 비밀번호는 본인이 해당 입력창에 직접 입력한다.

> 내 좌석은 [번호], 담당 역할과 모델은 [예: Gemini Planner와 Codex Builder], 팀 실행 번호는 [번호 또는 아직 없음]이다. 이 README에 따라 내 PC에서 설치와 로그인이 필요한 CLI를 알려주고, 배정받은 역할별 작업 폴더와 MCP 설정을 준비해 줘. 기존 설정은 보존해 줘. 각 역할에서 team_room의 room_read를 호출해 같은 방을 읽는지 확인해 줘. 실행 번호가 있으면 room_next가 반환한 seat, role, provider를 배정표와 대조해 줘. 준비된 프로필, 실제 도구 응답, 사용자가 로그인해야 하는 항목, 아직 시작하지 않은 러너를 각각 알려줘. 점검 때문에 새 주제를 만들거나 제안을 대신 제출하지 마.

## 1. 내 좌석과 역할 확인

다음은 네 명이 끝까지 시연할 수 있는 배치 예시다. 4번 Gemini가 팀의 명세를 확정하고 최상위 작업을 배정한다. 이 배치에서는 2·3번이 구현하고, 구현에 참여하지 않은 1·4번이 같은 후보를 독립적으로 검토한다.

| 좌석 | 모든 팀원이 연결할 역할 | 이 배치에서 추가로 연결할 역할 |
|---|---|---|
| 1 | Gemini Planner | Codex Reviewer, Codex Tester |
| 2 | Gemini Planner | Codex Builder |
| 3 | Gemini Planner | Claude Builder |
| 4 | Gemini Planner · 중재 | Claude Reviewer, Claude Docs |

예를 들어 2번은 Gemini와 Codex에 본인 계정으로 로그인한다. 3번은 Gemini와 Claude에 로그인한다. 같은 모델이라도 Reviewer와 Tester처럼 역할이 다르면 각각 별도 프로필과 작업 폴더를 사용한다. 모델 호출은 해당 팀원의 계정과 한도를 사용한다.

## 2. Gemini Planner 연결

1. `team-antigravity.zip`을 사용할 폴더에 **압축 해제**한다. 공개 ZIP은 실행할 때 호스트에게 별도로 받은 **협업방 HTTPS 주소**를 묻는다. 호스트가 직접 만든 개인 배포 ZIP에는 주소가 `team-address.txt`로 들어갈 수 있다. 브라우저에서 호스트가 개인별로 준 초대로 빈 좌석을 선택하고 표시 이름을 등록한다. 이미 입장했다면 같은 브라우저를 쓴다.
2. **Antigravity-연결.cmd**를 더블클릭한다. Antigravity의 통합 PowerShell 터미널을 쓸 때는 압축을 푼 폴더에서 `& '.\Antigravity-연결.cmd'`를 실행한다. 실행기는 Python, MCP SDK, Google의 공식 Antigravity CLI를 확인하고 필요한 설치를 안내한다. 개인 Google 계정으로 Gemini를 쓰는 터미널 명령은 `agy`다. [Google의 Gemini CLI 전환 안내](https://developers.googleblog.com/an-important-update-transitioning-gemini-cli-to-antigravity-cli/)
3. 협업방 브라우저에서 **Gemini Planner 연결 승인**을 누른다. 열린 Antigravity에 본인 Google 계정으로 로그인한다. 실행 창에 표시된 **작업 폴더** 경로를 보관한다. 이 폴더의 `.agents/mcp_config.json`에 `team_room` 연결이 등록된다.
4. Antigravity에서 `/mcp`로 등록을 확인한 뒤 **“team_room의 room_read로 이 방의 실행 목록을 읽어 줘”**라고 요청한다. 팀이 정한 실행이 있으면 **“실행 N에 room_next를 호출해서 내 좌석·역할·모델과 다음 행동을 보여 줘”**라고 요청한다. `actor`가 내 좌석·`planner`·`gemini`여야 한다. 운영 방에서 주제를 시작할 사람은 팀에서 한 명을 정한다.

브라우저 입력을 선호하면 연결된 `agy`에서 `/remote-control`을 실행하고 같은 Google 계정으로 출력된 개인 링크를 연다. 해당 터미널을 유지하는 동안 같은 세션을 조작할 수 있다. 일반 Gemini 웹사이트 `gemini.google.com`용 외부 MCP 연결은 이 키트에 포함되지 않는다. Gemini 웹의 사용자 지정 앱은 Google이 정한 지역·계정 조건 및 쓰기 확인 절차가 적용된다. [Antigravity 브라우저 조작](https://antigravity.google/docs/remote-control/) · [Gemini 웹 연결 조건](https://support.google.com/gemini/answer/17209137?hl=en)

## 3. 담당 Codex 또는 Claude 연결

배정된 공급자의 공식 CLI를 설치한 뒤 그 노트북에서 한 번 직접 열어 로그인한다. Codex는 `codex`, Claude Code는 `claude`다. 새 역할마다 협업방의 **CLI 연결 코드**에서 정확한 역할과 공급자를 선택한다. 코드는 5분간 1회 유효하다. 새 코드를 교환하면 같은 좌석·역할·공급자의 옛 연결이 교체된다. [Codex 설치](https://developers.openai.com/codex/cli/) · [Claude Code 설치](https://code.claude.com/docs/en/quickstart)

아래는 **2번 Codex Builder**를 준비하는 예시다. 압축을 푼 키트 폴더에서 **별도 PowerShell 7.3 이상**을 연다. 3번 Claude Builder라면 `$seat = 3`, `$client = 'claude'`로 바꾼다. Reviewer·Tester·Docs는 `$role`도 해당 소문자 역할로 바꾼다. 공개 키트에는 `team-address.txt`가 없어 팀 주소를 묻는다.

```powershell
$kit = (Get-Location).Path
$plannerDir = Read-Host 'Gemini 실행기에 표시된 작업 폴더의 전체 경로'
$plannerConfig = Get-Content -Raw -Encoding utf8 -LiteralPath (Join-Path $plannerDir '.agents/mcp_config.json') | ConvertFrom-Json
$roomPython = $plannerConfig.mcpServers.team_room.command
$roomUrl = if (Test-Path -LiteralPath 'team-address.txt') { (Get-Content -Raw 'team-address.txt').Trim() } else { Read-Host '팀 HTTPS 주소' }
$seat = 2
$role = 'builder'
$client = 'codex'
$profileName = "p$seat-$client-$role"
$roleDir = Join-Path (Join-Path $HOME 'Flowroom') $profileName
& $roomPython -B -X utf8 "$kit/bridge.py" pair --url $roomUrl --profile $profileName
```

코드 입력 후 **연결 완료**를 확인한다. 아래 명령은 역할 폴더에 이 PC의 MCP 설정을 만든다. 기존 파일이 있으면 병합할 내용만 출력하므로, 그 파일을 열어 `team_room` 항목을 추가하거나 갱신한다.

```powershell
$configLines = & $roomPython -B -X utf8 "$kit/bridge.py" config --client $client --profile $profileName
if ($LASTEXITCODE -ne 0) { throw 'MCP 설정 출력을 확인하세요.' }
$relativeConfig = if ($client -eq 'codex') { '.codex/config.toml' } else { '.mcp.json' }
$configPath = Join-Path $roleDir $relativeConfig
if (Test-Path -LiteralPath $configPath) {
    Write-Host "기존 파일에 team_room 항목을 병합하세요 — $configPath"
    $configLines
} else {
    New-Item -ItemType Directory -Path (Split-Path -Parent $configPath) -Force | Out-Null
    New-Item -ItemType File -Path $configPath -Value ($configLines -join [Environment]::NewLine) -ErrorAction Stop | Out-Null
}
```

| 클라이언트 | 설정 파일과 형식 | 해당 역할 폴더에서 연결 확인 |
|---|---|---|
| Codex | `$roleDir/.codex/config.toml`의 `[mcp_servers.team_room]` | 역할용 Git 작업 폴더에서 `codex`를 열고 프로젝트 신뢰를 확인한다. `codex mcp list`로 등록을 보고 대화에서 `room_read`, `room_next`를 호출한다. |
| Claude Code | `$roleDir/.mcp.json`의 `mcpServers.team_room` | 그 폴더에서 `claude`를 열고 프로젝트 MCP 사용을 승인한다. `/mcp`에서 등록을 보고 같은 두 도구를 호출한다. |

Codex용으로 새 역할 폴더를 만들었다면 `git -C $roleDir init`으로 Git 작업 폴더를 준비한다. `Set-Location -LiteralPath $roleDir`로 폴더를 연 뒤 표의 CLI를 시작한다. 연결 확인은 `room_next`의 `actor`가 실제 배정과 일치할 때 끝난다. 예를 들어 3번은 `seat=3, role=builder, provider=claude`다.

## 4. 배정된 작업을 실제로 시작하기

**준비된 대화에서 직접 실행**하려면 해당 역할의 CLI에 “실행 N의 room_next를 확인하고 내 역할에 허용된 작업을 수행해. 구현을 배정받으면 room_claim으로 맡고, 결과를 room 도구로 제출해”라고 요청한다.

**자동으로 작업을 받으려면** 해당 역할 폴더의 계정·MCP·도구 권한을 미리 확인하고 역할별 로컬 러너를 켠다. 호스트에서 **새 주제**를 한 번 등록한 후 실제 실행 번호를 팀에 공유한다. 아래 명령은 3단계의 변수를 설정한 PowerShell에서 실행한다. 이 예시는 Builder용이며 작업이 배정될 때까지 대기한다. Claude 예시에 나열된 도구는 이 역할의 방 조회·구현·제출에 사용한다.

```powershell
$PSNativeCommandArgumentPassing = 'Standard'
$runId = [int](Read-Host '대시보드의 실제 실행 번호')
if ($client -eq 'codex') {
    $exe = (Get-Command codex.exe -ErrorAction Stop).Source
    $cliArgs = @($exe, 'exec', '--sandbox', 'workspace-write', '-')
} else {
    $exe = (Get-Command claude.exe -ErrorAction Stop).Source
    $builderTools = 'room_read','room_next','room_activity','room_claim','room_delegate','room_renew','room_artifact_put','room_submit','room_ask'
    $allowed = $builderTools | ForEach-Object { "mcp__team_room__$_" }
    $cliArgs = @($exe, '-p', '--strict-mcp-config', '--mcp-config', "$roleDir/.mcp.json", '--allowedTools') + $allowed
}
$argvJson = ConvertTo-Json -Compress -InputObject $cliArgs
& $roomPython -B -X utf8 "$kit/runner.py" --profile $profileName --run-id $runId --cwd $roleDir --argv-json $argvJson
```

CLI가 비대화형으로 수행할 수 있는 파일 작업·도구 범위는 각 팀원의 계정 및 프로젝트 설정을 따른다. Reviewer·Tester·Docs를 자동화할 때는 공통 조회 도구에 더해 해당 역할의 도구를 지정한다. Reviewer는 `room_artifact_get`·`room_post`, Tester는 `room_verify`·`room_test_report`, Docs는 `room_artifact_get`·`room_docs_publish`를 사용한다. 같은 프로필로 수동 작업과 러너 작업을 동시에 제출하지 않는다. 러너 터미널은 작업 중 열어 두고 종료할 때는 `Ctrl+C`를 쓴다.

## 5. 팀 전체가 확인할 증거

**첫 위임 시연 예시.** 아래는 CSV 요약 CLI를 만드는 주제에서 실제 실행 번호를 N에 넣어 사용할 요청문이다. 네 명의 제안과 반론이 모이고 4번이 명세를 제출한 다음 실행한다.

- **4번 Gemini에게** “실행 N의 명세를 읽어. `summary.py`와 `test_summary.py`를 담당할 상위 작업을 2번 Codex Builder에 `room_delegate`로 배정해. 제목에 3번 Claude Builder에게 테스트 파일을 하위 위임하라는 조건을 적고 작업 번호를 알려줘.”
- **2번 Codex의 작업**은 그 작업을 `room_claim`으로 맡고, 발급된 임대와 부모 작업 번호를 사용해 `test_summary.py`를 3번 Claude에 위임하는 것이다. Codex는 남은 `summary.py`를 구현하고 필요하면 임대를 갱신한다. 자식 제출을 확인한 뒤 자기 산출물을 제출한다.
- **3번 Claude의 작업**은 부모 번호가 있는 자기 작업을 맡아 `test_summary.py`를 작성하고, `room_artifact_put`으로 등록한 SHA를 `room_submit`으로 제출하는 것이다. 두 Builder의 러너가 이미 켜져 있으면 각 러너가 자기 차례를 감지해 CLI를 열고, CLI는 방에서 작업 제목·담당 경로를 읽는다.

| 대시보드 또는 도구에 나타난 기록 | 의미와 다음 행동 |
|---|---|
| 네 명의 좌석 이름만 보임 | 브라우저 등록이 끝났다. 각자 2단계에서 Planner의 읽기 응답을 확인한다. |
| 같은 실행에 제안 4건과 반론 4건 | 4번 Gemini가 명세를 제출하고 구현 작업을 배정할 수 있다. |
| `delegate`만 있고 작업이 `pending` | 배정이 저장됐다. 해당 노트북의 실행 번호·좌석·공급자를 대조하고 Builder 세션이나 러너를 확인한다. |
| 2번 Codex의 `claim`, `parent_id`가 있는 3번 Claude 작업과 그 `claim` | 두 역할이 상위·하위 작업을 실제로 수락했다. `submit`과 산출물 SHA가 도착해야 구현 완료다. |
| 같은 후보 SHA에 독립 리뷰 2건·상호 회신, 시험 영수증·Tester 보고·Docs 발행 | 팀이 같은 코드를 검수했다. 채택된 소스 ZIP과 선택한 Git 대상으로 반영한 커밋은 별도로 확인한다. |

제안은 한국어 완결 문장 15~20개로 제출한다. 브라우저 입장, 역할 코드 교환, 러너 대기, 실제 모델의 제출은 각각 다른 상태다. 관리자 단독 시험의 이벤트는 관리자 테스트 방에서만 보인다.

러너가 `오류`이고 `claim`이나 다음 이벤트가 생기지 않으면, 해당 러너를 멈추고 같은 역할 폴더의 CLI에서 `room_next`를 직접 호출한다. 좌석·역할·실행 번호, 프로젝트 신뢰, MCP 도구 권한을 확인하면 어느 단계에서 멈췄는지 구분할 수 있다.
