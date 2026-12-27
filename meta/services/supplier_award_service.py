# -*- coding: utf-8 -*-
"""供应商授标服务：行级拆分授标 + 价格事实回写 + PO 草稿。

依据: spec.md §6.4（实现契约）
      docs/specs/spec-supplier-sourcing-object-model-2026-11-20.md v1.2

口径:
  · 授标真源 = `supplier_response_lines.award_status / awarded_qty / award_reason`，
    不落任何缓存列；谈判行完成度由 `SUM(awarded_qty)` 派生；
  · 前置：谈判 `evaluating`；`award_outcome ∈ po/price_only/contract` 且与头一致；
  · `allow_over_award=0` 时同一谈判行累计授标不得超过行数量；
  · 价格事实写回 `rate_tables(type='quotation')` + `rate_records`，按
    `source_negotiation_id + supplier_party_id` 幂等定位，重复授标不产生重复记录；
  · PO 草稿按供应商分组；`NumberSequenceEngine` 拒绝事务内取号，
    故 order_no 在开事务前统一分配。
"""

import json
from datetime import date, timedelta
from typing import Any, Dict, List, Optional

from meta.services.audit_service import write_business_audit
from meta.core.meta_repository import MetaRepository
from meta.core.number_sequence_engine import NumberSequenceEngine
from meta.core.state_action import apply_state
from meta.core.transition_service import TransitionConflict, TransitionService
from meta.core.tenant_context import current_tenant_id
from meta.services.supplier_compare_service import (
    DEFAULT_FX_RATE_TYPE,
    _fx_rate,
    _uom_factor,
)
from meta.services.supplier_negotiation_service import (
    NEGOTIATION_LINE_TABLE,
    RESPONSE_LINE_TABLE,
    RESPONSE_TABLE,
    SupplierSourcingError,
    _first,
    _inserted_id,
    _load,
    _now_text,
    _transaction,
    effective_responses,
    line_awarded_qty,
)
from meta.core.coercion import today_str

NEGOTIATION_AUDIT_OBJECT_TYPE = 'supplier_negotiation'
RESPONSE_LINE_AUDIT_OBJECT_TYPE = 'supplier_response_line'

#: 授标产出模式
AWARD_OUTCOMES = ('po', 'price_only', 'contract')

#: 不改写响应头状态的状态（已退出竞争）
FROZEN_RESPONSE_STATUSES = ('withdrawn', 'disqualified', 'expired')

#: 允许超出授标的误差
_QTY_TOLERANCE = 1e-9

_PO_SEQUENCE_SQL = (
    'SELECT seq.code, seq.pattern, seq.scope_fields, seq.date_field, '
    '       seq.start_value, seq.on_exhaust '
    '  FROM number_sequences seq '
    '  JOIN type_definitions t ON t.number_sequence_id = seq.id AND t.tenant_id = seq.tenant_id '
    " WHERE t.scope_bo = 'purchase_order' AND t.level = 'header' "
    "   AND t.status = 'active' AND seq.tenant_id = ? "
    " ORDER BY (CASE WHEN t.code = 'PO_STD' THEN 0 ELSE 1 END), t.id LIMIT 1")

_CONTRACT_SEQUENCE_SQL = (
    'SELECT seq.code, seq.pattern, seq.scope_fields, seq.date_field, '
    '       seq.start_value, seq.on_exhaust '
    '  FROM number_sequences seq '
    '  JOIN type_definitions t ON t.number_sequence_id = seq.id AND t.tenant_id = seq.tenant_id '
    " WHERE t.scope_bo = 'purchase_contract' AND t.level = 'header' "
    "   AND t.status = 'active' AND seq.tenant_id = ? "
    " ORDER BY (CASE WHEN t.code = 'PC' THEN 0 ELSE 1 END), t.id LIMIT 1")


def _number(value: Any) -> Optional[float]:
    if value in (None, ''):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _currency_code(ds, currency_id: Any) -> Optional[str]:
    """币种 id → code；主数据缺失时返回 None。"""
    if currency_id in (None, ''):
        return None
    row = _first(ds, 'SELECT code FROM currencies WHERE id = ? AND tenant_id = ?',
                 [currency_id, current_tenant_id()])
    return row.get('code') if row else None


def _control_parameter(ds, code: str, default: Any = None) -> Any:
    """读取控制参数；缺失定义 / 表时回落默认值。"""
    try:
        from meta.services.control_parameter_service import (
            ControlParameterResolver,
        )
        value = ControlParameterResolver(ds).resolve(code, {})
    except Exception:  # noqa: BLE001 - 参数缺失不应阻断授标
        return default
    return default if value is None else value


def _is_expired(valid_to: Any, on_date: str) -> bool:
    """报价有效期是否已过（空值视为长期有效）。"""
    if valid_to in (None, ''):
        return False
    try:
        return str(valid_to)[:10] < on_date
    except (TypeError, ValueError):
        return False


def _resolve_tax_rate(ds, tax_code_id: Any, on_date: str) -> Optional[float]:
    """按税码取当前生效税率（%）；无税码 / 无税率返回 None（B1-2 委托唯一解析器）。"""
    if tax_code_id in (None, ''):
        return None
    from meta.core.tax_rate_resolver import resolve_tax_rate
    try:
        row = resolve_tax_rate(ds, tax_code_id, on_date)
    except Exception:  # noqa: BLE001 - 税率表缺失按无税处理
        return None
    if not row:
        return None
    try:
        return float(row.get('rate_percent'))
    except (TypeError, ValueError):
        return None


def _amounts(qty: float, unit_price: float,
             tax_rate_percent: Optional[float]) -> Dict[str, float]:
    """按行重算 net / tax / gross。"""
    net = qty * unit_price
    tax = net * tax_rate_percent / 100.0 if tax_rate_percent else 0.0
    return {'net': net, 'tax': tax, 'gross': net + tax}


# ---------------------------------------------------------------------------
# 取号（必须在业务事务外）
# ---------------------------------------------------------------------------

def _allocate_po_numbers(ds, supplier_ids: List[Any]) -> Dict[int, str]:
    """为一组供应商各分配一个 PO 号；序列缺失抛错（不静默生成假号）。"""
    rows = ds.query(_PO_SEQUENCE_SQL, [current_tenant_id()])
    if not rows:
        raise SupplierSourcingError(
            'PO_SEQUENCE_MISSING',
            '未找到采购订单编号序列绑定（type_definitions / number_sequences）',
            hint='请确认 PO_STD 单据类型已绑定编号序列', status_code=500)
    config = dict(rows[0])
    engine = NumberSequenceEngine(ds)
    order_date = today_str()
    numbers: Dict[int, str] = {}
    for supplier_id in supplier_ids:
        numbers[int(supplier_id)] = engine.allocate(
            config, {}, {'order_date': order_date})
    return numbers


