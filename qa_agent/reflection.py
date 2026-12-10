"""Frozen, local retrospectives. Observations never change QA acceptance or policy."""
import hashlib
import json
import math
import os
from pathlib import Path
import re

from . import _compat as legacy

MAX_SOURCES = 1024
MAX_TOTAL = 32 * 1024 * 1024
HEX = re.compile(r'[0-9a-f]{64}')


def require(condition, message):
    if not condition:
        raise ValueError(message)


def encode(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2,
                       allow_nan=False) + '\n').encode('utf-8')


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def decode(raw):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            require(key not in result, 'Duplicate JSON key: ' + key)
            result[key] = value
        return result
    def invalid(value):
        raise ValueError('Invalid JSON constant: ' + value)
    value = json.loads(raw, object_pairs_hook=unique, parse_constant=invalid)
    # Also rejects overflowing floats such as 1e999.
    encode(value)
    return value


def local(project, value):
    require(isinstance(value, (str, Path)) and str(value).strip(), 'A local path is required')
    return Path(os.path.abspath(project / value))


def result_message(raw):
    """Normalize the same terminal envelopes as QA, without copying runtime transcripts."""
    def parsed(value):
        if isinstance(value, (str, bytes)):
            text = value.decode('utf-8') if isinstance(value, bytes) else value
            text = text.strip()
            if text.startswith('```json') and text.endswith('```'):
                text = text[7:-3].strip()
            return decode(text)
        return value
    outer = parsed(raw)
    if isinstance(outer, list):
        require(outer and isinstance(outer[-1], dict) and outer[-1].get('type') == 'result',
                'CLI array must end with a result event')
        outer = outer[-1]
    require(isinstance(outer, dict) and outer.get('is_error') is not True, 'Invalid QA result envelope')
    if outer.get('structured_result') is not None:
        message = parsed(outer['structured_result'])
    elif {'task_id', 'request_id', 'agent', 'event'} <= set(outer):
        message = outer
    else:
        key = next((name for name in ('response', 'result') if name in outer), None)
        require(key is not None, 'Envelope has no QA result')
        message = parsed(outer[key])
    require(isinstance(message, dict), 'QA result must be an object')
    return message


def pick(value, fields):
    return {key: value[key] for key in fields if key in value}


def publish(path, raw):
    if not legacy.files.atomic_bytes(path, raw, replace=False):
        require(legacy.files.read_bytes(path) == raw,
                'Existing reflection artifact differs; nothing was overwritten: ' + str(path))


def registry_snapshot(state):
    require(type(state.get('schema_version')) is int and state['schema_version'] == 1,
            'Unsupported task schema')
    require(type(state.get('revision')) is int and state['revision'] > 0
            and isinstance(state.get('requests'), dict) and isinstance(state.get('events'), list),
            'Invalid task registry')
    result = pick(state, ('schema_version', 'task_id', 'trace_id', 'revision', 'execution_status',
                          'review_status', 'qa_outcome', 'title', 'criteria'))
    result['requests'] = {}
    for rid, row in state['requests'].items():
        assignment = row['assignment']
        require(assignment.get('task_id') == state['task_id']
                and assignment.get('request_id') == rid, 'Assignment belongs to another task/request')
        result['requests'][rid] = dict(
            assignment=pick(assignment, ('task_id', 'request_id', 'agent', 'stage', 'goal',
                'acceptance_criteria', 'criterion_ids', 'scenario_ids', 'stop_condition', 'expected_artifact')),
            **pick(row, ('status', 'result', 'review')))
    # Delivery IDs, command receipts, prompts and process credentials are excluded.
    result['events'] = [pick(row, ('event_id', 'kind', 'created_at', 'request_id'))
                        for row in state['events']]
    return result


