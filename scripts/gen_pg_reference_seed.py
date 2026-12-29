# -*- coding: utf-8 -*-
"""[P2 批 78] 生成 PG 会话种子参考数据快照（menus/permissions/permission_sets 等）。

SQLite 测试库以主库 architecture.db 快照为底（含历史迁移/启动脚本种下的菜单、
权限、权限集数据）；PG 种子只跑 > PG_LEGACY_MAX_VERSION 的迁移，缺这部分参考
数据。本脚本把选定参考表导出为 meta/schemas/pg_reference_seed.json，
由 meta/tests/pg_test_provider.make_seed 装载进 PG 种子模板。

用法：
    python scripts/gen_pg_reference_seed.py [--sqlite meta/architecture.db]
    python scripts/gen_pg_reference_seed.py --check [--sqlite meta/architecture.db]
        （[P2 批 113] 漂移自检：只比对不写盘；快照与当前 sqlite 参考表不一致时
        打印漂移表与增删行数并返回 1，一致返回 0）
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

TABLES = (
    'permissions',
    'permission_sets',
    'permission_set_permissions',
    'menus',
    'menu_permissions',
    'case_types',
    'enum_types',
    'enum_values',
    'number_sequences',
    # [P2 批 111] 历史迁移（<= PG_LEGACY_MAX_VERSION，如 v558 招聘域）种下的
    # 控制参数定义：PG 种子不重放历史迁移，需从参考快照补齐（仅 defs，不含
    # 运行期可能被改写的 control_parameter_values）。
    'control_parameter_defs',
)

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SQLITE = ROOT / 'meta' / 'architecture.db'
DEFAULT_OUTPUT = ROOT / 'meta' / 'schemas' / 'pg_reference_seed.json'


def export(sqlite_path: Path) -> dict:
    conn = sqlite3.connect(str(sqlite_path))
    try:
        payload = {}
        for table in TABLES:
            cols = [row[1] for row in conn.execute('PRAGMA table_info("%s")' % table)]
            if not cols:
                raise RuntimeError('sqlite 缺表: %s' % table)
            order = ' ORDER BY 1' if 'id' in cols else ''
            rows = conn.execute(
                'SELECT %s FROM "%s"%s' % (', '.join('"%s"' % c for c in cols), table, order)
            ).fetchall()
            payload[table] = {'columns': cols, 'rows': [list(r) for r in rows]}
        return payload
    finally:
        conn.close()


def _row_key(row) -> str:
    return json.dumps(row, ensure_ascii=False, sort_keys=True, default=str)


def diff_payload(old_tables: dict, new_tables: dict) -> dict:
    """比对快照与当前导出：返回 {table: (added, removed)}（仅含不一致表）。"""
    drift = {}
    for table, new in new_tables.items():
        old = old_tables.get(table) or {'rows': []}
        old_set = {_row_key(r) for r in old.get('rows', [])}
        new_set = {_row_key(r) for r in new.get('rows', [])}
        if old_set != new_set or old.get('columns') != new.get('columns'):
            drift[table] = (len(new_set - old_set), len(old_set - new_set))
    return drift


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sqlite', default=str(DEFAULT_SQLITE))
    parser.add_argument('--output', default=str(DEFAULT_OUTPUT))
    parser.add_argument('--check', action='store_true',
                        help='只比对快照与当前 sqlite 参考表，不一致返回 1（不写盘）')
    args = parser.parse_args()
    sqlite_path = Path(args.sqlite)
    if not sqlite_path.exists():
        print('sqlite not found: %s' % sqlite_path, file=sys.stderr)
        return 1
    payload = export(sqlite_path)
    out = Path(args.output)
    if args.check:
        if not out.exists():
            print('snapshot missing: %s' % out, file=sys.stderr)
            return 1
        old_tables = json.loads(out.read_text(encoding='utf-8')).get('tables', {})
        drift = diff_payload(old_tables, payload)
        if drift:
            print('[DRIFT] %s 与 %s 不一致（表: +新增/-删除 行）:' % (out, sqlite_path))
            for table, (added, removed) in sorted(drift.items()):
                print('  %s: +%d / -%d' % (table, added, removed))
            print('修复: python scripts/gen_pg_reference_seed.py --sqlite %s' % sqlite_path)
            return 1
        print('[OK] %s 与 %s 一致' % (out, sqlite_path))
        return 0
    out.write_text(
        json.dumps({'version': 1, 'tables': payload}, ensure_ascii=False, separators=(',', ':')),
        encoding='utf-8',
    )
    summary = ', '.join('%s=%d' % (t, len(v['rows'])) for t, v in payload.items())
    print('written %s (%.1f KB): %s' % (out, out.stat().st_size / 1024.0, summary))
    return 0


if __name__ == '__main__':
    sys.exit(main())