def _allocate_contract_numbers(ds, supplier_ids: List[Any]) -> Dict[int, str]:
    """为一组供应商各分配一个合同号；PC 序列缺失抛错。"""
    rows = ds.query(_CONTRACT_SEQUENCE_SQL, [current_tenant_id()])
    if not rows:
        raise SupplierSourcingError(
            'CONTRACT_SEQUENCE_MISSING',
            '未找到采购合同编号序列绑定（type_definitions / number_sequences）',
            hint='请确认 PC 合同类型已绑定编号序列（v288 种子）', status_code=400)
    config = dict(rows[0])
    engine = NumberSequenceEngine(ds)
    contract_date = today_str()
    numbers: Dict[int, str] = {}
    for supplier_id in supplier_ids:
        numbers[int(supplier_id)] = engine.allocate(
            config, {}, {'contract_date': contract_date})
    return numbers


# ---------------------------------------------------------------------------
# 授标
# ---------------------------------------------------------------------------

def _load_response_rows(ds, response_line_ids: List[int]) -> Dict[int, Dict[str, Any]]:
    if not response_line_ids:
        return {}
    placeholders = ', '.join('?' * len(response_line_ids))
    rows = ds.query(
        'SELECT l.*, r.negotiation_id AS negotiation_id, '
        '       r.supplier_party_id AS supplier_party_id, '
        '       r.status AS response_status, r.response_no AS response_no, '
        '       r.currency_id AS response_currency_id, '
        '       r.payment_term_id AS response_payment_term_id, '
        '       r.incoterm_code AS response_incoterm_code, '
        '       r.valid_from AS response_valid_from, '
        '       r.valid_to AS response_valid_to '
        '  FROM {0} l JOIN {1} r ON r.id = l.response_id '
        ' WHERE l.id IN ({2}) AND l.tenant_id = ?'.format(
            RESPONSE_LINE_TABLE, RESPONSE_TABLE, placeholders),
        response_line_ids + [current_tenant_id()])
    return {int(row['id']): row for row in rows}


def _load_negotiation_lines(ds, negotiation_id: Any) -> Dict[int, Dict[str, Any]]:
    rows = ds.query(
        'SELECT * FROM {0} WHERE negotiation_id = ? AND tenant_id = ?'.format(
            NEGOTIATION_LINE_TABLE), [negotiation_id, current_tenant_id()])
    return {int(row['id']): row for row in rows}


def _existing_awarded_on_rows(ds, response_line_ids: List[int]) -> Dict[int, float]:
    """查询这些响应行当前已记录（award_status='awarded'）的授标量。"""
    if not response_line_ids:
        return {}
    placeholders = ', '.join('?' * len(response_line_ids))
    rows = ds.query(
        'SELECT id, awarded_qty FROM {0} '
        " WHERE award_status = 'awarded' AND id IN ({1}) AND tenant_id = ?".format(
            RESPONSE_LINE_TABLE, placeholders),
        response_line_ids + [current_tenant_id()])
    return {int(row['id']): float(row.get('awarded_qty') or 0) for row in rows}


def _ensure_suppliers_can_contract(ds, negotiation: Dict[str, Any],
                                   awarded_rows: List[Dict[str, Any]]) -> None:
    """授标转合同闸门：按供应商逐个校验生命周期 + 供应商品类。"""
    from meta.services.supplier_category_gate_service import (
        SupplierCategoryGateError,
        SupplierCategoryGateService,
    )
    from meta.services.supplier_gate_service import (
        SupplierGateError,
        SupplierGateService,
    )

    party_ids = sorted({
        int(row['supplier_party_id']) for row in awarded_rows
        if row.get('supplier_party_id') not in (None, '')})
    if not party_ids:
        return
    gate = SupplierGateService(ds)
    category_gate = SupplierCategoryGateService(ds)
    org_id = negotiation.get('purchase_org_id')
    document_no = negotiation.get('negotiation_no')
    for party_id in party_ids:
        try:
            decision = gate.check_can_commit(
                party_id=party_id, org_id=org_id,
                object_type='supplier_award', document_no=document_no)
        except SupplierGateError as error:
            raise SupplierSourcingError(error.code, error.message) from error

        # [SUPPLIER_CATEGORY 2026-12-05] 品类闸门（逐行判定 + 授权事件）
        lines = [
            {'line_id': row.get('response_line_id'),
             'item_id': row.get('item_id')}
            for row in awarded_rows
            if str(row.get('supplier_party_id')) == str(party_id)
        ]
        try:
            category_gate.check_document(
                document_type='supplier_award',
                document_no=document_no,
                document_id=negotiation.get('id'),
                party_id=party_id,
                org_id=org_id,
                relation_id=decision.get('relation_id'),
                lines=lines)
        except SupplierCategoryGateError as error:
            raise SupplierSourcingError(error.code, error.message) from error


