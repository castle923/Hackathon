from contextlib import closing, redirect_stdout
from io import StringIO
from pathlib import Path
import sqlite3
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import ip_share as share
from server import ensure_room_settings, read_team_origin, save_team_origin


IP = "8.8.8.8"
ORIGIN = f"https://{IP}:8443"
OTHER = "https://previous.example.org"


class IpShareTests(unittest.TestCase):
    def setUp(self):
        self.workspace = Path(self.enterContext(TemporaryDirectory()))
        self.db_path = self.workspace / "room.sqlite3"
        self.settings = self.workspace / "ip-share.json"
        self.caddyfile = self.workspace / "ip-share.Caddyfile"
        with closing(sqlite3.connect(self.db_path)) as db:
            ensure_room_settings(db)
        self.enterContext(patch.multiple(share, DB_PATH=self.db_path, SETTINGS=self.settings, CADDYFILE=self.caddyfile))
        self.enterContext(patch.object(share, "certificate_storage", return_value=self.workspace / "certificates"))

    def test_only_public_ipv4_and_acceptable_ports_are_used_in_config(self):
        for address in ("127.0.0.1", "192.168.1.2", "100.64.12.20", "203.0.113.10", "224.0.0.3",
                        "::1", "https://8.8.8.8", "8.8.8.8\nreverse_proxy unsafe"):
            with self.subTest(address=address), self.assertRaises(ValueError):
                share.public_ipv4(address)
        for port in ("", "0", "65536", "４４３", "80", "443\n123"):
            with self.subTest(port=port), self.assertRaises(ValueError):
                share.https_port(port)
        self.assertEqual(share.public_origin(IP, 443), f"https://{IP}")
        self.assertEqual(share.https_port(share.PORT), share.PORT)
        with self.assertRaises(ValueError):
            share.https_port(share.PORT, local=True)
        config = share.render_caddyfile(IP, 8443, 9443)
        for option in (f"https://{IP}:9443", f"default_sni {IP}", "admin off", "profile shortlived",
                       "disable_tlsalpn_challenge", f"reverse_proxy {share.TARGET}", share.ACME):
            self.assertIn(option, config)
        self.assertNotIn("on_demand", config)

    def test_bare_ip_redirect_uses_public_origin_and_only_allows_navigation(self):
        for external, location in ((443, f"https://{IP}"), (8443, ORIGIN)):
            with self.subTest(port=external):
                config = share.render_caddyfile(IP, external, 9443)
                http_site = config.split(f"http://{IP}:80 {{", 1)[1].split(f"https://{IP}:9443 {{", 1)[0]
                self.assertIn(f"redir @navigation {location}{{uri}} 308", http_site)
                self.assertIn("@navigation method GET HEAD", http_site)
                self.assertIn('header @unsupported Allow "GET, HEAD"', http_site)
                self.assertIn("respond 405", http_site)
                self.assertNotIn("reverse_proxy", http_site)

    def test_settings_resume_previous_public_and_local_ports(self):
        share.write_file(self.settings, '{"ip":"8.8.8.8","public_port":8443,"local_port":9443}')
        with patch("builtins.input", return_value=""):
            self.assertEqual(share.prompt_settings(), (IP, 8443, 9443))

    def test_retries_invalid_user_input_and_recovers_broken_settings(self):
        self.settings.write_text("{broken", encoding="utf-8")
        with patch("builtins.input", side_effect=["192.168.1.1", IP, "", ""]), redirect_stdout(StringIO()):
            self.assertEqual(share.prompt_settings(), (IP, 443, 443))

    def test_port_validation_checks_owned_ipv4_or_ipv6_listener(self):
        for line in ("TCP 0.0.0.0:9443 0.0.0.0:0 LISTENING 33", "TCP [::]:9443 [::]:0 LISTENING 33"):
            with (self.subTest(line=line), patch.dict("os.environ", {"SystemRoot": "C:/Windows"}),
                  patch.object(share, "run_command", return_value=line)):
                self.assertTrue(share.caddy_owns_port(33, 9443))
                self.assertFalse(share.caddy_owns_port(34, 9443))

    def test_concurrent_db_change_is_preserved(self):
        previous = share.get_saved_origin()
        with closing(sqlite3.connect(self.db_path)) as db, db:
            save_team_origin(db, OTHER)
        with self.assertRaisesRegex(ValueError, "변경되었습니다"):
            share.register_origin(ORIGIN, previous)
        self.assertEqual(share.get_saved_origin(), (OTHER, 1))

    def test_declining_exposure_performs_no_network_or_config_writes(self):
        with (patch.object(share, "caddy_executable", return_value=Path("caddy.exe")),
              patch.object(share, "prompt_settings", return_value=(IP, 8443, 9443)),
              patch("builtins.input", return_value=""), redirect_stdout(StringIO()),
              patch.object(share, "check_available_ports") as port_check):
            share.share_ip()
        port_check.assert_not_called()
        self.assertFalse(self.caddyfile.exists())
        self.assertEqual(share.get_saved_origin(), (None, 0))

    def test_installed_origin_is_saved_only_after_trusted_certificate_check(self):
        self.run_share(trusted=True)
        self.assertEqual(share.get_saved_origin(), (ORIGIN, 1))
        self.assertIn('"local_port": 9443', self.settings.read_text(encoding="utf-8"))

    def test_trust_failure_stops_proxy_and_leaves_existing_origin(self):
        with closing(sqlite3.connect(self.db_path)) as db, db:
            save_team_origin(db, OTHER)
        with self.assertRaisesRegex(ValueError, "fixture trust failure"):
            self.run_share(trusted=False, confirm="REPLACE")
        with closing(sqlite3.connect(self.db_path)) as db:
            self.assertEqual(read_team_origin(db), (OTHER, 1))

    def test_lost_backend_triggers_foreground_cleanup(self):
        child = Mock()
        child.wait.side_effect = subprocess.TimeoutExpired("caddy", 5)
        with patch.object(share, "check_room_listener", return_value=False), self.assertRaisesRegex(ValueError, "중지합니다"):
            share.wait_while_shared(child)

    def run_share(self, *, trusted, confirm="PUBLIC"):
        saved_before_start = share.get_saved_origin()
        child = Mock()
        child.wait.return_value = 0

        def trust(proxy, ip, port):
            self.assertEqual((proxy, ip, port), (child, IP, 9443))
            self.assertEqual(share.get_saved_origin(), saved_before_start)
            if not trusted:
                raise ValueError("fixture trust failure")

        with (patch.object(share, "caddy_executable", return_value=Path("caddy.exe")),
              patch.object(share, "prompt_settings", return_value=(IP, 8443, 9443)),
              patch("builtins.input", return_value=confirm), redirect_stdout(StringIO()),
              patch.object(share, "check_available_ports"),
              patch.object(share, "check_room_listener", return_value=True),
              patch.object(share, "run_command") as validate,
              patch.object(share.subprocess, "Popen", return_value=child) as popen,
              patch.object(share, "wait_for_certificate", side_effect=trust),
              patch.object(share, "stop_caddy") as stop):
            try:
                share.share_ip()
            finally:
                validate.assert_called_once()
                self.assertEqual(validate.call_args.args[0][1], "validate")
                self.assertEqual(popen.call_args.args[0][1], "run")
                stop.assert_called_once_with(child)


if __name__ == "__main__":
    unittest.main()
