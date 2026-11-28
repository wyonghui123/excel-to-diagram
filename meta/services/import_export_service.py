import logging
from typing import Optional

from meta.core.datasource import DataSource
from meta.core.models import ImportExportConfig
from meta.services.hierarchy_filter_service import HierarchyFilterService
from meta.services.manage_service import ManageService
from meta.services.query_service import QueryService
from meta.services.import_export_types import (
    get_type_order,
    ExportResult,
    ImportPreview,
    ImportResult,
)
from meta.services.import_export.constants import (
    PARENT_FK_COMMENT,
    READONLY_SYSTEM_COMMENT,
    _make_header_comment,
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
from meta.services.import_export.service_support_mixin import ServiceSupportMixin


# 门面模块的对外契约（历史的从本模块 import 的符号必须继续可用）：
# 除 ImportExportService / FieldSetUnknownError 在本文件定义外，
# 其余为再导出（re-export），调用方无需改 import 路径。
__all__ = [
    'ImportExportService',
    'FieldSetUnknownError',
    'ImportExportConfig',
    'ExportResult',
    'ImportPreview',
    'ImportResult',
    'get_type_order',
    'PARENT_FK_COMMENT',
    'READONLY_SYSTEM_COMMENT',
    '_make_header_comment',
]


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


class ImportExportService(ImportLookupMixin, SheetWriterMixin, ExportHeadersMixin, ExportHierarchyMixin, ExportAssociationMixin, HierarchyEnrichmentMixin, ImportSheetMixin, ImportValidationMixin, ImportCascadeMixin, ImportRecordPrepMixin, PermissionFilterMixin, ExportQueryMixin, AnnotationQueryMixin, ExportEntityEnrichMixin, ImportValueConvertMixin, ImportRowKernelMixin, ImportFieldMapMixin, ExportTemplateMixin, ExportSelectedTypesMixin, ExportCascadeMixin, ExportSupportMixin, ServiceSupportMixin):

    def __init__(self, data_source: DataSource, manage_service: Optional[ManageService] = None,
                 query_service: Optional[QueryService] = None):
        self.data_source = data_source
        self.manage_service = manage_service or ManageService(data_source)
        self.query_service = query_service or QueryService(data_source)
        self.hierarchy_filter = HierarchyFilterService(self.query_service, data_source)
