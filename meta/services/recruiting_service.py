"""HCM Phase B / B2 招聘 ATS 服务（requirements · candidates · applications · interviews · aging）。

依据 docs/specs/spec-hcm-recruiting-b2-2026-12-13.md：
  · §2.1 招聘需求：DRAFT → PENDING_APPROVAL →（审批）OPEN → ON_HOLD / CLOSED / CANCELLED；
    创建时按 checkpoint='requisition' 做**软校验**（超编只告警，不阻断）；
  · §2.3 候选人：register_candidate 统一写 candidate_key_hash / retention_until，
    精确键（手机号 / 邮箱 / 身份证哈希）只**标记** duplicate_of_candidate_id，不自动合并；
  · §2.4 求职申请：无 transitions，阶段由 move_application_stage 以 stage 列 + version CAS 推进；
    OFFER / ACCEPTED / HIRED 是 Offer 状态投影，只允许 offer_service 同事务写；
  · §2.5 面试：原地改期（reschedule_count + 1）+ 冲突守卫 + 参与者独立评分；
  · §2.6.2 保留期：purge_candidate 匿名化 PII，保留申请/面试/Offer 审计链；
  · §12.3 报表：aging / funnel / time-to-hire 口径固定；§12.7 事件载荷最小集；
  · §12.1 扫描任务：scan_stage_sla 按 (申请, 阶段, 进入时间) 幂等发 stage_sla_breached。

风格约定：新建模块禁用原生写 SQL（test_service_style_guard 基线 0），
全部写路径走 DataStore.insert / update / update_with_version。
"""

import hashlib
import json
import logging
import re
from datetime import datetime, timedelta
from statistics import median
from typing import Any, Dict, Iterable, List, Optional

from meta.core.action_kernel import failure_from_exception, success
from meta.core.change_event_emitter import ChangeEventEmitter
from meta.core.exceptions import ConcurrentModificationError
from meta.core.parameter_reader import read_parameter
from meta.core.state_action import apply_state
from meta.core.tenant_sql_guard import tenant_scoped_query
from meta.services.document_number_service import DocumentNumberService

logger = logging.getLogger(__name__)

REQUISITION_TABLE = 'recruiting_requisitions'
CANDIDATE_TABLE = 'candidates'
APPLICATION_TABLE = 'job_applications'
INTERVIEW_TABLE = 'interviews'
PARTICIPANT_TABLE = 'interview_participants'

STAGES = ('APPLIED', 'SCREENING', 'INTERVIEW', 'OFFER', 'ACCEPTED', 'HIRED', 'REJECTED', 'WITHDRAWN')
TERMINAL_STAGES = ('HIRED', 'REJECTED', 'WITHDRAWN')
# Offer 投影阶段：只允许 offer_service 内部推进（§2.4）
PROJECTED_STAGES = ('OFFER', 'ACCEPTED', 'HIRED')

SLA_PARAM = 'hcm_recruiting_stage_sla_days'
RETENTION_PARAM = 'hcm_recruiting_candidate_retention_months'
REPLACEMENT_HEADCOUNT_PARAM = 'hcm_recruiting_replacement_occupies_headcount'


# ---------------------------------------------------------------------------
# 通用辅助
# ---------------------------------------------------------------------------

def _now() -> str:
    # 平台时间原语唯一入口（门禁 inline_time 要求），勿再本地拼 strftime
    from meta.core.coercion import now_str

    return now_str()


def _normalize_dt(value: Any) -> Optional[str]:
    """把 datetime / ISO('T'/'Z'/微秒) / 'YYYY-MM-DD' 归一为 'YYYY-MM-DD HH:MM:SS'。"""
    if value in (None, ''):
        return None
    if isinstance(value, datetime):
        return value.strftime('%Y-%m-%d %H:%M:%S')
    text = str(value).strip().replace('T', ' ').rstrip('Z')
    if '.' in text:
        text = text.split('.', 1)[0]
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%d'):
        try:
            return datetime.strptime(text, fmt).strftime('%Y-%m-%d %H:%M:%S')
        except ValueError:
            continue
    raise ValueError('INVALID_DATETIME:{0}'.format(value))


def _as_date(value: Any):
    text = _normalize_dt(value)
    return None if text is None else datetime.strptime(text[:10], '%Y-%m-%d').date()


def _tenant_scoped_rows(ds, sql: str, params: Optional[Iterable[Any]] = None) -> List[Dict[str, Any]]:
    return list(tenant_scoped_query(ds, sql, params))


def _tenant_scoped_one(ds, sql: str, params: Optional[Iterable[Any]] = None) -> Optional[Dict[str, Any]]:
    rows = _tenant_scoped_rows(ds, sql, params)
    return rows[0] if rows else None


def _load(ds, table: str, row_id: Any) -> Optional[Dict[str, Any]]:
    return _tenant_scoped_one(ds, 'SELECT * FROM {0} WHERE id = ?'.format(table), (int(row_id),))


def _must_load(ds, table: str, row_id: Any, code: str) -> Dict[str, Any]:
    row = _load(ds, table, row_id)
    if not row:
        raise ValueError(code)
    return row


def _emit(ds, object_type: str, record_id: int, event_type: str,
          changes: Dict[str, Any]) -> None:
    """动作路径不自动写 change_events，统一在此显式 emit（fail-open，§12.7）。"""
    try:
        ChangeEventEmitter(ds, object_type).emit(record_id, event_type, changes)
    except Exception:  # noqa: BLE001 - 事件失败不影响业务事务
        pass


def _optional_int(params, key: str) -> Optional[int]:
    raw = (params or {}).get(key)
    if raw in (None, ''):
        return None
    return int(raw)


def _optional_str(params, key: str) -> Optional[str]:
    raw = (params or {}).get(key)
    if raw in (None, ''):
        return None
    return str(raw)


def _record_id(params, *keys) -> int:
    for key in list(keys) + ['id']:
        raw = (params or {}).get(key)
        if raw not in (None, ''):
            return int(raw)
    raise ValueError('REQUEST_ID_REQUIRED')


def _sla_days(ds) -> int:
    try:
        return int(read_parameter(ds, SLA_PARAM))
    except Exception:  # noqa: BLE001 - 参数缺失回落默认 7 天
        return 7


def _retention_months(ds) -> int:
    """§2.3 / §9.2：参数缺失回退 12 个月（fail-safe，不得无期限）。"""
    try:
        return int(read_parameter(ds, RETENTION_PARAM, 12))
    except Exception:  # noqa: BLE001
        return 12


def _hash(value: str) -> str:
    return hashlib.sha256(str(value).encode('utf-8')).hexdigest()


def _normalize_phone(phone: Any) -> str:
    return re.sub(r'\D', '', str(phone or ''))


def _fallback_number(ds, table: str, no_field: str, prefix: str, date_field: str,
                     date_value: str) -> str:
    """序列取号失败时的旧格式回落：<PREFIX>-YYYYMM-####（事务外调用）。"""
    ym = date_value[:7].replace('-', '')
    pattern = '{0}-{1}-'.format(prefix, ym)
    row = _tenant_scoped_one(ds, 'SELECT {0} AS no FROM {1} WHERE {0} LIKE ? ORDER BY {0} DESC LIMIT 1'
               .format(no_field, table), (pattern + '%',))
    seq = 1
    if row and row.get('no'):
        tail = str(row['no']).rsplit('-', 1)[-1]
        if tail.isdigit():
            seq = int(tail) + 1
    return '{0}{1:04d}'.format(pattern, seq)


def _allocate_number(ds, object_type: str, table: str, no_field: str, prefix: str,
                     date_field: str, date_value: str) -> str:
    number, _via = DocumentNumberService(ds).allocate_or_fallback(
        object_type,
        {date_field: date_value, 'created_at': date_value},
        lambda: _fallback_number(ds, table, no_field, prefix, date_field, date_value))
    return number


