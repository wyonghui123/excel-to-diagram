# -*- coding: utf-8 -*-
"""票据验真质量指标（EX-08）：只读事实表实时计算，不建计数器表。

事实源:
  · `expense_document_verifications`（result / provider / result_json.verification_call）
  · `expense_compliance_findings`（finding_code='invoice_verification_unknown'）
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from meta.services.expense_common import (
    TABLE_FINDING,
    fetch_all,
    fetch_one,
    parse_json,
    table_exists,
)

TABLE_VERIFY = 'expense_document_verifications'


def _load_verifications(ds, *, provider: Optional[str] = None,
                        date_from: Optional[str] = None,
                        date_to: Optional[str] = None) -> List[Dict[str, Any]]:
    if not table_exists(ds, TABLE_VERIFY):
        return []
    sql = 'SELECT * FROM %s WHERE 1=1' % TABLE_VERIFY
    params: List[Any] = []
    if provider:
        sql += ' AND provider = ?'
        params.append(provider)
    if date_from:
        sql += ' AND verified_at >= ?'
        params.append(date_from)
    if date_to:
        sql += ' AND verified_at <= ?'
        params.append(date_to)
    sql += ' ORDER BY id ASC'
    return fetch_all(ds, sql, params, TABLE_VERIFY)


def compute_verification_metrics(ds, *, provider: Optional[str] = None,
                                 date_from: Optional[str] = None,
                                 date_to: Optional[str] = None
                                 ) -> Dict[str, Any]:
    rows = _load_verifications(ds, provider=provider,
                               date_from=date_from, date_to=date_to)
    total = len(rows)
    counts = {'passed': 0, 'failed': 0, 'unknown': 0}
    latencies: List[int] = []
    provider_errors = 0
    breaker_opens = 0
    unknown_rows: List[Dict[str, Any]] = []
    attempts_total = 0
    by_provider: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        result = str(row.get('result') or 'unknown')
        if result not in counts:
            counts[result] = 0
        counts[result] = counts.get(result, 0) + 1
        provider_name = str(row.get('provider') or 'manual')
        bucket = by_provider.setdefault(provider_name, {
            'total': 0, 'passed': 0, 'failed': 0, 'unknown': 0,
            'provider_errors': 0, 'latency_ms_sum': 0, 'latency_samples': 0,
        })
        bucket['total'] += 1
        if result in ('passed', 'failed', 'unknown'):
            bucket[result] += 1
        payload = parse_json(row.get('result_json')) or {}
        call = payload.get('verification_call') if isinstance(payload, dict) else None
        if isinstance(call, dict):
            if call.get('provider_error'):
                provider_errors += 1
                bucket['provider_errors'] += 1
            if call.get('breaker_open'):
                breaker_opens += 1
            try:
                latencies.append(int(call.get('latency_ms') or 0))
                bucket['latency_ms_sum'] += int(call.get('latency_ms') or 0)
                bucket['latency_samples'] += 1
            except (TypeError, ValueError):
                pass
            try:
                attempts_total += int(call.get('attempts') or 0)
            except (TypeError, ValueError):
                pass
        if result == 'unknown':
            unknown_rows.append({
                'verification_id': row.get('id'),
                'provider': provider_name,
                'attachment_id': row.get('attachment_id'),
                'claim_id': row.get('claim_id'),
                'line_id': row.get('line_id'),
                'provider_error': (call or {}).get('provider_error')
                if isinstance(call, dict) else None,
            })
    open_unknown_findings = 0
    if table_exists(ds, TABLE_FINDING):
        row = fetch_one(
            ds,
            'SELECT COUNT(1) AS cnt FROM %s WHERE finding_code = ? '
            "AND status = 'open'" % TABLE_FINDING,
            ('invoice_verification_unknown',), TABLE_FINDING)
        open_unknown_findings = int((row or {}).get('cnt') or 0)
    for bucket in by_provider.values():
        samples = bucket.get('latency_samples') or 0
        bucket['avg_latency_ms'] = (
            round(bucket['latency_ms_sum'] / samples, 2) if samples else None)
        bucket.pop('latency_ms_sum', None)
        bucket.pop('latency_samples', None)
    return {
        'total': total,
        'passed': counts.get('passed', 0),
        'failed': counts.get('failed', 0),
        'unknown': counts.get('unknown', 0),
        'unknown_rate': round(counts.get('unknown', 0) / total, 4) if total else 0.0,
        'pass_rate': round(counts.get('passed', 0) / total, 4) if total else 0.0,
        'provider_errors': provider_errors,
        'breaker_opens': breaker_opens,
        'avg_latency_ms': round(sum(latencies) / len(latencies), 2) if latencies else None,
        'avg_attempts': round(attempts_total / total, 2) if total and attempts_total else None,
        'open_unknown_findings': open_unknown_findings,
        'by_provider': by_provider,
        'unknown_verifications': unknown_rows,
    }


__all__ = ['compute_verification_metrics']
