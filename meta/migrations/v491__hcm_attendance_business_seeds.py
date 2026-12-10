"""v491 — HCM 考勤与假勤：业务种子 + 日历数据订正（S1）

依据:
  docs/specs/spec-hcm-attendance-leave-2026-12-10.md §12.5 S1
  §12.2 H5「迁移落 7 类种子」

范围（S1 配置域）:
  1. attendance_work_time_systems：STANDARD 标准工时制（480 / 2400，1.5/2.0/3.0）
  2. attendance_punch_rules：DEFAULT 默认打卡规则（GPS + WIFI）
  3. absence_types：8 类假期（年假/病假/事假/婚假/产假/育儿假/护理假/调休）
  4. absence_accrual_rules：年假工龄分档应计规则（5 / 10 / 15 天）
  5. absence_plans：与 8 类假期配套的 8 个账户计划
  6. calendars：确保存在 CN 基准日历（已有则跳过）
  7. calendar_days 数据订正：note 命中法定节假日名称的 holiday → statutory_holiday
     （既有库若无法定节假日例外日，本条为空操作）

不在本迁移:
  - 建表（DDL 由 meta/schemas/*.yaml + sync_schema --execute 落地，§6.4）
  - 枚举注册（见 v490）
  - 菜单 / 权限 / ui_view_config
  - attendance_group / 成员 / 排班（依赖真实组织与员工，不落虚构种子）

幂等: 一律按业务键「存在即跳过」。
回滚: 只删除本迁移写入的种子行（按 code / 名称），日历订正不可逆（保留）。
"""
import json
import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v491__hcm_attendance_business_seeds'

TENANT_ID = 1

WORK_TIME_SYSTEM_CODE = 'STANDARD'
PUNCH_RULE_CODE = 'DEFAULT'
CALENDAR_CODE = 'CAL-CN-STD'

OT_RATES = {'WEEKDAY': 1.5, 'REST_DAY': 2.0, 'HOLIDAY': 3.0}

PUNCH_METHODS = ['GPS', 'WIFI']

ACCRUAL_RULE_NAME = '年假工龄分档（5/10/15 天）'
ANNUAL_TENURE_BANDS = [
    {'min_years': 0, 'amount': 5},
    {'min_years': 10, 'amount': 10},
    {'min_years': 20, 'amount': 15},
]

#: 8 类假期：(code, name, unit, is_paid, cert_required, cert_due_days,
#:            max_days_per_request, payroll_effect, gender_limit)
ABSENCE_TYPES = (
    ('ANNUAL', '年假', 'DAY', 1, 0, 0, None, 'PAY', 'ANY'),
    ('SICK', '病假', 'DAY', 1, 1, 3, None, 'PAY', 'ANY'),
    ('PERSONAL', '事假', 'DAY', 0, 0, 0, None, 'DEDUCT', 'ANY'),
    ('MARRIAGE', '婚假', 'DAY', 1, 1, 30, 10, 'PAY', 'ANY'),
    ('MATERNITY', '产假', 'DAY', 1, 1, 30, 158, 'PAY', 'FEMALE'),
    ('PARENTAL', '育儿假', 'DAY', 1, 1, 30, 10, 'PAY', 'ANY'),
    ('NURSING', '护理假', 'DAY', 1, 1, 30, 20, 'PAY', 'ANY'),
    ('COMP_TIME', '调休', 'DAY', 1, 0, 0, None, 'PAY', 'ANY'),
)

#: 8 个配套计划：(code, name, type_code, ceiling, carryover_limit,
#:                carryover_expire_month, negative_limit, use_annual_accrual)
ABSENCE_PLANS = (
    ('PLAN-ANNUAL', '年假计划', 'ANNUAL', 15, 5, 3, 0, True),
    ('PLAN-SICK', '病假计划', 'SICK', None, None, None, 0, False),
    ('PLAN-PERSONAL', '事假计划', 'PERSONAL', None, None, None, 0, False),
    ('PLAN-MARRIAGE', '婚假计划', 'MARRIAGE', None, None, None, 0, False),
    ('PLAN-MATERNITY', '产假计划', 'MATERNITY', None, None, None, 0, False),
    ('PLAN-PARENTAL', '育儿假计划', 'PARENTAL', None, None, None, 0, False),
    ('PLAN-NURSING', '护理假计划', 'NURSING', None, None, None, 0, False),
    ('PLAN-COMP_TIME', '调休计划', 'COMP_TIME', None, None, None, 0, False),
)