def prepare(project, task_id, *, execution_state=None, failure_journal=None):
    """Publish a content-addressed pack; a replay repairs an incomplete publication."""
    normalized = legacy.tasks.identifier(task_id)
    require(task_id == normalized, 'Task ID must not contain surrounding whitespace')
    detail = legacy.tasks.task_get(project, task_id)
    require(not detail['warnings'], 'Resolve task discovery warnings before reflection')
    registry = project / legacy.tasks.TASKS / task_id / 'task.json'
    require(detail['task']['state_path'] == str(registry), 'Reflection needs the standard task registry')
    initial = legacy.files.read_bytes(registry)
    state = decode(initial)
    require(state.get('task_id') == task_id, 'Task identity differs')
    frozen, sources, limitations, watched = {}, [], [], {registry: digest(initial)}

    def limitation(code, source_id, detail):
        limitations.append(dict(code=code, source_id=source_id, detail=detail))

    def add(source_id, kind, path, *, expected=None, transform=None, parser=decode,
            raw=None, projected=None, **identity):
        require(len(sources) < MAX_SOURCES, 'Too many reflection sources')
        try:
            data = legacy.files.read_bytes(path) if raw is None else raw
        except (OSError, ValueError) as exc:
            limitation('source_unavailable', source_id, str(exc))
            return None
        checksum = digest(data)
        watched[path] = checksum
        if expected is not None and checksum != expected:
            limitation('source_changed', source_id, 'Registered SHA256 differs: ' + str(path))
            return None
        try:
            snapshot = projected if projected is not None else (encode(transform(parser(data))) if transform else data)
        except (ValueError, KeyError, TypeError, UnicodeError) as exc:
            limitation('source_invalid', source_id, str(exc))
            return None
        require(sum(len(value) for value in frozen.values()) + len(snapshot) <= MAX_TOTAL,
                'Reflection sources exceed the total size limit')
        filename = 'sources/' + str(len(sources)).zfill(4) + '.json'
        frozen[filename] = snapshot
        sources.append(dict(source_id=source_id, kind=kind, file=filename,
                            source_path=str(path), source_sha256=checksum, **identity))
        return decode(snapshot) if transform else None

    require(add('registry', 'registry', registry, raw=initial, transform=registry_snapshot) is not None,
            'Cannot capture an invalid registry projection')
    registered_paths = set()
    for rid, row in sorted(state['requests'].items()):
        result = row.get('result')
        if not result:
            limitation('result_not_submitted', 'result:' + rid, 'No registered result for this assignment')
            continue
        hashes = result.get('artifact_hashes', {})
        require(isinstance(hashes, dict) and result.get('path') in hashes,
                'Registered result has no bound artifact hash')
        for filename, checksum in sorted(hashes.items()):
            require(isinstance(checksum, str) and HEX.fullmatch(checksum), 'Invalid registered SHA256')
            path = local(project, filename)
            if (str(path), checksum) in registered_paths:
                continue
            registered_paths.add((str(path), checksum))
            is_result = filename == result['path']
            def result_copy(value, request_id=rid, agent=row['assignment']['agent']):
                require(isinstance(value, dict) and value.get('task_id') == task_id
                        and value.get('request_id') == request_id and value.get('agent') == agent,
                        'Result belongs to another task/request/role')
                # Keep the accepted report and self-review, without reading its unregistered links.
                return value
            add(('result:' + rid) if is_result else 'artifact:' + rid + ':' + str(len(sources)),
                'result' if is_result else 'artifact', path, expected=checksum,
                transform=result_copy if is_result else None, parser=result_message if is_result else decode,
                request_id=rid)

    if execution_state is None:
        limitation('execution_not_supplied', 'execution', 'Managed attempt coverage is unknown')
    else:
        path = local(project, execution_state)
        def execution_copy(value):
            require(isinstance(value, dict) and type(value.get('schema_version')) is int
                    and value['schema_version'] == 1 and value.get('task_id') == task_id
                    and isinstance(state.get('trace_id'), str) and state['trace_id']
                    and value.get('trace_id') == state.get('trace_id')
                    and isinstance(value.get('steps'), dict), 'Execution task/trace identity differs')
            result = pick(value, ('schema_version', 'task_id', 'trace_id', 'revision'))
            result['steps'] = {}
            attempts = set()
            for sid, row in sorted(value['steps'].items()):
                require(isinstance(row, dict) and isinstance(row.get('attempts'), list),
                        'Execution step needs an attempt list')
                items = []
                for index, attempt in enumerate(row['attempts'], 1):
                    require(isinstance(attempt, dict) and isinstance(attempt.get('assignment'), dict),
                            'Execution attempt needs an assignment')
                    rid = attempt['request_id']
                    assignment = attempt['assignment']
                    require(assignment.get('task_id') == task_id and assignment.get('request_id') == rid,
                            'Execution attempt belongs to another task/request')
                    require(isinstance(attempt.get('run_dir'), str) and attempt['run_dir'],
                            'Execution attempt needs a run directory')
                    require(attempt.get('category') is None or isinstance(attempt['category'], str),
                            'Execution attempt category must be a string or null')
                    aid = attempt.get('attempt_id')
                    require(aid is None or (isinstance(aid, str) and aid and aid not in attempts),
                            'Duplicate/invalid attempt ID')
                    if aid:
                        attempts.add(aid)
                    items.append(dict(pick(attempt, ('attempt_id', 'request_id', 'status', 'category',
                        'failure_signature', 'segment_id', 'run_dir', 'metrics_path')),
                        ordinal=index, step_id=sid))
                result['steps'][sid] = dict(status=row['status'], attempts=items)
            return result
        execution = add('execution', 'execution', path, transform=execution_copy)
        if execution:
            for sid, row in execution['steps'].items():
                for attempt in row['attempts']:
                    key = sid + ':' + str(attempt['ordinal'])
                    rid, aid = attempt['request_id'], attempt.get('attempt_id')
                    run_dir = local(project, attempt['run_dir'])
                    metrics_path = local(project, attempt.get('metrics_path', str(run_dir / 'metrics.json')))
                    def metrics_copy(value, request_id=rid, attempt_id=aid, step_id=sid):
                        require(isinstance(value, dict), 'Metrics must be an object')
                        correlation = value.get('correlation', {})
                        require(type(value.get('schema_version')) is int and value['schema_version'] == 1
                                and isinstance(correlation, dict)
                                and correlation.get('task_id') == task_id
                                and correlation.get('trace_id') == state.get('trace_id')
                                and correlation.get('request_id') == request_id
                                and attempt_id is not None and correlation.get('attempt_id') == attempt_id
                                and correlation.get('step_id') == step_id,
                                'Metrics task/trace/request/attempt/step identity differs')
                        result = pick(value, ('schema_version', 'backend', 'exit_code', 'category',
                            'duration_seconds', 'input_tokens', 'output_tokens', 'cache_read_tokens',
                            'cache_write_tokens', 'request_count', 'started_epoch', 'finished_epoch', 'segment_id'))
                        result['correlation'] = pick(correlation, ('task_id', 'trace_id', 'request_id',
                            'attempt_id', 'step_id', 'retry', 'agent_version', 'coordinator_sha256'))
                        for name in ('input_tokens', 'output_tokens', 'cache_read_tokens',
                                     'cache_write_tokens', 'request_count'):
                            count = result.get(name)
                            require(count is None or (type(count) is int and count >= 0), 'Invalid usage counter')
                        seconds = result.get('duration_seconds')
                        require(seconds is None or (type(seconds) in (int, float)
                                and math.isfinite(seconds) and seconds >= 0), 'Invalid measured duration')
                        return result
                    add('metrics:' + key, 'metrics', metrics_path, transform=metrics_copy,
                        request_id=rid, attempt_id=aid, step_id=sid, ordinal=attempt['ordinal'])
                    tools_path = run_dir / 'tool-events.jsonl'
                    try:
                        raw = legacy.files.read_bytes(tools_path)
                    except (OSError, ValueError) as exc:
                        limitation('tools_unavailable', 'tools:' + key, str(exc))
                        continue
                    try:
                        require(not raw or raw.endswith(b'\n'), 'Tool telemetry has an incomplete tail')
                        rows = [decode(line) for line in raw.splitlines()]
                        require(aid is not None and all(isinstance(row, dict) and row.get('agentId') == aid
                                and row.get('event') in ('tool_start', 'tool_end', 'tool_error', 'tool_timeout')
                                and type(row.get('callId')) in (str, int) for row in rows),
                                'Tool telemetry attempt identity differs')
                        selected = [pick(row, ('event', 'observed_at', 'agentId', 'callId', 'tool',
                            'method', 'duration_seconds')) for row in rows]
                        calls = {row['callId']: row['event'] for row in rows}
                        if 'tool_start' in calls.values():
                            limitation('tools_open_calls', 'tools:' + key,
                                       'A tool call has no recorded terminal event; outcome is unknown')
                        watched[tools_path] = digest(raw)
                        add('tools:' + key, 'tools', tools_path, raw=raw,
                            projected=encode(dict(events=selected)), request_id=rid, attempt_id=aid)
                    except (ValueError, TypeError, KeyError, UnicodeError) as exc:
                        limitation('tools_invalid', 'tools:' + key, str(exc))

    if failure_journal is None:
        limitation('journal_not_supplied', 'journal', 'Incident coverage is unknown')
    else:
        import failure_journal as journal
        path = local(project, failure_journal)
        try:
            raw = legacy.files.read_bytes(path, maximum=journal.MAX_BYTES)
            records = journal.decode(raw)
            entries = [r['entry'] for r in records if r['entry']['task_id'] == task_id]
            watched[path] = digest(raw)
            # Only this task is exposed to analysis; unrelated journal entries stay outside the pack.
            source_id = 'journal'
            projected = encode(dict(entries=entries))
            add(source_id, 'journal', path, raw=raw, projected=projected)
            for entry in entries:
                for group, refs in [('symptom', entry['evidence']), ('cause', entry['cause']['evidence']),
                                    ('recovery', entry['recovery']['evidence'])]:
                    for index, ref in enumerate(refs):
                        eid = 'proof:' + entry['event_id'] + ':' + group + ':' + str(index)
                        if ref['sha256'] is None:
                            limitation('remote_evidence', eid, 'Remote evidence is not fetched')
                        else:
                            add(eid, 'proof', local(project, ref['ref'].partition('#')[0]),
                                expected=ref['sha256'], incident_id=entry['incident_id'])
        except (OSError, ValueError, UnicodeError) as exc:
            limitation('journal_invalid', 'journal', str(exc))

    for path, checksum in watched.items():
        require(digest(legacy.files.read_bytes(path, maximum=64 * 1024 * 1024)) == checksum,
                'Source changed during reflection capture; retry: ' + str(path))
    identity = dict(agent_version=(legacy.PACKAGE_ROOT / 'VERSION').read_text().strip(),
                    coordinator_sha256=digest((legacy.PACKAGE_ROOT / 'docs/COORDINATOR.md').read_bytes()))
    manifest = dict(schema_version=1, kind='qa_reflection_pack', task_id=task_id,
                    trace_id=state.get('trace_id'), registry_revision=state['revision'],
                    collector=identity, sources=sources, limitations=limitations,
                    files={name: digest(raw) for name, raw in frozen.items()})
    manifest['snapshot_id'] = digest(encode(manifest))
    root = project / '.qa-agent/artifacts' / task_id / 'reflections' / manifest['snapshot_id']
    for name, raw in frozen.items():
        publish(root / name, raw)
    publish(root / 'pack.json', encode(manifest))
    verify_pack(root / 'pack.json')
    return dict(task_id=task_id, snapshot_id=manifest['snapshot_id'], pack_path=str(root / 'pack.json'),
                pack_sha256=digest(encode(manifest)), limitations=limitations)


