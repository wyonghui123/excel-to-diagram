# -*- coding: utf-8 -*-
"""平台外部流水导入 / 认领 / 核销框架（PF-15）。

职责：
  · 导入批次：Provider 归一化、幂等去重（provider+ref）、错误汇总、审计与事件；
  · 状态动作：action → target 状态、from_states 校验、回调式状态流转、审计；
  · 认领：认领前置唯一性守卫（可注入业务跨表唯一校验）、认领前后回调；
  · 不新增平行流水表：业务域通过 ExternalTransactionSpec 绑定既有流水表。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from meta.core.domain_error import DomainError
from meta.core.domain_repo import (
    audit,
    emit_event,
    fetch_all,
    fetch_one,
    insert_row,
    update_row,
)


@dataclass(frozen=True)
class ExternalTransactionSpec:
    table: str
    object_type: str
    provider_field: str = 'provider'
    ref_field: str = 'transaction_ref'
    status_field: str = 'status'
    initial_status: str = 'imported'
    claim_ref_field: str = 'matched_claim_id'
    line_ref_field: str = 'matched_line_id'
    event_prefix: str = ''
    audit_object_type: Optional[str] = None


class ExternalTransactionService:
    def __init__(self, ds, spec: ExternalTransactionSpec, *,
                 action_targets: Dict[str, str],
                 allowed_providers: Optional[Iterable[str]] = None,
                 from_states: Optional[Dict[str, Sequence[str]]] = None,
                 default_provider: str = 'other',
                 error_factory: Optional[Callable[[str, str, int], Exception]] = None,
                 transition_fn: Optional[Callable[..., Dict[str, Any]]] = None,
                 event_payload: Optional[Callable[..., Dict[str, Any]]] = None,
                 event_names: Optional[Dict[str, str]] = None):
        self.ds = ds
        self.spec = spec
        self.action_targets = dict(action_targets or {})
        self.allowed_providers = list(allowed_providers or [])
        self.from_states = {key: set(value) for key, value in (from_states or {}).items()}
        self.default_provider = default_provider
        self._error_factory = error_factory
        self.transition_fn = transition_fn
        self.event_payload = event_payload
        self.event_names = dict(event_names or {})

    def fail(self, code: str, message: str, http_status: int = 422):
        if self._error_factory:
            raise self._error_factory(code, message, http_status)
        raise DomainError(code, message, http_status)

    def _audit_type(self) -> str:
        return self.spec.audit_object_type or self.spec.object_type

    def get(self, txn_id: Any) -> Dict[str, Any]:
        row = fetch_one(
            self.ds, 'SELECT * FROM %s WHERE id = ?' % self.spec.table,
            (int(txn_id),), self.spec.table)
        if not row:
            self.fail('ext_txn_not_found', '外部流水不存在: %s' % txn_id, 404)
        return row

    def normalize_provider(self, item: Dict[str, Any],
                           default_provider: Optional[str] = None) -> str:
        provider = str(item.get(self.spec.provider_field)
                       or default_provider or self.default_provider or 'other')
        if self.allowed_providers and provider not in self.allowed_providers:
            provider = self.default_provider
        return provider

    def find_by_ref(self, provider: str, ref: str) -> Optional[Dict[str, Any]]:
        return fetch_one(
            self.ds,
            'SELECT * FROM %s WHERE %s = ? AND %s = ?'
            % (self.spec.table, self.spec.provider_field, self.spec.ref_field),
            (provider, ref), self.spec.table)

    # ── 批量导入 ─────────────────────────────────────────────────────────
    def import_batch(self, items: Any, *, default_provider: Optional[str] = None,
                     actor: Any = None,
                     prepare_item: Callable[[Dict[str, Any], str],
                                            Tuple[Optional[Dict[str, Any]], Optional[str]]],
                     on_imported: Optional[Callable[..., None]] = None,
                     wrap_transaction: bool = True) -> Dict[str, Any]:
        if not isinstance(items, list) or not items:
            self.fail('ext_txn_validation_error', 'items 必须为非空数组')
        imported: List[Dict[str, Any]] = []
        existing: List[Dict[str, Any]] = []
        errors: List[Dict[str, Any]] = []

        def _run():
            for index, item in enumerate(items):
                if not isinstance(item, dict):
                    errors.append({'index': index, 'error': 'item 必须为对象'})
                    continue
                provider = self.normalize_provider(item, default_provider)
                ref = str(item.get(self.spec.ref_field) or '').strip()
                if not ref:
                    errors.append({'index': index,
                                   'error': '%s 必填' % self.spec.ref_field})
                    continue
                found = self.find_by_ref(provider, ref)
                if found:
                    existing.append(found)
                    continue
                row, error = prepare_item(item, provider)
                if error:
                    errors.append({'index': index, 'error': error})
                    continue
                if not row:
                    errors.append({'index': index, 'error': '无法生成流水记录'})
                    continue
                payload = dict(row)
                payload.setdefault(self.spec.provider_field, provider)
                payload[self.spec.ref_field] = ref
                payload.setdefault(self.spec.status_field, self.spec.initial_status)
                new_id = insert_row(self.ds, self.spec.table, payload)
                after = self.get(new_id)
                imported.append(after)
                audit(self.ds, self._audit_type(), new_id, 'import', after=after,
                      actor=actor)
                if on_imported:
                    on_imported(self.ds, after, item)
            if imported and self.spec.event_prefix:
                payload = {
                    'count': len(imported), 'existing': len(existing),
                    'errors': len(errors),
                    'transaction_ids': [item['id'] for item in imported],
                }
                if self.event_payload:
                    payload.update(self.event_payload(
                        'imported', self.ds, None, None, payload) or {})
                emit_event(self.ds, self.spec.event_prefix + 'imported',
                           self.spec.object_type, 0, payload)

        if wrap_transaction:
            with self.ds.transaction():
                _run()
        else:
            _run()
        return {
            'imported': len(imported),
            'existing': len(existing),
            'errors': errors,
            'items': imported,
            'duplicates': existing,
        }

    # ── 状态动作 ─────────────────────────────────────────────────────────
    def transition(self, txn_id: Any, action: str, *,
                   extra: Optional[Dict[str, Any]] = None,
                   actor: Any = None,
                   reason: Optional[str] = None,
                   before_fn: Optional[Callable[..., None]] = None,
                   after_fn: Optional[Callable[..., None]] = None,
                   emit: bool = True,
                   suppress_audit: bool = False) -> Dict[str, Any]:
        action_norm = str(action or '').strip().lower()
        if self.action_targets and action_norm not in self.action_targets:
            self.fail('ext_txn_validation_error', '未知流水动作: %s' % action)
        txn = self.get(txn_id)
        allowed = self.from_states.get(action_norm)
        if allowed and str(txn.get(self.spec.status_field) or '') not in allowed:
            self.fail('ext_txn_invalid_transition',
                      '状态非法跃迁: %s' % txn.get(self.spec.status_field), 409)
        target = self.action_targets.get(action_norm) if self.action_targets else None
        if before_fn:
            before_fn(self.ds, txn, action_norm, extra)
        if self.transition_fn:
            self.transition_fn(self.ds, txn, target, extra or {}, action_norm)
        elif target is not None:
            updates = {self.spec.status_field: target}
            updates.update(extra or {})
            try:
                from meta.core.domain_repo import has_column
                updates = {key: value for key, value in updates.items()
                           if has_column(self.ds, self.spec.table, key)}
            except Exception:  # noqa: BLE001
                pass
            update_row(self.ds, self.spec.table, int(txn['id']), updates)
        after = self.get(txn_id)
        if not suppress_audit:
            audit(self.ds, self._audit_type(), int(txn['id']), action_norm,
                  before=txn, after=after, actor=actor, reason=reason)
        if after_fn:
            after_fn(self.ds, after, action_norm, extra)
        if self.spec.event_prefix and emit:
            event_action = self.event_names.get(action_norm, action_norm)
            if event_action:
                payload = {'action': action_norm, 'reason': reason, **(extra or {})}
                if self.event_payload:
                    custom = self.event_payload(
                        action_norm, self.ds, txn, after, payload)
                    if custom is not None:
                        payload = dict(custom)
                emit_event(self.ds, self.spec.event_prefix + event_action,
                           self.spec.object_type, int(txn['id']), payload)
        return after

    # ── 认领 ─────────────────────────────────────────────────────────────
    def claim(self, txn_id: Any, claim_id: Any, line_id: Any, *,
              actor: Any = None, enforce_guards: bool = True,
              guards: Optional[Sequence[Callable[..., None]]] = None,
              before_claim: Optional[Callable[..., None]] = None,
              after_claim: Optional[Callable[..., None]] = None,
              emit: bool = True, suppress_audit: bool = False) -> Dict[str, Any]:
        txn = self.get(txn_id)
        status = str(txn.get(self.spec.status_field) or '')
        if status in ('ignored', 'reversed'):
            self.fail('ext_txn_invalid_transition',
                      '流水状态 %s 不可认领' % status, 409)
        matched_line = txn.get(self.spec.line_ref_field)
        if matched_line not in (None, '') and int(matched_line) != int(line_id or 0):
            self.fail('ext_txn_claim_conflict',
                      '流水已被其他明细行认领: %s' % matched_line, 409)
        if enforce_guards:
            for guard in guards or ():
                guard(self, txn, claim_id, line_id)
        extra = {
            self.spec.claim_ref_field: int(claim_id),
            self.spec.line_ref_field: int(line_id),
        }
        return self.transition(
            int(txn['id']), 'claim', extra=extra, actor=actor,
            before_fn=(lambda ds, row, action, extra_: before_claim(
                ds, row, int(claim_id), int(line_id))) if before_claim else None,
            after_fn=(lambda ds, after, action, extra_: after_claim(
                ds, after, int(claim_id), int(line_id))) if after_claim else None,
            emit=emit, suppress_audit=suppress_audit)


__all__ = ['ExternalTransactionService', 'ExternalTransactionSpec']
