# -*- coding: utf-8 -*-
"""供应商寻源受限导入（spec §16.2 / §19.3）

只开放 `supplier_negotiation_line` 与 `supplier_negotiation_supplier`：
  - 仅草稿谈判可导入（`NEGOTIATION_NOT_DRAFT`）；
  - 表头走字段白名单，`status` / `award_status` / `awarded_qty` 一律丢弃；
  - `item_code` / `uom_code` / `supplier_code` 先解析为 id，失败整批不写；
  - 父键 `negotiation_id` 由端点注入，Excel 同名列不可覆盖。

[分层] 本模块只做解析 / 预校验 / 调用导入内核；不写裸 SQL，
表名与字段一律从 registry 元数据取。
"""
import os
import tempfile
from typing import Any, Dict, List, Optional

from openpyxl import load_workbook

from meta.core.models import registry
from meta.core.tenant_sql_guard import apply_tenant_scope
from meta.services.import_export_service import ImportExportService
from meta.services.supplier_negotiation_service import (
    SupplierSourcingError,
    _load as load_negotiation,
)

LINE_OBJECT = 'supplier_negotiation_line'
SUPPLIER_OBJECT = 'supplier_negotiation_supplier'

#: 可导入字段白名单（行 / 供应商）。
LINE_FIELDS = {
    'line_no', 'line_type', 'item_id', 'description', 'uom_id', 'qty',
    'need_date', 'lot_code', 'target_price', 'remarks',
}
SUPPLIER_FIELDS = {'supplier_party_id', 'vendor_account_id', 'remarks'}

CODE_FIELDS = {
    'item_code': ('item', 'item_id'),
    'uom_code': ('uom', 'uom_id'),
    'supplier_code': ('party', 'supplier_party_id'),
}

#: 中文表头 → 字段 id / 编码别名（模板手填时更常用中文）。
HEADER_ALIASES = {
    '行号': 'line_no',
    '行类型': 'line_type',
    '物料': 'item_id',
    '物料编码': 'item_code',
    '描述': 'description',
    '需求描述': 'description',
    '单位': 'uom_id',
    '单位编码': 'uom_code',
    '数量': 'qty',
    '需求数量': 'qty',
    '需求日期': 'need_date',
    '批次号': 'lot_code',
    '目标单价': 'target_price',
    '备注': 'remarks',
    '供应商': 'supplier_party_id',
    '供应商编码': 'supplier_code',
    '供应商档案': 'vendor_account_id',
}

#: 禁止导入的列（静默丢弃，绝不写入）。
FORBIDDEN_FIELDS = {
    'status', 'award_status', 'awarded_qty', 'award_reason', 'awarded_at',
    'negotiation_id', 'line_type_id', 'approval_status',
}
FORBIDDEN_HEADERS = {
    '状态', '行状态', '授标状态', '授标数量', '授标原因', '所属谈判',
}

_MAX_ROWS = 1000


def _resolve_code(ds, object_type: str, code: Any) -> Optional[int]:
    """按 code 解析业务对象 id；表名/字段从 registry 取，禁止硬编码。"""
    meta_obj = registry.get(object_type)
    if meta_obj is None or code is None:
        return None
    table = getattr(meta_obj, 'table_name', None)
    if not table:
        return None
    try:
        sql, params = apply_tenant_scope(
            'SELECT id FROM {0} WHERE code = ?'.format(table),
            [str(code).strip()], table, data_source=ds)
        rows = ds.query(sql, params)
    except Exception:  # noqa: BLE001 - 主数据表缺失按未命中处理
        return None
    return int(rows[0]['id']) if rows else None


def _cell_text(value: Any) -> str:
    if value is None:
        return ''
    return str(value).strip()


def _read_workbook(file_path: str):
    workbook = load_workbook(file_path, read_only=True, data_only=True)
    try:
        sheet = workbook.active
        rows = list(sheet.iter_rows(values_only=True))
    finally:
        workbook.close()
    if len(rows) < 2:
        return [], []
    headers = [_cell_text(value) for value in rows[0]]
    return headers, rows[1:]


def _map_headers(meta_obj, headers: List[str]) -> Dict[int, str]:
    """返回 {列下标: 解析后的字段 id 或编码别名}。"""
    mapped: Dict[int, str] = {}
    allowed = LINE_FIELDS if meta_obj.id == LINE_OBJECT else SUPPLIER_FIELDS
    for index, header in enumerate(headers):
        if not header or header == '操作模式':
            continue
        if header in FORBIDDEN_HEADERS:
            continue
        field_id = HEADER_ALIASES.get(header) or header
        if field_id in CODE_FIELDS or field_id in allowed:
            mapped[index] = field_id
        else:
            raise SupplierSourcingError(
                'FIELD_NOT_IMPORTABLE',
                '列「{0}」不可导入'.format(header), status_code=400)
    return mapped


