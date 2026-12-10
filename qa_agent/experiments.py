"""Preregistered reasoning experiments over the existing evidence-gated benchmark."""
from datetime import datetime, timezone
import math
from pathlib import Path
import statistics

from . import reflection as r

require, encode, digest = r.require, r.encode, r.digest
RULE_KEY = 'experience/candidate.md'
CONDITIONS = {'agent_version', 'backend', 'cli_version', 'cli_executable_sha256', 'model'}
PARTITIONS = ('heldout_case_ids', 'counterexample_case_ids', 'control_case_ids')


def read(path):
    return r.decode(r.legacy.files.read_bytes(path))


def fingerprint(path):
    return digest(r.legacy.files.read_bytes(path))


def text(value):
    return isinstance(value, str) and bool(value.strip())


def known(value):
    return text(value) and value.strip().casefold() not in {'unknown', 'unverified', 'none', 'null', 'n/a'}


def timestamp(value):
    require(isinstance(value, str), 'A timestamp is required')
    result = datetime.fromisoformat(value)
    require(result.tzinfo is not None, 'Timestamp needs a timezone')
    return result


def validate_proposal(proposal, suite):
    from qa_contract import ROLE_EVENTS
    require(proposal['role'] in {*ROLE_EVENTS, 'qa-coordinator'}, 'Unknown experiment role')
    require(type(proposal['repeats']) is int and 2 <= proposal['repeats'] <= 20, 'Experiment needs 2..20 repeats')
    require(encode(proposal['configuration']) == encode(dict(self_review=True, check_quality=True, profile_skills=False, max_wall_time='5m')),
            'Unsupported experimental benchmark configuration')
    conditions = proposal['conditions']
    require(isinstance(conditions, dict) and set(conditions) == CONDITIONS
            and all(known(v) for v in conditions.values())
            and r.HEX.fullmatch(conditions['cli_executable_sha256']), 'Complete runtime/model conditions are required')
    applicability = proposal['applicability']
    require(isinstance(applicability, dict) and set(applicability) == {'when', 'unless', 'context'}
            and text(applicability['when']) and text(applicability['unless'])
            and isinstance(applicability['context'], dict) and applicability['context']
            and all(text(k) and known(v) for k, v in applicability['context'].items())
            and not (set(applicability['context']) & CONDITIONS), 'Declare applicability, exclusions and independent context tags')
    objective = proposal['objective']
    require(isinstance(objective, dict) and set(objective) == {'metric', 'min_gain'}
            and objective['metric'] in ('quality', 'capture_seconds', 'input_tokens', 'output_tokens'), 'Unknown experiment objective')
    gain = objective['min_gain']
    require(type(gain) in (int, float) and math.isfinite(gain) and gain > 0, 'min_gain must be positive and finite')
    require(objective['metric'] == 'capture_seconds' or type(gain) is int, 'Pass/token gain must be an integer')
    from run_agent_benchmark import ROLES
    cases = {case['case_id']: case for case in suite['cases']}
    groups = []
    for key in PARTITIONS:
        ids = proposal[key]
        require(isinstance(ids, list) and all(text(cid) for cid in ids)
                and len(set(ids)) == len(ids), 'Invalid experiment partition: ' + key)
        groups.append(set(ids))
    require(len(groups[0]) >= 2 and groups[1] and groups[2]
            and set.union(*groups) == set(cases)
            and sum(map(len, groups)) == len(cases), 'Need disjoint heldout/counterexample/control partitions covering the suite')
    for cid, case in cases.items():
        role = case.get('agent') or ROLES.get(cid) or 'qa-coordinator'
        require((role == proposal['role']) == (cid not in groups[2]), 'Controls must use other roles; target cases must match the lesson role')


