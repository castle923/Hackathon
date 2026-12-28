import itertools
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from artifacts import Artifacts
import engine
from engine import Engine

ONE = ['확인했습니다.']
MAIN = (0, 'main', 'claude')


class MainSingleResultTest(unittest.TestCase):
    """Direct runs end with one project that main integrated, not the builders' folders side by side."""

    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix='flowroom-main-result-')
        self.addCleanup(scratch.cleanup)
        db = Path(scratch.name) / 'room.db'
        self.engine, self.artifacts = Engine(db), Artifacts(db)
        self.ids = itertools.count(1)
        self.rid = self.call((1, 'planner', 'gemini'), 'start', topic='할 일 앱', mode='direct')['run_id']
        self.call(MAIN, 'post', kind='spec', sentences=ONE, refs=[])

    def call(self, actor, action, guard=False, **data):
        data['request_id'] = str(next(self.ids))
        if getattr(self, 'rid', None):
            data['run_id'] = self.rid
        return self.engine.call(*actor, action, data, guard=self.artifacts.guard if guard else None)

    def put(self, actor, action, **data):
        return self.artifacts.call(*actor, action, {'run_id': self.rid, **data})

    def build(self, tasks, text):
        for seat, task in tasks:
            actor = (seat, 'builder', 'claude')
            lease = self.call(actor, 'claim', task_id=task)['lease']
            digest = self.put(actor, 'artifact_put', task_id=task, lease=lease, files={f'builder-{seat}/app.py': text})['artifact']
            self.call(actor, 'submit', guard=True, task_id=task, lease=lease, artifact=digest, sentences=ONE)

    def test_accepted_result_is_mains_single_project(self):
        tasks = [(seat, self.call(MAIN, 'delegate', title='같은 주제', paths=[f'builder-{seat}/app.py'], assignee=seat,
                                  provider='claude')['task_id']) for seat in (1, 2)]
        self.build(tasks, 'v1')
        early = self.put(MAIN, 'main_put', files={'app.py': 'draft'})['artifact']
        with self.assertRaises(RuntimeError):
            self.call(MAIN, 'candidate', guard=True, artifact=early)  # peer review comes first
        for (seat, _), (_, target) in zip(tasks, tasks[1:] + tasks[:1]):
            self.call((seat, 'builder', 'claude'), 'post', kind='peer_review', task_id=target, sentences=ONE)
        self.build(tasks, 'v2')
        with self.assertRaises(PermissionError):
            self.put((1, 'builder', 'claude'), 'main_put', files={'app.py': 'x'})
        project = {'app.py': 'print("integrated")\n', 'README.md': '# 할 일 앱\n'}
        digest = self.put(MAIN, 'main_put', files=project)['artifact']
        self.call(MAIN, 'candidate', guard=True, artifact=digest)
        self.call(MAIN, 'decide', guard=True, artifact=digest, refs=[], verdict='accepted', sentences=ONE)
        self.assertEqual(self.artifacts.release_files(self.rid, digest), project)


    def test_latest_candidate_can_be_taken_before_acceptance_once_main_stops_waiting(self):
        tasks = [(seat, self.call(MAIN, 'delegate', title='같은 주제', paths=[f'builder-{seat}/app.py'], assignee=seat,
                                  provider='claude')['task_id']) for seat in (1, 2)]
        self.build(tasks[:1], 'v1')  # builder 2 is still working when the wait runs out
        with self.assertRaises(RuntimeError):
            self.put(MAIN, 'main_put', files={'app.py': 'early'})
        project = {'app.py': 'print("best so far")\n'}
        with self.assertRaises(ValueError):
            self.artifacts.release_files(self.rid, 'f' * 64)
        with patch('engine.time.time', return_value=time.time() + engine.BUILDER_WAIT_SECONDS + 1):
            digest = self.put(MAIN, 'main_put', files=project)['artifact']
            self.call(MAIN, 'candidate', guard=True, artifact=digest)
        # Not accepted yet, but the team can already download the integrated candidate to submit.
        self.assertEqual(self.artifacts.release_files(self.rid, digest), project)
        with self.assertRaises(ValueError):
            self.artifacts.release_files(self.rid, 'f' * 64)

class FolderPathTest(unittest.TestCase):
    def test_folder_assignment_takes_files_beneath_it(self):
        from artifacts import matches_paths
        self.assertTrue(matches_paths({'builder-2/index.html': 'a', 'builder-2/tests/t.js': 'b'}, ['builder-2']))
        self.assertTrue(matches_paths({'builder-2/index.html': 'a'}, ['builder-2/']))
        self.assertFalse(matches_paths({'index.html': 'a'}, ['builder-2']))
        self.assertFalse(matches_paths({'builder-22/x': 'a'}, ['builder-2']))
        self.assertTrue(matches_paths({'a.py': 'x'}, ['a.py']))
        self.assertFalse(matches_paths({'a.py': 'x'}, ['a.py', 'b.py']))  # exact file paths stay required


if __name__ == '__main__':
    unittest.main()
