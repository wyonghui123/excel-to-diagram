# -*- coding: utf-8 -*-
"""[DTBO 2026-12-24] 领域事务/业务流程级 BO 层单一事实门禁。

规则编号 DTBO-01..12 + DTBO-14 + DTBO-17（spec-domain-transaction-bo-ssot-2026-12-24）。
M0 批次启用：DTBO-01（状态机双轨零分叉）/ DTBO-02（guard 单源）/
DTBO-12（校验内核委派）。其余规则在后续批次实现；未实现规则显式标记
not_run/skipped（不得假绿：--check 显式选中未实现规则 → not_run 失败；
--strict 下 skipped 阻断）。

用法：
  python -m meta.tools.domain_tx_bo_gate [--root .] [--changed-only]
      [--base HEAD] [--check DTBO-01,DTBO-02,DTBO-17] [--strict]
      [--json [out.json|-]] [--emit-baseline]
退出码：0 通过；1 存在 ERROR/未实现规则；2 配置或运行异常。
"""
from __future__ import annotations

import argparse
import ast
import datetime as _dt
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from meta.core import state_machine_contract as contract
from meta.governance import runtime
from meta.governance.baseline import (
    BaselineSpec,
    apply_baseline,
    baseline_growth_issues,
    baseline_meta_issues,
    load_baselines,
    stale_baseline_issues,
)
from meta.governance.schema_index import SchemaIndex

SPEC_REF = 'docs/specs/spec-domain-transaction-bo-ssot-2026-12-24.md'
CONFIG_REL = 'meta/config/domain_tx_bo_governance.yaml'
BASELINE_REL = 'meta/config/domain_tx_bo_baselines.yaml'

RULES: Tuple[str, ...] = tuple(
    'DTBO-%02d' % index for index in range(1, 15)) + ('DTBO-17',)
IMPLEMENTED = frozenset({
    'DTBO-01', 'DTBO-02', 'DTBO-03', 'DTBO-04', 'DTBO-05', 'DTBO-06',
    'DTBO-07', 'DTBO-08', 'DTBO-09', 'DTBO-10', 'DTBO-11', 'DTBO-12',
    'DTBO-13', 'DTBO-14', 'DTBO-17',
})
DEFERRED_BATCH: Dict[str, str] = {}
FIELD_MECHANISMS: Tuple[str, ...] = (
    'state_field_policies', 'field_policies', 'field_freezes')
_WRITE_GUARD_REL = 'meta/core/field_write_guard.py'
_WRITE_GUARD_RAW_KEYS = frozenset(FIELD_MECHANISMS)
_RESTRICTING_EFFECTS = frozenset({'readonly', 'forbidden', 'frozen', 'locked'})
KERNEL_API = frozenset({
    'validate', 'derive_rule_edges', 'build_graph', 'rule_edge_gaps',
    'compare_rule_edges', 'action_ref_issues', 'state_transition_rules',
    'normalize_transitions',
})
DELEGATING_FILES: Tuple[str, ...] = (
    'meta/core/yaml_loader.py',
    'meta/core/declaration_schema.py',
    'meta/core/transition_engine.py',
    'meta/tools/platform_check.py',
    'meta/tools/transaction_meta_gate.py',
    'meta/core/rule_ids.py',
)
APPROVAL_FIELDS = ('owner', 'reason', 'expires_on', 'approved_by', 'decision_ref')
PLACEHOLDERS = ('', 'tbd', 'todo', 'pending', 'pending-human-review', '待定', '待确认')
_ALLOWED_CONFIG_KEYS = frozenset({
    'version', 'spec', 'state_machine', 'reversal', 'doc_flow', 'approval',
    'pipeline', 'guards', 'field_policies', 'confirmation', 'default_rules',
})
_CONFIG_FATAL_RULE_IDS = frozenset({
    'DTBO-CONFIG', 'BASELINE-MISSING', 'BASELINE-INVALID', 'BASELINE-META',
})

#: [DTBO-13] 平台动作仍保留的 Python 注册块白名单段（只减不增，复用基线增长校验）
PLATFORM_BLOCK_SEGMENT = 'platform_action_python_blocks'
PLATFORM_ACTIONS_REL = 'meta/config/platform_actions.yaml'
PLATFORM_PY_REL = 'meta/services/bo_action_registrations.py'

_BASELINE_SPEC = BaselineSpec(
    path=BASELINE_REL, segments=RULES + (PLATFORM_BLOCK_SEGMENT,),
    owner='platform-governance', spec_ref=SPEC_REF, require_approval=True)


def _schema_rel(rec: Dict[str, Any]) -> str:
    return 'meta/schemas/%s' % rec.get('filename')


def _baseline_key(rule_id: str, rel: str, obj: str, field: str) -> str:
    return '%s|%s|%s|%s' % (rule_id, rel, obj, field)


def _parse_date(raw: Any) -> Optional[_dt.date]:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        return _dt.date.fromisoformat(raw)
    except ValueError:
        return None


def _load_config(root: Path, today: _dt.date) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """读取治理声明并校验审批字段；配置缺失/非法由调用方按 exit 2 处理。"""
    path = root / CONFIG_REL
    data = runtime.load_yaml_file(path)
    if not isinstance(data, dict):
        raise ValueError('%s 根节点必须是 mapping' % CONFIG_REL)
    unknown_keys = sorted(str(key) for key in data
                          if str(key) not in _ALLOWED_CONFIG_KEYS)
    if unknown_keys:
        raise ValueError('%s 含未知顶层键: %s' % (CONFIG_REL, ','.join(unknown_keys)))
    if int(data.get('version') or 0) != 1:
        raise ValueError('%s version 必须为 1' % CONFIG_REL)
    state_machine = data.get('state_machine')
    if not isinstance(state_machine, dict):
        raise ValueError('%s 缺少 state_machine 段' % CONFIG_REL)
    issues: List[Dict[str, Any]] = []
    for list_key in (
            'legacy_edge_exemptions', 'legacy_rules_only_exemptions',
            'enum_only_exemptions', 'no_declaration_exemptions',
            'states_missing_exemptions', 'code_const_allowlist',
            'state_constant_exemptions'):
        entries = state_machine.get(list_key)
        if entries is None:
            if list_key in ('legacy_edge_exemptions', 'legacy_rules_only_exemptions'):
                raise ValueError('%s state_machine.%s 必须是列表' % (CONFIG_REL, list_key))
            entries = []
        if not isinstance(entries, list):
            raise ValueError('%s state_machine.%s 必须是列表' % (CONFIG_REL, list_key))
        for index, entry in enumerate(entries):
            paths = 'state_machine.%s[%d]' % (list_key, index)
            if not isinstance(entry, dict):
                issues.append(runtime.make_issue(
                    'DTBO-CONFIG', '%s 条目必须是映射' % paths, file=CONFIG_REL,
                    field=paths, fix_hint='改为含 %s 的映射' % '/'.join(APPROVAL_FIELDS),
                    owner='platform-governance', spec_ref=SPEC_REF,
                    config_fatal=True))
                continue
            problems = []
            for key in APPROVAL_FIELDS:
                value = entry.get(key)
                if key == 'expires_on':
                    if _parse_date(value) is None:
                        problems.append('expires_on 缺失或非 ISO 日期')
                elif not isinstance(value, str) or value.strip().lower() in PLACEHOLDERS:
                    problems.append('%s 缺失或为占位值' % key)
            object_id = entry.get('object') or entry.get('key') or entry.get('file')
            if not object_id:
                problems.append('缺 object/key')
            expires = _parse_date(entry.get('expires_on'))
            # code_const_allowlist 过期由 DTBO-04 报 allowlist_expired（专用 reason）
            if (expires is not None and expires < today
                    and list_key != 'code_const_allowlist'):
                problems.append('已过期（expires_on=%s）' % expires.isoformat())
            if problems:
                fatal = any(not item.startswith('已过期（') for item in problems)
                issues.append(runtime.make_issue(
                    'DTBO-CONFIG', '%s 声明非法：%s' % (paths, '；'.join(problems)),
                    file=CONFIG_REL, field=paths, object=str(object_id or ''),
                    fix_hint='补齐 owner/reason/expires_on/approved_by/decision_ref 或移除过期声明',
                    owner='platform-governance', spec_ref=SPEC_REF,
                    config_fatal=fatal))
    for section, list_key in (
            ('reversal', 'orchestrator_only'),
            ('doc_flow', 'literal_rule_id_exemptions'),
            ('approval', 'decision_exemptions'),
            ('pipeline', 'pending_services'),
            ('pipeline', 'migrated_services'),
            ('confirmation', 'legacy_services'),
            ('guards', 'modules_baseline'),
            ('field_policies', 'legacy_mapping_objects'),
            ('field_policies', 'overrides')):
        block = data.get(section)
        if block is None:
            continue
        if not isinstance(block, dict):
            raise ValueError('%s %s 必须是 mapping' % (CONFIG_REL, section))
        entries = block.get(list_key)
        if entries is None:
            continue
        if not isinstance(entries, list):
            raise ValueError('%s %s.%s 必须是列表' % (CONFIG_REL, section, list_key))
        for index, entry in enumerate(entries):
            paths = '%s.%s[%d]' % (section, list_key, index)
            if not isinstance(entry, dict):
                issues.append(runtime.make_issue(
                    'DTBO-CONFIG', '%s 条目必须是映射' % paths, file=CONFIG_REL,
                    field=paths, fix_hint='改为含 %s 的映射' % '/'.join(APPROVAL_FIELDS),
                    owner='platform-governance', spec_ref=SPEC_REF,
                    config_fatal=True))
                continue
            problems = []
            for key in APPROVAL_FIELDS:
                value = entry.get(key)
                if key == 'expires_on':
                    if _parse_date(value) is None:
                        problems.append('expires_on 缺失或非 ISO 日期')
                elif not isinstance(value, str) or value.strip().lower() in PLACEHOLDERS:
                    problems.append('%s 缺失或为占位值' % key)
            object_id = entry.get('object') or entry.get('key') or entry.get('file')
            if not object_id:
                problems.append('缺 object/key')
            if section == 'field_policies' and list_key == 'overrides':
                allow = entry.get('allow')
                if (not isinstance(allow, list) or not allow
                        or any(str(item) not in FIELD_MECHANISMS for item in allow)):
                    problems.append('allow 必须是 %s 的非空子集' % '/'.join(FIELD_MECHANISMS))
                if not entry.get('field'):
                    problems.append('缺 field（字段 id 或 *）')
                if not entry.get('state'):
                    problems.append('缺 state（状态码或 *）')
            expires = _parse_date(entry.get('expires_on'))
            # pipeline/confirmation 过期由 DTBO-08（pending_expired）/DTBO-11 报专用 reason
            if (expires is not None and expires < today
                    and section not in ('pipeline', 'confirmation')):
                problems.append('已过期（expires_on=%s）' % expires.isoformat())
            if problems:
                fatal = any(not item.startswith('已过期（') for item in problems)
                issues.append(runtime.make_issue(
                    'DTBO-CONFIG', '%s 声明非法：%s' % (paths, '；'.join(problems)),
                    file=CONFIG_REL, field=paths, object=str(object_id or ''),
                    fix_hint='补齐 owner/reason/expires_on/approved_by/decision_ref 或移除过期声明',
                    owner='platform-governance', spec_ref=SPEC_REF,
                    config_fatal=fatal))
    return data, issues


def _exempted_objects(cfg: Dict[str, Any], list_key: str,
                      section: str = 'state_machine') -> Dict[str, Any]:
    result: Dict[str, Any] = {}
    for entry in (cfg.get(section) or {}).get(list_key) or []:
        if not isinstance(entry, dict):
            continue
        key = str(entry.get('object') or entry.get('key') or entry.get('file') or '')
        if key:
            result[key] = entry
    return result


def _stale_exemption_issues(rule_id: str, cfg: Dict[str, Any], list_key: str,
                            matched: set, *, strict: bool,
                            section: str = 'state_machine') -> List[Dict[str, Any]]:
    issues: List[Dict[str, Any]] = []
    for key, entry in _exempted_objects(cfg, list_key, section=section).items():
        if key in matched:
            continue
        issues.append(runtime.make_issue(
            rule_id, '%s 条目无命中（stale）：%s' % (list_key, key),
            severity='ERROR' if strict else 'WARN',
            status='fail' if strict else 'warn',
            reason='exemption_stale', check_id=rule_id, file=CONFIG_REL,
            object=key, field='%s.%s' % (section, list_key),
            fix_hint='删除失效豁免/白名单条目（只减不增）',
            owner='platform-governance', spec_ref=SPEC_REF,
            baseline_key=_baseline_key(
                rule_id, CONFIG_REL, key, 'stale-' + section + '-' + list_key)))
    return issues


def _check_dtbo01(root: Path, index: SchemaIndex, cfg: Dict[str, Any],
                  today: _dt.date, strict: bool) -> List[Dict[str, Any]]:
    """DTBO-01：全对象 rules[state_transition] 边派生自 transitions（双轨零分叉）。"""
    del today, strict
    issues: List[Dict[str, Any]] = []
    edge_exemptions = _exempted_objects(cfg, 'legacy_edge_exemptions')
    legacy_exemptions = _exempted_objects(cfg, 'legacy_rules_only_exemptions')
    matched_edges: set = set()
    matched_legacy: set = set()
    for rec in index.all():
        object_id = rec['object_id']
        raw = rec.get('raw') or {}
        if not raw.get('transitions') and not contract.state_transition_rules(raw):
            continue
        rel = _schema_rel(rec)
        comparison = contract.compare_rule_edges(object_id, raw)
        for edge in comparison['missing']:
            field = 'transitions.%s:%s' % (edge['action'], edge['to_state'])
            if object_id in edge_exemptions:
                matched_edges.add(object_id)
                continue
            issues.append(runtime.make_issue(
                'DTBO-01',
                '%s transitions 边 %s %s → %s 未被 rules[state_transition] 覆盖（双轨分叉）' % (
                    object_id, edge['action'], '/'.join(edge['from_states']), edge['to_state']),
                check_id='DTBO-01', file=rel, object=object_id, field=field,
                fix_hint='执行 python -m meta.tools.sync_transition_rules --write 派生缺失规则',
                owner='platform-governance', spec_ref=SPEC_REF,
                baseline_key=_baseline_key('DTBO-01', rel, object_id, 'missing:' + field)))
        for rule in comparison['extra']:
            field = 'rules.%s' % (rule.get('id') or '?')
            if object_id in edge_exemptions:
                matched_edges.add(object_id)
                continue
            issues.append(runtime.make_issue(
                'DTBO-01',
                '%s 规则 %s 的边无法由 transitions 派生（rules-first 残留）' % (
                    object_id, rule.get('id') or '?'),
                check_id='DTBO-01', file=rel, object=object_id, field=field,
                fix_hint='删除该规则或补齐 transitions 动作级声明后重新派生',
                owner='platform-governance', spec_ref=SPEC_REF,
                baseline_key=_baseline_key('DTBO-01', rel, object_id, 'extra:' + field)))
        for change in comparison['edge_changed']:
            field = 'rules.%s:%s' % (change['action'], change['to_state'])
            if object_id in edge_exemptions:
                matched_edges.add(object_id)
                continue
            issues.append(runtime.make_issue(
                'DTBO-01',
                '%s 规则边 from_states 与 transitions 不一致：%s → %s（期望 %s / 实际 %s）' % (
                    object_id, change['action'], change['to_state'],
                    change['expected'], change['actual']),
                check_id='DTBO-01', file=rel, object=object_id, field=field,
                fix_hint='执行 sync_transition_rules --write 并人工确认 from_states',
                owner='platform-governance', spec_ref=SPEC_REF,
                baseline_key=_baseline_key('DTBO-01', rel, object_id, 'changed:' + field)))
        if comparison['legacy_rules_only']:
            if object_id in legacy_exemptions:
                matched_legacy.add(object_id)
                continue
            issues.append(runtime.make_issue(
                'DTBO-01',
                '%s 仅声明 legacy rules[state_transition] 而无顶层 transitions' % object_id,
                check_id='DTBO-01', file=rel, object=object_id, field='transitions',
                fix_hint='补齐顶层 transitions 动作级声明，或在治理声明登记带审批字段的豁免',
                owner='platform-governance', spec_ref=SPEC_REF,
                baseline_key=_baseline_key('DTBO-01', rel, object_id, 'legacy-rules-only')))
    for object_id, entry in edge_exemptions.items():
        if object_id not in matched_edges:
            issues.append(runtime.make_issue(
                'DTBO-01', 'legacy_edge_exemptions 条目无命中（stale）：%s' % object_id,
                severity='WARN', check_id='DTBO-01', file=CONFIG_REL, object=object_id,
                field='state_machine.legacy_edge_exemptions',
                fix_hint='删除失效豁免（M0 应为空）', owner='platform-governance',
                spec_ref=SPEC_REF, status='warn',
                baseline_key=_baseline_key('DTBO-01', CONFIG_REL, object_id, 'stale-edge')))
    for object_id in legacy_exemptions:
        if object_id not in matched_legacy:
            issues.append(runtime.make_issue(
                'DTBO-01', 'legacy_rules_only_exemptions 条目无命中（stale）：%s' % object_id,
                severity='WARN', check_id='DTBO-01', file=CONFIG_REL, object=object_id,
                field='state_machine.legacy_rules_only_exemptions',
                fix_hint='删除失效豁免', owner='platform-governance', spec_ref=SPEC_REF,
                status='warn',
                baseline_key=_baseline_key('DTBO-01', CONFIG_REL, object_id, 'stale-legacy')))
    return issues


