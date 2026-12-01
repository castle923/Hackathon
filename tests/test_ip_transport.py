"""Optional loopback integration test for the Windows Caddy transport."""

import http.client
import ipaddress
import json
import os
import signal
import socket
import ssl
import subprocess
import tempfile
import threading
import time
import unittest
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

from artifacts import Artifacts
from engine import Engine
from ip_share import ACME, TARGET, caddy_executable, public_origin, render_caddyfile
from server import Hub

try:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
except ImportError:
    x509 = None


def make_test_certificate(folder, ip):
    now = datetime.now(timezone.utc)
    root_key = ec.generate_private_key(ec.SECP256R1())
    server_key = ec.generate_private_key(ec.SECP256R1())
    root_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Flowroom integration test CA")])

    def certificate(subject, key):
        return (x509.CertificateBuilder().subject_name(subject).issuer_name(root_name)
                .public_key(key.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(hours=1)))

    root = (certificate(root_name, root_key).add_extension(x509.BasicConstraints(ca=True, path_length=0), True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(root_key.public_key()), False)
            .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), True))
    leaf = (certificate(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, ip)]), server_key)
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address(ip))]), False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(root_key.public_key()), False))
    root_pem, leaf_pem, key_pem = (folder / name for name in ("ca.pem", "server.pem", "server-key.pem"))
    root_pem.write_bytes(root.sign(root_key, hashes.SHA256()).public_bytes(serialization.Encoding.PEM))
    leaf_pem.write_bytes(leaf.sign(root_key, hashes.SHA256()).public_bytes(serialization.Encoding.PEM))
    key_pem.write_bytes(server_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                serialization.NoEncryption()))
    return leaf_pem, key_pem, ssl.create_default_context(cafile=str(root_pem))


class LoopbackHTTPS(http.client.HTTPSConnection):
    def __init__(self, ip, advertised_port, local_port, context, source="127.0.0.1"):
        super().__init__(ip, advertised_port, timeout=2, context=context, source_address=(source, 0))
        self.local_port = local_port

    def connect(self):
        with closing(socket.create_connection(("127.0.0.1", self.local_port), self.timeout,
                                              self.source_address)) as transport:
            # Python verifies an IP SAN and omits SNI when server_hostname is an IP literal.
            self.sock = self._context.wrap_socket(transport, server_hostname=self.host)


