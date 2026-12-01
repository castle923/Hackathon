import io
from contextlib import closing, redirect_stderr
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from artifacts import Artifacts
from engine import Engine
import verifier


IMAGE = "sha256:" + "a" * 64
CONTAINER = "b" * 64


class FakeDocker:
    def __init__(self, output=b'{"checks":{"independent":true}}'):
        self.name = None
        self.owner = None
        self.status = None
        self.output = output
        self.calls = []
        self.payload = bytearray()
        self.keep_running = False

    def run(self, argv, **opts):
        args = argv[3:]
        self.calls.append(args)
        result = b""
        if args[:2] == ["image", "inspect"]:
            result = f"{IMAGE} linux null".encode()
        if args[:2] == ["container", "create"]:
            self.name = args[args.index("--name") + 1]
            self.owner = args[args.index("--label") + 1].split("=", 1)[1]
            self.status = "created"
            result = CONTAINER.encode()
        if args[:2] == ["container", "inspect"]:
            if self.status is None:
                return subprocess.CompletedProcess(argv, 1, b"", b"")
            result = f"{CONTAINER} {self.owner} {IMAGE} {self.status} 0 2026-11-30T00:00:00Z".encode()
        if args[:2] == ["container", "kill"]:
            self.status = "exited"
        if args[:2] == ["container", "rm"]:
            self.status = None
        return subprocess.CompletedProcess(argv, 0, result, b"")

    def popen(self, argv, **opts):
        self.calls.append(argv[3:])
        captured = self.payload

        class Input(io.BytesIO):
            def write(self, data):
                captured.extend(data)
                return len(data)

        self.status = "running" if self.keep_running else "exited"
        return Mock(stdin=Input(), stdout=io.BytesIO(self.output), stderr=io.BytesIO(b""), returncode=0,
                    poll=lambda: None if self.status == "running" else 0)


class DockerTests(unittest.TestCase):
    def verify(self, fake, current=lambda: True):
        with patch.object(verifier.subprocess, "run", side_effect=fake.run), \
                patch.object(verifier.subprocess, "Popen", side_effect=fake.popen), patch("builtins.print"):
            return verifier.DockerVerifier("mock-docker", IMAGE).verify(b'{"app.py":"source"}',
                                                                      time.monotonic() + 1, current)

    def test_verified_output_uses_bounded_container_and_clean_stdin(self):
        fake = FakeDocker()
        self.assertEqual(self.verify(fake), {"independent": True})
        self.assertEqual(fake.payload, b'{"app.py":"source"}')
        create = next(call for call in fake.calls if call[:2] == ["container", "create"])
        for required in ("--pull=never", "--network=none", "--read-only", "--user=65532:65532", "--cap-drop=ALL",
                         "--pids-limit=64", "--memory=256m", "--cpus=1", "--entrypoint=/opt/team-room/verify"):
            self.assertIn(required, create)
        self.assertFalse(any(arg.startswith(("--mount", "--volume")) for arg in create))
        self.assertIn(["container", "rm", CONTAINER], fake.calls)
        self.assertIsNone(fake.status)

    def test_output_overflow_and_forged_protocol_fail_closed(self):
        for output in (b"x" * (verifier.MAX_OUTPUT + 1), b'{"checks":{"a":true,"a":false}}',
                       b'{"checks":{"a":1}}', b'child output\n{"checks":{"a":true}}'):
            with self.subTest(sample=output[:30]):
                fake = FakeDocker(output)
                with self.assertRaises(verifier.VerificationError):
                    self.verify(fake)
                self.assertIsNone(fake.status)

    def test_cancellation_signals_only_owned_container(self):
        fake = FakeDocker()
        fake.keep_running = True
        with self.assertRaises(verifier.Obsolete):
            self.verify(fake, Mock(side_effect=[True, False]))
        self.assertIn(["container", "kill", "--signal=TERM", CONTAINER], fake.calls)
        self.assertIn(["container", "rm", CONTAINER], fake.calls)
        self.assertIsNone(fake.status)

    def test_owned_identity_is_required_for_cleanup(self):
        fake = FakeDocker()
        fake.status = "running"
        fake.owner = "another-task"
        with patch.object(verifier.subprocess, "run", side_effect=fake.run):
            docker = verifier.DockerVerifier("mock-docker", IMAGE)
            with self.assertRaisesRegex(verifier.VerificationError, "소유권"):
                docker.cleanup("expected", "different")
        self.assertFalse(any(call[1] in ("kill", "rm") for call in fake.calls))

    def test_failed_graceful_shutdown_does_not_force_remove(self):
        fake = FakeDocker()
        fake.status = "running"
        fake.owner = "this-task"

        def ignore_term(argv, **opts):
            if argv[3:5] == ["container", "kill"]:
                fake.calls.append(argv[3:])
                return subprocess.CompletedProcess(argv, 0, b"", b"")
            return fake.run(argv, **opts)

        with patch.object(verifier.subprocess, "run", side_effect=ignore_term), \
                patch.object(verifier.time, "monotonic", side_effect=[0, 3]):
            docker = verifier.DockerVerifier("mock-docker", IMAGE)
            with self.assertRaisesRegex(verifier.VerificationError, "정상 종료되지"):
                docker.cleanup("expected", "this-task")
        self.assertEqual([call for call in fake.calls if call[1] in ("kill", "rm")],
                         [["container", "kill", "--signal=TERM", CONTAINER]])

    def test_tag_and_remote_docker_environment_are_excluded(self):
        fake = FakeDocker()
        with patch.object(verifier.subprocess, "run", side_effect=fake.run) as run, \
                patch.dict(verifier.os.environ, {"DOCKER_HOST": "tcp://remote:2375", "DOCKER_CONTEXT": "remote"}):
            with self.assertRaises(verifier.VerificationError):
                verifier.DockerVerifier("mock-docker", "fixture:latest")
            self.assertEqual(run.call_count, 0)
            docker = verifier.DockerVerifier("mock-docker", IMAGE)
            self.assertNotIn("DOCKER_HOST", docker.env)
            self.assertNotIn("DOCKER_CONTEXT", docker.env)
            self.assertTrue(docker.command[2].startswith(("npipe:", "unix:")))


class ReceiptTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory(prefix="team-room-fake-verifier-"))
        path = Path(folder, "room.sqlite")
        Engine(path)
        self.artifacts = Artifacts(path)
        self.files = {"app.py": "print('sample')\n"}
        with closing(self.artifacts.connect()) as db, db:
            db.execute("INSERT INTO runs (id,topic,stage) VALUES (1,'sample','work')")
            part = self.artifacts.store(db, 1, 1, self.files)
            db.execute("INSERT INTO tasks (id,run_id,title,paths,assignee,provider,status,artifact) VALUES (1,1,'sample','[\"app.py\"]',2,'codex','done',?)", (part,))
            self.digest = self.artifacts.store(db, 1, 0, self.files)

    def test_cli_accepts_a_seven_hour_watch(self):
        args = ["--db", self.artifacts.path, "--run-id", "1", "--image", IMAGE, "--minutes"]
        with (patch.object(verifier.shutil, "which", return_value="fake-docker") as which,
              patch.object(verifier.signal, "signal"), patch.object(verifier.time, "monotonic", return_value=100),
              patch.object(verifier, "DockerVerifier") as docker, patch.object(verifier, "watch") as watch):
            with redirect_stderr(io.StringIO()) as stderr, self.assertRaises(SystemExit) as error:
                verifier.main([*args, "421"])
            self.assertEqual(error.exception.code, 2)
            self.assertIn("1~420분", stderr.getvalue())
            which.assert_not_called()
            self.assertEqual(verifier.main([*args, "420"]), 0)
            watch.assert_called_once()
            store, run, selected_docker, deadline, cancelled = watch.call_args.args
            self.assertEqual((store.path, run, selected_docker, deadline),
                             (self.artifacts.path, 1, docker.return_value, 100 + 25200))
            self.assertFalse(cancelled())

    def test_waiter_persists_actual_verdict_once(self):
        docker = Mock(image=IMAGE)
        docker.verify.return_value = {"check": False}
        verifier.watch(self.artifacts, 1, docker, time.monotonic() + .15, lambda: False)
        docker.verify.assert_called_once()
        with closing(self.artifacts.connect()) as db:
            receipt = db.execute("SELECT * FROM receipts").fetchone()
        self.assertEqual(receipt["artifact"], self.digest)
        self.assertEqual(receipt["origin"], f"docker:{IMAGE}")
        self.assertEqual(receipt["passed"], 0)

    def test_cancellation_during_verification_discards_stale_result(self):
        docker = Mock(image=IMAGE)

        def act(payload, deadline, current):
            self.assertTrue(current())
            with closing(self.artifacts.connect()) as db, db:
                db.execute("UPDATE runs SET stage='cancelled' WHERE id=1")
            self.assertFalse(current())
            return {"independent": True}

        docker.verify.side_effect = act
        verifier.watch(self.artifacts, 1, docker, time.monotonic() + 1, lambda: False)
        with closing(self.artifacts.connect()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM receipts").fetchone()[0], 0)

    def test_superseding_candidate_discards_receipt(self):
        docker = Mock(image=IMAGE)
        files = {"app.py": "print('revision')\n"}

        def act(payload, deadline, current):
            if docker.verify.call_count == 1:
                self.assertTrue(current())
                with closing(self.artifacts.connect()) as db, db:
                    part = self.artifacts.store(db, 1, 1, files)
                    self.artifacts.store(db, 1, 0, files)
                    db.execute("UPDATE tasks SET artifact=? WHERE id=1", (part,))
                self.assertFalse(current())
            return {"independent": True}

        docker.verify.side_effect = act
        verifier.watch(self.artifacts, 1, docker, time.monotonic() + .3, lambda: False)
        self.assertEqual(docker.verify.call_count, 2)
        with closing(self.artifacts.connect()) as db:
            receipts = db.execute("SELECT artifact,passed FROM receipts").fetchall()
        self.assertEqual(len(receipts), 1)
        self.assertNotEqual(receipts[0]["artifact"], self.digest)
        self.assertEqual(receipts[0]["passed"], 1)


if __name__ == "__main__":
    unittest.main()
