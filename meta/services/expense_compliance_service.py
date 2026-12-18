# -*- coding: utf-8 -*-
"""费用合规校验服务（D14 / L1）。

依据: docs/specs/spec-finance-expense-control-2026-12-18.md §5.2 / §6.3 / §6.4
职责:
  · 政策/合规规则求值：限额（单笔/日/行程/月/总额）、票据要求、重复报销、
    缺汇率、分摊校验；缺失字段与票据本体复用附件域。
  · 合规发现（expense_compliance_findings）唯一真源：幂等键
    (claim_id, line_id, policy_rule_id, finding_code)，单据级用 0 占位；
  · 行级投影（policy_status / receipt_status / is_receipt_required / is_receipt_waived）
    全部由 finding 派生，禁止外部直接改；
  · AI 建议只写 source='ai' 的 finding，不改变业务状态（由 expense_service 驱动）。
"""
from __future__ import annotations

from datetime import date
from typing import Any, Dict, List, Optional, Tuple

from meta.services.expense_common import (
    TABLE_CLAIM,
    TABLE_FINDING,
    TABLE_LINE,
    ExpenseError,
    actor_label,
    audit,
    dumps_json,
    emit_event,
    fail,
    fetch_all,
    fetch_one,
    fx_rate,
    get_param,
    insert_row,
    now_iso,
    parse_json,
    round_money,
    table_exists,
    today_iso,
    update_row,
)
from meta.services.expense_policy_service import build_policy_snapshot

SEVERITY_RANK = {'block': 4, 'short_pay': 3, 'audit': 2, 'warn': 1}
RECEIPT_FINDING_TYPES = ('receipt_missing', 'receipt_invalid')


# ── 内部工具 ──────────────────────────────────────────────────────────────
def _as_dict(row: Any) -> Dict[str, Any]:
    return dict(row) if row is not None else {}


def _load_claim(ds, claim_id: int) -> Dict[str, Any]:
    row = fetch_one(ds, 'SELECT * FROM %s WHERE id = ?' % TABLE_CLAIM,
                    (int(claim_id),), TABLE_CLAIM)
    if not row:
        fail('expense_claim_not_found', '报销单不存在: %s' % claim_id, 404)
    return row


def _load_lines(ds, claim_id: int) -> List[Dict[str, Any]]:
    return fetch_all(
        ds, 'SELECT * FROM %s WHERE claim_id = ? ORDER BY line_no ASC, id ASC'
        % TABLE_LINE, (int(claim_id),), TABLE_LINE)


def _load_allocations(ds, claim_id: int) -> List[Dict[str, Any]]:
    return fetch_all(
        ds, 'SELECT * FROM expense_claim_allocations WHERE claim_id = ? '
            'ORDER BY line_id ASC, seq ASC', (int(claim_id),),
        'expense_claim_allocations')


def _norm_params(value: Any) -> Dict[str, Any]:
    if isinstance(value, dict):
        return value
    parsed = parse_json(value, {})
    return parsed if isinstance(parsed, dict) else {}


def _rule_applies(rule: Dict[str, Any], line: Dict[str, Any]) -> bool:
    category_id = rule.get('expense_category_id')
    if category_id in (None, ''):
        return True
    return int(category_id) == int(line.get('expense_category_id') or 0)


def _is_eligible_line(line: Dict[str, Any]) -> bool:
    if line.get('is_personal_expense'):
        return False
    return (line.get('line_status') or 'active') not in ('rejected', 'returned')


def _convert_amount(ds, amount: Any, from_currency_id: Any, to_currency_id: Any,
                    expense_date: Optional[str]) -> Optional[float]:
    if amount in (None, ''):
        return None
    if to_currency_id in (None, '') or from_currency_id in (None, ''):
        return float(amount)
    if int(from_currency_id) == int(to_currency_id):
        return float(amount)
    rate = fx_rate(ds, from_currency_id, to_currency_id, expense_date)
    if rate is None:
        return None
    return round_money(float(amount) * rate, 4)


def _suggested_action(severity: str, finding_type: str) -> str:
    if finding_type in RECEIPT_FINDING_TYPES:
        return 'waive_receipt'
    if severity == 'short_pay':
        return 'short_pay'
    if severity == 'block':
        return 'return'
    if severity == 'warn':
        return 'warn'
    return 'none'


def receipt_presence(ds, line: Dict[str, Any]) -> bool:
    """票据存在性：以 attachment_links(target_type='expense_claim_line') 为准。"""
    line_id = line.get('id')
    if line_id and table_exists(ds, 'attachment_links'):
        sql = ('SELECT id FROM attachment_links WHERE target_type = ? AND target_id = ?')
        params: List[Any] = ['expense_claim_line', int(line_id)]
        try:
            columns = ds.execute('PRAGMA table_info(attachment_links)').fetchall()
            names = {row[1] for row in columns}
            if 'status' in names:
                sql += " AND status = 'active'"
            from meta.services.expense_common import scoped
            sql2, params2 = scoped(ds, sql, params, 'attachment_links')
            if ds.execute(sql2, params2).fetchone():
                return True
        except Exception:  # noqa: BLE001
            pass
        if line.get('receipt_attachment_id'):
            # 有链接表时：明确存在有效链接才算有票据，避免只写字段绕过
            return False
        return False
    return bool(line.get('receipt_attachment_id'))


