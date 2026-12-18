# -*- coding: utf-8 -*-
"""票据查验 / OCR 接入服务（D14 / L1）。

依据: docs/specs/spec-finance-expense-control-2026-12-18.md §4.15 / §6.4 / §5.5
口径:
  · 票据本体在附件域（attachments / attachment_links / attachment_extractions）；
  · expense_document_verifications 是验真/查重/归档结果唯一真源，
    幂等键 (tenant_id, attachment_id, verification_type, provider)；
  · 失败/重复生成对应 finding（调用方带 claim_id 时），投影行 receipt_status 由
    expense_compliance_service.reproject_claim_projections 重算；
  · OCR 仅回填建议，人工确认后才写 line。
"""
from __future__ import annotations

import hashlib
from typing import Any, Dict, List, Optional

from meta.services.expense_common import (
    TABLE_CLAIM,
    TABLE_FINDING,
    TABLE_LINE,
    ExpenseError,
    audit,
    dumps_json,
    emit_event,
    fail,
    fetch_all,
    fetch_one,
    insert_row,
    now_iso,
    parse_json,
    round_money,
    table_exists,
    update_row,
)

TABLE_VERIFY = 'expense_document_verifications'
DOCUMENT_TYPES = ('vat_invoice', 'e_invoice', 'itinerary', 'train_ticket', 'receipt', 'other')
VERIFICATION_TYPES = ('authenticity', 'duplicate', 'archive')
RESULTS = ('passed', 'failed', 'unknown')


def _find_verification(ds, verification_id: int) -> Optional[Dict[str, Any]]:
    return fetch_one(ds, 'SELECT * FROM %s WHERE id = ?' % TABLE_VERIFY,
                     (int(verification_id),), TABLE_VERIFY)


def _require_verification(ds, verification_id: int) -> Dict[str, Any]:
    row = _find_verification(ds, verification_id)
    if not row:
        fail('expense_document_verification_not_found',
             '票据查验记录不存在: %s' % verification_id, 404)
    return row


def get_verification(ds, verification_id: int) -> Dict[str, Any]:
    return _require_verification(ds, verification_id)


def list_verifications(ds, *, attachment_id: Any = None, claim_id: Any = None,
                       line_id: Any = None, verification_type: Optional[str] = None,
                       result: Optional[str] = None, provider: Optional[str] = None,
                       document_fingerprint: Optional[str] = None,
                       limit: int = 100, offset: int = 0) -> List[Dict[str, Any]]:
    sql = 'SELECT * FROM %s WHERE 1=1' % TABLE_VERIFY
    params: List[Any] = []
    for field, value in (('attachment_id', attachment_id), ('claim_id', claim_id),
                         ('line_id', line_id)):
        if value not in (None, ''):
            sql += ' AND %s = ?' % field
            params.append(int(value))
    if verification_type:
        sql += ' AND verification_type = ?'
        params.append(verification_type)
    if result:
        sql += ' AND result = ?'
        params.append(result)
    if provider:
        sql += ' AND provider = ?'
        params.append(provider)
    if document_fingerprint:
        sql += ' AND document_fingerprint = ?'
        params.append(document_fingerprint)
    sql += ' ORDER BY id DESC LIMIT %d OFFSET %d' % (int(limit), int(offset))
    return fetch_all(ds, sql, params, TABLE_VERIFY)


def compute_fingerprint(invoice_code: Any = None, invoice_no: Any = None,
                        fallback: Optional[str] = None) -> Optional[str]:
    from meta.services.verification_adapter import compute_fingerprint as _fp
    return _fp(invoice_code, invoice_no, fallback=fallback)


def _control_value(ds, code: str, default: Any = None) -> Any:
    """读取控制参数默认值（声明源 = YAML seeds.control_parameters → DB 投影）。"""
    try:
        if not table_exists(ds, 'control_parameter_defs'):
            return default
        row = fetch_one(
            ds,
            "SELECT default_value FROM control_parameter_defs WHERE code = ? "
            "ORDER BY id ASC LIMIT 1", (code,), 'control_parameter_defs')
        if row and row.get('default_value') not in (None, ''):
            return row.get('default_value')
    except Exception:  # noqa: BLE001
        pass
    return default


