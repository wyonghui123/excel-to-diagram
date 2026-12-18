# -*- coding: utf-8 -*-
"""平台审核发现与处理动作框架（PF-09）。

边界（边界评审结论，见清单 §PF-09）：
  · 审核/合规 finding 的唯一事实入口是本服务 + 业务域绑定的 finding 表；
  · 平台既有 exception_queue / hu_exceptions 属于集成/领域异常队列（重试、
    对账差异等），不与审核 finding 合并写入；跨域验证前不新增第二套 finding 表，
    由业务域通过 FindingSpec 绑定现有 finding 表；
  · finding 服务只写 finding 记录与状态，不直接 UPDATE 业务单据/行字段；
    业务投影通过注册的 projection 回调由业务投影服务完成，投影可重算。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from meta.core.domain_error import DomainError
from meta.core.domain_repo import (
    actor_label,
    audit,
    fetch_all,
    fetch_one,
    insert_row,
    now_iso,
    update_row,
)

DEFAULT_ACTION_STATUS: Dict[str, str] = {
    'waive': 'waived', 'waive_receipt': 'waived', 'waived': 'waived',
    'resolve': 'resolved', 'resolved': 'resolved', 'confirm': 'resolved',
    'reject': 'rejected', 'rejected': 'rejected', 'dismiss': 'rejected',
}

_PROJECTIONS: Dict[str, List[Callable[..., Any]]] = {}


def register_projection(object_type: str, callback: Callable[..., Any]) -> None:
    """按 finding 对象类型注册投影回调（可注册多个，按注册顺序执行）。"""
    callbacks = _PROJECTIONS.setdefault(str(object_type), [])
    if callback not in callbacks:
        callbacks.append(callback)


def registered_projections(object_type: str) -> List[Callable[..., Any]]:
    return list(_PROJECTIONS.get(str(object_type), []))


def clear_projections(object_type: Optional[str] = None) -> None:
    if object_type is None:
        _PROJECTIONS.clear()
    else:
        _PROJECTIONS.pop(str(object_type), None)


@dataclass(frozen=True)
class FindingSpec:
    """业务域 finding 表绑定配置。"""

    table: str
    object_type: str
    key_fields: Tuple[str, ...] = ('claim_id', 'line_id', 'policy_rule_id',
                                   'finding_code')
    idempotency_field: Optional[str] = 'idempotency_key'
    code_field: str = 'finding_code'
    severity_field: str = 'severity'
    status_field: str = 'status'
    source_field: str = 'source'
    evidence_field: str = 'evidence'
    confidence_field: str = 'confidence'
    resolved_at_field: str = 'resolved_at'
    resolved_by_field: str = 'resolved_by'
    note_field: str = 'resolution_note'
    audit_object_type: Optional[str] = None
    open_status: str = 'open'


class ReviewFindingService:
    """通用 finding 幂等写入 / 处理动作 / 投影回调服务。"""

    def __init__(self, ds, spec: FindingSpec, *,
                 error_factory: Optional[Callable[[str, str, int], Exception]] = None,
                 action_status: Optional[Dict[str, str]] = None,
                 permission_map: Optional[Dict[str, str]] = None,
                 guards: Optional[Sequence[Callable[..., None]]] = None,
                 projections: Optional[Sequence[Callable[..., Any]]] = None,
                 on_resolved: Optional[Callable[..., None]] = None):
        self.ds = ds
        self.spec = spec
        self._error_factory = error_factory
        self.action_status = dict(DEFAULT_ACTION_STATUS)
        if action_status:
            self.action_status.update(action_status)
        self.permission_map = dict(permission_map or {})
        self.guards = list(guards or [])
        self.projections = list(projections or [])
        self.on_resolved = on_resolved

    # ── 错误与查询 ───────────────────────────────────────────────────────
    def fail(self, code: str, message: str, http_status: int = 422):
        if self._error_factory:
            raise self._error_factory(code, message, http_status)
        raise DomainError(code, message, http_status)

    def _audit_type(self) -> str:
        return self.spec.audit_object_type or self.spec.object_type

    def get(self, finding_id: int) -> Dict[str, Any]:
        row = fetch_one(
            self.ds, 'SELECT * FROM %s WHERE id = ?' % self.spec.table,
            (int(finding_id),), self.spec.table)
        if not row:
            self.fail('finding_not_found', '审核发现不存在: %s' % finding_id, 404)
        return row

    def list_findings(self, filters: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
        sql = 'SELECT * FROM %s WHERE 1=1' % self.spec.table
        params: List[Any] = []
        for key, value in (filters or {}).items():
            if value in (None, ''):
                continue
            sql += ' AND %s = ?' % key
            params.append(value)
        sql += ' ORDER BY id ASC'
        return fetch_all(self.ds, sql, params, self.spec.table)

    def candidate_key(self, candidate: Dict[str, Any]) -> Tuple[Any, ...]:
        return tuple(
            candidate.get(field) if field in ('finding_code', 'code')
            else (int(candidate.get(field) or 0) if str(candidate.get(field) or '').isdigit()
                  else candidate.get(field))
            for field in self.spec.key_fields)

    def _find_existing(self, candidate: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        idem_value = candidate.get(self.spec.idempotency_field) \
            if self.spec.idempotency_field else None
        if idem_value not in (None, ''):
            try:
                row = fetch_one(
                    self.ds,
                    'SELECT * FROM %s WHERE %s = ? LIMIT 1'
                    % (self.spec.table, self.spec.idempotency_field),
                    (str(idem_value),), self.spec.table)
                if row:
                    return row
            except Exception:  # noqa: BLE001 - 无该列时回落组合键
                pass
        clauses = []
        params: List[Any] = []
        for field in self.spec.key_fields:
            value = candidate.get(field)
            if field == self.spec.code_field:
                clauses.append('%s = ?' % field)
                params.append(str(value or ''))
            else:
                clauses.append('%s = ?' % field)
                params.append(int(value or 0))
        row = fetch_one(
            self.ds,
            'SELECT * FROM %s WHERE %s LIMIT 1'
            % (self.spec.table, ' AND '.join(clauses)),
            params, self.spec.table)
        return row

    # ── 幂等写入 ─────────────────────────────────────────────────────────
    def upsert(self, candidate: Dict[str, Any], *, actor: Any = None,
               update_fields: Optional[Sequence[str]] = None,
               audit_create: bool = True) -> Dict[str, Any]:
        existing = self._find_existing(candidate)
        if existing:
            if str(existing.get(self.spec.status_field) or '') == self.spec.open_status:
                fields = list(update_fields) if update_fields is not None else [
                    key for key in candidate
                    if key not in self.spec.key_fields
                    and key != self.spec.idempotency_field
                    and key != self.spec.status_field]
                updates = {key: candidate[key] for key in fields if key in candidate}
                if updates:
                    update_row(self.ds, self.spec.table, int(existing['id']), updates)
            return self.get(int(existing['id']))
        row = dict(candidate)
        row.setdefault(self.spec.status_field, self.spec.open_status)
        # 表无 idempotency_key 列时仅用组合键幂等
        if self.spec.idempotency_field and self.spec.idempotency_field not in row:
            row[self.spec.idempotency_field] = None
        # 避免向不存在的列写 NULL
        if self.spec.idempotency_field:
            try:
                from meta.core.domain_repo import has_column
                if not has_column(self.ds, self.spec.table, self.spec.idempotency_field):
                    row.pop(self.spec.idempotency_field, None)
            except Exception:  # noqa: BLE001
                pass
        new_id = insert_row(self.ds, self.spec.table, row)
        created = self.get(int(new_id))
        if audit_create:
            audit(self.ds, self._audit_type(), new_id, 'create', after=created,
                  actor=actor or 'system')
        return created

    def upsert_many(self, candidates: Iterable[Dict[str, Any]], *,
                    actor: Any = 'system',
                    update_fields: Optional[Sequence[str]] = None) -> List[Dict[str, Any]]:
        return [self.upsert(item, actor=actor, update_fields=update_fields)
                for item in candidates]

    def auto_resolve_stale(self, candidate_keys: Iterable[Tuple[Any, ...]], *,
                           scope: Optional[Dict[str, Any]] = None,
                           sources: Iterable[str] = ('rule',),
                           reason: str = '自动重检不再命中') -> List[int]:
        """同作用域下不再命中的 open finding → resolved（保留历史）。"""
        kept = {tuple(key) for key in candidate_keys}
        source_set = {str(item) for item in sources}
        sql = 'SELECT * FROM %s WHERE %s = ?' % (
            self.spec.table, self.spec.status_field)
        params: List[Any] = [self.spec.open_status]
        for field, value in (scope or {}).items():
            sql += ' AND %s = ?' % field
            params.append(value)
        rows = fetch_all(self.ds, sql, params, self.spec.table)
        resolved_ids: List[int] = []
        for row in rows:
            key = self.candidate_key(row)
            if key in kept:
                continue
            if source_set and str(row.get(self.spec.source_field) or '') not in source_set:
                continue
            updates: Dict[str, Any] = {
                self.spec.status_field: 'resolved',
                self.spec.resolved_by_field: 'system',
                self.spec.resolved_at_field: now_iso(),
                self.spec.note_field: reason,
            }
            update_row(self.ds, self.spec.table, int(row['id']), updates)
            resolved_ids.append(int(row['id']))
        return resolved_ids

    # ── 处理动作 ─────────────────────────────────────────────────────────
    def resolve(self, finding_id: int, action: str, *,
                reason: Optional[str] = None,
                actor: Any = None,
                permissions: Optional[Iterable[str]] = None,
                extra_updates: Optional[Dict[str, Any]] = None,
                enforce_guards: bool = True) -> Dict[str, Any]:
        before = self.get(finding_id)
        action_norm = str(action or '').strip().lower()
        target_status = self.action_status.get(action_norm)
        if not target_status:
            self.fail('finding_invalid_action', '非法处理动作: %s' % action)
        if not str(reason or '').strip():
            self.fail('finding_reason_required', '处理发现必须填写原因')
        required_perm = self.permission_map.get(action_norm)
        if required_perm and permissions is not None:
            allowed = set(permissions or ())
            if required_perm not in allowed and '*' not in allowed:
                self.fail('finding_permission_denied',
                          '无权执行发现处理动作: %s' % action_norm, 403)
        current_status = str(before.get(self.spec.status_field) or '')
        if current_status == target_status:
            return before  # 幂等：已是目标状态
        if current_status != self.spec.open_status:
            self.fail('finding_invalid_action',
                      '仅待处理发现可操作，当前状态: %s' % current_status)
        if enforce_guards:
            for guard in self.guards:
                guard(self, before, action_norm, target_status, actor, reason)
        updates: Dict[str, Any] = {
            self.spec.status_field: target_status,
            self.spec.resolved_by_field: actor_label(actor),
            self.spec.resolved_at_field: now_iso(),
            self.spec.note_field: str(reason).strip(),
        }
        if extra_updates:
            updates.update(extra_updates)
        try:
            from meta.core.domain_repo import has_column
            updates = {key: value for key, value in updates.items()
                       if has_column(self.ds, self.spec.table, key)}
        except Exception:  # noqa: BLE001
            pass
        update_row(self.ds, self.spec.table, int(finding_id), updates)
        after = self.get(int(finding_id))
        audit(self.ds, self._audit_type(), int(finding_id), 'resolve',
              before=before, after=after, actor=actor, reason=str(reason).strip())
        self.run_projections(after)
        if self.on_resolved:
            self.on_resolved(self, before, after, action_norm, actor)
        return after

    def run_projections(self, finding: Dict[str, Any]) -> None:
        callbacks = list(self.projections)
        callbacks.extend(registered_projections(self.spec.object_type))
        for callback in callbacks:
            callback(self.ds, finding)


__all__ = [
    'DEFAULT_ACTION_STATUS', 'FindingSpec', 'ReviewFindingService',
    'clear_projections', 'register_projection', 'registered_projections',
]
