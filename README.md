# Flowroom · 해커톤 협업방

팀원(최대 10명)이 각자의 Gemini CLI로 주제를 보내면 집에 둔 호스트 PC의 **Main Agent**가 주제를 하나의 명세로 병합합니다. Main은 같은 주제를 연결된 Builder 좌석 전원에게 동시에 나눠 주고, 자기 하위 에이전트로도 같은 주제를 구현·시험합니다. 각 Builder는 자기 하위 에이전트(Claude Opus 5.6 또는 Codex)로 작업해 결과를 Main에게 제출하고, Main은 모든 결과를 비교해 확정하거나 고칠 점을 적어 다시 배포합니다. 이 문서가 저장소의 유일한 안내서이며, 팀원 ZIP의 `README.md`도 이 파일입니다.

**[팀원용 ZIP 다운로드](https://raw.githubusercontent.com/castle923/Hackathon/main/downloads/team-antigravity.zip)** · **[호스트용 ZIP 다운로드](https://raw.githubusercontent.com/castle923/Hackathon/main/downloads/flowroom-host.zip)**

- 팀원용(`team-antigravity.zip`): 각자 노트북에서 Gemini·Builder를 연결하는 실행기. 사용법은 "4. 팀원 연결".
- 호스트용(`flowroom-host.zip`): 방 서버·대시보드·Main 러너 전체(`src/`와 이 안내서). 압축을 푼 `Flowroom-host` 폴더에서 `host-start.cmd`를 실행합니다. 사용법은 "3. 호스트 서버 켜기".

## 1. 구조

```
팀원 1~10 Gemini CLI ─room_start(주제)──▶ Main Agent (호스트 PC, seat 0, Fable 5.2)
                                             │ ① 주제 병합 → spec
                                             │ ② 같은 명세를 Builder 1~N에게 각자 폴더(builder-N/)로 배정
                                             │    + Main 하위 에이전트(opus-worker·sonnet-coder)가 workspace/에서 기준 구현
                                             ▼
                 Builder 1~N (Claude Opus 5.6 또는 Codex, 각자 하위 에이전트 병렬) → room_submit
                                             ▼
                 Builder 상호 검토 (좌석 1→2→…→N→1, peer_review) → 의견 반영해 개선·재제출
                                             ▼
                 Main: Builder 결과 + 기준 구현 비교 → 좋은 부분만 하나의 프로젝트로 통합
                       room_main_put → room_candidate
                                             ▼
                             Main 시험·판정 ── 허점이 있으면 room_revise 후 재배포 (최대 10회)
                                             │ 주제·기준에 맞으면
                                             ▼
                              decide accepted → 결과물 ZIP (Main 통합본 하나)
```

| 자리 | 누가 | 하는 일 |
|---|---|---|
| Main (seat 0) | 호스트 PC의 Claude Code | 설계·판정은 Fable 5.2, 분석·시험·비교는 하위 에이전트 `opus-worker`(Opus 5.6), 코드 작성은 `sonnet-coder`(Sonnet 5.6). 주제 병합, 배정, 비교, 재배포, 최종 판정. |
| 1~10번 좌석 | 팀원 각자의 노트북 | 모두 Builder입니다(최대 10석). Gemini CLI는 주제를 보내는 역할만 하고, 실제 작업은 러너가 실행하는 Claude Code(Opus 5.6) 또는 Codex가 MCP로 합니다. |

## 2. 작업 흐름 규칙

1. **주제 접수 → 즉시 시작**: 팀원이 `room_start(topic)`을 보내면 직접 요청 실행(v3)이 생기고, Main이 기다리지 않고 바로 명세를 쓴 뒤 Builder 전원에게 병렬로 배정합니다. Main이 명세를 쓰는 사이에 들어온 다른 주제는 같은 실행에 합쳐집니다. 여러 주제를 모아서 시작하고 싶으면 호스트에서 `FLOWROOM_MERGE_SECONDS`(초)를 지정하면 마지막 주제 후 그만큼 기다립니다(기본 0).
2. **병렬 배정**: Main은 같은 명세를 연결된 모든 Builder에게 각자의 폴더(`builder-1/` 등)로 배정합니다. Builder가 구현하는 동안 Main에게 `reference` 차례가 와서, 하위 에이전트로 `workspace/`에 기준 구현과 시험을 만들고 실행해 본 뒤 `room_post(kind='reference')`로 보고합니다(라운드마다 한 번). 그래서 Main이 Builder를 기다리며 놀지 않습니다.
   - **Builder가 없을 때**: 최근 5분 동안 신호를 보낸 Builder 러너가 하나도 없으면 Main이 기다리지 않고 혼자 구현·시험·통합·판정까지 끝냅니다. Main이 후보를 내기 전에 Builder가 연결되면 평소처럼 작업을 배정합니다.
3. **Builder 작업**: Builder는 `room_claim`으로 작업을 받고, 큰 작업은 하위 에이전트로 병렬 처리한 뒤 결과를 취합해 `room_artifact_put → room_submit`으로 Main에게 넘깁니다.
4. **상호 검토** (첫 라운드만): Builder가 두 명 이상이면, 모두 제출한 뒤 각 좌석이 다음 좌석의 작업 결과물 전부(좌석 1→2→…→N→1)를 `room_artifact_get`으로 받아 실행해 보고 `room_post(kind='peer_review', task_id)`로 의견을 남깁니다. 한 좌석이 작업을 둘 이상 맡아도(재배정·분할) 자기 작업은 검토하지 않습니다. 모든 검토가 모이면 작업이 한 번 다시 열리고, 각 Builder는 자기 작업에 달린 의견을 반영해 개선·재제출합니다. 이 단계가 끝나기 전에는 Main이 후보를 낼 수 없습니다. 단, 아직 검토하지 않은 Builder가 모두 응답하지 않으면(러너 신호 끊김·사용량 한도·실행 실패) 남은 검토를 건너뛰고 바로 통합합니다. 재작업 라운드에는 상호 검토가 없습니다.
5. **통합·판정 (결과물은 하나)**: Main은 Builder 결과물과 자기 기준 구현을 비교해 좋은 부분만 골라 **하나의 프로젝트**로 통합하고 `room_main_put(files)`로 올린 뒤 `room_candidate`로 후보를 엽니다. `builder-N/` 폴더는 비교 재료일 뿐 결과물에 들어가지 않습니다. 주제와 완료 기준에 맞으면 `decide(accepted)`, 허점이 있으면 `room_revise`로 고칠 점을 구체적으로 적어 다시 배정합니다(다음 라운드에도 상호 검토 후 다시 통합). 실행당 10라운드까지 반복합니다.
6. **호출 한도**: Builder 에이전트는 한 차례(CLI 1회 실행)에 MCP를 20회까지 호출합니다. 넘으면 결과 업로드(`room_artifact_put`)·제출·`room_ask`만 할 수 있어, 결과를 내거나 막힌 내용을 Main에게 넘깁니다. 활동 보고와 임대 연장은 세지 않습니다.
7. **멈추지 않기**: 모든 에이전트는 헤드리스로 실행되어 승인 창에서 기다리지 않습니다. 승인이 필요하면 바로 실패로 돌아오고, 한 차례는 15분(Main 20분)이 지나면 끊겨 한 번 다시 시도합니다. 호스트가 서버를 다시 켜는 동안 ngrok이 돌려주는 404·502~504는 일시 오류로 보고 계속 다시 시도하므로 팀원 러너가 꺼지지 않습니다(방 서버가 직접 돌려준 404는 오류). 막히면 하위 에이전트 → Builder → Main 순서로 넘기고, Main은 다른 방법(다른 라이브러리, 기능 축소, 목업)을 골라 재배포합니다. 사람만 할 수 있는 일은 `room_ask`로 호스트 대기열에 남깁니다.
   - **질문해도 멈추지 않기**: `room_ask`는 기록만 남깁니다. 질문한 에이전트(Main·Builder 모두)는 답변을 기다리지 않고 같은 차례를 스스로 판단해 끝까지 진행하며, 러너도 질문 직후 차례를 한 번 더 열어 이어서 일하게 합니다. 호스트가 나중에 답하면 그 답변이 다음 차례에 반영됩니다. 한 역할은 같은 단계에서 답변 대기 질문을 하나만 가질 수 있습니다.
   - **멈춘 Builder 건너뛰기**: 한 라운드에서 첫 제출 후 40분(`FLOWROOM_BUILDER_WAIT_MINUTES`, 0이면 끔)이 지나도 제출하지 않은 Builder가 있으면 Main은 기다리지 않고 제출된 결과와 기준 구현으로 통합합니다. 상호 검토나 `room_revise`로 작업이 다시 열렸는데 아무도 재제출하지 않으면 다시 열린 시각부터 40분을 세고, 이전에 제출한 결과물로 통합합니다. 요금제 한도, 노트북 절전, 네트워크 끊김 등 원인과 상관없이 실행이 멈추지 않습니다.
   - **사용량 한도 재배정**: Builder 러너가 요금제 사용량 한도를 감지하면 30분 동안 새 차례를 받지 않고 방에 `limited` 상태를 알립니다. Main은 그 좌석이 맡던 대기 작업을 한도에 걸리지 않은 다른 Builder에게 재배정합니다. 휴대폰 알림을 받으려면 각자 PC에 `FLOWROOM_NOTIFY_URL`을 설정합니다.
   - **나간 Builder 재배정**: Builder 러너는 15초마다 방에 신호를 보냅니다. 러너 창을 닫았거나 PC가 꺼져 신호가 5분 넘게 끊기면, Main은 그 좌석의 대기 작업을 응답하는 다른 Builder에게 재배정합니다. 러너 없이 손으로 작업하는 좌석(러너 신호를 보낸 적이 없는 좌석)은 대상이 아닙니다. 맡길 Builder가 없으면 위의 40분 규칙으로 진행합니다.
   - **이름으로 프로세스 끄지 않기**: 에이전트와 하위 에이전트는 자기가 띄운 프로세스만 그 PID로 끕니다. `taskkill /IM python.exe`·`Stop-Process -Name`·`pkill`처럼 프로그램 이름으로 끄면 같은 PC의 러너·방 브리지(호스트는 방 서버까지)가 함께 꺼져 그 좌석이나 방 전체가 멈춥니다. 2026-12-03 실행 #8에서 Builder가 시험 서버를 끄며 모든 python을 종료해 1번 좌석 러너와 Antigravity 브리지가 꺼진 일이 있었습니다.
8. 상태를 바꾸는 호출에는 새 `request_id`를 쓰고 재시도할 때만 같은 값을 씁니다.

## 3. 호스트 서버 켜기 (Main PC)

### 처음 설치 (새 호스트 PC)

저장소를 내려받거나 [호스트용 ZIP](https://raw.githubusercontent.com/castle923/Hackathon/main/downloads/flowroom-host.zip)을 풉니다. Python 3, Claude Code(로그인), Tailscale(로그인)이 필요합니다. 팀 주소는 아래 "팀 주소 열기 (Tailscale)"에서 한 번 설정합니다. 예비 방법인 ngrok을 쓰면 "처음 한 번 ngrok 설정"을, 결과물 자동 업로드를 쓰면 `gh auth login`을 먼저 합니다. ZIP을 풀었다면 아래 명령의 `src\host-start.cmd`를 `Flowroom-host\host-start.cmd`로 바꿔 실행합니다. 방 기록(`.room-state\`)은 그 폴더 안에 새로 생깁니다.

### 서버 시작

팀 주소는 Tailscale로 열므로 외부 공유 없이(`--no-share`) 시작합니다.

```powershell
& 'src\host-start.cmd' --no-share --publish-remote https://github.com/castle923/Hackathon.git
```

바탕화면 **호스트 시작** 아이콘은 `--no-share` 대신 `--share ngrok`으로 실행해 ngrok 공개 주소를 엽니다. Tailscale로 운영하는 동안에는 아이콘 대신 위 명령을 씁니다.

`host-start.cmd`(`host_start.py`)가 아래를 순서대로 시작하고, 꺼진 구성 요소는 10초 뒤 다시 띄웁니다. 창에서 `Ctrl+C`를 누르면 모두(ngrok·Caddy 포함) 정상 종료합니다. 출력은 `src\.room-state\logs\<이름>.log`에 남습니다. 이미 켜져 있으면 관리자 화면만 다시 엽니다.

| 이름 | 내용 |
|---|---|
| `server` | 방 서버와 관리자 화면 `http://127.0.0.1:8787` |
| `lan` | 같은 Wi-Fi 팀원용 `http://<이 PC 사설 IP>:7410` |
| `share` | 예비용 인터넷 공개 주소. `--no-share`이면 켜지 않습니다. `--share ngrok`이면 ngrok 고정 주소(`managed_share.py`), `--share ip`이면 공인 IP HTTPS(`ip_share.py`, 공유기 포트포워딩 필요) |
| `main` | Main Agent 러너. 차례마다 `%USERPROFILE%\Flowroom\main`에서 `claude -p --model claude-fable-5-2`를 실행합니다. |

- **ngrok은 예비 방법입니다**: Tailscale을 설치할 수 없는 팀원이 있을 때만 씁니다. 주소가 인터넷에 공개되고 무료 한도는 월 20,000건입니다.
- **처음 한 번 ngrok 설정**: 호스트 폴더의 `managed-share.cmd`를 실행해 ngrok 무료 계정의 Authtoken을 저장합니다. 그 뒤로는 아이콘이 묻지 않고 ngrok 공유를 엽니다. 현재 주소는 `src\.room-state\logs\share.log`의 "고정 HTTPS 팀 주소" 줄과 관리자 화면에서 확인합니다.
- **주소 고정**: ngrok 대시보드 **Domains**에서 무료 개발 도메인을 받아 두지 않으면 호스트를 다시 켤 때마다 주소가 바뀝니다(`xxxx-<공인IP>.ngrok-free.app` 형식). 도메인을 받았다면 그 주소를 `src\.room-state\managed-share.origin`에 한 줄로 적어 두면 항상 같은 주소로 열립니다.
- **결과물 GitHub 자동 업로드**: `--publish-remote <저장소 주소>`를 주면 Main이 채택(accepted)한 실행마다 결과물을 그 저장소의 `test/run-N/`에 올리고 PR을 만들어 바로 병합합니다(`publish_results.py`). 내용은 `README.md`(명세·작업·상호 검토·판정·기록), `result/`(Main 통합본), `builders/`(Builder 제출본)입니다. 개발용 작업 사본은 건드리지 않고 `%USERPROFILE%\Flowroom\publish\repo` 전용 사본을 씁니다. 호스트 PC에 `gh`(GitHub CLI) 로그인이 필요하며, 진행 상태는 대시보드 결과 영역에 "GitHub main 병합됨"처럼 표시됩니다. PR 생성이나 병합 중에 실패하면 1분 뒤 다시 시도하며, 이미 열린 PR은 새로 만들지 않고 이어서 병합하고 이미 병합된 PR은 완료로 기록합니다. 직접 내보내려면 `py -3 src\export_run.py <실행 번호> test\run-<번호>`.
- **Main 연결**은 자동입니다. `main` 프로필이 없거나 무효이면 호스트 DB에서 일회용 Main 코드를 발급해 바로 페어링하고, 지시문 `CLAUDE.md`, 하위 에이전트 정의 `.claude\agents\`, 작업 폴더 `workspace\`를 준비합니다. Claude Code는 이 PC에서 한 번 로그인해 두어야 합니다. Main은 승인 질문 없이 실행됩니다(`bypassPermissions`).
- **사용량 한도**: Main이 Claude 사용량 한도에 걸리면 러너가 Sonnet 5.6으로 바꿔 계속 진행합니다. 환경 변수 `FLOWROOM_NOTIFY_URL`에 본인 휴대폰 알림 주소(예: 본인 ntfy 토픽 HTTPS 주소)를 넣어 두면 그 주소로 알림을 보냅니다. 알림을 받으면 claude.ai → 설정 → 사용량 → **제한 초기화**에서 **무료로 초기화**를 직접 누릅니다. 이 버튼은 자동으로 누르지 않습니다.
- 집에 두고 가는 PC는 절전 해제, Windows 업데이트 자동 재시작 연기, 원격 확인 수단(Parsec 등)을 미리 준비합니다.
- 필요 없는 구성 요소는 `--no-lan`, `--no-share`, `--no-main`으로 끕니다.

### 팀 주소 열기 (Tailscale)

팀 주소는 Tailscale 내부 전용(`tailnet only`)입니다. 인터넷에는 공개되지 않고, 호스트가 초대한 사람의 기기에서만 열립니다. 그래서 **팀원도 각자 Tailscale을 설치해야 합니다.**

1. **호스트 PC 준비(한 번)**: [Tailscale](https://tailscale.com/download/windows)을 설치하고 로그인합니다. 관리 화면의 DNS 설정에서 MagicDNS와 [HTTPS 인증서](https://tailscale.com/docs/how-to/set-up-https-certificates)를 켭니다.
2. **주소 만들기(한 번)**: 서버를 켠 상태에서 호스트 폴더의 `team-network.cmd`를 실행합니다. `https://<PC 이름>.<tailnet 이름>.ts.net` 주소를 만들어 협업방에 저장합니다. PC를 다시 켜도 유지됩니다. 나중에 ngrok으로 열었다면 팀 주소가 바뀌므로 다시 실행합니다.
3. **팀원 초대(사람마다 한 번)**: [Machines](https://console.tailscale.com/admin/machines)에서 호스트 PC의 **⋯ → Share**를 누르고, 이메일로 초대하거나 초대 링크를 복사해 보냅니다. 이 방법은 호스트 PC 한 대만 공유합니다. 링크는 기본이 1회용이고 쓰지 않으면 30일 뒤 만료됩니다. 링크를 가진 사람이 접속 권한을 얻으므로 공개된 곳에 올리지 않습니다.
4. **전달할 것**: Tailscale 초대, 협업방 주소, 방 초대 코드(아래 "초대"), 좌석 번호. Tailscale 초대는 주소에 접속하는 권한이고 방 초대 코드는 좌석에 입장하는 권한이라 둘 다 필요합니다. 실제 주소는 이 저장소에 적지 않고 팀원에게 직접 보냅니다.

### 관리자 화면에서 하는 일

**관리자로 들어가기**: 바탕화면 **호스트 시작**을 더블클릭하면 관리자 코드를 자동으로 발급해 `http://127.0.0.1:8787/#admin=<코드>`를 기본 브라우저로 열므로 코드를 입력할 필요가 없습니다. 이미 켜져 있으면 관리자 화면만 다시 엽니다. 직접 발급하려면 `py -3 server.py --db .room-state\room.sqlite3 admin-code --open`(`--open`을 빼면 코드만 출력)을 실행합니다. 코드는 5분 동안 한 번만 쓸 수 있고, 새로 발급하면 쓰지 않은 이전 코드는 무효가 됩니다. 호스트 PC의 `127.0.0.1` 주소에서만 통하며, 주소의 `#admin=` 부분만 바꿨다면 새로고침해야 읽힙니다. 서버를 재시작하면 관리자 로그인이 풀리므로 아이콘을 다시 누릅니다(팀원 좌석·연결은 그대로입니다).

- **초대**: 사전 승인 초대 코드(20분, 1회용)를 발급해 팀원에게 주소와 함께 전달합니다. 명령으로는 `py -3 server.py --db .room-state\room.sqlite3 invite <좌석> --preapproved`.
- **좌석 연결 끊기**: 0(Main)~10번 좌석의 세션·기기·브리지 연결을 끊습니다. 끊긴 좌석의 작업은 Main이 다른 Builder에게 재배정합니다. 팀원도 대시보드의 **나가기**로 자기 좌석을 같은 방식으로 비울 수 있습니다.
- **연결 표시**: 대시보드의 "Builder 연결 N / 10"은 입장한 좌석 가운데 진행 중인 실행에서 러너가 응답하는 좌석만 셉니다. 러너가 90초 넘게 응답하지 않으면 좌석 카드에 "응답 지연", 에이전트 맵에 "연결 끊김 · 러너 응답 없음"으로 보입니다. 좌석 자체는 연결 끊기를 해야 목록에서 빠집니다.
- **실행 숨기기**: 실행 목록에서 숨깁니다(기록은 남고 에이전트도 더 이상 따라가지 않음). 같은 곳에서 다시 표시할 수 있습니다.
- **실행 중단**: 멈춘 실행(러너가 끊긴 실행, 예전 방식 실행 등)을 취소로 닫습니다. 진행 중인 실행만 목록에 나오고 확인 창을 거칩니다. 기록은 남지만 다시 열 수 없습니다. 명령으로는 `py -3 server.py --db .room-state\room.sqlite3 stop <실행 번호>`. 끝까지 진행된 실행은 Main 판정으로 자동으로 닫히므로 따로 할 일이 없습니다.
- **요청 입력**: 새 실행 주제를 직접 입력할 수 있습니다.

## 4. 팀원 연결 (각자 노트북)

전날 사전 점검 때 0~5를 끝내 두고, 당일에는 6만 합니다. **순서는 브라우저 입장이 먼저입니다.** 두 실행기 모두 입장한 좌석 화면에서 발급하는 연결 코드가 필요합니다.

0. **미리 준비**: Claude Code(`claude`) 또는 Codex(`codex`) 중 하나를 설치하고 터미널에서 한 번 열어 본인 계정으로 로그인해 둡니다. 실제 작업은 이 CLI가 본인 계정과 한도로 합니다. 키트는 이 CLI를 설치하지 않습니다(없으면 "CLI를 찾을 수 없습니다"로 멈춥니다). Python 3.13·MCP 패키지·Antigravity CLI는 키트가 처음 실행될 때 자동으로 준비합니다(Python은 `winget`으로 설치하므로 `winget`이 없는 PC는 Python 3.10 이상을 직접 설치합니다). GitHub 계정은 필요 없습니다.

   **Tailscale 설치(필수)**: 협업방 주소는 Tailscale에 연결된 기기에서만 열립니다. 브라우저만 쓰는 사람과 Builder 모두, 접속할 PC마다 설치합니다.
   1. 호스트가 보낸 Tailscale 초대 링크를 열고 본인 계정으로 로그인해 수락합니다. 계정이 없으면 이때 만듭니다. 학교·회사가 관리하는 계정은 수락 권한이 없을 수 있으니 개인 계정을 씁니다.
   2. [Tailscale](https://tailscale.com/download/windows)을 설치하고 **초대를 수락한 계정**으로 로그인합니다.
   3. Windows 알림 영역의 Tailscale 아이콘이 연결됨(Connected)인지 확인합니다. 작업하는 동안 계속 켜 둡니다.

   주소가 열리지 않으면 Tailscale이 켜져 있는지, 수락한 계정과 로그인한 계정이 같은지, `.ts.net`까지 전체 주소를 입력했는지 확인합니다. 그래도 안 되면 본인 Tailscale 관리 화면의 DNS 설정에서 MagicDNS가 켜져 있는지 봅니다.
1. **받을 것과 입장**: 호스트에게 협업방 주소(`https://….ts.net`), 개인 초대 코드(20분, 1회용), 좌석 번호를 받습니다. Tailscale을 켠 상태로 브라우저에서 주소를 열고 초대 코드로 좌석에 입장합니다. 이 탭은 연결이 끝날 때까지 열어 둡니다.
2. **키트 받기**: 맨 위 **팀원용 ZIP 다운로드**로 `team-antigravity.zip`을 받아 풀면 `Flowroom` 폴더가 나옵니다. 또는 아래 명령으로 `%USERPROFILE%\Flowroom\kit`에 받아 풀고 3번까지 이어서 실행할 수 있습니다.

   ```powershell
   iwr https://raw.githubusercontent.com/castle923/Hackathon/main/setup.ps1 -OutFile $env:TEMP\flowroom-setup.ps1
   powershell -ExecutionPolicy Bypass -File $env:TEMP\flowroom-setup.ps1 -Room <협업방 주소>
   ```

3. **Gemini 연결 (주제 전달 담당)**: `Flowroom` 폴더의 `Antigravity-연결.cmd`를 더블클릭하고 협업방 주소를 붙여넣습니다. 안내가 나오면 브라우저 좌석 화면에서 **Gemini Planner 연결 승인**을 누릅니다. 승인 버튼이 어려우면 좌석 화면 **CLI 연결 코드**에서 `Planner · 계획`·`Gemini` 코드(5분)를 발급하고 `& '.\Antigravity-연결.cmd' --code`로 붙여넣습니다. 처음이면 Gemini(Google 계정) 로그인 창이 뜹니다. Gemini는 CLI 또는 Antigravity IDE에서 쓸 수 있습니다(아래 "Antigravity IDE에서 쓰기").
4. **Builder 연결 (실제 작업 담당)**: `Flowroom` 폴더에서 PowerShell을 열고 아래를 실행합니다(Codex면 `--client codex`). 더블클릭하면 실행 번호를 따로 물으므로 `--all-runs`를 붙여 명령으로 실행합니다. 좌석 화면 **CLI 연결 코드**에서 `Builder`·같은 CLI로 새로 발급한 코드(5분)를 붙여넣습니다.

   ```powershell
   & '.\CLI-역할-연결.cmd' --client claude --all-runs
   ```

5. **전체 권한 사전 동의**: 처음 실행할 때 전체 권한 안내가 나옵니다. `AGREE`를 입력하면 이 Builder는 승인 질문 없이 실행됩니다(Claude `bypassPermissions`, Codex 작업 폴더 쓰기 + 네트워크 허용). 동의는 Builder 폴더에 저장되어 다음부터 묻지 않습니다. 에이전트가 확인 없이 파일을 바꾸고 명령·설치를 실행하므로 비밀번호·개인 파일이 없는 노트북에서만 동의합니다. 미리 동의하려면 `--full-access`를 붙입니다. **이 러너 창은 끝날 때까지 닫지 않습니다.**
6. **당일 사용**: 러너 창을 열어 두면 차례가 올 때마다 Builder가 자동으로 일합니다. 주제는 Gemini CLI나 Antigravity IDE 채팅에서 "team_room으로 주제 보내 줘: <주제>"로 보내거나 대시보드 **새 주제**에 입력합니다. 상태는 "협업방 진행 상황 알려 줘"로 확인합니다. **주제는 Builder 러너(4번)가 켜진 뒤에 보냅니다.** 러너가 없으면 Main이 일을 나눌 Builder가 없습니다.
7. **잠시 빠지기·나가기**: 잠시 빠질 때는 러너 창에서 `Ctrl+C`를 누릅니다. 다시 4번 명령을 실행하면 같은 좌석으로 돌아옵니다. 완전히 나갈 때는 대시보드 왼쪽 **팀 좌석** 아래 **나가기**를 누릅니다. 호스트의 좌석 연결 끊기와 같아서 이 좌석의 브라우저·CLI 연결이 모두 끊기고, 맡은 작업은 Main이 다른 Builder에게 넘깁니다. 다시 들어오려면 호스트에게 새 초대 코드를 받습니다.

**코드는 처음 한 번만**: 초대·연결 코드는 일회용이고 짧게 만료되지만, 한 번 연결하면 PC에 저장됩니다. 브라우저는 기기를 30일 기억하고, CLI 연결은 7일이며 쓰는 동안 자동으로 연장됩니다. 그래서 다음부터는 브라우저를 다시 열거나 `.cmd`만 실행하면 코드 없이 연결됩니다. 호스트가 서버를 재시작해도 다시 받을 필요가 없습니다(러너는 재시작 동안 다시 시도하며 기다립니다). 새 코드가 필요한 경우는 **나가기**·호스트의 연결 끊기 뒤, 7일 넘게 쓰지 않았을 때, 다른 PC·다른 CLI로 바꿀 때, 협업방 주소가 바뀌었을 때(`--reconnect`)뿐입니다.

**키트 업데이트**: 키트가 바뀌었다는 공지를 받으면 새 ZIP을 받아 같은 자리에 풀고, 러너 창을 `Ctrl+C`로 닫은 뒤 4번 명령만 다시 실행합니다. 연결은 그대로 유지되므로 코드는 필요 없습니다.

같은 Wi-Fi 주소(`http://192.168.x.x:7410`)는 한 번 신뢰 여부를 묻습니다(`--trusted-lan`으로 생략). 잘못 연결했으면 `--reconnect`로 다시 연결합니다. 계정 비밀번호와 초대·연결 코드는 본인이 직접 입력합니다. 모델 호출은 각자의 계정과 한도를 사용합니다.

### Antigravity IDE(데스크톱 앱)에서 쓰기

Gemini CLI 대신 Antigravity IDE 화면에서 주제를 보내고 진행 상황을 볼 수 있습니다. Builder 작업(Claude·Codex)은 계속 키트의 러너가 합니다.

1. **연결(한 번)**: 위 3번의 `Antigravity-연결.cmd`(또는 `setup.ps1`)를 실행하면 두 곳에 `team_room`이 등록됩니다.
   - CLI용: 작업 폴더의 `.agents\mcp_config.json`
   - IDE용: 전역 `%USERPROFILE%\.gemini\config\mcp_config.json`
   - 작업 폴더에는 Gemini 지침 `GEMINI.md`도 생깁니다(이미 있으면 그대로 둡니다).
2. **IDE 열기**: Antigravity IDE가 이미 열려 있었다면 완전히 닫았다가 다시 엽니다(전역 MCP 설정은 시작할 때 읽습니다). **File → Open Folder**로 실행기가 알려 준 작업 폴더(`%USERPROFILE%\Flowroom\<방 번호>`)를 엽니다.
3. **도구 확인**: 에이전트 패널의 MCP 서버 목록에 `team_room`이 보이는지 확인합니다. 처음 도구를 쓸 때 허용을 물으면 `team_room`만 허용합니다.
4. **사용(요청할 때만 동작)**: 에이전트 채팅에 아래처럼 말합니다. 지침에 따라 Gemini는 요청이 있을 때만 방 도구를 쓰고, 직접 코드를 만들지 않습니다.
   - "team_room으로 주제 보내 줘: <주제>" → `room_start`
   - "협업방 진행 상황 알려 줘" → `room_read`
   - "실행 N번 지금 단계 알려 줘" → `room_next`
5. **끊기·다시 연결**: 연결이 끊기면(좌석 연결 끊기, 7일 만료) `Antigravity-연결.cmd --reconnect` 또는 `--code`로 다시 연결합니다.

## 5. 결과물

채택된 실행의 대시보드에서 **채택한 소스 받기 (.zip)**를 누르면 Main이 통합한 프로젝트 하나를 받습니다. 채택 전이면 같은 자리의 **마지막 후보 받기 (.zip, 미채택)**로 최신 통합 후보를 받습니다. 실행마다 사건·작업·산출물 SHA가 대시보드와 `room_read`에 남습니다.

## 6. 저장소 구성과 시험

| 폴더 | 내용 |
|---|---|
| `src/` | 방 서버(`server.py`·`engine.py`·`auth.py`·`artifacts.py`), 웹 화면, 브리지·러너, 호스트 런처, 팀원 실행기(`.cmd`) |
| `tests/` | 회귀 시험과 시험 기록(`tests/records/`) |
| `downloads/` | 팀원용 `team-antigravity.zip`과 호스트용 `flowroom-host.zip` (`py -3 src\package_kit.py`로 둘 다 다시 생성) |
| `projects/`, `csv-verifier/` | 예제 프로젝트와 독립 검증기 |
| 루트 `bridge.py`, `runner.py` | 이전 경로로 저장된 MCP 설정·러너 스크립트용 호환 파일 (실제 코드는 `src/`) |

```powershell
py -3 -B -m unittest discover -s tests -t .
```

## 7. 현재 상태 (2026-12-04)

**동작**
- 좌석은 최대 10석이고 모두 Builder입니다(4석 방의 기존 DB도 자동으로 10석으로 넓혀지며 멤버는 유지됩니다). Gemini CLI는 주제 전달만 하고, Builder 작업은 Claude Code(Opus 5.6, 하위 에이전트 병렬) 또는 Codex가 합니다.
- Main은 Fable 5.2로 설계·판정하고 하위 에이전트 `opus-worker`(Opus 5.6)·`sonnet-coder`(Sonnet 5.6)로 기준 구현·시험·비교를 합니다. Tester·Reviewer 좌석 없이 Main이 직접 판정합니다(연결된 Tester·Reviewer가 있으면 그 보고도 판정에 반영됩니다).
- Builder 상호 검토(서로의 결과물 실행·의견 → 개선·재제출)와 Main 통합본 하나만 결과물로 내는 흐름을 넣었습니다(엔진 시험으로 확인, 실제 방 종단 시험은 아직).
- Builder 한 차례당 MCP 20회 한도, 차례당 15분(Main 20분) 제한과 1회 재시도, 사용량 한도 시 Sonnet 전환과 선택형 알림을 넣었습니다.
- 대시보드: 문서 인포그래픽 틀(상단 문서 머리줄·제목, 모델 카드 3장, 도는 루프 흐름도, 하단 OUTPUT·TOOLS·RULES)을 씌우고, 안쪽 에이전트 맵(Gemini 별·Main 행성)은 그대로 둡니다. 별은 미리 떠 있지 않고 팀원이 좌석에 연결될 때마다 떠올라 Main 주위에 고르게 자리 잡으며, 연결이 끊기면 사라집니다.
- 팀 주소는 Tailscale 내부 전용으로 운영합니다(2026-12-28 기준). ngrok은 예비 방법입니다.
- 호스트는 바탕화면 **호스트 시작**(ngrok 공유) 하나로 방 서버·LAN·외부 공유·Main 러너를 시작합니다. 아이콘 실행 → ngrok 주소 발급 → 외부 3개국 노드 HTTP 200을 확인했습니다(2026-12-03). ngrok 무료 개발 도메인으로 주소를 고정해 호스트를 재시작해도 팀 주소가 바뀌지 않습니다.
- 팀원은 대시보드 **나가기**로 자기 좌석을 비울 수 있습니다(2026-12-04).

**검증**
- 회귀 시험: 전체 통과, 실패 2건(`test_real_cmd_*`)은 이 호스트에서 한글 이름 `.cmd`를 직접 실행하는 환경 문제이며 기능과 무관합니다.
- 이 PC의 Claude Code에서 `claude-fable-5-2`·`claude-opus-5-5`·`claude-sonnet-5-5` 모델과 `bypassPermissions` 실행, Codex의 네트워크 허용 설정 실행을 확인했습니다.
- ngrok 외부 접속: 외부 점검 서비스 3개국 노드에서 HTTP 200을 확인했습니다(2026-12-02).

**아직 확인하지 않은 것**
- 새 구조(전원 Builder, Main 하위 에이전트 비교)로 실제 방에서 주제 1건을 끝까지 진행하는 종단 시험.
- Builder 하위 에이전트가 Codex일 때 하위 에이전트 병렬 실행(Codex에는 Claude Code의 Agent 도구가 없어 단일 에이전트로 작업합니다)과 웹 검색.
- 팀원 4명 외부 접속 시 ngrok 무료 한도(월 20,000건) 소진 속도. Builder 러너는 15초마다 확인하므로 Builder 4명이 실행 하나를 따라가면 시간당 약 1,900건(확인 요청만)입니다. 지금은 Tailscale을 쓰므로 ngrok으로 열 때만 해당합니다.
- 외부 팀원이 Tailscale 공유 초대를 받아 다른 네트워크에서 입장하고 Builder까지 연결하는 과정.
