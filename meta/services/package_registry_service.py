# -*- coding: utf-8 -*-
"""制品仓库服务（PR-1.4 / TG-1.3，spec §4.3.6/§4.4.4/§8.2–§8.4/§17.4）。

约束：
  · 状态迁移/元数据/依赖解析词表与算法全部委托
    ``meta/core/package_registry_contract.py``（不重复实现 semver/环检测）；
  · 同版本不同 sha256 一律拒绝（REGISTRY_VERSION_IMMUTABLE）；同摘要幂等；
  · 验签通过可注入 ``verify_signature(artifact)->bool``（mocked/cosign 外部注入），
    策略由 ``validate_signature_policy`` 解析（production 默认 enforce）；
  · 只存元数据/摘要/引用，禁止 payload/二进制/密钥入库；
  · 写操作记录审计（失败不阻断业务，不写 payload）。
"""
from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any, Callable, Dict, List, Mapping, Optional

from meta.core import package_registry_contract as rc
from meta.core.package_registry_contract import PackageRegistryError

logger = logging.getLogger(__name__)

TABLE = 'package_registry_artifacts'


def _emit_registry_event(event: Mapping[str, Any]) -> None:
    try:
        from meta.core.governance_otel import record_governance_event
        record_governance_event(event)
    except Exception:  # noqa: BLE001 - 观测失败不阻断 registry 业务
        pass


def _now() -> str:
    return datetime.now().isoformat(timespec='seconds')


def _meta_db():
    from meta.core.datasource import get_data_source
    from meta.core.db_path import get_meta_db_path
    return get_data_source('sqlite', database=get_meta_db_path())


