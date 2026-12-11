#!/usr/bin/env python3
"""Jira-only routing, compact relay and revision-bound publication confirmation.

No Jira calls and no approval synthesis. Full drafts stay in result files.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
from pathlib import Path

from qa_files import atomic_text, read_bytes
from questionnaire import normalize_packet, validate_response

ROOT = Path(__file__).resolve().parents[1]
ROLE = 'qa-jira-defect-creator'
ENTRY = '.gigacode/skills/jira-defect-creator/SKILL.md'
REFERENCES = tuple('.gigacode/skills/jira-defect-creator/references/' + name + '.md'
                   for name in ('workflow', 'delegation', 'discovery', 'profile', 'operations', 'report-writing', 'dry-run'))
INSTRUCTIONS = (ENTRY, *REFERENCES)
BUNDLE_FILES = (*INSTRUCTIONS, '.gigacode/skills/jira-defect-creator/scripts/check_payload.py')
PUBLISH = 'Подтверждаю публикацию этого черновика'


def require(condition, message):
    if not condition:
        raise ValueError(message)


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def load(path):
    def unique(pairs):
        value = {}
        for key, child in pairs:
            require(key not in value, 'duplicate JSON key')
            value[key] = child
        return value
    return json.loads(read_bytes(path).decode('utf-8'), object_pairs_hook=unique,
                      parse_constant=lambda _: require(False, 'nonfinite JSON value'))


def bundle():
    return {str(ROOT / name): hashlib.sha256(read_bytes(ROOT / name)).hexdigest()
            for name in BUNDLE_FILES}


def route(source, *, task_id, request_id):
    path = Path(source).resolve()
    require(path.is_file(), 'source artifact is missing')
    return dict(agent=ROLE, jira_phase='prepare', task_id=task_id, request_id=request_id,
                inputs=[str(path)], skill=ENTRY, continuation='saved result and applied questionnaire answers')


def validate_draft(draft):
    require(isinstance(draft, dict), 'draft must be an object')
    require(draft.get('skill_files') == bundle(), 'Jira instruction bundle changed')
    spec = importlib.util.spec_from_file_location('jira_payload_checker',
        ROOT / '.gigacode/skills/jira-defect-creator/scripts/check_payload.py')
    checker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(checker)
    checker.check(draft.get('schema'), draft.get('plan'), require_triage=True)
    expected = draft.get('expected_fields')
    require(isinstance(expected, dict) and all(isinstance(expected.get(key), str) and expected[key].strip()
        for key in ('project_key', 'issue_type', 'summary', 'description')), 'expected Jira fields required')
    require(expected['project_key'] == draft['plan']['project_key'], 'draft project differs')
    require('assignee' in expected, 'expected assignee readback required')
    for role in ('severity', 'priority'):
        if any(field.get('role') == role for field in draft['schema']['operations']['create']['fields'].values()):
            require(role in expected, 'expected triage readback required: ' + role)
    # Bind human-readable text to the exact arguments, including structured ADF.
    for role in ('summary', 'description', 'issue_type'):
        fields = draft['schema']['operations']['create']['fields']
        matches = [pointer for pointer, field in fields.items() if field.get('role') == role]
        require(len(matches) == 1, 'draft field role is ambiguous')
        present, wire = checker.lookup(draft['plan']['arguments'], checker.pointer_parts(matches[0]))
        if isinstance(wire, str):
            require(present and wire == expected[role], 'draft text differs from wire arguments')
        else:
            require(draft.get('rendering_source_ref'), 'structured Jira text needs rendering evidence')
    return digest(draft)


def validate_relay(message):
    require(isinstance(message, dict), 'Jira result must be an object')
    require(message.get('agent') == ROLE and message.get('event') == 'blocked',
            'prepare must return a non-publication result')
    payload = message.get('payload', {})
    require(isinstance(payload, dict), 'Jira payload must be an object')
    require(not {'publication_artifact', 'jira_assignment_sha256'} & payload.keys(),
            'prepare cannot claim a publication')
    relay = payload.get('jira_handoff')
    require(isinstance(relay, dict) and type(relay.get('schema_version')) is int
            and relay['schema_version'] == 1, 'missing Jira handoff')
    status = relay.get('status')
    require(status in ('needs_input', 'awaiting_confirmation'), 'invalid Jira handoff status')
    if status == 'needs_input':
        normalize_packet(message)
        require('draft' not in relay, 'unresolved questions cannot carry a publishable draft')
    else:
        require(not payload.get('open_questions'), 'draft still has open questions')
        validate_draft(relay.get('draft'))
    return relay


def confirmation_packet(message):
    relay = validate_relay(message)
    require(relay['status'] == 'awaiting_confirmation', 'draft is not ready for confirmation')
    draft = relay['draft']
    fingerprint = digest(draft)
    expected = draft['expected_fields']
    context = ('Черновик SHA-256: ' + fingerprint + '\n\n'
               + 'Цель: ' + draft['plan']['jira_base_url'] + ' / ' + expected['project_key'] + '\n'
               + 'Заголовок: ' + expected['summary'] + '\n\n' + expected['description']
               + '\n\nРешения triage:\n' + json.dumps(draft['plan']['triage'], ensure_ascii=False, indent=2)
               + '\n\nТочный вызов: ' + draft['plan']['tool'] + '\n'
               + json.dumps(draft['plan']['arguments'], ensure_ascii=False, indent=2))
    return normalize_packet(dict(task_id=message['task_id'], request_id=message['request_id'] + '-confirm',
        title='Подтверждение дефекта Jira', description='Один create, одна попытка. После записи — readback.',
        questions=[dict(question_id='jira-publish', question='Опубликовать именно этот дефект?',
                        options=[PUBLISH, 'Изменить черновик', 'Отмена'], context=context)]))


def compact(message, result_path):
    relay = validate_relay(message)
    receipt = dict(agent=ROLE, status=relay['status'], task_id=message['task_id'],
                   request_id=message['request_id'], result_path=str(Path(result_path).resolve()),
                   result_sha256=hashlib.sha256(read_bytes(result_path)).hexdigest())
    if relay['status'] == 'needs_input':
        receipt['question_packet'] = normalize_packet(message)
    else:
        receipt['draft_sha256'] = digest(relay['draft'])
        receipt['next_action'] = 'show confirmation packet; no publication permission yet'
    return receipt


def confirmation(state, assignment, scope):
    """Rechecked by existing source gates at assign/prepare/submit/review."""
    if assignment.get('jira_phase') != 'publish':
        return
    rid = assignment.get('jira_prepare_request_id')
    require(rid in assignment.get('depends_on', [])
            and assignment.get('dependency_modes', {}).get(rid) == 'context', 'Jira prepare context dependency required')
    row = state['requests'].get(rid)
    require(row and row['status'] == 'accepted' and row['assignment'].get('jira_phase') == 'prepare',
            'accepted Jira preparation required')
    message = load(row['assignment']['result_path'])
    require(message['task_id'] == state['task_id'] and message['request_id'] == rid, 'foreign Jira draft')
    relay = validate_relay(message)
    require(relay['status'] == 'awaiting_confirmation', 'Jira preparation is not a final draft')
    draft = relay['draft']
    packet = confirmation_packet(message)
    qid = packet['questionnaire_id']
    require(qid in assignment.get('questionnaire_ids', []), 'Jira confirmation questionnaire required')
    answers = state['questions'].get(qid)
    require(answers and answers['status'] == 'applied' and not answers['unresolved_question_ids'],
            'Jira confirmation has not been applied')
    require(normalize_packet(load(answers['input_path'])) == packet, 'Jira confirmation targets another draft')
    require(hashlib.sha256(read_bytes(answers['answers_path'])).hexdigest() == answers['answers_hash'],
            'Jira confirmation answers changed')
    response = validate_response(packet, load(answers['answers_path']))
    require(response['answers'][0]['status'] == 'answered'
            and response['answers'][0]['selected_options'] == [PUBLISH]
            and not response['answers'][0]['text'].strip()
            and not response['overall_comment'].strip(),
            'user did not confirm Jira publication')
    require(scope['expected_fields'] == draft['expected_fields']
            and scope['gateway']['create_arguments'] == draft['plan']['arguments']
            and scope['gateway']['create_tool'] == draft['plan']['tool']
            and scope['jira_base_url'] == draft['plan']['jira_base_url']
            and scope['project_key'] == draft['plan']['project_key'], 'publication differs from confirmed draft')
    require(scope['skill'].get('files') == bundle(), 'publication needs full frozen Jira bundle')


def publication_scope(message, state, template):
    """Finalize coordinator-owned scope without printing schema/arguments."""
    relay = validate_relay(message)
    require(relay['status'] == 'awaiting_confirmation', 'draft is not ready')
    draft = relay['draft']
    scope = json.loads(canonical(template))
    require(scope['task_id'] == message['task_id']
            and scope['jira_base_url'] == draft['plan']['jira_base_url']
            and scope['project_key'] == draft['plan']['project_key'], 'coordinator target differs from draft')
    scope['expected_fields'] = draft['expected_fields']
    scope['gateway']['create_arguments'] = draft['plan']['arguments']
    scope['gateway']['create_tool'] = draft['plan']['tool']
    scope['skill'] = dict(path=str(ROOT / ENTRY), sha256=bundle()[str(ROOT / ENTRY)], files=bundle())
    assignment = dict(jira_phase='publish', jira_prepare_request_id=message['request_id'],
        depends_on=[message['request_id']], dependency_modes={message['request_id']: 'context'},
        questionnaire_ids=[confirmation_packet(message)['questionnaire_id']])
    confirmation(state, assignment, scope)
    return scope


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    routing = sub.add_parser('route')
    routing.add_argument('--source', required=True, type=Path)
    routing.add_argument('--task-id', required=True)
    routing.add_argument('--request-id', required=True)
    snapshot = sub.add_parser('snapshot')
    snapshot.add_argument('--output', required=True, type=Path)
    relay = sub.add_parser('relay')
    relay.add_argument('--result', required=True, type=Path)
    relay.add_argument('--questions-output', type=Path)
    relay.add_argument('--confirmation-output', type=Path)
    scope = sub.add_parser('publish-scope')
    scope.add_argument('--result', required=True, type=Path)
    scope.add_argument('--state', required=True, type=Path)
    scope.add_argument('--template', required=True, type=Path)
    scope.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    try:
        if args.command == 'route':
            result = route(args.source, task_id=args.task_id, request_id=args.request_id)
        elif args.command == 'snapshot':
            atomic_text(args.output, canonical(bundle()) + '\n', replace=False)
            result = dict(skill_files_path=str(args.output.resolve()),
                          sha256=hashlib.sha256(read_bytes(args.output)).hexdigest())
        elif args.command == 'publish-scope':
            value = publication_scope(load(args.result), load(args.state), load(args.template))
            require(args.output.resolve() not in {args.result.resolve(), args.state.resolve(), args.template.resolve()},
                    'cannot overwrite Jira source')
            atomic_text(args.output, canonical(value) + '\n', replace=False)
            result = dict(scope_path=str(args.output.resolve()),
                          scope_sha256=hashlib.sha256(read_bytes(args.output)).hexdigest())
        else:
            message = load(args.result)
            result = compact(message, args.result)
            packet = result.pop('question_packet', None)
            if packet:
                require(args.questions_output, 'questions-output is required to keep questions out of stdout')
                atomic_text(args.questions_output, canonical(packet) + '\n', replace=False)
                result['questions_path'] = str(args.questions_output.resolve())
            if args.confirmation_output:
                require(args.confirmation_output.resolve() != args.result.resolve(), 'cannot overwrite Jira result')
                atomic_text(args.confirmation_output, canonical(confirmation_packet(message)) + '\n', replace=False)
                result['confirmation_path'] = str(args.confirmation_output.resolve())
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(json.dumps({'status': 'blocked', 'error': str(exc)}, ensure_ascii=False))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
