"""Experiment/lesson contracts. Emulated live metadata is not a live model measurement."""
import copy
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'scripts'), str(ROOT / 'tests')]
from qa_agent import TaskAPI, APIError
from qa_agent import experiments as e, lessons as l, reflection as r
from qa_project import initialize
from benchmark_fixtures import create_reasoning_cli, run_fixture_benchmark
from benchmark_grading import make_pack, accept_review


class LearningTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.project = Path(self.temporary.name).resolve() / 'product with пробелами'
        self.project.mkdir()
        initialize(self.project)
        self.api = TaskAPI(self.project)
        self.api.execute('task open', dict(task_id='T', title='Источник гипотезы', criteria=dict(schema_version=1,
            criteria=[dict(criterion_id='C', description='Проверить ожидание', source='requirements.md', required=True)])), command_id='open')
        origin = self.api.execute('reflection prepare', dict(task_id='T'))['result']
        assessment = self.project / 'assessment.json'
        self.save(assessment, dict(schema_version=1, snapshot_id=origin['snapshot_id'],
            author=dict(kind='model', name='contract-author'), findings=[dict(finding_id='A',
                observation='Есть риск неполного ожидания.', evidence=[r.evidence('registry', '/title')],
                cause=dict(status='suspected', description='Возможно, не проверены границы.'),
                proposed_change='Проверить границы перед выводом.', verification='Сравнить на новых задачах.')]))
        report = self.api.execute('reflection analyze', dict(pack=origin['pack_path'], assessment=str(assessment)))['result']
        self.rule = self.project / 'candidate.md'
        self.rule.write_text('Проверяй границы ожидания перед выводом. Полномочия назначения сохраняются.\n')
        self.suite = self.project / 'suite.json'
        cases = []
        for cid in ('h1', 'h2', 'counter', 'control'):
            (self.project / (cid + '.md')).write_text('Учебное независимое задание ' + cid)
            cases.append(dict(case_id=cid, agent='qa-stub-builder' if cid == 'control' else 'qa-analyst',
                prompt_file=cid + '.md', checks=[dict(check_id='correct', expectation='Вывод следует из задания.')]))
        self.save(self.suite, dict(schema_version=1, cases=cases))
        self.cli = create_reasoning_cli(self.project / 'fixture-cli')
        self.conditions = dict(agent_version=(ROOT / 'VERSION').read_text().strip(), backend='gigacode',
            cli_version='fixture-cli-1', cli_executable_sha256=e.fingerprint(self.cli), model='contract-fixture')
        self.context = dict(self.conditions, task_kind='reasoning_contract')
        self.proposal = dict(pack=origin['pack_path'], report=report['report_path'], finding_id='A', rule=str(self.rule),
            suite=str(self.suite), role='qa-analyst', repeats=2, conditions=self.conditions,
            applicability=dict(when='Разбор ожиданий в задании.', unless='Неизвестны исходные требования.',
                               context=dict(task_kind='reasoning_contract')),
            objective=dict(metric='quality', min_gain=1), heldout_case_ids=['h1', 'h2'],
            counterexample_case_ids=['counter'], control_case_ids=['control'])
        self.prepared = self.api.execute('experiment prepare', dict(proposal=self.proposal))['result']
        self.plan = Path(self.prepared['plan_path'])
        self.calibration = self.project / 'calibration.json'
        self.save(self.calibration, {'fixture': 'contract adapter; not model evidence'})

    def save(self, path, value):
        Path(path).write_bytes(r.encode(value))

    def contract_sources(self, kind='live', metric='quality', unknown=False, regress=False):
        """Normalized adapter fixtures; only the real fixture test calls the benchmark gate."""
        plan, suite = e.verify(self.plan)
        runs = []
        hashes = {}
        root = self.plan.parent
        for arm in ('baseline', 'candidate'):
            run = dict(self.conditions, schema_version=1, suite_sha256=plan['proposal']['suite_sha256'], repeats=2,
                model_requested=self.conditions['model'], measurement_kind=kind, **plan['proposal']['configuration'],
                experiment=dict(experiment_id=plan['experiment_id'], plan_sha256=e.fingerprint(self.plan),
                                arm=arm, started_at=plan['registered_at']))
            records = {}
            path = root / (arm + '-contract.json')
            self.save(path, run)
            hashes[str(path)] = e.fingerprint(path)
            for trial in (1, 2):
                for case in suite['cases']:
                    cid = case['case_id']
                    target = cid in ('h1', 'h2')
                    status = 'fail' if metric == 'quality' and arm == 'baseline' and target else 'pass'
                    if regress and arm == 'candidate' and cid == 'counter':
                        status = 'fail'
                    snapshots = {'base.md': 'Неизменяемый норматив.'}
                    if arm == 'candidate' and cid != 'control':
                        snapshots[e.RULE_KEY] = (root / 'rule.md').read_text()
                    body = '\n\n'.join(f'Источник инструкций: {name}\n{text}' for name, text in snapshots.items())
                    records[trial, cid] = dict(review=dict(model=self.conditions['model']), snapshots=snapshots,
                        system=body + '\n\nОдинаковое ограничение.', row=dict(seconds=5 if arm == 'baseline' else 2,
                            input_tokens=None if unknown and arm == 'candidate' else 20 if arm == 'baseline' else 10,
                            checks=[dict(check_id='correct', status=status)]))
            runs.append((root / arm, run, suite, records))
        result = dict(baseline=dict(quality_passed=metric != 'quality', measurement_kind=kind),
            candidate=dict(quality_passed=not regress, measurement_kind=kind),
            comparison=dict(verdict='candidate_higher' if metric == 'quality' else 'no_detected_difference'),
            calibration=dict(threshold_passes=0), source_hashes=hashes)
        return result, runs

    def normalized(self, **options):
        result, runs = self.contract_sources(**options)
        stack = __import__('contextlib').ExitStack()
        stack.enter_context(patch('benchmark_summary.build_summary', return_value=result))
        stack.enter_context(patch('compare_profile_skills.load_run', side_effect=lambda path: runs[0 if Path(path).name == 'baseline' else 1]))
        return stack

    def evaluation(self):
        return self.api.execute('experiment evaluate', dict(plan=str(self.plan), calibration=str(self.calibration), session_id='session'))['result']

    def review(self, evaluation, decision='accept'):
        report = e.read(evaluation['evaluation_path'])
        primary = next(iter(report['source_hashes'].items()))
        value = dict(schema_version=1, experiment_id=self.prepared['experiment_id'],
            evaluation_sha256=e.fingerprint(Path(evaluation['evaluation_path'])), rule_sha256=e.fingerprint(self.plan.parent / 'rule.md'),
            reviewer='independent-contract-reviewer', decision=decision, reason='Условия и первичные материалы проверены.',
            checks=[dict(id=name, status='passed', evidence=[dict(path=primary[0], sha256=primary[1])]) for name in sorted(l.REVIEW_CHECKS)])
        path = self.project / 'independent-review.json'
        self.save(path, value)
        return path

    def propose(self):
        return self.api.execute('lesson propose', dict(plan=str(self.plan)))['result']

    def decide(self, lesson, evaluation, review, command='decide', revision=1):
        return self.api.execute('lesson decide', dict(lesson_id=lesson['lesson_id'],
            evaluation=evaluation['evaluation_path'], review=str(review)), command_id=command, expected_revision=revision)['result']

    def test_registration_replay_partitions_and_frozen_hypothesis(self):
        self.assertEqual(self.prepared, self.api.execute('experiment prepare', dict(proposal=self.proposal))['result'])
        for change in (lambda p: p.update(repeats=1), lambda p: p.update(heldout_case_ids=['h1']),
                       lambda p: p['objective'].update(min_gain=True), lambda p: p['conditions'].update(model=None),
                       lambda p: p['conditions'].update(model='unknown')):
            proposal = copy.deepcopy(self.proposal)
            change(proposal)
            with self.subTest(proposal=proposal), self.assertRaises(APIError):
                self.api.execute('experiment prepare', dict(proposal=proposal))
        (self.plan.parent / 'rule.md').write_text('Changed')
        with self.assertRaisesRegex(APIError, 'changed'):
            self.propose()

    def test_real_fixture_capture_and_calibrated_comparison_never_verify_a_lesson(self):
        from benchmark_summary import calibration
        def grade(pack, trial, name, baseline=False):
            value = e.read(pack / f'trial-{trial}/review-template.json')
            value.update(reviewer='fixture-' + name, grading_manifest_sha256=e.fingerprint(pack / 'manifest.json'))
            for case in value['cases']:
                response = (pack / f'trial-{trial}' / case['case_id'] / 'response.md').read_text()
                for check in case['checks']:
                    check.update(status='fail' if baseline and case['case_id'] in ('h1', 'h2') else 'pass',
                                 evidence=response, note='Учебная разметка для проверки протокола.')
            path = pack / f'trial-{trial}/review-{name}.json'
            self.save(path, value)
            return path
        for arm in ('baseline', 'candidate'):
            run = run_fixture_benchmark(self.plan.parent / arm, cli=str(self.cli), model=self.conditions['model'],
                repeats=2, suite_path=self.plan.parent / 'suite/suite.json', experiment_plan=self.plan, experiment_arm=arm)
            self.assertEqual('captured', run['status'])
            pack = self.project / ('grading-' + arm)
            make_pack(self.plan.parent / arm, pack)
            for trial in (1, 2):
                accept_review(self.plan.parent / arm, pack, grade(pack, trial, 'accepted', arm == 'baseline'), 'session')
        pack = self.project / 'grading-baseline'
        self.save(self.calibration, dict(schema_version=1, pack_path=str(pack), evaluations=[
            dict(evaluation_id=name, review_paths=[str(grade(pack, trial, name)) for trial in (1, 2)]) for name in ('one', 'two')]))
        calibration(e.read(self.calibration))
        evaluation = self.evaluation()
        self.assertEqual('fixture_only', evaluation['status'])
        self.assertFalse(evaluation['eligible_for_review'])
        lesson = self.propose()
        with self.assertRaisesRegex(APIError, 'cannot verify'):
            self.decide(lesson, evaluation, self.review(evaluation))

    def test_only_the_preregistered_variant_runtime_and_instruction_may_differ(self):
        summary, runs = self.contract_sources()
        with patch('benchmark_summary.build_summary', return_value=summary), patch('compare_profile_skills.load_run', side_effect=lambda path: runs[0 if Path(path).name == 'baseline' else 1]):
            e.comparison_sources(self.plan, self.calibration, 'session')
            for mutate in (lambda run: run[1].update(backend='other'),
                           lambda run: run[1]['experiment'].update(plan_sha256='0' * 64),
                           lambda run: run[3][1, 'h1']['snapshots'].update(unapproved='Other change')):
                old = copy.deepcopy(runs[1])
                mutate(runs[1])
                with self.assertRaises(ValueError):
                    e.comparison_sources(self.plan, self.calibration, 'session')
                runs[1] = old

    def test_verification_requires_repeatable_gain_counterexamples_and_complete_cost(self):
        for options, status in [({}, 'eligible_for_review'), ({'regress': True}, 'rejected')]:
            with self.subTest(options=options), self.normalized(**options):
                result = self.evaluation()
                self.assertEqual(status, result['status'])
                self.api.execute('experiment check', dict(plan=str(self.plan), report=result['evaluation_path']))
        summary, runs = self.contract_sources()
        for cid in ('h1', 'h2'):
            runs[0][3][2, cid]['row']['checks'][0]['status'] = 'pass'
        with patch('benchmark_summary.build_summary', return_value=summary), patch('compare_profile_skills.load_run', side_effect=lambda path: runs[0 if Path(path).name == 'baseline' else 1]):
            self.assertEqual('rejected', self.evaluation()['status'])
        summary, runs = self.contract_sources()
        summary['calibration']['threshold_passes'] = 100
        with patch('benchmark_summary.build_summary', return_value=summary), patch('compare_profile_skills.load_run', side_effect=lambda path: runs[0 if Path(path).name == 'baseline' else 1]):
            self.assertEqual('rejected', self.evaluation()['status'])
        packet = copy.deepcopy(self.proposal)
        packet['objective'] = dict(metric='input_tokens', min_gain=1)
        self.plan = Path(self.api.execute('experiment prepare', dict(proposal=packet))['result']['plan_path'])
        for unknown, expected in ((False, 'eligible_for_review'), (True, 'inconclusive')):
            with self.subTest(unknown=unknown), self.normalized(metric='input_tokens', unknown=unknown):
                self.assertEqual(expected, self.evaluation()['status'])

    def test_lesson_decision_history_replay_conflict_context_and_retirement(self):
        with self.normalized():
            evaluation = self.evaluation()
            lesson = self.propose()
            review = self.review(evaluation)
            verified = self.decide(lesson, evaluation, review)
            self.assertEqual('verified', verified['recorded_status'])
            self.assertEqual(verified, self.decide(lesson, evaluation, review, revision=2))
            with self.assertRaises(APIError) as caught:
                self.decide(lesson, evaluation, review, command='another', revision=1)
            self.assertEqual('revision_conflict', caught.exception.code)
            found = self.api.execute('lesson find', dict(role='qa-analyst', context=self.context))['result']
            self.assertEqual(1, found['total_matches'])
            self.assertFalse(found['automatic_application'])
            for ctx in ({}, self.conditions, dict(self.context, agent_version='future')):
                self.assertEqual(0, self.api.execute('lesson find', dict(role='qa-analyst', context=ctx))['result']['total_matches'])
            observation = self.project / 'new-observation.json'
            self.save(observation, {'outcome': 'Contract failure observation'})
            notice = dict(reason='Новый контрпример требует переоценки.', evidence=[dict(path=str(observation), sha256=e.fingerprint(observation))])
            stale = self.api.execute('lesson retire', dict(lesson_id=lesson['lesson_id'], notice=notice), command_id='retire', expected_revision=2)['result']
            self.assertEqual('stale', stale['recorded_status'])
            self.assertEqual(0, self.api.execute('lesson find', dict(role='qa-analyst', context=self.context))['result']['total_matches'])
            self.assertEqual(['candidate', 'verified', 'stale'], [v['status'] for v in l.load(self.project, lesson['lesson_id'])['events']])

    def test_self_review_limited_review_and_unbound_evidence_cannot_promote(self):
        with self.normalized():
            evaluation = self.evaluation()
            lesson = self.propose()
            path = self.review(evaluation)
            original = e.read(path)
            for mutate in (lambda v: v.update(reviewer='contract-author'),
                           lambda v: v.update(reviewer=' CONTRACT-AUTHOR '),
                           lambda v: v['checks'][0].update(status='limited'),
                           lambda v: v.update(evaluation_sha256='0' * 64),
                           lambda v: v['checks'][0]['evidence'][0].update(sha256='0' * 64)):
                value = copy.deepcopy(original)
                mutate(value)
                self.save(path, value)
                with self.subTest(value=value), self.assertRaises(APIError):
                    self.decide(lesson, evaluation, path)
            self.assertEqual('candidate', l.summary(l.load(self.project, lesson['lesson_id']))['recorded_status'])

    def test_changed_evaluation_or_history_never_becomes_usable(self):
        with self.normalized():
            evaluation = self.evaluation()
            lesson = self.propose()
            self.decide(lesson, evaluation, self.review(evaluation))
            path = Path(evaluation['evaluation_path'])
            path.write_text('{}')
            result = self.api.execute('lesson find', dict(role='qa-analyst', context=self.context))['result']
            self.assertEqual(0, result['total_matches'])
            self.assertEqual(1, result['skipped']['evidence_unverifiable'])
            ledger = l.location(self.project, lesson['lesson_id'])
            value = e.read(ledger)
            value['events'][0]['reason'] = 'Tampered'
            self.save(ledger, value)
            with self.assertRaisesRegex(APIError, 'chain'):
                self.api.execute('lesson list', {})

    def test_atomic_failure_and_concurrent_replay_commit_one_decision(self):
        with self.normalized():
            evaluation = self.evaluation()
            lesson = self.propose()
            review = self.review(evaluation)
            original = r.legacy.files.atomic_bytes
            def unavailable(path, raw, **kwargs):
                if path.name == 'history.json':
                    raise OSError('Contract disk failure')
                return original(path, raw, **kwargs)
            with patch.object(r.legacy.files, 'atomic_bytes', side_effect=unavailable), self.assertRaises(APIError):
                self.decide(lesson, evaluation, review)
            self.assertEqual('candidate', l.summary(l.load(self.project, lesson['lesson_id']))['recorded_status'])
            with ThreadPoolExecutor(max_workers=2) as pool:
                replies = list(pool.map(lambda _: self.decide(lesson, evaluation, review), range(2)))
            self.assertEqual(replies[0], replies[1])
            self.assertEqual(2, len(l.load(self.project, lesson['lesson_id'])['events']))
            value = e.read(review)
            value['reason'] = 'Changed command arguments'
            self.save(review, value)
            with self.assertRaises(APIError) as caught:
                self.decide(lesson, evaluation, review)
            self.assertEqual('command_conflict', caught.exception.code)

    def test_rejection_and_replacement_preserve_previous_decisions(self):
        with self.normalized():
            old_eval = self.evaluation()
            old = self.propose()
            self.decide(old, old_eval, self.review(old_eval))
        self.rule.write_text('Уточнённая версия проверяемого правила.\n')
        prepared = self.api.execute('experiment prepare', dict(proposal=self.proposal))['result']
        self.plan = Path(prepared['plan_path'])
        self.prepared = prepared
        candidate = self.propose()
        proof = self.project / 'replacement-observation.json'
        self.save(proof, {'reason': 'A new scoped candidate replaces the previous rule'})
        notice = dict(reason='Правило заменено по новому эксперименту.', replacement_id=candidate['lesson_id'],
                      evidence=[dict(path=str(proof), sha256=e.fingerprint(proof))])
        with self.assertRaises(APIError):
            self.api.execute('lesson retire', dict(lesson_id=old['lesson_id'], notice=notice), command_id='replace', expected_revision=2)
        with self.normalized():
            evaluation = self.evaluation()
            self.decide(candidate, evaluation, self.review(evaluation))
            replaced = self.api.execute('lesson retire', dict(lesson_id=old['lesson_id'], notice=notice), command_id='replace', expected_revision=2)['result']
            self.assertEqual('replaced', replaced['recorded_status'])
            self.assertEqual('verified', l.summary(l.load(self.project, candidate['lesson_id']))['recorded_status'])
        self.rule.write_text('Ещё один кандидат для проверки отказа.\n')
        self.prepared = self.api.execute('experiment prepare', dict(proposal=self.proposal))['result']
        self.plan = Path(self.prepared['plan_path'])
        with self.normalized(kind='fixture'):
            evaluation = self.evaluation()
            candidate = self.propose()
            rejected = self.decide(candidate, evaluation, self.review(evaluation, decision='reject'))
            self.assertEqual('rejected', rejected['recorded_status'])

    def test_cli_local_registration_and_library_do_not_execute_a_model(self):
        proposal = self.project / 'proposal.json'
        self.save(proposal, self.proposal)
        for args in (['experiment', 'prepare', '--input', str(proposal)], ['lesson', 'propose', '--plan', str(self.plan)], ['lesson', 'list']):
            result = subprocess.run([sys.executable, '-I', '-B', str(ROOT / 'scripts/qa.py'), '--project-root', str(self.project), *args],
                cwd=self.project.parent, capture_output=True, text=True, timeout=20)
            self.assertEqual(0, result.returncode, result.stdout + result.stderr)
            self.assertFalse(json.loads(result.stdout)['production_ready'])


if __name__ == '__main__':
    unittest.main()
