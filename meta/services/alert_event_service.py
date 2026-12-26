# -*- coding: utf-8 -*-
"""平台统一告警服务（PTOM S1）：唯一写入口 + 读模型白名单。

真源：meta/schemas/alert_event.yaml / alert_type_profile.yaml；
spec-platform-task-case-workflow-model §15.4.1（API 契约）+ §16.3.1（report
event_action 三动作规则 / 原子 upsert / reopen_count）。

口径:
  · **唯一写入口**：24 个旧 task_kind 告警写者一律改走 ``report()``；
    本服务**不写 tasks**（OC-08 白名单外）。
  · **幂等键 = (tenant_id, alert_key)**：``alert_key`` 由写者沿用原 tasks.code
    生成算法，本服务不改变幂等键（§15.7 风险 2）。
  · **event_action 三动作**（§16.3.1 定稿表）：
      - trigger：命中 open/acknowledged 只增 occurrences（severity 入参覆盖、
        payload 覆盖）；命中终态（resolved/ignored/expired）走 ``alert_reopen``
        （occurrences+1 / reopen_count+1、acknowledged/resolved 人时清空）；
        未命中 INSERT status='open'。
      - resolve：命中 open/acknowledged 走 ``alert_resolve``；命中终态
        ``{dropped: true, reason: ALREADY_TERMINAL}``；未命中
        ``{dropped: true, reason: NO_OPEN_ALERT}``（不落库，对齐 PagerDuty）。
      - acknowledge：命中 open 走 ``alert_acknowledge``；已 acknowledged
        ``{changed: false}``；终态/未命中 dropped 同 resolve。
  · **状态流转统一走 apply_state**（transitions 单一真源 + CAS 并发校验），
    不手写 ``UPDATE ... SET status``（test_status_write_boundary）。
  · **审计**：创建/聚合/重开/流转经 write_business_audit 落 audit_logs；
    审计失败仅记日志不阻断（告警管道可用性优先，与 §16.3.1 审计口径一致）。
  · **事件**：alert.triggered / alert.aggregated / alert.reopened /
    alert.resolved / alert.acknowledged 经 outbox（无表短路，不阻断业务写）。
"""

import json
from typing import Any, Dict, Iterable, Optional

from meta.core.event_names import (
    ALERT_ACKNOWLEDGED,
    ALERT_AGGREGATED,
    ALERT_REOPENED,
    ALERT_RESOLVED,
    ALERT_TRIGGERED,
)
from meta.core.alert_type_profile import (
    ALERT_TYPE_DISABLED,
    ALERT_TYPE_UNKNOWN,
    AlertTypeProfileError,
    load_profile,
)
from meta.core.coercion import is_blank, now_iso
from meta.core.state_action import apply_state
from meta.core.transition_engine import find_transition
from meta.core.transition_service import TransitionConflict
from meta.services.external_worker_account_service import _tenant_scoped_query

TABLE = 'alert_events'

#: 「终态」判定（§16.3.1 report(event_action) 规则）：三态均可 alert_reopen 重开
TERMINAL_STATES = frozenset({'resolved', 'ignored', 'expired'})

#: 动作别名 → transitions.action（§15.4.1 动作映射）
ACTION_ALIASES = {
    'acknowledge': 'alert_acknowledge',
    'ack': 'alert_acknowledge',
    'resolve': 'alert_resolve',
    'ignore': 'alert_ignore',
    'expire': 'alert_expire',
    'reopen': 'alert_reopen',
    'escalate': 'alert_escalate',
}

#: report() 落库列（payload 内不落列，JSON 序列化后整列存）
_INSERT_COLUMNS = (
    'tenant_id', 'alert_key', 'alert_type', 'severity', 'status', 'biz_type',
    'biz_id', 'source', 'title', 'summary', 'payload', 'occurrences',
    'reopen_count', 'first_seen_at', 'last_seen_at', 'created_by', 'created_at',
    'updated_at',
)


class AlertEventError(ValueError):
    """告警服务错误（机器可读 code；§15.4.1 错误码清单）。"""

    def __init__(self, code: str, message: str,
                 details: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}


def _transition_error(exc: TransitionConflict) -> AlertEventError:
    return AlertEventError(
        getattr(exc, 'code', '') or 'INVALID_TRANSITION', str(exc))


