# -*- coding: utf-8 -*-
"""架构基线元数据契约（spec-platform-l1-governance-2026-12-03 FR-010）。

所有冻结基线 MUST 记录 owner / expires_at / reason：
  - 缺失字段或日期格式非法 → 测试失败；
  - 到期只告警（BASELINE_EXPIRED 清单），不阻断其他断言。
"""
import datetime as dt
import json
from pathlib import Path

BASELINE_PATH = Path(__file__).resolve().parents[1] / 'layering_baseline.json'

REQUIRED_FIELDS = ('owner', 'expires_at', 'reason')

#: 全部豁免块：其策略本身必须登记 owner / expires_at / reason（T15 ⑤）。
EXCEPTION_RULE_IDS = (
    'layer_exceptions',
    'cross_layer_exceptions',
    'schema_domain_exceptions',
    'domain_layer_alignment_exceptions',
)


def load_baseline(path=None):
    target = Path(path) if path else BASELINE_PATH
    return json.loads(target.read_text(encoding='utf-8'))


def validate_meta(baseline, rule_ids):
    """返回缺失/非法元数据的描述列表；空列表表示契约满足。"""
    errors = []
    meta = baseline.get('baseline_meta', {})
    for rule_id in rule_ids:
        item = meta.get(rule_id) or {}
        for field in REQUIRED_FIELDS:
            if not item.get(field):
                errors.append('{0}: 缺少 {1}'.format(rule_id, field))
        expires = item.get('expires_at')
        if expires:
            try:
                dt.date.fromisoformat(expires)
            except ValueError:
                errors.append('{0}: expires_at 非 YYYY-MM-DD（{1}）'.format(
                    rule_id, expires))
    return errors


def expired_rules(baseline, rule_ids, today=None):
    """返回已到期规则（只告警，不失败）。"""
    today = today or dt.date.today()
    meta = baseline.get('baseline_meta', {})
    expired = []
    for rule_id in rule_ids:
        expires = (meta.get(rule_id) or {}).get('expires_at')
        if not expires:
            continue
        try:
            deadline = dt.date.fromisoformat(expires)
        except ValueError:
            continue
        if today > deadline:
            expired.append('{0}（到期 {1}）'.format(rule_id, expires))
    return expired


# ---------------------------------------------------------------------------
# T15 SSOT 元一致性（纯函数，便于用临时 dict 做负向断言）
# ---------------------------------------------------------------------------
def order_definition_mismatches(section):
    """① order 与 definitions 键集必须一致且 order 无重复。"""
    order = list(section.get('order', []))
    definitions = set(section.get('definitions', {}))
    errors = []
    duplicates = sorted({code for code in order if order.count(code) > 1})
    if duplicates:
        errors.append('order 含重复项：{0}'.format(duplicates))
    missing = definitions - set(order)
    extra = set(order) - definitions
    if missing or extra:
        errors.append('order != definitions（缺 {0} / 多 {1}）'.format(
            sorted(missing), sorted(extra)))
    return errors


def allowed_layers_keyset_errors(allowed, domain_definitions):
    """② allowed_layers 键集必须等于 domains.definitions 键集。"""
    allowed_keys = set(allowed)
    defined = set(domain_definitions)
    if allowed_keys == defined:
        return []
    return ['allowed_layers != domains.definitions（缺 {0} / 多 {1}）'.format(
        sorted(defined - allowed_keys), sorted(allowed_keys - defined))]


def allowed_layers_landable_errors(allowed, layers):
    """③ 每个层代码合法，且同一域的多层组合在 layers.may_import 中可落地。"""
    definitions = layers.get('definitions', {})
    errors = []
    for domain, codes in sorted(allowed.items()):
        valid = []
        for code in codes:
            if code not in definitions:
                errors.append('{0}: 非法 layer code {1}'.format(domain, code))
            else:
                valid.append(code)
        for index, upper in enumerate(valid):
            for lower in valid[index + 1:]:
                imports = definitions[upper].get('may_import', [])
                reverse = definitions[lower].get('may_import', [])
                if lower not in imports and upper not in reverse:
                    errors.append(
                        '{0}: {1}/{2} 同域但 layers.may_import 不可达'
                        .format(domain, upper, lower))
    return errors


def empty_patterns_errors(domain_definitions):
    """④ module_patterns 为空的域必须给出 placeholder_reason。"""
    errors = []
    for code, config in sorted(domain_definitions.items()):
        if config.get('module_patterns') == [] and not config.get(
                'placeholder_reason'):
            errors.append(
                '{0}: module_patterns 为空但缺少 placeholder_reason'.format(code))
    return errors


def validate_exception_entries(baseline):
    """⑤ 豁免条目级元数据：schema_domain_exceptions 每条必须带契约字段。"""
    errors = []
    entries = (baseline.get('domains') or {}).get(
        'schema_domain_exceptions') or []
    for index, entry in enumerate(entries):
        label = 'schema_domain_exceptions[{0}]'.format(index)
        schema = entry.get('schema') if isinstance(entry, dict) else None
        if not schema:
            errors.append(label + ': 缺少 schema')
            continue
        label = '{0}({1})'.format(label, schema)
        for field in REQUIRED_FIELDS:
            if not entry.get(field):
                errors.append('{0}: 缺少 {1}'.format(label, field))
        expires = entry.get('expires_at')
        if expires:
            try:
                dt.date.fromisoformat(expires)
            except ValueError:
                errors.append('{0}: expires_at 非 YYYY-MM-DD（{1}）'.format(
                    label, expires))
    return errors
