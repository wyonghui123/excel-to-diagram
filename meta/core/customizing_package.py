# -*- coding: utf-8 -*-
"""通用 Customizing Package（Export/Import）owner 契约（CD-4 契约前置）。

边界（spec-layered-config-delivery §1.2 / §3.2 / §3.3 / §9 决策 5/9）：
- 本模块是 component 封闭集合、manifest/JSON Schema、规范化 zip/MANIFEST.sha256、
  依赖拓扑、scope 过滤与零写入 plan 的唯一代码 owner；
- 只提供纯函数与契约测试：不建运行时表、不写库、不提供 API/UI（运行时 apply/
  账本待 CD-4 真实触发门禁后接线）；
- 字段/导出清单从 ``meta/schemas`` + ``schema_metadata`` + ``RULE_TARGETS`` 派生，
  禁止在适配器/前端/文档另抄第二份字段清单；
- 主数据种子不属于本包（由 ``master_data_seed_contract`` 独立闸口 fail-closed）。
"""
from __future__ import annotations

import copy
import functools
import hashlib
import io
import re
import zipfile
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from meta.core import schema_metadata as sm
from meta.core.attribute_origin import PROVENANCE_FIELDS as _ATTRIBUTE_PROVENANCE_FIELDS
from meta.core.master_data_seed_contract import (
    SeedContractError,
    plan_seed_import,
    validate_config_package_seed_isolation,
    validate_seed_manifest,
)
from meta.core.rule_package import PACKAGE_CODE_PATTERN, parse_version
from meta.core.rule_targets import RULE_TARGETS
from meta.core.upgrade_preview_contract import (
    build_preview_report,
    classify_row_disposition,
    row_key,
)
from tools.lib.release_manifest import canonical_json_bytes, canonical_json_sha256

PACKAGE_FORMAT_VERSION = '1.0'
SUPPORTED_FORMAT_MAJOR = 1
COMPONENT_SCHEMA_VERSION = '1.0'
MANIFEST_NAME = 'manifest.json'
MANIFEST_SHA_NAME = 'MANIFEST.sha256'

PACKAGE_MANIFEST_FIELDS: Tuple[str, ...] = (
    'package_format_version', 'package_code', 'publisher',
    'version', 'scope', 'components',
)
PACKAGE_COMPONENT_FIELDS: Tuple[str, ...] = (
    'kind', 'name', 'schema_version', 'payload', 'checksum', 'depends_on',
)
#: 组件应用策略（种子/声明式配置/规则包）
APPLY_POLICIES: Tuple[str, ...] = ('seed', 'declarative', 'package_rule')
#: 不随包导出的系统/租户归属/宿主 provenance 字段（始终由宿主环境管理；
#: provenance 集合固定由 meta/core/attribute_origin.py 声明，禁止在适配器另抄）
EXPORT_SYSTEM_EXCLUDED_FIELDS: Tuple[str, ...] = (
    'id', 'tenant_id', 'created_at', 'created_by', 'updated_at', 'updated_by',
) + tuple(_ATTRIBUTE_PROVENANCE_FIELDS)
#: §3.3 依赖顺序（拓扑排序时的等价顺序）
COMPONENT_APPLY_ORDER: Tuple[str, ...] = (
    'type_dictionary', 'attribute_dictionary', 'numbering',
    'control_parameter', 'line_type_assignment', 'doc_conversion',
    'rule_model',
)

_COMPONENT_DECLARATIONS: Tuple[Dict[str, Any], ...] = (
    {
        'kind': 'type_dictionary',
        'title': '类型字典',
        'apply_policy': 'seed',
        'schemas': ('type_definition',),
        'rule_targets': (),
        'depends_on': (),
        'owner': 'meta.core.type_dictionary_tenant',
        'validator': 'meta.services.type_definition_guard_service',
    },
    {
        'kind': 'numbering',
        'title': '编号序列',
        'apply_policy': 'seed',
        'schemas': ('number_sequence',),
        'rule_targets': (),
        'depends_on': (),
        'owner': 'meta.services.document_number_service',
        'validator': 'meta.core.schema_metadata',
    },
    {
        'kind': 'control_parameter',
        'title': '控制参数取值',
        'apply_policy': 'seed',
        'schemas': ('control_parameter_value',),
        'rule_targets': ('control_parameter_value',),
        'depends_on': (),
        'owner': 'meta.services.control_parameter_service',
        'validator': 'meta.services.control_parameter_service',
    },
    {
        'kind': 'line_type_assignment',
        'title': '行类型确定规则',
        'apply_policy': 'seed',
        'schemas': ('line_type_assignment',),
        'rule_targets': ('line_type_assignment',),
        'depends_on': ('type_dictionary',),
        'owner': 'meta.services.line_type_service',
        'validator': 'meta.services.line_type_service',
    },
    {
        'kind': 'doc_conversion',
        'title': 'Document Conversion / Copy Control',
        'apply_policy': 'declarative',
        'schemas': ('doc_flow_lookup', 'doc_flow_rule'),
        'rule_targets': (),
        'depends_on': ('type_dictionary',),
        'owner': 'meta.core.doc_conversion_contract',
        'validator': 'meta.core.doc_conversion_contract',
    },
    {
        'kind': 'attribute_dictionary',
        'title': '属性/特征字典',
        'apply_policy': 'declarative',
        'schemas': (
            'attribute_definition', 'attribute_scope',
            'item_group_attributes',
        ),
        'rule_targets': (),
        'depends_on': (),
        'owner': 'meta.services.attribute_scope_service',
        'validator': 'meta.services.attribute_lint_service',
    },
    {
        'kind': 'rule_model',
        'title': '规则模型（决策表/命名决策/变体/自定义字段）',
        'apply_policy': 'package_rule',
        'schemas': (
            'decision_table', 'decision_table_entry', 'decision_definition',
            'decision_variant', 'rule_custom_field',
        ),
        'rule_targets': (
            'decision_table', 'decision_definition', 'decision_variant',
        ),
        'depends_on': (),
        'owner': 'meta.core.rule_package',
        'validator': 'meta.core.rule_package',
    },
)

#: component 封闭集合（顺序与 spec §3.2 一致；审计守卫比对唯一真源）
COMPONENT_KINDS: Tuple[str, ...] = tuple(
    item['kind'] for item in _COMPONENT_DECLARATIONS)

