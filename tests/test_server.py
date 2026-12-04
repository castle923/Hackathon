import http.client
import json
import sqlite3
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, redirect_stderr, redirect_stdout
from http.server import ThreadingHTTPServer
from io import BytesIO, StringIO
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import urlsplit
from zipfile import ZipFile

from artifacts import Artifacts
from auth import ADMIN_CODE_SECONDS, BROWSER_SECONDS, INVITE_SECONDS, Auth, AuthError, REQUEST_SECONDS, digest
from engine import Engine
from server import Hub, MAX_BODY, lan_ipv4, main, mobile_origin, save_team_origin, serve_until_stopped
from team_lan_state import active_lan_url, publish_lan


class Backend:
    def __init__(self):
        self.calls = []
        self.revoked = []

    def call(self, seat, role, provider, action, data, *, guard=None):
        if guard:
            data = guard(seat, role, provider, action, data)
        self.calls.append(action)
        return {"seat": seat, "role": role, "provider": provider, "action": action, "data": data}

    def guard(self, seat, role, provider, action, data):
        if "allowed" not in data:
            raise ValueError("artifact_required")
        return {"checked": True}

    def revoke(self, seat):
        self.revoked.append(seat)


class HubTest(unittest.TestCase):
    origin = "https://room.example.test"
    host = "room.example.test"

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="agent-room-test-")
        self.addCleanup(temporary.cleanup)
        self.db = Path(temporary.name) / "room.db"
        self.engine = Backend()
        self.artifacts = Backend()
        self.hub = Hub(self.db, self.origin, 0, self.engine, self.artifacts)
        self.worker = threading.Thread(target=self.hub.serve_forever, args=(0.02,))
        self.worker.start()
        self.addCleanup(self.stop)

    def stop(self):
        self.hub.shutdown()
        self.worker.join(timeout=2)
        self.hub.server_close()
        self.assertFalse(self.worker.is_alive())

    def request(self, method, path, body=None, headers=None, browser=True):
        conn = http.client.HTTPConnection("127.0.0.1", self.hub.server_port, timeout=3)
        kwargs = {"Host": self.host}
        if browser and method == "POST":
            kwargs["Origin"] = self.origin
        if body is not None:
            kwargs["Content-Type"] = "application/json"
        kwargs.update(headers or {})
        try:
            conn.request(method, path, None if body is None else json.dumps(body), kwargs)
            res = conn.getresponse()
            payload = res.read()
            headers = dict(res.getheaders())
            cookies = res.headers.get_all("Set-Cookie") or []
            if cookies:
                headers["Set-Cookie"], headers["Set-Cookie-All"] = cookies[0], cookies
            return res.status, headers, payload if res.headers.get_content_type() == "application/zip" else json.loads(payload)
        finally:
            conn.close()

    def pair(self, seat, name):
        local = Auth(self.db)
        invite = local.invite(seat)
        status, _, registration = self.request("POST", "/api/join", {"invite": invite, "name": name})
        self.assertEqual(status, 201)
        self.assertEqual(self.request("POST", "/api/join", {"invite": invite, "name": name})[0], 403)
        request_id = registration["request_id"]
        data = {"request_id": request_id, "secret": registration["secret"]}
        self.assertEqual(self.request("POST", "/api/exchange", data)[0], 202)
        self.assertEqual(local.pending()[0]["request_id"], request_id)
        wrong_code = "000001" if registration["code"] == "000000" else "000000"
        with self.assertRaisesRegex(AuthError, "invalid_confirmation_code"):
            local.approve(request_id, wrong_code)
        local.approve(request_id, registration["code"])
        status, headers, session = self.request("POST", "/api/exchange", data)
        self.assertEqual(status, 200)
        self.assertEqual(set(session), {"authenticated", "seat", "name", "role", "provider"})
        self.assertEqual(session["seat"], seat)
        self.assertEqual(self.request("POST", "/api/exchange", data)[0], 403)
        cookie = headers["Set-Cookie"]
        self.assertIn("; HttpOnly; SameSite=Strict;", cookie)
        self.assertIn("; Secure", cookie)
        return {"Cookie": cookie.split(";", 1)[0]}

    def bridge(self, cookie, role="builder", provider="codex"):
        status, _, issued = self.request("POST", "/api/bridge-code", {"role": role, "provider": provider}, cookie)
        self.assertEqual(status, 201)
        status, _, token = self.request("POST", "/api/bridge-exchange", issued, browser=False)
        self.assertEqual(status, 200)
        self.assertEqual(self.request("POST", "/api/bridge-exchange", issued, browser=False)[0], 403)
        return {"Authorization": f"Bearer {token['token']}"}, token["token"]

    def local_headers(self, **extra):
        return {"Host": self.hub.local_host, "Origin": self.hub.local_origin, **extra}

    def admin_code(self):
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual(main(["--db", str(self.db), "admin-code"]), 0)
        lines = output.getvalue().splitlines()
        self.assertTrue(len(lines) == 1 and len(lines[0]) >= 32, "CLI did not print one operator code")
        return lines[0]

    def admin_cookie(self, code):
        status, headers, session = self.request("POST", "/api/admin-entry", {"code": code}, self.local_headers())
        self.assertEqual(status, 200)
        self.assertEqual(session, {"authenticated": True, "seat": 0, "name": "운영자", "role": "host", "provider": "host", "mobile_url": self.origin})
        cookie = headers["Set-Cookie"]
        self.assertTrue(cookie.startswith("agent_room_admin=") and "; HttpOnly; SameSite=Strict;" in cookie,
                        "operator cookie must be distinct, HttpOnly and SameSite=Strict")
        self.assertTrue("; Secure" not in cookie, "loopback HTTP cookie unexpectedly marked Secure")
        return {"Cookie": cookie.split(";", 1)[0]}

    def test_local_host_preapproved_invite_and_browser_exchange(self):
        path = "/api/host-invite"
        member = self.pair(1, "팀원")
        bearer, _ = self.bridge(member)
        admin = self.admin_cookie(self.admin_code())
        local = self.local_headers(**admin)
        attempts = (
            (admin, 403),
            (self.local_headers(), 403),
            (self.local_headers(**member), 403),
            (self.local_headers(**bearer), 403),
            ({**local, **bearer}, 403),
            ({**local, "Origin": self.origin}, 403),
            ({**local, "Sec-Fetch-Site": "cross-site"}, 403),
            ({**local, "X-Forwarded-For": "127.0.0.1"}, 421),
        )
        for headers, expected_status in attempts:
            self.assertEqual(self.request("POST", path, {}, headers)[0], expected_status)
        self.assertEqual(self.request("POST", path, {"preapproved": False}, local)[0], 400)

        status, headers, issued = self.request("POST", path, {}, local)
        self.assertEqual(status, 201)
        self.assertEqual(set(issued), {"invite", "expires_in"})
        self.assertEqual((headers["Cache-Control"], issued["expires_in"]), ("no-store", INVITE_SECONDS))
        join = {"invite": issued["invite"], "name": "초대 팀원", "seat": 2}
        status, _, registration = self.request("POST", "/api/join", join)
        self.assertEqual(status, 201)
        self.assertEqual(set(registration), {"request_id", "secret", "preapproved"})
        self.assertIs(registration.pop("preapproved"), True)
        self.assertEqual(self.hub.auth.pending(), [])
        self.assertEqual(self.request("POST", "/api/join", join)[0], 403)
        self.assertEqual(self.request("POST", "/api/exchange", {**registration, "secret": "wrong"})[0], 403)
        status, headers, session = self.request("POST", "/api/exchange", registration)
        self.assertEqual((status, session["seat"]), (200, 2))
        self.assertIn("; Secure", headers["Set-Cookie"])
        self.assertEqual(self.request("POST", "/api/exchange", registration)[0], 403)

    def test_remembered_device_reenters_until_seat_is_disconnected(self):
        local = Auth(self.db)
        invite = local.invite(3, preapproved=True)
        registration = self.request("POST", "/api/join", {"invite": invite, "name": "기억"})[2]
        registration.pop("preapproved")
        status, headers, _ = self.request("POST", "/api/exchange", registration)
        self.assertEqual(status, 200)
        device = next(c for c in headers["Set-Cookie-All"] if c.startswith("agent_room_device="))
        self.assertIn("; HttpOnly; SameSite=Strict;", device)
        device = {"Cookie": device.split(";", 1)[0]}
        # Without a session cookie the remembered device gets a new session and a rotated device token.
        status, headers, session = self.request("GET", "/api/session", headers=device)
        self.assertEqual((status, session["seat"], session["authenticated"]), (200, 3, True))
        rotated = next(c for c in headers["Set-Cookie-All"] if c.startswith("agent_room_device="))
        self.assertEqual(self.request("GET", "/api/session", headers=device)[2], {"authenticated": False})
        rotated = {"Cookie": rotated.split(";", 1)[0]}
        self.hub.auth.revoke(3, lambda seat: None)
        self.assertEqual(self.request("GET", "/api/session", headers=rotated)[2], {"authenticated": False})

    def test_local_host_issues_central_main_agent_code(self):
        path = "/api/host-main-code"
        member = self.pair(1, "팀원")
        admin = self.admin_cookie(self.admin_code())
        local = self.local_headers(**admin)
        for headers in (admin, self.local_headers(**member), {**local, "Origin": self.origin}):
            self.assertEqual(self.request("POST", path, {"provider": "claude"}, headers)[0], 403)
        self.assertEqual(self.request("POST", path, {"provider": "other"}, local)[0], 400)
        status, _, issued = self.request("POST", path, {"provider": "claude"}, local)
        self.assertEqual(status, 201)
        status, _, token = self.request("POST", "/api/bridge-exchange", {"code": issued["code"]}, browser=False)
        self.assertEqual((status, token["seat"], token["role"], token["provider"]), (200, 0, "main", "claude"))
        bearer = {"Authorization": f"Bearer {token['token']}"}
        self.assertEqual(self.request("POST", "/api/call/read", {}, bearer, browser=False)[0], 200)
        self.assertEqual(self.request("POST", "/api/bridge-code", {"role": "builder", "provider": "codex"}, bearer, browser=False)[0], 403)
        self.assertEqual(self.request("POST", "/api/host-revoke", {"seat": 0}, local)[2], {"seat": 0, "status": "revoked"})
        self.assertEqual(self.request("POST", "/api/call/read", {}, bearer, browser=False)[0], 401)

    def test_only_local_host_can_disconnect_a_seat(self):
        path = "/api/host-revoke"
        member = self.pair(1, "팀원")
        bearer, _ = self.bridge(member)
        admin = self.admin_cookie(self.admin_code())
        local = self.local_headers(**admin)
        for headers in (admin, self.local_headers(), self.local_headers(**member), self.local_headers(**bearer),
                        {**local, **bearer}, {**local, "Origin": self.origin}):
            self.assertEqual(self.request("POST", path, {"seat": 1}, headers)[0], 403)
        for body in ({}, {"seat": 11}, {"seat": "1"}, {"seat": 1, "extra": 1}):
            self.assertEqual(self.request("POST", path, body, local)[0], 400)
        self.assertEqual(self.request("GET", "/api/session", headers=member)[2]["authenticated"], True)

        status, _, result = self.request("POST", path, {"seat": 1}, local)
        self.assertEqual((status, result), (200, {"seat": 1, "status": "revoked"}))
        self.assertEqual(self.request("GET", "/api/session", headers=member)[2], {"authenticated": False})
        self.assertEqual(self.request("POST", "/api/call/read", {}, bearer, browser=False)[0], 401)

    def test_only_local_host_can_stop_a_run(self):
        self.hub.engine = Engine(self.db)
        self.hub.artifacts = Artifacts(self.db)
        path = "/api/host-stop"
        member = self.pair(2, "계획자")
        run = self.request("POST", "/api/call/start", {"topic": "CSV", "request_id": "s-start", "mode": "proposal"}, member)[2]["run_id"]
        admin = self.admin_cookie(self.admin_code())
        local = self.local_headers(**admin)
        for headers in (admin, self.local_headers(), self.local_headers(**member), {**local, "Origin": self.origin}):
            self.assertEqual(self.request("POST", path, {"run_id": run}, headers)[0], 403)
        for body in ({}, {"run_id": "1"}, {"run_id": True}, {"run_id": 999}, {"run_id": run, "extra": 1}):
            self.assertEqual(self.request("POST", path, body, local)[2], {"error": "invalid_run"})
        status, _, result = self.request("POST", path, {"run_id": run}, local)
        self.assertEqual((status, result["stage"]), (200, "cancelled"))
        self.assertEqual(self.request("POST", path, {"run_id": run}, local)[:3:2], (409, {"error": "run_closed"}))

    def test_member_can_leave_their_own_seat(self):
        path = "/api/leave"
        first = self.pair(1, "빌더")
        second = self.pair(2, "다른 빌더")
        bearer, _ = self.bridge(first)
        local = self.local_headers(**self.admin_cookie(self.admin_code()))
        self.assertEqual(self.request("POST", path, {})[0], 401)
        self.assertEqual(self.request("POST", path, {}, {**first, **bearer})[2], {"error": "leave_forbidden"})
        self.assertEqual(self.request("POST", path, {}, local)[2], {"error": "leave_forbidden"})
        self.assertEqual(self.request("POST", path, {"seat": 2}, first)[2], {"error": "invalid_leave"})
        self.assertEqual(self.engine.revoked, [])
        self.assertEqual(self.request("POST", path, {}, first)[:3:2], (200, {"seat": 1, "status": "revoked"}))
        self.assertEqual(self.engine.revoked, [1])
        self.assertEqual(self.request("GET", "/api/session", headers=first)[2], {"authenticated": False})
        self.assertEqual(self.request("POST", "/api/call/read", {}, bearer, browser=False)[0], 401)
        self.assertEqual(self.request("POST", path, {}, first)[0], 401)
        self.assertTrue(self.request("GET", "/api/session", headers=second)[2]["authenticated"])

    def test_active_lan_url_is_only_returned_to_a_local_admin(self):
        lan_url = "http://192.168.90.12:7410"
        with patch("team_lan_state.active_lan_url", return_value=lan_url):
            code = self.admin_code()
            status, headers, session = self.request("POST", "/api/admin-entry", {"code": code}, self.local_headers())
            self.assertEqual(status, 200)
            self.assertEqual(session["lan_url"], lan_url)
            cookie = headers["Set-Cookie"].split(";", 1)[0]
            self.assertEqual(self.request("GET", "/api/session", headers=self.local_headers(Cookie=cookie))[2], session)
            self.assertNotIn("lan_url", self.request("GET", "/api/session", headers={"Cookie": cookie})[2])
        self.assertNotIn("lan_url", self.request("GET", "/api/session", headers=self.local_headers(Cookie=cookie))[2])

    def test_legacy_invite_schema_defaults_to_manual_approval(self):
        legacy_db = self.db.with_name("legacy.db")
        original = "original-invite"
        with closing(sqlite3.connect(f"{legacy_db}.auth.sqlite3")) as conn, conn:
            conn.execute("CREATE TABLE invites (digest TEXT PRIMARY KEY, seat INTEGER NOT NULL, "
                         "expires REAL NOT NULL, used INTEGER NOT NULL DEFAULT 0)")
            conn.execute("INSERT INTO invites(digest,seat,expires) VALUES(?,?,?)",
                         (digest(original), 2, 1000 + INVITE_SECONDS))

        auth = Auth(legacy_db, clock=lambda: 1000)
        registration = auth.join({"invite": original, "name": "기존 초대", "preapproved": True})
        self.assertEqual(set(registration), {"request_id", "secret", "code"})
        self.assertRegex(registration["code"], r"^\d{6}$")
        self.assertEqual(auth.exchange(registration), (None, None))
        auth.approve(registration["request_id"], registration["code"])
        self.assertEqual(auth.exchange(registration)[1]["seat"], 2)

    def test_cli_preapproved_invite_keeps_seat_and_expiry(self):
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual(main(["--db", str(self.db), "invite", "3", "--preapproved"]), 0)
        issued = output.getvalue().strip()
        self.assertEqual(self.request("POST", "/api/seat-options", {"invite": issued})[2]["fixed_seat"], 3)
        self.assertEqual(self.request("POST", "/api/join", {"invite": issued, "name": "팀원", "seat": 4})[0], 400)
        auth = self.hub.auth
        now = auth.clock()
        auth.clock = lambda: now + INVITE_SECONDS
        self.assertEqual(self.request("POST", "/api/join", {"invite": issued, "name": "팀원"})[0], 403)

    def test_admin_code_rotation_expiry_and_single_use(self):
        clock = [1000]
        self.hub.auth.clock = lambda: clock[0]
        auth = Auth(self.db, clock=lambda: clock[0])
        first = auth.admin_code()
        current = auth.admin_code()
        with closing(sqlite3.connect(auth.path)) as db:
            rows = db.execute("SELECT digest,expires FROM admin_codes").fetchall()
        self.assertTrue(len(rows) == 1 and len(rows[0][0]) == 64 and rows[0][0] != current,
                        "store only the latest code digest")
        self.assertEqual(rows[0][1], clock[0] + ADMIN_CODE_SECONDS)
        for code in ("invalid-operator-code", first):
            result = self.request("POST", "/api/admin-entry", {"code": code}, self.local_headers())
            self.assertEqual((result[0], result[2]), (403, {"error": "admin_code_unavailable"}))
            self.assertNotIn("Set-Cookie", result[1])
        clock[0] += ADMIN_CODE_SECONDS
        self.assertEqual(self.request("POST", "/api/admin-entry", {"code": current}, self.local_headers())[0], 403)
        usable = auth.admin_code()
        self.admin_cookie(usable)
        self.assertEqual(self.request("POST", "/api/admin-entry", {"code": usable}, self.local_headers())[0], 403)

    def test_admin_entry_only_on_direct_loopback_with_matching_origin(self):
        code = self.admin_code()
        body = {"code": code}
        self.assertEqual(self.request("POST", "/api/admin-entry", body)[0], 403)
        self.assertEqual(self.request("POST", "/api/admin-entry", body, {"Host": self.hub.local_host}, browser=False)[0], 403)
        self.assertEqual(self.request("POST", "/api/admin-entry", body, self.local_headers(Origin=self.origin))[0], 403)
        for header in ("Forwarded", "X-Forwarded-For", "X-Forwarded-Host", "X-Forwarded-Proto", "X-Forwarded-Port"):
            with self.subTest(header=header):
                result = self.request("POST", "/api/admin-entry", body, self.local_headers(**{header: "127.0.0.1"}))
                self.assertEqual(result[0], 421)
                self.assertNotIn("Set-Cookie", result[1])
        cookie = self.admin_cookie(code)
        self.assertEqual(self.request("GET", "/api/session", headers=cookie)[2], {"authenticated": False})
        self.assertEqual(self.request("GET", "/api/session", headers=self.local_headers(**cookie, Forwarded="for=127.0.0.1"))[0], 421)
        self.assertEqual(self.request("GET", "/api/session", headers=self.local_headers(**cookie, Origin=self.origin))[0], 403)
        self.assertEqual(self.request("GET", "/api/session", headers=self.local_headers(**cookie, **{"Sec-Fetch-Site": "cross-site"}))[0], 403)
        status, _, session = self.request("GET", "/api/session", headers=self.local_headers(**cookie, **{"Sec-Fetch-Site": "same-origin"}))
        self.assertEqual((status, session["seat"], session["role"]), (200, 0, "host"))
        self.assertEqual(session["mobile_url"], self.origin)

    def test_mobile_url_private_origin_and_host_only(self):
        for origin in ("http://127.0.0.1:8787", "https://localhost", "https://localhost.", "https://room.localhost", "https://127.1.2.3", "https://127.1", "https://0x7f000001", "https://0.0.0.0"):
            self.assertIsNone(mobile_origin(origin))
        for origin in ("https://room.example.ts.net", "https://100.64.1.4:8443", "https://192.168.5.4", "https://custom.example.test"):
            self.assertEqual(mobile_origin(origin), origin)
        origin = "https://room.example.ts.net"
        with Hub(Path(self.db.parent) / "mobile.db", origin, 0, Backend(), Backend()) as hub:
            worker = threading.Thread(target=hub.serve_forever, args=(0.02,))
            worker.start()
            try:
                code = hub.auth.admin_code()
                conn = http.client.HTTPConnection("127.0.0.1", hub.server_port, timeout=3)
                try:
                    conn.request("POST", "/api/admin-entry", json.dumps({"code":code}), {"Host":hub.local_host, "Origin":hub.local_origin, "Content-Type":"application/json"})
                    response = conn.getresponse()
                    session = json.loads(response.read())
                    self.assertEqual(response.status, 200)
                    self.assertEqual(session["mobile_url"], origin)
                    cookie = response.getheader("Set-Cookie").split(";", 1)[0]
                finally:
                    conn.close()
                conn = http.client.HTTPConnection("127.0.0.1", hub.server_port, timeout=3)
                try:
                    conn.request("GET", "/api/session", headers={"Host":hub.local_host, "Cookie":cookie})
                    response = conn.getresponse()
                    self.assertEqual(json.loads(response.read())["mobile_url"], origin)
                finally:
                    conn.close()
                conn = http.client.HTTPConnection("127.0.0.1", hub.server_port, timeout=3)
                try:
                    conn.request("GET", "/api/session", headers={"Host":hub.host_header, "Cookie":cookie})
                    response = conn.getresponse()
                    self.assertEqual(json.loads(response.read()), {"authenticated":False})
                finally:
                    conn.close()
            finally:
                hub.shutdown()
                worker.join(timeout=2)
                self.assertFalse(worker.is_alive())

    def test_team_origin_requires_direct_local_admin_and_changes_public_host_live(self):
        path = "/api/team-origin"
        cookie = self.admin_cookie(self.admin_code())
        local = self.local_headers(**cookie)
        origin = "https://team.example.test:8443"
        external = {"Host": "team.example.test:8443", "Origin": origin}
        data = {"origin": " HTTPS://Team.Example.Test:8443/ "}
        self.assertEqual(self.request("POST", path, data, self.local_headers())[0], 403)
        self.assertEqual(self.request("POST", path, data, cookie)[0], 403)
        self.assertEqual(self.request("POST", path, data, {**local, "Origin": self.origin})[0], 403)
        self.assertEqual(self.request("POST", path, data, {**local, "Sec-Fetch-Site": "cross-site"})[0], 403)
        self.assertEqual(self.request("POST", path, data, {**local, "Forwarded": "for=127.0.0.1"})[0], 421)
        self.assertEqual(self.request("POST", path, data, self.local_headers(**self.pair(1, "팀원")))[0], 403)
        for invalid in (None, 123, "http://example.test", "https://127.1", "https://foo.localhost",
                        "https://user@team.example.test", "https://team.example.test/path",
                        "https://team.example.test?", "https://team.example.test#",
                        "https://team.example.test:65536", "https://team\n.example.test"):
            with self.subTest(invalid=invalid):
                status, _, body = self.request("POST", path, {"origin": invalid}, local)
                self.assertEqual((status, body), (400, {"error": "invalid_team_origin"}))
        self.assertEqual(self.request("GET", "/api/session", headers=local)[2]["mobile_url"], self.origin)

        status, _, body = self.request("POST", path, data, local)
        self.assertEqual((status, body), (200, {"mobile_url": origin}))
        self.assertEqual(self.request("GET", "/api/session", headers=local)[2]["mobile_url"], origin)
        self.assertEqual(self.request("GET", "/api/session", headers=external)[2], {"authenticated": False})
        self.assertEqual(self.request("GET", "/api/session")[0], 421)
        self.assertEqual(self.request("POST", "/api/join", {}, {**external, "Origin": self.origin})[2],
                         {"error": "origin_forbidden"})
        self.assertEqual(self.request("POST", path, data, {**external, **cookie})[0], 403)
        new_invite = Auth(self.db).invite(2)
        status, _, registration = self.request("POST", "/api/join", {"invite": new_invite, "name": "새 팀원"}, external)
        self.assertEqual(status, 201)
        Auth(self.db).approve(registration["request_id"], registration["code"])
        exchange = {key: registration[key] for key in ("request_id", "secret")}
        status, headers, _ = self.request("POST", "/api/exchange", exchange, external)
        self.assertEqual(status, 200)
        self.assertIn("; Secure", headers["Set-Cookie"])

        status, _, body = self.request("POST", path, {"origin": ""}, local)
        self.assertEqual((status, body), (200, {"mobile_url": None}))
        self.assertEqual(self.request("GET", "/api/session", headers=external)[0], 421)
        self.assertEqual(self.request("GET", "/api/session", headers={**local, "X-Forwarded-Proto": "https"})[0], 421)
        self.assertIsNone(self.request("GET", "/api/session", headers=local)[2]["mobile_url"])

    def test_team_origin_cli_live_update_restart_precedence_and_database_isolation(self):
        def cli(*args):
            output = StringIO()
            with redirect_stdout(output):
                self.assertEqual(main(["--db", str(self.db), "team-origin", *args]), 0)
            return json.loads(output.getvalue())["mobile_url"]

        local = self.local_headers(**self.admin_cookie(self.admin_code()))
        self.assertIsNone(cli())
        origin = "https://team.example.test"
        self.assertEqual(cli("https://team.example.test:443/"), origin)
        self.assertEqual(cli(), origin)
        self.assertEqual(self.request("GET", "/api/session", headers=local)[2]["mobile_url"], origin)
        with (Hub(self.db, None, 0, Backend(), Backend()) as restarted,
              Hub(self.db, self.origin, 0, Backend(), Backend()) as explicit,
              Hub(self.db.with_name("other.db"), None, 0, Backend(), Backend()) as other):
            self.assertEqual(restarted.request_origin(), origin)
            self.assertEqual(explicit.request_origin(), self.origin)
            self.assertEqual(other.request_origin(), other.local_origin)
            self.assertIsNone(cli("--clear"))
            self.assertEqual(restarted.request_origin(), restarted.local_origin)
            self.assertEqual(explicit.request_origin(), explicit.local_origin)
        self.assertIsNone(cli())

    def test_concurrent_team_origin_changes_commit_complete_settings(self):
        local = self.local_headers(**self.admin_cookie(self.admin_code()))
        origins = [f"https://team-{number}.example.test" for number in range(4)]

        def save(origin):
            status, _, body = self.request("POST", "/api/team-origin", {"origin": origin}, local)
            return status, body["mobile_url"]

        with ThreadPoolExecutor(max_workers=len(origins)) as workers:
            self.assertEqual(list(workers.map(save, origins)), [(200, origin) for origin in origins])
        with closing(sqlite3.connect(self.db)) as db:
            stored, revision = db.execute("SELECT team_origin, revision FROM room_settings").fetchone()
        self.assertIn(stored, origins)
        self.assertEqual(revision, len(origins))
        self.assertEqual(self.request("GET", "/api/session", headers=local)[2]["mobile_url"], stored)

    def test_admin_browser_starts_reads_and_downloads_without_a_team_seat(self):
        self.hub.engine = Engine(self.db)
        self.hub.artifacts = Artifacts(self.db)
        cookie = self.admin_cookie(self.admin_code())
        headers = self.local_headers(**cookie)
        with closing(sqlite3.connect(self.hub.auth.path)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM seats").fetchone()[0], 0)
        status, _, started = self.request("POST", "/api/call/start", {"request_id": "operator-start", "topic": "운영자 격리 시험", "mode": "proposal"}, headers)
        self.assertEqual(status, 200)
        run = started["run_id"]
        status, _, read = self.request("POST", "/api/call/read", {"run_id": run}, headers)
        self.assertEqual(status, 200)
        self.assertEqual([entry["id"] for entry in read["runs"]], [run])
        self.assertEqual([(e["seat"], e["role"], e["provider"], e["kind"]) for e in read["events"]], [(0, "host", "host", "start")])
        self.assertEqual(self.request("POST", "/api/call/post", {}, headers)[0], 403)
        self.assertEqual(self.request("POST", "/api/bridge-code", {"role": "main", "provider": "gemini"}, headers)[0], 403)
        as_bearer = {"Authorization": "Bearer " + cookie["Cookie"].split("=", 1)[1]}
        self.assertEqual(self.request("POST", "/api/call/read", {}, as_bearer, browser=False)[0], 401)

        with closing(self.hub.artifacts.connect()) as db, db:
            artifact = self.hub.artifacts.store(db, run, 0, {"result.txt": "승인 결과\n"})
        release = f"/api/releases/{run}/{artifact}.zip"
        self.assertEqual(self.request("GET", release, headers=headers)[0], 404)
        with closing(self.hub.artifacts.connect()) as db, db:
            db.execute("UPDATE runs SET stage='docs',candidate=? WHERE id=?", (artifact, run))
        self.hub.engine.call(2, 'docs', 'codex', 'docs_publish', {'run_id': run, 'artifact': artifact,
            'request_id': 'auth-zip-docs', 'markdown': '압축을 풀어 result.txt를 확인하세요.'})
        self.assertEqual(self.request("GET", release)[0], 401)
        self.assertEqual(self.request("GET", release, headers=cookie)[0], 401)
        status, _, zipped = self.request("GET", release, headers=headers)
        self.assertEqual(status, 200)
        with ZipFile(BytesIO(zipped)) as archive:
            self.assertEqual(set(archive.namelist()), {"result.txt", f"docs/flowroom-run-{run}.md"})
            self.assertEqual(archive.read("result.txt").decode(), "승인 결과\n")

        members = [self.pair(seat, f"팀원 {seat}") for seat in range(1, 5)]
        for seat, member in enumerate(members, 1):
            together = {"Cookie": f"{cookie['Cookie']}; {member['Cookie']}"}
            session = self.request("GET", "/api/session", headers=together)[2]
            self.assertEqual((session["seat"], session["role"]), (seat, "main"))
        self.assertEqual(self.request("POST", "/api/admin-entry", {"code": self.admin_code()}, members[0])[0], 403)
        self.assertEqual(self.request("POST", "/api/call/post", {}, members[0])[0], 403)
        self.assertEqual(self.request("GET", release, headers=members[0])[0], 200)

    def test_member_downloads_a_builder_submission_while_the_run_goes_on(self):
        self.hub.engine = Engine(self.db)
        self.hub.artifacts = Artifacts(self.db)
        engine, artifacts = self.hub.engine, self.hub.artifacts
        main, builder = (0, "main", "claude"), (1, "builder", "claude")
        ids = iter(range(1, 100))
        call = lambda actor, action, guard=False, **data: engine.call(*actor, action, {"request_id": f"mid-{next(ids)}", **data},
                                                                      guard=artifacts.guard if guard else None)
        run = call((1, "planner", "gemini"), "start", topic="중간 점검", mode="direct")["run_id"]
        call(main, "post", run_id=run, kind="spec", sentences=["목표: 중간 점검."], refs=[])
        done = call(main, "delegate", run_id=run, title="구현", paths=["builder-1/app.js"], assignee=1, provider="claude")["task_id"]
        waiting = call(main, "delegate", run_id=run, title="다른 구현", paths=["builder-2/app.js"], assignee=2, provider="claude")["task_id"]
        lease = call(builder, "claim", run_id=run, task_id=done)["lease"]
        put = artifacts.call(1, "builder", "claude", "artifact_put", {"run_id": run, "task_id": done, "lease": lease, "files": {"builder-1/app.js": "중간 v1"}})
        call(builder, "submit", guard=True, run_id=run, task_id=done, lease=lease, artifact=put["artifact"], sentences=["확인했습니다."])

        member = self.pair(3, "보는 팀원")
        path = f"/api/submissions/{run}/{done}.zip"
        self.assertEqual(self.request("GET", path)[0], 401)
        status, _, zipped = self.request("GET", path, headers=member)
        self.assertEqual(status, 200)
        with ZipFile(BytesIO(zipped)) as archive:
            self.assertEqual(archive.read("builder-1/app.js").decode(), "중간 v1")
        self.assertEqual(self.request("GET", f"/api/submissions/{run}/{waiting}.zip", headers=member)[0], 404)  # not submitted yet
        self.assertEqual(self.request("GET", f"/api/submissions/{run}/999.zip", headers=member)[0], 404)

    def test_question_requires_paired_agent_and_local_host_answer(self):
        self.hub.engine = Engine(self.db)
        self.hub.artifacts = Artifacts(self.db)
        host = self.local_headers(**self.admin_cookie(self.admin_code()))
        member = self.pair(2, '계획자')
        token, _ = self.bridge(member, 'planner', 'gemini')
        run = self.request("POST", "/api/call/start", {"topic":"CSV", "request_id":"q-start", "mode":"proposal"}, member)[2]["run_id"]
        ask = {"run_id": run, "text": "어떤 열을 집계할까요?", "request_id":"q-ask"}
        self.assertEqual(self.request("POST", "/api/call/ask", ask, member)[0], 403)
        status, _, question = self.request("POST", "/api/call/ask", ask, token, browser=False)
        self.assertEqual(status, 200)
        answer = {"run_id":run, "question_id":question["question_id"], "request_id":"q-reply", "text":"구역별"}
        self.assertEqual(self.request("POST", "/api/call/answer", answer, member)[0], 403)
        self.assertEqual(self.request("POST", "/api/call/answer", answer, token, browser=False)[0], 403)
        self.assertEqual(self.request("POST", "/api/call/answer", answer, host)[0], 200)
        result = self.request("POST", "/api/call/runner_next", {"run_id":run}, token, browser=False)[2]
        self.assertTrue(result["runnable"])
        self.assertEqual(result["context"]["question"]["answer"], "구역별")

    def test_open_admin_requires_registered_hub_and_uses_local_fragment(self):
        Engine(self.db)
        command = ["--db", str(self.db), "admin-code", "--open", "--port", str(self.hub.server_port)]
        stdout, stderr = StringIO(), StringIO()
        with patch("webbrowser.open", return_value=True) as open_browser, redirect_stdout(stdout), redirect_stderr(stderr):
            self.assertEqual(main(command), 1)
            open_browser.assert_not_called()
            with closing(sqlite3.connect(self.db)) as db, db:
                db.execute("CREATE TABLE host_instances(port INTEGER PRIMARY KEY, instance TEXT, pid INTEGER, started REAL, stopping INTEGER)")
                db.execute("INSERT INTO host_instances VALUES(?, 'test-instance', 0, 0, 0)", (self.hub.server_port,))
            self.assertEqual(main(command), 0)
            self.assertEqual(open_browser.call_count, 1)
        self.assertEqual(stdout.getvalue(), "")
        opened = urlsplit(open_browser.call_args.args[0])
        self.assertEqual((opened.scheme, opened.netloc, opened.path, opened.query), ("http", self.hub.local_host, "/", ""))
        key, sep, code = opened.fragment.partition("=")
        self.assertEqual((key, sep), ("admin", "="))
        self.admin_cookie(code)

    def test_four_seat_room_keeps_members_when_widened_to_ten(self):
        auth = self.hub.auth
        with closing(sqlite3.connect(auth.path)) as conn, conn:
            conn.execute("DROP TABLE seats")
            conn.execute("CREATE TABLE seats (seat INTEGER PRIMARY KEY CHECK(seat BETWEEN 1 AND 4), request_id TEXT NOT NULL, name TEXT NOT NULL, active INTEGER NOT NULL)")
            conn.execute("INSERT INTO seats VALUES (1,'r1','기존 팀원',1)")
        Auth(self.db)
        with closing(sqlite3.connect(auth.path)) as conn, conn:
            self.assertEqual(conn.execute("SELECT name,active FROM seats WHERE seat=1").fetchone(), ("기존 팀원", 1))
            conn.execute("INSERT INTO seats VALUES (10,'r10','열 번째',1)")

    def test_pair_four_rotate_and_revoke(self):
        self.assertEqual(self.request("GET", "/api/session")[2], {"authenticated": False})
        self.assertEqual(self.request("POST", "/api/call/state", {})[0], 401)
        cookies = [self.pair(seat, f"참가자 {seat}") for seat in range(1, 5)]
        for seat, cookie in enumerate(cookies, 1):
            self.assertEqual(self.request("GET", "/api/session", headers=cookie)[2]["seat"], seat)
        local = Auth(self.db)
        with self.assertRaisesRegex(AuthError, "invalid_seat"):
            local.invite(11)
        with self.assertRaisesRegex(AuthError, "seat_active"):
            local.invite(1)
        first_bridge, _ = self.bridge(cookies[0])
        bridge, bearer = self.bridge(cookies[0])
        self.assertEqual(self.request("POST", "/api/call/state", {}, first_bridge, browser=False)[0], 401)
        self.assertEqual(self.request("POST", "/api/call/state", {}, bridge, browser=False)[2]["role"], "builder")
        with closing(sqlite3.connect(local.path)) as conn:
            self.assertTrue(all(row[0] != bearer and len(row[0]) == 64 for row in conn.execute("SELECT digest FROM sessions")))
        local.revoke(1, self.engine.revoke)
        self.assertEqual(self.engine.revoked, [1])
        self.assertEqual(self.request("POST", "/api/call/state", {}, bridge, browser=False)[0], 401)
        self.assertEqual(self.request("GET", "/api/session", headers=cookies[0])[2], {"authenticated": False})
        self.assertTrue(self.request("GET", "/api/session", headers=cookies[1])[2]["authenticated"])
        replacement = self.pair(1, "교체 기기")
        self.assertEqual(self.request("GET", "/api/session", headers=replacement)[2]["name"], "교체 기기")

    def test_free_invites_race_for_last_seat_without_consuming_loser(self):
        for seat in [s for s in range(1, 11) if s != 4]:  # seat 4 is the last free seat of ten
            self.pair(seat, f"비공개 팀원 {seat}")
        auth = self.hub.auth
        invites = [auth.invite(), auth.invite()]
        self.assertNotEqual(*invites)
        for token in invites:
            status, _, options = self.request("POST", "/api/seat-options", {"invite": token})
            self.assertEqual((status, options), (200, {"fixed_seat": None, "seats": [
                {"seat": seat, "available": seat == 4} for seat in range(1, 11)
            ]}))
            missing = self.request("POST", "/api/join", {"invite": token, "name": "동시 참가자"})
            self.assertEqual((missing[0], missing[2]), (400, {"error": "invalid_seat"}))

        start = threading.Barrier(2, timeout=3)

        def claim(token):
            start.wait()
            return self.request("POST", "/api/join", {"invite": token, "name": "동시 참가자", "seat": 4})

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(claim, invites))
        self.assertEqual(sorted(result[0] for result in outcomes), [201, 409])
        winner = next(index for index, result in enumerate(outcomes) if result[0] == 201)
        loser = 1 - winner
        self.assertEqual(outcomes[loser][2], {"error": "seat_unavailable"})
        self.assertEqual([row["seat"] for row in auth.pending()], [4])
        self.assertEqual(self.request("POST", "/api/seat-options", {"invite": invites[winner]})[0], 403)
        status, _, options = self.request("POST", "/api/seat-options", {"invite": invites[loser]})
        self.assertEqual(status, 200)
        self.assertTrue(all(not seat["available"] for seat in options["seats"]))

        auth.revoke(1, self.engine.revoke)
        retry = {"invite": invites[loser], "name": "재선택 참가자", "seat": 1}
        self.assertEqual(self.request("POST", "/api/join", retry)[0], 201)
        self.assertEqual(self.request("POST", "/api/join", retry)[0], 403)
        self.assertEqual([row["seat"] for row in auth.pending()], [1, 4])

    def test_seat_options_expiry_and_fixed_invite_compatibility(self):
        clock = [1000]
        auth = self.hub.auth
        auth.clock = lambda: clock[0]
        old = auth.invite()
        clock[0] += INVITE_SECONDS
        for path, data in (("/api/seat-options", {}), ("/api/join", {"seat": 1, "name": "참가자"})):
            expired = self.request("POST", path, {"invite": old, **data})
            self.assertEqual((expired[0], expired[2]), (403, {"error": "invite_unavailable"}))

        open_invite = auth.invite()
        fixed = auth.invite(2)
        self.assertEqual(self.request("POST", "/api/seat-options", {"invite": fixed})[2], {
            "fixed_seat": 2, "seats": [{"seat": seat, "available": True} for seat in range(1, 11)],
        })
        registration = {"invite": fixed, "name": "비공개 예약자"}
        wrong = self.request("POST", "/api/join", {**registration, "seat": 3})
        self.assertEqual((wrong[0], wrong[2]), (400, {"error": "invalid_seat"}))
        self.assertEqual(self.request("POST", "/api/join", registration)[0], 201)
        self.assertEqual([row["seat"] for row in auth.pending()], [2])
        self.assertEqual(self.request("POST", "/api/seat-options", {"invite": open_invite})[2], {
            "fixed_seat": None, "seats": [{"seat": seat, "available": seat != 2} for seat in range(1, 11)],
        })
        clock[0] += REQUEST_SECONDS
        self.assertEqual(auth.pending(), [])
        self.assertEqual(self.request("POST", "/api/seat-options", {"invite": open_invite})[2]["seats"][1],
                         {"seat": 2, "available": True})

    def test_cli_issues_independent_free_invites(self):
        codes = []
        for seat in ([], ["any"]):
            output = StringIO()
            with redirect_stdout(output):
                self.assertEqual(main(["--db", str(self.db), "invite", *seat]), 0)
            codes.append(output.getvalue().strip())
        self.assertNotEqual(*codes)
        for code in codes:
            status, _, options = self.request("POST", "/api/seat-options", {"invite": code})
            self.assertEqual(status, 200)
            self.assertIsNone(options["fixed_seat"])

    def test_only_seats_with_a_paired_builder_cli_count_as_builders(self):
        # 2026-12-04: four seats joined in the browser but only two paired a Builder CLI; the dashboard showed four.
        self.hub.engine = Engine(self.db)
        builder, planner_only, browser_only = self.pair(1, "빌더"), self.pair(2, "플래너만"), self.pair(3, "입장만")
        self.bridge(builder, "builder", "claude")
        self.bridge(planner_only, "planner", "gemini")
        flags = lambda: {m["seat"]: m["builder"] for m in self.request("POST", "/api/call/read", {}, browser_only)[2]["members"]}
        self.assertEqual(flags(), {1: True, 2: False, 3: False})
        with closing(sqlite3.connect(self.db.with_name(self.db.name + ".auth.sqlite3"))) as db, db:
            db.execute("UPDATE sessions SET expires=? WHERE seat=1 AND kind='bridge'", (time.time() - 1,))
        self.assertEqual(flags(), {1: False, 2: False, 3: False})  # an expired CLI session no longer counts

    def test_profile_rename_and_members_require_current_session(self):
        self.hub.engine = Engine(self.db)
        host = self.local_headers(**self.admin_cookie(self.hub.auth.admin_code()))
        first = self.pair(1, "첫 팀원")
        other = self.pair(2, "둘째 팀원")
        bridge, _ = self.bridge(first)
        auth = self.hub.auth
        pending = {"invite": auth.invite(), "name": "비공개 예약자", "seat": 3}
        self.assertEqual(self.request("POST", "/api/join", pending)[0], 201)

        update = {"name": "  수정한 팀원  "}
        self.assertEqual(self.request("POST", "/api/profile-name", update)[0], 401)
        self.assertEqual(self.request("POST", "/api/profile-name", update, host)[0], 403)
        self.assertEqual(self.request("POST", "/api/profile-name", update, bridge)[0], 403)
        self.assertEqual(self.request("POST", "/api/profile-name", {"name": "\n"}, first)[0], 400)
        self.assertEqual(self.request("POST", "/api/profile-name", update, first)[0], 200)
        expected = [{"seat": 1, "name": "수정한 팀원", "builder": True}, {"seat": 2, "name": "둘째 팀원", "builder": False}]
        for cookie in (first, other, host):
            status, _, read = self.request("POST", "/api/call/read", {}, cookie)
            self.assertEqual((status, read["members"]), (200, expected))
        self.assertEqual(self.request("POST", "/api/call/read", {}, bridge, browser=False)[2]["members"], expected)
        for cookie, name in ((first, "수정한 팀원"), (other, "둘째 팀원"), (host, "운영자")):
            self.assertEqual(self.request("GET", "/api/session", headers=cookie)[2]["name"], name)

        auth.revoke(1, self.hub.engine.revoke)
        self.assertEqual(self.request("POST", "/api/call/read", {}, other)[2]["members"], expected[1:])
        for cookie in (None, first):
            denied = self.request("POST", "/api/call/read", {}, cookie)
            self.assertEqual((denied[0], denied[2]), (401, {"error": "authentication_required"}))
        self.assertEqual(self.request("POST", "/api/profile-name", update, first)[0], 401)
        expired = auth.clock() + BROWSER_SECONDS
        auth.clock = lambda: expired
        self.assertEqual(self.request("POST", "/api/call/read", {}, other)[0], 401)

    def test_origin_host_and_calls(self):
        self.assertEqual(self.request("GET", "/api/session", headers={"Host": "other.test"})[0], 421)
        self.assertEqual(self.request("POST", "/api/join", {}, browser=False)[0], 403)
        self.assertEqual(self.request("POST", "/api/join", {}, {"Origin": "https://other.test"})[0], 403)
        self.assertEqual(self.request("POST", "/api/bridge-exchange", {}, {"Sec-Fetch-Site": "cross-site"}, browser=False)[0], 403)
        self.assertEqual(self.request("POST", "/api/join", {}, {"Content-Length": str(MAX_BODY + 1)})[0], 413)
        cookie = self.pair(2, "B")
        self.assertEqual(self.request("POST", "/api/bridge-code", {"role": "main", "provider": "claude"}, cookie)[0], 400)
        self.assertEqual(self.request("POST", "/api/call/state", {}, cookie, browser=False)[0], 403)
        bridge, _ = self.bridge(cookie, "reviewer", "claude")
        self.assertEqual(self.request("POST", "/api/call/state", {}, {**bridge, "Origin": "https://other.test"})[0], 403)
        self.assertEqual(self.request("POST", "/api/call/artifact_get", {}, bridge, browser=False)[2]["provider"], "claude")
        self.assertEqual(self.artifacts.calls, ["artifact_get"])
        self.assertEqual(self.request("POST", "/api/call/post", {}, cookie)[0], 403)
        self.assertEqual(self.request("POST", "/api/call/submit", {}, bridge, browser=False)[2], {"error": "artifact_required"})
        self.assertEqual(self.request("POST", "/api/call/candidate", {"allowed": True}, bridge, browser=False)[2]["data"], {"checked": True})
        self.assertEqual(self.engine.calls, ["candidate"])

    def test_expired_pair(self):
        clock = [1000]
        self.hub.auth.clock = lambda: clock[0]
        local = Auth(self.db, clock=lambda: clock[0])
        token = local.invite(1)
        _, _, pair = self.request("POST", "/api/join", {"invite": token, "name": "A"})
        clock[0] += REQUEST_SECONDS
        self.assertEqual(local.pending(), [])
        self.assertEqual(self.request("POST", "/api/exchange", pair)[0], 403)

    def test_revoke_keeps_credentials_invalid_when_engine_cleanup_fails(self):
        cookie = self.pair(2, "B")
        bridge, _ = self.bridge(cookie)

        def fail(_seat):
            raise OSError("database unavailable")

        local = Auth(self.db)
        with self.assertRaisesRegex(AuthError, "seat_revoked_engine_cleanup_failed"):
            local.revoke(2, fail)
        self.assertEqual(self.request("POST", "/api/call/state", {}, bridge, browser=False)[0], 401)
        self.assertFalse(self.request("GET", "/api/session", headers=cookie)[2]["authenticated"])
        with self.assertRaisesRegex(AuthError, "seat_cleanup_required"):
            local.invite(2)
        local.revoke(2, self.engine.revoke)
        self.assertTrue(local.invite(2))

    def test_host_stop_with_real_backend(self):
        self.hub.engine = Engine(self.db)
        self.hub.artifacts = Artifacts(self.db)
        outside = self.pair(1, "A")
        coordinator = self.pair(4, "D")
        start = {"request_id": "start", "topic": "테스트"}
        builder, _ = self.bridge(outside)
        self.assertEqual(self.request("POST", "/api/call/start", start, builder, browser=False)[0], 403)
        status, _, run = self.request("POST", "/api/call/start", start, coordinator)
        self.assertEqual(status, 200)
        command = ["--db", str(self.db), "stop", str(run["run_id"])]
        out = StringIO()
        with redirect_stdout(out):
            self.assertEqual(main(command), 0)
        self.assertEqual(json.loads(out.getvalue())["stage"], "cancelled")
        read = self.request("POST", "/api/call/read", {}, coordinator)[2]
        self.assertEqual((read["events"][-1]["seat"], read["events"][-1]["role"]), (0, "host"))
        stale = {"request_id": "late", "run_id": run["run_id"], "kind": "proposal"}
        main_client, _ = self.bridge(outside, "main", "gemini")
        self.assertEqual(self.request("POST", "/api/call/post", stale, main_client, browser=False)[0], 409)


