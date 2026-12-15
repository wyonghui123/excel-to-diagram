from meta.core.ui_config.config_constants import (
    SYSTEM_FIELDS, DATETIME_TYPES, SENSITIVE_FIELDS, DEFAULT_VISIBILITY,
)
from meta.core.ui_config.value_help_formatter import _make_json_safe


#: 对外透传的 PII 白名单键（与 field_extractor 字段级口径一致，不外泄加密细节）
PII_PUBLIC_KEYS = ('level', 'mask', 'reveal_permission')


def extract_pii_rule(semantics) -> dict:
    """从字段/对象的 semantics 提取可下发的 PII 规则（空规则返回 {}）。"""
    if semantics is None:
        return {}
    pii = semantics.get('pii') if isinstance(semantics, dict) else getattr(semantics, 'pii', None)
    if not isinstance(pii, dict) or not pii:
        return {}
    return {key: pii.get(key) for key in PII_PUBLIC_KEYS if pii.get(key)}


def extract_object_pii_rule(meta_obj) -> dict:
    """对象级 PII 规则（如 reveal_permission 声明在对象层时使用）。"""
    return extract_pii_rule(getattr(meta_obj, 'semantics', None))


class FieldExtractor:

    def extract(self, field):
        ft = field.field_type.value if (
            hasattr(field, 'field_type') and hasattr(field.field_type, 'value')
        ) else 'string'

        # [date 语义 2026-10-23] yaml 里 `type: date` 与 `type: datetime` 在存储层是同一个
        # FieldType.DATETIME（DB 列都是 DATETIME，日期串直接落 'YYYY-MM-DD'）。但 ui-config
        # 必须把两者区分开，否则前端按 datetime 渲染纯日期字段：
        #   列表 → 走 formatDate → 时区换算后显示「2027年1月1日 08:00」
        #   详情/录入 → 弹日期时间选择器，把 00:00:00 一并写回
        # 因此这里只在声明为 date 时把 ui 侧 type 回写为 'date'（其它类型保持 field_type）。
        declared_type = getattr(field, 'declared_type', '') or ''
        ui_type = 'date' if declared_type == 'date' else ft

        info = {
            'id': field.id,
            'name': field.name,
            'type': ui_type,
            'required': getattr(field, 'required', False),
            'unique': getattr(field, 'unique', False),
        }

        vis = dict(DEFAULT_VISIBILITY)
        self._extract_ui(field, info, vis)
        self._extract_semantics(field, info, vis)
        self._apply_overrides(field.id, ft, vis)

        if getattr(field, 'computed', False) or getattr(field, 'compute_expr', None):
            vis['readonly'] = True
            vis['editable'] = False
            info['computed'] = True

        info.update(vis)
        return info

    def _extract_ui(self, field, info, vis):
        ui = getattr(field, 'ui', None)
        if not ui:
            return

        if isinstance(ui, dict):
            for key in ('visible', 'editable', 'readonly',
                        'hidden_in_detail', 'hidden_in_form', 'hidden_in_list'):
                if key in ui:
                    vis[key] = ui[key]
            info['ui'] = ui
            for key in ('group', 'order', 'width', 'placeholder', 'hint', 'widget'):
                if key in ui:
                    info[key] = ui[key]
        elif hasattr(ui, 'visible'):
            vis['visible'] = ui.visible
            vis['editable'] = getattr(ui, 'editable', True)
            vis['readonly'] = getattr(ui, 'readonly', False)
            vis['hidden_in_detail'] = getattr(ui, 'hidden_in_detail', False)
            vis['hidden_in_form'] = getattr(ui, 'hidden_in_form', False)
            vis['hidden_in_list'] = getattr(ui, 'hidden_in_list', False)
            info['ui'] = _make_json_safe(ui)
            widget = getattr(ui, 'widget', None)
            if widget:
                info['widget'] = widget

    def _extract_semantics(self, field, info, vis):
        semantics = getattr(field, 'semantics', None)
        if not semantics:
            return

        is_dict = isinstance(semantics, dict)
        sdata = {}

        def _get(key, default=False):
            return semantics.get(key, default) if is_dict else getattr(semantics, key, default)

        mapping = [
            ('business_key',    'business_key',    None),
            ('audit_field',     None,              ('readonly', True, 'editable', False, 'visible', False)),
            ('immutable',       'immutable',        None),
            ('readonly_always', None,               ('readonly', True, 'editable', False)),
            ('parent_key',      'parent_key',       None),
            ('context_field',   'context_field',    None),
            ('mandatory',       'mandatory',        None),
            ('display_name',    'display_name',     None),
            ('virtual',         'virtual',          None),
        ]

        for sem_key, info_key, vis_override in mapping:
            if _get(sem_key):
                sdata[sem_key] = True
                if info_key:
                    info[info_key] = True
                if vis_override:
                    it = iter(vis_override)
                    for k, v in zip(it, it):
                        vis[k] = v

        sh_for = _get('search_help_for', None)
        if sh_for:
            sdata['search_help_for'] = sh_for

        if not is_dict:
            ev = getattr(semantics, 'export_visible', None)
            if ev is not None:
                info['export_visible'] = ev
            iv = getattr(semantics, 'import_visible', None)
            if iv is not None:
                info['import_visible'] = iv
        else:
            if 'export_visible' in semantics and semantics['export_visible'] is True:
                info['export_visible'] = True
            if 'import_visible' in semantics and semantics['import_visible'] is False:
                info['import_visible'] = False

        # [PII 2026-12-14] 字段级 PII 声明透给前端（与 pii_targets / field_masking_service
        # 同源）：读面默认掩码值由后端在响应里写入，前端仅据此判断「是否可揭示」与
        # 需要的权限码，不参与取值脱敏。只透白名单键，避免把加密细节外泄。
        pii = _get('pii', None)
        if isinstance(pii, dict) and pii:
            pii_info = {key: pii.get(key)
                        for key in ('level', 'mask', 'reveal_permission')
                        if pii.get(key)}
            if pii_info:
                sdata['pii'] = pii_info

        info['semantics'] = sdata

    def _apply_overrides(self, field_id, field_type_str, vis):
        if field_id in SYSTEM_FIELDS:
            vis['readonly'] = True
            vis['editable'] = False
            vis['hidden_in_form'] = True

        if field_type_str in DATETIME_TYPES and field_id in ('created_at', 'updated_at'):
            vis['readonly'] = True
            vis['editable'] = False

        if field_id in SENSITIVE_FIELDS:
            vis['visible'] = False
            vis['hidden_in_detail'] = True
            vis['hidden_in_form'] = True
            vis['hidden_in_list'] = True