def _check_dtbo02(root: Path, index: SchemaIndex, cfg: Dict[str, Any],
                  today: _dt.date, strict: bool) -> List[Dict[str, Any]]:
    """DTBO-02：state_machine_guard 不得保留 rules-first 分支，必须只消费统一状态图。"""
    del index, cfg, today, strict
    rel = 'meta/core/state_machine_guard.py'
    path = root / rel
    issues: List[Dict[str, Any]] = []
    if not path.exists():
        return [runtime.make_issue(
            'DTBO-02', '缺少状态迁移守卫文件 %s' % rel, check_id='DTBO-02', file=rel,
            fix_hint='恢复 meta/core/state_machine_guard.py', owner='platform-governance',
            spec_ref=SPEC_REF, baseline_key=_baseline_key('DTBO-02', rel, '-', 'missing-file'))]
    try:
        tree = ast.parse(path.read_text(encoding='utf-8'))
    except SyntaxError as exc:
        return [runtime.make_issue(
            'DTBO-02', 'state_machine_guard.py 语法错误: %s' % exc, check_id='DTBO-02',
            file=rel, fix_hint='修正语法错误', owner='platform-governance', spec_ref=SPEC_REF,
            baseline_key=_baseline_key('DTBO-02', rel, '-', 'syntax'))]

    functions = {node.name: node for node in ast.walk(tree)
                 if isinstance(node, ast.FunctionDef)}
    if '_state_rules' in functions:
        issues.append(runtime.make_issue(
            'DTBO-02', 'state_machine_guard 仍定义 rules-first 入口 _state_rules',
            check_id='DTBO-02', file=rel, object='state_machine_guard',
            field='_state_rules',
            fix_hint='删除 _state_rules，迁移边只经统一状态图（build_state_graph）获取',
            owner='platform-governance', spec_ref=SPEC_REF,
            baseline_key=_baseline_key('DTBO-02', rel, 'state_machine_guard', '_state_rules')))
    for node in ast.walk(tree):
        if (isinstance(node, ast.Attribute) and node.attr == 'rules'
                and isinstance(node.value, ast.Name)
                and node.value.id in ('meta_object', 'meta', 'obj')):
            issues.append(runtime.make_issue(
                'DTBO-02', 'state_machine_guard 直接读取元对象 .rules 作为迁移边来源（禁止）',
                check_id='DTBO-02', file=rel, object='state_machine_guard',
                field='rules', line=getattr(node, 'lineno', 0),
                fix_hint='改为消费 state_machine_loader/build_state_graph 的统一状态图',
                owner='platform-governance', spec_ref=SPEC_REF,
                baseline_key=_baseline_key('DTBO-02', rel, 'state_machine_guard', 'direct-rules')))
            break
    effective = functions.get('_effective_rules')
    if effective is None or not any(
            isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id == '_graph_rules' for node in ast.walk(effective)):
        issues.append(runtime.make_issue(
            'DTBO-02', '_effective_rules 未委派统一状态图 _graph_rules',
            check_id='DTBO-02', file=rel, object='state_machine_guard',
            field='_effective_rules',
            fix_hint='_effective_rules 只返回 _graph_rules(meta_object, ...) 结果',
            owner='platform-governance', spec_ref=SPEC_REF,
            baseline_key=_baseline_key('DTBO-02', rel, 'state_machine_guard', 'not-delegated')))
    return issues


def _kernel_calls(path: Path) -> Tuple[bool, set]:
    """返回 (AST 解析成功, 调用到的内核 API 名集合)。"""
    tree = ast.parse(path.read_text(encoding='utf-8'))
    local_names: Dict[str, str] = {}
    module_aliases: set = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == 'meta.core.state_machine_contract':
            for alias in node.names:
                local_names[alias.asname or alias.name] = alias.name
        elif isinstance(node, ast.ImportFrom) and node.module == 'meta.core':
            for alias in node.names:
                if alias.name == 'state_machine_contract':
                    module_aliases.add(alias.asname or alias.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == 'meta.core.state_machine_contract':
                    module_aliases.add(alias.asname or alias.name)
    called = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Name) and func.id in local_names:
            api = local_names[func.id]
            if api in KERNEL_API:
                called.add(api)
        elif (isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name)
              and func.value.id in module_aliases and func.attr in KERNEL_API):
            called.add(func.attr)
    return True, called


def _check_dtbo12(root: Path, index: SchemaIndex, cfg: Dict[str, Any],
                  today: _dt.date, strict: bool) -> List[Dict[str, Any]]:
    """DTBO-12：单一校验/派生/构建内核被全部调用方委派，且无重复实现。"""
    del index, cfg, today, strict
    issues: List[Dict[str, Any]] = []
    for rel in DELEGATING_FILES:
        path = root / rel
        if not path.exists():
            issues.append(runtime.make_issue(
                'DTBO-12', '委派调用方文件缺失: %s' % rel, check_id='DTBO-12', file=rel,
                fix_hint='恢复该文件并委派 state_machine_contract', owner='platform-governance',
                spec_ref=SPEC_REF, baseline_key=_baseline_key('DTBO-12', rel, '-', 'missing')))
            continue
        try:
            _, called = _kernel_calls(path)
        except SyntaxError as exc:
            issues.append(runtime.make_issue(
                'DTBO-12', '%s 语法错误: %s' % (rel, exc), check_id='DTBO-12', file=rel,
                fix_hint='修正语法错误', owner='platform-governance', spec_ref=SPEC_REF,
                baseline_key=_baseline_key('DTBO-12', rel, '-', 'syntax')))
            continue
        if not called:
            issues.append(runtime.make_issue(
                'DTBO-12', '%s 未委派 state_machine_contract 内核（存在重复校验实现）' % rel,
                check_id='DTBO-12', file=rel, field='state_machine_contract',
                fix_hint='改为调用 state_machine_contract 的 validate/derive/build 等公开 API',
                owner='platform-governance', spec_ref=SPEC_REF,
                baseline_key=_baseline_key('DTBO-12', rel, '-', 'non-delegated')))

    # 重复实现扫描：内核之外不得再定义状态机派生/校验函数
    forbidden_defs = {'derive_rule_edges', 'validate_state_machine'}
    for base in ('meta/core', 'meta/tools'):
        directory = root / base
        if not directory.exists():
            continue
        for path in sorted(directory.glob('*.py')):
            if path.name == 'state_machine_contract.py':
                continue
            rel = '%s/%s' % (base, path.name)
            try:
                tree = ast.parse(path.read_text(encoding='utf-8'))
            except SyntaxError:
                continue
            for node in ast.walk(tree):
                if not isinstance(node, ast.FunctionDef) or node.name not in forbidden_defs:
                    continue
                issues.append(runtime.make_issue(
                    'DTBO-12', '%s 定义了重复状态机实现 %s（必须委派内核）' % (rel, node.name),
                    check_id='DTBO-12', file=rel, field=node.name,
                    line=getattr(node, 'lineno', 0),
                    fix_hint='删除重复实现，改为调用 meta.core.state_machine_contract',
                    owner='platform-governance', spec_ref=SPEC_REF,
                    baseline_key=_baseline_key(
                        'DTBO-12', rel, '-', 'dup:' + node.name)))
    return issues


def _check_dtbo03(root: Path, index: SchemaIndex, cfg: Dict[str, Any],
                  today: _dt.date, strict: bool) -> List[Dict[str, Any]]:
    """DTBO-03：states 目录完备 / from-to 落 states / 终态标注 / status 枚举一致。"""
    del root, today
    from meta.tools import sync_state_catalog as state_catalog

    issues: List[Dict[str, Any]] = []
    states_exempt = _exempted_objects(cfg, 'states_missing_exemptions')
    enum_exempt = _exempted_objects(cfg, 'enum_only_exemptions')
    nodecl_exempt = _exempted_objects(cfg, 'no_declaration_exemptions')
    hit_states: set = set()
    hit_enum: set = set()
    hit_nodecl: set = set()

    for rec in index.all():
        object_id = rec['object_id']
        raw = rec.get('raw') or {}
        rel = _schema_rel(rec)
        transitions = raw.get('transitions') or []
        states_raw = [item for item in (raw.get('states') or [])
                      if isinstance(item, dict)]
        rules = contract.state_transition_rules(raw)
        field = state_catalog.status_field_id(raw)

        if transitions and not states_raw:
            if object_id in states_exempt:
                hit_states.add(object_id)
            else:
                issues.append(runtime.make_issue(
                    'DTBO-03',
                    '%s 声明了 transitions 但缺少 states 目录' % object_id,
                    check_id='DTBO-03', reason='transitions_without_states',
                    file=rel, object=object_id, field='states',
                    fix_hint='执行 python -m meta.tools.sync_state_catalog --write 补齐 states 目录',
                    owner='platform-governance', spec_ref=SPEC_REF,
                    baseline_key=_baseline_key('DTBO-03', rel, object_id, 'states')))
            continue

        if states_raw:
            declared = [str(item.get('code')) for item in states_raw if item.get('code')]
            for item in contract.validate(object_id, raw, strict=True):
                if item.reason in ('unknown_from_state', 'unknown_to_state'):
                    issues.append(runtime.make_issue(
                        'DTBO-03', item.message, check_id='DTBO-03',
                        reason='from_to_not_in_states', file=rel, object=object_id,
                        field=item.field,
                        fix_hint='在 states 目录补齐该状态，或修正 transitions',
                        owner='platform-governance', spec_ref=SPEC_REF,
                        baseline_key=_baseline_key(
                            'DTBO-03', rel, object_id, 'fromto:' + item.reason)))
                elif item.reason == 'terminal_has_outgoing':
                    issues.append(runtime.make_issue(
                        'DTBO-03', item.message, check_id='DTBO-03',
                        reason='terminal_has_outgoing', file=rel, object=object_id,
                        field=item.field,
                        fix_hint='删除终态出边，或把 states 的 category 调整为 normal',
                        owner='platform-governance', spec_ref=SPEC_REF,
                        baseline_key=_baseline_key(
                            'DTBO-03', rel, object_id, 'terminal-outgoing')))
                elif item.reason == 'missing_terminal_flag':
                    issues.append(runtime.make_issue(
                        'DTBO-03', item.message, severity='WARN', status='warn',
                        check_id='DTBO-03', reason='missing_terminal_flag',
                        file=rel, object=object_id, field=item.field,
                        fix_hint='为无出边状态补充 category: terminal（域 owner 确认语义）',
                        owner='platform-governance', spec_ref=SPEC_REF,
                        baseline_key=_baseline_key(
                            'DTBO-03', rel, object_id, 'terminal-flag:' + item.field)))
                elif (item.severity == 'error' and item.reason in (
                        'invalid_states_shape', 'invalid_transitions_shape',
                        'unknown_state_field', 'duplicate_transition_edge')):
                    issues.append(runtime.make_issue(
                        'DTBO-03', item.message, check_id='DTBO-03',
                        reason=item.reason, file=rel, object=object_id,
                        field=item.field,
                        fix_hint='修正 states/transitions 声明结构',
                        owner='platform-governance', spec_ref=SPEC_REF,
                        baseline_key=_baseline_key(
                            'DTBO-03', rel, object_id, 'shape:' + item.reason)))
            enum_codes = state_catalog.status_enum_codes(raw, field)
            if enum_codes:
                only_states = sorted(set(declared) - set(enum_codes))
                only_enum = sorted(set(enum_codes) - set(declared))
                if only_states or only_enum:
                    issues.append(runtime.make_issue(
                        'DTBO-03',
                        '%s states 目录与 %s 字段枚举不一致：only_states=%s only_enum=%s' % (
                            object_id, field, only_states, only_enum),
                        check_id='DTBO-03', reason='status_enum_mismatch',
                        file=rel, object=object_id, field='states',
                        fix_hint='执行 sync_state_catalog --write 补齐缺失状态，或人工确认多余状态',
                        owner='platform-governance', spec_ref=SPEC_REF,
                        baseline_key=_baseline_key(
                            'DTBO-03', rel, object_id, 'enum-mismatch')))
            if not transitions and not rules:
                category = str(rec.get('category') or '')
                if not category.startswith('business_document'):
                    if object_id in enum_exempt:
                        hit_enum.add(object_id)
                    else:
                        issues.append(runtime.make_issue(
                            'DTBO-03',
                            '%s 仅声明 states 目录（无 transitions），且未登记 enum_only_exemptions'
                            % object_id,
                            check_id='DTBO-03', reason='enum_only_unregistered',
                            file=rel, object=object_id, field='transitions',
                            fix_hint='补 transitions 动作级迁移，或在治理配置登记带审批字段的 enum_only_exemptions',
                            owner='platform-governance', spec_ref=SPEC_REF,
                            baseline_key=_baseline_key(
                                'DTBO-03', rel, object_id, 'enum-only')))
            continue

        # states 与 transitions 均缺失：仅约束声明了 document 且带状态字段的对象
        field_map = rec.get('field_map') or {}
        if (not transitions and not rules and isinstance(raw.get('document'), dict)
                and field in field_map):
            if object_id in nodecl_exempt:
                hit_nodecl.add(object_id)
            else:
                issues.append(runtime.make_issue(
                    'DTBO-03',
                    '%s 声明了 document 且含状态字段 %s，但无 transitions/states 声明且未登记豁免'
                    % (object_id, field),
                    check_id='DTBO-03', reason='no_declaration_unregistered',
                    file=rel, object=object_id, field=field,
                    fix_hint='补 transitions/states，或在治理配置登记带审批字段的 no_declaration_exemptions',
                    owner='platform-governance', spec_ref=SPEC_REF,
                    baseline_key=_baseline_key(
                        'DTBO-03', rel, object_id, 'no-declaration')))

    issues.extend(_stale_exemption_issues(
        'DTBO-03', cfg, 'states_missing_exemptions', hit_states, strict=strict))
    issues.extend(_stale_exemption_issues(
        'DTBO-03', cfg, 'enum_only_exemptions', hit_enum, strict=strict))
    issues.extend(_stale_exemption_issues(
        'DTBO-03', cfg, 'no_declaration_exemptions', hit_nodecl, strict=strict))
    return issues


def _state_literal_strings(node: ast.AST) -> Optional[List[str]]:
    """若节点是字符串字面量集合（tuple/list/set/dict/frozenset(...)）返回其值列表。"""
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        values: List[str] = []
        for element in node.elts:
            if isinstance(element, ast.Constant) and isinstance(element.value, str):
                values.append(element.value)
            else:
                return None
        return values
    if isinstance(node, ast.Dict):
        values = []
        for key in node.keys:
            if key is None or not (
                    isinstance(key, ast.Constant) and isinstance(key.value, str)):
                return None
            values.append(key.value)
        return values
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id in ('frozenset', 'tuple', 'set', 'list')
            and len(node.args) == 1):
        return _state_literal_strings(node.args[0])
    return None


def _schema_state_sets(index: SchemaIndex) -> Dict[frozenset, List[str]]:
    result: Dict[frozenset, List[str]] = {}
    for rec in index.all():
        raw = rec.get('raw') or {}
        codes = frozenset(
            str(item.get('code')) for item in (raw.get('states') or [])
            if isinstance(item, dict) and item.get('code'))
        if len(codes) >= 2:
            result.setdefault(codes, []).append(rec['object_id'])
    return result


def scan_standalone_state_consts(root: Path, index: SchemaIndex) -> List[Dict[str, Any]]:
    """扫描 meta/core,meta/services 模块级状态全集常量（值集 == 某对象 states 全集）。"""
    sets_index = _schema_state_sets(index)
    hits: List[Dict[str, Any]] = []
    root = Path(root)
    for base in ('meta/core', 'meta/services'):
        directory = root / base
        if not directory.exists():
            continue
        for path in sorted(directory.rglob('*.py')):
            rel = path.relative_to(root).as_posix()
            if path.name.startswith('test_') or path.name == 'conftest.py':
                continue
            try:
                tree = ast.parse(path.read_text(encoding='utf-8'))
            except SyntaxError:
                continue
            for node in tree.body:
                if isinstance(node, ast.Assign):
                    targets = [t for t in node.targets if isinstance(t, ast.Name)]
                    value = node.value
                elif (isinstance(node, ast.AnnAssign)
                      and isinstance(node.target, ast.Name) and node.value is not None):
                    targets = [node.target]
                    value = node.value
                else:
                    continue
                literals = _state_literal_strings(value)
                if literals is None:
                    continue
                unique = frozenset(item for item in literals if item)
                if len(unique) < 2 or unique not in sets_index:
                    continue
                for target in targets:
                    name = target.id
                    if not name.isupper():
                        continue
                    if 'STATUS' not in name and 'STATE' not in name:
                        continue
                    if 'HTTP' in name or name.endswith('_MAP') or 'RANK' in name:
                        continue
                    hits.append({
                        'file': rel, 'name': name,
                        'line': int(getattr(node, 'lineno', 0) or 0),
                        'values': sorted(unique),
                        'objects': sets_index.get(unique, [])[:4],
                    })
    return hits


