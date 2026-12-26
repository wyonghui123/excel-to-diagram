# -*- coding: utf-8 -*-
"""PTOM 平台任务/案例/工作流对象层单一事实门禁（M0）。

规则来源：docs/specs/spec-platform-task-case-workflow-model-2026-12-24.md
§10（元数据驱动）/ §11（对象结构契约 OC-01..OC-10）/ §12（WBS M0）。
约束：只读代码/schema/配置；不联网、不写库、不新增 schema 键、不产生生成物。
"""
from __future__ import annotations

import argparse
import ast
import datetime as _dt
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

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

SPEC_REF = 'docs/specs/spec-platform-task-case-workflow-model-2026-12-24.md'
CONFIG_REL = 'meta/config/ptom_governance.yaml'
BASELINE_REL = 'meta/config/ptom_baselines.yaml'

RULES: Tuple[str, ...] = (
    'PTOM-01', 'PTOM-02', 'PTOM-03', 'PTOM-04', 'PTOM-05', 'PTOM-06',
    'PTOM-07', 'PTOM-08', 'PTOM-09', 'PTOM-10', 'PTOM-11', 'PTOM-12',
    'OC-01', 'OC-02', 'OC-03', 'OC-04', 'OC-05', 'OC-06', 'OC-07', 'OC-08',
    'OC-09', 'OC-10',
)
IMPLEMENTED = frozenset({
    'PTOM-01', 'PTOM-02', 'PTOM-03', 'PTOM-04', 'PTOM-05', 'PTOM-06',
    'PTOM-07', 'PTOM-08', 'PTOM-09', 'PTOM-10', 'PTOM-11', 'PTOM-12',
    'OC-01', 'OC-02', 'OC-03', 'OC-04', 'OC-05', 'OC-06', 'OC-07', 'OC-08',
    'OC-09', 'OC-10',
})
DEFERRED_BATCH = {}

_BASELINE_SPEC = BaselineSpec(
    path=BASELINE_REL, segments=RULES, owner='platform-governance',
    spec_ref=SPEC_REF, require_approval=True)

EVENT_TABLES = frozenset({
    'task_events', 'task_worklogs', 'change_events', 'service_events',
    'audit_logs', 'event_outbox',
})
TASK_DERIVATION_TABLES = frozenset({
    'tasks', 'task_groups', 'warehouse_tasks', 'production_tasks',
    'asset_tasks', 'task_exceptions', 'project_tasks', 'background_tasks',
    'journey_tasks',
})
ID_STRATEGIES = frozenset({'string_uuid', 'auto_int', 'shared_pk_task_id', 'mixed'})
ARCHETYPES = (
    'definition', 'orchestration_instance', 'business_process_instance',
    'execution_core', 'execution_extension', 'execution_aux',
    'closure_document', 'plan_node', 'process_checklist', 'legacy_aux_task',
    'event_ledger',
)

# top-level config key -> consumer check/phase（AC-23/PT-12：每个键都必须有消费方）
_CONFIG_CONSUMERS = {
    'version': 'loader',
    'spec_ref': 'loader',
    'rules': 'PTOM-12',
    'layers': 'PTOM-01',
    'scope_patterns': 'PTOM-01/OC-01',
    'objects': 'PTOM-01/OC-01/OC-02',
    'task_table_whitelist': 'PTOM-02',
    'task_table_legacy': 'OC-08',
    'task_derivation_legacy': 'PTOM-02',
    'event_vocab': 'PTOM-03',
    'event_ledgers': 'PTOM-10',
    'event_envelope': 'PTOM-10',
    'approval_waivers': 'PTOM-09(M1)',
    'governance_approval_imports': 'PTOM-09(M1)',
    'projection_fields': 'PTOM-09(M1)',
    'case_posting_sources': 'PTOM-08(M2)',
    'case_workflow_binding': 'PTOM-08(M2)',
    'process_instance': 'PTOM-06',
    'task_kind_policy': 'PTOM-11',
    'step_terms': 'PTOM-07',
    'group_kind_matrix': 'PTOM-04(M2)',
    'object_contract': 'OC-01..OC-08',
}

_INSERT_TASKS_RE = re.compile(r'INSERT\s+INTO\s+tasks\b', re.IGNORECASE)
_KEY_LOOKUP_RE = re.compile(r'\borigin_key\b', re.IGNORECASE)
_SQL_VERB_RE = re.compile(r'\b(?:FROM|INSERT\s+INTO)\b', re.IGNORECASE)
_INSERT_TABLE_RE = re.compile(
    r'\bINSERT\s+INTO\s+([A-Za-z_][A-Za-z0-9_]*)\b', re.IGNORECASE)
_INSERT_FMT_RE = re.compile(r'\bINSERT\s+INTO\s+%s\b', re.IGNORECASE)


# ───────────────────────────── 基础工具 ─────────────────────────────

def _baseline_key(rule_id: str, rel: str, obj: str, field: str) -> str:
    return '%s|%s|%s|%s' % (rule_id, rel, obj, field)


def _schema_rel(rec: Dict[str, Any]) -> str:
    return 'meta/schemas/%s' % rec.get('filename')


def _issue(rule_id: str, message: str, *, file: str = '', object: str = '',
           field: str = '', fix_hint: str = '', severity: str = 'ERROR',
           line: int = 0, **extra: Any) -> Dict[str, Any]:
    return runtime.make_issue(
        rule_id, message, check_id=rule_id, file=file, object=object,
        field=field, fix_hint=fix_hint or '按 PTOM 规格 §10/§11/§12 修复',
        owner='platform-governance', spec_ref=SPEC_REF, severity=severity,
        line=line, **extra)


def _load_config(root: Path) -> Dict[str, Any]:
    path = root / CONFIG_REL
    if not path.exists():
        raise ValueError('缺少配置 %s' % CONFIG_REL)
    data = runtime.load_yaml_file(path)
    if not isinstance(data, dict):
        raise ValueError('%s 根节点必须是 mapping' % CONFIG_REL)
    if int(data.get('version') or 0) != 1:
        raise ValueError('%s version 必须为 1' % CONFIG_REL)
    return data


def _scoped_schemas(index: SchemaIndex, cfg: Dict[str, Any]) -> List[Dict[str, Any]]:
    patterns = [re.compile(str(p)) for p in (cfg.get('scope_patterns') or [])]
    result = []
    for rec in index.all():
        oid = str(rec.get('id') or '')
        if oid in (cfg.get('objects') or {}):
            result.append(rec)
        elif any(p.search(oid) for p in patterns):
            result.append(rec)
    return result


def _parse_ast(path: Path) -> Optional[ast.AST]:
    try:
        return ast.parse(path.read_text(encoding='utf-8', errors='replace'))
    except (OSError, SyntaxError):
        return None


def _literal_sql(node: ast.AST) -> str:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return ''.join(v.value for v in node.values
                       if isinstance(v, ast.Constant) and isinstance(v.value, str))
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod):
        return _literal_sql(node.left)
    return ''


def _scan_task_derivation(root: Path) -> Dict[str, set]:
    """扫描 meta/services 中直接建 tasks 行 / 按 origin_key 判重（与架构守卫同口径）。"""
    services = root / 'meta' / 'services'
    result: Dict[str, set] = {}
    if not services.is_dir():
        return result
    for path in sorted(services.glob('*.py')):
        tree = _parse_ast(path)
        if tree is None:
            continue
        kinds = set()
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            attr = func.attr if isinstance(func, ast.Attribute) else None
            if attr == 'insert' and node.args:
                first = node.args[0]
                if isinstance(first, ast.Constant) and first.value == 'tasks':
                    kinds.add('insert')
                continue
            if attr not in ('execute', 'query') or not node.args:
                continue
            sql = _literal_sql(node.args[0])
            if not sql:
                continue
            if _INSERT_TASKS_RE.search(sql):
                kinds.add('insert')
            if _KEY_LOOKUP_RE.search(sql) and _SQL_VERB_RE.search(sql):
                kinds.add('key')
        if kinds:
            result[path.name] = kinds
    return result


def _module_table_aliases(tree: ast.AST) -> Dict[str, str]:
    """解析模块级别名：Name -> event table（如 EVENT_TABLE = table_name('task_event','task_events')）。"""
    aliases: Dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            if not isinstance(target, ast.Name):
                continue
            tables = {c.value for c in ast.walk(node.value)
                      if isinstance(c, ast.Constant) and isinstance(c.value, str)
                      and c.value in EVENT_TABLES}
            if tables:
                aliases[target.id] = sorted(tables)[0]
    return aliases


def _sql_expr_tables(expr: ast.AST, aliases: Dict[str, str]) -> set:
    tables: set = set()
    for c in ast.walk(expr):
        if isinstance(c, ast.Constant) and isinstance(c.value, str):
            for match in _INSERT_TABLE_RE.finditer(c.value):
                if match.group(1).lower() in EVENT_TABLES:
                    tables.add(match.group(1).lower())
            if _INSERT_FMT_RE.search(c.value):
                for name_node in ast.walk(expr):
                    if not (isinstance(name_node, ast.Name) and name_node.id in aliases):
                        continue
                    # 仅当 name 出现在该表达式中（ast.walk(expr) 已保证）
                    tables.add(aliases[name_node.id])
                if not tables:
                    for c2 in ast.walk(expr):
                        if isinstance(c2, ast.Constant) and isinstance(c2.value, str) \
                                and c2.value.lower() in EVENT_TABLES:
                            tables.add(c2.value.lower())
    return tables


def _scan_event_direct_writes(root: Path) -> Dict[str, set]:
    """返回 {相对路径: {事件表名}}（meta/services 直接 insert/SQL 写入）。"""
    services = root / 'meta' / 'services'
    result: Dict[str, set] = {}
    if not services.is_dir():
        return result
    for path in sorted(services.glob('*.py')):
        tree = _parse_ast(path)
        if tree is None:
            continue
        aliases = _module_table_aliases(tree)
        tables: set = set()
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            attr = func.attr if isinstance(func, ast.Attribute) else (
                func.id if isinstance(func, ast.Name) else None)
            if attr == 'insert' and node.args:
                first = node.args[0]
                if isinstance(first, ast.Constant) and isinstance(first.value, str) \
                        and first.value in EVENT_TABLES:
                    tables.add(first.value)
                elif isinstance(first, ast.Name) and first.id in aliases:
                    tables.add(aliases[first.id])
                continue
            if attr not in ('execute', 'executemany', 'query',
                            'tenant_scoped_execute', 'tenant_scoped_run'):
                continue
            idx = 1 if attr.startswith('tenant_scoped') and len(node.args) > 1 else 0
            if not node.args:
                continue
            sql_expr = node.args[idx]
            if isinstance(sql_expr, ast.Constant) and isinstance(sql_expr.value, str):
                sql = sql_expr.value
                for match in _INSERT_TABLE_RE.finditer(sql):
                    if match.group(1).lower() in EVENT_TABLES:
                        tables.add(match.group(1).lower())
                if _INSERT_FMT_RE.search(sql):
                    tables |= _sql_expr_tables(sql_expr, aliases)
            elif isinstance(sql_expr, ast.BinOp):
                tables |= _sql_expr_tables(sql_expr, aliases)
        if tables:
            result[path.relative_to(root).as_posix()] = tables
    return result


