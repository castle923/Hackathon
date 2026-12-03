import contextlib
import io
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import antigravity_connect as launch
import room_paths
import bridge


class ConnectTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {'TEAM_ROOM_HOME': str(self.root / 'profiles')}))
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.origin = 'https://example.org'
        self.profile = 'agy-planner-fixture'

    def test_room_specific_kit_needs_no_prompt(self):
        (self.root / 'team-address.txt').write_text(self.origin + '/\n', encoding='utf-8-sig')
        with patch.object(room_paths, 'ROOT', self.root), patch('builtins.input', side_effect=AssertionError):
            self.assertEqual(launch.room_address(), self.origin)

    def test_saved_lan_address_from_role_launcher_falls_back_to_prompt(self):
        (self.root / 'team-address.txt').write_text('http://192.168.0.99:7410\n', encoding='utf-8')
        with patch.object(room_paths, 'ROOT', self.root), patch('builtins.input', return_value=self.origin) as prompt:
            self.assertEqual(launch.room_address(), self.origin)
            prompt.assert_called_once()
        with patch.object(room_paths, 'ROOT', self.root), patch('builtins.input', side_effect=AssertionError):
            self.assertEqual(launch.room_address(trusted_lan=True), 'http://192.168.0.99:7410')

    def test_public_kit_prompts_for_team_address(self):
        with patch.object(room_paths, 'ROOT', self.root), patch('builtins.input', return_value=self.origin + '/') as prompt:
            self.assertEqual(launch.room_address(), self.origin)
            prompt.assert_called_once()

    def test_first_consent_then_reuse_readable_profile(self):
        with patch.object(launch, 'browser_pair', return_value=(2, 'fixture')) as pair, \
             patch.object(bridge, 'request', return_value={'runs': []}) as read:
            launch.connect(self.origin, self.profile, False)
            launch.connect(self.origin, self.profile, False)
            pair.assert_called_once_with(self.origin)
            self.assertEqual(read.call_count, 2)
            self.assertEqual(bridge.load_profile(self.profile)['token'], 'fixture')

    def test_code_connect_skips_browser_and_rejects_other_roles(self):
        exchange = {'token': 'coded', 'seat': 1, 'role': 'planner', 'provider': 'gemini'}
        with patch.object(bridge, 'request', side_effect=[exchange, {'runs': []}]), \
             patch.object(launch, 'browser_pair', side_effect=AssertionError), patch('getpass.getpass', return_value=' code '):
            launch.connect(self.origin, self.profile, False, with_code=True)
        self.assertEqual(bridge.load_profile(self.profile)['token'], 'coded')
        with patch.object(bridge, 'request', return_value={**exchange, 'role': 'builder', 'provider': 'claude'}):
            with self.assertRaises(ValueError):
                launch.code_pair(self.origin, lambda: 'code')

    def test_expired_role_reauthenticates_but_offline_preserves_profile(self):
        bridge.save_profile(self.profile, self.origin, 'old')
        with patch.object(bridge, 'request', side_effect=bridge.TemporaryTransportError('offline')), \
             patch.object(launch, 'browser_pair') as pair:
            with self.assertRaises(bridge.TemporaryTransportError):
                launch.connect(self.origin, self.profile, False)
            pair.assert_not_called()
            self.assertEqual(bridge.load_profile(self.profile)['token'], 'old')
        with patch.object(bridge, 'request', side_effect=[bridge.RoomHTTPError(401, ''), {'runs': []}]), \
             patch.object(launch, 'browser_pair', return_value=(2, 'new')):
            launch.connect(self.origin, self.profile, False)
        self.assertEqual(bridge.load_profile(self.profile)['token'], 'new')

    def test_first_start_creates_workspace_and_opens_cli_after_validation(self):
        with patch.object(Path, 'home', return_value=self.root), \
             patch.object(launch, 'prepare_agy', return_value=Path('agy.exe')), \
             patch.object(launch, 'prepare_python', return_value=Path('python.exe')), \
             patch.object(launch, 'configure_workspace') as config, \
             patch.object(launch, 'configure_app') as app, \
             patch.object(launch, 'browser_pair', return_value=(2, 'fixture')), \
             patch.object(bridge, 'request', return_value={'runs': []}), \
             patch.object(launch, 'launch_agy', return_value=0) as agy:
            self.assertEqual(launch.start(self.origin), 0)
            folder, _, profile = config.call_args.args
            app.assert_called_once_with(Path('python.exe'), profile)
            self.assertTrue(folder.is_dir())
            self.assertEqual(bridge.load_profile(profile)['url'], self.origin)
            agy.assert_called_once_with(Path('agy.exe'), folder)

    @unittest.skipUnless(os.name == 'nt' and shutil.which('py.exe'), 'Windows Python launcher required')
    def test_real_cmd_launches_from_extracted_path_with_spaces(self):
        folder = self.root / '팀원 폴더'
        folder.mkdir()
        shutil.copy(launch.ROOT / 'Antigravity-연결.cmd', folder)
        (folder / 'antigravity_connect.py').write_text(
            "from pathlib import Path\nPath('verified.txt').write_text(str(Path.cwd()), encoding='utf-8')\n",
            encoding='utf-8')
        result = subprocess.run([os.environ['COMSPEC'], '/d', '/c', 'Antigravity-연결.cmd'], cwd=folder,
                                stdin=subprocess.DEVNULL, capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr.decode('utf-8', errors='replace'))
        self.assertEqual((folder / 'verified.txt').read_text(encoding='utf-8'), str(folder))


if __name__ == '__main__':
    unittest.main()
