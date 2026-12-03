from contextlib import closing
import itertools
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from artifacts import Artifacts
from engine import Engine
import publish_results

ONE = ['확인했습니다.']
MAIN = (0, 'main', 'claude')


def git(*args, cwd):
    subprocess.run(['git', *args], cwd=cwd, check=True, capture_output=True, text=True)


@unittest.skipUnless(shutil.which('git'), 'git is required')
class PublishResultsTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix='flowroom-publish-')
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.remote = self.root / 'remote.git'
        git('init', '--quiet', '--bare', '-b', 'main', str(self.remote), cwd=self.root)
        seed = self.root / 'seed'
        git('clone', '--quiet', str(self.remote), str(seed), cwd=self.root)
        (seed / 'README.md').write_text('repo\n', encoding='utf-8')
        git('-c', 'user.name=t', '-c', 'user.email=t@example.invalid', 'add', '.', cwd=seed)
        git('-c', 'user.name=t', '-c', 'user.email=t@example.invalid', 'commit', '--quiet', '-m', 'init', cwd=seed)
        git('push', '--quiet', 'origin', 'HEAD:main', cwd=seed)
        # A stand-in for the GitHub CLI: "pr create" prints a URL, "pr merge" succeeds.
        self.gh = self.root / 'gh.cmd'
        self.gh.write_text('@echo off\r\nif "%2"=="create" echo https://example.invalid/pull/1\r\nexit /b 0\r\n', encoding='ascii')
        self.db = self.root / 'room.db'

    def accepted_run(self):
        engine, artifacts = Engine(self.db), Artifacts(self.db)
        ids = itertools.count(1)
        call = lambda actor, action, guard=False, **data: engine.call(*actor, action, {'request_id': str(next(ids)), **data},
                                                                      guard=artifacts.guard if guard else None)
        run = call((1, 'planner', 'gemini'), 'start', topic='뽀모도로 타이머', mode='direct')['run_id']
        call(MAIN, 'post', run_id=run, kind='spec', sentences=['목표: 타이머.'], refs=[])
        task = call(MAIN, 'delegate', run_id=run, title='구현', paths=['builder-1/app.js'], assignee=1, provider='claude')['task_id']
        lease = call((1, 'builder', 'claude'), 'claim', run_id=run, task_id=task)['lease']
        put = artifacts.call(1, 'builder', 'claude', 'artifact_put', {'run_id': run, 'task_id': task, 'lease': lease,
                                                                     'files': {'builder-1/app.js': 'v1'}})
        call((1, 'builder', 'claude'), 'submit', guard=True, run_id=run, task_id=task, lease=lease, artifact=put['artifact'], sentences=ONE)
        final = artifacts.call(0, 'main', 'claude', 'main_put', {'run_id': run, 'files': {'app.js': 'final'}})['artifact']
        call(MAIN, 'candidate', guard=True, run_id=run, artifact=final)
        call(MAIN, 'decide', guard=True, run_id=run, artifact=final, refs=[], verdict='accepted', sentences=ONE)
        return run

    @unittest.skipUnless(os.name == 'nt', 'the gh stand-in is a Windows batch file')
    def test_accepted_run_is_pushed_to_test_folder_and_recorded_once(self):
        run = self.accepted_run()
        self.assertEqual(publish_results.pending_runs(self.db), [run])
        identity = {'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@example.invalid', 'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@example.invalid'}
        with patch.dict(os.environ, identity):
            url = publish_results.publish(self.db, run, str(self.remote), self.root / 'clone', gh=str(self.gh))
        self.assertEqual(url, 'https://example.invalid/pull/1')
        shown = subprocess.run(['git', 'show', f'results/run-{run}:test/run-{run}/result/app.js'], cwd=self.remote,
                               capture_output=True, text=True, check=True).stdout
        self.assertEqual(shown, 'final')
        self.assertEqual(publish_results.pending_runs(self.db), [])
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute('SELECT state, folder FROM publications').fetchone(), ('merged', f'test/run-{run}'))

    @unittest.skipUnless(os.name == 'nt', 'the gh stand-in is a Windows batch file')
    def test_a_failed_merge_is_retried_on_the_same_pull_request(self):
        run = self.accepted_run()
        # gh stand-in with memory: "pr create" opens #1 (and counts), the first "pr merge" fails, "pr list" shows #1.
        state = self.root / 'gh-state'
        state.mkdir()
        self.gh.write_text('\r\n'.join([
            '@echo off',
            f'set "S={state}"',
            'if "%2"=="create" (echo x>>"%S%\\creates" & echo https://example.invalid/pull/1 & exit /b 0)',
            'if "%2"=="list" (if exist "%S%\\creates" echo [{"url":"https://example.invalid/pull/1","state":"OPEN"}]) & exit /b 0',
            'if "%2"=="merge" (if not exist "%S%\\failed" (echo x>"%S%\\failed" & exit /b 1))',
            'exit /b 0', '']), encoding='ascii')
        identity = {'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@example.invalid', 'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@example.invalid'}
        with patch.dict(os.environ, identity):
            with self.assertRaises(RuntimeError):
                publish_results.publish(self.db, run, str(self.remote), self.root / 'clone', gh=str(self.gh))
            self.assertEqual(publish_results.pending_runs(self.db), [run])
            url = publish_results.publish(self.db, run, str(self.remote), self.root / 'clone', gh=str(self.gh))
        self.assertEqual(url, 'https://example.invalid/pull/1')
        self.assertEqual(len((state / 'creates').read_text().split()), 1)  # opened once, merged on the retry
        self.assertEqual(publish_results.pending_runs(self.db), [])


if __name__ == '__main__':
    unittest.main()