def verify_pack(path):
    raw = legacy.files.read_bytes(path)
    manifest = decode(raw)
    require(isinstance(manifest, dict) and type(manifest.get('schema_version')) is int
            and manifest['schema_version'] == 1 and manifest.get('kind') == 'qa_reflection_pack',
            'Unsupported reflection pack')
    body = {key: value for key, value in manifest.items() if key != 'snapshot_id'}
    require(manifest.get('snapshot_id') == digest(encode(body)), 'Reflection pack identity differs')
    require(isinstance(manifest.get('sources'), list) and 0 < len(manifest['sources']) <= MAX_SOURCES
            and isinstance(manifest.get('files'), dict), 'Invalid reflection sources')
    ids, files, loaded, total = set(), set(), {}, 0
    for source in manifest['sources']:
        sid, name = source['source_id'], source['file']
        require(isinstance(sid, str) and sid and sid not in ids, 'Duplicate source ID')
        require(isinstance(name, str) and re.fullmatch(r'sources/\d{4}\.json', name)
                and name not in files, 'Invalid reflection snapshot path')
        ids.add(sid)
        files.add(name)
        content = legacy.files.read_bytes(Path(path).parent / name)
        total += len(content)
        require(total <= MAX_TOTAL, 'Reflection pack exceeds the total size limit')
        require(digest(content) == manifest['files'].get(name), 'Reflection evidence SHA256 differs: ' + sid)
        if source['kind'] != 'artifact' and source['kind'] != 'proof':
            loaded[sid] = decode(content)
    require(files == set(manifest['files']) and 'registry' in loaded, 'Reflection source set differs')
    registry = loaded['registry']
    require(registry['task_id'] == manifest['task_id']
            and registry['revision'] == manifest['registry_revision']
            and registry.get('trace_id') == manifest.get('trace_id'), 'Frozen task identity differs')
    return manifest, loaded


