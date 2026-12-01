import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import closing, redirect_stdout
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import StringIO
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

import desktop_room
import server


class UnrelatedHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"authenticated": false}')

    def log_message(self, *args):
        pass


@unittest.skipUnless(sys.platform == "win32", "Windows desktop launcher")
class DesktopRoomTests(unittest.TestCase):
    def test_cold_start_and_warm_reuse(self):
        with tempfile.TemporaryDirectory(prefix="flowroom-launch-test-") as temp:
            db_path = Path(temp) / "room.sqlite3"
            with socket.socket() as reservation:
                reservation.bind(("127.0.0.1", 0))
                port = reservation.getsockname()[1]
            self.assertNotEqual(port, 8787)

            children = []
            popen = subprocess.Popen

            def launch(command, **kwargs):
                child = popen(command, **kwargs)
                if "serve" in command and any(Path(arg).name == "server.py" for arg in command):
                    children.append((child, kwargs.get("creationflags", 0)))
                return child

            try:
                with patch("desktop_room.subprocess.Popen", side_effect=launch), patch(
                    "webbrowser.open", return_value=True
                ) as browser:
                    desktop_room.open_room(db_path, port)
                    self.assertEqual(len(children), 1)
                    child, flags = children[0]
                    self.assertTrue(flags & subprocess.CREATE_NO_WINDOW)
                    self.assertEqual(server.registered_host_pid(db_path, port), child.pid)
                    self.assertEqual(desktop_room.listener_pid(port), child.pid)
                    browser.assert_called_once()

                    desktop_room.open_room(db_path, port)
                    self.assertEqual(len(children), 1)
                    self.assertEqual(server.registered_host_pid(db_path, port), child.pid)
                    self.assertEqual(browser.call_count, 2)
                    for call in browser.call_args_list:
                        url = urlsplit(call.args[0])
                        self.assertEqual((url.scheme, url.netloc, url.path, url.query), (
                            "http", f"127.0.0.1:{port}", "/", "",
                        ))
                        key, sep, code = url.fragment.partition("=")
                        self.assertEqual((key, sep), ("admin", "="))
                        self.assertTrue(code)
            finally:
                if children:
                    self.stop_test_host(db_path, port, [child for child, _ in children])

    def stop_test_host(self, db_path, port, children):
        registered_pid = server.registered_host_pid(db_path, port)
        if any(child.poll() is None and child.pid == registered_pid for child in children):
            with redirect_stdout(StringIO()):
                self.assertEqual(server.main(["--db", str(db_path), "stop-host", "--port", str(port)]), 0)
        self.assertEqual([child.wait(timeout=5) for child in children], [0])
        self.assertIsNone(server.registered_host_pid(db_path, port))
        self.assertIsNone(desktop_room.listener_pid(port))

    def test_occupied_port_rejects_stale_registration(self):
        with tempfile.TemporaryDirectory(prefix="flowroom-conflict-test-") as temp, HTTPServer(
            ("127.0.0.1", 0), UnrelatedHandler
        ) as listener:
            db_path = Path(temp) / "room.sqlite3"
            port = listener.server_port
            self.assertNotEqual(port, 8787)
            stale_pid = os.getpid() + 1
            with closing(sqlite3.connect(db_path)) as db, db:
                db.execute("CREATE TABLE host_instances(port INTEGER PRIMARY KEY, instance TEXT, pid INTEGER, started REAL, stopping INTEGER)")
                db.execute("INSERT INTO host_instances VALUES(?, 'stale-test-instance', ?, 0, 0)", (port, stale_pid))

            worker = threading.Thread(target=listener.serve_forever)
            worker.start()
            try:
                self.assertEqual(desktop_room.listener_pid(port), os.getpid())
                with patch("webbrowser.open", return_value=True) as browser:
                    with self.assertRaises((ValueError, OSError)):
                        desktop_room.open_room(db_path, port)
                    browser.assert_not_called()
                self.assertEqual(server.registered_host_pid(db_path, port), stale_pid)
            finally:
                listener.shutdown()
                worker.join(timeout=5)
                self.assertFalse(worker.is_alive())
        self.assertIsNone(desktop_room.listener_pid(port))


if __name__ == "__main__":
    unittest.main()