CUSTOMIZING_PACKAGE_INVALID = 'CUSTOMIZING_PACKAGE_INVALID'
CUSTOMIZING_COMPONENT_UNKNOWN = 'CUSTOMIZING_COMPONENT_UNKNOWN'
CUSTOMIZING_COMPONENT_DUPLICATED = 'CUSTOMIZING_COMPONENT_DUPLICATED'
CUSTOMIZING_COMPONENT_PAYLOAD_INVALID = 'CUSTOMIZING_COMPONENT_PAYLOAD_INVALID'
CUSTOMIZING_COMPONENT_DEP_MISSING = 'CUSTOMIZING_COMPONENT_DEP_MISSING'
CUSTOMIZING_COMPONENT_DEP_CYCLE = 'CUSTOMIZING_COMPONENT_DEP_CYCLE'
CUSTOMIZING_PACKAGE_CHECKSUM_MISMATCH = 'CUSTOMIZING_PACKAGE_CHECKSUM_MISMATCH'
CUSTOMIZING_PACKAGE_SCOPE_DENIED = 'CUSTOMIZING_PACKAGE_SCOPE_DENIED'
CUSTOMIZING_SCHEMA_MAJOR_UNSUPPORTED = 'CUSTOMIZING_SCHEMA_MAJOR_UNSUPPORTED'
CUSTOMIZING_PACKAGE_SEED_FORBIDDEN = 'CUSTOMIZING_PACKAGE_SEED_FORBIDDEN'
CUSTOMIZING_PACKAGE_ZIP_INVALID = 'CUSTOMIZING_PACKAGE_ZIP_INVALID'
CUSTOMIZING_PACKAGE_APPROVAL_REQUIRED = 'CUSTOMIZING_PACKAGE_APPROVAL_REQUIRED'
CUSTOMIZING_COMPONENT_NOT_SEED_POLICY = 'CUSTOMIZING_COMPONENT_NOT_SEED_POLICY'
CUSTOMIZING_ERROR_CODES: Tuple[str, ...] = (
    CUSTOMIZING_PACKAGE_INVALID,
    CUSTOMIZING_COMPONENT_UNKNOWN,
    CUSTOMIZING_COMPONENT_DUPLICATED,
    CUSTOMIZING_COMPONENT_PAYLOAD_INVALID,
    CUSTOMIZING_COMPONENT_DEP_MISSING,
    CUSTOMIZING_COMPONENT_DEP_CYCLE,
    CUSTOMIZING_PACKAGE_CHECKSUM_MISMATCH,
    CUSTOMIZING_PACKAGE_SCOPE_DENIED,
    CUSTOMIZING_SCHEMA_MAJOR_UNSUPPORTED,
    CUSTOMIZING_PACKAGE_SEED_FORBIDDEN,
    CUSTOMIZING_PACKAGE_ZIP_INVALID,
    CUSTOMIZING_PACKAGE_APPROVAL_REQUIRED,
    CUSTOMIZING_COMPONENT_NOT_SEED_POLICY,
)
_PUBLISHER_RE = re.compile(r'^[a-z][a-z0-9_.-]{0,63}$')
_VERSION_TEXT_RE = re.compile(r'^(\d+)\.(\d+)(?:\.(\d+))?$')
_SHA256_RE = re.compile(r'^[0-9a-f]{64}$')
_MANIFEST_LINE_RE = re.compile(r'^([0-9a-f]{64})  (.+)$')


class CustomizingPackageError(ValueError):
    """配置包契约错误（携带稳定错误码）。"""

    def __init__(self, code: str, message: str):
        super().__init__('[%s] %s' % (code, message))
        self.code = code
        self.message = message


def _fail(code: str, message: str) -> CustomizingPackageError:
    return CustomizingPackageError(code, message)


def _non_empty_text(value: Any) -> str:
    return str(value or '').strip()


def _value_text(value: Any) -> str:
    if value is None:
        return ''
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, (Mapping, list, tuple)):
        return canonical_json_bytes(value).decode('utf-8')
    return str(value).strip()


def _validate_contract_version(value: Any, label: str) -> str:
    text = _non_empty_text(value)
    match = _VERSION_TEXT_RE.match(text)
    if not match:
        raise _fail(
            CUSTOMIZING_PACKAGE_INVALID,
            '%s 版本格式非法: %r' % (label, value))
    if int(match.group(1)) != SUPPORTED_FORMAT_MAJOR:
        raise _fail(
            CUSTOMIZING_SCHEMA_MAJOR_UNSUPPORTED,
            '%s major 版本不支持: %r（支持 major=%d）'
            % (label, value, SUPPORTED_FORMAT_MAJOR))
    return text


def derive_export_fields(schema_name: str) -> Tuple[str, ...]:
    """从 schema 元数据派生可导出字段（排除宿主系统字段）。"""
    excluded = set(EXPORT_SYSTEM_EXCLUDED_FIELDS)
    return tuple(
        field for field in sm.schema_field_names(schema_name)
        if field not in excluded)


def derive_required_fields(schema_name: str) -> Tuple[str, ...]:
    """从 schema 必填声明派生（仅保留可导出字段）。"""
    exported = set(derive_export_fields(schema_name))
    return tuple(
        field for field in sm.schema_required_fields(schema_name)
        if field in exported)


def derive_key_fields(schema_name: str,
                      rule_target: Optional[str] = None) -> Tuple[str, ...]:
    """从 schema semantics.business_key / RULE_TARGETS 派生业务键字段。"""
    doc = sm.load_schema_document(schema_name)
    semantics = doc.get('semantics')
    raw_fields: Sequence[Any] = ()
    if isinstance(semantics, Mapping) and isinstance(
            semantics.get('business_key'), (list, tuple)):
        raw_fields = semantics.get('business_key') or ()
    if not raw_fields and isinstance(semantics, Mapping) and isinstance(
            semantics.get('rule_target'), Mapping):
        raw_fields = semantics['rule_target'].get('key_fields') or ()
    if not raw_fields and rule_target:
        target = RULE_TARGETS.get(rule_target) or {}
        raw_fields = target.get('key_fields') or ()
    if not raw_fields:
        for target_spec in RULE_TARGETS.values():
            if (isinstance(target_spec, Mapping)
                    and target_spec.get('schema') == schema_name):
                raw_fields = target_spec.get('key_fields') or ()
                if raw_fields:
                    break
    excluded = set(EXPORT_SYSTEM_EXCLUDED_FIELDS)
    fields = [
        str(field) for field in raw_fields
        if field and str(field) not in excluded
    ]
    if not fields:
        display = doc.get('display_name_field')
        if display and str(display) not in excluded:
            fields = [str(display)]
    if not fields:
        fields = list(derive_required_fields(schema_name))[:1]
    if not fields:
        raise _fail(
            CUSTOMIZING_COMPONENT_PAYLOAD_INVALID,
            '无法从 schema %s 派生业务键字段' % schema_name)
    return tuple(fields)


def derive_plan_key_fields(schema_name: str,
                           rule_target: Optional[str] = None) -> Tuple[str, ...]:
    """派生包交付 plan/apply 逻辑键：优先 semantics.package_key，缺省回退业务键。"""
    doc = sm.load_schema_document(schema_name)
    semantics = doc.get('semantics')
    raw_fields: Sequence[Any] = ()
    if isinstance(semantics, Mapping) and isinstance(
            semantics.get('package_key'), (list, tuple)):
        raw_fields = semantics.get('package_key') or ()
    exported = set(derive_export_fields(schema_name))
    fields = [
        str(field) for field in raw_fields
        if field and str(field) in exported
    ]
    if fields:
        return tuple(fields)
    return derive_key_fields(schema_name, rule_target=rule_target)


def derive_plan_key_aliases(schema_name: str) -> Dict[str, str]:
    """派生逻辑键字段的旧包回退字段（schema 字段 semantics.package_legacy_field）。"""
    exported = set(derive_export_fields(schema_name))
    aliases: Dict[str, str] = {}
    for field_meta in sm.schema_fields(schema_name):
        field_id = str(field_meta.get('id') or '')
        semantics = field_meta.get('semantics')
        if not field_id or not isinstance(semantics, Mapping):
            continue
        legacy = _non_empty_text(semantics.get('package_legacy_field'))
        if legacy and legacy in exported:
            aliases[field_id] = legacy
    return aliases


