# -*- coding: utf-8 -*-
"""Offer 服务（B2 招聘 ATS）。

依据 docs/specs/spec-hcm-recruiting-b2-2026-12-13.md：
  · §2.6 / §2.7 Offer 与 offer_revisions 字段、状态机（submit / approve /
    reject / revise / accept / decline / withdraw / expire）；
  · §3.2 服务契约：issue_offer（DRAFT + 首版快照 + 软编制校验）、submit_offer、
    revise_offer（append-only 修订链 + 回 PENDING_APPROVAL 重审）、accept_offer
    （编制硬校验 + CAS + hire() + 回填 hire_employee_id）、decline_offer /
    withdraw_offer / expire_offers；
  · §12.6 事务边界 B/C/D：accept 的 CAS / hire / 回填同一事务；revise 全链同一事务。

风格约定（test_service_style_guard 基线 0）：本模块不写原生写 SQL，全部写路径
走 DataStore.insert / update / update_with_version 与 apply_state。
"""
from __future__ import annotations

import json
from datetime import date
from typing import Any, Dict, Iterable, List, Optional

from meta.core.action_kernel import failure_from_exception, success
from meta.core.change_event_emitter import ChangeEventEmitter
from meta.core.state_action import apply_state
from meta.services.recruiting_service import (
    APPLICATION_TABLE,
    _allocate_number,
    _load,
    _must_load,
    _now,
    _optional_int,
    _optional_str,
    _record_id,
    _tenant_scoped_one,
    _tenant_scoped_rows,
    project_application_stage,
)

OFFER_TABLE = 'offers'
REVISION_TABLE = 'offer_revisions'
CANDIDATE_TABLE = 'candidates'

#: 进快照的 Offer 业务列（§2.6.1 快照字段集）
SNAPSHOT_FIELDS = (
    'position_id', 'org_unit_id', 'employment_type', 'probation_months',
    'proposed_start_date', 'base_salary', 'currency_id', 'expires_on',
    'template_code', 'legal_entity_id',
)
#: revise 允许变更的字段（业务列 + 不进表的 variables）
REVISION_FIELDS = SNAPSHOT_FIELDS + ('variables',)

#: 计为「在途 Offer」的状态（编制占用口径，§3.2 accept_offer）
#: [D14-04 2026-12-15] 仅 ISSUED：ACCEPTED Offer 的 hire() 已生成 assignment，
#: 在 count_position_occupancy 里已计为在岗占用，再计入此处会双重计数。
INFLIGHT_STATUSES = ('ISSUED',)


# ---------------------------------------------------------------------------
# 1) 内部辅助
# ---------------------------------------------------------------------------

def _emit(ds, event_type: str, record_id: int, changes: Dict[str, Any]) -> None:
    """写 change_events（fail-open：事件失败不得回滚业务）。"""
    try:
        ChangeEventEmitter(ds, 'offer').emit(record_id, event_type, changes)
    except Exception:  # noqa: BLE001
        pass


def _snapshot(offer: Dict[str, Any], extra: Optional[Dict[str, Any]] = None) -> str:
    """构造修订快照 JSON（仅业务列 + 可选 variables）。"""
    data = {key: (offer or {}).get(key) for key in SNAPSHOT_FIELDS}
    for key, value in (extra or {}).items():
        if key in SNAPSHOT_FIELDS or key == 'variables':
            data[key] = value
    return json.dumps(data, ensure_ascii=False, sort_keys=True)


def _next_revision_no(ds, offer_id: int) -> int:
    row = _tenant_scoped_one(ds, 'SELECT MAX(revision_no) AS no FROM offer_revisions WHERE offer_id = ?',
               (int(offer_id),))
    return int((row or {}).get('no') or 0) + 1


def _insert_revision(ds, offer_id: int, revision_no: int, snapshot_json: str,
                     change_reason: str,
                     approval_instance_id: Optional[str] = None) -> int:
    return ds.insert(REVISION_TABLE, {
        'offer_id': int(offer_id),
        'revision_no': int(revision_no),
        'snapshot_json': snapshot_json,
        'change_reason': change_reason,
        'approval_instance_id': approval_instance_id,
        'created_at': _now(),
    })


def _create_task(ds, offer_id: int, actor: str) -> Optional[str]:
    from meta.services.approval_task_service import ApprovalTaskService
    return ApprovalTaskService(ds).create_task(
        'offer', int(offer_id), actor=str(actor or ''))