def _emit(ds, event_name: str, entity_id: Optional[int],
          payload: Dict[str, Any], fingerprint: Any) -> None:
    """经 outbox 发布平台告警事件；无 outbox 表（单测 fixture）短路不阻断。"""
    try:
        from meta.core.event_outbox import emit_platform_event

        emit_platform_event(
            ds, event_name, EVENT_ENTITY, entity_id, payload,
            dedupe_suffix=fingerprint)
    except Exception:  # noqa: BLE001 - 事件管道可用性优先（spec §15.7 风险 4）
        pass


def _write_audit(ds, alert: Dict[str, Any], action: str, *,
                 actor: str = 'system', from_status: Optional[str] = None,
                 to_status: Optional[str] = None,
                 remark: Optional[str] = None) -> None:
    """写业务审计（write_business_audit 统一出口；失败不阻断告警管道）。"""
    try:
        from meta.core.audit_service import write_business_audit

        write_business_audit(
            ds, 'alert_event', alert.get('id'), action, user_id=actor,
            extra={
                'audit_object_key': alert.get('alert_key'),
                'audit_object_display_name': alert.get('title'),
                'from_status': from_status,
                'to_status': to_status,
                'remark': remark,
            })
    except Exception:  # noqa: BLE001
        pass


def _load_by_key(ds, alert_key: str) -> Optional[Dict[str, Any]]:
    rows = _tenant_scoped_query(
        ds, 'SELECT * FROM alert_events WHERE alert_key = ?', [alert_key],
        TABLE)
    return rows[0] if rows else None


def _load_by_id(ds, alert_event_id: int) -> Optional[Dict[str, Any]]:
    rows = _tenant_scoped_query(
        ds, 'SELECT * FROM alert_events WHERE id = ?', [alert_event_id], TABLE)
    return rows[0] if rows else None


def _default_severity(ds, alert_type: str, incoming: Any) -> str:
    if not is_blank(incoming):
        return str(incoming)
    profile = load_profile(ds, alert_type)
    return str(profile.get('severity') or 'minor')


def report(ds, alert_type: str, alert_key: str, *,
           biz_type: str = '', biz_id: str = '', title: str = '',
           summary: str = '', payload: Optional[Dict[str, Any]] = None,
           severity: Optional[str] = None, source: str = 'service',
           event_action: str = 'trigger', actor: str = 'system',
           tenant_id: Optional[int] = None) -> Dict[str, Any]:
    """上报告警（§16.3.1 report(event_action) 三动作规则；唯一写入口）。

    Args:
        event_action: ``trigger``（默认）/ ``resolve`` / ``acknowledge``。

    Returns:
        ``{alert_event_id, alert_key, status, created, reopened, dropped,
        dropped_reason, occurrences, reopen_count, severity, changed}``。
    """
    if is_blank(alert_key):
        raise AlertEventError('ALERT_KEY_REQUIRED', 'alert_key 不能为空')
    if is_blank(alert_type):
        raise AlertEventError('ALERT_TYPE_UNKNOWN', 'alert_type 不能为空')

    # 配置校验：未知 / 停用拒绝新告警（幂等命中可只增 occurrences ——
    # 停用类型仅在「已有在途行」时放行聚合，见下方分支）
    try:
        profile = load_profile(ds, alert_type)
    except AlertTypeProfileError as exc:
        if exc.code == ALERT_TYPE_UNKNOWN:
            raise AlertEventError('ALERT_TYPE_UNKNOWN', exc.message,
                                  exc.details) from exc
        # ALERT_TYPE_DISABLED：先看是否已有在途行
        profile = None

    existing = _load_by_key(ds, alert_key)

    if profile is None:  # 停用类型
        if existing is None:
            raise AlertEventError('ALERT_TYPE_DISABLED',
                                  '告警类型已停用: %s' % alert_type,
                                  {'alert_type': alert_type})
        # 幂等命中：仅允许聚合 / dropped，不重开（§15.2.2 is_enabled 口径）
        if event_action == 'trigger' and existing.get('status') not in (
                'open', 'acknowledged'):
            return _result(existing, dropped=True,
                           dropped_reason='ALERT_TYPE_DISABLED')

    action = event_action if event_action in ('trigger', 'resolve',
                                              'acknowledge') else 'trigger'
    if action == 'trigger':
        return _report_trigger(ds, existing, alert_type, alert_key, profile,
                               biz_type=biz_type, biz_id=biz_id, title=title,
                               summary=summary, payload=payload,
                               severity=severity, source=source, actor=actor,
                               tenant_id=tenant_id)
    if action == 'resolve':
        return _report_resolve(ds, existing, actor=actor, remark=summary)
    return _report_acknowledge(ds, existing, actor=actor)


