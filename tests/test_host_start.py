import json
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest.mock import patch

import host_start
import ip_share


class HostStartTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.settings = Path(self.tmp.name) / 'ip-share.json'

    def write(self, **values):
        self.settings.write_text(json.dumps({'ip': '8.8.8.8', 'public_port': 443, 'local_port': 443, **values}), encoding='utf-8')

    def test_event_date_is_passed_to_the_room_and_checked(self):
        with patch.dict(host_start.os.environ, {}, clear=False), patch.object(host_start, 'run') as run:
            host_start.os.environ.pop('FLOWROOM_EVENT_DATE', None)
            self.assertEqual(host_start.main(['--event-date', '2026-12-06']), 0)
            self.assertEqual(host_start.os.environ['FLOWROOM_EVENT_DATE'], '2026-12-06')
            run.assert_called_once()
            with self.assertRaises(SystemExit), patch('sys.stderr'):
                host_start.main(['--event-date', '12/06'])

    def test_saved_share_needs_the_hosts_earlier_consent(self):
        with patch.object(ip_share, 'SETTINGS', self.settings):
            with self.assertRaises(ValueError):
                ip_share.saved_settings()
            self.write()
            with self.assertRaises(ValueError):
                ip_share.saved_settings()
            self.write(accepted_terms=ip_share.TERMS)
            self.assertEqual(ip_share.saved_settings(), ('8.8.8.8', 443, 443))

    def test_share_opens_a_visible_window_until_the_host_consents_once(self):
        args = Namespace(no_lan=True, share='ip', no_share=False, no_main=True, main_client='claude')
        with patch.object(host_start, 'SHARE_SETTINGS', self.settings):
            share = host_start.build_children(args)[-1]
            self.assertEqual((share.name, share.console, share.argv[-1]), ('share', True, 'ip_share.py'))
            self.write(accepted_terms=ip_share.TERMS)
            share = host_start.build_children(args)[-1]
            self.assertEqual((share.console, share.argv[-1]), (False, '--saved'))

    def test_ngrok_share_runs_the_managed_share_without_a_window(self):
        share = host_start.build_children(Namespace(no_lan=True, share='ngrok', no_share=False, no_main=True))[-1]
        self.assertEqual((share.name, share.console, share.argv[-2:]), ('share', False, ['managed_share.py', '--replace']))
        self.assertEqual(len(host_start.build_children(Namespace(no_lan=True, share='ngrok', no_share=True, no_main=True))), 1)

    def test_main_runner_follows_every_run_with_room_and_sub_agent_tools(self):
        args = Namespace(no_lan=True, share='ip', no_share=True, no_main=False, main_client='claude')
        with patch.object(host_start, 'MAIN_DIR', Path(self.tmp.name)), patch('shutil.which', return_value='claude'):
            (Path(self.tmp.name) / '.mcp.json').write_text('{}', encoding='utf-8')
            main = host_start.build_children(args)[-1]
        self.assertIn('--all-runs', main.argv)
        cli = json.loads(main.argv[main.argv.index('--argv-json') + 1])
        self.assertEqual(cli[:4], ['claude', '-p', '--model', host_start.MAIN_MODEL])
        tools = cli[cli.index('--allowedTools') + 1:]
        self.assertEqual(set(tools) - {f'mcp__team_room__{t}' for t in host_start.MAIN_TOOLS}, set(host_start.MAIN_LOCAL_TOOLS))
        self.assertEqual(cli[cli.index('--permission-mode') + 1], 'bypassPermissions')
        fallback = json.loads(main.argv[main.argv.index('--fallback-argv-json') + 1])
        self.assertEqual(fallback[fallback.index('--model') + 1], host_start.MAIN_FALLBACK_MODEL)
        instructions = (Path(self.tmp.name) / 'CLAUDE.md').read_text(encoding='utf-8')
        self.assertIn('심사 기준', instructions)
        # Killing python.exe by name would take down this host's own room server, runner and bridge.
        self.assertIn('taskkill /IM python.exe', instructions)
        for name, (model, _) in host_start.SUB_AGENTS.items():
            agent = (Path(self.tmp.name) / '.claude' / 'agents' / f'{name}.md').read_text(encoding='utf-8')
            self.assertIn(f'model: {model}', agent)
            self.assertIn('그 PID로 끄고', agent)


if __name__ == '__main__':
    unittest.main()