def _count_inflight_offers(ds, position_id: int,
                           exclude_offer_id: Optional[int] = None) -> int:
    placeholders = ', '.join('?' for _ in INFLIGHT_STATUSES)
    sql = ('SELECT COUNT(*) AS n FROM offers WHERE position_id = ? '
           'AND status IN (%s)' % placeholders)
    params: List[Any] = [int(position_id)] + list(INFLIGHT_STATUSES)
    if exclude_offer_id is not None:
        sql += ' AND id <> ?'
        params.append(int(exclude_offer_id))
    row = _tenant_scoped_one(ds, sql, tuple(params))
    return int((row or {}).get('n') or 0)


def _offer_admission(ds, offer: Dict[str, Any], *, mode: str, delta: int = 1) -> Dict[str, Any]:
    """五校验点的 Offer 口径：按岗位容量 + 占用（含在途 Offer）判超编。

    ``mode='warn'`` 仅供 issue_offer 软告警；``mode='block'`` 供 accept_offer
    硬拦截（§0 D3），block 模式下平台异常一律上抛（fail-closed）。
    """
    position_id = offer.get('position_id')
    if not position_id:
        return {'ok': True, 'skipped': 'no_position'}
    org_unit_id = offer.get('org_unit_id')
    if org_unit_id in (None, ''):
        return {'ok': True, 'skipped': 'no_org_unit'}
    as_of = str(offer.get('proposed_start_date') or date.today().isoformat())[:10]
    try:
        from meta.services.headcount_check_service import (
            admission_check, count_position_occupancy, resolve_position_capacity)
        capacity = resolve_position_capacity(ds, int(position_id), as_of_date=as_of)
        if capacity.get('allow_overlap'):
            occupied = 0
        else:
            occupied = count_position_occupancy(
                ds, int(position_id), as_of_date=as_of)['occupied']
        return admission_check(
            ds, checkpoint='offer', org_id=int(org_unit_id),
            position=str(int(position_id)), delta=max(int(delta or 1), 1),
            as_of_date=as_of, mode=mode,
            budgeted_fte=capacity.get('capacity'), occupied_override=occupied)
    except Exception as error:  # noqa: BLE001
        if mode == 'block':
            raise
        return {'ok': False, 'error': str(error)}


def _ensure_person(ds, candidate: Dict[str, Any]) -> int:
    """候选人 → persons（parties.party_type='person'）建档；按 candidate_no 幂等。"""
    code = candidate.get('candidate_no') or 'CAND-%s' % candidate.get('id')
    rows = _tenant_scoped_rows(ds, 'SELECT id FROM parties WHERE code = ? AND party_type = ?',
                 (code, 'person'))
    if rows:
        return int(rows[0]['id'])
    name = candidate.get('name') or ('Candidate %s' % code)
    return int(ds.insert('parties', {
        'code': code,
        'name': name,
        'party_type': 'person',
        'status': 'active',
    }))


# ---------------------------------------------------------------------------
# 2) issue_offer —— 创建 Offer（DRAFT + 首版快照 + 软编制校验，§3.2）
# ---------------------------------------------------------------------------

