"""Local MCP lifecycle metadata, without tool arguments or response bodies."""
import fcntl
import json
import os
from pathlib import Path

from task_exchange import now


def append(path, event, **fields):
    if path is None:
        return
    with Path(path).open('a', encoding='utf-8') as stream:
        os.chmod(path, 0o600)
        fcntl.flock(stream, fcntl.LOCK_EX)
        stream.write(json.dumps(dict(event=event, observed_at=now(), **fields), ensure_ascii=False) + '\n')
        stream.flush()
        os.fsync(stream.fileno())


def failure_context(path, agent_id):
    """Report only observed failures/open calls; absence is unknown, not success."""
    result = dict(agentId=agent_id, callId=None, tool=None, tool_status='unknown')
    if not Path(path).exists():
        return result
    calls = {}
    try:
        lines = Path(path).read_text(encoding='utf-8').splitlines()
    except (OSError, UnicodeError):
        return dict(result, telemetry_error='unreadable')
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue  # A killed writer may leave an incomplete final line.
        if (not isinstance(row, dict) or type(row.get('callId')) not in (str, int)
                or row.get('agentId') != agent_id):
            continue
        calls[row['callId']] = row
    failed = [row for row in calls.values() if row.get('event') in ('tool_start', 'tool_timeout', 'tool_error')]
    if failed:
        row = failed[-1]
        result.update(callId=row['callId'], tool=row.get('tool') or row.get('method'),
                      tool_status='interrupted' if row['event'] == 'tool_start' else row['event'])
    return result


def describe(context):
    return 'agentId={agentId}, callId={callId}, tool={tool}, tool_status={tool_status}'.format(**context)
