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


# [FIX 2026-06-08] 统一 logger（SSOT）
# 之前全文 20+ 处 `import logging; logger = logging.getLogger(__name__)` 散落各处。
# 现在一次性 hoist 到模块顶部，所有调用方直接用 `logger` 即可。
logger = logging.getLogger(__name__)

#: 导入错误全局硬上限（spec FR-006）：单类型 ≤200 由 `_import_sheet` 负责，
#: 级联汇总时再套一层 2000 条总上限，超限置 `errors_truncated=True`。
IMPORT_ERRORS_GLOBAL_CAP = 2000

#: 统一迁移平台（M2）行级导入模式（spec-migration-platform-2026-11-18）
IMPORT_MODES = ('create', 'upsert', 'update_only', 'delete')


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
# [FIX v1.2.43c 2026-06-22] 统一 Comment 创建 helper
# 业务编码列头 comment 包含 key_template 描述（多行内容），默认 Comment 框太小
# 导致用户需要手动拖动才能看到全部内容，体验差
# 解决: 根据内容行数自动调整 Comment 框的 height 和 width
def _make_header_comment(text: str, author: str = "\u7cfb\u7edf"):
    """创建带自适应尺寸的 openpyxl Comment

    [FIX v1.2.43c 2026-06-22] 业务编码列头 comment 包含 key_template 描述，
    默认 Comment 框太小，需要根据内容行数自动调整 height 和 width，
    确保 key_template 等多行内容能完整显示。

    Args:
        text: comment 文本
        author: comment 作者

    Returns:
        openpyxl.comments.Comment 对象
    """
    from openpyxl.comments import Comment
    # 1 行约 60 字符宽度
    # 默认宽度 220（约 3-4 行），高度根据行数自适应
    # key_template 完整信息通常 4-7 行 (描述 + 规则 + 示例)
    sanitized = _sanitize_xml_string(text) if text else ""
    cmt = Comment(sanitized, author)

    # 根据行数调整高度
    line_count = sanitized.count('\n') + 1 if sanitized else 1
    # 每行约 18 单位高度，最小 100，最大 400
    height = max(100, min(400, line_count * 18 + 40))
    # 宽度固定 300（足够显示 ~50 字符/行），用户鼠标悬停时可看到完整内容
    width = 300
    cmt.height = height
    cmt.width = width
    return cmt


# [FIX 2026-06-23] 父对象/FK 对象编码列的统一定义描述 (列头 comment 用)
# 与 _write_meta_section 中"浅绿色"颜色示例文案保持完全一致
# 业务规则: 创建必填 (新增记录时必填), 更新不可变更 (已有记录不可修改)
# [FIX 2026-06-24] 加 "录入的话系统会忽略" 说明
PARENT_FK_COMMENT = "父对象编码或者FK对象编码字段，创建必填，更新不可变更，录入的话系统会忽略"

# [NEW 2026-06-24] 系统填充只读字段 (parent_key_display=true, 如 BO.domain_code/SM.domain_code)
# 这类字段是从父对象自动推导的虚拟字段, 用户不能填也不应该填
# 颜色与 parent_key 一致 (浅绿) 但语义不同, comment 也要区分
READONLY_SYSTEM_COMMENT = "系统填充只读字段，基于父对象自动推导，不可编辑、不可填写"


