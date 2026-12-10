"""v490 — HCM 考勤与假勤：枚举注册（39 个 type id）

依据:
  docs/specs/spec-hcm-attendance-leave-2026-12-10.md §6.3 / §12.5 S0
  meta/schemas/{attendance_*,absence_*,overtime_*,comp_time_*,payroll_*}.yaml

范围（S0 元数据前置）:
  1. 幂等注册 39 个枚举（enum_types / enum_values）。
     其中 attendance_day_type / comp_time_ledger_status 为纯派生值，
     不落存储列、不对应任何 YAML 字段，但按 §6.3 口径仍落种子以便前端/文档解析。

不在本迁移:
  - 建表（DDL 一律由 meta/schemas/*.yaml + sync_schema --generate 落地，§6.4）
  - 业务种子（见 v491）
  - 菜单 / 权限

单一真源:
  值集与 YAML enum_values 一一对应；改枚举先改 YAML，再补新迁移。

幂等: 逐 type / 逐 value 先查后插；重复执行打印 [SKIP]。
回滚: 只删除本迁移注册的 39 个 type id 及其值。
"""
import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v490__hcm_attendance_enums'

#: 枚举注册（与 YAML enum_values 一一对应，LINT-2 口径）
ENUMS = (
    ('absence_accrual_basis', '假勤应计基础', (
        ('FIXED', '固定额度', 'FIXED'),
        ('TENURE_BAND', '工龄分档', 'TENURE_BAND'),
        ('SERVICE_DAYS', '服务天数', 'SERVICE_DAYS'),
        ('ATTENDANCE', '出勤天数', 'ATTENDANCE'),
    )),
    ('absence_accrual_frequency', '假勤应计频率', (
        ('MONTHLY', '每月', 'MONTHLY'),
        ('SEMI_MONTHLY', '每半月', 'SEMI_MONTHLY'),
        ('BIWEEKLY', '每两周', 'BIWEEKLY'),
        ('PAYROLL_PERIOD', '每个薪资周期', 'PAYROLL_PERIOD'),
        ('YEARLY', '每年', 'YEARLY'),
    )),
    ('absence_certification_status', '请假证明状态', (
        ('PENDING', '待提交', 'PENDING'),
        ('SUBMITTED', '已提交', 'SUBMITTED'),
        ('OVERDUE', '已逾期', 'OVERDUE'),
        ('WAIVED', '已豁免', 'WAIVED'),
    )),
    ('absence_day_type', '请假明细日期类型', (
        ('WORKDAY', '工作日', 'WORKDAY'),
        ('REST', '休息日', 'REST'),
        ('HOLIDAY', '法定节假日', 'HOLIDAY'),
        ('MAKEUP_WORKDAY', '调休工作日', 'MAKEUP_WORKDAY'),
    )),
    ('absence_event_type', '假勤台账事件类型', (
        ('GRANT', '授予', 'GRANT'),
        ('USE', '使用', 'USE'),
        ('ADJUST', '调整', 'ADJUST'),
        ('EXPIRE', '过期', 'EXPIRE'),
        ('ENCASH', '折现', 'ENCASH'),
        ('REVERSE', '冲销', 'REVERSE'),
    )),
    ('absence_gender_limit', '假勤性别限制', (
        ('ANY', '不限', 'ANY'),
        ('MALE', '男', 'MALE'),
        ('FEMALE', '女', 'FEMALE'),
    )),
    ('absence_payroll_effect', '假勤薪资影响', (
        ('NONE', '无影响', 'NONE'),
        ('PAY', '计薪', 'PAY'),
        ('DEDUCT', '扣薪', 'DEDUCT'),
    )),
    ('absence_proration', '假勤按比例折算方式', (
        ('NONE', '不折算', 'NONE'),
        ('BY_SERVICE_DAYS', '按服务天数折算', 'BY_SERVICE_DAYS'),
        ('BY_CALENDAR_DAYS', '按日历天数折算', 'BY_CALENDAR_DAYS'),
    )),
    ('absence_request_status', '请假申请状态', (
        ('DRAFT', '草稿', 'DRAFT'),
        ('SUBMITTED', '已提交', 'SUBMITTED'),
        ('APPROVED', '已通过', 'APPROVED'),
        ('REJECTED', '已驳回', 'REJECTED'),
        ('CANCELLED', '已取消', 'CANCELLED'),
    )),
    ('absence_source_type', '假勤台账来源类型', (
        ('ACCRUAL_JOB', '应计任务', 'ACCRUAL_JOB'),
        ('REQUEST', '请假申请', 'REQUEST'),
        ('OVERTIME', '加班', 'OVERTIME'),
        ('MANUAL', '手工调整', 'MANUAL'),
        ('MIGRATION', '迁移导入', 'MIGRATION'),
    )),
    ('absence_unit', '假勤计量单位', (
        ('DAY', '天', 'DAY'),
        ('HOUR', '小时', 'HOUR'),
    )),
    ('active_status', '启用状态', (
        ('ACTIVE', '启用', 'ACTIVE'),
        ('INACTIVE', '停用', 'INACTIVE'),
    )),
    ('attendance_day_type', '考勤日期类型（派生）', (
        ('WORKDAY', '工作日', 'WORKDAY'),
        ('REST', '休息日', 'REST'),
        ('HOLIDAY', '法定节假日', 'HOLIDAY'),
        ('MAKEUP_WORKDAY', '调休工作日', 'MAKEUP_WORKDAY'),
    )),
    ('attendance_group_scope_type', '考勤组成员范围类型', (
        ('EMPLOYEE', '员工', 'EMPLOYEE'),
        ('ORG', '组织', 'ORG'),
        ('POSITION', '岗位', 'POSITION'),
        ('TAG', '标签', 'TAG'),
    )),
    ('attendance_group_status', '考勤组状态', (
        ('DRAFT', '草稿', 'DRAFT'),
        ('ACTIVE', '启用', 'ACTIVE'),
        ('INACTIVE', '停用', 'INACTIVE'),
    )),
    ('attendance_group_type', '考勤组类型', (
        ('FIXED', '固定班制', 'FIXED'),
        ('ROSTER', '排班制', 'ROSTER'),
        ('FREE', '自由班制', 'FREE'),
        ('FIELD', '外勤', 'FIELD'),
    )),
    ('attendance_result_status', '考勤日结果状态', (
        ('NORMAL', '正常', 'NORMAL'),
        ('LATE', '迟到', 'LATE'),
        ('EARLY', '早退', 'EARLY'),
        ('ABSENT', '旷工', 'ABSENT'),
        ('MISSING_PUNCH', '缺卡', 'MISSING_PUNCH'),
        ('LEAVE', '请假', 'LEAVE'),
        ('HOLIDAY', '法定节假日', 'HOLIDAY'),
        ('REST', '休息日', 'REST'),
        ('FIELD', '外勤', 'FIELD'),
    )),
    ('comp_time_event_type', '调休台账事件类型', (
        ('EARN', '获得', 'EARN'),
        ('USE', '使用', 'USE'),
        ('EXPIRE', '过期', 'EXPIRE'),
        ('ADJUST', '调整', 'ADJUST'),
        ('REVERSE', '冲销', 'REVERSE'),
    )),
    ('comp_time_ledger_status', '调休额度状态（派生）', (
        ('ACTIVE', '有效', 'ACTIVE'),
        ('EXPIRED', '已过期', 'EXPIRED'),
        ('USED', '已用尽', 'USED'),
    )),
    ('comp_time_source_type', '调休台账来源类型', (
        ('OVERTIME', '加班', 'OVERTIME'),
        ('REQUEST', '审批申请', 'REQUEST'),
        ('JOB', '任务', 'JOB'),
        ('MANUAL', '手工', 'MANUAL'),
    )),
    ('overtime_comp_type', '加班补偿方式', (
        ('PAY', '加班费', 'PAY'),
        ('COMP_TIME', '调休', 'COMP_TIME'),
    )),
    ('overtime_record_status', '加班认定记录状态', (
        ('CONFIRMED', '已确认', 'CONFIRMED'),
        ('REVERSED', '已冲销', 'REVERSED'),
    )),
    ('overtime_request_status', '加班申请状态', (
        ('DRAFT', '草稿', 'DRAFT'),
        ('SUBMITTED', '已提交', 'SUBMITTED'),
        ('APPROVED', '已通过', 'APPROVED'),
        ('REJECTED', '已驳回', 'REJECTED'),
        ('CANCELLED', '已取消', 'CANCELLED'),
    )),
    ('overtime_source', '加班认定来源', (
        ('REQUEST', '申请认定', 'REQUEST'),
        ('AUTO', '自动认定', 'AUTO'),
    )),
    ('overtime_type', '加班类型（日期维度）', (
        ('WEEKDAY', '工作日加班', 'WEEKDAY'),
        ('REST_DAY', '休息日加班', 'REST_DAY'),
        ('HOLIDAY', '法定节假日加班', 'HOLIDAY'),
    )),
    ('payroll_input_status', '薪资输入批次状态', (
        ('DRAFT', '草稿', 'DRAFT'),
        ('READY', '就绪', 'READY'),
        ('EXPORTED', '已导出', 'EXPORTED'),
    )),
    ('payroll_item_code', '考勤薪资输入项', (
        ('ATT_WORK_MINUTES', '出勤分钟数', 'ATT_WORK_MINUTES'),
        ('ATT_OT_WEEKDAY', '工作日加班', 'ATT_OT_WEEKDAY'),
        ('ATT_OT_REST_DAY', '休息日加班', 'ATT_OT_REST_DAY'),
        ('ATT_OT_HOLIDAY', '法定节假日加班', 'ATT_OT_HOLIDAY'),
        ('ATT_NIGHT_SHIFT_ALLOWANCE', '夜班津贴', 'ATT_NIGHT_SHIFT_ALLOWANCE'),
        ('ATT_SHIFT_ALLOWANCE', '班次津贴', 'ATT_SHIFT_ALLOWANCE'),
        ('ATT_FULL_ATTENDANCE', '全勤奖', 'ATT_FULL_ATTENDANCE'),
        ('LEAVE_PAID_DAYS', '带薪假天数', 'LEAVE_PAID_DAYS'),
        ('LEAVE_UNPAID_DAYS', '无薪假天数', 'LEAVE_UNPAID_DAYS'),
        ('LATE_DEDUCTION', '迟到扣款', 'LATE_DEDUCTION'),
    )),
    ('payroll_line_unit', '考勤薪资输入计量单位', (
        ('MINUTE', '分钟', 'MINUTE'),
        ('HOUR', '小时', 'HOUR'),
        ('DAY', '天', 'DAY'),
        ('AMOUNT', '金额', 'AMOUNT'),
    )),
    ('period_status', '考勤汇总结算状态', (
        ('OPEN', '开放', 'OPEN'),
        ('CLOSED', '已关账', 'CLOSED'),
        ('EXPORTED', '已导出', 'EXPORTED'),
    )),
    ('period_type', '考勤汇总周期类型', (
        ('MONTHLY', '自然月', 'MONTHLY'),
        ('PAYROLL_PERIOD', '薪资周期', 'PAYROLL_PERIOD'),
        ('CUSTOM', '自定义', 'CUSTOM'),
    )),
    ('punch_method', '打卡方式', (
        ('GPS', 'GPS 定位', 'GPS'),
        ('WIFI', 'WIFI 打卡', 'WIFI'),
        ('BLE', '蓝牙打卡', 'BLE'),
        ('FACE', '人脸识别', 'FACE'),
        ('DEVICE', '考勤设备', 'DEVICE'),
        ('REMOTE', '远程打卡', 'REMOTE'),
        ('MANUAL', '人工补录', 'MANUAL'),
    )),
    ('punch_record_status', '打卡记录状态', (
        ('VALID', '有效', 'VALID'),
        ('INVALID', '无效', 'INVALID'),
        ('DUPLICATE', '重复', 'DUPLICATE'),
    )),
    ('punch_source', '打卡来源', (
        ('APP', '移动端', 'APP'),
        ('KIOSK', '考勤机', 'KIOSK'),
        ('DEVICE', '智能设备', 'DEVICE'),
        ('API', '接口', 'API'),
        ('MANUAL', '人工', 'MANUAL'),
    )),
    ('punch_type', '打卡类型', (
        ('IN', '上班', 'IN'),
        ('OUT', '下班', 'OUT'),
        ('UNKNOWN', '未知', 'UNKNOWN'),
    )),
    ('schedule_source', '排班来源', (
        ('PATTERN', '轮班模式', 'PATTERN'),
        ('MANUAL', '手工排班', 'MANUAL'),
        ('TEMPLATE', '模板生成', 'TEMPLATE'),
        ('IMPORT', '批量导入', 'IMPORT'),
        ('SWAP', '换班', 'SWAP'),
    )),
    ('schedule_status', '排班状态', (
        ('DRAFT', '草稿', 'DRAFT'),
        ('PUBLISHED', '已发布', 'PUBLISHED'),
        ('CANCELLED', '已取消', 'CANCELLED'),
        ('COMPLETED', '已完成', 'COMPLETED'),
    )),
    ('shift_pattern_status', '轮班模式状态', (
        ('DRAFT', '草稿', 'DRAFT'),
        ('ACTIVE', '启用', 'ACTIVE'),
        ('INACTIVE', '停用', 'INACTIVE'),
    )),
    ('work_time_cycle_type', '综合工时周期', (
        ('DAY', '日', 'DAY'),
        ('WEEK', '周', 'WEEK'),
        ('MONTH', '月', 'MONTH'),
        ('QUARTER', '季', 'QUARTER'),
        ('YEAR', '年', 'YEAR'),
    )),
    ('work_time_system_type', '工时制度类型', (
        ('STANDARD', '标准工时', 'STANDARD'),
        ('COMPREHENSIVE', '综合工时', 'COMPREHENSIVE'),
        ('NON_FIXED', '不定时工时', 'NON_FIXED'),
        ('FLEXIBLE', '弹性工时', 'FLEXIBLE'),
        ('FIELD', '外勤工时', 'FIELD'),
    )),
)

