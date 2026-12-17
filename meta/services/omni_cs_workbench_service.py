# -*- coding: utf-8 -*-
"""客服工作台读模型服务（cs_case_view 查询投影 + 详情侧栏）。

依据: docs/specs/spec-commerce-after-sales-customer-service-2026-12-17.md
      §7.1 查询投影 / §7.2 工作台列表 / §7.3 详情侧栏 / §9 T7

口径:
  · 只读投影：查询 cs_case_view（meta/schemas/cs_case_view.yaml 声明，
    不落物理读模型表、不双写）；派生列在视图查询表达式中计算。
  · 列表默认排序：platform_deadline_at ASC NULLS LAST → first_response_due_at
    ASC → priority DESC（critical > major > minor）→ updated_at DESC。
  · 筛选：domain / case_type(_code) / status / priority / shop_id / assignee /
    sla_breached / keyword（case_no / order_no / after_sale_no / 手机号后四位）。
  · 数据范围：tenant_id 必带；allowed_shop_ids=None 表示不限，空列表表示
    无可见店铺（返回空集 / 详情 None）。
  · 详情侧栏只读聚合：订单 / 售后（平台镜像 + 退款）/ 证据（case_evidence）/
    知识（T10 前空列表占位）；客户 PII 只出脱敏投影。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

from meta.services.case_evidence_service import list_evidence
from meta.services.omni_common import (
    as_int,
    rows,
    table_has_column,
    tenant_id as current_tenant_id,
)
from meta.services.omni_read_model_service import OmniReadModelService

VIEW_TABLE = 'cs_case_view'
DEFAULT_PAGE_SIZE = 20
MAX_PAGE_SIZE = 200

#: §7.1 投影字段（含内部辅助列）
PROJECTION_FIELDS = (
    'id', 'case_id', 'case_no', 'case_type_code', 'domain', 'channel',
    'status', 'priority', 'shop_id', 'assignee',
    'first_response_due_at', 'first_response_breached',
    'due_at', 'due_breached',
    'platform_deadline_at', 'platform_deadline_breached',
    'sla_breached', 'csat_score', 'customer_id', 'customer_name',
    'order_no', 'order_status', 'after_sale_type', 'after_sale_status',
    'arbitration_status', 'updated_at',
    'after_sale_no', 'customer_phone_last4', 'refund_ref',
    'org_id', 'tenant_id',
)

#: 字段 → 来源（便于审计与契约测试）
FIELD_SOURCES: Dict[str, str] = {
    'id': 'cases.id',
    'case_id': 'cases.id',
    'case_no': 'cases.case_no',
    'case_type_code': 'cases.case_type_code',
    'domain': 'case_types.domain',
    'channel': 'cases.channel',
    'status': 'cases.status',
    'priority': 'cases.severity',
    'shop_id': 'channel_after_sales.shop_id / channel_order_exts.shop_id',
    'assignee': 'cases.owner_user_id',
    'first_response_due_at': 'cases.first_response_due_at',
    'first_response_breached': 'derived: first_response_due_at vs now',
    'due_at': 'cases.due_at',
    'due_breached': 'derived: due_at vs now',
    'platform_deadline_at': 'channel_after_sales.platform_deadline_at',
    'platform_deadline_breached': 'derived: platform_deadline_at vs now',
    'sla_breached': 'derived: any breach flag',
    'csat_score': 'cases.csat_score',
    'customer_id': 'sales_orders.customer_account_id / contact_party_id',
    'customer_name': 'sales_orders.contact_name_text / parties.name (masked)',
    'order_no': 'sales_orders.order_no / cases.source_doc_no',
    'order_status': 'sales_orders.status',
    'after_sale_type': 'channel_after_sales.after_sale_type',
    'after_sale_status': 'channel_after_sales.status',
    'arbitration_status': 'channel_after_sales.arbitration_status',
    'updated_at': 'cases.updated_at',
    'after_sale_no': 'channel_after_sales.external_after_sale_no',
    'customer_phone_last4': 'sales_orders.contact_phone_text (last 4)',
    'refund_ref': 'channel_after_sales.refund_request_ref / case_links.refund_record',
    'org_id': 'cases.org_id',
    'tenant_id': 'cases.tenant_id',
}

#: 可筛选字段（字段名 → 视图列名；case_type 为兼容别名）
FILTER_FIELDS: Dict[str, str] = {
    'domain': 'domain',
    'case_type_code': 'case_type_code',
    'case_type': 'case_type_code',
    'status': 'status',
    'priority': 'priority',
    'shop_id': 'shop_id',
    'assignee': 'assignee',
    'arbitration_status': 'arbitration_status',
    'after_sale_status': 'after_sale_status',
    'order_no': 'order_no',
    'case_no': 'case_no',
    'sla_breached': 'sla_breached',
    'first_response_breached': 'first_response_breached',
    'due_breached': 'due_breached',
    'platform_deadline_breached': 'platform_deadline_breached',
    'csat_score': 'csat_score',
}

INT_FILTER_FIELDS = frozenset({
    'shop_id', 'csat_score', 'sla_breached', 'first_response_breached',
    'due_breached', 'platform_deadline_breached',
})

#: 关键字检索列（case_no / 订单号 / 售后单号 / 手机号后四位）
KEYWORD_COLUMNS = (
    'case_no', 'order_no', 'after_sale_no', 'customer_phone_last4',
)

#: 可排序字段（priority 走 CASE 权重，避免枚举字典序错误）
ORDER_FIELDS = {
    'case_no': 'case_no',
    'status': 'status',
    'priority': 'priority',
    'shop_id': 'shop_id',
    'assignee': 'assignee',
    'csat_score': 'csat_score',
    'first_response_due_at': 'first_response_due_at',
    'due_at': 'due_at',
    'platform_deadline_at': 'platform_deadline_at',
    'updated_at': 'updated_at',
}

PRIORITY_RANK_SQL = (
    "CASE priority WHEN 'critical' THEN 3 WHEN 'major' THEN 2 "
    "WHEN 'minor' THEN 1 ELSE 0 END"
)

DEFAULT_ORDER_SQL = (
    "(platform_deadline_at IS NULL) ASC, platform_deadline_at ASC, "
    "(first_response_due_at IS NULL) ASC, first_response_due_at ASC, "
    + PRIORITY_RANK_SQL + " DESC, updated_at DESC, id DESC"
)

ORDER_SAFE_FIELDS = (
    'id', 'order_no', 'order_date', 'status', 'fulfillment_status',
    'channel', 'currency_id', 'gross_amount', 'net_amount',
)

AFTER_SALE_SAFE_FIELDS = (
    'id', 'shop_id', 'external_after_sale_no', 'after_sale_type', 'status',
    'external_status', 'applied_amount', 'actual_refund_amount',
    'platform_deadline_at', 'arbitration_status', 'linked_case_id',
    'linked_return_order_id', 'internal_return_order_id',
    'internal_exchange_order_id', 'refund_request_ref', 'return_tracking_no',
    'logistics_intercept_status', 'last_synced_at',
)

FULFILLMENT_SAFE_FIELDS = (
    'id', 'fulfillment_no', 'status', 'created_at',
)


def _safe_pick(row: Any, keys: Sequence[str]) -> Optional[Dict[str, Any]]:
    if not isinstance(row, dict):
        return None
    return {key: row.get(key) for key in keys if key in row}


class CaseWorkbenchService:
    """客服工作台只读服务（列表投影 + 详情侧栏）。"""

    def __init__(self, data_source: Any):
        self.ds = data_source

    # ------------------------------------------------------------ 内部工具
    def _view_ready(self) -> bool:
        return table_has_column(self.ds, VIEW_TABLE, 'case_id')

    @staticmethod
    def _normalize_scope(allowed_shop_ids: Any) -> Optional[List[int]]:
        if allowed_shop_ids is None:
            return None
        if isinstance(allowed_shop_ids, str):
            allowed_shop_ids = [x for x in allowed_shop_ids.split(',') if x]
        result = [as_int(x) for x in allowed_shop_ids if as_int(x)]
        return result

    @staticmethod
    def _order_sql(ordering: Optional[str]) -> str:
        if not ordering:
            return DEFAULT_ORDER_SQL
        parts: List[str] = []
        for raw in str(ordering).split(','):
            token = raw.strip()
            if not token:
                continue
            desc = token.startswith('-')
            field = token.lstrip('+-').strip()
            column = ORDER_FIELDS.get(field)
            if not column:
                continue
            if column == 'priority':
                expr = PRIORITY_RANK_SQL
            else:
                expr = column
            direction = 'DESC' if desc else 'ASC'
            parts.append('%s %s' % (expr, direction))
        if not parts:
            return DEFAULT_ORDER_SQL
        # 追加稳定次序
        parts.append('updated_at DESC')
        parts.append('id DESC')
        return ', '.join(parts)

    def _filter_params(self, filters: Optional[Dict[str, Any]]):

        clauses: List[str] = []
        params: List[Any] = []

        def _cast(field: str, value: Any) -> Any:
            if field in INT_FILTER_FIELDS:
                return as_int(value)
            return str(value)

        for raw_key, raw_value in (filters or {}).items():
            key = str(raw_key or '').strip()
            if not key or raw_value is None or raw_value == '':
                continue
            if key in ('page', 'page_size', 'keyword', 'ordering', 'tenant_id'):
                continue
            op = None
            if '__' in key:
                key, op = key.rsplit('__', 1)
            column = FILTER_FIELDS.get(key)
            if not column:
                continue
            if op == 'in':
                raw_values = (raw_value if isinstance(raw_value, (list, tuple))
                              else str(raw_value).split(','))
                values = [_cast(key, item) for item in raw_values
                          if str(item).strip() != '']
                values = [item for item in values if item not in (None, '')]
                if not values:
                    continue
                clauses.append('%s IN (%s)' % (
                    column, ', '.join('?' for _ in values)))
                params.extend(values)
            elif op == 'like':
                clauses.append('%s LIKE ?' % column)
                params.append('%' + str(raw_value).strip() + '%')
            elif op in ('lte', 'gte', 'ne'):
                symbol = {'lte': '<=', 'gte': '>=', 'ne': '!='}[op]
                clauses.append('%s %s ?' % (column, symbol))
                params.append(_cast(key, raw_value))
            elif op is None:
                clauses.append('%s = ?' % column)
                params.append(_cast(key, raw_value))
            else:
                # 未知操作符忽略（保持只读查询健壮）
                continue
        return clauses, params

    def _decorate(self, item: Dict[str, Any]) -> Dict[str, Any]:
        row = dict(item)
        overdue = bool(as_int(row.get('sla_breached')))
        row['_markers'] = {'overdue': overdue, 'held': False}
        return row

    # ------------------------------------------------------------ 列表
    def list_cases(self, *, filters: Optional[Dict[str, Any]] = None,
                   keyword: Optional[str] = None,
                   page: Any = 1, page_size: Any = DEFAULT_PAGE_SIZE,
                   allowed_shop_ids: Any = None,
                   ordering: Optional[str] = None,
                   tenant: Optional[Any] = None) -> Dict[str, Any]:
        """工作台列表查询投影（只读 + 租户 + 店铺范围 + 默认多键排序）。"""
        tenant_value = as_int(tenant if tenant is not None else current_tenant_id(), 1)
        page_no = max(1, as_int(page, 1) or 1)
        size = as_int(page_size, DEFAULT_PAGE_SIZE) or DEFAULT_PAGE_SIZE
        size = min(max(1, size), MAX_PAGE_SIZE)
        if not self._view_ready():
            return {'items': [], 'total': 0, 'page': page_no,
                    'page_size': size, 'read_only': True}

        clauses: List[str] = ['tenant_id = ?']
        params: List[Any] = [tenant_value]

        scope = self._normalize_scope(allowed_shop_ids)
        if scope is not None:
            if not scope:
                return {'items': [], 'total': 0, 'page': page_no,
                        'page_size': size, 'read_only': True}
            clauses.append('shop_id IN (%s)' % ', '.join('?' for _ in scope))
            params.extend(scope)

        filter_clauses, filter_params = self._filter_params(filters)
        clauses.extend(filter_clauses)
        params.extend(filter_params)

        kw = str(keyword or '').strip()
        if kw:
            like = '%' + kw + '%'
            clauses.append('(' + ' OR '.join(
                '%s LIKE ?' % column for column in KEYWORD_COLUMNS) + ')')
            params.extend([like] * len(KEYWORD_COLUMNS))

        where = ' WHERE ' + ' AND '.join(clauses)
        total_rows = rows(
            self.ds,
            'SELECT COUNT(*) AS total FROM %s%s' % (VIEW_TABLE, where),
            params)
        total = as_int(total_rows[0].get('total') if total_rows else 0)
        order_sql = self._order_sql(ordering)
        sql = ('SELECT * FROM %s%s ORDER BY %s LIMIT ? OFFSET ?'
               % (VIEW_TABLE, where, order_sql))
        found = rows(self.ds, sql, params + [size, (page_no - 1) * size])
        return {
            'items': [self._decorate(item) for item in found],
            'total': total,
            'page': page_no,
            'page_size': size,
            'read_only': True,
        }

    # ------------------------------------------------------------ 详情侧栏
    def _case360_bundle(self, case_id: int,
                        sales_order_id: Any = None) -> Dict[str, Any]:
        try:
            return OmniReadModelService(self.ds).case_360(
                sales_order_id=as_int(sales_order_id) or None,
                case_id=as_int(case_id)) or {}
        except Exception:  # noqa: BLE001 - 侧栏缺失不影响主详情
            return {}

    def _resolve_order_id(self, case_id: int,
                          tenant: int) -> Optional[int]:
        """订单 ID 兜底：cases 来源引用 → case_links(sales_order)。"""
        if table_has_column(self.ds, 'cases', 'source_object_type'):
            found = rows(
                self.ds,
                "SELECT source_object_id FROM cases WHERE id = ? AND "
                "source_object_type = 'sales_order' LIMIT 1",
                [case_id])
            if found:
                order_id = as_int(found[0].get('source_object_id'))
                if order_id:
                    return order_id
        if table_has_column(self.ds, 'case_links', 'relation'):
            clause = ''
            params: List[Any] = [case_id]
            if table_has_column(self.ds, 'case_links', 'tenant_id'):
                clause = ' AND tenant_id = ?'
                params.append(tenant)
            links = rows(
                self.ds,
                "SELECT object_id FROM case_links WHERE case_id = ? AND "
                "relation = 'sales_order'%s ORDER BY id LIMIT 1" % clause,
                params)
            if links:
                return as_int(links[0].get('object_id')) or None
        return None

    def get_case_detail(self, case_id: Any, *,
                        allowed_shop_ids: Any = None,
                        tenant: Optional[Any] = None) -> Optional[Dict[str, Any]]:
        """只读详情 + 侧栏（订单 / 售后 / 证据 / 知识占位）。"""
        if not self._view_ready():
            return None
        tenant_value = as_int(tenant if tenant is not None else current_tenant_id(), 1)
        case_key = as_int(case_id)
        if not case_key:
            return None
        found = rows(
            self.ds,
            'SELECT * FROM %s WHERE case_id = ? AND tenant_id = ? LIMIT 1'
            % VIEW_TABLE,
            [case_key, tenant_value])
        if not found:
            return None
        scope = self._normalize_scope(allowed_shop_ids)
        if scope is not None and as_int(found[0].get('shop_id')) not in scope:
            return None
        case_row = self._decorate(found[0])

        bundle = self._case360_bundle(case_key)
        if not bundle.get('order'):
            order_id = self._resolve_order_id(case_key, tenant_value)
            if order_id:
                bundle = self._case360_bundle(case_key, order_id)
        order_row = _safe_pick(bundle.get('order'), ORDER_SAFE_FIELDS)
        after_sales = [
            _safe_pick(item, AFTER_SALE_SAFE_FIELDS)
            for item in (bundle.get('after_sales') or [])
            if isinstance(item, dict)
        ]
        fulfillments = [
            _safe_pick(item, FULFILLMENT_SAFE_FIELDS)
            for item in (bundle.get('fulfillments') or [])
            if isinstance(item, dict)
        ]
        timeline = [
            {
                'id': item.get('id'),
                'object_type': item.get('object_type'),
                'object_id': item.get('object_id'),
                'action': item.get('action'),
                'actor': item.get('actor'),
                'at': item.get('at'),
            }
            for item in (bundle.get('events') or [])
            if isinstance(item, dict)
        ]
        evidence = list_evidence(self.ds, case_id=case_key, limit=50)
        return {
            'case': case_row,
            'order': order_row,
            'order_lines': bundle.get('lines') or [],
            'after_sale': {
                'type': case_row.get('after_sale_type'),
                'status': case_row.get('after_sale_status'),
                'arbitration_status': case_row.get('arbitration_status'),
                'platform_deadline_at': case_row.get('platform_deadline_at'),
                'refund_ref': case_row.get('refund_ref'),
                'records': after_sales,
                'refunds': bundle.get('refunds') or [],
            },
            'fulfillments': fulfillments,
            'evidence': evidence.get('items', []),
            'evidence_total': evidence.get('total', 0),
            # T10: 按 case_type.config.kb_category 匹配已发布文章 + 反馈
            'knowledge': [],
            'timeline': timeline,
            'read_only': True,
        }
