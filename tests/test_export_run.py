import itertools
from pathlib import Path
import tempfile
import unittest

from artifacts import Artifacts
from engine import Engine
import export_run

ONE = ['확인했습니다.']
MAIN = (0, 'main', 'claude')


class ExportRunTest(unittest.TestCase):
    def test_accepted_run_exports_record_result_and_builder_files(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / 'room.db'
            engine, artifacts = Engine(db), Artifacts(db)
            ids = itertools.count(1)
            call = lambda actor, action, guard=False, **data: engine.call(*actor, action, {'request_id': str(next(ids)), **data},
                                                                          guard=artifacts.guard if guard else None)
            run = call((1, 'planner', 'gemini'), 'start', topic='타이머 위젯', mode='direct')['run_id']
            call(MAIN, 'post', run_id=run, kind='spec', sentences=['목표: 타이머를 만든다.'], refs=[])
            task = call(MAIN, 'delegate', run_id=run, title='구현', paths=['builder-1/index.html'], assignee=1, provider='claude')['task_id']
            lease = call((1, 'builder', 'claude'), 'claim', run_id=run, task_id=task)['lease']
            put = artifacts.call(1, 'builder', 'claude', 'artifact_put', {'run_id': run, 'task_id': task, 'lease': lease,
                                                                         'files': {'builder-1/index.html': '<p>v1</p>'}})
            call((1, 'builder', 'claude'), 'submit', guard=True, run_id=run, task_id=task, lease=lease, artifact=put['artifact'], sentences=ONE)
            final = artifacts.call(0, 'main', 'claude', 'main_put', {'run_id': run, 'files': {'index.html': '<p>final</p>'}})['artifact']
            call(MAIN, 'candidate', guard=True, run_id=run, artifact=final)
            call(MAIN, 'decide', guard=True, run_id=run, artifact=final, refs=[], verdict='accepted', sentences=ONE)

            out = export_run.export(db, run, Path(folder) / 'test' / f'run-{run}')
            self.assertEqual((out / 'result' / 'index.html').read_text(encoding='utf-8'), '<p>final</p>')
            self.assertEqual((out / 'builders' / f'1-task{task}' / 'builder-1' / 'index.html').read_text(encoding='utf-8'), '<p>v1</p>')
            readme = (out / 'README.md').read_text(encoding='utf-8')
            self.assertIn('채택', readme)
            self.assertIn('목표: 타이머를 만든다.', readme)
            with self.assertRaises(ValueError):
                export_run.export(db, run, out)  # never overwrites an earlier export


if __name__ == '__main__':
    unittest.main()
