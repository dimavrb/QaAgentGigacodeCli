#!/usr/bin/env python3
"""Run one reviewed read statement through psql in a read-only transaction."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile


IDENTITY_SQL = """SELECT json_build_object(
    'database', current_database(), 'database_oid',
    (SELECT oid FROM pg_catalog.pg_database WHERE datname = current_database()),
    'user', current_user, 'server_address', inet_server_addr(),
    'server_port', inet_server_port(),
    'server_version_num', current_setting('server_version_num'),
    'in_recovery', pg_is_in_recovery())"""


def read_statement(sql: str) -> str:
    """Conservative lexical gate, not a SQL parser or a side-effect proof.

    psql -c sends SQL directly to the server. Reject multiple statements and
    transaction/session controls so input cannot escape BEGIN READ ONLY.
    Strings and identifiers may contain SQL-looking text; nested comments work.
    """
    tokens = []
    i = 0
    ended = False
    while i < len(sql):
        if sql[i].isspace():
            i += 1
            continue
        if sql.startswith('--', i):
            end = re.search(r'[\r\n]', sql[i + 2:])
            i = len(sql) if end is None else i + 2 + end.end()
            continue
        if sql.startswith('/*', i):
            i += 2
            depth = 1
            while i < len(sql) and depth:
                if sql.startswith('/*', i):
                    depth += 1
                    i += 2
                elif sql.startswith('*/', i):
                    depth -= 1
                    i += 2
                else:
                    i += 1
            if depth:
                raise ValueError('unterminated comment')
            continue
        if ended:
            raise ValueError('only one SQL statement is allowed')
        char = sql[i]
        if char in "'\"":
            quote = char
            # Backslash strings are deliberately excluded to avoid differences
            # between E strings and standard_conforming_strings server settings.
            i += 1
            while i < len(sql):
                if sql[i] == '\\':
                    raise ValueError('backslash escapes are not supported; use dollar quoting')
                if sql[i] == quote:
                    if i + 1 < len(sql) and sql[i + 1] == quote:
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            else:
                raise ValueError('unterminated quoted value')
            tokens.append('<quoted>')
        elif char == '$':
            match = re.match(r'\$(?:[A-Za-z_][A-Za-z_0-9]*)?\$', sql[i:])
            if not match:
                raise ValueError('unsupported dollar token')
            delimiter = match.group()
            end = sql.find(delimiter, i + len(delimiter))
            if end < 0:
                raise ValueError('unterminated dollar string')
            i = end + len(delimiter)
            tokens.append('<quoted>')
        elif char == ';':
            ended = True
            i += 1
        elif char == '\\' or char == ':':
            if sql.startswith('::', i):
                i += 2
            else:
                raise ValueError('psql commands and variable substitution are not allowed')
        elif char.isalpha() or char == '_':
            match = re.match(r'\w[\w$]*', sql[i:], re.UNICODE)
            tokens.append(match.group().upper())
            i += len(match.group())
        else:
            i += 1
    if not tokens or tokens[0] not in {'SELECT', 'WITH', 'SHOW', 'EXPLAIN'}:
        raise ValueError('expected SELECT, WITH, SHOW or EXPLAIN')
    forbidden = {'INSERT', 'UPDATE', 'DELETE', 'MERGE', 'INTO', 'CALL', 'DO',
                 'CREATE', 'ALTER', 'DROP', 'TRUNCATE', 'COPY', 'GRANT', 'REVOKE',
                 'SET', 'RESET', 'BEGIN', 'START', 'COMMIT', 'ROLLBACK',
                 'SAVEPOINT', 'RELEASE', 'PREPARE', 'EXECUTE', 'DISCARD', 'ANALYZE', 'ANALYSE',
                 'VACUUM', 'REFRESH', 'LOCK', 'FOR'}
    if forbidden.intersection(tokens):
        raise ValueError('statement requires the separately confirmed operation workflow')
    if tokens[0] == 'EXPLAIN':
        body = next((i for i, token in enumerate(tokens[1:], 1)
                     if token in {'SELECT', 'WITH', 'VALUES', 'TABLE'}), len(tokens))
        if '<quoted>' in tokens[1:body]:
            raise ValueError('quoted EXPLAIN options are not supported')
    return sql


def run_read(service: str, sql: str, *, timeout: int = 30) -> str:
    if not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]{0,62}', service):
        raise ValueError('service must be a simple libpq service name')
    if not 1 <= timeout <= 300:
        raise ValueError('timeout must be between 1 and 300 seconds')
    read_statement(sql)
    env = os.environ.copy()
    env['PGCONNECT_TIMEOUT'] = '10'
    # Do not echo query text / server error detail, which may contain data.
    command = ['psql', '-X', '-w', '-q', '-A', '-t',
               '--dbname=service=' + service, '-v', 'ON_ERROR_STOP=1',
               '-v', 'VERBOSITY=sqlstate', '-v', 'SHOW_CONTEXT=never',
               '-c', 'BEGIN READ ONLY',
               '-c', f"SET LOCAL statement_timeout = '{timeout}s'",
               '-c', "SET LOCAL lock_timeout = '3s'",
               '-c', "SET LOCAL search_path = pg_catalog",
               '-c', 'SET LOCAL standard_conforming_strings = on',
               '-c', sql, '-c', 'ROLLBACK']
    try:
        result = subprocess.run(command, env=env, capture_output=True, text=True,
                                encoding='utf-8', timeout=timeout + 20)
    except subprocess.TimeoutExpired as exc:
        raise ValueError('psql timed out; no automatic retry') from exc
    if result.returncode:
        # Connection errors may echo credentials from a misconfigured service.
        states = sorted(set(re.findall(r'\b(?:ERROR|FATAL|PANIC):\s+([0-9A-Z]{5})\b', result.stderr)))
        detail = ' (SQLSTATE ' + ', '.join(states) + ')' if states else ''
        raise ValueError(f'psql exited with code {result.returncode}{detail}; inspect locally')
    return result.stdout


def save_private(path: Path, text: str) -> None:
    """Atomic replacement: a failed query must not truncate an existing map."""
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix='.' + path.name + '.', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            stream.write(text)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--service', required=True)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--sql-file', type=Path)
    source.add_argument('--probe', action='store_true')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--json', action='store_true', help='Validate JSON before saving output')
    parser.add_argument('--timeout', type=int, default=30)
    args = parser.parse_args()
    try:
        sql = IDENTITY_SQL if args.probe else args.sql_file.read_text(encoding='utf-8')
        output = run_read(args.service, sql, timeout=args.timeout)
        if args.probe or args.json:
            json.loads(output)  # Do not persist a malformed identity response.
        if args.output:
            save_private(args.output, output)
        else:
            sys.stdout.write(output)
        return 0
    except (OSError, ValueError) as exc:
        print(f'PostgreSQL read failed: {exc}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
