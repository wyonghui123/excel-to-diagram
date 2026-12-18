# -*- coding: utf-8 -*-
"""财务费控域公共工具（D14 / L1）。

依据: docs/specs/spec-finance-expense-control-2026-12-18.md §6 / §7
口径:
  · 所有服务接收平台 DataSource（SQLiteAdapter 等），同域内共享本模块的
    租户谓词、审计、outbox、金额舍入、汇率读取与取号门面封装；
  · 本模块不提交事务，事务边界由调用方（服务入口 / action handler / API）控制；
  · 不直连编号序列表，取号统一经 DocumentNumberService 门面。
"""
from __future__ import annotations

import json
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Optional

from meta.core.coercion import now_iso
from meta.core.event_outbox import emit_platform_event
from meta.core.tenant_context import current_tenant_id
from meta.core.tenant_sql_guard import apply_tenant_scope

TABLE_CATEGORY = 'expense_categories'
TABLE_POLICY = 'expense_policies'
TABLE_RULE = 'expense_policy_rules'
TABLE_CLAIM = 'expense_claims'
TABLE_LINE = 'expense_claim_lines'
TABLE_ALLOCATION = 'expense_claim_allocations'
TABLE_FINDING = 'expense_compliance_findings'
TABLE_PAYMENT = 'expense_payments'

#: §8.4 错误码 → HTTP 状态
ERROR_HTTP: Dict[str, int] = {
    'expense_claim_not_found': 404,
    'expense_policy_not_found': 404,
    'expense_line_not_found': 404,
    'expense_payment_not_found': 404,
    'expense_finding_not_found': 404,
    'expense_invalid_status_transition': 409,
    'expense_concurrent_modification': 409,
    'expense_line_required': 422,
    'expense_currency_mismatch': 422,
    'expense_fx_missing': 422,
    'expense_policy_blocked': 422,
    'expense_receipt_required': 422,
    'expense_allocation_sum_mismatch': 422,
    'expense_advance_insufficient': 409,
    'expense_advance_currency_mismatch': 422,
    'expense_card_transaction_matched': 409,
    'expense_payment_already_exists': 409,
    'expense_line_amount_conflict': 422,
    'expense_funding_source_required': 422,
    'expense_line_invalid_approved_amount': 422,
    'expense_budget_exceeded': 422,
    'expense_invoice_verification_failed': 422,
    'expense_advance_over_applied': 409,
    'expense_sod_violation': 403,
    'expense_assistant_write_forbidden': 403,
    'expense_permission_denied': 403,
    'expense_category_in_use': 409,
    'expense_policy_in_use': 409,
    'expense_policy_rule_in_use': 409,
    'expense_policy_invalid_state': 409,
    'expense_claim_not_editable': 409,
    'expense_finding_invalid_action': 422,
    'expense_finding_reason_required': 422,
    'expense_finding_block_cannot_waive': 422,
    'expense_payment_invalid_state': 409,
    'expense_payment_payee_invalid': 422,
    'expense_audit_open_findings': 422,
    'expense_validation_error': 422,
}


class ExpenseError(ValueError):
    """费控域业务错误（带机器可读 code / HTTP 状态 / 可选 data）。"""

    def __init__(self, code: str, message: str, http_status: Optional[int] = None,
                 data: Any = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = int(http_status or ERROR_HTTP.get(code, 422))
        self.data = data


def fail(code: str, message: str, http_status: Optional[int] = None,
         data: Any = None):
    raise ExpenseError(code, message, http_status, data)


def round_money(value: Any, places: int = 2) -> float:
    """ROUND_HALF_UP 舍入（避免 float banker's rounding）。"""
    try:
        dec = Decimal(str(value if value is not None else 0))
    except Exception:
        dec = Decimal('0')
    quant = Decimal('1').scaleb(-int(places or 2))
    return float(dec.quantize(quant, rounding=ROUND_HALF_UP))


def today_iso() -> str:
    return now_iso()[:10]


def actor_label(actor: Any) -> Optional[str]:
    if actor in (None, ''):
        return None
    if isinstance(actor, dict):
        for key in ('name', 'username', 'user_id', 'employee_id', 'id'):
            value = actor.get(key)
            if value not in (None, ''):
                return str(value)
        return None
    return str(actor)


def actor_id(actor: Any) -> Optional[int]:
    if actor in (None, ''):
        return None
    if isinstance(actor, dict):
        for key in ('user_id', 'employee_id', 'party_id', 'id'):
            value = actor.get(key)
            if value not in (None, ''):
                try:
                    return int(value)
                except (TypeError, ValueError):
                    return None
        return None
    try:
        return int(actor)
    except (TypeError, ValueError):
        return None


# ── 数据访问（租户谓词统一封装） ───────────────────────────────────────────
def table_exists(ds, table: str) -> bool:
    try:
        checker = getattr(ds, 'table_exists', None)
        if callable(checker):
            return bool(checker(table))
    except Exception:  # noqa: BLE001
        pass
    try:
        row = ds.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
            (table,)).fetchone()
        return bool(row)
    except Exception:  # noqa: BLE001
        return False


