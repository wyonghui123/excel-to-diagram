# -*- coding: utf-8 -*-
"""v501 —— HCM 人事管理 / 考勤与假勤 菜单结构（顶层分组 + 入口）。

背景:
  HCM core 与考勤的 BO 全部声明 ui_view_config.skip_auto_menu: true，
  MenuAutoGenerator 不建菜单；meta/scripts/init_menu_permissions.py 也从未声明
  过 attendance/absence/overtime。与此同时 meta/core/menu_layering.py 的
  _BO_RULES 没有 HCM 规则，新菜单会被归到 DEFAULT_GROUP='platform-integration'
  （平台与集成），employee 则被归到 finance-resource-master。

配套改动（同版本发布，缺一不可）:
  · meta/core/menu_layering.py：GROUPS 增 hr-core / time-attendance，
    _BO_RULES 增 HCM 两条前缀规则，_MENU_OVERRIDES 增 hr-self-service
  · meta/scripts/init_menu_permissions.py：MIGRATION_OWNED_MENUS 登记本迁移
    的菜单编码，否则步骤 7.5/7.6 会把 auto_generated=0 的菜单当 stale 删除

范围:
  · 8 个人事入口（object_list）+ 1 个自助门户入口（custom_page）
  · 19 个考勤/假勤入口（object_list）
  · 5 个"有自动菜单但无 ui_view_config"的 BO 置 is_active=0
    （external_worker / external_worker_invoice / qualification_def /
     qualification_holding / person_skill）；UI 三态补齐后再上架，
    它们此前的自动菜单落在「平台与集成」，属错误归位

不做:
  · 不接管 employee-list（既有 SYSTEM_MENUS 声明，分层规则自动改挂 hr-core）
  · 不搬 division / skill / shift / calendar / resource（仍在财务与资源主数据）

幂等: 菜单与菜单权限按 menu_code 先查后更/插；权限码 INSERT OR IGNORE。
"""
import json
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v501__hcm_menu_structure'

MENUS_TABLE = 'menus'
MENU_PERMISSIONS_TABLE = 'menu_permissions'
PERMISSIONS_TABLE = 'permissions'

#: 顶层分组（与 meta/core/menu_layering.GROUPS 同版本，ensure_groups 建行）
GROUP_CODES = ('hr-core', 'time-attendance')

#: 人事管理入口：(menu_code, 名称, BO, 路径, 图标, 排序, 说明)
HR_CORE_MENUS = (
    ('hr-position-list', '岗位', 'position', '/hr-core/positions', 'User', 20,
     '岗位主数据（所属职族/职级、编制与任职要求）'),
    ('hr-job-family-list', '职族', 'job_family', '/hr-core/job-families', 'List', 30,
     '职族主数据（职业发展通道）'),
    ('hr-job-grade-list', '职级', 'job_grade', '/hr-core/job-grades', 'List', 40,
     '职级主数据（职级序列与薪酬带宽）'),
    ('hr-background-check-list', '背景调查', 'background_check',
     '/hr-core/background-checks', 'Search', 50,
     '入职背景调查记录（合规台账）'),
    ('hr-health-exam-list', '职业健康检查', 'occupational_health_exam',
     '/hr-core/health-exams', 'Document', 60,
     '职业健康检查记录（危害因素、结论与复查）'),
    ('hr-journey-task-list', '入离职任务', 'journey_task',
     '/hr-core/journey-tasks', 'Grid', 70,
     '入职/离职旅程任务（待办与完成情况）'),
    ('hr-probation-list', '试用期', 'probation', '/hr-core/probations', 'Timer', 80,
     '试用期跟踪（到期评估与转正）'),
)

