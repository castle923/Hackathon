import http.client
import io
import itertools
import json
from contextlib import closing
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import zipfile

from artifacts import Artifacts, encode_files, safe_path
from auth import Auth
from engine import Engine
from server import COOKIE


ROOT = Path(__file__).resolve().parents[1] / "src"
SENTENCES = [f"검증 근거 {i}번을 확인했습니다." for i in range(15)]


class ArtifactTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="team-room-artifact-test-")
        self.addCleanup(scratch.cleanup)
        self.db = Path(scratch.name) / "room.db"
        self.engine = Engine(self.db)
        self.artifacts = Artifacts(self.db)
        self.ids = itertools.count(1)
        self.run = None

    def turn(self, actor, action, *, guard=False, **data):
        data["request_id"] = str(next(self.ids))
        if self.run:
            data["run_id"] = self.run
        return self.engine.call(*actor, action, data, guard=self.artifacts.guard if guard else None)

    def coordinator(self, action, **data):
        return self.turn((4, "main", "gemini"), action, **data)

    def work(self):
        self.run = self.turn((1, "main", "gemini"), "start", topic="테스트", mode="proposal")["run_id"]
        mains = [(seat, "main", "gemini") for seat in range(1, 5)]
        proposals = [self.turn(actor, "post", kind="proposal", sentences=SENTENCES)["event_id"] for actor in mains]
        for i, actor in enumerate(mains):
            self.turn(actor, "post", kind="rebuttal", refs=[proposals[(i + 1) % 4]], sentences=SENTENCES)
        self.coordinator("post", kind="spec", sentences=SENTENCES)

    def allocate(self, names):
        parent = (2, "builder", "codex")
        child = (3, "builder", "claude")
        p = self.coordinator("delegate", title="상위", paths=names[:2], assignee=2, provider="codex")["task_id"]
        lease = self.turn(parent, "claim", task_id=p)["lease"]
        c = self.turn(parent, "delegate", title="하위", paths=names[1:2], assignee=3, provider="claude",
                      parent_id=p, lease=lease)["task_id"]
        other = [self.coordinator("delegate", title="추가", paths=[name], assignee=2, provider="codex")["task_id"]
                 for name in names[2:]]
        return [(p, parent), (c, child), *((task, parent) for task in other)], lease

    def call_artifact(self, actor, action, **data):
        return self.artifacts.call(*actor, action, {"run_id": self.run, **data})

    def review(self, digest, verdict):
        reviewers = ((1, "reviewer", "codex"), (4, "reviewer", "claude"))
        options = {"artifact": digest, "sentences": SENTENCES}
        reviews = [self.turn(actor, "post", kind="review", verdict=verdict, **options)["event_id"] for actor in reviewers]
        replies = [self.turn(actor, "post", kind="reply", refs=[reviews[1-i]], **options)["event_id"]
                   for i, actor in enumerate(reviewers)]
        return reviews + replies

    def test_unicode_windows_and_path_collisions(self):
        self.assertEqual(safe_path("디렉터리/한글.py"), "디렉터리/한글.py")
        for name in ("e\u0301.py", "../escape", "CON.py", "D:/file", "dir\\file", "dir/file.", "dir/file "):
            with self.subTest(name=name), self.assertRaises(ValueError):
                safe_path(name)
        for files in ({"A.py": "one", "a.py": "two"}, {"A": "one", "a/other": "two"}):
            with self.subTest(files=files), self.assertRaises(ValueError):
                encode_files(files)

    def test_snapshot_scope_expiry_and_immutable_receipt(self):
        self.work()
        filenames = ["한글.py", "review.txt"]
        allocated, parent_lease = self.allocate(filenames)
        (parent_task, parent), (child_task, child) = allocated
        child_lease = self.turn(child, "claim", task_id=child_task)["lease"]
        with self.assertRaises(PermissionError):
            self.call_artifact(child, "artifact_put", task_id=parent_task, lease=parent_lease, files={filenames[0]: "x"})
        with self.assertRaises(PermissionError):
            self.call_artifact(parent, "artifact_put", task_id=parent_task, lease=parent_lease,
                               files={filenames[0]: "x", filenames[1]: "outside"})
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("UPDATE tasks SET expires=? WHERE id=?", (time.time() - 1, child_task))
        with self.assertRaises(PermissionError):
            self.call_artifact(child, "artifact_put", task_id=child_task, lease=child_lease, files={filenames[1]: "x"})
        replacement = self.turn(child, "claim", task_id=child_task)["lease"]
        self.assertNotEqual(replacement, child_lease)
        with self.assertRaises(PermissionError):
            self.call_artifact(child, "artifact_put", task_id=child_task, lease=child_lease, files={filenames[1]: "x"})
        files = {filenames[0]: "first = 1\n", filenames[1]: "exact test document\n"}
        child_sha = self.call_artifact(child, "artifact_put", task_id=child_task, lease=replacement,
                                       files={filenames[1]: files[filenames[1]]})["artifact"]
        with self.assertRaises(ValueError):
            self.turn(parent, "submit", task_id=parent_task, lease=parent_lease, artifact=child_sha,
                      guard=True, sentences=SENTENCES)
        self.turn(child, "submit", task_id=child_task, lease=replacement, artifact=child_sha, guard=True, sentences=SENTENCES)
        parent_sha = self.call_artifact(parent, "artifact_put", task_id=parent_task, lease=parent_lease,
                                        files={filenames[0]: files[filenames[0]]})["artifact"]
        self.turn(parent, "submit", task_id=parent_task, lease=parent_lease, artifact=parent_sha, guard=True, sentences=SENTENCES)
        coordinator = (4, "main", "gemini")
        digest = self.call_artifact(coordinator, "candidate_build")["artifact"]
        self.assertEqual(digest, encode_files(files)[0])
        self.assertEqual(self.call_artifact((1, "reviewer", "codex"), "artifact_get", artifact=digest)["files"], files)
        with patch("artifacts.subprocess.run") as executor:
            result = self.call_artifact(coordinator, "verify", artifact=digest)
            self.assertEqual(result["status"], "needs_isolated_verifier")
            self.assertFalse(result["passed"])
            executor.assert_not_called()
        with self.assertRaises(RuntimeError):
            self.coordinator("candidate", artifact=digest, evidence="invented", guard=True)
        with closing(self.artifacts.connect()) as db, db:
            good = self.artifacts.receipt(db, self.run, digest, "local-verifier", {"independent check": True})
            self.assertEqual(self.artifacts.receipt(db, self.run, digest, "local-verifier", good["checks"]), good)
            with self.assertRaises(RuntimeError):
                self.artifacts.receipt(db, self.run, digest, "local-verifier", {"independent check": False})
        self.assertEqual(self.call_artifact(coordinator, "verify", artifact=digest), good)
        self.coordinator("candidate", artifact=digest, evidence="ignored in favor of receipt", guard=True)
        published = self.engine.call(1, "main", "gemini", "read", {"run_id": self.run})["events"][-1]["body"]
        self.assertEqual((published["artifact"], published["evidence"]), (digest, good["evidence"]))
        with self.assertRaises(ValueError):
            self.artifacts.release_zip(self.run, digest)
        refs = self.review(digest, "approve")
        self.coordinator("decide", artifact=digest, refs=refs, verdict="accepted", sentences=SENTENCES, guard=True)
        with zipfile.ZipFile(io.BytesIO(self.artifacts.release_zip(self.run, digest))) as archive:
            self.assertEqual(archive.namelist(), sorted(files))
            self.assertEqual({name: archive.read(name) for name in archive.namelist()},
                             {name: body.encode("utf-8") for name, body in files.items()})
        with self.assertRaises(ValueError):
            self.artifacts.release_zip(self.run, parent_sha)

    def test_two_round_budget_keeps_final_vote_and_review_seats(self):
        self.work()
        allocated, parent_lease = self.allocate(["a.py", "b.py", "c.py", "d.py"])
        with self.assertRaisesRegex(RuntimeError, "독립 검토"):
            self.coordinator("delegate", title="세 번째 작성자", paths=["e.py"], assignee=1, provider="codex")
        for task, actor in [*allocated[1:], allocated[0]]:
            lease = parent_lease if task == allocated[0][0] else self.turn(actor, "claim", task_id=task)["lease"]
            self.turn(actor, "submit", task_id=task, lease=lease, artifact="a"*64, sentences=SENTENCES)
        first = "b"*64
        self.assertEqual(self.coordinator("candidate", artifact=first, evidence="시험 1")["round"], 1)
        with self.assertRaises(PermissionError):
            self.turn((2, "reviewer", "claude"), "post", kind="review", artifact=first, verdict="approve", sentences=SENTENCES)
        self.review(first, "block")
        tasks = [task for task, _ in allocated]
        with self.assertRaisesRegex(RuntimeError, "예산"):
            self.coordinator("revise", task_ids=tasks[:3])
        self.coordinator("revise", task_ids=tasks[:2])
        for task, actor in reversed(allocated[:2]):
            lease = self.turn(actor, "claim", task_id=task)["lease"]
            self.turn(actor, "submit", task_id=task, lease=lease, artifact="c"*64, sentences=SENTENCES)
        second = "d"*64
        self.assertEqual(self.coordinator("candidate", artifact=second, evidence="시험 2")["round"], 2)
        refs = self.review(second, "approve")
        self.assertEqual(self.coordinator("decide", artifact=second, refs=refs, verdict="accepted", sentences=SENTENCES)["stage"], "accepted")
        events = self.engine.call(1, "main", "gemini", "read", {"run_id": self.run, "limit": 50})["events"]
        self.assertEqual(sum("sentences" in event["body"] for event in events), 24)


