# -*- coding: utf-8 -*-
"""v517 —— HCM 排班收尾：换班/开放班次枚举 + 工时约束补列 + 结转/关账作业。

依据:
  docs/specs/spec-hcm-attendance-leave-2026-12-10.md §2.3 L216 / §4.2 L456
  docs/specs/spec-hcm-attendance-leave-2026-12-10.md §6.5（工时制度）/ §7（作业）

范围:
  1. attendance_work_time_systems 补两列（同步 yaml，历史库需 ALTER）:
       min_rest_minutes    默认 660（11 小时）
       max_weekly_minutes  默认 0（不限制）
  2. 枚举字典（attendance_shift_swap.yaml 引用）:
       attendance_shift_swap_type   SWAP / OPEN
       attendance_shift_swap_status DRAFT / PENDING_PEER / PENDING_APPROVAL /
                                    APPLIED / REJECTED / CANCELLED
  3. 动作权限码（派生只覆盖 CRUD 四码，动作码需显式播种）:
       attendance_shift_swap:submit / confirm_peer / approve / reject / cancel
  4. 作业定义（默认 paused，不改现网调度）:
       hcm_absence_carryover_all      → absence_plan.carryover_all（每年 1 月 1 日 03:00）
       hcm_attendance_close_period_all → attendance_period_summary.close_all（每月 1 日 04:00）

不在本迁移:
  · attendance_shift_swaps 建表（DDL 由 meta/schemas/attendance_shift_swap.yaml +
    sync_schema --generate 落地；本迁移只补历史库的列与字典）
  · 菜单 / BO 注册（随 schema 同步、灰菜单修复脚本落地）

幂等: 列按 PRAGMA 判重、枚举/权限/作业按业务键判重，重复执行打印 [SKIP]。
回滚: 删除本迁移新增的枚举值、权限码、作业（列不回删，SQLite 无 DROP COLUMN 约定）。
"""
import json
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v517__hcm_schedule_swap_and_jobs'

WORK_TIME_TABLE = 'attendance_work_time_systems'
SWAP_TABLE = 'attendance_shift_swaps'
JOB_TABLE = 'job_definitions'
TRIGGER_TABLE = 'job_triggers'

# (列名, 列定义)
NEW_COLUMNS = (
    ('min_rest_minutes', 'INTEGER NOT NULL DEFAULT 660'),
    ('max_weekly_minutes', 'INTEGER NOT NULL DEFAULT 0'),
)

ENUMS = (
    ('attendance_shift_swap_type', '换班单据类型', (
        ('SWAP', '换班', 'SWAP'),
        ('OPEN', '开放班次', 'OPEN'),
    )),
    ('attendance_shift_swap_status', '换班申请状态', (
        ('DRAFT', '草稿', 'DRAFT'),
        ('PENDING_PEER', '待对方确认', 'PENDING_PEER'),
        ('PENDING_APPROVAL', '待审批', 'PENDING_APPROVAL'),
        ('APPLIED', '已生效', 'APPLIED'),
        ('REJECTED', '已驳回', 'REJECTED'),
        ('CANCELLED', '已取消', 'CANCELLED'),
    )),
)

PERMISSION_SEED = (
    ('attendance_shift_swap:submit', '换班申请提交'),
    ('attendance_shift_swap:confirm_peer', '换班申请对方确认'),
    ('attendance_shift_swap:approve', '换班申请审批通过'),
    ('attendance_shift_swap:reject', '换班申请驳回'),
    ('attendance_shift_swap:cancel', '换班申请取消'),
)

JOBS = (
    {
        'code': 'hcm_absence_carryover_all',
        'name': '假期额度年度结转（全量）',
        'description': '对全部假期方案执行上一年余额到期 + 限额重新授予；默认禁用，由运维启用',
        'action_id': 'absence_plan.carryover_all',
        'permission': 'absence_plan:carryover',
        'cron': '0 3 1 1 *',
    },
    {
        'code': 'hcm_attendance_close_period_all',
        'name': '考勤周期批量关账',
        'description': '对未关账的周期汇总行逐条关账；默认禁用，由运维启用',
        'action_id': 'attendance_period_summary.close_all',
        'permission': 'attendance_period_summary:close',
        'cron': '0 4 1 * *',
    },
)


def _has_table(conn, name):
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", [name]).fetchone())


def _columns(conn, table):
    if not _has_table(conn, table):
        return set()
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}