#: 考勤与假勤入口：(menu_code, 名称, BO, 路径, 图标, 排序, 说明)
TIME_ATTENDANCE_MENUS = (
    ('att-work-time-system-list', '工时制度', 'attendance_work_time_system',
     '/time-attendance/work-time-systems', 'Setting', 10,
     '工时制度（标准/综合/不定时）'),
    ('att-group-list', '考勤组', 'attendance_group',
     '/time-attendance/groups', 'Grid', 20,
     '考勤组（适用范围、打卡规则与班次绑定）'),
    ('att-shift-pattern-list', '班次模板', 'attendance_shift_pattern',
     '/time-attendance/shift-patterns', 'Timer', 30,
     '班次模板（上下班时刻、休息与弹性）'),
    ('att-punch-rule-list', '考勤规则', 'attendance_punch_rule',
     '/time-attendance/punch-rules', 'Document', 40,
     '打卡规则（补签限额、异常判定阈值）'),
    ('att-absence-type-list', '假别', 'absence_type',
     '/time-attendance/absence-types', 'List', 50,
     '假别主数据（年假/病假/事假等计假口径）'),
    ('att-absence-accrual-rule-list', '假期额度规则', 'absence_accrual_rule',
     '/time-attendance/absence-accrual-rules', 'DataAnalysis', 60,
     '假期额度发放与结转规则'),
    ('att-absence-plan-list', '假期方案', 'absence_plan',
     '/time-attendance/absence-plans', 'List', 70,
     '假期方案（假别组合与适用员工范围）'),
    ('att-schedule-list', '排班', 'attendance_schedule',
     '/time-attendance/schedules', 'Grid', 80,
     '排班表（员工 × 日期的班次安排）'),
    ('att-punch-record-list', '打卡记录', 'attendance_punch_record',
     '/time-attendance/punch-records', 'Timer', 90,
     '原始打卡流水（含补签落库的人工打卡）'),
    ('att-daily-result-list', '日考勤结果', 'attendance_daily_result',
     '/time-attendance/daily-results', 'DataAnalysis', 100,
     '日结果（出勤/迟到/早退/缺卡，申诉通过后重算）'),
    ('att-period-summary-list', '考勤期间汇总', 'attendance_period_summary',
     '/time-attendance/period-summaries', 'Document', 110,
     '期间汇总（月度出勤统计与关账状态）'),
    ('att-payroll-input-list', '薪资导入', 'attendance_payroll_input',
     '/time-attendance/payroll-inputs', 'Document', 120,
     '薪资导入批次（考勤结果转薪资输入）'),
    ('att-makeup-request-list', '补签申请', 'attendance_makeup_request',
     '/time-attendance/makeup-requests', 'Edit', 130,
     '缺卡补签单据（审批通过落人工打卡并重算日结果）'),
    ('att-exception-appeal-list', '异常申诉', 'attendance_exception_appeal',
     '/time-attendance/exception-appeals', 'Edit', 140,
     '考勤异常申诉（通过后免计迟到/早退分钟）'),
    ('att-absence-request-list', '请假申请', 'absence_request',
     '/time-attendance/absence-requests', 'Edit', 150,
     '请假申请单据（按假别扣减额度）'),
    ('att-overtime-request-list', '加班申请', 'overtime_request',
     '/time-attendance/overtime-requests', 'Edit', 160,
     '加班申请单据（审批通过生成加班记录）'),
    ('att-absence-ledger-list', '假期台账', 'absence_ledger',
     '/time-attendance/absence-ledger', 'List', 170,
     '假期额度台账（发放/使用/结转/失效）'),
    ('att-comp-time-ledger-list', '调休台账', 'comp_time_ledger',
     '/time-attendance/comp-time-ledger', 'List', 180,
     '调休额度台账（加班转调休、调休消耗）'),
    ('att-overtime-record-list', '加班记录', 'overtime_record',
     '/time-attendance/overtime-records', 'List', 190,
     '加班事实记录（审批通过后的加班时长）'),
)

#: 员工自助门户（前端静态路由 /self-service/*，dynamicRoutes 不重复注册）
SELF_SERVICE_MENU = {
    'menu_code': 'hr-self-service',
    'menu_name': '员工自助',
    'menu_path': '/self-service/profile',
    'icon': 'User',
    'color': '',
    'sort_order': 90,
    'page_type': 'custom_page',
    'primary_object_type': '',
    'parent_menu': 'hr-core',
    'object_types': json.dumps([]),
    'bo_bindings': json.dumps([]),
    'required_permissions': json.dumps([]),
    'description': '员工自助门户（我的档案 / 我的申请）',
    'show_in_sidebar': 0,
    'is_active': 1,
    'auto_generated': 0,
}

#: 有自动菜单但无 ui_view_config 的 BO：三态补齐前先下线，避免半成品入口
DEACTIVATED_MENUS = (
    'external_worker-list',
    'external_worker_invoice-list',
    'qualification_def-list',
    'qualification_holding-list',
    'person_skill-list',
)

#: 本迁移拥有的全部菜单编码（init 脚本 stale 清理白名单，见 MIGRATION_OWNED_MENUS）
OWNED_MENU_CODES = (
    GROUP_CODES
    + tuple(item[0] for item in HR_CORE_MENUS)
    + tuple(item[0] for item in TIME_ATTENDANCE_MENUS)
    + ('hr-self-service',)
)


