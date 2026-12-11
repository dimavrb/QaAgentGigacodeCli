#!/usr/bin/env python3
"""Persist browser environment settings and credential references, never credentials."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
from urllib.parse import urlsplit

from qa_files import atomic_text, directory, project_lock, read_bytes

ROOT = Path(__file__).resolve().parents[1]
REFERENCE = '.gigacode/skills/qa-browser-repro/references/project-profile.md'
ENV_ID = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}')
MAXIMUM = 256 * 1024


def require(condition, message):
    if not condition:
        raise ValueError(message)


def text(value):
    return (isinstance(value, str) and 0 < len(value) <= 4096
            and value == value.strip() and not any(ord(c) < 32 for c in value))


def absolute(value):
    return text(value) and Path(value).is_absolute()


def unique(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, 'duplicate profile field')
        result[key] = value
    return result


def decode(raw):
    return json.loads(raw, object_pairs_hook=unique)


def validate(value, project):
    fields = {'schema_version', 'project_root', 'environment_id', 'base_url',
              'accounts', 'browser_pool_path'}
    require(isinstance(value, dict) and set(value) == fields, 'unexpected or missing profile fields')
    require(type(value['schema_version']) is int and value['schema_version'] == 1, 'unsupported profile schema')
    require(value['project_root'] == str(project), 'profile belongs to another project')
    require(isinstance(value['environment_id'], str) and ENV_ID.fullmatch(value['environment_id']),
            'invalid environment_id')
    require(text(value['base_url']), 'base_url required')
    url = urlsplit(value['base_url'])
    url.port  # Reject malformed/out-of-range ports before persisting a target.
    require(url.scheme in ('http', 'https') and url.hostname and url.username is None
            and url.password is None and not url.query and not url.fragment,
            'base_url must be HTTP(S), without credentials, query or fragment')
    require(value['browser_pool_path'] is None or absolute(value['browser_pool_path']),
            'browser_pool_path must be absolute or null')
    accounts = value['accounts']
    require(isinstance(accounts, list) and accounts, 'at least one account role required')
    roles = set()
    for account in accounts:
        require(isinstance(account, dict) and set(account) == {'role', 'credential_source'},
                'unexpected or missing account fields')
        role = account['role']
        require(text(role) and role not in roles, 'account roles must be nonempty and unique')
        roles.add(role)
        source = account['credential_source']
        require(isinstance(source, dict), 'credential_source must be an object')
        kind = source.get('kind')
        require(kind in ('file', 'secret_store', 'manual', 'none'), 'invalid credential source kind')
        if kind in ('manual', 'none'):
            require(set(source) == {'kind'}, 'manual/none must not contain credentials or references')
        else:
            require(set(source) in ({'kind', 'reference'}, {'kind', 'reference', 'entry'}),
                    'only credential references may be stored')
            require('entry' not in source or text(source['entry']), 'entry must name a credential record')
            reference = source['reference']
            require(text(reference), 'credential reference required')
            if kind == 'file':
                require(absolute(reference), 'credential file reference must be absolute')
            else:
                ref = urlsplit(reference)
                require(ref.scheme and ref.scheme not in ('http', 'https', 'file')
                        and (ref.netloc or ref.path) and ref.username is None and not ref.query and not ref.fragment,
                        'secret_store requires a secret reference URI without credentials/query/fragment')
    return value


def location(project_root, state_root=None):
    project = Path(project_root).expanduser().resolve()
    require(Path(project_root).expanduser().is_absolute() and project.is_dir(),
            'project_root must be an existing absolute directory')
    if state_root is None:
        base = Path(os.environ.get('XDG_STATE_HOME') or Path.home() / '.local/state')
        state_root = base / 'qa-agent/browser'
    state = Path(state_root).expanduser().absolute()
    require(Path(state_root).expanduser().is_absolute(), 'state_root must be absolute')
    require(not state.resolve().is_relative_to(ROOT), 'browser settings must stay outside package_root')
    key = hashlib.sha256(str(project).encode()).hexdigest()
    return project, state / key


def private_read(path):
    require(not stat.S_IMODE(path.lstat().st_mode) & 0o077, 'profile permissions must be private (0600)')
    return read_bytes(path, maximum=MAXIMUM)


def load(project_root, *, environment_id=None, state_root=None):
    project, store = location(project_root, state_root)
    if environment_id is not None:
        require(isinstance(environment_id, str) and ENV_ID.fullmatch(environment_id), 'invalid environment_id')
    try:
        with directory(store) as descriptor:
            require(not stat.S_IMODE(os.fstat(descriptor).st_mode) & 0o077,
                    'profile directory permissions must be private (0700)')
            names = [environment_id + '.json'] if environment_id else sorted(
                name for name in os.listdir(descriptor) if name.endswith('.json'))
            found = []
            for name in names:
                try:
                    raw = private_read(store / name)
                except FileNotFoundError:
                    if environment_id:
                        continue
                    raise
                value = validate(decode(raw), project)
                require(name == value['environment_id'] + '.json', 'profile filename differs from environment_id')
                found.append(dict(profile=value, profile_path=str(store / name),
                                  sha256=hashlib.sha256(raw).hexdigest()))
    except FileNotFoundError:
        # A missing store is first use; a missing file in an existing store is an error.
        if store.exists():
            raise
        return dict(status='needs_setup', project_root=str(project), state_dir=str(store))
    if not found:
        return dict(status='needs_setup', project_root=str(project), state_dir=str(store))
    if len(found) > 1:
        return dict(status='choose_environment', environments=[dict(
            environment_id=row['profile']['environment_id'], base_url=row['profile']['base_url']) for row in found])
    return dict(status='loaded', **found[0])


def save(project_root, value, *, state_root=None, expected_sha256=None):
    project, store = location(project_root, state_root)
    validate(value, project)
    encoded = json.dumps(value, ensure_ascii=False, indent=2) + '\n'
    require(len(encoded.encode('utf-8')) <= MAXIMUM, 'profile exceeds the size limit')
    path = store / (value['environment_id'] + '.json')
    with directory(store, create=True) as descriptor:
        require(not stat.S_IMODE(os.fstat(descriptor).st_mode) & 0o077,
                'profile directory permissions must be private (0700)')
    with project_lock(store):
        try:
            previous = private_read(path)
        except FileNotFoundError:
            previous = None
        current_hash = hashlib.sha256(previous).hexdigest() if previous is not None else None
        require(current_hash == expected_sha256, 'profile changed or exists; load and supply expected_sha256')
        atomic_text(path, encoded)
        raw = private_read(path)
        require(decode(raw) == value, 'profile readback differs from saved answers')
    return dict(status='saved', profile_path=str(path), sha256=hashlib.sha256(raw).hexdigest())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('load', 'save'))
    parser.add_argument('--project-root', required=True, type=Path)
    parser.add_argument('--state-root', type=Path)
    parser.add_argument('--environment-id')
    parser.add_argument('--input', type=Path)
    parser.add_argument('--expected-sha256')
    args = parser.parse_args()
    try:
        if args.command == 'load':
            require(args.input is None and args.expected_sha256 is None, 'load does not accept save arguments')
            value = load(args.project_root, environment_id=args.environment_id, state_root=args.state_root)
        else:
            require(args.input is not None and args.environment_id is None, 'save requires --input; environment is in JSON')
            value = save(args.project_root, decode(read_bytes(args.input, maximum=MAXIMUM)),
                         state_root=args.state_root, expected_sha256=args.expected_sha256)
        print(json.dumps(value, ensure_ascii=False))
        return 0
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(json.dumps(dict(status='blocked', error=str(exc)), ensure_ascii=False))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
