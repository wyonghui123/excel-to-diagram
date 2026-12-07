# -*- coding: utf-8 -*-
"""Gig 承接（HCM P2）。

依据: docs/specs/spec-hcm-person-qualification-mobility-outsourcing-2026-12-05.md
      §10（gig_assignment）、§13 P2、C8；研究报告 §21.3 修正 6。

口径:
  · 承接只认**已发布**机会；名额以 ``gig_assignments`` 的 active 行实时统计，
    不在机会表落计数器（避免第二真源）。
  · 承接前按机会要求评估候选人：资质缺失默认阻断（``force=True`` 可放行并
    留痕在事件里）；技能只影响匹配分，不作为硬门槛。
  · 状态机：``active → completed / cancelled``；重复完成 / 取消幂等。
  · 状态变更只写事件，调用方负责提交事务。
"""
import uuid
from datetime import datetime
from typing import Any, Dict, Optional

from meta.core.event_names import (
    GIG_ASSIGNMENT_ASSIGNED,
    GIG_ASSIGNMENT_CANCELLED,
    GIG_ASSIGNMENT_COMPLETED,
)
from meta.core.event_outbox import (
    PublisherContract,
    build_dedupe_key,
    enqueue_event,
)
from meta.core.tenant_context import current_tenant_id
from meta.services.external_worker_account_service import (
    _tenant_scoped_execute,
    _tenant_scoped_query,
)
from meta.services.internal_opportunity_service import (
    evaluate_candidate,
    get_opportunity,
)

TABLE = 'gig_assignments'
EVENT_APP_ID = 'platform'
EVENT_ENTITY = 'gig_assignment'