def _check_dtbo04(root: Path, index: SchemaIndex, cfg: Dict[str, Any],
                  today: _dt.date, strict: bool) -> List[Dict[str, Any]]:
    """DTBO-04：禁止自持状态全集常量；state_codes 生成物与 states 同步。"""
    from meta.tools import sync_state_catalog as state_catalog

    issues: List[Dict[str, Any]] = []
    allow = _exempted_objects(cfg, 'code_const_allowlist')
    hits = scan_standalone_state_consts(root, index)
    by_file: Dict[str, List[Dict[str, Any]]] = {}
    for hit in hits:
        by_file.setdefault(hit['file'], []).append(hit)
    matched: set = set()
    for rel, file_hits in sorted(by_file.items()):
        if rel in allow:
            matched.add(rel)
            continue
        names = ','.join(sorted({hit['name'] for hit in file_hits}))
        issues.append(runtime.make_issue(
            'DTBO-04',
            '%s 模块级自持状态全集常量（%s）；必须改为 meta.generated.state_codes / state_machine_loader 读取'
            % (rel, names),
            check_id='DTBO-04', reason='standalone_state_consts', file=rel,
            object=rel, field=names, line=file_hits[0].get('line', 0),
            fix_hint='删除独立状态常量，改为导入 meta.generated.state_codes 的 states_of；存量模块登记 code_const_allowlist（只减不增）',
            owner='platform-governance', spec_ref=SPEC_REF,
            baseline_key=_baseline_key('DTBO-04', rel, rel, 'standalone:' + names)))
    for rel, entry in allow.items():
        expires = _parse_date(entry.get('expires_on'))
        if expires is not None and expires < today:
            issues.append(runtime.make_issue(
                'DTBO-04',
                'code_const_allowlist 条目已过期（expires_on=%s）：%s' % (
                    expires.isoformat(), rel),
                check_id='DTBO-04', reason='allowlist_expired', file=CONFIG_REL,
                object=rel, field='state_machine.code_const_allowlist',
                fix_hint='迁移该模块到生成常量并删除白名单条目（只减不增）',
                owner='platform-governance', spec_ref=SPEC_REF,
                baseline_key=_baseline_key(
                    'DTBO-04', CONFIG_REL, rel, 'allowlist-expired')))
    issues.extend(_stale_exemption_issues(
        'DTBO-04', cfg, 'code_const_allowlist', matched, strict=strict))

    drift, expected = state_catalog.state_codes_drift(root)
    if drift:
        rel = state_catalog.STATE_CODES_REL
        path = Path(root) / rel
        lines = max(1, len(path.read_text(encoding='utf-8').splitlines()) if path.exists() else 0)
        issues.append(runtime.make_issue(
            'DTBO-04',
            '%s 与 states 目录重算结果不一致（缺失或漂移）' % rel,
            check_id='DTBO-04', reason='state_codes_drift', file=rel,
            object='state_codes', field='STATE_CODES', line=lines,
            fix_hint='执行 python -m meta.tools.sync_state_catalog --write-codes',
            owner='platform-governance', spec_ref=SPEC_REF,
            baseline_key=_baseline_key(
                'DTBO-04', rel, 'state_codes', 'drift')))
        del expected
    return issues


def _constant_strings_without_docstrings(tree: ast.AST) -> List[Tuple[int, str]]:
    doc_ids = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef,
                             ast.ClassDef)):
            body = getattr(node, 'body', None) or []
            if (body and isinstance(body[0], ast.Expr)
                    and isinstance(body[0].value, ast.Constant)
                    and isinstance(body[0].value.value, str)):
                doc_ids.add(id(body[0].value))
    result: List[Tuple[int, str]] = []
    for node in ast.walk(tree):
        if (isinstance(node, ast.Constant) and isinstance(node.value, str)
                and id(node) not in doc_ids):
            result.append((int(getattr(node, 'lineno', 0) or 0), node.value))
    return result


