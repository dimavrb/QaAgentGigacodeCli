#!/usr/bin/env python3
"""Build the standalone probe, independently of the full QA-agent release."""
import argparse
import hashlib
import json
from pathlib import Path
import stat
import zipfile

EXTENSION = Path(__file__).resolve().parent / 'extension'
FILES = ('gigacode-extension.json', 'PROBE.md', 'agents/qa-native-probe-runner.md',
         'skills/native-python-probe/SKILL.md',
         'skills/native-python-probe/scripts/probe.py',
         'skills/native-python-probe/scripts/probe_support.py')


def build(output: Path) -> Path:
    payload = {}
    for name in FILES:
        source = EXTENSION / name
        if source.is_symlink() or not source.is_file():
            raise ValueError(f'missing or symlinked probe file: {name}')
        payload[name] = source.read_bytes()
    manifest = json.loads(payload['gigacode-extension.json'])
    if manifest.get('name') != 'qa-native-probe' or manifest.get('version') != '0.1.0':
        raise ValueError('unexpected probe identity')
    output.mkdir(parents=True, exist_ok=True)
    archive = output / 'qa-native-probe-0.1.0.zip'
    checksum = archive.with_suffix('.zip.sha256')
    if archive.exists() or checksum.exists():
        raise ValueError('probe archive/checksum already exists; choose a fresh output directory')
    with zipfile.ZipFile(archive, 'x') as bundle:
        for name, data in payload.items():
            info = zipfile.ZipInfo(name, (2026, 12, 10, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (stat.S_IFREG | 0o644) << 16
            bundle.writestr(info, data)
    checksum.write_text(hashlib.sha256(archive.read_bytes()).hexdigest() + '  ' + archive.name + '\n',
                        encoding='utf-8')
    return archive


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', required=True, type=Path)
    args = parser.parse_args()
    try:
        print(build(args.output_dir).resolve())
    except (OSError, ValueError) as exc:
        parser.exit(2, f'Probe build error: {exc}\n')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