def _allowed_writers(cfg: Dict[str, Any], table: str) -> set:
    ledger = (cfg.get('event_ledgers') or {}).get(table) or {}
    return {str(item) for item in (ledger.get('writers') or [])}


# ───────────────────────────── 规则检查 ─────────────────────────────

def _check_ptom01(root: Path, index: SchemaIndex, cfg: Dict[str, Any],
                  today: _dt.date, strict: bool) -> List[Dict[str, Any]]:
    del today, strict
    ck = 'PTOM-01'
    issues: List[Dict[str, Any]] = []
    layers = set(str(x) for x in (cfg.get('layers') or []))
    objects = cfg.get('objects') or {}
    for rec in _scoped_schemas(index, cfg):
        oid = str(rec.get('id'))
        rel = _schema_rel(rec)
        entry = objects.get(oid)
        if not isinstance(entry, dict):
            issues.append(_issue(
                ck, '对象 %s 未在 %s objects 登记（PTOM-01）' % (oid, CONFIG_REL),
                file=rel, object=oid, field='registry',
                fix_hint='在 ptom_governance.objects 登记 layer/archetype/id_strategy'))
            continue
        if str(entry.get('layer') or '') not in layers:
            issues.append(_issue(
                ck, '对象 %s 的 layer 不在声明 layers 中' % oid,
                file=CONFIG_REL, object=oid, field='layer'))
    return issues


def _check_ptom02(root: Path, index: SchemaIndex, cfg: Dict[str, Any],
                  today: _dt.date, strict: bool) -> List[Dict[str, Any]]:
    del index, today, strict
    ck = 'PTOM-02'
    issues: List[Dict[str, Any]] = []
    legacy_cfg = cfg.get('task_derivation_legacy') or {}
    whitelist = set(str(t) for t in (cfg.get('task_table_whitelist') or []))
    if 'tasks' not in whitelist:
        issues.append(_issue(
            ck, 'task_table_whitelist 缺少 tasks 表', file=CONFIG_REL,
            object='tasks', field='task_table_whitelist'))
    for name, kinds in sorted(_scan_task_derivation(root).items()):
        rel = 'meta/services/%s' % name
        configured = set(str(k) for k in (legacy_cfg.get(name) or []))
        for kind in sorted(kinds):
            note = '（已在 task_derivation_legacy 登记，待迁移）' \
                if kind in configured else '（未登记 legacy，禁止新增）'
            issues.append(_issue(
                ck, '%s 存在 tasks 派生违规类别 %s %s' % (rel, kind, note),
                file=rel, object=name, field=kind,
                fix_hint='改用 meta.core.child_task.ensure_task；存量仅允许基线冻结'))
    return issues


def _check_ptom03(root: Path, index: SchemaIndex, cfg: Dict[str, Any],
                  today: _dt.date, strict: bool) -> List[Dict[str, Any]]:
    del index, today, strict
    ck = 'PTOM-03'
    issues: List[Dict[str, Any]] = []
    try:
        from meta.core.task_event_schema import EVENT_TYPES
        actual = set(EVENT_TYPES)
    except Exception as exc:  # noqa: BLE001
        return [_issue(ck, '无法读取 task_event_schema.EVENT_TYPES: %s' % exc,
                       file='meta/core/task_event_schema.py',
                       object='task_event_schema', field='EVENT_TYPES')]
    expected = set(str(x) for x in (
        (cfg.get('event_vocab') or {}).get('task_event') or []))
    if actual != expected:
        issues.append(_issue(
            ck, 'task_event_schema.EVENT_TYPES 与 ptom_governance.event_vocab.task_event 不一致：'
                'only_code=%s only_cfg=%s' % (sorted(actual - expected), sorted(expected - actual)),
            file='meta/core/task_event_schema.py', object='task_event_schema',
            field='EVENT_TYPES',
            fix_hint='对齐 EVENT_TYPES 与 event_vocab（含 confirm/production_report/exception_report/asset_confirm）'))
    schema_file = root / 'meta' / 'schemas' / 'task_event.yaml'
    if schema_file.exists():
        text = schema_file.read_text(encoding='utf-8', errors='replace')
        for token in ('confirm', 'asset_confirm', 'production_report', 'exception_report'):
            if token not in text:
                issues.append(_issue(
                    ck, 'task_event.yaml 未描述事件类型 %s' % token,
                    file='meta/schemas/task_event.yaml', object='task_event',
                    field='event_type',
                    fix_hint='在 event_type.description 补齐实际词表'))
    return issues


_TASK_GROUP_EXPECTED_STATES = (
    'draft', 'released', 'assigned', 'in_progress', 'closed', 'cancelled')
_TASK_GROUP_BOUNDARY_PATTERNS = (
    re.compile(r'\b(?:INSERT\s+INTO|UPDATE)\s+tasks\b', re.IGNORECASE),
    re.compile(r"\.insert\(\s*['\"]tasks['\"]"),
    re.compile(r'\b(?:INSERT\s+INTO|UPDATE)\s+(?:task_events|task_worklogs)\b',
               re.IGNORECASE),
    re.compile(r'\b(?:inventory_posting|InventoryPostingService|'
               r'stock_ledger|inventory_transactions)\b'),
)
_GROUP_TYPE_DESC_TOKEN_RE = re.compile(r'[a-z][a-z0-9_]{3,}')


def _check_ptom04(root: Path, index: SchemaIndex, cfg: Dict[str, Any],
                  today: _dt.date, strict: bool) -> List[Dict[str, Any]]:
    """PTOM-04：task_group 边界（gate 部分）+ group_type↔task_kind 矩阵一致性。"""
    del today, strict
    ck = 'PTOM-04'
    issues: List[Dict[str, Any]] = []
    matrix = cfg.get('group_kind_matrix') or {}
    group_types = [str(x) for x in (matrix.get('group_types') or [])]
    rec = index.get('task_group')
    if rec is not None:
        rel = _schema_rel(rec)
        fields = rec.get('fields') or set()
        for banned in ('total_count', 'completed_count', 'task_total',
                       'task_done', 'progress_pct'):
            if banned in fields:
                issues.append(_issue(
                    ck, 'task_group 不允许存储派生计数 %s（应读时聚合）' % banned,
                    file=rel, object='task_group', field=banned,
                    fix_hint='删除派生计数字段，进度经 task_group_service.progress 读时聚合'))
        states = sorted(
            str((s or {}).get('code') if isinstance(s, dict) else s)
            for s in (rec.get('states') or ()))
        if states != sorted(_TASK_GROUP_EXPECTED_STATES):
            issues.append(_issue(
                ck, 'task_group 状态应为 6 态 %s，实际 %s'
                    % (list(_TASK_GROUP_EXPECTED_STATES), states),
                file=rel, object='task_group', field='states',
                fix_hint='与 task_group_service.TRANSITIONS 对齐 6 态'))
        raw = rec.get('raw') or {}
        field_map = {str(f.get('id')): f
                     for f in (raw.get('fields') or []) if isinstance(f, dict)}
        gt_field = field_map.get('group_type')
        if gt_field is None:
            issues.append(_issue(
                ck, 'task_group 缺少 group_type 字段声明',
                file=rel, object='task_group', field='group_type'))
        else:
            enum_vals = [str(v.get('value') if isinstance(v, dict) else v)
                         for v in (gt_field.get('enum_values') or [])]
            if group_types and sorted(enum_vals) != sorted(group_types):
                issues.append(_issue(
                    ck, 'task_group.group_type 枚举 %s 与 group_kind_matrix.group_types %s 不一致'
                        % (enum_vals, group_types),
                    file=rel, object='task_group', field='group_type',
                    fix_hint='以 group_kind_matrix.group_types 为兜底基准对齐（归一化走 M3 迁移）'))
            desc = str(gt_field.get('description') or '')
            drift = sorted({tok for tok in _GROUP_TYPE_DESC_TOKEN_RE.findall(desc)
                            if tok not in enum_vals})
            if drift:
                issues.append(_issue(
                    ck, 'task_group.group_type 描述提及未入枚举的值：%s' % drift,
                    file=rel, object='task_group', field='group_type',
                    fix_hint='删除未入枚举描述或走 M3 迁移补枚举'))
    service = root / 'meta' / 'services' / 'task_group_service.py'
    if service.exists():
        text = service.read_text(encoding='utf-8', errors='replace')
        for pattern in _TASK_GROUP_BOUNDARY_PATTERNS:
            match = pattern.search(text)
            if match:
                issues.append(_issue(
                    ck, 'task_group_service 越界写入/依赖（%s）：派工包只动 task_groups 行'
                        % match.group(0).strip(),
                    file='meta/services/task_group_service.py',
                    object='task_group_service', field='boundary',
                    fix_hint='派工包不写任务状态、不写事件账本、不产生库存事务'))
    # T3-02：allowed_group_types 种子值必须落在 group_types ∪ legacy_aliases
    legacy_aliases = {
        str(k): str(v) for k, v in (matrix.get('legacy_aliases') or {}).items()}
    seed_values = set()
    migrations = root / 'meta' / 'migrations'
    if migrations.is_dir():
        for path in sorted(migrations.glob('*.py')):
            text = path.read_text(encoding='utf-8', errors='replace')
            for raw in re.findall(
                    r"allowed_group_types['\"]?\s*:\s*['\"]([a-z_,]+)['\"]",
                    text):
                for token in raw.split(','):
                    token = token.strip()
                    if token:
                        seed_values.add(token)
    allowed_seed = set(group_types) | set(legacy_aliases.keys())
    unknown_seed = sorted(seed_values - allowed_seed)
    if unknown_seed:
        issues.append(_issue(
            ck, '迁移种子 allowed_group_types 含未归一化值：%s（group_types=%s, legacy_aliases=%s）'
                % (unknown_seed, group_types, sorted(legacy_aliases.keys())),
            file='meta/migrations', object='task_kind_profile', field='allowed_group_types',
            fix_hint='新种子只允许 group_types 值；存量 location 走 legacy_aliases 归一化'))
    # T3-02：service_dispatch 枚举决策必须闭环（不允许长期 pending）
    dispatch = matrix.get('service_dispatch')
    if isinstance(dispatch, dict):
        if dispatch.get('decision') not in ('not_added_no_migration', 'added'):
            issues.append(_issue(
                ck, 'group_kind_matrix.service_dispatch.decision 未闭环：%r'
                    % dispatch.get('decision'),
                file=CONFIG_REL, object='group_kind_matrix',
                field='service_dispatch', fix_hint='决策为 not_added_no_migration 或 added（需 migration）'))
        if not dispatch.get('owner'):
            issues.append(_issue(
                ck, 'group_kind_matrix.service_dispatch 缺少 owner',
                file=CONFIG_REL, object='group_kind_matrix', field='service_dispatch'))
        if dispatch.get('decision') == 'added' and 'service_dispatch' not in group_types:
            issues.append(_issue(
                ck, 'service_dispatch 声明 added 但 group_types 未包含该值',
                file=CONFIG_REL, object='group_kind_matrix', field='service_dispatch'))
    elif dispatch not in ('not_added_no_migration', 'added'):
        issues.append(_issue(
            ck, 'group_kind_matrix.service_dispatch 未闭环（当前 %r）' % (dispatch,),
            file=CONFIG_REL, object='group_kind_matrix', field='service_dispatch'))
    return issues