ENUM_TYPE_IDS = tuple(item[0] for item in ENUMS)


# ────────────────────────────────────────────
# 基础设施
# ────────────────────────────────────────────

def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT type FROM sqlite_master WHERE name = ?", (name,)).fetchone()
    return bool(row) and row[0] == 'table'


def _do_enums(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, 'enum_types') or not _table_exists(conn, 'enum_values'):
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


# ────────────────────────────────────────────
# migrate
# ────────────────────────────────────────────

def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v490] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        print('[v490] 开始: HCM 考勤与假勤枚举注册')
        conn.execute('BEGIN IMMEDIATE')
        _do_enums(conn)
        conn.commit()
        print('[v490] 迁移提交完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v490] 失败: %s' % exc)
        raise
    finally:
        conn.close()


# ────────────────────────────────────────────
# verify / rollback
# ────────────────────────────────────────────

def verify(db_path: Path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v490 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        ok = True
        if not (_table_exists(conn, 'enum_types') and _table_exists(conn, 'enum_values')):
            print('[v490 verify] FAIL: enum_types / enum_values 不存在')
            return False
        for enum_type_id, _, values in ENUMS:
            if not conn.execute(
                    'SELECT 1 FROM enum_types WHERE id=?', (enum_type_id,)).fetchone():
                print('[v490 verify] FAIL: 缺枚举类型 %s' % enum_type_id)
                ok = False
                continue
            count = conn.execute(
                'SELECT COUNT(*) FROM enum_values WHERE enum_type_id=?',
                (enum_type_id,)).fetchone()[0]
            if count < len(values):
                print('[v490 verify] FAIL: 枚举 %s 值不足 %s/%s'
                      % (enum_type_id, count, len(values)))
                ok = False
        if ok:
            print('[v490 verify] PASS')
        return ok
    finally:
        conn.close()


def rollback(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v490 rollback] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        conn.execute('BEGIN IMMEDIATE')
        if _table_exists(conn, 'enum_types') and _table_exists(conn, 'enum_values'):
            placeholders = ','.join('?' for _ in ENUM_TYPE_IDS)
            conn.execute('DELETE FROM enum_values WHERE enum_type_id IN (%s)'
                         % placeholders, ENUM_TYPE_IDS)
            conn.execute('DELETE FROM enum_types WHERE id IN (%s)' % placeholders,
                         ENUM_TYPE_IDS)
            print('  - DELETE %s 个枚举类型' % len(ENUM_TYPE_IDS))
        conn.commit()
        print('[v490 rollback] 回滚提交完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v490 rollback] 失败: %s' % exc)
        raise
    finally:
        conn.close()


#: 迁移协议别名（与既有迁移保持一致）
downgrade = rollback