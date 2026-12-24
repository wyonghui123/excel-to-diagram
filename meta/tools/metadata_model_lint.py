# -*- coding: utf-8 -*-
"""[OMC-M2 2026-12-22] 元数据模型 lint（元数据规范 §12.4 L-M1~L-M8）。

作用域：组织域 schema 集合（``meta/schemas/org*.yaml`` 与 ``employee.yaml`` 中
带对象 ``id`` 的声明）。非对象声明文件（如 ``org_scope_exemptions.yaml``）跳过。
视图对象（``object_type: view``）豁免表级规则（L-M3/L-M4/L-M5/L-M8）。

规则：
- L-M1 未建模键 fail-closed（对象/字段/关系/守卫/状态/迁移/投影/生命周期等）
- L-M2 声明键必须有登记消费者，且值合法（废弃/投影/语义角色/生命周期）
- L-M3 非视图对象必须声明 tenancy，且与 tenant_tables_generated 注册表一致
- L-M4 主数据对象治理对齐（master_data_profile / deletion_policy / mastered_by）
- L-M5 含 status 字段对象必须声明 states/transitions（或显式豁免）且引用合法
- L-M6 枚举单源 parity（注册表 ↔ seed ↔ schema inline ↔ org_domain.yaml 策略）
- L-M7 UI 语义（废弃/投影/生命周期只读 + 兼容投影不得做主筛选维度）
- L-M8 外键列覆盖（``*_id`` 必须有 relation source_field 或显式豁免）

用法::

    python -m meta.tools.metadata_model_lint
    python -m meta.tools.metadata_model_lint --json
    python -m meta.tools.org_model_lint --json

退出码：0 通过；1 存在违规。
"""
from __future__ import annotations

import argparse
import importlib
import json
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from meta.core import declaration_consumers, declaration_schema  # noqa: E402
from meta.core import yaml_compat as yaml  # noqa: E402
from meta.core.yaml_loader import get_yaml_schema_dir  # noqa: E402

RULES = ('L-M1', 'L-M2', 'L-M3', 'L-M4', 'L-M5', 'L-M6', 'L-M7', 'L-M8',
         'L-M9', 'L-M10',
         'ORG-REL-01', 'ORG-REL-02', 'ORG-REL-03', 'ORG-REL-04', 'ORG-REL-05')

#: 规则元数据（MD-META-05：ssot_lint 统一输出 rules[]，新增规则必须同步登记）
RULE_META: Dict[str, Dict[str, str]] = {
    'L-M1': {'severity': 'ERROR', 'owner': 'platform-metadata',
             'source': 'meta/tools/metadata_model_lint.py'},
    'L-M2': {'severity': 'ERROR', 'owner': 'platform-metadata',
             'source': 'meta/tools/metadata_model_lint.py'},
    'L-M3': {'severity': 'ERROR', 'owner': 'platform-metadata',
             'source': 'meta/tools/metadata_model_lint.py'},
    'L-M4': {'severity': 'ERROR', 'owner': 'platform-metadata',
             'source': 'meta/tools/metadata_model_lint.py'},
    'L-M5': {'severity': 'ERROR', 'owner': 'platform-metadata',
             'source': 'meta/tools/metadata_model_lint.py'},
    'L-M6': {'severity': 'ERROR', 'owner': 'platform-metadata',
             'source': 'meta/tools/metadata_model_lint.py'},
    'L-M7': {'severity': 'ERROR', 'owner': 'platform-metadata',
             'source': 'meta/tools/metadata_model_lint.py'},
    'L-M8': {'severity': 'ERROR', 'owner': 'platform-metadata',
             'source': 'meta/tools/metadata_model_lint.py'},
    # [MD-TARGET P0-2 2026-12-23] 系统对象声明合法性与三分类互斥（单一真源 masterdata_target_contract）
    'L-M9': {'severity': 'ERROR', 'owner': 'masterdata-governance',
             'source': 'meta/core/masterdata_target_contract.py'},
    'L-M10': {'severity': 'ERROR', 'owner': 'masterdata-governance',
              'source': 'meta/core/masterdata_target_contract.py'},
    # [ORG-ALIGN-P0-4 2026-12-23] 组织关系对齐规则（实现单一真源 org_relation_contract）
    **{
        rule: {'severity': 'ERROR', 'owner': 'platform-org',
               'source': 'meta/core/org_relation_contract.py'}
        for rule in ('ORG-REL-01', 'ORG-REL-02', 'ORG-REL-03',
                     'ORG-REL-04', 'ORG-REL-05')
    },
}

#: 组织域 schema 文件标签（与 validate_ui_view_config 作用域一致）
_DOMAIN_LABELS = ('employee.yaml',)
#: 非对象声明文件（顶层无对象 id）
_NON_OBJECT_FILES = frozenset({'org_scope_exemptions.yaml'})

#: 字段层已建模键（yaml_loader.parse_field / parse_value_help / schema_generator / OMC-M0）
FIELD_MODEL_KEYS = frozenset({
    'id', 'name', 'type', 'db_column', 'required', 'unique', 'nullable',
    'default', 'description', 'max_length', 'pattern', 'enum_values',
    'semantics', 'ui', 'value_help',
    # [REL-C 2026-12-23] 字段级引用豁免理由 + 治理元数据
    'relation_exempt_reason', 'relation_exempt_owner', 'relation_exempt_expiry',
    # OMC-M0 元数据键
    'deprecated', 'deprecated_since', 'deprecated_message',
    'projection_source', 'semantic_role', 'snapshot_source',
    'computation', 'computed',
    # parse_field 既有可读键
    'type_spec', 'storage', 'source', 'permission', 'redundancy',
    'derive_from_object', 'derive_from_field', 'derive_rule', 'compute_expr',
    'is_hierarchy_path', 'hierarchy_separator', 'constraints',
    # [ITEM-LOC 2026-12-23] 字段多态位置引用 profile / 条件允许
    'reference_profile', 'allowed_when',
})

from meta.core import tenancy as _tenancy_core  # noqa: E402

#: [tenant-bo M0 2026-12-24] 合法 tenancy 值单一真源 = tenancy_policy.states
VALID_TENANCY = frozenset(_tenancy_core.load_tenancy_policy()['states'])

#: [MD-META-06 2026-12-23] L-M4 / L-M5 豁免已迁移至统一豁免载体
#: `meta/schemas/org_scope_exemptions.yaml` 的 `metadata_exemptions[]`
#: （带 rule/object/field/reason/owner/expiry，由 exemption_registry 校验）。

