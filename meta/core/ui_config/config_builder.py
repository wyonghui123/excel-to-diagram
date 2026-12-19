from meta.core.models import registry as _model_registry
from meta.core.ui_config.field_extractor import FieldExtractor
from meta.core.ui_config.association_extractor import AssociationExtractor
from meta.core.ui_config.value_help_formatter import value_help_to_dict, _make_json_safe


def _ui_view_config_has_renderable_form(ui_view_config):
    """[FIX BUG-UI-CONFIG 2026-10-11] 判断 ui_view_config.form 是否含可渲染字段。

    DetailPage 遍历 section 时, 字段可能承载在 section.fields 或 section.columns[].fields
    两种结构中 (见 schema_loader: 显式声明走 columns, 兜底推导走 fields)。
    只要任一 section 能取出非空字段集合就视为可渲染, 避免对 item/uom 这类
    显式配置的对象误判为空并覆盖 yaml 声明。
    """
    if not ui_view_config:
        return False
    form = ui_view_config.get('form') or {}
    for section in form.get('sections') or []:
        if section.get('fields'):
            return True
        for col in section.get('columns') or []:
            if col.get('fields'):
                return True
    return False


class UIConfigBuilder:

    def __init__(self, display_name_service, infer_navigation_fn, data_source=None):
        self._dns = display_name_service
        self._field_extractor = FieldExtractor()
        self._assoc_extractor = AssociationExtractor()
        self._infer_navigation = infer_navigation_fn
        # [FIX 2026-06-15] data_source 用于从数据库加载 value_help.source.type=='enum' 的动态枚举值
        # 之前只使用字段元数据中静态定义的 enum_values，导致 detail 页显示 key (REFERENCES, BIDIRECTIONAL)
        # 而非中文 name。详见关系详情 bug 报告。
        self._data_source = data_source

    def build(self, object_type, view_name=None):
        cache_key = "{0}:{1}".format(object_type, view_name or 'default')
        cached = _model_registry.get_ui_config(cache_key)
        if cached is not None:
            return cached

        meta_obj = _model_registry.get(object_type)
        if not meta_obj:
            return {}

        config = {
            'object_type': meta_obj.id,
            'label': meta_obj.name,
            'table_name': getattr(meta_obj, 'table_name', ''),
            'aspects': getattr(meta_obj, 'aspects', []) or [],
        }

        ui_view_config = getattr(meta_obj, 'ui_view_config', None)
        if ui_view_config:
            config['ui_view_config'] = _make_json_safe(ui_view_config)

        # [FIX BUG-UI-CONFIG 2026-10-11] ui-config 端点缺字段兜底, 导致新建抽屉空白
        #   背景: /api/v2/meta/<obj>/ui-config 是 DetailPage 新建抽屉的唯一数据源
        #         (DetailPage.vue: `entityMeta.value?.ui_view_config?.form`),
        #         但此处原样透传 yaml 原始值, 不经过 view_config_service.get_or_build_view_config,
        #         因此 yaml 未显式声明 ui_view_config.form / .list.columns 的对象
        #         (如 vendor_account / customer_account) 返回 form.sections=[] + list.columns=[],
        #         前端 formSections.length===0 直接跳过整个表单分支 => 抽屉只剩"保存/取消"。
        #   症状: 点「新建」抽屉能开但 0 个表单项。item/uom 因 yaml 显式配置了 form 不受影响。
        #   修法: 与 /view-config 端点对齐 —— 配置为空时用 view_config_service 从字段定义推导。
        #         仅在为空时替换, 不覆盖 yaml 的显式声明。
        if not _ui_view_config_has_renderable_form(config.get('ui_view_config')):
            # 延迟 import: view_config_service → ui_config.__init__ → 本模块, 模块级 import 会成环
            from meta.services.view_config_service import view_config_service
            _built = view_config_service.get_or_build_view_config(object_type, view_name)
            if _built:
                _built_safe = _make_json_safe(_built)
                # [HUB 2026-10-24] 整体替换时保留 yaml 显式声明的 hub：页面形态与表单推导无关，
                #   不能被「form 不可渲染 → 推导一份」顺手抹掉 (party 只声明了 skip_auto_menu + hub)
                _declared_hub = (config.get('ui_view_config') or {}).get('hub')
                if _declared_hub:
                    _built_safe['hub'] = _declared_hub
                # [FIX 2026-11-12] 同理保留 yaml 显式声明的 detail.actions：业务按钮与表单
                #   推导无关，不能被「form 不可渲染 → 推导一份」顺手抹掉。
                _declared_actions = (((config.get('ui_view_config') or {}).get('detail')) or {}).get('actions')
                if _declared_actions:
                    _detail = _built_safe.get('detail')
                    if not isinstance(_detail, dict):
                        _detail = {}
                        _built_safe['detail'] = _detail
                    _detail['actions'] = _declared_actions
                config['ui_view_config'] = _built_safe

        # [OM-UI-P3 2026-12-19] /api/v2/meta/<obj>/ui-config 出口合并对象级 ui_actions → detail.actions，
        # 与 bo_framework.get_schema / schema_loader.load_schema 口径一致；否则调整单/层级版本等
        # 显式 detail 对象的业务动作按钮在前端不可见。
        if config.get('ui_view_config') and getattr(meta_obj, 'ui_actions', None):
            from meta.core.ui_view_derivation import ensure_detail
            config['ui_view_config'] = ensure_detail(config['ui_view_config'], meta_obj)

        fields_info = []
        field_constraints = []

        for f in meta_obj.fields:
            field_info = self._field_extractor.extract(f)

            field_type_str = f.field_type.value if (
                hasattr(f, 'field_type') and hasattr(f.field_type, 'value')
            ) else 'string'

            enum_values = getattr(f, 'enum_values', None)
            if enum_values and len(enum_values) > 0:
                normalized = _make_json_safe(enum_values)
                if field_type_str == 'boolean':
                    for opt in normalized:
                        raw_val = opt.get('value')
                        if isinstance(raw_val, bool):
                            opt['value'] = 1 if raw_val else 0
                        elif isinstance(raw_val, str) and raw_val.lower() in ('true', 'false'):
                            opt['value'] = 1 if raw_val.lower() == 'true' else 0
                field_info['enum_values'] = normalized
            else:
                # [FIX 2026-06-15] 字段未静态定义 enum_values 时，从 value_help.source.type='enum' 的
                # enum_type_id 动态查询数据库加载（如 relation_type、direction）。
                # 前端 DetailSection.vue 的 formatEnumValue 依赖 field.enum_values 做 key→name 映射。
                vh_dict = value_help_to_dict(getattr(f, 'value_help', None)) or {}
                vh_source = vh_dict.get('source') or {}
                if vh_source.get('type') == 'enum' and vh_source.get('enum_type_id'):
                    db_enum_values = self._load_enum_values_from_db(
                        vh_source.get('enum_type_id'))
                    if db_enum_values:
                        field_info['enum_values'] = db_enum_values

            default_value = getattr(f, 'default', None)
            if default_value is not None:
                if field_type_str == 'boolean' and enum_values:
                    if isinstance(default_value, bool):
                        default_value = 1 if default_value else 0
                    elif isinstance(default_value, str) and default_value.lower() in ('true', 'false'):
                        default_value = 1 if default_value.lower() == 'true' else 0
                field_info['default'] = default_value

            constraints = getattr(f, 'constraints', None)
            if constraints:
                field_info['constraints'] = _make_json_safe(constraints)
                for c in constraints:
                    if isinstance(c, dict):
                        field_constraints.append({
                            'field': f.id,
                            'type': c.get('type'),
                            'params': c.get('params', {}),
                            'message': c.get('message', ''),
                        })

            value_help = getattr(f, 'value_help', None)
            if value_help:
                field_info['value_help'] = _make_json_safe(value_help_to_dict(value_help))

            fields_info.append(field_info)

        config['fields'] = fields_info
        if field_constraints:
            config['constraints'] = field_constraints

        self._inject_global_constraints(config, meta_obj)
        self._inject_associations(config, meta_obj)
        self._inject_actions(config, meta_obj)
        self._inject_rules(config, meta_obj)
        self._inject_meta(config, meta_obj)
        self._inject_display_names(config, object_type, meta_obj)

        _model_registry.set_ui_config(cache_key, config)
        return config

    def _inject_global_constraints(self, config, meta_obj):
        global_constraints = getattr(meta_obj, 'constraints', None)
        if global_constraints:
            if 'constraints' not in config:
                config['constraints'] = []
            for c in global_constraints:
                if isinstance(c, dict):
                    config['constraints'].append(c)

    def _inject_associations(self, config, meta_obj):
        assoc_list = self._assoc_extractor.extract(
            meta_obj, _model_registry, _make_json_safe, self._infer_navigation)
        if assoc_list:
            config['associations'] = assoc_list

    def _inject_actions(self, config, meta_obj):
        actions = getattr(meta_obj, 'actions', None)
        if actions:
            actions_list = []
            if isinstance(actions, dict):
                for action_id, action in actions.items():
                    a = _make_json_safe(action)
                    a['id'] = action_id
                    actions_list.append(a)
            elif isinstance(actions, list):
                for action in actions:
                    a = _make_json_safe(action)
                    actions_list.append(a)
            config['actions'] = actions_list

    def _inject_rules(self, config, meta_obj):
        rules = getattr(meta_obj, 'rules', None)
        if rules:
            rules_list = []
            if isinstance(rules, dict):
                for rule_id, rule in rules.items():
                    r = _make_json_safe(rule)
                    r['id'] = rule_id
                    rules_list.append(r)
            elif isinstance(rules, list):
                for rule in rules:
                    r = _make_json_safe(rule)
                    rules_list.append(r)
            config['rules'] = rules_list

    def _inject_meta(self, config, meta_obj):
        authorization = getattr(meta_obj, 'authorization', None)
        if authorization:
            config['authorization'] = _make_json_safe(authorization)

        import_export = getattr(meta_obj, 'import_export', None)
        if import_export:
            config['import_export'] = _make_json_safe(import_export)

        # [FIX] 注入对象级 cascade_select 配置（yaml 顶部声明的 FK 级联关系）。
        # 前端 useFormCascade 依赖此字段启动级联监听（父变 → 清空下游 formData）。
        # 不注入的话前端 metaObject.value.cascade_select 永远为空，initialize() 直接 return。
        cascade_select = getattr(meta_obj, 'cascade_select', None)
        if cascade_select:
            config['cascade_select'] = _make_json_safe(cascade_select)

        # [FIX BUG-V048.1 2026-07-06 coordinator] 注入 audit_history_excluded_child_object_types
        # V048 在 yaml_loader 解析了 audit.history.excluded_child_object_types 到 meta_obj.audit.history,
        # 但 UIConfigBuilder._inject_meta 没有把它注入 UI Config, 导致前端 getUIConfig() 读不到。
        # 前端 HistorySection 依赖此字段过滤操作日志 tab 中的子对象类型。
        audit_config = getattr(meta_obj, 'audit', None)
        if audit_config:
            history = getattr(audit_config, 'history', None)
            if history:
                excluded = getattr(history, 'excluded_child_object_types', None) or []
                if excluded:
                    config['audit_history_excluded_child_object_types'] = list(excluded)

        # [D14-11 2026-12-15] 对象级 semantics.pii 透传：字段仅声明 mask、
        # 权限码声明在对象层时，前端 PiiRevealValue 需要 objectMeta 才出揭示入口。
        from meta.core.ui_config.field_extractor import extract_object_pii_rule
        object_pii = extract_object_pii_rule(meta_obj)
        if object_pii:
            config['semantics'] = {'pii': object_pii}

    def _inject_display_names(self, config, object_type, meta_obj):
        dns = self._dns
        display_field = getattr(meta_obj, 'display_name_field', None) or dns._infer_display_name_field(meta_obj)
        if display_field is None:
            display_field = 'name'
        config['display_name_field'] = display_field
        config['field_display_names'] = dns.get_all_field_names(object_type)

        relation_displays = {}
        for rel in meta_obj.relations:
            if rel.display_format:
                relation_displays[rel.id] = rel.display_format
        config['relation_displays'] = relation_displays

    def _load_enum_values_from_db(self, enum_type_id):
        """从数据库加载指定 enum_type 的所有有效枚举值。

        Returns:
            list[dict]: [{'value': 'CODE', 'label': '名称', 'id': 'CODE', 'name': '名称'}, ...]
            失败或无数据时返回空列表。
        """
        if not enum_type_id or not self._data_source:
            return []
        try:
            ds = self._data_source
            cursor = ds.execute(
                "SELECT code, name, name_en FROM enum_values "
                "WHERE enum_type_id = ? AND is_active = 1 "
                "ORDER BY sort_order, code",
                [enum_type_id],
            )
            rows = cursor.fetchall() if cursor else []
            options = []
            for row in rows:
                # row 可能是 tuple、dict 或 sqlite3.Row
                if isinstance(row, dict):
                    code = row.get('code', '')
                    name = row.get('name', '') or code
                else:
                    code = row[0] if len(row) > 0 else ''
                    name = row[1] if len(row) > 1 else (code or '')
                if not code:
                    continue
                # 同时给 value/label 和 id/name 两种 key 风格，兼容 DetailSection.vue 的
                # getFieldOptions/formatEnumValue（它要 opt.value 或 opt.id）和其它 widget。
                options.append({
                    'value': code,
                    'label': name,
                    'id': code,
                    'name': name,
                })
            return options
        except Exception as exc:
            import logging
            logging.getLogger(__name__).warning(
                f"[UIConfigBuilder] _load_enum_values_from_db({enum_type_id}) failed: {exc}")
            return []