class HostLifecycleTest(unittest.TestCase):
    @staticmethod
    def fetch(port, path, headers=None):
        with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=2)) as client:
            client.request("GET", path, headers=headers or {})
            response = client.getresponse()
            return response.status, response.getheader("Content-Type"), response.read()

    def test_real_subprocess_local_stop_releases_port(self):
        with tempfile.TemporaryDirectory(prefix="team-room-host-test-") as scratch:
            db = Path(scratch) / "host.db"
            with socket.socket() as reservation:
                reservation.bind(("127.0.0.1", 0))
                port = reservation.getsockname()[1]
            # The Windows venv launcher can create a second Python process with a different PID.
            interpreter = getattr(sys, "_base_executable", sys.executable)
            command = [interpreter, "-B", str(ROOT / "server.py"), "--db", str(db)]
            started = time.time()
            process = subprocess.Popen([*command, "serve", "--port", str(port)], stdin=subprocess.DEVNULL,
                                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, cwd=ROOT)
            owned = False
            try:
                until = time.monotonic() + 8
                while process.poll() is None and time.monotonic() < until:
                    try:
                        with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as state:
                            row = state.execute("SELECT pid,started FROM host_instances WHERE port=?", (port,)).fetchone()
                        owned = row is not None and row[0] == process.pid and row[1] >= started
                        if owned:
                            break
                    except sqlite3.OperationalError:
                        pass
                    time.sleep(0.05)
                self.assertTrue(owned, "No matching registered host child before deadline")
                status, _, body = self.fetch(port, "/api/session")
                self.assertEqual((status, json.loads(body)), (200, {"authenticated": False}))
                files = {"후보.txt": "기능 시험용 자료\n"}
                with closing(sqlite3.connect(db)) as state, state:
                    run = state.execute("INSERT INTO runs(topic,stage) VALUES ('시험','review')").lastrowid
                    digest = Artifacts.store(state, run, 0, files)
                    state.execute("UPDATE runs SET candidate=? WHERE id=?", (digest, run))
                path = f"/api/releases/{run}/{digest}.zip"
                self.assertEqual(self.fetch(port, path)[0], 401)
                auth = Auth(db)
                pairing = auth.join({"invite": auth.invite(1), "name": "테스트"})
                auth.approve(pairing["request_id"], pairing["code"])
                token, _ = auth.exchange(pairing)
                cookie = {"Cookie": f"{COOKIE}={token}"}
                self.assertEqual(self.fetch(port, path, cookie)[0], 404)
                with closing(sqlite3.connect(db)) as state, state:
                    state.execute("UPDATE runs SET stage='accepted' WHERE id=?", (run,))
                with auth.transaction() as state:
                    actor = auth.actor(state, token, "browser")
                    bridge_code = auth.bridge_code(state, actor, {"role": "main", "provider": "gemini"})
                bearer = auth.bridge_exchange(bridge_code)["token"]
                self.assertEqual(self.fetch(port, path, {"Authorization": f"Bearer {bearer}"})[0], 401)
                status, mime, body = self.fetch(port, path, cookie)
                self.assertEqual((status, mime), (200, "application/zip"))
                with zipfile.ZipFile(io.BytesIO(body)) as archive:
                    self.assertEqual(archive.namelist(), list(files))
                    self.assertEqual(archive.read("후보.txt"), files["후보.txt"].encode("utf-8"))
            finally:
                if owned and process.poll() is None:
                    stopped = subprocess.run([*command, "stop-host", "--port", str(port)], stdin=subprocess.DEVNULL,
                                             capture_output=True, cwd=ROOT, timeout=6, check=False)
                    self.assertEqual(stopped.returncode, 0, stopped.stderr)
                out, _ = process.communicate(timeout=6)
            self.assertEqual(process.returncode, 0, out)
            with closing(sqlite3.connect(db)) as state:
                self.assertIsNone(state.execute("SELECT port FROM host_instances WHERE port=?", (port,)).fetchone())
            with socket.socket() as probe:
                probe.settimeout(1)
                self.assertNotEqual(probe.connect_ex(("127.0.0.1", port)), 0)
        self.assertFalse(Path(scratch).exists())


if __name__ == "__main__":
    unittest.main()