def evidence(source_id, pointer=''):
    return dict(source_id=source_id, pointer=pointer)


def observations(manifest, loaded):
    registry, rows = loaded['registry'], []
    def add(kind, summary, refs, **details):
        rows.append(dict(finding_id='F-' + str(len(rows) + 1), kind=kind, summary=summary,
                         evidence=refs, **details))
    rejected = [row for row in registry['events'] if row['kind'] == 'changes_requested']
    for index, row in enumerate(registry['events']):
        if row['kind'] == 'changes_requested':
            add('review_changes_requested', 'Ревью потребовало исправлений; причина требует разбора.',
                [evidence('registry', '/events/' + str(index))], request_id=row.get('request_id'))
    for rid, row in sorted(registry['requests'].items()):
        result = loaded.get('result:' + rid)
        if result:
            fixes = result.get('self_review', {}).get('fixes', [])
            if fixes:
                add('self_review_fixes', 'Автор сообщил об исправлениях при самопроверке.',
                    [evidence('result:' + rid, '/self_review/fixes')], request_id=rid)
    execution = loaded.get('execution')
    attempts = [a for row in execution['steps'].values() for a in row['attempts']] if execution else []
    failed_attempts = set()
    for sid, row in (execution or {}).get('steps', {}).items():
        escaped = sid.replace('~', '~0').replace('/', '~1')
        if len(row['attempts']) > 1:
            add('multiple_attempts', 'Этап потребовал нескольких попыток; их необходимость не оценена.',
                [evidence('execution', '/steps/' + escaped + '/attempts')], step_id=sid)
        for index, attempt in enumerate(row['attempts']):
            if attempt.get('category') not in (None, 'success', 'cancelled'):
                failed_attempts.add((sid, attempt['ordinal']))
                add('attempt_failure', 'Зафиксирован неуспех managed-попытки без вывода о первопричине.',
                    [evidence('execution', '/steps/' + escaped + '/attempts/' + str(index) + '/category')],
                    request_id=attempt['request_id'], attempt_id=attempt.get('attempt_id'), category=attempt['category'])
    for source in manifest['sources']:
        sid = source['source_id']
        if source['kind'] == 'metrics':
            metric = loaded[sid]
            if metric.get('category') not in (None, 'success', 'cancelled') and (
                    source['step_id'], source['ordinal']) not in failed_attempts:
                add('attempt_failure', 'Зафиксирован неуспех managed-попытки без вывода о первопричине.',
                    [evidence(sid, '/category')], request_id=source['request_id'],
                    attempt_id=source['attempt_id'], category=metric['category'])
        elif source['kind'] == 'tools':
            for index, event in enumerate(loaded[sid]['events']):
                if event['event'] in ('tool_timeout', 'tool_error'):
                    add('tool_failure', 'Инструмент сообщил об ошибке или таймауте.',
                        [evidence(sid, '/events/' + str(index))], request_id=source['request_id'])
    latest = {}
    for index, entry in enumerate(loaded.get('journal', {}).get('entries', [])):
        latest[entry['incident_id']] = (index, entry)
    for index, entry in latest.values():
        add('recorded_incident', 'В журнале зарегистрирован инцидент QA-процесса.',
            [evidence('journal', '/entries/' + str(index))], incident_id=entry['incident_id'],
            symptom=entry['symptom'], scope_kind=entry['scope_kind'],
            recorded_cause_status=entry['cause']['status'])
    measured = [loaded[source['source_id']] for source in manifest['sources'] if source['kind'] == 'metrics']
    def total(field):
        values = [row.get(field) for row in measured]
        complete = bool(attempts) and len(values) == len(attempts) and all(v is not None for v in values)
        return dict(known_sum=sum(v for v in values if v is not None),
                    measured_attempts=sum(v is not None for v in values),
                    complete=complete, total=sum(values) if complete else None)
    metrics = dict(registered_requests=len(registry['requests']), review_change_events=len(rejected),
                   managed_attempts=len(attempts) if execution else None,
                   additional_managed_attempts=sum(max(0, len(row['attempts']) - 1)
                       for row in execution['steps'].values()) if execution else None,
                   duration_seconds=total('duration_seconds'), input_tokens=total('input_tokens'),
                   output_tokens=total('output_tokens'), end_to_end_seconds=None,
                   complete_end_to_end_timing=False, task_error_rate=None)
    return rows, metrics


