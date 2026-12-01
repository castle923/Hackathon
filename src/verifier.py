"""Run a locally cached, operator-trusted Linux OCI verifier on a room candidate.

The image's immutable /opt/team-room/verify reads one UTF-8 JSON object mapping
validated relative paths to file text from stdin (EOF terminates the object).
It materializes those files in its scratch directory and runs independently
defined tests. Only the trusted wrapper writes the single result object
{"checks":{"test name":true}} to stdout. A failed test is a false boolean in
that object, with wrapper exit status zero. An invalid run or harness error
must exit nonzero. Child output is untrusted input to the wrapper.

Before approving an image, check that its wrapper keeps result descriptors
and input closed to tested code, captures bounded child output on separate
pipes, and prevents child access to wrapper descriptors/memory via /proc or
ptrace (e.g. a non-dumpable wrapper). It must handle TERM and child process cleanup,
fail closed on child/harness errors, and emit results only after that cleanup.
Do not forward child stdout or derive true values from candidate-provided
verdicts. Use an image and Docker daemon without private data or credentials.
"""

import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import signal
import sqlite3
import subprocess
import sys
import threading
import time

from artifacts import Artifacts, encode_files


IMAGE_ID = re.compile(r"sha256:[0-9a-f]{64}")
MAX_WATCH_MINUTES = 420
CONTAINER_ID = re.compile(r"[0-9a-f]{64}")
OWNER = "org.team-room.verifier"
MAX_OUTPUT = 64 * 1024
ATTEMPT_SECONDS = 60
TERMINAL = {"accepted", "blocked", "cancelled"}


class VerificationError(RuntimeError):
    pass


class Obsolete(RuntimeError):
    pass


def checks_from(output):
    if len(output) > MAX_OUTPUT:
        raise VerificationError("격리 시험의 출력 한도가 초과되었습니다.")

    def unique(pairs):
        if len(dict(pairs)) != len(pairs):
            raise ValueError("duplicate key")
        return dict(pairs)

    try:
        result = json.loads(output.decode("utf-8"), object_pairs_hook=unique)
    except (UnicodeError, ValueError, RecursionError) as error:
        raise VerificationError("검증기 응답은 중복 키가 없는 UTF-8 JSON이어야 합니다.") from error
    if (not isinstance(result, dict) or set(result) != {"checks"}
            or not isinstance(result["checks"], dict) or not 1 <= len(result["checks"]) <= 50
            or any(not key.strip() or len(key) > 150 or not key.isprintable() or type(value) is not bool
                   for key, value in result["checks"].items())):
        raise VerificationError("검증기 응답은 이름이 있는 시험의 참/거짓 판정이어야 합니다.")
    return result["checks"]


def pending_candidate(db, run):
    state = db.execute("SELECT stage,candidate,deadline FROM runs WHERE id=?", (run,)).fetchone()
    if not state or state["stage"] in TERMINAL or (state["deadline"] is not None and state["deadline"] <= time.time()):
        return False, None
    if state["stage"] == "review":
        digest = state["candidate"]
    elif state["stage"] == "work":
        newest = db.execute("SELECT artifact FROM snapshots WHERE run_id=? AND task_id=0 ORDER BY rowid DESC LIMIT 1",
                            (run,)).fetchone()
        if not newest:
            return True, None
        digest = newest["artifact"]
        try:
            current, _ = encode_files(Artifacts.candidate_files(db, run))
        except RuntimeError:
            return True, None
        if digest != current:
            return True, None
    else:
        return True, None
    if not digest or db.execute("SELECT 1 FROM receipts WHERE run_id=? AND artifact=?", (run, digest)).fetchone():
        return True, None
    files = Artifacts.snapshot(db, run, digest, 0)
    actual, body = encode_files(files)
    if actual != digest:
        raise VerificationError("저장된 후보의 내용과 해시가 일치하지 않습니다.")
    return True, (digest, body.encode("utf-8"))


