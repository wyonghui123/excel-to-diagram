# -*- coding: utf-8 -*-
"""v591 — 全渠道 O3 通退通换：售后 case 类型 + after_sale 默认规则种子。

依据: docs/specs/spec-omnichannel-module-scope-2026-12-15.md §3.4 / §4.5 / §6.4
内容（不建新表，复用 cases / case_types / order_processing_rules）:
  · case_types: omni_after_sale / omni_arbitration / omni_fulfillment_exception
  · after_sale 规则种子: BORIS_POLICY_DEFAULT（门店 BORIS 优先）/ AFTER_SALE_FALLBACK
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from meta.migrations._migration_schema import (
    has_table as _ms_has_table,
    index_names as _ms_index_names,
    index_sqls as _ms_index_sqls,
    object_names as _ms_object_names,
    sqlite_table_sql_file as _ms_table_sql_file,
    table_columns as _ms_table_columns,
    table_sql as _ms_table_sql,
    trigger_exists as _ms_trigger_exists,
)

TENANT_ID = 1
SEED_AT = '2026-12-16 00:00:00'

CASE_TYPE_SEED = (
    {
        'code': 'omni_after_sale',
        'name': '全渠道售后申请',
        'domain': 'service',
        'source_object_types': ['sales_order', 'retail_transaction'],
        'default_severity': 'minor',
        'stages': ['triage', 'inspection', 'resolution', 'closed'],
        'allowed_action_codes': ['approve', 'reject', 'inspect', 'request_refund'],
        'liability_mode': 'none',
        'due_days': 7,
        'action_due_days': 2,
        'verification_days': 3,
        'sort_order': 10,
        'description': '通退通换售后统一入口（O3）',
        'config': {'refund_modes': ['original', 'offline', 'manual']},
    },
    {
        'code': 'omni_arbitration',
        'name': '全渠道平台售后仲裁',
        'domain': 'service',
        'source_object_types': ['case', 'sales_order'],
        'default_severity': 'major',
        'stages': ['open', 'escalated', 'resolved'],
        'allowed_action_codes': ['resolve', 'reject'],
        'liability_mode': 'none',
        'due_days': 3,
        'action_due_days': 1,
        'sort_order': 20,
        'description': '平台售后超时/拒收/争议仲裁（O3）',
        'config': {'sla_escalation': True},
    },
    {
        'code': 'omni_fulfillment_exception',
        'name': '全渠道履约异常',
        'domain': 'delivery',
        'source_object_types': ['sales_order'],
        'default_severity': 'major',
        'stages': ['open', 'handling', 'resolved'],
        'allowed_action_codes': ['resolve'],
        'liability_mode': 'none',
        'due_days': 3,
        'sort_order': 30,
        'description': '履约异常统一 case 类型（O3 预留）',
        'config': {},
    },
)

#: (rule_key, name, rule_type, channel, priority, condition, action, stop)
AFTER_SALE_RULES = (
    (
        'BORIS_POLICY_DEFAULT',
        'BORIS 门店通退通换默认策略',
        'after_sale',
        'retail',
        10,
        {'all': [{'field': 'channel', 'op': 'eq', 'value': 'retail'}]},
        {'type': 'batch', 'params': {'actions': [
            {'type': 'allow_return', 'params': {'window_days': 7}},
            {'type': 'allow_exchange',
             'params': {'allowed': True, 'window_days': 7}},
            {'type': 'route_return_location',
             'params': {'prefer_return_center': True,
                        'share_policy': 'shared'}},
            {'type': 'refund_mode',
             'params': {'mode': 'original', 'channel': 'pos_original'}},
            {'type': 'require_inspection', 'params': {'required': True}},
            {'type': 'require_platform_sync', 'params': {'required': False}},
        ]}},
        1,
    ),
    (
        'AFTER_SALE_FALLBACK',
        '全渠道售后兜底策略',
        'after_sale',
        'all',
        1000,
        {'all': [{'field': 'channel', 'op': 'in',
                  'value': ['ecommerce', 'b2b', 'retail']}]},
        {'type': 'batch', 'params': {'actions': [
            {'type': 'allow_return', 'params': {'window_days': 7}},
            {'type': 'allow_exchange',
             'params': {'allowed': True, 'window_days': 7}},
            {'type': 'route_return_location', 'params': {}},
            {'type': 'refund_mode', 'params': {'mode': 'original'}},
            {'type': 'require_inspection', 'params': {'required': True}},
            {'type': 'require_platform_sync', 'params': {'required': False}},
        ]}},
        1,
    ),
)


def _has_table(conn, name) -> bool:
    return _ms_has_table(conn, name)


def _columns(conn, table):
    return _ms_table_columns(conn, table)


def _dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _seed_case_types(conn) -> int:
    if not _has_table(conn, 'case_types'):
        return 0
    cols = _columns(conn, 'case_types')
    inserted = 0
    for seed in CASE_TYPE_SEED:
        exists = conn.execute(
            'SELECT 1 FROM case_types WHERE tenant_id = ? AND code = ?',
            (TENANT_ID, seed['code'])).fetchone()
        if exists:
            continue
        row = {
            'code': seed['code'],
            'name': seed['name'],
            'domain': seed['domain'],
            'source_object_types': _dumps(seed['source_object_types']),
            'default_severity': seed['default_severity'],
            'stages': _dumps(seed['stages']),
            'allowed_action_codes': _dumps(seed['allowed_action_codes']),
            'liability_mode': seed.get('liability_mode', 'none'),
            'due_days': seed.get('due_days'),
            'action_due_days': seed.get('action_due_days'),
            'verification_days': seed.get('verification_days'),
            'config': _dumps(seed.get('config') or {}),
            'status': 'active',
            'sort_order': seed.get('sort_order', 100),
            'description': seed.get('description'),
            'created_at': SEED_AT,
            'created_by': 'system:migration',
            'updated_by': 'system:migration',
            'tenant_id': TENANT_ID,
        }
        keys = [key for key in row if key in cols]
        conn.execute(
            'INSERT INTO case_types (%s) VALUES (%s)'
            % (', '.join(keys), ', '.join('?' for _ in keys)),
            [row[key] for key in keys])
        inserted += 1
    return inserted


def _seed_after_sale_rules(conn) -> int:
    if not _has_table(conn, 'order_processing_rules'):
        return 0
    cols = _columns(conn, 'order_processing_rules')
    inserted = 0
    for (rule_key, name, rule_type, channel, priority, condition, action,
         stop) in AFTER_SALE_RULES:
        exists = conn.execute(
            'SELECT 1 FROM order_processing_rules WHERE tenant_id = ? '
            'AND rule_key = ?', (TENANT_ID, rule_key)).fetchone()
        if exists:
            continue
        row = {
            'rule_key': rule_key,
            'name': name,
            'rule_type': rule_type,
            'channel': channel,
            'shop_id': None,
            'priority': priority,
            'condition': _dumps(condition),
            'action': _dumps(action),
            'is_stop_on_match': stop,
            'valid_from': None,
            'valid_to': None,
            'is_enabled': 1,
            'version': 1,
            'description': 'v591 全渠道 O3 售后规则种子',
            'created_at': SEED_AT,
            'updated_at': SEED_AT,
            'tenant_id': TENANT_ID,
        }
        keys = [key for key in row if key in cols]
        conn.execute(
            'INSERT INTO order_processing_rules (%s) VALUES (%s)'
            % (', '.join(keys), ', '.join('?' for _ in keys)),
            [row[key] for key in keys])
        inserted += 1
    return inserted


def migrate_conn(conn):
    case_types = _seed_case_types(conn)
    rules = _seed_after_sale_rules(conn)
    print('  + seed case_types=%d after_sale_rules=%d'
          % (case_types, rules))
    return {'case_types': case_types, 'rules': rules}


def migrate(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v591] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v591] 开始: 全渠道 O3 售后 case 类型与 after_sale 规则种子')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v591] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify_conn(conn):
    problems = []
    if not _has_table(conn, 'case_types'):
        problems.append('缺表 case_types')
    else:
        for seed in CASE_TYPE_SEED:
            if not conn.execute(
                    'SELECT 1 FROM case_types WHERE tenant_id = ? AND code = ?',
                    (TENANT_ID, seed['code'])).fetchone():
                problems.append('缺 case_type: %s' % seed['code'])
    if not _has_table(conn, 'order_processing_rules'):
        problems.append('缺表 order_processing_rules')
    else:
        for row in AFTER_SALE_RULES:
            if not conn.execute(
                    'SELECT 1 FROM order_processing_rules WHERE tenant_id = ? '
                    'AND rule_key = ?', (TENANT_ID, row[0])).fetchone():
                problems.append('缺 after_sale 规则: %s' % row[0])
    if problems:
        print('[v591 verify] FAIL: ' + '；'.join(problems))
        return False
    print('[v591 verify] OK')
    return True


def verify(db_path):
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback(db_path):
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        if _has_table(conn, 'order_processing_rules'):
            conn.execute(
                'DELETE FROM order_processing_rules WHERE tenant_id = ? '
                'AND rule_key IN (%s)'
                % ','.join('?' for _ in AFTER_SALE_RULES),
                [TENANT_ID] + [row[0] for row in AFTER_SALE_RULES])
        if _has_table(conn, 'case_types'):
            conn.execute(
                'DELETE FROM case_types WHERE tenant_id = ? AND code IN (%s)'
                % ','.join('?' for _ in CASE_TYPE_SEED),
                [TENANT_ID] + [seed['code'] for seed in CASE_TYPE_SEED])
        conn.commit()
        return True
    finally:
        conn.close()


def migrate_pg(data_source):
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)
