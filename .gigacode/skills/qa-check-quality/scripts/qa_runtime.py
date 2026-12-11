#!/usr/bin/env python3
"""Locate this native QA package from the skill path and run info/init/doctor."""
from pathlib import Path
import json
import sys

sys.dont_write_bytecode = True


def package_root() -> Path:
    script = Path(__file__).resolve()
    candidate = script.parents[3]
    if candidate.name == '.gigacode':
        candidate = candidate.parent
    # A compatible project install copies this skill into the app's .gigacode.
    # Only the fixed portable location is admitted; qa_project then verifies binding/hashes.
    metadata = candidate / '.qa-agent/install.json'
    if metadata.is_file() and not metadata.is_symlink():
        value = json.loads(metadata.read_text(encoding='utf-8'))
        if (isinstance(value, dict) and value.get('package_name') == 'qa-agent'
                and value.get('package_root') == '.qa-agent/package'):
            return candidate / '.qa-agent/package'
        raise ValueError('invalid portable QA package location')
    if not (candidate / 'gigacode-extension.json').is_file():
        raise ValueError('QA extension manifest is missing beside the skill resources')
    return candidate


def main() -> int:
    root = package_root()
    # Resolve bundled modules from this package, keeping cwd and outputs in the project.
    sys.path.insert(0, str(root / 'scripts'))
    from qa_project import main as project_main
    return project_main()


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (OSError, ValueError) as exc:
        print(f'QA native runtime error: {exc}', file=sys.stderr)
        raise SystemExit(2)
