import asyncio
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import bridge


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if self.path == '/api/bridge-exchange' and body == {'code': 'one-time'}:
            response = {'token': 'test-secret'}
        elif self.path in ('/api/call/start', '/api/call/activity') and self.headers.get('Authorization') == 'Bearer test-secret':
            response = {'received': body}
        elif self.path == '/redirect':
            self.send_response(302)
            self.send_header('Location', '/leak')
            self.end_headers()
            return
        else:
            self.send_error(403)
            return
        encoded = json.dumps(response).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)


class BridgeTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.thread.join)
        self.addCleanup(self.server.shutdown)
        self.url = f'http://127.0.0.1:{self.server.server_port}'

    def test_url_and_redirect(self):
        for bad in ('http://example.com', 'https://user:pass@example.com', 'https://example.com/?token=x', 'https://example.com/path', 'file:///tmp/x'):
            with self.assertRaises(ValueError):
                bridge.validate_url(bad)
        with self.assertRaises(RuntimeError):
            bridge.request(self.url, '/redirect', {}, 'test-secret')

    def test_plain_http_private_ip_requires_explicit_trust(self):
        for url in ('http://192.168.1.5:7410', 'http://100.64.0.1:7410', 'http://172.31.1.3'):
            with self.assertRaises(ValueError):
                bridge.validate_url(url)
            self.assertEqual(bridge.validate_url(url, trusted_lan=True), url)
        for url in ('http://example.com', 'http://172.32.2.1', 'http://100.128.0.1', 'http://[fd00::1]'):
            with self.assertRaises(ValueError):
                bridge.validate_url(url, trusted_lan=True)
        with patch.dict(os.environ, {'TEAM_ROOM_HOME': self.temp.name}):
            bridge.save_profile('lan', 'http://192.168.1.5:7410', 'test-secret', trusted_lan=True)
            self.assertIs(bridge.load_profile('lan')['trusted_lan'], True)

    def test_pair_and_mcp(self):
        env = dict(os.environ, TEAM_ROOM_HOME=self.temp.name, TEAM_ROOM_PROFILE='test')
        script = str(Path(bridge.__file__).resolve())
        paired = subprocess.run([sys.executable, '-I', script, 'pair', '--url', self.url, '--profile', 'test'], input='one-time\n', text=True, capture_output=True, env=env, timeout=15)
        self.assertEqual(paired.returncode, 0, paired.stderr)
        self.assertNotIn('test-secret', paired.stdout + paired.stderr)
        raw = (Path(self.temp.name) / 'test.credential').read_bytes()
        if os.name == 'nt':
            self.assertNotIn(b'test-secret', raw)
        else:
            self.assertEqual((Path(self.temp.name) / 'test.credential').stat().st_mode & 0o777, 0o600)
        with patch.dict(os.environ, {'TEAM_ROOM_HOME': self.temp.name}):
            self.assertEqual(bridge.load_profile('test')['token'], 'test-secret')

        async def check():
            from mcp import ClientSession, StdioServerParameters
            from mcp.client.stdio import stdio_client
            params = StdioServerParameters(command=sys.executable, args=['-I', script], env=env)
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    result = await session.call_tool('room_start', {'data': {'topic': '테스트', 'request_id': '1'}})
                    self.assertFalse(result.is_error)
                    self.assertEqual(result.structured_content['received']['topic'], '테스트')
                    activity = {'request_id': '2', 'run_id': 1, 'state': 'thinking'}
                    report = await session.call_tool('room_activity', {'data': activity})
                    self.assertFalse(report.is_error)
                    self.assertEqual(report.structured_content['received'], activity)
        asyncio.run(check())


if __name__ == '__main__':
    unittest.main()