def plan_row_key(entity: Mapping[str, Any],
                 row: Mapping[str, Any]) -> Tuple[Tuple[str, ...], bool]:
    """计算 plan/apply 逻辑键，返回 (key, used_legacy)。

    新格式优先使用稳定编码字段；旧包缺稳定字段且回退字段非空时按回退字段组键。
    """
    plan_fields = tuple(
        entity.get('plan_key_fields') or entity.get('key_fields') or ())
    aliases = dict(entity.get('plan_key_aliases') or {})
    values: List[str] = []
    used_legacy = False
    for field in plan_fields:
        value = row.get(field)
        if _value_text(value) == '':
            alias = aliases.get(field)
            if alias and _value_text(row.get(alias)) != '':
                value = row.get(alias)
                used_legacy = True
        values.append(_value_text(value))
    return tuple(values), used_legacy


def legacy_row_key(entity: Mapping[str, Any],
                   row: Mapping[str, Any]) -> Optional[Tuple[str, ...]]:
    """按旧包回退字段组键（用于旧包行与既有行的兼容匹配）。"""
    plan_fields = tuple(
        entity.get('plan_key_fields') or entity.get('key_fields') or ())
    aliases = dict(entity.get('plan_key_aliases') or {})
    if not aliases:
        return None
    values: List[str] = []
    used_alias = False
    for field in plan_fields:
        alias = aliases.get(field)
        if alias and _value_text(row.get(alias)) != '':
            values.append(_value_text(row.get(alias)))
            used_alias = True
        elif _value_text(row.get(field)) != '':
            values.append(_value_text(row.get(field)))
        else:
            return None
    return tuple(values) if used_alias else None


def _json_schema_type(field_type: Any) -> Any:
    text = str(field_type or 'string').strip().lower()
    if text in ('integer', 'int'):
        return 'integer'
    if text in ('number', 'decimal', 'float', 'double'):
        return 'number'
    if text in ('boolean', 'bool'):
        return 'boolean'
    if text in ('json', 'object'):
        return ['object', 'array', 'string']
    if text in ('array', 'list'):
        return 'array'
    return 'string'


def _rule_target_for_schema(declaration: Mapping[str, Any],
                            schema_name: str) -> Optional[str]:
    for target in declaration.get('rule_targets') or ():
        spec = RULE_TARGETS.get(target) or {}
        if spec.get('schema') == schema_name:
            return str(target)
    return None


def build_component_registry() -> Dict[str, Dict[str, Any]]:
    """按 owner 声明 + schema 元数据派生 component registry（不缓存）。"""
    registry: Dict[str, Dict[str, Any]] = {}
    for declaration in _COMPONENT_DECLARATIONS:
        kind = str(declaration['kind'])
        entities: Dict[str, Dict[str, Any]] = {}
        all_exported: List[str] = []
        for schema_name in declaration['schemas']:
            exported = derive_export_fields(schema_name)
            for field in exported:
                if field not in all_exported:
                    all_exported.append(field)
            field_types = sm.schema_field_types(schema_name)
            entities[schema_name] = {
                'schema': schema_name,
                'table': str(
                    sm.load_schema_document(schema_name).get('table_name')
                    or schema_name),
                'key_fields': derive_key_fields(
                    schema_name,
                    rule_target=_rule_target_for_schema(
                        declaration, schema_name)),
                'plan_key_fields': derive_plan_key_fields(
                    schema_name,
                    rule_target=_rule_target_for_schema(
                        declaration, schema_name)),
                'plan_key_aliases': tuple(
                    sorted(derive_plan_key_aliases(schema_name).items())),
                'export_fields': exported,
                'required_fields': derive_required_fields(schema_name),
                'excluded_fields': tuple(
                    field for field in sm.schema_field_names(schema_name)
                    if field in EXPORT_SYSTEM_EXCLUDED_FIELDS),
                'field_types': {
                    field: _json_schema_type(field_types.get(field))
                    for field in exported
                },
            }
        excluded_fields = []
        for entity in entities.values():
            for field in entity['excluded_fields']:
                if field not in excluded_fields:
                    excluded_fields.append(field)
        if str(declaration['apply_policy']) not in APPLY_POLICIES:
            raise _fail(
                CUSTOMIZING_PACKAGE_INVALID,
                '%s apply_policy 非法: %r'
                % (kind, declaration['apply_policy']))
        registry[kind] = {
            'kind': kind,
            'title': str(declaration['title']),
            'schema_version': COMPONENT_SCHEMA_VERSION,
            'apply_policy': str(declaration['apply_policy']),
            'depends_on': tuple(declaration.get('depends_on') or ()),
            'rule_targets': tuple(declaration.get('rule_targets') or ()),
            'owner': str(declaration.get('owner') or ''),
            'validator': str(declaration.get('validator') or ''),
            'exclude_fields': tuple(excluded_fields),
            'entities': entities,
            'export_fields': tuple(all_exported),
        }
    return registry


@functools.lru_cache(maxsize=1)
def _cached_registry() -> Dict[str, Dict[str, Any]]:
    return build_component_registry()


def component_registry() -> Dict[str, Dict[str, Any]]:
    """返回 component registry 深拷贝（唯一代码 owner 的只读视图）。"""
    return copy.deepcopy(_cached_registry())


def component_spec(kind: str) -> Dict[str, Any]:
    registry = _cached_registry()
    if kind not in registry:
        raise _fail(
            CUSTOMIZING_COMPONENT_UNKNOWN,
            '未知 component kind: %r（合法: %s）'
            % (kind, '/'.join(COMPONENT_KINDS)))
    return copy.deepcopy(registry[kind])


def _normalize_depends_on(kind: str,
                          depends_on: Any) -> Tuple[str, ...]:
    if depends_on is None:
        raw: Sequence[Any] = ()
    elif isinstance(depends_on, str):
        raw = (depends_on,)
    elif isinstance(depends_on, (list, tuple)):
        raw = depends_on
    else:
        raise _fail(
            CUSTOMIZING_PACKAGE_INVALID,
            '%s.depends_on 必须为字段列表' % kind)
    result: List[str] = []
    for item in raw:
        dep = _non_empty_text(item)
        if not dep or dep not in COMPONENT_KINDS:
            raise _fail(
                CUSTOMIZING_COMPONENT_UNKNOWN,
                '%s.depends_on 含未知 component kind: %r' % (kind, item))
        if dep == kind:
            raise _fail(
                CUSTOMIZING_COMPONENT_DEP_CYCLE,
                'component 不得依赖自身: %s' % kind)
        if dep not in result:
            result.append(dep)
    return tuple(sorted(result))


