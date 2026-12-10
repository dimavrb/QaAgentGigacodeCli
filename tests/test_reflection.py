"""Frozen reflection, provenance, replays and separation from acceptance; no live model."""
from concurrent.futures import ThreadPoolExecutor
import copy
import json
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
from qa_agent import reflection as r
from qa_project import initialize
import failure_journal
import task_exchange as exchange
from package_agent import build_package, verify_archive


class ReflectionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.project = Path(self.temporary.name).resolve() / 'проект with spaces'
        self.project.mkdir()
        initialize(self.project)
        self.api = TaskAPI(self.project)
        self.api.execute('task open', dict(task_id='QA-1', title='Проверить API',
            criteria=dict(schema_version=1, criteria=[dict(criterion_id='C-1',
                description='API отвечает', source='requirements.md', required=True)])), command_id='open')
        self.registry = self.project / '.qa-agent-state/tasks/QA-1/task.json'
        self.state = exchange.read_state(self.registry)
        self.result = self.project / 'result.json'
        self.assignment = dict(task_id='QA-1', request_id='author-1', agent='qa-analyst', stage='analysis',
            goal='Проверить требования', acceptance_criteria=['API отвечает'], criterion_ids=['C-1'],
            stop_condition='Нет требований', expected_artifact='Отчёт', result_path=str(self.result), inputs=[])
        self.state['requests']['author-1'] = dict(assignment=self.assignment, status='accepted',
            owner_task_id=None, result=None, review=dict(status='passed', decision='Проверено'))
        self.write_result()
        self.execution = self.project / 'execution.json'

    def save(self, path, value):
        path.write_bytes(r.encode(value))

    def write_result(self, event='analysis_ready', fixes=None):
        self.save(self.result, dict(task_id='QA-1', request_id='author-1', agent='qa-analyst', event=event,
            summary='Проверено', payload={}, self_review=dict(fixes=fixes or [])))
        self.state['requests']['author-1']['result'] = dict(path=str(self.result), event=event,
            summary='Проверено', artifact_hashes={str(self.result): r.digest(self.result.read_bytes())})
        self.save(self.registry, self.state)

    def managed(self, durations=(2, 3), tokens=(10, None)):
        steps = {'author': dict(status='accepted', attempts=[])}
        for index, (duration, count) in enumerate(zip(durations, tokens), 1):
            directory = self.project / ('attempt-' + str(index))
            directory.mkdir()
            aid = 'attempt-' + str(index)
            rid = 'author-1'
            steps['author']['attempts'].append(dict(attempt_id=aid, request_id=rid,
                assignment=self.assignment, run_dir=str(directory), status='finished',
                category='timeout' if index == 1 else 'success', segment_id='initial' if index == 1 else 'resume-1'))
            self.save(directory / 'metrics.json', dict(schema_version=1, backend='fixture',
                category='timeout' if index == 1 else 'success', duration_seconds=duration,
                input_tokens=count, output_tokens=2, segment_id='initial' if index == 1 else 'resume-1',
                correlation=dict(task_id='QA-1', trace_id=self.state['trace_id'], request_id=rid,
                    attempt_id=aid, step_id='author', retry=index > 1)))
            (directory / 'tool-events.jsonl').write_text(json.dumps(dict(event='tool_timeout',
                observed_at='2026-01-01T00:00:00+00:00', agentId=aid, callId='call-1', tool='read',
                arguments={'secret': 'DO-NOT-COPY-ARGUMENTS'}, response='DO-NOT-COPY-RESPONSE')) + '\n')
        self.save(self.execution, dict(schema_version=1, task_id='QA-1', trace_id=self.state['trace_id'],
            revision=1, steps=steps, plan={'prompt': 'DO-NOT-COPY-PROMPT'}, token='DO-NOT-COPY-TOKEN'))

    def prepare(self, **args):
        return self.api.execute('reflection prepare', dict(task_id='QA-1', **args))['result']

    def analyze(self, pack, **args):
        return self.api.execute('reflection analyze', dict(pack=pack['pack_path'], **args))['result']

    def report(self, result):
        return r.decode(Path(result['report_path']).read_bytes())

    def assessment(self, pack):
        return dict(schema_version=1, snapshot_id=pack['snapshot_id'], author=dict(kind='model', name='fixture'),
            findings=[dict(finding_id='A-1', observation='Нужно проверить причину переделки.',
                evidence=[r.evidence('registry', '/requests/author-1/assignment/acceptance_criteria')],
                cause=dict(status='suspected', description='Возможно, неполное ожидание.'),
                proposed_change='Проверять ожидания перед назначением.',
                verification='Сравнить на новых задачах с изменением и без него.')])

    def test_prepare_analyze_check_leave_task_unchanged_and_replay_same_artifacts(self):
        before = self.registry.read_bytes()
        with patch('subprocess.Popen', side_effect=AssertionError('No model/tool execution')):
            with ThreadPoolExecutor(max_workers=2) as pool:
                packs = list(pool.map(lambda _: self.prepare(), range(2)))
            self.assertEqual(packs[0], packs[1])
            pack = packs[0]
            with ThreadPoolExecutor(max_workers=2) as pool:
                reports = list(pool.map(lambda _: self.analyze(pack), range(2)))
            self.assertEqual(reports[0], reports[1])
            analyzed = reports[0]
            checked = self.api.execute('reflection check', dict(pack=pack['pack_path'], report=analyzed['report_path']))
        self.assertTrue(checked['result']['structurally_valid'])
        self.assertTrue(checked['result']['semantic_review_required'])
        self.assertEqual([], self.report(analyzed)['observations'])
        self.assertIsNone(self.report(analyzed)['metrics']['managed_attempts'])
        self.assertEqual(before, self.registry.read_bytes())
        self.assertEqual(pack, self.prepare())
        self.assertEqual(analyzed, self.analyze(pack))
        self.assertFalse(checked['production_ready'])

    def test_blocked_result_is_not_an_agent_error(self):
        self.write_result(event='blocked')
        report = self.report(self.analyze(self.prepare()))
        self.assertEqual([], report['observations'])
        self.assertIsNone(report['metrics']['task_error_rate'])

    def test_terminal_runtime_envelopes_keep_only_the_qa_message(self):
        self.write_result(fixes=['Исправлен вывод.'])
        message = r.decode(self.result.read_bytes())
        for value in (dict(structured_result=message), dict(response=json.dumps(message)),
                      [dict(type='system', prompt='PRIVATE-TRANSCRIPT'), dict(type='result', result=message)]):
            self.save(self.result, value)
            self.state['requests']['author-1']['result']['artifact_hashes'][str(self.result)] = r.digest(self.result.read_bytes())
            self.save(self.registry, self.state)
            pack = self.prepare()
            _, loaded = r.verify_pack(Path(pack['pack_path']))
            self.assertEqual(message, loaded['result:author-1'])
            self.assertNotIn('PRIVATE-TRANSCRIPT', r.encode(loaded).decode())
            self.assertIn('self_review_fixes', {row['kind'] for row in self.report(self.analyze(pack))['observations']})

    def test_all_attempts_including_failure_and_resume_count_with_unknown_usage(self):
        self.managed()
        pack = self.prepare(execution_state=str(self.execution))
        report = self.report(self.analyze(pack))
        self.assertEqual(2, report['metrics']['managed_attempts'])
        self.assertEqual(5, report['metrics']['duration_seconds']['total'])
        self.assertEqual(10, report['metrics']['input_tokens']['known_sum'])
        self.assertIsNone(report['metrics']['input_tokens']['total'])
        self.assertIsNone(report['metrics']['end_to_end_seconds'])
        self.assertFalse(report['quality_improvement_verified'])
        kinds = [row['kind'] for row in report['observations']]
        self.assertIn('multiple_attempts', kinds)
        self.assertIn('attempt_failure', kinds)
        self.assertEqual(2, kinds.count('tool_failure'))
        frozen = '\n'.join(path.read_text() for path in Path(pack['pack_path']).parent.rglob('*.json'))
        for forbidden in ('DO-NOT-COPY-ARGUMENTS', 'DO-NOT-COPY-RESPONSE', 'DO-NOT-COPY-PROMPT', 'DO-NOT-COPY-TOKEN'):
            self.assertNotIn(forbidden, frozen)

    def test_false_success_and_missing_metric_do_not_disappear(self):
        self.managed()
        (self.project / 'attempt-1/metrics.json').unlink()
        report = self.report(self.analyze(self.prepare(execution_state=str(self.execution))))
        self.assertEqual(2, report['metrics']['managed_attempts'])
        self.assertIsNone(report['metrics']['duration_seconds']['total'])
        self.assertEqual(3, report['metrics']['duration_seconds']['known_sum'])
        self.assertTrue(any(row['code'] == 'source_unavailable' for row in report['limitations']))

    def test_foreign_metrics_and_execution_are_not_merged(self):
        self.managed()
        metric = self.project / 'attempt-1/metrics.json'
        value = r.decode(metric.read_bytes())
        value['correlation']['task_id'] = 'OTHER'
        self.save(metric, value)
        pack = self.prepare(execution_state=str(self.execution))
        report = self.report(self.analyze(pack))
        self.assertIsNone(report['metrics']['duration_seconds']['total'])
        self.assertEqual(3, report['metrics']['duration_seconds']['known_sum'])
        value = r.decode(self.execution.read_bytes())
        value['task_id'] = 'OTHER'
        self.save(self.execution, value)
        report = self.report(self.analyze(self.prepare(execution_state=str(self.execution))))
        self.assertIsNone(report['metrics']['managed_attempts'])
        self.assertEqual(0, report['metrics']['duration_seconds']['measured_attempts'])

    def test_unknown_trace_and_malformed_execution_are_explicit_limitations(self):
        self.managed()
        original = r.decode(self.execution.read_bytes())
        for edit in (lambda v: v['steps']['author']['attempts'][0].update(assignment=None),
                     lambda v: v['steps']['author'].update(attempts=None),
                     lambda v: v.update(schema_version=True)):
            value = copy.deepcopy(original)
            edit(value)
            self.save(self.execution, value)
            pack = self.prepare(execution_state=str(self.execution))
            self.assertTrue(any(row['code'] == 'source_invalid' and row['source_id'] == 'execution'
                                for row in pack['limitations']))
        self.state['trace_id'] = None
        self.save(self.registry, self.state)
        original['trace_id'] = None
        self.save(self.execution, original)
        report = self.report(self.analyze(self.prepare(execution_state=str(self.execution))))
        self.assertIsNone(report['metrics']['managed_attempts'])

    def test_changed_registered_evidence_is_excluded_and_old_hash_is_preserved(self):
        original = self.registry.read_bytes()
        self.result.write_text('{}')
        pack = self.prepare()
        manifest, loaded = r.verify_pack(Path(pack['pack_path']))
        self.assertNotIn('result:author-1', loaded)
        self.assertTrue(any(row['code'] == 'source_changed' for row in manifest['limitations']))
        self.assertEqual(original, self.registry.read_bytes())

    def test_frozen_pack_remains_usable_after_originals_change(self):
        pack = self.prepare()
        first = self.analyze(pack)
        self.result.unlink()
        self.state['revision'] += 1
        self.save(self.registry, self.state)
        self.assertEqual(first, self.analyze(pack))
        self.assertNotEqual(pack['snapshot_id'], self.prepare()['snapshot_id'])

    def test_tampered_frozen_evidence_and_report_are_rejected(self):
        pack = self.prepare()
        analyzed = self.analyze(pack)
        report = self.report(analyzed)
        report['metrics']['end_to_end_seconds'] = 1
        self.save(Path(analyzed['report_path']), report)
        with self.assertRaisesRegex(APIError, 'recalculated'):
            self.api.execute('reflection check', dict(pack=pack['pack_path'], report=analyzed['report_path']))
        root = Path(pack['pack_path']).parent
        (root / 'sources/0000.json').write_text('{}')
        with self.assertRaisesRegex(APIError, 'SHA256'):
            self.analyze(pack)

    def test_interrupted_publication_repairs_same_files_without_overwriting_conflict(self):
        original = r.publish
        def interrupted(path, raw):
            if path.name == 'pack.json':
                raise OSError('fixture publication failure')
            return original(path, raw)
        before = self.registry.read_bytes()
        with patch.object(r, 'publish', side_effect=interrupted):
            with self.assertRaises(APIError):
                self.prepare()
        copied = list((self.project / '.qa-agent/artifacts').rglob('sources/*.json'))
        self.assertTrue(copied)
        raw = copied[0].read_bytes()
        pack = self.prepare()
        self.assertEqual(raw, copied[0].read_bytes())
        self.assertEqual(before, self.registry.read_bytes())
        Path(pack['pack_path']).write_text('Conflicting file')
        with self.assertRaisesRegex(APIError, 'nothing was overwritten'):
            self.prepare()
        self.assertEqual('Conflicting file', Path(pack['pack_path']).read_text())

    def test_source_change_during_capture_never_publishes_a_manifest(self):
        original = r.registry_snapshot
        def changed(state):
            snapshot = original(state)
            changed_state = copy.deepcopy(state)
            changed_state['revision'] += 1
            self.save(self.registry, changed_state)
            return snapshot
        with patch.object(r, 'registry_snapshot', side_effect=changed):
            with self.assertRaisesRegex(APIError, 'changed during reflection capture'):
                self.prepare()
        self.assertEqual([], list(self.project.rglob('pack.json')))

    def test_open_tool_call_is_unknown_and_cancellation_does_not_become_error(self):
        self.managed(durations=(2,), tokens=(10,))
        execution = r.decode(self.execution.read_bytes())
        execution['steps']['author']['attempts'][0]['category'] = 'cancelled'
        self.save(self.execution, execution)
        metric_path = self.project / 'attempt-1/metrics.json'
        metric = r.decode(metric_path.read_bytes())
        metric['category'] = 'cancelled'
        self.save(metric_path, metric)
        (self.project / 'attempt-1/tool-events.jsonl').write_text(json.dumps(dict(
            event='tool_start', agentId='attempt-1', callId=1, tool='read')) + '\n')
        report = self.report(self.analyze(self.prepare(execution_state=str(self.execution))))
        self.assertEqual([], report['observations'])
        self.assertIn('tools_open_calls', {row['code'] for row in report['limitations']})
        self.assertEqual(2, report['metrics']['duration_seconds']['total'])

    def test_pack_traversal_and_cross_project_analysis_are_rejected(self):
        pack = self.prepare()
        other = self.project.parent / 'other-project'
        other.mkdir()
        with self.assertRaisesRegex(APIError, 'belong to this project'):
            TaskAPI(other).execute('reflection analyze', dict(pack=pack['pack_path']))
        path = Path(pack['pack_path'])
        manifest = r.decode(path.read_bytes())
        manifest['sources'][0]['file'] = '../registry.json'
        manifest['snapshot_id'] = r.digest(r.encode({k: v for k, v in manifest.items() if k != 'snapshot_id'}))
        self.save(path, manifest)
        with self.assertRaisesRegex(APIError, 'snapshot path'):
            self.analyze(pack)

    def test_duplicate_keys_and_invalid_assessment_json_are_structured_errors(self):
        pack = self.prepare()
        path = self.project / 'assessment.json'
        for raw in ('{"schema_version":1,"schema_version":1}', '[]', '{"number":1e999}'):
            path.write_text(raw)
            with self.assertRaises(APIError):
                self.analyze(pack, assessment=str(path))

    def test_assessment_is_scoped_cited_and_cannot_confirm_or_apply_improvement(self):
        pack = self.prepare()
        assessment = self.project / 'assessment.json'
        self.save(assessment, self.assessment(pack))
        analyzed = self.analyze(pack, assessment=str(assessment))
        report = self.report(analyzed)
        self.assertEqual('deterministic_with_assessment', report['analysis_kind'])
        self.assertFalse(report['changes_applied'])
        self.api.execute('reflection check', dict(pack=pack['pack_path'], report=analyzed['report_path']))
        for edit in (lambda v: v.update(snapshot_id='0' * 64),
                     lambda v: v['findings'][0]['cause'].update(status='confirmed'),
                     lambda v: v['findings'][0]['evidence'][0].update(pointer='/nonexistent'),
                     lambda v: v['findings'][0].update(verification=None)):
            value = self.assessment(pack)
            edit(value)
            self.save(assessment, value)
            with self.assertRaises(APIError):
                self.analyze(pack, assessment=str(assessment))

    def test_review_and_self_review_observations_are_evidence_bound(self):
        self.write_result(fixes=['Исправлен существенный вывод.'])
        self.state['events'].append(dict(event_id=1, kind='changes_requested', request_id='author-1', acknowledged=False))
        self.save(self.registry, self.state)
        report = self.report(self.analyze(self.prepare()))
        self.assertEqual(1, report['metrics']['review_change_events'])
        self.assertEqual({'self_review_fixes', 'review_changes_requested'}, {row['kind'] for row in report['observations']})

    def test_journal_filters_tasks_and_keeps_cause_as_recorded_not_newly_confirmed(self):
        journal = self.project / 'failures.jsonl'
        entry = json.loads((ROOT / 'examples/failure-journal/01-open.json').read_text())
        entry.update(task_id='QA-1', request_id='author-1')
        failure_journal.append_entry(journal, entry, ROOT / 'examples/failure-journal')
        other = copy.deepcopy(entry)
        other.update(task_id='OTHER', event_id='other-event', incident_id='other-incident', summary='OTHER-TASK-PRIVATE')
        failure_journal.append_entry(journal, other, ROOT / 'examples/failure-journal')
        pack = self.prepare(failure_journal=str(journal))
        manifest, loaded = r.verify_pack(Path(pack['pack_path']))
        self.assertEqual(1, len(loaded['journal']['entries']))
        report = self.report(self.analyze(pack))
        incident = next(row for row in report['observations'] if row['kind'] == 'recorded_incident')
        self.assertEqual('synthetic', incident['scope_kind'])
        self.assertEqual('unknown', incident['recorded_cause_status'])
        self.assertNotIn('OTHER-TASK-PRIVATE', r.encode(loaded).decode())

    def test_corrupted_journal_and_truncated_tools_are_limitations(self):
        self.managed()
        (self.project / 'attempt-1/tool-events.jsonl').write_text('{"event":"tool_start"}')
        journal = self.project / 'failures.jsonl'
        journal.write_text('broken')
        pack = self.prepare(execution_state=str(self.execution), failure_journal=str(journal))
        report = self.report(self.analyze(pack))
        self.assertTrue({'tools_invalid', 'journal_invalid'} <= {row['code'] for row in report['limitations']})

    def test_nonfinite_negative_and_boolean_metrics_are_not_measurements(self):
        self.managed()
        path = self.project / 'attempt-1/metrics.json'
        for field, value in [('duration_seconds', -1), ('input_tokens', True), ('duration_seconds', float('inf'))]:
            metric = dict(schema_version=1, duration_seconds=1, input_tokens=1,
                correlation=dict(task_id='QA-1', trace_id=self.state['trace_id'], request_id='author-1',
                    attempt_id='attempt-1', step_id='author'))
            metric[field] = value
            path.write_text(json.dumps(metric))
            pack = self.prepare(execution_state=str(self.execution))
            self.assertTrue(any(row['code'] == 'source_invalid' for row in pack['limitations']))

    def test_symlink_sources_and_output_directories_are_rejected(self):
        target = self.project / 'other.json'
        self.result.rename(target)
        self.result.symlink_to(target)
        pack = self.prepare()
        self.assertTrue(any(row['code'] == 'source_unavailable' for row in pack['limitations']))
        directory = Path(pack['pack_path']).parent / 'reports'
        outside = self.project / 'outside'
        outside.mkdir()
        directory.symlink_to(outside, target_is_directory=True)
        with self.assertRaises(APIError):
            self.analyze(pack)
        self.assertEqual([], list(outside.iterdir()))


