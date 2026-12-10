"""Project-local lesson history. Verified experience never grants tool permissions."""
from pathlib import Path

from . import experiments as e
from . import reflection as r

require, encode, digest = r.require, r.encode, r.digest
REVIEW_CHECKS = {'provenance', 'applicability', 'heldout', 'quality', 'gain'}
TRANSITIONS = {'candidate': {'verified', 'rejected', 'stale'}, 'verified': {'stale', 'replaced'},
               'stale': {'replaced'}, 'rejected': set(), 'replaced': set()}


def location(project, lesson_id):
    require(isinstance(lesson_id, str) and r.HEX.fullmatch(lesson_id), 'Invalid lesson ID')
    return project / '.qa-agent/artifacts/lessons' / lesson_id / 'history.json'


def load(project, lesson_id):
    value = e.read(location(project, lesson_id))
    require(isinstance(value, dict) and set(value) == {'schema_version', 'lesson_id', 'definition', 'events'}
            and type(value['schema_version']) is int and value['schema_version'] == 1
            and value['lesson_id'] == lesson_id and digest(encode(value['definition'])) == lesson_id,
            'Invalid lesson definition/identity')
    require(isinstance(value['events'], list) and 0 < len(value['events']) <= 256, 'Invalid lesson history length')
    previous, status, commands = None, None, set()
    for index, event in enumerate(value['events'], 1):
        require(isinstance(event, dict) and set(event) == {'revision', 'status', 'reason', 'evidence',
                'command_id', 'request_sha256', 'previous_sha256', 'created_at', 'sha256'}, 'Invalid lesson event')
        require(type(event['revision']) is int and event['revision'] == index
                and event['previous_sha256'] == previous
                and event['sha256'] == digest(encode({k: v for k, v in event.items() if k != 'sha256'})),
                'Lesson history chain differs')
        require(event['status'] in ({'candidate'} if status is None else TRANSITIONS[status]), 'Invalid lesson transition')
        require(e.text(event['command_id']) and event['command_id'] not in commands
                and e.text(event['reason']) and isinstance(event['request_sha256'], str)
                and r.HEX.fullmatch(event['request_sha256']) and isinstance(event['evidence'], list),
                'Invalid lesson command/reason/evidence')
        e.timestamp(event['created_at'])
        for ref in event['evidence']:
            require(isinstance(ref, dict) and set(ref) == {'path', 'sha256'}
                    and isinstance(ref['path'], str) and Path(ref['path']).is_absolute()
                    and isinstance(ref['sha256'], str) and r.HEX.fullmatch(ref['sha256']), 'Invalid lesson evidence')
        commands.add(event['command_id'])
        previous, status = event['sha256'], event['status']
    return value


def summary(value):
    last = value['events'][-1]
    return dict(lesson_id=value['lesson_id'], revision=last['revision'], recorded_status=last['status'],
                definition=value['definition'], updated_at=last['created_at'],
                snapshot_only=True, evidence_checked=False, automatic_application=False)


def append(project, value, status, reason, refs, command_id, request_sha):
    events = value['events']
    require(len(events) < 256 and e.text(command_id) and len(command_id) <= 128, 'Lesson command/history limit exceeded')
    event = dict(revision=len(events) + 1, status=status, reason=reason, evidence=refs,
                 command_id=command_id, request_sha256=request_sha,
                 previous_sha256=events[-1]['sha256'] if events else None,
                 created_at=r.legacy.exchange.now())
    event['sha256'] = digest(encode(event))
    value['events'].append(event)
    raw = encode(value)
    require(len(raw) <= 4 * 1024 * 1024, 'Lesson history exceeds 4 MiB')
    r.legacy.files.atomic_bytes(location(project, value['lesson_id']), raw)
    return summary(load(project, value['lesson_id']))


def propose(project, plan_path):
    plan, _ = e.verify(plan_path, project)
    p = plan['proposal']
    rule = Path(plan_path).parent / 'rule.md'
    definition = dict(experiment_id=plan['experiment_id'], plan_path=str(plan_path), plan_sha256=e.fingerprint(plan_path),
                      rule_path=str(rule), rule_sha256=e.fingerprint(rule), role=p['role'],
                      conditions=dict(p['conditions'], **p['applicability']['context']), applicability=p['applicability'],
                      scope='reasoning_only', origin_report_id=p['origin_report_id'],
                      finding_id=p['finding_id'], author=p['origin_author'])
    lid = digest(encode(definition))
    with r.legacy.files.project_lock(project):
        path = location(project, lid)
        if path.exists():
            return summary(load(project, lid))
        value = dict(schema_version=1, lesson_id=lid, definition=definition, events=[])
        return append(project, value, 'candidate', 'Preregistered hypothesis; benefit is not verified',
                      [dict(path=str(plan_path), sha256=e.fingerprint(plan_path))], 'propose', digest(encode(definition)))


