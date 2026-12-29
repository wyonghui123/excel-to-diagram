# -*- coding: utf-8 -*-
"""供应商品类提交闸门（P0，默认 warn）。

Spec: docs/superpowers/specs/2026-12-05-supplier-category-spec.md §4.4
Plan: docs/superpowers/plans/2026-12-05-supplier-category-execution-plan.md §3.5

职责：
- 单据提交/确认（采购订单、采购合同、寻源授标）时，按行求「物料 → 物料组 → 供应商品类」；
- 逐行调用 ``VendorCategoryService.is_authorized()``（唯一授权判定入口，GATE-R09）；
- 每次判定写一条 ``vendor_category_authorization_events``（只增不改，GATE-R11）；
- ``off`` 不查不写；``warn`` 写事件并放行；``enforce`` 记录首个失败行后抛错。

结算类单据（收货/发票/付款/寄售）不接线（GATE-R07）。
"""

import json
import logging
from datetime import date
from typing import Any, Dict, Iterable, List, Optional

from meta.core.parameter_reader import read_parameter
from meta.services.vendor_category_service import VendorCategoryService

logger = logging.getLogger(__name__)

EVENT_TABLE = 'vendor_category_authorization_events'
MODE_PARAM = 'supplier.category.gate_mode'
OBJECTS_PARAM = 'supplier.category.gate_objects'
DEFAULT_MODE = 'warn'
DEFAULT_OBJECTS = ('purchase_order', 'purchase_contract', 'supplier_award')
VALID_MODES = ('off', 'warn', 'enforce')

REASON_CATEGORY_MISSING = 'SUPPLIER_CATEGORY_MISSING'

#: 拒绝原因的展示文案（仅用于错误消息 / warn 汇总）
REASON_LABELS = {
    'SUPPLIER_CATEGORY_MISSING': '物料未映射供应商品类',
    'SUPPLIER_CATEGORY_INACTIVE': '供应商品类已停用',
    'SUPPLIER_CATEGORY_CONTRACT_REQUIRED': '该品类要求先签订采购合同',
    'SUPPLIER_TEMPORARY_CONTRACT_FORBIDDEN': '临时供应商不得签订采购合同',
    'VENDOR_CATEGORY_VENDOR_STAGE_INVALID': '供应商当前阶段不允许该品类承诺',
    'VENDOR_CATEGORY_NOT_APPROVED': '供应商未取得该品类授权',
    'VENDOR_CATEGORY_EXPIRED': '供应商该品类授权已过期',
    'VENDOR_CATEGORY_TEMPORARY_FORBIDDEN': '临时供应商不得使用该品类',
}


