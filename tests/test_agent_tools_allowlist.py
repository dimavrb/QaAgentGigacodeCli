"""Portable allowlists, profile binding and scoped denial; no live CLI/model/MCP."""
import copy
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import agent_tools as policy
from action_gateway import ActionGateway
from execution_worker import DENIED
from package_agent import build_package, digest, verify_archive
from qa_project import package_info


class AgentToolsTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.registry = json.loads((ROOT / 'examples/agent-tools/registry.json').read_text())
        self.profile = json.loads((ROOT / 'examples/agent-tools/profile.json').read_text())
        for value in (self.registry, self.profile):
            value['project_root'] = str(self.root)
        self.bind_registry()

    def bind_registry(self):
        self.raw = (json.dumps(self.registry, indent=2) + '\n').encode()
        self.profile['registry_sha256'] = hashlib.sha256(self.raw).hexdigest()

    def check(self):
        return policy.validate_profile(self.profile, self.registry, hashlib.sha256(self.raw).hexdigest(),
                                       project_root=self.root, environment_id='qa')

    def test_all_shipped_roles_have_portable_nonempty_allowlists_and_matching_exports(self):
        roles = policy.check_package(ROOT)
        self.assertEqual(set(policy.ROLE_OPERATIONS), set(roles))
        for role, tools in roles.items():
            self.assertTrue(tools, role)
            self.assertTrue(set(tools) <= policy.BUILTIN_TOOLS, role)
            self.assertEqual(len(tools), len(set(tools)), role)
        self.assertTrue({'tool_search', 'tool_call'} <= set(DENIED))

    def test_malformed_missing_empty_duplicate_and_unapproved_tools_are_rejected(self):
        content = '---\nname: qa-feature-tester\ndescription: Fixture\ntools:\n  - read_file\n---\nBody\n'
        mutations = [content.replace('tools:\n  - read_file\n', ''),
                     content.replace('  - read_file\n', ''),
                     content.replace('tools:', 'tools: []'),
                     content.replace('  - read_file', '  - read_file\n  - read_file'),
                     content.replace('  - read_file', '  - read_file\ntools:\n  - glob'),
                     content.replace('  - read_file', '  - [read_file]'),
                     content.replace('  - read_file', '  - false'),
                     content.replace('  - read_file', '  - python3'),
                     content.replace('  - read_file', '  - unknown_builtin'),
                     content.replace('  - read_file', '  - mcp__*'),
                     content.replace('  - read_file', '  - mcp__browser__*'),
                     content.replace('  - read_file', '  - mcp__browser-a__snapshot'),
                     content.replace('  - read_file', '  - mcp__browser_a__snapshot')]
        for value in mutations:
            with self.subTest(header=value), self.assertRaises(ValueError):
                policy.role_tools(value)
        self.assertEqual(['read_file'], policy.role_tools(content)[1])

    def test_profile_matches_target_runtime_snapshot_and_stays_unverified(self):
        checked = self.check()
        self.assertEqual('profile_checked', checked['status'])
        self.assertFalse(checked['runtime_verified'])
        for location, key, wrong in [('profile', 'project_root', str(self.root / 'foreign')),
                                    ('registry', 'environment_id', 'production'),
                                    ('profile', 'registry_sha256', '0' * 64),
                                    ('profile', 'runtime', dict(backend='gigacode', cli_version='other', executable_sha256='0'*64))]:
            with self.subTest(location=location, key=key):
                old_profile, old_registry = copy.deepcopy(self.profile), copy.deepcopy(self.registry)
                getattr(self, location)[key] = wrong
                with self.assertRaises(ValueError):
                    self.check()
                self.profile, self.registry = old_profile, old_registry

    def test_profile_rejects_missing_tools_duplicates_and_operations_outside_role(self):
        original = copy.deepcopy(self.profile)
        bindings = original['roles']['qa-feature-tester']
        invalid = [bindings + [bindings[0]],
                   [dict(name='mcp__missing__unknown', operation='browser.observe')],
                   [dict(name=bindings[0]['name'], operation='jira.create')],
                   [dict(name='mcp__browser__*', operation='browser.interact')]]
        for value in invalid:
            self.profile = copy.deepcopy(original)
            self.profile['roles']['qa-feature-tester'] = value
            with self.assertRaises(ValueError):
                self.check()

    def test_each_browser_server_needs_observation_and_cleanup(self):
        original = copy.deepcopy(self.profile)
        self.profile['roles']['qa-feature-tester'].pop()
        with self.assertRaisesRegex(ValueError, 'cleanup'):
            self.check()
        self.profile = original
        close = self.profile['roles']['qa-feature-tester'][-1]
        close['name'] = 'mcp__other_browser__browser_close'
        self.registry['tools'].append(dict(name=close['name'], server='other_browser', inputSchema={}))
        self.bind_registry()
        with self.assertRaisesRegex(ValueError, 'cleanup'):
            self.check()

    def test_exact_captured_hyphenated_names_are_preserved_without_alias_guessing(self):
        for item in self.registry['tools']:
            item['name'] = item['name'].replace('test_browser', 'browser-qa')
            item['server'] = 'browser-qa'
        for item in self.profile['roles']['qa-feature-tester']:
            item['name'] = item['name'].replace('test_browser', 'browser-qa')
        self.bind_registry()
        self.check()
        content = (ROOT / '.gigacode/agents/qa-feature-tester.md').read_text()
        rendered = policy.render_role(content, self.profile['roles']['qa-feature-tester'])
        tools = policy.role_tools(rendered, portable=False)[1]
        self.assertIn('mcp__browser-qa__browser_close', tools)
        self.assertNotIn('mcp__browser_qa__browser_close', tools)

    def test_browser_cleanup_uses_captured_identity_with_ambiguous_qualified_names(self):
        names = ['mcp__browser__one__navigate', 'mcp__browser__one__snapshot', 'mcp__browser__two__close']
        for index, name in enumerate(names):
            self.registry['tools'][index].update(name=name, server='browser__one' if index < 2 else 'browser__two')
            self.profile['roles']['qa-feature-tester'][index]['name'] = name
        self.bind_registry()
        with self.assertRaisesRegex(ValueError, 'cleanup'):
            self.check()

    def test_known_destructive_tools_are_rejected_even_when_mislabelled_as_read(self):
        for role, tool, operation in [('qa-jira-defect-creator', 'jira_transition_issue', 'jira.read'),
                                      ('qa-stub-builder', 'sbermock_clear_kafka_topic', 'stub.read')]:
            name = 'mcp__custom__server__' + tool
            self.registry['tools'].append(dict(name=name, server='custom__server', inputSchema={}))
            self.bind_registry()
            self.profile['roles'] = {role: [dict(name=name, operation=operation)]}
            with self.assertRaisesRegex(ValueError, 'excluded'):
                self.check()

    def test_render_preserves_role_body_and_removes_generic_bridges(self):
        self.check()
        content = (ROOT / '.gigacode/agents/qa-feature-tester.md').read_text()
        rendered = policy.render_role(content, self.profile['roles']['qa-feature-tester'])
        role, tools = policy.role_tools(rendered, portable=False)
        self.assertEqual('qa-feature-tester', role)
        self.assertFalse(policy.BRIDGES & set(tools))
        self.assertTrue({row['name'] for row in self.profile['roles'][role]} <= set(tools))
        self.assertEqual(content.split('---', 2)[2], rendered.split('---', 2)[2])
        with self.assertRaisesRegex(ValueError, 'portable roles'):
            policy.role_tools(rendered)

    def test_profile_cli_and_render_do_not_modify_the_package(self):
        profile_path, registry_path = self.root / 'profile.json', self.root / 'registry.json'
        profile_path.write_text(json.dumps(self.profile))
        registry_path.write_bytes(self.raw)
        source = ROOT / '.gigacode/agents/qa-feature-tester.md'
        before = source.read_bytes()
        command = [sys.executable, '-B', str(ROOT / 'scripts/agent_tools.py')]
        options = ['--profile', str(profile_path), '--registry', str(registry_path),
                   '--project-root', str(self.root), '--environment-id', 'qa']
        check = subprocess.run(command + ['check-profile'] + options, cwd=self.root, capture_output=True, text=True)
        self.assertEqual(0, check.returncode, check.stdout + check.stderr)
        self.assertFalse(json.loads(check.stdout)['runtime_verified'])
        render = subprocess.run(command + ['render'] + options + ['--role', 'qa-feature-tester'],
                                cwd=self.root, capture_output=True, text=True)
        self.assertEqual(0, render.returncode, render.stdout + render.stderr)
        self.assertNotIn('tool_call', policy.role_tools(render.stdout, portable=False)[1])
        registry_path.write_bytes(self.raw + b'\n')
        stale = subprocess.run(command + ['check-profile'] + options, cwd=self.root, capture_output=True, text=True)
        self.assertEqual(2, stale.returncode)
        self.assertEqual(before, source.read_bytes())

    def test_gateway_denies_unlisted_direct_bridge_and_sql_calls_before_backend(self):
        class Backend:
            def __init__(self): self.calls = []
            def request(self, method, params):
                self.calls.append((method, params))
                return dict(content=[dict(type='text', text='Synthetic read result')])
        backend = Backend()
        source = dict(schema_version=1, server_command=['synthetic-not-executed'], tools={
            'read_probe': dict(effect='read', constraints={'/project': 'SYNTHETIC', '/sql': 'SELECT 1'},
                               allowed_arguments=['project', 'sql'])})
        gateway = ActionGateway(self.root / 'actions.json', source, 'QA-1', 'read', backend)
        listed = gateway.tools(dict(tools=[dict(name=name, inputSchema=dict(type='object', properties={}))
                                          for name in ('read_probe', 'tool_call', 'jira_transition_issue')]))
        self.assertEqual({'read_probe', 'qa_reconcile_action', 'qa_action_status'},
                         {row['name'] for row in listed['tools']})
        for name, args in [('jira_transition_issue', {}),
                           ('tool_call', dict(name='jira_transition_issue', arguments={})),
                           ('read_probe', dict(project='SYNTHETIC', sql='DELETE FROM fixtures'))]:
            with self.assertRaises(ValueError):
                gateway.call(name, args)
        self.assertEqual([], backend.calls)
        gateway.call('read_probe', dict(project='SYNTHETIC', sql='SELECT 1'))
        self.assertEqual(1, len(backend.calls))


