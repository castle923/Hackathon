"""Run the team browser and Streamable HTTP MCP endpoint on a private IPv4."""
import argparse
from contextlib import closing
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import time

from artifacts import Artifacts
from engine import Engine
from room_paths import room_db
from server import Hub, ROOT, lan_ipv4, serve_until_stopped
from team_lan_state import active_lan_url


PORT = 7410


def default_address():
    # UDP connect consults the local routing table without sending a packet.
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as route:
        route.connect(("192.0.2.1", 9))
        return lan_ipv4(route.getsockname()[0])


def retire_old_address(path, previous):
    with closing(sqlite3.connect(path, isolation_level=None)) as db:
        pending = db.execute("""UPDATE host_instances SET stopping=1 WHERE port=? AND stopping=0
            AND EXISTS (SELECT 1 FROM lan_listener lan WHERE lan.port=host_instances.port
                AND lan.pid=host_instances.pid AND lan.url=? AND lan.seen>=host_instances.started)""",
                             (PORT, previous)).rowcount
        if not pending:
            raise ValueError("팀 주소가 이미 변경 중입니다. 잠시 뒤 다시 여세요.")
        deadline = time.monotonic() + 6
        while db.execute("SELECT 1 FROM host_instances WHERE port=? AND stopping=1", (PORT,)).fetchone():
            if time.monotonic() >= deadline:
                raise ValueError("이전 팀 접속이 종료되는 중입니다. 잠시 뒤 다시 여세요.")
            time.sleep(.1)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=room_db())
    parser.add_argument("--bind", help="팀이 사용할 이 PC의 사설 IPv4 (기본값은 현재 네트워크)")
    parser.add_argument("--windows-firewall", action="store_true", help="Windows의 사설망 TCP 7410 수신 규칙 확인")
    args = parser.parse_args(argv)
    try:
        from lan_mcp import LanMcp
    except ImportError as error:
        print(f"팀 서버의 MCP SDK를 불러오지 못했습니다 ({error.name}). requirements.txt를 설치한 Python으로 여세요.", file=sys.stderr)
        return 1
    try:
        ip = lan_ipv4(args.bind) if args.bind else default_address()
        path = args.db.resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        url = f"http://{ip}:{PORT}"
        previous = active_lan_url(path)
        if args.windows_firewall:
            powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
            subprocess.run([powershell, "-NoProfile", "-File", ROOT / "team-lan-firewall.ps1",
                            "-PythonPath", getattr(sys, "_base_executable", sys.executable)], check=True)
        if previous == url:
            print(f"이미 실행 중인 팀 주소  {url}/", flush=True)
            return 0
        # Binding first leaves the old listener available if the new IP is unavailable.
        with Hub(path, None, PORT, Engine(path), Artifacts(path), lan_ip=ip) as hub:
            if previous:
                retire_old_address(path, previous)
            with LanMcp(path) as hub.lan_mcp:
                print(f"팀 접속 주소  {url}/\n에이전트 MCP  {url}/mcp\n호스트에서 이 창을 유지하세요.", flush=True)
                serve_until_stopped(hub, path)
    except KeyboardInterrupt:
        return 0
    except (ValueError, OSError, sqlite3.Error, subprocess.SubprocessError) as error:
        print(f"팀 접속 시작 실패: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
