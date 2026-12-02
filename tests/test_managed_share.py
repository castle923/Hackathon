from contextlib import closing, contextmanager, redirect_stdout
from io import BytesIO, StringIO
import json
from pathlib import Path
from queue import SimpleQueue
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import ip_share
import managed_share as share
import public_relay
from server import ensure_room_settings, save_team_origin


ORIGIN = "https://flowroom-example.ngrok-free.dev"
OTHER = "https://other-team.ngrok-free.app"
UPSTREAM = "http://127.0.0.1:15300"
PROOF = "af" * 16
EXE = Path("C:/Local/Flowroom/bin/ngrok.exe")


class ManagedShareTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(TemporaryDirectory()))
        self.db_path = self.directory / "room.sqlite3"
        self.pin = self.directory / "managed-share.origin"
        with closing(sqlite3.connect(self.db_path)) as db:
            ensure_room_settings(db)
        for module in (ip_share, public_relay, share):
            self.enterContext(patch.object(module, "DB_PATH", self.db_path))

    def test_accepts_only_account_dev_domain(self):
        self.assertEqual(share.managed_origin(ORIGIN + "/"), ORIGIN)
        self.assertEqual(share.managed_origin(OTHER), OTHER)
        for wrong in (None, "", ORIGIN + ":443", ORIGIN + "/login", ORIGIN + "?test",
                      "https://ngrok-free.dev", "https://a.b.ngrok-free.dev", "https://-a.ngrok-free.dev",
                      "https://example.com", ORIGIN.replace("https", "http"), ORIGIN + "@example.com"):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                share.managed_origin(wrong)

    def test_agent_command_targets_ephemeral_room_and_pins_restarts(self):
        paths = ("base.yml", "overlay.yml")
        args = share.ngrok_command(EXE, UPSTREAM, None, paths)
        self.assertEqual(args[:3], [EXE, "http", UPSTREAM])
        self.assertIn("--inspect=false", args)
        self.assertIn("--log=stdout", args)
        self.assertIn("--log-format=json", args)
        self.assertNotIn(f"--url={ORIGIN}", args)
        self.assertEqual(args[-2:], ["--config=base.yml", "--config=overlay.yml"])
        self.assertEqual(share.ngrok_command(EXE, UPSTREAM, ORIGIN, paths), args + [f"--url={ORIGIN}"])

    def test_only_this_process_upstream_event_supplies_domain(self):
        records = [
            {"msg": "diagnostic", "addr": UPSTREAM, "url": OTHER},
            {"msg": "started tunnel", "addr": "http://127.0.0.1:8787", "url": OTHER},
            {"msg": "started tunnel", "addr": UPSTREAM + "/", "url": ORIGIN + "/"},
            {"msg": "started tunnel", "addr": UPSTREAM, "url": OTHER},
        ]
        pipe = BytesIO(b"unstructured message\n" + b"\n".join(json.dumps(item).encode() for item in records))
        events = SimpleQueue()
        share.read_agent_events(pipe, events, UPSTREAM)
        self.assertEqual(events.get_nowait(), ORIGIN)
        self.assertIsNone(events.get_nowait())
        self.assertTrue(events.empty())

    def test_url_object_address_from_newer_ngrok_is_accepted(self):
        records = [
            {"msg": "started tunnel", "addr": {"Scheme": "http", "Host": "127.0.0.1:8787", "Path": ""}, "url": OTHER},
            {"msg": "started tunnel", "addr": {"Scheme": "http", "Host": UPSTREAM.split("//")[1], "Path": ""}, "url": ORIGIN},
        ]
        pipe = BytesIO(b"\n".join(json.dumps(item).encode() for item in records))
        events = SimpleQueue()
        share.read_agent_events(pipe, events, UPSTREAM)
        self.assertEqual(events.get_nowait(), ORIGIN)
        self.assertIsNone(events.get_nowait())

    def test_random_ip_address_is_not_a_fixed_domain(self):
        self.assertTrue(share.EPHEMERAL.fullmatch("https://a955-210-183-38-213.ngrok-free.app"))
        self.assertIsNone(share.EPHEMERAL.fullmatch(ORIGIN))

    def test_launcher_mode_replaces_saved_address_without_asking(self):
        with TemporaryDirectory() as folder,              patch.object(share, 'DB_PATH', Path(folder) / 'room.sqlite3'),              patch.object(share, 'ngrok_executable', return_value='ngrok.exe'),              patch.object(share, 'get_saved_origin', return_value=('https://203.0.113.5', None)),              patch.object(share, 'check_room_listener', return_value=False),              patch('builtins.input', side_effect=AssertionError('asked')), redirect_stdout(StringIO()):
            with self.assertRaisesRegex(ValueError, '로컬 서버'):
                share.share_managed(replace=True)
            with self.assertRaisesRegex(AssertionError, 'asked'):
                share.share_managed()

    def test_auth_error_classification_drops_raw_error_and_credential(self):
        events = SimpleQueue()
        share.read_agent_events(BytesIO(b'{"err":"fixture token: fake-secret ERR_NGROK_4018"}\n'), events, UPSTREAM)
        error = events.get_nowait()
        self.assertIsInstance(error, share.LoginRequired)
        self.assertIn("ngrok-host-login.cmd", str(error))
        self.assertNotIn("fake-secret", str(error))

    def test_host_credential_is_passed_only_in_child_environment(self):
        child = Mock(pid=123, stdout=BytesIO(b""), **{"poll.return_value": 0})
        args = share.ngrok_command(EXE, UPSTREAM, None, ("overlay.yml",))
        output = StringIO()

        def spawned(argv, *, env, **_):
            self.assertEqual(argv, args)
            self.assertNotIn("test-only-token", repr(argv))
            self.assertEqual(env["NGROK_AUTHTOKEN"], "test-only-token")
            self.assertNotEqual(share.os.environ.get("NGROK_AUTHTOKEN"), "test-only-token")
            return child

        with (redirect_stdout(output), patch.object(share.subprocess, "Popen", side_effect=spawned),
              share.running_agent(args, UPSTREAM, "test-only-token") as (actual, events)):
            self.assertIs(actual, child)
            self.assertIsNone(events.get(timeout=3))
        self.assertTrue(child.stdout.closed)
        self.assertNotIn("test-only-token", output.getvalue())

    def test_refuses_admin_port_even_when_a_loopback_url_is_supplied(self):
        ingress = Mock(url="http://127.0.0.1:08787", proof=PROOF)
        with (patch.object(share, "ManagedIngress", return_value=closing(ingress)),
              patch.object(share, "running_agent") as run,
              self.assertRaisesRegex(ValueError, "팀원 전용 로컬 주소")):
            share.run_share(EXE, ("overlay.yml",), None, self.pin, (None, 0), None)
        run.assert_not_called()

    def test_stopped_agent_or_changed_pin_fails_discovery(self):
        for exit_code, expected in ((None, "고정 주소와 다릅니다"), (0, "연결이 종료됐습니다")):
            child = Mock(**{"poll.return_value": exit_code})
            stopping = Mock(**{"is_set.return_value": False})
            events = SimpleQueue()
            events.put(OTHER)
            with self.assertRaisesRegex(ValueError, expected):
                share.await_domain(child, events, stopping, ORIGIN)

    def test_public_proof_and_anonymous_session_use_tls_and_skip_warning_header(self):
        child = Mock(**{"poll.return_value": None})
        stopping = Mock(**{"is_set.return_value": False})
        client = Mock()
        response = client.getresponse.return_value
        response.status = 200
        response.read.side_effect = [PROOF.encode() + b"!", PROOF.encode(), b'{"authenticated":false}']
        with patch.object(share, "HTTPSConnection", return_value=client) as https:
            share.wait_for_public_session(child, stopping, ORIGIN, PROOF)
        self.assertEqual(https.call_count, 3)
        self.assertEqual(https.call_args.args, (ORIGIN.removeprefix("https://"),))
        self.assertTrue(https.call_args.kwargs["context"].check_hostname)
        self.assertEqual(client.request.call_count, 3)
        client.request.assert_any_call("GET", f"/.well-known/flowroom/{PROOF}", headers=share.PROBE_HEADERS)
        client.request.assert_called_with("GET", "/api/session", headers=share.PROBE_HEADERS)
        self.assertEqual(client.close.call_count, 3)

    def test_probe_failure_leaves_origin_and_pin_untouched(self):
        self.run_lifecycle(failure="probe")
        self.assertFalse(self.pin.exists())
        self.assertEqual(share.get_saved_origin(), (None, 0))

    def test_concurrent_origin_update_does_not_publish_or_pin(self):
        self.run_lifecycle(failure="concurrent")
        self.assertFalse(self.pin.exists())
        self.assertEqual(share.get_saved_origin(), (OTHER, 1))

    def test_publishes_once_and_restores_previous_origin_on_exit(self):
        share.register_origin(OTHER, (None, 0))
        self.run_lifecycle()
        self.assertEqual(self.pin.read_text(encoding="utf-8"), ORIGIN + "\n")
        self.assertEqual(share.get_saved_origin(), (OTHER, 3))
        self.run_lifecycle(pinned=ORIGIN)
        self.assertEqual(self.pin.read_text(encoding="utf-8"), ORIGIN + "\n")
        self.assertEqual(share.get_saved_origin(), (OTHER, 5))

    def test_pin_failure_rolls_back_team_origin(self):
        with patch.object(share, "write_file", side_effect=OSError("fixture pin")):
            self.run_lifecycle(failure="pin")
        self.assertFalse(self.pin.exists())
        self.assertEqual(share.get_saved_origin(), (None, 2))

    def test_login_retry_passes_host_credential_to_launcher_and_removes_overlay(self):
        standard = self.directory / "ngrok" / "ngrok.yml"
        standard.parent.mkdir()
        standard.write_text("fixture standard ngrok configuration", encoding="utf-8")

        def assert_private_config(*args):
            base, overlay = args[1]
            self.assertEqual(base, standard)
            self.assertEqual(overlay.read_text(encoding="utf-8"), share.AGENT_CONFIG)
            self.assertNotIn("test-only-token", overlay.read_text(encoding="utf-8"))
            if args[-1] is None:
                raise share.LoginRequired("fixture auth")

        with (patch.dict(share.os.environ, {"LOCALAPPDATA": str(self.directory), "NGROK_AUTHTOKEN": ""}),
              patch.object(share, "ngrok_executable", return_value=EXE),
              patch("builtins.input", return_value="PUBLIC"), redirect_stdout(StringIO()),
              patch.object(share, "check_room_listener", return_value=True),
              patch.object(share.sys.stdin, "isatty", return_value=True),
              patch.object(share, "prompt_login", return_value=True),
              patch.object(share, "stored_authtoken", side_effect=[None, "test-only-token"]),
              patch.object(share, "run_share", side_effect=assert_private_config) as run):
            share.share_managed()
        self.assertIsNone(run.call_args_list[0].args[-1])
        self.assertEqual(run.call_args_list[1].args[-1], "test-only-token")
        self.assertEqual(list(self.directory.glob("managed-share-*")), [])
        self.assertEqual(standard.read_text(encoding="utf-8"), "fixture standard ngrok configuration")

    def test_first_launch_prompts_for_login_and_continues_without_confirmation(self):
        with (patch.dict(share.os.environ, {"LOCALAPPDATA": str(self.directory), "NGROK_AUTHTOKEN": ""}),
              patch.object(share, "ngrok_executable", return_value=EXE), redirect_stdout(StringIO()),
              patch.object(share, "check_room_listener", return_value=True),
              patch("builtins.input") as confirm, patch.object(share.sys.stdin, "isatty", return_value=True),
              patch.object(share, "prompt_login", return_value=True) as login,
              patch.object(share, "stored_authtoken", side_effect=[None, "test-only-token"]),
              patch.object(share, "run_share") as run):
            share.share_managed()
        confirm.assert_not_called()
        login.assert_called_once()
        self.assertEqual(run.call_args.args[-1], "test-only-token")
        self.assertEqual(list(self.directory.glob("managed-share-*")), [])

    def run_lifecycle(self, *, pinned=None, failure=None):
        output = StringIO()
        child = Mock(**{"poll.return_value": None})
        previous = share.get_saved_origin()
        ingress = Mock(url=UPSTREAM, proof=PROOF)
        stopping = Mock(**{"is_set.return_value": False, "wait.return_value": True})
        shutdown = []

        @contextmanager
        def run_agent(args, upstream, token):
            self.assertEqual(upstream, UPSTREAM)
            self.assertIsNone(token)
            self.assertEqual(f"--url={ORIGIN}" in args, bool(pinned))
            try:
                yield child, SimpleQueue()
            finally:
                shutdown.append("agent")

        @contextmanager
        def start_ingress(db):
            self.assertEqual(self.db_path, db)
            try:
                yield ingress
            finally:
                shutdown.append("ingress")

        def verify(_, __, origin, proof):
            ingress.set_origin.assert_called_once_with(ORIGIN)
            self.assertEqual((origin, proof), (ORIGIN, PROOF))
            self.assertEqual(share.get_saved_origin(), previous)
            self.assertNotIn(ORIGIN, output.getvalue())
            if failure == "probe":
                raise ValueError("fixture probe")
            if failure == "concurrent":
                with closing(sqlite3.connect(self.db_path)) as db, db:
                    save_team_origin(db, OTHER)

        with (redirect_stdout(output), patch.object(share, "ManagedIngress", side_effect=start_ingress),
              patch.object(share, "running_agent", side_effect=run_agent),
              patch.object(share, "await_domain", return_value=ORIGIN),
              patch.object(share, "wait_for_public_session", side_effect=verify),
              patch.object(share, "Event", return_value=stopping)):
            if failure:
                message = "변경되었습니다" if failure == "concurrent" else f"fixture {failure}"
                with self.assertRaisesRegex((OSError, ValueError), message):
                    share.run_share(EXE, ("overlay.yml",), pinned, self.pin, previous, None)
                self.assertNotIn(ORIGIN, output.getvalue())
            else:
                share.run_share(EXE, ("overlay.yml",), pinned, self.pin, previous, None)
                self.assertIn(ORIGIN, output.getvalue())
        self.assertEqual(shutdown, ["agent", "ingress"])


if __name__ == "__main__":
    unittest.main()