class DockerVerifier:
    def __init__(self, executable, image):
        if not IMAGE_ID.fullmatch(image):
            raise VerificationError("이미지는 로컬 sha256 ID로 지정해야 합니다.")
        socket = "npipe:////./pipe/docker_engine" if os.name == "nt" else "unix:///var/run/docker.sock"
        self.command = [executable, "--host", socket]
        self.env = {key: value for key, value in os.environ.items()
                    if key.upper() not in {"DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_TLS", "DOCKER_TLS_VERIFY", "DOCKER_CERT_PATH"}}
        self.image = image
        meta = self.metadata("image", "inspect", "--format", "{{.Id}} {{.Os}} {{json .Config.Volumes}}", image)
        if meta.returncode != 0 or meta.stdout.strip().split() not in (
            [image.encode(), b"linux", b"null"], [image.encode(), b"linux", b"{}"],
        ):
            raise VerificationError("로컬 Docker에 볼륨 선언이 없는 지정 Linux 이미지가 필요합니다.")

    def metadata(self, *args):
        return subprocess.run([*self.command, *args], stdin=subprocess.DEVNULL,
                              capture_output=True, env=self.env, timeout=5, check=False)

    def inspect(self, name, owner):
        format_string = f'{{{{.Id}}}} {{{{index .Config.Labels "{OWNER}"}}}} {{{{.Image}}}} {{{{.State.Status}}}} {{{{.State.ExitCode}}}} {{{{.Created}}}}'
        result = self.metadata("container", "inspect", "--format", format_string, name)
        if result.returncode != 0:
            query = self.metadata("container", "ls", "--all", "--filter", f"name=^/{name}$", "--format", "{{.ID}}")
            if query.returncode == 0 and not query.stdout.strip():
                return None
            raise VerificationError("로컬 컨테이너의 상태를 확인할 수 없습니다.")
        details = result.stdout.decode("ascii").strip().split()
        if (len(details) != 6 or not CONTAINER_ID.fullmatch(details[0]) or details[1] != owner
                or details[2] != self.image):
            raise VerificationError("컨테이너의 작업 소유권을 확인할 수 없습니다.")
        return details[0], details[3], int(details[4]), details[5]

    def cleanup(self, name, owner):
        info = self.inspect(name, owner)
        if info is None:
            return
        container, status, _, _ = info
        if status in {"running", "restarting", "paused"}:
            self.metadata("container", "kill", "--signal=TERM", container)
            until = time.monotonic() + 2
            while time.monotonic() < until:
                info = self.inspect(name, owner)
                if not info:
                    return
                if info[1] in {"created", "exited", "dead"}:
                    break
                time.sleep(.2)
        if not info or info[0] != container or info[1] not in {"created", "exited", "dead"}:
            raise VerificationError("컨테이너가 정상 종료되지 않았습니다.")
        result = self.metadata("container", "rm", container)
        if result.returncode or self.inspect(name, owner) is not None:
            raise VerificationError("종료한 컨테이너의 제거를 확인할 수 없습니다.")

    def verify(self, payload, deadline, still_current):
        owner = secrets.token_hex(16)
        name = f"team-room-verify-{owner}"
        process = None
        threads = []
        try:
            created = self.metadata(
                "container", "create", "--pull=never", "--name", name, "--label", f"{OWNER}={owner}",
                "--network=none", "--ipc=none", "--read-only", "--user=65532:65532", "--cap-drop=ALL",
                "--security-opt=no-new-privileges=true", "--pids-limit=64", "--memory=256m", "--memory-swap=256m",
                "--cpus=1", "--ulimit=nofile=128:128", "--log-driver=none", "--no-healthcheck", "--restart=no",
                "--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=67108864,mode=1777", "--interactive",
                "--entrypoint=/opt/team-room/verify", self.image,
            )
            info = self.inspect(name, owner)
            if created.returncode or not info or created.stdout.strip() != info[0].encode() or info[1] != "created":
                raise VerificationError("격리 컨테이너를 만들지 못했습니다.")
            container = info[0]
            print(f"검증 컨테이너 생성 {name} {container} {info[3]}", flush=True)
            if time.monotonic() >= deadline or not still_current():
                raise Obsolete()
            process = subprocess.Popen([*self.command, "container", "start", "--attach", "--interactive", container],
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                       env=self.env, bufsize=0)
            print(f"검증 연결 시작 {name} PID {process.pid} {self.command[0]}", flush=True)
            output = bytearray()
            overflow = threading.Event()
            pipe_errors = []

            def write():
                try:
                    with process.stdin as stream:
                        remaining = memoryview(payload)
                        while remaining:
                            count = stream.write(remaining)
                            if not count:
                                raise OSError("incomplete input")
                            remaining = remaining[count:]
                except OSError as error:
                    pipe_errors.append(error)

            def read(stream, captured):
                size = 0
                try:
                    with stream:
                        while chunk := stream.read(8192):
                            size += len(chunk)
                            if size > MAX_OUTPUT:
                                overflow.set()
                            elif captured is not None:
                                captured.extend(chunk)
                except OSError as error:
                    pipe_errors.append(error)

            for target, args in ((write, ()), (read, (process.stdout, output)), (read, (process.stderr, None))):
                thread = threading.Thread(target=target, args=args, daemon=True)
                thread.start()
                threads.append(thread)
            while process.poll() is None or any(thread.is_alive() for thread in threads):
                if time.monotonic() >= deadline:
                    raise VerificationError("격리 시험의 실행 시간이 초과되었습니다.")
                if overflow.is_set():
                    raise VerificationError("격리 시험의 출력 한도가 초과되었습니다.")
                if not still_current():
                    raise Obsolete()
                time.sleep(.25)
            info = self.inspect(name, owner)
            if process.returncode or pipe_errors or not info or info[:3] != (container, "exited", 0):
                raise VerificationError("격리 시험 도구가 정상 종료하지 않았습니다.")
            if overflow.is_set():
                raise VerificationError("격리 시험의 출력 한도가 초과되었습니다.")
            return checks_from(output)
        finally:
            try:
                self.cleanup(name, owner)
                if process is not None:
                    process.wait(timeout=2)
                    for thread in threads:
                        thread.join(timeout=.2)
                    if any(thread.is_alive() for thread in threads):
                        raise VerificationError("검증용 Docker CLI 파이프가 아직 열려 있습니다.")
                if process is not None:
                    print(f"검증 컨테이너와 연결 종료 확인 {name}", flush=True)
            except (OSError, ValueError, VerificationError, subprocess.SubprocessError) as error:
                raise VerificationError(f"검증 자원 정리 미확인 {name}: {error}") from error


