# -*- coding: utf-8 -*-
"""L23 B 首批 EffectAdapter（package / seed / feature_flag）。

边界（spec-governance-agent-native-execution §5.1/§5.2/23.5/23.6）：
  · 只做效果适配：resolve → plan → validate → apply → verify → compensate/restore；
  · 执行事实仍写既有账本（package_deployments / seed_deployments /
    extension_package_installations / feature_flag_overrides），不建第二账本；
  · 适配器无状态（DB/actor/change/target 从 context 注入），可被
    ``effect_adapter_registry`` 显式注册；未注册/不支持类型 fail-closed。
"""
from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional

from meta.core import effect_contract as ec
from meta.core.change_control_contract import ChangeControlError
from meta.core import change_control_contract as cc


def _text(value: Any) -> str:
    return str(value or '').strip()


def _actor(context: Mapping[str, Any]) -> str:
    actor = context.get('actor') or {}
    if isinstance(actor, Mapping):
        return _text(actor.get('id') or actor.get('username')) or 'system'
    return _text(actor) or 'system'


def _receipt(context: Mapping[str, Any], ref: Mapping[str, Any], *,
             status: str, ledger_ref: Optional[str] = None,
             error_code: Optional[str] = None,
             evidence_uri: Optional[str] = None,
             attempt: int = 1) -> Dict[str, Any]:
    change = context.get('change') or {}
    target = context.get('target') or {}
    plan_hash = _text(
        ref.get('plan_hash') or change.get('plan_hash')
        or context.get('plan_hash') or '')
    adapter_kind = _text(ref.get('effect_kind')) or 'unknown'
    idem = None
    if len(plan_hash) == 64:
        try:
            idem = ec.effect_idempotency_key(
                change.get('id') or change.get('change_code') or 'change',
                target.get('id') or 'target',
                context.get('step_id') or '0',
                plan_hash, adapter_kind, '1.0')
        except ec.EffectContractError:
            idem = None
    receipt = {
        'receipt_id': 'rcpt:%s:%s:%s' % (
            change.get('change_code') or change.get('id') or 'change',
            target.get('id') or target.get('tenant_id') or 'target',
            attempt),
        'execution_ref': _text(ref.get('ref_code')) or 'unknown',
        'step_ref': (
            str(context.get('step_id'))
            if context.get('step_id') is not None else None),
        'status': status,
        'ledger_ref': ledger_ref,
        'evidence_uri': evidence_uri,
        'error_code': error_code,
        'started_at': context.get('started_at'),
        'finished_at': context.get('finished_at'),
        'attempt': int(attempt or 1),
        'idempotency_key': idem,
    }
    return receipt


def _split_ledger_ref(ledger_ref: Any) -> tuple:
    text = _text(ledger_ref)
    if ':' not in text:
        return text, None
    kind, value = text.split(':', 1)
    try:
        return kind, int(value)
    except (TypeError, ValueError):
        return kind, value


