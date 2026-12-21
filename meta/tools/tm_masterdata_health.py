# -*- coding: utf-8 -*-
"""TM 主数据健康检查（MD-T10）。

统计未回填承运商引用、失效服务码与 legacy 未匹配能力配置：
  - carrier_capability_missing_carrier_id
  - freight_orders_missing_carrier_id
  - transport_handovers_missing_actual_carrier_id
  - shipments_missing_carrier_id
  - deliveries_missing_carrier_id
  - transfer_shipments_missing_carrier_id
  - delivery_restrictions_bad_service_code
  - carrier_capability_legacy_unmatched

表缺失返回 None（跳过，不抛错）；--strict 下任一 > 0 返回 1；默认返回 0。

运行：
  python -m meta.tools.tm_masterdata_health [--db path] [--tenant 1]
      [--json] [--strict]
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

from meta.core.tenant_sql_guard import tenant_scoped_query

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB = ROOT / 'meta' / 'architecture.db'

_COUNT_SQL = (
    ('carrier_capability_missing_carrier_id',
     'SELECT COUNT(*) AS cnt FROM carrier_capability '
     'WHERE carrier_id IS NULL'),
    ('freight_orders_missing_carrier_id',
     'SELECT COUNT(*) AS cnt FROM freight_orders '
     'WHERE carrier_id IS NULL'),
    ('transport_handovers_missing_actual_carrier_id',
     'SELECT COUNT(*) AS cnt FROM transport_handovers '
     'WHERE actual_carrier_id IS NULL'),
    ('shipments_missing_carrier_id',
     'SELECT COUNT(*) AS cnt FROM shipments WHERE carrier_id IS NULL'),
    ('deliveries_missing_carrier_id',
     'SELECT COUNT(*) AS cnt FROM deliveries WHERE carrier_id IS NULL'),
    ('transfer_shipments_missing_carrier_id',
     'SELECT COUNT(*) AS cnt FROM transfer_shipments '
     'WHERE carrier_id IS NULL'),
    ('delivery_restrictions_bad_service_code',
     "SELECT COUNT(*) AS cnt FROM delivery_restrictions "
     "WHERE service_code IS NOT NULL AND TRIM(service_code) <> '' "
     "AND service_code NOT IN (SELECT code FROM transport_services)"),
    ('carrier_capability_legacy_unmatched',
     "SELECT COUNT(*) AS cnt FROM carrier_capability cc "
     "WHERE cc.carrier_id IS NULL AND cc.carrier_name IS NOT NULL "
     "AND NOT EXISTS (SELECT 1 FROM carriers c "
     "WHERE c.name = cc.carrier_name AND c.status = 'active')"),
)


def _query_count(data_source, sql: str, tenant_id: int):
    try:
        rows = tenant_scoped_query(
            data_source, sql, [], tenant_id=tenant_id)
    except Exception:  # noqa: BLE001 - 表缺失/旧库跳过
        return None
    if not rows:
        return 0
    row = rows[0]
    if isinstance(row, dict):
        for key in ('cnt', 'COUNT(*)', 'count'):
            if key in row:
                return int(row.get(key) or 0)
        return int(next(iter(row.values())) or 0)
    return int(row[0] or 0)


def collect(data_source, tenant: int = 1) -> dict:
    """返回健康计数 dict；表缺失对应项为 None。"""
    if data_source is None:
        return {key: None for key, _sql in _COUNT_SQL}
    result = {}
    for key, sql in _COUNT_SQL:
        result[key] = _query_count(data_source, sql, int(tenant))
    return result


collect_health = collect
run_health = collect
check_health = collect
health_counts = collect


class _SqliteDataSource:
    """健康检查用的最小 SQLite 数据源适配器。"""

    dialect = 'sqlite'

    def __init__(self, conn: sqlite3.Connection, database: str = ''):
        self._conn = conn
        self.database = database

    def query(self, sql: str, params=()):
        cursor = self._conn.execute(sql, list(params or ()))
        columns = [item[0] for item in (cursor.description or ())]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]

    def execute(self, sql: str, params=()):
        return self._conn.execute(sql, list(params or ()))


def _has_positive(health: dict) -> bool:
    return any(isinstance(value, int) and value > 0
               for value in health.values())


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog='tm_masterdata_health',
        description='TM 主数据回填/引用健康检查')
    parser.add_argument('--db', default=str(DEFAULT_DB),
                        help='SQLite 数据库路径')
    parser.add_argument('--tenant', type=int, default=1,
                        help='租户 ID（默认 1）')
    parser.add_argument('--json', action='store_true',
                        help='输出 JSON')
    parser.add_argument('--strict', action='store_true',
                        help='任一计数 > 0 时返回非 0')
    args = parser.parse_args(argv)

    path = Path(args.db)
    health = {key: None for key, _sql in _COUNT_SQL}
    conn = None
    try:
        if path.exists():
            conn = sqlite3.connect(str(path), timeout=30)
            health = collect(
                _SqliteDataSource(conn, str(path)), tenant=args.tenant)
    finally:
        if conn is not None:
            conn.close()

    if args.json:
        print(json.dumps(health, ensure_ascii=False, indent=2))
    else:
        for key, value in health.items():
            print('%-48s %s' % (key, 'null' if value is None else value))
    if args.strict and _has_positive(health):
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
