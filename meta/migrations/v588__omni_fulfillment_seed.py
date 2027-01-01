# -*- coding: utf-8 -*-
"""v588 — 全渠道 O2 履约种子（无新表）。

内容（幂等，按唯一键判重）:
  · task_kind_profiles: 13 个全渠道作业画像（store_pick / store_pack /
    store_handover / pickup_verify / return_inspect / replenish /
    curbside_checkin / atp_calibrate / offline_conflict / channel_off_shelf /
    store_short_pick / promise_recalc / pickup_slot_release）
  · order_processing_rules 默认种子: ROUTE_DEFAULT / REDISPATCH_DEFAULT / REVIEW_FALLBACK
  · menus 显式入口: 门店履约工作台（omni_store_workbench）

task_kind CHECK 的扩展由后续 v590 迁移统一重建 tasks 表完成（本迁移只负责画像种子）。
"""
from __future__ import annotations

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

from meta.services.omni_common import dumps_json

TENANT_ID = 1

#: (kind, label, category, transaction_profile, allowed_doc_ref_types,
#:  result_profile, phase)
TASK_KIND_SEED = (
    ('store_pick', '门店拣货', 'process', 'none',
     'fulfillment_order_line,fulfillment_pickup', 'none', 'P2'),
    ('store_pack', '门店打包', 'process', 'none',
     'fulfillment_order_line', 'none', 'P2'),
    ('store_handover', '门店交接', 'process', 'none',
     'fulfillment_order_line', 'none', 'P2'),
    ('pickup_verify', '自提核销', 'process', 'none',
     'fulfillment_pickup', 'none', 'P2'),
    ('return_inspect', '退货验收', 'quality', 'none',
     'sales_order_line,fulfillment_order_line', 'none', 'P2'),
    ('replenish', '门店补货', 'process', 'none',
     'transfer_order,fulfillment_order_line', 'none', 'P2'),
    ('curbside_checkin', '路边自提签到', 'process', 'none',
     'fulfillment_pickup', 'none', 'P2'),
    ('atp_calibrate', 'ATP 校准', 'process', 'none',
     'location_fulfillment_profile,inventory_policy', 'none', 'P2'),
    ('offline_conflict', '离线冲突处理', 'exception', 'none',
     'retail_transaction', 'none', 'P2'),
    ('channel_off_shelf', '渠道下架', 'process', 'none',
     'channel_listing', 'none', 'P2'),
    ('store_short_pick', '门店短拣', 'exception', 'none',
     'fulfillment_order_line', 'none', 'P2'),
    ('promise_recalc', '承诺重算', 'process', 'none',
     'fulfillment_order_line', 'none', 'P2'),
    ('pickup_slot_release', '自提时段释放', 'process', 'none',
     'fulfillment_pickup,delivery_slot', 'none', 'P2'),
)

DEFAULT_RULES = (
    ('ROUTE_DEFAULT', '全渠道默认路由规则', 'route', 1000, {}, {
        'type': 'select_store',
        'params': {
            'weights': {'time': 0.30, 'stock': 0.25, 'cost': 0.20,
                        'capacity': 0.15, 'strategy': 0.10},
            'max_distance_km': None, 'fallback_location_id': None,
            'allow_split': True, 'sla_ship_hours': 48,
            'avg_speed_kmh': 30, 'max_delivery_minutes': 240,
        },
    }, 1),
    ('REDISPATCH_DEFAULT', '全渠道默认超时重派规则', 'redispatch', 1000, {}, {
        'type': 'reroute_order',
        'params': {'max_attempts': 2, 'allow_carrier_change': True},
    }, 1),
    ('REVIEW_FALLBACK', '全渠道默认审单兜底', 'review', 1000, {}, {
        'type': 'auto_confirm', 'params': {'require_risk_check': False},
    }, 1),
)

