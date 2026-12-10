"""Read runner boundaries and persistent artifacts; no live PostgreSQL or model."""
import importlib.util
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
SKILL = ROOT / '.gigacode/skills/postgres-query'
SCRIPT = SKILL / 'scripts/psql_read.py'
SPEC = importlib.util.spec_from_file_location('postgres_skill_read', SCRIPT)
READER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(READER)


class ReadBoundaryTests(unittest.TestCase):
    def test_reads_keep_literals_comments_case_and_catalog_query_intact(self):
        for sql in ('SELECT CASE WHEN true THEN 1 ELSE 2 END;',
                    '/* outer /* nested */ */ WITH x AS (SELECT 1) SELECT * FROM x; -- end',
                    'SELECT $$COMMIT; \\! command$$, $tag$DELETE$tag$, \'it\'\'s; ok\'',
                    'SELECT "update", "a; b" FROM "schema"."table"',
                    'SELECT 1::integer', 'SHOW server_version',
                    'EXPLAIN SELECT 1', 'EXPLAIN (FORMAT JSON) SELECT 1', READER.IDENTITY_SQL,
                    (SKILL / 'references/catalog.sql').read_text()):
            with self.subTest(sql=sql[:70]):
                self.assertEqual(sql, READER.read_statement(sql))

    def test_mutations_and_transaction_escape_never_launch_psql(self):
        for sql in ('DELETE FROM app.users', 'SELECT 1; COMMIT; DELETE FROM app.users',
                    'SELECT 1; /* x */ SELECT 2',
                    'SELECT 1 -- comment\r; COMMIT; DELETE FROM app.users',
                    'SELECT 1; -- comment\rSELECT 2',
                    'WITH x AS (DELETE FROM app.users RETURNING *) SELECT * FROM x',
                    'SELECT * INTO app.backup FROM app.users',
                    'EXPLAIN ANALYZE SELECT 1', 'SELECT * FROM app.users FOR SHARE',
                    'EXPLAIN ANALYSE SELECT 1', 'EXPLAIN ("analyze" true) SELECT 1',
                    '\\! touch sentinel', "SELECT 1 \\gexec", "SELECT :'sql'",
                    "SELECT E'bad\\'; COMMIT; --'", 'SELECT 1;;',
                    "SELECT 'unterminated", 'SELECT $$unterminated', 'SELECT 1 /*',
                    'BEGIN READ WRITE', '-- no statement', ''):
            with self.subTest(sql=sql), patch.object(READER.subprocess, 'run') as run:
                with self.assertRaises(ValueError):
                    READER.run_read('stage-reader', sql)
                run.assert_not_called()

    def test_function_side_effects_require_agent_review_beyond_lexical_gate(self):
        # This deliberately documents the boundary: the lexical gate cannot
        # establish that a function/view/foreign table has no external effects.
        sql = 'SELECT app.unknown_function()'
        self.assertEqual(sql, READER.read_statement(sql))

    def test_psql_has_explicit_read_only_transaction_and_no_shell(self):
        sql = "SELECT 'literal; value'"
        with patch.object(READER.subprocess, 'run', return_value=
                          subprocess.CompletedProcess([], 0, 'value\n', '')) as run:
            self.assertEqual('value\n', READER.run_read('stage-reader', sql))
        command = run.call_args.args[0]
        self.assertEqual('psql', command[0])
        self.assertTrue({'-X', '-w', 'ON_ERROR_STOP=1', '--dbname=service=stage-reader'} <= set(command))
        commands = [command[i + 1] for i, arg in enumerate(command) if arg == '-c']
        self.assertEqual('BEGIN READ ONLY', commands[0])
        self.assertEqual([sql, 'ROLLBACK'], commands[-2:])
        self.assertIn("SET LOCAL statement_timeout = '30s'", commands)
        self.assertIn("SET LOCAL lock_timeout = '3s'", commands)
        self.assertIn('SET LOCAL search_path = pg_catalog', commands)
        self.assertFalse(run.call_args.kwargs.get('shell', False))
        self.assertEqual('10', run.call_args.kwargs['env']['PGCONNECT_TIMEOUT'])

    def test_service_injection_and_invalid_timeout_are_rejected(self):
        for service, timeout in [('stage password=secret', 30), ('postgresql://secret@host/db', 30),
                                 ('stage\nother', 30), ('stage', 0), ('stage', 301)]:
            with self.subTest(service=service, timeout=timeout), patch.object(READER.subprocess, 'run') as run:
                with self.assertRaises(ValueError):
                    READER.run_read(service, 'SELECT 1', timeout=timeout)
                run.assert_not_called()

    def test_failure_redacts_psql_output_and_timeout_does_not_retry(self):
        with patch.object(READER.subprocess, 'run', return_value=
                          subprocess.CompletedProcess([], 3, 'secret-data', 'ERROR: 42P01 password=secret')) as run:
            with self.assertRaises(ValueError) as error:
                READER.run_read('stage', 'SELECT 1')
            self.assertNotIn('secret', str(error.exception))
            self.assertIn('42P01', str(error.exception))
            self.assertEqual(1, run.call_count)
        with patch.object(READER.subprocess, 'run', side_effect=subprocess.TimeoutExpired('psql', 50)) as run:
            with self.assertRaisesRegex(ValueError, 'no automatic retry'):
                READER.run_read('stage', 'SELECT 1')
            self.assertEqual(1, run.call_count)


