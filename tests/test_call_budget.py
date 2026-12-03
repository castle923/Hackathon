from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import bridge
import runner


class CallBudgetTest(unittest.TestCase):
    def test_builder_turn_is_capped_but_can_still_hand_off(self):
        refused = []
        spend = bridge.call_budget(3, refused.append)
        for action in ('read', 'next', 'claim'):
            spend(action)
        self.assertEqual(refused, [])
        spend('read')
        self.assertEqual(len(refused), 1)
        for action in bridge.ALWAYS_ALLOWED:
            spend(action)
        self.assertEqual(len(refused), 1)

    def test_long_turn_can_still_upload_and_submit_after_the_cap(self):
        refused = []
        spend = bridge.call_budget(20, refused.append)
        turn = ['next', 'read', 'claim'] + ['activity', 'read', 'wait'] * 8 + ['read']  # 20 counted calls
        for action in turn:
            spend(action)
        self.assertEqual(refused, [])  # status pings do not use up the budget
        spend('read')
        spend('wait')
        self.assertEqual(len(refused), 2)
        spend('artifact_put')
        spend('submit')
        spend('ask')
        self.assertEqual(len(refused), 2)

    def test_zero_means_unlimited(self):
        refused = []
        spend = bridge.call_budget(0, refused.append)
        for _ in range(50):
            spend('read')
        self.assertEqual(refused, [])


class UsageLimitTest(unittest.TestCase):
    def make_runner(self, log_text):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        item = runner.Runner.__new__(runner.Runner)
        item.run_id, item.argv, item.fallback_argv = 3, ['C:/bin/claude.exe', '--model', 'big'], ['C:/bin/claude.exe', '--model', 'small']
        item.cli_log_path = Path(folder.name) / 'cli.log'
        item.cli_log_path.write_text('old turn: usage limit\n' + log_text, encoding='utf-8')
        item.log_offset = len('old turn: usage limit\n'.encode('utf-8'))
        item.log = lambda message: None
        return item

    def test_limit_in_this_turn_switches_to_fallback_and_notifies(self):
        item = self.make_runner("Claude usage limit reached. Your limit resets at 3am.\n")
        with patch.object(runner, 'notify') as sent:
            self.assertTrue(item.usage_limited())
        self.assertEqual(item.argv[-1], 'small')
        sent.assert_called_once()

    def test_other_failures_and_earlier_turns_do_not_switch(self):
        item = self.make_runner('Error: file not found\n')
        with patch.object(runner, 'notify') as sent:
            self.assertFalse(item.usage_limited())
        self.assertEqual(item.argv[-1], 'big')
        sent.assert_not_called()

    def test_limit_without_fallback_pauses_every_run_of_the_profile_and_tells_the_room(self):
        item = self.make_runner("You've hit your limit.\n")
        item.fallback_argv, item.profile = None, 'limited-builder'
        states = []
        item.presence = states.append
        self.addCleanup(runner._LIMITED_UNTIL.pop, 'limited-builder', None)
        with patch.object(runner, 'notify'):
            self.assertTrue(item.usage_limited())
        self.assertEqual(item.argv[-1], 'big')
        self.assertEqual(states, ['limited'])
        # Another run followed by the same profile also takes no turn while the limit lasts.
        other = runner.Runner.__new__(runner.Runner)
        other.profile, other.run_id, other.state = 'limited-builder', 4, {}
        other.presence = states.append
        other.next = lambda: {'run_id': 4, 'active': True, 'runnable': True, 'action_key': 'k', 'instruction': 'x'}
        self.assertFalse(other.idle_next()['runnable'])
        self.assertEqual(states[-1], 'limited')
        with patch('runner.time.time', return_value=runner._LIMITED_UNTIL['limited-builder'] + 1):
            self.assertTrue(other.idle_next()['runnable'])

    def test_notify_needs_an_https_url(self):
        self.assertFalse(runner.notify('x', url=''))
        self.assertFalse(runner.notify('x', url='http://insecure.example'))


class TransientErrorTest(unittest.TestCase):
    def fail_with(self, status, body, headers=None):
        import email.message
        import io
        import urllib.error
        message = email.message.Message()
        for key, value in (headers or {}).items():
            message[key] = value
        error = urllib.error.HTTPError('https://room.example/api/call/next', status, 'x', message, io.BytesIO(body))
        opener = unittest.mock.Mock()
        opener.open.side_effect = error
        with patch.object(bridge, 'build_opener', return_value=opener):
            with self.assertRaises(bridge.RoomHTTPError) as caught:
                bridge.request('https://room.example', '/api/call/next', {}, 'token')
        return caught.exception

    def test_tunnel_404_while_the_host_restarts_is_retried(self):
        offline = self.fail_with(404, b'<html>ERR_NGROK_3200 endpoint is offline</html>', {'ngrok-error-code': 'ERR_NGROK_3200'})
        self.assertTrue(runner.is_transient(offline))
        self.assertTrue(runner.is_transient(self.fail_with(404, b'<html>not found</html>')))

    def test_the_rooms_own_404_is_a_real_error(self):
        self.assertFalse(runner.is_transient(self.fail_with(404, b'{"error": "not_found"}')))
        self.assertTrue(runner.is_transient(self.fail_with(503, b'{"error": "busy"}')))


if __name__ == '__main__':
    unittest.main()
