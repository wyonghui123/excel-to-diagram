# -*- coding: utf-8 -*-
"""[REL-C 2026-12-23] 关系声明可校验契约（spec-relation-declaration-contract-2026-12-22）。

唯一实现：键/枚举常量、规则目录、local 校验、关系索引、图校验、引用字段覆盖分析
与统一 issue 结构。其它模块（declaration_schema / ssot_lint / metadata_model_lint /
masterdata_relation_lint / schema_generator / guard_registry）只调用本模块，不复制规则。
"""
from __future__ import annotations

import datetime
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from meta.core import yaml_compat
from meta.core.party_merge_registry import KNOWN_POLICIES as MERGE_POLICIES

ROOT = Path(__file__).resolve().parents[2]

#: canonical 基数枚举（与 MetaRelation 一致）；N:N 为历史别名
CARDINALITY_VALUES: Tuple[str, ...] = ('1:1', '1:N', 'N:1', 'N:M')
CARDINALITY_ALIASES: Dict[str, str] = {'N:N': 'N:M'}
#: 执行方式
ENFORCEMENT_VALUES: Tuple[str, ...] = ('database', 'application', 'virtual')
#: 删除行为规范值（旧大写写法在装载层归一）
ON_DELETE_VALUES: Tuple[str, ...] = ('set_null', 'restrict', 'cascade')
ON_DELETE_ALIASES: Dict[str, str] = {
    'set null': 'set_null', 'set_null': 'set_null',
    'restrict': 'restrict', 'cascade': 'cascade',
}
#: 关系语义类型（models_enums.RelationType）
RELATION_TYPES: frozenset = frozenset({
    'reference', 'parent_child', 'composition', 'many_to_many',
})
#: relations[] 条目允许键（与 declaration_schema.KNOWN_KEYS['relation_item'] 同口径）
RELATION_KEYS: frozenset = frozenset({
    'id', 'name', 'type', 'target', 'target_object', 'source_field',
    'target_field', 'cardinality', 'description', 'semantics',
    'cascade_delete', 'ownership', 'display_format', 'note',
    'ui_hints', 'on_delete', 'on_delete_message',
    'enforcement', 'role_constraint', 'target_constraint',
    'merge_policy', 'merge_exempt_reason', 'discriminator',
    # [MTD 2026-12-23] 关系引用性质（evidence_snapshot）
    'reference_kind',
})
#: [MTD 2026-12-23] 关系引用性质枚举（D-MTD-06）
REFERENCE_KIND_VALUES: Tuple[str, ...] = ('evidence_snapshot',)
CONSTRAINT_KEYS: frozenset = frozenset({'field', 'value', 'values'})
DISCRIMINATOR_KEYS: frozenset = frozenset({'field', 'value'})
_ENUM_CACHE: Dict[str, Dict[str, List[Any]]] = {}
#: 无需覆盖的引用字段（系统/审计列）
SYSTEM_REFERENCE_FIELDS: frozenset = frozenset({
    'id', 'tenant_id', 'created_by', 'updated_by', 'deleted_by',
    'created_at', 'updated_at', 'deleted_at', 'uid',
})

RULES: Tuple[str, ...] = (
    'REL-C-01', 'REL-C-02', 'REL-C-03', 'REL-C-04', 'REL-C-05',
    'REL-C-06', 'REL-C-07', 'REL-C-08', 'REL-C-09', 'REL-C-10',
    'REL-C-11', 'REL-C-12', 'REL-C-13', 'REL-C-14',
)
RULE_META: Dict[str, Dict[str, str]] = {
    rule: {'severity': 'ERROR', 'owner': 'platform-metadata',
           'source': 'meta/core/relation_contract.py'}
    for rule in RULES
}
RULE_TITLES: Dict[str, str] = {
    'REL-C-01': '条目结构/必填/未知键',
    'REL-C-02': '枚举与 YAML 原始类型',
    'REL-C-03': 'target 与字段存在性',
    'REL-C-04': '约束结构',
    'REL-C-05': '执行方式与可执行性',
    'REL-C-06': 'id 唯一与 source_field 冲突',
    'REL-C-07': '方向、基数、双向一致',
    'REL-C-08': '约束运行绑定',
    'REL-C-09': 'party 合并策略',
    'REL-C-10': '引用字段覆盖',
    'REL-C-11': '豁免约束',
    'REL-C-12': '生成器与 DDL 一致性',
    'REL-C-13': '运行时兑现',
    'REL-C-14': '门禁与报告统一',
}
ERROR_CODES: Dict[str, str] = {
    'REL-C-01': 'REL_C_SHAPE',
    'REL-C-02': 'REL_C_ENUM',
    'REL-C-03': 'REL_C_REF',
    'REL-C-04': 'REL_C_CONSTRAINT',
    'REL-C-05': 'REL_C_ENFORCEMENT',
    'REL-C-06': 'REL_C_DUPLICATE',
    'REL-C-07': 'REL_C_DIRECTION',
    'REL-C-08': 'REL_C_GUARD',
    'REL-C-09': 'REL_C_MERGE',
    'REL-C-10': 'REL_C_COVERAGE',
    'REL-C-11': 'REL_C_EXEMPT',
    'REL-C-12': 'REL_C_DDL_PARITY',
    'REL-C-13': 'REL_C_RUNTIME',
    'REL-C-14': 'REL_C_REPORT',
}

_RELATION_ID_RE = re.compile(r'^[a-z][a-z0-9_]*$')
_REF_FIELD_RE = re.compile(r'(^|_)id$')
_IDENT_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')
_EXEMPT_MIN_LEN = 8
_EXEMPT_PLACEHOLDERS = frozenset({'-', 'n/a', 'na', 'none', 'todo', 'tbd', 'x'})


def issue(code: str, *, object: str = '', relation: Optional[str] = None,
          field: Optional[str] = None, target: Optional[str] = None,
          message: str = '', hint: str = '', severity: str = 'error',
          ) -> Dict[str, Any]:
    """统一 issue JSON（spec §4 REL-C-14）。"""
    return {
        'code': code,
        'error_code': ERROR_CODES.get(code, 'REL_C_UNKNOWN'),
        'severity': severity,
        'object': object or '',
        'relation': relation,
        'field': field,
        'target': target,
        'message': message,
        'hint': hint,
    }


def normalize_cardinality(value: Any) -> Any:
    """canonical 化 cardinality：合法别名 N:N → N:M；其余原样返回由校验判定。"""
    if isinstance(value, str) and value in CARDINALITY_ALIASES:
        return CARDINALITY_ALIASES[value]
    return value


def normalize_on_delete(value: Any) -> Any:
    """canonical 化 on_delete（大小写不敏感，旧写法归一为小写枚举）。"""
    if not isinstance(value, str):
        return value
    key = value.strip().lower()
    return ON_DELETE_ALIASES.get(key, key)


def normalize_enforcement(value: Any) -> str:
    """显式 enforcement 原样返回；缺省留空由 resolve_enforcement 推断。"""
    if value is None:
        return ''
    return str(value).strip()


