# -*- coding: utf-8 -*-
"""客户寄售消耗确认 —— 消耗事实写库存 / 确认价格的唯一写入口。

依据: docs/specs/spec-customer-consignment-2026-11-21.md §7 / §8 / §9 / §19.4

口径:
  ① 消耗确认按事件（每行一次库存执行），补货 / 回收走调拨，不产生发票；
  ② 库存复用 `CONSIGN_CONSUME` 出库，但客户现场仓库存已在自有段（owned），
     因此分录方向固定 out + owned，不带所有权方（与供应商寄售段区分）；
  ③ 价格在 confirm 时快照（`inventory.customer_consignment_price_source`，
     默认 `rate_record,price_list`），开票不重新取价；
  ④ 幂等：头 `idempotency_key` 唯一；重复 confirm 直接返回既有结果；
     库存分录按 `(source_event_key, source_line_id)` 幂等；
  ⑤ 红冲只允许未开票行（存在发票 doc_flow 边 => CC_INVOICED_LOCKED），
     写反向库存分录，不改原行。
"""

import json
import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

from meta.core.document_lifecycle import (
    DocumentLifecycleService,
    LifecycleHooks,
)
from meta.core.line_reader import load_lines
from meta.core.repository_support import table_exists
from meta.core.settlement_summary import build_summary
from meta.core.data_access import scoped_query
from meta.core.transition_service import TransitionConflict, TransitionService
from meta.services.inventory_aging_service import InventoryAgingService
from meta.core.inventory_errors import InventoryError
from meta.core.coercion import as_float, as_int, now_str
from meta.core.tenant_sql_guard import tenant_condition

logger = logging.getLogger(__name__)

STATUS_DRAFT = 'draft'
STATUS_CONFIRMED = 'confirmed'
STATUS_REVERSED = 'reversed'

DOC_TYPE = 'customer_consignment_consumption'
LINE_DOC_TYPE = 'customer_consignment_consumption_line'

SEGMENT_OWNED = 'owned'
CONSIGN_CONSUME_TYPE = 'CONSIGN_CONSUME'

PRICE_SOURCE_PARAM = 'inventory.customer_consignment_price_source'
DEFAULT_PRICE_SOURCES = ('rate_record', 'price_list')

#: 消耗单头 / 行表
HEADER_TABLE = 'customer_consignment_consumptions'
LINE_TABLE = 'customer_consignment_consumption_lines'
SITE_TABLE = 'customer_consignment_sites'
BALANCE_TABLE = 'inventory_balances'
EDGE_TABLE = 'doc_flow_edges'

#: 错误码（spec §10 / §19.4）
CC_NOT_FOUND = 'CC_NOT_FOUND'
CC_STATE_INVALID = 'CC_STATE_INVALID'
CC_SITE_INVALID = 'CC_SITE_INVALID'
CC_CUSTOMER_MISMATCH = 'CC_CUSTOMER_MISMATCH'
CC_STOCK_INSUFFICIENT = 'CC_STOCK_INSUFFICIENT'
CC_PRICE_MISSING = 'CC_PRICE_MISSING'
CC_QTY_MISMATCH = 'CC_QTY_MISMATCH'
CC_INVOICED_LOCKED = 'CC_INVOICED_LOCKED'


def _to_int(value: Any) -> int:
    return as_int(value, default=0)


def _day(value: Any) -> str:
    if value is None or value == '':
        return datetime.now().strftime('%Y-%m-%d')
    return str(value)[:10]


class CustomerConsignmentError(ValueError):
    """客户寄售消耗守卫拒绝写入。`field_name` / `rule` 供前端定位。"""

    def __init__(self, message: str, field_name: str = '', rule: str = ''):
        super().__init__(message)
        self.message = message
        self.field_name = field_name
        self.rule = rule


