# -*- coding: utf-8 -*-
"""L23 B 执行编排与引用解析（23.4/23.5/23.6）。

边界：
  · 控制面只持久化不可变 ExecutionRef（``governance_execution_refs`` + 目标/
    变更冻结列），不存 manifest/rows/密钥 payload；
  · 服务端解析器按 resolver_type 从既有内容源解析（package_registry 制品
    storage_uri JSON / seed_manifest_batches 批次 / flag_snapshot 引用 /
    config_baseline 文件），解析摘要不一致 fail-closed；
  · 执行统一走 ``EffectAdapter``（显式白名单注册），事实写既有账本；
  · 旧 execution_payload 仅兼容过渡（由调用方 flag 保护并写审计）。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

from meta.core import effect_contract as ec
from meta.core import change_control_contract as cc
from meta.core.effect_adapter_registry import (
    EffectAdapterRegistry,
    get_registry,
)
from meta.core.change_control_contract import ChangeControlError

REFS_TABLE = 'governance_execution_refs'


def _text(value: Any) -> str:
    return str(value or '').strip()


def _meta_db():
    from meta.core.datasource import get_data_source
    from meta.core.db_path import get_meta_db_path
    return get_data_source('sqlite', database=get_meta_db_path())


def parse_ref_json(raw: Any) -> Optional[Dict[str, Any]]:
    """解析库中 execution_ref_json（空返回 None；坏 JSON fail-closed）。"""
    if raw in (None, ''):
        return None
    if isinstance(raw, Mapping):
        return dict(raw)
    try:
        value = json.loads(str(raw))
    except (TypeError, ValueError) as exc:
        raise ec.EffectContractError(
            ec.EFFECT_INVALID, 'execution_ref_json 非法 JSON') from exc
    if not isinstance(value, Mapping):
        raise ec.EffectContractError(
            ec.EFFECT_INVALID, 'execution_ref_json 必须为对象')
    return dict(value)


def build_ref_for_content(
    effect_kind: Any,
    content: Any,
    *,
    tenant_id: Any,
    env: Any,
    resolver_type: Any,
    resolver_ref: Any,
    resource_key: Optional[Any] = None,
    snapshot_ref: Optional[Any] = None,
    plan_hash: Optional[Any] = None,
    metadata: Optional[Mapping[str, Any]] = None,
    manifest_sha256: Optional[Any] = None,
) -> Dict[str, Any]:
    """由不可变内容构建 ExecutionRef（metadata 固化内容摘要，防篡改）。"""
    meta = dict(metadata or {})
    meta['content_sha256'] = ec.compute_content_digest(content)
    if manifest_sha256:
        meta['manifest_sha256'] = str(manifest_sha256)
    key = _text(resource_key)
    if not key:
        key = ec.effect_resource_key(
            tenant_id=tenant_id, env=env, effect_kind=effect_kind,
            target_identity='%s:%s' % (resolver_type, resolver_ref))
    return ec.build_execution_ref(
        effect_kind, key, resolver_type, resolver_ref,
        tenant_id=tenant_id, env=env, snapshot_ref=snapshot_ref,
        plan_hash=plan_hash, metadata=meta)


def _parse_flag_ref(resolver_ref: Any) -> Tuple[str, str]:
    raw = _text(resolver_ref)
    if not raw:
        raise ec.EffectContractError(
            ec.EFFECT_REF_UNRESOLVED, 'flag resolver_ref 不能为空')
    if '=' in raw:
        name, state = raw.split('=', 1)
    else:
        name, state = raw, 'clear'
    name = _text(name)
    state = _text(state).lower() or 'clear'
    from meta.core import release_train_contract as rt
    try:
        validated = rt.validate_feature_flag(
            name, None if state == 'clear' else state)
    except rt.ReleaseTrainError as exc:
        raise ec.EffectContractError(ec.EFFECT_INVALID, exc.message) from exc
    return validated['flag_name'], state


def _resolve_content(ds, ref: Mapping[str, Any],
                     effect_kind: Optional[str] = None) -> Dict[str, Any]:
    """默认服务端 resolver：返回 {content, content_sha256, manifest_sha256?}。"""
    rtype = _text(ref.get('resolver_type'))
    rref = _text(ref.get('resolver_ref'))
    if rtype == 'flag_snapshot':
        flag_name, state = _parse_flag_ref(rref)
        content = {'flag_name': flag_name, 'state': state}
        return {
            'content': content,
            'content_sha256': ec.compute_content_digest(content),
        }
    if rtype == 'seed_manifest_batch':
        from meta.services.master_data_seed_service import (
            MasterDataSeedService, MasterDataSeedError)
        try:
            batch = MasterDataSeedService(ds).get_manifest_batch(rref)
        except MasterDataSeedError as exc:
            raise ec.EffectContractError(
                ec.EFFECT_REF_UNRESOLVED, '种子批次不可解析: %s' % exc.message
            ) from exc
        if int(batch.get('tenant_id') or 0) != int(ref.get('tenant_id') or 0):
            raise ec.EffectContractError(
                ec.EFFECT_REF_TENANT_MISMATCH, '种子批次租户与引用不一致')
        if _text(batch.get('env')) != _text(ref.get('env')):
            raise ec.EffectContractError(
                ec.EFFECT_REF_TENANT_MISMATCH, '种子批次环境与引用不一致')
        computed = ec.compute_content_digest(batch.get('content') or {})
        if computed != _text(batch.get('content_digest')):
            raise ec.EffectContractError(
                ec.EFFECT_REF_DIGEST_MISMATCH, '种子批次内容摘要损坏')
        return {
            'content': batch.get('content') or {},
            'content_sha256': computed,
            'manifest_sha256': _text(batch.get('manifest_sha256')),
        }
    if rtype in ('package_registry', 'config_baseline'):
        if rtype == 'package_registry':
            from meta.services.package_registry_service import (
                PackageRegistryService)
            artifact_raw = rref[9:] if rref.startswith('artifact:') else rref
            try:
                artifact = PackageRegistryService(ds).get_artifact(
                    int(artifact_raw))
            except Exception as exc:  # noqa: BLE001 - 解析失败 fail-closed
                raise ec.EffectContractError(
                    ec.EFFECT_REF_UNRESOLVED,
                    'registry 制品不可解析: %s'
                    % (getattr(exc, 'message', None) or exc)) from exc
            if _text(artifact.get('status')) not in (
                    'verified', 'published'):
                raise ec.EffectContractError(
                    ec.EFFECT_REF_UNRESOLVED,
                    'registry 制品状态不可执行: %s' % artifact.get('status'))
            raw_path = _text(artifact.get('storage_uri'))
            if not raw_path:
                raise ec.EffectContractError(
                    ec.EFFECT_REF_UNRESOLVED,
                    'registry 制品缺少 storage_uri（manifest 内容源）')
            manifest_sha = _text(artifact.get('manifest_sha256')) or None
            content = _read_json_file(raw_path)
            if not isinstance(content, Mapping):
                raise ec.EffectContractError(
                    ec.EFFECT_REF_UNRESOLVED, 'registry manifest 内容必须为对象')
            return {
                'content': dict(content),
                'content_sha256': ec.compute_content_digest(content),
                'manifest_sha256': manifest_sha,
            }
        raw_path = rref[5:] if rref.startswith('file:') else rref
        content = _read_json_file(raw_path)
        if not isinstance(content, Mapping):
            raise ec.EffectContractError(
                ec.EFFECT_REF_UNRESOLVED, 'config baseline 内容必须为对象')
        return {
            'content': dict(content),
            'content_sha256': ec.compute_content_digest(content),
        }
    raise ec.EffectContractError(
        ec.EFFECT_REF_UNRESOLVED,
        'resolver_type 暂无可执行解析器: %s' % rtype)


def _read_json_file(path_text: str) -> Any:
    try:
        path = Path(path_text)
        if not path.exists() or not path.is_file():
            raise ec.EffectContractError(
                ec.EFFECT_REF_UNRESOLVED, '内容源文件不存在: %s' % path_text)
        return json.loads(path.read_text(encoding='utf-8'))
    except ec.EffectContractError:
        raise
    except Exception as exc:  # noqa: BLE001 - 读取失败 fail-closed
        raise ec.EffectContractError(
            ec.EFFECT_REF_UNRESOLVED,
            '内容源读取失败: %s' % (str(exc)[:200],)) from exc


_DEFAULT_REGISTRY_READY = False


def ensure_default_adapters(registry: Optional[EffectAdapterRegistry] = None
                            ) -> EffectAdapterRegistry:
    """确保首批 adapter 已显式注册（幂等；不覆盖调用方预注册实现）。"""
    global _DEFAULT_REGISTRY_READY
    target = registry or get_registry()
    if registry is None and _DEFAULT_REGISTRY_READY:
        return target
    from meta.services.effect_adapters import default_adapters
    for adapter in default_adapters():
        if not target.has(adapter.kind):
            target.register(adapter)
    if registry is None:
        _DEFAULT_REGISTRY_READY = True
    return target


class EffectExecutionService:
    """ExecutionRef 持久化、解析、adapter 执行/补偿编排。"""

    def __init__(self, data_source=None, *, registry=None,
                 content_resolver=None):
        self._ds = data_source
        self._registry = registry
        self._resolve_fn = content_resolver

    @property
    def ds(self):
        if self._ds is None:
            self._ds = _meta_db()
        return self._ds

    def registry(self) -> EffectAdapterRegistry:
        if self._registry is not None:
            ensure_default_adapters(self._registry)
            return self._registry
        return ensure_default_adapters()

    # ----------------------------------------------------------- persistence
    def ref_row(self, ref: Mapping[str, Any], *, change_id: Any,
                target_id: Optional[Any], now: str) -> Dict[str, Any]:
        validated = ec.validate_execution_ref(ref)
        return {
            'ref_code': validated['ref_code'],
            'change_request_id': int(change_id),
            'target_id': int(target_id) if target_id is not None else None,
            'effect_kind': validated['effect_kind'],
            'tenant_id': int(validated['tenant_id']),
            'env': validated['env'],
            'resolver_type': validated['resolver_type'],
            'resolver_ref': validated['resolver_ref'],
            'content_digest': validated['content_digest'],
            'plan_hash': validated.get('plan_hash'),
            'snapshot_ref': validated.get('snapshot_ref'),
            'schema_version': validated['schema_version'],
            'metadata_json': json.dumps(
                validated.get('metadata_json') or {}, ensure_ascii=False,
                sort_keys=True),
            'execution_ref_json': json.dumps(
                validated, ensure_ascii=False, sort_keys=True),
            'created_at': now,
        }

    def insert_ref_rows(self, rows: List[Mapping[str, Any]]) -> None:
        for row in rows:
            existing = self.ds.query(
                'SELECT id FROM {0} WHERE ref_code = ?'.format(REFS_TABLE),
                (row['ref_code'],))
            if existing:
                continue
            self.ds.insert(REFS_TABLE, dict(row))

    def refs_for_change(self, change_id: Any) -> List[Dict[str, Any]]:
        rows = self.ds.query(
            'SELECT * FROM {0} WHERE change_request_id = ? ORDER BY id ASC'
            .format(REFS_TABLE), (int(change_id),))
        result = []
        for row in rows or ():
            item = dict(row)
            item['execution_ref'] = parse_ref_json(
                item.get('execution_ref_json'))
            result.append(item)
        return result

    def ref_for_target(self, change_id: Any, target_id: Any
                       ) -> Optional[Dict[str, Any]]:
        rows = self.ds.query(
            'SELECT * FROM {0} WHERE change_request_id = ? AND target_id = ? '
            'ORDER BY id DESC LIMIT 1'.format(REFS_TABLE),
            (int(change_id), int(target_id)))
        if rows:
            item = dict(rows[0])
            item['execution_ref'] = parse_ref_json(
                item.get('execution_ref_json'))
            return item
        return None

    # ------------------------------------------------------------- execution
    def _prepare(self, change: Mapping[str, Any], target: Mapping[str, Any],
                 ref_raw: Any, *, actor: Any,
                 extra: Optional[Mapping[str, Any]] = None
                 ) -> Dict[str, Any]:
        ref = ec.validate_execution_ref(
            ref_raw,
            expected_tenant_id=int(target.get('tenant_id')
                                   or change.get('tenant_id') or 0),
            expected_env=str(target.get('env') or change.get('env') or 'default'))
        if ref['effect_kind'] != _text(change.get('change_type')):
            raise ec.EffectContractError(
                ec.EFFECT_KIND_UNSUPPORTED,
                'execution_ref.effect_kind=%s 与变更类型=%s 不一致'
                % (ref['effect_kind'], change.get('change_type')))
        ref_plan = _text(ref.get('plan_hash'))
        change_plan = _text(change.get('plan_hash'))
        adapter = self.registry().get(ref['effect_kind'])
        resolve_fn = self._resolve_fn or (
            lambda r, kind=None: _resolve_content(self.ds, r, kind))
        context: Dict[str, Any] = {
            'ds': self.ds,
            'actor': actor if isinstance(actor, Mapping) else {
                'id': _text(actor) or _text(change.get('requested_by'))
                or 'system', 'type': 'user'},
            'change': dict(change),
            'target': dict(target),
            'ref': ref,
            'plan_hash': change_plan or ref_plan,
            'resolve_content': resolve_fn,
        }
        context.update(dict(extra or {}))
        resolved = adapter.resolve(ref, context)
        meta = ref.get('metadata_json') or {}
        expected_digest = _text(meta.get('content_sha256'))
        if expected_digest:
            actual = _text(
                resolved.get('content_sha256')
                if isinstance(resolved, Mapping)
                and resolved.get('content_sha256')
                else ec.compute_content_digest(resolved.get('content')))
            if actual != expected_digest:
                raise ec.EffectContractError(
                    ec.EFFECT_REF_DIGEST_MISMATCH,
                    '解析内容摘要与执行引用不一致: %s != %s'
                    % (actual[:12], expected_digest[:12]))
        expected_manifest = _text(meta.get('manifest_sha256'))
        if expected_manifest and isinstance(resolved, Mapping):
            actual_manifest = _text(resolved.get('manifest_sha256'))
            if actual_manifest and actual_manifest != expected_manifest:
                raise ec.EffectContractError(
                    ec.EFFECT_REF_DIGEST_MISMATCH,
                    'manifest 摘要与执行引用不一致')
        context['resolved'] = resolved
        return {'ref': ref, 'adapter': adapter, 'context': context}

    def execute(self, change: Mapping[str, Any], target: Mapping[str, Any],
                ref_raw: Any, *, actor: Any,
                extra: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
        prep = self._prepare(change, target, ref_raw, actor=actor, extra=extra)
        ref = prep['ref']
        adapter = prep['adapter']
        context = prep['context']
        intent = {'change': dict(change), 'target': dict(target)}
        plan = ec.validate_plan(adapter.plan(intent, context['resolved'], context))
        context['plan'] = plan
        adapter.validate(plan, context)
        applied = adapter.apply(plan, context)
        receipt_raw = (
            applied.get('receipt') if isinstance(applied, Mapping)
            and 'receipt' in applied else applied)
        receipt = ec.validate_receipt(receipt_raw)
        context['receipt'] = receipt
        outcome = (
            dict(applied.get('outcome') or {})
            if isinstance(applied, Mapping) else {})
        if receipt.get('status') != 'applied':
            return {
                'status': 'failed',
                'receipt': receipt,
                'outcome': outcome,
                'plan': plan,
            }
        verified = adapter.verify(plan, receipt, context)
        if not verified.get('ok'):
            failed = dict(receipt)
            failed['status'] = 'failed'
            if verified.get('error_code'):
                failed['error_code'] = verified.get('error_code')
            failed = ec.validate_receipt(failed)
            outcome['status'] = 'failed'
            outcome.setdefault('error_code', failed.get('error_code'))
            return {
                'status': 'failed',
                'receipt': failed,
                'outcome': outcome,
                'plan': plan,
            }
        verified_receipt = ec.validate_receipt(
            verified.get('receipt') or receipt)
        outcome['status'] = 'applied'
        return {
            'status': 'applied',
            'receipt': verified_receipt,
            'outcome': outcome,
            'plan': plan,
        }

    def compensate(self, change: Mapping[str, Any], target: Mapping[str, Any],
                   ref_raw: Any, receipt: Mapping[str, Any], *, actor: Any,
                   extra: Optional[Mapping[str, Any]] = None
                   ) -> Dict[str, Any]:
        prep = self._prepare(change, target, ref_raw, actor=actor, extra=extra)
        adapter = prep['adapter']
        context = prep['context']
        context['receipt'] = dict(receipt or {})
        result = adapter.compensate({}, receipt, context)
        receipt_raw = (
            result.get('receipt') if isinstance(result, Mapping)
            and 'receipt' in result else result)
        comp_receipt = ec.validate_receipt(receipt_raw)
        outcome = (
            dict(result.get('outcome') or {})
            if isinstance(result, Mapping) else {})
        status = _text(outcome.get('status') or comp_receipt.get('status'))
        mapped = 'compensated'
        if receipt.get('status') in ec.RECEIPT_STATUSES \
                and status == 'restore_required':
            mapped = 'restore_required'
        elif status in ('compensation_failed', 'failed'):
            mapped = 'compensation_failed'
        if status == 'compensated':
            mapped = 'compensated'
        outcome['status'] = mapped
        return {
            'status': mapped,
            'receipt': comp_receipt,
            'outcome': outcome,
        }


__all__ = [
    'REFS_TABLE',
    'EffectExecutionService',
    'build_ref_for_content',
    'ensure_default_adapters',
    'parse_ref_json',
]
