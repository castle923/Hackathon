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
        self.assertEqual((share.name, share.console, share.argv[-1]), ('share', False, 'managed_share.py'))
        self.assertEqual(len(host_start.build_children(Namespace(no_lan=True, share='ngrok', no_share=True, no_main=True))), 1)

    def test_main_runner_follows_every_run_with_only_room_tools(self):
        args = Namespace(no_lan=True, share='ip', no_share=True, no_main=False, main_client='claude')
        with patch.object(host_start, 'MAIN_DIR', Path(self.tmp.name)), patch('shutil.which', return_value='claude'):
            (Path(self.tmp.name) / '.mcp.json').write_text('{}', encoding='utf-8')
            main = host_start.build_children(args)[-1]
        self.assertIn('--all-runs', main.argv)
        cli = json.loads(main.argv[main.argv.index('--argv-json') + 1])
        self.assertEqual(cli[:2], ['claude', '-p'])
        self.assertTrue(all(tool.startswith('mcp__team_room__') for tool in cli[cli.index('--allowedTools') + 1:]))
        self.assertIn('claude -p', (Path(self.tmp.name) / 'CLAUDE.md').read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