def validate_component_payload(
        kind: str, payload: Any) -> Dict[str, List[Dict[str, Any]]]:
    """按 registry 派生实体/字段/业务键校验 payload（fail-closed）。"""
    spec = component_spec(kind)
    entities = spec['entities']
    if not isinstance(payload, Mapping) or not payload:
        raise _fail(
            CUSTOMIZING_COMPONENT_PAYLOAD_INVALID,
            '%s.payload 必须为非空对象（经 registry 派生实体清单）' % kind)
    unknown_entities = sorted(
        str(name) for name in payload if str(name) not in entities)
    if unknown_entities:
        raise _fail(
            CUSTOMIZING_COMPONENT_PAYLOAD_INVALID,
            '%s.payload 含未登记实体: %s'
            % (kind, ','.join(unknown_entities)))
    normalized: Dict[str, List[Dict[str, Any]]] = {}
    total_rows = 0
    for schema_name in entities:
        if schema_name not in payload:
            continue
        rows = payload[schema_name]
        if not isinstance(rows, (list, tuple)):
            raise _fail(
                CUSTOMIZING_COMPONENT_PAYLOAD_INVALID,
                '%s.payload.%s 必须为行列表' % (kind, schema_name))
        entity = entities[schema_name]
        allowed = set(entity['export_fields'])
        required = set(entity['required_fields'])
        legacy_aliases = dict(entity.get('plan_key_aliases') or {})
        key_fields = tuple(entity['key_fields'])
        seen_keys = set()
        normalized_rows: List[Dict[str, Any]] = []
        for index, row in enumerate(rows):
            row_no = index + 1
            if not isinstance(row, Mapping):
                raise _fail(
                    CUSTOMIZING_COMPONENT_PAYLOAD_INVALID,
                    '%s.%s 第 %d 行必须为对象' % (kind, schema_name, row_no))
            unknown_fields = sorted(
                str(field) for field in row if str(field) not in allowed)
            if unknown_fields:
                raise _fail(
                    CUSTOMIZING_COMPONENT_PAYLOAD_INVALID,
                    '%s.%s 第 %d 行含未登记字段: %s'
                    % (kind, schema_name, row_no, ','.join(unknown_fields)))
            row_dict = {str(field): copy.deepcopy(value)
                        for field, value in row.items()}
            # 旧包兼容：稳定编码字段缺失但回退字段（如 attribute_id / item_group_id）
            # 有值时视为满足必填；新包仍要求稳定编码字段完整。
            missing_required = sorted(
                field for field in required - set(row_dict)
                if not (
                    field in legacy_aliases
                    and _value_text(row_dict.get(legacy_aliases[field])) != ''
                ))
            if missing_required:
                raise _fail(
                    CUSTOMIZING_COMPONENT_PAYLOAD_INVALID,
                    '%s.%s 第 %d 行缺少必填字段: %s'
                    % (kind, schema_name, row_no,
                       ','.join(missing_required)))
            # 可空业务键维度（如控制参数的 org/单据类型/行类型/物料组）
            # 允许缺省/空值；非空键字段缺失仍 fail-closed。
            nullable_keys = {
                field for field in key_fields
                if (sm.schema_field_meta(schema_name, field) or {}).get('nullable')
            }
            missing_keys = [
                field for field in key_fields
                if field not in nullable_keys
                and _value_text(row_dict.get(field)) == ''
            ]
            if missing_keys:
                raise _fail(
                    CUSTOMIZING_COMPONENT_PAYLOAD_INVALID,
                    '%s.%s 第 %d 行缺少业务键字段: %s'
                    % (kind, schema_name, row_no, ','.join(missing_keys)))
            try:
                key = row_key(row_dict, key_fields)
            except Exception as exc:  # noqa: BLE001
                raise _fail(
                    CUSTOMIZING_COMPONENT_PAYLOAD_INVALID, str(exc)) from exc
            if key in seen_keys:
                raise _fail(
                    CUSTOMIZING_COMPONENT_PAYLOAD_INVALID,
                    '%s.%s payload 内业务键重复: %s'
                    % (kind, schema_name, key))
            seen_keys.add(key)
            normalized_rows.append(row_dict)
        if normalized_rows:
            normalized[schema_name] = normalized_rows
            total_rows += len(normalized_rows)
    if total_rows == 0:
        raise _fail(
            CUSTOMIZING_COMPONENT_PAYLOAD_INVALID,
            '%s.payload 不能为空（至少一行）' % kind)
    return normalized


def _component_checksum(component: Mapping[str, Any]) -> str:
    material = {
        'kind': component['kind'],
        'name': component['name'],
        'schema_version': component['schema_version'],
        'payload': component['payload'],
        'depends_on': list(component['depends_on']),
    }
    return canonical_json_sha256(material)


def seal_component(
        kind: str,
        name: str,
        payload: Mapping[str, Any],
        *,
        schema_version: str = COMPONENT_SCHEMA_VERSION,
        depends_on: Sequence[str] = ()) -> Dict[str, Any]:
    """校验 payload 并生成带确定性 checksum 的 component 对象。"""
    if kind not in COMPONENT_KINDS:
        raise _fail(
            CUSTOMIZING_COMPONENT_UNKNOWN,
            '未知 component kind: %r（合法: %s）'
            % (kind, '/'.join(COMPONENT_KINDS)))
    component_name = _non_empty_text(name)
    if not component_name:
        raise _fail(CUSTOMIZING_PACKAGE_INVALID, 'component.name 不能为空')
    version = _validate_contract_version(
        schema_version, 'component.schema_version')
    normalized_payload = validate_component_payload(kind, payload)
    component: Dict[str, Any] = {
        'kind': kind,
        'name': component_name,
        'schema_version': version,
        'payload': normalized_payload,
        'depends_on': list(_normalize_depends_on(kind, depends_on)),
    }
    component['checksum'] = _component_checksum(component)
    return component


def validate_component(component: Any) -> Dict[str, Any]:
    """校验单个 component（字段集合/版本/依赖/checksum）。"""
    if not isinstance(component, Mapping):
        raise _fail(CUSTOMIZING_PACKAGE_INVALID, 'component 必须为对象')
    unknown = sorted(
        str(field) for field in component
        if str(field) not in PACKAGE_COMPONENT_FIELDS)
    if unknown:
        raise _fail(
            CUSTOMIZING_PACKAGE_INVALID,
            'component 含未知字段: %s' % ','.join(unknown))
    missing = [
        field for field in PACKAGE_COMPONENT_FIELDS
        if field not in component
    ]
    if missing:
        raise _fail(
            CUSTOMIZING_PACKAGE_INVALID,
            'component 缺少字段: %s' % ','.join(missing))
    kind = _non_empty_text(component.get('kind'))
    if kind not in COMPONENT_KINDS:
        raise _fail(
            CUSTOMIZING_COMPONENT_UNKNOWN,
            '未知 component kind: %r（合法: %s）'
            % (component.get('kind'), '/'.join(COMPONENT_KINDS)))
    name = _non_empty_text(component.get('name'))
    if not name:
        raise _fail(CUSTOMIZING_PACKAGE_INVALID, 'component.name 不能为空')
    version = _validate_contract_version(
        component.get('schema_version'), 'component.schema_version')
    payload = validate_component_payload(kind, component.get('payload'))
    depends_on = _normalize_depends_on(kind, component.get('depends_on'))
    normalized: Dict[str, Any] = {
        'kind': kind,
        'name': name,
        'schema_version': version,
        'payload': payload,
        'checksum': str(component.get('checksum') or ''),
        'depends_on': list(depends_on),
    }
    expected = _component_checksum(normalized)
    if not _SHA256_RE.match(normalized['checksum']):
        raise _fail(
            CUSTOMIZING_PACKAGE_CHECKSUM_MISMATCH,
            '%s checksum 必须为 64 位小写 sha256' % kind)
    if normalized['checksum'] != expected:
        raise _fail(
            CUSTOMIZING_PACKAGE_CHECKSUM_MISMATCH,
            '%s checksum 不一致（期望 %s）' % (kind, expected))
    return normalized


