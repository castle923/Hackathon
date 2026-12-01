import tempfile
import sqlite3
import time
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import unittest
from pathlib import Path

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
        self.run = self.call(1, 'main', 'gemini', 'start', topic='주제')['run_id']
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
        self.run = self.call(1, 'main', 'gemini', 'start', topic='주제')['run_id']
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

    def test_casefold_and_completed_scope_conflicts(self):
        self.prepare()
        tid = self.call(4, 'main', 'gemini', 'delegate', run_id=self.run, title='작업', paths=['Dir/File.txt'], assignee=2, provider='codex')['task_id']
        lease = self.call(2, 'builder', 'codex', 'claim', run_id=self.run, task_id=tid)['lease']
        self.call(2, 'builder', 'codex', 'submit', run_id=self.run, task_id=tid, lease=lease, artifact='a'*64, sentences=self.sentences)
        for path in ('dir/file.TXT', 'Dir', 'NUL.txt', '../bad'):
            with self.assertRaises((ValueError, RuntimeError)):
                self.call(4, 'main', 'gemini', 'delegate', run_id=self.run, title='다른 작업', paths=[path], assignee=3, provider='claude')

    def test_activity_scope_identity_expiry_and_revoke(self):
        run1 = self.call(1, 'main', 'gemini', 'start', topic='첫 실행')['run_id']
        run2 = self.call(2, 'main', 'gemini', 'start', topic='둘째 실행')['run_id']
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
        run = old.call(1, 'main', 'gemini', 'start', {'topic':'기존 DB', 'request_id':'old-start'})['run_id']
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


if __name__ == '__main__':
    unittest.main()
