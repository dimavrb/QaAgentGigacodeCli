"""Synthetic process/receipt checks; no live model or external browser."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from action_gateway import ActionGateway, MCPClient
import execution_metrics as metrics
import task_exchange as exchange
import tool_telemetry
from gateway_fixtures import policy


class RuntimeRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def client(self, command, timeout=.15):
        client = MCPClient(command, timeout, event_log=self.root/'tool-events.jsonl', agent_id='attempt-1')
        self.addCleanup(client.close)
        return client

    def test_hung_reply_has_correlated_durable_timeout_and_poisoned_transport(self):
        client = self.client([sys.executable, '-c', 'import time; time.sleep(10)'])
        start = time.monotonic()
        with self.assertRaisesRegex(TimeoutError, r'agentId=attempt-1, callId=gateway:.*tool=probe'):
            client.request('tools/call', dict(name='probe', arguments={'credential': 'must-not-be-logged'}))
        self.assertLess(time.monotonic()-start, 2)
        log = (self.root/'tool-events.jsonl').read_text()
        self.assertNotIn('must-not-be-logged', log)
        rows = [json.loads(line) for line in log.splitlines()]
        self.assertEqual(['tool_start', 'tool_timeout'], [row['event'] for row in rows])
        self.assertEqual(rows[0]['callId'], rows[1]['callId'])
        with self.assertRaisesRegex(TimeoutError, 'reconnect and reconcile'):
            client.request('tools/call', {'name': 'another'})
        self.assertEqual('tool_timeout', tool_telemetry.failure_context(self.root/'tool-events.jsonl', 'attempt-1')['tool_status'])

    def test_timeout_includes_blocked_pipe_send_and_notification_flood(self):
        for code, arguments in [('import time; time.sleep(10)', {'large': 'x'*2_000_000}),
                                ('import json\nwhile True: print(json.dumps({"method":"notice"}),flush=True)', {})]:
            client = self.client([sys.executable, '-u', '-c', code])
            start = time.monotonic()
            with self.assertRaises(TimeoutError):
                client.request('tools/call', dict(name='probe', arguments=arguments))
            self.assertLess(time.monotonic()-start, 2)
            client.close()

    def test_recovery_keeps_verified_reads_writes_and_rejects_changed_receipt(self):
        store = self.root/'store.json'
        source = policy(store)
        client = self.client(source['server_command'], 2)
        gateway = ActionGateway(self.root/'actions.json', source, 'QA-1', 's', client)
        gateway.call('find_ticket', {'project': 'SYNTHETIC', 'client_id': 'missing'})
        gateway.call('create_ticket', {'project': 'SYNTHETIC', 'title': 'one'})
        context = gateway.recovery_context()
        self.assertEqual(['find_ticket', 'create_ticket'], [p['tool'] for p in context['completed_tool_pairs']])
        self.assertTrue(all(p['historical'] for p in context['completed_tool_pairs']))
        self.assertEqual(client.last_call_id, context['last_completed_call_id'])
        self.assertEqual([], context['incomplete_actions'])
        self.assertEqual(1, json.loads(store.read_text())['writes'])
        Path(context['completed_tool_pairs'][0]['receipt_path']).write_text('{}')
        with self.assertRaisesRegex(ValueError, 'receipt changed'):
            gateway.recovery_context()

    def test_denied_proxy_call_explains_policy_origin_and_current_call(self):
        source = self.root/'policy.json'
        source.write_text(json.dumps(policy(self.root/'store.json')))
        result = subprocess.run([sys.executable, str(ROOT/'scripts/mcp_action_gateway.py'),
            '--policy', str(source), '--journal', str(self.root/'actions.json'), '--task-id', 'QA-1',
            '--step-id', 's', '--agent-id', 'attempt-1'],
            input=json.dumps(dict(jsonrpc='2.0', id='call-7', method='tools/call',
                                 params=dict(name='forbidden', arguments={})))+'\n',
            capture_output=True, text=True, timeout=5)
        self.assertEqual(0, result.returncode, result.stderr)
        message = json.loads(result.stdout)['error']['message']
        for value in ('agentId=attempt-1', 'callId=call-7', 'tool=forbidden', 'layer=frozen-step-policy',
                      str(source.resolve()), 'sha256=', 'loaded_at=', 'client permissions source/reload time unknown'):
            self.assertIn(value, message)

    def test_interrupted_call_and_partial_log_do_not_look_completed(self):
        path = self.root/'tool-events.jsonl'
        tool_telemetry.append(path, 'tool_start', agentId='attempt-1', callId='call-7', tool='probe')
        with path.open('a') as stream:
            stream.write('{"event":')
        context = tool_telemetry.failure_context(path, 'attempt-1')
        self.assertEqual(('call-7', 'probe', 'interrupted'), (context['callId'], context['tool'], context['tool_status']))
        self.assertIsNone(tool_telemetry.failure_context(path, 'other-attempt')['callId'])

    def test_extra_counters_and_resume_segments_never_impute_unknown_usage(self):
        attempts = []
        for index, segment in enumerate(('initial', 'resume-1')):
            directory = self.root/str(index)
            directory.mkdir()
            envelope = dict(usage=dict(input_tokens=10, output_tokens=4, input_tokens_details=dict(cached_tokens=0),
                                      cache_creation_input_tokens=2, request_count=1))
            if index:
                del envelope['usage']['cache_creation_input_tokens']
            (directory/'stdout.json').write_text(json.dumps(envelope))
            metrics.finish(directory, backend='fixture', exit_code=0, category=None, duration_seconds=.5,
                           correlation={'attempt_id': str(index)}, segment_id=segment)
            attempts.append(dict(run_dir=str(directory), segment_id=segment))
            meta = exchange.read_json(directory/'meta.json')
            self.assertEqual(str(index), meta['agentId'])
            self.assertIsNone(meta['client_agent_id'])
        result = metrics.aggregate([dict(steps={'s': dict(attempts=attempts)})])
        self.assertEqual((20, 8, 0, 2), (result['input_tokens'], result['output_tokens'], result['cache_read_tokens'], result['request_count']))
        self.assertIsNone(result['cache_write_tokens'])
        self.assertEqual(2, result['known_cache_write_tokens'])
        self.assertEqual({'initial', 'resume-1'}, set(result['segments']))
        self.assertEqual(10, result['segments']['resume-1']['input_tokens'])
        self.assertEqual(dict(cache_read_tokens=None, cache_write_tokens=None, request_count=None),
                         metrics.extra_usage(dict(usage=dict(cache_read_tokens=True, request_count=-1))))