# ---------------------------------------------------------------------------
# 1) 招聘需求（§2.1 / §3.1）
# ---------------------------------------------------------------------------

def _apply_requisition_defaults(payload: Dict[str, Any]) -> Dict[str, Any]:
    """[DTBO-17 T5 batch3 2026-12-26] 服务入口补挂 apply_defaults（DEFAULT 规则）。

    headcount_planned / requisition_type / employment_type 默认值由
    `recruiting_requisition.yaml` 的 `default_requisition_headcount_planned` /
    `default_requisition_type_new` / `default_requisition_employment_type`
    规则声明，替代原 3 处 `payload.setdefault(...)`；解析失败时回退原默认值
    （行为等价）。
    """
    try:
        from meta.core.models import registry
        from meta.core.rule_executor import RuleEngine
        meta_obj = registry.get('recruiting_requisition')
        if meta_obj is None:
            raise RuntimeError('registry 未加载 recruiting_requisition')
        data, _logs = RuleEngine().apply_defaults(meta_obj, payload)
        return data
    except Exception as exc:  # noqa: BLE001 - 默认值解析失败不阻断建单
        logger.warning('[recruiting] apply_defaults 失败（回退默认值）: %s', exc)
        payload.setdefault('headcount_planned', 1)
        payload.setdefault('requisition_type', 'NEW')
        payload.setdefault('employment_type', 'full_time')
        return payload


def create_requisition(ds, data: Dict[str, Any], *, actor_id: Optional[int] = None) -> Dict[str, Any]:
    """创建招聘需求（DRAFT）：事务外取号 + 软编制校验（超编告警，不阻断）。"""
    payload = dict(data or {})
    if not payload.get('job_title'):
        raise ValueError('JOB_TITLE_REQUIRED')
    if payload.get('org_unit_id') in (None, ''):
        raise ValueError('ORG_UNIT_REQUIRED')
    requester_id = payload.get('requester_id') or actor_id
    if requester_id in (None, ''):
        raise ValueError('REQUESTER_REQUIRED')

    now = _now()
    payload['requester_id'] = int(requester_id)
    payload['org_unit_id'] = int(payload['org_unit_id'])
    if payload.get('position_id') not in (None, ''):
        payload['position_id'] = int(payload['position_id'])
    payload = _apply_requisition_defaults(payload)
    payload['status'] = 'DRAFT'
    payload['version'] = 1
    payload['created_at'] = now
    payload['updated_at'] = now
    payload['requisition_no'] = _allocate_number(
        ds, 'recruiting_requisition', REQUISITION_TABLE, 'requisition_no', 'RQ',
        'created_at', now)

    delta, headcount_note = _requisition_delta(ds, payload)
    result = _admission(ds, payload, checkpoint='requisition', delta=delta, mode='warn')

    new_id = ds.insert(REQUISITION_TABLE, payload)
    row = _load(ds, REQUISITION_TABLE, new_id)
    return {'id': new_id, 'requisition_no': payload['requisition_no'],
            'status': 'DRAFT', 'admission': result,
            'capacity_warning': _capacity_warning(result),
            'headcount_delta': delta, 'headcount_note': headcount_note,
            'requisition': row}


def _requisition_delta(ds, payload: Dict[str, Any]) -> tuple:
    """按需求类型折算编制增量（A-24）：POOL 恒不占编制，REPLACEMENT 看参数开关。"""
    planned = int(payload.get('headcount_planned') or 0)
    req_type = str(payload.get('requisition_type') or 'NEW').upper()
    if req_type == 'POOL':
        return 0, 'pool_not_occupying'
    if req_type == 'REPLACEMENT':
        try:
            raw = read_parameter(ds, REPLACEMENT_HEADCOUNT_PARAM, 'false')
        except Exception:  # noqa: BLE001 - 参数缺失按不占编制（保守）
            raw = 'false'
        if str(raw).strip().lower() not in ('1', 'true', 'yes', 'on'):
            return 0, 'replacement_not_occupying'
    return planned, None


def _capacity_warning(result: Optional[Dict[str, Any]]) -> Optional[str]:
    """把编制校验结果压成一句告警（A-3）；未超编返回 None。"""
    if not isinstance(result, dict):
        return None
    if result.get('error'):
        return '编制校验失败：{0}'.format(result['error'])
    detail = result.get('detail') or {}
    if detail.get('reason') != 'exceeded':
        return None
    return '岗位编制不足：占用 {0} + 计划 {1} 超过预算 {2}'.format(
        detail.get('occupied', detail.get('capacity', '?')),
        detail.get('delta', '?'), detail.get('budgeted_fte', '?'))


def _admission(ds, payload: Dict[str, Any], *, checkpoint: str, delta: int,
               mode: Optional[str] = None, occupied_override: Optional[int] = None) -> Dict[str, Any]:
    """编制软校验；平台异常不影响业务单据创建（fail-open，§2.1）。"""
    if not payload.get('position_id'):
        return {'ok': True, 'skipped': 'no_position'}
    if not delta:
        # POOL / 不占编制的 REPLACEMENT：不进入占用比较（A-24）
        return {'ok': True, 'skipped': 'zero_delta'}
    try:
        from meta.services.headcount_check_service import admission_check
        return admission_check(
            ds, checkpoint=checkpoint, org_id=int(payload['org_unit_id']),
            position=str(payload['position_id']), delta=max(int(delta), 1),
            as_of_date=str(payload.get('target_start_date') or _as_date(_now())),
            mode=mode, budgeted_fte=payload.get('budgeted_fte'),
            occupied_override=occupied_override)
    except TypeError:
        # 兼容尚未透传 occupied_override 的旧签名
        from meta.services.headcount_check_service import admission_check
        return admission_check(
            ds, checkpoint=checkpoint, org_id=int(payload['org_unit_id']),
            position=str(payload['position_id']), delta=max(int(delta or 1), 1),
            as_of_date=str(payload.get('target_start_date') or _as_date(_now())),
            mode=mode, budgeted_fte=payload.get('budgeted_fte'))
    except Exception as error:  # noqa: BLE001
        return {'ok': False, 'error': str(error)}


