import tempfile
import sqlite3
import time
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import unittest
from pathlib import Path

import engine
from engine import Engine


class EngineTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.engine = Engine(Path(self.tmp.name) / 'state.db')
        self.n = 0
        self.sentences = ['검토했습니다.'] * 15

    def call(self, seat, role, agent_provider, action, **data):
        self.n += 1
        if action != 'read':
            data.setdefault('request_id', str(self.n))
        return self.engine.call(seat, role, agent_provider, action, data)

    def post(self, seat, kind, **data):
        return self.call(seat, 'main', 'gemini', 'post', run_id=self.run, kind=kind, sentences=self.sentences, refs=data.pop('refs', []), **data)['event_id']

    def prepare(self):
        self.run = self.call(1, 'main', 'gemini', 'start', topic='주제', mode='proposal')['run_id']
        proposals = [self.post(i, 'proposal') for i in range(1, 5)]
        for i in range(1, 5):
            self.post(i, 'rebuttal', refs=[proposals[i % 4]])
        self.post(4, 'spec')

    def test_full_flow_and_idempotency(self):
        self.prepare()
        data = {'run_id': self.run, 'title': '작업', 'paths': ['a', 'b'], 'assignee': 2, 'provider': 'codex', 'request_id': 'fixed'}
        first = self.engine.call(4, 'main', 'gemini', 'delegate', data)
        self.assertEqual(first, self.engine.call(4, 'main', 'gemini', 'delegate', data))
        with self.assertRaises(RuntimeError):
            self.engine.call(4, 'main', 'gemini', 'delegate', {**data, 'title': '변경'})
        task = first['task_id']
        lease = self.call(2, 'builder', 'codex', 'claim', run_id=self.run, task_id=task)['lease']
        child = self.call(2, 'builder', 'codex', 'delegate', run_id=self.run, parent_id=task, lease=lease, title='하위', paths=['b'], assignee=3, provider='claude')['task_id']
        child_lease = self.call(3, 'builder', 'claude', 'claim', run_id=self.run, task_id=child)['lease']
        with self.assertRaises(RuntimeError):
            self.call(2, 'builder', 'codex', 'submit', run_id=self.run, task_id=task, lease=lease, artifact='a'*64, sentences=self.sentences)
        self.call(3, 'builder', 'claude', 'submit', run_id=self.run, task_id=child, lease=child_lease, artifact='b'*64, sentences=self.sentences)
        self.call(2, 'builder', 'codex', 'submit', run_id=self.run, task_id=task, lease=lease, artifact='a'*64, sentences=self.sentences)
        candidate = 'c'*64
        self.call(4, 'main', 'gemini', 'candidate', run_id=self.run, artifact=candidate, evidence='검증됨')
        reviews = []
        for seat, provider in [(1, 'codex'), (4, 'claude')]:
            reviews.append(self.call(seat, 'reviewer', provider, 'post', run_id=self.run, kind='review', artifact=candidate, verdict='approve', refs=[], sentences=self.sentences)['event_id'])
        replies = []
        for seat, provider, other in [(1, 'codex', reviews[1]), (4, 'claude', reviews[0])]:
            replies.append(self.call(seat, 'reviewer', provider, 'post', run_id=self.run, kind='reply', artifact=candidate, refs=[other], sentences=self.sentences)['event_id'])
        result = self.call(4, 'main', 'gemini', 'decide', run_id=self.run, artifact=candidate, refs=reviews+replies, verdict='accepted', sentences=self.sentences)
        self.assertEqual(result['stage'], 'accepted')
        self.assertNotIn(lease, str(self.call(1, 'main', 'gemini', 'read', run_id=self.run)))

    def test_revocation_and_permissions(self):
        self.prepare()
        tid = self.call(4, 'main', 'gemini', 'delegate', run_id=self.run, title='작업', paths=['x'], assignee=1, provider='codex')['task_id']
        lease = self.call(1, 'builder', 'codex', 'claim', run_id=self.run, task_id=tid)['lease']
        self.engine.revoke(1)
        with self.assertRaises(RuntimeError):
            self.call(1, 'builder', 'codex', 'renew', run_id=self.run, task_id=tid, lease=lease)
        with self.assertRaises(PermissionError):
            self.call(2, 'main', 'gemini', 'cancel', run_id=self.run)
        self.assertNotEqual(lease, self.call(1, 'builder', 'codex', 'claim', run_id=self.run, task_id=tid)['lease'])

    def test_concurrent_claim_has_one_winner(self):
        self.prepare()
        tid = self.call(4, 'main', 'gemini', 'delegate', run_id=self.run, title='작업', paths=['x'], assignee=1, provider='codex')['task_id']
        def claim(number):
            try:
                return self.engine.call(1, 'builder', 'codex', 'claim', {'run_id': self.run, 'task_id': tid, 'request_id': f'race-{number}'})
            except RuntimeError:
                return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(claim, range(2)))
        self.assertEqual(sum(result is not None for result in results), 1)

    def test_reconnect_and_reclaim_after_expiry(self):
        seats = patch('engine.MAX_SEATS', 4)  # at most MAX_SEATS live leases at once
        seats.start()
        self.addCleanup(seats.stop)
        self.prepare()
        ids = [self.call(4, 'main', 'gemini', 'delegate', run_id=self.run, title=f'구현 {i}', paths=[f'f{i}.py'], assignee=2, provider='codex')['task_id'] for i in range(5)]
        def claim(task):
            return self.call(2, 'builder', 'codex', 'claim', run_id=self.run, task_id=task)['lease']
        leases = [claim(task) for task in ids[:4]]
        with self.assertRaises(RuntimeError):
            claim(ids[4])
        before = self.call(1, 'main', 'gemini', 'read', run_id=self.run, limit=50)
        self.engine = Engine(self.engine.db_path)
        self.assertEqual(before, self.call(1, 'main', 'gemini', 'read', run_id=self.run, limit=50))
        with closing(sqlite3.connect(self.engine.db_path)) as db, db:
            db.execute('UPDATE tasks SET expires=0 WHERE id=?', (ids[0],))
        self.assertNotEqual(leases[0], claim(ids[0]))
        with self.assertRaises(RuntimeError):
            self.call(2, 'builder', 'codex', 'submit', run_id=self.run, task_id=ids[0], lease=leases[0], artifact='a'*64, sentences=self.sentences)

    def test_sentence_boundaries_and_deadline(self):
        self.run = self.call(1, 'main', 'gemini', 'start', topic='주제', mode='proposal')['run_id']
        for count in (14, 21):
            with self.assertRaises(ValueError):
                self.call(1, 'main', 'gemini', 'post', run_id=self.run, kind='proposal', refs=[], sentences=['문장입니다.'] * count)
        for invalid in ('첫째. 둘째.', '첫째.\n둘째.', '끝나지 않음'):
            with self.assertRaises(ValueError):
                self.call(1, 'main', 'gemini', 'post', run_id=self.run, kind='proposal', refs=[], sentences=[invalid] * 15)
        self.call(1, 'main', 'gemini', 'post', run_id=self.run, kind='proposal', refs=[], sentences=['문장입니다.'] * 15, secret='must-not-appear')
        self.call(2, 'main', 'gemini', 'post', run_id=self.run, kind='proposal', refs=[], sentences=['문장입니다.'] * 20)
        state = self.call(3, 'main', 'gemini', 'next', run_id=self.run)
        self.assertIn('proposal', state['instruction'])
        self.assertNotIn('must-not-appear', str(state))
        with closing(sqlite3.connect(self.engine.db_path)) as db, db:
            db.execute('UPDATE runs SET deadline=? WHERE id=?', (time.time()-1, self.run))
        self.assertEqual(self.call(1, 'main', 'gemini', 'read', run_id=self.run)['runs'][0]['stage'], 'expired')
        with self.assertRaises(RuntimeError):
            self.post(3, 'proposal')
        self.assertEqual(self.engine.stop(self.run)['stage'], 'cancelled')

    def test_legacy_deadlines_are_cleared_on_open_and_mixed_version_start(self):
        path = Path(self.tmp.name) / 'legacy-deadlines.db'
        now = time.time()
        old_deadline = now - 7 * 60 * 60 + 45 * 60
        future_deadline = now + 45 * 60
        finished = ('accepted', 'blocked', 'cancelled')
        with closing(sqlite3.connect(path, isolation_level=None)) as legacy:
            legacy.execute('CREATE TABLE runs(id INTEGER PRIMARY KEY, topic TEXT NOT NULL, stage TEXT NOT NULL, candidate TEXT, round INTEGER NOT NULL DEFAULT 0, deadline REAL, workflow_version INTEGER NOT NULL DEFAULT 1)')
            legacy.executemany('INSERT INTO runs(topic,stage,deadline,workflow_version) VALUES(?,?,?,2)', [
                ('만료로 보였던 주제', 'proposal', old_deadline),
                ('진행 중인 주제', 'proposal', future_deadline),
                *((stage, stage, old_deadline) for stage in finished),
            ])
            self.engine = Engine(path)
            mixed = legacy.execute('INSERT INTO runs(topic,stage,deadline,workflow_version) VALUES(?,?,?,?)', ('구버전 주제', 'proposal', future_deadline, 2)).lastrowid
            self.assertIsNone(legacy.execute('SELECT deadline FROM runs WHERE id=?', (mixed,)).fetchone()[0])

        with patch('engine.time.time', return_value=now + 7 * 60 * 60 + 1):
            runs = {r['id']: r for r in self.call(4, 'planner', 'gemini', 'read')['runs']}
            for run in (1, 2, mixed):
                with self.subTest(run=run):
                    self.assertEqual(runs[run]['stage'], 'proposal')
                    self.assertIsNone(runs[run]['deadline'])
                    job = self.call(4, 'planner', 'gemini', 'runner_next', run_id=run)
                    self.assertTrue(job['active'])
                    self.assertTrue(job['runnable'])
                    self.call(4, 'planner', 'gemini', 'post', run_id=run, kind='proposal', refs=[], sentences=self.sentences)
            for run, stage in enumerate(finished, start=3):
                with self.subTest(stage=stage):
                    self.assertEqual(runs[run]['stage'], stage)
                    self.assertEqual(runs[run]['deadline'], old_deadline)
                    self.assertFalse(self.call(4, 'planner', 'gemini', 'runner_next', run_id=run)['active'])
                    with self.assertRaises(RuntimeError):
                        self.call(4, 'planner', 'gemini', 'post', run_id=run, kind='proposal', refs=[], sentences=self.sentences)

    def test_casefold_and_completed_scope_conflicts(self):
        self.prepare()
        tid = self.call(4, 'main', 'gemini', 'delegate', run_id=self.run, title='작업', paths=['Dir/File.txt'], assignee=2, provider='codex')['task_id']
        lease = self.call(2, 'builder', 'codex', 'claim', run_id=self.run, task_id=tid)['lease']
        self.call(2, 'builder', 'codex', 'submit', run_id=self.run, task_id=tid, lease=lease, artifact='a'*64, sentences=self.sentences)
        for path in ('dir/file.TXT', 'Dir', 'NUL.txt', '../bad'):
            with self.assertRaises((ValueError, RuntimeError)):
                self.call(4, 'main', 'gemini', 'delegate', run_id=self.run, title='다른 작업', paths=[path], assignee=3, provider='claude')

    def test_activity_scope_identity_expiry_and_revoke(self):
        run1 = self.call(1, 'main', 'gemini', 'start', topic='첫 실행', mode='proposal')['run_id']
        run2 = self.call(2, 'main', 'gemini', 'start', topic='둘째 실행', mode='proposal')['run_id']
        now = time.time()
        data = {'run_id': run1, 'request_id': 'activity-fixed', 'state': 'thinking'}
        with patch('engine.time.time', return_value=now):
            result = self.engine.call(1, 'main', 'gemini', 'activity', data)
            self.call(1, 'builder', 'codex', 'activity', run_id=run1, state='working')
            self.call(2, 'main', 'gemini', 'activity', run_id=run2, state='waiting')
            self.assertEqual(len(self.call(1, 'main', 'gemini', 'read', run_id=run1)['activities']), 2)
            self.assertEqual(len(self.call(1, 'main', 'gemini', 'read')['activities']), 3)
            self.assertEqual(len(self.call(1, 'main', 'gemini', 'read', run_id=run1)['events']), 1)
            with self.assertRaises(ValueError):
                self.call(1, 'main', 'gemini', 'activity', run_id=run1, state='thinking', text='private')
            with self.assertRaises(PermissionError):
                self.engine.call(0, 'host', 'host', 'activity', {'run_id':run1, 'request_id':'host', 'state':'working'})
        with patch('engine.time.time', return_value=now + 30):
            self.assertEqual(self.engine.call(1, 'main', 'gemini', 'activity', data), result)
            self.assertEqual(self.call(1, 'main', 'gemini', 'read', run_id=run1)['activities'][1]['expires'], result['expires'])
        self.engine.revoke(1)
        self.assertEqual(self.call(2, 'main', 'gemini', 'read', run_id=run1)['activities'], [])
        with patch('engine.time.time', return_value=now + 91):
            self.assertEqual(self.call(2, 'main', 'gemini', 'read')['activities'], [])
        self.call(2, 'main', 'gemini', 'activity', run_id=run2, state='thinking')
        self.engine.stop(run2)
        self.assertEqual(self.call(2, 'main', 'gemini', 'read', run_id=run2)['activities'], [])
        with self.assertRaises(RuntimeError):
            self.call(2, 'main', 'gemini', 'activity', run_id=run2, state='waiting')

    def test_activity_adds_table_to_existing_database(self):
        path = Path(self.tmp.name) / 'legacy.db'
        with closing(sqlite3.connect(path)) as db, db:
            db.execute('CREATE TABLE runs(id INTEGER PRIMARY KEY, topic TEXT NOT NULL, stage TEXT NOT NULL, candidate TEXT, round INTEGER NOT NULL DEFAULT 0)')
        old = Engine(path)
        run = old.call(1, 'main', 'gemini', 'start', {'topic':'기존 DB', 'request_id':'old-start', 'mode':'proposal'})['run_id']
        old.call(1, 'main', 'gemini', 'activity', {'run_id':run, 'request_id':'old-activity', 'state':'waiting'})
        self.assertEqual(old.call(1, 'main', 'gemini', 'read', {'run_id':run})['activities'][0]['state'], 'waiting')

    def test_revision_requires_review_and_invalidates_old_round(self):
        self.prepare()
        task = self.call(4, 'main', 'gemini', 'delegate', run_id=self.run, title='상위', paths=['a','b'], assignee=2, provider='codex')['task_id']
        lease = self.call(2, 'builder', 'codex', 'claim', run_id=self.run, task_id=task)['lease']
        child = self.call(2, 'builder', 'codex', 'delegate', run_id=self.run, parent_id=task, lease=lease, title='하위', paths=['b'], assignee=3, provider='claude')['task_id']
        child_lease = self.call(3, 'builder', 'claude', 'claim', run_id=self.run, task_id=child)['lease']
        self.call(3, 'builder', 'claude', 'submit', run_id=self.run, task_id=child, lease=child_lease, artifact='b'*64, sentences=self.sentences)
        self.call(2, 'builder', 'codex', 'submit', run_id=self.run, task_id=task, lease=lease, artifact='a'*64, sentences=self.sentences)
        self.call(4, 'main', 'gemini', 'candidate', run_id=self.run, artifact='c'*64, evidence='검증')
        with self.assertRaises(RuntimeError):
            self.call(4, 'main', 'gemini', 'revise', run_id=self.run, task_ids=[child])
        with self.assertRaises(PermissionError):
            self.call(2, 'reviewer', 'codex', 'post', run_id=self.run, kind='review', artifact='c'*64, verdict='approve', refs=[], sentences=self.sentences)
        reviews = [self.call(s, 'reviewer', p, 'post', run_id=self.run, kind='review', artifact='c'*64, verdict='block', refs=[], sentences=self.sentences)['event_id'] for s,p in [(1,'codex'),(4,'claude')]]
        for s,p,other in [(1,'codex',reviews[1]),(4,'claude',reviews[0])]:
            self.call(s, 'reviewer', p, 'post', run_id=self.run, kind='reply', artifact='c'*64, refs=[other], sentences=self.sentences)
        self.call(4, 'main', 'gemini', 'revise', run_id=self.run, task_ids=[child])
        newlease = self.call(3, 'builder', 'claude', 'claim', run_id=self.run, task_id=child)['lease']
        self.assertNotEqual(newlease, child_lease)
        self.call(3, 'builder', 'claude', 'submit', run_id=self.run, task_id=child, lease=newlease, artifact='d'*64, sentences=self.sentences)
        self.assertEqual(self.call(4, 'main', 'gemini', 'candidate', run_id=self.run, artifact='e'*64, evidence='검증')['round'], 2)
        with self.assertRaises(RuntimeError):
            self.call(4, 'main', 'gemini', 'decide', run_id=self.run, artifact='e'*64, refs=reviews, verdict='accepted', sentences=self.sentences)

    def test_spec_starts_immediately_by_default(self):
        self.run = self.call(1, 'planner', 'gemini', 'start', topic='요청')['run_id']
        self.assertEqual(engine.MERGE_SECONDS, 0)
        self.assertEqual(self.call(0, 'main', 'gemini', 'next', run_id=self.run)['next_action']['action_key'].split(':')[6], 'spec')

    def test_spec_starts_after_merge_window_with_fewer_than_four_requests(self):
        window = patch('engine.MERGE_SECONDS', 90)  # the merge window is optional (FLOWROOM_MERGE_SECONDS)
        window.start()
        self.addCleanup(window.stop)
        base = time.time()
        with patch('engine.time.time', return_value=base):
            self.run = self.call(1, 'planner', 'gemini', 'start', topic='요청 1')['run_id']
            self.assertEqual(self.call(2, 'planner', 'gemini', 'start', topic='요청 2')['run_id'], self.run)
            waiting = self.call(0, 'main', 'gemini', 'next', run_id=self.run)['next_action']
            self.assertFalse(waiting['runnable'])
            self.assertIn('모으는 중', waiting['instruction'])
        # Two of four seats asked; once the window passes after the last request main writes the spec anyway.
        with patch('engine.time.time', return_value=base + engine.MERGE_SECONDS + 1):
            ready = self.call(0, 'main', 'gemini', 'next', run_id=self.run)['next_action']
        self.assertTrue(ready['runnable'])
        self.assertIn('명세로 병합', ready['instruction'])

    def test_direct_request_runs_without_other_seats_and_loops_on_main_review(self):
        one = ['확인했습니다.']
        # A single member's request goes straight to the main seat; no proposal gate.
        self.run = self.call(1, 'planner', 'gemini', 'start', topic='요청', mode='direct')['run_id']
        with patch('engine.MERGE_SECONDS', 0):
            self.assertIn('병합', self.call(0, 'main', 'gemini', 'next', run_id=self.run)['next_action']['instruction'])
        with self.assertRaises(RuntimeError):
            self.call(1, 'planner', 'gemini', 'post', run_id=self.run, kind='proposal', sentences=one, refs=[])
        with self.assertRaises(PermissionError):
            self.call(4, 'planner', 'gemini', 'post', run_id=self.run, kind='spec', sentences=one, refs=[])
        self.call(0, 'main', 'gemini', 'post', run_id=self.run, kind='spec', sentences=one, refs=[])
        task = self.call(0, 'main', 'gemini', 'delegate', run_id=self.run, title='구현', paths=['a.py'], assignee=3, provider='claude')['task_id']
        self.assertEqual(self.call(3, 'builder', 'claude', 'next', run_id=self.run)['next_action']['task_id'], task)
        lease = self.call(3, 'builder', 'claude', 'claim', run_id=self.run, task_id=task)['lease']
        self.call(3, 'builder', 'claude', 'submit', run_id=self.run, task_id=task, lease=lease, artifact='a'*64, sentences=one)
        self.assertEqual(self.call(0, 'main', 'gemini', 'candidate', run_id=self.run, artifact='c'*64, evidence='main-review')['round'], 1)
        # Tester reports first; the reviewer then gathers builder and tester results for main.
        self.assertEqual(self.call(1, 'reviewer', 'codex', 'next', run_id=self.run)['next_action']['runnable'], False)
        with self.assertRaises(RuntimeError):
            self.call(1, 'reviewer', 'codex', 'post', run_id=self.run, kind='review', artifact='c'*64, verdict='block', refs=[], sentences=one)
        with self.assertRaises(PermissionError):
            self.call(3, 'tester', 'claude', 'test_report', run_id=self.run, artifact='c'*64, passed=True, sentences=one)
        self.assertEqual(self.call(2, 'tester', 'claude', 'next', run_id=self.run)['next_action']['action_key'].split(':')[6], 'test_report')
        report = self.call(2, 'tester', 'claude', 'test_report', run_id=self.run, artifact='c'*64, passed=False, sentences=one)['event_id']
        # Builders-only rooms have no reviewer, so main may judge right away; reports that exist still bind it.
        self.assertTrue(self.call(0, 'main', 'gemini', 'next', run_id=self.run)['next_action']['runnable'])
        review = self.call(1, 'reviewer', 'codex', 'post', run_id=self.run, kind='review', artifact='c'*64, verdict='block', refs=[report], sentences=one)['event_id']
        self.assertEqual(self.call(0, 'main', 'gemini', 'next', run_id=self.run)['next_action']['action_key'].split(':')[6], 'decide')
        with self.assertRaises(RuntimeError):
            self.call(0, 'main', 'gemini', 'decide', run_id=self.run, artifact='c'*64, refs=[review], verdict='blocked', sentences=one)
        # Main finds the result lacking and orders rework.
        self.assertEqual(self.call(0, 'main', 'gemini', 'revise', run_id=self.run, task_ids=[task])['stage'], 'work')
        lease = self.call(3, 'builder', 'claude', 'claim', run_id=self.run, task_id=task)['lease']
        self.call(3, 'builder', 'claude', 'submit', run_id=self.run, task_id=task, lease=lease, artifact='b'*64, sentences=one)
        self.call(0, 'main', 'gemini', 'candidate', run_id=self.run, artifact='d'*64, evidence='main-review')
        with self.assertRaises(RuntimeError):
            self.call(0, 'main', 'gemini', 'decide', run_id=self.run, artifact='d'*64, refs=[review], verdict='accepted', sentences=one)
        report = self.call(2, 'tester', 'claude', 'test_report', run_id=self.run, artifact='d'*64, passed=True, sentences=one)['event_id']
        review = self.call(1, 'reviewer', 'codex', 'post', run_id=self.run, kind='review', artifact='d'*64, verdict='approve', refs=[report], sentences=one)['event_id']
        with self.assertRaises(RuntimeError):
            self.call(0, 'main', 'gemini', 'decide', run_id=self.run, artifact='d'*64, refs=[review], verdict='accepted', sentences=one)
        result = self.call(0, 'main', 'gemini', 'decide', run_id=self.run, artifact='d'*64, refs=[report, review], verdict='accepted', sentences=one)
        self.assertEqual(result['stage'], 'accepted')

    def test_builders_only_run_is_judged_by_main_alone(self):
        one = ['확인했습니다.']
        self.run = self.call(1, 'planner', 'gemini', 'start', topic='요청', mode='direct')['run_id']
        self.call(0, 'main', 'gemini', 'post', run_id=self.run, kind='spec', sentences=one, refs=[])
        tasks = [self.call(0, 'main', 'gemini', 'delegate', run_id=self.run, title='같은 주제 구현', paths=[f'builder-{s}/app.py'],
                           assignee=s, provider='claude')['task_id'] for s in (1, 2)]
        def build(art):
            for seat, task in zip((1, 2), tasks):
                lease = self.call(seat, 'builder', 'claude', 'claim', run_id=self.run, task_id=task)['lease']
                self.call(seat, 'builder', 'claude', 'submit', run_id=self.run, task_id=task, lease=lease, artifact=art+str(seat)*63, sentences=one)
        build('a')
        # Two builders: they review each other (1->2, 2->1) before main may integrate.
        with self.assertRaises(RuntimeError):
            self.call(0, 'main', 'gemini', 'candidate', run_id=self.run, artifact='c'*64, evidence='main-review')
        self.assertFalse(self.call(0, 'main', 'gemini', 'next', run_id=self.run)['next_action']['runnable'])
        job = self.call(1, 'builder', 'claude', 'next', run_id=self.run)['next_action']
        self.assertEqual(job['action_key'].split(':')[6], 'peer_review')
        with self.assertRaises(PermissionError):
            self.call(1, 'builder', 'claude', 'post', run_id=self.run, kind='peer_review', task_id=tasks[0], sentences=one)
        self.call(1, 'builder', 'claude', 'post', run_id=self.run, kind='peer_review', task_id=tasks[1], sentences=one)
        self.call(2, 'builder', 'claude', 'post', run_id=self.run, kind='peer_review', task_id=tasks[0], sentences=one)
        # All reviewed: tasks reopen once so each builder improves from the comments, then main integrates.
        again = self.call(1, 'builder', 'claude', 'next', run_id=self.run)['next_action']
        self.assertEqual(again['action_key'].split(':')[6], 'claim')
        self.assertIn('peer_review', again['instruction'])
        self.assertTrue(any(r['kind'] == 'peer_review' for r in again['context']['references']))
        build('b')
        self.assertIn('room_main_put', self.call(0, 'main', 'gemini', 'next', run_id=self.run)['next_action']['instruction'])
        self.call(0, 'main', 'gemini', 'candidate', run_id=self.run, artifact='c'*64, evidence='main-review')
        self.assertEqual(self.call(0, 'main', 'gemini', 'next', run_id=self.run)['next_action']['action_key'].split(':')[6], 'decide')
        self.assertEqual(self.call(0, 'main', 'gemini', 'revise', run_id=self.run, task_ids=[tasks[0]])['stage'], 'work')
        lease = self.call(1, 'builder', 'claude', 'claim', run_id=self.run, task_id=tasks[0])['lease']
        self.call(1, 'builder', 'claude', 'submit', run_id=self.run, task_id=tasks[0], lease=lease, artifact='e'*64, sentences=one)
        # Rework rounds skip peer review: main integrates the rework straight away.
        self.assertNotIn(':peer_review:', (self.call(2, 'builder', 'claude', 'next', run_id=self.run)['next_action']['action_key'] or '') + ':')
        with self.assertRaises(PermissionError):
            self.call(1, 'builder', 'claude', 'post', run_id=self.run, kind='peer_review', task_id=tasks[1], sentences=one)
        self.call(0, 'main', 'gemini', 'candidate', run_id=self.run, artifact='d'*64, evidence='main-review')
        result = self.call(0, 'main', 'gemini', 'decide', run_id=self.run, artifact='d'*64, refs=[], verdict='accepted', sentences=one)
        self.assertEqual(result['stage'], 'accepted')

    def builders_only_run(self, seats=(1, 2)):
        one = ['확인했습니다.']
        self.run = self.call(1, 'planner', 'gemini', 'start', topic='요청', mode='direct')['run_id']
        self.call(0, 'main', 'gemini', 'post', run_id=self.run, kind='spec', sentences=one, refs=[])
        tasks = [self.call(0, 'main', 'gemini', 'delegate', run_id=self.run, title='같은 주제 구현', paths=[f'builder-{s}/app.py'],
                           assignee=s, provider='claude')['task_id'] for s in seats]
        # While builders work main builds its reference once, then waits.
        self.assertEqual(self.main_action()['action_key'].split(':')[6], 'reference')
        self.call(0, 'main', 'gemini', 'post', run_id=self.run, kind='reference', sentences=['기준 구현과 시험을 만들었습니다.'], refs=[])
        with self.assertRaises(PermissionError):
            self.call(0, 'main', 'gemini', 'post', run_id=self.run, kind='reference', sentences=one, refs=[])
        return tasks

    def submit(self, seat, task, art):
        lease = self.call(seat, 'builder', 'claude', 'claim', run_id=self.run, task_id=task)['lease']
        self.call(seat, 'builder', 'claude', 'submit', run_id=self.run, task_id=task, lease=lease, artifact=art, sentences=['확인했습니다.'])

    def main_action(self):
        return self.call(0, 'main', 'gemini', 'next', run_id=self.run)['next_action']

    def test_unfinished_peer_review_is_dropped_after_the_wait(self):
        tasks = self.builders_only_run()
        self.submit(1, tasks[0], 'a'*64)
        self.submit(2, tasks[1], 'b'*64)
        self.assertFalse(self.main_action()['runnable'])  # waiting for peer review
        later = time.time() + engine.PEER_WAIT_SECONDS + 1
        with patch('engine.time.time', return_value=later):
            self.assertEqual(self.main_action()['action_key'].split(':')[6], 'candidate')
            self.assertNotIn(':peer_review:', (self.call(1, 'builder', 'claude', 'next', run_id=self.run)['next_action']['action_key'] or '') + ':')
            self.call(0, 'main', 'gemini', 'candidate', run_id=self.run, artifact='c'*64, evidence='main-review')

    def test_peer_review_is_skipped_after_its_cutoff_time(self):
        tasks = self.builders_only_run()
        self.submit(1, tasks[0], 'a'*64)
        self.submit(2, tasks[1], 'b'*64)
        with patch('engine.PEER_UNTIL', '00:00'):
            self.assertEqual(self.main_action()['action_key'].split(':')[6], 'candidate')

    def test_after_the_decision_deadline_main_closes_without_waiting_for_builders(self):
        one = ['확인했습니다.']
        tasks = self.builders_only_run()
        self.submit(1, tasks[0], 'a'*64)  # builder 2 never submits
        self.assertFalse(self.main_action()['runnable'])
        with self.assertRaises(RuntimeError):
            self.call(0, 'main', 'gemini', 'candidate', run_id=self.run, artifact='c'*64, evidence='main-review')
        with patch('engine.DECIDE_BY', '00:00'):
            job = self.main_action()
            self.assertEqual(job['action_key'].split(':')[6], 'candidate')
            self.assertIn('판정 마감', job['instruction'])
            self.call(0, 'main', 'gemini', 'candidate', run_id=self.run, artifact='c'*64, evidence='main-review')
            self.assertIn('판정 마감', self.main_action()['instruction'])
            with self.assertRaises(RuntimeError):
                self.call(0, 'main', 'gemini', 'revise', run_id=self.run, task_ids=[tasks[0]])
            result = self.call(0, 'main', 'gemini', 'decide', run_id=self.run, artifact='c'*64, refs=[], verdict='accepted', sentences=one)
        self.assertEqual(result['stage'], 'accepted')

    def test_clock_rules_hold_only_on_the_event_day(self):
        evening_before = time.mktime((2026, 12, 5, 20, 0, 0, 0, 0, -1))
        event_day = time.mktime((2026, 12, 6, 16, 50, 0, 0, 0, -1))
        with patch('engine.DECIDE_BY', '16:45'), patch('engine.EVENT_DATE', '2026-12-06'):
            self.assertFalse(engine.decision_due(evening_before))
            self.assertTrue(engine.decision_due(event_day))
        with patch('engine.DECIDE_BY', '16:45'), patch('engine.EVENT_DATE', ''):
            self.assertTrue(engine.decision_due(evening_before))

    def test_after_the_deadline_main_closes_a_run_that_has_no_tasks(self):
        one = ['확인했습니다.']
        self.run = self.call(1, 'planner', 'gemini', 'start', topic='요청', mode='direct')['run_id']
        self.call(0, 'main', 'gemini', 'post', run_id=self.run, kind='spec', sentences=one, refs=[])
        with patch('engine.DECIDE_BY', '00:00'):
            job = self.main_action()
            self.assertEqual(job['action_key'].split(':')[6], 'candidate')
            self.call(0, 'main', 'gemini', 'candidate', run_id=self.run, artifact='c'*64, evidence='main-review')
            result = self.call(0, 'main', 'gemini', 'decide', run_id=self.run, artifact='c'*64, refs=[], verdict='accepted', sentences=one)
        self.assertEqual(result['stage'], 'accepted')

    def test_builders_start_no_new_work_after_the_deadline(self):
        tasks = self.builders_only_run()
        with patch('engine.DECIDE_BY', '00:00'):
            job = self.call(1, 'builder', 'claude', 'next', run_id=self.run)['next_action']
            self.assertFalse(job['runnable'])
            self.assertIn('판정 마감', job['instruction'])
        self.assertTrue(self.call(1, 'builder', 'claude', 'next', run_id=self.run)['next_action']['runnable'])

    def test_main_is_told_to_use_peer_reviews_cut_short(self):
        tasks = self.builders_only_run()
        self.submit(1, tasks[0], 'a'*64)
        self.submit(2, tasks[1], 'b'*64)
        self.call(1, 'builder', 'claude', 'post', run_id=self.run, kind='peer_review', task_id=tasks[1], sentences=['확인했습니다.'])
        with patch('engine.time.time', return_value=time.time() + engine.PEER_WAIT_SECONDS + 1):
            job = self.main_action()
        self.assertEqual(job['action_key'].split(':')[6], 'candidate')
        self.assertIn('peer_review 의견을 통합에 반영', job['instruction'])

    def test_main_stops_waiting_for_a_stalled_builder_after_the_wait(self):
        tasks = self.builders_only_run()
        self.submit(1, tasks[0], 'a'*64)  # builder 2 never submits
        self.assertFalse(self.main_action()['runnable'])
        with self.assertRaises(RuntimeError):
            self.call(0, 'main', 'gemini', 'candidate', run_id=self.run, artifact='c'*64, evidence='main-review')
        later = time.time() + engine.BUILDER_WAIT_SECONDS + 1
        with patch('engine.time.time', return_value=later):
            job = self.main_action()
            self.assertEqual(job['action_key'].split(':')[6], 'candidate')
            self.assertIn(f'#{tasks[1]}', job['instruction'])
            self.call(0, 'main', 'gemini', 'candidate', run_id=self.run, artifact='c'*64, evidence='main-review')

    def limit(self, seat, seen):
        with closing(sqlite3.connect(Path(self.tmp.name) / 'state.db')) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS runner_presence(run_id INTEGER, seat INTEGER, role TEXT, provider TEXT, state TEXT, last_seen REAL, PRIMARY KEY(run_id,seat,role,provider))')
            db.execute("INSERT OR REPLACE INTO runner_presence VALUES(?,?,'builder','claude','limited',?)", (self.run, seat, seen))

    def test_work_of_a_builder_at_its_plan_limit_is_handed_to_another(self):
        tasks = self.builders_only_run()
        self.submit(1, tasks[0], 'a'*64)
        self.limit(2, time.time() - engine.LIMIT_SEEN_SECONDS - 1)  # an old report does not count
        self.assertFalse(self.main_action()['runnable'])
        self.limit(2, time.time())
        job = self.main_action()
        self.assertEqual(job['action_key'].split(':')[6], 'delegate')
        self.assertIn('사용량 한도', job['instruction'])
        self.assertIn(f'#{tasks[1]}', job['instruction'])
        self.call(0, 'main', 'gemini', 'delegate', run_id=self.run, task_id=tasks[1], assignee=1, provider='claude')
        self.assertFalse(self.main_action()['runnable'])  # handed over: nothing left to reassign
        self.submit(1, tasks[1], 'b'*64)

    def presence(self, seat, seen, state='idle', run=None):
        with closing(sqlite3.connect(Path(self.tmp.name) / 'state.db')) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS runner_presence(run_id INTEGER, seat INTEGER, role TEXT, provider TEXT, state TEXT, last_seen REAL, PRIMARY KEY(run_id,seat,role,provider))')
            db.execute("INSERT OR REPLACE INTO runner_presence VALUES(?,?,'builder','claude',?,?)", (run or self.run, seat, state, seen))

    def test_work_of_a_builder_whose_runner_went_quiet_is_handed_to_another(self):
        tasks = self.builders_only_run()
        self.submit(1, tasks[0], 'a'*64)
        # A seat that never ran a runner (working by hand) is not judged by silence.
        self.assertFalse(self.main_action()['runnable'])
        quiet = time.time() - engine.SILENT_SECONDS - 1
        self.presence(2, time.time())
        self.assertFalse(self.main_action()['runnable'])
        # No report on this run yet, but the runner still reports on another open run: it is alive.
        with closing(sqlite3.connect(Path(self.tmp.name) / 'state.db')) as db, db:
            db.execute('DELETE FROM runner_presence')
        self.presence(2, time.time(), run=self.run + 100)
        self.assertFalse(self.main_action()['runnable'])
        self.presence(2, quiet, run=self.run + 100)
        job = self.main_action()
        self.assertEqual(job['action_key'].split(':')[6], 'delegate')
        self.assertIn('러너 신호', job['instruction'])
        self.assertIn(f'#{tasks[1]}', job['instruction'])
        # Its runner reported on this run once and then went quiet.
        self.presence(2, time.time(), run=self.run + 100)
        self.presence(2, quiet)
        self.assertIn(f'#{tasks[1]}', self.main_action()['instruction'])
        self.call(0, 'main', 'gemini', 'delegate', run_id=self.run, task_id=tasks[1], assignee=1, provider='claude')
        self.assertFalse(self.main_action()['runnable'])
        self.submit(1, tasks[1], 'b'*64)

    def test_a_seat_holding_two_tasks_never_reviews_itself(self):
        one = ['확인했습니다.']
        tasks = self.builders_only_run()
        extra = self.call(0, 'main', 'gemini', 'delegate', run_id=self.run, title='추가 화면', paths=['builder-1/extra.py'],
                          assignee=1, provider='claude')['task_id']
        for seat, task, art in ((1, tasks[0], 'a'), (2, tasks[1], 'b'), (1, extra, 'c')):
            self.submit(seat, task, art*64)
        job = self.call(1, 'builder', 'claude', 'next', run_id=self.run)['next_action']
        self.assertIn(f'작업 {tasks[1]} ', job['instruction'])
        with self.assertRaises(PermissionError):
            self.call(1, 'builder', 'claude', 'post', run_id=self.run, kind='peer_review', task_id=extra, sentences=one)
        self.call(1, 'builder', 'claude', 'post', run_id=self.run, kind='peer_review', task_id=tasks[1], sentences=one)
        self.assertNotIn(':peer_review:', (self.call(1, 'builder', 'claude', 'next', run_id=self.run)['next_action']['action_key'] or '') + ':')
        # Seat 2 reviews both of seat 1's tasks, then everyone improves.
        for target in (tasks[0], extra):
            job = self.call(2, 'builder', 'claude', 'next', run_id=self.run)['next_action']
            self.assertIn(f'작업 {target} ', job['instruction'])
            self.call(2, 'builder', 'claude', 'post', run_id=self.run, kind='peer_review', task_id=target, sentences=one)
        self.assertEqual(self.call(1, 'builder', 'claude', 'next', run_id=self.run)['next_action']['action_key'].split(':')[6], 'claim')

    def test_main_integrates_earlier_work_when_nobody_resubmits_after_peer_review(self):
        one = ['확인했습니다.']
        tasks = self.builders_only_run()
        self.submit(1, tasks[0], 'a'*64)
        self.submit(2, tasks[1], 'b'*64)
        self.call(1, 'builder', 'claude', 'post', run_id=self.run, kind='peer_review', task_id=tasks[1], sentences=one)
        self.call(2, 'builder', 'claude', 'post', run_id=self.run, kind='peer_review', task_id=tasks[0], sentences=one)
        self.assertFalse(self.main_action()['runnable'])  # both reopened for improvement, nobody came back
        with patch('engine.time.time', return_value=time.time() + engine.BUILDER_WAIT_SECONDS + 1):
            job = self.main_action()
            self.assertEqual(job['action_key'].split(':')[6], 'candidate')
            self.assertIn('그 전에 제출한 결과물', job['instruction'])
            self.call(0, 'main', 'gemini', 'candidate', run_id=self.run, artifact='c'*64, evidence='main-review')

    def test_decision_deadline_only_counts_once_reached(self):
        day = time.mktime((2026, 12, 6, 16, 44, 0, 0, 0, -1))
        with patch('engine.DECIDE_BY', '16:45'):
            self.assertFalse(engine.decision_due(day))
            self.assertTrue(engine.decision_due(day + 60))
            self.assertEqual(engine.decide_note(day), '')
        with patch('engine.DECIDE_BY', ''):
            self.assertFalse(engine.decision_due(day + 60))

    def test_freeze_note_appears_only_after_the_freeze_time(self):
        with patch('engine.FREEZE_AT', '17:00'):
            day = time.mktime((2026, 12, 6, 16, 59, 0, 0, 0, -1))
            self.assertEqual(engine.freeze_note(day), '')
            self.assertIn('동결', engine.freeze_note(day + 120))
        with patch('engine.FREEZE_AT', ''):
            self.assertEqual(engine.freeze_note(day + 120), '')

    def test_direct_requests_from_two_members_run_side_by_side(self):
        first = self.call(1, 'planner', 'gemini', 'start', topic='하나', mode='direct')['run_id']
        second = self.call(3, 'planner', 'gemini', 'start', topic='둘', mode='direct')['run_id']
        runs = {r['id']: r['stage'] for r in self.call(4, 'planner', 'gemini', 'read')['runs']}
        self.assertEqual((runs[first], runs[second]), ('spec', 'spec'))
        with self.assertRaises(ValueError):
            self.call(1, 'planner', 'gemini', 'start', topic='셋', mode='other')
        # Without a mode a member's request joins the direct run still waiting for its spec; the four-seat flow is opt-in.
        plain = self.call(2, 'planner', 'gemini', 'start', topic='기본')['run_id']
        self.assertEqual(plain, second)
        legacy = self.call(2, 'planner', 'gemini', 'start', topic='제안', mode='proposal')['run_id']
        versions = {r['id']: (r['workflow_version'], r['stage']) for r in self.call(4, 'planner', 'gemini', 'read')['runs']}
        self.assertEqual((versions[plain], versions[legacy]), ((3, 'spec'), (2, 'proposal')))
        # The central Main Agent never takes turns in four-seat runs.
        self.assertFalse(self.call(0, 'main', 'claude', 'next', run_id=legacy)['next_action']['runnable'])
        # The central Main Agent (seat 0) is outside the member seats and always starts direct runs.
        own = self.call(0, 'main', 'claude', 'start', topic='main 요청')['run_id']
        self.assertEqual({r['id']: r['workflow_version'] for r in self.call(0, 'main', 'claude', 'read')['runs']}[own], 3)
        with self.assertRaises(PermissionError):
            self.call(0, 'builder', 'claude', 'read')

    def test_planner_requests_merge_into_one_spec_then_each_command_is_its_own_run(self):
        window = patch('engine.MERGE_SECONDS', 90)  # the merge window is optional (FLOWROOM_MERGE_SECONDS)
        window.start()
        self.addCleanup(window.stop)
        one = ['확인했습니다.']
        seats = patch('engine.MAX_SEATS', 4)  # a four-member room: the spec starts as soon as all four asked
        seats.start()
        self.addCleanup(seats.stop)
        first = self.call(1, 'planner', 'gemini', 'start', topic='같은 주제')
        self.assertNotIn('merged', first)
        self.run = first['run_id']
        # Main waits for the other planners while the merge window is open.
        self.assertFalse(self.call(0, 'main', 'claude', 'next', run_id=self.run)['next_action']['runnable'])
        for seat in (2, 3):
            joined = self.call(seat, 'planner', 'gemini', 'start', topic=f'{seat}번 관점의 같은 주제')
            self.assertEqual((joined['run_id'], joined['merged']), (self.run, True))
        self.assertFalse(self.call(0, 'main', 'claude', 'next', run_id=self.run)['next_action']['runnable'])
        self.call(4, 'planner', 'gemini', 'start', topic='4번 관점')
        job = self.call(0, 'main', 'claude', 'next', run_id=self.run)['next_action']
        self.assertEqual(job['action_key'].split(':')[6], 'spec')
        self.assertEqual([r['kind'] for r in job['context']['references']], ['start', 'input', 'input', 'input'])
        self.assertEqual(len(self.call(0, 'main', 'claude', 'read')['runs']), 1)
        # Once main has written the merged spec, every new command opens its own run.
        self.call(0, 'main', 'claude', 'post', run_id=self.run, kind='spec', sentences=one, refs=[])
        later = self.call(1, 'planner', 'gemini', 'start', topic='다음 명령')
        self.assertNotEqual(later['run_id'], self.run)
        # A single request becomes runnable after the merge window.
        with patch('engine.MERGE_SECONDS', 0):
            self.assertTrue(self.call(0, 'main', 'claude', 'next', run_id=later['run_id'])['next_action']['runnable'])

    def test_revoked_seat_tasks_are_reported_and_main_reassigns_them(self):
        one = ['확인했습니다.']
        self.run = self.call(1, 'planner', 'gemini', 'start', topic='요청', mode='direct')['run_id']
        self.call(0, 'main', 'gemini', 'post', run_id=self.run, kind='spec', sentences=one, refs=[])
        claimed = self.call(0, 'main', 'gemini', 'delegate', run_id=self.run, title='구현', paths=['a.py'], assignee=3, provider='claude')['task_id']
        waiting = self.call(0, 'main', 'gemini', 'delegate', run_id=self.run, title='시험', paths=['t.py'], assignee=3, provider='claude')['task_id']
        self.call(3, 'builder', 'claude', 'claim', run_id=self.run, task_id=claimed)
        # The host kicks seat 3 from the dashboard: both its tasks are now orphaned.
        self.engine.revoke(3)
        events = self.call(0, 'main', 'gemini', 'read', run_id=self.run)['events']
        self.assertEqual([e['body']['task_ids'] for e in events if e['kind'] == 'revoke'], [[claimed, waiting]])
        job = self.call(0, 'main', 'gemini', 'next', run_id=self.run)['next_action']
        self.assertTrue(job['runnable'])
        self.assertIn(f'#{claimed}', job['instruction'])
        # Only Main of a direct run may reassign, and only waiting top-level tasks.
        with self.assertRaises(PermissionError):
            self.call(4, 'planner', 'gemini', 'delegate', run_id=self.run, task_id=claimed, assignee=2, provider='codex')
        for task in (claimed, waiting):
            self.call(0, 'main', 'gemini', 'delegate', run_id=self.run, task_id=task, assignee=2, provider='codex')
        self.call(0, 'main', 'gemini', 'post', run_id=self.run, kind='reference', sentences=['기준 구현을 만들었습니다.'], refs=[])
        self.assertFalse(self.call(0, 'main', 'gemini', 'next', run_id=self.run)['next_action']['runnable'])
        lease = self.call(2, 'builder', 'codex', 'claim', run_id=self.run, task_id=claimed)['lease']
        with self.assertRaises(RuntimeError):
            self.call(0, 'main', 'gemini', 'delegate', run_id=self.run, task_id=claimed, assignee=1, provider='claude')
        self.call(2, 'builder', 'codex', 'submit', run_id=self.run, task_id=claimed, lease=lease, artifact='a'*64, sentences=one)

    def test_revoked_seat_sub_task_is_reassigned_so_the_parent_can_finish(self):
        one = ['확인했습니다.']
        self.run = self.call(1, 'planner', 'gemini', 'start', topic='요청', mode='direct')['run_id']
        self.call(0, 'main', 'gemini', 'post', run_id=self.run, kind='spec', sentences=one, refs=[])
        parent = self.call(0, 'main', 'gemini', 'delegate', run_id=self.run, title='구현', paths=['a.py', 't.py'], assignee=2, provider='codex')['task_id']
        parent_lease = self.call(2, 'builder', 'codex', 'claim', run_id=self.run, task_id=parent)['lease']
        child = self.call(2, 'builder', 'codex', 'delegate', run_id=self.run, parent_id=parent, lease=parent_lease,
                          title='시험', paths=['t.py'], assignee=3, provider='claude')['task_id']
        self.engine.revoke(3)
        self.assertIn(f'#{child}', self.call(0, 'main', 'gemini', 'next', run_id=self.run)['next_action']['instruction'])
        self.call(0, 'main', 'gemini', 'delegate', run_id=self.run, task_id=child, assignee=1, provider='claude')
        lease = self.call(1, 'builder', 'claude', 'claim', run_id=self.run, task_id=child)['lease']
        self.call(1, 'builder', 'claude', 'submit', run_id=self.run, task_id=child, lease=lease, artifact='b'*64, sentences=one)
        self.call(2, 'builder', 'codex', 'submit', run_id=self.run, task_id=parent, lease=parent_lease, artifact='a'*64, sentences=one)
        self.assertEqual(self.call(0, 'main', 'gemini', 'next', run_id=self.run)['next_action']['action_key'].split(':')[6], 'candidate')

    def test_hidden_run_leaves_every_list_but_the_hosts_and_comes_back(self):
        old = self.call(1, 'planner', 'gemini', 'start', topic='예전 실행', mode='direct')['run_id']
        kept = self.call(2, 'planner', 'gemini', 'start', topic='남길 실행', mode='direct')['run_id']
        self.engine.set_hidden(old, True)
        self.assertEqual([r['id'] for r in self.call(0, 'main', 'claude', 'read')['runs']], [kept])
        self.assertFalse(any(e['run_id'] == old for e in self.call(1, 'planner', 'gemini', 'read')['events']))
        host = {r['id']: r['hidden'] for r in self.call(0, 'host', 'host', 'read')['runs']}
        self.assertEqual(host, {old: 1, kept: 0})
        # A request never merges into a hidden run that is still waiting for its spec.
        self.engine.set_hidden(kept, True)
        fresh = self.call(3, 'planner', 'gemini', 'start', topic='새 요청')
        self.assertNotIn(fresh['run_id'], (old, kept))
        self.engine.set_hidden(old, False)
        self.assertIn(old, [r['id'] for r in self.call(0, 'main', 'claude', 'read')['runs']])
        with self.assertRaises(ValueError):
            self.engine.set_hidden(999, True)

    def test_revoking_a_seat_above_four_reassigns_its_task(self):
        self.run = self.call(1, 'planner', 'gemini', 'start', topic='요청', mode='direct')['run_id']
        self.call(0, 'main', 'gemini', 'post', run_id=self.run, kind='spec', sentences=['확인했습니다.'], refs=[])
        task = self.call(0, 'main', 'gemini', 'delegate', run_id=self.run, title='구현', paths=['builder-9/a.py'], assignee=9, provider='claude')['task_id']
        self.engine.revoke(9)
        self.assertIn(f'#{task}', self.call(0, 'main', 'gemini', 'next', run_id=self.run)['next_action']['instruction'])
        with self.assertRaises(ValueError):
            self.engine.revoke(engine.MAX_SEATS + 1)

    def test_revoking_main_agent_clears_its_activity(self):
        self.run = self.call(1, 'planner', 'gemini', 'start', topic='요청', mode='direct')['run_id']
        self.call(0, 'main', 'gemini', 'activity', run_id=self.run, state='working')
        self.engine.revoke(0)
        with closing(sqlite3.connect(Path(self.tmp.name) / 'state.db')) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM activities WHERE seat=0').fetchone()[0], 0)
        with self.assertRaises(ValueError):
            self.engine.revoke(engine.MAX_SEATS + 1)


if __name__ == '__main__':
    unittest.main()
