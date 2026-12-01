import json
import os
from pathlib import Path, PureWindowsPath
import unittest
from unittest.mock import patch

import team_network as network


HOST = "room.tail123.ts.net"
OLD_HOST = "previous.tail123.ts.net"


def tailscale_status(host=HOST):
    return {"BackendState": "Running", "Self": {"DNSName": host + "."},
            "CurrentTailnet": {"MagicDNSEnabled": True}, "CertDomains": [host]}


def serve_config(host=HOST):
    return {"TCP": {"443": {"HTTPS": True}},
            "Web": {f"{host}:443": {"Handlers": {"/": {"Proxy": network.TARGET}}}}}


class TeamNetworkTests(unittest.TestCase):
    def test_cli_discovery_uses_install_root_without_path(self):
        with (patch.dict(os.environ, {"ProgramFiles": r"C:\Program Files", "PATH": ""}, clear=True),
              patch.object(network, "Path", PureWindowsPath),
              patch.object(PureWindowsPath, "is_file", return_value=True, create=True)):
            self.assertEqual(network.tailscale_executable(), PureWindowsPath(r"C:\Program Files\Tailscale\tailscale.exe"))

    def test_requires_running_tailnet_and_current_certificate_hostname(self):
        self.assertEqual(network.current_hostname(tailscale_status()), HOST)
        for state in ({"BackendState": "NeedsLogin"},
                      {**tailscale_status(), "CertDomains": [OLD_HOST]},
                      tailscale_status("room.tail123.ts.net.evil")):
            with self.subTest(state=state), self.assertRaises(ValueError):
                network.current_hostname(state)

    def test_route_requires_same_host_https_and_exact_target(self):
        self.assertFalse(network.room_route_exists(None, HOST))
        self.assertFalse(network.room_route_exists(serve_config(OLD_HOST), HOST))
        self.assertTrue(network.room_route_exists(serve_config(), HOST))
        self.assertFalse(network.room_route_exists({"TCP": {"8443": {"HTTPS": True}}}, HOST))

    def test_conflicting_and_public_routes_are_refused(self):
        for config in (
            {**serve_config(), "TCP": {"443": {"HTTP": True}}},
            {**serve_config(), "AllowFunnel": {f"{HOST}:8443": True}},
            {"Foreground": {"active": serve_config()}},
            {"Web": {f"{HOST}:443": {"Handlers": {"/api": {"Text": "foreign"}}}}},
        ):
            with self.subTest(config=config), self.assertRaises(ValueError):
                network.room_route_exists(config, HOST)

    def test_room_listener_distinguishes_db_and_wildcard(self):
        for address, pid, expected in (("127.0.0.1", 55, 55), ("127.0.0.1", 44, 55),
                                       ("0.0.0.0", 55, 55)):
            listing = f"TCP  {address}:8787  0.0.0.0:0  LISTENING  {pid}"
            with (self.subTest(listing=listing), patch.dict(os.environ, {"SystemRoot": r"C:\Windows"}),
                  patch.object(network, "run_command", return_value=listing),
                  patch.object(network, "registered_host_pid", return_value=expected)):
                if address == "127.0.0.1" and pid == expected:
                    self.assertTrue(network.check_room_listener())
                else:
                    with self.assertRaises(ValueError):
                        network.check_room_listener()

    def test_renamed_host_is_verified_before_persisting(self):
        self.check_configure(serve_config(OLD_HOST), serve_config(), running=True,
                             expected=["status", "serve", "serve", "status", "serve", "server.py"])

    def test_new_host_launches_and_rechecks_before_exposing_backend(self):
        self.check_configure(None, serve_config(), running=False,
                             expected=["status", "serve", "desktop_room.py", "status", "serve",
                                       "serve", "status", "serve", "server.py"])

    def test_failed_launch_is_never_exposed(self):
        self.check_configure(None, None, running=False, listen_after_launch=False,
                             expected=["status", "serve", "desktop_room.py"], success=False)

    def test_idempotent_route_reuses_running_host(self):
        self.check_configure(serve_config(), serve_config(), running=True,
                             expected=["status", "serve", "status", "serve", "server.py"])

    def test_unverified_route_is_never_persisted(self):
        self.check_configure(None, None, running=True,
                             expected=["status", "serve", "serve", "status", "serve"], success=False)

    def check_configure(self, initial, confirmed, *, running, expected, success=True, listen_after_launch=True):
        seen = []
        configurations = iter([initial, confirmed] if running else [initial, initial, confirmed])

        def invoke(arguments, _failure, **_options):
            name = Path(arguments[2]).name if arguments[1] == "-B" else arguments[1]
            seen.append(name)
            if name == "status":
                return json.dumps(tailscale_status())
            if arguments[1:3] == ["serve", "status"]:
                return json.dumps(next(configurations))
            if name == "serve":
                self.assertEqual(arguments[2:], ["--bg", "--https=443", "--set-path=/", network.TARGET])
            if name == "server.py":
                self.assertEqual(arguments[3:], ["--db", network.DB_PATH, "team-origin", f"https://{HOST}"])
            return ""

        with (patch.object(network, "tailscale_executable", return_value="tailscale.exe"),
              patch.object(network, "check_room_listener", side_effect=[running, listen_after_launch]),
              patch.object(network, "run_command", side_effect=invoke)):
            if success:
                self.assertEqual(network.configure_team_network(), f"https://{HOST}")
            else:
                with self.assertRaises(ValueError):
                    network.configure_team_network()
        self.assertEqual(seen, expected)


if __name__ == "__main__":
    unittest.main()