def _validate_scope(scope: Any) -> Any:
    if scope in (None, '', (), [], {}):
        raise _fail(CUSTOMIZING_PACKAGE_INVALID, 'scope 不能为空')
    if isinstance(scope, bool):
        raise _fail(CUSTOMIZING_PACKAGE_INVALID, 'scope 不能为布尔值')
    if isinstance(scope, Mapping):
        return copy.deepcopy(dict(scope))
    if isinstance(scope, (list, tuple)):
        values = [_non_empty_text(item) for item in scope]
        if not values or any(not item for item in values):
            raise _fail(CUSTOMIZING_PACKAGE_INVALID, 'scope 列表不能含空项')
        return values
    return _non_empty_text(scope)


def _topological_component_order(
        components: Sequence[Mapping[str, Any]]) -> List[Mapping[str, Any]]:
    registry = _cached_registry()
    by_kind = {str(comp['kind']): comp for comp in components}
    kinds = set(by_kind)
    deps: Dict[str, set] = {}
    for kind, comp in by_kind.items():
        declared = set(registry[kind]['depends_on'] or ())
        declared.update(comp.get('depends_on') or ())
        missing = sorted(declared - kinds)
        if missing:
            raise _fail(
                CUSTOMIZING_COMPONENT_DEP_MISSING,
                'component %s 缺少前置依赖: %s'
                % (kind, ','.join(missing)))
        deps[kind] = declared
    rank = {kind: index for index, kind in enumerate(COMPONENT_APPLY_ORDER)}
    ordered: List[Mapping[str, Any]] = []
    remaining = set(kinds)
    done = set()
    while remaining:
        ready = sorted(
            (kind for kind in remaining if deps[kind] <= done),
            key=lambda kind: (rank.get(kind, 999), kind))
        if not ready:
            raise _fail(
                CUSTOMIZING_COMPONENT_DEP_CYCLE,
                'component 依赖存在环: %s' % ','.join(sorted(remaining)))
        pick = ready[0]
        ordered.append(by_kind[pick])
        remaining.remove(pick)
        done.add(pick)
    return ordered


def validate_manifest(manifest: Any) -> Dict[str, Any]:
    """校验并规范化配置包 manifest（严格字段/版本/scope/依赖/checksum）。"""
    if not isinstance(manifest, Mapping):
        raise _fail(CUSTOMIZING_PACKAGE_INVALID, 'manifest 必须为对象')
    raw_components = manifest.get('components')
    if not isinstance(raw_components, (list, tuple)):
        raise _fail(
            CUSTOMIZING_PACKAGE_INVALID,
            'components 必须为非空列表')
    try:
        validate_config_package_seed_isolation(
            [
                item.get('kind')
                for item in raw_components
                if isinstance(item, Mapping)
            ],
            manifest,
        )
    except SeedContractError as exc:
        raise _fail(
            CUSTOMIZING_PACKAGE_SEED_FORBIDDEN,
            '主数据种子不得进入 Customizing Package: %s' % exc.message
        ) from exc
    if not raw_components:
        raise _fail(
            CUSTOMIZING_PACKAGE_INVALID,
            'components 必须为非空列表')
    unknown = sorted(
        str(field) for field in manifest
        if str(field) not in PACKAGE_MANIFEST_FIELDS)
    if unknown:
        raise _fail(
            CUSTOMIZING_PACKAGE_INVALID,
            'manifest 含未知字段: %s' % ','.join(unknown))
    missing = [
        field for field in PACKAGE_MANIFEST_FIELDS
        if field not in manifest
    ]
    if missing:
        raise _fail(
            CUSTOMIZING_PACKAGE_INVALID,
            'manifest 缺少字段: %s' % ','.join(missing))
    format_version = _validate_contract_version(
        manifest.get('package_format_version'), 'package_format_version')
    package_code = _non_empty_text(manifest.get('package_code'))
    if not package_code or not PACKAGE_CODE_PATTERN.match(package_code):
        raise _fail(
            CUSTOMIZING_PACKAGE_INVALID,
            'package_code 非法: %r' % (manifest.get('package_code'),))
    publisher = _non_empty_text(manifest.get('publisher'))
    if not publisher or not _PUBLISHER_RE.match(publisher):
        raise _fail(
            CUSTOMIZING_PACKAGE_INVALID,
            'publisher 非法: %r' % (manifest.get('publisher'),))
    version = _non_empty_text(manifest.get('version'))
    try:
        parse_version(version)
    except ValueError as exc:
        raise _fail(CUSTOMIZING_PACKAGE_INVALID, str(exc)) from exc
    scope = _validate_scope(manifest.get('scope'))
    components: List[Dict[str, Any]] = []
    seen_kinds = set()
    seen_names = set()
    for raw in raw_components:
        component = validate_component(raw)
        if component['kind'] in seen_kinds:
            raise _fail(
                CUSTOMIZING_COMPONENT_DUPLICATED,
                'component kind 重复: %s' % component['kind'])
        if component['name'] in seen_names:
            raise _fail(
                CUSTOMIZING_COMPONENT_DUPLICATED,
                'component name 重复: %s' % component['name'])
        seen_kinds.add(component['kind'])
        seen_names.add(component['name'])
        components.append(component)
    ordered_components = _topological_component_order(components)
    return {
        'package_format_version': format_version,
        'package_code': package_code,
        'publisher': publisher,
        'version': version,
        'scope': scope,
        'components': ordered_components,
    }


def build_package_manifest(
        *,
        package_code: str,
        publisher: str,
        version: str,
        scope: Any,
        components: Sequence[Mapping[str, Any]],
        package_format_version: str = PACKAGE_FORMAT_VERSION) -> Dict[str, Any]:
    """构建并校验 manifest；未带 checksum 的 component 先按 owner 封签。"""
    sealed: List[Dict[str, Any]] = []
    for component in components:
        if not isinstance(component, Mapping):
            raise _fail(CUSTOMIZING_PACKAGE_INVALID, 'component 必须为对象')
        if _non_empty_text(component.get('checksum')):
            sealed.append(copy.deepcopy(dict(component)))
            continue
        sealed.append(seal_component(
            component.get('kind'),
            component.get('name'),
            component.get('payload'),
            schema_version=component.get(
                'schema_version', COMPONENT_SCHEMA_VERSION),
            depends_on=component.get('depends_on') or (),
        ))
    return validate_manifest({
        'package_format_version': package_format_version,
        'package_code': package_code,
        'publisher': publisher,
        'version': version,
        'scope': scope,
        'components': sealed,
    })


