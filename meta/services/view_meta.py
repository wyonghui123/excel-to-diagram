# -*- coding: utf-8 -*-
"""[HCM P1 T14] 自助门户视图描述：列 / 详情分区。

单一事实:
  · 列与分区只派生自对象 YAML `ui_view_config.list.columns` / `ui_view_config.detail`
    （facets 与 type=fields 的 tabs），不维护 Python 列常量；
  · 字段中文名取 MetaObject.fields[].name，枚举标签/颜色按「列级声明 → 字段 ui.options
    → 字段 enum_values」回落（与 meta_api 的 ui-meta 输出同一套回落规则）。

用途:
  自助服务端点（/self/requests、/self/requests/<id>、/self/profile、
  /self/benefits/enrollments）把描述下发给前端，页面只按描述渲染，不再写死列。

只读：不写表、不判权限（自助端点的数据范围由服务层保证）。
"""

from typing import Any, Dict, List, Optional


def _meta_object(bo_code: str):
    from meta.core.models import registry
    obj = (registry.get_all() or {}).get(bo_code)
    if obj is None:
        obj = registry.get(bo_code)
    return obj


def _field_map(obj: Any) -> Dict[str, Any]:
    return {str(getattr(item, 'id', '') or ''): item
            for item in (getattr(obj, 'fields', None) or [])}


def _field_type(field: Any, column: Any = None) -> str:
    """展示类型：列级声明优先，其次字段 declared_type / field_type。"""
    declared = str(getattr(column, 'field_type', '') or '') if column else ''
    if declared:
        return declared
    if field is None:
        return ''
    declared = str(getattr(field, 'declared_type', '') or '')
    if declared:
        return declared
    return str(getattr(getattr(field, 'field_type', None), 'value', '') or '')


def _enum_values(field: Any, column: Any) -> List[Dict[str, Any]]:
    """枚举选项：列级 enum_values → 字段 ui.options → 字段 enum_values。"""
    options = list(getattr(column, 'enum_values', None) or [])
    if not options and field is not None:
        ui = getattr(field, 'ui', None)
        options = list(getattr(ui, 'options', None) or []) if ui is not None else []
    if not options and field is not None:
        options = list(getattr(field, 'enum_values', None) or [])
    return [opt for opt in options if isinstance(opt, dict)]


def _label(field: Any, column: Any) -> str:
    return (str(getattr(column, 'title', '') or '')
            or str(getattr(field, 'name', '') or '')
            or str(getattr(column, 'key', '') or ''))


def _present(field: str, display_field: str,
             payload: Optional[Dict[str, Any]]) -> bool:
    """按端点实际返回的数据裁剪描述：缺数据的列/字段不下发。"""
    if payload is None or not payload:
        return True
    if field and field in payload:
        return True
    return bool(display_field) and display_field in payload


def _column_dict(column: Any, field: Any,
                 payload: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    display_field = str(getattr(column, 'display_field', '') or '')
    return {
        'field': str(getattr(column, 'key', '') or ''),
        'label': _label(field, column),
        'type': _field_type(field, column),
        'width': str(getattr(column, 'width', '') or ''),
        'format': str(getattr(column, 'format', '') or ''),
        'display_field': display_field,
        'enum_values': _enum_values(field, column),
    }


def list_columns(bo_code: str,
                 rows: Optional[List[Dict[str, Any]]] = None,
                 exclude: tuple = ()) -> List[Dict[str, Any]]:
    """对象列表列描述；rows 非空时只下发本端点真有数据的列。

    exclude 仅做端点级收窄（如参保记录不展示员工/分组外键），
    列定义仍以 YAML 为唯一真源。
    """
    obj = _meta_object(bo_code)
    if obj is None:
        return []
    config = getattr(obj, 'ui_view_config', None)
    lst = getattr(config, 'list', None)
    if not lst:
        return []
    fields = _field_map(obj)
    sample = rows[0] if rows else None
    result: List[Dict[str, Any]] = []
    for column in (getattr(lst, 'columns', None) or []):
        if bool(getattr(column, 'hidden_in_list', False)):
            continue
        key = str(getattr(column, 'key', '') or '')
        if key in exclude:
            continue
        field = fields.get(key)
        item = _column_dict(column, field, sample)
        if not _present(item['field'], item['display_field'], sample):
            continue
        result.append(item)
    return result


def _facet_groups(obj: Any) -> List[Any]:
    """详情分区来源：facets，以及 type=fields 的 tabs（其余 tab 不是字段面）。"""
    config = getattr(obj, 'ui_view_config', None)
    detail = getattr(config, 'detail', None)
    if not detail:
        return []
    groups: List[Any] = list(getattr(detail, 'facets', None) or [])
    for tab in (getattr(detail, 'tabs', None) or []):
        if str(getattr(tab, 'type', 'fields') or 'fields') == 'fields':
            groups.append(tab)
    return groups


def detail_facets(bo_code: str,
                  payload: Optional[Dict[str, Any]] = None,
                  skip_foreign_keys: bool = False) -> List[Dict[str, Any]]:
    """对象详情分区描述；payload 非空时只下发本端点真有数据的字段。

    skip_foreign_keys=True 时跳过 ``*_id`` 字段：自助端不展示裸外键
    （没有名称解析，展示为数字对员工无意义）。
    """
    obj = _meta_object(bo_code)
    if obj is None:
        return []
    fields = _field_map(obj)
    result: List[Dict[str, Any]] = []
    for group in _facet_groups(obj):
        key = (str(getattr(group, 'key', '') or '')
               or str(getattr(group, 'id', '') or ''))
        label = (str(getattr(group, 'label', '') or '')
                 or str(getattr(group, 'title', '') or '')
                 or key)
        items: List[Dict[str, Any]] = []
        for field_id in (getattr(group, 'fields', None) or []):
            code = str(field_id or '')
            if skip_foreign_keys and code.endswith('_id'):
                continue
            if not _present(code, '', payload):
                continue
            field = fields.get(code)
            enum_values = _enum_values(field, None)
            items.append({
                'field': code,
                'label': str(getattr(field, 'name', '') or '') or code,
                'type': _field_type(field),
                'enum_values': enum_values,
            })
        if items:
            result.append({'key': key, 'label': label, 'fields': items})
    return result