# -*- coding: utf-8 -*-
"""迁移对象定义：元模型派生 + 显式 rename（spec FR-013/014/015 / M2-07~09）。

单一事实源：目标结构 / 必填 / 唯一 / 枚举 / 外键 / 依赖全部来自
`meta.core.models.registry`；`migration_profiles` 只允许显式声明
`bindings[].rename_from`，其余要素写 `"derived"` 时执行期现算并比对。
"""

import json
import logging
from typing import Any, Dict, Iterable, List, Optional, Tuple

from . import errors
from .errors import MigrationError
from .protocol import MigrationStep

logger = logging.getLogger(__name__)

_NUMERIC_TYPES = frozenset({
    'integer', 'int', 'number', 'float', 'decimal', 'amount', 'quantity',
    'currency', 'percent',
})
_DATE_TYPES = frozenset({'date', 'datetime', 'timestamp', 'time'})
_BOOL_TYPES = frozenset({'boolean', 'bool'})


# ── 元模型读取 ────────────────────────────────────────────────────────────
def _field_type(field) -> str:
    declared = str(getattr(field, 'declared_type', '') or '').strip()
    if declared:
        return declared
    field_type = getattr(field, 'field_type', None)
    return str(getattr(field_type, 'value', field_type) or '').strip()


def _enum_ref(field) -> str:
    semantics = getattr(field, 'semantics', None)
    for candidate in (
            getattr(semantics, 'enum_type_ref', ''),
            getattr(field, 'enum_type', ''),
            getattr(getattr(field, 'ui', None), 'enum_type', '')):
        if candidate:
            return str(candidate)
    return ''


def _fk_target(field) -> str:
    semantics = getattr(field, 'semantics', None)
    target = getattr(semantics, 'resolve_to_object', '') or ''
    if target:
        return str(target)
    value_help = getattr(field, 'value_help', None)
    source = getattr(value_help, 'source', None) if value_help else None
    target = getattr(source, 'target_bo', '') or ''
    if target:
        return str(target)
    return str(getattr(getattr(field, 'ui', None), 'relation', '') or '')


def _business_keys(meta_obj) -> List[str]:
    getter = getattr(meta_obj, 'get_business_key_fields', None)
    if callable(getter):
        try:
            return [f.id for f in getter() or []]
        except Exception:  # noqa: BLE001 - 元模型异构时降级为语义扫描
            pass
    keys = []
    for field in getattr(meta_obj, 'fields', []) or []:
        if getattr(getattr(field, 'semantics', None), 'business_key', False):
            keys.append(field.id)
    return keys


def _unique_indexes(meta_obj) -> List[List[str]]:
    result = []
    for index in getattr(meta_obj, 'indexes', []) or []:
        if not getattr(index, 'unique', False):
            continue
        fields = list(getattr(index, 'fields', []) or [])
        if fields:
            result.append(fields)
    return result


def _dependencies(meta_obj) -> List[str]:
    """对象级前置依赖：父对象 + FK 目标 + 关系目标（仅已注册对象）。"""
    from meta.core.models import registry

    meta_id = str(getattr(meta_obj, 'id', '') or '')
    targets = []
    parent = str(getattr(meta_obj, 'parent_object', '') or '')
    if parent:
        targets.append(parent)
    for field in getattr(meta_obj, 'fields', []) or []:
        target = _fk_target(field)
        if target:
            targets.append(target)
    for relation in getattr(meta_obj, 'relations', []) or []:
        target = str(getattr(relation, 'target_object', '') or '')
        if target:
            targets.append(target)

    result = []
    for target in targets:
        if not target or target == meta_id or target in result:
            continue
        if registry.get(target) is None:
            continue
        result.append(target)
    return result