def award(ds, negotiation_id: Any, awards: List[Dict[str, Any]], *,
          user_id: Any = None, award_outcome: Optional[str] = None,
          reason: str = '', approval_task_id: Any = None,
          now: Any = None) -> Dict[str, Any]:
    """行级授标：校验 → 写响应行 / 响应头 / 谈判 → 价格事实 → PO 草稿。"""
    negotiation = _load(ds, negotiation_id)
    if str(negotiation.get('status')) not in ('bidding_closed', 'evaluating'):
        raise SupplierSourcingError(
            'NEGOTIATION_NOT_EVALUATING',
            '谈判 {0} 当前状态 {1}，只有 bidding_closed / evaluating 才能授标'.format(
                negotiation.get('negotiation_no'), negotiation.get('status')),
            status_code=409)
    if not isinstance(awards, list) or not awards:
        raise SupplierSourcingError('AWARDS_REQUIRED', '授标明细不能为空')

    header_outcome = str(negotiation.get('award_outcome') or 'po')
    outcome = str(award_outcome or header_outcome)
    if outcome not in AWARD_OUTCOMES:
        raise SupplierSourcingError(
            'AWARD_OUTCOME_INVALID', '授标产出模式必须是 po / price_only / contract')
    if outcome != header_outcome:
        raise SupplierSourcingError(
            'AWARD_OUTCOME_MISMATCH',
            '授标产出模式 {0} 与谈判头 {1} 不一致'.format(outcome, header_outcome))

    prepared: List[Dict[str, Any]] = []
    for item in awards:
        if not isinstance(item, dict):
            raise SupplierSourcingError('AWARD_INVALID', '授标明细格式非法')
        line_id = item.get('response_line_id')
        awarded_qty = _number(item.get('awarded_qty'))
        if line_id in (None, ''):
            raise SupplierSourcingError('AWARD_LINE_REQUIRED', '授标明细缺少 response_line_id')
        if awarded_qty is None or awarded_qty <= 0:
            raise SupplierSourcingError(
                'AWARD_QTY_INVALID',
                '响应行 {0} 的授标数量必须大于 0'.format(line_id))
        prepared.append({
            'response_line_id': int(line_id),
            'awarded_qty': awarded_qty,
            'award_reason': item.get('award_reason') or reason or None,
        })

    response_rows = _load_response_rows(
        ds, [item['response_line_id'] for item in prepared])
    negotiation_lines = _load_negotiation_lines(ds, negotiation_id)
    allow_over_award = bool(negotiation.get('allow_over_award'))
    on_date = today_str()
    allow_expired = bool(_control_parameter(
        ds, 'supplier_sourcing.allow_expired_award', False))
    fx_rate_type = str(_control_parameter(
        ds, 'supplier_sourcing.fx_rate_type', DEFAULT_FX_RATE_TYPE)
        or DEFAULT_FX_RATE_TYPE)

    requested_by_line: Dict[int, float] = {}
    for item in prepared:
        row = response_rows.get(item['response_line_id'])
        if not row:
            raise SupplierSourcingError(
                'RESPONSE_LINE_NOT_FOUND',
                '响应行 {0} 不存在'.format(item['response_line_id']), status_code=404)
        if int(row.get('negotiation_id')) != int(negotiation_id):
            raise SupplierSourcingError(
                'RESPONSE_LINE_MISMATCH',
                '响应行 {0} 不属于谈判 {1}'.format(
                    item['response_line_id'], negotiation_id))
        if str(row.get('response_status')) == 'withdrawn':
            raise SupplierSourcingError(
                'RESPONSE_WITHDRAWN',
                '报价 {0} 已撤回，不能授标'.format(row.get('response_no')))
        expired_to = row.get('valid_to') or row.get('response_valid_to')
        if str(row.get('response_status')) == 'expired' or (
                not allow_expired and _is_expired(expired_to, on_date)):
            raise SupplierSourcingError(
                'RESPONSE_EXPIRED',
                '报价 {0} 已过有效期（{1}），不能授标'.format(
                    row.get('response_no'), expired_to or 'expired'),
                hint='如需授标过期报价，请开启参数 '
                     'supplier_sourcing.allow_expired_award')
        neg_line_id = int(row.get('negotiation_line_id'))
        if neg_line_id not in negotiation_lines:
            raise SupplierSourcingError(
                'RESPONSE_LINE_MISMATCH',
                '响应行 {0} 关联的谈判行不在本谈判内'.format(item['response_line_id']))
        requested_by_line[neg_line_id] = (
            requested_by_line.get(neg_line_id, 0.0) + item['awarded_qty'])

    if not allow_over_award:
        existing = line_awarded_qty(ds, negotiation_id)
        # 重复授标同一响应行时，先剔除该行原有数量，避免被误判为超量
        reawarded = _existing_awarded_on_rows(
            ds, [item['response_line_id'] for item in prepared])
        for neg_line_id, added in requested_by_line.items():
            line_qty = float(negotiation_lines[neg_line_id].get('qty') or 0)
            same_rows = sum(
                reawarded.get(item['response_line_id'], 0.0) for item in prepared
                if int(response_rows[item['response_line_id']]
                       .get('negotiation_line_id')) == neg_line_id)
            total = existing.get(neg_line_id, 0.0) - same_rows + added
            if total > line_qty + _QTY_TOLERANCE:
                raise SupplierSourcingError(
                    'AWARD_OVER_QTY',
                    '谈判行 {0} 累计授标 {1} 超过需求数量 {2}'.format(
                        negotiation_lines[neg_line_id].get('line_no'),
                        total, line_qty),
                    hint='如需超量授标请先开启 allow_over_award')

    awarded_rows: List[Dict[str, Any]] = []
    for item in prepared:
        row = response_rows[item['response_line_id']]
        neg_line = negotiation_lines[int(row['negotiation_line_id'])]
        response_uom_id = row.get('uom_id') or neg_line.get('uom_id')
        negotiation_uom_id = neg_line.get('uom_id')
        uom_factor = _uom_factor(ds, neg_line.get('item_id'), response_uom_id,
                                 negotiation_uom_id)
        if uom_factor is None:
            raise SupplierSourcingError(
                'UOM_CONVERSION_MISSING',
                '响应行 {0} 的计量单位与谈判行无法换算'.format(row.get('id')),
                hint='请在 item_uom_conversions / uom_conversions 维护换算关系')
        response_currency_id = (row.get('response_currency_id')
                                or negotiation.get('currency_id'))
        currency_id = negotiation.get('currency_id') or response_currency_id
        fx_rate = _fx_rate(ds, response_currency_id, currency_id,
                           fx_rate_type, on_date)
        if fx_rate is None:
            raise SupplierSourcingError(
                'FX_RATE_MISSING',
                '响应行 {0} 缺少到谈判币的汇率'.format(row.get('id')),
                hint='请在 currency_rates 维护对应汇率')
        price_original = float(row.get('unit_price') or 0)
        merged = dict(row)
        merged.update({
            'response_line_id': int(row['id']),
            'line_no': neg_line.get('line_no'),
            'line_type': neg_line.get('line_type') or 'goods',
            'item_id': neg_line.get('item_id'),
            'description': neg_line.get('description'),
            'uom_id': negotiation_uom_id,
            'currency_id': currency_id,
            'unit_price': price_original / uom_factor * fx_rate,
            'price_original': price_original,
            'fx_rate': fx_rate,
            'uom_factor': uom_factor,
            'tax_code_id': row.get('tax_code_id'),
            'tax_rate_percent': _resolve_tax_rate(
                ds, row.get('tax_code_id'), on_date),
            'valid_from': row.get('valid_from') or row.get('response_valid_from'),
            'valid_to': row.get('valid_to') or row.get('response_valid_to'),
            'awarded_qty': item['awarded_qty'],
            'award_reason': item['award_reason'],
        })
        awarded_rows.append(merged)

    # 授标转合同属承诺类：起草前校验供应商生命周期（warn / enforce 走控制参数）
    if outcome == 'contract':
        _ensure_suppliers_can_contract(ds, negotiation, awarded_rows)

    # 取号必须在事务外（NumberSequenceEngine 硬约束）
    order_nos: Dict[int, str] = {}
    contract_nos: Dict[int, str] = {}
    if outcome == 'po':
        new_supplier_ids = _suppliers_needing_po(ds, awarded_rows)
        if new_supplier_ids:
            order_nos = _allocate_po_numbers(ds, new_supplier_ids)
    elif outcome == 'contract':
        new_supplier_ids = _suppliers_needing_contract(
            ds, negotiation_id, awarded_rows)
        if new_supplier_ids:
            contract_nos = _allocate_contract_numbers(ds, new_supplier_ids)

    stamp = _now_text(now)
    with _transaction(ds):
        # [P3-2b] 表头状态写入统一走 TransitionService（guard → CAS）；
        # 声明允许 evaluating / closed → awarded，冲突保持原 CONCURRENT_AWARD(409)。
        try:
            TransitionService(ds, 'supplier_negotiation',
                              'supplier_negotiations',
                              updated_at_column=None).apply(
                'award', negotiation_id,
                from_state=str(negotiation.get('status') or ''),
                to_state='awarded',
                extra_sets={'awarded_at': stamp, 'updated_at': stamp})
        except TransitionConflict:
            raise SupplierSourcingError(
                'CONCURRENT_AWARD',
                '谈判 {0} 状态已被其他操作变更，请刷新后重试'.format(
                    negotiation.get('negotiation_no')),
                status_code=409)

        for item in prepared:
            ds.execute(
                'UPDATE {0} SET award_status = ?, awarded_qty = ?, '
                ' award_reason = ?, awarded_at = ?, updated_at = ? WHERE id = ? AND tenant_id = ?'
                .format(RESPONSE_LINE_TABLE),
                ['awarded', item['awarded_qty'], item['award_reason'],
                 stamp, stamp, item['response_line_id'], current_tenant_id()])
            write_business_audit(
                ds, RESPONSE_LINE_AUDIT_OBJECT_TYPE, item['response_line_id'],
                'award', user_id=user_id,
                extra={'awarded_qty': item['awarded_qty'],
                       'reason': item['award_reason'] or reason,
                       'approval_task_id': approval_task_id,
                       'negotiation_id': negotiation_id}, )

        _refresh_response_statuses(ds, negotiation_id, stamp, user_id=user_id)

        rate_table_id = project_price_facts(
            ds, negotiation, awarded_rows, user_id=user_id)
        purchase_order_ids: List[int] = []
        contracts: List[Dict[str, Any]] = []
        if outcome == 'po':
            purchase_order_ids = create_po_drafts(
                ds, negotiation, awarded_rows, user_id=user_id,
                order_nos=order_nos)
        elif outcome == 'contract':
            contracts = create_contract_drafts(
                ds, negotiation, awarded_rows, user_id=user_id,
                contract_nos=contract_nos)

    return {
        'negotiation_id': int(negotiation_id),
        'award_outcome': outcome,
        'awarded_line_count': len(prepared),
        'rate_table_id': rate_table_id,
        'purchase_order_ids': purchase_order_ids,
        'contracts': contracts,
        # [spec §17.3.4] 合同产出为草稿，需经审批生效后才可被 PO 匹配。
        'activation_required': outcome == 'contract',
    }