class LanHubTest(unittest.TestCase):
    ip = "192.168.90.12"

    def setUp(self):
        temporary = self.enterContext(tempfile.TemporaryDirectory(prefix="agent-room-lan-test-"))
        self.db = Path(temporary) / "room.db"
        original_init = ThreadingHTTPServer.__init__

        def bind_loopback(hub, address, handler):
            self.assertEqual(address, (self.ip, 0))
            original_init(hub, ("127.0.0.1", address[1]), handler)

        # Exercise real HTTP without opening a LAN socket on the test machine.
        with patch.object(ThreadingHTTPServer, "__init__", bind_loopback):
            self.hub = Hub(self.db, None, 0, Backend(), Backend(), lan_ip=self.ip)
        original_get_request = self.hub.get_request
        self.peer_ip = "100.64.4.32"

        def observed_lan_peer():
            connection, (_, port) = original_get_request()
            return connection, (self.peer_ip, port)

        self.hub.get_request = observed_lan_peer
        self.host = f"{self.ip}:{self.hub.server_port}"
        self.origin = f"http://{self.host}"
        self.worker = threading.Thread(target=self.hub.serve_forever, args=(0.02,))
        self.worker.start()
        self.addCleanup(self.stop)

    def stop(self):
        self.hub.shutdown()
        self.worker.join(timeout=2)
        self.hub.server_close()
        self.assertFalse(self.worker.is_alive())

    def request(self, method, path, body=None, **headers):
        with closing(http.client.HTTPConnection("127.0.0.1", self.hub.server_port, timeout=3)) as conn:
            headers = {"Host": self.host, **headers}
            if body is not None:
                headers["Content-Type"] = "application/json"
            conn.request(method, path, None if body is None else json.dumps(body), headers)
            response = conn.getresponse()
            return response.status, dict(response.getheaders()), json.loads(response.read())

    def test_peer_and_bind_validation_exclude_non_lan_addresses(self):
        for ipv4 in ("10.2.3.4", "172.31.0.5", self.ip, "100.127.254.9"):
            self.assertEqual(lan_ipv4(ipv4), ipv4)
        for ipv4 in ("0.0.0.0", "127.0.0.1", "169.254.1.10", "8.8.8.8", "172.15.0.1", "100.128.0.1",
                     "::1", "192.168.90.012", "localhost", 123):
            with self.subTest(ipv4=ipv4), self.assertRaises(ValueError):
                Hub(self.db, None, 0, Backend(), Backend(), lan_ip=ipv4)
        self.peer_ip = "8.8.8.8"
        self.assertEqual(self.request("GET", "/api/session")[2], {"error": "lan_peer_forbidden"})

    def test_lan_join_is_independent_of_public_origin_and_uses_browser_auth(self):
        with closing(sqlite3.connect(self.db)) as db, db:
            save_team_origin(db, "https://another.example.org")
        self.assertEqual(self.hub.request_origin(), self.origin)
        auth = self.hub.auth
        invite = auth.invite(2, preapproved=True)
        join = {"invite": invite, "name": "LAN 팀원", "seat": 2}
        self.assertEqual(self.request("POST", "/api/join", join, Origin="https://another.example.org")[0], 403)
        status, _, registration = self.request("POST", "/api/join", join, Origin=self.origin)
        self.assertEqual(status, 201)
        self.assertTrue(registration.pop("preapproved"))
        status, headers, session = self.request("POST", "/api/exchange", registration, Origin=self.origin)
        self.assertEqual((status, session["seat"]), (200, 2))
        cookie = headers["Set-Cookie"]
        self.assertIn("; HttpOnly; SameSite=Strict;", cookie)
        self.assertNotIn("; Secure", cookie)
        self.assertEqual(self.request("GET", "/api/session", Cookie=cookie.split(";", 1)[0])[2], session)

    def test_lan_refuses_admin_forwarding_and_unexpected_host(self):
        code = self.hub.auth.admin_code()
        token, _ = self.hub.auth.admin_entry({"code": code})
        admin_headers = {"Cookie": f"agent_room_admin={token}", "Origin": self.origin}
        self.assertEqual(self.request("GET", "/api/session", **admin_headers)[2], {"authenticated": False})
        for path in ("/api/admin-entry", "/api/team-origin", "/api/host-invite", "/api/host-revoke", "/api/host-stop"):
            self.assertEqual(self.request("POST", path, {}, **admin_headers)[2], {"error": "local_admin_only"})
        self.assertEqual(self.request("GET", "/api/session", Host=self.hub.local_host)[0], 421)
        for key in ("Forwarded", "X-Forwarded-For", "X-Real-IP", "Via"):
            self.assertEqual(self.request("GET", "/api/session", **{key: "127.0.0.1"})[0], 403)

    def test_mcp_only_routes_verified_methods_and_origins_to_adapter(self):
        self.assertEqual(self.request("POST", "/mcp", {}, Origin=self.origin)[0], 404)

        class Adapter:
            def handle(self, handler):
                if handler.command == "POST":
                    handler.read_json()
                handler.send_json(200, {"method": handler.command})

        self.hub.lan_mcp = Adapter()
        for method in ("GET", "POST", "DELETE"):
            body = {} if method == "POST" else None
            self.assertEqual(self.request(method, "/mcp", body)[2], {"method": method})
            self.assertEqual(self.request(method, "/mcp", body, Origin=self.origin)[2], {"method": method})
            self.assertEqual(self.request(method, "/mcp", body, Origin="https://other.example.org")[0], 403)
            self.assertEqual(self.request(method, "/mcp", body, **{"Sec-Fetch-Site": "cross-site"})[0], 403)
        self.assertEqual(self.request("DELETE", "/api/session")[0], 501)

    def test_registration_refreshes_heartbeat_and_cleanup_hides_url(self):
        origin = f"http://{self.ip}:7410"
        fake = Mock(lan_ip=self.ip, server_port=7410, origin=origin)

        def check_registration():
            self.assertEqual(active_lan_url(self.db), origin)
            if fake.handle_request.call_count == 1:
                legacy = Mock(lan_ip=None, server_port=7410)
                with self.assertRaisesRegex(ValueError, "팀 LAN 서버"):
                    serve_until_stopped(legacy, self.db)
            else:
                with closing(sqlite3.connect(self.db)) as db, db:
                    db.execute("UPDATE host_instances SET stopping=1 WHERE port=7410")

        fake.handle_request.side_effect = check_registration
        with (patch("server.socket.socket"),
              patch("server.time.monotonic", side_effect=[0, 1, 6, 6]),
              patch("team_lan_state.publish_lan", wraps=publish_lan) as publish):
            serve_until_stopped(fake, self.db)
        self.assertEqual(publish.call_count, 2)
        self.assertIsNone(active_lan_url(self.db))


if __name__ == "__main__":
    unittest.main()
