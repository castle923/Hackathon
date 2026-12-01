from contextlib import closing
from http.client import HTTPConnection
import json
import re
import socket
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from urllib.parse import urlsplit

from auth import Auth
from managed_ingress import ManagedIngress, PROOF_PATH
from server import save_team_origin


ORIGIN = "https://team.example.test"
HOST = urlsplit(ORIGIN).hostname


class ManagedIngressTest(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.db = folder / "room.sqlite3"
        self.ingress = self.enterContext(ManagedIngress(self.db))
        self.auth = Auth(self.db)

    def request(self, path, data=None, *, host=HOST, origin=ORIGIN, method=None, scheme="https", **headers):
        address = urlsplit(self.ingress.url)
        headers = {"Host": host, **headers}
        if scheme is not None:
            headers.setdefault("X-Forwarded-Proto", scheme)
        if data is not None:
            headers["Content-Type"] = "application/json"
            if origin is not None:
                headers["Origin"] = origin
        with closing(HTTPConnection(address.hostname, address.port, timeout=2)) as conn:
            conn.request(method or ("GET" if data is None else "POST"), path,
                         None if data is None else json.dumps(data), headers)
            with conn.getresponse() as reply:
                payload = reply.read()
                if reply.headers.get_content_type() == "application/json" and payload:
                    payload = json.loads(payload)
                return reply.status, reply.headers, payload

    def test_proof_and_team_origin_are_fail_closed_and_independent(self):
        path = PROOF_PATH + self.ingress.proof
        self.assertTrue(re.fullmatch(r"[0-9a-f]{32}", self.ingress.proof))
        self.assertEqual(urlsplit(self.ingress.url).hostname, "127.0.0.1")
        for endpoint in (path, "/api/session", "/"):
            self.assertEqual(self.request(endpoint)[0], 503)
        for value in ("http://team.example.test", "https://team.example.test/", "https://localhost", "https://user@team.example.test"):
            with self.subTest(origin=value), self.assertRaises(ValueError):
                self.ingress.set_origin(value)
        self.ingress.set_origin(ORIGIN)
        with closing(sqlite3.connect(self.db)) as db, db:
            save_team_origin(db, "https://another.example.test")

        status, headers, payload = self.request(path)
        self.assertEqual((status, payload), (200, self.ingress.proof.encode("ascii")))
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(self.request(path, host="another.example.test")[0], 421)
        self.assertEqual(self.request(path + "?other")[0], 404)
        self.assertEqual(self.request(PROOF_PATH + "0" * 32)[0], 404)
        self.assertEqual(self.request(path, method="HEAD")[0], 404)
        self.assertEqual(self.request("/api/session")[2], {"authenticated": False})
        self.assertEqual(self.request("/api/session", Origin="https://another.example.test")[0], 403)

    def test_local_admin_is_denied_even_from_proxy_loopback(self):
        self.ingress.set_origin(ORIGIN)
        raw_token, _ = self.auth.admin_entry({"code": self.auth.admin_code()})
        cookie = f"agent_room_admin={raw_token}"
        local_host = urlsplit(self.ingress.url).netloc
        forwarded = {"Forwarded": f'for="127.0.0.1";host="{HOST}";proto=https',
                     "X-Forwarded-Host": HOST, "X-Forwarded-For": "127.0.0.1", "X-Forwarded-Proto": "https"}
        self.assertEqual(self.request("/api/session", Cookie=cookie, **forwarded)[2], {"authenticated": False})
        self.assertEqual(self.request("/api/session", host=local_host, Cookie=cookie, **forwarded)[0], 421)
        for endpoint in ("/api/admin-entry", "/api/team-origin", "/api/host-invite"):
            with self.subTest(endpoint=endpoint):
                self.assertEqual(self.request(endpoint, {}, Cookie=cookie, **forwarded)[2], {"error": "local_admin_only"})
                self.assertEqual(self.request(endpoint, {}, host=local_host, origin=self.ingress.url, Cookie=cookie)[0], 421)

    def test_ngrok_http_and_ambiguous_scheme_do_not_accept_an_invite(self):
        self.ingress.set_origin(ORIGIN)
        payload = {"invite": self.auth.invite(1, preapproved=True), "name": "팀원", "seat": 1}
        for scheme in (None, "http", "https, http", "http, https", "https, https", "https,"):
            with self.subTest(scheme=scheme):
                status, _, result = self.request("/api/join", payload, scheme=scheme, Forwarded="proto=https")
                self.assertEqual((status, result), (403, {"error": "https_required"}))

        address = urlsplit(self.ingress.url)
        body = json.dumps(payload).encode("ascii")
        with closing(HTTPConnection(address.hostname, address.port, timeout=2)) as conn:
            conn.putrequest("POST", "/api/join", skip_host=True)
            conn.putheader("Host", HOST)
            conn.putheader("Origin", ORIGIN)
            conn.putheader("Content-Type", "application/json")
            conn.putheader("Content-Length", str(len(body)))
            conn.putheader("X-Forwarded-Proto", "https")
            conn.putheader("x-forwarded-proto", "http")
            conn.endheaders(body)
            with conn.getresponse() as reply:
                self.assertEqual((reply.status, json.loads(reply.read())), (400, {"error": "ambiguous_header"}))

        self.assertEqual(self.request(PROOF_PATH + self.ingress.proof, scheme="http")[0], 403)
        self.assertEqual(self.request("/api/join", payload)[0], 201)

    def test_failed_context_closes_only_its_temporary_listener(self):
        with self.assertRaisesRegex(RuntimeError, "test failure"):
            with ManagedIngress(self.db) as other:
                address = urlsplit(other.url)
                self.assertNotEqual(other.proof, self.ingress.proof)
                self.assertNotEqual(other.url, self.ingress.url)
                raise RuntimeError("test failure")
        with self.assertRaises(OSError):
            with socket.create_connection((address.hostname, address.port), timeout=0.2):
                pass
        self.assertEqual(self.request("/api/session")[0], 503)

    def test_two_authenticated_seats_can_share_a_run_and_keep_role_checks(self):
        self.ingress.set_origin(ORIGIN)
        first, second = self.join(1), self.join(2)
        self.assertNotEqual(first, second)
        self.assertEqual(self.request("/api/session", Cookie=first)[2]["seat"], 1)
        self.assertEqual(self.request("/api/session", Cookie=second)[2]["seat"], 2)

        status, _, run = self.request("/api/call/start", {"request_id": "managed-start", "topic": "공유 검증"}, Cookie=first)
        self.assertEqual(status, 200)
        status, _, result = self.request("/api/call/read", {"run_id": run["run_id"]}, Cookie=second)
        self.assertEqual((status, result["runs"][0]["topic"]), (200, "공유 검증"))
        self.assertEqual(self.request("/api/call/read", {})[0], 401)

        status, _, credentials = self.request("/api/bridge-code", {"role": "builder", "provider": "codex"}, Cookie=second)
        self.assertEqual(status, 201)
        status, _, paired = self.request("/api/bridge-exchange", credentials, origin=None)
        self.assertEqual(status, 200)
        bearer = f"Bearer {paired['token']}"
        self.assertEqual(self.request("/api/call/start", {"request_id": "managed-forbidden", "topic": "no"},
                                      origin=None, Authorization=bearer)[0], 403)
        self.assertEqual(self.request("/api/call/activity", {"request_id": "managed-active", "run_id": run["run_id"],
                                                              "state": "working"}, origin=None, Authorization=bearer)[0], 200)

    def join(self, seat):
        invite = self.auth.invite(seat, preapproved=True)
        status, _, joined = self.request("/api/join", {"invite": invite, "name": f"팀원 {seat}", "seat": seat})
        self.assertEqual(status, 201)
        self.assertTrue(joined.pop("preapproved"))
        status, headers, _ = self.request("/api/exchange", joined)
        self.assertEqual(status, 200)
        self.assertIn("; HttpOnly; SameSite=Strict;", headers["Set-Cookie"])
        self.assertIn("; Secure", headers["Set-Cookie"])
        return headers["Set-Cookie"].split(";", 1)[0]


if __name__ == "__main__":
    unittest.main()
