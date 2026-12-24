"""导出 Excel 渲染方法集合（从 import_export_service.py 拆出的纯结构迁移）。

本模块只承载 ImportExportService 中「导出 Excel 渲染」这一组方法，
方法体、docstring、缩进与注释均为原样搬移，运行时行为与原类内定义一致；
ImportExportService 通过继承获得这些方法。
"""

from typing import Any, Dict, List, Optional

from openpyxl.styles import Font
from openpyxl.styles.cell_style import StyleArray
from openpyxl.worksheet.datavalidation import DataValidation

from meta.services.excel_design_system import ExcelDesignSystem
from meta.services.import_export.constants import (
    PARENT_FK_COMMENT,
    READONLY_SYSTEM_COMMENT,
    _make_header_comment,
)
from meta.services.import_export_types import _has_cud_actions, _safe_cell_value

# [perf-2026-12-11] 逐格 fill/border 赋值加速
# openpyxl 的 `cell.fill = x` / `cell.border = x` 每次都会走 IndexedList.add()：
# 先对样式对象算 hash、再判重，才返回样式索引。导出 20 万格时该路径在 cProfile
# 里累计 50s+（serialisable.__hash__ 550 万次）。样式对象（ExcelDesignSystem 常量）
# 在同一 workbook 内的索引稳定，故按 workbook 缓存一次索引，之后直接写 StyleArray 槽位。
_FILL_SLOT = 1          # StyleArray.fillId
_BORDER_SLOT = 2        # StyleArray.borderId
_FILL_CACHE_ATTR = "_export_fill_ids"
_BORDER_CACHE_ATTR = "_export_border_ids"

# classification → 底色（SSOT，_apply_classification_fill 唯一查表入口）
_CLASSIFICATION_FILLS = {
    'parent_key': ExcelDesignSystem.BUSINESS_KEY_FILL,
    'fk_display_code': ExcelDesignSystem.BUSINESS_KEY_FILL,
    'auto_or_manual_code': ExcelDesignSystem.AUTO_GEN_OR_MANUAL_FILL,
    'create_required': ExcelDesignSystem.REQUIRED_FILL,
    'readonly': ExcelDesignSystem.READONLY_FILL,
}


def _style_index(cell, cache_attr: str, collection, style) -> int:
    """取 style 在 workbook 样式集合中的索引（每个 workbook × 样式对象只计算一次）。"""
    wb = cell.parent.parent
    cache = getattr(wb, cache_attr, None)
    if cache is None:
        cache = {}
        setattr(wb, cache_attr, cache)
    cached = cache.get(id(style))
    if cached is not None and cached[0] is style:
        return cached[1]
    index = collection.add(style)
    cache[id(style)] = (style, index)
    return index


def _write_style_slot(cell, slot: int, index: int) -> None:
    """直接写单元格 StyleArray 的槽位（等价于对应样式描述符的 setter）。"""
    style = cell._style
    if style is None:
        style = StyleArray()
        cell._style = style
    style[slot] = index


