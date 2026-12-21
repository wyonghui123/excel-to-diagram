# -*- coding: utf-8 -*-
"""交易领域 lint 插件首批试点（P1，advisory/WARN，不重复 MG-05/TBG 通用判定）。

- TINV-01 库存冲正唯一性契约：inventory_transaction 必须有 reversal_of_transaction_id
  及唯一索引；inventory_issue 必须保留 reversal_of_issue_id 冲正溯源字段。
- TQL-01 质量检验状态目录一致性：inspection 的 states 状态目录与 status.enum_values
  必须同口径（双向一致，防止状态目录/枚举漂移）。
- TFIN-01 财务发票冲销对称性：vendor_invoice / customer_invoice 必须保留
  reversal_of_invoice_id 及唯一索引（一张原单最多红冲一次）。

领域规则默认 WARN/advisory；进入 ERROR 前须经评审与准入清单（spec §5.4）。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

from meta.governance.schema_index import SchemaIndex
from meta.transaction import config as tcfg
from meta.transaction.lint_rules.registry import Rule, issue, register

_SPEC = tcfg.SPEC_REF + ' §5.4'
_RULES_CACHE: List[Rule] = []


def _line_of(root: Path, rel: str, token: str) -> int:
    path = root / rel
    try:
        text = path.read_text(encoding='utf-8', errors='replace')
    except OSError:
        return 0
    for no, line in enumerate(text.splitlines(), 1):
        if token in line:
            return no
    return 0


def _rel(rec: Dict[str, Any]) -> str:
    return 'meta/schemas/%s' % rec.get('filename')


def _has_unique_index(rec: Dict[str, Any], field: str) -> bool:
    raw = rec.get('raw') or {}
    for idx in raw.get('indexes') or []:
        if not isinstance(idx, dict) or idx.get('unique') is not True:
            continue
        fields = idx.get('fields') or []
        if field in [str(x) for x in fields]:
            return True
    return False


def _rule(rule_id: str) -> Rule:
    for item in _RULES_CACHE:
        if item.rule_id == rule_id:
            return item
    raise RuntimeError('%s not registered' % rule_id)


def _check_tinv01(root: Path) -> List[Dict[str, Any]]:
    root = Path(root)
    idx = SchemaIndex(root)
    rec = idx.get('inventory_transaction')
    found: List[Dict[str, Any]] = []
    rule = _rule('TINV-01')
    if rec is None:
        return [issue(
            rule, '缺少 inventory_transaction schema，无法校验库存冲正唯一性契约',
            file='meta/schemas', object='inventory_transaction',
            field='reversal_of_transaction_id',
            fix_hint='补充 inventory_transaction schema 或确认对象命名变更',
            baseline_key='TINV-01|meta/schemas|-|missing-schema')]
    rel = _rel(rec)
    fields = set(rec.get('fields') or ())
    if 'reversal_of_transaction_id' not in fields:
        found.append(issue(
            rule, 'inventory_transaction 缺少 reversal_of_transaction_id 冲正溯源字段',
            file=rel, line=_line_of(root, rel, 'reversal_of_transaction_id'),
            object='inventory_transaction', field='reversal_of_transaction_id',
            fix_hint='在 inventory_transaction.yaml 声明 reversal_of_transaction_id（红冲原分录引用）',
            baseline_key='TINV-01|%s|inventory_transaction|reversal-field' % rel))
    elif not _has_unique_index(rec, 'reversal_of_transaction_id'):
        found.append(issue(
            rule, 'inventory_transaction 缺少 reversal_of_transaction_id 唯一索引（一条原分录最多反冲一次）',
            file=rel, line=_line_of(root, rel, 'reversal_of_transaction_id'),
            object='inventory_transaction', field='indexes',
            fix_hint='声明 unique: true 索引 fields: [reversal_of_transaction_id]',
            baseline_key='TINV-01|%s|inventory_transaction|reversal-unique' % rel))
    issue_rec = idx.get('inventory_issue')
    if issue_rec is not None and 'reversal_of_issue_id' not in set(issue_rec.get('fields') or ()):
        irel = _rel(issue_rec)
        found.append(issue(
            rule, 'inventory_issue 缺少 reversal_of_issue_id 冲正溯源字段',
            file=irel, line=_line_of(root, irel, 'reversal_of_issue_id'),
            object='inventory_issue', field='reversal_of_issue_id',
            fix_hint='在 inventory_issue.yaml 声明 reversal_of_issue_id，供冲正单回溯原单',
            baseline_key='TINV-01|%s|inventory_issue|reversal-field' % irel))
    return found


def _check_tql01(root: Path) -> List[Dict[str, Any]]:
    root = Path(root)
    idx = SchemaIndex(root)
    rec = idx.get('inspection')
    rule = _rule('TQL-01')
    if rec is None:
        return [issue(
            rule, '缺少 inspection schema，无法校验质量检验状态目录一致性',
            file='meta/schemas', object='inspection', field='states',
            fix_hint='补充 inspection schema 或确认对象命名变更',
            baseline_key='TQL-01|meta/schemas|-|missing-schema')]
    rel = _rel(rec)
    raw = rec.get('raw') or {}
    state_codes = {str(s.get('code')) for s in (raw.get('states') or [])
                   if isinstance(s, dict) and s.get('code') is not None}
    status_field = None
    for item in raw.get('fields') or []:
        if isinstance(item, dict) and str(item.get('id')) == 'status':
            status_field = item
            break
    enum_codes = {str(e.get('value')) for e in ((status_field or {}).get('enum_values') or [])
                  if isinstance(e, dict) and e.get('value') is not None}
    if state_codes != enum_codes:
        only_states = sorted(state_codes - enum_codes)
        only_enum = sorted(enum_codes - state_codes)
        return [issue(
            rule, 'inspection states 与 status.enum_values 不一致（仅 states: %s；仅 enum: %s）' % (
                ','.join(only_states) or '无', ','.join(only_enum) or '无'),
            file=rel, line=_line_of(root, rel, 'states:'), object='inspection',
            field='status',
            fix_hint='对齐 inspection.yaml 的 states 与 status.enum_values 取值集合',
            baseline_key='TQL-01|%s|inspection|states-enum' % rel)]
    return []


def _check_tfin01(root: Path) -> List[Dict[str, Any]]:
    root = Path(root)
    idx = SchemaIndex(root)
    rule = _rule('TFIN-01')
    found: List[Dict[str, Any]] = []
    for obj in ('vendor_invoice', 'customer_invoice'):
        rec = idx.get(obj)
        if rec is None:
            found.append(issue(
                rule, '缺少 %s schema，无法校验发票冲销对称性契约' % obj,
                file='meta/schemas', object=obj, field='reversal_of_invoice_id',
                fix_hint='补充 %s schema 或确认对象命名变更' % obj,
                baseline_key='TFIN-01|meta/schemas|%s|missing-schema' % obj))
            continue
        rel = _rel(rec)
        if 'reversal_of_invoice_id' not in set(rec.get('fields') or ()):
            found.append(issue(
                rule, '%s 缺少 reversal_of_invoice_id 冲销引用字段' % obj,
                file=rel, line=_line_of(root, rel, 'reversal_of_invoice_id'),
                object=obj, field='reversal_of_invoice_id',
                fix_hint='声明 reversal_of_invoice_id，红冲发票必须指向原发票',
                baseline_key='TFIN-01|%s|%s|reversal-field' % (rel, obj)))
        elif not _has_unique_index(rec, 'reversal_of_invoice_id'):
            found.append(issue(
                rule, '%s 缺少 reversal_of_invoice_id 唯一索引（一张原单最多红冲一次）' % obj,
                file=rel, line=_line_of(root, rel, 'reversal_of_invoice_id'),
                object=obj, field='indexes',
                fix_hint='声明 unique: true 索引 fields: [reversal_of_invoice_id]（可 partial）',
                baseline_key='TFIN-01|%s|%s|reversal-unique' % (rel, obj)))
    return found


def register_rules() -> None:
    if _RULES_CACHE:
        return
    specs = [
        Rule(rule_id='TINV-01', domain='inventory', name='库存冲正唯一性与溯源字段',
             severity='WARN', spec_ref=_SPEC, owner='inventory-governance',
             check=_check_tinv01),
        Rule(rule_id='TQL-01', domain='quality', name='检验状态目录与字段枚举一致',
             severity='WARN', spec_ref=_SPEC, owner='quality-governance',
             check=_check_tql01),
        Rule(rule_id='TFIN-01', domain='finance', name='发票冲销对称性（唯一红冲）',
             severity='WARN', spec_ref=_SPEC, owner='finance-governance',
             check=_check_tfin01),
    ]
    for rule in specs:
        _RULES_CACHE.append(rule)
        register(rule)


register_rules()