def _result(alert: Dict[str, Any], *, created: bool = False,
            reopened: bool = False, dropped: bool = False,
            dropped_reason: Optional[str] = None,
            changed: Optional[bool] = None) -> Dict[str, Any]:
    out = {
        'alert_event_id': alert.get('id'),
        'alert_key': alert.get('alert_key'),
        'status': alert.get('status'),
        'created': created,
        'reopened': reopened,
        'dropped': dropped,
        'dropped_reason': dropped_reason,
        'occurrences': alert.get('occurrences'),
        'reopen_count': alert.get('reopen_count'),
        'severity': alert.get('severity'),
    }
    if changed is not None:
        out['changed'] = changed
    return out


def _report_trigger(ds, existing, alert_type, alert_key, profile, *,
                    biz_type, biz_id, title, summary, payload, severity,
                    source, actor, tenant_id):
    """trigger：新建 / 聚合 / 重开三路（§16.3.1 第一行）。"""
    now = now_iso()
    tenant = tenant_id
    if tenant is None:
        from meta.core.tenant_context import current_tenant_id

        tenant = current_tenant_id() or 1
    incoming_severity = None if is_blank(severity) else str(severity)

    if existing is None:
        # 配置校验只在新建时强约束（未知/停用拒绝）
        default_sev = str((profile or {}).get('severity') or 'minor')
        row_severity = incoming_severity or default_sev
        cursor = ds.execute(
            'INSERT INTO alert_events (%s) VALUES (%s)' % (
                ', '.join(_INSERT_COLUMNS),
                ', '.join('?' for _ in _INSERT_COLUMNS)),
            [tenant, alert_key, alert_type, row_severity, 'open',
             biz_type or None, _str_or_none(biz_id), source or 'service',
             title or alert_key, summary or None,
             _dump_payload(payload, None), 1, 0, now, now, actor, now, now])
        row = _load_by_id(ds, cursor.lastrowid)
        _write_audit(ds, row, 'alert_create', actor=actor,
                     to_status='open', remark=title)
        _emit(ds, ALERT_TRIGGERED, row.get('id'), {
            'alert_event_id': row.get('id'), 'alert_key': alert_key,
            'alert_type': alert_type, 'severity': row_severity,
            'biz_type': biz_type, 'biz_id': biz_id, 'source': source,
        }, '%s:%s' % (alert_key, 'created'))
        return _result(row, created=True)

    status = existing.get('status')
    if status not in TERMINAL_STATES:
        # 聚合：occurrences+1 / last_seen_at=now；severity/payload 入参覆盖
        new_occ = int(existing.get('occurrences') or 0) + 1
        new_sev = incoming_severity or existing.get('severity')
        ds.execute(
            'UPDATE alert_events SET occurrences = ?, last_seen_at = ?, '
            'severity = ?, payload = ?, updated_at = ?, updated_by = ? '
            'WHERE id = ?',
            [new_occ, now, new_sev, _dump_payload(payload, existing),
             now, actor, existing.get('id')])
        row = _load_by_id(ds, existing.get('id'))
        _write_audit(ds, row, 'alert_aggregate', actor=actor,
                     from_status=status, to_status=status,
                     remark='occurrences=%s' % new_occ)
        _emit(ds, ALERT_AGGREGATED, row.get('id'), {
            'alert_event_id': row.get('id'), 'alert_key': alert_key,
            'occurrences': new_occ, 'severity': new_sev,
        }, '%s:%s' % (alert_key, new_occ))
        return _result(row)

    # 终态 → alert_reopen（§16.3.1：occurrences+1 / reopen_count+1 /
    # last_seen_at=now / acknowledged/resolved 人时清空重新确认）
    transition = find_transition('alert_event', status, 'alert_reopen')
    if transition is None or transition.to_state != 'open':
        raise AlertEventError(
            'INVALID_TRANSITION',
            '非法状态转换: alert_event.%s --alert_reopen--> open' % status)
    new_occ = int(existing.get('occurrences') or 0) + 1
    new_reopen = int(existing.get('reopen_count') or 0) + 1
    new_sev = incoming_severity or _default_severity(ds, alert_type, None)
    row_sev = new_sev or existing.get('severity')
    extra = {
        'occurrences': new_occ,
        'reopen_count': new_reopen,
        'last_seen_at': now,
        'severity': row_sev,
        'payload': _dump_payload(payload, existing),
        'acknowledged_by': None,
        'acknowledged_at': None,
        'resolved_by': None,
        'resolved_at': None,
        'updated_by': actor,
        'updated_at': now,
    }
    apply_state(ds, 'alert_event', TABLE, 'alert_reopen', existing.get('id'),
                extra_fields=extra, record=existing,
                error_factory=_transition_error)
    row = _load_by_id(ds, existing.get('id'))
    _write_audit(ds, row, 'alert_reopen', actor=actor, from_status=status,
                 to_status='open',
                 remark='resolved_by=%s' % (existing.get('resolved_by') or ''))
    _emit(ds, ALERT_REOPENED, row.get('id'), {
        'alert_event_id': row.get('id'), 'alert_key': alert_key,
        'from_status': status, 'reopen_count': new_reopen,
        'occurrences': new_occ, 'severity': row_sev,
    }, '%s:%s' % (alert_key, new_reopen))
    return _result(row, reopened=True)