def issue_offer(ds, *, application_id: int, base_salary: Any = None,
                currency_id: Any = None, proposed_start_date: Any = None,
                probation_months: Any = 3, expires_on: Any = None,
                employment_type: Optional[str] = None,
                actor: str = '', offer_no: Optional[str] = None,
                **extra: Any) -> Dict[str, Any]:
    """创建 Offer（DRAFT），事务外取号。

    调用方若已开启事务，须自行在开事务前取号并传 ``offer_no``
    （NumberSequenceEngine 硬约束，见 document_number_service 头部说明）。
    """
    application = _must_load(ds, APPLICATION_TABLE, int(application_id),
                             'APPLICATION_NOT_FOUND')
    if application.get('stage') in ('REJECTED', 'WITHDRAWN'):
        raise ValueError('APPLICATION_CLOSED')
    if _tenant_scoped_one(ds, 'SELECT id FROM offers WHERE application_id = ?',
            (int(application_id),)):
        raise ValueError('RECRUITING_OFFER_DUPLICATE')

    if base_salary in (None, ''):
        raise ValueError('BASE_SALARY_REQUIRED')
    if currency_id in (None, ''):
        raise ValueError('CURRENCY_REQUIRED')
    if not proposed_start_date:
        raise ValueError('PROPOSED_START_DATE_REQUIRED')
    if not expires_on:
        raise ValueError('EXPIRES_ON_REQUIRED')

    now = _now()
    payload: Dict[str, Any] = dict(extra or {})
    payload.update({
        'application_id': int(application_id),
        'candidate_id': int(application['candidate_id']),
        'position_id': int(payload.get('position_id') or application.get('position_id')
                           or 0) or None,
        'org_unit_id': int(payload.get('org_unit_id') or application.get('org_unit_id')
                           or 0) or None,
        'legal_entity_id': payload.get('legal_entity_id'),
        'employment_type': employment_type or payload.get('employment_type') or 'full_time',
        'probation_months': int(probation_months or 3),
        'proposed_start_date': str(proposed_start_date)[:10],
        'base_salary': float(base_salary),
        'currency_id': int(currency_id),
        'status': 'DRAFT',
        'current_revision_no': 1,
        'expires_on': str(expires_on)[:10],
        'responded_via': 'OFFLINE',
        'template_code': payload.get('template_code'),
        'version': 1,
        'created_at': now,
        'updated_at': now,
    })
    if not payload['position_id']:
        raise ValueError('POSITION_REQUIRED')

    warning = _offer_admission(ds, payload, mode='warn')
    if not offer_no:
        offer_no = _allocate_number(
            ds, 'offer', OFFER_TABLE, 'offer_no', 'OF', 'issued_at', now)
    payload['offer_no'] = offer_no

    offer_id = int(ds.insert(OFFER_TABLE, payload))
    _insert_revision(ds, offer_id, 1, _snapshot(payload), '首次签发快照')
    row = _load(ds, OFFER_TABLE, offer_id)
    return {
        'offer_id': offer_id,
        'offer_no': offer_no,
        'current_revision_no': 1,
        'status': 'DRAFT',
        'headcount_warning': warning,
        'offer': row,
    }


def prepare_offer_no(ds) -> str:
    """事务外预分配 Offer 号（供 handler 在开事务前调用）。"""
    return _allocate_number(ds, 'offer', OFFER_TABLE, 'offer_no', 'OF', 'issued_at', _now())


# ---------------------------------------------------------------------------
# 3) submit_offer / revise_offer —— 审批与修订链（§3.2，D9 append-only）
# ---------------------------------------------------------------------------

def submit_offer(ds, offer_id: int, *, actor: str = '') -> Dict[str, Any]:
    """提交审批：DRAFT → PENDING_APPROVAL，并创建审批任务。"""
    offer = _must_load(ds, OFFER_TABLE, int(offer_id), 'OFFER_NOT_FOUND')
    plan = apply_state(ds, 'offer', OFFER_TABLE, 'submit', int(offer_id), record=offer)

    revision_no = int(offer.get('current_revision_no') or 1)
    revision = _tenant_scoped_one(ds, 'SELECT id, approval_instance_id FROM offer_revisions '
                        'WHERE offer_id = ? AND revision_no = ?',
                    (int(offer_id), revision_no))
    if revision is None:
        revision_id = _insert_revision(ds, int(offer_id), revision_no,
                                       _snapshot(offer), '首次提交审批快照')
    else:
        revision_id = int(revision['id'])

    result: Dict[str, Any] = {
        'offer_id': int(offer_id),
        'offer_no': offer.get('offer_no'),
        'current_revision_no': revision_no,
        'from_state': plan.get('from_state'),
        'to_state': plan.get('to_state'),
        'status': 'PENDING_APPROVAL',
    }
    try:
        task_id = _create_task(ds, int(offer_id), actor)
        result['task_id'] = task_id
        if task_id and (revision is None or not revision.get('approval_instance_id')):
            ds.update(REVISION_TABLE, revision_id,
                      {'approval_instance_id': str(task_id)})
    except Exception as error:  # noqa: BLE001 - 任务失败不回滚状态（可补建）
        result['task_error'] = str(error)
    return result


def _field_changed(old: Any, new: Any) -> bool:
    """按数值/文本归一比较，避免 20000.0 与 20000 被判为变更。"""
    def _norm(value):
        if value is None:
            return None
        if isinstance(value, (int, float)):
            return float(value)
        text = str(value).strip()
        try:
            return float(text)
        except ValueError:
            return text
    return _norm(old) != _norm(new)


