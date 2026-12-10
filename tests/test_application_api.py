"""Command replay, combined handoff and old acceptance gates; no live model."""
from concurrent.futures import ThreadPoolExecutor
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'scripts')]
from qa_agent import APIError, TaskAPI
from qa_agent import capabilities
from qa_agent.application import legacy
from qa_project import initialize
import task_exchange as exchange
from environment_fixtures import bind_environment, attach_environment_checks
from self_review_fixtures import review_for, publish_content_review
from package_agent import build_package, verify_archive
import qa_release
from update_fixtures import copy_package


class ApplicationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.project = self.root / 'project with пробелами'
        self.project.mkdir()
        initialize(self.project)
        self.api = TaskAPI(self.project)
        self.state = self.project / '.qa-agent-state/tasks/QA-1/task.json'
        self.scope = dict(task_id='QA-1', title='Проверка', criteria=dict(schema_version=1,
            criteria=[dict(criterion_id='C-1', description='API доступен', source='requirements.md', required=True)]))
        self.requirements = self.project / 'requirements.md'
        self.requirements.write_text('Подтвердить доступность API', encoding='utf-8')

    @property
    def revision(self):
        return exchange.read_state(self.state)['revision']

    def opening(self):
        return self.api.execute('task open', self.scope, command_id='open-1')

    def assignment(self, rid='env-1'):
        value = dict(task_id='QA-1', request_id=rid, agent='qa-test-env-configurator', stage='environment',
            goal='Проверить API', acceptance_criteria=['API доступен'], criterion_ids=['C-1'],
            stop_condition='Нет доступа', expected_artifact='JSON и доказательства',
            inputs=[str(self.requirements)], result_path=str(self.project / (rid + '.json')))
        return bind_environment(value, self.project)

    def preparing(self, assignment=None, **metadata):
        packet = dict(task_id='QA-1', assignment=assignment or self.assignment())
        return self.api.execute('assignment prepare', packet,
                               **dict(command_id='prepare-1', expected_revision=1, **metadata))

    def test_read_only_operations_do_not_create_state_or_start_processes(self):
        before = sorted(str(p) for p in self.project.rglob('*'))
        with patch('subprocess.Popen', side_effect=AssertionError('No processes for local discovery')):
            result = self.api.execute('task list', {})
        self.assertEqual([], result['result']['tasks'])
        self.assertTrue(result['result']['snapshot_only'])
        self.assertFalse(result['production_ready'])
        self.assertEqual(before, sorted(str(p) for p in self.project.rglob('*')))

    def test_open_replay_preserves_advanced_state_and_rejects_changed_arguments(self):
        first = self.opening()
        self.preparing()
        before = self.state.read_bytes()
        self.assertEqual(first, self.opening())
        changed = copy.deepcopy(self.scope)
        changed['title'] = 'Другая цель'
        with self.assertRaises(APIError) as caught:
            self.api.execute('task open', changed, command_id='open-1')
        self.assertEqual('command_conflict', caught.exception.code)
        self.assertEqual(before, self.state.read_bytes())

    def test_combined_prepare_has_one_revision_and_replays_original_delivery(self):
        self.opening()
        assignment = self.assignment()
        first = self.preparing(assignment)
        state = exchange.read_state(self.state)
        self.assertEqual(2, state['revision'])
        self.assertEqual(['assignment_ready', 'handoff_prepared'], [e['kind'] for e in state['events']])
        self.assertEqual('dispatching', state['requests']['env-1']['status'])
        before = self.state.read_bytes()
        handoff_path = Path(first['result']['handoff_path'])
        content = handoff_path.read_bytes()
        self.requirements.write_text('Изменённые требования', encoding='utf-8')
        self.assertEqual(first, self.preparing(assignment))
        self.assertEqual(before, self.state.read_bytes())
        self.assertEqual(content, handoff_path.read_bytes())
        row = state['requests']['env-1']
        with self.assertRaisesRegex(ValueError, 'изменились'):
            exchange.start_request(self.state, 'env-1', 'fixture-owner', row['delivery_id'], self.revision)

    def test_creation_receipt_remains_historical_after_criteria_change(self):
        first = self.opening()
        changed = copy.deepcopy(self.scope['criteria'])
        changed['criteria'][0]['description'] = 'Уточнённый критерий'
        exchange.set_criteria(self.state, changed, self.revision)
        before = self.state.read_bytes()
        self.assertEqual(first, self.opening())
        self.assertEqual(before, self.state.read_bytes())

    def test_receipt_capacity_blocks_new_command_without_losing_old_replays(self):
        first = self.opening()
        state = exchange.read_state(self.state)
        state['command_receipts'].update({f'fixture-{i}': dict(request_sha256='0' * 64,
            reply=dict(revision=1, result={})) for i in range(999)})
        exchange.atomic_write(self.state, state)
        before = self.state.read_bytes()
        self.assertEqual(first, self.opening())
        with self.assertRaises(APIError) as caught:
            self.preparing()
        self.assertIn('receipt limit', str(caught.exception))
        self.assertEqual(before, self.state.read_bytes())

    def test_concurrent_identical_commands_share_one_delivery(self):
        self.opening()
        assignment = self.assignment()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: self.preparing(assignment), range(2)))
        self.assertEqual(results[0], results[1])
        self.assertEqual(2, self.revision)
        self.assertEqual(1, len(exchange.read_state(self.state)['requests']))

    def test_concurrent_open_commands_are_durable_and_identical(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: self.opening(), range(2)))
        self.assertEqual(results[0], results[1])
        self.assertEqual(1, self.revision)

    def test_new_command_cannot_reuse_stale_revision_or_changed_command_id(self):
        self.opening()
        assignment = self.assignment()
        self.preparing(assignment)
        before = self.state.read_bytes()
        for command_id, expected_code in [('prepare-other', 'revision_conflict'), ('prepare-1', 'command_conflict')]:
            changed = copy.deepcopy(assignment)
            changed['goal'] = 'Другое назначение'
            with self.assertRaises(APIError) as caught:
                self.api.execute('assignment prepare', dict(task_id='QA-1', assignment=changed),
                                 command_id=command_id, expected_revision=1)
            self.assertEqual(expected_code, caught.exception.code)
        self.assertEqual(before, self.state.read_bytes())

    def test_rejected_handoff_rolls_back_assignment_as_well(self):
        self.opening()
        assignment = self.assignment()
        before = self.state.read_bytes()
        with self.assertRaises(APIError):
            self.api.execute('assignment prepare', dict(task_id='QA-1', assignment=assignment,
                             output=assignment['result_path']), command_id='bad-output', expected_revision=1)
        self.assertEqual(before, self.state.read_bytes())
        self.assertEqual({}, exchange.read_state(self.state)['requests'])

    def test_publication_failure_recovers_committed_handoff_without_new_assignment(self):
        self.opening()
        assignment = self.assignment()
        output = self.project / '.qa-agent/artifacts/QA-1/handoffs/env-1.json'
        actual_write = legacy.files.atomic_bytes
        def fail_output(path, *args, **kwargs):
            if Path(path) == output:
                raise OSError('fixture disk full')
            return actual_write(path, *args, **kwargs)
        with patch.object(legacy.files, 'atomic_bytes', side_effect=fail_output):
            with self.assertRaises(APIError) as caught:
                self.preparing(assignment)
        self.assertEqual('handoff_publication_failed', caught.exception.code)
        self.assertTrue(caught.exception.details['command_committed'])
        before = self.state.read_bytes()
        recovered = self.preparing(assignment)
        self.assertEqual(before, self.state.read_bytes())
        self.assertEqual(2, recovered['revision'])
        self.assertTrue(output.is_file())
        output.write_text('different bytes')
        with self.assertRaises(APIError) as conflict:
            self.preparing(assignment)
        self.assertEqual('handoff_publication_failed', conflict.exception.code)
        self.assertEqual('different bytes', output.read_text())
        self.assertEqual(before, self.state.read_bytes())

    def submitted(self):
        self.opening()
        assignment = self.assignment()
        self.preparing(assignment)
        evidence = self.project / 'proof.txt'
        evidence.write_text('fixture API response', encoding='utf-8')
        report = dict(task_id='QA-1', request_id='env-1', agent='qa-test-env-configurator',
            event='environment_ready', summary='Учебный стенд', artifacts=[str(evidence)], blockers=[],
            self_review=review_for(), payload=dict(environment_id='fixture', product_version='v1',
                verified_capabilities=['API'], limitations=[]))
        attach_environment_checks(report, assignment, [str(evidence)])
        (self.project / 'env-1.json').write_text(json.dumps(report), encoding='utf-8')
        return self.api.execute('result submit', dict(task_id='QA-1', request_id='env-1'),
                                command_id='submit-1', expected_revision=self.revision)

    def test_result_and_review_replay_keep_full_validator_and_blocking_gate(self):
        self.submitted()
        before = self.state.read_bytes()
        self.api.execute('result submit', dict(task_id='QA-1', request_id='env-1'),
                         command_id='submit-1', expected_revision=1)
        self.assertEqual(before, self.state.read_bytes())
        publish_content_review(self.state, 'env-1')
        before = self.state.read_bytes()
        with self.assertRaises(APIError) as caught:
            self.api.execute('review record', dict(task_id='QA-1', request_id='env-1',
                decision='Cannot hide blocking review', passed=True), command_id='accept-1',
                expected_revision=self.revision)
        self.assertIn('Unresolved blocking', str(caught.exception))
        self.assertEqual(before, self.state.read_bytes())

    def test_full_api_acceptance_and_completion_replay_preserve_proof_checks(self):
        self.submitted()
        review_args = dict(task_id='QA-1', request_id='env-1', decision='Evidence read', passed=True)
        first = self.api.execute('review record', review_args, command_id='review-1', expected_revision=self.revision)
        before = self.state.read_bytes()
        self.assertEqual(first, self.api.execute('review record', review_args,
                         command_id='review-1', expected_revision=1))
        self.assertEqual(before, self.state.read_bytes())
        packet = dict(assessments=[dict(criterion_id='C-1', status='verified', decision='Evidence matches scope',
            request_ids=['env-1'], evidence=['proof.txt'])])
        self.api.execute('task assess', dict(task_id='QA-1', packet=packet),
                         command_id='assess-1', expected_revision=self.revision)
        finish = dict(task_id='QA-1', outcome='passed', decision='All criteria checked')
        completed = self.api.execute('task complete', finish, command_id='complete-1', expected_revision=self.revision)
        before = self.state.read_bytes()
        self.assertEqual(completed, self.api.execute('task complete', finish,
                         command_id='complete-1', expected_revision=1))
        self.assertEqual(before, self.state.read_bytes())
        self.assertEqual('completed', exchange.read_state(self.state)['execution_status'])

    def test_invalid_result_is_not_registered_and_missing_metadata_is_rejected(self):
        self.opening()
        self.preparing()
        (self.project / 'env-1.json').write_text('{}')
        before = self.state.read_bytes()
        with self.assertRaises(APIError):
            self.api.execute('result submit', dict(task_id='QA-1', request_id='env-1'),
                             command_id='bad-result', expected_revision=2)
        for revision in (None, True, 0):
            with self.assertRaises(APIError):
                self.api.execute('task complete', dict(task_id='QA-1', outcome='passed', decision='No proof'),
                                 command_id='invalid-metadata', expected_revision=revision)
        self.assertEqual(before, self.state.read_bytes())

    def test_independent_cli_clients_share_the_committed_prepare(self):
        self.opening()
        source = self.project / 'assignment.json'
        source.write_text(json.dumps(self.assignment()), encoding='utf-8')
        command = [sys.executable, '-I', '-B', str(ROOT / 'scripts/qa.py'),
            '--project-root', str(self.project), 'assignment', 'prepare', '--task-id', 'QA-1',
            '--input', str(source), '--command-id', 'prepare-cli', '--expected-revision', '1']
        def run(_):
            result = subprocess.run(command, cwd=self.root, capture_output=True, text=True, timeout=20)
            self.assertEqual(0, result.returncode, result.stdout + result.stderr)
            return json.loads(result.stdout)
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(run, range(2)))
        self.assertEqual(responses[0], responses[1])
        self.assertEqual(2, self.revision)

    def test_cli_isolated_from_foreign_cwd_and_pythonpath_and_emits_structured_error(self):
        foreign = self.root / 'foreign'
        foreign.mkdir()
        marker = foreign / 'executed'
        (foreign / 'qa_agent.py').write_text(f'open({str(marker)!r}, "w").write("bad")')
        criteria = self.root / 'criteria.json'
        criteria.write_text(json.dumps(self.scope['criteria']))
        command = [sys.executable, str(ROOT / 'scripts/qa.py'), '--project-root', str(self.project),
            'task', 'open', '--task-id', 'QA-1', '--title', self.scope['title'], '--criteria', str(criteria),
            '--command-id', 'open-cli']
        result = subprocess.run(command, cwd=foreign, env=dict(os.environ, PYTHONPATH=str(foreign)),
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(0, result.returncode, result.stderr + result.stdout)
        self.assertFalse(marker.exists())
        self.assertFalse(json.loads(result.stdout)['production_ready'])
        changed = command.copy()
        changed[changed.index('--title') + 1] = 'Changed scope'
        rejected = subprocess.run(changed, cwd=foreign, capture_output=True, text=True, timeout=20)
        self.assertEqual(2, rejected.returncode)
        self.assertEqual('command_conflict', json.loads(rejected.stdout)['code'])
        invalid = subprocess.run([sys.executable, '-I', str(ROOT / 'scripts/qa.py'), 'run', 'start'],
                                 cwd=foreign, capture_output=True, text=True, timeout=20)
        self.assertEqual(2, invalid.returncode)
        self.assertEqual('invalid_arguments', json.loads(invalid.stdout)['code'])


class CapabilityInventoryTests(unittest.TestCase):
    def test_missing_cli_never_contacts_model_or_claims_admission(self):
        with patch.object(capabilities, 'host_inventory', return_value={}), patch.object(
                capabilities.shutil, 'which', return_value=None), patch.object(capabilities.subprocess, 'run') as run:
            result = capabilities.inspect_runtime()
        run.assert_not_called()
        self.assertEqual('blocked', result['status'])
        self.assertFalse(result['model_contacted'])
        self.assertFalse(result['production_ready'])
        self.assertEqual({'unverified'}, set(result['behavioral_checks'].values()))

    def test_advertised_flags_only_produce_unverified_metadata(self):
        required = legacy.runtime.ISOLATION_FLAGS + ['--mcp-config', '--allowed-tools']
        for bare, status in [('--bare', 'unverified'), ('--bare-mode', 'blocked')]:
            flags = ' '.join(required).replace('--bare', bare)
            responses = [subprocess.CompletedProcess([], 0, flags, ''),
                         subprocess.CompletedProcess([], 0, 'fixture-version', '')]
            with patch.object(capabilities, 'host_inventory', return_value={}), patch.object(
                    capabilities.shutil, 'which', return_value=sys.executable), patch.object(
                    capabilities.subprocess, 'run', side_effect=responses) as run:
                result = capabilities.inspect_runtime()
            self.assertEqual(status, result['status'])
            self.assertFalse(result['production_ready'])
            self.assertEqual({'unverified'}, set(result['behavioral_checks'].values()))
            self.assertEqual(['--help', '--version'], [call.args[0][1] for call in run.call_args_list])

    def test_process_inspection_denial_is_visible_without_inventing_a_dead_owner(self):
        with patch.object(legacy.processes, 'identity', return_value={'pid': 123}), patch.object(
                legacy.processes, 'group_alive', side_effect=PermissionError('fixture ps denied')):
            result = capabilities.host_inventory()
        self.assertEqual('available', result['process_identity']['status'])
        self.assertEqual('unavailable', result['process_inspection']['status'])
        self.assertIn('ps denied', result['process_inspection']['diagnostic'])


class PackagedApplicationTests(unittest.TestCase):
    def test_built_archive_runs_new_cli_without_source_checkout(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary).resolve()
            archive = build_package(ROOT, base / 'release', '2026-11-09')
            manifest = verify_archive(archive)
            self.assertIn('qa_agent/application.py', {item['path'] for item in manifest['files']})
            qa_release.unpack(archive, base / 'unpacked')
            package = base / 'unpacked/qa-agent'
            project = base / 'project'
            project.mkdir()
            initialized = subprocess.run([sys.executable, '-B', str(package / 'scripts/qa_project.py'),
                'init', '--project-root', str(project)], cwd=base, capture_output=True, text=True, timeout=20)
            self.assertEqual(0, initialized.returncode, initialized.stderr)
            result = subprocess.run([sys.executable, '-I', '-B', str(package / 'scripts/qa.py'),
                '--project-root', str(project), 'task', 'list'], cwd=base, capture_output=True, text=True, timeout=20)
            self.assertEqual(0, result.returncode, result.stderr)
            self.assertEqual([], json.loads(result.stdout)['result']['tasks'])
            broken = base / 'missing-module.zip'
            with zipfile.ZipFile(archive) as source, zipfile.ZipFile(broken, 'w') as target:
                for item in source.infolist():
                    if item.filename == 'qa-agent/qa_agent/application.py':
                        continue
                    data = source.read(item)
                    if item.filename == 'qa-agent/PACKAGE_MANIFEST.json':
                        value = json.loads(data)
                        value['files'] = [row for row in value['files'] if row['path'] != 'qa_agent/application.py']
                        data = json.dumps(value).encode('utf-8')
                    target.writestr(item, data)
            with self.assertRaisesRegex(ValueError, 'missing QA application'):
                verify_archive(broken)

    def test_release_dependency_walk_rejects_missing_relative_module(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve() / 'source'
            copy_package(ROOT, root)
            application = root / 'qa_agent/application.py'
            application.write_text(application.read_text() + '\nfrom . import missing_helper\n')
            with self.assertRaisesRegex(ValueError, 'missing launcher dependency: qa_agent.missing_helper'):
                qa_release.validate(root)


if __name__ == '__main__':
    unittest.main()