def _do_columns(conn):
    if not _has_table(conn, WORK_TIME_TABLE):
        print('  - [SKIP] %s 不存在' % WORK_TIME_TABLE)
        return 0
    existing = _columns(conn, WORK_TIME_TABLE)
    created = 0
    for column, ddl in NEW_COLUMNS:
        if column in existing:
            print('  - [SKIP] 列 %s.%s' % (WORK_TIME_TABLE, column))
            continue
        conn.execute('ALTER TABLE %s ADD COLUMN %s %s' % (WORK_TIME_TABLE, column, ddl))
        print('  + ALTER %s ADD COLUMN %s' % (WORK_TIME_TABLE, column))
        created += 1
    return created


def _do_enums(conn):
    if not (_has_table(conn, 'enum_types') and _has_table(conn, 'enum_values')):
        print('  - [SKIP] enum_types / enum_values 不存在')
        return
    for enum_type_id, enum_type_name, values in ENUMS:
        if not conn.execute(
                'SELECT 1 FROM enum_types WHERE id=?', (enum_type_id,)).fetchone():
            conn.execute(
                'INSERT INTO enum_types (id, name, category, mutability, '
                'dimension_schema, description, created_at) '
                "VALUES (?, ?, 'business', 'extensible', NULL, ?, datetime('now'))",
                (enum_type_id, enum_type_name, enum_type_name))
            print('  + INSERT enum_type %s' % enum_type_id)
        else:
            print('  - [SKIP] enum_type %s' % enum_type_id)
        for sort_order, (code, name, name_en) in enumerate(values, start=1):
            if conn.execute(
                    'SELECT 1 FROM enum_values WHERE enum_type_id=? AND code=?',
                    (enum_type_id, code)).fetchone():
                continue
            conn.execute(
                'INSERT INTO enum_values (enum_type_id, code, name, name_en, '
                "sort_order, is_active, is_system, created_at) "
                "VALUES (?, ?, ?, ?, ?, 1, 0, datetime('now'))",
                (enum_type_id, code, name, name_en, sort_order))
            print('    + INSERT enum_value %s.%s' % (enum_type_id, code))


def _do_permissions(conn):
    table = 'permissions'
    if not _has_table(conn, table):
        print('  - [SKIP] permissions 不存在')
        return
    columns = _columns(conn, table)
    insert_cols = [c for c in ('code', 'name', 'resource_type', 'action') if c in columns]
    for code, name in PERMISSION_SEED:
        if conn.execute('SELECT 1 FROM %s WHERE code=? LIMIT 1' % table, [code]).fetchone():
            print('  - [SKIP] 权限码 %s' % code)
            continue
        values = {'code': code, 'name': name,
                  'resource_type': code.split(':', 1)[0],
                  'action': code.split(':', 1)[1]}
        conn.execute(
            'INSERT INTO %s (%s) VALUES (%s)'
            % (table, ', '.join(insert_cols), ', '.join('?' for _ in insert_cols)),
            [values[c] for c in insert_cols])
        print('  + INSERT 权限码 %s' % code)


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
    row = conn.execute(
        'SELECT id FROM %s WHERE code=?' % JOB_TABLE, [job['code']]).fetchone()
    if row:
        print('  - [SKIP] 作业 %s' % job['code'])
        return row[0]
    # status='paused' 为 v514 归一后的「不可执行」规范值
    conn.execute(
        'INSERT INTO %s (code, name, description, executor_type, handler, '
        'params_schema, default_params, timeout_seconds, max_attempts, '
        'backoff_seconds, record_mode, status, created_at, updated_at) '
        "VALUES (?, ?, ?, 'python', 'bo_action', ?, ?, 300, 2, 60, "
        "'all', 'paused', datetime('now'), datetime('now'))" % JOB_TABLE,
        [job['code'], job['name'], job['description'],
         _params_schema(job['action_id']), _default_params(job)])
    print('  + INSERT 作业 %s（cron=%s, paused）' % (job['code'], job['cron']))
    return conn.execute(
        'SELECT id FROM %s WHERE code=?' % JOB_TABLE, [job['code']]).fetchone()[0]


def _seed_trigger(conn, job_id, job):
    if conn.execute(
            'SELECT 1 FROM %s WHERE job_id=? AND trigger_type=?' % TRIGGER_TABLE,
            [job_id, 'cron']).fetchone():
        print('  - [SKIP] 触发器 job_id=%s' % job_id)
        return
    conn.execute(
        'INSERT INTO %s (job_id, trigger_type, cron_expr, enabled, '
        'next_run_at, created_at) '
        "VALUES (?, 'cron', ?, 0, NULL, datetime('now'))" % TRIGGER_TABLE,
        [job_id, job['cron']])
    print('    + INSERT 触发器 job_id=%s cron=%s enabled=0' % (job_id, job['cron']))


