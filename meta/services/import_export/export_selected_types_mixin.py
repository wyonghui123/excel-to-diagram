# -*- coding: utf-8 -*-
"""[MODULE] 选中类型导出 Mixin

[DESCRIPTION] P1-③ 第 19 批从 import_export_service.py 抽离，供 ImportExportService 继承。
承载 export_selected_types：按前端选中的多个对象类型生成单个多 sheet 工作簿。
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
from meta.services.import_export_types import (
    ExportResult,
    _safe_cell_value,
    _has_cud_actions,
)
from meta.core.coercion import now_str

logger = logging.getLogger('meta.services.import_export_service')


class ExportSelectedTypesMixin:
    """选中类型多 sheet 导出。"""

    def export_selected_types(self, selected_types: List[str], filters: Optional[Dict[str, Any]] = None,
                              options: Optional[Dict[str, Any]] = None, sort_by: str = None, 
                              sort_order: str = 'asc',
                              progress_callback: Optional[callable] = None,
                              page: int = None, page_size: int = None) -> ExportResult:
        """
        导出选定的对象类型
        
        Args:
            selected_types: 选定的对象类型列表
            filters: 筛选条件
            options: 导出选项
            sort_by: 排序字段
            sort_order: 排序方向 (asc/desc)
            progress_callback: 进度回调函数，接收 dict:
                {progress, current_type, current_type_name, total_types, current_index, message}
            page: 页码（分页导出时使用）
            page_size: 每页数量（分页导出时使用）
        
        Returns:
            ExportResult: 导出结果
        """
        from openpyxl.styles import PatternFill, Font, Alignment, Protection
        from openpyxl.worksheet.protection import SheetProtection
        from meta.core.models import registry

        options = options or {}
        include_readonly = options.get("include_readonly", True)
        include_operation_mode = options.get("include_operation_mode", True)
        protect_sheet = options.get("protect_sheet", False)
        include_annotations = options.get("include_child_objects",
                                           options.get("include_annotations", True))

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

        wb = Workbook()
        ws_meta = wb.active
        ws_meta.title = "说明"

        ds = ExcelDesignSystem

        # [SSOT 2026-06-08] 标题（export_selected_types 用较小字号 11）
        ws_meta.cell(row=1, column=1, value="导出信息").font = Font(bold=True, size=11, color=ds.PRIMARY_COLOR)
        ws_meta.row_dimensions[1].height = 20

        product_code, version_code = self._get_product_version_codes(filters)
        product_name, version_name = self._get_product_version_info(filters)

        try:
            from flask import request as flask_request
            export_user = flask_request.headers.get('X-User-Name', '') if flask_request else ''
        except Exception:
            export_user = ''

        # [SSOT 2026-06-08] 自定义 header（包含 导出用户 + 导出范围 + 包含对象）
        # 替代了 _write_meta_sheet_header 的标准 3 行，加入 export_user 行
        ws_meta.cell(row=2, column=1, value="导出时间").font = ds.LABEL_FONT
        ws_meta.cell(row=2, column=2, value=now_str()).font = ds.VALUE_FONT
        ws_meta.cell(row=3, column=1, value="导出用户").font = ds.LABEL_FONT
        ws_meta.cell(row=3, column=2, value=export_user).font = ds.VALUE_FONT
        ws_meta.cell(row=4, column=1, value="导出范围").font = ds.LABEL_FONT
        ws_meta.cell(row=4, column=2, value="选定对象导出").font = ds.VALUE_FONT
        ws_meta.cell(row=5, column=1, value="包含对象").font = ds.LABEL_FONT
        included_names = [registry.get(ot).name for ot in ordered_types if registry.get(ot)]
        ws_meta.cell(row=5, column=2, value=", ".join(included_names)).font = ds.VALUE_FONT
        # [租户] 页眉租户行固定占用 row 6（上下文信息从 7 开始 / 无上下文时操作说明从 7 开始）
        self._write_tenant_header_row(ws_meta, 6)

        # 上下文信息（仅 selected_types 模式有）
        # [BUG-FIX 2026-07-03] 只有 filters 含 version_id 时才写"上下文信息" section
        #   之前是无条件写, 导致 single mode (无 version_id) 出现 5 行空字符串
        #   浪费 6 行 (含 section header), 让用户误以为导出包含上下文信息
        #   修复后: 单对象导出 (无 version_id) 跳过整个 section, 行布局紧凑
        has_version_ctx = bool(filters and self._normalize_scalar_id(filters.get('version_id')))
        if has_version_ctx:
            ws_meta.cell(row=7, column=1, value="上下文信息").font = ds.SECTION_FONT
            ws_meta.cell(row=7, column=1).fill = ds.SECTION_FILL
            ws_meta.cell(row=8, column=1, value="产品编码").font = ds.LABEL_FONT
            ws_meta.cell(row=8, column=2, value=product_code).font = ds.VALUE_FONT
            ws_meta.cell(row=9, column=1, value="产品名称").font = ds.LABEL_FONT
            ws_meta.cell(row=9, column=2, value=product_name).font = ds.VALUE_FONT
            ws_meta.cell(row=10, column=1, value="版本编码").font = ds.LABEL_FONT
            ws_meta.cell(row=10, column=2, value=version_code).font = ds.VALUE_FONT
            ws_meta.cell(row=11, column=1, value="版本名称").font = ds.LABEL_FONT
            ws_meta.cell(row=11, column=2, value=version_name).font = ds.VALUE_FONT
            ws_meta.cell(row=12, column=1, value="版本ID").font = ds.LABEL_FONT
            ws_meta.cell(row=12, column=2, value=str(filters.get('version_id', '')) if filters else '').font = ds.VALUE_FONT

        # 检查是否有任何对象支持 CUD 操作
        has_cud = any(_has_cud_actions(registry.get(ot)) for ot in ordered_types if registry.get(ot))

        # 检查是否所有对象都是只读的
        all_readonly = all(not _has_cud_actions(registry.get(ot)) for ot in ordered_types if registry.get(ot))

        # [SSOT 2026-06-08] 使用 _write_meta_sheet_operations
        # [BUG-FIX 2026-07-03] start_row 根据是否有 version_id 调整:
        #   - 有 version_id (写满 row 7-12): 从 row 14 开始
        #   - 无 version_id (跳过 上下文 section): 从 row 7 开始, 节省 6 行
        ops_start_row = 14 if has_version_ctx else 7
        last_row = self._write_meta_sheet_operations(
            ws_meta, has_cud=has_cud, all_readonly=all_readonly, start_row=ops_start_row,
            is_cascade=False, has_child_sheets=True,
            objects=selected_types,
        )
        self._finalize_meta_sheet(ws_meta, last_row)

        header_fill = PatternFill(start_color="4472C4", end_color="4472C4", fill_type="solid")
        header_font = Font(color="FFFFFF", bold=True)
        
        sheets_info = []
        total_rows = 0
        
        total_types = len(ordered_types)
        if progress_callback:
            progress_callback({
                'progress': 0,
                'current_type': '',
                'current_type_name': '',
                'total_types': total_types,
                'current_index': 0,
                'message': '开始导出，共 {0} 种对象类型'.format(total_types)
            })

        # [FIX 2026-07-02] 收集每个 type 的实际记录 id 集合, 供 annotation 子对象查询
        #   按 target_id 过滤, 避免导出选中范围外的备注 (原 bug: 只过滤 target_type)
        parent_record_ids_by_type = {}

        # [FIX 2026-07-02] 补全层级 filter: 从 service_module_id 反推 sub_domain_id,
        #   从 sub_domain_id 反推 domain_id.
        #   原bug: 用户选了 PUM(属MM子领域) 和 SP(子领域), filter 中 sub_domain_id=[SP]
        #   不含MM, 导致查 BO 时 sub_domain_id IN (SP) 排除了 PUM(MM) 下的 BO.
        #   补全后 sub_domain_id=[SP,MM], 确保层级链完整.
        filters = self._enrich_export_filters(filters)

        for i, ot in enumerate(ordered_types):
            obj = registry.get(ot)
            if obj is None:
                continue
            
            if not obj.import_export.export_enabled:
                continue
            
            type_name = obj.name or ot
            current_index = i + 1
            if progress_callback:
                progress_callback({
                    'progress': int((i / total_types) * 100),
                    'current_type': ot,
                    'current_type_name': type_name,
                    'total_types': total_types,
                    'current_index': current_index,
                    'message': '正在导出: {0} ({1}/{2})'.format(type_name, current_index, total_types)
                })

            sheet_data = self._query_with_hierarchy(ot, filters, options, sort_by=sort_by, sort_order=sort_order, page=page, page_size=page_size)

            # [FIX 2026-07-02] 收集实际记录 id, 供 annotation 按 target_id 过滤
            if sheet_data:
                parent_record_ids_by_type[ot] = {r.get('id') for r in sheet_data if r.get('id') is not None}

            ws = wb.create_sheet(title=obj.name)
            
            # [NEW v1.2.3 2026-06-17] 选中对象导出按 'create' 模式处理 (模板可填父对象)
            headers, editable_columns, readonly_columns, parent_key_columns, create_required_columns, header_comments, header_to_field, enum_value_maps, bo_display_fields, fk_display_code_columns = self._get_export_headers_with_editable(obj, options, mode='create')

            bo_display_maps = self._build_bo_display_maps(sheet_data, bo_display_fields)

            # [FIX 2026-09-04 组织导出] 自引用父级 FK 列 (export_as_code) 数据列直接写业务编码
            code_display_field_ids = {
                fid for fid, info in bo_display_fields.items() if info.get('export_as_code')
            }

            # 根据 include_operation_mode 选项决定是否包含操作模式列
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
                op_mode_validation = self._create_operation_mode_dv(ws)

            col_offset = 1 if include_operation_mode else 0

            sheet_row_count = len(sheet_data)
            progress_interval = max(100, sheet_row_count // 10) if sheet_row_count > 0 else 100

            for row_idx, record in enumerate(sheet_data, 2):
                if sheet_row_count > 500 and (row_idx - 2) % progress_interval == 0:
                    progress = (row_idx - 2) * 100 // sheet_row_count
                    print(f"[Export] 正在导出 {obj.name}，进度 {progress}% ({row_idx - 2}/{sheet_row_count})")

                if include_operation_mode:
                    op_cell = ws.cell(row=row_idx, column=1, value="update - 更新")
                    # [FIX 2026-06-24] 操作模式列改为无填充 (白色)
                    # 理由: 操作模式是元数据列, 不是数据字段, 不应该跟 readonly 字段混色
                    # 配合 "update - 更新" 文字已足够表达"待更新"语义
                    if protect_sheet:
                        op_cell.protection = Protection(locked=False)

                for col_idx, header in enumerate(headers[col_offset:], 1 + col_offset):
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

                    cell = ws.cell(row=row_idx, column=col_idx, value=_safe_cell_value(value))
                    self._set_cell_border(cell, ds.THIN_BORDER)

                    actual_col_idx = col_idx - 1 - col_offset
                    # [NEW v1.1 2026-06-11] auto_or_manual_code 差异化底色
                    auto_cols = (getattr(self, '_auto_or_manual_code_columns', {}) or {}).get(obj.name, [])
                    if actual_col_idx in auto_cols:
                        self._apply_classification_fill(cell, 'auto_or_manual_code')
                        if protect_sheet:
                            cell.protection = Protection(locked=False)
                    elif actual_col_idx in parent_key_columns:
                        self._apply_classification_fill(cell, 'parent_key')
                        if protect_sheet:
                            cell.protection = Protection(locked=False)
                    elif actual_col_idx in fk_display_code_columns:
                        # [NEW 2026-06-16 BMRD] FK 编码显示字段 - 浅绿色, 不锁
                        # [FIX 2026-06-24 v2] 修复保护 bug: 之前误写为 locked=True, 应为 locked=False
                        # 理由: 父对象编码列虽然语义上"创建必填, 更新不可变更",
                        # 但 Excel 保护机制下用户应该能点击编辑 (导入时由后端校验)
                        # parent_key_columns 那边也是 locked=False
                        self._apply_classification_fill(cell, 'fk_display_code')
                        if protect_sheet:
                            cell.protection = Protection(locked=False)
                    elif actual_col_idx in create_required_columns:
                        self._apply_classification_fill(cell, 'create_required')
                        if protect_sheet:
                            cell.protection = Protection(locked=False)
                    elif actual_col_idx in readonly_columns:
                        self._apply_classification_fill(cell, 'readonly')
                        if protect_sheet:
                            cell.protection = Protection(locked=True)
                    elif actual_col_idx in editable_columns:
                        if protect_sheet:
                            cell.protection = Protection(locked=False)

            # [perf-2026-11-12] 批量范围添加: 原在行循环内逐行 op_mode_validation.add(op_cell)，
            # openpyxl MultiCellRange.add 每次 __contains__ 线性扫描已登记范围 → O(N²)，
            # annotation 等大表导出实测 95s+（4 文件联合运行触发 600s STALL）。
            if include_operation_mode and sheet_row_count > 0:
                op_mode_validation.add(f"A2:A{sheet_row_count + 1}")

            print(f"[Export] {obj.name} 数据写入完成，共 {sheet_row_count} 行")
            
            export_enum_validations = {}  # key: actual_col_idx (不含offset)，用于新增行
            export_enum_validations_by_col = {}  # key: col_idx (含offset)，用于数据行
            for col_idx, header in enumerate(headers[col_offset:] if include_operation_mode else headers, 1 + col_offset if include_operation_mode else 1):
                actual_col_idx = col_idx - 1 - col_offset if include_operation_mode else col_idx - 1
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
                        # [FIX v3.18] 双索引: actual_col_idx (用于新增行) + col_idx (用于数据行)
                        export_enum_validations[actual_col_idx] = dv
                        export_enum_validations_by_col[col_idx] = dv

            # [perf-2026-11-07] 批量范围添加: 原按行 dv.add(cell) 在 openpyxl 内
            # 逐条比较 sqref 是 O(N²)，cascade 导出数千行时整文件卡死（实测 >130s）
            if sheet_data:
                last_data_row = len(sheet_data) + 1
                for col_idx, dv in export_enum_validations_by_col.items():
                    col_letter = get_column_letter(col_idx)
                    dv.add(f"{col_letter}2:{col_letter}{last_data_row}")

            # [FIX] 默认有数据时不追加新增行；caller 显式传 empty_rows_for_new 时按传入值追加
            if "empty_rows_for_new" in options:
                empty_rows_count = options["empty_rows_for_new"]
            elif len(sheet_data) > 0:
                empty_rows_count = 0
            else:
                empty_rows_count = 5
            next_row_idx = len(sheet_data) + 2
            for empty_row in range(empty_rows_count):
                col_idx = 1

                if include_operation_mode:
                    cell = ws.cell(row=next_row_idx, column=col_idx, value="create - 新增")
                    # [REMOVED 2026-06-14 BMRD] CREATE_NEW_FILL 已删除
                    # [FIX 2026-06-24] 操作模式列改为无填充 (白色)
                    # 理由: 操作模式是元数据列, 不是数据字段, 不应该跟 readonly 字段混色
                    # 保留 border 以维持表格视觉一致性
                    cell.border = ds.THIN_BORDER
                    cell.alignment = Alignment(horizontal="center")
                    if protect_sheet:
                        cell.protection = Protection(locked=False)
                    if op_mode_validation:
                        op_mode_validation.add(cell)
                    col_idx += 1

                for header in headers[1:] if include_operation_mode else headers:
                    cell = ws.cell(row=next_row_idx, column=col_idx, value="")
                    cell.border = ds.THIN_BORDER

                    original_col_idx = col_idx - 2 if include_operation_mode else col_idx - 1
                    # [NEW v1.1 2026-06-11] auto_or_manual_code 差异化底色
                    # [FIX 2026-07-02] 历史bug修复: 此处之前引用未定义的 meta_obj (来自上一级循环),
                    #   导致 sheet_data 为空时 + empty_rows_count > 0 时抛出 NameError.
                    #   实际变量名是 obj (line 656: obj = registry.get(ot)).
                    auto_cols = (getattr(self, '_auto_or_manual_code_columns', {}) or {}).get(obj.name, [])
                    if original_col_idx in auto_cols:
                        self._apply_classification_fill(cell, 'auto_or_manual_code')
                    elif original_col_idx in parent_key_columns:
                        self._apply_classification_fill(cell, 'parent_key')
                    elif original_col_idx in fk_display_code_columns:
                        # [NEW 2026-06-16 BMRD] FK 编码显示字段 - 浅绿色
                        self._apply_classification_fill(cell, 'fk_display_code')
                    elif original_col_idx in create_required_columns:
                        self._apply_classification_fill(cell, 'create_required')
                    elif original_col_idx in readonly_columns:
                        self._apply_classification_fill(cell, 'readonly')

                    if original_col_idx in export_enum_validations:
                        export_enum_validations[original_col_idx].add(cell)
                    col_idx += 1
                next_row_idx += 1

            for col_idx, header in enumerate(headers, 1):
                column_letter = get_column_letter(col_idx)
                max_length = len(str(header))
                for row in range(2, len(sheet_data) + 2):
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
        
        if progress_callback:
            progress_callback({
                'progress': 100,
                'current_type': '',
                'current_type_name': '',
                'total_types': total_types,
                'current_index': total_types,
                'message': '导出完成'
            })
        
        # [任务B Bug2 修复 2026-06-29] 初始化 child_parent_map, 避免
        #   include_annotations=False 时 L1160 被跳过导致 L1161 NameError
        #   使后端导出崩溃, 前端弹窗重置无下载
        # [BUG-FIX 2026-07-03] 把 options 透传给 _collect_child_object_types,
        #   让 include_annotations 选项生效 (annotation 自动追加可关闭)
        child_parent_map = {}
        if include_annotations:
            child_parent_map = self._collect_child_object_types(ordered_types, options=options)
        if child_parent_map:
                # [H15.2 SAP风格] 过滤child_object_types，应用RBAC
                # 优先用 thread-local user (兼容线程池/无Flask上下文场景)
                from meta.services.query_service import _get_thread_user
                from meta.services.auth_middleware import get_current_user, is_admin
                user = _get_thread_user()
                if not user:
                    try:
                        user = get_current_user()
                    except RuntimeError:
                        # [FIX 2026-11-07] 无 Flask app/request context 时（纯服务层调用、CLI、单元测试）
                        # g 不可用会抛 RuntimeError；与 auth_middleware.is_admin 一致，视为未登录。
                        user = None
                if user and not is_admin(user):
                    from meta.services.permission_service import PermissionService
                    perm_service = PermissionService(self.data_source)
                    filtered_child_map = {}
                    for child_type, parent_list in child_parent_map.items():
                        if perm_service.check_permission_unified(
                            user['user_id'], child_type, 'export'
                        ):
                            filtered_child_map[child_type] = parent_list
                    child_parent_map = filtered_child_map

                if child_parent_map:
                    total_child_types = len(child_parent_map)
                    for idx, (child_type_name, parent_list) in enumerate(child_parent_map.items()):
                        # 跳过已在主导出中处理的类型，避免重复 sheet
                        if child_type_name in ordered_types:
                            continue
                        if progress_callback:
                            try:
                                child_reg_meta = registry.get(child_type_name)
                                child_display = child_reg_meta.name if child_reg_meta else child_type_name
                            except Exception:
                                child_display = child_type_name
                            progress_callback({
                                'progress': 95 + int((idx / total_child_types) * 5),
                                'current_type': child_type_name,
                                'current_type_name': child_display,
                                'total_types': total_child_types,
                                'current_index': idx + 1,
                                'message': '正在导出子对象: {0}'.format(child_display)
                            })

                        try:
                            child_data = self._query_child_object(child_type_name, parent_list, filters, parent_record_ids_by_type)
                            child_meta = registry.get(child_type_name)
                            if child_meta:
                                self._write_child_sheet(wb, child_type_name, child_meta, child_data or [], sheets_info, options)
                                total_rows += len(child_data) if child_data else 0
                        except Exception as e:
                            logger.warning(
                                f"[Export] 子对象 {child_type_name} 导出失败: {e}"
                            )

        output_dir = os.path.join(os.getcwd(), "exports")
        os.makedirs(output_dir, exist_ok=True)

        # [CHG v3.20 2026-06-19] 文件名改为 objectname 列表前缀, 不再附加 product/version 名
        object_names = self._resolve_object_names(ordered_types)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        file_name = self._build_export_filename(object_names, timestamp)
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