def watch(store, run, docker, deadline, cancelled):
    def connect():
        db = store.connect()
        db.execute("PRAGMA busy_timeout=500")
        return db

    def job():
        with closing(connect()) as db:
            db.execute("BEGIN")
            return pending_candidate(db, run)

    def active():
        return not cancelled() and time.monotonic() < deadline

    while active():
        available, candidate = job()
        if not available:
            return
        if candidate is None:
            time.sleep(min(.5, max(0, deadline - time.monotonic())))
            continue
        digest, payload = candidate

        def still_current():
            return active() and job()[1] == candidate

        try:
            checks = docker.verify(payload, min(deadline, time.monotonic() + ATTEMPT_SECONDS), still_current)
        except Obsolete:
            continue
        if not active():
            return
        result = None
        with closing(connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if pending_candidate(db, run)[1] == candidate and active():
                result = store.receipt(db, run, digest, f"docker:{docker.image}", checks)
        if result:
            print(f"후보 {digest} 시험 {'통과' if result['passed'] else '실패'}", flush=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description="로컬에 사전 준비된 격리 시험 이미지로 후보를 검증합니다.")
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--run-id", required=True, type=int)
    parser.add_argument("--image", required=True)
    parser.add_argument("--minutes", required=True, type=int)
    args = parser.parse_args(argv)
    if args.run_id < 1 or not 1 <= args.minutes <= MAX_WATCH_MINUTES or not IMAGE_ID.fullmatch(args.image):
        parser.error(f"실행 ID, 1~{MAX_WATCH_MINUTES}분 범위와 로컬 이미지의 전체 sha256 ID가 필요합니다.")
    executable = shutil.which("docker")
    if not executable:
        parser.error("로컬 Docker CLI를 찾을 수 없습니다.")
    if not args.db.is_file():
        parser.error("호스트가 초기화한 SQLite DB가 필요합니다.")
    cancellation = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: cancellation.set())
    try:
        deadline = time.monotonic() + args.minutes * 60
        docker = DockerVerifier(str(Path(executable).resolve()), args.image)
        watch(Artifacts(args.db), args.run_id, docker, deadline, cancellation.is_set)
    except (OSError, ValueError, VerificationError, sqlite3.Error, subprocess.SubprocessError) as error:
        print(f"검증 워커 중단: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
