# -*- coding: utf-8 -*-
"""费控投影服务（EX-04 / EX-07 单一投影实现）。

唯一职责：把所有派生列（汇总缓存 / 行 policy_status / receipt_status /
receipt_waived / claim approval_status / audit_status 镜像）从事实源重算并写入。
事实源 = expense_claim / expense_claim_line / expense_compliance_findings /
expense_document_verifications / expense_payment / expense_advance_applications。

除本模块外，任何服务不得定义同名函数或直接 update_row 写派生列。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from meta.services.expense_common import (
    TABLE_CLAIM,
    TABLE_FINDING,
    TABLE_LINE,
    ExpenseError,
    fail,
    fetch_all,
    fetch_one,
    round_money,
    table_exists,
    update_row,
)

RECEIPT_FINDING_TYPES = ('receipt_missing', 'receipt_invalid')

TOTAL_FIELDS = (
    'total_claimed_amount', 'total_approved_amount', 'total_short_paid_amount',
    'employee_payable_amount', 'card_issuer_payable_amount',
    'corporate_paid_amount', 'advance_applied_amount', 'net_payable_amount',
    'total_paid_amount',
)
LINE_PROJECTION_FIELDS = ('policy_status', 'receipt_status', 'receipt_waived',
                          'short_paid_amount')
MIRROR_FIELDS = ('approval_status', 'audit_status')


def _require_claim(ds, claim_id: int) -> Dict[str, Any]:
    claim = fetch_one(ds, 'SELECT * FROM %s WHERE id = ?' % TABLE_CLAIM,
                      (int(claim_id),), TABLE_CLAIM)
    if not claim:
        fail('expense_claim_not_found', '报销单不存在: %s' % claim_id, 404)
    return claim


def _claim_lines(ds, claim_id: int) -> List[Dict[str, Any]]:
    return fetch_all(
        ds, 'SELECT * FROM %s WHERE claim_id = ? ORDER BY line_no ASC, id ASC'
        % TABLE_LINE, (int(claim_id),), TABLE_LINE)


def _eligible_line(line: Dict[str, Any]) -> bool:
    if line.get('is_personal_expense'):
        return False
    return (line.get('line_status') or 'active') not in ('rejected', 'returned')


def _compute_totals(ds, claim_id: int) -> Dict[str, float]:
    lines = _claim_lines(ds, claim_id)
    total_claimed = total_approved = total_short = 0.0
    employee_payable = card_payable = corporate_paid = 0.0
    for line in lines:
        if not _eligible_line(line):
            continue
        claimed = round_money(float(line.get('claim_amount') or 0), 4)
        approved_raw = line.get('approved_amount')
        approved = (float(approved_raw) if approved_raw not in (None, '')
                    else claimed)
        approved = round_money(approved, 4)
        total_claimed += claimed
        total_approved += approved
        total_short += max(0.0, round_money(claimed - approved, 4))
        source = line.get('funding_source') or ''
        if source == 'employee_personal':
            employee_payable += approved
        elif source == 'corporate_card':
            card_payable += approved
        elif source == 'corporate_paid':
            corporate_paid += approved
    advance_applied = 0.0
    if table_exists(ds, 'expense_advance_applications'):
        try:
            row = fetch_one(
                ds,
                'SELECT COALESCE(SUM(applied_amount), 0) AS total '
                'FROM expense_advance_applications WHERE claim_id = ? '
                "AND status NOT IN ('reversed', 'cancelled')",
                (int(claim_id),), 'expense_advance_applications')
            advance_applied = round_money(row['total'] if row else 0, 4)
        except Exception:  # noqa: BLE001
            advance_applied = 0.0
    net_payable = round_money(max(0.0, employee_payable - advance_applied), 4)
    total_paid = 0.0
    if table_exists(ds, 'expense_payments'):
        row = fetch_one(
            ds,
            "SELECT COALESCE(SUM(payment_amount), 0) AS total FROM expense_payments "
            "WHERE claim_id = ? AND status = 'paid'",
            (int(claim_id),), 'expense_payments')
        total_paid = round_money(row['total'] if row else 0, 4)
    return {
        'total_claimed_amount': round_money(total_claimed, 4),
        'total_approved_amount': round_money(total_approved, 4),
        'total_short_paid_amount': round_money(total_short, 4),
        'employee_payable_amount': round_money(employee_payable, 4),
        'card_issuer_payable_amount': round_money(card_payable, 4),
        'corporate_paid_amount': round_money(corporate_paid, 4),
        'advance_applied_amount': round_money(advance_applied, 4),
        'net_payable_amount': net_payable,
        'total_paid_amount': total_paid,
    }


def recompute_claim_totals(ds, claim_id: int) -> Dict[str, Any]:
    """汇总派生缓存重算（唯一写入口）。"""
    claim = _require_claim(ds, claim_id)
    totals = _compute_totals(ds, claim_id)
    update_row(ds, TABLE_CLAIM, int(claim_id), totals)
    return {**claim, **totals}


#: 兼容旧名（同对象再导出；不保留独立实现）
recalculate_claim_totals = recompute_claim_totals


def _receipt_presence(ds, line: Dict[str, Any]) -> bool:
    line_id = line.get('id')
    if line_id and table_exists(ds, 'attachment_links'):
        sql = ('SELECT id FROM attachment_links WHERE target_type = ? AND target_id = ?')
        params: List[Any] = ['expense_claim_line', str(int(line_id))]
        try:
            columns = ds.execute('PRAGMA table_info(attachment_links)').fetchall()
            names = {row[1] for row in columns}
            if 'status' in names:
                sql += " AND status = 'active'"
            from meta.core.domain_repo import scoped
            sql2, params2 = scoped(ds, sql, params, 'attachment_links')
            if ds.execute(sql2, params2).fetchone():
                return True
        except Exception:  # noqa: BLE001
            pass
        return False
    return bool(line.get('receipt_attachment_id'))


def _verification_passed(ds, line: Dict[str, Any]) -> bool:
    if not table_exists(ds, 'expense_document_verifications'):
        return False
    try:
        from meta.core.domain_repo import scoped
        sql, params = scoped(
            ds,
            "SELECT id FROM expense_document_verifications WHERE line_id = ? "
            "AND verification_type = 'authenticity' AND result = 'passed' LIMIT 1",
            [int(line.get('id') or 0)], 'expense_document_verifications')
        return bool(ds.execute(sql, params).fetchone())
    except Exception:  # noqa: BLE001
        return False


def _expected_line_projection(ds, line: Dict[str, Any],
                              findings_by_line: Dict[int, List[Dict[str, Any]]]
                              ) -> Dict[str, Any]:
    line_id = int(line['id'])
    line_findings = findings_by_line.get(line_id, [])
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
        f.get('status') == 'waived'
        and f.get('finding_type') in RECEIPT_FINDING_TYPES
        for f in line_findings)
    if waived_receipt:
        receipt_status = 'waived'
    elif _verification_passed(ds, line):
        receipt_status = 'verified'
    elif _receipt_presence(ds, line):
        receipt_status = 'attached'
    else:
        receipt_status = 'missing'
    claimed = round_money(float(line.get('claim_amount') or 0), 4)
    approved_raw = line.get('approved_amount')
    approved = (float(approved_raw) if approved_raw not in (None, '')
                else claimed)
    short_paid = round_money(max(0.0, claimed - round_money(approved, 4)), 4)
    return {
        'policy_status': policy_status,
        'receipt_status': receipt_status,
        'receipt_waived': 1 if waived_receipt else 0,
        'short_paid_amount': short_paid,
    }


def _findings_by_line(ds, claim_id: int) -> Dict[int, List[Dict[str, Any]]]:
    findings = fetch_all(
        ds, 'SELECT * FROM %s WHERE claim_id = ?' % TABLE_FINDING,
        (int(claim_id),), TABLE_FINDING)
    by_line: Dict[int, List[Dict[str, Any]]] = {}
    for finding in findings:
        by_line.setdefault(int(finding.get('line_id') or 0), []).append(finding)
    return by_line


def reproject_claim_projections(ds, claim_id: int) -> List[Dict[str, Any]]:
    """只重算行级投影（finding 处理/票据链接变化后调用）。"""
    lines = _claim_lines(ds, claim_id)
    by_line = _findings_by_line(ds, claim_id)
    for line in lines:
        updates = _expected_line_projection(ds, line, by_line)
        current = {key: line.get(key) for key in LINE_PROJECTION_FIELDS}
        if updates != current:
            update_row(ds, TABLE_LINE, int(line['id']), updates)
    return lines


def _task_approval_status(ds, claim_id: int) -> Optional[str]:
    if not table_exists(ds, 'tasks'):
        return None
    try:
        row = fetch_one(
            ds,
            "SELECT status FROM tasks WHERE object_type = 'expense_claim' "
            "AND object_id = ? AND type = 'approval' ORDER BY id DESC LIMIT 1",
            (int(claim_id),), 'tasks')
    except Exception:  # noqa: BLE001
        return None
    if not row:
        return None
    status = str(row.get('status') or '')
    if status in ('completed', 'approved', 'done'):
        return 'approved'
    if status in ('pending', 'in_progress', 'open'):
        return 'pending'
    return None


def expected_status_mirrors(ds, claim: Dict[str, Any]) -> Dict[str, str]:
    claim_id = int(claim['id'])
    status = str(claim.get('status') or '')
    audit_required = bool(claim.get('audit_required') or claim.get('is_audit_required'))
    if status in ('draft', 'submitted'):
        approval_status = 'not_required'
    elif status == 'pending_approval':
        approval_status = 'pending'
    elif status == 'audit_pending':
        # 进入 audit_pending 前置审批门禁已满足（审批通过或无需审批）
        approval_status = 'approved'
    elif status in ('approved', 'ready_for_payment', 'paid', 'closed'):
        approval_status = 'approved'
    elif status == 'rejected':
        approval_status = 'rejected'
    elif status == 'withdrawn':
        approval_status = 'withdrawn'
    else:
        approval_status = 'not_required'
    if status in ('draft', 'submitted', 'pending_approval'):
        audit_status = 'pending'
    elif status == 'audit_pending':
        audit_status = 'in_review'
    elif status in ('approved', 'ready_for_payment', 'paid', 'closed', 'rejected'):
        audit_status = 'completed' if audit_required else 'waived'
    elif status == 'returned':
        audit_status = 'pending'
    else:
        audit_status = 'pending'
    return {'approval_status': approval_status, 'audit_status': audit_status}


def project_claim_status_mirrors(ds, claim_id: int) -> Dict[str, Any]:
    """状态镜像投影：approval_status / audit_status 只由本函数写。"""
    claim = _require_claim(ds, claim_id)
    mirrors = expected_status_mirrors(ds, claim)
    updates = {key: value for key, value in mirrors.items()
               if claim.get(key) != value}
    if updates:
        update_row(ds, TABLE_CLAIM, int(claim_id), updates)
        claim = _require_claim(ds, claim_id)
    return claim


def rebuild_claim_projections(ds, claim_id: int) -> Dict[str, Any]:
    """totals + line projections + status mirrors 一次重建。"""
    recompute_claim_totals(ds, claim_id)
    reproject_claim_projections(ds, claim_id)
    project_claim_status_mirrors(ds, claim_id)
    return _require_claim(ds, claim_id)


def verify_claim_projections(ds, claim_id: int) -> List[Dict[str, Any]]:
    """只读比对：返回存储投影与事实重算的差异（空 = 一致）。"""
    claim = _require_claim(ds, claim_id)
    diffs: List[Dict[str, Any]] = []
    expected_totals = _compute_totals(ds, claim_id)
    for field in TOTAL_FIELDS:
        actual = claim.get(field)
        expected = expected_totals[field]
        try:
            same = abs(float(actual or 0) - float(expected)) < 0.00005
        except (TypeError, ValueError):
            same = False
        if not same:
            diffs.append({'kind': 'claim_total', 'claim_id': int(claim_id),
                          'field': field, 'expected': expected, 'actual': actual})
    by_line = _findings_by_line(ds, claim_id)
    for line in _claim_lines(ds, claim_id):
        expected_line = _expected_line_projection(ds, line, by_line)
        for field in LINE_PROJECTION_FIELDS:
            actual = line.get(field)
            expected = expected_line[field]
            if field == 'short_paid_amount':
                try:
                    same = abs(float(actual or 0) - float(expected)) < 0.00005
                except (TypeError, ValueError):
                    same = False
            else:
                same = actual == expected
            if not same:
                diffs.append({'kind': 'line_projection',
                              'claim_id': int(claim_id),
                              'line_id': int(line['id']), 'field': field,
                              'expected': expected, 'actual': actual})
    mirrors = expected_status_mirrors(ds, claim)
    for field in MIRROR_FIELDS:
        if claim.get(field) != mirrors[field]:
            diffs.append({'kind': 'claim_mirror', 'claim_id': int(claim_id),
                          'field': field, 'expected': mirrors[field],
                          'actual': claim.get(field)})
    return diffs


__all__ = [
    'LINE_PROJECTION_FIELDS', 'MIRROR_FIELDS', 'RECEIPT_FINDING_TYPES',
    'TOTAL_FIELDS', 'expected_status_mirrors', 'project_claim_status_mirrors',
    'rebuild_claim_projections', 'recalculate_claim_totals',
    'recompute_claim_totals', 'reproject_claim_projections',
    'verify_claim_projections',
]