def validate_review(review, definition, evaluation, report_path):
    require(isinstance(review, dict) and set(review) == {'schema_version', 'experiment_id', 'evaluation_sha256',
            'rule_sha256', 'reviewer', 'decision', 'reason', 'checks'}
            and type(review['schema_version']) is int and review['schema_version'] == 1, 'Invalid independent lesson review')
    require(review['experiment_id'] == definition['experiment_id']
            and review['evaluation_sha256'] == e.fingerprint(report_path)
            and review['rule_sha256'] == definition['rule_sha256'], 'Review scope/hash differs')
    require(e.known(review['reviewer']) and review['reviewer'].strip().casefold() not in (definition['author'].strip().casefold(), 'qa-runner')
            and review['decision'] in ('accept', 'reject') and e.text(review['reason']), 'An independent reviewer and decision are required')
    checks = review['checks']
    require(isinstance(checks, list) and len(checks) == len(REVIEW_CHECKS)
            and all(isinstance(c, dict) and set(c) == {'id', 'status', 'evidence'} for c in checks)
            and {c['id'] for c in checks} == REVIEW_CHECKS, 'Review must cover all lesson gates exactly once')
    for check in checks:
        require(check['status'] in ('passed', 'limited', 'failed')
                and isinstance(check['evidence'], list) and check['evidence'], 'Each review gate needs primary evidence')
        for ref in check['evidence']:
            require(isinstance(ref, dict) and set(ref) == {'path', 'sha256'}
                    and evaluation['source_hashes'].get(ref['path']) == ref['sha256']
                    and e.fingerprint(Path(ref['path'])) == ref['sha256'], 'Review evidence is not a bound primary source')
    if review['decision'] == 'accept':
        require(evaluation['eligible_for_review'] is True and evaluation['status'] == 'eligible_for_review'
                and all(check['status'] == 'passed' for check in checks),
                'Fixture/incomplete/rejected experiments or limited reviews cannot verify a lesson')


def replay(value, command_id, request_sha, expected_revision):
    require(e.text(command_id) and len(command_id) <= 128, 'command_id is required')
    for event in value['events']:
        if event['command_id'] == command_id:
            if event['request_sha256'] != request_sha:
                raise r.legacy.exchange.CommandConflict('Lesson command_id was already used with different arguments')
            old = dict(value, events=value['events'][:event['revision']])
            return summary(old)
    if type(expected_revision) is not int or expected_revision != len(value['events']):
        raise r.legacy.exchange.RevisionConflict('Lesson revision differs; read lesson show')
    return None


def decide(project, lesson_id, evaluation_path, review_path, command_id, expected_revision):
    review = e.read(review_path)
    args = dict(operation='decide', evaluation=str(evaluation_path), review=review)
    request_sha = digest(encode(args))
    with r.legacy.files.project_lock(project):
        value = load(project, lesson_id)
        old = replay(value, command_id, request_sha, expected_revision)
        if old is not None:
            return old
        require(value['events'][-1]['status'] == 'candidate', 'Only a candidate may receive a decision; use a new experiment to reverify')
        definition = value['definition']
        require(e.fingerprint(Path(definition['plan_path'])) == definition['plan_sha256'], 'Lesson experiment plan changed')
        e.verify(Path(definition['plan_path']), project)
        evaluation = e.check(Path(definition['plan_path']), evaluation_path)
        validate_review(review, definition, evaluation, evaluation_path)
        frozen = location(project, lesson_id).parent / 'reviews' / (digest(encode(review)) + '.json')
        r.publish(frozen, encode(review))
        refs = [dict(path=str(evaluation_path), sha256=e.fingerprint(evaluation_path)),
                dict(path=str(frozen), sha256=e.fingerprint(frozen))]
        return append(project, value, 'verified' if review['decision'] == 'accept' else 'rejected',
                      review['reason'], refs, command_id, request_sha)


