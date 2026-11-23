# -*- coding: utf-8 -*-
"""供应商寄售消耗确认 —— 所有权转移的唯一写库存入口。

依据: docs/specs/spec-supplier-consignment-2026-11-20.md §3.2 / §4.1 / §6.2 / §13 S3

口径:
  ① 消耗确认按事件（每行一次库存执行），结算按期间（P0-3 消费本事实）；
  ② `target_type` 走 `CONSUME_TARGET_HANDLERS` 注册表，阶段 1 只有
     owned / scrap；扩展目标 = 注册 handler，不改 if/elif；
  ③ 价格在 confirm 时快照（`inventory.consignment_price_source`，默认
     `rate_record,po`），结算不重新取价（D4）；
  ④ 幂等：头 `idempotency_key` 唯一；重复 confirm 直接返回既有结果；
  ⑤ 红冲只允许未结算行（存在结算行引用 => CONSIGN_SETTLED_LOCKED），
     生成反向库存分录，不改原行。
"""

import json
import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

from meta.core.document_lifecycle import (
    DocumentLifecycleService,
    LifecycleHooks,
)
from meta.core.meta_repository import MetaRepository
from meta.core.tenant_sql_guard import apply_tenant_scope
from meta.core.transition_service import TransitionConflict, TransitionService
from meta.services.inventory_guard_service import InventoryError

logger = logging.getLogger(__name__)

STATUS_DRAFT = 'draft'
STATUS_CONFIRMED = 'confirmed'
STATUS_REVERSED = 'reversed'

TARGET_OWNED = 'owned'
TARGET_SCRAP = 'scrap'

SEGMENT_SUPPLIER_CONSIGNMENT = 'supplier_consignment'
SEGMENT_OWNED = 'owned'
DEFAULT_OWNED_SEGMENT = {
    'stock_segment_type': SEGMENT_OWNED,
    'project_id': 0,
    'project_task_id': 0,
    'sales_order_line_id': 0,
    'owner_party_id': 0,
}
CONSIGN_CONSUME_TYPE = 'CONSIGN_CONSUME'
PRICE_SOURCE_PARAM = 'inventory.consignment_price_source'
DEFAULT_PRICE_SOURCES = ('rate_record', 'po')
RATE_TABLE_CODE = 'CP_CONSIGN_2026'

CONSIGN_INVALID = 'CONSIGN_INVALID'
CONSIGN_LINES_REQUIRED = 'CONSIGN_LINES_REQUIRED'
CONSIGN_IDEMPOTENCY_REQUIRED = 'CONSIGN_IDEMPOTENCY_REQUIRED'
CONSIGN_TARGET_UNSUPPORTED = 'CONSIGN_TARGET_UNSUPPORTED'
CONSIGN_STATE_INVALID = 'CONSIGN_STATE_INVALID'
CONSIGN_SETTLED_LOCKED = 'CONSIGN_SETTLED_LOCKED'
CONSIGN_PRICE_UNRESOLVED = 'CONSIGN_PRICE_UNRESOLVED'
CONSIGN_QTY_MISMATCH = 'CONSIGN_QTY_MISMATCH'
CONSIGN_ITEM_NOT_ENABLED = 'CONSIGN_ITEM_NOT_ENABLED'


def _to_int(value: Any) -> int:
    if value is None or value == '':
        return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _num(value: Any) -> Optional[float]:
    if value is None or value == '':
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _now() -> str:
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


class ConsignmentConsumptionError(ValueError):
    """消耗单守卫拒绝写入。`field_name` / `rule` 供前端定位。"""

    def __init__(self, message: str, field_name: str = '', rule: str = ''):
        super().__init__(message)
        self.message = message
        self.field_name = field_name
        self.rule = rule


