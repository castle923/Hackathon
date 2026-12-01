import asyncio
from contextlib import closing
from http.client import HTTPConnection
import json
from pathlib import Path
import socket
import sqlite3
import tempfile
import threading
import unittest

import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from artifacts import Artifacts
from engine import Engine
from lan_mcp import LanMcp
from server import Hub, serve_until_stopped
from team_lan import default_address
from team_lan_state import active_lan_url, publish_lan


class TeamLanTest(unittest.TestCase):
    def test_stale_or_replaced_address_is_hidden(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "room.db"
            with closing(sqlite3.connect(path, isolation_level=None)) as db:
                db.execute("CREATE TABLE host_instances(port INTEGER PRIMARY KEY, instance TEXT, pid INTEGER, started REAL, stopping INTEGER)")
                db.execute("INSERT INTO host_instances VALUES(7410, 'test', 123, 10, 0)")
                url = "http://192.168.1.10:7410"
                publish_lan(db, url, 123, 11)
                self.assertEqual(active_lan_url(path, now=12), url)
                self.assertIsNone(active_lan_url(path, now=32))
                db.execute("UPDATE host_instances SET pid=124")
                self.assertIsNone(active_lan_url(path, now=12))

    def test_dashboard_and_mcp_share_work_on_a_private_interface(self):
        try:
            ip = default_address()
        except (OSError, ValueError) as error:
            self.skipTest(f"no local private IPv4 route ({error})")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "room.db"
            with Hub(path, None, 0, Engine(path), Artifacts(path), lan_ip=ip) as hub:
                hub.lan_mcp = LanMcp(path)
                worker = threading.Thread(target=hub.serve_forever, kwargs={"poll_interval": .05})
                worker.start()
                try:
                    self.exercise_clients(hub)
                finally:
                    hub.shutdown()
                    worker.join(3)
                self.assertFalse(worker.is_alive())
                with socket.socket() as conflicting_admin:
                    conflicting_admin.bind(("127.0.0.1", hub.server_port))
                    conflicting_admin.listen()
                    with self.assertRaisesRegex(ValueError, "로컬 서버"):
                        serve_until_stopped(hub, path)

    def exercise_clients(self, hub):
        def request(path, data=None, cookie=None):
            headers = {"Origin": hub.origin, "Content-Type": "application/json"}
            if cookie:
                headers["Cookie"] = cookie
            with closing(HTTPConnection(*hub.server_address, timeout=5)) as client:
                client.request("POST" if data is not None else "GET", path,
                               json.dumps(data) if data is not None else None, headers)
                with client.getresponse() as response:
                    return response.status, response.headers, json.loads(response.read())

        def join(seat):
            invite = hub.auth.invite(preapproved=True)
            status, _, registration = request("/api/join", {"invite": invite, "seat": seat, "name": f"Member {seat}"})
            self.assertEqual(status, 201)
            status, headers, actor = request("/api/exchange", registration)
            self.assertEqual((status, actor["seat"]), (200, seat))
            return headers["Set-Cookie"].split(";", 1)[0]

        first, second = join(1), join(2)
        self.assertEqual(request("/api/call/read", {})[0], 401)
        self.assertEqual(request("/api/host-invite", {}, first)[0], 403)
        status, _, work = request("/api/call/start", {"topic": "Team IP smoke", "request_id": "lan-team-run"}, first)
        self.assertEqual(status, 200)
        status, _, result = request("/api/call/read", {"run_id": work["run_id"]}, second)
        self.assertEqual((status, result["runs"][0]["topic"]), (200, "Team IP smoke"))
        status, _, code = request("/api/bridge-code", {"role": "planner", "provider": "gemini"}, second)
        self.assertEqual(status, 201)
        status, _, paired = request("/api/bridge-exchange", code)
        self.assertEqual(status, 200)

        async def check_mcp():
            headers = {"Authorization": "Bearer " + paired["token"]}
            async with httpx2.AsyncClient(headers=headers, trust_env=False) as client:
                async with streamable_http_client(hub.origin + "/mcp", http_client=client) as (reader, writer):
                    async with ClientSession(reader, writer) as session:
                        await session.initialize()
                        result = await session.call_tool("room_read", {"data": {"run_id": work["run_id"]}})
                        self.assertFalse(result.is_error)
                        self.assertEqual(result.structured_content["runs"][0]["topic"], "Team IP smoke")
        asyncio.run(check_mcp())