def pointer(value, location):
    require(isinstance(location, str) and (location == '' or location.startswith('/')), 'Invalid evidence pointer')
    for part in location.split('/')[1:] if location else []:
        require(not re.search(r'~(?![01])', part), 'Invalid JSON pointer escape')
        part = part.replace('~1', '/').replace('~0', '~')
        if isinstance(value, list):
            require(re.fullmatch(r'0|[1-9]\d*', part) is not None and int(part) < len(value), 'Evidence index not found')
            value = value[int(part)]
        else:
            require(isinstance(value, dict) and part in value, 'Evidence field not found')
            value = value[part]
    return value


def validate_assessment(value, manifest, loaded):
    require(isinstance(value, dict) and set(value) == {'schema_version', 'snapshot_id', 'author', 'findings'}
            and type(value['schema_version']) is int and value['schema_version'] == 1
            and value['snapshot_id'] == manifest['snapshot_id'], 'Assessment scope/schema differs')
    author = value['author']
    require(isinstance(author, dict) and set(author) == {'kind', 'name'}
            and author['kind'] in ('human', 'model') and isinstance(author['name'], str)
            and author['name'].strip(), 'Invalid assessment author')
    require(isinstance(value['findings'], list) and len(value['findings']) <= 100, 'Invalid assessment findings')
    ids = set()
    for finding in value['findings']:
        require(isinstance(finding, dict) and set(finding) == {'finding_id', 'observation', 'evidence',
                'cause', 'proposed_change', 'verification'}, 'Invalid assessment finding')
        fid = finding['finding_id']
        require(isinstance(fid, str) and fid and fid not in ids, 'Duplicate/invalid assessment finding ID')
        ids.add(fid)
        require(isinstance(finding['observation'], str) and finding['observation'].strip(), 'Observation is required')
        refs = finding['evidence']
        require(isinstance(refs, list) and refs, 'Assessment finding needs evidence')
        for ref in refs:
            require(isinstance(ref, dict) and set(ref) == {'source_id', 'pointer'}
                    and ref['source_id'] in loaded, 'Unknown/non-JSON assessment evidence')
            pointer(loaded[ref['source_id']], ref['pointer'])
        cause = finding['cause']
        require(isinstance(cause, dict) and set(cause) == {'status', 'description'}
                and cause['status'] in ('unknown', 'suspected'), 'Assessment cannot confirm a cause')
        require((cause['status'] == 'unknown' and cause['description'] is None)
                or (cause['status'] == 'suspected' and isinstance(cause['description'], str)
                    and cause['description'].strip()), 'Invalid cause hypothesis')
        change, verification = finding['proposed_change'], finding['verification']
        require((change is None and verification is None)
                or (isinstance(change, str) and change.strip() and isinstance(verification, str)
                    and verification.strip()), 'A proposed change needs a verification plan')
    return value