def _check_ptom05(root: Path, index: SchemaIndex, cfg: Dict[str, Any],
                  today: _dt.date, strict: bool) -> List[Dict[str, Any]]:
    del cfg, today, strict
    ck = 'PTOM-05'
    issues: List[Dict[str, Any]] = []
    wf_store = root / 'meta' / 'core' / 'workflow_store.py'
    text = wf_store.read_text(encoding='utf-8', errors='replace') if wf_store.exists() else ''
    for symbol in ('assert_definition', 'assert_trigger', '_assert_actions_registered'):
        if symbol not in text:
            issues.append(_issue(
                ck, 'workflow_store.py 发布校验缺少 %s' % symbol,
                file='meta/core/workflow_store.py', object='workflow_store',
                field=symbol, fix_hint='发布前必须调用定义/触发器/动作三重校验'))
    rec = index.get('workflow_run')
    if rec and 'status' in (rec.get('fields') or set()):
        issues.append(_issue(
            ck, 'workflow_run 不应声明 status 列（进度派生）',
            file=_schema_rel(rec), object='workflow_run', field='status'))
    return issues


def _imported_modules(tree: ast.AST) -> set:
    mods: set = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                mods.add(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            mods.add(node.module)
    return mods


def _check_ptom06(root: Path, index: SchemaIndex, cfg: Dict[str, Any],
                  today: _dt.date, strict: bool) -> List[Dict[str, Any]]:
    del index, cfg, today, strict
    ck = 'PTOM-06'
    issues: List[Dict[str, Any]] = []
    pairs = [
        ('meta/services/process_instance_service.py',
         {'meta.core.workflow_engine', 'meta.core.workflow_store'}),
        ('meta/core/workflow_engine.py', {'meta.services.process_instance_service'}),
        ('meta/core/workflow_store.py', {'meta.services.process_instance_service'}),
    ]
    for rel, forbidden in pairs:
        path = root / rel
        tree = _parse_ast(path) if path.exists() else None
        if tree is None:
            continue
        mods = _imported_modules(tree)
        for target in sorted(mods):
            if any(target == f or target.startswith(f + '.') for f in forbidden):
                issues.append(_issue(
                    ck, '%s 禁止导入 %s（workflow 引擎与 process_instance 服务互不耦合）'
                        % (rel, target),
                    file=rel, object=rel.rsplit('/', 1)[-1], field=target))
    return issues


def _check_ptom07(root: Path, index: SchemaIndex, cfg: Dict[str, Any],
                  today: _dt.date, strict: bool) -> List[Dict[str, Any]]:
    del today, strict
    ck = 'PTOM-07'
    issues: List[Dict[str, Any]] = []
    allowed_step_number = set(str(x) for x in (
        (cfg.get('step_terms') or {}).get('step_number_allowed_objects') or []))
    for rec in index.all():
        oid = str(rec.get('id'))
        rel = _schema_rel(rec)
        fields = rec.get('fields') or set()
        if 'step_no' in fields:
            issues.append(_issue(
                ck, '%s 使用了 step_no（step_terms 禁止）' % oid,
                file=rel, object=oid, field='step_no',
                fix_hint='统一为 step_number（仅 task_template 允许）'))
        if 'step_number' in fields and oid not in allowed_step_number:
            issues.append(_issue(
                ck, '%s 声明了 step_number（仅允许 %s）' % (oid, sorted(allowed_step_number)),
                file=rel, object=oid, field='step_number'))
    jt = root / 'meta' / 'schemas' / 'journey_task.yaml'
    if jt.exists() and 'blocking_flag' in jt.read_text(encoding='utf-8', errors='replace'):
        issues.append(_issue(
            ck, 'journey_task.yaml 仍使用 blocking_flag 旧称（应为 is_blocking）',
            file='meta/schemas/journey_task.yaml', object='journey_task',
            field='blocking_flag-desc',
            fix_hint='M3 统一注释/描述为 is_blocking'))
    # T3-03 description lint：step_terms 术语归一（步骤号 → 工序序号/主干节点编号）
    banned_terms = ['步骤号'] if (cfg.get('step_terms') or {}).get(
        'step_no_banned', True) else []
    schemas_dir = root / 'meta' / 'schemas'
    if banned_terms and schemas_dir.is_dir():
        for path in sorted(schemas_dir.glob('*.yaml')):
            text = path.read_text(encoding='utf-8', errors='replace')
            for term in banned_terms:
                if term in text:
                    issues.append(_issue(
                        ck, '%s 使用 step_terms 禁用术语「%s」' % (path.name, term),
                        file='meta/schemas/%s' % path.name, object=path.stem,
                        field='description-term:%s' % term,
                        fix_hint='按 step_terms 归一：工序用「工序序号」、流程主干用「主干节点编号」'))
    return issues


_CASE_TOTALS_WRITE_RES = (
    re.compile(r'(?is)\bUPDATE\s+cases\b[\s\S]{0,300}?\b(?:total_qty|total_amount)\b'),
    re.compile(r'(?is)\bINSERT\s+INTO\s+cases\b[\s\S]{0,600}?\b(?:total_qty|total_amount)\b'),
    re.compile(r'(?is)\.insert\(\s*[\'"]cases[\'"][\s\S]{0,600}?\b(?:total_qty|total_amount)\b'),
)


def _scan_case_totals_writers(root: Path) -> List[str]:
    services = root / 'meta' / 'services'
    writers: List[str] = []
    if not services.is_dir():
        return writers
    for path in sorted(services.glob('*.py')):
        text = path.read_text(encoding='utf-8', errors='replace')
        if any(pattern.search(text) for pattern in _CASE_TOTALS_WRITE_RES):
            writers.append('meta/services/%s' % path.name)
    return writers


_TASK_WRITE_HEAD_RE = re.compile(r'(?is)\b(?:INSERT\s+INTO|UPDATE)\s+tasks\b')
_TASK_INSERT_DICT_KEY = 'task_kind'


def _retired_task_kind_values() -> set:
    from meta.core.alert_type_profile import ALERT_TYPE_CODES
    return set(ALERT_TYPE_CODES)


def _scan_retired_task_kind_writers(root: Path) -> List[str]:
    """S5 守卫：扫描 meta/services/**/*.py 禁止再以 24 退役值写 tasks.task_kind。

    命中判定（AST 字面量；不含 docstring）：
      1) 字符串常量含 INSERT INTO tasks / UPDATE tasks 且出现退役值字面量；
      2) dict 字面量键 task_kind 值为退役值字面量（规则动作 params 载荷内豁免：
         该参数按 ALERT_TYPE_CODES 路由到 alert_events，不写入 tasks）。
    """
    import ast
    retired = _retired_task_kind_values()
    services = root / 'meta' / 'services'
    writers: List[str] = []
    if not services.is_dir():
        return writers
    for path in sorted(services.rglob('*.py')):
        try:
            tree = ast.parse(path.read_text(encoding='utf-8', errors='replace'))
        except SyntaxError:
            continue
        parents = {}
        for parent in ast.walk(tree):
            for child in ast.iter_child_nodes(parent):
                parents[child] = parent
        found = False
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                text = node.value
                if _TASK_WRITE_HEAD_RE.search(text) and any(
                        ("'%s'" % kind) in text or ('"%s"' % kind) in text
                        for kind in retired):
                    found = True
                    break
            elif isinstance(node, ast.Dict):
                keys = [key.value for key in node.keys
                        if isinstance(key, ast.Constant)]
                if _TASK_INSERT_DICT_KEY not in keys:
                    continue
                cur = parents.get(node)
                in_params = False
                while cur is not None:
                    if isinstance(cur, ast.Dict):
                        parent_keys = [k.value for k in cur.keys
                                       if isinstance(k, ast.Constant)]
                        if 'params' in parent_keys:
                            in_params = True
                            break
                    cur = parents.get(cur)
                if in_params:
                    continue
                for key, value in zip(node.keys, node.values):
                    if isinstance(key, ast.Constant) and \
                            key.value == _TASK_INSERT_DICT_KEY and \
                            isinstance(value, ast.Constant) and \
                            isinstance(value.value, str) and \
                            value.value in retired:
                        found = True
                        break
                if found:
                    break
        if found:
            writers.append(path.relative_to(root).as_posix())
    return writers


def _check_ptom08(root: Path, index: SchemaIndex, cfg: Dict[str, Any],
                  today: _dt.date, strict: bool) -> List[Dict[str, Any]]:
    """PTOM-08：case 闭环边界与来源治理（gate 部分）。"""
    del today, strict
    ck = 'PTOM-08'
    issues: List[Dict[str, Any]] = []
    posting = cfg.get('case_posting_sources') or {}
    for key in ('inventory', 'grc', 'delivery', 'totals_writers'):
        if not posting.get(key):
            issues.append(_issue(
                ck, 'case_posting_sources.%s 未声明' % key,
                file=CONFIG_REL, object='case_posting_sources', field=key))
    inventory = root / 'meta' / 'services' / 'inventory_case_executor.py'
    if inventory.exists():
        text = inventory.read_text(encoding='utf-8', errors='replace')
        if not re.search(r"['\"]source_doc_type['\"]\s*:\s*['\"]case_action['\"]", text):
            issues.append(_issue(
                ck, 'inventory_case_executor 过账来源必须固定 source_doc_type=case_action',
                file='meta/services/inventory_case_executor.py',
                object='inventory_case_executor', field='source_doc_type',
                fix_hint='库存/账务过账一律挂 case_action，幂等键 case_action:<id>'))
        if not re.search(r"['\"]source_doc_id['\"]\s*:\s*action_id\b", text):
            issues.append(_issue(
                ck, 'inventory_case_executor 过账 source_doc_id 必须为 action_id',
                file='meta/services/inventory_case_executor.py',
                object='inventory_case_executor', field='source_doc_id'))
        if 'case_action:' not in text:
            issues.append(_issue(
                ck, 'inventory_case_executor 缺少幂等键 case_action:<id>',
                file='meta/services/inventory_case_executor.py',
                object='inventory_case_executor', field='source_event_key'))
    grc = root / 'meta' / 'services' / 'case_executors' / 'case_service_grc.py'
    if grc.exists():
        text = grc.read_text(encoding='utf-8', errors='replace')
        if not re.search(r"['\"]source_doc_type['\"]\s*:\s*['\"]case['\"]", text):
            issues.append(_issue(
                ck, 'case_service_grc 派生单据来源应为 domain case（SOT 口径）',
                file='meta/services/case_executors/case_service_grc.py',
                object='case_service_grc', field='source_doc_type'))
    delivery = root / 'meta' / 'services' / 'case_executors' / 'delivery_discrepancy.py'
    if delivery.exists():
        text = delivery.read_text(encoding='utf-8', errors='replace')
        if 'SOURCE_DELIVERY' not in text:
            issues.append(_issue(
                ck, 'delivery_discrepancy 派生单据应保留原交付来源（SOURCE_DELIVERY）',
                file='meta/services/case_executors/delivery_discrepancy.py',
                object='delivery_discrepancy', field='SOURCE_DELIVERY'))
    allowed_totals = set(str(x) for x in (posting.get('totals_writers') or []))
    for rel in _scan_case_totals_writers(root):
        if rel not in allowed_totals:
            issues.append(_issue(
                ck, '%s 直写 cases.total_qty/total_amount（应经 case_service 重算）' % rel,
                file=rel, object='cases', field='total-writers',
                fix_hint='totals 只允许 case_service._recompute_totals 汇总重算，不得头表直写'))
    binding = cfg.get('case_workflow_binding') or {}
    workflow_state = str(binding.get('case_type.workflow_key') or '')
    if workflow_state not in ('wired', 'deprecated'):
        issues.append(_issue(
            ck, 'case_workflow_binding.case_type.workflow_key 未闭环（当前 %r，仅允许 wired/deprecated）'
                % workflow_state,
            file=CONFIG_REL, object='case_type', field='workflow_key',
            fix_hint='M2 决策：接线启动 workflow_run 或标 deprecated 并去除悬空声明'))
    ct = index.get('case_type')
    if ct is not None:
        raw = ct.get('raw') or {}
        field_map = {str(f.get('id')): f
                     for f in (raw.get('fields') or []) if isinstance(f, dict)}
        wf_field = field_map.get('workflow_key')
        if workflow_state == 'deprecated' and wf_field is not None \
                and wf_field.get('deprecated') is not True:
            issues.append(_issue(
                ck, 'case_type.workflow_key 已决策 deprecated 但字段未标 deprecated: true',
                file=_schema_rel(ct), object='case_type', field='workflow_key'))
        if workflow_state == 'wired':
            start = root / 'meta' / 'services' / 'case_service.py'
            text = start.read_text(encoding='utf-8', errors='replace') if start.exists() else ''
            if 'workflow_key' not in text:
                issues.append(_issue(
                    ck, 'case_type.workflow_key 声明已接线但 case_service 无启动 workflow_run 消费',
                    file='meta/services/case_service.py', object='case', field='workflow_key'))
    return issues


def _check_ptom10(root: Path, index: SchemaIndex, cfg: Dict[str, Any],
                  today: _dt.date, strict: bool) -> List[Dict[str, Any]]:
    del index, today, strict
    ck = 'PTOM-10'
    issues: List[Dict[str, Any]] = []
    ledgers = cfg.get('event_ledgers') or {}
    for table in sorted(EVENT_TABLES):
        ledger = ledgers.get(table)
        if not isinstance(ledger, dict):
            issues.append(_issue(
                ck, 'event_ledgers 缺少事件账 %s 的登记' % table,
                file=CONFIG_REL, object=table, field='event_ledgers'))
            continue
        for key in ('kind', 'id_strategy', 'writers', 'envelope_mapping'):
            if ledger.get(key) in (None, '', [], {}):
                issues.append(_issue(
                    ck, 'event_ledgers.%s 缺少 %s' % (table, key),
                    file=CONFIG_REL, object=table, field=key))
        if not isinstance(ledger.get('envelope_mapping'), dict):
            issues.append(_issue(
                ck, 'event_ledgers.%s.envelope_mapping 必须是 mapping' % table,
                file=CONFIG_REL, object=table, field='envelope_mapping'))
    envelope = cfg.get('event_envelope') or {}
    if not envelope.get('required_fields'):
        issues.append(_issue(
            ck, 'event_envelope.required_fields 未声明', file=CONFIG_REL,
            object='event_envelope', field='required_fields'))
    for rel, tables in sorted(_scan_event_direct_writes(root).items()):
        for table in sorted(tables):
            ledger = ledgers.get(table) or {}
            if ledger.get('scan_service_direct_writes') is False:
                continue
            if rel in _allowed_writers(cfg, table):
                continue
            issues.append(_issue(
                ck, '%s 直接写入事件账 %s（未登记 writer）' % (rel, table),
                file=rel, object=table, field='direct-insert',
                fix_hint='改走 record_task_event/统一事件入口，或登记 writers/基线且只减不增',
                line=0))
    return issues


def _check_ptom11(root: Path, index: SchemaIndex, cfg: Dict[str, Any],
                  today: _dt.date, strict: bool) -> List[Dict[str, Any]]:
    del today, strict
    ck = 'PTOM-11'
    issues: List[Dict[str, Any]] = []
    try:
        from meta.tools import schema_lint
        truth = schema_lint.build_enum_truth(root / 'meta' / 'migrations')
        truth_codes = (truth.get('types') or {}).get('task_kind') or set()
    except Exception as exc:  # noqa: BLE001
        return [_issue(ck, '无法构建枚举真源: %s' % exc,
                       file='meta/tools/schema_lint.py',
                       object='task_kind', field='build_enum_truth')]
    rec = index.get('task')
    if rec is None:
        return [_issue(ck, '缺少 task schema', file='meta/schemas/task.yaml',
                       object='task', field='task_kind')]
    raw = rec.get('raw') or {}
    field = None
    for item in raw.get('fields') or []:
        if isinstance(item, dict) and item.get('id') == 'task_kind':
            field = item
            break
    if field is None:
        return [_issue(ck, 'task.yaml 缺少 task_kind 字段',
                       file='meta/schemas/task.yaml', object='task',
                       field='task_kind')]
    codes = set()
    for item in field.get('enum_values') or []:
        if isinstance(item, str):
            codes.add(item)
        elif isinstance(item, dict):
            value = item.get('value', item.get('code'))
            if value is not None:
                codes.add(str(value))
    # 历史迁移里的改名旧值（legacy_renamed）不计入未落 schema；但映射目标必须存在
    policy = cfg.get('task_kind_policy') or {}
    renamed = {str(k): str(v) for k, v in (policy.get('legacy_renamed') or {}).items()}
    for old, new in sorted(renamed.items()):
        if new not in codes:
            issues.append(_issue(
                ck, 'task_kind_policy.legacy_renamed[%r] -> %r 不在 schema 枚举' % (old, new),
                file=CONFIG_REL, object='task_kind', field='legacy_renamed'))
    missing_in_schema = (set(truth_codes) - set(renamed)) - codes
    schema_only = codes - set(truth_codes)
    if missing_in_schema:
        issues.append(_issue(
            ck, 'task_kind 真源值未落入 schema：%s' % sorted(missing_in_schema),
            file='meta/schemas/task.yaml', object='task', field='task_kind',
            fix_hint='以 schema_lint.build_enum_truth（迁移累积合并）为真源对齐'))
    if schema_only:
        # 现状：部分迁移以运行期 SQL 追加 task_kind，静态 build_enum_truth 尚未覆盖（§10.3 MD-2）
        issues.append(_issue(
            ck, 'task_kind schema 有 %d 值未被静态迁移真源覆盖（truth gap，M2 补真源）'
                % len(schema_only),
            file='meta/schemas/task.yaml', object='task', field='task_kind',
            severity='WARN',
            fix_hint='M2 扩 build_enum_truth 覆盖运行期 SQL 追加；在补齐前仅告警不阻断'))
    desc = str(field.get('description') or '')
    if re.search(r'\b43\s*值', desc):
        issues.append(_issue(
            ck, 'task_kind 描述仍写 43 值（与实际 %d 值不一致）' % len(codes),
            file='meta/schemas/task.yaml', object='task', field='task_kind',
            fix_hint='删除具体数字或改为与枚举一致的动态描述'))
    legacy = set(str(x) for x in (
        (cfg.get('task_kind_policy') or {}).get('uppercase_legacy') or []))
    uppercase = {c for c in codes if c.isupper() and any(ch.isalpha() for ch in c)}
    if uppercase - legacy:
        issues.append(_issue(
            ck, 'task_kind 新增了未登记的大写值：%s' % sorted(uppercase - legacy),
            file='meta/schemas/task.yaml', object='task', field='task_kind',
            fix_hint='新增枚举值使用 snake_case，或登记 uppercase_legacy（只减不增）'))
    # T3-01：五桶分桶配置被 PT-11 消费，桶并集必须等于 schema 枚举且互斥
    policy = cfg.get('task_kind_policy') or {}
    buckets = policy.get('buckets') or {}
    if not isinstance(buckets, dict) or not buckets:
        issues.append(_issue(
            ck, 'task_kind_policy.buckets 未落 5 桶归属配置',
            file=CONFIG_REL, object='task_kind', field='buckets',
            fix_hint='在 task_kind_policy.buckets 落 operation/store/performance/shared_service'))
    else:
        seen: Dict[str, str] = {}
        for bucket_name, values in sorted(buckets.items()):
            for value in (values or []):
                value = str(value)
                if value in seen:
                    issues.append(_issue(
                        ck, 'task_kind %r 同时归属桶 %s 与 %s'
                            % (value, seen[value], bucket_name),
                        file=CONFIG_REL, object='task_kind', field='buckets'))
                seen[value] = str(bucket_name)
                if value not in codes:
                    issues.append(_issue(
                        ck, '分桶 %s 含 schema 未声明的 task_kind %r'
                            % (bucket_name, value),
                        file=CONFIG_REL, object='task_kind', field='buckets'))
        unassigned = sorted(codes - set(seen))
        if unassigned:
            issues.append(_issue(
                ck, 'task_kind schema 值未归属任何桶：%s' % unassigned,
                file='meta/schemas/task.yaml', object='task', field='task_kind',
                fix_hint='新增 task_kind 必须同步登记 task_kind_policy.buckets 桶归属'))
        for upper in sorted(legacy):
            if seen.get(upper) != 'performance':
                issues.append(_issue(
                    ck, '大写存量值 %s 必须归属 performance 桶（当前 %r）'
                        % (upper, seen.get(upper)),
                    file=CONFIG_REL, object='task_kind', field='buckets'))
        frozen = set(str(x) for x in (policy.get('frozen_buckets') or []))
        unknown_frozen = frozen - set(str(k) for k in buckets.keys())
        if unknown_frozen:
            issues.append(_issue(
                ck, 'frozen_buckets 引用未定义桶：%s' % sorted(unknown_frozen),
                file=CONFIG_REL, object='task_kind', field='frozen_buckets'))
    retired_truth = set((truth.get('retired') or {}).get('task_kind') or ())
    retired_in_schema = sorted(retired_truth & codes)
    if retired_in_schema:
        issues.append(_issue(
            ck, '已退役 task_kind 仍在 schema 枚举：%s' % retired_in_schema,
            file='meta/schemas/task.yaml', object='task', field='task_kind',
            fix_hint='已退役值（告警类）不得回到 task_kind，见 RETIRED_TASK_KIND_VALUES'))
    # S5：alert_type 唯一真源 = alert_event.yaml inline enum ↔ ALERT_TYPE_SEEDS；
    # 24 值退役后不得再出现在 task_kind 枚举（PTOM S5 §15.5）。
    alert_rec = index.get('alert_event')
    alert_field = None
    if alert_rec is None:
        issues.append(_issue(
            ck, '缺少 alert_event schema',
            file='meta/schemas/alert_event.yaml', object='alert_event',
            field='alert_type'))
    else:
        alert_raw = alert_rec.get('raw') or {}
        for item in alert_raw.get('fields') or []:
            if isinstance(item, dict) and item.get('id') == 'alert_type':
                alert_field = item
                break
        if alert_field is None:
            issues.append(_issue(
                ck, 'alert_event.yaml 缺少 alert_type 字段',
                file='meta/schemas/alert_event.yaml', object='alert_event',
                field='alert_type'))
    alert_codes = set()
    for item in (alert_field or {}).get('enum_values') or []:
        if isinstance(item, str):
            alert_codes.add(item)
        elif isinstance(item, dict):
            value = item.get('value', item.get('code'))
            if value is not None:
                alert_codes.add(str(value))
    alert_truth = set((truth.get('types') or {}).get('alert_type') or ())
    if not alert_truth:
        issues.append(_issue(
            ck, 'alert_type 静态真源为空（期望来自 v694 ALERT_TYPE_SEEDS）',
            file='meta/migrations/v694__alert_event_metadata.py',
            object='alert_event', field='alert_type',
            fix_hint='schema_lint.build_enum_truth 需支持 ALERT_TYPE_SEEDS'))
    elif alert_codes != alert_truth:
        issues.append(_issue(
            ck, 'alert_type 枚举与画像种子真源不一致（schema 缺 %s / 多 %s）'
                % (sorted(alert_truth - alert_codes),
                   sorted(alert_codes - alert_truth)),
            file='meta/schemas/alert_event.yaml', object='alert_event',
            field='alert_type',
            fix_hint='以 v694 ALERT_TYPE_SEEDS 为唯一真源同步 alert_event.yaml'))
    overlap = sorted(alert_codes & codes)
    if overlap:
        issues.append(_issue(
            ck, 'alert_type 已退役值不得再出现在 task_kind 枚举：%s' % overlap,
            file='meta/schemas/task.yaml', object='task', field='task_kind',
            fix_hint='告警类值唯一真源在 alert_event.alert_type，不得回填 task_kind'))
    return issues


def _check_ptom12(root: Path, index: SchemaIndex, cfg: Dict[str, Any],
                  today: _dt.date, strict: bool) -> List[Dict[str, Any]]:
    del index, today, strict
    ck = 'PTOM-12'
    issues: List[Dict[str, Any]] = []
    keys = set(cfg.keys())
    required = set(_CONFIG_CONSUMERS.keys())
    for key in sorted(keys - required):
        issues.append(_issue(
            ck, '配置含未登记/无消费方的顶层键 %s' % key,
            file=CONFIG_REL, object='config', field=key,
            fix_hint='删除该键或在 _CONFIG_CONSUMERS 登记消费方并接入检查'))
    for key in sorted(required - keys):
        issues.append(_issue(
            ck, '配置缺少必需顶层键 %s' % key,
            file=CONFIG_REL, object='config', field=key,
            fix_hint='按 §10.2/§11.4/§12 M0 补齐配置键'))
    rules = cfg.get('rules') or {}
    for rid in RULES:
        entry = rules.get(rid)
        if not isinstance(entry, dict) or not entry.get('desc'):
            issues.append(_issue(
                ck, 'rules 缺少 %s 的声明（desc/owner/severity）' % rid,
                file=CONFIG_REL, object='rules', field=rid))
    for rid in sorted(rules):
        if rid not in RULES:
            issues.append(_issue(
                ck, 'rules 含未知规则 ID %s' % rid,
                file=CONFIG_REL, object='rules', field=rid))
    if IMPLEMENTED - set(RULES):
        issues.append(_issue(
            ck, 'IMPLEMENTED 含未声明规则', file='meta/tools/ptom_gate.py',
            object='ptom_gate', field='IMPLEMENTED'))
    if not isinstance(cfg.get('event_ledgers'), dict):
        issues.append(_issue(ck, 'event_ledgers 必须是 mapping', file=CONFIG_REL,
                             object='event_ledgers', field='event_ledgers'))
    return issues


# ───────────────────────────── OC 结构契约 ─────────────────────────────

def _check_oc01(root: Path, index: SchemaIndex, cfg: Dict[str, Any],
                today: _dt.date, strict: bool) -> List[Dict[str, Any]]:
    del root, today, strict
    ck = 'OC-01'
    issues: List[Dict[str, Any]] = []
    allowed = set((cfg.get('object_contract') or {}).get('archetypes') or ARCHETYPES)
    objects = cfg.get('objects') or {}
    for rec in _scoped_schemas(index, cfg):
        oid = str(rec.get('id'))
        entry = objects.get(oid) or {}
        archetype = str(entry.get('archetype') or '')
        if archetype not in allowed:
            issues.append(_issue(
                ck, '对象 %s 的 archetype 非法或未登记：%r' % (oid, archetype),
                file=_schema_rel(rec), object=oid, field='archetype',
                fix_hint='登记 §11.1 枚举中的 archetype'))
    for oid, entry in sorted(objects.items()):
        if not isinstance(entry, dict):
            issues.append(_issue(
                ck, 'objects.%s 必须是 mapping' % oid, file=CONFIG_REL,
                object=oid, field='archetype'))
        elif str(entry.get('archetype') or '') not in allowed:
            issues.append(_issue(
                ck, 'objects.%s.archetype 非法：%r' % (oid, entry.get('archetype')),
                file=CONFIG_REL, object=oid, field='archetype'))
    return issues


def _check_oc02(root: Path, index: SchemaIndex, cfg: Dict[str, Any],
                today: _dt.date, strict: bool) -> List[Dict[str, Any]]:
    del root, index, today, strict
    ck = 'OC-02'
    issues: List[Dict[str, Any]] = []
    objects = cfg.get('objects') or {}
    for oid, entry in sorted(objects.items()):
        if not isinstance(entry, dict):
            continue
        strategy = str(entry.get('id_strategy') or '')
        if strategy not in ID_STRATEGIES:
            issues.append(_issue(
                ck, 'objects.%s.id_strategy 非法或未声明：%r' % (oid, strategy),
                file=CONFIG_REL, object=oid, field='id_strategy', severity='WARN',
                fix_hint='声明 string_uuid/auto_int/shared_pk_task_id/mixed 之一'))
        if entry.get('archetype') == 'execution_extension' \
                and strategy != 'shared_pk_task_id' and not entry.get('pk_exception'):
            issues.append(_issue(
                ck, 'execution_extension %s 未使用 task_id 共享主键且未登记 pk_exception' % oid,
                file=CONFIG_REL, object=oid, field='id_strategy', severity='WARN',
                fix_hint='统一 task_id 共享主键，或登记 pk_exception 并给出迁移计划'))
    return issues


def _check_oc03(root: Path, index: SchemaIndex, cfg: Dict[str, Any],
                today: _dt.date, strict: bool) -> List[Dict[str, Any]]:
    del root, today, strict
    ck = 'OC-03'
    issues: List[Dict[str, Any]] = []
    contract = (cfg.get('object_contract') or {}).get('reference_contract') or {}
    known_prefixes = set(str(x) for x in (contract.get('known_pair_prefixes') or []))
    unpaired_allowed = set(str(x) for x in (contract.get('unpaired_allowed') or []))
    for rec in _scoped_schemas(index, cfg):
        oid = str(rec.get('id'))
        rel = _schema_rel(rec)
        fields = rec.get('fields') or set()
        for field in sorted(fields):
            if not field.endswith('_type'):
                continue
            prefix = field[:-5]
            id_field = prefix + '_id'
            if prefix in known_prefixes:
                if id_field not in fields and ('%s.%s' % (oid, field)) not in unpaired_allowed:
                    issues.append(_issue(
                        ck, '%s 声明了 %s 但缺少成对字段 %s' % (oid, field, id_field),
                        file=rel, object=oid, field=field,
                        fix_hint='多态引用 *_type/*_id 必须成对声明'))
            elif id_field in fields:
                issues.append(_issue(
                    ck, '%s 使用未登记的多态引用对 %s/%s' % (oid, field, id_field),
                    file=rel, object=oid, field=field,
                    fix_hint='在 reference_contract.known_pair_prefixes/aliases 登记该对，并映射到 canonical pair'))
    return issues


def _check_oc04(root: Path, index: SchemaIndex, cfg: Dict[str, Any],
                today: _dt.date, strict: bool) -> List[Dict[str, Any]]:
    del root, today, strict
    ck = 'OC-04'
    issues: List[Dict[str, Any]] = []
    state_cfg = (cfg.get('object_contract') or {}).get('state_contract') or {}
    required = [str(x) for x in (state_cfg.get('required_objects') or [])]
    no_fsm = set(str(x) for x in (state_cfg.get('no_fsm') or []))
    lifecycle = set(str(x) for x in (state_cfg.get('definition_lifecycle') or []))
    overrides = state_cfg.get('field_overrides') or {}
    for oid in required:
        rec = index.get(oid)
        if rec is None:
            continue
        rel = _schema_rel(rec)
        if rec.get('states'):
            continue
        if oid in no_fsm or oid in lifecycle or oid in overrides:
            continue
        issues.append(_issue(
            ck, '生命周期对象 %s 缺少 states 声明且未登记 no_fsm/definition_lifecycle' % oid,
            file=rel, object=oid, field='missing-states',
            fix_hint='补 states（初始/终态标记）或登记明确的 no_fsm/definition_lifecycle 豁免'))
    for item in state_cfg.get('derived_fields') or []:
        if not isinstance(item, dict):
            continue
        oid = str(item.get('object') or '')
        field = str(item.get('field') or '')
        rec = index.get(oid)
        if rec is None:
            continue
        raw = rec.get('raw') or {}
        semantics = raw.get('semantics') if isinstance(raw.get('semantics'), dict) else {}
        redundancy = semantics.get('redundancy') if isinstance(semantics, dict) else None
        has_decl = False
        if isinstance(redundancy, dict):
            has_decl = field in redundancy or '*' in redundancy
        elif isinstance(redundancy, list):
            has_decl = any(isinstance(x, dict) and str(x.get('field') or '') == field
                           for x in redundancy)
        if not has_decl:
            issues.append(_issue(
                ck, '派生字段 %s.%s 未在 semantics.redundancy 声明（M2 T2-06 前仅告警）'
                    % (oid, field),
                file=_schema_rel(rec), object=oid, field='derived-redundancy',
                severity='WARN',
                fix_hint='补 semantics.redundancy（virtual/aggregate），禁止影子状态列'))
    return issues


def _check_oc05(root: Path, index: SchemaIndex, cfg: Dict[str, Any],
                today: _dt.date, strict: bool) -> List[Dict[str, Any]]:
    del root, index, today, strict
    ck = 'OC-05'
    issues: List[Dict[str, Any]] = []
    common = (cfg.get('object_contract') or {}).get('common_fields') or []
    if not isinstance(common, list) or not common:
        issues.append(_issue(
            ck, 'object_contract.common_fields 未声明', file=CONFIG_REL,
            object='common_fields', field='common_fields', severity='WARN',
            fix_hint='声明公共字段最小集合'))
    for field in common:
        if not re.match(r'^[a-z][a-z0-9_]*$', str(field)):
            issues.append(_issue(
                ck, 'common_fields 含非法字段名 %r' % (field,), file=CONFIG_REL,
                object='common_fields', field=str(field), severity='WARN'))
    return issues


def _check_oc06(root: Path, index: SchemaIndex, cfg: Dict[str, Any],
                today: _dt.date, strict: bool) -> List[Dict[str, Any]]:
    del root, index, today, strict
    ck = 'OC-06'
    issues: List[Dict[str, Any]] = []
    contract = cfg.get('object_contract') or {}
    profiles = contract.get('extension_profiles') or {}
    if not isinstance(profiles, dict) or not profiles:
        return [_issue(ck, 'object_contract.extension_profiles 未声明',
                       file=CONFIG_REL, object='extension_profiles',
                       field='extension_profiles')]
    for name, profile in sorted(profiles.items()):
        if not isinstance(profile, dict):
            issues.append(_issue(
                ck, 'extension_profiles.%s 必须是 mapping' % name,
                file=CONFIG_REL, object=name, field='extension_profiles'))
            continue
        canonical = set(str(x) for x in (profile.get('canonical_keys') or []))
        forbidden = set(str(x) for x in (profile.get('forbidden_new') or []))
        if not canonical:
            issues.append(_issue(
                ck, 'extension_profiles.%s.canonical_keys 为空' % name,
                file=CONFIG_REL, object=name, field='canonical_keys'))
        overlap = canonical & forbidden
        if overlap:
            issues.append(_issue(
                ck, 'extension_profiles.%s canonical/forbidden 冲突：%s'
                    % (name, sorted(overlap)),
                file=CONFIG_REL, object=name, field='forbidden_new'))
    for oid, entry in sorted((cfg.get('objects') or {}).items()):
        if not isinstance(entry, dict):
            continue
        profile = str(entry.get('extension_profile') or '')
        if profile not in profiles:
            issues.append(_issue(
                ck, 'objects.%s.extension_profile 未定义：%r' % (oid, profile),
                file=CONFIG_REL, object=oid, field='extension_profile',
                fix_hint='引用 object_contract.extension_profiles 中已登记 profile'))
    return issues


def _check_oc07(root: Path, index: SchemaIndex, cfg: Dict[str, Any],
                today: _dt.date, strict: bool) -> List[Dict[str, Any]]:
    del today, strict
    ck = 'OC-07'
    issues: List[Dict[str, Any]] = []
    contract = (cfg.get('object_contract') or {}).get('lineage_contract') or {}
    task_keys = [str(x) for x in (contract.get('task') or [])]
    for required in ('inputs.template_id', 'inputs.template_version'):
        if required not in task_keys:
            issues.append(_issue(
                ck, 'lineage_contract.task 缺少固定血缘键 %s' % required,
                file=CONFIG_REL, object='lineage_contract', field='task',
                fix_hint='按 §11.4 声明 tasks 血缘固定键 inputs.template_id/inputs.template_version'))
    workflow_state = str(contract.get('case_type_workflow') or '')
    if workflow_state not in ('wired', 'deprecated'):
        issues.append(_issue(
            ck, 'lineage_contract.case_type_workflow 未闭环（当前 %r）' % workflow_state,
            file=CONFIG_REL, object='lineage_contract', field='case_type_workflow'))
    rec = index.get('task')
    if rec and 'inputs' not in (rec.get('fields') or set()):
        issues.append(_issue(
            ck, 'task schema 缺少 inputs 字段，无法落 template 血缘固定键',
            file=_schema_rel(rec), object='task', field='inputs',
            fix_hint='保留 inputs JSON 扩展列承载 template_id/template_version'))
    child_task = root / 'meta' / 'core' / 'child_task.py'
    if child_task.exists():
        text = child_task.read_text(encoding='utf-8', errors='replace')
        for token in ('template_id', 'template_version', 'workflow_node_id'):
            if token not in text:
                issues.append(_issue(
                    ck, 'child_task 创建路径未写固定血缘键 %s' % token,
                    file='meta/core/child_task.py', object='child_task', field=token))
    return issues


_LEGACY_AUX_ROLES = ('legacy_aux_task', 'job_execution_record')
_LEGACY_AUX_TARGETS = (
    'readonly_until_migration', 'retire', 'merge_into_task', 'deprecate',
    'no_fsm_record')
_LEGACY_TABLE_NAMES = {
    'project_task': 'project_tasks',
    'journey_task': 'journey_tasks',
    'background_tasks': 'background_tasks',
    'task_run': 'task_runs',
}


def _legacy_write_patterns(table: str):
    name = re.escape(table)
    return (
        re.compile(r'(?is)\b(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s+%s\b' % name),
        re.compile(r"(?i)\.(?:insert|update|delete)\(\s*['\"]%s['\"]" % name),
    )


def _scan_legacy_aux_writers(root: Path, tables: Iterable[str]) -> Dict[str, List[str]]:
    """扫描 meta/services 下对 legacy aux 表的写入文件（OC-08 回归守卫）。"""
    result: Dict[str, List[str]] = {}
    services = root / 'meta' / 'services'
    if not services.is_dir():
        return result
    files = sorted(services.rglob('*.py'))
    texts = []
    for path in files:
        texts.append((path.relative_to(root).as_posix(),
                      path.read_text(encoding='utf-8', errors='replace')))
    for table in tables:
        patterns = _legacy_write_patterns(table)
        result[table] = [
            rel for rel, text in texts
            if any(pattern.search(text) for pattern in patterns)]
    return result


def _check_oc08(root: Path, index: SchemaIndex, cfg: Dict[str, Any],
                today: _dt.date, strict: bool) -> List[Dict[str, Any]]:
    """OC-08：旁支任务 M3 决策闭环（四选一 legacy_target + owner/expires + no_fsm）。"""
    del strict
    ck = 'OC-08'
    issues: List[Dict[str, Any]] = []
    obj_contract = cfg.get('object_contract') or {}
    legacy = obj_contract.get('legacy_aux_tasks') or {}
    if not isinstance(legacy, dict) or not legacy:
        return [_issue(ck, 'object_contract.legacy_aux_tasks 未声明',
                       file=CONFIG_REL, object='legacy_aux_tasks',
                       field='legacy_aux_tasks')]
    checklists = obj_contract.get('process_checklists') or {}
    checklist_tables = [
        str(entry.get('table')) for entry in (
            checklists.values() if isinstance(checklists, dict) else [])
        if isinstance(entry, dict) and entry.get('table')]
    writers_scan = _scan_legacy_aux_writers(
        root, [table for table in _LEGACY_TABLE_NAMES.values()]
        + checklist_tables)
    for name, entry in sorted(legacy.items()):
        if not isinstance(entry, dict):
            issues.append(_issue(
                ck, 'legacy_aux_tasks.%s 必须是 mapping' % name,
                file=CONFIG_REL, object=name, field='legacy_aux_tasks'))
            continue
        for key in ('role', 'legacy_target', 'owner', 'expires_on'):
            if not entry.get(key):
                issues.append(_issue(
                    ck, 'legacy_aux_tasks.%s 缺少 %s' % (name, key),
                    file=CONFIG_REL, object=name, field=key,
                    fix_hint='按 §11.4 四选一 legacy_target + owner/expires_on 登记'))
        role = str(entry.get('role') or '')
        if role and role not in _LEGACY_AUX_ROLES:
            issues.append(_issue(
                ck, 'legacy_aux_tasks.%s role=%r 不在白名单 %s'
                    % (name, role, list(_LEGACY_AUX_ROLES)),
                file=CONFIG_REL, object=name, field='role'))
        target = str(entry.get('legacy_target') or '')
        if target and target not in _LEGACY_AUX_TARGETS:
            issues.append(_issue(
                ck, 'legacy_aux_tasks.%s legacy_target=%r 不在决策集合 %s'
                    % (name, target, list(_LEGACY_AUX_TARGETS)),
                file=CONFIG_REL, object=name, field='legacy_target'))
        expires = entry.get('expires_on')
        if expires:
            try:
                exp = _dt.date.fromisoformat(str(expires))
            except ValueError:
                issues.append(_issue(
                    ck, 'legacy_aux_tasks.%s expires_on 非 ISO 日期：%r'
                        % (name, expires),
                    file=CONFIG_REL, object=name, field='expires_on'))
            else:
                if exp < today:
                    issues.append(_issue(
                        ck, 'legacy_aux_tasks.%s 决策已过期（%s < %s）'
                            % (name, expires, today),
                        file=CONFIG_REL, object=name, field='expires_on'))
        if name == 'task_run' and target != 'no_fsm_record':
            issues.append(_issue(
                ck, 'task_run 必须固定 legacy_target=no_fsm_record（当前 %r）' % target,
                file=CONFIG_REL, object='task_run', field='legacy_target'))
        table = _LEGACY_TABLE_NAMES.get(name)
        if table:
            if 'writers' not in entry:
                issues.append(_issue(
                    ck, 'legacy_aux_tasks.%s 缺少 writers 写者白名单' % name,
                    file=CONFIG_REL, object=name, field='writers',
                    fix_hint='按 T3-04 P1 登记允许写该表的服务文件（只减不增）'))
            else:
                allowed = set(str(x) for x in (entry.get('writers') or []))
                for rel in writers_scan.get(table, []):
                    if rel not in allowed:
                        issues.append(_issue(
                            ck, '%s 写入 legacy 表 %s，但不在 writers 白名单（新代码不得依赖旁支表）'
                                % (rel, table),
                            file=rel, object=name, field='writers',
                            fix_hint='改走 child_task.ensure_task/tasks 或申请白名单评审（只减不增）'))
        forbidden = [str(x) for x in (entry.get('forbidden_fields') or [])]
        if forbidden:
            rec = index.get(name)
            if rec is not None:
                fields = rec.get('fields') or set()
                for field_name in forbidden:
                    if field_name in fields:
                        issues.append(_issue(
                            ck, '%s 不得新增执行内核字段 %s（流程清单项，非执行任务）'
                                % (name, field_name),
                            file=_schema_rel(rec), object=name,
                            field=field_name,
                            fix_hint='流程清单项不挂执行器/工序；如需执行能力请建 tasks 行并回指'))
    # [PTOM J5] 流程清单项（archetype=process_checklist，如 journey_task）：
    # 写口白名单 + 禁扩执行字段扫描（迁移出 legacy_aux_tasks 后仍需守）。
    if not isinstance(checklists, dict):
        issues.append(_issue(
            ck, 'object_contract.process_checklists 必须是 mapping',
            file=CONFIG_REL, object='process_checklists',
            field='process_checklists'))
        checklists = {}
    objects = cfg.get('objects') or {}
    declared_objects = {
        oid for oid, entry in objects.items()
        if isinstance(entry, dict)
        and entry.get('archetype') == 'process_checklist'}
    for oid in sorted(declared_objects - set(checklists)):
        issues.append(_issue(
            ck, 'process_checklist 对象 %s 未在 object_contract.process_checklists 登记写口白名单' % oid,
            file=CONFIG_REL, object=oid, field='process_checklists'))
    for name, entry in sorted(checklists.items()):
        if not isinstance(entry, dict):
            issues.append(_issue(
                ck, 'process_checklists.%s 必须是 mapping' % name,
                file=CONFIG_REL, object=name, field='process_checklists'))
            continue
        obj_entry = objects.get(name) or {}
        if obj_entry.get('archetype') != 'process_checklist':
            issues.append(_issue(
                ck, 'process_checklists.%s 必须对应 objects.%s.archetype=process_checklist' % (name, name),
                file=CONFIG_REL, object=name, field='archetype'))
        if name in legacy:
            issues.append(_issue(
                ck, 'process_checklists.%s 不得同时登记在 legacy_aux_tasks' % name,
                file=CONFIG_REL, object=name, field='legacy_aux_tasks'))
        for key in ('table', 'owner', 'expires_on'):
            if not entry.get(key):
                issues.append(_issue(
                    ck, 'process_checklists.%s 缺少 %s' % (name, key),
                    file=CONFIG_REL, object=name, field=key))
        expires = entry.get('expires_on')
        if expires:
            try:
                exp = _dt.date.fromisoformat(str(expires))
            except ValueError:
                issues.append(_issue(
                    ck, 'process_checklists.%s expires_on 非 ISO 日期：%r' % (name, expires),
                    file=CONFIG_REL, object=name, field='expires_on'))
            else:
                if exp < today:
                    issues.append(_issue(
                        ck, 'process_checklists.%s 登记已过期（%s < %s）' % (name, expires, today),
                        file=CONFIG_REL, object=name, field='expires_on'))
        table = str(entry.get('table') or '')
        if table:
            if 'writers' not in entry:
                issues.append(_issue(
                    ck, 'process_checklists.%s 缺少 writers 写者白名单' % name,
                    file=CONFIG_REL, object=name, field='writers'))
            else:
                allowed = set(str(x) for x in (entry.get('writers') or []))
                for rel in writers_scan.get(table, []):
                    if rel not in allowed:
                        issues.append(_issue(
                            ck, '%s 写入流程清单表 %s，但不在 process_checklists.%s.writers 白名单'
                                % (rel, table, name),
                            file=rel, object=name, field='writers',
                            fix_hint='流程清单项写口唯一（journey_service）；新代码请走对应服务'))
        forbidden = [str(x) for x in (entry.get('forbidden_fields') or [])]
        if forbidden:
            rec = index.get(name)
            if rec is not None:
                fields = rec.get('fields') or set()
                for field_name in forbidden:
                    if field_name in fields:
                        issues.append(_issue(
                            ck, '%s 不得新增执行内核字段 %s（流程清单项，非执行任务）'
                                % (name, field_name),
                            file=_schema_rel(rec), object=name,
                            field=field_name,
                            fix_hint='流程清单项不挂执行器/工序；如需执行能力请建 tasks 行并回指'))
    # P3：project_task 已移出 legacy_aux_tasks、定为计划层对象（plan_node）；
    # 服务层不得再隐式直写 project_tasks（只允许 BO 写入入口/显式引用已有任务）。
    for rel in writers_scan.get('project_tasks', []):
        issues.append(_issue(
            ck, '%s 直写计划层表 project_tasks（P3 停写：project_task 已非旁支任务表）'
                % rel,
            file=rel, object='project_task', field='writers',
            fix_hint='删除隐式建任务路径；项目段须显式引用计划层已存在的 project_task_id'))
    return issues


_APPROVAL_WRITE_PATTERNS = (
    re.compile(r'(?is)\bUPDATE\s+[^;]{0,1200}?\bapproval_status\s*='),
    re.compile(r"\[\s*['\"]approval_status['\"]\s*\]\s*="),
    re.compile(r'\.approval_status\s*='),
    re.compile(r"['\"]approval_status['\"]\s*:"),
)

# [AC-13] 业务域服务直接 import 审批引擎即违规（白名单见
# ptom_governance.governance_approval_imports.allowed_importers）
_GOVERNANCE_APPROVAL_IMPORT_RE = re.compile(
    r'(?m)^\s*(?:from|import)\s+meta\.services\.approval_service\b'
    r'|^\s*from\s+meta\.services\s+import\s+[^\n]*\bapproval_service\b')


def _resolve_dotted(data: Any, dotted: str) -> Any:
    cur = data
    for part in dotted.split('.'):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def _scan_approval_status_files(root: Path) -> Dict[str, bool]:
    """扫描 meta/services 中对 approval_status 的引用：{相对路径: 是否命中写模式}。"""
    services = root / 'meta' / 'services'
    result: Dict[str, bool] = {}
    if not services.is_dir():
        return result
    for path in sorted(services.glob('*.py')):
        text = path.read_text(encoding='utf-8', errors='replace')
        if 'approval_status' not in text:
            continue
        writes = any(rx.search(text) for rx in _APPROVAL_WRITE_PATTERNS)
        result[path.relative_to(root).as_posix()] = writes
    return result


def _scan_governance_approval_imports(root: Path) -> List[str]:
    """[AC-13] 扫描业务域服务对审批引擎（meta.services.approval_service）的 import。

    审批引擎属控制面：业务域服务必须经审批任务/适配器间接消费，禁止直接 import
    ApprovalService 绕过 PTOM-09 适配器纪律。返回违规文件相对路径列表。
    """
    services = root / 'meta' / 'services'
    offenders: List[str] = []
    if not services.is_dir():
        return offenders
    for path in sorted(services.glob('*.py')):
        text = path.read_text(encoding='utf-8', errors='replace')
        if 'approval_service' not in text:
            continue
        if _GOVERNANCE_APPROVAL_IMPORT_RE.search(text):
            offenders.append(path.relative_to(root).as_posix())
    return offenders


def _approval_candidates(index: SchemaIndex, cfg: Dict[str, Any]) -> set:
    non_approval = set(str(k) for k in (
        (cfg.get('approval_waivers') or {}).get('non_approval_domain_actions') or {}))
    candidates: set = set()
    for rec in index.all():
        raw = rec.get('raw') or {}
        if raw.get('approval'):
            continue
        oid = str(rec.get('id') or raw.get('id') or '')
        if oid in non_approval:
            continue
        actions: set = set()
        for transition in raw.get('transitions') or []:
            if isinstance(transition, dict) and transition.get('action'):
                actions.add(str(transition['action']).strip().lower())
        for state in raw.get('states') or []:
            if not isinstance(state, dict):
                continue
            for action in state.get('actions') or []:
                if isinstance(action, dict) and action.get('id'):
                    actions.add(str(action['id']).strip().lower())
                elif isinstance(action, str):
                    actions.add(action.strip().lower())
        fields = set(str(x) for x in (rec.get('fields') or set()))
        if actions & {'approve', 'reject'} \
                or fields & {'approval_status', 'approval_instance_id'}:
            candidates.add(oid)
    return candidates


def _check_ptom09(root: Path, index: SchemaIndex, cfg: Dict[str, Any],
                  today: _dt.date, strict: bool) -> List[Dict[str, Any]]:
    del strict
    ck = 'PTOM-09'
    issues: List[Dict[str, Any]] = []
    waiver_cfg = cfg.get('approval_waivers') or {}
    source_file = str(waiver_cfg.get('source_file') or '')
    source_key = str(waiver_cfg.get('source_key') or '')
    valid_decisions = set(str(x) for x in (waiver_cfg.get('valid_decisions') or []))
    hygiene = [str(x) for x in (waiver_cfg.get('hygiene_fields') or [])]
    registry: Dict[str, Dict[str, Any]] = {}
    if not source_file or not source_key:
        issues.append(_issue(
            ck, 'approval_waivers 缺少 source_file/source_key（不得复制第二份豁免清单）',
            file=CONFIG_REL, object='approval_waivers', field='source_file'))
    else:
        path = root / source_file
        if not path.exists():
            issues.append(_issue(
                ck, 'approval_waivers.source_file 不存在：%s' % source_file,
                file=CONFIG_REL, object='approval_waivers', field='source_file'))
        else:
            doc = runtime.load_yaml_file(path)
            entries = _resolve_dotted(doc, source_key)
            if not isinstance(entries, list):
                issues.append(_issue(
                    ck, '%s#%s 缺失或非列表' % (source_file, source_key),
                    file=source_file, object='approval_waivers', field=source_key))
                entries = []
            entries = list(entries)
            # [DTBO-M7 2026-12-25] 对象 YAML approval.exemption 并入同一校验
            # （配置 approval.decision_exemptions 可清零，对象声明为单一事实）。
            schema_dir = root / 'meta' / 'schemas'
            if schema_dir.is_dir():
                for schema_path in sorted(schema_dir.glob('*.yaml')):
                    if schema_path.name.startswith('_'):
                        continue
                    raw_doc = runtime.load_yaml_file(schema_path) or {}
                    if not isinstance(raw_doc, dict):
                        continue
                    approval = raw_doc.get('approval')
                    exemption = approval.get('exemption') \
                        if isinstance(approval, dict) else None
                    if not isinstance(exemption, dict) or not exemption.get('decision'):
                        continue
                    item = dict(exemption)
                    item['object'] = str(raw_doc.get('id') or schema_path.stem)
                    entries.append(item)
            if not valid_decisions:
                issues.append(_issue(
                    ck, 'approval_waivers.valid_decisions 未声明', file=CONFIG_REL,
                    object='approval_waivers', field='valid_decisions'))
            if not hygiene:
                issues.append(_issue(
                    ck, 'approval_waivers.hygiene_fields 未声明', file=CONFIG_REL,
                    object='approval_waivers', field='hygiene_fields'))
            for entry in entries:
                if not isinstance(entry, dict):
                    issues.append(_issue(
                        ck, 'decision_exemptions 条目必须是 mapping',
                        file=source_file, object='decision_exemptions',
                        field='entries'))
                    continue
                oid = str(entry.get('object') or '')
                if not oid:
                    issues.append(_issue(
                        ck, 'decision_exemptions 条目缺少 object',
                        file=source_file, object='decision_exemptions', field='object'))
                    continue
                decision = entry.get('decision')
                if valid_decisions and decision not in valid_decisions:
                    issues.append(_issue(
                        ck, '豁免对象 %s decision 非法：%r' % (oid, decision),
                        file=source_file, object=oid, field='decision',
                        fix_hint='decision 必须是 %s 之一' % sorted(valid_decisions)))
                for key in hygiene:
                    if not str(entry.get(key) or '').strip():
                        issues.append(_issue(
                            ck, '豁免对象 %s 缺少卫生字段 %s' % (oid, key),
                            file=source_file, object=oid, field=key))
                expires = str(entry.get('expires_on') or '')
                if expires:
                    try:
                        expires_date = _dt.date.fromisoformat(expires[:10])
                    except ValueError:
                        issues.append(_issue(
                            ck, '豁免对象 %s expires_on 非法：%r' % (oid, expires),
                            file=source_file, object=oid, field='expires_on'))
                    else:
                        if expires_date < today:
                            issues.append(_issue(
                                ck, '豁免对象 %s 已于 %s 过期' % (oid, expires),
                                file=source_file, object=oid, field='expires_on',
                                fix_hint='重新评审并更新豁免，或使其接入统一审批'))
                if not (root / 'meta' / 'schemas' / ('%s.yaml' % oid)).exists():
                    issues.append(_issue(
                        ck, '豁免对象 %s 无对应 schema（悬空豁免）' % oid,
                        file=source_file, object=oid, field='object'))
                registry[oid] = entry
            for oid in sorted(_approval_candidates(index, cfg) - set(registry)):
                issues.append(_issue(
                    ck, '审批候选对象 %s 未纳入顶层 approval 声明或 decision_exemptions' % oid,
                    file='meta/schemas/%s.yaml' % oid, object=oid,
                    field='approval-exemption',
                    fix_hint='加 approval 声明，或在 domain_tx_bo_governance.approval.decision_exemptions 登记分类/理由'))

    # 报销 PF-02：已统一走 approval_workflow_service 适配器（内部委托 DocumentApprovalResolver + ApprovalTaskService）；
    # 本门禁禁止回退到经理直查/自建审批任务路径。
    for rel in ('meta/services/expense_service.py', 'meta/services/expense_advance_service.py'):
        path = root / rel
        if path.exists():
            text = path.read_text(encoding='utf-8', errors='replace')
            if 'approval_flow._create_approval_task' in text or 'ApprovalTaskService.create_task' in text:
                issues.append(_issue(
                    ck, '%s 回退了自建审批任务路径（应走 approval_workflow_service 适配器）' % rel,
                    file=rel, object=rel.rsplit('/', 1)[-1], field='approval-task'))

    # 流程实例审批模式：self_review_logged 必须对应 custom_domain_approval 豁免
    mode = str((cfg.get('process_instance') or {}).get('approval_mode') or '')
    if mode not in ('outsourced', 'self_review_logged'):
        issues.append(_issue(
            ck, 'process_instance.approval_mode 非法：%r' % mode, file=CONFIG_REL,
            object='process_instance', field='approval_mode',
            fix_hint='显式声明 outsourced 或 self_review_logged'))
    elif mode == 'self_review_logged':
        entry = registry.get('process_instance')
        if not entry or entry.get('decision') != 'custom_domain_approval':
            issues.append(_issue(
                ck, 'process_instance 声明 self_review_logged，但 decision_exemptions 未登记 custom_domain_approval',
                file=source_file, object='process_instance', field='approval_mode'))

    # approval_status 投影读写纪律（PT-09/G9）
    proj = (cfg.get('projection_fields') or {}).get('approval_status') or {}
    allowed_writers = set(str(x) for x in (proj.get('allowed_writers') or []))
    allowed_readers = set(str(x) for x in (proj.get('allowed_readers') or []))
    if not allowed_writers or not allowed_readers:
        issues.append(_issue(
            ck, 'projection_fields.approval_status 读写基线未声明（allowed_writers/allowed_readers）',
            file=CONFIG_REL, object='approval_status', field='projection_fields'))
    scanned = _scan_approval_status_files(root)
    for rel, is_writer in sorted(scanned.items()):
        if rel not in allowed_readers and rel not in allowed_writers:
            issues.append(_issue(
                ck, '%s 引用了 approval_status 但未登记读面基线' % rel,
                file=rel, object='approval_status', field='unregistered-reader',
                fix_hint='业务前置/展示只读需登记 allowed_readers（只减不增）；审批判定禁止读 approval_status'))
        if is_writer and rel not in allowed_writers:
            issues.append(_issue(
                ck, '%s 写入 approval_status 但不在 allowed_writers' % rel,
                file=rel, object='approval_status', field='unregistered-writer',
                fix_hint='改为审批/投影写面维护；新增写文件须登记并经 PTOM-09 审核'))

    # [AC-13] 业务域禁止直接 import 审批引擎（治理/控制面白名单除外）
    gov_imports = (cfg.get('governance_approval_imports') or {})
    allowed_importers = set(
        str(x) for x in (gov_imports.get('allowed_importers') or []))
    if not allowed_importers:
        issues.append(_issue(
            ck, 'governance_approval_imports.allowed_importers 未声明（控制面白名单）',
            file=CONFIG_REL, object='approval_service',
            field='governance-approval-imports'))
    for rel in _scan_governance_approval_imports(root):
        if rel not in allowed_importers:
            issues.append(_issue(
                ck, '%s 直接 import meta.services.approval_service（审批引擎属控制面，'
                    '业务域须走审批任务/适配器）' % rel,
                file=rel, object='approval_service',
                field='forbidden-approval-import',
                fix_hint='业务域消费审批能力改走 approval_workflow_service / '
                         'DocumentApprovalResolver 适配器；确属控制面的文件在 '
                         'governance_approval_imports.allowed_importers 登记'))
    return issues


def _alias_check(ck: str, source, root: Path, index: SchemaIndex,
                 cfg: Dict[str, Any], today: _dt.date, strict: bool) -> List[Dict[str, Any]]:
    """OC-09/OC-10 别名：只引用 PTOM-09/PTOM-10 单一实现，不重复逻辑（MD-17）。"""
    issues: List[Dict[str, Any]] = []
    for item in source(root, index, cfg, today, strict):
        cloned = dict(item)
        cloned['rule_id'] = ck
        cloned['check_id'] = ck
        issues.append(cloned)
    return issues


def _check_oc09(root: Path, index: SchemaIndex, cfg: Dict[str, Any],
                today: _dt.date, strict: bool) -> List[Dict[str, Any]]:
    return _alias_check('OC-09', _check_ptom09, root, index, cfg, today, strict)


def _check_oc10(root: Path, index: SchemaIndex, cfg: Dict[str, Any],
                today: _dt.date, strict: bool) -> List[Dict[str, Any]]:
    return _alias_check('OC-10', _check_ptom10, root, index, cfg, today, strict)


_CHECKERS = {
    'PTOM-01': _check_ptom01, 'PTOM-02': _check_ptom02, 'PTOM-03': _check_ptom03,
    'PTOM-04': _check_ptom04,
    'PTOM-05': _check_ptom05, 'PTOM-06': _check_ptom06, 'PTOM-07': _check_ptom07,
    'PTOM-08': _check_ptom08,
    'PTOM-09': _check_ptom09, 'PTOM-10': _check_ptom10, 'PTOM-11': _check_ptom11, 'PTOM-12': _check_ptom12,
    'OC-01': _check_oc01, 'OC-02': _check_oc02, 'OC-03': _check_oc03,
    'OC-04': _check_oc04, 'OC-05': _check_oc05, 'OC-06': _check_oc06,
    'OC-07': _check_oc07, 'OC-08': _check_oc08,
    'OC-09': _check_oc09, 'OC-10': _check_oc10,
}


# ───────────────────────────── 调度/基线/CLI ─────────────────────────────

def scan_task_derivation(root: Path) -> Dict[str, set]:
    """对外暴露：供架构守卫测试读取（T0-07）。"""
    return _scan_task_derivation(root)


def scan_event_direct_writes(root: Path) -> Dict[str, set]:
    return _scan_event_direct_writes(root)


def run_gate(root: Path, *, changed_only: bool = False, base: str = 'HEAD',
             checks: Optional[Sequence[str]] = None, strict: bool = False) -> Dict[str, Any]:
    root = Path(root).resolve()
    today = _dt.date.today()
    try:
        cfg = _load_config(root)
    except Exception as exc:  # noqa: BLE001
        raise ValueError('配置加载失败: %s' % exc)
    index = SchemaIndex(root)
    explicit = [str(item).strip() for item in (checks or []) if str(item).strip()]
    unknown = [item for item in explicit if item not in RULES]
    if unknown:
        raise ValueError('未知检查 ID: %s（允许 PTOM-01..PTOM-12/OC-01..OC-10）'
                         % ','.join(unknown))
    selected = explicit or list(RULES)
    baselines = load_baselines(root, _BASELINE_SPEC)
    entries_by_seg = {segment: list(baselines.get(segment) or []) for segment in RULES}
    matched_by_seg: Dict[str, set] = {segment: set() for segment in RULES}

    changed = runtime.changed_files(root, base) if changed_only else None
    checks_report: Dict[str, Dict[str, Any]] = {}
    all_issues: List[Dict[str, Any]] = []
    extra_issues: List[Dict[str, Any]] = list(
        baseline_meta_issues(baselines, spec=_BASELINE_SPEC, today=today))
    growth_issues, growth_status = baseline_growth_issues(
        root, _BASELINE_SPEC, base, baselines, today=today)
    extra_issues.extend(growth_issues)
    stale_issues: List[Dict[str, Any]] = []
    skipped_checks: List[str] = []
    not_run_checks: List[str] = []

    for rule_id in selected:
        if rule_id not in IMPLEMENTED or rule_id not in _CHECKERS:
            reason = '规则尚未实现（计划批次 %s）' % DEFERRED_BATCH.get(rule_id, '后续批次')
            if explicit:
                checks_report[rule_id] = {
                    'status': 'not_run', 'errors': 0, 'warnings': 0,
                    'baselines': 0, 'reason': reason}
                not_run_checks.append(rule_id)
            else:
                checks_report[rule_id] = {
                    'status': 'skipped', 'errors': 0, 'warnings': 0,
                    'baselines': 0, 'reason': reason}
                skipped_checks.append(rule_id)
            continue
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
    strict_blocked = bool(strict and skipped_checks)
    ok = (errors_total == 0) and (not not_run_checks) and (not strict_blocked)
    return {
        'version': runtime.CONTRACT_VERSION,
        'tool': 'ptom_gate',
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
            'stale': len(stale_issues),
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
            line += ' errors=%d warnings=%d baselines=%d' % (
                check.get('errors', 0), check.get('warnings', 0),
                check.get('baselines', 0))
        print(line)
    for issue in report.get('issues') or []:
        if issue.get('baseline_hit') or issue.get('severity') == 'INFO':
            continue
        print('    - [%s] %s: %s | fix: %s' % (
            issue.get('rule_id'), issue.get('file') or '-',
            issue.get('message'), issue.get('fix_hint')))


def _emit_baseline(report: Dict[str, Any], today: _dt.date) -> str:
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
    lines = ['# PTOM 基線草稿（需人工逐条审核后落盘）', 'version: 1']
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
    parser = argparse.ArgumentParser(description='PTOM 平台任务/案例/工作流对象层门禁（M0）')
    parser.add_argument('--root', default='')
    parser.add_argument('--changed-only', action='store_true')
    parser.add_argument('--base', default='HEAD')
    parser.add_argument('--check', default='', help='逗号分隔检查 ID（PTOM-01..12/OC-01..10）')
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
        print('ptom_gate 运行异常: %s' % exc, file=sys.stderr)
        return 2
    if args.emit_baseline:
        print(_emit_baseline(report, _dt.date.today()))
        return 0
    if args.json:
        runtime.emit_report(report, args.json)
    else:
        _print_report(report)
    return runtime.report_exit_code(report)


if __name__ == '__main__':
    sys.exit(main())
