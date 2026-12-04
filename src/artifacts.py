"""Immutable text snapshots, task ownership, candidate assembly and verification receipts."""
import argparse
from contextlib import closing
import hashlib
import io
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import time
import unicodedata
import zipfile


def safe_path(path):
    if not isinstance(path, str) or not path or len(path) > 180 or path != unicodedata.normalize("NFC", path):
        raise ValueError("유효한 프로젝트 상대 경로가 필요합니다.")
    for part in path.split("/"):
        if (not re.fullmatch(r"[\w-][\w. -]*", part) or part.endswith((".", " "))
                or re.fullmatch(r"(?i:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])", part.split(".")[0])):
            raise ValueError("숨김 파일, 장치 경로, 상대 이동 및 특수 경로는 허용하지 않습니다.")
    return path


def encode_files(files):
    if not isinstance(files, dict) or len(files) > 100:
        raise ValueError("files는 최대 100개 경로와 텍스트의 객체입니다.")
    names = set()
    for path, source in files.items():
        key = safe_path(path).casefold()
        if key in names or any(key.startswith(n + "/") or n.startswith(key + "/") for n in names):
            raise ValueError("경로 대소문자 또는 파일/디렉터리가 충돌합니다.")
        if not isinstance(source, str) or "\x00" in source:
            raise ValueError("텍스트 소스만 제출할 수 있습니다.")
        names.add(key)
    encoded = json.dumps(files, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    payload = encoded.encode("utf-8")
    if len(payload) > 800_000:
        raise ValueError("파일 합계가 800KB를 초과했습니다.")
    return hashlib.sha256(payload).hexdigest(), encoded


def fixture_checks(root):
    """Only called after exact equality with the bundled, operator-owned sample."""
    def run(*args):
        return subprocess.run([sys.executable, "-B", "-X", "utf8", *args], cwd=root,
                              capture_output=True, encoding="utf-8", errors="replace", timeout=10,
                              env={k:v for k,v in os.environ.items() if k.upper() in {
                                  "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PATH", "LANG"}} | {"PYTHONIOENCODING": "utf-8"})
    good = run("summary_cli.py", "fixtures/intake.csv")
    missing = run("summary_cli.py", "missing.csv")
    suite = run("-m", "unittest", "-v", "test_summary_cli")
    return {
        "expected_csv": good.returncode == 0 and good.stdout.splitlines() == ["구역,처리 완료,대기", "A,1,1", "B,2,1"] and "T06" in good.stderr,
        "missing_file": missing.returncode != 0 and not missing.stdout and bool(missing.stderr.strip()),
        "unit_test": suite.returncode == 0 and "test_mixed_status" in suite.stderr,
    }


def matches_paths(files, paths):
    """True when the files fill the task's paths: a file path must be present itself, and a folder path
    (one that names no file of the submission, e.g. "builder-2") takes any files beneath it, at least one."""
    names = set(files)
    folders = [p.rstrip('/') for p in paths if p.endswith('/') or p not in names]
    exact = {p for p in paths if p in names}
    inside = lambda name: any(name.startswith(folder + '/') for folder in folders)
    return (all(name in exact or inside(name) for name in names)
            and all(any(name.startswith(folder + '/') for name in names) for folder in folders))


class Artifacts:
    def __init__(self, db_path):
        self.path = str(db_path)
        with closing(self.connect()) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS snapshots(
                    run_id INTEGER, task_id INTEGER, artifact TEXT, files TEXT NOT NULL,
                    PRIMARY KEY(run_id,task_id,artifact));
                CREATE TABLE IF NOT EXISTS receipts(
                    run_id INTEGER, artifact TEXT, evidence TEXT, origin TEXT, passed INTEGER, detail TEXT,
                    PRIMARY KEY(run_id,artifact));
            """)

    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        return db

    @staticmethod
    def store(db, run, slot, files):
        digest, body = encode_files(files)
        db.execute("INSERT OR IGNORE INTO snapshots VALUES (?,?,?,?)", (run, slot, digest, body))
        return digest

    @staticmethod
    def snapshot(db, run, digest, slot=None):
        if not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
            raise ValueError("올바른 SHA-256이 필요합니다.")
        query = "SELECT files FROM snapshots WHERE run_id=? AND artifact=?"
        args = [run, digest]
        if slot is not None:
            query += " AND task_id=?"
            args.append(slot)
        row = db.execute(query, args).fetchone()
        if not row:
            raise ValueError("이 실행에 해당 변경본이 없습니다.")
        return json.loads(row[0])

    @staticmethod
    def candidate_files(db, run):
        base = db.execute("SELECT files FROM snapshots WHERE run_id=? AND task_id=-1", (run,)).fetchone()
        files = json.loads(base[0]) if base else {}
        tasks = list(db.execute("SELECT * FROM tasks WHERE run_id=? ORDER BY id", (run,)))
        if not tasks or any(t["status"] != "done" for t in tasks):
            raise RuntimeError("모든 빌더 제출이 먼저 필요합니다.")
        modified = set()
        for task in tasks:
            part = Artifacts.snapshot(db, run, task["artifact"], task["id"])
            if not matches_paths(part, json.loads(task["paths"])) or modified.intersection(part):
                raise RuntimeError("제출한 파일과 작업 소유 범위가 일치하지 않습니다.")
            modified.update(part)
            files.update(part)
        encode_files(files)
        return files

    @staticmethod
    def receipt(db, run, digest, origin, checks):
        if not checks or len(checks) > 50 or any(not isinstance(k,str) or not k or len(k)>150 or type(v) is not bool for k,v in checks.items()):
            raise ValueError("시험별 판정 {시험명: true/false}가 필요합니다.")
        detail = json.dumps(checks, ensure_ascii=False, sort_keys=True)
        evidence = hashlib.sha256(f"{run}/{digest}/{origin}/{detail}".encode()).hexdigest()
        passed = all(checks.values())
        previous = db.execute("SELECT evidence FROM receipts WHERE run_id=? AND artifact=?", (run,digest)).fetchone()
        if previous and previous["evidence"] != evidence:
            raise RuntimeError("후보의 기존 시험 증거를 보존합니다. 새 변경본이나 새 실행으로 검증하세요.")
        db.execute("INSERT OR IGNORE INTO receipts VALUES (?,?,?,?,?,?)", (run,digest,evidence,origin,passed,detail))
        return {"artifact":digest,"evidence":evidence,"passed":passed,"origin":origin,"checks":checks}

    def call(self, seat, role, provider, action, data):
        run = data.get("run_id")
        if type(run) is not int or run < 1:
            raise ValueError("run_id가 필요합니다.")
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT stage,deadline,workflow_version,candidate FROM runs WHERE id=?", (run,)).fetchone()
            if row is None:
                raise ValueError("실행이 없습니다.")
            if action == "artifact_get":
                files = self.snapshot(db, run, data.get("artifact"))
                return {"artifact":data["artifact"], "files":files}
            if row["deadline"] is not None and row["deadline"] <= time.time():
                raise RuntimeError("작업 시간이 만료되었습니다.")
            if action == "verify" and role == "tester":
                if type(seat) is not int or seat not in range(1, 5) or provider not in ("codex", "claude") or row["workflow_version"] != 2 or row["stage"] != "test" or data.get("artifact") != row["candidate"]:
                    raise PermissionError("시험 단계의 현재 후보만 조회할 수 있습니다.")
                previous = db.execute("SELECT * FROM receipts WHERE run_id=? AND artifact=?", (run, row["candidate"])).fetchone()
                if not previous:
                    raise RuntimeError("현재 후보의 독립 시험 영수증이 없습니다.")
                return {"artifact": row["candidate"], "evidence": previous["evidence"], "passed": bool(previous["passed"]),
                        "origin": previous["origin"], "checks": json.loads(previous["detail"])}
            if action == "artifact_put":
                if row[0] != "work" or role != "builder":
                    raise PermissionError("구현 단계의 담당 빌더여야 합니다.")
                task = db.execute("SELECT * FROM tasks WHERE run_id=? AND id=?", (run,data.get("task_id"))).fetchone()
                if (not task or task["assignee"] != seat or task["provider"] != provider or task["status"] != "claimed"
                        or task["expires"] <= time.time() or not isinstance(data.get("lease"),str)
                        or not secrets.compare_digest(task["lease"].encode(),data["lease"].encode())):
                    raise PermissionError("현재 작업 임대가 필요합니다.")
                files = data.get("files")
                digest, _ = encode_files(files)
                if not matches_paths(files, json.loads(task["paths"])):
                    raise PermissionError("할당된 파일만 빠짐없이 제출해야 합니다. 폴더로 배정된 작업은 그 폴더 아래 경로(예: builder-2/index.html)로 올립니다.")
                self.store(db,run,task["id"],files)
                return {"artifact":digest,"paths":sorted(files)}
            if row["workflow_version"] == 3:
                allowed = seat == 0 and role == "main"
            else:
                allowed = seat == 4 and provider == "gemini" and (role == "main" or (role == "planner" and row["workflow_version"] == 2))
            if not allowed or row[0] not in ("work","review"):
                raise PermissionError("구현·검토 단계의 중재자 기능입니다.")
            if action == "main_put":
                # Direct runs: main uploads the one integrated project that becomes the result; builder folders stay inputs.
                if row["workflow_version"] != 3 or row[0] != "work":
                    raise PermissionError("직접 요청 실행의 통합 단계에서만 Main 통합본을 올릴 수 있습니다.")
                from engine import decision_due, waited_out  # engine imports this module; the deadline lives there
                if not decision_due() and not waited_out(db, run) and any(t["status"] != "done" for t in db.execute("SELECT status FROM tasks WHERE run_id=?", (run,))):
                    raise RuntimeError("모든 빌더 제출이 먼저 필요합니다.")
                files = data.get("files")
                digest, _ = encode_files(files)
                self.store(db, run, 0, files)
                return {"artifact": digest, "paths": sorted(files)}
            if action == "candidate_build":
                files = self.candidate_files(db,run)
                if row["workflow_version"] == 2:
                    path = f"docs/flowroom-run-{run}.md"
                    key = path.casefold()
                    if any(key == p.casefold() or key.startswith(p.casefold() + "/") or p.casefold().startswith(key + "/") for p in files):
                        raise RuntimeError("문서 경로가 후보 파일과 충돌합니다.")
                return {"artifact":self.store(db,run,0,files),"paths":sorted(files)}
            if action == "verify":
                digest = data.get("artifact")
                files = self.snapshot(db,run,digest,0)
                previous = db.execute("SELECT * FROM receipts WHERE run_id=? AND artifact=?", (run,digest)).fetchone()
                if previous:
                    return {"artifact":digest,"evidence":previous["evidence"],"passed":bool(previous["passed"]),
                            "origin":previous["origin"],"checks":json.loads(previous["detail"])}
                from demo_files import FILES, FIRST_CANDIDATE
                if files != FILES and files != FIRST_CANDIDATE:
                    return {"artifact":digest,"passed":False,"status":"needs_isolated_verifier",
                            "detail":"승인된 독립 환경에서 시험 후 호스트 로컬 attest로 후보 해시에 증거를 연결하세요."}
                with tempfile.TemporaryDirectory(prefix="team-room-approved-sample-") as tmp:
                    export_files(files, Path(tmp))
                    return self.receipt(db,run,digest,"bundled-fixture",fixture_checks(tmp))
            raise ValueError("알 수 없는 변경본 작업입니다.")

    def guard(self, seat, role, provider, action, data):
        with closing(self.connect()) as db:
            run, digest = data.get("run_id"), data.get("artifact")
            if action == "submit":
                self.snapshot(db,run,digest,data.get("task_id"))
            elif action in ("candidate","decide"):
                self.snapshot(db,run,digest,0)
                version = db.execute("SELECT workflow_version FROM runs WHERE id=?", (run,)).fetchone()
                # Direct runs take main's own integrated upload (main_put); other runs must use the merged builder tree.
                if action == "candidate" and not (version and version[0] == 3) and digest != encode_files(self.candidate_files(db,run))[0]:
                    raise RuntimeError("최신 통합 후보가 아닙니다.")
                result = db.execute("SELECT * FROM receipts WHERE run_id=? AND artifact=?", (run,digest)).fetchone()
                if version and version[0] == 3:
                    # direct runs: main's final review is the acceptance gate; a receipt is attached only if one exists.
                    if action == "candidate":
                        data = {**data,"evidence":result["evidence"] if result else "main-review","checks_passed":bool(result and result["passed"])}
                    return data
                if not result or (action == "decide" and data.get("verdict") == "accepted" and not result["passed"]):
                    raise RuntimeError("이 후보의 시험 증거가 필요합니다.")
                if action == "candidate":
                    data = {**data,"evidence":result["evidence"],"checks_passed":bool(result["passed"])}
            return data

    def release_files(self, run, digest):
        with closing(self.connect()) as db:
            # The accepted candidate, or in a direct run its latest candidate whatever the verdict, so the team still
            # has the last integrated project to submit when the deadline comes before an acceptance.
            result = db.execute("SELECT workflow_version FROM runs WHERE id=? AND candidate=? AND (stage='accepted' OR workflow_version=3)", (run,digest)).fetchone()
            if not result:
                raise ValueError("채택된 변경본을 찾을 수 없습니다.")
            files = self.snapshot(db,run,digest,0)
            if encode_files(files)[0] != digest:
                raise RuntimeError("후보의 내용과 해시가 일치하지 않습니다.")
            if result['workflow_version'] == 2:
                doc = db.execute("SELECT * FROM run_documents WHERE run_id=? AND candidate=?", (run,digest)).fetchone()
                if not doc or doc['path'] != f'docs/flowroom-run-{run}.md' or hashlib.sha256(doc['markdown'].encode('utf-8')).hexdigest() != doc['sha256']:
                    raise RuntimeError("후보에 연결된 문서가 없거나 해시가 일치하지 않습니다.")
                key = doc['path'].casefold()
                if any(key == p.casefold() or key.startswith(p.casefold() + '/') or p.casefold().startswith(key + '/') for p in files):
                    raise RuntimeError("문서 경로가 후보 파일과 충돌합니다.")
                files[doc['path']] = doc['markdown']
                encode_files(files)
        return files

    def release_zip(self, run, digest):
        return zip_files(self.release_files(run, digest))

    def submission_zip(self, run, task_id):
        """A builder task's last submission, while the run is still going, so the team can check work in the middle."""
        with closing(self.connect()) as db:
            task = db.execute("SELECT artifact FROM tasks WHERE run_id=? AND id=?", (run, task_id)).fetchone()
            if not task or not task["artifact"]:
                raise ValueError("이 작업의 제출본이 없습니다.")
            files = self.snapshot(db, run, task["artifact"], task_id)
        if encode_files(files)[0] != task["artifact"]:
            raise RuntimeError("제출본의 내용과 해시가 일치하지 않습니다.")
        return zip_files(files)


def zip_files(files):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path, source in sorted(files.items()):
            archive.writestr(safe_path(path), source.encode("utf-8"))
    return output.getvalue()


def export_files(files, folder):
    encode_files(files)
    if folder.is_symlink() or any(folder.iterdir()):
        raise ValueError("비어 있는 전용 디렉터리가 필요합니다.")
    for name, body in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("x",encoding="utf-8",newline="") as file:
            file.write(body)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="호스트 로컬 변경본 관리")
    parser.add_argument("--db",required=True)
    commands = parser.add_subparsers(dest="action",required=True)
    for action in ("base","export","attest"):
        sub = commands.add_parser(action)
        sub.add_argument("run_id",type=int)
        if action != "base":
            sub.add_argument("artifact")
        sub.add_argument("path",type=Path)
    args = parser.parse_args()
    service = Artifacts(args.db)
    with closing(service.connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if args.action == "export":
            args.path.mkdir(parents=True, exist_ok=True)
            export_files(service.snapshot(db,args.run_id,args.artifact,0),args.path)
        elif args.action == "base":
            exists = db.execute("SELECT stage FROM runs WHERE id=?",(args.run_id,)).fetchone()
            if not exists or exists[0] != "proposal" or db.execute("SELECT 1 FROM snapshots WHERE run_id=? AND task_id=-1",(args.run_id,)).fetchone():
                parser.error("실행 생성 직후에 기준 소스를 한 번 지정할 수 있습니다.")
            base = service.store(db,args.run_id,-1,json.loads(args.path.read_text(encoding="utf-8")))
            db.execute("UPDATE runs SET base_artifact=? WHERE id=?", (base,args.run_id))
            print(base)
        else:
            service.snapshot(db,args.run_id,args.artifact,0)
            report = json.loads(args.path.read_text(encoding="utf-8"))
            if not isinstance(report,dict) or report.get("artifact") != args.artifact or not isinstance(report.get("checks"),dict):
                parser.error("시험 보고서의 artifact와 checks가 필요합니다.")
            print(json.dumps(service.receipt(db,args.run_id,args.artifact,"local-verifier",report["checks"]),ensure_ascii=False))