#: 法定节假日名称关键词（用于把既有 holiday 例外日订正为 statutory_holiday）
STATUTORY_HOLIDAY_KEYWORDS = (
    '法定', '元旦', '春节', '清明', '劳动节', '端午', '中秋', '国庆',
)

#: 排除关键词：企业停产 / 停工 / 调休上班 等非「法定节假日」语义
NON_STATUTORY_KEYWORDS = ('停产', '停工', '调休', '加班')


# ────────────────────────────────────────────
# 基础设施
# ────────────────────────────────────────────

def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT type FROM sqlite_master WHERE name = ?", (name,)).fetchone()
    return bool(row) and row[0] == 'table'


def _columns(conn: sqlite3.Connection, table: str) -> set:
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}


def _insert(conn: sqlite3.Connection, table: str, values: dict) -> int:
    cols = ', '.join(values)
    marks = ', '.join('?' for _ in values)
    cur = conn.execute(
        'INSERT INTO %s (%s) VALUES (%s)' % (table, cols, marks),
        tuple(values.values()))
    return cur.lastrowid


# ────────────────────────────────────────────
# 种子
# ────────────────────────────────────────────

def _do_work_time_system(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, 'attendance_work_time_systems'):
        print('  - [SKIP] attendance_work_time_systems 不存在')
        return
    row = conn.execute(
        'SELECT id FROM attendance_work_time_systems WHERE tenant_id=? AND code=?',
        (TENANT_ID, WORK_TIME_SYSTEM_CODE)).fetchone()
    if row:
        print('  - [SKIP] work_time_system %s' % WORK_TIME_SYSTEM_CODE)
        return
    _insert(conn, 'attendance_work_time_systems', {
        'code': WORK_TIME_SYSTEM_CODE,
        'name': '标准工时制',
        'system_type': 'STANDARD',
        'cycle_type': 'DAY',
        'day_start_time': '00:00',
        'standard_daily_minutes': 480,
        'standard_weekly_minutes': 2400,
        'ot_daily_threshold_minutes': 480,
        'ot_weekly_threshold_minutes': 2400,
        'ot_rates': json.dumps(OT_RATES, ensure_ascii=False),
        'ot_cap_minutes_per_day': 0,
        'ot_cap_minutes_per_week': 0,
        'ot_cap_minutes_per_month': 2160,
        'ot_cap_minutes_per_quarter': 0,
        'tenant_id': TENANT_ID,
        'created_at': None,
        'updated_at': None,
    })
    print('  + INSERT work_time_system %s' % WORK_TIME_SYSTEM_CODE)


def _do_punch_rule(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, 'attendance_punch_rules'):
        print('  - [SKIP] attendance_punch_rules 不存在')
        return
    row = conn.execute(
        'SELECT id FROM attendance_punch_rules WHERE tenant_id=? AND code=?',
        (TENANT_ID, PUNCH_RULE_CODE)).fetchone()
    if row:
        print('  - [SKIP] punch_rule %s' % PUNCH_RULE_CODE)
        return
    _insert(conn, 'attendance_punch_rules', {
        'code': PUNCH_RULE_CODE,
        'name': '默认打卡规则',
        'methods': json.dumps(PUNCH_METHODS),
        'gps_radius_m': 100,
        'allow_before_minutes': 60,
        'allow_after_minutes': 60,
        'is_face_required': 0,
        'is_face_consent_required': 1,
        'rounding_mark_minutes': 0,
        'rounding_break_minutes': 0,
        'is_round_to_schedule': 0,
        'late_grace_minutes': 0,
        'early_grace_minutes': 0,
        'makeup_max_days_after': 3,
        'makeup_max_times_per_month': 3,
        'makeup_max_minutes': 0,
        'makeup_escalate_after': 0,
        'status': 'ACTIVE',
        'tenant_id': TENANT_ID,
        'created_at': None,
        'updated_at': None,
    })
    print('  + INSERT punch_rule %s' % PUNCH_RULE_CODE)