class ReflectionPackagingTests(unittest.TestCase):
    def test_archive_requires_reflection_resources_and_runs_full_cli_round_trip(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary).resolve()
            archive = build_package(ROOT, base / 'release', '2026-12-09')
            package = base / 'qa-agent'
            with zipfile.ZipFile(archive) as source:
                source.extractall(base)
            project = base / 'product'
            project.mkdir()
            initialized = subprocess.run([sys.executable, '-B', str(package / 'scripts/qa_project.py'),
                'init', '--project-root', str(project)], cwd=base, capture_output=True, text=True, timeout=20)
            self.assertEqual(0, initialized.returncode, initialized.stdout + initialized.stderr)
            criteria = project / 'criteria.json'
            criteria.write_bytes(r.encode(dict(schema_version=1, criteria=[dict(criterion_id='C-1',
                description='API отвечает', source='requirements.md', required=True)])))
            def cli(*args):
                result = subprocess.run([sys.executable, '-I', '-B', str(package / 'scripts/qa.py'),
                    '--project-root', str(project), *args], cwd=base, capture_output=True, text=True, timeout=20)
                self.assertEqual(0, result.returncode, result.stdout + result.stderr)
                return json.loads(result.stdout)['result']
            cli('task', 'open', '--task-id', 'QA-1', '--title', 'Fixture', '--criteria', str(criteria), '--command-id', 'open')
            pack = cli('reflection', 'prepare', '--task-id', 'QA-1')
            report = cli('reflection', 'analyze', '--pack', pack['pack_path'])
            self.assertTrue(cli('reflection', 'check', '--pack', pack['pack_path'],
                '--report', report['report_path'])['structurally_valid'])
            self.assertEqual([], cli('lesson', 'list')['lessons'])
            invalid = subprocess.run([sys.executable, '-I', '-B', str(package / 'scripts/qa.py'),
                '--project-root', str(project), 'reflection', 'analyze'], cwd=base,
                capture_output=True, text=True, timeout=20)
            self.assertEqual(2, invalid.returncode)
            self.assertEqual('invalid_arguments', json.loads(invalid.stdout)['code'])
            for missing, message in (('qa_agent/reflection.py', 'missing reflection resources'),
                                     ('qa_agent/lessons.py', 'missing experiment/lesson resources')):
                with self.subTest(missing=missing):
                    broken = base / ('missing-' + Path(missing).stem + '.zip')
                    with zipfile.ZipFile(archive) as source, zipfile.ZipFile(broken, 'w') as target:
                        for item in source.infolist():
                            if item.filename == 'qa-agent/' + missing:
                                continue
                            data = source.read(item)
                            if item.filename == 'qa-agent/PACKAGE_MANIFEST.json':
                                manifest = json.loads(data)
                                manifest['files'] = [row for row in manifest['files'] if row['path'] != missing]
                                data = r.encode(manifest)
                            target.writestr(item, data)
                    with self.assertRaisesRegex(ValueError, message):
                        verify_archive(broken)


if __name__ == '__main__':
    unittest.main()
