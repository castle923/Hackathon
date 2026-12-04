import hashlib
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path


INVITE_SECONDS = 20 * 60
REQUEST_SECONDS = 10 * 60
BROWSER_SECONDS = 7 * 24 * 60 * 60
BRIDGE_CODE_SECONDS = 5 * 60
BRIDGE_SECONDS = 7 * 24 * 60 * 60
DEVICE_SECONDS = 30 * 24 * 60 * 60
ADMIN_CODE_SECONDS = 5 * 60
SEATS = range(1, 11)  # up to ten member seats (builders) besides the central main seat 0
MAIN_PROVIDERS = {"gemini", "codex", "claude"}
ROLES = {"main": {"gemini"}, "planner": {"gemini"}, "builder": {"codex", "claude"},
         "reviewer": {"codex", "claude"}, "tester": {"codex", "claude"}, "docs": {"codex", "claude"}}


class AuthError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def required_text(value, label, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise AuthError(f"invalid_{label}")
    if not value.isprintable():
        raise AuthError(f"invalid_{label}")
    return value.strip()


class Auth:
    def __init__(self, db_path, clock=time.time):
        self.path = Path(f"{db_path}.auth.sqlite3")
        self.clock = clock
        with self.transaction() as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS invites (
                digest TEXT PRIMARY KEY, seat INTEGER NOT NULL, expires REAL NOT NULL,
                used INTEGER NOT NULL DEFAULT 0, preapproved INTEGER NOT NULL DEFAULT 0)""")
            if not any(column["name"] == "preapproved" for column in conn.execute("PRAGMA table_info(invites)")):
                conn.execute("ALTER TABLE invites ADD COLUMN preapproved INTEGER NOT NULL DEFAULT 0")
            conn.execute("""CREATE TABLE IF NOT EXISTS registrations (
                request_id TEXT PRIMARY KEY, secret TEXT NOT NULL, code TEXT NOT NULL,
                seat INTEGER NOT NULL, name TEXT NOT NULL, expires REAL NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending')""")
            seats_sql = f"""CREATE TABLE IF NOT EXISTS {{}} (
                seat INTEGER PRIMARY KEY CHECK(seat BETWEEN 1 AND {SEATS[-1]}),
                request_id TEXT NOT NULL, name TEXT NOT NULL, active INTEGER NOT NULL)"""
            old = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='seats'").fetchone()
            if old and f"BETWEEN 1 AND {SEATS[-1]}" not in old["sql"]:
                # Rooms made for four seats: rebuild the table with the wider seat range, keeping every member.
                conn.execute(seats_sql.format("seats_wide"))
                conn.execute("INSERT INTO seats_wide SELECT seat,request_id,name,active FROM seats")
                conn.execute("DROP TABLE seats")
                conn.execute("ALTER TABLE seats_wide RENAME TO seats")
            conn.execute(seats_sql.format("seats"))
            conn.execute("""CREATE TABLE IF NOT EXISTS bridge_codes (
                digest TEXT PRIMARY KEY, seat INTEGER NOT NULL, request_id TEXT NOT NULL,
                role TEXT NOT NULL, provider TEXT NOT NULL, expires REAL NOT NULL)""")
            conn.execute("""CREATE TABLE IF NOT EXISTS sessions (
                digest TEXT PRIMARY KEY, seat INTEGER NOT NULL, request_id TEXT NOT NULL,
                kind TEXT NOT NULL, role TEXT NOT NULL, provider TEXT NOT NULL,
                expires REAL NOT NULL)""")
            conn.execute("CREATE TABLE IF NOT EXISTS admin_codes (digest TEXT PRIMARY KEY, expires REAL NOT NULL)")
            conn.execute("""CREATE TABLE IF NOT EXISTS devices (
                digest TEXT PRIMARY KEY, seat INTEGER NOT NULL, request_id TEXT NOT NULL, expires REAL NOT NULL)""")

    @contextmanager
    def transaction(self):
        # Separate auth DB serializes requests with host-local revocation across processes.
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                yield conn
        finally:
            conn.close()

    def invite(self, seat=None, *, preapproved=False):
        with self.transaction() as conn:
            return self.issue_invite(conn, seat, preapproved=preapproved)

    def issue_invite(self, conn, seat=None, *, preapproved=False):
        if seat is not None and (type(seat) is not int or seat not in SEATS):
            raise AuthError("invalid_seat")
        now = self.clock()
        if seat is not None:
            state = conn.execute("SELECT active FROM seats WHERE seat=?", (seat,)).fetchone()
            if state and state["active"] != 0:
                raise AuthError("seat_active" if state["active"] == 1 else "seat_cleanup_required", 409)
            if seat in self.locked_seats(conn, now):
                raise AuthError("seat_unavailable", 409)
            conn.execute("DELETE FROM invites WHERE seat=?", (seat,))
        conn.execute("DELETE FROM invites WHERE expires<=? OR used=1", (now,))
        token = secrets.token_urlsafe(32)
        # Seat 0 represents a flexible invite in the existing NOT NULL schema.
        conn.execute("INSERT INTO invites (digest,seat,expires,preapproved) VALUES (?,?,?,?)",
                     (digest(token), seat or 0, now + INVITE_SECONDS, int(preapproved)))
        return token

    def available_invite(self, conn, key, now):
        invite = conn.execute("SELECT seat,preapproved FROM invites WHERE digest=? AND used=0 AND expires>?",
                              (key, now)).fetchone()
        if not invite:
            raise AuthError("invite_unavailable", 403)
        return invite

    def locked_seats(self, conn, now):
        rows = conn.execute("SELECT seat FROM seats WHERE active!=0 UNION "
                            "SELECT seat FROM registrations WHERE status IN ('pending','approved') AND expires>?",
                            (now,))
        return {row["seat"] for row in rows}

    def seat_options(self, data):
        key = digest(required_text(data.get("invite"), "invite", 128))
        with self.transaction() as conn:
            now = self.clock()
            fixed_seat = self.available_invite(conn, key, now)["seat"] or None
            locked = self.locked_seats(conn, now)
            return {"fixed_seat": fixed_seat,
                    "seats": [{"seat": seat, "available": seat not in locked} for seat in SEATS]}

    def join(self, data):
        key = digest(required_text(data.get("invite"), "invite", 128))
        name = required_text(data.get("name"), "name", 80)
        with self.transaction() as conn:
            now = self.clock()
            invite = self.available_invite(conn, key, now)
            fixed_seat = invite["seat"] or None
            seat = data.get("seat", fixed_seat)
            if (type(seat) is not int or seat not in SEATS or
                    (fixed_seat is not None and seat != fixed_seat)):
                raise AuthError("invalid_seat")
            if seat in self.locked_seats(conn, now):
                raise AuthError("seat_unavailable", 409)
            request_id = secrets.token_urlsafe(16)
            secret = secrets.token_urlsafe(32)
            preapproved = bool(invite["preapproved"])
            code = None if preapproved else f"{secrets.randbelow(1_000_000):06d}"
            conn.execute("UPDATE invites SET used=1 WHERE digest=?", (key,))
            conn.execute("INSERT INTO registrations (request_id,secret,code,seat,name,expires,status) VALUES (?,?,?,?,?,?,?)",
                         (request_id, digest(secret), digest(request_id + code) if code else "", seat, name,
                          now + REQUEST_SECONDS, "approved" if preapproved else "pending"))
        registration = {"request_id": request_id, "secret": secret}
        return {**registration, "preapproved": True} if preapproved else {**registration, "code": code}

    def pending(self):
        with self.transaction() as conn:
            rows = conn.execute("SELECT request_id,seat,name,expires FROM registrations "
                                "WHERE status='pending' AND expires>? ORDER BY seat", (self.clock(),))
            return [dict(row) for row in rows]

    def approve(self, request_id, code):
        with self.transaction() as conn:
            row = conn.execute("SELECT * FROM registrations WHERE request_id=? AND expires>?",
                               (request_id, self.clock())).fetchone()
            if not row or row["status"] not in ("pending", "approved"):
                raise AuthError("request_unavailable", 404)
            if not secrets.compare_digest(row["code"], digest(request_id + code)):
                raise AuthError("invalid_confirmation_code", 403)
            conn.execute("UPDATE registrations SET status='approved' WHERE request_id=?", (request_id,))
            return {"seat": row["seat"], "status": "approved"}

    def exchange(self, data):
        request_id = required_text(data.get("request_id"), "request_id", 128)
        secret = required_text(data.get("secret"), "secret", 128)
        with self.transaction() as conn:
            now = self.clock()
            row = conn.execute("SELECT * FROM registrations WHERE request_id=? AND expires>?",
                               (request_id, now)).fetchone()
            if not row or not secrets.compare_digest(row["secret"], digest(secret)):
                raise AuthError("request_unavailable", 403)
            if row["status"] == "pending":
                return None, None
            if row["status"] != "approved":
                raise AuthError("request_unavailable", 403)
            seat = row["seat"]
            if conn.execute("SELECT 1 FROM seats WHERE seat=? AND active!=0", (seat,)).fetchone():
                raise AuthError("seat_unavailable", 409)
            conn.execute("UPDATE registrations SET status='exchanged' WHERE request_id=?", (request_id,))
            conn.execute("INSERT INTO seats VALUES (?,?,?,1) ON CONFLICT(seat) DO UPDATE "
                         "SET request_id=excluded.request_id,name=excluded.name,active=1",
                         (seat, request_id, row["name"]))
            token = self.new_session(conn, seat, request_id, "browser", "main", "gemini", now + BROWSER_SECONDS)
            return token, {"authenticated": True, "seat": seat, "name": row["name"],
                           "role": "main", "provider": "gemini"}

    def new_session(self, conn, seat, request_id, kind, role, provider, expires):
        conn.execute("DELETE FROM sessions WHERE seat=? AND kind=? AND role=? AND provider=?",
                     (seat, kind, role, provider))
        token = secrets.token_urlsafe(32)
        conn.execute("INSERT INTO sessions VALUES (?,?,?,?,?,?,?)",
                     (digest(token), seat, request_id, kind, role, provider, expires))
        return token

    def issue_device(self, seat, request_id):
        """Remember this browser for the seat it just joined so it can re-enter without a new invite."""
        with self.transaction() as conn:
            if not conn.execute("SELECT 1 FROM seats WHERE seat=? AND request_id=? AND active=1", (seat, request_id)).fetchone():
                return None
            token = secrets.token_urlsafe(32)
            conn.execute("INSERT INTO devices VALUES (?,?,?,?)", (digest(token), seat, request_id, self.clock() + DEVICE_SECONDS))
            return token

    def resume(self, device):
        """Exchange a remembered-device token for a fresh browser session; the device token rotates."""
        if not device or len(device) > 128:
            return None, None, None
        with self.transaction() as conn:
            now = self.clock()
            row = conn.execute("SELECT d.seat,d.request_id,p.name FROM devices d JOIN seats p ON p.seat=d.seat AND p.request_id=d.request_id "
                               "WHERE d.digest=? AND d.expires>? AND p.active=1", (digest(device), now)).fetchone()
            if not row:
                return None, None, None
            conn.execute("DELETE FROM devices WHERE digest=?", (digest(device),))
            rotated = secrets.token_urlsafe(32)
            conn.execute("INSERT INTO devices VALUES (?,?,?,?)", (digest(rotated), row["seat"], row["request_id"], now + DEVICE_SECONDS))
            token = self.new_session(conn, row["seat"], row["request_id"], "browser", "main", "gemini", now + BROWSER_SECONDS)
            return token, rotated, {"authenticated": True, "seat": row["seat"], "name": row["name"], "role": "main", "provider": "gemini"}

    def admin_code(self):
        with self.transaction() as conn:
            conn.execute("DELETE FROM admin_codes")
            code = secrets.token_urlsafe(32)
            conn.execute("INSERT INTO admin_codes VALUES (?,?)", (digest(code), self.clock() + ADMIN_CODE_SECONDS))
            return code

    def admin_entry(self, data):
        code = required_text(data.get("code"), "code", 128)
        with self.transaction() as conn:
            row = conn.execute("SELECT 1 FROM admin_codes WHERE digest=? AND expires>?", (digest(code), self.clock())).fetchone()
            if not row:
                raise AuthError("admin_code_unavailable", 403)
            conn.execute("DELETE FROM admin_codes WHERE digest=?", (digest(code),))
            token = self.new_session(conn, 0, "host", "admin", "host", "host", self.clock() + BROWSER_SECONDS)
            return token, {"authenticated": True, "seat": 0, "name": "운영자", "role": "host", "provider": "host"}

    def admin_actor(self, conn, token):
        if not token or len(token) > 128:
            return None
        row = conn.execute("SELECT seat,request_id,role,provider FROM sessions WHERE digest=? AND kind='admin' AND expires>?", (digest(token), self.clock())).fetchone()
        return {**dict(row), "name": "운영자"} if row else None

    def actor(self, conn, token, kind):
        if not token or len(token) > 128:
            return None
        row = conn.execute("SELECT s.seat,s.request_id,s.role,s.provider,COALESCE(p.name,'Main Agent') AS name FROM sessions s "
                           "LEFT JOIN seats p ON s.seat=p.seat AND s.request_id=p.request_id "
                           "WHERE s.digest=? AND s.kind=? AND s.expires>? "
                           "AND (p.active=1 OR (s.seat=0 AND s.role='main' AND s.kind='bridge'))",
                           (digest(token), kind, self.clock())).fetchone()
        if row and kind == "bridge":
            # Sliding renewal: a CLI connection in use does not expire mid-hackathon.
            conn.execute("UPDATE sessions SET expires=? WHERE digest=? AND expires<?",
                         (self.clock() + BRIDGE_SECONDS, digest(token), self.clock() + BRIDGE_SECONDS / 2))
        return dict(row) if row else None

    def profile_name(self, conn, actor, data):
        name = required_text(data.get("name"), "name", 80)
        conn.execute("UPDATE seats SET name=? WHERE seat=? AND request_id=? AND active=1",
                     (name, actor["seat"], actor["request_id"]))
        return {**actor, "name": name}

    def members(self, conn):
        """Seats taken in the browser. `builder` says whether the seat also paired a Builder CLI (a live bridge session):
        a seat that only joined in the browser gets no work, so the dashboard must not count it as a Builder."""
        now = self.clock()
        return [{**dict(row), "builder": bool(row["builder"])} for row in conn.execute(
            "SELECT p.seat, p.name, EXISTS(SELECT 1 FROM sessions s WHERE s.seat=p.seat AND s.kind='bridge' "
            "AND s.role='builder' AND s.expires>?) AS builder FROM seats p WHERE p.active=1 ORDER BY p.seat", (now,))]

    def bridge_code(self, conn, actor, data):
        role = required_text(data.get("role"), "role", 16)
        provider = required_text(data.get("provider"), "provider", 16)
        if provider not in ROLES.get(role, ()):
            raise AuthError("invalid_bridge_role_provider")
        seat = actor["seat"]
        conn.execute("DELETE FROM bridge_codes WHERE seat=? AND role=? AND provider=?", (seat, role, provider))
        code = secrets.token_urlsafe(24)
        conn.execute("INSERT INTO bridge_codes VALUES (?,?,?,?,?,?)", (digest(code), seat, actor["request_id"],
                     role, provider, self.clock() + BRIDGE_CODE_SECONDS))
        return {"code": code}

    def main_code(self, conn, provider):
        """One-time code for the central Main Agent (seat 0); only the local host issues it."""
        if provider not in MAIN_PROVIDERS:
            raise AuthError("invalid_bridge_role_provider")
        conn.execute("DELETE FROM bridge_codes WHERE seat=0 AND role='main'")
        code = secrets.token_urlsafe(24)
        conn.execute("INSERT INTO bridge_codes VALUES (?,?,?,?,?,?)", (digest(code), 0, "main", "main", provider,
                     self.clock() + BRIDGE_CODE_SECONDS))
        return {"code": code, "expires_in": BRIDGE_CODE_SECONDS}

    def revoke_main(self, engine_revoke=None):
        with self.transaction() as conn:
            conn.execute("DELETE FROM bridge_codes WHERE seat=0 AND role='main'")
            conn.execute("DELETE FROM sessions WHERE seat=0 AND role='main'")
        if engine_revoke is not None:
            # Clear the Main Agent's activity so the dashboard stops showing it as working.
            engine_revoke(0)
        return {"seat": 0, "status": "revoked"}

    def bridge_exchange(self, data):
        code = required_text(data.get("code"), "code", 128)
        with self.transaction() as conn:
            now = self.clock()
            row = conn.execute("SELECT b.* FROM bridge_codes b "
                               "LEFT JOIN seats p ON b.seat=p.seat AND b.request_id=p.request_id "
                               "WHERE b.digest=? AND b.expires>? AND (p.active=1 OR (b.seat=0 AND b.role='main'))",
                               (digest(code), now)).fetchone()
            if not row:
                raise AuthError("bridge_code_unavailable", 403)
            conn.execute("DELETE FROM bridge_codes WHERE digest=?", (row["digest"],))
            token = self.new_session(conn, row["seat"], row["request_id"], "bridge", row["role"], row["provider"],
                                     now + BRIDGE_SECONDS)
        return {"token": token, "seat": row["seat"], "role": row["role"], "provider": row["provider"]}

    def revoke(self, seat, engine_revoke):
        with self.transaction() as conn:
            conn.execute("UPDATE seats SET active=0 WHERE seat=?", (seat,))
            conn.execute("DELETE FROM invites WHERE seat=?", (seat,))
            conn.execute("DELETE FROM registrations WHERE seat=?", (seat,))
            conn.execute("DELETE FROM bridge_codes WHERE seat=?", (seat,))
            conn.execute("DELETE FROM sessions WHERE seat=?", (seat,))
            conn.execute("DELETE FROM devices WHERE seat=?", (seat,))
            # Commit authentication revocation even if the engine requires a local retry.
            try:
                engine_revoke(seat)
            except Exception as error:
                conn.execute("INSERT INTO seats VALUES (?,'','',-1) ON CONFLICT(seat) DO UPDATE SET active=-1",
                             (seat,))
                engine_error = error
            else:
                engine_error = None
        if engine_error is not None:
            raise AuthError("seat_revoked_engine_cleanup_failed", 500) from engine_error
        return {"seat": seat, "status": "revoked"}
