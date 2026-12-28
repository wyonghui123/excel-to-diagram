# -*- coding: utf-8 -*-
"""重建租户感知视图（A4）。

背景：视图定义在 schema YAML 里，``sync_schema --generate`` 会写入
``meta/schemas/generated_schema.sql``，但**已有库里的视图不会自动更新**。
本脚本只重建明确列出的 7 个视图，避免 ``sync_schema --execute`` 顺带创建
他人并行开发中的新表。

用法：
    python scripts/rebuild_tenant_views.py --check
    python scripts/rebuild_tenant_views.py --apply
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from meta.core.backend_contracts import (  # noqa: E402
    BACKEND_SQLITE,
    schema_snapshot_file,
    schema_snapshot_name,
)
SQL_FILE = schema_snapshot_file(BACKEND_SQLITE, root=ROOT)
DEFAULT_DB = ROOT / 'meta' / 'architecture.db'

VIEWS = (
    'v_demand_trace_graph',
    'document_hu_link_view',
    'v_delivery_line_unified',
    # [M2 2026-11-30] 待开票台账分析口径视图（事实表带 tenant_id，需注入租户谓词）
    'v_supplier_uninvoiced_open_line',
    'org_legal_entity',
    'org_sales_org',
    'party_archive',
    'party_internal',
)


def extract_view(sql_text: str, name: str) -> str:
    """从 generated_schema.sql 中取出单个 CREATE VIEW 语句。

    该文件里的语句**不以分号结尾**，因此以下一条语句的起始行作为边界。
    """
    boundary_keywords = ('CREATE ', 'ALTER ', 'DROP ', 'INSERT ', 'UPDATE ',
                         'DELETE ', 'PRAGMA ', 'BEGIN ', 'COMMIT ')
    lines = sql_text.splitlines()
    start = None
    for idx, line in enumerate(lines):
        if line.startswith('CREATE VIEW') and (' %s ' % name) in line + ' ':
            start = idx
            break
    if start is None:
        raise SystemExit(
            'view definition not found in %s: %s'
            % (schema_snapshot_name(BACKEND_SQLITE), name))

    body = []
    for line in lines[start:]:
        if body and line.startswith(boundary_keywords):
            break
        body.append(line)
    while body and (not body[-1].strip() or body[-1].lstrip().startswith('--')):
        body.pop()
    return '\n'.join(body)


def view_columns(conn: sqlite3.Connection, name: str):
    try:
        rows = conn.execute('PRAGMA table_info(%s)' % name).fetchall()
    except sqlite3.Error as e:
        return ('error', str(e))
    if not rows:
        return ('missing', [])
    return ('ok', [r[1] for r in rows])


def ensure_edges(db_path: str) -> None:
    """doc_flow_edges 由运行时 DDL 创建；缺表/缺列时先补齐（幂等）。

    必须作用于 `--db` 指定的库：此前固定用平台默认库，导致
    `--db data/app.db --apply` 只重建视图却把依赖表补到另一个库。
    """
    from meta.core.datasource import get_data_source
    from meta.core.doc_flow_schema import ensure_doc_flow_edge_tables

    source = get_data_source('sqlite', database=str(db_path))
    try:
        created = ensure_doc_flow_edge_tables(source)
    finally:
        source.disconnect()
    print('[view] ensured doc_flow_edges objects=%s' % created)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--db', default=str(DEFAULT_DB))
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--dump', default=None, help='打印某个视图提取到的 DDL')
    args = parser.parse_args()

    sql_text = SQL_FILE.read_text(encoding='utf-8')
    if args.dump:
        ddl = extract_view(sql_text, args.dump)
        print('--- head ---')
        print(ddl[:200])
        print('--- tail ---')
        print(ddl[-200:])
        print('--- len=%d ---' % len(ddl))
        return 0

    conn = sqlite3.connect(args.db)
    try:
        pending = []
        for name in VIEWS:
            state, cols = view_columns(conn, name)
            has_tenant = isinstance(cols, list) and 'tenant_id' in cols
            extra = ' (%s)' % cols if state == 'error' else ''
            print('[view] %-26s state=%-7s tenant_id=%s%s' % (name, state, has_tenant, extra))
            if state != 'ok' or not has_tenant:
                pending.append(name)

        if not args.apply:
            print('[view] pending=%d (use --apply to rebuild)' % len(pending))
            return 0
        if not pending:
            print('[view] nothing to do')
            return 0

        statements = [extract_view(sql_text, name) for name in pending]
        if 'v_demand_trace_graph' in pending or 'v_doc_flow_consumed_qty' in pending:
            ensure_edges(args.db)
        conn.execute('BEGIN IMMEDIATE')
        try:
            for name, ddl in zip(pending, statements):
                conn.execute('DROP VIEW IF EXISTS %s' % name)
                conn.execute(ddl.rstrip().rstrip(';'))
            conn.commit()
        except Exception:
            conn.rollback()
            raise

        failed = []
        for name in pending:
            state, cols = view_columns(conn, name)
            if state != 'ok' or 'tenant_id' not in cols:
                failed.append(name)
        print('[view] rebuilt=%d failed=%d' % (len(pending), len(failed)))
        if failed:
            print('[view] FAILED: %s' % ', '.join(failed))
            return 1
        return 0
    finally:
        conn.close()


if __name__ == '__main__':
    sys.exit(main())
