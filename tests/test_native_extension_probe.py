"""Exercise the real external probe; local fixtures do not establish native CLI loading."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / 'examples/native-extension-probe'
spec = importlib.util.spec_from_file_location('native_probe_builder', EXAMPLE / 'build_probe.py')
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


class NativeExtensionProbeTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='qa native probe ')
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name).resolve()
        self.extension = self.base / 'installed extension'
        shutil.copytree(EXAMPLE / 'extension', self.extension,
                        ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        self.project = self.base / 'project with spaces'
        self.project.mkdir()
        self.script = self.extension / 'skills/native-python-probe/scripts/probe.py'

    def invoke(self, *, run_id='probe-001', project=None, cwd=None, script=None):
        return subprocess.run([sys.executable, '-B', str(script or self.script),
                               '--project-root', str(project or self.project), '--run-id', run_id],
                              cwd=cwd or self.project, capture_output=True, text=True, timeout=10)

    def snapshot(self):
        return {str(p.relative_to(self.extension)): (p.read_bytes(), p.stat().st_mtime_ns)
                for p in self.extension.rglob('*') if p.is_file()}

    def test_external_script_import_receipt_and_extension_are_preserved(self):
        before = self.snapshot()
        completed = self.invoke()
        self.assertEqual(0, completed.returncode, completed.stderr)
        summary = json.loads(completed.stdout)
        result = self.project / '.qa-native-probe/probe-001.json'
        receipt = json.loads(result.read_text())
        self.assertEqual(str(result), summary['result_path'])
        self.assertEqual(hashlib.sha256(result.read_bytes()).hexdigest(), summary['sha256'])
        self.assertEqual('python_completed', receipt['status'])
        self.assertEqual('probe-001', receipt['run_id'])
        self.assertEqual(str(self.project), receipt['cwd'])
        self.assertEqual(str(self.project), receipt['project_root'])
        self.assertEqual(str(self.extension), receipt['extension_root'])
        self.assertEqual(str(self.script), receipt['invoked_script'])
        self.assertEqual(hashlib.sha256(b'native-import:probe-001').hexdigest(),
                         receipt['helper']['challenge_sha256'])
        for field in ('script', 'helper'):
            path = Path(receipt[field]['path'])
            self.assertTrue(path.is_relative_to(self.extension))
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), receipt[field]['sha256'])
        self.assertEqual(before, self.snapshot())
        self.assertFalse(list(self.extension.rglob('__pycache__')))
        self.assertEqual([result], [p for p in self.project.rglob('*') if p.is_file()])
        self.assertNotIn('native_discovery_passed', receipt)

    def test_existing_receipt_is_not_replaced_and_new_run_has_new_challenge(self):
        self.assertEqual(0, self.invoke().returncode)
        result = self.project / '.qa-native-probe/probe-001.json'
        original = result.read_bytes()
        repeated = self.invoke()
        self.assertEqual(2, repeated.returncode)
        self.assertEqual('', repeated.stdout)
        self.assertEqual(original, result.read_bytes())
        self.assertEqual(0, self.invoke(run_id='probe-002').returncode)
        new = json.loads((result.parent / 'probe-002.json').read_text())
        self.assertNotEqual(json.loads(original)['helper']['challenge_sha256'],
                            new['helper']['challenge_sha256'])

    def test_wrong_cwd_relative_invocation_and_relative_project_are_rejected(self):
        for args, message in [({'cwd': self.base}, 'cwd must equal'),
                              ({'script': Path(os.path.relpath(self.script, self.project))}, 'absolute path'),
                              ({'project': Path('.')}, 'absolute existing directory')]:
            with self.subTest(args=args):
                completed = self.invoke(**args)
                self.assertEqual(2, completed.returncode)
                self.assertIn(message, completed.stderr)
                self.assertFalse((self.project / '.qa-native-probe').exists())

    def test_extension_inside_project_or_project_inside_extension_cannot_fake_probe(self):
        nested = self.extension / 'nested project'
        nested.mkdir()
        for project in (self.base, self.extension, nested):
            with self.subTest(project=project):
                completed = self.invoke(project=project, cwd=project)
                self.assertEqual(2, completed.returncode)
                self.assertIn('non-overlapping', completed.stderr)
                self.assertFalse((project / '.qa-native-probe').exists())

    def test_symlink_directory_and_symlink_receipt_do_not_write_outside_project(self):
        outside = self.base / 'outside'
        outside.mkdir()
        destination = self.project / '.qa-native-probe'
        destination.symlink_to(outside, target_is_directory=True)
        completed = self.invoke()
        self.assertEqual(2, completed.returncode)
        self.assertIn('symlink', completed.stderr)
        self.assertEqual([], list(outside.iterdir()))
        destination.unlink()
        destination.mkdir()
        target = outside / 'existing.json'
        target.write_text('keep original')
        (destination / 'probe-001.json').symlink_to(target)
        self.assertEqual(2, self.invoke().returncode)
        self.assertEqual('keep original', target.read_text())

    def test_invalid_run_id_and_missing_helper_fail_without_receipt(self):
        for run_id in ('../escape', 'with spaces', 'x' * 65):
            with self.subTest(run_id=run_id):
                completed = self.invoke(run_id=run_id)
                self.assertEqual(2, completed.returncode)
                self.assertIn('run-id', completed.stderr)
                self.assertFalse((self.project / '.qa-native-probe').exists())
        self.script.with_name('probe_support.py').unlink()
        completed = self.invoke()
        self.assertNotEqual(0, completed.returncode)
        self.assertIn('probe_support', completed.stderr)
        self.assertFalse((self.project / '.qa-native-probe').exists())

    def test_archive_has_only_probe_resources_and_unpacked_python_runs(self):
        archive = builder.build(self.base / 'release')
        with zipfile.ZipFile(archive) as bundle:
            self.assertEqual(set(builder.FILES), set(bundle.namelist()))
            manifest = json.loads(bundle.read('gigacode-extension.json'))
            self.assertEqual('qa-native-probe', manifest['name'])
            self.assertNotIn('mcpServers', manifest)
            self.assertEqual(1, len([p for p in bundle.namelist() if p.startswith('agents/')]))
            self.assertEqual(1, len([p for p in bundle.namelist() if p.endswith('/SKILL.md')]))
            bundle.extractall(self.base / 'unpacked')
        self.assertEqual(hashlib.sha256(archive.read_bytes()).hexdigest() + '  ' + archive.name + '\n',
                         archive.with_suffix('.zip.sha256').read_text())
        unpacked = self.base / 'unpacked/skills/native-python-probe/scripts/probe.py'
        completed = self.invoke(script=unpacked)
        self.assertEqual(0, completed.returncode, completed.stderr)
        with self.assertRaisesRegex(ValueError, 'already exists'):
            builder.build(archive.parent)


if __name__ == '__main__':
    unittest.main()