def resolve_enforcement(relation: Mapping) -> str:
    """有效执行方式：显式优先；缺省声明约束→application，否则 database。"""
    explicit = normalize_enforcement(relation.get('enforcement'))
    if explicit:
        return explicit
    if relation.get('role_constraint') or relation.get('target_constraint'):
        return 'application'
    return 'database'


def relation_target(relation: Mapping) -> str:
    target = relation.get('target')
    if target not in (None, ''):
        return str(target)
    return str(relation.get('target_object') or '')


def relation_target_field(relation: Mapping) -> str:
    field = relation.get('target_field')
    if field in (None, ''):
        return 'id'
    return str(field)


def is_template_file(path: Path) -> bool:
    return path.name.startswith('_')


def iter_schema_files(root: Optional[Path] = None) -> List[Path]:
    base = Path(root) if root is not None else ROOT
    return [
        path for path in sorted((base / 'meta' / 'schemas').glob('*.yaml'))
        if not is_template_file(path)
        and path.name != 'org_scope_exemptions.yaml'
    ]


def load_aspects(root: Optional[Path] = None) -> Dict[str, List[Mapping]]:
    """加载标准 Aspect 字段库（meta/schemas/aspects.yaml，与 loader 合并语义一致）。"""
    base = Path(root) if root is not None else ROOT
    path = base / 'meta' / 'schemas' / 'aspects.yaml'
    if not path.is_file():
        return {}
    try:
        raw = yaml_compat.safe_load(path.read_text(encoding='utf-8')) or {}
    except Exception:  # noqa: BLE001
        return {}
    aspects: Dict[str, List[Mapping]] = {}
    if isinstance(raw, Mapping):
        for name, definition in raw.items():
            if isinstance(definition, Mapping) and isinstance(
                    definition.get('fields'), list):
                aspects[str(name)] = [
                    item for item in definition['fields']
                    if isinstance(item, Mapping)]
    return aspects


def merge_aspect_fields(schema: Mapping,
                        aspects: Optional[Mapping[str, Sequence[Mapping]]] = None
                        ) -> Dict[str, Any]:
    """把 aspects 注入字段合并进 schema.fields（去重，保持原声明顺序）。"""
    if aspects is None:
        aspects = load_aspects()
    merged = dict(schema)
    fields = [item for item in schema.get('fields') or ()
              if isinstance(item, Mapping)]
    known = {str(item.get('id')) for item in fields}
    for aspect_name in schema.get('aspects') or ():
        for field in aspects.get(str(aspect_name), ()):
            fid = str(field.get('id') or '')
            if fid and fid not in known:
                fields.append(field)
                known.add(fid)
    merged['fields'] = fields
    return merged


_SCHEMA_CACHE: Dict[str, Tuple[Any, Dict[str, Dict[str, Any]]]] = {}


def _schema_signature(root: Path) -> Any:
    schema_dir = root / 'meta' / 'schemas'
    if not schema_dir.is_dir():
        return ()
    signature = []
    for path in sorted(schema_dir.glob('*.yaml')):
        if is_template_file(path) or path.name == 'org_scope_exemptions.yaml':
            continue
        try:
            stat = path.stat()
        except OSError:
            continue
        signature.append((path.name, stat.st_mtime_ns, stat.st_size))
    return tuple(signature)


def load_schema_documents(root: Optional[Path] = None
                          ) -> Dict[str, Dict[str, Any]]:
    """加载有效对象 schema（排除 `_` 模板与非对象声明文件）。

    aspects 注入字段按 yaml_loader 语义合并进 fields（去重），使关系声明校验
    与运行时真实字段集合一致（如 document_type_aspect 提供 document_type_id）。
    进程内按目录签名缓存（mtime/size 变化即重建），避免门禁/测试重复解析。
    """
    base = Path(root) if root is not None else ROOT
    key = str(base.resolve())
    signature = _schema_signature(base)
    cached = _SCHEMA_CACHE.get(key)
    if cached is not None and cached[0] == signature:
        return cached[1]
    schemas: Dict[str, Dict[str, Any]] = {}
    aspects = load_aspects(base)
    for path in iter_schema_files(base):
        try:
            raw = yaml_compat.safe_load(path.read_text(encoding='utf-8'))
        except Exception:  # noqa: BLE001 - YAML 语法错误由 schema lint 报告
            continue
        if not isinstance(raw, dict) or not raw.get('id'):
            continue
        schemas[str(raw.get('id'))] = merge_aspect_fields(raw, aspects)
    _SCHEMA_CACHE[key] = (signature, schemas)
    return schemas


# ------------------------------------------------------------------ helpers
def _fields_map(schema: Mapping) -> Dict[str, Mapping]:
    result: Dict[str, Mapping] = {}
    for field in schema.get('fields') or ():
        if isinstance(field, Mapping) and field.get('id'):
            result[str(field.get('id'))] = field
    return result


def _constraint_values(constraint: Mapping) -> List[Any]:
    if 'values' in constraint:
        values = constraint.get('values')
        return list(values) if isinstance(values, (list, tuple)) else []
    return [constraint.get('value')]


def _enum_registry_map() -> Dict[str, List[Any]]:
    """懒加载平台枚举注册表（org_domain_enums / v475 / v185），供约束值域校验。"""
    if _ENUM_CACHE:
        return _ENUM_CACHE.get('all', {})
    mapping: Dict[str, List[Any]] = {}
    try:
        import importlib
        for module_name, attr in (
            ('meta.core.org_domain_enums', 'ENUMS'),
            ('meta.migrations.v475__hcm_core_enums', 'ENUMS'),
            ('meta.migrations.v185__employee_master', 'ENUM_SEEDS'),
        ):
            try:
                module = importlib.import_module(module_name)
            except Exception:  # noqa: BLE001
                continue
            entries = getattr(module, attr, None) or ()
            for row in entries:
                if not isinstance(row, (list, tuple)) or len(row) < 3:
                    continue
                type_id = str(row[0])
                values = row[3] if len(row) >= 4 and isinstance(row[3], (list, tuple)) else row[2]
                codes: List[Any] = []
                for value in values or ():
                    if isinstance(value, dict):
                        codes.append(value.get('code') if value.get('code') is not None
                                     else value.get('value'))
                    elif isinstance(value, (list, tuple)):
                        codes.append(value[0] if value else '')
                    else:
                        codes.append(value)
                mapping.setdefault(type_id, codes)
    except Exception:  # noqa: BLE001
        mapping = {}
    _ENUM_CACHE['all'] = mapping
    return mapping