def has_column(ds, table: str, column: str) -> bool:
    if not table_exists(ds, table):
        return False
    try:
        getter = getattr(ds, 'get_table_columns', None)
        if callable(getter):
            cols = getter(table) or []
            names = [c.get('name') if isinstance(c, dict) else c for c in cols]
            if names:
                return column in names
    except Exception:  # noqa: BLE001
        pass
    try:
        rows = ds.execute('PRAGMA table_info(%s)' % table).fetchall()
        return any(row[1] == column for row in rows)
    except Exception:  # noqa: BLE001
        return False


def scoped(ds, sql: str, params: Any, table: str):
    scoped_sql, scoped_params = apply_tenant_scope(
        sql, list(params or []), table, data_source=ds)
    return scoped_sql, tuple(scoped_params)


def fetch_all(ds, sql: str, params: Any = (), table: str = '') -> List[Dict[str, Any]]:
    if table:
        sql, params = scoped(ds, sql, params, table)
    cursor = ds.execute(sql, tuple(params or ()))
    columns = [item[0] for item in (cursor.description or [])]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def fetch_one(ds, sql: str, params: Any = (), table: str = '') -> Optional[Dict[str, Any]]:
    rows = fetch_all(ds, sql, params, table)
    return rows[0] if rows else None


def insert_row(ds, table: str, data: Dict[str, Any]) -> int:
    values = {k: v for k, v in data.items() if v is not None or True}
    values.setdefault('tenant_id', current_tenant_id())
    if 'created_at' not in values and has_column(ds, table, 'created_at'):
        values['created_at'] = now_iso()
    if 'updated_at' not in values and has_column(ds, table, 'updated_at'):
        values['updated_at'] = now_iso()
    columns = ', '.join(values.keys())
    placeholders = ', '.join('?' for _ in values)
    sql, params = scoped(
        ds, 'INSERT INTO %s (%s) VALUES (%s)' % (table, columns, placeholders),
        list(values.values()), table)
    cursor = ds.execute(sql, params)
    return int(cursor.lastrowid)


def update_row(ds, table: str, row_id: int, data: Dict[str, Any],
               expected_version: Optional[int] = None,
               version_field: str = 'version') -> int:
    values = dict(data)
    if 'updated_at' not in values and has_column(ds, table, 'updated_at'):
        values['updated_at'] = now_iso()
    if not values:
        return 0
    assignments = ', '.join('%s = ?' % key for key in values)
    params = list(values.values()) + [int(row_id)]
    sql = 'UPDATE %s SET %s WHERE id = ?' % (table, assignments)
    if expected_version is not None and has_column(ds, table, version_field):
        sql += ' AND %s = ?' % version_field
        params.append(int(expected_version))
    sql, params = scoped(ds, sql, params, table)
    cursor = ds.execute(sql, params)
    return int(cursor.rowcount or 0)


def audit(ds, object_type: str, object_id: Any, action: str, *,
          before: Any = None, after: Any = None, actor: Any = None,
          reason: Optional[str] = None) -> None:
    if not table_exists(ds, 'audit_logs'):
        return
    try:
        ds.execute(
            'INSERT INTO audit_logs (log_category, log_level, object_type, '
            'object_id, action, old_value, new_value, user_id, created_at, '
            'reason_code, extra_data, tenant_id) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            ('business', 'INFO', object_type, int(object_id or 0), action,
             json.dumps(before, ensure_ascii=False, default=str)
             if before is not None else None,
             json.dumps(after, ensure_ascii=False, default=str)
             if after is not None else None,
             actor_id(actor), now_iso(), reason,
             json.dumps({'reason': reason}, ensure_ascii=False)
             if reason else None, current_tenant_id()))
    except Exception:  # noqa: BLE001 - 审计失败不阻断业务
        pass