class PackageRegistryService:
    """制品登记、校验、生命周期与依赖解析。"""

    def __init__(self, data_source=None, *, verify_signature=None):
        self._ds = data_source
        self._verify_signature = verify_signature

    @property
    def ds(self):
        if self._ds is None:
            self._ds = _meta_db()
        return self._ds

    # ------------------------------------------------------------------ 基础
    def _audit(self, action: str, object_id: Any, *, actor: Any = None,
               extra: Optional[Mapping[str, Any]] = None) -> None:
        try:
            from meta.core.audit_service import AuditService
            AuditService(self.ds).log(
                object_type='package_registry_artifact',
                object_id=str(object_id), action=action,
                user_id=str(actor or ''), user_name=str(actor or ''),
                extra_data=dict(extra or {}))
        except Exception:  # noqa: BLE001 - 审计失败不阻断主流程
            pass

    @staticmethod
    def _decode(row: Mapping[str, Any]) -> Dict[str, Any]:
        item = dict(row)
        raw = item.get('metadata_json')
        if isinstance(raw, str):
            try:
                item['metadata'] = json.loads(raw or '{}')
            except Exception:  # noqa: BLE001 - 读取坏 JSON 不抛，按空
                item['metadata'] = {}
        elif isinstance(raw, Mapping):
            # [P2 批 109] PG 的 metadata_json 列为 JSONB，psycopg2 回读即 dict；
            # SQLite 文本列回读 str。两后端统一投喂 item['metadata']。
            item['metadata'] = dict(raw)
        elif raw is None:
            item['metadata'] = {}
        return item

    def _load_row(self, artifact_id: Any) -> Dict[str, Any]:
        try:
            aid = int(artifact_id)
        except (TypeError, ValueError):
            raise PackageRegistryError(
                rc.REGISTRY_INVALID, 'artifact_id 必须为整数')
        rows = self.ds.query(
            'SELECT * FROM {0} WHERE id = ?'.format(TABLE), (aid,))
        if not rows:
            raise PackageRegistryError(
                rc.REGISTRY_INVALID, '制品不存在: %s' % artifact_id)
        return self._decode(rows[0])

    @staticmethod
    def _metadata_json(validated: Mapping[str, Any]) -> str:
        metadata = validated.get('metadata') or {}
        deps = []
        for item in metadata.get('dependencies') or ():
            deps.append({
                'package': item.get('package') or item.get('package_code'),
                'version_range': item.get('version_range') or '*',
                'optional': bool(item.get('optional')),
            })
        payload = {
            'dependencies': deps,
            'component_kinds': list(metadata.get('component_kinds') or ()),
            'counts': dict(metadata.get('counts') or {}),
        }
        return json.dumps(payload, ensure_ascii=False, sort_keys=True)

    # --------------------------------------------------------------- 登记
    def publish_artifact(self, meta: Mapping[str, Any], *,
                         actor: Any = None) -> Dict[str, Any]:
        """登记制品元数据（状态固定 uploaded，等待 verify；同版本不可变）。"""
        validated = rc.validate_artifact_metadata(meta)
        identity = (validated['publisher'], validated['namespace'],
                    validated['package_code'], validated['package_version'])
        rows = self.ds.query(
            'SELECT * FROM {0} WHERE publisher = ? AND namespace = ? '
            'AND package_code = ? AND package_version = ?'.format(TABLE),
            identity)
        if rows:
            existing = self._decode(rows[0])
            if str(existing.get('package_sha256') or '') == validated['package_sha256']:
                result = self._load_row(existing['id'])
                result['duplicate'] = True
                return result
            raise PackageRegistryError(
                rc.REGISTRY_VERSION_IMMUTABLE,
                '同版本不同 sha256，拒绝覆盖: %s@%s'
                % (validated['package_code'], validated['package_version']))
        now = _now()
        values = {
            'publisher': validated['publisher'],
            'namespace': validated['namespace'],
            'package_code': validated['package_code'],
            'package_version': validated['package_version'],
            'package_type': validated['package_type'],
            'format_version': validated.get('format_version'),
            'platform_compat': validated.get('platform_compat'),
            'manifest_sha256': validated.get('manifest_sha256'),
            'package_sha256': validated['package_sha256'],
            'signature_status': validated.get('signature_status') or 'unsigned',
            'signature_ref': validated.get('signature_ref'),
            'sbom_ref': validated.get('sbom_ref'),
            'provenance_ref': validated.get('provenance_ref'),
            'size_bytes': int(validated.get('size_bytes') or 0),
            'storage_uri': validated.get('storage_uri'),
            'status': 'uploaded',
            'metadata_json': self._metadata_json(validated),
            'published_at': None,
            'verified_at': None,
            'created_at': validated.get('created_at') or now,
        }
        with self.ds.transaction():
            artifact_id = self.ds.insert(TABLE, values)
        self._audit('REGISTRY_ARTIFACT_REGISTERED', artifact_id, actor=actor,
                    extra={'package_code': validated['package_code'],
                           'package_version': validated['package_version'],
                           'package_sha256': validated['package_sha256']})
        result = self._load_row(artifact_id)
        result['duplicate'] = False
        return result

    # --------------------------------------------------------------- 查询
    def get_artifact(self, artifact_id: Any) -> Dict[str, Any]:
        return self._load_row(artifact_id)

    def list_artifacts(
        self, *, publisher: Optional[str] = None,
        namespace: Optional[str] = None, package_code: Optional[str] = None,
        status: Optional[str] = None, limit: int = 100, offset: int = 0,
    ) -> List[Dict[str, Any]]:
        clauses: List[str] = []
        params: List[Any] = []
        for column, value in (
                ('publisher', publisher), ('namespace', namespace),
                ('package_code', package_code), ('status', status)):
            if value not in (None, ''):
                clauses.append('%s = ?' % column)
                params.append(str(value))
        sql = 'SELECT * FROM {0}'.format(TABLE)
        if clauses:
            sql += ' WHERE ' + ' AND '.join(clauses)
        sql += ' ORDER BY id DESC LIMIT ? OFFSET ?'
        params.extend([max(1, min(int(limit), 500)), max(0, int(offset))])
        rows = self.ds.query(sql, tuple(params))
        return [self._decode(row) for row in rows or ()]

    # --------------------------------------------------------------- 校验
    def _default_verify_signature(self, artifact: Mapping[str, Any]) -> bool:
        """默认验签适配：仅确认 signature_ref 存在/形状合法（外部验签可注入）。

        生产环境应注入 cosign/sigstore 校验器；本默认实现不涉及私钥/网络。
        """
        ref = str(artifact.get('signature_ref') or '').strip()
        return bool(ref)

    def verify_artifact(
        self, artifact_id: Any, *, policy: Any = None,
        env: str = 'production', actor: Any = None,
    ) -> Dict[str, Any]:
        """校验制品元数据/签名并置 verified；失败写 signature_status=failed。"""
        artifact = self._load_row(artifact_id)
        policy_info = rc.validate_signature_policy(policy, env=env)
        current = str(artifact.get('status') or '')
        if current in ('verified', 'published'):
            result = dict(artifact)
            result['verified'] = str(artifact.get('signature_status')) == 'verified'
            result['policy'] = policy_info
            result['warnings'] = []
            return result
        if current != 'uploaded':
            raise PackageRegistryError(
                rc.REGISTRY_INVALID,
                '当前状态不可验签: %s' % current)

        signature_ref = str(artifact.get('signature_ref') or '').strip()
        signature_ok = False
        if signature_ref:
            verifier = self._verify_signature or self._default_verify_signature
            try:
                signature_ok = bool(verifier(artifact))
            except Exception:  # noqa: BLE001 - 验签器异常按失败
                signature_ok = False
        unsigned_allowed = bool(policy_info.get('allow_unsigned'))
        if not signature_ref and not unsigned_allowed:
            self._mark_signature_failed(artifact, actor=actor,
                                        reason='unsigned_not_allowed')
            raise PackageRegistryError(
                rc.REGISTRY_SIGNATURE_INVALID,
                '签名策略 %s 要求签名，但制品未提供 signature_ref'
                % policy_info.get('mode'))
        if signature_ref and not signature_ok:
            self._mark_signature_failed(artifact, actor=actor,
                                        reason='signature_verify_failed')
            raise PackageRegistryError(
                rc.REGISTRY_SIGNATURE_INVALID,
                '制品签名校验失败（signature_ref=%s）' % signature_ref)
        now = _now()
        new_sig_status = 'verified' if signature_ref else 'unsigned'
        rc.validate_transition(current, 'verified')
        with self.ds.transaction():
            self.ds.execute(
                'UPDATE {0} SET status = ?, signature_status = ?, '
                'verified_at = ? WHERE id = ?'.format(TABLE),
                ('verified', new_sig_status, now, int(artifact['id'])))
        self._audit('REGISTRY_ARTIFACT_VERIFIED', artifact['id'], actor=actor,
                    extra={'mode': policy_info.get('mode'),
                           'signature_status': new_sig_status})
        result = self._load_row(artifact['id'])
        result['verified'] = True
        result['policy'] = policy_info
        result['warnings'] = ([] if signature_ref else ['unsigned_allowed'])
        _emit_registry_event({
            'event': 'registry_verified',
            'artifact_digest': artifact.get('package_sha256'),
            'outcome': 'succeeded',
        })
        return result

    def _mark_signature_failed(self, artifact: Mapping[str, Any], *,
                               actor: Any = None, reason: str = '') -> None:
        with self.ds.transaction():
            self.ds.execute(
                'UPDATE {0} SET signature_status = ? WHERE id = ?'.format(TABLE),
                ('failed', int(artifact['id'])))
        self._audit('REGISTRY_SIGNATURE_FAILED', artifact['id'], actor=actor,
                    extra={'reason': str(reason or '')[:120]})
        _emit_registry_event({
            'event': 'registry_signature_failed',
            'artifact_digest': artifact.get('package_sha256'),
            'outcome': 'failed',
            'error_code': rc.REGISTRY_SIGNATURE_INVALID,
        })

    # ------------------------------------------------------------- 生命周期
    def promote_artifact(self, artifact_id: Any, next_status: Any, *,
                         actor: Any = None, reason: str = '') -> Dict[str, Any]:
        """受控状态迁移（verified→published/deprecated→revoked 等）。"""
        artifact = self._load_row(artifact_id)
        current = str(artifact.get('status') or '')
        rc.validate_transition(current, next_status)
        target = str(next_status).lower()
        if target in ('revoked', 'deprecated') and not str(reason or '').strip():
            raise PackageRegistryError(
                rc.REGISTRY_INVALID, '%s 必须提供 reason' % target)
        now = _now()
        fields: Dict[str, Any] = {'status': target}
        if target == 'published':
            fields['published_at'] = artifact.get('published_at') or now
        with self.ds.transaction():
            assignments = ', '.join('%s = ?' % key for key in fields)
            self.ds.execute(
                'UPDATE {0} SET {1} WHERE id = ?'.format(TABLE, assignments),
                tuple(fields.values()) + (int(artifact['id']),))
        self._audit('REGISTRY_ARTIFACT_%s' % target.upper(), artifact['id'],
                    actor=actor, extra={'from': current, 'to': target,
                                        'reason': str(reason or '')[:200]})
        return self._load_row(artifact['id'])

    def revoke_artifact(self, artifact_id: Any, *, reason: str,
                        actor: Any = None) -> Dict[str, Any]:
        if not str(reason or '').strip():
            raise PackageRegistryError(
                rc.REGISTRY_INVALID, 'revoked 必须提供 reason')
        artifact = self._load_row(artifact_id)
        if str(artifact.get('status') or '') == 'revoked':
            result = dict(artifact)
            result['already_revoked'] = True
            return result
        impact = self.artifact_dependencies(artifact_id)
        result = self.promote_artifact(
            artifact_id, 'revoked', actor=actor, reason=reason)
        result['impact'] = {
            'dependencies': impact.get('dependencies'),
            'dependents': impact.get('dependents'),
            'deployment_impact': impact.get('deployment_impact'),
        }
        alert = None
        try:
            from tools.lib.package_delivery_ops import map_package_delivery_event
            alert = map_package_delivery_event({
                'event': 'registry_artifact_revoked',
                'package_code': artifact.get('package_code'),
                'detail': 'artifact=%s version=%s reason=%s' % (
                    artifact.get('id'), artifact.get('package_version'),
                    str(reason or '')[:120]),
            })
        except Exception:  # noqa: BLE001 - 告警映射失败不阻断吊销
            alert = None
        result['alert'] = alert
        _emit_registry_event({
            'event': 'registry_revoked',
            'artifact_digest': artifact.get('package_sha256'),
            'outcome': 'revoked',
        })
        self._audit('REGISTRY_ARTIFACT_REVOKE_IMPACT', artifact_id,
                    actor=actor, extra={
                        'dependents_count': len(
                            impact.get('dependents') or []),
                        'reason': str(reason or '')[:200],
                    })
        return result

    def _all_decoded(self) -> List[Dict[str, Any]]:
        rows = self.ds.query(
            'SELECT * FROM {0} ORDER BY id ASC'.format(TABLE))
        return [self._decode(row) for row in rows or ()]

    def artifact_dependents(self, package_code: Any, *,
                            exclude_ids: Any = ()) -> List[Dict[str, Any]]:
        """查询依赖指定 package_code 的制品（where-used 上游，不存第二索引）。"""
        code = str(package_code or '').strip()
        if not code:
            return []
        excluded = {int(item) for item in (exclude_ids or ())}
        dependents: List[Dict[str, Any]] = []
        for item in self._all_decoded():
            if int(item.get('id') or 0) in excluded:
                continue
            metadata = item.get('metadata') or {}
            deps = metadata.get('dependencies') or []
            matched = any(
                str(dep.get('package') or dep.get('package_code') or '').strip()
                == code
                for dep in deps if isinstance(dep, Mapping))
            if matched:
                dependents.append({
                    'id': item.get('id'),
                    'publisher': item.get('publisher'),
                    'namespace': item.get('namespace'),
                    'package_code': item.get('package_code'),
                    'package_version': item.get('package_version'),
                    'status': item.get('status'),
                })
        return dependents

    def artifact_dependencies(self, artifact_id: Any) -> Dict[str, Any]:
        """制品依赖 + 下游制品 + 部署账本影响分析（只读投影）。"""
        artifact = self._load_row(artifact_id)
        metadata = artifact.get('metadata') or {}
        deps = list(metadata.get('dependencies') or [])
        dependents = self.artifact_dependents(
            artifact.get('package_code'), exclude_ids=(artifact.get('id'),))
        deployment_impact: Dict[str, Any] = {'available': False}
        try:
            from meta.services.rule_package_delivery_service import (
                RulePackageDeliveryService)
            deployment_impact = RulePackageDeliveryService(
                self.ds).where_used_package(
                    package_code=artifact.get('package_code'))
        except Exception:  # noqa: BLE001 - 账本投影失败不阻断依赖查询
            deployment_impact = {'available': False}
        return {
            'artifact_id': artifact.get('id'),
            'package_code': artifact.get('package_code'),
            'package_version': artifact.get('package_version'),
            'status': artifact.get('status'),
            'dependencies': deps,
            'dependents': dependents,
            'deployment_impact': deployment_impact,
        }

    def where_used(self, *, package_code: Any = None,
                   component_key: Any = None,
                   tenant_id: Any = None, env: Any = None
                   ) -> Dict[str, Any]:
        """按包/组件分组查询部署账本 where-used（委托账本 owner）。"""
        from meta.services.rule_package_delivery_service import (
            RulePackageDeliveryService)
        return RulePackageDeliveryService(self.ds).where_used_package(
            package_code=package_code, component_key=component_key,
            tenant_id=tenant_id, env=env)

    def upgrade_impact(self, package_code: Any, *,
                       target_version: Any = None,
                       tenant_id: Any = None, env: Any = None
                       ) -> Dict[str, Any]:
        from meta.services.rule_package_delivery_service import (
            RulePackageDeliveryService)
        return RulePackageDeliveryService(self.ds).upgrade_impact(
            package_code, target_version=target_version,
            tenant_id=tenant_id, env=env)

    # --------------------------------------------------------------- 依赖
    def resolve_dependencies(
        self, namespace: Any, package_code: Any, constraint: Any, *,
        publisher: Optional[Any] = None, platform_version: Any = None,
    ) -> Dict[str, Any]:
        """解析依赖图并选最高兼容已发布版本；不可解 fail-closed。"""
        ns = str(namespace or '').strip()
        code = str(package_code or '').strip()
        rows = self.ds.query(
            'SELECT * FROM {0} WHERE namespace = ? AND package_code = ? '
            "AND status = 'published' ORDER BY id ASC".format(TABLE),
            (ns, code))
        if not rows:
            raise PackageRegistryError(
                rc.REGISTRY_DEPENDENCY_UNRESOLVED,
                '无已发布制品: %s/%s' % (ns, code))
        candidates = [dict(row) for row in rows]
        if publisher in (None, ''):
            publishers = {str(row.get('publisher')) for row in candidates}
            if len(publishers) != 1:
                raise PackageRegistryError(
                    rc.REGISTRY_DEPENDENCY_UNRESOLVED,
                    '无法确定 publisher（候选: %s），请显式指定'
                    % ','.join(sorted(publishers)))
            publisher = next(iter(publishers))
        available: List[Dict[str, Any]] = []
        all_rows = self.ds.query(
            'SELECT * FROM {0} WHERE status = ?'.format(TABLE), ('published',))
        for row in all_rows or ():
            item = self._decode(row)
            metadata = item.get('metadata') or {}
            item['dependencies'] = list(metadata.get('dependencies') or [])
            available.append(item)
        root = {
            'publisher': str(publisher),
            'namespace': ns,
            'package_code': '__root__',
            'dependencies': [{
                'package_code': code,
                'publisher': str(publisher),
                'namespace': ns,
                'version_range': constraint,
                'optional': False,
            }],
        }
        result = rc.resolve_dependencies(
            root, available, platform_version=platform_version)
        return {
            'resolved': [dict(item) for item in result['resolved']],
            'install_order': list(result['install_order']),
            'skipped_optional': [dict(item) for item in result['skipped_optional']],
        }


def get_package_registry_service() -> PackageRegistryService:
    return PackageRegistryService()


__all__ = ['PackageRegistryService', 'get_package_registry_service', 'TABLE']
