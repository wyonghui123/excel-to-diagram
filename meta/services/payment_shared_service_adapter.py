# -*- coding: utf-8 -*-
"""费控付款（expense_payment）共享中心 Adapter（Phase 2A 第二个域 Adapter：付款队列）。

依据: docs/specs/spec-shared-service-center-object-model-2026-10-31.md §8.2 / §8.7 Phase 2A
口径:
  · 付款指令进入 pending 时开单（目录项 EXPENSE_PAYMENT，task_kind=service_review）；
  · 付款回执/失败/取消（paid/failed/cancelled）→ 回调 close_work 关单并写 outcome_reason_code；
  · requester 组织复用付款单关联报销单 org_id（不复制第二份请求组织）；
  · 只复用 SSC 内核表/状态机，不新建付款私有队列/SLA/工作项表。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from meta.core.coercion import now_str
from meta.core.domain_repo import fetch_one, parse_json, table_exists, update_row

from meta.services import shared_service_task_service as task_svc
from meta.services.shared_service_adapter import SharedServiceDomainAdapter
from meta.services.shared_service_catalog_service import get_catalog_item_by_code
from meta.services.shared_service_common import fail, parse_json_value
from meta.services.shared_service_permission_service import project_fields

TABLE_PAYMENT = 'expense_payments'
TABLE_CLAIM = 'expense_claims'
DEFAULT_SLA_POLICY = {
    'SLA': {
        'first_response_minutes': 120,
        'first_response_warn_minutes': 15,
        'resolution_minutes': 1440,
        'resolution_warn_minutes': 120,
    },
}
ACTION_REASON_CODE = {
    'receipt': 'paid',
    'paid': 'paid',
    'fail': 'failed',
    'failed': 'failed',
    'cancel': 'cancelled',
    'cancelled': 'cancelled',
}
ALLOWED_ACTIONS = {'receipt', 'export', 'cancel', 'fail'}


class ExpensePaymentSharedServiceAdapter(SharedServiceDomainAdapter):
    DEFAULT_PROJECTION_FIELDS = (
        'payment_no', 'status', 'claim_id', 'payee_type', 'payee_employee_id',
        'card_issuer_party_id', 'payment_amount', 'currency_id', 'paid_at',
        'payment_reference', 'provider_org_id', 'catalog_item_id',
    )

    def __init__(self):
        super().__init__('expense_payment')

    # ── 读取与投影 ─────────────────────────────────────────────────────────
    def load_source(self, ds, source_id: Any) -> Optional[Dict[str, Any]]:
        if not table_exists(ds, TABLE_PAYMENT):
            return None
        return fetch_one(ds, 'SELECT * FROM %s WHERE id = ?' % TABLE_PAYMENT,
                         (int(source_id),), TABLE_PAYMENT)

    def _require_source(self, ds, source_id: Any) -> Dict[str, Any]:
        row = self.load_source(ds, source_id)
        if not row:
            fail('expense_payment_not_found', '付款指令不存在: %s' % source_id, 404)
        return row

    def _load_claim(self, ds, payment: Dict[str, Any]) -> Dict[str, Any]:
        claim_id = payment.get('claim_id')
        if claim_id in (None, '') or int(claim_id) <= 0:
            return {}
        if not table_exists(ds, TABLE_CLAIM):
            return {}
        return fetch_one(ds, 'SELECT * FROM %s WHERE id = ?' % TABLE_CLAIM,
                         (int(claim_id),), TABLE_CLAIM) or {}

    def resolve_requester_org_id(self, ds, source_id: Any) -> Optional[int]:
        payment = self.load_source(ds, source_id)
        if not payment:
            return None
        claim = self._load_claim(ds, payment)
        org_id = claim.get('org_id')
        return int(org_id) if org_id not in (None, '') else None

    def resolve_related_context(self, ds, source_id: Any,
                                white_list: Optional[List[str]] = None) -> Dict[str, Any]:
        row = self.load_source(ds, source_id)
        if not row:
            return {'visible': False, 'hidden_reason': 'not_found',
                    'source_type': 'expense_payment'}
        fields = list(white_list or self.DEFAULT_PROJECTION_FIELDS)
        return {
            'visible': True,
            'source_type': 'expense_payment',
            'source_id': source_id,
            'fields': project_fields(row, fields),
        }

    # ── 开单上下文 ─────────────────────────────────────────────────────────
    def _resolve_cycle(self, ds, payment_id: int) -> int:
        active = task_svc.find_active_task_for_source(
            ds, 'expense_payment', payment_id, task_kind='service_review')
        if active:
            inputs = parse_json(active.get('inputs'), {}) or {}
            try:
                return int(inputs.get('cycle_no') or 1)
            except (TypeError, ValueError):
                return 1
        return task_svc.count_source_tasks(
            ds, 'expense_payment', payment_id, task_kind='service_review') + 1

    def resolve_open_context(self, ds, source_id: Any) -> Dict[str, Any]:
        row = self._require_source(ds, source_id)
        code = self.profile.get('catalog_item_code') or 'EXPENSE_PAYMENT'
        catalog_item = get_catalog_item_by_code(ds, code)
        if not catalog_item:
            fail('ssc_catalog_missing', '缺少付款处理目录项: %s' % code, 409)
        if not catalog_item.get('default_queue_id'):
            fail('ssc_catalog_unbound', '目录项 %s 未绑定默认派工队列' % code, 409)
        claim = self._load_claim(ds, row)
        requester_org = claim.get('org_id')
        provider_org = row.get('provider_org_id') or catalog_item.get(
            'default_provider_org_id')
        sla_policy = parse_json_value(catalog_item.get('sla_policy'), None)
        if not sla_policy:
            sla_policy = dict(DEFAULT_SLA_POLICY)
        return {
            'payment_id': int(row['id']),
            'payment_no': row.get('payment_no'),
            'title': row.get('payment_no') or ('付款指令 #%s' % row['id']),
            'requester_org_id': (
                int(requester_org) if requester_org not in (None, '') else None),
            'provider_org_id': (
                int(provider_org) if provider_org not in (None, '') else None),
            'catalog_item': catalog_item,
            'catalog_item_id': catalog_item.get('id'),
            'cycle_no': self._resolve_cycle(ds, int(row['id'])),
            'sla_policy': sla_policy,
            'amount': row.get('payment_amount'),
            'risk_tags': [],
            'title_text': row.get('payment_no') or ('付款指令 #%s' % row['id']),
            'payment': row,
            'claim': claim,
        }

    # ── 开单 / 关单 ────────────────────────────────────────────────────────
    def on_open(self, ds, source_id: Any, context: Optional[Dict[str, Any]] = None,
                actor: Any = None) -> Dict[str, Any]:
        ctx = context or self.resolve_open_context(ds, source_id)
        catalog_item = ctx.get('catalog_item')
        if not catalog_item:
            fail('ssc_catalog_missing', '缺少付款处理目录项', 409)
        payment = ctx.get('payment') or self._require_source(ds, source_id)
        result = task_svc.open_work(
            ds,
            source_type='expense_payment',
            source_id=int(ctx['payment_id']),
            catalog_item=catalog_item,
            requester_org_id=ctx.get('requester_org_id'),
            provider_org_id=ctx.get('provider_org_id'),
            title=ctx.get('title_text') or ctx.get('title'),
            cycle_no=int(ctx.get('cycle_no') or 1),
            task_kind='service_review',
            amount=ctx.get('amount'),
            risk_tags=ctx.get('risk_tags') or [],
            sla_policy=ctx.get('sla_policy'),
            inputs={
                'payment_no': ctx.get('payment_no'),
                'claim_id': payment.get('claim_id'),
                'payee_type': payment.get('payee_type'),
                'payment_amount': ctx.get('amount'),
                'cycle_no': int(ctx.get('cycle_no') or 1),
                'requester_org_id': ctx.get('requester_org_id'),
                'status_at_open': payment.get('status'),
            },
            actor=actor,
        )
        resolved_provider = ctx.get('provider_org_id')
        if resolved_provider is None:
            resolved_provider = (result.get('route') or {}).get('provider_org_id')
        if result.get('created'):
            patch: Dict[str, Any] = {}
            if payment.get('provider_org_id') in (None, '') and resolved_provider is not None:
                patch['provider_org_id'] = resolved_provider
            if payment.get('catalog_item_id') in (None, '') and catalog_item.get('id') is not None:
                patch['catalog_item_id'] = catalog_item['id']
            if patch:
                patch['updated_at'] = now_str()
                update_row(ds, TABLE_PAYMENT, int(ctx['payment_id']), patch)
        result.update({
            'source_type': 'expense_payment',
            'source_id': int(ctx['payment_id']),
            'outcome': 'opened',
            'cycle_no': int(ctx.get('cycle_no') or 1),
            'provider_org_id': resolved_provider,
            'catalog_item_id': catalog_item.get('id'),
        })
        return result

    def on_close(self, ds, source_id: Any, *, outcome: Optional[str] = None,
                 outcome_reason_code: Optional[str] = None,
                 task_id: Any = None, manual_intervention: Optional[bool] = True,
                 actor: Any = None, state_action: Optional[str] = None) -> Dict[str, Any]:
        reason_code = outcome_reason_code or ACTION_REASON_CODE.get(
            str(state_action or ''), str(outcome or 'closed'))
        result = task_svc.close_work(
            ds,
            source_type='expense_payment',
            source_id=int(source_id),
            outcome=outcome or str(state_action or 'closed'),
            task_id=task_id,
            task_kind='service_review',
            outcome_reason_code=reason_code,
            manual_intervention=manual_intervention,
            actor=actor,
            payload={'state_action': state_action},
        )
        result.update({'source_type': 'expense_payment', 'source_id': int(source_id)})
        return result

    # ── 域动作校验 ─────────────────────────────────────────────────────────
    def validate_action(self, ds, source_id: Any, task_id: Any,
                        action_code: str) -> bool:
        row = self._require_source(ds, source_id)
        if str(action_code) not in ALLOWED_ACTIONS:
            fail('ssc_action_not_allowed', '付款动作不允许: %s' % action_code, 422)
        if task_id not in (None, ''):
            task = task_svc.get_task(ds, task_id)
            if (task.get('doc_ref_type') != 'expense_payment'
                    or str(task.get('doc_ref_id')) != str(row['id'])):
                fail('ssc_task_source_mismatch', '任务与付款指令不匹配', 409)
            if task['status'] in ('done', 'failed', 'cancelled', 'skipped', 'dead'):
                fail('ssc_task_not_active', '任务已结束，不能执行域动作', 409)
        return True


__all__ = ['ExpensePaymentSharedServiceAdapter', 'DEFAULT_SLA_POLICY']
