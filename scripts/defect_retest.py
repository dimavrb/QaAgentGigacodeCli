"""Bound defect retest scope and evidence checks; no execution or Jira writes."""
import hashlib
import json
from pathlib import Path

from qa_files import read_bytes

OUTCOMES = {'fix_verified', 'defect_reproduced', 'regression_detected', 'inconclusive'}


def text(value, name):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'retest: {name} must be nonempty text')
    return value.strip()


def identifiers(value, name, *, empty=False):
    if (not isinstance(value, list) or (not value and not empty)
            or any(not isinstance(item, str) or not item.strip() for item in value)
            or len(value) != len(set(value))):
        raise ValueError(f'retest: {name} needs unique scenario IDs')
    return value


def local_file(value, base):
    original = Path(base) / text(value, 'evidence path')
    path = original.resolve()
    if '.qa-agent-state' in original.parts or '.qa-agent-state' in path.parts:
        raise ValueError('retest: mutable state cannot serve as evidence')
    if not read_bytes(path):
        raise ValueError('retest: evidence file is empty')
    return str(path)


def load_assignment(path):
    path = Path(path).resolve()
    raw = read_bytes(path)
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError('retest: duplicate JSON key ' + key)
            result[key] = value
        return result
    scope = json.loads(raw, object_pairs_hook=unique)
    if not isinstance(scope, dict) or type(scope.get('schema_version')) is not int or scope['schema_version'] != 1:
        raise ValueError('retest: assignment needs schema_version=1')
    for key in ('task_id', 'defect_id', 'target_environment_id', 'target_product_version'):
        scope[key] = text(scope.get(key), key)
    for key in ('target_environment_id', 'target_product_version'):
        if scope[key].casefold() in {'unknown', 'unverified', 'неизвестно', 'непроверено', 'n/a', 'null'}:
            raise ValueError('retest: target identity must be confirmed before admission')
    original = identifiers(scope.get('original_scenario_ids'), 'original_scenario_ids')
    regression = identifiers(scope.get('regression_scenario_ids'), 'regression_scenario_ids', empty=True)
    if set(original) & set(regression):
        raise ValueError('retest: original and regression scenarios must be disjoint')
    if not regression:
        text(scope.get('regression_omission_reason'), 'regression_omission_reason')
    scope['defect_artifact'] = local_file(scope.get('defect_artifact'), path.parent)
    deployment = scope.get('deployment_evidence')
    if not isinstance(deployment, list) or not deployment:
        raise ValueError('retest: deployment_evidence is required')
    scope['deployment_evidence'] = sorted({local_file(item, path.parent) for item in deployment})
    if (scope['defect_artifact'] == str(path) or str(path) in scope['deployment_evidence']
            or scope['defect_artifact'] in scope['deployment_evidence']):
        raise ValueError('retest: original defect and deployment need separate primary evidence')
    scope['assignment_sha256'] = hashlib.sha256(raw).hexdigest()
    return scope, {str(path), scope['defect_artifact'], *scope['deployment_evidence']}


