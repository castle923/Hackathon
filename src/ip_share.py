"""Run a foreground Caddy HTTPS proxy for this Windows Flowroom host."""

from contextlib import closing, contextmanager
import errno
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import signal
import socket
import sqlite3
import ssl
import subprocess
import sys
from tempfile import NamedTemporaryFile
import time

from desktop_room import open_room
from server import ensure_room_settings, read_team_origin, save_team_origin
from team_network import DB_PATH, PORT, ROOT, TARGET, check_room_listener, run_command


SETTINGS = DB_PATH.parent / "ip-share.json"
CADDYFILE = DB_PATH.parent / "ip-share.Caddyfile"
DOWNLOAD = "https://caddyserver.com/docs/install#official-releases"
ACME = "https://acme-v02.api.letsencrypt.org/directory"
TERMS = "https://letsencrypt.org/repository/"


def public_ipv4(value):
    try:
        address = ipaddress.IPv4Address(str(value).strip())
    except ipaddress.AddressValueError:
        raise ValueError("공인 IPv4 주소를 입력하세요.") from None
    if not address.is_global or address.is_multicast or address.is_reserved:
        raise ValueError("인터넷에서 도달할 수 있는 공인 IPv4 주소를 입력하세요.")
    return str(address)


def https_port(value, *, local=False):
    value = str(value).strip()
    if not value.isascii() or not value.isdecimal() or len(value) > 5 or not 1 <= int(value) <= 65535:
        raise ValueError("포트는 1~65535 범위의 숫자로 입력하세요.")
    port = int(value)
    if port == 80:
        raise ValueError("TCP 80은 인증서 검증에 사용됩니다. 다른 HTTPS 포트를 선택하세요.")
    if local and port == PORT:
        raise ValueError(f"로컬 TCP {PORT}은 협업방 서버가 사용합니다. 다른 Caddy 포트를 선택하세요.")
    return port


def public_origin(ip, port):
    return f"https://{ip}" if port == 443 else f"https://{ip}:{port}"


def caddy_executable():
    directories = []
    if os.environ.get("LOCALAPPDATA"):
        directories.append(Path(os.environ["LOCALAPPDATA"]) / "Flowroom" / "bin")
    directories.extend(Path(item.strip('"')) for item in os.get_exec_path() if item)
    for directory in directories:
        candidate = directory / "caddy.exe"
        if candidate.is_absolute() and candidate.is_file():
            return candidate
    raise ValueError(f"Caddy 2.11 이상 Windows 실행 파일을 PATH 또는 %LOCALAPPDATA%\\Flowroom\\bin\\caddy.exe에 두세요. {DOWNLOAD}")


def certificate_storage():
    if not os.environ.get("LOCALAPPDATA"):
        raise ValueError("Windows LOCALAPPDATA에서 인증서 저장 위치를 확인할 수 없습니다.")
    local = Path(os.environ["LOCALAPPDATA"])
    workspace_id = hashlib.sha256(os.path.normcase(str(ROOT)).encode()).hexdigest()[:16]
    return local / "Flowroom" / "caddy" / workspace_id


def caddy_options(public_ip, storage, extra=""):
    storage = certificate_storage() if storage is None else Path(storage)
    # Prevent the generated Caddyfile from expanding placeholders or environment variables in a path.
    path = storage.as_posix()
    if any(char in path for char in '"`{}\r\n'):
        raise ValueError("인증서 저장 경로에 사용할 수 없는 문자가 있습니다.")
    return f"""{{
	admin off
	persist_config off
	skip_install_trust
	auto_https disable_redirects
	default_sni {public_ip}
	storage file_system "{path}"
{extra}}}
"""


def render_caddyfile(public_ip, public_port, local_port, storage=None):
    public_ip = public_ipv4(public_ip)
    origin = public_origin(public_ip, https_port(public_port))
    local_port = https_port(local_port, local=True)
    return caddy_options(public_ip, storage) + f"""
http://{public_ip}:80 {{
	bind 0.0.0.0
	@navigation method GET HEAD
	@unsupported not method GET HEAD
	header @unsupported Allow "GET, HEAD"
	redir @navigation {origin}{{uri}} 308
	respond 405
}}

https://{public_ip}:{local_port} {{
	bind 0.0.0.0
	tls {{
		issuer acme {ACME} {{
			profile shortlived
			disable_tlsalpn_challenge
		}}
	}}
	reverse_proxy {TARGET}
}}
"""


