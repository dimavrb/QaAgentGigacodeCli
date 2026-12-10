#!/usr/bin/env python3
"""Stable local entry point for the QA application API."""
from pathlib import Path
import sys

_PACKAGE_ROOT = str(Path(__file__).resolve().parents[1])
_SCRIPTS = str(Path(__file__).resolve().parent)
for _path in (_PACKAGE_ROOT, _SCRIPTS):
    if _path in sys.path:
        sys.path.remove(_path)
    sys.path.insert(0, _path)

from qa_agent.cli import main


if __name__ == '__main__':
    raise SystemExit(main())
