# -*- coding: utf-8 -*-
"""[MODULE] 行级导入内核 Mixin

[DESCRIPTION] P1-③ 第 16 批从 import_export_service.py 抽离，供 ImportExportService 继承。
承载 import_rows：按 import_mode（create/upsert/update_only/delete）逐行落库，
复用 _filter_import_record / _auto_generate_code_from_key_template 等既有链路。
"""
import logging
from typing import Any, Dict, List, Optional

from meta.core.models import registry
from meta.services.import_export.constants import IMPORT_MODES
from meta.services.manage_service import CreateRequest

logger = logging.getLogger('meta.services.import_export_service')


class ImportRowKernelMixin:
    """行级导入内核。"""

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
