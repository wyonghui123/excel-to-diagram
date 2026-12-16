# -*- coding: utf-8 -*-
"""Data 轨适配器（spec §9.3.7 / FR-010 / M2-03~05）。

只编排既有能力：
  · `ImportStagingService` 负责原始行落库与行级状态；
  · `ImportExportService.import_rows` 负责四模式导入；
  · `profile` 负责列映射 / 必填 / 唯一 / 枚举的定义来源；
  · `ArtifactStore` 负责 created_ids / update_compensation 等回滚工件。

不实现调度、批次表、ETL 或映射引擎。
"""

import hashlib
import logging
import os
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from . import errors
from .artifacts import ArtifactStore
from .errors import MigrationError
from .profile import apply_rename, build_steps, derive_profile, load_profile
from .protocol import MigrationPlan, StepResult, VerificationReport
from meta.core.coercion import now_iso
from meta.core.tenant_sql_guard import apply_tenant_scope, tenant_condition

logger = logging.getLogger(__name__)

_TABLE = 'import_staging_rows'
_IMPORT_MODES = ('create', 'upsert', 'update_only', 'delete')
_NUMERIC_TYPES = frozenset({
    'integer', 'int', 'number', 'float', 'decimal', 'amount', 'quantity',
    'currency', 'percent',
})
_DATE_TYPES = frozenset({'date', 'datetime', 'timestamp', 'time'})
_BOOL_TYPES = frozenset({'boolean', 'bool'})


