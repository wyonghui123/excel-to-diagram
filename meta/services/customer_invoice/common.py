# -*- coding: utf-8 -*-
"""[MODULE] 销售发票服务共享错误类型与模块级 helper

[DESCRIPTION] 从 customer_invoice_service.py 抽出的 CustomerInvoiceError、数值/日期 helper、
行来源识别、血缘诊断与事务包裹。叶子逻辑模块：只依赖 constants 与核心库。
"""
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Dict, List

from meta.services.customer_invoice.constants import (
    CONSIGNMENT_DOC_FLOW_RULE_ID,
    CREDIT_DOC_FLOW_RULE_ID,
    DOC_FLOW_EDGE_TABLE,
    DOC_FLOW_RULE_ID,
    LINE_TABLE,
    LINEAGE_TARGET_BO,
    LINE_SOURCE_CONSIGNMENT,
    LINE_SOURCE_INVOICE,
    LINE_SOURCE_MANUAL,
    LINE_SOURCE_ORDER,
    LINE_SOURCE_ORDER_READONLY,
    LINE_SOURCE_PLAN,
    LINE_SOURCE_RETURN,
    LINE_SOURCE_SERVICE,
    LINE_SOURCE_SHIPMENT,
    PLAN_DOC_FLOW_RULE_ID,
    RETURN_DOC_FLOW_RULE_ID,
    SERVICE_DOC_FLOW_RULE_ID,
    SOURCE_CONSIGNMENT_CONSUMPTION,
    SOURCE_ORDER,
    SOURCE_PLAN,
    SOURCE_RETURN_SHIPMENT,
    SOURCE_SERVICE,
    SOURCE_TRANSFER_ORDER_LINE,
)


class CustomerInvoiceError(ValueError):
    """销售发票守卫拒绝写入。`field_name` / `rule` 供前端定位字段与规则。"""

    def __init__(self, message: str, field_name: str = '', rule: str = ''):
        super().__init__(message)
        self.field_name = field_name
        self.rule = rule

def _now() -> str:
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def _today() -> str:
    return date.today().strftime('%Y-%m-%d')


def _to_decimal(value: Any, field_name: str = 'qty') -> Decimal:
    if value is None or value == '':
        return Decimal('0')
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise CustomerInvoiceError('数量/金额必须是数字', field_name=field_name,
                                   rule='INVOICE_AMOUNT_MISMATCH')


def _round(value: Any, places: int = 4) -> Decimal:
    quantum = Decimal(1).scaleb(-places)
    return _to_decimal(value).quantize(quantum, rounding=ROUND_HALF_UP)


def _round_float(value: Any, places: int = 4) -> float:
    return float(_round(value, places))


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _date_text(value: Any) -> str:
    if isinstance(value, datetime):
        return value.strftime('%Y-%m-%d')
    if isinstance(value, date):
        return value.strftime('%Y-%m-%d')
    return str(value or '')[:10]

def _line_source_kind(line: Dict[str, Any], role: str) -> str:
    """识别行来源种类（优先级：退货 > 原票行 > 发货行 > 寄售消耗 > 服务确认 > 计划期次 > 订单行 > 手工）。"""
    source_type = str(line.get('source_doc_type') or '')
    if source_type == SOURCE_TRANSFER_ORDER_LINE:
        raise CustomerInvoiceError(
            '调拨行不能作为销售发票行来源，请先确认客户寄售消耗',
            field_name='source_doc_type', rule='INVOICE_SOURCE_NOT_BILLABLE')
    if source_type == SOURCE_RETURN_SHIPMENT:
        return LINE_SOURCE_RETURN
    if not _blank(line.get('original_invoice_line_id')):
        return LINE_SOURCE_INVOICE
    if not _blank(line.get('shipment_line_id')):
        return LINE_SOURCE_SHIPMENT
    if source_type == SOURCE_CONSIGNMENT_CONSUMPTION:
        return LINE_SOURCE_CONSIGNMENT
    if source_type == SOURCE_SERVICE:
        return LINE_SOURCE_SERVICE
    if not _blank(line.get('schedule_id')) or source_type == SOURCE_PLAN:
        return LINE_SOURCE_PLAN
    if not _blank(line.get('order_line_id')) or source_type == SOURCE_ORDER:
        return (LINE_SOURCE_ORDER_READONLY if role == 'debit_memo'
                else LINE_SOURCE_ORDER)
    return LINE_SOURCE_MANUAL