def _verification_passed(ds, line: Dict[str, Any]) -> bool:
    if not table_exists(ds, 'expense_document_verifications'):
        return False
    try:
        from meta.services.expense_common import scoped
        sql, params = scoped(
            ds,
            "SELECT id FROM expense_document_verifications WHERE line_id = ? "
            "AND verification_type = 'authenticity' AND result = 'passed' LIMIT 1",
            [int(line.get('id') or 0)], 'expense_document_verifications')
        return bool(ds.execute(sql, params).fetchone())
    except Exception:  # noqa: BLE001
        return False


def _receipt_requirement(ds, claim: Dict[str, Any], line: Dict[str, Any],
                         categories: Dict[int, Dict[str, Any]],
                         rules: List[Dict[str, Any]],
                         receipt_threshold: Optional[float]) -> Tuple[bool, Optional[int], Optional[str]]:
    """返回 (是否必须票据, 触发规则ID, 触发规则严重度)。"""
    category = categories.get(int(line.get('expense_category_id') or 0)) or {}
    amount = float(line.get('claim_amount') or 0)
    required = bool(category.get('receipt_required'))
    rule_id: Optional[int] = None
    severity: Optional[str] = None
    for rule in rules:
        if rule.get('rule_type') != 'receipt_required' or not _rule_applies(rule, line):
            continue
        threshold = rule.get('limit_amount')
        if threshold in (None, '') or amount >= float(threshold):
            required = True
            rule_id = int(rule['id'])
            severity = rule.get('severity') or 'block'
            break
    if receipt_threshold not in (None, '') and amount >= float(receipt_threshold):
        required = True
        if rule_id is None and severity is None:
            severity = 'block'
    return required, rule_id, severity


def _candidate_key(claim_id: int, line_id: int, rule_id: int, code: str):
    return (int(claim_id), int(line_id or 0), int(rule_id or 0), str(code))


def _add_candidate(candidates: Dict[Tuple, Dict[str, Any]], claim: Dict[str, Any],
                   *, line_id: int = 0, rule: Optional[Dict[str, Any]] = None,
                   finding_type: str, finding_code: str, severity: str,
                   message: str, suggested_amount: Any = None,
                   evidence: Any = None, confidence: Any = None,
                   source: str = 'rule', suggested_action: Optional[str] = None,
                   rule_version: Optional[str] = None) -> None:
    rule_id = int(rule['id']) if rule else 0
    policy_id = int(rule['policy_id']) if rule and rule.get('policy_id') else None
    key = _candidate_key(int(claim['id']), line_id, rule_id, finding_code)
    item = {
        'claim_id': int(claim['id']),
        'line_id': int(line_id or 0),
        'policy_id': policy_id,
        'policy_rule_id': rule_id,
        'finding_type': finding_type,
        'finding_code': str(finding_code)[:64],
        'severity': severity,
        'message': str(message)[:500],
        'source': source,
        'status': 'open',
        'suggested_action': suggested_action or _suggested_action(severity, finding_type),
        'suggested_amount': round_money(suggested_amount, 4)
        if suggested_amount not in (None, '') else None,
        'evidence': evidence if isinstance(evidence, str) else dumps_json(evidence),
        'confidence': confidence,
        'rule_version': rule_version,
    }
    existing = candidates.get(key)
    if existing is None or SEVERITY_RANK.get(item['severity'], 0) > SEVERITY_RANK.get(existing['severity'], 0):
        candidates[key] = item


