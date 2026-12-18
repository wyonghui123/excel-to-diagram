# -*- coding: utf-8 -*-
"""费控（expense_claim）共享中心 Adapter（Phase 1：业务单据即请求）。

依据: docs/specs/spec-shared-service-center-object-model-2026-10-31.md §8.7 Phase 1
      docs/specs/spec-finance-expense-control-2026-12-18.md §19 SC-01~SC-10
口径:
  · 单据即请求：报销单进入 audit_pending 时开单（目录项 EXPENSE_AUDIT，task_kind=service_review）；
  · 域动作审批/退回/驳回/撤回/取消等完成 → 回调 close_work 关单（不写报销单状态）；
  · 开单时写回报销单 facet 字段 provider_org_id / catalog_item_id 快照；
  · 不建费控私有队列/SLA/工作项表；SLA 统一落 sla_milestones（subject_type='task'）；
  · 面审动作仍由 expense_service.audit_actions 执行；本 Adapter 使动作前校验合法。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from meta.core.coercion import now_str
from meta.core.domain_repo import (
    dumps_json,
    fetch_one,
    insert_row,
    parse_json,
    table_exists,
    update_row,
)

from meta.services import shared_service_sla_service as sla
from meta.services import shared_service_task_service as task_svc
from meta.services.shared_service_adapter import SharedServiceDomainAdapter
from meta.services.shared_service_catalog_service import (
    get_catalog_item_by_code,
)
from meta.services.shared_service_common import (
    SharedServiceError,
    fail,
    parse_json_value,
)
from meta.services.shared_service_permission_service import project_fields

TABLE_CLAIM = 'expense_claims'
TABLE_FINDING = 'expense_compliance_findings'
DEFAULT_SLA_POLICY = {
    'SLA': {
        'first_response_minutes': 60,
        'first_response_warn_minutes': 10,
        'resolution_minutes': 480,
        'resolution_warn_minutes': 60,
    },
}
ALLOWED_AUDIT_ACTIONS = {
    'approve', 'approve_after_audit', 'return', 'reject', 'audit',
    'short_pay', 'waive_receipt', 'adjust_amount', 'release_hold', 'audit_approve',
}
ACTION_REASON_CODE = {
    'approve': 'approved',
    'approve_after_audit': 'approved',
    'audit': 'approved',
    'audit_approve': 'approved',
    'return': 'returned',
    'reject': 'rejected',
    'short_pay': 'short_paid',
    'waive_receipt': 'receipt_waived',
    'adjust_amount': 'adjusted',
}


class ExpenseClaimSharedServiceAdapter(SharedServiceDomainAdapter):
    DEFAULT_PROJECTION_FIELDS = (
        'claim_no', 'title', 'status', 'org_id', 'provider_org_id',
        'catalog_item_id', 'total_claimed_amount', 'total_approved_amount',
        'net_payable_amount', 'currency_id', 'submitted_at',
    )

    def __init__(self):
        super().__init__('expense_claim')

    # ── 读取与投影 ─────────────────────────────────────────────────────────
    def load_source(self, ds, source_id: Any) -> Optional[Dict[str, Any]]:
        if not table_exists(ds, TABLE_CLAIM):
            return None
        return fetch_one(ds, 'SELECT * FROM %s WHERE id = ?' % TABLE_CLAIM,
                         (int(source_id),), TABLE_CLAIM)

    def _require_source(self, ds, source_id: Any) -> Dict[str, Any]:
        row = self.load_source(ds, source_id)
        if not row:
            fail('expense_claim_not_found', '报销单不存在: %s' % source_id, 404)
        return row

    def resolve_requester_org_id(self, ds, source_id: Any) -> Optional[int]:
        row = self.load_source(ds, source_id)
        if not row or row.get('org_id') in (None, ''):
            return None
        return int(row['org_id'])

    def can_requester_view_source(self, ds, row: Dict[str, Any],
                                  requester_id: Any) -> bool:
        if requester_id in (None, ''):
            return True
        rid = str(requester_id)
        return rid in (
            str(row.get('requester_employee_id') or ''),
            str(row.get('org_id') or ''),
        )

    def resolve_related_context(self, ds, source_id: Any,
                                white_list: Optional[List[str]] = None) -> Dict[str, Any]:
        row = self.load_source(ds, source_id)
        if not row:
            return {'visible': False, 'hidden_reason': 'not_found',
                    'source_type': 'expense_claim'}
        fields = list(white_list or self.DEFAULT_PROJECTION_FIELDS)
        return {
            'visible': True,
            'source_type': 'expense_claim',
            'source_id': source_id,
            'fields': project_fields(row, fields),
        }

    # ── 开单上下文 ─────────────────────────────────────────────────────────
    def _risk_tags(self, ds, claim_id: int) -> List[str]:
        if not table_exists(ds, TABLE_FINDING):
            return []
        try:
            rows = ds.execute(
                'SELECT finding_code FROM %s WHERE claim_id = ? '
                "AND status = 'open' ORDER BY id ASC LIMIT 20" % TABLE_FINDING,
                (int(claim_id),)).fetchall()
            return [str(row[0]) for row in rows if row and row[0]]
        except Exception:  # noqa: BLE001
            return []

    def _resolve_cycle(self, ds, claim_id: int) -> int:
        active = task_svc.find_active_task_for_source(
            ds, 'expense_claim', claim_id, task_kind='service_review')
        if active:
            inputs = parse_json(active.get('inputs'), {}) or {}
            try:
                return int(inputs.get('cycle_no') or 1)
            except (TypeError, ValueError):
                return 1
        return task_svc.count_source_tasks(
            ds, 'expense_claim', claim_id, task_kind='service_review') + 1

    def resolve_open_context(self, ds, claim_id: Any) -> Dict[str, Any]:
        row = self._require_source(ds, claim_id)
        code = self.profile.get('catalog_item_code') or 'EXPENSE_AUDIT'
        catalog_item = get_catalog_item_by_code(ds, code)
        if not catalog_item:
            fail('ssc_catalog_missing', '缺少费用审核目录项: %s' % code, 409)
        if not catalog_item.get('default_queue_id'):
            fail('ssc_catalog_unbound',
                 '目录项 %s 未绑定默认派工队列' % code, 409)
        provider_org = row.get('provider_org_id') or catalog_item.get(
            'default_provider_org_id')
        cycle_no = self._resolve_cycle(ds, int(row['id']))
        sla_policy = parse_json_value(catalog_item.get('sla_policy'), None)
        if not sla_policy:
            sla_policy = dict(DEFAULT_SLA_POLICY)
        return {
            'claim_id': int(row['id']),
            'claim_no': row.get('claim_no'),
            'title': row.get('title') or row.get('claim_no') or (
                '费用报销单 #%s' % row['id']),
            'requester_org_id': int(row.get('org_id') or 0) or None,
            'provider_org_id': int(provider_org) if provider_org not in (None, '') else None,
            'catalog_item': catalog_item,
            'catalog_item_id': catalog_item.get('id'),
            'cycle_no': cycle_no,
            'sla_policy': sla_policy,
            'amount': row.get('net_payable_amount') or row.get('total_claimed_amount'),
            'risk_tags': self._risk_tags(ds, int(row['id'])),
            'title_text': row.get('claim_no') or ('费用报销单 #%s' % row['id']),
            'claim': row,
        }

    # ── 开单 / 关单 ────────────────────────────────────────────────────────
    def on_open(self, ds, source_id: Any, context: Optional[Dict[str, Any]] = None,
                actor: Any = None) -> Dict[str, Any]:
        ctx = context or self.resolve_open_context(ds, source_id)
        catalog_item = ctx.get('catalog_item')
        if not catalog_item:
            fail('ssc_catalog_missing', '缺少费用审核目录项', 409)
        result = task_svc.open_work(
            ds,
            source_type='expense_claim',
            source_id=int(ctx['claim_id']),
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
                'claim_no': ctx.get('claim_no'),
                'cycle_no': int(ctx.get('cycle_no') or 1),
                'amount': ctx.get('amount'),
                'requester_org_id': ctx.get('requester_org_id'),
                'status_at_open': (ctx.get('claim') or {}).get('status'),
            },
            actor=actor,
        )
        resolved_provider = ctx.get('provider_org_id')
        if resolved_provider is None:
            resolved_provider = (result.get('route') or {}).get('provider_org_id')
        if result.get('created'):
            patch: Dict[str, Any] = {}
            claim = ctx.get('claim') or {}
            if claim.get('provider_org_id') in (None, '') and resolved_provider is not None:
                patch['provider_org_id'] = resolved_provider
            if claim.get('catalog_item_id') in (None, '') and catalog_item.get('id') is not None:
                patch['catalog_item_id'] = catalog_item['id']
            if patch:
                patch['updated_at'] = now_str()
                update_row(ds, TABLE_CLAIM, int(ctx['claim_id']), patch)
        result.update({
            'source_type': 'expense_claim',
            'source_id': int(ctx['claim_id']),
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
            source_type='expense_claim',
            source_id=int(source_id),
            outcome=outcome or str(state_action or 'closed'),
            task_id=task_id,
            task_kind='service_review',
            outcome_reason_code=reason_code,
            manual_intervention=manual_intervention,
            actor=actor,
            payload={'state_action': state_action},
        )
        result.update({
            'source_type': 'expense_claim',
            'source_id': int(source_id),
        })
        return result

    # ── 域动作校验与可选扩展 ────────────────────────────────────────────────
    def validate_action(self, ds, source_id: Any, task_id: Any,
                        action_code: str) -> bool:
        row = self._require_source(ds, source_id)
        if str(action_code) not in ALLOWED_AUDIT_ACTIONS:
            fail('ssc_action_not_allowed', '费用审核动作不允许: %s' % action_code, 422)
        if task_id not in (None, ''):
            task = task_svc.get_task(ds, task_id)
            if (task.get('doc_ref_type') != 'expense_claim'
                    or str(task.get('doc_ref_id')) != str(row['id'])):
                fail('ssc_task_source_mismatch', '任务与报销单不匹配', 409)
            if task['status'] in ('done', 'failed', 'cancelled', 'skipped', 'dead'):
                fail('ssc_task_not_active', '任务已结束，不能执行域动作', 409)
        return True

    def reason_code_for_action(self, action_code: str) -> str:
        return ACTION_REASON_CODE.get(str(action_code), str(action_code))

    def on_exception_escalate(self, ds, source_id: Any, request_id: Any = None,
                              payload: Any = None, actor: Any = None) -> Dict[str, Any]:
        self._require_source(ds, source_id)
        row = self.load_source(ds, source_id) or {}
        task = task_svc.find_active_task_for_source(
            ds, 'expense_claim', source_id, task_kind='service_review')
        recorded_event = False
        if task:
            sla.write_event(
                ds, subject_type='task', subject_id=str(task['id']),
                event_type='escalate', actor=actor,
                payload={
                    'reason': 'exception_case',
                    'request_id': request_id,
                    'details': payload or {},
                },
                idempotency_key='ssc:exception:%s:%s' % (
                    source_id, request_id if request_id not in (None, '')
                    else now_str()))
            recorded_event = True
        return {
            'recorded': recorded_event,
            'source_type': 'expense_claim',
            'source_id': int(row.get('id') or source_id),
            'task_id': task['id'] if task else None,
        }

    # ── 质量抽检钩子（Phase 2B）─────────────────────────────────────────────
    def on_quality_issue(self, ds, source_id: Any, *, plan_id: Any = None,
                         inspection_task_id: Any = None,
                         rectification_task_id: Any = None,
                         result_payload: Any = None,
                         actor: Any = None) -> Dict[str, Any]:
        """质检不合格：域侧写 expense_compliance_findings（不直接改报销单状态）。"""
        if not table_exists(ds, TABLE_FINDING):
            return {'recorded': False, 'reason': 'domain_table_missing'}
        row = self.load_source(ds, source_id)
        if not row:
            return {'recorded': False, 'reason': 'source_not_found'}
        claim_id = int(row['id'])
        existing = fetch_one(
            ds,
            "SELECT id FROM %s WHERE claim_id = ? AND finding_code = ? "
            "ORDER BY id DESC LIMIT 1" % TABLE_FINDING,
            (claim_id, 'ssc_quality_fail'), TABLE_FINDING)
        if existing:
            return {'recorded': True, 'reused': True,
                    'finding_id': int(existing['id']), 'claim_id': claim_id}
        payload = dict(result_payload or {})
        failed_points = payload.get('failed_points') or []
        inspector_type = str(payload.get('inspector_type') or 'human')
        source_kind = 'rule' if inspector_type in ('auto', 'rule', 'system') else 'human'
        message = '共享服务质检不通过: %s' % (
            ', '.join(str(item) for item in failed_points) or '详见质检任务')
        finding_id = insert_row(ds, TABLE_FINDING, {
            'claim_id': claim_id,
            'line_id': 0,
            'policy_rule_id': 0,
            'finding_type': 'other',
            'finding_code': 'ssc_quality_fail',
            'severity': 'audit',
            'message': message[:500],
            'source': source_kind,
            'status': 'open',
            'suggested_action': 'none',
            'evidence': dumps_json({
                'plan_id': plan_id,
                'inspection_task_id': inspection_task_id,
                'rectification_task_id': rectification_task_id,
                'failed_points': failed_points,
                'evidence_refs': payload.get('evidence_refs') or [],
                'result': payload.get('result'),
            }),
            'created_at': now_str(),
            'updated_at': now_str(),
        })
        return {'recorded': True, 'finding_id': finding_id,
                'claim_id': claim_id, 'finding_code': 'ssc_quality_fail'}

    def on_rectification_closed(self, ds, source_id: Any, *, plan_id: Any = None,
                                inspection_task_id: Any = None,
                                rectification_task_id: Any = None,
                                resolution: Any = None,
                                actor: Any = None) -> Dict[str, Any]:
        """整改关闭：域侧把对应质检 finding 标为 resolved（不改报销单状态）。"""
        if not table_exists(ds, TABLE_FINDING):
            return {'recorded': False, 'reason': 'domain_table_missing'}
        row = self.load_source(ds, source_id)
        if not row:
            return {'recorded': False, 'reason': 'source_not_found'}
        claim_id = int(row['id'])
        finding = fetch_one(
            ds,
            "SELECT id, status FROM %s WHERE claim_id = ? AND finding_code = ? "
            "ORDER BY id DESC LIMIT 1" % TABLE_FINDING,
            (claim_id, 'ssc_quality_fail'), TABLE_FINDING)
        if not finding:
            return {'recorded': False, 'reason': 'finding_not_found'}
        update_row(ds, TABLE_FINDING, int(finding['id']), {
            'status': 'resolved',
            'resolved_by': str(actor) if actor not in (None, '') else 'ssc',
            'resolved_at': now_str(),
            'resolution_note': ('整改任务 %s 已关闭: %s' % (
                rectification_task_id, resolution or 'rectified'))[:500],
            'updated_at': now_str(),
        })
        return {'recorded': True, 'finding_id': int(finding['id']),
                'claim_id': claim_id, 'status': 'resolved'}


__all__ = ['ExpenseClaimSharedServiceAdapter', 'DEFAULT_SLA_POLICY']
