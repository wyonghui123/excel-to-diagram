# -*- coding: utf-8 -*-
"""[C9 2026-11-21] UI detail 后端派生（TP-12）。

BO 未显式声明 ``ui_view_config.detail`` 时，由本模块产出等价的详情配置，
前端无需为每个对象手写 detail：

  · 字段分区：优先沿用 ``form.sections`` 的分组；未覆盖的只读业务字段
    归入「其他信息」，审计字段归入「审计信息」；
  · 字段控件：``ui.widget`` 优先，其次按字段类型映射（boolean→switch、
    date→date、integer/number/decimal→number、text→textarea、enum→select…）；
  · 引用取值域：``ui.value_help`` → ``value_help_to_dict``；
  · 状态徽标：``states`` + ``document.state_field`` → ``status.options``；
  · 动作按钮：对象级 ``ui_actions`` 声明 → ``detail.actions``（带 visible_when）。

显式 detail（facets / section_tabs 非空）优先，派生结果不覆盖。
"""
from collections.abc import Mapping
from typing import Any, Dict, List, Optional

#: 审计字段：默认折叠到「审计信息」分区，不混入基本信息
AUDIT_FIELD_IDS = (
    'created_at', 'updated_at', 'created_by', 'updated_by',
    'deleted_at', 'version',
)

#: 字段类型 → 控件
TYPE_WIDGETS = {
    'boolean': 'switch',
    'bool': 'switch',
    'date': 'date',
    'datetime': 'datetime',
    'timestamp': 'datetime',
    'integer': 'number',
    'int': 'number',
    'number': 'number',
    'decimal': 'number',
    'float': 'number',
    'double': 'number',
    'text': 'textarea',
    'json': 'json',
    'reference': 'select',
    'enum': 'select',
}


def _field_type_name(field: Any) -> str:
    field_type = getattr(field, 'field_type', None)
    return str(getattr(field_type, 'value', field_type) or '').lower()


def _field_widget(field: Any) -> str:
    ui = getattr(field, 'ui', None)
    declared = str(getattr(ui, 'widget', '') or '').strip()
    if declared:
        return declared
    if getattr(field, 'enum_type', None):
        return 'select'
    if getattr(field, 'reference_to', None) or getattr(
            field, 'reference_object', None):
        return 'select'
    return TYPE_WIDGETS.get(_field_type_name(field), 'text')


def _field_meta(field: Any) -> Dict[str, Any]:
    ui = getattr(field, 'ui', None)
    item: Dict[str, Any] = {
        'key': str(getattr(field, 'id', '')),
        'label': str(getattr(field, 'name', '') or getattr(field, 'id', '')),
        'widget': _field_widget(field),
        'field_type': _field_type_name(field),
        'required': bool(getattr(field, 'required', False)),
        'readonly': bool(getattr(ui, 'readonly', False)),
    }
    value_help = getattr(ui, 'value_help', None) or getattr(
        field, 'value_help', None)
    if value_help:
        from meta.core.ui_config.value_help_formatter import value_help_to_dict
        item['value_help'] = value_help_to_dict(value_help)
    return item


def _facet(object_id: str, title: str, field_ids: List[str],
           field_map: Mapping) -> Dict[str, Any]:
    slug = str(title or 'basic').strip().replace(' ', '_') or 'basic'
    return {
        'id': '{0}_{1}'.format(object_id, slug),
        'title': title or '基本信息',
        'type': 'fieldGroup',
        'fields': list(field_ids),
        'fields_meta': [_field_meta(field_map[fid]) for fid in field_ids],
    }


def _form_sections(config: Any) -> List[tuple]:
    form = getattr(config, 'form', None) if config else None
    sections: List[tuple] = []
    for section in getattr(form, 'sections', None) or []:
        field_ids = list(getattr(section, 'fields', None) or [])
        for column in getattr(section, 'columns', None) or []:
            field_ids.extend(getattr(column, 'fields', None) or [])
        if field_ids:
            sections.append((str(getattr(section, 'title', '') or '基本信息'),
                             field_ids))
    return sections


def _is_visible(field: Any) -> bool:
    return bool(getattr(getattr(field, 'ui', None), 'visible', True))