#: B2B 渠道默认规则种子（复用同一 order_processing_rules / 规则引擎）
B2B_RULES = (
    ('B2B_REVIEW_FALLBACK', 'B2B 默认审单人工确认', 'review', 900,
     {'all': [{'field': 'channel', 'op': 'eq', 'value': 'b2b'}]},
     {'type': 'hold_order', 'params': {
         'reason_code': 'B2B_REVIEW_REQUIRED',
         'task_kind': 'channel_order_exception'}}, 1),
    ('B2B_ROUTE_DEFAULT', 'B2B 默认仓配路由', 'route', 900,
     {'all': [{'field': 'channel', 'op': 'eq', 'value': 'b2b'}]},
     {'type': 'select_warehouse', 'params': {
         'weights': {'time': 0.25, 'stock': 0.30, 'cost': 0.25,
                     'capacity': 0.20, 'strategy': 0.10},
         'max_distance_km': None, 'fallback_location_id': None,
         'allow_split': True, 'sla_ship_hours': 72,
         'avg_speed_kmh': 45, 'max_delivery_minutes': 1440}}, 1),
    ('B2B_REDISPATCH_DEFAULT', 'B2B 默认超时重派', 'redispatch', 900,
     {'all': [{'field': 'channel', 'op': 'eq', 'value': 'b2b'}]},
     {'type': 'reroute_order', 'params': {
         'max_attempts': 2, 'allow_carrier_change': True}}, 1),
)

MENU_SEED = {
    'menu_code': 'omni_store_workbench',
    'menu_name': '门店履约工作台',
    'menu_path': '/omni/store-workbench',
    'page_type': 'worklist',
    'object_types': ['fulfillment_order_line', 'fulfillment_pickup'],
    'primary_object_type': 'fulfillment_order_line',
    'required_permissions': [
        'location_fulfillment_profile:read', 'inventory_policy:read'],
    'description': '全渠道门店作业/自提/异常处理工作台（只读读模型+动作入口）',
    'sort_order': 920,
}


def _has_table(conn, name) -> bool:
    return _ms_has_table(conn, name)


def _columns(conn, table):
    return _ms_table_columns(conn, table)


def _seed_task_kinds(conn):
    if not _has_table(conn, 'task_kind_profiles'):
        return 0
    cols = _columns(conn, 'task_kind_profiles')
    inserted = 0
    for kind, label, category, transaction_profile, doc_refs, result, phase in \
            TASK_KIND_SEED:
        exists = conn.execute(
            'SELECT 1 FROM task_kind_profiles WHERE tenant_id = ? AND kind = ?',
            (TENANT_ID, kind)).fetchone()
        if exists:
            continue
        row = {
            'kind': kind, 'label': label, 'category': category,
            'is_warehouse_task_required': 0,
            'transaction_profile': transaction_profile, 'stock_mode': 'any',
            'allowed_doc_ref_types': doc_refs,
            'allowed_group_types': 'location',
            'result_profile': result, 'is_mobile_enabled': 1,
            'mobile_profile': 'none', 'is_offline_allowed': 0,
            'offline_ttl_minutes': 4320, 'phase': phase, 'is_enabled': 1,
            'created_at': '2026-12-15 00:00:00', 'tenant_id': TENANT_ID,
        }
        keys = [key for key in row if key in cols]
        conn.execute(
            'INSERT INTO task_kind_profiles (%s) VALUES (%s)'
            % (', '.join(keys), ', '.join('?' for _ in keys)),
            [row[key] for key in keys])
        inserted += 1
    return inserted


def _seed_default_rules(conn):
    if not _has_table(conn, 'order_processing_rules'):
        return 0
    cols = _columns(conn, 'order_processing_rules')
    inserted = 0
    for channel, seeds in (('all', DEFAULT_RULES), ('b2b', B2B_RULES)):
        for rule_key, name, rule_type, priority, condition, action, stop in \
                seeds:
            exists = conn.execute(
                'SELECT 1 FROM order_processing_rules WHERE tenant_id = ? '
                'AND rule_key = ?', (TENANT_ID, rule_key)).fetchone()
            if exists:
                continue
            row = {
                'rule_key': rule_key, 'name': name, 'rule_type': rule_type,
                'channel': channel, 'shop_id': None, 'priority': priority,
                'condition': dumps_json(condition),
                'action': dumps_json(action),
                'is_stop_on_match': stop, 'valid_from': None, 'valid_to': None,
                'is_enabled': 1, 'version': 1,
                'description': 'v588 全渠道默认规则种子',
                'created_at': '2026-12-15 00:00:00',
                'updated_at': '2026-12-15 00:00:00', 'tenant_id': TENANT_ID,
            }
            keys = [key for key in row if key in cols]
            conn.execute(
                'INSERT INTO order_processing_rules (%s) VALUES (%s)'
                % (', '.join(keys), ', '.join('?' for _ in keys)),
                [row[key] for key in keys])
            inserted += 1
    return inserted


