import http.client
import json
import queue
import socket
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from urllib.parse import urlsplit

from agy_pairing import _CallbackServer, browser_pair


ROOM_URL = "https://flowroom.example"
TOKEN = "fixture-token"
CODE = "fixture-code"


class BrowserPairTest(unittest.TestCase):
    def setUp(self):
        self.servers = {}

        def capture_server(state, room_url):
            server = _CallbackServer(state, room_url)
            self.servers[server.server_port] = server
            return server

        self.enterContext(patch("agy_pairing._CallbackServer", side_effect=capture_server))

    def callback(self, port, *, method="POST", path="/finish", payload=None, overrides=None):
        authority = f"127.0.0.1:{port}"
        headers = {"Host": [authority]}
        body = b""
        if method == "POST":
            body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
            headers.update({
                "Origin": [f"http://{authority}"],
                "Content-Type": ["application/json"],
                "Content-Length": [str(len(body))],
            })
        headers.update(overrides or {})
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
        try:
            connection.putrequest(method, path, skip_host=True)
            for key, values in headers.items():
                for value in values:
                    connection.putheader(key, value)
            connection.endheaders(body)
            with connection.getresponse() as response:
                return response.status, dict(response.getheaders()), response.read()
        finally:
            connection.close()

    def start_pairing(self, pool, *, timeout=3):
        opened = queue.Queue()

        def opener(url):
            opened.put(url)
            return True

        future = pool.submit(browser_pair, ROOM_URL, timeout=timeout, opener=opener)
        url = urlsplit(opened.get(timeout=2))
        self.assertEqual((url.scheme, url.netloc, url.path, url.query),
                         ("https", "flowroom.example", "/", ""))
        self.assertRegex(url.fragment, r"^agy-connect=[0-9]+\.[0-9a-f]{64}$")
        port, state = url.fragment.removeprefix("agy-connect=").split(".")
        return future, int(port), {"state": state, "seat": "2", "code": CODE}

    def assert_listener_closed(self, port):
        server = self.servers[port]
        self.assertEqual(server.socket.fileno(), -1)
        self.assertFalse(server.connections)

    @patch("agy_pairing.request", return_value={
        "token": TOKEN, "seat": 2, "role": "planner", "provider": "gemini",
    })
    def test_only_valid_consent_is_exchanged(self, request):
        with ThreadPoolExecutor(max_workers=1) as pool:
            future, port, payload = self.start_pairing(pool)
            authority = f"127.0.0.1:{port}"
            origin = f"http://{authority}"
            status, headers, page = self.callback(port, method="GET", path="/callback")
            self.assertEqual(status, 200)
            self.assertEqual(headers["Cache-Control"], "no-store")
            self.assertEqual(headers["Referrer-Policy"], "no-referrer")
            self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
            self.assertIn(b'<script src="/callback.js" defer>', page)
            self.assertIn(f'<a href="{ROOM_URL}/" rel="noreferrer">협업방으로 돌아가기</a>', page.decode())
            self.assertNotIn(payload["state"].encode(), page)
            self.assertNotIn(CODE.encode(), page)
            self.assertNotIn(TOKEN.encode(), page)
            status, _, script = self.callback(port, method="GET", path="/callback.js")
            self.assertEqual(status, 200)
            self.assertLess(script.index(b"history.replaceState("), script.index(b'fetch("/finish"'))
            self.assertIn(b'credentials: "omit"', script)
            self.assertEqual(self.callback(port, method="GET", path="/callback?code=secret")[0], 404)
            for overrides in (
                {"Origin": ["https://other.example"]},
                {"Origin": []},
                {"Origin": [origin, origin]},
                {"Host": ["other.example"]},
                {"Host": []},
                {"Host": [authority, authority]},
            ):
                with self.subTest(headers=overrides):
                    try:
                        self.assertEqual(self.callback(port, payload=payload, overrides=overrides)[0], 403)
                    except (ConnectionAbortedError, ConnectionResetError):
                        request.assert_not_called()
            for overrides in (
                {"Content-Type": ["text/plain"]},
                {"Content-Type": ["application/json", "application/json"]},
                {"Content-Length": ["513"]},
                {"Content-Length": ["1", "1"]},
                {"Transfer-Encoding": ["chunked"]},
            ):
                with self.subTest(headers=overrides):
                    self.assertEqual(self.callback(port, payload=payload, overrides=overrides)[0], 400)
            invalid_json = json.dumps(payload)[:-1] + ', "seat": "2"}'
            for invalid in ({**payload, "seat": "0"}, {**payload, "code": "bad/code"},
                            {**payload, "state": "é" * 64}, invalid_json.encode(), b"[\xff]"):
                with self.subTest(invalid=invalid):
                    self.assertEqual(self.callback(port, payload=invalid)[0], 400)
            wrong = ("0" if payload["state"][0] != "0" else "1") + payload["state"][1:]
            self.assertEqual(self.callback(port, payload={**payload, "state": wrong})[0], 403)
            request.assert_not_called()

            self.assertEqual(self.callback(port, payload=payload)[0], 204)
            self.assertEqual(future.result(timeout=3), (2, TOKEN))
            self.assert_listener_closed(port)

        request.assert_called_once_with(ROOM_URL, "/api/bridge-exchange", {"code": CODE})

    @patch("agy_pairing.request")
    def test_server_metadata_must_match_or_be_absent(self, request):
        for metadata in ({}, {"seat": 3, "role": "planner", "provider": "gemini"},
                         {"seat": 2, "role": "builder", "provider": "gemini"},
                         {"seat": 2, "role": "planner", "provider": "codex"}, {"seat": 2}):
            with self.subTest(metadata=metadata), ThreadPoolExecutor(max_workers=1) as pool:
                request.return_value = {"token": TOKEN, **metadata}
                future, port, payload = self.start_pairing(pool)
                self.assertEqual(self.callback(port, payload=payload)[0], 204)
                if metadata:
                    with self.assertRaisesRegex(ValueError, "Gemini Planner"):
                        future.result(timeout=3)
                else:
                    self.assertEqual(future.result(timeout=3), (2, TOKEN))

    @patch("agy_pairing.request", side_effect=RuntimeError("server detail " + CODE))
    def test_unavailable_auth_exits_without_exposing_code(self, request):
        with ThreadPoolExecutor(max_workers=1) as pool:
            future, port, payload = self.start_pairing(pool)
            self.assertEqual(self.callback(port, payload=payload)[0], 204)
            with self.assertRaisesRegex(RuntimeError, "연결 코드를 교환하지 못했습니다") as error:
                future.result(timeout=3)
            self.assertNotIn(CODE, str(error.exception))
            self.assert_listener_closed(port)

    @patch("agy_pairing.request")
    def test_timeout_closes_incomplete_connection_with_no_exchange(self, request):
        with ThreadPoolExecutor(max_workers=1) as pool:
            future, port, _ = self.start_pairing(pool, timeout=0.3)
            with socket.create_connection(("127.0.0.1", port), timeout=2) as client:
                client.sendall(b"POST /finish HTTP/1.1\r\n")
                with self.assertRaisesRegex(RuntimeError, "대기 시간이 끝났습니다"):
                    future.result(timeout=1.5)
                self.assertEqual(client.recv(1), b"")
            self.assert_listener_closed(port)
        request.assert_not_called()

    @patch("agy_pairing.request")
    def test_browser_open_failure_and_cancel_close_listener(self, request):
        for canceled in (False, True):
            def opener(url):
                nonlocal port
                port = int(urlsplit(url).fragment.removeprefix("agy-connect=").split(".")[0])
                if canceled:
                    raise KeyboardInterrupt
                return False

            port = None
            with self.subTest(canceled=canceled), self.assertRaises(KeyboardInterrupt if canceled else RuntimeError):
                browser_pair(ROOM_URL, opener=opener)
            self.assert_listener_closed(port)
        request.assert_not_called()


if __name__ == "__main__":
    unittest.main()