def _build_records(ds, meta_obj, headers, raw_rows, negotiation_id):
    """预校验并组装记录；任一行失败 → 抛错整批不写。"""
    mapped = _map_headers(meta_obj, headers)
    if not mapped:
        raise SupplierSourcingError(
            'IMPORT_EMPTY', '未识别到可导入列', status_code=400)

    names = {field.id: field for field in meta_obj.fields}
    converter = ImportExportService(ds)
    records: List[Dict[str, Any]] = []
    errors: List[Dict[str, Any]] = []

    for offset, raw in enumerate(raw_rows[: _MAX_ROWS]):
        row_no = offset + 2
        if not raw or all(_cell_text(cell) == '' for cell in raw):
            continue
        record: Dict[str, Any] = {}
        codes: Dict[str, Any] = {}
        for index, field_id in mapped.items():
            value = raw[index] if index < len(raw) else None
            if field_id in CODE_FIELDS:
                codes[field_id] = value
                continue
            if value is None:
                continue
            meta_field = names.get(field_id)
            if meta_field is None:
                continue
            record[field_id] = converter._convert_value(value, meta_field)

        for code_field, (object_type, target_field) in CODE_FIELDS.items():
            if code_field not in codes:
                continue
            raw_code = codes[code_field]
            if raw_code is None or _cell_text(raw_code) == '':
                continue
            resolved = _resolve_code(ds, object_type, raw_code)
            if resolved is None:
                errors.append({
                    'row': row_no,
                    'code': 'CODE_NOT_FOUND',
                    'message': '{0}={1} 不存在'.format(code_field, raw_code),
                })
            else:
                record[target_field] = resolved

        record['negotiation_id'] = int(negotiation_id)
        # 行对象最小必填预校验（其余交给 BO 校验）
        if meta_obj.id == LINE_OBJECT:
            if record.get('line_no') in (None, ''):
                errors.append({'row': row_no, 'code': 'REQUIRED_FIELD',
                               'message': 'line_no 不能为空'})
            if record.get('qty') in (None, ''):
                errors.append({'row': row_no, 'code': 'REQUIRED_FIELD',
                               'message': 'qty 不能为空'})
        records.append({'row_no': row_no, 'data': record})

    if errors:
        raise SupplierSourcingError(
            'IMPORT_VALIDATION_FAILED', '导入校验未通过，整批未写入',
            status_code=422, extra={'errors': errors})
    return records


def import_children(ds, negotiation_id: int, object_type: str, file_path: str,
                    *, mode: str = 'preview',
                    conflict_strategy: str = 'upsert',
                    user_id=None) -> Dict[str, Any]:
    """受限导入主入口（preview 只校验，execute 写入）。"""
    if object_type not in (LINE_OBJECT, SUPPLIER_OBJECT):
        raise SupplierSourcingError(
            'IMPORT_DISABLED', '对象不支持导入: {0}'.format(object_type),
            status_code=400)
    if mode not in ('preview', 'execute'):
        raise SupplierSourcingError(
            'INVALID_MODE', 'mode 仅 preview/execute', status_code=400)
    if not file_path or not os.path.exists(file_path):
        raise SupplierSourcingError(
            'INVALID_PARAM', '导入文件不存在', status_code=400)
    if not str(file_path).lower().endswith('.xlsx'):
        raise SupplierSourcingError(
            'INVALID_PARAM', '仅支持 .xlsx 文件', status_code=400)

    negotiation = load_negotiation(ds, negotiation_id)
    if negotiation.get('status') != 'draft':
        raise SupplierSourcingError(
            'NEGOTIATION_NOT_DRAFT', '仅草稿谈判可导入', status_code=409)

    meta_obj = registry.get(object_type)
    if meta_obj is None:
        raise SupplierSourcingError(
            'IMPORT_DISABLED', '对象未注册', status_code=400)
    config = getattr(meta_obj, 'import_export', None) or {}
    import_enabled = (config.get('import_enabled')
                      if isinstance(config, dict)
                      else getattr(config, 'import_enabled', False))
    if not import_enabled:
        raise SupplierSourcingError(
            'IMPORT_DISABLED', '对象未开放导入: {0}'.format(object_type),
            status_code=400)

    headers, raw_rows = _read_workbook(file_path)
    if not headers:
        raise SupplierSourcingError(
            'IMPORT_EMPTY', '文件无有效数据行', status_code=400)
    if len(raw_rows) > _MAX_ROWS:
        raise SupplierSourcingError(
            'IMPORT_TOO_MANY_ROWS',
            '单次最多导入 {0} 行'.format(_MAX_ROWS), status_code=400)

    records = _build_records(ds, meta_obj, headers, raw_rows, negotiation_id)
    summary = {
        'mode': mode,
        'object_type': object_type,
        'negotiation_id': int(negotiation_id),
        'total': len(records),
        'success': 0,
        'failed': 0,
        'created': 0,
        'updated': 0,
        'errors': [],
        'rolled_back': False,
    }
    if mode == 'preview':
        summary['success'] = len(records)
        return summary

    service = ImportExportService(ds)
    result = service.import_rows(
        object_type, records, import_mode='upsert',
        context={'parent_fields': {'negotiation_id': int(negotiation_id)}})
    summary.update({
        'success': int(result.get('success') or 0),
        'failed': int(result.get('failed') or 0),
        'created': int(result.get('created') or 0),
        'updated': int(result.get('updated') or 0),
        'errors': result.get('errors') or [],
    })
    summary['rolled_back'] = summary['failed'] > 0
    return summary


def save_upload(file_storage) -> str:
    """把上传文件落到临时目录，返回路径；调用方负责 `cleanup_upload`。"""
    if file_storage is None or not getattr(file_storage, 'filename', ''):
        raise SupplierSourcingError(
            'INVALID_PARAM', '缺少上传文件', status_code=400)
    filename = file_storage.filename
    if not str(filename).lower().endswith('.xlsx'):
        raise SupplierSourcingError(
            'INVALID_PARAM', '仅支持 .xlsx 文件', status_code=400)
    suffix = os.path.splitext(filename)[1] or '.xlsx'
    handle, path = tempfile.mkstemp(prefix='sn_import_', suffix=suffix)
    os.close(handle)
    file_storage.save(path)
    return path


def cleanup_upload(path: Optional[str]) -> None:
    if path and os.path.exists(path):
        try:
            os.remove(path)
        except OSError:
            pass