def _do_absence_types(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, 'absence_types'):
        print('  - [SKIP] absence_types 不存在')
        return
    for (code, name, unit, is_paid, cert_req, cert_due, max_days,
         effect, gender) in ABSENCE_TYPES:
        row = conn.execute(
            'SELECT id FROM absence_types WHERE tenant_id=? AND code=?',
            (TENANT_ID, code)).fetchone()
        if row:
            print('  - [SKIP] absence_type %s' % code)
            continue
        _insert(conn, 'absence_types', {
            'code': code,
            'name': name,
            'unit': unit,
            'is_paid': is_paid,
            'is_certification_required': cert_req,
            'certification_due_days': cert_due,
            'max_days_per_request': max_days,
            'min_unit': 0.5 if unit == 'DAY' else 1,
            'payroll_effect': effect,
            'gender_limit': gender,
            'status': 'ACTIVE',
            'tenant_id': TENANT_ID,
            'created_at': None,
            'updated_at': None,
        })
        print('  + INSERT absence_type %s' % code)


def _do_accrual_rule(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, 'absence_accrual_rules'):
        print('  - [SKIP] absence_accrual_rules 不存在')
        return
    row = conn.execute(
        'SELECT id FROM absence_accrual_rules WHERE tenant_id=? AND name=?',
        (TENANT_ID, ACCRUAL_RULE_NAME)).fetchone()
    if row:
        print('  - [SKIP] accrual_rule %s' % ACCRUAL_RULE_NAME)
        return
    _insert(conn, 'absence_accrual_rules', {
        'name': ACCRUAL_RULE_NAME,
        'frequency': 'YEARLY',
        'amount': 0,
        'basis': 'TENURE_BAND',
        'tenure_bands': json.dumps(ANNUAL_TENURE_BANDS, ensure_ascii=False),
        'proration': 'BY_SERVICE_DAYS',
        'max_per_year': 15,
        'tenant_id': TENANT_ID,
        'created_at': None,
        'updated_at': None,
    })
    print('  + INSERT accrual_rule %s' % ACCRUAL_RULE_NAME)


def _do_absence_plans(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, 'absence_plans'):
        print('  - [SKIP] absence_plans 不存在')
        return
    accrual = conn.execute(
        'SELECT id FROM absence_accrual_rules WHERE tenant_id=? AND name=?',
        (TENANT_ID, ACCRUAL_RULE_NAME)).fetchone()
    accrual_id = accrual[0] if accrual else None
    for (code, name, type_code, ceiling, carryover, expire_month,
         negative, use_annual) in ABSENCE_PLANS:
        row = conn.execute(
            'SELECT id FROM absence_plans WHERE tenant_id=? AND code=?',
            (TENANT_ID, code)).fetchone()
        if row:
            print('  - [SKIP] absence_plan %s' % code)
            continue
        type_row = conn.execute(
            'SELECT id FROM absence_types WHERE tenant_id=? AND code=?',
            (TENANT_ID, type_code)).fetchone()
        if not type_row:
            print('  - [SKIP] absence_plan %s（缺 absence_type %s）'
                  % (code, type_code))
            continue
        _insert(conn, 'absence_plans', {
            'code': code,
            'name': name,
            'absence_type_id': type_row[0],
            'accrual_rule_id': accrual_id if use_annual else None,
            'ceiling': ceiling,
            'carryover_limit': carryover,
            'carryover_expire_month': expire_month,
            'negative_limit': negative,
            'tenant_id': TENANT_ID,
            'created_at': None,
            'updated_at': None,
        })
        print('  + INSERT absence_plan %s' % code)


def _do_calendar(conn: sqlite3.Connection) -> None:
    """确保存在 CN 基准日历（已有任一 CN 日历时跳过）。"""
    if not _table_exists(conn, 'calendars'):
        print('  - [SKIP] calendars 不存在')
        return
    row = conn.execute(
        'SELECT id FROM calendars WHERE country_id=1 LIMIT 1').fetchone()
    if row:
        print('  - [SKIP] CN 日历已存在 id=%s' % row[0])
        return
    if 'day_mask_mon' not in _columns(conn, 'calendars'):
        print('  - [SKIP] calendars 缺 day_mask 列')
        return
    _insert(conn, 'calendars', {
        'code': CALENDAR_CODE,
        'name': '中国标准日历',
        'country_id': 1,
        'day_mask_mon': 1,
        'day_mask_tue': 1,
        'day_mask_wed': 1,
        'day_mask_thu': 1,
        'day_mask_fri': 1,
        'day_mask_sat': 0,
        'day_mask_sun': 0,
        'status': 'active',
    })
    print('  + INSERT calendar %s' % CALENDAR_CODE)


