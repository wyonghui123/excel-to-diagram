# -*- coding: utf-8 -*-
"""供应商待开票台账取数服务。

依据: docs/specs/spec-supplier-uninvoiced-ledger-2026-11-29.md §5

单一事实：
  · 余量算术只在视图 `v_supplier_uninvoiced_line`（F1–F3），本服务只读不重算；
  · 匹配模式只在 `VendorInvoiceMatchService._resolve_match_modes` 解析（F4）；
  · 桶语义只在 `classify_bucket()`（F6）——SQL 不做 CASE 分桶。

日期口径：`date_from/date_to` 过滤 `COALESCE(posting_date, promised_date)`
（B1 用计划日、B2 用收货日、B4 用消耗日；B3 两者皆空，见 §10 V-7/V-10）。
"""

from __future__ import annotations

from meta.services.vendor_invoice_match_service import (
    MODE_CONSIGNMENT_BASED,
    MODE_GR_BASED,
    MODE_PO_BASED,
    MODE_SHIPMENT_BASED,
    VendorInvoiceMatchService,
)

LEDGER_VIEW = 'v_supplier_uninvoiced_line'

BUCKET_UNINVOICED_RECEIPT = 'uninvoiced_receipt'
BUCKET_INVOICED_UNRECEIVED = 'invoiced_unreceived'
BUCKET_ORDERED_UNRECEIVED = 'ordered_unreceived'

BUCKETS = (
    BUCKET_UNINVOICED_RECEIPT,
    BUCKET_INVOICED_UNRECEIVED,
    BUCKET_ORDERED_UNRECEIVED,
)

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


class SupplierUninvoicedService:
    """只读台账取数（分页 + 三桶 + 激活标记 + 分组小计）。"""

    def __init__(self, data_source):
        self.ds = data_source

    # -------------------------------------------------------------- 列表
    def list(self, *, org_id, supplier_account_id=None, supplier_party_id=None,
             date_from=None, date_to=None, basis=None, bucket=None,
             item_id=None, min_open_qty=None, max_open_qty=None, keyword=None,
             page=1, page_size=50, include_inactive=False):
        """返回 {rows, total, totals, mode_summary}。

        `totals` 按 (basis, bucket, currency_code) 分组；不提供跨组合计
        （不同币种 / 不同计提口径不可加总）。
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
            supplier_key = _int_or_none(row.get('supplier_account_id'))
            mode = modes.get(supplier_key or NO_SUPPLIER_SENTINEL, MODE_PO_BASED)
            is_active = row.get('basis') == MODE_BASIS.get(mode, 'po')
            if not include_inactive and not is_active:
                continue
            item = dict(row)
            item['bucket'] = bucket_name
            item['supplier_match_mode'] = mode
            item['is_active_basis'] = is_active
            enriched.append(item)

        totals = _group_totals(enriched)
        start = (page - 1) * page_size
        return {
            'rows': enriched[start:start + page_size],
            'total': len(enriched),
            'totals': totals,
            'mode_summary': _mode_summary(modes),
        }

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