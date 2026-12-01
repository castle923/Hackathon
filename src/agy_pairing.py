import json
import math
import re
import secrets
import socket
import sys
import threading
import time
import webbrowser
from contextlib import suppress
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from bridge import request, validate_url


_CALLBACK_PAGE = """<!doctype html>
<html lang="ko">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Flowroom 연결</title>
<p id="status" role="status">Flowroom 연결을 확인하는 중입니다.</p>
<p><a href="{room_url}/" rel="noreferrer">협업방으로 돌아가기</a></p>
<script src="/callback.js" defer></script>
</html>
"""

_CALLBACK_SCRIPT = """const params = new URLSearchParams(window.location.hash.slice(1));
history.replaceState(null, "", "/callback");
const statusText = document.querySelector("#status");
async function finishPairing() {
    const fields = ["state", "code", "seat"];
    if ([...params].length !== fields.length || fields.some(field => params.getAll(field).length !== 1)) {
        statusText.textContent = "연결 주소가 올바르지 않습니다. 실행기에서 다시 시작하세요.";
        return;
    }
    try {
        const response = await fetch("/finish", {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            credentials: "omit",
            redirect: "error",
            body: JSON.stringify(Object.fromEntries(params)),
        });
        if (!response.ok) throw new Error();
        statusText.textContent = "연결 요청을 받았습니다. 실행기에서 결과를 확인하세요.";
    } catch {
        statusText.textContent = "연결 요청을 전달하지 못했습니다. 실행기에서 다시 시작하세요.";
    }
}
finishPairing();
""".encode("utf-8")


class _CallbackServer(ThreadingHTTPServer):
    allow_reuse_address = False
    allow_reuse_port = False
    daemon_threads = False

    def __init__(self, state, room_url):
        self.state = state
        self.page = _CALLBACK_PAGE.format(room_url=escape(room_url)).encode("utf-8")
        self.callback = None
        self.received = threading.Event()
        self.lock = threading.Lock()
        self.connections = set()
        super().__init__(("127.0.0.1", 0), _CallbackHandler)
        self.authority = f"127.0.0.1:{self.server_port}"
        self.origin = f"http://{self.authority}"

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def process_request(self, client, address):
        client.settimeout(max(0.01, min(0.5, self.deadline - time.monotonic())))
        with self.lock:
            self.connections.add(client)
        super().process_request(client, address)

    def shutdown_request(self, client):
        with self.lock:
            self.connections.discard(client)
        super().shutdown_request(client)

    def server_close(self):
        with self.lock:
            for client in self.connections:
                with suppress(OSError):
                    client.shutdown(socket.SHUT_RDWR)
        super().server_close()

    def handle_error(self, request, client_address):
        pass


class _CallbackHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def send_error(self, code, message=None, explain=None):
        self._send(code)

    def _send(self, status, body=b"", content_type="text/plain; charset=utf-8"):
        self.close_connection = True
        self.send_response(status)
        self.send_header("Connection", "close")
        self.send_header("Content-Type", content_type)
        if status != 204:
            self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; "
                         "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if (self.headers.get_all("Host") != [self.server.authority]
                or self.headers.get_all("Origin") not in (None, [self.server.origin])):
            self._send(403)
        elif self.path == "/callback":
            self._send(200, self.server.page, "text/html; charset=utf-8")
        elif self.path == "/callback.js":
            self._send(200, _CALLBACK_SCRIPT, "text/javascript; charset=utf-8")
        else:
            self._send(404)

    def do_POST(self):
        if (self.headers.get_all("Host") != [self.server.authority]
                or self.headers.get_all("Origin") != [self.server.origin]):
            self._send(403)
            return
        if self.path != "/finish":
            self._send(404)
            return
        lengths = self.headers.get_all("Content-Length", [])
        if (len(lengths) != 1 or not re.fullmatch(r"[1-9][0-9]{0,2}", lengths[0])
                or int(lengths[0]) > 512 or self.headers.get_all("Transfer-Encoding") is not None
                or self.headers.get_all("Content-Type") != ["application/json"]):
            self._send(400)
            return
        length = int(lengths[0])
        raw = self.rfile.read(length)
        try:
            pairs = json.loads(raw.decode("utf-8"), object_pairs_hook=tuple)
        except (UnicodeError, ValueError, RecursionError):
            self._send(400)
            return
        if len(raw) != length or not isinstance(pairs, tuple) or len(pairs) != 3:
            self._send(400)
            return
        data = dict(pairs)
        if (set(data) != {"state", "code", "seat"}
                or any(not isinstance(value, str) for value in data.values())
                or not re.fullmatch(r"[0-9a-f]{64}", data["state"])
                or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", data["code"])
                or data["seat"] not in ("1", "2", "3", "4")):
            self._send(400)
            return
        if not secrets.compare_digest(data["state"], self.server.state):
            self._send(403)
            return
        with self.server.lock:
            if time.monotonic() >= self.server.deadline:
                status = 408
            elif self.server.callback is not None:
                status = 409
            else:
                status = 204
                self.server.callback = (int(data["seat"]), data["code"])
        if status != 204:
            self._send(status)
            return
        try:
            self._send(204)
        finally:
            self.server.received.set()


def browser_pair(room_url, *, timeout=600, opener=webbrowser.open) -> tuple[int, str]:
    """Wait for browser consent, then exchange the one-time code for a Planner token."""
    url = validate_url(room_url)
    if re.search(r"[\x00-\x20\x7f\\?#]", url):
        raise ValueError("팀 작업실 주소 형식이 올바르지 않습니다.")
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("인증 대기 시간은 0보다 커야 합니다.")
    state = secrets.token_hex(32)
    try:
        callback = _CallbackServer(state, url)
    except OSError:
        raise RuntimeError("로컬 인증 수신기를 열 수 없습니다.") from None
    with callback:
        callback.deadline = time.monotonic() + timeout
        approval = f"{url}/#agy-connect={callback.server_port}.{state}"
        # The default browser may not be the one the member joined with; this address works in any browser tab.
        # Shown only in a person's console window, never in captured output an automation (or LLM) reads.
        if sys.stdout.isatty():
            print(f"승인 버튼이 보이지 않으면 좌석에 입장한 브라우저의 주소창에 아래 주소를 붙여넣으세요.\n{approval}", flush=True)
        try:
            opened = opener(approval)
        except (OSError, webbrowser.Error, RuntimeError):
            raise RuntimeError("팀 작업실을 열 브라우저를 실행할 수 없습니다.") from None
        if not opened:
            raise RuntimeError("팀 작업실을 열 브라우저를 실행할 수 없습니다.")
        while not callback.received.is_set():
            remaining = callback.deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeError("브라우저 인증 대기 시간이 끝났습니다. 실행기에서 다시 시작하세요.")
            callback.timeout = min(remaining, 0.1)
            callback.handle_request()
        seat, code = callback.callback

    try:
        result = request(url, "/api/bridge-exchange", {"code": code})
    except (RuntimeError, ValueError, OSError):
        raise RuntimeError("팀 작업실에서 연결 코드를 교환하지 못했습니다. 브라우저에서 다시 승인하세요.") from None
    token = result.get("token")
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", token):
        raise ValueError("팀 작업실이 유효한 연결 토큰을 반환하지 않았습니다.")
    if set(result) != {"token"} and (
            type(result.get("seat")) is not int or result["seat"] != seat
            or result.get("role") != "planner" or result.get("provider") != "gemini"):
        raise ValueError("브라우저에서 승인한 좌석의 Gemini Planner 연결을 확인할 수 없습니다.")
    return seat, token
