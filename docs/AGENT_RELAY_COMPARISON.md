# Flowroom과 agent-relay의 팀원 작업 방식

팀원이 같은 주제를 받았을 때의 역할, 로컬 모델 연결, 결과 확인 방식을 비교한다. agent-relay 비교 기준은 커밋 `fda5f1f`다. [비교한 agent-relay 버전](https://github.com/didgustmd23/agent-relay/tree/fda5f1f691ee11c25a59a444e37381c2ad8d922d)

| 팀원의 작업 | Flowroom | agent-relay |
|---|---|---|
| 주제 논의 | 네 좌석의 Gemini Planner가 제안과 반론을 제출한다. 4번 좌석이 합의한 내용을 명세로 정리한다. | 한 Planner가 주제를 작업 단위로 나누고 Gemini 역할이 주제와 질문을 중계한다. |
| 모델 연결 | 각 팀원이 자기 노트북에서 Gemini를 연결하고, 담당 역할의 Codex 또는 Claude를 별도 프로필로 연결한다. 로컬 러너를 켜면 자기 역할의 다음 작업을 확인한다. | 기기의 러너가 작업을 받아 해당 기기에서 Claude Code 또는 Codex를 시작한다. |
| 구현 인계 | Builder가 맡은 경로의 일부를 다른 Builder에 하위 위임할 수 있다. 작업 번호와 산출물 SHA로 진행을 확인한다. | 기능별 Git 작업 디렉터리와 브랜치에서 구현하고 결과를 보고한다. |
| 완료 확인 | 같은 후보에 대한 독립 리뷰, Tester의 시험 보고, Docs의 인수 문서를 확인한다. 채택된 소스와 당일 결과물 저장소의 반영 커밋을 각각 확인할 수 있다. | 작업 보고 상태와 리뷰 결과로 다음 단계를 결정한다. |

팀원 설정에는 [Flowroom 팀원 가이드](TEAM_SETUP.md)를 사용한다. 동작을 비교한 원본은 [agent-relay의 Gemini 역할](https://github.com/didgustmd23/agent-relay/blob/fda5f1f691ee11c25a59a444e37381c2ad8d922d/gemini/GEMINI.md), [작업 분배](https://github.com/didgustmd23/agent-relay/blob/fda5f1f691ee11c25a59a444e37381c2ad8d922d/src/project.js), [러너](https://github.com/didgustmd23/agent-relay/blob/fda5f1f691ee11c25a59a444e37381c2ad8d922d/src/agents.js)에서 확인할 수 있다.

Flowroom이 생성한 결과물의 형태는 [접수 CSV 집계 예제](../projects/relay-intake-demo/docs/flowroom-run-1.md)에서 볼 수 있다. 예제는 합성 데이터를 사용한다.
