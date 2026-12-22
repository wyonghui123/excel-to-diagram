# -*- coding: utf-8 -*-
"""CD-4 运行时：包部署账本 + 包导入 plan/apply 服务。

范围（spec-layered §7 CD-4 / §9 决策 8；用户 2026-12-19 授权门禁触发）：
  · 独立账本 package_deployments（含组件结果明细 JSON），幂等记录 +
    plan_hash 防重放 + 状态查询；
  · 包导入 plan（零写入）与 apply：复用扩展包/配置包 owner 契约与预览，
    apply 前必须通过 release_gate 审批环境变量（fail-closed）；
  · 组件写入只接已存在 owner 适配器（type_dictionary / numbering /
    control_parameter / line_type_assignment / doc_conversion /
    attribute_dictionary / rule_model），未接适配器的组件 fail-closed；
    不重写领域发布事务；
  · code_extension 代码产物仍走环境发布（release_history / code_release_id），
    本服务不安装代码；种子只引用不写入（独立 L4 轨）；
  · Export：指定租户配置行（component 封闭集合，仅导出有行实体）→ 确定性
    CP manifest zip 与摘要（可回灌 plan/apply 做跨租户分发）。
"""
from __future__ import annotations

import base64
import copy
import hashlib
import json
import logging
import os
from datetime import datetime
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from meta.core import customizing_package as cp
from meta.core import doc_conversion_contract as doc_conversion
from meta.core.attribute_origin import (
    ORIGIN_EXTENSION,
    baseline_provenance,
    effective_origin,
    row_layer_rank)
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
#: AI-L6r 扩展包安装态/升级/回滚/push 运行时错误码
PACKAGE_INSTALLATION_NOT_FOUND = 'PACKAGE_INSTALLATION_NOT_FOUND'
PACKAGE_INSTALLATION_CONFLICT = 'PACKAGE_INSTALLATION_CONFLICT'
PACKAGE_INSTALLATION_STATUS_INVALID = 'PACKAGE_INSTALLATION_STATUS_INVALID'
PACKAGE_PUSH_NOT_ALLOWED = 'PACKAGE_PUSH_NOT_ALLOWED'
PACKAGE_REVERT_APPROVAL_REQUIRED = 'PACKAGE_REVERT_APPROVAL_REQUIRED'
PACKAGE_MIGRATION_APPROVAL_REQUIRED = 'PACKAGE_MIGRATION_APPROVAL_REQUIRED'

INSTALLATION_TABLE = extension.INSTALLATION_TABLE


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


_EMBEDDED_SEED_KEYS = frozenset({
    'seed_rows', 'seed_template', 'seed_data', 'seed_deployments',
})


