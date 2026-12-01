# ngrok으로 협업방 외부 공유

ngrok은 선택형 외부 공유 경로입니다. 바탕화면의 **협업방 외부 접속 열기**는 [공인 IP 직접 접속](HOST_README.md#공인-ip와-포트로-열기)을 엽니다. ngrok을 선택하면 호스트 PC에서 기존 Flowroom 방에 ngrok 개발 도메인 하나를 연결합니다. 다른 집, 기숙사, 모바일 데이터에 있는 팀원 네 명은 같은 HTTPS 주소로 접속해 **Gemini 01~04** 중 각자의 좌석에 입장합니다. 브라우저 입장에는 팀원용 ngrok 계정, VPN, 설치가 필요 없습니다. 별도 중계 서버나 집 공유기 포트 전달도 필요 없습니다.

## 호스트에서 처음 한 번 준비

1. 호스트 PC에 ngrok Windows 에이전트를 설치합니다. 공식 페이지에서 Microsoft Store 설치 또는 Windows 실행 파일을 선택할 수 있습니다. [Windows 공식 다운로드](https://ngrok.com/download/windows?tab=install)
2. 프로젝트 폴더에서 [managed-share.cmd](../src/managed-share.cmd)를 실행합니다. 처음이면 **Flowroom · 외부 접속 호스트 연결** 창이 열립니다. **ngrok 공식 로그인 열기**를 누르고 무료 계정으로 로그인한 뒤 **Your Authtoken** 값을 Flowroom 창에 붙여 넣고 **호스트 연결 정보 저장**을 누릅니다. 토큰은 이 Windows 사용자 계정으로 암호화해 PC에 보관합니다. 저장하면 같은 실행기가 자동으로 외부 연결을 시험합니다. 나중에 토큰을 바꾸려면 [ngrok-host-login.cmd](../src/ngrok-host-login.cmd)를 사용합니다. [ngrok 공식 로그인 및 토큰 화면](https://dashboard.ngrok.com/get-started/your-authtoken)
3. 대시보드의 **Domains**에서 자동 할당된 개발 도메인을 확인합니다. 이 주소는 해당 계정에 연결되어 에이전트를 다시 실행해도 같습니다. 실제 배포에는 본인 계정에 표시된 주소를 사용합니다. [개발 도메인 안내](https://ngrok.com/docs/gateway/domains/index#dev-domains)

## 열고 확인한 뒤 주소 보내기

1. 호스트 바탕화면의 **해커톤 협업방**으로 관리자 화면을 엽니다. 프로젝트 폴더에서 [managed-share.cmd](../src/managed-share.cmd)를 한 번 실행하고 창을 열어 둡니다. 처음 로그인하면서 이미 열었다면 그 창을 그대로 사용합니다.
2. 실행기가 외부 HTTPS 경로와 Flowroom 응답을 확인해 공유 주소를 표시할 때까지 기다립니다. 관리 화면에서는 **PC·휴대폰 연결 → 원격 HTTPS 연결**에서 주소를 확인할 수 있습니다.
3. 휴대폰 Wi-Fi를 끄고 모바일 데이터로 같은 주소를 엽니다. ngrok의 무료 안내 화면이 먼저 뜨면 호스트가 확인한 주소와 일치하는지 확인한 뒤 **Visit**을 누릅니다. 누른 브라우저에서는 같은 도메인의 안내를 일반적으로 7일간 건너뜁니다. 이어서 Flowroom 입장 화면이 열리는지 확인합니다. [무료 브라우저 안내 화면](https://ngrok.com/docs/pricing-limits/free-plan-limits#removing-the-interstitial-page)
4. 외부에서 입장 화면이 확인되면 네 명에게 같은 HTTPS 주소를 보내고 **사전 승인 초대 발급**으로 각 팀원에게 20분짜리 1회용 초대를 따로 전달합니다. 초대받은 팀원은 표시 이름과 빈 좌석을 선택합니다. 첫 팀원의 입장과 작업 내역 조회까지 확인하면 실제 운영 경로가 확인됩니다.

팀원은 브라우저로 방에 입장하고 주제를 등록하거나 진행 상황을 봅니다. 모델 실행이 필요한 팀원은 각자 노트북의 기존 Gemini·Codex·Claude CLI에서 자기 계정으로 로그인합니다. 방에서 발급한 역할별 **CLI 연결 코드**와 같은 HTTPS 주소로 [로컬 브리지를 연결](HOST_README.md#각-노트북의-mcp-연결)합니다. CLI 준비와 브라우저 입장은 별도입니다.

## 무료 사용 범위와 종료

- 공식 무료 한도는 자동 할당 개발 도메인 1개, 온라인 엔드포인트 최대 3개, 월 HTTP 요청 20,000건, 월 송신 1GB입니다. ngrok 계정 사용자 1명 제한은 호스트의 관리 계정에 적용되며 Flowroom 네 좌석은 호스트가 관리합니다. 웹 화면 갱신과 모델 브리지 요청도 사용량에 포함되므로 실제 남은 사용량은 호스트의 ngrok 대시보드에서 확인합니다. [무료 플랜 한도](https://ngrok.com/docs/pricing-limits/free-plan-limits)
- 현재 협업방은 입장한 브라우저에서 약 2.5초마다 새 기록을 조회합니다. 외부에서 네 명이 탭을 하나씩 계속 열어 두면 화면 갱신만으로 시간당 약 5,760건입니다. 다른 요청과 전송량을 제외해도 월 20,000건은 약 3시간 28분 분량입니다. 호스트는 로컬 주소를 쓰고, 외부 참여자는 작업이 끝나면 탭을 닫으세요. 이 무료 한도로 네 명의 이틀 연속 접속을 보장할 수 없습니다.
- HTTPS는 ngrok에서 종료된 뒤 에이전트까지 다시 암호화됩니다. 따라서 ngrok은 경유하는 웹 요청과 응답 내용을 읽을 수 있습니다. 협업방 DB와 모델 로그인 정보는 각 로컬 기기에서 관리하고, 초대와 로그인 세션을 다른 사람에게 공유하지 않습니다. [ngrok의 트래픽 접근 범위](https://ngrok.com/docs/gateway/security-dev-productivity/what-data-ngrok-can-see)
- 외부 공유를 닫으려면 해당 공유 창에서 `Ctrl+C`를 누릅니다. 같은 주소로 다시 열려면 같은 ngrok 계정 설정으로 실행기를 시작합니다. 같은 사설망은 [LAN 접속](HOST_README.md#팀-연결-빠른-시작)을 사용하고, 운영자가 별도로 구축한 경로가 있다면 [직접 IPv4](HOST_README.md#공인-ip와-포트로-열기) 또는 [공인 서버 중계](PUBLIC_RELAY.md)를 사용할 수 있습니다.
