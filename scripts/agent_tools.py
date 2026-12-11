#!/usr/bin/env python3
"""Validate portable role allowlists and project-specific MCP bindings.

Profiles match captured registry data; they do not grant permissions or prove
client enforcement, tool semantics or successful live execution.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re

from qa_files import read_bytes

ROOT = Path(__file__).resolve().parents[1]
BUILTIN_TOOLS = frozenset(('read_file', 'glob', 'grep_search', 'write_file', 'edit',
                           'run_shell_command', 'skill', 'web_fetch', 'web_search',
                           'tool_search', 'tool_call'))
BRIDGES = frozenset(('tool_search', 'tool_call'))
MCP_NAME = re.compile(r'mcp__(?P<server>[A-Za-z0-9_.-]+?)__(?P<tool>[A-Za-z0-9_.-]+)')
BROWSER = frozenset(('browser.observe', 'browser.interact', 'browser.close'))
SQL = frozenset(('sql.read',))
ROLE_OPERATIONS = {
    'qa-analyst': frozenset(('jira.read',)),
    'qa-impact-analyst': frozenset(('jira.read',)),
    'qa-autotest-reviewer': frozenset(),
    'qa-conclusion-reviewer': frozenset(),
    'qa-result-reviewer': frozenset(),
    'qa-test-plan-writer': frozenset(),
    'qa-test-report-writer': frozenset(),
    'qa-test-env-configurator': BROWSER | SQL,
    'qa-feature-tester': BROWSER | SQL,
    'qa-defect-investigator': BROWSER | SQL,
    'qa-test-automation': BROWSER | SQL,
    'qa-test-data-builder': BROWSER | SQL | {'data.write'},
    'qa-stub-builder': frozenset(('stub.read', 'stub.configure', 'stub.probe', 'stub.cleanup')),
    'qa-jira-defect-creator': frozenset(('jira.read', 'jira.create', 'jira.comment')),
}
FORBIDDEN_OPERATIONS = frozenset(('jira_transition_issue', 'sbermock_clear_kafka_topic'))


def require(condition, message):
    if not condition:
        raise ValueError(message)


def qualified(name):
    require(isinstance(name, str) and MCP_NAME.fullmatch(name), 'expected an exact qualified MCP tool name')
    match = MCP_NAME.fullmatch(name)
    require(not any(name.endswith('__' + tool) for tool in FORBIDDEN_OPERATIONS),
            'tool operation is excluded from role profiles')
    return match


def role_tools(content, *, portable=True):
    """The package supports scalar names and a YAML block list, not general YAML."""
    lines = content.splitlines()
    require(lines and lines[0] == '---' and '---' in lines[1:], 'missing role frontmatter')
    end = lines.index('---', 1)
    header = lines[1:end]
    names = [line.removeprefix('name:').strip() for line in header if line.startswith('name:')]
    require(len(names) == 1 and re.fullmatch(r'qa-[a-z][a-z0-9-]*', names[0]), 'invalid or duplicate role name')
    starts = [i for i, line in enumerate(header) if re.match(r'^tools\s*:', line)]
    require(len(starts) == 1 and header[starts[0]] == 'tools:', 'tools must be one explicit YAML block list')
    tools = []
    for line in header[starts[0] + 1:]:
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        if line == line.lstrip():
            break
        match = re.fullmatch(r'  - ([^\s]+)', line)
        require(match is not None, 'tools entries must be scalar names indented by two spaces')
        name = match[1]
        if name.startswith('"') and name.endswith('"'):
            name = json.loads(name)
        elif name.startswith("'") and name.endswith("'"):
            name = name[1:-1]
        require(isinstance(name, str) and name not in tools, 'duplicate or non-string tool entry')
        if name not in BUILTIN_TOOLS:
            qualified(name)
            require(not portable, 'portable roles must not bind project MCP server names')
        tools.append(name)
    require(tools, 'tools allowlist must not be empty')
    return names[0], tools


def validate_documents(documents, *, portable=True):
    sources = {name[len('.gigacode/agents/'):]: text for name, text in documents.items()
               if name.startswith('.gigacode/agents/') and name.endswith('.md')}
    native = {name[len('agents/'):]: text for name, text in documents.items()
              if name.startswith('agents/') and name.endswith('.md')}
    require(sources and set(sources) == set(native), 'source/native role sets differ or are empty')
    roles = {}
    for filename, text in sources.items():
        role, tools = role_tools(text, portable=portable)
        require(filename == role + '.md', 'role name differs from filename')
        require(role in ROLE_OPERATIONS, 'role needs an explicit capability policy')
        other_role, other_tools = role_tools(native[filename], portable=portable)
        require(role == other_role and tools == other_tools, 'source/native role allowlists differ')
        roles[role] = tools
    require(set(roles) == set(ROLE_OPERATIONS), 'required QA role definitions are missing')
    return roles


def check_package(root):
    root = Path(root)
    documents = {p.relative_to(root).as_posix(): read_bytes(p).decode('utf-8')
                 for tree in ('.gigacode/agents', 'agents') for p in (root / tree).glob('*.md')}
    return validate_documents(documents)


def unique(pairs):
    value = {}
    for key, item in pairs:
        require(key not in value, 'duplicate profile/registry field')
        value[key] = item
    return value


def load_json(path):
    raw = read_bytes(path)
    return json.loads(raw, object_pairs_hook=unique), hashlib.sha256(raw).hexdigest()


def validate_profile(profile, registry, registry_sha256, *, project_root, environment_id):
    require(Path(project_root).is_absolute() and Path(project_root).is_dir(), 'existing absolute project_root required')
    require(isinstance(environment_id, str) and environment_id.strip(), 'environment_id required')
    require(isinstance(registry_sha256, str) and re.fullmatch(r'[0-9a-f]{64}', registry_sha256), 'registry SHA-256 required')
    require(isinstance(profile, dict) and isinstance(registry, dict), 'profile and registry must be objects')
    for value in (profile, registry):
        require(type(value.get('schema_version')) is int and value['schema_version'] == 1, 'unsupported tools profile schema')
        require(value.get('project_root') == str(Path(project_root).resolve())
                and value.get('environment_id') == environment_id, 'profile/registry target differs from assignment')
        runtime = value.get('runtime')
        require(isinstance(runtime, dict) and set(runtime) == {'backend', 'cli_version', 'executable_sha256'}
                and runtime['backend'] == 'gigacode' and isinstance(runtime['cli_version'], str)
                and runtime['cli_version'].strip()
                and isinstance(runtime['executable_sha256'], str)
                and re.fullmatch(r'[0-9a-f]{64}', runtime['executable_sha256']), 'runtime identity is incomplete')
    require(profile['runtime'] == registry['runtime'], 'profile and registry runtimes differ')
    require(profile.get('registry_sha256') == registry_sha256, 'MCP registry changed; rediscover before use')
    known = {}
    require(isinstance(registry.get('tools'), list), 'captured MCP tool registry required')
    for item in registry['tools']:
        require(isinstance(item, dict), 'invalid captured tool')
        name = item.get('name')
        # A registry may contain tools deliberately excluded from role profiles.
        require(isinstance(name, str) and MCP_NAME.fullmatch(name), 'invalid captured qualified tool name')
        require(name not in known and isinstance(item.get('inputSchema'), dict), 'duplicate tool or missing input schema')
        require(isinstance(item.get('server'), str) and item['server'].strip(), 'captured server identity required')
        known[name] = item
    bindings = profile.get('roles')
    require(isinstance(bindings, dict) and bindings, 'explicit role bindings required')
    result = {}
    for role, tools in bindings.items():
        require(role in ROLE_OPERATIONS and isinstance(tools, list) and tools, 'unknown role or empty binding')
        seen, browsers = set(), {}
        for binding in tools:
            require(isinstance(binding, dict) and set(binding) == {'name', 'operation'}, 'binding needs exact name/operation')
            name, operation = binding['name'], binding['operation']
            qualified(name)
            require(name in known and name not in seen, 'tool absent from captured registry or duplicated')
            require(isinstance(operation, str) and operation in ROLE_OPERATIONS[role], 'operation is outside role contract')
            seen.add(name)
            if operation in BROWSER:
                # Qualified names may contain __ in either component. The
                # captured server identity, not a split/normalization, binds cleanup.
                browsers.setdefault(known[name]['server'], set()).add(operation)
        for operations in browsers.values():
            require({'browser.observe', 'browser.close'} <= operations, 'each browser server needs observation and context cleanup')
        result[role] = tools
    return dict(status='profile_checked', roles=result, runtime_verified=False,
                limitations=['Registry equality does not prove tool semantics, permissions or live availability.',
                             'SQL needs a proven read-only backend; writes need scoped authorization and readback.',
                             'Client must deny unlisted calls, including through tool_search/tool_call.'])


def render_role(content, bindings):
    role, base = role_tools(content)
    # Exact profile definitions do not retain generic discovery/call bridges.
    selected = [name for name in base if name not in BRIDGES] + [item['name'] for item in bindings]
    lines = content.splitlines(keepends=True)
    end = next(i for i in range(1, len(lines)) if lines[i].strip() == '---')
    start = next(i for i in range(1, end) if lines[i].rstrip('\n') == 'tools:')
    stop = start + 1
    while stop < end and (not lines[stop].strip() or lines[stop][0].isspace()):
        stop += 1
    rendered = ''.join(lines[:start] + ['tools:\n', *('  - ' + name + '\n' for name in selected)] + lines[stop:])
    require(role_tools(rendered, portable=False) == (role, selected), 'rendered role allowlist differs')
    return rendered


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('check', 'check-profile', 'render'))
    parser.add_argument('--package-root', type=Path, default=ROOT)
    parser.add_argument('--profile', type=Path)
    parser.add_argument('--registry', type=Path)
    parser.add_argument('--project-root', type=Path)
    parser.add_argument('--environment-id')
    parser.add_argument('--role')
    args = parser.parse_args()
    try:
        if args.command == 'check':
            roles = check_package(args.package_root)
            print(json.dumps(dict(status='allowlists_valid', roles=len(roles))))
        else:
            require(args.profile and args.registry and args.project_root and args.environment_id,
                    'profile, registry, project-root and environment-id required')
            profile, _ = load_json(args.profile)
            registry, digest = load_json(args.registry)
            checked = validate_profile(profile, registry, digest, project_root=args.project_root,
                                       environment_id=args.environment_id)
            if args.command == 'render':
                require(args.role in checked['roles'], 'selected role has no checked bindings')
                content = read_bytes(args.package_root / '.gigacode/agents' / (args.role + '.md')).decode('utf-8')
                print(render_role(content, checked['roles'][args.role]), end='')
            else:
                print(json.dumps(checked, ensure_ascii=False))
        return 0
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(json.dumps(dict(status='blocked', error=str(exc)), ensure_ascii=False))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