def derive_profile(object_types: Iterable[str]) -> Dict[str, dict]:
    """按元模型派生对象 profile（不读 `migration_profiles`）。"""
    from meta.core.models import registry

    derived: Dict[str, dict] = {}
    for object_type in object_types or []:
        object_type = str(object_type or '').strip()
        if not object_type or object_type in derived:
            continue
        meta_obj = registry.get(object_type)
        if meta_obj is None:
            continue

        business_key = _business_keys(meta_obj)
        unique_indexes = _unique_indexes(meta_obj)
        single_unique = {
            fields[0] for fields in unique_indexes if len(fields) == 1
        }

        fields = []
        for field in meta_obj.get_persistent_fields():
            semantics = getattr(field, 'semantics', None)
            fields.append({
                'id': field.id,
                'name': field.name,
                'type': _field_type(field),
                'required': bool(
                    getattr(field, 'required', False)
                    or getattr(semantics, 'mandatory', False)),
                'unique': bool(
                    getattr(field, 'unique', False)
                    or field.id in business_key
                    or field.id in single_unique),
                'enum_ref': _enum_ref(field),
                'fk_target': _fk_target(field),
            })

        derived[object_type] = {
            'object_type': object_type,
            'table': str(getattr(meta_obj, 'table_name', '') or ''),
            'business_key': business_key,
            'unique_indexes': unique_indexes,
            'fields': fields,
            'dependencies': _dependencies(meta_obj),
        }
    return derived


# ── 存储 profile ──────────────────────────────────────────────────────────
def _rows_as_dicts(cursor) -> List[dict]:
    rows = cursor.fetchall() if cursor is not None else []
    description = getattr(cursor, 'description', None) or []
    columns = [item[0] for item in description]
    if columns:
        return [dict(zip(columns, row)) for row in rows]
    return [dict(row) for row in rows if isinstance(row, dict)]


def _load_profile_row(data_source, object_type: str,
                      profile_name: Optional[str],
                      version: Optional[int]) -> Optional[dict]:
    where = ['object_type = ?']
    params: List[Any] = [object_type]
    if profile_name:
        where.append('profile_name = ?')
        params.append(profile_name)
    if version is not None:
        where.append('version = ?')
        params.append(int(version))
    sql = ('SELECT * FROM migration_profiles WHERE %s '
           'ORDER BY version DESC LIMIT 1' % ' AND '.join(where))
    try:
        cursor = data_source.execute(sql, tuple(params))
    except Exception as exc:  # noqa: BLE001 - 旧库缺表 → 走派生
        logger.info('[migration] 读取 migration_profiles 失败，回退派生: %s', exc)
        return None
    rows = _rows_as_dicts(cursor)
    return rows[0] if rows else None


def _parse_json(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, (dict, list)):
        return value
    text = str(value).strip()
    if not text or text.lower() == 'derived':
        return None
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return None


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(',', ':'), default=str)


def _drifted(expected: dict, stored: Any) -> bool:
    """比对存储派生结果与现算结果；仅比对存储中出现的键。"""
    if stored is None:
        return False
    if isinstance(stored, list):
        return _canonical(stored) != _canonical(expected.get('fields') or [])
    if not isinstance(stored, dict):
        return False
    for key, value in stored.items():
        if key not in expected:
            continue
        if _canonical(value) != _canonical(expected[key]):
            return True
    return False


def load_profile(data_source, object_type: str,
                 profile_name: Optional[str] = None,
                 version: Optional[int] = None) -> dict:
    """读取对象 profile：无记录/无表返回派生；存储派生结果不一致 → TARGET_DRIFT。"""
    object_type = str(object_type or '').strip()
    derived = derive_profile([object_type]).get(object_type)
    if derived is None:
        raise MigrationError(
            errors.DEPENDENCY_MISSING,
            '对象未在元模型注册: %s' % (object_type or '<empty>'))

    row = _load_profile_row(data_source, object_type, profile_name, version)
    if not row:
        return {
            'source': 'derived',
            'profile_name': profile_name or 'default',
            'version': 1,
            'bindings': [],
            'import_mode_default': 'upsert',
            **derived,
        }

    # 实际 DDL 用 target_structure/validation_rules/dependencies；
    # 兼容历史变体中的 derived 列。写 `"derived"` 表示执行期现算。
    stored_target = _parse_json(row.get('target_structure')
                                or row.get('derived'))
    if stored_target is not None:
        if isinstance(stored_target, list):
            drifted = _canonical(stored_target) != _canonical(
                derived.get('fields') or [])
        else:
            drifted = _drifted(derived, stored_target)
        if drifted:
            raise MigrationError(
                errors.TARGET_DRIFT,
                '元模型漂移：object_type=%s 存储 target_structure 与现算不一致'
                % object_type)

    stored_dependencies = _parse_json(row.get('dependencies'))
    if stored_dependencies is not None and _canonical(stored_dependencies) != \
            _canonical(derived.get('dependencies') or []):
        raise MigrationError(
            errors.TARGET_DRIFT,
            '元模型漂移：object_type=%s 存储 dependencies 与现算不一致'
            % object_type)

    return {
        'source': 'stored',
        'profile_name': row.get('profile_name') or profile_name or 'default',
        'version': int(row.get('version') or 1),
        'bindings': _parse_json(row.get('bindings')) or [],
        'import_mode_default': row.get('import_mode_default') or 'upsert',
        **derived,
    }