def prepare(project, packet):
    from check_benchmark_review import load_suite
    fields = {'pack', 'report', 'finding_id', 'rule', 'suite', 'role', 'repeats',
              'conditions', 'objective', 'applicability', *PARTITIONS}
    require(isinstance(packet, dict) and set(packet) == fields, 'Experiment proposal fields differ')
    pack, report, rule, suite_path = [r.local(project, packet[name]) for name in ('pack', 'report', 'rule', 'suite')]
    r.check(pack, report)
    origin = read(report)
    findings = (origin['assessment'] or {}).get('findings', [])
    finding = next((f for f in findings if f['finding_id'] == packet['finding_id']), None)
    require(finding is not None and text(finding['proposed_change']) and text(finding['verification']),
            'Experiment needs a proposed change and verification from the reflection assessment')
    suite, suite_sha = load_suite(suite_path)
    proposal = {key: packet[key] for key in ('role', 'repeats', 'conditions', 'objective', 'applicability', *PARTITIONS)}
    proposal.update(finding_id=packet['finding_id'], origin_report_id=origin['report_id'],
                    origin_author=origin['assessment']['author']['name'], suite_sha256=suite_sha,
                    configuration=dict(self_review=True, check_quality=True, profile_skills=False, max_wall_time='5m'))
    validate_proposal(proposal, suite)
    require(proposal['conditions']['agent_version'] == (r.legacy.PACKAGE_ROOT / 'VERSION').read_text().strip(),
            'Register experiments against the current package version')
    files = {}
    def copy(name, source):
        raw = r.legacy.files.read_bytes(source)
        files[name] = raw
        require(sum(map(len, files.values())) <= 64 * 1024 * 1024, 'Experiment inputs exceed 64 MiB')
    manifest, _ = r.verify_pack(pack)
    copy('origin/pack.json', pack)
    for name in manifest['files']:
        copy('origin/' + name, pack.parent / name)
    copy('origin/report.json', report)
    copy('origin/report.md', report.with_suffix('.md'))
    copy('rule.md', rule)
    require(len(files['rule.md']) <= 65536 and files['rule.md'].decode('utf-8').strip(), 'Rule must be nonempty UTF-8, at most 64 KiB')
    app = proposal['applicability']
    files['rule.md'] = ('Применять: ' + app['when'] + '\nНе применять: ' + app['unless']
                        + '\nКонтекст: ' + encode(app['context']).decode() + '\n' + files['rule.md'].decode('utf-8')).encode('utf-8')
    require(len(files['rule.md']) <= 65536, 'Scoped rule exceeds 64 KiB')
    copy('suite/suite.json', suite_path)
    for case in suite['cases']:
        require(case['prompt_file'] != 'suite.json', 'Prompt cannot replace suite.json')
        copy('suite/' + case['prompt_file'], suite_path.parent / case['prompt_file'])
    prompt_hashes = [digest(files['suite/' + case['prompt_file']]) for case in suite['cases']]
    require(len(set(prompt_hashes)) == len(prompt_hashes), 'Heldout/control prompts must be distinct')
    body = dict(schema_version=1, kind='qa_improvement_experiment', proposal=proposal,
                files={name: digest(raw) for name, raw in files.items()})
    eid = digest(encode(body))
    root = project / '.qa-agent/artifacts/experiments' / eid
    path = root / 'plan.json'
    with r.legacy.files.project_lock(project):
        if path.exists():
            saved = verify(path, project)[0]
            require(saved['experiment_id'] == eid, 'Experiment registration differs')
        else:
            require(not (root / 'baseline').exists() and not (root / 'candidate').exists(),
                    'Cannot register thresholds after a run exists')
            for name, raw in files.items():
                r.publish(root / name, raw)
            saved = dict(body, experiment_id=eid, registered_at=datetime.now(timezone.utc).isoformat())
            r.publish(path, encode(saved))
        verify(path, project)
    return dict(experiment_id=eid, plan_path=str(path), plan_sha256=fingerprint(path),
                suite_path=str(root / 'suite/suite.json'), baseline_path=str(root / 'baseline'),
                candidate_path=str(root / 'candidate'), automatic_execution=False)


def verify(path, project=None):
    from check_benchmark_review import load_suite
    path = Path(path)
    plan = read(path)
    require(isinstance(plan, dict) and set(plan) == {'schema_version', 'kind', 'proposal', 'files', 'experiment_id', 'registered_at'}
            and type(plan['schema_version']) is int and plan['schema_version'] == 1
            and plan['kind'] == 'qa_improvement_experiment', 'Unsupported experiment plan')
    body = {key: plan[key] for key in ('schema_version', 'kind', 'proposal', 'files')}
    require(plan['experiment_id'] == digest(encode(body)), 'Experiment identity differs')
    timestamp(plan['registered_at'])
    if project is not None:
        require(path == project / '.qa-agent/artifacts/experiments' / plan['experiment_id'] / 'plan.json',
                'Experiment must belong to this project')
    require(isinstance(plan['files'], dict) and 0 < len(plan['files']) <= 2048, 'Invalid experiment file set')
    for name, sha in plan['files'].items():
        relative = Path(name)
        require(not relative.is_absolute() and '..' not in relative.parts and '\\' not in name
                and relative.parts[0] in ('origin', 'suite', 'rule.md'), 'Unsafe experiment input path')
        require(fingerprint(path.parent / name) == sha, 'Frozen experiment input changed: ' + name)
    r.check(path.parent / 'origin/pack.json', path.parent / 'origin/report.json')
    origin = read(path.parent / 'origin/report.json')
    require(origin['report_id'] == plan['proposal']['origin_report_id']
            and origin['assessment'] is not None
            and origin['assessment']['author']['name'] == plan['proposal']['origin_author']
            and any(f['finding_id'] == plan['proposal']['finding_id'] and text(f['proposed_change'])
                    and text(f['verification']) for f in origin['assessment']['findings']), 'Frozen hypothesis differs')
    suite, sha = load_suite(path.parent / 'suite/suite.json')
    require(sha == plan['proposal']['suite_sha256'], 'Experiment suite changed')
    source, _ = r.verify_pack(path.parent / 'origin/pack.json')
    expected = {'rule.md', 'origin/pack.json', 'origin/report.json', 'origin/report.md', 'suite/suite.json'}
    expected.update('origin/' + name for name in source['files'])
    expected.update('suite/' + case['prompt_file'] for case in suite['cases'])
    require(set(plan['files']) == expected, 'Experiment frozen input set differs')
    validate_proposal(plan['proposal'], suite)
    return plan, suite


