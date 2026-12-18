# -*- coding: utf-8 -*-
"""AI 辅助审核 / 自动化分级 / 政策草稿服务（D14 / L1）。

依据: docs/specs/spec-finance-expense-control-2026-12-18.md §5.6 / §6.12 / §6.13
口径:
  · AI 只产生建议 finding（source=ai，带 confidence/evidence）与草稿，不越权；
  · automation_mode=suggest|half_auto|full_auto 仅命中低风险/阈值/抽检条件时推进，
    每次自动决策写 audit_logs（decision/snapshot/confidence/sampling）；
  · 抽检命中 → 自动通过后转 audit_pending（人工审计）；
  · 自然语言政策草稿强制 status=draft，不直接生效。
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from meta.services.automation_governance_service import (
    AUTOMATION_MODES,
    AutomationGovernanceService,
)
from meta.services.expense_common import (
    TABLE_CLAIM,
    TABLE_FINDING,
    TABLE_LINE,
    audit,
    dumps_json,
    emit_event,
    fail,
    fetch_all,
    fetch_one,
    insert_row,
    now_iso,
    parse_json,
    resolve_base_currency_id,
    round_money,
    today_iso,
)

SEVERITY_RANK = {'warn': 1, 'short_pay': 2, 'audit': 3, 'block': 4}


def _governance(ds) -> AutomationGovernanceService:
    return AutomationGovernanceService(ds, object_type='expense_claim')


def _require_claim(ds, claim_id: int) -> Dict[str, Any]:
    row = fetch_one(ds, 'SELECT * FROM %s WHERE id = ?' % TABLE_CLAIM,
                    (int(claim_id),), TABLE_CLAIM)
    if not row:
        fail('expense_claim_not_found', '报销单不存在: %s' % claim_id, 404)
    return row


def _claim_lines(ds, claim_id: int) -> List[Dict[str, Any]]:
    return fetch_all(
        ds, 'SELECT * FROM %s WHERE claim_id = ? ORDER BY line_no ASC, id ASC'
        % TABLE_LINE, (int(claim_id),), TABLE_LINE)


def _snapshot_rules(claim: Dict[str, Any]) -> List[Dict[str, Any]]:
    snapshot = parse_json(claim.get('policy_snapshot'), None) or {}
    return list(snapshot.get('rules') or [])


def suggest_claim_review(ds, claim_id: int, actor: Any = None) -> Dict[str, Any]:
    """生成 source=ai 建议 finding（幂等）；不改变业务状态。"""
    claim = _require_claim(ds, claim_id)
    lines = _claim_lines(ds, claim_id)
    threshold = _governance(ds).get_confidence_threshold()
    suggestions: List[Dict[str, Any]] = []
    for line in lines:
        if line.get('is_personal_expense'):
            continue
        amount = float(line.get('claim_amount') or 0)
        missing_desc = not str(line.get('description') or '').strip()
        missing_merchant = not str(line.get('merchant_name') or '').strip()
        if amount >= 1000 and (missing_desc or missing_merchant):
            suggestions.append({
                'line_id': int(line['id']),
                'finding_type': 'other',
                'finding_code': 'ai_review_missing_context_%s' % line['id'],
                'severity': 'warn',
                'message': 'AI 建议：金额 >= 1000 的明细缺少摘要或商户名称，请补充业务背景',
                'suggested_action': 'warn',
                'evidence': dumps_json({'line_id': int(line['id']), 'amount': amount,
                                        'reason': 'missing_context'}),
                'confidence': 0.7,
            })
        merchant = str(line.get('merchant_name') or '').lower()
        if merchant and any(token in merchant for token in ('casino', 'crypto', 'gambling',
                                                            '赌场', '娱乐城')):
            suggestions.append({
                'line_id': int(line['id']),
                'finding_type': 'merchant_risk',
                'finding_code': 'ai_review_merchant_risk_%s' % line['id'],
                'severity': 'warn',
                'message': 'AI 建议：商户名称疑似高风险消费，请人工复核',
                'suggested_action': 'warn',
                'evidence': dumps_json({'line_id': int(line['id']),
                                        'merchant_name': line.get('merchant_name')}),
                'confidence': 0.8,
            })
    persisted: List[Dict[str, Any]] = []
    with ds.transaction():
        for item in suggestions:
            existing = fetch_one(
                ds,
                'SELECT * FROM %s WHERE claim_id = ? AND line_id = ? '
                'AND policy_rule_id = 0 AND finding_code = ?' % TABLE_FINDING,
                (int(claim_id), item['line_id'], item['finding_code']), TABLE_FINDING)
            if existing:
                persisted.append(existing)
                continue
            row = {
                'claim_id': int(claim_id),
                'line_id': item['line_id'],
                'policy_id': None,
                'policy_rule_id': 0,
                'finding_type': item['finding_type'],
                'finding_code': item['finding_code'][:64],
                'severity': item['severity'],
                'message': item['message'][:500],
                'source': 'ai',
                'status': 'open',
                'suggested_action': item['suggested_action'],
                'evidence': item['evidence'],
                'confidence': item['confidence'],
                'rule_version': 'ai-review-p1',
            }
            new_id = insert_row(ds, TABLE_FINDING, row)
            persisted.append(fetch_one(ds, 'SELECT * FROM %s WHERE id = ?' % TABLE_FINDING,
                                       (int(new_id),), TABLE_FINDING))
            audit(ds, 'expense_compliance_finding', new_id, 'ai_suggest', after=row,
                  actor=actor or 'ai')
        audit(ds, 'expense_claim', claim_id, 'ai_review', after={
            'suggestions': len(persisted),
            'threshold': threshold,
            'below_threshold': sum(
                1 for item in persisted
                if float(item.get('confidence') or 0) < threshold),
        }, actor=actor or 'ai')
        emit_event(ds, 'expense.ai.reviewed', 'expense_claim', claim_id,
                   {'suggestions': len(persisted), 'threshold': threshold})
    return {
        'claim_id': int(claim_id),
        'suggestions': persisted,
        'count': len(persisted),
        'threshold': threshold,
    }


def _automation_mode(ds) -> str:
    return _governance(ds).get_mode()


def evaluate_automation(ds, claim: Dict[str, Any],
                        findings: Optional[List[Dict[str, Any]]] = None,
                        *, random_value: Optional[float] = None,
                        random_source: Optional[Any] = None) -> Dict[str, Any]:
    """判定自动审核是否可推进（只读）；返回 decision/reason/sampled/audit_required。"""
    gov = _governance(ds)
    mode = gov.get_mode()
    rules = _snapshot_rules(claim)
    if findings is None:
        findings = fetch_all(
            ds, "SELECT * FROM %s WHERE claim_id = ? AND status = 'open'" % TABLE_FINDING,
            (int(claim['id']),), TABLE_FINDING)
    open_findings = [f for f in findings if f.get('status', 'open') == 'open']
    severity_list = [(f.get('severity') or 'warn') for f in open_findings]
    threshold = gov.get_confidence_threshold()
    base = {
        'mode': mode,
        'eligible': False,
        'decision': 'manual',
        'reason': 'mode_suggest',
        'sampled': False,
        'audit_required': bool(claim.get('audit_required') or claim.get('is_audit_required')),
        'confidence_threshold': threshold,
        'open_findings': len(open_findings),
        'max_severity': max((SEVERITY_RANK.get(s, 0) for s in severity_list), default=0),
        'rule_hits': [],
        'input_snapshot': {
            'claim_id': claim.get('id'),
            'status': claim.get('status'),
            'total_claimed_amount': claim.get('total_claimed_amount'),
            'audit_required': bool(claim.get('audit_required') or claim.get('is_audit_required')),
            'finding_codes': [f.get('finding_code') for f in open_findings],
        },
    }
    if mode == 'suggest':
        return base
    severe = [f for f in open_findings
              if (f.get('severity') or 'warn') in ('block', 'short_pay', 'audit')]
    if severe:
        base['reason'] = 'open_blocking_or_audit_findings'
        return base
    if mode == 'half_auto':
        warnings = [f for f in open_findings if (f.get('severity') or 'warn') == 'warn']
        if warnings:
            base['reason'] = 'open_warn_findings'
            return base
    # full_auto 额外条件：AI 置信度阈值 + auto_approve 规则
    if mode == 'full_auto':
        ai_low = [f for f in open_findings
                  if f.get('source') == 'ai'
                  and float(f.get('confidence') if f.get('confidence') is not None else 1.0)
                  < threshold]
        if ai_low:
            base['reason'] = 'ai_confidence_below_threshold'
            return base
        auto_rules = [r for r in rules if r.get('rule_type') == 'auto_approve']
        if auto_rules:
            rule = auto_rules[0]
            base['rule_hits'].append({
                'rule_code': rule.get('rule_code'), 'rule_type': 'auto_approve',
                'limit_amount': rule.get('limit_amount')})
            limit = rule.get('limit_amount')
            if limit not in (None, ''):
                total = round_money(claim.get('total_claimed_amount') or 0, 4)
                if total > float(limit) + 0.01:
                    base['reason'] = 'auto_approve_limit_exceeded'
                    return base
            params = rule.get('params') or {}
            if not isinstance(params, dict):
                try:
                    params = parse_json(params, {}) or {}
                except Exception:  # noqa: BLE001
                    params = {}
            blocked_categories = set(int(x) for x in (params.get('blocked_categories') or [])
                                     if str(x).isdigit())
            if blocked_categories:
                line_categories = {
                    int(line.get('expense_category_id') or 0)
                    for line in _claim_lines(ds, int(claim['id']))}
                if line_categories & blocked_categories:
                    base['reason'] = 'category_blocked_for_auto'
                    return base
    # 抽检（规则配置唯一来源：政策规则；随机源可注入保证可复现）
    sampling_rule = gov.sampling_rule(rules)
    sampled = False
    if sampling_rule:
        base['rule_hits'].append({
            'rule_code': sampling_rule.get('rule_code'),
            'rule_type': sampling_rule.get('rule_type'),
            'rate': gov.sampling_rate(sampling_rule)})
        sampled = gov.should_sample(
            rules, random_value=random_value, random_source=random_source)
    base['eligible'] = True
    base['sampled'] = bool(sampled)
    if sampled:
        base['decision'] = 'auto_approve_with_audit'
        base['audit_required'] = True
        base['reason'] = 'sampled_for_audit'
    else:
        base['decision'] = 'auto_approve'
        base['reason'] = 'auto_conditions_met'
    if claim.get('audit_required') or claim.get('is_audit_required'):
        base['audit_required'] = True
        base['decision'] = 'auto_approve_with_audit'
        base['reason'] = base['reason'] if base['reason'] != 'auto_conditions_met' \
            else 'policy_audit_required'
    return base


def generate_policy_draft(ds, text: str, actor: Any = None) -> Dict[str, Any]:
    """自然语言 → 政策草稿（强制 draft，不自动生效）。"""
    content = str(text or '').strip()
    if not content:
        fail('expense_validation_error', '政策描述文本不能为空')
    first_line = content.splitlines()[0].strip()[:120] or 'AI 政策草稿'
    name = first_line if len(first_line) <= 60 else first_line[:60]
    count_row = fetch_one(ds, 'SELECT COUNT(*) AS cnt FROM expense_policies', ())
    seq = int((count_row or {}).get('cnt') or 0) + 1
    code = 'POL-AI-%04d' % seq
    while fetch_one(ds, 'SELECT id FROM expense_policies WHERE code = ?', (code,)):
        seq += 1
        code = 'POL-AI-%04d' % seq
    rules: List[Dict[str, Any]] = []
    limit_match = re.search(
        r'(?:限额|限额为|limit|不超过|上限)\s*[:：]?\s*([0-9]+(?:\.[0-9]+)?)', content,
        flags=re.IGNORECASE)
    if limit_match:
        rules.append({
            'rule_code': 'R01',
            'rule_type': 'limit_per_item',
            'severity': 'warn',
            'limit_amount': float(limit_match.group(1)),
            'description': 'AI 提取限额 %s' % limit_match.group(1),
        })
    from meta.services.expense_policy_service import create_policy
    with ds.transaction():
        policy = create_policy(ds, {
            'code': code,
            'name': name,
            'scope_type': 'global',
            'effective_from': today_iso(),
            'currency_id': resolve_base_currency_id(ds),
            'description': content,
        }, actor=actor, rules=rules)
        audit(ds, 'expense_policy', int(policy['id']), 'ai_draft', after={
            'source_text': content,
            'extracted_rules': len(rules),
            'status': policy.get('status'),
        }, actor=actor or 'ai')
        emit_event(ds, 'expense.policy.ai_draft', 'expense_policy', int(policy['id']),
                   {'code': code, 'rules': len(rules)})
    return {'policy': policy, 'draft': True, 'source_text': content}