def _refresh_response_statuses(ds, negotiation_id: Any, stamp: str, *,
                               user_id: Any = None) -> None:
    """按完成度刷新有效响应头：awarded / partially_awarded / lost。"""
    responses = effective_responses(ds, negotiation_id, now=stamp)
    if not responses:
        return
    response_ids = [int(row['id']) for row in responses]
    placeholders = ', '.join('?' * len(response_ids))
    stats = ds.query(
        'SELECT response_id, '
        '       COUNT(1) AS total, '
        "       SUM(CASE WHEN award_status = 'awarded' THEN 1 ELSE 0 END) AS awarded_lines, "
        "       SUM(CASE WHEN award_status = 'awarded' THEN awarded_qty ELSE 0 END) AS awarded_qty "
        '  FROM {0} WHERE response_id IN ({1}) AND tenant_id = ? GROUP BY response_id'.format(
            RESPONSE_LINE_TABLE, placeholders), response_ids + [current_tenant_id()])
    by_response = {int(row['response_id']): row for row in stats}
    for response in responses:
        status = str(response.get('status'))
        if status in FROZEN_RESPONSE_STATUSES:
            continue
        stat = by_response.get(int(response['id'])) or {}
        awarded_lines = int(stat.get('awarded_lines') or 0)
        total = int(stat.get('total') or 0)
        if awarded_lines <= 0:
            new_status = 'lost'
        elif total and awarded_lines >= total:
            new_status = 'awarded'
        else:
            new_status = 'partially_awarded'
        ds.execute(
            'UPDATE {0} SET status = ?, awarded_at = ?, updated_at = ? '
            'WHERE id = ? AND tenant_id = ?'
            .format(RESPONSE_TABLE),
            [new_status,
             stamp if awarded_lines > 0 else response.get('awarded_at'),
             stamp, int(response['id']), current_tenant_id()])


# ---------------------------------------------------------------------------
# Reopen Award（撤销授标）
# ---------------------------------------------------------------------------

def _rows_safe(ds, sql: str, params: List[Any]) -> List[Dict[str, Any]]:
    """可选表缺失时按空结果处理（老库 / 精简测试库）。"""
    try:
        return ds.query(sql, params)
    except Exception:  # noqa: BLE001 - 下游表缺失不应阻断撤销校验
        return []


def _count_safe(ds, sql: str, params: List[Any]) -> int:
    rows = _rows_safe(ds, sql, params)
    if not rows:
        return 0
    try:
        return int(rows[0].get('cnt') or 0)
    except (TypeError, ValueError):
        return 0


def _negotiation_response_lines(ds, negotiation_id: Any) -> List[Dict[str, Any]]:
    return _rows_safe(
        ds,
        'SELECT l.id AS response_line_id, l.award_status, l.awarded_qty, '
        '       r.id AS response_id, r.supplier_party_id AS supplier_party_id '
        '  FROM {0} l JOIN {1} r ON r.id = l.response_id '
        ' WHERE r.negotiation_id = ? AND r.tenant_id = ?'.format(
            RESPONSE_LINE_TABLE, RESPONSE_TABLE),
        [negotiation_id, current_tenant_id()])


def _downstream_po_lines(ds, response_line_ids: List[int]) -> List[Dict[str, Any]]:
    if not response_line_ids:
        return []
    placeholders = ', '.join('?' * len(response_line_ids))
    return _rows_safe(
        ds,
        'SELECT l.id AS po_line_id, l.order_id, po.order_no, '
        '       po.status AS po_status '
        '  FROM purchase_order_lines l '
        '  JOIN purchase_orders po ON po.id = l.order_id '
        ' WHERE l.source_quotation_line_id IN ({0}) AND po.tenant_id = ?'.format(
            placeholders),
        response_line_ids + [current_tenant_id()])


def _downstream_contract_lines(ds, contract_ids: List[int]) -> List[int]:
    if not contract_ids:
        return []
    placeholders = ', '.join('?' * len(contract_ids))
    rows = _rows_safe(
        ds,
        'SELECT id FROM purchase_contract_lines '
        ' WHERE contract_id IN ({0}) AND tenant_id = ?'.format(placeholders),
        contract_ids + [current_tenant_id()])
    return [int(row['id']) for row in rows]


