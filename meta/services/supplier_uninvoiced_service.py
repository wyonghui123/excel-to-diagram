# -*- coding: utf-8 -*-
"""供应商待开票台账取数服务。

依据: docs/specs/spec-supplier-uninvoiced-ledger-2026-11-29.md §5

单一事实：
  · 余量算术只在视图 `v_supplier_uninvoiced_line`（F1–F3），本服务只读不重算；
  · 匹配模式只在 `VendorInvoiceMatchService._resolve_match_modes` 解析（F4）；
  · 桶语义只在 `classify_bucket()`（F6）——SQL 不做 CASE 分桶；
  · 账龄分桶只在 `classify_aging()`（F14）——SQL 不分桶，`as_of` 不参与 WHERE。

日期口径：`date_from/date_to` 过滤 `COALESCE(posting_date, promised_date)`
（B1 用计划日、B2 用收货日、B4 用消耗日；B3 两者皆空，见 §10 V-7/V-10）。
"""

from __future__ import annotations

from datetime import date, datetime

from meta.services.vendor_invoice_match_service import (
    MODE_CONSIGNMENT_BASED,
    MODE_GR_BASED,
    MODE_PO_BASED,
    MODE_SHIPMENT_BASED,
    VendorInvoiceMatchService,
)
from meta.core.coercion import now_iso

LEDGER_VIEW = 'v_supplier_uninvoiced_line'

BUCKET_UNINVOICED_RECEIPT = 'uninvoiced_receipt'
BUCKET_INVOICED_UNRECEIVED = 'invoiced_unreceived'
BUCKET_ORDERED_UNRECEIVED = 'ordered_unreceived'

BUCKETS = (
    BUCKET_UNINVOICED_RECEIPT,
    BUCKET_INVOICED_UNRECEIVED,
    BUCKET_ORDERED_UNRECEIVED,
)

#: 桶标签唯一 owner（响应 `dicts.bucket` 由本常量派生，前端不再本地维护）
BUCKET_LABELS = {
    BUCKET_UNINVOICED_RECEIPT: '已收货未开票（可计提）',
    BUCKET_ORDERED_UNRECEIVED: '已订购未开票（仅催票）',
    BUCKET_INVOICED_UNRECEIVED: '已开票未收货（负余量）',
}

#: 默认账龄分桶边界（天）；`aging_edges` 仅在诊断时覆盖，不改契约
AGING_EDGES = (30, 60, 90)
AGING_UNASSIGNED = 'UNASSIGNED'

#: 匹配模式 → 视图 basis（激活标记的唯一映射）
MODE_BASIS = {
    MODE_PO_BASED: 'po',
    MODE_GR_BASED: 'receipt',
    MODE_SHIPMENT_BASED: 'shipment',
    MODE_CONSIGNMENT_BASED: 'consignment',
}

#: 无供应商锚点（supplier_account_id 为空）时解析组织默认模式用的哨兵 id
NO_SUPPLIER_SENTINEL = 0

ZERO_EPS = 1e-6
MAX_PAGE_SIZE = 200

ERR_ORG_REQUIRED = 'SUPPLIER_UNINVOICED_ORG_REQUIRED'
ERR_SUPPLIER_REQUIRED = 'SUPPLIER_UNINVOICED_SUPPLIER_REQUIRED'
ERR_DATE_REQUIRED = 'SUPPLIER_UNINVOICED_DATE_REQUIRED'
ERR_DATE_INVALID = 'SUPPLIER_UNINVOICED_DATE_INVALID'
ERR_BUCKET_INVALID = 'SUPPLIER_UNINVOICED_BUCKET_INVALID'
ERR_VIEW_MISSING = 'SUPPLIER_UNINVOICED_VIEW_MISSING'
ERR_AS_OF_INVALID = 'SUPPLIER_UNINVOICED_AS_OF_INVALID'
ERR_AGING_INVALID = 'SUPPLIER_UNINVOICED_AGING_INVALID'
ERR_AGING_EDGES_INVALID = 'SUPPLIER_UNINVOICED_AGING_EDGES_INVALID'


class SupplierUninvoicedError(Exception):
    """台账取数业务错误（code 供前端/测试断言）。"""

    def __init__(self, code, message, details=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}


