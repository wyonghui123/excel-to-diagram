# -*- coding: utf-8 -*-
"""[MODULE] 门面辅助方法 Mixin

[DESCRIPTION] P1-③ 第 22 批从 import_export_service.py 抽离，供 ImportExportService 继承。
承载 trace_id 获取、导入错误消息落库、已废弃的 import_from_excel 单表入口，
以及导入配置读取/记录 id 提取两个小工具。
"""
import logging
import os
from typing import Any, Dict, Optional

from openpyxl import load_workbook

from meta.core.hook_registry import get_hook
from meta.core.models import ImportExportConfig, registry
from meta.services.manage_service import BatchOperationResult

logger = logging.getLogger('meta.services.import_export_service')


class ServiceSupportMixin:
    """门面辅助方法。"""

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
            # [PLAT 2026-12-05] MessageRecorder 属 L1，经 hook 延迟解析，避免 L0→L1 反向依赖
            recorder = get_hook('message.recorder').MessageRecorder(self.data_source)
            recorder.record(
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
