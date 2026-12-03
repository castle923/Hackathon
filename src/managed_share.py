"""Publish a team-only Flowroom ingress using the host's ngrok dev domain."""

from contextlib import ExitStack, closing, contextmanager
import ctypes
from http.client import HTTPException, HTTPSConnection
import json
import os
from pathlib import Path
from queue import Empty, SimpleQueue
import re
import signal
import sqlite3
import ssl
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event, Thread
import time

from ip_share import get_saved_origin, register_origin, share_lock, write_file
from managed_auth import prompt_login, stored_authtoken
from managed_ingress import ManagedIngress
from public_relay import restore_origin
from team_network import DB_PATH, PORT, ROOT, check_room_listener


DOMAIN = re.compile(r"https://[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.ngrok-free\.(?:dev|app)/?")
AUTH_ERROR = re.compile(rb"\bERR_NGROK_(?:105|106|107|4018|6022|15014)\b")
AGENT_CONFIG = "version: 3\nagent:\n  web_addr: false\n  remote_management: false\n  update_check: false\n  console_ui: false\n"
PROBE_HEADERS = {"ngrok-skip-browser-warning": "1"}


class LoginRequired(ValueError):
    pass


def managed_origin(value):
    if isinstance(value, str) and DOMAIN.fullmatch(value):
        return value.removesuffix("/")
    raise ValueError("ngrok 무료 계정에 할당된 고정 HTTPS 주소를 확인하지 못했습니다.")


def ngrok_executable():
    local = Path(os.environ["LOCALAPPDATA"]) / "Flowroom" / "bin"
    candidates = [local, *(Path(entry.strip('"')) for entry in os.get_exec_path() if entry)]
    for directory in candidates:
        candidate = directory / "ngrok.exe"
        if candidate.is_absolute() and candidate.is_file():
            return candidate
    raise ValueError("Windows용 ngrok v3를 설치한 뒤 다시 실행하세요. https://ngrok.com/download/windows")


# A free account without a claimed dev domain gets a random address built from the public IP; ngrok refuses it
# as --url later (ERR_NGROK_313), so such an address is never pinned.
EPHEMERAL = re.compile(r"https://[0-9a-f]{1,8}-[0-9]{1,3}-[0-9]{1,3}-[0-9]{1,3}-[0-9]{1,3}\.ngrok-free\.(?:dev|app)/?")


def ngrok_command(executable, upstream, pinned, config_paths):
    options = [executable, "http", upstream, "--inspect=false", "--log=stdout",
               "--log-format=json", "--log-level=info"]
    options.extend(f"--config={path}" for path in config_paths)
    if pinned:
        options.append(f"--url={managed_origin(pinned)}")
    return options


def read_agent_events(pipe, events, upstream):
    reported = False
    try:
        for line in iter(lambda: pipe.readline(8192), b""):
            if reported:
                continue
            if AUTH_ERROR.search(line):
                events.put(LoginRequired("ngrok 호스트 로그인이 필요합니다. ngrok-host-login.cmd를 실행하세요."))
                reported = True
                continue
            try:
                record = json.loads(line)
            except (ValueError, UnicodeError):
                continue
            if not isinstance(record, dict) or record.get("msg") not in {"started tunnel", "started endpoint"}:
                continue
            address = record.get("addr")
            if isinstance(address, dict):
                # ngrok 3.39+ logs the upstream as a parsed URL object instead of a string.
                address = f"{address.get('Scheme')}://{address.get('Host')}{address.get('Path') or ''}"
            if isinstance(address, str) and address.removesuffix("/") == upstream:
                try:
                    events.put(managed_origin(record.get("url")))
                except ValueError as error:
                    events.put(error)
                reported = True
    except OSError:
        pass
    finally:
        events.put(None)


def stop_agent(child):
    if child.poll() is None:
        try:
            child.send_signal(signal.CTRL_BREAK_EVENT)
            child.wait(timeout=12)
        except (OSError, subprocess.TimeoutExpired):
            if child.poll() is None:
                raise ValueError(f"ngrok 종료를 확인하지 못했습니다. 이 공유 창을 닫아 주세요. PID {child.pid}") from None