class AgentToolsPackageTests(unittest.TestCase):
    def test_semantically_invalid_roles_cannot_pass_a_consistent_new_manifest(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive = build_package(ROOT, root / 'release', '2026-12-11')
            with zipfile.ZipFile(archive) as source:
                entries = {name: source.read(name) for name in source.namelist()}
                source.extractall(root / 'unpacked')
            paths = ['qa-agent/' + prefix + 'qa-feature-tester.md' for prefix in ('.gigacode/agents/', 'agents/')]
            for name in paths:
                text = entries[name].decode()
                entries[name] = re.sub(r'tools:\n(?:  - [^\n]+\n)+', '', text).encode()
                local = root / 'unpacked' / name
                local.write_bytes(entries[name])
            with self.assertRaisesRegex(ValueError, 'tools'):
                package_info(root / 'unpacked/qa-agent')
            with self.assertRaisesRegex(ValueError, 'tools'):
                build_package(root / 'unpacked/qa-agent', root / 'invalid', '2026-12-11')
            for version in ('2.3.32', '2.3.33'):
                current = dict(entries)
                current['qa-agent/VERSION'] = (version + '\n').encode()
                extension = json.loads(current['qa-agent/gigacode-extension.json'])
                extension['version'] = version
                current['qa-agent/gigacode-extension.json'] = json.dumps(extension).encode()
                manifest = json.loads(current['qa-agent/PACKAGE_MANIFEST.json'])
                manifest['version'] = version
                manifest['files'] = [dict(path=path.removeprefix('qa-agent/'), size=len(data), sha256=digest(data))
                                     for path, data in current.items() if not path.endswith('/PACKAGE_MANIFEST.json')]
                current['qa-agent/PACKAGE_MANIFEST.json'] = json.dumps(manifest).encode()
                fixture = root / ('synthetic-' + version + '.zip')
                with zipfile.ZipFile(fixture, 'w') as bundle:
                    for name, data in current.items(): bundle.writestr(name, data)
                before = fixture.read_bytes()
                if version == '2.3.32':
                    self.assertEqual(version, verify_archive(fixture)['version'])
                else:
                    with self.assertRaisesRegex(ValueError, 'tools'):
                        verify_archive(fixture)
                self.assertEqual(before, fixture.read_bytes())


if __name__ == '__main__':
    unittest.main()
