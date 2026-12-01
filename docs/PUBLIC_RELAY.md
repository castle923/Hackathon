# 공인 IPv4 중계로 Flowroom 열기

팀원은 브라우저에서 `https://공인IPv4`로 접속합니다. 공인 서버의 TCP 443은 TLS 데이터를 그대로 Windows의 Caddy에 전달합니다. 인증서 개인 키와 협업방 DB는 Windows에 있습니다. Windows가 먼저 공인 서버에 SSH로 접속하므로 집 공유기에 인바운드 포트 전달을 추가할 필요가 없습니다.

```text
팀원 → 공인 IPv4:443 → Linux의 127.0.0.1:17443 → SSH → Windows Caddy → Flowroom
```

## 1. 공인 서버 확인

소유하거나 관리 권한을 가진 Ubuntu 24.04 LTS 서버와 계속 사용할 수 있는 고정 공인 IPv4를 준비합니다. 이미 이 문서와 같은 구성으로 준비된 서버가 있다면 운영자가 SSH 설정, 포트, 호스트 키 지문을 확인한 뒤 3단계로 진행하면 됩니다.

```sh
test -x /usr/lib/systemd/systemd-socket-proxyd
sudo ss -ltnp '( sport = :443 or sport = :17443 )'
systemctl list-unit-files 'public-relay.*'
```