class _BaseAdapter:
    kind = ''
    contract_version = '1.0'
    reversible = True
    compensatable = True
    snapshot_required = False
    supports_verify = True
    supports_reconcile = True
    supports_canary = True
    requires_approval_action = 'config-apply'
    compensation_action = 'config-revert'
    blast_radius = 'tenant'

    def capability(self) -> Dict[str, Any]:
        return {
            'kind': self.kind,
            'contract_version': self.contract_version,
            'reversible': self.reversible,
            'compensatable': self.compensatable,
            'snapshot_required': self.snapshot_required,
            'supports_verify': self.supports_verify,
            'supports_reconcile': self.supports_reconcile,
            'supports_canary': self.supports_canary,
            'requires_approval_action': self.requires_approval_action,
            'compensation_action': self.compensation_action,
            'blast_radius': self.blast_radius,
            'retry_classes': ['idempotent_retry', 'reconcile_first'],
        }

    def resolve(self, ref: Mapping[str, Any],
                context: Mapping[str, Any]) -> Mapping[str, Any]:
        return context['resolve_content'](ref, self.kind)

    def validate(self, plan: Mapping[str, Any],
                 context: Mapping[str, Any]) -> Mapping[str, Any]:
        ref = context.get('ref') or {}
        target = plan.get('target') or {}
        change = context.get('change') or {}
        if int(target.get('tenant_id')) != int(ref.get('tenant_id')):
            raise ec.EffectContractError(
                ec.EFFECT_REF_TENANT_MISMATCH, 'plan 目标租户与引用不一致')
        if str(target.get('env')) != str(ref.get('env')):
            raise ec.EffectContractError(
                ec.EFFECT_REF_TENANT_MISMATCH, 'plan 目标环境与引用不一致')
        if str(plan.get('effect_kind')) != str(change.get('change_type')):
            raise ec.EffectContractError(
                ec.EFFECT_INVALID, 'plan effect_kind 与变更类型不一致')
        return {'ok': True}

    def restore(self, plan: Mapping[str, Any], receipt: Mapping[str, Any],
                snapshot_ref: str, context: Mapping[str, Any]
                ) -> Mapping[str, Any]:
        return {
            'receipt': _receipt(
                context, context.get('ref') or {},
                status='restore_required',
                ledger_ref=receipt.get('ledger_ref'),
                error_code=ec.EFFECT_COMPENSATION_UNAVAILABLE,
                attempt=int(receipt.get('attempt') or 1) + 1),
            'outcome': {'status': 'restore_required',
                        'error_code': ec.EFFECT_COMPENSATION_UNAVAILABLE},
        }

    def reconcile(self, execution_ref: Mapping[str, Any],
                  context: Mapping[str, Any]) -> Optional[Mapping[str, Any]]:
        return None

    # -- shared helpers ----------------------------------------------------
    def _plan_common(self, resolved: Mapping[str, Any], context: Mapping[str, Any],
                     plan_hash: str, actions: List[str],
                     preconditions: Optional[List[str]] = None
                     ) -> Dict[str, Any]:
        target = context.get('target') or {}
        change = context.get('change') or {}
        return {
            'plan_hash': plan_hash,
            'effect_kind': self.kind,
            'target': {
                'tenant_id': int(target.get('tenant_id')
                                 or change.get('tenant_id') or 0),
                'env': str(target.get('env') or change.get('env') or 'default'),
                'ring_code': target.get('ring_code'),
            },
            'preconditions': list(preconditions or ()),
            'actions_summary': list(actions),
            'risk_level': str(change.get('risk_level') or 'low'),
            'requires_approval': True,
            'reversible': bool(self.reversible),
            'compensatable': bool(self.compensatable),
            'policy_version': None,
        }