def benchmark_variant(plan_path, output, suite_sha, repeats, model, arm, configuration):
    plan, suite = verify(plan_path)
    require(arm in ('baseline', 'candidate'), 'Experiment arm must be baseline/candidate')
    require(Path(output).resolve() == Path(plan_path).parent.resolve() / arm,
            'Experiment output must use its reserved arm directory')
    p = plan['proposal']
    require(suite_sha == p['suite_sha256'] and repeats == p['repeats'] and model == p['conditions']['model'],
            'Benchmark differs from the preregistered suite/repeats/model')
    require(encode(configuration) == encode(p['configuration']), 'Benchmark flags differ from the preregistered configuration')
    require(p['conditions']['agent_version'] == (r.legacy.PACKAGE_ROOT / 'VERSION').read_text().strip(), 'Experiment package version differs')
    metadata = dict(experiment_id=plan['experiment_id'], plan_sha256=fingerprint(plan_path), arm=arm,
                    started_at=datetime.now(timezone.utc).isoformat())
    return metadata, (Path(plan_path).parent / 'rule.md').read_text(encoding='utf-8'), set(p['heldout_case_ids'] + p['counterexample_case_ids'])


def comparison_sources(plan_path, calibration, session_id):
    """Use the existing accepted-review/quote/calibration/runtime gates, never a saved verdict."""
    from benchmark_summary import build_summary
    from compare_profile_skills import load_run
    plan, suite = verify(plan_path)
    root = Path(plan_path).parent
    summary = build_summary(root / 'baseline', session_id=session_id, candidate=root / 'candidate',
                            calibration_path=calibration, changed_dimension='experience')
    runs = [load_run(root / arm) for arm in ('baseline', 'candidate')]
    for arm, (_, run, _, records) in zip(('baseline', 'candidate'), runs):
        meta = run.get('experiment')
        require(isinstance(meta, dict) and set(meta) == {'experiment_id', 'plan_sha256', 'arm', 'started_at'}
                and meta['experiment_id'] == plan['experiment_id'] and meta['plan_sha256'] == fingerprint(plan_path)
                and meta['arm'] == arm and timestamp(meta['started_at']) >= timestamp(plan['registered_at']),
                'Run was not captured against this preregistered experiment')
        p = plan['proposal']
        require(run['suite_sha256'] == p['suite_sha256'] and run['repeats'] == p['repeats'], 'Experiment run set differs')
        require(encode({k: run.get(k) for k in p['configuration']}) == encode(p['configuration']), 'Experiment flags differ')
        for key in CONDITIONS - {'model'}:
            require(run.get(key) == p['conditions'][key], 'Experiment runtime condition differs: ' + key)
        require(run.get('model_requested') == p['conditions']['model']
                and all(row['review'].get('model') == p['conditions']['model'] for row in records.values()),
                'Requested/independently reported model differs or is unknown')
    left, right = runs[0][3], runs[1][3]
    require(set(left) == set(right), 'Paired trials differ')
    rule = (root / 'rule.md').read_text(encoding='utf-8')
    targets = set(plan['proposal']['heldout_case_ids'] + plan['proposal']['counterexample_case_ids'])
    for key in left:
        a, b = left[key], right[key]
        extra = {RULE_KEY} if key[1] in targets else set()
        require(set(b['snapshots']) - set(a['snapshots']) == extra
                and not (set(a['snapshots']) - set(b['snapshots'])) and RULE_KEY not in a['snapshots']
                and all(a['snapshots'][name] == b['snapshots'][name] for name in a['snapshots'])
                and (not extra or b['snapshots'][RULE_KEY] == rule), 'A/B changed more than the frozen rule')
        bodies = ['\n\n'.join(f'Источник инструкций: {name}\n{text}' for name, text in row['snapshots'].items()) for row in (a, b)]
        require(a['system'][len(bodies[0]):] == b['system'][len(bodies[1]):], 'Benchmark override changed')
    return summary, runs


