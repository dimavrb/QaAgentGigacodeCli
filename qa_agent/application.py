"""Project-scoped command API over the existing admission and acceptance rules."""
import copy
import hashlib
import json
from pathlib import Path
import subprocess

from . import _compat as legacy


class APIError(ValueError):
    def __init__(self, code, message, **details):
        super().__init__(message)
        self.code, self.details = code, details

    def response(self):
        return dict(schema_version=1, status='error', code=self.code,
                    message=str(self), **self.details)


OPERATIONS = {
    'task open': ({'task_id', 'title', 'criteria'}, set()),
    'task list': (set(), {'include_completed', 'limit', 'offset'}),
    'task show': ({'task_id'}, set()),
    'assignment prepare': ({'task_id', 'assignment'}, {'base', 'output'}),
    'result submit': ({'task_id', 'request_id'}, set()),
    'review record': ({'task_id', 'request_id', 'decision', 'passed'}, set()),
    'task assess': ({'task_id', 'packet'}, {'base'}),
    'task complete': ({'task_id', 'outcome', 'decision'}, set()),
    'reflection prepare': ({'task_id'}, {'execution_state', 'failure_journal'}),
    'reflection analyze': ({'pack'}, {'assessment'}),
    'reflection check': ({'pack', 'report'}, set()),
    'experiment prepare': ({'proposal'}, set()),
    'experiment evaluate': ({'plan', 'calibration', 'session_id'}, set()),
    'experiment check': ({'plan', 'report'}, set()),
    'lesson propose': ({'plan'}, set()),
    'lesson show': ({'lesson_id'}, set()),
    'lesson list': (set(), set()),
    'lesson find': ({'role', 'context'}, {'limit'}),
    'lesson decide': ({'lesson_id', 'evaluation', 'review'}, set()),
    'lesson retire': ({'lesson_id', 'notice'}, set()),
}
READ_ONLY = {'task list', 'task show'}
REFLECTION_OPERATIONS = {'reflection prepare', 'reflection analyze', 'reflection check'}