def _do_jobs(conn):
    if not (_has_table(conn, JOB_TABLE) and _has_table(conn, TRIGGER_TABLE)):
        print('  - [SKIP] 作业表不存在')
        return
    for job in JOBS:
        job_id = _seed_job(conn, job)
        _seed_trigger(conn, job_id, job)


def migrate(db_path, skip_backup=False):
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复备份
    path = Path(db_path)
    if not path.exists():
        print('[v517] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v517] 开始: 换班枚举 + 工时约束列 + 结转/关账作业')
        conn.execute('BEGIN IMMEDIATE')
        _do_columns(conn)
        _do_enums(conn)
        _do_permissions(conn)
        _do_jobs(conn)
        conn.commit()
        print('[v517] 迁移提交完成')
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
        print('[v517 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        problems = []

        if _has_table(conn, WORK_TIME_TABLE):
            cols = _columns(conn, WORK_TIME_TABLE)
            for column, _ddl in NEW_COLUMNS:
                if column not in cols:
                    problems.append('缺列 %s.%s' % (WORK_TIME_TABLE, column))
        else:
            print('[v517 verify] [SKIP] %s 不存在' % WORK_TIME_TABLE)

        if _has_table(conn, 'enum_types') and _has_table(conn, 'enum_values'):
            for enum_type_id, _, values in ENUMS:
                if not conn.execute(
                        'SELECT 1 FROM enum_types WHERE id=?', (enum_type_id,)).fetchone():
                    problems.append('缺枚举类型 %s' % enum_type_id)
                    continue
                codes = {row[0] for row in conn.execute(
                    'SELECT code FROM enum_values WHERE enum_type_id=?', (enum_type_id,))}
                missing = [code for code, _, _ in values if code not in codes]
                if missing:
                    problems.append('%s 缺值 %s' % (enum_type_id, ', '.join(missing)))
        else:
            print('[v517 verify] [SKIP] 枚举表不存在')

        if _has_table(conn, 'permissions'):
            existing = {row[0] for row in conn.execute('SELECT code FROM permissions')}
            missing = [code for code, _ in PERMISSION_SEED if code not in existing]
            if missing:
                problems.append('缺权限码 %s' % ', '.join(missing))
        else:
            print('[v517 verify] [SKIP] permissions 不存在')

        if _has_table(conn, JOB_TABLE) and _has_table(conn, TRIGGER_TABLE):
            for job in JOBS:
                row = conn.execute(
                    'SELECT id, status, default_params FROM %s WHERE code=?' % JOB_TABLE,
                    [job['code']]).fetchone()
                if not row:
                    problems.append('%s(缺作业定义)' % job['code'])
                    continue
                job_id, status, default_params = row
                if status not in ('paused', 'disabled'):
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
        else:
            print('[v517 verify] [SKIP] 作业表不存在')

        if problems:
            print('[v517 verify] FAIL: %s' % ', '.join(problems))
            return False
        print('[v517 verify] PASS')
        return True
    finally:
        conn.close()


def rollback(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v517 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        conn.execute('BEGIN IMMEDIATE')
        if _has_table(conn, 'enum_values') and _has_table(conn, 'enum_types'):
            type_ids = tuple(item[0] for item in ENUMS)
            conn.execute(
                'DELETE FROM enum_values WHERE enum_type_id IN (%s)'
                % ','.join('?' for _ in type_ids), type_ids)
            conn.execute(
                'DELETE FROM enum_types WHERE id IN (%s)'
                % ','.join('?' for _ in type_ids), type_ids)
        if _has_table(conn, 'permissions'):
            conn.execute(
                'DELETE FROM permissions WHERE code IN (%s)'
                % ','.join('?' for _ in PERMISSION_SEED),
                [code for code, _ in PERMISSION_SEED])
        if _has_table(conn, JOB_TABLE):
            codes = [job['code'] for job in JOBS]
            marks = ','.join('?' for _ in codes)
            if _has_table(conn, TRIGGER_TABLE):
                conn.execute(
                    'DELETE FROM %s WHERE job_id IN '
                    '(SELECT id FROM %s WHERE code IN (%s))' % (TRIGGER_TABLE, JOB_TABLE, marks),
                    codes)
            conn.execute('DELETE FROM %s WHERE code IN (%s)' % (JOB_TABLE, marks), codes)
        conn.commit()
        print('[v517 rollback] 回滚提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


downgrade = rollback