def emit_event(ds, event_name: str, entity: str, entity_id: Any,
               payload: Dict[str, Any], dedupe_suffix: Any = None) -> None:
    try:
        emit_platform_event(ds, event_name, entity, entity_id,
                            payload=payload, dedupe_suffix=dedupe_suffix)
    except Exception:  # noqa: BLE001 - outbox 缺失不阻断业务
        pass


# ── 参数 / 币种 / 汇率 / 取号 ────────────────────────────────────────────
def get_param(ds, code: str, default: Any = None) -> Any:
    if not table_exists(ds, 'control_parameter_defs'):
        return default
    try:
        row = fetch_one(
            ds,
            'SELECT default_value, value_type FROM control_parameter_defs '
            'WHERE code = ? ORDER BY id LIMIT 1', (code,))
    except Exception:  # noqa: BLE001
        return default
    if not row or row.get('default_value') in (None, ''):
        return default
    value = row.get('default_value')
    value_type = (row.get('value_type') or '').lower()
    if value_type in ('int', 'integer'):
        try:
            return int(value)
        except (TypeError, ValueError):
            return default
    if value_type in ('number', 'decimal', 'float'):
        try:
            return float(value)
        except (TypeError, ValueError):
            return default
    if value_type == 'bool':
        return str(value).strip().lower() in ('1', 'true', 'yes', 'on')
    return value


def currency_places(ds, currency_id: Any) -> int:
    if currency_id in (None, ''):
        return 2
    if not table_exists(ds, 'currencies'):
        return 2
    row = fetch_one(
        ds, 'SELECT decimal_places FROM currencies WHERE id = ?',
        (int(currency_id),))
    if row and row.get('decimal_places') is not None:
        try:
            return int(row['decimal_places'])
        except (TypeError, ValueError):
            return 2
    return 2


def resolve_base_currency_id(ds) -> Optional[int]:
    code = get_param(ds, 'expense_base_currency_code', 'CNY') or 'CNY'
    if not table_exists(ds, 'currencies'):
        return None
    row = fetch_one(
        ds, 'SELECT id FROM currencies WHERE code = ? ORDER BY id LIMIT 1',
        (str(code),))
    return int(row['id']) if row else None


def fx_rate(ds, from_currency_id: Any, to_currency_id: Any,
            date_text: Optional[str] = None) -> Optional[float]:
    """按费用日期取有效汇率：直接汇率优先，缺失读侧取倒数；均无返回 None。"""
    if from_currency_id in (None, '') or to_currency_id in (None, ''):
        return None
    from_id, to_id = int(from_currency_id), int(to_currency_id)
    if from_id == to_id:
        return 1.0
    if not table_exists(ds, 'currency_rates'):
        return None
    as_of = (date_text or today_iso())[:10]

    def _lookup(src: int, dst: int) -> Optional[float]:
        try:
            row = fetch_one(
                ds,
                'SELECT rate FROM currency_rates WHERE currency_id = ? '
                'AND to_currency_id = ? AND valid_from <= ? '
                'ORDER BY valid_from DESC, id DESC LIMIT 1',
                (src, dst, as_of))
        except Exception:  # noqa: BLE001
            return None
        if row and row.get('rate') not in (None, 0):
            return float(row['rate'])
        return None

    direct = _lookup(from_id, to_id)
    if direct:
        return direct
    inverse = _lookup(to_id, from_id)
    if inverse:
        return round(1.0 / inverse, 10)
    return None


def allocate_document_number(ds, object_type: str, payload: Dict[str, Any],
                             fallback: Optional[str] = None) -> str:
    """统一经 DocumentNumberService 取号；失败回落调用方给定编号。"""
    try:
        from meta.core.models import registry
        from meta.core.yaml_loader import get_yaml_schema_dir, register_from_directory
        if object_type not in registry.get_all():
            register_from_directory(get_yaml_schema_dir())
    except Exception:  # noqa: BLE001
        pass
    number = None
    try:
        from meta.services.document_number_service import DocumentNumberService
        number = DocumentNumberService(ds).allocate_for(object_type, payload)
    except Exception:  # noqa: BLE001 - 序列缺失/未绑定 → 回落
        number = None
    if not number:
        number = fallback
    if not number:
        fail('expense_validation_error', '无法生成单据编号（缺少编号序列）', 422)
    return str(number)


def parse_json(value: Any, default: Any = None) -> Any:
    if value in (None, ''):
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except Exception:  # noqa: BLE001
        return default


def dumps_json(value: Any) -> Optional[str]:
    if value is None:
        return None
    return json.dumps(value, ensure_ascii=False, default=str)