def usable(project, value):
    require(value['events'][-1]['status'] == 'verified', 'Lesson is not verified')
    d = value['definition']
    plan_path = Path(d['plan_path'])
    require(e.fingerprint(plan_path) == d['plan_sha256'] and e.fingerprint(Path(d['rule_path'])) == d['rule_sha256'],
            'Lesson plan/rule evidence changed')
    e.verify(plan_path, project)
    event = value['events'][-1]
    require(len(event['evidence']) == 2, 'Verified lesson lacks evaluation/review')
    for ref in event['evidence']:
        require(e.fingerprint(Path(ref['path'])) == ref['sha256'], 'Lesson verification evidence changed')
    evaluation_path, review_path = [Path(ref['path']) for ref in event['evidence']]
    evaluation = e.check(plan_path, evaluation_path)
    review = e.read(review_path)
    require(review['decision'] == 'accept', 'Lesson was not independently accepted')
    validate_review(review, d, evaluation, evaluation_path)
    return value


def retire(project, lesson_id, notice, command_id, expected_revision):
    require(isinstance(notice, dict) and {'reason', 'evidence'} <= set(notice)
            and set(notice) <= {'reason', 'evidence', 'replacement_id'} and e.text(notice['reason'])
            and isinstance(notice['evidence'], list) and notice['evidence'], 'Retirement needs reason and evidence')
    request_sha = digest(encode(dict(operation='retire', notice=notice)))
    with r.legacy.files.project_lock(project):
        value = load(project, lesson_id)
        old = replay(value, command_id, request_sha, expected_revision)
        if old is not None:
            return old
        status = value['events'][-1]['status']
        refs = []
        for ref in notice['evidence']:
            require(isinstance(ref, dict) and set(ref) == {'path', 'sha256'}, 'Invalid retirement evidence')
            path = r.local(project, ref['path'])
            require(path != location(project, lesson_id) and '.qa-agent-state' not in path.parts
                    and e.fingerprint(path) == ref['sha256'], 'Retirement evidence must be an immutable local observation')
            refs.append(dict(path=str(path), sha256=ref['sha256']))
        replacement = notice.get('replacement_id')
        if replacement is not None:
            require(replacement != lesson_id and status in ('verified', 'stale'), 'Invalid lesson replacement')
            other = usable(project, load(project, replacement))
            require(other['definition']['role'] == value['definition']['role'], 'Replacement role differs')
            refs.append(dict(path=str(location(project, replacement)), sha256=e.fingerprint(location(project, replacement))))
            target = 'replaced'
        else:
            require(status in ('candidate', 'verified'), 'Lesson cannot be marked stale from this state')
            target = 'stale'
        return append(project, value, target, notice['reason'], refs, command_id, request_sha)


def listing(project):
    root = project / '.qa-agent/artifacts/lessons'
    paths = sorted(root.glob('*/history.json'))
    require(len(paths) <= 1000, 'Lesson library exceeds 1000 entries; archive explicitly')
    return dict(lessons=[summary(load(project, path.parent.name)) for path in paths], snapshot_only=True)


def find(project, role, context, limit=5):
    require(e.text(role) and isinstance(context, dict) and all(e.text(k) and e.text(v) for k, v in context.items()),
            'Lesson search requires role and known string context values')
    require(type(limit) is int and 1 <= limit <= 20, 'Lesson limit must be 1..20')
    matches, skipped = [], dict(not_verified=0, context_mismatch=0, evidence_unverifiable=0)
    for row in sorted(listing(project)['lessons'], key=lambda row: row['updated_at'], reverse=True):
        d = row['definition']
        if row['recorded_status'] != 'verified':
            skipped['not_verified'] += 1
            continue
        if role != d['role'] or any(context.get(k) != v for k, v in d['conditions'].items()):
            skipped['context_mismatch'] += 1
            continue
        try:
            usable(project, load(project, row['lesson_id']))
        except (OSError, ValueError, TypeError, KeyError, RecursionError):
            skipped['evidence_unverifiable'] += 1
            continue
        matches.append(dict(row, evidence_checked=True, applicability_review_required=True))
    return dict(matches=matches[:limit], total_matches=len(matches), truncated=len(matches) > limit,
                skipped=skipped, automatic_application=False)