def _check_line_source_policy(role: Any, direction: Any,
                              lines: List[Dict[str, Any]],
                              policy: Dict[str, List[str]]) -> None:
    """按头表角色校验行来源组合；声明了策略但缺少角色时默认拒绝（fail-closed）。

    红字镜像行（角色 invoice 且 direction=-1）由内核从原发票行生成，
    其来源天然是原票行，不适用用户可选的来源策略。
    """
    if str(role or '') == 'invoice' and int(direction or 1) < 0:
        return
    if not policy:
        return
    allowed = policy.get(str(role or ''))
    if allowed is None:
        raise CustomerInvoiceError(
            '单据角色 %s 未声明行来源策略' % role,
            field_name='document_type_id',
            rule='INVOICE_LINE_SOURCE_POLICY_VIOLATION')
    for index, line in enumerate(lines or [], start=1):
        kind = _line_source_kind(line, str(role or ''))
        if kind not in allowed:
            raise CustomerInvoiceError(
                '第 %d 行来源 %s 不被角色 %s 允许（允许：%s）' % (
                    index, kind, role, ', '.join(allowed)),
                field_name='source_doc_type',
                rule='INVOICE_LINE_SOURCE_POLICY_VIOLATION')

def expected_lineage_edges(line: Dict[str, Any]) -> List[Dict[str, Any]]:
    """推导某发票行应存在的血缘边（口径与 `_write_doc_flow_edges` 一致）。

    优先级：原发票行（含退货发货行双写）> 计划期次 > 发货行 > 手工（无边）。
    """
    original_line_id = line.get('original_invoice_line_id')
    if not _blank(original_line_id):
        edges: List[Dict[str, Any]] = [{
            'field': 'original_invoice_line_id',
            'rule_id': CREDIT_DOC_FLOW_RULE_ID,
            'source_bo': 'customer_invoice_line',
            'source_id': str(original_line_id),
        }]
        if (str(line.get('source_doc_type') or '') == SOURCE_RETURN_SHIPMENT
                and not _blank(line.get('source_line_id'))):
            edges.append({
                'field': 'source_line_id',
                'rule_id': RETURN_DOC_FLOW_RULE_ID,
                'source_bo': 'shipment_line',
                'source_id': str(line.get('source_line_id')),
            })
        return edges
    schedule_id = line.get('schedule_id')
    if not _blank(schedule_id):
        is_service = str(line.get('source_doc_type') or '') == SOURCE_SERVICE
        return [{
            'field': 'schedule_id',
            'rule_id': (SERVICE_DOC_FLOW_RULE_ID if is_service
                        else PLAN_DOC_FLOW_RULE_ID),
            'source_bo': 'sales_order_schedule',
            'source_id': str(schedule_id),
        }]
    shipment_line_id = line.get('shipment_line_id')
    if not _blank(shipment_line_id):
        return [{
            'field': 'shipment_line_id',
            'rule_id': DOC_FLOW_RULE_ID,
            'source_bo': 'shipment_line',
            'source_id': str(shipment_line_id),
        }]
    if (str(line.get('source_doc_type') or '') == SOURCE_CONSIGNMENT_CONSUMPTION
            and not _blank(line.get('source_line_id'))):
        return [{
            'field': 'source_line_id',
            'rule_id': CONSIGNMENT_DOC_FLOW_RULE_ID,
            'source_bo': 'customer_consignment_consumption_line',
            'source_id': str(line.get('source_line_id')),
        }]
    return []

def lineage_violations(ds, invoice_id: Any) -> List[Dict[str, Any]]:
    """只读血缘诊断：行来源外键 ⇒ 存在对应 active doc_flow 边（反向不强制）。

    [S8 Wave D FR-9] 仅用于测试 / 诊断查询，不进入过账事务（AC-9.2）；
    边表缺失或库不可读时返回单条诊断而不抛异常（不阻塞历史数据）。
    """
    try:
        exists = bool(ds.query(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?",
            [DOC_FLOW_EDGE_TABLE]))
    except Exception:  # noqa: BLE001 - 库不可读按缺表处理
        exists = False
    if not exists:
        return [{
            'line_id': None, 'field': '', 'rule_id': '', 'source_bo': '',
            'source_id': '', 'reason': 'DOC_FLOW_EDGE_TABLE_MISSING',
        }]

    lines = ds.query(
        'SELECT id, original_invoice_line_id, source_doc_type, source_line_id, '
        'schedule_id, shipment_line_id FROM %s WHERE invoice_id = ? '
        'ORDER BY line_no, id' % LINE_TABLE, [invoice_id])
    violations: List[Dict[str, Any]] = []
    for line in lines:
        for edge in expected_lineage_edges(line):
            rows = ds.query(
                'SELECT id FROM %s WHERE rule_id = ? AND source_bo = ? '
                'AND source_id = ? AND target_bo = ? AND target_id = ? '
                "AND status = 'active'" % DOC_FLOW_EDGE_TABLE,
                [edge['rule_id'], edge['source_bo'], edge['source_id'],
                 LINEAGE_TARGET_BO, str(line['id'])])
            if not rows:
                violations.append(dict(edge, line_id=line['id'],
                                       reason='DOC_FLOW_EDGE_MISSING'))
    return violations

@contextmanager
def _atomic(ds):
    """服务层事务包裹：数据源实现 transaction() 时进入，否则透传。"""
    txn = getattr(ds, 'transaction', None)
    if txn is None:
        yield
        return
    with txn():
        yield
