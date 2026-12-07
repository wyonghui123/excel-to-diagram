# -*- coding: utf-8 -*-
"""内部机会与候选人匹配（HCM P2）。

依据: docs/specs/spec-hcm-person-qualification-mobility-outsourcing-2026-12-05.md
      §10（internal_opportunity / gig_assignment）、§13 P2、C8；
      研究报告 §21.3 修正 6「内部机会 + Gig，与技能/资质匹配」。

口径:
  · **机会只声明要求，不保存匹配结果**：``required_skills`` / ``required_qualifications``
    是唯一要求真源；候选人匹配实时读取 ``person_skills`` / ``qualification_holdings``，
    不落第二份匹配表或计数器（C1 / SS9）。
  · **状态机**：``draft → published → closed``；只有 published 可被承接。
    状态变更只写事件（C8），调用方负责提交事务。
  · **幂等**：重复发布 / 关闭直接返回 ``changed=False``，不重复发事件。
  · 匹配准入：技能按 ``status ∈ {valid, expiring}`` + 到期日 + 最低等级；
    资质按 ``status ∈ {valid, expiring}`` + 到期日（NULL 视为长期有效）。
"""
import json
import uuid
from datetime import date, datetime
from typing import Any, Dict, Iterable, List, Optional

from meta.core.event_names import (
    INTERNAL_OPPORTUNITY_CLOSED,
    INTERNAL_OPPORTUNITY_CREATED,
    INTERNAL_OPPORTUNITY_PUBLISHED,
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

TABLE = 'internal_opportunities'
SKILL_TABLE = 'person_skills'
QUALIFICATION_TABLE = 'qualification_holdings'
EVENT_APP_ID = 'platform'
EVENT_ENTITY = 'internal_opportunity'

#: 机会类型（internal_job 内部岗位 / gig 短任务 / project 项目）
OPPORTUNITY_TYPES = frozenset({'internal_job', 'gig', 'project'})

#: 匹配时认可的持有状态（过期由定时任务改为 expired，此处再按到期日兜底）
VALID_HOLDING_STATUSES = ('valid', 'expiring')

#: 技能等级上限（person_skill.level 1–5）
MAX_SKILL_LEVEL = 5


class InternalOpportunityError(ValueError):
    """内部机会校验失败（带机器可读 code）。"""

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


def _load(data_source, opportunity_id: int) -> Optional[Dict[str, Any]]:
    rows = _tenant_scoped_query(
        data_source, 'SELECT * FROM internal_opportunities WHERE id = ?',
        [opportunity_id], TABLE)
    return rows[0] if rows else None


def get_opportunity(data_source, opportunity_id: int) -> Optional[Dict[str, Any]]:
    """读取机会原始行（供承接服务复用，不返回匹配结果）。"""
    return _load(data_source, opportunity_id)


def _as_json_value(raw: Any, code: str) -> Any:
    """兼容列表或 JSON 文本；空值返回 None。"""
    if raw is None or raw == '':
        return None
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except ValueError:
            raise InternalOpportunityError(code, '要求字段不是合法 JSON')
    return raw


def _normalize_skills(raw: Any) -> List[Dict[str, int]]:
    """规范化技能要求：[{skill_id, min_level}]，按 skill_id 去重取最高等级。"""
    value = _as_json_value(raw, 'invalid_required_skills')
    if value is None:
        return []
    if not isinstance(value, (list, tuple)):
        raise InternalOpportunityError(
            'invalid_required_skills', '技能要求必须是数组')
    result: Dict[int, int] = {}
    for item in value:
        if not isinstance(item, dict):
            raise InternalOpportunityError(
                'invalid_required_skills', '技能要求元素必须是对象')
        try:
            skill_id = int(item.get('skill_id'))
            min_level = int(item.get('min_level') or 1)
        except (TypeError, ValueError):
            raise InternalOpportunityError(
                'invalid_required_skills', '技能要求缺少合法的 skill_id / min_level')
        if skill_id <= 0 or min_level < 1 or min_level > MAX_SKILL_LEVEL:
            raise InternalOpportunityError(
                'invalid_required_skills',
                'skill_id 必须为正整数，min_level 必须在 1–%d' % MAX_SKILL_LEVEL)
        result[skill_id] = max(result.get(skill_id, 0), min_level)
    return [{'skill_id': sid, 'min_level': lvl}
            for sid, lvl in sorted(result.items())]


def _normalize_qualifications(raw: Any) -> List[str]:
    """规范化资质要求：qualification_defs.code 数组（去重保序）。"""
    value = _as_json_value(raw, 'invalid_required_qualifications')
    if value is None:
        return []
    if not isinstance(value, (list, tuple)):
        raise InternalOpportunityError(
            'invalid_required_qualifications', '资质要求必须是数组')
    result: List[str] = []
    for item in value:
        code = str(item or '').strip()
        if not code or len(code) > 64:
            raise InternalOpportunityError(
                'invalid_required_qualifications',
                '资质编码不能为空且长度不超过 64')
        if code not in result:
            result.append(code)
    return result


def opportunity_requirements(opportunity: Dict[str, Any]) -> Dict[str, Any]:
    """解析机会行中的技能/资质要求（调用方复用的唯一入口）。"""
    return {
        'skills': _normalize_skills(opportunity.get('required_skills')),
        'qualifications': _normalize_qualifications(
            opportunity.get('required_qualifications')),
    }


def _is_unexpired(value: Any, today: date) -> bool:
    if not value:
        return True
    return str(value)[:10] >= today.isoformat()


def evaluate_candidate(
        data_source, opportunity: Dict[str, Any], holder_party_id: int,
        today: Optional[date] = None) -> Dict[str, Any]:
    """按机会要求评估单个候选人（只读 person_skills / qualification_holdings）。

    Returns:
        ``{holder_party_id, match_score, matched_skill_ids, missing_skill_ids,
        matched_qualification_codes, missing_qualification_codes, level_sum}``；
        无任何要求时 ``match_score=0``。
    """
    today = today or date.today()
    requirements = opportunity_requirements(opportunity)
    required_skills = requirements['skills']
    required_quals = requirements['qualifications']

    matched_skill_ids: List[int] = []
    missing_skill_ids: List[int] = []
    level_sum = 0
    if required_skills:
        skill_ids = [item['skill_id'] for item in required_skills]
        placeholders = ','.join('?' for _ in skill_ids)
        rows = _tenant_scoped_query(
            data_source,
            'SELECT skill_id, level, status, expiry_date FROM person_skills '
            'WHERE holder_party_id = ? AND skill_id IN (%s)' % placeholders,
            [holder_party_id] + skill_ids,
            SKILL_TABLE)
        best: Dict[int, int] = {}
        for row in rows:
            if row.get('status') not in VALID_HOLDING_STATUSES:
                continue
            if not _is_unexpired(row.get('expiry_date'), today):
                continue
            sid = int(row.get('skill_id'))
            best[sid] = max(best.get(sid, 0), int(row.get('level') or 0))
        for item in required_skills:
            sid = item['skill_id']
            if best.get(sid, 0) >= item['min_level']:
                matched_skill_ids.append(sid)
                level_sum += best[sid]
            else:
                missing_skill_ids.append(sid)

    matched_quals: List[str] = []
    missing_quals: List[str] = []
    if required_quals:
        placeholders = ','.join('?' for _ in required_quals)
        rows = _tenant_scoped_query(
            data_source,
            'SELECT qualification_code, status, expiry_date '
            'FROM qualification_holdings '
            'WHERE holder_party_id = ? AND qualification_code IN (%s)'
            % placeholders,
            [holder_party_id] + list(required_quals),
            QUALIFICATION_TABLE)
        held = set()
        for row in rows:
            if row.get('status') not in VALID_HOLDING_STATUSES:
                continue
            if not _is_unexpired(row.get('expiry_date'), today):
                continue
            held.add(str(row.get('qualification_code')))
        for code in required_quals:
            if code in held:
                matched_quals.append(code)
            else:
                missing_quals.append(code)

    total = len(required_skills) + len(required_quals)
    matched = len(matched_skill_ids) + len(matched_quals)
    score = int(round(100.0 * matched / total)) if total else 0

    return {
        'holder_party_id': holder_party_id,
        'match_score': score,
        'matched_skill_ids': matched_skill_ids,
        'missing_skill_ids': missing_skill_ids,
        'matched_qualification_codes': matched_quals,
        'missing_qualification_codes': missing_quals,
        'level_sum': level_sum,
    }


def _candidate_party_ids(data_source, requirements: Dict[str, Any],
                         today: date) -> List[int]:
    """候选池：持有任一所需技能或资质的人员（不含等级过滤，评估时再判）。"""
    candidates = set()
    skills = requirements['skills']
    if skills:
        skill_ids = [item['skill_id'] for item in skills]
        placeholders = ','.join('?' for _ in skill_ids)
        rows = _tenant_scoped_query(
            data_source,
            'SELECT DISTINCT holder_party_id FROM person_skills '
            'WHERE skill_id IN (%s) AND status IN (%s) '
            'AND (expiry_date IS NULL OR expiry_date >= ?)'
            % (placeholders, ','.join('?' for _ in VALID_HOLDING_STATUSES)),
            skill_ids + list(VALID_HOLDING_STATUSES) + [today.isoformat()],
            SKILL_TABLE)
        candidates.update(int(r['holder_party_id']) for r in rows)

    quals = requirements['qualifications']
    if quals:
        placeholders = ','.join('?' for _ in quals)
        rows = _tenant_scoped_query(
            data_source,
            'SELECT DISTINCT holder_party_id FROM qualification_holdings '
            'WHERE qualification_code IN (%s) AND status IN (%s) '
            'AND (expiry_date IS NULL OR expiry_date >= ?)'
            % (placeholders, ','.join('?' for _ in VALID_HOLDING_STATUSES)),
            list(quals) + list(VALID_HOLDING_STATUSES) + [today.isoformat()],
            QUALIFICATION_TABLE)
        candidates.update(int(r['holder_party_id']) for r in rows)
    return sorted(candidates)


def match_candidates(
        data_source, opportunity_id: int, *,
        limit: int = 20,
        today: Optional[date] = None) -> List[Dict[str, Any]]:
    """按技能/资质要求匹配候选人，按匹配分降序、技能等级总和降序。

    候选池为持有任一所需技能/资质的 party；是否为内部员工由准入/权限层
    再校验（本函数只做能力匹配，不越权判断身份）。
    """
    opportunity = _load(data_source, opportunity_id)
    if opportunity is None:
        raise InternalOpportunityError(
            'opportunity_not_found', '内部机会不存在: %s' % opportunity_id)
    requirements = opportunity_requirements(opportunity)
    if not requirements['skills'] and not requirements['qualifications']:
        return []

    today = today or date.today()
    results: List[Dict[str, Any]] = []
    for holder_party_id in _candidate_party_ids(
            data_source, requirements, today):
        results.append(evaluate_candidate(
            data_source, opportunity, holder_party_id, today))

    results.sort(key=lambda r: (
        -r['match_score'], -r['level_sum'], r['holder_party_id']))
    return results[:max(1, int(limit))]


def create_opportunity(
        data_source, *,
        title: str,
        owner_party_id: int,
        opportunity_type: str = 'gig',
        required_skills: Optional[Iterable[Any]] = None,
        required_qualifications: Optional[Iterable[Any]] = None,
        slots: int = 1,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        remark: Optional[str] = None,
        opportunity_no: Optional[str] = None,
        tenant_id: Optional[int] = None,
        created_by: str = 'system') -> Dict[str, Any]:
    """创建内部机会草稿（不直接发布）。"""
    if not (title or '').strip():
        raise InternalOpportunityError('title_required', '机会标题不能为空')
    if not owner_party_id:
        raise InternalOpportunityError('owner_required', '必须指定发布人')
    if opportunity_type not in OPPORTUNITY_TYPES:
        raise InternalOpportunityError(
            'invalid_opportunity_type', '未知的机会类型: %s' % opportunity_type)
    if isinstance(slots, bool) or not isinstance(slots, int) or slots < 1:
        raise InternalOpportunityError('invalid_slots', '名额必须为 ≥1 的整数')
    if start_date and end_date and str(end_date)[:10] < str(start_date)[:10]:
        raise InternalOpportunityError(
            'invalid_date_range', '结束日期不能早于开始日期')

    skills = _normalize_skills(required_skills)
    quals = _normalize_qualifications(required_qualifications)

    tenant = tenant_id or current_tenant_id()
    no = opportunity_no or 'OPP-%s-%s' % (
        opportunity_type, uuid.uuid4().hex[:10])
    now = _now()

    cursor = _tenant_scoped_execute(
        data_source,
        'INSERT INTO internal_opportunities (tenant_id, opportunity_no, title, '
        'opportunity_type, owner_party_id, required_skills, '
        'required_qualifications, slots, start_date, end_date, status, remark, '
        'created_by, created_at, updated_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        [tenant, no, title.strip(), opportunity_type, owner_party_id,
         json.dumps(skills, ensure_ascii=False) if skills else None,
         json.dumps(quals, ensure_ascii=False) if quals else None,
         slots, start_date, end_date, 'draft', remark, created_by, now, now],
        TABLE)
    opportunity_id = cursor.lastrowid

    _emit(data_source, INTERNAL_OPPORTUNITY_CREATED, opportunity_id, {
        'opportunity_id': opportunity_id,
        'opportunity_no': no,
        'title': title.strip(),
        'opportunity_type': opportunity_type,
        'owner_party_id': owner_party_id,
        'required_skills': skills,
        'required_qualifications': quals,
        'slots': slots,
        'status': 'draft',
    }, no)

    return {
        'opportunity_id': opportunity_id,
        'opportunity_no': no,
        'status': 'draft',
    }