def revise_offer(ds, offer_id: int, *, changes: Dict[str, Any],
                 change_reason: str, actor: str = '') -> Dict[str, Any]:
    """追加修订（append-only）：写新快照 + current_revision_no+1 + 回 PENDING_APPROVAL 重审。"""
    offer = _must_load(ds, OFFER_TABLE, int(offer_id), 'OFFER_NOT_FOUND')
    if offer.get('status') == 'PENDING_APPROVAL':
        # 审批中不允许改（审批快照与实物必须一致，§3.2）
        raise ValueError('RECRUITING_OFFER_REVISION_LOCKED')
    if not change_reason:
        raise ValueError('CHANGE_REASON_REQUIRED')

    filtered = {key: value for key, value in dict(changes or {}).items()
                if key in REVISION_FIELDS}
    if not filtered:
        raise ValueError('OFFER_CHANGES_REQUIRED')

    update_fields = {key: value for key, value in filtered.items()
                     if key in SNAPSHOT_FIELDS
                     and _field_changed(offer.get(key), value)}
    variables = filtered.get('variables')
    if not update_fields and variables is None:
        raise ValueError('OFFER_NO_CHANGE')
    if 'base_salary' in update_fields:
        update_fields['base_salary'] = float(update_fields['base_salary'])

    revision_no = _next_revision_no(ds, int(offer_id))
    extra_fields = dict(update_fields)
    extra_fields['current_revision_no'] = revision_no
    plan = apply_state(ds, 'offer', OFFER_TABLE, 'revise', int(offer_id),
                       extra_fields=extra_fields, record=offer)

    merged = dict(offer)
    merged.update(update_fields)
    revision_id = _insert_revision(
        ds, int(offer_id), revision_no,
        _snapshot(merged, {'variables': variables} if variables is not None else None),
        str(change_reason))

    result: Dict[str, Any] = {
        'offer_id': int(offer_id),
        'offer_no': offer.get('offer_no'),
        'current_revision_no': revision_no,
        'revision_id': revision_id,
        'from_state': plan.get('from_state'),
        'to_state': plan.get('to_state'),
        'status': 'PENDING_APPROVAL',
    }
    try:
        task_id = _create_task(ds, int(offer_id), actor)
        result['task_id'] = task_id
        if task_id:
            ds.update(REVISION_TABLE, revision_id,
                      {'approval_instance_id': str(task_id)})
    except Exception as error:  # noqa: BLE001
        result['task_error'] = str(error)
    return result


# ---------------------------------------------------------------------------
# 4) issue（签发确认）/ accept / decline / withdraw / expire
# ---------------------------------------------------------------------------

def mark_issued(ds, offer_id: int, *, actor: str = '') -> Dict[str, Any]:
    """签发确认：审批通过（status=ISSUED）后补 issued_at 并把申请投影到 OFFER。

    审批动作由平台审批流按 `offer.approve` 迁移到 ISSUED；本动作只做
    「签发时间 + 申请阶段投影」，重复执行幂等。
    """
    offer = _must_load(ds, OFFER_TABLE, int(offer_id), 'OFFER_NOT_FOUND')
    if offer.get('status') != 'ISSUED':
        raise ValueError('OFFER_NOT_APPROVED')

    issued_at = offer.get('issued_at') or _now()
    if not offer.get('issued_at'):
        ds.update(OFFER_TABLE, int(offer_id), {'issued_at': issued_at})
    project_application_stage(ds, int(offer['application_id']), 'OFFER')
    updated = _load(ds, OFFER_TABLE, int(offer_id))
    if not offer.get('issued_at'):
        _emit(ds, 'offer_issued', int(offer_id),
              {'revision_no': (None, int(offer.get('current_revision_no') or 1)),
               'expires_on': (None, offer.get('expires_on')),
               'issued_at': (None, issued_at)})
    return {
        'offer_id': int(offer_id),
        'offer_no': offer.get('offer_no'),
        'status': 'ISSUED',
        'issued_at': issued_at,
        'offer': updated,
    }


