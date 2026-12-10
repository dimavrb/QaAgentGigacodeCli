"""Temporary bridge to the existing validators, shared by both CLI generations."""
from pathlib import Path
import sys

PACKAGE_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = str(PACKAGE_ROOT / 'scripts')
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

import agent_runtime as runtime
import process_control as processes
import qa_files as files
import qa_project as project
import qa_task_create as creator
import qa_tasks as tasks
import task_exchange as exchange