def _assigned_literal_names(tree: ast.AST, names: Sequence[str]) -> List[Tuple[int, str, str]]:
    """返回 [(line, target_name, value_type)]：赋值给指定名字的语句。"""
    wanted = set(names)
    hits: List[Tuple[int, str, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            targets = [t for t in node.targets if isinstance(t, ast.Name)]
            value = node.value
        elif (isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)
              and node.value is not None):
            targets = [node.target]
            value = node.value
        else:
            continue
        for target in targets:
            if target.id in wanted:
                hits.append((
                    int(getattr(node, 'lineno', 0) or 0), target.id,
                    type(value).__name__))
    return hits


def _check_dtbo05(root: Path, index: SchemaIndex, cfg: Dict[str, Any],
                  today: _dt.date, strict: bool) -> List[Dict[str, Any]]:
    """DTBO-05：冲销档位单一真源 = schema doc_effect.reversal（+ reversal_profile）。"""
    del today
    from meta.core import reversal_contract
    from meta.tools import sync_state_catalog as state_catalog  # noqa: F401

    issues: List[Dict[str, Any]] = []
    allowed_rule_ids: Optional[Sequence[str]] = None
    try:
        from meta.generated.doc_flow_rules import RULE_IDS
        allowed_rule_ids = RULE_IDS
    except Exception:  # noqa: BLE001 - 缺生成物由 DTBO-06 报 docflow_rules_drift
        allowed_rule_ids = None

    # 1) reversal_profiles.py 不得再有 REVERSAL_PROFILES 字典字面量
    profiles_file = root / 'meta' / 'core' / 'reversal_profiles.py'
    if profiles_file.exists():
        try:
            tree = ast.parse(profiles_file.read_text(encoding='utf-8-sig'))
        except SyntaxError:
            tree = None
        if tree is not None:
            literal_hits = _assigned_literal_names(tree, ('REVERSAL_PROFILES',))
            if literal_hits:
                names = ','.join('%s:%s' % (name, kind) for _line, name, kind in literal_hits)
                issues.append(runtime.make_issue(
                    'DTBO-05',
                    'reversal_profiles.py 仍定义档位字典字面量（%s）；必须改读 schema 声明' % names,
                    check_id='DTBO-05', reason='reversal_literal_dict',
                    file='meta/core/reversal_profiles.py', object='REVERSAL_PROFILES',
                    field='REVERSAL_PROFILES', line=literal_hits[0][0],
                    fix_hint='删除字面量；唯一真源 = schema doc_effect.reversal / reversal_profile',
                    owner='platform-governance', spec_ref=SPEC_REF,
                    baseline_key=_baseline_key(
                        'DTBO-05', 'meta/core/reversal_profiles.py',
                        'REVERSAL_PROFILES', 'literal-dict')))

    # 2) reversal_orchestrator 必须经 reversal_contract 读取档位/声明
    orchestrator_file = root / 'meta' / 'core' / 'reversal_orchestrator.py'
    if orchestrator_file.exists():
        source = orchestrator_file.read_text(encoding='utf-8-sig')
        if 'reversal_contract' not in source:
            issues.append(runtime.make_issue(
                'DTBO-05',
                'reversal_orchestrator.py 未引用 reversal_contract（plan/execute 读取必须共用契约）',
                check_id='DTBO-05', reason='reversal_reader_bypass',
                file='meta/core/reversal_orchestrator.py',
                object='reversal_orchestrator', field='reversal_contract',
                fix_hint='改为导入 meta.core.reversal_contract 并调用 get_profile/reversal_declaration',
                owner='platform-governance', spec_ref=SPEC_REF,
                baseline_key=_baseline_key(
                    'DTBO-05', 'meta/core/reversal_orchestrator.py',
                    'reversal_orchestrator', 'reader-bypass')))

    # 3) 除 reversal_profiles.py 外，core/services 不得引用 REVERSAL_PROFILES 名称
    for base in ('meta/core', 'meta/services'):
        directory = root / base
        if not directory.exists():
            continue
        for path in sorted(directory.rglob('*.py')):
            rel = path.relative_to(root).as_posix()
            if rel == 'meta/core/reversal_profiles.py':
                continue
            if path.name.startswith('test_') or path.name == 'conftest.py':
                continue
            try:
                tree = ast.parse(path.read_text(encoding='utf-8-sig'))
            except SyntaxError:
                continue
            used_lines: List[int] = []
            for node in ast.walk(tree):
                if isinstance(node, ast.Name) and node.id == 'REVERSAL_PROFILES':
                    used_lines.append(int(getattr(node, 'lineno', 0) or 0))
                elif (isinstance(node, ast.ImportFrom)
                      and str(node.module or '') == 'meta.core.reversal_profiles'
                      and any(alias.name == 'REVERSAL_PROFILES' for alias in node.names)):
                    used_lines.append(int(getattr(node, 'lineno', 0) or 0))
            if used_lines:
                issues.append(runtime.make_issue(
                    'DTBO-05',
                    '%s 直接引用 REVERSAL_PROFILES（绕过 reversal_contract）' % rel,
                    check_id='DTBO-05', reason='reversal_reader_bypass', file=rel,
                    object=rel, field='REVERSAL_PROFILES', line=min(used_lines),
                    fix_hint='改用 reversal_contract.get_profile / get_all_profiles',
                    owner='platform-governance', spec_ref=SPEC_REF,
                    baseline_key=_baseline_key(
                        'DTBO-05', rel, rel, 'reversal-profiles-name')))

    # 4) 所有 doc_effect.reversal 对象具备完整档位字段（或登记 orchestrator_only）
    orchestrator_only = _exempted_objects(
        cfg, 'orchestrator_only', section='reversal')
    matched: set = set()
    schema_dir = root / 'meta' / 'schemas'
    for rec in index.all():
        object_id = rec['object_id']
        raw = rec.get('raw') or {}
        rel = _schema_rel(rec)
        doc_effect = raw.get('doc_effect')
        if not isinstance(doc_effect, dict):
            continue
        reversal = doc_effect.get('reversal')
        if isinstance(reversal, dict) and reversal:
            has_profile = any(
                key in reversal for key in reversal_contract.PROFILE_FIELDS)
            if object_id in orchestrator_only:
                matched.add(object_id)
                if not has_profile:
                    continue
            if not has_profile:
                issues.append(runtime.make_issue(
                    'DTBO-05',
                    '%s 声明了 doc_effect.reversal 但缺少档位字段（mode/commitment/close_guard/reason_required/edges）'
                    % object_id,
                    check_id='DTBO-05', reason='reversal_profile_incomplete',
                    file=rel, object=object_id, field='doc_effect.reversal',
                    fix_hint='在 doc_effect.reversal 补齐档位字段，或在治理配置 reversal.orchestrator_only 登记（带审批字段）',
                    owner='platform-governance', spec_ref=SPEC_REF,
                    baseline_key=_baseline_key(
                        'DTBO-05', rel, object_id, 'profile-incomplete')))
                continue
            problems = reversal_contract.validate_profile_fields(
                object_id, reversal, allowed_rule_ids)
            for index_no, problem in enumerate(problems):
                issues.append(runtime.make_issue(
                    'DTBO-05', problem, check_id='DTBO-05',
                    reason='reversal_profile_invalid', file=rel, object=object_id,
                    field='doc_effect.reversal',
                    fix_hint='修正档位字段取值/边锚点（rule_id 须在转单规则目录）',
                    owner='platform-governance', spec_ref=SPEC_REF,
                    baseline_key=_baseline_key(
                        'DTBO-05', rel, object_id, 'profile-invalid:%d' % index_no)))
        block = doc_effect.get('reversal_profile')
        if isinstance(block, dict) and block:
            problems = reversal_contract.validate_profile_fields(
                object_id, block, allowed_rule_ids)
            for index_no, problem in enumerate(problems):
                issues.append(runtime.make_issue(
                    'DTBO-05', problem, check_id='DTBO-05',
                    reason='reversal_profile_invalid', file=rel, object=object_id,
                    field='doc_effect.reversal_profile',
                    fix_hint='修正 reversal_profile 档位字段取值/边锚点',
                    owner='platform-governance', spec_ref=SPEC_REF,
                    baseline_key=_baseline_key(
                        'DTBO-05', rel, object_id,
                        'profile-block-invalid:%d' % index_no)))
        document = raw.get('document')
        if isinstance(document, dict):
            declared = str(document.get('reversal_profile') or '')
            if declared and reversal_contract.get_profile(
                    declared, schema_dir=schema_dir) is None:
                issues.append(runtime.make_issue(
                    'DTBO-05',
                    '%s document.reversal_profile=%r 未在 schema 档位声明中登记'
                    % (object_id, declared),
                    check_id='DTBO-05', reason='reversal_profile_ref_unknown',
                    file=rel, object=object_id, field='document.reversal_profile',
                    fix_hint='在对应对象 schema 声明 doc_effect.reversal 档位字段或修正引用',
                    owner='platform-governance', spec_ref=SPEC_REF,
                    baseline_key=_baseline_key(
                        'DTBO-05', rel, object_id, 'profile-ref-unknown')))

    issues.extend(_stale_exemption_issues(
        'DTBO-05', cfg, 'orchestrator_only', matched, strict=strict,
        section='reversal'))
    return issues


def _check_dtbo06(root: Path, index: SchemaIndex, cfg: Dict[str, Any],
                  today: _dt.date, strict: bool) -> List[Dict[str, Any]]:
    """DTBO-06：转单规则 id/池唯一真源；服务层禁止字面量；删除默认池表。"""
    del today, index
    from meta.tools import doc_flow_rule_catalog as rule_catalog

    issues: List[Dict[str, Any]] = []
    drift, _expected, rule_ids = rule_catalog.rules_drift(root)
    if drift:
        issues.append(runtime.make_issue(
            'DTBO-06',
            '%s 与 meta/config/doc_flow_rules 重算结果不一致（缺失或漂移）'
            % rule_catalog.RULES_REL,
            check_id='DTBO-06', reason='docflow_rules_drift',
            file=rule_catalog.RULES_REL, object='doc_flow_rules',
            field='RULE_IDS',
            fix_hint='执行 python -m meta.tools.doc_flow_rule_catalog --write',
            owner='platform-governance', spec_ref=SPEC_REF,
            baseline_key=_baseline_key(
                'DTBO-06', rule_catalog.RULES_REL, 'doc_flow_rules', 'drift')))
    for item in rule_catalog.schema_rule_refs(root, rule_ids):
        issues.append(runtime.make_issue(
            'DTBO-06',
            '%s %s %s 引用未登记 rule_id=%r' % (
                item['file'], item['object'], item['path'], item['rule_id']),
            check_id='DTBO-06', reason='docflow_rule_ref_unknown',
            file=item['file'], object=item['object'], field=item['path'],
            fix_hint='在 meta/config/doc_flow_rules/*.yaml 登记规则，或修正引用',
            owner='platform-governance', spec_ref=SPEC_REF,
            baseline_key=_baseline_key(
                'DTBO-06', item['file'], item['object'],
                'ref:' + item['rule_id'])))

    # 字面量扫描：meta/core,meta/services 非 docstring 字符串常量 == 规则 id
    known = set(rule_ids)
    exempt = _exempted_objects(cfg, 'literal_rule_id_exemptions', section='doc_flow')
    matched: set = set()
    hits_by_file: Dict[str, List[Tuple[int, str]]] = {}
    for base in ('meta/core', 'meta/services'):
        directory = root / base
        if not directory.exists():
            continue
        for path in sorted(directory.rglob('*.py')):
            rel = path.relative_to(root).as_posix()
            if path.name.startswith('test_') or path.name == 'conftest.py':
                continue
            try:
                tree = ast.parse(path.read_text(encoding='utf-8-sig'))
            except SyntaxError:
                continue
            for line, value in _constant_strings_without_docstrings(tree):
                if value in known:
                    hits_by_file.setdefault(rel, []).append((line, value))
    for rel, hits in sorted(hits_by_file.items()):
        if rel in exempt:
            matched.add(rel)
            continue
        sample = ','.join(sorted({rule for _line, rule in hits}))
        issues.append(runtime.make_issue(
            'DTBO-06',
            '%s 使用转单规则 id 字面量（%s）；必须改用 meta.generated.doc_flow_rules 常量'
            % (rel, sample),
            check_id='DTBO-06', reason='docflow_rule_literal', file=rel,
            object=rel, field='rule_id', line=hits[0][0],
            fix_hint='导入 meta.generated.doc_flow_rules 的 RULE_ID_* 常量后引用',
            owner='platform-governance', spec_ref=SPEC_REF,
            baseline_key=_baseline_key(
                'DTBO-06', rel, rel, 'literal:' + sample)))
    issues.extend(_stale_exemption_issues(
        'DTBO-06', cfg, 'literal_rule_id_exemptions', matched, strict=strict,
        section='doc_flow'))

    # doc_flow_schema 不得再定义默认池表字面量 / 映射
    schema_file = root / 'meta' / 'core' / 'doc_flow_schema.py'
    if schema_file.exists():
        try:
            tree = ast.parse(schema_file.read_text(encoding='utf-8-sig'))
        except SyntaxError:
            tree = None
        if tree is not None:
            for line, name, _kind in _assigned_literal_names(
                    tree, ('_DEFAULT_POOLS_BY_SOURCE_BO', 'POOLS_BY_SOURCE_BO')):
                issues.append(runtime.make_issue(
                    'DTBO-06',
                    'doc_flow_schema.py 定义了池默认表 %s；唯一真源 = BO YAML doc_flow.pools' % name,
                    check_id='DTBO-06', reason='docflow_default_pools',
                    file='meta/core/doc_flow_schema.py', object=name,
                    field=name, line=line,
                    fix_hint='删除默认池表/映射；在对应 BO YAML doc_flow.pools 声明并按需登记 projection',
                    owner='platform-governance', spec_ref=SPEC_REF,
                    baseline_key=_baseline_key(
                        'DTBO-06', 'meta/core/doc_flow_schema.py', name, 'default-pools')))
    return issues


APPROVAL_DECISIONS = frozenset({
    'custom_domain_approval', 'action_name_only',
    'child_of_approval_header', 'external_sync_exempt',
})
#: 非审批语义的动作名例外（与 B13 守卫同口径，仅登记业务语义明确的例外）
NON_APPROVAL_ACTION_OBJECTS = frozenset({'inspection'})


def _module_assignments(tree: ast.AST) -> List[Tuple[int, List[str], ast.AST]]:
    """返回 [(line, target_names, value_node)]（Assign/AnnAssign）。"""
    result: List[Tuple[int, List[str], ast.AST]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            targets = [t for t in node.targets if isinstance(t, ast.Name)]
            if targets:
                result.append((int(getattr(node, 'lineno', 0) or 0),
                               [t.id for t in targets], node.value))
        elif (isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)
              and node.value is not None):
            result.append((int(getattr(node, 'lineno', 0) or 0),
                           [node.target.id], node.value))
    return result


def _dict_has_decision_entries(node: ast.AST) -> bool:
    """dict 字面量是否形如 OBJECT → {decision: ...} 的手工登记表。"""
    if not isinstance(node, ast.Dict):
        return False
    string_keys = [k for k in node.keys
                   if isinstance(k, ast.Constant) and isinstance(k.value, str)]
    if len(string_keys) < 3:
        return False
    for value in node.values:
        if not isinstance(value, ast.Dict):
            continue
        for key in value.keys:
            if isinstance(key, ast.Constant) and key.value == 'decision':
                return True
    return False


def _approval_candidates(index: SchemaIndex) -> set:
    """扫描无 approval 声明但存在审批类动作或 approval_* 字段的对象。"""
    candidates: set = set()
    for rec in index.all():
        raw = rec.get('raw') or {}
        if raw.get('approval'):
            continue
        object_id = str(rec.get('object_id') or '')
        if not object_id or object_id in NON_APPROVAL_ACTION_OBJECTS:
            continue
        action_names = set()
        for transition in raw.get('transitions') or []:
            if isinstance(transition, dict) and transition.get('action'):
                action_names.add(str(transition['action']).strip().lower())
        for state in raw.get('states') or []:
            if not isinstance(state, dict):
                continue
            for action in state.get('actions') or []:
                if isinstance(action, dict) and action.get('id'):
                    action_names.add(str(action['id']).strip().lower())
                elif isinstance(action, str):
                    action_names.add(action.strip().lower())
        fields = {
            str(item.get('id')) for item in (raw.get('fields') or [])
            if isinstance(item, dict) and item.get('id')
        }
        if action_names & {'approve', 'reject'} \
                or fields & {'approval_status', 'approval_instance_id'}:
            candidates.add(object_id)
    return candidates


def _check_dtbo07(root: Path, index: SchemaIndex, cfg: Dict[str, Any],
                  today: _dt.date, strict: bool) -> List[Dict[str, Any]]:
    """DTBO-07：审批对象/提交撤回处理器/决策豁免均元数据化，清除静态映射表。"""
    del today
    from meta.core import approval_handlers_factory as factory

    issues: List[Dict[str, Any]] = []

    # 1) meta/services/approval_handlers.py 不得再有对象字面量字典映射
    handlers_rel = 'meta/services/approval_handlers.py'
    handlers_path = root / handlers_rel
    if handlers_path.exists():
        try:
            tree = ast.parse(handlers_path.read_text(encoding='utf-8-sig'))
        except SyntaxError:
            tree = None
        if tree is not None:
            for line, names, value in _module_assignments(tree):
                for name in names:
                    if not (name in ('SUBMIT_HANDLERS', 'WITHDRAW_HANDLERS')
                            or (name.isupper() and name.endswith('_HANDLERS'))):
                        continue
                    if isinstance(value, (ast.Dict, ast.List, ast.Tuple, ast.Set)):
                        issues.append(runtime.make_issue(
                            'DTBO-07',
                            '%s 仍定义静态处理器映射字面量 %s；必须由 approval_handlers_factory 派生'
                            % (handlers_rel, name),
                            check_id='DTBO-07', reason='approval_static_registry',
                            file=handlers_rel, object=name, field=name, line=line,
                            fix_hint='删除字面量映射，改为经 approval_handlers_factory 惰性派生',
                            owner='platform-governance', spec_ref=SPEC_REF,
                            baseline_key=_baseline_key(
                                'DTBO-07', handlers_rel, name, 'static-handlers')))

    # 2) approval_meta_loader.py 不得保留硬编码 OBJECT→decision 字典
    loader_rel = 'meta/core/approval_meta_loader.py'
    loader_path = root / loader_rel
    if loader_path.exists():
        try:
            tree = ast.parse(loader_path.read_text(encoding='utf-8-sig'))
        except SyntaxError:
            tree = None
        if tree is not None:
            for line, names, value in _module_assignments(tree):
                for name in names:
                    if name == 'APPROVAL_DECISION_REGISTRY' and isinstance(
                            value, (ast.Dict, ast.List, ast.Tuple)):
                        issues.append(runtime.make_issue(
                            'DTBO-07',
                            '%s 仍定义硬编码决策登记表 %s；必须改读治理配置元数据'
                            % (loader_rel, name),
                            check_id='DTBO-07', reason='approval_static_registry',
                            file=loader_rel, object=name, field=name, line=line,
                            fix_hint='删除手工字典，改由 decision_exemptions()/decision_exemption() 读取元数据',
                            owner='platform-governance', spec_ref=SPEC_REF,
                            baseline_key=_baseline_key(
                                'DTBO-07', loader_rel, name, 'static-registry')))
                        continue
                    if _dict_has_decision_entries(value):
                        issues.append(runtime.make_issue(
                            'DTBO-07',
                            '%s 存在手工 OBJECT→decision 字典字面量（%s）' % (loader_rel, name),
                            check_id='DTBO-07', reason='approval_static_registry',
                            file=loader_rel, object=name, field=name, line=line,
                            fix_hint='删除字典，迁入 domain_tx_bo_governance.yaml approval.decision_exemptions',
                            owner='platform-governance', spec_ref=SPEC_REF,
                            baseline_key=_baseline_key(
                                'DTBO-07', loader_rel, name, 'decision-dict')))

    # 3) 治理配置不得出现对象级静态 handler 映射
    approval_cfg = cfg.get('approval')
    if isinstance(approval_cfg, dict):
        for key in approval_cfg:
            lowered = str(key).lower()
            if key == 'decision_exemptions':
                continue
            if any(token in lowered for token in (
                    'handler', 'mapping', 'registry', 'static', 'services')):
                issues.append(runtime.make_issue(
                    'DTBO-07',
                    '治理配置 approval.%s 出现对象级静态 handler 映射（禁止）' % key,
                    check_id='DTBO-07', reason='approval_static_registry',
                    file=CONFIG_REL, object=str(key), field='approval.%s' % key,
                    fix_hint='删除静态映射配置；处理器只允许由 YAML approval 声明派生',
                    owner='platform-governance', spec_ref=SPEC_REF,
                    baseline_key=_baseline_key(
                        'DTBO-07', CONFIG_REL, str(key), 'static-config')))
        for entry in approval_cfg.get('decision_exemptions') or []:
            if not isinstance(entry, dict):
                continue
            object_id = str(entry.get('object') or entry.get('key') or '')
            for bad_key in ('handler', 'handlers', 'submit_handler', 'withdraw_handler'):
                if bad_key in entry:
                    issues.append(runtime.make_issue(
                        'DTBO-07',
                        'decision_exemptions 条目 %s 不得携带处理器映射字段 %s'
                        % (object_id, bad_key),
                        check_id='DTBO-07', reason='approval_static_registry',
                        file=CONFIG_REL, object=object_id,
                        field='approval.decision_exemptions.%s' % bad_key,
                        fix_hint='删除 handler 字段；处理器由 approval 声明派生',
                        owner='platform-governance', spec_ref=SPEC_REF,
                        baseline_key=_baseline_key(
                            'DTBO-07', CONFIG_REL, object_id, 'exempt-' + bad_key)))

    # 4) 所有声明 approval 的对象必须可派生 submit + withdraw（或显式 exemption）
    all_ids = {str(rec.get('object_id') or '') for rec in index.all()}
    raw_by_id: Dict[str, Dict[str, Any]] = {}
    for rec in index.all():
        object_id = str(rec.get('object_id') or '')
        raw_by_id[object_id] = rec.get('raw') or {}

    exemption_by_object: Dict[str, Dict[str, Any]] = {}
    for object_id, entry in _exempted_objects(
            cfg, 'decision_exemptions', section='approval').items():
        if object_id in exemption_by_object:
            issues.append(runtime.make_issue(
                'DTBO-07',
                'decision_exemptions 重复登记对象：%s' % object_id,
                check_id='DTBO-07', reason='approval_exemption_required',
                file=CONFIG_REL, object=object_id,
                field='approval.decision_exemptions',
                fix_hint='删除重复条目，保留唯一声明',
                owner='platform-governance', spec_ref=SPEC_REF,
                baseline_key=_baseline_key(
                    'DTBO-07', CONFIG_REL, object_id, 'dup-exemption')))
            continue
        exemption_by_object[object_id] = entry

    matched_exemptions: set = set()
    for object_id, entry in exemption_by_object.items():
        problems = []
        if str(entry.get('decision') or '') not in APPROVAL_DECISIONS:
            problems.append('decision 非法（%r）' % entry.get('decision'))
        if not str(entry.get('reason') or '').strip():
            problems.append('reason 为空')
        if object_id not in all_ids:
            problems.append('对象 schema 不存在')
        raw = raw_by_id.get(object_id) or {}
        if raw.get('approval') and not (isinstance(raw.get('approval'), dict)
                                        and raw.get('approval', {}).get('exemption')):
            problems.append('对象已声明 approval，豁免应删除（只减不增）')
        if problems:
            issues.append(runtime.make_issue(
                'DTBO-07',
                'decision_exemptions 条目 %s 非法：%s' % (object_id, '；'.join(problems)),
                check_id='DTBO-07', reason='approval_exemption_required',
                file=CONFIG_REL, object=object_id,
                field='approval.decision_exemptions',
                fix_hint='修正 decision/reason，或删除已被 approval 声明取代的豁免',
                owner='platform-governance', spec_ref=SPEC_REF,
                baseline_key=_baseline_key(
                    'DTBO-07', CONFIG_REL, object_id, 'exemption-invalid')))
        else:
            matched_exemptions.add(object_id)

    for rec in index.all():
        object_id = str(rec.get('object_id') or '')
        raw = rec.get('raw') or {}
        approval = raw.get('approval')
        if not approval:
            continue
        rel = _schema_rel(rec)
        exemption = None
        if isinstance(approval, dict) and isinstance(approval.get('exemption'), dict):
            exemption = approval.get('exemption')
            problems = []
            if str(exemption.get('decision') or '') not in APPROVAL_DECISIONS:
                problems.append('decision 非法')
            if not str(exemption.get('reason') or '').strip():
                problems.append('reason 为空')
            if problems:
                issues.append(runtime.make_issue(
                    'DTBO-07',
                    '%s approval.exemption 声明非法：%s' % (object_id, '；'.join(problems)),
                    check_id='DTBO-07', reason='approval_exemption_required',
                    file=rel, object=object_id, field='approval.exemption',
                    fix_hint='补齐 decision（枚举）与 reason',
                    owner='platform-governance', spec_ref=SPEC_REF,
                    baseline_key=_baseline_key(
                        'DTBO-07', rel, object_id, 'yaml-exemption-invalid')))
                exemption = None
        if exemption is None:
            exemption = exemption_by_object.get(object_id)
        if not isinstance(approval, dict):
            issues.append(runtime.make_issue(
                'DTBO-07',
                '%s approval 声明必须是映射，无法派生 submit/withdraw 处理器' % object_id,
                check_id='DTBO-07', reason='approval_handler_underived',
                file=rel, object=object_id, field='approval',
                fix_hint='按 approval 声明块结构修正或登记 decision_exemptions',
                owner='platform-governance', spec_ref=SPEC_REF,
                baseline_key=_baseline_key(
                    'DTBO-07', rel, object_id, 'approval-shape')))
            continue
        decision = (str(exemption.get('decision') or '')
                    if isinstance(exemption, dict) else None) or None
        submit_spec, withdraw_spec = factory.derive_specs_from_raw(
            object_id, raw, decision=decision)
        missing = []
        if submit_spec is None:
            missing.append('submit')
        if withdraw_spec is None:
            missing.append('withdraw')
        if missing and exemption is None:
            issues.append(runtime.make_issue(
                'DTBO-07',
                '%s 声明 approval 但无法派生 %s 处理器，且未登记 decision_exemptions'
                % (object_id, '/'.join(missing)),
                check_id='DTBO-07', reason='approval_handler_underived',
                file=rel, object=object_id,
                field='approval.%s' % missing[0],
                fix_hint='修正 approval.submit/withdraw 声明（策略须为枚举值）或登记 decision_exemptions',
                owner='platform-governance', spec_ref=SPEC_REF,
                baseline_key=_baseline_key(
                    'DTBO-07', rel, object_id, 'underived:' + ','.join(missing))))

    # 5) 审批候选（无 approval 声明）必须登记 decision_exemptions
    for candidate in sorted(_approval_candidates(index) - set(exemption_by_object)):
        rel = 'meta/schemas/%s.yaml' % candidate
        issues.append(runtime.make_issue(
            'DTBO-07',
            '%s 存在审批类动作或 approval_* 字段但无 approval 声明，且未登记 decision_exemptions'
            % candidate,
            check_id='DTBO-07', reason='approval_exemption_required',
            file=rel, object=candidate, field='approval',
            fix_hint='补顶层 approval 声明，或在治理配置 approval.decision_exemptions 登记决策与理由',
            owner='platform-governance', spec_ref=SPEC_REF,
            baseline_key=_baseline_key(
                'DTBO-07', rel, candidate, 'candidate-unregistered')))

    issues.extend(_stale_exemption_issues(
        'DTBO-07', cfg, 'decision_exemptions', matched_exemptions,
        strict=strict, section='approval'))
    return issues


#: 确认/过账管线入口方法名（DTBO-08 扫描口径）
PIPELINE_ENTRY_NAMES = frozenset({'confirm', 'post', 'post_document'})
CONFIRMATION_MODULE_REL = 'meta/core/document_confirmation.py'
CONFIRMATION_IMPORT_MODULE = 'meta.core.document_confirmation'


def _parse_python(path: Path) -> Optional[ast.AST]:
    try:
        return ast.parse(path.read_text(encoding='utf-8-sig'))
    except (OSError, SyntaxError):
        return None


def _imported_modules(tree: ast.AST) -> set:
    """返回文件 import/from-import 的模块路径集合。"""
    modules = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            modules.add(str(node.module))
        elif isinstance(node, ast.Import):
            for alias in node.names:
                modules.add(str(alias.name))
    return modules


def _service_pipeline_info(path: Path) -> Dict[str, Any]:
    """归类单个顶层 service 文件：lifecycle 接入 / Confirmation 门面 / 自建管线。"""
    tree = _parse_python(path)
    info: Dict[str, Any] = {
        'entries': [], 'uses_lifecycle': False, 'uses_confirmation': False,
    }
    if tree is None:
        return info
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            for item in node.body:
                if (isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
                        and item.name in PIPELINE_ENTRY_NAMES):
                    info['entries'].append(item.name)
        elif isinstance(node, ast.Name) and node.id == 'DocumentLifecycleService':
            info['uses_lifecycle'] = True
    modules = _imported_modules(tree)
    info['uses_lifecycle'] = bool(info['uses_lifecycle']) or any(
        module == 'meta.core.document_lifecycle' for module in modules)
    info['uses_confirmation'] = any(
        module == CONFIRMATION_IMPORT_MODULE for module in modules)
    return info


def scan_service_pipelines(root: Path) -> Dict[str, List[str]]:
    """从代码派生管线台账（不读配置）：自建 / 已迁 lifecycle / Confirmation 门面。"""
    result: Dict[str, List[str]] = {
        'self_built': [], 'migrated': [], 'confirmation': [],
    }
    services = root / 'meta' / 'services'
    if not services.is_dir():
        return result
    for path in sorted(services.glob('*_service.py')):
        rel = path.relative_to(root).as_posix()
        info = _service_pipeline_info(path)
        if info['uses_lifecycle']:
            result['migrated'].append(rel)
        elif info['uses_confirmation']:
            result['confirmation'].append(rel)
        elif info['entries']:
            result['self_built'].append(rel)
    return result


def _check_dtbo08(root: Path, index: SchemaIndex, cfg: Dict[str, Any],
                  today: _dt.date, strict: bool) -> List[Dict[str, Any]]:
    """DTBO-08：自建 confirm/post 管线必须已迁 lifecycle 或登记 pending（只减不增）。"""
    del index
    issues: List[Dict[str, Any]] = []
    scan = scan_service_pipelines(root)
    self_built = set(scan['self_built'])
    direct_migrated = set(scan['migrated'])
    pending = _exempted_objects(cfg, 'pending_services', section='pipeline')
    migrated = _exempted_objects(cfg, 'migrated_services', section='pipeline')

    # 1) 未登记的自建管线 → pipeline_unregistered
    for rel in sorted(self_built - set(pending)):
        issues.append(runtime.make_issue(
            'DTBO-08',
            '%s 存在自建 confirm/post 管线，且未登记 pipeline.pending_services（或迁入 DocumentLifecycleService）'
            % rel,
            check_id='DTBO-08', reason='pipeline_unregistered',
            file=rel, object=rel, field='pipeline.pending_services',
            fix_hint='迁入 DocumentLifecycleService + LifecycleHooks，或在 pipeline.pending_services 登记（带审批字段）',
            owner='platform-governance', spec_ref=SPEC_REF,
            baseline_key=_baseline_key('DTBO-08', rel, rel, 'pipeline')))

    # 2) pending_services：过期 = ERROR，已迁移仍登记 = stale（--strict 下 ERROR）
    for rel, entry in pending.items():
        expires = _parse_date(entry.get('expires_on'))
        if expires is None or expires < today:
            issues.append(runtime.make_issue(
                'DTBO-08',
                'pipeline.pending_services 条目已过期或缺少 expires_on：%s' % rel,
                check_id='DTBO-08', reason='pending_expired', file=CONFIG_REL,
                object=rel, field='pipeline.pending_services',
                fix_hint='完成迁移并删除条目，或补合法 expires_on（只减不增）',
                owner='platform-governance', spec_ref=SPEC_REF,
                baseline_key=_baseline_key(
                    'DTBO-08', CONFIG_REL, rel, 'pending-expired')))
            continue
        if rel not in self_built:
            issues.append(runtime.make_issue(
                'DTBO-08',
                'pipeline.pending_services 条目无命中（已迁 lifecycle 或服务不存在）：%s' % rel,
                severity='ERROR' if strict else 'WARN',
                status='fail' if strict else 'warn',
                reason='pending_stale', check_id='DTBO-08', file=CONFIG_REL,
                object=rel, field='pipeline.pending_services',
                fix_hint='删除失效条目（只减不增）',
                owner='platform-governance', spec_ref=SPEC_REF,
                baseline_key=_baseline_key(
                    'DTBO-08', CONFIG_REL, rel, 'pending-stale')))

    # 3) migrated_services：防回退（必须仍接 lifecycle 且无自建入口）
    for rel, entry in migrated.items():
        expires = _parse_date(entry.get('expires_on'))
        if expires is None or expires < today:
            issues.append(runtime.make_issue(
                'DTBO-08',
                'pipeline.migrated_services 条目已过期或缺少 expires_on：%s' % rel,
                check_id='DTBO-08', reason='migrated_expired', file=CONFIG_REL,
                object=rel, field='pipeline.migrated_services',
                fix_hint='补合法 expires_on 或移除失效条目',
                owner='platform-governance', spec_ref=SPEC_REF,
                baseline_key=_baseline_key(
                    'DTBO-08', CONFIG_REL, rel, 'migrated-expired')))
            continue
        if rel not in direct_migrated or rel in self_built:
            issues.append(runtime.make_issue(
                'DTBO-08',
                '%s 已登记 migrated_services 但未接 DocumentLifecycleService（或回退为自建管线）'
                % rel,
                check_id='DTBO-08', reason='migrated_regression',
                file=rel, object=rel, field='pipeline.migrated_services',
                fix_hint='恢复 DocumentLifecycleService + LifecycleHooks 接入',
                owner='platform-governance', spec_ref=SPEC_REF,
                baseline_key=_baseline_key(
                    'DTBO-08', rel, rel, 'migrated-regression')))

    # 4) 已接 lifecycle 但未登记 migrated_services（strict 下 ERROR，防新增绕过台账）
    for rel in sorted(direct_migrated - set(migrated)):
        issues.append(runtime.make_issue(
            'DTBO-08',
            '%s 已接入 DocumentLifecycleService 但未登记 pipeline.migrated_services' % rel,
            severity='ERROR' if strict else 'WARN',
            status='fail' if strict else 'warn',
            reason='migrated_unregistered', check_id='DTBO-08',
            file=rel, object=rel, field='pipeline.migrated_services',
            fix_hint='在 pipeline.migrated_services 登记（带审批字段，防回退）',
            owner='platform-governance', spec_ref=SPEC_REF,
            baseline_key=_baseline_key(
                'DTBO-08', rel, rel, 'migrated-unregistered')))
    return issues


def _confirmation_facade_issues(root: Path) -> List[Dict[str, Any]]:
    """DTBO-11：document_confirmation 必须是 DocumentLifecycleService 的委托门面。"""
    issues: List[Dict[str, Any]] = []
    path = root / CONFIRMATION_MODULE_REL
    if not path.exists():
        return issues
    tree = _parse_python(path)
    if tree is None:
        return issues
    imports_facade = any(
        isinstance(node, ast.ImportFrom)
        and node.module == 'meta.core.document_lifecycle'
        and any(alias.name == 'DocumentLifecycleService' for alias in node.names)
        for node in ast.walk(tree))
    calls_facade = any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == 'DocumentLifecycleService'
        for node in ast.walk(tree))
    if not (imports_facade and calls_facade):
        issues.append(runtime.make_issue(
            'DTBO-11',
            '%s 未委托 DocumentLifecycleService（缺少 import 或调用）' % CONFIRMATION_MODULE_REL,
            check_id='DTBO-11', reason='confirmation_second_orchestrator',
            file=CONFIRMATION_MODULE_REL, object='Confirmation',
            field='Confirmation.run',
            fix_hint='Confirmation.run 只调用 DocumentLifecycleService.run_confirmation，步骤顺序归统一管线',
            owner='platform-governance', spec_ref=SPEC_REF,
            baseline_key=_baseline_key(
                'DTBO-11', CONFIRMATION_MODULE_REL, 'Confirmation', 'not-delegating')))
    for node in ast.walk(tree):
        bad = None
        if isinstance(node, ast.Attribute) and node.attr == 'transaction':
            bad = 'transaction()'
        elif isinstance(node, ast.Name) and node.id == 'TransitionService':
            bad = 'TransitionService'
        elif (isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
              and node.name in ('_transition', '_confirmation_transition')):
            bad = node.name
        if bad is None:
            continue
        issues.append(runtime.make_issue(
            'DTBO-11',
            '%s 仍持有第二套编排实现（%s）；门面不得自开事务/状态写入'
            % (CONFIRMATION_MODULE_REL, bad),
            check_id='DTBO-11', reason='confirmation_second_orchestrator',
            file=CONFIRMATION_MODULE_REL, object='Confirmation', field=bad,
            line=int(getattr(node, 'lineno', 0) or 0),
            fix_hint='删除门面内的顺序/事务/状态写入，仅转调 DocumentLifecycleService',
            owner='platform-governance', spec_ref=SPEC_REF,
            baseline_key=_baseline_key(
                'DTBO-11', CONFIRMATION_MODULE_REL, 'Confirmation', 'own-' + bad)))
    return issues


