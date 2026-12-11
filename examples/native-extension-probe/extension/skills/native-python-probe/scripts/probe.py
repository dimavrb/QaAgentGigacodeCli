#!/usr/bin/env python3
"""Write a fresh Python-only receipt in a separate project; no CLI/model calls."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys

# Keep the installed extension read-only, including on a manual invocation without -B.
sys.dont_write_bytecode = True
import probe_support


def run(project: Path, run_id: str) -> dict:
    if not project.is_absolute() or not project.is_dir():
        raise ValueError('project-root must be an absolute existing directory')
    project = project.resolve()
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,63}', run_id):
        raise ValueError('run-id must contain 1-64 letters, digits, dots, underscores or hyphens')
    script = Path(__file__).resolve()
    extension = script.parents[3]
    helper = Path(probe_support.__file__).resolve()
    if helper != script.with_name('probe_support.py'):
        raise ValueError('helper must be imported from the installed script directory')
    if project == extension or project in extension.parents or extension in project.parents:
        raise ValueError('extension and project must be separate, non-overlapping directories')
    if Path.cwd().resolve() != project:
        raise ValueError('cwd must equal project-root; do not run from the extension directory')
    manifest = json.loads((extension / 'gigacode-extension.json').read_text(encoding='utf-8'))
    if manifest.get('name') != 'qa-native-probe' or manifest.get('version') != '0.1.0':
        raise ValueError('unexpected native probe manifest')

    destination = project / '.qa-native-probe'
    if destination.is_symlink():
        raise ValueError('result directory must not be a symlink')
    destination.mkdir(exist_ok=True)
    if destination.resolve().parent != project:
        raise ValueError('result directory must stay inside the project')
    result_path = destination / (run_id + '.json')
    receipt = {
        'schema_version': 1,
        'probe': manifest['name'],
        'probe_version': manifest['version'],
        'run_id': run_id,
        'status': 'python_completed',
        'created_at': datetime.now(timezone.utc).isoformat(),
        'project_root': str(project),
        'cwd': str(Path.cwd().resolve()),
        'extension_root': str(extension),
        'invoked_script': sys.argv[0],
        'result_path': str(result_path),
        'python': {'executable': sys.executable, 'version': sys.version},
        'script': {'path': str(script), 'sha256': probe_support.file_sha256(script)},
        'helper': {'path': str(helper), 'sha256': probe_support.file_sha256(helper),
                   'challenge_sha256': probe_support.challenge_sha256(run_id)},
    }
    # Exclusive creation also rejects an existing file or symlink; never replace evidence.
    with result_path.open('x', encoding='utf-8') as stream:
        stream.write(json.dumps(receipt, ensure_ascii=False, indent=2) + '\n')
    if json.loads(result_path.read_text(encoding='utf-8')) != receipt:
        raise ValueError('Python readback differs from the written receipt')
    return {'status': receipt['status'], 'run_id': run_id,
            'result_path': str(result_path), 'sha256': probe_support.file_sha256(result_path)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project-root', required=True, type=Path)
    parser.add_argument('--run-id', required=True)
    args = parser.parse_args()
    if not Path(sys.argv[0]).is_absolute():
        parser.error('invoke probe.py by absolute path')
    try:
        summary = run(args.project_root, args.run_id)
    except (OSError, ValueError, KeyError) as exc:
        print(f'Native probe error: {exc}', file=sys.stderr)
        return 2
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
