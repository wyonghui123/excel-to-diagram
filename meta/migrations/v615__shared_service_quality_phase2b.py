# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: Phase 2B 质检计划表 + tasks.task_kind 扩展 + 枚举/权限种子。
"""[SSC Phase 2B] 通用质量抽检与整改（v615）。

依据: docs/specs/spec-shared-service-center-object-model-2026-10-31.md §8.3 / §8.9
覆盖:
  1. 新增 service_quality_plans 质检计划对象（抽样方式 / 质检模式 / 质检点 / 整改时限）；
  2. tasks.task_kind CHECK 增加 quality_inspection / rectification（重建表，保留数据与索引）；
  3. 枚举种子：service_quality_sample_method / service_quality_inspection_mode +
     task_kind 新值；
  4. 权限种子：shared_service_quality:read / shared_service_quality:manage。
结果不建汇总表：落 tasks.outputs.inspection_result + service_event(qa_result/rectified)。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from meta.migrations import v614__shared_service_center_phase0 as v614
from meta.migrations._migration_schema import (
    index_sqls as _ms_index_sqls,
    sqlite_ddl_with_autoincrement as _ms_ddl,
    table_columns as _ms_table_columns,
    table_sql as _ms_table_sql,
)

TENANT_ID = 1
ENUM_TYPE_TABLE = 'enum_types'
ENUM_VALUE_TABLE = 'enum_values'
PERMISSION_TABLE = 'permissions'
NEW_TABLES = ('service_quality_plans',)

TABLE_DDL = _ms_ddl({'service_quality_plans': """
CREATE TABLE IF NOT EXISTS service_quality_plans (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    code VARCHAR(50) NOT NULL,
    name VARCHAR(120) NOT NULL,
    catalog_item_id INTEGER NOT NULL,
    provider_org_id INTEGER NOT NULL,
    sample_method VARCHAR(24) NOT NULL DEFAULT 'random' CHECK (sample_method IN ('random', 'risk_stratified', 'llm_risk')),
    sample_ratio REAL,
    sample_size INTEGER,
    inspection_mode VARCHAR(16) NOT NULL DEFAULT 'manual' CHECK (inspection_mode IN ('manual', 'auto', 'hybrid')),
    checklist TEXT,
    rectification_hours INTEGER NOT NULL DEFAULT 24,
    effective_from DATETIME NOT NULL,
    effective_to DATETIME NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code),
    FOREIGN KEY (catalog_item_id) REFERENCES service_catalog_items(id),
    FOREIGN KEY (provider_org_id) REFERENCES orgs(id)
)"""})

NEW_TABLE_INDEX_SQLS = (
    'CREATE UNIQUE INDEX IF NOT EXISTS uidx_service_quality_plan_code '
    'ON service_quality_plans(tenant_id, code)',
    'CREATE INDEX IF NOT EXISTS idx_service_quality_plan_catalog '
    'ON service_quality_plans(catalog_item_id)',
    'CREATE INDEX IF NOT EXISTS idx_service_quality_plan_provider '
    'ON service_quality_plans(provider_org_id)',
    'CREATE INDEX IF NOT EXISTS idx_service_quality_plans_name '
    'ON service_quality_plans(name)',
    'CREATE INDEX IF NOT EXISTS idx_service_quality_plans_tenant '
    'ON service_quality_plans(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_service_quality_plans_uid '
    'ON service_quality_plans(uid)',
)

NEW_TASK_KINDS = ('quality_inspection', 'rectification')
TASK_KIND_CHECK = ', '.join("'%s'" % code for code in (
    v614.TASK_KINDS + NEW_TASK_KINDS))
TASK_DDL = v614.TASK_DDL.replace(
    "CHECK (task_kind IN (%s))" % v614.TASK_KIND_CHECK,
    'CHECK (task_kind IN (%s))' % TASK_KIND_CHECK,
)

NEW_ENUMS = (
    ('service_quality_sample_method', '质检抽样方式', (
        ('random', '随机抽样', 'Random'),
        ('risk_stratified', '风险分层', 'Risk Stratified'),
        ('llm_risk', 'LLM 风险排序', 'LLM Risk'),
    )),
    ('service_quality_inspection_mode', '质检模式', (
        ('manual', '人工质检', 'Manual'),
        ('auto', '自动规则质检', 'Auto'),
        ('hybrid', '混合质检', 'Hybrid'),
    )),
)

TASK_KIND_ENUMS = (
    ('task_kind', '任务类型', (
        ('quality_inspection', '共享服务质检', 'Quality Inspection'),
        ('rectification', '共享服务整改', 'Rectification'),
    )),
)

PERMISSION_SEED = (
    ('shared_service_quality:read', '共享服务质检查看'),
    ('shared_service_quality:manage', '共享服务质检管理'),
)
PERMISSION_CODES = tuple(code for code, _name in PERMISSION_SEED)


def _has_table(conn, name: str) -> bool:
    return v614._has_table(conn, name)


def _columns(conn, table: str) -> set:
    try:
        return set(_ms_table_columns(conn, table))
    except Exception:  # noqa: BLE001
        return set()


def _rebuild_tasks(conn) -> bool:
    if not _has_table(conn, 'tasks'):
        return False
    sql = _ms_table_sql(conn, 'tasks')
    if "'quality_inspection'" in sql and "'rectification'" in sql:
        return False
    indexes = _ms_index_sqls(conn, 'tasks')
    old = 'tasks_v615_old'
    prev_legacy = conn.execute('PRAGMA legacy_alter_table').fetchone()[0]
    conn.execute('PRAGMA legacy_alter_table = ON')
    try:
        conn.execute('DROP TABLE IF EXISTS %s' % old)
        conn.execute('ALTER TABLE tasks RENAME TO %s' % old)
        conn.execute(TASK_DDL)
        new_cols = _columns(conn, 'tasks')
        old_cols = [col for col in _ms_table_columns(conn, old) if col in new_cols]
        if old_cols:
            cols_sql = ', '.join('"%s"' % col for col in old_cols)
            conn.execute('INSERT INTO tasks (%s) SELECT %s FROM %s'
                         % (cols_sql, cols_sql, old))
        conn.execute('DROP TABLE %s' % old)
    finally:
        conn.execute('PRAGMA legacy_alter_table = %d' % int(prev_legacy))
    for index_sql in indexes:
        conn.execute(index_sql)
    return True


def _do_seeds(conn) -> None:
    from meta.migrations import _seed_helper as seed
    seed.ensure_enum_types(conn, NEW_ENUMS, enum_type_table=ENUM_TYPE_TABLE,
                           enum_value_table=ENUM_VALUE_TABLE)
    seed.ensure_enum_types(conn, TASK_KIND_ENUMS,
                           enum_type_table=ENUM_TYPE_TABLE,
                           enum_value_table=ENUM_VALUE_TABLE)
    seed.ensure_permissions(conn, PERMISSION_SEED, table=PERMISSION_TABLE)


def migrate_conn(conn) -> bool:
    if not _has_table(conn, 'service_quality_plans'):
        conn.execute(TABLE_DDL['service_quality_plans'])
    for statement in NEW_TABLE_INDEX_SQLS:
        if _has_table(conn, 'service_quality_plans'):
            conn.execute(statement)
    _rebuild_tasks(conn)
    _do_seeds(conn)
    return True


def migrate(db_path, skip_backup=False) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v615] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v615] 开始: 通用共享服务中心 Phase 2B 质量抽检')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v615] 迁移提交完成')
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return True


def migrate_pg(data_source) -> bool:
    """PG 基线已含目标表结构；只执行种子（任务 CHECK 已随基线更新）。"""
    from meta.migrations._pg_migration_shim import PgMigrationConn
    conn = PgMigrationConn(data_source)
    _do_seeds(conn)
    return True


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        problems = []
        if not _has_table(conn, 'service_quality_plans'):
            problems.append('缺表: service_quality_plans')
        if _has_table(conn, 'tasks'):
            sql = _ms_table_sql(conn, 'tasks')
            if "'quality_inspection'" not in sql or "'rectification'" not in sql:
                problems.append('tasks.task_kind CHECK 缺值: quality_inspection/rectification')
        from meta.migrations import _seed_helper as seed
        problems.extend(seed.verify_enum_types(
            conn, NEW_ENUMS, enum_type_table=ENUM_TYPE_TABLE,
            enum_value_table=ENUM_VALUE_TABLE))
        problems.extend(seed.verify_enum_types(
            conn, TASK_KIND_ENUMS, enum_type_table=ENUM_TYPE_TABLE,
            enum_value_table=ENUM_VALUE_TABLE))
        problems.extend(seed.verify_permissions(
            conn, PERMISSION_CODES, table=PERMISSION_TABLE))
        if problems:
            print('[v615 verify] 失败:')
            for item in problems:
                print('  ! %s' % item)
            return False
        print('[v615 verify] 通过')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v615 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        if _has_table(conn, 'service_quality_plans'):
            count = conn.execute(
                'SELECT COUNT(*) FROM service_quality_plans').fetchone()[0]
            if int(count) > 0:
                print('[v615 rollback] 拒绝: service_quality_plans 非空')
                return False
        conn.execute('BEGIN IMMEDIATE')
        if _has_table(conn, 'service_quality_plans'):
            conn.execute('DROP TABLE IF EXISTS service_quality_plans')
        from meta.migrations import _seed_helper as seed
        seed.delete_permissions(conn, PERMISSION_CODES, table=PERMISSION_TABLE)
        if _has_table(conn, ENUM_VALUE_TABLE):
            conn.execute(
                "DELETE FROM enum_values WHERE enum_type_id='task_kind' "
                "AND code IN ('quality_inspection', 'rectification')")
        seed.delete_enum_types(conn, NEW_ENUMS,
                               enum_type_table=ENUM_TYPE_TABLE,
                               enum_value_table=ENUM_VALUE_TABLE)
        conn.commit()
        print('[v615 rollback] 完成（tasks 重建向前兼容保留）')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
