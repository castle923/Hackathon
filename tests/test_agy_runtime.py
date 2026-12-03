import codecs
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import agy_runtime as runtime


class AntigravityRuntimeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='flowroom agy test ')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.workspace = self.root / '팀 작업공간'
        self.workspace.mkdir()
        self.local = self.root / 'local app data'
        self.addCleanup(patch.stopall)
        patch.object(runtime, '_local_appdata', return_value=self.local).start()

    def test_finds_working_absolute_installation_without_using_current_directory(self):
        invalid = self.local / 'agy' / 'bin' / 'agy.exe'
        valid = self.root / 'authorized bin' / 'agy.exe'
        cwd_candidate = self.workspace / 'agy.exe'
        for path in (invalid, valid, cwd_candidate):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        with patch.object(Path, 'cwd', return_value=self.workspace), \
                patch.object(runtime.os, 'get_exec_path', return_value=['', 'relative', str(self.workspace), str(valid.parent)]), \
                patch.object(runtime, '_works', side_effect=[False, True]) as check:
            self.assertEqual(runtime.prepare_agy(), valid)
        self.assertEqual([call.args[0] for call in check.call_args_list],
                         [[str(invalid), '--version'], [str(valid), '--version']])

    def test_missing_cli_prompt_defaults_to_verified_install(self):
        agy = self.local / 'agy' / 'bin' / 'agy.exe'
        with patch.object(runtime, '_find_agy', return_value=None), \
                patch.object(runtime.sys.stdin, 'isatty', return_value=True), \
                patch('builtins.input', return_value=''), \
                patch.object(runtime, '_install_agy', return_value=agy) as install:
            self.assertEqual(runtime.prepare_agy(), agy)
        install.assert_called_once_with()

    def test_assume_yes_installs_without_prompt(self):
        agy = self.local / 'agy' / 'bin' / 'agy.exe'
        with patch.object(runtime, '_find_agy', return_value=None), \
                patch.object(runtime.sys.stdin, 'isatty', return_value=False), \
                patch('builtins.input') as prompt, \
                patch.object(runtime, '_install_agy', return_value=agy) as install:
            self.assertEqual(runtime.prepare_agy(assume_yes=True), agy)
        prompt.assert_not_called()
        install.assert_called_once_with()

    def test_cancelling_the_cli_prompt_does_not_open_or_install(self):
        with patch.object(runtime, '_find_agy', return_value=None), \
                patch.object(runtime.sys.stdin, 'isatty', return_value=True), \
                patch('builtins.input', return_value='n'), \
                patch.object(runtime.webbrowser, 'open') as browser, \
                patch.object(runtime, '_install_agy') as install:
            with self.assertRaises(RuntimeError):
                runtime.prepare_agy()
        browser.assert_not_called()
        install.assert_not_called()

    @unittest.skipUnless(os.name == 'nt', 'Windows CLI installer')
    def test_verified_install_and_integrity_failures(self):
        binary = b'MZ test fixture only'
        legitimate = runtime.DOWNLOAD_BASE + '/1.2.3-123/windows-x64/cli_windows_x64.exe'
        valid_hash = hashlib.sha512(binary).hexdigest()
        target = self.local / 'agy' / 'bin' / 'agy.exe'
        cases = [
            ('untrusted URL', 'https://example.invalid/agy.exe', valid_hash, 1, '설치 정보'),
            ('incorrect digest', legitimate, '0' * 128, 2, 'SHA-512 검증'),
            ('valid package', legitimate, valid_hash, 2, None),
        ]
        for label, url, sha512, requests, error in cases:
            with self.subTest(label), \
                    patch.dict(os.environ, PROCESSOR_ARCHITEW6432='', PROCESSOR_ARCHITECTURE='AMD64'), \
                    patch.object(runtime, 'build_opener') as build:
                opener = build.return_value
                manifest = json.dumps({'url': url, 'sha512': sha512}).encode()
                opener.open.side_effect = [io.BytesIO(manifest), io.BytesIO(binary)]
                if error:
                    with self.assertRaisesRegex(RuntimeError, error):
                        runtime._install_agy()
                    self.assertFalse(target.exists())
                else:
                    self.assertEqual(runtime._install_agy(), target)
                    self.assertEqual(target.read_bytes(), binary)
                self.assertEqual(opener.open.call_count, requests)
                self.assertEqual(opener.open.call_args_list[0].args[0],
                                 runtime.MANIFEST_BASE + '/windows_amd64.json')
                self.assertEqual(list(target.parent.glob('*.tmp')), [])

    def test_compatible_current_python_is_reused(self):
        with patch.object(runtime, '_works', return_value=True) as probe, \
                patch.object(runtime, '_setup_python') as setup:
            self.assertEqual(runtime.prepare_python(), Path(sys.executable).absolute())
        self.assertIn('from mcp.server.mcpserver import MCPServer', probe.call_args.args[0][-1])
        setup.assert_not_called()

    def test_incompatible_python_repairs_private_venv_and_installs_pinned_requirements(self):
        venv = self.local / 'Flowroom' / 'antigravity-venv'
        executable = venv / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
        probe_order = [False, True, False, False, True]
        with patch.object(runtime, '_works', side_effect=probe_order), \
                patch.object(runtime, '_setup_python') as setup:
            self.assertEqual(runtime.prepare_python(), executable)
        commands = [call.args[0] for call in setup.call_args_list]
        self.assertEqual([command[4] for command in commands], ['venv', 'ensurepip', 'pip'])
        self.assertEqual(commands[0][-1], str(venv))
        self.assertEqual(commands[1][0], str(executable))
        self.assertEqual(commands[2][0], str(executable))
        self.assertIn('--require-virtualenv', commands[2])
        self.assertEqual(commands[2][-2:], ['-r', str(runtime.PROJECT_DIR / 'requirements.txt')])

    def test_workspace_guide_is_written_once_and_never_overwritten(self):
        with tempfile.TemporaryDirectory() as folder:
            path = runtime.write_guide(Path(folder))
            self.assertIn('room_start', path.read_text(encoding='utf-8'))
            path.write_text('내 메모', encoding='utf-8')
            self.assertIsNone(runtime.write_guide(Path(folder)))
            self.assertEqual(path.read_text(encoding='utf-8'), '내 메모')

    def test_desktop_app_config_moves_to_a_new_room_profile(self):
        with tempfile.TemporaryDirectory() as home:
            python = Path(sys.executable).resolve()
            with patch.object(runtime, 'profile_path'):
                path = runtime.configure_app(python, 'agy-planner-old', Path(home))
                runtime.configure_app(python, 'agy-planner-new', Path(home))
            args = json.loads(path.read_text(encoding='utf-8'))['mcpServers']['team_room']['args']
            self.assertEqual(args[-1], 'agy-planner-new')

    def test_desktop_app_gets_team_room_in_global_config(self):
        home = self.workspace / 'home'
        path = home / '.gemini' / 'config' / 'mcp_config.json'
        path.parent.mkdir(parents=True)
        path.write_bytes(b'')  # the app may leave an empty file
        python = Path(sys.executable).absolute()
        self.assertEqual(runtime.configure_app(python, 'tester', home), path)
        entry = json.loads(path.read_text(encoding='utf-8'))['mcpServers']['team_room']
        self.assertEqual((entry['command'], entry['args'][-1]), (str(python), 'tester'))

    def test_workspace_preserves_other_config_and_accepts_bom(self):
        folder = self.workspace / '.agents'
        folder.mkdir()
        path = folder / 'mcp_config.json'
        existing = {'label': '팀', 'mcpServers': {'other': {'serverUrl': 'https://example.invalid'}}}
        path.write_bytes(codecs.BOM_UTF8 + json.dumps(existing, ensure_ascii=False).encode())
        python = Path(sys.executable).absolute()
        self.assertEqual(runtime.configure_workspace(self.workspace, python, 'tester'), path)
        data = json.loads(path.read_text(encoding='utf-8'))
        self.assertEqual(data['label'], existing['label'])
        self.assertEqual(data['mcpServers']['other'], existing['mcpServers']['other'])
        self.assertEqual(data['mcpServers']['team_room'], {
            'command': str(python),
            'args': ['-I', '-B', str(runtime.PROJECT_DIR / 'bridge.py'), 'serve', '--profile', 'tester'],
        })
        with patch.object(runtime.os, 'replace') as replace:
            self.assertEqual(runtime.configure_workspace(self.workspace, python, 'tester'), path)
        replace.assert_not_called()

    def test_workspace_refuses_invalid_or_unrelated_configuration(self):
        folder = self.workspace / '.agents'
        folder.mkdir()
        path = folder / 'mcp_config.json'
        cases = [
            b'{',
            b'{"other": "one", "other": "two"}',
            b'{"mcpServers": null}',
            b'{"mcpServers":{"team_room":{"serverUrl":"https://example.invalid"}}}',
        ]
        for original in cases:
            with self.subTest(original):
                path.write_bytes(original)
                with self.assertRaises(ValueError):
                    runtime.configure_workspace(self.workspace, Path(sys.executable), 'tester')
                self.assertEqual(path.read_bytes(), original)

    def test_workspace_refreshes_same_profile_and_preserves_its_fields(self):
        path = runtime.configure_workspace(self.workspace, Path(sys.executable), 'tester')
        config = json.loads(path.read_text(encoding='utf-8'))
        config['mcpServers']['team_room']['timeoutSeconds'] = 50
        path.write_text(json.dumps(config), encoding='utf-8')
        original = path.read_bytes()
        other_python = self.root / 'isolated Python' / 'python.exe'
        other_python.parent.mkdir()
        other_python.touch()
        with self.assertRaises(ValueError):
            runtime.configure_workspace(self.workspace, other_python, 'builder')
        self.assertEqual(path.read_bytes(), original)
        runtime.configure_workspace(self.workspace, other_python, 'tester')
        entry = json.loads(path.read_text(encoding='utf-8'))['mcpServers']['team_room']
        self.assertEqual(entry['command'], str(other_python))
        self.assertEqual(entry['timeoutSeconds'], 50)

    def test_workspace_refreshes_moved_kit_but_refuses_foreign_executable_options(self):
        python = Path(sys.executable)
        path = runtime.configure_workspace(self.workspace, python, 'tester')
        current = json.loads(path.read_text(encoding='utf-8'))
        entry = current['mcpServers']['team_room']
        current_arguments = entry['args'].copy()
        entry['args'][2] = str(self.root / 'old download' / 'bridge.py')
        for foreign_command, added_args in [
            (str(self.root / 'cmd.exe'), []),
            (str(python), ['--other']),
        ]:
            with self.subTest(foreign_command=foreign_command, added_args=added_args):
                foreign = {'command': foreign_command, 'args': entry['args'] + added_args}
                original = json.dumps({'mcpServers': {'team_room': foreign}})
                path.write_text(original, encoding='utf-8')
                with self.assertRaises(ValueError):
                    runtime.configure_workspace(self.workspace, python, 'tester')
                self.assertEqual(path.read_text(encoding='utf-8'), original)
        path.write_text(json.dumps(current), encoding='utf-8')
        runtime.configure_workspace(self.workspace, python, 'tester')
        updated = json.loads(path.read_text(encoding='utf-8'))['mcpServers']['team_room']
        self.assertEqual(updated['args'], current_arguments)

    def test_failed_atomic_replace_leaves_configuration_and_removes_staging_file(self):
        folder = self.workspace / '.agents'
        folder.mkdir()
        path = folder / 'mcp_config.json'
        path.write_bytes(b'{}')
        with patch.object(runtime.os, 'replace', side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                runtime.configure_workspace(self.workspace, Path(sys.executable), 'tester')
        self.assertEqual(path.read_bytes(), b'{}')
        self.assertEqual(list(folder.iterdir()), [path])

    def test_launch_uses_an_interactive_process_in_the_chosen_workspace(self):
        agy = self.root / 'agy.exe'
        agy.touch()
        with patch.object(runtime.subprocess, 'run', return_value=subprocess.CompletedProcess([], 7)) as run:
            self.assertEqual(runtime.launch_agy(agy, self.workspace), 7)
        run.assert_called_once_with([str(agy)], cwd=self.workspace, check=False)


if __name__ == '__main__':
    unittest.main()
