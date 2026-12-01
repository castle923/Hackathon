"""Run Flowroom's foreground Windows HTTPS and reverse SSH relay."""

from contextlib import ExitStack, closing
import ctypes
from http.client import HTTPConnection, HTTPException, HTTPSConnection
import json
import os
from pathlib import Path
import re
import secrets
import signal
import socket
import sqlite3
import ssl
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
import time

from ip_share import (
    TERMS, caddy_executable, get_saved_origin, public_ipv4, public_origin,
    register_origin, render_tls_entry, share_lock, stop_caddy, write_file,
)
from server import read_team_origin, save_team_origin
from team_network import DB_PATH, PORT, ROOT, check_room_listener, run_command


LOCAL_TLS_PORT = 24443
REMOTE_TLS_PORT = 17443
PUBLIC_TLS_PORT = 443


def ssh_account(value):
    value = str(value).strip()
    if not re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}", value):
        raise ValueError("중계 서버의 SSH 사용자 이름을 입력하세요. 영문 소문자, 숫자, 밑줄과 하이픈을 사용할 수 있습니다.")
    return value


def ssh_port(value):
    value = str(value).strip()
    if not re.fullmatch(r"[0-9]{1,5}", value) or not 1 <= int(value) <= 65535:
        raise ValueError("SSH 포트는 1~65535 범위의 숫자로 입력하세요.")
    return int(value)


def prompt_settings():
    def prompt(label, parse, default=""):
        while True:
            try:
                return parse(input(label).strip() or default)
            except ValueError as error:
                print(error)

    ip = prompt("중계 서버의 공인 IPv4 주소를 입력하세요. ", public_ipv4)
    account = prompt("중계 서버의 SSH 사용자 이름을 입력하세요. ", ssh_account)
    port = prompt("중계 서버의 SSH 포트를 입력하세요 [22]. ", ssh_port, "22")
    return ip, account, port


def windows_system_tool(*parts):
    executable = Path(os.environ["SystemRoot"]) / "System32"
    return executable.joinpath(*parts)


def ssh_executable():
    executable = windows_system_tool("OpenSSH", "ssh.exe")
    if not executable.is_file():
        raise ValueError("Windows 선택적 기능에서 OpenSSH 클라이언트를 설치한 뒤 다시 실행하세요.")
    return executable


def ssh_command(executable, ip, account, port):
    return [
        executable, "-F", "none", "-4", "-N", "-T", "-a", "-x", "-e", "none",
        "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", "UpdateHostKeys=no",
        "-o", "ExitOnForwardFailure=yes", "-o", "ConnectTimeout=10",
        "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=2",
        "-p", str(ssh_port(port)), "-l", ssh_account(account),
        "-R", f"127.0.0.1:{REMOTE_TLS_PORT}:127.0.0.1:{LOCAL_TLS_PORT}",
        public_ipv4(ip),
    ]


def check_relay_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            probe.bind(("127.0.0.1", LOCAL_TLS_PORT))
        except OSError:
            raise ValueError(f"로컬 TCP {LOCAL_TLS_PORT} 포트가 사용 중입니다. 해당 서비스를 확인하세요.") from None


def owns_relay_port(caddy):
    listing = run_command([windows_system_tool("netstat.exe"), "-ano", "-p", "tcp"],
                          "Caddy의 로컬 수신 포트를 확인할 수 없습니다.")
    for line in listing.splitlines():
        fields = line.split()
        if (len(fields) == 5 and fields[:3] == ["TCP", f"127.0.0.1:{LOCAL_TLS_PORT}", "0.0.0.0:0"]
                and fields[-1] == str(caddy.pid)):
            return caddy.poll() is None
    return False


def anonymous_session(client):
    try:
        with closing(client):
            client.request("GET", "/api/session")
            response = client.getresponse()
            if response.status == 200:
                body = json.loads(response.read(512))
                return isinstance(body, dict) and body.keys() == {"authenticated"} and body["authenticated"] is False
    except (OSError, HTTPException, ValueError):
        pass
    return False


def check_backend():
    if not check_room_listener():
        raise ValueError("Flowroom 작업실의 로컬 서버를 먼저 열어 주세요.")
    if not anonymous_session(HTTPConnection("127.0.0.1", PORT, timeout=3)):
        raise ValueError("Flowroom 작업실의 로컬 입장 API가 응답하지 않습니다.")


def check_public_backend(ip):
    client = HTTPSConnection(ip, PUBLIC_TLS_PORT, timeout=3, context=ssl.create_default_context())
    if not anonymous_session(client):
        raise ValueError("공인 HTTPS 주소에서 Flowroom 작업실의 입장 API를 확인하지 못했습니다.")


def ensure_running(tunnel, caddy, stopping):
    if stopping.is_set():
        raise KeyboardInterrupt
    if tunnel.poll() is not None:
        raise ValueError("SSH 중계 연결이 종료됐습니다. 중계 설정, 호스트 키와 SSH 인증을 확인하세요.")
    if caddy.poll() is not None:
        raise ValueError("Caddy가 종료됐습니다. 위 Caddy 로그를 확인하세요.")


