# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移以数据种子方式补齐 S6 销售履约试点规则（零 DDL）。
"""v675 — S6 试点规则种子：发运估算 → 运费单行（delivery_to_freight_order_line）。

内容（零 DDL，幂等）:
  · doc_flow_rule(tenant_id=0, rule_id='delivery_to_freight_order_line')：
      source_bo=delivery, target_bo=freight_order_line,
      source_qty_field=chargeable_weight, target_qty_field=qty,
      pool=billing, map_hook=doc_flow.hook.delivery_freight_line_map

回滚：删除该平台基线规则行（仅 tenant_id=0 且 rule_id 精确匹配；租户覆盖不动）。
"""
from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

MIGRATION_NAME = 'v675__doc_flow_pilot_freight_rule'

TABLE = 'doc_flow_rule'
RULE_ID = 'delivery_to_freight_order_line'
RULE = {
    'rule_id': RULE_ID,
    'source_bo': 'delivery',
    'target_bo': 'freight_order_line',
    'source_qty_field': 'chargeable_weight',
    'target_qty_field': 'qty',
    'pool': 'billing',
    'map_hook': 'doc_flow.hook.delivery_freight_line_map',
    'status': 'active',
}

_REQUIRED_TABLES = (TABLE,)


def requires_tables() -> list:
    return list(_REQUIRED_TABLES)


def prerequisites() -> list:
    return ['v621__doc_flow_rule_tenant_overrides.py']


def _now() -> str:
    return datetime.now().replace(microsecond=0).isoformat(' ')


def _table_exists(conn, table: str) -> bool:
    checker = getattr(conn, 'schema_has_table', None)
    if callable(checker):
        return bool(checker(table))
    from meta.migrations._migration_schema import has_table
    return has_table(conn, table)


def _rows(conn, sql: str, params: Sequence[Any] = ()) -> List[tuple]:
    cur = conn.execute(sql, tuple(params))
    return list(cur.fetchall() or [])


def _one(conn, sql: str, params: Sequence[Any] = ()) -> Optional[tuple]:
    rows = _rows(conn, sql, params)
    return rows[0] if rows else None


def _apply(conn) -> Dict[str, Any]:
    if not _table_exists(conn, TABLE):
        raise RuntimeError('缺少前置表: %s' % TABLE)
    now = _now()
    exists = _one(
        conn,
        'SELECT 1 FROM doc_flow_rule WHERE tenant_id=0 AND rule_id=?',
        (RULE_ID,))
    if exists:
        conn.execute(
            'UPDATE doc_flow_rule SET source_bo=?, target_bo=?, '
            'source_qty_field=?, target_qty_field=?, pool=?, map_hook=?, '
            'status=?, updated_at=? WHERE tenant_id=0 AND rule_id=?',
            (RULE['source_bo'], RULE['target_bo'], RULE['source_qty_field'],
             RULE['target_qty_field'], RULE['pool'], RULE['map_hook'],
             RULE['status'], now, RULE_ID))
        action = 'updated'
    else:
        conn.execute(
            'INSERT INTO doc_flow_rule '
            '(tenant_id, rule_id, source_bo, target_bo, source_qty_field, '
            ' target_qty_field, pool, status, check_hook, map_hook, '
            ' create_hook, field_map, copied_fields, condition, transform, '
            ' lookup_ref, split_key, merge_key, merge_strategy, '
            ' target_line_bo, head_fk_field, display_fields, '
            ' created_at, updated_at) '
            "VALUES (0, ?, ?, ?, ?, ?, ?, ?, NULL, ?, NULL, '{}', '[]', '', "
            " '{}', '{}', '[]', '[]', 'sum', '', '', '[]', ?, ?)",
            (RULE['rule_id'], RULE['source_bo'], RULE['target_bo'],
             RULE['source_qty_field'], RULE['target_qty_field'],
             RULE['pool'], RULE['status'], RULE['map_hook'], now, now))
        action = 'inserted'
    return {'action': action}


def _verify_conn(conn) -> bool:
    problems: List[str] = []
    if not _table_exists(conn, TABLE):
        problems.append('缺表 %s' % TABLE)
    else:
        row = _one(
            conn,
            'SELECT source_bo, target_bo, source_qty_field, target_qty_field, '
            'pool, map_hook, status FROM doc_flow_rule '
            'WHERE tenant_id=0 AND rule_id=?', (RULE_ID,))
        if row is None:
            problems.append('缺平台规则 %s' % RULE_ID)
        else:
            actual = tuple(row)
            expected = (
                RULE['source_bo'], RULE['target_bo'],
                RULE['source_qty_field'], RULE['target_qty_field'],
                RULE['pool'], RULE['map_hook'], RULE['status'])
            if actual != expected:
                problems.append('规则字段不一致: %r != %r'
                                % (actual, expected))
    if problems:
        print('[v675 verify] FAIL: %s' % '; '.join(problems))
        return False
    print('[v675 verify] PASS')
    return True


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v675 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path))
    try:
        return _verify_conn(conn)
    finally:
        conn.close()


def migrate(db_path, skip_backup: bool = False) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v675] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        result = _apply(conn)
        conn.commit()
        print('[v675] 完成: 规则 %s %s' % (RULE_ID, result['action']))
        return True
    except Exception as error:
        conn.rollback()
        print('[v675] 失败: %s' % error)
        raise
    finally:
        conn.close()


def rollback(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        if _table_exists(conn, TABLE):
            conn.execute(
                'DELETE FROM doc_flow_rule WHERE tenant_id=0 AND rule_id=?',
                (RULE_ID,))
        conn.commit()
        return True
    except Exception as error:
        conn.rollback()
        print('[v675 rollback] 失败: %s' % error)
        return False
    finally:
        conn.close()


def migrate_pg(data_source) -> bool:
    from meta.migrations._pg_migration_shim import PgMigrationConn
    conn = PgMigrationConn(data_source)
    try:
        _apply(conn)
        return True
    except Exception as error:
        print('[v675 pg] 失败: %s' % error)
        return False


def migrate_conn(conn) -> bool:
    result = _apply(conn)
    conn.commit()
    print('[v675] 完成: 规则 %s %s' % (RULE_ID, result['action']))
    return True


def verify_conn(conn) -> bool:
    return _verify_conn(conn)


def rollback_conn(conn) -> bool:
    if _table_exists(conn, TABLE):
        conn.execute(
            'DELETE FROM doc_flow_rule WHERE tenant_id=0 AND rule_id=?',
            (RULE_ID,))
    conn.commit()
    return True


downgrade = rollback
