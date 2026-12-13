# -*- coding: utf-8 -*-
"""HCM 薪资结果导入服务（B6 / P1-T2）。

依据: docs/specs/spec-hcm-payroll-result-payslip-2026-12-13.md §3.1 / §3.6 / §4.1

职责（只做结果承接，不做任何薪资计算；金额一律来自外部系统）:
  · import_payroll_result：校验入参 → 幂等替换明细 → 聚合回写批次汇总
  · import_payroll_result_handler：action_runtime 适配层（事务边界 + 回执信封）

约定:
  · 校验失败零写入：全部校验在 DELETE / INSERT 之前完成，事务由调用方负责。
  · 幂等键 (tenant_id, source_system, source_batch_no)：
      IMPORTED / RECONCILED → 同事务全量替换明细并回到 IMPORTED；
      PUBLISHED → PAYROLL_RESULT_IMMUTABLE；REVOKED → PAYROLL_RESULT_INVALID_STATE。
  · 汇总三列只由明细聚合写入；净额 = 应发 - 扣款，EMPLOYER_COST / STATISTIC 不进净额。
  · 规格 §3.6 未覆盖的「入参缺失 / 类型非法」统一用 PAYROLL_RESULT_INVALID_PAYLOAD（400 口径）。
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any, Dict, List, Optional

_ENTITY = 'payroll_result_batch'
_TABLE = 'payroll_result_batches'
_LINE_TABLE = 'payroll_result_lines'
_PERIOD_TABLE = 'payroll_periods'
_EMPLOYEE_TABLE = 'employees'
_CURRENCY_TABLE = 'currencies'

STATUS_IMPORTED = 'IMPORTED'
STATUS_RECONCILED = 'RECONCILED'
STATUS_PUBLISHED = 'PUBLISHED'
STATUS_REVOKED = 'REVOKED'

#: 可被重导覆盖的批次状态（PUBLISHED 冻结、REVOKED 需新批次号）
_REPLACEABLE_STATUSES = (STATUS_IMPORTED, STATUS_RECONCILED)

#: 汇总与明细聚合的容差（元，规格 §3.6）
TOTAL_TOLERANCE = 0.01

CODE_INVALID_PAYLOAD = 'PAYROLL_RESULT_INVALID_PAYLOAD'
CODE_INVALID_LINE = 'PAYROLL_RESULT_INVALID_LINE'
CODE_TOTAL_MISMATCH = 'PAYROLL_RESULT_TOTAL_MISMATCH'
CODE_MULTI_CURRENCY = 'PAYROLL_RESULT_MULTI_CURRENCY'
CODE_IMMUTABLE = 'PAYROLL_RESULT_IMMUTABLE'
CODE_INVALID_STATE = 'PAYROLL_RESULT_INVALID_STATE'
CODE_PERIOD_NOT_FOUND = 'PAYROLL_PERIOD_NOT_FOUND'
CODE_CURRENCY_NOT_FOUND = 'PAYROLL_CURRENCY_NOT_FOUND'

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
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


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
    if existing:
        batch_id = int(existing[0]['id'])
        code = str(existing[0]['code'])
        conn.execute(
            'UPDATE %s SET payroll_period_id = ?, attendance_payroll_input_id = ?, '
            'currency_id = ?, employee_count = ?, gross_total = ?, '
            'deduction_total = ?, net_total = ?, status = ?, imported_at = ?, '
            'source_file_hash = ?, reconcile_summary_json = NULL, '
            'override_reason = NULL, org_id = ?, updated_at = datetime(\'now\') '
            'WHERE tenant_id = ? AND id = ?' % _TABLE,
            (period_id, attendance_input_id, currency_id,
             aggregates['employee_count'], aggregates['gross'],
             aggregates['deduction'], aggregates['net'], STATUS_IMPORTED,
             imported_at, source_file_hash, org_id, tenant_id, batch_id))
        conn.execute('DELETE FROM %s WHERE tenant_id = ? AND batch_id = ?'
                     % _LINE_TABLE, (tenant_id, batch_id))
        replaced = True
    else:
        code = _next_batch_code(conn, tenant_id)
        cursor = conn.execute(
            'INSERT INTO %s (code, payroll_period_id, source_system, '
            'source_batch_no, attendance_payroll_input_id, currency_id, '
            'employee_count, gross_total, deduction_total, net_total, status, '
            'source_file_hash, imported_at, org_id, tenant_id, created_at, '
            'updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '
            'datetime(\'now\'), datetime(\'now\'))' % _TABLE,
            (code, period_id, source_system, source_batch_no,
             attendance_input_id, currency_id, aggregates['employee_count'],
             aggregates['gross'], aggregates['deduction'], aggregates['net'],
             STATUS_IMPORTED, source_file_hash, imported_at, org_id, tenant_id))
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