def _empty(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


class DataAdapter:
    """Excel / staging 数据迁移适配器。"""

    kind = 'data'

    def __init__(self, data_source, import_service=None,
                 staging_service=None, artifact_store=None):
        self.data_source = data_source
        self._import_service = import_service
        self._staging_service = staging_service
        self._artifacts = artifact_store
        self._last_simulate = None

    # ── 惰性依赖 ──────────────────────────────────────────────────────────
    @property
    def import_service(self):
        if self._import_service is None:
            from meta.services.import_export_service import ImportExportService

            self._import_service = ImportExportService(self.data_source)
        return self._import_service

    @property
    def staging_service(self):
        if self._staging_service is None:
            from meta.services.import_staging_service import ImportStagingService

            self._staging_service = ImportStagingService(self.data_source)
        return self._staging_service

    @property
    def artifact_store(self) -> ArtifactStore:
        if self._artifacts is None:
            self._artifacts = ArtifactStore()
        return self._artifacts

    # ── 参数解析 ──────────────────────────────────────────────────────────
    @staticmethod
    def _options(params: dict) -> dict:
        options = (params or {}).get('options') or {}
        return options if isinstance(options, dict) else {}

    def _file_path(self, params: dict) -> str:
        options = self._options(params)
        target = str((params or {}).get('target') or '')
        if target.startswith('file:'):
            target = target[5:]
        for candidate in (options.get('file_path'), options.get('file'), target):
            if candidate and os.path.isfile(str(candidate)):
                return str(candidate)
        raise MigrationError(
            errors.APPLY_FAILED,
            '未找到可读取的 Excel 文件（options.file_path / target）')

    def _object_types(self, params: dict) -> List[str]:
        from meta.core.models import registry

        options = self._options(params)
        raw = options.get('object_types') or options.get('sheets') or []
        if isinstance(raw, str):
            raw = [raw]
        result: List[str] = []
        for item in raw:
            if isinstance(item, dict):
                object_type = item.get('object_type') or item.get('object')
            else:
                object_type = item
            object_type = str(object_type or '').strip()
            if object_type and object_type not in result:
                result.append(object_type)

        if not result:
            target = str((params or {}).get('target') or '')
            if target.startswith('object:'):
                result = [target.split(':', 1)[1].strip()]
        if not result:
            profile = options.get('profile') or options.get('profile_name')
            if profile and registry.get(str(profile)) is not None:
                result = [str(profile)]
        if not result:
            raise MigrationError(
                errors.DEPENDENCY_MISSING,
                '缺少目标对象：请提供 options.object_types 或 object:<type>')
        return result

    @staticmethod
    def _profile_key(options: dict, object_type: str) -> str:
        return str(options.get('profile_name') or options.get('profile')
                   or object_type)

    # ── sheet / 列映射 ────────────────────────────────────────────────────
    def _sheet_headers(self, file_path: str, object_type: str
                       ) -> Tuple[str, List[str]]:
        from openpyxl import load_workbook

        from meta.core.models import registry

        workbook = load_workbook(file_path, read_only=True, data_only=True)
        try:
            names = list(workbook.sheetnames)
            meta_obj = registry.get(object_type)
            candidates = [object_type]
            if meta_obj is not None and meta_obj.name:
                candidates.append(meta_obj.name)
            sheet_name = next((name for name in candidates if name in names), '')
            if not sheet_name and len(names) == 1:
                sheet_name = names[0]
            if not sheet_name:
                raise MigrationError(
                    errors.APPLY_FAILED,
                    '文件中找不到对象 %s 对应的 sheet（现有: %s）'
                    % (object_type, ', '.join(names)))
            row = next(workbook[sheet_name].iter_rows(
                min_row=1, max_row=1, values_only=True), ())
        finally:
            try:
                workbook.close()
            except Exception:  # noqa: BLE001
                pass
        headers = [str(value).strip() for value in (row or [])
                   if value is not None and str(value).strip()]
        return sheet_name, headers

    def _header_field_map(self, profile: dict,
                          headers: List[str]) -> Tuple[Dict[str, str], List[str]]:
        mapping, unmatched = apply_rename(
            profile.get('bindings') or [], headers)
        mapped_fields = set(mapping.values())
        for field in profile.get('fields') or []:
            field_id = field.get('id')
            if not field_id or field_id in mapped_fields:
                continue
            for candidate in (field.get('name'), field_id):
                if candidate and candidate in headers:
                    mapping.setdefault(str(candidate), field_id)
                    break
        return mapping, unmatched

    @staticmethod
    def _batch_no(target: str, profile_key: str, file_path: str,
                  object_type: str) -> str:
        stat = os.stat(file_path)
        seed = '%s|%s|%s|%s|%s' % (
            target or '', profile_key or '', os.path.basename(file_path),
            stat.st_size, int(stat.st_mtime))
        digest = hashlib.sha256(seed.encode('utf-8')).hexdigest()[:10]
        return 'STG-%s-%s' % (digest, object_type)

    def _run_key(self, plan: MigrationPlan) -> str:
        from .kernel import compute_plan_hash

        digest = plan.plan_hash or compute_plan_hash(plan)
        return 'data-%s' % digest[:16]

    @staticmethod
    def _tenant() -> Any:
        try:
            from meta.core.tenant_context import current_tenant_id

            return current_tenant_id() or 0
        except Exception:  # noqa: BLE001 - 无租户上下文按 0 归档
            return 0

    def _scoped_sql(self, sql: str, params: Any = (),
                    table: Optional[str] = None) -> Tuple[str, list]:
        return apply_tenant_scope(
            sql, list(params or ()), table or _TABLE, data_source=self.data_source)

    # ── 计划 ──────────────────────────────────────────────────────────────
    def plan(self, ctx, params: dict) -> MigrationPlan:
        options = self._options(params)
        target = str((params or {}).get('target') or '')
        file_path = self._file_path(params)
        object_types = self._object_types(params)
        profile_name = str(options.get('profile_name')
                           or options.get('profile') or '') or None
        import_mode = str(options.get('import_mode') or 'upsert')
        delete_manifest = options.get('delete_manifest')
        run_id = getattr(ctx, 'run_id', None)

        artifacts: List[Dict[str, Any]] = []
        sheet_specs: List[Dict[str, Any]] = []
        batch_nos: Dict[str, str] = {}
        field_maps: Dict[str, Dict[str, str]] = {}
        headers_by_type: Dict[str, List[str]] = {}

        for object_type in object_types:
            profile = load_profile(self.data_source, object_type, profile_name)
            sheet_name, headers = self._sheet_headers(file_path, object_type)
            mapping, unmatched = self._header_field_map(profile, headers)
            for item in unmatched:
                artifacts.append({
                    'code': errors.UNMAPPED_TARGET,
                    'target': item,
                    'object': object_type,
                })
            headers_by_type[object_type] = headers
            field_maps[object_type] = mapping
            sheet_specs.append({
                'name': sheet_name,
                'object_type': object_type,
                'columns': headers,
            })
            batch_nos[object_type] = self._batch_no(
                target, self._profile_key(options, object_type),
                file_path, object_type)

        for sheet in sheet_specs:
            batch_no = batch_nos[sheet['object_type']]
            if self.staging_service.has_batch(batch_no):
                continue
            self.staging_service.stage_workbook(
                batch_no, file_path, [sheet], batch_run_id=run_id)

        # apply/verify 只拿到 plan（内核不再传 options），故把执行所需
        # 选项固化进 step.params；plan_hash 因此也会锁定这些选项。
        step_options = {
            'import_mode': import_mode,
            'delete_manifest': delete_manifest,
            'allow_delete': options.get('allow_delete') is True,
            'profile_name': profile_name,
        }
        steps = build_steps(self.data_source, object_types)
        for step in steps:
            object_type = step.object
            step.params = {
                'batch_no': batch_nos.get(object_type, ''),
                'field_map': field_maps.get(object_type, {}),
                'headers': headers_by_type.get(object_type, []),
                'import_mode': import_mode,
                'profile_name': profile_name or object_type,
                'options': step_options,
            }
            step.destructive = bool(
                import_mode == 'delete'
                and self._manifest_has(delete_manifest, object_type))
            extra = [item for item in artifacts
                     if item.get('object') == object_type]
            if extra:
                step.reason = '%s（%d 个未映射目标）' % (
                    step.reason, len(extra))

        return MigrationPlan(kind=self.kind,
                             target=target or file_path,
                             steps=steps,
                             artifacts=artifacts,
                             created_at=now_iso())

    # ── 预演 ──────────────────────────────────────────────────────────────
    def simulate(self, ctx, plan: MigrationPlan) -> VerificationReport:
        by_object = []
        mismatches: List[Dict[str, Any]] = []
        checked = 0
        invalid_total = 0

        for step in plan.steps or []:
            object_type = step.object
            params = step.params or {}
            batch_no = params.get('batch_no')
            if not batch_no:
                continue
            profile = load_profile(
                self.data_source, object_type, params.get('profile_name'))
            field_map = params.get('field_map') or {}

            rows = self._staging_rows(
                batch_no, object_type,
                statuses=('pending', 'valid', 'invalid'))
            checked += len(rows)

            invalid_rows: List[Tuple[int, str, str, str]] = []
            seen_business: Dict[Any, int] = {}
            seen_unique: Dict[Tuple, int] = {}
            business_key = list(profile.get('business_key') or [])
            unique_indexes = [list(idx) for idx in
                              (profile.get('unique_indexes') or [])]

            for row in rows:
                row_no = int(row['row_no'])
                data = self._map_row(row.get('payload') or {}, field_map)
                failure = self._validate_row(
                    object_type, profile, data, business_key,
                    unique_indexes, seen_business, seen_unique)
                if failure:
                    field_id, code, message = failure
                    invalid_rows.append((row_no, field_id, code, message))
                    self.staging_service._mark_row(
                        batch_no, object_type, row_no, 'invalid',
                        error_field=field_id, error_code=code,
                        error_message=message)
                else:
                    self.staging_service._mark_row(
                        batch_no, object_type, row_no, 'valid',
                        error_field=None, error_code=None,
                        error_message=None)

            failed = len(invalid_rows)
            invalid_total += failed
            by_object.append({
                'object': object_type,
                'total': len(rows),
                'ok': len(rows) - failed,
                'failed': failed,
                'skipped': 0,
            })
            for row_no, field_id, code, message in invalid_rows:
                if len(mismatches) >= 50:
                    break
                mismatches.append({
                    'object': object_type,
                    'row_no': row_no,
                    'field': field_id,
                    'code': code,
                    'message': message,
                })

        report = VerificationReport(
            ok=invalid_total == 0,
            checked=checked,
            by_object=by_object,
            mismatches=mismatches,
            partial=False,
        )
        self._last_simulate = report
        self._write_artifact(plan, 'simulate.json', report.to_dict())
        return report

    def _validate_row(self, object_type: str, profile: dict, data: dict,
                      business_key: List[str], unique_indexes: List[List[str]],
                      seen_business: Dict[Any, int],
                      seen_unique: Dict[Tuple, int]
                      ) -> Optional[Tuple[str, str, str]]:
        for field in profile.get('fields') or []:
            field_id = field.get('id')
            if not field_id:
                continue
            value = data.get(field_id)
            # 技术主键由数据库生成，不参与必填校验。
            if field.get('required') and field_id != 'id' and _empty(value):
                return (field_id, 'REQUIRED_MISSING',
                        '%s不能为空' % (field.get('name') or field_id))
            if _empty(value):
                continue
            code = self._check_type(object_type, field, value)
            if code:
                return (field_id, code,
                        '%s格式非法: %s' % (field.get('name') or field_id, value))

        if business_key:
            key = tuple(self._key_value(data.get(item)) for item in business_key)
            if all(value not in (None, '') for value in key):
                if key in seen_business:
                    return (business_key[0], 'DUPLICATE_KEY',
                            '业务键重复: %s' % '|'.join(str(v) for v in key))
                seen_business[key] = 1

        for index in unique_indexes:
            key = tuple(self._key_value(data.get(item)) for item in index)
            if not key or any(value in (None, '') for value in key):
                continue
            if key in seen_unique:
                return (index[0], 'DUPLICATE_KEY',
                        '唯一键重复: %s' % '|'.join(str(v) for v in key))
            seen_unique[key] = 1
        return None

    @staticmethod
    def _key_value(value: Any) -> Any:
        if value is None:
            return None
        if isinstance(value, (int, float)):
            return value
        return str(value).strip()

    def _check_type(self, object_type: str, field: dict, value: Any) -> str:
        field_type = str(field.get('type') or '').lower()
        text = str(value).strip()
        if field_type in _NUMERIC_TYPES:
            try:
                float(text)
            except (TypeError, ValueError):
                return 'TYPE_MISMATCH'
        elif field_type in _DATE_TYPES:
            try:
                datetime.fromisoformat(text.replace('/', '-')[:19])
            except (TypeError, ValueError):
                return 'TYPE_MISMATCH'
        elif field_type in _BOOL_TYPES:
            if text.lower() not in ('0', '1', 'true', 'false', '是', '否',
                                    'yes', 'no'):
                return 'TYPE_MISMATCH'

        allowed = self._enum_values(object_type, field.get('id'))
        if allowed and text not in allowed:
            return 'TYPE_MISMATCH'
        return ''

    @staticmethod
    def _enum_values(object_type: str, field_id: str) -> set:
        """取元模型枚举值（无枚举声明时返回空集，不做校验）。"""
        from meta.core.models import registry

        meta_obj = registry.get(object_type)
        if meta_obj is None or not field_id:
            return set()
        for field in getattr(meta_obj, 'fields', []) or []:
            if getattr(field, 'id', '') != field_id:
                continue
            values = getattr(field, 'enum_values', None) or []
            return {
                str(item.get('value')).strip() for item in values
                if isinstance(item, dict) and item.get('value') is not None
            }
        return set()

    @staticmethod
    def _map_row(payload: dict, field_map: Dict[str, str]) -> dict:
        data = {}
        for header, value in (payload or {}).items():
            field_id = field_map.get(str(header))
            if field_id:
                data[field_id] = value
        return data

    # ── 取消 / 目标态统计 ────────────────────────────────────────────────
    @staticmethod
    def _raise_if_cancelled(ctx) -> None:
        """FR-010：逐行进度回调与逐 step 都响应协作式取消。"""
        event = getattr(ctx, 'cancel_event', None)
        if event is not None and event.is_set():
            from .kernel import _Cancelled

            raise _Cancelled()

    def _target_stats(self, object_type: str) -> Dict[str, Any]:
        """FR-011：目标表行数 + 孤儿外键（全部取自元数据，不硬编码对象）。"""
        from meta.core.models import registry as _registry

        meta_obj = _registry.get(object_type)
        table = str(getattr(meta_obj, 'table_name', '') or '') if meta_obj else ''
        stats: Dict[str, Any] = {'target_rows': None, 'orphans': []}
        if not table:
            return stats
        try:
            sql, params = apply_tenant_scope(
                'SELECT COUNT(*) FROM %s' % table, (), table,
                data_source=self.data_source)
            cursor = self.data_source.execute(sql, tuple(params))
            row = cursor.fetchone()
            stats['target_rows'] = int(row[0]) if row else 0
        except Exception as exc:  # noqa: BLE001 - 统计失败只降级
            logger.warning('[migration] 目标表计数失败 %s: %s', table, exc)
            return stats

        prof = (derive_profile([object_type]) or {}).get(object_type) or {}
        columns = {}
        if meta_obj is not None:
            for field in meta_obj.get_persistent_fields():
                columns[field.id] = getattr(field, 'column_name', None) or field.id
        for item in prof.get('fields') or []:
            target = item.get('fk_target') or ''
            target_meta = _registry.get(target) if target else None
            target_table = str(
                getattr(target_meta, 'table_name', '') or '') if target_meta else ''
            if not target_table:
                continue
            column = columns.get(item['id'], item['id'])
            try:
                t_clause, t_params = tenant_condition(
                    table, self.data_source, column_prefix='t.')
                p_clause, p_params = tenant_condition(
                    target_table, self.data_source, column_prefix='p.')
                orphan_sql = (
                    'SELECT COUNT(*) FROM %s t WHERE t.%s IS NOT NULL '
                    "AND t.%s <> '' AND NOT EXISTS "
                    '(SELECT 1 FROM %s p WHERE p.id = t.%s%s)'
                    % (table, column, column, target_table, column,
                       (' AND ' + p_clause) if p_clause else ''))
                if t_clause:
                    orphan_sql = orphan_sql.replace(
                        ' AND NOT EXISTS', ' AND ' + t_clause + ' AND NOT EXISTS', 1)
                cursor = self.data_source.execute(
                    orphan_sql, tuple(list(t_params) + list(p_params)))
                count = int((cursor.fetchone() or [0])[0])
            except Exception as exc:  # noqa: BLE001 - 旧表缺列 → 跳过
                logger.debug('[migration] 孤儿外键计数跳过 %s.%s: %s',
                             table, column, exc)
                continue
            if count:
                stats['orphans'].append({
                    'field': item['id'], 'target': target, 'count': count})
        return stats

    # ── 执行 ──────────────────────────────────────────────────────────────
    def apply(self, ctx, plan: MigrationPlan) -> List[StepResult]:
        options = self._plan_options(plan)
        import_mode = str(options.get('import_mode') or 'upsert')
        if import_mode not in _IMPORT_MODES:
            raise MigrationError(
                errors.MODE_NOT_ALLOWED, '不支持的导入模式: %s' % import_mode)

        delete_manifest = options.get('delete_manifest')
        if import_mode == 'delete':
            allow = options.get('allow_delete') is True
            missing = [step.object for step in plan.steps or []
                       if not self._manifest_has(delete_manifest, step.object)]
            if not allow or missing:
                raise MigrationError(
                    errors.MODE_NOT_ALLOWED,
                    'delete 模式需 delete_manifest 含全部对象且 allow_delete=True'
                    + ('（缺少: %s）' % ', '.join(missing) if missing else ''))

        created_ids: Dict[str, List[Any]] = {}
        updated_rows: Dict[str, List[Dict[str, Any]]] = {}
        results: List[StepResult] = []
        results_by_object: Dict[str, Any] = {}
        context = {
            'run_id': getattr(ctx, 'run_id', None),
            'tenant_id': self._tenant(),
            'target': plan.target,
        }

        for step in plan.steps or []:
            self._raise_if_cancelled(ctx)
            object_type = step.object
            params = step.params or {}
            batch_no = params.get('batch_no')
            if not batch_no:
                results.append(StepResult(
                    step=step, ok=False, affected=0,
                    error_code=errors.APPLY_FAILED, message='缺少 staging 批次号'))
                continue
            field_map = params.get('field_map') or {}
            rows = self._staging_rows(batch_no, object_type,
                                      statuses=('pending', 'valid'))
            if not rows:
                results.append(StepResult(step=step, ok=True, affected=0,
                                          message='无待导入行'))
                continue

            payload_rows = []
            for row in rows:
                payload_rows.append({
                    'row_no': int(row['row_no']),
                    'data': self._map_row(row.get('payload') or {}, field_map),
                })

            try:
                result = self.import_service.import_rows(
                    object_type, payload_rows, import_mode=import_mode,
                    context=context, allow_delete=(import_mode == 'delete'),
                    progress_callback=lambda _info: self._raise_if_cancelled(ctx))
            except PermissionError as exc:
                raise MigrationError(errors.MODE_NOT_ALLOWED, str(exc))
            results_by_object[object_type] = result

            for item in result.get('rows') or []:
                row_no = item.get('row_no')
                if row_no is None:
                    continue
                if item.get('ok'):
                    record_id = item.get('record_id')
                    self.staging_service._mark_row(
                        batch_no, object_type, int(row_no), 'imported',
                        error_field=None, error_code=None, error_message=None)
                    if record_id is not None:
                        self._set_target_record_id(
                            batch_no, object_type, int(row_no), record_id)
                    operation = item.get('operation')
                    if operation == 'create' and record_id is not None:
                        created_ids.setdefault(object_type, []).append(record_id)
                    elif operation == 'update' and record_id is not None:
                        updated_rows.setdefault(object_type, []).append({
                            'row_no': int(row_no), 'record_id': record_id,
                        })
                else:
                    from meta.services.import_staging_service import classify_error

                    message = item.get('message') or ''
                    self.staging_service._mark_row(
                        batch_no, object_type, int(row_no), 'invalid',
                        error_field=None,
                        error_code=classify_error(message),
                        error_message=message)

            try:
                self.staging_service.apply_result(
                    batch_no, {object_type: result})
            except Exception:  # noqa: BLE001 - 回写失败不改变导入结果
                logger.warning('[migration] apply_result 回写失败 batch=%s',
                               batch_no, exc_info=True)

            failed = int(result.get('failed') or 0)
            results.append(StepResult(
                step=step, ok=failed == 0,
                affected=int(result.get('success') or 0),
                error_code='' if failed == 0 else errors.APPLY_FAILED,
                message='created=%s updated=%s deleted=%s failed=%s' % (
                    result.get('created'), result.get('updated'),
                    result.get('deleted'), failed)))

        self._write_artifact(plan, 'created_ids.json',
                             {key: value for key, value in created_ids.items()})
        self._write_artifact(plan, 'update_compensation.json',
                             {key: value for key, value in updated_rows.items()})
        self._write_artifact(plan, 'plan.json', plan.to_dict())
        if self._last_simulate is not None:
            self._write_artifact(plan, 'simulate.json',
                                 self._last_simulate.to_dict())
        return results

    # ── 对账 ──────────────────────────────────────────────────────────────
    def verify(self, ctx, plan: MigrationPlan) -> VerificationReport:
        by_object = []
        mismatches: List[Dict[str, Any]] = []
        checked = 0

        for step in plan.steps or []:
            object_type = step.object
            params = step.params or {}
            batch_no = params.get('batch_no')
            if not batch_no:
                continue
            counts = self._status_counts(batch_no, object_type)
            total = sum(counts.values())
            checked += total
            imported = counts.get('imported', 0)
            invalid = counts.get('invalid', 0)
            skipped = counts.get('skipped', 0)
            pending = counts.get('pending', 0)
            stats = self._target_stats(object_type)
            by_object.append({
                'object': object_type,
                'total': total,
                'ok': imported,
                'failed': invalid + pending,
                'skipped': skipped,
                'valid': counts.get('valid', 0),
                'pending': pending,
                'target_rows': stats.get('target_rows'),
                'orphans': stats.get('orphans') or [],
            })

            for orphan in stats.get('orphans') or []:
                if len(mismatches) >= 50:
                    break
                mismatches.append({
                    'object': object_type,
                    'field': orphan.get('field'),
                    'code': errors.TARGET_DRIFT,
                    'message': '孤儿外键 %s → %s（%s 行）' % (
                        orphan.get('field'), orphan.get('target'),
                        orphan.get('count')),
                })

            # delete 模式不产生 target_record_id，跳过漂移判定。
            if str(params.get('import_mode') or '') == 'delete':
                continue
            for row in self._imported_without_target(batch_no, object_type):
                if len(mismatches) >= 50:
                    break
                mismatches.append({
                    'object': object_type,
                    'row_no': int(row['row_no']),
                    'field': 'target_record_id',
                    'code': errors.TARGET_DRIFT,
                    'message': '已导入行缺少目标记录 id',
                })

        return VerificationReport(ok=not mismatches, checked=checked,
                                  by_object=by_object,
                                  mismatches=mismatches, partial=False)

    # ── 回滚 ──────────────────────────────────────────────────────────────
    def rollback(self, ctx, plan: MigrationPlan) -> List[StepResult]:
        created = self.artifact_store.read(
            self._tenant(), self._run_key(plan), 'created_ids.json')
        if created is None:
            raise MigrationError(
                errors.ROLLBACK_UNAVAILABLE,
                '缺少 created_ids 工件，无法确定本次新增记录')

        updated = self.artifact_store.read(
            self._tenant(), self._run_key(plan),
            'update_compensation.json') or {}
        if updated:
            self._write_artifact(plan, 'rollback_compensation.json', updated)

        results: List[StepResult] = []
        steps = list(plan.steps or [])
        for step in reversed(steps):
            object_type = step.object
            ids = list((created or {}).get(object_type) or [])
            if not ids:
                continue
            deleted = 0
            failed = 0
            messages = []
            from meta.core.manage_contract import DeleteRequest

            for record_id in ids:
                try:
                    result = self.import_service.manage_service.delete(
                        DeleteRequest(object_type=object_type, id=record_id))
                    if getattr(result, 'success', False):
                        deleted += 1
                    else:
                        failed += 1
                        messages.append(str(getattr(result, 'message', '')))
                except Exception as exc:  # noqa: BLE001 - 单条失败不中断
                    failed += 1
                    messages.append(str(exc))
            message = '删除 %d 条，失败 %d 条' % (deleted, failed)
            if messages:
                message += '（%s）' % '；'.join(messages[:3])
            results.append(StepResult(
                step=step, ok=failed == 0, affected=deleted,
                error_code='' if failed == 0 else errors.APPLY_FAILED,
                message=message))

        if not results:
            results.append(StepResult(
                step='rollback', ok=True, affected=0,
                message='无可回滚的新增记录'))
        if updated:
            results[-1].message = (
                (results[-1].message or '') +
                '；update 行需人工补偿（见 rollback_compensation.json）')
        return results

    # ── 内部工具 ──────────────────────────────────────────────────────────
    @staticmethod
    def _manifest_has(manifest: Any, object_type: str) -> bool:
        if manifest is None:
            return False
        if isinstance(manifest, str):
            return manifest == object_type
        if isinstance(manifest, dict):
            if 'objects' in manifest:
                return DataAdapter._manifest_has(
                    manifest.get('objects'), object_type)
            return object_type in manifest
        if isinstance(manifest, (list, tuple, set)):
            return object_type in manifest
        return False

    @staticmethod
    def _plan_options(plan: MigrationPlan) -> dict:
        options = {}
        for step in plan.steps or []:
            stored = (step.params or {}).get('options')
            if isinstance(stored, dict):
                options.update(stored)
        return options

    def _staging_rows(self, batch_no: str, object_type: str,
                      statuses: Tuple[str, ...]) -> List[dict]:
        from meta.services.import_staging_service import ImportStagingService

        placeholders = ', '.join('?' for _ in statuses)
        sql, params = self._scoped_sql(
            'SELECT row_no, status, raw_payload FROM %s WHERE batch_no = ? '
            'AND object_type = ? AND status IN (%s) ORDER BY row_no'
            % (_TABLE, placeholders),
            tuple([batch_no, object_type]) + tuple(statuses))
        cursor = self.data_source.execute(sql, tuple(params))
        rows = []
        for row_no, status, raw in cursor.fetchall():
            rows.append({
                'row_no': row_no,
                'status': status,
                'payload': ImportStagingService._decode_payload(raw) or {},
            })
        return rows

    def _set_target_record_id(self, batch_no: str, object_type: str,
                              row_no: int, record_id: Any) -> None:
        sql, params = self._scoped_sql(
            'UPDATE %s SET target_record_id = ? WHERE batch_no = ? '
            'AND object_type = ? AND row_no = ?' % _TABLE,
            (record_id, batch_no, object_type, row_no))
        self.data_source.execute(sql, tuple(params))

    def _status_counts(self, batch_no: str, object_type: str) -> Dict[str, int]:
        sql, params = self._scoped_sql(
            'SELECT status, COUNT(*) FROM %s WHERE batch_no = ? '
            'AND object_type = ? GROUP BY status' % _TABLE,
            (batch_no, object_type))
        cursor = self.data_source.execute(sql, tuple(params))
        return {str(status): int(count) for status, count in cursor.fetchall()}

    def _imported_without_target(self, batch_no: str,
                                 object_type: str) -> List[dict]:
        sql, params = self._scoped_sql(
            'SELECT row_no FROM %s WHERE batch_no = ? AND object_type = ? '
            "AND status = 'imported' AND (target_record_id IS NULL "
            'OR target_record_id = \'\') ORDER BY row_no' % _TABLE,
            (batch_no, object_type))
        cursor = self.data_source.execute(sql, tuple(params))
        return [{'row_no': row[0]} for row in cursor.fetchall()]

    def _write_artifact(self, plan: MigrationPlan, name: str,
                        payload: Any) -> None:
        self.artifact_store.write(self._tenant(), self._run_key(plan),
                                  name, payload)