def _do_calendar_day_correction(conn: sqlite3.Connection) -> None:
    """把 note 命中法定节假日名称的 holiday 例外日订正为 statutory_holiday。"""
    if not _table_exists(conn, 'calendar_days'):
        print('  - [SKIP] calendar_days 不存在')
        return
    cols = _columns(conn, 'calendar_days')
    if 'ot_rate' not in cols:
        print('  - [WARN] calendar_days 缺 ot_rate 列，跳过订正')
        return
    like = ' OR '.join("note LIKE ?" for _ in STATUTORY_HOLIDAY_KEYWORDS)
    params = ['%%%s%%' % kw for kw in STATUTORY_HOLIDAY_KEYWORDS]
    exclude = ' OR '.join("note LIKE ?" for _ in NON_STATUTORY_KEYWORDS)
    params.extend(['%%%s%%' % kw for kw in NON_STATUTORY_KEYWORDS])
    cur = conn.execute(
        "UPDATE calendar_days SET day_type='statutory_holiday' "
        "WHERE day_type='holiday' AND note IS NOT NULL AND (%s) "
        "AND NOT (%s)" % (like, exclude),
        params)
    print('  ~ 日历订正 holiday→statutory_holiday: %d 行' % cur.rowcount)


# ────────────────────────────────────────────
# migrate / verify / rollback
# ────────────────────────────────────────────

def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v491] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        print('[v491] 开始: HCM 考勤与假勤业务种子')
        conn.execute('BEGIN IMMEDIATE')
        _do_work_time_system(conn)
        _do_punch_rule(conn)
        _do_absence_types(conn)
        _do_accrual_rule(conn)
        _do_absence_plans(conn)
        _do_calendar(conn)
        _do_calendar_day_correction(conn)
        conn.commit()
        print('[v491] 迁移提交完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v491] 失败: %s' % exc)
        raise
    finally:
        conn.close()


def verify(db_path: Path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v491 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        ok = True
        checks = (
            ('attendance_work_time_systems', 'code', WORK_TIME_SYSTEM_CODE),
            ('attendance_punch_rules', 'code', PUNCH_RULE_CODE),
        )
        for table, col, value in checks:
            if not _table_exists(conn, table):
                print('[v491 verify] FAIL: 缺表 %s' % table)
                ok = False
                continue
            if not conn.execute(
                    'SELECT 1 FROM %s WHERE tenant_id=? AND %s=?' % (table, col),
                    (TENANT_ID, value)).fetchone():
                print('[v491 verify] FAIL: %s 缺 %s' % (table, value))
                ok = False
        for code in [item[0] for item in ABSENCE_TYPES]:
            if not conn.execute(
                    'SELECT 1 FROM absence_types WHERE tenant_id=? AND code=?',
                    (TENANT_ID, code)).fetchone():
                print('[v491 verify] FAIL: absence_type 缺 %s' % code)
                ok = False
        for code in [item[0] for item in ABSENCE_PLANS]:
            if not conn.execute(
                    'SELECT 1 FROM absence_plans WHERE tenant_id=? AND code=?',
                    (TENANT_ID, code)).fetchone():
                print('[v491 verify] FAIL: absence_plan 缺 %s' % code)
                ok = False
        if ok:
            print('[v491 verify] PASS')
        return ok
    finally:
        conn.close()


def rollback(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v491 rollback] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        conn.execute('BEGIN IMMEDIATE')
        if _table_exists(conn, 'absence_plans'):
            conn.executemany(
                'DELETE FROM absence_plans WHERE tenant_id=? AND code=?',
                [(TENANT_ID, item[0]) for item in ABSENCE_PLANS])
        if _table_exists(conn, 'absence_accrual_rules'):
            conn.execute(
                'DELETE FROM absence_accrual_rules WHERE tenant_id=? AND name=?',
                (TENANT_ID, ACCRUAL_RULE_NAME))
        if _table_exists(conn, 'absence_types'):
            conn.executemany(
                'DELETE FROM absence_types WHERE tenant_id=? AND code=?',
                [(TENANT_ID, item[0]) for item in ABSENCE_TYPES])
        if _table_exists(conn, 'attendance_punch_rules'):
            conn.execute(
                'DELETE FROM attendance_punch_rules WHERE tenant_id=? AND code=?',
                (TENANT_ID, PUNCH_RULE_CODE))
        if _table_exists(conn, 'attendance_work_time_systems'):
            conn.execute(
                'DELETE FROM attendance_work_time_systems WHERE tenant_id=? AND code=?',
                (TENANT_ID, WORK_TIME_SYSTEM_CODE))
        conn.commit()
        print('[v491 rollback] 回滚提交完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v491 rollback] 失败: %s' % exc)
        raise
    finally:
        conn.close()


downgrade = rollback