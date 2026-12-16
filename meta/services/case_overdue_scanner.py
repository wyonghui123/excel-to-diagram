# -*- coding: utf-8 -*-
"""[K6 2026-11-20] 平台级 Case — 超期扫描（案件 / 动作 → case.overdue）。

依据: docs/specs/spec-platform-case-2026-11-19/spec.md §5.7
分层纪律:
- 只读业务表，**绝不修改任何业务状态**；命中只把 `case.overdue` 写入 outbox。
- 事件 payload / 幂等键只经 `case_kernel.events` 构造，不复制规则。
- 时间统一 `YYYY-MM-DD HH:MM:SS` 字符串比较（SQLite 字典序即时间序）。
- `enqueue_event` 不自行提交；本服务在无外层事务时自建事务并提交。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Optional, Tuple

from meta.core.case_kernel.events import case_event_dedupe_key
from meta.core.event_names import CASE_OVERDUE
from meta.core.event_outbox import (
    PublisherContract,
    ensure_outbox_table,
    enqueue_event,
)

#: 发布契约（平台库 / case 实体 / 手工触发，与 case_service 保持一致）
CASE_OVERDUE_CONTRACT = PublisherContract(
    app_id='platform', name=CASE_OVERDUE, entity='case', trigger='manual')

_TIME_FORMATS = ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%d')

#: 命中的案件状态（终态不扫）
OVERDUE_CASE_STATUSES_EXCLUDED = ('closed', 'cancelled')
#: 命中的动作状态（已终结 / 执行中的动作不扫）
OVERDUE_ACTION_STATUSES = ('proposed', 'approval_pending', 'approved')


def _coerce_dt(value: Any) -> Optional[datetime]:
    """容错解析时间；空值 / 非法格式返回 None（调用方跳过该行，不抛错）。"""
    if value is None or value == '':
        return None
    if isinstance(value, datetime):
        return value
    text = str(value).strip().replace('T', ' ')
    for fmt in _TIME_FORMATS:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(str(value).strip())
    except ValueError:
        return None


def _fmt(value: datetime) -> str:
    return value.isoformat(sep=' ', timespec='seconds')


class CaseOverdueScanner:
    """扫描超期案件 / 动作并向 outbox 入队 `case.overdue`（幂等）。"""

    def __init__(self, data_source: Any):
        self._ds = data_source

    def scan_overdue(self, now: Any = None) -> Dict[str, int]:
        """扫描一次；返回 `{'cases', 'actions', 'events'}` 统计。

        cases/actions = 本次查询到并尝试入队的行数；events = 实际入队条数
        （`dedupe_key` 已存在的幂等命中不计）。
        """
        now_dt = _coerce_dt(now) or datetime.now()
        now_text = _fmt(now_dt)

        ensure_outbox_table(self._ds)
        started = not self._ds.in_transaction
        if started:
            self._ds.begin_transaction()
        try:
            case_hits, case_events = self._scan_cases(now_text, now_dt)
            action_hits, action_events = self._scan_actions(now_text, now_dt)
            if started:
                self._ds.commit()
        except Exception:
            if started:
                self._ds.rollback()
            raise
        return {
            'cases': case_hits,
            'actions': action_hits,
            'events': case_events + action_events,
        }

    # ──────────────────────────────────────────────────────────────
    # 内部
    # ──────────────────────────────────────────────────────────────

    def _scan_cases(self, now_text: str, now_dt: datetime) -> Tuple[int, int]:
        rows = self._ds.query(
            'SELECT id, case_no, due_at FROM cases '
            "WHERE status NOT IN ('closed', 'cancelled') "
            'AND due_at IS NOT NULL AND due_at < ?',
            [now_text])
        hits = 0
        events = 0
        for row in rows:
            due_dt = _coerce_dt(row.get('due_at'))
            if due_dt is None:
                continue
            hits += 1
            case_id = row.get('id')
            due_text = _fmt(due_dt)
            payload = {
                'case_id': case_id,
                'case_no': row.get('case_no'),
                'due_at': due_text,
                'overdue_days': max(0, (now_dt - due_dt).days),
            }
            dedupe_key = case_event_dedupe_key(
                CASE_OVERDUE, case_id=case_id, due_at=due_text)
            if self._enqueue(payload, dedupe_key, case_id):
                events += 1
        return hits, events

    def _scan_actions(self, now_text: str, now_dt: datetime) -> Tuple[int, int]:
        from meta.core.tenant_sql_guard import tenant_condition
        c_clause, c_params = tenant_condition(
            'cases', self._ds, column_prefix='c.')
        c_extra = (' AND ' + c_clause) if c_clause else ''
        rows = self._ds.query(
            'SELECT a.id AS action_id, a.case_id AS case_id, '
            'a.action_code AS action_code, a.due_at AS action_due_at, '
            'c.case_no AS case_no, c.due_at AS case_due_at '
            'FROM case_actions a LEFT JOIN cases c ON c.id = a.case_id'
            + c_extra + ' '
            "WHERE a.status IN ('proposed', 'approval_pending', 'approved') "
            'AND a.due_at IS NOT NULL AND a.due_at < ?',
            list(c_params) + [now_text])
        hits = 0
        events = 0
        for row in rows:
            action_due_dt = _coerce_dt(row.get('action_due_at'))
            if action_due_dt is None:
                continue
            hits += 1
            case_id = row.get('case_id')
            action_due_text = _fmt(action_due_dt)
            case_due_dt = _coerce_dt(row.get('case_due_at'))
            case_due_text = _fmt(case_due_dt) if case_due_dt else None
            payload = {
                'case_id': case_id,
                'case_no': row.get('case_no'),
                'due_at': action_due_text,
                'overdue_days': max(0, (now_dt - action_due_dt).days),
                'action_id': row.get('action_id'),
                'action_code': row.get('action_code'),
            }
            dedupe_key = case_event_dedupe_key(
                CASE_OVERDUE,
                case_id=case_id,
                due_at=case_due_text or action_due_text,
                action_id=row.get('action_id'),
                action_due_at=action_due_text,
            )
            if self._enqueue(payload, dedupe_key, case_id):
                events += 1
        return hits, events

    def _enqueue(self, payload: Dict[str, Any], dedupe_key: str,
                 entity_id: Any) -> bool:
        """幂等入队；返回是否真正新增了事件行。"""
        existing = self._ds.query(
            'SELECT event_id FROM event_outbox WHERE dedupe_key = ? LIMIT 1',
            [dedupe_key])
        if existing:
            return False
        event_id = enqueue_event(
            self._ds, CASE_OVERDUE_CONTRACT, entity_id, payload,
            dedupe_key=dedupe_key)
        return event_id is not None
