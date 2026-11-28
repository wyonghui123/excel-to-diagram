from dataclasses import dataclass, field
from typing import List, Dict, Any, Optional
from datetime import datetime
import os
import re
import logging

from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.utils import get_column_letter
from openpyxl.styles import PatternFill, Font, Alignment, Border, Side

from meta.core.models import MetaObject, registry, ImportExportConfig, QueryOperator, FieldStorage
from meta.core.datasource import DataSource
from meta.core.tenant_sql_guard import apply_tenant_scope, tenant_condition
from meta.services.manage_service import ManageService, BatchOperationResult, CreateRequest, UpdateRequest, DeleteRequest
from meta.services.query_service import QueryService, SearchRequest, QueryCondition
from meta.services.hierarchy_filter_service import HierarchyFilterService
from meta.services.cascade_service import HierarchyConfigLoader
from meta.services.excel_design_system import ExcelDesignSystem
from meta.services.import_export_types import (
    get_type_order,
    _sanitize_xml_string,
    _safe_cell_value,
    _has_cud_actions,
    ExportResult,
    ImportPreview,
    ImportResult,
)
from meta.services.import_export.constants import (
    PARENT_FK_COMMENT,
    READONLY_SYSTEM_COMMENT,
    _make_header_comment,
    IMPORT_ERRORS_GLOBAL_CAP,
    IMPORT_MODES,
)
from meta.services.import_export.lookup_mixin import ImportLookupMixin
from meta.services.import_export.sheet_writer_mixin import SheetWriterMixin
from meta.services.import_export.export_headers_mixin import ExportHeadersMixin
from meta.services.import_export.export_hierarchy_mixin import ExportHierarchyMixin
from meta.services.import_export.export_association_mixin import ExportAssociationMixin
from meta.services.import_export.hierarchy_enrichment_mixin import HierarchyEnrichmentMixin
from meta.services.import_export.import_sheet_mixin import ImportSheetMixin
from meta.services.import_export.import_validation_mixin import ImportValidationMixin
from meta.services.import_export.import_cascade_mixin import ImportCascadeMixin
from meta.services.import_export.import_record_prep_mixin import ImportRecordPrepMixin
from meta.services.import_export.permission_filter_mixin import PermissionFilterMixin
from meta.services.import_export.export_query_mixin import ExportQueryMixin
from meta.services.import_export.annotation_query_mixin import AnnotationQueryMixin
from meta.services.import_export.export_entity_enrich_mixin import ExportEntityEnrichMixin
from meta.services.import_export.import_value_convert_mixin import ImportValueConvertMixin
from meta.services.import_export.import_row_kernel_mixin import ImportRowKernelMixin
from meta.services.import_export.import_field_map_mixin import ImportFieldMapMixin
from meta.services.import_export.export_template_mixin import ExportTemplateMixin
from meta.services.import_export.export_selected_types_mixin import ExportSelectedTypesMixin
from meta.services.import_export.export_cascade_mixin import ExportCascadeMixin


# [FIX 2026-06-08] 统一 logger（SSOT）
# 之前全文 20+ 处 `import logging; logger = logging.getLogger(__name__)` 散落各处。
# 现在一次性 hoist 到模块顶部，所有调用方直接用 `logger` 即可。
logger = logging.getLogger(__name__)


class FieldSetUnknownError(ValueError):
    """导出/导入模板引用了对象未声明的 field_set（API 映射为 400）。"""

    code = 'field_set_unknown'

    def __init__(self, object_type: str, field_set: str):
        self.object_type = object_type
        self.field_set = field_set
        super().__init__(
            "对象 {0} 未声明 field_set: {1}".format(object_type, field_set))



# [FIX v1.2.55 2026-06-22] 删除模块级 GLOBAL_MENU_PREFIX_MAP
# 历史: 2026-06-19 v3.20 引入时只有模块级定义 (L41-43),
#   后来类级 GLOBAL_MENU_PREFIX_MAP (L3133-3135) 出现后变成重复实现.
#   export_template (L757-758) 仍引用模块级版本, 本次同步改为类级 self.GLOBAL_MENU_PREFIX_MAP,
#   模块级 MAP 删除, 仅保留类级作为 SSOT.