def report_for(pack_path, assessment=None):
    manifest, loaded = verify_pack(pack_path)
    facts, metrics = observations(manifest, loaded)
    if assessment is not None:
        validate_assessment(assessment, manifest, loaded)
    report = dict(schema_version=1, kind='qa_reflection_report', task_id=manifest['task_id'],
                  snapshot_id=manifest['snapshot_id'], pack_sha256=digest(legacy.files.read_bytes(pack_path)),
                  analysis_kind='deterministic_with_assessment' if assessment is not None else 'deterministic',
                  observations=facts, metrics=metrics, assessment=assessment,
                  limitations=manifest['limitations'], semantic_review_required=True,
                  changes_applied=False, quality_improvement_verified=False)
    report['report_id'] = digest(encode(report))
    return report


def render(report):
    lines = ['# Ретроспектива ' + report['task_id'], '',
             'Снимок: `' + report['snapshot_id'] + '`.', '',
             'Наблюдения не подтверждают первопричину или пользу изменения. Требуется содержательное ревью.', '',
             '| Показатель | Значение |', '| --- | --- |',
             '| Запросы исправлений на ревью | ' + str(report['metrics']['review_change_events']) + ' |',
             '| Managed-попытки | ' + str(report['metrics']['managed_attempts']) + ' |',
             '| Сумма измеренных длительностей попыток, с | ' + str(report['metrics']['duration_seconds']['known_sum']) + ' |',
             '| Полнота длительностей managed-попыток | ' + str(report['metrics']['duration_seconds']['complete']) + ' |',
             '| Известные входные токены | ' + str(report['metrics']['input_tokens']['known_sum']) + ' |',
             '| Полное время до приёмки | Не измерено |', '', '## Наблюдения', '']
    for row in report['observations']:
        refs = ', '.join(ref['source_id'] + '#' + ref['pointer'] for ref in row['evidence'])
        lines.append('- ' + row['finding_id'] + ': ' + row['summary'] + ' (`' + refs + '`).')
    if not report['observations']:
        lines.append('Подтверждённых наблюдений об отклонениях не найдено; полнота зависит от источников ниже.')
    lines.extend(['', '## Гипотезы и предложения', ''])
    for row in (report['assessment'] or {}).get('findings', []):
        lines.extend(['- ' + row['observation'], '  Причина: ' + str(row['cause']['description']),
                      '  Предложение: ' + str(row['proposed_change']), '  Проверка: ' + str(row['verification'])])
    if report['assessment'] is None:
        lines.append('Смысловая оценка не предоставлена. Автоматический вызов модели не выполнялся.')
    lines.extend(['', '## Ограничения', ''])
    for row in report['limitations']:
        lines.append('- ' + row['code'] + ' (' + row['source_id'] + '): ' + row['detail'])
    lines.extend(['', 'Изменения поведения не применялись. Ускорение и качество модели не подтверждены.', ''])
    return '\n'.join(lines)