def manifest_json_schema() -> Dict[str, Any]:
    """由 owner registry 派生 manifest JSON Schema（稳定键序/内容）。"""
    registry = _cached_registry()
    defs: Dict[str, Any] = {}
    refs: List[Dict[str, str]] = []
    for kind in COMPONENT_KINDS:
        spec = registry[kind]
        payload_properties: Dict[str, Any] = {}
        for schema_name, entity in spec['entities'].items():
            row_properties = {
                field: {'type': entity['field_types'][field]}
                for field in entity['export_fields']
            }
            payload_properties[schema_name] = {
                'type': 'array',
                'items': {
                    'type': 'object',
                    'additionalProperties': False,
                    'properties': row_properties,
                    'required': list(entity['required_fields']),
                },
            }
        defs['component_' + kind] = {
            'type': 'object',
            'additionalProperties': False,
            'required': list(PACKAGE_COMPONENT_FIELDS),
            'properties': {
                'kind': {'const': kind},
                'name': {'type': 'string', 'minLength': 1},
                'schema_version': {
                    'type': 'string',
                    'pattern': r'^\d+\.\d+(?:\.\d+)?$',
                },
                'payload': {
                    'type': 'object',
                    'additionalProperties': False,
                    'properties': payload_properties,
                    'minProperties': 1,
                },
                'checksum': {
                    'type': 'string',
                    'pattern': r'^[0-9a-f]{64}$',
                },
                'depends_on': {
                    'type': 'array',
                    'items': {'type': 'string', 'enum': list(COMPONENT_KINDS)},
                    'uniqueItems': True,
                },
            },
        }
        refs.append({'$ref': '#/$defs/component_' + kind})
    return {
        '$schema': 'https://json-schema.org/draft/2020-12/schema',
        'title': 'Customizing Package Manifest',
        'type': 'object',
        'additionalProperties': False,
        'required': list(PACKAGE_MANIFEST_FIELDS),
        'properties': {
            'package_format_version': {
                'type': 'string', 'enum': [PACKAGE_FORMAT_VERSION],
            },
            'package_code': {
                'type': 'string', 'pattern': PACKAGE_CODE_PATTERN.pattern,
            },
            'publisher': {
                'type': 'string', 'pattern': _PUBLISHER_RE.pattern,
            },
            'version': {
                'type': 'string',
                'pattern': r'^\d+\.\d+\.\d+$',
            },
            'scope': {
                'oneOf': [
                    {'type': 'string', 'minLength': 1},
                    {'type': 'array', 'minItems': 1},
                    {'type': 'object', 'minProperties': 1},
                ],
            },
            'components': {
                'type': 'array',
                'minItems': 1,
                'items': {'oneOf': refs},
            },
        },
        '$defs': defs,
    }


def manifest_sha256(manifest: Mapping[str, Any]) -> str:
    """规范化 manifest.json 内容的 sha256。"""
    normalized = validate_manifest(manifest)
    return hashlib.sha256(canonical_json_bytes(normalized)).hexdigest()


def build_package_zip(manifest: Mapping[str, Any]) -> bytes:
    """生成确定性 zip（canonical manifest.json + MANIFEST.sha256）。"""
    normalized = validate_manifest(manifest)
    manifest_bytes = canonical_json_bytes(normalized)
    manifest_digest = hashlib.sha256(manifest_bytes).hexdigest()
    manifest_text = '%s  %s\n' % (manifest_digest, MANIFEST_NAME)
    entries = {
        MANIFEST_NAME: manifest_bytes,
        MANIFEST_SHA_NAME: manifest_text.encode('utf-8'),
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name in sorted(entries):
            info = zipfile.ZipInfo(filename=name, date_time=(1980, 1, 1, 0, 0, 0))
            info.external_attr = 0o644 << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, entries[name])
    return buffer.getvalue()


def package_sha256(manifest: Mapping[str, Any]) -> str:
    """配置包 zip 产物 sha256（确定性）。"""
    return hashlib.sha256(build_package_zip(manifest)).hexdigest()


def verify_package_zip(data: bytes) -> Dict[str, Any]:
    """校验 zip 结构、MANIFEST.sha256 与 manifest 契约，返回规范化 manifest。"""
    try:
        archive = zipfile.ZipFile(io.BytesIO(data), 'r')
    except Exception as exc:  # noqa: BLE001
        raise _fail(CUSTOMIZING_PACKAGE_ZIP_INVALID, '非法 zip: %s' % exc) from exc
    with archive:
        names = sorted(archive.namelist())
        expected_names = sorted([MANIFEST_NAME, MANIFEST_SHA_NAME])
        if names != expected_names:
            raise _fail(
                CUSTOMIZING_PACKAGE_ZIP_INVALID,
                'zip 条目必须为 %s: %r' % (expected_names, names))
        manifest_bytes = archive.read(MANIFEST_NAME)
        manifest_text = archive.read(MANIFEST_SHA_NAME).decode('utf-8')
    lines = [line for line in manifest_text.splitlines() if line.strip()]
    if len(lines) != 1:
        raise _fail(
            CUSTOMIZING_PACKAGE_ZIP_INVALID,
            'MANIFEST.sha256 必须恰含 manifest.json 一条记录')
    match = _MANIFEST_LINE_RE.match(lines[0].rstrip('\r'))
    if not match:
        raise _fail(
            CUSTOMIZING_PACKAGE_ZIP_INVALID,
            'MANIFEST.sha256 行格式非法: %r' % lines[0])
    digest, rel = match.group(1), match.group(2)
    if rel != MANIFEST_NAME:
        raise _fail(
            CUSTOMIZING_PACKAGE_ZIP_INVALID,
            'MANIFEST.sha256 路径必须为 %s: %r' % (MANIFEST_NAME, rel))
    actual_digest = hashlib.sha256(manifest_bytes).hexdigest()
    if digest != actual_digest:
        raise _fail(
            CUSTOMIZING_PACKAGE_ZIP_INVALID, 'MANIFEST.sha256 摘要不一致')
    import json as _json
    try:
        manifest = _json.loads(manifest_bytes.decode('utf-8'))
    except Exception as exc:  # noqa: BLE001
        raise _fail(
            CUSTOMIZING_PACKAGE_ZIP_INVALID,
            'manifest.json 非法 JSON: %s' % exc) from exc
    if canonical_json_bytes(manifest) != manifest_bytes:
        raise _fail(
            CUSTOMIZING_PACKAGE_ZIP_INVALID,
            'manifest.json 必须为 canonical JSON（sort_keys/紧凑分隔符）')
    return validate_manifest(manifest)


def manifest_in_scope(scope: Any, tenant_id: Any) -> bool:
    """scope 过滤：支持 '*'、租户列表、({tenants|tenant_id}) 对象。"""
    if tenant_id in (None, ''):
        return False
    target = str(tenant_id)
    if isinstance(scope, str):
        return scope in ('*', 'all') or scope == target
    if isinstance(scope, (list, tuple)):
        return any(
            str(item) in ('*', 'all') or str(item) == target
            for item in scope)
    if isinstance(scope, Mapping):
        if 'tenants' in scope:
            return manifest_in_scope(scope.get('tenants'), tenant_id)
        if 'tenant_id' in scope:
            return str(scope.get('tenant_id')) == target
        return False
    return False


def _rows_for(structure: Any, kind: str, schema_name: str) -> List[Mapping[str, Any]]:
    if not isinstance(structure, Mapping):
        return []
    component_rows = structure.get(kind)
    if not isinstance(component_rows, Mapping):
        return []
    rows = component_rows.get(schema_name)
    if not isinstance(rows, (list, tuple)):
        return []
    return [row for row in rows if isinstance(row, Mapping)]


def _normalize_request_keys(raw: Iterable[Any]) -> set:
    keys = set()
    for item in raw or ():
        if not isinstance(item, (list, tuple)) or len(item) != 3:
            raise _fail(
                CUSTOMIZING_PACKAGE_INVALID,
                'revert 请求项必须为 (component, entity, key) 三元组')
        kind, entity, key = item
        key_tuple = tuple(
            str(part) for part in (
                key if isinstance(key, (list, tuple)) else (key,)))
        keys.add((str(kind), str(entity), key_tuple))
    return keys


