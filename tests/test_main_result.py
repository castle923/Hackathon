import itertools
from pathlib import Path
import tempfile
import unittest

from artifacts import Artifacts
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


if __name__ == '__main__':
    unittest.main()
