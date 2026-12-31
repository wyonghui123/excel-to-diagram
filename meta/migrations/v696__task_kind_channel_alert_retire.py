# -*- coding: utf-8 -*-
"""v696：24 个渠道/门店/售后告警 task_kind 退役（PTOM S5 / spec §14.2.3 / §15.3.3）。

依据:
  docs/specs/spec-platform-task-case-workflow-model-2026-12-24.md §15.5 / §15.6 S5

内容:
  · 断言 tasks 无 task_kind IN (24 值) 的冲突行（应恒 0，否则中止并打印计数）；
  · tasks.task_kind CHECK 先放宽为 53 值并集，再收口为 29 保留值（同 v693 口径）；
  · 删除 enum_values(task_kind) 中的 24 个退役值；
  · 删除 task_kind_profiles 中的 24 行退役画像（v695 已置 is_enabled=0）；
  · 不改 tasks 任何行/列（存量 tasks 只读投影保留到下个版本评审清理）。

幂等: 重复执行删除 0 行、CHECK 值域已一致即跳过重建。
回滚: tasks.task_kind CHECK 放宽回 53 值；从 RETIRED_TASK_KIND_VALUES 重建
  enum_values(task_kind) 24 行与 task_kind_profiles 24 行（最小字段集）。
"""
import sqlite3
import sys
from pathlib import Path
from typing import List

from meta.migrations._migration_schema import has_table, table_columns, table_sql

MIGRATION_NAME = 'v696__task_kind_channel_alert_retire'

TENANT_ID = 1

#: 24 个告警类 task_kind（已迁至 alert_event.yaml alert_type，S5 退役）
RETIRED_TASK_KIND_VALUES = (
    'atp_calibrate', 'offline_conflict', 'channel_off_shelf', 'store_short_pick',
    'promise_recalc', 'pickup_slot_release', 'channel_map_missing',
    'channel_status_unmapped', 'channel_address_decrypt_failed',
    'channel_order_exception', 'channel_stock_sync_failed',
    'channel_waybill_failed', 'channel_ship_overdue',
    'channel_collection_overdue', 'channel_false_shipment_risk',
    'channel_invoice_upload', 'channel_privacy_number_expiry',
    'channel_presale_due', 'channel_after_sale_deadline',
    'channel_arbitration', 'channel_settlement_diff', 'channel_auth_expiry',
    'after_sale_deadline', 'after_sale_arbitration',
)

#: 29 个保留 task_kind（作业动作 14 + 门店动作 7 + 绩效 5 + 共享服务 3）
RETAINED_TASK_KIND_VALUES = (
    'wms_pick', 'wms_putaway', 'wms_replenish', 'wms_move', 'wms_stage',
    'wms_pack', 'production_operation', 'vas_operation', 'wms_inspection',
    'wms_count', 'acceptance', 'data_collection', 'service_visit',
    'asset_operation',
    'store_pick', 'store_pack', 'store_handover', 'pickup_verify',
    'return_inspect', 'replenish', 'curbside_checkin',
    'performance_self_eval', 'performance_manager_eval',
    'performance_participant_feedback', 'performance_ack',
    'performance_approval',
    'service_review', 'quality_inspection', 'rectification',
)


def _bootstrap() -> None:
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


def requires_tables() -> List[str]:
    return ['tasks']


def prerequisites() -> List[str]:
    return ['v695__journey_template_and_alert_backfill']


def _in_clause(values) -> str:
    return ', '.join('?' for _ in values)


def _union_values() -> List[str]:
    """迁移窗口期 CHECK：保留 29 + 退役 24 并集（先放宽再收口，同 v693）。"""
    return list(RETAINED_TASK_KIND_VALUES) + list(RETIRED_TASK_KIND_VALUES)


def _count_retired_task_rows(conn) -> int:
    row = conn.execute(
        'SELECT COUNT(1) FROM tasks WHERE task_kind IN (%s)'
        % _in_clause(RETIRED_TASK_KIND_VALUES),
        RETIRED_TASK_KIND_VALUES).fetchone()
    return int(row[0] or 0) if row else 0