class SheetWriterMixin:

    def _classify_field(self, field, meta_obj=None) -> str:
        """对单个字段进行导出分类（与主导出保持一致）

        返回值：
        - 'parent_key'：父对象外键（多态 FK / 直接 FK），新增必填、编辑时只读
        - 'fk_display_code'：FK 编码显示字段（parent_key_display），自动带出，无需填写
        - 'create_required'：新增必填字段（业务关键字、必填字段等）
        - 'readonly'：始终只读字段
        - 'editable'：普通可编辑字段
        """
        if not field:
            return 'readonly'

        if getattr(field.semantics, 'parent_key', False):
            if not getattr(field.semantics, 'readonly_always', False):
                return 'parent_key'

        # [NEW 2026-06-16 BMRD] FK 编码显示字段 - 与 parent_key 视觉一致 (浅绿),
        # 但语义是"自动带出" (无需填写)
        if getattr(field.semantics, 'parent_key_display', False):
            return 'fk_display_code'

        if meta_obj.is_business_key_field(field) if meta_obj is not None \
                else getattr(field.semantics, 'business_key', False):
            return 'create_required'

        if (field.required or getattr(field.semantics, 'mandatory', False)) and \
                not self._is_field_editable(field, mode='create'):
            return 'readonly'

        if not self._is_field_editable(field, mode='edit'):
            return 'readonly'

        return 'editable'

    def _write_child_sheet(self, wb, child_type: str, child_meta, data: List[Dict],
                           sheets_info: List[Dict], options: Optional[Dict[str, Any]] = None) -> None:
        """通用子对象 Sheet 写入

        使用 child_meta 的 export_visible 语义动态构建表头和数据行。

        对于需要 round-trip（导出后修改再导入）的场景，子对象 Sheet 采用
        export_visible UNION import_visible 的联合规则，确保导出的 Excel 包含
        导入所需的关键字段（如 annotation 的 target_type）。

        当子对象支持 CUD 操作时，自动添加"操作模式"列、数据验证、
        单元格级别的只读/可编辑高亮、列注释，以及空行用于新增记录。
        此行为是通用的：任何定义了 crud 类型 action 的子对象
        （无论多态关联如 annotation，还是直接 FK 关联如 enum_value）
        都会自动获得 CUD 支持。

        字段控制逻辑（与主导出保持一致）：
        - 父对象外键（parent_key）：现有行用 BUSINESS_KEY_FILL（浅绿），
          新增行同样用 BUSINESS_KEY_FILL（表示必填但可切换）
        - 业务关键字（business_key）：现有行用 REQUIRED_FILL（浅黄），
          新增行同样用 REQUIRED_FILL（新增必填、编辑时只读）
        - 普通必填（required / mandatory）：现有行不加底色，新增行用 REQUIRED_FILL
        - 始终只读（immutable、readonly_always、virtual、ui.editable=false）：
          所有行用 READONLY_FILL（灰色）
        - 可编辑字段：不加底色

        Args:
            wb: openpyxl Workbook 对象
            child_type: 子对象类型 ID
            child_meta: 子对象的 MetaObject
            data: 子对象数据列表
            sheets_info: Sheet 信息列表（会被修改）
            options: 导出选项（支持 include_operation_mode, empty_rows_for_new）
        """
        from openpyxl.styles import PatternFill, Font, Alignment
        from openpyxl.comments import Comment
        from openpyxl.utils import get_column_letter

        options = options or {}
        sheet_name = child_meta.name or child_type

        has_cud = _has_cud_actions(child_meta)
        include_operation_mode = options.get("include_operation_mode", True) and has_cud

        header_fill = PatternFill(start_color="4472C4", end_color="4472C4", fill_type="solid")
        header_font = Font(color="FFFFFF", bold=True)
        ds = ExcelDesignSystem

        default_exclude_fields = self._build_default_exclude_fields(child_meta)

        # [FIX BUG-V024 2026-06-27] id 不进 candidates (但保留 cud 能力)
        # 原代码 cud_required_fields = {'id'} 让 id 在 export 中显示 (因为 is_export = is_cud_required)
        # 但用户要求 "没有 ID 列" - id 是系统内部字段, 不应该出现在面向用户的导出 sheet
        # cud 操作通过 行级 value 而非列 id 完成 (round-trip 通过业务键 product_code/name)
        # id 列仅在 import 时临时使用, 内部完成匹配后隐藏
        cud_required_fields = set() if has_cud else set()

        candidates = []
        seen_names = set()
        for f in child_meta.fields:
            # [REMOVED BUG-V023 2026-06-27] 删 is_business_key 早返回
            # 原代码让 product_code (virtual, export_visible=False, business_key=True) 提前入列
            # 造成: (1) 子对象 sheet 出现冗余的"产品编码"列 (parent_fk 已提供);
            #       (2) 顺序破坏: product_code 在 import_order=0 处插入, 推后其他字段
            # 还原 10:24 之前行为: virtual+无 ui 的字段被 continue, export_visible=false 被 continue
            if f.id in default_exclude_fields and f.id not in cud_required_fields:
                continue
            if f.storage.value == "virtual" and not hasattr(f, 'ui'):
                continue

            export_vis = getattr(f.semantics, 'export_visible', None)
            import_vis = getattr(f.semantics, 'import_visible', None)

            is_cud_required = f.id in cud_required_fields

            if not is_cud_required and export_vis is False and import_vis is False:
                continue

            is_export = export_vis is True or is_cud_required
            is_import = import_vis is True

            if is_export or is_import or (hasattr(f, 'ui') and hasattr(f.ui, 'visible') and f.ui.visible is True):
                candidates.append((f, is_export, is_import))

        candidates.sort(key=lambda x: (
            0 if (x[1] and x[2]) else 1,
            0 if (x[2] and not (x[0].storage.value == 'virtual' or getattr(x[0].semantics, 'virtual', False))) else 1,
            0 if x[1] else 1
        ))

        export_fields = []
        for f, is_export, is_import in candidates:
            if f.name and f.name in seen_names:
                continue
            if f.name:
                seen_names.add(f.name)
            export_fields.append(f)

        # [REWRITE 2026-06-16 BMRD] sort key 简化为 (business_key, import_order)
        # 详见 L1361-1372 注释
        # [FIX BUG-V024 2026-06-27] counting 列 (computed=True, storage=virtual) 排最后:
        # sort key 改为 (business_key, import_order, is_counting)
        # - business_key 字段最先
        # - 然后按 import_order
        # - counting 列 (computed=True, virtual) 排到最后
        # 这样 child_count 等统计列不会挤在中间, 让 sheet 更符合用户预期
        export_fields.sort(key=lambda f: (
            0 if child_meta.is_business_key_field(f) else 1,
            f.semantics.import_order if f.semantics.import_order is not None else 999,
            # [BUG-V024] counting 列排最后 (computed=True && storage=virtual)
            1 if (getattr(f, 'computed', False) and f.storage.value == 'virtual') else 0,
        ))

        # [REMOVED BUG-V024 2026-06-27] 移除 id 强制 insert(0)
        # 原代码逻辑: 如果 id 不在 export_fields 里, 强制插到第1位
        # 但 version.yaml 没有 export_visible=False 的 id 字段, id 默认 io=999 应排在最后
        # 用户的预期是: "counting 列都是最后, 没有 ID 列"
        # 原因: id 是系统内部字段, 不应该出现在面向用户的导出 sheet 中
        # cud 操作通过 行级 value 而非列 id 完成 (round-trip 通过业务键 product_code/name)
        # if has_cud:
        #     id_in_export = any(f.id == 'id' for f in export_fields)
        #     if not id_in_export:
        #         for f in child_meta.fields:
        #             if f.id == 'id':
        #                 export_fields.insert(0, f)
        #                 break

        ws = wb.create_sheet(title=sheet_name)
        col_offset = 0

        if include_operation_mode:
            col_offset = 1
            cell = ws.cell(row=1, column=1, value="操作模式")
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center")
            cell.border = ds.THIN_BORDER
            ws.column_dimensions['A'].width = 18
            cell.comment = _make_header_comment("新增/更新/删除/跳过，留空默认为更新")

            operation_dv = self._create_operation_mode_dv(ws, with_prompt=True, verbose_error=True)

        field_ids = [f.id for f in export_fields]
        field_classifications = {
            f.id: self._classify_field(f, child_meta) for f in export_fields
        }
        enum_validations = {}
        value_help_map = {}

        # [FIX 2026-06-08] 为子对象添加 parent FK 列（SSOT）
        # 使用 _build_parent_fk_columns + _query_parent_fk_value_maps，
        # 与 _get_export_headers_with_editable 保持完全一致的列定义
        # [NEW v1.2.3 2026-06-17] 子对象 sheet 也按 'create' 模式 (模板可填父对象)
        parent_fk_columns = self._build_parent_fk_columns(child_meta, mode='create')
        parent_fk_value_maps = self._query_parent_fk_value_maps(data, parent_fk_columns) if data else {}

        for col_idx, f in enumerate(export_fields):
            actual_col = col_idx + 1 + col_offset
            header_name = f.name
            cell = ws.cell(row=1, column=actual_col, value=header_name)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center")
            cell.border = ds.THIN_BORDER

            classification = field_classifications[f.id]
            is_editable_create = self._is_field_editable(f, mode='create')
            is_editable_edit = self._is_field_editable(f, mode='edit')

            comment_parts = []
            if f.description:
                comment_parts.append(f.description)
            # [FIX 2026-06-24] 父对象/FK 编码字段统一 comment (子 sheet)
            # 与 _get_export_headers_with_editable 保持完全一致
            if classification == 'parent_key':
                # [FIX 2026-06-24] 严格只显示 PARENT_FK_COMMENT, 不附加字段描述
                cell.comment = _make_header_comment(PARENT_FK_COMMENT)
                # 跳过默认的 "；".join(comment_parts) 逻辑
                comment_parts = None  # 标记已处理
            elif classification == 'fk_display_code':
                # [FIX 2026-06-24] FK 编码显示字段 (parent_key_display=true, 如 BO.domain_code/SM.domain_code)
                # 这是从父对象自动推导的虚拟字段, 语义是"系统填充只读", 不是"创建必填"
                # 与 parent_key 颜色一致 (浅绿) 但 comment 内容要明确区分
                cell.comment = _make_header_comment(READONLY_SYSTEM_COMMENT)
                comment_parts = None
            elif classification == 'create_required':
                if child_meta.is_business_key_field(f):
                    comment_parts.append("【业务关键字】新增必填，编辑时只读")
                else:
                    comment_parts.append("【必填】")
            if not is_editable_create and not (classification == 'parent_key' or classification == 'create_required' or classification == 'fk_display_code'):
                comment_parts.append("【只读】")
            if comment_parts:
                cell.comment = _make_header_comment("；".join(comment_parts))

            enum_dv_values = self._build_enum_dv_values(f)
            if enum_dv_values:
                dv = DataValidation(
                    type="list",
                    formula1=enum_dv_values,
                    allow_blank=True
                )
                dv.error = "请从下拉列表中选择有效值"
                dv.errorTitle = "无效输入"
                if classification == 'parent_key' or classification == 'create_required':
                    dv.error = "新增时该字段必填，且必须从下拉列表中选择"
                ws.add_data_validation(dv)
                enum_validations[actual_col] = dv
                value_help_map[f.id] = enum_dv_values

        # [FIX 2026-06-08] 添加 parent FK 列（编码 + 名称）的表头
        for pfk_idx, col_def in enumerate(parent_fk_columns):
            actual_col = len(export_fields) + 1 + pfk_idx + col_offset
            cell = ws.cell(row=1, column=actual_col, value=col_def['header_name'])
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center")
            cell.border = ds.THIN_BORDER
            # 与 _get_export_headers_with_editable 的 comment 保持一致
            if col_def['kind'] == '编码':
                if col_def['classification'] == 'parent_key':
                    cell.comment = _make_header_comment(PARENT_FK_COMMENT)
                else:
                    # [FIX 2026-06-24 v3] 非最近一级父对象编码: 系统填充只读
                    cell.comment = _make_header_comment(READONLY_SYSTEM_COMMENT)
            else:
                cell.comment = _make_header_comment("父对象名称，只读")

        # [perf-2026-07-02] 预计算 enum_map, 避免 28318 行 × N 字段重复调 get_field/value_help
        field_enum_maps = {}
        for f in export_fields:
            enum_map = None
            if f.enum_values:
                enum_map = {ev.get('value'): ev.get('label', ev.get('value'))
                            for ev in f.enum_values}
            if not enum_map:
                enum_map = self._get_enum_value_map_from_value_help(f)
            if enum_map:
                field_enum_maps[f.id] = enum_map

        # [perf-2026-07-02] 列宽追踪: 在数据写入时记录 max_length, 避免二次遍历 28318 行
        col_max_lengths = {}
        for col_idx, f in enumerate(export_fields):
            actual_col = col_idx + 1 + col_offset
            col_max_lengths[actual_col] = len(f.name or f.id)
        if include_operation_mode:
            col_max_lengths[1] = len("操作模式")
        for pfk_idx, col_def in enumerate(parent_fk_columns):
            actual_col = len(export_fields) + 1 + pfk_idx + col_offset
            col_max_lengths[actual_col] = len(col_def.get('header_name', ''))

        for row_idx, record in enumerate(data, 2):
            if include_operation_mode:
                cell = ws.cell(row=row_idx, column=1, value="update - 更新")
                # [FIX 2026-06-24] 操作模式列改为无填充 (白色)
                # 理由: 操作模式是元数据列, 不是数据字段, 不应该跟 readonly 字段混色
                # 保留 border 以维持表格视觉一致性
                self._set_cell_border(cell, ds.THIN_BORDER)
                cell.alignment = Alignment(horizontal="center")
                # [perf-2026-07-02] 延迟 DV.add 到批量范围添加

            for col_idx, field_id in enumerate(field_ids):
                actual_col = col_idx + 1 + col_offset
                value = record.get(field_id, "")

                # [perf-2026-07-02] 用预计算 enum_map 替代每行调 get_field/value_help
                # 原 28318 行 × 每字段 get_field() + _get_enum_value_map_from_value_help() = ~170k 次调用
                if field_id in field_enum_maps and value not in (None, ""):
                    enum_map = field_enum_maps[field_id]
                    if value in enum_map:
                        label = enum_map[value]
                        if label != value:
                            value = f"{value} - {label}"

                safe_val = _safe_cell_value(value)
                cell = ws.cell(row=row_idx, column=actual_col, value=safe_val)
                self._set_cell_border(cell, ds.THIN_BORDER)

                classification = field_classifications[field_id]
                self._apply_classification_fill(cell, classification)
                # [perf-2026-07-02] 延迟 DV.add 到批量范围添加

                # 追踪列宽
                if safe_val is not None:
                    val_len = len(str(safe_val))
                    if val_len > col_max_lengths.get(actual_col, 0):
                        col_max_lengths[actual_col] = val_len

            # [FIX 2026-06-08] 填充 parent FK 列（SSOT）
            for pfk_idx, col_def in enumerate(parent_fk_columns):
                actual_col = len(export_fields) + 1 + pfk_idx + col_offset
                parent_fk_field_id = col_def['parent_fk_field_id']
                parent_id = record.get(parent_fk_field_id)
                value_map = parent_fk_value_maps.get(pfk_idx, {})
                value = value_map.get(parent_id, "")
                safe_val = _safe_cell_value(value)
                cell = ws.cell(row=row_idx, column=actual_col, value=safe_val)
                self._set_cell_border(cell, ds.THIN_BORDER)
                # 与主导出保持一致：parent_key 用 BUSINESS_KEY_FILL（浅绿色），readonly 用 READONLY_FILL（灰色）
                if col_def['classification'] == 'parent_key':
                    self._set_cell_fill(cell, ds.BUSINESS_KEY_FILL)
                else:
                    self._set_cell_fill(cell, ds.READONLY_FILL)
                if safe_val is not None:
                    val_len = len(str(safe_val))
                    if val_len > col_max_lengths.get(actual_col, 0):
                        col_max_lengths[actual_col] = val_len

        # [FIX] 默认有数据时不追加新增行；caller 显式传 empty_rows_for_new 时按传入值追加
        if "empty_rows_for_new" in options:
            empty_rows_count = options["empty_rows_for_new"]
        elif include_operation_mode and not data:
            empty_rows_count = 5
        else:
            empty_rows_count = 0
        for empty_row in range(empty_rows_count):
                row_idx = len(data) + 2 + empty_row

                cell = ws.cell(row=row_idx, column=1, value="create - 新增")
                # [REMOVED 2026-06-14 BMRD] CREATE_NEW_FILL 已删除
                # [FIX 2026-06-24] 操作模式列改为无填充 (白色)
                # 理由: 操作模式是元数据列, 不是数据字段, 不应该跟 readonly 字段混色
                # 保留 border 以维持表格视觉一致性
                self._set_cell_border(cell, ds.THIN_BORDER)
                cell.alignment = Alignment(horizontal="center")

                for col_idx, field_id in enumerate(field_ids):
                    actual_col = col_idx + 1 + col_offset
                    cell = ws.cell(row=row_idx, column=actual_col, value="")
                    self._set_cell_border(cell, ds.THIN_BORDER)

                    classification = field_classifications[field_id]
                    self._apply_classification_fill(cell, classification)
                    if classification == 'parent_key':
                        # [FIX 2026-06-24] 子 sheet 数据 cell comment 也使用 PARENT_FK_COMMENT
                        cell.comment = _make_header_comment(PARENT_FK_COMMENT, author="System")

        # [perf-2026-07-02] 批量 DataValidation 范围添加
        # 原代码每行每字段调 dv.add(cell), 28318 行 × (2 enum 列 + 1 操作模式) = 84954 次 add,
        # openpyxl 内部 sqref 字符串拼接是 O(N²), 导出卡死数分钟.
        # 改为一次范围添加 "A2:A28319", O(1) 操作.
        last_data_row = 1 + len(data) + empty_rows_count
        if last_data_row >= 2:
            if include_operation_mode:
                op_col_letter = get_column_letter(1)
                operation_dv.add(f"{op_col_letter}2:{op_col_letter}{last_data_row}")
            for actual_col, dv in enum_validations.items():
                col_letter = get_column_letter(actual_col)
                dv.add(f"{col_letter}2:{col_letter}{last_data_row}")

        # [perf-2026-07-02] 用写入时追踪的 col_max_lengths 替代二次遍历
        # 原 9 列 × 28318 行 = 254,862 次 ws.cell().value 读取, 现在零次额外读取
        for col_idx, f in enumerate(export_fields):
            actual_col = col_idx + 1 + col_offset
            col_letter = get_column_letter(actual_col)
            max_length = col_max_lengths.get(actual_col, len(f.name or f.id))
            adjusted_width = min(max(max_length + 2, 8), 50)
            ws.column_dimensions[col_letter].width = adjusted_width
        for pfk_idx, col_def in enumerate(parent_fk_columns):
            actual_col = len(export_fields) + 1 + pfk_idx + col_offset
            col_letter = get_column_letter(actual_col)
            max_length = col_max_lengths.get(actual_col, len(col_def.get('header_name', '')))
            adjusted_width = min(max(max_length + 2, 8), 50)
            ws.column_dimensions[col_letter].width = adjusted_width

        sheets_info.append({
            "name": sheet_name,
            "object_type": child_type,
            "row_count": len(data) + (empty_rows_count if include_operation_mode else 0)
        })

    def _apply_classification_fill(self, cell, classification: str) -> None:
        """统一根据 classification 设置单元格底色（SSOT）

        7 处数据写入块原本各自 inline 同样的 if-elif 链设置底色：
        - 主导出（4 处）：用列索引 in (parent_key_columns / create_required_columns / readonly_columns)
        - _write_child_sheet（2 处）：用 _classify_field() 返回的 classification 字符串

        本 helper 统一底色规则：
        - 'parent_key' → BUSINESS_KEY_FILL（浅绿，父对象业务键）
        - 'auto_or_manual_code' → AUTO_GEN_OR_MANUAL_FILL（浅蓝，自动/可手动，v1.1 NEW）
        - 'create_required' → REQUIRED_FILL（浅黄，新增必填）
        - 'readonly' → READONLY_FILL（灰色，只读）
        - 'editable' 或其他 → 不动（保持默认）

        注意：Protection（locked/unlocked）和 comment 不在本 helper 范围内，
        仍由调用方根据 context 决定（不同出口对 protect_sheet 行为不一致）。
        """
        fill = _CLASSIFICATION_FILLS.get(classification)
        if fill is not None:
            self._set_cell_fill(cell, fill)

    def _set_cell_fill(self, cell, fill) -> None:
        """等价于 `cell.fill = fill`，但省去逐格的样式集合查表（导出热路径）。"""
        wb = cell.parent.parent
        _write_style_slot(cell, _FILL_SLOT,
                          _style_index(cell, _FILL_CACHE_ATTR, wb._fills, fill))

    def _set_cell_border(self, cell, border) -> None:
        """等价于 `cell.border = border`，但省去逐格的样式集合查表（导出热路径）。"""
        wb = cell.parent.parent
        _write_style_slot(cell, _BORDER_SLOT,
                          _style_index(cell, _BORDER_CACHE_ATTR, wb._borders, border))

    def _build_bo_display_maps(self, sheet_data: List[Dict[str, Any]],
                                bo_display_fields: Dict[str, Dict[str, str]]) -> Dict[str, Dict[Any, str]]:
        """统一批量构建 BO 显示名映射（SSOT）

        2 处原 inline 重复（export_selected_types L786, export_cascade L1148）：
        遍历 bo_display_fields，对每个 field_id 收集 record_ids 后
        调 BOEngine.get_record 查 target_bo 的 display_field。

        Args:
            sheet_data: 当前 sheet 的数据
            bo_display_fields: {field_id: {target_bo, display_field, value_field}}

        Returns:
            {field_id: {record_id: display_string}} 字典
        """
        bo_display_maps = {}
        if not bo_display_fields or not sheet_data:
            return bo_display_maps
        # [FR-010] 批量 SQL 查询替代逐条 BOEngine.get_record（N+1 → 1 次 SQL）
        from meta import get_meta_object
        for field_id, vh_info in bo_display_fields.items():
            record_ids = list(set(
                r.get(field_id) for r in sheet_data
                if r.get(field_id) is not None
            ))
            if not record_ids:
                continue
            try:
                target_meta = get_meta_object(vh_info['target_bo'])
                if not target_meta:
                    continue
                target_table = target_meta.table_name or vh_info['target_bo'] + 's'
                # [FIX 2026-09-04 组织导出] export_as_code 字段 (自引用父级 FK) 查业务编码列,
                # 其余仍查 display_field (显示名)。
                display_field = vh_info['display_field']
                if vh_info.get('export_as_code'):
                    display_field = vh_info.get('code_field') or vh_info['display_field']

                placeholders = ','.join(['?'] * len(record_ids))
                sql = f"SELECT id, {display_field} FROM {target_table} WHERE id IN ({placeholders})"
                cursor = self.data_source.execute(sql, list(record_ids))

                display_map = {}
                for row in cursor.fetchall():
                    display_map[row[0]] = str(row[1]) if row[1] else ''
                if display_map:
                    bo_display_maps[field_id] = display_map
            except Exception:
                # 整个 field 失败不影响其他 field
                continue
        return bo_display_maps

    def _write_meta_sheet_header(self, ws_meta, title: str, time_str: str,
                                  included_names: List[str]) -> None:
        """统一写入说明 sheet 头部（标题 + 时间 + 包含对象 + 租户）

        SSOT: 3 处 export 入口（export_template / export_selected_types /
        export_cascade）原本各自 inline 同样的 header 写入。
        """
        ws_meta.cell(row=1, column=1, value=title).font = Font(
            bold=True, size=14, color=ExcelDesignSystem.PRIMARY_COLOR
        )
        ws_meta.row_dimensions[1].height = 24
        ws_meta.cell(row=2, column=1, value="生成时间").font = ExcelDesignSystem.LABEL_FONT
        ws_meta.cell(row=2, column=2, value=time_str).font = ExcelDesignSystem.VALUE_FONT
        ws_meta.cell(row=3, column=1, value="包含对象").font = ExcelDesignSystem.LABEL_FONT
        ws_meta.cell(row=3, column=2, value=", ".join(included_names)).font = ExcelDesignSystem.VALUE_FONT
        self._write_tenant_header_row(ws_meta, 4)

    def _write_tenant_header_row(self, ws_meta, row: int) -> None:
        """导出页眉租户行（与打印模板 ``tenant.name`` / ``tenant.code`` 同口径）。"""
        from meta.core.tenant_context import tenant_summary

        summary = tenant_summary(data_source=getattr(self, 'data_source', None))
        name = str(summary.get('name') or '')
        code = str(summary.get('code') or '')
        value = '{0} ({1})'.format(name, code) if (name and code) else (name or code)
        ws_meta.cell(row=row, column=1, value="租户").font = ExcelDesignSystem.LABEL_FONT
        ws_meta.cell(row=row, column=2, value=value).font = ExcelDesignSystem.VALUE_FONT

    def _write_meta_sheet_operations(self, ws_meta, has_cud: bool,
                                     all_readonly: bool, start_row: int,
                                     is_cascade: bool = False,
                                     has_child_sheets: bool = False,
                                     objects=None) -> int:
        """统一写入操作说明 section（SSOT）

        3 种模式：
        - has_cud=True: 完整操作说明（操作模式、颜色示例、业务关键字、父对象编码、删除/新增/冲突/注意）
        - all_readonly=True: 只读说明（导出说明 + 使用说明）
        - 混合（部分对象支持 CUD）: 简短注意

        Args:
            ws_meta: openpyxl Worksheet
            has_cud: 是否有任何对象支持 CUD
            all_readonly: 是否所有对象都只读
            start_row: 起始行
            is_cascade: 是否级联导出（影响"注意事项"文案）
            has_child_sheets: 是否包含子对象 sheet（selected_types 模式）

        Returns:
            最后一个写入的 row 编号（用于 caller 决定 border 范围）
        """
        ds = ExcelDesignSystem
        if has_cud:
            row = start_row
            # [REWRITE 2026-06-16 BMRD] 操作说明 section 化, 整合所有操作相关内容
            ws_meta.cell(row=row, column=1, value="操作说明").font = ds.SECTION_FONT
            ws_meta.cell(row=row, column=1).fill = ds.SECTION_FILL
            row += 1

            # 操作模式
            ws_meta.cell(row=row, column=1, value="操作模式").font = ds.LABEL_FONT
            ws_meta.cell(row=row, column=2, value="create - 新增/update - 更新/delete - 删除，留空默认为 create").font = ds.VALUE_FONT
            row += 1

            # [MERGE 2026-06-16 BMRD] 之前分散在"业务说明"中的"删除操作"内容合并到这里
            # [FIX v1.2.43 2026-06-21] 恢复18号文案: "按业务编码或者ID找到"
            ws_meta.cell(row=row, column=1, value="更新删除").font = ds.LABEL_FONT
            ws_meta.cell(row=row, column=2, value="在操作模式列选择'删除' 或'更新'，系统按业务编码或者ID找到对应记录并删除，或更新").font = ds.VALUE_FONT
            row += 1

            # [MERGE 2026-06-16 BMRD] 之前"业务说明"中的"冲突处理策略"合并到这里
            # [FIX v1.2.42 2026-06-21] 冲突处理 → 更新模式，三选一说明
            # [FIX 2026-06-24] 对齐前端 ImportDialog.vue 的实际 UI (2026-06-24 UI 简化为 1 个开关)
            # 前端只有 2 种状态: "无则创建" (upsert, ON) / "无则跳过" (update_only, OFF)
            # 删掉"不更新"描述 (前端不支持 skip 模式)
            ws_meta.cell(row=row, column=1, value="更新模式").font = ds.LABEL_FONT
            ws_meta.cell(row=row, column=2, value="无则创建（默认）/无则跳过").font = ds.VALUE_FONT
            row += 1

            # 注意事项（cascade 模式特殊文案）
            # [FIX v1.2.43 2026-06-21] 恢复18号文案: 加回"请注意参考列上说明内容"
            if is_cascade:
                notice = "请勿修改灰色背景单元格的值，否则导入时会忽略这些字段。级联导出不含子对象Sheet\n请注意参考列上说明内容，比如自动编码规则，唯一性规则等"
            else:
                notice = "请勿修改灰色背景单元格的值，否则导入时会忽略这些字段\n请注意参考列上说明内容，比如自动编码规则，唯一性规则等"
            ws_meta.cell(row=row, column=1, value="注意事项").font = ds.LABEL_FONT
            ws_meta.cell(row=row, column=2, value=notice).font = ds.VALUE_FONT
            row += 1

            # [REWRITE 2026-06-16 BMRD] 单元格颜色 section 化 (独立 section, 蓝色填充)
            # 之前 "单元格颜色" 只是 LABEL_FONT 的描述行, 不像 "自动编码规则" 那样是独立 section
            ws_meta.cell(row=row, column=1, value="单元格颜色").font = ds.SECTION_FONT
            ws_meta.cell(row=row, column=1).fill = ds.SECTION_FILL
            ws_meta.cell(row=row, column=2, value="不同颜色背景表示不同的字段控制：").font = ds.VALUE_FONT
            row += 1

            # 颜色示例
            # [FIX v1.2.43 2026-06-21] 恢复18号文案: 浅绿色/浅蓝灰描述
            # 18号: 浅绿色="父对象编码或者FK对象编码字段，创建必填，更新不可变更"
            # 18号: 浅蓝灰="留空自动生成编码/可手动录入编码"
            # [FIX 2026-06-23] 与列头 comment 共用同一常量 PARENT_FK_COMMENT, 避免脱节
            # [FIX 2026-06-24 v3] 浅绿色对应两种语义, 在示例里都说明
            color_examples = [
                ("  灰色", ds.READONLY_FILL, "只读字段，不可编辑"),
                ("  浅绿色", ds.BUSINESS_KEY_FILL,
                 f"{PARENT_FK_COMMENT}\n注：仅父对象编码字段（如 服务模块编码）；冗余字段（如 领域编码）系统自动填充，只读"),
                ("  浅黄色", ds.REQUIRED_FILL, "业务关键字，新增必填，编辑时只读"),
                ("  浅蓝灰", ds.AUTO_GEN_OR_MANUAL_FILL, "留空自动生成编码/可手动录入编码"),
            ]
            for label, fill, desc in color_examples:
                ws_meta.cell(row=row, column=1, value=label).font = ds.LABEL_FONT
                ws_meta.cell(row=row, column=1).fill = fill
                ws_meta.cell(row=row, column=2, value=desc).font = ds.VALUE_FONT
                row += 1

            # [REMOVED 2026-06-16 BMRD] 删除"自动编码规则" section
            # 原因: 编码规则和示例已在 sheet 列头 hover 即可看到 (B1/G1 编码列 comment)
            # 在说明页中重复显示既冗余又容易脱节
            # [REMOVED 2026-06-16 BMRD] 删除"业务说明" section
            # 原因: 业务关键字/父对象编码的描述也已合并到列头 comment 中
            # 重复的"删除操作/新增操作/冲突处理"已合并到"操作说明"section
            # [REMOVED 2026-06-16 BMRD] 删除"子对象Sheet" 区块
            # 原因: 已在"操作说明"中通过"更新删除"行覆盖了子对象的操作方式

            return row - 1
        elif all_readonly:
            row = start_row
            ws_meta.cell(row=row, column=1, value="说明").font = ds.SECTION_FONT
            ws_meta.cell(row=row, column=1).fill = ds.SECTION_FILL
            row += 1
            ws_meta.cell(row=row, column=1, value="导出说明").font = ds.LABEL_FONT
            ws_meta.cell(row=row, column=2, value="当前导出的对象为只读数据，不支持导入修改。").font = ds.VALUE_FONT
            row += 1
            ws_meta.cell(row=row, column=1, value="使用说明").font = ds.LABEL_FONT
            ws_meta.cell(row=row, column=2, value="此模板仅用于查看和导出数据，如需修改请通过系统界面操作。").font = ds.VALUE_FONT
            row += 1
            return row - 1
        else:
            row = start_row
            ws_meta.cell(row=row, column=1, value="说明").font = ds.SECTION_FONT
            ws_meta.cell(row=row, column=1).fill = ds.SECTION_FILL
            row += 1
            ws_meta.cell(row=row, column=1, value="注意").font = ds.LABEL_FONT
            ws_meta.cell(row=row, column=2, value="部分对象不支持导入修改，仅支持导出。").font = ds.VALUE_FONT
            row += 1
            return row - 1

    def _finalize_meta_sheet(self, ws_meta, last_row: int) -> None:
        """统一收尾说明 sheet：边框 + 列宽"""
        ds = ExcelDesignSystem
        for row in range(1, last_row + 1):
            for col in range(1, 3):
                ws_meta.cell(row=row, column=col).border = ds.THIN_BORDER
        ws_meta.column_dimensions['A'].width = 18
        ws_meta.column_dimensions['B'].width = 60

    def _create_operation_mode_dv(self, ws, with_prompt: bool = False,
                                  verbose_error: bool = False) -> DataValidation:
        """统一创建"操作模式" DataValidation（SSOT）

        4 处 export 入口（export_template / export_selected_types /
        export_cascade / _write_child_sheet）原本各自 inline 同样的 DV 创建，
        漂移已开始（error 文案不一致、prompt 配置不一致）。本 helper 统一。

        Args:
            ws: openpyxl Worksheet
            with_prompt: 是否添加 prompt（鼠标悬停提示）
                - export_cascade / _write_child_sheet 用 True
                - export_template / export_selected_types 用 False
            verbose_error: error 文案是否详细（列出 create/update/delete 三个选项）
                - 默认 False（简略），与历史行为对齐

        Returns:
            DataValidation（同时已 add_data_validation 到 ws）
        """
        operation_dv = DataValidation(
            type="list",
            formula1='"create - 新增,update - 更新,delete - 删除"',
            allow_blank=True,
        )
        if verbose_error:
            operation_dv.error = "请从下拉列表中选择：create - 新增/update - 更新/delete - 删除"
        else:
            operation_dv.error = "请从下拉列表中选择操作模式"
        operation_dv.errorTitle = "无效输入"
        if with_prompt:
            operation_dv.prompt = "选择操作模式"
            operation_dv.promptTitle = "操作模式"
        ws.add_data_validation(operation_dv)
        return operation_dv

    def _build_enum_dv_values(self, field) -> Optional[str]:
        """构造字段的 DataValidation 下拉值（统一优先：value_help > enum_values > ui.options）

        返回 openpyxl DataValidation 的 formula1 字符串（如 '"a,b,c"'），
        若字段没有可枚举的值则返回 None。
        """
        candidates = []

        vh = self._get_value_help(field)
        if vh:
            source = getattr(vh, 'source', None)
            if source and getattr(source, 'type', None) == 'enum':
                enum_type_id = getattr(source, 'enum_type_id', None)
                if enum_type_id:
                    enum_map = self._get_enum_value_map_from_value_help(field)
                    if enum_map:
                        candidates.extend(f"{k} - {v}" for k, v in enum_map.items())

        if not candidates and getattr(field, 'enum_values', None):
            candidates.extend(
                f"{ev.get('value')} - {ev.get('label', ev.get('value'))}"
                for ev in field.enum_values
            )

        if not candidates:
            ui = getattr(field, 'ui', None)
            if ui and getattr(ui, 'options', None):
                candidates.extend(
                    f"{opt.get('value')} - {opt.get('label', opt.get('value'))}"
                    if isinstance(opt, dict) else str(opt)
                    for opt in ui.options
                )

        if not candidates:
            return None

        safe_values = []
        for v in candidates:
            v = str(v).replace('"', "'")
            safe_values.append(v)

        return '"' + ','.join(safe_values) + '"'