class PackageEffectAdapter(_BaseAdapter):
    """配置包/扩展包/配置应用适配：委托 RulePackageDeliveryService。"""

    compensation_action = 'config-revert'

    def __init__(self, kind: str):
        self.kind = kind
        if kind == 'extension_package':
            self.requires_approval_action = 'package-install'
        else:
            self.requires_approval_action = 'config-apply'

    def plan(self, intent: Mapping[str, Any], resolved: Mapping[str, Any],
             context: Mapping[str, Any]) -> Mapping[str, Any]:
        ds = context['ds']
        target = context.get('target') or {}
        manifest = resolved.get('content')
        if not isinstance(manifest, Mapping):
            raise ec.EffectContractError(
                ec.EFFECT_REF_UNRESOLVED, 'package resolver 未解析到 manifest')
        from meta.services.rule_package_delivery_service import (
            RulePackageDeliveryService)
        plan = RulePackageDeliveryService(ds).plan_import(
            manifest,
            tenant_id=int(target.get('tenant_id')
                          or context['ref']['tenant_id']),
            env=str(target.get('env') or context['ref']['env']))
        domain_hash = _text(plan.get('plan_hash'))
        ref = context.get('ref') or {}
        expected = _text(ref.get('plan_hash'))
        if expected and domain_hash and domain_hash != expected:
            raise ChangeControlError(
                cc.CHANGE_PLAN_MISMATCH,
                '解析计划 plan_hash 漂移: ref=%s plan=%s'
                % (expected[:12], domain_hash[:12]))
        actions = ['package_import:%s@%s' % (
            plan.get('package_code') or manifest.get('package_code'),
            plan.get('version') or manifest.get('version'))]
        return self._plan_common(resolved, context, domain_hash, actions)

    def apply(self, plan: Mapping[str, Any], context: Mapping[str, Any]
              ) -> Mapping[str, Any]:
        ds = context['ds']
        ref = context.get('ref') or {}
        resolved = context['resolved']
        manifest = resolved.get('content')
        target = context.get('target') or {}
        change = context.get('change') or {}
        tenant_id = int(target.get('tenant_id') or ref.get('tenant_id') or 0)
        env = str(target.get('env') or ref.get('env') or 'default')
        actor = _actor(context)
        artifact_ref = context.get('artifact_ref')
        if artifact_ref in (None, ''):
            resolver_ref = _text(ref.get('resolver_ref'))
            artifact_ref = resolver_ref if resolver_ref.isdigit() else None
        from meta.services.rule_package_delivery_service import (
            RulePackageDeliveryService)
        result = RulePackageDeliveryService(ds).apply_import(
            manifest, tenant_id=tenant_id, env=env,
            operator=actor, user_id=actor, user_name=actor,
            change_code=change.get('change_code'),
            artifact_ref=artifact_ref,
            code_release_id=context.get('code_release_id') or None)
        ledger = result.get('ledger') or {}
        installation = result.get('installation') or {}
        ledger_status = _text(ledger.get('status'))
        status = 'applied' if ledger_status == 'applied' else 'failed'
        ledger_ref = (
            'package_deployment:%s' % ledger.get('id')
            if ledger.get('id') is not None else None)
        receipt = _receipt(
            context, ref, status=status, ledger_ref=ledger_ref,
            error_code=(None if status == 'applied'
                        else 'PACKAGE_DEPLOY_FAILED'),
            attempt=int(context.get('attempt') or 1))
        outcome: Dict[str, Any] = {
            'status': status,
            'result_ref': ledger_ref or '',
        }
        if ledger.get('id') is not None:
            outcome['package_deployment_id'] = ledger.get('id')
        if installation.get('id') is not None:
            outcome['installation_id'] = installation.get('id')
        if status != 'applied':
            outcome['error_code'] = 'PACKAGE_DEPLOY_FAILED'
            outcome['error_summary'] = (
                'package ledger status=%s' % (ledger_status or 'unknown'))
        return {'receipt': receipt, 'outcome': outcome,
                'ledger': ledger, 'installation': installation}

    def verify(self, plan: Mapping[str, Any], receipt: Mapping[str, Any],
               context: Mapping[str, Any]) -> Mapping[str, Any]:
        ds = context['ds']
        kind, ledger_id = _split_ledger_ref(receipt.get('ledger_ref'))
        if kind != 'package_deployment' or ledger_id is None:
            return {'ok': False, 'status': 'failed',
                    'error_code': 'PACKAGE_LEDGER_NOT_FOUND'}
        from meta.services.rule_package_delivery_service import (
            RulePackageDeliveryService)
        ledger = RulePackageDeliveryService(ds).get_deployment(ledger_id)
        if ledger is None or _text(ledger.get('status')) not in (
                'applied', 'partial'):
            return {'ok': False, 'status': 'failed',
                    'error_code': 'PACKAGE_LEDGER_STATUS_INVALID'}
        updated = dict(receipt)
        updated['status'] = 'verified'
        return {'ok': True, 'status': 'verified', 'receipt': updated}

    def compensate(self, plan: Mapping[str, Any], receipt: Mapping[str, Any],
                   context: Mapping[str, Any]) -> Mapping[str, Any]:
        ds = context['ds']
        ref = context.get('ref') or {}
        target = context.get('target') or {}
        change = context.get('change') or {}
        tenant_id = int(target.get('tenant_id') or ref.get('tenant_id') or 0)
        actor = _actor(context)
        status_kind, ledger_id = _split_ledger_ref(receipt.get('ledger_ref'))
        if status_kind != 'package_deployment' or ledger_id is None:
            raise ec.EffectContractError(
                ec.EFFECT_COMPENSATION_UNAVAILABLE,
                '缺少可补偿的 package_deployment 账本引用')
        from meta.services.rule_package_delivery_service import (
            RulePackageDeliveryService)
        delivery = RulePackageDeliveryService(ds)
        ledger = delivery.get_deployment(ledger_id)
        if ledger is None:
            raise ec.EffectContractError(
                ec.EFFECT_COMPENSATION_UNAVAILABLE, '包部署账本不存在')
        installation_id = context.get('installation_id')
        if installation_id is None:
            installations = delivery.list_installations(
                tenant_id=tenant_id)
            match = [item for item in installations
                     if item.get('source_deployment_id') == ledger_id]
            if match:
                installation_id = match[0].get('id')
        if installation_id is None:
            raise ec.EffectContractError(
                ec.EFFECT_COMPENSATION_UNAVAILABLE,
                '包部署无安装态/基线快照，不可自动补偿')
        result = delivery.uninstall_installation(
            installation_id, tenant_id=tenant_id,
            operator=actor, user_id=actor, user_name=actor,
            change_code=context.get('compensation_change_code')
            or change.get('change_code'))
        ledger_after = result.get('ledger') or {}
        comp_status = 'compensated' if result.get('uninstalled') else 'failed'
        comp_receipt = _receipt(
            context, ref, status=comp_status,
            ledger_ref='uninstall:%s' % installation_id,
            error_code=(None if comp_status == 'compensated'
                        else ec.EFFECT_COMPENSATION_UNAVAILABLE),
            attempt=int(receipt.get('attempt') or 1) + 1)
        outcome = {
            'status': comp_status,
            'result_ref': comp_receipt.get('ledger_ref'),
            'package_deployment_id': ledger.get('id'),
            'installation_id': installation_id,
        }
        if ledger_after.get('id') is not None:
            outcome['package_deployment_id'] = ledger_after.get('id')
        if comp_status != 'compensated':
            outcome['error_code'] = ec.EFFECT_COMPENSATION_UNAVAILABLE
            outcome['error_summary'] = 'uninstall did not take effect'
        return {'receipt': comp_receipt, 'outcome': outcome,
                'ledger': ledger_after, 'installation': result.get('installation')}