def accept_offer(ds, offer_id: int, *, actor: str = 'system',
                 request_id: Optional[str] = None,
                 responded_via: str = 'OFFLINE',
                 person_id: Optional[int] = None) -> Dict[str, Any]:
    """接受 Offer：编制硬校验 → CAS ACCEPTED → hire() → 回填 hire_employee_id（同一事务）。"""
    offer = _must_load(ds, OFFER_TABLE, int(offer_id), 'OFFER_NOT_FOUND')
    if offer.get('hire_employee_id'):
        return {
            'offer_id': int(offer_id),
            'status': offer.get('status'),
            'employee_id': int(offer['hire_employee_id']),
            'idempotent': True,
        }
    if offer.get('status') != 'ISSUED':
        raise ValueError('OFFER_NOT_ISSUED')
    today = date.today().isoformat()
    if offer.get('expires_on') and str(offer['expires_on'])[:10] < today:
        raise ValueError('OFFER_EXPIRED')

    now = _now()
    # D8：占用 = 在岗（assignment，含已接受 Offer 入职的 assignment）+ 在途 Offer（ISSUED，排除本单）
    inflight = _count_inflight_offers(ds, int(offer['position_id']),
                                      exclude_offer_id=int(offer_id))
    admission = _offer_admission(ds, offer, mode='block', delta=inflight + 1)
    if not admission.get('ok'):
        raise ValueError('RECRUITING_HEADCOUNT_EXCEEDED')

    plan = apply_state(ds, 'offer', OFFER_TABLE, 'accept', int(offer_id),
                       extra_fields={'responded_at': now,
                                     'responded_via': responded_via or 'OFFLINE'},
                       record=offer)
    project_application_stage(ds, int(offer['application_id']), 'ACCEPTED')

    candidate = _must_load(ds, CANDIDATE_TABLE, int(offer['candidate_id']),
                           'CANDIDATE_NOT_FOUND')
    resolved_person = int(person_id) if person_id else _ensure_person(ds, candidate)

    # A-23：同一候选人已有在册雇佣 → 拒绝重复入职（不同 Offer 走不同 request_id，
    # 平台 hire() 只在同 request_id 内幂等，故此处显式守卫）
    existing = _tenant_scoped_one(ds, "SELECT employee_id FROM employment WHERE person_id = ? "
                        "AND status = 'active' LIMIT 1", (resolved_person,))
    if existing and existing.get('employee_id'):
        raise ValueError('RECRUITING_DUPLICATE_HIRE')

    from meta.services.employee_lifecycle_service import hire
    hire_result = hire(
        ds,
        person_id=resolved_person,
        org_unit_id=int(offer['org_unit_id']),
        position_id=int(offer['position_id']),
        effective_date=str(offer['proposed_start_date'])[:10],
        legal_entity_id=offer.get('legal_entity_id'),
        employment_type=offer.get('employment_type') or 'full_time',
        probation_months=int(offer.get('probation_months') or 3),
        request_id=request_id or 'offer-%s' % int(offer_id),
        actor=str(actor or 'system'),
        reason_code='new_hire',
    )
    employee_id = int(hire_result['employee_id'])
    ds.update(OFFER_TABLE, int(offer_id),
              {'hire_employee_id': employee_id, 'updated_at': now})
    project_application_stage(ds, int(offer['application_id']), 'HIRED')
    _emit(ds, 'offer_accepted', int(offer_id),
          {'hire_employee_id': (None, employee_id)})

    return {
        'offer_id': int(offer_id),
        'offer_no': offer.get('offer_no'),
        'from_state': plan.get('from_state'),
        'to_state': plan.get('to_state'),
        'status': 'ACCEPTED',
        'employee_id': employee_id,
        'person_id': resolved_person,
        'application_stage': 'HIRED',
        'idempotent': bool(hire_result.get('idempotent')),
        'hire': hire_result,
    }


def decline_offer(ds, offer_id: int, *, decline_reason_code: str,
                  note: Optional[str] = None, actor: str = 'system',
                  responded_via: str = 'OFFLINE') -> Dict[str, Any]:
    """候选人拒绝 Offer：ISSUED → DECLINED（原因码必填，OTHER 需备注）。"""
    if not decline_reason_code:
        raise ValueError('DECLINE_REASON_REQUIRED')
    if decline_reason_code == 'OTHER' and not note:
        raise ValueError('DECLINE_NOTE_REQUIRED')
    offer = _must_load(ds, OFFER_TABLE, int(offer_id), 'OFFER_NOT_FOUND')
    plan = apply_state(ds, 'offer', OFFER_TABLE, 'decline', int(offer_id),
                       extra_fields={'responded_at': _now(),
                                     'responded_via': responded_via or 'OFFLINE',
                                     'decline_reason_code': decline_reason_code,
                                     'decline_reason_note': note},
                       record=offer)
    _emit(ds, 'offer_declined', int(offer_id),
          {'decline_reason_code': (None, decline_reason_code)})
    return {
        'offer_id': int(offer_id),
        'offer_no': offer.get('offer_no'),
        'from_state': plan.get('from_state'),
        'to_state': plan.get('to_state'),
        'status': 'DECLINED',
    }


