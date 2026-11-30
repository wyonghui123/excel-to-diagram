# -*- coding: utf-8 -*-
"""供应商待开票台账只读 API。

    GET /api/supplier_uninvoiced/list        台账列表（三桶 + 激活标记 + 分组小计）
    GET /api/supplier_uninvoiced/mode-drift  诊断：同一锚点两池都被消费

口径:
  · 余量算术只在视图 v_supplier_uninvoiced_line，本蓝图只做参数解析；
  · 桶语义在 SupplierUninvoicedService.classify_bucket（SQL 不分桶）；
  · 账龄分桶在 classify_aging（as_of 不参与 SQL 过滤）；
  · 只读：无写路由。
"""

import csv
import io
import logging
from datetime import datetime
from typing import List, Optional

from flask import Blueprint, Response, request

from meta.api._response_contract import error_response, ok
from meta.services.auth_middleware import require_permission
from meta.services.supplier_uninvoiced_service import (
    BUCKET_LABELS,
    ERR_AGING_EDGES_INVALID,
    MAX_PAGE_SIZE,
    SupplierUninvoicedError,
    SupplierUninvoicedService,
    _aging_labels,
)

logger = logging.getLogger(__name__)

supplier_uninvoiced_bp = Blueprint(
    'supplier_uninvoiced', __name__, url_prefix='/api/supplier_uninvoiced')

READ_PERMISSION = 'supplier_uninvoiced:read'

#: 导出 CSV「来源类型」列的中文标签（与基视图 source_object 字面量一一对应）
SOURCE_OBJECT_LABELS = {
    'purchase_order_schedule': '采购订单行',
    'receipt_line': '收货行',
    'shipment_line': '发货行',
    'consignment_settlement_line': '寄售结算行',
}
ERR_LEDGER_QUERY = 'ERR_LEDGER_QUERY'
# 导出上限：防止全表拉取打爆内存（超出部分需缩小筛选条件）
EXPORT_MAX_ROWS = 50000

_service: Optional[SupplierUninvoicedService] = None


def init_service(data_source=None) -> SupplierUninvoicedService:
    """测试传临时数据源；生产懒取 meta 库。"""
    global _service
    if data_source is not None:
        _service = SupplierUninvoicedService(data_source)
    elif _service is None:
        from meta.core.datasource import get_data_source
        from meta.core.db_path import get_meta_db_path
        data_source = get_data_source('sqlite', database=get_meta_db_path())
        _service = SupplierUninvoicedService(data_source)
    return _service


def _get_service() -> SupplierUninvoicedService:
    init_service()
    return _service


def _arg_int(name: str) -> Optional[int]:
    value = request.args.get(name)
    if value is None or str(value).strip() == '':
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        raise SupplierUninvoicedError(
            'SUPPLIER_UNINVOICED_PARAM_INVALID', '查询参数必须为整数',
            {'field': name, 'value': value})


def _arg_float(name: str) -> Optional[float]:
    value = request.args.get(name)
    if value is None or str(value).strip() == '':
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        raise SupplierUninvoicedError(
            'SUPPLIER_UNINVOICED_PARAM_INVALID', '查询参数必须为数值',
            {'field': name, 'value': value})


def _arg_list(name: str) -> Optional[List[str]]:
    raw = request.args.get(name)
    if raw is None or not str(raw).strip():
        return None
    return [part.strip() for part in str(raw).split(',') if part.strip()]


def _arg_bool(name: str) -> bool:
    return str(request.args.get(name, '')).strip().lower() in (
        '1', 'true', 'yes', 'y')


def _arg_edges() -> Optional[List[int]]:
    """`aging_edges` 只接受逗号分隔的正整数，格式错误直接 400。"""
    raw = request.args.get('aging_edges')
    if raw is None or not str(raw).strip():
        return None
    edges = []
    for part in str(raw).split(','):
        part = part.strip()
        if not part:
            continue
        if not part.isdigit():
            raise SupplierUninvoicedError(
                ERR_AGING_EDGES_INVALID, 'aging_edges 只能包含正整数',
                {'aging_edges': raw})
        edges.append(int(part))
    return edges


def _ledger_error(error: SupplierUninvoicedError):
    return error_response(error.message, code=error.code, status=400,
                          details=error.details or None)


def _list_kwargs(page: int, page_size: int) -> dict:
    """列表 / 导出共用筛选参数，保证两者口径一致。"""
    return dict(
        org_id=_arg_int('org_id'),
        supplier_account_id=_arg_int('supplier_account_id'),
        supplier_party_id=_arg_int('supplier_party_id'),
        date_from=request.args.get('date_from'),
        date_to=request.args.get('date_to'),
        basis=_arg_list('basis'),
        bucket=_arg_list('bucket'),
        item_id=_arg_int('item_id'),
        min_open_qty=_arg_float('min_open_qty'),
        max_open_qty=_arg_float('max_open_qty'),
        keyword=request.args.get('keyword'),
        as_of=request.args.get('as_of'),
        aging=_arg_list('aging'),
        aging_edges=_arg_edges(),
        page=page,
        page_size=page_size,
        include_inactive=_arg_bool('include_inactive'))


