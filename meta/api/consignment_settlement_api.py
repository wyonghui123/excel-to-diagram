# -*- coding: utf-8 -*-
"""[P2-1 2026-11-21] 寄售结算「消耗建议」（advice）导出。

定位：
    结算单 issued 后即成为供应商可见的消耗建议；本接口把它导出为
    供应商可核对的 xlsx（表头 + 明细）。draft 拒绝导出，closed 允许补导。

边界：
    只读视图，不改状态、不产生凭证；导出内容取消耗行快照价，
    与 D4「消耗时点协议价」一致，不做追溯重算。
"""

from io import BytesIO

from flask import Blueprint, jsonify, send_file
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font

from meta.core.permission_gate import evaluate
from meta.services.auth_middleware import get_current_user, login_required
from meta.services.consignment_settlement_service import (
    ConsignmentSettlementError, ConsignmentSettlementService)

consignment_settlement_bp = Blueprint(
    'consignment_settlement', __name__,
    url_prefix='/api/v1/consignment-settlements')

XLSX_MIMETYPE = (
    'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

HEADER_FIELDS = (
    ('settlement_no', '结算单号'),
    ('period_start', '期间开始'),
    ('period_end', '期间结束'),
    ('status', '状态'),
    ('total_qty', '结算总数量'),
    ('total_amount', '结算总金额'),
)

LINE_COLUMNS = (
    ('line_no', '行号', 8),
    ('consumption_no', '消耗单号', 20),
    ('consumption_date', '消耗日期', 14),
    ('item_id', '物料 ID', 10),
    ('item_name', '物料名称', 24),
    ('lot_no', '批次', 14),
    ('qty', '数量', 12),
    ('uom_id', '单位 ID', 10),
    ('unit_price', '单价', 12),
    ('amount', '金额', 14),
    ('price_source', '价格来源', 14),
)


def _can_read() -> bool:
    return evaluate(
        get_current_user(), 'consignment_settlement', 'crud_read').allowed


def build_advice_workbook(data: dict) -> Workbook:
    """把 advice_data 渲染成单 sheet 工作簿（纯函数，便于单测）。"""
    header = data.get('header') or {}
    lines = data.get('lines') or []

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = '消耗建议'

    title = '供应商寄售消耗建议 - {0}'.format(header.get('settlement_no') or '')
    sheet.append([title])
    sheet.merge_cells(start_row=1, start_column=1,
                      end_row=1, end_column=len(LINE_COLUMNS))
    sheet['A1'].font = Font(bold=True, size=14)
    sheet['A1'].alignment = Alignment(horizontal='center')

    for field, label in HEADER_FIELDS:
        sheet.append([label, header.get(field)])
    sheet.append([])

    header_row = sheet.max_row + 1
    sheet.append([label for _, label, _ in LINE_COLUMNS])
    for cell in sheet[header_row]:
        cell.font = Font(bold=True)

    for line in lines:
        sheet.append([line.get(field) for field, _, _ in LINE_COLUMNS])

    for index, (_, _, width) in enumerate(LINE_COLUMNS, start=1):
        sheet.column_dimensions[sheet.cell(row=header_row, column=index)
                                .column_letter].width = width
    return workbook


def _error(message: str, rule: str, status: int = 400):
    return jsonify({'success': False, 'message': message,
                    'error_code': rule}), status


@consignment_settlement_bp.route(
    '/<int:settlement_id>/advice', methods=['GET'])
@login_required
def export_advice(settlement_id: int):
    """导出消耗建议 xlsx（仅 issued / closed）。"""
    if not _can_read():
        return _error('您没有查看寄售结算的权限', 'forbidden', 403)
    try:
        data = ConsignmentSettlementService().advice_data(settlement_id)
    except ConsignmentSettlementError as exc:
        return _error(str(exc), getattr(exc, 'rule', '') or 'CONSIGN_INVALID')

    buffer = BytesIO()
    build_advice_workbook(data).save(buffer)
    buffer.seek(0)
    filename = 'CSL-{0}-advice.xlsx'.format(
        data['header'].get('settlement_no') or settlement_id)
    return send_file(buffer, as_attachment=True, download_name=filename,
                     mimetype=XLSX_MIMETYPE)