def reopen_award(ds, negotiation_id: Any, *, user_id: Any = None,
                 reason: str = '', now: Any = None) -> Dict[str, Any]:
    """撤销授标：校验下游 → 取消 draft 单据 → 复位响应/价格事实 → 回 evaluating。"""
    negotiation = _load(ds, negotiation_id)
    if str(negotiation.get('status')) != 'awarded':
        raise SupplierSourcingError(
            'NEGOTIATION_NOT_AWARDED',
            '谈判 {0} 当前状态 {1}，只有 awarded 才能撤销授标'.format(
                negotiation.get('negotiation_no'), negotiation.get('status')),
            status_code=409)

    response_rows = _negotiation_response_lines(ds, negotiation_id)
    response_line_ids = [int(row['response_line_id']) for row in response_rows]
    response_ids = sorted({int(row['response_id']) for row in response_rows})

    po_lines = _downstream_po_lines(ds, response_line_ids)
    draft_po_ids = set()
    active_pos: Dict[int, Any] = {}
    for row in po_lines:
        status = str(row.get('po_status') or '')
        if status == 'draft':
            draft_po_ids.add(int(row['order_id']))
        elif status != 'cancelled':
            active_pos[int(row['order_id'])] = row.get('order_no')
    if active_pos:
        raise SupplierSourcingError(
            'REOPEN_DOWNSTREAM_PO_ACTIVE',
            '存在未取消的采购订单，请先取消后再撤销授标',
            status_code=409,
            extra={'purchase_order_ids': sorted(active_pos),
                   'order_nos': [v for v in active_pos.values() if v]})

    po_line_ids = [int(row['po_line_id']) for row in po_lines]
    if po_line_ids:
        placeholders = ', '.join('?' * len(po_line_ids))
        receipt_schedules = _count_safe(
            ds,
            'SELECT COUNT(1) AS cnt FROM purchase_order_schedules '
            ' WHERE line_id IN ({0}) AND tenant_id = ? '
            '   AND COALESCE(received_qty, 0) > 0'.format(placeholders),
            po_line_ids + [current_tenant_id()])
        receipt_lines = _count_safe(
            ds,
            'SELECT COUNT(1) AS cnt FROM receipt_lines rl '
            '  JOIN purchase_order_schedules s ON s.id = rl.schedule_id '
            ' WHERE s.line_id IN ({0}) AND rl.tenant_id = ? '
            '   AND COALESCE(rl.qty_received, 0) > 0'.format(placeholders),
            po_line_ids + [current_tenant_id()])
        if receipt_schedules > 0 or receipt_lines > 0:
            raise SupplierSourcingError(
                'REOPEN_RECEIPT_EXISTS',
                '关联采购订单已有收货记录，不能撤销授标', status_code=409)
        invoices = _count_safe(
            ds,
            'SELECT COUNT(1) AS cnt FROM vendor_invoice_lines il '
            '  JOIN vendor_invoices vi ON vi.id = il.invoice_id '
            ' WHERE il.order_line_id IN ({0}) AND vi.tenant_id = ? '
            "   AND vi.status NOT IN ('cancelled', 'reversed')".format(
                placeholders),
            po_line_ids + [current_tenant_id()])
        if invoices > 0:
            raise SupplierSourcingError(
                'REOPEN_INVOICE_EXISTS',
                '关联采购订单已有发票，不能撤销授标', status_code=409)

    contracts = _rows_safe(
        ds,
        'SELECT id, contract_no, status FROM purchase_contracts '
        ' WHERE source_negotiation_id = ? AND tenant_id = ?',
        [negotiation_id, current_tenant_id()])
    draft_contract_ids = [int(row['id']) for row in contracts
                          if str(row.get('status')) == 'draft']
    active_contracts = [int(row['id']) for row in contracts
                        if str(row.get('status')) not in ('draft', 'cancelled')]
    if active_contracts:
        raise SupplierSourcingError(
            'REOPEN_CONTRACT_ACTIVE',
            '存在未取消的采购合同，请先取消后再撤销授标',
            status_code=409, extra={'contract_ids': active_contracts})
    contract_line_ids = _downstream_contract_lines(ds, draft_contract_ids)

    stamp = _now_text(now)
    from meta.core.doc_flow_attach import reverse_edges_by_target

    with _transaction(ds):
        for po_id in sorted(draft_po_ids):
            # [P2 B18] 状态机统一执行点：草稿 PO 撤销授标走 transitions.cancel
            apply_state(
                ds, 'purchase_order', 'purchase_orders', 'cancel', po_id,
                error_factory=lambda error, _po_id=po_id: SupplierSourcingError(
                    'REOPEN_PO_STATE_CONFLICT',
                    '采购订单 {0} 状态已变更，无法取消：{1}'.format(
                        _po_id, error),
                    status_code=409))
        for row in po_lines:
            if int(row['order_id']) not in draft_po_ids:
                continue
            reverse_edges_by_target(
                ds, 'SOURCING_TO_PO', 'purchase_order_line',
                row['po_line_id'],
                ref_id='reopen:{0}:{1}:{2}'.format(
                    negotiation_id, stamp, row['po_line_id']),
                derived_by='supplier_award_service')
        for contract_id in draft_contract_ids:
            ds.execute(
                'UPDATE purchase_contracts SET status = ?, updated_at = ? '
                ' WHERE id = ? AND status = ? AND tenant_id = ?',
                ['cancelled', stamp, contract_id, 'draft', current_tenant_id()])
        for line_id in contract_line_ids:
            reverse_edges_by_target(
                ds, 'SOURCING_TO_CONTRACT', 'purchase_contract_line',
                line_id,
                ref_id='reopen:{0}:{1}:c{2}'.format(
                    negotiation_id, stamp, line_id),
                derived_by='supplier_award_service')

        if response_ids:
            placeholders = ', '.join('?' * len(response_ids))
            ds.execute(
                'UPDATE {0} SET award_status = ?, awarded_qty = 0, '
                '       award_reason = NULL, awarded_at = NULL, updated_at = ? '
                ' WHERE response_id IN ({1}) AND tenant_id = ?'.format(
                    RESPONSE_LINE_TABLE, placeholders),
                ['none', stamp] + response_ids + [current_tenant_id()])
            ds.execute(
                'UPDATE {0} SET status = ?, awarded_at = NULL, updated_at = ? '
                ' WHERE id IN ({1}) AND tenant_id = ? '
                "   AND status IN ('awarded', 'partially_awarded', 'lost')"
                .format(RESPONSE_TABLE, placeholders),
                ['submitted', stamp] + response_ids + [current_tenant_id()])

        table_rows = _rows_safe(
            ds, 'SELECT COUNT(1) AS cnt FROM rate_tables '
                ' WHERE source_negotiation_id = ? AND tenant_id = ?',
                [negotiation_id, current_tenant_id()])
        deleted_tables = 0
        if table_rows:
            deleted_tables = int(table_rows[0].get('cnt') or 0)
        if response_line_ids:
            placeholders = ', '.join('?' * len(response_line_ids))
            ds.execute(
                'DELETE FROM rate_records WHERE source_response_line_id '
                'IN ({0}) AND tenant_id = ?'.format(placeholders),
                response_line_ids + [current_tenant_id()])
        ds.execute(
            'DELETE FROM rate_records WHERE rate_table_id IN '
            ' (SELECT id FROM rate_tables WHERE source_negotiation_id = ?) '
            ' AND tenant_id = ?',
            [negotiation_id, current_tenant_id()])
        ds.execute(
            'DELETE FROM rate_tables WHERE source_negotiation_id = ? '
            'AND tenant_id = ?',
            [negotiation_id, current_tenant_id()])

        ds.execute(
            'UPDATE supplier_negotiations SET status = ?, awarded_at = NULL, '
            '       updated_at = ? WHERE id = ? AND tenant_id = ?',
            ['evaluating', stamp, negotiation_id, current_tenant_id()])
        write_business_audit(
            ds, NEGOTIATION_AUDIT_OBJECT_TYPE, negotiation_id, 'reopen_award',
            user_id=user_id,
            extra={'reason': reason,
                   'reset_line_count': len(response_line_ids),
                   'cancelled_po_ids': sorted(draft_po_ids),
                   'cancelled_contract_ids': draft_contract_ids,
                   'deleted_rate_table_count': deleted_tables}, )

    return {
        'negotiation_id': int(negotiation_id),
        'status': 'evaluating',
        'reset_line_count': len(response_line_ids),
        'cancelled_po_ids': sorted(draft_po_ids),
        'cancelled_contract_ids': draft_contract_ids,
        'deleted_rate_table_count': deleted_tables,
    }


