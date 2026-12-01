"""A temporary loopback-only team endpoint for a managed HTTPS relay."""

from pathlib import Path
import secrets
import threading

from artifacts import Artifacts
from auth import AuthError
from engine import Engine
from server import Handler, Hub, team_origin


PROOF_PATH = "/.well-known/flowroom/"


class _ManagedHandler(Handler):
    def dispatch(self, run):
        def https_only(path):
            # ngrok appends its actual scheme. Accept only an unambiguous, single HTTPS value.
            scheme = self.single_header("X-Forwarded-Proto") or ""
            if scheme.strip(" \t").lower() != "https":
                raise AuthError("https_required", 403)
            run(path)

        super().dispatch(https_only)

    def get(self, path):
        if (self.command == "GET" and path.startswith(PROOF_PATH)
                and secrets.compare_digest(self.path.encode("latin-1"), self.server.proof_path)):
            self.send_data(200, self.server.proof, "text/plain; charset=us-ascii")
            return
        super().get(path)


class _ManagedHub(Hub):
    team_only = True
    allowed_origin = None

    def __init__(self, db_path, proof):
        super().__init__(db_path, None, 0, Engine(db_path), Artifacts(db_path))
        self.proof = proof.encode("ascii")
        self.proof_path = PROOF_PATH.encode("ascii") + self.proof
        self.RequestHandlerClass = _ManagedHandler

    def request_origin(self):
        return self.allowed_origin


class ManagedIngress:
    def __init__(self, db_path):
        self.db_path = Path(db_path).resolve()
        self._hub = None

    @property
    def url(self):
        return self._running_hub().local_origin

    @property
    def proof(self):
        return self._running_hub().proof.decode("ascii")

    def _running_hub(self):
        if self._hub is None:
            raise RuntimeError("관리형 HTTPS용 로컬 서버가 실행 중이어야 합니다.")
        return self._hub

    def set_origin(self, origin):
        hub = self._running_hub()
        if not isinstance(origin, str) or team_origin(origin) != origin:
            raise ValueError("확인한 공개 HTTPS 주소를 경로나 후행 슬래시 없이 사용하세요.")
        hub.allowed_origin = origin

    def __enter__(self):
        if self._hub is not None:
            raise RuntimeError("이 관리형 HTTPS용 로컬 서버가 이미 시작되었습니다.")
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        hub = _ManagedHub(self.db_path, secrets.token_hex(16))
        worker = threading.Thread(target=hub.serve_forever, args=(0.1,), name="flowroom-managed-ingress")
        try:
            worker.start()
        except BaseException:
            hub.server_close()
            raise
        self._hub = hub
        self._worker = worker
        return self

    def __exit__(self, _typ, _error, _traceback):
        hub = self._running_hub()
        hub.allowed_origin = None
        try:
            hub.shutdown()
        finally:
            hub.server_close()
            self._worker.join()
            self._hub = None
