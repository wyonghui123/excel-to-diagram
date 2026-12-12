# -*- coding: utf-8 -*-
"""[MODULE] 导入模板导出 Mixin

[DESCRIPTION] P1-③ 第 18 批从 import_export_service.py 抽离，供 ImportExportService 继承。
承载 export_template：生成只含表头（可选枚举下拉/表头批注）的导入模板工作簿。
"""
import logging
import os
from datetime import datetime
from typing import Any, Dict, List, Optional

from openpyxl import Workbook
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from meta.services.excel_design_system import ExcelDesignSystem
from meta.services.import_export.constants import _make_header_comment
from meta.services.import_export_types import ExportResult, _has_cud_actions
from meta.core.coercion import now_str

logger = logging.getLogger('meta.services.import_export_service')


class ExportTemplateMixin:
    """导入模板导出。"""

    def export_template(self, selected_types: List[str], options: Optional[Dict[str, Any]] = None,
                        menu_code: Optional[str] = None) -> ExportResult:
        """
        生成导入模板（只包含表头，不包含数据）

        Args:
            selected_types: 选定的对象类型列表
            options: 导出选项
            menu_code: [NEW v3.20 2026-06-19] 触发菜单编码, arch-data → "架构数据" 前缀

        Returns:
            ExportResult: 导出结果
        """
        from meta.core.models import registry

        options = options or {}
        include_operation_mode = options.get("include_operation_mode", True)

        # [FR-008] 使用 HierarchyConfigLoader.sort_by_hierarchy 替代 get_type_order
        from meta.services.cascade_service import HierarchyConfigLoader
        all_types = [level.get('object') for level in HierarchyConfigLoader.get_levels('biz_hierarchy') if level.get('object')]
        type_order = HierarchyConfigLoader.sort_by_hierarchy(all_types)
        type_order = self._ensure_association_types_in_order(type_order)

        # 检查selected_types是否在registry中注册
        from meta.core.models import registry
        valid_types = [t for t in selected_types if registry.get(t)]

        # 如果selected_types不在type_order中，直接使用valid_types
        ordered_types = [t for t in type_order if t in valid_types]
        if not ordered_types:
            # 如果没有在type_order中，直接使用valid_types
            ordered_types = valid_types

        if not ordered_types:
            return ExportResult(success=False, errors=["No valid object types selected"])

        # 检查是否有任何对象支持 CUD 操作
        has_cud = any(_has_cud_actions(registry.get(ot)) for ot in ordered_types if registry.get(ot))
        
        # 检查是否所有对象都是只读的
        all_readonly = all(not _has_cud_actions(registry.get(ot)) for ot in ordered_types if registry.get(ot))
        
        wb = Workbook()
        ws_meta = wb.active
        ws_meta.title = "说明"

        ds = ExcelDesignSystem

        # [SSOT 2026-06-08] 使用 _write_meta_sheet_header / _write_meta_sheet_operations / _finalize_meta_sheet
        included_names = [registry.get(ot).name for ot in ordered_types if registry.get(ot)]
        self._write_meta_sheet_header(
            ws_meta,
            title="导入模板说明",
            time_str=now_str(),
            included_names=included_names,
        )
        # export_template 没有上下文信息，直接从 row 5 开始操作说明
        last_row = self._write_meta_sheet_operations(
            ws_meta, has_cud=has_cud, all_readonly=all_readonly, start_row=5,
            is_cascade=False, has_child_sheets=False,
            objects=ordered_types,
        )
        self._finalize_meta_sheet(ws_meta, last_row)

        header_fill = ds.HEADER_FILL
        header_font = ds.HEADER_FONT
        
        sheets_info = []
        
        for ot in ordered_types:
            obj = registry.get(ot)
            if obj is None:
                continue
            
            if not obj.import_export.export_enabled:
                continue
            
            ws = wb.create_sheet(title=obj.name)
            
            # [NEW v1.2.3 2026-06-17] 主导出按 'create' 模式处理 (模板可填父对象)
            headers, editable_columns, readonly_columns, parent_key_columns, create_required_columns, header_comments, header_to_field, enum_value_maps, bo_display_fields, fk_display_code_columns = self._get_export_headers_with_editable(obj, options, mode='create')
            
            bo_display_maps = {}
            
            obj_has_cud = _has_cud_actions(obj)
            
            if obj_has_cud:
                headers.insert(0, "操作模式")
                header_comments.insert(0, "create - 新增/update - 更新/delete - 删除，留空默认为update")
            
            for col_idx, header in enumerate(headers, 1):
                cell = ws.cell(row=1, column=col_idx, value=header)
                cell.fill = header_fill
                cell.font = header_font
                cell.alignment = ds.TEXT_CENTER
                cell.border = ds.THIN_BORDER
                if col_idx - 1 < len(header_comments) and header_comments[col_idx - 1]:
                    # [FIX v1.2.43c 2026-06-22] 使用 helper 自适应 Comment 尺寸
                    cell.comment = _make_header_comment(header_comments[col_idx - 1])

            if obj_has_cud:
                op_mode_validation = self._create_operation_mode_dv(ws)

            col_offset = 1 if include_operation_mode else 0
            enum_validations = {}
            for col_idx, header in enumerate(headers[col_offset:], 1 + col_offset):
                actual_col_idx = col_idx - 1 - col_offset
                field_id = header_to_field.get(header, header)
                
                if field_id in enum_value_maps:
                    enum_map = enum_value_maps[field_id]
                    display_values = [f"{k} - {v}" for k, v in enum_map.items()]
                    if display_values:
                        col_letter = get_column_letter(col_idx)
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
                        enum_validations[actual_col_idx] = (dv, display_values, list(enum_map.keys()))
            
            empty_rows_count = options.get("empty_rows_for_new", 5)
            for row_idx in range(2, 2 + empty_rows_count):
                if obj_has_cud:
                    op_cell = ws.cell(row=row_idx, column=1, value="create - 新增")
                    # [REMOVED 2026-06-14 BMRD] CREATE_NEW_FILL 已删除
                    # 替代: 保留"create - 新增"文字作为视觉提示
                    # [FIX 2026-06-24] 操作模式列改为无填充 (白色)
                    # 理由: 操作模式是元数据列, 不是数据字段, 不应该跟 readonly 字段混色
                    # 配合 "create - 新增" 文字已足够表达"待填"语义
                    # 保留 border 以维持表格视觉一致性
                    op_cell.border = ds.THIN_BORDER
                    op_cell.alignment = ds.TEXT_CENTER
                    op_mode_validation.add(op_cell)
                    col_offset = 1
                else:
                    col_offset = 0
                
                for col_idx, header in enumerate(headers[col_offset:], 1 + col_offset):
                    cell = ws.cell(row=row_idx, column=col_idx, value="")
                    cell.border = ds.THIN_BORDER
                    
                    actual_col_idx = col_idx - 1 - col_offset
                    if actual_col_idx in enum_validations:
                        dv, display_values, keys = enum_validations[actual_col_idx]
                        dv.add(cell)
                    
                    if actual_col_idx in parent_key_columns:
                        self._apply_classification_fill(cell, 'parent_key')
                    elif actual_col_idx in fk_display_code_columns:
                        # [NEW 2026-06-16 BMRD] FK 编码显示字段 - 浅绿色
                        self._apply_classification_fill(cell, 'fk_display_code')
                    elif actual_col_idx in create_required_columns:
                        self._apply_classification_fill(cell, 'create_required')
                    elif actual_col_idx in readonly_columns:
                        self._apply_classification_fill(cell, 'readonly')
                    # [NEW v1.1 2026-06-11] auto_or_manual_code 差异化底色
                    # [FIX 2026-06-16 BMRD] meta_obj 不存在, 用当前循环的 obj 替代 (L448 registry.get 返回)
                    auto_cols = (getattr(self, '_auto_or_manual_code_columns', {}) or {}).get(obj.name, [])
                    if actual_col_idx in auto_cols:
                        self._apply_classification_fill(cell, 'auto_or_manual_code')
            
            for col_idx, header in enumerate(headers, 1):
                column_letter = get_column_letter(col_idx)
                max_length = len(str(header))
                adjusted_width = min(max(max_length + 2, 10), 50)
                ws.column_dimensions[column_letter].width = adjusted_width
            
            sheets_info.append({
                "name": obj.name,
                "row_count": 0
            })
        
        # [CHG v3.20 2026-06-19] 文件名基于 objectname 而非 object_type，
        # menu_code=arch-data → "架构数据" 前缀（全局级联模板），
        # 其他 → 各 objectname 拼接 + "_template" 后缀。
        # 例: 架构数据_template_20260619_143012.xlsx
        # 例: 域_子域_template_20260619_143012.xlsx
        # [FIX v1.2.55 2026-06-22] 改用 self.GLOBAL_MENU_PREFIX_MAP (类级 SSOT, 替代模块级 MAP)
        if menu_code and menu_code in self.GLOBAL_MENU_PREFIX_MAP:
            prefix_parts = [self.GLOBAL_MENU_PREFIX_MAP[menu_code], "template"]
        else:
            object_names = self._resolve_object_names(ordered_types)
            prefix_parts = object_names + ["template"]
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        file_name = self._build_export_filename(prefix_parts, timestamp)
        export_dir = os.path.join(os.getcwd(), "exports")
        os.makedirs(export_dir, exist_ok=True)
        file_path = os.path.join(export_dir, file_name)
        
        wb.save(file_path)
        
        return ExportResult(
            success=True,
            file_path=file_path,
            sheets=sheets_info,
            total_rows=0,
            trace_id=self._get_current_trace_id(),
        )