def classify_bucket(row):
    """三桶唯一 owner（F6）。

    `basis != 'po'` 且余量为正 → 可计提（已收货未开票）；
    余量为负 → 超开（冲减暂估）；
    `basis == 'po'` 且余量为正 → 仅催票（不计提）。
    余量为 0 返回 None（不可操作行，调用方应已用 SQL 过滤）。
    """
    open_qty = _to_float(row.get('open_qty'))
    if open_qty < -ZERO_EPS:
        return BUCKET_INVOICED_UNRECEIVED
    if open_qty > ZERO_EPS:
        if row.get('basis') == 'po':
            return BUCKET_ORDERED_UNRECEIVED
        return BUCKET_UNINVOICED_RECEIPT
    return None


def _to_float(value):
    if value is None or value == '':
        return 0.0
    return float(value)


def _is_date(value):
    if not value:
        return False
    text = str(value)
    if len(text) != 10:
        return False
    try:
        year, month, day = text.split('-')
        return (year.isdigit() and month.isdigit() and day.isdigit()
                and 1 <= int(month) <= 12 and 1 <= int(day) <= 31)
    except ValueError:
        return False


def classify_aging(row, as_of, edges=None):
    """账龄分桶唯一 owner（F14）。

    锚点 = `posting_date`（B2 收货日 / B4 消耗日），为空回落到
    `promised_date`（B1 计划日）；两者皆空 → `UNASSIGNED`。
    `as_of` 只用于计算天数，不参与 SQL 过滤。
    """
    edges = tuple(edges or AGING_EDGES)
    anchor = _parse_day(row.get('posting_date')) or _parse_day(
        row.get('promised_date'))
    if anchor is None:
        return AGING_UNASSIGNED
    basis_day = as_of if isinstance(as_of, date) else _parse_day(as_of)
    if basis_day is None:
        basis_day = date.today()
    days = max(0, (basis_day - anchor).days)
    return _aging_bucket_for(days, edges)


def _aging_bucket_for(days, edges):
    previous = 0
    for edge in edges:
        if days <= edge:
            return '%d-%d' % (previous, edge)
        previous = edge + 1
    return '%d+' % edges[-1]


def _aging_labels(edges=None):
    """账龄标签派生（唯一 owner）：随响应 `dicts.aging` 下发。"""
    edges = tuple(edges or AGING_EDGES)
    labels = {}
    previous = 0
    for edge in edges:
        code = '%d-%d' % (previous, edge)
        labels[code] = '%d-%d 天' % (previous, edge)
        previous = edge + 1
    last = edges[-1]
    labels['%d+' % last] = '%d 天以上' % last
    labels[AGING_UNASSIGNED] = '无日期'
    return labels


def _normalize_edges(edges):
    """校验并规范化 `aging_edges`：正整数、严格递增。"""
    if edges is None:
        return tuple(AGING_EDGES)
    values = list(edges)
    if not values:
        raise SupplierUninvoicedError(
            ERR_AGING_EDGES_INVALID, 'aging_edges 不能为空')
    try:
        values = [int(value) for value in values]
    except (TypeError, ValueError):
        raise SupplierUninvoicedError(
            ERR_AGING_EDGES_INVALID, 'aging_edges 只能包含正整数',
            {'aging_edges': edges})
    if any(value <= 0 for value in values) or \
            values != sorted(values) or len(set(values)) != len(values):
        raise SupplierUninvoicedError(
            ERR_AGING_EDGES_INVALID, 'aging_edges 必须为正整数且严格递增',
            {'aging_edges': edges})
    return tuple(values)


def _parse_day(value):
    if value is None or value == '':
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()[:10]
    try:
        return datetime.strptime(text, '%Y-%m-%d').date()
    except ValueError:
        return None


def _resolve_as_of(as_of, date_to):
    """`as_of` 默认等于 `date_to`；不允许早于 `date_to`（§13.3）。"""
    date_to_day = _parse_day(date_to)
    if as_of is None or as_of == '':
        return date_to_day
    day = _parse_day(as_of)
    if day is None:
        raise SupplierUninvoicedError(
            ERR_AS_OF_INVALID, 'as_of 格式非法（YYYY-MM-DD）', {'as_of': as_of})
    if day < date_to_day:
        raise SupplierUninvoicedError(
            ERR_AS_OF_INVALID, 'as_of 不能早于 date_to',
            {'as_of': as_of, 'date_to': date_to})
    return day