def _assert_no_retired_tasks(conn) -> None:
    if not has_table(conn, 'tasks'):
        return
    conflict = _count_retired_task_rows(conn)
    if conflict:
        raise RuntimeError(
            '[v696] tasks 仍有 %d 行使用已退役 task_kind（24 值）；'
            '按 spec §15.7 这些行应仅作只读投影并先下线，迁移中止' % conflict)


def _delete_retired_metadata(conn):
    enums_deleted = 0
    profiles_deleted = 0
    placeholders = _in_clause(RETIRED_TASK_KIND_VALUES)
    if has_table(conn, 'enum_values'):
        cur = conn.execute(
            "DELETE FROM enum_values WHERE enum_type_id = 'task_kind' "
            'AND code IN (%s)' % placeholders, RETIRED_TASK_KIND_VALUES)
        enums_deleted = cur.rowcount or 0
    if has_table(conn, 'task_kind_profiles'):
        cur = conn.execute(
            'DELETE FROM task_kind_profiles WHERE kind IN (%s)' % placeholders,
            RETIRED_TASK_KIND_VALUES)
        profiles_deleted = cur.rowcount or 0
    return {'enum_values_deleted': max(enums_deleted, 0),
            'task_kind_profiles_deleted': max(profiles_deleted, 0)}


def migrate_conn(conn):
    """在已打开连接上执行（内存库 / PG shim / 测试用；事务由调用方控制）。"""
    _assert_no_retired_tasks(conn)
    return _delete_retired_metadata(conn)


def migrate(db_path, skip_backup: bool = False) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v696] DB 不存在: %s' % path)
        return False
    _bootstrap()
    from meta.core.schema_generator import rebuild_table_with_checks
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        _assert_no_retired_tasks(conn)
    finally:
        conn.close()
    # 1) 先放宽 CHECK 为 53 值并集（同 v693 窗口期口径）
    rebuild_table_with_checks(
        str(path), 'tasks', {'task_kind': _union_values()})
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v696] 开始: 24 告警 task_kind 退役（枚举/画像/CHECK）')
        conn.execute('BEGIN IMMEDIATE')
        result = _delete_retired_metadata(conn)
        conn.commit()
        print('[v696] 元数据清理完成: %s' % result)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    # 2) 收口 CHECK 为 29 保留值
    rebuild_table_with_checks(
        str(path), 'tasks',
        {'task_kind': list(RETAINED_TASK_KIND_VALUES)})
    print('[v696] tasks.task_kind CHECK 已收口为 %d 个保留值'
          % len(RETAINED_TASK_KIND_VALUES))
    return True


def _restore_enum_values(conn) -> int:
    if not (has_table(conn, 'enum_types') and has_table(conn, 'enum_values')):
        return 0
    if not conn.execute(
            "SELECT 1 FROM enum_types WHERE id = 'task_kind'").fetchone():
        return 0
    cols = set(table_columns(conn, 'enum_values'))
    restored = 0
    for offset, code in enumerate(RETIRED_TASK_KIND_VALUES, start=1):
        if conn.execute(
                "SELECT 1 FROM enum_values WHERE enum_type_id = 'task_kind' "
                'AND code = ?', (code,)).fetchone():
            continue
        row = {
            'enum_type_id': 'task_kind', 'code': code, 'name': code,
            'name_en': code, 'sort_order': 200 + offset,
            'is_active': 1, 'is_system': 0,
        }
        keys = [key for key in row if key in cols]
        conn.execute(
            'INSERT INTO enum_values (%s) VALUES (%s)'
            % (', '.join(keys), ', '.join('?' for _ in keys)),
            [row[key] for key in keys])
        restored += 1
    return restored


