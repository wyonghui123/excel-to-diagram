"""conftest for tools/tests/ - add tools/ to sys.path so `from manifest_utils import ...` works.

同时把汇总写入 test.py 的 PROGRESS_FILE（与 meta/tests/conftest.py 同一协议），
否则 test.py --file tools/tests/... 会因缺 total 判为 RESULT-UNTRUSTED。
"""
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

_TOOLS_DIR = Path(__file__).resolve().parent.parent
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

_PROGRESS_START = time.time()
_COUNTS = {'total': 0, 'completed': 0, 'passed': 0, 'failed': 0, 'skipped': 0, 'errors': 0}
_SEEN = set()


def _progress_file():
    path = os.environ.get('PROGRESS_FILE')
    return Path(path) if path else None


def _write_progress(status, message=''):
    path = _progress_file()
    if not path:
        return
    data = {
        'timestamp': datetime.now().isoformat(),
        'status': status,
        'progress': dict(_COUNTS, percentage=(
            round(_COUNTS['completed'] * 100.0 / _COUNTS['total'], 1) if _COUNTS['total'] else 0.0
        )),
        'timing': {'elapsed_seconds': round(time.time() - _PROGRESS_START, 1)},
        'message': message,
    }
    try:
        tmp = path.with_suffix('.tmp')
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        tmp.replace(path)
    except Exception:
        pass


def pytest_collection_finish(session):
    _COUNTS['total'] = len(session.items) or getattr(session, 'testscollected', 0)
    _write_progress('running')


def pytest_runtest_logreport(report):
    nodeid = getattr(report, 'nodeid', '')
    if report.when == 'setup':
        if report.failed:
            _COUNTS['errors'] += 1
            _COUNTS['completed'] += 1
            _SEEN.add(nodeid)
        elif report.skipped:
            _COUNTS['skipped'] += 1
            _COUNTS['completed'] += 1
            _SEEN.add(nodeid)
    elif report.when == 'call':
        if nodeid in _SEEN:
            return
        _SEEN.add(nodeid)
        _COUNTS['completed'] += 1
        if report.passed:
            _COUNTS['passed'] += 1
        elif report.failed:
            _COUNTS['failed'] += 1
        elif report.skipped:
            _COUNTS['skipped'] += 1
    _write_progress('running')


def pytest_sessionfinish(session, exitstatus):
    _write_progress(
        'completed',
        f"完成: {_COUNTS['passed']} 通过, {_COUNTS['failed']} 失败, {_COUNTS['errors']} 错误",
    )
