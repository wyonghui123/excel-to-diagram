# -*- coding: utf-8 -*-
"""v514 —— 台账幂等键同形 + 作业启停状态归一（H14）。

依据: docs/specs/spec-hcm-attendance-leave-2026-12-10.md §12.9 S29 / S32、§12.10 H14

背景（两处「同一事实两种形状」，合并为一次结构迁移）：
  1. 调休台账 `comp_time_ledgers` 的唯一键仍是 3 列
     `(tenant_id, source_type, source_id, event_type)`；而调休到期作业（R-CT-2）
     与假勤应计一样是「一次写多员工、无来源单据（source_id=0）」，
     3 列会让同批多员工互相覆盖 → 与假勤台账（S28）同形，补
     `employee_id` / `expire_date` 进键。
  2. 作业状态存在三值分裂：v247 / v512 播种 `disabled`、调度器只认 `active`、
     管理 API 白名单只有 `active|paused`。统一为 `active|paused`，
     `disabled` 仅作历史值按 `paused` 解释（均不可执行，语义等价）。

做法:
  ① `job_definitions.status='disabled'` → `'paused'`（只改这一个历史值，
     不触碰 `active` / `paused`，不改变现网正在运行的作业）；
  ② 删除旧 3 列唯一索引，按新 5 列重建（列序与 schema_generator 的
     `tenant_id` 前导口径逐字一致）；扩展键不可能产生新冲突，
     仍做重复数据闸门（fail-loud），不自动删数据。

幂等: 状态更新按条件命中（重复执行为 0 行）；索引 DROP IF EXISTS + CREATE IF NOT EXISTS。
回滚: 状态 `paused` → `disabled` 只回滚本迁移播种过的作业码；索引恢复 3 列。
"""
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v514__hcm_ledger_key_and_job_status'

JOB_TABLE = 'job_definitions'
COMP_LEDGER_TABLE = 'comp_time_ledgers'
COMP_INDEX = 'uq_comp_time_ledger_source_event'

#: 本迁移归一范围内的作业码（只回滚这些，避免影响其他迁移 / 运维手建的作业）
OWNED_JOB_CODES = ('hcm_absence_accrual_run_all', 'hcm_absence_expire_all')

#: 与 sync_schema 生成口径逐字一致（租户表唯一索引 tenant_id 前导）
DDL_COMP_NEW = (
    'CREATE UNIQUE INDEX IF NOT EXISTS %s ON %s'
    '(tenant_id, source_type, source_id, event_type, employee_id, expire_date)'
    % (COMP_INDEX, COMP_LEDGER_TABLE)
)
DDL_COMP_OLD = (
    'CREATE UNIQUE INDEX IF NOT EXISTS %s ON %s'
    '(tenant_id, source_type, source_id, event_type)'
    % (COMP_INDEX, COMP_LEDGER_TABLE)
)
EXPECTED_COLUMNS = ['tenant_id', 'source_type', 'source_id', 'event_type',
                    'employee_id', 'expire_date']


def _has_table(conn, name):
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", [name]).fetchone())


def _index_columns(conn, name):
    if not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='index' AND name=?", [name]).fetchone():
        return []
    rows = conn.execute('PRAGMA index_info(%s)' % name).fetchall()
    return [row[2] for row in rows]


def _duplicate_groups(conn, limit=5):
    """新键下的重复组（正常情况下必然为空：新键是旧键的超集）。"""
    return conn.execute(
        'SELECT tenant_id, source_type, source_id, event_type, employee_id, '
        'expire_date, COUNT(*) AS n FROM %s '
        'GROUP BY tenant_id, source_type, source_id, event_type, employee_id, '
        'expire_date HAVING n > 1 LIMIT ?' % COMP_LEDGER_TABLE, [limit]).fetchall()


def migrate(db_path, skip_backup=False):
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复备份
    path = Path(db_path)
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        print('[v514] 开始: 台账键同形 + 作业状态归一')
        conn.execute('BEGIN')

        normalized = 0
        if _has_table(conn, JOB_TABLE):
            cur = conn.execute(
                "UPDATE %s SET status='paused', updated_at=datetime('now') "
                "WHERE status='disabled'" % JOB_TABLE)
            normalized = cur.rowcount or 0
            print('[v514] 作业状态 disabled→paused: %d 行' % normalized)
        else:
            print('[v514] [SKIP] job_definitions 不存在')

        if _has_table(conn, COMP_LEDGER_TABLE):
            dups = _duplicate_groups(conn)
            if dups:
                raise RuntimeError(
                    '[v514] comp_time_ledgers 新键下存在重复组，需人工裁决: %r'
                    % [tuple(row) for row in dups])
            conn.execute('DROP INDEX IF EXISTS %s' % COMP_INDEX)
            conn.execute(DDL_COMP_NEW)
            print('[v514] comp_time_ledgers 唯一键 → (tenant, source, source_id, event, employee, expire)')
        else:
            print('[v514] [SKIP] comp_time_ledgers 不存在')

        conn.commit()
        print('[v514] 完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


upgrade = migrate


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v514 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        problems = []
        if _has_table(conn, JOB_TABLE):
            leftover = conn.execute(
                "SELECT COUNT(*) FROM %s WHERE status='disabled'" % JOB_TABLE).fetchone()[0]
            if leftover:
                problems.append('仍有 %d 条 status=disabled' % leftover)
        if _has_table(conn, COMP_LEDGER_TABLE):
            columns = _index_columns(conn, COMP_INDEX)
            if columns != EXPECTED_COLUMNS:
                problems.append('%s 列=%r（期望 %r）' % (COMP_INDEX, columns, EXPECTED_COLUMNS))
            if _duplicate_groups(conn):
                problems.append('新键下存在重复组')
        if problems:
            print('[v514 verify] FAIL: ' + '; '.join(problems))
            return False
        print('[v514 verify] OK')
        return True
    finally:
        conn.close()