def _control_int(ds, code: str, default: int) -> int:
    try:
        return int(float(_control_value(ds, code, default)))
    except (TypeError, ValueError):
        return default


def _upsert_external_finding(ds, *, claim_id: int, line_id: int,
                             finding_type: str, finding_code: str,
                             severity: str, message: str,
                             evidence: Any, actor: Any = None) -> Dict[str, Any]:
    from meta.services.expense_compliance_service import _finding_service
    payload = {
        'claim_id': int(claim_id),
        'line_id': int(line_id or 0),
        'policy_id': None,
        'policy_rule_id': 0,
        'finding_type': finding_type,
        'finding_code': finding_code[:64],
        'severity': severity,
        'message': message[:500],
        'source': 'third_party',
        'status': 'open',
        'suggested_action': 'waive_receipt' if finding_type in (
            'receipt_missing', 'receipt_invalid') else ('return' if severity == 'block' else 'warn'),
        'evidence': evidence if isinstance(evidence, str) else dumps_json(evidence),
        'rule_version': 'document-verification/v1',
    }
    update_fields = tuple(k for k in payload if k not in (
        'claim_id', 'line_id', 'policy_rule_id', 'finding_code'))
    return _finding_service(ds).upsert(
        payload, actor=actor or 'system', update_fields=update_fields)


def _get_finding_any(ds, finding_id: int) -> Dict[str, Any]:
    row = fetch_one(ds, 'SELECT * FROM %s WHERE id = ?' % TABLE_FINDING,
                    (int(finding_id),), TABLE_FINDING)
    return row or {}


def _resolve_external_finding(ds, *, claim_id: int, line_id: int,
                              finding_code: str, reason: str,
                              actor: Any = None) -> None:
    from meta.services.expense_compliance_service import _finding_service
    rows = fetch_all(
        ds,
        "SELECT * FROM %s WHERE claim_id = ? AND line_id = ? AND finding_code = ? "
        "AND status = 'open'" % TABLE_FINDING,
        (int(claim_id), int(line_id or 0), finding_code), TABLE_FINDING)
    service = _finding_service(ds)
    for row in rows:
        service.resolve(int(row['id']), 'resolve', reason=reason,
                        actor=actor or 'system', enforce_guards=False)


