import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import room_paths


class RoomPathsTest(unittest.TestCase):
    def setUp(self):
        self.repo = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.repo / 'tests').mkdir()
        self.src = self.repo / 'src'
        self.src.mkdir()
        self.enterContext(patch.object(room_paths, 'ROOT', self.src))
        self.enterContext(patch.object(room_paths, '_REPO', self.repo))

    def test_state_from_before_the_src_move_is_carried_over_once(self):
        legacy = self.repo / '.room-state'
        legacy.mkdir()
        (legacy / 'room.sqlite3').write_bytes(b'existing room')
        (self.repo / 'team-address.txt').write_text('https://room.example\n', encoding='utf-8')
        self.assertEqual(room_paths.room_db(), self.src / '.room-state' / 'room.sqlite3')
        self.assertEqual(room_paths.room_db().read_bytes(), b'existing room')
        self.assertFalse(legacy.exists())
        self.assertEqual(room_paths.team_address_file().read_text(encoding='utf-8').strip(), 'https://room.example')
        # A later legacy folder (e.g. recreated by an old process) never overwrites the current state.
        legacy.mkdir()
        (legacy / 'room.sqlite3').write_bytes(b'stale')
        self.assertEqual(room_paths.room_db().read_bytes(), b'existing room')

    def test_locked_legacy_state_is_used_in_place(self):
        legacy = self.repo / '.room-state'
        legacy.mkdir()
        with patch.object(room_paths.os, 'replace', side_effect=PermissionError('in use')):
            self.assertEqual(room_paths.state_dir(), legacy)

    def test_extracted_member_kit_never_looks_outside_its_folder(self):
        os.rmdir(self.repo / 'tests')
        (self.repo / 'team-address.txt').write_text('https://unrelated.example\n', encoding='utf-8')
        self.assertEqual(room_paths.team_address_file(), self.src / 'team-address.txt')
        self.assertTrue((self.repo / 'team-address.txt').exists())


if __name__ == '__main__':
    unittest.main()
