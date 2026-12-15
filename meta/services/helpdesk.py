# -*- coding: utf-8 -*-
"""[B6-T2 2026-12-15] 服务台内核（域无关）：建单 / 消息 / 首响 / 认领 / 分派 /
升级 / 解决 / 关闭 / 重开 / CSAT。

依据: docs/specs/spec-hcm-hr-helpdesk-b6-2026-12-14.md §3 / §9 T2
      （验收 A-2 / A-3 / A-6 / A-7）

定位:
  本服务是「服务台类工单」的通用内核（HR / IT / 财务共享 / 行政均可复用），
  不出现任何 HR 专用分支。域差异全部由 `case_type.config` 表达：
    allowed_actions / first_response_hours / close_after_days / reopen_days /
    csat_enabled / close_codes / kb_category / eligible_org_types /
    reply_templates / work_calendar。HR 只是 4 条 `case_type` 行（domain='hr'）。

单一写入口（D-B6-25）:
  · status / stage / resolved_* / closed_* → 只调 `CaseService`
    （begin_processing / set_stage / resolve_case / close_case / reopen_case /
      resume_case）；
  · first_responded_at → 本服务在「首条 AGENT + PUBLIC 消息」时只写一次；
  · csat_* → 本服务 CSAT 提交（一次）；
  · case_messages → 本服务唯一写入（INTERNAL 由服务层与 API 层双重过滤）。

动作白名单: 写 `case_type.config.allowed_actions`（BO 动作码）。
  `case_type.allowed_action_codes` 仅承载 case_action 执行器码，服务台无处置
  动作，恒为空（D-B6-26）。

T3 SLA 扫描: `scan_sla`（首响/解决超期通知、挂起不提醒、自动关闭、CSAT 邀请），
通知去重落 event_outbox.dedupe_key（既有机制），键为
`case:{id}:first_response` / `case:{id}:resolution` / `case:{id}:csat`。

不做（T4/T5）: 自助 HTTP 接口、知识库。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from meta.core.case_kernel.config import CaseTypeConfig
from meta.core.case_kernel.events import build_case_event_payload
from meta.core.coercion import now_str
from meta.core.event_names import CASE_CSAT_INVITED, CASE_OVERDUE
from meta.core.event_outbox import (
    PublisherContract,
    enqueue_event,
    ensure_outbox_table,
)
from meta.core.parameter_reader import read_parameter
from meta.core.tenant_context import current_tenant_id
from meta.core.tenant_sql_guard import tenant_scoped_execute, tenant_scoped_query
from meta.services.case_service import SEVERITIES, CaseError, CaseService

# ─────────────────────────────────────────────────────────────────────────────
# 错误码
# ─────────────────────────────────────────────────────────────────────────────

HELPDESK_CASE_NOT_FOUND = 'HELPDESK_CASE_NOT_FOUND'
HELPDESK_TYPE_NOT_SUPPORTED = 'HELPDESK_TYPE_NOT_SUPPORTED'
HELPDESK_ELIGIBILITY_DENIED = 'HELPDESK_ELIGIBILITY_DENIED'
HELPDESK_ALREADY_CLAIMED = 'HELPDESK_ALREADY_CLAIMED'
HELPDESK_OWNER_REQUIRED = 'HELPDESK_OWNER_REQUIRED'
HELPDESK_REQUESTER_REQUIRED = 'HELPDESK_REQUESTER_REQUIRED'
HELPDESK_SEVERITY_INVALID = 'HELPDESK_SEVERITY_INVALID'
HELPDESK_STATE_INVALID = 'HELPDESK_STATE_INVALID'
HELPDESK_NOTE_REQUIRED = 'HELPDESK_NOTE_REQUIRED'
HELPDESK_CLOSE_CODE_INVALID = 'HELPDESK_CLOSE_CODE_INVALID'
HELPDESK_CONFIG_MISSING = 'HELPDESK_CONFIG_MISSING'
HELPDESK_REOPEN_WINDOW = 'HELPDESK_REOPEN_WINDOW'
HELPDESK_REOPEN_LIMIT = 'HELPDESK_REOPEN_LIMIT'
HELPDESK_CSAT_DISABLED = 'HELPDESK_CSAT_DISABLED'
HELPDESK_CSAT_STATE = 'HELPDESK_CSAT_STATE'
HELPDESK_CSAT_DUPLICATE = 'HELPDESK_CSAT_DUPLICATE'
HELPDESK_CSAT_SCORE = 'HELPDESK_CSAT_SCORE'
HELPDESK_MESSAGE_FORBIDDEN = 'HELPDESK_MESSAGE_FORBIDDEN'

#: 服务台 profile 判定键：config 内出现该键即视为服务台类型（不维护 domain 白名单）
HELPDESK_PROFILE_KEY = 'first_response_hours'

#: 消息可见域 / 方向（与 case_message.yaml 内联枚举一致）
VISIBILITY_PUBLIC = 'PUBLIC'
VISIBILITY_INTERNAL = 'INTERNAL'
DIRECTION_EMPLOYEE = 'EMPLOYEE'
DIRECTION_AGENT = 'AGENT'
DIRECTION_SYSTEM = 'SYSTEM'

#: 重开次数硬上限（spec §2.6；窗口天数走 case_type.config.reopen_days）
MAX_REOPEN_COUNT = 3

#: 控制参数（全局仅此两个；SLA/关闭/重开天数只在 case_type.config，D-B6-24）
PARAM_CSAT_ENABLED = 'HR_CSAT_ENABLED'

#: 通知去重键（spec §3.6/§3.7）
NOTIFY_KEY_FIRST_RESPONSE = 'case:{0}:first_response'
NOTIFY_KEY_RESOLUTION = 'case:{0}:resolution'
NOTIFY_KEY_CSAT = 'case:{0}:csat'

#: 解决后 N 天发 CSAT 邀请（spec §3.6）
CSAT_INVITE_DELAY_DAYS = 1

_OVERDUE_CONTRACT = PublisherContract(
    app_id='platform', name=CASE_OVERDUE, entity='case', trigger='manual')
_CSAT_CONTRACT = PublisherContract(
    app_id='platform', name=CASE_CSAT_INVITED, entity='case', trigger='manual')

_SEVERITY_RANK = {'minor': 1, 'major': 2, 'critical': 3}


class HelpdeskServiceError(Exception):
    """服务台业务错误（携带 HELPDESK_* 错误码，动作回执按 error_map 透传）。"""

    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__('{0}: {1}'.format(code, message))


class HelpdeskService:
    """服务台内核（域无关）。"""

    def __init__(self, data_source: Any):
        self._ds = data_source
        self._cases = CaseService(data_source)

    # ──────────────────────────────────────────────────────────────
    # 内部：读取 / 配置 / 事务 / 消息
    # ──────────────────────────────────────────────────────────────

    @property
    def _tenant_id(self) -> int:
        return int(current_tenant_id() or 1)

    def _transaction(self, commit: bool) -> bool:
        started = not self._ds.in_transaction
        if started:
            self._ds.begin_transaction()
        return started

    def _load_case(self, case_id: Any) -> Dict[str, Any]:
        rows = tenant_scoped_query(self._ds, 
            'SELECT * FROM cases WHERE id = ? AND tenant_id = ?',
            [case_id, self._tenant_id])
        if not rows:
            raise HelpdeskServiceError(
                HELPDESK_CASE_NOT_FOUND, '工单不存在: {0!r}'.format(case_id))
        return rows[0]

    def _type_row(self, case: Dict[str, Any]) -> Dict[str, Any]:
        rows = tenant_scoped_query(self._ds, 
            'SELECT * FROM case_types WHERE id = ? AND tenant_id = ?',
            [case.get('case_type_id'), self._tenant_id])
        if not rows:
            raise HelpdeskServiceError(
                HELPDESK_TYPE_NOT_SUPPORTED,
                '工单类型不存在: {0!r}'.format(case.get('case_type_code')))
        return rows[0]

    def _cfg(self, case: Dict[str, Any]) -> CaseTypeConfig:
        return CaseTypeConfig.from_row(self._type_row(case))

    def _require_profile(self, cfg: CaseTypeConfig) -> Dict[str, Any]:
        config = dict(cfg.config or {})
        if HELPDESK_PROFILE_KEY not in config:
            raise HelpdeskServiceError(
                HELPDESK_TYPE_NOT_SUPPORTED,
                '类型 {0} 未声明 {1}，不是服务台 profile'.format(
                    cfg.code, HELPDESK_PROFILE_KEY))
        return config

    def _require_open(self, case: Dict[str, Any]) -> None:
        if case.get('status') in ('closed', 'cancelled'):
            raise HelpdeskServiceError(
                HELPDESK_STATE_INVALID,
                '工单状态 {0!r} 不允许该操作'.format(case.get('status')))

    def _insert_message(self, case: Dict[str, Any], body: str,
                        visibility: str, direction: str, actor: str,
                        author_name: str = '') -> Dict[str, Any]:
        body = str(body or '').strip()
        if not body:
            raise HelpdeskServiceError(HELPDESK_NOTE_REQUIRED, '消息正文不能为空')
        now = now_str()
        started = self._transaction(True)
        try:
            message_id = self._ds.insert('case_messages', {
                'tenant_id': self._tenant_id,
                'case_id': case.get('id'),
                'visibility': visibility,
                'direction': direction,
                'body': body,
                'author_user_id': actor or None,
                'author_name': author_name or None,
                'created_at': now,
                'created_by': actor or None,
                'updated_at': now,
                'updated_by': actor or None,
            })
            if started:
                self._ds.commit()
        except Exception:
            if started:
                self._ds.rollback()
            raise
        rows = tenant_scoped_query(self._ds, 
            'SELECT * FROM case_messages WHERE id = ? AND tenant_id = ?',
            [message_id, self._tenant_id])
        return rows[0] if rows else {}

    def _first_response_if_needed(self, case: Dict[str, Any],
                                  actor: str) -> Dict[str, Any]:
        """首条 AGENT + PUBLIC 消息 → 写 first_responded_at（只写一次）。"""
        if case.get('first_responded_at'):
            return case
        now = now_str()
        tenant_scoped_execute(self._ds, 
            'UPDATE cases SET first_responded_at = ?, updated_at = ?, '
            'updated_by = ? WHERE id = ? AND tenant_id = ? '
            'AND first_responded_at IS NULL',
            [now, now, actor, case.get('id'), self._tenant_id])
        return self._load_case(case.get('id'))

    # ──────────────────────────────────────────────────────────────
    # 1. 建单
    # ──────────────────────────────────────────────────────────────

    def open_ticket(self, payload: Dict[str, Any], actor: str = '',
                    commit: bool = True) -> Dict[str, Any]:
        """员工/代理建单：固化首响与解决时限，写首条 PUBLIC 消息。"""
        payload = dict(payload or {})
        case_type_code = str(payload.get('case_type_code') or '').strip()
        title = str(payload.get('title') or '').strip()
        if not case_type_code or not title:
            raise HelpdeskServiceError(
                HELPDESK_TYPE_NOT_SUPPORTED,
                '建单必须提供 case_type_code 与 title')

        type_rows = tenant_scoped_query(self._ds, 
            'SELECT * FROM case_types WHERE code = ? AND tenant_id = ?',
            [case_type_code, self._tenant_id])
        if not type_rows:
            raise HelpdeskServiceError(
                HELPDESK_TYPE_NOT_SUPPORTED,
                '工单类型不存在: {0}'.format(case_type_code))
        cfg = CaseTypeConfig.from_row(type_rows[0])
        config = self._require_profile(cfg)

        org_id = payload.get('org_id')
        eligible = list(config.get('eligible_org_types') or [])
        if eligible and org_id not in (None, '') and int(org_id) not in [
                int(item) for item in eligible]:
            raise HelpdeskServiceError(
                HELPDESK_ELIGIBILITY_DENIED,
                '组织 {0} 不在类型 {1} 的受理范围内'.format(org_id, cfg.code))

        channel = str(payload.get('channel') or 'PORTAL').strip().upper()
        if channel not in ('PORTAL', 'AGENT'):
            channel = 'PORTAL'
        # 机密工单只能由代理建单时设置（员工不可自设，D-B6-08）
        confidential = bool(payload.get('confidential')) and channel == 'AGENT'

        source_object_type = str(payload.get('source_object_type') or 'employee')
        open_payload = {
            'case_type_code': cfg.code,
            'source_object_type': source_object_type,
            'source_object_id': payload.get('source_object_id') or actor,
            'source_doc_no': payload.get('source_doc_no'),
            'title': title,
            'description': payload.get('description'),
            'reason_code': payload.get('reason_code'),
            'reason_text': payload.get('reason_text'),
            'severity': payload.get('severity'),
            'owner_user_id': payload.get('owner_user_id'),
            'org_id': org_id,
            'channel': channel,
            'confidential': confidential,
        }
        # open_case 的取号在事务外执行；本服务不预开事务
        case = self._cases.open_case(open_payload, actor=actor, commit=commit)
        case_id = case.get('id')
        if str(payload.get('description') or '').strip():
            self._insert_message(
                case, payload.get('description'), VISIBILITY_PUBLIC,
                DIRECTION_EMPLOYEE, actor, payload.get('author_name') or '')
        return self._load_case(case_id)

    # ──────────────────────────────────────────────────────────────
    # 2. 回复 / 内部备注
    # ──────────────────────────────────────────────────────────────

    def post_message(self, case_id: Any, body: str,
                     visibility: str = VISIBILITY_PUBLIC,
                     direction: str = DIRECTION_AGENT, actor: str = '',
                     author_name: str = '',
                     commit: bool = True) -> Dict[str, Any]:
        """写消息；AGENT + PUBLIC 触发首响（只写一次）与阶段联动。"""
        case = self._load_case(case_id)
        self._require_open(case)
        if visibility not in (VISIBILITY_PUBLIC, VISIBILITY_INTERNAL):
            raise HelpdeskServiceError(
                HELPDESK_MESSAGE_FORBIDDEN,
                'visibility={0!r} 非法'.format(visibility))
        if direction not in (DIRECTION_EMPLOYEE, DIRECTION_AGENT,
                             DIRECTION_SYSTEM):
            raise HelpdeskServiceError(
                HELPDESK_MESSAGE_FORBIDDEN,
                'direction={0!r} 非法'.format(direction))

        message = self._insert_message(
            case, body, visibility, direction, actor, author_name)
        if visibility == VISIBILITY_PUBLIC and direction == DIRECTION_AGENT:
            case = self._first_response_if_needed(case, actor)
        if direction in (DIRECTION_AGENT, DIRECTION_EMPLOYEE) \
                and visibility == VISIBILITY_PUBLIC:
            if case.get('status') == 'open':
                case = self._cases.begin_processing(case.get('id'), actor=actor)
            if str(case.get('stage')) in ('triage', 'assigned',
                                          'waiting_employee'):
                self._cases.set_stage(
                    case.get('id'), 'in_progress', actor=actor,
                    allow_regress=True)
        return message

    def add_internal_note(self, case_id: Any, body: str, actor: str = '',
                          author_name: str = '') -> Dict[str, Any]:
        """内部备注：不触发首响、不通知员工。"""
        return self.post_message(
            case_id, body, visibility=VISIBILITY_INTERNAL,
            direction=DIRECTION_AGENT, actor=actor, author_name=author_name)

    # ──────────────────────────────────────────────────────────────
    # 3. 认领 / 分派 / 升级
    # ──────────────────────────────────────────────────────────────

    def claim(self, case_id: Any, actor: str = '',
              commit: bool = True) -> Dict[str, Any]:
        case = self._load_case(case_id)
        self._require_open(case)
        if str(case.get('owner_user_id') or '').strip():
            raise HelpdeskServiceError(
                HELPDESK_ALREADY_CLAIMED,
                '工单已被 {0} 认领'.format(case.get('owner_user_id')))
        if not str(actor or '').strip():
            raise HelpdeskServiceError(HELPDESK_OWNER_REQUIRED, '认领人不能为空')
        now = now_str()
        started = self._transaction(commit)
        try:
            tenant_scoped_execute(self._ds, 
                'UPDATE cases SET owner_user_id = ?, updated_at = ?, '
                'updated_by = ? WHERE id = ? AND tenant_id = ?',
                [actor, now, actor, case_id, self._tenant_id])
            if started and commit:
                self._ds.commit()
        except Exception:
            if started:
                self._ds.rollback()
            raise
        case = self._load_case(case_id)
        if str(case.get('stage')) == 'triage':
            return self._cases.set_stage(
                case_id, 'assigned', actor=actor, allow_regress=False,
                commit=commit)
        return case

    def assign(self, case_id: Any, owner_user_id: str, actor: str = '',
               org_id: Any = None, commit: bool = True) -> Dict[str, Any]:
        """分派/改派：只改责任人/组织，不重算首响与解决时限（D-B6-06）。"""
        case = self._load_case(case_id)
        self._require_open(case)
        owner = str(owner_user_id or '').strip()
        if not owner:
            raise HelpdeskServiceError(HELPDESK_OWNER_REQUIRED, '责任人不能为空')
        now = now_str()
        fields = ['owner_user_id = ?', 'updated_at = ?', 'updated_by = ?']
        params: List[Any] = [owner, now, actor]
        if org_id not in (None, ''):
            fields.append('org_id = ?')
            params.append(org_id)
        params.extend([case_id, self._tenant_id])
        started = self._transaction(commit)
        try:
            tenant_scoped_execute(self._ds, 
                'UPDATE cases SET {0} WHERE id = ? AND tenant_id = ?'.format(
                    ', '.join(fields)), params)
            if started and commit:
                self._ds.commit()
        except Exception:
            if started:
                self._ds.rollback()
            raise
        case = self._load_case(case_id)
        if str(case.get('stage')) == 'triage':
            return self._cases.set_stage(
                case_id, 'assigned', actor=actor, allow_regress=False,
                commit=commit)
        return case

    def escalate(self, case_id: Any, severity: str, actor: str = '',
                 reason: str = '', commit: bool = True) -> Dict[str, Any]:
        """升级：只允许提高严重度；不改变 SLA 时间戳。"""
        case = self._load_case(case_id)
        self._require_open(case)
        target = str(severity or '').strip()
        if target not in SEVERITIES:
            raise HelpdeskServiceError(
                HELPDESK_SEVERITY_INVALID,
                'severity={0!r} 非法'.format(severity))
        current = str(case.get('severity') or 'minor')
        if _SEVERITY_RANK[target] <= _SEVERITY_RANK.get(current, 1):
            raise HelpdeskServiceError(
                HELPDESK_SEVERITY_INVALID,
                '升级只允许提高严重度（{0} → {1}）'.format(current, target))
        now = now_str()
        started = self._transaction(commit)
        try:
            tenant_scoped_execute(self._ds, 
                'UPDATE cases SET severity = ?, updated_at = ?, '
                'updated_by = ? WHERE id = ? AND tenant_id = ?',
                [target, now, actor, case_id, self._tenant_id])
            if started and commit:
                self._ds.commit()
        except Exception:
            if started:
                self._ds.rollback()
            raise
        if str(reason or '').strip():
            self.add_internal_note(
                case_id, '升级为 {0}：{1}'.format(target, reason), actor=actor)
        return self._load_case(case_id)

    # ──────────────────────────────────────────────────────────────
    # 4. 解决 / 关闭 / 重开
    # ──────────────────────────────────────────────────────────────

    def resolve(self, case_id: Any, note: str, actor: str = '',
                close_code: Optional[str] = None,
                commit: bool = True) -> Dict[str, Any]:
        case = self._load_case(case_id)
        self._require_open(case)
        if not str(note or '').strip():
            raise HelpdeskServiceError(
                HELPDESK_NOTE_REQUIRED, '解决说明不能为空')
        cfg = self._cfg(case)
        config = self._require_profile(cfg)
        close_codes = list(config.get('close_codes') or [])
        if close_code:
            if close_codes and close_code not in close_codes:
                raise HelpdeskServiceError(
                    HELPDESK_CLOSE_CODE_INVALID,
                    '关闭原因 {0!r} 不在类型 {1} 的 close_codes 内'.format(
                        close_code, cfg.code))
        elif close_codes and cfg.close_requires_verification:
            raise HelpdeskServiceError(
                HELPDESK_CLOSE_CODE_INVALID, '该类型解决时必须提供关闭原因')

        if case.get('status') == 'open':
            case = self._cases.begin_processing(case_id, actor=actor,
                                                commit=commit)
        resolved = self._cases.resolve_case(
            case_id, close_code=close_code, note=note, actor=actor,
            commit=commit)
        if str(resolved.get('stage')) == 'resolved':
            return resolved
        return self._cases.set_stage(
            case_id, 'resolved', actor=actor, allow_regress=False,
            commit=commit)

    def close(self, case_id: Any, actor: str = '',
              commit: bool = True) -> Dict[str, Any]:
        case = self._load_case(case_id)
        if case.get('status') != 'resolved':
            raise HelpdeskServiceError(
                HELPDESK_STATE_INVALID,
                '仅已解决工单可关闭（当前 {0!r}）'.format(case.get('status')))
        try:
            return self._cases.close_case(case_id, actor=actor, commit=commit)
        except CaseError as exc:
            raise HelpdeskServiceError(
                getattr(exc, 'code', HELPDESK_STATE_INVALID), str(exc))

    def reopen(self, case_id: Any, reason: str, actor: str = '',
               commit: bool = True) -> Dict[str, Any]:
        case = self._load_case(case_id)
        if case.get('status') not in ('resolved', 'closed'):
            raise HelpdeskServiceError(
                HELPDESK_STATE_INVALID,
                '仅已解决/已关闭工单可重开（当前 {0!r}）'.format(
                    case.get('status')))
        if not str(reason or '').strip():
            raise HelpdeskServiceError(HELPDESK_NOTE_REQUIRED, '重开必须填写原因')
        cfg = self._cfg(case)
        config = self._require_profile(cfg)
        days = config.get('reopen_days')
        if days is None:
            raise HelpdeskServiceError(
                HELPDESK_CONFIG_MISSING,
                '类型 {0} 未声明 reopen_days'.format(cfg.code))
        base = case.get('resolved_at') or case.get('closed_at')
        if base:
            deadline = _parse_dt(base) + timedelta(days=int(days))
            if datetime.now() > deadline:
                raise HelpdeskServiceError(
                    HELPDESK_REOPEN_WINDOW,
                    '已超过 {0} 天重开窗口（基准 {1}）'.format(days, base))
        if int(case.get('reopen_count') or 0) >= MAX_REOPEN_COUNT:
            raise HelpdeskServiceError(
                HELPDESK_REOPEN_LIMIT,
                '重开次数已达上限 {0}'.format(MAX_REOPEN_COUNT))

        if case.get('status') == 'closed':
            self._cases.reopen_case(case_id, reason, actor=actor, commit=commit)
            self._cases.begin_processing(case_id, actor=actor, commit=commit)
        else:
            self._cases.resume_case(case_id, reason, actor=actor, commit=commit)
        return self._cases.set_stage(
            case_id, 'in_progress', actor=actor, allow_regress=True,
            commit=commit)

    # ──────────────────────────────────────────────────────────────
    # 5. CSAT
    # ──────────────────────────────────────────────────────────────

    def submit_csat(self, case_id: Any, score: Any, comment: str = '',
                    actor: str = '', commit: bool = True) -> Dict[str, Any]:
        case = self._load_case(case_id)
        cfg = self._cfg(case)
        config = self._require_profile(cfg)
        if not config.get('csat_enabled'):
            raise HelpdeskServiceError(
                HELPDESK_CSAT_DISABLED,
                '类型 {0} 未开启满意度'.format(cfg.code))
        if case.get('status') not in ('resolved', 'closed'):
            raise HelpdeskServiceError(
                HELPDESK_CSAT_STATE, '仅已解决/已关闭工单可提交满意度')
        if case.get('csat_submitted_at'):
            raise HelpdeskServiceError(
                HELPDESK_CSAT_DUPLICATE, '满意度已提交，不能重复提交')
        try:
            value = int(score)
        except (TypeError, ValueError):
            raise HelpdeskServiceError(HELPDESK_CSAT_SCORE, '满意度分值必须为 1–5')
        if value < 1 or value > 5:
            raise HelpdeskServiceError(HELPDESK_CSAT_SCORE, '满意度分值必须为 1–5')
        now = now_str()
        started = self._transaction(commit)
        try:
            tenant_scoped_execute(self._ds, 
                'UPDATE cases SET csat_score = ?, csat_comment = ?, '
                'csat_submitted_at = ?, updated_at = ?, updated_by = ? '
                'WHERE id = ? AND tenant_id = ? AND csat_submitted_at IS NULL',
                [value, comment or None, now, now, actor, case_id,
                 self._tenant_id])
            if started and commit:
                self._ds.commit()
        except Exception:
            if started:
                self._ds.rollback()
            raise
        return self._load_case(case_id)

    # ──────────────────────────────────────────────────────────────
    # 6. 动作可用性（供 T6 工作台 / API 下发，前端不硬编码状态）
    # ──────────────────────────────────────────────────────────────

    def available_actions(self, case_id: Any,
                          actor: str = '') -> List[Dict[str, Any]]:
        case = self._load_case(case_id)
        cfg = self._cfg(case)
        allowed = set(self._require_profile(cfg).get('allowed_actions') or [])
        status = str(case.get('status') or '')
        owner = str(case.get('owner_user_id') or '')
        open_state = status in ('open', 'in_progress')
        result: List[Dict[str, Any]] = []

        def add(code: str, enabled: bool, reason: str = '') -> None:
            if code in allowed:
                result.append({'code': code, 'enabled': enabled,
                               'reason': '' if enabled else reason})

        add('claim', open_state and not owner, '工单已认领或不在处理中')
        add('assign', open_state, '工单不在处理中')
        add('escalate', open_state and case.get('severity') != 'critical',
            '工单不在处理中或已达最高严重度')
        add('helpdesk_resolve', open_state, '工单不在处理中')
        add('helpdesk_close', status == 'resolved', '工单未解决')
        reopen_enabled, reopen_reason = self._reopen_allowed(case, cfg)
        add('helpdesk_reopen', reopen_enabled, reopen_reason)
        return result

    def _reopen_allowed(self, case: Dict[str, Any],
                        cfg: CaseTypeConfig) -> Tuple[bool, str]:
        status = str(case.get('status') or '')
        if status not in ('resolved', 'closed'):
            return False, '仅已解决/已关闭工单可重开'
        if int(case.get('reopen_count') or 0) >= MAX_REOPEN_COUNT:
            return False, '重开次数已达上限'
        days = (cfg.config or {}).get('reopen_days')
        base = case.get('resolved_at') or case.get('closed_at')
        if days is None or not base:
            return False, '缺少 reopen_days 或解决时间'
        if datetime.now() > _parse_dt(base) + timedelta(days=int(days)):
            return False, '已超过重开窗口'
        return True, ''

    # ──────────────────────────────────────────────────────────────
    # 7. SLA 扫描（T3：首响/解决超期通知、挂起不提醒、自动关闭、CSAT 邀请）
    # ──────────────────────────────────────────────────────────────

    def scan_sla(self, now: Any = None, actor: str = 'system',
                 commit: bool = True) -> Dict[str, Any]:
        """扫描一次服务台工单；幂等（事件走 dedupe_key，关闭走状态守卫）。

        返回本次实际触发的 id 列表：`first_response_overdue` /
        `resolution_overdue` / `auto_closed` / `csat_invited`。
        """
        now_dt = _parse_dt_or_none(now) or datetime.now()
        ensure_outbox_table(self._ds)
        started = self._transaction(commit)
        result: Dict[str, Any] = {
            'first_response_overdue': [],
            'resolution_overdue': [],
            'auto_closed': [],
            'csat_invited': [],
        }
        try:
            self._scan_overdue_notices(now_dt, result)
            self._scan_resolved(now_dt, actor, commit, result)
            if started and commit:
                self._ds.commit()
        except Exception:
            if started:
                self._ds.rollback()
            raise
        return result

    def _scan_overdue_notices(self, now_dt: datetime,
                              result: Dict[str, Any]) -> None:
        rows = tenant_scoped_query(self._ds, 
            'SELECT * FROM cases WHERE tenant_id = ? '
            "AND status IN ('open', 'in_progress')", [self._tenant_id])
        for case in rows:
            try:
                self._require_profile(self._cfg(case))
            except HelpdeskServiceError:
                continue  # 非服务台 profile 类型不归本作业管
            if self._on_hold(case.get('id')):
                continue  # 挂起期间不提醒
            case_id = case.get('id')
            first_due = _parse_dt_or_none(case.get('first_response_due_at'))
            if (first_due is not None and not case.get('first_responded_at')
                    and first_due <= now_dt):
                payload = build_case_event_payload(
                    CASE_OVERDUE,
                    case_id=case_id,
                    case_no=case.get('case_no'),
                    kind='first_response',
                    due_at=str(case.get('first_response_due_at')),
                    overdue_hours=int(
                        (now_dt - first_due).total_seconds() // 3600),
                    stage=case.get('stage'),
                    owner_user_id=case.get('owner_user_id'),
                    org_id=case.get('org_id'),
                )
                if self._enqueue_once(
                        _OVERDUE_CONTRACT, payload,
                        NOTIFY_KEY_FIRST_RESPONSE.format(case_id), case_id):
                    result['first_response_overdue'].append(case_id)
            res_due = _parse_dt_or_none(case.get('due_at'))
            if res_due is not None and res_due <= now_dt:
                payload = build_case_event_payload(
                    CASE_OVERDUE,
                    case_id=case_id,
                    case_no=case.get('case_no'),
                    kind='resolution',
                    due_at=str(case.get('due_at')),
                    overdue_hours=int(
                        (now_dt - res_due).total_seconds() // 3600),
                    stage=case.get('stage'),
                    owner_user_id=case.get('owner_user_id'),
                    org_id=case.get('org_id'),
                )
                if self._enqueue_once(
                        _OVERDUE_CONTRACT, payload,
                        NOTIFY_KEY_RESOLUTION.format(case_id), case_id):
                    result['resolution_overdue'].append(case_id)

    def _scan_resolved(self, now_dt: datetime, actor: str, commit: bool,
                       result: Dict[str, Any]) -> None:
        rows = tenant_scoped_query(self._ds, 
            'SELECT * FROM cases WHERE tenant_id = ? AND status = ?',
            [self._tenant_id, 'resolved'])
        csat_global = self._csat_globally_enabled()
        for case in rows:
            try:
                config = self._require_profile(self._cfg(case))
            except HelpdeskServiceError:
                continue
            if self._on_hold(case.get('id')):
                continue
            case_id = case.get('id')
            resolved_dt = _parse_dt_or_none(case.get('resolved_at'))
            if resolved_dt is None:
                continue
            close_days = config.get('close_after_days')
            if (close_days is not None
                    and resolved_dt + timedelta(days=int(close_days)) < now_dt):
                try:
                    self._cases.close_case(case_id, actor=actor, commit=commit)
                    result['auto_closed'].append(case_id)
                except CaseError:
                    pass  # 关闭门禁未满足（如需证据/验证）时跳过，不阻塞扫描
            if (csat_global and config.get('csat_enabled')
                    and not case.get('csat_submitted_at')
                    and resolved_dt + timedelta(
                        days=CSAT_INVITE_DELAY_DAYS) <= now_dt):
                payload = build_case_event_payload(
                    CASE_CSAT_INVITED,
                    case_id=case_id,
                    case_no=case.get('case_no'),
                    opened_by=case.get('opened_by'),
                    resolved_at=str(case.get('resolved_at')),
                )
                if self._enqueue_once(
                        _CSAT_CONTRACT, payload,
                        NOTIFY_KEY_CSAT.format(case_id), case_id):
                    result['csat_invited'].append(case_id)

    # ──────────────────────────────────────────────────────────────
    # 8. 员工自助边界（T4：仅本人 + INTERNAL 双重过滤）
    # ──────────────────────────────────────────────────────────────

    def _employee_case(self, case_id: Any, opened_by: str) -> Dict[str, Any]:
        """员工侧取工单：opened_by 必须等于当前用户，否则按不存在处理。"""
        case = self._load_case(case_id)
        if str(case.get('opened_by') or '') != str(opened_by or '').strip():
            raise HelpdeskServiceError(
                HELPDESK_CASE_NOT_FOUND,
                '工单不存在: {0!r}'.format(case_id))
        return case

    def list_messages(self, case_id: Any,
                      include_internal: bool = False) -> List[Dict[str, Any]]:
        """代理侧时间线：按可见域过滤（INTERNAL 仅授权代理人可见）。"""
        case = self._load_case(case_id)
        clauses = ['tenant_id = ?', 'case_id = ?']
        params: List[Any] = [self._tenant_id, case.get('id')]
        if not include_internal:
            clauses.append('visibility = ?')
            params.append(VISIBILITY_PUBLIC)
        rows = tenant_scoped_query(self._ds, 
            'SELECT * FROM case_messages WHERE {0} '
            'ORDER BY created_at, id'.format(' AND '.join(clauses)), params)
        result: List[Dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            if (not include_internal and
                    str(item.get('visibility') or '') != VISIBILITY_PUBLIC):
                continue
            result.append(item)
        return result

    def list_help_types(self, org_id: Any = None) -> List[Dict[str, Any]]:
        """自助入口可建单类型：仅返回声明了服务台 profile 的 case_type。"""
        rows = tenant_scoped_query(self._ds, 
            'SELECT * FROM case_types WHERE tenant_id = ? AND status = ? '
            'ORDER BY sort_order, id', [self._tenant_id, 'active'])
        result: List[Dict[str, Any]] = []
        for row in rows:
            cfg = CaseTypeConfig.from_row(row)
            config = dict(cfg.config or {})
            if HELPDESK_PROFILE_KEY not in config:
                continue
            eligible = [int(item) for item in (config.get('eligible_org_types') or [])]
            if eligible and org_id not in (None, ''):
                try:
                    if int(org_id) not in eligible:
                        continue
                except (TypeError, ValueError):
                    pass
            reasons: List[Dict[str, str]] = []
            enum_type_id = row.get('reason_enum_type_id')
            if enum_type_id:
                values = tenant_scoped_query(self._ds, 
                    'SELECT code, name FROM enum_values WHERE enum_type_id = ? '
                    'AND is_active = 1 ORDER BY sort_order, id', [enum_type_id])
                reasons = [
                    {'value': str(item.get('code')),
                     'label': str(item.get('name') or item.get('code'))}
                    for item in values if item.get('code')
                ]
            result.append({
                'code': row.get('code'),
                'name': row.get('name') or row.get('code'),
                'description': row.get('description') or '',
                'domain': row.get('domain') or '',
                'kb_category': str(config.get('kb_category') or ''),
                'default_severity': row.get('default_severity') or 'minor',
                'reasons': reasons,
            })
        return result

    def employee_open_ticket(self, payload: Dict[str, Any], opened_by: str,
                             author_name: str = '', org_id: Any = None,
                             commit: bool = True) -> Dict[str, Any]:
        """员工自助建单：强制 PORTAL 渠道、请求人=当前用户、不可自设机密/严重度/责任人。"""
        opened_by = str(opened_by or '').strip()
        if not opened_by:
            raise HelpdeskServiceError(
                HELPDESK_REQUESTER_REQUIRED, '缺少当前用户（请求人）')
        data = dict(payload or {})
        for key in ('confidential', 'owner_user_id', 'severity', 'channel'):
            data.pop(key, None)
        if author_name:
            data['author_name'] = author_name
        if org_id not in (None, ''):
            data['org_id'] = org_id
        return self.open_ticket(
            dict(data, channel='PORTAL', source_object_type='employee',
                 source_object_id=opened_by),
            actor=opened_by, commit=commit)

    def list_my_cases(self, opened_by: str, status: Optional[str] = None,
                      limit: int = 20) -> List[Dict[str, Any]]:
        """我的工单列表（仅 opened_by=当前用户）。"""
        opened_by = str(opened_by or '').strip()
        if not opened_by:
            return []
        try:
            limit_value = max(1, min(int(limit), 100))
        except (TypeError, ValueError):
            limit_value = 20
        clauses = ['tenant_id = ?', 'opened_by = ?']
        params: List[Any] = [self._tenant_id, opened_by]
        if status:
            clauses.append('status = ?')
            params.append(str(status).strip())
        return tenant_scoped_query(self._ds, 
            'SELECT * FROM cases WHERE {0} '
            'ORDER BY opened_at DESC, id DESC LIMIT ?'.format(
                ' AND '.join(clauses)),
            params + [limit_value])

    def employee_case_detail(self, case_id: Any,
                             opened_by: str) -> Dict[str, Any]:
        """员工工单详情：仅本人 + 仅 PUBLIC 消息（SQL 与结果侧双重过滤）。"""
        case = self._employee_case(case_id, opened_by)
        rows = tenant_scoped_query(self._ds, 
            'SELECT * FROM case_messages WHERE tenant_id = ? AND case_id = ? '
            'AND visibility = ? ORDER BY created_at, id',
            [self._tenant_id, case.get('id'), VISIBILITY_PUBLIC])
        messages = [dict(row) for row in rows
                    if str(row.get('visibility')) == VISIBILITY_PUBLIC]
        cfg = self._cfg(case)
        config = self._require_profile(cfg)
        status = str(case.get('status') or '')
        csat_enabled = (bool(config.get('csat_enabled'))
                        and self._csat_globally_enabled())
        csat_submitted = bool(case.get('csat_submitted_at'))
        reopen_enabled, reopen_reason = self._reopen_allowed(case, cfg)
        close_enabled = status == 'resolved'
        csat_ready = csat_enabled and status in ('resolved', 'closed')
        if not csat_enabled:
            csat_reason = '该类型未开启满意度'
        elif csat_submitted:
            csat_reason = '满意度已提交'
        elif not csat_ready:
            csat_reason = '仅已解决/已关闭工单可提交满意度'
        else:
            csat_reason = ''
        return {
            'case': case,
            'messages': messages,
            'csat': {
                'enabled': csat_enabled,
                'submitted': csat_submitted,
                'score': case.get('csat_score'),
                'comment': case.get('csat_comment'),
                'submitted_at': case.get('csat_submitted_at'),
            },
            'available_actions': [
                {'code': 'close', 'enabled': close_enabled,
                 'reason': '' if close_enabled else '仅已解决工单可关闭'},
                {'code': 'reopen', 'enabled': bool(reopen_enabled),
                 'reason': reopen_reason},
                {'code': 'csat',
                 'enabled': csat_ready and not csat_submitted,
                 'reason': csat_reason},
            ],
        }

    def employee_post_message(self, case_id: Any, body: str, opened_by: str,
                              author_name: str = '',
                              commit: bool = True) -> Dict[str, Any]:
        """员工回复：强制 PUBLIC + EMPLOYEE 方向。"""
        self._employee_case(case_id, opened_by)
        return self.post_message(
            case_id, body, visibility=VISIBILITY_PUBLIC,
            direction=DIRECTION_EMPLOYEE, actor=str(opened_by),
            author_name=author_name, commit=commit)

    def employee_close(self, case_id: Any, opened_by: str,
                       commit: bool = True) -> Dict[str, Any]:
        self._employee_case(case_id, opened_by)
        return self.close(case_id, actor=str(opened_by), commit=commit)

    def employee_reopen(self, case_id: Any, reason: str, opened_by: str,
                        commit: bool = True) -> Dict[str, Any]:
        self._employee_case(case_id, opened_by)
        return self.reopen(case_id, reason, actor=str(opened_by),
                           commit=commit)

    def employee_submit_csat(self, case_id: Any, score: Any, comment: str = '',
                             opened_by: str = '',
                             commit: bool = True) -> Dict[str, Any]:
        self._employee_case(case_id, opened_by)
        return self.submit_csat(case_id, score, comment=comment,
                                actor=str(opened_by), commit=commit)

    def _on_hold(self, case_id: Any) -> bool:
        rows = tenant_scoped_query(self._ds, 
            "SELECT 1 FROM holds WHERE tenant_id = ? AND object_type = 'case' "
            'AND record_id = ? AND released_at IS NULL LIMIT 1',
            [self._tenant_id, case_id])
        return bool(rows)

    def _csat_globally_enabled(self) -> bool:
        value = read_parameter(self._ds, PARAM_CSAT_ENABLED, True)
        if isinstance(value, bool):
            return value
        if value is None:
            return True
        return str(value).strip().lower() not in ('0', 'false', 'no', 'off')

    def _enqueue_once(self, contract: PublisherContract, payload: Dict[str, Any],
                      dedupe_key: str, entity_id: Any) -> bool:
        """幂等入队；返回是否真正新增了事件行。"""
        existing = tenant_scoped_query(self._ds, 
            'SELECT event_id FROM event_outbox WHERE dedupe_key = ? LIMIT 1',
            [dedupe_key])
        if existing:
            return False
        event_id = enqueue_event(
            self._ds, contract, entity_id, payload, dedupe_key=dedupe_key)
        return event_id is not None


def _parse_dt_or_none(value: Any) -> Optional[datetime]:
    if isinstance(value, datetime):
        return value
    text = str(value or '').strip().replace('T', ' ')
    if not text:
        return None
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%d'):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def _parse_dt(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value
    text = str(value or '').strip()
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%dT%H:%M:%S', '%Y-%m-%d'):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return datetime.now()