def withdraw_offer(ds, offer_id: int, *, withdraw_reason_code: str,
                   note: Optional[str] = None, actor: str = 'system') -> Dict[str, Any]:
    """企业撤回 Offer：→ WITHDRAWN（原因码必填；占用的在途 Offer 由状态变更释放）。"""
    if not withdraw_reason_code:
        raise ValueError('WITHDRAW_REASON_REQUIRED')
    if withdraw_reason_code == 'OTHER' and not note:
        raise ValueError('WITHDRAW_NOTE_REQUIRED')
    offer = _must_load(ds, OFFER_TABLE, int(offer_id), 'OFFER_NOT_FOUND')
    plan = apply_state(ds, 'offer', OFFER_TABLE, 'withdraw', int(offer_id),
                       extra_fields={'withdraw_reason_code': withdraw_reason_code},
                       record=offer)
    return {
        'offer_id': int(offer_id),
        'offer_no': offer.get('offer_no'),
        'from_state': plan.get('from_state'),
        'to_state': plan.get('to_state'),
        'status': 'WITHDRAWN',
    }


def expire_offers(ds, *, today: Optional[str] = None,
                  actor: str = 'system') -> Dict[str, Any]:
    """批量过期：ISSUED 且 expires_on < today → EXPIRED（可重复执行收敛）。"""
    as_of = str(today or date.today().isoformat())[:10]
    rows = _tenant_scoped_rows(ds, 'SELECT id, offer_no FROM offers WHERE status = ? '
                     'AND expires_on IS NOT NULL AND date(expires_on) < date(?)',
                 ('ISSUED', as_of))
    expired: List[Dict[str, Any]] = []
    failed: List[Dict[str, Any]] = []
    for row in rows:
        try:
            apply_state(ds, 'offer', OFFER_TABLE, 'expire', int(row['id']))
            expired.append({'offer_id': int(row['id']),
                            'offer_no': row.get('offer_no')})
        except Exception as error:  # noqa: BLE001 - 单条失败不阻断批量
            failed.append({'offer_id': int(row['id']), 'error': str(error)})
    return {'as_of_date': as_of, 'expired_count': len(expired),
            'expired': expired, 'failed': failed}


# ---------------------------------------------------------------------------
# 5) handler 层（action_runtime 适配，7 个）
# ---------------------------------------------------------------------------

def _data_source():
    from meta.core.datasource import get_data_source, get_platform_data_source
    from meta.core.db_path import get_meta_db_path
    platform_ds = get_platform_data_source()
    if platform_ds is not None and str(
            getattr(platform_ds, 'dialect', '') or '').lower().startswith('postgre'):
        return platform_ds
    return get_data_source('sqlite', database=get_meta_db_path())


def _run_in_transaction(work):
    ds = _data_source()
    ds.begin_transaction()
    try:
        result = work(ds)
        ds.commit()
        return result
    except Exception:
        ds.rollback()
        raise