class CustomerConsignmentService:
    """客户寄售消耗 create / confirm / reverse / balance。

    构造函数可注入数据源与过账服务（单测替身）。
    """

    def __init__(self, data_source=None, posting_service=None):
        self._ds = data_source
        self._posting = posting_service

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

    def _scoped_query(self, table: str, sql: str,
                      params: Optional[list] = None):
        return scoped_query(self.ds, table, sql, params)

    def _table_exists(self, table: str) -> bool:
        return table_exists(self.ds, table)

    # ------------------------------------------------------------------
    # 读取
    # ------------------------------------------------------------------
    def _load_header(self, consumption_id: Any = None,
                     consumption_no: Any = None
                     ) -> Optional[Dict[str, Any]]:
        if _to_int(consumption_id):
            rows = self._scoped_query(
                HEADER_TABLE,
                'SELECT * FROM %s WHERE id = ?' % HEADER_TABLE,
                [_to_int(consumption_id)])
        elif consumption_no:
            rows = self._scoped_query(
                HEADER_TABLE,
                'SELECT * FROM %s WHERE consumption_no = ?' % HEADER_TABLE,
                [consumption_no])
        else:
            return None
        return rows[0] if rows else None

    def _load_lines(self, consumption_id: int) -> List[Dict[str, Any]]:
        return load_lines(self.ds, 'customer_consignment_consumption',
                          consumption_id, order_by='line_no')

    @staticmethod
    def _summary(header: Dict[str, Any], *, idempotent: bool,
                 lines: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
        return build_summary(header, idempotent=idempotent,
                             doc_no_field='consumption_no',
                             number=as_float, lines=lines)

    # ------------------------------------------------------------------
    # 取号
    # ------------------------------------------------------------------
    def _allocate_no(self, consumption_date: Any) -> str:
        from meta.services.document_number_service import DocumentNumberService
        return DocumentNumberService(self.ds).allocate_for(
            DOC_TYPE, {'consumption_date': consumption_date}, required=True)

    # ------------------------------------------------------------------
    # create_draft
    # ------------------------------------------------------------------
    def create_draft(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """建草稿消耗单；同一幂等键重复调用返回既有单。"""
        payload = dict(payload or {})
        org_id = _to_int(payload.get('org_id'))
        customer_id = _to_int(payload.get('customer_account_id'))
        site_id = _to_int(payload.get('site_id'))
        if not org_id:
            raise CustomerConsignmentError(
                '缺少库存组织', field_name='org_id', rule=CC_SITE_INVALID)
        if not customer_id:
            raise CustomerConsignmentError(
                '缺少客户', field_name='customer_account_id',
                rule=CC_CUSTOMER_MISMATCH)
        if not site_id:
            raise CustomerConsignmentError(
                '缺少客户寄售地点', field_name='site_id', rule=CC_SITE_INVALID)

        raw_lines = list(payload.get('lines') or [])
        if not raw_lines:
            raise CustomerConsignmentError(
                '消耗单至少需要一行', field_name='lines', rule=CC_STATE_INVALID)
        prepared = [self._prepare_line(line) for line in raw_lines]

        source_type = str(payload.get('source_type') or 'manual').strip()
        source_ref = str(payload.get('source_ref') or '').strip()
        idem = str(payload.get('idempotency_key') or '').strip()
        if not idem and source_ref:
            idem = '%s:%s:%s:%s' % (org_id, customer_id, source_type, source_ref)
        idem = idem or None

        if idem:
            existing = self._scoped_query(
                HEADER_TABLE,
                'SELECT * FROM %s WHERE idempotency_key = ?' % HEADER_TABLE,
                [idem])
            if existing:
                header = existing[0]
                return self._summary(header, idempotent=True,
                                     lines=self._load_lines(header['id']))

        consumption_date = _day(payload.get('consumption_date'))
        consumption_no = self._allocate_no(consumption_date)
        total_qty = round(sum(line['qty'] for line in prepared), 6)
        total_amount = round(sum(line['amount'] for line in prepared), 4)

        with self.ds.transaction():
            cursor = self.ds.execute(
                'INSERT INTO %s (consumption_no, org_id, customer_account_id, '
                ' site_id, consumption_date, period_start, period_end, '
                ' source_type, source_ref, idempotency_key, total_qty, '
                ' total_amount, status, remark, created_at, updated_at) '
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'draft', ?, ?, ?)"
                % HEADER_TABLE,
                [consumption_no, org_id, customer_id, site_id,
                 consumption_date, payload.get('period_start'),
                 payload.get('period_end'), source_type, source_ref or None,
                 idem, total_qty, total_amount, payload.get('remark'),
                 now_str(), now_str()])
            header_id = cursor.lastrowid
            for index, line in enumerate(prepared, start=1):
                self.ds.execute(
                    'INSERT INTO %s (consumption_id, line_no, item_id, uom_id, '
                    ' qty, lot_no, batch_id, unit_price, price_source, '
                    ' price_ref_id, amount, remark, created_at, updated_at) '
                    'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)'
                    % LINE_TABLE,
                    [header_id, index, line['item_id'], line['uom_id'],
                     line['qty'], line.get('lot_no'), line.get('batch_id'),
                     line['unit_price'], line.get('price_source'),
                     line.get('price_ref_id'), line['amount'],
                     line.get('remark'), now_str(), now_str()])

        header = self._load_header(header_id)
        logger.info('[customer_consignment] 创建消耗单 %s（%s 行）',
                    consumption_no, len(prepared))
        return self._summary(header, idempotent=False,
                             lines=self._load_lines(header_id))

    @staticmethod
    def _prepare_line(raw: Dict[str, Any]) -> Dict[str, Any]:
        line = dict(raw or {})
        item_id = _to_int(line.get('item_id'))
        uom_id = _to_int(line.get('uom_id'))
        qty = as_float(line.get('qty'))
        unit_price = as_float(line.get('unit_price')) or 0.0
        if not item_id or not uom_id or qty is None or qty <= 0:
            raise CustomerConsignmentError(
                '消耗行缺少物料/单位或数量非正',
                field_name='lines', rule=CC_QTY_MISMATCH)
        if unit_price < 0:
            raise CustomerConsignmentError(
                '消耗单价不能为负', field_name='unit_price',
                rule=CC_PRICE_MISSING)
        return {
            'item_id': item_id,
            'uom_id': uom_id,
            'qty': round(qty, 6),
            'lot_no': line.get('lot_no'),
            'batch_id': _to_int(line.get('batch_id')) or None,
            'unit_price': round(unit_price, 6),
            'price_source': line.get('price_source') or None,
            'price_ref_id': _to_int(line.get('price_ref_id')) or None,
            'amount': round(qty * unit_price, 4),
            'remark': line.get('remark'),
        }

    # ------------------------------------------------------------------
    # confirm
    # ------------------------------------------------------------------
    def confirm(self, consumption_id: Any, operator: Any = None) -> Dict[str, Any]:
        """草稿 → 已确认：走管线的 9 步（校验地点 → 取价 → 过账 → 迁移）。

        [TP-13] 流程交由 `DocumentLifecycleService`，本类只保留领域钩子；
        事务归管线：任一步失败整体回滚，header 保持 draft、库存不半截。
        """
        header = self._load_header(consumption_id)
        if not header:
            raise CustomerConsignmentError(
                '客户寄售消耗单不存在', field_name='consumption_id',
                rule=CC_NOT_FOUND)
        header_id = _to_int(header.get('id'))
        lines = self._load_lines(header_id)

        if header.get('status') == STATUS_CONFIRMED:
            return self._summary(header, idempotent=True, lines=lines)

        operator_id = _to_int(operator) or None
        site_box: Dict[str, Any] = {}

        def validate(header, lines):
            if header.get('status') != STATUS_DRAFT:
                raise CustomerConsignmentError(
                    '仅草稿消耗单可确认（当前 %s）' % header.get('status'),
                    field_name='status', rule=CC_STATE_INVALID)
            if not lines:
                raise CustomerConsignmentError(
                    '消耗单没有行，不能确认', field_name='lines',
                    rule=CC_STATE_INVALID)
            site_box['site'] = self._assert_site(header)

        def compute(header, lines):
            txn_date = _day(header.get('consumption_date'))
            total_qty = 0.0
            total_amount = 0.0
            for line in lines:
                price = self._resolve_price(header, line, txn_date)
                qty = as_float(line.get('qty')) or 0.0
                amount = round(qty * price['unit_price'], 4)
                line['unit_price'] = price['unit_price']
                line['price_source'] = price.get('price_source')
                line['price_ref_id'] = price.get('price_ref_id')
                line['amount'] = amount
                total_qty += qty
                total_amount += amount
            header['total_qty'] = round(total_qty, 6)
            header['total_amount'] = round(total_amount, 4)
            header['confirmed_at'] = now_str()
            header['confirmed_by'] = operator_id
            header['updated_at'] = now_str()

        def posting_params(header, lines):
            site = site_box.get('site') or {}
            return {
                'org_id': _to_int(header.get('org_id')),
                'location_id': _to_int(site.get('location_id')),
                'transaction_date': _day(header.get('consumption_date')),
            }

        def post(header, lines, params):
            txn_date = params.get('transaction_date')
            result_lines: List[Dict[str, Any]] = []
            for line in lines:
                qty = as_float(line.get('qty')) or 0.0
                entry = {
                    'transaction_type': CONSIGN_CONSUME_TYPE,
                    'direction': 'out',
                    'transaction_date': txn_date,
                    'org_id': params.get('org_id'),
                    'location_id': params.get('location_id'),
                    'item_id': _to_int(line.get('item_id')),
                    'uom_id': _to_int(line.get('uom_id')),
                    'qty': qty,
                    'base_qty': qty,
                    'batch_id': self._batch_id(header, line),
                    'stock_status': 'unrestricted',
                    'stock_segment_type': SEGMENT_OWNED,
                    'source_line_id': _to_int(line.get('line_no')),
                    'remark': '客户寄售消耗(%s)' % line.get('price_source'),
                }
                event_key = 'ccc:%s:%s' % (header_id, line.get('line_no'))
                try:
                    posted = self._posting_service().post_entries([entry], {
                        'source_doc_type': DOC_TYPE,
                        'source_doc_id': header_id,
                        'source_event_key': event_key,
                        'transaction_date': txn_date,
                    })
                except InventoryError as error:
                    raise self._inventory_error(error, line) from error
                txns = list(posted.get('transactions') or [])
                self._assert_txn_qty(line, txns)
                line_clause, line_extra = tenant_condition(LINE_TABLE, self.ds)
                update_sql = (
                    'UPDATE %s SET unit_price = ?, price_source = ?, '
                    ' price_ref_id = ?, amount = ?, updated_at = ? '
                    'WHERE id = ?' % LINE_TABLE)
                update_params = [line['unit_price'], line.get('price_source'),
                                 line.get('price_ref_id'), line.get('amount'),
                                 now_str(), line['id']]
                if line_clause:
                    update_sql += ' AND ' + line_clause
                    update_params += line_extra
                self.ds.execute(update_sql, update_params)
                result_lines.append({
                    'line_id': _to_int(line['id']),
                    'line_no': _to_int(line.get('line_no')),
                    'unit_price': line['unit_price'],
                    'price_source': line.get('price_source'),
                    'amount': line.get('amount'),
                    'transaction_ids': [_to_int(t.get('id')) for t in txns],
                })
            return {'lines': result_lines}

        result = DocumentLifecycleService(
            self.ds, posting_service=self._posting_service()).confirm(
                DOC_TYPE, header_id,
                hooks=LifecycleHooks(
                    validate=validate, compute=compute,
                    posting_params=posting_params,
                    qty_basis=lambda line: as_float(line.get('qty')) or 0.0,
                    post=post),
                actor='' if operator_id is None else str(operator_id))

        if not result.success:
            raise CustomerConsignmentError(
                result.message or '客户寄售消耗确认失败',
                rule=result.error_code or CC_STATE_INVALID)

        header = self._load_header(header_id)
        result_lines = list((result.posting or {}).get('lines') or [])
        logger.info('[customer_consignment] 确认消耗单 %s（%s 行）',
                    header.get('consumption_no'), len(result_lines))
        return self._summary(header, idempotent=False, lines=result_lines)

    @staticmethod
    def _inventory_error(error: InventoryError,
                         line: Dict[str, Any]) -> CustomerConsignmentError:
        """库存负库存 → CC_STOCK_INSUFFICIENT；其余库存守卫错误保留原码。"""
        if error.code == 'INV_NEGATIVE_STOCK':
            return CustomerConsignmentError(
                '客户现场仓库存不足：%s' % error.message,
                field_name='qty', rule=CC_STOCK_INSUFFICIENT)
        return CustomerConsignmentError(
            '库存过账失败（%s）：%s' % (error.code, error.message),
            field_name='lines', rule=error.code or CC_STOCK_INSUFFICIENT)

    @staticmethod
    def _assert_txn_qty(line: Dict[str, Any], txns: List[Dict[str, Any]]) -> None:
        """行数量必须等于库存事务量（数量事实唯一）。"""
        if not txns:
            return
        posted = sum(float(t.get('qty') or t.get('base_qty') or 0)
                     for t in txns if t.get('direction') == 'out')
        if abs(posted - float(line.get('qty') or 0)) > 1e-9:
            raise CustomerConsignmentError(
                '消耗行数量 %s 与库存事务量 %s 不一致'
                % (line.get('qty'), posted),
                field_name='qty', rule=CC_QTY_MISMATCH)

    def _batch_id(self, header: Dict[str, Any],
                  line: Dict[str, Any]) -> Optional[int]:
        batch_id = _to_int(line.get('batch_id')) or None
        if batch_id:
            return batch_id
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
            logger.debug('[customer_consignment] 批次反查失败: %s', exc)
            return None
        return _to_int(rows[0].get('id')) if rows else None

    # ------------------------------------------------------------------
    # 地点校验（R2 / R8）
    # ------------------------------------------------------------------
    def _assert_site(self, header: Dict[str, Any]) -> Dict[str, Any]:
        site_id = _to_int(header.get('site_id'))
        rows = self._scoped_query(
            SITE_TABLE,
            'SELECT * FROM %s WHERE id = ?' % SITE_TABLE, [site_id])
        if not rows:
            raise CustomerConsignmentError(
                '客户寄售地点 %s 不存在' % (site_id or '(空)'),
                field_name='site_id', rule=CC_SITE_INVALID)
        site = rows[0]
        if _to_int(site.get('org_id')) != _to_int(header.get('org_id')):
            raise CustomerConsignmentError(
                '客户寄售地点与消耗单库存组织不一致',
                field_name='site_id', rule=CC_SITE_INVALID)
        if _to_int(site.get('customer_account_id')) != _to_int(
                header.get('customer_account_id')):
            raise CustomerConsignmentError(
                '消耗客户与寄售地点所属客户不一致',
                field_name='customer_account_id', rule=CC_CUSTOMER_MISMATCH)
        if not _to_int(site.get('is_active')):
            raise CustomerConsignmentError(
                '客户寄售地点已停用', field_name='site_id',
                rule=CC_SITE_INVALID)
        day = _day(header.get('consumption_date'))
        valid_from = _day(site.get('effective_from')) \
            if site.get('effective_from') else ''
        valid_to = _day(site.get('effective_to')) \
            if site.get('effective_to') else ''
        if (valid_from and valid_from > day) or (valid_to and valid_to < day):
            raise CustomerConsignmentError(
                '消耗日期 %s 不在寄售地点生效期内（%s ~ %s）'
                % (day, valid_from or '-', valid_to or '-'),
                field_name='consumption_date', rule=CC_SITE_INVALID)
        if not _to_int(site.get('location_id')):
            raise CustomerConsignmentError(
                '客户寄售地点未绑定库位', field_name='site_id',
                rule=CC_SITE_INVALID)
        return site

    # ------------------------------------------------------------------
    # 取价（§9：消耗时点快照，开票不重算）
    # ------------------------------------------------------------------
    def _price_sources(self) -> List[str]:
        value = None
        try:
            from meta.services.control_parameter_service import (
                ControlParameterResolver)
            value = ControlParameterResolver(self.ds).resolve(
                PRICE_SOURCE_PARAM, {})
        except Exception as exc:  # noqa: BLE001 - 参数表缺失
            logger.debug('[customer_consignment] 读取取价来源失败: %s', exc)
        text = str(value or '').strip()
        sources = [item.strip() for item in text.split(',') if item.strip()]
        return sources or list(DEFAULT_PRICE_SOURCES)

    def _resolve_price(self, header: Dict[str, Any], line: Dict[str, Any],
                       txn_date: Any) -> Dict[str, Any]:
        unit_price = as_float(line.get('unit_price'))
        if unit_price is not None and unit_price > 0:
            # 行上已有价格（手工价 / 导入价）优先，不覆盖来源留痕
            return {
                'unit_price': round(unit_price, 6),
                'price_source': line.get('price_source') or 'manual',
                'price_ref_id': _to_int(line.get('price_ref_id')) or None,
            }
        for source in self._price_sources():
            if source == 'rate_record':
                hit = self._price_from_rate_record(header, line, txn_date)
            elif source == 'price_list':
                hit = self._price_from_price_list(header, line, txn_date)
            else:
                hit = None
            if hit:
                return hit
        raise CustomerConsignmentError(
            '消耗行 %s 无法解析价格（来源顺序 %s）'
            % (line.get('line_no'), ','.join(self._price_sources())),
            field_name='unit_price', rule=CC_PRICE_MISSING)

    def _price_from_rate_record(self, header: Dict[str, Any],
                                line: Dict[str, Any],
                                txn_date: Any) -> Optional[Dict[str, Any]]:
        try:
            tables = self._scoped_query(
                'rate_tables',
                "SELECT id FROM rate_tables WHERE status = 'approved' "
                'ORDER BY id ASC')
        except Exception as exc:  # noqa: BLE001 - 未建取价表
            logger.debug('[customer_consignment] 读取取价表失败: %s', exc)
            return None
        if not tables:
            return None
        day = _day(txn_date)
        for table in tables:
            try:
                rows = self._scoped_query(
                    'rate_records',
                    "SELECT id, keys, rate, rate_qty, valid_from, valid_to "
                    "  FROM rate_records "
                    " WHERE rate_table_id = ? AND status = 'active' "
                    ' ORDER BY priority ASC, id ASC', [table['id']])
            except Exception as exc:  # noqa: BLE001 - 取价记录表缺失
                logger.debug('[customer_consignment] 读取价格记录失败: %s', exc)
                return None
            for row in rows:
                if not self._record_matches(row, header, line, day):
                    continue
                rate = as_float(row.get('rate'))
                rate_qty = as_float(row.get('rate_qty')) or 1.0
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
            'customer_account_id': _to_int(header.get('customer_account_id')),
            'item_id': _to_int(line.get('item_id')),
            'uom_id': _to_int(line.get('uom_id')),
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

    def _price_from_price_list(self, header: Dict[str, Any],
                               line: Dict[str, Any],
                               txn_date: Any) -> Optional[Dict[str, Any]]:
        """价目表回退：平台当前无价目表对象（price_lists），保持静默空命中。

        批次 B 只落地 rate_record；价目表接入由后续波次补（spec §9 回退链保留）。
        """
        logger.debug('[customer_consignment] price_list 价源尚未落地，跳过')
        return None

    # ------------------------------------------------------------------
    # reverse
    # ------------------------------------------------------------------
    def reverse(self, consumption_id: Any, reason: str = '',
                operator: Any = None,
                transaction_date: Any = None) -> Dict[str, Any]:
        """已确认 → 已冲销：生成反向库存分录；已开票行拒绝。"""
        header = self._load_header(consumption_id)
        if not header:
            raise CustomerConsignmentError(
                '客户寄售消耗单不存在', field_name='consumption_id',
                rule=CC_NOT_FOUND)
        header_id = _to_int(header.get('id'))
        lines = self._load_lines(header_id)

        if header.get('status') == STATUS_REVERSED:
            return self._summary(header, idempotent=True, lines=lines)
        if header.get('status') != STATUS_CONFIRMED:
            raise CustomerConsignmentError(
                '仅已确认消耗单可冲销（当前 %s）' % header.get('status'),
                field_name='status', rule=CC_STATE_INVALID)
        if lines and self._invoiced(lines):
            raise CustomerConsignmentError(
                '消耗行已被销售发票引用，必须先红冲发票再冲销消耗',
                field_name='status', rule=CC_INVOICED_LOCKED)

        txn_date = _day(transaction_date)
        operator_id = _to_int(operator) or None
        with self.ds.transaction():
            for line in lines:
                event_key = 'ccc:%s:%s' % (header_id, line.get('line_no'))
                try:
                    self._posting_service().reverse_by_source(
                        event_key, {
                            'source_doc_type': DOC_TYPE,
                            'source_doc_id': header_id,
                            'source_event_key': '%s:rev' % event_key,
                            'transaction_date': txn_date,
                            'remark': ('客户寄售消耗冲销 %s'
                                       % (reason or '')).strip(),
                        }, transaction_date=txn_date)
                except InventoryError as error:
                    raise self._inventory_error(error, line) from error
            try:
                # [P3-2b] 表头 confirmed → reversed 走 CAS（同事务携带冲销字段）
                TransitionService(
                    self.ds, 'customer_consignment_consumption',
                    HEADER_TABLE).apply(
                    'reverse', header_id,
                    from_state=str(header.get('status') or ''),
                    to_state='reversed',
                    extra_sets={'reversed_at': now_str(),
                                'reversed_by': operator_id,
                                'reverse_reason': reason or None})
            except TransitionConflict as error:
                raise CustomerConsignmentError(
                    '消耗单状态已被并发修改，请刷新后重试',
                    field_name='status', rule=CC_STATE_INVALID) from error

        header = self._load_header(header_id)
        logger.info('[customer_consignment] 冲销消耗单 %s',
                    header.get('consumption_no'))
        return self._summary(header, idempotent=False,
                             lines=self._load_lines(header_id))

    def _invoiced(self, lines: List[Dict[str, Any]]) -> bool:
        """消耗行是否已被销售发票引用（doc_flow 边；表缺失按未开票处理）。"""
        if not self._table_exists(EDGE_TABLE):
            return False
        line_ids = [_to_int(line.get('id')) for line in lines]
        line_ids = [str(line_id) for line_id in line_ids if line_id]
        if not line_ids:
            return False
        placeholders = ', '.join('?' for _ in line_ids)
        try:
            clause, extra = tenant_condition(EDGE_TABLE, self.ds)
            sql = (
                'SELECT 1 FROM %s WHERE source_bo = ? '
                ' AND source_id IN (%s) AND target_bo = ? '
                " AND status = 'active'"
                % (EDGE_TABLE, placeholders))
            params = [LINE_DOC_TYPE] + line_ids + ['customer_invoice_line']
            if clause:
                sql += ' AND ' + clause
                params += extra
            sql += ' LIMIT 1'
            rows = self.ds.query(sql, params)
        except Exception as exc:  # noqa: BLE001 - 边表结构不完整
            logger.debug('[customer_consignment] 发票边查询跳过: %s', exc)
            return False
        return bool(rows)

    # ------------------------------------------------------------------
    # balance（只读聚合）
    # ------------------------------------------------------------------
    def balance(self, customer_id: Any = None, item_id: Any = None,
                site_id: Any = None) -> List[Dict[str, Any]]:
        """客户现场仓余额：customer + site + location + item 维度聚合。

        [C10 2026-11-21] 余额口径复用平台库龄服务 ``InventoryAgingService.report()``，
        本服务不再持有聚合 SQL；站点/customer 维度由本对象自己的映射表解析。
        """
        if not (self._table_exists(SITE_TABLE)
                and self._table_exists(BALANCE_TABLE)):
            return []
        clauses = ['is_active = 1']
        params: List[Any] = []
        if _to_int(customer_id):
            clauses.append('customer_account_id = ?')
            params.append(_to_int(customer_id))
        if _to_int(site_id):
            clauses.append('id = ?')
            params.append(_to_int(site_id))
        try:
            site_clause, site_extra = tenant_condition(SITE_TABLE, self.ds)
            site_sql = (
                'SELECT id, org_id, customer_account_id, location_id '
                '  FROM %s WHERE %s' % (SITE_TABLE, ' AND '.join(clauses)))
            site_params = list(params)
            if site_clause:
                site_sql += ' AND ' + site_clause
                site_params += site_extra
            sites = self.ds.query(site_sql, site_params)
        except Exception as exc:  # noqa: BLE001 - 站点表结构差异
            logger.debug('[customer_consignment] 站点解析失败: %s', exc)
            return []
        if not sites:
            return []

        site_by_location = {
            _to_int(site.get('location_id')): site for site in sites}
        org_ids = sorted({_to_int(site.get('org_id')) for site in sites
                          if _to_int(site.get('org_id'))})
        aging = InventoryAgingService(self.ds)
        totals: Dict[tuple, float] = {}
        for org_id in org_ids:
            try:
                report = aging.report(org_id=org_id,
                                      stock_status='unrestricted')
            except Exception as exc:  # noqa: BLE001 - 余额表结构差异
                logger.debug('[customer_consignment] 库龄余额复用失败 org=%s: %s',
                             org_id, exc)
                continue
            for row in report.get('rows') or []:
                if str(row.get('stock_segment_type') or '') != 'owned':
                    continue
                site = site_by_location.get(_to_int(row.get('location_id')))
                if site is None:
                    continue
                item = _to_int(row.get('item_id'))
                if _to_int(item_id) and item != _to_int(item_id):
                    continue
                key = (_to_int(site.get('customer_account_id')),
                       _to_int(site.get('id')),
                       _to_int(row.get('location_id')), item)
                totals[key] = totals.get(key, 0.0) + \
                    float(row.get('qty_on_hand') or 0)

        uom_by_item = self._item_base_uom([key[3] for key in totals])
        return [{
            'customer_account_id': key[0],
            'site_id': key[1],
            'location_id': key[2],
            'item_id': key[3],
            'uom_id': uom_by_item.get(key[3], 0),
            'qty': round(qty, 6),
            'amount': 0.0,
        } for key, qty in sorted(totals.items())]

    def _item_base_uom(self, item_ids: List[Any]) -> Dict[int, int]:
        ids = sorted({_to_int(item) for item in item_ids if _to_int(item)})
        if not ids or not self._table_exists('items'):
            return {}
        placeholders = ', '.join('?' for _ in ids)
        try:
            item_clause, item_extra = tenant_condition('items', self.ds)
            item_sql = ('SELECT id, base_uom FROM items WHERE id IN (%s)'
                        % placeholders)
            item_params = list(ids)
            if item_clause:
                item_sql += ' AND ' + item_clause
                item_params += item_extra
            rows = self.ds.query(item_sql, item_params)
        except Exception:  # noqa: BLE001 - items 无 base_uom 列
            return {}
        return {_to_int(row.get('id')): _to_int(row.get('base_uom'))
                for row in rows}
