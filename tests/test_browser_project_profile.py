"""Private first-use browser settings; synthetic files, no login or live model."""
import copy
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import browser_project_profile as profiles
import context_builder as cb


class BrowserProjectProfileTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.project = self.root / 'application with пробелами'
        self.project.mkdir()
        self.state = self.root / 'private-state'
        self.value = dict(schema_version=1, project_root=str(self.project), environment_id='qa',
                          base_url='https://qa.example.test/app', browser_pool_path=None,
                          accounts=[dict(role='operator', credential_source=dict(
                              kind='file', reference=str(self.root / 'unavailable-credentials.json'), entry='qa.operator'))])

    def save(self, value=None, **kwargs):
        return profiles.save(self.project, value if value is not None else self.value, state_root=self.state, **kwargs)

    def load(self, **kwargs):
        return profiles.load(self.project, state_root=self.state, **kwargs)

    def test_first_use_is_read_only_and_roundtrip_does_not_open_credentials(self):
        self.assertEqual('needs_setup', self.load()['status'])
        self.assertFalse(self.state.exists())
        result = self.save()
        path = Path(result['profile_path'])
        before = (path.read_bytes(), path.stat().st_mtime_ns)
        loaded = self.load()
        self.assertEqual('loaded', loaded['status'])
        self.assertEqual(self.value, loaded['profile'])
        self.assertEqual(result['sha256'], loaded['sha256'])
        self.assertEqual(before, (path.read_bytes(), path.stat().st_mtime_ns))
        self.assertFalse(Path(self.value['accounts'][0]['credential_source']['reference']).exists())
        self.assertEqual(0o600, stat.S_IMODE(path.stat().st_mode))
        self.assertEqual(0o700, stat.S_IMODE(path.parent.stat().st_mode))

    def test_projects_and_environments_are_isolated_and_ambiguity_is_explicit(self):
        first = self.save()
        other = self.root / 'another-project'
        other.mkdir()
        self.assertEqual('needs_setup', profiles.load(other, state_root=self.state)['status'])
        value = copy.deepcopy(self.value)
        value.update(environment_id='stage', base_url='https://stage.example.test')
        second = self.save(value)
        self.assertNotEqual(first['profile_path'], second['profile_path'])
        self.assertEqual('choose_environment', self.load()['status'])
        self.assertEqual(self.value, self.load(environment_id='qa')['profile'])
        self.assertEqual('stage', self.load(environment_id='stage')['profile']['environment_id'])
        self.assertEqual('needs_setup', self.load(environment_id='missing')['status'])

    def test_update_requires_current_hash_and_preserves_old_answers_on_conflict(self):
        initial = self.save()
        path = Path(initial['profile_path'])
        before = path.read_bytes()
        changed = copy.deepcopy(self.value)
        changed['base_url'] = 'https://qa-new.example.test'
        for expected in (None, '0' * 64):
            with self.assertRaisesRegex(ValueError, 'profile changed or exists'):
                self.save(changed, expected_sha256=expected)
            self.assertEqual(before, path.read_bytes())
        self.save(changed, expected_sha256=initial['sha256'])
        self.assertEqual(changed, self.load()['profile'])
        with self.assertRaises(ValueError):
            self.save(expected_sha256=initial['sha256'])

    def test_only_credential_references_and_explicit_auth_modes_are_accepted(self):
        for source in (dict(kind='secret_store', reference='vault://team/qa/operator'),
                       dict(kind='secret_store', reference='op://Private/QA/operator'),
                       dict(kind='manual'), dict(kind='none')):
            with self.subTest(source=source):
                value = copy.deepcopy(self.value)
                value['accounts'][0]['credential_source'] = source
                self.assertEqual(value, profiles.validate(value, self.project))
        mutations = [lambda v: v.update(password='DO-NOT-SAVE'),
                     lambda v: v.update(cookies=[]),
                     lambda v: v['accounts'][0].update(password='DO-NOT-SAVE'),
                     lambda v: v['accounts'][0]['credential_source'].update(token='DO-NOT-SAVE'),
                     lambda v: v['accounts'][0]['credential_source'].update(kind='manual'),
                     lambda v: v['accounts'][0]['credential_source'].update(reference='relative.json'),
                     lambda v: v['accounts'][0].update(credential_source=dict(kind='secret_store', reference='vault://u:p@team/x')),
                     lambda v: v['accounts'][0].update(credential_source=dict(kind='secret_store', reference='vault://team/x?token=secret'))]
        for change in mutations:
            value = copy.deepcopy(self.value)
            change(value)
            with self.assertRaises(ValueError):
                self.save(value)
            self.assertFalse(self.state.exists())

    def test_incomplete_or_foreign_targets_do_not_create_profile(self):
        mutations = [lambda v: v.update(project_root=str(self.root)),
                     lambda v: v.update(environment_id='../qa'),
                     lambda v: v.update(schema_version=True),
                     lambda v: v.update(accounts=[]),
                     lambda v: v['accounts'].append(copy.deepcopy(v['accounts'][0])),
                     lambda v: v.update(browser_pool_path='relative-pool.json')]
        for url in ('', 'file:///tmp/login', 'https://user:password@qa.example.test',
                    'https://qa.example.test?token=secret', 'https://qa.example.test#token',
                    'https://qa.example.test:invalid', 'https://qa.example.test:99999'):
            mutations.append(lambda v, url=url: v.update(base_url=url))
        for change in mutations:
            value = copy.deepcopy(self.value)
            change(value)
            with self.assertRaises(ValueError):
                self.save(value)
            self.assertFalse(self.state.exists())

    def test_corrupt_foreign_and_public_profile_are_not_treated_as_first_use(self):
        result = self.save()
        path = Path(result['profile_path'])
        for raw in ('{"schema_version":1,"schema_version":1}', 'not JSON',
                    json.dumps({**self.value, 'project_root': str(self.root)}),
                    json.dumps({**self.value, 'environment_id': 'other'})):
            path.write_text(raw)
            with self.assertRaises(ValueError):
                self.load()
            self.assertEqual(raw, path.read_text())
        path.write_text(json.dumps(self.value))
        path.chmod(0o644)
        with self.assertRaisesRegex(ValueError, 'permissions'):
            self.load()
        path.chmod(0o600)
        path.parent.chmod(0o755)
        with self.assertRaisesRegex(ValueError, 'permissions'):
            self.load()

    def test_oversized_answers_cannot_publish_an_unreadable_profile(self):
        value = copy.deepcopy(self.value)
        value['accounts'] = [dict(role='role-' + str(index), credential_source=dict(
            kind='file', reference='/' + 'a' * 4000)) for index in range(100)]
        with self.assertRaisesRegex(ValueError, 'size limit'):
            self.save(value)
        self.assertFalse(self.state.exists())

    def test_symlinks_and_storage_in_package_are_rejected_without_overwrite(self):
        with self.assertRaisesRegex(ValueError, 'outside package_root'):
            profiles.save(self.project, self.value, state_root=ROOT / 'private-browser-state')
        result = self.save()
        path = Path(result['profile_path'])
        external = self.root / 'external.json'
        external.write_text('DO NOT TOUCH')
        path.unlink()
        path.symlink_to(external)
        for operation in (self.load, self.save):
            with self.assertRaises((ValueError, OSError)):
                operation()
        self.assertEqual('DO NOT TOUCH', external.read_text())
        linked = self.root / 'linked-state'
        linked.symlink_to(self.state, target_is_directory=True)
        with self.assertRaises(OSError):
            profiles.save(self.project, self.value, state_root=linked)

    def test_default_xdg_location_and_cli_work_from_unrelated_directory(self):
        with patch.dict(os.environ, {'XDG_STATE_HOME': str(self.root / 'xdg')}):
            result = profiles.save(self.project, self.value)
            self.assertTrue(Path(result['profile_path']).is_relative_to(self.root / 'xdg/qa-agent/browser'))
        draft = self.root / 'draft.json'
        draft.write_text(json.dumps(self.value))
        args = [sys.executable, '-B', str(ROOT / 'scripts/browser_project_profile.py'), 'save',
                '--project-root', str(self.project), '--state-root', str(self.state), '--input', str(draft)]
        run = subprocess.run(args, cwd=self.root, capture_output=True, text=True)
        self.assertEqual(0, run.returncode, run.stdout + run.stderr)
        saved = json.loads(run.stdout)
        self.assertEqual('saved', saved['status'])
        run = subprocess.run(args[:3] + ['load'] + args[4:-2], cwd=self.root, capture_output=True, text=True)
        self.assertEqual(0, run.returncode, run.stdout + run.stderr)
        self.assertEqual(self.value, json.loads(run.stdout)['profile'])
        failed = subprocess.run(args, cwd=self.root, capture_output=True, text=True)
        self.assertEqual(2, failed.returncode)
        self.assertEqual('blocked', json.loads(failed.stdout)['status'])

    def test_managed_ui_context_freezes_setup_guide_and_does_not_load_personal_settings(self):
        for assignment in (dict(agent='qa-feature-tester', test_type='ui'),
                           dict(agent='qa-defect-investigator', browser_pool_path='/ABS/pool.json'),
                           dict(agent='qa-test-automation')):
            for mode in ('compact', 'full'):
                step_options = dict(context_mode=mode)
                if assignment['agent'] == 'qa-test-automation':
                    step_options['instruction_paths'] = ['.gigacode/skills/qa-browser-repro/SKILL.md']
                profile = cb.profile(assignment, step_options)
                self.assertIn(profiles.REFERENCE, profile['documents'])
                step = dict(context_profile=profile,
                            instruction_hashes={name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
                                                for name in profile['documents']},
                            context_builder_sha256=hashlib.sha256((ROOT / 'scripts/context_builder.py').read_bytes()).hexdigest())
                self.assertEqual((ROOT / profiles.REFERENCE).read_text(), cb.snapshots(step)[profiles.REFERENCE])
        api = cb.profile(dict(agent='qa-feature-tester', test_type='api'), {})
        self.assertNotIn(profiles.REFERENCE, api['documents'])


if __name__ == '__main__':
    unittest.main()