class ImportExportService(ImportLookupMixin, SheetWriterMixin, ExportHeadersMixin, ExportHierarchyMixin, ExportAssociationMixin, HierarchyEnrichmentMixin, ImportSheetMixin, ImportValidationMixin, ImportCascadeMixin, ImportRecordPrepMixin, PermissionFilterMixin, ExportQueryMixin, AnnotationQueryMixin, ExportEntityEnrichMixin, ImportValueConvertMixin, ImportRowKernelMixin, ImportFieldMapMixin, ExportTemplateMixin, ExportSelectedTypesMixin, ExportCascadeMixin):

    def __init__(self, data_source: DataSource, manage_service: Optional[ManageService] = None,
                 query_service: Optional[QueryService] = None):
        self.data_source = data_source
        self.manage_service = manage_service or ManageService(data_source)
        self.query_service = query_service or QueryService(data_source)
        self.hierarchy_filter = HierarchyFilterService(self.query_service, data_source)

    def _get_current_trace_id(self) -> Optional[str]:
        """获取当前请求的 trace_id（M.1 规范）

        用于在 ExportResult / ImportResult / ImportPreview 中携带 trace_id，
        让前端可以直接显示在错误提示中，便于用户报障时定位。

        Returns:
            当前 Flask 请求的 trace_id，无请求上下文时返回 None
        """
        try:
            from meta.services.trace_service import get_trace_id
            return get_trace_id()
        except Exception:
            return None

    def _record_import_error_messages(self, errors, trace_id: Optional[str] = None) -> None:
        """为导入错误补 IMP-* 消息号并落 `message_occurrences`（spec FR-14 / FR-15）。

        - 行级错误 → IMP-0101（携带 row/reason），文件级错误 → IMP-0102；
        - `persist: batch`，同一 transaction/对象/消息号只留一条（批量摘要）；
        - 记录失败只记 WARNING，不阻断导入返回。
        """
        if not errors:
            return

        messages = []
        for err in errors:
            if not isinstance(err, dict):
                continue
            has_row = err.get('row') not in (None, '')
            code = err.get('message_code') or ('IMP-0101' if has_row else 'IMP-0102')
            err['message_code'] = code
            err['message_type'] = 'E'
            params = {'reason': str(err.get('message') or err.get('error') or '').strip()}
            if has_row:
                params['row'] = err.get('row')
            messages.append({
                'message_code': code,
                'message_type': 'E',
                'params': params,
                'object_type': err.get('object_type'),
                'source': 'import',
            })

        try:
            from meta.services.message_recorder import MessageRecorder
            MessageRecorder(self.data_source).record(
                messages, transaction_id=trace_id, source='import',
                independent=False)
        except Exception as exc:  # noqa: BLE001 - 记录失败不得阻断导入
            logger.warning('[Import] 消息记录失败（不阻断导入）: %s', exc)

    def import_from_excel(self, object_type: str, file_path: str,
                          mapping: Optional[Dict[str, str]] = None) -> BatchOperationResult:
        """[DEPRECATED 2026-06-08] 旧的单表导入入口

        [WARNING] 此方法不推荐使用，功能不完整：
        - 不支持 operation_mode（"操作模式"列）
        - 不支持 parent_key_headers（父对象 FK 列被静默忽略）
        - 不支持 resolve_from_field / resolve_to_object（多态 FK 解析失败）
        - 不支持 conflict_strategy
        - 不注入 version_id context
        - 不走 _filter_import_record（readonly_always / immutable 字段被错误写入）

        推荐使用 import_cascade(file_path, mode, conflict_strategy)：
        - mode: 'preview' / 'execute' / 'validate'
        - conflict_strategy: 'upsert' / 'update_only' / 'skip'
        - 支持 operation_mode、parent_key、resolve_from_field、context_field

        保留此方法仅用于向后兼容，内部已无任何调用方（API 全面走 import_cascade）。
        建议在 v3.20 移除。
        """
        import warnings
        warnings.warn(
            "import_from_excel is deprecated since v3.18, use import_cascade instead",
            DeprecationWarning,
            stacklevel=2
        )
        meta_obj = registry.get(object_type)
        if meta_obj is None:
            return BatchOperationResult(
                failed_count=1,
                errors=["Meta object not found: {0}".format(object_type)]
            )

        if not os.path.exists(file_path):
            return BatchOperationResult(
                failed_count=1,
                errors=["File not found: {0}".format(file_path)]
            )

        try:
            wb = load_workbook(file_path, read_only=True, data_only=True)
            ws = wb.active
            rows = list(ws.iter_rows(values_only=True))
            wb.close()
        except Exception as e:
            return BatchOperationResult(
                failed_count=1,
                errors=["Failed to read Excel file: {0}".format(str(e))]
            )

        if len(rows) < 2:
            return BatchOperationResult(
                failed_count=1,
                errors=["Excel file is empty or has no data rows"]
            )

        headers = [str(h).strip() if h is not None else "" for h in rows[0]]

        if mapping:
            field_map = mapping
        else:
            field_map = self._auto_map_fields(meta_obj, headers)

        # [M2-02] 解析结果统一交给 import_rows 内核，保持旧返回语义（BatchOperationResult）
        import_rows_payload = []
        for row_no, row in enumerate(rows[1:], start=2):
            record = {}
            for col_idx, header in enumerate(headers):
                if header and header in field_map:
                    field_id = field_map[header]
                    value = row[col_idx] if col_idx < len(row) else None
                    meta_field = meta_obj.get_field(field_id)
                    if meta_field and value is not None:
                        value = self._convert_value(value, meta_field)
                    record[field_id] = value
            if record:
                import_rows_payload.append({'row_no': row_no, 'data': record})

        if not import_rows_payload:
            return BatchOperationResult(
                failed_count=1,
                errors=["No valid data rows found after mapping"]
            )

        result = self.import_rows(object_type, import_rows_payload,
                                  import_mode='create')
        return BatchOperationResult(
            success_count=result['success'],
            failed_count=result['failed'],
            errors=[item.get('message') for item in result['errors']],
        )

    def _get_import_config(self, object_type: str) -> ImportExportConfig:
        """取对象的导入导出配置；无配置时兜底为默认值。"""
        meta_obj = registry.get(object_type)
        config = getattr(meta_obj, 'import_export', None) if meta_obj is not None else None
        return config or ImportExportConfig()

    @staticmethod
    def _extract_record_id(result: Any) -> Optional[Any]:
        """从 ActionResult 中尽力取记录 id。"""
        data = getattr(result, 'data', None)
        if isinstance(data, dict):
            if data.get('id') is not None:
                return data.get('id')
            nested = data.get('record')
            if isinstance(nested, dict):
                return nested.get('id')
        return getattr(result, 'last_insert_id', None)

    def export_to_excel(self, object_type: str, filters: Optional[Dict[str, Any]] = None,
                        fields: Optional[List[str]] = None) -> str:
        """[DEPRECATED 2026-06-08] 旧的单表导出入口

        [WARNING] 此方法不推荐使用，功能不完整：
        - 不走 _get_export_headers_with_editable → 没有 parent FK 编码/名称列
        - 不写"操作模式"列 → 用户无法区分 create/update
        - 不加 BUSINESS_KEY_FILL / REQUIRED_FILL 等底色 → 视觉无提示
        - 不注入层级路径
        - 不支持 protect_sheet

        推荐使用 export_selected_types([object_type], filters, options)：
        - 自动生成 parent FK 列（编码+名称）
        - 自动添加操作模式列 + 颜色提示
        - 自动注入层级路径（如果 include_hierarchy_path=True）
        - 支持 protect_sheet 选项

        保留此方法仅用于向后兼容，内部已无任何调用方（API 全面走 export_selected_types）。
        建议在 v3.20 移除。
        """
        import warnings
        warnings.warn(
            "export_to_excel is deprecated since v3.18, use export_selected_types instead",
            DeprecationWarning,
            stacklevel=2
        )
        meta_obj = registry.get(object_type)
        if meta_obj is None:
            raise ValueError("Meta object not found: {0}".format(object_type))

        conditions = []
        if filters:
            for key, value in filters.items():
                conditions.append(QueryCondition(field=key, operator="eq", value=value))

        search_request = SearchRequest(
            object_type=object_type,
            conditions=conditions,
            page=1,
            page_size=100000,
        )

        search_result = self.query_service.search(search_request)
        data = search_result.data

        if not data:
            data = []

        if fields:
            export_fields = []
            for f_id in fields:
                mf = meta_obj.get_field(f_id)
                if mf:
                    export_fields.append(mf)
        else:
            export_fields = meta_obj.fields

        wb = Workbook()
        ws = wb.active
        ws.title = meta_obj.name

        header_row = []
        for mf in export_fields:
            header_row.append(mf.name or mf.id)
        ws.append(header_row)

        for record in data:
            row_data = []
            for mf in export_fields:
                value = record.get(mf.id) or record.get(mf.db_column)
                row_data.append(_safe_cell_value(value))
            ws.append(row_data)

        output_dir = os.path.join(os.getcwd(), "exports")
        os.makedirs(output_dir, exist_ok=True)

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        # [CHG v3.20 2026-06-19] 用 objectname 替代 object_type 拼前缀
        file_name = self._build_export_filename([meta_obj.name], timestamp)
        file_path = os.path.join(output_dir, file_name)

        wb.save(file_path)
        wb.close()

        return file_path

    def _resolve_field_set(self, meta_obj: MetaObject, options: Optional[Dict[str, Any]]):
        """按 options['field_set'] 取对象声明的字段集；未传返回 None。

        对象未声明该 field_set（或完全未声明 field_sets）→ FieldSetUnknownError，
        由 API 层映射为 400 field_set_unknown（禁止静默退化为全量导出）。
        """
        field_set_id = str((options or {}).get('field_set') or '').strip()
        if not field_set_id:
            return None
        declared = {fs.id: fs for fs in (getattr(meta_obj, 'field_sets', None) or [])}
        field_set = declared.get(field_set_id)
        if field_set is None:
            raise FieldSetUnknownError(meta_obj.id, field_set_id)
        return field_set

    # ============================================================
    # [FIX 2026-06-08] Parent FK 列生成 SSOT (Single Source of Truth)
    # ============================================================
    # 背景：之前主导出（_get_export_headers_with_editable）和子对象 sheet
    # （_write_child_sheet）各自维护 parent FK 列生成逻辑，导致：
    #   1. 子对象 sheet 之前完全缺失该逻辑
    #   2. 两边代码独立演进，行为可能漂移
    # 重构：抽离到 _build_parent_fk_columns + _query_parent_fk_value_maps
    # 两个 helper，所有调用方统一使用。
    # ============================================================

    def _is_all_sheets_all_delete(self, sheets: List[Dict[str, Any]]) -> bool:
        """[FIX 2026-06-24] 检测所有 sheets 的所有 rows 是否都是 delete 模式

        用于 deep delete 场景的 import_order 反转决策.
        sheet 字段: columns, preview_rows (list of list)
          columns[0] 通常是 "操作模式"
          preview_rows 每行是 list, preview_rows[i][0] 是 row 0 的 operation_mode

        严格判断: 所有 row 的 operation_mode 都以 'delete' 开头.
        """
        if not sheets:
            return False
        total_rows = 0
        for sheet in sheets:
            preview_rows = sheet.get('preview_rows', [])
            if not preview_rows:
                continue
            # 找 "操作模式" 列 index
            columns = sheet.get('columns', [])
            op_col_idx = None
            for i, col in enumerate(columns):
                if col == '操作模式':
                    op_col_idx = i
                    break
            if op_col_idx is None:
                # 没有操作模式列, 视为非 delete 主导
                return False
            for row in preview_rows:
                total_rows += 1
                op_mode = (str(row[op_col_idx]).strip() if op_col_idx < len(row) and row[op_col_idx] else '')
                if not op_mode.startswith('delete'):
                    return False
        return total_rows > 0  # 至少要有 1 行才算 all delete

    # [FIX v1.2.55 2026-06-22] 删除重复实现
    # 历史: 旧版 _resolve_cascade_prefix (v3.20) 在 L3041-3061, 旧版 _resolve_object_names 在 L3063-3086
    # 两个都是死代码 — 实际调用方 self._resolve_cascade_prefix (L1539) / self._resolve_object_names (L758, L1184)
    # 走类方法查找, 命中下方新版 (L3131+) 实现.
    # 删除后, 类级 GLOBAL_MENU_PREFIX_MAP + 新版两个方法成为唯一定义.

    def _build_export_filename(self, prefix_parts: List[str], timestamp: Optional[str] = None) -> str:
        """统一生成导出文件名（SSOT）

        3 处原 inline 重复（export_to_excel L278 / export_selected_types L1033 /
        export_cascade L1360）漂移已开始（不同地方转义规则可能不一致）。
        本 helper 统一规则。

        [CHG v3.20 2026-06-19] 文件名前缀规则：
        - 支持中文（用户要求"基于 objectname"）
        - 仅替换 Windows 文件名非法字符集（见 invalid_chars 变量）
        - 控制字符、空格替换为 _
        - 保留 . _ - 中文 alnum
        例: "架构数据_20260619_143012.xlsx" / "域_子域_template_20260619_143012.xlsx"

        Args:
            prefix_parts: 文件名前缀部分（产品名、版本名等），按顺序用 _ 连接
            timestamp: 时间戳字符串（默认用当前时间 YYYYMMDD_HHMMSS）

        Returns:
            文件名字符串（不含路径），如 "TEST15_V1_20260608_230000.xlsx"
        """
        if timestamp is None:
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        # [CHG v3.20 2026-06-19] Windows 非法字符集（< > : " / \ | ? *）+ 控制字符
        invalid_chars = '<>:"|?*/' + "\r\n\t\\"
        safe_parts = []
        for part in prefix_parts:
            if not part:
                continue
            cleaned = "".join(c if c not in invalid_chars else "_" for c in str(part))
            # 合并连续 _ 并 strip 首尾
            while "__" in cleaned:
                cleaned = cleaned.replace("__", "_")
            cleaned = cleaned.strip("_").strip()
            if cleaned:
                safe_parts.append(cleaned)
        if safe_parts:
            return "{0}_{1}.xlsx".format("_".join(safe_parts), timestamp)
        return "{0}.xlsx".format(timestamp)

    # 全局导出唯一特殊菜单（"架构数据管理"），固定前缀"架构数据"
    # 2026-06-19 规范：导出的 Excel / 导入模版文件名按 objectname 拼前缀，
    # 全局导出（arch-data 菜单的级联导出）前缀固定为"架构数据"，其他场景用 objectname
    GLOBAL_MENU_PREFIX_MAP = {
        'arch-data': '架构数据',
    }

    def _resolve_cascade_prefix(self, object_type: str, menu_code: Optional[str] = None) -> str:
        """解析级联导出的文件名前缀（SSOT）

        优先级：
        1. menu_code 在 GLOBAL_MENU_PREFIX_MAP 中 → 用映射的固定前缀（如 'arch-data' → '架构数据'）
        2. 否则 → registry.get(object_type).name（中文 objectname）
        3. 都没有 → object_type（英文 id 兜底）

        Args:
            object_type: 级联导出起始对象类型
            menu_code: 发起导出的菜单编码（可选，前端从 route 推导）

        Returns:
            文件名前缀字符串
        """
        if menu_code and menu_code in self.GLOBAL_MENU_PREFIX_MAP:
            return self.GLOBAL_MENU_PREFIX_MAP[menu_code]
        meta_obj = registry.get(object_type)
        if meta_obj and getattr(meta_obj, 'name', None):
            return meta_obj.name
        return object_type

    def _resolve_object_names(self, object_types: List[str]) -> List[str]:
        """根据 object_type 列表解析为中文名列表（SSOT）

        每个 type 取 registry.get(type).name，找不到则用原 type 作为兜底。
        用于 export_selected_types / export_template 的多对象文件名拼接。

        [FIX v1.2.55 2026-06-22] None 防御: object_types 可能为 None (调用方
        没传 selected_types 时), 原版 `for ot in object_types` 会抛
        `TypeError: 'NoneType' is not iterable`. 旧版本 (L3048 删除前)
        有 `or []` 防御但新版漏写. 补回以保持与历史行为一致.

        Args:
            object_types: object_type id 列表，如 ['business_object', 'relationship']
                允许为 None (返回空列表)

        Returns:
            中文名列表，如 ['业务对象', '关系']
        """
        names: List[str] = []
        for ot in (object_types or []):
            if not ot:
                continue
            meta_obj = registry.get(ot)
            if meta_obj and getattr(meta_obj, 'name', None):
                names.append(meta_obj.name)
            else:
                names.append(ot)
        return names

    def _get_value_help(self, meta_field):
        """统一获取字段的 value_help 配置（SSOT）

        [FR-007] 委托到 meta.core.value_help_accessor.get_value_help，
        与 manage_service / EnrichmentEngine 统一。
        """
        from meta.core.value_help_accessor import get_value_help
        return get_value_help(meta_field)

    def _iter_parent_chain(self, meta_obj, stop_at_context_field: bool = False):
        """统一遍历 parent_object 链（SSOT）

        4 处原 inline 循环独立实现，漂移已开始：
        - L1763 _build_parent_fk_columns: 已 SSOT 化但 inline 写法
        - L3055 _add_hierarchy_fields: 在 context_field 停止
        - L3245 _get_export_headers: 简单遍历（dead code）
        - L3512 _get_hierarchy_field_names: 简单遍历

        本 helper 统一链遍历规则，让调用方决定每层做什么。

        Args:
            meta_obj: 起始对象
            stop_at_context_field: 是否在 context_field 边界停止
                - True: _add_hierarchy_fields 模式（context_field 之外的数据通过导入界面选择）
                - False: 向上完整遍历（_get_hierarchy_field_names 模式）

        Yields:
            (current_obj, parent_obj, parent_fk_field_id, is_context_boundary)
            - current_obj: 当前层对象（meta_obj 起，第一层是 meta_obj 本身）
            - parent_obj: registry 查到的父对象
            - parent_fk_field_id: 如 'product_id' / 'domain_id'
            - is_context_boundary: True 表示这是 context_field 边界
        """
        current_obj = meta_obj
        while current_obj and getattr(current_obj, 'parent_object', None):
            parent_obj = registry.get(current_obj.parent_object)
            if not parent_obj:
                break
            parent_fk_field_id = "{0}_id".format(current_obj.parent_object)
            parent_key_field = current_obj.get_field(parent_fk_field_id)
            is_context_field = parent_key_field and getattr(
                parent_key_field.semantics, 'context_field', False
            )
            is_context_boundary = is_context_field and stop_at_context_field
            yield (current_obj, parent_obj, parent_fk_field_id, is_context_boundary)
            if is_context_boundary:
                break
            current_obj = parent_obj

    def _parse_operation_mode_from_label(self, cell_value: Any) -> Optional[str]:
        """统一解析"操作模式" cell 值为 operation_mode key（SSOT）

        2 处 import 路径（_validate_sheets L3759, _import_sheet L4357）原本 inline
        同样的 if-elif 链，漂移已开始（_import_sheet 多 1 个 else 分支、
        _validate_sheets 多 skip 分支）。本 helper 统一。

        支持的格式:
        - "create - 新增" / "update - 更新" / "delete - 删除" / "skip - 跳过"（含 label）
        - "create" / "新增"（纯 key）
        - 大小写不敏感（"Create" / "CREATE" 都接受）
        - 中英文 key 都接受（"create" / "新增" 都映射到 "create"）

        Args:
            cell_value: Excel 单元格值（任意类型，自动转 str）

        Returns:
            operation_mode key: "create" / "update" / "delete" / "skip"
            如果无法识别返回 None（调用方决定 fallback）
        """
        if cell_value is None:
            return None
        s = str(cell_value).strip()
        if not s:
            return None
        # 解析 "Key - Label" 格式
        if ' - ' in s:
            key_part = s.split(' - ')[0].strip().lower()
        else:
            key_part = s.strip().lower()

        if key_part in ["新增", "插入", "create", "insert"]:
            return "create"
        if key_part in ["删除", "delete"]:
            return "delete"
        if key_part in ["跳过", "skip"]:
            return "skip"
        if key_part in ["更新", "update"]:
            return "update"
        return None  # 无法识别

    def _query_direct_fk_child(self, child_type: str, child_meta, parent_type: str,
                                filters: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
        """查询直接 FK 关联的子对象数据

        根据子对象的 parent_object 字段，反查父对象数据并获取其子对象。

        Args:
            child_type: 子对象类型 ID
            child_meta: 子对象的 MetaObject
            parent_type: 父对象类型 ID
            filters: 导出过滤条件

        Returns:
            List[Dict]: 子对象数据列表
        """
        parent_meta = registry.get(parent_type)
        if not parent_meta:
            return []

        parent_table = parent_meta.table_name or parent_type + 's'
        child_table = child_meta.table_name or child_type + 's'

        version_id = (filters or {}).get('version_id')
        parent_fk_field = child_meta.parent_object + '_id'

        # [FIX FR-001] 软删除过滤：排除已删除的父记录
        soft_delete_filter = ""
        if any(f.id == 'is_deleted' for f in parent_meta.fields):
            soft_delete_filter = " AND (p.is_deleted IS NULL OR p.is_deleted = 0)"

        # [FIX FR-002] 数据权限过滤
        perm_filter_sql, perm_params = self._build_permission_filter(child_type, 'c')

        try:
            if version_id:
                sql = (f"SELECT c.* FROM {child_table} c "
                       f"INNER JOIN {parent_table} p ON c.{parent_fk_field} = p.id "
                       f"WHERE p.version_id = ?{soft_delete_filter}{perm_filter_sql} "
                       f"ORDER BY c.id ASC")
                params = [version_id] + perm_params
            else:
                sql = (f"SELECT c.* FROM {child_table} c "
                       f"INNER JOIN {parent_table} p ON c.{parent_fk_field} = p.id"
                       f"{soft_delete_filter}{perm_filter_sql} "
                       f"ORDER BY c.id ASC")
                params = perm_params

            cursor = self.data_source.execute(sql, tuple(params))
            columns = [desc[0] for desc in cursor.description]
            data = [dict(zip(columns, row)) for row in cursor.fetchall()]

            # [FIX 2026-06-08] 计算 list 中配置的 computed 字段（如 child_count）
            # _query_direct_fk_child 走直接 SQL 路径，没经过 query_service.search()
            # 所以需要手动调用 _compute_list_computed_fields
            if data:
                try:
                    self._compute_list_computed_fields_for_export(child_meta, data)
                    # [NEW 2026-06-16 BMRD] 计算 hierarchy_scope 虚拟字段 (category_label/category_type)
                    self._compute_hierarchy_scope_for_export(child_meta, data)
                except Exception as e:
                    logger.warning(
                        f"[Export] 子对象 {child_type} 计算字段失败: {e}"
                    )

            return data
        except Exception as e:
            logger.warning(
                f"[Export] 查询子对象 {child_type} 失败: {e}"
            )
            return []