def render_tls_entry(public_ip, local_port, *, storage=None, proof):
    public_ip = public_ipv4(public_ip)
    local_port = https_port(local_port, local=True)
    if not isinstance(proof, str) or not re.fullmatch(r"[a-f0-9]{32}", proof):
        raise ValueError("공인 경로 확인 값이 유효하지 않습니다.")
    # The public port is 443. Only TCP reaches the loopback listener through SSH.
    options = f"\thttps_port {local_port}\n\tservers {{\n\t\tprotocols h1 h2\n\t}}\n"
    return caddy_options(public_ip, storage, options) + f"""
https://{public_ip}:{local_port} {{
	bind 127.0.0.1
	tls {{
		issuer acme {ACME} {{
			profile shortlived
			disable_http_challenge
			alt_tlsalpn_port {local_port}
		}}
	}}
	respond /.well-known/flowroom/{proof} "{proof}" 200
	@host_only path /api/admin-entry /api/host-invite /api/team-origin
	respond @host_only 403
	reverse_proxy {TARGET}
}}
"""


def write_file(path, content):
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            handle.write(content)
            handle.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def saved_settings():
    """Settings and terms consent the host accepted earlier in a visible share window."""
    try:
        saved = json.loads(SETTINGS.read_text(encoding="utf-8"))
        ip, port, local = public_ipv4(saved["ip"]), https_port(saved["public_port"]), https_port(saved["local_port"], local=True)
    except (OSError, ValueError, KeyError, TypeError):
        raise ValueError("저장된 공유 설정이 없습니다. ip_share.py를 직접 실행해 설정하고 PUBLIC으로 동의하세요.") from None
    if saved.get("accepted_terms") != TERMS:
        raise ValueError("저장된 약관 동의가 없습니다. ip_share.py를 직접 실행해 PUBLIC으로 동의하세요.")
    return ip, port, local


def prompt_settings():
    previous = {}
    if SETTINGS.is_file():
        try:
            previous = json.loads(SETTINGS.read_text(encoding="utf-8"))
        except ValueError:
            previous = None
        if not isinstance(previous, dict):
            print("저장된 IP 공유 설정을 읽을 수 없어 새 설정을 받습니다.")
            previous = {}

    def prompt(label, default, parse):
        try:
            default = parse(default) if default else ""
        except ValueError:
            default = ""
        while True:
            try:
                return parse(input(f"{label} [{default}] ").strip() or default)
            except ValueError as error:
                print(error)

    ip = prompt("공인 IPv4", previous.get("ip"), public_ipv4)
    port = prompt("팀원이 접속할 공인 HTTPS 포트", previous.get("public_port", 443), https_port)
    local = prompt("이 PC에서 Caddy가 사용할 HTTPS 포트", previous.get("local_port", port if port != PORT else 443),
                   lambda value: https_port(value, local=True))
    return ip, port, local


def get_saved_origin():
    if not DB_PATH.is_file():
        return None, 0
    with closing(sqlite3.connect(f"{DB_PATH.as_uri()}?mode=ro", uri=True)) as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='room_settings'").fetchone() is None:
            return None, 0
        return read_team_origin(db)


