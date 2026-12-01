"""Run the isolated Windows Edge pairing test with py -B -m unittest test_agy_browser."""

import asyncio
import io
import importlib.util
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.request
from contextlib import redirect_stderr, redirect_stdout, suppress
from pathlib import Path
from urllib.parse import urlsplit
from unittest.mock import patch

from agy_pairing import browser_pair
from agy_runtime import configure_workspace
from artifacts import Artifacts
from bridge import request, save_profile
from engine import Engine
from server import Hub

try:
    import websockets
except ModuleNotFoundError:
    websockets = None

if websockets is not None:
    from tests.test_ui import CDP, EDGE, close_browser


@unittest.skipUnless(websockets is not None and EDGE.is_file(), "Edge and websockets are required")
class AntigravityBrowserTest(unittest.TestCase):
    def test_member_approves_planner_connection(self):
        stdout, stderr = io.StringIO(), io.StringIO()
        with tempfile.TemporaryDirectory(prefix="flowroom-agy-browser-") as folder:
            root = Path(folder)
            db = root / "room.sqlite3"
            profile = root / "edge-profile"
            with redirect_stdout(stdout), redirect_stderr(stderr), Hub(db, None, 0, Engine(db), Artifacts(db)) as hub:
                worker = threading.Thread(target=hub.serve_forever, args=(0.05,), name="agy-test-hub")
                worker.start()
                browser = None
                try:
                    browser = subprocess.Popen([
                        str(EDGE), "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
                        "--remote-debugging-address=127.0.0.1", "--remote-debugging-port=0",
                        f"--user-data-dir={profile}", "about:blank",
                    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    debug_port, callback_port = asyncio.run(self.pair_in_edge(hub, browser, profile))
                finally:
                    try:
                        if browser is not None:
                            if browser.poll() is None:
                                asyncio.run(close_browser(profile))
                            self.assertEqual(browser.wait(timeout=12), 0, "test-owned Edge exit status")
                    finally:
                        hub.shutdown()
                        worker.join(timeout=5)
                        self.assertFalse(worker.is_alive(), "test-owned Hub thread remains")
            for port in (hub.server_port, debug_port, callback_port):
                with self.assertRaises(ConnectionRefusedError), socket.create_connection(("127.0.0.1", port), timeout=4):
                    pass
        self.assertFalse(root.exists(), "temporary database or browser profile remains")
        self.assertEqual(len(stdout.getvalue()) + len(stderr.getvalue()), 0, "pairing wrote to process output")

    async def pair_in_edge(self, hub, browser, profile):
        portfile = profile / "DevToolsActivePort"
        for _ in range(100):
            with suppress(OSError, IndexError, ValueError):
                debug_port = int(portfile.read_text().splitlines()[0])
                break
            self.assertIsNone(browser.poll(), "Edge exited before starting DevTools")
            await asyncio.sleep(0.1)
        else:
            self.fail("test-owned DevTools did not start")
        with urllib.request.urlopen(f"http://127.0.0.1:{debug_port}/json/list", timeout=3) as response:
            tabs = json.load(response)
        page = next(tab for tab in tabs if tab["type"] == "page" and tab["url"] == "about:blank")

        async with websockets.connect(page["webSocketDebuggerUrl"], max_size=2_000_000) as websocket:
            cdp = CDP(websocket)
            await cdp.call("Runtime.enable")
            await cdp.call("Page.enable")
            await cdp.call("Network.enable")
            loop = asyncio.get_running_loop()
            opened = loop.create_future()

            def opener(url):
                loop.call_soon_threadsafe(opened.set_result, url)
                return True

            pairing = asyncio.create_task(asyncio.to_thread(browser_pair, hub.origin, timeout=35, opener=opener))
            try:
                entry_url = await asyncio.wait_for(asyncio.shield(opened), timeout=5)
                port, state = urlsplit(entry_url).fragment.removeprefix("agy-connect=").split(".", 1)
                callback_port = int(port)
                await cdp.call("Page.navigate", {"url": entry_url})
                await cdp.until("document.querySelector('#agy-connect-join')?.hidden === false")
                self.assertTrue(await cdp.evaluate("location.hash === ''"))
                self.assertNotIn("bridge-code", cdp.api_requests)

                first_load = await cdp.evaluate("performance.timeOrigin")
                await cdp.call("Page.reload")
                await cdp.until(f"performance.timeOrigin !== {first_load} && "
                                "document.querySelector('#agy-connect-join')?.hidden === false")
                invite = hub.auth.invite(2, preapproved=True)
                await cdp.evaluate(f"""{{const input = document.querySelector('#invite');
                    input.value = {json.dumps(invite)};
                    input.dispatchEvent(new Event('input', {{bubbles:true}}));
                    document.querySelector('#check-seats').click();}}""")
                await cdp.until("document.querySelector('#join-seat-options')?.hidden === false")
                await cdp.evaluate("""{const input = document.querySelector('#name');
                    input.value = 'Isolated Edge test member';
                    input.dispatchEvent(new Event('input', {bubbles:true}));
                    document.querySelector('#join-submit').click();}""")
                await cdp.until("""document.querySelector('#agy-connect-panel')?.hidden === false &&
                    document.querySelector('#agy-connect-approve')?.disabled === false""")
                self.assertNotIn("bridge-code", cdp.api_requests)
                self.assertFalse(await cdp.evaluate(f"document.body.innerText.includes({json.dumps(state)})"))
                await cdp.pointer_click("#agy-connect-approve")
                await cdp.until("""location.pathname === '/callback' &&
                    document.querySelector('#status')?.textContent.includes('연결 요청을 받았습니다')""")
                self.assertTrue(await cdp.evaluate("location.search === '' && location.hash === '' && document.referrer === ''"))
                self.assertEqual(cdp.api_requests.count("bridge-code"), 1)
                self.assertFalse(cdp.errors, "unexpected browser console error")
                seat, token = await pairing
            finally:
                # The listener owns its socket and releases it at the bounded pairing deadline.
                with suppress(RuntimeError, ValueError):
                    await pairing

        self.assertEqual(seat, 2)
        with hub.auth.transaction() as db:
            actor = hub.auth.actor(db, token, "bridge")
        self.assertIsNotNone(actor, "no sandbox bridge session was created")
        self.assertEqual((actor["seat"], actor["role"], actor["provider"]), (2, "planner", "gemini"))
        result = request(hub.origin, "/api/call/read", {}, token)
        self.assertTrue(any(member["seat"] == 2 for member in result["members"]))
        if importlib.util.find_spec("mcp") is not None:
            await self.read_through_generated_config(hub.origin, token, profile.parent)
        return debug_port, callback_port

    async def read_through_generated_config(self, origin, token, root):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        env = {"TEAM_ROOM_HOME": str(root / "fixture-credentials")}
        with patch.dict(os.environ, env):
            save_profile("agy-planner-fixture", origin, token)
            config = configure_workspace(root, Path(sys.executable), "agy-planner-fixture")
        entry = json.loads(config.read_text(encoding="utf-8"))["mcpServers"]["team_room"]
        with open(os.devnull, "w") as errlog:
            async with stdio_client(StdioServerParameters(**entry, env=env), errlog=errlog) as (reader, writer):
                async with ClientSession(reader, writer) as session:
                    await session.initialize()
                    answer = await session.call_tool("room_read", {"data": {"limit": 1}})
                    self.assertFalse(answer.is_error)
                    self.assertTrue(any(m["seat"] == 2 for m in answer.structured_content["members"]))


if __name__ == "__main__":
    unittest.main()