# ---------------------------------------------------------------------------
# 价格事实
# ---------------------------------------------------------------------------

def _resolve_rate_refs(ds) -> tuple:
    """解析 key_schema_id / rate_type_id；缺失返回 (0, 0)。"""
    key_row = _first(ds, 'SELECT id FROM key_schemas ORDER BY id LIMIT 1', [])
    type_row = _first(
        ds, "SELECT id FROM rate_types WHERE rate_class = 'price' "
            'AND tenant_id = ? ORDER BY id LIMIT 1', [current_tenant_id()])
    return (int(key_row['id']) if key_row else 0,
            int(type_row['id']) if type_row else 0)


def project_price_facts(ds, negotiation: Dict[str, Any],
                        awarded_rows: List[Dict[str, Any]], *,
                        user_id: Any = None) -> Optional[int]:
    """把授标结果写成报价价格事实；返回最后使用的 rate_table id。"""
    if not awarded_rows:
        return None
    negotiation_id = negotiation.get('id')
    negotiation_no = negotiation.get('negotiation_no')
    key_schema_id, rate_type_id = _resolve_rate_refs(ds)
    if not key_schema_id or not rate_type_id:
        write_business_audit(
            ds, NEGOTIATION_AUDIT_OBJECT_TYPE, negotiation_id,
            'project_price_facts_warning', user_id=user_id,
            extra={'reason': 'missing_key_schema_or_rate_type',
                   'key_schema_id': key_schema_id,
                   'rate_type_id': rate_type_id})

    groups: Dict[int, List[Dict[str, Any]]] = {}
    for row in awarded_rows:
        supplier_id = row.get('supplier_party_id')
        if supplier_id in (None, ''):
            continue
        if row.get('item_id') in (None, ''):
            # 无物料行的报价无法定位取价键，不写价格事实，只留审计告警
            write_business_audit(
                ds, RESPONSE_LINE_AUDIT_OBJECT_TYPE,
                row.get('response_line_id'), 'price_fact_skipped',
                user_id=user_id,
                extra={'reason': 'missing_item_id',
                       'negotiation_id': negotiation_id,
                       'description': row.get('description')})
            continue
        groups.setdefault(int(supplier_id), []).append(row)

    stamp = _now_text()
    last_table_id: Optional[int] = None
    for supplier_id, rows in groups.items():
        currency_id = rows[0].get('currency_id') or negotiation.get('currency_id')
        currency = _currency_code(ds, currency_id) or str(currency_id or '')
        table = _first(
            ds, 'SELECT id FROM rate_tables WHERE source_negotiation_id = ? '
                'AND supplier_party_id = ? AND tenant_id = ? ORDER BY id LIMIT 1',
            [negotiation_id, supplier_id, current_tenant_id()])
        if table:
            rate_table_id = int(table['id'])
        else:
            cursor = ds.execute(
                'INSERT INTO rate_tables (code, name, type, scope_bo, status, '
                ' currency, supplier_party_id, source_negotiation_id, '
                ' created_at, updated_at, tenant_id) '
                "VALUES (?, ?, 'quotation', 'purchase_order', 'approved', ?, ?, ?, ?, ?, ?)",
                ['SN-{0}-{1}'.format(negotiation_no, supplier_id),
                 '{0} 报价 {1}'.format(negotiation_no, supplier_id),
                 currency, supplier_id, negotiation_id, stamp, stamp,
                 current_tenant_id()])
            rate_table_id = _inserted_id(cursor)
        last_table_id = rate_table_id

        row_ids = [int(row['response_line_id']) for row in rows]
        placeholders = ', '.join('?' * len(row_ids))
        ds.execute(
            'DELETE FROM rate_records WHERE rate_table_id = ? '
            'AND source_response_line_id IN ({0}) AND tenant_id = ?'.format(
                placeholders),
            [rate_table_id] + row_ids + [current_tenant_id()])

        for row in rows:
            keys = {'item_id': row['item_id']}
            ds.execute(
                'INSERT INTO rate_records (code, rate_table_id, key_schema_id, '
                ' keys, rate_type_id, rate, currency, rate_qty, qty_from, qty_to, '
                ' source_response_line_id, valid_from, valid_to, status, priority, '
                ' hit_policy, distribution_basis, created_at, updated_at, tenant_id) '
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', 100, "
                " 'exclusive', 'none', ?, ?, ?)",
                ['SN-{0}-{1}-S{2}'.format(negotiation_no, row.get('line_no'), supplier_id),
                 rate_table_id, key_schema_id,
                 json.dumps(keys, ensure_ascii=False), rate_type_id,
                 row.get('unit_price'), currency, 1,
                 row.get('qty_from'), row.get('qty_to'),
                 row['response_line_id'],
                 row.get('valid_from'), row.get('valid_to'), stamp, stamp,
                 current_tenant_id()])
    return last_table_id


# ---------------------------------------------------------------------------
# PO 草稿
# ---------------------------------------------------------------------------

def _suppliers_needing_po(ds, awarded_rows: List[Dict[str, Any]]) -> List[int]:
    """过滤掉已存在 `source_quotation_line_id` 的行后，仍有新行的供应商。"""
    row_ids = [int(row['response_line_id']) for row in awarded_rows]
    existing = set()
    if row_ids:
        placeholders = ', '.join('?' * len(row_ids))
        rows = ds.query(
            'SELECT l.source_quotation_line_id '
            '  FROM purchase_order_lines l '
            '  JOIN purchase_orders po ON po.id = l.order_id '
            ' WHERE l.source_quotation_line_id IN ({0}) AND po.tenant_id = ? '
            "   AND po.status <> 'cancelled'".format(placeholders),
            row_ids + [current_tenant_id()])
        existing = {int(row['source_quotation_line_id']) for row in rows
                    if row.get('source_quotation_line_id') is not None}
    needed: List[int] = []
    seen = set()
    for row in awarded_rows:
        supplier_id = row.get('supplier_party_id')
        if supplier_id in (None, '') or int(row['response_line_id']) in existing:
            continue
        supplier_id = int(supplier_id)
        if supplier_id not in seen:
            seen.add(supplier_id)
            needed.append(supplier_id)
    return needed


def _resolve_line_type_id(ds) -> int:
    row = _first(
        ds,
        "SELECT id FROM type_definitions "
        " WHERE scope_bo = 'purchase_order' AND level = 'line' AND status = 'active' "
        " ORDER BY (CASE WHEN code = 'PO_GOODS' THEN 0 ELSE 1 END), id LIMIT 1", [])
    return int(row['id']) if row else 0


