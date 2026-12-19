# -*- coding: utf-8 -*-
"""CD-4 运行时：包部署账本 + 包导入 plan/apply 服务。

范围（spec-layered §7 CD-4 / §9 决策 8；用户 2026-12-19 授权门禁触发）：
  · 独立账本 package_deployments（含组件结果明细 JSON），幂等记录 +
    plan_hash 防重放 + 状态查询；
  · 包导入 plan（零写入）与 apply：复用扩展包/配置包 owner 契约与预览，
    apply 前必须通过 release_gate 审批环境变量（fail-closed）；
  · 组件写入只接已存在 owner 适配器（type_dictionary / doc_conversion），
    未接适配器的组件 fail-closed；不重写领域发布事务；
  · code_extension 代码产物仍走环境发布（release_history / code_release_id），
    本服务不安装代码；种子只引用不写入（独立 L4 轨）；
  · Export：指定租户配置行（type_dictionary / doc_conversion）→ 确定性
    CP manifest zip 与摘要（可回灌 plan/apply 做跨租户分发）。
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
from datetime import datetime
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from meta.core import customizing_package as cp
from meta.core import doc_conversion_contract as doc_conversion
from meta.core import extension_package_contract as extension
from meta.core import schema_metadata
from meta.core import upgrade_preview_contract as preview
from meta.services.type_definition_guard_service import (
    TypeDefinitionGuardError,
    TypeDefinitionGuardService,
)
from tools.lib import package_delivery_contract as contract
from tools.lib import release_gate

logger = logging.getLogger(__name__)

TABLE = contract.PACKAGE_LEDGER_TABLE
AUDIT_OBJECT_TYPE = 'package_deployment'
CP_PACKAGE_TYPE = 'customizing'

#: 已接入运行时写库适配器的组件由类方法 ``_apply_<kind>_row`` 动态派生
#: （不另建第二份 component 清单；导入完成后在模块末尾赋值）。

PACKAGE_LEDGER_NOT_FOUND = 'PACKAGE_LEDGER_NOT_FOUND'
PACKAGE_LEDGER_INVALID = 'PACKAGE_LEDGER_INVALID'
PACKAGE_LEDGER_REPLAY_CONFLICT = 'PACKAGE_LEDGER_REPLAY_CONFLICT'
PACKAGE_LEDGER_STATUS_INVALID = 'PACKAGE_LEDGER_STATUS_INVALID'
PACKAGE_MANIFEST_INVALID = 'PACKAGE_MANIFEST_INVALID'
PACKAGE_CONFIG_BASELINE_REQUIRED = 'PACKAGE_CONFIG_BASELINE_REQUIRED'
PACKAGE_APPROVAL_REQUIRED = 'PACKAGE_APPROVAL_REQUIRED'
PACKAGE_COMPONENT_ADAPTER_MISSING = 'PACKAGE_COMPONENT_ADAPTER_MISSING'
PACKAGE_COMPONENT_VALIDATION_FAILED = 'PACKAGE_COMPONENT_VALIDATION_FAILED'
PACKAGE_COMPONENT_APPLY_FAILED = 'PACKAGE_COMPONENT_APPLY_FAILED'
PACKAGE_CODE_EXTENSION_STAGE_PENDING = 'PACKAGE_CODE_EXTENSION_STAGE_PENDING'
PACKAGE_PLAN_STALE = 'PACKAGE_PLAN_STALE'
PACKAGE_EXPORT_KIND_UNSUPPORTED = 'PACKAGE_EXPORT_KIND_UNSUPPORTED'
PACKAGE_EXPORT_EMPTY_COMPONENT = 'PACKAGE_EXPORT_EMPTY_COMPONENT'
PACKAGE_EXPORT_INVALID_ROW = 'PACKAGE_EXPORT_INVALID_ROW'


class PackageDeliveryError(RuntimeError):
    """包交付运行时错误（携带稳定错误码，API 层映射为 4xx/5xx）。"""

    def __init__(self, code: str, message: str):
        super().__init__('[%s] %s' % (code, message))
        self.code = code
        self.message = message


def _now() -> str:
    return datetime.now().isoformat(timespec='seconds')


def _meta_db():
    from meta.core.datasource import get_data_source
    from meta.core.db_path import get_meta_db_path
    return get_data_source('sqlite', database=get_meta_db_path())


class RulePackageDeliveryService:
    """包部署账本与包导入 apply（CD-4 运行时最小垂直切片）。"""

    def __init__(self, data_source=None):
        self._ds = data_source

    @property
    def ds(self):
        if self._ds is None:
            self._ds = _meta_db()
        return self._ds

    # ------------------------------------------------------------------
    # 账本记录
    # ------------------------------------------------------------------

    def _decode_row(self, row: Mapping[str, Any]) -> Dict[str, Any]:
        record = dict(row)
        raw = record.get('components_json')
        if raw in (None, ''):
            components: Any = []
        elif isinstance(raw, (list, tuple)):
            components = list(raw)
        else:
            try:
                components = json.loads(raw)
            except (TypeError, ValueError):
                components = []
        record['components'] = components
        return record

    def _find_by_release(self, tenant_id: int, env: str, package_code: str,
                         version: str, package_sha256: str
                         ) -> Optional[Dict[str, Any]]:
        rows = self.ds.query(
            'SELECT * FROM {0} WHERE tenant_id = ? AND env = ? AND '
            'package_code = ? AND version = ? AND package_sha256 = ? '
            'ORDER BY id DESC LIMIT 1'.format(TABLE),
            (int(tenant_id), env, package_code, version, package_sha256))
        return self._decode_row(rows[0]) if rows else None

    def record_deployment(self, record: Mapping[str, Any], *,
                          user_id: Any = None, user_name: str = None
                          ) -> Dict[str, Any]:
        """幂等写入账本记录：同发布键同 plan_hash 复用；不同 plan_hash 拒绝。"""
        try:
            validated = contract.validate_package_deployment_record(record)
        except contract.PackageDeliveryContractError as exc:
            raise PackageDeliveryError(PACKAGE_LEDGER_INVALID, exc.message) from exc
        tenant_id = int(validated.get('tenant_id') or 0)
        env = str(validated.get('env') or 'default')
        package_code = str(validated['package_code'])
        version = str(validated['version'])
        package_sha256 = str(validated['package_sha256'])
        plan_hash = str(validated['plan_hash'])
        existing = self._find_by_release(
            tenant_id, env, package_code, version, package_sha256)
        if existing is not None:
            if existing.get('plan_hash') != plan_hash:
                raise PackageDeliveryError(
                    PACKAGE_LEDGER_REPLAY_CONFLICT,
                    '同一发布键已存在不同 plan_hash 的账本记录: '
                    '%s@%s env=%s tenant=%s'
                    % (package_code, version, env, tenant_id))
            return {'record': existing, 'created': False, 'idempotent': True}

        components = validated.get('components')
        components_json = json.dumps(
            list(components or ()), ensure_ascii=False, sort_keys=True)
        now = _now()
        with self.ds.transaction():
            self.ds.execute(
                'INSERT INTO {0} (tenant_id, env, package_code, package_type, '
                'version, package_sha256, plan_hash, status, previous_version, '
                'rollback_ref, approval, operator, code_release_id, '
                'components_json, created_at, updated_at) '
                'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)'
                .format(TABLE),
                (
                    tenant_id,
                    env,
                    package_code,
                    str(validated['package_type']),
                    version,
                    package_sha256,
                    plan_hash,
                    str(validated['status']),
                    str(validated.get('previous_version') or ''),
                    str(validated.get('rollback_ref') or ''),
                    str(validated.get('approval') or ''),
                    str(validated.get('operator') or ''),
                    str(validated.get('code_release_id') or ''),
                    components_json,
                    now,
                    now,
                ),
            )
            created = self._find_by_release(
                tenant_id, env, package_code, version, package_sha256)
        if created is None:
            raise PackageDeliveryError(
                PACKAGE_LEDGER_INVALID, '账本记录写入后未能读回')
        self._audit('CREATE', created, user_id=user_id, user_name=user_name)
        return {'record': created, 'created': True, 'idempotent': False}

    def update_status(self, deployment_id: Any, status: str, *,
                      components: Optional[Sequence[Mapping[str, Any]]] = None,
                      user_id: Any = None, user_name: str = None
                      ) -> Dict[str, Any]:
        if str(status) not in contract.PACKAGE_LEDGER_STATUSES:
            raise PackageDeliveryError(
                PACKAGE_LEDGER_STATUS_INVALID,
                'status 非法: %r（合法: %s）'
                % (status, '/'.join(contract.PACKAGE_LEDGER_STATUSES)))
        existing = self.get_deployment(deployment_id)
        if existing is None:
            raise PackageDeliveryError(
                PACKAGE_LEDGER_NOT_FOUND,
                '账本记录不存在: %r' % (deployment_id,))
        components_value = (
            list(components) if components is not None
            else list(existing.get('components') or []))
        components_json = json.dumps(
            components_value, ensure_ascii=False, sort_keys=True)
        with self.ds.transaction():
            self.ds.execute(
                'UPDATE {0} SET status = ?, components_json = ?, '
                'updated_at = ? WHERE id = ?'.format(TABLE),
                (str(status), components_json, _now(), existing['id']),
            )
        updated = self.get_deployment(deployment_id)
        if updated is None:
            raise PackageDeliveryError(
                PACKAGE_LEDGER_NOT_FOUND,
                '账本记录更新后未找到: %r' % (deployment_id,))
        self._audit('UPDATE', updated, user_id=user_id, user_name=user_name,
                    old_data=existing)
        return updated

    def get_deployment(self, deployment_id: Any) -> Optional[Dict[str, Any]]:
        rows = self.ds.query(
            'SELECT * FROM {0} WHERE id = ?'.format(TABLE), (deployment_id,))
        return self._decode_row(rows[0]) if rows else None

    def list_deployments(self, *, tenant_id: Optional[int] = None,
                         env: Optional[str] = None,
                         package_code: Optional[str] = None,
                         limit: int = 100) -> List[Dict[str, Any]]:
        clauses: List[str] = []
        params: List[Any] = []
        if tenant_id is not None:
            clauses.append('tenant_id = ?')
            params.append(int(tenant_id))
        if env not in (None, ''):
            clauses.append('env = ?')
            params.append(str(env))
        if package_code not in (None, ''):
            clauses.append('package_code = ?')
            params.append(str(package_code))
        sql = 'SELECT * FROM {0}'.format(TABLE)
        if clauses:
            sql += ' WHERE ' + ' AND '.join(clauses)
        sql += ' ORDER BY id DESC LIMIT ?'
        params.append(max(1, int(limit)))
        return [self._decode_row(row)
                for row in self.ds.query(sql, tuple(params))]

    def _audit(self, action: str, record: Mapping[str, Any], *,
               user_id: Any = None, user_name: str = None,
               old_data: Optional[Mapping[str, Any]] = None) -> None:
        try:
            from meta.core.audit_service import AuditService
            AuditService(self.ds).log(
                object_type=AUDIT_OBJECT_TYPE,
                object_id='%s:%s:%s' % (
                    record.get('package_code'), record.get('version'),
                    record.get('id')),
                action=action,
                user_id=user_id if user_id not in (None, '') else 'system',
                user_name=user_name or record.get('operator') or 'system',
                old_data=dict(old_data) if old_data is not None else None,
                new_data=dict(record),
                extra_data={
                    'tenant_id': record.get('tenant_id'),
                    'env': record.get('env'),
                    'plan_hash': record.get('plan_hash'),
                    'status': record.get('status'),
                },
            )
        except Exception:  # noqa: BLE001 - 审计失败不阻断业务结果
            logger.exception('[package-delivery] 写审计失败: %s',
                             record.get('package_code'))

    # ------------------------------------------------------------------
    # 包导入 plan
    # ------------------------------------------------------------------

    def _prepare_manifest(self, manifest: Mapping[str, Any]) -> Dict[str, Any]:
        if not isinstance(manifest, Mapping):
            raise PackageDeliveryError(
                PACKAGE_MANIFEST_INVALID, 'manifest 必须为对象')
        if 'package_type' in manifest:
            try:
                normalized = extension.validate_extension_manifest(manifest)
                parts = extension.decompose_extension_package(normalized)
            except (extension.ExtensionPackageError,
                    cp.CustomizingPackageError) as exc:
                raise PackageDeliveryError(
                    getattr(exc, 'code', None) or PACKAGE_MANIFEST_INVALID,
                    getattr(exc, 'message', str(exc))) from exc
            baseline = parts.get('customizing_baseline')
            if baseline is None:
                raise PackageDeliveryError(
                    PACKAGE_CONFIG_BASELINE_REQUIRED,
                    '扩展包未携带 customizing_baseline 配置基线组件')
            return {
                'is_extension': True,
                'manifest': normalized,
                'baseline_manifest': baseline,
                'code_extension': list(parts.get('code_extension') or ()),
                'seed_refs': list(parts.get('master_data_seed_refs') or ()),
                'package_type': str(normalized['package_type']),
            }
        try:
            normalized = cp.validate_manifest(manifest)
        except cp.CustomizingPackageError as exc:
            raise PackageDeliveryError(
                getattr(exc, 'code', None) or PACKAGE_MANIFEST_INVALID,
                exc.message) from exc
        return {
            'is_extension': False,
            'manifest': normalized,
            'baseline_manifest': normalized,
            'code_extension': [],
            'seed_refs': [],
            'package_type': CP_PACKAGE_TYPE,
        }

    def _load_existing_rows(self, tenant_id: Any, kind: str,
                            entity: str) -> List[Dict[str, Any]]:
        if entity == 'type_definition':
            rows = self.ds.query(
                'SELECT * FROM type_definitions WHERE tenant_id = ?',
                (int(tenant_id),))
            return [dict(row) for row in rows]
        if entity == 'doc_flow_rule':
            rows = self.ds.query(
                'SELECT * FROM doc_flow_rule WHERE tenant_id = ?',
                (int(tenant_id),))
            return [dict(row) for row in rows]
        if entity == 'number_sequence':
            rows = self.ds.query(
                'SELECT * FROM number_sequences WHERE tenant_id = ?',
                (int(tenant_id),))
            return [dict(row) for row in rows]
        if entity == 'control_parameter_value':
            from meta.core.control_parameter_service import (
                list_active_parameter_values)
            return list_active_parameter_values(self.ds, int(tenant_id))
        if entity == 'line_type_assignment':
            rows = self.ds.query(
                "SELECT * FROM line_type_assignments "
                "WHERE tenant_id = ? AND status = 'active'",
                (int(tenant_id),))
            return [dict(row) for row in rows]
        return []

    def _collect_existing_rows(self, tenant_id: Any,
                               baseline: Mapping[str, Any]
                               ) -> Dict[str, Dict[str, List[Dict[str, Any]]]]:
        rows: Dict[str, Dict[str, List[Dict[str, Any]]]] = {}
        for component in baseline.get('components') or ():
            kind = component['kind']
            entities = cp.component_spec(kind)['entities']
            for entity in entities:
                loaded = self._load_existing_rows(tenant_id, kind, entity)
                if loaded:
                    rows.setdefault(kind, {})[entity] = loaded
        return rows

    def _normalize_row_for_plan(self, entity_meta: Mapping[str, Any],
                                row: Mapping[str, Any]) -> Dict[str, Any]:
        """把库行/payload 行归一到 schema 默认值 + 字段类型，避免误判 manual_merge。"""
        if not isinstance(row, Mapping):
            return row  # type: ignore[return-value]
        schema_name = entity_meta.get('schema_name') or ''
        defaults = (schema_metadata.schema_field_defaults(schema_name)
                    if schema_name else {})
        field_types = entity_meta.get('field_types') or {}
        normalized: Dict[str, Any] = {}
        for field in entity_meta.get('export_fields') or ():
            present = field in row
            value = row.get(field)
            if (not present or value is None) and field in defaults:
                value = defaults[field]
            field_type = field_types.get(field)
            if isinstance(field_type, list):
                if isinstance(value, str):
                    text = value.strip()
                    try:
                        parsed = json.loads(text) if text else value
                    except ValueError:
                        parsed = value
                    if isinstance(parsed, (dict, list)):
                        value = parsed
            elif value is not None:
                if field_type == 'boolean':
                    if isinstance(value, str):
                        value = value.strip().lower() in ('1', 'true', 'yes')
                    else:
                        value = bool(value)
                elif field_type == 'integer':
                    try:
                        value = int(value)
                    except (TypeError, ValueError):
                        pass
                elif field_type == 'number':
                    try:
                        value = float(value)
                    except (TypeError, ValueError):
                        pass
            normalized[field] = value
        return normalized

    def _normalize_rows_for_plan(self, baseline: Mapping[str, Any],
                                 rows: Optional[Mapping[str, Any]]
                                 ) -> Optional[Mapping[str, Any]]:
        if not rows:
            return rows
        schema_entities: Dict[str, Dict[str, Any]] = {}
        for component in baseline.get('components') or ():
            kind = component['kind']
            if kind not in cp.COMPONENT_KINDS:
                continue
            for entity, entity_meta in cp.component_spec(kind)[
                    'entities'].items():
                schema_entities.setdefault(kind, {})[entity] = dict(
                    entity_meta, schema_name=entity)
        result: Dict[str, Dict[str, List[Dict[str, Any]]]] = {}
        for kind, entities in rows.items():
            kind_out: Dict[str, List[Dict[str, Any]]] = {}
            for entity, entity_rows in (entities or {}).items():
                meta = schema_entities.get(kind, {}).get(entity)
                if meta is None:
                    kind_out[entity] = [dict(row) for row in entity_rows or ()]
                    continue
                kind_out[entity] = [
                    self._normalize_row_for_plan(meta, row)
                    for row in entity_rows or ()
                ]
            result[kind] = kind_out
        return result

    def plan_import(self, manifest: Mapping[str, Any], *, tenant_id: Any,
                    env: str = 'default',
                    existing_rows: Optional[Mapping[str, Any]] = None,
                    base_rows: Optional[Mapping[str, Any]] = None,
                    previous_version: Optional[str] = None,
                    revert_requests: Sequence[Any] = (),
                    approved_reverts: Sequence[Any] = ()) -> Dict[str, Any]:
        """零写入导入计划（不写库、不写账本）；返回 plan + 账本预览字段。"""
        prepared = self._prepare_manifest(manifest)
        baseline = prepared['baseline_manifest']
        effective_existing = existing_rows
        if effective_existing is None:
            effective_existing = self._collect_existing_rows(
                tenant_id, baseline)
        effective_existing = self._normalize_rows_for_plan(
            baseline, effective_existing)
        effective_base = self._normalize_rows_for_plan(baseline, base_rows)
        if prepared['is_extension']:
            try:
                plan = extension.plan_extension_package_apply(
                    prepared['manifest'],
                    tenant_id=tenant_id,
                    existing_rows=effective_existing,
                    base_rows=effective_base,
                    previous_version=previous_version,
                    revert_requests=revert_requests,
                    approved_reverts=approved_reverts,
                )
            except (extension.ExtensionPackageError,
                    cp.CustomizingPackageError) as exc:
                raise PackageDeliveryError(
                    getattr(exc, 'code', None) or PACKAGE_MANIFEST_INVALID,
                    getattr(exc, 'message', str(exc))) from exc
            config_plan = plan['config_plan']
            package_sha256 = plan['extension_manifest_sha256']
            requires_stage = bool(plan.get('requires_stage'))
            delivery = plan.get('delivery', 'pull')
            seed_refs = list(plan.get('seed_refs') or ())
        else:
            try:
                plan = cp.plan_package_import(
                    prepared['manifest'],
                    existing_rows=effective_existing,
                    base_rows=effective_base,
                    tenant_id=tenant_id,
                    revert_requests=revert_requests,
                    approved_reverts=approved_reverts,
                    previous_version=previous_version,
                )
            except cp.CustomizingPackageError as exc:
                raise PackageDeliveryError(
                    getattr(exc, 'code', None) or PACKAGE_MANIFEST_INVALID,
                    exc.message) from exc
            config_plan = plan
            package_sha256 = plan['package_sha256']
            requires_stage = False
            delivery = 'pull'
            seed_refs = []
        action = ('package-upgrade' if str(previous_version or '').strip()
                  else 'package-install')
        planned_items = list(config_plan.get('preview', {}).get('items') or ())
        counts: Dict[str, int] = {}
        for item in planned_items:
            disposition = str(item.get('predicted_disposition'))
            counts[disposition] = counts.get(disposition, 0) + 1
        return {
            'dry_run': True,
            'applied': False,
            'write_count': 0,
            'tenant_id': tenant_id,
            'env': env,
            'action': action,
            'approval_env': contract.package_approval_env(action),
            'package_code': plan['package_code'],
            'package_type': prepared['package_type'],
            'version': plan['version'],
            'previous_version': str(previous_version or ''),
            'package_sha256': package_sha256,
            'plan_hash': plan['plan_hash'],
            'requires_stage': requires_stage,
            'delivery': delivery,
            'seed_refs': seed_refs,
            'seed_track': ('independent_l4_seed' if seed_refs else None),
            'touches_master_data_rows': False,
            'disposition_counts': counts,
            'config_plan': config_plan,
            'manifest': prepared['manifest'],
            'baseline_manifest': baseline,
        }

    # ------------------------------------------------------------------
    # 包导入 apply
    # ------------------------------------------------------------------

    def apply_import(self, manifest: Mapping[str, Any], *, tenant_id: Any,
                     env: str = 'default', operator: str = '',
                     user_id: Any = None, user_name: str = None,
                     existing_rows: Optional[Mapping[str, Any]] = None,
                     base_rows: Optional[Mapping[str, Any]] = None,
                     previous_version: Optional[str] = None,
                     revert_requests: Sequence[Any] = (),
                     approved_reverts: Sequence[Any] = (),
                     approval_env: Optional[Mapping[str, str]] = None
                     ) -> Dict[str, Any]:
        """执行包导入：审批闸门 → 组件级事务写入 → 账本记录（幂等）。"""
        plan = self.plan_import(
            manifest,
            tenant_id=tenant_id,
            env=env,
            existing_rows=existing_rows,
            base_rows=base_rows,
            previous_version=previous_version,
            revert_requests=revert_requests,
            approved_reverts=approved_reverts,
        )
        prepared = self._prepare_manifest(manifest)
        if prepared['code_extension']:
            raise PackageDeliveryError(
                PACKAGE_CODE_EXTENSION_STAGE_PENDING,
                '含 code_extension 的扩展包需先经环境发布（code_release_id）'
                '完成代码阶段，本服务不安装代码产物')
        action = plan['action']
        env_var = plan['approval_env']
        try:
            release_gate.require_approval(
                action, env_var,
                env=dict(approval_env) if approval_env is not None else None)
        except release_gate.ReleaseGateError as exc:
            raise PackageDeliveryError(
                PACKAGE_APPROVAL_REQUIRED, str(exc)) from exc

        config_plan = plan['config_plan']
        items = list(config_plan.get('preview', {}).get('items') or ())
        todo_by_component: Dict[str, List[Mapping[str, Any]]] = {}
        for item in items:
            if item.get('predicted_disposition') in (
                    'insert', 'update', 'revert'):
                todo_by_component.setdefault(
                    item['component'], []).append(item)
        missing = sorted(set(todo_by_component) - set(SUPPORTED_COMPONENTS))
        if missing:
            raise PackageDeliveryError(
                PACKAGE_COMPONENT_ADAPTER_MISSING,
                '组件缺少运行时写库适配器: %s（当前支持: %s）'
                % (','.join(missing), ','.join(SUPPORTED_COMPONENTS)))

        tenant_key = int(tenant_id or 0)
        existing_ledger = self._find_by_release(
            tenant_key, env, plan['package_code'], plan['version'],
            plan['package_sha256'])
        if existing_ledger is not None:
            if existing_ledger.get('status') in (
                    'applied', 'partial', 'reverted'):
                return {
                    'plan': plan,
                    'ledger': existing_ledger,
                    'applied': False,
                    'write_count': 0,
                    'idempotent': True,
                }
            if existing_ledger.get('plan_hash') != plan['plan_hash']:
                raise PackageDeliveryError(
                    PACKAGE_LEDGER_REPLAY_CONFLICT,
                    '同一发布键已存在不同 plan_hash 的账本记录: %s@%s'
                    % (plan['package_code'], plan['version']))

        baseline = plan['baseline_manifest']
        incoming: Dict[Tuple[str, str, Tuple[str, ...]], Mapping[str, Any]] = {}
        for component in baseline.get('components') or ():
            kind = component['kind']
            for entity, entity_meta in cp.component_spec(kind)['entities'].items():
                key_fields = tuple(entity_meta['key_fields'])
                for row in component['payload'].get(entity) or ():
                    incoming[(kind, entity, preview.row_key(row, key_fields))] = row

        results: List[Dict[str, Any]] = []
        total_written = 0
        for component in baseline.get('components') or ():
            kind = component['kind']
            pending_items = todo_by_component.get(kind) or []
            if not pending_items:
                results.append({
                    'component': kind, 'result': 'skipped', 'rows': 0})
                continue
            applied_rows = 0
            try:
                with self.ds.transaction():
                    for item in pending_items:
                        key = tuple(item['key'])
                        row = incoming.get((kind, item['entity'], key))
                        if row is None:
                            raise PackageDeliveryError(
                                PACKAGE_PLAN_STALE,
                                '计划项未在基线 payload 中找到: %s:%s:%s'
                                % (kind, item['entity'], key))
                        applied_rows += self._apply_component_row(
                            kind, item['entity'], row, tenant_key,
                            user_id=user_id, user_name=user_name)
                results.append({
                    'component': kind, 'result': 'applied',
                    'rows': applied_rows})
                total_written += applied_rows
            except Exception as exc:  # noqa: BLE001 - 组件级失败汇总入账本
                logger.exception(
                    '[package-delivery] 组件 apply 失败: %s', kind)
                code = getattr(exc, 'code', None) or PACKAGE_COMPONENT_APPLY_FAILED
                message = getattr(exc, 'message', None) or str(exc)
                results.append({
                    'component': kind, 'result': 'failed', 'rows': 0,
                    'code': code, 'message': message})

        failed = [item for item in results if item['result'] == 'failed']
        applied_any = any(item['result'] == 'applied' for item in results)
        if not failed:
            status = 'applied'
        elif applied_any:
            status = 'partial'
        else:
            status = 'failed'

        if existing_ledger is not None:
            ledger = self.update_status(
                existing_ledger['id'], status, components=results,
                user_id=user_id, user_name=user_name)
        else:
            ledger = self.record_deployment({
                'package_code': plan['package_code'],
                'package_type': plan['package_type'],
                'version': plan['version'],
                'package_sha256': plan['package_sha256'],
                'plan_hash': plan['plan_hash'],
                'tenant_id': tenant_key,
                'env': env,
                'status': status,
                'previous_version': str(previous_version or ''),
                'rollback_ref': '',
                'approval': env_var,
                'operator': worker_name(operator, user_name),
                'code_release_id': '',
                'components': results,
            }, user_id=user_id, user_name=user_name)['record']

        return {
            'plan': plan,
            'ledger': ledger,
            'applied': True,
            'write_count': total_written,
            'component_results': results,
            'idempotent': False,
            'seed_refs': plan['seed_refs'],
            'seed_track': plan['seed_track'],
        }

    # ------------------------------------------------------------------
    # 包导出（Export 运行时：租户配置行 → CP manifest zip）
    # ------------------------------------------------------------------

    def _export_row(self, entity_meta: Mapping[str, Any],
                    row: Mapping[str, Any]) -> Dict[str, Any]:
        field_types = entity_meta.get('field_types') or {}
        required = set(entity_meta.get('required_fields') or ())
        exported: Dict[str, Any] = {}
        for field in entity_meta.get('export_fields') or ():
            value = row.get(field)
            if value is None:
                if field in required:
                    raise PackageDeliveryError(
                        PACKAGE_EXPORT_INVALID_ROW,
                        '租户行缺少必填字段: %s' % field)
                continue
            field_type = field_types.get(field)
            if isinstance(field_type, list):
                if isinstance(value, str):
                    text = value.strip()
                    if text == '':
                        value = {} if 'object' in field_type else []
                    else:
                        try:
                            value = json.loads(text)
                        except ValueError:
                            pass
            elif field_type == 'boolean':
                if isinstance(value, str):
                    value = value.strip().lower() in ('1', 'true', 'yes')
                else:
                    value = bool(value)
            elif field_type == 'integer':
                try:
                    value = int(value)
                except (TypeError, ValueError):
                    pass
            elif field_type == 'number':
                try:
                    value = float(value)
                except (TypeError, ValueError):
                    pass
            elif field_type == 'string' and not isinstance(value, str):
                value = str(value)
            exported[field] = value
        return exported

    def export_package(self, *, package_code: str, publisher: str,
                       version: str, scope: Any, tenant_id: Any,
                       component_kinds: Optional[Sequence[str]] = None,
                       name: Optional[str] = None) -> Dict[str, Any]:
        """导出指定租户的配置行生成 CP manifest zip（确定性 zip + sha256）。"""
        explicit_kinds = component_kinds is not None
        kinds = list(component_kinds) if explicit_kinds else list(
            SUPPORTED_COMPONENTS)
        for kind in kinds:
            if kind not in cp.COMPONENT_KINDS:
                raise PackageDeliveryError(
                    PACKAGE_EXPORT_KIND_UNSUPPORTED,
                    '未知组件: %s' % kind)
            if kind not in SUPPORTED_COMPONENTS:
                raise PackageDeliveryError(
                    PACKAGE_EXPORT_KIND_UNSUPPORTED,
                    '组件暂不支持导出: %s（当前支持: %s）'
                    % (kind, ','.join(SUPPORTED_COMPONENTS)))
        ordered = [kind for kind in cp.COMPONENT_APPLY_ORDER if kind in kinds]
        tenant_key = int(tenant_id)
        components = []
        summary: List[Dict[str, Any]] = []
        for kind in ordered:
            entity_payloads: Dict[str, List[Dict[str, Any]]] = {}
            skipped_empty = False
            for entity, entity_meta in cp.component_spec(kind)[
                    'entities'].items():
                rows = self._load_existing_rows(tenant_key, kind, entity)
                exported = [self._export_row(entity_meta, row)
                            for row in rows]
                if not exported:
                    if explicit_kinds:
                        raise PackageDeliveryError(
                            PACKAGE_EXPORT_EMPTY_COMPONENT,
                            '组件 %s 在 tenant=%s 下没有可导出行'
                            % (kind, tenant_key))
                    skipped_empty = True
                    break
                entity_payloads[entity] = exported
                summary.append({
                    'kind': kind, 'entity': entity, 'rows': len(exported)})
            if skipped_empty:
                continue
            components.append(cp.seal_component(
                kind, name or kind, entity_payloads))
        if not components:
            raise PackageDeliveryError(
                PACKAGE_EXPORT_EMPTY_COMPONENT,
                'tenant=%s 下没有任何可导出的配置行' % tenant_key)
        try:
            manifest = cp.build_package_manifest(
                package_code=package_code,
                publisher=publisher,
                version=version,
                scope=scope,
                components=components,
            )
            zip_bytes = cp.build_package_zip(manifest)
        except cp.CustomizingPackageError as exc:
            raise PackageDeliveryError(
                getattr(exc, 'code', None) or PACKAGE_MANIFEST_INVALID,
                exc.message) from exc
        return {
            'package_code': manifest['package_code'],
            'publisher': manifest['publisher'],
            'version': manifest['version'],
            'scope': manifest['scope'],
            'tenant_id': tenant_key,
            'package_sha256': cp.package_sha256(manifest),
            'manifest_sha256': cp.manifest_sha256(manifest),
            'zip_sha256': hashlib.sha256(zip_bytes).hexdigest(),
            'zip_base64': base64.b64encode(zip_bytes).decode('ascii'),
            'components': summary,
            'seed_track': None,
            'touches_master_data_rows': False,
        }

    # ------------------------------------------------------------------
    # 组件写库适配器（只接已存在 owner）
    # ------------------------------------------------------------------

    @staticmethod
    def _kind_for_entity(entity: str) -> Optional[str]:
        for kind in cp.COMPONENT_KINDS:
            if entity in cp.component_spec(kind)['entities']:
                return kind
        return None

    def _apply_component_row(self, kind: str, entity: str,
                             row: Mapping[str, Any], tenant_id: int, *,
                             user_id: Any = None,
                             user_name: Optional[str] = None) -> int:
        method = getattr(self, '_apply_%s_row' % kind, None)
        if not callable(method):
            raise PackageDeliveryError(
                PACKAGE_COMPONENT_ADAPTER_MISSING,
                '组件缺少运行时写库适配器: %s' % kind)
        return method(
            tenant_id, entity, row, user_id=user_id, user_name=user_name)

    def _apply_type_dictionary_row(self, tenant_id: int, entity: str,
                                   row: Mapping[str, Any], *,
                                   user_id: Any = None,
                                   user_name: Optional[str] = None) -> int:
        if entity != 'type_definition':
            raise PackageDeliveryError(
                PACKAGE_COMPONENT_ADAPTER_MISSING,
                '实体未接适配器: %s' % entity)
        kind_name = self._kind_for_entity(entity)
        entity_meta = cp.component_spec(kind_name)['entities'][entity]
        key_fields = tuple(entity_meta['key_fields'])
        key = preview.row_key(row, key_fields)
        data = dict(row)
        data['tenant_id'] = int(tenant_id)
        level = str(data.get('level') or '')
        if level == 'header' and not data.get('line_category'):
            data['line_category'] = None
        elif level == 'line':
            if not data.get('line_category'):
                defaults = schema_metadata.schema_field_defaults(
                    'type_definition')
                data['line_category'] = defaults.get('line_category') or 'material'
            if not data.get('document_category'):
                data['document_category'] = None
        where = ' AND '.join(
            ['tenant_id = ?'] + ['%s = ?' % field for field in key_fields])
        rows = self.ds.query(
            'SELECT * FROM type_definitions WHERE ' + where,
            tuple([int(tenant_id)] + list(key)))
        existing = dict(rows[0]) if rows else None
        effective = dict(existing or {})
        effective.update({k: v for k, v in data.items() if k != 'id'})
        effective['tenant_id'] = int(tenant_id)
        try:
            TypeDefinitionGuardService(self.ds).validate_write(
                effective,
                exclude_id=existing.get('id') if existing else None)
        except TypeDefinitionGuardError as exc:
            raise PackageDeliveryError(
                PACKAGE_COMPONENT_VALIDATION_FAILED,
                'type_definition 校验失败(%s/%s): %s'
                % (exc.field_name or 'row', exc.rule or 'guard', exc)) from exc
        if existing is not None:
            columns = [col for col in data
                       if col not in key_fields and col != 'id']
            if not columns:
                return 0
            assignments = ', '.join('%s = ?' % col for col in columns)
            self.ds.execute(
                'UPDATE type_definitions SET %s WHERE id = ? AND tenant_id = ?'
                % assignments,
                tuple(data[col] for col in columns)
                + (existing['id'], int(tenant_id)))
            return 1
        columns = [col for col in data if col != 'id']
        placeholders = ', '.join('?' for _ in columns)
        self.ds.execute(
            'INSERT INTO type_definitions (%s) VALUES (%s)'
            % (', '.join(columns), placeholders),
            tuple(data[col] for col in columns))
        return 1

    def _apply_numbering_row(self, tenant_id: int, entity: str,
                             row: Mapping[str, Any], *,
                             user_id: Any = None,
                             user_name: Optional[str] = None) -> int:
        if entity != 'number_sequence':
            raise PackageDeliveryError(
                PACKAGE_COMPONENT_ADAPTER_MISSING,
                '实体未接适配器: %s' % entity)
        from meta.core.number_sequence_engine import NumberSequenceEngine
        data = dict(row)
        data['tenant_id'] = int(tenant_id)
        scope_fields = data.get('scope_fields')
        if scope_fields is not None and not isinstance(scope_fields, str):
            data['scope_fields'] = json.dumps(
                scope_fields, ensure_ascii=False)
        try:
            NumberSequenceEngine(self.ds).validate_pattern(
                str(data.get('pattern') or ''))
        except Exception as exc:  # noqa: BLE001
            raise PackageDeliveryError(
                PACKAGE_COMPONENT_VALIDATION_FAILED,
                'number_sequence pattern 非法: %s' % exc) from exc
        code = data.get('code')
        rows = self.ds.query(
            'SELECT * FROM number_sequences WHERE tenant_id = ? AND code = ?',
            (int(tenant_id), code))
        existing = dict(rows[0]) if rows else None
        if existing is not None:
            columns = [col for col in data
                       if col not in ('code', 'id')]
            if not columns:
                return 0
            assignments = ', '.join('%s = ?' % col for col in columns)
            self.ds.execute(
                'UPDATE number_sequences SET %s '
                'WHERE id = ? AND tenant_id = ?' % assignments,
                tuple(data[col] for col in columns)
                + (existing['id'], int(tenant_id)))
            return 1
        columns = [col for col in data if col != 'id']
        placeholders = ', '.join('?' for _ in columns)
        self.ds.execute(
            'INSERT INTO number_sequences (%s) VALUES (%s)'
            % (', '.join(columns), placeholders),
            tuple(data[col] for col in columns))
        return 1

    def _apply_control_parameter_row(self, tenant_id: int, entity: str,
                                     row: Mapping[str, Any], *,
                                     user_id: Any = None,
                                     user_name: Optional[str] = None) -> int:
        return self._apply_rule_config_row(
            'control_parameter_value', entity, row, tenant_id,
            user_id=user_id, user_name=user_name)

    def _apply_line_type_assignment_row(self, tenant_id: int, entity: str,
                                        row: Mapping[str, Any], *,
                                        user_id: Any = None,
                                        user_name: Optional[str] = None) -> int:
        return self._apply_rule_config_row(
            'line_type_assignment', entity, row, tenant_id,
            user_id=user_id, user_name=user_name)

    def _apply_rule_config_row(self, target: str, entity: str,
                               row: Mapping[str, Any], tenant_id: int, *,
                               user_id: Any = None,
                               user_name: Optional[str] = None) -> int:
        if entity != target:
            raise PackageDeliveryError(
                PACKAGE_COMPONENT_ADAPTER_MISSING,
                '实体未接适配器: %s' % entity)
        from meta.core.rule_targets import RULE_TARGETS
        from meta.core.tenant_context import tenant_scope
        from meta.services.rule_config_publish_service import (
            RuleConfigError, RuleConfigPublishService)
        if str(row.get('status') or 'active') != 'active':
            raise PackageDeliveryError(
                PACKAGE_COMPONENT_VALIDATION_FAILED,
                '%s 仅支持 active 行: %r' % (target, row.get('status')))
        target_spec = RULE_TARGETS[target]
        payload = {
            field: row.get(field)
            for field in list(target_spec['key_fields'])
            + list(target_spec['value_fields'])
        }
        try:
            with tenant_scope(int(tenant_id)):
                service = RuleConfigPublishService(self.ds)
                service.save_draft(
                    target, payload,
                    user_id=user_id, user_name=user_name)
                service.publish(
                    target, payload=payload,
                    user_id=user_id, user_name=user_name)
        except RuleConfigError as exc:
            raise PackageDeliveryError(
                PACKAGE_COMPONENT_VALIDATION_FAILED,
                '%s 发布校验失败: %s' % (target, exc)) from exc
        return 1

    def _apply_doc_conversion_row(self, tenant_id: int, entity: str,
                                  row: Mapping[str, Any], *,
                                  user_id: Any = None,
                                  user_name: Optional[str] = None) -> int:
        if entity != 'doc_flow_rule':
            raise PackageDeliveryError(
                PACKAGE_COMPONENT_ADAPTER_MISSING,
                '实体未接适配器: %s' % entity)
        rule = dict(row)
        for field in ('field_map', 'transform', 'lookup_ref'):
            value = rule.get(field)
            if isinstance(value, str):
                text = value.strip()
                try:
                    rule[field] = json.loads(text) if text else {}
                except ValueError:
                    pass
        for field in ('copied_fields', 'split_key', 'merge_key',
                      'display_fields'):
            value = rule.get(field)
            if isinstance(value, str):
                text = value.strip()
                try:
                    rule[field] = json.loads(text) if text else []
                except ValueError:
                    pass
        try:
            doc_conversion.publish_rule(
                self.ds, rule, tenant_id=int(tenant_id))
        except doc_conversion.DocConversionConfigError as exc:
            raise PackageDeliveryError(
                PACKAGE_COMPONENT_VALIDATION_FAILED,
                'doc_conversion 校验失败(%s): %s'
                % (exc.code, exc)) from exc
        return 1


def _supported_components() -> Tuple[str, ...]:
    return tuple(
        kind for kind in cp.COMPONENT_KINDS
        if callable(getattr(
            RulePackageDeliveryService, '_apply_%s_row' % kind, None)))


SUPPORTED_COMPONENTS = _supported_components()


def worker_name(operator: str, user_name: Optional[str]) -> str:
    return str(operator or user_name or 'system')


_default_service: Optional[RulePackageDeliveryService] = None


def get_rule_package_delivery_service() -> RulePackageDeliveryService:
    """API 层懒取默认服务（测试可 monkeypatch 本函数或传入 data_source）。"""
    global _default_service
    if _default_service is None:
        _default_service = RulePackageDeliveryService()
    return _default_service


def reset_rule_package_delivery_service() -> None:
    global _default_service
    _default_service = None
