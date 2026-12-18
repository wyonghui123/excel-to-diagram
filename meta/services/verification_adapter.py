# -*- coding: utf-8 -*-
"""平台外部票据 / OCR / 验真适配层（PF-11）。

口径：
  · 附件/抽取事实以平台 attachment / attachment_extractions 为唯一真源；
  · 本模块只做 Provider 协议、幂等键、指纹、幂等结果存储与查重；
  · 业务投影状态（如 receipt_status）由业务域从「验真结果 + finding」重算，
    不把投影缓存当事实源，也不复制附件原文/字节到业务表。
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Protocol, Tuple, runtime_checkable

from meta.core.domain_repo import (
    audit,
    dumps_json,
    fetch_all,
    fetch_one,
    insert_row,
    parse_json,
    update_row,
)

VERIFICATION_RESULTS = ('passed', 'failed', 'unknown')


@dataclass
class VerificationResult:
    """Provider 验真结果（业务字段以 fields 透传）。"""

    result: str
    fields: Dict[str, Any] = field(default_factory=dict)
    raw_result: Any = None
    provider: str = ''

    def __post_init__(self) -> None:
        self.result = str(self.result or '').strip()
        if self.result not in VERIFICATION_RESULTS:
            raise ValueError('VerificationResult.result 非法: %r' % self.result)
        self.fields = dict(self.fields or {})


@runtime_checkable
class VerificationProvider(Protocol):
    provider_id: str

    def verify(self, attachment_id: int, verification_type: str,
               options: Optional[Dict[str, Any]] = None) -> VerificationResult:
        ...


_PROVIDERS: Dict[str, Any] = {}


def register_provider(provider: Any) -> None:
    provider_id = str(getattr(provider, 'provider_id', '') or '').strip()
    if not provider_id:
        raise ValueError('VerificationProvider.provider_id 必填')
    if not hasattr(provider, 'verify'):
        raise TypeError('VerificationProvider 缺少 verify 方法')
    _PROVIDERS[provider_id] = provider


def get_provider(provider_id: str) -> Optional[Any]:
    return _PROVIDERS.get(str(provider_id or ''))


def clear_providers() -> None:
    _PROVIDERS.clear()


def run_provider(provider: Any, attachment_id: int, verification_type: str,
                 options: Optional[Dict[str, Any]] = None) -> VerificationResult:
    """调用 Provider（可为实例或已注册 provider_id）。"""
    if isinstance(provider, str):
        resolved = get_provider(provider)
        if resolved is None:
            raise KeyError('未注册的验真 Provider: %s' % provider)
        provider = resolved
    result = provider.verify(int(attachment_id), str(verification_type), dict(options or {}))
    if not isinstance(result, VerificationResult):
        raise TypeError('VerificationProvider.verify 必须返回 VerificationResult')
    if not result.provider:
        result.provider = str(getattr(provider, 'provider_id', '') or '')
    return result


def compute_fingerprint(invoice_code: Any = None, invoice_no: Any = None,
                        fallback: Optional[str] = None) -> Optional[str]:
    code = str(invoice_code or '').strip()
    number = str(invoice_no or '').strip()
    if code or number:
        return hashlib.sha256(('%s|%s' % (code, number)).encode('utf-8')).hexdigest()
    return fallback


def idempotency_key(attachment_id: Any, verification_type: Any,
                    provider: Any) -> Tuple[int, str, str]:
    return (int(attachment_id), str(verification_type or ''),
            str(provider or 'manual'))


class VerificationService:
    """幂等验真结果存储 / 指纹查重（按业务表绑定）。"""

    def __init__(self, ds, *, table: str, object_type: str = 'document_verification',
                 idempotency_fields: Tuple[str, ...] = ('attachment_id',
                                                        'verification_type', 'provider'),
                 fingerprint_field: str = 'document_fingerprint',
                 result_field: str = 'result',
                 audit_object_type: Optional[str] = None):
        self.ds = ds
        self.table = table
        self.object_type = object_type
        self.idempotency_fields = tuple(idempotency_fields)
        self.fingerprint_field = fingerprint_field
        self.result_field = result_field
        self.audit_object_type = audit_object_type or object_type

    def _find_existing(self, payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        clauses = []
        params: List[Any] = []
        for field in self.idempotency_fields:
            clauses.append('%s = ?' % field)
            params.append(payload.get(field))
        return fetch_one(
            self.ds,
            'SELECT * FROM %s WHERE %s LIMIT 1' % (self.table, ' AND '.join(clauses)),
            params, self.table)

    def normalize_payload(self, payload: Dict[str, Any],
                          existing: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        data = dict(payload)
        if self.fingerprint_field and not data.get(self.fingerprint_field):
            fallback = (existing or {}).get(self.fingerprint_field)
            if 'invoice_code' in data or 'invoice_no' in data:
                data[self.fingerprint_field] = compute_fingerprint(
                    data.get('invoice_code'), data.get('invoice_no'), fallback=fallback)
            elif fallback:
                data[self.fingerprint_field] = fallback
        raw_result = data.get('raw_result')
        if raw_result is not None and 'result_json' not in data:
            data['result_json'] = dumps_json(raw_result)
        return data

    def _filter_columns(self, data: Dict[str, Any]) -> Dict[str, Any]:
        from meta.core.domain_repo import has_column
        result = {}
        for key, value in data.items():
            try:
                if has_column(self.ds, self.table, key):
                    result[key] = value
            except Exception:  # noqa: BLE001
                result[key] = value
        return result

    def upsert(self, payload: Dict[str, Any], *, actor: Any = None,
               audit_write: bool = True) -> Dict[str, Any]:
        existing = self._find_existing(payload)
        data = self._filter_columns(self.normalize_payload(payload, existing))
        if existing:
            update_row(self.ds, self.table, int(existing['id']), data)
            record_id = int(existing['id'])
        else:
            record_id = insert_row(self.ds, self.table, data)
        row = fetch_one(
            self.ds, 'SELECT * FROM %s WHERE id = ?' % self.table,
            (record_id,), self.table) or {}
        if audit_write:
            audit(self.ds, self.audit_object_type, record_id, 'upsert',
                  before=existing, after=row, actor=actor)
        return {'record': row, 'created': existing is None, 'existing': existing}

    def find_duplicate_passed(self, fingerprint: Optional[str], *,
                              exclude_id: Any = None,
                              exclude_attachment_id: Any = None) -> List[Dict[str, Any]]:
        if not fingerprint:
            return []
        rows = fetch_all(
            self.ds,
            'SELECT * FROM %s WHERE %s = ? AND %s = ? ORDER BY id ASC'
            % (self.table, self.fingerprint_field, self.result_field),
            (fingerprint, 'passed'), self.table)
        result = []
        for row in rows:
            if exclude_id not in (None, '') and int(row['id']) == int(exclude_id):
                continue
            if exclude_attachment_id not in (None, '') \
                    and int(row.get('attachment_id') or 0) == int(exclude_attachment_id):
                continue
            result.append(row)
        return result


def verify_and_store(ds, provider: Any, *, table: str,
                     attachment_id: Any, verification_type: str,
                     options: Optional[Dict[str, Any]] = None,
                     extra: Optional[Dict[str, Any]] = None,
                     actor: Any = None,
                     object_type: str = 'document_verification') -> Dict[str, Any]:
    """通用验真入口：调用 Provider → 结果字段映射 → 幂等存储（任意 BO 表）。"""
    result = run_provider(provider, int(attachment_id), verification_type, options)
    options_dict = dict(options or {})
    payload: Dict[str, Any] = {
        'attachment_id': int(attachment_id),
        'verification_type': verification_type,
        'provider': result.provider or str(options_dict.get('provider') or 'manual'),
        'result': result.result,
    }
    if result.raw_result is not None:
        payload['result_json'] = dumps_json(result.raw_result)
    for key, value in (result.fields or {}).items():
        payload[key] = value
    if extra:
        payload.update(extra)
    service = VerificationService(ds, table=table, object_type=object_type)
    return service.upsert(payload, actor=actor)


# ── [EX-08 2026-12-18] Provider 治理调用（超时/重试/熔断 → unknown）──────────
@dataclass
class GuardedCallResult:
    """受治理的 Provider 调用结果（失败不抛异常，统一落 unknown）。"""

    result: str = 'unknown'
    verification: Optional[VerificationResult] = None
    provider: str = ''
    attempts: int = 0
    latency_ms: int = 0
    provider_error: Optional[str] = None
    breaker_open: bool = False


_BREAKER_STATE: Dict[str, Dict[str, Any]] = {}


def reset_breaker_state() -> None:
    _BREAKER_STATE.clear()


def _provider_id(provider: Any) -> str:
    if isinstance(provider, str):
        return provider
    return str(getattr(provider, 'provider_id', '') or '')


def _breaker_is_open(provider_key: str, now: float,
                     cooldown_s: float) -> bool:
    state = _BREAKER_STATE.get(provider_key) or {}
    opened_at = state.get('opened_at')
    if opened_at is None:
        return False
    if now - float(opened_at) >= cooldown_s:
        _BREAKER_STATE[provider_key] = {'failures': 0, 'opened_at': None}
        return False
    return True


def _breaker_record(provider_key: str, success: bool, now: float,
                    threshold: int) -> bool:
    state = _BREAKER_STATE.setdefault(provider_key,
                                      {'failures': 0, 'opened_at': None})
    if success:
        state['failures'] = 0
        state['opened_at'] = None
        return False
    state['failures'] = int(state.get('failures') or 0) + 1
    if state['failures'] >= max(1, int(threshold)):
        state['opened_at'] = now
        return True
    return False


def run_provider_guarded(provider: Any, attachment_id: int,
                         verification_type: str,
                         options: Optional[Dict[str, Any]] = None, *,
                         timeout_ms: int = 5000,
                         max_retries: int = 2,
                         breaker_failures: int = 5,
                         breaker_cooldown_s: float = 60.0,
                         sleep: Optional[Callable[[float], None]] = None
                         ) -> GuardedCallResult:
    """受治理 Provider 调用：超时/重试/熔断，任何失败都降级为 unknown。"""
    import time

    started = time.monotonic()
    provider_key = _provider_id(provider) or 'manual'
    now = time.time()
    if _breaker_is_open(provider_key, now, float(breaker_cooldown_s)):
        return GuardedCallResult(
            result='unknown', provider=provider_key, attempts=0,
            latency_ms=int((time.monotonic() - started) * 1000),
            provider_error='circuit_open', breaker_open=True)
    attempts = max(1, int(max_retries) + 1)
    waited_sleep = sleep or time.sleep
    last_error: Optional[str] = None
    for attempt in range(1, attempts + 1):
        try:
            vres = run_provider(provider, int(attachment_id),
                                str(verification_type), options)
            latency = int((time.monotonic() - started) * 1000)
            _breaker_record(provider_key, True, time.time(), breaker_failures)
            return GuardedCallResult(
                result=vres.result, verification=vres,
                provider=vres.provider or provider_key, attempts=attempt,
                latency_ms=latency)
        except TypeError as exc:
            # 契约错误（返回类型/参数非法）不可重试
            last_error = str(exc)
            _breaker_record(provider_key, False, time.time(), breaker_failures)
            break
        except KeyError as exc:
            last_error = str(exc)
            _breaker_record(provider_key, False, time.time(), breaker_failures)
            break
        except Exception as exc:  # noqa: BLE001
            last_error = '%s: %s' % (type(exc).__name__, exc)
            if attempt < attempts:
                waited_sleep(min(0.2 * attempt, 1.0))
                continue
    timed_out = bool(last_error and 'timeout' in last_error.lower())
    if timeout_ms and timed_out:
        last_error = 'timeout(%dms): %s' % (int(timeout_ms), last_error)
    opened = _breaker_record(provider_key, False, time.time(), breaker_failures)
    return GuardedCallResult(
        result='unknown', provider=provider_key, attempts=attempts,
        latency_ms=int((time.monotonic() - started) * 1000),
        provider_error=last_error or 'unknown_error', breaker_open=opened)


__all__ = [
    'VERIFICATION_RESULTS', 'GuardedCallResult', 'VerificationProvider',
    'VerificationResult', 'VerificationService', 'clear_providers',
    'compute_fingerprint', 'get_provider', 'idempotency_key',
    'register_provider', 'reset_breaker_state', 'run_provider',
    'run_provider_guarded', 'verify_and_store',
]