def register_origin(origin, expected):
    with closing(sqlite3.connect(DB_PATH)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        ensure_room_settings(db)
        current = read_team_origin(db)
        if current[0] != origin:
            if current != expected:
                raise ValueError("확인하는 동안 팀 주소가 변경되었습니다. 관리자 화면에서 확인하고 다시 실행하세요.")
            save_team_origin(db, origin)
            return read_team_origin(db)


@contextmanager
def share_lock():
    import msvcrt

    SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    with (SETTINGS.parent / "ip-share.lock").open("a+b") as lock:
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as error:
            if error.errno == errno.EACCES:
                raise ValueError("이 작업실의 IP 공유 창이 이미 열려 있습니다.") from None
            raise
        yield


def check_available_ports(local_port):
    for port in (80, local_port):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            try:
                probe.bind(("0.0.0.0", port))
            except OSError:
                raise ValueError(f"Windows TCP {port} 포트를 Caddy가 사용할 수 없습니다. 기존 서비스와 포트 예약을 확인하세요.") from None


def caddy_owns_port(pid, port):
    netstat = Path(os.environ["SystemRoot"]) / "System32" / "netstat.exe"
    listing = run_command([netstat, "-ano"], "Caddy의 수신 포트를 확인할 수 없습니다.")
    endpoints = {(f"0.0.0.0:{port}", "0.0.0.0:0"), (f"[::]:{port}", "[::]:0")}
    for line in listing.splitlines():
        fields = line.split()
        if (len(fields) == 5 and fields[0] == "TCP" and (fields[1], fields[2]) in endpoints
                and fields[-1] == str(pid)):
            return True
    return False


def wait_for_certificate(child, ip, local_port, timeout=120):
    context = ssl.create_default_context()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if child.poll() is not None:
            raise ValueError("Caddy가 시작 중 종료되었습니다. 위 오류를 확인하세요.")
        try:
            with socket.create_connection(("127.0.0.1", local_port), timeout=2) as connection:
                with context.wrap_socket(connection, server_hostname=ip):
                    pass
        except OSError:
            time.sleep(0.5)
            continue
        if caddy_owns_port(child.pid, local_port):
            return
        raise ValueError("HTTPS 응답 포트의 소유자가 실행한 Caddy인지 확인할 수 없습니다.")
    raise ValueError("신뢰할 수 있는 IP 인증서가 준비되지 않았습니다. 공인 IP와 외부 TCP 80 전달, Caddy 로그를 확인하세요.")


def stop_caddy(child):
    if child.poll() is None:
        try:
            child.send_signal(signal.CTRL_BREAK_EVENT)
            child.wait(timeout=12)
        except (OSError, subprocess.TimeoutExpired):
            raise ValueError(f"Caddy 종료를 확인하지 못했습니다. 이 공유 창을 닫아 주세요. PID {child.pid}") from None


def wait_while_shared(child):
    while True:
        try:
            return child.wait(timeout=5)
        except subprocess.TimeoutExpired:
            if not check_room_listener():
                raise ValueError("이 작업실의 로컬 서버가 종료되어 HTTPS 공유를 중지합니다.") from None


def share_ip(saved=False):
    caddy = caddy_executable()
    ip, port, local_port = saved_settings() if saved else prompt_settings()
    origin = public_origin(ip, port)
    expected = get_saved_origin()
    print(f"개통을 시험할 주소 {origin}\n라우터 및 방화벽 설정은 호스트가 직접 적용합니다.")
    print(f"TCP 전달 규칙은 공인 80 → 이 PC 80, 공인 {port} → 이 PC {local_port}입니다.")
    print(f"Let's Encrypt가 공인 IP를 검증하고 단기 인증서를 발급·갱신합니다. 약관 {TERMS}")
    print("공개 주소를 아는 사람은 로그인 화면을 열 수 있습니다. 공유에는 이 PC와 이 창이 필요합니다.")
    replace = expected[0] not in (None, origin)
    if replace:
        print("다른 팀 URL이 저장되어 있습니다. 공개 HTTPS가 확인되면 기존 주소가 위 주소로 바뀝니다.")
    confirm = "REPLACE" if replace else "PUBLIC"
    if saved:
        if replace:
            raise ValueError("저장된 팀 주소와 공유 주소가 다릅니다. ip_share.py를 직접 실행해 REPLACE로 확인하세요.")
        print("저장된 약관 동의로 공유를 다시 엽니다.", flush=True)
    elif input(f"약관에 동의하고 시작하려면 {confirm}를 입력하세요. ").strip() != confirm:
        return

    if get_saved_origin() != expected:
        raise ValueError("확인하는 동안 팀 주소가 변경되었습니다. 다시 실행하세요.")
    check_available_ports(local_port)
    config = render_caddyfile(ip, port, local_port)
    write_file(CADDYFILE, config)
    args = ["--config", CADDYFILE, "--adapter", "caddyfile"]
    run_command([caddy, "validate", *args], "Caddy 설정 검증에 실패했습니다. Caddy 2.11 이상인지 확인하세요.")
    if not check_room_listener():
        open_room(DB_PATH, PORT)
        if not check_room_listener():
            raise ValueError("이 작업실의 로컬 서버가 시작되지 않았습니다. 먼저 작업실을 열어 주세요.")
    write_file(SETTINGS, json.dumps({"ip": ip, "public_port": port, "local_port": local_port, "accepted_terms": TERMS}, indent=2) + "\n")
    child = subprocess.Popen([caddy, "run", *args], cwd=ROOT, stdin=subprocess.DEVNULL,
                             creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
    try:
        wait_for_certificate(child, ip, local_port)
        if not check_room_listener():
            raise ValueError("HTTPS를 준비하는 동안 이 작업실의 로컬 서버가 종료되었습니다.")
        register_origin(origin, expected)
        print(f"신뢰할 수 있는 IP 인증서를 확인했습니다.\n{origin}", flush=True)
        print("휴대폰 Wi-Fi를 끄고 위 주소에서 입장 화면이 열리는지 확인한 뒤, 팀원에게 주소와 개별 초대를 전달하세요. 종료하려면 Ctrl+C를 누르세요.", flush=True)
        if wait_while_shared(child):
            raise ValueError("Caddy가 비정상 종료했습니다. 위 오류를 확인하세요.")
    finally:
        stop_caddy(child)


def main(argv=None):
    saved = "--saved" in (sys.argv[1:] if argv is None else argv)
    print("Flowroom 공인 IP 공유 · Windows 호스트", flush=True)
    # host_start stops children with Ctrl+Break; treat it like Ctrl+C so the tunnel child is shut down too.
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, signal.default_int_handler)
    if os.name != "nt":
        print("Windows 호스트에서 실행하세요.", file=sys.stderr)
        return 1
    try:
        with share_lock():
            share_ip(saved)
    except (KeyboardInterrupt, EOFError):
        print("IP 공유를 종료했습니다.")
    except (OSError, ValueError, sqlite3.Error, subprocess.SubprocessError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