#: [REL-C 2026-12-23] L-M8 旧硬编码豁免已迁移至字段 relation_exempt_reason
#: （18 条 org 字段豁免带理由落盘 schema，由共享 relation_contract 校验）。

#: L-M8 必须声明非空 relations 的核心关系对象
CORE_RELATION_OBJECTS = frozenset({'org_unit', 'org_member', 'org_functions'})

#: 审计系统列（不再作为业务字段声明），允许作为 relation.source_field 引用
_AUDIT_LINK_COLUMNS = frozenset({'created_by', 'updated_by', 'deleted_by'})

_FIELD_CONSUMERS = (
    # (字段键, consumers kind, consumers key)
    ('deprecated', 'field', 'deprecated'),
    ('deprecated_since', 'field', 'deprecated_since'),
    ('deprecated_message', 'field', 'deprecated_message'),
    ('semantic_role', 'field', 'semantic_role'),
    ('projection_source', 'field_projection', None),
    ('snapshot_source', 'field_snapshot', None),
)
_OBJECT_CONSUMERS = (
    ('deprecated', 'bo', 'deprecated'),
    ('deprecated_since', 'bo', 'deprecated_since'),
    ('deprecated_message', 'bo', 'deprecated_message'),
    ('lifecycle', 'bo', 'lifecycle'),
    ('legacy_registry', 'bo', 'legacy_registry'),
    ('parity_registry', 'bo', 'parity_registry'),
    ('write_owners', 'bo', 'write_owners'),
)

_RESOLVED_CACHE: Dict[str, bool] = {}


def _is_domain_label(label: Any) -> bool:
    name = Path(str(label or '')).name
    return name.startswith('org') or name in _DOMAIN_LABELS


def _is_domain_doc(label: Any, raw: Any) -> bool:
    if not isinstance(raw, dict):
        return False
    if Path(str(label or '')).name in _NON_OBJECT_FILES:
        return False
    if _is_domain_label(label):
        return True
    oid = str(raw.get('id') or '')
    return oid == 'employee' or oid.startswith('org')


def _iter_docs(docs, schema_dir: Optional[str] = None) -> List[Tuple[str, Dict[str, Any]]]:
    """加载（或规范化传入的）组织域 schema 文档列表。"""
    items: List[Tuple[str, Dict[str, Any]]] = []
    if docs is not None:
        for label, raw in docs:
            if _is_domain_doc(label, raw):
                items.append((str(label), raw))
        return items
    directory = Path(schema_dir) if schema_dir else Path(get_yaml_schema_dir())
    for path in sorted(directory.glob('*.yaml')):
        if not (path.name.startswith('org') or path.name in _DOMAIN_LABELS):
            continue
        if path.name in _NON_OBJECT_FILES:
            continue
        try:
            raw = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
        except Exception as exc:  # noqa: BLE001 - 解析失败按 L-M1 上报
            items.append((path.name, {'__yaml_error__': str(exc)}))
            continue
        if isinstance(raw, dict):
            items.append((path.name, raw))
    return items


def _iter_fields(raw: Dict[str, Any]) -> Iterable[Dict[str, Any]]:
    for field in raw.get('fields') or ():
        if isinstance(field, dict):
            yield field


def _field_id(field: Dict[str, Any]) -> str:
    return str(field.get('id') or '')


def _enum_values(field: Dict[str, Any]) -> List[str]:
    values = []
    for item in field.get('enum_values') or ():
        if isinstance(item, dict):
            value = item.get('value')
            values.append(str(value if value is not None else item.get('code') or ''))
        else:
            values.append(str(item))
    return values


def _is_view(raw: Dict[str, Any]) -> bool:
    return str(raw.get('object_type') or '') == 'view' or bool(raw.get('view_definition'))


def _resolve_consumer_path(dotted: str) -> bool:
    """校验消费者登记路径可解析（模块或模块.属性）。"""
    if dotted in _RESOLVED_CACHE:
        return _RESOLVED_CACHE[dotted]
    parts = str(dotted).split('.')
    ok = False
    for cut in range(len(parts), 0, -1):
        module_name = '.'.join(parts[:cut])
        try:
            module = importlib.import_module(module_name)
        except Exception:  # noqa: BLE001
            continue
        if cut == len(parts):
            ok = True
            break
        obj: Any = module
        try:
            for part in parts[cut:]:
                obj = getattr(obj, part)
            ok = True
        except AttributeError:
            ok = False
        break
    _RESOLVED_CACHE[dotted] = ok
    return ok


def _field_keys(raw: Dict[str, Any]) -> Set[str]:
    return {str(f.get('id')) for f in _iter_fields(raw) if f.get('id')}


def _enum_registry() -> Tuple[Dict[str, List[str]], List[str]]:
    """合并枚举注册表：org_domain_enums + v475 + v185 seed。

    返回 ``(registry, problems)``；重复定义/空枚举/重复 code 记入 problems。
    """
    registry: Dict[str, List[str]] = {}
    source_of: Dict[str, str] = {}
    problems: List[str] = []
    sources = (
        ('meta.core.org_domain_enums', 'ENUMS'),
        ('meta.migrations.v475__hcm_core_enums', 'ENUMS'),
        ('meta.migrations.v185__employee_master', 'ENUM_SEEDS'),
    )
    for module_name, attr in sources:
        try:
            module = importlib.import_module(module_name)
        except Exception as exc:  # noqa: BLE001
            problems.append('枚举源 %s 无法导入: %s' % (module_name, exc))
            continue
        entries = getattr(module, attr, None) or ()
        for row in entries:
            if not isinstance(row, (list, tuple)) or len(row) < 3:
                problems.append('%s.%s 枚举行结构非法: %r' % (module_name, attr, row))
                continue
            type_id = str(row[0])
            values = row[3] if len(row) >= 4 and isinstance(row[3], (list, tuple)) else row[2]
            codes: List[str] = []
            for value in values or ():
                if isinstance(value, dict):
                    code = value.get('code') or value.get('value')
                elif isinstance(value, (list, tuple)):
                    code = value[0] if value else ''
                else:
                    code = value
                codes.append(str(code))
            if not codes:
                problems.append('枚举 %s（%s）无取值' % (type_id, module_name))
            if len(set(codes)) != len(codes):
                problems.append('枚举 %s（%s）存在重复 code' % (type_id, module_name))
            if type_id in registry:
                problems.append('枚举类型 %s 在 %s 与 %s 重复定义' % (
                    type_id, source_of[type_id], module_name))
                continue
            registry[type_id] = codes
            source_of[type_id] = module_name
    return registry, problems


