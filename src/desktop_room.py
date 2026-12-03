"""Open this Windows user's local Flowroom dashboard from a desktop shortcut."""
import errno
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time

from room_paths import room_db
from server import ROOT, open_admin, registered_host_pid


def listener_pid(port):
    netstat = Path(os.environ["SystemRoot"]) / "System32" / "netstat.exe"
    listing = subprocess.check_output([netstat, "-ano", "-p", "tcp"], creationflags=subprocess.CREATE_NO_WINDOW)
    address = f"127.0.0.1:{port}".encode()
    for line in listing.splitlines():
        fields = line.split()
        if len(fields) == 5 and fields[1] == address and fields[2] == b"0.0.0.0:0":
            return int(fields[-1])
    return None


def open_room(db_path, port):
    import msvcrt

    db_path.parent.mkdir(parents=True, exist_ok=True)
    with (db_path.parent / "desktop-launch.lock").open("a+b") as lock:
        # Windows releases this byte-range lock on close, including after a crash.
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as error:
            if error.errno == errno.EACCES:
                return
            raise

        pid = listener_pid(port)
        if pid is None:
            # A Windows venv launcher has a different PID from the interpreter that owns the socket.
            interpreter = getattr(sys, "_base_executable", None) or sys.executable
            child = subprocess.Popen(
                [interpreter, "-B", str(ROOT / "server.py"), "--db", str(db_path), "serve", "--port", str(port)],
                cwd=ROOT, creationflags=subprocess.CREATE_NO_WINDOW, stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            deadline = time.monotonic() + 12
            while registered_host_pid(db_path, port) != child.pid:
                if child.poll() is not None:
                    raise ValueError(f"협업방 서버를 시작하지 못했습니다. 포트 {port} 사용 여부를 확인하세요.")
                if time.monotonic() >= deadline:
                    raise ValueError("서버 시작을 기다리는 중입니다. 잠시 뒤 바로가기를 다시 여세요.")
                time.sleep(.1)
            pid = listener_pid(port)
            if pid != child.pid:
                raise ValueError("새로 시작한 서버의 수신 포트를 확인하지 못했습니다.")
        open_admin(db_path, port, expected_pid=pid)


if __name__ == "__main__":
    try:
        open_room(room_db(), 8787)
    except (OSError, ValueError, sqlite3.Error, subprocess.SubprocessError) as error:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, str(error), "해커톤 협업방", 0x10)
        sys.exit(1)