class ReadCLITests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        fixture = self.root / 'psql'
        fixture.write_text(f'#!{sys.executable}\n' +
                           'import json, os, pathlib, sys\n'
                           'pathlib.Path(os.environ["PSQL_LOG"]).write_text(json.dumps(sys.argv[1:]))\n'
                           'print(os.environ["PSQL_RESULT"])\n'
                           'sys.exit(int(os.environ.get("PSQL_EXIT", "0")))\n')
        fixture.chmod(0o700)
        self.env = dict(os.environ, PATH=str(self.root) + os.pathsep + os.environ.get('PATH', ''),
                        PSQL_LOG=str(self.root / 'arguments.json'),
                        PSQL_RESULT=json.dumps({'identity': {'database': 'fixture'}, 'relations': []}))
        self.output = self.root / 'private state/catalog.json'

    def cli(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), '--service', 'stage', *args],
                              env=self.env, capture_output=True, text=True, timeout=10)

    def test_capture_survives_repeat_call_and_creates_private_files(self):
        for _ in range(2):
            result = self.cli('--sql-file', str(SKILL / 'references/catalog.sql'),
                              '--json', '--output', str(self.output))
            self.assertEqual(0, result.returncode, result.stderr)
            self.assertEqual('', result.stdout)
            self.assertEqual('fixture', json.loads(self.output.read_text())['identity']['database'])
            self.assertEqual(0o600, stat.S_IMODE(self.output.stat().st_mode))
            self.assertEqual(0o700, stat.S_IMODE(self.output.parent.stat().st_mode))
        argv = json.loads((self.root / 'arguments.json').read_text())
        self.assertIn((SKILL / 'references/catalog.sql').read_text(), argv)

    def test_failed_or_malformed_capture_preserves_previous_map(self):
        READER.save_private(self.output, 'previous map')
        for output, exit_code in [('password=secret', '3'), ('not json', '0')]:
            with self.subTest(exit_code=exit_code):
                self.env.update(PSQL_RESULT=output, PSQL_EXIT=exit_code)
                result = self.cli('--probe', '--output', str(self.output))
                self.assertEqual(2, result.returncode)
                self.assertNotIn('password=secret', result.stderr + result.stdout)
                self.assertEqual('previous map', self.output.read_text())
                self.assertEqual(['catalog.json'], [p.name for p in self.output.parent.iterdir()])

    def test_cli_rejects_writes_without_starting_client(self):
        sql = self.root / 'write.sql'
        sql.write_text('UPDATE app.users SET active = false')
        result = self.cli('--sql-file', str(sql))
        self.assertEqual(2, result.returncode)
        self.assertFalse((self.root / 'arguments.json').exists())


if __name__ == '__main__':
    unittest.main()