class _Collector:
    def __init__(self) -> None:
        self.violations: List[Dict[str, Any]] = []
        self.exemptions: List[Dict[str, Any]] = []

    def add(self, rule: str, source: str, obj: str, path: str, message: str) -> None:
        self.violations.append({
            'rule': rule,
            'source': source,
            'object': obj,
            'path': path,
            'message': message,
        })

    def exempt(self, rule: str, obj: str, reason: str, path: str = '',
               owner: str = '', expiry: str = '') -> None:
        self.exemptions.append({
            'rule': rule,
            'object': obj,
            'path': path,
            'reason': reason,
            'owner': owner,
            'expiry': expiry,
        })


def _check_l1(label: str, raw: Dict[str, Any], oid: str, col: _Collector) -> None:
    """L-M1 未建模键 fail-closed。"""
    if '__yaml_error__' in raw:
        col.add('L-M1', label, oid, '<yaml>', 'YAML 解析失败: %s' % raw['__yaml_error__'])
        return
    bo_keys = declaration_schema.KNOWN_KEYS['bo']
    for key in raw:
        if key not in bo_keys:
            col.add('L-M1', label, oid, str(key), '未建模的对象顶层键: %s' % key)
    projection_keys = declaration_schema.KNOWN_KEYS['field_projection']
    snapshot_keys = declaration_schema.KNOWN_KEYS['field_snapshot']
    lifecycle_keys = declaration_schema.KNOWN_KEYS['object_lifecycle']
    for field in _iter_fields(raw):
        fid = _field_id(field)
        for key in field:
            if key not in FIELD_MODEL_KEYS:
                col.add('L-M1', label, oid, 'fields.%s.%s' % (fid, key),
                        '未建模的字段键: %s' % key)
        for key, allowed, kind in (
            ('projection_source', projection_keys, 'field_projection'),
            ('snapshot_source', snapshot_keys, 'field_snapshot'),
        ):
            block = field.get(key)
            if isinstance(block, dict):
                for subkey in block:
                    if subkey not in allowed:
                        col.add('L-M1', label, oid, 'fields.%s.%s.%s' % (fid, key, subkey),
                                '未建模的 %s 键: %s' % (kind, subkey))
    lifecycle = raw.get('lifecycle')
    if isinstance(lifecycle, dict):
        for key in lifecycle:
            if key not in lifecycle_keys:
                col.add('L-M1', label, oid, 'lifecycle.%s' % key,
                        '未建模的 object_lifecycle 键: %s' % key)
    for block_key in ('legacy_registry', 'parity_registry', 'write_owners'):
        if block_key not in raw:
            continue
        block = raw.get(block_key)
        if not isinstance(block, list):
            col.add('L-M1', label, oid, block_key,
                    '%s 必须是列表' % block_key)
            continue
        allowed = declaration_schema.KNOWN_KEYS[block_key]
        for index, item in enumerate(block):
            if not isinstance(item, dict):
                col.add('L-M1', label, oid, '%s[%d]' % (block_key, index),
                        '%s 项必须是映射' % block_key)
                continue
            for key in item:
                if key not in allowed:
                    col.add('L-M1', label, oid,
                            '%s[%d].%s' % (block_key, index, key),
                            '未建模的 %s 键: %s' % (block_key, key))

    mdp_keys = declaration_schema.KNOWN_KEYS['master_data_profile']
    mdp = raw.get('master_data_profile')
    if isinstance(mdp, dict):
        for key in mdp:
            if key not in mdp_keys:
                col.add('L-M1', label, oid, 'master_data_profile.%s' % key,
                        '未建模的 master_data_profile 键: %s' % key)
    del_keys = declaration_schema.KNOWN_KEYS['deletion_policy']
    deletion = raw.get('deletion_policy')
    if isinstance(deletion, dict):
        for key in deletion:
            if key not in del_keys and key != 'target':
                col.add('L-M1', label, oid, 'deletion_policy.%s' % key,
                        '未建模的 deletion_policy 键: %s' % key)
        if isinstance(deletion.get('target'), dict):
            target_keys = declaration_schema.KNOWN_KEYS.get('deletion_policy.target')
            if target_keys:
                for key in deletion['target']:
                    if key not in target_keys:
                        col.add('L-M1', label, oid, 'deletion_policy.target.%s' % key,
                                '未建模的 deletion_policy.target 键: %s' % key)
    mastered_by = raw.get('mastered_by')
    if mastered_by is not None:
        if not isinstance(mastered_by, list):
            col.add('L-M1', label, oid, 'mastered_by', 'mastered_by 必须是列表')
        else:
            mastered_keys = declaration_schema.KNOWN_KEYS['mastered_by.item']
            for index, item in enumerate(mastered_by):
                if not isinstance(item, dict):
                    col.add('L-M1', label, oid, 'mastered_by[%d]' % index,
                            'mastered_by 项必须是映射')
                    continue
                for key in item:
                    if key not in mastered_keys:
                        col.add('L-M1', label, oid,
                                'mastered_by[%d].%s' % (index, key),
                                '未建模的 mastered_by 项键: %s' % key)
    guard_keys = declaration_schema.KNOWN_KEYS['guard_item']
    for index, guard in enumerate(raw.get('guards') or ()):
        if not isinstance(guard, dict):
            col.add('L-M1', label, oid, 'guards[%d]' % index, 'guard 项必须是映射')
            continue
        for key in guard:
            if key not in guard_keys:
                col.add('L-M1', label, oid, 'guards[%d].%s' % (index, key),
                        '未建模的 guard 键: %s' % key)
    state_keys = declaration_schema.KNOWN_KEYS['state_item']
    for index, state in enumerate(raw.get('states') or ()):
        if not isinstance(state, dict):
            col.add('L-M1', label, oid, 'states[%d]' % index, 'state 项必须是映射')
            continue
        for key in state:
            if key not in state_keys:
                col.add('L-M1', label, oid, 'states[%d].%s' % (index, key),
                        '未建模的 state 键: %s' % key)
        for g_index, guard in enumerate(state.get('guards') or ()):
            if isinstance(guard, dict):
                for key in guard:
                    if key not in guard_keys:
                        col.add('L-M1', label, oid,
                                'states[%d].guards[%d].%s' % (index, g_index, key),
                                '未建模的 state guard 键: %s' % key)
    try:
        from meta.core import transition_engine
        transition_keys = getattr(transition_engine, 'ALLOWED_KEYS', frozenset())
    except Exception:  # noqa: BLE001
        transition_keys = frozenset()
    for index, transition in enumerate(raw.get('transitions') or ()):
        if not isinstance(transition, dict):
            col.add('L-M1', label, oid, 'transitions[%d]' % index, 'transition 项必须是映射')
            continue
        if transition_keys:
            for key in transition:
                if key not in transition_keys:
                    col.add('L-M1', label, oid, 'transitions[%d].%s' % (index, key),
                            '未建模的 transition 键: %s' % key)
    relation_keys = declaration_schema.KNOWN_KEYS['relation_item']
    constraint_keys = declaration_schema.KNOWN_KEYS['relation_constraint']
    for index, relation in enumerate(raw.get('relations') or ()):
        if not isinstance(relation, dict):
            col.add('L-M1', label, oid, 'relations[%d]' % index, 'relation 项必须是映射')
            continue
        for key in relation:
            if key not in relation_keys:
                col.add('L-M1', label, oid, 'relations[%d].%s' % (index, key),
                        '未建模的 relation 键: %s' % key)
        for c_key in ('role_constraint', 'target_constraint'):
            c_val = relation.get(c_key)
            if isinstance(c_val, dict):
                for ck in c_val:
                    if ck not in constraint_keys:
                        col.add('L-M1', label, oid,
                                'relations[%d].%s.%s' % (index, c_key, ck),
                                '未建模的 relation_constraint 键: %s' % ck)