def _requisition_state_action(ds, requisition_id: int, action: str,
                              extra_fields: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    row = _must_load(ds, REQUISITION_TABLE, requisition_id, 'REQUISITION_NOT_FOUND')
    plan = apply_state(ds, 'recruiting_requisition', REQUISITION_TABLE, action,
                       requisition_id, extra_fields=extra_fields or {}, record=row)
    updated = _load(ds, REQUISITION_TABLE, requisition_id)
    return {'id': requisition_id, 'requisition_no': row.get('requisition_no'),
            'from_state': plan.get('from_state'), 'to_state': plan.get('to_state'),
            'status': (updated or {}).get('status'), 'requisition': updated}


def submit_requisition(ds, requisition_id: int, *, actor_id: Optional[int] = None) -> Dict[str, Any]:
    """提交需求审批：DRAFT → PENDING_APPROVAL，并创建审批任务（D4 只接 2 点）。

    提交前按 ``checkpoint='requisition'`` 重跑**软校验**（mode='warn'）：
    创建后编制/预算可能被其他单据占用，超编只在返回值告警，不阻断提交（§2.1 / A-3）。
    """
    row = _must_load(ds, REQUISITION_TABLE, requisition_id, 'REQUISITION_NOT_FOUND')
    delta, headcount_note = _requisition_delta(ds, row)
    admission = _admission(ds, row, checkpoint='requisition', delta=delta, mode='warn')
    result = _requisition_state_action(ds, requisition_id, 'submit')
    try:
        from meta.services.approval_task_service import ApprovalTaskService
        task_id = ApprovalTaskService(ds).create_task(
            'recruiting_requisition', int(requisition_id),
            actor=str(actor_id or ''))
        result['task_id'] = task_id
    except Exception as error:  # noqa: BLE001 - 任务创建失败不回滚状态（平台任务可补建）
        result['task_error'] = str(error)
    result.update({'admission': admission,
                   'capacity_warning': _capacity_warning(admission),
                   'headcount_delta': delta, 'headcount_note': headcount_note})
    _emit(ds, 'recruiting_requisition', int(requisition_id), 'requisition_submitted',
          {'status': (result.get('from_state'), result.get('to_state'))})
    return result


def hold_requisition(ds, requisition_id: int, *, reason: Optional[str] = None) -> Dict[str, Any]:
    result = _requisition_state_action(ds, requisition_id, 'hold')
    _emit(ds, 'recruiting_requisition', int(requisition_id), 'requisition_held',
          {'status': (result.get('from_state'), result.get('to_state')),
           'reason': (None, reason)})
    return result


def resume_requisition(ds, requisition_id: int) -> Dict[str, Any]:
    result = _requisition_state_action(ds, requisition_id, 'resume')
    _emit(ds, 'recruiting_requisition', int(requisition_id), 'requisition_resumed',
          {'status': (result.get('from_state'), result.get('to_state'))})
    return result


def close_requisition(ds, requisition_id: int, *, reason: Optional[str] = None) -> Dict[str, Any]:
    """关闭需求（编制口径不漂移：变更编制 = close + 新建，本期不做 headcount 变更动作）。"""
    result = _requisition_state_action(ds, requisition_id, 'close',
                                       {'closed_at': _now()})
    _emit(ds, 'recruiting_requisition', int(requisition_id), 'requisition_closed',
          {'status': (result.get('from_state'), result.get('to_state')),
           'reason': (None, reason)})
    return result


def cancel_requisition(ds, requisition_id: int, *, reason: Optional[str] = None) -> Dict[str, Any]:
    result = _requisition_state_action(ds, requisition_id, 'cancel',
                                       {'closed_at': _now()})
    _emit(ds, 'recruiting_requisition', int(requisition_id), 'requisition_cancelled',
          {'status': (result.get('from_state'), result.get('to_state')),
           'reason': (None, reason)})
    return result


def count_hired_applications(ds, requisition_id: int) -> int:
    """已入职数按 stage='HIRED' 派生（filled 不落列，§0 D8）。"""
    row = _tenant_scoped_one(ds, "SELECT COUNT(*) AS c FROM job_applications "
                   "WHERE requisition_id = ? AND stage = 'HIRED'", (int(requisition_id),))
    return int((row or {}).get('c') or 0)


# ---------------------------------------------------------------------------
# 2) 候选人（§2.3 / §2.6.2）
# ---------------------------------------------------------------------------

def detect_duplicate_candidate(ds, *, phone: Optional[str] = None,
                               email: Optional[str] = None,
                               id_card: Optional[str] = None,
                               exclude_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """精确键查重：phone / email / id_card_hash → 返回首个命中（只标记，不合并）。"""
    candidates = []
    phone_key = _normalize_phone(phone)
    if phone_key:
        candidates.append(('phone', 'candidate_key_hash = ?', _hash(phone_key)))
    if email:
        candidates.append(('email', 'email_key_hash = ?', _hash(email.strip().lower())))
    if id_card:
        candidates.append(('id_card_hash', 'id_card_hash = ?', _hash(str(id_card).strip())))
    for matched_by, where, value in candidates:
        sql = 'SELECT id, candidate_no, anonymized_at FROM candidates WHERE ' + where
        params = [value]
        if exclude_id:
            sql += ' AND id != ?'
            params.append(int(exclude_id))
        sql += ' ORDER BY id LIMIT 1'
        row = _tenant_scoped_one(ds, sql, params)
        if row:
            return {'duplicate_of_candidate_id': int(row['id']),
                    'candidate_no': row.get('candidate_no'),
                    'matched_by': matched_by}
    return None


def _apply_candidate_defaults(payload: Dict[str, Any]) -> Dict[str, Any]:
    """[DTBO-17 T5 batch4 2026-12-26] 服务入口补挂 apply_defaults（DEFAULT 规则）。

    consent_scope / recontact_allowed 默认值由 `candidate.yaml` 的
    `default_candidate_consent_scope` / `default_candidate_recontact_allowed`
    规则声明，替代原 2 处 `payload.setdefault(...)`；解析失败时回退原默认值
    （行为等价）。
    """
    try:
        from meta.core.models import registry
        from meta.core.rule_executor import RuleEngine
        meta_obj = registry.get('candidate')
        if meta_obj is None:
            raise RuntimeError('registry 未加载 candidate')
        data, _logs = RuleEngine().apply_defaults(meta_obj, payload)
        return data
    except Exception as exc:  # noqa: BLE001 - 默认值解析失败不阻断建单
        logger.warning('[recruiting] apply_defaults 失败（回退默认值）: %s', exc)
        payload.setdefault('consent_scope', 'CURRENT_ONLY')
        payload.setdefault('recontact_allowed', 0)
        return payload


def register_candidate(ds, data: Dict[str, Any]) -> Dict[str, Any]:
    """注册候选人：PII 只落哈希键 + 保留期；重复只标记 duplicate_of_candidate_id。"""
    payload = dict(data or {})
    if not payload.get('name'):
        raise ValueError('NAME_REQUIRED')
    if not payload.get('phone'):
        raise ValueError('PHONE_REQUIRED')
    if not payload.get('source_channel'):
        raise ValueError('SOURCE_CHANNEL_REQUIRED')

    now = _now()
    phone_key = _normalize_phone(payload['phone'])
    if not phone_key:
        raise ValueError('PHONE_REQUIRED')
    payload['phone'] = phone_key
    payload['candidate_key_hash'] = _hash(phone_key)
    if payload.get('email'):
        payload['email_key_hash'] = _hash(str(payload['email']).strip().lower())
    if payload.get('id_card'):
        payload['id_card_hash'] = _hash(str(payload['id_card']).strip())
    payload.pop('id_card', None)

    duplicate = detect_duplicate_candidate(
        ds, phone=phone_key, email=payload.get('email'),
        id_card=None)
    if duplicate:
        payload['duplicate_of_candidate_id'] = duplicate['duplicate_of_candidate_id']

    payload = _apply_candidate_defaults(payload)
    payload['consent_obtained_at'] = _normalize_dt(payload.get('consent_obtained_at')) or now
    payload['retention_until'] = _normalize_dt(payload.get('retention_until')) or (
        datetime.now() + timedelta(days=30 * _retention_months(ds))).strftime('%Y-%m-%d %H:%M:%S')
    payload['candidate_no'] = _allocate_number(
        ds, 'candidate', CANDIDATE_TABLE, 'candidate_no', 'CD', 'created_at', now)
    payload['created_at'] = now
    payload['updated_at'] = now

    new_id = ds.insert(CANDIDATE_TABLE, payload)
    _emit(ds, 'candidate', int(new_id), 'candidate_registered',
          {'candidate_no': (None, payload['candidate_no']),
           'duplicate_of_candidate_id': (None, payload.get('duplicate_of_candidate_id'))})
    return {'id': new_id, 'candidate_no': payload['candidate_no'],
            'duplicate_of_candidate_id': payload.get('duplicate_of_candidate_id'),
            'matched_by': (duplicate or {}).get('matched_by')}


def purge_candidate(ds, candidate_id: int, *, reason: Optional[str] = None) -> Dict[str, Any]:
    """匿名化候选人（幂等）：勾掉 PII，保留申请 / 面试 / Offer 审计链。"""
    row = _must_load(ds, CANDIDATE_TABLE, candidate_id, 'CANDIDATE_NOT_FOUND')
    if row.get('anonymized_at'):
        return {'candidate_id': int(candidate_id), 'anonymized': True,
                'already_purged': True, 'anonymized_at': row.get('anonymized_at')}

    now = _now()
    phone_placeholder = 'ANON-{0}'.format(row.get('candidate_no') or candidate_id)
    ds.update(CANDIDATE_TABLE, int(candidate_id), {
        'name': '匿名候选人',
        'phone': phone_placeholder,
        'email': None,
        'gender': None,
        'birth_date': None,
        'current_company': None,
        'current_title': None,
        'highest_education': None,
        'source_detail': None,
        'consent_reference': None,
        'consent_scope': 'CURRENT_ONLY',
        'recontact_allowed': 0,
        'opt_out_at': now,
        'anonymized_at': now,
        'updated_at': now,
    })
    _emit(ds, 'candidate', int(candidate_id), 'candidate_anonymized',
          {'candidate_no': (row.get('candidate_no'), _hash(str(row.get('candidate_no') or ''))[:16]),
           'reason': (None, reason),
           'anonymized_at': (None, now)})
    return {'candidate_id': int(candidate_id), 'anonymized': True,
            'already_purged': False, 'anonymized_at': now}


# ---------------------------------------------------------------------------
# 3) 求职申请（§2.4）
# ---------------------------------------------------------------------------

def create_application(ds, data: Dict[str, Any]) -> Dict[str, Any]:
    """建申请（APPLIED）：需求须 OPEN；同候同需求只允许一个进行中申请，再投递 attempt_no+1。"""
    payload = dict(data or {})
    for key, code in (('candidate_id', 'CANDIDATE_REQUIRED'),
                      ('requisition_id', 'REQUISITION_REQUIRED')):
        if payload.get(key) in (None, ''):
            raise ValueError(code)
    candidate_id = int(payload['candidate_id'])
    requisition_id = int(payload['requisition_id'])

    _must_load(ds, CANDIDATE_TABLE, candidate_id, 'CANDIDATE_NOT_FOUND')
    requisition = _must_load(ds, REQUISITION_TABLE, requisition_id, 'REQUISITION_NOT_FOUND')
    if requisition.get('status') != 'OPEN':
        raise ValueError('REQUISITION_NOT_OPEN')

    active = _tenant_scoped_one(ds, 'SELECT id FROM job_applications WHERE candidate_id = ? '
                      'AND requisition_id = ? AND stage NOT IN (?, ?, ?) LIMIT 1',
                  (candidate_id, requisition_id) + TERMINAL_STAGES)
    if active:
        raise ValueError('ACTIVE_APPLICATION_EXISTS')

    now = _now()
    applied_at = _normalize_dt(payload.get('applied_at')) or now
    row = _tenant_scoped_one(ds, 'SELECT COALESCE(MAX(attempt_no), 0) AS n FROM job_applications '
                   'WHERE candidate_id = ? AND requisition_id = ?',
               (candidate_id, requisition_id))

    record = {
        'application_no': _allocate_number(
            ds, 'job_application', APPLICATION_TABLE, 'application_no', 'JA',
            'applied_at', applied_at),
        'candidate_id': candidate_id,
        'requisition_id': requisition_id,
        'position_id': payload.get('position_id') or requisition.get('position_id'),
        'org_unit_id': payload.get('org_unit_id') or requisition.get('org_unit_id'),
        'stage': 'APPLIED',
        'stage_entered_at': now,
        'stage_owner_id': payload.get('stage_owner_id'),
        'applied_at': applied_at,
        'attempt_no': int((row or {}).get('n') or 0) + 1,
        'batch_code': payload.get('batch_code'),
        'version': 1,
        'created_at': now,
        'updated_at': now,
    }
    new_id = ds.insert(APPLICATION_TABLE, record)
    _emit(ds, 'job_application', int(new_id), 'application_created',
          {'candidate_id': (None, candidate_id),
           'requisition_id': (None, requisition_id),
           'attempt_no': (None, record['attempt_no'])})
    return {'id': new_id, 'application_no': record['application_no'],
            'stage': 'APPLIED', 'attempt_no': record['attempt_no']}


def _apply_stage_change(ds, application_id: int, to_stage: str, *, reason_code: Optional[str] = None,
                        note: Optional[str] = None, expected_version: Optional[int] = None,
                        allow_projected: bool = False) -> Dict[str, Any]:
    """单条阶段 CAS；返回 {'application_id','ok','changed','from','to','code'}。"""
    if to_stage not in STAGES:
        raise ValueError('INVALID_STAGE:{0}'.format(to_stage))
    if to_stage in PROJECTED_STAGES and not allow_projected:
        raise ValueError('STAGE_REQUIRES_OFFER_PROJECTION:{0}'.format(to_stage))
    if to_stage == 'REJECTED':
        if not reason_code:
            raise ValueError('REJECT_REASON_REQUIRED')
        if reason_code == 'OTHER' and not note:
            raise ValueError('REJECT_NOTE_REQUIRED')

    row = _load(ds, APPLICATION_TABLE, application_id)
    if not row:
        return {'application_id': int(application_id), 'ok': False, 'code': 'APPLICATION_NOT_FOUND'}
    current = row.get('stage')
    if current in TERMINAL_STAGES:
        return {'application_id': int(application_id), 'ok': False, 'code': 'APPLICATION_CLOSED',
                'from': current}
    if current == to_stage:
        return {'application_id': int(application_id), 'ok': True, 'changed': False,
                'from': current, 'to': to_stage}

    now = _now()
    data = {'stage': to_stage, 'stage_entered_at': now, 'updated_at': now}
    if to_stage in TERMINAL_STAGES:
        data['closed_at'] = now
    if to_stage == 'REJECTED':
        data['reject_reason_code'] = reason_code
        data['reject_reason_note'] = note

    version = expected_version if expected_version is not None else row.get('version')
    try:
        ds.update_with_version(APPLICATION_TABLE, int(application_id), data,
                               expected_version=version)
    except ConcurrentModificationError:
        return {'application_id': int(application_id), 'ok': False, 'code': 'VERSION_CONFLICT'}

    changes = {'stage': (current, to_stage)}
    if reason_code:
        changes['reason_code'] = (None, reason_code)
    _emit(ds, 'job_application', int(application_id), 'stage_changed', changes)
    return {'application_id': int(application_id), 'ok': True, 'changed': True,
            'from': current, 'to': to_stage}


def move_application_stage(ds, application_ids: Iterable[int], to_stage: str, *,
                           reason_code: Optional[str] = None, note: Optional[str] = None
                           ) -> Dict[str, Any]:
    """批量推进阶段（逐条 CAS，返回逐条结果；OFFER/ACCEPTED/HIRED 走投影守卫）。"""
    results = []
    for application_id in list(application_ids or []):
        results.append(_apply_stage_change(ds, int(application_id), str(to_stage).upper(),
                                           reason_code=reason_code, note=note))
    moved = sum(1 for item in results if item.get('changed'))
    failed = sum(1 for item in results if not item.get('ok'))
    return {'to_stage': str(to_stage).upper(), 'moved': moved,
            'failed': failed, 'results': results}


def project_application_stage(ds, application_id: int, to_stage: str, *,
                              reason_code: Optional[str] = None) -> Dict[str, Any]:
    """Offer 投影入口（仅供 offer_service 调用）：允许 OFFER / ACCEPTED / HIRED。"""
    return _apply_stage_change(ds, application_id, to_stage,
                               reason_code=reason_code, allow_projected=True)


def reject_application(ds, application_id: int, *, reason_code: str,
                       note: Optional[str] = None) -> Dict[str, Any]:
    return _apply_stage_change(ds, int(application_id), 'REJECTED',
                               reason_code=reason_code, note=note)


# ---------------------------------------------------------------------------
# 4) 面试（§2.5）
# ---------------------------------------------------------------------------

def _interview_conflict(ds, interviewer_ids: List[int], start: str, end: str,
                        exclude_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
    ids = sorted({int(i) for i in interviewer_ids})
    if not ids:
        return None
    placeholders = ', '.join('?' for _ in ids)
    sql = ("SELECT i.id, i.application_id, i.round_no, i.scheduled_start, i.scheduled_end "
           "FROM interviews i WHERE i.status = 'SCHEDULED' "
           "AND i.scheduled_start < ? AND i.scheduled_end > ? "
           "AND (i.interviewer_id IN ({0}) OR EXISTS (SELECT 1 FROM interview_participants p "
           "WHERE p.interview_id = i.id AND p.interviewer_id IN ({0})))").format(placeholders)
    params = [end, start] + ids + ids
    if exclude_id:
        sql += ' AND i.id != ?'
        params.append(int(exclude_id))
    return _tenant_scoped_one(ds, sql + ' ORDER BY i.scheduled_start LIMIT 1', params)


def schedule_interview(ds, data: Dict[str, Any]) -> Dict[str, Any]:
    """排期（SCHEDULED）：校验申请存在 / 非终态 / 面试官无时间冲突；申请阶段投影到 INTERVIEW。"""
    payload = dict(data or {})
    for key, code in (('application_id', 'APPLICATION_REQUIRED'),
                      ('mode', 'MODE_REQUIRED'),
                      ('scheduled_start', 'START_REQUIRED'),
                      ('scheduled_end', 'END_REQUIRED'),
                      ('interviewer_id', 'INTERVIEWER_REQUIRED')):
        if payload.get(key) in (None, ''):
            raise ValueError(code)
    application_id = int(payload['application_id'])
    application = _must_load(ds, APPLICATION_TABLE, application_id, 'APPLICATION_NOT_FOUND')
    if application.get('stage') in TERMINAL_STAGES:
        raise ValueError('APPLICATION_CLOSED')

    start = _normalize_dt(payload['scheduled_start'])
    end = _normalize_dt(payload['scheduled_end'])
    if end <= start:
        raise ValueError('INVALID_TIME_RANGE')

    interviewer_id = int(payload['interviewer_id'])
    participant_ids = [int(i) for i in (payload.get('participant_ids') or [])]
    conflict = _interview_conflict(ds, [interviewer_id] + participant_ids, start, end)
    if conflict:
        raise ValueError('INTERVIEWER_CONFLICT:{0}'.format(conflict.get('id')))

    round_no = payload.get('round_no')
    if round_no in (None, ''):
        row = _tenant_scoped_one(ds, 'SELECT COALESCE(MAX(round_no), 0) AS n FROM interviews '
                       'WHERE application_id = ?', (application_id,))
        round_no = int((row or {}).get('n') or 0) + 1
    now = _now()
    interview_id = ds.insert(INTERVIEW_TABLE, {
        'application_id': application_id,
        'org_unit_id': payload.get('org_unit_id') or application.get('org_unit_id'),
        'round_no': int(round_no),
        'mode': payload['mode'],
        'scheduled_start': start,
        'scheduled_end': end,
        'interviewer_id': interviewer_id,
        'status': 'SCHEDULED',
        'location': payload.get('location'),
        'reschedule_count': 0,
        'created_at': now,
        'updated_at': now,
    })
    for participant_id in participant_ids:
        if participant_id == interviewer_id:
            continue
        ds.insert(PARTICIPANT_TABLE, {
            'interview_id': int(interview_id),
            'interviewer_id': participant_id,
            'role': 'PANEL',
            'created_at': now,
            'updated_at': now,
        })

    projected = None
    if application.get('stage') in ('APPLIED', 'SCREENING'):
        projected = project_application_stage(ds, application_id, 'INTERVIEW')

    _emit(ds, 'interview', int(interview_id), 'interview_scheduled',
          {'round_no': (None, int(round_no)), 'scheduled_start': (None, start)})
    return {'id': interview_id, 'round_no': int(round_no), 'status': 'SCHEDULED',
            'scheduled_start': start, 'scheduled_end': end,
            'projected_stage': projected}


def reschedule_interview(ds, interview_id: int, *, scheduled_start: Any,
                         scheduled_end: Any = None, mode: Optional[str] = None,
                         location: Optional[str] = None,
                         reason: Optional[str] = None) -> Dict[str, Any]:
    """原地改期：round_no 不变，reschedule_count + 1，写 interview_rescheduled(old/new)。"""
    row = _must_load(ds, INTERVIEW_TABLE, interview_id, 'INTERVIEW_NOT_FOUND')
    if row.get('status') != 'SCHEDULED':
        raise ValueError('INTERVIEW_NOT_SCHEDULED')

    start = _normalize_dt(scheduled_start)
    end = _normalize_dt(scheduled_end) or start
    if end < start:
        raise ValueError('INVALID_TIME_RANGE')
    ids = [int(row['interviewer_id'])]
    ids += [int(item['interviewer_id']) for item in _tenant_scoped_rows(
        ds, 'SELECT interviewer_id FROM interview_participants WHERE interview_id = ?',
        (int(interview_id),))]
    conflict = _interview_conflict(ds, ids, start, end, exclude_id=int(interview_id))
    if conflict:
        raise ValueError('INTERVIEWER_CONFLICT:{0}'.format(conflict.get('id')))

    now = _now()
    ds.update(INTERVIEW_TABLE, int(interview_id), {
        'scheduled_start': start,
        'scheduled_end': end,
        'mode': mode or row.get('mode'),
        'location': location if location is not None else row.get('location'),
        'reschedule_count': int(row.get('reschedule_count') or 0) + 1,
        'updated_at': now,
    })
    _emit(ds, 'interview', int(interview_id), 'interview_rescheduled',
          {'scheduled_start': (row.get('scheduled_start'), start),
           'scheduled_end': (row.get('scheduled_end'), end),
           'reschedule_count': (row.get('reschedule_count'), int(row.get('reschedule_count') or 0) + 1),
           'reason': (None, reason)})
    return {'id': int(interview_id), 'scheduled_start': start, 'scheduled_end': end,
            'reschedule_count': int(row.get('reschedule_count') or 0) + 1}


def submit_interview_feedback(ds, interview_id: int, *, score: int = None,
                              recommendation: Optional[str] = None,
                              feedback: Optional[str] = None,
                              participant_id: Optional[int] = None) -> Dict[str, Any]:
    """提交面试汇总评价（SCHEDULED → COMPLETED）；个人评分先走参与者行。"""
    row = _must_load(ds, INTERVIEW_TABLE, interview_id, 'INTERVIEW_NOT_FOUND')
    if row.get('status') != 'SCHEDULED':
        raise ValueError('INTERVIEW_NOT_SCHEDULED')
    if participant_id in (None, '') and row.get('interviewer_id'):
        owner = _tenant_scoped_one(ds, 'SELECT id FROM interview_participants WHERE interview_id = ? '
                         'AND interviewer_id = ?', (int(interview_id), int(row['interviewer_id'])))
        if owner:
            participant_id = owner['id']

    now = _now()
    extra = {'score': score, 'recommendation': recommendation,
             'feedback': feedback, 'submitted_at': now}
    if participant_id not in (None, ''):
        submit_participant_feedback(ds, int(participant_id), score=score,
                                    recommendation=recommendation, feedback=feedback)
    plan = apply_state(ds, 'interview', INTERVIEW_TABLE, 'submit_feedback',
                       int(interview_id), extra_fields=extra, record=row)
    _emit(ds, 'interview', int(interview_id), 'interview_completed',
          {'status': (plan.get('from_state'), plan.get('to_state')),
           'score': (None, score),
           'recommendation': (None, recommendation)})
    return {'id': int(interview_id), 'status': (plan.get('to_state') or 'COMPLETED')}


def close_interview(ds, interview_id: int, *, outcome: str = 'cancel',
                    cancel_reason_code: Optional[str] = None,
                    reason: Optional[str] = None) -> Dict[str, Any]:
    """关闭面试：cancel（需原因码）或 no_show。"""
    action = 'no_show' if str(outcome).lower() in ('no_show', 'noshow') else 'cancel'
    if action == 'cancel' and not cancel_reason_code:
        raise ValueError('CANCEL_REASON_REQUIRED')
    row = _must_load(ds, INTERVIEW_TABLE, interview_id, 'INTERVIEW_NOT_FOUND')
    extra = {'cancel_reason_code': cancel_reason_code} if cancel_reason_code else {}
    plan = apply_state(ds, 'interview', INTERVIEW_TABLE, action, int(interview_id),
                       extra_fields=extra, record=row)
    _emit(ds, 'interview', int(interview_id),
          'interview_cancelled' if action == 'cancel' else 'interview_no_show',
          {'status': (plan.get('from_state'), plan.get('to_state')),
           'cancel_reason_code': (None, cancel_reason_code),
           'reason': (None, reason)})
    return {'id': int(interview_id), 'status': plan.get('to_state')}


def submit_participant_feedback(ds, participant_id: int, *, score: int = None,
                                recommendation: Optional[str] = None,
                                feedback: Optional[str] = None) -> Dict[str, Any]:
    """参与者个人评分：只写本行，不改面试汇总（§2.5）。"""
    row = _must_load(ds, PARTICIPANT_TABLE, participant_id, 'PARTICIPANT_NOT_FOUND')
    interview = _must_load(ds, INTERVIEW_TABLE, row['interview_id'], 'INTERVIEW_NOT_FOUND')
    if interview.get('status') != 'SCHEDULED':
        raise ValueError('INTERVIEW_NOT_SCHEDULED')
    now = _now()
    ds.update(PARTICIPANT_TABLE, int(participant_id), {
        'score': score,
        'recommendation': recommendation,
        'feedback': feedback,
        'submitted_at': now,
        'updated_at': now,
    })
    _emit(ds, 'interview_participants', int(participant_id), 'interview_feedback_submitted',
          {'score': (None, score), 'recommendation': (None, recommendation)})
    return {'id': int(participant_id), 'interview_id': int(row['interview_id']),
            'submitted_at': now}


# ---------------------------------------------------------------------------
# 5) 报表与扫描（§12.3 / §12.1）
# ---------------------------------------------------------------------------

def days_in_stage(ds, *, as_of_date: Any = None, application_id: Optional[int] = None,
                  requisition_id: Optional[int] = None) -> List[Dict[str, Any]]:
    """aging：停留时长 = as_of − stage_entered_at（updated_at 不参与，§0 D10）。"""
    as_of = _normalize_dt(as_of_date) or _now()
    as_of_dt = datetime.strptime(as_of, '%Y-%m-%d %H:%M:%S')
    sql = ("SELECT id, application_no, candidate_id, requisition_id, stage, stage_entered_at "
           "FROM job_applications WHERE stage NOT IN (?, ?, ?)")
    params: List[Any] = list(TERMINAL_STAGES)
    if application_id:
        sql += ' AND id = ?'
        params.append(int(application_id))
    if requisition_id:
        sql += ' AND requisition_id = ?'
        params.append(int(requisition_id))
    sla = _sla_days(ds)
    rows = []
    for item in _tenant_scoped_rows(ds, sql + ' ORDER BY stage_entered_at', params):
        entered = _normalize_dt(item.get('stage_entered_at'))
        days = 0
        if entered:
            days = max((as_of_dt - datetime.strptime(entered, '%Y-%m-%d %H:%M:%S')).days, 0)
        entry = dict(item)
        entry['days_in_stage'] = days
        entry['sla_days'] = sla
        entry['over_sla'] = days > sla
        rows.append(entry)
    return rows


def _stage_first_hits(ds, *, requisition_id: Optional[int] = None,
                      from_date: Any = None, to_date: Any = None) -> List[Dict[str, Any]]:
    """从 change_events(stage_changed) 取每个申请每个阶段的首次进入时间。"""
    sql = ("SELECT object_id, new_values, created_at FROM change_events "
           "WHERE object_type = 'job_application' AND event_type = 'stage_changed' "
           "ORDER BY created_at, id")
    hits: Dict[Any, Dict[str, str]] = {}
    filtered: Optional[set] = None
    if requisition_id:
        filtered = {int(row['id']) for row in _tenant_scoped_rows(
            ds, 'SELECT id FROM job_applications WHERE requisition_id = ?', (int(requisition_id),))}
    start = _normalize_dt(from_date)
    end = _normalize_dt(to_date)
    for event in _tenant_scoped_rows(ds, sql):
        application_id = int(event['object_id'])
        if filtered is not None and application_id not in filtered:
            continue
        at = _normalize_dt(event.get('created_at')) or ''
        if start and at < start:
            continue
        if end and at > end:
            continue
        raw_values = event.get('new_values')
        try:
            values = raw_values if isinstance(raw_values, dict) else json.loads(raw_values or '{}')
        except (TypeError, ValueError):
            continue
        stage = values.get('stage')
        if not stage:
            continue
        bucket = hits.setdefault(application_id, {})
        bucket.setdefault(stage, at)
    return [{'application_id': app_id, 'stage': stage, 'entered_at': at}
            for app_id, bucket in hits.items() for stage, at in bucket.items()]


def recruiting_funnel(ds, *, requisition_id: Optional[int] = None) -> Dict[str, Any]:
    """漏斗：每个阶段至少到达过一次的申请数（change_events 首次进入口径）。"""
    counts: Dict[str, set] = {stage: set() for stage in STAGES}
    for hit in _stage_first_hits(ds, requisition_id=requisition_id):
        if hit['stage'] in counts:
            counts[hit['stage']].add(hit['application_id'])
    return {'requisition_id': requisition_id,
            'stages': [{'stage': stage, 'applications': len(counts[stage])} for stage in STAGES]}


def time_to_hire(ds, *, requisition_id: Optional[int] = None) -> Dict[str, Any]:
    """口径写死（§0 D11）：tth = offers.issued_at − job_applications.applied_at；
    ttf = requisitions.created_at → 首个 HIRED。"""
    tth_rows = _tenant_scoped_rows(
        ds,
        "SELECT o.id AS offer_id, o.issued_at, a.applied_at FROM offers o "
        "JOIN job_applications a ON a.id = o.application_id "
        "WHERE o.issued_at IS NOT NULL AND a.applied_at IS NOT NULL"
        + (' AND a.requisition_id = ?' if requisition_id else ''),
        (int(requisition_id),) if requisition_id else ())
    tth_samples = []
    for item in tth_rows:
        issued = _as_date(item['issued_at'])
        applied = _as_date(item['applied_at'])
        tth_samples.append({'offer_id': int(item['offer_id']),
                            'issued_on': str(item['issued_at'])[:10],
                            'applied_on': str(item['applied_at'])[:10],
                            'tth_days': max((issued - applied).days, 0)})

    ttf_samples = []
    requisitions = _tenant_scoped_rows(
        ds, 'SELECT id, requisition_no, created_at FROM recruiting_requisitions'
        + (' WHERE id = ?' if requisition_id else ''),
        (int(requisition_id),) if requisition_id else ())
    for requisition in requisitions:
        hired = _tenant_scoped_one(
            ds,
            "SELECT ce.object_id AS app_id, ce.created_at AS at FROM change_events ce "
            "JOIN job_applications a ON a.id = ce.object_id "
            "WHERE ce.object_type = 'job_application' AND ce.event_type = 'stage_changed' "
            "AND CAST(ce.new_values AS TEXT) LIKE ? AND a.requisition_id = ? "
            "ORDER BY ce.created_at ASC LIMIT 1",
            ('%HIRED%', int(requisition['id'])))
        if not hired or not hired.get('at'):
            continue
        ttf_samples.append({
            'requisition_id': int(requisition['id']),
            'requisition_no': requisition.get('requisition_no'),
            'hired_on': str(hired['at'])[:10],
            'ttf_days': max((_as_date(hired['at']) - _as_date(requisition['created_at'])).days, 0),
        })

    def _avg(samples, key):
        return round(sum(item[key] for item in samples) / len(samples), 1) if samples else None

    return {
        'tth_days_avg': _avg(tth_samples, 'tth_days'),
        'ttf_days_avg': _avg(ttf_samples, 'ttf_days'),
        'tth_samples': tth_samples,
        'ttf_samples': ttf_samples,
    }


def scan_stage_sla(ds, *, as_of_date: Any = None, today: Any = None) -> Dict[str, Any]:
    """扫描超 SLA 的进行中申请，按 (申请, 阶段, 进入时间) 幂等发 stage_sla_breached。"""
    emitted = 0
    skipped = 0
    breached: List[Dict[str, Any]] = []
    rows = days_in_stage(ds, as_of_date=as_of_date or today)
    for item in rows:
        if not item.get('over_sla'):
            continue
        marker = _tenant_scoped_one(
            ds, "SELECT id FROM change_events WHERE object_type = 'job_application' "
                "AND object_id = ? AND event_type = 'stage_sla_breached' "
                "AND created_at >= ? LIMIT 1",
            (int(item['id']), item['stage_entered_at']))
        if marker:
            skipped += 1
            continue
        _emit(ds, 'job_application', int(item['id']), 'stage_sla_breached',
              {'stage': (None, item['stage']),
               'days_in_stage': (None, item['days_in_stage'])})
        breached.append({'application_id': int(item['id']),
                         'stage': item['stage'],
                         'days_in_stage': item['days_in_stage']})
        emitted += 1
    return {'scanned': len(rows), 'emitted': emitted, 'skipped': skipped,
            'breached': breached}


def compute_stage_aging(ds, *, requisition_id: Optional[int] = None,
                        org_unit_id: Optional[int] = None, as_of_date: Any = None,
                        sla_days: Optional[int] = None) -> Dict[str, Any]:
    """§3.2 报表契约：aging = as_of_date − stage_entered_at（不建 stage_history，D10）。"""
    threshold = int(sla_days) if sla_days is not None else _sla_days(ds)
    allowed: Optional[set] = None
    if org_unit_id:
        allowed = {int(row['id']) for row in _tenant_scoped_rows(
            ds, 'SELECT id FROM job_applications WHERE org_unit_id = ?',
            (int(org_unit_id),))}
    out: List[Dict[str, Any]] = []
    for item in days_in_stage(ds, as_of_date=as_of_date, requisition_id=requisition_id):
        if allowed is not None and int(item['id']) not in allowed:
            continue
        out.append({'application_id': int(item['id']),
                    'requisition_id': item.get('requisition_id'),
                    'stage': item['stage'],
                    'stage_entered_at': item['stage_entered_at'],
                    'days_in_stage': item['days_in_stage'],
                    'over_sla': item['days_in_stage'] > threshold})
    return {'rows': out, 'sla_days': threshold}


def compute_funnel(ds, *, requisition_id: Optional[int] = None,
                   from_date: Any = None, to_date: Any = None) -> Dict[str, Any]:
    """§3.2 报表契约：同申请同阶段只计一次首达（change_events 去重口径）。

    APPLIED 是创建即进入的阶段，不产生 stage_changed 事件，故用 applied_at 计入。
    """
    counts: Dict[str, set] = {stage: set() for stage in STAGES}
    start = _normalize_dt(from_date)
    end = _normalize_dt(to_date)
    sql = 'SELECT id, applied_at FROM job_applications'
    params: List[Any] = []
    if requisition_id:
        sql += ' WHERE requisition_id = ?'
        params.append(int(requisition_id))
    for row in _tenant_scoped_rows(ds, sql, tuple(params)):
        at = _normalize_dt(row.get('applied_at'))
        if start and at and at < start:
            continue
        if end and at and at > end:
            continue
        counts['APPLIED'].add(int(row['id']))
    for hit in _stage_first_hits(ds, requisition_id=requisition_id,
                                 from_date=from_date, to_date=to_date):
        if hit['stage'] in counts:
            counts[hit['stage']].add(hit['application_id'])
    return {'requisition_id': requisition_id,
            'from_date': start,
            'to_date': end,
            'counts': {stage: len(counts[stage]) for stage in STAGES}}


def compute_time_to_hire(ds, *, requisition_id: Optional[int] = None,
                         from_date: Any = None, to_date: Any = None) -> Dict[str, Any]:
    """§3.2 报表契约：tth = issued_at − applied_at；ttf = 需求创建 → 首个 HIRED。"""
    base = time_to_hire(ds, requisition_id=requisition_id)
    start = _as_date(from_date)
    end = _as_date(to_date)

    def _in_range(value: Any) -> bool:
        day = _as_date(value)
        if day is None:
            return start is None and end is None
        if start is not None and day < start:
            return False
        if end is not None and day > end:
            return False
        return True

    tth = [item for item in base['tth_samples'] if _in_range(item.get('issued_on'))]
    ttf = [item for item in base['ttf_samples'] if _in_range(item.get('hired_on'))]
    return {
        'tth_median_days': median([item['tth_days'] for item in tth]) if tth else None,
        'ttf_median_days': median([item['ttf_days'] for item in ttf]) if ttf else None,
        'samples': {'tth': tth, 'ttf': ttf},
    }


def purge_expired_candidates(ds, today: Any = None, *, actor: str = 'system') -> Dict[str, Any]:
    """§2.6.2 / §9.2：批量匿名化过保留期候选人（幂等锚 = anonymized_at）。"""
    as_of = _as_date(today) or _as_date(_now())
    rows = _tenant_scoped_rows(
        ds,
        "SELECT id FROM candidates WHERE anonymized_at IS NULL "
        "AND retention_until IS NOT NULL AND date(retention_until) < date(?)",
        (as_of.isoformat(),))
    purged: List[int] = []
    failed: List[Dict[str, Any]] = []
    for row in rows:
        candidate_id = int(row['id'])
        try:
            purge_candidate(ds, candidate_id, reason='retention_expired')
        except Exception as error:  # noqa: BLE001 - 单条失败不影响批处理
            failed.append({'candidate_id': candidate_id, 'error': str(error)})
        else:
            purged.append(candidate_id)
    return {'as_of_date': as_of.isoformat(), 'purged_count': len(purged),
            'purged': purged, 'failed': failed, 'actor': actor}


# ---------------------------------------------------------------------------
# 6) action_runtime 适配层
# ---------------------------------------------------------------------------

def _data_source():
    from meta.core.datasource import get_data_source
    from meta.core.db_path import get_meta_db_path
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


def submit_requisition_handler(params, context=None):
    try:
        result = _run_in_transaction(lambda ds: submit_requisition(
            ds, _record_id(params, 'recruiting_requisition_id'),
            actor_id=_optional_int(params, 'actor_id')))
        return success(result, '需求已提交审批：{0}'.format(result.get('status')))
    except Exception as exc:  # noqa: BLE001
        return failure_from_exception(exc, 'REQUISITION_SUBMIT_FAILED')


def hold_requisition_handler(params, context=None):
    try:
        result = _run_in_transaction(lambda ds: hold_requisition(
            ds, _record_id(params, 'recruiting_requisition_id'),
            reason=_optional_str(params, 'reason')))
        return success(result, '需求已暂停')
    except Exception as exc:  # noqa: BLE001
        return failure_from_exception(exc, 'REQUISITION_HOLD_FAILED')


def resume_requisition_handler(params, context=None):
    try:
        result = _run_in_transaction(lambda ds: resume_requisition(
            ds, _record_id(params, 'recruiting_requisition_id')))
        return success(result, '需求已恢复')
    except Exception as exc:  # noqa: BLE001
        return failure_from_exception(exc, 'REQUISITION_RESUME_FAILED')


def close_requisition_handler(params, context=None):
    try:
        result = _run_in_transaction(lambda ds: close_requisition(
            ds, _record_id(params, 'recruiting_requisition_id'),
            reason=_optional_str(params, 'reason')))
        return success(result, '需求已关闭')
    except Exception as exc:  # noqa: BLE001
        return failure_from_exception(exc, 'REQUISITION_CLOSE_FAILED')


def cancel_requisition_handler(params, context=None):
    try:
        result = _run_in_transaction(lambda ds: cancel_requisition(
            ds, _record_id(params, 'recruiting_requisition_id'),
            reason=_optional_str(params, 'reason')))
        return success(result, '需求已取消')
    except Exception as exc:  # noqa: BLE001
        return failure_from_exception(exc, 'REQUISITION_CANCEL_FAILED')


def move_application_stage_handler(params, context=None):
    try:
        application_ids = (params or {}).get('application_ids') or []
        to_stage = (params or {}).get('to_stage')
        if not application_ids or not to_stage:
            raise ValueError('APPLICATION_IDS_AND_STAGE_REQUIRED')
        result = _run_in_transaction(lambda ds: move_application_stage(
            ds, application_ids, to_stage,
            reason_code=_optional_str(params, 'reason_code'),
            note=_optional_str(params, 'note')))
        return success(result, '阶段推进：成功 {0} 条，失败 {1} 条'.format(
            result['moved'], result['failed']))
    except Exception as exc:  # noqa: BLE001
        return failure_from_exception(exc, 'APPLICATION_MOVE_FAILED')


def reject_application_handler(params, context=None):
    try:
        result = _run_in_transaction(lambda ds: reject_application(
            ds, _record_id(params, 'application_id'),
            reason_code=_optional_str(params, 'reject_reason_code'),
            note=_optional_str(params, 'reject_reason_note') or _optional_str(params, 'note')))
        return success(result, '申请已淘汰')
    except Exception as exc:  # noqa: BLE001
        return failure_from_exception(exc, 'APPLICATION_REJECT_FAILED')


def purge_candidate_handler(params, context=None):
    try:
        result = _run_in_transaction(lambda ds: purge_candidate(
            ds, _record_id(params, 'candidate_id'),
            reason=_optional_str(params, 'reason')))
        return success(result, '候选人已匿名化' if not result.get('already_purged') else '候选人已是匿名状态')
    except Exception as exc:  # noqa: BLE001
        return failure_from_exception(exc, 'CANDIDATE_PURGE_FAILED')


def schedule_interview_handler(params, context=None):
    try:
        payload = {
            'application_id': _record_id(params, 'application_id'),
            'round_no': _optional_int(params, 'round_no'),
            'mode': _optional_str(params, 'mode'),
            'scheduled_start': _optional_str(params, 'scheduled_start'),
            'scheduled_end': _optional_str(params, 'scheduled_end'),
            'interviewer_id': _record_id(params, 'interviewer_id'),
            'location': _optional_str(params, 'location'),
            'participant_ids': (params or {}).get('participant_ids') or [],
        }
        result = _run_in_transaction(lambda ds: schedule_interview(ds, payload))
        return success(result, '面试已排期（第 {0} 轮）'.format(result.get('round_no')))
    except Exception as exc:  # noqa: BLE001
        return failure_from_exception(exc, 'INTERVIEW_SCHEDULE_FAILED')


def reschedule_interview_handler(params, context=None):
    try:
        result = _run_in_transaction(lambda ds: reschedule_interview(
            ds, _record_id(params, 'interview_id'),
            scheduled_start=_optional_str(params, 'scheduled_start'),
            scheduled_end=_optional_str(params, 'scheduled_end'),
            mode=_optional_str(params, 'mode'),
            location=_optional_str(params, 'location'),
            reason=_optional_str(params, 'reason')))
        return success(result, '面试已改期（第 {0} 次）'.format(result.get('reschedule_count')))
    except Exception as exc:  # noqa: BLE001
        return failure_from_exception(exc, 'INTERVIEW_RESCHEDULE_FAILED')


def submit_interview_feedback_handler(params, context=None):
    try:
        result = _run_in_transaction(lambda ds: submit_interview_feedback(
            ds, _record_id(params, 'interview_id'),
            score=_optional_int(params, 'score'),
            recommendation=_optional_str(params, 'recommendation'),
            feedback=_optional_str(params, 'feedback'),
            participant_id=_optional_int(params, 'participant_id')))
        return success(result, '面试评价已提交')
    except Exception as exc:  # noqa: BLE001
        return failure_from_exception(exc, 'INTERVIEW_FEEDBACK_FAILED')


def close_interview_handler(params, context=None):
    try:
        outcome = _optional_str(params, 'outcome') or _optional_str(params, 'action') or 'cancel'
        result = _run_in_transaction(lambda ds: close_interview(
            ds, _record_id(params, 'interview_id'),
            outcome=outcome,
            cancel_reason_code=_optional_str(params, 'cancel_reason_code'),
            reason=_optional_str(params, 'reason')))
        return success(result, '面试已关闭：{0}'.format(result.get('status')))
    except Exception as exc:  # noqa: BLE001
        return failure_from_exception(exc, 'INTERVIEW_CLOSE_FAILED')


def submit_participant_feedback_handler(params, context=None):
    try:
        result = _run_in_transaction(lambda ds: submit_participant_feedback(
            ds, _record_id(params, 'interview_participant_id'),
            score=_optional_int(params, 'score'),
            recommendation=_optional_str(params, 'recommendation'),
            feedback=_optional_str(params, 'feedback')))
        return success(result, '面试官评分已提交')
    except Exception as exc:  # noqa: BLE001
        return failure_from_exception(exc, 'PARTICIPANT_FEEDBACK_FAILED')


# ---------------------------------------------------------------------------
# 7) 批量作业入口（T6 保留期清理 / T12 SLA 扫描；供 job_definitions bo_action）
# ---------------------------------------------------------------------------

def purge_expired_candidates_handler(params, context=None):
    try:
        params = params or {}
        result = _run_in_transaction(lambda ds: purge_expired_candidates(
            ds, _optional_str(params, 'today'),
            actor=str(params.get('actor') or 'system')))
        return success(result, '过期候选人清理完成：{0} 条'.format(
            result.get('purged_count')))
    except Exception as exc:  # noqa: BLE001
        return failure_from_exception(exc, 'CANDIDATE_PURGE_ALL_FAILED')


def scan_stage_sla_handler(params, context=None):
    try:
        params = params or {}
        result = _run_in_transaction(lambda ds: scan_stage_sla(
            ds, as_of_date=_optional_str(params, 'today')
            or _optional_str(params, 'as_of_date')))
        return success(result, '阶段 SLA 扫描完成：新发 {0} 条'.format(
            result.get('emitted')))
    except Exception as exc:  # noqa: BLE001
        return failure_from_exception(exc, 'STAGE_SLA_SCAN_FAILED')