def create_po_drafts(ds, negotiation: Dict[str, Any],
                     awarded_rows: List[Dict[str, Any]], *,
                     user_id: Any = None,
                     order_nos: Optional[Dict[int, str]] = None) -> List[int]:
    """按供应商生成 PO 草稿；`order_nos` 由调用方在事务外预先取号。"""
    if not awarded_rows:
        return []
    row_ids = [int(row['response_line_id']) for row in awarded_rows]
    placeholders = ', '.join('?' * len(row_ids))
    existing_rows = ds.query(
        'SELECT l.source_quotation_line_id '
        '  FROM purchase_order_lines l '
        '  JOIN purchase_orders po ON po.id = l.order_id '
        ' WHERE l.source_quotation_line_id IN ({0}) AND l.tenant_id = ? '
        "   AND po.status <> 'cancelled'".format(placeholders),
        row_ids + [current_tenant_id()])
    existing = {int(row['source_quotation_line_id']) for row in existing_rows
                if row.get('source_quotation_line_id') is not None}

    groups: Dict[int, List[Dict[str, Any]]] = {}
    for row in awarded_rows:
        supplier_id = row.get('supplier_party_id')
        if supplier_id in (None, ''):
            continue
        if int(row['response_line_id']) in existing:
            continue
        groups.setdefault(int(supplier_id), []).append(row)
    if not groups:
        return []

    line_type_id = _resolve_line_type_id(ds)
    if not line_type_id:
        write_business_audit(
            ds, NEGOTIATION_AUDIT_OBJECT_TYPE, negotiation.get('id'),
            'create_po_drafts_warning', user_id=user_id,
            extra={'reason': 'missing_purchase_order_line_type_id'})

    purchase_org_id = negotiation.get('purchase_org_id')
    stamp = _now_text()
    order_date = today_str()
    po_ids: List[int] = []
    po_line_edges: List[tuple] = []
    for supplier_id, rows in groups.items():
        order_no = (order_nos or {}).get(supplier_id)
        if not order_no:
            order_no = _allocate_po_numbers(ds, [supplier_id])[supplier_id]
        currency_id = rows[0].get('currency_id') or negotiation.get('currency_id')
        if currency_id in (None, ''):
            raise SupplierSourcingError(
                'PO_CURRENCY_REQUIRED',
                '供应商 {0} 的授标结果缺少币种，无法生成采购订单'.format(supplier_id))
        order_id = MetaRepository(ds, 'purchase_order').insert({
            'order_no': order_no,
            'order_date': order_date,
            'status': 'draft',
            'supplier_party_id': supplier_id,
            'org_id': purchase_org_id,
            'purchase_org_id': purchase_org_id,
            'currency_id': currency_id,
            'payment_term_id': negotiation.get('default_payment_term_id'),
            'incoterm_code': negotiation.get('incoterm_code'),
            'description': '由询价 {0} 授标生成'.format(
                negotiation.get('negotiation_no')),
            'created_by': user_id,
            'created_at': stamp,
            'updated_at': stamp,
        })
        po_ids.append(order_id)

        for seq, row in enumerate(rows, start=1):
            qty = float(row.get('awarded_qty') or 0)
            unit_price = float(row.get('unit_price') or 0)
            tax_rate = row.get('tax_rate_percent')
            amounts = _amounts(qty, unit_price, tax_rate)
            po_line_id = MetaRepository(ds, 'purchase_order_line').insert({
                'order_id': order_id,
                'line_no': str(seq),
                'line_type_id': line_type_id,
                'item_id': row.get('item_id'),
                'description': row.get('description'),
                'qty': qty,
                'uom_id': row.get('uom_id'),
                'unit_price': unit_price,
                'net_amount': amounts['net'],
                'tax_code_id': row.get('tax_code_id'),
                'tax_base_amount': amounts['net'],
                'tax_rate_percent': tax_rate,
                'tax_amount': amounts['tax'],
                'gross_amount': amounts['gross'],
                'price_source': 'quotation',
                'source_quotation_line_id': row['response_line_id'],
                'created_by': user_id,
                'created_at': stamp,
                'updated_at': stamp,
            })
            if po_line_id:
                po_line_edges.append(
                    (int(row['negotiation_line_id']), po_line_id, qty))

    _write_po_edges(ds, po_line_edges)
    return po_ids


def _write_po_edges(ds, pairs: List[tuple]) -> None:
    """谈判行 → PO 行（SOURCING_TO_PO，attach 模式；失败降级不阻断授标）。"""
    from meta.core.doc_flow_attach import attach_edge
    for negotiation_line_id, po_line_id, qty in pairs:
        attach_edge(
            ds, None, 'SOURCING_TO_PO', negotiation_line_id, po_line_id, qty,
            derived_by='supplier_award_service')


# ---------------------------------------------------------------------------
# 合同草稿（outcome='contract'）
# ---------------------------------------------------------------------------

def _suppliers_needing_contract(ds, negotiation_id: Any,
                                awarded_rows: List[Dict[str, Any]]) -> List[int]:
    supplier_ids = sorted({
        int(row['supplier_party_id']) for row in awarded_rows
        if row.get('supplier_party_id') not in (None, '')})
    try:
        rows = ds.query(
            'SELECT supplier_party_id FROM purchase_contracts '
            " WHERE source_negotiation_id = ? AND status <> 'cancelled' "
            '   AND tenant_id = ?',
            [negotiation_id, current_tenant_id()])
    except Exception:  # 合同表未落地（老库）时按全部新建处理
        return supplier_ids
    have = {int(row['supplier_party_id']) for row in rows
            if row.get('supplier_party_id') is not None}
    return [sid for sid in supplier_ids if sid not in have]


def _resolve_contract_type_ids(ds, required_lines: set) -> tuple:
    """解析合同头类型（PC）与行类型（PCL_STD / PCL_SVC）；缺失抛 400。"""
    doc = _first(
        ds,
        "SELECT id FROM type_definitions WHERE scope_bo = 'purchase_contract' "
        "   AND level = 'header' AND COALESCE(status, 'active') = 'active' "
        " ORDER BY (CASE WHEN code = 'PC' THEN 0 ELSE 1 END), id LIMIT 1", [])
    line_types: Dict[str, int] = {}
    for key, code in (('goods', 'PCL_STD'), ('service', 'PCL_SVC')):
        row = _first(
            ds,
            'SELECT id FROM type_definitions WHERE code = ? '
            "   AND scope_bo = 'purchase_contract' AND level = 'line' "
            "   AND COALESCE(status, 'active') = 'active' ORDER BY id LIMIT 1",
            [code])
        if row:
            line_types[key] = int(row['id'])
    missing = [code for key, code in (('goods', 'PCL_STD'), ('service', 'PCL_SVC'))
               if key in required_lines and key not in line_types]
    if not doc or missing:
        raise SupplierSourcingError(
            'CONTRACT_TYPE_MISSING',
            '未找到采购合同类型（PC / {0}）'.format(' / '.join(missing) or 'PCL_STD'),
            hint='请确认 v288 采购合同类型与 PC 编号序列种子已落地', status_code=400)
    return int(doc['id']), line_types


