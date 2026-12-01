import asyncio
from contextlib import redirect_stderr, redirect_stdout
import io
import importlib.util
import json
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import call, patch
from urllib.parse import urlsplit

import admin_llm_check
from bridge import load_profile, save_profile


class AdminLlmCheckTest(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory(prefix="flowroom-admin-check-tests-")
        self.addCleanup(scratch.cleanup)
        self.credentials = Path(scratch.name)
        (self.credentials / "existing.credential").write_text("existing")

    def launch(self, exercise):
        workspaces = []
        ports = []
        workers = set(threading.enumerate())
        python = Path(sys.executable).resolve()
        output, errors = io.StringIO(), io.StringIO()

        def fake_agy(argv, *, cwd):
            workspaces.append(cwd)
            config = json.loads((cwd / ".agents" / "mcp_config.json").read_text(encoding="utf-8"))
            entry = config["mcpServers"]["team_room"]
            self.assertEqual(entry["env"]["TEAM_ROOM_HOME"], str(self.credentials))
            tools = ["room_read", "room_next", "room_activity", "room_post"]
            self.assertEqual(entry["enabledTools"], tools)
            self.assertEqual(entry["tools"], {tool: {"eager": True} for tool in tools})
            profile = entry["args"][entry["args"].index("--profile") + 1]
            credential = load_profile(profile)
            url = urlsplit(credential["url"])
            self.assertEqual(url.hostname, "127.0.0.1")
            ports.append(url.port)
            self.assertEqual(argv[:4], ["fake-agy", "--model", admin_llm_check.MODEL, "--settings"])
            self.assertEqual(argv[5:-1], ["--print-timeout", "120s", "-p"])
            self.assertEqual(json.loads(argv[4]), {
                "permissions": {"allow": [f"mcp(team_room/{tool})" for tool in tools]},
            })
            return subprocess.CompletedProcess(argv, exercise(entry, profile, credential))

        try:
            with (
                patch.dict("os.environ", {"TEAM_ROOM_HOME": str(self.credentials)}),
                patch.object(admin_llm_check, "subprocess", SimpleNamespace(run=fake_agy)),
                redirect_stdout(output),
                redirect_stderr(errors),
            ):
                code = admin_llm_check.run_check("fake-agy", python)
            return code, output.getvalue(), errors.getvalue()
        finally:
            self.assertEqual(len(workspaces), 1)
            self.assertFalse(workspaces[0].parent.exists())
            self.assertEqual(list(self.credentials.iterdir()), [self.credentials / "existing.credential"])
            self.assertEqual((self.credentials / "existing.credential").read_text(), "existing")
            self.assertEqual(set(threading.enumerate()), workers)
            self.assertEqual(len(ports), 1)
            with self.assertRaises(OSError):
                with socket.create_connection(("127.0.0.1", ports[0]), timeout=1):
                    pass

    def stdio(self, entry, exercise):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        async def call():
            params = StdioServerParameters(command=entry["command"], args=entry["args"], env=entry["env"])
            async with asyncio.timeout(20), stdio_client(params, errlog=sys.__stderr__) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    await exercise(session)

        asyncio.run(call())

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "requires the MCP SDK")
    def test_records_actual_scoped_proposal_through_configured_stdio(self):
        async def submit(session):
            read = await session.call_tool("room_read", {"data": {}})
            self.assertFalse(read.is_error)
            run = read.structured_content["runs"][0]
            self.assertIn("Antigravity", run["topic"])
            self.assertEqual(run["stage"], "proposal")
            next_turn = await session.call_tool("room_next", {"data": {"run_id": run["id"]}})
            self.assertFalse(next_turn.is_error)
            self.assertEqual(next_turn.structured_content["actor"], {"seat": 1, "role": "planner", "provider": "gemini"})
            proposal = {
                "run_id": run["id"], "request_id": "stdio-proposal", "kind": "proposal", "refs": [],
                "sentences": [f"리스트의 {index}번 항목에 진행 상태를 표시합니다." for index in range(1, 16)],
            }
            for changes in ({"run_id": run["id"] + 1}, {"kind": "rebuttal"}):
                denied = await session.call_tool("room_post", {"data": {**proposal, **changes}})
                self.assertTrue(denied.is_error)
            accepted = await session.call_tool("room_post", {"data": proposal})
            self.assertFalse(accepted.is_error)
            self.assertGreater(accepted.structured_content["event_id"], 0)

        def exercise(entry, _profile, _credential):
            self.stdio(entry, submit)
            return 0

        code, output, _errors = self.launch(exercise)
        self.assertEqual(code, 0)
        self.assertIn("제안 1건이 저장되었습니다", output)
        self.assertIn("이벤트 #2 · 15문장", output)
        self.assertIn("15. 리스트의 15번 항목", output)

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "requires the MCP SDK")
    def test_wrong_stdio_credential_cannot_produce_a_success_receipt(self):
        async def read(session):
            result = await session.call_tool("room_read", {"data": {}})
            self.assertTrue(result.is_error)
            self.assertIn("HTTP 401", result.content[0].text)

        def exercise(entry, profile, credential):
            save_profile(profile, credential["url"], "x" * 43)
            self.stdio(entry, read)
            print("제안 완료 이벤트 999")
            return 0

        code, output, errors = self.launch(exercise)
        self.assertEqual(code, 1)
        self.assertNotIn("제안 1건이 저장되었습니다", output)
        self.assertIn("제안 수신 전 종료", errors)

    def test_failed_child_exit_preserves_exit_code(self):
        code, _output, errors = self.launch(lambda *_: 6)
        self.assertEqual(code, 6)
        self.assertIn("제안 수신 전 종료", errors)

    def test_keyboard_interrupt_cleans_workspace_credential_and_socket(self):
        def interrupt(*_):
            raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            self.launch(interrupt)

    def test_explicit_login_retries_the_check_once(self):
        output = io.StringIO()
        login_dirs = []

        def login(executable, cwd):
            self.assertEqual(executable, "fake-agy")
            self.assertEqual(list(cwd.iterdir()), [])
            login_dirs.append(cwd)
            return 0

        with (
            patch.object(admin_llm_check, "prepare_agy", return_value="fake-agy"),
            patch.object(admin_llm_check, "prepare_python", return_value="fake-python"),
            patch.object(admin_llm_check, "run_check", side_effect=[1, 0]) as check,
            patch.object(admin_llm_check, "launch_agy", side_effect=login),
            patch.object(sys.stdin, "isatty", return_value=True),
            patch("builtins.input", return_value="L"),
            redirect_stdout(output),
        ):
            self.assertEqual(admin_llm_check.main(), 0)
        self.assertEqual(check.call_args_list, [call("fake-agy", "fake-python")] * 2)
        self.assertEqual(len(login_dirs), 1)
        self.assertFalse(login_dirs[0].exists())


if __name__ == "__main__":
    unittest.main()
