import io
import json
import sqlite3
import tempfile
import threading
import time
import unittest
import zipfile
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from artifacts import Artifacts
from auth import Auth, AuthError
from bridge import request
from engine import Engine
from server import Hub


class RolesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='flowroom-roles-')
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'room.db'
        self.engine = Engine(self.path)
        self.artifacts = Artifacts(self.path)
        self.serial = 0
        self.sentences = ['확인한 내용을 보고합니다.'] * 15

    def call(self, seat, role, agent_provider, action, **data):
        self.serial += 1
        if action not in ('read', 'next'):
            data.setdefault('request_id', f'roles-{self.serial}')
        guard = self.artifacts.guard if action in ('submit', 'candidate', 'decide') else None
        return self.engine.call(seat, role, agent_provider, action, data, guard=guard)

    def prepare(self, starter='planner', collision=False):
        self.run = self.call(1, starter, 'gemini', 'start', topic='역할 시험', mode='proposal')['run_id']
        votes = []
        for seat in range(1, 5):
            votes.append(self.call(seat, 'planner', 'gemini', 'post', run_id=self.run, kind='proposal', refs=[], sentences=self.sentences)['event_id'])
        for seat in range(1, 5):
            self.call(seat, 'planner', 'gemini', 'post', run_id=self.run, kind='rebuttal', refs=[votes[seat % 4]], sentences=self.sentences)
        self.call(4, 'planner', 'gemini', 'post', run_id=self.run, kind='spec', refs=[], sentences=self.sentences)
        first_path = f'docs/flowroom-run-{self.run}.md' if collision else 'app.py'
        parent = self.call(4, 'planner', 'gemini', 'delegate', run_id=self.run, title='구현', paths=[first_path, 'test.py'], assignee=2, provider='codex')['task_id']
        p_lease = self.call(2, 'builder', 'codex', 'claim', run_id=self.run, task_id=parent)['lease']
        child = self.call(2, 'builder', 'codex', 'delegate', run_id=self.run, parent_id=parent, lease=p_lease, title='하위', paths=['test.py'], assignee=3, provider='claude')['task_id']
        c_lease = self.call(3, 'builder', 'claude', 'claim', run_id=self.run, task_id=child)['lease']
        for seat, provider, tid, lease, files in [(3,'claude',child,c_lease,{'test.py':'# test\n'}),(2,'codex',parent,p_lease,{first_path:'# app\n'})]:
            result = self.artifacts.call(seat, 'builder', provider, 'artifact_put', {'run_id':self.run, 'task_id':tid, 'lease':lease, 'files':files})
            self.call(seat, 'builder', provider, 'submit', run_id=self.run, task_id=tid, lease=lease, artifact=result['artifact'], sentences=self.sentences)
        return parent, child

    def review(self):
        self.candidate = self.artifacts.call(4, 'planner', 'gemini', 'candidate_build', {'run_id':self.run})['artifact']
        with closing(self.artifacts.connect()) as db, db:
            self.receipt = self.artifacts.receipt(db, self.run, self.candidate, 'test-verifier', {'필수 시험':True})
        self.call(4, 'planner', 'gemini', 'candidate', run_id=self.run, artifact=self.candidate, evidence=self.receipt['evidence'])
        reviews = [self.call(s, 'reviewer', p, 'post', run_id=self.run, kind='review', artifact=self.candidate, verdict='approve', refs=[], sentences=self.sentences)['event_id'] for s,p in [(1,'codex'),(4,'claude')]]
        replies = [self.call(s, 'reviewer', p, 'post', run_id=self.run, kind='reply', artifact=self.candidate, refs=[other], sentences=self.sentences)['event_id'] for s,p,other in [(1,'codex',reviews[1]),(4,'claude',reviews[0])]]
        return self.call(4, 'planner', 'gemini', 'decide', run_id=self.run, artifact=self.candidate, refs=reviews+replies, verdict='accepted', sentences=self.sentences)

    def test_v2_enforces_receipt_docs_and_release_after_seven_hours(self):
        now = time.time()
        with patch('engine.time.time', return_value=now - 7 * 60 * 60 - 1):
            self.prepare()
        run = self.call(1, 'planner', 'gemini', 'read', run_id=self.run)['runs'][0]
        self.assertEqual(run['workflow_version'], 2)
        self.assertEqual(run['stage'], 'work')
        self.assertIsNone(run['deadline'])
        with self.assertRaises(PermissionError):
            self.call(1, 'docs', 'codex', 'docs_publish', run_id=self.run, artifact='0'*64, markdown='# 문서')
        self.assertEqual(self.review()['stage'], 'test')
        with self.assertRaises(PermissionError):
            self.call(1, 'reviewer', 'codex', 'test_report', run_id=self.run, artifact=self.candidate, evidence=self.receipt['evidence'], passed=True, sentences=self.sentences)
        with self.assertRaises(RuntimeError):
            self.call(1, 'tester', 'codex', 'test_report', run_id=self.run, artifact=self.candidate, evidence='0'*64, passed=True, sentences=self.sentences)
        data = {'run_id':self.run, 'request_id':'tester-once', 'artifact':self.candidate, 'evidence':self.receipt['evidence'], 'passed':True, 'sentences':self.sentences}
        result = self.engine.call(1, 'tester', 'codex', 'test_report', data)
        self.assertEqual(result['stage'], 'docs')
        self.assertEqual(self.engine.call(1, 'tester', 'codex', 'test_report', data), result)
        with self.assertRaises(ValueError):
            self.artifacts.release_files(self.run, self.candidate)
        with self.assertRaises(ValueError):
            self.call(4, 'docs', 'claude', 'docs_publish', run_id=self.run, artifact=self.candidate, markdown=' ')
        published = self.call(4, 'docs', 'claude', 'docs_publish', run_id=self.run, artifact=self.candidate, markdown='# 운영 안내\n실제 결과입니다.\n')
        self.assertEqual(published['stage'], 'accepted')
        files = self.artifacts.release_files(self.run, self.candidate)
        self.assertEqual(files[published['path']], '# 운영 안내\n실제 결과입니다.\n')
        with zipfile.ZipFile(io.BytesIO(self.artifacts.release_zip(self.run, self.candidate))) as archive:
            self.assertEqual(set(archive.namelist()), set(files))
            self.assertEqual(archive.read(published['path']).decode('utf-8'), files[published['path']])
        self.assertEqual(self.call(1, 'main', 'gemini', 'read', run_id=self.run)['runs'][0]['candidate'], self.candidate)

    def test_reserved_document_path_and_legacy_roles(self):
        legacy = self.call(1, 'main', 'gemini', 'start', topic='기존 실행', mode='proposal')['run_id']
        self.assertEqual(self.call(1, 'main', 'gemini', 'read', run_id=legacy)['runs'][0]['workflow_version'], 1)
        with self.assertRaises(PermissionError):
            self.call(1, 'planner', 'gemini', 'post', run_id=legacy, kind='proposal', refs=[], sentences=self.sentences)
        self.prepare(collision=True)
        with self.assertRaises(RuntimeError):
            self.artifacts.call(4, 'planner', 'gemini', 'candidate_build', {'run_id':self.run})

    def test_role_codes_retain_separate_roles(self):
        auth = Auth(self.path)
        invite = auth.invite(1)
        reg = auth.join({'invite':invite, 'name':'테스트'})
        auth.approve(reg['request_id'], reg['code'])
        browser, _ = auth.exchange({'request_id':reg['request_id'], 'secret':reg['secret']})
        with auth.transaction() as db:
            actor = auth.actor(db,browser,'browser')
            codes = [auth.bridge_code(db,actor,{'role':role,'provider':provider})['code'] for role,provider in [('planner','gemini'),('tester','codex'),('docs','claude'),('main','gemini')]]
        for code, expected in zip(codes, ['planner','tester','docs','main']):
            token = auth.bridge_exchange({'code':code})['token']
            with auth.transaction() as db:
                self.assertEqual(auth.actor(db,token,'bridge')['role'], expected)
        with auth.transaction() as db:
            with self.assertRaises(AuthError):
                auth.bridge_code(db,actor,{'role':'planner','provider':'codex'})

    def test_runner_next_stable_key_and_new_roles(self):
        self.prepare()
        first = self.call(4, 'planner', 'gemini', 'runner_next', run_id=self.run)
        self.assertTrue(first['runnable'])
        self.assertIn(':candidate:', first['action_key'])
        self.call(3, 'builder', 'claude', 'activity', run_id=self.run, state='waiting')
        self.assertEqual(self.call(4, 'planner', 'gemini', 'runner_next', run_id=self.run)['action_key'], first['action_key'])
        self.assertEqual(self.review()['stage'], 'test')
        waiting = self.call(4, 'docs', 'claude', 'runner_next', run_id=self.run)
        self.assertFalse(waiting['runnable'])
        self.assertIsNone(waiting['action_key'])
        tester = self.call(1, 'tester', 'codex', 'runner_next', run_id=self.run)
        self.assertTrue(tester['runnable'])
        self.assertIn(':test_report:', tester['action_key'])
        self.assertEqual(tester['actor'], {'seat':1,'role':'tester','provider':'codex'})
        self.assertEqual(tester['context']['receipt']['evidence'], self.receipt['evidence'])
        self.assertEqual(self.artifacts.call(1, 'tester', 'codex', 'verify', {'run_id':self.run, 'artifact':self.candidate}), self.receipt)
        with self.assertRaises(PermissionError):
            self.artifacts.call(1, 'tester', 'codex', 'verify', {'run_id':self.run, 'artifact':'0'*64})
        self.assertEqual(self.call(1, 'tester', 'codex', 'next', run_id=self.run)['instruction'], tester['instruction'])
        self.call(1, 'tester', 'codex', 'test_report', run_id=self.run, artifact=self.candidate, evidence=self.receipt['evidence'], passed=True, sentences=self.sentences)
        self.assertIn(':docs_publish:', self.call(4, 'docs', 'claude', 'runner_next', run_id=self.run)['action_key'])
        self.engine.stop(self.run)
        ended = self.call(4, 'docs', 'claude', 'runner_next', run_id=self.run)
        self.assertFalse(ended['active'])
        self.assertFalse(ended['runnable'])

    def test_async_receipt_wakes_only_current_candidate_job(self):
        self.prepare()
        before = self.call(4, 'planner', 'gemini', 'runner_next', run_id=self.run)
        self.assertIn(':candidate:', before['action_key'])
        digest = self.artifacts.call(4, 'planner', 'gemini', 'candidate_build', {'run_id':self.run})['artifact']
        self.assertEqual(self.call(4, 'planner', 'gemini', 'runner_next', run_id=self.run)['action_key'], before['action_key'])
        with closing(self.artifacts.connect()) as db, db:
            self.artifacts.receipt(db, self.run, '0'*64, 'other-verifier', {'다른 후보':True})
        self.assertEqual(self.call(4, 'planner', 'gemini', 'runner_next', run_id=self.run)['action_key'], before['action_key'])
        with closing(self.artifacts.connect()) as db, db:
            receipt = self.artifacts.receipt(db, self.run, digest, 'local-verifier', {'필수 시험':True})
        after = self.call(4, 'planner', 'gemini', 'runner_next', run_id=self.run)
        self.assertNotEqual(after['action_key'], before['action_key'])
        self.assertEqual(after['context']['prepared_candidate'], digest)
        self.assertEqual(after['context']['receipt']['evidence'], receipt['evidence'])
        self.assertEqual(self.call(4, 'planner', 'gemini', 'runner_next', run_id=self.run)['action_key'], after['action_key'])

    def test_question_from_previous_stage_is_stale(self):
        run = self.call(1, 'planner', 'gemini', 'start', topic='단계 전환', mode='proposal')['run_id']
        question = self.call(1, 'planner', 'gemini', 'ask', run_id=run, text='제안 단계 질문입니다.')
        for seat in range(1, 5):
            role = 'main' if seat == 1 else 'planner'
            self.call(seat, role, 'gemini', 'post', run_id=run, kind='proposal', refs=[], sentences=self.sentences)
        state = self.call(1, 'planner', 'gemini', 'read', run_id=run)
        self.assertEqual(state['questions'][0]['status'], 'stale')
        job = self.call(1, 'planner', 'gemini', 'runner_next', run_id=run)
        self.assertTrue(job['runnable'])
        self.assertIn(':rebuttal:', job['action_key'])
        with self.assertRaises(RuntimeError):
            self.call(0, 'host', 'host', 'answer', run_id=run, question_id=question['question_id'], text='이미 지난 답변')

    def test_other_tester_completes_and_question_becomes_stale(self):
        self.prepare()
        self.review()
        question = self.call(1, 'tester', 'codex', 'ask', run_id=self.run, text='시험 출력 경로가 필요한가요?')
        self.call(4, 'tester', 'claude', 'test_report', run_id=self.run, artifact=self.candidate, evidence=self.receipt['evidence'], passed=True, sentences=self.sentences)
        self.assertEqual(self.call(1, 'tester', 'codex', 'read', run_id=self.run)['questions'][0]['status'], 'stale')
        self.assertIn(':docs_publish:', self.call(4, 'docs', 'claude', 'runner_next', run_id=self.run)['action_key'])
        with self.assertRaises(RuntimeError):
            self.call(0, 'host', 'host', 'answer', run_id=self.run, question_id=question['question_id'], text='지금은 필요 없음')

    def test_runner_review_eligibility(self):
        self.prepare()
        candidate = self.artifacts.call(4, 'planner', 'gemini', 'candidate_build', {'run_id':self.run})['artifact']
        with closing(self.artifacts.connect()) as db, db:
            receipt = self.artifacts.receipt(db, self.run, candidate, 'test-verifier', {'시험':True})
        self.call(4, 'planner', 'gemini', 'candidate', run_id=self.run, artifact=candidate, evidence=receipt['evidence'])
        self.assertFalse(self.call(2, 'reviewer', 'codex', 'runner_next', run_id=self.run)['runnable'])
        self.assertTrue(self.call(1, 'reviewer', 'codex', 'runner_next', run_id=self.run)['runnable'])
        self.call(1, 'reviewer', 'codex', 'post', run_id=self.run, kind='review', artifact=candidate, verdict='approve', refs=[], sentences=self.sentences)
        self.assertFalse(self.call(4, 'reviewer', 'codex', 'runner_next', run_id=self.run)['runnable'])
        self.assertTrue(self.call(4, 'reviewer', 'claude', 'runner_next', run_id=self.run)['runnable'])

    def test_runner_waits_for_child_and_changes_key_on_lease(self):
        parent, child = self.prepare()
        with closing(self.engine.connect()) as db:
            db.execute("UPDATE tasks SET status='pending',lease=NULL,expires=NULL WHERE id IN (?,?)", (parent, child))
        self.assertFalse(self.call(2, 'builder', 'codex', 'runner_next', run_id=self.run)['runnable'])
        before = self.call(3, 'builder', 'claude', 'runner_next', run_id=self.run)
        self.assertEqual(before['task_id'], child)
        self.assertIn(':claim:', before['action_key'])
        lease = self.call(3, 'builder', 'claude', 'claim', run_id=self.run, task_id=child)['lease']
        after = self.call(3, 'builder', 'claude', 'runner_next', run_id=self.run)
        self.assertFalse(after['runnable'])
        self.assertIsNone(after['action_key'])
        self.assertIn('기존 임대', after['instruction'])
        self.assertNotIn(lease, str(after))
        self.assertNotEqual(before['action_key'], after['action_key'])
        with closing(self.engine.connect()) as db:
            db.execute('UPDATE tasks SET expires=0 WHERE id=?', (child,))
        expired = self.call(3, 'builder', 'claude', 'runner_next', run_id=self.run)
        self.assertIn(':claim:', expired['action_key'])
        self.assertNotEqual(before['action_key'], expired['action_key'])

    def test_tester_receipt_and_identity_through_http_bridge(self):
        self.prepare()
        self.review()
        with Hub(self.path, 'http://127.0.0.1', 0, self.engine, self.artifacts) as hub:
            hub.origin, hub.host_header = hub.local_origin, hub.local_host
            worker = threading.Thread(target=hub.serve_forever, args=(0.02,))
            worker.start()
            try:
                auth = hub.auth
                registration = auth.join({'invite':auth.invite(1), 'name':'시험 기기'})
                auth.approve(registration['request_id'], registration['code'])
                browser, _ = auth.exchange({'request_id':registration['request_id'], 'secret':registration['secret']})
                with auth.transaction() as db:
                    actor = auth.actor(db, browser, 'browser')
                    code = auth.bridge_code(db, actor, {'role':'tester', 'provider':'codex'})['code']
                token = auth.bridge_exchange({'code':code})['token']
                next_result = request(hub.origin, '/api/call/next', {'run_id':self.run, 'after':9999}, token)
                self.assertEqual(next_result['actor'], {'seat':1, 'role':'tester', 'provider':'codex'})
                self.assertEqual(next_result['next_action']['context']['receipt']['evidence'], self.receipt['evidence'])
                receipt = request(hub.origin, '/api/call/verify', {'run_id':self.run, 'artifact':self.candidate}, token)
                self.assertEqual(receipt, self.receipt)
                self.assertNotIn(token, json.dumps(next_result))
            finally:
                hub.shutdown()
                worker.join(timeout=3)
                self.assertFalse(worker.is_alive())

    def test_question_pause_answer_and_actor_isolation(self):
        run = self.call(1, 'planner', 'gemini', 'start', topic='질문 시험', mode='proposal')['run_id']
        other = self.call(2, 'planner', 'gemini', 'start', topic='다른 실행', mode='proposal')['run_id']
        initial = self.call(1, 'planner', 'gemini', 'runner_next', run_id=run)
        with self.assertRaises(ValueError):
            self.engine.call(1, 'planner', 'gemini', 'ask', {'run_id':run, 'request_id':'forged-seat', 'text':'다른 자리 위장', 'seat':4})
        ask = {'run_id':run, 'request_id':'ask-once', 'text':'입력 열 이름은 무엇인가요?'}
        question = self.engine.call(1, 'planner', 'gemini', 'ask', ask)
        self.assertEqual(self.engine.call(1, 'planner', 'gemini', 'ask', ask), question)
        # A pending question never pauses the asker: it gets a fresh turn and is told to carry on without the answer.
        asked = self.call(1, 'planner', 'gemini', 'runner_next', run_id=run)
        self.assertTrue(asked['runnable'])
        self.assertNotEqual(asked['action_key'], initial['action_key'])
        self.assertIn(f"asked-{question['question_id']}", asked['action_key'])
        self.assertIn('기다리지 말고', asked['instruction'])
        self.assertTrue(self.call(2, 'planner', 'gemini', 'runner_next', run_id=run)['runnable'])
        with self.assertRaisesRegex(RuntimeError, '기다리지 말고'):
            self.call(1, 'planner', 'gemini', 'ask', run_id=run, text='두 번째 질문')
        with self.assertRaises(PermissionError):
            self.call(2, 'planner', 'gemini', 'answer', run_id=run, question_id=question['question_id'], text='구역')
        with self.assertRaises(RuntimeError):
            self.call(0, 'host', 'host', 'answer', run_id=other, question_id=question['question_id'], text='구역')
        answer = {'run_id':run, 'request_id':'answer-once', 'question_id':question['question_id'], 'text':'구역 열을 사용하세요.'}
        response = self.engine.call(0, 'host', 'host', 'answer', answer)
        self.assertEqual(self.engine.call(0, 'host', 'host', 'answer', answer), response)
        job = self.call(1, 'planner', 'gemini', 'runner_next', run_id=run)
        self.assertTrue(job['runnable'])
        self.assertNotEqual(job['action_key'], initial['action_key'])
        self.assertIn(f"answer-{response['event_id']}", job['action_key'])
        self.assertEqual(job['context']['question']['answer'], '구역 열을 사용하세요.')
        self.assertEqual(self.call(2, 'planner', 'gemini', 'read', run_id=run)['questions'][0]['answer'], '구역 열을 사용하세요.')
        self.call(1, 'planner', 'gemini', 'post', run_id=run, kind='proposal', refs=[], sentences=self.sentences)
        self.assertFalse(self.call(1, 'planner', 'gemini', 'runner_next', run_id=run)['runnable'])
        self.engine.stop(run)
        with self.assertRaises(RuntimeError):
            self.call(1, 'planner', 'gemini', 'ask', run_id=run, text='다시 질문')

    def test_expired_question_cannot_be_answered(self):
        run = self.call(1, 'planner', 'gemini', 'start', topic='만료 시험', mode='proposal')['run_id']
        question = self.call(1, 'planner', 'gemini', 'ask', run_id=run, text='운영자 답변이 필요합니다.')
        with closing(self.engine.connect()) as db:
            db.execute('UPDATE runs SET deadline=0 WHERE id=?', (run,))
        with self.assertRaises(RuntimeError):
            self.call(0, 'host', 'host', 'answer', run_id=run, question_id=question['question_id'], text='늦은 답변')
        self.assertFalse(self.call(1, 'planner', 'gemini', 'runner_next', run_id=run)['active'])


if __name__ == '__main__':
    unittest.main()