class SupplierCategoryGateError(Exception):
    """enforce 模式下品类闸门拒绝提交（携带稳定错误码与首个失败行）。"""

    def __init__(self, code: str, message: str, *, field_name: str = 'item_id',
                 line_id: Any = None, item_id: Any = None,
                 supplier_category_id: Any = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.field_name = field_name
        self.line_id = line_id
        self.item_id = item_id
        self.supplier_category_id = supplier_category_id


def _parse_date(value: Any) -> Optional[date]:
    if value in (None, ''):
        return None
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def _parse_objects(value: Any) -> List[str]:
    if value in (None, ''):
        return list(DEFAULT_OBJECTS)
    if isinstance(value, (list, tuple, set)):
        return [str(item) for item in value if item]
    try:
        parsed = json.loads(str(value))
    except (TypeError, ValueError):
        logger.warning('[supplier_category_gate] gate_objects 解析失败，使用默认值: %r',
                       value)
        return list(DEFAULT_OBJECTS)
    if isinstance(parsed, list):
        return [str(item) for item in parsed if item]
    return list(DEFAULT_OBJECTS)


class SupplierCategoryGateService:
    """单据提交时的供应商品类授权判定（逐行 + 事件）。"""

    def __init__(self, data_source):
        self.ds = data_source

    # ── 公共入口 ──────────────────────────────────────────────

    def check_document(self, *, document_type: str, document_no: Any = None,
                       document_id: Any = None, party_id: Any = None,
                       org_id: Any = None, lines: Optional[Iterable[Dict]] = None,
                       relation_id: Any = None, as_of: Any = None,
                       actor: Any = None) -> Dict[str, Any]:
        """逐行判定并写授权事件。

        返回 ``{'mode', 'checked', 'warnings'}``；``off`` / 适用范围外 /
        解析不到供应商关系时返回 ``checked=0`` 且不写事件。
        """
        mode = self._read_mode()
        if mode == 'off':
            return {'mode': mode, 'checked': 0, 'warnings': []}

        if document_type not in self._read_objects():
            return {'mode': mode, 'checked': 0, 'warnings': []}

        if relation_id in (None, ''):
            relation_id = self._resolve_relation(party_id, org_id)
        if relation_id in (None, ''):
            return {'mode': mode, 'checked': 0, 'warnings': []}

        rows = [line for line in (lines or []) if isinstance(line, dict)]
        if not rows:
            return {'mode': mode, 'checked': 0, 'warnings': []}

        check_date = _parse_date(as_of) or date.today()
        category_map = self._load_category_map(rows)
        service = VendorCategoryService(self.ds)
        warnings: List[Dict[str, Any]] = []

        for line in rows:
            line_id = line.get('line_id', line.get('id'))
            item_id = line.get('item_id')
            key = str(item_id) if item_id not in (None, '') else ''
            category_id = category_map.get(key)

            if category_id in (None, ''):
                result = {'decision': 'deny', 'reason': REASON_CATEGORY_MISSING,
                          'as_of': check_date, 'asl_id': None,
                          'supplier_category_id': None}
            else:
                result = service.is_authorized(
                    relation_id, category_id, check_date)

            allowed = result.get('decision') == 'allow'
            # YAML/DDL 只允许 allow/deny；warn 模式下的拒绝记为 deny，
            # 由 gate_mode 列区分「是否实际拦截」。
            decision = 'allow' if allowed else 'deny'
            self._write_event(
                relation_id=relation_id,
                category_id=result.get('supplier_category_id', category_id),
                asl_id=result.get('asl_id'),
                decision=decision,
                reason=result.get('reason'),
                mode=mode,
                as_of=result.get('as_of') or check_date,
                document_type=document_type,
                document_id=document_id,
                document_no=document_no,
                line_id=line_id,
                item_id=item_id,
                org_id=org_id,
            )

            if allowed:
                continue

            reason = result.get('reason') or REASON_CATEGORY_MISSING
            warning = {
                'line_id': line_id,
                'item_id': item_id,
                'supplier_category_id': category_id,
                'reason': reason,
                'message': self._message(reason, document_no, line_id,
                                         category_id),
            }
            if mode == 'enforce':
                raise SupplierCategoryGateError(
                    reason, warning['message'], line_id=line_id,
                    item_id=item_id, supplier_category_id=category_id)
            warnings.append(warning)

        return {'mode': mode, 'checked': len(rows), 'warnings': warnings}

    # ── 内部 ────────────────────────────────────────────────

    def _read_mode(self) -> str:
        try:
            mode = read_parameter(self.ds, MODE_PARAM, DEFAULT_MODE)
        except Exception as error:  # noqa: BLE001 - 读侧 fail-open
            logger.warning('[supplier_category_gate] 读取 gate_mode 失败: %s', error)
            return DEFAULT_MODE
        mode = str(mode or DEFAULT_MODE).strip().lower()
        return mode if mode in VALID_MODES else DEFAULT_MODE

    def _read_objects(self) -> List[str]:
        try:
            value = read_parameter(self.ds, OBJECTS_PARAM, list(DEFAULT_OBJECTS))
        except Exception as error:  # noqa: BLE001
            logger.warning('[supplier_category_gate] 读取 gate_objects 失败: %s', error)
            return list(DEFAULT_OBJECTS)
        return _parse_objects(value)

    def _resolve_relation(self, party_id: Any, org_id: Any) -> Any:
        from meta.services.supplier_gate_service import SupplierGateService
        resolved = SupplierGateService(self.ds).resolve_vendor_relation(
            party_id=party_id, org_id=org_id)
        if not resolved:
            return None
        return resolved.get('relation_id')

    def _table_available(self, table: str) -> bool:
        try:
            self.ds.query('SELECT 1 FROM %s LIMIT 0' % table)
            return True
        except Exception as error:  # noqa: BLE001
            if 'no such table' in str(error).lower():
                return False
            raise

    def _load_category_map(self, rows: List[Dict]) -> Dict[str, Any]:
        item_ids = sorted({
            int(line['item_id']) for line in rows
            if line.get('item_id') not in (None, '')
            and str(line.get('item_id')).strip().isdigit()
        })
        if not item_ids or not self._table_available('items'):
            return {}
        placeholders = ','.join('?' for _ in item_ids)
        try:
            records = self.ds.query(
                'SELECT i.id AS item_id, i.item_group_id, '
                'g.supplier_category_id AS supplier_category_id '
                'FROM items i '
                'LEFT JOIN item_groups g ON g.id = i.item_group_id '
                'WHERE i.id IN (%s)' % placeholders,
                item_ids,
            )
        except Exception as error:  # noqa: BLE001 - 迁移未完成时 fail-open
            logger.warning('[supplier_category_gate] 求品类失败，按无映射处理: %s',
                           error)
            return {}
        return {
            str(row['item_id']): row.get('supplier_category_id')
            for row in records
        }

    def _write_event(self, *, relation_id, category_id, asl_id, decision,
                     reason, mode, as_of, document_type, document_id,
                     document_no, line_id, item_id, org_id) -> None:
        if not self._table_available(EVENT_TABLE):
            logger.warning('[supplier_category_gate] 事件表不存在，跳过写事件')
            return
        self.ds.insert(EVENT_TABLE, {
            'vendor_relation_id': relation_id,
            'supplier_category_id': category_id,
            'asl_id': asl_id,
            'decision': decision,
            'reason_code': reason,
            'gate_mode': mode,
            'as_of': _parse_date(as_of).isoformat() if _parse_date(as_of) else None,
            'document_type': document_type,
            'document_id': document_id,
            'document_no': document_no,
            'document_line_id': line_id,
            'item_id': item_id,
            'org_id': org_id,
        })

    def _message(self, reason: str, document_no: Any, line_id: Any,
                 category_id: Any) -> str:
        label = REASON_LABELS.get(reason, reason)
        document = document_no or '当前单据'
        line = '' if line_id in (None, '') else '第 %s 行' % line_id
        category = '' if category_id in (None, '') else '（品类 #%s）' % category_id
        return '%s %s：%s%s' % (document, line, label, category)