def _check_l2(label: str, raw: Dict[str, Any], oid: str, col: _Collector) -> None:
    """L-M2 声明键消费者登记 + 值合法性（故障注入：去消费者/改错值）。"""
    consumers = declaration_consumers

    def require_consumers(rule: str, where: str, kind: str, key: Optional[str],
                          exact: bool = False) -> None:
        if exact and key is not None:
            paths = consumers.CONSUMERS.get('%s.%s' % (kind, key), ())
        else:
            paths = consumers.consumers_for(kind, key or '')
        if not paths:
            label_key = ('%s.%s' % (kind, key)) if key is not None else kind
            col.add(rule, label, oid, where,
                    '声明键缺少消费者登记: %s' % label_key)
            return
        for path in paths:
            if not _resolve_consumer_path(path):
                col.add(rule, label, oid, where,
                        '消费者路径无法解析: %s' % path)

    for key, kind, consumer_key in _OBJECT_CONSUMERS:
        if key in raw:
            require_consumers('L-M2', key, kind, consumer_key, exact=True)
            if key == 'lifecycle' and isinstance(raw.get('lifecycle'), dict):
                for subkey in raw['lifecycle']:
                    require_consumers('L-M2', 'lifecycle.%s' % subkey,
                                      'object_lifecycle', str(subkey))
    lifecycle = raw.get('lifecycle')
    if lifecycle is not None:
        if not isinstance(lifecycle, dict):
            col.add('L-M2', label, oid, 'lifecycle', 'lifecycle 必须是映射')
        else:
            status = lifecycle.get('status')
            if status not in declaration_schema.LIFECYCLE_STATUSES:
                col.add('L-M2', label, oid, 'lifecycle.status',
                        '非法 lifecycle.status: %r' % (status,))
    if 'deprecated' in raw and not isinstance(raw.get('deprecated'), bool):
        col.add('L-M2', label, oid, 'deprecated', '对象 deprecated 必须是布尔值')
    if 'semantic_role' in raw and raw.get('semantic_role') not in declaration_schema.SEMANTIC_ROLES:
        col.add('L-M2', label, oid, 'semantic_role',
                '非法对象 semantic_role: %r' % (raw.get('semantic_role'),))
    for block_key in ('legacy_registry', 'parity_registry', 'write_owners'):
        block = raw.get(block_key)
        if block is None:
            continue
        if not isinstance(block, list):
            col.add('L-M2', label, oid, block_key,
                    '%s 必须是列表' % block_key)
            continue
        for index, item in enumerate(block):
            if not isinstance(item, dict):
                continue
            where = '%s[%d]' % (block_key, index)
            if block_key == 'legacy_registry':
                mode = item.get('mode')
                if mode is not None and mode not in declaration_schema.LEGACY_MODES:
                    col.add('L-M2', label, oid, where + '.mode',
                            '非法 legacy_registry.mode: %r' % (mode,))
            elif block_key == 'parity_registry':
                severity = item.get('severity')
                if severity is not None and severity not in declaration_schema.PARITY_SEVERITIES:
                    col.add('L-M2', label, oid, where + '.severity',
                            '非法 parity_registry.severity: %r' % (severity,))
            else:
                readonly = item.get('readonly')
                if readonly is not None and not isinstance(readonly, bool):
                    col.add('L-M2', label, oid, where + '.readonly',
                            'write_owners.readonly 必须是布尔值')

    guard_names: Optional[Set[str]] = None
    try:
        from meta.core import guard_registry
        guard_names = set(guard_registry.all_names())
    except Exception:  # noqa: BLE001
        guard_names = None

    def check_guards(where: str, guards: Any) -> None:
        if not isinstance(guards, list):
            return
        for index, guard in enumerate(guards):
            name = guard.get('name') if isinstance(guard, dict) else guard
            if not isinstance(name, str) or not name:
                col.add('L-M2', label, oid, '%s[%d]' % (where, index),
                        'guard 缺少 name')
                continue
            if guard_names is not None and name not in guard_names:
                col.add('L-M2', label, oid, '%s[%d]' % (where, index),
                        'guard %r 未在 guard_registry 登记（无运行时消费者）' % name)

    check_guards('guards', raw.get('guards'))
    for index, state in enumerate(raw.get('states') or ()):
        if isinstance(state, dict):
            check_guards('states[%d].guards' % index, state.get('guards'))

    for field in _iter_fields(raw):
        fid = _field_id(field)
        base = 'fields.%s' % fid
        for key, kind, consumer_key in _FIELD_CONSUMERS:
            if key not in field:
                continue
            require_consumers('L-M2', '%s.%s' % (base, key), kind, consumer_key, exact=True)
        if 'projection_source' in field:
            block = field.get('projection_source')
            if not isinstance(block, dict):
                col.add('L-M2', label, oid, base + '.projection_source',
                        'projection_source 必须是映射')
            else:
                for subkey in block:
                    require_consumers('L-M2', '%s.projection_source.%s' % (base, subkey),
                                      'field_projection', str(subkey))
                mode = block.get('mode')
                if mode not in declaration_schema.PROJECTION_MODES:
                    col.add('L-M2', label, oid, base + '.projection_source.mode',
                            '非法 projection_source.mode: %r' % (mode,))
                if not block.get('canonical_object') or not block.get('canonical_field'):
                    col.add('L-M2', label, oid, base + '.projection_source',
                            'projection_source 必须声明 canonical_object/canonical_field')
        if 'snapshot_source' in field:
            block = field.get('snapshot_source')
            if not isinstance(block, dict):
                col.add('L-M2', label, oid, base + '.snapshot_source',
                        'snapshot_source 必须是映射')
            else:
                for subkey in block:
                    require_consumers('L-M2', '%s.snapshot_source.%s' % (base, subkey),
                                      'field_snapshot', str(subkey))
        if 'deprecated' in field and not isinstance(field.get('deprecated'), bool):
            col.add('L-M2', label, oid, base + '.deprecated',
                    '字段 deprecated 必须是布尔值')
        if 'deprecated_since' in field and not isinstance(field.get('deprecated_since'), str):
            col.add('L-M2', label, oid, base + '.deprecated_since',
                    'deprecated_since 必须是字符串')
        if 'deprecated_message' in field:
            msg = field.get('deprecated_message')
            if not isinstance(msg, str) or not msg.strip():
                col.add('L-M2', label, oid, base + '.deprecated_message',
                        'deprecated_message 必须是非空字符串')
        if 'semantic_role' in field and field.get('semantic_role') not in declaration_schema.SEMANTIC_ROLES:
            col.add('L-M2', label, oid, base + '.semantic_role',
                    '非法 semantic_role: %r' % (field.get('semantic_role'),))