class SupplierUninvoicedService:
    """只读台账取数（分页 + 三桶 + 激活标记 + 分组小计）。"""

    def __init__(self, data_source):
        self.ds = data_source

    # -------------------------------------------------------------- 列表
    def list(self, *, org_id, supplier_account_id=None, supplier_party_id=None,
             date_from=None, date_to=None, basis=None, bucket=None,
             item_id=None, min_open_qty=None, max_open_qty=None, keyword=None,
             as_of=None, aging=None, aging_edges=None,
             page=1, page_size=50, include_inactive=False):
        """返回 {rows, total, totals, mode_summary, as_of, generated_at,
        aging_edges, metrics}。

        `totals` 按 (basis, bucket, currency_code) 分组；`metrics` 按
        (supplier_account_id, currency_code) 分组，均不提供跨币种合计。
        `as_of` 只影响账龄/KPI 基准，不参与 SQL 过滤。
        """
        org_id = _int_or_none(org_id)
        if org_id is None:
            raise SupplierUninvoicedError(ERR_ORG_REQUIRED, '缺少组织参数 org_id')

        account_id = _int_or_none(supplier_account_id)
        party_id = _int_or_none(supplier_party_id)
        if account_id is None and party_id is None:
            raise SupplierUninvoicedError(
                ERR_SUPPLIER_REQUIRED,
                '必须指定 supplier_account_id 或 supplier_party_id')
        if not _is_date(date_from) or not _is_date(date_to):
            if not date_from or not date_to:
                raise SupplierUninvoicedError(
                    ERR_DATE_REQUIRED, 'date_from / date_to 必填（YYYY-MM-DD）')
            raise SupplierUninvoicedError(
                ERR_DATE_INVALID, 'date_from / date_to 格式非法（YYYY-MM-DD）')
        if date_from > date_to:
            raise SupplierUninvoicedError(
                ERR_DATE_INVALID, 'date_from 不能晚于 date_to',
                {'date_from': date_from, 'date_to': date_to})

        bucket_filter = _as_list(bucket)
        for name in bucket_filter:
            if name not in BUCKETS:
                raise SupplierUninvoicedError(
                    ERR_BUCKET_INVALID, '未知桶: %s' % name, {'bucket': name})
        basis_filter = _as_list(basis)

        as_of_day = _resolve_as_of(as_of, date_to)
        edges = _normalize_edges(aging_edges)
        aging_labels = _aging_labels(edges)
        aging_filter = _as_list(aging)
        for name in aging_filter:
            if name not in aging_labels:
                raise SupplierUninvoicedError(
                    ERR_AGING_INVALID, '未知账龄桶: %s' % name, {'aging': name})

        page = max(1, _int_or_none(page) or 1)
        page_size = max(1, min(MAX_PAGE_SIZE, _int_or_none(page_size) or 50))

        where, params = self._build_where(
            org_id=org_id, account_id=account_id, party_id=party_id,
            date_from=date_from, date_to=date_to, basis_filter=basis_filter,
            item_id=item_id, min_open_qty=min_open_qty,
            max_open_qty=max_open_qty, keyword=keyword)
        rows = self._query_rows(where, params)

        modes = self._resolve_modes(rows)
        enriched = []
        for row in rows:
            bucket_name = classify_bucket(row)
            if bucket_name is None:
                continue
            if bucket_filter and bucket_name not in bucket_filter:
                continue
            aging_bucket = classify_aging(row, as_of_day, edges)
            if aging_filter and aging_bucket not in aging_filter:
                continue
            supplier_key = _int_or_none(row.get('supplier_account_id'))
            mode = modes.get(supplier_key or NO_SUPPLIER_SENTINEL, MODE_PO_BASED)
            is_active = row.get('basis') == MODE_BASIS.get(mode, 'po')
            if not include_inactive and not is_active:
                continue
            item = dict(row)
            item['bucket'] = bucket_name
            item['aging_bucket'] = aging_bucket
            item['supplier_match_mode'] = mode
            item['is_active_basis'] = is_active
            enriched.append(item)

        totals = _group_totals(enriched)
        start = (page - 1) * page_size
        return {
            'rows': enriched[start:start + page_size],
            'total': len(enriched),
            # M4-T1：metrics / totals 保留为服务端契约，不再由页面直接渲染。
            # 页面 KPI/合计已切到分析 BO（/stats/olap），但这两个字段仍是
            # `/list` 的向后兼容输出，并作为 M3-T3 OLAP 对账的 oracle（差值必须为 0）。
            'totals': totals,
            'mode_summary': _mode_summary(modes),
            'as_of': as_of_day.isoformat(),
            'generated_at': now_iso(),
            'aging_edges': list(edges),
            'metrics': self.metrics(enriched),
        }

    @staticmethod
    def metrics(rows):
        """台账 KPI 唯一 owner（F16）：入参为激活/桶过滤后、分页前的全量。

        按 (supplier_account_id, currency_code) 分组；金额不可加总币种，
        因此返回列表而非标量。`accrual_open_amount` 只统计
        `accrual_eligible == 1` 的行（F12），与 `bucket` 正交。
        """
        grouped = {}
        for row in rows:
            supplier_id = _int_or_none(row.get('supplier_account_id'))
            currency = row.get('currency_code')
            key = (supplier_id, currency)
            slot = grouped.setdefault(key, {
                'supplier_account_id': supplier_id,
                'currency_code': currency,
                'open_line_count': 0,
                'open_qty': 0.0,
                'open_amount': 0.0,
                'amount_missing_count': 0,
                'accrual_open_amount': 0.0,
                'draft_row_count': 0,
                'aged_90_plus_count': 0,
                'aged_90_plus_amount': 0.0,
            })
            slot['open_line_count'] += 1
            slot['open_qty'] += _to_float(row.get('open_qty'))
            amount = row.get('open_amount')
            if amount is None:
                slot['amount_missing_count'] += 1
            else:
                slot['open_amount'] += _to_float(amount)
                if _int_or_none(row.get('accrual_eligible')) == 1:
                    slot['accrual_open_amount'] += _to_float(amount)
            if _to_float(row.get('draft_qty')) > ZERO_EPS:
                slot['draft_row_count'] += 1
            if str(row.get('aging_bucket') or '').endswith('+'):
                slot['aged_90_plus_count'] += 1
                if amount is not None:
                    slot['aged_90_plus_amount'] += _to_float(amount)

        result = sorted(
            grouped.values(),
            key=lambda item: (item['supplier_account_id'] or 0,
                              item['currency_code'] or ''))
        for item in result:
            for field in ('open_qty', 'open_amount', 'accrual_open_amount',
                          'aged_90_plus_amount'):
                item[field] = round(item[field], 6)
        return result

    # ---------------------------------------------------------- 模式漂移
    def detect_mode_drift(self, *, org_id, supplier_account_id=None,
                          supplier_party_id=None):
        """诊断：同一锚点在 billing 与 ap_match 两个池都被消费。

        正常数据只应命中一个池；两池同时有量说明该供应商的匹配模式被改过
        （历史数据混用）。仅用于排查，不参与业务口径。
        """
        org_id = _int_or_none(org_id)
        if org_id is None:
            raise SupplierUninvoicedError(ERR_ORG_REQUIRED, '缺少组织参数 org_id')
        where = ['l.tenant_id = ?']
        params = [org_id]
        account_id = _int_or_none(supplier_account_id)
        party_id = _int_or_none(supplier_party_id)
        if account_id is not None:
            where.append('l.supplier_account_id = ?')
            params.append(account_id)
        if party_id is not None:
            where.append('l.supplier_party_id = ?')
            params.append(party_id)
        sql = (
            "SELECT c.source_bo AS source_object, c.source_id AS source_line_id, "
            "       SUM(CASE WHEN c.pool = 'billing' THEN c.consumed_qty "
            "                ELSE 0 END) AS billing_qty, "
            "       SUM(CASE WHEN c.pool = 'ap_match' THEN c.consumed_qty "
            "                ELSE 0 END) AS ap_match_qty, "
            "       MAX(l.supplier_account_id) AS supplier_account_id, "
            "       MAX(l.source_doc_no) AS source_doc_no "
            "  FROM v_doc_flow_consumed_qty c "
            "  JOIN {0} l ON l.source_object = c.source_bo "
            "            AND CAST(l.source_line_id AS TEXT) = c.source_id "
            " WHERE c.pool IN ('billing', 'ap_match') AND " + ' AND '.join(where) +
            " GROUP BY c.source_bo, c.source_id "
            "HAVING SUM(CASE WHEN c.pool = 'billing' THEN c.consumed_qty "
            "                ELSE 0 END) > 0.000001 "
            "   AND SUM(CASE WHEN c.pool = 'ap_match' THEN c.consumed_qty "
            "                ELSE 0 END) > 0.000001 "
            " ORDER BY c.source_bo, c.source_id"
        ).format(LEDGER_VIEW)
        try:
            rows = self.ds.query(sql, tuple(params))
        except Exception as exc:  # noqa: BLE001
            raise SupplierUninvoicedError(
                ERR_VIEW_MISSING, '台账视图不可用: %s' % exc)
        return {'rows': rows}

    # -------------------------------------------------------------- 内部
    def _build_where(self, *, org_id, account_id, party_id, date_from,
                     date_to, basis_filter, item_id, min_open_qty,
                     max_open_qty, keyword):
        where = [
            'tenant_id = ?',
            'ABS(open_qty) > ?',
            'date(COALESCE(posting_date, promised_date)) >= date(?)',
            'date(COALESCE(posting_date, promised_date)) <= date(?)',
        ]
        params = [org_id, ZERO_EPS, date_from, date_to]
        if account_id is not None:
            where.append('supplier_account_id = ?')
            params.append(account_id)
        if party_id is not None:
            where.append('supplier_party_id = ?')
            params.append(party_id)
        if basis_filter:
            where.append('basis IN (%s)' % ','.join('?' * len(basis_filter)))
            params.extend(basis_filter)
        item = _int_or_none(item_id)
        if item is not None:
            where.append('item_id = ?')
            params.append(item)
        low = _float_or_none(min_open_qty)
        if low is not None:
            where.append('open_qty >= ?')
            params.append(low)
        high = _float_or_none(max_open_qty)
        if high is not None:
            where.append('open_qty <= ?')
            params.append(high)
        if keyword:
            where.append('(source_doc_no LIKE ? OR source_object LIKE ?)')
            like = '%{0}%'.format(keyword)
            params.extend([like, like])
        return ' AND '.join(where), params

    def _query_rows(self, where, params):
        sql = ('SELECT * FROM {0} WHERE ' + where +
               ' ORDER BY basis, source_doc_no, source_line_id').format(
                   LEDGER_VIEW)
        try:
            return self.ds.query(sql, tuple(params))
        except Exception as exc:  # noqa: BLE001
            raise SupplierUninvoicedError(
                ERR_VIEW_MISSING,
                '台账视图不可用（迁移 v405 未执行？）: %s' % exc)

    def _resolve_modes(self, rows):
        """批量解析匹配模式（F4：唯一入口在匹配服务）。"""
        ids = []
        for row in rows:
            supplier_id = _int_or_none(row.get('supplier_account_id'))
            ids.append(supplier_id or NO_SUPPLIER_SENTINEL)
        if not ids:
            return {}
        return VendorInvoiceMatchService(self.ds)._resolve_match_modes(ids)