def upsert_verification(ds, data: Dict[str, Any],
                        actor: Any = None) -> Dict[str, Any]:
    attachment_id = data.get('attachment_id')
    if attachment_id in (None, ''):
        fail('expense_validation_error', 'attachment_id 必填')
    verification_type = data.get('verification_type')
    if verification_type not in VERIFICATION_TYPES:
        fail('expense_validation_error', 'verification_type 非法: %s' % verification_type)
    provider = str(data.get('provider') or 'manual').strip() or 'manual'
    result = data.get('result')
    provider_id = data.get('provider_id')
    call_meta: Optional[Dict[str, Any]] = None
    if result in (None, '') and provider_id:
        from meta.services.verification_adapter import run_provider_guarded
        guarded = run_provider_guarded(
            provider_id, int(attachment_id), verification_type,
            data.get('provider_options') or {},
            timeout_ms=_control_int(ds, 'expense_verification_timeout_ms', 5000),
            max_retries=_control_int(ds, 'expense_verification_max_retries', 2),
            breaker_failures=_control_int(
                ds, 'expense_verification_breaker_failures', 5),
            breaker_cooldown_s=_control_int(
                ds, 'expense_verification_breaker_cooldown_s', 60))
        call_meta = {
            'attempts': guarded.attempts,
            'latency_ms': guarded.latency_ms,
            'provider_error': guarded.provider_error,
            'breaker_open': guarded.breaker_open,
        }
        vres = guarded.verification
        merged = {k: v for k, v in ((vres.fields if vres else {}) or {}).items()
                  if v not in (None, '')}
        merged.update({k: v for k, v in data.items() if v not in (None, '')})
        merged['result'] = guarded.result
        if vres is not None and vres.raw_result is not None:
            merged['raw_result'] = vres.raw_result
        elif guarded.provider_error:
            merged['raw_result'] = {'provider_error': guarded.provider_error,
                                    **call_meta}
        if not merged.get('provider'):
            merged['provider'] = (vres.provider if vres and vres.provider else None) \
                or guarded.provider or provider_id
        data = merged
        provider = str(data.get('provider') or provider_id).strip() or provider_id
        result = data.get('result')
    if result not in RESULTS:
        fail('expense_validation_error', 'result 非法: %s' % result)
    document_type = data.get('document_type') or 'receipt'
    if document_type not in DOCUMENT_TYPES:
        fail('expense_validation_error', 'document_type 非法: %s' % document_type)
    claim_id = data.get('claim_id')
    line_id = data.get('line_id')
    if line_id in (None, '') and data.get('claim_line_id') not in (None, ''):
        line_id = data.get('claim_line_id')
    if line_id not in (None, ''):
        line = fetch_one(ds, 'SELECT * FROM %s WHERE id = ?' % TABLE_LINE,
                         (int(line_id),), TABLE_LINE)
        if not line:
            fail('expense_line_not_found', '明细行不存在: %s' % line_id, 404)
        if claim_id in (None, ''):
            claim_id = line.get('claim_id')
        elif int(line.get('claim_id') or 0) != int(claim_id):
            fail('expense_validation_error', '明细行不属于该报销单')
    if claim_id not in (None, ''):
        claim = fetch_one(ds, 'SELECT * FROM %s WHERE id = ?' % TABLE_CLAIM,
                          (int(claim_id),), TABLE_CLAIM)
        if not claim:
            fail('expense_claim_not_found', '报销单不存在: %s' % claim_id, 404)
    existing = fetch_one(
        ds,
        'SELECT * FROM %s WHERE attachment_id = ? AND verification_type = ? '
        'AND provider = ?' % TABLE_VERIFY,
        (int(attachment_id), verification_type, provider), TABLE_VERIFY)
    fingerprint = data.get('document_fingerprint')
    if not fingerprint:
        fingerprint = compute_fingerprint(
            data.get('invoice_code'), data.get('invoice_no'),
            fallback=(existing or {}).get('document_fingerprint'))
    payload = {
        'attachment_id': int(attachment_id),
        'claim_id': int(claim_id) if claim_id not in (None, '') else None,
        'line_id': int(line_id) if line_id not in (None, '') else None,
        'document_type': document_type,
        'invoice_code': data.get('invoice_code'),
        'invoice_no': data.get('invoice_no'),
        'invoice_date': str(data.get('invoice_date') or '')[:10] or None,
        'amount': round_money(data['amount'], 4) if data.get('amount') not in (None, '') else None,
        'currency_id': int(data['currency_id']) if data.get('currency_id') not in (None, '')
        else None,
        'document_fingerprint': fingerprint,
        'verification_type': verification_type,
        'provider': provider,
        'result': result,
        'result_json': dumps_json(data.get('result_json') or data.get('raw_result'))
        if (data.get('result_json') or data.get('raw_result')) is not None else None,
        'verified_at': data.get('verified_at') or now_iso(),
        'note': data.get('note'),
    }
    if call_meta and result == 'unknown':
        payload['result_json'] = dumps_json({
            'verification_call': call_meta,
            'raw': parse_json(payload.get('result_json')) if payload.get('result_json') else None,
        })
    findings: List[Dict[str, Any]] = []
    with ds.transaction():
        from meta.services.verification_adapter import VerificationService
        verify_service = VerificationService(
            ds, table=TABLE_VERIFY, object_type='expense_document_verification',
            audit_object_type='expense_document_verification')
        stored = verify_service.upsert(payload, actor=actor, audit_write=False)
        created = stored['created']
        existing = stored['existing']
        verification_id = int(stored['record']['id'])
        verification = _require_verification(ds, verification_id)
        evidence = {
            'verification_id': verification_id,
            'attachment_id': int(attachment_id),
            'verification_type': verification_type,
            'provider': provider,
            'result': result,
            'invoice_code': verification.get('invoice_code'),
            'invoice_no': verification.get('invoice_no'),
            'document_fingerprint': verification.get('document_fingerprint'),
        }
        if claim_id not in (None, ''):
            cid = int(claim_id)
            lid = int(line_id) if line_id not in (None, '') else 0
            if verification_type == 'authenticity' and result == 'failed':
                severity = str(data.get('severity') or 'audit')
                if severity not in ('warn', 'block', 'short_pay', 'audit'):
                    severity = 'audit'
                findings.append(_upsert_external_finding(
                    ds, claim_id=cid, line_id=lid,
                    finding_type='invoice_verification_failed',
                    finding_code='invoice_verification_failed',
                    severity=severity,
                    message='票据验真失败（provider=%s）' % provider,
                    evidence=evidence, actor=actor))
            if verification_type == 'duplicate' and result == 'failed':
                findings.append(_upsert_external_finding(
                    ds, claim_id=cid, line_id=lid,
                    finding_type='invoice_duplicate',
                    finding_code='invoice_duplicate',
                    severity=str(data.get('severity') or 'audit'),
                    message='票据查重命中重复票据',
                    evidence=evidence, actor=actor))
            if verification_type == 'authenticity' and result == 'unknown':
                unknown_policy = str(_control_value(
                    ds, 'expense_verification_unknown_policy', 'manual') or 'manual')
                severity = 'block' if unknown_policy == 'block' else 'audit'
                findings.append(_upsert_external_finding(
                    ds, claim_id=cid, line_id=lid,
                    finding_type='other',
                    finding_code='invoice_verification_unknown',
                    severity=severity,
                    message='票据验真未决（provider=%s，策略=%s）'
                            % (provider, unknown_policy),
                    evidence={**evidence, 'call': call_meta or {}},
                    actor=actor))
                if severity == 'block':
                    audit(ds, 'expense_document_verification', verification_id,
                          'verification_unknown_block', before=existing,
                          after=verification, actor=actor,
                          reason='验真 unknown 且策略=block')
            if verification_type == 'authenticity' and result == 'passed':
                _resolve_external_finding(
                    ds, claim_id=cid, line_id=lid,
                    finding_code='invoice_verification_failed',
                    reason='票据验真通过，自动关闭失败发现', actor=actor)
                _resolve_external_finding(
                    ds, claim_id=cid, line_id=lid,
                    finding_code='invoice_verification_unknown',
                    reason='票据验真通过，自动关闭未决发现', actor=actor)
            if verification_type == 'duplicate' and result == 'passed':
                _resolve_external_finding(
                    ds, claim_id=cid, line_id=lid,
                    finding_code='invoice_duplicate',
                    reason='票据查重通过，自动关闭重复发现', actor=actor)
            if fingerprint and result == 'passed':
                dup_rows = verify_service.find_duplicate_passed(
                    fingerprint, exclude_id=verification_id,
                    exclude_attachment_id=int(attachment_id))
                for row in dup_rows:
                    if claim_id in (None, '') or row.get('claim_id') in (None, ''):
                        continue
                    if int(row.get('claim_id')) == cid and \
                            int(row.get('line_id') or 0) == lid:
                        continue
                    findings.append(_upsert_external_finding(
                        ds, claim_id=cid, line_id=lid,
                        finding_type='invoice_duplicate',
                        finding_code='invoice_duplicate_fingerprint',
                        severity=str(data.get('duplicate_severity') or 'audit'),
                        message='票据指纹与既有已通过票据重复（附件 %s）'
                                % row.get('attachment_id'),
                        evidence={**evidence,
                                  'duplicate_verification_id': int(row['id']),
                                  'duplicate_attachment_id': row.get('attachment_id')},
                        actor=actor))
                    break
            from meta.services.expense_projection_service import reproject_claim_projections
            reproject_claim_projections(ds, cid)
        audit(ds, 'expense_document_verification', verification_id, 'upsert',
              before=existing, after=verification, actor=actor)
        emit_event(ds, 'expense.document.verified', 'expense_document_verification',
                   verification_id,
                   {'attachment_id': int(attachment_id), 'claim_id': claim_id,
                    'verification_type': verification_type,
                    'result': result, 'provider': provider})
    return {
        'verification': verification,
        'created': created,
        'findings': findings,
    }