def _expected_tenancy(table_name: str) -> Optional[str]:
    """注册表期望分类（四类）：统一走 tenancy 唯一解释器。"""
    return _tenancy_core.registry_tenancy(table_name)


def _require_reason_states() -> frozenset:
    return frozenset(_tenancy_core.load_tenancy_policy().get('require_reason') or ())


def _check_l3(label: str, raw: Dict[str, Any], oid: str, col: _Collector) -> None:
    """L-M3 非视图对象 tenancy 声明与注册表一致。"""
    if _is_view(raw):
        return
    tenancy = raw.get('tenancy')
    if not isinstance(tenancy, str) or not tenancy:
        col.add('L-M3', label, oid, 'tenancy', '非视图对象必须声明 tenancy')
        return
    if tenancy not in VALID_TENANCY:
        col.add('L-M3', label, oid, 'tenancy',
                '非法 tenancy 值: %r（允许 %s）' % (tenancy, '/'.join(sorted(VALID_TENANCY))))
        return
    if tenancy in _require_reason_states() and not str(raw.get('tenancy_reason') or '').strip():
        col.add('L-M3', label, oid, 'tenancy_reason',
                'tenancy=%s 必须声明 tenancy_reason' % tenancy)
    table_name = str(raw.get('table_name') or '')
    expected = _expected_tenancy(table_name) if table_name else None
    if expected and expected != tenancy:
        col.add('L-M3', label, oid, 'tenancy',
                'tenancy=%s 与租户表注册表 %s=%s 不一致' % (
                    tenancy, table_name, expected))


def _check_l4(label: str, raw: Dict[str, Any], oid: str, col: _Collector,
              exemptions: Optional[Dict[Any, Dict[str, Any]]] = None) -> None:
    """L-M4 主数据对象治理对齐（mdp/deletion_policy/mastered_by）。"""
    if _is_view(raw):
        return
    exemptions = exemptions or {}
    mdp = raw.get('master_data_profile')
    if mdp is None:
        entry = exemptions.get(('L-M4', oid, 'master_data_profile'))
        if entry:
            col.exempt('L-M4', oid, str(entry['reason']), 'master_data_profile',
                       str(entry.get('owner') or ''),
                       str(entry.get('expiry') or ''))
        else:
            col.add('L-M4', label, oid, 'master_data_profile',
                    '非视图对象缺 master_data_profile 且未登记内部对象豁免')
        return
    if not isinstance(mdp, dict):
        col.add('L-M4', label, oid, 'master_data_profile',
                'master_data_profile 必须是映射')
        return
    if not raw.get('deletion_policy'):
        col.add('L-M4', label, oid, 'deletion_policy',
                '声明 master_data_profile 的主数据对象必须声明 deletion_policy')
    if not raw.get('mastered_by'):
        entry = exemptions.get(('L-M4', oid, 'mastered_by'))
        if entry:
            col.exempt('L-M4', oid, str(entry['reason']), 'mastered_by',
                       str(entry.get('owner') or ''),
                       str(entry.get('expiry') or ''))
        else:
            col.add('L-M4', label, oid, 'mastered_by',
                    '主数据对象缺 mastered_by 且未登记显式豁免')