class SeedEffectAdapter(_BaseAdapter):
    """主数据种子适配：委托 MasterDataSeedService + seed_manifest_batches。"""

    kind = 'seed'
    requires_approval_action = 'seed-apply'
    compensation_action = 'config-revert'

    def plan(self, intent: Mapping[str, Any], resolved: Mapping[str, Any],
             context: Mapping[str, Any]) -> Mapping[str, Any]:
        ds = context['ds']
        target = context.get('target') or {}
        content = resolved.get('content') or {}
        manifest = content.get('manifest')
        rows = content.get('rows') or []
        if not isinstance(manifest, Mapping):
            raise ec.EffectContractError(
                ec.EFFECT_REF_UNRESOLVED, 'seed resolver 未解析到 manifest/rows')
        from meta.services.master_data_seed_service import (
            MasterDataSeedService)
        plan = MasterDataSeedService(ds).plan_import(
            manifest, rows,
            tenant_id=int(target.get('tenant_id')
                          or context['ref']['tenant_id']),
            env=str(target.get('env') or context['ref']['env']))
        domain_hash = _text(plan.get('plan_hash'))
        ref = context.get('ref') or {}
        expected = _text(ref.get('plan_hash'))
        if expected and domain_hash and domain_hash != expected:
            raise ChangeControlError(
                cc.CHANGE_PLAN_MISMATCH,
                '种子解析计划 plan_hash 漂移: ref=%s plan=%s'
                % (expected[:12], domain_hash[:12]))
        actions = ['seed_import:%s@%s rows=%s' % (
            plan.get('seed_code'), plan.get('version'), len(rows))]
        return self._plan_common(resolved, context, domain_hash, actions)

    def apply(self, plan: Mapping[str, Any], context: Mapping[str, Any]
              ) -> Mapping[str, Any]:
        ds = context['ds']
        ref = context.get('ref') or {}
        resolved = context['resolved']
        content = resolved.get('content') or {}
        manifest = content.get('manifest')
        rows = content.get('rows') or []
        target = context.get('target') or {}
        change = context.get('change') or {}
        tenant_id = int(target.get('tenant_id') or ref.get('tenant_id') or 0)
        env = str(target.get('env') or ref.get('env') or 'default')
        actor = _actor(context)
        from meta.services.master_data_seed_service import (
            MasterDataSeedService)
        result = MasterDataSeedService(ds).apply_import(
            manifest, rows, tenant_id=tenant_id, env=env,
            operator=actor, user_id=actor, user_name=actor,
            change_code=change.get('change_code'),
            approval_ref=context.get('approval_ref'))
        ledger = result.get('ledger') or {}
        ledger_status = _text(ledger.get('status'))
        status = 'applied' if ledger_status == 'applied' else 'failed'
        ledger_ref = (
            'seed_deployment:%s' % ledger.get('id')
            if ledger.get('id') is not None else None)
        receipt = _receipt(
            context, ref, status=status, ledger_ref=ledger_ref,
            error_code=(None if status == 'applied'
                        else 'SEED_DEPLOY_FAILED'),
            attempt=int(context.get('attempt') or 1))
        outcome: Dict[str, Any] = {'status': status, 'result_ref': ledger_ref or ''}
        if ledger.get('id') is not None:
            outcome['seed_deployment_id'] = ledger.get('id')
        if status != 'applied':
            outcome['error_code'] = 'SEED_DEPLOY_FAILED'
            outcome['error_summary'] = (
                'seed ledger status=%s' % (ledger_status or 'unknown'))
        return {'receipt': receipt, 'outcome': outcome, 'ledger': ledger}

    def verify(self, plan: Mapping[str, Any], receipt: Mapping[str, Any],
               context: Mapping[str, Any]) -> Mapping[str, Any]:
        ds = context['ds']
        kind, ledger_id = _split_ledger_ref(receipt.get('ledger_ref'))
        if kind != 'seed_deployment' or ledger_id is None:
            return {'ok': False, 'status': 'failed',
                    'error_code': 'SEED_LEDGER_NOT_FOUND'}
        from meta.services.master_data_seed_service import (
            MasterDataSeedService)
        ledger = MasterDataSeedService(ds).get_deployment(ledger_id)
        if ledger is None or _text(ledger.get('status')) not in (
                'applied', 'partial'):
            return {'ok': False, 'status': 'failed',
                    'error_code': 'SEED_LEDGER_STATUS_INVALID'}
        updated = dict(receipt)
        updated['status'] = 'verified'
        return {'ok': True, 'status': 'verified', 'receipt': updated}

    def compensate(self, plan: Mapping[str, Any], receipt: Mapping[str, Any],
                   context: Mapping[str, Any]) -> Mapping[str, Any]:
        ds = context['ds']
        ref = context.get('ref') or {}
        target = context.get('target') or {}
        resolved = context['resolved']
        content = resolved.get('content') or {}
        manifest = content.get('manifest')
        tenant_id = int(target.get('tenant_id') or ref.get('tenant_id') or 0)
        actor = _actor(context)
        kind, ledger_id = _split_ledger_ref(receipt.get('ledger_ref'))
        if kind != 'seed_deployment' or ledger_id is None:
            raise ec.EffectContractError(
                ec.EFFECT_COMPENSATION_UNAVAILABLE,
                '缺少可补偿的 seed_deployment 账本引用')
        from meta.services.master_data_seed_service import (
            MasterDataSeedService, MasterDataSeedError)
        try:
            result = MasterDataSeedService(ds).compensate_deployment(
                ledger_id, manifest, tenant_id=tenant_id,
                user_id=actor, user_name=actor)
        except MasterDataSeedError as exc:
            raise ec.EffectContractError(
                ec.EFFECT_COMPENSATION_UNAVAILABLE,
                '种子补偿不可用: %s' % exc.message) from exc
        comp_receipt = _receipt(
            context, ref, status='compensated',
            ledger_ref='seed_deployment:%s' % ledger_id,
            attempt=int(receipt.get('attempt') or 1) + 1)
        outcome = {
            'status': 'compensated',
            'result_ref': comp_receipt.get('ledger_ref'),
            'seed_deployment_id': ledger_id,
        }
        return {'receipt': comp_receipt, 'outcome': outcome,
                'ledger': result.get('ledger')}