def _transition(data_source, opportunity: Dict[str, Any], *,
                from_status: str, to_status: str,
                timestamp_column: str, remark: Optional[str],
                actor: str) -> None:
    now = _now()
    cursor = _tenant_scoped_execute(
        data_source,
        'UPDATE internal_opportunities SET status = ?, %s = ?, '
        'remark = COALESCE(?, remark), updated_by = ?, updated_at = ? '
        'WHERE id = ? AND tenant_id = ? AND status = ?'
        % timestamp_column,
        [to_status, now, remark, actor, now, opportunity.get('id'),
         opportunity.get('tenant_id') or 1, from_status],
        TABLE)
    if cursor.rowcount != 1:
        raise InternalOpportunityError(
            'state_conflict', '机会状态已被其他操作变更，请重试')


def publish_opportunity(
        data_source, opportunity_id: int, *,
        remark: Optional[str] = None,
        actor: str = 'system') -> Dict[str, Any]:
    """发布机会：draft → published（重复发布幂等）。"""
    opportunity = _load(data_source, opportunity_id)
    if opportunity is None:
        raise InternalOpportunityError(
            'opportunity_not_found', '内部机会不存在: %s' % opportunity_id)
    status = opportunity.get('status')
    if status == 'published':
        return {'opportunity_id': opportunity_id, 'status': status,
                'changed': False}
    if status != 'draft':
        raise InternalOpportunityError(
            'opportunity_not_draft', '只有草稿可以发布，当前状态: %s' % status)

    _transition(data_source, opportunity,
                from_status='draft', to_status='published',
                timestamp_column='published_at', remark=remark, actor=actor)
    _emit(data_source, INTERNAL_OPPORTUNITY_PUBLISHED, opportunity_id, {
        'opportunity_id': opportunity_id,
        'opportunity_no': opportunity.get('opportunity_no'),
        'title': opportunity.get('title'),
        'opportunity_type': opportunity.get('opportunity_type'),
        'owner_party_id': opportunity.get('owner_party_id'),
        'slots': opportunity.get('slots'),
    }, 'published')
    return {'opportunity_id': opportunity_id, 'status': 'published',
            'changed': True}