def _second_orchestrator_issues(root: Path) -> List[Dict[str, Any]]:
    """扫描 meta/core 与 meta/services：禁止新增确认编排骨架类。"""
    issues: List[Dict[str, Any]] = []
    exempt = {CONFIRMATION_MODULE_REL, 'meta/core/document_lifecycle.py'}
    for base in ('meta/core', 'meta/services'):
        directory = root / base
        if not directory.is_dir():
            continue
        for path in sorted(directory.rglob('*.py')):
            rel = path.relative_to(root).as_posix()
            if rel in exempt:
                continue
            tree = _parse_python(path)
            if tree is None:
                continue
            for node in ast.walk(tree):
                if not isinstance(node, ast.ClassDef):
                    continue
                methods = {
                    item.name for item in node.body
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
                }
                if 'run' not in methods:
                    continue
                names = set()
                for inner in ast.walk(node):
                    if isinstance(inner, ast.Attribute):
                        names.add(inner.attr)
                    elif isinstance(inner, ast.Name):
                        names.add(inner.id)
                if 'apply_status' in names and (
                        'after_commit' in names or 'after_write' in names):
                    issues.append(runtime.make_issue(
                        'DTBO-11',
                        '%s 定义了第二套确认编排骨架类 %s；统一走 DocumentLifecycleService'
                        % (rel, node.name),
                        check_id='DTBO-11', reason='confirmation_second_orchestrator',
                        file=rel, object=node.name, field=node.name,
                        line=int(getattr(node, 'lineno', 0) or 0),
                        fix_hint='删除第二套骨架，改为 DocumentLifecycleService + LifecycleHooks',
                        owner='platform-governance', spec_ref=SPEC_REF,
                        baseline_key=_baseline_key(
                            'DTBO-11', rel, node.name, 'second-orchestrator')))
    return issues


def scan_confirmation_callers(root: Path) -> List[str]:
    """派生 `meta.core.document_confirmation` 的生产调用方文件清单。"""
    callers: List[str] = []
    for base in ('meta/core', 'meta/services'):
        directory = root / base
        if not directory.is_dir():
            continue
        for path in sorted(directory.rglob('*.py')):
            rel = path.relative_to(root).as_posix()
            if rel == CONFIRMATION_MODULE_REL:
                continue
            tree = _parse_python(path)
            if tree is None:
                continue
            if CONFIRMATION_IMPORT_MODULE in _imported_modules(tree):
                callers.append(rel)
    return callers


def _check_dtbo11(root: Path, index: SchemaIndex, cfg: Dict[str, Any],
                  today: _dt.date, strict: bool) -> List[Dict[str, Any]]:
    """DTBO-11：确认骨架单源（Confirmation 仅委托门面；调用方白名单只减）。"""
    del index
    issues: List[Dict[str, Any]] = []
    issues.extend(_confirmation_facade_issues(root))
    issues.extend(_second_orchestrator_issues(root))

    callers = set(scan_confirmation_callers(root))
    legacy = _exempted_objects(cfg, 'legacy_services', section='confirmation')
    for rel in sorted(callers - set(legacy)):
        issues.append(runtime.make_issue(
            'DTBO-11',
            '%s 导入 meta.core.document_confirmation（门面仅存量调用方白名单允许，禁止新增）' % rel,
            check_id='DTBO-11', reason='confirmation_caller_unregistered',
            file=rel, object=rel, field='confirmation.legacy_services',
            fix_hint='改走 DocumentLifecycleService + LifecycleHooks，或从白名单移除该导入',
            owner='platform-governance', spec_ref=SPEC_REF,
            baseline_key=_baseline_key(
                'DTBO-11', rel, rel, 'caller-unregistered')))
    for rel, entry in legacy.items():
        expires = _parse_date(entry.get('expires_on'))
        if expires is None or expires < today:
            issues.append(runtime.make_issue(
                'DTBO-11',
                'confirmation.legacy_services 条目已过期或缺少 expires_on：%s' % rel,
                check_id='DTBO-11', reason='confirmation_caller_expired',
                file=CONFIG_REL, object=rel, field='confirmation.legacy_services',
                fix_hint='完成迁移并删除白名单条目，或补合法 expires_on（只减不增）',
                owner='platform-governance', spec_ref=SPEC_REF,
                baseline_key=_baseline_key(
                    'DTBO-11', CONFIG_REL, rel, 'caller-expired')))
            continue
        if rel not in callers:
            issues.append(runtime.make_issue(
                'DTBO-11',
                'confirmation.legacy_services 条目无命中（调用方已迁移）：%s' % rel,
                severity='ERROR' if strict else 'WARN',
                status='fail' if strict else 'warn',
                reason='confirmation_caller_stale', check_id='DTBO-11',
                file=CONFIG_REL, object=rel, field='confirmation.legacy_services',
                fix_hint='删除失效调用方白名单条目（只减不增）',
                owner='platform-governance', spec_ref=SPEC_REF,
                baseline_key=_baseline_key(
                    'DTBO-11', CONFIG_REL, rel, 'caller-stale')))
    return issues


GUARD_MODULE_PATTERNS = ('*guard*.py', '*interceptor*.py')
GUARD_HANDLER_RE = re.compile(
    r'^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*'
    r':[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*$')


def scan_guard_modules(root: Path) -> List[str]:
    """扫描 meta/services 下 guard/interceptor 模块（相对路径，排序）。"""
    services = root / 'meta' / 'services'
    found = set()
    if not services.is_dir():
        return []
    for pattern in GUARD_MODULE_PATTERNS:
        for path in services.rglob(pattern):
            if path.is_file():
                found.add(path.relative_to(root).as_posix())
    return sorted(found)


def _module_file(root: Path, module: str) -> Optional[Path]:
    parts = [part for part in str(module or '').split('.') if part]
    if not parts:
        return None
    candidate = root.joinpath(*parts).with_suffix('.py')
    if candidate.is_file():
        return candidate
    package = root.joinpath(*parts) / '__init__.py'
    return package if package.is_file() else None


def resolve_guard_handler(root: Path, handler: Any) -> Tuple[bool, str]:
    """校验 handler（module:callable[.method]）可静态解析；返回 (ok, module)。"""
    text = str(handler or '').strip()
    match = GUARD_HANDLER_RE.match(text)
    if not match:
        return False, ''
    module, symbol = text.split(':', 1)
    path = _module_file(root, module)
    if path is None:
        return False, module
    tree = _parse_python(path)
    if tree is None:
        return False, module
    parts = [part for part in symbol.split('.') if part]
    scope = tree.body
    for index, part in enumerate(parts):
        node = next((
            item for item in scope
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            and item.name == part), None)
        if node is None:
            return False, module
        if index == len(parts) - 1:
            return True, module
        if not isinstance(node, ast.ClassDef):
            return False, module
        scope = node.body
    return False, module


def _literal_value(node: ast.AST) -> Any:
    try:
        return ast.literal_eval(node)
    except Exception:  # noqa: BLE001 - 非字面量按未知规则表处理
        return None


def _is_rule_constant(name: str, value: Any) -> bool:
    if (name == 'RULES' or name == 'RULE_ID'
            or name.endswith(('_RULE', '_RULES', '_RULE_ID', '_RULE_IDS'))):
        return True
    return 'RULE' in name and isinstance(value, (dict, list, tuple, set))


def _resolve_imported_constant(path: Path, imports: Dict[str, Tuple[str, str]],
                               name: str) -> Any:
    """解析 `RULE_ID = RULE_ID_XXX`（导入自单一真源模块，如 doc_flow_rules）。"""
    target = imports.get(name)
    if not target:
        return None
    module_name, symbol = target
    root = next((parent.parent for parent in path.parents
                 if parent.name == 'meta'), None)
    if root is None:
        return None
    module_file = _module_file(root, module_name)
    if module_file is None:
        return None
    tree = _parse_python(module_file)
    if tree is None:
        return None
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for item in node.targets:
                if isinstance(item, ast.Name) and item.id == symbol:
                    return _literal_value(node.value)
        elif (isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)
              and node.target.id == symbol and node.value is not None):
            return _literal_value(node.value)
    return None


def _rule_constants(path: Path) -> List[Tuple[str, Any]]:
    """收集模块级规则常量 / 规则表（`*_RULE`、`*_RULES`、`*_RULE_ID` 或含 RULE 的表）。

    [DTBO-M7] 支持 `RULE_ID = RULE_ID_XXX` 形式的跨模块导入常量（单一真源生成物）。
    """
    tree = _parse_python(path)
    if tree is None:
        return []
    imports: Dict[str, Tuple[str, str]] = {}
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            for alias in node.names:
                imports[alias.asname or alias.name] = (node.module, alias.name)
    result: List[Tuple[str, Any]] = []
    for node in tree.body:
        if isinstance(node, ast.Assign):
            names = [target.id for target in node.targets
                     if isinstance(target, ast.Name)]
            value = _literal_value(node.value)
            if value is None and isinstance(node.value, ast.Name):
                value = _resolve_imported_constant(path, imports, node.value.id)
        elif (isinstance(node, ast.AnnAssign)
              and isinstance(node.target, ast.Name) and node.value is not None):
            names = [node.target.id]
            value = _literal_value(node.value)
            if value is None and isinstance(node.value, ast.Name):
                value = _resolve_imported_constant(path, imports, node.value.id)
        else:
            continue
        for name in names:
            if _is_rule_constant(name, value):
                result.append((name, value))
    return result


