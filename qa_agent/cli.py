"""Command line frontend to the shared application API."""
import argparse
import json
from pathlib import Path

from . import _compat as legacy
from .application import APIError, TaskAPI
from .capabilities import inspect_runtime


def read_packet(path):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError('Duplicate JSON key: ' + key)
            result[key] = value
        return result
    def invalid(value):
        raise ValueError('Invalid JSON constant: ' + value)
    return json.loads(legacy.files.read_bytes(Path(path).resolve()),
                      object_pairs_hook=unique, parse_constant=invalid)


class CLIParser(argparse.ArgumentParser):
    def error(self, message):
        raise APIError('invalid_arguments', message)


def parser():
    root = CLIParser(description=__doc__)
    root.add_argument('--version', action='version',
                      version=(legacy.PACKAGE_ROOT / 'VERSION').read_text(encoding='utf-8').strip())
    root.add_argument('--project-root', type=Path, default=Path.cwd())
    families = root.add_subparsers(dest='family', required=True)
    tasks = families.add_parser('task').add_subparsers(dest='action', required=True)
    opening = tasks.add_parser('open')
    opening.add_argument('--title', required=True)
    opening.add_argument('--criteria', type=Path, required=True)
    listing = tasks.add_parser('list')
    listing.add_argument('--include-completed', action='store_true')
    listing.add_argument('--limit', type=int, default=20)
    listing.add_argument('--offset', type=int, default=0)
    showing = tasks.add_parser('show')
    showing.add_argument('--task-id', required=True)
    assessing = tasks.add_parser('assess')
    assessing.add_argument('--input', type=Path, required=True)
    completing = tasks.add_parser('complete')
    completing.add_argument('--outcome', required=True)
    completing.add_argument('--decision', required=True)
    preparing = families.add_parser('assignment').add_subparsers(dest='action', required=True).add_parser('prepare')
    preparing.add_argument('--input', type=Path, required=True)
    preparing.add_argument('--output', type=Path)
    submitting = families.add_parser('result').add_subparsers(dest='action', required=True).add_parser('submit')
    submitting.add_argument('--request-id', required=True)
    reviewing = families.add_parser('review').add_subparsers(dest='action', required=True).add_parser('record')
    reviewing.add_argument('--request-id', required=True)
    reviewing.add_argument('--decision', required=True)
    reviewing.add_argument('--passed', action=argparse.BooleanOptionalAction, required=True)
    for command in (opening, assessing, completing, preparing, submitting, reviewing):
        command.add_argument('--task-id', required=True)
        command.add_argument('--command-id', required=True)
        if command is not opening:
            command.add_argument('--expected-revision', type=int, required=True)
    inspecting = families.add_parser('runtime').add_subparsers(dest='action', required=True).add_parser('inspect')
    inspecting.add_argument('--cli')
    inspecting.add_argument('--runtime-config', type=Path)
    inspecting.add_argument('--output', type=Path)
    reflections = families.add_parser('reflection').add_subparsers(dest='action', required=True)
    capturing = reflections.add_parser('prepare')
    capturing.add_argument('--task-id', required=True)
    capturing.add_argument('--execution-state', type=Path)
    capturing.add_argument('--failure-journal', type=Path)
    analyzing = reflections.add_parser('analyze')
    analyzing.add_argument('--pack', type=Path, required=True)
    analyzing.add_argument('--assessment', type=Path)
    checking = reflections.add_parser('check')
    checking.add_argument('--pack', type=Path, required=True)
    checking.add_argument('--report', type=Path, required=True)
    experiments = families.add_parser('experiment').add_subparsers(dest='action', required=True)
    experiments.add_parser('prepare').add_argument('--input', type=Path, required=True)
    evaluating = experiments.add_parser('evaluate')
    evaluating.add_argument('--plan', type=Path, required=True)
    evaluating.add_argument('--calibration', type=Path, required=True)
    evaluating.add_argument('--session-id', required=True)
    verifying = experiments.add_parser('check')
    verifying.add_argument('--plan', type=Path, required=True)
    verifying.add_argument('--report', type=Path, required=True)
    lessons = families.add_parser('lesson').add_subparsers(dest='action', required=True)
    lessons.add_parser('propose').add_argument('--plan', type=Path, required=True)
    lessons.add_parser('list')
    lessons.add_parser('show').add_argument('--lesson-id', required=True)
    finding = lessons.add_parser('find')
    finding.add_argument('--role', required=True)
    finding.add_argument('--context', type=Path, required=True)
    finding.add_argument('--limit', type=int, default=5)
    deciding = lessons.add_parser('decide')
    deciding.add_argument('--evaluation', type=Path, required=True)
    deciding.add_argument('--review', type=Path, required=True)
    retiring = lessons.add_parser('retire')
    retiring.add_argument('--input', type=Path, required=True)
    for command in (deciding, retiring):
        command.add_argument('--lesson-id', required=True)
        command.add_argument('--command-id', required=True)
        command.add_argument('--expected-revision', type=int, required=True)
    return root