@unittest.skipUnless(os.name == "nt" and x509 is not None, "requires Windows and installed cryptography")
class IPTransportTest(unittest.TestCase):
    def test_caddy_tls_proxy_preserves_invite_sessions_and_local_admin_boundary(self):
        try:
            executable = caddy_executable()
        except ValueError as error:
            self.skipTest(str(error))

        scratch = tempfile.TemporaryDirectory(prefix="flowroom-ip-transport-")
        self.addCleanup(scratch.cleanup)
        folder = Path(scratch.name)
        db = folder / "room.db"
        # The renderer requires a globally usable numeric address. This value appears only in
        # the HTTP Host, certificate and TLS verifier. Every connection is to loopback.
        ip, advertised_port = "8.8.8.8", 14443
        origin = public_origin(ip, advertised_port)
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
        with socket.socket() as listener, socket.socket() as admin, socket.socket() as plaintext:
            listener.bind(("127.0.0.1", 0))
            admin.bind(("127.0.0.1", 0))
            plaintext.bind(("127.0.0.1", 0))
            port, admin_port = listener.getsockname()[1], admin.getsockname()[1]
            http_port = plaintext.getsockname()[1]
        self.assertNotEqual(advertised_port, port)
        self.assertNotEqual(80, http_port)
        storage = folder / "certificates"
        config = render_caddyfile(ip, advertised_port, port, storage=storage)
        acme = f"tls {{\n\t\tissuer acme {ACME} {{\n\t\t\tprofile shortlived\n\t\t\tdisable_tlsalpn_challenge\n\t\t}}\n\t}}"
        self.assertIn(acme, config, "refresh fixture if the production TLS configuration changes")
        http_site = f"http://{ip}:80 {{"
        self.assertIn(http_site, config, "expected a production HTTP redirect site")
        config = (config.replace(acme, f'tls "{leaf.as_posix()}" "{key.as_posix()}"')
                  .replace("bind 0.0.0.0", "bind 127.0.0.1")
                  .replace(http_site, f"http://{ip}:{http_port} {{")
                  .replace("admin off", f"admin 127.0.0.1:{admin_port}")
                  .replace(f"reverse_proxy {TARGET}", f"reverse_proxy http://127.0.0.1:{hub.server_port}"))
        self.assertNotIn(ACME, config)
        self.assertNotIn("0.0.0.0", config)
        self.assertNotIn(http_site, config)
        caddyfile = folder / "Caddyfile"
        caddyfile.write_text(config, encoding="utf-8")
        log_path = folder / "caddy.log"
        started = datetime.now(timezone.utc)
        with log_path.open("wb") as log:
            caddy = subprocess.Popen([executable, "run", "--config", caddyfile, "--adapter", "caddyfile"],
                                     cwd=folder, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                     creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)

        def close_caddy():
            if caddy.poll() is not None:
                return
            stopped = False
            try:
                with closing(http.client.HTTPConnection("127.0.0.1", admin_port, timeout=2)) as conn:
                    conn.request("GET", "/config/storage/root")
                    with conn.getresponse() as response:
                        own_storage = response.status == 200 and json.loads(response.read()) == storage.as_posix()
                if own_storage:
                    with closing(http.client.HTTPConnection("127.0.0.1", admin_port, timeout=2)) as conn:
                        conn.request("POST", "/stop")
                        with conn.getresponse() as response:
                            response.read()
                            stopped = response.status == 200
            except (OSError, http.client.HTTPException, json.JSONDecodeError):
                pass
            if not stopped and caddy.poll() is None:
                caddy.send_signal(signal.CTRL_BREAK_EVENT)
            caddy.wait(timeout=10)
            print(f"Caddy test child PID {caddy.pid} exited with {caddy.returncode}", flush=True)

        self.addCleanup(close_caddy)
        print(f"Caddy test child PID {caddy.pid} started at {started.isoformat()}", flush=True)

        def request(path, data=None, *, via_proxy=True, cookie=None, source="127.0.0.1", request_origin=None):
            conn = (LoopbackHTTPS(ip, advertised_port, port, context, source) if via_proxy else
                    http.client.HTTPConnection("127.0.0.1", hub.server_port, timeout=2))
            headers = {}
            if data is not None:
                headers = {"Content-Type": "application/json",
                           "Origin": request_origin or (origin if via_proxy else hub.local_origin)}
            if cookie:
                headers["Cookie"] = cookie
            with closing(conn):
                conn.request("GET" if data is None else "POST", path,
                             None if data is None else json.dumps(data), headers)
                with conn.getresponse() as reply:
                    return reply.status, reply.headers, json.loads(reply.read())

        deadline = time.monotonic() + 8
        while True:
            try:
                anonymous = request("/api/session")
                break
            except (OSError, http.client.HTTPException):
                if caddy.poll() is not None or time.monotonic() >= deadline:
                    self.fail(log_path.read_text(encoding="utf-8", errors="replace"))
                time.sleep(0.05)
        self.assertEqual((anonymous[0], anonymous[2]), (200, {"authenticated": False}))

        status, headers, _ = request("/api/admin-entry", {"code": hub.auth.admin_code()}, via_proxy=False)
        self.assertEqual(status, 200)
        admin_cookie = headers["Set-Cookie"].split(";", 1)[0]
        for path in ("/api/admin-entry", "/api/team-origin", "/api/host-invite"):
            status, _, result = request(path, {}, cookie=admin_cookie)
            self.assertEqual((status, result), (403, {"error": "local_admin_only"}))
        self.assertFalse(request("/api/session", cookie=admin_cookie)[2]["authenticated"])

        def join(seat):
            status, _, issued = request("/api/host-invite", {}, via_proxy=False, cookie=admin_cookie)
            self.assertEqual(status, 201)
            invite = issued["invite"]
            self.assertEqual(request("/api/seat-options", {"invite": invite}, request_origin=hub.local_origin)[0], 403)
            self.assertEqual(request("/api/seat-options", {"invite": invite})[0], 200)
            status, _, registration = request("/api/join", {"invite": invite, "name": f"Client {seat}", "seat": seat})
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
        status, _, started_run = request("/api/call/start", {"request_id": "caddy-smoke-start", "topic": "HTTPS smoke"},
                                         cookie=first)
        self.assertEqual(status, 200)
        status, _, read = request("/api/call/read", {"run_id": started_run["run_id"]}, cookie=second)
        self.assertEqual((status, read["runs"][0]["topic"]), (200, "HTTPS smoke"))
        self.assertEqual(request("/api/call/read", {})[0], 401)

        def plaintext_request(method, path, host=ip):
            with closing(http.client.HTTPConnection("127.0.0.1", http_port, timeout=2)) as conn:
                conn.request(method, path, "{}" if method == "POST" else None,
                             {"Host": host, "Cookie": first, "Content-Type": "application/json", "Origin": origin})
                with conn.getresponse() as reply:
                    body = reply.read()
                    self.assertNotIn(b"authenticated", body)
                    self.assertIsNone(reply.getheader("Set-Cookie"))
                    if method == "POST":
                        self.assertEqual(reply.getheader("Allow"), "GET, HEAD")
                    return reply.status, reply.getheader("Location"), body

        path = "/api/session?value=two%20words"
        self.assertEqual(plaintext_request("GET", "/")[:2], (308, origin + "/"))
        self.assertEqual(plaintext_request("GET", path)[:2], (308, origin + path))
        self.assertEqual(plaintext_request("HEAD", path), (308, origin + path, b""))
        self.assertEqual(plaintext_request("POST", "/api/call/read")[:2], (405, None))
        self.assertIsNone(plaintext_request("GET", path, host="unrelated.example")[1])

        with self.subTest(reconnect_source="127.0.0.2"):
            with closing(socket.socket()) as probe:
                try:
                    probe.bind(("127.0.0.2", 0))
                except OSError:
                    self.skipTest("Windows does not provide a second loopback source on this host")
            self.assertEqual(request("/api/session", cookie=first, source="127.0.0.2")[2]["seat"], 1)


if __name__ == "__main__":
    unittest.main()