def analyze(pack_path, assessment_path=None):
    assessment = decode(legacy.files.read_bytes(assessment_path)) if assessment_path is not None else None
    report = report_for(pack_path, assessment)
    output = Path(pack_path).parent / 'reports' / report['report_id']
    publish(output / 'report.json', encode(report))
    publish(output / 'report.md', render(report).encode('utf-8'))
    return dict(task_id=report['task_id'], snapshot_id=report['snapshot_id'], report_id=report['report_id'],
                report_path=str(output / 'report.json'), markdown_path=str(output / 'report.md'),
                observations=len(report['observations']), semantic_review_required=True)


def check(pack_path, report_path):
    actual = decode(legacy.files.read_bytes(report_path))
    require(isinstance(actual, dict), 'Reflection report must be an object')
    expected = report_for(pack_path, actual.get('assessment'))
    require(encode(actual) == encode(expected), 'Reflection report differs from recalculated evidence')
    markdown = Path(report_path).with_suffix('.md')
    require(legacy.files.read_bytes(markdown) == render(expected).encode('utf-8'), 'Reflection Markdown differs')
    return dict(task_id=expected['task_id'], snapshot_id=expected['snapshot_id'],
                report_id=expected['report_id'], structurally_valid=True, semantic_review_required=True,
                quality_improvement_verified=False, limitations=expected['limitations'])