def _seed_menu(conn):
    if not _has_table(conn, 'menus'):
        return 0
    menu = MENU_SEED
    exists = conn.execute('SELECT 1 FROM menus WHERE menu_code = ?',
                          (menu['menu_code'],)).fetchone()
    if exists:
        return 0
    cols = _columns(conn, 'menus')
    row = {
        'menu_code': menu['menu_code'], 'menu_name': menu['menu_name'],
        'menu_path': menu['menu_path'], 'page_type': menu['page_type'],
        'object_types': dumps_json(menu['object_types']),
        'primary_object_type': menu['primary_object_type'],
        'bo_bindings': dumps_json([]),
        'required_permissions': dumps_json(menu['required_permissions']),
        'required_any_permission': 0, 'description': menu['description'],
        'sort_order': menu['sort_order'], 'is_active': 1,
        'show_in_sidebar': 1, 'auto_generated': 0,
    }
    keys = [key for key in row if key in cols]
    conn.execute(
        'INSERT INTO menus (%s) VALUES (%s)'
        % (', '.join(keys), ', '.join('?' for _ in keys)),
        [row[key] for key in keys])
    return 1


def migrate_conn(conn):
    kinds = _seed_task_kinds(conn)
    rules = _seed_default_rules(conn)
    menus = _seed_menu(conn)
    print('  + seed task_kind_profiles=%d rules=%d menus=%d'
          % (kinds, rules, menus))
    return {'task_kinds': kinds, 'rules': rules, 'menus': menus}


def migrate(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v588] DB 不存在: %s' % path)
        return False
    from meta.core.schema_generator import rebuild_table_with_checks
    rebuild_table_with_checks(str(path), 'menus', {'page_type': [
        'object_list', 'object_detail', 'multi_object_hub', 'custom_page',
        'dashboard', 'report', 'rule_center', 'worklist', '']})
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v588] 开始: 全渠道 O2 履约种子（task_kind/默认规则/菜单）')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v588] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify_conn(conn):
    problems = []
    if _has_table(conn, 'task_kind_profiles'):
        for row in TASK_KIND_SEED:
            if not conn.execute(
                    'SELECT 1 FROM task_kind_profiles WHERE tenant_id = ? '
                    'AND kind = ?', (TENANT_ID, row[0])).fetchone():
                problems.append('缺 task_kind_profile: %s' % row[0])
    else:
        problems.append('缺表 task_kind_profiles')
    if _has_table(conn, 'order_processing_rules'):
        for row in DEFAULT_RULES + B2B_RULES:
            if not conn.execute(
                    'SELECT 1 FROM order_processing_rules WHERE tenant_id = ? '
                    'AND rule_key = ?', (TENANT_ID, row[0])).fetchone():
                problems.append('缺默认规则: %s' % row[0])
    else:
        problems.append('缺表 order_processing_rules')
    if _has_table(conn, 'menus'):
        if not conn.execute('SELECT 1 FROM menus WHERE menu_code = ?',
                            (MENU_SEED['menu_code'],)).fetchone():
            problems.append('缺菜单: %s' % MENU_SEED['menu_code'])
    else:
        problems.append('缺表 menus')
    if problems:
        print('[v588 verify] FAIL: ' + '；'.join(problems))
        return False
    print('[v588 verify] OK: 13 task_kind_profiles / 6 默认规则 / 1 工作台菜单')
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
    if _has_table(conn, 'task_kind_profiles'):
        for row in TASK_KIND_SEED:
            conn.execute(
                'DELETE FROM task_kind_profiles WHERE tenant_id = ? '
                'AND kind = ?', (TENANT_ID, row[0]))
    if _has_table(conn, 'order_processing_rules'):
        for row in DEFAULT_RULES + B2B_RULES:
            conn.execute(
                'DELETE FROM order_processing_rules WHERE tenant_id = ? '
                'AND rule_key = ?', (TENANT_ID, row[0]))
    if _has_table(conn, 'menus'):
        conn.execute('DELETE FROM menus WHERE menu_code = ?',
                     (MENU_SEED['menu_code'],))
    return True


def rollback(db_path):
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        rollback_conn(conn)
        conn.commit()
        print('[v588 rollback] 已回滚种子（task_kind/默认规则/菜单）')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def migrate_pg(data_source):
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)
