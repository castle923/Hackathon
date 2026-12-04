import argparse
from contextlib import closing
import ipaddress
from http.client import HTTPConnection
import json
import logging
import os
import re
import secrets
import socket
import sqlite3
import sys
import time
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from auth import Auth, AuthError, BROWSER_SECONDS, DEVICE_SECONDS, INVITE_SECONDS, SEATS


ROOT = Path(__file__).resolve().parent
STATIC = {"/": ("index.html", "text/html; charset=utf-8"),
          "/index.html": ("index.html", "text/html; charset=utf-8"),
          "/app.js": ("app.js", "text/javascript; charset=utf-8"),
          "/style.css": ("style.css", "text/css; charset=utf-8")}
COOKIE = "agent_room_session"
ADMIN_COOKIE = "agent_room_admin"
DEVICE_COOKIE = "agent_room_device"
MAX_BODY = 1024 * 1024
ADMIN_PORT = 8787
ARTIFACT_ACTIONS = {"artifact_put", "artifact_get", "candidate_build", "verify", "main_put"}
GUARDED_ACTIONS = {"submit", "candidate", "decide", "test_report"}
ACTION_PATH = re.compile(r"/api/call/([a-z][a-z_]{0,39})\Z")
TOKEN = re.compile(r"[A-Za-z0-9_-]{20,128}\Z")
LAN_RANGES = tuple(ipaddress.IPv4Network(network) for network in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10",
))


def lan_ipv4(value):
    try:
        if not isinstance(value, str):
            raise ValueError
        address = ipaddress.IPv4Address(value)
        if any(address in network for network in LAN_RANGES):
            return str(address)
    except ValueError:
        pass
    raise ValueError("팀 LAN에는 사설 IPv4 또는 100.64.0.0/10 주소를 사용하세요.")


def mobile_origin(origin):
    parsed = urlsplit(origin)
    host = (parsed.hostname or "").rstrip(".")
    if parsed.scheme != "https" or not host or host == "localhost" or host.endswith(".localhost"):
        return None
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return None if re.fullmatch(r"(?:0x[0-9a-f]+|[0-9]+)(?:\.(?:0x[0-9a-f]+|[0-9]+))*", host) else origin
    return None if ip.is_loopback or ip.is_unspecified else origin


def validate_origin(origin):
    parsed = urlsplit(origin)
    if (parsed.scheme not in {"https", "http"} or not parsed.hostname or parsed.username is not None
            or origin != f"{parsed.scheme}://{parsed.netloc}" or parsed.netloc != parsed.netloc.lower()
            or not re.fullmatch(r"[a-z0-9.-]+(?::[0-9]{1,5})?", parsed.netloc)):
        raise ValueError("origin must be a canonical HTTP(S) origin without a trailing slash")
    if parsed.port is not None and not 1 <= parsed.port <= 65535:
        raise ValueError("invalid origin port")
    if parsed.scheme == "http" and parsed.hostname not in {"localhost", "127.0.0.1"}:
        raise ValueError("HTTP origin is limited to loopback")
    return parsed


def team_origin(value):
    if isinstance(value, str):
        value = value.strip().lower()
        if not value:
            return None
        if re.fullmatch(r"https://[a-z0-9.-]+(?::[0-9]{1,5})?/?", value, re.ASCII):
            try:
                parsed = validate_origin(value.removesuffix("/"))
                host = parsed.hostname
                if len(host) <= 253 and all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                                            for label in host.split(".")):
                    port = f":{parsed.port}" if parsed.port not in (None, 443) else ""
                    origin = mobile_origin(f"https://{host}{port}")
                    if origin:
                        return origin
            except ValueError:
                pass
    raise AuthError("invalid_team_origin")


def ensure_room_settings(db):
    db.execute("""CREATE TABLE IF NOT EXISTS room_settings (
        id INTEGER PRIMARY KEY CHECK(id=1), team_origin TEXT, revision INTEGER NOT NULL)""")


