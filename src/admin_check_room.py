"""Isolated loopback room for the local administrator's Antigravity check."""

from contextlib import closing, contextmanager
import json
from pathlib import Path
from secrets import token_hex
from tempfile import TemporaryDirectory
from threading import Thread

from artifacts import Artifacts
from auth import AuthError
from engine import Engine
from server import Handler, Hub


class _CheckHandler(Handler):
    def get(self, path):
        raise AuthError("not_found", 404)

    def post(self, path):
        if path not in {"/api/call/read", "/api/call/next", "/api/call/post", "/api/call/activity"}:
            raise AuthError("not_found", 404)
        if "Cookie" in self.headers or not self.bridge_token():
            raise AuthError("authentication_required", 401)
        super().post(path)

    def backend_call(self, actor, action, data):
        if action in {"post", "activity"} and (
            data.get("run_id") != self.server.check_run
            or (actor["seat"], actor["role"], actor["provider"]) != (1, "planner", "gemini")
            or (action == "post" and data.get("kind") != "proposal")
        ):
            raise AuthError("check_write_forbidden", 403)
        return super().backend_call(actor, action, data)


@contextmanager
def check_room(root: Path):
    """Yield the loopback hub, seat 1 Planner bearer and test run ID."""
    with TemporaryDirectory(prefix="room-", dir=root) as scratch:
        db_path = Path(scratch) / "check.sqlite3"
        engine = Engine(db_path)
        marker = token_hex(8)
        run = engine.call(0, "host", "host", "start", {
            "topic": f"Antigravity 연결 점검 {marker} — 팀 체크리스트의 진행 상태를 보여 주는 화면",
            "request_id": marker,
            "mode": "proposal",
        })["run_id"]
        with Hub(db_path, None, 0, engine, Artifacts(db_path)) as hub:
            hub.RequestHandlerClass = _CheckHandler
            hub.check_run = run
            auth = hub.auth
            invite = auth.invite(1, preapproved=True)
            registration = auth.join({"invite": invite, "name": "Antigravity 연결 점검"})
            browser_token, _ = auth.exchange(registration)
            with auth.transaction() as conn:
                actor = auth.actor(conn, browser_token, "browser")
                pair = auth.bridge_code(conn, actor, {"role": "planner", "provider": "gemini"})
            token = auth.bridge_exchange(pair)["token"]
            worker = Thread(target=hub.serve_forever, kwargs={"poll_interval": 0.05})
            try:
                worker.start()
                yield hub, token, run
            finally:
                if worker.ident is not None:
                    hub.shutdown()
                    worker.join()


def proposal_receipt(hub, run_id):
    """Read the accepted proposal from this run's seat 1 Planner audit."""
    with closing(hub.engine.connect()) as db:
        row = db.execute(
            """SELECT id, body FROM events WHERE run_id=? AND seat=1 AND role='planner'
               AND provider='gemini' AND kind='proposal' LIMIT 1""",
            (run_id,),
        ).fetchone()
    if row is not None:
        return row["id"], json.loads(row["body"])["sentences"]