def _report_resolve(ds, existing, *, actor, remark=None):
    """resolve：命中 open/acknowledged 走 alert_resolve；终态/未命中 dropped。"""
    if existing is None:
        return {'alert_event_id': None, 'dropped': True,
                'dropped_reason': 'NO_OPEN_ALERT', 'created': False,
                'reopened': False}
    status = existing.get('status')
    if status in TERMINAL_STATES:
        return _result(existing, dropped=True,
                       dropped_reason='ALREADY_TERMINAL')
    row = _transition_to(ds, existing, 'alert_resolve', 'resolved', actor,
                         remark=remark)
    _emit(ds, ALERT_RESOLVED, row.get('id'), {
        'alert_event_id': row.get('id'), 'alert_key': row.get('alert_key'),
        'resolved_by': actor,
    }, '%s:%s' % (row.get('alert_key'), actor))
    out = _result(row, changed=True)
    return out


def _report_acknowledge(ds, existing, *, actor):
    """acknowledge：open→alert_acknowledge；已 acknowledged no-op；终态 dropped。"""
    if existing is None:
        return {'alert_event_id': None, 'dropped': True,
                'dropped_reason': 'NO_OPEN_ALERT', 'created': False,
                'reopened': False}
    status = existing.get('status')
    if status in TERMINAL_STATES:
        return _result(existing, dropped=True,
                       dropped_reason='ALREADY_TERMINAL')
    if status == 'acknowledged':
        return _result(existing, changed=False)
    now = now_iso()
    row = _transition_to(
        ds, existing, 'alert_acknowledge', 'acknowledged', actor,
        extra={'acknowledged_by': actor, 'acknowledged_at': now})
    _emit(ds, ALERT_ACKNOWLEDGED, row.get('id'), {
        'alert_event_id': row.get('id'), 'alert_key': row.get('alert_key'),
        'acknowledged_by': actor,
    }, '%s:%s' % (row.get('alert_key'), actor))
    return _result(row, changed=True)


def _transition_to(ds, alert: Dict[str, Any], action: str, target: str,
                   actor: str, *, extra: Optional[Dict[str, Any]] = None,
                   remark: Optional[str] = None) -> Dict[str, Any]:
    """声明边校验 + apply_state（CAS）；写 resolved/acknowledged 人时快照。"""
    status = alert.get('status')
    transition = find_transition('alert_event', status, action)
    if transition is None or transition.to_state != target:
        raise AlertEventError(
            'INVALID_TRANSITION',
            '非法状态转换: alert_event.%s --%s--> %s' % (status, action, target))
    now = now_iso()
    fields = dict(extra or {})
    fields.setdefault('updated_by', actor)
    fields.setdefault('updated_at', now)
    if target == 'resolved':
        fields.setdefault('resolved_by', actor)
        fields.setdefault('resolved_at', now)
    if remark:
        fields.setdefault('summary', remark)
    apply_state(ds, 'alert_event', TABLE, action, alert.get('id'),
                extra_fields=fields, record=alert,
                error_factory=_transition_error)
    row = _load_by_id(ds, alert.get('id'))
    _write_audit(ds, row, action, actor=actor, from_status=status,
                 to_status=target, remark=remark)
    return row


