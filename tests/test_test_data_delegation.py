"""Synthetic delegation and readiness checks; no live application/model calls."""
import copy
from datetime import datetime, timedelta, timezone
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import context_builder as cb
import test_data_delegation as delegation
from run_agent_benchmark import instructions
from profile_skills import candidate_documents

spec = importlib.util.spec_from_file_location('delegated_data_demo', ROOT / 'examples/data-readiness/build_demo.py')
demo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(demo)


class TestDataDelegationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = demo.build(Path(self.temporary.name) / 'project')
        self.result = self.root / 'result.json'
        self.scope = self.root / 'data-assignment.json'
        self.message = json.loads(self.result.read_text())
        self.task = self.message['task_id']
        self.request = self.message['request_id']

    def save(self, message):
        self.result.write_text(json.dumps(message))

    def relay(self, **kwargs):
        return delegation.relay(self.result, task_id=self.task, request_id=self.request,
                                data_assignment=self.scope, **kwargs)

    def test_route_preserves_scope_and_paths_without_loading_source_into_receipt(self):
        source = self.root / 'request.md'
        source.write_text('PRIVATE DATA REQUEST')
        value = delegation.route(source, task_id=self.task, request_id=self.request,
                                 project_root=self.root, data_assignment=self.scope)
        self.assertEqual(delegation.ROLE, value['agent'])
        self.assertEqual(str(self.root), value['project_root'])
        self.assertEqual(str(ROOT), value['package_root'])
        self.assertEqual(str(self.scope), value['data_assignment'])
        self.assertIn(str(source), value['inputs'])
        self.assertEqual(['TC-1', 'TC-2'], value['scenario_ids'])
        self.assertTrue(value['data_checks_required'])
        self.assertNotIn('PRIVATE DATA REQUEST', json.dumps(value))
        self.assertNotIn('gateway', value)

    def test_foreign_route_assignment_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'another task'):
            delegation.route(self.root / 'requirements.txt', task_id='FOREIGN', request_id='r',
                             project_root=self.root, data_assignment=self.scope)

    def test_managed_context_freezes_full_workflow_for_executor_only(self):
        for mode in ('compact', 'full'):
            profile = cb.profile(dict(agent=delegation.ROLE), dict(context_mode=mode))
            self.assertTrue(set(delegation.INSTRUCTIONS) <= profile['documents'].keys())
            step = dict(context_profile=profile,
                        instruction_hashes={name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
                                            for name in profile['documents']},
                        context_builder_sha256=hashlib.sha256((ROOT / 'scripts/context_builder.py').read_bytes()).hexdigest())
            snapshots = cb.snapshots(step)
            self.assertEqual((ROOT / delegation.WORKFLOW).read_text(), snapshots[delegation.WORKFLOW])
            step['instruction_hashes'][delegation.WORKFLOW] = '0' * 64
            with self.assertRaisesRegex(ValueError, 'instructions changed'):
                cb.snapshots(step)
        other = cb.profile(dict(agent='qa-feature-tester'), {})
        self.assertFalse(set(delegation.INSTRUCTIONS) & other['documents'].keys())

    def test_benchmark_candidate_is_self_contained_without_read_tools(self):
        _, snapshots = instructions('custom', True, role=delegation.ROLE, profile_skills=True)
        self.assertEqual((ROOT / delegation.WORKFLOW).read_text(), snapshots[delegation.WORKFLOW])
        _, baseline = instructions('custom', True, role=delegation.ROLE)
        self.assertNotIn(delegation.WORKFLOW, baseline)
        self.assertEqual((delegation.ENTRY,), candidate_documents(delegation.ROLE, '2.3.29'))
        self.assertEqual(delegation.INSTRUCTIONS, candidate_documents(delegation.ROLE, '2.3.30'))

    def test_ready_receipt_keeps_values_recipe_and_evidence_out_of_parent_context(self):
        value = self.relay()
        self.assertEqual('data_ready', value['event'])
        self.assertEqual(['TC-1', 'TC-2'], value['scenario_ids'])
        self.assertEqual([], value['blocked_scenarios'])
        self.assertEqual(hashlib.sha256(self.result.read_bytes()).hexdigest(), value['result_sha256'])
        for private in ('own-paid', 'verified_properties', 'cleanup', 'Synthetic file observation'):
            self.assertNotIn(private, json.dumps(value))

    def test_partial_receipt_exposes_only_proven_scenarios(self):
        partial = demo.build(Path(self.temporary.name) / 'partial', partial=True)
        value = delegation.relay(partial / 'result.json', task_id=self.task, request_id=self.request,
                                 data_assignment=partial / 'data-assignment.json')
        self.assertEqual('data_partial', value['event'])
        self.assertEqual(['TC-1'], value['scenario_ids'])
        self.assertEqual(['TC-2'], value['blocked_scenarios'])

    def test_blocked_without_scope_can_be_relayed_but_ready_cannot(self):
        with self.assertRaisesRegex(ValueError, 'independent data_assignment'):
            delegation.relay(self.result, task_id=self.task, request_id=self.request)
        message = copy.deepcopy(self.message)
        message.update(event='blocked', blockers=['Need coordinator data_assignment'])
        message['payload'] = dict(limitations=['No data prepared'])
        for check in message['self_review']['checks']:
            check['evidence'] = ['report:/payload/limitations', 'assignment:/acceptance_criteria']
        self.save(message)
        value = delegation.relay(self.result, task_id=self.task, request_id=self.request)
        self.assertEqual('blocked', value['event'])
        self.assertEqual([], value['scenario_ids'])

    def test_scoped_blocker_does_not_expose_any_scenario_as_ready(self):
        self.message.update(event='blocked', blockers=['Need an authorized writer'])
        self.save(self.message)
        value = self.relay()
        self.assertEqual([], value['scenario_ids'])
        self.assertEqual(['TC-1', 'TC-2'], value['blocked_scenarios'])

    def test_partial_cannot_expand_proven_subset(self):
        partial = demo.build(Path(self.temporary.name) / 'partial', partial=True)
        message = json.loads((partial / 'result.json').read_text())
        message['payload']['scenario_ids'] = ['TC-1', 'TC-2']
        message['payload']['blocked_scenarios'] = []
        (partial / 'result.json').write_text(json.dumps(message))
        with self.assertRaises(ValueError):
            delegation.relay(partial / 'result.json', task_id=self.task, request_id=self.request,
                             data_assignment=partial / 'data-assignment.json')

    def test_foreign_identity_is_rejected(self):
        for field in ('task_id', 'request_id', 'agent'):
            with self.subTest(field=field):
                changed = copy.deepcopy(self.message)
                changed[field] = 'foreign'
                self.save(changed)
                with self.assertRaises(ValueError):
                    self.relay()

    def test_missing_checks_wrong_hash_and_unavailable_data_cannot_be_ready(self):
        for mutation in ('missing', 'hash', 'cleaned', 'unknown', 'failed'):
            with self.subTest(mutation=mutation):
                changed = copy.deepcopy(self.message)
                payload = changed['payload']
                if mutation == 'missing':
                    payload['verified_properties'].pop()
                elif mutation == 'hash':
                    payload['data_assignment_sha256'] = '0' * 64
                elif mutation == 'failed':
                    payload['verified_properties'][0]['status'] = 'failed'
                else:
                    payload['data_state'] = mutation
                self.save(changed)
                with self.assertRaises(ValueError):
                    self.relay()

    def test_expired_data_is_not_relayed_as_ready(self):
        scope = json.loads(self.scope.read_text())
        scope['expires_at'] = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
        scope['created_at'] = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
        self.scope.write_text(json.dumps(scope))
        self.message['payload']['data_assignment_sha256'] = hashlib.sha256(self.scope.read_bytes()).hexdigest()
        for row in self.message['payload']['verified_properties']:
            row['observed_at'] = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
        self.save(self.message)
        with self.assertRaisesRegex(ValueError, 'expired'):
            self.relay()

    def test_cli_from_unrelated_directory_and_failure_exit(self):
        args = [sys.executable, '-B', str(ROOT / 'scripts/test_data_delegation.py'), 'relay',
                '--result', str(self.result), '--data-assignment', str(self.scope),
                '--task-id', self.task, '--request-id', self.request]
        run = subprocess.run(args, cwd=self.temporary.name, capture_output=True, text=True)
        self.assertEqual(0, run.returncode, run.stdout + run.stderr)
        self.assertEqual('data_ready', json.loads(run.stdout)['event'])
        args[-1] = 'foreign'
        run = subprocess.run(args, cwd=self.temporary.name, capture_output=True, text=True)
        self.assertEqual(2, run.returncode)
        self.assertEqual('blocked', json.loads(run.stdout)['status'])


if __name__ == '__main__':
    unittest.main()
