# -*- coding: utf-8 -*-
"""[S5] HCM 薪资输入批次生成与导出服务。

依据: docs/specs/spec-hcm-attendance-leave-2026-12-10.md（薪资输入 / 导出）

口径:
  · 每次生成批次 = 同 (period_start, period_end, group_id) 的 MAX(version)+1。
  · 明细行由 `build_payroll_lines` 从日结果 / 加班 / 请假事实聚合生成（幂等重建）。
  · 薪资项金额规则由工资项字典（payroll_items.calc_type，迁移 v537）驱动：
    FIXED 必须携带 amount；INPUT 禁止携带 amount；COMPUTED（计件金额）必须携带
    amount，金额由上游服务计算，导出不二次舍入。
  · 批内状态机：DRAFT --build(明细非空)--> READY --export--> EXPORTED；
    重建先回 DRAFT 再按明细非空置 READY（同事务）。
  · 导出为单条 UPDATE 原子写 status/exported_at/exported_by，并同步周期汇总状态。
  · `build_payroll_export_payload` 只产报文 DTO（header/lines），不写库、不 commit。
  · 纯函数风格，接收 sqlite3.Connection，不建连接、不 commit（事务由调用方控制）。
  · 所有原生 SQL 均带 tenant_id 谓词。
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence

from meta.services.piece_rate_service import (
    ITEM_PIECE_OT_PREMIUM,
    ITEM_PIECE_RATE_AMOUNT,
    ITEM_PIECE_RATE_RETRO,
    OT_MODE_UNIT_PRICE_ADJUST,
    build_piece_ot_premium_lines,
    build_piece_rate_lines,
    list_piece_rate_warnings,
    piece_minutes_by_employee,
    resolve_piece_ot_mode,
    save_piece_rate_warnings,
)
from meta.services.payroll_item_service import load_item_rules, load_unit_codes
from meta.core.coercion import now_str

# 薪资项编码
ITEM_WORK_MINUTES = 'ATT_WORK_MINUTES'
ITEM_OT_WEEKDAY = 'ATT_OT_WEEKDAY'
ITEM_OT_REST_DAY = 'ATT_OT_REST_DAY'
ITEM_OT_HOLIDAY = 'ATT_OT_HOLIDAY'
ITEM_NIGHT_SHIFT_ALLOWANCE = 'ATT_NIGHT_SHIFT_ALLOWANCE'
ITEM_SHIFT_ALLOWANCE = 'ATT_SHIFT_ALLOWANCE'
ITEM_FULL_ATTENDANCE = 'ATT_FULL_ATTENDANCE'
ITEM_LEAVE_PAID_DAYS = 'LEAVE_PAID_DAYS'
ITEM_LEAVE_UNPAID_DAYS = 'LEAVE_UNPAID_DAYS'
ITEM_LATE_DEDUCTION = 'LATE_DEDUCTION'
# B5 福利四类工资项（C9）：金额由 benefit_contribution_service 算好，B1 只做搬运
ITEM_BENEFIT_EE_PRE_TAX = 'BENEFIT_EE_PRE_TAX'
ITEM_BENEFIT_EE_POST_TAX = 'BENEFIT_EE_POST_TAX'
ITEM_BENEFIT_ER_COST = 'BENEFIT_ER_COST'
ITEM_BENEFIT_TAX_QUALIFIED = 'BENEFIT_TAX_QUALIFIED'
# 计件三常量单一来源 = piece_rate_service（此处不重复定义，决策 §5 P2）

#: 静态契约集（内部项编码全集）：只用于与 YAML 枚举 / v537 种子做集合相等断言。
#: 运行期判定一律走工资项字典（payroll_item_service.load_item_rules），此处不得兜底。
ITEM_CODES = frozenset((
    ITEM_WORK_MINUTES,
    ITEM_OT_WEEKDAY,
    ITEM_OT_REST_DAY,
    ITEM_OT_HOLIDAY,
    ITEM_NIGHT_SHIFT_ALLOWANCE,
    ITEM_SHIFT_ALLOWANCE,
    ITEM_FULL_ATTENDANCE,
    ITEM_LEAVE_PAID_DAYS,
    ITEM_LEAVE_UNPAID_DAYS,
    ITEM_LATE_DEDUCTION,
    ITEM_PIECE_RATE_AMOUNT,
    ITEM_PIECE_RATE_RETRO,
    ITEM_PIECE_OT_PREMIUM,
    ITEM_BENEFIT_EE_PRE_TAX,
    ITEM_BENEFIT_EE_POST_TAX,
    ITEM_BENEFIT_ER_COST,
    ITEM_BENEFIT_TAX_QUALIFIED,
))

#: 福利缴费明细行的来源类型（attendance_payroll_input_lines.source_type）
SOURCE_BENEFIT = 'BENEFIT'

#: 币种缺失错误码（决策 D6）：币种一律取 `currencies` 主数据，缺失 / 停用显式失败。
CODE_CURRENCY_NOT_FOUND = 'PAYROLL_CURRENCY_NOT_FOUND'

#: 仅旧库回退（币种主数据表 `currencies` 整体不存在：v-早期建库 / 最小夹具）：
#: 此时无币种主数据可声明，按历史人民币口径输出；表存在时不得使用本常量。
_LEGACY_EXPORT_CURRENCY = 'CNY'

#: 报文明细 DTO 的键集合（唯一定义处）：逐行组装与导出方案列映射白名单都由此派生，
#: 新增明细字段只改这里（禁止在导出方案侧另写白名单）。
#: 17 键（B1-T7）：前 9 个为历史字段，其余为导出方案新增列（external_item_code 是
#: 字典外码，item_code 恒为内部码；currency / period_* / batch_version 为批次级常量；
#: social_insurance_city / payroll_profile_code 读明细快照列；cost_center_code
#: 平台暂无成本中心主数据，恒为 None）。
LINE_DTO_KEYS = (
    'employee_id', 'employee_no', 'employee_name', 'item_code',
    'external_item_code', 'quantity', 'unit', 'amount', 'currency',
    'source_type', 'source_id', 'period_start', 'period_end', 'batch_version',
    'social_insurance_city', 'payroll_profile_code', 'cost_center_code',
    # [P1 T08] 可选维度：时间录入码 / 项目（未填时 None，旧库缺列时兼容为 None）
    'time_entry_code_id', 'project_id',
)

# 批次状态
BATCH_DRAFT = 'DRAFT'
BATCH_READY = 'READY'
BATCH_EXPORTED = 'EXPORTED'

_SUMMARY_STATUS_CLOSED = 'CLOSED'
_SUMMARY_STATUS_EXPORTED = 'EXPORTED'

_OT_TYPE_ITEM = {
    'WEEKDAY': ITEM_OT_WEEKDAY,
    'REST_DAY': ITEM_OT_REST_DAY,
    'HOLIDAY': ITEM_OT_HOLIDAY,
}


def _in_clause(values: Sequence[int]) -> str:
    return ', '.join('?' for _ in values)


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone())


def _table_columns(conn: sqlite3.Connection, table: str) -> set:
    try:
        rows = conn.execute('PRAGMA table_info("%s")' % table).fetchall()
    except sqlite3.Error:
        return set()
    return {row[1] for row in rows}


def _assert_period_editable(conn: sqlite3.Connection, tenant_id: int,
                            period_start: str, period_end: str) -> None:
    """周期锁定门禁（B1-T7）：区间落在 LOCKED/EXPORTED/CLOSED 周期内 → PAYROLL_PERIOD_LOCKED。

    `payroll_periods` 不存在（旧库未启用薪资本体）时直接放行，保持向后兼容。
    """
    if not _has_table(conn, 'payroll_periods'):
        return
    from meta.services.payroll_period_service import assert_period_editable
    assert_period_editable(conn, tenant_id, period_start, period_end)


def _external_item_codes(conn: sqlite3.Connection,
                         tenant_id: int) -> Dict[str, str]:
    """内部项编码 → 外部薪资系统编码（payroll_items.code）；字典不可用时返回空。"""
    if not _has_table(conn, 'payroll_items'):
        return {}
    rows = conn.execute(
        "SELECT source_item_code, code FROM payroll_items "
        "WHERE tenant_id = ? AND status = 'active' AND source_item_code IS NOT NULL",
        (tenant_id,),
    ).fetchall()
    return {row[0]: row[1] for row in rows if row[0]}


def _employee_currency_rows(conn: sqlite3.Connection, tenant_id: int,
                            employee_ids: Sequence[int],
                            on_date: str) -> List[tuple]:
    """批次内员工生效薪资关系声明的币种行 (code, status)。"""
    if not employee_ids:
        return []
    if not (_has_table(conn, 'employee_payroll_profiles')
            and _has_table(conn, 'currencies')):
        return []
    marks = _in_clause(employee_ids)
    return conn.execute(
        'SELECT DISTINCT c.code, c.status '
        'FROM employee_payroll_profiles p '
        'JOIN currencies c ON c.id = p.currency_id AND c.tenant_id = p.tenant_id '
        "WHERE p.tenant_id = ? AND p.status = 'active' AND p.currency_id IS NOT NULL "
        '  AND p.effective_from <= ? AND (p.effective_to IS NULL OR p.effective_to >= ?) '
        f'  AND p.employee_id IN ({marks})',
        (tenant_id, on_date, on_date) + tuple(employee_ids),
    ).fetchall()


def _profile_currency_code(conn: sqlite3.Connection, tenant_id: int,
                           profile: Optional[Dict[str, Any]]) -> str:
    """导出方案声明的币种编码（决策 D6：未声明 / 不存在 / 停用均显式失败）。

    Raises:
        ValueError: PAYROLL_CURRENCY_NOT_FOUND
    """
    if not profile or profile.get('currency_id') is None:
        raise ValueError('%s: 导出方案 %s 未声明币种'
                         % (CODE_CURRENCY_NOT_FOUND, (profile or {}).get('code')))
    row = conn.execute(
        'SELECT code, status FROM currencies WHERE tenant_id = ? AND id = ? LIMIT 1',
        (tenant_id, profile['currency_id']),
    ).fetchone()
    if row is None:
        raise ValueError('%s: 导出方案 %s 的币种 #%s 不存在'
                         % (CODE_CURRENCY_NOT_FOUND, profile.get('code'),
                            profile['currency_id']))
    if str(row[1] or '').upper() != 'ACTIVE':
        raise ValueError('%s: 导出方案 %s 的币种 %s 已停用'
                         % (CODE_CURRENCY_NOT_FOUND, profile.get('code'), row[0]))
    return row[0]


def resolve_export_currency(conn: sqlite3.Connection, tenant_id: int,
                            employee_ids: Sequence[int], on_date: str,
                            profile: Optional[Dict[str, Any]]) -> str:
    """批次级币种解析：员工薪资关系声明 > 导出方案 > （仅旧库）人民币。

    Raises:
        ValueError: PAYROLL_BATCH_MULTI_CURRENCY（同批多币种）
                    / PAYROLL_CURRENCY_NOT_FOUND（无可用币种 / 声明币种已停用）
    """
    if not _has_table(conn, 'currencies'):
        # 旧库 / 最小夹具：币种主数据整体缺失，无法声明 → 历史口径回退
        return _LEGACY_EXPORT_CURRENCY
    rows = _employee_currency_rows(conn, tenant_id, employee_ids, on_date)
    active = {code for code, status in rows
              if code and str(status or '').upper() == 'ACTIVE'}
    if len(active) > 1:
        raise ValueError('PAYROLL_BATCH_MULTI_CURRENCY')
    if active:
        return next(iter(active))
    inactive = sorted({code for code, status in rows
                       if code and str(status or '').upper() != 'ACTIVE'})
    if inactive:
        raise ValueError('%s: 员工薪资关系声明的币种已停用（%s）'
                         % (CODE_CURRENCY_NOT_FOUND, ','.join(inactive)))
    if profile and profile.get('currency_id') is not None:
        return _profile_currency_code(conn, tenant_id, profile)
    raise ValueError('%s: 批次无可用币种（员工薪资关系与导出方案均未声明）'
                     % CODE_CURRENCY_NOT_FOUND)


def _write_warning_snapshot(conn: sqlite3.Connection, tenant_id: int,
                            batch_id: int, period_start: str, period_end: str,
                            warnings: List[Dict[str, Any]]) -> None:
    """写批次稽核快照：批次表 warning_json（展示）+ piece_rate_warnings（库内副本）。

    两处同源同批写入，每次 build 全量覆盖，不累积（T10 批次快照一致）。
    """
    save_piece_rate_warnings(conn, tenant_id, batch_id, period_start, period_end,
                             warnings)
    snapshot = {'generated_at': now_str(), 'warnings': warnings}
    conn.execute(
        'UPDATE attendance_payroll_inputs SET warning_json = ? '
        'WHERE tenant_id = ? AND id = ?',
        (json.dumps(snapshot, ensure_ascii=False), tenant_id, batch_id),
    )


def _load_batch(conn: sqlite3.Connection, tenant_id: int,
                batch_id: int) -> Optional[Dict[str, Any]]:
    cur = conn.execute(
        'SELECT * FROM attendance_payroll_inputs WHERE tenant_id = ? AND id = ? LIMIT 1',
        (tenant_id, batch_id),
    )
    row = cur.fetchone()
    if row is None:
        return None
    cols = [d[0] for d in cur.description]
    return dict(zip(cols, row))


def generate_payroll_batch(conn: sqlite3.Connection, tenant_id: int,
                           period_start: str, period_end: str,
                           group_id: Optional[int] = None,
                           org_id: Optional[int] = None) -> Dict[str, Any]:
    """创建新的 DRAFT 薪资输入批次，版本号按同周期同组自增。

    Raises:
        ValueError: PAYROLL_PERIOD_LOCKED（区间已被锁定 / 已导出 / 已归档周期覆盖）
    """
    _assert_period_editable(conn, tenant_id, period_start, period_end)
    if group_id is None:
        row = conn.execute(
            'SELECT COALESCE(MAX(version), 0) FROM attendance_payroll_inputs '
            'WHERE tenant_id = ? AND period_start = ? AND period_end = ? '
            '  AND group_id IS NULL',
            (tenant_id, period_start, period_end),
        ).fetchone()
    else:
        row = conn.execute(
            'SELECT COALESCE(MAX(version), 0) FROM attendance_payroll_inputs '
            'WHERE tenant_id = ? AND period_start = ? AND period_end = ? '
            '  AND group_id = ?',
            (tenant_id, period_start, period_end, group_id),
        ).fetchone()
    version = int(row[0] or 0) + 1

    now = now_str()
    cur = conn.execute(
        'INSERT INTO attendance_payroll_inputs '
        '(tenant_id, period_start, period_end, group_id, version, org_id, '
        ' status, created_at, updated_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (tenant_id, period_start, period_end, group_id, version, org_id,
         BATCH_DRAFT, now, now),
    )
    return {'batch_id': cur.lastrowid, 'version': version}


def add_payroll_line(conn: sqlite3.Connection, tenant_id: int, batch_id: int,
                     employee_id: int, item_code: str, quantity: float,
                     unit: str, amount: Optional[float] = None,
                     source_type: Optional[str] = None,
                     source_id: Optional[int] = None,
                     social_insurance_city: Optional[str] = None,
                     payroll_profile_code: Optional[str] = None,
                     time_entry_code_id: Optional[int] = None,
                     project_id: Optional[int] = None) -> Dict[str, Any]:
    """写入一条薪资输入明细行。

    social_insurance_city / payroll_profile_code 是 build 时冻结的薪资关系快照
    （spec §2.6 / §10-S6），只能由 `build_payroll_lines` 传入，手工加行保持为空。
    time_entry_code_id / project_id 为 P1 可选维度（未填为 NULL；旧库缺列时忽略）。

    Raises:
        ValueError: INVALID_ITEM_CODE / INVALID_UNIT / PAYROLL_AMOUNT_FORBIDDEN
                    / PAYROLL_AMOUNT_REQUIRED / DUPLICATE_PAYROLL_LINE
    """
    rules = load_item_rules(conn, tenant_id)
    item_codes = rules['source_codes']
    if item_code not in item_codes:
        raise ValueError('INVALID_ITEM_CODE')
    if unit not in load_unit_codes(conn):
        raise ValueError('INVALID_UNIT')

    calc_type = rules['calc_types'].get(item_code)
    if calc_type is None:
        # 字典可用但缺该内部项编码：视为非法项，不做静默回退
        raise ValueError('INVALID_ITEM_CODE')
    if calc_type in ('FIXED', 'COMPUTED'):
        # 固定金额项与计件金额项都必须显式携带 amount；quantity 由签名强制传入
        if amount is None:
            raise ValueError('PAYROLL_AMOUNT_REQUIRED')
    elif amount is not None:
        raise ValueError('PAYROLL_AMOUNT_FORBIDDEN')

    exists = conn.execute(
        'SELECT id FROM attendance_payroll_input_lines '
        'WHERE tenant_id = ? AND batch_id = ? AND employee_id = ? '
        '  AND item_code = ? LIMIT 1',
        (tenant_id, batch_id, employee_id, item_code),
    ).fetchone()
    if exists:
        raise ValueError('DUPLICATE_PAYROLL_LINE')

    now = now_str()
    columns = [
        'tenant_id', 'batch_id', 'employee_id', 'item_code', 'quantity', 'unit',
        'amount', 'source_type', 'source_id', 'social_insurance_city',
        'payroll_profile_code',
    ]
    values: List[Any] = [
        tenant_id, batch_id, employee_id, item_code, quantity, unit, amount,
        source_type, source_id, social_insurance_city, payroll_profile_code,
    ]
    existing_cols = _table_columns(conn, 'attendance_payroll_input_lines')
    for col, val in (('time_entry_code_id', time_entry_code_id),
                     ('project_id', project_id)):
        if col in existing_cols:
            columns.append(col)
            values.append(val)
    columns.extend(['created_at', 'updated_at'])
    values.extend([now, now])
    cur = conn.execute(
        'INSERT INTO attendance_payroll_input_lines (%s) VALUES (%s)'
        % (', '.join(columns), ', '.join('?' for _ in columns)),
        tuple(values),
    )
    return {
        'line_id': cur.lastrowid,
        'batch_id': batch_id,
        'employee_id': employee_id,
        'item_code': item_code,
        'quantity': quantity,
        'unit': unit,
        'amount': amount,
        'time_entry_code_id': time_entry_code_id,
        'project_id': project_id,
    }


def _employee_scope(conn: sqlite3.Connection, tenant_id: int, period_start: str,
                    period_end: str, group_id: Optional[int]) -> List[int]:
    if group_id is not None:
        rows = conn.execute(
            'SELECT DISTINCT gm.employee_id FROM attendance_group_members gm '
            'WHERE gm.tenant_id = ? AND gm.group_id = ? '
            '  AND (gm.effective_from IS NULL OR date(gm.effective_from) <= ?) '
            '  AND (gm.effective_to IS NULL OR date(gm.effective_to) >= ?)',
            (tenant_id, group_id, period_end, period_end),
        ).fetchall()
    else:
        rows = conn.execute(
            'SELECT employee_id FROM attendance_daily_results '
            'WHERE tenant_id = ? AND work_date BETWEEN ? AND ? '
            'UNION '
            'SELECT employee_id FROM overtime_records '
            "WHERE tenant_id = ? AND status = 'CONFIRMED' AND work_date BETWEEN ? AND ? "
            'UNION '
            'SELECT employee_id FROM absence_requests '
            "WHERE tenant_id = ? AND status = 'approved' "
            '  AND date(start_at) BETWEEN ? AND ? '
            'UNION '
            'SELECT employee_id FROM piece_rate_records '
            "WHERE tenant_id = ? AND status IN ('CONFIRMED', 'REVERSED') "
            '  AND work_date BETWEEN ? AND ?',
            (tenant_id, period_start, period_end,
             tenant_id, period_start, period_end,
             tenant_id, period_start, period_end,
             tenant_id, period_start, period_end),
        ).fetchall()
    return sorted({int(r[0]) for r in rows if r[0] is not None})


def _profile_snapshots(conn: sqlite3.Connection, tenant_id: int,
                       employee_ids: Sequence[int],
                       on_date: str) -> Dict[int, tuple]:
    """取员工在 on_date 生效的薪资关系快照：{employee_id: (城市编码, 导出方案编码)}。

    城市快照统一存 `social_insurance_cities.code`（决策 §5 P2）：**导出用 code、计算用 id**
    —— 计算侧（payroll_profile_service 最低工资 / 社保基数）按 `social_insurance_city_id`
    查城市表，导出侧只读本快照的 code，两处不得互换。

    快照是导出事实的冻结副本（spec §2.6 / §10-S6）：只在本函数（build 时）写库，
    导出渲染只读明细两列，禁止实时 join profile。
    重叠版本由薪资关系保存侧守卫（PAYROLL_PROFILE_AMBIGUOUS）；这里同员工取
    生效日最新的那条，避免历史脏数据阻断批次生成。无 profile 的员工不在结果里。
    """
    if not employee_ids:
        return {}
    marks = _in_clause(employee_ids)
    rows = conn.execute(
        'SELECT p.employee_id, c.code, ep.code '
        'FROM employee_payroll_profiles p '
        'LEFT JOIN social_insurance_cities c '
        '  ON c.id = p.social_insurance_city_id AND c.tenant_id = p.tenant_id '
        "  AND c.status = 'active' "
        'LEFT JOIN payroll_export_profiles ep '
        '  ON ep.id = p.payroll_export_profile_id AND ep.tenant_id = p.tenant_id '
        "  AND ep.status = 'active' "
        "WHERE p.tenant_id = ? AND p.status = 'active' "
        '  AND p.effective_from <= ? AND (p.effective_to IS NULL OR p.effective_to >= ?) '
        f'  AND p.employee_id IN ({marks}) '
        'ORDER BY p.employee_id, p.effective_from ASC',
        (tenant_id, on_date, on_date) + tuple(employee_ids),
    ).fetchall()
    snapshots: Dict[int, tuple] = {}
    for employee_id, city_code, profile_code in rows:
        snapshots[int(employee_id)] = (city_code, profile_code)
    return snapshots


def _apply_batch_status(conn: sqlite3.Connection, action: str,
                        batch_id: int) -> None:
    """批次状态写回唯一入口（边声明见 attendance_payroll_input.yaml `transitions`）。

    `rebuild`：重建前回退 DRAFT（DRAFT / READY → DRAFT）；
    `build`：明细非空置 READY（DRAFT → READY）。
    与明细重写共用调用方事务（`conn` 级共享事务），不另开连接。
    """
    from meta.core.state_action import apply_state

    apply_state(conn, 'attendance_payroll_input', 'attendance_payroll_inputs',
                action, batch_id, audit=False)


def build_payroll_lines(conn: sqlite3.Connection, tenant_id: int,
                        batch_id: int) -> Dict[str, Any]:
    """幂等重建批次明细：先删后建。

    Raises:
        ValueError: BATCH_NOT_FOUND / BATCH_EXPORTED_READONLY / PAYROLL_PERIOD_LOCKED
    """
    batch = _load_batch(conn, tenant_id, batch_id)
    if batch is None:
        raise ValueError('BATCH_NOT_FOUND')
    if batch['status'] == BATCH_EXPORTED:
        raise ValueError('BATCH_EXPORTED_READONLY')
    _assert_period_editable(conn, tenant_id, batch['period_start'],
                            batch['period_end'])

    period_start = batch['period_start']
    period_end = batch['period_end']
    group_id = batch['group_id']

    # 幂等：先清空该批次全部明细行，并回退 DRAFT（重建后按明细非空重新置 READY）
    conn.execute(
        'DELETE FROM attendance_payroll_input_lines '
        'WHERE tenant_id = ? AND batch_id = ?',
        (tenant_id, batch_id),
    )
    _apply_batch_status(conn, 'rebuild', batch_id)

    employees = _employee_scope(conn, tenant_id, period_start, period_end, group_id)
    # 稽核快照全量覆盖（幂等）：无员工时也要写空快照，避免残留上次结果；
    # remark 为人工列，重建不触碰（spec §12.2 P0-1/P0-3）。
    param_ds = conn if hasattr(conn, 'query') else None
    _write_warning_snapshot(
        conn, tenant_id, batch_id, period_start, period_end,
        list_piece_rate_warnings(conn, tenant_id, period_start, period_end, employees,
                                 ds=param_ds))
    if not employees:
        return {'batch_id': batch_id, 'line_count': 0, 'status': BATCH_DRAFT}

    marks = _in_clause(employees)
    # 薪资关系快照按批次生成日（period_end）取，随本次 build / rebuild 全量刷新
    snapshots = _profile_snapshots(conn, tenant_id, employees, period_end)
    line_count = 0

    def _add_line(employee_id, item_code, quantity, unit, **kwargs):
        city, profile_code = snapshots.get(int(employee_id), (None, None))
        return add_payroll_line(
            conn, tenant_id, batch_id, employee_id, item_code, quantity, unit,
            social_insurance_city=city, payroll_profile_code=profile_code, **kwargs)

    # 1) 工作分钟
    work_rows = conn.execute(
        'SELECT employee_id, COALESCE(SUM(worked_minutes), 0) '
        'FROM attendance_daily_results '
        f'WHERE tenant_id = ? AND work_date BETWEEN ? AND ? '
        f'  AND employee_id IN ({marks}) '
        'GROUP BY employee_id',
        (tenant_id, period_start, period_end) + tuple(employees),
    ).fetchall()
    for employee_id, total in work_rows:
        minutes = float(total or 0)
        if minutes > 0:
            _add_line(int(employee_id), ITEM_WORK_MINUTES, minutes, 'MINUTE',
                      source_type='PERIOD_SUMMARY', source_id=batch_id)
            line_count += 1

    # 1.5) 计件加班口径切分（spec §12.8.3，防双重计薪）：
    #      UNIT_PRICE_ADJUST 下计件时段加班改由 ATT_PIECE_OT_PREMIUM 加成计发，
    #      因此 ATT_OT_* 只保留非计件工时部分（1 - 计件分钟/出勤分钟）；
    #      HOURLY_RATE 口径（回滚开关）保持原口径，不做折算。
    ot_mode = resolve_piece_ot_mode(param_ds)
    nonpiece_ratio: Dict[int, float] = {}
    if ot_mode == OT_MODE_UNIT_PRICE_ADJUST:
        for employee_id, total in work_rows:
            worked_minutes = float(total or 0)
            if worked_minutes <= 0:
                continue
            piece_minutes = piece_minutes_by_employee(
                conn, tenant_id, int(employee_id), period_start, period_end)
            nonpiece_ratio[int(employee_id)] = max(
                0.0, 1.0 - (piece_minutes / worked_minutes))

    # 2) 三类加班（UNIT_PRICE_ADJUST 口径下按非计件工时占比折算）
    ot_rows = conn.execute(
        'SELECT employee_id, ot_type, COALESCE(SUM(approved_minutes), 0) '
        'FROM overtime_records '
        "WHERE tenant_id = ? AND status = 'CONFIRMED' "
        f'  AND work_date BETWEEN ? AND ? AND employee_id IN ({marks}) '
        'GROUP BY employee_id, ot_type',
        (tenant_id, period_start, period_end) + tuple(employees),
    ).fetchall()
    for employee_id, ot_type, total in ot_rows:
        item_code = _OT_TYPE_ITEM.get(str(ot_type))
        minutes = float(total or 0)
        if item_code and minutes > 0:
            minutes = round(minutes * nonpiece_ratio.get(int(employee_id), 1.0), 4)
            if minutes <= 0:
                continue
            _add_line(int(employee_id), item_code, minutes, 'MINUTE',
                      source_type='OVERTIME', source_id=None)
            line_count += 1

    # 3) 请假天数（带薪 / 无薪），HOUR 按 8 小时/天换算
    leave_rows = conn.execute(
        'SELECT r.employee_id, t.is_paid, r.unit, COALESCE(SUM(r.total_quantity), 0) '
        'FROM absence_requests r '
        'JOIN absence_types t ON t.id = r.absence_type_id '
        '  AND t.tenant_id = r.tenant_id '
        "WHERE r.tenant_id = ? AND r.status = 'approved' "
        f'  AND date(r.start_at) BETWEEN ? AND ? AND r.employee_id IN ({marks}) '
        'GROUP BY r.employee_id, t.is_paid, r.unit',
        (tenant_id, period_start, period_end) + tuple(employees),
    ).fetchall()
    leave_days: Dict[tuple, float] = {}
    for employee_id, is_paid, unit, total in leave_rows:
        quantity = float(total or 0)
        if str(unit).upper() == 'HOUR':
            days = quantity / 8.0
        else:
            days = quantity
        key = (int(employee_id), 1 if int(is_paid or 0) == 1 else 0)
        leave_days[key] = leave_days.get(key, 0.0) + days

    for (employee_id, paid), days in sorted(leave_days.items()):
        days = round(days, 4)
        if days > 0:
            item_code = ITEM_LEAVE_PAID_DAYS if paid else ITEM_LEAVE_UNPAID_DAYS
            _add_line(employee_id, item_code, days, 'DAY',
                      source_type='ABSENCE', source_id=None)
            line_count += 1

    # 4) 计件工资：员工 × 薪资项聚合（负数行自然冲抵；金额由计件服务核算）
    piece_lines = build_piece_rate_lines(
        conn, tenant_id, batch_id, period_start, period_end)
    scope = set(employees)
    for line in piece_lines:
        employee_id = int(line['employee_id'])
        if employee_id not in scope:
            continue
        quantity = round(float(line['quantity']), 4)
        amount = round(float(line['amount']), 4)
        if quantity == 0 and amount == 0:
            continue
        _add_line(employee_id, line['item_code'], quantity, line['unit'],
                  amount=amount,
                  source_type=line['source_type'],
                  source_id=line.get('source_id'))
        line_count += 1

    # 5) 计件加班加成（一人一期一行；HOURLY_RATE 口径不生成；
    #    加班倍率缺失 → PIECE_OT_RATE_MISSING 整批 block）
    if ot_mode == OT_MODE_UNIT_PRICE_ADJUST:
        for line in build_piece_ot_premium_lines(
                conn, tenant_id, period_start, period_end, employees,
                ds=param_ds):
            employee_id = int(line['employee_id'])
            amount = round(float(line['amount']), 4)
            if employee_id not in scope or amount <= 0:
                continue
            _add_line(employee_id, line['item_code'], 1.0, line['unit'],
                      amount=amount,
                      source_type=line['source_type'],
                      source_id=line.get('source_id'))
            line_count += 1

    # 就绪门禁：明细非空才置 READY，空批次保持 DRAFT
    status = BATCH_READY if line_count > 0 else BATCH_DRAFT
    _apply_batch_status(conn, 'build' if line_count > 0 else 'rebuild', batch_id)
    return {'batch_id': batch_id, 'line_count': line_count, 'status': status}


def _mark_period_exported(conn: sqlite3.Connection, tenant_id: int,
                          period_start: str, period_end: str,
                          exported_at: str) -> Optional[int]:
    """导出回调：同区间薪资周期 LOCKED → EXPORTED（B1-T7 / spec §2.4）。

    · 周期表不存在、无同区间周期、或周期仍为 OPEN / 已 CLOSED 时不回调（保持向后兼容）；
    · 已 EXPORTED 由 `payroll_period_service.mark_exported` 幂等短路；
    · `exported_at` 与批次共用同一时间戳（决策 D7：周期侧不另取时间）。
    """
    if not _has_table(conn, 'payroll_periods'):
        return None
    row = conn.execute(
        'SELECT id, status FROM payroll_periods '
        'WHERE tenant_id = ? AND period_start = ? AND period_end = ? '
        'ORDER BY id DESC LIMIT 1',
        (tenant_id, period_start, period_end),
    ).fetchone()
    if row is None or row[1] not in ('LOCKED', 'EXPORTED'):
        return None
    from meta.services.payroll_period_service import mark_exported
    mark_exported(conn, tenant_id, int(row[0]), exported_at=exported_at)
    return int(row[0])


def export_payroll_batch(conn: sqlite3.Connection, tenant_id: int, batch_id: int,
                         exported_by: Optional[int] = None,
                         export_profile_id: Optional[int] = None) -> Dict[str, Any]:
    """原子导出批次，并同步同周期已关账汇总为 EXPORTED，同时回调薪资周期。

    `export_profile_id` 非空时先校验方案存在且启用（PAYROLL_EXPORT_PROFILE_NOT_FOUND）。

    Raises:
        ValueError: BATCH_NOT_FOUND / BATCH_ALREADY_EXPORTED / BATCH_NOT_READY
                    / BATCH_EMPTY / PAYROLL_BATCH_MULTI_CURRENCY
                    / PAYROLL_EXPORT_PROFILE_NOT_FOUND
    """
    batch = _load_batch(conn, tenant_id, batch_id)
    if batch is None:
        raise ValueError('BATCH_NOT_FOUND')
    if batch['status'] == BATCH_EXPORTED:
        raise ValueError('BATCH_ALREADY_EXPORTED')
    if batch['status'] != BATCH_READY:
        raise ValueError('BATCH_NOT_READY')

    if export_profile_id is not None:
        # 先校验方案（导出前失败优于导出后返错）
        from meta.services.payroll_export_profile_service import load_profile
        load_profile(conn, tenant_id, export_profile_id)

    line_count = conn.execute(
        'SELECT COUNT(1) FROM attendance_payroll_input_lines '
        'WHERE tenant_id = ? AND batch_id = ?',
        (tenant_id, batch_id),
    ).fetchone()[0]
    if not line_count:
        raise ValueError('BATCH_EMPTY')

    now = now_str()
    # S20：status/exported_at/exported_by 同一语句原子写入
    conn.execute(
        'UPDATE attendance_payroll_inputs SET '
        'status = ?, exported_at = ?, exported_by = ?, updated_at = ? '
        'WHERE tenant_id = ? AND id = ?',
        (BATCH_EXPORTED, now, exported_by, now, tenant_id, batch_id),
    )
    conn.execute(
        'UPDATE attendance_period_summaries SET status = ?, updated_at = ? '
        'WHERE tenant_id = ? AND period_start = ? AND period_end = ? '
        '  AND status = ?',
        (_SUMMARY_STATUS_EXPORTED, now, tenant_id,
         batch['period_start'], batch['period_end'], _SUMMARY_STATUS_CLOSED),
    )
    period_id = _mark_period_exported(conn, tenant_id,
                                      batch['period_start'], batch['period_end'],
                                      now)
    return {'batch_id': batch_id, 'exported_at': now, 'period_id': period_id}


def _to_number(value: Any) -> Optional[float]:
    if value is None:
        return None
    return float(value)


def build_payroll_export_payload(conn: sqlite3.Connection, tenant_id: int,
                                 batch_id: int,
                                 export_profile_id: Optional[int] = None
                                 ) -> Dict[str, Any]:
    """构建薪资导出报文 DTO（header + lines），不写库、不 commit。

    一行 = 员工 × 薪资项；金额原样搬运（计件金额已由上游按 4 位小数算好，
    此处不再二次舍入）。序列化（CSV/JSON 渲染）由 API/前端通道负责。

    `export_profile_id` 非空时按方案列映射渲染（`render_payload`），否则保持原 17 键 DTO。
    币种：员工薪资关系声明 > 方案币种；同批多币种 / 无可用币种 → 显式失败
    （决策 D6，CNY 仅旧库回退，见 `resolve_export_currency`）。

    Raises:
        ValueError: BATCH_NOT_FOUND / PAYROLL_EXPORT_PROFILE_NOT_FOUND
                    / PAYROLL_BATCH_MULTI_CURRENCY / PAYROLL_CURRENCY_NOT_FOUND
    """
    batch = _load_batch(conn, tenant_id, batch_id)
    if batch is None:
        raise ValueError('BATCH_NOT_FOUND')

    profile = None
    if export_profile_id is not None:
        from meta.services.payroll_export_profile_service import load_profile
        profile = load_profile(conn, tenant_id, export_profile_id)

    group_code = None
    if batch['group_id'] is not None:
        row = conn.execute(
            'SELECT code FROM attendance_groups '
            'WHERE tenant_id = ? AND id = ? LIMIT 1',
            (tenant_id, batch['group_id']),
        ).fetchone()
        group_code = row[0] if row else None

    org_code = None
    if batch['org_id'] is not None:
        row = conn.execute(
            'SELECT code FROM orgs WHERE tenant_id = ? AND id = ? LIMIT 1',
            (tenant_id, batch['org_id']),
        ).fetchone()
        org_code = row[0] if row else None

    line_cols = _table_columns(conn, 'attendance_payroll_input_lines')
    tec_expr = 'l.time_entry_code_id' if 'time_entry_code_id' in line_cols else 'NULL'
    project_expr = 'l.project_id' if 'project_id' in line_cols else 'NULL'
    rows = conn.execute(
        'SELECT l.employee_id, e.employee_no, e.name, l.item_code, l.quantity, '
        '       l.unit, l.amount, l.source_type, l.source_id, '
        '       l.social_insurance_city, l.payroll_profile_code, '
        '       %s, %s '
        'FROM attendance_payroll_input_lines l '
        % (tec_expr, project_expr) +
        'LEFT JOIN employees e ON e.id = l.employee_id '
        '  AND e.tenant_id = l.tenant_id '
        'WHERE l.tenant_id = ? AND l.batch_id = ? '
        'ORDER BY l.employee_id, l.item_code',
        (tenant_id, batch_id),
    ).fetchall()

    # 批次级币种：同批多币种直接拒绝（不做换算，spec §3.1）；无声明不兜底（决策 D6）
    employee_ids = sorted({int(r[0]) for r in rows})
    currency = resolve_export_currency(conn, tenant_id, employee_ids,
                                       batch['period_end'], profile)

    external_codes = _external_item_codes(conn, tenant_id)
    unmapped = set()
    lines = []
    for r in rows:
        external_code = external_codes.get(r[3]) or r[3]
        if external_codes and r[3] not in external_codes:
            # 字典在但缺该内部码：外码回落内部码 + 告警（不阻断导出）
            unmapped.add(r[3])
        raw = (
            int(r[0]), r[1], r[2], r[3], external_code,
            _to_number(r[4]), r[5], _to_number(r[6]), currency,
            r[7], r[8], batch['period_start'], batch['period_end'],
            int(batch['version'] or 0), r[9], r[10],
            None,  # cost_center_code：平台暂无成本中心主数据
            r[11], r[12],
        )
        # 键集合唯一来源 = LINE_DTO_KEYS（导出方案列映射白名单同源派生）
        lines.append(dict(zip(LINE_DTO_KEYS, raw)))

    header = {
        'batch_id': int(batch_id),
        'version': int(batch['version'] or 0),
        'period_start': batch['period_start'],
        'period_end': batch['period_end'],
        'group_code': group_code,
        'org_code': org_code,
        'exported_at': batch['exported_at'],
        'currency': currency,
        # 外码来源（决策 §5 P1）：DICTIONARY = 工资项字典外码（缺失项见 warnings）；
        # INTERNAL_FALLBACK = 字典不可用（旧库），全量回落内部码
        'external_code_source': 'DICTIONARY' if external_codes else 'INTERNAL_FALLBACK',
    }
    if profile is not None:
        header.update({
            'profile_code': profile['code'],
            'target_system': profile['target_system'],
            'file_format': profile['file_format'],
        })
    if unmapped:
        header['warnings'] = [
            {'code': 'PAYROLL_ITEM_UNMAPPED', 'item_code': code}
            for code in sorted(unmapped)
        ]

    payload: Dict[str, Any] = {'header': header, 'lines': lines}
    if profile is not None:
        from meta.services.payroll_export_profile_service import render_payload
        payload = render_payload(payload, profile)
    return payload