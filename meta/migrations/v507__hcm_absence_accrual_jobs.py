# -*- coding: utf-8 -*-
"""v507 —— 应计作业支撑（P0-1）。

两件事：
  1. 重建 absence_ledgers 唯一索引：
     原 (tenant_id, source_type, source_id, event_type) 无法容纳「同租户多员工
     多周期」的 ACCRUAL_JOB.GRANT 批量发放（应计没有来源单据，source_id 统一为 0）。
     新键追加 employee_id / plan_id / effective_date，既保留防重复记账语义，
     又能区分同一作业在多员工多计划间的发放行。原索引更严格，重建不会产生冲突。
  2. 播种 3 个动作权限码（absence_accrual_rule:run / absence_plan:carryover /
     absence_plan:expire）：动作码不会被 CRUD 派生覆盖，必须显式入库。

幂等: DROP/CREATE INDEX IF (NOT) EXISTS + 按 code 查重播种，重复执行为 no-op。
"""
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v507__hcm_absence_accrual_jobs'

INDEX_NAME = 'uq_absence_ledgers_source_event'
INDEX_COLUMNS = (
    'tenant_id', 'source_type', 'source_id', 'event_type',
    'employee_id', 'plan_id', 'effective_date',
)

SEED = (
    ('absence_accrual_rule:run', '应计规则执行本期应计'),
    ('absence_plan:carryover', '假期计划年度结转'),
    ('absence_plan:expire', '假期计划到期处理'),
)


def _has_table(conn, name):
    from meta.migrations._migration_schema import has_table
    return has_table(conn, name)


def _index_columns(conn):
    return [row[2] for row in conn.execute(
        'PRAGMA index_info(%s)' % INDEX_NAME).fetchall()]


def _seed_permissions(conn, seed):
    """按 code 幂等播种；列按实际表裁剪（部分库无 action 列、code 无唯一约束）。"""
    from meta.migrations._migration_schema import table_columns
    columns = set(table_columns(conn, 'permissions'))
    insert_cols = [c for c in ('code', 'name', 'resource_type', 'action') if c in columns]
    created = 0
    for code, name in seed:
        if conn.execute(
                'SELECT 1 FROM permissions WHERE code=? LIMIT 1', [code]).fetchone():
            continue
        values = {'code': code, 'name': name,
                  'resource_type': code.split(':', 1)[0],
                  'action': code.split(':', 1)[1]}
        conn.execute(
            'INSERT INTO permissions (%s) VALUES (%s)'
            % (', '.join(insert_cols), ', '.join('?' for _ in insert_cols)),
            [values[c] for c in insert_cols])
        created += 1
    return created


def migrate_conn(conn) -> int:
    if _has_table(conn, 'absence_ledgers'):
        conn.execute('DROP INDEX IF EXISTS %s' % INDEX_NAME)
        conn.execute(
            'CREATE UNIQUE INDEX IF NOT EXISTS %s ON absence_ledgers(%s)'
            % (INDEX_NAME, ', '.join(INDEX_COLUMNS)))
        print('[v507] 已重建唯一索引 %s' % INDEX_NAME)
    else:
        print('[v507] [SKIP] absence_ledgers 表不存在，跳过索引重建')

    created = 0
    if _has_table(conn, 'permissions'):
        created = _seed_permissions(conn, SEED)
    else:
        print('[v507] [SKIP] permissions 表不存在，跳过权限播种')
    return created


def migrate(db_path, skip_backup=False):
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复备份
    path = Path(db_path)
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        print('[v507] 开始: 应计作业索引与权限码')
        conn.execute('BEGIN')
        created = migrate_conn(conn)
        conn.commit()
        print('[v507] 完成: 新增权限码 %d 条（共 %d 条候选）' % (created, len(SEED)))
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


upgrade = migrate


def verify_conn(conn) -> bool:
    if _has_table(conn, 'absence_ledgers'):
        if tuple(_index_columns(conn)) != INDEX_COLUMNS:
            print('[v507 verify] FAIL: 索引列不符: %s' % (_index_columns(conn),))
            return False
    if _has_table(conn, 'permissions'):
        existing = {row[0] for row in conn.execute('SELECT code FROM permissions')}
        missing = [code for code, _ in SEED if code not in existing]
        if missing:
            print('[v507 verify] FAIL: 缺失 %d 条: %s'
                  % (len(missing), ', '.join(missing)))
            return False
    return True


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v507 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        return verify_conn(conn)
    finally:
        conn.close()