def _constant_candidates(value: Any) -> set:
    """规则常量值中的 slug 候选（标量字符串 / 表内字符串键值）。"""
    candidates: set = set()

    def _walk(item: Any) -> None:
        if isinstance(item, str):
            text = item.strip()
            if text:
                candidates.add(text)
        elif isinstance(item, dict):
            for key, val in item.items():
                _walk(key)
                _walk(val)
        elif isinstance(item, (list, tuple, set)):
            for val in item:
                _walk(val)

    _walk(value)
    return candidates


def _config_baseline_growth_issues(root: Path, base: str,
                                   cfg: Dict[str, Any]) -> List[Dict[str, Any]]:
    """guards.modules_baseline 只减不增：相对 --base 新增即拒绝（初始化前无段不拦）。"""
    if not base:
        return []
    outcome = runtime.run_command(
        ['git', 'show', '%s:%s' % (base, CONFIG_REL)], root, timeout=30)
    if outcome.get('returncode') != 0:
        return []
    try:
        prior = runtime.load_yaml_text(outcome.get('stdout') or '')
    except Exception:  # noqa: BLE001 - base 配置不可解析时不阻断当前校验
        return []
    if not isinstance(prior, dict):
        return []
    prior_guards = prior.get('guards')
    if not isinstance(prior_guards, dict) or 'modules_baseline' not in prior_guards:
        return []
    prior_keys = set(_exempted_objects(prior, 'modules_baseline', section='guards'))
    current_keys = set(_exempted_objects(cfg, 'modules_baseline', section='guards'))
    added = sorted(current_keys - prior_keys)
    if not added:
        return []
    return [runtime.make_issue(
        'DTBO-09',
        'guards.modules_baseline 只减不增：相对 %s 新增/扩大（%s）' % (
            base, ','.join(added[:10])),
        check_id='DTBO-09', reason='baseline_growth', file=CONFIG_REL,
        field='guards.modules_baseline', object=','.join(added[:10]),
        fix_hint='删除新增基线条目；改为在对象 YAML validation_guards 登记（handler 可解析）',
        owner='platform-governance', spec_ref=SPEC_REF,
        baseline_key=_baseline_key(
            'DTBO-09', CONFIG_REL, 'guards.modules_baseline', 'growth'))]


def _expected_guard_catalog_items(root: Path) -> Dict[str, Dict[str, Any]]:
    """按 rule_catalog 同口径重算 guard 条目（仅 guard 子集，避免全量扫描开销）。"""
    from meta.tools import rule_catalog as catalog_tool
    from meta.tools import rule_execution_matrix as matrix_tool
    docs = matrix_tool.load_tracked_schema_docs(root)
    raw_by_label = {label: raw for label, raw in docs}
    detail = matrix_tool._detail_kind('guard', root)
    base_consumers = [
        '%s:%s' % (item['module'], item['symbol'])
        for item in detail.get('consumers', [])
    ]
    tests = list(detail.get('tests', []))
    expected: Dict[str, Dict[str, Any]] = {}
    for entry in catalog_tool.collect_rule_entries(docs):
        if entry.kind != 'guard' or not entry.full_id:
            continue
        block = catalog_tool.resolve_block(raw_by_label.get(entry.label), entry.path)
        consumers = list(base_consumers)
        if isinstance(block, dict):
            handler = str(block.get('handler') or '').strip()
            if handler and handler not in consumers:
                consumers.insert(0, handler)
        expected[entry.full_id] = {
            'fingerprint': catalog_tool.fingerprint_block(block),
            'consumers': consumers,
            'tests': tests,
        }
    return expected


