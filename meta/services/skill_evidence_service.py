# -*- coding: utf-8 -*-
"""技能证据链与核验服务（HCM 技能与能力域）。

依据: docs/specs/spec-hcm-skills-capability-2026-12-17.md §5 / §6.1 / §7
口径:
  · `person_skills.level` 生效等级唯一写入口 = ``recalculate_level``；
  · 仅 `accepted` 且权重 ≥ 0.5 的证据参与生效等级计算；
  · 本模块只读写、不提交事务，调用方负责 commit / rollback。
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from meta.core.coercion import now_iso
from meta.core.tenant_context import current_tenant_id
from meta.core.event_outbox import emit_platform_event
from meta.services.skill_service import (
    MAX_SKILL_LEVEL,
    MIN_SKILL_LEVEL,
    PERSON_SKILL_TABLE,
    SkillServiceError,
    _date_text,
    _execute,
    _fetch,
    _fetch_first,
    _has_column,
    _insert_row,
    _load_skill,
    _require_int,
    _table_exists,
    get_skill_level_description,
)

EVIDENCE_TABLE = 'person_skill_evidences'

#: 一期内置证据类型权重（D05）
EVIDENCE_TYPE_WEIGHTS: Dict[str, float] = {
    'certificate': 1.0,
    'assessment': 1.0,
    'course': 0.8,
    'project': 0.8,
    'work_history': 0.6,
    'endorsement_manager': 0.5,
    'endorsement_peer': 0.3,
    'other': 0.2,
}
#: 参与等级计算的最低权重
MIN_QUALIFYING_WEIGHT = 0.5
EVIDENCE_STATUSES = ('pending', 'accepted', 'rejected', 'expired')
VERIFICATION_SOURCES = ('hr', 'issuer', 'third_party')
ENDORSEMENT_TYPES = ('endorsement_manager', 'endorsement_peer')


class SkillEvidenceError(ValueError):
    """证据/核验业务错误（带机器可读 code 与 HTTP 状态）。"""

    def __init__(self, code: str, message: str, http_status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status


def _fail(code: str, message: str, http_status: int = 400):
    raise SkillEvidenceError(code, message, http_status)


def _actor_id(actor: Any) -> Optional[int]:
    if actor in (None, ''):
        return None
    if isinstance(actor, dict):
        for key in ('party_id', 'actor_party_id', 'employee_id', 'user_id', 'id'):
            value = actor.get(key)
            if value not in (None, ''):
                try:
                    return int(value)
                except (TypeError, ValueError):
                    return None
        return None
    try:
        return int(actor)
    except (TypeError, ValueError):
        return None


def _audit(conn, object_type: str, object_id: int, action: str,
           *, before: Any = None, after: Any = None,
           actor: Any = None, reason: Optional[str] = None) -> None:
    if not _table_exists(conn, 'audit_logs'):
        return
    try:
        conn.execute(
            'INSERT INTO audit_logs (log_category, log_level, object_type, '
            'object_id, action, old_value, new_value, user_id, created_at, '
            'reason_code, extra_data, tenant_id) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            ('business', 'INFO', object_type, int(object_id), action,
             json.dumps(before, ensure_ascii=False, default=str)
             if before is not None else None,
             json.dumps(after, ensure_ascii=False, default=str)
             if after is not None else None,
             _actor_id(actor), now_iso(), reason,
             json.dumps({'reason': reason}, ensure_ascii=False)
             if reason else None, current_tenant_id()))
    except Exception:  # noqa: BLE001 - 审计失败不阻断业务
        pass


def _emit(conn, event_name: str, entity: str, entity_id: int,
          payload: Dict[str, Any], dedupe_suffix: Any = None) -> None:
    try:
        emit_platform_event(conn, event_name, entity, entity_id,
                            payload=payload, dedupe_suffix=dedupe_suffix)
    except Exception:  # noqa: BLE001 - outbox 缺失/失败不阻断业务写
        pass


def _load_person_skill(conn, person_skill_id: int) -> Dict[str, Any]:
    person_skill_id = _require_int(
        person_skill_id, 'person_skill_id_invalid', '持有记录 ID')
    row = _fetch_first(
        conn, 'SELECT * FROM person_skills WHERE id = ?', [person_skill_id],
        PERSON_SKILL_TABLE)
    if row is None:
        _fail('person_skill_not_found',
              '技能持有记录不存在: %s' % person_skill_id, 404)
    return row


def _load_evidence(conn, evidence_id: int) -> Dict[str, Any]:
    evidence_id = _require_int(
        evidence_id, 'skill_evidence_id_invalid', '证据 ID')
    row = _fetch_first(
        conn, 'SELECT * FROM person_skill_evidences WHERE id = ?', [evidence_id],
        EVIDENCE_TABLE)
    if row is None:
        _fail('skill_evidence_not_found', '技能证据不存在: %s' % evidence_id, 404)
    return row


def _check_evidence_type(value: Any) -> str:
    text = str(value or '').strip().lower()
    if text not in EVIDENCE_TYPE_WEIGHTS:
        _fail('skill_evidence_type_invalid',
              '证据类型必须是 %s' % ' / '.join(EVIDENCE_TYPE_WEIGHTS))
    return text


def _check_evidence_level(value: Any, label: str = '证据支撑等级') -> int:
    level = _require_int(value, 'skill_evidence_level_invalid', label)
    if level < MIN_SKILL_LEVEL or level > MAX_SKILL_LEVEL:
        _fail('skill_evidence_level_invalid',
              '%s 必须在 %d–%d' % (label, MIN_SKILL_LEVEL, MAX_SKILL_LEVEL))
    return level


# ── 证据 ─────────────────────────────────────────────────────────────────
def create_evidence(conn, person_skill_id: int, data: Dict[str, Any],
                    actor: Any = None) -> Dict[str, Any]:
    """新增一条证据（默认 pending；背书类可由背书人直接接受）。"""
    data = dict(data or {})
    holding = _load_person_skill(conn, person_skill_id)
    evidence_type = _check_evidence_type(data.get('evidence_type'))
    title = str(data.get('title') or '').strip()
    if not title or len(title) > 200:
        _fail('skill_evidence_title_invalid', '证据标题不能为空且不超过 200 字')
    evidence_date = _date_text(
        data.get('evidence_date'), default_today=True, label='证据日期')
    evidence_level = _check_evidence_level(data.get('evidence_level'))
    weight = float(data.get('weight')) if data.get('weight') not in (None, '') \
        else float(EVIDENCE_TYPE_WEIGHTS[evidence_type])
    source_ref = data.get('source_ref')
    source_ref = str(source_ref).strip() if source_ref not in (None, '') else None
    auto_accept = bool(data.get('auto_accept'))
    if auto_accept and evidence_type not in ENDORSEMENT_TYPES:
        _fail('skill_evidence_auto_accept_invalid',
              '仅背书类证据可由背书人直接接受')

    if source_ref and _fetch_first(
            conn,
            'SELECT id FROM person_skill_evidences WHERE person_skill_id = ? '
            'AND evidence_type = ? AND source_ref = ? AND evidence_date = ?',
            [int(holding['id']), evidence_type, source_ref, evidence_date],
            EVIDENCE_TABLE):
        _fail('skill_evidence_duplicate', '相同证据已录入', 409)

    now = now_iso()
    actor_id = _actor_id(actor)
    record = {
        'person_skill_id': int(holding['id']),
        'holder_party_id': int(holding['holder_party_id']),
        'evidence_type': evidence_type,
        'title': title,
        'issuer': data.get('issuer'),
        'evidence_date': evidence_date,
        'evidence_level': evidence_level,
        'weight': weight,
        'status': 'accepted' if auto_accept else 'pending',
        'source_system': data.get('source_system') or 'manual',
        'source_ref': source_ref,
        'file_ref': data.get('file_ref'),
        'verified_by': actor_id if auto_accept else None,
        'verified_at': now if auto_accept else None,
        'created_at': now,
        'updated_at': now,
    }
    try:
        evidence_id = _insert_row(conn, EVIDENCE_TABLE, record)
    except Exception as exc:  # noqa: BLE001 - 唯一/约束冲突统一为业务错误
        if 'unique' in str(exc).lower():
            _fail('skill_evidence_duplicate', '相同证据已录入', 409)
        raise
    result: Dict[str, Any] = {
        'evidence_id': evidence_id,
        'person_skill_id': int(holding['id']),
        'status': record['status'],
    }
    if auto_accept:
        level_info = recalculate_level(conn, int(holding['id']), actor=actor)
        result['level'] = level_info['level']
        result['level_source'] = level_info['level_source']
    return result


def accept_evidence(conn, evidence_id: int, actor: Any = None,
                    note: Optional[str] = None) -> Dict[str, Any]:
    """接受证据并同事务重算持有生效等级。"""
    evidence = _load_evidence(conn, evidence_id)
    if str(evidence.get('status')) != 'pending':
        _fail('skill_evidence_not_pending',
              '证据已处理（status=%s）' % evidence.get('status'), 409)
    actor_id = _actor_id(actor)
    now = now_iso()
    _execute(
        conn,
        'UPDATE person_skill_evidences SET status = ?, verified_by = ?, '
        'verified_at = ?, updated_at = ? WHERE id = ?',
        ['accepted', actor_id, now, now, int(evidence['id'])], EVIDENCE_TABLE)
    level_info = recalculate_level(
        conn, int(evidence['person_skill_id']), actor=actor)
    _emit(conn, 'skill.evidence.accepted', 'person_skill_evidence',
          int(evidence['id']), {
              'evidence_id': int(evidence['id']),
              'person_skill_id': int(evidence['person_skill_id']),
              'evidence_type': evidence.get('evidence_type'),
              'evidence_level': int(evidence.get('evidence_level') or 0),
          }, dedupe_suffix='accepted')
    _audit(conn, 'person_skill_evidence', int(evidence['id']),
           'SKILL_EVIDENCE_ACCEPTED',
           before={'status': 'pending'}, after={'status': 'accepted', 'note': note},
           actor=actor)
    return {
        'evidence_id': int(evidence['id']),
        'status': 'accepted',
        'person_skill_id': int(evidence['person_skill_id']),
        'level': level_info['level'],
        'level_source': level_info['level_source'],
    }


def reject_evidence(conn, evidence_id: int, reason: str,
                    actor: Any = None) -> Dict[str, Any]:
    """驳回证据（必填原因；不参与等级计算）。"""
    evidence = _load_evidence(conn, evidence_id)
    if str(evidence.get('status')) != 'pending':
        _fail('skill_evidence_not_pending',
              '证据已处理（status=%s）' % evidence.get('status'), 409)
    reason_text = str(reason or '').strip()
    if not reason_text:
        _fail('skill_evidence_reason_required', '驳回原因必填')
    now = now_iso()
    _execute(
        conn,
        'UPDATE person_skill_evidences SET status = ?, reject_reason = ?, '
        'updated_at = ? WHERE id = ?',
        ['rejected', reason_text, now, int(evidence['id'])], EVIDENCE_TABLE)
    _audit(conn, 'person_skill_evidence', int(evidence['id']),
           'SKILL_EVIDENCE_REJECTED', before={'status': 'pending'},
           after={'status': 'rejected', 'reason': reason_text}, actor=actor)
    return {'evidence_id': int(evidence['id']), 'status': 'rejected'}


def expire_evidences(conn, as_of: Any = None) -> Dict[str, Any]:
    """把已到期的 accepted 证据置 expired（证据日期 + 技能有效期/复核周期）。"""
    as_of_text = _date_text(as_of, default_today=True, label='评估日期')
    rows = _fetch(
        conn,
        "SELECT e.id, e.person_skill_id, e.evidence_date, e.status, "
        "s.default_validity_months, s.review_cycle_months "
        "FROM person_skill_evidences e "
        "JOIN person_skills ps ON ps.id = e.person_skill_id "
        "LEFT JOIN skills s ON s.id = ps.skill_id "
        "WHERE e.status = 'accepted'", [], EVIDENCE_TABLE)
    from meta.services.skill_service import _add_months
    expired = 0
    for row in rows:
        months = row.get('default_validity_months') or row.get('review_cycle_months')
        if months in (None, '') or int(months) <= 0:
            continue
        deadline = _add_months(str(row['evidence_date'])[:10], int(months))
        if deadline < as_of_text:
            _execute(
                conn,
                "UPDATE person_skill_evidences SET status = 'expired', "
                'updated_at = ? WHERE id = ?',
                [now_iso(), int(row['id'])], EVIDENCE_TABLE)
            expired += 1
    return {'scanned': len(rows), 'expired': expired}


def list_evidences(conn, *, person_skill_id: Optional[int] = None,
                   holder_party_id: Optional[int] = None) -> List[Dict[str, Any]]:
    sql = 'SELECT * FROM person_skill_evidences'
    clauses: List[str] = []
    params: List[Any] = []
    if person_skill_id is not None:
        clauses.append('person_skill_id = ?')
        params.append(_require_int(person_skill_id, 'person_skill_id_invalid',
                                   '持有记录 ID'))
    if holder_party_id is not None:
        clauses.append('holder_party_id = ?')
        params.append(_require_int(holder_party_id, 'person_skill_holder_invalid',
                                   '持有人 party ID'))
    if clauses:
        sql += ' WHERE ' + ' AND '.join(clauses)
    sql += ' ORDER BY evidence_date DESC, id DESC'
    return _fetch(conn, sql, params, EVIDENCE_TABLE)


# ── 等级计算 ─────────────────────────────────────────────────────────────
def compute_confidence(conn, person_skill_id: int) -> Dict[str, Any]:
    """置信度（accepted 权重之和，上限 1.0）与已接受证据数（读取时现算）。"""
    rows = _fetch(
        conn,
        "SELECT weight FROM person_skill_evidences "
        "WHERE person_skill_id = ? AND status = 'accepted'",
        [int(person_skill_id)], EVIDENCE_TABLE)
    weights = [float(row.get('weight') or 0) for row in rows]
    return {
        'confidence': min(1.0, round(sum(weights), 4)),
        'evidence_count': len(weights),
    }


def recalculate_level(conn, person_skill_id: int, actor: Any = None) -> Dict[str, Any]:
    """重算持有生效等级（唯一写 person_skills.level / level_source 的函数）。"""
    holding = _load_person_skill(conn, person_skill_id)
    rows = _fetch(
        conn,
        "SELECT evidence_level, weight FROM person_skill_evidences "
        "WHERE person_skill_id = ? AND status = 'accepted'",
        [int(holding['id'])], EVIDENCE_TABLE)
    qualifying = [int(r.get('evidence_level') or 0) for r in rows
                  if float(r.get('weight') or 0) >= MIN_QUALIFYING_WEIGHT]
    before = {
        'level': holding.get('level'),
        'level_source': holding.get('level_source'),
    }
    if qualifying:
        level = max(qualifying)
        source = 'evidence_computed'
    else:
        current_source = str(holding.get('level_source') or 'self_declared')
        if current_source in ('hr_adjusted', 'migrated'):
            level = int(holding.get('level') or MIN_SKILL_LEVEL)
            source = current_source
        else:
            level = int(holding.get('declared_level')
                        or holding.get('level') or MIN_SKILL_LEVEL)
            source = 'self_declared'
    sets = ['level = ?']
    params: List[Any] = [level]
    if _has_column(conn, PERSON_SKILL_TABLE, 'level_source'):
        sets.append('level_source = ?')
        params.append(source)
    sets.append('updated_at = ?')
    params.append(now_iso())
    params.append(int(holding['id']))
    _execute(
        conn,
        'UPDATE person_skills SET %s WHERE id = ?' % ', '.join(sets),
        params, PERSON_SKILL_TABLE)
    after = {'level': level, 'level_source': source}
    if before != after:
        _audit(conn, 'person_skill', int(holding['id']),
               'SKILL_LEVEL_RECALCULATED', before=before, after=after, actor=actor)
    return {'person_skill_id': int(holding['id']),
            'level': level, 'level_source': source}


def adjust_level(conn, person_skill_id: int, level: Any, reason: str,
                 actor: Any = None) -> Dict[str, Any]:
    """人工调级（必填原因、写审计、level_source='hr_adjusted'）。"""
    holding = _load_person_skill(conn, person_skill_id)
    reason_text = str(reason or '').strip()
    if not reason_text:
        _fail('skill_adjust_reason_required', '调级原因必填')
    new_level = _check_evidence_level(level, '技能等级')
    before = {'level': holding.get('level'),
              'level_source': holding.get('level_source')}
    sets = ['level = ?']
    params: List[Any] = [new_level]
    if _has_column(conn, PERSON_SKILL_TABLE, 'level_source'):
        sets.append('level_source = ?')
        params.append('hr_adjusted')
    sets.append('updated_at = ?')
    params.append(now_iso())
    params.append(int(holding['id']))
    _execute(
        conn,
        'UPDATE person_skills SET %s WHERE id = ?' % ', '.join(sets),
        params, PERSON_SKILL_TABLE)
    after = {'level': new_level, 'level_source': 'hr_adjusted'}
    _audit(conn, 'person_skill', int(holding['id']), 'SKILL_LEVEL_ADJUSTED',
           before=before, after=after, actor=actor, reason=reason_text)
    return {'person_skill_id': int(holding['id']), 'level': new_level,
            'level_source': 'hr_adjusted'}


# ── 核验流程 ─────────────────────────────────────────────────────────────
def submit_for_verification(conn, person_skill_id: int,
                            actor: Any = None,
                            holder_party_id: Optional[int] = None) -> Dict[str, Any]:
    """提交核验：需 ≥1 条 pending 证据或 evidence_ref 非空；置 pending。"""
    holding = _load_person_skill(conn, person_skill_id)
    if holder_party_id is not None and int(holding['holder_party_id']) != int(holder_party_id):
        _fail('skill_forbidden', '无权操作他人技能记录', 403)
    status = str(holding.get('verification_status') or 'not_verified')
    if status == 'verified':
        _fail('person_skill_locked', '已核验记录不可重新提交核验', 409)
    evidences = list_evidences(conn, person_skill_id=int(holding['id']))
    valid_evidences = [e for e in evidences
                       if str(e.get('status')) in ('pending', 'accepted')]
    if not valid_evidences and not str(holding.get('evidence_ref') or '').strip():
        _fail('person_skill_evidence_required', '提交核验前需提供至少一条证据')
    now = now_iso()
    _execute(
        conn,
        'UPDATE person_skills SET verification_status = ?, updated_at = ? WHERE id = ?',
        ['pending', now, int(holding['id'])], PERSON_SKILL_TABLE)
    _audit(conn, 'person_skill', int(holding['id']), 'SKILL_SUBMITTED_FOR_VERIFY',
           before={'verification_status': status},
           after={'verification_status': 'pending'}, actor=actor)
    return {'person_skill_id': int(holding['id']),
            'verification_status': 'pending'}


def verify_person_skill(conn, person_skill_id: int,
                        verification_source: str = 'hr',
                        actor: Any = None,
                        note: Optional[str] = None) -> Dict[str, Any]:
    """核验通过：写 verified_at/verified_by/status=valid 并重算等级。"""
    holding = _load_person_skill(conn, person_skill_id)
    source = str(verification_source or 'hr').strip().lower()
    if source not in VERIFICATION_SOURCES:
        _fail('person_skill_verification_source_invalid',
              '核验来源必须是 %s' % ' / '.join(VERIFICATION_SOURCES))
    now = now_iso()
    actor_id = _actor_id(actor)
    _execute(
        conn,
        'UPDATE person_skills SET verification_status = ?, verification_source = ?, '
        'verified_at = ?, verified_by = ?, status = ?, updated_at = ? WHERE id = ?',
        ['verified', source, now, actor_id, 'valid', now, int(holding['id'])],
        PERSON_SKILL_TABLE)
    level_info = recalculate_level(conn, int(holding['id']), actor=actor)
    payload = {
        'person_skill_id': int(holding['id']),
        'holder_party_id': int(holding['holder_party_id']),
        'skill_id': int(holding['skill_id']),
        'level': level_info['level'],
        'level_source': level_info['level_source'],
        'verification_source': source,
    }
    _emit(conn, 'skill.person_skill.verified', 'person_skill',
          int(holding['id']), payload, dedupe_suffix=now)
    _audit(conn, 'person_skill', int(holding['id']), 'SKILL_VERIFIED',
           before={'verification_status': holding.get('verification_status'),
                   'level': holding.get('level')},
           after={'verification_status': 'verified',
                  'level': level_info['level'], 'note': note},
           actor=actor)
    return {'person_skill_id': int(holding['id']),
            'verification_status': 'verified',
            'level': level_info['level'],
            'level_source': level_info['level_source'],
            'status': 'valid'}


def reject_person_skill(conn, person_skill_id: int, reason: str,
                        actor: Any = None) -> Dict[str, Any]:
    """核验驳回：verification_status='failed'，保留记录可补证据重提。"""
    holding = _load_person_skill(conn, person_skill_id)
    reason_text = str(reason or '').strip()
    if not reason_text:
        _fail('skill_verify_reason_required', '驳回原因必填')
    _execute(
        conn,
        'UPDATE person_skills SET verification_status = ?, updated_at = ? WHERE id = ?',
        ['failed', now_iso(), int(holding['id'])], PERSON_SKILL_TABLE)
    _emit(conn, 'skill.person_skill.rejected', 'person_skill',
          int(holding['id']),
          {'person_skill_id': int(holding['id']), 'reason': reason_text},
          dedupe_suffix=now_iso())
    _audit(conn, 'person_skill', int(holding['id']), 'SKILL_VERIFY_REJECTED',
           before={'verification_status': holding.get('verification_status')},
           after={'verification_status': 'failed', 'reason': reason_text},
           actor=actor, reason=reason_text)
    return {'person_skill_id': int(holding['id']),
            'verification_status': 'failed'}


# ── 员工自助（本人） ─────────────────────────────────────────────────────
def update_self_person_skill(conn, person_skill_id: int, holder_party_id: int,
                             changes: Dict[str, Any]) -> Dict[str, Any]:
    """修改未核验持有（等级/取得日/到期日）；待核验或已核验 → 409。"""
    holding = _load_person_skill(conn, person_skill_id)
    if int(holding['holder_party_id']) != int(holder_party_id):
        _fail('skill_forbidden', '无权操作他人技能记录', 403)
    vstatus = str(holding.get('verification_status') or 'not_verified')
    if vstatus in ('pending', 'verified'):
        _fail('person_skill_locked', '待核验/已核验记录不可修改', 409)
    changes = dict(changes or {})
    skill = _load_skill(conn, int(holding['skill_id'])) or {}
    acquired = _date_text(
        changes.get('acquired_date', holding.get('acquired_date')),
        default_today=True, label='取得日期')
    expiry = _date_text(
        changes.get('expiry_date', holding.get('expiry_date')),
        label='到期日期')
    level = holding.get('level')
    if 'level' in changes:
        level = _check_evidence_level(changes.get('level'), '技能等级')
    validity = skill.get('default_validity_months')
    if expiry and expiry < acquired:
        raise SkillServiceError(
            'person_skill_expiry_before_acquired', '到期日期不能早于取得日期')
    if expiry and validity not in (None, ''):
        from meta.services.skill_service import _add_months
        computed = _add_months(acquired, int(validity))
        if expiry > computed:
            raise SkillServiceError(
                'person_skill_expiry_exceeds_default',
                '到期日期不能晚于技能默认有效期上限 %s' % computed)
    sets = ['level = ?', 'acquired_date = ?', 'expiry_date = ?']
    params: List[Any] = [int(level), acquired, expiry]
    if _has_column(conn, PERSON_SKILL_TABLE, 'declared_level'):
        sets.append('declared_level = ?')
        params.append(int(level))
    if _has_column(conn, PERSON_SKILL_TABLE, 'level_source'):
        sets.append('level_source = ?')
        params.append('self_declared')
    sets.append('updated_at = ?')
    params.append(now_iso())
    params.append(int(holding['id']))
    _execute(
        conn,
        'UPDATE person_skills SET %s WHERE id = ?' % ', '.join(sets),
        params, PERSON_SKILL_TABLE)
    _audit(conn, 'person_skill', int(holding['id']), 'SKILL_SELF_UPDATED',
           before={'level': holding.get('level'),
                   'acquired_date': holding.get('acquired_date'),
                   'expiry_date': holding.get('expiry_date')},
           after={'level': int(level), 'acquired_date': acquired,
                  'expiry_date': expiry}, actor=holder_party_id)
    return {'person_skill_id': int(holding['id']), 'level': int(level),
            'acquired_date': acquired, 'expiry_date': expiry}


def withdraw_self_person_skill(conn, person_skill_id: int,
                               holder_party_id: int) -> Dict[str, Any]:
    """撤回未核验且无证据的持有记录（物理删除）；否则 409。"""
    holding = _load_person_skill(conn, person_skill_id)
    if int(holding['holder_party_id']) != int(holder_party_id):
        _fail('skill_forbidden', '无权操作他人技能记录', 403)
    vstatus = str(holding.get('verification_status') or 'not_verified')
    if vstatus not in ('not_verified', 'failed'):
        _fail('person_skill_locked', '待核验/已核验记录不可撤回', 409)
    evidences = list_evidences(conn, person_skill_id=int(holding['id']))
    if evidences:
        _fail('person_skill_locked', '已有证据记录不可直接撤回，请先处理证据', 409)
    _execute(conn, 'DELETE FROM person_skills WHERE id = ?',
             [int(holding['id'])], PERSON_SKILL_TABLE)
    _audit(conn, 'person_skill', int(holding['id']), 'SKILL_SELF_WITHDRAWN',
           before=dict(holding), after=None, actor=holder_party_id)
    return {'person_skill_id': int(holding['id']), 'deleted': True}


def serialize_person_skill_for(conn, row: Dict[str, Any]) -> Dict[str, Any]:
    """补齐 confidence / evidence_count / evidences / 等级描述。"""
    item = dict(row)
    confidence = compute_confidence(conn, int(row['id']))
    item.update(confidence)
    item['evidences'] = list_evidences(conn, person_skill_id=int(row['id']))
    item['level_description'] = get_skill_level_description(
        conn, int(row['skill_id']), item.get('level'))
    return item


def list_verifications(conn, *, status: str = 'pending',
                       skill_id: Optional[int] = None,
                       keyword: Optional[str] = None,
                       page: int = 1, page_size: int = 20) -> Dict[str, Any]:
    """核验队列（分页）。"""
    status = str(status or 'pending').strip().lower()
    if status not in ('pending', 'verified', 'failed', 'not_verified'):
        _fail('person_skill_verification_invalid',
              '核验状态必须是 pending / verified / failed / not_verified')
    sql = ('SELECT * FROM person_skills WHERE verification_status = ?')
    params: List[Any] = [status]
    if skill_id is not None:
        sql += ' AND skill_id = ?'
        params.append(_require_int(skill_id, 'skill_id_invalid', '技能 ID'))
    sql += ' ORDER BY updated_at DESC, id DESC'
    rows = _fetch(conn, sql, params, PERSON_SKILL_TABLE)
    term = str(keyword or '').strip().lower()
    enriched: List[Dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        skill = _load_skill(conn, int(row['skill_id'])) or {}
        item['skill_code'] = skill.get('code')
        item['skill_name'] = skill.get('name')
        if term:
            haystack = ' '.join([
                str(item.get('skill_code') or '').lower(),
                str(item.get('skill_name') or '').lower(),
                str(item.get('holder_ref_id') or '').lower(),
                str(item.get('holder_party_id') or '').lower(),
            ])
            if term not in haystack:
                continue
        enriched.append(item)
    total = len(enriched)
    page = max(1, int(page or 1))
    page_size = max(1, min(200, int(page_size or 20)))
    start = (page - 1) * page_size
    employee_names: Dict[int, str] = {}
    if _table_exists(conn, 'employees'):
        try:
            for emp in _fetch(conn, 'SELECT id, name FROM employees', [], 'employees'):
                if emp.get('id') is not None:
                    employee_names[int(emp['id'])] = emp.get('name')
        except Exception:  # noqa: BLE001 - 最小夹具无 employees 时忽略
            employee_names = {}
    items = []
    for row in enriched[start:start + page_size]:
        item = dict(row)
        item['person_skill_id'] = int(row['id'])
        item['employee_id'] = row.get('holder_ref_id')
        item['employee_name'] = (
            employee_names.get(int(row['holder_ref_id']))
            if row.get('holder_ref_id') not in (None, '') else None)
        item['evidences'] = list_evidences(conn, person_skill_id=int(row['id']))
        items.append(item)
    return {'items': items, 'total': total, 'page': page,
            'page_size': page_size}
