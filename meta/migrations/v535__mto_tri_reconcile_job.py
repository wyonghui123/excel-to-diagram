# -*- coding: utf-8 -*-
"""v535 —— MTO 三方对账日结作业登记（P2-d）。

依据:
  docs/specs/research-mto-fulfillment-fusion-2026-12-11.md §10（P2-d / P2-g）
  meta/services/fulfillment_completion_shadow_service.py（口径唯一真源）

内容:
  1. 作业定义 `mto_tri_reconcile_daily` → `fulfillment.mto_tri_reconcile`
     （status='paused'，与 v518 在途对账一致：只建能力，不改现网调度）；
  2. 触发器 `cron 30 1 * * *`（在途对账 01:00 之后跑，`enabled=0`，
     由运维启用；不写 `next_run_at`，启用时由调度器计算）。

幂等: 作业按 code 先查后插；触发器按 (job_id, trigger_type='cron') 先查后插。
回滚: 删除触发器和作业定义即可（不触碰业务数据）。
"""
import json
import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v535__mto_tri_reconcile_job'

JOB_TABLE = 'job_definitions'
TRIGGER_TABLE = 'job_triggers'

JOBS = (
    {
        'code': 'mto_tri_reconcile_daily',
        'name': 'MTO 三方对账（计划/完工入库/发运）',
        'description': '逐单比对计划、完工入库、发运；未归属差异按工单派生处理任务'
                       '（origin_key 幂等）；默认暂停，由运维启用',
        'action_id': 'fulfillment.mto_tri_reconcile',
        'permission': '*',
        'cron': '30 1 * * *',
    },
)


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        [name]).fetchone())


def _params_schema(action_id: str) -> str:
    return json.dumps({
        'type': 'object',
        'required': ['action_id'],
        'additionalProperties': False,
        'properties': {
            'action_id': {'type': 'string', 'const': action_id},
            'payload': {'type': 'object'},
            'permissions': {'type': 'array'},
        },
    }, ensure_ascii=False)


def _default_params(job: dict) -> str:
    return json.dumps({
        'action_id': job['action_id'],
        'payload': {'limit': 500, 'tolerance': 0},
        'permissions': [job['permission']],
    }, ensure_ascii=False)


def _seed_job(conn: sqlite3.Connection, job: dict):
    row = conn.execute('SELECT id FROM %s WHERE code=?' % JOB_TABLE,
                       [job['code']]).fetchone()
    if row:
        return row[0], False
    conn.execute(
        'INSERT INTO %s (code, name, description, executor_type, handler, '
        'params_schema, default_params, timeout_seconds, max_attempts, '
        'backoff_seconds, record_mode, status, created_at, updated_at) '
        "VALUES (?, ?, ?, 'python', 'bo_action', ?, ?, 300, 2, 60, "
        "'all', 'paused', datetime('now'), datetime('now'))" % JOB_TABLE,
        [job['code'], job['name'], job['description'],
         _params_schema(job['action_id']), _default_params(job)])
    return conn.execute('SELECT id FROM %s WHERE code=?' % JOB_TABLE,
                        [job['code']]).fetchone()[0], True


def _seed_trigger(conn: sqlite3.Connection, job_id, job: dict) -> bool:
    row = conn.execute(
        'SELECT 1 FROM %s WHERE job_id=? AND trigger_type=?' % TRIGGER_TABLE,
        [job_id, 'cron']).fetchone()
    if row:
        return False
    conn.execute(
        'INSERT INTO %s (job_id, trigger_type, cron_expr, enabled, '
        'next_run_at, created_at) '
        "VALUES (?, 'cron', ?, 0, NULL, datetime('now'))" % TRIGGER_TABLE,
        [job_id, job['cron']])
    return True


def migrate(db_path, skip_backup: bool = False) -> bool:
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复整库备份
    path = Path(db_path)
    if not path.exists():
        print('[v535] DB 不存在: %s' % path)
        return False

    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v535] 开始: MTO 三方对账日结作业')
        if not (_has_table(conn, JOB_TABLE) and _has_table(conn, TRIGGER_TABLE)):
            print('  - [SKIP] 作业表不存在，跳过登记')
            return True
        conn.execute('BEGIN IMMEDIATE')
        for job in JOBS:
            job_id, created = _seed_job(conn, job)
            trigger_created = _seed_trigger(conn, job_id, job)
            print('  - %s %s（cron=%s, trigger=%s）' % (
                '[NEW]' if created else '[SKIP]', job['code'],
                job['cron'], 'new' if trigger_created else 'skip'))
        conn.commit()
        print('[v535] 完成')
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
        print('[v535 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        if not _has_table(conn, JOB_TABLE):
            print('[v535 verify] [SKIP] 作业表不存在')
            return True
        problems = []
        for job in JOBS:
            row = conn.execute(
                'SELECT id, status FROM %s WHERE code=?' % JOB_TABLE,
                [job['code']]).fetchone()
            if not row:
                problems.append('%s(缺作业定义)' % job['code'])
                continue
            if row[1] not in ('active', 'paused', 'disabled'):
                problems.append('作业状态非法: %s' % row[1])
            trigger = conn.execute(
                'SELECT cron_expr FROM %s WHERE job_id=? AND trigger_type=?'
                % TRIGGER_TABLE, [row[0], 'cron']).fetchone()
            if not trigger or trigger[0] != job['cron']:
                problems.append('%s(缺 cron 触发器 %s)' % (
                    job['code'], job['cron']))
        if problems:
            for problem in problems:
                print('[v535 verify] FAIL: %s' % problem)
            return False
        print('[v535 verify] OK')
        return True
    finally:
        conn.close()