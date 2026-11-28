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
from meta.services.import_export.export_support_mixin import ExportSupportMixin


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


class ImportExportService(ImportLookupMixin, SheetWriterMixin, ExportHeadersMixin, ExportHierarchyMixin, ExportAssociationMixin, HierarchyEnrichmentMixin, ImportSheetMixin, ImportValidationMixin, ImportCascadeMixin, ImportRecordPrepMixin, PermissionFilterMixin, ExportQueryMixin, AnnotationQueryMixin, ExportEntityEnrichMixin, ImportValueConvertMixin, ImportRowKernelMixin, ImportFieldMapMixin, ExportTemplateMixin, ExportSelectedTypesMixin, ExportCascadeMixin, ExportSupportMixin):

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