class ConsignmentConsumptionService:
    """寄售消耗 create / confirm / reverse。构造函数可注入替身。"""

    def __init__(self, data_source=None, posting_service=None,
                 segment_service=None):
        self._ds = data_source
        self._posting = posting_service
        self._segments = segment_service

    @property
    def ds(self):
        if self._ds is None:
            from meta.core.datasource import get_data_source
            from meta.core.db_path import get_meta_db_path
            self._ds = get_data_source('sqlite', database=get_meta_db_path())
        return self._ds

    # ------------------------------------------------------------------
    # 依赖
    # ------------------------------------------------------------------
    def _posting_service(self):
        if self._posting is not None:
            return self._posting
        from meta.services.inventory_posting_service import (
            InventoryPostingService)
        self._posting = InventoryPostingService(self.ds)
        return self._posting

    def _segment_service(self):
        if self._segments is not None:
            return self._segments
        from meta.services.stock_segment_service import StockSegmentService
        self._segments = StockSegmentService(self.ds)
        return self._segments

    def _scoped_query(self, table: str, sql: str,
                      params: Optional[list] = None):
        sql, params = apply_tenant_scope(
            sql, list(params or []), table, data_source=self.ds)
        return self.ds.query(sql, params)

    # ------------------------------------------------------------------
    # 读取
    # ------------------------------------------------------------------
    def _load_header(self, consumption_id: Any = None,
                     consumption_no: Any = None) -> Optional[Dict[str, Any]]:
        if _to_int(consumption_id):
            rows = self._scoped_query(
                'consignment_consumptions',
                'SELECT * FROM consignment_consumptions WHERE id = ?',
                [_to_int(consumption_id)])
        elif consumption_no:
            rows = self._scoped_query(
                'consignment_consumptions',
                'SELECT * FROM consignment_consumptions WHERE consumption_no = ?',
                [consumption_no])
        else:
            return None
        return rows[0] if rows else None

    def _load_lines(self, consumption_id: int) -> List[Dict[str, Any]]:
        return self._scoped_query(
            'consignment_consumption_lines',
            'SELECT * FROM consignment_consumption_lines WHERE consignment_id = ? '
            'ORDER BY line_no', [consumption_id])

    @staticmethod
    def _summary(header: Dict[str, Any], *, idempotent: bool,
                 lines: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
        data = {
            'id': _to_int(header.get('id')),
            'consumption_no': header.get('consumption_no'),
            'status': header.get('status'),
            'idempotent': idempotent,
        }
        if lines is not None:
            data['line_count'] = len(lines)
            data['lines'] = lines
        return data

    # ------------------------------------------------------------------
    # 取号
    # ------------------------------------------------------------------
    def _allocate_no(self, consumption_date: Any) -> str:
        from meta.services.document_number_service import DocumentNumberService
        return DocumentNumberService(self.ds).allocate_for(
            'consignment_consumption',
            {'consumption_date': consumption_date}, required=True)

    # ------------------------------------------------------------------
    # create
    # ------------------------------------------------------------------
    def create(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """建草稿消耗单；同一 `idempotency_key` 重复调用返回既有单。"""
        payload = dict(payload or {})
        org_id = _to_int(payload.get('org_id'))
        supplier_id = _to_int(payload.get('supplier_party_id'))
        if not org_id or not supplier_id:
            raise ConsignmentConsumptionError(
                '寄售消耗必须指定库存组织与供应商',
                field_name='org_id' if not org_id else 'supplier_party_id',
                rule=CONSIGN_INVALID)

        lines = list(payload.get('lines') or [])
        if not lines:
            raise ConsignmentConsumptionError(
                '寄售消耗至少需要一行', field_name='lines',
                rule=CONSIGN_LINES_REQUIRED)

        idem = str(payload.get('idempotency_key') or '').strip()
        if not idem:
            source_type = str(payload.get('source_doc_type') or '').strip()
            source_id = _to_int(payload.get('source_doc_id'))
            if source_type and source_id:
                idem = '%s:%s' % (source_type, source_id)
            else:
                raise ConsignmentConsumptionError(
                    '缺少幂等键（idempotency_key）', field_name='idempotency_key',
                    rule=CONSIGN_IDEMPOTENCY_REQUIRED)

        existing = self._scoped_query(
            'consignment_consumptions',
            'SELECT * FROM consignment_consumptions WHERE idempotency_key = ?',
            [idem])
        if existing:
            header = existing[0]
            return self._summary(header, idempotent=True,
                                 lines=self._load_lines(header['id']))

        consumption_date = payload.get('consumption_date') or _now()[:10]
        prepared = [self._validate_line(line) for line in lines]
        consumption_no = self._allocate_no(consumption_date)

        with self.ds.transaction():
            header_id = MetaRepository(
                self.ds, 'consignment_consumption').insert({
                    'consumption_no': consumption_no,
                    'org_id': org_id,
                    'supplier_party_id': supplier_id,
                    'consumption_date': consumption_date,
                    'status': STATUS_DRAFT,
                    'source_doc_type': payload.get('source_doc_type'),
                    'source_doc_id': payload.get('source_doc_id'),
                    'idempotency_key': idem,
                    'remark': payload.get('remark'),
                    'created_at': _now(),
                    'updated_at': _now(),
                })
            line_repo = MetaRepository(self.ds, 'consignment_consumption_line')
            for index, line in enumerate(prepared, start=1):
                line_repo.insert({
                    'consignment_id': header_id,
                    'line_no': index,
                    'item_id': line['item_id'],
                    'uom_id': line['uom_id'],
                    'qty': line['qty'],
                    'lot_no': line.get('lot_no'),
                    'serial_no': line.get('serial_no'),
                    'location_id': line['location_id'],
                    'target_type': line['target_type'],
                    'target_ref_id': line.get('target_ref_id'),
                    'unit_price': 0,
                    'amount': 0,
                    'created_at': _now(),
                    'updated_at': _now(),
                })

        header = self._load_header(header_id)
        logger.info('[consignment] 创建消耗单 %s（%s 行）',
                    consumption_no, len(prepared))
        return self._summary(header, idempotent=False,
                             lines=self._load_lines(header_id))

    def _validate_line(self, raw: Dict[str, Any]) -> Dict[str, Any]:
        line = dict(raw or {})
        item_id = _to_int(line.get('item_id'))
        uom_id = _to_int(line.get('uom_id'))
        location_id = _to_int(line.get('location_id'))
        qty = _num(line.get('qty'))
        target = str(line.get('target_type') or '').strip()
        if not item_id or not uom_id or not location_id or qty is None or qty <= 0:
            raise ConsignmentConsumptionError(
                '消耗行缺少物料/单位/库位或数量非正',
                field_name='lines', rule=CONSIGN_INVALID)
        if target not in CONSUME_TARGET_HANDLERS:
            raise ConsignmentConsumptionError(
                '未注册的消耗目标: %s' % (target or '(空)'),
                field_name='target_type', rule=CONSIGN_TARGET_UNSUPPORTED)
        flags = self._segment_service().item_flags(item_id)
        if not flags.get('consignment_enabled'):
            raise ConsignmentConsumptionError(
                '物料 %s 未开启寄售白名单（items.consignment_enabled）' % item_id,
                field_name='item_id', rule=CONSIGN_ITEM_NOT_ENABLED)
        return {
            'item_id': item_id,
            'uom_id': uom_id,
            'location_id': location_id,
            'qty': qty,
            'lot_no': line.get('lot_no'),
            'serial_no': line.get('serial_no'),
            'target_type': target,
            'target_ref_id': _to_int(line.get('target_ref_id')) or None,
        }

    # ------------------------------------------------------------------
    # confirm
    # ------------------------------------------------------------------
    def confirm(self, consumption_id: Any = None,
                consumption_no: Any = None,
                transaction_date: Any = None) -> Dict[str, Any]:
        """草稿 → 已确认：走管线 9 步（校验 → 取价 → 过账 → 迁移）。

        [TP-13] 流程交由 `DocumentLifecycleService`，本类只保留领域钩子；
        事务归管线：任一步失败整体回滚，header 保持 draft、库存不半截。
        """
        header = self._load_header(consumption_id, consumption_no)
        if not header:
            raise ConsignmentConsumptionError(
                '寄售消耗单不存在', field_name='consumption_id',
                rule=CONSIGN_INVALID)
        header_id = _to_int(header.get('id'))
        lines = self._load_lines(header_id)

        if header.get('status') == STATUS_CONFIRMED:
            return self._summary(header, idempotent=True, lines=lines)

        def _txn_date(header):
            return (transaction_date or header.get('consumption_date')
                    or _now()[:10])

        def validate(header, lines):
            if header.get('status') != STATUS_DRAFT:
                raise ConsignmentConsumptionError(
                    '仅草稿消耗单可确认（当前 %s）' % header.get('status'),
                    field_name='status', rule=CONSIGN_STATE_INVALID)
            if not lines:
                raise ConsignmentConsumptionError(
                    '消耗单没有行，不能确认', field_name='lines',
                    rule=CONSIGN_LINES_REQUIRED)
            for line in lines:
                target = str(line.get('target_type') or '')
                if target not in CONSUME_TARGET_HANDLERS:
                    raise ConsignmentConsumptionError(
                        '未注册的消耗目标: %s' % target,
                        field_name='target_type',
                        rule=CONSIGN_TARGET_UNSUPPORTED)

        def compute(header, lines):
            txn_date = _txn_date(header)
            for line in lines:
                price = self._resolve_price(header, line, txn_date)
                line['unit_price'] = price['unit_price']
                line['price_source'] = price.get('price_source')
                line['price_ref_id'] = price.get('price_ref_id')
                line['amount'] = round(
                    float(line.get('qty') or 0) * price['unit_price'], 4)
            header['updated_at'] = _now()

        def posting_params(header, lines):
            return {'transaction_date': _txn_date(header)}

        def post(header, lines, params):
            txn_date = params.get('transaction_date')
            idem = str(header.get('idempotency_key') or 'CNS:%s' % header_id)
            result_lines: List[Dict[str, Any]] = []
            for line in lines:
                target = str(line.get('target_type') or '')
                handler = CONSUME_TARGET_HANDLERS.get(target)
                if handler is None:
                    raise ConsignmentConsumptionError(
                        '未注册的消耗目标: %s' % target,
                        field_name='target_type',
                        rule=CONSIGN_TARGET_UNSUPPORTED)
                price = {
                    'unit_price': line.get('unit_price'),
                    'price_source': line.get('price_source'),
                    'price_ref_id': line.get('price_ref_id'),
                }
                event_key = '%s:%s' % (idem, line.get('line_no'))
                out_id, in_id = handler(self, header, line, price, event_key,
                                        txn_date)
                self.ds.execute(
                    'UPDATE consignment_consumption_lines SET unit_price = ?, '
                    'price_source = ?, price_ref_id = ?, amount = ?, '
                    'transaction_out_id = ?, transaction_in_id = ?, '
                    'updated_at = ? WHERE id = ?',
                    [line['unit_price'], line.get('price_source'),
                     line.get('price_ref_id'), line.get('amount'), out_id,
                     in_id, _now(), line['id']])
                result_lines.append({
                    'line_id': _to_int(line['id']),
                    'line_no': _to_int(line.get('line_no')),
                    'unit_price': line['unit_price'],
                    'price_source': line.get('price_source'),
                    'amount': line.get('amount'),
                    'transaction_out_id': out_id,
                    'transaction_in_id': in_id,
                })
            return {'lines': result_lines}

        result = DocumentLifecycleService(
            self.ds, posting_service=self._posting_service()).confirm(
                'consignment_consumption', header_id,
                hooks=LifecycleHooks(
                    validate=validate, compute=compute,
                    posting_params=posting_params,
                    qty_basis=lambda line: _num(line.get('qty')) or 0.0,
                    post=post))

        if not result.success:
            if isinstance(result.cause, InventoryError):
                raise result.cause
            raise ConsignmentConsumptionError(
                result.message or '寄售消耗确认失败',
                rule=result.error_code or CONSIGN_INVALID)

        header = self._load_header(header_id)
        result_lines = list((result.posting or {}).get('lines') or [])
        logger.info('[consignment] 确认消耗单 %s（%s 行）',
                    header.get('consumption_no'), len(result_lines))
        return self._summary(header, idempotent=False, lines=result_lines)

    # ------------------------------------------------------------------
    # 消耗目标 handler（阶段 1：owned / scrap）
    # ------------------------------------------------------------------
    def _handle_owned(self, header: Dict[str, Any], line: Dict[str, Any],
                      price: Dict[str, Any], event_key: str,
                      txn_date: Any):
        """转自有：成对段转移，寄售减 / 自有增。"""
        supplier_id = _to_int(header.get('supplier_party_id'))
        from_segment = {
            'stock_segment_type': SEGMENT_SUPPLIER_CONSIGNMENT,
            'project_id': 0, 'project_task_id': 0,
            'sales_order_line_id': 0, 'owner_party_id': supplier_id,
        }
        payload = {
            'from_segment': from_segment,
            'to_segment': dict(DEFAULT_OWNED_SEGMENT),
            'org_id': _to_int(header.get('org_id')),
            'item_id': _to_int(line.get('item_id')),
            'uom_id': _to_int(line.get('uom_id')),
            'location_id': _to_int(line.get('location_id')),
            'batch_id': self._batch_id(header, line),
            'qty': _num(line.get('qty')),
            'source_event_key': event_key,
            'source_doc_type': 'consignment_consumption',
            'source_doc_id': _to_int(header.get('id')),
            'source_line_id': _to_int(line.get('line_no')),
            'transaction_date': txn_date,
            'remark': '寄售消耗(%s)' % price.get('price_source'),
        }
        result = self._segment_service().consume_consignment(payload)
        txns = list((result.get('result') or {}).get('transactions') or [])
        self._assert_txn_qty(line, txns)
        out_id = next((_to_int(t.get('id')) for t in txns
                       if t.get('direction') == 'out'), None)
        in_id = next((_to_int(t.get('id')) for t in txns
                      if t.get('direction') == 'in'), None)
        return out_id, in_id

    def _handle_scrap(self, header: Dict[str, Any], line: Dict[str, Any],
                      price: Dict[str, Any], event_key: str,
                      txn_date: Any):
        """报废：单边 CONSIGN_CONSUME 出库，寄售段减少。"""
        entry = {
            'transaction_type': CONSIGN_CONSUME_TYPE,
            'direction': 'out',
            'transaction_date': txn_date,
            'org_id': _to_int(header.get('org_id')),
            'location_id': _to_int(line.get('location_id')),
            'item_id': _to_int(line.get('item_id')),
            'uom_id': _to_int(line.get('uom_id')),
            'qty': _num(line.get('qty')),
            'base_qty': _num(line.get('qty')),
            'batch_id': self._batch_id(header, line),
            'stock_status': 'unrestricted',
            'stock_segment_type': SEGMENT_SUPPLIER_CONSIGNMENT,
            'owner_party_id': _to_int(header.get('supplier_party_id')),
            'source_line_id': _to_int(line.get('line_no')),
            'remark': '寄售直接消耗(%s)' % price.get('price_source'),
        }
        result = self._posting_service().post([entry], {
            'source_doc_type': 'consignment_consumption',
            'source_doc_id': _to_int(header.get('id')),
            'source_event_key': event_key,
            'transaction_date': txn_date,
        })
        txns = list(result.get('transactions') or [])
        self._assert_txn_qty(line, txns)
        out_id = next((_to_int(t.get('id')) for t in txns
                       if t.get('direction') == 'out'), None)
        return out_id, None

    @staticmethod
    def _assert_txn_qty(line: Dict[str, Any], txns: List[Dict[str, Any]]):
        """行数量必须等于库存事务量（§3.2 数量事实唯一）。"""
        if not txns:
            return
        posted = sum(float(t.get('qty') or t.get('base_qty') or 0)
                     for t in txns if t.get('direction') == 'out')
        if abs(posted - float(line.get('qty') or 0)) > 1e-9:
            raise ConsignmentConsumptionError(
                '消耗行数量 %s 与库存事务量 %s 不一致'
                % (line.get('qty'), posted),
                field_name='qty', rule=CONSIGN_QTY_MISMATCH)

    def _batch_id(self, header: Dict[str, Any],
                  line: Dict[str, Any]) -> Optional[int]:
        lot_no = str(line.get('lot_no') or '').strip()
        if not lot_no:
            return None
        try:
            rows = self.ds.query(
                'SELECT id FROM batches WHERE batch_no = ? AND item_id = ? '
                'AND org_id = ?',
                [lot_no, _to_int(line.get('item_id')),
                 _to_int(header.get('org_id'))])
        except Exception as exc:  # noqa: BLE001 - 精简夹具
            logger.debug('[consignment] 批次反查失败: %s', exc)
            return None
        return _to_int(rows[0].get('id')) if rows else None

    # ------------------------------------------------------------------
    # 取价（D4：消耗时点快照）
    # ------------------------------------------------------------------
    def _price_sources(self) -> List[str]:
        value = None
        try:
            from meta.services.control_parameter_service import (
                ControlParameterResolver)
            value = ControlParameterResolver(self.ds).resolve(
                PRICE_SOURCE_PARAM, {})
        except Exception as exc:  # noqa: BLE001 - 参数表缺失
            logger.debug('[consignment] 读取取价来源失败: %s', exc)
        text = str(value or '').strip()
        sources = [item.strip() for item in text.split(',') if item.strip()]
        return sources or list(DEFAULT_PRICE_SOURCES)

    def _resolve_price(self, header: Dict[str, Any], line: Dict[str, Any],
                       txn_date: Any) -> Dict[str, Any]:
        for source in self._price_sources():
            if source == 'rate_record':
                hit = self._price_from_rate_record(header, line, txn_date)
            elif source == 'po':
                hit = self._price_from_po(header, line)
            else:
                hit = None
            if hit:
                return hit
        raise ConsignmentConsumptionError(
            '消耗行 %s 无法解析价格（来源顺序 %s）'
            % (line.get('line_no'), ','.join(self._price_sources())),
            field_name='unit_price', rule=CONSIGN_PRICE_UNRESOLVED)

    def _price_from_rate_record(self, header: Dict[str, Any],
                                line: Dict[str, Any],
                                txn_date: Any) -> Optional[Dict[str, Any]]:
        try:
            tables = self.ds.query(
                "SELECT id FROM rate_tables WHERE code = ? AND status = 'approved'",
                [RATE_TABLE_CODE])
        except Exception as exc:  # noqa: BLE001 - 未建取价表
            logger.debug('[consignment] 读取寄售价目表失败: %s', exc)
            return None
        if not tables:
            return None
        table_id = tables[0]['id']
        rows = self.ds.query(
            "SELECT id, keys, rate, rate_qty, valid_from, valid_to "
            "  FROM rate_records "
            " WHERE rate_table_id = ? AND status = 'active' "
            ' ORDER BY priority ASC, id ASC', [table_id])
        day = str(txn_date or '')[:10]
        for row in rows:
            if not self._record_matches(row, header, line, day):
                continue
            rate = _num(row.get('rate'))
            rate_qty = _num(row.get('rate_qty')) or 1.0
            if rate is None or rate_qty <= 0:
                continue
            return {
                'unit_price': round(rate / rate_qty, 6),
                'price_source': 'rate_record',
                'price_ref_id': _to_int(row.get('id')),
            }
        return None

    @staticmethod
    def _record_matches(record: Dict[str, Any], header: Dict[str, Any],
                        line: Dict[str, Any], day: str) -> bool:
        raw_keys = record.get('keys')
        keys = raw_keys if isinstance(raw_keys, dict) else {}
        if not keys and isinstance(raw_keys, str) and raw_keys.strip():
            try:
                keys = json.loads(raw_keys)
            except (TypeError, ValueError):
                keys = {}
        expected = {
            'supplier_party_id': _to_int(header.get('supplier_party_id')),
            'item_id': _to_int(line.get('item_id')),
            'org_id': _to_int(header.get('org_id')),
        }
        for key, want in expected.items():
            if key not in keys or keys.get(key) in (None, ''):
                continue
            if _to_int(keys.get(key)) != want:
                return False
        valid_from = str(record.get('valid_from') or '')[:10]
        valid_to = str(record.get('valid_to') or '')[:10]
        if day and valid_from and valid_from > day:
            return False
        if day and valid_to and valid_to < day:
            return False
        return True

    def _price_from_po(self, header: Dict[str, Any],
                       line: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        source_type = str(header.get('source_doc_type') or '')
        source_id = _to_int(header.get('source_doc_id'))
        if source_type not in ('receipt', 'purchase_delivery') or not source_id:
            return None
        try:
            rows = self.ds.query(
                'SELECT pol.unit_price FROM receipt_lines rl '
                '  JOIN purchase_order_lines pol ON pol.id = rl.order_line_id '
                ' WHERE rl.receipt_id = ? AND rl.item_id = ? '
                ' ORDER BY rl.id DESC LIMIT 1',
                [source_id, _to_int(line.get('item_id'))])
        except Exception as exc:  # noqa: BLE001 - 视图缺失
            logger.debug('[consignment] 采购价回退失败: %s', exc)
            return None
        price = _num(rows[0].get('unit_price')) if rows else None
        if price is None:
            return None
        return {'unit_price': round(price, 6), 'price_source': 'po',
                'price_ref_id': None}

    # ------------------------------------------------------------------
    # reverse
    # ------------------------------------------------------------------
    def reverse(self, consumption_id: Any = None,
                consumption_no: Any = None, reason: str = '',
                transaction_date: Any = None) -> Dict[str, Any]:
        """已确认 → 已红冲：生成反向库存分录；已结算行拒绝。"""
        header = self._load_header(consumption_id, consumption_no)
        if not header:
            raise ConsignmentConsumptionError(
                '寄售消耗单不存在', field_name='consumption_id',
                rule=CONSIGN_INVALID)
        header_id = _to_int(header.get('id'))
        lines = self._load_lines(header_id)

        if header.get('status') == STATUS_REVERSED:
            return self._summary(header, idempotent=True, lines=lines)
        if header.get('status') != STATUS_CONFIRMED:
            raise ConsignmentConsumptionError(
                '仅已确认消耗单可红冲（当前 %s）' % header.get('status'),
                field_name='status', rule=CONSIGN_STATE_INVALID)

        line_ids = [_to_int(line['id']) for line in lines]
        if line_ids and self._settled(line_ids):
            raise ConsignmentConsumptionError(
                '消耗行已被结算单引用，必须先红字结算再红冲消耗',
                field_name='status', rule=CONSIGN_SETTLED_LOCKED)

        txn_ids = []
        for line in lines:
            for key in ('transaction_out_id', 'transaction_in_id'):
                tx_id = _to_int(line.get(key))
                if tx_id:
                    txn_ids.append(tx_id)

        idem = str(header.get('idempotency_key') or 'CNS:%s' % header_id)
        txn_date = transaction_date or _now()[:10]
        with self.ds.transaction():
            if txn_ids:
                self._posting_service().reverse(txn_ids, {
                    'source_doc_type': 'consignment_consumption',
                    'source_doc_id': header_id,
                    'source_event_key': '%s:reverse' % idem,
                    'transaction_date': txn_date,
                    'remark': ('寄售消耗红冲 %s' % (reason or '')).strip(),
                })
            # [P3-2b] 表头状态写入统一走 TransitionService（guard → CAS）；
            # 备注沿用原 COALESCE 语义：有原因 → 追加，无原因 → 保持原值。
            new_remark = (('%s 红冲: %s' % (header.get('remark') or '',
                                           reason)).strip()
                          if reason else header.get('remark'))
            try:
                TransitionService(
                    self.ds, 'consignment_consumption',
                    'consignment_consumptions').apply(
                        'reverse', header_id,
                        from_state=str(header.get('status') or ''),
                        to_state=STATUS_REVERSED,
                        extra_sets={'remark': new_remark})
            except TransitionConflict as error:
                raise ConsignmentConsumptionError(
                    '状态已被并发修改，请刷新后重试', field_name='status',
                    rule=CONSIGN_STATE_INVALID) from error

        header = self._load_header(header_id)
        logger.info('[consignment] 红冲消耗单 %s', header.get('consumption_no'))
        return self._summary(header, idempotent=False,
                             lines=self._load_lines(header_id))

    def _settled(self, line_ids: List[int]) -> bool:
        placeholders = ', '.join('?' for _ in line_ids)
        try:
            rows = self.ds.query(
                'SELECT 1 FROM consignment_settlement_lines '
                'WHERE consumption_line_id IN (%s) LIMIT 1' % placeholders,
                line_ids)
        except Exception as exc:  # noqa: BLE001 - 结算表未建
            logger.debug('[consignment] 结算行查询跳过: %s', exc)
            return False
        return bool(rows)


#: 消耗目标 → handler（扩展目标只注册 handler，不改 if/elif）
CONSUME_TARGET_HANDLERS = {
    TARGET_OWNED: ConsignmentConsumptionService._handle_owned,
    TARGET_SCRAP: ConsignmentConsumptionService._handle_scrap,
}
