# -*- coding: utf-8 -*-
"""运费结算单 —— 最小计费事实 + 发票匹配锚点（P2-b）。

依据: docs/specs/research-mto-fulfillment-fusion-2026-12-11.md §4.5.5 / §6:288-292

口径:
  ① 计费事实独立于货物发票：`rate` 按 qty × unit_price 冻结行金额与费率快照，
     之后任何路径不得回写金额（行更新仅在 draft 允许）；
  ② 匹配只回写引用：`match_invoice_line` 按业务键 match_key 行级反查，
     写 matched_invoice_line_id / matched_at 两列，不碰 qty / unit_price / amount；
  ③ 状态全部走声明式 `apply_state`（draft → rated → invoiced → closed），
     本服务不维护第二套状态机；
  ④ 取号走 DocumentNumberService（序列 FRT），必须在事务外执行。
"""

import json
import logging
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional

from meta.core.meta_repository import MetaRepository
from meta.core.state_action import apply_state
from meta.core.tenant_sql_guard import apply_tenant_scope, tenant_condition
from meta.core.coercion import as_float, now_str
from meta.core.carrier_ref import resolve_carrier_fields
from meta.core.feature_flags import is_enabled
from meta.generated.doc_flow_rules import RULE_ID_DELIVERY_TO_FREIGHT_ORDER_LINE

logger = logging.getLogger(__name__)

HEADER_OBJECT = 'freight_order'
LINE_OBJECT = 'freight_order_line'
HEADER_TABLE = 'freight_orders'
LINE_TABLE = 'freight_order_lines'
DELIVERY_TABLE = 'deliveries'

STATUS_DRAFT = 'draft'
STATUS_RATED = 'rated'
STATUS_INVOICED = 'invoiced'
STATUS_CLOSED = 'closed'

FREIGHT_STATE_INVALID = 'FRT_STATE_INVALID'
FREIGHT_NO_LINES = 'FRT_NO_LINES'
FREIGHT_LINE_LOCKED = 'FRT_LINE_LOCKED'
FREIGHT_LINE_NOT_FOUND = 'FRT_LINE_NOT_FOUND'
FREIGHT_LINE_MATCH_CONFLICT = 'FRT_LINE_MATCH_CONFLICT'
FREIGHT_UNMATCHED = 'FRT_UNMATCHED'
FREIGHT_DELIVERY_NOT_FOUND = 'FRT_DELIVERY_NOT_FOUND'
FREIGHT_DELIVERY_STATE = 'FRT_DELIVERY_STATE'

#: 可生成运费单的交付单状态（已发运及其后续里程碑；取消/红冲不允许计费）
FREIGHT_DELIVERY_STATUSES = ('shipped', 'arrived', 'posted', 'closed')

#: [L25 S6] 销售履约试点：发运估算 → 运费单行 的声明式规则 / 统一规则运行开关
PILOT_RULE_ID = RULE_ID_DELIVERY_TO_FREIGHT_ORDER_LINE
PILOT_FLAG = 'DOC_FLOW_PILOT_FREIGHT_FROM_DELIVERY'


def _num(value: Any) -> float:
    resolved = as_float(value)
    return 0.0 if resolved is None else resolved


def _money(value: float) -> float:
    return round(float(value) + 0.0, 4)


class FreightOrderError(ValueError):
    """运费单守卫拒绝写入。`field_name` / `rule` 供前端定位。"""

    def __init__(self, message: str, field_name: str = '', rule: str = ''):
        super().__init__(message)
        self.message = message
        self.field_name = field_name
        self.rule = rule


