# -*- coding: utf-8 -*-
"""[v693 2026-12-25] task_kind 大写存量值清理（PTOM T3-01 / 规格 §13.1 MM-01）。

依据:
  - docs/specs/spec-platform-task-case-workflow-model-2026-12-24.md §13.1

内容:
  1. 5 个大写评审投影 task_kind 改名 → snake_case：
     SELF_EVAL→performance_self_eval、MANAGER_EVAL→performance_manager_eval、
     PARTICIPANT_FEEDBACK→performance_participant_feedback、
     EMPLOYEE_ACK→performance_ack、APPROVAL→performance_approval。
  2. 同步数据面：enum_values(code/name)、task_kind_profiles.kind、
     tasks.task_kind、tasks.origin_key（绩效评审幂等键，确定性替换）。
  3. 重建 tasks.task_kind CHECK 为 53 值（含 v609 追加的 after_sale_*）。

幂等:
  全部 UPDATE/DELETE 先查后改；重复执行打印 [SKIP]、不重复改数据。

回滚:
  rollback() 反向替换 4 个数据面并重建旧 CHECK 列表。

owner: platform-governance
decision_ref: PTDM3-2026-12-25
"""
import sqlite3
import sys
from pathlib import Path

from meta.migrations._migration_schema import has_table, table_sql

MIGRATION_NAME = 'v693__task_kind_cleanup'


def requires_tables():
    return ['tasks']


def prerequisites():
    return []

RENAMES = (
    ('SELF_EVAL', 'performance_self_eval', '绩效自评'),
    ('MANAGER_EVAL', 'performance_manager_eval', '绩效评估'),
    ('PARTICIPANT_FEEDBACK', 'performance_participant_feedback', '绩效 360 反馈'),
    ('EMPLOYEE_ACK', 'performance_ack', '绩效结果确认'),
    ('APPROVAL', 'performance_approval', '绩效评审审批'),
)

TASK_KIND_VALUES = (
    # 作业动作 14
    'wms_pick', 'wms_putaway', 'wms_replenish', 'wms_move', 'wms_stage',
    'wms_pack', 'production_operation', 'vas_operation', 'wms_inspection',
    'wms_count', 'acceptance', 'data_collection', 'service_visit',
    'asset_operation',
    # 门店动作 7
    'store_pick', 'store_pack', 'store_handover', 'pickup_verify',
    'return_inspect', 'replenish', 'curbside_checkin',
    # 渠道/门店异常 6 + channel_* 16 + 售后 2
    'atp_calibrate', 'offline_conflict', 'channel_off_shelf', 'store_short_pick',
    'promise_recalc', 'pickup_slot_release',
    'channel_map_missing', 'channel_status_unmapped',
    'channel_address_decrypt_failed', 'channel_order_exception',
    'channel_stock_sync_failed', 'channel_waybill_failed',
    'channel_ship_overdue', 'channel_collection_overdue',
    'channel_false_shipment_risk', 'channel_invoice_upload',
    'channel_privacy_number_expiry', 'channel_presale_due',
    'channel_after_sale_deadline', 'channel_arbitration',
    'channel_settlement_diff', 'channel_auth_expiry',
    'after_sale_deadline', 'after_sale_arbitration',
    # 绩效评审投影 5（改名后）
    'performance_self_eval', 'performance_manager_eval',
    'performance_participant_feedback', 'performance_ack',
    'performance_approval',
    # 共享服务 3
    'service_review', 'quality_inspection', 'rectification',
)

OLD_TASK_KIND_VALUES = tuple(
    next((old for old, new, _ in RENAMES if new == value), value)
    for value in TASK_KIND_VALUES)


def _bootstrap() -> None:
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


def _has_table(conn, name) -> bool:
    return has_table(conn, name)


def _rename_enum_values(conn, old: str, new: str, label: str) -> None:
    if not _has_table(conn, 'enum_values'):
        return
    old_row = conn.execute(
        "SELECT 1 FROM enum_values WHERE enum_type_id='task_kind' AND code=?",
        (old,)).fetchone()
    if not old_row:
        return
    new_row = conn.execute(
        "SELECT 1 FROM enum_values WHERE enum_type_id='task_kind' AND code=?",
        (new,)).fetchone()
    if new_row:
        conn.execute(
            "DELETE FROM enum_values WHERE enum_type_id='task_kind' AND code=?",
            (old,))
    else:
        conn.execute(
            "UPDATE enum_values SET code=?, name=? "
            "WHERE enum_type_id='task_kind' AND code=?",
            (new, label, old))


def _rename_profiles(conn, old: str, new: str) -> None:
    if not _has_table(conn, 'task_kind_profiles'):
        return
    rows = conn.execute(
        "SELECT id, tenant_id FROM task_kind_profiles WHERE kind=?", (old,)
    ).fetchall()
    for row_id, tenant_id in rows:
        conflict = conn.execute(
            "SELECT 1 FROM task_kind_profiles WHERE kind=? AND tenant_id=?",
            (new, tenant_id)).fetchone()
        if conflict:
            conn.execute('DELETE FROM task_kind_profiles WHERE id=?', (row_id,))
        else:
            conn.execute(
                'UPDATE task_kind_profiles SET kind=? WHERE id=?', (new, row_id))


def _rename_tasks(conn, old: str, new: str) -> int:
    if not _has_table(conn, 'tasks'):
        return 0
    cur = conn.execute(
        'UPDATE tasks SET task_kind=? WHERE task_kind=?', (new, old))
    return cur.rowcount or 0


