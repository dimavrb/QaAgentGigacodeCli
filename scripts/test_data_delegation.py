#!/usr/bin/env python3
"""Route test-data work and relay validated receipts without exposing datasets.

No application calls, data writes or independent acceptance of reported facts.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from data_readiness import check_result, load_assignment
from qa_contract import parse_message, validate_message
from qa_files import read_bytes

ROOT = Path(__file__).resolve().parents[1]
ROLE = 'qa-test-data-builder'
ENTRY = '.gigacode/skills/qa-test-data/SKILL.md'
WORKFLOW = '.gigacode/skills/qa-test-data/references/workflow.md'
INSTRUCTIONS = (ENTRY, WORKFLOW)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def route(source, *, task_id, request_id, project_root, data_assignment):
    """Return routing metadata, not a complete registry assignment or tool grant."""
    source, project = Path(source).resolve(), Path(project_root).resolve()
    scope_path = Path(data_assignment).resolve()
    require(source.is_file(), 'source artifact is missing')
    require(project.is_dir(), 'project_root must be an existing directory')
    require(isinstance(request_id, str) and request_id.strip(), 'request_id required')
    scope, inputs = load_assignment(scope_path)
    require(scope['task_id'] == task_id, 'data assignment belongs to another task')
    return dict(agent=ROLE, task_id=task_id, request_id=request_id,
                project_root=str(project), package_root=str(ROOT),
                package_version=(ROOT / 'VERSION').read_text().strip(),
                inputs=sorted(inputs | {str(source)}), skill=ENTRY,
                data_assignment=str(scope_path), data_checks_required=True,
                scenario_ids=scope['scenario_ids'])


def relay(result_path, *, task_id, request_id, data_assignment=None):
    """Validate identity and readiness claims; leave full evidence for review."""
    path = Path(result_path).resolve()
    raw = read_bytes(path)
    message, _ = parse_message(raw.decode('utf-8'))
    scope = None
    if data_assignment is not None:
        scope, _ = load_assignment(data_assignment)
        require(scope['task_id'] == task_id, 'data assignment belongs to another task')
    errors = validate_message(message, task_id, request_id, ROLE,
                              scope['scenario_ids'] if scope else None)
    require(not errors, '; '.join(errors))
    if scope is not None:
        check_result(message, path.parent, data_assignment, path)
    else:
        require(message['event'] == 'blocked'
                and 'data_assignment_sha256' not in message['payload'],
                'data readiness requires independent data_assignment')
    payload = message['payload']
    ready = payload.get('scenario_ids', []) if message['event'] != 'blocked' else []
    return dict(agent=ROLE, task_id=task_id, request_id=request_id,
                event=message['event'], result_path=str(path),
                result_sha256=hashlib.sha256(raw).hexdigest(),
                scenario_ids=ready,
                blocked_scenarios=[sid for sid in scope['scenario_ids'] if sid not in ready] if scope else [],
                next_action='independent coordinator review; receipt is not acceptance')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    routing = sub.add_parser('route')
    routing.add_argument('--source', required=True, type=Path)
    routing.add_argument('--project-root', required=True, type=Path)
    routing.add_argument('--data-assignment', required=True, type=Path)
    receipt = sub.add_parser('relay')
    receipt.add_argument('--result', required=True, type=Path)
    receipt.add_argument('--data-assignment', type=Path)
    for command in (routing, receipt):
        command.add_argument('--task-id', required=True)
        command.add_argument('--request-id', required=True)
    args = parser.parse_args()
    try:
        if args.command == 'route':
            value = route(args.source, task_id=args.task_id, request_id=args.request_id,
                          project_root=args.project_root, data_assignment=args.data_assignment)
        else:
            value = relay(args.result, task_id=args.task_id, request_id=args.request_id,
                          data_assignment=args.data_assignment)
        print(json.dumps(value, ensure_ascii=False))
        return 0
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(json.dumps(dict(status='blocked', error=str(exc)), ensure_ascii=False))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