def wait_for_public_proof(tunnel, caddy, ip, proof, stopping, *, timeout=180):
    context = ssl.create_default_context()
    expected = proof.encode("ascii")
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        ensure_running(tunnel, caddy, stopping)
        try:
            with closing(HTTPSConnection(ip, PUBLIC_TLS_PORT, timeout=3, context=context)) as client:
                client.request("GET", f"/.well-known/flowroom/{proof}")
                response = client.getresponse()
                confirmed = response.status == 200 and response.read(len(expected) + 1) == expected
        except (OSError, HTTPException):
            confirmed = False
        if confirmed:
            if not owns_relay_port(caddy):
                raise ValueError("이 창이 실행한 Caddy의 로컬 포트인지 확인할 수 없습니다.")
            ensure_running(tunnel, caddy, stopping)
            return
        stopping.wait(0.75)
    ensure_running(tunnel, caddy, stopping)
    raise ValueError("공인 HTTPS 경로를 확인하지 못했습니다. 중계 서버 TCP 443과 인증서 발급 로그를 확인하세요.")


def restore_origin(installed, previous):
    if not DB_PATH.is_file():
        return
    with closing(sqlite3.connect(f"{DB_PATH.as_uri()}?mode=rw", uri=True)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if read_team_origin(db) == installed:
            save_team_origin(db, previous)


def stop_ssh(child):
    if child.poll() is None:
        try:
            child.send_signal(signal.CTRL_BREAK_EVENT)
            child.wait(timeout=12)
        except (OSError, subprocess.TimeoutExpired):
            if child.poll() is None:
                raise ValueError(f"SSH 종료를 확인하지 못했습니다. 이 중계 창을 닫아 주세요. PID {child.pid}") from None


def launch_child(children, args, stop):
    child = subprocess.Popen(args, cwd=ROOT, stdin=subprocess.DEVNULL,
                             creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
    children.callback(stop, child)
    started = time.strftime("%Y-%m-%d %H:%M:%S %z")
    print(f"중계 실행기 PID {os.getpid()}가 {args[0]} 실행 · {started} · PID {child.pid}", flush=True)
    return child


def share_relay():
    ip, account, port = prompt_settings()
    origin = public_origin(ip, PUBLIC_TLS_PORT)
    expected = get_saved_origin()
    replacing = expected[0] not in (None, origin)
    print(f"중계 서버 공인 TCP {PUBLIC_TLS_PORT}에서 팀 로그인을 제공합니다.")
    print(f"Let's Encrypt가 IP 인증서를 발급·갱신합니다. 약관 {TERMS}")
    if replacing:
        print("다른 팀 주소가 저장되어 있습니다. 공개 HTTPS가 확인되면 주소를 교체합니다.")
    confirm = "REPLACE" if replacing else "PUBLIC"
    if input(f"약관에 동의하고 중계를 시작하려면 {confirm}를 입력하세요. ").strip() != confirm:
        return
    if get_saved_origin() != expected:
        raise ValueError("확인하는 동안 팀 주소가 변경되었습니다. 다시 실행하세요.")
    caddy = caddy_executable()
    ssh_args = ssh_command(ssh_executable(), ip, account, port)
    check_backend()
    check_relay_port()

    proof = secrets.token_hex(16)
    stopping = Event()
    with TemporaryDirectory(prefix="public-relay-", dir=DB_PATH.parent) as directory, ExitStack() as children:
        config_file = Path(directory) / "Caddyfile"
        write_file(config_file, render_tls_entry(ip, LOCAL_TLS_PORT, proof=proof))
        config_args = ["--config", config_file, "--adapter", "caddyfile"]
        run_command([caddy, "validate", *config_args], "Caddy 설정 검증에 실패했습니다. Caddy 2.11 이상인지 확인하세요.")
        # Keep Ctrl+C from interrupting the handoff of a process handle to its cleanup callback.
        original_handler = signal.signal(signal.SIGINT, lambda *_: stopping.set())
        children.callback(signal.signal, signal.SIGINT, original_handler)
        tunnel = launch_child(children, ssh_args, stop_ssh)
        proxy = launch_child(children, [caddy, "run", *config_args], stop_caddy)

        print("공인 TCP 443과 신뢰 가능한 인증서를 확인하고 있습니다.", flush=True)
        wait_for_public_proof(tunnel, proxy, ip, proof, stopping)
        check_backend()
        ensure_running(tunnel, proxy, stopping)
        installed = register_origin(origin, expected)
        if installed is not None:
            children.callback(restore_origin, installed, expected[0])
        check_public_backend(ip)
        if get_saved_origin()[0] != origin:
            raise ValueError("확인하는 동안 팀 주소가 변경되었습니다. 관리자 화면에서 확인하고 다시 실행하세요.")
        ensure_running(tunnel, proxy, stopping)
        print(f"공개 HTTPS 팀 주소\n{origin}", flush=True)
        print("팀 연결을 유지하려면 이 창을 열어 두세요. 종료하려면 Ctrl+C를 누르세요.", flush=True)
        while not stopping.wait(2):
            ensure_running(tunnel, proxy, stopping)
            if not check_room_listener():
                raise ValueError("Flowroom 로컬 서버가 종료되어 중계를 중지합니다.")


def main():
    print("Flowroom 공인 HTTPS 중계 · Windows 호스트", flush=True)
    if os.name != "nt" or not ctypes.windll.kernel32.GetConsoleProcessList((ctypes.c_ulong * 1)(), 1):
        print("Windows 터미널 또는 public-relay.cmd에서 실행하세요.", file=sys.stderr)
        return 1
    try:
        with share_lock():
            share_relay()
    except (KeyboardInterrupt, EOFError):
        print("공인 HTTPS 중계를 종료했습니다.")
    except (OSError, ValueError, sqlite3.Error, subprocess.SubprocessError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