def check_result(message, base, assignment_path, *, scenario_ids=None, report_path=None):
    scope, inputs = load_assignment(assignment_path)
    if message.get('task_id') != scope['task_id'] or message.get('agent') != 'qa-feature-tester':
        raise ValueError('retest: result identity differs from the assigned executor')
    original, regression = set(scope['original_scenario_ids']), set(scope['regression_scenario_ids'])
    expected = original | regression
    if scenario_ids is not None and set(scenario_ids) != expected:
        raise ValueError('retest: scenario scope differs from the assignment')
    if message.get('event') in ('needs_environment', 'needs_test_data'):
        if 'retest' in message.get('payload', {}):
            raise ValueError('retest: a readiness request cannot claim a retest conclusion')
        return inputs
    if message.get('event') not in ('feature_test_complete', 'blocked'):
        raise ValueError('retest: expected a feature execution report or blocker')
    payload = message.get('payload', {})
    retest = payload.get('retest')
    if not isinstance(retest, dict):
        raise ValueError('retest: payload.retest is required')
    if (retest.get('defect_id') != scope['defect_id']
            or retest.get('assignment_sha256') != scope['assignment_sha256']):
        raise ValueError('retest: defect ID or frozen assignment hash differs')
    if retest.get('outcome') not in OUTCOMES:
        raise ValueError('retest: unknown outcome')
    rows = payload.get('scenario_results')
    if not isinstance(rows, list) or any(not isinstance(row, dict) or not isinstance(row.get('scenario_id'), str) for row in rows):
        raise ValueError('retest: scenario_results must contain objects')
    by_id = {row.get('scenario_id'): row for row in rows}
    if len(by_id) != len(rows) or set(by_id) != expected:
        raise ValueError('retest: result scenario IDs differ from the complete scope')
    artifacts = message.get('artifacts')
    if not isinstance(artifacts, list):
        raise ValueError('retest: artifacts must be a list')
    def refs(values):
        if not isinstance(values, list) or any(not isinstance(value, str) for value in values):
            raise ValueError('retest: evidence references must be a list of strings')
        local = [value.split('#', 1)[0] for value in values if not value.startswith(('http://', 'https://'))]
        if any(not Path(value).is_absolute() for value in local):
            raise ValueError('retest: report evidence paths must be absolute')
        return {local_file(value, base) for value in local}
    registered = refs(artifacts)
    if not inputs <= registered:
        raise ValueError('retest: original defect, scope and deployment evidence must be registered')
    context_only = inputs | ({str(Path(report_path).resolve())} if report_path else set())
    row_refs = {}
    for cid, row in by_id.items():
        row_refs[cid] = refs(row.get('evidence'))
        if not row_refs[cid] <= registered:
            raise ValueError('retest: scenario evidence must be registered')
        if row.get('status') in ('passed', 'failed') and not row_refs[cid] - context_only:
            raise ValueError('retest: historical/context evidence cannot prove a new execution')
    conditions = retest.get('preconditions')
    if not isinstance(conditions, dict) or set(conditions) != original:
        raise ValueError('retest: preconditions must cover every original scenario')
    confirmed = True
    for cid, condition in conditions.items():
        if not isinstance(condition, dict) or condition.get('status') not in ('confirmed', 'unknown', 'not_met'):
            raise ValueError('retest: precondition status must be confirmed/unknown/not_met')
        proof = refs(condition.get('evidence'))
        if not proof <= row_refs[cid] or proof & context_only:
            raise ValueError('retest: preconditions need current scenario evidence')
        if condition['status'] == 'confirmed' and not proof:
            raise ValueError('retest: confirmed preconditions need evidence')
        confirmed = confirmed and condition['status'] == 'confirmed'
    same = set(identifiers(retest.get('same_failure_scenario_ids'), 'same_failure_scenario_ids', empty=True))
    if not same <= original or any(by_id[cid].get('status') != 'failed' for cid in same):
        raise ValueError('retest: same failure must refer to failed original scenarios')
    target_matches = all(row.get('environment_id') == scope['target_environment_id']
                         and row.get('product_version') == scope['target_product_version']
                         for row in rows if row.get('status') in ('passed', 'failed'))
    incomplete = any(row.get('status') not in ('passed', 'failed') for row in rows)
    if not confirmed or not target_matches:
        outcome = 'inconclusive'
    elif same:
        outcome = 'defect_reproduced'
    elif incomplete:
        outcome = 'inconclusive'
    elif all(by_id[cid]['status'] == 'passed' for cid in original):
        outcome = 'regression_detected' if any(by_id[cid]['status'] == 'failed' for cid in regression) else 'fix_verified'
    else:
        outcome = 'inconclusive'
    if retest['outcome'] != outcome:
        raise ValueError(f'retest: outcome must be {outcome} for the observed scope and conditions')
    limitations = retest.get('limitations')
    if not isinstance(limitations, list) or any(not isinstance(item, str) or not item.strip() for item in limitations):
        raise ValueError('retest: limitations must be a list of strings')
    if outcome == 'inconclusive' and not limitations:
        raise ValueError('retest: inconclusive result needs a concrete limitation')
    if outcome == 'fix_verified' and message.get('blockers'):
        raise ValueError('retest: fix_verified cannot have unresolved blockers')
    return registered | inputs
