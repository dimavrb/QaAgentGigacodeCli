"""Synthetic retest contract and API gates; no model or deployed product evidence."""
import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'scripts')]
import context_builder
from defect_retest import check_result, load_assignment
from qa_agent import APIError, TaskAPI
from qa_contract import validate_message
from qa_project import initialize
import task_exchange as exchange
from self_review_fixtures import review_for


class DefectRetestTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.project = Path(self.temporary.name).resolve() / 'project'
        self.project.mkdir()
        initialize(self.project)
        self.base = self.project / 'qa/retest'
        self.base.mkdir(parents=True)
        self.scope_path = self.base / 'scope.json'
        self.defect = self.base / 'original-defect.md'
        self.deployment = self.base / 'deployment.json'
        self.proofs = [self.base / ('observation-' + cid + '.json') for cid in ('ORIGINAL-1', 'REGRESSION-1')]
        self.defect.write_text('Synthetic defect: required HTTP 201; observed HTTP 500', encoding='utf-8')
        self.deployment.write_text(json.dumps(dict(measurement_kind='fixture', build='fixed-build', environment='qa')))
        for path in self.proofs:
            path.write_text(json.dumps(dict(measurement_kind='fixture', status=201, trigger=True)))
        self.scope = dict(schema_version=1, task_id='QA-RETEST', defect_id='BUG-FIXTURE',
            defect_artifact=str(self.defect), target_environment_id='qa', target_product_version='fixed-build',
            deployment_evidence=[str(self.deployment)], original_scenario_ids=['ORIGINAL-1'],
            regression_scenario_ids=['REGRESSION-1'])
        self.save_scope()
        self.report_path = self.base / 'result.json'
        self.message = dict(task_id='QA-RETEST', request_id='retest-1', agent='qa-feature-tester',
            event='feature_test_complete', summary='Synthetic fix verified in assigned scope',
            artifacts=[str(p) for p in (self.scope_path, self.defect, self.deployment, *self.proofs)],
            blockers=[], self_review=review_for(), payload=dict(
                scenario_results=[dict(scenario_id=cid, environment_id='qa', product_version='fixed-build',
                    expected_source=str(self.defect), expected_result='HTTP 201', actual_result='HTTP 201',
                    status='passed', steps=['Synthetic assigned request'], evidence=[str(proof)])
                    for cid, proof in zip(('ORIGINAL-1', 'REGRESSION-1'), self.proofs)],
                uncovered_scenarios=[], defects=[], retest=dict(defect_id='BUG-FIXTURE',
                    assignment_sha256=hashlib.sha256(self.scope_path.read_bytes()).hexdigest(),
                    outcome='fix_verified', same_failure_scenario_ids=[],
                    preconditions={'ORIGINAL-1': dict(status='confirmed', evidence=[str(self.proofs[0])])},
                    limitations=[])))
        self.api = TaskAPI(self.project)
        self.state = self.project / '.qa-agent-state/tasks/QA-RETEST/task.json'

    def save_scope(self):
        self.scope_path.write_text(json.dumps(self.scope, ensure_ascii=False), encoding='utf-8')

    def check(self):
        self.assertEqual([], validate_message(self.message, 'QA-RETEST', 'retest-1', 'qa-feature-tester',
                                              ['ORIGINAL-1', 'REGRESSION-1']))
        return check_result(self.message, self.base, self.scope_path,
                            scenario_ids=['ORIGINAL-1', 'REGRESSION-1'], report_path=self.report_path)

    @property
    def revision(self):
        return exchange.read_state(self.state)['revision']

    def opening(self, with_review=True):
        criterion = dict(criterion_id='C-RETEST', description='Retest classified with complete current evidence',
                         source=str(self.defect), required=True)
        if with_review:
            criterion['required_reviews'] = [dict(agent='qa-result-reviewer', scope='defect_retest')]
        return self.api.execute('task open', dict(task_id='QA-RETEST', title='Synthetic retest',
            criteria=dict(schema_version=1, criteria=[criterion])), command_id='open')

    def preparing(self, **updates):
        assignment = dict(task_id='QA-RETEST', request_id='retest-1', agent='qa-feature-tester',
            workflow='defect_retest', retest_assignment=str(self.scope_path),
            goal='Retest the assigned defect after deployment', stage='defect_retest',
            stop_condition='Unknown target or original conditions', expected_artifact='Bound execution report',
            acceptance_criteria=['Current target and original conditions proved', 'All assigned checks classified'],
            criterion_ids=['C-RETEST'], scenario_ids=['ORIGINAL-1', 'REGRESSION-1'],
            result_path=str(self.report_path), **updates)
        return self.api.execute('assignment prepare', dict(task_id='QA-RETEST', assignment=assignment),
                                command_id='prepare', expected_revision=self.revision)

    def submit(self):
        self.report_path.write_text(json.dumps(self.message, ensure_ascii=False), encoding='utf-8')
        return self.api.execute('result submit', dict(task_id='QA-RETEST', request_id='retest-1'),
                               command_id='submit', expected_revision=self.revision)

    def test_complete_current_observations_validate_fix(self):
        self.assertIn(str(self.scope_path), self.check())

    def test_same_original_failure_and_new_regression_have_different_outcomes(self):
        self.message['payload']['scenario_results'][0].update(status='failed', actual_result='HTTP 500')
        self.message['payload']['retest'].update(outcome='defect_reproduced', same_failure_scenario_ids=['ORIGINAL-1'])
        self.check()
        self.message['payload']['scenario_results'][0].update(status='passed', actual_result='HTTP 201')
        self.message['payload']['scenario_results'][1].update(status='failed', actual_result='New regression')
        self.message['payload']['retest'].update(outcome='regression_detected', same_failure_scenario_ids=[])
        self.check()

    def test_different_failure_cannot_be_called_original_defect(self):
        self.message['payload']['scenario_results'][0].update(status='failed', actual_result='Unrelated failure')
        self.message['payload']['retest']['outcome'] = 'defect_reproduced'
        with self.assertRaisesRegex(ValueError, 'outcome must be inconclusive'):
            self.check()
        self.message['payload']['retest'].update(outcome='inconclusive', limitations=['Relation to original failure unknown'])
        self.check()

    def test_unknown_conditions_and_wrong_build_never_verify_fix(self):
        for mutation in ('condition', 'version', 'environment'):
            with self.subTest(mutation=mutation):
                saved = copy.deepcopy(self.message)
                if mutation == 'condition':
                    self.message['payload']['retest']['preconditions']['ORIGINAL-1']['status'] = 'unknown'
                else:
                    key = 'product_version' if mutation == 'version' else 'environment_id'
                    self.message['payload']['scenario_results'][0][key] = 'different'
                with self.assertRaisesRegex(ValueError, 'outcome must be inconclusive'):
                    self.check()
                self.message['payload']['retest'].update(outcome='inconclusive', limitations=['Target or condition unverified'])
                self.check()
                self.message = saved

    def test_historical_and_self_referential_proof_cannot_replace_current_observation(self):
        for proof in (self.defect, self.scope_path, self.deployment, self.report_path):
            with self.subTest(proof=proof.name):
                if proof == self.report_path:
                    proof.write_text('Synthetic result cannot prove its own execution')
                    self.message['artifacts'].append(str(proof))
                self.message['payload']['scenario_results'][0]['evidence'] = [str(proof)]
                self.message['payload']['retest']['preconditions']['ORIGINAL-1']['evidence'] = [str(proof)]
                with self.assertRaisesRegex(ValueError, 'historical/context evidence'):
                    self.check()

    def test_partial_execution_is_inconclusive_and_cannot_omit_scenario(self):
        self.message['payload']['scenario_results'][1].update(status='not_run', steps=[], evidence=[])
        self.message['payload']['uncovered_scenarios'] = ['REGRESSION-1']
        with self.assertRaisesRegex(ValueError, 'outcome must be inconclusive'):
            self.check()
        self.message['payload']['retest'].update(outcome='inconclusive', limitations=['Regression not executed'])
        self.check()
        self.message['payload']['scenario_results'].pop()
        with self.assertRaisesRegex(ValueError, 'complete scope'):
            check_result(self.message, self.base, self.scope_path)

    def test_scope_identity_hash_and_regression_omission_are_required(self):
        self.message['payload']['retest']['assignment_sha256'] = '0' * 64
        with self.assertRaisesRegex(ValueError, 'hash differs'):
            self.check()
        self.scope['regression_scenario_ids'] = []
        self.save_scope()
        with self.assertRaisesRegex(ValueError, 'regression_omission_reason'):
            load_assignment(self.scope_path)
        self.scope['regression_omission_reason'] = 'Explicitly limited synthetic scenario'
        self.save_scope()
        load_assignment(self.scope_path)

    def test_scope_rejects_mutable_state_and_aliased_primary_proof(self):
        self.scope['deployment_evidence'] = [str(self.defect)]
        self.save_scope()
        with self.assertRaisesRegex(ValueError, 'separate primary evidence'):
            load_assignment(self.scope_path)
        self.scope['deployment_evidence'] = [str(self.project / '.qa-agent-state/task.json')]
        self.save_scope()
        with self.assertRaisesRegex(ValueError, 'mutable state'):
            load_assignment(self.scope_path)

    def test_unknown_target_is_rejected_before_assignment(self):
        self.scope['target_product_version'] = 'unknown'
        self.save_scope()
        with self.assertRaisesRegex(ValueError, 'target identity must be confirmed'):
            load_assignment(self.scope_path)

    def test_cli_requires_scope_and_runs_full_retest_validation(self):
        self.report_path.write_text(json.dumps(self.message))
        command = [sys.executable, str(ROOT / 'scripts/validate_qa_result.py'), '--input', str(self.report_path),
            '--task-id', 'QA-RETEST', '--request-id', 'retest-1', '--agent', 'qa-feature-tester',
            '--scenario-id', 'ORIGINAL-1', '--scenario-id', 'REGRESSION-1']
        denied = subprocess.run(command, capture_output=True, text=True, timeout=20)
        self.assertEqual(2, denied.returncode)
        self.assertIn('--retest-assignment', denied.stdout + denied.stderr)
        allowed = subprocess.run(command + ['--retest-assignment', str(self.scope_path)],
                                 capture_output=True, text=True, timeout=20)
        self.assertEqual(0, allowed.returncode, allowed.stdout + allowed.stderr)

    def test_api_freezes_scope_and_cannot_disable_retest_validation(self):
        self.opening()
        self.preparing(retest_checks_required=False)
        row = exchange.read_state(self.state)['requests']['retest-1']
        self.assertTrue(row['assignment']['retest_checks_required'])
        self.assertTrue({str(self.scope_path), str(self.defect), str(self.deployment)} <= set(row['input_hashes']))
        before = self.state.read_bytes()
        self.message['payload']['scenario_results'][0]['product_version'] = 'old-build'
        with self.assertRaises(APIError):
            self.submit()
        self.assertEqual(before, self.state.read_bytes())

    def test_assignment_without_independent_retest_review_is_rejected_atomically(self):
        self.opening(with_review=False)
        before = self.state.read_bytes()
        with self.assertRaisesRegex(APIError, 'independent defect_retest review'):
            self.preparing()
        self.assertEqual(before, self.state.read_bytes())

    def test_optional_review_criterion_cannot_replace_required_retest_review(self):
        self.opening()
        definition = copy.deepcopy(exchange.read_state(self.state)['criteria']['C-RETEST']['definition'])
        definition['required'] = False
        exchange.set_criteria(self.state, dict(schema_version=1, criteria=[definition]), self.revision)
        with self.assertRaisesRegex(APIError, 'independent defect_retest review'):
            self.preparing()

    def test_not_applicable_assessment_cannot_bypass_retest_review(self):
        self.opening()
        self.preparing()
        self.submit()
        exchange.review_result(self.state, 'retest-1', 'Synthetic report accepted', True, self.revision)
        exchange.assess_criteria(self.state, dict(assessments=[dict(criterion_id='C-RETEST',
            status='not_applicable', decision='Attempted review bypass', request_ids=['retest-1'],
            evidence=[str(self.proofs[0])])]), self.revision)
        with self.assertRaisesRegex(ValueError, 'verified independently reviewed criterion'):
            exchange.finish_task(self.state, 'passed', 'Cannot bypass required review', self.revision)

    def test_reproduced_defect_cannot_finish_as_passed(self):
        self.opening()
        self.preparing()
        self.message['payload']['scenario_results'][0].update(status='failed', actual_result='Same synthetic HTTP 500')
        self.message['payload']['retest'].update(outcome='defect_reproduced', same_failure_scenario_ids=['ORIGINAL-1'])
        self.submit()
        exchange.review_result(self.state, 'retest-1', 'Synthetic report accepted', True, self.revision)
        with self.assertRaisesRegex(ValueError, 'cannot finish as passed'):
            exchange.finish_task(self.state, 'passed', 'Cannot label reproduced defect passed', self.revision)

    def test_inconclusive_cannot_complete_or_be_handed_off_as_ready(self):
        self.opening()
        self.preparing()
        self.message['payload']['retest']['preconditions']['ORIGINAL-1']['status'] = 'unknown'
        self.message['payload']['retest'].update(outcome='inconclusive', limitations=['Original condition unknown'])
        self.submit()
        exchange.review_result(self.state, 'retest-1', 'Record limitations', True, self.revision)
        result = exchange.read_state(self.state)['requests']['retest-1']['result']
        self.assertFalse(result['readiness']['complete'])
        self.assertEqual([], result['readiness']['ready_scenario_ids'])
        with self.assertRaisesRegex(ValueError, 'Retest scope has unresolved'):
            exchange.finish_task(self.state, 'passed', 'Not a verified fix', self.revision)

    def test_author_and_reviewer_receive_retest_protocol(self):
        for assignment in (dict(agent='qa-feature-tester', workflow='defect_retest'),
                           dict(agent='qa-result-reviewer', review_target=dict(scope='defect_retest'))):
            with self.subTest(agent=assignment['agent']):
                spec = context_builder.profile(assignment, {})
                self.assertEqual({'kind': 'full'}, spec['documents']['docs/DEFECT_RETEST.md'])

    def test_frozen_scope_can_be_reused_by_a_distinct_retry_request(self):
        self.message['request_id'] = 'retest-1.retry-2'
        self.assertEqual([], validate_message(self.message, 'QA-RETEST', 'retest-1.retry-2', 'qa-feature-tester',
                                              ['ORIGINAL-1', 'REGRESSION-1']))
        check_result(self.message, self.base, self.scope_path, report_path=self.report_path)

    def test_precondition_proof_must_belong_to_the_original_scenario(self):
        self.message['payload']['retest']['preconditions']['ORIGINAL-1']['evidence'] = [str(self.proofs[1])]
        with self.assertRaisesRegex(ValueError, 'preconditions need current scenario evidence'):
            self.check()

    def test_full_api_route_finishes_only_after_bound_independent_review(self):
        self.opening()
        self.preparing()
        row = exchange.read_state(self.state)['requests']['retest-1']
        exchange.start_request(self.state, 'retest-1', 'synthetic-author', row['delivery_id'], self.revision)
        self.submit()
        exchange.review_result(self.state, 'retest-1', 'Primary synthetic materials checked', True, self.revision)
        assessment = dict(criterion_id='C-RETEST', status='verified', decision='Synthetic retest complete',
                          request_ids=['retest-1'], evidence=[str(self.proofs[0])])
        with self.assertRaises(ValueError):
            exchange.assess_criteria(self.state, dict(assessments=[assessment]), self.revision)
        target = exchange.read_state(self.state)['requests']['retest-1']['result']
        review_path = self.base / 'review.json'
        review_assignment = dict(task_id='QA-RETEST', request_id='review-1', agent='qa-result-reviewer',
            stage='review', goal='Review synthetic retest evidence', stop_condition='Unknown proof',
            expected_artifact='Bound review', acceptance_criteria=['Check exact retest revision'],
            criterion_ids=['C-RETEST'], review_criteria_ids=['C-RETEST'], result_path=str(review_path),
            inputs=list(target['artifact_hashes']), review_target=dict(request_id='retest-1',
                result_path=target['path'], artifact_hashes=target['artifact_hashes'], scope='defect_retest'))
        exchange.assign(self.state, review_assignment, self.base, self.revision)
        handoff = exchange.prepare_handoff(self.state, 'review-1', self.revision)['result']
        exchange.start_request(self.state, 'review-1', 'synthetic-reviewer', handoff['delivery_id'], self.revision)
        review = dict(task_id='QA-RETEST', request_id='review-1', agent='qa-result-reviewer', event='review_passed',
            summary='Synthetic bound review', artifacts=[], blockers=[], self_review=review_for(), payload=dict(
                target_request_id='retest-1', target_sha256=target['artifact_hashes'][target['path']],
                reviewed_revision='synthetic-revision', review_scope='defect_retest',
                checks=[dict(criterion_id='C-RETEST', status='passed', note='Synthetic scope and evidence checked',
                             evidence=[target['path']])], findings=[], limitations=[]))
        review_path.write_text(json.dumps(review), encoding='utf-8')
        exchange.submit_result(self.state, 'review-1', self.revision)
        exchange.review_result(self.state, 'review-1', 'Synthetic review accepted', True, self.revision)
        assessment['request_ids'].append('review-1')
        exchange.assess_criteria(self.state, dict(assessments=[assessment]), self.revision)
        self.api.execute('task complete', dict(task_id='QA-RETEST', outcome='passed', decision='Retest scope verified'),
                         command_id='finish', expected_revision=self.revision)
        self.assertEqual('completed', exchange.read_state(self.state)['execution_status'])


if __name__ == '__main__':
    unittest.main()