def issue_offer_handler(params, context=None):
    """签发 Offer：带 application_id 走创建（DRAFT）；带 id 走签发确认。"""
    params = params or {}
    try:
        offer_id = _optional_int(params, 'id') or _optional_int(params, 'offer_id')
        if offer_id:
            result = _run_in_transaction(
                lambda ds: mark_issued(ds, offer_id,
                                       actor=str(params.get('actor') or '')))
            return success(result, 'Offer 已签发：{0}'.format(result.get('offer_no')))
        if not params.get('application_id'):
            raise ValueError('APPLICATION_ID_REQUIRED')
        # 取号必须在事务外（NumberSequenceEngine 硬约束）
        number = prepare_offer_no(_data_source())
        result = _run_in_transaction(lambda ds: issue_offer(
            ds,
            application_id=int(params['application_id']),
            base_salary=params.get('base_salary'),
            currency_id=params.get('currency_id'),
            proposed_start_date=params.get('proposed_start_date'),
            probation_months=params.get('probation_months') or 3,
            expires_on=params.get('expires_on'),
            employment_type=_optional_str(params, 'employment_type'),
            actor=str(params.get('actor') or ''),
            offer_no=number,
            position_id=_optional_int(params, 'position_id'),
            org_unit_id=_optional_int(params, 'org_unit_id'),
            legal_entity_id=_optional_int(params, 'legal_entity_id'),
            template_code=_optional_str(params, 'template_code'),
        ))
        return success(result, 'Offer 已创建：{0}'.format(result.get('offer_no')))
    except Exception as exc:  # noqa: BLE001
        return failure_from_exception(exc, 'OFFER_ISSUE_FAILED')


def submit_offer_handler(params, context=None):
    try:
        result = _run_in_transaction(lambda ds: submit_offer(
            ds, _record_id(params, 'offer_id'),
            actor=str((params or {}).get('actor') or '')))
        return success(result, 'Offer 已提交审批')
    except Exception as exc:  # noqa: BLE001
        return failure_from_exception(exc, 'OFFER_SUBMIT_FAILED')


def revise_offer_handler(params, context=None):
    try:
        params = params or {}
        changes = params.get('changes')
        if not isinstance(changes, dict):
            changes = {key: params[key] for key in REVISION_FIELDS if key in params}
        result = _run_in_transaction(lambda ds: revise_offer(
            ds, _record_id(params, 'offer_id'),
            changes=changes,
            change_reason=str(params.get('change_reason') or ''),
            actor=str(params.get('actor') or '')))
        return success(result, 'Offer 已修订：第 {0} 版'.format(
            result.get('current_revision_no')))
    except Exception as exc:  # noqa: BLE001
        return failure_from_exception(exc, 'OFFER_REVISE_FAILED')


def accept_offer_handler(params, context=None):
    try:
        params = params or {}
        result = _run_in_transaction(lambda ds: accept_offer(
            ds, _record_id(params, 'offer_id'),
            actor=str(params.get('actor') or 'system'),
            request_id=_optional_str(params, 'request_id'),
            responded_via=_optional_str(params, 'responded_via') or 'OFFLINE',
            person_id=_optional_int(params, 'person_id')))
        return success(result, 'Offer 已接受，员工已入职：{0}'.format(
            result.get('employee_id')))
    except Exception as exc:  # noqa: BLE001
        return failure_from_exception(exc, 'OFFER_ACCEPT_FAILED')


def decline_offer_handler(params, context=None):
    try:
        params = params or {}
        result = _run_in_transaction(lambda ds: decline_offer(
            ds, _record_id(params, 'offer_id'),
            decline_reason_code=str(params.get('decline_reason_code') or ''),
            note=_optional_str(params, 'decline_reason_note') or _optional_str(params, 'note'),
            actor=str(params.get('actor') or 'system'),
            responded_via=_optional_str(params, 'responded_via') or 'OFFLINE'))
        return success(result, 'Offer 已拒绝')
    except Exception as exc:  # noqa: BLE001
        return failure_from_exception(exc, 'OFFER_DECLINE_FAILED')


def withdraw_offer_handler(params, context=None):
    try:
        params = params or {}
        result = _run_in_transaction(lambda ds: withdraw_offer(
            ds, _record_id(params, 'offer_id'),
            withdraw_reason_code=str(params.get('withdraw_reason_code') or ''),
            note=_optional_str(params, 'withdraw_reason_note') or _optional_str(params, 'note'),
            actor=str(params.get('actor') or 'system')))
        return success(result, 'Offer 已撤回')
    except Exception as exc:  # noqa: BLE001
        return failure_from_exception(exc, 'OFFER_WITHDRAW_FAILED')


def expire_offers_handler(params, context=None):
    try:
        params = params or {}
        result = _run_in_transaction(lambda ds: expire_offers(
            ds, today=_optional_str(params, 'today'),
            actor=str(params.get('actor') or 'system')))
        return success(result, 'Offer 过期处理完成：{0} 条'.format(
            result.get('expired_count')))
    except Exception as exc:  # noqa: BLE001
        return failure_from_exception(exc, 'OFFER_EXPIRE_FAILED')