def field_allowed_values(field: Mapping) -> List[Any]:
    """返回字段允许值集合（inline enum_values 优先，其次引用枚举注册表）。"""
    allowed: List[Any] = []
    enum_values = field.get('enum_values')
    if isinstance(enum_values, list) and enum_values:
        for item in enum_values:
            if isinstance(item, Mapping):
                value = item.get('value')
                if value is None:
                    value = item.get('code')
                allowed.append(value)
            else:
                allowed.append(item)
        return allowed
    enum_type = ''
    semantics = field.get('semantics') if isinstance(field.get('semantics'), Mapping) else {}
    value_help = field.get('value_help') if isinstance(field.get('value_help'), Mapping) else {}
    source = value_help.get('source') if isinstance(value_help.get('source'), Mapping) else {}
    ui = field.get('ui') if isinstance(field.get('ui'), Mapping) else {}
    if semantics.get('enum_type_ref'):
        enum_type = str(semantics.get('enum_type_ref'))
    elif source.get('enum_type_id'):
        enum_type = str(source.get('enum_type_id'))
    elif ui.get('enum_type'):
        enum_type = str(ui.get('enum_type'))
    if enum_type:
        return list(_enum_registry_map().get(enum_type, []))
    return []


def _is_unique_key(field: Optional[Mapping]) -> bool:
    if not field:
        return False
    if str(field.get('id') or '') == 'id':
        return True
    return bool(field.get('unique'))


def _is_derived_field(field: Mapping) -> bool:
    if field.get('computed'):
        return True
    if field.get('projection_source'):
        return True
    for key in ('derive_from_object', 'derive_from_field', 'derive_rule',
                'compute_expr', 'computation'):
        if field.get(key):
            return True
    storage = str(field.get('storage') or '').lower()
    source = str(field.get('source') or '').lower()
    if storage in ('virtual', 'computed') or source in ('virtual', 'computed'):
        return True
    return False


_LEGACY_VIEW_TARGETS: Optional[Dict[Tuple[str, str, str], Mapping]] = None


def _legacy_view_target_allowed(object_id: str, relation_id: str, target: str) -> bool:
    """存量读模型视图关系目标白名单（org_domain.yaml relation_alignment.legacy_view_targets）。"""
    global _LEGACY_VIEW_TARGETS
    if _LEGACY_VIEW_TARGETS is None:
        mapping: Dict[Tuple[str, str, str], Mapping] = {}
        try:
            from meta.core import org_domain
            alignment = org_domain.get_relation_alignment()
            for item in alignment.get('legacy_view_targets') or ():
                if isinstance(item, Mapping) and item.get('owner') and item.get('expiry'):
                    mapping[(str(item.get('object') or ''),
                             str(item.get('relation') or ''),
                             str(item.get('target') or ''))] = item
        except Exception:  # noqa: BLE001
            mapping = {}
        _LEGACY_VIEW_TARGETS = mapping
    return (object_id, relation_id, target) in _LEGACY_VIEW_TARGETS


def _is_view_object(schema: Mapping) -> bool:
    if schema.get('is_view'):
        return True
    object_type = str(schema.get('object_type') or '').strip().lower()
    return object_type in ('view', 'virtual')