def read_team_origin(db):
    return db.execute("SELECT team_origin, revision FROM room_settings WHERE id=1").fetchone() or (None, 0)


def save_team_origin(db, origin):
    db.execute("""INSERT INTO room_settings VALUES(1, ?, 1)
        ON CONFLICT(id) DO UPDATE SET team_origin=excluded.team_origin, revision=revision+1""", (origin,))


class Hub(ThreadingHTTPServer):
    daemon_threads = False
    team_only = False

    def __init__(self, db_path, origin, port, engine, artifacts, *, lan_ip=None):
        self.lan_ip = lan_ipv4(lan_ip) if lan_ip is not None else None
        self.lan_mcp = None
        if self.lan_ip is not None and origin is not None:
            raise ValueError("LAN 주소는 LAN 수신 IP와 포트에서 정해집니다.")
        if self.lan_ip is not None and port == ADMIN_PORT:
            raise ValueError(f"TCP {ADMIN_PORT}은 로컬 관리자 서버가 사용합니다.")
        parsed = validate_origin(origin) if origin is not None else None
        self.auth = Auth(db_path)
        self.db_path = db_path
        with closing(sqlite3.connect(db_path)) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS runner_presence (
                run_id INTEGER NOT NULL, seat INTEGER NOT NULL, role TEXT NOT NULL, provider TEXT NOT NULL,
                state TEXT NOT NULL, last_seen REAL NOT NULL, PRIMARY KEY(run_id,seat,role,provider))""")
            ensure_room_settings(db)
            self.startup_revision = read_team_origin(db)[1] if parsed else 0
        self.engine = engine
        self.artifacts = artifacts
        super().__init__((self.lan_ip or "127.0.0.1", port), Handler)
        self.local_origin = f"http://127.0.0.1:{self.server_port}"
        self.local_host = f"127.0.0.1:{self.server_port}"
        self.host_header = parsed.netloc if parsed else self.local_host
        self.origin = origin if parsed else self.local_origin
        if self.lan_ip is not None:
            self.host_header = f"{self.lan_ip}:{self.server_port}" if self.server_port != 80 else self.lan_ip
            self.origin = f"http://{self.host_header}"

    def request_origin(self):
        if self.lan_ip is not None:
            return self.origin
        with closing(sqlite3.connect(self.db_path)) as db:
            origin, revision = read_team_origin(db)
        # An explicit startup origin takes precedence until a new setting is saved.
        if revision <= self.startup_revision:
            return self.origin
        return origin or self.local_origin


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(12)
        super().setup()

    def log_message(self, _message, *args):
        pass

    def send_error(self, code, message=None, explain=None):
        self.send_json(code, {"error": "http_error"})

    def send_data(self, status, data, content_type, cookie=None, cookie_name=COOKIE, device=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        if cookie:
            flags = f"{cookie_name}={cookie}; Path=/; HttpOnly; SameSite=Strict; Max-Age={BROWSER_SECONDS}"
            self.send_header("Set-Cookie", flags + ("; Secure" if self.request_origin.startswith("https://") and not self.local_request() else ""))
        if device:
            flags = f"{DEVICE_COOKIE}={device}; Path=/; HttpOnly; SameSite=Strict; Max-Age={DEVICE_SECONDS}"
            self.send_header("Set-Cookie", flags + ("; Secure" if self.request_origin.startswith("https://") and not self.local_request() else ""))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def send_json(self, status, body, cookie=None, cookie_name=COOKIE, device=None):
        data = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self.send_data(status, data, "application/json; charset=utf-8", cookie, cookie_name, device)

    def single_header(self, key):
        values = self.headers.get_all(key, [])
        if len(values) > 1:
            raise AuthError("ambiguous_header")
        return values[0] if values else None

    def read_body(self):
        if self.single_header("Transfer-Encoding") is not None:
            raise AuthError("unsupported_transfer_encoding")
        kind = self.single_header("Content-Type") or ""
        if kind.split(";", 1)[0].strip().lower() != "application/json":
            raise AuthError("json_required", 415)
        content_length = self.single_header("Content-Length") or ""
        if not re.fullmatch(r"[0-9]{1,10}", content_length):
            raise AuthError("invalid_content_length")
        length = int(content_length)
        if length > MAX_BODY:
            raise AuthError("body_too_large", 413)
        payload = self.rfile.read(length)
        self.body_read = True
        if len(payload) != length:
            raise AuthError("json_object_required")
        return payload

    def read_json(self):
        payload = self.read_body()
        try:
            data = json.loads(payload.decode("utf-8"), parse_constant=bad_constant)
        except (ValueError, RecursionError) as error:
            raise AuthError("invalid_json") from error
        if not isinstance(data, dict):
            raise AuthError("json_object_required")
        return data

    def drain_rejected_request(self):
        # Read a bounded POST before closing so Windows can deliver the rejection.
        if self.command != "POST" or getattr(self, "body_read", False):
            return
        lengths = self.headers.get_all("Content-Length", [])
        if len(lengths) == 1 and re.fullmatch(r"[0-9]{1,10}", lengths[0]) and int(lengths[0]):
            self.request.settimeout(0.25)
            try:
                self.rfile.read1(min(int(lengths[0]), 8192))
            except OSError:
                pass

    def browser_token(self, name=COOKIE):
        cookie = SimpleCookie()
        try:
            cookie.load(self.single_header("Cookie") or "")
        except CookieError:
            return None
        value = cookie[name].value if name in cookie else None
        return value if value and TOKEN.fullmatch(value) else None

    def bridge_token(self):
        authorization = self.single_header("Authorization")
        if authorization is None:
            return None
        scheme, _, token = authorization.partition(" ")
        if scheme.lower() != "bearer" or not TOKEN.fullmatch(token):
            raise AuthError("invalid_authorization", 401)
        return token

    def check_origin(self, *, cli=False):
        origin = self.single_header("Origin")
        if origin == self.request_origin or (self.local_request() and origin == self.server.local_origin):
            return
        if cli and origin is None and self.single_header("Sec-Fetch-Site") is None:
            return
        raise AuthError("origin_forbidden", 403)

    def forwarded_request(self):
        return any(key.lower() == "forwarded" or key.lower().startswith("x-forwarded-") for key in self.headers.keys())

    def local_request(self):
        return (not self.server.team_only and self.server.lan_ip is None and self.client_address[0] == "127.0.0.1"
                and (self.single_header("Host") or "").lower() == self.server.local_host and not self.forwarded_request())

    def check_lan_peer(self):
        try:
            lan_ipv4(self.client_address[0])
        except ValueError:
            raise AuthError("lan_peer_forbidden", 403) from None
        if self.forwarded_request() or self.single_header("Via") is not None or self.single_header("X-Real-IP") is not None:
            raise AuthError("lan_peer_forbidden", 403)

    def browser_actor(self, conn):
        if self.local_request():
            admin = self.server.auth.admin_actor(conn, self.browser_token(ADMIN_COOKIE))
            if admin:
                origin = self.single_header("Origin")
                site = self.single_header("Sec-Fetch-Site")
                if (origin is not None and origin != self.server.local_origin) or (site is not None and site not in ("same-origin", "none")):
                    raise AuthError("local_admin_only", 403)
                return admin
        return self.server.auth.actor(conn, self.browser_token(), "browser")

    def host_connection_details(self, body):
        from team_lan_state import active_lan_url

        body["mobile_url"] = mobile_origin(self.request_origin)
        if url := active_lan_url(self.server.db_path):
            body["lan_url"] = url

    def do_GET(self):
        self.dispatch(self.get)

    def do_HEAD(self):
        self.dispatch(self.get)

    def do_POST(self):
        self.dispatch(self.post)

    def do_DELETE(self):
        if self.server.lan_ip is None:
            self.send_error(501)
        else:
            self.dispatch(None)

    def dispatch(self, run):
        try:
            self.request_origin = self.server.request_origin()
            if self.request_origin is None:
                raise AuthError("origin_unavailable", 503)
            configured_host = self.request_origin.split("://", 1)[1]
            if self.server.lan_ip is not None:
                self.check_lan_peer()
            if not self.local_request() and (
                    configured_host == self.server.local_host or (self.single_header("Host") or "").lower() != configured_host):
                raise AuthError("host_forbidden", 421)
            if self.server.team_only and self.single_header("Origin") not in (None, self.request_origin):
                raise AuthError("origin_forbidden", 403)
            path = urlsplit(self.path).path
            if self.server.lan_ip is not None and path == "/mcp" and self.command in {"GET", "POST", "DELETE"}:
                self.check_origin(cli=True)
                if self.server.lan_mcp is None:
                    raise AuthError("not_found", 404)
                self.server.lan_mcp.handle(self)
            elif run is not None:
                run(path)
            else:
                self.send_error(501)
        except AuthError as error:
            self.drain_rejected_request()
            try:
                self.send_json(error.status, {"error": str(error)})
            except (ConnectionError, TimeoutError):
                return
        except (ConnectionError, TimeoutError):
            return
        except Exception as error:
            # Report the exception type without logging the user request or credentials.
            logging.error("Hub request failed (%s)", type(error).__name__)
            self.send_json(500, {"error": "internal_error"})

    def get(self, path):
        release = re.fullmatch(r"/api/releases/([1-9][0-9]{0,12})/([0-9a-f]{64})\.zip", path)
        if release:
            with self.server.auth.transaction() as conn:
                if not self.browser_actor(conn):
                    raise AuthError("authentication_required", 401)
                try:
                    payload = self.server.artifacts.release_zip(int(release[1]), release[2])
                except ValueError as error:
                    raise AuthError(str(error), 404) from error
            self.send_data(200, payload, "application/zip")
            return
        submission = re.fullmatch(r"/api/submissions/([1-9][0-9]{0,12})/([1-9][0-9]{0,12})\.zip", path)
        if submission:
            with self.server.auth.transaction() as conn:
                if not self.browser_actor(conn):
                    raise AuthError("authentication_required", 401)
            try:
                payload = self.server.artifacts.submission_zip(int(submission[1]), int(submission[2]))
            except ValueError as error:
                raise AuthError(str(error), 404) from error
            self.send_data(200, payload, "application/zip")
            return
        if path == "/api/session":
            with self.server.auth.transaction() as conn:
                actor = self.browser_actor(conn)
                body = session_body(actor)
                if actor and actor["role"] == "host" and self.local_request():
                    self.host_connection_details(body)
            if not actor:
                token, device, session = self.server.auth.resume(self.browser_token(DEVICE_COOKIE))
                if token:
                    self.send_json(200, session, token, device=device)
                    return
            self.send_json(200, body)
            return
        entry = STATIC.get(path)
        if entry:
            name, content_type = entry
            file = ROOT / name
            if not file.is_file():
                file = ROOT / "static" / name
            if file.is_file():
                self.send_data(200, file.read_bytes(), content_type)
                return
        raise AuthError("not_found", 404)

    def post(self, path):
        auth = self.server.auth
        if path in {"/api/admin-entry", "/api/team-origin", "/api/host-invite", "/api/host-revoke", "/api/host-main-code", "/api/host-hide", "/api/host-stop"}:
            if not self.local_request() or self.single_header("Origin") != self.server.local_origin:
                raise AuthError("local_admin_only", 403)
            data = self.read_json()
            if path == "/api/admin-entry":
                token, session = auth.admin_entry(data)
                self.host_connection_details(session)
                self.send_json(200, session, token, ADMIN_COOKIE)
            elif path == "/api/host-invite":
                if self.single_header("Authorization") is not None:
                    raise AuthError("local_admin_only", 403)
                with auth.transaction() as conn:
                    actor = self.browser_actor(conn)
                    if not actor or actor["role"] != "host":
                        raise AuthError("local_admin_only", 403)
                    if data:
                        raise AuthError("invalid_host_invite")
                    invite = auth.issue_invite(conn, preapproved=True)
                self.send_json(201, {"invite": invite, "expires_in": INVITE_SECONDS})
            elif path == "/api/host-revoke":
                if self.single_header("Authorization") is not None:
                    raise AuthError("local_admin_only", 403)
                with auth.transaction() as conn:
                    actor = self.browser_actor(conn)
                    if not actor or actor["role"] != "host":
                        raise AuthError("local_admin_only", 403)
                seat = data.get("seat")
                if set(data) != {"seat"} or type(seat) is not int or seat not in (0, *SEATS):
                    raise AuthError("invalid_seat")
                self.send_json(200, auth.revoke_main(self.server.engine.revoke) if seat == 0
                               else auth.revoke(seat, self.server.engine.revoke))
            elif path == "/api/host-hide":
                if self.single_header("Authorization") is not None:
                    raise AuthError("local_admin_only", 403)
                with auth.transaction() as conn:
                    actor = self.browser_actor(conn)
                    if not actor or actor["role"] != "host":
                        raise AuthError("local_admin_only", 403)
                if set(data) != {"run_id", "hidden"}:
                    raise AuthError("invalid_run")
                try:
                    self.send_json(200, self.server.engine.set_hidden(data["run_id"], data["hidden"]))
                except ValueError:
                    raise AuthError("invalid_run") from None
            elif path == "/api/host-stop":
                if self.single_header("Authorization") is not None:
                    raise AuthError("local_admin_only", 403)
                with auth.transaction() as conn:
                    actor = self.browser_actor(conn)
                    if not actor or actor["role"] != "host":
                        raise AuthError("local_admin_only", 403)
                if set(data) != {"run_id"}:
                    raise AuthError("invalid_run")
                try:
                    self.send_json(200, self.server.engine.stop(data["run_id"]))
                except ValueError:
                    raise AuthError("invalid_run") from None
                except RuntimeError:
                    raise AuthError("run_closed", 409) from None
            elif path == "/api/host-main-code":
                if self.single_header("Authorization") is not None:
                    raise AuthError("local_admin_only", 403)
                with auth.transaction() as conn:
                    actor = self.browser_actor(conn)
                    if not actor or actor["role"] != "host":
                        raise AuthError("local_admin_only", 403)
                    if set(data) != {"provider"}:
                        raise AuthError("invalid_bridge_role_provider")
                    issued = auth.main_code(conn, data["provider"])
                self.send_json(201, issued)
            else:
                with auth.transaction() as conn:
                    actor = self.browser_actor(conn)
                    if not actor or actor["role"] != "host":
                        raise AuthError("local_admin_only", 403)
                    origin = team_origin(data.get("origin"))
                    with closing(sqlite3.connect(self.server.db_path)) as db, db:
                        save_team_origin(db, origin)
                self.send_json(200, {"mobile_url": origin})
            return
        if path == "/api/bridge-exchange":
            self.check_origin(cli=True)
            self.send_json(200, auth.bridge_exchange(self.read_json()))
            return
        action = ACTION_PATH.fullmatch(path)
        token = self.bridge_token() if action else None
        self.check_origin(cli=bool(token))
        if path == "/api/join":
            self.send_json(201, auth.join(self.read_json()))
        elif path == "/api/seat-options":
            self.send_json(200, auth.seat_options(self.read_json()))
        elif path == "/api/exchange":
            data = self.read_json()
            cookie, session = auth.exchange(data)
            if session:
                self.send_json(200, session, cookie, device=auth.issue_device(session["seat"], data["request_id"]))
            else:
                self.send_json(202, {"status": "pending"})
        elif path == "/api/profile-name":
            if self.single_header("Authorization") is not None:
                raise AuthError("profile_name_forbidden", 403)
            data = self.read_json()
            with auth.transaction() as conn:
                actor = self.browser_actor(conn)
                if not actor:
                    raise AuthError("authentication_required", 401)
                if actor["role"] == "host":
                    raise AuthError("profile_name_forbidden", 403)
                body = session_body(auth.profile_name(conn, actor, data))
            self.send_json(200, body)
        elif path == "/api/leave":
            # A member leaves on their own: same cleanup as the host taking the seat back.
            if self.single_header("Authorization") is not None:
                raise AuthError("leave_forbidden", 403)
            if self.read_json():
                raise AuthError("invalid_leave")
            with auth.transaction() as conn:
                actor = self.browser_actor(conn)
                if not actor:
                    raise AuthError("authentication_required", 401)
                if actor["role"] == "host" or actor["seat"] not in SEATS:
                    raise AuthError("leave_forbidden", 403)
                seat = actor["seat"]
            self.send_json(200, auth.revoke(seat, self.server.engine.revoke))
        elif path == "/api/bridge-code" or action:
            data = self.read_json()
            with auth.transaction() as conn:
                actor = auth.actor(conn, token, "bridge") if token else self.browser_actor(conn)
                if not actor:
                    raise AuthError("authentication_required", 401)
                if path == "/api/bridge-code":
                    if actor["seat"] == 0:
                        raise AuthError("host_bridge_forbidden", 403)
                    status, body = 201, auth.bridge_code(conn, actor, data)
                else:
                    operation = action.group(1)
                    host_answer = not token and actor["role"] == "host" and operation == "answer"
                    if not token and not host_answer and operation not in {"start", "read", "artifact_get"}:
                        raise AuthError("bridge_role_required", 403)
                    if not token and operation == "start" and actor["role"] == "main":
                        actor = {**actor, "role": "planner"}
                    status, body = 200, self.backend_call(actor, operation, data)
                    if operation == "read":
                        body["members"] = auth.members(conn)
            self.send_json(status, body)
        else:
            raise AuthError("not_found", 404)

    def backend_call(self, actor, action, data):
        args = (actor["seat"], actor["role"], actor["provider"], action)
        try:
            if action == "runner_presence":
                run = data.get("run_id")
                state = data.get("state")
                if type(run) is not int or run < 1 or state not in ("idle", "running", "stopping", "error", "limited"):
                    raise ValueError("러너 실행 번호와 상태를 확인하세요.")
                with closing(sqlite3.connect(self.server.db_path)) as db, db:
                    if not db.execute("SELECT 1 FROM runs WHERE id=?", (run,)).fetchone():
                        raise ValueError("실행을 찾을 수 없습니다.")
                    now = time.time()
                    db.execute("""INSERT INTO runner_presence VALUES(?,?,?,?,?,?)
                        ON CONFLICT(run_id,seat,role,provider) DO UPDATE SET state=excluded.state,last_seen=excluded.last_seen""",
                        (run, actor["seat"], actor["role"], actor["provider"], state, now))
                return {"run_id": run, "state": state, "last_seen": now}
            if action in ARTIFACT_ACTIONS:
                return self.server.artifacts.call(*args, data)
            if action in GUARDED_ACTIONS:
                return self.server.engine.call(*args, data, guard=self.server.artifacts.guard)
            result = self.server.engine.call(*args, data)
            if action == "read" and "runs" in result:
                from git_delivery import delivery_status
                with closing(sqlite3.connect(self.server.db_path)) as db:
                    db.row_factory = sqlite3.Row
                    has_publications = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='publications'").fetchone()
                    published = {row["run_id"]: dict(row) for row in db.execute("SELECT * FROM publications")} if has_publications else {}
                for run in result["runs"]:
                    run["git"] = delivery_status(self.server.db_path, run["id"])
                    if run["git"] is None and run["id"] in published:
                        p = published[run["id"]]
                        run["git"] = {"target": "main " + (p["folder"] or ""), "state": p["state"], "merge_commit": p["merge_commit"],
                                      "error": p["error"], "pr_url": p["pr_url"]}
                with closing(sqlite3.connect(self.server.db_path)) as db:
                    db.row_factory = sqlite3.Row
                    query = "SELECT * FROM runner_presence"
                    params = ()
                    if data.get("run_id") is not None:
                        query += " WHERE run_id=?"
                        params = (data["run_id"],)
                    result["runners"] = [dict(row) for row in db.execute(query, params)]
            return result
        except PermissionError as error:
            raise AuthError(str(error), 403) from error
        except RuntimeError as error:
            raise AuthError(str(error), 409) from error
        except ValueError as error:
            raise AuthError(str(error)) from error


def bad_constant(value):
    raise ValueError(f"non-JSON constant {value}")


def session_body(actor):
    if not actor:
        return {"authenticated": False}
    return {"authenticated": True, **{key: actor[key] for key in ("seat", "name", "role", "provider")}}


def registered_host_pid(db_path, port):
    if not db_path.is_file():
        return None
    with closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True, timeout=3)) as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='host_instances' AND type='table'").fetchone():
            row = db.execute("SELECT pid FROM host_instances WHERE port=? AND stopping=0", (port,)).fetchone()
            if row:
                return row[0]
    return None


def open_admin(db_path, port, *, expected_pid=None):
    import webbrowser

    if not 1 <= port <= 65535 or not db_path.is_file():
        raise ValueError("이 프로젝트의 호스트를 먼저 시작하세요.")
    pid = registered_host_pid(db_path, port)
    if pid is None or (expected_pid is not None and expected_pid != pid):
        raise ValueError("이 DB와 포트에 연결된 협업방 호스트가 없습니다.")
    with closing(HTTPConnection("127.0.0.1", port, timeout=3)) as client:
        client.request("GET", "/api/session")
        response = client.getresponse()
        if response.status != 200 or json.loads(response.read(512)).get("authenticated") is not False:
            raise ValueError("호스트의 입장 페이지를 확인할 수 없습니다.")
    code = Auth(db_path).admin_code()
    if not webbrowser.open(f"http://127.0.0.1:{port}/#admin={code}", new=2):
        raise ValueError("기본 브라우저를 열 수 없습니다. admin-code로 새 코드를 발급해 주세요.")


def serve_until_stopped(hub, path):
    from team_lan_state import active_lan_url, publish_lan

    instance = secrets.token_hex(16)
    with closing(sqlite3.connect(path, timeout=10, isolation_level=None)) as db:
        db.execute("CREATE TABLE IF NOT EXISTS host_instances(port INTEGER PRIMARY KEY, instance TEXT, pid INTEGER, started REAL, stopping INTEGER)")
        lan = hub.lan_ip is not None
        # Windows may allow the loopback and LAN addresses to listen on the same TCP port.
        with db:
            db.execute("BEGIN IMMEDIATE")
            existing_lan = active_lan_url(path)
            if existing_lan and (urlsplit(existing_lan).port or 80) == hub.server_port:
                raise ValueError("이 포트를 이미 실행 중인 팀 LAN 서버가 사용합니다.")
            if lan:
                try:
                    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
                        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                            probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                        probe.bind(("127.0.0.1", hub.server_port))
                except OSError as error:
                    raise ValueError("같은 포트에서 로컬 서버가 실행 중입니다. 별도의 LAN 포트를 사용하세요.") from error
            db.execute("INSERT OR REPLACE INTO host_instances VALUES(?,?,?,?,0)", (hub.server_port,instance,os.getpid(),time.time()))
            if lan:
                publish_lan(db, hub.origin, os.getpid(), time.time())
        next_heartbeat = time.monotonic() + 5
        hub.timeout = 0.5
        try:
            while db.execute("SELECT 1 FROM host_instances WHERE port=? AND instance=? AND stopping=0",
                             (hub.server_port,instance)).fetchone():
                if lan and time.monotonic() >= next_heartbeat:
                    publish_lan(db, hub.origin, os.getpid(), time.time())
                    next_heartbeat = time.monotonic() + 5
                hub.handle_request()
        finally:
            db.execute("DELETE FROM host_instances WHERE port=? AND instance=?", (hub.server_port,instance))


def main(argv=None):
    parser = argparse.ArgumentParser(description="Private collaboration room hub and local seat administration")
    parser.add_argument("--db", required=True, type=lambda path: Path(path).resolve())
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve")
    serve.add_argument("--port", default=ADMIN_PORT, type=int)
    serve.add_argument("--origin")
    settings = commands.add_parser("team-origin", help="get or change the saved team HTTPS origin")
    setting = settings.add_mutually_exclusive_group()
    setting.add_argument("url", nargs="?")
    setting.add_argument("--clear", action="store_true")
    invite = commands.add_parser("invite")
    invite.add_argument("seat", nargs="?", default="any",
                        type=lambda seat: seat if seat == "any" else int(seat),
                        choices=("any", *SEATS))
    invite.add_argument("--preapproved", action="store_true",
                        help="allow the invite holder to join without a separate approval code")
    commands.add_parser("revoke").add_argument("seat", type=int, choices=SEATS)
    commands.add_parser("pending")
    admin = commands.add_parser("admin-code")
    admin.add_argument("--open", action="store_true", help="open the local administrator dashboard in the default browser")
    admin.add_argument("--port", type=int, default=ADMIN_PORT)
    approve = commands.add_parser("approve")
    approve.add_argument("request_id")
    approve.add_argument("code")
    commands.add_parser("stop").add_argument("run_id", type=int)
    commands.add_parser("stop-host").add_argument("--port",type=int,default=ADMIN_PORT)
    args = parser.parse_args(argv)

    try:
        if args.command == "serve":
            from artifacts import Artifacts
            from engine import Engine

            if not 1 <= args.port <= 65535:
                parser.error("--port must be between 1 and 65535")
            with Hub(args.db, args.origin, args.port, Engine(args.db), Artifacts(args.db)) as hub:
                print(f"Listening on 127.0.0.1:{args.port} for {hub.request_origin()}", flush=True)
                serve_until_stopped(hub, args.db)
        elif args.command == "team-origin":
            origin = None
            if args.clear or args.url is not None:
                origin = team_origin("" if args.clear else args.url)
                with closing(sqlite3.connect(args.db)) as db, db:
                    ensure_room_settings(db)
                    save_team_origin(db, origin)
            elif args.db.is_file():
                with closing(sqlite3.connect(args.db.as_uri() + "?mode=ro", uri=True)) as db:
                    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='room_settings'").fetchone():
                        origin = read_team_origin(db)[0]
            print(json.dumps({"mobile_url": origin}))
        elif args.command == "admin-code" and args.open:
            open_admin(args.db, args.port)
        elif args.command == "stop-host":
            if not args.db.is_file():
                raise ValueError("실행 중인 호스트 DB가 없습니다.")
            with closing(sqlite3.connect(args.db,timeout=10,isolation_level=None)) as db:
                if not db.execute("SELECT 1 FROM sqlite_master WHERE name='host_instances'").fetchone() or not db.execute(
                    "UPDATE host_instances SET stopping=1 WHERE port=?", (args.port,)).rowcount:
                    raise ValueError("해당 포트에 등록된 작업실 호스트가 없습니다.")
            print("호스트 종료를 요청했습니다.")
        else:
            auth = Auth(args.db)
            if args.command == "invite":
                print(auth.invite(None if args.seat == "any" else args.seat, preapproved=args.preapproved))
                return 0
            if args.command == "admin-code":
                print(auth.admin_code())
                return 0
            if args.command == "pending":
                result = auth.pending()
            elif args.command == "approve":
                result = auth.approve(args.request_id, args.code)
            else:
                from engine import Engine

                if args.command == "stop":
                    with auth.transaction():
                        result = Engine(args.db).stop(args.run_id)
                else:
                    result = auth.revoke(args.seat, lambda seat: Engine(args.db).revoke(seat))
            print(json.dumps(result, ensure_ascii=False))
    except (ValueError, OSError, RuntimeError, sqlite3.Error) as error:
        print(str(error), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