def plan_package_import(
        manifest: Mapping[str, Any],
        existing_rows: Optional[Mapping[str, Any]] = None,
        base_rows: Optional[Mapping[str, Any]] = None,
        *,
        tenant_id: Any,
        revert_requests: Iterable[Any] = (),
        approved_reverts: Iterable[Any] = (),
        previous_version: Optional[str] = None) -> Dict[str, Any]:
    """零写入导入计划/preview（scope 过滤 + 依赖顺序 + 逐行预测处置）。"""
    normalized = validate_manifest(manifest)
    if not manifest_in_scope(normalized['scope'], tenant_id):
        raise _fail(
            CUSTOMIZING_PACKAGE_SCOPE_DENIED,
            '租户 %r 未命中包 scope: %r'
            % (tenant_id, normalized['scope']))
    requests = _normalize_request_keys(revert_requests)
    approvals = _normalize_request_keys(approved_reverts)
    registry = _cached_registry()
    items: List[Dict[str, Any]] = []
    for component in normalized['components']:
        kind = component['kind']
        spec = registry[kind]
        for schema_name, entity in spec['entities'].items():
            incoming_rows = component['payload'].get(schema_name) or []
            if not incoming_rows and not _rows_for(existing_rows, kind, schema_name):
                continue
            key_fields = tuple(entity['key_fields'])
            plan_fields = tuple(entity.get('plan_key_fields') or key_fields)
            exported = tuple(entity['export_fields'])
            # 稳定引用字段存在时，旧包回退数值列仅作定位兼容，不参与内容比较
            # （跨实例导入时数值 id 必然不同，避免误判为 manual_merge）。
            legacy_alias_targets = {
                alias for alias in dict(
                    entity.get('plan_key_aliases') or {}).values()}
            compare_fields = tuple(
                field for field in exported
                if field not in legacy_alias_targets)
            existing_list = _rows_for(existing_rows, kind, schema_name)
            base_list = _rows_for(base_rows, kind, schema_name)
            existing_map: Dict[Tuple[str, ...], Mapping[str, Any]] = {}
            existing_legacy_map: Dict[Tuple[str, ...], Mapping[str, Any]] = {}
            for row in existing_list:
                pk, _ = plan_row_key(entity, row)
                existing_map[pk] = row
                legacy_key = legacy_row_key(entity, row)
                if legacy_key is not None:
                    existing_legacy_map[legacy_key] = row
            base_map: Dict[Tuple[str, ...], Mapping[str, Any]] = {}
            base_legacy_map: Dict[Tuple[str, ...], Mapping[str, Any]] = {}
            for row in base_list:
                pk, _ = plan_row_key(entity, row)
                base_map[pk] = row
                legacy_key = legacy_row_key(entity, row)
                if legacy_key is not None:
                    base_legacy_map[legacy_key] = row

            def _fill_stable_keys(row, source):
                if not isinstance(row, Mapping) or not isinstance(source, Mapping):
                    return row
                filled = dict(row)
                changed = False
                for plan_field in plan_fields:
                    if (_value_text(filled.get(plan_field)) == ''
                            and _value_text(source.get(plan_field)) != ''):
                        filled[plan_field] = source.get(plan_field)
                        changed = True
                return filled if changed else row

            incoming_keys = set()
            matched_existing_keys = set()
            for incoming in incoming_rows:
                key, used_legacy = plan_row_key(entity, incoming)
                incoming_keys.add(key)
                request_key = (kind, schema_name, key)
                if request_key in requests and request_key not in approvals:
                    raise _fail(
                        CUSTOMIZING_PACKAGE_APPROVAL_REQUIRED,
                        'revert 需显式审批: %s/%s/%s'
                        % (kind, schema_name, key))
                approved_revert = (
                    request_key in requests and request_key in approvals)
                existing = existing_map.get(key)
                if existing is None and used_legacy:
                    existing = existing_legacy_map.get(key)
                base = base_map.get(key)
                if base is None and used_legacy:
                    base = base_legacy_map.get(key)
                if base is None and existing is not None:
                    existing_legacy_key = legacy_row_key(entity, existing)
                    if existing_legacy_key is not None:
                        base = base_legacy_map.get(existing_legacy_key)
                if existing is not None:
                    ex_key, _ = plan_row_key(entity, existing)
                    matched_existing_keys.add(ex_key)
                compare_incoming = incoming
                compare_base = base
                if used_legacy:
                    source = existing if existing is not None else base
                    compare_incoming = _fill_stable_keys(incoming, source)
                    compare_base = _fill_stable_keys(base, existing)
                disposition = classify_row_disposition(
                    compare_incoming, existing, compare_base,
                    compare_fields=compare_fields,
                    approved_revert=approved_revert)
                item = {
                    'component': kind,
                    'entity': schema_name,
                    'key': key,
                    'schema_version': component['schema_version'],
                }
                if used_legacy:
                    item['note'] = 'legacy_reference'
                item.update(disposition)
                items.append(item)
            for key, existing in existing_map.items():
                if key in incoming_keys or key in matched_existing_keys:
                    continue
                disposition = classify_row_disposition(
                    None, existing, base_map.get(key),
                    compare_fields=compare_fields)
                item = {
                    'component': kind,
                    'entity': schema_name,
                    'key': key,
                    'schema_version': component['schema_version'],
                }
                item.update(disposition)
                items.append(item)
    preview = build_preview_report(
        items,
        package_code=normalized['package_code'],
        version=normalized['version'],
        previous_version=previous_version,
    )
    plan: Dict[str, Any] = {
        'dry_run': True,
        'applied': False,
        'write_count': 0,
        'tenant_id': tenant_id,
        'scope_ok': True,
        'package_code': normalized['package_code'],
        'version': normalized['version'],
        'previous_version': str(previous_version or ''),
        'package_sha256': package_sha256(normalized),
        'manifest_sha256': manifest_sha256(normalized),
        'preview': preview,
    }
    plan['plan_hash'] = canonical_json_sha256(plan)
    return plan