class FeatureFlagEffectAdapter(_BaseAdapter):
    """发布列车 feature flag 适配：委托 ReleaseFlagService。

    resolver_ref 编码 ``<flag_name>=<on|off|clear>``（只存引用，不存配置载荷）；
    snapshot_ref 编码 ``flag_state:<on|off|clear>`` 作为补偿基线。
    """

    kind = 'feature_flag'
    requires_approval_action = 'config-apply'
    compensation_action = 'config-revert'

    def plan(self, intent: Mapping[str, Any], resolved: Mapping[str, Any],
             context: Mapping[str, Any]) -> Mapping[str, Any]:
        content = resolved.get('content') or {}
        flag_name = _text(content.get('flag_name'))
        state = _text(content.get('state')) or 'clear'
        if not flag_name:
            raise ec.EffectContractError(
                ec.EFFECT_REF_UNRESOLVED, 'flag resolver 未解析到 flag_name')
        from meta.core import release_train_contract as rt
        try:
            validated = rt.validate_feature_flag(
                flag_name, None if state == 'clear' else state)
        except rt.ReleaseTrainError as exc:
            raise ec.EffectContractError(ec.EFFECT_INVALID, exc.message) from exc
        name = validated['flag_name']
        from meta.core import effect_contract as contract
        # plan_hash 为变更级不可变计划摘要（跨目标一致，目标绑定由 ref 校验）
        plan_hash = contract.compute_content_digest({
            'effect_kind': 'feature_flag',
            'flag_name': name,
            'state': state,
        })
        ref = context.get('ref') or {}
        expected = _text(ref.get('plan_hash'))
        if expected and plan_hash != expected:
            raise ChangeControlError(
                cc.CHANGE_PLAN_MISMATCH,
                'flag 计划 plan_hash 漂移: ref=%s plan=%s'
                % (expected[:12], plan_hash[:12]))
        actions = ['flag_set:%s=%s' % (name, state)]
        return self._plan_common(resolved, context, plan_hash, actions)

    def apply(self, plan: Mapping[str, Any], context: Mapping[str, Any]
              ) -> Mapping[str, Any]:
        ds = context['ds']
        ref = context.get('ref') or {}
        resolved = context['resolved']
        content = resolved.get('content') or {}
        flag_name = _text(content.get('flag_name'))
        state = _text(content.get('state')) or 'clear'
        actor = _actor(context)
        from meta.services.release_flag_service import ReleaseFlagService
        service = ReleaseFlagService(ds)
        before = service.get_override(flag_name)
        if state == 'clear':
            result = service.clear_override(flag_name)
            ledger_ref = 'feature_flag:%s:clear' % flag_name
        else:
            result = service.set_override(
                flag_name, state, updated_by=actor,
                reason='change:%s' % _text(
                    (context.get('change') or {}).get('change_code')))
            record = result.get('record') or {}
            ledger_ref = (
                'feature_flag_overrides:%s' % record.get('id')
                if record.get('id') is not None
                else 'feature_flag:%s:%s' % (flag_name, state))
        receipt = _receipt(
            context, ref, status='applied', ledger_ref=ledger_ref,
            attempt=int(context.get('attempt') or 1))
        outcome = {
            'status': 'applied',
            'result_ref': ledger_ref,
            'before_state': (before or {}).get('state') or 'clear',
        }
        return {'receipt': receipt, 'outcome': outcome, 'domain': result}

    def verify(self, plan: Mapping[str, Any], receipt: Mapping[str, Any],
               context: Mapping[str, Any]) -> Mapping[str, Any]:
        ds = context['ds']
        resolved = context['resolved']
        content = resolved.get('content') or {}
        flag_name = _text(content.get('flag_name'))
        expected = _text(content.get('state')) or 'clear'
        from meta.services.release_flag_service import ReleaseFlagService
        current = ReleaseFlagService(ds).get_override(flag_name)
        actual = _text((current or {}).get('state')) or 'clear'
        if actual != expected:
            return {'ok': False, 'status': 'failed',
                    'error_code': 'FLAG_VERIFY_MISMATCH'}
        updated = dict(receipt)
        updated['status'] = 'verified'
        return {'ok': True, 'status': 'verified', 'receipt': updated}

    def compensate(self, plan: Mapping[str, Any], receipt: Mapping[str, Any],
                   context: Mapping[str, Any]) -> Mapping[str, Any]:
        ds = context['ds']
        ref = context.get('ref') or {}
        resolved = context['resolved']
        content = resolved.get('content') or {}
        flag_name = _text(content.get('flag_name'))
        snapshot = _text(ref.get('snapshot_ref'))
        baseline = 'clear'
        if snapshot.startswith('flag_state:'):
            baseline = snapshot.split(':', 1)[1] or 'clear'
        actor = _actor(context)
        from meta.services.release_flag_service import ReleaseFlagService
        service = ReleaseFlagService(ds)
        if baseline == 'clear':
            service.clear_override(flag_name)
            ledger_ref = 'feature_flag:%s:clear' % flag_name
        else:
            result = service.set_override(
                flag_name, baseline, updated_by=actor,
                reason='compensate:%s' % _text(
                    (context.get('change') or {}).get('change_code')))
            record = result.get('record') or {}
            ledger_ref = (
                'feature_flag_overrides:%s' % record.get('id')
                if record.get('id') is not None
                else 'feature_flag:%s:%s' % (flag_name, baseline))
        comp_receipt = _receipt(
            context, ref, status='compensated', ledger_ref=ledger_ref,
            attempt=int(receipt.get('attempt') or 1) + 1)
        outcome = {
            'status': 'compensated',
            'result_ref': ledger_ref,
            'restored_state': baseline,
        }
        return {'receipt': comp_receipt, 'outcome': outcome}


def default_adapters() -> List[Any]:
    """首批 adapter 实例（显式白名单；调用方注册到 EffectAdapterRegistry）。"""
    return [
        PackageEffectAdapter('extension_package'),
        PackageEffectAdapter('config_package'),
        PackageEffectAdapter('config_apply'),
        SeedEffectAdapter(),
        FeatureFlagEffectAdapter(),
    ]


__all__ = [
    'PackageEffectAdapter',
    'SeedEffectAdapter',
    'FeatureFlagEffectAdapter',
    'default_adapters',
]
