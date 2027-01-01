# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 重建列级 CHECK 约束（case_types.domain / case_links.relation /
# cases.close_code / kb_articles.category_code）并播种 case_types 与业务字典。
"""v610 —— 交易域客服 case_type 种子 + 元数据扩展（T6）。

依据:
  docs/specs/spec-commerce-after-sales-customer-service-2026-12-17.md
  §2.5 / §2.6 / §8 T6

内容:
  · CHECK 扩展（整表重建）:
      case_types.domain            + ecommerce / omni
      case_links.relation          + sales_order / channel_after_sale / refund_record
      cases.close_code             + 客服/售后关闭码（业务字典 case_close_code）
      kb_articles.category_code    + AFTER_SALE / CUSTOMER_SERVICE
  · case_types 种子: cs_inquiry / cs_logistics / cs_complaint /
    cs_after_sale_help（domain=ecommerce，HelpdeskService profile，config 沿用 B6）；
    幂等更新 omni_after_sale（domain=omni，补 csat_enabled / kb_category /
    close_codes，保留既有 refund_modes）；
  · 业务字典 case_close_code（extensible，枚举值覆盖既有 + 新增关闭码）。

幂等: CHECK 值域已一致时跳过重建；case_type 按 (tenant_id, code) 判重；
      enum_type 按 id 判重、enum_values 按 (enum_type_id, code) 判重。
回滚: 删 4 个 cs_* case_type、删 case_close_code 字典、还原 omni_after_sale
      的 domain/config；CHECK 扩展保留（防丢存量数据）。
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from meta.migrations._migration_schema import (
    extend_check_constraint as _ms_extend_check,
    has_table as _ms_has_table,
    table_columns as _ms_table_columns,
    table_sql as _ms_table_sql,
)

MIGRATION_NAME = 'v610__cs_case_type_and_metadata'

TENANT_ID = 1
SEED_AT = '2026-12-17 00:00:00'

ENUM_TYPE_TABLE = 'enum_types'
ENUM_VALUE_TABLE = 'enum_values'
CASE_TYPE_TABLE = 'case_types'
CASE_LINK_TABLE = 'case_links'
CASE_TABLE = 'cases'
KB_TABLE = 'kb_articles'

# ─────────────────────────────────────────────────────────────────────────────
# CHECK 值域
# ─────────────────────────────────────────────────────────────────────────────

DOMAIN_VALUES = ('quality', 'delivery', 'service', 'audit', 'compliance',
                 'maintenance', 'hr', 'ecommerce', 'omni', 'generic')
DOMAIN_VALUES_LEGACY = ('quality', 'delivery', 'service', 'audit', 'compliance',
                        'maintenance', 'hr', 'generic')

RELATION_VALUES = ('counterparty_document', 'finance_document', 'claim',
                   'inventory_txn', 'service_request', 'work_order',
                   'knowledge_article', 'sales_order', 'channel_after_sale',
                   'refund_record', 'other')
RELATION_VALUES_LEGACY = ('counterparty_document', 'finance_document', 'claim',
                          'inventory_txn', 'service_request', 'work_order',
                          'knowledge_article', 'other')

CLOSE_CODES = (
    'resolved_no_action', 'accepted', 'repaired', 'scrapped', 'returned',
    'other', 'answered', 'transferred', 'no_response', 'resolved',
    'compensated', 'escalated', 'submitted', 'guided', 'refused',
    'completed', 'cancelled', 'arbitrated',
)
CLOSE_CODES_LEGACY = ('resolved_no_action', 'accepted', 'repaired', 'scrapped',
                      'returned', 'other')

KB_CATEGORIES = ('POLICY', 'BENEFITS', 'PAYROLL', 'ATTENDANCE', 'TRAINING',
                 'AFTER_SALE', 'CUSTOMER_SERVICE', 'OTHER')
KB_CATEGORIES_LEGACY = ('POLICY', 'BENEFITS', 'PAYROLL', 'ATTENDANCE',
                        'TRAINING', 'OTHER')

# ─────────────────────────────────────────────────────────────────────────────
# 业务字典
# ─────────────────────────────────────────────────────────────────────────────

BUSINESS_ENUMS = (
    ('case_close_code', '案例关闭码', (
        ('resolved_no_action', '无需处理', 'resolved_no_action'),
        ('accepted', '接受', 'accepted'),
        ('repaired', '已修复', 'repaired'),
        ('scrapped', '已报废', 'scrapped'),
        ('returned', '已退回', 'returned'),
        ('other', '其他', 'other'),
        ('answered', '已答复', 'answered'),
        ('transferred', '已转接', 'transferred'),
        ('no_response', '无响应', 'no_response'),
        ('resolved', '已解决', 'resolved'),
        ('compensated', '已补偿', 'compensated'),
        ('escalated', '已升级', 'escalated'),
        ('submitted', '已代申', 'submitted'),
        ('guided', '已引导', 'guided'),
        ('refused', '已拒绝', 'refused'),
        ('completed', '已完成', 'completed'),
        ('cancelled', '已取消', 'cancelled'),
        ('arbitrated', '已仲裁', 'arbitrated'),
    )),
)

ENUM_TYPE_IDS = tuple(item[0] for item in BUSINESS_ENUMS)

# ─────────────────────────────────────────────────────────────────────────────
# case_type 种子
# ─────────────────────────────────────────────────────────────────────────────

CS_STAGES = ('triage', 'assigned', 'in_progress', 'waiting_employee', 'resolved')
HELPDESK_ACTIONS = ('claim', 'assign', 'escalate', 'helpdesk_resolve',
                    'helpdesk_close', 'helpdesk_reopen')

CS_SOURCE_TYPES = ['manual', 'employee', 'sales_order', 'platform_message']


def _cs_config(first_response_hours, close_codes, kb_category):
    return {
        'first_response_hours': first_response_hours,
        'close_after_days': 7,
        'reopen_days': 7,
        'csat_enabled': True,
        'close_codes': list(close_codes),
        'kb_category': kb_category,
        'reply_templates': [],
        'work_calendar': 'MON_FRI_9_18',
        'allowed_actions': list(HELPDESK_ACTIONS),
    }


CS_CASE_TYPES = (
    {
        'code': 'cs_inquiry',
        'name': '商品 / 订单咨询',
        'domain': 'ecommerce',
        'source_object_types': CS_SOURCE_TYPES,
        'default_severity': 'minor',
        'stages': CS_STAGES,
        'allowed_action_codes': [],
        'liability_mode': 'none',
        'due_days': 1,
        'action_due_days': 2,
        'verification_days': 7,
        'sort_order': 70,
        'description': '商品 / 订单咨询（电商客服，首响 2 小时、1 天解决）',
        'config': _cs_config(2, ('answered', 'transferred', 'no_response'),
                             'CUSTOMER_SERVICE'),
    },
    {
        'code': 'cs_logistics',
        'name': '物流催查',
        'domain': 'ecommerce',
        'source_object_types': CS_SOURCE_TYPES,
        'default_severity': 'minor',
        'stages': CS_STAGES,
        'allowed_action_codes': [],
        'liability_mode': 'none',
        'due_days': 1,
        'action_due_days': 2,
        'verification_days': 7,
        'sort_order': 71,
        'description': '物流催查（电商客服，首响 2 小时、1 天解决）',
        'config': _cs_config(2, ('resolved', 'compensated', 'escalated'),
                             'CUSTOMER_SERVICE'),
    },
    {
        'code': 'cs_complaint',
        'name': '投诉与纠纷',
        'domain': 'ecommerce',
        'source_object_types': CS_SOURCE_TYPES,
        'default_severity': 'major',
        'stages': CS_STAGES,
        'allowed_action_codes': [],
        'liability_mode': 'none',
        'due_days': 2,
        'action_due_days': 2,
        'verification_days': 7,
        'sort_order': 72,
        'description': '投诉与纠纷（电商客服，首响 1 小时、2 天解决）',
        'config': _cs_config(1, ('resolved', 'compensated', 'escalated'),
                             'AFTER_SALE'),
    },
    {
        'code': 'cs_after_sale_help',
        'name': '售后咨询与代申',
        'domain': 'ecommerce',
        'source_object_types': CS_SOURCE_TYPES,
        'default_severity': 'minor',
        'stages': CS_STAGES,
        'allowed_action_codes': [],
        'liability_mode': 'none',
        'due_days': 2,
        'action_due_days': 2,
        'verification_days': 7,
        'sort_order': 73,
        'description': '售后咨询与代客申请（电商客服，首响 2 小时、2 天解决）',
        'config': _cs_config(2, ('submitted', 'guided', 'refused'),
                             'AFTER_SALE'),
    },
)

CS_CASE_TYPE_CODES = tuple(item['code'] for item in CS_CASE_TYPES)

OMNI_AFTER_SALE_CODE = 'omni_after_sale'
OMNI_AFTER_SALE_PATCH = {
    'domain': 'omni',
    'config_patch': {
        'csat_enabled': True,
        'kb_category': 'AFTER_SALE',
        'close_codes': ['completed', 'cancelled', 'arbitrated'],
    },
}


def _has_table(conn, name) -> bool:
    return _ms_has_table(conn, name)


def _columns(conn, table):
    try:
        return set(_ms_table_columns(conn, table))
    except Exception:  # noqa: BLE001
        return set()


def _table_sql(conn, table) -> str:
    return _ms_table_sql(conn, table)


def _dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _rebuild_checks(db_path) -> dict:
    """扩列级 CHECK；rebuild_table_with_checks 自管事务，需在主事务外调用。"""
    from meta.core.schema_generator import rebuild_table_with_checks

    result = {}
    path = str(db_path)
    result['case_types'] = rebuild_table_with_checks(
        path, CASE_TYPE_TABLE, {'domain': list(DOMAIN_VALUES)})
    result['case_links'] = rebuild_table_with_checks(
        path, CASE_LINK_TABLE, {'relation': list(RELATION_VALUES)})
    result['cases'] = rebuild_table_with_checks(
        path, CASE_TABLE, {'close_code': list(CLOSE_CODES)})
    result['kb_articles'] = rebuild_table_with_checks(
        path, KB_TABLE, {'category_code': list(KB_CATEGORIES)})
    return result


def _extend_checks_conn(conn) -> dict:
    """conn 级 CHECK 扩展（SQLite 整表重建 / PG 重建约束），供 migrate_conn 复用。"""
    result = {}
    for table, column, values in (
            (CASE_TYPE_TABLE, 'domain', list(DOMAIN_VALUES)),
            (CASE_LINK_TABLE, 'relation', list(RELATION_VALUES)),
            (CASE_TABLE, 'close_code', list(CLOSE_CODES)),
            (KB_TABLE, 'category_code', list(KB_CATEGORIES))):
        if _has_table(conn, table):
            result[table] = _ms_extend_check(conn, table, column, values)
    return result


def _seed_enum_values(conn) -> dict:
    if not (_has_table(conn, ENUM_TYPE_TABLE)
            and _has_table(conn, ENUM_VALUE_TABLE)):
        return {'enum_types': 0, 'enum_values': 0}
    type_cols = _columns(conn, ENUM_TYPE_TABLE)
    value_cols = _columns(conn, ENUM_VALUE_TABLE)
    types_added = 0
    values_added = 0
    for enum_type_id, enum_type_name, values in BUSINESS_ENUMS:
        if not conn.execute(
                'SELECT 1 FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                (enum_type_id,)).fetchone():
            row = {
                'id': enum_type_id, 'name': enum_type_name,
                'category': 'business', 'mutability': 'extensible',
                'description': enum_type_name, 'created_at': SEED_AT,
            }
            keys = [key for key in row if key in type_cols]
            conn.execute(
                'INSERT INTO %s (%s) VALUES (%s)'
                % (ENUM_TYPE_TABLE, ', '.join(keys),
                   ', '.join('?' for _ in keys)),
                [row[key] for key in keys])
            types_added += 1
        row = conn.execute(
            'SELECT COALESCE(MAX(sort_order), 0) FROM %s WHERE enum_type_id=?'
            % ENUM_VALUE_TABLE, (enum_type_id,)).fetchone()
        sort_order = int(row[0] or 0)
        for code, name, name_en in values:
            if conn.execute(
                    'SELECT 1 FROM %s WHERE enum_type_id=? AND code=?'
                    % ENUM_VALUE_TABLE, (enum_type_id, code)).fetchone():
                continue
            sort_order += 1
            entry = {
                'enum_type_id': enum_type_id, 'code': code, 'name': name,
                'name_en': name_en, 'sort_order': sort_order,
                'is_active': 1, 'is_system': 0, 'created_at': SEED_AT,
            }
            keys = [key for key in entry if key in value_cols]
            conn.execute(
                'INSERT INTO %s (%s) VALUES (%s)'
                % (ENUM_VALUE_TABLE, ', '.join(keys),
                   ', '.join('?' for _ in keys)),
                [entry[key] for key in keys])
            values_added += 1
    return {'enum_types': types_added, 'enum_values': values_added}


def _seed_cs_case_types(conn) -> int:
    if not _has_table(conn, CASE_TYPE_TABLE):
        return 0
    cols = _columns(conn, CASE_TYPE_TABLE)
    inserted = 0
    for seed in CS_CASE_TYPES:
        if conn.execute(
                'SELECT 1 FROM %s WHERE tenant_id=? AND code=?' % CASE_TYPE_TABLE,
                (TENANT_ID, seed['code'])).fetchone():
            continue
        row = {
            'code': seed['code'], 'name': seed['name'],
            'domain': seed['domain'],
            'source_object_types': _dumps(seed['source_object_types']),
            'default_severity': seed['default_severity'],
            'stages': _dumps(seed['stages']),
            'allowed_action_codes': _dumps(seed['allowed_action_codes']),
            'liability_mode': seed['liability_mode'],
            'due_days': seed['due_days'],
            'action_due_days': seed['action_due_days'],
            'verification_days': seed['verification_days'],
            'close_requires_verification': seed.get('close_requires_verification', 0),
            'config': _dumps(seed['config']),
            'status': 'active', 'sort_order': seed['sort_order'],
            'description': seed['description'],
            'created_at': SEED_AT, 'created_by': 'system:migration',
            'updated_by': 'system:migration', 'tenant_id': TENANT_ID,
        }
        keys = [key for key in row if key in cols]
        conn.execute(
            'INSERT INTO %s (%s) VALUES (%s)'
            % (CASE_TYPE_TABLE, ', '.join(keys),
               ', '.join('?' for _ in keys)),
            [row[key] for key in keys])
        inserted += 1
    return inserted


def _update_omni_after_sale(conn) -> int:
    if not _has_table(conn, CASE_TYPE_TABLE):
        return 0
    cols = _columns(conn, CASE_TYPE_TABLE)
    found = conn.execute(
        'SELECT * FROM %s WHERE tenant_id=? AND code=?' % CASE_TYPE_TABLE,
        (TENANT_ID, OMNI_AFTER_SALE_CODE)).fetchone()
    if not found:
        return 0
    names = [item[0] for item in conn.execute(
        'SELECT * FROM %s LIMIT 0' % CASE_TYPE_TABLE).description]
    current = dict(zip(names, found))
    try:
        config = json.loads(current.get('config') or '{}')
    except (TypeError, ValueError):
        config = {}
    if not isinstance(config, dict):
        config = {}
    updated_config = dict(config)
    updated_config.update(OMNI_AFTER_SALE_PATCH['config_patch'])
    updates = {}
    if 'domain' in cols and current.get('domain') != OMNI_AFTER_SALE_PATCH['domain']:
        updates['domain'] = OMNI_AFTER_SALE_PATCH['domain']
    if 'config' in cols and updated_config != config:
        updates['config'] = _dumps(updated_config)
    if not updates:
        return 0
    if 'updated_by' in cols:
        updates['updated_by'] = 'system:migration'
    assignments = ', '.join('"%s" = ?' % key for key in updates)
    conn.execute(
        'UPDATE %s SET %s WHERE tenant_id=? AND code=?'
        % (CASE_TYPE_TABLE, assignments),
        list(updates.values()) + [TENANT_ID, OMNI_AFTER_SALE_CODE])
    return 1


def migrate_conn(conn):
    checks = _extend_checks_conn(conn)
    enums = _seed_enum_values(conn)
    case_types = _seed_cs_case_types(conn)
    omni_updated = _update_omni_after_sale(conn)
    return {
        'case_types': case_types, 'omni_after_sale_updated': omni_updated,
        'enum_types': enums['enum_types'],
        'enum_values': enums['enum_values'],
        'checks': checks,
    }


def migrate(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v610] DB 不存在: %s' % path)
        return False
    rebuilt = _rebuild_checks(path)
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v610] 开始: 交易域客服 case_type 种子 + 元数据扩展')
        conn.execute('BEGIN IMMEDIATE')
        result = migrate_conn(conn)
        conn.commit()
        print('[v610] 迁移提交完成: %s rebuilt=%s' % (result, rebuilt))
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify_conn(conn):
    problems = []
    if _has_table(conn, CASE_TYPE_TABLE):
        for spec in CS_CASE_TYPES:
            row = conn.execute(
                'SELECT domain, config FROM %s WHERE tenant_id=? AND code=?'
                % CASE_TYPE_TABLE, (TENANT_ID, spec['code'])).fetchone()
            if not row:
                problems.append('缺 case_type: %s' % spec['code'])
                continue
            if row[0] != 'ecommerce':
                problems.append('%s domain=%r（期望 ecommerce）'
                                % (spec['code'], row[0]))
            try:
                config = json.loads(row[1] or '{}')
            except (TypeError, ValueError):
                config = {}
            if config.get('kb_category') != spec['config']['kb_category']:
                problems.append('%s config.kb_category 不一致' % spec['code'])
            if list(config.get('close_codes') or []) != \
                    list(spec['config']['close_codes']):
                problems.append('%s config.close_codes 不一致' % spec['code'])
        omni = conn.execute(
            'SELECT domain, config FROM %s WHERE tenant_id=? AND code=?'
            % CASE_TYPE_TABLE,
            (TENANT_ID, OMNI_AFTER_SALE_CODE)).fetchone()
        if not omni:
            problems.append('缺 case_type: %s' % OMNI_AFTER_SALE_CODE)
        else:
            if omni[0] != 'omni':
                problems.append('omni_after_sale domain=%r（期望 omni）'
                                % (omni[0],))
            try:
                omni_config = json.loads(omni[1] or '{}')
            except (TypeError, ValueError):
                omni_config = {}
            if omni_config.get('kb_category') != 'AFTER_SALE':
                problems.append('omni_after_sale config.kb_category 不一致')
            if 'completed' not in list(omni_config.get('close_codes') or []):
                problems.append('omni_after_sale config.close_codes 缺 completed')
    if _has_table(conn, ENUM_TYPE_TABLE):
        for enum_type_id in ENUM_TYPE_IDS:
            if not conn.execute(
                    'SELECT 1 FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                    (enum_type_id,)).fetchone():
                problems.append('缺 enum_type: %s' % enum_type_id)
    if _has_table(conn, ENUM_VALUE_TABLE):
        for enum_type_id, _name, values in BUSINESS_ENUMS:
            for code, _label, _en in values:
                if not conn.execute(
                        'SELECT 1 FROM %s WHERE enum_type_id=? AND code=?'
                        % ENUM_VALUE_TABLE,
                        (enum_type_id, code)).fetchone():
                    problems.append('枚举 %s 缺值: %s' % (enum_type_id, code))
    # CHECK 扩展只在存在 CHECK 的表上校验（玩具测试库可能无 CHECK）
    for table, column, required in (
            (CASE_TYPE_TABLE, 'domain', ('ecommerce', 'omni')),
            (CASE_LINK_TABLE, 'relation',
             ('sales_order', 'channel_after_sale', 'refund_record')),
            (CASE_TABLE, 'close_code', ('answered', 'completed', 'arbitrated')),
            (KB_TABLE, 'category_code', ('AFTER_SALE', 'CUSTOMER_SERVICE'))):
        if not _has_table(conn, table):
            continue
        sql = _table_sql(conn, table)
        if 'CHECK' not in sql.upper():
            continue
        for value in required:
            if ("'%s'" % value) not in sql:
                problems.append('%s.%s CHECK 缺值: %s' % (table, column, value))
    if problems:
        print('[v610 verify] FAIL: ' + '；'.join(problems))
        return False
    print('[v610 verify] OK: cs_* seeds + omni_after_sale + case_close_code')
    return True


def verify(db_path):
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn):
    if _has_table(conn, CASE_TYPE_TABLE):
        conn.execute(
            'DELETE FROM %s WHERE tenant_id=? AND code IN (%s)'
            % (CASE_TYPE_TABLE,
               ','.join('?' for _ in CS_CASE_TYPE_CODES)),
            [TENANT_ID] + list(CS_CASE_TYPE_CODES))
        found = conn.execute(
            'SELECT id, config FROM %s WHERE tenant_id=? AND code=?'
            % CASE_TYPE_TABLE,
            (TENANT_ID, OMNI_AFTER_SALE_CODE)).fetchone()
        if found:
            try:
                config = json.loads(found[1] or '{}')
            except (TypeError, ValueError):
                config = {}
            if isinstance(config, dict):
                for key in OMNI_AFTER_SALE_PATCH['config_patch']:
                    config.pop(key, None)
            conn.execute(
                'UPDATE %s SET domain=?, config=? '
                'WHERE tenant_id=? AND code=?' % CASE_TYPE_TABLE,
                ('service', _dumps(config), TENANT_ID,
                 OMNI_AFTER_SALE_CODE))
    if _has_table(conn, ENUM_VALUE_TABLE):
        for enum_type_id in ENUM_TYPE_IDS:
            conn.execute(
                'DELETE FROM %s WHERE enum_type_id=?' % ENUM_VALUE_TABLE,
                (enum_type_id,))
    if _has_table(conn, ENUM_TYPE_TABLE):
        for enum_type_id in ENUM_TYPE_IDS:
            conn.execute(
                'DELETE FROM %s WHERE id=?' % ENUM_TYPE_TABLE,
                (enum_type_id,))
    return True


def rollback(db_path):
    path = Path(db_path)
    if not path.exists():
        print('[v610 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        rollback_conn(conn)
        conn.commit()
        print('[v610 rollback] 已撤销 cs_* / case_close_code（CHECK 扩展保留）')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def migrate_pg(data_source):
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)