def plan_seed_component_import(
        manifest: Mapping[str, Any],
        *,
        component_kind: str,
        tenant_id: Any,
        existing_rows_by_schema: Optional[Mapping[str, Any]] = None,
        conflict_strategy: str = 'preserve') -> Dict[str, Any]:
    """种子 component 适配器：按 CD-4 种子策略委托 L4 seed 契约做零写入 dry-run。

    - 仅接受 ``apply_policy='seed'`` 的 component（type_dictionary / numbering /
      control_parameter / line_type_assignment，均来自 registry apply_policy）；
    - 使用 registry 派生的业务键/导出字段构造 seed manifest，再调用
      ``master_data_seed_contract.plan_seed_import``（默认 preserve/skip，不删除）；
    - 纯函数，不写库、不建账本；运行时账本/审批待门禁。
    """
    normalized = validate_manifest(manifest)
    if not manifest_in_scope(normalized['scope'], tenant_id):
        raise _fail(
            CUSTOMIZING_PACKAGE_SCOPE_DENIED,
            '租户 %r 未命中包 scope: %r'
            % (tenant_id, normalized['scope']))
    components = {comp['kind']: comp for comp in normalized['components']}
    if component_kind not in components:
        raise _fail(
            CUSTOMIZING_COMPONENT_UNKNOWN,
            '包内无 component: %r' % component_kind)
    spec = component_spec(component_kind)
    if spec['apply_policy'] != 'seed':
        raise _fail(
            CUSTOMIZING_COMPONENT_NOT_SEED_POLICY,
            '%s apply_policy=%s，非 seed 策略'
            % (component_kind, spec['apply_policy']))
    component = components[component_kind]
    plans: Dict[str, Dict[str, Any]] = {}
    totals = {
        'total': 0, 'planned': 0, 'errors': 0,
        'insert': 0, 'update': 0, 'skip': 0, 'preserve': 0,
        'manual_merge': 0,
    }
    for schema_name, entity in spec['entities'].items():
        rows = component['payload'].get(schema_name) or []
        if not rows:
            continue
        existing = []
        if isinstance(existing_rows_by_schema, Mapping):
            raw_existing = existing_rows_by_schema.get(schema_name) or []
            if isinstance(raw_existing, (list, tuple)):
                existing = list(raw_existing)
        seed_manifest = {
            'seed_code': 'customizing.%s.%s' % (component_kind, schema_name),
            'version': normalized['version'],
            'business_object': schema_name,
            'scope': copy.deepcopy(normalized['scope']),
            'conflict_strategy': conflict_strategy,
            'business_key_fields': list(entity['key_fields']),
            'columns': list(entity['export_fields']),
        }
        try:
            validated_seed = validate_seed_manifest(seed_manifest)
        except SeedContractError as exc:
            raise _fail(
                CUSTOMIZING_PACKAGE_INVALID,
                '种子 component adapter manifest 非法: %s' % exc.message
            ) from exc
        seed_plan = plan_seed_import(
            validated_seed, rows, existing, dry_run=True)
        plans[schema_name] = seed_plan
        summary = seed_plan['summary']
        totals['total'] += int(summary.get('total', 0))
        totals['planned'] += int(summary.get('planned', 0))
        totals['errors'] += int(summary.get('error_count', 0))
        for action in ('insert', 'update', 'skip', 'preserve', 'manual_merge'):
            totals[action] += int(summary.get(action, 0))
    plan: Dict[str, Any] = {
        'dry_run': True,
        'applied': False,
        'write_count': 0,
        'package_code': normalized['package_code'],
        'version': normalized['version'],
        'tenant_id': tenant_id,
        'component_kind': component_kind,
        'apply_policy': spec['apply_policy'],
        'conflict_strategy': conflict_strategy,
        'seed_plans': plans,
        'summary': totals,
    }
    plan['plan_hash'] = canonical_json_sha256(plan)
    return plan


def simulate_package_apply_in_memory(
        manifest: Mapping[str, Any],
        rows_by_component: Optional[Mapping[str, Any]] = None,
        *,
        tenant_id: Any,
        base_rows: Optional[Mapping[str, Any]] = None,
        revert_requests: Iterable[Any] = (),
        approved_reverts: Iterable[Any] = (),
        previous_version: Optional[str] = None) -> Dict[str, Any]:
    """纯内存模拟 apply（不写库）：仅 insert/update/revert，保留 skip/preserve/manual_merge。"""
    normalized = validate_manifest(manifest)
    plan = plan_package_import(
        normalized, rows_by_component, base_rows,
        tenant_id=tenant_id,
        revert_requests=revert_requests,
        approved_reverts=approved_reverts,
        previous_version=previous_version,
    )
    snapshot = copy.deepcopy(dict(rows_by_component or {}))
    result_rows = copy.deepcopy(snapshot)
    registry = _cached_registry()
    incoming_by_key: Dict[Tuple[str, str, Tuple[str, ...]], Mapping[str, Any]] = {}
    for component in normalized['components']:
        kind = component['kind']
        for schema_name, entity in registry[kind]['entities'].items():
            key_fields = tuple(entity['key_fields'])
            for row in component['payload'].get(schema_name) or []:
                incoming_by_key[
                    (kind, schema_name, row_key(row, key_fields))
                ] = row
    applied_keys: List[List[Any]] = []
    for item in plan['preview']['items']:
        disposition = item['predicted_disposition']
        if disposition not in ('insert', 'update', 'revert'):
            continue
        kind = item['component']
        schema_name = item['entity']
        key = tuple(item['key'])
        incoming = incoming_by_key.get((kind, schema_name, key))
        if incoming is None:
            continue
        component_rows = result_rows.setdefault(kind, {})
        if not isinstance(component_rows, dict):
            component_rows = {}
            result_rows[kind] = component_rows
        rows = component_rows.setdefault(schema_name, [])
        key_fields = tuple(
            registry[kind]['entities'][schema_name]['key_fields'])
        rows = [row for row in rows
                if row_key(row, key_fields) != key]
        rows.append(copy.deepcopy(dict(incoming)))
        component_rows[schema_name] = rows
        applied_keys.append([kind, schema_name, list(key)])
    return {
        'rows': result_rows,
        'snapshot': snapshot,
        'applied': True,
        'write_count': len(applied_keys),
        'applied_items': applied_keys,
        'plan_hash': plan['plan_hash'],
        'dry_run': False,
    }


__all__ = [
    'PACKAGE_FORMAT_VERSION',
    'SUPPORTED_FORMAT_MAJOR',
    'COMPONENT_SCHEMA_VERSION',
    'MANIFEST_NAME',
    'MANIFEST_SHA_NAME',
    'PACKAGE_MANIFEST_FIELDS',
    'PACKAGE_COMPONENT_FIELDS',
    'APPLY_POLICIES',
    'EXPORT_SYSTEM_EXCLUDED_FIELDS',
    'COMPONENT_APPLY_ORDER',
    'COMPONENT_KINDS',
    'CUSTOMIZING_ERROR_CODES',
    'CUSTOMIZING_PACKAGE_INVALID',
    'CUSTOMIZING_COMPONENT_UNKNOWN',
    'CUSTOMIZING_COMPONENT_DUPLICATED',
    'CUSTOMIZING_COMPONENT_PAYLOAD_INVALID',
    'CUSTOMIZING_COMPONENT_DEP_MISSING',
    'CUSTOMIZING_COMPONENT_DEP_CYCLE',
    'CUSTOMIZING_PACKAGE_CHECKSUM_MISMATCH',
    'CUSTOMIZING_PACKAGE_SCOPE_DENIED',
    'CUSTOMIZING_SCHEMA_MAJOR_UNSUPPORTED',
    'CUSTOMIZING_PACKAGE_SEED_FORBIDDEN',
    'CUSTOMIZING_PACKAGE_ZIP_INVALID',
    'CUSTOMIZING_PACKAGE_APPROVAL_REQUIRED',
    'CUSTOMIZING_COMPONENT_NOT_SEED_POLICY',
    'CustomizingPackageError',
    'derive_export_fields',
    'derive_required_fields',
    'derive_key_fields',
    'build_component_registry',
    'component_registry',
    'component_spec',
    'validate_component_payload',
    'seal_component',
    'validate_component',
    'validate_manifest',
    'build_package_manifest',
    'manifest_json_schema',
    'manifest_sha256',
    'build_package_zip',
    'package_sha256',
    'verify_package_zip',
    'manifest_in_scope',
    'plan_package_import',
    'plan_seed_component_import',
    'simulate_package_apply_in_memory',
]