def close_opportunity(
        data_source, opportunity_id: int, *,
        remark: Optional[str] = None,
        actor: str = 'system') -> Dict[str, Any]:
    """关闭机会：published → closed（重复关闭幂等；草稿不可关闭）。"""
    opportunity = _load(data_source, opportunity_id)
    if opportunity is None:
        raise InternalOpportunityError(
            'opportunity_not_found', '内部机会不存在: %s' % opportunity_id)
    status = opportunity.get('status')
    if status == 'closed':
        return {'opportunity_id': opportunity_id, 'status': status,
                'changed': False}
    if status != 'published':
        raise InternalOpportunityError(
            'opportunity_not_published', '只有已发布机会可以关闭，当前状态: %s'
            % status)

    _transition(data_source, opportunity,
                from_status='published', to_status='closed',
                timestamp_column='closed_at', remark=remark, actor=actor)
    _emit(data_source, INTERNAL_OPPORTUNITY_CLOSED, opportunity_id, {
        'opportunity_id': opportunity_id,
        'opportunity_no': opportunity.get('opportunity_no'),
        'title': opportunity.get('title'),
        'opportunity_type': opportunity.get('opportunity_type'),
    }, 'closed')
    return {'opportunity_id': opportunity_id, 'status': 'closed',
            'changed': True}