def extract_attachment_suggestions(ds, attachment_id: int) -> Dict[str, Any]:
    """读取附件抽取结果（attachment_extractions）生成明细回填建议（只读）。"""
    extraction = None
    if table_exists(ds, 'attachment_extractions'):
        extraction = fetch_one(
            ds,
            'SELECT * FROM attachment_extractions WHERE attachment_id = ? '
            'ORDER BY id DESC LIMIT 1', (int(attachment_id),), 'attachment_extractions')
    if not extraction:
        return {
            'attachment_id': int(attachment_id),
            'extraction_id': None,
            'fields': [],
            'suggestions': {},
            'confidence': None,
            'message': '暂无 OCR 抽取结果',
        }
    fields: List[Dict[str, Any]] = []
    if table_exists(ds, 'attachment_extraction_fields'):
        fields = fetch_all(
            ds,
            'SELECT * FROM attachment_extraction_fields WHERE extraction_id = ? '
            'ORDER BY line_no ASC, id ASC', (int(extraction['id']),),
            'attachment_extraction_fields')
    values: Dict[str, Any] = {}
    for field in fields:
        key = field.get('field_key')
        if key and key not in values and field.get('field_value') not in (None, ''):
            values[key] = field.get('field_value')
    suggestions: Dict[str, Any] = {}
    amount_keys = ('total_amount', 'amount_total', 'invoice_amount', 'amount', 'total')
    for key in amount_keys:
        if values.get(key) not in (None, ''):
            try:
                suggestions['original_amount'] = round_money(float(values[key]), 4)
            except (TypeError, ValueError):
                pass
            break
    for key in ('invoice_date', 'issue_date', 'date'):
        if values.get(key):
            suggestions['expense_date'] = str(values[key])[:10]
            break
    for key in ('seller_name', 'vendor_name', 'merchant_name', 'seller'):
        if values.get(key):
            suggestions['merchant_name'] = str(values[key])
            break
    for key in ('invoice_no', 'invoice_number'):
        if values.get(key):
            suggestions['invoice_no'] = str(values[key])
            break
    if values.get('invoice_code'):
        suggestions['invoice_code'] = str(values['invoice_code'])
    if values.get('description') or values.get('summary'):
        suggestions['description'] = values.get('description') or values.get('summary')
    if extraction.get('doc_type'):
        suggestions['document_type'] = extraction.get('doc_type')
    return {
        'attachment_id': int(attachment_id),
        'extraction_id': int(extraction['id']),
        'extraction_status': extraction.get('status'),
        'fields': fields,
        'field_map': values,
        'suggestions': suggestions,
        'confidence': extraction.get('confidence_avg'),
        'confirmation_required': True,
    }


# ── action_runtime handlers ───────────────────────────────────────────────
from meta.core.action_handler import (
    resolve_actor as _handler_actor,
    run_handler as _run_handler,
)


def upsert_verification_handler(params, context=None):
    return _run_handler(
        lambda ds, p, c: upsert_verification(ds, p, actor=_handler_actor(c)),
        params, context)
