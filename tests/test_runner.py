import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import runner
import bridge

MOCK_PYTHON = getattr(sys, '_base_executable', sys.executable)


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='room-runner-test-')
        self.root = Path(self.temp.name)
        self.addCleanup(self.temp.cleanup)
        # Mock CLIs read stdin as UTF-8 like the real Codex and Claude Code CLIs.
        self.env = patch.dict(os.environ, {'TEAM_ROOM_HOME': str(self.root), 'PYTHONIOENCODING': 'utf-8'})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.profile = patch('bridge.load_profile', return_value={'url': 'http://127.0.0.1:1', 'token': 'not-real'})
        self.profile.start()
        self.addCleanup(self.profile.stop)
        self.calls = []
        self.instruction = {'run_id': 7, 'active': True, 'runnable': True, 'action_key': 'run7:proposal:seat1',
                            'instruction': '제안을 작성하세요.', 'deadline': 9999999999, 'task_id': None}

    def request(self, url, endpoint, data, token):
        self.calls.append((endpoint, data.copy(), token))
        if endpoint.endswith('/runner_next'):
            return self.instruction.copy()
        if endpoint.endswith('/read'):
            return {'runs': [{'id': 7, 'stage': 'proposal'}]}
        return {'ok': True}

    def make(self, code, **kwargs):
        return runner.Runner('seat1', 7, [MOCK_PYTHON, '-B', '-c', code], str(self.root),
                             poll=1, timeout=10, request=self.request, **kwargs)

    def test_follow_all_serves_each_open_run_and_skips_closed(self):
        served = []

        def request(url, endpoint, data, token, **kwargs):
            if endpoint.endswith('/read'):
                return {'runs': [{'id': 7, 'stage': 'work'}, {'id': 8, 'stage': 'accepted'}, {'id': 9, 'stage': 'review'}]}
            if endpoint.endswith('/runner_next'):
                run = data['run_id']
                served.append(run)
                return {'run_id': run, 'active': True, 'runnable': False, 'action_key': None,
                        'instruction': '대기', 'deadline': None, 'task_id': None}
            return {'ok': True}

        with patch('runner.time.sleep'):
            runner.follow_all('seat1', [MOCK_PYTHON], str(self.root), request=request, rounds=2)
        self.assertEqual(served, [7, 9, 7, 9])

    def test_follow_all_keeps_serving_other_runs_while_one_cli_works_and_survives_bad_runs(self):
        import threading
        release = threading.Event()
        served, started = [], []

        def request(url, endpoint, data, token, **kwargs):
            if endpoint.endswith('/read'):
                return {'runs': [{'id': 5, 'stage': 'work'}, {'id': 6, 'stage': 'work'}, {'id': 7, 'stage': 'review'}]}
            if endpoint.endswith('/runner_next'):
                run = data['run_id']
                served.append(run)
                if run == 6:
                    return {'run_id': 6, 'active': 'broken'}  # malformed for this run only -> ValueError
                if run == 5 and not started:
                    return {'run_id': 5, 'active': True, 'runnable': True, 'action_key': 'run5:work',
                            'instruction': '작업', 'task_id': None}
                return {'run_id': run, 'active': True, 'runnable': False, 'action_key': None}
            return {'ok': True}

        def slow_execute(self, data):
            started.append(self.run_id)
            release.wait(5)

        messages = []
        with patch('runner.time.sleep'), patch.object(runner.Runner, 'execute', slow_execute):
            thread = threading.Thread(target=runner.follow_all, args=('seat1', [MOCK_PYTHON], str(self.root)),
                                      kwargs={'request': request, 'rounds': 4, 'log': messages.append})
            thread.start()
            thread.join(3)
            # Run #5's CLI is still working (follow_all waits for it), yet run #7 was polled every round
            # and run #6 was skipped instead of stopping the runner.
            self.assertTrue(thread.is_alive())
            self.assertEqual(served.count(7), 4)
            release.set()
            thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(started, [5])
        self.assertGreaterEqual(served.count(7), 4)
        self.assertEqual(served.count(6), 1)
        self.assertTrue(any('#6' in message for message in messages))

    def test_interrupt_survives_worker_clearing_child_concurrently(self):
        work = self.make('pass')

        class VanishingChild:
            pid = 999999  # no such process: the stop helper fails cleanly

            def poll(self_inner):
                work.child = None  # the worker thread finishes the turn right now
                return None

            def wait(self_inner, timeout=None):
                return 0

        work.child = VanishingChild()
        with patch('runner.os.killpg', create=True):
            self.assertIn(work.interrupt(), (True, False))

    def test_trusted_lan_profile_reaches_runner_transport(self):
        credentials = {'url': 'http://192.168.70.2:7410', 'token': 'not-real', 'trusted_lan': True}
        with patch('bridge.load_profile', return_value=credentials), patch('bridge.build_opener') as opener:
            response = opener.return_value.open.return_value.__enter__.return_value
            response.read.return_value = b'{"ok":true}'
            work = runner.Runner('seat1', 7, [MOCK_PYTHON, '-B', '-c', 'pass'], str(self.root))
            self.assertEqual(work.call('read', {'run_id': 7}), {'ok': True})
            routed = opener.return_value.open.call_args.args[0]
            self.assertEqual(routed.full_url, credentials['url'] + '/api/call/read')
            self.assertEqual(routed.get_header('Authorization'), 'Bearer not-real')

    def test_one_action_and_no_secret_in_prompt(self):
        target = self.root / 'received.txt'
        code = "import pathlib,sys; p=pathlib.Path(sys.argv[1]); p.write_text(sys.stdin.read(),encoding='utf-8')"
        def progressed(url, endpoint, data, token):
            if endpoint.endswith('/runner_next') and target.exists():
                return {'run_id': 7, 'active': True, 'runnable': False, 'action_key': None}
            return self.request(url, endpoint, data, token)
        work = runner.Runner('seat1', 7, [MOCK_PYTHON, '-B', '-c', code, str(target)], str(self.root), poll=1,
                             timeout=10, request=progressed)
        work.execute(self.instruction)
        self.assertEqual(work.state[self.instruction['action_key']]['phase'], 'done')
        prompt = target.read_text(encoding='utf-8')
        self.assertIn('room_next', prompt)
        self.assertIn('room_read', prompt)
        self.assertNotIn('not-real', prompt)
        work.execute(self.instruction)
        self.assertEqual(work.state[self.instruction['action_key']]['attempts'], 1)
        self.assertTrue(any(path.endswith('/read') for path, _, _ in self.calls))
        self.assertTrue(all(path.endswith(('/runner_next','/runner_presence','/read')) for path, _, _ in self.calls))

    def test_changed_action_is_never_started(self):
        work = self.make("raise SystemExit('must not run')")
        self.instruction['runnable'] = False
        self.instruction['action_key'] = None
        first = {'run_id': 7, 'active': True, 'runnable': True, 'action_key': 'old', 'instruction': 'x'}
        work.execute(first)
        self.assertEqual(work.state['old']['phase'], 'obsolete')
        self.assertIsNone(work.child)

    def test_interrupted_unknown_fails_closed(self):
        work = self.make('pass', retries=1)
        work.mark(self.instruction['action_key'], 'running', 1)
        with self.assertRaisesRegex(RuntimeError, '불명확'):
            work.execute(self.instruction)

    def test_failed_retry_is_explicit_and_bounded(self):
        work = self.make('raise SystemExit(2)', retries=1)
        work.execute(self.instruction)
        self.assertEqual(work.state[self.instruction['action_key']]['phase'], 'failed')
        work.execute(self.instruction)
        work.execute(self.instruction)
        self.assertEqual(work.state[self.instruction['action_key']]['attempts'], 2)

    def test_explicit_local_command_and_structured_response_required(self):
        with self.assertRaises(ValueError):
            runner.Runner('seat1', 7, ['python'], str(self.root), request=self.request)
        for response in ({'run_id': 7, 'active': True, 'runnable': True, 'action_key': None, 'instruction': 'x'},
                         {'run_id': 8, 'active': True, 'runnable': False, 'action_key': None},
                         {'run_id': 7, 'active': False, 'runnable': True, 'action_key': 'x', 'instruction': 'x'}):
            with self.assertRaises(ValueError):
                runner.validate_instruction(response, 7)

    def test_revocation_interrupts_owned_child(self):
        next_calls = 0
        def revoke(url, endpoint, data, token):
            nonlocal next_calls
            if endpoint.endswith('/runner_next'):
                next_calls += 1
                if next_calls > 1:
                    import time
                    time.sleep(.5)
                    raise RuntimeError('권한 철회')
            return self.request(url, endpoint, data, token)
        code = "import signal,sys,time; signal.signal(getattr(signal,'SIGBREAK',signal.SIGTERM), lambda *_: sys.exit(0)); sys.stdin.read(); end=time.monotonic()+8\nwhile time.monotonic()<end: time.sleep(.05)"
        work = runner.Runner('seat1', 7, [MOCK_PYTHON, '-B', '-c', code], str(self.root), poll=1,
                             timeout=10, request=revoke)
        launched = []
        real_popen = runner.subprocess.Popen
        def track(*args, **kwargs):
            child = real_popen(*args, **kwargs)
            if kwargs.get('stdin') == runner.subprocess.PIPE:
                launched.append(child)
            return child
        try:
            with patch('runner.subprocess.Popen', side_effect=track):
                with self.assertRaisesRegex(RuntimeError, '권한 철회'):
                    work.execute(self.instruction)
        finally:
            for child in launched:
                child.wait(timeout=12)
        state = work.state[self.instruction['action_key']]
        self.assertEqual(state['phase'], 'interrupted')
        self.assertIsNone(work.child)
        self.assertTrue(any(path.endswith('/runner_presence') and data['state'] == 'stopping' for path, data, _ in self.calls))

    def test_cancel_requests_graceful_exit(self):
        next_calls = 0
        def cancelled(url, endpoint, data, token):
            nonlocal next_calls
            if endpoint.endswith('/runner_next'):
                next_calls += 1
                if next_calls > 1:
                    import time
                    time.sleep(.5)
                    return {'run_id': 7, 'active': False, 'runnable': False, 'action_key': None}
            return self.request(url, endpoint, data, token)
        code = "import signal,sys,time; signal.signal(getattr(signal,'SIGBREAK',signal.SIGTERM), lambda *_: sys.exit(0)); sys.stdin.read(); end=time.monotonic()+8\nwhile time.monotonic()<end: time.sleep(.05)"
        work = runner.Runner('seat1', 7, [MOCK_PYTHON, '-B', '-c', code], str(self.root), poll=1, timeout=10, request=cancelled)
        work.close_grace = 0  # a CLI that keeps going after its run closed
        work.execute(self.instruction)
        self.assertEqual(work.state[self.instruction['action_key']]['phase'], 'interrupted')
        self.assertTrue(any(path.endswith('/runner_presence') and data['state'] == 'stopping' for path, data, _ in self.calls))

    def test_cli_that_closed_its_own_run_finishes_without_being_stopped(self):
        # Main's decide closes the run while its CLI is still wrapping up; the runner waits for it to exit by itself.
        next_calls = 0
        def closed(url, endpoint, data, token):
            nonlocal next_calls
            if endpoint.endswith('/runner_next'):
                next_calls += 1
                if next_calls > 1:
                    return {'run_id': 7, 'active': False, 'runnable': False, 'action_key': None}
            return self.request(url, endpoint, data, token)
        code = "import sys,time; sys.stdin.read(); time.sleep(1.5)"
        work = runner.Runner('seat1', 7, [MOCK_PYTHON, '-B', '-c', code], str(self.root), poll=1, timeout=10, request=closed)
        work.close_grace = 10
        with patch.object(work, 'interrupt', side_effect=AssertionError('must not stop a CLI that is exiting')):
            work.execute(self.instruction)
        self.assertEqual(work.state[self.instruction['action_key']]['phase'], 'done')
        self.assertFalse(any(path.endswith('/runner_presence') and data['state'] == 'stopping' for path, data, _ in self.calls))

    def test_unresponsive_child_is_not_retried_or_forced(self):
        next_calls = 0
        def cancelled(url, endpoint, data, token):
            nonlocal next_calls
            if endpoint.endswith('/runner_next'):
                next_calls += 1
                if next_calls > 1:
                    return {'run_id': 7, 'active': False, 'runnable': False, 'action_key': None}
            return self.request(url, endpoint, data, token)
        work = runner.Runner('seat1', 7, [MOCK_PYTHON, '-B', '-c', 'import time; time.sleep(1)'], str(self.root),
                             poll=1, timeout=10, retries=1, request=cancelled)
        work.close_grace = 0
        children = []
        real_popen = runner.subprocess.Popen
        def track(*args, **kwargs):
            child = real_popen(*args, **kwargs)
            children.append(child)
            return child
        try:
            with patch('runner.subprocess.Popen', side_effect=track), patch.object(work, 'interrupt', return_value=False):
                with self.assertRaisesRegex(RuntimeError, '정상 종료를 확인하지 못했습니다'):
                    work.execute(self.instruction)
        finally:
            for child in children:
                child.wait(timeout=5)
        self.assertEqual(work.state[self.instruction['action_key']]['phase'], 'blocked')
        with self.assertRaisesRegex(RuntimeError, '불명확'):
            work.execute(self.instruction)

    def test_claim_to_submit_keeps_child_running_and_checks_lease(self):
        import time
        next_calls = 0
        def transitioning(url, endpoint, data, token):
            nonlocal next_calls
            if endpoint.endswith('/read'):
                return {'runs':[{'id':7,'stage':'work'}], 'tasks':[{'id':11,'status':'claimed','expires':time.time()+60}]}
            if endpoint.endswith('/runner_next'):
                next_calls += 1
                return {'run_id':7,'active':True,'runnable':True,'action_key':'claim' if next_calls == 1 else 'submit',
                        'instruction':'작업', 'task_id':11}
            return self.request(url, endpoint, data, token)
        work = runner.Runner('seat1', 7, [MOCK_PYTHON,'-B','-c','import sys,time; sys.stdin.read(); time.sleep(.3)'],
                             str(self.root), poll=1, timeout=10, request=transitioning)
        first = {'run_id':7,'active':True,'runnable':True,'action_key':'claim','instruction':'작업','task_id':11}
        work.execute(first)
        self.assertEqual(work.state['claim']['phase'], 'done')
        self.assertGreaterEqual(next_calls, 2)
        self.assertEqual(runner.task_status({'tasks':[{'id':11,'status':'claimed','expires':time.time()-1}]},11,True), (True,True))
        self.assertEqual(runner.task_status({'tasks':[{'id':11,'status':'pending'}]},11,True), (True,True))
        self.assertEqual(runner.task_status({'tasks':[{'id':11,'status':'done'}]},11,True), (False,True))
        # Before this turn claims it, a lapsed lease is just claimable again, not lost (it must not mark the turn obsolete).
        self.assertEqual(runner.task_status({'tasks':[{'id':11,'status':'claimed','expires':time.time()-1}]},11,False), (False,False))

    def test_turn_after_own_lease_lapsed_reclaims_instead_of_being_skipped(self):
        # 2026-12-04 run #2: a builder turn hit the 15-minute timeout after its last renew, the lease lapsed, and the next
        # turn ("claim task 4 again") was marked obsolete on its pre-check and skipped on every later poll.
        lapsed = {'id': 11, 'status': 'claimed', 'expires': time.time() - 300}
        def request(url, endpoint, data, token):
            if endpoint.endswith('/read'):
                return {'runs': [{'id': 7, 'stage': 'work'}], 'tasks': [lapsed]}
            return self.request(url, endpoint, data, token)
        work = runner.Runner('seat1', 7, [MOCK_PYTHON, '-B', '-c', 'import sys; sys.stdin.read()'],
                             str(self.root), poll=1, timeout=10, request=request)
        work.next = lambda: {'run_id': 7, 'active': True, 'runnable': True, 'action_key': 'reclaim', 'instruction': '작업', 'task_id': 11}
        with patch.object(work, 'call', side_effect=lambda action, data: request('', f'/api/call/{action}', data, '')):
            try:
                work.execute(work.next())
            except Exception:
                pass
        self.assertNotEqual(work.state['reclaim']['phase'], 'obsolete')

    def test_zero_exit_without_progress_reports_error_and_no_automatic_retry(self):
        work = self.make('pass')
        work.execute(self.instruction)
        item = work.state[self.instruction['action_key']]
        self.assertEqual((item['phase'], item['reason'], item['attempts']), ('failed', 'no_progress', 1))
        work.idle_next()
        self.assertEqual(self.calls[-1][1]['state'], 'error')
        work.execute(self.instruction)
        self.assertEqual(work.state[self.instruction['action_key']]['attempts'], 1)

    def test_transport_classification_never_retries_tls_or_permanent_dns(self):
        import errno
        import socket
        import ssl
        from urllib.error import URLError
        self.assertIsInstance(bridge.transport_error(URLError(ConnectionRefusedError(errno.ECONNREFUSED, 'x'))), bridge.TemporaryTransportError)
        self.assertIsInstance(bridge.transport_error(URLError(TimeoutError())), bridge.TemporaryTransportError)
        self.assertIsInstance(bridge.transport_error(URLError(socket.gaierror(socket.EAI_AGAIN, 'temporary'))), bridge.TemporaryTransportError)
        for error in (ssl.SSLCertVerificationError('bad cert'), socket.gaierror(socket.EAI_NONAME, 'unknown'), PermissionError('denied')):
            result = bridge.transport_error(URLError(error))
            self.assertIsInstance(result, RuntimeError)
            self.assertNotIsInstance(result, bridge.TemporaryTransportError)

    def test_idle_reconnect_only_transport_errors_and_is_bounded(self):
        errors = iter([bridge.TemporaryTransportError('서버에 연결할 수 없습니다.'), bridge.TemporaryTransportError('서버에 연결할 수 없습니다.')])
        def flaky(url, endpoint, data, token):
            if endpoint.endswith('/runner_next'):
                try:
                    raise next(errors)
                except StopIteration:
                    pass
            return self.request(url, endpoint, data, token)
        work = runner.Runner('seat1', 7, [MOCK_PYTHON, '-B', '-c', 'pass'], str(self.root), poll=1, timeout=10, request=flaky)
        with patch('runner.time.sleep') as sleep:
            self.assertEqual(work.idle_next()['action_key'], self.instruction['action_key'])
            self.assertEqual([call.args[0] for call in sleep.call_args_list], [1, 2])
        def denied(*args):
            raise RuntimeError('서버 요청 실패 (HTTP 401).')
        work.request = denied
        with patch('runner.time.sleep') as sleep, self.assertRaisesRegex(RuntimeError, '401'):
            work.idle_next()
        sleep.assert_not_called()
        def offline(*args):
            raise bridge.TemporaryTransportError('서버에 연결할 수 없습니다.')
        work.request = offline
        with patch('runner.time.sleep') as sleep, self.assertRaisesRegex(RuntimeError, '연결할 수 없습니다'):
            work.idle_next()
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [1, 2, 4, 8, 16])

    def test_completed_child_with_unverifiable_result_fails_closed(self):
        target = self.root / 'finished'
        def uncertain(url, endpoint, data, token):
            if endpoint.endswith('/runner_next') and target.exists():
                raise bridge.TemporaryTransportError('서버에 연결할 수 없습니다.')
            return self.request(url, endpoint, data, token)
        code = "import pathlib,sys; sys.stdin.read(); pathlib.Path(sys.argv[1]).touch()"
        work = runner.Runner('seat1', 7, [MOCK_PYTHON, '-B', '-c', code, str(target)], str(self.root),
                             poll=1, timeout=10, retries=1, request=uncertain)
        with self.assertRaisesRegex(RuntimeError, '확인하지 못했습니다'):
            work.execute(self.instruction)
        self.assertEqual(work.state[self.instruction['action_key']]['phase'], 'uncertain')
        with self.assertRaisesRegex(RuntimeError, '불명확'):
            work.execute(self.instruction)

    def test_prompt_reaches_cli_as_utf8(self):
        target = self.root / 'raw.bin'
        code = "import pathlib,sys; pathlib.Path(sys.argv[1]).write_bytes(sys.stdin.buffer.read())"
        self.instruction['instruction'] = '한글 지시 🙂'
        def progressed(url, endpoint, data, token):
            if endpoint.endswith('/runner_next') and target.exists():
                return {'run_id': 7, 'active': True, 'runnable': False, 'action_key': None}
            return self.request(url, endpoint, data, token)
        work = runner.Runner('seat1', 7, [MOCK_PYTHON, '-B', '-c', code, str(target)], str(self.root), poll=1,
                             timeout=10, request=progressed)
        work.execute(self.instruction)
        self.assertEqual(work.state[self.instruction['action_key']]['phase'], 'done')
        self.assertIn('한글 지시 🙂', target.read_bytes().decode('utf-8'))

    def test_transient_drop_while_cli_works_does_not_stop_it(self):
        target = self.root / 'finished'
        drops = iter([bridge.TemporaryTransportError('서버에 연결할 수 없습니다.')] * 2)
        def flaky(url, endpoint, data, token):
            if endpoint.endswith('/runner_presence') and data['state'] == 'running':
                try:
                    raise next(drops)
                except StopIteration:
                    pass
            if endpoint.endswith('/runner_next') and target.exists():
                return {'run_id': 7, 'active': True, 'runnable': False, 'action_key': None}
            return self.request(url, endpoint, data, token)
        code = "import pathlib,sys,time; sys.stdin.read(); time.sleep(.5); pathlib.Path(sys.argv[1]).touch()"
        messages = []
        work = runner.Runner('seat1', 7, [MOCK_PYTHON, '-B', '-c', code, str(target)], str(self.root), poll=1,
                             timeout=10, request=flaky, log=messages.append)
        with patch('runner.time.sleep'):
            work.execute(self.instruction)
        self.assertEqual(work.state[self.instruction['action_key']]['phase'], 'done')
        self.assertTrue(any('다시 시도' in message for message in messages))

    def test_gateway_errors_are_retried_but_other_http_errors_are_not(self):
        self.assertTrue(runner.is_transient(bridge.RoomHTTPError(503, '')))
        self.assertTrue(runner.is_transient(bridge.TemporaryTransportError('x')))
        self.assertFalse(runner.is_transient(bridge.RoomHTTPError(401, '')))
        self.assertFalse(runner.is_transient(bridge.RoomHTTPError(500, '')))
        work = self.make('pass')
        outcomes = iter([bridge.RoomHTTPError(502, ''), bridge.RoomHTTPError(504, ''), 'ok'])
        def action():
            value = next(outcomes)
            if isinstance(value, Exception):
                raise value
            return value
        with patch('runner.time.sleep') as sleep:
            self.assertEqual(work.retrying(action), 'ok')
        self.assertEqual(sleep.call_count, 2)
        with patch('runner.time.sleep'), self.assertRaises(bridge.RoomHTTPError):
            work.retrying(lambda: (_ for _ in ()).throw(bridge.RoomHTTPError(403, '')))

    def test_failed_cli_output_is_kept_in_log(self):
        messages = []
        work = self.make("import sys; sys.stdin.read(); print('로그인이 필요합니다'); sys.exit(3)", log=messages.append)
        work.execute(self.instruction)
        self.assertEqual(work.state[self.instruction['action_key']]['phase'], 'failed')
        self.assertIn('로그인이 필요합니다', work.cli_log_path.read_text(encoding='utf-8'))
        self.assertTrue(any(str(work.cli_log_path) in message and '3' in message for message in messages))

    def test_status_is_reported_and_exhausted_action_is_explained_once(self):
        messages = []
        work = self.make('pass', log=messages.append)
        work.execute(self.instruction)
        self.assertIn(runner.PHASE_MESSAGES['running'], messages)
        self.assertIn(runner.PHASE_MESSAGES['failed'], messages)
        messages.clear()
        work.execute(self.instruction)
        work.execute(self.instruction)
        self.assertEqual(len([message for message in messages if '자동으로 다시 시작하지 않습니다' in message]), 1)

    def test_profile_lock_is_exclusive(self):
        with runner.profile_lock('seat1'):
            with self.assertRaises(RuntimeError):
                with runner.profile_lock('seat1'):
                    pass


if __name__ == '__main__':
    unittest.main()
