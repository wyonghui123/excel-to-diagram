# -*- coding: utf-8 -*-
"""[MODULE] 级联导出 Mixin

[DESCRIPTION] P1-③ 第 20 批从 import_export_service.py 抽离，供 ImportExportService 继承。
承载 export_cascade：按对象及其层级/关联子对象生成多 sheet 级联工作簿（含操作模式列、父键回填）。
"""
import logging
import os
from datetime import datetime
from typing import Any, Dict, Optional

from openpyxl import Workbook
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from meta.core.models import registry
from meta.services.excel_design_system import ExcelDesignSystem
from meta.services.import_export.constants import (
    PARENT_FK_COMMENT,
    READONLY_SYSTEM_COMMENT,
    _make_header_comment,
)
from meta.services.import_export_types import ExportResult
from meta.core.coercion import now_str

logger = logging.getLogger('meta.services.import_export_service')


class ExportCascadeMixin:
    """级联导出。"""

    def export_cascade(self, object_type: str, filters: Optional[Dict[str, Any]] = None,
                       options: Optional[Dict[str, Any]] = None, sort_by: str = None,
                       sort_order: str = 'asc',
                       page: int = None, page_size: int = None,
                       menu_code: Optional[str] = None,
                       progress_callback: Optional[callable] = None) -> ExportResult:
        """
        级联导出：导出指定对象及其所有子级对象

        参考SAP SuccessFactors导入模板方案：
        1. 单元格级别保护：只读字段使用灰色背景+锁定
        2. 操作模式列：使用下拉列表数据验证
        3. 工作表保护：允许编辑可编辑单元格

        Args:
            object_type: 起始对象类型
            filters: 筛选条件
            options: 导出选项
                - include_hierarchy_path: 是否包含层级路径列
                - include_hierarchy_ids: 是否包含层级ID列
                - include_metadata_sheet: 是否包含元数据Sheet
                - include_readonly: 是否标记只读字段
                - include_operation_mode: 是否包含操作模式列
                - protect_sheet: 是否保护工作表
            sort_by: 排序字段
            sort_order: 排序方向 (asc/desc)
            page: 页码（分页导出时使用）
            page_size: 每页数量（分页导出时使用）
            menu_code: [NEW v3.20 2026-06-19] 触发菜单编码, arch-data 走"架构数据"前缀
            progress_callback: [FIX v1.2.55 2026-06-22] 进度回调函数, 接收 dict:
                {progress, current_type, current_type_name, total_types, current_index, message}
                异步导出端点 (export_import_api._run_export scope=cascade) 依赖此参数上报进度.

        Returns:
            ExportResult: 导出结果
        """
        from openpyxl.styles import PatternFill, Font, Alignment, Protection
        from openpyxl.worksheet.protection import SheetProtection

        options = options or {}
        include_readonly = options.get("include_readonly", True)
        include_operation_mode = options.get("include_operation_mode", True)
        protect_sheet = options.get("protect_sheet", False)

        ds = ExcelDesignSystem

        meta_obj = registry.get(object_type)
        if meta_obj is None:
            return ExportResult(success=False, errors=["Meta object not found: {0}".format(object_type)])
        
        if meta_obj.import_export and not meta_obj.import_export.cascade_export:
            return self.export_selected_types([object_type], filters, options, page=page, page_size=page_size)

        object_types = self._get_cascade_object_types(object_type)
        ordered_types = self._sort_by_hierarchy(object_types)
        
        wb = Workbook()
        ws_meta = wb.active
        ws_meta.title = "说明"

        meta_fill = PatternFill(start_color="F8F9FA", end_color="F8F9FA", fill_type="solid")
        section_font = Font(bold=True, size=11, color="1565C0")

        # [SSOT 2026-06-08] 自定义 header（cascade 模式：导出范围 + 起始对象 + 包含对象）
        ws_meta.cell(row=1, column=1, value="导出信息").font = Font(bold=True, size=14, color="1565C0")
        ws_meta.row_dimensions[1].height = 25
        ws_meta.cell(row=2, column=1, value="导出时间").font = ds.LABEL_FONT
        ws_meta.cell(row=2, column=2, value=now_str()).font = ds.VALUE_FONT
        ws_meta.cell(row=3, column=1, value="导出范围").font = ds.LABEL_FONT
        ws_meta.cell(row=3, column=2, value="级联导出").font = ds.VALUE_FONT
        ws_meta.cell(row=4, column=1, value="起始对象").font = ds.LABEL_FONT
        ws_meta.cell(row=4, column=2, value=meta_obj.name).font = ds.VALUE_FONT
        ws_meta.cell(row=5, column=1, value="包含对象").font = ds.LABEL_FONT
        exclude_object_types = {'version', 'product'}
        included_objects = [registry.get(ot).name for ot in ordered_types
                           if registry.get(ot) and ot not in exclude_object_types]
        ws_meta.cell(row=5, column=2, value=", ".join(included_objects)).font = ds.VALUE_FONT
        # [租户] 页眉租户行固定占用 row 6（操作说明从 row 7 开始）
        self._write_tenant_header_row(ws_meta, 6)

        # [SSOT 2026-06-08] 使用 _write_meta_sheet_operations（从 row 7 开始，cascade 模式）
        last_row = self._write_meta_sheet_operations(
            ws_meta, has_cud=True, all_readonly=False, start_row=7,
            is_cascade=True, has_child_sheets=False,
            objects=ordered_types,
        )
        self._finalize_meta_sheet(ws_meta, last_row)

        header_fill = PatternFill(start_color="4472C4", end_color="4472C4", fill_type="solid")
        header_font = Font(color="FFFFFF", bold=True)
        light_blue_fill = PatternFill(start_color="DDEBF7", end_color="DDEBF7", fill_type="solid")
        
        sheets_info = []
        total_rows = 0

        # [FIX v1.2.55 2026-06-22] 进度回调 — 参照 export_selected_types (L897-925)
        # 异步导出端点 (scope=cascade) 必须能上报开始/每 type/结束 三个节点,
        # 否则 _export_tasks[task_id]['progress'] 永远停在 0, 前端卡死.
        total_types = sum(1 for ot in ordered_types
                          if ot not in exclude_object_types)
        if progress_callback:
            progress_callback({
                'progress': 0,
                'current_type': '',
                'current_type_name': '',
                'total_types': total_types,
                'current_index': 0,
                'message': '开始级联导出，共 {0} 种对象类型'.format(total_types)
            })

        current_type_index = 0
        for ot in ordered_types:
            if ot in exclude_object_types:
                continue

            obj = registry.get(ot)
            if obj is None:
                continue
            current_type_index += 1

            # [FIX v1.2.55 2026-06-22] 进度回调 — 每个 type 开始时
            if progress_callback:
                type_name = obj.name or ot
                progress_callback({
                    'progress': int(((current_type_index - 1) / max(total_types, 1)) * 100),
                    'current_type': ot,
                    'current_type_name': type_name,
                    'total_types': total_types,
                    'current_index': current_type_index,
                    'message': '正在导出: {0} ({1}/{2})'.format(type_name, current_type_index, total_types)
                })
            if not obj.import_export.export_enabled:
                continue
            
            sheet_data = self._query_with_hierarchy(ot, filters, options, sort_by=sort_by, sort_order=sort_order, page=page, page_size=page_size)
            
            ws = wb.create_sheet(title=obj.name)
            
            # [NEW v1.2.3 2026-06-17] 模板导出按 'create' 模式处理 (模板就是用来填的)
            headers, editable_columns, readonly_columns, parent_key_columns, create_required_columns, header_comments, header_to_field, enum_value_maps, bo_display_fields, fk_display_code_columns = self._get_export_headers_with_editable(obj, options, mode='create')
            
            bo_display_maps = self._build_bo_display_maps(sheet_data, bo_display_fields)

            # [FIX 2026-09-04 组织导出] 自引用父级 FK 列 (export_as_code) 数据列直接写业务编码
            code_display_field_ids = {
                fid for fid, info in bo_display_fields.items() if info.get('export_as_code')
            }

            if include_operation_mode:
                headers.insert(0, "操作模式")
                header_comments.insert(0, "新增/更新/删除/跳过，留空默认为更新")
            
            for col_idx, header in enumerate(headers, 1):
                cell = ws.cell(row=1, column=col_idx, value=header)
                cell.fill = header_fill
                cell.font = header_font
                cell.alignment = Alignment(horizontal="center", vertical="center")
                cell.border = ds.THIN_BORDER
                if col_idx - 1 < len(header_comments) and header_comments[col_idx - 1]:
                    # [FIX v1.2.43c 2026-06-22] 使用 helper 自适应 Comment 尺寸
                    cell.comment = _make_header_comment(header_comments[col_idx - 1])

            if include_operation_mode:
                operation_dv = self._create_operation_mode_dv(ws, with_prompt=True, verbose_error=True)

            row_idx = 2
            for record in (sheet_data or []):
                col_idx = 1
                
                if include_operation_mode:
                    cell = ws.cell(row=row_idx, column=col_idx, value="update - 更新")
                    cell.fill = light_blue_fill
                    cell.border = ds.THIN_BORDER
                    cell.alignment = Alignment(horizontal="center")
                    if protect_sheet:
                        cell.protection = Protection(locked=False)
                    col_idx += 1
                
                for header in headers[1:] if include_operation_mode else headers:
                    field_id = header_to_field.get(header, header)
                    value = record.get(field_id) or record.get(header)
                    
                    if field_id in enum_value_maps and value is not None:
                        label = enum_value_maps[field_id].get(value, value)
                        value = f"{value} - {label}" if label != value else value
                    
                    if field_id in bo_display_maps and value is not None:
                        display_name = bo_display_maps[field_id].get(value)
                        if display_name:
                            # [FIX 2026-09-04 组织导出] 自引用父级 FK: 只写业务编码
                            if field_id in code_display_field_ids:
                                value = display_name
                            else:
                                value = f"{display_name} ({value})"
                    
                    cell = ws.cell(row=row_idx, column=col_idx, value=value)
                    cell.border = ds.THIN_BORDER
                    
                    original_col_idx = col_idx - 2 if include_operation_mode else col_idx - 1

                    # [NEW v1.1 2026-06-11] auto_or_manual_code 差异化底色
                    auto_cols = (getattr(self, '_auto_or_manual_code_columns', {}) or {}).get(meta_obj.name, [])
                    if original_col_idx in auto_cols:
                        self._apply_classification_fill(cell, 'auto_or_manual_code')
                        if protect_sheet:
                            cell.protection = Protection(locked=False)
                    elif original_col_idx in parent_key_columns:
                        self._apply_classification_fill(cell, 'parent_key')
                        if protect_sheet:
                            cell.protection = Protection(locked=False)
                    elif original_col_idx in fk_display_code_columns:
                        # [NEW 2026-06-16 BMRD] FK 编码显示字段
                        # [FIX 2026-06-24 v2] 修复保护 bug: 之前误写为 locked=True, 应为 locked=False
                        self._apply_classification_fill(cell, 'fk_display_code')
                        if protect_sheet:
                            cell.protection = Protection(locked=False)
                    elif original_col_idx in create_required_columns:
                        self._apply_classification_fill(cell, 'create_required')
                        if protect_sheet:
                            cell.protection = Protection(locked=False)
                    elif original_col_idx in readonly_columns:
                        self._apply_classification_fill(cell, 'readonly')
                        if protect_sheet:
                            cell.protection = Protection(locked=True)
                    else:
                        if protect_sheet:
                            cell.protection = Protection(locked=False)

                    col_idx += 1
                row_idx += 1

            # [perf-2026-11-07] 批量范围添加，替代逐行 operation_dv.add(cell)（O(N²)）
            if include_operation_mode and row_idx > 2:
                operation_dv.add(f"A2:A{row_idx - 1}")

            export_enum_validations = {}  # key: actual_col_idx (不含offset)，用于新增行
            export_enum_validations_by_col = {}  # key: col_idx (含offset)，用于数据行
            for col_idx, header in enumerate(headers[1:] if include_operation_mode else headers, 2 if include_operation_mode else 1):
                # [FIX v3.18] actual_col_idx 不含操作模式列偏移，与新增行循环保持一致
                actual_col_idx = col_idx - 1 - (1 if include_operation_mode else 0)
                field_id = header_to_field.get(header, header)

                if field_id in enum_value_maps:
                    enum_map = enum_value_maps[field_id]
                    display_values = [f"{k} - {v}" for k, v in enum_map.items()]
                    if display_values:
                        dv = DataValidation(
                            type="list",
                            formula1='"' + ','.join(display_values) + '"',
                            allow_blank=True
                        )
                        dv.error = f"请从下拉列表中选择有效的{header}"
                        dv.errorTitle = "无效输入"
                        dv.prompt = f"请选择{header} (Key - Label)"
                        dv.promptTitle = header
                        ws.add_data_validation(dv)
                        export_enum_validations[actual_col_idx] = dv
                        export_enum_validations_by_col[col_idx] = dv

            # [perf-2026-11-07] 批量范围添加: 逐行 dv.add(cell) 在 openpyxl 内是 O(N²)
            if row_idx > 2:
                for col_idx, dv in export_enum_validations_by_col.items():
                    col_letter = get_column_letter(col_idx)
                    dv.add(f"{col_letter}2:{col_letter}{row_idx - 1}")
            
            # [FIX] 默认有数据时不追加新增行；caller 显式传 empty_rows_for_new 时按传入值追加
            if "empty_rows_for_new" in options:
                empty_rows_count = options["empty_rows_for_new"]
            elif len(sheet_data) > 0:
                empty_rows_count = 0
            else:
                empty_rows_count = 5
            for empty_row in range(empty_rows_count):
                col_idx = 1
                
                if include_operation_mode:
                    cell = ws.cell(row=row_idx, column=col_idx, value="create - 新增")
                    # [REMOVED 2026-06-14 BMRD] CREATE_NEW_FILL 已删除
                    cell.fill = ds.READONLY_FILL  # 复用灰色
                    cell.border = ds.THIN_BORDER
                    cell.alignment = Alignment(horizontal="center")
                    if protect_sheet:
                        cell.protection = Protection(locked=False)
                    operation_dv.add(cell)
                    col_idx += 1
                
                for header in headers[1:] if include_operation_mode else headers:
                    cell = ws.cell(row=row_idx, column=col_idx, value="")
                    cell.border = ds.THIN_BORDER
                    
                    original_col_idx = col_idx - 2 if include_operation_mode else col_idx - 1

                    # [NEW v1.1 2026-06-11] auto_or_manual_code 差异化底色
                    auto_cols = (getattr(self, '_auto_or_manual_code_columns', {}) or {}).get(meta_obj.name, [])
                    if original_col_idx in auto_cols:
                        self._apply_classification_fill(cell, 'auto_or_manual_code')
                        if protect_sheet:
                            cell.protection = Protection(locked=False)
                    elif original_col_idx in parent_key_columns:
                        self._apply_classification_fill(cell, 'parent_key')
                        # [FIX 2026-06-24] 数据 cell comment 也使用 PARENT_FK_COMMENT
                        cell.comment = _make_header_comment(PARENT_FK_COMMENT, author="System")
                        if protect_sheet:
                            cell.protection = Protection(locked=False)
                    elif original_col_idx in fk_display_code_columns:
                        # [NEW 2026-06-16 BMRD] FK 编码显示字段
                        self._apply_classification_fill(cell, 'fk_display_code')
                        # [FIX 2026-06-24 v3] fk_display_code 数据 cell 用 READONLY_SYSTEM_COMMENT
                        # 与 parent_key 区分 (浅绿都是浅绿, 但语义不同)
                        cell.comment = _make_header_comment(READONLY_SYSTEM_COMMENT, author="System")
                        if protect_sheet:
                            cell.protection = Protection(locked=True)
                    elif original_col_idx in create_required_columns:
                        self._apply_classification_fill(cell, 'create_required')
                        if protect_sheet:
                            cell.protection = Protection(locked=False)
                    elif original_col_idx in readonly_columns:
                        self._apply_classification_fill(cell, 'readonly')
                        if protect_sheet:
                            cell.protection = Protection(locked=True)
                    else:
                        if protect_sheet:
                            cell.protection = Protection(locked=False)
                    
                    col_idx += 1
                row_idx += 1
            
            for col_idx in range(1, len(headers) + 1):
                max_length = 0
                column_letter = get_column_letter(col_idx)
                for row in range(1, min(row_idx, 100)):
                    cell = ws.cell(row=row, column=col_idx)
                    try:
                        if cell.value:
                            max_length = max(max_length, len(str(cell.value)))
                    except:
                        pass
                adjusted_width = min(max(max_length + 2, 10), 50)
                ws.column_dimensions[column_letter].width = adjusted_width
            
            if protect_sheet:
                ws.protection = SheetProtection(
                    sheet=True,
                    autoFilter=False,
                    deleteColumns=False,
                    deleteRows=False,
                    formatCells=True,
                    formatColumns=True,
                    formatRows=True,
                    insertColumns=False,
                    insertRows=True,
                    sort=True,
                    objects=False,
                    scenarios=False,
                    pivotTables=False
                )
            
            sheets_info.append({
                "name": obj.name,
                "object_type": ot,
                "row_count": len(sheet_data) if sheet_data else 0
            })
            total_rows += len(sheet_data) if sheet_data else 0

        # [FIX v1.2.55 2026-06-22] 进度回调 — 全部完成, 通知前端 100%
        # 参照 export_selected_types (L1129-1137)
        if progress_callback:
            progress_callback({
                'progress': 100,
                'current_type': '',
                'current_type_name': '',
                'total_types': total_types,
                'current_index': total_types,
                'message': '级联导出完成'
            })

        output_dir = os.path.join(os.getcwd(), "exports")
        os.makedirs(output_dir, exist_ok=True)

        # [CHG v3.20 2026-06-19] 级联导出文件名前缀:
        # - menu_code=arch-data 走"架构数据"
        # - 其他菜单走起始对象 objectname
        # - 不再附加 product/version 名 (说明 sheet 已写)
        # 例: "架构数据_20260619_143012.xlsx" / "域_20260619_143012.xlsx"
        cascade_prefix = self._resolve_cascade_prefix(object_type, menu_code)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        file_name = self._build_export_filename([cascade_prefix], timestamp)
        file_path = os.path.join(output_dir, file_name)

        wb.save(file_path)
        wb.close()

        return ExportResult(
            success=True,
            file_path=file_path,
            sheets=sheets_info,
            total_rows=total_rows,
            trace_id=self._get_current_trace_id(),
        )
