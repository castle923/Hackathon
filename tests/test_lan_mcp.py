import asyncio
import http.client
import json
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from artifacts import Artifacts
from engine import Engine
from lan_mcp import LanMcp
from server import Hub, lan_ipv4


class LanMcpTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="flowroom-lan-mcp-test-")
        self.addCleanup(scratch.cleanup)
        db = Path(scratch.name) / "room.db"
        # Exercise the real HTTP dispatch and SDK without binding a LAN interface.
        patcher = patch("server.lan_ipv4", side_effect=lambda ip: ip if ip == "127.0.0.1" else lan_ipv4(ip))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.hub = Hub(db, None, 0, Engine(db), Artifacts(db), lan_ip="127.0.0.1")
        self.port = self.hub.server_port
        self.host = f"192.168.70.2:{self.port}"
        self.origin = self.hub.origin = f"http://{self.host}"
        self.hub.lan_mcp = LanMcp(db)
        self.worker = threading.Thread(target=self.hub.serve_forever, kwargs={"poll_interval": 0.05})
        self.worker.start()
        self.addCleanup(self.close_hub)
        self.token, self.cookie = self.role_pair()

    def close_hub(self):
        self.hub.shutdown()
        self.hub.server_close()
        self.worker.join(4)
        self.assertFalse(self.worker.is_alive())

    def role_pair(self):
        auth = self.hub.auth
        invite = auth.invite(1, preapproved=True)
        registration = auth.join({"invite": invite, "name": "MCP test"})
        cookie, _ = auth.exchange(registration)
        with auth.transaction() as conn:
            browser = auth.actor(conn, cookie, "browser")
            code = auth.bridge_code(conn, browser, {"role": "planner", "provider": "gemini"})
        return auth.bridge_exchange(code)["token"], cookie

    def request(self, *, authorization=None, origin=None, method="POST", host=None, command="tools/list"):
        headers = {"Host": host or self.host, "Content-Type": "application/json",
                   "Accept": "application/json, text/event-stream"}
        if authorization is not None:
            headers["Authorization"] = f"Bearer {authorization}"
        if origin is not None:
            headers["Origin"] = origin
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": command}) if method == "POST" else None
        with closing(http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)) as conn:
            conn.request(method, "/mcp", body, headers)
            with conn.getresponse() as response:
                return response.status, response.read()

    def test_sdk_initialize_lists_tools_and_calls_shared_role_backend(self):
        async def check():
            headers = {"Host": self.host, "Authorization": f"Bearer {self.token}"}
            async with httpx2.AsyncClient(headers=headers, trust_env=False) as http_client:
                async with streamable_http_client(f"http://127.0.0.1:{self.port}/mcp", http_client=http_client) as (read, write):
                    async with ClientSession(read, write) as session:
                        initialized = await session.initialize()
                        self.assertEqual(initialized.server_info.name, "team-room")
                        names = {tool.name for tool in (await session.list_tools()).tools}
                        self.assertTrue({"room_start", "room_read", "room_wait", "room_artifact_get"} <= names)
                        start = await session.call_tool("room_start", {"data": {
                            "topic": "LAN MCP smoke", "request_id": "lan-start",
                        }})
                        self.assertFalse(start.is_error, str(start.content))
                        run = start.structured_content["run_id"]
                        state = await session.call_tool("room_read", {"data": {"run_id": run}})
                        self.assertFalse(state.is_error, str(state.content))
                        self.assertEqual(state.structured_content["runs"][0]["topic"], "LAN MCP smoke")
                        self.assertEqual(state.structured_content["members"], [{"seat": 1, "name": "MCP test", "builder": False}])
                        denied = await session.call_tool("room_claim", {"data": {
                            "run_id": run, "request_id": "unauthorized-claim", "task_id": 1,
                        }})
                        self.assertTrue(denied.is_error)

        asyncio.run(check())

    def test_pre_dispatch_auth_origin_and_revocation(self):
        for command in ("initialize", "tools/list"):
            self.assertEqual(self.request(command=command)[0], 401)
            self.assertEqual(self.request(authorization=self.cookie, command=command)[0], 401)
        self.assertEqual(self.request(authorization=self.token, origin="http://unrelated.example")[0], 403)
        self.assertEqual(self.request(authorization=self.token, host="unrelated.example")[0], 421)
        self.assertEqual(self.request(authorization=self.token, origin=self.origin)[0], 200)
        self.assertEqual(self.request(authorization=self.token, method="GET"), (405, b""))
        self.assertEqual(self.request(authorization=self.token, method="DELETE"), (405, b""))
        self.hub.auth.revoke(1, self.hub.engine.revoke)
        self.assertEqual(self.request(authorization=self.token)[0], 401)


if __name__ == "__main__":
    unittest.main()