def _supplier_label(ds, supplier_id: int) -> str:
    try:
        row = _first(ds, 'SELECT name FROM parties WHERE id = ? AND tenant_id = ?',
                     [supplier_id, current_tenant_id()])
    except Exception:
        row = None
    return (row or {}).get('name') or '供应商 {0}'.format(supplier_id)


def create_contract_drafts(ds, negotiation: Dict[str, Any],
                           awarded_rows: List[Dict[str, Any]], *,
                           user_id: Any = None,
                           contract_nos: Optional[Dict[int, str]] = None
                           ) -> List[Dict[str, Any]]:
    """按供应商生成采购合同草稿（draft，不自动提交审批）。

    `contract_nos` 由调用方在事务外预先取号；缺失时按供应商现取。
    """
    if not awarded_rows:
        return []
    negotiation_id = negotiation.get('id')

    row_ids = [int(row['response_line_id']) for row in awarded_rows]
    placeholders = ', '.join('?' * len(row_ids))
    existing_rows = ds.query(
        'SELECT source_response_line_id FROM purchase_contract_lines '
        ' WHERE source_response_line_id IN ({0}) AND tenant_id = ?'.format(
            placeholders), row_ids + [current_tenant_id()])
    existing_line_ids = {
        int(row['source_response_line_id']) for row in existing_rows
        if row.get('source_response_line_id') is not None}
    if existing_line_ids:
        raise SupplierSourcingError(
            'CONTRACT_ALREADY_CREATED',
            '响应行 {0} 已生成合同行'.format(sorted(existing_line_ids)[0]),
            hint='同一报价行只允许生成一条合同行，请改用变更流程',
            status_code=400)

    groups: Dict[int, List[Dict[str, Any]]] = {}
    for row in awarded_rows:
        supplier_id = row.get('supplier_party_id')
        if supplier_id in (None, ''):
            continue
        groups.setdefault(int(supplier_id), []).append(row)
    if not groups:
        return []

    existing_contracts: Dict[int, Dict[str, Any]] = {}
    try:
        for row in ds.query(
                'SELECT id, contract_no, supplier_party_id '
                '  FROM purchase_contracts WHERE source_negotiation_id = ? '
                '   AND tenant_id = ?',
                [negotiation_id, current_tenant_id()]):
            existing_contracts[int(row['supplier_party_id'])] = row
    except Exception:
        existing_contracts = {}

    required_types = {
        str((rows[0].get('line_type') or 'goods')) for rows in groups.values()}
    doc_type_id, line_type_ids = _resolve_contract_type_ids(ds, required_types)

    stamp = _now_text()
    contract_date = today_str()
    default_to = (date.today() + timedelta(days=365)).isoformat()
    purchase_org_id = negotiation.get('purchase_org_id')

    results: List[Dict[str, Any]] = []
    edge_pairs: List[tuple] = []
    for supplier_id, rows in groups.items():
        if supplier_id in existing_contracts:
            existing = existing_contracts[supplier_id]
            results.append({
                'contract_id': int(existing['id']),
                'contract_no': existing.get('contract_no'),
                'supplier_party_id': supplier_id,
            })
            continue

        currency_id = rows[0].get('currency_id') or negotiation.get('currency_id')
        if currency_id in (None, ''):
            raise SupplierSourcingError(
                'CONTRACT_CURRENCY_REQUIRED',
                '供应商 {0} 的授标结果缺少币种，无法生成采购合同'.format(supplier_id))
        contract_no = (contract_nos or {}).get(supplier_id)
        if not contract_no:
            contract_no = _allocate_contract_numbers(ds, [supplier_id])[supplier_id]

        effective_from = rows[0].get('response_valid_from') or contract_date
        effective_to = rows[0].get('response_valid_to') or default_to
        line_amounts = [
            _amounts(float(row.get('awarded_qty') or 0),
                     float(row.get('unit_price') or 0),
                     row.get('tax_rate_percent'))
            for row in rows]
        net_amount = sum(item['net'] for item in line_amounts)
        tax_amount = sum(item['tax'] for item in line_amounts)
        gross_amount = sum(item['gross'] for item in line_amounts)
        contract_id = MetaRepository(ds, 'purchase_contract').insert({
            'contract_no': contract_no,
            'contract_title': '{0} - {1}'.format(
                negotiation.get('title') or '',
                _supplier_label(ds, supplier_id)),
            'supplier_party_id': supplier_id,
            'purchase_org_id': purchase_org_id,
            'org_id': purchase_org_id,
            'document_type_id': doc_type_id,
            'contract_date': contract_date,
            'effective_from': effective_from,
            'effective_to': effective_to,
            'currency_id': currency_id,
            'payment_term_id': (
                rows[0].get('response_payment_term_id')
                or negotiation.get('default_payment_term_id')),
            'incoterm_code': (
                rows[0].get('response_incoterm_code')
                or negotiation.get('incoterm_code')),
            'net_amount': net_amount,
            'tax_amount': tax_amount,
            'gross_amount': gross_amount,
            'status': 'draft',
            'approval_status': 'not_required',
            'over_release_mode': 'warn',
            'source_negotiation_id': negotiation_id,
            'created_by': user_id,
            'created_at': stamp,
        })

        for seq, row in enumerate(rows, start=1):
            qty = float(row.get('awarded_qty') or 0)
            unit_price = float(row.get('unit_price') or 0)
            tax_rate = row.get('tax_rate_percent')
            amounts = _amounts(qty, unit_price, tax_rate)
            line_type_id = line_type_ids[str(row.get('line_type') or 'goods')]
            contract_line_id = MetaRepository(ds, 'purchase_contract_line').insert({
                'contract_id': contract_id,
                'line_no': str(seq).zfill(5),
                'line_type_id': line_type_id,
                'item_id': row.get('item_id'),
                'description': row.get('description'),
                'uom_id': row.get('uom_id'),
                'measure': 'quantity',
                'contract_qty': qty,
                'contract_amount': amounts['net'],
                'unit_price': unit_price,
                'price_source': 'quotation',
                'tax_code_id': row.get('tax_code_id'),
                'tax_rate_percent': tax_rate,
                'net_amount': amounts['net'],
                'tax_amount': amounts['tax'],
                'gross_amount': amounts['gross'],
                'line_from': row.get('valid_from'),
                'line_to': row.get('valid_to'),
                'status': 'open',
                'source_response_line_id': row['response_line_id'],
                'created_by': user_id,
                'created_at': stamp,
            })
            if contract_line_id:
                edge_pairs.append(
                    (int(row['negotiation_line_id']), contract_line_id, qty))

        results.append({
            'contract_id': contract_id,
            'contract_no': contract_no,
            'supplier_party_id': supplier_id,
        })

    _write_contract_edges(ds, edge_pairs)
    return results


def _write_contract_edges(ds, pairs: List[tuple]) -> None:
    """谈判行 → 合同行（SOURCING_TO_CONTRACT，attach 模式；失败降级）。"""
    from meta.core.doc_flow_attach import attach_edge
    for negotiation_line_id, contract_line_id, qty in pairs:
        attach_edge(
            ds, None, 'SOURCING_TO_CONTRACT', negotiation_line_id,
            contract_line_id, qty, derived_by='supplier_award_service')