def _catalog_guard_issues(root: Path, declared: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """rule_catalog.json 重算必须包含当前全部 guard 条目且指纹/影响面一致。"""
    issues: List[Dict[str, Any]] = []
    try:
        expected = _expected_guard_catalog_items(root)
    except Exception as exc:  # noqa: BLE001 - 重算失败显式报 guard_not_in_catalog
        if declared:
            issues.append(runtime.make_issue(
                'DTBO-09',
                '重算 rule_catalog guard 条目失败：%s' % exc,
                check_id='DTBO-09', reason='guard_not_in_catalog',
                file='meta/generated/rule_catalog.json', field='rules',
                fix_hint='修复 rule_catalog 重算（YAML/编目生成器）后重试',
                owner='platform-governance', spec_ref=SPEC_REF,
                baseline_key=_baseline_key(
                    'DTBO-09', 'meta/generated/rule_catalog.json', 'rules', 'build')))
        return issues
    catalog_path = root / 'meta' / 'generated' / 'rule_catalog.json'
    actual_guards: Optional[Dict[str, Dict[str, Any]]] = None
    try:
        actual_payload = json.loads(catalog_path.read_text(encoding='utf-8'))
        actual_guards = {
            str(item.get('id')): item for item in actual_payload.get('rules', [])
            if item.get('kind') == 'guard' and item.get('id')
        }
    except (OSError, ValueError):
        actual_guards = None
    if actual_guards is None:
        if declared or expected:
            issues.append(runtime.make_issue(
                'DTBO-09',
                '缺少或无法解析 meta/generated/rule_catalog.json，guard 条目未入编目',
                check_id='DTBO-09', reason='guard_not_in_catalog',
                file='meta/generated/rule_catalog.json', field='rules',
                fix_hint='执行 python -m meta.tools.rule_catalog --write',
                owner='platform-governance', spec_ref=SPEC_REF,
                baseline_key=_baseline_key(
                    'DTBO-09', 'meta/generated/rule_catalog.json', 'rules', 'missing')))
        return issues
    for guard_id in sorted(expected):
        if guard_id not in actual_guards:
            issues.append(runtime.make_issue(
                'DTBO-09',
                'rule_catalog.json 缺少 guard 条目：%s' % guard_id,
                check_id='DTBO-09', reason='guard_not_in_catalog',
                file='meta/generated/rule_catalog.json', object=guard_id,
                field='rules',
                fix_hint='执行 python -m meta.tools.rule_catalog --write 重生编目',
                owner='platform-governance', spec_ref=SPEC_REF,
                baseline_key=_baseline_key(
                    'DTBO-09', 'meta/generated/rule_catalog.json', guard_id, 'missing')))
            continue
        actual_item = actual_guards[guard_id]
        for field_name in ('fingerprint', 'consumers', 'tests'):
            if actual_item.get(field_name) != expected[guard_id][field_name]:
                issues.append(runtime.make_issue(
                    'DTBO-09',
                    'rule_catalog.json guard 条目 %s 漂移：%s' % (
                        guard_id, field_name),
                    check_id='DTBO-09', reason='guard_not_in_catalog',
                    file='meta/generated/rule_catalog.json', object=guard_id,
                    field=field_name,
                    fix_hint='执行 python -m meta.tools.rule_catalog --write 重生编目',
                    owner='platform-governance', spec_ref=SPEC_REF,
                    baseline_key=_baseline_key(
                        'DTBO-09', 'meta/generated/rule_catalog.json',
                        guard_id, field_name)))
    for guard_id in sorted(set(actual_guards) - set(expected)):
        issues.append(runtime.make_issue(
            'DTBO-09',
            'rule_catalog.json 存在未声明的 guard 条目：%s' % guard_id,
            check_id='DTBO-09', reason='guard_not_in_catalog',
            file='meta/generated/rule_catalog.json', object=guard_id,
            field='rules',
            fix_hint='执行 python -m meta.tools.rule_catalog --write 重生编目',
            owner='platform-governance', spec_ref=SPEC_REF,
            baseline_key=_baseline_key(
                'DTBO-09', 'meta/generated/rule_catalog.json', guard_id, 'extra')))
    return issues


def _check_dtbo09(root: Path, index: SchemaIndex, cfg: Dict[str, Any],
                  today: _dt.date, strict: bool, base: str = 'HEAD') -> List[Dict[str, Any]]:
    """DTBO-09：validation_guards handler 可解析 / 编目同步 / guard 模块进基线（只减）。"""
    del today
    issues: List[Dict[str, Any]] = []
    declared: List[Dict[str, Any]] = []
    for record in index.all():
        raw = record.get('raw') if isinstance(record, dict) else None
        if not isinstance(raw, dict):
            continue
        object_id = str(raw.get('id') or record.get('object_id') or '')
        items = raw.get('validation_guards')
        if not isinstance(items, list):
            continue
        schema_rel = str(record.get('label') or (
            'meta/schemas/%s' % record.get('filename')))
        for position, item in enumerate(items):
            if not isinstance(item, dict):
                continue
            slug = str(item.get('id') or '').strip()
            declared.append({
                'object_id': object_id,
                'schema': schema_rel,
                'index': position,
                'slug': slug,
                'full_id': ('%s:guard:%s' % (object_id, slug)) if slug else '',
                'handler': str(item.get('handler') or '').strip(),
            })

    handler_modules: set = set()
    declared_slugs: Dict[str, set] = {}
    for entry in declared:
        ok, module = resolve_guard_handler(root, entry['handler'])
        if not ok:
            issues.append(runtime.make_issue(
                'DTBO-09',
                'validation_guards 条目 handler 无法解析：%s（%s）' % (
                    entry['handler'] or '<empty>',
                    entry['full_id'] or entry['schema']),
                check_id='DTBO-09', reason='validation_guard_unresolved',
                file=entry['schema'],
                object=entry['full_id'] or entry['object_id'],
                field='validation_guards[%d].handler' % entry['index'],
                fix_hint='handler 必须形如 module:callable 且解析到现有函数/拦截器方法',
                owner='platform-governance', spec_ref=SPEC_REF,
                baseline_key=_baseline_key(
                    'DTBO-09', entry['schema'],
                    entry['full_id'] or entry['schema'], 'handler')))
            continue
        handler_modules.add(module)
        declared_slugs.setdefault(module, set()).add(entry['slug'])

    issues.extend(_catalog_guard_issues(root, declared))

    modules = scan_guard_modules(root)
    baseline = _exempted_objects(cfg, 'modules_baseline', section='guards')
    matched: set = set()
    for rel in modules:
        module_name = rel[:-3].replace('/', '.')
        in_baseline = rel in baseline
        registered = module_name in handler_modules
        if in_baseline:
            matched.add(rel)
        if not in_baseline and not registered:
            issues.append(runtime.make_issue(
                'DTBO-09',
                '%s 为 guard/interceptor 模块，未在 validation_guards 登记且未进 guards.modules_baseline' % rel,
                check_id='DTBO-09', reason='guard_module_unregistered',
                file=rel, object=rel, field='guards.modules_baseline',
                fix_hint='在对象 YAML validation_guards 登记守卫不变量，或登记 guards.modules_baseline（带审批字段，只减不增）',
                owner='platform-governance', spec_ref=SPEC_REF,
                baseline_key=_baseline_key(
                    'DTBO-09', rel, rel, 'guard_module_unregistered')))
            continue
        if in_baseline:
            continue
        for constant_name, constant_value in _rule_constants(root / rel):
            candidates = _constant_candidates(constant_value)
            if candidates & declared_slugs.get(module_name, set()):
                continue
            issues.append(runtime.make_issue(
                'DTBO-09',
                '%s 模块级规则常量 %s 未映射到 validation_guards 条目' % (
                    rel, constant_name),
                check_id='DTBO-09', reason='guard_module_unregistered',
                file=rel, object=rel, field=constant_name,
                fix_hint='在对象 YAML validation_guards 登记对应 slug/handler，或将该模块登记 guards.modules_baseline',
                owner='platform-governance', spec_ref=SPEC_REF,
                baseline_key=_baseline_key(
                    'DTBO-09', rel, module_name, 'const:' + constant_name)))

    issues.extend(_stale_exemption_issues(
        'DTBO-09', cfg, 'modules_baseline', matched,
        strict=strict, section='guards'))
    issues.extend(_config_baseline_growth_issues(root, base, cfg))
    return issues


def _find_field_policy_override(
        overrides: Sequence[Dict[str, Any]], object_id: str, state: str,
        field_name: str, mechanism: str) -> Optional[Dict[str, Any]]:
    """匹配 field_policies.overrides 台账条目（object + field/state 支持 '*'，allow 含机制）。"""
    for entry in overrides:
        if str(entry.get('object') or '') != object_id:
            continue
        raw_field = entry.get('field')
        fields = {str(item) for item in raw_field} if isinstance(raw_field, list) \
            else {str(raw_field)}
        if '*' not in fields and field_name not in fields:
            continue
        raw_state = entry.get('state')
        states = {str(item) for item in raw_state} if isinstance(raw_state, list) \
            else {str(raw_state)}
        if '*' not in states and state not in states:
            continue
        raw_allow = entry.get('allow')
        allow = {str(item) for item in raw_allow} if isinstance(raw_allow, list) else set()
        if mechanism in allow or '*' in allow:
            return entry
    return None


def _write_guard_private_issues(root: Path) -> List[Dict[str, Any]]:
    """DTBO-10：field_write_guard 必须委托归一模型 + FieldPolicyEngine，禁止私有状态匹配/直读 YAML。"""
    path = root / _WRITE_GUARD_REL
    if not path.is_file():
        return []
    issues: List[Dict[str, Any]] = []

    def add(message: str, field_name: str) -> None:
        issues.append(runtime.make_issue(
            'DTBO-10', message, check_id='DTBO-10',
            reason='write_guard_private_evaluator', file=_WRITE_GUARD_REL,
            object='field_write_guard', field=field_name,
            fix_hint='回退为委托 field_policy_model.normalize_field_policies + FieldPolicyEngine.matches',
            owner='platform-governance', spec_ref=SPEC_REF,
            baseline_key=_baseline_key(
                'DTBO-10', _WRITE_GUARD_REL, 'field_write_guard', field_name)))

    tree = _parse_python(path)
    if tree is None:
        return issues
    for node in ast.walk(tree):
        if (isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name == '_state_matches'):
            add('field_write_guard 仍定义私有 _state_matches（绕过 FieldPolicyEngine）',
                '_state_matches')
        elif isinstance(node, ast.Attribute) and node.attr in _WRITE_GUARD_RAW_KEYS:
            add('field_write_guard 直接访问原始 YAML 字段策略键 %r' % node.attr, node.attr)
        elif (isinstance(node, ast.Subscript)
              and isinstance(node.slice, ast.Constant)
              and node.slice.value in _WRITE_GUARD_RAW_KEYS):
            add('field_write_guard 直接下标读取原始 YAML 字段策略键 %r' % node.slice.value,
                str(node.slice.value))
        elif (isinstance(node, ast.Call)
              and isinstance(node.func, ast.Attribute) and node.func.attr == 'get'
              and node.args and isinstance(node.args[0], ast.Constant)
              and node.args[0].value in _WRITE_GUARD_RAW_KEYS):
            add('field_write_guard 直接 doc.get(%r) 读取原始字段策略' % node.args[0].value,
                str(node.args[0].value))
    imported = {str(node.module or '') for node in ast.walk(tree)
                if isinstance(node, ast.ImportFrom)}
    has_model = 'meta.core.field_policy_model' in imported
    has_engine = 'meta.services.field_policy_engine' in imported
    has_matches = any(
        isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
        and node.func.attr == 'matches' for node in ast.walk(tree))
    if not (has_model and has_engine and has_matches):
        add('field_write_guard 未委托 field_policy_model 归一模型 + FieldPolicyEngine.matches',
            'delegation')
    return issues


def _field_policy_mapping_growth_issues(root: Path, base: str,
                                        cfg: Dict[str, Any]) -> List[Dict[str, Any]]:
    """field_policies.legacy_mapping_objects 只减不增：相对 --base 新增即拒绝（初始化前无段不拦）。"""
    if not base:
        return []
    outcome = runtime.run_command(
        ['git', 'show', '%s:%s' % (base, CONFIG_REL)], root, timeout=30)
    if outcome.get('returncode') != 0:
        return []
    try:
        prior = runtime.load_yaml_text(outcome.get('stdout') or '')
    except Exception:  # noqa: BLE001 - base 配置不可解析时不阻断当前校验
        return []
    if not isinstance(prior, dict):
        return []
    prior_block = prior.get('field_policies')
    if not isinstance(prior_block, dict) or 'legacy_mapping_objects' not in prior_block:
        return []
    prior_keys = set(_exempted_objects(
        prior, 'legacy_mapping_objects', section='field_policies'))
    current_keys = set(_exempted_objects(
        cfg, 'legacy_mapping_objects', section='field_policies'))
    added = sorted(current_keys - prior_keys)
    if not added:
        return []
    return [runtime.make_issue(
        'DTBO-10',
        'field_policies.legacy_mapping_objects 只减不增：相对 %s 新增/扩大（%s）' % (
            base, ','.join(added[:10])),
        check_id='DTBO-10', reason='baseline_growth', file=CONFIG_REL,
        field='field_policies.legacy_mapping_objects', object=','.join(added[:10]),
        fix_hint='删除新增映射形态登记；新声明改为列表形态（id/fields/when/effect）',
        owner='platform-governance', spec_ref=SPEC_REF,
        baseline_key=_baseline_key(
            'DTBO-10', CONFIG_REL, 'field_policies.legacy_mapping_objects', 'growth'))]


def _check_dtbo10(root: Path, index: SchemaIndex, cfg: Dict[str, Any],
                  today: _dt.date, strict: bool, *, base: str = 'HEAD') -> List[Dict[str, Any]]:
    """DTBO-10：状态×字段策略归一一致（write_guard 委托内核 / 重叠冲突 / 列表形态登记）。"""
    del today
    from meta.core import field_policy_model

    issues: List[Dict[str, Any]] = []
    issues.extend(_write_guard_private_issues(root))
    field_cfg = cfg.get('field_policies') or {}
    overrides = [item for item in field_cfg.get('overrides') or []
                 if isinstance(item, dict)]
    legacy_mapping = _exempted_objects(
        cfg, 'legacy_mapping_objects', section='field_policies')
    matched_mapping: set = set()
    matched_overrides: set = set()
    reported: set = set()

    def add_conflict(rec: Dict[str, Any], object_id: str, state: str, field_name: str,
                     *, kind: str, mechanism: str, message: str,
                     override: Optional[Dict[str, Any]] = None) -> None:
        dedupe = (object_id, state, field_name, kind, mechanism)
        if dedupe in reported:
            return
        reported.add(dedupe)
        rel = _schema_rel(rec)
        baseline_key = _baseline_key(
            'DTBO-10', rel, object_id, '%s:%s:%s:%s' % (kind, state, field_name, mechanism))
        if override is not None:
            matched_overrides.add(object_id)
            issues.append(runtime.make_issue(
                'DTBO-10', '%s（已登记 override：%s）' % (
                    message, override.get('reason') or ''),
                severity='WARN', status='warn', check_id='DTBO-10',
                reason='field_policy_conflict', kind=kind, override_hit=True,
                override_allow=override.get('allow'),
                override_reason=override.get('reason') or '',
                override_expires_on=str(override.get('expires_on') or ''),
                file=rel, object=object_id, field=field_name,
                fix_hint='确认 override 台账仍准确；声明收敛后删除该台账条目',
                owner='platform-governance', spec_ref=SPEC_REF,
                baseline_key=baseline_key))
        else:
            issues.append(runtime.make_issue(
                'DTBO-10', message, check_id='DTBO-10',
                reason='field_policy_conflict', kind=kind, file=rel,
                object=object_id, field=field_name,
                fix_hint=(
                    '收敛声明使同状态同字段口径一致；确属故意差异登记 '
                    'field_policies.overrides（带审批字段）'),
                owner='platform-governance', spec_ref=SPEC_REF,
                baseline_key=baseline_key))

    raw_by_id = {str(rec.get('object_id') or ''): rec.get('raw') or {}
                 for rec in index.all()}
    for rec in index.all():
        raw = rec.get('raw') or {}
        if not isinstance(raw, dict):
            continue
        object_id = str(rec.get('object_id') or raw.get('id') or '')
        rel = _schema_rel(rec)
        sfp = raw.get('state_field_policies')
        fp = raw.get('field_policies')
        ff = raw.get('field_freezes')
        has_sfp = isinstance(sfp, dict) and bool(sfp)
        has_fp = (isinstance(fp, dict) and bool(fp)) or (isinstance(fp, list) and bool(fp))
        has_ff = isinstance(ff, list) and bool(ff)
        if isinstance(fp, dict) and fp:
            if object_id in legacy_mapping:
                matched_mapping.add(object_id)
            else:
                issues.append(runtime.make_issue(
                    'DTBO-10',
                    '%s 使用 field_policies 映射形态（仅存量兼容），新声明必须用列表形态' % object_id,
                    check_id='DTBO-10', reason='mapping_form_new', file=rel,
                    object=object_id, field='field_policies',
                    fix_hint='迁移为列表形态（id/fields/when/effect），或登记 field_policies.legacy_mapping_objects（只减不增）',
                    owner='platform-governance', spec_ref=SPEC_REF,
                    baseline_key=_baseline_key(
                        'DTBO-10', rel, object_id, 'mapping_form_new')))
        if not (has_sfp or has_fp or has_ff):
            continue
        try:
            policy_set = field_policy_model.normalize_field_policies(
                raw, include_field_freezes=True)
        except ValueError as exc:
            issues.append(runtime.make_issue(
                'DTBO-10', '%s 字段策略声明无法归一：%s' % (object_id, exc),
                check_id='DTBO-10', reason='field_policy_conflict',
                kind='invalid_declaration', file=rel, object=object_id,
                field='field_policies',
                fix_hint='按列表形态（id/fields/when/effect）修正声明',
                owner='platform-governance', spec_ref=SPEC_REF,
                baseline_key=_baseline_key(
                    'DTBO-10', rel, object_id, 'invalid_declaration')))
            continue
        states_declared = set(contract.declared_state_codes(raw))
        # 行对象（parent_object）的 when.state 可由父对象状态机注入（如计划行冻结按父订单状态求值）
        parent_raw = raw_by_id.get(str(raw.get('parent_object') or ''))
        allowed_states = set(states_declared)
        if isinstance(parent_raw, dict):
            allowed_states |= set(contract.declared_state_codes(parent_raw))
        all_fields = [str(item.get('id')) for item in raw.get('fields') or []
                      if isinstance(item, dict) and item.get('id')]
        explicit_states = set(allowed_states)
        for entry in policy_set.entries:
            for state in entry.when_states:
                if state != 'all':
                    explicit_states.add(state)
        # state -> mechanism -> {'restrict': set, 'allow': set}
        state_map: Dict[str, Dict[str, Dict[str, set]]] = {}
        for entry in policy_set.entries:
            if not entry.when_states:
                continue
            target_states = (
                sorted(explicit_states) if 'all' in entry.when_states
                else [str(state) for state in entry.when_states])
            for state in target_states:
                if state != 'all' and allowed_states and state not in allowed_states:
                    issues.append(runtime.make_issue(
                        'DTBO-10',
                        '%s 的字段策略 %s 引用未在 states 声明的状态 %s' % (
                            object_id, entry.rule_key or entry.policy_id, state),
                        check_id='DTBO-10', reason='unknown_state', file=rel,
                        object=object_id, field=entry.policy_id or entry.rule_key,
                        fix_hint='将 when.state 改为对象 states 已声明的状态（或补齐 states 目录）',
                        owner='platform-governance', spec_ref=SPEC_REF,
                        baseline_key=_baseline_key(
                            'DTBO-10', rel, object_id,
                            'unknown_state:%s:%s' % (
                                entry.rule_key or entry.policy_id, state))))
                mechanism = entry.source_mechanism or 'field_policies'
                bucket = state_map.setdefault(state, {}).setdefault(
                    mechanism, {'restrict': set(), 'allow': set()})
                if entry.freeze_all:
                    bucket['restrict'].update(set(all_fields) - set(entry.except_fields))
                    bucket['allow'].update(str(item) for item in entry.except_fields)
                elif entry.effect in _RESTRICTING_EFFECTS:
                    bucket['restrict'].update(str(item) for item in entry.fields)
                elif entry.effect == 'editable':
                    bucket['allow'].update(str(item) for item in entry.fields)
        for state in sorted(state_map):
            mech_map = state_map[state]
            for mechanism in sorted(mech_map):
                for field_name in sorted(mech_map[mechanism]['restrict']):
                    for allow_mech in sorted(mech_map):
                        if field_name not in mech_map[allow_mech]['allow']:
                            continue
                        override = _find_field_policy_override(
                            overrides, object_id, state, field_name, allow_mech)
                        add_conflict(
                            rec, object_id, state, field_name,
                            kind='readonly_vs_allowing', mechanism=allow_mech,
                            message=(
                                '%s 状态 %s 字段 %s 被 %s 限制，却同时被 %s 放行'
                                '（editable / freeze_all_except.except 白名单）' % (
                                    object_id, state, field_name, mechanism, allow_mech)),
                            override=override)
            mechanisms = [name for name in sorted(mech_map)
                          if mech_map[name]['restrict'] or mech_map[name]['allow']]
            for index in range(len(mechanisms)):
                for other in range(index + 1, len(mechanisms)):
                    m1, m2 = mechanisms[index], mechanisms[other]
                    r1, r2 = mech_map[m1]['restrict'], mech_map[m2]['restrict']
                    for field_name in sorted(r1 - r2):
                        override = _find_field_policy_override(
                            overrides, object_id, state, field_name, m2)
                        add_conflict(
                            rec, object_id, state, field_name,
                            kind='restricted_set_mismatch', mechanism=m2,
                            message=(
                                '%s 状态 %s 字段 %s 被 %s 限制，但 %s 未限制'
                                '（同状态受限字段集合不一致）' % (
                                    object_id, state, field_name, m1, m2)),
                            override=override)
                    for field_name in sorted(r2 - r1):
                        override = _find_field_policy_override(
                            overrides, object_id, state, field_name, m1)
                        add_conflict(
                            rec, object_id, state, field_name,
                            kind='restricted_set_mismatch', mechanism=m1,
                            message=(
                                '%s 状态 %s 字段 %s 被 %s 限制，但 %s 未限制'
                                '（同状态受限字段集合不一致）' % (
                                    object_id, state, field_name, m2, m1)),
                            override=override)
    issues.extend(_stale_exemption_issues(
        'DTBO-10', cfg, 'legacy_mapping_objects', matched_mapping,
        strict=strict, section='field_policies'))
    issues.extend(_stale_exemption_issues(
        'DTBO-10', cfg, 'overrides', matched_overrides,
        strict=strict, section='field_policies'))
    issues.extend(_field_policy_mapping_growth_issues(root, base, cfg))
    return issues


def _count_default_rules(index: SchemaIndex) -> int:
    """统计口径：schema 顶层 rules: 段内 type=default 条目数（排除 ui.actions 假阳性）。"""
    count = 0
    for rec in index.all():
        rules = rec['raw'].get('rules')
        if not isinstance(rules, list):
            continue
        for rule in rules:
            if isinstance(rule, dict) and str(rule.get('type') or '') == 'default':
                count += 1
    return count


def _check_dtbo17(root: Path, index: SchemaIndex, cfg: Dict[str, Any],
                  today: _dt.date, strict: bool) -> List[Dict[str, Any]]:
    """DTBO-17：DEFAULT 规则采用率棘轮（min_count 只增不减，方向与 baselines 相反）。"""
    del root, today, strict
    issues: List[Dict[str, Any]] = []
    block = cfg.get('default_rules')
    if not isinstance(block, dict):
        issues.append(runtime.make_issue(
            'DTBO-17', '缺少 default_rules 配置段（min_count/target）', check_id='DTBO-17',
            file=CONFIG_REL, field='default_rules',
            fix_hint='在 %s 增加 default_rules: {min_count: N, target: M}' % CONFIG_REL,
            owner='platform-governance', spec_ref=SPEC_REF, config_fatal=True))
        return issues
    min_count = block.get('min_count')
    target = block.get('target')
    problems = []
    if not isinstance(min_count, int) or isinstance(min_count, bool) or min_count < 0:
        problems.append('min_count 必须是非负整数')
    if not isinstance(target, int) or isinstance(target, bool) or target < 0:
        problems.append('target 必须是非负整数')
    if (isinstance(min_count, int) and not isinstance(min_count, bool)
            and isinstance(target, int) and not isinstance(target, bool)
            and target < min_count):
        problems.append('target 不得小于 min_count')
    if problems:
        issues.append(runtime.make_issue(
            'DTBO-17', 'default_rules 配置非法：%s' % '；'.join(problems),
            check_id='DTBO-17', file=CONFIG_REL, field='default_rules',
            fix_hint='修正 default_rules.min_count / target（整数，target >= min_count）',
            owner='platform-governance', spec_ref=SPEC_REF, config_fatal=True))
        return issues
    count = _count_default_rules(index)
    if count < min_count:
        issues.append(runtime.make_issue(
            'DTBO-17',
            'rules[type=default] 采用率回退：现有 %d 条 < min_count=%d（棘轮只增不减）' % (
                count, min_count),
            check_id='DTBO-17', file='meta/schemas', field='rules[type=default]',
            reason='default_rules_count',
            fix_hint='恢复被删除的 type: default 规则，或随迁移批次附迁移证据后上调 min_count',
            owner='platform-governance', spec_ref=SPEC_REF,
            baseline_key=_baseline_key(
                'DTBO-17', 'meta/schemas', '-', 'default_rules_count')))
    return issues


_CONSERVATION_CHAIN_OPS = frozenset({'>=', '=='})
_CONSERVATION_CHAIN_SCOPES = frozenset({'line', 'header'})
_CONSERVATION_CHAIN_KEYS = frozenset({'chain', 'op', 'scope', 'handler_ref'})
_CONSERVATION_SEGMENT_RE = re.compile(
    r'^[A-Za-z_][A-Za-z0-9_]*\.[A-Za-z_][A-Za-z0-9_]*$')


def _check_dtbo14(root: Path, index: SchemaIndex, cfg: Dict[str, Any],
                  today: _dt.date, strict: bool) -> List[Dict[str, Any]]:
    """DTBO-14：validation_guards.conservation_chain 注记一致性（只读静态核对）。"""
    del cfg, today, strict
    issues: List[Dict[str, Any]] = []
    for record in index.all():
        raw = record.get('raw') if isinstance(record, dict) else None
        if not isinstance(raw, dict):
            continue
        items = raw.get('validation_guards')
        if not isinstance(items, list):
            continue
        object_id = str(raw.get('id') or record.get('object_id') or '')
        schema_rel = 'meta/schemas/%s' % record.get('filename')
        for position, item in enumerate(items):
            if not isinstance(item, dict) or 'conservation_chain' not in item:
                continue
            guard_id = str(item.get('id') or '').strip()
            guard_handler = str(item.get('handler') or '').strip()
            field = 'validation_guards[%d].conservation_chain' % position
            obj = ('%s:guard:%s' % (object_id, guard_id)) if guard_id else object_id

            def add(reason: str, message: str, sub: str = '') -> None:
                issues.append(runtime.make_issue(
                    'DTBO-14', message, check_id='DTBO-14', reason=reason,
                    file=schema_rel, object=obj,
                    field=field + ('.' + sub if sub else ''),
                    fix_hint='按 spec §13.13.3 注记 schema 修正（chain 2–4 段 bo.field / '
                             'op ∈ >=,== / scope ∈ line,header / handler_ref 可解析）',
                    owner='platform-governance', spec_ref=SPEC_REF,
                    baseline_key=_baseline_key('DTBO-14', schema_rel, obj, reason)))

            if not guard_id or not guard_handler:
                add('conservation_chain_guard_missing',
                    'conservation_chain 必须挂在 id/handler 非空的 validation_guards 条目上（%s）'
                    % schema_rel)
            block = item.get('conservation_chain')
            if not isinstance(block, dict):
                add('conservation_chain_invalid',
                    'conservation_chain 必须是映射（%s）' % obj)
                continue
            unknown = sorted(str(key) for key in block
                             if str(key) not in _CONSERVATION_CHAIN_KEYS)
            if unknown:
                add('conservation_chain_invalid',
                    'conservation_chain 含未知键 %s（%s）' % (','.join(unknown), obj))
            chain = block.get('chain')
            if not isinstance(chain, list) or not (2 <= len(chain) <= 4):
                add('conservation_chain_invalid',
                    'conservation_chain.chain 必须是 2–4 段列表（%s）' % obj, 'chain')
                chain = None
            elif any(not isinstance(seg, str)
                     or not _CONSERVATION_SEGMENT_RE.match(seg.strip())
                     for seg in chain):
                add('conservation_chain_invalid',
                    'conservation_chain.chain 每段必须形如 bo.field（%s）' % obj, 'chain')
                chain = None
            elif len({seg.strip() for seg in chain}) != len(chain):
                add('conservation_chain_invalid',
                    'conservation_chain.chain 不得含重复段（%s）' % obj, 'chain')
                chain = None
            if chain is not None:
                for seg in chain:
                    bo_id, _, field_id = seg.strip().partition('.')
                    target = index.get(bo_id)
                    if target is None:
                        add('conservation_chain_segment_unresolved',
                            'conservation_chain.chain 段 %s 的 BO 不存在（%s）' % (seg, obj),
                            'chain')
                        continue
                    fields = target.get('fields') or {}
                    if field_id not in fields:
                        add('conservation_chain_segment_unresolved',
                            'conservation_chain.chain 段 %s 的字段不存在（%s）' % (seg, obj),
                            'chain')
            op = block.get('op')
            if op not in _CONSERVATION_CHAIN_OPS:
                add('conservation_chain_op_invalid',
                    'conservation_chain.op 非法 %r（仅允许 %s，>= 为递减链）（%s）' % (
                        op, '/'.join(sorted(_CONSERVATION_CHAIN_OPS)), obj), 'op')
            scope = block.get('scope')
            if scope not in _CONSERVATION_CHAIN_SCOPES:
                add('conservation_chain_scope_invalid',
                    'conservation_chain.scope 非法 %r（允许 %s）（%s）' % (
                        scope, '/'.join(sorted(_CONSERVATION_CHAIN_SCOPES)), obj), 'scope')
            handler_ref = block.get('handler_ref')
            if not isinstance(handler_ref, str) or not handler_ref.strip():
                add('conservation_chain_handler_unresolved',
                    'conservation_chain.handler_ref 缺失（%s）' % obj, 'handler_ref')
            else:
                ok, _module = resolve_guard_handler(root, handler_ref)
                if not ok:
                    add('conservation_chain_handler_unresolved',
                        'conservation_chain.handler_ref 无法解析：%s（%s）' % (
                            handler_ref, obj), 'handler_ref')
    return issues


def _platform_python_blocks(root: Path) -> Optional[List[str]]:
    """[DTBO-13] 静态解析 bo_action_registrations.py 中的字面量 register 块。"""
    path = root / PLATFORM_PY_REL
    if not path.exists():
        return None
    try:
        tree = ast.parse(path.read_text(encoding='utf-8'))
    except (OSError, SyntaxError):
        return None
    ids: List[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if not (isinstance(func, ast.Attribute) and func.attr == 'register'):
            continue
        if not node.args:
            continue
        first = node.args[0]
        if isinstance(first, ast.Constant) and isinstance(first.value, str):
            ids.append(first.value)
    return ids


def _platform_block_whitelist(root: Path) -> List[str]:
    baselines = load_baselines(root, _BASELINE_SPEC)
    entries = baselines.get(PLATFORM_BLOCK_SEGMENT) or []
    keys: List[str] = []
    for entry in entries:
        if isinstance(entry, dict):
            key = str(entry.get('key') or '').strip()
            if key:
                keys.append(key)
    return keys


def _dummy_platform_handler(*_args, **_kwargs):
    return None


class _RegistryRecorder:
    """[DTBO-13] 最小注册表替身：捕获 register_all_bo_actions 实际注册的 action_id。"""

    def __init__(self) -> None:
        self.calls: Dict[str, Dict[str, Any]] = {}

    def register(self, action_id, handler=None, **kwargs):
        self.calls[str(action_id)] = kwargs
        return self

    def list_ids(self) -> List[str]:
        return list(self.calls)

    def list_all(self) -> List[Any]:
        return []


def _check_dtbo13(root, index, cfg, today, strict):
    """DTBO-13：组合根平台级 Action 声明化（platform_actions.yaml 唯一声明源 + 白名单只减不增）。"""
    del index, cfg, today
    issues: List[Dict[str, Any]] = []

    def add(reason: str, message: str, *, obj: str = '', field: str = '',
            file_rel: str = PLATFORM_ACTIONS_REL, severity: str = 'ERROR') -> None:
        issues.append(runtime.make_issue(
            'DTBO-13', message, check_id='DTBO-13', reason=reason,
            severity=severity, file=file_rel, object=obj, field=field,
            fix_hint='按 spec §13.13.2 DTBO-13 修正（键集复用 ALLOWED_ITEM_KEYS，'
                     '四要件经 bo_action_contract 校验，Python 注册块只减不增）',
            owner='platform-governance', spec_ref=SPEC_REF))

    from meta.core.action_runtime_loader import (
        PLATFORM_ACTIONS_PATH, DeclarationError, load_declarations,
        load_platform_declarations)
    from meta.core.bo_action_contract import validate_action_meta
    from meta.core.bo_action_registry import BusinessActionMeta

    platform_declarations = []
    platform_invalid = False
    try:
        platform_declarations = load_platform_declarations(root / PLATFORM_ACTIONS_REL)
    except DeclarationError as exc:
        platform_invalid = True
        add('platform_actions_invalid', 'platform_actions.yaml 声明非法：%s' % exc)
    if not platform_declarations and not platform_invalid:
        add('platform_actions_empty',
            'platform_actions.yaml 未声明任何动作（DTBO-13 要求平台动作声明化）')

    schema_declarations = []
    try:
        schema_declarations = load_declarations(root / 'meta' / 'schemas')
    except DeclarationError as exc:
        add('schema_actions_invalid', 'schema action_runtime 声明非法：%s' % exc,
            file_rel='meta/schemas')

    schema_ids = {d.action_ref for d in schema_declarations}
    platform_ids = set()
    for declaration in platform_declarations:
        aid = declaration.action_ref
        platform_ids.add(aid)
        if aid in schema_ids:
            add('platform_action_duplicate',
                '动作 %s 同时声明于 platform_actions.yaml 与 schema action_runtime' % aid,
                obj=aid, field='action_ref')
        if declaration.handler_ref:
            ok, _module = resolve_guard_handler(root, declaration.handler_ref)
            if not ok:
                add('platform_action_handler_unresolved',
                    '动作 %s 的 handler 无法解析：%s' % (aid, declaration.handler_ref),
                    obj=aid, field='handler')
        elif not declaration.is_service:
            add('platform_action_handler_missing',
                '动作 %s 缺少 handler（平台声明必须显式绑定 handler 或 service）' % aid,
                obj=aid, field='handler')
        try:
            meta = BusinessActionMeta(
                action_id=aid,
                handler=_dummy_platform_handler,
                object_type=declaration.object_type,
                **declaration.kwargs)
        except TypeError as exc:
            add('platform_action_contract_invalid',
                '动作 %s 声明字段不满足注册契约：%s' % (aid, exc), obj=aid)
            continue
        problems = validate_action_meta(meta)
        if problems:
            add('platform_action_contract_invalid',
                '动作 %s 契约校验失败：%s' % (aid, '；'.join(problems)), obj=aid)

    python_ids = _platform_python_blocks(root)
    if python_ids is None:
        add('platform_action_source_missing',
            '无法解析 Python 注册源：%s' % PLATFORM_PY_REL,
            file_rel=PLATFORM_PY_REL)
        python_ids = []
    whitelist = set(_platform_block_whitelist(root))
    for aid in python_ids:
        if aid in platform_ids or aid in schema_ids:
            add('platform_action_python_block_shadowing',
                'Python 注册块 %s 与声明重复（注册顺序上 Python 块会覆盖声明）' % aid,
                obj=aid, field='registry.register', file_rel=PLATFORM_PY_REL)
        if aid not in whitelist:
            add('platform_action_python_block_undeclared',
                'Python 注册块 %s 未登记在 %s 基线（DTBO-13 只减不增）' % (
                    aid, PLATFORM_BLOCK_SEGMENT),
                obj=aid, field='registry.register', file_rel=PLATFORM_PY_REL)
    for aid in sorted(whitelist - set(python_ids)):
        add('platform_action_python_block_stale',
            '%s 基线条目 %s 已无对应 Python 注册块（应删除基线项）' % (
                PLATFORM_BLOCK_SEGMENT, aid),
            obj=aid, file_rel=PLATFORM_PY_REL,
            severity='ERROR' if strict else 'WARN')

    # 真实仓库：验证声明源全部真实注册（防注册顺序/声明被静默跳过）。
    # 临时夹具目录不执行服务层导入，仅做上述静态校验。
    if (root / PLATFORM_ACTIONS_REL).resolve() == PLATFORM_ACTIONS_PATH.resolve():
        try:
            from meta.services.bo_action_registrations import register_all_bo_actions
            recorder = _RegistryRecorder()
            register_all_bo_actions(recorder)
            registered = set(recorder.calls)
        except Exception as exc:  # noqa: BLE001 - 注册失败即门禁失败
            add('platform_action_registry_broken',
                'register_all_bo_actions 执行失败：%s' % exc)
        else:
            declared = platform_ids | schema_ids | set(python_ids)
            for aid in sorted(declared - registered):
                add('platform_action_registry_missing',
                    '声明动作 %s 未出现在注册表（register_all_bo_actions 漏注册）' % aid,
                    obj=aid)
    return issues


_CHECKERS = {
    'DTBO-01': _check_dtbo01,
    'DTBO-02': _check_dtbo02,
    'DTBO-03': _check_dtbo03,
    'DTBO-04': _check_dtbo04,
    'DTBO-05': _check_dtbo05,
    'DTBO-06': _check_dtbo06,
    'DTBO-07': _check_dtbo07,
    'DTBO-08': _check_dtbo08,
    'DTBO-09': _check_dtbo09,
    'DTBO-10': _check_dtbo10,
    'DTBO-11': _check_dtbo11,
    'DTBO-12': _check_dtbo12,
    'DTBO-13': _check_dtbo13,
    'DTBO-14': _check_dtbo14,
    'DTBO-17': _check_dtbo17,
}


def run_gate(
        root: Path,
        *,
        changed_only: bool = False,
        base: str = 'HEAD',
        checks: Optional[Sequence[str]] = None,
        strict: bool = False,
        today: Optional[_dt.date] = None,
) -> Dict[str, Any]:
    today = today or _dt.date.today()
    root = Path(root)
    cfg, config_issues = _load_config(root, today)
    index = SchemaIndex(root)
    explicit = [str(item).strip() for item in (checks or []) if str(item).strip()]
    unknown = [item for item in explicit if item not in RULES]
    if unknown:
        raise ValueError('未知检查 ID: %s（允许 %s）' % (','.join(unknown), ','.join(RULES)))
    selected = explicit or list(RULES)
    baselines = load_baselines(root, _BASELINE_SPEC)
    entries_by_seg = {segment: list(baselines.get(segment) or []) for segment in RULES}
    matched_by_seg: Dict[str, set] = {segment: set() for segment in RULES}

    changed = runtime.changed_files(root, base) if changed_only else None
    checks_report: Dict[str, Dict[str, Any]] = {}
    all_issues: List[Dict[str, Any]] = []
    extra_issues: List[Dict[str, Any]] = list(config_issues)
    extra_issues.extend(baseline_meta_issues(baselines, spec=_BASELINE_SPEC, today=today))
    growth_issues, growth_status = baseline_growth_issues(
        root, _BASELINE_SPEC, base, baselines, today=today)
    extra_issues.extend(growth_issues)
    stale_issues: List[Dict[str, Any]] = []
    skipped_checks: List[str] = []
    not_run_checks: List[str] = []

    for rule_id in selected:
        if rule_id not in IMPLEMENTED or rule_id not in _CHECKERS:
            batch = DEFERRED_BATCH.get(rule_id, '后续批次')
            reason = '规则尚未实现（计划批次 %s）' % batch
            if explicit:
                checks_report[rule_id] = {
                    'status': 'not_run', 'errors': 0, 'warnings': 0, 'baselines': 0,
                    'reason': reason}
                not_run_checks.append(rule_id)
            else:
                checks_report[rule_id] = {
                    'status': 'skipped', 'errors': 0, 'warnings': 0, 'baselines': 0,
                    'reason': reason}
                skipped_checks.append(rule_id)
            continue
        if rule_id == 'DTBO-09':
            raw_issues = _check_dtbo09(root, index, cfg, today, strict, base=base)
        elif rule_id == 'DTBO-10':
            raw_issues = _check_dtbo10(root, index, cfg, today, strict, base=base)
        else:
            raw_issues = _CHECKERS[rule_id](root, index, cfg, today, strict)
        if changed_only:
            raw_issues = runtime.filter_changed(raw_issues, changed)
        flagged, matched = apply_baseline(raw_issues, entries_by_seg.get(rule_id, []))
        matched_by_seg[rule_id].update(matched)
        all_issues.extend(flagged)
        non_baseline = [item for item in flagged if not item.get('baseline_hit')]
        errors = sum(1 for item in non_baseline if item.get('severity') == 'ERROR')
        warnings = sum(1 for item in non_baseline if item.get('severity') == 'WARN')
        baselines_hit = sum(1 for item in flagged if item.get('baseline_hit'))
        checks_report[rule_id] = {
            'status': 'fail' if errors else 'pass',
            'errors': errors, 'warnings': warnings, 'baselines': baselines_hit,
        }
        stale_issues.extend(stale_baseline_issues(
            entries_by_seg.get(rule_id, []), matched_by_seg.get(rule_id, set()),
            spec=_BASELINE_SPEC, segment=rule_id, strict=strict))
    extra_issues.extend(stale_issues)
    all_issues_for_count = list(all_issues) + list(extra_issues)
    errors_total = sum(1 for item in all_issues_for_count
                       if item.get('severity') == 'ERROR' and not item.get('baseline_hit'))
    warnings_total = sum(1 for item in all_issues_for_count
                         if item.get('severity') == 'WARN' and not item.get('baseline_hit'))
    baselines_total = sum(1 for item in all_issues if item.get('baseline_hit'))
    stale_total = len(stale_issues)
    strict_blocked = bool(strict and skipped_checks)
    ok = (errors_total == 0) and (not not_run_checks) and (not strict_blocked)
    return {
        'version': runtime.CONTRACT_VERSION,
        'tool': 'domain_tx_bo_gate',
        'ok': ok,
        'root': str(root),
        'strict': bool(strict),
        'changed_only': bool(changed_only),
        'checks': checks_report,
        'issues': all_issues_for_count,
        'summary': {
            'errors': errors_total,
            'warnings': warnings_total,
            'baselines': baselines_total,
            'stale': stale_total,
            'skipped': len(skipped_checks) + len(not_run_checks),
        },
        'strict_blocked': strict_blocked,
        'skipped_checks': skipped_checks + not_run_checks,
        'evaluation_scope': {
            'selected_rules': selected,
            'implemented_rules': sorted(IMPLEMENTED),
            'objects_indexed': len(index.all()),
            'base': base,
            'base_check': growth_status.get('status'),
        },
    }


def _print_report(report: Dict[str, Any]) -> None:
    mark = 'OK' if report.get('ok') else 'FAIL'
    print('[%s] %s' % (mark, report.get('tool')))
    for rule_id, check in (report.get('checks') or {}).items():
        line = '  [%s] %s' % (str(check.get('status')).upper(), rule_id)
        if check.get('reason'):
            line += ' (%s)' % check['reason']
        elif check.get('status') != 'pass':
            line += ' errors=%d warnings=%d' % (
                check.get('errors', 0), check.get('warnings', 0))
        print(line)
    for issue in report.get('issues') or []:
        if issue.get('baseline_hit') or issue.get('severity') == 'INFO':
            continue
        print('    - [%s] %s: %s | fix: %s' % (
            issue.get('rule_id'), issue.get('file') or '-',
            issue.get('message'), issue.get('fix_hint')))


def _emit_baseline(report: Dict[str, Any], today: _dt.date) -> str:
    """输出可粘贴到基线文件的草稿（仅当前未命中基线的违规）。"""
    entries: Dict[str, List[Dict[str, Any]]] = {rule_id: [] for rule_id in RULES}
    for issue in report.get('issues') or []:
        if issue.get('baseline_hit') or issue.get('severity') != 'ERROR':
            continue
        if issue.get('check_id') == 'BASELINE':
            continue
        rule_id = str(issue.get('rule_id') or '')
        if rule_id not in entries:
            continue
        entries[rule_id].append({
            'key': issue.get('baseline_key') or '',
            'owner': issue.get('owner') or 'platform-governance',
            'reason': issue.get('message') or '',
            'expires_on': (today + _dt.timedelta(days=90)).isoformat(),
            'approved_by': 'pending-human-review',
            'decision_ref': 'pending-human-review',
        })
    lines = ['# 领域事务/业务流程级 BO 层历史冻结基线（DTBO）草稿', 'version: 1']
    for rule_id in RULES:
        if entries[rule_id]:
            lines.append('%s:' % rule_id)
            for entry in entries[rule_id]:
                lines.append('  - key: %s' % json.dumps(entry['key'], ensure_ascii=False))
                for key in ('owner', 'reason', 'expires_on', 'approved_by', 'decision_ref'):
                    lines.append('    %s: %s' % (key, entry[key]))
        else:
            lines.append('%s: []' % rule_id)
    return '\n'.join(lines) + '\n'


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='领域事务/业务流程级 BO 层单一事实门禁（DTBO）')
    parser.add_argument('--root', default='')
    parser.add_argument('--changed-only', action='store_true')
    parser.add_argument('--base', default='HEAD')
    parser.add_argument('--check', default='', help='逗号分隔检查 ID（%s）' % ','.join(RULES))
    parser.add_argument('--strict', action='store_true')
    parser.add_argument('--json', nargs='?', const='-', default='')
    parser.add_argument('--emit-baseline', action='store_true')
    args = parser.parse_args(argv)
    checks = [item.strip() for item in args.check.split(',') if item.strip()] or None
    root = Path(args.root).resolve() if args.root else runtime.default_root()
    try:
        report = run_gate(root, changed_only=args.changed_only, base=args.base,
                          checks=checks, strict=args.strict)
    except Exception as exc:  # noqa: BLE001 - 配置/运行异常固定 exit 2
        print('domain_tx_bo_gate 运行异常: %s' % exc, file=sys.stderr)
        return 2
    if args.emit_baseline:
        print(_emit_baseline(report, _dt.date.today()))
        return 0
    if args.json:
        runtime.emit_report(report, args.json)
    else:
        _print_report(report)
    config_fatal = any(
        issue.get('config_fatal')
        or issue.get('rule_id') in _CONFIG_FATAL_RULE_IDS
        for issue in report.get('issues', []))
    if config_fatal:
        # §12.2：未知顶层键 / 豁免与基线缺审批字段属于配置错误 → exit 2
        return 2
    return runtime.report_exit_code(report)


if __name__ == '__main__':
    sys.exit(main())
