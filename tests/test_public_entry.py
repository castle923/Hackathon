"""Loopback integration for the HTTPS public IP entry."""

from contextlib import closing
from datetime import datetime, timezone
import http.client
import json
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import tempfile
import threading
import time
import unittest

from artifacts import Artifacts
from engine import Engine
import ip_share
from server import Hub
from tests.test_ip_transport import LoopbackHTTPS, make_test_certificate, x509


@unittest.skipUnless(os.name == "nt" and x509 is not None, "requires Windows and installed cryptography")
class PublicEntryTest(unittest.TestCase):
    def test_team_work_and_probe_pass_over_tls_with_local_admin_isolated(self):
        try:
            executable = ip_share.caddy_executable()
        except ValueError as error:
            self.skipTest(str(error))

        folder = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="flowroom-public-entry-")))
        db = folder / "room.db"
        storage = folder / "certificates"
        # This public IP is used only as an identity in the loopback test.
        ip, origin = "8.8.8.8", "https://8.8.8.8"
        proof = "1234567890abcdef" * 2
        proof_path = f"/.well-known/flowroom/{proof}"
        leaf, key, context = make_test_certificate(folder, ip)
        hub = Hub(db, origin, 0, Engine(db), Artifacts(db))
        worker = threading.Thread(target=hub.serve_forever, kwargs={"poll_interval": 0.05})
        worker.start()

        def close_hub():
            hub.shutdown()
            hub.server_close()
            worker.join(5)
            self.assertFalse(worker.is_alive())

        self.addCleanup(close_hub)
        with socket.socket() as listener, socket.socket() as admin:
            listener.bind(("127.0.0.1", 0))
            admin.bind(("127.0.0.1", 0))
            port, admin_port = listener.getsockname()[1], admin.getsockname()[1]

        production_config = ip_share.render_tls_entry(ip, port, storage=storage, proof=proof)
        self.assertIn("bind 127.0.0.1", production_config)
        self.assertIn(f"issuer acme {ip_share.ACME}", production_config)
        self.assertIn("profile shortlived", production_config)
        self.assertIn("disable_http_challenge", production_config)
        self.assertIn(f"alt_tlsalpn_port {port}", production_config)
        self.assertNotIn("disable_tlsalpn_challenge", production_config)
        self.assertNotIn("http://8.8.8.8:", production_config)
        caddyfile = folder / "Caddyfile"
        caddyfile.write_text(production_config, encoding="utf-8")
        args = ["--config", caddyfile, "--adapter", "caddyfile"]
        adapted = subprocess.run([executable, "adapt", *args], cwd=folder, capture_output=True, timeout=10)
        self.assertEqual(adapted.returncode, 0, adapted.stderr.decode("utf-8", errors="replace"))

        # Use a scratch CA so this test exercises actual TLS without an ACME network request.
        config, replaced = re.subn(
            r"(?ms)^([ \t]*)tls\s*\{\s*issuer acme [^\n]+\{[^{}]+\}\s*\}",
            lambda match: f'{match[1]}tls "{leaf.as_posix()}" "{key.as_posix()}"',
            production_config,
        )
        self.assertEqual(replaced, 1)
        self.assertNotIn(ip_share.ACME, config)
        self.assertIn(f"reverse_proxy {ip_share.TARGET}", config)
        config = (config.replace("admin off", f"admin 127.0.0.1:{admin_port}", 1)
                  .replace(f"reverse_proxy {ip_share.TARGET}", f"reverse_proxy http://127.0.0.1:{hub.server_port}", 1))
        caddyfile.write_text(config, encoding="utf-8")
        log_path = folder / "caddy.log"
        started = datetime.now(timezone.utc)
        with log_path.open("wb") as log:
            caddy = subprocess.Popen([executable, "run", *args], cwd=folder, stdin=subprocess.DEVNULL,
                                     stdout=log, stderr=log, creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)

        def close_caddy():
            if caddy.poll() is None:
                try:
                    with closing(http.client.HTTPConnection("127.0.0.1", admin_port, timeout=2)) as conn:
                        conn.request("GET", "/config/storage/root")
                        with conn.getresponse() as response:
                            own_storage = response.status == 200 and json.load(response) == storage.as_posix()
                        if own_storage:
                            conn.request("POST", "/stop")
                            with conn.getresponse() as response:
                                response.read()
                            if response.status == 200:
                                caddy.wait(timeout=10)
                except (OSError, http.client.HTTPException, json.JSONDecodeError):
                    pass
                if caddy.poll() is None:
                    caddy.send_signal(signal.CTRL_BREAK_EVENT)
                    caddy.wait(timeout=10)
            print(f"Public entry test Caddy PID {caddy.pid} exited with {caddy.returncode}", flush=True)

        self.addCleanup(close_caddy)
        print(f"Public entry test Caddy PID {caddy.pid} started at {started.isoformat()} "
              f"via {executable}; isolated scratch {folder}", flush=True)

        def request(path, data=None, *, local=False, cookie=None, bearer=None, request_origin=None, host=ip, raw=False):
            if local:
                conn = http.client.HTTPConnection("127.0.0.1", hub.server_port, timeout=2)
                headers = {}
            else:
                conn = LoopbackHTTPS(ip, 443, port, context)
                headers = {"Host": host}
            if data is not None:
                headers["Content-Type"] = "application/json"
                headers["Origin"] = request_origin or (hub.local_origin if local else origin)
            if cookie:
                headers["Cookie"] = cookie
            if bearer:
                headers["Authorization"] = "Bearer " + bearer
                headers.pop("Origin", None)
            with closing(conn):
                conn.request("GET" if data is None else "POST", path,
                             None if data is None else json.dumps(data), headers)
                with conn.getresponse() as response:
                    body = response.read()
                    return response.status, response.headers, body if raw else json.loads(body)

        deadline = time.monotonic() + 8
        while True:
            try:
                status, _, body = request(proof_path, raw=True)
                break
            except (OSError, http.client.HTTPException):
                if caddy.poll() is not None or time.monotonic() >= deadline:
                    self.fail(log_path.read_text(encoding="utf-8", errors="replace"))
                time.sleep(0.05)
        self.assertEqual((status, body), (200, proof.encode("ascii")))
        self.assertEqual(request(proof_path + "0", raw=True)[0], 404)
        status, _, body = request(proof_path, host="unrelated.invalid", raw=True)
        self.assertNotEqual((status, body), (200, proof.encode("ascii")))

        status, headers, _ = request("/api/admin-entry", {"code": hub.auth.admin_code()}, local=True)
        self.assertEqual(status, 200)
        admin_cookie = headers["Set-Cookie"].split(";", 1)[0]
        for path in ("/api/admin-entry", "/api/team-origin", "/api/host-invite"):
            with self.subTest(admin_path=path):
                status, headers, _ = request(path, {}, cookie=admin_cookie, raw=True)
                self.assertEqual(status, 403)
                self.assertIsNone(headers.get("Set-Cookie"))
        self.assertFalse(request("/api/session", cookie=admin_cookie)[2]["authenticated"])

        def join(seat):
            status, _, issued = request("/api/host-invite", {}, local=True, cookie=admin_cookie)
            self.assertEqual(status, 201)
            entry = {"invite": issued["invite"], "name": f"Client {seat}", "seat": seat}
            self.assertEqual(request("/api/join", entry, request_origin=hub.local_origin)[0], 403)
            status, _, registration = request("/api/join", entry)
            self.assertEqual(status, 201)
            self.assertIs(registration.pop("preapproved"), True)
            status, headers, _ = request("/api/exchange", registration)
            self.assertEqual(status, 200)
            self.assertIn("; Secure", headers["Set-Cookie"])
            return headers["Set-Cookie"].split(";", 1)[0]

        first, second = join(1), join(2)
        self.assertNotEqual(first, second)
        self.assertEqual(request("/api/session", cookie=first)[2]["seat"], 1)
        self.assertEqual(request("/api/session", cookie=second)[2]["seat"], 2)
        status, _, run = request("/api/call/start", {"request_id": "public-entry", "topic": "Public entry", "mode": "proposal"},
                                 cookie=first)
        self.assertEqual(status, 200)
        query = {"run_id": run["run_id"]}
        self.assertEqual(request("/api/call/read", query)[0], 401)
        status, _, result = request("/api/call/read", query, cookie=second)
        self.assertEqual((status, result["runs"][0]["topic"]), (200, "Public entry"))

        status, _, role_code = request("/api/bridge-code", {"role": "planner", "provider": "gemini"}, cookie=second)
        self.assertEqual(status, 201)
        status, _, paired = request("/api/bridge-exchange", role_code)
        self.assertEqual(status, 200)
        status, _, job = request("/api/call/runner_next", query, bearer=paired["token"])
        self.assertEqual(status, 200)
        self.assertEqual(job["actor"], {"seat": 2, "role": "planner", "provider": "gemini"})
        self.assertTrue(job["runnable"])


if __name__ == "__main__":
    unittest.main()