class FreightOrderService:
    """运费单 create / add_line / rate / match_invoice_line / close。"""

    def __init__(self, data_source=None):
        self._ds = data_source

    @property
    def ds(self):
        if self._ds is None:
            from meta.core.datasource import get_data_source
            from meta.core.db_path import get_meta_db_path
            self._ds = get_data_source('sqlite', database=get_meta_db_path())
        return self._ds

    # ------------------------------------------------------------ 读

    def _header(self, freight_order_id: Any) -> Dict[str, Any]:
        sql = ('SELECT * FROM %s WHERE id = ?' % HEADER_TABLE)
        sql, params = apply_tenant_scope(
            sql, [freight_order_id], HEADER_TABLE, data_source=self.ds)
        rows = self.ds.query(sql, params)
        if not rows:
            raise FreightOrderError('运费单不存在: %s' % freight_order_id,
                                    field_name='id', rule='RECORD_NOT_FOUND')
        return dict(rows[0])

    def _lines(self, freight_order_id: Any) -> List[Dict[str, Any]]:
        sql = ('SELECT * FROM %s WHERE freight_order_id = ? ORDER BY line_no'
               % LINE_TABLE)
        sql, params = apply_tenant_scope(
            sql, [freight_order_id], LINE_TABLE, data_source=self.ds)
        return [dict(row) for row in self.ds.query(sql, params)]

    def get(self, freight_order_id: Any) -> Dict[str, Any]:
        header = self._header(freight_order_id)
        header['lines'] = self._lines(freight_order_id)
        return header

    # ------------------------------------------------------------ 建单

    def create(self, payload: Dict[str, Any],
               lines: Optional[List[Dict[str, Any]]] = None,
               actor: Any = None) -> Dict[str, Any]:
        """建头 + 可选行；单号按 FRT 序列分配（必须在事务外）。"""
        data = dict(payload or {})
        data.setdefault('freight_date', now_str())
        data.setdefault('status', STATUS_DRAFT)
        data.setdefault('total_amount', 0)
        if any(key in data for key in (
                'carrier_id', 'carrier_party_id', 'carrier_name')):
            resolved = resolve_carrier_fields(
                self.ds,
                carrier_id=data.get('carrier_id'),
                party_id=data.get('carrier_party_id'),
                carrier_name=data.get('carrier_name'))
            if resolved.get('carrier_id') is not None:
                data.update(resolved)
            elif resolved.get('carrier_name') is not None:
                data['carrier_name'] = resolved['carrier_name']
        if not data.get('freight_no'):
            from meta.services.document_number_service import (
                DocumentNumberService)
            number = DocumentNumberService(self.ds).allocate_for(
                HEADER_OBJECT, data, required=True)
            if not number:
                raise FreightOrderError('运费单取号失败', field_name='freight_no',
                                        rule='NUMBER_SEQUENCE_UNAVAILABLE')
            data['freight_no'] = number
            data['freight_date'] = data.get('freight_date') or now_str()
        data['created_at'] = data.get('created_at') or now_str()
        data['updated_at'] = data.get('updated_at') or data['created_at']
        freight_order_id = MetaRepository(self.ds, HEADER_OBJECT).insert(data)

        created_lines = []
        for index, line in enumerate(lines or [], start=1):
            created_lines.append(
                self._insert_line(freight_order_id, line, index))
        return {'id': freight_order_id, 'freight_no': data['freight_no'],
                'status': data.get('status'), 'lines': created_lines}

    def _insert_line(self, freight_order_id: Any, line: Dict[str, Any],
                     default_no: int) -> Dict[str, Any]:
        payload = dict(line or {})
        payload.setdefault('line_no', default_no)
        payload.setdefault('qty', 0)
        payload.setdefault('unit_price', 0)
        payload['freight_order_id'] = freight_order_id
        # 金额只在 rate 时冻结：建单阶段一律 0，避免「先有金额后有费率」
        payload['amount'] = 0
        payload['created_at'] = now_str()
        payload['updated_at'] = payload['created_at']
        line_id = MetaRepository(self.ds, LINE_OBJECT).insert(payload)
        return {'id': line_id, 'line_no': payload['line_no'],
                'amount': 0}

    def add_line(self, freight_order_id: Any,
                 line: Dict[str, Any]) -> Dict[str, Any]:
        """draft 期间追加计费行；rated 之后拒绝（金额已冻结）。"""
        header = self._header(freight_order_id)
        if header.get('status') != STATUS_DRAFT:
            raise FreightOrderError('仅草稿运费单可追加计费行', field_name='status',
                                    rule=FREIGHT_LINE_LOCKED)
        next_no = max([int(row.get('line_no') or 0)
                       for row in self._lines(freight_order_id)] or [0]) + 1
        return self._insert_line(freight_order_id, line, next_no)

    # ------------------------------------------------------------ 计费来源

    def _delivery(self, delivery_id: Any) -> Optional[Dict[str, Any]]:
        sql = 'SELECT * FROM %s WHERE id = ?' % DELIVERY_TABLE
        sql, params = apply_tenant_scope(
            sql, [delivery_id], DELIVERY_TABLE, data_source=self.ds)
        rows = self.ds.query(sql, params)
        return dict(rows[0]) if rows else None

    def create_from_delivery(self, delivery_id: Any,
                             payload: Optional[Dict[str, Any]] = None,
                             actor: Any = None) -> Dict[str, Any]:
        """发运事实 → draft 运费单计费行（计费来源，spec §7 D3）。

        · 估算三字段（计费重量 / 趟次 / 估算运费）取自交付单，payload 可逐项覆盖；
        · 行数量 = 计费重量 × 趟次（任一缺失退化为 1），行单价 = 估算运费 ÷ 数量；
        · 金额仍不预置（amount=0），由 rate 冻结 ⇒ 估算只定数量与费率，
          不构成结算事实，避免「先有金额后补费率」的倒摊。
        """
        data = dict(payload or {})
        delivery = self._delivery(delivery_id)
        if delivery is None:
            raise FreightOrderError('交付单不存在: %s' % delivery_id,
                                    field_name='delivery_id',
                                    rule=FREIGHT_DELIVERY_NOT_FOUND)
        if str(delivery.get('status')) not in FREIGHT_DELIVERY_STATUSES:
            raise FreightOrderError(
                '交付单未发运（当前状态：%s），不能生成运费单'
                % delivery.get('status'), field_name='delivery_id',
                rule=FREIGHT_DELIVERY_STATE)

        weight = _num(data.get('chargeable_weight')
                      if data.get('chargeable_weight') is not None
                      else delivery.get('chargeable_weight'))
        trips = _num(data.get('trip_count')
                     if data.get('trip_count') is not None
                     else delivery.get('trip_count'))
        estimate = _num(data.get('estimated_freight_amount')
                        if data.get('estimated_freight_amount') is not None
                        else delivery.get('estimated_freight_amount'))
        qty = _money(weight * trips) if weight > 0 and trips > 0 else 1.0
        unit_price = _money(estimate / qty) if estimate > 0 else 0.0

        header = {
            'delivery_id': int(delivery['id']),
            'org_id': delivery.get('org_id'),
            'currency_id': delivery.get('currency_id'),
            'chargeable_weight': weight or None,
            'trip_count': int(trips) if trips else None,
            'freight_date': data.get('freight_date') or now_str(),
        }
        carrier_inputs = {
            'carrier_id': data.get('carrier_id') if data.get('carrier_id')
            is not None else delivery.get('carrier_id'),
            'party_id': data.get('carrier_party_id'),
            'carrier_name': data.get('carrier_name') or delivery.get(
                'carrier_name'),
        }
        if any(value not in (None, '') for value in carrier_inputs.values()):
            resolved = resolve_carrier_fields(self.ds, **carrier_inputs)
            if resolved.get('carrier_id') is not None:
                header['carrier_id'] = resolved['carrier_id']
                header['carrier_name'] = resolved['carrier_name']
                header['carrier_party_id'] = resolved['carrier_party_id']
            elif resolved.get('carrier_name') is not None:
                header['carrier_name'] = resolved['carrier_name']
        header.update({key: value for key, value in data.items()
                       if key not in ('delivery_id', 'freight_date',
                                      'estimated_freight_amount',
                                      'rate_record_id')})
        if is_enabled(PILOT_FLAG):
            line = self._map_delivery_line_via_pilot_rule(
                delivery, data, qty)
        else:
            line = {
                'description': '发运 %s 运费（估算 %s）'
                               % (delivery.get('delivery_no'),
                                  estimate or '未给'),
                'qty': qty,
                'unit_price': unit_price,
                'rate_record_id': data.get('rate_record_id'),
            }
        created = self.create(header, lines=[line], actor=actor)
        created['delivery_no'] = delivery.get('delivery_no')
        created['estimate'] = {
            'chargeable_weight': weight,
            'trip_count': trips,
            'estimated_freight_amount': estimate,
        }
        return created

    def _map_delivery_line_via_pilot_rule(self, delivery, data, qty):
        """S6 试点：经统一规则运行（build_mapping_plan/build_row_data + map_hook）
        生成运费单行字段；不改旧 API 响应/权限/取号/建单语义。"""
        from meta.core.coercion import now_iso
        from meta.core.doc_flow_derive_engine import (
            build_mapping_plan, build_row_data,
        )
        from meta.core.doc_flow_mapping_hooks import DocFlowMappingHooks
        from meta.core.doc_flow_runtime_hooks import (
            DocFlowHookError, HookContext, run_map_hook,
        )
        from meta.core.models import registry
        from meta.core.rule_provider import get_doc_flow_rule

        rule = get_doc_flow_rule(self.ds, PILOT_RULE_ID)
        if rule is None or rule.get('status') != 'active':
            raise FreightOrderError(
                '运费单规则 %s 未注册或已停用' % PILOT_RULE_ID,
                field_name='rule_id', rule='FRT_RULE_UNAVAILABLE')
        hook_id = str(rule.get('map_hook') or '').strip()
        if not hook_id:
            raise FreightOrderError(
                '运费单规则 %s 未声明 map_hook' % PILOT_RULE_ID,
                field_name='map_hook', rule='FRT_RULE_UNAVAILABLE')
        source_obj = registry.get(rule.get('source_bo') or 'delivery')
        target_obj = registry.get(rule.get('target_bo') or 'freight_order_line')
        if source_obj is None or target_obj is None:
            raise FreightOrderError(
                '运费单规则 %s 的源/目标 BO 未注册' % PILOT_RULE_ID,
                rule='FRT_RULE_UNAVAILABLE')

        source_vals = dict(delivery)
        for key in ('chargeable_weight', 'trip_count',
                    'estimated_freight_amount'):
            if data.get(key) is not None:
                source_vals[key] = data.get(key)
        if data.get('rate_record_id') is not None:
            source_vals['rate_record_id'] = data.get('rate_record_id')

        plan = build_mapping_plan(rule, source_obj, target_obj)
        hook_ctx = DocFlowMappingHooks.build_context(
            source_vals, {}, 'freight_order_service', now_iso())
        row_data = build_row_data(
            rule, plan, source_vals, target_obj, qty, {}, None,
            hook_ctx, [])
        try:
            from meta.core.tenant_context import current_tenant_id
            tenant_id = int(current_tenant_id() or 0)
        except Exception:  # noqa: BLE001 - 无租户上下文按平台基线
            tenant_id = 0
        ctx = HookContext(
            stage='map', rule=rule, tenant_id=tenant_id,
            source={'bo': source_obj.id, 'id': delivery.get('id'),
                    'item': '', 'values': source_vals},
            head={},
            target={'bo': target_obj.id, 'line_bo': '', 'fields': {}},
            derived_by='freight_order_service', now=now_iso())
        try:
            mapped = run_map_hook(
                hook_id, ctx, target_obj, tenant_id=tenant_id)
        except DocFlowHookError as exc:
            raise FreightOrderError(
                exc.message, field_name='delivery_id', rule=exc.code) from exc
        if mapped is None:
            raise FreightOrderError(
                'map_hook %s 未返回映射结果' % hook_id,
                field_name='map_hook', rule='FRT_RULE_UNAVAILABLE')
        row_data.update(mapped.get('db_values') or {})
        field_by_col = {
            f.db_column: f.id for f in target_obj.get_persistent_fields()
        }
        return {
            field_by_col[col]: value
            for col, value in row_data.items() if col in field_by_col
        }

    # ------------------------------------------------------------ 计费

    def rate(self, freight_order_id: Any, actor: Any = None) -> Dict[str, Any]:
        """draft → rated：冻结费率快照与行金额，汇总表头合计。"""
        header = self._header(freight_order_id)
        if header.get('status') != STATUS_DRAFT:
            raise FreightOrderError('仅草稿运费单可计费', field_name='status',
                                    rule=FREIGHT_STATE_INVALID)
        lines = self._lines(freight_order_id)
        if not lines:
            raise FreightOrderError('运费单无计费行，不能计费',
                                    field_name='lines', rule=FREIGHT_NO_LINES)
        total = 0.0
        for line in lines:
            qty = _num(line.get('qty'))
            price = _num(line.get('unit_price'))
            amount = _money(qty * price)
            snapshot = json.dumps(
                {'rate_record_id': line.get('rate_record_id'),
                 'qty': qty, 'unit_price': price},
                ensure_ascii=False, sort_keys=True)
            match_key = line.get('match_key') or '%s-%s' % (
                header.get('freight_no'), line.get('line_no'))
            line_clause, line_extra = tenant_condition(LINE_TABLE, self.ds)
            update_sql = (
                'UPDATE %s SET amount = ?, rate_snapshot = ?, match_key = ?, '
                'updated_at = ? WHERE id = ?' % LINE_TABLE)
            update_params = [amount, snapshot, match_key, now_str(),
                             line.get('id')]
            if line_clause:
                update_sql += ' AND ' + line_clause
                update_params += line_extra
            self.ds.execute(update_sql, update_params)
            total += amount
        total = _money(total)
        # 行金额先行落库（同一状态迁移前置），再迁移表头状态
        header_clause, header_extra = tenant_condition(HEADER_TABLE, self.ds)
        header_sql = (
            'UPDATE %s SET total_amount = ?, updated_at = ? WHERE id = ?'
            % HEADER_TABLE)
        header_params = [total, now_str(), freight_order_id]
        if header_clause:
            header_sql += ' AND ' + header_clause
            header_params += header_extra
        self.ds.execute(header_sql, header_params)
        apply_state(self.ds, HEADER_OBJECT, HEADER_TABLE, 'rate',
                    freight_order_id, extra_fields={'rated_at': now_str()})
        return {'id': freight_order_id, 'status': STATUS_RATED,
                'total_amount': total, 'line_count': len(lines)}

    # ------------------------------------------------------------ 匹配

    def match_invoice_line(self, match_key: Any,
                           invoice_line_id: Any) -> Dict[str, Any]:
        """按业务键行级反查：只写引用与时间，不回写金额。"""
        if not match_key:
            raise FreightOrderError('匹配键不能为空', field_name='match_key',
                                    rule=FREIGHT_LINE_NOT_FOUND)
        sql = ('SELECT * FROM %s WHERE match_key = ?' % LINE_TABLE)
        sql, params = apply_tenant_scope(
            sql, [match_key], LINE_TABLE, data_source=self.ds)
        rows = self.ds.query(sql, params)
        if not rows:
            raise FreightOrderError('匹配键 %s 未命中计费行' % match_key,
                                    field_name='match_key',
                                    rule=FREIGHT_LINE_NOT_FOUND)
        line = dict(rows[0])
        header = self._header(line.get('freight_order_id'))
        if header.get('status') not in (STATUS_RATED, STATUS_INVOICED):
            raise FreightOrderError('运费单未计费，不能匹配发票',
                                    field_name='status',
                                    rule=FREIGHT_STATE_INVALID)
        existing = line.get('matched_invoice_line_id')
        if existing not in (None, '', 0):
            if str(existing) == str(invoice_line_id):
                return {'line_id': line.get('id'), 'status': header.get('status'),
                        'already_matched': True}
            raise FreightOrderError('计费行已匹配其他发票行', field_name='match_key',
                                    rule=FREIGHT_LINE_MATCH_CONFLICT)
        self.ds.execute(
            'UPDATE %s SET matched_invoice_line_id = ?, matched_at = ?, '
            'updated_at = ? WHERE id = ?' % LINE_TABLE,
            [invoice_line_id, now_str(), now_str(), line.get('id')])
        status = header.get('status')
        freight_order_id = header.get('id')
        if status == STATUS_RATED and self._all_matched(freight_order_id):
            apply_state(self.ds, HEADER_OBJECT, HEADER_TABLE, 'invoice',
                        freight_order_id, extra_fields={'invoiced_at': now_str()})
            status = STATUS_INVOICED
        return {'line_id': line.get('id'), 'status': status,
                'already_matched': False}

    def _all_matched(self, freight_order_id: Any) -> bool:
        lines = self._lines(freight_order_id)
        return bool(lines) and all(
            line.get('matched_invoice_line_id') not in (None, '', 0)
            for line in lines)

    # ------------------------------------------------------------ 发票红冲释放

    def release_invoice_lines(self, invoice_line_ids: Iterable[Any],
                              actor: Any = None) -> Dict[str, Any]:
        """采购发票红冲后解除计费行引用（只清引用，不回写金额）。

        · 释放范围 = `matched_invoice_line_id` 落在给定发票行集合内的计费行；
        · 释放后表头仍为 invoiced 且不再「全部匹配」⇒ 退回 rated（closed 不回退）；
        · 金额 / 费率快照保持不变：红冲只解除「已开票」，不构成重新计费。
        """
        targets = {str(value) for value in (invoice_line_ids or [])
                   if value not in (None, '')}
        if not targets:
            return {'released': 0, 'reopened': []}
        sql = ('SELECT id, freight_order_id, matched_invoice_line_id FROM %s '
               'WHERE matched_invoice_line_id IS NOT NULL' % LINE_TABLE)
        sql, params = apply_tenant_scope(sql, [], LINE_TABLE, data_source=self.ds)
        affected = [dict(row) for row in self.ds.query(sql, params)
                    if str(row.get('matched_invoice_line_id')) in targets]
        if not affected:
            return {'released': 0, 'reopened': []}
        stamp = now_str()
        for row in affected:
            self.ds.update(LINE_TABLE, row.get('id'),
                           {'matched_invoice_line_id': None,
                            'matched_at': None, 'updated_at': stamp})
        reopened = []
        for freight_order_id in {row.get('freight_order_id')
                                 for row in affected}:
            header = self._header(freight_order_id)
            if header.get('status') != STATUS_INVOICED:
                continue
            if self._all_matched(freight_order_id):
                continue
            apply_state(self.ds, HEADER_OBJECT, HEADER_TABLE, 'reopen',
                        freight_order_id, extra_fields={'invoiced_at': None})
            reopened.append(freight_order_id)
        return {'released': len(affected), 'reopened': reopened}

    def invoice(self, freight_order_id: Any, actor: Any = None) -> Dict[str, Any]:
        """rated → invoiced：要求全部计费行已匹配发票（与自动开票同口径）。"""
        header = self._header(freight_order_id)
        if header.get('status') == STATUS_INVOICED:
            return {'id': freight_order_id, 'status': STATUS_INVOICED,
                    'already_invoiced': True}
        if header.get('status') != STATUS_RATED:
            raise FreightOrderError('仅已计费运费单可开票', field_name='status',
                                    rule=FREIGHT_STATE_INVALID)
        if not self._all_matched(freight_order_id):
            raise FreightOrderError('存在未匹配发票的计费行', field_name='lines',
                                    rule=FREIGHT_UNMATCHED)
        apply_state(self.ds, HEADER_OBJECT, HEADER_TABLE, 'invoice',
                    freight_order_id, extra_fields={'invoiced_at': now_str()})
        return {'id': freight_order_id, 'status': STATUS_INVOICED,
                'already_invoiced': False}

    # ------------------------------------------------------------ 关闭

    def close(self, freight_order_id: Any, actor: Any = None) -> Dict[str, Any]:
        """invoiced → closed：要求全部计费行已匹配发票。"""
        header = self._header(freight_order_id)
        if header.get('status') == STATUS_CLOSED:
            return {'id': freight_order_id, 'status': STATUS_CLOSED,
                    'already_closed': True}
        if header.get('status') != STATUS_INVOICED:
            raise FreightOrderError('仅已开票运费单可关闭', field_name='status',
                                    rule=FREIGHT_STATE_INVALID)
        if not self._all_matched(freight_order_id):
            raise FreightOrderError('存在未匹配发票的计费行', field_name='lines',
                                    rule=FREIGHT_UNMATCHED)
        apply_state(self.ds, HEADER_OBJECT, HEADER_TABLE, 'close',
                    freight_order_id, extra_fields={'closed_at': now_str()})
        return {'id': freight_order_id, 'status': STATUS_CLOSED,
                'already_closed': False}