# ── 依赖步骤 ──────────────────────────────────────────────────────────────
def _topo_order(object_types: List[str],
                derived: Dict[str, dict]) -> List[str]:
    remaining = list(object_types)
    ordered: List[str] = []
    while remaining:
        progressed = False
        for object_type in list(remaining):
            deps = [dep for dep in derived[object_type]['dependencies']
                    if dep in remaining and dep != object_type]
            if not deps:
                ordered.append(object_type)
                remaining.remove(object_type)
                progressed = True
        if not progressed:
            ordered.extend(remaining)
            break
    return ordered


def _service(data_source):
    from meta.services.import_export_service import ImportExportService

    return ImportExportService(data_source)


def build_steps(data_source, object_types: Iterable[str]
                ) -> List[MigrationStep]:
    """按元模型依赖顺序生成对象级步骤（复用级联排序能力）。"""
    from meta.core.models import registry

    requested: List[str] = []
    for item in object_types or []:
        object_type = str(item or '').strip()
        if object_type and object_type not in requested:
            requested.append(object_type)
    for object_type in requested:
        if registry.get(object_type) is None:
            raise MigrationError(
                errors.DEPENDENCY_MISSING,
                '目标对象未在元模型注册: %s' % object_type)
    if not requested:
        return []

    derived = derive_profile(requested)
    service = None
    try:
        service = _service(data_source)
    except Exception as exc:  # noqa: BLE001 - 构造失败降级为元模型拓扑排序
        logger.warning('[migration] ImportExportService 构造失败，改用拓扑排序: %s', exc)

    ordered: List[str] = []
    if service is not None:
        try:
            ordered = [item for item in service._sort_by_hierarchy(list(requested))
                       if item in requested]
        except Exception as exc:  # noqa: BLE001
            logger.warning('[migration] 层级排序失败，改用拓扑排序: %s', exc)
    if set(ordered) != set(requested):
        ordered = _topo_order(requested, derived)

    # 级联范围用于区分"本次范围外"的依赖（不生成步骤，只用于说明）。
    in_scope = set(requested)
    if service is not None:
        try:
            for object_type in requested:
                in_scope.update(service._get_cascade_object_types(object_type))
        except Exception:  # noqa: BLE001 - 级联信息非必需
            pass

    steps: List[MigrationStep] = []
    for object_type in ordered:
        deps = [dep for dep in derived[object_type]['dependencies']
                if dep in requested]
        out_of_scope = [dep for dep in derived[object_type]['dependencies']
                        if dep not in requested and dep in in_scope]
        if deps:
            reason = '元模型依赖: %s' % ', '.join(deps)
        else:
            reason = '无元模型前置依赖'
        if out_of_scope:
            reason += '（范围外依赖已就绪: %s）' % ', '.join(out_of_scope)
        steps.append(MigrationStep(object=object_type, action='import',
                                   depends_on=deps, reason=reason))
    return steps


# ── 显式重命名映射 ────────────────────────────────────────────────────────
def apply_rename(bindings: Iterable[dict],
                 headers: Iterable[str]) -> Tuple[Dict[str, str], List[str]]:
    """按 `bindings[].rename_from` 生成 `{header: field_id}` 映射。

    返回 `(mapping, unmatched_targets)`；未声明 `rename_from` 且源表头
    不存在的目标字段归入 `unmatched`，由调用方转 `UNMAPPED_TARGET` 并排除。
    """
    header_set = [str(item).strip() for item in (headers or [])
                  if item is not None]
    mapping: Dict[str, str] = {}
    unmatched: List[str] = []

    for binding in bindings or []:
        if not isinstance(binding, dict):
            continue
        target = str(binding.get('field') or binding.get('target') or '').strip()
        if not target:
            continue
        rename_from = str(
            binding.get('rename_from') or binding.get('source') or '').strip()

        if target in header_set:
            mapping[target] = target
        elif rename_from and rename_from in header_set:
            mapping[rename_from] = target
        elif rename_from and rename_from not in header_set:
            unmatched.append(target)
        # 未声明 rename_from 且 headers 未命中 field：不报（该列本就缺失）
    return mapping, unmatched