def _has_table(conn, name):
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", [name]).fetchone())


def _columns(conn, table):
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}


def _group_for(menu_code, primary_object_type='', object_types=None):
    from meta.core.menu_layering import group_for
    return group_for(menu_code, primary_object_type, object_types)


def _object_menu_payload(entry):
    code, name, bo, path, icon, sort, desc = entry
    return {
        'menu_code': code,
        'menu_name': name,
        'menu_path': path,
        'icon': icon,
        'color': '',
        'sort_order': sort,
        'parent_menu': _group_for(code, bo, [bo]),
        'page_type': 'object_list',
        'primary_object_type': bo,
        'object_types': json.dumps([bo]),
        'bo_bindings': json.dumps([
            {'bo_id': bo, 'role': 'primary',
             'include_actions': ['create', 'read', 'update', 'delete', 'list']},
        ]),
        # 可见性为 OR 语义（menu_permission_api）：只需 read，避免只读角色看不到
        'required_permissions': json.dumps(['%s:read' % bo]),
        'description': desc,
        'show_in_sidebar': 0,
        'is_active': 1,
        'auto_generated': 0,
    }


def _upsert_menu(conn, payload):
    cols = _columns(conn, MENUS_TABLE)
    data = {key: value for key, value in payload.items() if key in cols}
    exists = conn.execute(
        'SELECT 1 FROM menus WHERE menu_code=?', (data['menu_code'],)).fetchone()
    if exists:
        assignments = ', '.join('%s=?' % key for key in data if key != 'menu_code')
        conn.execute('UPDATE menus SET %s WHERE menu_code=?' % assignments,
                     [value for key, value in data.items() if key != 'menu_code']
                     + [data['menu_code']])
        return 'updated'
    conn.execute(
        'INSERT INTO menus (%s) VALUES (%s)' % (
            ', '.join(data), ', '.join('?' for _ in data)),
        list(data.values()))
    return 'inserted'


def _upsert_menu_permission(conn, payload):
    code = payload['menu_code']
    hint = (json.dumps({'resource_types': [payload['primary_object_type']],
                        'message': '建议分配对应业务对象数据权限'})
            if payload['primary_object_type'] else None)
    values = (payload['menu_name'], payload['menu_path'],
              payload['required_permissions'], payload['parent_menu'],
              payload['icon'], payload['sort_order'], 1, hint)
    exists = conn.execute(
        'SELECT 1 FROM menu_permissions WHERE menu_code=?', (code,)).fetchone()
    if exists:
        conn.execute(
            'UPDATE menu_permissions SET menu_name=?, menu_path=?, '
            'required_permissions=?, parent_menu=?, icon=?, sort_order=?, '
            'is_active=?, data_permission_hint=? WHERE menu_code=?',
            values + (code,))
        return 'updated'
    conn.execute(
        'INSERT INTO menu_permissions (menu_name, menu_path, required_permissions, '
        'parent_menu, icon, sort_order, is_active, data_permission_hint, menu_code) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)', values + (code,))
    return 'inserted'


def _seed_permissions(conn, payloads):
    if not _has_table(conn, PERMISSIONS_TABLE):
        return 0
    created = 0
    for payload in payloads:
        for code in json.loads(payload['required_permissions']):
            resource_type, action = code.split(':', 1)
            cur = conn.execute(
                'INSERT OR IGNORE INTO permissions (code, name, resource_type, action) '
                'VALUES (?, ?, ?, ?)',
                [code, '%s 读取' % resource_type, resource_type, action])
            if cur.rowcount and cur.rowcount > 0:
                created += 1
    return created