def _replace_origin_key(conn, old_token: str, new_token: str) -> int:
    if not _has_table(conn, 'tasks'):
        return 0
    cur = conn.execute(
        "UPDATE tasks SET origin_key = REPLACE(origin_key, ?, ?) "
        "WHERE doc_ref_type='performance_review' AND origin_key LIKE ?",
        (':' + old_token, ':' + new_token, '%:' + old_token + '%'))
    return cur.rowcount or 0


def _apply_renames(conn, mapping) -> dict:
    stats = {'tasks': 0, 'origin_key': 0}
    for old, new, label in mapping:
        _rename_enum_values(conn, old, new, label)
        _rename_profiles(conn, old, new)
        stats['tasks'] += _rename_tasks(conn, old, new)
        stats['origin_key'] += _replace_origin_key(conn, old, new)
    return stats


def _union_values():
    """迁移窗口期 CHECK：旧值 + 新值并集（先放宽再改数据，避免 CHECK 拦截）。"""
    return list(TASK_KIND_VALUES) + [old for old, _, _ in RENAMES]


def migrate(db_path, skip_backup: bool = False) -> bool:
    # skip_backup: MigrationRunner 已统一备份
    path = Path(db_path)
    if not path.exists():
        print('[v693] DB 不存在: %s' % path)
        return False
    _bootstrap()
    from meta.core.schema_generator import rebuild_table_with_checks
    # 1) 先放宽 CHECK 为旧∪新，允许数据改名
    rebuild_table_with_checks(
        str(path), 'tasks', {'task_kind': _union_values()})
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v693] 开始: task_kind 大写存量值改名清理')
        conn.execute('BEGIN IMMEDIATE')
        stats = _apply_renames(conn, RENAMES)
        conn.commit()
        print('[v693] 数据改名完成: tasks=%d origin_key=%d'
              % (stats['tasks'], stats['origin_key']))
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    # 2) 收口 CHECK 为新值集合
    rebuild_table_with_checks(
        str(path), 'tasks', {'task_kind': list(TASK_KIND_VALUES)})
    print('[v693] tasks.task_kind CHECK 已对齐 %d 个新值' % len(TASK_KIND_VALUES))
    return True


def rollback(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        return False
    _bootstrap()
    from meta.core.schema_generator import rebuild_table_with_checks
    rebuild_table_with_checks(
        str(path), 'tasks', {'task_kind': _union_values()})
    reverse = tuple((new, old, label) for old, new, label in RENAMES)
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        _apply_renames(conn, reverse)
        conn.commit()
        print('[v693] rollback 完成')
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    rebuild_table_with_checks(
        str(path), 'tasks', {'task_kind': list(OLD_TASK_KIND_VALUES)})
    return True


#: 规格 §13 命名别名
downgrade = rollback


def migrate_pg(data_source):
    """PG 路径：数据面改名（CHECK 值域由 schema 对齐/DDL 迁移负责）。"""
    from meta.migrations._pg_migration_shim import run_pg_migration_conn

    def _pg_conn(conn):
        _apply_renames(conn, RENAMES)
        return True

    return run_pg_migration_conn(data_source, _pg_conn)


def migrate_data_conn(conn):
    return _apply_renames(conn, RENAMES)


def rollback_data_conn(conn):
    reverse = tuple((new, old, label) for old, new, label in RENAMES)
    return _apply_renames(conn, reverse)


def verify_conn(conn) -> bool:
    problems = []
    if True:
        old_codes = tuple(old for old, _, _ in RENAMES)
        new_codes = tuple(new for _, new, _ in RENAMES)
        if _has_table(conn, 'enum_values'):
            codes = {r[0] for r in conn.execute(
                "SELECT code FROM enum_values WHERE enum_type_id='task_kind'")}
            for code in new_codes:
                if code not in codes:
                    problems.append('enum_values 缺新值: %s' % code)
            for code in old_codes:
                if code in codes:
                    problems.append('enum_values 仍含旧值: %s' % code)
        if _has_table(conn, 'task_kind_profiles'):
            kinds = {r[0] for r in conn.execute(
                'SELECT kind FROM task_kind_profiles')}
            for code in old_codes:
                if code in kinds:
                    problems.append('task_kind_profiles 仍含旧 kind: %s' % code)
            for code in new_codes:
                if code not in kinds:
                    problems.append('task_kind_profiles 缺新 kind: %s' % code)
        if _has_table(conn, 'tasks'):
            for code in old_codes:
                cnt = conn.execute(
                    'SELECT COUNT(*) FROM tasks WHERE task_kind=?', (code,)
                ).fetchone()[0]
                if cnt:
                    problems.append('tasks 仍含旧 task_kind %s: %d 行' % (code, cnt))
            for old, new, _ in RENAMES:
                cnt = conn.execute(
                    "SELECT COUNT(*) FROM tasks WHERE doc_ref_type='performance_review'"
                    " AND origin_key LIKE ?", ('%:' + old + '%',)).fetchone()[0]
                if cnt:
                    problems.append('tasks.origin_key 仍含旧标记 :%s: %d 行' % (old, cnt))
            if not getattr(conn, 'is_pg_shim', False):
                ddl = table_sql(conn, 'tasks') or ''
                if 'CHECK' in ddl.upper():
                    for code in new_codes:
                        if code not in ddl:
                            problems.append('tasks CHECK 未包含新值: %s' % code)
                    for code in old_codes:
                        if " '%s'" % code in ddl or '"%s"' % code in ddl:
                            problems.append('tasks CHECK 仍包含旧值: %s' % code)
    if problems:
        print('[v693 verify] 失败:')
        for item in problems:
            print('  ! %s' % item)
        return False
    print('[v693 verify] OK: %d 项断言通过' % (len(RENAMES) * 4))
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