def _status_block(meta_obj: Any) -> Optional[Dict[str, Any]]:
    states = list(getattr(meta_obj, 'states', None) or [])
    profile = getattr(meta_obj, 'document_profile', None)
    state_field = getattr(profile, 'state_field', None) or 'status'
    if states:
        ordered = sorted(states, key=lambda item: getattr(item, 'seq', 0) or 0)
        return {
            'field': str(state_field),
            'options': [{
                'value': str(getattr(state, 'code', '')),
                'label': str(getattr(state, 'label', '') or getattr(state, 'code', '')),
                'tone': str(getattr(state, 'category', '') or ''),
            } for state in ordered],
        }

    # [C1 / TP-26 2026-11-21] 无顶层 states 的配置型对象，回退到 status 字段的
    # enum_values，使 sourcing_rule 等对象详情页也有状态徽标，无需逐对象补 states。
    field = next(
        (item for item in (getattr(meta_obj, 'fields', None) or [])
         if str(getattr(item, 'id', '')) == str(state_field)),
        None,
    )
    options: List[Dict[str, str]] = []
    for enum_item in (getattr(field, 'enum_values', None) or []):
        if isinstance(enum_item, Mapping):
            value = enum_item.get('value', enum_item.get('code'))
            label = enum_item.get('label') or value
            tone = enum_item.get('color') or ''
        elif isinstance(enum_item, (str, int, float)):
            # [FIX 2026-11-22] YAML 常写裸标量枚举（enum_values: [draft, published]），
            # 之前只按对象取了 value/code 导致全部被跳过，状态块退化为空。
            value = enum_item
            label = str(enum_item)
            tone = ''
        else:
            value = getattr(enum_item, 'value', getattr(enum_item, 'code', ''))
            label = getattr(enum_item, 'label', '') or value
            tone = getattr(enum_item, 'color', '') or ''
        if value is None or str(value) == '':
            continue
        options.append({
            'value': str(value),
            'label': str(label or value),
            'tone': str(tone),
        })
    if not options:
        return None
    return {'field': str(state_field), 'options': options}


def _action_item(action_id: str, config: Mapping) -> Optional[Dict[str, Any]]:
    action = str(config.get('action') or config.get('handler') or '').strip()
    endpoint = str(config.get('endpoint') or '').strip()
    if not action and not endpoint:
        return None  # 无执行体的纯展示声明不生成按钮
    item: Dict[str, Any] = {
        'id': str(config.get('id') or action_id),
        'label': str(config.get('label') or action_id),
        'variant': str(config.get('variant') or config.get('type') or 'secondary'),
        'permission': str(config.get('permission') or ''),
    }
    if action:
        item['action'] = action
    if endpoint:
        item['endpoint'] = endpoint
    if config.get('icon'):
        item['icon'] = str(config['icon'])
    if config.get('method'):
        item['method'] = str(config['method'])
    if 'visible_when' in config:
        item['visible_when'] = config['visible_when']
    return item


def _actions(meta_obj: Any) -> List[Dict[str, Any]]:
    raw = getattr(meta_obj, 'ui_actions', None) or {}
    actions: List[Dict[str, Any]] = []
    if isinstance(raw, Mapping):
        for action_id, config in raw.items():
            if isinstance(config, Mapping):
                item = _action_item(str(action_id), config)
                if item:
                    actions.append(item)
    elif isinstance(raw, list):
        for config in raw:
            if isinstance(config, Mapping):
                item = _action_item(str(config.get('id') or ''), config)
                if item:
                    actions.append(item)
    return actions


def derive_detail(meta_obj: Any) -> Dict[str, Any]:
    """按对象声明派生详情配置（显式 detail 缺省时使用）。"""
    object_id = str(getattr(meta_obj, 'id', '') or '')
    field_map = {str(getattr(field, 'id', '')): field
                 for field in (getattr(meta_obj, 'fields', None) or [])}
    covered = set()
    facets: List[Dict[str, Any]] = []

    def add_facet(title: str, field_ids: List[str]) -> None:
        valid = [fid for fid in field_ids if fid in field_map and fid not in covered]
        if not valid:
            return
        covered.update(valid)
        facets.append(_facet(object_id, title, valid, field_map))

    sections = _form_sections(getattr(meta_obj, 'ui_view_config', None))
    for title, field_ids in sections:
        add_facet(title, field_ids)

    if not sections:
        # 无 form 声明：全部非审计字段进「基本信息」，保证字段不丢
        add_facet('基本信息', [
            fid for fid in field_map
            if fid not in AUDIT_FIELD_IDS and fid != 'id' and _is_visible(field_map[fid])
        ])

    # 表单未覆盖的只读业务字段（如 confirmed_at / reverse_reason）
    leftovers = [
        fid for fid in field_map
        if fid not in covered and fid not in AUDIT_FIELD_IDS and fid != 'id'
        and _is_visible(field_map[fid])
        and bool(getattr(getattr(field_map[fid], 'ui', None), 'readonly', False))
    ]
    add_facet('其他信息', leftovers)
    add_facet('审计信息', [fid for fid in AUDIT_FIELD_IDS if fid in field_map])

    if not facets:
        add_facet('基本信息', list(field_map))

    detail: Dict[str, Any] = {
        'title': str(getattr(meta_obj, 'name', '') or object_id),
        'showChangeHistory': True,
        'showRelations': True,
        'actions': _actions(meta_obj),
        'facets': facets,
        'field_meta': {fid: _field_meta(field_map[fid])
                       for fid in field_map if fid in covered},
    }
    status = _status_block(meta_obj)
    if status:
        detail['status'] = status
    return detail


def ensure_detail(config: Dict[str, Any], meta_obj: Any) -> Dict[str, Any]:
    """显式 detail 优先；缺省时用派生结果补位。"""
    config = dict(config or {})
    detail = config.get('detail')
    if isinstance(detail, Mapping) and (detail.get('facets')
                                        or detail.get('section_tabs')):
        return config
    config['detail'] = derive_detail(meta_obj)
    return config