def main(argv=None):
    try:
        args = parser().parse_args(argv)
        operation = args.family + ' ' + args.action
        if operation == 'runtime inspect':
            report = inspect_runtime(executable=args.cli, config=args.runtime_config)
            if args.output is not None:
                data = json.dumps(report, ensure_ascii=False, indent=2) + '\n'
                if not legacy.files.atomic_bytes(args.output.resolve(), data.encode('utf-8'), replace=False):
                    raise APIError('output_exists', 'Capability report already exists; choose a new path')
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 2  # Inventory alone can never admit the production runtime.
        api = TaskAPI(args.project_root.resolve())
        if args.family == 'experiment':
            if args.action == 'prepare':
                proposal = read_packet(args.input)
                if isinstance(proposal, dict):
                    for field in ('pack', 'report', 'rule', 'suite'):
                        if isinstance(proposal.get(field), str):
                            proposal[field] = str(args.input.absolute().parent / proposal[field])
                packet = dict(proposal=proposal)
            else:
                packet = dict(plan=str(args.plan))
                packet.update(dict(calibration=str(args.calibration), session_id=args.session_id)
                              if args.action == 'evaluate' else dict(report=str(args.report)))
        elif args.family == 'lesson':
            if args.action == 'list':
                packet = {}
            elif args.action == 'propose':
                packet = dict(plan=str(args.plan))
            elif args.action == 'find':
                packet = dict(role=args.role, context=read_packet(args.context), limit=args.limit)
            else:
                packet = dict(lesson_id=args.lesson_id)
                if args.action == 'decide':
                    packet.update(evaluation=str(args.evaluation), review=str(args.review))
                elif args.action == 'retire':
                    packet['notice'] = read_packet(args.input)
        elif args.family == 'reflection':
            fields = ('task_id', 'execution_state', 'failure_journal') if args.action == 'prepare' else (
                ('pack', 'assessment') if args.action == 'analyze' else ('pack', 'report'))
            packet = {key: str(getattr(args, key)) for key in fields if getattr(args, key, None) is not None}
        elif operation == 'task list':
            packet = dict(include_completed=args.include_completed, limit=args.limit, offset=args.offset)
        else:
            packet = dict(task_id=args.task_id)
            if operation == 'task open':
                packet.update(title=args.title, criteria=read_packet(args.criteria))
            elif operation == 'assignment prepare':
                packet.update(assignment=read_packet(args.input), base=str(args.input.resolve().parent))
                if args.output is not None:
                    packet['output'] = str(args.output.absolute())
            elif operation == 'task assess':
                packet.update(packet=read_packet(args.input), base=str(args.input.resolve().parent))
            elif operation == 'task complete':
                packet.update(outcome=args.outcome, decision=args.decision)
            elif operation in ('result submit', 'review record'):
                packet['request_id'] = args.request_id
                if operation == 'review record':
                    packet.update(decision=args.decision, passed=args.passed)
        result = api.execute(operation, packet, command_id=getattr(args, 'command_id', None),
                             expected_revision=getattr(args, 'expected_revision', None))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except APIError as exc:
        print(json.dumps(exc.response(), ensure_ascii=False, indent=2))
        return 2
    except (OSError, ValueError, TypeError, KeyError, RecursionError) as exc:
        print(json.dumps(APIError('invalid_request', str(exc)).response(), ensure_ascii=False, indent=2))
        return 2
