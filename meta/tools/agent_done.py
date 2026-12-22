# -*- coding: utf-8 -*-
"""Agent 交付前聚合验收（只读门禁 + 可选受影响测试）。

用法：
  python -m meta.tools.agent_done [--root DIR] [--tests a.py,b.py]
      [--skip check_id,...] [--json out.json]

默认检查：masterdata_registry --check、masterdata_meta_gate --strict、
lint_metamodel --master-data、sync_schema sqlite/pg snapshot、
ssot_lint 全量（统一元数据审计出口，覆盖 packs/checks/artifact_drift/artifacts/
exemptions；MD-META-08 报告契约）。
退出码：0 全通过；1 存在失败；2 运行异常。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Sequence

CHECKS: Sequence[tuple] = (
    ('masterdata_registry',
     ['-m', 'meta.tools.masterdata_registry', '--check']),
    ('masterdata_meta_gate',
     ['-m', 'meta.tools.masterdata_meta_gate', '--strict']),
    ('lint_metamodel_master_data',
     ['-m', 'meta.tools.lint_metamodel', '--master-data']),
    ('schema_snapshot_sqlite',
     ['-m', 'meta.tools.sync_schema', '--check', '--against', 'snapshot']),
    ('schema_snapshot_pg',
     ['-m', 'meta.tools.sync_schema', '--check', '--against', 'snapshot',
      '--source', 'postgresql']),
    ('ssot_lint',
     ['-m', 'meta.tools.ssot_lint']),
    ('party_merge_registry',
     ['-m', 'meta.tools.party_merge_registry', '--check']),
    ('legacy_registry',
     ['-m', 'meta.tools.legacy_registry', '--check']),
)


def _detect_root() -> Path:
    try:
        proc = subprocess.run(
            ['git', 'rev-parse', '--show-toplevel'],
            cwd=str(Path.cwd()), capture_output=True, text=True, timeout=5)
        if proc.returncode == 0:
            lines = [x for x in (proc.stdout or '').strip().splitlines() if x.strip()]
            if lines and (Path(lines[0]) / 'meta').is_dir():
                return Path(lines[0])
    except Exception:  # noqa: BLE001
        pass
    return Path(__file__).resolve().parents[2]


def _run_command(argv: Sequence[str], cwd: Path, timeout: int = 300) -> Dict[str, object]:
    started = time.monotonic()
    try:
        proc = subprocess.run(
            list(argv), cwd=str(cwd), capture_output=True, text=True, timeout=timeout)
        output = ((proc.stderr or '') + (proc.stdout or '')).strip()
        return {
            'ok': proc.returncode == 0,
            'returncode': proc.returncode,
            'duration_ms': int((time.monotonic() - started) * 1000),
            'tail': output.splitlines()[-20:],
        }
    except Exception as exc:  # noqa: BLE001
        return {
            'ok': False,
            'returncode': -1,
            'duration_ms': int((time.monotonic() - started) * 1000),
            'tail': ['%s: %s' % (type(exc).__name__, exc)],
        }


def _git_dirty(root: Path) -> List[str]:
    proc = subprocess.run(
        ['git', 'status', '--porcelain'], cwd=str(root),
        capture_output=True, text=True)
    if proc.returncode != 0:
        return []
    return [line for line in (proc.stdout or '').splitlines() if line.strip()]


def _test_command(root: Path, tests: str) -> List[str]:
    entry = root / 'scripts' / 'test_entry.py'
    return [sys.executable, str(entry), '--root', str(root), '--file', tests]


def run_all(root: Path, *, tests: Optional[str] = None,
            skip: Sequence[str] = ()) -> Dict[str, object]:
    root = Path(root)
    skipped = {str(x).strip() for x in skip if str(x).strip()}
    results: List[Dict[str, object]] = []
    for check_id, args in CHECKS:
        if check_id in skipped:
            continue
        outcome = _run_command([sys.executable] + list(args), root)
        outcome['id'] = check_id
        results.append(outcome)
    if tests:
        outcome = _run_command(_test_command(root, tests), root, timeout=600)
        outcome['id'] = 'tests'
        results.append(outcome)
    failed = [item for item in results if not item['ok']]
    return {
        'ok': not failed,
        'root': str(root),
        'checks': results,
        'summary': {
            'total': len(results),
            'passed': len(results) - len(failed),
            'failed': len(failed),
        },
        'dirty_files': _git_dirty(root),
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='Agent 交付前聚合验收')
    parser.add_argument('--root', default=str(_detect_root()))
    parser.add_argument('--tests', help='受影响测试文件（逗号分隔，可选）')
    parser.add_argument('--skip', default='', help='跳过的 check_id（逗号分隔）')
    parser.add_argument('--json', metavar='PATH', help='输出证据 JSON 到文件')
    args = parser.parse_args(argv)
    try:
        report = run_all(
            Path(args.root), tests=args.tests,
            skip=[x for x in args.skip.split(',') if x.strip()])
    except Exception as exc:  # noqa: BLE001
        print('ERROR: agent_done 运行异常: %s' % exc, file=sys.stderr)
        return 2
    if args.json:
        Path(args.json).write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    for item in report['checks']:
        tag = 'OK' if item['ok'] else 'FAIL'
        print('[%s] %s (%sms)' % (tag, item['id'], item['duration_ms']))
        if not item['ok']:
            for line in item.get('tail') or []:
                print('     %s' % line)
    summary = report['summary']
    print('agent_done: %d/%d passed, dirty_files=%d' % (
        summary['passed'], summary['total'], len(report['dirty_files'])))
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