class ImportExportService:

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

    def import_rows(self, object_type: str, rows: List[Dict[str, Any]],
                    import_mode: str = 'upsert',
                    context: Optional[Dict[str, Any]] = None,
                    progress_callback: Optional[callable] = None,
                    allow_delete: bool = False) -> Dict[str, Any]:
        """按导入模式分派记录行并聚合结果（M2-02 统一迁移内核）。

        设计原则：只做模式分派与结果聚合，不重复实现字段转换 / 校验。
        `rows` 每项为 `{'row_no': int, 'data': dict}`，`data` 是已映射字段的记录；
        裸 dict 视为 `data`，`row_no` 取序位。

        Args:
            object_type: 元对象类型
            rows: 记录行列表
            import_mode: create | upsert | update_only | delete
            context: 预留上下文（本内核不注入到记录，保持与调用方一致的 data）
            progress_callback: 进度回调（dict，与 _import_sheet 同形）
            allow_delete: delete 模式的显式授权开关

        Returns:
            dict: 见模块契约（object_type/total/success/failed/skipped/
            created/updated/deleted/rows/errors/successes/skipped_items）

        Raises:
            ValueError: import_mode 非法
            PermissionError: delete 模式未授权（MODE_NOT_ALLOWED）
        """
        if import_mode not in IMPORT_MODES:
            raise ValueError('不支持的导入模式: {0}（可选: {1}）'.format(
                import_mode, ', '.join(IMPORT_MODES)))
        if import_mode == 'delete' and allow_delete is not True:
            raise PermissionError('MODE_NOT_ALLOWED')

        meta_obj = registry.get(object_type)
        if meta_obj is None:
            raise ValueError('Meta object not found: {0}'.format(object_type))

        config = self._get_import_config(object_type)
        type_name = meta_obj.name or object_type
        rows = list(rows or [])
        total_rows = len(rows)

        # 与 _import_sheet 保持同一明细上限口径
        _MAX_DETAIL = 100
        _MAX_ERRORS = 200

        success_count = 0
        failed_count = 0
        skipped_count = 0
        created_count = 0
        updated_count = 0
        deleted_count = 0
        row_results: List[Dict[str, Any]] = []
        errors: List[Dict[str, Any]] = []
        successes: List[Dict[str, Any]] = []
        skipped_items: List[Dict[str, Any]] = []

        for idx, item in enumerate(rows, start=1):
            if isinstance(item, dict) and isinstance(item.get('data'), dict):
                row_no = item.get('row_no', idx)
                data = dict(item['data'])
            elif isinstance(item, dict):
                row_no = idx
                data = dict(item)
            else:
                row_no = idx
                data = None

            if progress_callback and total_rows:
                try:
                    progress_callback({
                        'progress': min(99, int(idx * 100 / total_rows)),
                        'current_type': object_type,
                        'current_type_name': type_name,
                        'total_types': 1,
                        'current_index': 1,
                        'message': '正在导入 {0}: {1}/{2} 行'.format(
                            type_name, idx, total_rows),
                    })
                except Exception:  # noqa: BLE001 - 进度回调不得阻断导入
                    pass

            if not data:
                skipped_count += 1
                row_results.append({
                    'row_no': row_no, 'ok': True, 'operation': 'skip',
                    'record_id': None, 'error_code': None, 'message': '空行已跳过',
                })
                if len(skipped_items) < _MAX_DETAIL:
                    skipped_items.append({
                        'row': row_no, 'operation': 'skip',
                        'code': '', 'name': '', 'reason': '空行已跳过',
                    })
                continue

            ok = False
            operation = import_mode
            record_id = None
            error_code = None
            err_message = None

            try:
                if import_mode == 'create':
                    result = self.manage_service.create(CreateRequest(
                        object_type=object_type, data=data, skip_audit=True))
                    ok = bool(getattr(result, 'success', False))
                    if ok:
                        record_id = self._extract_record_id(result)
                        created_count += 1
                    else:
                        error_code = getattr(result, 'error', None) or 'CREATE_FAILED'
                        err_message = getattr(result, 'message', '') or '创建失败'
                elif import_mode == 'upsert':
                    result = self._upsert_record(object_type, data, config)
                    ok = bool(result.get('success'))
                    operation = result.get('operation') or 'upsert'
                    if ok:
                        record_id = result.get('id')
                        if record_id is None:
                            existing = self._find_existing_record(
                                object_type, data, data.get('version_id'))
                            record_id = existing.get('id') if existing else None
                        if operation == 'create':
                            created_count += 1
                        else:
                            updated_count += 1
                    else:
                        error_code = 'UPSERT_FAILED'
                        err_message = result.get('error') or '导入失败'
                elif import_mode == 'update_only':
                    operation = 'update'
                    existing = self._find_existing_record(
                        object_type, data, data.get('version_id'))
                    if existing is None:
                        error_code = 'NOT_FOUND'
                        err_message = '记录不存在'
                    else:
                        result = self._update_record(object_type, data, config)
                        ok = bool(getattr(result, 'success', False))
                        if ok:
                            record_id = existing.get('id')
                            updated_count += 1
                        else:
                            error_code = getattr(result, 'error', None) or 'UPDATE_FAILED'
                            err_message = getattr(result, 'message', '') or '更新失败'
                else:  # delete
                    operation = 'delete'
                    result = self._delete_record(
                        object_type, data, config, force_cascade=False)
                    ok = bool(getattr(result, 'success', False))
                    if ok:
                        deleted_count += 1
                    else:
                        error_code = getattr(result, 'error', None) or 'DELETE_FAILED'
                        err_message = getattr(result, 'message', '') or '删除失败'
            except ValueError as exc:
                ok = False
                error_code = 'NOT_FOUND' if import_mode == 'delete' else 'VALIDATION_FAILED'
                err_message = str(exc)
            except Exception as exc:  # noqa: BLE001 - 单行失败不得中断整批
                ok = False
                error_code = 'UNKNOWN'
                err_message = '{0}: {1}'.format(type(exc).__name__, exc)

            if ok:
                success_count += 1
                row_results.append({
                    'row_no': row_no, 'ok': True, 'operation': operation,
                    'record_id': record_id, 'error_code': None, 'message': None,
                })
                if len(successes) < _MAX_DETAIL:
                    successes.append({
                        'row': row_no,
                        'operation': operation,
                        'code': data.get('code') or data.get('id_code') or '',
                        'name': data.get('name') or data.get('display_name') or '',
                    })
            else:
                failed_count += 1
                row_results.append({
                    'row_no': row_no, 'ok': False, 'operation': operation,
                    'record_id': None, 'error_code': error_code,
                    'message': err_message,
                })
                if len(errors) < _MAX_ERRORS:
                    errors.append({
                        'row': row_no,
                        'operation': operation,
                        'field': '编码',
                        'value': data.get('code') or '',
                        'message': err_message,
                        'error_code': error_code,
                    })

        logger.info(
            '[ImportRows] object_type=%s mode=%s total=%d success=%d failed=%d '
            'skipped=%d created=%d updated=%d deleted=%d',
            object_type, import_mode, total_rows, success_count, failed_count,
            skipped_count, created_count, updated_count, deleted_count)

        return {
            'object_type': object_type,
            'total': total_rows,
            'success': success_count,
            'failed': failed_count,
            'skipped': skipped_count,
            'created': created_count,
            'updated': updated_count,
            'deleted': deleted_count,
            'rows': row_results,
            'errors': errors,
            'successes': successes,
            'skipped_items': skipped_items,
        }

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

    def _auto_map_fields(self, meta_object: MetaObject, headers: List[str]) -> Dict[str, str]:
        field_map = {}
        field_by_id = {f.id: f for f in meta_object.fields}
        # [FIX 2026-06-16 BMRD] field_by_name 改为 list[(name, field)] 以避免
        # 多个字段共享同一中文名时 dict 互相覆盖 (例如 annotation 的
        # category 和 category_label 都叫 "备注分类", 之前 dict 写法会
        # 随机保留最后一个, 导致 "备注分类" 列被映射到 virtual 的
        # category_label 而非 stored 的 category, 数据丢失).
        field_by_name_list = []
        for f in meta_object.fields:
            field_by_name_list.append((f.name, f))
        field_by_alias = {}

        def _is_pure_display_virtual(f) -> bool:
            """判断是否为"纯展示虚拟字段" (类似 *_bo_name / *_bo_code)
            特征: storage=virtual, 有 redundancy.type=virtual
            """
            if not (f.storage and f.storage.value == 'virtual') and not getattr(f.semantics, 'virtual', False):
                return False
            redundancy = getattr(f.semantics, 'redundancy', None)
            if not redundancy:
                return False
            # [FIX 2026-06-16 BMRD] redundancy 是 dict, 必须用 .get() 而非 getattr()
            # getattr(dict, 'type', None) 返回 None (dict 没有 .type 属性)
            rtype = redundancy.get('type') if isinstance(redundancy, dict) else getattr(redundancy, 'type', None)
            if rtype != 'virtual':
                return False
            return True

        # [FIX 2026-06-16 BMRD] 预计算"resolve_from_field 源字段"集合
        # 这些字段存储的是用于解析 FK 的编码值, 导入时优先选它们
        # 场景: '源业务对象编码' 匹配到 virtual 的 source_bo_code (display)
        #       但应映射到 stored 的 source_code (FK 解析源)
        resolve_from_sources: set = set()
        # virtual_field_id -> related_stored_code_field_id 映射
        # 用途: 当按 name 匹配到 virtual display 字段时, 自动改用 stored code 字段
        # 例: source_bo_code (virtual display) -> source_code (stored resolve_from source)
        virtual_display_to_stored_code: Dict[str, str] = {}
        for f in meta_object.fields:
            resolve_from = getattr(f.semantics, 'resolve_from_field', None)
            if resolve_from:
                resolve_from_sources.add(resolve_from)
                # f 是 FK 字段 (如 source_bo_id), resolve_from 是其解析源 (如 source_code)
                # 找到所有跟 f 同 source_field 的 virtual display 字段
                fk_id = f.id
                stored_code_id = resolve_from
                for vf in meta_object.fields:
                    if vf.id == stored_code_id or vf.id == fk_id:
                        continue
                    if _is_pure_display_virtual(vf):
                        vf_redundancy = getattr(vf.semantics, 'redundancy', None)
                        # [FIX 2026-06-16 BMRD] vf_redundancy 是 dict, 用 .get() 而非 getattr()
                        vf_source_field = vf_redundancy.get('source_field') if isinstance(vf_redundancy, dict) else (getattr(vf_redundancy, 'source_field', None) if vf_redundancy else None)
                        # [FIX 2026-06-16 BMRD] 只映射 derived_from 以 .code 结尾的虚拟字段
                        # 避免把 source_sub_domain_id (derived_from=sub_domain.name)
                        # 也映射到 source_code (只有 source_bo_code derived_from=business_object.code 才应映射)
                        vf_derived_from = vf_redundancy.get('derived_from', '') if isinstance(vf_redundancy, dict) else ''
                        is_code_display = isinstance(vf_derived_from, str) and vf_derived_from.endswith('.code')
                        if vf_source_field == fk_id and is_code_display:
                            virtual_display_to_stored_code[vf.id] = stored_code_id

        for f in meta_object.fields:
            if f.semantics and f.semantics.aliases:
                for alias in f.semantics.aliases:
                    field_by_alias[alias] = f

        def _is_stored_code_field(f) -> bool:
            """判断是否为"stored code field" (类似 source_code)
            特征: 不是 virtual, 且被某个 FK 字段用作 resolve_from_field 源
            """
            if _is_pure_display_virtual(f):
                return False
            return f.id in resolve_from_sources

        def _pick_best_field(candidates, header: str = ''):
            """从同名字段中选最优先的:
            1. resolve_from_field 源字段 (stored, 用于 FK 解析) > 最高优先
            2. stored 字段 (非 virtual)
            3. import_visible=True
            4. field.id 字典序在前
            """
            if not candidates:
                return None
            def _score(f):
                is_virtual = (
                    (f.storage and f.storage.value == 'virtual')
                    or getattr(f.semantics, 'virtual', False)
                )
                import_visible = getattr(f.semantics, 'import_visible', True)
                is_resolve_source = f.id in resolve_from_sources
                # 数字越小越优先
                # resolve_from_source 字段给 -1 (最高优先)
                # stored + import_visible 给 0,0
                # stored + not import_visible 给 0,1
                # virtual + import_visible 给 1,0
                # virtual + not import_visible 给 1,1
                resolve_score = -1 if is_resolve_source else 0
                return (resolve_score, 1 if is_virtual else 0, 1 if not import_visible else 0, f.id)
            return sorted(candidates, key=_score)[0]

        def _resolve_pure_display_to_stored(picked_field) -> 'Field | None':
            """如果 picked_field 是"纯展示虚拟字段", 找其相关的 stored code 字段
            例: source_bo_code (virtual display) -> source_code (stored resolve_from)
            """
            if picked_field.id in virtual_display_to_stored_code:
                stored_id = virtual_display_to_stored_code[picked_field.id]
                stored_field = field_by_id.get(stored_id)
                if stored_field:
                    return stored_field
            return None

        # [FIX 2026-06-17] 构建 list view title -> field_id 映射
        # 导出时优先用 list view 的 title 作为列标题 (L1505),
        # 导入时也必须能按 list title 反向映射到 field_id
        # 例: relation_direction 的 name="关系方向", 但 list title="方向"
        #     导出列标题是"方向", 导入时按 name 匹配不到, 需要按 list title 匹配
        list_title_to_field_id: Dict[str, str] = {}
        if (meta_object.ui_view_config and meta_object.ui_view_config.list
                and meta_object.ui_view_config.list.columns):
            for col in meta_object.ui_view_config.list.columns:
                col_key = getattr(col, 'key', None)
                col_title = getattr(col, 'title', None)
                if col_key and col_title:
                    list_title_to_field_id[col_title] = col_key

        for header in headers:
            if not header:
                continue

            if header in field_by_id:
                # [FIX 2026-06-16 BMRD] header 也是 field id 时, 检查是否纯展示虚拟字段
                # 例: header='source_bo_code' (virtual display) -> 改用 source_code
                picked = field_by_id[header]
                stored_alt = _resolve_pure_display_to_stored(picked)
                if stored_alt:
                    field_map[header] = stored_alt.id
                else:
                    field_map[header] = header
                continue

            # 按 name 查找所有候选
            name_candidates = [f for (n, f) in field_by_name_list if n == header]
            if name_candidates:
                best = _pick_best_field(name_candidates, header)
                if best:
                    # [FIX 2026-06-16 BMRD] 纯展示虚拟字段 → 改用 stored code 字段
                    # 例: '源业务对象编码' -> source_bo_code (virtual) -> source_code (stored)
                    stored_alt = _resolve_pure_display_to_stored(best)
                    if stored_alt:
                        field_map[header] = stored_alt.id
                    else:
                        field_map[header] = best.id
                    continue

            if header in field_by_alias:
                field_map[header] = field_by_alias[header].id
                continue

            # [FIX 2026-06-17] 按 list view title 查找
            # 导出用 list title 作列标题, 导入必须能反向映射
            if header in list_title_to_field_id:
                field_id = list_title_to_field_id[header]
                field = field_by_id.get(field_id)
                if field:
                    stored_alt = _resolve_pure_display_to_stored(field)
                    if stored_alt:
                        field_map[header] = stored_alt.id
                    else:
                        field_map[header] = field_id
                    continue

            header_lower = header.lower().replace(" ", "_").replace("-", "_")
            for f in meta_object.fields:
                fid_lower = f.id.lower().replace(" ", "_").replace("-", "_")
                if header_lower == fid_lower:
                    field_map[header] = f.id
                    break
                fname_lower = (f.name or "").lower().replace(" ", "_").replace("-", "_")
                if header_lower == fname_lower:
                    field_map[header] = f.id
                    break

        return field_map

    def _get_enum_value_map_from_value_help(self, meta_field) -> Optional[Dict[str, str]]:
        """[FR-006] 委托到 enum_resolver.get_enum_map"""
        from meta.core.enum_resolver import get_enum_map
        return get_enum_map(meta_field, self.data_source)

    def _get_enum_type_id_from_value_help(self, meta_field) -> Optional[str]:
        """[FR-006] 委托到 enum_resolver.get_enum_type_id"""
        from meta.core.enum_resolver import get_enum_type_id
        return get_enum_type_id(meta_field)

    def _get_bo_display_map_from_value_help(self, meta_field, record_ids: List[Any]) -> Optional[Dict[Any, str]]:
        vh = self._get_value_help(meta_field)
        if not vh:
            return None

        source = getattr(vh, 'source', None)
        if not source or getattr(source, 'type', None) != 'bo':
            return None

        target_bo = getattr(source, 'target_bo', None)
        display_field = getattr(source, 'display_field', 'name') or 'name'

        if not target_bo or not record_ids:
            return None

        try:
            # [FR-010] 批量 SQL 查询替代逐条 BOEngine.get_record
            from meta import get_meta_object
            meta_obj = get_meta_object(target_bo)
            if not meta_obj:
                return None

            target_table = meta_obj.table_name or target_bo + 's'
            valid_ids = [rid for rid in record_ids if rid is not None]
            if not valid_ids:
                return None

            placeholders = ','.join(['?'] * len(valid_ids))
            sql = f"SELECT id, {display_field} FROM {target_table} WHERE id IN ({placeholders})"
            cursor = self.data_source.execute(sql, valid_ids)

            result_map = {}
            for row in cursor.fetchall():
                result_map[row[0]] = str(row[1]) if row[1] else ''
            return result_map if result_map else None
        except Exception as e:
            logger.warning(f"[ValueHelp] 获取BO显示名映射失败: {target_bo} - {e}")
        return None

    def _convert_value(self, value: Any, meta_field) -> Any:
        if value is None:
            return None

        from meta.core.models import FieldType

        try:
            enum_map = None
            if meta_field.enum_values:
                enum_map = {ev.get('value'): ev.get('label', ev.get('value')) for ev in meta_field.enum_values}
            elif not meta_field.enum_values:
                enum_map = self._get_enum_value_map_from_value_help(meta_field)

            if enum_map:
                valid_keys = set(enum_map.keys())
                label_to_key = {v: k for k, v in enum_map.items()}

                if isinstance(value, str):
                    if ' - ' in value:
                        key_part = value.split(' - ')[0].strip()
                        if key_part in valid_keys:
                            return key_part

                    if value in valid_keys:
                        return value

                    if value in label_to_key:
                        return label_to_key[value]

            if isinstance(value, str):
                vh_bo = self._get_value_help(meta_field)
                if vh_bo:
                    vh_source = getattr(vh_bo, 'source', None)
                    if vh_source and getattr(vh_source, 'type', None) == 'bo':
                        import re
                        # [FIX v1.2.15 2026-06-19] 支持多种 BO display 格式:
                        # 1) "name (id)"  e.g. "客户 (16)" → 16
                        m = re.search(r'\((\d+)\)\s*$', value)
                        if m:
                            return int(m.group(1))
                        # 2) "CODE - NAME"  e.g. "BO_CUSTOMER - 客户" → BO_CUSTOMER
                        #    返回 code (string), FK resolve loop 会用 lookup_index 转 id
                        if ' - ' in value:
                            code_part = value.split(' - ', 1)[0].strip()
                            if code_part:
                                return code_part
                        # 3) 纯 name / 纯 code → 原样返回, FK resolve loop 会查 lookup_index

            if meta_field.field_type == FieldType.INTEGER:
                return int(value)
            elif meta_field.field_type == FieldType.FLOAT:
                return float(value)
            elif meta_field.field_type == FieldType.BOOLEAN:
                if isinstance(value, str):
                    return value.lower() in ("true", "1", "yes")
                return bool(value)
            elif meta_field.field_type == FieldType.DATETIME:
                if isinstance(value, datetime):
                    return value.isoformat()
                return str(value)
            return value
        except (ValueError, TypeError):
            return value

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
        from openpyxl.styles import PatternFill, Font, Alignment, Border, Side
        from openpyxl.comments import Comment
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
            time_str=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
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
        from openpyxl.styles import PatternFill, Font, Alignment, Protection, Border, Side
        from openpyxl.worksheet.protection import SheetProtection
        from openpyxl.comments import Comment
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
        ws_meta.cell(row=2, column=2, value=datetime.now().strftime("%Y-%m-%d %H:%M:%S")).font = ds.VALUE_FONT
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
                    cell.border = ds.THIN_BORDER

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
        from openpyxl.styles import PatternFill, Font, Alignment, Protection, Border, Side
        from openpyxl.worksheet.protection import SheetProtection
        from openpyxl.comments import Comment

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
        ws_meta.cell(row=2, column=2, value=datetime.now().strftime("%Y-%m-%d %H:%M:%S")).font = ds.VALUE_FONT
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

    def _get_export_headers_with_editable(self, meta_obj: MetaObject, options: Optional[Dict[str, Any]], mode: str = 'update') -> tuple:
        """获取导出表头及可编辑列索引

        默认导出规则（参考 SAP Fiori "所见即所导" 原则）：
        1. 列表中可见的字段（ui.visible: true）默认可导出
        2. 显式设置 export_visible: true 的字段额外导出（不在列表中但需要导出）
        3. 显式设置 export_visible: false 的字段排除（在列表中但不导出）
        4. 默认排除系统字段：id, created_at, updated_at, created_by, updated_by
        5. 默认排除层级外键字段：version_id, product_id 等

        [NEW v1.2.3 2026-06-17] mode 参数:
        - mode='create' (默认 for 模板导出): 父对象编码列可填（批量新增/重新分类）
        - mode='update' (默认 for 主调用): 父对象编码列只读
        由调用方根据场景传入。

        返回：
        - headers: 表头列表
        - editable_columns: 可编辑列索引（普通可编辑字段）
        - readonly_columns: 只读列索引（ID、系统字段等）
        - parent_key_columns: 父对象业务键列索引（新增时需要填写）
        - create_required_columns: 新增必填列索引（business_key、parent_key等）
        """
        options = options or {}
        include_hierarchy_path = options.get("include_hierarchy_path", True)

        hierarchy_fields = self._get_hierarchy_field_names(meta_obj)

        default_exclude_fields = self._build_default_exclude_fields(meta_obj)

        headers = []
        header_comments = []
        header_to_field = {}
        editable_columns = []
        readonly_columns = []
        parent_key_columns = []
        # [NEW 2026-06-16 BMRD] FK 编码显示字段列 (parent_key_display)
        fk_display_code_columns = []
        create_required_columns = []
        enum_value_maps = {}
        bo_display_fields = {}
        col_idx = 0

        def should_export_field(f):
            return self._should_export_field(meta_obj, f)

        # [FieldSet 2026-11-20] 声明了 options.field_set 时先按清单缩窄，
        # 再走 should_export_field（权限/敏感性仍是最终关卡，field_set 只缩窄）。
        field_set = self._resolve_field_set(meta_obj, options)

        # 调试日志
        all_fields = list(meta_obj.fields)
        if field_set is not None:
            allowed = set(field_set.fields)
            all_fields = [f for f in all_fields if f.id in allowed]
        excluded_by_default = [f for f in all_fields if f.id in default_exclude_fields]
        excluded_by_storage = [f for f in all_fields if f.storage.value == "virtual" and not hasattr(f, 'ui')]
        passed_fields = [f for f in all_fields if should_export_field(f)]
        
        hierarchy_fields = self._get_hierarchy_field_names(meta_obj)
        
        logger.info(f"[Export] 对象类型: {meta_obj.id}, 总字段数: {len(all_fields)}")
        logger.info(f"[Export] hierarchy_fields: {hierarchy_fields}")
        logger.info(f"[Export] 因默认排除而过滤的字段: {[f.id for f in excluded_by_default]}")
        logger.info(f"[Export] 因virtual且无ui而过滤的字段: {[f.id for f in excluded_by_storage]}")
        logger.info(f"[Export] 通过 should_export_field 的字段: {[f.id for f in passed_fields]}")
        logger.info(f"[Export] 最终导出的字段 (排除hierarchy): {[f.name or f.id for f in passed_fields if (f.name or f.id) not in hierarchy_fields]}")
        
        # [REWRITE 2026-06-16 BMRD] sort key: business_key 排第一, 其余按 import_order 排序
        # 之前 storage.value != "virtual" 强制让 virtual 字段排到 physical 之后,
        # 导致 source_bo_code (import_order=3) 被排到 source_bo_id (no import_order) 之后,
        # 不符合"按用户规范排序"的需求.
        # 新策略: import_order 是用户/PM 指定的列顺序, 应优先于 storage 类型
        # [FIX v1.2.43 2026-06-21] 统计列(virtual+computed)分离出来, 排在父对象FK列之后
        # 之前统计列在 passed_fields 中(import_order=999), 排在父对象FK列之前, 顺序错误
        # [FIX v1.2.43b 2026-06-21] computed 是 MetaField 顶层属性, 不是 semantics 属性
        regular_fields = []
        stats_fields = []
        for f in passed_fields:
            storage_val = f.storage.value if hasattr(f.storage, 'value') else str(f.storage)
            is_stats = (storage_val == "virtual" and getattr(f, 'computed', False))
            if is_stats:
                stats_fields.append(f)
            else:
                regular_fields.append(f)
        export_fields = sorted(
            regular_fields,
            key=lambda f: (
                0 if getattr(f.semantics, 'business_key', False) else 1,
                f.semantics.import_order if f.semantics.import_order is not None else 999
            )
        )
        # 统计列按 import_order 排序（通常无 import_order, 保持原序）
        stats_fields = sorted(
            stats_fields,
            key=lambda f: f.semantics.import_order if f.semantics.import_order is not None else 999
        )

        # [FIX 2026-06-11] 优先用 list columns 的 title 作为 export header
        # 保持 list 视图与 export 列名一致
        list_title_map = {}
        if (meta_obj.ui_view_config and meta_obj.ui_view_config.list
                and meta_obj.ui_view_config.list.columns):
            for col in meta_obj.ui_view_config.list.columns:
                key = getattr(col, 'key', None)
                title = getattr(col, 'title', None)
                if key and title:
                    list_title_map[key] = title

        for f in export_fields:
            field_name = f.name or f.id
            if field_name not in hierarchy_fields:
                # 优先用 list title, 保持 list/excel 一致
                header_name = list_title_map.get(f.id, field_name)
                headers.append(header_name)
                header_to_field[header_name] = f.id
                
                if f.enum_values:
                    enum_map = {ev.get('value'): ev.get('label', ev.get('value')) for ev in f.enum_values}
                    enum_value_maps[f.id] = enum_map
                else:
                    vh_enum_map = self._get_enum_value_map_from_value_help(f)
                    if vh_enum_map:
                        enum_value_maps[f.id] = vh_enum_map

                vh = self._get_value_help(f)
                if vh:
                    vh_source = getattr(vh, 'source', None)
                    if vh_source and getattr(vh_source, 'type', None) == 'bo':
                        _vh_target_bo = getattr(vh_source, 'target_bo', '')
                        _vh_code_field = getattr(vh_source, 'code_field', 'code') or 'code'
                        _vh_display_field = getattr(vh_source, 'display_field', 'name') or 'name'
                        # [FIX 2026-09-04 组织导出] 自引用父级 FK (关联目标与当前对象同一张表,
                        # 如 org.parent_id → orgs) 在 Excel 数据列应显示上级记录的业务编码,
                        # 而不是 "显示名 (技术id)" (例: 上级组织列不得出现 "大业务应用架构 (253)")。
                        _export_as_code = False
                        if _vh_target_bo and _vh_code_field and _vh_code_field != _vh_display_field:
                            try:
                                from meta import get_meta_object as _gmo
                                _tmeta = _gmo(_vh_target_bo)
                                _export_as_code = bool(
                                    _tmeta and meta_obj.table_name
                                    and _tmeta.table_name == meta_obj.table_name
                                )
                            except Exception:
                                _export_as_code = False
                        bo_display_fields[f.id] = {
                            'target_bo': _vh_target_bo,
                            'display_field': _vh_display_field,
                            'value_field': getattr(vh_source, 'value_field', 'id') or 'id',
                            'code_field': _vh_code_field,
                            'export_as_code': _export_as_code,
                        }
                
                comment_parts = []
                if f.description:
                    comment_parts.append(f.description)

                # 只在有控制信息时添加标识
                has_control_info = False
                # [NEW v1.1 2026-06-11] KeyTemplate user_editable 差异化标识
                kt_user_editable = self._get_key_template_user_editable(meta_obj)
                is_auto_or_manual_code = (
                    f.semantics.business_key
                    and kt_user_editable == 'auto_or_manual'
                )
                # [NEW 2026-06-14 BMRD] 关键修复: key_template 完整信息 (格式 + 示例)
                # 用于业务编码列头 comment, 用户已反馈 5 次以上
                kt_info = self._get_key_template_info(meta_obj)

                # [FIX 2026-06-24] 父对象/FK 编码字段统一 comment (只显示 PARENT_FK_COMMENT)
                # 范围: parent_key (含 polymorphic FK, 如 annotation.target_type) + parent_key_display
                # 业务规则: 父对象编码或者FK对象编码字段，创建必填，更新不可变更
                is_parent_fk_field = (
                    getattr(f.semantics, 'parent_key', False)
                    or getattr(f.semantics, 'parent_key_display', False)
                )

                if f.semantics.business_key:
                    if is_auto_or_manual_code:
                        # [FIX v1.2.43 2026-06-21] 恢复18号格式: 用分号连接, 参考列说明
                        bk_comment = "留空由系统自动生成；填写则使用填入值；（系统会校验是否重复）"
                    else:
                        # [FIX v1.2.43 2026-06-21] 恢复18号格式: 简洁明了
                        bk_comment = "每行唯一标识，用户必填"
                    # [NEW 2026-06-14 BMRD] 关键: 追加 key_template 格式 + 示例
                    # [FIX v1.2.43 2026-06-21] 恢复18号格式: "自动生成编码规则:" + 中文变量名
                    if kt_info.get('pattern'):
                        pattern_zh = self._localize_key_template_pattern(kt_info['pattern'])
                        bk_comment += f"\n自动生成编码规则: {pattern_zh}"
                    if kt_info.get('preview'):
                        bk_comment += f"\n示例: {kt_info['preview']}"
                    # [FIX 2026-06-16 BMRD] 跳过 f.description (避免与 bk_comment 内容重复)
                    # 之前 f.description = "业务对象编码" / "关系实例编码" 跟 "业务编码（必填）" 重复
                    # [FIX v1.2.43 2026-06-21] 恢复18号格式: 首行用字段描述(如"编码"/"关系编码"), 用\n连接
                    # 18号格式: "编码\n每行唯一标识，用户必填" 或 "编码\n留空由系统自动生成..."
                    if f.description:
                        comment_parts = [f.description, bk_comment]
                    else:
                        comment_parts = [bk_comment]
                    has_control_info = True
                    create_required_columns.append(col_idx)
                    # [FIX v1.2.43 2026-06-21] business_key 用\n连接(覆盖后续的；join)
                    header_comments.append("\n".join(comment_parts))
                    # 跳过后续的 "；".join(comment_parts) 逻辑
                    if self._is_field_editable(f):
                        editable_columns.append(col_idx)
                    else:
                        readonly_columns.append(col_idx)
                    # [NEW v1.1 2026-06-11] 记录 auto_or_manual code 列索引（用于差异化底色）
                    if is_auto_or_manual_code:
                        if not hasattr(self, '_auto_or_manual_code_columns'):
                            self._auto_or_manual_code_columns = {}
                        self._auto_or_manual_code_columns.setdefault(meta_obj.name, []).append(col_idx)
                    col_idx += 1
                    continue
                elif is_parent_fk_field:
                    # [FIX 2026-06-24] 父对象/FK 编码字段: comment 严格只显示 PARENT_FK_COMMENT
                    # 不附加字段描述 (避免 "源业务对象编码（与 source_code 一致，命名对称）")
                    # 不附加 【只读】 (避免与说明部分文案冲突)
                    # [FIX 2026-06-24 v2] 修复底色 bug: 必须把列加入正确的分类列表
                    #  - parent_key: true → parent_key_columns (浅绿色, _apply_classification_fill 给到 BUSINESS_KEY_FILL)
                    #  - parent_key_display: true → fk_display_code_columns (浅绿色, 同上)
                    # 之前版本把这些列加到 create_required_columns (浅黄) 或 readonly_columns (灰色),
                    # 导致源/目标业务对象编码列显示为黄色或灰色, 与说明部分的"浅绿色"颜色示例不符.
                    # [FIX 2026-06-24 v3] 区分 comment:
                    #  - parent_key (如 SM.sub_domain_code, BO.service_module_code): 创建必填, 更新不可变更 → PARENT_FK_COMMENT
                    #  - parent_key_display (如 SM.domain_code, BO.domain_code): 系统填充只读 → READONLY_SYSTEM_COMMENT
                    if getattr(f.semantics, 'parent_key', False):
                        parent_key_columns.append(col_idx)
                    if getattr(f.semantics, 'parent_key_display', False):
                        fk_display_code_columns.append(col_idx)
                    # [FIX 2026-06-24 v3] parent_key_display 优先 (更具体的分类), 都是 true 时归类为 readonly system
                    if getattr(f.semantics, 'parent_key_display', False) and not getattr(f.semantics, 'parent_key', False):
                        # 纯 parent_key_display 字段: 系统填充只读
                        comment_text = READONLY_SYSTEM_COMMENT
                    else:
                        # parent_key 字段 (用户必须选父对象) 或两者都有的情况: 创建必填
                        comment_text = PARENT_FK_COMMENT
                    comment_parts = [comment_text]
                    has_control_info = True
                    header_comments.append(comment_text)
                    # 父对象 FK 编码字段不附加其他描述，直接使用对应 comment
                    if self._is_field_editable(f):
                        editable_columns.append(col_idx)
                    else:
                        readonly_columns.append(col_idx)
                    if is_auto_or_manual_code:
                        if not hasattr(self, '_auto_or_manual_code_columns'):
                            self._auto_or_manual_code_columns = {}
                        self._auto_or_manual_code_columns.setdefault(meta_obj.name, []).append(col_idx)
                    col_idx += 1
                    continue
                elif f.required or getattr(f.semantics, 'mandatory', False):
                    comment_parts.append("【必填】")
                    has_control_info = True

                # [FIX v1.2.43 2026-06-21] 恢复18号行为: business_key 字段不标注【只读】
                # 18号 Excel 中业务编码列从未标注【只读】, 即使 immutable=true
                # 原因: business_key 是业务标识, 用户需要能看到并理解这是编码字段, 【只读】会造成困惑
                if not self._is_field_editable(f) and not f.semantics.business_key:
                    comment_parts.append("【只读】")
                    has_control_info = True

                # [NEW 2026-06-16 BMRD] FK 编码显示字段 (parent_key_display)
                # 例: relationship.source_bo_code / target_bo_code
                # 用途: 跟随 source_bo_id / target_bo_id 自动带出编码
                # 视觉: 浅绿色 (与父对象编码一致), 但语义是"自动带出, 无需填写"
                # [FIX 2026-06-24] 该分支已被上方的 is_parent_fk_field 优先捕获, 此处仅作防御
                # [FIX 2026-06-24 v3] 防御性 fallback: parent_key_display 用 READONLY_SYSTEM_COMMENT
                if getattr(f.semantics, 'parent_key_display', False):
                    fk_display_code_columns.append(col_idx)
                    if READONLY_SYSTEM_COMMENT not in "；".join(comment_parts):
                        comment_parts.append(READONLY_SYSTEM_COMMENT)
                    has_control_info = True

                # [NEW v1.1 2026-06-11] 记录 auto_or_manual code 列索引（用于差异化底色）
                if is_auto_or_manual_code:
                    if not hasattr(self, '_auto_or_manual_code_columns'):
                        self._auto_or_manual_code_columns = {}
                    self._auto_or_manual_code_columns.setdefault(meta_obj.name, []).append(col_idx)

                header_comments.append("；".join(comment_parts) if has_control_info else "")
                
                if self._is_field_editable(f):
                    editable_columns.append(col_idx)
                else:
                    readonly_columns.append(col_idx)
                col_idx += 1

        if include_hierarchy_path:
            headers.append("层级路径")
            header_to_field["层级路径"] = "层级路径"
            header_comments.append("对象的完整层级路径，如：领域/子领域/服务模块")
            readonly_columns.append(col_idx)
            col_idx += 1

        # [FIX 2026-06-08] 重构：使用 _build_parent_fk_columns SSOT 替代原本的 inline 循环
        # 行为保持完全一致：
        #   - 第一个非 context_field 父对象的编码列 → parent_key（可填写）
        #   - 其他编码列 + 所有名称列 → readonly
        # [NEW v1.2.3 2026-06-17] 传 mode 参数
        #   - mode='create' → 父对象编码列可填（用户重新分类场景）
        #   - mode='update' → 父对象编码列只读（向后兼容）
        parent_fk_columns = self._build_parent_fk_columns(meta_obj, mode=mode)
        for col_def in parent_fk_columns:
            header_name = col_def['header_name']
            headers.append(header_name)
            header_to_field[header_name] = header_name

            if col_def['kind'] == '编码':
                if col_def['classification'] == 'parent_key':
                    comment_msg = PARENT_FK_COMMENT
                    parent_key_columns.append(col_idx)
                else:
                    # [FIX 2026-06-24 v3] 非最近一级的父对象编码列: 系统填充只读
                    # 例如 BO.service_module_code (parent_key) 之外的上层父对象编码
                    comment_msg = READONLY_SYSTEM_COMMENT
                    readonly_columns.append(col_idx)
            else:  # 名称
                comment_msg = "父对象名称，只读"
                readonly_columns.append(col_idx)

            header_comments.append(comment_msg)
            col_idx += 1

        # [FIX v1.2.43 2026-06-21] 统计列排在最后（父对象FK列之后）
        # 18号 Excel 中统计列(关系数量/业务对象数量/服务模块数量)始终排在最后
        # 21号回滚后统计列排在父对象FK列之前, 顺序错误
        for f in stats_fields:
            field_name = f.name or f.id
            if field_name not in hierarchy_fields:
                header_name = list_title_map.get(f.id, field_name)
                headers.append(header_name)
                header_to_field[header_name] = f.id

                # 统计列 comment: 描述 + "（统计/计算字段，自动计算无需填写）"
                # [FIX v1.2.43 2026-06-21] 恢复18号格式: 不用【只读】, 用统计字段说明
                comment_parts = []
                if f.description:
                    comment_parts.append(f.description)
                comment_parts.append("（统计/计算字段，自动计算无需填写）")
                header_comments.append("\n".join(comment_parts))

                # 统计列始终只读
                readonly_columns.append(col_idx)
                col_idx += 1

        return headers, editable_columns, readonly_columns, parent_key_columns, create_required_columns, header_comments, header_to_field, enum_value_maps, bo_display_fields, fk_display_code_columns

    def _compute_list_computed_fields_for_export(self, meta_obj, data):
        """为导出数据计算 list 中配置的 computed 字段（如 child_count）

        [FR-005] 使用 computation_service.collect_computed_columns SSOT，
        与 query_service._compute_list_computed_fields 统一。
        [FIX 2026-06-14 BMRD] 同时调用 compute_by_semantics,
        修复 bug: 导出 relationship 时 category_label/category_type 字段为空
        (因为 computed_by: hierarchy_scope 字段在 collect_computed_columns 路径中不计算,
        需要单独走 compute_by_semantics)
        """
        from meta.services.computation_service import computation_service

        # 1. 计算 ui_view_config + rules 中的 computed 字段 (如 child_count)
        computed_cols = computation_service.collect_computed_columns(meta_obj)

        if computed_cols:
            computation_service.compute_batch(self.data_source, meta_obj.id, data, computed_cols)

        # 2. [FIX 2026-06-14 BMRD] 计算 semantics.computed_by 字段 (如 hierarchy_scope)
        # 与 query_service.search() 路径保持一致
        try:
            computation_service.compute_by_semantics(meta_obj.id, data, self.data_source)
        except Exception as e:
            logger = __import__('logging').getLogger(__name__)
            logger.warning(
                f"[Export] compute_by_semantics failed for {meta_obj.id}: {e}"
            )

    def _compute_hierarchy_scope_for_export(self, meta_obj, data):
        """[NEW 2026-06-16 BMRD] 为导出数据计算 hierarchy_scope 虚拟字段 (category_label / category_type)

        复刻 query_service._compute_hierarchy_scope_for_export 的逻辑.
        之前 import_export 路径没调用 compute_by_semantics, 导致 category_label 在此路径上为 None,
        Excel 导出后该列永远是空.
        """
        if not data:
            return data
        try:
            from meta.services.computation_service import computation_service
            computation_service.compute_by_semantics(meta_obj.id, data, self.data_source)
        except Exception as e:
            logger = __import__('logging').getLogger(__name__)
            logger.warning(f"[Export] compute_by_semantics failed: {e}")
        return data

    def _ensure_hierarchy_scope_computed(self, object_type: str, data: list) -> list:
        """[FIX 2026-06-14 BMRD] 确保 hierarchy_scope 虚拟字段已计算

        _query_association_with_hierarchy_filters / _query_association_by_version /
        _query_association_by_level 是 direct SQL 路径, 不走 search() 因此不调用
        compute_by_semantics. 此方法显式调用, 使 category_label/category_type
        在导出数据中非空.

        [SSOT 2026-06-14] query_service.search() 内部已包含此逻辑,
        本方法保证 direct SQL 路径也具备同样能力.
        """
        if not data:
            return data
        try:
            from meta.services.computation_service import computation_service
            computation_service.compute_by_semantics(object_type, data, self.data_source)
        except Exception as e:
            logger = __import__('logging').getLogger(__name__)
            logger.warning(f"[Export] compute_by_semantics failed for {object_type}: {e}")
        return data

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

    def _build_parent_fk_columns(self, meta_obj, mode: str = 'update'):
        """统一的 parent FK 列定义（SSOT）

        沿 meta_obj.parent_object 链向上追溯，生成 (编码, 名称) 列定义。

        [FR-009] 使用 _iter_parent_chain 替代 inline while 循环。
        [NEW v1.2.3 2026-06-17] 增加 mode 参数，区分 create/update 场景
        - mode='create': 模板可填父对象编码（适用于批量新增/重新分类）
        - mode='update'（默认）: 父对象编码只读（运行时保护 FK 引用/审计链）
        - parent_key_template_editable='always' 强制 parent_key 列可填（无视 mode）
        - parent_key_template_editable='create_only' 在 mode='create' 时可填
        - parent_key_template_editable='never' 始终只读

        返回 list[dict]，每个 dict 包含：
        - parent_obj: 父对象的 MetaObject
        - parent_fk_field_id: 例如 "product_id" / "domain_id"（用于从子数据取 parent_id）
        - kind: '编码' | '名称'
        - lookup_field: 'code' | 'name'（用于从父表取显示值）
        - header_name: 如 "产品线编码" / "产品线名称"
        - classification: 'parent_key'（最近一级可填写的 FK）| 'readonly'
        - is_first_parent: True 表示最近的父对象
        - readonly_always: 父对象的 FK 字段是否声明 readonly_always

        设计要点：
        - 第一个非 context_field 的父对象编码列标记为 'parent_key'（可填写），
          其他编码列 + 所有名称列标记为 'readonly'
        - 遇到 context_field 字段时停止向上追溯（上下文边界，之外通过导入界面选择）
        """
        columns = []
        is_first_parent = True

        for current_obj, parent_obj, parent_fk_field_id, is_context_boundary in \
                self._iter_parent_chain(meta_obj, stop_at_context_field=True):
            if is_context_boundary:
                break

            parent_key_field = current_obj.get_field(parent_fk_field_id)
            readonly_always = parent_key_field and getattr(
                parent_key_field.semantics, 'readonly_always', False
            )

            # [NEW v1.2.3 2026-06-17] 优先看 parent_key_template_editable
            # [FIX 2026-06-23] parent_key_template_editable 默认是 "" (空字符串), not None
            # 需要把空字符串也当作"未设置"，走 fallback 逻辑
            template_editable = parent_key_field and getattr(
                parent_key_field.semantics, 'parent_key_template_editable', ''
            )
            is_template_editable = False
            if template_editable == 'always':
                is_template_editable = True
            elif template_editable == 'create_only' and mode == 'create':
                is_template_editable = True
            elif template_editable == 'never':
                is_template_editable = False
            elif template_editable in ('', None):
                # [FIX 2026-06-23] 同时处理 "" 和 None 两种未设置情况
                # fallback: 旧的 readonly_always 逻辑（保持向后兼容）
                is_template_editable = (is_first_parent and parent_key_field and not readonly_always)

            # 编码列：可填写（parent_key）或只读（readonly）
            code_classification = 'parent_key' if is_template_editable else 'readonly'
            columns.append({
                'parent_obj': parent_obj,
                'parent_fk_field_id': parent_fk_field_id,
                'kind': '编码',
                'lookup_field': 'code',
                'header_name': "{0}编码".format(parent_obj.name),
                'classification': code_classification,
                'is_first_parent': is_first_parent,
                'readonly_always': readonly_always,
            })
            # 名称列：始终只读
            columns.append({
                'parent_obj': parent_obj,
                'parent_fk_field_id': parent_fk_field_id,
                'kind': '名称',
                'lookup_field': 'name',
                'header_name': "{0}名称".format(parent_obj.name),
                'classification': 'readonly',
                'is_first_parent': is_first_parent,
                'readonly_always': True,
            })

            is_first_parent = False

        return columns

    def _query_parent_fk_value_maps(self, data, parent_fk_columns):
        """根据 parent_fk_columns 预查询父对象编码/名称映射

        用法：先用 _build_parent_fk_columns(meta_obj) 获取列定义，
        然后用本方法批量预查询所有需要的父对象 code/name 映射。

        Args:
            data: 子对象数据列表
            parent_fk_columns: _build_parent_fk_columns 返回的列定义列表

        Returns:
            dict[列索引 -> dict[parent_id -> value]]
            例如：{0: {1: 'TEST15', 2: 'TEST14'}, 1: {1: '产品A', 2: '产品B'}}
            列索引 0 对应"产品线编码"，列索引 1 对应"产品线名称"
        """
        value_maps = {}
        for col_idx, col_def in enumerate(parent_fk_columns):
            parent_obj = col_def['parent_obj']
            parent_fk_field_id = col_def['parent_fk_field_id']
            lookup_field = col_def['lookup_field']

            # 收集所有出现的 parent ID
            parent_ids = list({
                r.get(parent_fk_field_id)
                for r in data
                if r.get(parent_fk_field_id) is not None
            })
            if not parent_ids:
                value_maps[col_idx] = {}
                continue

            try:
                placeholders = ','.join(['?'] * len(parent_ids))
                sql = "SELECT id, {0} FROM {1} WHERE id IN ({2})".format(
                    lookup_field, parent_obj.table_name, placeholders
                )
                sql, sql_params = apply_tenant_scope(
                    sql, list(parent_ids), parent_obj.table_name,
                    data_source=self.data_source)
                cursor = self.data_source.execute(sql, tuple(sql_params))
                value_maps[col_idx] = {row[0]: row[1] for row in cursor.fetchall()}
            except Exception as e:
                logger.warning(
                    f"[Export] 查询父对象 {parent_obj.id}.{lookup_field} 失败: {e}"
                )
                value_maps[col_idx] = {}

        return value_maps

    def _get_cascade_object_types(self, object_type: str) -> List[str]:
        """获取级联导出的对象类型列表
        
        级联导出包含：
        1. 当前对象的所有父对象（向上追溯）
        2. 当前对象的所有子对象（向下追溯）
        3. 如果包含业务对象，则自动包含关系对象
        
        这样可以导出完整的层级数据。
        """
        result = set()
        result.add(object_type)
        
        parent_types = self._get_parent_object_types(object_type)
        result.update(parent_types)
        
        child_types = self._get_child_object_types(object_type)
        result.update(child_types)
        
        result.update(self._get_association_bound_types(result))
        
        return list(result)
    
    def _get_parent_object_types(self, object_type: str) -> set:
        """向上获取所有父对象类型"""
        result = set()
        current_type = object_type
        
        while current_type:
            obj = registry.get(current_type)
            if obj and obj.parent_object:
                parent_obj = registry.get(obj.parent_object)
                if parent_obj:
                    result.add(obj.parent_object)
                    current_type = obj.parent_object
                else:
                    break
            else:
                break
        
        return result
    
    def _get_child_object_types(self, object_type: str) -> set:
        """向下获取所有子对象类型"""
        result = set()
        
        for obj_id in registry.list_objects():
            obj = registry.get(obj_id)
            if obj and obj.parent_object == object_type:
                result.add(obj_id)
                result.update(self._get_child_object_types(obj_id))
        
        return result

    def _sort_by_hierarchy(self, object_types: List[str]) -> List[str]:
        """按层级排序（父对象在前，子对象在后）

        [FR-008] 委托到 HierarchyConfigLoader.sort_by_hierarchy，
        统一 4 个导出/导入入口的排序逻辑。
        """
        from meta.services.cascade_service import HierarchyConfigLoader
        return HierarchyConfigLoader.sort_by_hierarchy(object_types)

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

    def _enrich_export_filters(self, filters: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """[FIX 2026-07-02] 补全层级 filter, 确保层级链完整.

        场景: 用户在树形选择器中同时选了 SP(子领域) 和 PUM(服务模块, 属 MM 子领域).
        前端 exportFilters 生成的 filter:
            {domain_id: [MFG], sub_domain_id: [SP], service_module_id: [PUM, ...]}
        sub_domain_id 只有 SP, 不含 MM(PUM 的父级).
        导致:
        - 子领域 sheet 只有 SP, 缺失 MM
        - 业务对象查询被 sub_domain_id IN (SP) 过滤, 排除了 PUM(MM) 下的 BO

        修复: 从 service_module_id 反推 sub_domain_id, 从 sub_domain_id 反推 domain_id,
        合并到 filter 中. 补全后 sub_domain_id=[SP, MM], domain_id=[MFG, SCM].

        [FIX 2026-07-02 v2] 修正 key 名: subdomain_id -> sub_domain_id
        原因: hierarchies.yaml 中 filter_param='sub_domain_id'(有下划线),
        前端也使用 sub_domain_id. 之前用 subdomain_id(无下划线) 导致
        resolve_conditions 无法识别, sub_domain_id 未被补全.
        """
        if not filters:
            return filters

        enriched = dict(filters)
        logger.info(f"[EnrichFilters] 输入 filters: {enriched}")

        try:
            sm_ids = enriched.get('service_module_id')
            if sm_ids:
                ids_list = list(sm_ids) if isinstance(sm_ids, (list, tuple, set)) else [sm_ids]
                result = self.query_service.search(SearchRequest(
                    object_type='service_module',
                    conditions=[QueryCondition(field='id', operator=QueryOperator.IN, values=ids_list)],
                    page=1, page_size=len(ids_list),
                ))
                sd_ids_from_sm = set()
                for r in (result.data or []):
                    sd_id = r.get('sub_domain_id')
                    if sd_id is not None:
                        sd_ids_from_sm.add(sd_id)

                logger.info(f"[EnrichFilters] service_module -> sub_domain_id: {sd_ids_from_sm}")
                if sd_ids_from_sm:
                    existing_sd = enriched.get('sub_domain_id')
                    existing_set = set(existing_sd) if existing_sd else set()
                    merged = existing_set | sd_ids_from_sm
                    enriched['sub_domain_id'] = list(merged)

            sd_ids = enriched.get('sub_domain_id')
            if sd_ids:
                ids_list = list(sd_ids) if isinstance(sd_ids, (list, tuple, set)) else [sd_ids]
                result = self.query_service.search(SearchRequest(
                    object_type='sub_domain',
                    conditions=[QueryCondition(field='id', operator=QueryOperator.IN, values=ids_list)],
                    page=1, page_size=len(ids_list),
                ))
                d_ids_from_sd = set()
                for r in (result.data or []):
                    d_id = r.get('domain_id')
                    if d_id is not None:
                        d_ids_from_sd.add(d_id)

                logger.info(f"[EnrichFilters] sub_domain -> domain_id: {d_ids_from_sd}")
                if d_ids_from_sd:
                    existing_d = enriched.get('domain_id')
                    existing_set = set(existing_d) if existing_d else set()
                    merged = existing_set | d_ids_from_sd
                    enriched['domain_id'] = list(merged)
        except Exception as e:
            logger.warning(f"[EnrichFilters] 补全层级 filter 失败: {e}")

        logger.info(f"[EnrichFilters] 输出 filters: {enriched}")
        return enriched

    def _query_with_hierarchy(self, object_type: str, filters: Optional[Dict[str, Any]],
                              options: Optional[Dict[str, Any]], sort_by: str = None, 
                              sort_order: str = 'asc',
                              page: int = None, page_size: int = None) -> List[Dict[str, Any]]:
        """查询数据并添加层级信息
        
        使用与列表查询相同的 resolve_conditions 方法，确保导出和列表数据一致性
        
        Args:
            object_type: 对象类型
            filters: 筛选条件
            options: 导出选项
            sort_by: 排序字段
            sort_order: 排序方向 (asc/desc)
            page: 页码（分页导出时使用，优先级高于 MAX_EXPORT_LIMIT）
            page_size: 每页数量（分页导出时使用）
        """
        conditions = []
        normalized_filters = {}
        if filters:
            # 防御性规范化：version_id / product_id 等上下文字段应为标量
            normalized_filters = {
                key: self._normalize_scalar_id(value) if key in ('version_id', 'product_id') else value
                for key, value in filters.items()
            }
            # [FIX 2026-07-02 v3] 命名空间隔离: 多 sheet 导出共用一个 filters,
            #   实体 sheet 不能用同一个 id__in (关系 sheet 的 id__in 是关系 ID).
            #   前端 exportFilters 现在输出:
            #     - ${objectType}_id__in: 实体 ID (各类型用自己的 key, 不覆盖)
            #     - relation_id__in: 关系 ID (只在 association sheet 识别)
            #     - id__in: 兼容旧版, 但仅用于当前 sheet 正好匹配 object_type 时
            #   把当前 sheet 的 entity_id__in 映射回 id__in 让 resolve_conditions 识别.
            #
            #   [FIX 2026-07-02 v3] 同时处理 FK 回退字段的命名空间:
            #     前端 buildHierarchyFilterParams 输出 FK 字段如 service_module_id__in (通用 key),
            #     这对所有 sheet 都生效. 但同一 filter 里的 service_module_id__in 应该是
            #     "service_module 这个类型的 id 列表" (来自 scope), 而不是 "当前 sheet 的 service_module_id FK 列表".
            #     多 sheet 共用同一个 FK 字段语义是 OK 的, 但不能和实体的 id__in 混淆.
            if not self._is_association_type(object_type):
                # 实体 sheet: 把当前 type 对应的 entity_id__in 映射回 id__in
                entity_id_key = f'{object_type}_id__in'
                if entity_id_key in normalized_filters:
                    normalized_filters['id__in'] = normalized_filters.pop(entity_id_key)
            else:
                # association sheet: 移除 entity_id__in (与关系 sheet 无关), 只保留关系过滤
                # 关系 sheet 不需要 entity_id__in (这是其他 sheet 的精确 ID)
                entity_id_keys_to_remove = [k for k in normalized_filters if k.endswith('_id__in') and k != 'relation_id__in']
                for k in entity_id_keys_to_remove:
                    normalized_filters.pop(k, None)

            args_dict = {}
            for key, value in normalized_filters.items():
                if isinstance(value, list):
                    args_dict[key] = [str(v) for v in value]
                else:
                    args_dict[key] = [str(value)] if value is not None else []

            conditions = self.hierarchy_filter.resolve_conditions(object_type, args_dict)
            print(f"[Export DEBUG] {object_type} conditions from filters {normalized_filters}: {conditions}")

        if self._is_association_type(object_type) and filters:
            print(f"[Export DEBUG] association_type detected, calling _query_association_with_hierarchy_filters for {object_type}")
            result = self._query_association_with_hierarchy_filters(object_type, normalized_filters)
            print(f"[Export DEBUG] _query_association_with_hierarchy_filters returned {len(result)} records")
            return result

        print(f"[Export DEBUG] NOT association_type: {object_type}, is_association={self._is_association_type(object_type)}, has_filters={bool(filters)}")

        MAX_EXPORT_LIMIT = self._get_export_limit(object_type)

        if page is not None and page_size is not None:
            actual_page = page
            actual_page_size = page_size
            print(f"[Export] 使用分页参数: page={actual_page}, page_size={actual_page_size}")
        else:
            actual_page = 1
            actual_page_size = MAX_EXPORT_LIMIT
            print(f"[Export] 开始查询 {object_type}，限制最大 {actual_page_size} 条")

        search_request = SearchRequest(
            object_type=object_type,
            conditions=conditions,
            page=actual_page,
            page_size=actual_page_size,
            sort_by=sort_by or '',
            sort_order=sort_order or 'asc',
        )

        search_result = self.query_service.search(search_request)
        data = search_result.data or []

        print(f"[Export] 查询完成，获取 {len(data)} 条数据")

        # [FIX BUG-V014 2026-06-26 (no-op)] owner exception 修补
        # 实际验证: TEST333 角色 5433 (limited) + 5970 (owner), dim scope 已通过 owner role 覆盖
        # 460 个 domain 都能被搜到, 无需修补
        # 保留代码以便未来 dim scope 不含 owner role 时使用
        # try:
        #     owner_extra_data = self._query_owner_exception_extra(...)
        #     ...
        # except Exception as e:
        #     print(f"[Export BUG-V014] owner exception extra query failed: {e}")

        data = self._inject_hierarchy_info(data, object_type, filters, options)

        print(f"[Export 层级信息注入完成")

        return data

    def _query_association_with_hierarchy_filters(self, object_type: str,
                                                     filters: Dict[str, Any]) -> List[Dict[str, Any]]:
        """配置驱动的 association 层级过滤查询

        从 hierarchies.yaml 的 association_filter_config 读取配置，
        按优先级（从细粒度到粗粒度）匹配过滤器，使用通用 SQL 查询 + 回退机制。

        支持任意 association 类型和任意层级结构，无需硬编码。
        """
        from meta.services.config_driven_hierarchy_filter import HierarchyConfigLoader

        filter_config = HierarchyConfigLoader.get_association_filter_config(object_type)
        if not filter_config:
            return []

        meta_obj = registry.get(object_type)
        table_name = meta_obj.table_name if meta_obj else object_type + 's'
        version_id = self._normalize_scalar_id(filters.get('version_id'))
        relation_codes = filters.get('relation_codes', [])
        if not isinstance(relation_codes, list):
            relation_codes = [relation_codes] if relation_codes else []

        # [FIX 2026-07-02] 优先支持 id__in 精确ID过滤 (与 UI 列表对齐)
        #   背景: UI 表格通过 scopeSource.selectedRelationIds 拿到精确关系ID列表,
        #   通过 id__in=<逗号串或数组> 传给后端; 但 _query_association_with_hierarchy_filters
        #   之前只识别 level_ids (子领域/服务模块/业务对象), 忽略 id__in, 导致 UI 显示 168 条
        #   而导出返回 216 条 (误用 relation_codes 反查匹配更多记录).
        #   修复: 在最前面处理 id__in, 直接按精确ID查询, 跳过 level 层级反查.
        # [FIX 2026-07-02 v2] 兼容 relation_id__in: 多 sheet 导出场景下,
        #   实体 sheet 的 id__in = 实体 ID, 关系 sheet 的 id__in = 关系 ID,
        #   两个语义不同但共用 filter 字段会互相覆盖. 前端把关系 ID 写到 relation_id__in
        #   避免污染实体 sheet. 这里同时识别 id__in 和 relation_id__in (兼容旧版).
        id_filter_raw = filters.get('relation_id__in') or filters.get('id__in') or filters.get('id')
        if id_filter_raw:
            # 支持 '1,2,3' (逗号字符串) 或 [1,2,3] (数组) 两种格式
            if isinstance(id_filter_raw, str):
                id_list = [int(x) for x in id_filter_raw.split(',') if x.strip().lstrip('-').isdigit()]
            elif isinstance(id_filter_raw, list):
                id_list = [self._normalize_scalar_id(v) for v in id_filter_raw if self._normalize_scalar_id(v) is not None]
            else:
                id_list = [id_filter_raw]
            if id_list:
                return self._query_association_by_id(
                    object_type, table_name, version_id, id_list, relation_codes
                )

        filter_levels = filter_config.get('hierarchy_filter_levels', [])

        for level_config in filter_levels:
            level_object = level_config.get('object')
            filter_key = level_object + '_id'
            level_ids = filters.get(filter_key, [])

            if not level_ids:
                continue
            if not isinstance(level_ids, list):
                level_ids = [level_ids]
            # 防御性拍平：确保 level_ids 内部元素不是列表
            level_ids = [
                self._normalize_scalar_id(v) for v in level_ids
                if self._normalize_scalar_id(v) is not None
            ]

            return self._query_association_by_level(
                object_type, table_name, version_id, level_ids,
                level_config, filter_config, relation_codes
            )

        if version_id:
            return self._query_association_by_version(object_type, table_name, version_id, relation_codes)

        return []

    def _query_association_by_id(self, object_type: str, table_name: str,
                                   version_id: Optional[int], id_list: List[int],
                                   relation_codes: List[str]) -> List[Dict[str, Any]]:
        """[FIX 2026-07-02] 按精确关系ID列表查询 association (支持 UI 表格 168 vs 导出对齐)

        与 _query_association_by_level 区别: 直接按 r.id IN (...) 过滤, 不经过子领域/服务模块反查,
        保证 UI 表格与导出共用同一份"精确ID"语义, 避免层级反查引入额外记录.
        """
        from meta.core.enrichment_engine import enrich_records

        if not id_list:
            return []

        # [FIX FR-001] 软删除过滤
        soft_delete_filter = ""
        meta_obj = registry.get(object_type)
        if meta_obj and any(f.id == 'is_deleted' for f in meta_obj.fields):
            soft_delete_filter = " AND (r.is_deleted IS NULL OR r.is_deleted = 0)"

        # [FIX FR-002] 数据权限过滤
        perm_filter_sql, perm_params = self._build_permission_filter(object_type, 'r')

        # 收集所有 WHERE 子句和参数, 在最后拼接, 避免 AND 顺序问题
        where_clauses = [f"r.id IN ({','.join(['?'] * len(id_list))})"]
        params = list(id_list)

        if version_id is not None:
            where_clauses.append("r.version_id = ?")
            params.append(version_id)

        if relation_codes:
            code_placeholders = ','.join(['?'] * len(relation_codes))
            where_clauses.append(f"r.relation_code IN ({code_placeholders})")
            params.extend(relation_codes)

        # perm_filter_sql 已包含 WHERE 关键字, 需拆出条件
        perm_where = perm_filter_sql.replace('WHERE', '').strip() if perm_filter_sql else ''
        if perm_where:
            where_clauses.append(f"({perm_where})")
        params.extend(perm_params)

        sql = f"""
            SELECT r.* FROM {table_name} r
            WHERE {' AND '.join(where_clauses)}
            {soft_delete_filter}
            ORDER BY r.id ASC
        """

        cursor = self.data_source.execute(sql, tuple(params))
        columns = [desc[0] for desc in cursor.description]
        data = [dict(zip(columns, row)) for row in cursor.fetchall()]

        # [FIX 2026-06-14 BMRD] direct SQL 路径 - 先计算 hierarchy_scope
        data = self._ensure_hierarchy_scope_computed(object_type, data)

        data = enrich_records(object_type, data)

        return data

    def _query_association_by_level(self, object_type: str, table_name: str,
                                      version_id: int, level_ids: List[int],
                                      level_config: Dict[str, Any],
                                      filter_config: Dict[str, Any],
                                      relation_codes: List[str]) -> List[Dict[str, Any]]:
        """通用层级关联查询：直接查 association 表的 source/target 列，无结果则回退到子级"""
        from meta.core.enrichment_engine import enrich_records

        if not level_ids:
            return []

        source_col = level_config.get('source_column')
        target_col = level_config.get('target_column')
        if not source_col or not target_col:
            return []

        placeholders = ','.join(['?'] * len(level_ids))
        # [FIX FR-001] 软删除过滤 + 默认排序
        soft_delete_filter = ""
        meta_obj = registry.get(object_type)
        if meta_obj and any(f.id == 'is_deleted' for f in meta_obj.fields):
            soft_delete_filter = " AND (r.is_deleted IS NULL OR r.is_deleted = 0)"

        # [FIX FR-002] 数据权限过滤
        perm_filter_sql, perm_params = self._build_permission_filter(object_type, 'r')

        sql = f"""
            SELECT r.* FROM {table_name} r
            WHERE r.version_id = ?
            AND (r.{source_col} IN ({placeholders}) OR r.{target_col} IN ({placeholders}))
            {soft_delete_filter}{perm_filter_sql}
            ORDER BY r.id ASC
        """
        params = [version_id, *level_ids, *level_ids] + perm_params

        if relation_codes:
            code_placeholders = ','.join(['?'] * len(relation_codes))
            sql += f" AND r.relation_code IN ({code_placeholders})"
            params.extend(relation_codes)

        cursor = self.data_source.execute(sql, tuple(params))
        columns = [desc[0] for desc in cursor.description]
        data = [dict(zip(columns, row)) for row in cursor.fetchall()]

        # [FIX 2026-06-14 BMRD] direct SQL 路径 - 先计算 hierarchy_scope
        data = self._ensure_hierarchy_scope_computed(object_type, data)

        if not data:
            fallback = level_config.get('fallback')
            if fallback:
                child_object = fallback.get('child_object')
                child_fk_field = fallback.get('child_fk_field')
                if child_object and child_fk_field:
                    child_level = self._get_table_name_for_object(child_object)
                    child_placeholders = ','.join(['?'] * len(level_ids))
                    child_sql = f"SELECT id FROM {child_level} WHERE {child_fk_field} IN ({child_placeholders})"
                    cursor2 = self.data_source.execute(child_sql, tuple(level_ids))
                    child_ids = [row[0] for row in cursor2.fetchall()]
                    if child_ids:
                        child_level_config = self._find_filter_level_config(
                            object_type, child_object
                        )
                        if child_level_config:
                            return self._query_association_by_level(
                                object_type, table_name, version_id, child_ids,
                                child_level_config, filter_config, relation_codes
                            )

        data = enrich_records(object_type, data)

        # [FIX 2026-06-14 BMRD] direct SQL 路径必须显式计算 hierarchy_scope
        return self._ensure_hierarchy_scope_computed(object_type, data)

    def _get_table_name_for_object(self, object_type: str) -> str:
        """获取对象类型对应的表名"""
        meta_obj = registry.get(object_type)
        if meta_obj and meta_obj.table_name:
            return meta_obj.table_name
        from meta.services.config_driven_hierarchy_filter import HierarchyConfigLoader
        level = HierarchyConfigLoader.get_level_by_object(object_type)
        return level.get('table_name', object_type + 's')

    def _find_filter_level_config(self, object_type: str, target_object: str) -> Optional[Dict[str, Any]]:
        """在 association_filter_config 中查找指定 object 的层级配置"""
        from meta.services.config_driven_hierarchy_filter import HierarchyConfigLoader
        filter_levels = HierarchyConfigLoader.get_association_filter_levels(object_type)
        for level in filter_levels:
            if level.get('object') == target_object:
                return level
        return None

    def _query_association_by_version(self, object_type: str, table_name: str,
                                        version_id: int,
                                        relation_codes: List[str]) -> List[Dict[str, Any]]:
        """按 version_id 查询 association 数据（无层级过滤时使用）"""
        from meta.core.enrichment_engine import enrich_records

        # [FIX FR-001] 软删除过滤 + 默认排序
        soft_delete_filter = ""
        meta_obj = registry.get(object_type)
        if meta_obj and any(f.id == 'is_deleted' for f in meta_obj.fields):
            soft_delete_filter = " AND (is_deleted IS NULL OR is_deleted = 0)"

        # [FIX FR-002] 数据权限过滤
        perm_filter_sql, perm_params = self._build_permission_filter(object_type)

        sql = f"SELECT * FROM {table_name} WHERE version_id = ?"
        params = [version_id]

        if relation_codes:
            code_placeholders = ','.join(['?'] * len(relation_codes))
            sql += f" AND relation_code IN ({code_placeholders})"
            params.extend(relation_codes)

        sql += soft_delete_filter + perm_filter_sql + " ORDER BY id ASC"
        params.extend(perm_params)

        cursor = self.data_source.execute(sql, tuple(params))
        columns = [desc[0] for desc in cursor.description]
        data = [dict(zip(columns, row)) for row in cursor.fetchall()]

        data = enrich_records(object_type, data)

        # [FIX 2026-06-14 BMRD] direct SQL 路径必须显式计算 hierarchy_scope,
        # 否则 category_label/category_type 在 export 时为 None
        return self._ensure_hierarchy_scope_computed(object_type, data)

    def _is_association_type(self, object_type: str) -> bool:
        """检查对象类型是否是 association 类型"""
        from meta.services.config_driven_hierarchy_filter import HierarchyConfigLoader
        level = HierarchyConfigLoader.get_level_by_object(object_type)
        return level.get('kind') == 'association'

    def _ensure_association_types_in_order(self, type_order: List[str]) -> List[str]:
        """确保 association 类型出现在 type_order 末尾

        从 hierarchies.yaml 的 levels 中查找 kind=association 的类型，
        自动追加到 type_order 末尾（如果尚未存在）。
        """
        from meta.services.config_driven_hierarchy_filter import HierarchyConfigLoader
        levels = HierarchyConfigLoader.get_levels()
        for level in levels:
            if level.get('kind') == 'association':
                obj = level.get('object')
                if obj and obj not in type_order:
                    type_order = type_order + [obj]
        return type_order

    def _get_export_limit(self, object_type: str) -> int:
        """获取导出数量限制

        优先从 meta_obj.import_export.max_export_limit 读取，
        默认 10000。
        """
        meta_obj = registry.get(object_type)
        if meta_obj and meta_obj.import_export:
            limit = getattr(meta_obj.import_export, 'max_export_limit', None)
            if limit:
                return limit
        return 10000

    def _build_type_labels(self) -> Dict[str, str]:
        """从 hierarchies.yaml 的 levels 配置构建类型标签映射"""
        from meta.services.config_driven_hierarchy_filter import HierarchyConfigLoader
        labels = {}
        levels = HierarchyConfigLoader.get_levels()
        for level in levels:
            obj = level.get('object')
            display_name = level.get('display_name', '')
            if obj and display_name:
                labels[obj] = display_name
        return labels

    def _build_full_data_sheets(self) -> set:
        """从 hierarchies.yaml 的 levels 配置构建需要完整数据的 sheet 集合

        entity 类型（kind=entity）的层级对象需要完整数据（可能被其他 sheet 引用）。
        """
        from meta.services.config_driven_hierarchy_filter import HierarchyConfigLoader
        sheets = set()
        levels = HierarchyConfigLoader.get_levels()
        for level in levels:
            if level.get('kind', 'entity') == 'entity':
                obj = level.get('object')
                table = level.get('table_name', '')
                if obj:
                    sheets.add(obj)
                    if table:
                        sheets.add(table)
        return sheets

    def _get_association_bound_types(self, existing_types: set) -> set:
        """获取与已有类型绑定的 association 类型

        从 hierarchies.yaml 的 levels 中查找 kind=association 的类型，
        如果其 source_entity 在 existing_types 中，则该 association 也应被包含。
        """
        from meta.services.config_driven_hierarchy_filter import HierarchyConfigLoader
        result = set()
        levels = HierarchyConfigLoader.get_levels()
        for level in levels:
            if level.get('kind') == 'association':
                source_entity = level.get('source_entity', '')
                if source_entity in existing_types:
                    result.add(level.get('object'))
        return result
    
    def _inject_hierarchy_info(self, data: List[Dict[str, Any]], object_type: str,
                               filters: Optional[Dict[str, Any]],
                               options: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:

        meta_obj = registry.get(object_type)

        # [perf-2026-06-30] Batch 预加载: 解决 _enrich_annotation_target /
        #   _enrich_relationship_record / _add_hierarchy_fields 的 N+1 问题.
        #   TTTTT000/V11: ~18887 annotation/relationship, 每条 ~1-2 次 SQL → 37000+ 查询
        #   优化后: 1-7 次批量 IN 查询替代 N 次单条查询.
        enrichment_cache = self._build_enrichment_cache(data, object_type, meta_obj)
        # [perf-2026-06-30] 设置实例变量供 _add_hierarchy_fields / _get_parent_record 使用
        self._current_enrichment_cache = enrichment_cache
        # [diag-2026-07-02] 统计 fallback 查询次数 (缓存未命中走 page_size=1)
        self._parent_fallback_count = 0
        import time as _time
        _t0 = _time.time()
        try:
            for i, record in enumerate(data):
                if i > 0 and i % 500 == 0:
                    logger.info(f"[HierProgress] {object_type} {i}/{len(data)} elapsed={_time.time()-_t0:.1f}s fallback={self._parent_fallback_count}")
                if options and options.get("include_hierarchy_path", True):
                    record["层级路径"] = self._build_hierarchy_path(record, meta_obj)

                self._add_hierarchy_fields(record, meta_obj, options, enrichment_cache)

                # [FIX 2026-06-24] annotation 是多态关联 (target_type/target_id),
                #   _add_hierarchy_fields 走 parent_object 链不适用 (annotation 无 parent_object),
                #   必须在这里特殊处理 target_code / target_name.
                if object_type == 'annotation':
                    self._enrich_annotation_target(record, enrichment_cache)

                if object_type == 'relationship':
                    self._enrich_relationship_record(record, enrichment_cache)
        finally:
            logger.info(f"[HierProgress] {object_type} DONE total={len(data)} elapsed={_time.time()-_t0:.1f}s fallback={self._parent_fallback_count}")
            self._current_enrichment_cache = None

        return data

    def _get_table_columns_set(self, table_name: str) -> set:
        """[perf-2026-07-02] 用 PRAGMA table_info 获取表的实际列名集合.

        versions 表没有 code 列 (业务键是 name), 其他层级表都有.
        用于链式预加载构建动态 SELECT, 避免硬编码 'id, code, name' 导致的
        "no such column: code" 错误.

        结果缓存到 self._table_columns_cache, 整个 export 流程只查一次 PRAGMA.
        """
        if not hasattr(self, '_table_columns_cache'):
            self._table_columns_cache = {}
        if table_name in self._table_columns_cache:
            return self._table_columns_cache[table_name]
        cols = set()
        try:
            rows = self.data_source.execute(
                f"PRAGMA table_info({table_name})"
            ).fetchall()
            for row in rows:
                # row: (cid, name, type, notnull, dflt_value, pk)
                if row and row[1]:
                    cols.add(row[1])
        except Exception as e:
            logger.debug(f"[TableCols] PRAGMA table_info({table_name}) 失败: {e}")
        self._table_columns_cache[table_name] = cols
        return cols

    def _build_enrichment_cache(self, data: List[Dict[str, Any]], object_type: str,
                                 meta_obj) -> Dict[str, Any]:
        """[perf-2026-06-30] 批量预加载 enrichment 所需的目标/层级数据.

        Returns:
            dict 含 4 个子缓存:
              - 'target_by_id': {(target_type, target_id): (code, name)}  (annotation 用)
              - 'bo_with_hierarchy': {bo_id: {id, code, name, sub_domain_name, domain_name}}
                                     (relationship source/target BO 用, 含 JOIN 层级)
              - 'parent_by_type_id': {(object_type, id): {id, code, name, ...}}
                                     (任何含父级字段的对象, _add_hierarchy_fields 用)
        """
        cache = {
            'target_by_id': {},
            'bo_with_hierarchy': {},
            'parent_by_type_id': {},
        }
        if not data:
            return cache

        try:
            from meta.services.permission_dimension_engine import RESOURCE_TABLE_MAP

            # === 1. annotation target 收集 ===
            if object_type == 'annotation':
                target_ids_by_type = {}
                for record in data:
                    ttype = record.get('target_type', '')
                    tid = record.get('target_id')
                    if ttype and tid is not None and RESOURCE_TABLE_MAP.get(ttype):
                        target_ids_by_type.setdefault(ttype, set()).add(tid)
                # 批量查
                for ttype, ids in target_ids_by_type.items():
                    try:
                        if ttype == 'relationship':
                            rows = self.data_source.execute(
                                f"SELECT id, relation_code, relation_desc, source_code, target_code "
                                f"FROM {RESOURCE_TABLE_MAP[ttype]} WHERE id IN ({','.join('?' * len(ids))})",
                                list(ids)
                            ).fetchall()
                            for row in rows:
                                code = row[1] or ''
                                name = row[2] or ' -> '.join(filter(None, [row[3], row[4]]))
                                cache['target_by_id'][(ttype, row[0])] = (code, name)
                        else:
                            rows = self.data_source.execute(
                                f"SELECT id, code, name FROM {RESOURCE_TABLE_MAP[ttype]} "
                                f"WHERE id IN ({','.join('?' * len(ids))})",
                                list(ids)
                            ).fetchall()
                            for row in rows:
                                cache['target_by_id'][(ttype, row[0])] = (row[1] or '', row[2] or '')
                    except Exception as e:
                        logger.debug(f"[EnrichmentCache] target 预加载 {ttype} 失败: {e}")

            # === 2. relationship BO (含层级 JOIN) 收集 ===
            if object_type == 'relationship':
                bo_ids = set()
                for record in data:
                    sid = record.get('source_bo_id')
                    tid = record.get('target_bo_id')
                    if sid:
                        bo_ids.add(sid)
                    if tid:
                        bo_ids.add(tid)
                if bo_ids:
                    # 动态构建 LEFT JOIN 链 (bo → sm → sd → d)
                    built = self._build_hierarchy_join_sql('business_object', list(bo_ids))
                    if built:
                        sql, sql_params = built
                        try:
                            rows = self.data_source.execute(
                                sql, tuple(sql_params)).fetchall()
                            for row in rows:
                                # SELECT 顺序: id, code, name, sm_name, sd_name, d_name
                                cache['bo_with_hierarchy'][row[0]] = {
                                    'id': row[0],
                                    'code': row[1] or '',
                                    'name': row[2] or '',
                                    'sub_domain_name': row[3] or '',
                                    'domain_name': row[4] or '',
                                }
                        except Exception as e:
                            logger.debug(f"[EnrichmentCache] BO 预加载失败: {e}")

            # === 3. _add_hierarchy_fields / _build_hierarchy_path 父级链收集 ===
            # [perf-2026-07-02] 链式批量预加载: 逐层向上收集 id 并批量查询,
            #   之前只在 parent_obj == 'version' 时 break, 且只从 data 收集 id,
            #   导致 BO 记录里只有 service_module_id, 上面的 sub_domain/domain/version/product
            #   全部走 page_size=1 查询 (3230 BO × 5 层 = 16150 次).
            # 现在改成链式: 先批量查 service_module (拿到 sub_domain_id), 再批量查 sub_domain,
            #   逐层向上, 每层 1 次批量 IN 查询, 5 层共 5 次查询.
            from meta.services.config_driven_hierarchy_filter import HierarchyConfigLoader
            levels = HierarchyConfigLoader.get_levels()
            object_to_level = {l.get('object'): l for l in levels if l.get('object')}
            chain = []  # [(parent_object, fk_field), ...]
            current = object_type
            while current:
                lvl = object_to_level.get(current, {})
                parent_obj = lvl.get('parent_object')
                if not parent_obj:
                    break
                fk = lvl.get('foreign_key_field')
                if not fk:
                    break
                chain.append((parent_obj, fk))
                current = parent_obj

            # 链式批量预加载: 逐层向上
            current_records = data
            logger.debug(f"[EnrichmentCache] object_type={object_type}, chain={chain}, data_keys={list(data[0].keys())[:15] if data else []}")
            for parent_obj, fk_field in chain:
                # 从当前层记录收集 parent_obj 的 id
                ids = set()
                for rec in current_records:
                    pid = rec.get(fk_field)
                    if pid:
                        ids.add(pid)
                logger.debug(f"[EnrichmentCache] chain step: parent_obj={parent_obj}, fk_field={fk_field}, ids_count={len(ids)}, current_records={len(current_records)}")
                if not ids:
                    break

                parent_level = object_to_level.get(parent_obj, {})
                parent_table = parent_level.get('table_name')
                # 这一层自身的 parent_fk (用于下一层上溯), 如 service_module 的 sub_domain_id
                parent_fk_field = parent_level.get('foreign_key_field')

                next_records = []
                if not parent_table:
                    # fallback: query_service
                    try:
                        result = self.query_service.search(SearchRequest(
                            object_type=parent_obj,
                            conditions=[QueryCondition(field="id", operator=QueryOperator.IN,
                                                       values=list(ids))],
                            page=1,
                            page_size=len(ids),
                        ))
                        next_records = result.data or []
                        for item in next_records:
                            cache['parent_by_type_id'][(parent_obj, item.get('id'))] = item
                    except Exception as e:
                        logger.debug(f"[EnrichmentCache] parent (fallback) {parent_obj} 预加载失败: {e}")
                        break
                else:
                    # [perf-2026-07-02] 动态构建 select_cols 适配实际表 schema.
                    #   versions 表没有 code 列 (业务键是 name), 硬编码 'id, code, name'
                    #   会触发 "no such column: code", 导致整层 fallback 到 page_size=1
                    #   查询 (3230 BO × 2 层 = 6460+ 次查询).
                    cols = self._get_table_columns_set(parent_table)
                    select_cols = ['id']
                    if 'code' in cols:
                        select_cols.append('code')
                    if 'name' in cols:
                        select_cols.append('name')
                    if parent_fk_field and parent_fk_field in cols and parent_fk_field not in select_cols:
                        select_cols.append(parent_fk_field)
                    col_index = {c: i for i, c in enumerate(select_cols)}

                    try:
                        sql = (
                            f"SELECT {', '.join(select_cols)} FROM {parent_table} "
                            f"WHERE id IN ({','.join('?' * len(ids))})"
                        )
                        rows = self.data_source.execute(sql, list(ids)).fetchall()
                        for row in rows:
                            rec = {'id': row[col_index['id']]}
                            if 'code' in col_index:
                                rec['code'] = row[col_index['code']] or ''
                            if 'name' in col_index:
                                rec['name'] = row[col_index['name']] or ''
                            if parent_fk_field and parent_fk_field in col_index:
                                rec[parent_fk_field] = row[col_index[parent_fk_field]]
                            cache['parent_by_type_id'][(parent_obj, rec['id'])] = rec
                            next_records.append(rec)
                    except Exception as e:
                        logger.warning(f"[EnrichmentCache] parent {parent_obj} 预加载失败: {e}, sql={sql if 'sql' in dir() else 'N/A'}")
                        break

                # 下一层的 current_records 是这一层返回的记录
                current_records = next_records

        except Exception as e:
            logger.warning(f"[EnrichmentCache] 构建缓存失败: {e}")

        logger.info(f"[EnrichmentCache] object_type={object_type}, records={len(data)}, "
                    f"target_cache={len(cache['target_by_id'])}, "
                    f"bo_cache={len(cache['bo_with_hierarchy'])}, "
                    f"parent_cache={len(cache['parent_by_type_id'])}")
        return cache

    def _build_hierarchy_join_sql(self, object_type: str, ids: list):
        """[perf-2026-06-30] 构建 BO + 层级链 LEFT JOIN SQL, 一次查所有 BO 及其层级.

        Returns ``(sql, params)`` 或 None (无法构建时)。LEFT JOIN 父表的
        租户谓词进 ON 子句，主表谓词进 WHERE。

        注意: meta.core.models.registry 可能未在测试/独立调用中加载, 所以
        本方法优先从 hierarchies.yaml 读 table_name, 失败时再 fallback 到 registry.
        """
        try:
            from meta.services.config_driven_hierarchy_filter import HierarchyConfigLoader
            levels = HierarchyConfigLoader.get_levels()
            object_to_level = {l.get('object'): l for l in levels if l.get('object')}
            # [FIX 2026-06-30] 优先用 yaml 的 table_name (registry 可能未加载)
            level = object_to_level.get(object_type, {})
            table_name = level.get('table_name')
            if not table_name:
                meta_obj = registry.get(object_type)
                if meta_obj:
                    table_name = meta_obj.table_name
            if not table_name:
                return None

            join_parts = []
            join_params = []
            select_parts = ["t0.id", "t0.code", "t0.name"]
            table_idx = 0
            current = object_type
            while current:
                level = object_to_level.get(current, {})
                parent_object = level.get('parent_object')
                if not parent_object or parent_object == 'version':
                    break
                parent_level = object_to_level.get(parent_object, {})
                parent_table = parent_level.get('table_name')
                fk_field = level.get('foreign_key_field')
                if not parent_table or not fk_field:
                    break
                table_idx += 1
                parent_alias = "t{0}".format(table_idx)
                child_alias = "t{0}".format(table_idx - 1)
                on_clause = "{0}.{1} = {2}.id".format(
                    child_alias, fk_field, parent_alias)
                scope_sql, scope_params = tenant_condition(
                    parent_table, self.data_source,
                    column_prefix=parent_alias + '.')
                if scope_sql:
                    on_clause += ' AND ' + scope_sql
                    join_params.extend(scope_params)
                join_parts.append(
                    "LEFT JOIN {0} {1} ON {2}".format(
                        parent_table, parent_alias, on_clause
                    )
                )
                name_key = parent_object + '_name'
                select_parts.append("{0}.name as {1}".format(parent_alias, name_key))
                current = parent_object

            where_sql = "t0.id IN ({0})".format(','.join('?' * len(ids)))
            base_sql, base_params = tenant_condition(
                table_name, self.data_source, column_prefix='t0.')
            if base_sql:
                where_sql += ' AND ' + base_sql
            sql = ("SELECT {0} FROM {1} t0 {2} "
                   "WHERE {3}").format(
                ', '.join(select_parts),
                table_name,
                ' '.join(join_parts),
                where_sql,
            )
            return sql, join_params + list(ids) + base_params
        except Exception:
            return None

    def _enrich_annotation_target(self, record: Dict[str, Any],
                                  enrichment_cache: Optional[Dict[str, Any]] = None):
        """[FIX 2026-06-24] 填充 annotation 的 target_code / target_name.

        annotation 是多态关联: target_type + target_id 指向 parent 对象.
        普通 _add_hierarchy_fields 走 meta_obj.parent_object 链, 对 annotation 无效
        (annotation 无 parent_object 字段). 这里直接查 parent 表填 target_code/target_name.

        使用 self.data_source 直接 SQL 查询, 绕过 query_service 的 RBAC 过滤
        (query_service 在 export 上下文可能过滤掉 target 记录, 导致 target_code 全空).

        [perf-2026-06-30] 支持 enrichment_cache 批量预加载, 避免 N+1.
        """
        target_type = record.get('target_type', '')
        target_id = record.get('target_id')
        if not target_type or not target_id:
            return

        # [perf-2026-06-30] 优先从缓存查
        if enrichment_cache is not None:
            cached = enrichment_cache.get('target_by_id', {}).get((target_type, target_id))
            if cached:
                target_code, target_name = cached
                if target_code:
                    record['target_code'] = target_code
                if target_name:
                    record['target_name'] = target_name
                return

        try:
            from meta.services.permission_dimension_engine import RESOURCE_TABLE_MAP
            table_name = RESOURCE_TABLE_MAP.get(target_type)
            if not table_name:
                return

            target_code = ''
            target_name = ''
            if target_type == 'relationship':
                row = self.data_source.execute(
                    f"SELECT relation_code, relation_desc, source_code, target_code FROM {table_name} WHERE id = ?",
                    [target_id]
                ).fetchone()
                if row:
                    target_code = row[0] or ''
                    target_name = row[1] or ' -> '.join(filter(None, [row[2], row[3]]))
            else:
                row = self.data_source.execute(
                    f"SELECT code, name FROM {table_name} WHERE id = ?",
                    [target_id]
                ).fetchone()
                if row:
                    target_code = row[0] or ''
                    target_name = row[1] or ''

            if target_code:
                record['target_code'] = target_code
            if target_name:
                record['target_name'] = target_name
        except Exception as e:
            logger.debug(f'[_enrich_annotation_target] failed for {target_type}({target_id}): {e}')

    def _build_hierarchy_path(self, record: Dict[str, Any], meta_obj: MetaObject) -> str:
        """构建层级路径"""
        parts = []
        current_obj = meta_obj
        current_record = record
        
        while current_obj:
            name = current_record.get("name") or current_record.get(current_obj.id + "_name") or ""
            if name:
                parts.insert(0, name)
            
            if current_obj.parent_object:
                parent_obj = registry.get(current_obj.parent_object)
                parent_id = current_record.get(current_obj.parent_object + "_id")
                if parent_obj and parent_id:
                    parent_record = self._get_parent_record(current_obj.parent_object, parent_id)
                    current_obj = parent_obj
                    current_record = parent_record
                else:
                    break
            else:
                break
        
        return "/".join(parts)

    @staticmethod
    def _normalize_scalar_id(value: Any) -> Any:
        """将可能是列表的标量 ID 规范化为单个标量值。

        前端某些场景会把单个 version_id / product_id 以数组形式下发
        （如 {"version_id": [764]}），直接绑定到 SQL 的 `= ?` 会报
        "Error binding parameter 1: type 'list' is not supported"。
        本方法在保留 None / 空值语义的前提下，取列表第一个元素。
        """
        if value is None:
            return None
        if isinstance(value, list):
            if not value:
                return None
            return value[0]
        return value

    def _get_product_version_info(self, filters: Optional[Dict[str, Any]]) -> tuple:
        """获取产品线和版本名称"""
        product_name = ""
        version_name = ""
        
        if not filters:
            return product_name, version_name
        
        version_id = self._normalize_scalar_id(filters.get("version_id"))
        if version_id:
            try:
                version_obj = registry.get("version")
                if version_obj:
                    search_request = SearchRequest(
                        object_type="version",
                        conditions=[QueryCondition(field="id", operator="eq", value=version_id)],
                        page=1,
                        page_size=1,
                    )
                    result = self.query_service.search(search_request)
                    if result.data:
                        version_data = result.data[0]
                        version_name = version_data.get("name", "")
                        product_id = version_data.get("product_id")
                        if product_id:
                            product_search = SearchRequest(
                                object_type="product",
                                conditions=[QueryCondition(field="id", operator="eq", value=product_id)],
                                page=1,
                                page_size=1,
                            )
                            product_result = self.query_service.search(product_search)
                            if product_result.data:
                                product_name = product_result.data[0].get("name", "")
            except Exception:
                pass
        
        return product_name, version_name

    def _get_product_version_codes(self, filters: Optional[Dict[str, Any]]) -> tuple:
        """根据 filters 中的 version_id 获取 product_code 和 version_code
        
        Args:
            filters: 包含 version_id 的过滤条件
            
        Returns:
            tuple: (product_code, version_code)
        """
        if not filters:
            return ('', '')
        
        version_id = self._normalize_scalar_id(filters.get('version_id'))
        if not version_id:
            return ('', '')

        try:
            query = """
                SELECT p.code as product_code, v.name as version_code
                FROM versions v
                LEFT JOIN products p ON v.product_id = p.id
                WHERE v.id = ?
                LIMIT 1
            """
            cursor = self.data_source.execute(query, (version_id,))
            row = cursor.fetchone()
            if row:
                return (row[0] or '', row[1] or '')
        except Exception as e:
            logger.warning(f"Failed to get product/version codes: {e}")
        
        return ('', '')

    def _collect_child_object_types(self, selected_types: List[str],
                                     options: Optional[Dict[str, Any]] = None) -> Dict[str, List[str]]:
        """从 child_sections 配置收集子对象类型及其父对象映射

        扫描每个选中类型的 ui_view_config.child_sections 配置，
        收集所有 child_object 类型并记录父对象映射。

        [FIX v1.2.36 BUG-V027 2026-06-27] 自动包含 polymorphic children:
          - annotation (target_type/target_id) 自动跟随所有 parent 类型
          - 之前必须每个 yaml 的 child_sections 显式声明 child_object: annotation,
            但 yaml 历史从未声明, 导致导出丢失"备注信息" sheet
          - 现在扫描所有 selected_types 时, 自动追加 annotation 作为 child

        [BUG-FIX 2026-07-03] annotation 自动追加可被 options.include_annotations=false 关闭
          - 之前是 hard-code 永远追加, 即使 single mode (导出无 version_id 单对象)
            也会带出"备注信息" sheet, 与用户预期不符
          - 修复后: caller (如 ExportDialog) 可在 options 显式传 include_annotations=false
            关闭这个行为; 默认仍为 True 保持 BUG-V027 修复效果

        Args:
            selected_types: 选中的对象类型列表
            options: 导出选项, 用于控制 include_annotations / include_child_objects

        Returns:
            Dict[str, List[str]]: {child_object_type: [parent_type_1, parent_type_2, ...]}
        """
        from meta.core.models import registry

        options = options or {}
        # [BUG-FIX 2026-07-03] 默认 True 保持向后兼容, 但 caller 可通过 options 关闭
        include_annotations = options.get("include_child_objects",
                                          options.get("include_annotations", True))

        child_parent_map = {}
        for obj_type in selected_types:
            meta_obj = registry.get(obj_type)
            if not meta_obj:
                continue
            child_sections = getattr(meta_obj.ui_view_config, 'child_sections', [])
            for section in child_sections:
                child_type = section.get('child_object')
                if child_type:
                    # [BUG-FIX 2026-07-03] annotation 即使 yaml 显式声明 (如 domain.yaml L234-235)
                    #   也走 include_annotations 守卫. 之前: yaml 显式声明会绕过此守卫,
                    #   导致 single/multi 模式无法关闭 annotation 自动追加.
                    if child_type == 'annotation' and not include_annotations:
                        continue
                    if child_type not in child_parent_map:
                        child_parent_map[child_type] = []
                    if obj_type not in child_parent_map[child_type]:
                        child_parent_map[child_type].append(obj_type)

            # [FIX v1.2.36 BUG-V027] 自动追加 polymorphic child: annotation
            # [BUG-FIX 2026-07-03] 仅在 include_annotations=True 时追加
            # annotation 通过 target_type+target_id 多态关联到所有 parent 对象
            # yaml 显式配置不是必需的 (避免每个 yaml 都加同样的 child_sections)
            if include_annotations:
                annotation_meta = registry.get('annotation')
                if annotation_meta and 'annotation' not in child_parent_map:
                    child_parent_map['annotation'] = []
                if annotation_meta and obj_type not in child_parent_map.get('annotation', []):
                    child_parent_map.setdefault('annotation', []).append(obj_type)

        return child_parent_map

    def _query_child_object(self, child_type: str, parent_types: List[str],
                            filters: Optional[Dict[str, Any]] = None,
                            parent_record_ids_by_type: Optional[Dict[str, set]] = None) -> List[Dict[str, Any]]:
        """通用子对象查询

        自动判断关联类型：
        - 多态关联（annotation）：通过 associations 的 polymorphic_type_field 查询
        - 直接 FK 关联（enum_value、version 等）：通过子对象 parent_object 字段反查父对象数据

        Args:
            child_type: 子对象类型 ID（如 'annotation', 'enum_value', 'version'）
            parent_types: 父对象类型 ID 列表
            filters: 导出过滤条件
            parent_record_ids_by_type: 各父对象类型实际查询到的记录 id 集合,
                用于 annotation 按 target_id 过滤 (避免导出选中范围外的备注)

        Returns:
            List[Dict]: 增强后的子对象数据列表
        """
        from meta.core.models import registry

        child_meta = registry.get(child_type)
        if not child_meta:
            return []

        if child_type == 'annotation':
            return self._query_annotations_impl(parent_types, filters, parent_record_ids_by_type)

        parent_object = getattr(child_meta, 'parent_object', None)
        if parent_object and parent_object in parent_types:
            return self._query_direct_fk_child(child_type, child_meta, parent_object, filters)

        return []

    def _classify_field(self, field) -> str:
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

        if getattr(field.semantics, 'business_key', False):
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
            0 if getattr(f.semantics, 'business_key', False) else 1,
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
            f.id: self._classify_field(f) for f in export_fields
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
                if getattr(f.semantics, 'business_key', False):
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
                cell.border = ds.THIN_BORDER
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
                cell.border = ds.THIN_BORDER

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
                cell.border = ds.THIN_BORDER
                # 与主导出保持一致：parent_key 用 BUSINESS_KEY_FILL（浅绿色），readonly 用 READONLY_FILL（灰色）
                if col_def['classification'] == 'parent_key':
                    cell.fill = ds.BUSINESS_KEY_FILL
                else:
                    cell.fill = ds.READONLY_FILL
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
                cell.border = ds.THIN_BORDER
                cell.alignment = Alignment(horizontal="center")

                for col_idx, field_id in enumerate(field_ids):
                    actual_col = col_idx + 1 + col_offset
                    cell = ws.cell(row=row_idx, column=actual_col, value="")
                    cell.border = ds.THIN_BORDER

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
        if classification == 'parent_key':
            cell.fill = ExcelDesignSystem.BUSINESS_KEY_FILL
        elif classification == 'fk_display_code':
            # [NEW 2026-06-16 BMRD] FK 编码显示字段 - 浅绿色 (与 parent_key 同色, 表示"自动带出")
            cell.fill = ExcelDesignSystem.BUSINESS_KEY_FILL
        elif classification == 'auto_or_manual_code':
            # [NEW v1.1 2026-06-11] 自动/可手动模式底色（浅蓝）
            cell.fill = ExcelDesignSystem.AUTO_GEN_OR_MANUAL_FILL
        elif classification == 'create_required':
            cell.fill = ExcelDesignSystem.REQUIRED_FILL
        elif classification == 'readonly':
            cell.fill = ExcelDesignSystem.READONLY_FILL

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

    def _build_permission_filter(self, object_type: str, table_alias: str = '') -> tuple:
        """[FIX v1.2.50 2026-06-22] 构建数据权限过滤 SQL 片段

        复用 query_service._apply_data_permission 的逻辑 (dim scope 优先 + data_permissions fallback)。
        历史 v1.2.49 之前只走 data_permissions 表, 漏掉 dim scope (e.g. relationship
        跨域 source/target 端权限), 导致 export relationship 时 30 条 vs 列表 9 条
        (TEST333 清理了 auto_generated data_permissions 后, dim scope 仍是主要权限来源)。

        [FIX BUG-V014 2026-06-26] 加 owner exception
          - 旧: dim scope 限定 product_id=475, 永远不覆盖 owner
          - 新: OR 上 owner_id = user_id 条件
          - 案例: TEST333 导出 17 个 product 私有 owner=自己, 旧只导出 1 个 public

        优先级 (与 query_service._apply_data_permission 一致):
          1. is_admin → 直接放行
          2. thread-local user (async export) > g.current_user (sync export)
          3. DimensionScopeEngine 派生 dim scope (优先, 与列表接口行为一致)
          4. data_permissions 表 allowed_ids (fallback)
          5. [BUG-V014] owner exception: user 是 owner 时也允许 (无论 dim scope)
        """
        prefix = f"{table_alias}." if table_alias else ""

        try:
            from meta.services.auth_middleware import get_current_user, is_admin
            from meta.services.data_permission_service import DataPermissionService

            # [FIX v1.2.50 2026-06-22] 优先级: thread-local user (async) > g.current_user (sync)
            #   async 导出时 flask.g 不可用, 必须从 thread-local 拿
            user = None
            try:
                from meta.services.query_service import _get_thread_user, _get_thread_user_id
                user = _get_thread_user()
                thread_uid = _get_thread_user_id()
            except Exception:
                thread_uid = None
            if not user:
                user = get_current_user()
                if user:
                    thread_uid = user.get('user_id')

            if not user or is_admin(user):
                return "", []

            user_id = user.get('user_id') or thread_uid
            if not user_id:
                return "", []

            # [FIX v1.2.50 2026-06-22] Step 1: 尝试 dim scope (复用 query_service._try_apply_dimension_scope 逻辑)
            #   关键: relationship 的 dim scope 表达式形如
            #   "source_bo_id IN (SELECT ...) OR target_bo_id IN (SELECT ...)"
            #   必须把 dim scope 条件拼到 SQL 中, 而不是只查 data_permissions 表
            dim_scope_applied = False  # [FIX BUG-V020 2026-06-27] 是否走了 dim scope 主路径
            try:
                from meta.services.dimension_scope_engine import DimensionScopeEngine
                from meta.core.interceptors.data_permission_interceptor import DataPermissionInterceptor
                from meta.services.query_service import _thread_local

                effective_user_id = getattr(_thread_local, 'user_id', None) or user_id
                cursor = self.data_source.execute(
                    """SELECT DISTINCT gr.permission_set_id
                       FROM org_permission_sets gr
                       JOIN org_members ugm ON gr.org_id = ugm.org_id
                       WHERE ugm.user_id = ?""",
                    [effective_user_id]
                )
                role_ids = [row[0] for row in cursor.fetchall()]

                if role_ids:
                    engine = DimensionScopeEngine(self.data_source)
                    per_role_conds = []
                    # [V2.2 2026-07-22] Spec 08: 新结构 + wildcard 处理
                    #   任一 role 的 object_type wildcard-only → 全可见 → 不应用 dim scope 过滤
                    from meta.services.dimension_scope_engine import (
                        _dim_has_any_values as _has_any,
                        _dim_is_wildcard as _is_wc,
                        _dim_exclude_values as _exclude_of,
                    )
                    for permission_set_id in role_ids:
                        try:
                            expanded = engine.expand_dimension_values(permission_set_id)
                            dim_data = expanded.get(object_type)
                            # wildcard-only (无 exclude) → 全可见 → 跳过 dim scope 过滤
                            if _has_any(dim_data) and _is_wc(dim_data) and not _exclude_of(dim_data):
                                logger.info(
                                    f"[_build_permission_filter] user={effective_user_id} role={permission_set_id} "
                                    f"object_type={object_type} wildcard-only → 全可见, 跳过 dim scope"
                                )
                                return "", []  # 不应用 dim scope 过滤
                            data_conditions = engine.derive_data_conditions(permission_set_id)
                            cond_expr = data_conditions.get(object_type)
                            if not cond_expr:
                                continue
                            conds = DataPermissionInterceptor._parse_compound_expr(cond_expr)
                            if conds:
                                per_role_conds.append(conds)
                                logger.info(
                                    f"[_build_permission_filter] user={effective_user_id} role={permission_set_id} "
                                    f"object_type={object_type} -> {len(conds)} conds"
                                )
                        except Exception as e:
                            logger.warning(f"[_build_permission_filter] role {permission_set_id} derive failed: {e}")
                            continue

                    if per_role_conds:
                        sql_fragment = self._dim_scope_conds_to_sql(per_role_conds, prefix)
                        if sql_fragment:
                            # [FIX BUG-V020 2026-06-27] dim scope 主路径也必须叠加 owner exception
                            # 之前 dim scope 路径直接 return, owner exception (BUG-V014) 只在
                            # fallback (data_permissions) 路径生效,导致 user 自己 owner 的
                            # 私有产品被 dim scope 严格过滤掉,导出只返回少数几个产品
                            # 案例: TEST333 通过 group 加入 role 5433,dim_scope=[475],
                            #       但 owner_id=3385 的 TESTVVVX/TESTVVVVV 都不在 dim_scope,
                            #       导出只返回 1 条 (供应链) 而非 3 条
                            base_sql = f" AND ({sql_fragment})"
                            base_params = []
                            dim_scope_applied = True
            except Exception as e:
                logger.warning(f"[_build_permission_filter] dim scope path failed: {e}, falling back to data_permissions")

            if not dim_scope_applied:
                # [FIX v1.2.50 2026-06-22] Step 2: Fallback to data_permissions table
                perm_service = DataPermissionService(self.data_source)
                allowed_ids = perm_service.get_allowed_resource_ids(user_id, object_type)

                if allowed_ids is None:
                    # None 表示无权限配置，允许全部 (与 query_service._apply_data_permission 一致)
                    return "", []

                if not allowed_ids:
                    # 空列表表示无任何权限，返回不可能匹配的条件
                    return f" AND {prefix}id = -1", []

                placeholders = ','.join(['?'] * len(allowed_ids))
                base_sql = f" AND {prefix}id IN ({placeholders})"
                base_params = list(allowed_ids)

        except Exception as e:
            logger.warning(f"[_build_permission_filter] failed: {e}")
            return "", []

        # [FIX BUG-V014 2026-06-26] owner exception
        # 与 data_permission_interceptor._add_owner_exception 一致
        # product 走 direct owner_id; 子对象走 chain_owner_resolver
        # 注: 这条 SQL 只在 export 路径直接调用时生效 (旧 fallback),
        #     cascade export 走 query_service.search 路径, owner exception 需在 search 内处理
        try:
            from meta.core.models import registry
            from meta.services.chain_owner_resolver import build_owner_exception_subquery
            meta = registry.get(object_type)
            if meta and user_id:
                if object_type == 'product':
                    # product 直接用 owner_id
                    owner_sql = f" OR {prefix}owner_id = ?"
                    owner_params = [user_id]
                else:
                    # [FIX BUG-V050] 使用 build_owner_exception_subquery 代替硬编码 product_id
                    # 支持 version/domain/sub_domain + service_module/business_object
                    owner_subquery = build_owner_exception_subquery(None, object_type, user_id)
                    if owner_subquery:
                        owner_sql = f" OR {prefix}id IN ({owner_subquery})"
                        owner_params = []
                    else:
                        owner_sql = ""
                        owner_params = []
                if owner_sql:
                    logger.info(
                        f'[_build_permission_filter BUG-V014] adding owner exception for {object_type}: '
                        f'{owner_sql.strip()}'
                    )
                    # 替换 leading " AND " 为 " OR " (因为 SQL 是 AND-prefixed)
                    if base_sql.startswith(" AND "):
                        combined_sql = f" AND ({base_sql[5:]} {owner_sql})"
                    else:
                        combined_sql = f"{base_sql} {owner_sql}"
                    return combined_sql, base_params + owner_params
        except Exception as e:
            logger.warning(f"[_build_permission_filter BUG-V014] owner exception failed: {e}")

        return base_sql, base_params

    def _dim_scope_conds_to_sql(self, per_role_conds: List[List[Dict]], prefix: str = '') -> str:
        """[FIX v1.2.50 2026-06-22] 将 dim scope conds (来自 DimensionScopeEngine) 转为 SQL 片段

        Args:
            per_role_conds: list of [cond, cond, ...] 每个 role 一组 conds
            prefix: 表别名前缀 (e.g. "r." 表示用 r.source_bo_id 而非 source_bo_id)

        Returns:
            SQL 字符串 (e.g. "r.source_bo_id IN (SELECT ...) OR r.target_bo_id IN (SELECT ...)")
            或空字符串
        """
        if not per_role_conds:
            return ""

        def _cond_to_sql(c: Dict) -> str:
            op = c.get('operator', 'eq')
            field = c.get('field')
            if not field:
                return '1=1'
            fq_field = f"{prefix}{field}" if prefix else field
            if op == 'in':
                values = c.get('values') or c.get('value') or []
                if isinstance(values, list):
                    vals = ', '.join(str(v) for v in values)
                else:
                    vals = str(values)
                return f"{fq_field} IN ({vals})"
            elif op == 'eq':
                return f"{fq_field} = {c.get('value')}"
            elif op == 'in_subquery':
                # [FIX v1.2.50] subquery 内可能也引用其它表, 不强加 prefix
                #   当前 dim scope 生成的 subquery 不会引用主表别名 (r.), 保持原样
                return f"{fq_field} IN ({c.get('value')})"
            return '1=1'

        def _flatten(conds: List[Dict], leaf_op: str = 'OR') -> str:
            """将一组 conds 转为 SQL 字符串 (顶层 OR 拼接, 嵌套 group 按 type)

            [V007.46 BUG-FIX] leaf_op 参数控制裸 leaf 条件(无 type 标记)的拼接方式:
              - 多角色路径: leaf_op='OR' (顶层 OR-of-AND)
              - 单角色路径: leaf_op='AND' (同一 role 内多个 leaf 是 AND 关系)
            背景: 与 BUG-V027-pt2 (query_service._try_apply_dimension_scope) 完全同源,
                  但 export 路径未被覆盖. V007.44 dev-agent 改了 deploy_bundle 但工作树
                  未改, 部署时回滚. 之前对所有 leaf 用 OR 拼接, 单角色时错.
            """
            parts = []
            for c in conds:
                t = c.get('type')
                if t == 'or':
                    inner = c.get('conditions', [])
                    inner_sqls = [_cond_to_sql(cc) for cc in inner if cc.get('operator')]
                    if inner_sqls:
                        parts.append('(' + ' OR '.join(inner_sqls) + ')')
                elif t == 'and':
                    inner = c.get('conditions', [])
                    inner_sqls = [_cond_to_sql(cc) for cc in inner if cc.get('operator')]
                    if inner_sqls:
                        parts.append('(' + ' AND '.join(inner_sqls) + ')')
                elif c.get('operator'):
                    parts.append(_cond_to_sql(c))
            if not parts:
                return ''
            # [V007.46 BUG-FIX] 顶层拼接按 leaf_op (OR/AND)
            return f' {leaf_op} '.join(parts)

        if len(per_role_conds) == 1:
            # [V007.46 BUG-FIX] 单角色: 裸 leaf 条件之间是 AND 关系
            return _flatten(per_role_conds[0], leaf_op='AND')

        # 多 role → OR-of-AND across roles
        all_segments = []
        for conds in per_role_conds:
            sql = _flatten(conds)
            if sql:
                all_segments.append(sql)
        if not all_segments:
            return ''
        return ' OR '.join(all_segments)

    def _query_annotations_impl(self, parent_types: List[str],
                                 filters: Optional[Dict[str, Any]] = None,
                                 parent_record_ids_by_type: Optional[Dict[str, set]] = None) -> List[Dict[str, Any]]:
        """查询备注信息（内部实现，供 _query_child_object 调用）

        [FIX 2026-07-02] 按 target_id 过滤: 当 parent_record_ids_by_type 提供时,
            按 target_type 分组查询, 每组用 target_id IN (...) 限定到选中范围的
            实际父对象 id. 避免导出选中范围外的备注.
            无 parent_record_ids_by_type 时回退到原行为 (仅按 target_type 过滤).
        """
        from meta.core.models import registry
        from collections import defaultdict

        category_labels = {
            "important": "重要",
            "warning": "警告",
            "info": "信息",
            "tip": "提示"
        }

        type_labels = self._build_type_labels()

        try:
            # [FIX 2026-07-02] 按 target_type 分组查询, 每组用 target_id IN (...) 过滤
            #   原 bug: 只用 target_type IN parent_types, 导致导出全部 annotation
            annotations = []
            if parent_record_ids_by_type:
                for ttype in parent_types:
                    ids = parent_record_ids_by_type.get(ttype)
                    if not ids:
                        continue
                    ids_list = list(ids)
                    search_request = SearchRequest(
                        object_type="annotation",
                        conditions=[
                            QueryCondition(field="target_type", operator=QueryOperator.EQ, value=ttype),
                            QueryCondition(field="target_id", operator=QueryOperator.IN, values=ids_list),
                        ],
                        page=1,
                        page_size=len(ids_list) * 10,
                    )
                    result = self.query_service.search(search_request)
                    if result.data:
                        annotations.extend(result.data)
            else:
                conditions = [QueryCondition(field="target_type", operator=QueryOperator.IN, values=parent_types)]
                search_request = SearchRequest(
                    object_type="annotation",
                    conditions=conditions,
                    page=1,
                    page_size=100000,
                )
                result = self.query_service.search(search_request)
                annotations = result.data or []

            # [perf-2026-06-30] 批量查询 target 对象: 按 target_type 分组收集 target_id,
            #   一次 IN 查询替代 N 次单条查询 (18887 annotation → 7 次批量查询 vs 18887 次)
            target_ids_by_type = defaultdict(set)
            for ann in annotations:
                ttype = ann.get("target_type", "")
                tid = ann.get("target_id")
                if ttype and tid:
                    target_ids_by_type[ttype].add(tid)

            # 批量查每个 target_type 的对象，构建 (type, id) → (code, name) lookup
            target_lookup = {}
            for ttype, ids in target_ids_by_type.items():
                try:
                    target_obj = registry.get(ttype)
                    if not target_obj:
                        continue
                    batch_result = self.query_service.search(SearchRequest(
                        object_type=ttype,
                        conditions=[QueryCondition(field="id", operator=QueryOperator.IN, values=list(ids))],
                        page=1,
                        page_size=len(ids),
                    ))
                    if not batch_result.data:
                        continue

                    bk_fields = [f for f in target_obj.fields
                                if getattr(f.semantics, 'business_key', False)
                                and not getattr(f.semantics, 'virtual', False)]
                    name_field = next((f for f in target_obj.fields if f.id == "name" or "name" in f.id.lower()), None)

                    for item in batch_result.data:
                        item_id = item.get("id")
                        if item_id is None:
                            continue
                        if ttype == "relationship":
                            # [FIX 2026-07-02 v2] 关系编码重写:
                            #   code 字段是必有 (business_key=true, key_template 生成:
                            #     pattern: '{source_code}-{target_code}-{SEQ:2}'
                            #     separator: '-'
                            #   关系 record 上同时存在:
                            #     - code            (必有, key_template 生成, 例: ORDER-USER-01)
                            #     - relation_code   (历史字段 default='', 与新字段名不同)
                            #
                            #   之前主路径用 relation_code (经常空), fallback 用 " -> " 拼 source→target,
                            #   导致导出 sheet 出现 "XXX -> YYY" 这种不正确编码.
                            #   改为: 直接读 'code' (主路径), 永远不会是 ' -> '.
                            #
                            #   relation_code 是历史字段, 这里不再 fallback 到它 (避免误导).
                            #   如果 code 真为空 (理论上不可能, 因为 bk=true), 降级用 source-target 拼接 (separator='-').
                            code = item.get("code", "")
                            if not code:
                                src = item.get("source_code", "") or ""
                                tgt = item.get("target_code", "") or ""
                                if src and tgt:
                                    code = f"{src}-{tgt}"
                                elif src or tgt:
                                    code = src or tgt
                            # name 也用 '-' 与 key_template separator 一致
                            name = item.get("relation_desc", "") or " - ".join(filter(None, [item.get("source_code", ""), item.get("target_code", "")]))
                        elif bk_fields:
                            code = item.get(bk_fields[0].id, "")
                            name = item.get(name_field.id, "") if name_field else ""
                        else:
                            code = item.get("code", "")
                            name = item.get("name", "")
                        target_lookup[(ttype, item_id)] = (code, name)
                except Exception:
                    pass

            enriched_annotations = []
            for ann in annotations:
                target_type = ann.get("target_type", "")
                target_id = ann.get("target_id")

                target_code = ""
                target_name = ""
                if target_type and target_id:
                    looked_up = target_lookup.get((target_type, target_id))
                    if looked_up:
                        target_code, target_name = looked_up

                created_at_raw = ann.get("created_at", "")
                created_at_formatted = ""
                if created_at_raw:
                    try:
                        from datetime import datetime
                        if isinstance(created_at_raw, datetime):
                            created_at_formatted = created_at_raw.strftime("%Y-%m-%d %H:%M")
                        elif isinstance(created_at_raw, str):
                            try:
                                dt = datetime.fromisoformat(created_at_raw.replace("Z", "+00:00"))
                                created_at_formatted = dt.strftime("%Y-%m-%d %H:%M")
                            except ValueError:
                                created_at_formatted = created_at_raw
                        else:
                            created_at_formatted = str(created_at_raw)
                    except Exception:
                        created_at_formatted = str(created_at_raw)

                enriched_annotations.append({
                    "id": ann.get("id"),
                    "target_type": target_type,
                    "target_type_label": type_labels.get(target_type, target_type),
                    "target_code": target_code,
                    "target_name": target_name,
                    "category": ann.get("category", ""),
                    "category_label": category_labels.get(ann.get("category", ""), ann.get("category", "")),
                    "content": ann.get("content", ""),
                    "created_at": created_at_formatted,
                    "created_by": ann.get("created_by", "")
                })

            return enriched_annotations
        except Exception:
            return []

    def _query_annotations(self, object_types: List[str], filters: Optional[Dict[str, Any]],
                           parent_record_ids_by_type: Optional[Dict[str, set]] = None) -> List[Dict[str, Any]]:
        """查询备注信息（已废弃，请使用 _query_child_object）

        保留此方法用于向后兼容。
        """
        return self._query_annotations_impl(object_types, filters, parent_record_ids_by_type)

    def _get_parent_record(self, object_type: str, record_id: int) -> Dict[str, Any]:
        """获取父记录

        [perf-2026-07-02] 优先从 self._current_enrichment_cache 取, 命中直接返回,
        避免走 query_service.search 的 page_size=1 查询.
        之前 _build_hierarchy_path 在每条记录上走 5 层链,
        3230 BO × 5 层 = 16150 次 page_size=1 查询, 导出卡死 15+ 分钟.
        """
        if getattr(self, '_current_enrichment_cache', None) is not None:
            cached = self._current_enrichment_cache.get('parent_by_type_id', {}).get((object_type, record_id))
            if cached is not None:
                return cached
            # [diag-2026-07-02] 缓存未命中, 走 fallback
            if hasattr(self, '_parent_fallback_count'):
                self._parent_fallback_count += 1
                if self._parent_fallback_count <= 5:
                    logger.warning(f"[ParentFallback] #{self._parent_fallback_count} object_type={object_type} id={record_id} not in cache")
        try:
            search_request = SearchRequest(
                object_type=object_type,
                conditions=[QueryCondition(field="id", operator="eq", value=record_id)],
                page=1,
                page_size=1,
            )
            result = self.query_service.search(search_request)
            record = result.data[0] if result.data else {}
        except Exception:
            record = {}
        # [perf-2026-11-07] 回填缓存: 同一父级会被数千条子记录重复访问
        # (3228 BO × 5 层 + 5756 relationship), 预加载链未覆盖时每次都走
        # page_size=1 查询, 单次导出 35k+ 次 → 26s。回填后每个 (类型, id) 只查一次。
        cache = getattr(self, '_current_enrichment_cache', None)
        if cache is not None:
            cache.setdefault('parent_by_type_id', {})[(object_type, record_id)] = record
        return record

    def _add_hierarchy_fields(self, record: Dict[str, Any], meta_obj: MetaObject, options: Dict[str, Any],
                              enrichment_cache: Optional[Dict[str, Any]] = None):
        """添加层级字段（编码和名称）- 向上追溯所有父对象

        注意：遇到 context_field 时停止追溯，这是上下文边界

        [perf-2026-06-30] 支持 enrichment_cache 批量预加载, 避免 N+1.
        """
        current_record = record
        for current_obj, parent_obj, parent_fk_field_id, is_context_boundary in self._iter_parent_chain(
            meta_obj, stop_at_context_field=True
        ):
            # helper 已在 is_context_boundary=True 时停止
            parent_id = current_record.get(parent_fk_field_id)
            if not parent_id:
                break
            # [perf-2026-06-30] 优先从 enrichment_cache 查父级
            cached_parent = None
            if enrichment_cache is not None:
                cached_parent = enrichment_cache.get('parent_by_type_id', {}).get((parent_obj.id, parent_id))
                if cached_parent is None and parent_obj.id == 'business_object':
                    # BO 父级: 在 bo_with_hierarchy 缓存中按 bo_id 查
                    cached_parent = enrichment_cache.get('bo_with_hierarchy', {}).get(parent_id)
            parent_record = cached_parent if cached_parent is not None else self._get_parent_record(parent_obj.id, parent_id)
            bk_fields = [f for f in parent_obj.fields
                        if getattr(f.semantics, 'business_key', False)
                        and not getattr(f.semantics, 'virtual', False)]
            code = parent_record.get(bk_fields[0].id, "") if bk_fields else parent_record.get("code", "")
            record["{0}编码".format(parent_obj.name)] = code
            name = parent_record.get("name", "")
            record["{0}名称".format(parent_obj.name)] = name
            current_record = parent_record

    def _add_hierarchy_ids(self, record: Dict[str, Any], meta_obj: MetaObject):
        """添加层级ID列（保留兼容性）"""
        pass

    def _add_hierarchy_names(self, record: Dict[str, Any], meta_obj: MetaObject):
        """添加层级名称列（保留兼容性）"""
        pass

    def _enrich_relationship_record(self, record: Dict[str, Any],
                                    enrichment_cache: Optional[Dict[str, Any]] = None):
        """填充关系记录的 virtual 字段 - 兼容入口"""
        self._enrich_association_record('relationship', record, enrichment_cache)

    def _enrich_association_record(self, object_type: str, record: Dict[str, Any],
                                    enrichment_cache: Optional[Dict[str, Any]] = None):
        """填充 association 记录的 virtual 字段（配置驱动）

        从 hierarchies.yaml 的 association_filter_config 读取 source/target 列名和实体类型，
        动态填充层级名称字段。

        [perf-2026-06-30] 支持 enrichment_cache 批量预加载, 避免 N+1.
        """
        from meta.services.config_driven_hierarchy_filter import HierarchyConfigLoader
        filter_config = HierarchyConfigLoader.get_association_filter_config(object_type)
        if not filter_config:
            return

        source_prefix = filter_config.get('source_prefix', 'source')
        target_prefix = filter_config.get('target_prefix', 'target')
        entity_id_field = filter_config.get('entity_id_field', 'bo_id')
        source_entity = HierarchyConfigLoader.get_level_by_object(object_type).get('source_entity', '')

        source_id = record.get(source_prefix + '_' + entity_id_field)
        target_id = record.get(target_prefix + '_' + entity_id_field)
        relation_code = record.get('relation_code')

        if relation_code:
            enum_info = self._get_enum_value_info('relation_type', relation_code)
            if enum_info:
                record['relation_type_name'] = enum_info.get('name', relation_code)
                record['relation_type_name_en'] = enum_info.get('name_en', '')
                if enum_info.get('dimensions'):
                    record['relation_type_dimensions'] = enum_info['dimensions']
            else:
                record['relation_type_name'] = relation_code

        if source_id and source_entity:
            # [perf-2026-06-30] 优先从缓存查 BO + 层级
            source_entity_data = None
            if enrichment_cache is not None:
                source_entity_data = enrichment_cache.get('bo_with_hierarchy', {}).get(source_id)
            if source_entity_data is None:
                source_entity_data = self._get_entity_with_hierarchy(source_entity, source_id)
            if source_entity_data:
                record[source_prefix + '_bo_name'] = source_entity_data.get('name', '')
                record[source_prefix + '_bo_code'] = source_entity_data.get('code', '')
                record[source_prefix + '_code'] = record.get(source_prefix + '_code') or source_entity_data.get('code', '')
                for key, value in source_entity_data.items():
                    if key.endswith('_name') and key != 'name':
                        record[source_prefix + '_' + key] = value

        if target_id and source_entity:
            # [perf-2026-06-30] 优先从缓存查 BO + 层级
            target_entity_data = None
            if enrichment_cache is not None:
                target_entity_data = enrichment_cache.get('bo_with_hierarchy', {}).get(target_id)
            if target_entity_data is None:
                target_entity_data = self._get_entity_with_hierarchy(source_entity, target_id)
            if target_entity_data:
                record[target_prefix + '_bo_name'] = target_entity_data.get('name', '')
                record[target_prefix + '_bo_code'] = target_entity_data.get('code', '')
                record[target_prefix + '_code'] = record.get(target_prefix + '_code') or target_entity_data.get('code', '')
                for key, value in target_entity_data.items():
                    if key.endswith('_name') and key != 'name':
                        record[target_prefix + '_' + key] = value

    def _get_bo_by_id(self, bo_id: int) -> Dict[str, Any]:
        """根据 ID 获取业务对象（包含层级信息）- 配置驱动动态 JOIN"""
        return self._get_entity_with_hierarchy('business_object', bo_id)

    def _get_entity_with_hierarchy(self, object_type: str, entity_id: int) -> Dict[str, Any]:
        """根据 ID 获取实体对象（包含层级名称信息）

        从 hierarchies.yaml 的层级链动态构建 LEFT JOIN SQL，
        而非硬编码 bo → sm → sd → d 四表 JOIN。
        """
        from meta.services.config_driven_hierarchy_filter import HierarchyConfigLoader

        meta_obj = registry.get(object_type)
        if not meta_obj:
            return {}

        table_name = meta_obj.table_name
        levels = HierarchyConfigLoader.get_levels()

        object_to_level = {l.get('object'): l for l in levels}
        current = object_type
        join_parts = []
        join_params = []
        select_parts = ["t0.id", "t0.code", "t0.name"]
        result_keys = ['id', 'code', 'name']
        table_idx = 0

        while current:
            level = object_to_level.get(current, {})
            parent_object = level.get('parent_object')
            if not parent_object or parent_object == 'version':
                break

            parent_level = object_to_level.get(parent_object, {})
            parent_table = parent_level.get('table_name')
            fk_field = level.get('foreign_key_field')

            if not parent_table or not fk_field:
                break

            table_idx += 1
            parent_alias = "t{0}".format(table_idx)
            child_alias = "t{0}".format(table_idx - 1)
            on_clause = "{0}.{1} = {2}.id".format(
                child_alias, fk_field, parent_alias)
            scope_sql, scope_params = tenant_condition(
                parent_table, self.data_source,
                column_prefix=parent_alias + '.')
            if scope_sql:
                on_clause += ' AND ' + scope_sql
                join_params.extend(scope_params)
            join_parts.append(
                "LEFT JOIN {0} {1} ON {2}".format(
                    parent_table, parent_alias, on_clause
                )
            )
            name_key = parent_object + '_name'
            select_parts.append("{0}.name as {1}".format(parent_alias, name_key))
            result_keys.append(name_key)

            current = parent_object

        where_sql = "t0.id = ?"
        base_sql, base_params = tenant_condition(
            table_name, self.data_source, column_prefix='t0.')
        if base_sql:
            where_sql += ' AND ' + base_sql
        sql = "SELECT {0} FROM {1} t0 {2} WHERE {3} LIMIT 1".format(
            ', '.join(select_parts), table_name, ' '.join(join_parts),
            where_sql
        )

        try:
            cursor = self.data_source.execute(
                sql, tuple(join_params + [entity_id] + base_params))
            row = cursor.fetchone()
            if row:
                result = {}
                for i, key in enumerate(result_keys):
                    result[key] = row[i] if row[i] is not None else ''
                return result
        except Exception as e:
            logger.warning("[Enrichment] Failed to get %s by id %s: %s", object_type, entity_id, e)
        return {}

    def _get_export_headers(self, meta_obj: MetaObject, options: Optional[Dict[str, Any]]) -> List[str]:
        """获取导出表头"""
        options = options or {}
        include_hierarchy_path = options.get("include_hierarchy_path", True)
        include_readonly = options.get("include_readonly", True)

        hierarchy_fields = self._get_hierarchy_field_names(meta_obj)

        headers = []

        export_fields = sorted(
            [f for f in meta_obj.fields if f.semantics.export_visible and f.storage.value != "virtual"],
            key=lambda f: f.semantics.import_order
        )

        for f in export_fields:
            field_name = f.name or f.id
            if field_name not in hierarchy_fields:
                if include_readonly and not self._is_field_editable(f):
                    headers.append("{0}(只读)".format(field_name))
                else:
                    headers.append(field_name)

        if include_hierarchy_path:
            headers.append("层级路径")

        # [FR-009] 使用 _iter_parent_chain 替代 inline while 循环
        for current_obj, parent_obj, parent_fk_field_id, _ in \
                self._iter_parent_chain(meta_obj, stop_at_context_field=False):
            headers.append("{0}编码".format(parent_obj.name))
            headers.append("{0}名称".format(parent_obj.name))

        return headers

    def _get_key_template_user_editable(self, meta_obj) -> str:
        """[NEW v1.1 2026-06-11] 获取对象的 key_template user_editable 模式

        返回 'auto_only' / 'auto_or_manual' / 'manual_only'，未配置时返回空字符串。
        参数兼容 MetaObject / dict / str（object_type）。
        """
        if meta_obj is None:
            return ''
        if isinstance(meta_obj, str):
            try:
                meta_obj = registry.get(meta_obj)
                if meta_obj is None:
                    return ''
            except Exception:
                return ''
        if isinstance(meta_obj, dict):
            kt = meta_obj.get('key_template', {}) or {}
        else:
            kt = getattr(meta_obj, 'key_template', None) or {}
        if isinstance(kt, dict):
            return kt.get('user_editable', '')
        return ''

    def _get_key_template_info(self, meta_obj) -> dict:
        """[NEW 2026-06-14 BMRD] 获取对象的完整 key_template 信息, 用于表头 comment

        返回 dict 包含:
        - enabled: 是否启用 key_template
        - user_editable: 'auto_only' / 'auto_or_manual' / 'manual_only'
        - pattern: 编码格式模板 (如 '{source_code}-{target_code}-{SEQ:2}')
        - preview: 示例 (如 'PUM01')
        未配置时返回空 dict.

        [REWRITE 2026-06-16 BMRD] 5次反馈未生效的根因是: 此函数在 stash 恢复时丢失,
        重新实现并明确绑定到字段 comment.
        """
        if meta_obj is None:
            return {}
        if isinstance(meta_obj, str):
            try:
                meta_obj = registry.get(meta_obj)
                if meta_obj is None:
                    return {}
            except Exception:
                return {}
        if isinstance(meta_obj, dict):
            kt = meta_obj.get('key_template', {}) or {}
        else:
            kt = getattr(meta_obj, 'key_template', None) or {}
        if isinstance(kt, dict):
            return {
                'enabled': kt.get('enabled', False),
                'user_editable': kt.get('user_editable', ''),
                'auto_suggest': kt.get('auto_suggest', False),
                'pattern': kt.get('pattern', ''),
                'preview': kt.get('preview', ''),
            }
        return {}

    def _localize_key_template_pattern(self, pattern: str) -> str:
        """[NEW v1.2.43 2026-06-21] 将 key_template pattern 中的英文变量名转为中文

        用于列头 comment 展示，让业务用户能直接看懂编码规则。
        例: '{service_module_code}{SEQ:2}' → '{服务模块编码}{2位自增序号}'
            '{source_code}-{target_code}-{SEQ:2}' → '{源业务对象编码}-{目标业务对象编码}-{2位自增序号}'
        """
        if not pattern:
            return pattern
        import re
        # 英文变量名 → 中文映射
        var_map = {
            'service_module_code': '服务模块编码',
            'source_code': '源业务对象编码',
            'target_code': '目标业务对象编码',
            'sub_domain_code': '子领域编码',
            'domain_code': '领域编码',
            'product_code': '产品编码',
            'version_code': '版本编码',
        }
        def replace_var(match):
            var = match.group(1)
            # SEQ:N → {N位自增序号}
            if var.upper().startswith('SEQ'):
                parts = var.split(':')
                if len(parts) > 1 and parts[1].isdigit():
                    return f'{{{parts[1]}位自增序号}}'
                return '{自增序号}'
            return '{' + var_map.get(var, var) + '}'
        return re.sub(r'\{([^}]+)\}', replace_var, pattern)

    def _auto_generate_code_from_key_template(self, object_type: str, record: Dict[str, Any]) -> Optional[str]:
        """[NEW 2026-06-17] 使用 key_template 自动生成 code

        action_executor._do_create 不走 bo_framework 拦截器链，
        KeyTemplateInterceptor 不会执行，需要在导入时手动生成。

        Args:
            object_type: 对象类型
            record: 记录数据

        Returns:
            生成的 code，如果无法生成则返回 None
        """
        try:
            meta_obj = registry.get(object_type)
            if not meta_obj:
                return None

            kt = getattr(meta_obj, 'key_template', None) or {}
            if not isinstance(kt, dict) or not kt.get('enabled') or not kt.get('auto_suggest'):
                return None

            from meta.core.key_template_engine import KeyTemplateEngine, KeyTemplateConfig
            config = KeyTemplateConfig.from_dict(object_type, kt)
            if not config.enabled or not config.auto_suggest:
                return None

            engine = KeyTemplateEngine(self.data_source)

            # 准备 field_values（从 record 中提取）
            field_values = dict(record)
            logger.info(f"[KeyTemplate] Auto-generate code for {object_type}, field_values keys={list(field_values.keys())}, service_module_code={field_values.get('service_module_code')}, source_code={field_values.get('source_code')}")

            # 解析 pattern 中的父字段引用
            import re
            field_refs = re.findall(r'\{([a-zA-Z_][a-zA-Z0-9_]*)\}', config.pattern)
            for ref in field_refs:
                if ref.upper().startswith('SEQ'):
                    continue
                if ref not in field_values or not field_values[ref]:
                    # 尝试从 FK 解析获取
                    # 例如 source_code → source_bo_id → business_object.code
                    resolve_to = None
                    for field in meta_obj.fields:
                        if field.id == ref:
                            resolve_to = getattr(field.semantics, 'resolve_to_object', None)
                            break
                    if resolve_to:
                        # 从 resolve_from_field 获取值
                        for field in meta_obj.fields:
                            rff = getattr(field.semantics, 'resolve_from_field', None)
                            if rff == ref:
                                resolve_from_val = record.get(field.id)
                                if resolve_from_val:
                                    # 查询目标对象获取 code
                                    target_obj = registry.get(resolve_to)
                                    if target_obj:
                                        target_record = self.data_source.find_by_business_key(
                                            target_obj.table_name, resolve_from_val
                                        )
                                        if target_record:
                                            field_values[ref] = target_record.get('code') or target_record.get(ref)

            # 解析物理表名
            physical_table = meta_obj.table_name
            tokens = engine._parser.parse(config.pattern)
            prefix_filter = engine._parser.resolve_prefix(tokens, field_values)

            code = engine.generate_code(
                config, field_values, object_type,
                table_name=physical_table,
                prefix_filter=prefix_filter
            )
            return code
        except Exception as e:
            logger.warning(f"[Import] Key template auto-generate failed for {object_type}: {e}")
            return None

    def _is_field_editable(self, field, mode: str = 'edit') -> bool:
        """判断字段是否可编辑（用于导入导出）

        参考 SAP CDS View 字段控制逻辑：
        1. 系统字段：始终只读
        2. readonly_always 字段：始终只读（新建+编辑）
        3. 计算字段（computation.formula 或 semantics.computed）：始终只读
        4. virtual 字段（无 computation）：如果是搜索帮助则可编辑，否则只读
        5. immutable 字段：编辑时只读
        6. parent_key 字段：可编辑（SAP One Model 允许移动层级）
        7. ui.editable=false：始终只读
        8. [NEW v1.2.3 2026-06-17] parent_key + parent_key_template_editable 优先级最高
           - 区分"运行时不可改"(readonly_always) 与 "Excel 模板是否可填"(parent_key_template_editable)
           - 用户场景：service_module_id 是 parent_key + readonly_always，但批量重新分类需可填
        """
        readonly_field_ids = {'id', 'created_at', 'updated_at', 'created_by', 'updated_by'}

        if field.id in readonly_field_ids:
            return False

        # 计算字段（computation.formula）始终只读
        if hasattr(field, 'computation') and getattr(field.computation, 'formula', None):
            return False

        # 计算字段（semantics.computed）始终只读
        if getattr(field.semantics, 'computed', False):
            return False

        is_parent_key = getattr(field.semantics, 'parent_key', False)

        # [NEW v1.2.3 2026-06-17] parent_key_template_editable 优先级最高
        # 明确声明"Excel 模板可填"，与 readonly_always 完全解耦
        # [FIX 2026-06-23] 默认是 "" 而非 None, 需要兼容
        if is_parent_key:
            template_editable = getattr(field.semantics, 'parent_key_template_editable', '')
            if template_editable == 'always':
                return True
            if template_editable == 'create_only' and mode == 'create':
                return True
            if template_editable == 'never':
                return False
            # [FIX 2026-06-23] 未显式声明 ("" 或 None), fallback 到 readonly_always 判断
            if getattr(field.semantics, 'readonly_always', False):
                return False
            # parent_key 字段默认可编辑（SAP One Model 允许移动层级）
            if mode == 'create':
                return True
            # edit 模式: 再看 immutable
            if getattr(field.semantics, 'immutable', False):
                return False
            return True

        # readonly_always 始终只读（非 parent_key 字段）
        if getattr(field.semantics, 'readonly_always', False):
            return False

        # virtual 字段：如果是计算字段则只读，如果是外键/搜索帮助则可编辑
        if field.storage.value == 'virtual' or getattr(field.semantics, 'virtual', False):
            # 有 ui.relation 的 virtual 字段是外键/搜索帮助，可编辑
            if hasattr(field, 'ui') and hasattr(field.ui, 'relation') and field.ui.relation:
                pass  # 可编辑
            else:
                return False  # 计算字段，只读

        if mode == 'edit':
            if getattr(field.semantics, 'immutable', False):
                return False

        if hasattr(field, 'ui') and hasattr(field.ui, 'editable') and field.ui.editable is False:
            return False

        if hasattr(field.semantics, 'import_editable') and field.semantics.import_editable is False:
            return False

        return True
    
    def _filter_import_record(self, record: Dict[str, Any], meta_obj, operation_mode: str = 'update') -> Dict[str, Any]:
        """过滤导入记录，只保留可导入的字段
        
        导入规则（参考 _is_field_editable）：
        1. 系统字段（id, created_at 等）：新增时忽略，编辑时保留
        2. readonly_always 字段：始终忽略
        3. virtual 字段：始终忽略（除非有 ui.relation 作为搜索帮助字段，且操作是新增）
        4. immutable 字段：编辑模式下忽略（业务键不可修改）
        5. ui.editable=false：始终忽略
        """
        filtered = {}
        system_fields = {'id', 'created_at', 'updated_at', 'created_by', 'updated_by'}
        
        is_create = operation_mode in ["新增", "插入", "create", "insert", "Create", "Insert"]
        is_update = operation_mode in ["更新", "update", "Update"]
        # 删除和更新都需要保留业务键来定位记录
        is_need_bk = operation_mode in ["更新", "update", "Update", "删除", "delete", "Delete"]
        
        # [FIX v1.2.18j 2026-06-20] 预计算 FK 解析来源字段集合
        # 这些字段（如 relationship.source_code / target_code）即使 ui.editable=false
        # 也必须在过滤后保留，否则 FK resolve 拿不到值，导致 source_bo_id 无法解析。
        resolve_from_sources: set = set()
        for f in meta_obj.fields:
            rf = getattr(f.semantics, 'resolve_from_field', None)
            if rf:
                resolve_from_sources.add(rf)

        for field_id, value in record.items():
            if field_id in system_fields:
                if is_create:
                    continue  # 新增时忽略 id 等系统字段
                else:
                    filtered[field_id] = value  # 编辑时保留 id 等系统字段
                    continue

            field = meta_obj.get_field(field_id)
            if not field:
                continue

            # 业务键字段始终保留（用于定位记录）
            is_bk = getattr(field.semantics, 'business_key', False)
            # FK 解析来源字段同样必须保留（即使 ui.editable=false / virtual）
            is_resolve_source = field_id in resolve_from_sources
            is_parent_key = getattr(field.semantics, 'parent_key', False)

            # readonly_always 字段忽略（业务键 / FK 解析来源字段除外）
            if getattr(field.semantics, 'readonly_always', False) and not is_bk and not is_resolve_source:
                continue

            # ui.editable=false 字段忽略（业务键 / FK 解析来源字段除外）
            if hasattr(field, 'ui') and hasattr(field.ui, 'editable') and field.ui.editable is False and not is_bk and not is_resolve_source:
                continue

            # import_editable=false 字段忽略（业务键 / FK 解析来源字段除外）
            if hasattr(field.semantics, 'import_editable') and field.semantics.import_editable is False and not is_bk and not is_resolve_source:
                continue

            # virtual 字段的处理
            is_virtual = field.storage.value == 'virtual' or getattr(field.semantics, 'virtual', False)
            has_relation = hasattr(field, 'ui') and hasattr(field.ui, 'relation') and field.ui.relation

            if is_virtual:
                if (has_relation or is_parent_key) and is_create:
                    filtered[field_id] = value
                elif is_parent_key and is_need_bk:
                    filtered[field_id] = value
                elif is_resolve_source and value is not None:
                    # resolve_from_field 的虚拟字段:保留到 FK 解析后由后续步骤清掉
                    filtered[field_id] = value
                else:
                    continue

            # immutable 字段在编辑/更新/删除时忽略（业务键不可修改）
            # 但 business_key 字段必须保留，用于查找记录
            # [SYMBOL] 关键修复：parent_key 字段也必须保留，用于建立父子关系
            # [FIX v2.1.10 2026-06-24] resolve_from_field 源字段（如 source_code/target_code）
            #   是 immutable 的 stored 字段，但被 FK 解析依赖，必须保留才能解析 source_bo_id/target_bo_id
            #   之前的修复 (v1.2.18j) 只在 virtual 字段处理时考虑 resolve_from_source
            #   这里对 immutable + stored 的 resolve_from_source 也要保留
            if is_update and getattr(field.semantics, 'immutable', False):
                is_bk = getattr(field.semantics, 'business_key', False)
                if not is_bk and not is_parent_key and not is_resolve_source:
                    continue

            # 删除模式下，非 business_key 的 immutable 字段也忽略
            # [FIX v2.1.10] resolve_from_source 字段（如 source_code）在删除模式下也需要保留（用于定位记录）
            if operation_mode in ["删除", "delete", "Delete"] and getattr(field.semantics, 'immutable', False):
                is_bk = getattr(field.semantics, 'business_key', False)
                if not is_bk and not is_resolve_source:
                    continue

            filtered[field_id] = value
        
        return filtered
    
    def _is_business_key(self, field) -> bool:
        """判断字段是否为业务键"""
        return hasattr(field.semantics, 'business_key') and field.semantics.business_key is True

    def _build_default_exclude_fields(self, meta_obj: MetaObject) -> set:
        """从 hierarchy 配置自动推导默认排除字段

        替代硬编码的 default_exclude_fields 集合。
        系统字段 + 层级 FK/名称字段 + association 虚拟字段均从配置推导。

        [FIX v1.2.43c 2026-06-22] 备注信息 sheet 特殊豁免: 保留 ID 字段
        18号 Excel 备注信息 col 2 是"ID"列, 业务上需要通过 ID 定位备注
        """
        from meta.services.config_driven_hierarchy_filter import HierarchyConfigLoader

        exclude = {
            'id', 'created_at', 'updated_at', 'created_by', 'updated_by',
            'version_id', 'product_id', 'version_name', 'product_name',
            'product_line', 'product_line_id', 'version_code',
            '版本编码', '版本名称', '产品线编码', '产品线名称',
            'ID'
        }

        # [FIX v1.2.43c 2026-06-22] 备注信息 sheet 特殊豁免: 允许 ID 字段导出
        if meta_obj.id == 'annotation':
            exclude.discard('id')
            exclude.discard('ID')

        levels = HierarchyConfigLoader.get_levels()
        for level in levels:
            obj = level.get('object')
            kind = level.get('kind', 'entity')
            display_name = level.get('display_name', '')

            if kind == 'entity':
                exclude.add(obj + '_id')
                exclude.add(obj + '_name')
                exclude.add(display_name)
                exclude.add(display_name + '编码')
                exclude.add(display_name + '名称')

        level_config = HierarchyConfigLoader.get_level_by_object(meta_obj.id)
        if level_config.get('kind') == 'association':
            filter_config = HierarchyConfigLoader.get_association_filter_config(meta_obj.id)
            if filter_config:
                for fl in filter_config.get('hierarchy_filter_levels', []):
                    src_col = fl.get('source_column', '')
                    tgt_col = fl.get('target_column', '')
                    if not fl.get('direct_filter'):
                        exclude.add(src_col)
                        exclude.add(tgt_col)

            for f in meta_obj.fields:
                if f.storage.value == 'virtual' and not getattr(f.semantics, 'export_visible', False):
                    exclude.add(f.id)
                    if f.name:
                        exclude.add(f.name)

        return exclude

    def _object_has_field(self, object_type: str, field_id: str) -> bool:
        """检查对象类型是否有指定字段"""
        obj = registry.get(object_type)
        if not obj:
            return False
        return any(f.id == field_id for f in obj.fields)

    def _should_export_field(self, meta_obj: MetaObject, field) -> bool:
        """判断字段是否应导出（统一规则）

        导出规则：
        1. 在默认排除列表中 → 不导出
        2. 敏感字段（sensitivity: restricted/confidential） → 不导出
        3. virtual 且无 ui → 不导出
        4. ui.hidden_in_list: true → 不导出（与列表显示保持一致）
        5. ui.hidden_in_form: true → 不导出（表单中隐藏，导出也应隐藏）
        6. 显式 export_visible: false → 不导出
        7. 显式 export_visible: true → 导出
        8. ui.visible: true → 导出
        9. 以上都不满足 → 导出（默认导出）

        [FIX BUG-V023 2026-06-27] 删除 business_key 早返回 (line 4706-4709):
        原代码让 product_code (virtual, export_visible=False, business_key=True) 提前返回 True
        导致 product_code 出现在子对象 sheet 中, 破坏列顺序并造成冗余 (product_code 已在 parent_fk 列提供)
        还原 10:24 之前行为: virtual 且无 export_visible=True 的字段被排除
        round-trip 改用 _write_child_sheet 的 is_business_key 早返回 (更精确控制)

        [FIX BUG-V024 2026-06-27] counting 列 (computed=True, storage=virtual) 保留导出但排最后:
        保持 child_count 等统计字段导出, 但排序时使用 storage 优先级确保放最后
        """
        default_exclude_fields = self._build_default_exclude_fields(meta_obj)

        if field.id in default_exclude_fields:
            return False

        sensitivity = getattr(field.semantics, 'sensitivity', None)
        if sensitivity in ('restricted', 'confidential'):
            return False

        # [REMOVED BUG-V023 2026-06-27] business_key 早返回已删除 (理由见 docstring)
        # if getattr(field.semantics, 'business_key', False):
        #     return True

        if field.storage.value == "virtual" and not hasattr(field, 'ui'):
            return False

        if hasattr(field, 'ui'):
            # 检查 ui.hidden_in_list - 与列表显示保持一致
            if hasattr(field.ui, 'hidden_in_list') and field.ui.hidden_in_list:
                return False
            # 检查 ui.hidden_in_form - 表单中隐藏，导出也应隐藏
            if hasattr(field.ui, 'hidden_in_form') and field.ui.hidden_in_form:
                return False
            # 检查 ui.visible - 显式设置为不可见
            if hasattr(field.ui, 'visible') and field.ui.visible is False:
                return False

        if hasattr(field.semantics, 'export_visible'):
            if field.semantics.export_visible is False:
                return False
            if field.semantics.export_visible is True:
                return True

        # [FIX 2026-06-11] ui.export_visible 作为 fallback（activity_label 等字段在此声明）
        if hasattr(field, 'ui') and hasattr(field.ui, 'export_visible'):
            if field.ui.export_visible is False:
                return False
            if field.ui.export_visible is True:
                return True

        if hasattr(field, 'ui') and hasattr(field.ui, 'visible'):
            return field.ui.visible is True

        return True

    def _get_hierarchy_field_names(self, meta_obj: MetaObject) -> set:
        """获取与层级关联的字段名集合（排除这些字段避免重复）

        只排除父对象的业务键字段，因为它们已通过层级编码/名称列显示。
        当前对象自己的业务键字段（如编码）应该保留。
        """
        hierarchy_fields = set()

        # [SSOT 2026-06-08] 使用 _iter_parent_chain helper
        for _current_obj, parent_obj, _parent_fk_field_id, _is_context_boundary in self._iter_parent_chain(meta_obj):
            hierarchy_fields.add("{0}_id".format(parent_obj.id))
            hierarchy_fields.add("{0}_name".format(parent_obj.id))
            hierarchy_fields.add("{0}ID".format(parent_obj.name))
            hierarchy_fields.add("{0}名".format(parent_obj.name))
            hierarchy_fields.add("{0}编码".format(parent_obj.name))
            hierarchy_fields.add("{0}名称".format(parent_obj.name))
            hierarchy_fields.add("{0}_id".format(parent_obj.name.lower()))
            hierarchy_fields.add("{0}_name".format(parent_obj.name.lower()))
            hierarchy_fields.add(parent_obj.name)

        return hierarchy_fields

    def _get_parent_key_headers(self, meta_obj: MetaObject, headers: List[str]) -> Dict[str, Dict[str, str]]:
        """获取父对象业务键表头映射
        
        返回格式：{ "父对象编码": { "parent_type": "parent_object_id", "id_field": "parent_id" } }
        例如：{ "服务模块编码": { "parent_type": "service_module", "id_field": "service_module_id" } }
        """
        result = {}
        
        if not meta_obj.parent_object:
            return result
        
        parent_obj = registry.get(meta_obj.parent_object)
        if not parent_obj:
            return result
        
        parent_code_header = "{0}编码".format(parent_obj.name)
        if parent_code_header in headers:
            result[parent_code_header] = {
                "parent_type": meta_obj.parent_object,
                "id_field": "{0}_id".format(meta_obj.parent_object)
            }
        
        return result

    def _header_to_field_id(self, meta_obj: MetaObject, header: str) -> str:
        """将表头转换为字段ID"""
        for f in meta_obj.fields:
            if f.name == header or f.id == header:
                return f.id
        return header

    def import_cascade(self, file_path: str, mode: str = "execute",
                       conflict_strategy: str = "upsert",
                       context: Optional[Dict[str, Any]] = None,
                       progress_callback: Optional[callable] = None,
                       force_override_explicit_mode: bool = False) -> Any:
        """
        级联导入：从Excel文件导入多个对象类型的数据

        Args:
            file_path: Excel文件路径
            mode: 导入模式 (preview | execute)
            conflict_strategy: 冲突处理策略 (upsert | update_only | skip)
            context: 导入上下文，包含version_id和product_id等
            progress_callback: 进度回调函数，接收 dict: {progress, current_type, current_type_name, total_types, current_index, message}
            force_override_explicit_mode: [FIX 2026-06-24] 是否让 conflict_strategy 覆盖 Excel 的"操作模式"列
                - True (默认): 忽略 Excel "操作模式"列, 完全按 conflict_strategy 处理
                  UI 用户的 intent (更新模式 + 无则创建) 永远是真理, Excel 列是数据
                - False: 保留 v1.2.18l 行为, Excel 显式"操作模式"列优先级最高
                  仅供老脚本显式 opt-in 使用 (前端 ImportDialog 不传该字段)

        Returns:
            ImportPreview 或 ImportResult
        """

        context = context or {}

        # [V007.20] 记录 import 开始时间, 用于 BATCH_IMPORT summary audit 的 duration
        import time as _v720_start_time_mod
        self._v007_20_import_start = _v720_start_time_mod.time()

        if not os.path.exists(file_path):
            trace_id = self._get_current_trace_id()
            if mode == "preview":
                return ImportPreview(trace_id=trace_id)
            errors = [{"message": "File not found: {0}".format(file_path)}]
            self._record_import_error_messages(errors, trace_id=trace_id)
            return ImportResult(
                success=False,
                errors=errors,
                trace_id=trace_id,
            )
        
        try:
            wb = load_workbook(file_path, read_only=True, data_only=True)
        except Exception as e:
            if mode == "preview":
                return ImportPreview()
            errors = [{"message": "Failed to read Excel: {0}".format(str(e))}]
            self._record_import_error_messages(errors)
            return ImportResult(success=False, errors=errors)
        
        sheets = []
        # [SYMBOL] 收集所有需要完整数据的Sheet（可能被其他Sheet引用）
        full_data_sheets = self._build_full_data_sheets()

        for sheet_name in wb.sheetnames:
            if sheet_name == "元数据":
                continue

            object_type = self._sheet_name_to_object_type(sheet_name)
            if not object_type:
                continue

            # [H15.2 FIX] 添加导入权限检查
            from meta.services.permission_service import PermissionService
            from meta.services.auth_middleware import get_current_user, is_admin
            from meta.services.query_service import _get_thread_user
            user = _get_thread_user()
            if not user:
                try:
                    user = get_current_user()
                except RuntimeError:
                    # [FIX 2026-11-07] 无 Flask app/request context 时（纯服务层调用、CLI、单元测试）
                    # g 不可用会抛 RuntimeError；与 auth_middleware.is_admin 一致，视为未登录。
                    user = None
            if user and not is_admin(user):
                perm_service = PermissionService(self.data_source)
                has_permission = perm_service.check_permission_unified(
                    user['user_id'],
                    object_type,
                    'import'
                )
                # [FIX BUG-V054 2026-07-11] owner chain 豁免: 如果用户是目标 product 的 owner,
                # 即使没有 domain:import / business_object:import 等功能权限, 也应允许导入
                # (与 UI 创建路径一致: bo_framework 拦截器链中 OwnerChainInterceptor 命中后
                #  PermissionInterceptor 直接放行, 不检查 domain:create 等功能权限)
                if not has_permission:
                    try:
                        from meta.services.chain_owner_resolver import resolve_root_product_id
                        version_id = context.get('version_id')
                        product_id = context.get('product_id')
                        user_id = user.get('user_id') or user.get('id')
                        is_owner = False
                        if version_id:
                            # 从 version 追溯 product.owner_id
                            root_pid = resolve_root_product_id(self.data_source, 'version', version_id)
                            if root_pid:
                                row = self.data_source.execute(
                                    'SELECT owner_id FROM products WHERE id = ?', [root_pid]
                                ).fetchone()
                                if row and row[0] == user_id:
                                    is_owner = True
                        elif product_id:
                            row = self.data_source.execute(
                                'SELECT owner_id FROM products WHERE id = ?', [product_id]
                            ).fetchone()
                            if row and row[0] == user_id:
                                is_owner = True
                        if is_owner:
                            logger.info(
                                f'[Import BUG-V054] 用户 {user.get("username")} 是 product owner, '
                                f'豁免 {object_type}:import 权限检查'
                            )
                            has_permission = True
                    except Exception as e:
                        logger.debug(f'[Import BUG-V054] owner chain check failed: {e}')
                if not has_permission:
                    logger.warning(f"[Import] 用户 {user.get('username')} 没有 {object_type}:import 权限，跳过 sheet {sheet_name}")
                    continue

            ws = wb[sheet_name]
            rows = list(ws.iter_rows(values_only=True))

            if len(rows) < 2:
                continue

            headers = [str(h).strip() if h is not None else "" for h in rows[0]]

            # [SYMBOL] 预览时：
            # - 业务对象等可能被引用的Sheet：收集所有数据（用于引用完整性检查）
            # - 其他Sheet：只取前10行
            if object_type in full_data_sheets:
                data_rows = [list(row) for row in rows[1:]]  # 收集所有行
                logger.info(f"[Import] 收集完整数据: {sheet_name} ({len(data_rows)} 行)")
            else:
                data_rows = [list(row) for row in rows[1:10]]  # 预览只取前10行

            sheets.append({
                "name": sheet_name,
                "object_type": object_type,
                "row_count": len(rows) - 1,
                "columns": headers,
                "preview_rows": data_rows
            })

        # [FIX V049 2026-07-05] 强制 close + gc, 避免 openpyxl 临时文件泄漏
        #   背景: read_only 模式每个 wb 持有 3-5 个临时文件 FD
        #   Linux ulimit -n 默认 1024, 累积到导入主流程 + _import_sheet 二次 load + 并发 → 超限
        try:
            wb.close()
        except Exception:
            pass
        import gc
        gc.collect()

        import_order = self._sort_by_hierarchy([s["object_type"] for s in sheets])

        # [FIX 2026-06-24] relationship 排序修复
        # 问题: _sort_by_hierarchy 只看 parent_object, 忽略 associations
        #   relationship 的 parent_object=version (不在 object_types 中)
        #   所以 relationship 没有依赖项, 排到 business_object 之前
        #   正确顺序应该是: business_object 之后, 因为 relationship 引用 business_object (源+目标)
        # 修复: 把 relationship 移到 business_object 之后
        if 'relationship' in import_order and 'business_object' in import_order:
            import_order.remove('relationship')
            bo_idx = import_order.index('business_object')
            import_order.insert(bo_idx + 1, 'relationship')

        # [FIX 2026-06-24] Deep Delete 顺序修复
        # 问题: import 始终按 _sort_by_hierarchy (父在前, 子在后) 遍历 sheets
        #   对 create 模式正确, 但对 delete 模式错误 (应该在后父先在先)
        #   例: 删 service_module 时如果业务对象还没删, cascade_service.before_delete 会返回 has_restrict
        # 修复: 检测所有 sheets 的所有 rows 是否都是 delete 模式,
        #   如果是, 反转 import_order (子在先父在后)
        # 边界:
        #   - create + delete 混合: 不反转 (create 仍然需要父在先, delete 单独会通过 cascade 删子)
        #   - update/delete 混合: 不反转 (update 父先合理, delete 依赖 cascade)
        all_delete = self._is_all_sheets_all_delete(sheets)
        if all_delete:
            import_order = list(reversed(import_order))
            logger.info(f"[Import] Deep delete detected, reversed import_order: {import_order}")

        logger.info(f"[Import] sheets: {[s['object_type'] for s in sheets]}")
        logger.info(f"[Import] import_order: {import_order}")

        # [M3 2026-11-16] 导入三段式第 1 段：原始行落 staging 账本。
        # 失败只告警，不阻断导入（staging 是旁路事实，不是导入的前置条件）。
        staging_service = None
        staging_batch_no = ''
        staging_rows = 0
        try:
            from meta.services.import_staging_service import ImportStagingService

            staging_service = ImportStagingService(self.data_source)
            staging_batch_no = staging_service.new_batch_no()
            staged = staging_service.stage_workbook(
                staging_batch_no, file_path, sheets,
                batch_run_id=(context or {}).get('_batch_run_id'),
            )
            staging_rows = int(staged.get('staged_rows') or 0)
            logger.info("[Import] staging batch=%s rows=%s",
                        staging_batch_no, staging_rows)
        except Exception as _staging_err:
            staging_service = None
            logger.warning("[Import] staging 落行失败（不影响导入）: %s", _staging_err)

        if mode == "preview":
            validation = self._validate_sheets(sheets, context)
            # [M3] 预览阶段的校验报错回写 staging 行（其余行保持 pending）
            if staging_service and staging_batch_no:
                try:
                    staging_service.apply_preview(
                        staging_batch_no, validation, sheets)
                except Exception as _staging_err:
                    logger.warning("[Import] staging 预览回写失败: %s", _staging_err)
            return ImportPreview(
                sheets=sheets,
                validation=validation,
                import_order=import_order,
                trace_id=self._get_current_trace_id(),
                batch_no=staging_batch_no,
                staging_rows=staging_rows,
            )
        
        results = {}
        all_errors = []
        all_errors_truncated = False

        enabled_types = [ot for ot in import_order if registry.get(ot) and registry.get(ot).import_export.import_enabled]
        total_types = len(enabled_types)
        completed_count = 0
        # [FIX v1.2.16 2026-06-20] 用 enabled_types (而不是 import_order) 计算进度,
        # 否则 current_index/total_types 数字不匹配 (例如业务关系 0/5)
        # 保留 original_index 给 progress_callback 显示真实导入顺序 (供 log 用)
        enabled_with_idx = [(i, ot) for i, ot in enumerate(import_order)
                            if registry.get(ot) and registry.get(ot).import_export.import_enabled]

        if progress_callback:
            progress_callback({
                'progress': 0,
                'current_type': '',
                'current_type_name': '',
                'total_types': total_types,
                'current_index': 0,
                'message': '开始导入，共 {0} 种对象类型'.format(total_types)
            })

        for enabled_pos, (orig_i, ot) in enumerate(enabled_with_idx):
            sheet_info = next((s for s in sheets if s["object_type"] == ot), None)
            if not sheet_info:
                continue

            obj = registry.get(ot)
            if not obj or not obj.import_export.import_enabled:
                continue

            type_name = obj.name or ot
            current_index = enabled_pos + 1  # [FIX v1.2.16] 用 enabled 位置计算, 而不是 orig_i+1

            type_progress_base = int((enabled_pos / total_types) * 100) if total_types > 0 else 0
            type_progress_weight = int(100 / total_types) if total_types > 0 else 100

            if progress_callback:
                progress_callback({
                    'progress': type_progress_base,
                    'current_type': ot,
                    'current_type_name': type_name,
                    'total_types': total_types,
                    'current_index': current_index,
                    'message': '开始导入: {0} ({1}/{2})'.format(type_name, current_index, total_types)
                })

            obj_conflict_strategy = conflict_strategy
            if obj and obj.import_export and obj.import_export.conflict_strategy:
                obj_conflict_strategy = obj.import_export.conflict_strategy
            sheet_result = self._import_sheet(file_path, sheet_info, obj_conflict_strategy, context,
                                              progress_callback, type_progress_base, type_progress_weight,
                                              force_override_explicit_mode=force_override_explicit_mode)
            results[ot] = sheet_result
            completed_count += 1

            if sheet_result.get("errors"):
                room = IMPORT_ERRORS_GLOBAL_CAP - len(all_errors)
                picked = sheet_result["errors"] if room <= 0 else sheet_result["errors"][:room]
                if room > 0:
                    all_errors.extend([
                        {"object_type": ot, **e} for e in picked
                    ])
                # 单类型已被 _import_sheet 截断，或总上限放不下 → 标记截断
                if len(picked) < len(sheet_result["errors"]):
                    all_errors_truncated = True

            if progress_callback:
                progress_callback({
                    'progress': min(99, int(((enabled_pos + 1) / total_types) * 100)) if total_types > 0 else 100,
                    'current_type': ot,
                    'current_type_name': type_name,
                    'total_types': total_types,
                    'current_index': current_index,
                    'message': '已完成: {0} ({1}/{2})'.format(type_name, completed_count, total_types)
                })

        if progress_callback:
            progress_callback({
                'progress': 100,
                'current_type': '',
                'current_type_name': '',
                'total_types': total_types,
                'current_index': total_types,
                'message': '导入完成'
            })

        # [V007.20 2026-07-06] 写 1 条 BATCH_IMPORT summary audit log
        # 背景: import_cascade 内部所有 manage_service.create 都传 skip_audit=True,
        #       不写细粒度 audit (1w+ 行会撞锁). 但导入本身是一次业务事件, 必须有 audit.
        # 修法: import_cascade 返回前写 1 条 BATCH_IMPORT summary, 含
        #       file_path / total_types / total_rows / success_count / failed_count / duration
        # 保护: try/except 兜底, audit 失败不影响 ImportResult 返回
        import time as _v720_time
        _v720_start_time = getattr(self, '_v007_20_import_start', None)
        _v720_duration = (_v720_time.time() - _v720_start_time) if _v720_start_time else 0.0
        try:
            audit_service = None
            executor = getattr(self.manage_service, 'executor', None)
            if executor is not None:
                audit_logger = getattr(executor, 'audit_logger', None)
                if audit_logger is not None:
                    audit_service = getattr(audit_logger, 'audit_service', None)
            if audit_service is not None:
                total_success = sum(
                    len([r for r in v.get('successes', [])])
                    for v in results.values() if isinstance(v, dict)
                )
                total_failed = sum(
                    len([e for e in v.get('errors', [])])
                    for v in results.values() if isinstance(v, dict)
                )
                audit_service.log(
                    object_type='BATCH_IMPORT',
                    object_id=os.path.basename(file_path) if file_path else 'unknown',
                    action='IMPORT',
                    outcome='success' if len(all_errors) == 0 else 'partial',
                    extra_data={
                        'file_path': file_path,
                        'object_types': list(results.keys()),
                        'total_object_types': total_types,
                        'success_count': total_success,
                        'failed_count': total_failed,
                        'duration_seconds': round(_v720_duration, 3),
                        'mode': mode,
                        'conflict_strategy': conflict_strategy,
                    },
                    log_category='BATCH_IMPORT',
                    log_level='INFO',
                )
                logger.info(
                    "[V007.20] BATCH_IMPORT summary audit written: "
                    "file=%s types=%d success=%d failed=%d duration=%.2fs",
                    os.path.basename(file_path) if file_path else 'unknown',
                    total_types, total_success, total_failed, _v720_duration,
                )
        except Exception as _audit_err:
            # audit 写失败不影响 ImportResult 返回
            logger.warning("[V007.20] BATCH_IMPORT summary audit failed (non-fatal): %s", _audit_err)

        # [M3] 导入三段式第 2/3 段：执行结果回写 staging + 生成错误报告。
        # `error_report_path` 从本里程碑起真正赋值（此前恒为空串）。
        error_report_path = ''
        if staging_service and staging_batch_no:
            try:
                staging_service.apply_result(staging_batch_no, results)
                if all_errors:
                    error_report_path = staging_service.write_error_report(
                        staging_batch_no)
            except Exception as _staging_err:
                logger.warning("[Import] staging 结果回写/报告生成失败: %s",
                               _staging_err)

        self._record_import_error_messages(all_errors,
                                           trace_id=self._get_current_trace_id())
        return ImportResult(
            success=len(all_errors) == 0,
            results=results,
            errors=all_errors,
            trace_id=self._get_current_trace_id(),
            errors_truncated=all_errors_truncated,
            error_report_path=error_report_path,
            batch_no=staging_batch_no,
            staging_rows=staging_rows,
        )

    def _sheet_name_to_object_type(self, sheet_name: str) -> Optional[str]:
        """将Sheet名称转换为对象类型"""
        for obj_id in registry.list_objects():
            obj = registry.get(obj_id)
            if obj and obj.name == sheet_name:
                return obj_id
        return None

    def _validate_sheets(self, sheets: List[Dict[str, Any]], context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """校验导入数据

        校验规则：
        1. business_key 字段必填（新增时）
        2. business_key 值不能重复（在当前版本内）
        3. 父对象 business_key（如 code）必须存在（数据库或当前Excel中）
        """

        context = context or {}
        version_id = context.get('version_id')
        logger.info(f"[Validate] 开始校验，版本ID: {version_id}")

        valid_count = 0
        invalid_count = 0
        errors = []
        warnings = []  # [NEW v1.2.16 2026-06-20] 与 errors 区分

        # [SYMBOL] 第一步：收集所有即将导入的业务键，建立索引
        # 格式: {object_type: {bk_field_id: set of values}}
        importing_bk_values: Dict[str, Dict[str, set]] = {}

        for sheet in sheets:
            obj = registry.get(sheet["object_type"])
            if not obj:
                continue

            # 获取业务键字段
            bk_fields = []
            for f in obj.fields:
                if getattr(f.semantics, 'business_key', False):
                    is_virtual = f.storage.value == 'virtual' or getattr(f.semantics, 'virtual', False)
                    import_visible = getattr(f.semantics, 'import_visible', True)
                    if not is_virtual and import_visible:
                        bk_fields.append(f)

            if not bk_fields:
                continue

            # 收集该对象类型的所有业务键值
            if obj.id not in importing_bk_values:
                importing_bk_values[obj.id] = {}

            for row in sheet.get("preview_rows", []):
                record = dict(zip(sheet["columns"], row))

                if len(bk_fields) == 1:
                    # 单业务键
                    # [SYMBOL] 尝试多种方式获取值：中文列名、英文列名、字段ID
                    bk_value = None
                    bk_field = bk_fields[0]

                    # 首先尝试字段的 name 属性
                    if bk_field.name and bk_field.name in record:
                        bk_value = record[bk_field.name]
                    # 然后尝试字段的 ID
                    elif bk_field.id and bk_field.id in record:
                        bk_value = record[bk_field.id]
                    # 最后遍历 record 的 key 查找中文列名
                    else:
                        for key in record.keys():
                            if key in ['编码', '名称', 'code', bk_field.name, bk_field.id]:
                                bk_value = record[key]
                                break

                    if bk_value and str(bk_value).strip():
                        bk_value_str = str(bk_value).strip()
                        if bk_field.id not in importing_bk_values[obj.id]:
                            importing_bk_values[obj.id][bk_field.id] = set()
                        importing_bk_values[obj.id][bk_field.id].add(bk_value_str)
                        # [SYMBOL] 添加调试日志
                        logger.info(f"[Validate] 索引收集: {obj.id}.{bk_field.id} = {bk_value_str} (key={bk_field.name}/{bk_field.id})")
                else:
                    # 组合业务键
                    bk_values = []
                    all_empty = True
                    for bk_field in bk_fields:
                        bk_value = record.get(bk_field.name) or record.get(bk_field.id)
                        if bk_value and str(bk_value).strip():
                            all_empty = False
                            bk_values.append(str(bk_value).strip())
                        else:
                            bk_values.append("")

                    if not all_empty:
                        composite_key = "||".join(bk_values)
                        if 'composite' not in importing_bk_values[obj.id]:
                            importing_bk_values[obj.id]['composite'] = {}
                        if obj.id not in importing_bk_values[obj.id]['composite']:
                            importing_bk_values[obj.id]['composite'][obj.id] = set()
                        importing_bk_values[obj.id]['composite'][obj.id].add(composite_key)

        logger.info(f"[Validate] 收集到的待导入业务键: {importing_bk_values.keys()}")

        for sheet in sheets:
            obj = registry.get(sheet["object_type"])
            if not obj:
                continue
            
            # 获取可用于导入的业务关键字字段（支持组合键）
            # 条件：business_key=true, NOT virtual, import_visible != false
            bk_fields = []
            for f in obj.fields:
                if getattr(f.semantics, 'business_key', False):
                    is_virtual = f.storage.value == 'virtual' or getattr(f.semantics, 'virtual', False)
                    import_visible = getattr(f.semantics, 'import_visible', True)
                    if not is_virtual and import_visible:
                        bk_fields.append(f)
            
            existing_composite_keys = set()
            
            # 检查是否有操作模式列
            op_mode_idx = None
            columns = sheet.get("columns", [])
            if "操作模式" in columns:
                op_mode_idx = columns.index("操作模式")
            
            for idx, row in enumerate(sheet.get("preview_rows", [])):
                row_num = idx + 2
                record = dict(zip(sheet["columns"], row))
                
                # 确定当前行的操作模式
                # [FIX 2026-06-08] 默认值统一为 "create"，与 _import_sheet (L4350) 对齐。
                # 之前默认 "update" 会导致：用户留空时 _validate_sheets 走 update 路径（跳过 BK 必填检查），
                # 而 _import_sheet 走 create 路径（调用 create() 但 BK 没填）→ 预览通过但执行失败。
                operation_mode = "create"  # 默认是新增模式
                if op_mode_idx is not None and op_mode_idx < len(row):
                    op_value = row[op_mode_idx]
                    if op_value:
                        # [SSOT 2026-06-08] 使用 _parse_operation_mode_from_label 统一解析
                        parsed = self._parse_operation_mode_from_label(op_value)
                        if parsed is not None:
                            operation_mode = parsed
                
                # 只有新增和更新模式才验证必填字段
                should_validate_required = operation_mode in ["create", "update"]
                
                # 构建列名到字段的映射
                column_to_field = {}
                for field in obj.fields:
                    column_to_field[field.name] = field
                    column_to_field[field.id] = field
                
                # 层级字段的列名映射（如"领域编码" -> domain_id 字段）
                parent_object = obj.parent_object
                current_for_hierarchy = obj
                while parent_object:
                    parent_obj = registry.get(parent_object)
                    if parent_obj:
                        parent_key_field_id = "{0}_id".format(parent_object)
                        parent_key_field = current_for_hierarchy.get_field(parent_key_field_id)
                        if parent_key_field:
                            # 层级字段的列名是 "{父对象名称}编码" 和 "{父对象名称}名称"
                            code_header = "{0}编码".format(parent_obj.name)
                            column_to_field[code_header] = parent_key_field
                            name_header = "{0}名称".format(parent_obj.name)
                            column_to_field[name_header] = parent_key_field
                    parent_obj_instance = registry.get(parent_object)
                    if parent_obj_instance:
                        parent_object = parent_obj_instance.parent_object
                        current_for_hierarchy = parent_obj_instance
                    else:
                        break
                
                for field in obj.fields:
                    # 跳过系统字段和上下文字段（这些由系统自动填充）
                    if field.id == 'id' and field.required and getattr(field.semantics, 'meaning', '').find('自增主键') >= 0:
                        continue  # ID 字段是自增主键，导入时自动生成，不验证
                    
                    if getattr(field.semantics, 'readonly_always', False):
                        continue  # readonly_always 字段不验证（从上下文带入）
                    
                    if getattr(field.semantics, 'context_field', False):
                        continue  # 上下文字段不验证（从上下文带入）
                    
                    # 跳过可以通过 resolve_from_field 解析的字段
                    # 借鉴 SAP @ObjectModel.foreignKey.association 注解
                    resolve_from = getattr(field.semantics, 'resolve_from_field', None)
                    resolve_to = getattr(field.semantics, 'resolve_to_object', None)
                    if not resolve_from or not resolve_to:
                        vh = self._get_value_help(field)
                        if vh:
                            vh_source = getattr(vh, 'source', None)
                            if vh_source and getattr(vh_source, 'type', None) == 'bo':
                                resolve_to = getattr(vh_source, 'target_bo', None)
                                code_field = getattr(vh_source, 'code_field', None) or 'code'
                                if code_field and code_field != field.id:
                                    resolve_from = code_field
                    if resolve_from and resolve_to:
                        # 检查源字段是否有值
                        # record 的 key 可能是中文字段名或字段 ID
                        source_field = obj.get_field(resolve_from)
                        source_value = None
                        if source_field:
                            source_value = record.get(source_field.name) or record.get(resolve_from)
                        else:
                            source_value = record.get(resolve_from)
                        if source_value:
                            continue  # 可以通过源字段解析，跳过必填验证
                    
                    # 检查是否必填：mandatory / business_key / parent_key
                    # 注意：更新模式下 parent_key 字段不验证必填（保留原值）
                    is_parent_key_field = getattr(field.semantics, 'parent_key', False)
                    is_business_key_field = getattr(field.semantics, 'business_key', False)
                    is_required = (
                        getattr(field.semantics, 'mandatory', False)
                        or (is_parent_key_field and operation_mode == "create")
                        or (is_business_key_field and operation_mode == "create")
                    )
                    # [FIX 2026-06-17] 如果 business_key 字段为空但对象有 key_template
                    # 且 user_editable 不是 'manual'（即允许自动生成），则不应报必填错误
                    # 例: relationship 的 code 字段，key_template pattern="{source_code}-{target_code}-{SEQ:2}"
                    # 用户留空 code 时，KeyTemplateInterceptor 会自动生成
                    if is_required and is_business_key_field and operation_mode == "create":
                        kt_info = self._get_key_template_info(obj)
                        # [DEBUG] 临时日志
                        if field.id == 'code' and obj.id == 'business_object':
                            with open(r'd:\filework\excel-to-diagram\debug_kt.log', 'a', encoding='utf-8') as _dbg_f:
                                _dbg_f.write(f'[KT] obj={obj.id} field={field.id} is_required={is_required} is_bk={is_business_key_field} op={operation_mode} kt_info={kt_info}\n')
                        if kt_info.get('enabled') and kt_info.get('user_editable') != 'manual':
                            is_required = False
                    # [FIX 2026-06-16 BMRD] 如果 context 中已经传入了 product_id / version_id,
                    # 则产品→版本链路上所有 parent_key / business_key 字段的必填验证都应跳过.
                    # 因为 context 已经确定了顶层范围, 整条链路会从数据库自动填充.
                    if operation_mode == "create" and context:
                        # 顶层 product + version 都已确定: 跳过整条链路
                        if context.get('product_id') and context.get('version_id'):
                            is_required = False
                        # 只有 version_id: 跳过 product 链路上版本及其下游所有字段
                        elif context.get('version_id') and (
                            field.id in ('version_id', 'version_code', 'version_name',
                                         'domain_id', 'domain_code', 'domain_name',
                                         'sub_domain_id', 'sub_domain_code', 'sub_domain_name',
                                         'service_module_id', 'service_module_code', 'service_module_name',
                                         'product_id', 'product_code', 'product_name',
                                         'source_bo_code', 'target_bo_code',
                                         'source_code', 'target_code',
                                         'source_bo_id', 'target_bo_id',
                                         'source_bo_name', 'target_bo_name')
                        ):
                            is_required = False
                    
                    if should_validate_required and is_required:
                        # 尝试多种方式获取值：直接用列名或通过 column_to_field 映射
                        value = None
                        # 先尝试 field.name 和 field.id
                        value = record.get(field.name) or record.get(field.id)
                        # 如果没找到，遍历 record 的 key 看是否映射到当前 field
                        if value is None or value == "":
                            for col_name in record.keys():
                                mapped_field = column_to_field.get(col_name)
                                if mapped_field == field:
                                    value = record[col_name]
                                    break
                        
                        if value is None or value == "":
                            field_label = field.name or field.id
                            meaning = getattr(field.semantics, 'meaning', field_label)
                            errors.append({
                                "sheet": sheet["name"],
                                "row": row_num,
                                "operation": operation_mode,  # [FIX v1.2.18f] 前端 UI 显示需要操作模式
                                "field": field_label,
                                "value": "",
                                "error": f"{meaning} 不能为空"
                            })
                            invalid_count += 1
                    
                    enum_type_ref = getattr(field.semantics, 'enum_type_ref', None) or (
                        hasattr(field, 'ui') and getattr(field.ui, 'enum_type', None)
                    )
                    if not enum_type_ref:
                        enum_type_ref = self._get_enum_type_id_from_value_help(field)
                    if enum_type_ref and should_validate_required:
                        field_value = record.get(field.name) or record.get(field.id)
                        if field_value and str(field_value).strip():
                            field_value_str = str(field_value).strip()
                            # [BUG-V040 2026-07-04] 把当前 field 作为 meta_field 传过去,
                            # 让 _validate_enum_value 走 validate_enum_value_with_field 路径,
                            # 兼容 schema inline enum_values (例 user.status 无 DB seed).
                            if not self._validate_enum_value(enum_type_ref, field_value_str, meta_field=field):
                                field_label = field.name or field.id
                                errors.append({
                                    "sheet": sheet["name"],
                                    "row": row_num,
                                    "operation": operation_mode,  # [FIX v1.2.18f]
                                    "field": field_label,
                                    "value": field_value_str,
                                    "error": f"【枚举值无效】'{field_value_str}' 不是有效的 {field_label}，请检查枚举值配置"
                                })
                                invalid_count += 1
                
                if bk_fields:
                    # 构建组合业务键值
                    bk_values = []
                    all_bk_empty = True
                    for bk_field in bk_fields:
                        bk_value = record.get(bk_field.name) or record.get(bk_field.id)
                        if bk_value is not None and str(bk_value).strip() != "":
                            all_bk_empty = False
                            bk_values.append(str(bk_value).strip())
                        else:
                            bk_values.append("")
                    
                    composite_key = "||".join(bk_values)
                    
                    if all_bk_empty:
                        if operation_mode == "create":
                            # [FIX 2026-06-17] 如果对象有 key_template 且 enabled + auto_suggest，
                            # 则 business_key 为空时不应报必填错误，改为 warning
                            # 例: business_object 的 code 字段，pattern="{service_module_code}{SEQ:2}"
                            kt_info = self._get_key_template_info(obj)
                            if kt_info.get('enabled') and kt_info.get('auto_suggest'):
                                # [FIX v1.2.16 2026-06-20] key_template 可以自动生成, 推到 warnings 数组
                                # 而不是混进 errors (前端只显示 errors, 会让用户以为是错误)
                                bk_field_names = "、".join([f.name for f in bk_fields])
                                warnings.append({
                                    "sheet": sheet["name"],
                                    "row": row_num,
                                    "field": bk_field_names,
                                    "value": "",
                                    "error": f"【业务关键字】{bk_field_names}为空，将由编码模板自动生成",
                                    "severity": "warning"
                                })
                                # warning 不计入 invalid_count，不阻止导入
                            else:
                                bk_field_names = "、".join([f.name for f in bk_fields])
                                errors.append({
                                    "sheet": sheet["name"],
                                    "row": row_num,
                                    "operation": operation_mode,  # [FIX v1.2.18f]
                                    "field": bk_field_names,
                                    "value": "",
                                    "error": "【业务关键字】新增必填"
                                })
                                invalid_count += 1
                    else:
                        if composite_key in existing_composite_keys:
                            bk_field_names = "、".join([f.name for f in bk_fields])
                            composite_value = composite_key.replace("||", " + ")
                            # [NEW v1.2.14 2026-06-19] 单字段时不显示"组合"
                            if len(bk_fields) == 1:
                                bk_value = bk_values[0] if bk_values else ""
                                error_msg = f"【业务关键字】{bk_field_names} 值重复：{bk_value}"
                            else:
                                error_msg = f"【业务关键字】组合值重复：{composite_value}"
                            errors.append({
                                "sheet": sheet["name"],
                                "row": row_num,
                                "operation": operation_mode,  # [FIX v1.2.18f]
                                "field": bk_field_names,
                                "value": composite_value,
                                "error": error_msg
                            })
                            invalid_count += 1
                        else:
                            existing_composite_keys.add(composite_key)
                            # 检查组合键是否已存在于数据库（考虑版本）
                            if len(bk_fields) == 1:
                                existing_record = self._find_by_key(sheet["object_type"], bk_fields[0].id, bk_values[0], version_id)
                            else:
                                existing_record = self._find_by_composite_key(sheet["object_type"], bk_fields, bk_values, version_id)
                            if existing_record:
                                if operation_mode == "create":
                                    bk_field_names = "、".join([f.name for f in bk_fields])
                                    version_hint = f" (版本ID: {version_id})" if version_id else " (所有版本)"
                                    composite_value = composite_key.replace("||", " + ")
                                    # [NEW v1.2.14 2026-06-19] 单字段时不显示"组合"
                                    if len(bk_fields) == 1:
                                        bk_value = bk_values[0] if bk_values else ""
                                        error_msg = f"【业务关键字】{bk_field_names} 值已存在：{bk_value}{version_hint}"
                                    else:
                                        error_msg = f"【业务关键字】组合值已存在：{composite_value}{version_hint}"
                                    errors.append({
                                        "sheet": sheet["name"],
                                        "row": row_num,
                                        "operation": operation_mode,  # [FIX v1.2.18f]
                                        "field": bk_field_names,
                                        "value": composite_value,
                                        "error": error_msg
                                    })
                                    invalid_count += 1
                                    logger.warning(f"[Validate] 业务键冲突: {composite_key} (版本ID: {version_id})")

                # [SYMBOL] 引用完整性检查 - 检查所有外键引用
                # 包括通过 resolve_from_field 引用其他对象的字段
                for field in obj.fields:
                    # 检查是否有 resolve_from_field 和 resolve_to_object 语义
                    resolve_to = getattr(field.semantics, 'resolve_to_object', None)
                    resolve_from = getattr(field.semantics, 'resolve_from_field', None)

                    # 如果字段本身有 resolve_to_object，说明它是通过 ID 引用
                    # 如果字段有 resolve_from_field，说明它是引用源字段（如 source_code 引用 business_object）
                    if resolve_to:
                        # 获取源字段的值
                        source_field = None
                        if resolve_from:
                            # 通过 resolve_from_field 获取源字段
                            source_field = obj.get_field(resolve_from)
                            if not source_field:
                                source_field = obj.get_field_by_name(resolve_from)
                        else:
                            # 直接使用当前字段
                            source_field = field

                        if source_field:
                            # 从 record 中获取值
                            source_value = record.get(source_field.name) or record.get(source_field.id)

                            if source_value and str(source_value).strip():
                                # 检查被引用的对象是否存在
                                source_value_str = str(source_value).strip()

                                # 获取引用对象的业务键字段
                                ref_obj = registry.get(resolve_to)
                                if ref_obj:
                                    # [SYMBOL] 收集用于导入的 business_key 字段（与索引收集的逻辑一致）
                                    ref_bk_fields = []
                                    for rf in ref_obj.fields:
                                        if getattr(rf.semantics, 'business_key', False):
                                            # [SYMBOL] 过滤 virtual 和 import_visible 字段（与索引收集逻辑一致）
                                            is_virtual = getattr(rf, 'storage', None) and rf.storage.value == 'virtual' or getattr(rf.semantics, 'virtual', False)
                                            import_visible = getattr(rf.semantics, 'import_visible', True)
                                            if not is_virtual and import_visible:
                                                ref_bk_fields.append(rf)

                                    if ref_bk_fields:
                                        # [SYMBOL] 在数据库中查找被引用的对象
                                        ref_record = None
                                    if len(ref_bk_fields) == 1:
                                        ref_record = self._find_by_key(resolve_to, ref_bk_fields[0].id, source_value_str, version_id)
                                    else:
                                        ref_record = self._find_by_composite_key(resolve_to, ref_bk_fields, [source_value_str], version_id)

                                    # [SYMBOL] 如果数据库中没有，检查是否在即将导入的数据中
                                    in_importing = False
                                    if not ref_record:
                                        logger.info(f"[Validate] 数据库中未找到 {source_value_str}，检查即将导入的索引...")
                                        logger.info(f"[Validate] importing_bk_values keys: {list(importing_bk_values.keys())}")

                                        if resolve_to in importing_bk_values:
                                            ref_obj_data = importing_bk_values[resolve_to]
                                            logger.info(f"[Validate] 找到引用对象的索引, ref_obj_data keys: {list(ref_obj_data.keys())}")

                                            if len(ref_bk_fields) == 1:
                                                bk_field_id = ref_bk_fields[0].id
                                                logger.info(f"[Validate] 查询字段: {bk_field_id}")

                                                if bk_field_id in ref_obj_data:
                                                    values = ref_obj_data[bk_field_id]
                                                    logger.info(f"[Validate] 索引中的值数量: {len(values)}")
                                                    if source_value_str in values:
                                                        in_importing = True
                                                        logger.info(f"[Validate] [OK] 在即将导入的数据中找到 {source_value_str}")
                                                    else:
                                                        logger.info(f"[Validate] [X] 索引中不包含 {source_value_str}")
                                                        logger.info(f"[Validate] 索引中的部分值: {list(values)[:5]}")
                                                else:
                                                    logger.info(f"[Validate] 引用 {source_value_str} 在即将导入的数据中找到")

                                        if not ref_record and not in_importing:
                                            field_label = source_field.name or source_field.id
                                            version_info = f"(版本ID: {version_id})" if version_id else ""
                                            error_msg = f"【引用完整性】引用的 {ref_obj.name} '{source_value_str}' 不存在 {version_info}"
                                            hint = f"请先导入 {ref_obj.name} 数据，或检查业务键 '{source_value_str}' 是否正确"
                                            errors.append({
                                                "sheet": sheet["name"],
                                                "row": row_num,
                                                "operation": operation_mode,  # [FIX v1.2.18f]
                                                "field": field_label,
                                                "value": source_value_str,
                                                "error": error_msg,
                                                "hint": hint
                                            })
                                            invalid_count += 1
                                            logger.warning(f"[Validate] 引用完整性错误: {obj.name}.{field_label} -> {resolve_to}.{source_value_str} (版本ID: {version_id})")

                # [FIX 2026-07-10] 关系对象"源+目标+类型+方向"重复检查降级为 warning (Preview阶段)
                # 背景: 业务上允许同一对 src+tgt 存在多条不同方向/类型的关系
                #   所以导入时遇到重复组合只告警, 不阻止保存
                # Preview 阶段 record 中 FK 字段尚未解析, 直接从 row 取 code 查重
                if sheet["object_type"] == "relationship":
                    src_code_idx = -1
                    tgt_code_idx = -1
                    type_idx = -1
                    dir_idx = -1
                    for i, h in enumerate(sheet.get("columns", [])):
                        hs = str(h) if h else ""
                        if "源业务对象编码" in hs or hs == "source_code":
                            src_code_idx = i
                        elif "目标业务对象编码" in hs or hs == "target_code":
                            tgt_code_idx = i
                        elif "关系类型" in hs and "方向" not in hs:
                            type_idx = i
                        elif hs == "方向" or hs == "relation_direction":
                            dir_idx = i

                    if src_code_idx >= 0 and tgt_code_idx >= 0 and src_code_idx < len(row) and tgt_code_idx < len(row):
                        src_v = row[src_code_idx]
                        tgt_v = row[tgt_code_idx]
                        if src_v and tgt_v:
                            src_code_val = str(src_v).split(' - ')[0].strip()
                            tgt_code_val = str(tgt_v).split(' - ')[0].strip()
                            type_val = None
                            dir_val = None
                            if type_idx >= 0 and type_idx < len(row) and row[type_idx]:
                                type_val = str(row[type_idx]).split(' - ')[0].strip()
                            if dir_idx >= 0 and dir_idx < len(row) and row[dir_idx]:
                                dir_val = str(row[dir_idx]).split(' - ')[0].strip()

                            try:
                                dup_q = f"""SELECT r.id, r.code FROM {obj.table_name} r
                                    JOIN business_objects src ON r.source_bo_id = src.id
                                    JOIN business_objects tgt ON r.target_bo_id = tgt.id
                                    WHERE r.version_id = ? AND src.code = ? AND tgt.code = ?"""
                                dup_p = [version_id, src_code_val, tgt_code_val]
                                if type_val:
                                    dup_q += " AND r.relation_type = ?"
                                    dup_p.append(type_val)
                                if dir_val:
                                    dup_q += " AND r.relation_direction = ?"
                                    dup_p.append(dir_val)
                                dup_c = self.data_source.execute(dup_q, tuple(dup_p))
                                dup_r = dup_c.fetchone()
                                if dup_r:
                                    warnings.append({
                                        "sheet": sheet["name"],
                                        "row": row_num,
                                        "field": "关系组合",
                                        "value": f"{src_code_val}->{tgt_code_val} ({type_val or '-'}, {dir_val or '-'})",
                                        "message": f"【重复关系告警】已存在相同 源+目标+类型+方向 的关系 (code={dup_r[1]}, id={dup_r[0]}), 但仍会创建新记录",
                                        "severity": "warning"
                                    })
                            except Exception as e:
                                logger.warning(f"[Validate-Preview] 关系重复检测异常: {e}")
                
                # [FIX FR-004] addability 检查：新增模式下验证 addability 条件
                # 避免预览通过但执行时被 manage_service.create() 的 addability 拒绝
                if operation_mode == "create":
                    try:
                        if not self.manage_service.check_can_add(sheet["object_type"], record):
                            obj_name = obj.name or sheet["object_type"]
                            errors.append({
                                "sheet": sheet["name"],
                                "row": row_num,
                                "field": "操作模式",
                                "value": operation_mode,
                                "error": f"【新增限制】{obj_name} 当前不满足新增条件（addability 规则），无法新增"
                            })
                            invalid_count += 1
                            continue  # 跳过后续 valid_count
                    except Exception as e:
                        logger.warning(f"[FR-004] addability 检查异常: {e}")

                valid_count += 1
        
        return {
            "valid_count": valid_count,
            "invalid_count": invalid_count,
            "errors": errors[:200],
            "warnings": warnings[:20]  # [NEW v1.2.16 2026-06-20] 区分 warnings
        }

    def _validate_enum_value(self, enum_type_id: str, code: str, meta_field=None) -> bool:
        """验证枚举值是否有效

        [FR-006] 委托到 enum_resolver.validate_enum_value
        [FIX 2026-06-16 BMRD] 如果 value 是 "CODE - LABEL" 格式 (从下拉框选择的值),
        先拆解成 CODE 再验证, 避免 "REFERENCES - 引用" 整个字符串被传过去.
        [FIX BUG-V040 2026-07-04] 增加 meta_field 参数: 优先查 inline enum_values 兼容
        schema 内联枚举 (例 user.yaml status: [active, inactive, locked] 无 DB seed)
        """
        code = self._parse_enum_display_to_code(code)
        # [BUG-V040 2026-07-04] 如果有 meta_field 上下文, 委托给 inline-aware 验证
        if meta_field is not None:
            from meta.core.enum_resolver import validate_enum_value_with_field
            return validate_enum_value_with_field(meta_field, code, self.data_source)
        # 否则用原 DB-only 验证 (向后兼容测试和现有调用方)
        from meta.core.enum_resolver import validate_enum_value
        return validate_enum_value(enum_type_id, code, self.data_source)

    def _parse_enum_display_to_code(self, value) -> str:
        """[NEW 2026-06-16 BMRD] 拆解 "CODE - LABEL" 格式为 CODE

        用户在前端下拉选择的是 "CODE - LABEL" (例如 "REFERENCES - 引用"),
        但数据库 enum_values.code 列只存 CODE (例如 "REFERENCES").
        验证时如果直接传 "REFERENCES - 引用" 会失败.

        Returns: 拆解后的 code, 如果 value 不是 str 或不含 " - " 则原样返回.
        """
        if not value:
            return value
        if not isinstance(value, str):
            value = str(value)
        value = value.strip()
        if not value:
            return value
        if ' - ' in value:
            return value.split(' - ')[0].strip()
        return value

    def _parse_bo_cell_value(self, value: Any) -> List[str]:
        """[NEW v1.2.15 2026-06-19] 拆解 BO 字段的 Excel 单元格值

        Excel 中 BO 字段导出格式多样 (取决于 display_format 配置):
          - "BO_CUSTOMER - 客户"   (display_format: "{code} - {name}")
          - "客户 (16)"            (display_format: "{name} ({id})")
          - "客户"                 (仅 name, 用户手填)
          - "BO_CUSTOMER"          (仅 code, 用户手填)
          - 16                     (int id)

        本方法返回**所有可能的 lookup key** (code/name/原值),
        让 _preload_references 能批量加载, _convert_value 能逐个尝试匹配.

        Returns: list of candidate keys (去除空字符串)
        """
        if value is None:
            return []
        if not isinstance(value, str):
            value = str(value)
        v = value.strip()
        if not v:
            return []

        candidates: List[str] = []

        # 1) "CODE - NAME"  (e.g. "BO_CUSTOMER - 客户")
        if ' - ' in v:
            parts = v.split(' - ', 1)
            code_part = parts[0].strip()
            name_part = parts[1].strip()
            if code_part:
                candidates.append(code_part)
            if name_part:
                candidates.append(name_part)
            # 整串也加入兜底
            candidates.append(v)
            return [c for c in candidates if c]

        # 2) "name (id)"  (e.g. "客户 (16)")
        import re as _re
        m = _re.search(r'^(.+?)\s*\((\d+)\)\s*$', v)
        if m:
            name_part = m.group(1).strip()
            id_part = m.group(2).strip()
            if name_part:
                candidates.append(name_part)
            if id_part:
                candidates.append(id_part)
            return [c for c in candidates if c]

        # 3) 纯字符串: 可能 name 也可能 code
        candidates.append(v)
        return [c for c in candidates if c]

    def _resolve_bo_lookup(self, value: Any, target_bo: str,
                            lookup_index: Dict[tuple, Dict],
                            ds=None) -> Optional[Dict]:
        """[NEW v1.2.15 2026-06-19] 从 lookup_index 多 key 查找 BO 记录

        尝试顺序: id (int) → code (业务编码) → name (中文名)
        返回首个命中的 record (含 id/code/name).

        Args:
            value: 单元格原始值 (可能是 "客户"、"BO_CUSTOMER"、16、"客户 (16)"、"BO_CUSTOMER - 客户")
            target_bo: 目标对象类型 (e.g. "business_object", "service_module")
            lookup_index: _preload_references 返回的索引
            ds: 备用 data_source (lookup 未命中时回退到直接 DB 查询)

        Returns: 命中的 record dict {id, code, name, ...} 或 None
        """
        if value is None:
            return None
        candidates = self._parse_bo_cell_value(value)

        for cand in candidates:
            # 1) 优先查 lookup_index
            rec = lookup_index.get((target_bo, cand))
            if rec:
                return rec

        # 2) 兜底: 直接查 DB
        if ds is not None:
            try:
                from meta import get_meta_object
            except ImportError:
                try:
                    from meta.core.models import get_meta_object
                except ImportError:
                    get_meta_object = None
            target_meta = get_meta_object(target_bo) if get_meta_object else None
            if target_meta:
                target_fields = getattr(target_meta, 'fields', [])
                code_field = None
                name_field = None
                for tf in target_fields:
                    if getattr(tf.semantics, 'business_key', False) and not code_field:
                        code_field = tf.db_column
                    if tf.id == 'name' and not name_field:
                        name_field = tf.db_column
                for cand in candidates:
                    # 数字 → id
                    if str(cand).isdigit():
                        try:
                            cur = ds.execute(f"SELECT id, code, name FROM {target_meta.table_name} WHERE id = ? LIMIT 1", (int(cand),))
                            row = cur.fetchone()
                            if row:
                                return {'id': row[0], 'code': row[1], 'name': row[2]}
                        except Exception:
                            pass
                    # 业务编码
                    if code_field:
                        try:
                            cur = ds.execute(f"SELECT id, code, name FROM {target_meta.table_name} WHERE {code_field} = ? LIMIT 1", (cand,))
                            row = cur.fetchone()
                            if row:
                                return {'id': row[0], 'code': row[1], 'name': row[2]}
                        except Exception:
                            pass
                    # 名称
                    if name_field and name_field != code_field:
                        try:
                            cur = ds.execute(f"SELECT id, code, name FROM {target_meta.table_name} WHERE {name_field} = ? LIMIT 1", (cand,))
                            row = cur.fetchone()
                            if row:
                                return {'id': row[0], 'code': row[1], 'name': row[2]}
                        except Exception:
                            pass
        return None

    def _get_enum_value_info(self, enum_type_id: str, code: str) -> Optional[Dict[str, Any]]:
        """获取枚举值详细信息（包括名称和维度）
        
        Args:
            enum_type_id: 枚举类型ID
            code: 枚举值编码
            
        Returns:
            Dict: 枚举值信息，包含 name, dimensions 等
        """
        try:
            sql = """
                SELECT code, name, name_en, dimensions 
                FROM enum_values 
                WHERE enum_type_id = ? AND code = ? AND is_active = 1
            """
            cursor = self.data_source.execute(sql, [enum_type_id, code])
            row = cursor.fetchone()
            if row:
                import json
                result = {
                    'code': row[0],
                    'name': row[1],
                    'name_en': row[2] or ''
                }
                if row[3]:
                    try:
                        result['dimensions'] = json.loads(row[3])
                    except:
                        result['dimensions'] = {}
                return result
        except Exception as e:
            logger.warning(f"[Validate] 获取枚举值信息失败: {enum_type_id}.{code} - {e}")
        return None

    def _preload_references(self, rows: List[tuple], headers: List[str],
                           parent_key_headers: Dict, obj, version_id: Optional[int] = None,
                           field_map: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
        """批量预加载外键引用，避免 N+1 查询问题

        优化策略：
        1. 收集所有需要查询的 (object_type, code/name) 组合
        2. 批量查询数据库
        3. 建立内存索引 {(object_type, code): record} 和 {(object_type, name): record}

        Args:
            rows: Excel 数据行
            headers: 列名列表
            parent_key_headers: 父对象键信息
            obj: 元对象
            version_id: 版本ID
            field_map: 表头到字段ID的映射 (header -> field_id)

        Returns:
            Dict: {(object_type, code_or_name): record} 内存索引
            同时支持 code 和 name 反查 (Excel 中可能填中文名而非编码)
        """

        lookup_index: Dict[tuple, Dict] = {}
        if not rows or not headers:
            return lookup_index

        object_codes: Dict[str, set] = {}

        for row in rows:
            for parent_header, parent_info in parent_key_headers.items():
                parent_code_idx = headers.index(parent_header) if parent_header in headers else -1
                if parent_code_idx >= 0 and parent_code_idx < len(row):
                    parent_code = row[parent_code_idx]
                    if parent_code:
                        parent_type = parent_info["parent_type"]
                        if parent_type not in object_codes:
                            object_codes[parent_type] = set()
                        object_codes[parent_type].add(parent_code)

            # [NEW v1.2.15 2026-06-19] 同时收集 name 作为 lookup key
            # Excel 中用户可能填中文名（如 "客户"、"采购管理"）而非业务编码
            # _convert_value 会优先尝试按 id、code 转换；失败时按 name 查 lookup_index
            for field in obj.fields:
                vh = self._get_value_help(field)
                if not vh:
                    continue
                vh_source = getattr(vh, 'source', None)
                if not vh_source or getattr(vh_source, 'type', None) != 'bo':
                    continue
                target_bo = getattr(vh_source, 'target_bo', None)
                if not target_bo:
                    continue
                # 找这个 field 对应的 header
                field_id = field.id
                field_name = field.name
                # 先按 field_id 找 header
                target_header = None
                if field_map:
                    for hdr, fid in field_map.items():
                        if fid == field_id:
                            target_header = hdr
                            break
                if not target_header:
                    for h in headers:
                        if h == field_name:
                            target_header = h
                            break
                if not target_header:
                    continue
                try:
                    idx = headers.index(target_header)
                except ValueError:
                    continue
                if idx >= len(row):
                    continue
                cell = row[idx]
                if cell is None or (isinstance(cell, str) and not cell.strip()):
                    continue
                # 拆解 "CODE - LABEL" 或 "name (id)" 或纯 name / code
                parts = self._parse_bo_cell_value(cell)
                if target_bo not in object_codes:
                    object_codes[target_bo] = set()
                for p in parts:
                    object_codes[target_bo].add(p)

            for field in obj.fields:
                # [FIX v1.2.28 2026-06-20] 跳过 virtual 字段 (storage=virtual 或 semantics.redundancy).
                # 这些字段值由其他字段自动派生 (例如 source_domain_id 从 source_bo_id 派生),
                # 不需要 (也不应该) 在 import 时做 FK 解析.
                # 之前逻辑会尝试解析 source_domain_id = record.get('code') →
                # 在 domain 表查 BO_AP_PAYMENT_BO_SUPPLIER_01 (relationship 自己的 code) → 找不到
                # → 7 条 "未找到外键对象" 警告 → 整个 row 被静默跳过, 无成功/失败明细
                if getattr(field, 'storage', None) == 'virtual':
                    continue
                if getattr(field.semantics, 'redundancy', None):
                    continue

                resolve_from = getattr(field.semantics, 'resolve_from_field', None)
                resolve_to_object = getattr(field.semantics, 'resolve_to_object', None)
                resolve_to_field = getattr(field.semantics, 'resolve_to_field', None)

                if not resolve_from and not resolve_to_object and not resolve_to_field:
                    vh = self._get_value_help(field)
                    if vh:
                        vh_source = getattr(vh, 'source', None)
                        if vh_source and getattr(vh_source, 'type', None) == 'bo':
                            resolve_to_object = getattr(vh_source, 'target_bo', None)
                            code_field = getattr(vh_source, 'code_field', None) or 'code'
                            if code_field and code_field != field.id:
                                resolve_from = code_field

                if resolve_from and (resolve_to_object or resolve_to_field):
                    # [FIX 2026-06-16] resolve_from 是字段ID(如 "domain_code"),
                    # 但 headers 中是字段的显示名(如 "领域编码")。
                    # 需要通过 field_map 找到对应的 header,再取列值。
                    resolve_from_idx = -1
                    if field_map:
                        for hdr, fid in field_map.items():
                            if fid == resolve_from:
                                resolve_from_idx = headers.index(hdr) if hdr in headers else -1
                                break
                    if resolve_from_idx < 0:
                        resolve_from_idx = headers.index(resolve_from) if resolve_from in headers else -1
                    if resolve_from_idx >= 0 and resolve_from_idx < len(row):
                        source_value = row[resolve_from_idx]
                        if source_value:
                            if resolve_to_object:
                                target_type = resolve_to_object
                            elif resolve_to_field:
                                # [FIX 2026-06-16 BMRD] resolve_to_field 也是字段ID
                                # (如 annotation.target_id 的 resolve_to_field='target_type'),
                                # 需要先通过 field_map 找到 header, 再取列值.
                                # 之前直接 headers.index(resolve_to_field) 找不到
                                # (因为 header 是 '关联对象类型' 不是 'target_type').
                                target_type_idx = -1
                                if field_map:
                                    for hdr, fid in field_map.items():
                                        if fid == resolve_to_field:
                                            target_type_idx = headers.index(hdr) if hdr in headers else -1
                                            break
                                if target_type_idx < 0:
                                    target_type_idx = headers.index(resolve_to_field) if resolve_to_field in headers else -1
                                if target_type_idx >= 0 and target_type_idx < len(row):
                                    target_type = row[target_type_idx]
                                    # [FIX 2026-06-16 BMRD] target_type 是从 Excel 取的,
                                    # 可能带 " - 中文" 标签 (例如 "service_module - 服务模块").
                                    # 在做 _preload_references 预加载 key 前先拆解为 code,
                                    # 否则 object_codes 用错 key 查询, 导致 target_id 解析失败.
                                    if target_type and isinstance(target_type, str) and ' - ' in target_type:
                                        target_type = target_type.split(' - ')[0].strip()
                                else:
                                    continue
                            else:
                                continue

                            if target_type:
                                if target_type not in object_codes:
                                    object_codes[target_type] = set()
                                object_codes[target_type].add(source_value)

        logger.info(f"[Preload] 需要预加载的对象类型: {list(object_codes.keys())}")
        logger.info(f"[Preload] 各类型编码数量: {[(k, len(v)) for k, v in object_codes.items()]}")

        for object_type, codes in object_codes.items():
            if not codes:
                continue
            try:
                # [NEW v1.2.15 2026-06-19] 按 code 和 name 分别查, 同时建 name 索引
                # 用户可能填中文名 (如 "客户"、"采购管理") 而非编码, 需要按 name 反查
                # 1) 按 code 查
                code_conditions = [
                    QueryCondition(field="code", operator="in", values=list(codes))
                ]
                if version_id is not None:
                    code_conditions.append(
                        QueryCondition(field="version_id", operator="eq", value=version_id)
                    )

                search_request = SearchRequest(
                    object_type=object_type,
                    conditions=code_conditions,
                    page=1,
                    page_size=len(codes) * 2,
                )
                result = self.query_service.search(search_request)

                for record in result.data:
                    code_value = record.get("code")
                    if code_value:
                        lookup_index[(object_type, code_value)] = record
                    # [NEW v1.2.15 2026-06-19] 同时建 name 索引
                    name_value = record.get("name")
                    if name_value:
                        lookup_index[(object_type, name_value)] = record

                logger.info(f"[Preload] 预加载 {object_type} (by code): 查询到 {len(result.data)} 条记录")

                # 2) 按 name 查 (补充: Excel 中用户可能填了 name 但 code 没匹配)
                #    提取 codes 中的非数字字符串作为 name 查询
                try:
                    from meta import get_meta_object as _get_meta
                except ImportError:
                    try:
                        from meta.core.models import get_meta_object as _get_meta
                    except ImportError:
                        _get_meta = None
                target_meta = _get_meta(object_type) if _get_meta else None
                if target_meta and hasattr(target_meta, 'table_name'):
                    target_fields = getattr(target_meta, 'fields', [])
                    name_db_col = None
                    for tf in target_fields:
                        if tf.id == 'name':
                            name_db_col = tf.db_column
                            break
                    if name_db_col:
                        # 收集 candidates 中非数字、非已按 code 命中的字符串
                        candidate_names = []
                        for c in codes:
                            if isinstance(c, str) and c and not c.isdigit():
                                # 跳过已找到的 (按 code 查的)
                                if (object_type, c) not in lookup_index:
                                    candidate_names.append(c)
                        if candidate_names:
                            try:
                                name_conditions = [
                                    QueryCondition(field=name_db_col, operator="in", values=candidate_names)
                                ]
                                if version_id is not None:
                                    name_conditions.append(
                                        QueryCondition(field="version_id", operator="eq", value=version_id)
                                    )
                                name_request = SearchRequest(
                                    object_type=object_type,
                                    conditions=name_conditions,
                                    page=1,
                                    page_size=len(candidate_names) * 2,
                                )
                                name_result = self.query_service.search(name_request)
                                for record in name_result.data:
                                    code_value = record.get("code")
                                    name_value = record.get("name")
                                    if code_value:
                                        lookup_index[(object_type, code_value)] = record
                                    if name_value:
                                        lookup_index[(object_type, name_value)] = record
                                logger.info(f"[Preload] 预加载 {object_type} (by name): 候选 {len(candidate_names)} 条, 命中 {len(name_result.data)}")
                            except Exception as e2:
                                logger.warning(f"[Preload] 按 name 预加载 {object_type} 失败: {e2}")

            except Exception as e:
                logger.warning(f"[Preload] 预加载 {object_type} 失败: {e}")

        logger.info(f"[Preload] 预加载完成，总索引条目: {len(lookup_index)}")
        return lookup_index

    def _find_from_index(self, lookup_index: Dict[tuple, Dict], 
                         object_type: str, code: str) -> Optional[Dict]:
        """从内存索引中查找记录

        Args:
            lookup_index: 预加载的内存索引
            object_type: 对象类型
            code: 编码值

        Returns:
            Optional[Dict]: 找到的记录，或 None
        """
        return lookup_index.get((object_type, code))

    def _import_sheet(self, file_path: str, sheet_info: Dict[str, Any],
                      conflict_strategy: str, context: Optional[Dict[str, Any]] = None,
                      progress_callback: Optional[callable] = None,
                      type_progress_base: int = 0,
                      type_progress_weight: int = 100,
                      force_override_explicit_mode: bool = False) -> Dict[str, Any]:
        """导入单个Sheet的数据

        Args:
            file_path: Excel文件路径
            sheet_info: Sheet信息
            conflict_strategy: 冲突处理策略
            context: 导入上下文，包含version_id和product_id等
            progress_callback: 进度回调函数
            type_progress_base: 该类型的基础进度（0-100中的起始值）
            type_progress_weight: 该类型的进度权重（占100的比例）
        """

        context = context or {}

        frontend_version_id = context.get('version_id')
        logger.info(f"[Import] 前端传入的版本ID: {frontend_version_id}, context keys: {list(context.keys())}")

        meta = self._read_meta_sheet(file_path)
        excel_product_code = meta.get('产品编码') or meta.get('产品线编码')
        excel_version_code = meta.get('版本编码')
        # [FIX BUG-V053 2026-07-10] 直接读 "版本ID" 字段 (v1.2.x export 写在 row 12)
        excel_version_id = meta.get('版本ID')
        if excel_version_id and str(excel_version_id).strip().isdigit():
            excel_version_id = int(str(excel_version_id).strip())

        logger.info(f"[Import] Excel元数据表信息: product_code={excel_product_code}, version_code={excel_version_code}, version_id={excel_version_id}")

        if frontend_version_id:
            logger.info(f"[Import] 使用前端传入的version_id={frontend_version_id}，忽略Excel元数据表中的版本")
            if excel_product_code or excel_version_code:
                logger.warning(f"[Import] [WARNING] 前端传入的版本ID({frontend_version_id})与Excel元数据表版本({excel_version_code})可能不一致，将使用前端版本")
        elif excel_version_id:
            # [FIX BUG-V053 2026-07-10] 优先用 "版本ID" 直接作为 version_id (最精确)
            context['version_id'] = excel_version_id
            logger.info(f"[Import] 从Excel元数据表《版本ID》直接读取 version_id={excel_version_id}")
        elif excel_product_code and excel_version_code:
            resolved_version_id = self._resolve_version_id(excel_product_code, excel_version_code)
            if resolved_version_id:
                logger.info(f"[Import] 从Excel元数据表解析出version_id={resolved_version_id}")
                context['version_id'] = resolved_version_id
                context['product_code'] = excel_product_code
                context['version_code'] = excel_version_code
            else:
                logger.warning(f"[Import] 无法从Excel元数据表(product={excel_product_code}, version={excel_version_code})解析出version_id")
        else:
            logger.info(f"[Import] 前端未传入version_id，Excel元数据表也无可用版本信息，将不指定版本导入")
        
        object_type = sheet_info["object_type"]
        obj = registry.get(object_type)
        if not obj:
            return {"success": 0, "failed": 0, "errors": [{"message": "Object not found"}]}
        
        wb = None
        try:
            wb = load_workbook(file_path, read_only=True, data_only=True)
            ws = wb[sheet_info["name"]]
            rows = list(ws.iter_rows(values_only=True))
        except Exception as e:
            return {"success": 0, "failed": 0, "errors": [{"message": str(e)}]}
        finally:
            # [FIX V049 2026-07-05] 即使 exceptions 也强制关闭 wb, 避免 FD leak
            #   背景: read_only 模式每个 wb 持有 3-5 个临时文件 FD, except 路径不 close 会泄漏
            #   跟 import_cascade 的修复 (line 5641) 保持一致
            if wb is not None:
                try:
                    wb.close()
                except Exception:
                    pass
            import gc
            gc.collect()
        
        if len(rows) < 2:
            return {"success": 0, "failed": 0, "errors": []}

        headers = [str(h).strip() if h is not None else "" for h in rows[0]]
        field_map = self._auto_map_fields(obj, headers)

        parent_key_headers = self._get_parent_key_headers(obj, headers)

        # [SYMBOL] 调试日志：打印 parent_key_headers
        if parent_key_headers:
            logger.info(f"[Import] parent_key_headers for {object_type}: {parent_key_headers}")

        has_operation_mode = "操作模式" in headers
        operation_mode_idx = headers.index("操作模式") if has_operation_mode else -1
        # [NEW v1.2.16 2026-06-19] 找到 code/name 列下标, 用于成功/跳过明细兜底
        # 即便 record 在 update 时被清理了 (parent_key 移除), 也能从原 Excel 行取到 code/name
        # 不同 sheet 用不同列名: 编码 (默认) / 关系编码 (relationship) / 关联对象编码 (annotation)
        code_col_candidates = ["编码", "关系编码", "关联对象编码", "业务编码"]
        name_col_candidates = ["名称", "关联对象名称", "业务名称", "业务对象名称"]
        code_col_idx = -1
        name_col_idx = -1
        for cn in code_col_candidates:
            if cn in headers:
                code_col_idx = headers.index(cn)
                break
        for nn in name_col_candidates:
            if nn in headers:
                name_col_idx = headers.index(nn)
                break

        # [BUG-V041 2026-07-04] 业务键字段发现: 找 obj 的 business_key 字段
        # 之前只查 record.code, 对没有 code 字段的对象 (例 user 只有 username, business_key=true)
        # 业务编码展示为空, 因为 row[code_col_idx] 找不到, record.get("code") 也是空.
        # 修复: 找 obj 的 business_key 字段 (通常是第一个非 virtual), 优先用 record[bk_field_id]
        _bk_field_ids = []
        for _f in obj.fields:
            try:
                if getattr(_f.semantics, 'business_key', False) and _f.storage.value != 'virtual':
                    _bk_field_ids.append(_f.id)
            except Exception:
                pass

        def _get_row_code(row, record=None):
            """从原 Excel 行取业务编码 (兜底). 优先级:
              1) record.code / record.id_code (向后兼容历史调用)
              2) record[business_key_field] (例 user.username, 修复 BUG-V041)
              3) row[code_col_idx] (Excel 列兜底)
            """
            if record:
                rec_code = record.get("code") or record.get("id_code")
                if rec_code and isinstance(rec_code, str) and rec_code.strip():
                    return rec_code.strip()
                # [BUG-V041 2026-07-04] 业务键字段回退 (无 code 字段的对象: user/role 等)
                for bk_id in _bk_field_ids:
                    bk_val = record.get(bk_id)
                    if bk_val and isinstance(bk_val, str) and bk_val.strip():
                        return bk_val.strip()
                    if bk_val is not None and not isinstance(bk_val, str):
                        return str(bk_val).strip()
            if code_col_idx >= 0 and code_col_idx < len(row):
                v = row[code_col_idx]
                return str(v).strip() if v is not None else ""
            return ""
        def _get_row_name(row, record=None):
            """从原 Excel 行取名称 (兜底). 优先级:
              1) record.name / record.display_name
              2) record[business_key_field] (若无 name 字段, 用 business_key 兜底)
              3) row[name_col_idx]
            """
            if record:
                rec_name = record.get("name") or record.get("display_name")
                if rec_name and isinstance(rec_name, str) and rec_name.strip():
                    return rec_name.strip()
                # [BUG-V041 2026-07-04] business_key 字段回退 (无 name 字段的对象)
                for bk_id in _bk_field_ids:
                    bk_val = record.get(bk_id)
                    if bk_val and isinstance(bk_val, str) and bk_val.strip():
                        return bk_val.strip()
            if name_col_idx >= 0 and name_col_idx < len(row):
                v = row[name_col_idx]
                return str(v).strip() if v is not None else ""
            return ""

        logger.info(f"[Import] {object_type}导入 - headers: {headers[:10]}, has_operation_mode={has_operation_mode}")
        logger.info(f"[Import] {object_type}导入 - field_map: {field_map}")

        # [SYMBOL] 性能优化：批量预加载外键引用
        lookup_version_id = context.get('version_id')
        lookup_index = self._preload_references(rows[1:], headers, parent_key_headers, obj, lookup_version_id, field_map)

        success_count = 0
        failed_count = 0
        skipped_count = 0
        deleted_count = 0
        # [NEW v1.2.3 2026-06-17] 拆分 created / updated 统计，给前端第四步骤用
        created_count = 0
        updated_count = 0
        errors = []
        warnings = []
        # [NEW v1.2.14 2026-06-19] 成功/跳过明细 (前端第 4 步成功/跳过 subtab 用)
        # 限制最多 100 条 (避免响应体过大), 超出部分用 +N 表示
        successes = []
        skipped_items = []
        _MAX_DETAIL = 100

        # [NEW v1.2.14 2026-06-19] Helper: 记录成功项明细
        def _record_success_item(items, row_num, operation, record, max_count, code_override=None, name_override=None):
            if len(items) < max_count:
                # [FIX v1.2.16 2026-06-20] 优先级:
                # 1) code_override 非空 (来自 row) 优先
                # 2) record.code/name (来自 import 解析)
                # 3) 用空字符串兜底
                if code_override:
                    code_val = code_override
                else:
                    code_val = record.get("code") or record.get("id_code") or ""
                if name_override:
                    name_val = name_override
                else:
                    name_val = record.get("name") or record.get("display_name") or ""
                items.append({
                    "row": row_num,
                    "operation": operation,
                    "code": code_val,
                    "name": name_val
                })

        # [NEW v1.2.14 2026-06-19] Helper: 记录跳过项明细
        def _record_skipped_item(items, row_num, operation, record, reason, max_count, code_override=None, name_override=None):
            if len(items) < max_count:
                if code_override:
                    code_val = code_override
                else:
                    code_val = record.get("code") or record.get("id_code") or ""
                if name_override:
                    name_val = name_override
                else:
                    name_val = record.get("name") or record.get("display_name") or ""
                items.append({
                    "row": row_num,
                    "operation": operation,
                    "code": code_val,
                    "name": name_val,
                    "reason": reason
                })

        total_rows = len(rows) - 1
        type_name = obj.name or object_type
        
        progress_stages = [0.2, 0.4, 0.6, 0.8, 1.0]
        progress_stage_index = 0
        
        for idx, row in enumerate(rows[1:]):
            row_num = idx + 2

            # [FIX 2026-06-16 BMRD] 空行过滤: Excel 中常出现整行除"操作模式"列外全空的
            # 残留行 (例如用户复制粘贴模板后未填数据). 之前会触发 create() 失败,
            # 整 sheet 事务回滚, 真正的数据 (R1) 也跟着丢失.
            # 判定标准: 除"操作模式"列外, 其它列值全为 None 或空白字符串.
            if not row or all(
                (cell is None) or (isinstance(cell, str) and not cell.strip())
                for col_idx, cell in enumerate(row)
                if col_idx != operation_mode_idx
            ):
                logger.info(f"[Import] {object_type} row={row_num} 跳过空行 (除操作模式外全空)")
                skipped_count += 1
                continue

            if progress_callback and total_rows > 0:
                current_progress = (idx + 1) / total_rows
                while progress_stage_index < len(progress_stages) and current_progress >= progress_stages[progress_stage_index]:
                    stage_percent = int(type_progress_base + progress_stages[progress_stage_index] * type_progress_weight)
                    progress_callback({
                        'progress': min(99, stage_percent),
                        'current_type': object_type,
                        'current_type_name': type_name,
                        'total_types': 0,
                        'current_index': 0,
                        'message': '正在导入 {0}: {1}/{2} 行 ({3}%)'.format(
                            type_name, idx + 1, total_rows, int(progress_stages[progress_stage_index] * 100))
                    })
                    progress_stage_index += 1

            record = {}

            operation_mode = "create"
            operation_mode_explicit = False
            if has_operation_mode and operation_mode_idx >= 0 and operation_mode_idx < len(row):
                mode_value = row[operation_mode_idx]
                if mode_value and str(mode_value).strip():
                    # [SSOT 2026-06-08] 使用 _parse_operation_mode_from_label 统一解析
                    parsed = self._parse_operation_mode_from_label(mode_value)
                    if parsed is not None:
                        operation_mode = parsed
                        operation_mode_explicit = True
                    # 无法识别时保留默认 "create"，不再用 key_part 兜底
                else:
                    operation_mode = "create"

            # [FIX 2026-06-24] force_override_explicit_mode=True 时, 只对 Excel 操作模式="update"的行做 override
            # 适用场景: 用户希望前端 radio (upsert/update_only/skip) 控制"更新"行为, 但保留 Excel 显式 create/delete 行
            # 原因: update 行歧义最大 (可能希望"不存在则创建"), create/delete 是显式意图, 不应被覆盖
            # [V2.1.8 FIX 2026-06-24] 不要把 op_mode 改成 create/skip!
            #   改成 create 会让权限检查走 create_parent 路径 (检查 sub_domain scope),
            #   对关系类对象的跨域场景会拒掉 (例如 TEST888 scope=domain=703, 但 source BO
            #   的 sub_domain 在 FINANCE 706, create_parent 检查失败).
            #   正确做法: 保持 op_mode="update" 但 operation_mode_explicit=False,
            #   让下面的 update 分支按 conflict_strategy 分流:
            #     - upsert → _upsert_record (有则更新, 无则创建)
            #     - update_only → _update_record (只更新, 无则报错)
            #     - skip → _update_record 抛错被捕获为 skip 语义
            # [V2.1.11 FIX 2026-06-24] 之前 c94c4d8 commit 在解 fk_display_code 列冲突时
            #   误把 V2.1.8 的修改回滚, 导致:
            #     - operation_mode 被改成 'create' / 'update' / 'skip'
            #     - _filter_import_record 看到 is_create=True 把 id 等 system fields 过滤掉
            #     - annotation row=9 (id=108) upsert 时拿不到 id, _find_existing_record 返回 None,
            #       走 create 路径, 报"关联对象ID 不能为空"
            #   修复: 重新恢复 V2.1.8 的"仅清 explicit, 不改 op_mode"语义
            # [MERGE FIX 2026-06-24] merge main 时保留 V2.1.11 详细注释 (c94c4d8 regression 来龙去脉)
            if force_override_explicit_mode and operation_mode_explicit and operation_mode == "update":
                logger.info(f"[Import] force_override_explicit_mode=True 且 Excel 操作模式='update', 按 conflict_strategy='{conflict_strategy}' 处理 (保持 op_mode=update)")
                # [V2.1.8/V2.1.11] 仅清除 explicit 标记, 不改变 op_mode
                operation_mode_explicit = False
            elif force_override_explicit_mode and operation_mode_explicit:
                # create / delete 行: 保留 Excel 显式意图, 不 override
                logger.info(f"[Import] force_override_explicit_mode=True 但 Excel 操作模式='{operation_mode}' 显式, 尊重 Excel 意图")
            
            for col_idx, header in enumerate(headers):
                if header == "操作模式":
                    continue
                if header and header in field_map:
                    field_id = field_map[header]
                    value = row[col_idx] if col_idx < len(row) else None
                    meta_field = obj.get_field(field_id)
                    if meta_field and value is not None:
                        value = self._convert_value(value, meta_field)
                        # [FIX 2026-06-17] 枚举字段: 拆解 "CODE - LABEL" 格式为 CODE
                        # Excel 导出的枚举值格式为 "PULL - 拉"，但数据库只存 CODE "PULL"
                        # _parse_enum_display_to_code 之前只在验证阶段调用，字段赋值时未调用
                        enum_type_ref = getattr(meta_field.semantics, 'enum_type_ref', None) or (
                            hasattr(meta_field, 'ui') and getattr(meta_field.ui, 'enum_type', None)
                        )
                        if not enum_type_ref:
                            enum_type_ref = self._get_enum_type_id_from_value_help(meta_field)
                        if enum_type_ref and isinstance(value, str):
                            value = self._parse_enum_display_to_code(value)
                    record[field_id] = value

            for parent_header, parent_info in parent_key_headers.items():
                parent_code_idx = headers.index(parent_header) if parent_header in headers else -1
                logger.debug(f"[Import] 检查父对象列: header={parent_header}, idx={parent_code_idx}")
                if parent_code_idx >= 0 and parent_code_idx < len(row):
                    parent_code = row[parent_code_idx]
                    logger.debug(f"[Import] 父对象编码: {parent_header}={parent_code}")
                    if parent_code:
                        parent_id_field = parent_info["id_field"]
                        if parent_id_field not in record or record.get(parent_id_field) is None:
                            parent_obj = registry.get(parent_info["parent_type"])
                            if parent_obj:
                                # [SYMBOL] 性能优化：使用预加载的内存索引替代数据库查询
                                parent_record = self._find_from_index(lookup_index, parent_info["parent_type"], parent_code)
                                if parent_record:
                                    record[parent_id_field] = parent_record.get("id")
                                    logger.info(f"[Import] 解析父对象成功: {parent_id_field}={parent_record.get('id')}")
                                else:
                                    logger.warning(f"[Import] 未找到父对象: {parent_info['parent_type']}.code={parent_code}")

            # [P1-10 2026-11-21] 受限导入注入父单据字段（如 negotiation_id）。
            # 父键后写覆盖，避免上传文件篡改父单据；字段不存在则忽略。
            _parent_fields = context.get('parent_fields') or {}
            if _parent_fields:
                _valid_field_ids = {f.id for f in obj.fields}
                record.update({
                    key: value for key, value in _parent_fields.items()
                    if key in _valid_field_ids})

            # [FIX 2026-06-16 BMRD] 先过滤, 再做动态 FK 解析
            # 之前 FK 解析在过滤之前, 导致解析出来的 target_id (import_visible=false) 被过滤掉
            # 导致创建时报 "关联对象ID 不能为空" 错
            record = self._filter_import_record(record, obj, operation_mode)

            # 外键解析：根据 resolve_from_field 和 resolve_to_object/resolve_to_field 自动解析外键ID
            # 借鉴 SAP @ObjectModel.foreignKey.association 注解
            # 支持两种模式：
            #   1. 静态模式: resolve_to_object = "business_object" （硬编码目标对象类型）
            #   2. 动态模式: resolve_to_field = "target_type"  （从同记录另一字段取目标类型，用于多态外键）
            # [FIX 2026-06-16 BMRD] 在 filter 之后做 FK 解析, 这样解析出来的 FK ID 不会被 filter 掉
            # 同时确保 resolve_from 字段 (如 target_code, 是 parent_key + resolve_from_source) 已经被保留
            for field in obj.fields:
                resolve_from = getattr(field.semantics, 'resolve_from_field', None)
                resolve_to_object = getattr(field.semantics, 'resolve_to_object', None)
                resolve_to_field = getattr(field.semantics, 'resolve_to_field', None)

                if not resolve_from and not resolve_to_object and not resolve_to_field:
                    vh = self._get_value_help(field)
                    if vh:
                        vh_source = getattr(vh, 'source', None)
                        if vh_source and getattr(vh_source, 'type', None) == 'bo':
                            resolve_to_object = getattr(vh_source, 'target_bo', None)
                            code_field = getattr(vh_source, 'code_field', None) or 'code'
                            if code_field and code_field != field.id:
                                resolve_from = code_field

                if resolve_from and (resolve_to_object or resolve_to_field):
                    # [FIX 2026-06-16 BMRD] 不仅检查 None, 还检查值是否为有效整数 ID
                    # Excel 中 '源业务对象' 列的值是中文名 (如 '供应商'), 不是 ID
                    # 这种情况下应从 resolve_from_field (如 source_code) 重新解析
                    current_value = record.get(field.id)
                    needs_resolve = current_value is None
                    if current_value is not None and field.field_type.value in ('integer', 'int'):
                        try:
                            int(current_value)
                        except (ValueError, TypeError):
                            needs_resolve = True
                    # [NEW v1.2.15 2026-06-19] 如果 current_value 是字符串 (name 或 "code - name" 残留),
                    # 也需要重查; 因为此时字段 type=integer, 但 record 里塞了 string, validate 会失败
                    if current_value is not None and isinstance(current_value, str) and field.field_type.value in ('integer', 'int'):
                        needs_resolve = True
                    # [FIX v1.2.18g 2026-06-20] 支持多种 resolve_from 候选字段
                    # 旧逻辑只从 resolve_from_field (如 source_code) 取值, 但 record 实际可能
                    # 用 source_bo_code / source_bo_name / source_code 多种命名, 需依次回退
                    if needs_resolve:
                        # 候选 resolve_from 字段 (按常见命名顺序)
                        candidate_resolve_froms = []
                        if resolve_from:
                            candidate_resolve_froms.append(resolve_from)
                        # 从 schema 中找所有同名字段 (source_bo_code / source_code / source_bo_name 等)
                        for f in obj.fields:
                            for prefix in ['source_bo_code', 'source_code', 'source_bo_name',
                                          'target_bo_code', 'target_code', 'target_bo_name']:
                                if f.id == prefix and f.id not in candidate_resolve_froms:
                                    candidate_resolve_froms.append(f.id)
                        # 取第一个非空值
                        source_value = None
                        actual_resolve_from = None
                        for cand in candidate_resolve_froms:
                            v = record.get(cand)
                            if v is not None and str(v).strip():
                                source_value = v
                                actual_resolve_from = cand
                                break
                        # [FIX v1.2.18i 2026-06-20] 兜底: 候选字段都为空时,
                        # 直接用 FK 字段当前值 (如 source_bo_id='TEST885') 去查 code/name。
                        # 场景: Excel 只有 '源业务对象' 列且填的是编码, 没有 source_code/source_bo_code 列。
                        if not source_value and current_value is not None:
                            source_value = current_value
                            actual_resolve_from = field.id
                        if source_value:
                            if resolve_to_field:
                                dynamic_type = record.get(resolve_to_field)
                                # [FIX 2026-06-16 BMRD] dynamic_type (如 target_type) 可能带
                                # " - 中文" 标签 (例如 "service_module - 服务模块"),
                                # _find_from_index 用它作 key 查 lookup_index, 必须先拆解.
                                if dynamic_type and isinstance(dynamic_type, str) and ' - ' in dynamic_type:
                                    dynamic_type = dynamic_type.split(' - ')[0].strip()
                                if dynamic_type:
                                    # [NEW v1.2.15 2026-06-19] 多 key 查找 (id/code/name)
                                    target_record = self._resolve_bo_lookup(source_value, dynamic_type, lookup_index, self.data_source)
                                    if target_record:
                                        record[field.id] = target_record.get('id')
                                        logger.info(f"[Import] 动态外键解析成功: {field.id}={record[field.id]} ({dynamic_type}.code={source_value})")
                                    else:
                                        logger.warning(f"[Import] 未找到动态外键对象: {dynamic_type}.code={source_value}")
                                else:
                                    logger.warning(f"[Import] 动态外键类型字段为空: resolve_to_field={resolve_to_field}")
                            elif resolve_to_object:
                                # [NEW v1.2.15 2026-06-19] 多 key 查找 (id/code/name)
                                target_record = self._resolve_bo_lookup(source_value, resolve_to_object, lookup_index, self.data_source)
                                if target_record:
                                    record[field.id] = target_record.get('id')
                                    logger.info(f"[Import] 外键解析成功: {field.id}={record[field.id]} ({resolve_to_object}.code={source_value})")
                                else:
                                    logger.warning(f"[Import] 未找到外键对象: {resolve_to_object}.code={source_value} | row={row_num} | record keys={list(record.keys())} | source_value type={type(source_value)} | actual_resolve_from={actual_resolve_from}")

            if context:
                valid_fields = set()
                for f in obj.fields:
                    valid_fields.add(f.id)

                logger.info(f"[Import] context before adding to record: version_id={context.get('version_id')}")
                logger.info(f"[Import] valid_fields includes 'version_id': {'version_id' in valid_fields}")

                for ctx_key, ctx_value in context.items():
                    if ctx_key in valid_fields and ctx_key not in record:
                        logger.info(f"[Import] 添加context字段到record: {ctx_key}={ctx_value}")
                        record[ctx_key] = ctx_value

            logger.info(f"[Import] 最终record中的version_id: {record.get('version_id')}")
            logger.info(f"[Import] operation_mode={operation_mode}, conflict_strategy={conflict_strategy}")

            # [SYMBOL] 关键修复：如果record中没有version_id但context中有，强制添加
            if record.get('version_id') is None and context.get('version_id') is not None:
                logger.info(f"[Import] [SYMBOL] 强制添加version_id={context.get('version_id')}到record")
                record['version_id'] = context.get('version_id')

            try:
                if operation_mode == "delete":
                    logger.info(f"[Import] 执行删除操作")
                    try:
                        # [FIX v1.2.41 2026-06-21] 检查 _delete_record 的 ActionResult 返回值
                        # 之前: 忽略返回值, 权限拦截 (ActionResult.fail) 被当作成功
                        # [FIX 2026-06-24] force_cascade=True: 让 import 流程默认 cascade 删子级
                        # 避免 "父级 delete + 子级 update" 混合模式下父级被 RESTRICT 拒绝
                        delete_result = self._delete_record(object_type, record, obj.import_export, force_cascade=True)
                        if delete_result is not None and hasattr(delete_result, 'success') and not delete_result.success:
                            # 权限拦截或其他业务失败 (如 WriteScopeDenied)
                            failed_count += 1
                            err_msg = getattr(delete_result, 'message', None) or getattr(delete_result, 'error', None) or '删除失败'
                            errors.append({"row": row_num, "operation": operation_mode, "field": "编码", "value": record.get("code", ""), "message": str(err_msg)})
                        else:
                            deleted_count += 1
                            success_count += 1
                            _record_success_item(successes, row_num, "delete", record, _MAX_DETAIL, code_override=_get_row_code(row, record), name_override=_get_row_name(row, record))
                    except ValueError as ve:
                        # [FIX v1.2.18 2026-06-20] 删除不存在的记录只推到 warnings (不再推 skipped)
                        # 原因: skipped 会让前端合并入 "成功" tab, 但删除失败不是成功也不是 skip, 是告警
                        logger.warning(f"[Import] 删除记录不存在，作为告警: {ve}")
                        # 不增加 skipped_count (避免前端把告警合并到成功 tab)
                        warnings.append({
                            "row": row_num,
                            "operation": operation_mode,
                            "field": "编码",
                            "value": record.get("code", ""),
                            "message": f"记录不存在: {ve}",
                            "severity": "warning"
                        })
                elif operation_mode == "skip":
                    logger.info(f"[Import] 跳过记录")
                    skipped_count += 1
                    _record_skipped_item(skipped_items, row_num, "skip", record, "操作模式为跳过", _MAX_DETAIL, code_override=_get_row_code(row, record), name_override=_get_row_name(row, record))
                    continue
                elif operation_mode == "create":
                    logger.info(f"[Import] 执行新增操作")
                    if 'version_id' not in record and context.get('version_id'):
                        record['version_id'] = context.get('version_id')
                    logger.info(f"[Import] 新增数据中version_id={record.get('version_id')}")

                    # [FIX 2026-07-10] 关系对象"源+目标+类型+方向"重复检查降级为 warning
                    # 背景: 业务上允许同一对 src+tgt 存在多条不同方向/类型的关系
                    #   例如 (A->B, GENERATES+PUSH) 和 (A->B, REFERENCES+PUSH) 都是合法的
                    #   所以导入时遇到重复组合只告警, 不阻止保存
                    if object_type == "relationship":
                        source_bo_id = record.get('source_bo_id')
                        target_bo_id = record.get('target_bo_id')
                        rel_type = record.get('relation_type')
                        rel_dir = record.get('relation_direction')
                        if source_bo_id and target_bo_id and (rel_type or rel_dir):
                            try:
                                dup_query = f"""SELECT id, code FROM {obj.table_name}
                                    WHERE version_id = ? AND source_bo_id = ?
                                    AND target_bo_id = ?"""
                                dup_params = [record.get('version_id'), source_bo_id, target_bo_id]
                                if rel_type:
                                    dup_query += " AND relation_type = ?"
                                    dup_params.append(rel_type)
                                if rel_dir:
                                    dup_query += " AND relation_direction = ?"
                                    dup_params.append(rel_dir)
                                dup_cursor = self.data_source.execute(dup_query, tuple(dup_params))
                                dup_rows = dup_cursor.fetchall()
                                for dup_row in dup_rows:
                                    warnings.append({
                                        "row": row_num,
                                        "operation": operation_mode,
                                        "field": "关系组合",
                                        "value": f"{record.get('source_code','?')}->{record.get('target_code','?')} ({rel_type or '-'}, {rel_dir or '-'})",
                                        "message": f"【重复关系告警】已存在相同 源+目标+类型+方向 的关系 (code={dup_row[1]}, id={dup_row[0]}), 但仍会创建新记录",
                                        "severity": "warning"
                                    })
                                    break
                            except Exception as e:
                                logger.warning(f"[Import] 关系重复检测异常: {e}")

                    # [FIX BUG-V053b 2026-07-10] upsert 路径不要先生成 code
                    # 原因: 如果先生成 code, _upsert_record 内部 _find_existing_record 会用错
                    #   误的新 code 查找 (找不到), 然后走 create 分支, 撞上 unique index 冲突
                    # 修复: 仅当直接 create 分支才先生成 code; upsert 分支让 _upsert_record 内部处理
                    #   (找到已存在记录则 update, 找不到则 _upsert_record 内部生成新 code)
                    is_upsert_path = (conflict_strategy == "upsert" and not operation_mode_explicit)

                    if not is_upsert_path:
                        # [FIX v1.2.33 2026-06-21] 如果 code 为空且对象有 key_template，自动生成 code
                        # 此逻辑与 _upsert_record (L6114-6122) 一致，但显式 create 路径不经过 _upsert_record
                        code_value = record.get('code', '')
                        if (not code_value or not str(code_value).strip()):
                            kt_code = self._auto_generate_code_from_key_template(object_type, record)
                            if kt_code:
                                record['code'] = kt_code
                                logger.info(f"[Import] Key template auto-generated code: {kt_code}")

                    # [FIX v1.2.18l 2026-06-20] 当 Excel 中显式填写了 create 时，按 create 语义执行（不 upsert）
                    # conflict_strategy=upsert 只在未显式指定操作模式时生效
                    if is_upsert_path:
                        logger.info(f"[Import] conflict_strategy=upsert，使用 upsert 处理可能已存在的记录 (code 保留为空，由 _upsert_record 内部处理)")
                        upsert_result = self._upsert_record(object_type, record, obj.import_export)
                        if upsert_result["success"]:
                            success_count += 1
                            op = upsert_result.get("operation", "create")
                            # [NEW v1.2.3 2026-06-17] 拆分 created / updated 统计
                            if op == "create":
                                created_count += 1
                            else:
                                updated_count += 1
                            _record_success_item(successes, row_num, op, record, _MAX_DETAIL, code_override=_get_row_code(row, record), name_override=_get_row_name(row, record))
                        else:
                            failed_count += 1
                            errors.append({"row": row_num, "operation": operation_mode, "field": "编码", "value": record.get("code", ""), "message": upsert_result.get("error", "Upsert failed")})
                    else:
                        # [V007.20 2026-07-06] 批量导入传 skip_audit=True
                        # 背景: 1w+ annotation import 每条默认带 audit (CREATE), 业务
                        #       INSERT + audit INSERT 都走 WriteQueue 单写线程,
                        #       撞锁 + write_queue 排队爆, 业务卡 40% (HANDOFF_V007_20_BUSY_TIMEOUT.md)
                        # 修法: 批量导入不写细粒度 audit (导入本身就是审计事件),
                        #       在 import_cascade 结束时写 1 条 BATCH_IMPORT summary
                        result = self.manage_service.create(CreateRequest(
                            object_type=object_type,
                            data=record,
                            skip_audit=True,
                        ))
                        if result.success:
                            success_count += 1
                            created_count += 1
                            _record_success_item(successes, row_num, "create", record, _MAX_DETAIL, code_override=_get_row_code(row, record), name_override=_get_row_name(row, record))
                        else:
                            failed_count += 1
                            errors.append({"row": row_num, "operation": operation_mode, "field": "编码", "value": record.get("code", ""), "message": result.message or "创建失败"})
                elif operation_mode == "update":
                    # [SYMBOL] 关键修复：如果 conflict_strategy=upsert，执行 upsert 而不是更新
                    # [FIX v1.2.18l 2026-06-20] Excel 中显式 update 时，按 update 语义执行（不 upsert）
                    if conflict_strategy == "upsert" and not operation_mode_explicit:
                        logger.info(f"[Import] 执行upsert操作 (operation_mode=update 但 conflict_strategy=upsert)")
                        if 'version_id' not in record and context.get('version_id'):
                            record['version_id'] = context.get('version_id')
                        upsert_result = self._upsert_record(object_type, record, obj.import_export)
                        if upsert_result["success"]:
                            success_count += 1
                            op = upsert_result.get("operation", "update")
                            if op == "create":
                                created_count += 1
                            else:
                                updated_count += 1
                            _record_success_item(successes, row_num, op, record, _MAX_DETAIL, code_override=_get_row_code(row, record), name_override=_get_row_name(row, record))
                        else:
                            failed_count += 1
                            errors.append({"row": row_num, "operation": operation_mode, "field": "编码", "value": record.get("code", ""), "message": upsert_result.get("error", "Upsert failed")})
                    else:
                        logger.info(f"[Import] 执行更新操作")
                        # [FIX v1.2.22 2026-06-20] 检查 _update_record 返回值
                        # 之前无条件 +1, 即使 WriteScopeDenied 也会被算作成功
                        try:
                            update_result = self._update_record(object_type, record, obj.import_export)
                        except ValueError as ve:
                            # 业务键找不到等业务错误
                            failed_count += 1
                            errors.append({"row": row_num, "operation": operation_mode, "field": "编码", "value": record.get("code", ""), "message": str(ve)})
                            continue
                        if update_result and update_result.success:
                            success_count += 1
                            updated_count += 1
                            _record_success_item(successes, row_num, "update", record, _MAX_DETAIL, code_override=_get_row_code(row, record), name_override=_get_row_name(row, record))
                        else:
                            # [WriteScope] DENY, FK scope violation, 业务校验失败
                            failed_count += 1
                            msg = update_result.message if update_result else "更新失败"
                            errors.append({"row": row_num, "operation": operation_mode, "field": "编码", "value": record.get("code", ""), "message": msg})
                else:
                    logger.info(f"[Import] 执行upsert操作 (conflict_strategy={conflict_strategy})")
                    # [SYMBOL] 确保version_id存在
                    if 'version_id' not in record and context.get('version_id'):
                        record['version_id'] = context.get('version_id')
                    logger.info(f"[Import] upsert数据中version_id={record.get('version_id')}")
                    if conflict_strategy == "upsert":
                        upsert_result = self._upsert_record(object_type, record, obj.import_export)
                        if upsert_result["success"]:
                            success_count += 1
                            op = upsert_result.get("operation", "upsert")
                            if op == "create":
                                created_count += 1
                            else:
                                updated_count += 1
                            _record_success_item(successes, row_num, op, record, _MAX_DETAIL, code_override=_get_row_code(row, record), name_override=_get_row_name(row, record))
                        else:
                            failed_count += 1
                            errors.append({"row": row_num, "operation": operation_mode, "field": "编码", "value": record.get("code", ""), "message": upsert_result.get("error", "Upsert failed")})
                    elif conflict_strategy == "update_only":
                        # [FIX v1.2.42 2026-06-21] 只更新存在记录，不存在则跳过
                        existing = self._find_existing_record(object_type, record, record.get('version_id'))
                        if existing:
                            update_result = self._update_record(object_type, record, obj.import_export)
                            if update_result is not None and hasattr(update_result, 'success') and not update_result.success:
                                failed_count += 1
                                msg = getattr(update_result, 'message', None) or getattr(update_result, 'error', None) or '更新失败'
                                errors.append({"row": row_num, "operation": "update", "field": "编码", "value": record.get("code", ""), "message": str(msg)})
                            else:
                                success_count += 1
                                updated_count += 1
                                _record_success_item(successes, row_num, "update", record, _MAX_DETAIL, code_override=_get_row_code(row, record), name_override=_get_row_name(row, record))
                        else:
                            logger.info(f"[Import] 记录不存在，跳过 (update_only)")
                            skipped_count += 1
                            _record_skipped_item(skipped_items, row_num, "skip", record, "记录不存在，跳过更新", _MAX_DETAIL, code_override=_get_row_code(row, record), name_override=_get_row_name(row, record))
                    elif conflict_strategy == "skip":
                        if self._record_exists(object_type, record, obj.import_export):
                            logger.info(f"[Import] 记录已存在，跳过")
                            skipped_count += 1
                            _record_skipped_item(skipped_items, row_num, "skip", record, "记录已存在", _MAX_DETAIL, code_override=_get_row_code(row, record), name_override=_get_row_name(row, record))
                            continue
                        # [V007.20] skip 分支 create 也传 skip_audit=True (第 3 处)
                        result = self.manage_service.create(CreateRequest(
                            object_type=object_type,
                            data=record,
                            skip_audit=True,
                        ))
                        if result.success:
                            success_count += 1
                            created_count += 1
                            _record_success_item(successes, row_num, "create", record, _MAX_DETAIL, code_override=_get_row_code(row, record), name_override=_get_row_name(row, record))
                        else:
                            failed_count += 1
                            errors.append({"row": row_num, "operation": operation_mode, "field": "编码", "value": record.get("code", ""), "message": result.message or "创建失败"})
                    else:
                        # [V007.20] else 分支 create 也传 skip_audit=True (第 4 处)
                        result = self.manage_service.create(CreateRequest(
                            object_type=object_type,
                            data=record,
                            skip_audit=True,
                        ))
                        if result.success:
                            success_count += 1
                            created_count += 1
                            _record_success_item(successes, row_num, "create", record, _MAX_DETAIL, code_override=_get_row_code(row, record), name_override=_get_row_name(row, record))
                        else:
                            failed_count += 1
                            errors.append({"row": row_num, "operation": operation_mode, "field": "编码", "value": record.get("code", ""), "message": result.message or "创建失败"})

            except Exception as e:
                logger.error(f"[Import] ERROR: Operation failed - {type(e).__name__}: {str(e)}")
                failed_count += 1
                errors.append({
                    "row": row_num,
                    "operation": operation_mode,
                    "field": "编码",
                    "value": record.get("code", ""),
                    "message": f"{type(e).__name__}: {str(e)}"
                })

        logger.info(f"[Import] 导入完成: success={success_count}, created={created_count}, updated={updated_count}, "
                    f"failed={failed_count}, skipped={skipped_count}, deleted={deleted_count}")
        logger.info(f"[Import] errors: {errors[:5]}")

        return {
            "success": success_count,
            "created": created_count,   # [NEW v1.2.3 2026-06-17] 拆分 created
            "updated": updated_count,   # [NEW v1.2.3 2026-06-17] 拆分 updated
            "failed": failed_count,
            "skipped": skipped_count,
            "deleted": deleted_count,
            "errors": errors[:200],
            "warnings": warnings[:20],  # [NEW v1.2.3 2026-06-17] 告警明细
            # [NEW v1.2.14 2026-06-19] 成功/跳过明细 (前端第 4 步 subtab 用)
            "successes": successes,
            "skipped_items": skipped_items,
        }

    def _get_business_key_fields(self, object_type: str) -> List:
        """获取对象的业务键字段列表（支持组合键）

        [FR-011] 委托到 MetaObject.get_business_key_fields()。
        """
        obj = registry.get(object_type)
        if not obj:
            return []
        return obj.get_business_key_fields()

    def _find_existing_record(self, object_type: str, record: Dict[str, Any],
                               version_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
        """根据业务键或conflict_key查找现有记录（支持组合键）

        Args:
            object_type: 对象类型
            record: 记录数据
            version_id: 版本ID，如果指定则只在该版本内查找
        """
        obj = registry.get(object_type)
        conflict_key = ""
        if obj and obj.import_export and obj.import_export.conflict_key:
            conflict_key = obj.import_export.conflict_key

        if conflict_key:
            # [P1-10 2026-11-21] 支持逗号分隔组合键（如 negotiation_id, line_no）。
            conflict_fields = [
                part.strip() for part in str(conflict_key).split(',')
                if part.strip()]
            if len(conflict_fields) > 1:
                existing = self._find_by_conflict_values(
                    object_type, conflict_fields, record, version_id)
                if existing:
                    return existing
                return self._find_by_unique_index(object_type, record, version_id)
            key_value = record.get(conflict_key)
            if key_value is not None:
                return self._find_by_key(object_type, conflict_key, key_value, version_id)
            # [FIX BUG-V053b 2026-07-10] conflict_key 也为空时, 回退用 unique index 查找
            return self._find_by_unique_index(object_type, record, version_id)

        bk_fields = self._get_business_key_fields(object_type)

        if not bk_fields:
            record_id = record.get('id')
            if record_id is not None:
                return self._find_by_id(object_type, record_id)
            return None

        if len(bk_fields) == 1:
            key_value = record.get(bk_fields[0].id)
            # [FIX BUG-V053b 2026-07-10] key 为空时回退用 unique index 查找
            #   场景: relationship.code 是 business_key, 但 Excel 没填 code (由 key_template 自动生成)
            #   重复导入时 record.code='', _find_by_key 返回 None, 走 create 分支
            #   但实际记录已存在 → unique index 冲突
            #   修复: code 为空时改用 (source_bo_id, target_bo_id, relation_type, version_id) 查找
            if key_value is None or (isinstance(key_value, str) and not key_value.strip()):
                existing = self._find_by_unique_index(object_type, record, version_id)
                if existing:
                    return existing
                return None
            # [SYMBOL] 传入 version_id，只在指定版本内查找
            return self._find_by_key(object_type, bk_fields[0].id, key_value, version_id)
        else:
            key_values = []
            for bk_field in bk_fields:
                key_values.append(record.get(bk_field.id))

            if all(v is None or (isinstance(v, str) and not v.strip()) for v in key_values):
                # 组合键也全为空, 同样回退到 unique index
                existing = self._find_by_unique_index(object_type, record, version_id)
                if existing:
                    return existing
                return None

            # [SYMBOL] 传入 version_id，只在指定版本内查找
            return self._find_by_composite_key(object_type, bk_fields, key_values, version_id)

    def _find_by_conflict_values(self, object_type: str, fields: List[str],
                                 record: Dict[str, Any],
                                 version_id: Optional[int] = None):
        """按逗号分隔的组合冲突键查找现有记录（P1-10 导入 upsert）。

        组合键任一为空时返回 None，交由调用方回退到唯一索引查找。
        """
        try:
            obj_meta = registry.get(object_type)
            if not obj_meta:
                return None
            values = []
            for field_id in fields:
                value = record.get(field_id)
                if (value is None or value == '') and field_id == 'version_id':
                    value = version_id
                if value is None or value == '':
                    return None
                values.append(value)
            where = ' AND '.join('{0} = ?'.format(f) for f in fields)
            sql = 'SELECT * FROM {0} WHERE {1} LIMIT 1'.format(
                obj_meta.table_name, where)
            cursor = self.data_source.execute(sql, tuple(values))
            row = cursor.fetchone()
            if not row:
                return None
            columns = [item[0] for item in cursor.description]
            return dict(zip(columns, row))
        except Exception as exc:  # noqa: BLE001 - 查询失败按未命中处理
            logger.warning(f"[Import] _find_by_conflict_values failed: {exc}")
            return None

    def _find_by_unique_index(self, object_type: str, record: Dict[str, Any],
                              version_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
        """[FIX BUG-V053b 2026-07-10] 用 unique index 字段查找已存在记录

        背景: relationship 等对象的 business_key (code) 在重复导入时为空 (由 key_template 自动生成),
              此时用 code 字段查找会失败, 走 create 分支撞上 unique index。
        修复: 用 unique index 字段 (含 version_id) 查找。

        Returns:
            dict 或 None
        """
        try:
            obj_meta = registry.get(object_type)
            if not obj_meta:
                return None
            indexes = getattr(obj_meta, 'indexes', None) or []
            table_name = obj_meta.table_name

            for index in indexes:
                index_type_str = ''
                index_fields = []
                if isinstance(index, dict):
                    index_type_str = index.get('type', '')
                    if not index_type_str and index.get('unique'):
                        index_type_str = 'unique'
                    index_fields = index.get('fields', [])
                else:
                    idx_type = getattr(index, 'index_type', None)
                    index_type_str = getattr(idx_type, 'value', idx_type) or ''
                    index_fields = list(getattr(index, 'fields', []) or [])

                if index_type_str != 'unique':
                    continue
                if not index_fields:
                    continue

                where_clauses = []
                params = []
                all_present = True
                for idx_field in index_fields:
                    value = record.get(idx_field)
                    if value is None or value == '':
                        # version_id 用传入参数
                        if idx_field == 'version_id' and version_id is not None:
                            value = version_id
                        else:
                            all_present = False
                            break
                    where_clauses.append(f"{idx_field} = ?")
                    params.append(value)

                if not all_present:
                    continue

                query = f"SELECT id, code FROM {table_name} WHERE {' AND '.join(where_clauses)} LIMIT 1"
                cursor = self.data_source.execute(query, tuple(params))
                row = cursor.fetchone()
                if row:
                    # 返回完整记录
                    row_id = row[0]
                    full_query = f"SELECT * FROM {table_name} WHERE id = ?"
                    full_cursor = self.data_source.execute(full_query, (row_id,))
                    full_row = full_cursor.fetchone()
                    if full_row:
                        col_names = [d[0] for d in full_cursor.description]
                        return dict(zip(col_names, full_row))
                    return {'id': row_id, 'code': row[1]}
            return None
        except Exception as e:
            logger.warning(f"[Import] _find_by_unique_index failed: {e}")
            return None

    def _force_cascade_delete(self, parent_type: str, parent_id: Any) -> Dict[str, Any]:
        """[FIX 2026-06-24] 强制 cascade 删除 parent 及其所有子级

        用于 import 流程: 当父级因为 RESTRICT 失败时, 自动 cascade 删子级.
        递归: 对每个子级 (composite relation) 先 cascade 删它的子级, 再删它自己.

        Returns:
            dict: {success: bool, deleted: List[Dict], errors: List[str]}
        """
        from meta.core.models import RelationType, registry
        from meta.services.cascade_service import CascadeService

        deleted = []
        errors = []

        # 1. 收集所有子级 (PARENT_CHILD + COMPOSITION)
        # 用 cascade_service._get_child_types 拿 child types, _get_foreign_key 拿 fk
        cascade_service = CascadeService(self.data_source)
        child_types = cascade_service._get_all_child_types(parent_type)

        # 2. 对每个子级, 先递归删它的子级, 再删它
        for child_type in child_types:
            try:
                fk_field = cascade_service._get_foreign_key(parent_type, child_type)
            except Exception:
                fk_field = f"{parent_type}_id"
            child_records = self.data_source.find(
                self._get_table_name_for_object(child_type),
                {fk_field: parent_id}
            )
            for child_rec in child_records:
                # 递归: 先删子级的子级
                sub_cascade = self._force_cascade_delete(child_type, child_rec['id'])
                if not sub_cascade.get('success'):
                    errors.extend(sub_cascade.get('errors', []))
                # 再删子级本身
                try:
                    child_delete_req = DeleteRequest(object_type=child_type, id=child_rec['id'])
                    child_result = self.manage_service.delete(child_delete_req)
                    if child_result and child_result.success:
                        deleted.append({'object_type': child_type, 'id': child_rec['id']})
                    else:
                        msg = getattr(child_result, 'message', 'unknown') if child_result else 'unknown'
                        errors.append(f"{child_type}({child_rec['id']}): {msg}")
                except Exception as e:
                    errors.append(f"{child_type}({child_rec['id']}): {e}")

        # 3. [FIX 2026-06-24] 删 parent 的 annotation (auxiliary, 不在 hierarchies.yaml 的 child_types)
        # annotation 多态关联 (target_type + target_id) 指向 parent
        # 不删会导致 orphan annotation, 后续 export obj_code 为空
        if parent_type in ('domain', 'sub_domain', 'service_module', 'business_object', 'relationship'):
            anno_records = self.data_source.find('annotations', {'target_type': parent_type, 'target_id': parent_id})
            for anno in anno_records:
                try:
                    anno_delete_req = DeleteRequest(object_type='annotation', id=anno['id'])
                    anno_result = self.manage_service.delete(anno_delete_req)
                    if anno_result and anno_result.success:
                        deleted.append({'object_type': 'annotation', 'id': anno['id']})
                    else:
                        msg = getattr(anno_result, 'message', 'unknown') if anno_result else 'unknown'
                        errors.append(f"annotation({anno['id']}): {msg}")
                except Exception as e:
                    errors.append(f"annotation({anno['id']}): {e}")

        return {'success': len(errors) == 0, 'deleted': deleted, 'errors': errors}

    def _get_table_name_for_object(self, object_type: str) -> str:
        """[FIX 2026-06-24] 从 schema 拿 object_type 对应的 DB 表名"""
        from meta.core.models import registry
        obj = registry.get(object_type)
        if obj and hasattr(obj, 'table_name') and obj.table_name:
            return obj.table_name
        # fallback: 加 s
        return object_type + 's'

    def _delete_record(self, object_type: str, record: Dict[str, Any], config: ImportExportConfig,
                       force_cascade: bool = False) -> Any:
        """删除记录

        Args:
            object_type: 对象类型
            record: 记录数据
            config: ImportExportConfig
            force_cascade: [FIX 2026-06-24] import 流程设为 True,
                如果父级有子级 (cascade_service.before_delete 失败),
                自动 cascade 删子级后再删父级.
                单条 delete 默认 False (保持 RESTRICT 行为, 需要用户显式处理子级).

        Returns:
            ActionResult: manage_service.delete 的返回值, 包含 success/error/message
            调用方根据 success 决定 success_count 还是 failed_count
        """
        # 从record中获取version_id
        version_id = record.get('version_id')
        existing = self._find_existing_record(object_type, record, version_id)

        if existing:
            # [FIX v1.2.41 2026-06-21] 返回 manage_service.delete 的 ActionResult,
            # 让调用方能检查 WriteScopeDenied 等失败
            delete_request = DeleteRequest(object_type=object_type, id=existing["id"])
            result = self.manage_service.delete(delete_request)
            # [FIX 2026-06-24] force_cascade: 如果失败原因是 "存在关联的子对象", 自动 cascade 删子级
            if force_cascade and result is not None and not result.success:
                err_msg = getattr(result, 'message', '') or ''
                if '存在关联的子对象' in err_msg or 'CASCADE_RESTRICT' == getattr(result, 'error', ''):
                    logger.info(f"[Import] force_cascade triggered for {object_type}({existing['id']})")
                    cascade_result = self._force_cascade_delete(object_type, existing["id"])
                    if cascade_result.get('success'):
                        # cascade 删完子级, 再次尝试删父级
                        result = self.manage_service.delete(delete_request)
                    else:
                        # cascade 也失败, 返回原始错误
                        return result
            return result
        else:
            bk_fields = self._get_business_key_fields(object_type)
            obj = registry.get(object_type)
            obj_name = obj.name if obj else object_type
            if bk_fields:
                key_desc = ", ".join(["{0}={1}".format(f.id, record.get(f.id)) for f in bk_fields])
            elif record.get('id') is not None:
                key_desc = "id={0}".format(record.get('id'))
            else:
                # [FIX v1.2.18i 2026-06-20] 无业务键对象(如 annotation)删除时提示需要 ID
                key_desc = "无业务键，{0} 删除需要在 Excel 中填写 ID 列".format(obj_name)
            raise ValueError("要删除的记录不存在: {0}".format(key_desc))

    def _update_record(self, object_type: str, record: Dict[str, Any], config: ImportExportConfig):
        """更新记录（仅更新，不存在则报错）

        Returns:
            ActionResult: manage_service.update 的返回值, 包含 success/error/message
            调用方根据 success 决定 success_count 还是 failed_count
        """
        # 从record中获取version_id
        version_id = record.get('version_id')
        existing = self._find_existing_record(object_type, record, version_id)

        if existing:
            # [FIX v1.2.22 2026-06-20] 返回 manage_service.update 的 ActionResult,
            # 让调用方能检查 WriteScopeDenied 等失败 (之前返回 None 被静默忽略)
            return self.manage_service.update(
                UpdateRequest(object_type=object_type, id=existing["id"], data=record)
            )
        else:
            bk_fields = self._get_business_key_fields(object_type)
            if bk_fields:
                key_desc = ", ".join(["{0}={1}".format(f.id, record.get(f.id)) for f in bk_fields])
            else:
                key_desc = "无业务键"
            raise ValueError("要更新的记录不存在: {0}".format(key_desc))

    def _upsert_record(self, object_type: str, record: Dict[str, Any],
                       config: ImportExportConfig) -> dict:
        """Upsert记录：存在则更新，不存在则插入

        Returns:
            dict: {"success": bool, "error": str or None, "operation": "create"|"update"}
        """

        record_version_id = record.get('version_id')
        logger.info(f"[Upsert] object_type={object_type}, record_version_id={record_version_id}")
        logger.info(f"[Upsert] record keys: {list(record.keys())}")

        # [SYMBOL] 关键修复：传入 version_id，只在当前版本查找
        existing = self._find_existing_record(object_type, record, record_version_id)
        logger.info(f"[Upsert] _find_existing_record -> existing={existing.get('id') if existing else None}, "
                    f"existing_version_id={existing.get('version_id') if existing else None}, "
                    f"existing_code={existing.get('code') if existing else None}")

        if existing:
            existing_version_id = existing.get('version_id')
            record_id = existing.get("id")
            logger.info(f"[Upsert] 找到已存在记录: id={record_id}, version_id={existing_version_id}")
            logger.info(f"[Upsert] 将执行更新操作...")

            # [SYMBOL] 关键修复：确保 UPDATE 时 version_id 也被设置
            if record_version_id is not None:
                record['version_id'] = record_version_id
                logger.info(f"[Upsert] 强制设置 record.version_id={record_version_id}")

            # [FIX BUG-V053b 2026-07-10] UPDATE 时强制 business_key 字段保持原值
            # 背景: 重复导入时 record.code 可能为空 (由 key_template 自动生成), 走 update 分支
            #   会触发 "关系编码 是业务关键字，不能为空" 校验失败
            # 修复: 用 existing.code 覆盖 record.code (如果有差异)
            existing_code = existing.get('code')
            record_code = record.get('code')
            if existing_code and (not record_code or not str(record_code).strip()):
                record['code'] = existing_code
                logger.info(f"[Upsert] business_key code 强制使用 DB 原值: 原值={existing_code}, Excel新值='{record_code}'")

            # [FIX v1.2.18 2026-06-20] UPDATE 时强制 parent_key 字段保持原值, 避免 PARENT_FIELD_IMMUTABLE
            # parent_key 字段（如 sub_domain_id）在 hierarchy_validation 中被标记为 immutable
            # 即便用户 Excel 里填了新领域 (PROCUREMENT), DB 原值是其他, 也以 DB 为准
            # [FIX] 不再删除 parent_key + resolve_from_field (会触发 action_executor 重新解析),
            #       而是直接用 existing 原值覆盖 record 中所有 parent_key 字段
            obj_meta = registry.get(object_type)
            if obj_meta:
                for field in obj_meta.fields:
                    is_pk = getattr(field.semantics, 'parent_key', False)
                    if is_pk:
                        # 用 existing 原值覆盖 record 中的 parent_key 值
                        original_value = existing.get(field.id)
                        if original_value is not None and field.id in record:
                            if str(record.get(field.id)) != str(original_value):
                                logger.info(f"[Upsert] parent_key {field.id} 强制使用 DB 原值: 原值={original_value}, Excel新值={record.get(field.id)}")
                            record[field.id] = original_value
            else:
                logger.warning(f"[Upsert] registry.get({object_type}) returned None, cannot normalize parent_key fields")

            result = self.manage_service.update(UpdateRequest(object_type=object_type, id=record_id, data=record))
            logger.info(f"[Upsert] update result: success={result.success}, error={result.error}, message={result.message}, record_keys_after_remove={list(record.keys())}")
            if result.success:
                return {"success": True, "error": None, "operation": "update"}
            else:
                error_msg = f"更新失败: {result.error} - {result.message}"
                logger.warning(f"[Upsert] {error_msg}")
                return {"success": False, "error": error_msg, "operation": "update"}
        else:
            logger.info(f"[Upsert] 未找到已存在记录，将执行插入操作")
            if 'version_id' not in record:
                logger.warning(f"[Upsert] [WARNING] record中没有version_id！")
            else:
                logger.info(f"[Upsert] record.version_id={record_version_id}")

            # [FIX 2026-06-17] 如果 code 为空且对象有 key_template，自动生成 code
            # action_executor._do_create 不走 bo_framework 拦截器链，
            # KeyTemplateInterceptor 不会执行，需要手动生成
            code_value = record.get('code', '')
            if (not code_value or not str(code_value).strip()):
                kt_code = self._auto_generate_code_from_key_template(object_type, record)
                if kt_code:
                    record['code'] = kt_code
                    logger.info(f"[Upsert] Key template auto-generated code: {kt_code}")

            # [V007.20] _upsert_record 内部 create 也传 skip_audit=True
            # (虽然 _upsert_record 是单条, 但 import_cascade 会反复调用, 仍可能撞锁)
            result = self.manage_service.create(CreateRequest(
                object_type=object_type,
                data=record,
                skip_audit=True,
            ))
            if result.success:
                return {"success": True, "error": None, "operation": "create"}
            else:
                error_msg = f"创建失败: {result.error} - {result.message}"
                logger.warning(f"[Upsert] {error_msg}")
                return {"success": False, "error": error_msg, "operation": "create"}

    def _record_exists(self, object_type: str, record: Dict[str, Any],
                       config: ImportExportConfig) -> bool:
        """检查记录是否存在

        [FIX 2026-06-08] 传递 record.get('version_id') 以保证 conflict_strategy='skip'
        不会跨版本误命中（之前漏传会导致同 business_key 的 v1 记录遮挡 v2 新增）。
        """
        return self._find_existing_record(
            object_type, record, record.get('version_id')
        ) is not None

    def _find_by_id(self, object_type: str, record_id: Any) -> Optional[Dict[str, Any]]:
        """根据 id 查找记录（用于无业务键的导入对象，如 annotation）

        [FIX FR-003] 改用 data_source.find_by_id，与 manage_service 保持一致，
        避免手写 SQL 漂移风险。
        """
        try:
            obj = registry.get(object_type)
            if not obj:
                return None
            table_name = obj.table_name or object_type
            return self.data_source.find_by_id(table_name, record_id)
        except Exception:
            return None

    def _find_by_key(self, object_type: str, key_field: str, key_value: Any,
                      version_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
        """根据关键字段查找记录

        Args:
            object_type: 对象类型
            key_field: 关键字段名
            key_value: 关键字段值
            version_id: 版本ID，如果指定则只在该版本内查找
        """
        try:
            conditions = [QueryCondition(field=key_field, operator="eq", value=key_value)]

            if version_id is not None and self._object_has_field(object_type, "version_id"):
                conditions.append(QueryCondition(field="version_id", operator="eq", value=version_id))

            search_request = SearchRequest(
                object_type=object_type,
                conditions=conditions,
                page=1,
                page_size=1,
                # [FIX v1.2.16 2026-06-20] upsert 路径不应受数据权限过滤,
                # 否则非 admin 用户 (或维度 scope 限制) 会找不到已存在记录 → 误走 create → 创建失败
                # [FIX v1.2.19 2026-06-20] 修正注释: 写入的 dim scope 检查由 ActionExecutor
                # _do_update/_do_create 入口的 _check_write_scope() 强制执行 (复用 WriteScopeInterceptor),
                # 不存在越权风险。此处 skip_data_permission=True 只跳过"查找"时的 dim scope。
                skip_data_permission=True,
            )
            result = self.query_service.search(search_request)
            return result.data[0] if result.data else None
        except Exception:
            return None

    def _find_by_composite_key(self, object_type: str, key_fields: List, key_values: List[str],
                                version_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
        """根据组合关键字段查找记录

        Args:
            object_type: 对象类型
            key_fields: 关键字段列表
            key_values: 关键字段值列表
            version_id: 版本ID，如果指定则只在该版本内查找
        """
        try:
            conditions = []
            for field, value in zip(key_fields, key_values):
                if value:
                    conditions.append(QueryCondition(field=field.id, operator="eq", value=value))

            if not conditions:
                return None

            if version_id is not None and self._object_has_field(object_type, "version_id"):
                conditions.append(QueryCondition(field="version_id", operator="eq", value=version_id))

            search_request = SearchRequest(
                object_type=object_type,
                conditions=conditions,
                page=1,
                page_size=1,
            )
            result = self.query_service.search(search_request)
            return result.data[0] if result.data else None
        except Exception:
            return None

    def _read_meta_sheet(self, file_path: str) -> Dict[str, str]:
        """从 Excel 文件的元数据 Sheet 读取上下文信息

        Args:
            file_path: Excel 文件路径

        Returns:
            dict: 包含 product_code, version_code, version_id 等信息的字典
        """
        meta = {}
        try:
            from openpyxl import load_workbook
            wb = load_workbook(file_path, read_only=True)

            # [FIX BUG-V053 2026-07-10] 兼容 2 种 sheet name:
            #   - "说明" (v1.2.x+ export 写出的 sheet, 同时是用户惯用名)
            #   - "元数据" (旧版 import 期待名)
            # 之前只读 "元数据", 因为 export 实际写 "说明", 导致 product_code/version_code 永远 None,
            # 进而 import 时无法从 Excel 推断 version_id → record.version_id=None → 创建失败 "版本 不能为空"
            for sheet_name in ('元数据', '说明'):
                if sheet_name in wb.sheetnames:
                    ws = wb[sheet_name]
                    for row in ws.iter_rows(min_row=1, max_row=20, max_col=2):
                        if row[0].value and row[1].value:
                            key = str(row[0].value).strip()
                            if key in ('产品编码', '产品线编码', '版本编码', '版本ID'):
                                meta[key] = str(row[1].value).strip()
                    break  # 找到第一个就停

            wb.close()
        except Exception as e:
            logger.warning(f"Failed to read meta sheet: {e}")

        return meta

    def _resolve_version_id(self, product_code: str, version_name: str) -> Optional[int]:
        """根据 product_code 和 version_name 解析 version_id
        
        Args:
            product_code: 产品编码
            version_name: 版本名称（version.code 已删除，name 承载业务编码语义）
            
        Returns:
            int: version_id，如果未找到返回 None
        """
        if not product_code or not version_name:
            return None
        
        try:
            query = """
                SELECT v.id
                FROM versions v
                LEFT JOIN products p ON v.product_id = p.id
                WHERE p.code = ? AND v.name = ?
                LIMIT 1
            """
            cursor = self.data_source.execute(query, (product_code, version_name))
            row = cursor.fetchone()
            if row:
                return row[0]
        except Exception as e:
            logger.warning(f"Failed to resolve version_id: {e}")
        
        return None