def _evaluate_duplicate(ds, claim: Dict[str, Any], line: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    window = int(get_param(ds, 'expense_duplicate_window_days', 90) or 90)
    expense_date = str(line.get('expense_date') or '')[:10]
    if not expense_date:
        return None
    try:
        parsed = date.fromisoformat(expense_date)
    except ValueError:
        return None
    from datetime import timedelta
    start = (parsed - timedelta(days=window)).isoformat()
    end = (parsed + timedelta(days=window)).isoformat()
    merchant = ''.join(str(line.get('merchant_name') or '').split()).lower()
    amount = round_money(line.get('original_amount'), 4)
    rows = fetch_all(
        ds,
        'SELECT cl.id AS id, cl.claim_id AS claim_id, c.claim_no AS claim_no,'
        '       cl.merchant_name AS merchant_name,'
        '       cl.original_amount AS original_amount,'
        '       cl.expense_date AS expense_date'
        ' FROM expense_claim_lines cl'
        ' JOIN expense_claims c ON c.id = cl.claim_id'
        ' WHERE c.requester_employee_id = ? AND c.id <> ?'
        "   AND c.status NOT IN ('draft', 'returned', 'rejected', 'cancelled', 'withdrawn')"
        "   AND cl.line_status NOT IN ('rejected', 'returned')"
        '   AND cl.id <> ?'
        '   AND cl.expense_date >= ? AND cl.expense_date <= ?',
        (int(claim.get('requester_employee_id') or 0), int(claim.get('id') or 0),
         int(line.get('id') or 0), start, end))
    for row in rows:
        if round_money(row.get('original_amount'), 4) != amount:
            continue
        row_merchant = ''.join(str(row.get('merchant_name') or '').split()).lower()
        if merchant and row_merchant and merchant != row_merchant:
            continue
        return row
    return None


def _finding_error_factory(code: str, message: str, http_status: int):
    mapping = {
        'finding_not_found': 'expense_finding_not_found',
        'finding_invalid_action': 'expense_finding_invalid_action',
        'finding_reason_required': 'expense_finding_reason_required',
        'finding_permission_denied': 'expense_permission_denied',
    }
    return ExpenseError(mapping.get(code, code), message, http_status)


def _expense_finding_guard(service, finding, action, target_status, actor, reason):
    if finding.get('severity') == 'block' and target_status in ('waived', 'resolved'):
        raise ExpenseError('expense_finding_block_cannot_waive', '阻断级发现不可豁免/消解')
    if finding.get('source') == 'ai' and actor in (None, '', 'ai', 'AI'):
        raise ExpenseError('expense_finding_invalid_action', 'AI 来源发现必须由人工处理')


def _finding_projection(ds, finding: Dict[str, Any]) -> None:
    claim_id = finding.get('claim_id')
    if claim_id and fetch_one(ds, 'SELECT id FROM %s WHERE id = ?' % TABLE_CLAIM,
                              (int(claim_id),), TABLE_CLAIM):
        _project_lines(ds, int(claim_id))


def _finding_service(ds):
    from meta.services.review_finding_service import FindingSpec, ReviewFindingService

    def _on_resolved(_service, _before, after, _action, _actor):
        payload = {'claim_id': after.get('claim_id'), 'status': after.get('status')}
        try:
            from meta.services.expense_common import emit_event as _emit
            _emit(ds, 'expense_compliance_finding.resolved',
                  'expense_compliance_finding', int(after['id']), payload,
                  dedupe_suffix=after.get('status'))
        except Exception:  # noqa: BLE001 - 事件失败不阻断
            pass

    return ReviewFindingService(
        ds,
        FindingSpec(
            table=TABLE_FINDING,
            object_type='expense_compliance_finding',
            key_fields=('claim_id', 'line_id', 'policy_rule_id', 'finding_code'),
            idempotency_field=None,
            audit_object_type='expense_compliance_finding',
        ),
        error_factory=_finding_error_factory,
        guards=[_expense_finding_guard],
        projections=[_finding_projection],
        on_resolved=_on_resolved,
    )


def _persist_findings(ds, claim: Dict[str, Any],
                      candidates: Dict[Tuple, Dict[str, Any]]) -> List[Dict[str, Any]]:
    service = _finding_service(ds)
    result_ids: List[int] = []
    update_fields = (
        'finding_type', 'severity', 'message', 'suggested_action',
        'suggested_amount', 'evidence', 'rule_version', 'policy_id')
    for _key, item in candidates.items():
        row = service.upsert(item, actor='system', update_fields=update_fields)
        result_ids.append(int(row['id']))
    # 重检后不再命中的规则类 open finding → resolved（保留历史，不物理删除）
    service.auto_resolve_stale(
        candidates.keys(), scope={'claim_id': int(claim['id'])},
        sources=('rule',), reason='自动重检不再命中')
    if not result_ids:
        return []
    placeholders = ', '.join('?' for _ in result_ids)
    return fetch_all(
        ds, 'SELECT * FROM %s WHERE id IN (%s) ORDER BY id ASC'
        % (TABLE_FINDING, placeholders), result_ids, TABLE_FINDING)


def _project_lines(ds, claim_id: int) -> List[Dict[str, Any]]:
    lines = _load_lines(ds, claim_id)
    findings = fetch_all(
        ds, 'SELECT * FROM %s WHERE claim_id = ?' % TABLE_FINDING,
        (int(claim_id),), TABLE_FINDING)
    by_line: Dict[int, List[Dict[str, Any]]] = {}
    for finding in findings:
        by_line.setdefault(int(finding.get('line_id') or 0), []).append(finding)
    for line in lines:
        line_id = int(line['id'])
        line_findings = by_line.get(line_id, [])
        open_findings = [f for f in line_findings if f.get('status') == 'open']
        if any(f.get('severity') in ('block', 'short_pay') for f in open_findings):
            policy_status = 'violation'
        elif open_findings:
            policy_status = 'warning'
        elif any(f.get('status') == 'waived' for f in line_findings):
            policy_status = 'waived'
        else:
            policy_status = 'compliant'
        waived_receipt = any(
            f.get('status') == 'waived' and f.get('finding_type') in RECEIPT_FINDING_TYPES
            for f in line_findings)
        if waived_receipt:
            receipt_status = 'waived'
        elif _verification_passed(ds, line):
            receipt_status = 'verified'
        elif receipt_presence(ds, line):
            receipt_status = 'attached'
        else:
            receipt_status = 'missing'
        updates: Dict[str, Any] = {
            'policy_status': policy_status,
            'receipt_status': receipt_status,
            'receipt_waived': 1 if waived_receipt else 0,
        }
        if updates != {
                'policy_status': line.get('policy_status'),
                'receipt_status': line.get('receipt_status'),
                'receipt_waived': line.get('receipt_waived'),}:
            update_row(ds, TABLE_LINE, line_id, updates)
    return lines


def reproject_claim_projections(ds, claim_id: int) -> List[Dict[str, Any]]:
    """只重算行级投影（finding 处理/票据链接变化后调用）。"""
    return _project_lines(ds, int(claim_id))


def evaluate_claim_compliance(ds, claim: Dict[str, Any],
                              lines: Optional[List[Dict[str, Any]]] = None,
                              *, snapshot: Optional[Dict[str, Any]] = None,
                              categories: Optional[Dict[int, Dict[str, Any]]] = None,
                              persist: bool = True, actor: Any = None,
                              run_duplicate: bool = True) -> Dict[str, Any]:
    claim = _as_dict(claim)
    claim_id = int(claim['id'])
    lines = [_as_dict(item) for item in (lines if lines is not None
                                         else _load_lines(ds, claim_id))]
    if lines and not any('claim_amount' in item for item in lines):
        pass
    if snapshot is None:
        snapshot = parse_json(claim.get('policy_snapshot'), None)
    if not snapshot:
        _pid, snapshot = build_policy_snapshot(ds, claim, lines,
                                               as_of=str(claim.get('submitted_at') or '')[:10] or None)
    rules = list(snapshot.get('rules') or [])
    for rule in rules:
        rule['params'] = _norm_params(rule.get('params'))
    if categories is None:
        categories = {int(row['id']): row for row in
                      fetch_all(ds, 'SELECT * FROM expense_categories', (), 'expense_categories')}

    receipt_threshold = None
    primary_id = snapshot.get('policy_id')
    for policy in snapshot.get('matched_policies') or []:
        if primary_id and int(policy.get('id') or 0) == int(primary_id):
            receipt_threshold = policy.get('receipt_threshold_amount')
            break
    rule_version = snapshot.get('rule_version')

    candidates: Dict[Tuple, Dict[str, Any]] = {}
    eligible_lines = [line for line in lines if _is_eligible_line(line)]

    # 1) 逐行：汇率、票据要求、重复报销
    for line in lines:
        if not _is_eligible_line(line):
            continue
        line_id = int(line['id'])
        line_category = int(line.get('expense_category_id') or 0)
        original_currency = line.get('original_currency_id')
        claim_currency = claim.get('currency_id')
        rate_value = line.get('exchange_rate')
        if original_currency not in (None, '') and claim_currency not in (None, '') \
                and int(original_currency) != int(claim_currency) and (
                rate_value in (None, '', 0) or float(rate_value or 0) <= 0):
            missing_policy = str(get_param(ds, 'expense_fx_missing_policy', 'block') or 'block').lower()
            severity = 'warn' if missing_policy == 'warn' else 'block'
            _add_candidate(
                candidates, claim, line_id=line_id, finding_type='fx_missing',
                finding_code='fx_missing', severity=severity,
                message='明细行缺少有效汇率（%s → %s，费用日 %s）'
                        % (original_currency, claim_currency, line.get('expense_date')),
                evidence={'line_id': line_id, 'expense_date': line.get('expense_date')},
                rule_version=rule_version)

        required, rule_id, rule_severity = _receipt_requirement(
            ds, claim, line, categories, rules, receipt_threshold)
        rule_obj = next((r for r in rules if int(r.get('id') or 0) == int(rule_id or 0)), None)
        if required and not receipt_presence(ds, line):
            severity = (rule_severity or 'block')
            _add_candidate(
                candidates, claim, line_id=line_id, rule=rule_obj,
                finding_type='receipt_missing',
                finding_code=(rule_obj or {}).get('rule_code') or 'receipt_required',
                severity=severity,
                message='明细行需提供票据，当前未检测到有效票据附件',
                evidence={'line_id': line_id, 'receipt_required': True},
                rule_version=rule_version)
        line['receipt_required'] = 1 if required else 0
        if persist:
            update_row(ds, TABLE_LINE, line_id, {
                'receipt_required': 1 if required else 0})

        if run_duplicate:
            duplicate_rule = next(
                (r for r in rules
                 if r.get('rule_type') == 'duplicate_check' and _rule_applies(r, line)), None)
            dup = _evaluate_duplicate(ds, claim, line)
            if dup:
                severity = (duplicate_rule or {}).get('severity') or 'audit'
                _add_candidate(
                    candidates, claim, line_id=line_id, rule=duplicate_rule,
                    finding_type='duplicate_suspected',
                    finding_code=(duplicate_rule or {}).get('rule_code') or 'duplicate_suspected',
                    severity=severity,
                    message='疑似重复报销：与报销单 %s 明细 #%s 金额/日期/商户相同'
                            % (dup.get('claim_no') or dup.get('claim_id'), dup.get('id')),
                    evidence={'matched_line_id': dup.get('id'),
                              'matched_claim_id': dup.get('claim_id')},
                    rule_version=rule_version)

    # 2) 规则求值（限额 / 票据 / 重复等）
    for rule in rules:
        rule_type = rule.get('rule_type')
        params = rule.get('params') or {}
        severity = rule.get('severity') or 'warn'
        rule_id = int(rule['id'])
        limit = rule.get('limit_amount')
        tolerance = float(params.get('tolerance') or 0)
        rule_currency = rule.get('currency_id')
        applicable = [line for line in eligible_lines if _rule_applies(rule, line)]
        if rule_type == 'receipt_required':
            # 已在逐行阶段按规则生成票据缺失发现
            continue

        def _amount_in_rule_currency(line: Dict[str, Any]) -> Optional[float]:
            if rule_currency in (None, '') or int(rule_currency) == int(claim.get('currency_id') or 0):
                return float(line.get('claim_amount') or 0)
            return _convert_amount(
                ds, line.get('claim_amount'), claim.get('currency_id'),
                rule_currency, str(line.get('expense_date') or '')[:10])

        if rule_type == 'limit_per_item' and limit not in (None, ''):
            for line in applicable:
                amount = _amount_in_rule_currency(line)
                if amount is None:
                    continue
                if amount > float(limit) + tolerance:
                    overage = round_money(amount - float(limit), 4)
                    _add_candidate(
                        candidates, claim, line_id=int(line['id']), rule=rule,
                        finding_type='policy_limit', finding_code=rule.get('rule_code'),
                        severity=severity,
                        message='单笔限额超限：%s 限额 %.2f，实际 %.2f' % (
                            rule.get('rule_code'), float(limit), amount),
                        suggested_amount=overage,
                        evidence={'line_id': int(line['id']), 'amount': amount,
                                  'limit_amount': float(limit),
                                  'currency_id': rule_currency},
                        rule_version=rule_version)
        elif rule_type in ('limit_per_day', 'limit_per_month') and limit not in (None, ''):
            buckets: Dict[str, List[Dict[str, Any]]] = {}
            for line in applicable:
                date_text = str(line.get('expense_date') or '')[:10]
                key = date_text if rule_type == 'limit_per_day' else date_text[:7]
                buckets.setdefault(key, []).append(line)
            for bucket_key, bucket_lines in sorted(buckets.items()):
                total = 0.0
                for line in bucket_lines:
                    amount = _amount_in_rule_currency(line)
                    if amount is None:
                        total = None
                        break
                    total += amount
                if total is None or total <= float(limit) + tolerance:
                    continue
                _add_candidate(
                    candidates, claim, line_id=0, rule=rule,
                    finding_type='policy_limit',
                    finding_code='%s:%s' % (rule.get('rule_code'), bucket_key),
                    severity=severity,
                    message='%s超限：%s 限额 %.2f，实际 %.2f' % (
                        '每日' if rule_type == 'limit_per_day' else '每月',
                        bucket_key, float(limit), total),
                    suggested_amount=round_money(total - float(limit), 4),
                    evidence={'bucket': bucket_key, 'amount': total,
                              'limit_amount': float(limit)},
                    rule_version=rule_version)
        elif rule_type in ('limit_per_trip', 'max_amount_total') and limit not in (None, ''):
            total = 0.0
            failed = False
            for line in applicable:
                amount = _amount_in_rule_currency(line)
                if amount is None:
                    failed = True
                    break
                total += amount
            if failed or total <= float(limit) + tolerance:
                continue
            _add_candidate(
                candidates, claim, line_id=0, rule=rule,
                finding_type='policy_limit',
                finding_code=rule.get('rule_code'),
                severity=severity,
                message='总限额超限：%s 限额 %.2f，实际 %.2f' % (
                    rule.get('rule_code'), float(limit), total),
                suggested_amount=round_money(total - float(limit), 4),
                evidence={'amount': total, 'limit_amount': float(limit)},
                rule_version=rule_version)

    # 2.5) P1 跨场景：事前申请门禁、日期一致性、公司卡匹配、票据查验、预算、商户风险
    approved_request = None
    if claim.get('request_id') not in (None, ''):
        try:
            from meta.services.expense_advance_service import require_approved_request
            approved_request = require_approved_request(
                ds, claim.get('request_id'),
                employee_id=claim.get('requester_employee_id'))
        except Exception:  # noqa: BLE001 - 旧库无请求表时按未关联处理
            approved_request = None
    for rule in [r for r in rules if r.get('rule_type') == 'require_request']:
        if approved_request:
            continue
        _add_candidate(
            candidates, claim, line_id=0, rule=rule,
            finding_type='request_missing',
            finding_code=rule.get('rule_code') or 'require_request',
            severity=rule.get('severity') or 'block',
            message='政策要求关联已批准的事前申请，当前未关联或申请未批准',
            evidence={'request_id': claim.get('request_id')},
            rule_version=rule_version)
    cross_rule = next(
        (r for r in rules if r.get('rule_type') == 'cross_scene_check'), None)
    cross_severity = (cross_rule or {}).get('severity') or 'audit'
    if approved_request:
        req_start = str(approved_request.get('start_date') or '')[:10]
        req_end = str(approved_request.get('end_date') or '')[:10]
        for line in eligible_lines:
            day = str(line.get('expense_date') or '')[:10]
            if not day:
                continue
            if (req_start and day < req_start) or (req_end and day > req_end):
                _add_candidate(
                    candidates, claim, line_id=int(line['id']), rule=cross_rule,
                    finding_type='time_conflict',
                    finding_code='cross_scene_time_conflict',
                    severity=cross_severity,
                    message='费用日期 %s 超出事前申请行程范围 %s ~ %s'
                            % (day, req_start or '-', req_end or '-'),
                    evidence={'expense_date': day, 'request_id': approved_request.get('id'),
                              'request_start_date': req_start,
                              'request_end_date': req_end},
                    rule_version=rule_version)
    if table_exists(ds, 'expense_card_transactions'):
        try:
            card_tolerance = float(get_param(ds, 'expense_card_match_tolerance', 1.0) or 1.0)
        except (TypeError, ValueError):
            card_tolerance = 1.0
        for line in eligible_lines:
            txn_id = line.get('corporate_card_transaction_id')
            if txn_id in (None, ''):
                continue
            txn = fetch_one(
                ds, 'SELECT * FROM expense_card_transactions WHERE id = ?',
                (int(txn_id),), 'expense_card_transactions')
            if not txn:
                _add_candidate(
                    candidates, claim, line_id=int(line['id']), rule=cross_rule,
                    finding_type='card_mismatch', finding_code='card_transaction_missing',
                    severity=cross_severity,
                    message='关联的公司卡流水不存在: %s' % txn_id,
                    evidence={'line_id': int(line['id']),
                              'corporate_card_transaction_id': txn_id},
                    rule_version=rule_version)
                continue
            if txn.get('status') in ('ignored', 'reversed'):
                _add_candidate(
                    candidates, claim, line_id=int(line['id']), rule=cross_rule,
                    finding_type='card_mismatch', finding_code='card_transaction_invalid',
                    severity=cross_severity,
                    message='公司卡流水状态为 %s，不可用于报销' % txn.get('status'),
                    evidence={'transaction_id': int(txn['id']),
                              'status': txn.get('status')},
                    rule_version=rule_version)
                continue
            line_currency = line.get('original_currency_id')
            txn_currency = txn.get('original_currency_id')
            if line_currency not in (None, '') and txn_currency not in (None, '') \
                    and int(line_currency) != int(txn_currency):
                _add_candidate(
                    candidates, claim, line_id=int(line['id']), rule=cross_rule,
                    finding_type='card_mismatch', finding_code='card_currency_mismatch',
                    severity=cross_severity,
                    message='公司卡流水币种与明细币种不一致',
                    evidence={'transaction_id': int(txn['id']),
                              'line_currency_id': line_currency,
                              'txn_currency_id': txn_currency},
                    rule_version=rule_version)
            else:
                line_amount = round_money(line.get('original_amount'), 4)
                txn_amount = round_money(txn.get('original_amount'), 4)
                if abs(line_amount - txn_amount) > card_tolerance + 0.01:
                    _add_candidate(
                        candidates, claim, line_id=int(line['id']), rule=cross_rule,
                        finding_type='card_mismatch', finding_code='card_amount_mismatch',
                        severity=cross_severity,
                        message='公司卡流水金额 %.4f 与明细金额 %.4f 偏差超过容差 %.4f'
                                % (txn_amount, line_amount, card_tolerance),
                        evidence={'transaction_id': int(txn['id']),
                                  'line_amount': line_amount,
                                  'txn_amount': txn_amount,
                                  'tolerance': card_tolerance},
                        rule_version=rule_version)
            line_merchant = ''.join(str(line.get('merchant_name') or '').split()).lower()
            txn_merchant = ''.join(str(txn.get('merchant_name') or '').split()).lower()
            if line_merchant and txn_merchant and line_merchant != txn_merchant:
                _add_candidate(
                    candidates, claim, line_id=int(line['id']), rule=cross_rule,
                    finding_type='card_mismatch', finding_code='card_merchant_mismatch',
                    severity=cross_severity,
                    message='公司卡流水商户与明细商户不一致',
                    evidence={'transaction_id': int(txn['id']),
                              'line_merchant': line.get('merchant_name'),
                              'txn_merchant': txn.get('merchant_name')},
                    rule_version=rule_version)
    if table_exists(ds, 'expense_document_verifications'):
        inv_rule = next(
            (r for r in rules if r.get('rule_type') == 'invoice_verification'), None)
        inv_severity = (inv_rule or {}).get('severity') or 'audit'
        for line in eligible_lines:
            verifications = fetch_all(
                ds, 'SELECT * FROM expense_document_verifications WHERE line_id = ?',
                (int(line['id']),), 'expense_document_verifications')
            if any(v.get('verification_type') == 'authenticity'
                   and v.get('result') == 'failed' for v in verifications):
                _add_candidate(
                    candidates, claim, line_id=int(line['id']), rule=inv_rule,
                    finding_type='invoice_verification_failed',
                    finding_code='invoice_verification_failed',
                    severity=inv_severity,
                    message='票据验真失败，请核对发票或更换票据',
                    evidence={'line_id': int(line['id'])},
                    rule_version=rule_version)
            if any(v.get('verification_type') == 'duplicate'
                   and v.get('result') == 'failed' for v in verifications):
                _add_candidate(
                    candidates, claim, line_id=int(line['id']), rule=inv_rule,
                    finding_type='invoice_duplicate',
                    finding_code='invoice_duplicate',
                    severity=inv_severity,
                    message='票据查重命中重复票据',
                    evidence={'line_id': int(line['id'])},
                    rule_version=rule_version)
            fingerprints = {v.get('document_fingerprint')
                            for v in verifications if v.get('document_fingerprint')}
            for fingerprint in fingerprints:
                others = fetch_all(
                    ds,
                    'SELECT * FROM expense_document_verifications WHERE '
                    "document_fingerprint = ? AND result = 'passed'",
                    (fingerprint,), 'expense_document_verifications')
                for other in others:
                    if int(other.get('claim_id') or 0) == int(claim_id) \
                            and int(other.get('line_id') or 0) == int(line['id']):
                        continue
                    if other.get('claim_id') in (None, '') \
                            or int(other.get('claim_id')) == int(claim_id):
                        continue
                    _add_candidate(
                        candidates, claim, line_id=int(line['id']), rule=inv_rule,
                        finding_type='invoice_duplicate',
                        finding_code='invoice_duplicate_fingerprint',
                        severity='audit',
                        message='票据指纹与其他报销单已通过票据重复',
                        evidence={'line_id': int(line['id']),
                                  'document_fingerprint': fingerprint,
                                  'duplicate_claim_id': other.get('claim_id'),
                                  'duplicate_verification_id': other.get('id')},
                        rule_version=rule_version)
                    break
    try:
        from meta.services.expense_budget_service import check_claim as _check_budgets
        budget_result = _check_budgets(ds, claim, lines, rules=rules)
        for item in budget_result.get('findings') or []:
            _add_candidate(
                candidates, claim, line_id=0, rule=item.get('rule'),
                finding_type=item.get('finding_type') or 'budget_exceeded',
                finding_code=item.get('finding_code') or 'budget_exceeded',
                severity=item.get('severity') or 'audit',
                message=item.get('message') or '预算校验未通过',
                suggested_amount=item.get('suggested_amount'),
                evidence=item.get('evidence'),
                rule_version=rule_version)
    except Exception:  # noqa: BLE001 - 预算表缺失时跳过预算校验
        pass
    try:
        risk_raw = str(get_param(ds, 'expense_merchant_risk_check', '') or '')
        risk_list = {''.join(part.split()).lower()
                     for part in risk_raw.split(',') if part.strip()}
        if risk_list:
            for line in eligible_lines:
                merchant = ''.join(str(line.get('merchant_name') or '').split()).lower()
                if merchant and merchant in risk_list:
                    _add_candidate(
                        candidates, claim, line_id=int(line['id']),
                        finding_type='merchant_risk',
                        finding_code='merchant_risk',
                        severity='audit',
                        message='商户命中风险黑名单: %s' % line.get('merchant_name'),
                        evidence={'line_id': int(line['id']),
                                  'merchant_name': line.get('merchant_name')},
                        rule_version=rule_version)
    except Exception:  # noqa: BLE001
        pass

    # 3) 分摊校验（存在分摊记录或明细金额 > 0 时校验行分摊合计）
    if table_exists(ds, 'expense_claim_allocations'):
        allocations = _load_allocations(ds, claim_id)
        if allocations:
            sums: Dict[int, float] = {}
            for allocation in allocations:
                sums[int(allocation['line_id'])] = round_money(
                    sums.get(int(allocation['line_id']), 0.0)
                    + float(allocation.get('allocated_amount') or 0), 4)
            for line in eligible_lines:
                line_id = int(line['id'])
                target = line.get('approved_amount')
                if target in (None, ''):
                    target = line.get('claim_amount') or 0
                total = sums.get(line_id, 0.0)
                if abs(round_money(total, 4) - round_money(target, 4)) > 0.01:
                    _add_candidate(
                        candidates, claim, line_id=line_id,
                        finding_type='allocation_invalid',
                        finding_code='allocation_sum',
                        severity='block',
                        message='分摊合计 %.2f 与明细可付金额 %.2f 不一致'
                                % (total, float(target)),
                        evidence={'allocated_total': total, 'expected': float(target)},
                        rule_version=rule_version)

    result: Dict[str, Any] = {
        'policy_id': primary_id,
        'snapshot': snapshot,
        'rule_version': rule_version,
        'findings': [],
    }
    if persist:
        persisted = _persist_findings(ds, claim, candidates)
        result['findings'] = persisted
        _project_lines(ds, claim_id)
        blocked = any(
            f.get('status') == 'open' and f.get('severity') == 'block'
            for f in persisted)
        result['blocked'] = blocked
        result['violations'] = sum(
            1 for f in persisted if f.get('status') == 'open')
        emit_event(ds, 'expense_claim.compliance_evaluated', 'expense_claim',
                   claim_id, {'policy_id': primary_id,
                              'findings': len(persisted),
                              'blocked': blocked}, dedupe_suffix=rule_version)
    else:
        result['candidates'] = list(candidates.values())
        result['findings'] = list(candidates.values())
        result['blocked'] = any(c['severity'] == 'block' for c in candidates.values())
    return result


# ── finding 查询与处理 ────────────────────────────────────────────────────
def get_finding(ds, finding_id: int) -> Dict[str, Any]:
    row = fetch_one(ds, 'SELECT * FROM %s WHERE id = ?' % TABLE_FINDING,
                    (int(finding_id),), TABLE_FINDING)
    if not row:
        fail('expense_finding_not_found', '合规发现不存在: %s' % finding_id, 404)
    return row


def list_findings(ds, claim_id: Optional[int] = None, status: Optional[str] = None,
                  severity: Optional[str] = None,
                  line_id: Optional[int] = None) -> List[Dict[str, Any]]:
    sql = 'SELECT * FROM %s WHERE 1=1' % TABLE_FINDING
    params: List[Any] = []
    if claim_id not in (None, ''):
        sql += ' AND claim_id = ?'
        params.append(int(claim_id))
    if status:
        sql += ' AND status = ?'
        params.append(status)
    if severity:
        sql += ' AND severity = ?'
        params.append(severity)
    if line_id not in (None, ''):
        sql += ' AND line_id = ?'
        params.append(int(line_id))
    sql += ' ORDER BY id DESC'
    return fetch_all(ds, sql, params, TABLE_FINDING)


_ACTION_STATUS = {
    'waive': 'waived', 'waive_receipt': 'waived', 'waived': 'waived',
    'resolve': 'resolved', 'resolved': 'resolved', 'confirm': 'resolved',
    'reject': 'rejected', 'rejected': 'rejected', 'dismiss': 'rejected',
}


def resolve_finding(ds, finding_id: int, action: str, reason: Optional[str] = None,
                    actor: Any = None, permissions: Optional[Any] = None) -> Dict[str, Any]:
    service = _finding_service(ds)
    return service.resolve(
        finding_id, action, reason=reason, actor=actor, permissions=permissions)


def open_blocking_findings(ds, claim_id: int) -> List[Dict[str, Any]]:
    return fetch_all(
        ds, "SELECT * FROM %s WHERE claim_id = ? AND status = 'open' "
            "AND severity = 'block' ORDER BY id ASC" % TABLE_FINDING,
        (int(claim_id),), TABLE_FINDING)


def open_findings_summary(ds, claim_id: int) -> Dict[str, int]:
    rows = fetch_all(
        ds, "SELECT severity, COUNT(*) AS cnt FROM %s WHERE claim_id = ? "
            "AND status = 'open' GROUP BY severity" % TABLE_FINDING,
        (int(claim_id),), TABLE_FINDING)
    return {row['severity']: int(row['cnt']) for row in rows}
