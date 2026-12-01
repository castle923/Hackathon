from contextlib import closing, redirect_stdout
from io import StringIO
from pathlib import Path
import sqlite3
import signal
import ssl
import subprocess
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import Mock, patch

import ip_share
import public_relay as relay
from server import ensure_room_settings, save_team_origin


IP = "8.8.8.8"
ORIGIN = f"https://{IP}"
PREVIOUS = "https://previous.example.org"
PROOF = "ab" * 16


class PublicRelayTests(unittest.TestCase):
    def setUp(self):
        self.workspace = Path(self.enterContext(TemporaryDirectory()))
        self.db_path = self.workspace / "room.sqlite3"
        with closing(sqlite3.connect(self.db_path)) as db:
            ensure_room_settings(db)
        self.enterContext(patch.object(relay, "DB_PATH", self.db_path))
        self.enterContext(patch.object(ip_share, "DB_PATH", self.db_path))
        self.enterContext(patch.object(ip_share, "certificate_storage", return_value=self.workspace / "certificates"))

    def test_validated_inputs_limit_ssh_to_one_preauthorized_forward(self):
        for account in ("", "--option", "user@host", "user name", "user\nProxyCommand", "a" * 33):
            with self.subTest(account=account), self.assertRaises(ValueError):
                relay.ssh_command("ssh", IP, account, 22)
        for port in ("0", "65536", "２２", "-22", "22\n123"):
            with self.subTest(port=port), self.assertRaises(ValueError):
                relay.ssh_command("ssh", IP, "flowroom-relay", port)
        for ip in ("127.0.0.1", "192.168.1.1", "100.64.5.4", "example.org", "::1"):
            with self.subTest(ip=ip), self.assertRaises(ValueError):
                relay.ssh_command("ssh", ip, "flowroom-relay", 22)

        args = relay.ssh_command("ssh", IP, "flowroom-relay", 2222)
        self.assertEqual(args[args.index("-R") + 1], "127.0.0.1:17443:127.0.0.1:24443")
        self.assertEqual(args.count("-R"), 1)
        self.assertEqual(args[args.index("-F") + 1], "none")
        self.assertEqual(args[-7:], ["-p", "2222", "-l", "flowroom-relay", "-R",
                                     "127.0.0.1:17443:127.0.0.1:24443", IP])
        for option in ("-N", "-T", "-a", "-x", "BatchMode=yes", "StrictHostKeyChecking=yes",
                       "ExitOnForwardFailure=yes", "UpdateHostKeys=no"):
            self.assertIn(option, args)
        for option in ("-A", "-D", "-L", "-W", "-J"):
            self.assertNotIn(option, args)

    def test_prompt_retries_invalid_values_and_defaults_ssh_port(self):
        with (patch("builtins.input", side_effect=["100.64.1.2", IP, "-x", "flowroom-relay", ""]),
              redirect_stdout(StringIO())):
            self.assertEqual(relay.prompt_settings(), (IP, "flowroom-relay", 22))

    def test_stop_signals_only_the_running_ssh_child(self):
        child = Mock(**{"poll.return_value": None})
        relay.stop_ssh(child)
        child.send_signal.assert_called_once_with(signal.CTRL_BREAK_EVENT)
        child.wait.assert_called_once_with(timeout=12)

        child.reset_mock()
        child.poll.return_value = 0
        relay.stop_ssh(child)
        child.send_signal.assert_not_called()
        child.wait.assert_not_called()

    def test_one_owned_loopback_listener_is_required(self):
        caddy = Mock(pid=12, **{"poll.return_value": None})
        lines = ("TCP 0.0.0.0:24443 0.0.0.0:0 LISTENING 12",
                 "TCP 127.0.0.1:24443 0.0.0.0:0 LISTENING 99",
                 "TCP 127.0.0.1:24443 127.0.0.1:55000 ESTABLISHED 12",
                 "TCP 127.0.0.1:24443 0.0.0.0:0 LISTENING 12")
        with patch.object(relay, "run_command", side_effect=lines):
            self.assertFalse(relay.owns_relay_port(caddy))
            self.assertFalse(relay.owns_relay_port(caddy))
            self.assertFalse(relay.owns_relay_port(caddy))
            self.assertTrue(relay.owns_relay_port(caddy))

    def test_public_proof_requires_default_tls_and_exact_body(self):
        tunnel = Mock(**{"poll.return_value": None})
        caddy = Mock(**{"poll.return_value": None})
        client = Mock()
        stopping = Mock(**{"is_set.return_value": False})
        response = client.getresponse.return_value
        response.status = 200
        response.read.side_effect = [PROOF.encode() + b"!", PROOF.encode()]
        with (patch.object(relay, "HTTPSConnection", return_value=client) as https,
              patch.object(relay, "owns_relay_port", return_value=True) as owns):
            relay.wait_for_public_proof(tunnel, caddy, IP, PROOF, stopping)
        self.assertEqual(https.call_count, 2)
        self.assertEqual(https.call_args.args, (IP, 443))
        tls = https.call_args.kwargs["context"]
        self.assertTrue(tls.check_hostname)
        self.assertEqual(tls.verify_mode, ssl.CERT_REQUIRED)
        client.request.assert_called_with("GET", f"/.well-known/flowroom/{PROOF}")
        response.read.assert_called_with(33)
        owns.assert_called_once_with(caddy)

    def test_tunnel_exit_or_foreign_port_never_passes_public_proof(self):
        tunnel = Mock()
        caddy = Mock(**{"poll.return_value": None})
        stopping = Event()
        with patch.object(relay, "HTTPSConnection") as https:
            tunnel.poll.return_value = 255
            with self.assertRaisesRegex(ValueError, "SSH"):
                relay.wait_for_public_proof(tunnel, caddy, IP, PROOF, stopping)
            https.assert_not_called()

            tunnel.poll.return_value = None
            response = https.return_value.getresponse.return_value
            response.status = 200
            response.read.return_value = PROOF.encode()
            with patch.object(relay, "owns_relay_port", return_value=False), self.assertRaisesRegex(ValueError, "로컬 포트"):
                relay.wait_for_public_proof(tunnel, caddy, IP, PROOF, stopping)

    def test_active_public_backend_requires_anonymous_status_on_verified_tls(self):
        client = Mock()
        response = client.getresponse.return_value
        response.read.return_value = b'{"authenticated":false}'
        response.status = 302
        with patch.object(relay, "HTTPSConnection", return_value=client) as https:
            with self.assertRaisesRegex(ValueError, "입장 API"):
                relay.check_public_backend(IP)
            response.status = 200
            relay.check_public_backend(IP)
        self.assertEqual(https.call_args.args, (IP, 443))
        self.assertEqual(https.call_args.kwargs["context"].verify_mode, ssl.CERT_REQUIRED)
        client.request.assert_called_with("GET", "/api/session")
        self.assertEqual(client.close.call_count, 2)

    def test_restore_matches_origin_and_revision(self):
        before = ip_share.get_saved_origin()
        installed = ip_share.register_origin(ORIGIN, before)
        self.assertEqual(installed, (ORIGIN, 1))
        relay.restore_origin(installed, before[0])
        self.assertEqual(ip_share.get_saved_origin(), (None, 2))
        installed = ip_share.register_origin(ORIGIN, ip_share.get_saved_origin())
        with closing(sqlite3.connect(self.db_path)) as db, db:
            save_team_origin(db, ORIGIN)
        relay.restore_origin(installed, PREVIOUS)
        self.assertEqual(ip_share.get_saved_origin(), (ORIGIN, 4))

    def test_refusing_launch_does_not_start_children(self):
        with (patch.object(relay, "prompt_settings", return_value=(IP, "flowroom-relay", 22)),
              patch("builtins.input", return_value="NO"), redirect_stdout(StringIO()),
              patch.object(relay, "check_backend") as backend, patch.object(relay, "launch_child") as launch):
            relay.share_relay()
        backend.assert_not_called()
        launch.assert_not_called()
        self.assertEqual(ip_share.get_saved_origin(), (None, 0))

    def test_failed_proof_or_failed_backend_never_prints_or_records_an_origin(self):
        for failure in ("proof", "backend"):
            with self.subTest(failure=failure):
                self.run_launch(failure=failure)
                self.assertEqual(ip_share.get_saved_origin(), (None, 0))

    def test_verified_launch_publishes_then_restores_the_previous_origin(self):
        ip_share.register_origin(PREVIOUS, ip_share.get_saved_origin())
        self.run_launch()
        self.assertEqual(ip_share.get_saved_origin(), (PREVIOUS, 3))

    def test_failed_public_backend_restores_prior_origin_without_publication(self):
        ip_share.register_origin(PREVIOUS, ip_share.get_saved_origin())
        self.run_launch(failure="public backend")
        self.assertEqual(ip_share.get_saved_origin(), (PREVIOUS, 3))

    def test_concurrent_update_during_public_backend_probe_is_preserved(self):
        self.run_launch(failure="concurrent")
        self.assertEqual(ip_share.get_saved_origin(), (PREVIOUS, 2))

    def test_caddy_spawn_failure_still_cleans_up_own_ssh(self):
        self.run_launch(failure="caddy")
        self.assertEqual(ip_share.get_saved_origin(), (None, 0))

    def run_launch(self, *, failure=None):
        initial = ip_share.get_saved_origin()
        confirm = "REPLACE" if initial[0] else "PUBLIC"
        output = StringIO()
        tunnel = Mock(pid=123, **{"poll.return_value": None})
        proxy = Mock(pid=456, **{"poll.return_value": None})
        stopping = None

        def prove(_, __, ip, proof, event):
            nonlocal stopping
            stopping = event
            self.assertEqual(ip, IP)
            self.assertRegex(proof, r"^[0-9a-f]{32}$")
            self.assertEqual(ip_share.get_saved_origin(), initial)
            self.assertNotIn(ORIGIN, output.getvalue())
            if failure == "proof":
                raise ValueError("proof failed")

        def runtime_backend():
            self.assertEqual(ip_share.get_saved_origin(), (ORIGIN, initial[1] + 1))
            self.assertIn(ORIGIN, output.getvalue())
            stopping.set()
            return True

        def public_backend(ip):
            self.assertEqual(ip, IP)
            self.assertEqual(ip_share.get_saved_origin(), (ORIGIN, initial[1] + 1))
            self.assertNotIn(ORIGIN, output.getvalue())
            if failure == "public backend":
                raise ValueError("public backend failed")
            if failure == "concurrent":
                ip_share.register_origin(PREVIOUS, (ORIGIN, initial[1] + 1))

        spawn = [tunnel, OSError("caddy failed") if failure == "caddy" else proxy]
        with (patch.object(relay, "prompt_settings", return_value=(IP, "flowroom-relay", 22)),
              patch("builtins.input", return_value=confirm), redirect_stdout(output),
              patch.object(relay, "check_backend", side_effect=[None, ValueError("backend failed") if failure == "backend" else None]),
              patch.object(relay, "check_public_backend", side_effect=public_backend),
              patch.object(relay, "check_relay_port"), patch.object(relay, "check_room_listener", side_effect=runtime_backend),
              patch.object(relay, "caddy_executable", return_value=Path("caddy.exe")),
              patch.object(relay, "ssh_executable", return_value=Path("ssh.exe")),
              patch.object(relay, "run_command"), patch.object(relay, "wait_for_public_proof", side_effect=prove),
              patch.object(relay.subprocess, "Popen", side_effect=spawn) as popen,
              patch.object(relay, "stop_caddy") as stop_proxy, patch.object(relay, "stop_ssh") as stop_tunnel):
            if failure:
                message = "팀 주소가 변경되었습니다" if failure == "concurrent" else f"{failure} failed"
                with self.assertRaisesRegex((ValueError, OSError), message):
                    relay.share_relay()
                self.assertNotIn(ORIGIN, output.getvalue())
            else:
                relay.share_relay()
            stop_tunnel.assert_called_once_with(tunnel)
            if failure == "caddy":
                stop_proxy.assert_not_called()
            else:
                stop_proxy.assert_called_once_with(proxy)
            self.assertEqual(popen.call_args_list[0].kwargs["creationflags"], subprocess.CREATE_NEW_PROCESS_GROUP)
        self.assertEqual(list(self.workspace.glob("public-relay-*")), [])


if __name__ == "__main__":
    unittest.main()