def _check_l5(label: str, raw: Dict[str, Any], oid: str, col: _Collector,
              exemptions: Optional[Dict[Any, Dict[str, Any]]] = None) -> None:
    """L-M5 状态机完整性（states/transitions 引用合法）。"""
    if _is_view(raw):
        return
    exemptions = exemptions or {}
    status_field = None
    for field in _iter_fields(raw):
        if _field_id(field) == 'status' or field.get('db_column') == 'status':
            status_field = field
            break
    if status_field is None:
        return
    states = raw.get('states') or ()
    transitions = raw.get('transitions') or ()
    if not states and not transitions:
        entry = exemptions.get(('L-M5', oid, 'states/transitions'))
        if entry:
            col.exempt('L-M5', oid, str(entry['reason']), 'states/transitions',
                       str(entry.get('owner') or ''),
                       str(entry.get('expiry') or ''))
        else:
            col.add('L-M5', label, oid, 'states',
                    '含 status 字段的对象必须声明 states/transitions 或显式豁免')
        return
    codes: List[str] = []
    for index, state in enumerate(states):
        if not isinstance(state, dict):
            col.add('L-M5', label, oid, 'states[%d]' % index, 'state 项必须是映射')
            continue
        code = state.get('code')
        if not isinstance(code, str) or not code:
            col.add('L-M5', label, oid, 'states[%d].code' % index, 'state 缺 code')
            continue
        codes.append(code)
    if states:
        if len(set(codes)) != len(codes):
            col.add('L-M5', label, oid, 'states', 'states.code 存在重复')
    else:
        # 仅声明 transitions：状态码以 status 字段枚举值为合法集合
        codes = _enum_values(status_field)
    allowed = set(codes)
    seen_actions: Set[str] = set()
    for index, transition in enumerate(transitions):
        where = 'transitions[%d]' % index
        if not isinstance(transition, dict):
            col.add('L-M5', label, oid, where, 'transition 项必须是映射')
            continue
        action = transition.get('action')
        if not isinstance(action, str) or not action:
            col.add('L-M5', label, oid, where + '.action', 'transition 缺 action')
        elif action in seen_actions:
            col.add('L-M5', label, oid, where + '.action',
                    'transition action %r 重复声明' % action)
        else:
            seen_actions.add(action)
        from_states = transition.get('from')
        if isinstance(from_states, str):
            from_list = [from_states]
        elif isinstance(from_states, list):
            from_list = from_states
        else:
            from_list = []
        if not from_list:
            col.add('L-M5', label, oid, where + '.from', 'transition 缺 from')
        for code in from_list:
            if allowed and str(code) not in allowed:
                col.add('L-M5', label, oid, where + '.from',
                        'from 状态 %r 不在状态集合中' % (code,))
        to_state = transition.get('to')
        if not isinstance(to_state, str) or not to_state:
            col.add('L-M5', label, oid, where + '.to', 'transition 缺 to')
        elif allowed and to_state not in allowed:
            col.add('L-M5', label, oid, where + '.to',
                    'to 状态 %r 不在状态集合中' % (to_state,))