class TaskAPI:
    def __init__(self, project_root):
        self.project = legacy.tasks.project_path(project_root)

    def execute(self, operation, arguments, *, command_id=None, expected_revision=None):
        try:
            return self._execute(operation, arguments, command_id, expected_revision)
        except APIError:
            raise
        except legacy.exchange.CommandConflict as exc:
            raise APIError('command_conflict', str(exc)) from exc
        except legacy.exchange.RevisionConflict as exc:
            raise APIError('revision_conflict', str(exc), next_actions=['lesson show' if operation.startswith('lesson ') else 'task show']) from exc
        except subprocess.TimeoutExpired as exc:
            raise APIError('validation_unavailable', str(exc)) from exc
        except OSError as exc:
            raise APIError('filesystem_error', str(exc)) from exc
        except (ValueError, TypeError, KeyError, RecursionError) as exc:
            raise APIError('invalid_request', str(exc)) from exc

    def _state_path(self, task_id):
        info = legacy.project.package_info()
        binding = legacy.project.read_binding(self.project / legacy.project.CONFIG, self.project)
        if (binding['package_root'] != info['package_root']
                or binding['package_version'] != info['package_version']):
            raise APIError('binding_mismatch', 'Run /qa:init for the installed package before changing a task')
        detail = legacy.tasks.task_get(self.project, task_id)
        if detail['warnings']:
            raise APIError('incomplete_discovery', 'Resolve task discovery warnings before changing a task',
                           warnings=detail['warnings'])
        target = self.project / legacy.tasks.TASKS / task_id / 'task.json'
        if detail['task']['state_path'] != str(target):
            raise APIError('nonstandard_task_path', 'Use the legacy CLI for a registry outside its standard directory')
        return target

    def _execute(self, operation, arguments, command_id, expected_revision):
        if operation not in OPERATIONS:
            raise APIError('unsupported_operation', 'Operation is not implemented in this API version')
        required, optional = OPERATIONS[operation]
        if not isinstance(arguments, dict) or set(arguments) - required - optional or required - set(arguments):
            raise APIError('invalid_request', 'Missing or unexpected operation arguments')
        args = copy.deepcopy(arguments)
        if operation.startswith(('experiment ', 'lesson ')):
            from . import experiments, lessons, reflection
            transition = operation in ('lesson decide', 'lesson retire')
            if transition:
                reflection.require(type(expected_revision) is int and expected_revision > 0
                                   and experiments.text(command_id), 'Lesson transitions require command_id and expected_revision')
            elif command_id is not None or expected_revision is not None:
                raise APIError('invalid_request', 'This operation does not accept command metadata')
            if operation == 'experiment prepare':
                result = experiments.prepare(self.project, args['proposal'])
            elif operation.startswith('experiment ') or operation == 'lesson propose':
                plan = reflection.local(self.project, args['plan'])
                experiments.verify(plan, self.project)
                if operation == 'experiment evaluate':
                    result = experiments.evaluate(plan, reflection.local(self.project, args['calibration']), args['session_id'])
                elif operation == 'experiment check':
                    report = experiments.check(plan, reflection.local(self.project, args['report']))
                    result = dict(experiment_id=report['experiment_id'], status=report['status'],
                                  evaluation_id=report['evaluation_id'], eligible_for_review=report['eligible_for_review'])
                else:
                    result = lessons.propose(self.project, plan)
            elif operation == 'lesson list':
                result = lessons.listing(self.project)
            elif operation == 'lesson show':
                result = lessons.summary(lessons.load(self.project, args['lesson_id']))
            elif operation == 'lesson find':
                result = lessons.find(self.project, args['role'], args['context'], args.get('limit', 5))
            elif operation == 'lesson decide':
                result = lessons.decide(self.project, args['lesson_id'], reflection.local(self.project, args['evaluation']),
                                        reflection.local(self.project, args['review']), command_id, expected_revision)
            else:
                result = lessons.retire(self.project, args['lesson_id'], args['notice'], command_id, expected_revision)
            return self._envelope(operation, result)
        if operation in REFLECTION_OPERATIONS:
            from . import reflection
            if command_id is not None or expected_revision is not None:
                raise APIError('invalid_request', 'Reflection uses content-addressed artifacts, not task mutations')
            if operation == 'reflection prepare':
                result = reflection.prepare(self.project, **args)
            else:
                pack = reflection.local(self.project, args['pack'])
                manifest, _ = reflection.verify_pack(pack)
                task_id = legacy.tasks.identifier(manifest['task_id'])
                expected = self.project / '.qa-agent/artifacts' / task_id / 'reflections' / manifest['snapshot_id'] / 'pack.json'
                if pack != expected:
                    raise APIError('invalid_request', 'Reflection pack must belong to this project and snapshot')
                if operation == 'reflection analyze':
                    assessment = reflection.local(self.project, args['assessment']) if 'assessment' in args else None
                    result = reflection.analyze(pack, assessment)
                else:
                    result = reflection.check(pack, reflection.local(self.project, args['report']))
            return self._envelope(operation, result)
        if operation in READ_ONLY:
            if command_id is not None or expected_revision is not None:
                raise APIError('invalid_request', 'Read-only operations do not accept command metadata')
            if operation == 'task list':
                if 'include_completed' in args and type(args['include_completed']) is not bool:
                    raise APIError('invalid_request', 'include_completed must be a boolean')
                result = legacy.tasks.tasks_list(self.project, **args)
            else:
                result = legacy.tasks.task_get(self.project, args['task_id'])
            return self._envelope(operation, result)
        task_id = legacy.tasks.identifier(args['task_id'])
        if task_id != args['task_id']:
            raise APIError('invalid_request', 'task_id must not contain surrounding whitespace')
        if operation == 'task open':
            if expected_revision is not None:
                raise APIError('invalid_request', 'task open has no expected_revision')
        elif type(expected_revision) is not int or expected_revision < 1:
            raise APIError('invalid_request', 'expected_revision must be a positive integer')
        if operation == 'assignment prepare':
            if not isinstance(args['assignment'], dict):
                raise APIError('invalid_request', 'assignment must be an object')
            rid = legacy.tasks.identifier(args['assignment'].get('request_id'))
            args['base'] = str((self.project / args.get('base', '.')).resolve())
            args['output'] = str((self.project / args.get('output', Path('.qa-agent/artifacts') /
                                        task_id / 'handoffs' / (rid + '.json'))).absolute())
        elif operation == 'task assess':
            base = (self.project / args.get('base', '.')).resolve()
            args['base'] = str(base)
            packet = args['packet']
            if not isinstance(packet, dict):
                raise APIError('invalid_request', 'packet must be an object')
            for item in packet.get('assessments', []):
                if isinstance(item, dict) and isinstance(item.get('evidence'), list):
                    item['evidence'] = [str((base / p).resolve()) for p in item['evidence']]
        elif operation == 'review record' and type(args['passed']) is not bool:
            raise APIError('invalid_request', 'passed must be a boolean')
        command = legacy.exchange.command_metadata(command_id, operation, args)
        if operation == 'task open':
            created = legacy.creator.task_create(str(self.project), task_id, args['title'],
                                                 args['criteria'], command=command)
            reply = created['command_receipt']
        else:
            path = self._state_path(task_id)
            if operation == 'assignment prepare':
                reply = legacy.exchange.prepare_assignment(path, args['assignment'], args['base'],
                    expected_revision, output_path=args['output'], command=command)
                reply = self._publish_handoff(reply, args['output'], command_id)
            elif operation == 'result submit':
                reply = legacy.exchange.submit_result(path, args['request_id'], expected_revision, command=command)
            elif operation == 'review record':
                reply = legacy.exchange.review_result(path, args['request_id'], args['decision'], args['passed'],
                    expected_revision, command=command, publish_presentation=False)
            elif operation == 'task assess':
                reply = legacy.exchange.assess_criteria(path, args['packet'], expected_revision, command=command)
            else:
                reply = legacy.exchange.finish_task(path, args['outcome'], args['decision'],
                                                    expected_revision, command=command)
        return self._envelope(operation, reply['result'], revision=reply['revision'])

    @staticmethod
    def _publish_handoff(reply, output, command_id):
        data = (json.dumps(reply, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
        try:
            if not legacy.files.atomic_bytes(output, data, replace=False):
                if legacy.files.read_bytes(output) != data:
                    raise ValueError('Handoff path already contains different bytes; nothing was overwritten')
        except (OSError, ValueError) as exc:
            raise APIError('handoff_publication_failed', str(exc), command_committed=True,
                           command_id=command_id, revision=reply['revision'],
                           next_actions=['task show', 'repeat_same_command']) from exc
        handoff = reply['result']
        return dict(revision=reply['revision'], result=dict(task_id=handoff['task_id'],
                    request_id=handoff['assignment']['request_id'], status='dispatching',
                    handoff_path=output, handoff_sha256=hashlib.sha256(data).hexdigest(),
                    registry_revision=reply['revision']))

    @staticmethod
    def _envelope(operation, result, **metadata):
        return dict(schema_version=1, status='ok', operation=operation,
                    production_ready=False, result=result, **metadata)