@supplier_uninvoiced_bp.route('/list', methods=['GET'])
@require_permission(READ_PERMISSION)
def supplier_uninvoiced_list():
    page = _arg_int('page') or 1
    page_size = _arg_int('page_size') or 50
    try:
        data = _get_service().list(**_list_kwargs(page, page_size))
    except SupplierUninvoicedError as error:
        return _ledger_error(error)
    except Exception as error:  # noqa: BLE001 - 只读查询失败不放大 500 细节
        logger.exception('[supplier-uninvoiced] 台账读取失败: args=%s',
                         dict(request.args))
        return error_response('待开票台账读取失败',
                              code=ERR_LEDGER_QUERY,
                              status=500, details=str(error))
    return ok({
        'items': data['rows'],
        'total': data['total'],
        'page': page,
        'page_size': page_size,
        'totals': data['totals'],
        'mode_summary': data['mode_summary'],
        'as_of': data['as_of'],
        'generated_at': data['generated_at'],
        'metrics': data['metrics'],
        'dicts': {
            'bucket': dict(BUCKET_LABELS),
            'aging': _aging_labels(data['aging_edges']),
        },
    })


@supplier_uninvoiced_bp.route('/export', methods=['GET'])
@require_permission(READ_PERMISSION)
def supplier_uninvoiced_export():
    """导出当前筛选条件下的全量台账行（CSV，UTF-8 BOM）。

    分页循环取数（每页 ``MAX_PAGE_SIZE``），与 ``/list`` 共用筛选参数，
    不引入第二套余量口径；Excel 直接双击可读。
    """
    try:
        items: List[dict] = []
        aging_edges = None
        page_no = 1
        while len(items) < EXPORT_MAX_ROWS:
            data = _get_service().list(**_list_kwargs(page_no, MAX_PAGE_SIZE))
            batch = data.get('rows') or []
            aging_edges = data.get('aging_edges') or aging_edges
            total = int(data.get('total') or 0)
            items.extend(batch)
            if not batch or len(items) >= total:
                break
            page_no += 1
    except SupplierUninvoicedError as error:
        return _ledger_error(error)
    except Exception as error:  # noqa: BLE001 - 只读导出失败不放大 500 细节
        logger.exception('[supplier-uninvoiced] 台账导出失败: args=%s',
                         dict(request.args))
        return error_response('待开票台账导出失败',
                              code=ERR_LEDGER_QUERY,
                              status=500, details=str(error))

    aging_map = _aging_labels(aging_edges)
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(['桶', '来源类型', '来源单据', '来源行ID', '口径', '会计日期',
                     '承诺日期', '账龄', '基础量', '已消耗', '未开票余量', '单价',
                     '未开票金额', '币种', '可计提', '激活', '供应商档案ID', '库存组织ID'])
    for row in items:
        writer.writerow([
            BUCKET_LABELS.get(row.get('bucket'), row.get('bucket') or ''),
            SOURCE_OBJECT_LABELS.get(row.get('source_object'),
                                     row.get('source_object') or ''),
            row.get('source_doc_no') or '',
            row.get('source_line_id') or '',
            row.get('basis') or '',
            row.get('posting_date') or '',
            row.get('promised_date') or '',
            aging_map.get(row.get('aging_bucket'), row.get('aging_bucket') or ''),
            row.get('base_qty'),
            row.get('consumed_qty'),
            row.get('open_qty'),
            row.get('valuation_price'),
            '' if row.get('open_amount') is None else row.get('open_amount'),
            row.get('currency_code') or '',
            '是' if int(row.get('accrual_eligible') or 0) == 1 else '否',
            '是' if row.get('is_active_basis') else '否',
            row.get('supplier_account_id') or '',
            row.get('org_id') or '',
        ])

    filename = 'supplier_uninvoiced_{0}.csv'.format(
        datetime.now().strftime('%Y%m%d'))
    return Response(
        '\ufeff' + buffer.getvalue(),
        mimetype='text/csv; charset=utf-8',
        headers={'Content-Disposition': 'attachment; filename="{0}"'.format(filename)})


@supplier_uninvoiced_bp.route('/mode-drift', methods=['GET'])
@require_permission(READ_PERMISSION)
def supplier_uninvoiced_mode_drift():
    try:
        data = _get_service().detect_mode_drift(
            org_id=_arg_int('org_id'),
            supplier_account_id=_arg_int('supplier_account_id'),
            supplier_party_id=_arg_int('supplier_party_id'))
    except SupplierUninvoicedError as error:
        return _ledger_error(error)
    except Exception as error:  # noqa: BLE001
        logger.exception('[supplier-uninvoiced] 模式漂移诊断失败: args=%s',
                         dict(request.args))
        return error_response('模式漂移诊断失败',
                              code=ERR_LEDGER_QUERY,
                              status=500, details=str(error))
    return ok(data)