def _check_l6(docs: Sequence[Tuple[str, Dict[str, Any]]], col: _Collector) -> None:
    """L-M6 枚举单源 parity。"""
    registry, problems = _enum_registry()
    for message in problems:
        col.add('L-M6', 'enum_registry', '<enums>', 'enum', message)
    registry_sets = {key: set(values) for key, values in registry.items()}

    def add(path: str, message: str, source: str = 'org_domain.yaml',
            obj: str = '<enum>') -> None:
        col.add('L-M6', source, obj, path, message)

    # 1) v658 seed 必须与 org_domain_enums 同源
    try:
        org_enums = importlib.import_module('meta.core.org_domain_enums')
        seed = importlib.import_module('meta.migrations.v658__org_domain_enums')
        if getattr(seed, 'ENUMS', None) is not getattr(org_enums, 'ENUMS', None):
            add('v658.ENUMS', 'v658 枚举 seed 必须直接引用 org_domain_enums.ENUMS（非同源副本）',
                source='v658__org_domain_enums.py')
        if tuple(getattr(seed, 'ENUM_TYPE_IDS', ())) != tuple(getattr(org_enums, 'ENUM_TYPE_IDS', ())):
            add('v658.ENUM_TYPE_IDS', 'v658 ENUM_TYPE_IDS 与 org_domain_enums 不一致',
                source='v658__org_domain_enums.py')
    except Exception as exc:  # noqa: BLE001
        add('v658', '枚举 seed 模块校验异常: %s' % exc, source='v658__org_domain_enums.py')

    # 2) 字段枚举引用与 inline 值 parity
    org_type_codes: Optional[List[str]] = None
    unit_type_codes: Optional[List[str]] = None
    for label, raw in docs:
        if '__yaml_error__' in raw:
            continue
        oid = str(raw.get('id') or '')
        for field in _iter_fields(raw):
            fid = _field_id(field)
            base = 'fields.%s' % fid
            inline = _enum_values(field)
            if inline and len(set(inline)) != len(inline):
                add(base + '.enum_values', '字段 %s.%s 枚举值存在重复: %r' % (
                    oid, fid, inline), source=label, obj=oid)
            refs: Set[str] = set()
            value_help = field.get('value_help') if isinstance(field.get('value_help'), dict) else {}
            source_cfg = value_help.get('source') if isinstance(value_help.get('source'), dict) else {}
            if source_cfg.get('enum_type_id') and source_cfg.get('type') in (None, 'enum'):
                refs.add(str(source_cfg['enum_type_id']))
            semantics = field.get('semantics') if isinstance(field.get('semantics'), dict) else {}
            if semantics.get('enum_type_ref'):
                refs.add(str(semantics['enum_type_ref']))
            ui = field.get('ui') if isinstance(field.get('ui'), dict) else {}
            if isinstance(ui.get('enum_type'), str) and ui.get('enum_type'):
                refs.add(ui['enum_type'])
            for ref in refs:
                if ref not in registry_sets:
                    add(base, '字段 %s.%s 引用未注册枚举 %s' % (oid, fid, ref),
                        source=label, obj=oid)
                    continue
                if inline and set(inline) != registry_sets[ref]:
                    diff = sorted(set(inline) ^ registry_sets[ref])
                    add(base + '.enum_values',
                        '字段 %s.%s inline 枚举与注册表 %s 不一致，差异: %s' % (
                            oid, fid, ref, diff), source=label, obj=oid)
            if oid == 'org' and fid == 'org_type' and inline:
                org_type_codes = list(inline)
            if oid == 'org_unit' and fid == 'org_type' and inline:
                unit_type_codes = list(inline)

    # 3) org_domain.yaml 策略与枚举注册表覆盖校验
    try:
        org_domain = importlib.import_module('meta.core.org_domain')
        config = org_domain.load_config()
    except Exception as exc:  # noqa: BLE001
        add('org_domain', 'org_domain.yaml 加载/校验失败: %s' % exc)
        return

    def check_value(enum_id: str, value: Any, where: str) -> None:
        if value is None:
            return
        if enum_id not in registry_sets:
            add(where, '策略引用了未注册枚举 %s' % enum_id)
            return
        if str(value) not in registry_sets[enum_id]:
            add(where, '%s=%r 不在枚举 %s 取值中' % (where, value, enum_id))

    kind_policy = config.get('org_kind_policy') or {}
    subtypes_by_kind = config.get('subtypes_by_kind') or {}
    for kind in kind_policy:
        check_value('org_kind', kind, 'org_kind_policy')
        if kind not in subtypes_by_kind:
            add('subtypes_by_kind', 'org_kind %r 缺少 subtypes_by_kind 条目' % kind)
    for kind, subtypes in subtypes_by_kind.items():
        check_value('org_kind', kind, 'subtypes_by_kind')
        for subtype in subtypes or ():
            check_value('org_subtype', subtype, 'subtypes_by_kind')
    for purpose, policy in (config.get('hierarchy_purpose_policy') or {}).items():
        check_value('org_hierarchy_purpose', purpose, 'hierarchy_purpose_policy')
        policy = policy if isinstance(policy, dict) else {}
        for key, enum_id in (
            ('scope_entities', 'org_domain_entity'),
            ('allowed_kinds', 'org_kind'),
            ('allowed_subtypes', 'org_subtype'),
        ):
            for value in policy.get(key) or ():
                check_value(enum_id, value, 'hierarchy_purpose_policy.%s' % key)
    position_policy = config.get('position_hierarchy_policy') or {}
    check_value('position_hierarchy_type', position_policy.get('primary_code'),
                'position_hierarchy_policy.primary_code')
    role_policy = config.get('org_role_policy') or {}
    check_value('org_role_type', role_policy.get('manager_code'), 'org_role_policy.manager_code')
    for code in role_policy.get('primary_role_codes') or ():
        check_value('org_role_type', code, 'org_role_policy.primary_role_codes')
    for role, types in (role_policy.get('assignee_types_by_role') or {}).items():
        check_value('org_role_type', role, 'org_role_policy.assignee_types_by_role')
        for value in types or ():
            check_value('org_assignee_type', value, 'org_role_policy.assignee_types_by_role')
    mirror_policy = config.get('party_mirror_policy') or {}
    for key, enum_id in (
        ('mirror_kinds', 'org_kind'),
        ('mirror_subtypes', 'org_subtype'),
        ('mirror_functions', 'org_function_type'),
        ('never_mirror_subtypes', 'org_subtype'),
    ):
        for value in mirror_policy.get(key) or ():
            check_value(enum_id, value, 'party_mirror_policy.%s' % key)
    if org_type_codes is None:
        org_type_codes = registry.get('legacy_org_type_enum') or []
    for legacy, target in (config.get('legacy_org_type_map') or {}).items():
        if org_type_codes and legacy not in org_type_codes:
            add('legacy_org_type_map', 'legacy org_type=%r 不在 org.org_type 枚举中' % legacy)
        target = target if isinstance(target, dict) else {}
        check_value('org_kind', target.get('kind'), 'legacy_org_type_map.%s.kind' % legacy)
        check_value('org_subtype', target.get('subtype'), 'legacy_org_type_map.%s.subtype' % legacy)
    for pair, legacy in (config.get('compat_org_type_by_subtype') or {}).items():
        kind, _, subtype = str(pair).partition('/')
        check_value('org_kind', kind, 'compat_org_type_by_subtype')
        check_value('org_subtype', subtype, 'compat_org_type_by_subtype')
        if org_type_codes and legacy not in org_type_codes:
            add('compat_org_type_by_subtype',
                '兼容 org_type=%r 不在 org.org_type 枚举中' % legacy)

    # 4) hcm_org_unit_type 三方 parity（registry ↔ subtypes_by_kind ↔ org_unit.org_type）
    hcm_codes = registry_sets.get('hcm_org_unit_type')
    hcm_subtypes = set(subtypes_by_kind.get('hcm_org') or ())
    if hcm_codes is None:
        add('hcm_org_unit_type', '缺少 hcm_org_unit_type 枚举定义')
    else:
        if hcm_codes != hcm_subtypes:
            add('subtypes_by_kind.hcm_org',
                'subtypes_by_kind.hcm_org 与 hcm_org_unit_type 不一致，差异: %s' % (
                    sorted(hcm_codes ^ hcm_subtypes)))
        if unit_type_codes is not None and set(unit_type_codes) != hcm_codes:
            add('org_unit.org_type',
                'org_unit.org_type 枚举与 hcm_org_unit_type 不一致，差异: %s' % (
                    sorted(set(unit_type_codes) ^ hcm_codes)))

    # 5) org_function 枚举双向 parity（复用域门禁单源校验）
    try:
        org_domain.assert_org_function_enum_parity()
    except Exception as exc:  # noqa: BLE001
        add('org_function', 'org_function 枚举 parity 失败: %s' % exc)


def _check_l7(docs: Sequence[Tuple[str, Dict[str, Any]]], col: _Collector) -> None:
    """L-M7 UI 语义（委托 validate_ui_view_config.validate_org_ui_semantics）。"""
    from meta.tools import validate_ui_view_config as ui_mod
    by_label = {str(label): str(raw.get('id') or '') for label, raw in docs}
    for label, where, message in ui_mod.validate_org_ui_semantics(list(docs)):
        col.add('L-M7', str(label), by_label.get(str(label), ''), where, message)


def _check_l8(label: str, raw: Dict[str, Any], oid: str, col: _Collector,
              aspects: Optional[Dict[str, Any]] = None) -> None:
    """L-M8 外键列覆盖：结构校验委托 relation_contract，豁免取字段声明理由。"""
    if _is_view(raw):
        return
    from meta.core import relation_contract as relation_contract
    merged = relation_contract.merge_aspect_fields(raw, aspects or {}) \
        if raw.get('aspects') else raw
    for item in relation_contract.validate_relation_local(merged, oid):
        if item.get('severity') == 'warning':
            continue
        field = str(item.get('field') or '')
        if item.get('code') == 'REL-C-03' and field in _AUDIT_LINK_COLUMNS:
            continue
        col.add('L-M8', label, oid,
                'relations.%s' % (item.get('relation') or ''),
                '[%s] %s' % (item.get('code'), item.get('message')))
    relations = [r for r in merged.get('relations') or () if isinstance(r, dict)]
    if oid in CORE_RELATION_OBJECTS and not relations:
        col.add('L-M8', label, oid, 'relations',
                '核心关系对象 %s 不得删除 relations 声明' % oid)
    field_ids = _field_keys(merged)
    covered: Set[str] = set()
    for index, relation in enumerate(relations):
        source_field = relation.get('source_field')
        if not isinstance(source_field, str) or not source_field:
            continue
        covered.add(source_field)
        if source_field not in field_ids \
                and source_field not in _AUDIT_LINK_COLUMNS:
            col.add('L-M8', label, oid,
                    'relations[%d].source_field' % index,
                    'relation source_field %r 不存在于字段声明' % source_field)
    for field in _iter_fields(merged):
        fid = _field_id(field)
        if not fid.endswith('_id') or fid in covered:
            continue
        reason = field.get('relation_exempt_reason')
        if relation_contract.field_exemption_valid(field):
            col.exempt('L-M8', oid, str(reason).strip(), 'fields.%s' % fid,
                       str(field.get('relation_exempt_owner') or '').strip(),
                       str(field.get('relation_exempt_expiry') or '').strip())
            continue
        col.add('L-M8', label, oid, 'fields.%s' % fid,
                '外键列 %r 未被任何 relation.source_field 覆盖且未登记豁免' % fid)


