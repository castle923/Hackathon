"""Configure Flowroom's private Tailscale HTTPS route on the Windows host."""

import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys

from room_paths import room_db
from server import registered_host_pid


ROOT = Path(__file__).resolve().parent
DB_PATH = room_db()
PORT = 8787
TARGET = f"http://127.0.0.1:{PORT}"
DNS_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
DOWNLOAD = "https://tailscale.com/download/windows"
HTTPS_SETUP = "https://tailscale.com/docs/how-to/set-up-https-certificates"


def tailscale_executable():
    directories = [Path(os.environ[name]) / "Tailscale" for name in
                   ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)") if os.environ.get(name)]
    directories.extend(Path(entry.strip('"')) for entry in os.get_exec_path() if entry)
    for directory in directories:
        candidate = directory / "tailscale.exe"
        if candidate.is_absolute() and candidate.is_file():
            return candidate
    raise ValueError(
        f"Tailscale 설치 파일을 받으세요. {DOWNLOAD}\n"
        "설치 후 Windows 알림 영역의 Tailscale 아이콘에서 팀의 tailnet 계정으로 로그인하고 다시 실행하세요."
    )


def run_command(args, failure, timeout=12):
    try:
        result = subprocess.run(args, cwd=ROOT, stdin=subprocess.DEVNULL, capture_output=True,
                                encoding="utf-8", errors="replace", timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        raise ValueError(f"응답 시간이 초과되었습니다. {failure}") from None
    except OSError:
        raise ValueError(f"명령을 실행하지 못했습니다. {failure}") from None
    if result.returncode:
        # CLI diagnostics may contain private account details or sign-in URLs.
        raise ValueError(failure)
    return result.stdout


def object_field(mapping, key):
    value = mapping.get(key, {})
    if not isinstance(value, dict):
        raise ValueError("Tailscale 상태 형식을 확인할 수 없습니다. Tailscale을 업데이트한 뒤 다시 실행하세요.")
    return value


def current_hostname(status):
    if not isinstance(status, dict) or status.get("BackendState") != "Running":
        raise ValueError("Windows 알림 영역의 Tailscale 아이콘에서 팀의 tailnet에 로그인하고 Connect를 선택하세요.")
    dns_name = object_field(status, "Self").get("DNSName")
    host = dns_name.removesuffix(".").lower() if isinstance(dns_name, str) else ""
    if not re.fullmatch(rf"(?:{DNS_LABEL}\.){{2,}}ts\.net", host) or len(host) > 253:
        raise ValueError(f"이 PC의 Tailscale DNS 주소를 확인할 수 없습니다. {HTTPS_SETUP}")
    domains = status.get("CertDomains")
    if (object_field(status, "CurrentTailnet").get("MagicDNSEnabled") is not True
            or not isinstance(domains, list) or host not in domains):
        raise ValueError(f"tailnet 관리자에게 MagicDNS와 HTTPS 인증서 활성화를 요청하세요. {HTTPS_SETUP}")
    return host


def room_route_exists(config, host, *, foreground=False):
    if config is None and not foreground:
        return False
    if not isinstance(config, dict) or config.keys() - {"TCP", "Web", "AllowFunnel", "Foreground", "Services"}:
        raise ValueError("Tailscale Serve 상태 형식을 확인할 수 없습니다. 기존 설정을 확인하세요.")
    funnel = object_field(config, "AllowFunnel")
    if any(value is not False for value in funnel.values()):
        raise ValueError("이 PC에 공개 Funnel 설정이 있습니다. 기존 공개 경로를 확인한 뒤 다시 실행하세요.")
    sessions = object_field(config, "Foreground")
    if foreground and sessions:
        raise ValueError("Tailscale Serve의 포그라운드 상태 형식을 확인할 수 없습니다.")
    for session in sessions.values():
        room_route_exists(session, host, foreground=True)

    tcp = object_field(config, "TCP")
    web = {key: entry for key, entry in object_field(config, "Web").items() if key.endswith(":443")}
    if "443" not in tcp and not web:
        return False
    conflict = "Tailscale Serve의 HTTPS 443 포트에 기존 경로가 있습니다. 기존 설정을 확인하세요."
    if foreground or tcp.get("443") != {"HTTPS": True} or not web:
        raise ValueError(conflict)
    if any(entry != {"Handlers": {"/": {"Proxy": TARGET}}} for entry in web.values()):
        raise ValueError(conflict)
    # A node rename can leave the old host in Serve's Web map.
    return f"{host}:443" in web


def check_room_listener():
    netstat = Path(os.environ["SystemRoot"]) / "System32" / "netstat.exe"
    listing = run_command([netstat, "-ano", "-p", "tcp"], "협업방 서버의 수신 포트를 확인할 수 없습니다.")
    expected = registered_host_pid(DB_PATH, PORT)
    for line in listing.splitlines():
        fields = line.split()
        if (len(fields) != 5 or fields[2] != "0.0.0.0:0"
                or fields[1] not in {f"127.0.0.1:{PORT}", f"0.0.0.0:{PORT}"}):
            continue
        if fields[1] == f"127.0.0.1:{PORT}" and fields[-1] == str(expected):
            return True
        raise ValueError(f"로컬 {PORT} 포트가 이 협업방 DB와 연결된 서버의 포트인지 확인할 수 없습니다.")
    return False


def configure_team_network():
    tailscale = tailscale_executable()
    status_command = [tailscale, "status", "--json", "--peers=false"]
    status_error = "Tailscale 연결을 읽을 수 없습니다. Windows 알림 영역에서 연결 상태를 확인하세요."
    serve_status = [tailscale, "serve", "status", "--json"]
    serve_error = "Tailscale Serve 상태를 읽을 수 없습니다. Tailscale 버전과 Windows 권한을 확인하세요."
    host = current_hostname(json.loads(run_command(status_command, status_error)))
    exists = room_route_exists(json.loads(run_command(serve_status, serve_error)), host)
    if not check_room_listener():
        run_command([sys.executable, "-B", ROOT / "desktop_room.py"],
                    "협업방 서버를 시작하지 못했습니다. 기존 협업방 바로가기로 확인한 뒤 다시 실행하세요.", timeout=25)
        if not check_room_listener():
            raise ValueError("이 협업방 DB의 로컬 서버가 시작되는 것을 확인할 수 없습니다. 다시 실행하세요.")
        if host != current_hostname(json.loads(run_command(status_command, status_error))):
            raise ValueError("Tailscale DNS 이름이 바뀌었습니다. 설정을 다시 실행하세요.")
        exists = room_route_exists(json.loads(run_command(serve_status, serve_error)), host)
    if not exists:
        run_command([tailscale, "serve", "--bg", "--https=443", "--set-path=/", TARGET],
                    f"Tailscale Serve를 설정할 수 없습니다. Windows 권한과 HTTPS 설정을 확인하세요. {HTTPS_SETUP}")
    verified_host = current_hostname(json.loads(run_command(status_command, status_error)))
    if host != verified_host or not room_route_exists(json.loads(run_command(serve_status, serve_error)), host):
        raise ValueError("이 장치의 현재 DNS 이름과 협업방의 사설 HTTPS 경로가 일치하는지 확인할 수 없습니다. 다시 실행하세요.")

    origin = f"https://{host}"
    run_command([sys.executable, "-B", ROOT / "server.py", "--db", DB_PATH, "team-origin", origin],
                "사설 Serve 경로는 확인했습니다. 협업방 DB에 팀 URL을 저장하지 못했습니다. 다시 실행하세요.")
    return origin


def main():
    print("Flowroom 팀 접속 설정 · Windows 호스트", flush=True)
    try:
        origin = configure_team_network()
    except json.JSONDecodeError:
        print("Tailscale의 응답 형식을 확인할 수 없습니다. Tailscale을 업데이트한 뒤 다시 실행하세요.", file=sys.stderr)
        return 1
    except (OSError, ValueError, sqlite3.Error) as error:
        print(error, file=sys.stderr)
        return 1
    print(f"사설 Serve 경로를 확인하고 팀 URL을 저장했습니다.\n{origin}")
    print("호스트 관리자 화면을 새로고침하세요. 팀원은 tailnet에 연결한 다른 기기에서 이 주소로 입장할 수 있는지 확인하세요.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
