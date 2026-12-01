# 4인 해커톤 협업방과 agent-relay 비교

Flowroom v2는 Relay 비교에서 확인한 공백을 채워 **별도 Tester·Docs, 노트북 러너, 호스트 질문·답변, 실제 Git 반영**을 연결했다. 네 Gemini Planner의 토론과 독립 교차 검토는 유지했다. 첫 접수 CSV 프로젝트는 로컬 bare 원격에 머지 커밋을 게시한 뒤 별도 복제본에서 실행과 시험을 확인했다. [협업방 운영법](README.md) · [생성 프로젝트](projects/relay-intake-demo/docs/flowroom-run-1.md) · [로컬 증거](projects/relay-intake-demo-evidence.json)

비교 기준은 팀원 저장소 `didgustmd23/agent-relay`의 `main` 커밋 `fda5f1f691ee11c25a59a444e37381c2ad8d922d`다. Git으로 저장소와 브랜치가 일치하는 것을 확인했다. 아래에는 두 구현의 코드, Relay 판정 로직 시험 3건, Flowroom의 로컬 회귀·리허설 결과를 사용했다. [비교한 커밋](https://github.com/didgustmd23/agent-relay/commit/fda5f1f691ee11c25a59a444e37381c2ad8d922d) · [현재 방 검증 기록](STATUS.md)

## IP와 포트 연결

팀원의 허브는 브라우저와 에이전트를 한 TCP 포트에서 받는다. 브라우저는 `http://호스트IP:7410/`, 러너는 Bearer 인증을 사용하는 Streamable HTTP `/mcp`에 연결한다. 팀원 설명서는 같은 LAN이나 연결된 사설망에서 HTTP를 사용하는 절차를 제시한다. 다른 인터넷 회선에서 집 PC까지 자동으로 경로를 열어 주는 서비스는 이 코드에 포함되어 있지 않다. [팀원 네트워크 안내](https://github.com/didgustmd23/agent-relay/blob/fda5f1f691ee11c25a59a444e37381c2ad8d922d/README.md#L214-L222) · [허브 전송 코드](https://github.com/didgustmd23/agent-relay/blob/fda5f1f691ee11c25a59a444e37381c2ad8d922d/src/hub.js#L417-L453)

Flowroom도 같은 포트와 두 경로를 제공한다. 팀 접속 실행기는 선택된 사설 IPv4에서 수신하며 기존 방 DB를 사용한다. 브라우저는 개인 초대로 빈 좌석을 선택하고, MCP는 해당 좌석에서 발급한 역할별 자격으로 호출한다. 운영자 전용 초대 발급은 호스트의 8787 포트에서만 가능하다. [실행기](team_lan.py) · [MCP 전송](lan_mcp.py) · [사용법](README.md)

## 같은 주제를 보냈을 때

| 질문 | Flowroom v2 | agent-relay |
|---|---|---|
| 누가 계획을 결정하나? | 좌석별 Gemini Planner 네 개가 제안하고 다른 좌석에 반론한다. 4번 Gemini가 합의 명세를 작성한다. 판단을 담은 발언은 15~20문장으로 검증한다. | Gemini·웹·CLI에서 주제를 제출한다. 허브가 planner 하나에 계획을 맡기고 보고된 단계에 따라 일을 배정한다. 제공되는 Gemini 역할은 주제와 질문을 중계한다. [계획 실행](https://github.com/didgustmd23/agent-relay/blob/fda5f1f691ee11c25a59a444e37381c2ad8d922d/src/project.js#L105-L142) · [Gemini 역할 정의](https://github.com/didgustmd23/agent-relay/blob/fda5f1f691ee11c25a59a444e37381c2ad8d922d/gemini/GEMINI.md#L3-L24) |
| 모델은 어떻게 일하기 시작하나? | 같은 팀 포트의 HTTP MCP, 로컬 stdio 브리지 또는 역할별 러너로 연결한다. 러너는 고정된 로컬 명령과 서버 행동 키를 사용해 새 작업이 있는 역할을 시작한다. [러너](runner.py) · [MCP](bridge.py) | 러너가 허브의 HTTP MCP에서 일을 받아 해당 기기에서 Claude Code 또는 Codex를 시작한다. 기기별 CLI 설치·인증과 러너 실행이 선행된다. [모델 실행기](https://github.com/didgustmd23/agent-relay/blob/fda5f1f691ee11c25a59a444e37381c2ad8d922d/src/agents.js#L70-L117) · [MCP 연결](https://github.com/didgustmd23/agent-relay/blob/fda5f1f691ee11c25a59a444e37381c2ad8d922d/src/client.js) |
| 병렬 결과는 어떻게 Git에 들어가나? | 지정 좌석·경로에서 한 단계 하위 위임을 허용한다. 호스트가 파일 스냅샷을 합쳐 후보 해시를 만들고, 채택 후 지정 Git 브랜치에 반영한다. Git 기준이 이동하면 동기화를 멈춘다. [Git 반영](git_delivery.py) | planner가 기능별 작업 묶음을 정한다. 러너는 각 작업의 Git worktree에서 구현·시험하고, 허브가 병렬 결과를 합칠 작업을 배정한다. 산출물은 Git 브랜치이며 설정에 따라 원격에 push한다. [기능별 배정·병합](https://github.com/didgustmd23/agent-relay/blob/fda5f1f691ee11c25a59a444e37381c2ad8d922d/src/project.js#L319-L375) · [Git 처리](https://github.com/didgustmd23/agent-relay/blob/fda5f1f691ee11c25a59a444e37381c2ad8d922d/src/runner.js#L118-L168) |
| 누가 최종 품질을 확인하나? | 후보 SHA에 독립 리뷰·상호 답변 두 건씩, 시험 통과, 차단 의견 해소가 필요하다. Tester가 같은 영수증을 대조하고 Docs가 인수 문서를 발행해야 채택된다. [상태 전이](engine.py) · [시험 증거와 ZIP](artifacts.py) | tester·reviewer 보고를 해석해 수정·재검사를 예약한다. 리뷰가 없는 계획에는 최종 리뷰를 덧붙인다. 기능별 리뷰가 있으면 같은 자동 추가 규칙이 적용되지 않는다. [리뷰 배치](https://github.com/didgustmd23/agent-relay/blob/fda5f1f691ee11c25a59a444e37381c2ad8d922d/src/project.js#L228-L237) |
| 다른 네트워크의 팀원은 어떻게 들어오나? | 도달 가능한 사설 IP의 HTTP 7410 또는 개통된 외부 HTTPS 경로에서 초대와 승인을 거쳐 좌석·기기 세션을 받는다. 회수하면 브라우저와 MCP 접근이 끊긴다. 호스트 관리자는 루프백 전용 코드로 네 좌석을 비워 두고 입장한다. | 설정된 Bearer 토큰에 역할과 쓰기 권한을 둔다. 루프백 밖에 바인딩하려면 토큰이 필요하다. 자체 서버는 HTTP이고 팀 사설망 또는 별도 암호화 경로를 준비해야 한다. 네 자리 가입·승인·재입장 흐름은 현재 방 쪽에 있다. [Relay 인증](https://github.com/didgustmd23/agent-relay/blob/fda5f1f691ee11c25a59a444e37381c2ad8d922d/src/hub.js#L360-L396) · [Relay 네트워크 안내](https://github.com/didgustmd23/agent-relay/blob/fda5f1f691ee11c25a59a444e37381c2ad8d922d/README.md#L216-L221) |
| 사람이 결정해야 하는 질문은 어떻게 다루나? | 현재 행동을 맡은 역할이 질문하고 해당 역할은 응답을 기다린다. 루프백 관리자 답변은 같은 역할의 다음 행동 키에 반영된다. [질문과 다음 행동](engine.py) | `needs_input`으로 대기하고, 운영자가 답하면 이전 작업 브랜치와 문답을 담아 다시 배정한다. [답변 후 재배정](https://github.com/didgustmd23/agent-relay/blob/fda5f1f691ee11c25a59a444e37381c2ad8d922d/src/store.js#L278-L305) |
| 운영자는 진행을 어떻게 확인하나? | 현재 단계, 다음 담당자, 자식 작업, 검토, 역할별 러너의 마지막 응답, 채택 ZIP과 Git 상태를 확인한다. 러너 응답이 90초 넘게 없으면 지연으로 표시한다. [대시보드](app.js) | 기기·역할·작업 수, 마지막 응답, 프로젝트, 대기 질문을 함께 본다. 최근 60초 안에 받은 신호로 온라인을 표시한다. [상태 계산](https://github.com/didgustmd23/agent-relay/blob/fda5f1f691ee11c25a59a444e37381c2ad8d922d/src/hub.js#L403-L414) |
| 무인 운영이 멈추는 지점은? | 실행당 45분·실질 발언 24회와 작업 임대가 적용된다. 자식 종료·제출이 불확실하면 수동 확인으로 넘긴다. 공급자 로그인·승인·한도는 각 CLI가 관리한다. | 러너가 접속을 재시도하고 임대 만료 때 작업을 재배정한다. 공급자 로그인·사용 한도는 별도다. 러너별 동시 작업 기본값은 1, 작업 제한 시간은 30분이다. [재접속과 보고 재시도](https://github.com/didgustmd23/agent-relay/blob/fda5f1f691ee11c25a59a444e37381c2ad8d922d/src/runner.js#L257-L315) · [설정 기본값](https://github.com/didgustmd23/agent-relay/blob/fda5f1f691ee11c25a59a444e37381c2ad8d922d/src/config.js#L113-L129) |

## 같은 ‘완료’가 의미하는 것

Relay의 실제 `Store`와 `Orchestrator`를 Node 24.20.0의 메모리 SQLite에서 실행했다. 시험마다 ‘버튼 구현 → 리뷰’ 계획을 만들고 모의 작업자가 수령·보고했다. 작업 보고의 상태는 모두 `done`으로 고정하고 리뷰 본문만 바꿨다. 모델 호출이나 Git 쓰기 없이 허브가 어떤 결정을 내리는지 확인하는 시험이다. [판정 해석](https://github.com/didgustmd23/agent-relay/blob/fda5f1f691ee11c25a59a444e37381c2ad8d922d/src/project.js#L74-L80) · [재검사 한도](https://github.com/didgustmd23/agent-relay/blob/fda5f1f691ee11c25a59a444e37381c2ad8d922d/src/project.js#L283-L295) · [최종 상태](https://github.com/didgustmd23/agent-relay/blob/fda5f1f691ee11c25a59a444e37381c2ad8d922d/src/project.js#L378-L392)

| Relay에 넣은 리뷰 | 리뷰 횟수 | 관찰한 프로젝트 결과 |
|---|---:|---|
| 정상적인 승인 판정 | 1 | `done` |
| 판정 필드가 없는 일반 텍스트 | 1 | `done`. 재검사를 요청하지 않았다. |
| 매번 수정 요청. 최대 수정 2회 | 3 | 최초 리뷰와 재검사 2회를 거친 뒤 `done`. 요약에 미해결 지적이 남았다는 경고가 붙었다. |

v1 CSV 리허설은 실패 후보를 보류하고 수정 후보가 필수 시험과 독립 교차 검토를 통과한 뒤 채택했다. v2는 Tester의 영수증 대조와 Docs 발행을 추가했다. 별도의 Git 상태 `synced`는 원격에서 머지 커밋을 다시 확인해야 성립한다. [v1 증거](REHEARSAL.json) · [v2 증거](projects/relay-intake-demo-evidence.json)

## 구현에 반영한 필수 항목과 현장 검증

| 전에 부족했던 항목 | 현재 구현과 검증 | 현장 확인 |
|---|---|---|
| 역할 인계와 운영자 Q&A | 독립 Tester·Docs, 인증된 역할 질문과 호스트 답변, 다음 행동 키를 구현했다. 합성 메시지로 다섯 역할의 MCP/HTTP 흐름과 문서 발행을 실행했다. | 실제 네 노트북에서 제안·구현·교차 검토·시험 보고·문서 발행을 하나의 실행 ID로 추적한다. |
| CLI 재기동과 관측 | 프로필별 러너, 상태 보고와 중복 기동 방지를 구현했다. 테스트용 로컬 자식으로 시작·실행·중단·상태를 확인했다. [러너 시험](test_runner.py) | 각 팀원 공식 CLI의 지원 모드·로그인을 확인한 뒤 별도 회선에서 재연결, 실제 응답과 제출을 확인한다. |
| 재현 가능한 Git 프로젝트 | 채택 스냅샷, 작업·머지 커밋, 로컬 원격 반영 및 별도 복제본의 재현 시험을 확인했다. 기존 프로젝트의 범위 보존과 원격 변경 시 중단도 로컬 Git 시험으로 확인했다. [Git 시험](test_git_delivery.py) · [실제 프로젝트 증거](projects/relay-intake-demo-evidence.json) | 팀이 승인한 실제 원격과 브랜치에서 호스트 계정 인증·권한을 확인한다. 이 작업에서는 외부 push를 하지 않았다. |

Relay 러너는 `claim_task`·`heartbeat`·`report_task`와 Git 브랜치를 사용한다. Flowroom은 좌석·역할이 묶인 `room_claim`·`room_renew`·`room_submit`, 파일 해시와 별도의 호스트 전용 Git 동기화를 사용한다. 두 러너의 도구 계약과 결과 형식이 달라 상호 연결에는 별도 어댑터가 필요하다. 실제 네 노트북과 모델별 품질·시간·비용은 실측 전이다. [Relay 도구](https://github.com/didgustmd23/agent-relay/blob/fda5f1f691ee11c25a59a444e37381c2ad8d922d/src/hub.js#L264-L330) · [Flowroom MCP 도구](bridge.py)
