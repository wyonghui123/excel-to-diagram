# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 作业定义/触发器播种迁移按平台既有口径（v512）直写 job_definitions。
"""v562 —— HCM 招聘 ATS（B2）批量作业定义播种（T6 保留期清理 / T12 SLA 扫描）。

背景：
  B2 服务的三个批量入口已落成 action_runtime 动作，但后台作业需要独立定义：

    hcm_recruiting_offer_expire       → offer.expire（每日 02:30，过期未回应 Offer 置 EXPIRED）
    hcm_recruiting_candidate_purge    → candidate.purge_expired（每日 03:00，匿名化过期候选人）
    hcm_recruiting_stage_sla_scan     → job_application.scan_sla（每日 09:00，抛 stage_sla_breached）

  动作声明见 meta/schemas/{offer,candidate,job_application}.yaml 的 action_runtime，
  handler 见 offer_service / recruiting_service。

边界：
  · 作业与触发器一律 status='disabled' / enabled=0 —— 只建能力，不改现网调度；
  · 幂等：按 code / (job_id, trigger_type) 先查后插，重复执行为 no-op；
  · 不写 task_runs。
"""

import json
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v562__hcm_recruiting_jobs'

JOB_TABLE = 'job_definitions'
TRIGGER_TABLE = 'job_triggers'

JOBS = (
    {
        'code': 'hcm_recruiting_offer_expire',
        'name': 'Offer 过期处理（全量）',
        'description': '对 expires_on 已过的 ISSUED Offer 逐条推进 EXPIRED；默认禁用，由运维启用',
        'action_id': 'offer.expire',
        'permission': '*',
        'cron': '30 2 * * *',
    },
    {
        'code': 'hcm_recruiting_candidate_purge',
        'name': '候选人保留期清理（全量）',
        'description': '对 retention_until 已过且未匿名化的候选人抹除 PII（保留去重哈希）；默认禁用',
        'action_id': 'candidate.purge_expired',
        'permission': 'candidate:purge',
        'cron': '0 3 * * *',
    },
    {
        'code': 'hcm_recruiting_stage_sla_scan',
        'name': '招聘阶段 SLA 扫描（全量）',
        'description': '扫描超阶段 SLA 的进行中申请并按 (申请, 阶段, 进入时间) 幂等发事件；默认禁用',
        'action_id': 'job_application.scan_sla',
        'permission': '*',
        'cron': '0 9 * * *',
    },
)


def _has_table(conn, name):
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", [name]).fetchone())


def _params_schema(action_id):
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


def _default_params(job):
    return json.dumps({
        'action_id': job['action_id'],
        'payload': {},
        'permissions': [job['permission']],
    }, ensure_ascii=False)


def _seed_job(conn, job):
    """返回 (job_id, created)。已存在则不动（避免覆盖现网启停状态）。"""
    row = conn.execute(
        'SELECT id FROM %s WHERE code=?' % JOB_TABLE, [job['code']]).fetchone()
    if row:
        return row[0], False
    conn.execute(
        'INSERT INTO %s (code, name, description, executor_type, handler, '
        'params_schema, default_params, timeout_seconds, max_attempts, '
        'backoff_seconds, record_mode, status, created_at, updated_at) '
        "VALUES (?, ?, ?, 'python', 'bo_action', ?, ?, 300, 2, 60, "
        "'all', 'disabled', datetime('now'), datetime('now'))" % JOB_TABLE,
        [job['code'], job['name'], job['description'],
         _params_schema(job['action_id']), _default_params(job)])
    return conn.execute(
        'SELECT id FROM %s WHERE code=?' % JOB_TABLE, [job['code']]).fetchone()[0], True


def _seed_trigger(conn, job_id, job):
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


def migrate(db_path, skip_backup=False):
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复备份
    path = Path(db_path)
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        print('[v562] 开始: HCM 招聘 ATS 批量作业定义')
        conn.execute('BEGIN')
        if not (_has_table(conn, JOB_TABLE) and _has_table(conn, TRIGGER_TABLE)):
            print('[v562] [SKIP] 作业表不存在，跳过播种')
            conn.commit()
            return True
        created_jobs = created_triggers = 0
        for job in JOBS:
            job_id, created = _seed_job(conn, job)
            created_jobs += 1 if created else 0
            if _seed_trigger(conn, job_id, job):
                created_triggers += 1
            print('[v562] %s %s（cron=%s, enabled=0）'
                  % ('[NEW]' if created else '[SKIP]', job['code'], job['cron']))
        conn.commit()
        print('[v562] 完成: 作业定义 %d / 触发器 %d（候选 %d 条）'
              % (created_jobs, created_triggers, len(JOBS)))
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
        print('[v562 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        if not (_has_table(conn, JOB_TABLE) and _has_table(conn, TRIGGER_TABLE)):
            print('[v562 verify] [SKIP] 作业表不存在')
            return True
        problems = []
        for job in JOBS:
            row = conn.execute(
                'SELECT id, status, default_params FROM %s WHERE code=?' % JOB_TABLE,
                [job['code']]).fetchone()
            if not row:
                problems.append('%s(缺作业定义)' % job['code'])
                continue
            job_id, status, default_params = row
            if status not in ('disabled', 'paused'):
                problems.append('%s(status=%s)' % (job['code'], status))
            try:
                action_id = json.loads(default_params or '{}').get('action_id')
            except (TypeError, ValueError):
                action_id = None
            if action_id != job['action_id']:
                problems.append('%s(action_id=%r)' % (job['code'], action_id))
            trigger = conn.execute(
                'SELECT cron_expr, enabled FROM %s WHERE job_id=? AND trigger_type=?'
                % TRIGGER_TABLE, [job_id, 'cron']).fetchone()
            if not trigger:
                problems.append('%s(缺触发器)' % job['code'])
            elif trigger[0] != job['cron'] or trigger[1] != 0:
                problems.append('%s(触发器 cron=%r enabled=%r)'
                                % (job['code'], trigger[0], trigger[1]))
        if problems:
            print('[v562 verify] FAIL: %s' % ', '.join(problems))
            return False
        return True
    finally:
        conn.close()