@contextmanager
def running_agent(args, upstream, token):
    events = SimpleQueue()
    environment = {**os.environ, "NGROK_AUTHTOKEN": token} if token else None
    with ExitStack() as cleanup:
        child = subprocess.Popen(args, cwd=ROOT, env=environment, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                 creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
        if environment is not None:
            environment.pop("NGROK_AUTHTOKEN")
        reader = Thread(target=read_agent_events, args=(child.stdout, events, upstream), daemon=True)

        def close_agent():
            stop_agent(child)
            if reader.ident is not None:
                reader.join(timeout=3)
                if reader.is_alive():
                    raise ValueError("ngrok 로그 파이프의 종료를 확인하지 못했습니다.")
            child.stdout.close()

        cleanup.callback(close_agent)
        reader.start()
        created = time.strftime("%Y-%m-%d %H:%M:%S %z")
        print(f"공유 실행기 PID {os.getpid()}가 {args[0]} 실행 · {created} · PID {child.pid}", flush=True)
        yield child, events


def require_running(child, stopping):
    if stopping.is_set():
        raise KeyboardInterrupt
    if child.poll() is not None:
        raise ValueError("ngrok 연결이 종료됐습니다. 호스트 로그인과 인터넷 연결을 확인하세요.")


def await_domain(child, events, stopping, pinned, *, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if stopping.is_set():
            raise KeyboardInterrupt
        try:
            event = events.get(timeout=0.25)
        except Empty:
            continue
        if isinstance(event, ValueError):
            raise event
        require_running(child, stopping)
        if isinstance(event, str):
            if pinned and event != pinned:
                raise ValueError("ngrok 실행 주소가 저장된 고정 주소와 다릅니다. 같은 호스트 계정으로 로그인하세요.")
            return event
        raise ValueError("ngrok이 고정 HTTPS 주소를 알리기 전에 출력을 종료했습니다.")
    raise ValueError("ngrok에서 고정 HTTPS 주소를 받지 못했습니다. 호스트 로그인과 인터넷 연결을 확인하세요.")


def probe_https(origin, path, context, read_limit):
    with closing(HTTPSConnection(origin.removeprefix("https://"), timeout=3, context=context)) as client:
        client.request("GET", path, headers=PROBE_HEADERS)
        response = client.getresponse()
        return response.read(read_limit) if response.status == 200 else None


def wait_for_public_session(child, stopping, origin, proof, *, timeout=30):
    tls = ssl.create_default_context()
    expected = proof.encode("ascii")
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        require_running(child, stopping)
        try:
            marker = probe_https(origin, f"/.well-known/flowroom/{proof}", tls, len(expected) + 1)
            if marker == expected:
                body = probe_https(origin, "/api/session", tls, 513)
                if body and len(body) <= 512:
                    decoded = json.loads(body)
                    if isinstance(decoded, dict) and decoded.keys() == {"authenticated"} and decoded["authenticated"] is False:
                        require_running(child, stopping)
                        return
        except (ValueError, OSError, HTTPException):
            pass
        stopping.wait(0.75)
    require_running(child, stopping)
    raise ValueError("공인 HTTPS에서 이 작업실의 팀원 입장 API를 확인하지 못했습니다.")


def run_share(executable, config_paths, pinned, pin_path, previous, token):
    with ExitStack() as lifecycle:
        stopping = Event()
        handler = signal.signal(signal.SIGINT, lambda *_: stopping.set())
        lifecycle.callback(signal.signal, signal.SIGINT, handler)
        ingress = lifecycle.enter_context(ManagedIngress(DB_PATH))
        origin_cleanup = lifecycle.enter_context(ExitStack())
        target = re.fullmatch(r"http://127\.0\.0\.1:([0-9]{1,5})", ingress.url)
        if target is None or not 1 <= int(target[1]) <= 65535 or int(target[1]) == PORT:
            raise ValueError("팀원 전용 로컬 주소를 확인하지 못했습니다.")
        if not re.fullmatch(r"[0-9a-f]{32}", ingress.proof):
            raise ValueError("팀원 전용 주소의 확인 값을 만들지 못했습니다.")
        args = ngrok_command(executable, ingress.url, pinned, config_paths)
        child, events = lifecycle.enter_context(running_agent(args, ingress.url, token))
        print("ngrok에 연결하고 팀원 입장 경로를 확인하고 있습니다.", flush=True)
        origin = await_domain(child, events, stopping, pinned)
        ingress.set_origin(origin)
        wait_for_public_session(child, stopping, origin, ingress.proof)
        if get_saved_origin() != previous:
            raise ValueError("확인하는 동안 팀 주소가 변경되었습니다. 관리자 화면에서 확인하고 다시 실행하세요.")
        require_running(child, stopping)
        installed = register_origin(origin, previous)
        if installed is not None:
            origin_cleanup.callback(restore_origin, installed, previous[0])
        if get_saved_origin()[0] != origin:
            raise ValueError("확인하는 동안 팀 주소가 변경되었습니다. 관리자 화면에서 확인하고 다시 실행하세요.")
        require_running(child, stopping)
        if not pinned and not EPHEMERAL.fullmatch(origin):
            write_file(pin_path, origin + "\n")
        require_running(child, stopping)
        print(f"고정 HTTPS 팀 주소\n{origin}", flush=True)
        print("팀 연결을 유지하려면 이 창을 열어 두세요. 종료하려면 Ctrl+C를 누르세요.", flush=True)
        while not stopping.wait(4):
            require_running(child, stopping)
            if not check_room_listener():
                raise ValueError("Flowroom 로컬 서버가 종료되어 공유를 중지합니다.")


def share_managed(replace=False):
    executable = ngrok_executable()
    pin_path = DB_PATH.parent / "managed-share.origin"
    pinned = managed_origin(pin_path.read_text(encoding="utf-8").strip()) if pin_path.is_file() else None
    if pinned and EPHEMERAL.fullmatch(pinned):
        pin_path.unlink()  # pinned by an older version; ngrok would refuse it
        pinned = None
    previous = get_saved_origin()
    replacing = previous[0] is not None and previous[0] != pinned
    print("호스트의 ngrok 계정으로 고정 HTTPS 주소를 열고, 팀원은 브라우저와 초대 코드로 입장합니다.")
    if replacing:
        print("다른 팀 주소가 저장되어 있습니다. 고정 HTTPS가 확인되면 주소를 교체합니다.")
        # host_start --share ngrok is the host's standing choice, so it replaces without asking.
        if not replace and input("팀 주소를 교체하려면 REPLACE를 입력하세요. ").strip() != "REPLACE":
            return
    if get_saved_origin() != previous:
        raise ValueError("확인하는 동안 팀 주소가 변경되었습니다. 다시 실행하세요.")
    if not check_room_listener():
        raise ValueError("Flowroom 작업실의 로컬 서버를 먼저 열어 주세요.")

    standard_config = Path(os.environ["LOCALAPPDATA"]) / "ngrok" / "ngrok.yml"
    has_standard_config = standard_config.is_file()
    has_env_token = bool(os.environ.get("NGROK_AUTHTOKEN"))
    token = None if has_env_token else stored_authtoken()
    prompted = False
    if not (has_standard_config or has_env_token or token):
        if not sys.stdin.isatty() or not prompt_login():
            raise LoginRequired("ngrok 호스트 로그인이 필요합니다. ngrok-host-login.cmd를 실행하세요.")
        token = stored_authtoken()
        if not token:
            raise LoginRequired("ngrok 호스트 연결 정보를 다시 저장해 주세요.")
        prompted = True
    with TemporaryDirectory(prefix="managed-share-", dir=DB_PATH.parent) as folder:
        overlay = Path(folder) / "ngrok.yml"
        overlay.write_text(AGENT_CONFIG, encoding="utf-8")
        config_paths = (standard_config, overlay) if has_standard_config else (overlay,)
        try:
            run_share(executable, config_paths, pinned, pin_path, previous, token)
        except LoginRequired:
            if prompted or not sys.stdin.isatty() or not prompt_login():
                raise
            token = stored_authtoken()
            if not token:
                raise
            run_share(executable, config_paths, pinned, pin_path, previous, token)


def main():
    print("Flowroom 고정 HTTPS 공유 · Windows 호스트", flush=True)
    # host_start stops children with Ctrl+Break; treat it like Ctrl+C so the tunnel child is shut down too.
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, signal.default_int_handler)
    if os.name != "nt" or not ctypes.windll.kernel32.GetConsoleProcessList((ctypes.c_ulong * 1)(), 1):
        print("Windows 터미널 또는 managed-share.cmd에서 실행하세요.", file=sys.stderr)
        return 1
    try:
        with share_lock():
            share_managed(replace="--replace" in sys.argv[1:])
    except (KeyboardInterrupt, EOFError):
        print("고정 HTTPS 공유를 종료했습니다.")
    except (OSError, ValueError, sqlite3.Error, subprocess.SubprocessError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