def run_lint(docs=None, schema_dir: Optional[str] = None) -> Dict[str, Any]:
    """执行 L-M1~L-M8，返回结构化审计结果。"""
    items = _iter_docs(docs, schema_dir)
    from meta.core import exemption_registry, relation_contract
    aspects = relation_contract.load_aspects()
    registry_root = None
    if schema_dir is not None:
        try:
            registry_root = Path(schema_dir).resolve().parents[1]
        except IndexError:
            registry_root = None
    metadata_exemptions = exemption_registry.metadata_exemptions(registry_root)
    col = _Collector()
    for label, raw in items:
        if not isinstance(raw, dict):
            continue
        oid = str(raw.get('id') or '')
        if not oid:
            if '__yaml_error__' in raw:
                col.add('L-M1', label, '<unknown>', '<yaml>',
                        'YAML 解析失败: %s' % raw['__yaml_error__'])
            continue
        _check_l1(label, raw, oid, col)
        if '__yaml_error__' in raw:
            continue
        _check_l2(label, raw, oid, col)
        _check_l3(label, raw, oid, col)
        _check_l4(label, raw, oid, col, metadata_exemptions)
        _check_l5(label, raw, oid, col, metadata_exemptions)
        _check_l8(label, raw, oid, col, aspects)
    _check_l6(items, col)
    _check_l7(items, col)
    # [ORG-ALIGN-P0-4] ORG-REL-01..05：全 schema 元数据扫描（docs 注入时为子集）
    from meta.core import org_relation_contract
    # 以全量 schema 为基线（保证跨对象策略引用可解析），docs 注入时覆盖/追加子集
    schemas = relation_contract.load_schema_documents(registry_root or ROOT)
    if docs is not None:
        for label, raw in items:
            if isinstance(raw, dict) and raw.get('id'):
                oid = str(raw.get('id'))
                schemas[oid] = relation_contract.merge_aspect_fields(raw, aspects) \
                    if raw.get('aspects') else raw
    if schema_dir is not None:
        # 自定义 schema-dir：优先扫描该目录，避免规则只在默认仓库子集上失效
        from pathlib import Path as _Path
        schema_root = _Path(schema_dir).resolve()
        if schema_root.is_dir() and schema_root.name == 'schemas':
            collected = {}
            from meta.core import yaml_compat as _yaml
            for path in sorted(schema_root.glob('*.yaml')):
                if path.name.startswith('_') or path.name == 'org_scope_exemptions.yaml':
                    continue
                try:
                    data = _yaml.safe_load(path.read_text(encoding='utf-8'))
                except Exception:  # noqa: BLE001
                    continue
                if isinstance(data, dict) and data.get('id'):
                    collected[str(data['id'])] = data
            if collected:
                schemas = collected
    label_by_object = {
        str(raw.get('id')): str(label) for label, raw in items
        if isinstance(raw, dict) and raw.get('id')
    }
    org_issues = org_relation_contract.validate_org_relations(
        schemas, root=registry_root or ROOT)
    for item in org_issues:
        rule = str(item.get('rule') or '')
        if rule not in RULES:
            continue
        obj = str(item.get('object') or '')
        col.add(rule, label_by_object.get(obj, obj or '<schema>'), obj,
                str(item.get('path') or item.get('field') or ''),
                '[%s] %s' % (item.get('code') or rule, item.get('message') or ''))

    # [MD-TARGET P0-2] L-M9 / L-M10：委托单一真源 masterdata_target_contract
    from meta.core import masterdata_target_contract as mtd
    for item in mtd.system_object_issues(schemas):
        obj = str(item.get('object') or '')
        col.add('L-M9', label_by_object.get(obj, obj or '<schema>'), obj,
                str(item.get('path') or item.get('code') or ''),
                '[%s] %s' % (item.get('code') or 'L-M9', item.get('message') or ''))
    for item in mtd.classification_exclusivity_issues(
            schemas, root=registry_root or ROOT):
        obj = str(item.get('object') or '')
        col.add('L-M10', label_by_object.get(obj, obj or '<schema>'), obj,
                str(item.get('kind') or ''), str(item.get('message') or ''))

    by_rule: Dict[str, int] = {rule: 0 for rule in RULES}
    for violation in col.violations:
        by_rule[violation['rule']] = by_rule.get(violation['rule'], 0) + 1
    exempt_by_rule: Dict[str, int] = {}
    for item in col.exemptions:
        exempt_by_rule[item['rule']] = exempt_by_rule.get(item['rule'], 0) + 1
    return {
        'ok': not col.violations,
        'summary': {
            'objects': len([1 for _, raw in items if isinstance(raw, dict) and raw.get('id')]),
            'violations': len(col.violations),
            'by_rule': by_rule,
            'exemptions': exempt_by_rule,
        },
        'violations': col.violations,
        'exemptions': col.exemptions,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='组织域元数据模型 lint（L-M1~L-M8）')
    parser.add_argument('--schema-dir', default=None, help='默认取 get_yaml_schema_dir()')
    parser.add_argument('--json', action='store_true', help='以 JSON 输出结果')
    args = parser.parse_args(argv)

    result = run_lint(schema_dir=args.schema_dir)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        for item in result['violations']:
            print('%s %s %s | %s | %s' % (
                item['rule'], item['source'], item['path'],
                item['object'] or '-', item['message']))
        summary = result['summary']
        print('元数据模型 lint：违规 %d；对象 %d；豁免 %s' % (
            summary['violations'], summary['objects'], summary['exemptions']))
    return 0 if result['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