class GigAssignmentError(ValueError):
    """Gig 承接校验失败（带机器可读 code）。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _now() -> str:
    return datetime.now().isoformat(timespec='seconds')


def _emit(ds, event_name: str, entity_id: int, payload: Dict[str, Any],
          fingerprint: Any) -> None:
    enqueue_event(
        ds,
        PublisherContract(
            app_id=EVENT_APP_ID,
            name=event_name,
            entity=EVENT_ENTITY,
            trigger='event',
        ),
        entity_id=entity_id,
        payload=payload,
        transaction_id='%s:%s' % (event_name, entity_id),
        dedupe_key=build_dedupe_key(
            event_name, EVENT_ENTITY, entity_id, fingerprint),
    )


def _load(data_source, assignment_id: int) -> Optional[Dict[str, Any]]:
    rows = _tenant_scoped_query(
        data_source, 'SELECT * FROM gig_assignments WHERE id = ?',
        [assignment_id], TABLE)
    return rows[0] if rows else None


def _count_active(data_source, opportunity_id: int) -> int:
    rows = _tenant_scoped_query(
        data_source,
        "SELECT COUNT(*) AS cnt FROM gig_assignments "
        "WHERE opportunity_id = ? AND status = 'active'",
        [opportunity_id], TABLE)
    return int(rows[0]['cnt']) if rows else 0


def _find_active(data_source, opportunity_id: int,
                 assignee_party_id: int) -> Optional[Dict[str, Any]]:
    rows = _tenant_scoped_query(
        data_source,
        "SELECT * FROM gig_assignments "
        "WHERE opportunity_id = ? AND assignee_party_id = ? AND status = 'active'",
        [opportunity_id, assignee_party_id], TABLE)
    return rows[0] if rows else None


def assign_gig(
        data_source, *,
        opportunity_id: int,
        assignee_party_id: int,
        assignee_ref_id: Optional[int] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        remark: Optional[str] = None,
        force: bool = False,
        assignment_no: Optional[str] = None,
        tenant_id: Optional[int] = None,
        created_by: str = 'system') -> Dict[str, Any]:
    """承接内部机会（active）。重复承接同一机会幂等返回。"""
    opportunity = get_opportunity(data_source, opportunity_id)
    if opportunity is None:
        raise GigAssignmentError(
            'opportunity_not_found', '内部机会不存在: %s' % opportunity_id)
    if opportunity.get('status') != 'published':
        raise GigAssignmentError(
            'opportunity_not_published', '只有已发布机会可以承接，当前状态: %s'
            % opportunity.get('status'))
    if not assignee_party_id:
        raise GigAssignmentError('assignee_required', '必须指定承接人')

    existing = _find_active(data_source, opportunity_id, assignee_party_id)
    if existing is not None:
        return {
            'assignment_id': existing.get('id'),
            'assignment_no': existing.get('assignment_no'),
            'opportunity_id': opportunity_id,
            'assignee_party_id': assignee_party_id,
            'status': existing.get('status'),
            'match_score': existing.get('match_score'),
            'changed': False,
        }

    slots = int(opportunity.get('slots') or 1)
    if _count_active(data_source, opportunity_id) >= slots:
        raise GigAssignmentError(
            'opportunity_full', '机会名额已满（%d/%d）'
            % (_count_active(data_source, opportunity_id), slots))

    evaluation = evaluate_candidate(data_source, opportunity, assignee_party_id)
    missing_quals = evaluation['missing_qualification_codes']
    if missing_quals and not force:
        raise GigAssignmentError(
            'qualification_not_met',
            '承接人缺少有效资质: %s' % ', '.join(missing_quals))

    tenant = tenant_id or current_tenant_id()
    no = assignment_no or 'GIG-%s' % uuid.uuid4().hex[:10]
    now = _now()
    start = start_date or opportunity.get('start_date')
    end = end_date or opportunity.get('end_date')

    cursor = _tenant_scoped_execute(
        data_source,
        'INSERT INTO gig_assignments (tenant_id, assignment_no, opportunity_id, '
        'assignee_party_id, assignee_ref_id, match_score, status, start_date, '
        'end_date, remark, created_by, created_at, updated_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        [tenant, no, opportunity_id, assignee_party_id, assignee_ref_id,
         evaluation['match_score'], 'active', start, end, remark, created_by,
         now, now],
        TABLE)
    assignment_id = cursor.lastrowid

    _emit(data_source, GIG_ASSIGNMENT_ASSIGNED, assignment_id, {
        'assignment_id': assignment_id,
        'assignment_no': no,
        'opportunity_id': opportunity_id,
        'opportunity_no': opportunity.get('opportunity_no'),
        'assignee_party_id': assignee_party_id,
        'assignee_ref_id': assignee_ref_id,
        'match_score': evaluation['match_score'],
        'missing_qualification_codes': missing_quals,
        'forced': bool(missing_quals and force),
        'status': 'active',
    }, no)

    return {
        'assignment_id': assignment_id,
        'assignment_no': no,
        'opportunity_id': opportunity_id,
        'assignee_party_id': assignee_party_id,
        'status': 'active',
        'match_score': evaluation['match_score'],
        'changed': True,
    }


def _transition(data_source, assignment: Dict[str, Any], *,
                from_status: str, to_status: str,
                timestamp_column: str, remark: Optional[str],
                actor: str) -> None:
    now = _now()
    cursor = _tenant_scoped_execute(
        data_source,
        'UPDATE gig_assignments SET status = ?, %s = ?, '
        'remark = COALESCE(?, remark), updated_by = ?, updated_at = ? '
        'WHERE id = ? AND tenant_id = ? AND status = ?'
        % timestamp_column,
        [to_status, now, remark, actor, now, assignment.get('id'),
         assignment.get('tenant_id') or 1, from_status],
        TABLE)
    if cursor.rowcount != 1:
        raise GigAssignmentError(
            'state_conflict', '承接状态已被其他操作变更，请重试')


def complete_gig(
        data_source, assignment_id: int, *,
        remark: Optional[str] = None,
        actor: str = 'system') -> Dict[str, Any]:
    """完成承接：active → completed（重复完成幂等）。"""
    assignment = _load(data_source, assignment_id)
    if assignment is None:
        raise GigAssignmentError(
            'assignment_not_found', '承接记录不存在: %s' % assignment_id)
    status = assignment.get('status')
    if status == 'completed':
        return {'assignment_id': assignment_id, 'status': status,
                'changed': False}
    if status != 'active':
        raise GigAssignmentError(
            'assignment_not_active', '只有进行中承接可以完成，当前状态: %s'
            % status)

    _transition(data_source, assignment,
                from_status='active', to_status='completed',
                timestamp_column='completed_at', remark=remark, actor=actor)
    _emit(data_source, GIG_ASSIGNMENT_COMPLETED, assignment_id, {
        'assignment_id': assignment_id,
        'assignment_no': assignment.get('assignment_no'),
        'opportunity_id': assignment.get('opportunity_id'),
        'assignee_party_id': assignment.get('assignee_party_id'),
    }, 'completed')
    return {'assignment_id': assignment_id, 'status': 'completed',
            'changed': True}


def cancel_gig(
        data_source, assignment_id: int, *,
        remark: Optional[str] = None,
        actor: str = 'system') -> Dict[str, Any]:
    """取消承接：active → cancelled（重复取消幂等）。"""
    assignment = _load(data_source, assignment_id)
    if assignment is None:
        raise GigAssignmentError(
            'assignment_not_found', '承接记录不存在: %s' % assignment_id)
    status = assignment.get('status')
    if status == 'cancelled':
        return {'assignment_id': assignment_id, 'status': status,
                'changed': False}
    if status != 'active':
        raise GigAssignmentError(
            'assignment_not_active', '只有进行中承接可以取消，当前状态: %s'
            % status)

    _transition(data_source, assignment,
                from_status='active', to_status='cancelled',
                timestamp_column='cancelled_at', remark=remark, actor=actor)
    _emit(data_source, GIG_ASSIGNMENT_CANCELLED, assignment_id, {
        'assignment_id': assignment_id,
        'assignment_no': assignment.get('assignment_no'),
        'opportunity_id': assignment.get('opportunity_id'),
        'assignee_party_id': assignment.get('assignee_party_id'),
    }, 'cancelled')
    return {'assignment_id': assignment_id, 'status': 'cancelled',
            'changed': True}