"""Synthetic Jira delegation/confirmation contracts; no Jira or model calls."""
import copy
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'scripts'), str(ROOT / 'tests')]
import context_builder as cb
import execution_supervisor as supervisor
import jira_delegation as delegation
import jira_publication as publication
import task_exchange as exchange
from action_gateway import ActionGateway
from self_review_fixtures import review_for

spec = importlib.util.spec_from_file_location('delegation_jira_demo', ROOT / 'examples/jira-publication/build_demo.py')
demo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(demo)


def draft():
    evidence = dict(status='verified', observed_at='2020-01-01T00:00:00Z',
                    method='synthetic only', source='fixture input schema')
    def field(role, value):
        return dict(role=role, type='string', required=True, writable=True, auto=False,
                    allowed_values=[value], evidence=evidence)
    arguments = dict(project='FIXTURE', issue_type='Bug', summary='Synthetic filter resets',
                     description='Окружение: fixture\nШаги: выбрать фильтр\nФакт: сброшен\nОжидание: сохранён',
                     assignee='fixture-user', priority='Fixture Major')
    fields = {'/' + name: field(name if name != 'project' else 'project', value)
              for name, value in arguments.items()}
    schema = dict(schema_version=1, jira_base_url='https://jira.example.invalid', project_key='FIXTURE',
                  connector='fixture', verified_at='2020-01-01T00:00:00Z', expires_at='2100-01-01T00:00:00Z',
                  blockers=[], operations={'create': dict(tool='create_issue', fields=fields)},
                  internal_note='DO-NOT-RELAY-FULL-SCHEMA')
    plan = dict(schema_version=1, jira_base_url=schema['jira_base_url'], project_key='FIXTURE', connector='fixture',
                operation='create', tool='create_issue', arguments=arguments, triage={
        'severity': dict(choice='Fixture impact', source_ref='fixture:user-answer', impact='Selection lost',
                         field=None, value=None, no_field_reason='No separate severity field'),
        'priority': dict(choice='Fixture Major', source_ref='fixture:user-answer', field='/priority', value='Fixture Major'),
        'assignee': dict(choice='Synthetic user', source_ref='fixture:user-answer', mode='user',
                         field='/assignee', value='fixture-user', account_source_ref='fixture:assignable-user')})
    expected = dict(project_key='FIXTURE', **{key: value for key, value in arguments.items() if key != 'project'})
    return dict(schema=schema, plan=plan, expected_fields=expected, skill_files=delegation.bundle())


def message(task='QA-FIXTURE', request='jira-prepare', *, questions=False):
    payload = dict(jira_handoff=dict(schema_version=1,
                  status='needs_input' if questions else 'awaiting_confirmation'))
    if questions:
        payload['open_questions'] = [dict(question_id='severity', question='Какую критичность указать?', type='text'),
                                     dict(question_id='assignee', question='Кому назначить?', type='text')]
    else:
        payload['jira_handoff']['draft'] = draft()
    return dict(task_id=task, request_id=request, agent=delegation.ROLE, event='blocked',
                summary='Нужно решение пользователя', artifacts=[], blockers=['Публикация ещё не разрешена'],
                payload=payload, self_review=review_for(limited=True))


class DelegationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()

    def save(self, name, value):
        path = self.root / name
        exchange.atomic_write(path, value)
        return path

    def test_route_is_compact_and_does_not_read_workflow_or_source_text(self):
        source = self.root / 'input.md'
        source.write_text('PRIVATE SOURCE BODY')
        result = delegation.route(source, task_id='QA-1', request_id='prepare-1')
        self.assertEqual(delegation.ROLE, result['agent'])
        self.assertEqual('prepare', result['jira_phase'])
        self.assertEqual([str(source)], result['inputs'])
        self.assertNotIn('PRIVATE SOURCE BODY', json.dumps(result))
        self.assertLess(len(json.dumps(result)), 1000)
        self.assertLess(len((ROOT / delegation.ENTRY).read_text()), 2000)

    def test_bare_worker_receives_full_bundle_and_unrelated_role_does_not(self):
        for mode in ('compact', 'full'):
            profile = cb.profile(dict(agent=delegation.ROLE, jira_phase='prepare'), dict(context_mode=mode))
            self.assertTrue(set(delegation.INSTRUCTIONS) <= set(profile['documents']))
            step = dict(context_profile=profile,
                        instruction_hashes={name: exchange.fingerprint(ROOT / name) for name in profile['documents']},
                        context_builder_sha256=exchange.fingerprint(ROOT / 'scripts/context_builder.py'))
            snapshots = cb.snapshots(step)
            for name in delegation.INSTRUCTIONS:
                self.assertEqual((ROOT / name).read_text(), snapshots[name])
            step['instruction_hashes'][delegation.REFERENCES[-1]] = '0' * 64
            with self.assertRaisesRegex(ValueError, 'instructions changed'):
                cb.snapshots(step)
        self.assertFalse(set(delegation.INSTRUCTIONS) & set(cb.profile(dict(agent='qa-analyst'), {})['documents']))
        assembled = cb.assemble(dict(assignment=dict(agent=delegation.ROLE, inputs=[])), {})
        self.assertEqual(delegation.bundle(), assembled['jira_skill_files'])
        snapshot = self.root / 'skill-files.json'
        run = subprocess.run([sys.executable, str(ROOT / 'scripts/jira_delegation.py'), 'snapshot',
                              '--output', str(snapshot)], capture_output=True, text=True)
        self.assertEqual(0, run.returncode, run.stdout)
        self.assertEqual(delegation.bundle(), delegation.load(snapshot))
        self.assertEqual(str(snapshot), json.loads(run.stdout)['skill_files_path'])

    def test_relay_writes_questions_without_dumping_them_or_schema_to_parent(self):
        result_path = self.save('result.json', message(questions=True))
        questions_path = self.root / 'questions.json'
        run = subprocess.run([sys.executable, str(ROOT / 'scripts/jira_delegation.py'), 'relay',
                              '--result', str(result_path), '--questions-output', str(questions_path)],
                             capture_output=True, text=True)
        self.assertEqual(0, run.returncode, run.stdout)
        self.assertNotIn('Какую критичность', run.stdout)
        self.assertEqual(str(questions_path), json.loads(run.stdout)['questions_path'])
        packet = delegation.load(questions_path)
        self.assertEqual(['severity', 'assignee'], [q['question_id'] for q in packet['questions']])
        self.assertEqual(0o600, questions_path.stat().st_mode & 0o777)

    def test_ready_receipt_keeps_schema_and_arguments_in_review_artifact(self):
        report = message()
        path = self.save('draft.json', report)
        result = delegation.compact(report, path)
        self.assertNotIn('DO-NOT-RELAY', json.dumps(result))
        self.assertNotIn('arguments', result)
        packet = delegation.confirmation_packet(report)
        self.assertIn(report['payload']['jira_handoff']['draft']['expected_fields']['description'], packet['questions'][0]['context'])
        self.assertIn('create_issue', packet['questions'][0]['context'])
        changed = copy.deepcopy(report)
        changed['payload']['jira_handoff']['draft']['plan']['triage']['severity']['impact'] += ' changed'
        self.assertNotEqual(packet['revision'], delegation.confirmation_packet(changed)['revision'])

    def test_unresolved_triage_and_changed_bundle_are_not_publishable(self):
        report = message()
        value = report['payload']['jira_handoff']['draft']
        del value['plan']['triage']
        with self.assertRaisesRegex(ValueError, 'triage'):
            delegation.validate_relay(report)
        report = message()
        report['payload']['jira_handoff']['draft']['skill_files'][str(ROOT / delegation.ENTRY)] = '0' * 64
        with self.assertRaisesRegex(ValueError, 'bundle changed'):
            delegation.validate_relay(report)

    def test_prepare_cannot_carry_publish_scope_or_write_gateway(self):
        base = dict(task_id='QA-X', request_id='prepare', agent=delegation.ROLE, stage='prepare',
                    goal='Draft only', acceptance_criteria=['Draft'], expected_artifact='JSON',
                    stop_condition='Questions or draft', inputs=[], result_path=str(self.root / 'result.json'),
                    jira_phase='prepare')
        with self.assertRaisesRegex(ValueError, 'prepare cannot carry'):
            exchange.assignment_record(dict(base, jira_assignment=str(self.root / 'scope.json')), self.root)
        policy = dict(schema_version=1, server_command=['fixture'], tools={
            'create_issue': dict(effect='write', constraints={'/project': 'FIXTURE'}, allowed_arguments=['project'])})
        plan = dict(schema_version=1, task_id='QA-X', task_state=str(self.root / 'task.json'), workspace=str(self.root),
                    adapter=dict(kind='command', argv=['fixture']), steps=[dict(step_id='prepare', assignment=base,
                    gateway_policy=policy)])
        with self.assertRaisesRegex(ValueError, 'read-only'):
            supervisor.normalize_plan(plan, self.root)
        policy['tools']['create_issue']['effect'] = 'read'
        supervisor.normalize_plan(plan, self.root)


class RegistryConfirmationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root, self.client, _ = demo.build(Path(self.temporary.name) / 'demo')
        self.state_path = self.root / 'task.json'
        self.report = message()
        self.result = self.root / 'prepare.json'
        self.prepare = dict(task_id='QA-FIXTURE', request_id='jira-prepare', agent=delegation.ROLE,
            stage='prepare', goal='Draft and questions only', acceptance_criteria=['Draft is reviewable'],
            stop_condition='No publication', expected_artifact='QA JSON', inputs=[],
            result_path=str(self.result), jira_phase='prepare')
        exchange.assign(self.state_path, self.prepare, self.root, None)
        exchange.prepare_handoff(self.state_path, 'jira-prepare', None)
        exchange.atomic_write(self.result, self.report)
        exchange.submit_result(self.state_path, 'jira-prepare', None)
        exchange.review_result(self.state_path, 'jira-prepare', 'Synthetic preparation checked', True, None)
        self.packet = delegation.confirmation_packet(self.report)
        self.questions = self.root / 'confirmation.json'
        self.answers = self.root / 'answers.json'
        exchange.atomic_write(self.questions, self.packet)
        state = exchange.read_state(self.state_path)
        exchange.register_questions(self.state_path, self.questions, self.answers, state['revision'])
        self.scope = exchange.read_json(self.root / 'jira-assignment.json')
        arguments = self.report['payload']['jira_handoff']['draft']['plan']['arguments']
        policy = exchange.read_json(self.root / 'policy.json')
        policy['tools']['create_issue']['allowed_arguments'] = list(arguments)
        policy['tools']['create_issue']['constraints'] = {'/' + key: value for key, value in arguments.items()}
        exchange.atomic_write(self.root / 'delegated-policy.json', policy)
        self.scope['gateway'].update(policy_path=str(self.root / 'delegated-policy.json'),
                                     state_path=str(self.root / 'delegated-gateway.json'))
        self.publish = exchange.read_json(self.root / 'assignment.json')
        self.publish.update(jira_phase='publish', jira_prepare_request_id='jira-prepare',
                            questionnaire_ids=[self.packet['questionnaire_id']])
        self.publish['depends_on'].append('jira-prepare')
        self.publish['dependency_modes'] = {'jira-prepare': 'context'}

    def approve(self, option=delegation.PUBLISH, *, deferred=False):
        response = {key: self.packet[key] for key in ('schema_version', 'task_id', 'request_id', 'questionnaire_id', 'revision')}
        response['answers'] = [dict(question_id='jira-publish', status='deferred' if deferred else 'answered',
                                    selected_options=[] if deferred else [option], text='')]
        exchange.atomic_write(self.answers, response)
        exchange.notify_answers(self.state_path, self.packet, self.answers)
        exchange.apply_answers(self.state_path, self.packet['questionnaire_id'], 'Relayed explicit fixture answer',
                               exchange.read_state(self.state_path)['revision'])

    def test_registry_requires_applied_confirmation_before_scope(self):
        self.assertFalse(exchange.read_state(self.state_path)['requests']['jira-prepare']['result']['readiness']['complete'])
        with self.assertRaisesRegex(ValueError, 'not been applied'):
            delegation.publication_scope(self.report, exchange.read_state(self.state_path), self.scope)
        self.approve()
        scope = delegation.publication_scope(self.report, exchange.read_state(self.state_path), self.scope)
        self.assertEqual(scope['gateway']['create_arguments'], self.report['payload']['jira_handoff']['draft']['plan']['arguments'])
        delegation.confirmation(exchange.read_state(self.state_path), self.publish, scope)
        scope_path = self.root / 'new-scope.json'
        exchange.atomic_write(scope_path, scope)
        self.publish['jira_assignment'] = str(scope_path)
        exchange.assign(self.state_path, self.publish, self.root, None)
        row = exchange.read_state(self.state_path)['requests'][self.publish['request_id']]
        self.assertTrue(set(delegation.bundle()) <= set(row['input_hashes']))
        # Complete the existing receipt/readback protocol on a fresh synthetic
        # gateway. No model or live Jira is involved.
        exchange.prepare_handoff(self.state_path, self.publish['request_id'], None)
        client = demo.SyntheticJira()
        gateway = ActionGateway(self.root / 'delegated-gateway.json',
            exchange.read_json(self.root / 'delegated-policy.json'), 'QA-FIXTURE', 'jira-create', client)
        self.assertEqual(0, client.writes)
        exchange.atomic_write(self.root / 'delegated-search.json', dict(observed_at=exchange.now(),
            jira_base_url=scope['jira_base_url'], project_key='FIXTURE', query='Synthetic complete search',
            complete=True, candidates=[]))
        gateway.call('create_issue', scope['gateway']['create_arguments'])
        gateway.call('create_issue', scope['gateway']['create_arguments'])
        self.assertEqual(1, client.writes)
        exchange.atomic_write(self.root / 'delegated-readback.json', dict(observed_at=exchange.now(),
            jira_base_url=scope['jira_base_url'], issue_key='FIXTURE-1',
            issue_url=scope['jira_base_url'] + '/browse/FIXTURE-1', fields=scope['expected_fields']))
        exchange.atomic_write(self.root / 'delegated-publication.json', dict(schema_version=1,
            task_id='QA-FIXTURE', request_id=self.publish['request_id'],
            search_artifact='delegated-search.json', readback_artifact='delegated-readback.json'))
        report = exchange.read_json(self.root / 'jira-result.json')
        report['payload'].update(jira_assignment_sha256=exchange.fingerprint(scope_path),
                                 publication_artifact='delegated-publication.json')
        exchange.atomic_write(self.publish['result_path'], report)
        exchange.submit_result(self.state_path, self.publish['request_id'], None)
        exchange.review_result(self.state_path, self.publish['request_id'], 'Synthetic delegated publication checked', True, None)
        self.assertTrue(exchange.read_state(self.state_path)['requests'][self.publish['request_id']]['result']['readiness']['complete'])

    def test_cancel_revision_request_and_deferred_are_not_approval(self):
        for option, deferred, comment, text in [
                ('Изменить черновик', False, '', ''), ('Отмена', False, '', ''),
                (delegation.PUBLISH, True, '', ''),
                (delegation.PUBLISH, False, 'Сначала исправить шаги, не публикуй', ''),
                (delegation.PUBLISH, False, '', 'Не публикуй пока')]:
            state = exchange.read_state(self.state_path)
            response = {key: self.packet[key] for key in ('schema_version', 'task_id', 'request_id', 'questionnaire_id', 'revision')}
            response['answers'] = [dict(question_id='jira-publish', status='deferred' if deferred else 'answered',
                                       selected_options=[] if deferred else [option], text=text)]
            response['overall_comment'] = comment
            exchange.atomic_write(self.answers, response)
            state['questions'][self.packet['questionnaire_id']].update(status='applied',
                answers_hash=exchange.fingerprint(self.answers), unresolved_question_ids=['jira-publish'] if deferred else [])
            with self.subTest(option=option, deferred=deferred, comment=comment, text=text), self.assertRaises(ValueError):
                delegation.publication_scope(self.report, state, self.scope)

    def test_changed_draft_answers_or_scope_are_blocked(self):
        self.approve()
        state = exchange.read_state(self.state_path)
        scope = delegation.publication_scope(self.report, state, self.scope)
        for key in ('expected_fields', 'gateway'):
            bad = copy.deepcopy(scope)
            if key == 'expected_fields': bad[key]['summary'] += ' changed'
            else: bad[key]['create_arguments']['summary'] += ' changed'
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, 'differs from confirmed'):
                delegation.confirmation(state, self.publish, bad)
        changed = copy.deepcopy(self.report)
        value = changed['payload']['jira_handoff']['draft']
        value['expected_fields']['summary'] += ' changed'
        value['plan']['arguments']['summary'] += ' changed'
        value['schema']['operations']['create']['fields']['/summary']['allowed_values'] = [value['expected_fields']['summary']]
        exchange.atomic_write(self.result, changed)
        with self.assertRaisesRegex(ValueError, 'another draft'):
            delegation.confirmation(state, self.publish, scope)
        exchange.atomic_write(self.result, self.report)
        self.answers.write_text('{}')
        with self.assertRaisesRegex(ValueError, 'answers changed'):
            delegation.confirmation(state, self.publish, scope)


if __name__ == '__main__':
    unittest.main()
