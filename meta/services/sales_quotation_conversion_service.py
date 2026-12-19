# -*- coding: utf-8 -*-
"""销售报价转化 / 修订 / 延期 / 复制（P1）

依据: docs/specs/spec-sales-quotation-object-model-2026-11-17.md v1.4
      §3.3 转化记录 · §5.2 有效期与 renew · §5.4 Revise 语义
      §7.2 字段映射 · §7.3 事务 / 幂等 / 多次转化 · §7.4 传价三档

实现约定:
  · 转化走 BO 框架（`crud_create`），自动获得取号以外的全部拦截器能力：
    守卫、取价、金额、审计。取号（order_no / quote_no）必须在开事务之前完成，
    因为序列引擎要求独立事务（see requisition_po_conversion._allocate_order_no）。
  · 头尾回链 quote_id / quote_line_id 随创建载荷一起写入 —— 与转化记录同一事务。
  · 「是否已转化」一律以 sales_quotation_conversions 为权威源；订单头 quote_id
    只是派生回链，不参与判定（多次转化时它只能记住最后一次）。
  · 任何一步失败整单回滚（`framework.transaction()`）。
"""

import logging
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional
from meta.core.action_kernel import inject_user_context
from meta.core.action_kernel import created_id
from meta.core.doc_transform import transform
from meta.core.line_items import LineItems
from meta.core.coercion import today_str
from meta.core.tenant_sql_guard import tenant_condition

logger = logging.getLogger(__name__)

QUOTE_OBJECT = 'sales_quotation'
QUOTE_LINE_OBJECT = 'sales_quotation_line'
CONVERSION_OBJECT = 'sales_quotation_conversion'
ORDER_OBJECT = 'sales_order'
ORDER_LINE_OBJECT = 'sales_order_line'

STATUS_DRAFT = 'draft'
STATUS_SUBMITTED = 'submitted'
STATUS_ACCEPTED = 'accepted'
STATUS_EXPIRED = 'expired'

#: 报价头 → 订单头 的白名单映射（§7.2）
HEADER_FIELD_MAP = (
    'customer_account_id', 'contact_party_id', 'salesperson_id', 'territory_id',
    'org_id', 'sales_org_id', 'division_code', 'currency_id', 'exchange_rate',
    'exchange_rate_type', 'exchange_rate_date', 'payment_term_id',
    'incoterm_code', 'project_id', 'price_list_id', 'pricing_procedure_id',
    'header_discount_percent', 'header_surcharge_percent', 'description',
)

#: 报价行 → 订单行 的白名单映射（§7.2）；不含 price_transfer_mode / pricing_mode
LINE_FIELD_MAP = (
    'item_id', 'description', 'qty', 'uom_id', 'unit_price', 'price_source',
    'tax_code_id', 'plant_location_id', 'requested_date', 'service_start_date',
    'service_end_date', 'configuration_id', 'price_includes_tax',
    # [CPQ T1/T2/T6] 报价行折扣与快照随行原样复制，订单侧不再重新解析
    'discount_percent', 'config_snapshot', 'config_snapshot_version',
    'price_snapshot',
)

PRICE_MODES = ('carry', 'recompute_amount', 'repricing')


class QuotationConversionError(Exception):
    """转化 / 修订 / 延期 / 复制失败（code 用于前端定位）。"""

    def __init__(self, message: str, code: str = 'SQ_CONVERSION_FAILED',
                 quote_id: Any = None):
        super().__init__(message)
        self.message = message
        self.code = code
        self.quote_id = quote_id