def _restore_profiles(conn) -> int:
    if not has_table(conn, 'task_kind_profiles'):
        return 0
    cols = set(table_columns(conn, 'task_kind_profiles'))
    restored = 0
    for code in RETIRED_TASK_KIND_VALUES:
        if conn.execute(
                'SELECT 1 FROM task_kind_profiles WHERE tenant_id = ? '
                'AND kind = ?', (TENANT_ID, code)).fetchone():
            continue
        row = {
            'kind': code, 'label': code, 'category': 'exception',
            'is_warehouse_task_required': 0, 'transaction_profile': 'none',
            'stock_mode': 'any', 'result_profile': 'none',
            'is_mobile_enabled': 0, 'mobile_profile': 'none',
            'is_offline_allowed': 0, 'offline_ttl_minutes': 4320,
            'phase': 'P2', 'is_enabled': 1,
            'created_at': '2026-12-26 00:00:00', 'tenant_id': TENANT_ID,
        }
        keys = [key for key in row if key in cols]
        conn.execute(
            'INSERT INTO task_kind_profiles (%s) VALUES (%s)'
            % (', '.join(keys), ', '.join('?' for _ in keys)),
            [row[key] for key in keys])
        restored += 1
    return restored


def _restore_conn(conn):
    return {
        'enum_values_restored': _restore_enum_values(conn),
        'task_kind_profiles_restored': _restore_profiles(conn),
    }


def rollback_conn(conn):
    return _restore_conn(conn)


def rollback(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v696 rollback] DB 不存在: %s' % path)
        return False
    _bootstrap()
    from meta.core.schema_generator import rebuild_table_with_checks
    rebuild_table_with_checks(
        str(path), 'tasks', {'task_kind': _union_values()})
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        result = rollback_conn(conn)
        conn.commit()
        print('[v696 rollback] 完成: %s' % result)
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


#: 兼容别名（迁移框架统一入口）
downgrade = rollback


def verify_conn(conn) -> bool:
    problems: List[str] = []
    placeholders = _in_clause(RETIRED_TASK_KIND_VALUES)
    if not has_table(conn, 'tasks'):
        problems.append('缺表 tasks')
    else:
        conflict = _count_retired_task_rows(conn)
        if conflict:
            problems.append('tasks 仍含 %d 行已退役 task_kind' % conflict)
        if not getattr(conn, 'is_pg_shim', False):
            ddl = table_sql(conn, 'tasks') or ''
            if 'CHECK' in ddl.upper():
                for code in RETIRED_TASK_KIND_VALUES:
                    if "'%s'" % code in ddl:
                        problems.append('tasks.task_kind CHECK 仍含已退役值: %s' % code)
                for code in RETAINED_TASK_KIND_VALUES:
                    if "'%s'" % code not in ddl:
                        problems.append('tasks.task_kind CHECK 缺保留值: %s' % code)
    if has_table(conn, 'enum_values'):
        rows = conn.execute(
            "SELECT code FROM enum_values WHERE enum_type_id = 'task_kind' "
            'AND code IN (%s)' % placeholders,
            RETIRED_TASK_KIND_VALUES).fetchall()
        if rows:
            problems.append('enum_values(task_kind) 仍含已退役值: %s'
                            % sorted(row[0] for row in rows))
    if has_table(conn, 'task_kind_profiles'):
        rows = conn.execute(
            'SELECT kind FROM task_kind_profiles WHERE kind IN (%s)'
            % placeholders, RETIRED_TASK_KIND_VALUES).fetchall()
        if rows:
            problems.append('task_kind_profiles 仍含已退役 kind: %s'
                            % sorted(row[0] for row in rows))
    if problems:
        print('[v696 verify] FAIL: ' + '；'.join(problems))
        return False
    print('[v696 verify] OK: task_kind 29 保留值 / 24 退役值已清理')
    return True


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def migrate_pg(data_source):
    from meta.migrations._pg_migration_shim import run_pg_migration_conn

    def _pg_conn(conn):
        return migrate_conn(conn)

    return run_pg_migration_conn(data_source, _pg_conn)