def calculate(plan_path, calibration, session_id):
    plan, _ = verify(plan_path)
    summary, runs = comparison_sources(plan_path, calibration, session_id)
    p = plan['proposal']
    left, right = runs[0][3], runs[1][3]
    gates = dict(candidate_passed=summary['candidate']['quality_passed'], controls_passed=True,
                 no_regressions=True, repeated_gain=True, measured=True, target_gain=False)
    gains, changed_cases, trial_gains = [], set(), {}
    for (trial, cid), a in left.items():
        b = right[trial, cid]
        ac = {c['check_id']: c['status'] for c in a['row']['checks']}
        bc = {c['check_id']: c['status'] for c in b['row']['checks']}
        require(set(ac) == set(bc), 'Paired quality criteria differ')
        gates['no_regressions'] &= not any(ac[k] == 'pass' and bc[k] != 'pass' for k in ac)
        if cid in p['control_case_ids']:
            gates['controls_passed'] &= all(ac[k] == bc[k] == 'pass' for k in ac)
        if cid not in p['heldout_case_ids']:
            continue
        metric = p['objective']['metric']
        if metric == 'quality':
            gain = sum(bc[k] == 'pass' for k in bc) - sum(ac[k] == 'pass' for k in ac)
            if gain > 0:
                changed_cases.add(cid)
        else:
            gates['controls_passed'] &= all(ac[k] == bc[k] == 'pass' for k in ac)
            field = 'seconds' if metric == 'capture_seconds' else metric
            values = [row['row'].get(field) for row in (a, b)]
            if any(type(v) not in (int, float) or not math.isfinite(v) or v < 0 for v in values):
                gates['measured'] = False
                continue
            gain = values[0] - values[1]
        gains.append(gain)
        trial_gains.setdefault(trial, []).append(gain)
    metric = p['objective']['metric']
    observed = sum(gains) if metric == 'quality' else statistics.mean(gains) if gains and gates['measured'] else None
    gates['repeated_gain'] = len(trial_gains) == p['repeats'] and all(sum(v) > 0 for v in trial_gains.values())
    gates['target_gain'] = observed is not None and observed >= p['objective']['min_gain']
    if metric == 'quality':
        gates['target_gain'] &= (len(changed_cases) >= 2 and summary['comparison']['verdict'] == 'candidate_higher'
                                 and observed > summary['calibration']['threshold_passes'])
    else:
        gates['controls_passed'] &= summary['baseline']['quality_passed']
    live = summary['baseline']['measurement_kind'] == summary['candidate']['measurement_kind'] == 'live'
    status = ('inconclusive' if not gates['measured'] else 'rejected' if not all(gates.values())
              else 'fixture_only' if not live else 'eligible_for_review')
    hashes = dict(summary['source_hashes'])
    hashes.update({str(plan_path): fingerprint(plan_path), str(calibration): fingerprint(calibration)})
    for name, sha in plan['files'].items():
        hashes[str(Path(plan_path).parent / name)] = sha
    require(all(fingerprint(Path(path)) == sha for path, sha in hashes.items()), 'Experiment evidence changed during evaluation')
    report = dict(schema_version=1, kind='qa_improvement_evaluation', experiment_id=plan['experiment_id'],
                  plan_sha256=fingerprint(plan_path), calibration=str(calibration), session_id=session_id,
                  status=status, eligible_for_review=status == 'eligible_for_review', gates=gates,
                  objective=p['objective'], observed_gain=observed, trial_gains={str(k): v for k, v in trial_gains.items()},
                  evidence_summary=summary, source_hashes=hashes, scope='reasoning_only',
                  semantic_review_required=True, automatic_application=False)
    report['evaluation_id'] = digest(encode(report))
    return report


def evaluate(plan_path, calibration, session_id):
    report = calculate(plan_path, calibration, session_id)
    path = Path(plan_path).parent / 'evaluations' / report['evaluation_id'] / 'evaluation.json'
    r.publish(path, encode(report))
    return dict(experiment_id=report['experiment_id'], evaluation_path=str(path),
                evaluation_id=report['evaluation_id'], status=report['status'],
                eligible_for_review=report['eligible_for_review'], observed_gain=report['observed_gain'])


def check(plan_path, report_path):
    saved = read(report_path)
    expected = calculate(plan_path, Path(saved['calibration']), saved['session_id'])
    require(encode(saved) == encode(expected), 'Experiment report differs from recalculated primary evidence')
    require(Path(report_path) == Path(plan_path).parent / 'evaluations' / expected['evaluation_id'] / 'evaluation.json',
            'Evaluation must use its experiment-owned artifact path')
    return expected