새로 설치하는 경우 TCP 443과 17443이 비어 있고 같은 이름의 유닛이 없어야 합니다. 기존 443 서비스 또는 같은 이름의 유닛을 발견하면 별도의 서버를 사용하거나 운영자와 기존 구성을 확인합니다. 두 유닛은 Ubuntu 24.04의 표준 바이너리 경로를 사용합니다. [Ubuntu systemd 파일 목록](https://packages.ubuntu.com/noble/amd64/systemd/filelist)

서버 방화벽과 클라우드 보안 그룹에서 인터넷의 IPv4 TCP 443 및 Windows가 사용할 SSH 포트를 허용합니다. TCP 443은 인증기관의 TLS-ALPN-01 검증에도 사용됩니다. TCP 17443은 서버 루프백에서만 사용합니다. 기존 SSH 포트와 방화벽 규칙은 해당 서버의 접근 정책에 따라 관리합니다. [Let’s Encrypt 검증 방식](https://letsencrypt.org/docs/challenge-types/)

## 2. Linux 중계 설정

기존 관리자 세션이나 제공자 콘솔을 유지한 채 설정합니다. SSH 서버 패키지가 없는 새 Ubuntu 서버에서는 `sudo apt install openssh-server`로 준비할 수 있습니다. 새 중계 계정의 예시 이름은 `flowroom-relay`입니다. 같은 이름의 계정이 이미 있다면 소유자와 권한을 먼저 확인합니다.

```sh
sudo adduser --disabled-password --gecos '' flowroom-relay
sudo install -d -m 0700 -o flowroom-relay -g flowroom-relay /home/flowroom-relay/.ssh
sudo -u flowroom-relay -H sh -c 'umask 077; touch "$HOME/.ssh/authorized_keys"'
```

Windows OpenSSH 기본 키 또는 `ssh-agent`에 등록한 키에서 공개 키(`.pub`)와 그 SHA256 지문을 확인합니다. 서버 운영자는 별도로 전달받은 지문과 대조한 뒤 해당 공개 키 한 줄을 중계 계정의 `authorized_keys`에 추가합니다. 개인 키는 Windows에서 관리합니다. 계정에는 `sudo` 권한이 필요 없습니다.

운영자가 관리하는 SSH 설정의 끝에 다음 블록을 추가합니다. 첫 줄에 실제 계정 이름을 넣으세요. 기존 `Match` 또는 전역 접근 정책이 있는 서버는 적용 순서와 아래 유효 설정을 먼저 확인합니다. `MaxSessions 0`은 셸, 명령 실행, SFTP를 막고 지정된 SSH 포트 전달은 허용합니다. [OpenSSH 서버 설정](https://man.openbsd.org/sshd_config)

```text
Match User flowroom-relay
    AuthenticationMethods publickey
    PubkeyAuthentication yes
    PasswordAuthentication no
    KbdInteractiveAuthentication no
    MaxSessions 0
    AllowTcpForwarding remote
    AllowStreamLocalForwarding no
    PermitListen 127.0.0.1:17443
    GatewayPorts no
    AllowAgentForwarding no
    X11Forwarding no
    PermitTunnel no
```

```sh
sudo /usr/sbin/sshd -t
sudo /usr/sbin/sshd -T -C user=flowroom-relay | grep -E '^(authenticationmethods|pubkeyauthentication|passwordauthentication|kbdinteractiveauthentication|maxsessions|allowtcpforwarding|allowstreamlocalforwarding|permitlisten|gatewayports|disableforwarding) '
```

`maxsessions 0`, `allowtcpforwarding remote`, `permitlisten 127.0.0.1:17443`, `gatewayports no`, `disableforwarding no`를 확인합니다. `Match Address`나 `Match LocalPort`가 있으면 `-C`에 실제 Windows 출발지 `addr` 및 서버 SSH 수신 `lport` 조건도 넣습니다. 검증한 뒤 Ubuntu의 SSH 서비스에서 `sudo systemctl reload ssh.service`로 적용하고 별도 세션에서 기존 관리자 접근을 확인합니다.

유닛 파일 두 개를 서버 작업 폴더로 옮겨 아래를 실행합니다. 기존 파일 또는 심볼릭 링크가 있으면 이 명령은 설치를 중단합니다.

```sh
systemd-analyze verify ./public-relay.socket ./public-relay.service
sudo sh -eu -c '
  for unit in public-relay.socket public-relay.service; do
    target="/etc/systemd/system/$unit"
    if [ -e "$target" ] || [ -L "$target" ]; then
      printf "Existing unit: %s\n" "$target" >&2
      exit 1
    fi
  done
  install -m 0644 public-relay.socket public-relay.service /etc/systemd/system/
'
sudo systemctl daemon-reload
sudo systemctl enable --now public-relay.socket
sudo ss -ltnp '( sport = :443 or sport = :17443 )'
```

터널이 열린 뒤에는 `0.0.0.0:443`과 `127.0.0.1:17443`이 표시됩니다. 중계는 Windows의 공유용 Caddy 포트에만 연결합니다. Windows의 로컬 관리자 포트 8787과 사설망 포트 7410을 전달하지 마세요. [systemd TCP 소켓 중계](https://www.freedesktop.org/software/systemd/man/latest/systemd-socket-proxyd.html)

## 3. Windows에서 시작하고 외부에서 확인

공인 중계 서버를 준비한 호스트에서 [public-relay.cmd](../src/public-relay.cmd)를 엽니다. 실행에 필요한 정보는 아래 공인 서버의 접속 정보입니다. `192.168.x.x` 형태의 팀 LAN 주소는 같은 망에서 평소대로 사용합니다.

서버 운영자에게 공인 IPv4, SSH 사용자 이름, SSH 포트와 **서버 SSH 호스트 키의 SHA256 지문**을 신뢰할 수 있는 경로로 받습니다. Ubuntu 운영자는 관리 콘솔에서 기본 Ed25519 호스트 키 지문을 다음과 같이 확인할 수 있습니다.

```sh
sudo ssh-keygen -E sha256 -lf /etc/ssh/ssh_host_ed25519_key.pub
```

해당 주소와 포트가 Windows의 `known_hosts`에 처음 등록되는 경우 아래 예시의 세 자리표시자를 바꿉니다. 화면의 지문이 운영자가 전달한 지문과 일치할 때만 `yes`를 입력합니다. 키가 이전 기록과 다르면 먼저 운영자에게 변경을 확인합니다. 연결이 열린 채 대기하면 `Ctrl+C`로 닫습니다. [OpenSSH 호스트 키 검증](https://man.openbsd.org/ssh)

```powershell
ssh.exe -F none -N -T -o StrictHostKeyChecking=ask -o HostKeyAlgorithms=ssh-ed25519 -p SSH_PORT SSH_USER@PUBLIC_IP
```

Windows에서 평소 방식으로 Flowroom을 먼저 엽니다. `public-relay.cmd`를 실행하고 검증한 공인 IPv4, SSH 사용자 이름, SSH 포트를 입력합니다. 입력한 포트의 기본값은 22입니다. 실행기는 `StrictHostKeyChecking=yes`로 접속하며 기본 SSH 키 또는 `ssh-agent`를 사용합니다. 자동 인증에 암호문구가 필요한 경우 키를 먼저 `ssh-agent`에 추가합니다. 새 URL을 공유하려면 `PUBLIC`, 기존 팀 URL을 교체하려면 안내에 따라 `REPLACE`를 입력하고 공유 창을 열어 둡니다. Windows 관리자나 서버의 `sudo` 계정으로 접속할 필요가 없습니다.

휴대폰에서 Wi-Fi를 끄고 모바일 데이터로 `https://공인IPv4`를 엽니다. 인증서 경고 없이 입장 화면이 뜨는지 확인하고, Windows 관리자 화면에서 발급한 1회용 사전 승인 초대로 팀원이 입장해 내역을 조회합니다. 외부 팀원의 관리자 기능은 거부되어야 합니다. 공인 주소에서는 인증 전 입장 화면이 열리므로 주소와 초대 코드를 전달할 대상을 각각 확인하세요.

## 4. 중단과 복구

- Windows 공유 창에서 `Ctrl+C`를 누르면 터널이 닫힙니다. 실행 중 팀 URL에 다른 변경이 없었다면 실행기가 이전 팀 URL을 복구합니다. 다시 공유하려면 같은 공인 주소와 SSH 설정으로 실행기를 시작합니다.
- Linux에서도 중단하려면 기존 관리자 계정으로 `sudo systemctl disable --now public-relay.socket`과 `sudo systemctl stop public-relay.service`를 실행합니다. `sudo ss -ltnp '( sport = :443 or sport = :17443 )'`로 이 중계의 리스너가 사라졌는지 확인합니다. 계속 열려 있는 SSH 연결이 있다면 먼저 Windows의 해당 공유 창을 닫습니다.
- 실패 원인은 `systemctl status public-relay.socket public-relay.service`와 `sudo journalctl -u public-relay.socket -u public-relay.service -n 30 --no-pager`에서 확인합니다. TCP 443만 열리고 17443이 없으면 Windows SSH 연결과 중계 계정의 `PermitListen` 적용 값을 확인합니다. 둘 다 열리는데 HTTPS가 실패하면 Windows 실행기의 인증서 및 로컬 Caddy 상태를 확인합니다.
- 영구 회수 시에는 운영자가 이 작업에 추가한 유닛, 해당 SSH 설정 블록과 공개 키, 전용 인바운드 규칙을 각각 식별해 회수합니다. 공인 IP를 반납하거나 교체하기 전에 그 주소의 팀 공유를 중지하고 새 주소와 초대를 직접 전달합니다.
