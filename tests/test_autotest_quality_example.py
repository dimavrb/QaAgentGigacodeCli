"""Exercise synthetic assert failures; no application or live model is tested."""
import os
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]


class AutotestQualityExampleTests(unittest.TestCase):
    def run_example(self, fault=None):
        env = dict(os.environ)
        env.pop('QA_EXAMPLE_FAULT', None)
        if fault is not None:
            env['QA_EXAMPLE_FAULT'] = fault
        return subprocess.run(
            [sys.executable, '-m', 'unittest', 'discover',
             '-s', str(ROOT / 'examples/autotest-quality'), '-p', 'test_*.py', '-v'],
            cwd=ROOT, env=env, capture_output=True, text=True, timeout=15)

    def assert_clean_run(self):
        result = self.run_example()
        output = result.stdout + result.stderr
        self.assertEqual(0, result.returncode, output)
        self.assertIn('PaidFilterTest.test_paid_rows_belong_to_current_user', output)
        self.assertIn('Ran 1 test', output)

    def test_discovery_finds_and_runs_the_correct_response(self):
        self.assert_clean_run()

    def test_controlled_faults_hit_target_assert_then_restore(self):
        self.assert_clean_run()
        expected_failures = {
            'status': 'unexpected order status',
            'owner': 'foreign order owner',
            'missing': 'missing own paid order',
            'empty': 'missing own paid order',
            'duplicate': 'unexpected order ids or duplicates',
        }
        for fault, expected in expected_failures.items():
            with self.subTest(fault=fault):
                result = self.run_example(fault)
                output = result.stdout + result.stderr
                self.assertEqual(1, result.returncode, output)
                self.assertIn('AssertionError:', output)
                self.assertIn(expected, output.split('AssertionError:', 1)[1])
                self.assertIn('FAILED (failures=1)', output)
                self.assert_clean_run()

    def test_unknown_fault_is_fixture_error_not_target_assert(self):
        result = self.run_example('unknown')
        output = result.stdout + result.stderr
        self.assertEqual(1, result.returncode, output)
        self.assertIn('ValueError: Unknown synthetic fault', output)
        self.assertIn('FAILED (errors=1)', output)
        self.assertNotIn('AssertionError:', output)


if __name__ == '__main__':
    unittest.main()