def transition(ds, alert_event_id: int, action: str, *,
               actor: str = 'system', remark: str = '') -> Dict[str, Any]:
    """人工流转入口（§15.4.1）：动作别名映射 + 声明校验 + 人时快照。"""
    alert = _load_by_id(ds, alert_event_id)
    if alert is None:
        raise AlertEventError('ALERT_EVENT_NOT_FOUND',
                              '告警事件不存在: %s' % alert_event_id)
    mapped = ACTION_ALIASES.get(str(action))
    if mapped is None:
        raise AlertEventError('INVALID_TRANSITION', '未知动作: %s' % action)
    current = alert.get('status')
    target_map = {
        'alert_acknowledge': 'acknowledged', 'alert_resolve': 'resolved',
        'alert_ignore': 'ignored', 'alert_expire': 'expired',
        'alert_reopen': 'open', 'alert_escalate': 'acknowledged',
    }
    target = target_map[mapped]
    if current == target and mapped in ('alert_acknowledge',):
        return _result(alert, changed=False)
    if current == target:
        return _result(alert, changed=False)
    if current in TERMINAL_STATES and mapped != 'alert_reopen':
        raise AlertEventError(
            'INVALID_TRANSITION',
            '终态 %s 仅允许 reopen（当前动作 %s）' % (current, mapped))
    fields: Dict[str, Any] = {}
    now = now_iso()
    if mapped == 'alert_acknowledge':
        fields['acknowledged_by'] = actor
        fields['acknowledged_at'] = now
    if mapped == 'alert_resolve':
        fields['resolved_by'] = actor
        fields['resolved_at'] = now
    row = _transition_to(ds, alert, mapped, target, actor, extra=fields,
                         remark=remark or None)
    event_by_action = {
        'alert_resolve': ALERT_RESOLVED,
        'alert_acknowledge': ALERT_ACKNOWLEDGED,
        'alert_reopen': ALERT_REOPENED,
    }
    if mapped in event_by_action:
        _emit(ds, event_by_action[mapped], row.get('id'), {
            'alert_event_id': row.get('id'),
            'alert_key': row.get('alert_key'), 'actor': actor,
        }, '%s:%s' % (row.get('alert_key'), actor))
    return _result(row, changed=True)


def get(ds, *, alert_key: Optional[str] = None,
        alert_event_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """只读单条（§15.4.1 get）。"""
    if alert_key:
        return _load_by_key(ds, alert_key)
    if alert_event_id is not None:
        return _load_by_id(ds, alert_event_id)
    return None


def list_events(ds, *, alert_type: Optional[str] = None,
                severity: Optional[str] = None,
                status: Optional[str] = None,
                biz_type: Optional[str] = None,
                biz_id: Optional[str] = None, limit: int = 50,
                offset: int = 0) -> Dict[str, Any]:
    """只读列表（§15.4.1；last_seen_at DESC, id DESC；apply_tenant_scope）。"""
    where, params = [], []
    for column, value in (('alert_type', alert_type), ('severity', severity),
                          ('status', status), ('biz_type', biz_type),
                          ('biz_id', biz_id)):
        if value is not None and value != '':
            where.append('%s = ?' % column)
            params.append(value)
    clause = (' WHERE %s' % ' AND '.join(where)) if where else ''
    total_rows = _tenant_scoped_query(
        ds, 'SELECT COUNT(1) AS n FROM alert_events%s' % clause, params, TABLE)
    rows = _tenant_scoped_query(
        ds, 'SELECT * FROM alert_events%s ORDER BY last_seen_at DESC, '
            'id DESC LIMIT ? OFFSET ?' % clause,
        params + [int(limit), int(offset)], TABLE)
    return {'items': rows, 'total': int(total_rows[0]['n']) if total_rows else 0}


def _str_or_none(value: Any) -> Optional[str]:
    if value is None or str(value) == '':
        return None
    return str(value)


def _dump_payload(payload: Optional[Dict[str, Any]],
                  row: Optional[Dict[str, Any]]) -> Optional[str]:
    """payload 以最新快照覆盖；row 既有 payload 保留（聚合不丢旧上下文）。"""
    if payload:
        return json.dumps(payload, ensure_ascii=False, default=str)
    if row is not None:
        return row.get('payload')
    return None


EVENT_ENTITY = 'alert_event'