def _reject_embedded_seed_payload(value: Any, path: str = 'manifest') -> None:
    """服务层兜底：配置包/扩展包 payload 不得内嵌种子行（种子走独立 L4 轨）。"""
    if isinstance(value, Mapping):
        for key, nested in value.items():
            key_text = str(key)
            if key_text in _EMBEDDED_SEED_KEYS:
                raise PackageDeliveryError(
                    cp.CUSTOMIZING_PACKAGE_SEED_FORBIDDEN,
                    '配置包 payload 不得内嵌主数据种子字段: %s.%s'
                    % (path, key_text))
            _reject_embedded_seed_payload(nested, '%s.%s' % (path, key_text))
    elif isinstance(value, (list, tuple)):
        for index, nested in enumerate(value):
            _reject_embedded_seed_payload(nested, '%s[%d]' % (path, index))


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
                conflict_record = {
                    'package_code': package_code,
                    'version': version,
                    'id': existing.get('id'),
                    'tenant_id': tenant_id,
                    'env': env,
                    'plan_hash': plan_hash,
                    'existing_plan_hash': existing.get('plan_hash'),
                    'status': 'replay_conflict',
                }
                self._audit(
                    'REPLAY_CONFLICT', conflict_record,
                    user_id=user_id, user_name=user_name)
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

    # ------------------------------------------------------------------
    # L23 E 23.16：where-used 目标键投影与升级影响分析（只读账本）
    # ------------------------------------------------------------------
    def _component_target_meta(self, plan: Mapping[str, Any], kind: str,
                               pending_items: Optional[Sequence[Any]] = None
                               ) -> Dict[str, Any]:
        entities = sorted({
            str(item.get('entity') or '')
            for item in (pending_items or ())
            if isinstance(item, Mapping) and item.get('entity')
        })
        package_code = str(plan.get('package_code') or '')
        return {
            'target_code': package_code,
            'target_key': ('%s:%s' % (package_code, kind)
                           if package_code else str(kind or '')),
            'component_key': str(kind or ''),
            'artifact_digest': str(plan.get('package_sha256') or ''),
            'entities': entities,
        }

    def where_used_package(self, *, package_code: Optional[Any] = None,
                           component_key: Optional[Any] = None,
                           tenant_id: Optional[Any] = None,
                           env: Optional[Any] = None,
                           include_reverted: bool = False) -> Dict[str, Any]:
        """按包/组件分组读取部署账本目标键（不复制执行结果）。"""
        rows = self.list_deployments(
            tenant_id=tenant_id, env=env, limit=1000)
        code_filter = str(package_code or '').strip()
        comp_filter = str(component_key or '').strip()
        items: List[Dict[str, Any]] = []
        group_map: Dict[Tuple[str, str], Dict[str, Any]] = {}
        for row in rows:
            if not include_reverted and str(row.get('status') or '') == 'reverted':
                continue
            row_code = str(row.get('package_code') or '').strip()
            for comp in row.get('components') or []:
                if not isinstance(comp, Mapping):
                    continue
                ckey = str(comp.get('component_key')
                           or comp.get('component') or '').strip()
                tcode = str(comp.get('target_code') or row_code).strip()
                if code_filter and code_filter not in (tcode, row_code):
                    continue
                if comp_filter and comp_filter != ckey:
                    continue
                tkey = str(comp.get('target_key') or (
                    '%s:%s' % (tcode, ckey) if tcode and ckey else '')).strip()
                entry = {
                    'deployment_id': row.get('id'),
                    'tenant_id': row.get('tenant_id'),
                    'env': row.get('env'),
                    'package_code': tcode or row_code,
                    'version': row.get('version'),
                    'package_sha256': row.get('package_sha256'),
                    'status': row.get('status'),
                    'component_key': ckey,
                    'target_code': tcode or row_code,
                    'target_key': tkey,
                    'artifact_digest': str(
                        comp.get('artifact_digest')
                        or row.get('package_sha256') or ''),
                    'entities': list(comp.get('entities') or []),
                    'result': comp.get('result'),
                    'rows': int(comp.get('rows') or 0),
                }
                items.append(entry)
                group = group_map.setdefault((entry['package_code'], ckey), {
                    'package_code': entry['package_code'],
                    'component_key': ckey,
                    'target_key': tkey,
                    'deployments': [],
                    'tenants': set(),
                    'envs': set(),
                })
                group['deployments'].append(entry)
                if entry['tenant_id'] is not None:
                    group['tenants'].add(int(entry['tenant_id']))
                if entry['env']:
                    group['envs'].add(str(entry['env']))
        groups: List[Dict[str, Any]] = []
        for key in sorted(group_map):
            group = group_map[key]
            group['tenants'] = sorted(group['tenants'])
            group['envs'] = sorted(group['envs'])
            groups.append(group)
        return {
            'available': True,
            'total': len(items),
            'groups': groups,
            'items': items,
        }

    def upgrade_impact(self, package_code: Any, *,
                       target_version: Optional[Any] = None,
                       tenant_id: Optional[Any] = None,
                       env: Optional[Any] = None) -> Dict[str, Any]:
        """升级影响分析：受影响租户/环境/部署及待升级版本清单。"""
        result = self.where_used_package(
            package_code=package_code, tenant_id=tenant_id, env=env)
        target = str(target_version or '').strip()
        deployments: Dict[Any, Dict[str, Any]] = {}
        for item in result['items']:
            dep_id = item.get('deployment_id')
            if dep_id in deployments:
                deployments[dep_id]['component_keys'].append(
                    item.get('component_key'))
                continue
            deployments[dep_id] = {
                'deployment_id': dep_id,
                'tenant_id': item.get('tenant_id'),
                'env': item.get('env'),
                'package_code': item.get('package_code'),
                'version': item.get('version'),
                'status': item.get('status'),
                'package_sha256': item.get('package_sha256'),
                'component_keys': [item.get('component_key')],
            }
        impact_list = list(deployments.values())
        needs_upgrade = [
            item for item in impact_list
            if target and str(item.get('version') or '') != target
        ]
        return {
            'available': True,
            'package_code': str(package_code or ''),
            'target_version': target or None,
            'total_deployments': len(impact_list),
            'deployments': impact_list,
            'needs_upgrade': needs_upgrade,
            'tenants': sorted({
                int(item['tenant_id']) for item in impact_list
                if item.get('tenant_id') is not None}),
            'envs': sorted({
                str(item['env']) for item in impact_list if item.get('env')}),
            'groups': result['groups'],
        }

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

    def _prepare_manifest(self, manifest: Mapping[str, Any], *,
                          platform_version: Any = None) -> Dict[str, Any]:
        if not isinstance(manifest, Mapping):
            raise PackageDeliveryError(
                PACKAGE_MANIFEST_INVALID, 'manifest 必须为对象')
        _reject_embedded_seed_payload(manifest)
        if 'package_type' in manifest:
            try:
                normalized = extension.validate_extension_manifest(
                    manifest, platform_version=platform_version)
                parts = extension.decompose_extension_package(
                    normalized, platform_version=platform_version)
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
                'identity': extension.manifest_identity(normalized),
                'component_kinds': sorted(
                    str(comp['kind'])
                    for comp in (normalized.get('components') or ())),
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
            'identity': None,
            'component_kinds': [],
        }

    # ------------------------------------------------------------------
    # AI-L6r 扩展包安装态（extension_package_installations）
    # ------------------------------------------------------------------

    @staticmethod
    def _decode_installation(row: Mapping[str, Any]) -> Dict[str, Any]:
        record = dict(row)
        raw = record.get('managed_json')
        if isinstance(raw, dict):
            managed: Any = dict(raw)
        elif raw in (None, ''):
            managed = {}
        else:
            try:
                managed = json.loads(raw)
            except (TypeError, ValueError):
                managed = {}
        if not isinstance(managed, dict):
            managed = {}
        record['managed'] = managed
        return record

    def _find_installation(
            self, tenant_id: Any,
            identity: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
        rows = self.ds.query(
            'SELECT * FROM {0} WHERE tenant_id = ? AND publisher = ? '
            'AND namespace = ? AND package_code = ? '
            'ORDER BY id DESC LIMIT 1'.format(INSTALLATION_TABLE),
            (int(tenant_id or 0), str(identity['publisher']),
             str(identity['namespace']), str(identity['package_code'])))
        return self._decode_installation(rows[0]) if rows else None

    def get_installation(self, installation_id: Any
                         ) -> Optional[Dict[str, Any]]:
        rows = self.ds.query(
            'SELECT * FROM {0} WHERE id = ?'.format(INSTALLATION_TABLE),
            (installation_id,))
        return self._decode_installation(rows[0]) if rows else None

    def list_installations(
            self, *, tenant_id: Optional[int] = None,
            status: Optional[str] = None,
            package_code: Optional[str] = None,
            limit: int = 100) -> List[Dict[str, Any]]:
        clauses: List[str] = []
        params: List[Any] = []
        if tenant_id is not None:
            clauses.append('tenant_id = ?')
            params.append(int(tenant_id))
        if status not in (None, ''):
            clauses.append('status = ?')
            params.append(str(status))
        if package_code not in (None, ''):
            clauses.append('package_code = ?')
            params.append(str(package_code))
        sql = 'SELECT * FROM {0}'.format(INSTALLATION_TABLE)
        if clauses:
            sql += ' WHERE ' + ' AND '.join(clauses)
        sql += ' ORDER BY id DESC LIMIT ?'
        params.append(max(1, int(limit)))
        return [self._decode_installation(row)
                for row in self.ds.query(sql, tuple(params))]

    def _sync_installation(
            self, tenant_id: Any, identity: Mapping[str, Any], *,
            version: str, status: str, managed: Mapping[str, Any],
            source_deployment_id: Any) -> Dict[str, Any]:
        """写入/更新安装态（与账本 source_deployment_id 关联，保留 installed_at）。"""
        if status not in extension.INSTALLATION_STATUSES:
            raise PackageDeliveryError(
                PACKAGE_INSTALLATION_STATUS_INVALID,
                '安装态 status 非法: %r（合法: %s）'
                % (status, '/'.join(extension.INSTALLATION_STATUSES)))
        existing = self._find_installation(tenant_id, identity)
        now = _now()
        managed_json = json.dumps(
            dict(managed), ensure_ascii=False, sort_keys=True)
        with self.ds.transaction():
            if existing is None:
                self.ds.execute(
                    'INSERT INTO {0} (tenant_id, publisher, namespace, '
                    'package_code, installed_version, package_type, status, '
                    'managed_json, source_deployment_id, installed_at, '
                    'updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)'
                    .format(INSTALLATION_TABLE),
                    (
                        int(tenant_id or 0),
                        str(identity['publisher']),
                        str(identity['namespace']),
                        str(identity['package_code']),
                        str(version),
                        str(identity['package_type']),
                        str(status),
                        managed_json,
                        source_deployment_id,
                        now,
                        now,
                    ))
            else:
                self.ds.execute(
                    'UPDATE {0} SET installed_version = ?, package_type = ?, '
                    'status = ?, managed_json = ?, source_deployment_id = ?, '
                    'updated_at = ? WHERE id = ?'.format(INSTALLATION_TABLE),
                    (
                        str(version),
                        str(identity['package_type']),
                        str(status),
                        managed_json,
                        source_deployment_id,
                        now,
                        existing['id'],
                    ))
        created = self._find_installation(tenant_id, identity)
        if created is None:
            raise PackageDeliveryError(
                PACKAGE_INSTALLATION_NOT_FOUND, '安装态写入后未能读回')
        return created

    @staticmethod
    def _seed_track_result(
            seed_refs: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]]:
        """扩展包种子引用只产出独立 L4 轨结果（不写种子/主数据行）。"""
        result: List[Dict[str, Any]] = []
        for ref in seed_refs:
            result.append({
                'seed_code': str(ref.get('seed_code') or ''),
                'version': str(ref.get('version') or ''),
                'hash': str(ref.get('hash') or ''),
                'scope': copy.deepcopy(ref.get('scope')),
                'track': 'independent_l4_seed',
                'handled_by': 'master_data_seed_service',
                'approval_env': release_gate.APPROVAL_ENV_VARS['seed-apply'],
                'status': 'pending_seed_track',
                'touches_master_data_rows': False,
            })
        return result

    @staticmethod
    def _baseline_keys(
            base_rows: Optional[Mapping[str, Any]]
            ) -> set:
        """把基线行映射转成 (kind, entity, key) 集合（用于识别被移除的基线行）。"""
        if not isinstance(base_rows, Mapping):
            return set()
        keys = set()
        for kind, entities in base_rows.items():
            try:
                spec = cp.component_spec(str(kind))
            except Exception:  # noqa: BLE001
                continue
            if not isinstance(entities, Mapping):
                continue
            for entity, rows in entities.items():
                entity_meta = (spec.get('entities') or {}).get(entity)
                if entity_meta is None or not isinstance(rows, (list, tuple)):
                    continue
                for row in rows:
                    if not isinstance(row, Mapping):
                        continue
                    try:
                        row_pk, _ = cp.plan_row_key(entity_meta, row)
                    except Exception:  # noqa: BLE001
                        continue
                    keys.add((str(kind), str(entity), tuple(row_pk)))
        return keys

    @staticmethod
    def _prefer_effective_rows(
            rows: Sequence[Mapping[str, Any]], key_fn,
            package_code: Optional[str] = None) -> List[Dict[str, Any]]:
        """按逻辑键去重：plan 只取扩展示基线（同包优先/最新），导出取最高层级行。"""
        chosen: Dict[Any, Mapping[str, Any]] = {}
        chosen_rank: Dict[Any, Tuple[int, ...]] = {}
        pkg = str(package_code or '')
        for row in rows:
            key = key_fn(row)
            layer = row_layer_rank(row)
            row_id = int(row.get('id') or 0)
            if package_code is not None:
                cur = 1 if (
                    str(row.get('origin') or '') == ORIGIN_EXTENSION
                    and str(row.get('source_package_code') or '') == pkg
                    and pkg) else 0
                rank: Tuple[int, ...] = (cur, row_id)
            else:
                rank = (layer, row_id)
            prev = chosen_rank.get(key)
            if prev is not None and rank < prev:
                continue
            chosen_rank[key] = rank
            chosen[key] = row
        return [dict(row) for row in chosen.values()]

    def _load_attribute_definitions(
            self, tenant_id: int, *, baseline_only: bool,
            package_code: Optional[str] = None) -> List[Dict[str, Any]]:
        if baseline_only:
            rows = self.ds.query(
                "SELECT * FROM attribute_definitions "
                "WHERE tenant_id = ? AND status = 'active' AND origin = ?",
                (tenant_id, ORIGIN_EXTENSION)) or []
            result = self._prefer_effective_rows(
                rows, lambda row: str(row.get('code') or ''),
                package_code=package_code or '')
        else:
            rows = self.ds.query(
                "SELECT * FROM attribute_definitions "
                "WHERE tenant_id = ? AND status = 'active'",
                (tenant_id,)) or []
            result = self._prefer_effective_rows(
                rows, lambda row: str(row.get('code') or ''))
        return sorted(result, key=lambda row: str(row.get('code') or ''))

    def _load_attribute_scopes(
            self, tenant_id: int, *, baseline_only: bool,
            package_code: Optional[str] = None) -> List[Dict[str, Any]]:
        defs = self._load_attribute_definitions(tenant_id, baseline_only=False)
        def_by_id = {row.get('id'): row for row in defs}
        platform_defs = self.ds.query(
            "SELECT id, code, origin FROM attribute_definitions "
            "WHERE tenant_id = 0 AND status = 'active'") or []
        for row in platform_defs:
            def_by_id.setdefault(row.get('id'), dict(row))

        def _code_of(row):
            ref_def = def_by_id.get(row.get('attribute_id')) or {}
            return str(ref_def.get('code') or row.get('attribute_code') or '')

        if baseline_only:
            rows = self.ds.query(
                "SELECT * FROM attribute_scopes "
                "WHERE tenant_id = ? AND status = 'active' AND origin = ?",
                (tenant_id, ORIGIN_EXTENSION)) or []
            result = self._prefer_effective_rows(
                rows,
                lambda row: (_code_of(row) or row.get('attribute_id'),
                             row.get('scope_type'), row.get('scope_ref')),
                package_code=package_code or '')
            filled: List[Dict[str, Any]] = []
            for row in result:
                item = dict(row)
                code = _code_of(item)
                if code:
                    item['attribute_code'] = code
                filled.append(item)
            return sorted(filled, key=lambda row: (
                int(row.get('attribute_id') or 0),
                str(row.get('scope_type') or ''),
                str(row.get('scope_ref') or '')))
        effective_def_by_code = {
            str(row.get('code') or ''): row.get('id') for row in defs}
        for row in platform_defs:
            effective_def_by_code.setdefault(
                str(row.get('code') or ''), row.get('id'))
        rows = self.ds.query(
            "SELECT * FROM attribute_scopes "
            "WHERE tenant_id = ? AND status = 'active'",
            (tenant_id,)) or []
        deduped = self._prefer_effective_rows(
            rows,
            lambda row: (
                _code_of(row) or row.get('attribute_id'),
                row.get('scope_type'), row.get('scope_ref')),
        )
        result: List[Dict[str, Any]] = []
        for row in deduped:
            item = dict(row)
            ref_def = def_by_id.get(item.get('attribute_id')) or {}
            code = str(ref_def.get('code') or item.get('attribute_code') or '')
            if code:
                item['attribute_code'] = code
            if code and effective_def_by_code.get(code) is not None:
                item['attribute_id'] = effective_def_by_code[code]
            scope_layer = row_layer_rank(row)
            def_layer = row_layer_rank(ref_def) if ref_def else 0
            item['_sort_key'] = (
                max(scope_layer, def_layer),
                int(item.get('attribute_id') or 0),
                str(item.get('scope_type') or ''),
                str(item.get('scope_ref') or ''))
            result.append(item)
        result.sort(key=lambda row: row['_sort_key'])
        for row in result:
            row.pop('_sort_key', None)
        return result

    def _load_item_group_attributes(
            self, tenant_id: int, *, baseline_only: bool,
            package_code: Optional[str] = None) -> List[Dict[str, Any]]:
        group_rows = self.ds.query(
            'SELECT id, code FROM item_groups WHERE tenant_id = ?',
            (tenant_id,)) or []
        group_code_by_id = {
            row.get('id'): str(row.get('code') or '') for row in group_rows}
        if baseline_only:
            rows = self.ds.query(
                "SELECT * FROM item_group_attributes "
                "WHERE tenant_id = ? AND origin = ?",
                (tenant_id, ORIGIN_EXTENSION)) or []
            result = self._prefer_effective_rows(
                rows,
                lambda row: (row.get('item_group_id'),
                             str(row.get('attribute_code') or '')),
                package_code=package_code or '')
        else:
            rows = self.ds.query(
                "SELECT * FROM item_group_attributes WHERE tenant_id = ?",
                (tenant_id,)) or []
            result = self._prefer_effective_rows(
                rows,
                lambda row: (row.get('item_group_id'),
                             str(row.get('attribute_code') or '')))
        filled: List[Dict[str, Any]] = []
        for row in result:
            item = dict(row)
            code = str(
                item.get('item_group_code')
                or group_code_by_id.get(item.get('item_group_id')) or '')
            if code:
                item['item_group_code'] = code
            filled.append(item)
        return sorted(filled, key=lambda row: (
            int(row.get('item_group_id') or 0),
            str(row.get('attribute_code') or '')))

    def _load_existing_rows(self, tenant_id: Any, kind: str,
                            entity: str, *,
                            baseline_only: bool = False,
                            package_code: Optional[str] = None
                            ) -> List[Dict[str, Any]]:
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
        if entity == 'doc_flow_lookup':
            try:
                rows = self.ds.query(
                    'SELECT * FROM doc_flow_lookup WHERE tenant_id = ? '
                    'ORDER BY lookup_code, source_value',
                    (int(tenant_id),))
            except Exception as exc:  # noqa: BLE001 - 旧库未迁移该表时按无行处理
                logger.debug('[package-delivery] doc_flow_lookup 读取跳过: %s', exc)
                return []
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
        if entity == 'attribute_definition':
            return self._load_attribute_definitions(
                int(tenant_id), baseline_only=baseline_only,
                package_code=package_code)
        if entity == 'attribute_scope':
            return self._load_attribute_scopes(
                int(tenant_id), baseline_only=baseline_only,
                package_code=package_code)
        if entity == 'item_group_attributes':
            return self._load_item_group_attributes(
                int(tenant_id), baseline_only=baseline_only,
                package_code=package_code)
        if entity == 'decision_table':
            rows = self.ds.query(
                "SELECT * FROM decision_tables "
                "WHERE tenant_id = ? AND status = 'active' ORDER BY code",
                (int(tenant_id),))
            return [dict(row) for row in rows]
        if entity == 'decision_table_entry':
            rows = self.ds.query(
                'SELECT e.* FROM decision_table_entries e '
                'JOIN decision_tables t ON t.id = e.table_id '
                "WHERE t.tenant_id = ? AND t.status = 'active' "
                'ORDER BY e.table_id, e.seq',
                (int(tenant_id),))
            result = []
            for row in rows:
                item = dict(row)
                item['is_enabled'] = bool(item.pop('enabled', True))
                result.append(item)
            return result
        if entity == 'decision_definition':
            rows = self.ds.query(
                "SELECT * FROM decision_definitions "
                "WHERE tenant_id = ? AND status = 'active' ORDER BY key",
                (int(tenant_id),))
            return [dict(row) for row in rows]
        if entity == 'decision_variant':
            rows = self.ds.query(
                "SELECT * FROM decision_variants "
                "WHERE tenant_id = ? AND status = 'active' ORDER BY code",
                (int(tenant_id),))
            return [dict(row) for row in rows]
        if entity == 'rule_custom_field':
            from meta.core.tenant_context import tenant_scope
            from meta.services.rule_custom_field_service import (
                RuleCustomFieldService)
            with tenant_scope(int(tenant_id)):
                rows = RuleCustomFieldService(self.ds).list_fields(
                    include_inactive=False, include_draft=False)
            result = []
            for row in rows:
                item = dict(row)
                item['is_nullable'] = bool(item.get('nullable'))
                result.append(item)
            return result
        return []

    def _collect_existing_rows(self, tenant_id: Any,
                               baseline: Mapping[str, Any]
                               ) -> Dict[str, Dict[str, List[Dict[str, Any]]]]:
        rows: Dict[str, Dict[str, List[Dict[str, Any]]]] = {}
        package_code = str(baseline.get('package_code') or '')
        for component in baseline.get('components') or ():
            kind = component['kind']
            entities = cp.component_spec(kind)['entities']
            for entity in entities:
                if kind == 'attribute_dictionary':
                    loaded = self._load_existing_rows(
                        tenant_id, kind, entity, baseline_only=True,
                        package_code=package_code)
                else:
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

    def _validate_doc_conversion_lookup_refs(
            self, baseline: Mapping[str, Any], tenant_key: int) -> None:
        """S3-05：规则引用 lookup_code 必须在合并后码表集合中存在（零写入校验）。"""
        doc_components = [
            component for component in baseline.get('components') or ()
            if component.get('kind') == 'doc_conversion'
        ]
        if not doc_components:
            return
        incoming_codes: set = set()
        rule_rows: List[Mapping[str, Any]] = []
        for component in doc_components:
            payload = component.get('payload') or {}
            for row in payload.get('doc_flow_lookup') or ():
                code = str(row.get('lookup_code') or '').strip()
                if code:
                    incoming_codes.add(code)
            rule_rows.extend(payload.get('doc_flow_rule') or ())
        if not rule_rows:
            return
        existing_codes: set = set()
        try:
            from meta.core.doc_flow_lookup_store import list_lookup_codes
            existing_codes = set(list_lookup_codes(self.ds, int(tenant_key)))
        except Exception as exc:  # noqa: BLE001 - 旧库未迁移该表
            logger.debug('[package-delivery] doc_flow_lookup 编码读取跳过: %s', exc)
        known_codes = existing_codes | incoming_codes
        for row in rule_rows:
            ref = row.get('lookup_ref') or {}
            if isinstance(ref, str):
                text = ref.strip()
                try:
                    ref = json.loads(text) if text else {}
                except ValueError:
                    ref = {}
            if not isinstance(ref, Mapping):
                continue
            for target_field, code in ref.items():
                code_text = str(code or '').strip()
                if not code_text:
                    continue
                if code_text not in known_codes:
                    raise PackageDeliveryError(
                        PACKAGE_COMPONENT_VALIDATION_FAILED,
                        'doc_conversion 规则 %s 的 lookup_ref[%s] 引用码表 %r '
                        '不在合并后码表中（包内未携带且当前租户/平台无该码表）'
                        % (row.get('rule_id') or '', target_field, code_text))

    def _validate_doc_conversion_hooks(self, baseline: Mapping[str, Any]) -> None:
        """S5-03：规则 hook 引用必须命中对应 kind 注册项；包仅携带 ID、不携带代码。"""
        from meta.core.doc_flow_runtime_hooks import (
            DocFlowHookError, FIELD_STAGE, STAGE_KIND,
            assert_no_script_payload, ensure_builtin_hooks,
            is_registered_hook,
        )
        ensure_builtin_hooks()
        for component in baseline.get('components') or ():
            if component.get('kind') != 'doc_conversion':
                continue
            payload = component.get('payload') or {}
            for row in payload.get('doc_flow_rule') or ():
                rule_id = str(row.get('rule_id') or '')
                try:
                    assert_no_script_payload(row)
                except DocFlowHookError as exc:
                    raise PackageDeliveryError(
                        PACKAGE_COMPONENT_VALIDATION_FAILED,
                        'doc_conversion 规则 %s 禁止携带可执行代码载荷: %s'
                        % (rule_id, exc.message)) from exc
                for field, stage in FIELD_STAGE.items():
                    hook_id = str(row.get(field) or '').strip()
                    if hook_id and not is_registered_hook(
                            hook_id, stage=stage):
                        raise PackageDeliveryError(
                            PACKAGE_COMPONENT_VALIDATION_FAILED,
                            'doc_conversion 规则 %s 的 %s=%r 未在注册表以 '
                            'kind=%s 注册（包仅携带 hook ID，不携带代码）'
                            % (rule_id, field, hook_id, STAGE_KIND[stage]))

    def plan_import(self, manifest: Mapping[str, Any], *, tenant_id: Any,
                    env: str = 'default',
                    existing_rows: Optional[Mapping[str, Any]] = None,
                    base_rows: Optional[Mapping[str, Any]] = None,
                    previous_version: Optional[str] = None,
                    revert_requests: Sequence[Any] = (),
                    approved_reverts: Sequence[Any] = (),
                    code_release_id: Optional[str] = None,
                    lifecycle_state: str = 'published',
                    platform_version: Any = None) -> Dict[str, Any]:
        """零写入导入计划（不写库、不写账本）；返回 plan + 账本预览字段。"""
        prepared = self._prepare_manifest(
            manifest, platform_version=platform_version)
        baseline = prepared['baseline_manifest']
        tenant_key = int(tenant_id or 0)
        self._validate_doc_conversion_lookup_refs(baseline, tenant_key)
        self._validate_doc_conversion_hooks(baseline)
        warnings: List[str] = []
        push_whitelist: List[str] = []
        removed_components: List[str] = []
        removed_baseline_rows: List[List[Any]] = []
        installation: Optional[Dict[str, Any]] = None
        if prepared['is_extension']:
            try:
                warnings = extension.validate_install_lifecycle(lifecycle_state)
            except extension.ExtensionPackageError as exc:
                raise PackageDeliveryError(exc.code, exc.message) from exc
            if str(previous_version or '').strip():
                try:
                    extension.validate_version_bump(
                        prepared['identity']['package_code'],
                        str(previous_version),
                        str(prepared['manifest']['version']))
                except extension.ExtensionPackageError as exc:
                    raise PackageDeliveryError(exc.code, exc.message) from exc
            installation = self._find_installation(
                tenant_key, prepared['identity'])
            push_whitelist = list(
                extension.push_whitelist_components(prepared['manifest']))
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
                    platform_version=platform_version,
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
        if prepared['is_extension']:
            mode = str(plan.get('mode') or '')
            if delivery == 'push':
                if not str(previous_version or '').strip():
                    raise PackageDeliveryError(
                        PACKAGE_PUSH_NOT_ALLOWED,
                        'push 仅允许基于已安装版本的补丁子集升级（需 previous_version）')
                if prepared['code_extension']:
                    raise PackageDeliveryError(
                        PACKAGE_PUSH_NOT_ALLOWED,
                        'push 不允许携带 code_extension（仅纯配置补丁）')
                changed = sorted({
                    str(item['component']) for item in planned_items
                    if item.get('predicted_disposition') in (
                        'insert', 'update', 'revert')})
                outside = sorted(set(changed) - set(push_whitelist))
                if outside:
                    raise PackageDeliveryError(
                        PACKAGE_PUSH_NOT_ALLOWED,
                        'push 白名单外组件存在变更: %s（白名单: %s）'
                        % (','.join(outside),
                           ','.join(push_whitelist) or '空'))
            if installation is not None and \
                    installation.get('status') != 'uninstalled':
                if str(previous_version or '').strip() and \
                        installation.get('installed_version') and \
                        str(installation.get('installed_version')) != \
                        str(previous_version):
                    raise PackageDeliveryError(
                        PACKAGE_INSTALLATION_CONFLICT,
                        'previous_version=%s 与安装态已安装版本 %s 不一致'
                        % (previous_version,
                           installation.get('installed_version')))
                prev_kinds = set(
                    installation.get('managed', {}).get(
                        'component_kinds') or ())
                if prev_kinds:
                    removed_components = sorted(
                        prev_kinds - set(prepared['component_kinds']))
            base_keys = self._baseline_keys(effective_base)
            if base_keys:
                for item in planned_items:
                    if str(item.get('predicted_disposition')) != 'preserve':
                        continue
                    marker = (
                        str(item['component']), str(item['entity']),
                        tuple(str(x) for x in (item.get('key') or ())))
                    if marker in base_keys:
                        removed_baseline_rows.append(
                            [marker[0], marker[1], list(marker[2])])
                removed_baseline_rows.sort()
            if removed_components or removed_baseline_rows:
                if mode != 'upgrade':
                    raise PackageDeliveryError(
                        extension.EXTENSION_MIGRATION_PLAN_REQUIRED,
                        '升级移除组件/基线行需显式 migration_plan（upgrade 模式）: '
                        'components=%s rows=%d'
                        % (','.join(removed_components) or '-',
                           len(removed_baseline_rows)))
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
            'mode': str(plan.get('mode') or ''),
            'seed_refs': seed_refs,
            'seed_track': ('independent_l4_seed' if seed_refs else None),
            'seed_track_result': (
                self._seed_track_result(seed_refs)
                if prepared['is_extension'] else []),
            'touches_master_data_rows': False,
            'disposition_counts': counts,
            'lifecycle_state': str(lifecycle_state or 'published'),
            'warnings': warnings,
            'push_whitelist': push_whitelist,
            'requires_code_release': bool(prepared['code_extension']),
            'code_release_bound': bool(str(code_release_id or '').strip()),
            'installed_version': (
                str(installation.get('installed_version') or '')
                if installation is not None else ''),
            'removed_components': removed_components,
            'removed_baseline_rows': removed_baseline_rows,
            'requires_migration_approval': bool(
                removed_components or removed_baseline_rows),
            'config_plan': config_plan,
            'manifest': prepared['manifest'],
            'baseline_manifest': baseline,
        }

    # ------------------------------------------------------------------
    # 包导入 apply
    # ------------------------------------------------------------------

    def _registry_flag_enabled(self) -> bool:
        try:
            from meta.services.release_flag_service import ReleaseFlagService
            decision = ReleaseFlagService(self.ds).resolve_for_decision(
                'ENABLE_PACKAGE_REGISTRY', env=os.environ)
            return bool(decision.get('value'))
        except Exception:  # noqa: BLE001 - fail-closed：无法判定按关闭
            return False

    def _validate_registry_artifact(
            self, prepared: Mapping[str, Any], plan: Mapping[str, Any],
            artifact_ref: Optional[Any]) -> Optional[Dict[str, Any]]:
        """[PR-1.4 / TG-1.3] registry 开启时强制校验安装制品引用。"""
        from meta.core import package_registry_contract as rc
        from meta.services.package_registry_service import PackageRegistryService
        if artifact_ref in (None, ''):
            raise PackageDeliveryError(
                rc.REGISTRY_SIGNATURE_INVALID,
                'ENABLE_PACKAGE_REGISTRY 开启时安装/升级必须提供 artifact_ref')
        try:
            artifact = PackageRegistryService(self.ds).get_artifact(artifact_ref)
        except Exception as exc:  # noqa: BLE001 - 制品不可读按验签失败 fail-closed
            raise PackageDeliveryError(
                rc.REGISTRY_SIGNATURE_INVALID,
                'artifact_ref 不可读取: %s' % (getattr(exc, 'message', None) or exc)
            ) from exc
        manifest = prepared.get('manifest') or {}
        if str(artifact.get('package_version') or '') != str(
                plan.get('version') or ''):
            raise PackageDeliveryError(
                rc.REGISTRY_VERSION_IMMUTABLE,
                '制品版本与计划版本不一致: registry=%s plan=%s'
                % (artifact.get('package_version'), plan.get('version')))
        mismatch = []
        if str(artifact.get('package_code') or '') != str(
                plan.get('package_code') or ''):
            mismatch.append('package_code')
        if str(artifact.get('package_sha256') or '') != str(
                plan.get('package_sha256') or ''):
            mismatch.append('package_sha256')
        for field in ('publisher', 'namespace'):
            expected = manifest.get(field)
            if expected and str(artifact.get(field) or '') != str(expected):
                mismatch.append(field)
        if mismatch:
            raise PackageDeliveryError(
                rc.REGISTRY_SIGNATURE_INVALID,
                'registry 制品与安装包不一致: %s' % ','.join(mismatch))
        if str(artifact.get('status') or '') not in ('verified', 'published'):
            raise PackageDeliveryError(
                rc.REGISTRY_SIGNATURE_INVALID,
                'registry 制品未验证或不可用: %s' % artifact.get('status'))
        return artifact

    def _resolve_manifest_dependencies(
            self, manifest: Mapping[str, Any],
            platform_version: Any = None) -> Dict[str, Any]:
        """[PR-1.4 / TG-1.3] registry 开启时解析依赖图并在安装态冻结。"""
        from meta.core import package_registry_contract as rc
        from meta.services.package_registry_service import PackageRegistryService
        deps = list(manifest.get('dependencies') or [])
        if not deps:
            return {'resolved_dependencies': [], 'optional_skipped': []}
        registry = PackageRegistryService(self.ds)
        manifest_ns = str(manifest.get('namespace') or '').strip()
        manifest_pub = str(manifest.get('publisher') or '').strip()
        resolved_entries: List[Dict[str, Any]] = []
        optional_skipped: List[Dict[str, Any]] = []
        for dep in deps:
            pkg = str(dep.get('package') or dep.get('package_code') or '').strip()
            if not pkg:
                continue
            ns = str(dep.get('namespace') or manifest_ns).strip()
            pub = str(dep.get('publisher') or manifest_pub).strip() or None
            code = pkg
            constraint = str(dep.get('version_range') or '*').strip() or '*'
            try:
                result = registry.resolve_dependencies(
                    ns, code, constraint, publisher=pub,
                    platform_version=platform_version)
            except Exception as exc:  # noqa: BLE001 - 未解析依赖 fail-closed
                if bool(dep.get('optional')):
                    optional_skipped.append({
                        'package': pkg, 'version_range': constraint,
                        'code': str(getattr(exc, 'code', None)
                                    or rc.REGISTRY_DEPENDENCY_UNRESOLVED),
                    })
                    continue
                code_text = str(getattr(exc, 'code', None)
                                or rc.REGISTRY_DEPENDENCY_UNRESOLVED)
                message = str(getattr(exc, 'message', None) or exc)
                raise PackageDeliveryError(code_text, message) from exc
            resolved_entries.append({
                'package': pkg,
                'version_range': constraint,
                'optional': bool(dep.get('optional')),
                'resolved': [{
                    'publisher': item.get('publisher'),
                    'namespace': item.get('namespace'),
                    'package_code': item.get('package_code'),
                    'package_version': item.get('package_version'),
                    'package_sha256': item.get('package_sha256'),
                } for item in result.get('resolved') or ()],
                'install_order': list(result.get('install_order') or ()),
            })
        return {'resolved_dependencies': resolved_entries,
                'optional_skipped': optional_skipped}

    def apply_import(self, manifest: Mapping[str, Any], *, tenant_id: Any,
                     env: str = 'default', operator: str = '',
                     user_id: Any = None, user_name: str = None,
                     existing_rows: Optional[Mapping[str, Any]] = None,
                     base_rows: Optional[Mapping[str, Any]] = None,
                     previous_version: Optional[str] = None,
                     revert_requests: Sequence[Any] = (),
                     approved_reverts: Sequence[Any] = (),
                     approval_env: Optional[Mapping[str, str]] = None,
                     approval_ref: Optional[Any] = None,
                     change_code: Optional[str] = None,
                     code_release_id: Optional[str] = None,
                     lifecycle_state: str = 'published',
                     platform_version: Any = None,
                     artifact_ref: Optional[Any] = None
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
            code_release_id=code_release_id,
            lifecycle_state=lifecycle_state,
            platform_version=platform_version,
        )
        prepared = self._prepare_manifest(
            manifest, platform_version=platform_version)
        registry_artifact: Optional[Dict[str, Any]] = None
        dependency_resolution: Dict[str, Any] = {
            'resolved_dependencies': [], 'optional_skipped': []}
        if self._registry_flag_enabled():
            registry_artifact = self._validate_registry_artifact(
                prepared, plan, artifact_ref)
            dependency_resolution = self._resolve_manifest_dependencies(
                prepared['manifest'], platform_version=platform_version)
        approval_dict = (
            dict(approval_env) if approval_env is not None else None)
        bound_release = str(code_release_id or '').strip()
        if prepared['code_extension']:
            if not bound_release:
                raise PackageDeliveryError(
                    PACKAGE_CODE_EXTENSION_STAGE_PENDING,
                    '含 code_extension 的扩展包需先经环境发布完成代码阶段并绑定 '
                    'code_release_id；本服务不安装代码产物')
            if len(bound_release) > 128:
                raise PackageDeliveryError(
                    PACKAGE_MANIFEST_INVALID,
                    'code_release_id 长度不能超过 128: %r' % (bound_release,))
        action = plan['action']
        env_var = plan['approval_env']
        from meta.services.governance_authorization import (
            merge_approval_env, resolve_execution_approval)
        try:
            resolved = resolve_execution_approval(
                action, plan_hash=plan.get('plan_hash'),
                approval_ref=approval_ref, change_code=change_code,
                env=approval_dict, data_source=self.ds,
                tenant_id=tenant_id, target_env=env,
                actor=user_id or operator or None)
            approval_dict = merge_approval_env(approval_dict, resolved)
            approval_label = str(resolved.get('approval_label') or env_var)
            release_gate.require_approval(action, env_var, env=approval_dict)
        except release_gate.ReleaseGateError as exc:
            raise PackageDeliveryError(
                PACKAGE_APPROVAL_REQUIRED, str(exc)) from exc
        if plan.get('requires_migration_approval'):
            try:
                release_gate.require_approval(
                    'migrate',
                    release_gate.APPROVAL_ENV_VARS['migrate'],
                    env=approval_dict)
            except release_gate.ReleaseGateError as exc:
                raise PackageDeliveryError(
                    PACKAGE_MIGRATION_APPROVAL_REQUIRED, str(exc)) from exc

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
                installation = None
                if prepared['is_extension']:
                    installation = self._find_installation(
                        tenant_key, prepared['identity'])
                return {
                    'plan': plan,
                    'ledger': existing_ledger,
                    'installation': installation,
                    'applied': False,
                    'write_count': 0,
                    'idempotent': True,
                    'seed_refs': plan['seed_refs'],
                    'seed_track': plan['seed_track'],
                    'seed_track_result': plan['seed_track_result'],
                    'warnings': plan['warnings'],
                }
            if existing_ledger.get('plan_hash') != plan['plan_hash']:
                conflict_record = dict(existing_ledger)
                conflict_record['status'] = 'replay_conflict'
                conflict_record['plan_hash'] = plan['plan_hash']
                conflict_record['existing_plan_hash'] = (
                    existing_ledger.get('plan_hash'))
                self._audit(
                    'REPLAY_CONFLICT', conflict_record,
                    user_id=user_id, user_name=user_name)
                raise PackageDeliveryError(
                    PACKAGE_LEDGER_REPLAY_CONFLICT,
                    '同一发布键已存在不同 plan_hash 的账本记录: %s@%s'
                    % (plan['package_code'], plan['version']))

        baseline = plan['baseline_manifest']
        incoming: Dict[Tuple[str, str, Tuple[str, ...]], Mapping[str, Any]] = {}
        for component in baseline.get('components') or ():
            kind = component['kind']
            for entity, entity_meta in cp.component_spec(kind)['entities'].items():
                for row in component['payload'].get(entity) or ():
                    row_pk, _ = cp.plan_row_key(entity_meta, row)
                    incoming[(kind, entity, row_pk)] = row

        results: List[Dict[str, Any]] = []
        total_written = 0
        rule_model_context = None
        if any(component['kind'] == 'rule_model'
               for component in baseline.get('components') or ()):
            rule_model_context = self._build_rule_model_context(baseline)
        for component in baseline.get('components') or ():
            kind = component['kind']
            pending_items = todo_by_component.get(kind) or []
            if not pending_items:
                results.append(dict(
                    {'component': kind, 'result': 'skipped', 'rows': 0},
                    **self._component_target_meta(plan, kind, pending_items)))
                continue
            if kind == 'rule_model':
                pending_items = self._expand_rule_model_items(
                    pending_items, incoming, rule_model_context)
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
                        if kind == 'rule_model':
                            row_context = rule_model_context
                        elif kind == 'attribute_dictionary':
                            # [CD-6] 扩展包基线物化 provenance（目标租户行带包编码/版本）
                            row_context = {
                                'package_code': plan['package_code'],
                                'package_version': plan['version'],
                            }
                        elif kind == 'doc_conversion':
                            row_context = {
                                'package_code': plan['package_code'],
                                'package_version': plan['version'],
                                'package_ref': '%s@%s' % (
                                    plan['package_code'], plan['version']),
                            }
                        else:
                            row_context = None
                        applied_rows += self._apply_component_row(
                            kind, item['entity'], row, tenant_key,
                            user_id=user_id, user_name=user_name,
                            context=row_context)
                results.append(dict(
                    {'component': kind, 'result': 'applied',
                     'rows': applied_rows},
                    **self._component_target_meta(plan, kind, pending_items)))
                total_written += applied_rows
            except Exception as exc:  # noqa: BLE001 - 组件级失败汇总入账本
                logger.exception(
                    '[package-delivery] 组件 apply 失败: %s', kind)
                code = getattr(exc, 'code', None) or PACKAGE_COMPONENT_APPLY_FAILED
                message = getattr(exc, 'message', None) or str(exc)
                results.append(dict(
                    {'component': kind, 'result': 'failed', 'rows': 0,
                     'code': code, 'message': message},
                    **self._component_target_meta(plan, kind, pending_items)))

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
                'approval': approval_label,
                'operator': worker_name(operator, user_name),
                'code_release_id': (
                    bound_release if prepared['code_extension'] else ''),
                'components': results,
            }, user_id=user_id, user_name=user_name)['record']

        installation: Optional[Dict[str, Any]] = None
        if prepared['is_extension'] and status == 'applied':
            managed = {
                'mode': str(plan.get('mode') or ''),
                'delivery': plan['delivery'],
                'managed_properties': copy.deepcopy(
                    prepared['manifest'].get('managed_properties') or []),
                'component_kinds': list(prepared['component_kinds']),
                'artifacts': copy.deepcopy(
                    prepared['manifest'].get('artifacts') or []),
                # [PR-1.4] 安装态冻结依赖声明与解析结果（registry 开启时）
                'dependencies': copy.deepcopy(
                    prepared['manifest'].get('dependencies') or []),
                'resolved_dependencies': copy.deepcopy(
                    dependency_resolution.get('resolved_dependencies') or []),
                'optional_dependencies_skipped': copy.deepcopy(
                    dependency_resolution.get('optional_skipped') or []),
                'registry_artifact_id': (
                    registry_artifact.get('id')
                    if registry_artifact is not None else None),
                'code_release_id': (
                    bound_release if prepared['code_extension'] else ''),
            }
            install_status = (
                'upgraded' if str(previous_version or '').strip()
                else 'installed')
            installation = self._sync_installation(
                tenant_key, prepared['identity'],
                version=str(plan['version']),
                status=install_status,
                managed=managed,
                source_deployment_id=ledger['id'])
        elif prepared['is_extension']:
            installation = self._find_installation(
                tenant_key, prepared['identity'])
        if plan.get('delivery') == 'push' and prepared['is_extension']:
            push_record = dict(ledger)
            push_record['delivery'] = 'push'
            push_record['warnings'] = list(plan.get('warnings') or [])
            self._audit('PUSH', push_record,
                        user_id=user_id, user_name=user_name)

        return {
            'plan': plan,
            'ledger': ledger,
            'installation': installation,
            'applied': True,
            'write_count': total_written,
            'component_results': results,
            'idempotent': False,
            'seed_refs': plan['seed_refs'],
            'seed_track': plan['seed_track'],
            'seed_track_result': plan['seed_track_result'],
            'warnings': plan['warnings'],
            'removed_components': plan['removed_components'],
            'removed_baseline_rows': plan['removed_baseline_rows'],
        }

    # ------------------------------------------------------------------
    # AI-L6r 扩展包回滚 / 卸载（安装态与账本保持一致）
    # ------------------------------------------------------------------

    @staticmethod
    def _normalize_revert_keys(values: Sequence[Any]) -> set:
        def _norm(item: Any) -> Any:
            if isinstance(item, (list, tuple)):
                return tuple(_norm(part) for part in item)
            return str(item)
        return {_norm(item) for item in (values or ())}

    def _find_installation_for_ledger(
            self, ledger: Mapping[str, Any]
            ) -> Optional[Dict[str, Any]]:
        rows = self.ds.query(
            'SELECT * FROM {0} WHERE tenant_id = ? AND package_code = ? '
            'AND source_deployment_id = ? ORDER BY id DESC LIMIT 1'.format(
                INSTALLATION_TABLE),
            (int(ledger.get('tenant_id') or 0), str(ledger['package_code']),
             ledger['id']))
        return self._decode_installation(rows[0]) if rows else None

    def rollback_installation(
            self, deployment_id: Any, *, tenant_id: Any,
            operator: str = '', user_id: Any = None,
            user_name: str = None,
            approval_env: Optional[Mapping[str, str]] = None,
            approval_ref: Optional[Any] = None,
            change_code: Optional[str] = None,
            revert_requests: Sequence[Any] = (),
            approved_reverts: Sequence[Any] = ()) -> Dict[str, Any]:
        """回滚扩展包安装：显式审批 revert + 关联 code_release_id 回滚步骤。"""
        ledger = self.get_deployment(deployment_id)
        if ledger is None:
            raise PackageDeliveryError(
                PACKAGE_LEDGER_NOT_FOUND, '账本记录不存在: %r' % (deployment_id,))
        if str(ledger.get('package_type') or '') not in \
                extension.EXTENSION_PACKAGE_TYPES:
            raise PackageDeliveryError(
                PACKAGE_LEDGER_INVALID,
                '仅扩展包账本支持安装态回滚: %r' % (ledger.get('package_type'),))
        if int(ledger.get('tenant_id') or 0) != int(tenant_id or 0):
            raise PackageDeliveryError(
                PACKAGE_INSTALLATION_NOT_FOUND,
                '安装态不存在或不属于租户 %r' % (tenant_id,))
        if str(ledger.get('status') or '') not in ('applied', 'partial'):
            raise PackageDeliveryError(
                PACKAGE_LEDGER_STATUS_INVALID,
                '仅 applied/partial 账本可回滚: %r' % (ledger.get('status'),))
        installation = self._find_installation_for_ledger(ledger)
        if installation is None:
            raise PackageDeliveryError(
                PACKAGE_INSTALLATION_NOT_FOUND,
                '账本 %r 未关联安装态（无法回滚）' % (deployment_id,))
        if str(installation.get('installed_version') or '') != \
                str(ledger.get('version') or ''):
            raise PackageDeliveryError(
                PACKAGE_INSTALLATION_CONFLICT,
                '安装态版本 %s 与账本版本 %s 不一致'
                % (installation.get('installed_version'), ledger.get('version')))
        approval_dict = (
            dict(approval_env) if approval_env is not None else None)
        from meta.services.governance_authorization import (
            merge_approval_env, resolve_execution_approval)
        try:
            resolved = resolve_execution_approval(
                'config-revert', approval_ref=approval_ref,
                change_code=change_code, env=approval_dict,
                data_source=self.ds, tenant_id=tenant_id,
                target_env=ledger.get('env'),
                actor=user_id or operator or None)
            approval_dict = merge_approval_env(approval_dict, resolved)
            release_gate.require_approval(
                'config-revert',
                release_gate.APPROVAL_ENV_VARS['config-revert'],
                env=approval_dict)
        except release_gate.ReleaseGateError as exc:
            raise PackageDeliveryError(
                PACKAGE_APPROVAL_REQUIRED, str(exc)) from exc
        requested = self._normalize_revert_keys(revert_requests)
        approved = self._normalize_revert_keys(approved_reverts)
        if not requested or not requested <= approved:
            raise PackageDeliveryError(
                PACKAGE_REVERT_APPROVAL_REQUIRED,
                '回滚只接受显式审批的 revert 处置（revert_requests 非空且'
                '全部包含在 approved_reverts 中）')
        code_release_id = str(ledger.get('code_release_id') or '').strip()
        rollback_steps: List[Dict[str, Any]] = []
        if code_release_id:
            try:
                resolved_rollback = resolve_execution_approval(
                    'prod-rollback', approval_ref=approval_ref,
                    change_code=change_code, env=approval_dict,
                    data_source=self.ds, tenant_id=tenant_id,
                    target_env=ledger.get('env'),
                    actor=user_id or operator or None)
                approval_dict = merge_approval_env(
                    approval_dict, resolved_rollback)
                release_gate.require_approval(
                    'prod-rollback',
                    release_gate.APPROVAL_ENV_VARS['prod-rollback'],
                    env=approval_dict)
            except release_gate.ReleaseGateError as exc:
                raise PackageDeliveryError(
                    PACKAGE_APPROVAL_REQUIRED,
                    '含 code_release_id 的回滚需回滚审批: %s' % exc) from exc
            rollback_steps.append({
                'step': 'code_release_rollback',
                'code_release_id': code_release_id,
            })
        previous = str(ledger.get('previous_version') or '').strip()
        rollback_ref = (
            'code_release_rollback:%s' % code_release_id if code_release_id
            else 'ledger:%s' % ledger['id'])
        now = _now()
        if previous:
            new_install_status = 'rolled_back'
            new_installed_version = previous
            rollback_steps.append({
                'step': 'config_baseline_restore',
                'from_version': str(ledger.get('version') or ''),
                'to_version': previous,
            })
        else:
            new_install_status = 'uninstalled'
            new_installed_version = str(installation.get('installed_version') or '')
            rollback_steps.append({
                'step': 'uninstall',
                'from_version': str(ledger.get('version') or ''),
            })
        with self.ds.transaction():
            self.ds.execute(
                'UPDATE {0} SET status = ?, rollback_ref = ?, updated_at = ? '
                'WHERE id = ?'.format(TABLE),
                ('reverted', rollback_ref, now, ledger['id']))
            self.ds.execute(
                'UPDATE {0} SET installed_version = ?, status = ?, '
                'source_deployment_id = ?, updated_at = ? WHERE id = ?'.format(
                    INSTALLATION_TABLE),
                (new_installed_version, new_install_status, ledger['id'], now,
                 installation['id']))
        updated_ledger = self.get_deployment(ledger['id'])
        updated_installation = self.get_installation(installation['id'])
        self._audit('ROLLBACK', updated_ledger,
                    user_id=user_id, user_name=user_name or operator)
        return {
            'rolled_back': True,
            'ledger': updated_ledger,
            'installation': updated_installation,
            'rollback_steps': rollback_steps,
            'previous_version': previous,
            'revert_count': len(requested),
        }

    def uninstall_installation(
            self, installation_id: Any, *, tenant_id: Any,
            operator: str = '', user_id: Any = None,
            user_name: str = None,
            approval_env: Optional[Mapping[str, str]] = None,
            approval_ref: Optional[Any] = None,
            change_code: Optional[str] = None
            ) -> Dict[str, Any]:
        """卸载扩展包安装态（需 config-revert 审批；账本状态同步 reverted）。"""
        installation = self.get_installation(installation_id)
        if installation is None or int(installation.get('tenant_id') or 0) != \
                int(tenant_id or 0):
            raise PackageDeliveryError(
                PACKAGE_INSTALLATION_NOT_FOUND,
                '安装态不存在或不属于租户 %r: %r'
                % (tenant_id, installation_id))
        if str(installation.get('status') or '') == 'uninstalled':
            return {
                'uninstalled': False,
                'idempotent': True,
                'installation': installation,
                'ledger': None,
            }
        approval_dict = (
            dict(approval_env) if approval_env is not None else None)
        from meta.services.governance_authorization import (
            merge_approval_env, resolve_execution_approval)
        try:
            resolved = resolve_execution_approval(
                'config-revert', approval_ref=approval_ref,
                change_code=change_code, env=approval_dict,
                data_source=self.ds, tenant_id=tenant_id,
                target_env=(installation.get('env') or None),
                actor=user_id or operator or None)
            approval_dict = merge_approval_env(approval_dict, resolved)
            release_gate.require_approval(
                'config-revert',
                release_gate.APPROVAL_ENV_VARS['config-revert'],
                env=approval_dict)
        except release_gate.ReleaseGateError as exc:
            raise PackageDeliveryError(
                PACKAGE_APPROVAL_REQUIRED, str(exc)) from exc
        ledger = None
        if installation.get('source_deployment_id') is not None:
            ledger = self.get_deployment(
                installation['source_deployment_id'])
        now = _now()
        with self.ds.transaction():
            self.ds.execute(
                'UPDATE {0} SET status = ?, updated_at = ? WHERE id = ?'
                .format(INSTALLATION_TABLE),
                ('uninstalled', now, installation['id']))
            if ledger is not None and str(ledger.get('status') or '') in (
                    'applied', 'partial'):
                self.ds.execute(
                    'UPDATE {0} SET status = ?, rollback_ref = ?, '
                    'updated_at = ? WHERE id = ?'.format(TABLE),
                    ('reverted', 'uninstall:%s' % installation['id'], now,
                     ledger['id']))
        updated = self.get_installation(installation['id'])
        updated_ledger = (
            self.get_deployment(ledger['id']) if ledger is not None else None)
        audit_record = dict(updated)
        audit_record.update({
            'version': updated.get('installed_version'),
            'env': (updated_ledger or {}).get('env', ''),
        })
        self._audit('UNINSTALL', audit_record,
                    user_id=user_id, user_name=user_name or operator)
        return {
            'uninstalled': True,
            'idempotent': False,
            'installation': updated,
            'ledger': updated_ledger,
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
            for entity, entity_meta in cp.component_spec(kind)[
                    'entities'].items():
                rows = self._load_existing_rows(tenant_key, kind, entity)
                exported = [self._export_row(entity_meta, row)
                            for row in rows]
                if not exported:
                    continue
                entity_payloads[entity] = exported
                summary.append({
                    'kind': kind, 'entity': entity, 'rows': len(exported)})
            if not entity_payloads:
                if explicit_kinds:
                    raise PackageDeliveryError(
                        PACKAGE_EXPORT_EMPTY_COMPONENT,
                        '组件 %s 在 tenant=%s 下没有可导出行'
                        % (kind, tenant_key))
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

    def _build_rule_model_context(
            self, baseline: Mapping[str, Any]) -> Dict[str, Any]:
        """聚合 rule_model 包内子行：决策表行按父表编码归组（跨租户可回灌）。"""
        payload: Mapping[str, Any] = {}
        for component in baseline.get('components') or ():
            if component['kind'] == 'rule_model':
                payload = component.get('payload') or {}
                break
        table_rows = list(payload.get('decision_table') or ())
        entry_rows = list(payload.get('decision_table_entry') or ())
        table_rows_by_code: Dict[str, Mapping[str, Any]] = {}
        for row in table_rows:
            code = str(row.get('code') or '')
            if code:
                table_rows_by_code[code] = row
        table_ids = sorted({
            row.get('table_id') for row in entry_rows
            if row.get('table_id') is not None})
        id_to_code: Dict[Any, str] = {}
        if table_ids:
            placeholders = ', '.join('?' for _ in table_ids)
            rows = self.ds.query(
                'SELECT id, code FROM decision_tables WHERE id IN (%s)'
                % placeholders, tuple(table_ids))
            for row in rows:
                id_to_code[row['id']] = str(row.get('code') or '')
        single_code = (next(iter(table_rows_by_code))
                       if len(table_rows_by_code) == 1 else None)
        entries_by_code: Dict[str, List[Dict[str, Any]]] = {}
        entry_key_fields = tuple(
            cp.component_spec('rule_model')['entities'][
                'decision_table_entry']['key_fields'])
        entry_code_by_key: Dict[Tuple[str, ...], str] = {}
        for row in entry_rows:
            table_id = row.get('table_id')
            code = id_to_code.get(table_id)
            if not code and single_code:
                code = single_code
            if not code or code not in table_rows_by_code:
                raise PackageDeliveryError(
                    PACKAGE_COMPONENT_VALIDATION_FAILED,
                    'decision_table_entry.table_id 无法关联到包内决策表: %r'
                    % (table_id,))
            entries_by_code.setdefault(code, []).append({
                'seq': row.get('seq'),
                'condition_json': row.get('condition_json'),
                'output_json': row.get('output_json'),
                'is_enabled': row.get('is_enabled', True),
                'effective_from': row.get('effective_from'),
                'effective_to': row.get('effective_to'),
            })
            entry_code_by_key[preview.row_key(row, entry_key_fields)] = code
        return {
            'table_rows_by_code': table_rows_by_code,
            'entries_by_code': entries_by_code,
            'entry_code_by_key': entry_code_by_key,
        }

    def _expand_rule_model_items(
            self, pending_items: Sequence[Mapping[str, Any]],
            incoming: Mapping[Tuple[str, str, Tuple[str, ...]],
                              Mapping[str, Any]],
            context: Mapping[str, Any]) -> List[Dict[str, Any]]:
        """把待写决策表行提到前面；仅子行变更时补齐父表写入项。"""
        table_items: List[Dict[str, Any]] = []
        other_items: List[Dict[str, Any]] = []
        queued_codes: set = set()
        for item in pending_items:
            item_dict = dict(item)
            if item_dict.get('entity') == 'decision_table':
                row = incoming.get(
                    ('rule_model', 'decision_table', tuple(item_dict['key'])))
                if row is not None:
                    queued_codes.add(str(row.get('code') or ''))
                table_items.append(item_dict)
            else:
                other_items.append(item_dict)
        for item in other_items:
            if item.get('entity') != 'decision_table_entry':
                continue
            code = (context.get('entry_code_by_key') or {}).get(
                tuple(item['key']))
            if not code or code in queued_codes:
                continue
            queued_codes.add(code)
            table_items.append({
                'component': 'rule_model',
                'entity': 'decision_table',
                'key': [code],
                'predicted_disposition': 'update',
            })
        return table_items + other_items

    def _apply_component_row(self, kind: str, entity: str,
                             row: Mapping[str, Any], tenant_id: int, *,
                             user_id: Any = None,
                             user_name: Optional[str] = None,
                             context: Optional[Mapping[str, Any]] = None
                             ) -> int:
        method = getattr(self, '_apply_%s_row' % kind, None)
        if not callable(method):
            raise PackageDeliveryError(
                PACKAGE_COMPONENT_ADAPTER_MISSING,
                '组件缺少运行时写库适配器: %s' % kind)
        if context is not None:
            return method(
                tenant_id, entity, row, user_id=user_id,
                user_name=user_name, context=context)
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
                               user_name: Optional[str] = None,
                               extra_payload: Optional[Mapping[str, Any]] = None
                               ) -> int:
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
        if extra_payload:
            payload.update(extra_payload)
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
                                  user_name: Optional[str] = None,
                                  context: Optional[Mapping[str, Any]] = None
                                  ) -> int:
        if entity == 'doc_flow_lookup':
            from meta.core.doc_flow_lookup_store import upsert_lookup_values
            lookup_row = dict(row)
            # 租户归属以本次导入目标租户为准，禁止包内 payload 跨租户传播
            lookup_row['tenant_id'] = int(tenant_id)
            try:
                upsert_lookup_values(self.ds, [lookup_row],
                                     tenant_id=int(tenant_id))
            except Exception as exc:  # noqa: BLE001
                raise PackageDeliveryError(
                    PACKAGE_COMPONENT_VALIDATION_FAILED,
                    'doc_flow_lookup 写入失败: %s' % exc) from exc
            return 1
        if entity != 'doc_flow_rule':
            raise PackageDeliveryError(
                PACKAGE_COMPONENT_ADAPTER_MISSING,
                '实体未接适配器: %s' % entity)
        from meta.core import schema_metadata
        rule = dict(row)
        entity_meta = cp.component_spec('doc_conversion')['entities'][entity]
        schema_name = entity_meta.get('schema_name') or 'doc_flow_rule'
        field_types = schema_metadata.schema_field_types(schema_name)
        defaults = schema_metadata.schema_field_defaults(schema_name)
        for field, field_type in field_types.items():
            if field_type != 'json':
                continue
            value = rule.get(field)
            if not isinstance(value, str):
                continue
            default_text = str(defaults.get(field) or '{}').strip()
            empty = {} if default_text.startswith('{') else []
            text = value.strip()
            try:
                rule[field] = json.loads(text) if text else empty
            except ValueError:
                pass
        # [L25 S4-07] 包 apply 走 admin service：写 revision/effective 并带 package_ref
        from meta.services.doc_flow_rule_admin_service import (
            DocFlowRuleAdminService,
        )
        from meta.services.doc_flow_service import DocFlowServiceError
        package_ref = None
        if isinstance(context, Mapping):
            package_ref = context.get('package_ref')
        try:
            DocFlowRuleAdminService(self.ds).publish_definition(
                rule, tenant_id=int(tenant_id),
                actor=user_name or user_id or 'package_apply',
                package_ref=package_ref,
                change_summary='package apply: %s' % (package_ref or ''),
                activate=True)
        except DocFlowServiceError as exc:
            raise PackageDeliveryError(
                PACKAGE_COMPONENT_VALIDATION_FAILED,
                'doc_conversion 校验失败(%s): %s'
                % (exc.code, exc.message)) from exc
        except doc_conversion.DocConversionConfigError as exc:
            raise PackageDeliveryError(
                PACKAGE_COMPONENT_VALIDATION_FAILED,
                'doc_conversion 校验失败(%s): %s'
                % (exc.code, exc)) from exc
        return 1

    def _apply_attribute_dictionary_row(self, tenant_id: int, entity: str,
                                        row: Mapping[str, Any], *,
                                        user_id: Any = None,
                                        user_name: Optional[str] = None,
                                        context: Optional[Mapping[str, Any]]
                                        = None) -> int:
        from meta.core.tenant_context import tenant_scope
        with tenant_scope(int(tenant_id)):
            if entity == 'attribute_definition':
                return self._apply_attribute_definition_row(
                    tenant_id, row, user_id=user_id, user_name=user_name,
                    context=context)
            if entity == 'attribute_scope':
                return self._apply_attribute_scope_row(
                    tenant_id, row, user_id=user_id, user_name=user_name,
                    context=context)
            if entity == 'item_group_attributes':
                return self._apply_item_group_attribute_row(
                    tenant_id, row, user_id=user_id, user_name=user_name,
                    context=context)
        raise PackageDeliveryError(
            PACKAGE_COMPONENT_ADAPTER_MISSING,
            '实体未接适配器: %s' % entity)

    @staticmethod
    def _attribute_export_fields(entity: str) -> Tuple[str, ...]:
        return tuple(cp.component_spec('attribute_dictionary')['entities'][
            entity]['export_fields'])

    @staticmethod
    def _attribute_key_fields(entity: str) -> Tuple[str, ...]:
        return tuple(cp.component_spec('attribute_dictionary')['entities'][
            entity]['key_fields'])

    @staticmethod
    def _attribute_provenance(
            context: Optional[Mapping[str, Any]]) -> Dict[str, str]:
        ctx = context or {}
        return baseline_provenance(
            ctx.get('package_code'), ctx.get('package_version'))

    def _apply_attribute_definition_row(self, tenant_id: int,
                                        row: Mapping[str, Any], *,
                                        user_id: Any = None,
                                        user_name: Optional[str] = None,
                                        context: Optional[Mapping[str, Any]]
                                        = None) -> int:
        from meta.services.attribute_lint_service import (
            AttributeLintError, AttributeLintService)
        fields = self._attribute_export_fields('attribute_definition')
        data = {field: row.get(field) for field in fields if field in row}
        code = str(data.get('code') or '').strip()
        if not code:
            raise PackageDeliveryError(
                PACKAGE_COMPONENT_VALIDATION_FAILED,
                'attribute_definition.code 不能为空')
        data['code'] = code
        prov = self._attribute_provenance(context)
        # 物化基线：只匹配 origin=extension 的本 tenant 行，租户覆盖行（origin=tenant）保持不动
        rows = self.ds.query(
            "SELECT * FROM attribute_definitions "
            "WHERE tenant_id = ? AND code = ? AND origin = ? "
            "ORDER BY CASE WHEN source_package_code = ? THEN 0 ELSE 1 END, "
            "id DESC LIMIT 1",
            (int(tenant_id), code, ORIGIN_EXTENSION,
             prov['source_package_code']))
        existing = dict(rows[0]) if rows else None
        if existing is not None:
            if str(data.get('data_type') or existing.get('data_type')) != str(
                    existing.get('data_type')):
                raise PackageDeliveryError(
                    PACKAGE_COMPONENT_VALIDATION_FAILED,
                    'attribute_definition.data_type 不可变更: %s' % code)
        effective = dict(existing or {})
        effective.update(data)
        effective.update(prov)
        effective['tenant_id'] = int(tenant_id)
        try:
            AttributeLintService(self.ds).check_definition(
                effective,
                exclude_id=existing.get('id') if existing else None)
        except AttributeLintError as exc:
            raise PackageDeliveryError(
                PACKAGE_COMPONENT_VALIDATION_FAILED,
                'attribute_definition 校验失败(%s/%s): %s'
                % (exc.field_name or 'row', exc.rule, exc)) from exc
        if existing is not None:
            columns = [field for field in fields
                       if field != 'code' and field in data]
            columns = list(dict.fromkeys(
                columns + list(prov.keys())))
            if not columns:
                return 0
            assignments = ', '.join('%s = ?' % col for col in columns)
            values = {**data, **prov}
            self.ds.execute(
                'UPDATE attribute_definitions SET %s '
                'WHERE id = ? AND tenant_id = ?' % assignments,
                tuple(values[col] for col in columns)
                + (existing['id'], int(tenant_id)))
            return 1
        insert_data = dict(data)
        insert_data.update(prov)
        insert_data['tenant_id'] = int(tenant_id)
        columns = [field for field in fields if field in insert_data]
        columns = list(dict.fromkeys(columns + ['tenant_id'] + list(prov.keys())))
        placeholders = ', '.join('?' for _ in columns)
        self.ds.execute(
            'INSERT INTO attribute_definitions (%s) VALUES (%s)'
            % (', '.join(columns), placeholders),
            tuple(insert_data.get(col) for col in columns))
        return 1

    def _apply_attribute_scope_row(self, tenant_id: int,
                                   row: Mapping[str, Any], *,
                                   user_id: Any = None,
                                   user_name: Optional[str] = None,
                                   context: Optional[Mapping[str, Any]]
                                   = None) -> int:
        from meta.services.attribute_lint_service import (
            AttributeLintError, AttributeLintService)
        fields = self._attribute_export_fields('attribute_scope')
        data = {field: row.get(field) for field in fields if field in row}
        attribute_code = str(data.get('attribute_code') or '').strip()
        if not attribute_code:
            # 旧包兼容：缺 attribute_code 时按 attribute_id 回查来源定义编码
            source_attribute_id = data.get('attribute_id')
            source_rows = self.ds.query(
                'SELECT id, code FROM attribute_definitions WHERE id = ?',
                (source_attribute_id,))
            if not source_rows:
                raise PackageDeliveryError(
                    PACKAGE_COMPONENT_VALIDATION_FAILED,
                    'attribute_scope.attribute_id 引用的属性不存在: %r'
                    % (source_attribute_id,))
            attribute_code = str(source_rows[0].get('code') or '').strip()
        if not attribute_code:
            raise PackageDeliveryError(
                PACKAGE_COMPONENT_VALIDATION_FAILED,
                'attribute_scope.attribute_code 不能为空')
        data['attribute_code'] = attribute_code
        prov = self._attribute_provenance(context)
        target_def = self.ds.query(
            "SELECT id FROM attribute_definitions "
            "WHERE tenant_id = ? AND code = ? AND origin = ? "
            "ORDER BY CASE WHEN source_package_code = ? THEN 0 ELSE 1 END, "
            "id DESC LIMIT 1",
            (int(tenant_id), attribute_code, ORIGIN_EXTENSION,
             prov['source_package_code']))
        if target_def:
            data['attribute_id'] = target_def[0].get('id')
        else:
            candidates = self.ds.query(
                "SELECT id, tenant_id, origin FROM attribute_definitions "
                "WHERE code = ? AND tenant_id IN (0, ?) AND status = 'active'",
                (attribute_code, int(tenant_id))) or []
            if not candidates:
                raise PackageDeliveryError(
                    PACKAGE_COMPONENT_VALIDATION_FAILED,
                    'attribute_scope 目标属性不存在: %s' % attribute_code)
            ranked = sorted(
                candidates,
                key=lambda item: (
                    row_layer_rank(item), int(item.get('id') or 0)))
            data['attribute_id'] = ranked[-1].get('id')
        try:
            AttributeLintService(self.ds).check_scope(data)
        except AttributeLintError as exc:
            raise PackageDeliveryError(
                PACKAGE_COMPONENT_VALIDATION_FAILED,
                'attribute_scope 校验失败(%s/%s): %s'
                % (exc.field_name or 'row', exc.rule, exc)) from exc
        key_fields = self._attribute_key_fields('attribute_scope')
        key_values = tuple(data.get(field) for field in key_fields)
        rows = self.ds.query(
            "SELECT * FROM attribute_scopes WHERE tenant_id = ? AND "
            "attribute_id = ? AND scope_type = ? AND scope_ref = ? "
            "AND origin = ? "
            "ORDER BY CASE WHEN source_package_code = ? THEN 0 ELSE 1 END, "
            "id DESC LIMIT 1",
            (int(tenant_id),) + key_values
            + (ORIGIN_EXTENSION, prov['source_package_code']))
        existing = dict(rows[0]) if rows else None
        if existing is not None:
            columns = [field for field in fields
                       if field not in key_fields and field in data]
            columns = list(dict.fromkeys(
                columns + list(prov.keys())))
            if not columns:
                return 0
            assignments = ', '.join('%s = ?' % col for col in columns)
            values = {**data, **prov}
            self.ds.execute(
                'UPDATE attribute_scopes SET %s '
                'WHERE id = ? AND tenant_id = ?' % assignments,
                tuple(values[col] for col in columns)
                + (existing['id'], int(tenant_id)))
            return 1
        insert_data = dict(data)
        insert_data.update(prov)
        insert_data['tenant_id'] = int(tenant_id)
        columns = [field for field in fields if field in insert_data]
        columns = list(dict.fromkeys(columns + ['tenant_id'] + list(prov.keys())))
        placeholders = ', '.join('?' for _ in columns)
        self.ds.execute(
            'INSERT INTO attribute_scopes (%s) VALUES (%s)'
            % (', '.join(columns), placeholders),
            tuple(insert_data.get(col) for col in columns))
        return 1

    def _apply_item_group_attribute_row(self, tenant_id: int,
                                        row: Mapping[str, Any], *,
                                        user_id: Any = None,
                                        user_name: Optional[str] = None,
                                        context: Optional[Mapping[str, Any]]
                                        = None) -> int:
        from meta.core.tenant_context import tenant_scope
        from meta.services.item_group_attribute_service import (
            ItemGroupAttributeError, ItemGroupAttributeService)
        fields = self._attribute_export_fields('item_group_attributes')
        data = {field: row.get(field) for field in fields if field in row}
        group_code = str(data.get('item_group_code') or '').strip()
        if group_code:
            group_rows = self.ds.query(
                'SELECT id, code FROM item_groups '
                'WHERE code = ? AND tenant_id = ?',
                (group_code, int(tenant_id))) or []
            if not group_rows:
                raise PackageDeliveryError(
                    PACKAGE_COMPONENT_VALIDATION_FAILED,
                    'item_group_attributes.item_group_code 目标物料组不存在: %s'
                    % group_code)
            group = dict(group_rows[0])
        else:
            group_id = data.get('item_group_id')
            group_rows = self.ds.query(
                'SELECT id, code FROM item_groups '
                'WHERE id = ? AND tenant_id = ?',
                (group_id, int(tenant_id))) or []
            if not group_rows:
                raise PackageDeliveryError(
                    PACKAGE_COMPONENT_VALIDATION_FAILED,
                    'item_group_attributes.item_group_id 目标物料组不存在: %r'
                    % (group_id,))
            group = dict(group_rows[0])
            group_code = str(group.get('code') or '').strip()
        if not group_code:
            raise PackageDeliveryError(
                PACKAGE_COMPONENT_VALIDATION_FAILED,
                'item_group_attributes.item_group_code 不能为空')
        data['item_group_id'] = group.get('id')
        data['item_group_code'] = group_code
        prov = self._attribute_provenance(context)
        try:
            with tenant_scope(int(tenant_id)):
                ItemGroupAttributeService(self.ds).upsert(
                    data,
                    origin=ORIGIN_EXTENSION,
                    source_package_code=prov['source_package_code'],
                    source_package_version=prov['source_package_version'],
                    tenant_id=int(tenant_id))
        except ItemGroupAttributeError as exc:
            raise PackageDeliveryError(
                PACKAGE_COMPONENT_VALIDATION_FAILED,
                'item_group_attributes 校验失败(%s): %s'
                % (exc.code, exc)) from exc
        return 1

    def _apply_rule_model_row(self, tenant_id: int, entity: str,
                              row: Mapping[str, Any], *,
                              user_id: Any = None,
                              user_name: Optional[str] = None,
                              context: Optional[Mapping[str, Any]] = None
                              ) -> int:
        if entity == 'decision_table_entry':
            return 0
        if entity == 'decision_table':
            code = str(row.get('code') or '')
            entries = list(
                ((context or {}).get('entries_by_code') or {}).get(code) or [])
            return self._apply_rule_config_row(
                'decision_table', entity, row, tenant_id,
                user_id=user_id, user_name=user_name,
                extra_payload={'entries': entries})
        if entity == 'decision_definition':
            dependencies = self._existing_definition_dependencies(
                int(tenant_id), str(row.get('key') or ''))
            return self._apply_rule_config_row(
                'decision_definition', entity, row, tenant_id,
                user_id=user_id, user_name=user_name,
                extra_payload={'dependencies': dependencies})
        if entity == 'decision_variant':
            return self._apply_rule_config_row(
                'decision_variant', entity, row, tenant_id,
                user_id=user_id, user_name=user_name)
        if entity == 'rule_custom_field':
            return self._apply_rule_custom_field_row(
                tenant_id, row, user_id=user_id, user_name=user_name)
        raise PackageDeliveryError(
            PACKAGE_COMPONENT_ADAPTER_MISSING,
            '实体未接适配器: %s' % entity)

    def _existing_definition_dependencies(self, tenant_id: int,
                                          key: str) -> List[Dict[str, Any]]:
        """保留既有命名决策的依赖行（包契约不含 decision_dependency 实体）。"""
        if not key:
            return []
        from meta.core.tenant_context import tenant_scope
        with tenant_scope(tenant_id):
            rows = self.ds.query(
                "SELECT id FROM decision_definitions "
                "WHERE tenant_id = ? AND key = ? AND status = 'active' "
                'ORDER BY id DESC LIMIT 1', (tenant_id, key))
            if not rows:
                return []
            deps = self.ds.query(
                'SELECT seq, depends_on_key FROM decision_dependencies '
                'WHERE decision_id = ? ORDER BY seq ASC, id ASC',
                (rows[0]['id'],))
        return [dict(dep) for dep in deps]

    def _apply_rule_custom_field_row(self, tenant_id: int,
                                     row: Mapping[str, Any], *,
                                     user_id: Any = None,
                                     user_name: Optional[str] = None) -> int:
        from meta.core.tenant_context import tenant_scope
        from meta.services.rule_custom_field_service import (
            RuleCustomFieldError, RuleCustomFieldService)
        object_id = str(row.get('object_id') or '').strip()
        field_id = str(row.get('field_id') or '').strip()
        payload = {
            'object_id': object_id,
            'field_id': field_id,
            'label': row.get('label'),
            'description': row.get('description'),
            'data_type': row.get('data_type'),
            'nullable': row.get('is_nullable'),
            'status': row.get('status'),
            'previous_ids': row.get('previous_ids'),
            'storage_column': row.get('storage_column'),
            'permission_scope': row.get('permission_scope'),
        }
        try:
            with tenant_scope(int(tenant_id)):
                service = RuleCustomFieldService(self.ds)
                existing = service.get_field(
                    object_id, field_id, include_inactive=True,
                    allow_alias=False)
                if existing is None:
                    service.create_field(payload, user_id=user_id)
                else:
                    service.update_field(
                        object_id, field_id, payload, user_id=user_id)
        except RuleCustomFieldError as exc:
            raise PackageDeliveryError(
                PACKAGE_COMPONENT_VALIDATION_FAILED,
                'rule_custom_field 校验失败(%s): %s'
                % (getattr(exc, 'code', 'invalid'), exc)) from exc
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
