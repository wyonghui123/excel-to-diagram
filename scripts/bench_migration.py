# -*- coding: utf-8 -*-
"""SQLite 迁移耗时基准（只读源库，产物写临时目录）。

用途：为 docs/specs/spec-tenant-model-2026-11-17/sqlite-migration-feasibility-2026-11-21.md
提供实测数据：整库文件拷贝 / VACUUM INTO / backup API / integrity_check / 逐表对账。

源库以 ``mode=ro`` 打开，不做任何写入；备份产物默认在测量后删除。

用法：
    python scripts/debug/verify/bench_migration.py --source meta/backups/xxx.bak
    python scripts/debug/verify/bench_migration.py --source ... --keep
"""

from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import sys
import tempfile
import time
from pathlib import Path


def _ro_uri(path: Path) -> str:
    return "file:{}?mode=ro".format(path.resolve().as_posix())


def _tables(conn: sqlite3.Connection) -> list:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
    ).fetchall()
    return [r[0] for r in rows]


def _counts(conn: sqlite3.Connection, tables: list) -> dict:
    out = {}
    for name in tables:
        try:
            out[name] = conn.execute('SELECT COUNT(*) FROM "{}"'.format(name)).fetchone()[0]
        except sqlite3.Error as exc:  # 虚拟表 / 视图异常不阻断
            out[name] = 'ERR:{}'.format(exc)
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--source', required=True)
    parser.add_argument('--workdir', default=None)
    parser.add_argument('--keep', action='store_true')
    args = parser.parse_args()

    source = Path(args.source)
    if not source.exists():
        print('source not found: {}'.format(source))
        return 2
    workdir = Path(args.workdir) if args.workdir else Path(tempfile.mkdtemp(prefix='bench_mig_'))
    workdir.mkdir(parents=True, exist_ok=True)

    report = {
        'source': str(source),
        'source_mib': round(source.stat().st_size / 1024 / 1024, 1),
        'workdir': str(workdir),
        'sqlite_version': sqlite3.sqlite_version,
    }

    # 1) 裸文件拷贝（仅在无写入时一致，作为下限基线）
    t0 = time.perf_counter()
    copy_path = workdir / 'copy.db'
    shutil.copy2(source, copy_path)
    report['copy_sec'] = round(time.perf_counter() - t0, 3)

    conn_ro = sqlite3.connect(_ro_uri(source), uri=True)
    report['journal_mode'] = conn_ro.execute('PRAGMA journal_mode').fetchone()[0]

    # 2) VACUUM INTO（事务一致快照 + 重建）
    t0 = time.perf_counter()
    vacuum_path = workdir / 'vacuum.db'
    conn_ro.execute("VACUUM INTO '{}'".format(vacuum_path.as_posix().replace("'", "''")))
    report['vacuum_into_sec'] = round(time.perf_counter() - t0, 3)
    report['vacuum_mib'] = round(vacuum_path.stat().st_size / 1024 / 1024, 1)

    # 3) backup API（分块，可重复调用追平）
    t0 = time.perf_counter()
    api_path = workdir / 'api.db'
    dst = sqlite3.connect(str(api_path))
    steps = {'n': 0}

    def _progress(_status, _remaining, _total):
        steps['n'] += 1

    conn_ro.backup(dst, pages=2048, progress=_progress)
    dst.close()
    report['backup_api_sec'] = round(time.perf_counter() - t0, 3)
    report['backup_api_steps'] = steps['n']

    # 4) 目标库 integrity_check
    t0 = time.perf_counter()
    dst_ro = sqlite3.connect(str(api_path))
    report['integrity_check'] = dst_ro.execute('PRAGMA integrity_check').fetchone()[0]
    report['integrity_sec'] = round(time.perf_counter() - t0, 3)

    # 5) 逐表对账（切换前必须付的成本）
    tables = _tables(conn_ro)
    t0 = time.perf_counter()
    src_counts = _counts(conn_ro, tables)
    report['count_source_sec'] = round(time.perf_counter() - t0, 3)
    t0 = time.perf_counter()
    dst_counts = _counts(dst_ro, tables)
    report['count_target_sec'] = round(time.perf_counter() - t0, 3)
    diff = {k: (src_counts[k], dst_counts.get(k)) for k in src_counts if src_counts[k] != dst_counts.get(k)}
    report['table_total'] = len(tables)
    report['count_mismatch'] = len(diff)
    report['count_mismatch_sample'] = dict(list(diff.items())[:5])

    for c in (conn_ro, dst_ro):
        c.close()

    if not args.keep:
        for p in (copy_path, vacuum_path, api_path):
            try:
                p.unlink()
            except OSError:
                pass

    out = workdir / 'bench.json'
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())