def _as_date(value: Any) -> Optional[date]:
    if value in (None, ''):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _num(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _truthy(value: Any) -> bool:
    """控制参数布尔判定：兼容 True/False、1/0、'1'/'0'、'true'/'false'。"""
    if value is None or value is False:
        return False
    if isinstance(value, str):
        return value.strip().lower() not in ('', '0', 'false', 'no', 'n', 'none')
    return bool(value)


class SalesQuotationConversionService:
    """报价 → 订单转化 + 修订 / 延期 / 复制。

    所有依赖可注入，便于内存库单测；生产走默认值（app 库 + bo_framework）。
    """

    def __init__(self, data_source=None, framework=None):
        self._ds = data_source
        self._framework = framework

    # ------------------------------------------------------------------ 依赖
    @property
    def ds(self):
        if self._ds is None:
            from meta.core.datasource import get_data_source
            from meta.core.db_path import get_meta_db_path
            self._ds = get_data_source('sqlite', database=get_meta_db_path())
        return self._ds

    @property
    def framework(self):
        if self._framework is None:
            from meta.core.bo_framework import bo_framework
            self._framework = bo_framework
        return self._framework

    # ------------------------------------------------------------------ 读
    def _load_quote(self, quote_id: Any) -> Dict[str, Any]:
        rows = self.ds.query('SELECT * FROM sales_quotations WHERE id = ?',
                             [quote_id])
        if not rows:
            raise QuotationConversionError('报价单不存在: %s' % quote_id,
                                           'SQ_ERR_QUOTE_NOT_FOUND', quote_id)
        return rows[0]

    def _load_lines(self, quote_id: Any) -> List[Dict[str, Any]]:
        return LineItems(self.ds, 'sales_quotation').load(quote_id)

    def _conversions(self, quote_id: Any) -> List[Dict[str, Any]]:
        try:
            o_clause, o_extra = tenant_condition(
                'sales_orders', self.ds, column_prefix='o.')
            c_clause, c_extra = tenant_condition(
                'sales_quotation_conversions', self.ds, column_prefix='c.')
            sql = (
                'SELECT c.id, c.order_id, c.price_mode, c.converted_at, '
                'o.order_no FROM sales_quotation_conversions c '
                'LEFT JOIN sales_orders o ON o.id = c.order_id')
            if o_clause:
                sql += ' AND ' + o_clause
            sql += ' WHERE c.quote_id = ?'
            params = list(o_extra) + [quote_id]
            if c_clause:
                sql += ' AND ' + c_clause
                params += c_extra
            sql += ' ORDER BY c.id'
            return self.ds.query(sql, params)
        except Exception:  # noqa: BLE001 - v297 未执行（极端部署）时视为未转化
            return []

    def _param(self, code: str, default: Any, quote: Dict[str, Any]) -> Any:
        try:
            from meta.services.control_parameter_service import (
                ControlParameterResolver,
            )
            resolver = ControlParameterResolver(self.ds)
            dims = {'org_id': quote.get('org_id'),
                    'document_type_id': quote.get('document_type_id')}
            value = resolver.resolve(code, dims)
        except Exception:  # noqa: BLE001 - 参数表缺失回落默认值
            value = None
        return default if value in (None, '') else value

    # ------------------------------------------------------------------ 转化
    def convert(self, quote_id: Any, header: Optional[Dict[str, Any]] = None,
                lines: Optional[List[Dict[str, Any]]] = None,
                price_mode: Optional[str] = None,
                dry_run: bool = False) -> Dict[str, Any]:
        """把已接受的报价转成一张草稿销售订单。

        Args:
            quote_id: 报价头 id
            header: 订单头覆盖字段（document_type_id / order_no / order_date）
            lines: `[{'quote_line_id': int, 'qty': float}]`；为空 = 全部报价行全量
            price_mode: carry / recompute_amount / repricing；缺省读报价行
                `price_transfer_mode`，再缺省 carry

        Returns:
            `{'order_id', 'order_no', 'quote_id', 'quote_no', 'price_mode',
               'conversion_id', 'lines': [...]}`
        """
        header = header or {}
        quote = self._load_quote(quote_id)
        self._assert_convertible(quote)
        mode = self._resolve_price_mode(quote, price_mode)

        quote_lines = self._load_lines(quote_id)
        if not quote_lines:
            raise QuotationConversionError('报价没有可转化的行',
                                           'SQ_ERR_NO_LINES', quote_id)

        picked = self._pick_lines(quote_lines, lines)
        self._assert_priced(picked)
        self._assert_multiplicity(quote)
        self._assert_qty_control(quote, picked)

        document_type_id = self._resolve_order_type_id(
            header.get('document_type_id'))
        if dry_run:
            # Spec FR-P02：预检只跑校验与选行，不取号、不建单、不写转化记录。
            return {
                'order_id': None,
                'order_no': None,
                'quote_id': quote_id,
                'quote_no': quote.get('quote_no'),
                'price_mode': mode,
                'conversion_id': None,
                'document_type_id': document_type_id,
                'dry_run': True,
                'lines': [
                    {'quote_line_id': row.get('id'), 'qty': row.get('qty')}
                    for row in picked],
                'line_count': len(picked),
            }
        order_date = header.get('order_date') or today_str()
        order_no = header.get('order_no') or self._allocate_no(
            ORDER_OBJECT, document_type_id, order_date, 'order_date')

        header_data = self._build_header(
            quote, document_type_id, order_date, order_no)
        line_type_map = self._order_line_type_map()

        result = {'order_id': None, 'order_no': order_no, 'quote_id': quote_id,
                  'quote_no': quote.get('quote_no'), 'price_mode': mode,
                  'conversion_id': None, 'lines': []}

        with self.framework.transaction():
            order_result = self.framework.execute(
                ORDER_OBJECT, 'crud_create', header_data)
            if not order_result or not order_result.success:
                raise QuotationConversionError(
                    '创建销售订单失败: %s'
                    % getattr(order_result, 'message', '未知错误'),
                    'SQ_ERR_ORDER_CREATE_FAILED', quote_id)
            order_id = self._created_id(order_result)
            result['order_id'] = order_id
            result['order_no'] = ((order_result.data or {}).get('order_no')
                                  or order_no)

            for row in picked:
                line_data = self._build_line(
                    order_id, quote_id, row, line_type_map, mode)
                line_result = self.framework.execute(
                    ORDER_LINE_OBJECT, 'crud_create', line_data)
                if not line_result or not line_result.success:
                    raise QuotationConversionError(
                        '创建订单行失败（报价行 %s）: %s'
                        % (row.get('line_no'),
                           getattr(line_result, 'message', '未知错误')),
                        'SQ_ERR_ORDER_LINE_CREATE_FAILED', quote_id)
                order_line_id = self._created_id(line_result)
                result['lines'].append({
                    'quote_line_id': row['id'],
                    'order_line_id': order_line_id,
                    'qty': _num(line_data.get('qty')),
                })

            conversion_result = self.framework.execute(
                CONVERSION_OBJECT, 'crud_create', {
                    'quote_id': quote_id,
                    'order_id': order_id,
                    'price_mode': mode,
                    'converted_at': datetime.now().isoformat(sep=' ', timespec='seconds'),
                })
            if not conversion_result or not conversion_result.success:
                raise QuotationConversionError(
                    '写转化记录失败: %s'
                    % getattr(conversion_result, 'message', '未知错误'),
                    'SQ_ERR_CONVERSION_RECORD_FAILED', quote_id)
            result['conversion_id'] = self._created_id(conversion_result)

        return result

    # ------------------------------------------------------------------ 修订
    def revise(self, quote_id: Any,
               header: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """旧单置 revised，复制生成新单 draft（`revision_no` +1）。"""
        header = header or {}
        quote = self._load_quote(quote_id)
        status = str(quote.get('status') or '')
        if status not in (STATUS_DRAFT, STATUS_SUBMITTED, STATUS_ACCEPTED):
            raise QuotationConversionError(
                '报价 %s 当前状态 %s，不能修订' % (quote.get('quote_no'), status),
                'SQ_ERR_REVISE_STATE', quote_id)
        if self._conversions(quote_id):
            raise QuotationConversionError(
                '报价已转化，不能修订（请复制后另建）',
                'SQ_ERR_CONVERTED_NO_REVISE', quote_id)

        new_id = self._copy_document(
            quote, revised_from_id=quote_id,
            revision_no=int(quote.get('revision_no') or 1) + 1,
            header=header)
        # 旧单关闭（状态机规则 revise_quotation 允许 draft/submitted/accepted → revised）
        self._update_quote(quote_id, {
            'status': 'revised',
            'revised_at': datetime.now().isoformat(sep=' ', timespec='seconds'),
        })
        return {'quote_id': new_id, 'revised_from_id': quote_id,
                'revision_no': int(quote.get('revision_no') or 1) + 1}

    # ------------------------------------------------------------------ 延期
    def renew(self, quote_id: Any, valid_to: str) -> Dict[str, Any]:
        """延长有效期：只写 valid_to；expired → submitted，其余状态不变。"""
        quote = self._load_quote(quote_id)
        status = str(quote.get('status') or '')
        if status not in (STATUS_SUBMITTED, STATUS_ACCEPTED, STATUS_EXPIRED):
            raise QuotationConversionError(
                '报价 %s 当前状态 %s，不能延期' % (quote.get('quote_no'), status),
                'SQ_ERR_RENEW_STATE', quote_id)
        if self._conversions(quote_id):
            raise QuotationConversionError(
                '报价已转化，不能再延期', 'SQ_ERR_CONVERTED_NO_RENEW', quote_id)
        new_to = _as_date(valid_to)
        old_to = _as_date(quote.get('valid_to'))
        if new_to is None:
            raise QuotationConversionError('valid_to 必填且须为日期',
                                           'SQ_ERR_VALID_TO_REQUIRED', quote_id)
        if new_to < date.today():
            raise QuotationConversionError('新的有效期至不得早于今天',
                                           'SQ_ERR_VALID_RANGE', quote_id)
        if old_to and new_to <= old_to:
            raise QuotationConversionError('延期后的有效期至必须晚于原有效期',
                                           'SQ_ERR_RENEW_NOT_EXTENDED', quote_id)

        data: Dict[str, Any] = {'valid_to': new_to.isoformat()}
        if status == STATUS_EXPIRED:
            data['status'] = STATUS_SUBMITTED
        self._update_quote(quote_id, data)
        return {'quote_id': quote_id, 'valid_to': new_to.isoformat(),
                'status': data.get('status', status)}

    # ------------------------------------------------------------------ 复制
    def copy(self, quote_id: Any,
             header: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """以现有报价为模板新建草稿（不继承修订链与转化记录）。"""
        quote = self._load_quote(quote_id)
        new_id = self._copy_document(
            quote, revised_from_id=None, revision_no=1, header=header or {})
        return {'quote_id': new_id, 'copied_from_id': quote_id}

    # ------------------------------------------------------------------ 校验
    @staticmethod
    def _resolve_price_mode(quote: Dict[str, Any],
                            price_mode: Optional[str]) -> str:
        """传价三档：显式传参优先；否则读行默认 carry（§7.4）。"""
        if price_mode in (None, ''):
            return 'carry'
        mode = str(price_mode)
        if mode not in PRICE_MODES:
            raise QuotationConversionError(
                '不支持的传价模式 %s（可选 %s）'
                % (mode, ' / '.join(PRICE_MODES)),
                'SQ_ERR_PRICE_MODE_INVALID', quote.get('id'))
        return mode

    def _assert_convertible(self, quote: Dict[str, Any]) -> None:
        if str(quote.get('status') or '') != STATUS_ACCEPTED:
            raise QuotationConversionError(
                '报价 %s 当前状态 %s，只有 accepted 才能转化'
                % (quote.get('quote_no'), quote.get('status')),
                'SQ_ERR_NOT_ACCEPTED', quote.get('id'))
        valid_to = _as_date(quote.get('valid_to'))
        if valid_to is not None and valid_to < date.today():
            raise QuotationConversionError(
                '报价 %s 已过有效期（%s），请先延期'
                % (quote.get('quote_no'), quote.get('valid_to')),
                'SQ_ERR_QUOTE_EXPIRED', quote.get('id'))
        if str(quote.get('pricing_status') or '') == 'failed':
            raise QuotationConversionError(
                '报价取价失败（pricing_status=failed），不能转化',
                'SQ_ERR_PRICING_FAILED', quote.get('id'))

    @staticmethod
    def _assert_priced(picked: List[Dict[str, Any]]) -> None:
        missing = [row.get('line_no') for row in picked
                   if row.get('item_id') not in (None, '')
                   and row.get('unit_price') in (None, '')]
        if missing:
            raise QuotationConversionError(
                '存在未定价的物料行: %s' % ', '.join(str(m) for m in missing),
                'SQ_ERR_PRICE_MISSING', None)

    def _assert_multiplicity(self, quote: Dict[str, Any]) -> None:
        existing = self._conversions(quote.get('id'))
        if not existing:
            return
        allow = _truthy(self._param(
            'quote_allow_multiple_conversion', False, quote))
        if allow:
            return
        order_no = existing[0].get('order_no') or existing[0].get('order_id')
        raise QuotationConversionError(
            '报价 %s 已转化为订单 %s（quote_allow_multiple_conversion=0）'
            % (quote.get('quote_no'), order_no),
            'SQ_ERR_ALREADY_CONVERTED', quote.get('id'))

    def _assert_qty_control(self, quote: Dict[str, Any],
                            picked: List[Dict[str, Any]]) -> None:
        """多次转化时按行累计数量 ≤ 报价数量 × 容差%（默认 100）。"""
        if not _truthy(self._param('quote_allow_multiple_conversion', False,
                                   quote)):
            return
        tolerance = _num(self._param(
            'quote_conversion_qty_tolerance', 100, quote), 100.0)
        converted = {}
        try:
            l_clause, l_extra = tenant_condition(
                'sales_order_lines', self.ds, column_prefix='l.')
            c_clause, c_extra = tenant_condition(
                'sales_quotation_conversions', self.ds, column_prefix='c.')
            sql = (
                'SELECT l.quote_line_id AS line_id, SUM(l.qty) AS qty '
                'FROM sales_order_lines l '
                'JOIN sales_quotation_conversions c ON c.order_id = l.order_id '
                'WHERE c.quote_id = ? AND l.quote_line_id IS NOT NULL')
            params = [quote.get('id')]
            if l_clause:
                sql += ' AND ' + l_clause
                params += l_extra
            if c_clause:
                sql += ' AND ' + c_clause
                params += c_extra
            sql += ' GROUP BY l.quote_line_id'
            rows = self.ds.query(sql, params)
            converted = {row['line_id']: _num(row.get('qty')) for row in rows}
        except Exception:  # noqa: BLE001 - 表缺失时视为首次转化
            converted = {}
        for row in picked:
            limit = _num(row.get('qty')) * tolerance / 100.0
            used = converted.get(row['id'], 0.0) + _num(row.get('convert_qty'))
            if used > limit + 1e-9:
                raise QuotationConversionError(
                    '报价行 %s 累计转化数量 %.4g 超过上限 %.4g（报价 %.4g × %.2f%%）'
                    % (row.get('line_no'), used, limit, _num(row.get('qty')),
                       tolerance),
                    'SQ_ERR_CONVERT_QTY_EXCEEDED', quote.get('id'))

    # ------------------------------------------------------------------ 选行
    def _alt_line_type_ids(self) -> set:
        """备选行（SQL_ALT）类型 id 集合；表缺失时返回空集。"""
        try:
            rows = self.ds.query(
                "SELECT id FROM type_definitions WHERE scope_bo = ? "
                "AND level = 'line' AND code = 'SQL_ALT'", [QUOTE_OBJECT])
        except Exception:  # noqa: BLE001 - 类型表缺失时视为无备选行
            return set()
        return {row.get('id') for row in rows if row.get('id') is not None}

    def _pick_lines(self, quote_lines: List[Dict[str, Any]],
                    lines: Optional[List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
        by_id = {row['id']: row for row in quote_lines}
        if not lines:
            # 全量转化：取消行与备选行默认不转；显式选中（下方分支）仍允许
            alt_ids = self._alt_line_type_ids()
            picked = []
            for row in quote_lines:
                if str(row.get('status') or '') == 'cancelled':
                    continue
                if row.get('line_type_id') in alt_ids:
                    continue
                item = dict(row)
                item['convert_qty'] = _num(row.get('qty'))
                picked.append(item)
            return picked
        picked = []
        for spec in lines:
            line_id = spec.get('quote_line_id') or spec.get('id')
            row = by_id.get(line_id)
            if row is None:
                raise QuotationConversionError('报价行不存在: %s' % line_id,
                                               'SQ_ERR_LINE_NOT_FOUND')
            if str(row.get('status') or '') == 'cancelled':
                raise QuotationConversionError(
                    '报价行 %s 已取消，不能转化' % row.get('line_no'),
                    'SQ_ERR_LINE_CANCELLED', line_id)
            qty = _num(spec.get('qty'), _num(row.get('qty')))
            if qty <= 0:
                raise QuotationConversionError(
                    '报价行 %s 的转化数量必须大于 0' % row.get('line_no'),
                    'SQ_ERR_QTY_LE_ZERO', line_id)
            if qty > _num(row.get('qty')) + 1e-9:
                raise QuotationConversionError(
                    '报价行 %s 的转化数量 %.4g 超过报价数量 %.4g'
                    % (row.get('line_no'), qty, _num(row.get('qty'))),
                    'SQ_ERR_QTY_EXCEEDED', line_id)
            item = dict(row)
            item['convert_qty'] = qty
            picked.append(item)
        return picked

    # ------------------------------------------------------------------ 映射
    def _resolve_order_type_id(self, document_type_id: Any) -> Any:
        if document_type_id not in (None, ''):
            rows = self.ds.query(
                "SELECT id FROM type_definitions WHERE id = ? "
                "AND scope_bo = 'sales_order' AND level = 'header'",
                [document_type_id])
            if not rows:
                raise QuotationConversionError(
                    '订单类型 %s 不属于销售订单' % document_type_id,
                    'SQ_ERR_ORDER_TYPE_SCOPE')
            return rows[0]['id']
        rows = self.ds.query(
            "SELECT id FROM type_definitions WHERE scope_bo = 'sales_order' "
            "AND level = 'header' AND status = 'active' "
            "ORDER BY is_default DESC, id LIMIT 1")
        if not rows:
            raise QuotationConversionError(
                '缺少销售订单头类型种子', 'SQ_ERR_ORDER_TYPE_MISSING')
        return rows[0]['id']

    def _order_line_type_map(self) -> Dict[str, Any]:
        """报价行 line_category → 订单行类型 id（以订单库实值为准）。"""
        rows = self.ds.query(
            "SELECT id, line_category, is_default FROM type_definitions "
            "WHERE scope_bo = 'sales_order' AND level = 'line' "
            "AND status = 'active' ORDER BY is_default DESC, id")
        mapping: Dict[str, Any] = {}
        for row in rows:
            category = str(row.get('line_category') or 'material')
            mapping.setdefault(category, row['id'])
        if not mapping:
            raise QuotationConversionError(
                '缺少销售订单行类型种子', 'SQ_ERR_ORDER_LINE_TYPE_MISSING')
        return mapping

    def _quote_line_categories(self, quote_line_ids: List[Any]) -> Dict[Any, str]:
        if not quote_line_ids:
            return {}
        rows = self.ds.query(
            "SELECT id, line_category, code FROM type_definitions "
            "WHERE scope_bo = 'sales_quotation' AND level = 'line' "
            "AND id IN (%s)" % ','.join(['?'] * len(quote_line_ids)),
            quote_line_ids)
        return {row['id']: str(row.get('line_category') or 'material')
                for row in rows}

    def _build_header(self, quote: Dict[str, Any], document_type_id: Any,
                      order_date: str, order_no: Optional[str]) -> Dict[str, Any]:
        overrides = {
            'document_type_id': document_type_id,
            'order_date': order_date,
            'quote_id': quote['id'],
            'status': STATUS_DRAFT,
            'approval_status': 'not_required',
        }
        if order_no:
            overrides['order_no'] = order_no
        return transform(
            quote, HEADER_FIELD_MAP,
            overrides=overrides,
            required=('customer_account_id', 'org_id', 'sales_org_id',
                      'currency_id'),
            error_factory=lambda field: QuotationConversionError(
                '报价缺少 %s，无法生成订单' % field,
                'SQ_ERR_MAPPING_INCOMPLETE', quote.get('id')),
            drop_none=True,
        )

    def _build_line(self, order_id: Any, quote_id: Any, row: Dict[str, Any],
                    line_type_map: Dict[str, Any], price_mode: str) -> Dict[str, Any]:
        category = self._line_category(row)
        line_type_id = line_type_map.get(category) or line_type_map.get('material')
        if line_type_id in (None, ''):
            raise QuotationConversionError(
                '订单缺少行类型 line_category=%s' % category,
                'SQ_ERR_ORDER_LINE_TYPE_MISSING', quote_id)
        data = transform(
            row, LINE_FIELD_MAP,
            derived={'qty': lambda src: src.get('convert_qty', src.get('qty'))},
            overrides={
                'order_id': order_id,
                'quote_id': quote_id,
                'quote_line_id': row['id'],
                'line_no': row.get('line_no'),
                'line_type_id': line_type_id,
                'status': 'open',
                'net_amount': 0,
                'tax_base_amount': 0,
                'tax_amount': 0,
                'gross_amount': 0,
                'header_discount_amount': 0,
                'header_surcharge_amount': 0,
            },
            drop_none=True,
        )
        if price_mode == 'repricing':
            # 交给订单取价引擎：不传单价与来源，避免与 W1-R2（手工价不覆盖）冲突
            data.pop('unit_price', None)
            data.pop('price_source', None)
        else:
            # 搬运单价并把来源标为手工，保证订单侧不被自动取价覆盖
            data['price_source'] = data.get('price_source') or 'manual'
        return data

    def _line_category(self, row: Dict[str, Any]) -> str:
        category = str(row.get('line_category') or '')
        if category:
            return category
        type_id = row.get('line_type_id')
        if type_id not in (None, ''):
            rows = self.ds.query(
                "SELECT line_category FROM type_definitions WHERE id = ? "
                "AND scope_bo = 'sales_quotation' AND level = 'line'", [type_id])
            if rows and rows[0].get('line_category'):
                return str(rows[0]['line_category'])
        return 'material' if row.get('item_id') not in (None, '') else 'text'

    # ------------------------------------------------------------------ 修订/复制
    def _copy_document(self, quote: Dict[str, Any], revised_from_id: Any,
                       revision_no: int, header: Dict[str, Any]) -> Any:
        quote_date = today_str()
        valid_from = header.get('valid_from') or quote_date
        valid_to = header.get('valid_to') or self._sane_valid_to(
            quote.get('valid_to'), valid_from)
        document_type_id = header.get('document_type_id') \
            or quote.get('document_type_id')
        quote_no = self._allocate_no(
            QUOTE_OBJECT, document_type_id, quote_date, 'quote_date')

        data = transform(
            quote, HEADER_FIELD_MAP,
            overrides={
                'document_type_id': document_type_id,
                'quote_no': quote_no,
                'quote_date': quote_date,
                'price_date': quote_date,
                'valid_from': valid_from,
                'valid_to': valid_to,
                'revision_no': revision_no,
                'revised_from_id': revised_from_id,
                'status': STATUS_DRAFT,
                'approval_status': 'not_required',
                'pricing_status': 'pending',
                'net_amount': 0,
                'tax_amount': 0,
                'gross_amount': 0,
            },
            drop_none=True,
        )
        data.update(header)
        data = {k: v for k, v in data.items() if v is not None}

        with self.framework.transaction():
            result = self.framework.execute(QUOTE_OBJECT, 'crud_create', data)
            if not result or not result.success:
                message = getattr(result, 'message', '未知错误') or ''
                if 'revised_from' in message.lower() or 'unique' in message.lower():
                    raise QuotationConversionError(
                        '该报价已存在修订单（revised_from_id 唯一）',
                        'SQ_ERR_ALREADY_REVISED', quote.get('id'))
                raise QuotationConversionError(
                    '创建报价失败: %s' % message,
                    'SQ_ERR_QUOTE_CREATE_FAILED', quote.get('id'))
            new_id = self._created_id(result)

            # 备选行父链要按「旧行 id → 新行 id」重映射，不能直接搬 parent_line_id
            id_map: Dict[Any, Any] = {}
            pending_parent = []
            for row in self._load_lines(quote['id']):
                line_data = {field: row.get(field) for field in (
                    'line_type_id', 'item_id', 'description', 'qty', 'uom_id',
                    'unit_price', 'price_source', 'tax_code_id',
                    'plant_location_id', 'requested_date', 'service_start_date',
                    'service_end_date', 'configuration_id', 'price_includes_tax',
                    # [CPQ T1/T2/T6] 修订复制时折扣/配置/取价快照与来源设备一并保留
                    'discount_percent', 'config_snapshot',
                    'config_snapshot_version', 'price_snapshot',
                    'source_equipment_id',
                    'price_transfer_mode', 'probable_win_percent', 'remark')}
                line_data.update({
                    'quote_id': new_id,
                    'line_no': row.get('line_no'),
                    'status': 'open',
                    'net_amount': row.get('net_amount') or 0,
                    'tax_base_amount': row.get('tax_base_amount') or 0,
                    'tax_rate_percent': row.get('tax_rate_percent'),
                    'tax_amount': row.get('tax_amount') or 0,
                    'gross_amount': row.get('gross_amount') or 0,
                })
                line_data = {k: v for k, v in line_data.items() if v is not None}
                line_result = self.framework.execute(
                    QUOTE_LINE_OBJECT, 'crud_create', line_data)
                if not line_result or not line_result.success:
                    raise QuotationConversionError(
                        '复制报价行失败（行 %s）: %s'
                        % (row.get('line_no'),
                           getattr(line_result, 'message', '未知错误')),
                        'SQ_ERR_QUOTE_LINE_CREATE_FAILED', quote.get('id'))
                new_line_id = self._created_id(line_result)
                id_map[row.get('id')] = new_line_id
                if row.get('parent_line_id') not in (None, ''):
                    pending_parent.append((new_line_id, row.get('parent_line_id')))

            for new_line_id, old_parent_id in pending_parent:
                mapped = id_map.get(old_parent_id)
                if mapped in (None, ''):
                    continue
                update_result = self.framework.execute(
                    QUOTE_LINE_OBJECT, 'crud_update',
                    {'id': new_line_id, 'parent_line_id': mapped})
                if not update_result or not update_result.success:
                    raise QuotationConversionError(
                        '复制报价行父链失败（行 %s）: %s'
                        % (new_line_id,
                           getattr(update_result, 'message', '未知错误')),
                        'SQ_ERR_QUOTE_LINE_CREATE_FAILED', quote.get('id'))
        return new_id

    @staticmethod
    def _sane_valid_to(valid_to: Any, valid_from: str) -> str:
        """继承有效期；若已过期则按 30 天重新给窗（否则草稿创建被 R-SQ-4 拒绝）。"""
        candidate = _as_date(valid_to)
        baseline = _as_date(valid_from) or date.today()
        if candidate is None or candidate < baseline:
            return (baseline + timedelta(days=30)).isoformat()
        return candidate.isoformat()

    # ------------------------------------------------------------------ 工具
    def _update_quote(self, quote_id: Any, data: Dict[str, Any]) -> None:
        result = self.framework.execute(QUOTE_OBJECT, 'crud_update',
                                        {'id': quote_id, **data})
        if not result or not result.success:
            raise QuotationConversionError(
                '更新报价失败: %s' % getattr(result, 'message', '未知错误'),
                'SQ_ERR_QUOTE_UPDATE_FAILED', quote_id)

    def _allocate_no(self, bo: str, document_type_id: Any, business_date: Any,
                     date_field: str) -> Optional[str]:
        if document_type_id in (None, '') or business_date in (None, ''):
            return None
        from meta.core.doc_flow_conversion import allocate_conversion_number
        return allocate_conversion_number(
            self.ds, bo, document_type_id=document_type_id,
            business_date=business_date, date_field=date_field)

    @staticmethod
    def _created_id(result) -> Any:
        return created_id(result, QuotationConversionError, 'SQ_ERR_CREATE_RESULT_MISSING_ID')


# ---------------------------------------------------------------------- action


def _quote_id(params: Dict[str, Any]) -> Any:
    return (params.get('quote_id') or params.get('sales_quotation_id')
            or params.get('source_doc_id') or params.get('id'))


def convert_quotation_handler(params: Dict[str, Any], context=None) -> Dict[str, Any]:
    """BO Action：`sales_quotation.convert`。"""
    inject_user_context()
    quote_id = _quote_id(params)
    if quote_id in (None, ''):
        return {'success': False, 'data': None, 'message': '缺少 quote_id',
                'code': 'SQ_ERR_INVALID_ARGUMENT'}
    header = {key: params.get(key) for key in (
        'document_type_id', 'order_no', 'order_date')}
    dry_run = str(params.get('mode') or '').strip().lower() == 'validate' \
        or bool(params.get('validate'))
    try:
        result = SalesQuotationConversionService().convert(
            int(quote_id), header, params.get('lines'),
            price_mode=params.get('price_mode'), dry_run=dry_run)
    except QuotationConversionError as e:
        return {'success': False, 'data': None, 'message': e.message,
                'code': e.code}
    if result.get('dry_run'):
        return {'success': True, 'data': result,
                'message': '预检通过：可转化 %d 行（未写库）'
                           % result.get('line_count', 0)}
    return {'success': True, 'data': result,
            'message': '已转为销售订单 %s' % result.get('order_no')}


def revise_quotation_handler(params: Dict[str, Any], context=None) -> Dict[str, Any]:
    """BO Action：`sales_quotation.revise`。"""
    inject_user_context()
    quote_id = _quote_id(params)
    if quote_id in (None, ''):
        return {'success': False, 'data': None, 'message': '缺少 quote_id',
                'code': 'SQ_ERR_INVALID_ARGUMENT'}
    header = {key: params.get(key) for key in (
        'document_type_id', 'valid_from', 'valid_to')}
    try:
        result = SalesQuotationConversionService().revise(
            int(quote_id), {k: v for k, v in header.items() if v is not None})
    except QuotationConversionError as e:
        return {'success': False, 'data': None, 'message': e.message,
                'code': e.code}
    return {'success': True, 'data': result, 'message': '已生成修订报价'}


def renew_quotation_handler(params: Dict[str, Any], context=None) -> Dict[str, Any]:
    """BO Action：`sales_quotation.renew`。"""
    inject_user_context()
    quote_id = _quote_id(params)
    if quote_id in (None, ''):
        return {'success': False, 'data': None, 'message': '缺少 quote_id',
                'code': 'SQ_ERR_INVALID_ARGUMENT'}
    try:
        result = SalesQuotationConversionService().renew(
            int(quote_id), params.get('valid_to'))
    except QuotationConversionError as e:
        return {'success': False, 'data': None, 'message': e.message,
                'code': e.code}
    return {'success': True, 'data': result,
            'message': '有效期已延长至 %s' % result.get('valid_to')}


def copy_quotation_handler(params: Dict[str, Any], context=None) -> Dict[str, Any]:
    """BO Action：`sales_quotation.copy`。"""
    inject_user_context()
    quote_id = _quote_id(params)
    if quote_id in (None, ''):
        return {'success': False, 'data': None, 'message': '缺少 quote_id',
                'code': 'SQ_ERR_INVALID_ARGUMENT'}
    try:
        result = SalesQuotationConversionService().copy(int(quote_id))
    except QuotationConversionError as e:
        return {'success': False, 'data': None, 'message': e.message,
                'code': e.code}
    return {'success': True, 'data': result, 'message': '已复制为新报价'}
