# -*- coding: utf-8 -*-
"""交易治理配置与基线规格（TBG spec §4.3/§4.4）。"""
from __future__ import annotations

import datetime as dt
import fnmatch
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from meta.governance import runtime
from meta.governance.baseline import BaselineSpec, PLACEHOLDER_TEXT

SPEC_REF = 'docs/specs/spec-transaction-governance-2026-12-21.md'
CONFIG_REL = 'meta/config/transaction_governance.yaml'
BASELINE_REL = 'meta/config/transaction_baselines.yaml'
RULE_IDS = ('TBG-01', 'TBG-02', 'TBG-03', 'TBG-04', 'TBG-05', 'TBG-07')
BASELINE_RULES = ('TBG-01', 'TBG-02', 'TBG-03', 'TBG-05')
DECL_KEYS = ('status_only_exemptions', 'audit_exemptions', 'immutable_ledgers', 'internal_only')
AUDIT_CLASSES = ('immutable_ledger', 'technical', 'derived')

TBG_BASELINE_SPEC = BaselineSpec(
    path=BASELINE_REL,
    segments=BASELINE_RULES,
    owner='platform-governance',
    spec_ref=SPEC_REF,
    require_approval=True,
    container='baselines',
)


class ConfigError(RuntimeError):
    """交易治理配置缺失/结构非法（CLI 固定 exit 2）。"""


_TOP_KEYS = {'version', 'scope', 'declarations', 'core_flows', 'domain_lint'}
_SCOPE_KEYS = {'categories', 'state_machine_categories', 'status_field_patterns'}


def load_config(root: Path) -> Dict[str, Any]:
    path = Path(root) / CONFIG_REL
    if not path.exists():
        raise ConfigError('缺少交易治理配置: %s' % CONFIG_REL)
    try:
        data = runtime.load_yaml_file(path)
    except Exception as exc:  # noqa: BLE001
        raise ConfigError('交易治理配置解析失败（%s）: %s' % (CONFIG_REL, exc)) from exc
    if not isinstance(data, dict):
        raise ConfigError('%s 根节点必须是 mapping' % CONFIG_REL)
    unknown_top = sorted(set(data) - _TOP_KEYS)
    if unknown_top:
        raise ConfigError('交易治理配置含未知顶层键: %s' % ','.join(unknown_top))
    scope = data.get('scope')
    if not isinstance(scope, dict):
        raise ConfigError('%s 缺少 scope mapping' % CONFIG_REL)
    unknown_scope = sorted(set(scope) - _SCOPE_KEYS)
    if unknown_scope:
        raise ConfigError('scope 含未知键: %s' % ','.join(unknown_scope))
    categories = scope.get('categories')
    if not isinstance(categories, list) or not categories:
        raise ConfigError('scope.categories 必须是非空 list')
    state_cats = scope.get('state_machine_categories')
    if not isinstance(state_cats, list):
        raise ConfigError('scope.state_machine_categories 必须是 list')
    patterns = scope.get('status_field_patterns')
    if not isinstance(patterns, list) or not patterns:
        raise ConfigError('scope.status_field_patterns 必须是非空 list')
    declarations = data.get('declarations')
    if not isinstance(declarations, dict):
        raise ConfigError('declarations 必须是 mapping')
    unknown_decl = sorted(set(declarations) - set(DECL_KEYS))
    if unknown_decl:
        raise ConfigError('declarations 含未知键: %s' % ','.join(unknown_decl))
    norm_decl: Dict[str, List[Any]] = {}
    for key in DECL_KEYS:
        value = declarations.get(key, [])
        if value is None:
            value = []
        if not isinstance(value, list):
            raise ConfigError('declarations.%s 必须是 list' % key)
        norm_decl[key] = value
    flows = data.get('core_flows', [])
    if not isinstance(flows, list):
        raise ConfigError('core_flows 必须是 list')
    norm_flows: List[Dict[str, Any]] = []
    for index_no, flow in enumerate(flows):
        if not isinstance(flow, dict):
            raise ConfigError('core_flows[%d] 必须是 mapping' % index_no)
        fid = str(flow.get('id') or '').strip()
        objs = flow.get('objects')
        if not fid:
            raise ConfigError('core_flows[%d] 缺 id' % index_no)
        if not isinstance(objs, list) or not objs:
            raise ConfigError('core_flows[%d].objects 必须是非空 list' % index_no)
        norm_flows.append(flow)
    domain_lint = data.get('domain_lint', {})
    if domain_lint is None:
        domain_lint = {}
    if not isinstance(domain_lint, dict):
        raise ConfigError('domain_lint 必须是 mapping')
    enabled = domain_lint.get('enabled', [])
    if enabled is None:
        enabled = []
    if not isinstance(enabled, list):
        raise ConfigError('domain_lint.enabled 必须是 list')
    domain_lint = dict(domain_lint)
    domain_lint['enabled'] = [str(x) for x in enabled]
    return {
        'version': data.get('version', 1),
        'categories': [str(x) for x in categories],
        'state_machine_categories': [str(x) for x in state_cats],
        'status_field_patterns': [str(x) for x in patterns],
        'declarations': norm_decl,
        'core_flows': norm_flows,
        'domain_lint': domain_lint,
    }


