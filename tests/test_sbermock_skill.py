"""Frozen instruction routing and package migration; no live sbermock/model."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import context_builder as cb
from package_agent import build_package, digest, verify_archive, RETIRED_STUB_FILES
from profile_skills import candidate_documents
from qa_project import package_info
from qa_release import validate


class SbermockRoutingTests(unittest.TestCase):
    def test_managed_executor_receives_frozen_bundle_in_both_context_modes(self):
        version = (ROOT / 'VERSION').read_text().strip()
        bundle = candidate_documents('qa-stub-builder', version)
        for mode in ('compact', 'full'):
            with self.subTest(mode=mode):
                profile = cb.profile(dict(agent='qa-stub-builder'), dict(context_mode=mode))
                self.assertIn('docs/STUBS.md', profile['documents'])
                self.assertTrue(set(bundle) <= profile['documents'].keys())
                self.assertFalse(any('qa-stub-contract/' in name for name in profile['documents']))
                step = dict(context_profile=profile,
                            instruction_hashes={name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
                                                for name in profile['documents']},
                            context_builder_sha256=hashlib.sha256((ROOT / 'scripts/context_builder.py').read_bytes()).hexdigest())
                snapshots = cb.snapshots(step)
                for name in bundle:
                    self.assertEqual((ROOT / name).read_text(), snapshots[name])
                step['instruction_hashes'][bundle[-1]] = '0' * 64
                with self.assertRaisesRegex(ValueError, 'instructions changed'):
                    cb.snapshots(step)
        reviewer = cb.profile(dict(agent='qa-result-reviewer', review_target=dict(scope='stubs')), {})
        self.assertIn('docs/STUBS.md', reviewer['documents'])
        self.assertFalse(set(bundle) & reviewer['documents'].keys())
        other = cb.profile(dict(agent='qa-feature-tester'), {})
        self.assertFalse(set(bundle) & other['documents'].keys())

    def test_new_package_rejects_retired_skill_and_old_archive_remains_readable(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive = build_package(ROOT, root / 'release', '2026-12-11')
            with zipfile.ZipFile(archive) as source:
                original = {name: source.read(name) for name in source.namelist()}
                source.extractall(root / 'unpacked')
            for version in ('2.3.30', '2.3.31'):
                with self.subTest(version=version):
                    entries = dict(original)
                    for name in RETIRED_STUB_FILES:
                        entries['qa-agent/' + name] = b'Synthetic legacy skill\n'
                    entries['qa-agent/VERSION'] = (version + '\n').encode()
                    extension = json.loads(entries['qa-agent/gigacode-extension.json'])
                    extension['version'] = version
                    entries['qa-agent/gigacode-extension.json'] = json.dumps(extension).encode()
                    manifest = json.loads(entries['qa-agent/PACKAGE_MANIFEST.json'])
                    manifest['version'] = version
                    manifest['files'] = [dict(path=path.removeprefix('qa-agent/'), size=len(data), sha256=digest(data))
                                         for path, data in entries.items() if not path.endswith('/PACKAGE_MANIFEST.json')]
                    entries['qa-agent/PACKAGE_MANIFEST.json'] = json.dumps(manifest).encode()
                    fixture = root / ('synthetic-' + version + '.zip')
                    with zipfile.ZipFile(fixture, 'w') as bundle:
                        for name, data in entries.items():
                            bundle.writestr(name, data)
                    before = fixture.read_bytes()
                    if version == '2.3.30':
                        self.assertEqual(version, verify_archive(fixture)['version'])
                    else:
                        with self.assertRaisesRegex(ValueError, 'retired qa-stub-contract'):
                            verify_archive(fixture)
                    self.assertEqual(before, fixture.read_bytes())
            package = root / 'unpacked/qa-agent'
            info, files = validate(package)
            self.assertEqual(7, info['skill_count'])
            self.assertIn('skills/sbermock-stubs/SKILL.md', files)
            for name in RETIRED_STUB_FILES:
                path = package / name
                path.parent.mkdir(parents=True)
                path.write_bytes(b'Synthetic legacy skill\n')
            with self.assertRaisesRegex(ValueError, 'retired qa-stub-contract'):
                package_info(package)
            with self.assertRaisesRegex(ValueError, 'retired qa-stub-contract'):
                build_package(package, root / 'invalid', '2026-12-11')


if __name__ == '__main__':
    unittest.main()
