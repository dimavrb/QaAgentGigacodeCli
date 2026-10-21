"""Attempt and cycle telemetry. Unknown usage is never inferred from text size."""
import json
import math
from pathlib import Path


def context(system, prompt, snapshots, limit):
    raw=json.dumps(prompt,ensure_ascii=False)
    total=len(system)+len(raw)
    return dict(unit='Unicode characters, not tokens',system_characters=len(system),prompt_characters=len(raw),
                explicit_characters=total,max_context_characters=limit,budget_exceeded=total>limit,
                components={name:len(json.dumps(value,ensure_ascii=False)) for name,value in prompt.items()},
                documents={name:len(text) for name,text in snapshots.items()})


def usage(envelope):
    if not isinstance(envelope,dict) or not isinstance(envelope.get('usage'),dict): return None,None
    reported=envelope['usage']
    def get(*names):
        for name in names:
            value=reported.get(name)
            if type(value) is int and value>=0: return value
        return None
    return get('input_tokens','prompt_tokens'),get('output_tokens','completion_tokens')


def extra_usage(envelope):
    reported = envelope.get('usage') if isinstance(envelope.get('usage'), dict) else {}
    stats = envelope.get('stats') if isinstance(envelope.get('stats'), dict) else {}
    details = reported.get('input_tokens_details')
    details = details if isinstance(details, dict) else {}
    def count(*values):
        return next((value for value in values if type(value) is int and value >= 0), None)
    return dict(cache_read_tokens=count(reported.get('cache_read_tokens'), reported.get('cache_read_input_tokens'),
                                       details.get('cached_tokens')),
                cache_write_tokens=count(reported.get('cache_write_tokens'), reported.get('cache_creation_input_tokens')),
                request_count=count(reported.get('request_count'), stats.get('request_count')))


def finish(directory, *, backend, exit_code, category, duration_seconds, correlation=None, started_epoch=None, finished_epoch=None,
           segment_id='initial'):
    import task_exchange as exchange
    directory=Path(directory)
    envelope={}; stdout=directory/'stdout.json'
    if stdout.exists():
        try:
            value=json.loads(stdout.read_text())
            if isinstance(value,list):
                value=value[-1] if value and isinstance(value[-1],dict) and value[-1].get('type')=='result' else {}
            if isinstance(value,dict): envelope=value
        except (ValueError,UnicodeError): pass
    it,ot=usage(envelope)
    ctx=directory/'context-metrics.json'
    metrics=dict(schema_version=1,backend=backend,exit_code=exit_code,category=category,duration_seconds=duration_seconds,
                 context=exchange.read_json(ctx) if ctx.exists() else None,
                 input_tokens=it,output_tokens=ot,reported_usage=envelope.get('usage') if isinstance(envelope.get('usage'),dict) else None,
                 reported_stats=envelope.get('stats') if isinstance(envelope.get('stats'),dict) else None)
    if correlation is not None:
        metrics['correlation'] = correlation
        metrics['started_epoch'] = started_epoch
        metrics['finished_epoch'] = finished_epoch
    metrics.update(extra_usage(envelope), segment_id=segment_id)
    exchange.atomic_write(directory/'metrics.json',metrics)
    exchange.atomic_write(directory/'meta.json', dict(metrics, kind='qa-agent-attempt-metrics',
        agentId=(correlation or {}).get('attempt_id'), client_agent_id=None,
        tool_events_path=str(directory/'tool-events.jsonl') if (directory/'tool-events.jsonl').exists() else None))
    return metrics


def aggregate(states, *, include_segments=True):
    """Include every reserved attempt, including failures/cancellation; do not impute missing runs."""
    total=dict(attempts=0,measured_context_attempts=0,known_explicit_characters=0,explicit_characters=None,complete_context=False,measured_usage_attempts=0,
               known_input_tokens=0,known_output_tokens=0,measured_duration_seconds=0.0,measured_duration_attempts=0,
               duration_seconds=None,input_tokens=None,output_tokens=None,complete_usage=False)
    extras = ('cache_read_tokens', 'cache_write_tokens', 'request_count')
    groups = {}
    for name in extras:
        total.update({name: None, 'known_' + name: 0, 'measured_' + name + '_attempts': 0})
    for state in states:
        for row in state['steps'].values():
            for attempt in row['attempts']:
                total['attempts']+=1
                path=Path(attempt['run_dir'])/'metrics.json'
                value = {}
                if path.exists():
                    try: value=json.loads(path.read_text())
                    except (ValueError,OSError): pass
                if not isinstance(value, dict): value = {}
                segment = attempt.get('segment_id', value.get('segment_id', 'unknown'))
                groups.setdefault(segment, []).append(attempt)
                if not value: continue
                duration = value.get('duration_seconds')
                if type(duration) in (int, float) and math.isfinite(duration) and duration >= 0:
                    total['measured_duration_seconds'] += duration
                    total['measured_duration_attempts'] += 1
                if value.get('context'):
                    total['measured_context_attempts']+=1
                    total['known_explicit_characters']+=value['context']['explicit_characters']
                if value.get('input_tokens') is not None: total['known_input_tokens']+=value['input_tokens']
                if value.get('output_tokens') is not None: total['known_output_tokens']+=value['output_tokens']
                if value.get('input_tokens') is not None and value.get('output_tokens') is not None:
                    total['measured_usage_attempts']+=1
                for name in extras:
                    counter = value.get(name)
                    if type(counter) is int and counter >= 0:
                        total['known_' + name] += counter
                        total['measured_' + name + '_attempts'] += 1
    total['complete_context']=bool(total['attempts']) and total['measured_context_attempts']==total['attempts']
    if total['complete_context']: total['explicit_characters']=total['known_explicit_characters']
    total['complete_usage']=bool(total['attempts']) and total['measured_usage_attempts']==total['attempts']
    if total['complete_usage']:
        total['input_tokens']=total['known_input_tokens'];total['output_tokens']=total['known_output_tokens']
    for name in extras:
        if total['attempts'] and total['measured_' + name + '_attempts'] == total['attempts']:
            total[name] = total['known_' + name]
    if total['attempts'] and total['measured_duration_attempts'] == total['attempts']:
        total['duration_seconds'] = total['measured_duration_seconds']
    if include_segments:
        total['segments'] = {name: aggregate([dict(steps={'segment': dict(attempts=attempts)})], include_segments=False)
                             for name, attempts in groups.items()}
    return total


def save_run_meta(path):
    """Refresh only current managed-run metadata, under the execution lock."""
    import task_exchange as exchange
    with exchange.locked(path) as target:
        state = exchange.read_json(target)
        directory = target.parent / (target.name + '.runs')
        directory.mkdir(exist_ok=True)
        exchange.atomic_write(directory/'meta.json', dict(schema_version=1, kind='qa-agent-run-metrics',
            task_id=state['task_id'], revision=state['revision'], updated_at=exchange.now(),
            metrics=aggregate([state])))