def migrate(db_path, skip_backup=False):
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复备份
    path = Path(db_path)
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        print('[v501] 开始: HCM 菜单结构（人事管理 / 考勤与假勤）')
        if not _has_table(conn, MENUS_TABLE):
            print('[v501] [SKIP] menus 表不存在')
            return True
        if not _has_table(conn, MENU_PERMISSIONS_TABLE):
            print('[v501] [SKIP] menu_permissions 表不存在')
            return True

        conn.execute('BEGIN')
        payloads = [_object_menu_payload(item) for item in HR_CORE_MENUS]
        payloads += [_object_menu_payload(item) for item in TIME_ATTENDANCE_MENUS]
        payloads.append(SELF_SERVICE_MENU)

        counts = {'inserted': 0, 'updated': 0}
        for payload in payloads:
            counts[_upsert_menu(conn, payload)] += 1
            _upsert_menu_permission(conn, payload)

        perm_created = _seed_permissions(conn, payloads)

        from meta.core.menu_layering import apply_layering
        stats = apply_layering(conn)

        offline = 0
        for code in DEACTIVATED_MENUS:
            cur = conn.execute(
                'UPDATE menus SET is_active=0 WHERE menu_code=?', (code,))
            offline += cur.rowcount or 0
            conn.execute(
                'UPDATE menu_permissions SET is_active=0 WHERE menu_code=?', (code,))

        conn.commit()
        print('[v501] 完成: 菜单 新增 %d / 更新 %d；权限码新增 %d；'
              '归位 %d（分组新建 %d）；下线自动菜单 %d'
              % (counts['inserted'], counts['updated'], perm_created,
                 stats['reparented'], stats['created_groups'], offline))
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
        print('[v501 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        rows = {row[0]: row[1:] for row in conn.execute(
            'SELECT menu_code, parent_menu, is_active, show_in_sidebar '
            'FROM menus WHERE menu_code IN (%s)' %
            ', '.join('?' for _ in OWNED_MENU_CODES), OWNED_MENU_CODES)}
        missing = [code for code in OWNED_MENU_CODES if code not in rows]
        if missing:
            print('[v501 verify] FAIL: 缺失菜单 %d 条: %s'
                  % (len(missing), ', '.join(missing)))
            return False

        expected = {
            code: _group_for(code, *(
                (payload['primary_object_type'], json.loads(payload['object_types'] or '[]'))
                if payload['page_type'] == 'object_list' else ('', None)))
            for code, payload in _payload_index().items()
        }
        wrong = [code for code in GROUP_CODES if code not in rows]
        for code, (parent, active, in_sidebar) in rows.items():
            if code in GROUP_CODES:
                if not active or not in_sidebar:
                    wrong.append('%s(分组未激活/不可见)' % code)
                continue
            if not active:
                wrong.append('%s(未激活)' % code)
            if parent != expected[code]:
                wrong.append('%s(归位 %s != %s)' % (code, parent, expected[code]))
        if wrong:
            print('[v501 verify] FAIL: %s' % ', '.join(wrong))
            return False

        # 分组容器由 menus 表直接渲染（menu_permission_api.get_visible_menu_tree
        # 查 menus 里 show_in_sidebar=1 的行），不写 menu_permissions 行
        perm_expected = set(code for code in OWNED_MENU_CODES
                            if code not in GROUP_CODES)
        perm_rows = {row[0] for row in conn.execute(
            'SELECT menu_code FROM menu_permissions WHERE menu_code IN (%s)'
            % ', '.join('?' for _ in perm_expected), tuple(perm_expected))}
        if perm_rows != perm_expected:
            print('[v501 verify] FAIL: menu_permissions 缺失 %s'
                  % sorted(perm_expected - perm_rows))
            return False

        revoked = {row[0] for row in conn.execute(
            'SELECT menu_code FROM menus WHERE is_active=1 AND menu_code IN (%s)'
            % ', '.join('?' for _ in DEACTIVATED_MENUS), DEACTIVATED_MENUS)}
        if revoked:
            print('[v501 verify] FAIL: 应下线仍激活: %s' % sorted(revoked))
            return False
        return True
    finally:
        conn.close()


def _payload_index():
    payloads = [_object_menu_payload(item) for item in HR_CORE_MENUS]
    payloads += [_object_menu_payload(item) for item in TIME_ATTENDANCE_MENUS]
    payloads.append(SELF_SERVICE_MENU)
    return {payload['menu_code']: payload for payload in payloads}


def downgrade(db_path):
    path = Path(db_path)
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        conn.execute('BEGIN')
        for code in OWNED_MENU_CODES:
            conn.execute('UPDATE menus SET is_active=0 WHERE menu_code=?', (code,))
            conn.execute(
                'UPDATE menu_permissions SET is_active=0 WHERE menu_code=?', (code,))
        for code in DEACTIVATED_MENUS:
            conn.execute('UPDATE menus SET is_active=1 WHERE menu_code=?', (code,))
            conn.execute(
                'UPDATE menu_permissions SET is_active=1 WHERE menu_code=?', (code,))
        conn.commit()
        print('[v501 downgrade] 完成: 下线 %d 条 HCM 菜单' % len(OWNED_MENU_CODES))
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()