def _group_totals(rows):
    grouped = {}
    for row in rows:
        key = (row['basis'], row['bucket'], row.get('currency_code'))
        slot = grouped.setdefault(key, {
            'basis': key[0],
            'bucket': key[1],
            'currency_code': key[2],
            'row_count': 0,
            'open_qty': 0.0,
            'open_amount': 0.0,
            'amount_missing_count': 0,
        })
        slot['row_count'] += 1
        slot['open_qty'] += _to_float(row.get('open_qty'))
        if row.get('open_amount') is None:
            slot['amount_missing_count'] += 1
        else:
            slot['open_amount'] += _to_float(row.get('open_amount'))
    return sorted(grouped.values(),
                  key=lambda item: (item['basis'], item['bucket'],
                                    item['currency_code'] or ''))


def _mode_summary(modes):
    return [
        {
            'supplier_account_id': supplier_id,
            'match_mode': mode,
            'active_basis': MODE_BASIS.get(mode, 'po'),
        }
        for supplier_id, mode in sorted(modes.items())
    ]


def _as_list(value):
    if value is None or value == '':
        return []
    if isinstance(value, (list, tuple, set)):
        return [str(item) for item in value if item not in (None, '')]
    return [part.strip() for part in str(value).split(',') if part.strip()]


def _int_or_none(value):
    if value is None or value == '':
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _float_or_none(value):
    if value is None or value == '':
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None