"""Read CLI metadata without treating advertised flags as behavioral admission."""
from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

from . import _compat as legacy

BEHAVIOR_CHECKS = ('structured_result', 'tool_restrictions', 'path_restrictions',
                   'timeout', 'cancellation', 'background_survival', 'scoped_mcp',
                   'durable_result')


def host_inventory():
    checks = {}
    for name, operation in (
            ('process_identity', lambda: legacy.processes.identity(os.getpid())),
            ('process_inspection', lambda: legacy.processes.group_alive(os.getpgrp()))):
        try:
            checks[name] = dict(status='available' if operation() else 'unavailable')
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            checks[name] = dict(status='unavailable', diagnostic=str(exc))
    return checks


def inspect_runtime(*, executable=None, config=None):
    runtime = legacy.runtime.load_runtime(config, executable=executable)
    report = dict(schema_version=1, kind='runtime_capability_inventory',
                  observed_at=datetime.now(timezone.utc).isoformat(),
                  package_version=(legacy.PACKAGE_ROOT / 'VERSION').read_text(encoding='utf-8').strip(),
                  backend=runtime['backend'], requested_executable=runtime['executable'],
                  python_version=sys.version.split()[0], platform=sys.platform,
                  status='blocked', production_ready=False, model_contacted=False,
                  host_checks=host_inventory(),
                  behavioral_checks={name: 'unverified' for name in BEHAVIOR_CHECKS},
                  diagnostics=[])
    if any(item['status'] != 'available' for item in report['host_checks'].values()):
        report['diagnostics'].append(dict(code='host_capability_unavailable',
            message='Local process ownership/inspection cannot be verified in this environment'))
    path = shutil.which(runtime['executable'])
    if path is None:
        report['diagnostics'].append(dict(code='cli_unavailable', message='CLI executable was not found'))
        return report
    path = str(Path(path).resolve())
    report['executable'] = path
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(65536), b''):
            digest.update(chunk)
    report['cli_executable_sha256'] = digest.hexdigest()
    required = legacy.runtime.ISOLATION_FLAGS + ['--mcp-config', '--allowed-tools']
    try:
        help_result = subprocess.run([path, '--help'], capture_output=True, text=True, timeout=15)
        version = subprocess.run([path, '--version'], capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired) as exc:
        report['diagnostics'].append(dict(code='cli_metadata_unavailable', message=str(exc)))
        return report
    report['cli_version'] = version.stdout.strip() if version.returncode == 0 else None
    text = help_result.stdout + '\n' + help_result.stderr
    report['advertised_flags'] = {flag: bool(re.search(
        r'(?<![\w-])' + re.escape(flag) + r'(?![\w-])', text)) for flag in required}
    if help_result.returncode or version.returncode or not all(report['advertised_flags'].values()):
        report['diagnostics'].append(dict(code='cli_contract_incomplete',
                                          message='Required metadata or advertised flags are missing'))
    elif all(item['status'] == 'available' for item in report['host_checks'].values()):
        report['status'] = 'unverified'
    report['diagnostics'].append(dict(code='behavioral_admission_required',
        message='Help/version checks do not verify isolation, cancellation or background execution'))
    return report