def _valid_exempt_reason(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    text = value.strip()
    if len(text) < _EXEMPT_MIN_LEN:
        return False
    return text.lower() not in _EXEMPT_PLACEHOLDERS


def is_valid_exempt_reason(value: Any) -> bool:
    """字段级 relation_exempt_reason 是否合法（非空可读理由，≥8 字符）。"""
    return _valid_exempt_reason(value)


def is_valid_exempt_expiry(value: Any) -> bool:
    """字段级 relation_exempt_expiry 是否合法（YYYY-MM-DD 且未过期）。"""
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        expiry = datetime.date.fromisoformat(value.strip())
    except ValueError:
        return False
    return expiry >= datetime.date.today()


def field_exemption_valid(field: Mapping) -> bool:
    return (is_valid_exempt_reason(field.get('relation_exempt_reason'))
            and bool(str(field.get('relation_exempt_owner') or '').strip())
            and is_valid_exempt_expiry(field.get('relation_exempt_expiry')))


def _field_exemption_valid(field: Mapping) -> bool:
    return field_exemption_valid(field)


def _validate_constraint_shape(constraint: Any, object_id: str,
                               relation_id: Optional[str], name: str,
                               target: str) -> List[Dict[str, Any]]:
    issues: List[Dict[str, Any]] = []
    if not isinstance(constraint, Mapping):
        issues.append(issue(
            'REL-C-04', object=object_id, relation=relation_id,
            target=target or None,
            message='%s 必须是映射（field + value/values）' % name,
            hint='使用 {field: <目标字段>, value: <单值>} 或 values: [<值>...]'))
        return issues
    unknown = sorted(set(constraint) - CONSTRAINT_KEYS)
    if unknown:
        issues.append(issue(
            'REL-C-04', object=object_id, relation=relation_id,
            target=target or None,
            message='%s 存在未知键: %s' % (name, ','.join(unknown)),
            hint='约束只允许 field / value / values'))
    field = constraint.get('field')
    if not isinstance(field, str) or not field.strip():
        issues.append(issue(
            'REL-C-04', object=object_id, relation=relation_id,
            target=target or None,
            message='%s.field 必须是非空字符串' % name,
            hint='填写目标对象上的字段 id'))
    has_value = 'value' in constraint
    has_values = 'values' in constraint
    if has_value == has_values:
        issues.append(issue(
            'REL-C-04', object=object_id, relation=relation_id,
            target=target or None,
            message='%s 必须且只能声明 value 或 values 之一' % name,
            hint='二选一：单值用 value，多值用 values 非空列表'))
    if has_values:
        values = constraint.get('values')
        if not isinstance(values, list) or not values:
            issues.append(issue(
                'REL-C-04', object=object_id, relation=relation_id,
                target=target or None,
                message='%s.values 必须是非空列表' % name,
                hint='至少提供一个允许值'))
        elif any(item is None or (isinstance(item, str) and not item.strip())
                 for item in values):
            issues.append(issue(
                'REL-C-04', object=object_id, relation=relation_id,
                target=target or None,
                message='%s.values 不允许包含空值' % name))
    if has_value:
        value = constraint.get('value')
        if value is None or (isinstance(value, str) and not value.strip()):
            issues.append(issue(
                'REL-C-04', object=object_id, relation=relation_id,
                target=target or None,
                message='%s.value 不允许为空' % name))
    return issues


def validate_relation_local(schema: Any, object_id: str = ''
                            ) -> List[Dict[str, Any]]:
    """声明面（local）校验：REL-C-01/02/04/09/11（不依赖其它对象）。"""
    if not isinstance(schema, Mapping):
        return []
    oid = str(schema.get('id') or object_id or '')
    issues: List[Dict[str, Any]] = []
    relations = schema.get('relations')
    if relations is None:
        relations = []
    if not isinstance(relations, list):
        issues.append(issue(
            'REL-C-01', object=oid,
            message='relations 必须是列表（实际 %s）' % type(relations).__name__,
            hint='relations: [] 或 [{id, type, target, cardinality}, ...]'))
        relations = []
    seen_ids: set = set()
    fields = _fields_map(schema)
    for index, relation in enumerate(relations):
        if not isinstance(relation, Mapping):
            issues.append(issue(
                'REL-C-01', object=oid,
                message='relations[%d] 必须是映射' % index))
            continue
        rid = str(relation.get('id') or '') or None
        target = relation_target(relation)
        unknown = sorted(set(relation) - RELATION_KEYS)
        if unknown:
            issues.append(issue(
                'REL-C-01', object=oid, relation=rid, target=target or None,
                field=unknown[0],
                message='关系 %s 存在未知键: %s' % (
                    rid or 'relations[%d]' % index, ','.join(unknown)),
                hint='允许键见 relation_contract.RELATION_KEYS / 规格 §4.2 REL-C-01'))
        raw_id = relation.get('id')
        if not isinstance(raw_id, str) or not raw_id.strip():
            issues.append(issue(
                'REL-C-01', object=oid, relation=rid, target=target or None,
                message='relations[%d] 缺少必填 id' % index,
                hint='提供对象内唯一的 snake_case id（^[a-z][a-z0-9_]*$）'))
        else:
            if not _RELATION_ID_RE.match(raw_id):
                issues.append(issue(
                    'REL-C-01', object=oid, relation=rid, target=target or None,
                    message='关系 id 非法: %r（必须 ^[a-z][a-z0-9_]*$）' % raw_id))
            if raw_id in seen_ids:
                issues.append(issue(
                    'REL-C-06', object=oid, relation=rid, target=target or None,
                    message='关系 id 重复声明: %s' % raw_id))
            seen_ids.add(raw_id)
        raw_target = relation.get('target')
        raw_target_object = relation.get('target_object')
        if raw_target not in (None, '') and raw_target_object not in (None, '') \
                and str(raw_target) != str(raw_target_object):
            issues.append(issue(
                'REL-C-03', object=oid, relation=rid, target=target or None,
                message='target=%r 与 target_object=%r 不一致' % (
                    raw_target, raw_target_object)))
        if not target:
            issues.append(issue(
                'REL-C-01', object=oid, relation=rid,
                message='关系 %s 缺少必填 target' % (rid or 'relations[%d]' % index),
                hint='声明 target: <目标对象 id>'))
        elif not isinstance(raw_target, str) and not isinstance(
                raw_target_object, str):
            issues.append(issue(
                'REL-C-01', object=oid, relation=rid, target=target,
                message='target 必须是字符串'))
        rel_type = relation.get('type')
        if rel_type in (None, ''):
            issues.append(issue(
                'REL-C-01', object=oid, relation=rid, target=target or None,
                message='关系 %s 缺少必填 type' % (rid or 'relations[%d]' % index)))
        elif not isinstance(rel_type, str) or rel_type not in RELATION_TYPES:
            issues.append(issue(
                'REL-C-02', object=oid, relation=rid, target=target or None,
                message='type 非法: %r（允许 %s）' % (
                    rel_type, '/'.join(sorted(RELATION_TYPES)))))
        elif rel_type == 'many_to_many':
            issues.append(issue(
                'REL-C-02', object=oid, relation=rid, target=target or None,
                message='many_to_many 暂无中间对象承载键，禁止使用'))
        cardinality = relation.get('cardinality')
        if not isinstance(cardinality, str):
            issues.append(issue(
                'REL-C-02', object=oid, relation=rid, target=target or None,
                message='cardinality 必须是字符串枚举（实际 %r/%s）；请给 cardinality 加引号' % (
                    cardinality, type(cardinality).__name__),
                hint='cardinality: "1:1" / "1:N" / "N:1" / "N:M"'))
        else:
            canon = normalize_cardinality(cardinality)
            if canon not in CARDINALITY_VALUES:
                issues.append(issue(
                    'REL-C-02', object=oid, relation=rid, target=target or None,
                    message='cardinality 非法: %r（允许 %s）；请给 cardinality 加引号' % (
                        cardinality, '/'.join(CARDINALITY_VALUES))))
            elif cardinality != canon:
                issues.append(issue(
                    'REL-C-02', object=oid, relation=rid, target=target or None,
                    severity='warning',
                    message='cardinality 别名 %r 已归一为 %r（deprecated）' % (
                        cardinality, canon)))
        enforcement_raw = relation.get('enforcement')
        if enforcement_raw not in (None, ''):
            if not isinstance(enforcement_raw, str) \
                    or enforcement_raw not in ENFORCEMENT_VALUES:
                issues.append(issue(
                    'REL-C-02', object=oid, relation=rid, target=target or None,
                    message='enforcement 非法: %r（允许 %s）' % (
                        enforcement_raw, '/'.join(ENFORCEMENT_VALUES))))
        enforcement = resolve_enforcement(relation) \
            if isinstance(enforcement_raw, str) or enforcement_raw in (None, '') \
            else str(enforcement_raw)
        source_field = relation.get('source_field')
        if source_field is not None and not isinstance(source_field, str):
            issues.append(issue(
                'REL-C-01', object=oid, relation=rid, target=target or None,
                message='source_field 必须是字符串'))
        if enforcement == 'virtual':
            if source_field:
                issues.append(issue(
                    'REL-C-05', object=oid, relation=rid, target=target or None,
                    field=str(source_field),
                    message='virtual 关系禁止声明 source_field',
                    hint='删除 source_field 或改为 application/database'))
            description = relation.get('description')
            if not isinstance(description, str) or not description.strip():
                issues.append(issue(
                    'REL-C-05', object=oid, relation=rid, target=target or None,
                    message='virtual 关系必须写明 description（纯导航语义）'))
        elif enforcement in ('database', 'application') and not source_field:
            issues.append(issue(
                'REL-C-05', object=oid, relation=rid, target=target or None,
                message='持久化关系缺少 source_field（纯导航请显式 enforcement: virtual）',
                hint='补充 source_field 或标记 enforcement: virtual + description'))
        target_field = relation.get('target_field')
        if target_field is not None and not isinstance(target_field, str):
            issues.append(issue(
                'REL-C-01', object=oid, relation=rid, target=target or None,
                field='target_field', message='target_field 必须是字符串'))
        # 类型声明
        for key in ('name', 'description', 'note', 'display_format',
                    'on_delete_message'):
            value = relation.get(key)
            if value is not None and not isinstance(value, str):
                issues.append(issue(
                    'REL-C-01', object=oid, relation=rid, target=target or None,
                    field=key, message='%s 必须是字符串' % key))
        for key in ('semantics', 'ui_hints'):
            value = relation.get(key)
            if value is not None and not isinstance(value, Mapping):
                issues.append(issue(
                    'REL-C-01', object=oid, relation=rid, target=target or None,
                    field=key, message='%s 必须是映射' % key))
        for key in ('cascade_delete', 'ownership'):
            value = relation.get(key)
            if value is not None and not isinstance(value, bool):
                issues.append(issue(
                    'REL-C-01', object=oid, relation=rid, target=target or None,
                    field=key, message='%s 必须是布尔值' % key))
        on_delete = relation.get('on_delete')
        if on_delete is not None:
            norm = normalize_on_delete(on_delete)
            if not isinstance(on_delete, str) or norm not in ON_DELETE_VALUES:
                issues.append(issue(
                    'REL-C-02', object=oid, relation=rid, target=target or None,
                    field='on_delete',
                    message='on_delete 非法: %r（允许 %s）' % (
                        on_delete, '/'.join(ON_DELETE_VALUES))))
            elif on_delete != norm and isinstance(on_delete, str) \
                    and on_delete not in ON_DELETE_ALIASES:
                issues.append(issue(
                    'REL-C-02', object=oid, relation=rid, target=target or None,
                    field='on_delete', severity='warning',
                    message='on_delete 旧写法 %r 已归一为 %r（deprecated）' % (
                        on_delete, norm)))
            if relation.get('cascade_delete') is True \
                    and isinstance(on_delete, str) and norm != 'cascade':
                issues.append(issue(
                    'REL-C-02', object=oid, relation=rid, target=target or None,
                    field='cascade_delete',
                    message='cascade_delete=true 与 on_delete=%r 语义冲突' % on_delete))
        # [MTD 2026-12-23] reference_kind 枚举与 evidence_snapshot 结构约束
        # （D-MTD-06：单点校验，target pack MD-DEP-02 只聚合本模块输出）
        reference_kind = relation.get('reference_kind')
        if reference_kind not in (None, ''):
            if not isinstance(reference_kind, str) \
                    or reference_kind not in REFERENCE_KIND_VALUES:
                issues.append(issue(
                    'REL-C-02', object=oid, relation=rid, target=target or None,
                    field='reference_kind',
                    message='reference_kind 非法: %r（允许 %s）' % (
                        reference_kind, '/'.join(REFERENCE_KIND_VALUES))))
            elif reference_kind == 'evidence_snapshot':
                if enforcement != 'application':
                    issues.append(issue(
                        'REL-C-05', object=oid, relation=rid, target=target or None,
                        field='enforcement',
                        message='evidence_snapshot 必须 enforcement: application（禁止 database 外键）',
                        hint='设置 enforcement: application'))
                if not isinstance(on_delete, str) \
                        or normalize_on_delete(on_delete) != 'set_null':
                    issues.append(issue(
                        'REL-C-02', object=oid, relation=rid, target=target or None,
                        field='on_delete',
                        message='evidence_snapshot 必须声明 on_delete: set_null（删除证据源不删目标）',
                        hint='设置 on_delete: set_null'))
                if relation.get('cascade_delete') is True:
                    issues.append(issue(
                        'REL-C-05', object=oid, relation=rid, target=target or None,
                        field='cascade_delete',
                        message='evidence_snapshot 禁止 cascade_delete: true'))
                if relation.get('role_constraint') is not None:
                    issues.append(issue(
                        'REL-C-04', object=oid, relation=rid, target=target or None,
                        field='role_constraint',
                        message='evidence_snapshot 禁止业务校验型 role_constraint',
                        hint='证据快照只记录来源事实，不做角色约束校验'))
                if source_field:
                    sf = fields.get(str(source_field))
                    if isinstance(sf, Mapping):
                        if sf.get('nullable') is not True:
                            issues.append(issue(
                                'REL-C-05', object=oid, relation=rid,
                                target=target or None, field=str(source_field),
                                message='evidence_snapshot 的 source_field 必须 nullable: true（目标删除置空）'))
                        if sf.get('readonly') is not True:
                            issues.append(issue(
                                'REL-C-05', object=oid, relation=rid,
                                target=target or None, field=str(source_field),
                                message='evidence_snapshot 的 source_field 必须 readonly: true（证据写入后不可变）'))
        # 约束结构
        for name in ('role_constraint', 'target_constraint'):
            if relation.get(name) is not None:
                issues.extend(_validate_constraint_shape(
                    relation.get(name), oid, rid, name, target))
        # [ORG-ALIGN-P0-1] discriminator 多态判别器（{field, value}）
        discriminator = relation.get('discriminator')
        if discriminator is not None:
            if not isinstance(discriminator, Mapping):
                issues.append(issue(
                    'REL-C-04', object=oid, relation=rid, target=target or None,
                    message='discriminator 必须是映射 {field, value}'))
            else:
                unknown_d = sorted(set(discriminator) - DISCRIMINATOR_KEYS)
                if unknown_d:
                    issues.append(issue(
                        'REL-C-01', object=oid, relation=rid, target=target or None,
                        field=unknown_d[0],
                        message='discriminator 存在未知键: %s' % ','.join(unknown_d)))
                d_field = discriminator.get('field')
                d_value = discriminator.get('value')
                if not isinstance(d_field, str) or not d_field.strip():
                    issues.append(issue(
                        'REL-C-04', object=oid, relation=rid, target=target or None,
                        message='discriminator.field 必须是非空字符串'))
                elif d_field not in fields:
                    issues.append(issue(
                        'REL-C-04', object=oid, relation=rid, target=target or None,
                        field=d_field,
                        message='discriminator.field=%s 不存在于源对象 %s' % (d_field, oid)))
                else:
                    allowed_values = field_allowed_values(fields[d_field])
                    if allowed_values and d_value not in allowed_values:
                        issues.append(issue(
                            'REL-C-04', object=oid, relation=rid, target=target or None,
                            field=d_field,
                            message='discriminator.value=%r 不在源字段 %s.%s 枚举内' % (
                                d_value, oid, d_field)))
                if d_value is None or (isinstance(d_value, str) and not d_value.strip()):
                    issues.append(issue(
                        'REL-C-04', object=oid, relation=rid, target=target or None,
                        message='discriminator.value 不允许为空'))
                if not source_field:
                    issues.append(issue(
                        'REL-C-05', object=oid, relation=rid, target=target or None,
                        message='discriminator 关系必须声明 source_field'))
                if enforcement == 'database':
                    issues.append(issue(
                        'REL-C-05', object=oid, relation=rid, target=target or None,
                        message='discriminator 多态关系禁止 enforcement: database（不生成伪 FK）',
                        hint='改为 enforcement: application'))
        # 合并策略
        policy = relation.get('merge_policy')
        if policy not in (None, ''):
            if not isinstance(policy, str) or policy not in MERGE_POLICIES:
                issues.append(issue(
                    'REL-C-09', object=oid, relation=rid, target=target or None,
                    message='merge_policy 非法: %r（允许 %s）' % (
                        policy, '/'.join(sorted(MERGE_POLICIES)))))
            elif policy == 'exempt' and not str(
                    relation.get('merge_exempt_reason') or '').strip():
                issues.append(issue(
                    'REL-C-09', object=oid, relation=rid, target=target or None,
                    message='merge_policy=exempt 必须提供 merge_exempt_reason'))
        exempt_reason = relation.get('merge_exempt_reason')
        if exempt_reason not in (None, '') and not isinstance(exempt_reason, str):
            issues.append(issue(
                'REL-C-09', object=oid, relation=rid, target=target or None,
                message='merge_exempt_reason 必须是字符串'))
    # 字段级豁免
    covered_fields = {
        str(rel.get('source_field'))
        for rel in relations
        if isinstance(rel, Mapping)
        and rel.get('source_field')
        and isinstance(rel.get('cardinality'), str)
        and normalize_cardinality(rel.get('cardinality')) in ('N:1', '1:1')
    }
    for field in schema.get('fields') or ():
        if not isinstance(field, Mapping):
            continue
        exempt_keys = ('relation_exempt_reason', 'relation_exempt_owner',
                       'relation_exempt_expiry')
        if not any(key in field for key in exempt_keys):
            continue
        fid = str(field.get('id') or '')
        reason = field.get('relation_exempt_reason')
        if not _valid_exempt_reason(reason):
            issues.append(issue(
                'REL-C-11', object=oid, field=fid,
                message='relation_exempt_reason 必须是非空可读理由（去空白≥%d字符，禁止占位符）' % _EXEMPT_MIN_LEN,
                hint='写明为何该引用字段不建 relation（≥8 字符理由）'))
        owner = field.get('relation_exempt_owner')
        if not isinstance(owner, str) or not owner.strip():
            issues.append(issue(
                'REL-C-11', object=oid, field=fid,
                message='字段豁免必须声明 owner（relation_exempt_owner）',
                hint='登记责任域/负责人，如 domain-owner'))
        expiry = field.get('relation_exempt_expiry')
        if not is_valid_exempt_expiry(expiry):
            issues.append(issue(
                'REL-C-11', object=oid, field=fid,
                message='字段豁免 expiry 非法或已过期: %r（需 YYYY-MM-DD）' % (expiry,),
                hint='设置未到期的复审日期（YYYY-MM-DD）'))
        if fid in covered_fields:
            issues.append(issue(
                'REL-C-11', object=oid, field=fid, relation=None,
                message='字段 %s 已有 N:1/1:1 关系覆盖，不得同时声明 relation_exempt_reason' % fid,
                hint='删除豁免理由或删除对应关系（二选一）'))
        if fid not in fields:
            continue
    return issues


# -------------------------------------------------------------------- graph
def _edge(object_id: str, relation: Mapping, index: int) -> Dict[str, Any]:
    rid = str(relation.get('id') or 'relations[%d]' % index)
    cardinality = normalize_cardinality(relation.get('cardinality'))
    return {
        'object': object_id,
        'relation_id': rid,
        'index': index,
        'relation': relation,
        'type': str(relation.get('type') or ''),
        'target': relation_target(relation),
        'source_field': str(relation.get('source_field') or ''),
        'target_field': relation_target_field(relation),
        'cardinality': cardinality if isinstance(cardinality, str) else '',
        'enforcement': resolve_enforcement(relation),
    }


def build_relation_index(schemas: Mapping[str, Mapping]
                         ) -> Dict[str, Any]:
    """构建关系索引（稳定顺序：object → relation.id）。"""
    edges: List[Dict[str, Any]] = []
    by_object: Dict[str, List[Dict[str, Any]]] = {}
    for object_id in sorted(schemas):
        schema = schemas[object_id]
        if not isinstance(schema, Mapping):
            continue
        object_edges: List[Dict[str, Any]] = []
        for index, relation in enumerate(schema.get('relations') or ()):
            if isinstance(relation, Mapping):
                edge = _edge(object_id, relation, index)
                object_edges.append(edge)
                edges.append(edge)
        object_edges.sort(key=lambda item: item['relation_id'])
        by_object[object_id] = object_edges
    return {'edges': edges, 'by_object': by_object}


def _value_type_compatible(field: Mapping, value: Any) -> bool:
    ftype = str(field.get('type') or '').strip().lower()
    if ftype in ('integer', 'int', 'number', 'decimal', 'float', 'bigint'):
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if ftype in ('boolean', 'bool'):
        return isinstance(value, bool)
    allowed_values = field_allowed_values(field)
    if allowed_values:
        return value in allowed_values
    return True


def _jsonable(value: Any) -> Any:
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _check_constraint_graph(relation_id: Optional[str], object_id: str,
                            name: str, constraint: Any, target: str,
                            target_schema: Optional[Mapping],
                            target_fields: Mapping[str, Mapping],
                            issues: List[Dict[str, Any]]) -> None:
    if not isinstance(constraint, Mapping):
        return
    c_field = constraint.get('field')
    if not isinstance(c_field, str) or not c_field.strip():
        return
    if target_schema is None:
        return
    field_raw = target_fields.get(c_field)
    if field_raw is None:
        issues.append(issue(
            'REL-C-04', object=object_id, relation=relation_id,
            field=c_field, target=target or None,
            message='%s.field=%s 不存在于目标对象 %s' % (name, c_field, target)))
        return
    values = _constraint_values(constraint)
    bad = [value for value in values
           if not _value_type_compatible(field_raw, value)]
    if bad:
        issues.append(issue(
            'REL-C-04', object=object_id, relation=relation_id,
            field=c_field, target=target or None,
            message='%s 值类型/枚举与目标字段 %s.%s 不兼容: %r' % (
                name, target, c_field, bad)))


def validate_relation_graph(schemas: Mapping[str, Mapping]
                            ) -> List[Dict[str, Any]]:
    """引用面（graph）校验：REL-C-03/04/05/06/07/08/09/10/11。"""
    issues: List[Dict[str, Any]] = []
    index = build_relation_index(schemas)
    edges: List[Dict[str, Any]] = index['edges']
    fields_by_object = {
        object_id: _fields_map(schema)
        for object_id, schema in schemas.items() if isinstance(schema, Mapping)
    }

    # 反向导航 first-pass: 供方向规则与守卫绑定使用
    for edge in edges:
        oid = edge['object']
        rid = edge['relation_id']
        schema = schemas.get(oid) or {}
        relation = edge['relation']
        target = edge['target']
        target_field = edge['target_field']
        source_field = edge['source_field']
        enforcement = edge['enforcement']
        cardinality = edge['cardinality']
        target_schema = schemas.get(target) if target else None
        source_fields = fields_by_object.get(oid, {})

        # 显式守卫引用（REL-C-08）：只接受有效的 relation_id
        known_ids = {item['relation_id'] for item in edges if item['object'] == oid}
        valid_relation_ids = {
            rel_id for rel_id in known_ids
            if not (next((e for e in edges if e['object'] == oid
                          and e['relation_id'] == rel_id), {})
                    .get('enforcement') == 'virtual')
        }
        for guard in schema.get('guards') or ():
            if not isinstance(guard, Mapping) or guard.get('name') != 'relation_target_exists':
                continue
            params = guard.get('params') if isinstance(guard.get('params'), Mapping) else {}
            ref = str(params.get('relation_id') or '').strip()
            if ref and ref not in valid_relation_ids:
                issues.append(issue(
                    'REL-C-08', object=oid, relation=ref,
                    message='守卫 relation_target_exists 引用不存在或 virtual 的 relation_id=%s' % ref,
                    hint='修正 relation_id 或删除失效守卫声明'))

        # target / 字段存在性（REL-C-03）
        if not target:
            continue
        if target not in schemas:
            issues.append(issue(
                'REL-C-03', object=oid, relation=rid, target=target,
                message='关系 %s 的 target 对象不存在或为模板: %s' % (rid, target),
                hint='改指真实对象；失效声明应删除或修正'))
            continue
        if target_schema is None:
            continue
        # [ORG-ALIGN-P0-5 / D-ORA-01] 视图对象通用禁止作为持久化关系目标
        # （存量业务读模型带 owner/expiry 登记在 org_domain.yaml legacy_view_targets 白名单）
        if enforcement != 'virtual' and _is_view_object(target_schema) \
                and not _legacy_view_target_allowed(oid, rid, target):
            issues.append(issue(
                'REL-C-05', object=oid, relation=rid, target=target,
                message='视图/虚拟对象 %s 禁止作为持久化关系 target' % target,
                hint='改为 canonical 实体对象（如 org + target_constraint）'))
        target_fields = fields_by_object.get(target, {})
        if source_field and source_field not in source_fields:
            issues.append(issue(
                'REL-C-03', object=oid, relation=rid, field=source_field,
                target=target,
                message='source_field=%s 不存在于源对象 %s' % (source_field, oid)))
        if target_field not in target_fields:
            issues.append(issue(
                'REL-C-03', object=oid, relation=rid, field=target_field,
                target=target,
                message='target_field=%s 不存在于目标对象 %s' % (
                    target_field, target)))
        # 纯导航关系：只校验目标存在，不参与约束/执行/方向/合并/覆盖判定
        if enforcement == 'virtual':
            continue

        # 约束结构/目标字段/类型（REL-C-04）
        for name in ('role_constraint', 'target_constraint'):
            _check_constraint_graph(
                rid, oid, name, relation.get(name), target,
                target_schema, target_fields, issues)
        role_c = relation.get('role_constraint')
        target_c = relation.get('target_constraint')
        if isinstance(role_c, Mapping) and isinstance(target_c, Mapping) \
                and str(role_c.get('field') or '') == str(target_c.get('field') or '') \
                and role_c.get('field'):
            left = {_jsonable(v) for v in _constraint_values(role_c)}
            right = {_jsonable(v) for v in _constraint_values(target_c)}
            if left and right and not (left & right):
                issues.append(issue(
                    'REL-C-04', object=oid, relation=rid,
                    field=str(role_c.get('field')), target=target,
                    message='role_constraint 与 target_constraint 值域无交集'))

        # 执行方式与可执行性（REL-C-05）
        if enforcement not in ENFORCEMENT_VALUES:
            issues.append(issue(
                'REL-C-02', object=oid, relation=rid, target=target,
                message='enforcement 非法: %r' % enforcement))
        elif enforcement == 'database':
            if cardinality == '1:N':
                # 反向导航：目标侧持有外键列（不参与生成器 FK 产出）
                pass
            elif cardinality in ('N:1', '1:1'):
                if _is_view_object(target_schema):
                    issues.append(issue(
                        'REL-C-05', object=oid, relation=rid, target=target,
                        message='enforcement: database 不允许指向视图/虚拟对象 %s' % target,
                        hint='改为 application 或 virtual'))
                if target_field != 'id':
                    issues.append(issue(
                        'REL-C-05', object=oid, relation=rid, target=target,
                        field=target_field,
                        message='enforcement: database 只允许 target_field=id（当前 %s）' % target_field,
                        hint='非主键引用改为 application 并要求目标字段唯一'))
            else:
                issues.append(issue(
                    'REL-C-05', object=oid, relation=rid, target=target,
                    message='enforcement: database 仅支持 N:1/1:1/1:N（当前 %s）' % cardinality))
        elif enforcement == 'application':
            if target_field != 'id':
                target_field_raw = target_fields.get(target_field) or {}
                if not _is_unique_key(target_field_raw):
                    issues.append(issue(
                        'REL-C-05', object=oid, relation=rid, target=target,
                        field=target_field,
                        message='application 非主键目标 %s.%s 必须具备 unique 声明' % (
                            target, target_field)))


        # 合并策略（REL-C-09）
        if enforcement != 'virtual' and source_field \
                and target in ('party', 'party_relation', 'person_profile'):
            policy = str(relation.get('merge_policy') or '')
            exempt = str(relation.get('merge_exempt_reason') or '')
            if not policy and not exempt:
                issues.append(issue(
                    'REL-C-09', object=oid, relation=rid, target=target,
                    message='指向 %s 的关系必须声明 merge_policy 或 merge_exempt_reason' % target))
            elif policy and exempt and policy != 'exempt':
                issues.append(issue(
                    'REL-C-09', object=oid, relation=rid, target=target,
                    message='merge_policy=%s 与 merge_exempt_reason 不应同时声明' % policy))

        # 方向与双向（REL-C-07）
        if cardinality == '1:N':
            source_raw = source_fields.get(source_field)
            if source_field and not _is_unique_key(source_raw):
                issues.append(issue(
                    'REL-C-07', object=oid, relation=rid, field=source_field,
                    target=target,
                    message='1:N 关系的 source_field=%s 必须是源对象主键/唯一键' % source_field))
        if cardinality in ('N:1', '1:1') and target_schema is not None:
            for reverse in index['by_object'].get(target, ()):
                if reverse['object'] == oid \
                        and reverse['relation_id'] == rid:
                    continue
                if reverse['target'] != oid:
                    continue
                same_pair = (
                    reverse['source_field'] == target_field
                    and reverse['target_field'] == source_field)
                mirrored_card = (
                    (cardinality == 'N:1' and reverse['cardinality'] == '1:N')
                    or (cardinality == '1:1' and reverse['cardinality'] == '1:1'))
                if same_pair and not mirrored_card:
                    issues.append(issue(
                        'REL-C-07', object=oid, relation=rid, target=target,
                        message='双向关系 %s.%s 与 %s.%s 基数不镜像（%s vs %s）' % (
                            oid, rid, target, reverse['relation_id'],
                            cardinality, reverse['cardinality'])))
                elif not same_pair and reverse['source_field'] == source_field \
                        and reverse['target_field'] == target_field:
                    issues.append(issue(
                        'REL-C-07', object=oid, relation=rid, target=target,
                        message='双向关系字段不镜像: %s.%s ↔ %s.%s' % (
                            oid, rid, target, reverse['relation_id'])))

    # 重复 source_field（REL-C-06）
    groups: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    for edge in edges:
        if not edge['source_field']:
            continue
        groups.setdefault((edge['object'], edge['source_field']), []).append(edge)
    for (oid, source_field), group in sorted(groups.items()):
        if len(group) < 2:
            continue
        source_raw = fields_by_object.get(oid, {}).get(source_field)
        is_reverse_nav = all(
            edge['cardinality'] == '1:N' and _is_unique_key(source_raw)
            for edge in group)
        if is_reverse_nav:
            continue
        targets = {edge['target'] for edge in group}
        all_constrained = all(
            edge['relation'].get('role_constraint') is not None
            or edge['relation'].get('target_constraint') is not None
            for edge in group)
        distinct_targets = len(targets) == len(group)
        domains_disjoint = True
        for idx_i, first in enumerate(group):
            for second in group[idx_i + 1:]:
                for key in ('role_constraint', 'target_constraint'):
                    c1 = first['relation'].get(key)
                    c2 = second['relation'].get(key)
                    if isinstance(c1, Mapping) and isinstance(c2, Mapping) \
                            and str(c1.get('field') or '') == str(c2.get('field') or '') \
                            and c1.get('field'):
                        d1 = {_jsonable(v) for v in _constraint_values(c1)}
                        d2 = {_jsonable(v) for v in _constraint_values(c2)}
                        if d1 & d2:
                            domains_disjoint = False
        is_polymorphic = all_constrained and distinct_targets and domains_disjoint
        # [ORG-ALIGN-P0-1] discriminator 多态组：同判别字段、值互斥且覆盖源枚举
        discriminators = [edge['relation'].get('discriminator') for edge in group]
        if all(isinstance(item, Mapping) and item.get('field')
               for item in discriminators):
            d_fields = {str(item.get('field')) for item in discriminators}
            d_values = [_jsonable(item.get('value')) for item in discriminators]
            d_field = next(iter(d_fields))
            source_disc_field = fields_by_object.get(oid, {}).get(d_field)
            allowed = field_allowed_values(source_disc_field) if source_disc_field else []
            covered = set(d_values) >= {_jsonable(v) for v in allowed} if allowed else True
            if len(d_fields) == 1 and len(set(d_values)) == len(d_values) \
                    and distinct_targets and covered:
                continue
            for edge in group:
                issues.append(issue(
                    'REL-C-06', object=oid, relation=edge['relation_id'],
                    field=source_field, target=edge['target'],
                    message='discriminator 多态组非法（需同判别字段、值互斥、覆盖源枚举: %s）' % d_field,
                    hint='修复 discriminator.field/value 或补充缺失判别分支'))
            continue
        if is_polymorphic:
            continue
        for edge in group:
            issues.append(issue(
                'REL-C-06', object=oid, relation=edge['relation_id'],
                field=source_field, target=edge['target'],
                message='同一 source_field=%s 存在多条冲突关系（仅允许反向导航、互斥多态约束或 discriminator）' % source_field))

    # 引用字段覆盖（REL-C-10）+ 豁免冲突（REL-C-11，图侧补充）
    coverage = analyze_reference_coverage(schemas, index=index)
    for item in coverage['uncovered_fields']:
        issues.append(issue(
            'REL-C-10', object=item['object'], field=item['field'],
            message='引用字段 %s 既无关系声明也无 relation_exempt_reason' % item['field'],
            hint='声明 N:1/1:1 关系或填写字段 relation_exempt_reason'))
    for field in coverage.get('exempt_conflicts') or ():
        issues.append(issue(
            'REL-C-11', object=field['object'], field=field['field'],
            relation=field.get('relation'),
            message='引用字段 %s 同时存在关系声明与 relation_exempt_reason' % field['field'],
            hint='删除豁免理由或删除对应关系（二选一）'))
    issues.sort(key=lambda item: (
        item.get('object') or '', item.get('relation') or '',
        item.get('field') or '', item.get('code') or '',
        item.get('message') or ''))
    return issues


def analyze_reference_coverage(schemas: Mapping[str, Mapping], *,
                               index: Optional[Dict[str, Any]] = None
                               ) -> Dict[str, Any]:
    """引用字段覆盖分析：covered / exempted / uncovered / candidate_fields。"""
    if index is None:
        index = build_relation_index(schemas)
    covered: List[Dict[str, str]] = []
    exempted: List[Dict[str, Any]] = []
    uncovered: List[Dict[str, str]] = []
    exempt_conflicts: List[Dict[str, Any]] = []
    for object_id in sorted(schemas):
        schema = schemas[object_id]
        if not isinstance(schema, Mapping) or _is_view_object(schema):
            continue
        # 覆盖范围与父规格 MD-REL-05 一致：仅主数据对象（声明 master_data_profile）
        if not schema.get('master_data_profile'):
            continue
        edges = index['by_object'].get(object_id, ())
        cover_map: Dict[str, str] = {}
        for edge in edges:
            if edge['cardinality'] in ('N:1', '1:1') and edge['source_field']:
                cover_map.setdefault(edge['source_field'], edge['relation_id'])
        for field in schema.get('fields') or ():
            if not isinstance(field, Mapping):
                continue
            fid = str(field.get('id') or '')
            if not fid or fid in SYSTEM_REFERENCE_FIELDS \
                    or not _REF_FIELD_RE.search(fid):
                continue
            if _is_derived_field(field):
                continue
            if fid in cover_map:
                covered.append({'object': object_id, 'field': fid,
                                'relation': cover_map[fid]})
                if any(key in field for key in (
                        'relation_exempt_reason', 'relation_exempt_owner',
                        'relation_exempt_expiry')):
                    exempt_conflicts.append({
                        'object': object_id, 'field': fid,
                        'relation': cover_map[fid]})
                continue
            if _field_exemption_valid(field):
                exempted.append({
                    'object': object_id, 'field': fid,
                    'reason': str(field.get('relation_exempt_reason')),
                    'owner': str(field.get('relation_exempt_owner')),
                    'expiry': str(field.get('relation_exempt_expiry')),
                })
            elif any(key in field for key in (
                    'relation_exempt_reason', 'relation_exempt_owner',
                    'relation_exempt_expiry')):
                # 豁免缺 owner/expiry 或理由非法：local 报 REL-C-11，覆盖视为未覆盖
                uncovered.append({'object': object_id, 'field': fid})
            else:
                uncovered.append({'object': object_id, 'field': fid})
    return {
        'covered_fields': covered,
        'exempted_fields': exempted,
        'uncovered_fields': uncovered,
        'exempt_conflicts': exempt_conflicts,
        'candidate_fields': len(covered) + len(exempted) + len(uncovered),
    }


def validate_all(schemas: Mapping[str, Mapping]
                 ) -> List[Dict[str, Any]]:
    """执行 local + graph 全量校验（稳定排序）。"""
    issues: List[Dict[str, Any]] = []
    for object_id in sorted(schemas):
        schema = schemas[object_id]
        if isinstance(schema, Mapping):
            issues.extend(validate_relation_local(schema, object_id))
    issues.extend(validate_relation_graph(schemas))
    issues.sort(key=lambda item: (
        item.get('object') or '', item.get('relation') or '',
        item.get('field') or '', item.get('code') or '',
        item.get('message') or ''))
    return issues


def summarize(issues: Iterable[Mapping[str, Any]]) -> Dict[str, Any]:
    """按规则统计 issues（ERROR 计数，WARN 单列）。"""
    by_rule: Dict[str, int] = {rule: 0 for rule in RULES}
    errors = 0
    warnings = 0
    for item in issues:
        code = str(item.get('code') or '')
        if code in by_rule:
            by_rule[code] += 1
        if str(item.get('severity') or 'error').lower() == 'error':
            errors += 1
        else:
            warnings += 1
    return {
        'errors': errors,
        'warnings': warnings,
        'total': errors + warnings,
        'by_rule': by_rule,
    }