def in_scope(record: Dict[str, Any], cfg: Dict[str, Any]) -> bool:
    return record.get('category') in set(cfg['categories'])


def status_fields(record: Dict[str, Any], cfg: Dict[str, Any]) -> List[str]:
    patterns = cfg['status_field_patterns']
    return sorted(
        fid for fid in (record.get('fields') or ())
        if any(fnmatch.fnmatch(str(fid), pat) for pat in patterns))


def baseline_key(rule_id: str, record: Dict[str, Any], field: str) -> str:
    return '%s|meta/schemas/%s|%s|%s' % (
        rule_id, record.get('filename'), record.get('object_id'), field)


def parse_date(raw: Any) -> Optional[dt.date]:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        return dt.date.fromisoformat(raw)
    except ValueError:
        return None


def is_placeholder(raw: Any) -> bool:
    return str(raw or '').strip().lower() in PLACEHOLDER_TEXT


def _decl_rule(key: str) -> str:
    return {
        'status_only_exemptions': 'TBG-01',
        'audit_exemptions': 'TBG-02',
        'immutable_ledgers': 'TBG-03',
        'internal_only': 'TBG-05',
    }.get(key, '')


def validate_declarations(
        cfg: Dict[str, Any],
        index: Any,
        today: dt.date,
) -> Tuple[Dict[str, set], List[Dict[str, Any]]]:
    """校验 declarations 并返回有效豁免集合（rule -> object set）+ TBG-07 issues。"""
    issues: List[Dict[str, Any]] = []
    scope_ids = {r['object_id'] for r in index.all() if in_scope(r, cfg)}
    valid: Dict[str, set] = {rule: set() for rule in BASELINE_RULES}
    for key in DECL_KEYS:
        rule = _decl_rule(key)
        seen = set()
        for index_no, entry in enumerate(cfg['declarations'].get(key) or []):
            loc = '%s[%d]' % (key, index_no)

            def add(message: str, obj: str = '') -> None:
                issues.append(runtime.make_issue(
                    'TBG-07', '%s：%s' % (loc, message), check_id='TBG-07',
                    file=CONFIG_REL, object=obj,
                    fix_hint='在 %s 补齐 object/owner/reason/expires_on/approved_by/decision_ref 等字段并修正引用' % CONFIG_REL,
                    owner='platform-governance', spec_ref=SPEC_REF,
                    baseline_key='TBG-07|%s|%s|meta' % (CONFIG_REL, loc)))

            if not isinstance(entry, dict):
                add('声明条目必须是 mapping（含 object/owner/reason/...）')
                continue
            obj = str(entry.get('object') or '').strip()
            problems = []
            if not obj:
                problems.append('缺 object')
            elif obj not in scope_ids:
                problems.append('object 不在交易治理范围: %s' % obj)
            if not str(entry.get('owner') or '').strip():
                problems.append('缺 owner')
            if not str(entry.get('reason') or '').strip():
                problems.append('缺 reason')
            expires = parse_date(entry.get('expires_on'))
            if expires is None:
                problems.append('expires_on 缺失或非 ISO 日期')
            elif expires < today:
                problems.append('已过期（expires_on=%s）' % expires.isoformat())
            if is_placeholder(entry.get('approved_by')):
                problems.append('缺 approved_by 或为占位值')
            if is_placeholder(entry.get('decision_ref')):
                problems.append('缺 decision_ref 或为占位值')
            if key == 'audit_exemptions' and entry.get('class') not in AUDIT_CLASSES:
                problems.append('audit class 必须属于 %s' % '/'.join(AUDIT_CLASSES))
            if obj and obj in seen:
                problems.append('重复 object: %s' % obj)
            if key == 'internal_only' and obj:
                rec = index.get(obj)
                if rec and (rec.get('raw') or {}).get('ui_view_config'):
                    problems.append('internal_only 与 ui_view_config 冲突（已有 UI 配置）')
            if problems:
                add('；'.join(problems), obj=obj)
                continue
            seen.add(obj)
            valid[rule].add(obj)
    return valid, issues
