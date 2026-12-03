import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import bridge
import role_connect
import room_paths


ORIGIN = 'https://example.org'


class RoleConnectTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {'TEAM_ROOM_HOME': str(self.root / 'profiles')}))
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.python = Path(os.sys.executable)
        self.entry = {'command': str(self.python), 'args': ['-I', '-B', 'C:/kit/bridge.py', 'serve', '--profile', 'p']}

    def test_lan_address_needs_explicit_or_saved_trust(self):
        lan = 'http://192.168.0.99:7410'
        self.assertFalse(role_connect.lan_trust(ORIGIN, 'p', False))
        self.assertFalse(role_connect.lan_trust('http://127.0.0.1:8787', 'p', False))
        self.assertTrue(role_connect.lan_trust(lan, 'p', True))
        self.assertTrue(role_connect.lan_trust(lan, 'p', False, ask=lambda prompt: 'y'))
        with self.assertRaisesRegex(RuntimeError, '취소'):
            role_connect.lan_trust(lan, 'p', False, ask=lambda prompt: 'n')
        bridge.save_profile('p', lan, 'fixture', trusted_lan=True)
        self.assertTrue(role_connect.lan_trust(lan, 'p', False, ask=lambda prompt: 'n'))

    def test_profile_name_is_per_room_role_and_client(self):
        name = role_connect.profile_name(ORIGIN, 'claude', 'builder')
        bridge.profile_path(name)
        self.assertTrue(name.startswith('claude-builder-'))
        self.assertNotEqual(name, role_connect.profile_name(ORIGIN, 'codex', 'builder'))
        self.assertNotEqual(name, role_connect.profile_name('https://other.example', 'claude', 'builder'))

    def test_claude_config_preserves_other_servers_and_refuses_foreign_team_room(self):
        path = self.root / '.mcp.json'
        path.write_text(json.dumps({'mcpServers': {'other': {'command': 'x'}}}), encoding='utf-8')
        role_connect.write_claude_config(self.root, self.entry)
        data = json.loads(path.read_text(encoding='utf-8'))
        self.assertEqual(data['mcpServers']['other'], {'command': 'x'})
        self.assertEqual(data['mcpServers']['team_room'], self.entry)
        path.write_text(json.dumps({'mcpServers': {'team_room': {'command': 'someone-else'}}}), encoding='utf-8')
        with self.assertRaises(ValueError):
            role_connect.write_claude_config(self.root, self.entry)

    def test_codex_config_replaces_only_team_room_section(self):
        path = self.root / '.codex' / 'config.toml'
        path.parent.mkdir()
        path.write_text('model = "x"\n\n[mcp_servers.team_room]\ncommand = "old"\nargs = []\n\n[other]\na = 1\n',
                        encoding='utf-8')
        role_connect.write_codex_config(self.root, self.entry)
        text = path.read_text(encoding='utf-8')
        self.assertIn('model = "x"', text)
        self.assertIn('[other]\na = 1', text)
        self.assertNotIn('"old"', text)
        self.assertEqual(text.count('[mcp_servers.team_room]'), 1)
        self.assertIn(json.dumps(self.entry['command']), text)

    def test_cli_argv_limits_tools_to_role(self):
        argv = role_connect.cli_argv('claude', Path('C:/bin/claude.exe'), 'reviewer', self.root / '.mcp.json',
                                     self.entry, self.root)
        self.assertIn('mcp__team_room__room_post', argv)
        self.assertNotIn('mcp__team_room__room_submit', argv)
        self.assertIn('--strict-mcp-config', argv)
        codex = role_connect.cli_argv('codex', Path('C:/bin/codex.exe'), 'builder', self.root / 'c.toml',
                                      self.entry, self.root)
        self.assertEqual(codex[-1], '-')
        self.assertIn('--skip-git-repo-check', codex)
        self.assertIn('mcp_servers.team_room.args=' + json.dumps(self.entry['args']), codex)

    def test_builder_gets_opus_sub_agents_and_full_access_only_after_consent(self):
        claude = role_connect.cli_argv('claude', Path('C:/bin/claude.exe'), 'builder', self.root / '.mcp.json', self.entry, self.root)
        self.assertEqual(claude[claude.index('--model') + 1], role_connect.BUILDER_MODEL)
        self.assertEqual(claude[claude.index('--permission-mode') + 1], 'acceptEdits')
        self.assertIn('Agent', claude)
        full = role_connect.cli_argv('claude', Path('C:/bin/claude.exe'), 'builder', self.root / '.mcp.json', self.entry, self.root, True)
        self.assertEqual(full[full.index('--permission-mode') + 1], 'bypassPermissions')
        codex = role_connect.cli_argv('codex', Path('C:/bin/codex.exe'), 'builder', self.root / 'c.toml', self.entry, self.root, True)
        self.assertIn('sandbox_workspace_write.network_access=true', codex)
        folder = self.root / 'consent'
        self.assertFalse(role_connect.full_access_consent(folder, False, ask=lambda prompt: 'no'))
        self.assertTrue(role_connect.full_access_consent(folder, False, ask=lambda prompt: 'AGREE'))
        self.assertTrue(role_connect.full_access_consent(folder, False, ask=lambda prompt: 'no'))  # kept once given
        _, entry = role_connect.prepare_role_dir(self.root / 'b', 'claude', self.python, 'p', 'builder')
        self.assertEqual(entry['args'][-2:], ['--max-calls', str(role_connect.MAX_CALLS)])
        self.assertIn('심사 기준', (self.root / 'b' / 'AGENTS.md').read_text(encoding='utf-8'))
        # The runner and room bridge on this laptop are python too, so agents must never kill python by name.
        for name in ('CLAUDE.md', 'AGENTS.md'):
            self.assertIn('taskkill /IM python.exe', (self.root / 'b' / name).read_text(encoding='utf-8'))

    def test_saved_profile_reused_and_expired_one_repaired(self):
        profile = role_connect.profile_name(ORIGIN, 'claude', 'builder')
        self.assertFalse(role_connect.profile_works(ORIGIN, profile))
        with patch.object(bridge, 'request', return_value={'token': 'fresh'}):
            role_connect.pair(ORIGIN, profile, 'claude', 'builder', read_code=lambda prompt: ' code ')
        with patch.object(bridge, 'request', return_value={'runs': []}):
            self.assertTrue(role_connect.profile_works(ORIGIN, profile))
        with patch.object(bridge, 'request', side_effect=bridge.RoomHTTPError(401, '')):
            self.assertFalse(role_connect.profile_works(ORIGIN, profile))
        with patch.object(bridge, 'request', side_effect=bridge.TemporaryTransportError('offline')):
            with self.assertRaises(bridge.TemporaryTransportError):
                role_connect.profile_works(ORIGIN, profile)
        self.assertEqual(bridge.load_profile(profile)['token'], 'fresh')

    def test_run_choice_hides_closed_runs_and_actor_must_match(self):
        runs = [{'id': 1, 'stage': 'accepted', 'topic': 'old'}, {'id': 3, 'stage': 'proposal', 'topic': '앱\n주제'}]
        with patch.object(bridge, 'request', return_value={'runs': runs}):
            self.assertEqual([run['id'] for run in role_connect.open_runs(ORIGIN, 't')], [3])
        with patch('builtins.input', return_value='2'):
            self.assertEqual(role_connect.choose_run([runs[1]]), 3)
        with patch('builtins.input', return_value='1'):
            self.assertEqual(role_connect.choose_run([runs[1]]), role_connect.ALL_RUNS)
        self.assertEqual(role_connect.choose_run([]), role_connect.ALL_RUNS)
        actor = {'seat': 2, 'role': 'builder', 'provider': 'claude'}
        with patch.object(bridge, 'request', return_value={'actor': actor}):
            self.assertEqual(role_connect.check_actor(ORIGIN, 't', 3, 'claude', 'builder'), actor)
            with self.assertRaisesRegex(RuntimeError, '다른 역할'):
                role_connect.check_actor(ORIGIN, 't', 3, 'codex', 'builder')

    def test_start_pairs_prepares_folder_and_starts_runner(self):
        actor = {'seat': 2, 'role': 'builder', 'provider': 'claude'}
        def server(url, endpoint, data, token=None, **kwargs):
            if endpoint == '/api/bridge-exchange':
                return {'token': 'fixture'}
            if endpoint.endswith('/next'):
                return {'actor': actor}
            return {'runs': [{'id': 3, 'stage': 'proposal', 'topic': '앱'}]}
        args = argparse.Namespace(role='builder', client='claude', room=ORIGIN, run_id=None, reconnect=False, trusted_lan=False, all_runs=False)
        with patch.object(role_connect, 'ROOT', self.root), patch.object(room_paths, 'ROOT', self.root), \
             patch.object(Path, 'home', return_value=self.root), \
             patch.object(role_connect, 'find_cli', return_value=self.python), \
             patch.object(role_connect, 'prepare_python', return_value=self.python), \
             patch.object(role_connect, 'pair') as paired, \
             patch.object(bridge, 'request', side_effect=server), \
             patch('builtins.input', return_value='2'), \
             patch.object(role_connect, 'Runner') as runner:
            bridge.save_profile(role_connect.profile_name(ORIGIN, 'claude', 'builder'), ORIGIN, 'fixture')
            self.assertEqual(role_connect.start(args), 0)
            paired.assert_not_called()
        profile, run_id, argv, cwd = runner.call_args.args
        self.assertEqual(run_id, 3)
        self.assertTrue((Path(cwd) / '.mcp.json').is_file())
        self.assertEqual(runner.call_args.kwargs['timeout'], role_connect.RUNNER_TIMEOUT)
        runner.return_value.run.assert_called_once()
        self.assertEqual((self.root / 'team-address.txt').read_text(encoding='utf-8').strip(), ORIGIN)

    def test_address_saved_only_after_pairing_succeeds(self):
        args = argparse.Namespace(role='builder', client='claude', room=ORIGIN, run_id=3, reconnect=True, trusted_lan=False, all_runs=False)
        with patch.object(role_connect, 'ROOT', self.root), patch.object(room_paths, 'ROOT', self.root), \
             patch.object(role_connect, 'find_cli', return_value=self.python), \
             patch.object(role_connect, 'pair', side_effect=bridge.RoomHTTPError(400, 'bad code')):
            with self.assertRaises(bridge.RoomHTTPError):
                role_connect.start(args)
        self.assertFalse((self.root / 'team-address.txt').exists())
        (self.root / 'team-address.txt').write_text('https://old.example\n', encoding='utf-8')
        with patch.object(role_connect, 'ROOT', self.root), patch.object(room_paths, 'ROOT', self.root):
            role_connect.remember_address(ORIGIN)
        self.assertEqual((self.root / 'team-address.txt').read_text(encoding='utf-8').strip(), ORIGIN)

    def test_codex_npm_shim_uses_native_binary_or_refuses(self):
        shim_dir = self.root / 'npm'
        shim_dir.mkdir()
        (shim_dir / 'codex.cmd').write_text('@echo off\n', encoding='utf-8')
        with patch.object(role_connect.shutil, 'which', return_value=str(shim_dir / 'codex.cmd')):
            with self.assertRaisesRegex(RuntimeError, 'codex.exe'):
                role_connect.find_cli('codex')
            native = shim_dir / 'node_modules/@openai/codex/vendor/x86_64-pc-windows-msvc/codex/codex.exe'
            native.parent.mkdir(parents=True)
            native.write_bytes(b'')
            self.assertEqual(role_connect.find_cli('codex'), native)

    def test_menu_without_input_names_the_options(self):
        with patch('builtins.input', side_effect=EOFError), self.assertRaisesRegex(RuntimeError, '--role'):
            role_connect.choose('역할', role_connect.ROLE_NAMES)

    def test_atomic_write_leaves_no_temp_file_on_failure(self):
        with self.assertRaises(UnicodeEncodeError):
            role_connect._write_atomic(self.root / 'x.json', '\ud800')
        self.assertEqual(list(self.root.glob('.flowroom-*.tmp')), [])

    @unittest.skipUnless(os.name == 'nt' and shutil.which('py.exe'), 'Windows Python launcher required')
    def test_real_cmd_launches_role_script(self):
        folder = self.root / '팀원 폴더'
        folder.mkdir()
        shutil.copy(role_connect.ROOT / 'CLI-역할-연결.cmd', folder)
        (folder / 'role_connect.py').write_text(
            "import sys\nfrom pathlib import Path\nPath('verified.txt').write_text(' '.join(sys.argv[1:]), encoding='utf-8')\n",
            encoding='utf-8')
        result = subprocess.run([os.environ['COMSPEC'], '/d', '/c', 'CLI-역할-연결.cmd', '--reconnect'], cwd=folder,
                                stdin=subprocess.DEVNULL, capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr.decode('utf-8', errors='replace'))
        self.assertEqual((folder / 'verified.txt').read_text(encoding='utf-8'), '--reconnect')


if __name__ == '__main__':
    unittest.main()
