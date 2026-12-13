# -*- coding: utf-8 -*-
"""HCM 薪资结果承接服务（B6 / P1-T2 导入 + T3 对账 + T4 发布/撤销）。

依据: docs/specs/spec-hcm-payroll-result-payslip-2026-12-13.md §3.1 ~ §3.5 / §3.6 / §4.1

职责（只做结果承接，不做任何薪资计算；金额一律来自外部系统）:
  · import_payroll_result：校验入参 → 幂等替换明细 → 聚合回写批次汇总（T2）
  · reconcile_payroll_result：与 B1 导出批次逐项比对，差异即阻断发布（T3）
  · publish_payroll_result：同事务投影工资条快照 + 回填明细 payslip_id（T4）
  · revoke_payroll_result：工资条置 REVOKED（行保留，员工侧不可见）（T4）
  · 员工侧查询：list_employee_payslips / get_employee_payslip / group_payslip_lines
  · 对应 action_runtime handler：import / reconcile / publish / revoke

约定:
  · 校验失败零写入：全部校验在 DELETE / INSERT 之前完成，事务由调用方负责。
  · 幂等键 (tenant_id, source_system, source_batch_no)：
      IMPORTED / RECONCILED → 同事务全量替换明细并回到 IMPORTED；
      PUBLISHED → PAYROLL_RESULT_IMMUTABLE；REVOKED → PAYROLL_RESULT_INVALID_STATE。
  · 汇总三列只由明细聚合写入；净额 = 应发 - 扣款，EMPLOYER_COST / STATISTIC 不进净额。
  · 状态只经 YAML transitions 迁移：reimport(RECONCILED→IMPORTED) / reconcile(IMPORTED→RECONCILED)。
  · 规格 §3.6 未覆盖的「入参缺失 / 类型非法」统一用 PAYROLL_RESULT_INVALID_PAYLOAD（400 口径）。
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import datetime
from typing import Any, Dict, List, Optional

from meta.core.coercion import now_str
from meta.core.tolerance import KIND_AMOUNT, epsilon

_ENTITY = 'payroll_result_batch'
_TABLE = 'payroll_result_batches'
_LINE_TABLE = 'payroll_result_lines'
_PAYSLIP_TABLE = 'payslips'
_PERIOD_TABLE = 'payroll_periods'
_EMPLOYEE_TABLE = 'employees'
_CURRENCY_TABLE = 'currencies'

STATUS_IMPORTED = 'IMPORTED'
STATUS_RECONCILED = 'RECONCILED'
STATUS_PUBLISHED = 'PUBLISHED'
STATUS_REVOKED = 'REVOKED'

#: 可被重导覆盖的批次状态（PUBLISHED 冻结、REVOKED 需新批次号）
_REPLACEABLE_STATUSES = (STATUS_IMPORTED, STATUS_RECONCILED)

#: 汇总与明细聚合的容差（元，规格 §3.6）；单一真源派生，禁止内联字面量
TOTAL_TOLERANCE = float(epsilon(KIND_AMOUNT, 2, half=False))

CODE_INVALID_PAYLOAD = 'PAYROLL_RESULT_INVALID_PAYLOAD'
CODE_INVALID_LINE = 'PAYROLL_RESULT_INVALID_LINE'
CODE_TOTAL_MISMATCH = 'PAYROLL_RESULT_TOTAL_MISMATCH'
CODE_MULTI_CURRENCY = 'PAYROLL_RESULT_MULTI_CURRENCY'
CODE_IMMUTABLE = 'PAYROLL_RESULT_IMMUTABLE'
CODE_INVALID_STATE = 'PAYROLL_RESULT_INVALID_STATE'
CODE_PERIOD_NOT_FOUND = 'PAYROLL_PERIOD_NOT_FOUND'
CODE_CURRENCY_NOT_FOUND = 'PAYROLL_CURRENCY_NOT_FOUND'
CODE_RECONCILE_DIFF = 'PAYROLL_RESULT_RECONCILE_DIFF'
CODE_BASELINE_MISSING = 'PAYROLL_RESULT_BASELINE_MISSING'
CODE_NOT_RECONCILED = 'PAYROLL_RESULT_NOT_RECONCILED'
CODE_PERIOD_NOT_LOCKED = 'PAYROLL_PERIOD_NOT_LOCKED'
CODE_PAYSLIP_NOT_FOUND = 'PAYSLIP_NOT_FOUND'

#: 对账模式（规格 §3.2）：strict 有差异即阻断；warn 需 override_reason 放行
RECONCILE_STRICT = 'strict'
RECONCILE_WARN = 'warn'
RECONCILE_MODES = (RECONCILE_STRICT, RECONCILE_WARN)

#: 对账容差：金额 0.01 元 / 数量 0.0001（规格 §3.2）
AMOUNT_EPS = 0.01
QUANTITY_EPS = 0.0001
MAX_SAMPLES = 20

#: 与 payroll_target_system 枚举（v548 DDL CHECK）同源
SOURCE_SYSTEMS = frozenset({
    'GENERIC_CSV', 'SAP_HCM', 'WORKDAY', 'YONYOU', 'KINGDEE',
})

CATEGORY_EARNING = 'EARNING'
CATEGORY_DEDUCTION = 'DEDUCTION'
#: 与 payroll_item_category 枚举（v548 DDL CHECK）同源
CATEGORIES = frozenset({
    CATEGORY_EARNING, CATEGORY_DEDUCTION, 'EMPLOYER_COST', 'STATISTIC',
})

#: 与 payroll_line_unit 枚举（v548 DDL CHECK）同源
UNITS = frozenset({'MINUTE', 'HOUR', 'DAY', 'AMOUNT', 'PIECE'})


# ----------------------------------------------------------------------
# 基础工具
# ----------------------------------------------------------------------
def _now_text() -> str:
    return now_str()


def _rows(conn, sql: str, params: Any) -> List[Dict[str, Any]]:
    cursor = conn.execute(sql, params)
    names = [item[0] for item in (cursor.description or [])]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


def _in_clause(values: List[Any]) -> str:
    return ','.join('?' for _ in values)


def _as_number(value: Any) -> Optional[float]:
    """可转数字返回 float，否则 None（字符串空值视为 None）。"""
    if value in (None, ''):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _money(value: Any) -> float:
    return round(float(value or 0), 2)


def _differs(left: float, right: float) -> bool:
    return abs(_money(left) - _money(right)) > TOTAL_TOLERANCE + 1e-9


def _require_text(data: Mapping, key: str) -> str:
    value = str(data.get(key) or '').strip()
    if not value:
        raise ValueError('%s: %s 必填' % (CODE_INVALID_PAYLOAD, key))
    return value


def _resolve_period(conn, tenant_id: int, period_id: Any) -> Dict[str, Any]:
    rows = _rows(conn, 'SELECT * FROM %s WHERE tenant_id = ? AND id = ?'
                 % _PERIOD_TABLE, (tenant_id, period_id))
    if not rows:
        raise ValueError('%s: 薪资周期 %s 不存在' % (CODE_PERIOD_NOT_FOUND, period_id))
    return rows[0]


def _resolve_currency_code(conn, tenant_id: int, currency_id: Any) -> str:
    rows = _rows(conn, 'SELECT code FROM %s WHERE tenant_id = ? AND id = ?'
                 % _CURRENCY_TABLE, (tenant_id, currency_id))
    if not rows or not rows[0].get('code'):
        raise ValueError('%s: 币种 #%s 不存在' % (CODE_CURRENCY_NOT_FOUND, currency_id))
    return str(rows[0]['code'])


def _employee_map(conn, tenant_id: int, ids: List[int]) -> Dict[int, Dict[str, Any]]:
    if not ids:
        return {}
    rows = _rows(
        conn,
        'SELECT id, employee_no FROM %s WHERE tenant_id = ? AND id IN (%s)'
        % (_EMPLOYEE_TABLE, _in_clause(ids)),
        [tenant_id] + ids)
    return {int(row['id']): row for row in rows}


def _next_batch_code(conn, tenant_id: int) -> str:
    """平台生成批次编码：PRB-{YYYYMMDD}-{四位流水}（租户内唯一）。"""
    prefix = 'PRB-%s-' % datetime.now().strftime('%Y%m%d')
    rows = _rows(conn, 'SELECT code FROM %s WHERE tenant_id = ? AND code LIKE ?'
                 % _TABLE, (tenant_id, prefix + '%'))
    used = {str(row['code']) for row in rows}
    seq = len(used) + 1
    while ('%s%04d' % (prefix, seq)) in used:
        seq += 1
    return '%s%04d' % (prefix, seq)


# ----------------------------------------------------------------------
# 明细校验与归一
# ----------------------------------------------------------------------
def _normalize_line(raw: Mapping, fallback_lineno: int, currency_code: str,
                    employees: Dict[int, Dict[str, Any]]) -> Dict[str, Any]:
    """单行校验 + 归一；错误串一律带行号（规格 §3.6 INVALID_LINE）。"""
    lineno = int(raw.get('source_line_no') or fallback_lineno)

    def _fail(detail: str) -> None:
        raise ValueError('%s: 第 %d 行 %s' % (CODE_INVALID_LINE, lineno, detail))

    employee_id = _as_number(raw.get('employee_id'))
    if employee_id is None or int(employee_id) != employee_id:
        _fail('employee_id 非法')
    employee_id = int(employee_id)
    employee = employees.get(employee_id)
    if employee is None:
        _fail('员工 #%s 不存在' % employee_id)
    employee_no = str(raw.get('employee_no') or '').strip()
    if not employee_no:
        _fail('employee_no 必填')
    if employee_no != str(employee.get('employee_no') or '').strip():
        _fail('工号 %s 与员工档案 %s 不匹配'
              % (employee_no, employee.get('employee_no')))

    item_code = str(raw.get('item_code') or '').strip()
    if not item_code:
        _fail('item_code 必填')
    item_name = str(raw.get('item_name') or '').strip()
    if not item_name:
        _fail('item_name 必填')

    category = str(raw.get('category') or '').strip().upper()
    if category not in CATEGORIES:
        _fail('category %r 非法' % raw.get('category'))

    amount = _as_number(raw.get('amount'))
    if amount is None:
        _fail('amount 必须是数字')
    if amount <= 0:
        _fail('amount 必须为正数（当前 %s）' % amount)

    quantity = _as_number(raw.get('quantity'))
    if raw.get('quantity') not in (None, '') and quantity is None:
        _fail('quantity 必须是数字')

    unit = str(raw.get('unit') or '').strip().upper() or None
    if unit is not None and unit not in UNITS:
        _fail('unit %r 非法' % raw.get('unit'))

    line_currency = str(raw.get('currency') or '').strip().upper() or currency_code
    if line_currency != currency_code:
        raise ValueError('%s: 第 %d 行币种 %s 与批次币种 %s 不一致'
                         % (CODE_MULTI_CURRENCY, lineno, line_currency, currency_code))

    return {
        'employee_id': employee_id,
        'employee_no': employee_no,
        'item_code': item_code,
        'item_name': item_name,
        'category': category,
        'quantity': quantity,
        'unit': unit,
        'amount': _money(amount),
        'currency': line_currency,
        'cost_center_code': str(raw.get('cost_center_code') or '').strip() or None,
        'source_line_no': lineno,
    }


def _aggregate(lines: List[Dict[str, Any]]) -> Dict[str, Any]:
    gross = sum(line['amount'] for line in lines
                if line['category'] == CATEGORY_EARNING)
    deduction = sum(line['amount'] for line in lines
                    if line['category'] == CATEGORY_DEDUCTION)
    return {
        'employee_count': len({line['employee_id'] for line in lines}),
        'gross': _money(gross),
        'deduction': _money(deduction),
        'net': _money(gross - deduction),
    }


def _validate_total(total: Mapping, aggregates: Mapping) -> None:
    """来源汇总 vs 明细聚合：员工数与三项金额逐项比对（容差 0.01）。"""
    expected_count = _as_number(total.get('employee_count'))
    if expected_count is None or int(expected_count) != expected_count:
        raise ValueError('%s: total.employee_count 必须是整数' % CODE_INVALID_PAYLOAD)
    if int(expected_count) != aggregates['employee_count']:
        raise ValueError('%s: 员工数 来源 %s ≠ 明细 %s'
                         % (CODE_TOTAL_MISMATCH, int(expected_count),
                            aggregates['employee_count']))
    for key in ('gross', 'deduction', 'net'):
        source = _as_number(total.get(key))
        if source is None:
            raise ValueError('%s: total.%s 必须是数字' % (CODE_INVALID_PAYLOAD, key))
        if _differs(source, aggregates[key]):
            raise ValueError('%s: %s 来源 %.2f ≠ 明细聚合 %.2f'
                             % (CODE_TOTAL_MISMATCH, key, source, aggregates[key]))


# ----------------------------------------------------------------------
# 导入主流程
# ----------------------------------------------------------------------
def import_payroll_result(conn, tenant_id: int, payload: Mapping) -> Dict[str, Any]:
    """导入外部薪资结果（幂等：同来源批次全量替换明细）。

    Args:
        conn: 数据库连接（事务由调用方提交 / 回滚）。
        tenant_id: 租户 id。
        payload: 见规格 §3.1（payroll_period_id / source_system /
            source_batch_no / attendance_payroll_input_id? / currency_id /
            total{employee_count,gross,deduction,net} / lines[]）。

    Returns:
        {id, code, status, replaced, employee_count, gross_total,
         deduction_total, net_total, line_count}

    Raises:
        ValueError: PAYROLL_RESULT_INVALID_PAYLOAD / PAYROLL_RESULT_INVALID_LINE /
            PAYROLL_RESULT_MULTI_CURRENCY / PAYROLL_RESULT_TOTAL_MISMATCH /
            PAYROLL_RESULT_IMMUTABLE / PAYROLL_RESULT_INVALID_STATE /
            PAYROLL_PERIOD_NOT_FOUND / PAYROLL_CURRENCY_NOT_FOUND
    """
    if not isinstance(payload, Mapping):
        raise ValueError('%s: payload 必须是对象' % CODE_INVALID_PAYLOAD)

    # 1) 批次级必填与类型
    period_id = _as_number(payload.get('payroll_period_id'))
    if period_id is None or int(period_id) != period_id:
        raise ValueError('%s: payroll_period_id 必须是整数' % CODE_INVALID_PAYLOAD)
    period_id = int(period_id)

    source_system = _require_text(payload, 'source_system').upper()
    if source_system not in SOURCE_SYSTEMS:
        raise ValueError('%s: source_system %s 非法'
                         % (CODE_INVALID_PAYLOAD, source_system))
    source_batch_no = _require_text(payload, 'source_batch_no')

    currency_id = _as_number(payload.get('currency_id'))
    if currency_id is None or int(currency_id) != currency_id:
        raise ValueError('%s: currency_id 必须是整数' % CODE_INVALID_PAYLOAD)
    currency_id = int(currency_id)

    total = payload.get('total')
    if not isinstance(total, Mapping):
        raise ValueError('%s: total 必须是对象' % CODE_INVALID_PAYLOAD)
    raw_lines = payload.get('lines')
    if not isinstance(raw_lines, list) or not raw_lines:
        raise ValueError('%s: lines 必须是非空数组' % CODE_INVALID_PAYLOAD)

    # 2) 外键存在性（周期 / 币种）
    period = _resolve_period(conn, tenant_id, period_id)
    currency_code = _resolve_currency_code(conn, tenant_id, currency_id)

    attendance_input_id = payload.get('attendance_payroll_input_id')
    if attendance_input_id in (None, ''):
        attendance_input_id = None
    else:
        value = _as_number(attendance_input_id)
        if value is None or int(value) != value:
            raise ValueError('%s: attendance_payroll_input_id 必须是整数'
                             % CODE_INVALID_PAYLOAD)
        attendance_input_id = int(value)

    # 3) 明细校验（行级）
    employee_ids = []
    for raw in raw_lines:
        if not isinstance(raw, Mapping):
            raise ValueError('%s: lines 明细必须是对象' % CODE_INVALID_PAYLOAD)
        value = _as_number(raw.get('employee_id'))
        if value is not None and int(value) == value:
            employee_ids.append(int(value))
    employees = _employee_map(conn, tenant_id, sorted(set(employee_ids)))
    lines = [_normalize_line(raw, index + 1, currency_code, employees)
             for index, raw in enumerate(raw_lines)]

    # 4) 汇总二次校验（零写入）
    aggregates = _aggregate(lines)
    _validate_total(total, aggregates)

    # 5) 幂等：同来源批次的状态门禁
    existing = _rows(
        conn,
        'SELECT id, code, status FROM %s '
        'WHERE tenant_id = ? AND source_system = ? AND source_batch_no = ?'
        % _TABLE, (tenant_id, source_system, source_batch_no))
    replaced = False
    if existing:
        status = str(existing[0].get('status') or '').upper()
        if status == STATUS_PUBLISHED:
            raise ValueError('%s: 批次 %s 已发布，禁止重导'
                             % (CODE_IMMUTABLE, existing[0].get('code')))
        if status not in _REPLACEABLE_STATUSES:
            raise ValueError('%s: 批次 %s 状态 %s 不允许覆盖，请使用新批次号'
                             % (CODE_INVALID_STATE, existing[0].get('code'), status))

    imported_at = _now_text()
    source_file_hash = str(payload.get('source_file_hash') or '').strip() or None
    org_id = period.get('org_id')

    # 6) 落库：批次头 upsert + 明细先删后插（同一事务，由调用方提交）
    #    状态写入边界：新建走库默认值 IMPORTED；IMPORTED 重导无需改状态；
    #    RECONCILED 重导必须回到初始态 → 走 reimport 迁移（apply_state），不裸写 status。
    if existing:
        batch_id = int(existing[0]['id'])
        code = str(existing[0]['code'])
        status = str(existing[0].get('status') or '').upper()
        header = {
            'payroll_period_id': period_id,
            'attendance_payroll_input_id': attendance_input_id,
            'currency_id': currency_id,
            'employee_count': aggregates['employee_count'],
            'gross_total': aggregates['gross'],
            'deduction_total': aggregates['deduction'],
            'net_total': aggregates['net'],
            'imported_at': imported_at,
            'source_file_hash': source_file_hash,
            'reconcile_summary_json': None,
            'override_reason': None,
            'org_id': org_id,
        }
        if status == STATUS_RECONCILED:
            from meta.core.state_action import apply_state
            apply_state(conn, _ENTITY, _TABLE, 'reimport', batch_id,
                        extra_fields=header)
        else:
            conn.execute(
                'UPDATE %s SET payroll_period_id = ?, '
                'attendance_payroll_input_id = ?, currency_id = ?, '
                'employee_count = ?, gross_total = ?, deduction_total = ?, '
                'net_total = ?, imported_at = ?, source_file_hash = ?, '
                'reconcile_summary_json = NULL, override_reason = NULL, '
                'org_id = ?, updated_at = datetime(\'now\') '
                'WHERE tenant_id = ? AND id = ?' % _TABLE,
                (period_id, attendance_input_id, currency_id,
                 aggregates['employee_count'], aggregates['gross'],
                 aggregates['deduction'], aggregates['net'],
                 imported_at, source_file_hash, org_id, tenant_id, batch_id))
        conn.execute('DELETE FROM %s WHERE tenant_id = ? AND batch_id = ?'
                     % _LINE_TABLE, (tenant_id, batch_id))
        replaced = True
    else:
        code = _next_batch_code(conn, tenant_id)
        # status 列不写，由建表默认值落到 IMPORTED（YAML default 同源）
        cursor = conn.execute(
            'INSERT INTO %s (code, payroll_period_id, source_system, '
            'source_batch_no, attendance_payroll_input_id, currency_id, '
            'employee_count, gross_total, deduction_total, net_total, '
            'source_file_hash, imported_at, org_id, tenant_id, created_at, '
            'updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '
            'datetime(\'now\'), datetime(\'now\'))' % _TABLE,
            (code, period_id, source_system, source_batch_no,
             attendance_input_id, currency_id, aggregates['employee_count'],
             aggregates['gross'], aggregates['deduction'], aggregates['net'],
             source_file_hash, imported_at, org_id, tenant_id))
        batch_id = int(cursor.lastrowid)

    for line in lines:
        conn.execute(
            'INSERT INTO %s (batch_id, employee_id, employee_no, item_code, '
            'item_name, category, quantity, unit, amount, currency, '
            'cost_center_code, source_line_no, tenant_id, created_at, updated_at) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime(\'now\'), '
            'datetime(\'now\'))' % _LINE_TABLE,
            (batch_id, line['employee_id'], line['employee_no'], line['item_code'],
             line['item_name'], line['category'], line['quantity'], line['unit'],
             line['amount'], line['currency'], line['cost_center_code'],
             line['source_line_no'], tenant_id))

    return {
        'id': batch_id,
        'code': code,
        'status': STATUS_IMPORTED,
        'replaced': replaced,
        'employee_count': aggregates['employee_count'],
        'gross_total': aggregates['gross'],
        'deduction_total': aggregates['deduction'],
        'net_total': aggregates['net'],
        'line_count': len(lines),
    }


# ----------------------------------------------------------------------
# 对账（T3）：结果明细 vs B1 导出基线
# ----------------------------------------------------------------------
class PayrollReconcileDiff(ValueError):
    """strict 对账存在阻断级差异。

    差异摘要已按规格 §3.2 写入 reconcile_summary_json；调用方需先提交事务，
    再把本异常转成 PAYROLL_RESULT_RECONCILE_DIFF 失败信封。
    """

    def __init__(self, summary: Dict[str, Any]):
        self.code = CODE_RECONCILE_DIFF
        self.summary = summary
        counts = summary.get('counts') or {}
        super().__init__(
            '%s: %s 处差异（missing=%s / amount=%s / quantity=%s / duplicate=%s）'
            % (CODE_RECONCILE_DIFF, summary.get('blocking_total', 0),
               counts.get('missing', 0), counts.get('amount_mismatch', 0),
               counts.get('quantity_mismatch', 0), counts.get('duplicate', 0)))


def _sample(bucket: List[Dict[str, Any]], entry: Dict[str, Any]) -> None:
    if len(bucket) < MAX_SAMPLES:
        bucket.append(entry)


def _group_values(rows: List[Mapping]) -> Dict[str, Optional[float]]:
    """同键多行的合计：金额 / 数量各自求和（全空则为 None）。"""
    amount = None
    quantity = None
    for row in rows:
        value = _as_number(row.get('amount'))
        if value is not None:
            amount = (amount or 0.0) + value
        value = _as_number(row.get('quantity'))
        if value is not None:
            quantity = (quantity or 0.0) + value
    return {
        'amount': None if amount is None else round(amount, 2),
        'quantity': None if quantity is None else round(quantity, 4),
    }


def _group_mismatch(expected: Mapping[str, Optional[float]],
                    actual: Mapping[str, Optional[float]]) -> Optional[str]:
    """按基线口径比对：有金额比金额，否则比数量；返回 'amount'/'quantity'/None。"""
    if expected.get('amount') is not None:
        expected_amount = round(float(expected['amount']), 2)
        actual_amount = round(float(actual.get('amount') or 0), 2)
        if abs(expected_amount - actual_amount) > AMOUNT_EPS + 1e-9:
            return 'amount'
        return None
    if expected.get('quantity') is not None:
        expected_quantity = float(expected['quantity'])
        actual_quantity = float(actual.get('quantity') or 0)
        if abs(expected_quantity - actual_quantity) > QUANTITY_EPS + 1e-9:
            return 'quantity'
    return None


def _load_batch(conn, tenant_id: int, batch_id: Any) -> Dict[str, Any]:
    value = _as_number(batch_id)
    if value is None or int(value) != value:
        raise ValueError('%s: batch_id 必须是整数' % CODE_INVALID_PAYLOAD)
    rows = _rows(conn, 'SELECT * FROM %s WHERE tenant_id = ? AND id = ?'
                 % _TABLE, (tenant_id, int(value)))
    if not rows:
        raise ValueError('%s: 批次 #%s 不存在' % (CODE_INVALID_STATE, int(value)))
    return rows[0]


def _load_baseline(conn, tenant_id: int, input_id: Any) -> Optional[List[Dict[str, Any]]]:
    """B1 导出基线明细；无基线 / 未导出 / 明细为空均返回 None（按 BASELINE_MISSING 处理）。"""
    if input_id in (None, ''):
        return None
    headers = _rows(
        conn,
        'SELECT id, status FROM attendance_payroll_inputs WHERE tenant_id = ? AND id = ?',
        (tenant_id, int(input_id)))
    if not headers or str(headers[0].get('status') or '').upper() != 'EXPORTED':
        return None
    lines = _rows(
        conn,
        'SELECT employee_id, item_code, quantity, amount FROM '
        'attendance_payroll_input_lines WHERE tenant_id = ? AND batch_id = ?',
        (tenant_id, int(input_id)))
    return lines or None


def _load_whitelist(conn, tenant_id: int) -> Dict[str, str]:
    """对账白名单（数据驱动）：payroll_item.code → 考勤 item_code（source_item_code）。"""
    rows = _rows(
        conn,
        "SELECT code, source_item_code FROM payroll_items WHERE tenant_id = ? "
        "AND source_item_code IS NOT NULL AND source_item_code <> ''",
        (tenant_id,))
    return {str(row['code']): str(row['source_item_code'])
            for row in rows if row.get('code') and row.get('source_item_code')}


def _reconcile_summary(mode: str, baseline_input_id: Any,
                       baseline_rows: List[Dict[str, Any]],
                       result_rows: List[Dict[str, Any]],
                       whitelist: Mapping[str, str]) -> Dict[str, Any]:
    """逐键比对：missing / amount_mismatch / quantity_mismatch / duplicate / extra。"""
    counts = {'missing': 0, 'amount_mismatch': 0, 'quantity_mismatch': 0,
              'duplicate': 0, 'extra': 0}
    samples = {'missing': [], 'mismatch': [], 'duplicate': [], 'extra': []}

    baseline_map: Dict[tuple, List[Dict[str, Any]]] = {}
    for row in baseline_rows:
        key = (int(row['employee_id']), str(row['item_code']))
        baseline_map.setdefault(key, []).append(row)

    result_map: Dict[tuple, List[Dict[str, Any]]] = {}
    for row in result_rows:
        code = str(row.get('item_code') or '')
        source_item = whitelist.get(code)
        if source_item is None:
            counts['extra'] += 1
            _sample(samples['extra'], {
                'employee_id': row.get('employee_id'),
                'item_code': code,
                'reason': 'NOT_IN_WHITELIST',
            })
            continue
        key = (int(row['employee_id']), source_item)
        result_map.setdefault(key, []).append(row)

    for key, expected_rows in baseline_map.items():
        employee_id, item_code = key
        actual_rows = result_map.get(key) or []
        if not actual_rows:
            counts['missing'] += len(expected_rows)
            _sample(samples['missing'], {
                'employee_id': employee_id,
                'item_code': item_code,
                'expected': _group_values(expected_rows),
            })
            continue

        expected = _group_values(expected_rows)
        actual = _group_values(actual_rows)
        if len(actual_rows) > 1 and len(expected_rows) == 1:
            # 补发/追溯允许同键多行：合计相等视为合规拆分，否则按重复行阻断
            if _group_mismatch(expected, actual) is None:
                continue
            counts['duplicate'] += 1
            _sample(samples['duplicate'], {
                'employee_id': employee_id,
                'item_code': item_code,
                'expected': expected,
                'actual': actual,
                'rows': len(actual_rows),
            })
            continue

        mismatch = _group_mismatch(expected, actual)
        if mismatch == 'amount':
            counts['amount_mismatch'] += 1
            _sample(samples['mismatch'], {
                'employee_id': employee_id,
                'item_code': item_code,
                'field': 'amount',
                'expected': expected['amount'],
                'actual': actual['amount'],
            })
        elif mismatch == 'quantity':
            counts['quantity_mismatch'] += 1
            _sample(samples['mismatch'], {
                'employee_id': employee_id,
                'item_code': item_code,
                'field': 'quantity',
                'expected': expected['quantity'],
                'actual': actual['quantity'],
            })

    for key, actual_rows in result_map.items():
        if key in baseline_map:
            continue
        employee_id, item_code = key
        counts['extra'] += len(actual_rows)
        _sample(samples['extra'], {
            'employee_id': employee_id,
            'item_code': item_code,
            'actual': _group_values(actual_rows),
        })

    blocking = sum(counts[name] for name in
                   ('missing', 'amount_mismatch', 'quantity_mismatch', 'duplicate'))
    return {
        'mode': mode,
        'baseline_batch_id': baseline_input_id,
        'checked_keys': len(baseline_map),
        'blocking_total': blocking,
        'counts': counts,
        'samples': samples,
    }


def _dump_summary(summary: Mapping[str, Any]) -> str:
    return json.dumps(summary, ensure_ascii=False, sort_keys=True)


def reconcile_payroll_result(conn, tenant_id: int, batch_id: Any,
                             mode: str = RECONCILE_STRICT,
                             override_reason: Optional[str] = None) -> Dict[str, Any]:
    """对账：批次明细与 B1 导出基线逐员工逐工资项比对。

    Args:
        conn: 数据库连接（事务由调用方提交 / 回滚）。
        tenant_id: 租户 id。
        batch_id: 薪资结果批次 id。
        mode: strict（默认，差异即阻断）/ warn（需 override_reason 放行）。
        override_reason: warn 模式放行原因。

    Returns:
        {id, code, status, idempotent?, baseline_missing?, summary}

    Raises:
        PayrollReconcileDiff: strict 且存在阻断级差异（摘要已落库，需先提交事务）。
        ValueError: PAYROLL_RESULT_BASELINE_MISSING / PAYROLL_RESULT_INVALID_STATE /
            PAYROLL_RESULT_INVALID_PAYLOAD
    """
    mode = str(mode or RECONCILE_STRICT).strip().lower()
    if mode not in RECONCILE_MODES:
        raise ValueError('%s: mode 仅支持 strict / warn（当前 %s）'
                         % (CODE_INVALID_PAYLOAD, mode))
    reason = str(override_reason or '').strip() or None

    batch = _load_batch(conn, tenant_id, batch_id)
    status = str(batch.get('status') or '').upper()
    if status == STATUS_RECONCILED:
        try:
            summary = json.loads(batch.get('reconcile_summary_json') or '{}')
        except (TypeError, ValueError):
            summary = {}
        return {
            'id': int(batch['id']),
            'code': batch.get('code'),
            'status': STATUS_RECONCILED,
            'idempotent': True,
            'summary': summary,
        }
    if status != STATUS_IMPORTED:
        raise ValueError('%s: 批次 %s 状态 %s 不允许对账'
                         % (CODE_INVALID_STATE, batch.get('code'), status))

    baseline_input_id = batch.get('attendance_payroll_input_id')
    baseline_rows = _load_baseline(conn, tenant_id, baseline_input_id)
    whitelist = _load_whitelist(conn, tenant_id)
    baseline_missing = baseline_rows is None or not whitelist
    if baseline_missing:
        if mode == RECONCILE_WARN and reason:
            summary = {
                'mode': mode,
                'baseline_batch_id': baseline_input_id,
                'checked_keys': 0,
                'blocking_total': 0,
                'baseline_missing': True,
                'counts': {'missing': 0, 'amount_mismatch': 0,
                           'quantity_mismatch': 0, 'duplicate': 0, 'extra': 0},
                'samples': {'missing': [], 'mismatch': [],
                            'duplicate': [], 'extra': []},
            }
        else:
            raise ValueError(
                '%s: 批次 %s 缺少可用对账基线（需已导出的 '
                'attendance_payroll_input_id 且 payroll_item 映射非空）'
                % (CODE_BASELINE_MISSING, batch.get('code')))
    else:
        result_rows = _rows(
            conn,
            'SELECT employee_id, item_code, quantity, amount FROM %s '
            'WHERE tenant_id = ? AND batch_id = ?' % _LINE_TABLE,
            (tenant_id, int(batch['id'])))
        summary = _reconcile_summary(mode, baseline_input_id, baseline_rows,
                                     result_rows, whitelist)

    blocking = int(summary.get('blocking_total') or 0)
    if mode == RECONCILE_WARN and (blocking > 0 or baseline_missing) and not reason:
        raise ValueError('%s: warn 模式必须提供 override_reason'
                         % CODE_INVALID_PAYLOAD)
    if blocking > 0 and mode == RECONCILE_STRICT:
        # 规格 §3.2：只写差异摘要，不改状态；由调用方提交后返回差异信封
        conn.execute(
            'UPDATE %s SET reconcile_summary_json = ?, '
            'updated_at = datetime(\'now\') WHERE tenant_id = ? AND id = ?'
            % _TABLE, (_dump_summary(summary), tenant_id, int(batch['id'])))
        raise PayrollReconcileDiff(summary)

    extra = {'reconcile_summary_json': _dump_summary(summary)}
    if blocking > 0 or baseline_missing:
        extra['override_reason'] = reason
    from meta.core.state_action import apply_state
    apply_state(conn, _ENTITY, _TABLE, 'reconcile', int(batch['id']),
                extra_fields=extra)
    if blocking > 0 or baseline_missing:
        from meta.core.change_event_emitter import ChangeEventEmitter
        ChangeEventEmitter(conn, _ENTITY).emit(
            int(batch['id']), 'payroll_result.reconcile_override',
            {'status': (STATUS_IMPORTED, STATUS_RECONCILED),
             'override_reason': (None, reason)})

    return {
        'id': int(batch['id']),
        'code': batch.get('code'),
        'status': STATUS_RECONCILED,
        'baseline_missing': baseline_missing,
        'summary': summary,
    }


# ----------------------------------------------------------------------
# 发布 / 撤销（T4）：工资条快照投影 + 批次状态门禁
# ----------------------------------------------------------------------
#: 员工侧列表默认 / 最大条数（规格 §3.5：最近 12 期）
DEFAULT_PAYSLIP_LIMIT = 12
MAX_PAYSLIP_LIMIT = 50

#: 工资条对外字段（不含薪资明细与个人信息）
_PAYSLIP_PUBLIC_COLUMNS = ('id', 'period_code', 'period_start', 'period_end',
                           'gross_amount', 'deduction_amount', 'net_amount',
                           'currency', 'published_at')

#: 工资条明细分组（STATISTIC 不进工资条）
_LINE_GROUPS = {'EARNING': 'earnings', 'DEDUCTION': 'deductions',
                'EMPLOYER_COST': 'employer_costs'}


def _payslip_totals(conn, tenant_id: int, batch_id: int) -> List[Dict[str, Any]]:
    """按员工聚合结果明细：应发 = EARNING 合计，扣款 = DEDUCTION 合计。"""
    return _rows(
        conn,
        "SELECT employee_id, "
        "SUM(CASE WHEN category = 'EARNING' THEN amount ELSE 0 END) AS gross, "
        "SUM(CASE WHEN category = 'DEDUCTION' THEN amount ELSE 0 END) AS deduction "
        "FROM %s WHERE tenant_id = ? AND batch_id = ? "
        "GROUP BY employee_id ORDER BY employee_id" % _LINE_TABLE,
        (tenant_id, batch_id))


def _payslip_count(conn, tenant_id: int, batch_id: int) -> int:
    row = conn.execute(
        'SELECT COUNT(*) FROM %s WHERE tenant_id = ? AND batch_id = ?'
        % _PAYSLIP_TABLE, (tenant_id, batch_id)).fetchone()
    return int(row[0] if row else 0)


def publish_payroll_result(conn, tenant_id: int, batch_id: Any) -> Dict[str, Any]:
    """发布：RECONCILED → PUBLISHED，同事务投影工资条快照并回填明细 payslip_id。

    前置（规格 §3.3）：批次已对账、薪资周期非 OPEN、快照逐分等于明细聚合。
    已发布重复调用直接返回现状（幂等）。

    Raises:
        ValueError: PAYROLL_RESULT_NOT_RECONCILED / PAYROLL_PERIOD_NOT_LOCKED /
            PAYROLL_RESULT_TOTAL_MISMATCH / PAYROLL_RESULT_INVALID_STATE
    """
    batch = _load_batch(conn, tenant_id, batch_id)
    batch_id = int(batch['id'])
    code = batch.get('code')
    status = str(batch.get('status') or '').upper()
    if status == STATUS_PUBLISHED:
        return {
            'id': batch_id, 'code': code, 'status': STATUS_PUBLISHED,
            'idempotent': True,
            'employee_count': int(batch.get('employee_count') or 0),
            'net_total': _money(batch.get('net_total')),
            'payslip_count': _payslip_count(conn, tenant_id, batch_id),
            'published_at': batch.get('published_at'),
        }
    if status != STATUS_RECONCILED:
        raise ValueError('%s: 批次 %s 状态 %s 不允许发布（需 RECONCILED）'
                         % (CODE_NOT_RECONCILED, code, status))

    period = _resolve_period(conn, tenant_id, batch.get('payroll_period_id'))
    if str(period.get('status') or '').upper() == 'OPEN':
        raise ValueError('%s: 薪资周期 %s 仍为 OPEN，锁定后才能发布'
                         % (CODE_PERIOD_NOT_LOCKED, period.get('period_code')))

    totals = _payslip_totals(conn, tenant_id, batch_id)
    if not totals:
        raise ValueError('%s: 批次 %s 无明细，无法生成工资条'
                         % (CODE_TOTAL_MISMATCH, code))
    gross = _money(sum(float(row['gross'] or 0) for row in totals))
    deduction = _money(sum(float(row['deduction'] or 0) for row in totals))
    net = _money(gross - deduction)
    if (len(totals) != int(batch.get('employee_count') or 0)
            or _differs(gross, batch.get('gross_total'))
            or _differs(deduction, batch.get('deduction_total'))
            or _differs(net, batch.get('net_total'))):
        raise ValueError(
            '%s: 工资条快照与批次汇总不一致（%s 人 / 应发 %s / 扣款 %s / 实发 %s）'
            % (CODE_TOTAL_MISMATCH, len(totals), gross, deduction, net))

    currency = _resolve_currency_code(conn, tenant_id, batch.get('currency_id'))
    now = _now_text()
    for row in totals:
        employee_id = int(row['employee_id'])
        emp_gross = _money(row['gross'])
        emp_deduction = _money(row['deduction'])
        # status 走 DDL 默认 PUBLISHED（发布快照即为可见态）
        cursor = conn.execute(
            'INSERT INTO %s (batch_id, employee_id, period_code, period_start, '
            'period_end, currency, gross_amount, deduction_amount, net_amount, '
            'published_at, org_id, created_at, updated_at, tenant_id) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)' % _PAYSLIP_TABLE,
            (batch_id, employee_id, period.get('period_code'),
             period.get('period_start'), period.get('period_end'), currency,
             emp_gross, emp_deduction, _money(emp_gross - emp_deduction),
             now, batch.get('org_id'), now, now, tenant_id))
        conn.execute(
            'UPDATE %s SET payslip_id = ?, updated_at = ? '
            'WHERE tenant_id = ? AND batch_id = ? AND employee_id = ?'
            % _LINE_TABLE,
            (cursor.lastrowid, now, tenant_id, batch_id, employee_id))

    from meta.core.state_action import apply_state
    apply_state(conn, _ENTITY, _TABLE, 'publish', batch_id,
                extra_fields={'published_at': now})
    from meta.core.change_event_emitter import ChangeEventEmitter
    ChangeEventEmitter(conn, _ENTITY).emit(
        batch_id, 'payroll_result.published',
        {'status': (STATUS_RECONCILED, STATUS_PUBLISHED),
         'employee_count': (int(batch.get('employee_count') or 0), len(totals)),
         'net_total': (_money(batch.get('net_total')), net)})

    return {
        'id': batch_id, 'code': code, 'status': STATUS_PUBLISHED,
        'employee_count': len(totals),
        'gross_total': gross, 'deduction_total': deduction, 'net_total': net,
        'payslip_count': len(totals),
        'published_at': now,
    }


def revoke_payroll_result(conn, tenant_id: int, batch_id: Any,
                          reason: Optional[str] = None) -> Dict[str, Any]:
    """撤销：PUBLISHED → REVOKED，工资条同事务置 REVOKED（行保留，员工侧不可见）。

    Args:
        reason: 撤销原因（必填，≤200 字；写 change_event，不覆盖对账放行原因）。

    Raises:
        ValueError: PAYROLL_RESULT_INVALID_PAYLOAD（原因缺失/超长）/
            PAYROLL_RESULT_INVALID_STATE（非 PUBLISHED）/
            PAYROLL_RESULT_INVALID_STATE（批次不存在）
    """
    text = str(reason or '').strip()
    if not text:
        raise ValueError('%s: 撤销原因必填' % CODE_INVALID_PAYLOAD)
    if len(text) > 200:
        raise ValueError('%s: 撤销原因不能超过 200 字' % CODE_INVALID_PAYLOAD)

    batch = _load_batch(conn, tenant_id, batch_id)
    batch_id = int(batch['id'])
    code = batch.get('code')
    status = str(batch.get('status') or '').upper()
    if status == STATUS_REVOKED:
        return {
            'id': batch_id, 'code': code, 'status': STATUS_REVOKED,
            'idempotent': True,
            'payslip_count': _payslip_count(conn, tenant_id, batch_id),
        }
    if status != STATUS_PUBLISHED:
        raise ValueError('%s: 批次 %s 状态 %s 不允许撤销（需 PUBLISHED）'
                         % (CODE_INVALID_STATE, code, status))

    # 工资条无独立状态机（规格 §10.3 F-1）：撤销是唯一投影写回点
    cursor = conn.execute(
        'UPDATE %s SET status = ?, updated_at = ? '
        'WHERE tenant_id = ? AND batch_id = ? AND status = ?'
        % _PAYSLIP_TABLE,
        (STATUS_REVOKED, _now_text(), tenant_id, batch_id, STATUS_PUBLISHED))
    affected = int(cursor.rowcount or 0)

    from meta.core.state_action import apply_state
    apply_state(conn, _ENTITY, _TABLE, 'revoke', batch_id)
    from meta.core.change_event_emitter import ChangeEventEmitter
    ChangeEventEmitter(conn, _ENTITY).emit(
        batch_id, 'payroll_result.revoked',
        {'status': (STATUS_PUBLISHED, STATUS_REVOKED),
         'reason': (None, text),
         'payslip_count': (affected, affected)})

    return {
        'id': batch_id, 'code': code, 'status': STATUS_REVOKED,
        'payslip_count': affected,
    }


# ----------------------------------------------------------------------
# 员工侧查询（T4 服务层；HTTP 端点见 T5）
# ----------------------------------------------------------------------
def _emit_payslip_viewed(conn, employee_id: int, payslip_id: int,
                         origin: str) -> None:
    """读路径埋点（规格 §5）：只记 employee / payslip id 与入口，不记金额。"""
    from meta.core.change_event_emitter import ChangeEventEmitter
    ChangeEventEmitter(conn, 'payslip').emit(
        int(payslip_id), 'payslip.viewed',
        {'employee_id': (None, int(employee_id)),
         'origin': (None, origin)})


def list_employee_payslips(conn, tenant_id: int, employee_id: Any,
                           limit: Any = DEFAULT_PAYSLIP_LIMIT) -> Dict[str, Any]:
    """员工工资条列表（最近 N 期，默认 12）：只返回 PUBLISHED。"""
    employee = _as_number(employee_id)
    if employee is None:
        raise ValueError('%s: employee_id 必填' % CODE_INVALID_PAYLOAD)
    size = _as_number(limit)
    size = int(size) if size is not None else DEFAULT_PAYSLIP_LIMIT
    size = max(1, min(size, MAX_PAYSLIP_LIMIT))
    rows = _rows(
        conn,
        'SELECT %s FROM %s WHERE tenant_id = ? AND employee_id = ? '
        "AND status = 'PUBLISHED' ORDER BY period_start DESC, id DESC LIMIT ?"
        % (', '.join(_PAYSLIP_PUBLIC_COLUMNS), _PAYSLIP_TABLE),
        (tenant_id, int(employee), size))
    total = conn.execute(
        'SELECT COUNT(*) FROM %s WHERE tenant_id = ? AND employee_id = ? '
        "AND status = 'PUBLISHED'" % _PAYSLIP_TABLE,
        (tenant_id, int(employee))).fetchone()[0]
    for row in rows:
        _emit_payslip_viewed(conn, int(employee), int(row['id']), 'list')
    return {'items': rows, 'total': int(total or 0)}


def group_payslip_lines(conn, tenant_id: int, payslip_id: Any) -> Dict[str, Any]:
    """工资条明细分组：应发 / 扣款 / 单位成本（不含 STATISTIC）。"""
    value = _as_number(payslip_id)
    if value is None:
        raise ValueError('%s: payslip_id 必填' % CODE_INVALID_PAYLOAD)
    rows = _rows(
        conn,
        'SELECT item_name, category, quantity, unit, amount FROM %s '
        'WHERE tenant_id = ? AND payslip_id = ? ORDER BY category, id'
        % _LINE_TABLE,
        (tenant_id, int(value)))
    groups: Dict[str, List[Dict[str, Any]]] = {
        'earnings': [], 'deductions': [], 'employer_costs': []}
    for row in rows:
        bucket = _LINE_GROUPS.get(str(row.get('category') or ''))
        if bucket is None:
            continue  # STATISTIC 不进工资条
        groups[bucket].append({
            'item_name': row.get('item_name'),
            'quantity': row.get('quantity'),
            'unit': row.get('unit'),
            'amount': _money(row.get('amount')),
        })
    return groups


def get_employee_payslip(conn, tenant_id: int, employee_id: Any,
                         payslip_id: Any) -> Dict[str, Any]:
    """员工查询本人工资条；非本人 / 已撤销 / 不存在统一 PAYSLIP_NOT_FOUND。"""
    employee = _as_number(employee_id)
    payslip = _as_number(payslip_id)
    if employee is None or payslip is None:
        raise ValueError('%s: employee_id / payslip_id 必填'
                         % CODE_INVALID_PAYLOAD)
    rows = _rows(
        conn,
        'SELECT %s FROM %s WHERE tenant_id = ? AND employee_id = ? AND id = ? '
        "AND status = 'PUBLISHED'"
        % (', '.join(_PAYSLIP_PUBLIC_COLUMNS), _PAYSLIP_TABLE),
        (tenant_id, int(employee), int(payslip)))
    if not rows:
        raise ValueError('%s: 工资条 #%s 不存在或不可见'
                         % (CODE_PAYSLIP_NOT_FOUND, int(payslip)))
    # 详情与 PDF 下载共用本函数，统一记 detail 入口
    _emit_payslip_viewed(conn, int(employee), int(payslip), 'detail')
    return {
        'payslip': rows[0],
        'groups': group_payslip_lines(conn, tenant_id, int(payslip)),
    }


# ----------------------------------------------------------------------
# action_runtime 适配层（与 B1 payroll_batch_export_handler 同一模式）
# ----------------------------------------------------------------------
def _data_source():
    from meta.core.datasource import get_data_source
    from meta.core.db_path import get_meta_db_path
    return get_data_source('sqlite', database=get_meta_db_path())


def _run_in_transaction(work):
    ds = _data_source()
    ds.begin_transaction()
    try:
        result = work(ds)
        ds.commit()
        return result
    except Exception:
        ds.rollback()
        raise


def _tenant_id() -> int:
    from meta.core.tenant_context import current_tenant_id
    return int(current_tenant_id())


def import_payroll_result_handler(params, context=None):
    """导入薪资结果动作：入参 `{payload: {...}}`，整批一个事务。"""
    from meta.core.action_kernel import failure_from_exception, success
    try:
        tenant_id = _tenant_id()
        body = params or {}
        payload = body.get('payload') if isinstance(body, Mapping) else None
        if payload is None:
            payload = body
        result = _run_in_transaction(
            lambda ds: import_payroll_result(ds, tenant_id, payload))
        return success(dict(result), '薪资结果已导入')
    except Exception as exc:  # noqa: BLE001 - 动作统一转失败信封
        return failure_from_exception(exc, 'PAYROLL_RESULT_IMPORT_FAILED')


def _record_id(params: Mapping) -> int:
    for key in ('id', 'payroll_result_batch_id', 'record_id'):
        value = params.get(key)
        if value in (None, ''):
            continue
        number = _as_number(value)
        if number is not None and int(number) == number:
            return int(number)
    raise ValueError('%s: 缺少目标批次 ID' % CODE_INVALID_PAYLOAD)


def reconcile_payroll_result_handler(params, context=None):
    """对账动作：入参 `{id, mode?: strict|warn, override_reason?}`。

    strict 差异路径按规格保留 reconcile_summary_json：先提交事务再返回失败信封。
    """
    from meta.core.action_kernel import failure, failure_from_exception, success
    try:
        tenant_id = _tenant_id()
        body = params or {}
        merged: Dict[str, Any] = {}
        nested = body.get('payload') if isinstance(body, Mapping) else None
        if isinstance(nested, Mapping):
            merged.update(nested)
        if isinstance(body, Mapping):
            merged.update({key: value for key, value in body.items()
                           if key != 'payload' and value is not None})
        batch_id = _record_id(merged)

        ds = _data_source()
        ds.begin_transaction()
        try:
            result = reconcile_payroll_result(
                ds, tenant_id, batch_id,
                merged.get('mode') or RECONCILE_STRICT,
                merged.get('override_reason'))
        except PayrollReconcileDiff as exc:
            ds.commit()
            return failure(str(exc), exc.code, data=exc.summary)
        except Exception:
            ds.rollback()
            raise
        ds.commit()
        return success(dict(result), '对账完成')
    except Exception as exc:  # noqa: BLE001 - 动作统一转失败信封
        return failure_from_exception(exc, 'PAYROLL_RESULT_RECONCILE_FAILED')


def _merge_params(params: Mapping) -> Dict[str, Any]:
    """动作入参合并：可嵌套在 `payload` 内，顶层非空值优先。"""
    body = params or {}
    merged: Dict[str, Any] = {}
    nested = body.get('payload') if isinstance(body, Mapping) else None
    if isinstance(nested, Mapping):
        merged.update(nested)
    if isinstance(body, Mapping):
        merged.update({key: value for key, value in body.items()
                       if key != 'payload' and value is not None})
    return merged


def publish_payroll_result_handler(params, context=None):
    """发布动作：入参 `{id}`；同事务生成工资条快照并推进 PUBLISHED。"""
    from meta.core.action_kernel import failure_from_exception, success
    try:
        tenant_id = _tenant_id()
        batch_id = _record_id(_merge_params(params))
        result = _run_in_transaction(
            lambda ds: publish_payroll_result(ds, tenant_id, batch_id))
        return success(dict(result), '薪资结果已发布')
    except Exception as exc:  # noqa: BLE001 - 动作统一转失败信封
        return failure_from_exception(exc, 'PAYROLL_RESULT_PUBLISH_FAILED')


def revoke_payroll_result_handler(params, context=None):
    """撤销动作：入参 `{id, reason}`；原因必填，工资条同事务置 REVOKED。"""
    from meta.core.action_kernel import failure_from_exception, success
    try:
        tenant_id = _tenant_id()
        merged = _merge_params(params)
        batch_id = _record_id(merged)
        reason = merged.get('reason') or merged.get('revoke_reason')
        result = _run_in_transaction(
            lambda ds: revoke_payroll_result(ds, tenant_id, batch_id, reason))
        return success(dict(result), '薪资结果已撤销')
    except Exception as exc:  # noqa: BLE001 - 动作统一转失败信封
        return failure_from_exception(exc, 'PAYROLL_RESULT_REVOKE_FAILED')