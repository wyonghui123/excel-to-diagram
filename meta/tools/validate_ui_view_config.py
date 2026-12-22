# -*- coding: utf-8 -*-
"""ui_view_config 结构与字段引用校验（FR-015 / T7）。

三层校验：

1. 结构：``meta/tools/ui_view_config.schema.json``（Draft 2020-12）
   对每个 schema 的 ``ui_view_config`` 段做 JSON Schema 校验；
2. widget 词表：所有 ``fields[].ui.widget`` 必须命中 schema 的 widget 枚举；
3. 字段引用：``ui_view_config`` 中出现的字段名必须可解析——
   本对象 ``fields[].id``、切面注入字段（``aspects.yaml``）、系统字段；
   ``list.columns`` 在声明 ``data_source`` / ``computed`` / ``value_help`` 时不校验；
   下划线前缀（内部/派生列）豁免。

退出码：0 = 全部通过；1 = 存在违规（供 CI / 发布门禁使用）。

用法：
    python meta/tools/validate_ui_view_config.py
"""

import json
import sys
from pathlib import Path

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from meta.tools.lint_metamodel import (  # noqa: E402
    _aspect_field_index,
    _iter_raw_docs,
    _ui_schema_field_ids,
)

SCHEMA_PATH = ROOT / "meta" / "tools" / "ui_view_config.schema.json"

#: 平台自动维护的字段：任何 ui_view_config 均可直接引用
SYSTEM_FIELDS = frozenset({
    "id", "created_at", "updated_at", "created_by", "updated_by",
    "deleted_at", "version",
})

#: [OM-UI-P0] 通用视图上下文参数白名单（params_from_context 的 value 必须命中）
CONTEXT_PARAM_KEYS = frozenset({"as_of", "include_history"})

#: [OM-UI-P0] 树视图协议枚举（集中声明，通用组件不做领域分支）
TREE_VIEW_KINDS = frozenset({"org_hierarchy", "position_hierarchy", "bo_tree"})

#: [OM-UI-P0] 树视图/过滤规则禁止出现的来源/领域策略/二次标签映射键
FORBIDDEN_HUB_KEYS = frozenset({
    "legacy_fallback", "source", "scope_entity", "view_field", "badge_map",
})

#: [OM-UI-P0] 动作入参 input_fields.type 词表
INPUT_FIELD_TYPES = frozenset({
    "date", "text", "textarea", "number", "select", "datetime",
})


def load_schema() -> dict:
    """读取 ui_view_config JSON Schema。"""
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def widget_vocabulary(schema: dict) -> set:
    """schema 中声明的 widget 合法取值集合。"""
    return set(schema["$defs"]["widget"]["enum"])


def _field_ids(raw: dict, aspect_index: dict) -> set:
    """本对象可解析字段 = 声明字段 + 切面注入字段 + 系统字段。"""
    ids = set(_ui_schema_field_ids(raw))
    for aspect_name in raw.get("aspects") or ():
        ids |= aspect_index.get(str(aspect_name), set())
    ids |= SYSTEM_FIELDS
    return ids


def _refs_from_list(lst: dict):
    """list 段的字段引用；声明 data_source 时视为外部数据，整体跳过。"""
    if lst.get("data_source"):
        return
    for col in lst.get("columns") or ():
        if not isinstance(col, dict):
            continue
        if col.get("computed") or col.get("value_help"):
            continue
        field = col.get("field")
        if isinstance(field, str):
            yield "list.columns", field
    for name in lst.get("searchFields") or ():
        if isinstance(name, str):
            yield "list.searchFields", name
    default_sort = lst.get("defaultSort")
    if isinstance(default_sort, dict) and isinstance(default_sort.get("field"), str):
        yield "list.defaultSort", default_sort["field"]


def _refs_from_fields(items, where: str):
    """fields 数组：字符串或 {field|id: ...} 对象。"""
    for item in items or ():
        if isinstance(item, str):
            yield where, item
        elif isinstance(item, dict):
            field = item.get("field") or item.get("id")
            if isinstance(field, str):
                yield where, field


def refs_from_config(cfg: dict):
    """产出 ui_view_config 全部字段引用 (定位, 字段名)；含 variants。"""
    lst = cfg.get("list")
    if isinstance(lst, dict):
        yield from _refs_from_list(lst)

    form = cfg.get("form")
    if isinstance(form, dict):
        for section in form.get("sections") or ():
            if not isinstance(section, dict):
                continue
            yield from _refs_from_fields(section.get("fields"), "form.sections.fields")
            for col in section.get("columns") or ():
                if isinstance(col, dict):
                    yield from _refs_from_fields(
                        col.get("fields"), "form.sections.columns.fields")

    detail = cfg.get("detail")
    if isinstance(detail, dict) and not detail.get("data_source"):
        # [13.9 2026-12-13] 与 list 同口径：声明 data_source 即视为外部详情数据
        #   （如 skip_generic_api 的专用端点，含明细汇总/联查派生字段），
        #   detail 下的字段清单不再要求属于本对象 fields。
        for tab in detail.get("tabs") or ():
            if not isinstance(tab, dict):
                continue
            yield from _refs_from_fields(tab.get("fields"), "detail.tabs.fields")
            for section in tab.get("sections") or ():
                if isinstance(section, dict):
                    yield from _refs_from_fields(
                        section.get("fields"), "detail.tabs.sections.fields")
        for facet in detail.get("facets") or ():
            if not isinstance(facet, dict):
                continue
            yield from _refs_from_fields(facet.get("fields"), "detail.facets.fields")
            for col in facet.get("columns") or ():
                if isinstance(col, dict):
                    yield from _refs_from_fields(
                        col.get("fields"), "detail.facets.columns.fields")

    variants = cfg.get("variants")
    if isinstance(variants, dict):
        for name, variant in variants.items():
            if isinstance(variant, dict):
                yield from refs_from_config(variant)


def _declared_action_names(raw: dict) -> set:
    """对象声明的动作名集合：actions[].id/action/name + action_runtime[].action_ref/id。"""
    names = set()
    actions = raw.get("actions")
    entries = actions.values() if isinstance(actions, dict) else (actions or [])
    for item in entries:
        if isinstance(item, str):
            names.add(item.strip())
        elif isinstance(item, dict):
            for key in ("id", "action", "name", "handler"):
                val = item.get(key)
                if isinstance(val, str) and val.strip():
                    names.add(val.strip())
    for runtime in raw.get("action_runtime") or ():
        if isinstance(runtime, dict):
            for key in ("action_ref", "id", "name"):
                val = runtime.get(key)
                if isinstance(val, str) and val.strip():
                    names.add(val.strip())
    return names


def _validate_params_from_context(where: str, mapping) -> list:
    violations = []
    if mapping is None:
        return violations
    if not isinstance(mapping, dict):
        violations.append((where, "params_from_context 必须是对象"))
        return violations
    for key, value in mapping.items():
        if not isinstance(value, str) or not value:
            violations.append(
                (where, "params_from_context.%s 的值必须是上下文字段名" % key))
            continue
        if value not in CONTEXT_PARAM_KEYS:
            violations.append(
                (where, "params_from_context.%s 引用了未知上下文字段 %r（允许：%s）"
                 % (key, value, "/".join(sorted(CONTEXT_PARAM_KEYS)))))
    return violations


def _validate_input_fields(where: str, fields, require_select_source=False) -> list:
    violations = []
    if fields is None:
        return violations
    if not isinstance(fields, list):
        violations.append((where, "input_fields 必须是数组"))
        return violations
    for index, item in enumerate(fields):
        loc = "%s[%d]" % (where, index)
        if not isinstance(item, dict):
            violations.append((loc, "input_fields 项必须是对象"))
            continue
        field = item.get("field")
        if not isinstance(field, str) or not field.strip():
            violations.append((loc, "input_fields 项缺少 field"))
        field_type = item.get("type")
        if field_type is not None and field_type not in INPUT_FIELD_TYPES:
            violations.append(
                (loc, "非法 input_fields.type %r，允许值：%s"
                 % (field_type, "/".join(sorted(INPUT_FIELD_TYPES)))))
        if "required" in item and not isinstance(item.get("required"), bool):
            violations.append((loc, "input_fields.required 必须是布尔"))
        options = item.get("options")
        if options is not None and not isinstance(options, list):
            violations.append((loc, "input_fields.options 必须是数组"))
        if (require_select_source and field_type == "select"
                and options is not None
                and not item.get("enum_type") and not item.get("options_source")):
            violations.append(
                (loc, "select 入参 options 必须声明元数据来源（enum_type 或 options_source），"
                      "禁止在 ui_actions 内硬编码业务选项闭集"))
    return violations


def _validate_hub(cfg: dict) -> list:
    """[OM-UI-P0] hub 新键通用校验（未声明新键的旧 hub 零新增报错）。"""
    violations = []
    hub = cfg.get("hub")
    if not isinstance(hub, dict):
        return violations
    object_types = [t for t in (hub.get("object_types") or []) if isinstance(t, str)]

    tree_views = hub.get("tree_views")
    if tree_views is not None:
        if not isinstance(tree_views, dict):
            violations.append(("hub.tree_views", "tree_views 必须是对象"))
            tree_views = {}
        for view_key, view in tree_views.items():
            loc = "hub.tree_views.%s" % view_key
            if not isinstance(view, dict):
                violations.append((loc, "树视图声明必须是对象"))
                continue
            for forbidden in sorted(FORBIDDEN_HUB_KEYS & set(view)):
                violations.append(
                    (loc, "禁止声明来源/领域策略/标签映射键 %r" % forbidden))
            if not str(view.get("label") or "").strip():
                violations.append((loc, "tree_views.label 必填（页面展示唯一真源）"))
            if view.get("kind") not in TREE_VIEW_KINDS:
                violations.append(
                    (loc, "非法 kind %r，允许值：%s"
                     % (view.get("kind"), "/".join(sorted(TREE_VIEW_KINDS)))))
            if not str(view.get("tree_endpoint") or "").strip():
                violations.append((loc, "tree_endpoint 必填"))
            if not str(view.get("scope_key") or "").strip():
                violations.append((loc, "scope_key 必填"))
            if view.get("badge_map") is not None:
                violations.append((loc, "禁止 badge_map（枚举标签唯一归 enum_type）"))

    filters = hub.get("filters")
    if isinstance(filters, dict):
        for target, rule in filters.items():
            loc = "hub.filters.%s" % target
            if not isinstance(rule, dict):
                continue
            for forbidden in sorted(FORBIDDEN_HUB_KEYS & set(rule)):
                violations.append(
                    (loc, "禁止声明来源/领域策略/标签映射键 %r" % forbidden))
            if rule.get("bridge") and rule.get("scope_resolve"):
                violations.append((loc, "同一目标不允许同时声明 bridge 与 scope_resolve"))
            if (rule.get("scope_resolve") and not rule.get("target_field")
                    and not rule.get("field") and not rule.get("scope_field")):
                violations.append(
                    (loc, "scope_resolve 规则必须声明 target_field/field/scope_field"))

    view_context = hub.get("view_context")
    if isinstance(view_context, dict):
        known_views = set(tree_views.keys()) if isinstance(tree_views, dict) else set()
        perspectives = view_context.get("perspectives")
        if perspectives is not None:
            if not isinstance(perspectives, list):
                violations.append(("hub.view_context.perspectives", "必须是数组"))
                perspectives = []
            perspective_keys = []
            for index, perspective in enumerate(perspectives):
                loc = "hub.view_context.perspectives[%d]" % index
                if not isinstance(perspective, dict):
                    violations.append((loc, "视角声明必须是对象"))
                    continue
                key = str(perspective.get("key") or "").strip()
                if key:
                    perspective_keys.append(key)
                p_views = perspective.get("tree_views") or []
                if not isinstance(p_views, list) or not p_views:
                    violations.append((loc, "tree_views 必须是非空数组"))
                    p_views = []
                for view_key in p_views:
                    if view_key not in known_views:
                        violations.append(
                            (loc, "引用了未在 hub.tree_views 声明的视图 %r" % view_key))
                default_view = perspective.get("default_tree_view")
                if default_view and default_view not in p_views:
                    violations.append(
                        (loc, "default_tree_view %r 不在该视角 tree_views 内" % default_view))
                for tab in perspective.get("tabs") or ():
                    if object_types and tab not in object_types:
                        violations.append(
                            (loc, "tabs 引用了未在 hub.object_types 声明的对象 %r" % tab))
            default_perspective = view_context.get("default_perspective")
            if default_perspective and perspective_keys and default_perspective not in perspective_keys:
                violations.append(
                    ("hub.view_context", "default_perspective %r 未在 perspectives 内"
                     % default_perspective))
        default_as_of = view_context.get("default_as_of")
        if default_as_of and default_as_of != "today":
            value = str(default_as_of)
            if value.startswith("fixed:"):
                value = value[len("fixed:"):]
            parts = value.split("-")
            if len(parts) != 3 or not all(p.isdigit() for p in parts):
                violations.append(
                    ("hub.view_context", "default_as_of 仅允许 today 或 fixed:YYYY-MM-DD"))
        if view_context.get("enabled") and not (isinstance(tree_views, dict) and tree_views):
            violations.append(("hub.view_context", "enabled=true 时必须声明 hub.tree_views"))
        management = view_context.get("management")
        if isinstance(management, dict):
            mgmt_types = management.get("object_types")
            if not isinstance(mgmt_types, list) or not mgmt_types:
                violations.append(("hub.view_context.management", "object_types 必须是非空数组"))
            elif management.get("default_tab") and management.get("default_tab") not in mgmt_types:
                violations.append(
                    ("hub.view_context.management", "default_tab %r 不在 object_types 内"
                     % management.get("default_tab")))
            if not str(management.get("label") or "").strip():
                violations.append(("hub.view_context.management", "label 必填"))
        wizard = view_context.get("wizard")
        if isinstance(wizard, dict):
            if not str(wizard.get("label") or "").strip():
                violations.append(("hub.view_context.wizard", "label 必填"))
            if not str(wizard.get("action") or "").strip():
                violations.append(("hub.view_context.wizard", "action 必填"))
            if not isinstance(wizard.get("fields"), list) or not wizard.get("fields"):
                violations.append(("hub.view_context.wizard", "fields 必须是非空数组"))
            else:
                violations.extend(_validate_input_fields(
                    "hub.view_context.wizard.fields", wizard.get("fields"),
                    require_select_source=True))
            items_cfg = wizard.get("items")
            if isinstance(items_cfg, dict) and "item_fields" in items_cfg:
                violations.extend(_validate_input_fields(
                    "hub.view_context.wizard.items.item_fields",
                    items_cfg.get("item_fields"), require_select_source=True))
        runtime_cfg = view_context.get("runtime_config")
        if isinstance(runtime_cfg, dict):
            if not str(runtime_cfg.get("endpoint") or "").strip():
                violations.append(("hub.view_context.runtime_config", "endpoint 必填"))
            bindings = runtime_cfg.get("readonly_bindings")
            if bindings is not None and not isinstance(bindings, list):
                violations.append(("hub.view_context.runtime_config", "readonly_bindings 必须是数组"))

    scope_resolve = hub.get("scope_resolve")
    if isinstance(scope_resolve, dict):
        if not str(scope_resolve.get("endpoint") or "").strip():
            violations.append(("hub.scope_resolve", "endpoint 必填"))
        violations.extend(_validate_params_from_context(
            "hub.scope_resolve", scope_resolve.get("params_from_context")))
    return violations


def _validate_list_data_source(cfg: dict) -> list:
    violations = []
    lst = cfg.get("list")
    if not isinstance(lst, dict):
        return violations
    data_source = lst.get("data_source")
    if isinstance(data_source, dict):
        violations.extend(_validate_params_from_context(
            "list.data_source", data_source.get("params_from_context")))
    return violations


def _validate_detail_sections(cfg: dict) -> list:
    violations = []
    detail = cfg.get("detail")
    if not isinstance(detail, dict):
        return violations
    for kind in ("tabs", "facets"):
        for index, tab in enumerate(detail.get(kind) or ()):
            if not isinstance(tab, dict):
                continue
            loc = "detail.%s[%d]" % (kind, index)
            violations.extend(_validate_params_from_context(
                loc, tab.get("params_from_context")))
            if tab.get("type") == "remote_table":
                if not str(tab.get("endpoint") or "").strip():
                    violations.append((loc, "remote_table 必须声明 endpoint"))
                if "query" in tab and not isinstance(tab.get("query"), dict):
                    violations.append((loc, "remote_table.query 必须是对象"))
                if "columns" in tab:
                    columns = tab.get("columns")
                    if not isinstance(columns, list):
                        violations.append((loc, "remote_table.columns 必须是数组"))
                    else:
                        for c_index, col in enumerate(columns):
                            if not isinstance(col, dict) or not str(col.get("field") or "").strip():
                                violations.append(
                                    ("%s.columns[%d]" % (loc, c_index),
                                     "remote_table 列必须声明 field"))
                if "actions" in tab:
                    actions = tab.get("actions")
                    if not isinstance(actions, list):
                        violations.append((loc, "remote_table.actions 必须是数组"))
                    else:
                        for a_index, action in enumerate(actions):
                            a_loc = "%s.actions[%d]" % (loc, a_index)
                            if not isinstance(action, dict):
                                violations.append((a_loc, "动作声明必须是对象"))
                                continue
                            if not str(action.get("action") or "").strip():
                                violations.append((a_loc, "动作必须声明 action"))
                            if "confirm_message" in action and not isinstance(
                                    action.get("confirm_message"), str):
                                violations.append((a_loc, "confirm_message 必须是字符串"))
                            scope = action.get("scope", "row")
                            if scope not in ("row", "section"):
                                violations.append((a_loc, "scope 仅允许 row/section"))
                            if "input_fields" in action:
                                violations.extend(_validate_input_fields(
                                    a_loc + ".input_fields", action.get("input_fields"),
                                    require_select_source=True))
            if "input_fields" in tab:
                violations.extend(_validate_input_fields(
                    "%s.input_fields" % loc, tab.get("input_fields")))
    for index, action in enumerate(detail.get("actions") or ()):
        if not isinstance(action, dict):
            continue
        loc = "detail.actions[%d]" % index
        violations.extend(_validate_input_fields(loc + ".input_fields",
                                                 action.get("input_fields")))
        violations.extend(_validate_input_fields(loc + ".params",
                                                 action.get("params")))
    return violations


def _validate_ui_actions(raw: dict, cfg: dict) -> list:
    """[OM-UI-P0] ui_actions 通用交叉校验（动作存在性 / 写动作权限 / 入参结构）。"""
    violations = []
    raw_actions = raw.get("ui_actions")
    if not isinstance(raw_actions, dict):
        return violations
    declared = _declared_action_names(raw)
    seeds = set((raw.get("seeds") or {}).get("permissions") or ())
    has_declared_actions = bool(raw.get("actions") or raw.get("action_runtime"))
    for action_id, config in raw_actions.items():
        loc = "ui_actions.%s" % action_id
        if not isinstance(config, dict):
            violations.append((loc, "ui_actions 项必须是对象"))
            continue
        if "params" in config and "input_fields" in config:
            violations.append((loc, "params 仅为兼容别名，不得与 input_fields 并存"))
        if "input_fields" in config:
            violations.extend(_validate_input_fields(
                loc + ".input_fields", config.get("input_fields"),
                require_select_source=True))
        elif "params" in config:
            violations.extend(_validate_input_fields(
                loc + ".params", config.get("params")))
        if "confirm_message" in config and not isinstance(config.get("confirm_message"), str):
            violations.append((loc, "confirm_message 必须是字符串"))
        action_name = config.get("action")
        if action_name:
            if not isinstance(action_name, str) or not action_name.strip():
                violations.append((loc, "action 必须是非空字符串"))
            elif has_declared_actions and action_name not in declared:
                violations.append(
                    (loc, "action %r 未在对象 actions/action_runtime 中声明" % action_name))
        if action_name and not str(config.get("permission") or "").strip():
            violations.append((loc, "业务动作必须声明 permission"))
        permission = str(config.get("permission") or "").strip()
        if permission and seeds and permission not in seeds:
            # 平台既有权限（如 org:read/org:create 等）可能不在对象 seeds 中；
            # 仅当对象显式声明 seeds.permissions 且动作来自 action_runtime 时强校验。
            runtime_permissions = {
                str((r or {}).get("permission") or "")
                for r in (raw.get("action_runtime") or ())
                if isinstance(r, dict) and r.get("action_ref") == action_name
            }
            if runtime_permissions and permission not in runtime_permissions:
                violations.append(
                    (loc, "permission %r 未在 action_runtime/seeds 中登记" % permission))
    return violations


def validate_docs(docs=None, schema=None) -> dict:
    """校验 schema 文档集合，返回分类违规与扫描统计。

    返回 ``{"schema", "widget", "field", "scanned"}``：
    每个违规为 ``(文件标签, 定位, 说明)``，``scanned`` 为含 ui_view_config 的文件数。
    """
    schema = schema or load_schema()
    validator = Draft202012Validator(schema)
    allowed_widgets = widget_vocabulary(schema)
    aspect_index = _aspect_field_index()

    schema_violations = []
    widget_violations = []
    field_violations = []
    contract_violations = []
    scanned = 0
    raw_docs = list(_iter_raw_docs(docs))

    for label, raw in raw_docs:
        if not isinstance(raw, dict):
            continue

        for field in raw.get("fields") or ():
            if not isinstance(field, dict):
                continue
            ui = field.get("ui")
            if not isinstance(ui, dict):
                continue
            widget = ui.get("widget")
            if widget in (None, ""):
                continue
            if widget not in allowed_widgets:
                widget_violations.append(
                    (label, "fields.%s.ui.widget" % field.get("id"),
                     "非法 widget %r，允许值：%s"
                     % (widget, "/".join(sorted(allowed_widgets)))))

        cfg = raw.get("ui_view_config")
        if not isinstance(cfg, dict):
            continue
        scanned += 1

        for error in validator.iter_errors(cfg):
            schema_violations.append(
                (label, "/".join(str(part) for part in error.absolute_path),
                 error.message))

        field_ids = _field_ids(raw, aspect_index)
        for where, field_id in refs_from_config(cfg):
            if field_id.startswith("_"):
                continue
            if field_id not in field_ids:
                field_violations.append(
                    (label, where, "字段 %r 不存在于实体 schema" % field_id))

        # [OM-UI-P0] 新契约通用校验（未声明新键的对象零新增报错）
        for where, message in (
            _validate_hub(cfg)
            + _validate_list_data_source(cfg)
            + _validate_detail_sections(cfg)
            + _validate_ui_actions(raw, cfg)
        ):
            contract_violations.append((label, where, message))

    # [OMC-M2 2026-12-22] 组织域生命周期/废弃/兼容投影 UI 语义校验
    contract_violations.extend(validate_org_ui_semantics(raw_docs))

    return {
        "schema": schema_violations,
        "widget": widget_violations,
        "field": field_violations,
        "contract": contract_violations,
        "scanned": scanned,
    }


def validate_readonly_forms(docs=None):
    """MG-06：#3 只读字段不得作为可编辑表单入口（semantics.readonly_always）。"""
    violations = []
    for label, raw in _iter_raw_docs(docs):
        if not isinstance(raw, dict):
            continue
        readonly = set()
        for field in raw.get("fields") or ():
            if not isinstance(field, dict):
                continue
            semantics = field.get("semantics") or {}
            ui = field.get("ui") or {}
            if semantics.get("readonly_always") is True or ui.get("editable") is False:
                readonly.add(str(field.get("id") or ""))
        cfg = raw.get("ui_view_config")
        form = cfg.get("form") if isinstance(cfg, dict) else None
        if not isinstance(form, dict):
            continue
        for s_index, section in enumerate(form.get("sections") or ()):
            if not isinstance(section, dict):
                continue
            for c_index, col in enumerate(section.get("columns") or ()):
                if isinstance(col, str):
                    field_id, read_only = col, False
                elif isinstance(col, dict):
                    field_id = col.get("field") or col.get("id")
                    read_only = bool(col.get("readonly") or col.get("disabled"))
                else:
                    continue
                if isinstance(field_id, str) and field_id in readonly and not read_only:
                    violations.append((
                        label,
                        "form.sections[%d].columns[%d]" % (s_index, c_index),
                        "只读字段 %r 出现在可编辑表单列（缺 readonly=true）" % field_id,
                    ))
    return violations


#: [OMC-M2 2026-12-22] 组织域生命周期对象只读状态
FROZEN_LIFECYCLES = frozenset({"legacy_readonly", "frozen", "retired"})
#: 组织域 schema 文件标签（与 metadata_model_lint 作用域一致）
_ORG_DOMAIN_LABELS = ("employee.yaml",)


def _is_org_domain_label(label) -> bool:
    name = Path(str(label or "")).name
    return name.startswith("org") or name in _ORG_DOMAIN_LABELS


def _iter_form_columns(cfg: dict):
    """展开 form.columns（支持 field/id 与 fields 列表两种形态）。"""
    form = cfg.get("form")
    if not isinstance(form, dict):
        return
    for s_index, section in enumerate(form.get("sections") or ()):
        if not isinstance(section, dict):
            continue
        for c_index, col in enumerate(section.get("columns") or ()):
            where = "form.sections[%d].columns[%d]" % (s_index, c_index)
            items = []
            if isinstance(col, str):
                items.append((col, False))
            elif isinstance(col, dict):
                col_readonly = bool(col.get("readonly") or col.get("disabled"))
                field_id = col.get("field") or col.get("id")
                if isinstance(field_id, str):
                    items.append((field_id, col_readonly))
                if isinstance(col.get("fields"), list):
                    for item in col["fields"]:
                        if isinstance(item, str):
                            items.append((item, col_readonly))
                        elif isinstance(item, dict):
                            sub_id = item.get("field") or item.get("id")
                            if isinstance(sub_id, str):
                                items.append((sub_id, col_readonly or bool(
                                    item.get("readonly") or item.get("disabled"))))
            yield where, items


def _collect_readonly_bindings(node) -> set:
    """递归收集条件只读绑定（runtime_config.readonly_bindings[*].field）。"""
    found = set()
    if isinstance(node, dict):
        bindings = node.get("readonly_bindings")
        if isinstance(bindings, list):
            for item in bindings:
                if isinstance(item, dict):
                    field_id = item.get("field") or item.get("id") or item.get("target")
                    if isinstance(field_id, str) and field_id:
                        found.add(field_id)
                elif isinstance(item, str) and item:
                    found.add(item)
        for value in node.values():
            found |= _collect_readonly_bindings(value)
    elif isinstance(node, list):
        for value in node:
            found |= _collect_readonly_bindings(value)
    return found


def validate_org_ui_semantics(docs=None):
    """[OMC-M2 2026-12-22] L-M7：生命周期/废弃/兼容投影的 UI 语义。

    仅作用于组织域 schema（``org*.yaml`` / ``employee.yaml``）：
    - deprecated 字段 / projection_source 字段不得出现在可编辑表单列
      （允许列级 readonly/disabled 或 ``readonly_bindings`` 条件只读绑定）；
    - lifecycle 为 legacy_readonly/frozen/retired 的对象字段只读；
    - semantic_role=legacy_compat 的兼容投影不得作为 list 筛选/检索/排序主维度。
    """
    violations = []
    for label, raw in _iter_raw_docs(docs):
        if not isinstance(raw, dict) or not _is_org_domain_label(label):
            continue
        fields = {}
        for field in raw.get("fields") or ():
            if isinstance(field, dict) and field.get("id"):
                fields[str(field["id"])] = field
        lifecycle = raw.get("lifecycle")
        lifecycle_status = ""
        if isinstance(lifecycle, dict):
            lifecycle_status = str(lifecycle.get("status") or "")
        object_frozen = lifecycle_status in FROZEN_LIFECYCLES
        cfg = raw.get("ui_view_config")
        cfg = cfg if isinstance(cfg, dict) else {}
        conditional = _collect_readonly_bindings(cfg)

        def _locked_reason(field_id: str):
            if object_frozen:
                return "对象 lifecycle=%s，字段 %r 只读，不得出现在可编辑表单列" % (
                    lifecycle_status, field_id)
            field = fields.get(field_id)
            if not field:
                return None
            if field.get("deprecated") is True or field.get("projection_source"):
                if field_id in conditional:
                    return None
                return "废弃/投影字段 %r 不得出现在可编辑表单列" % field_id
            return None

        for where, items in _iter_form_columns(cfg):
            for field_id, col_readonly in items:
                if col_readonly or not isinstance(field_id, str):
                    continue
                reason = _locked_reason(field_id)
                if reason:
                    violations.append((
                        label, where,
                        reason + "（需 readonly=true 或条件只读绑定）"))

        lst = cfg.get("list") if isinstance(cfg.get("list"), dict) else {}
        compat = {
            field_id for field_id, field in fields.items()
            if field.get("semantic_role") == "legacy_compat"
        }
        if not compat or not lst:
            continue

        def _check_ref(where: str, field_id):
            if isinstance(field_id, str) and field_id in compat:
                violations.append((
                    label, where,
                    "兼容投影字段 %r 不得作为筛选/检索/排序主维度" % field_id))

        for item in lst.get("filters") or ():
            if isinstance(item, str):
                _check_ref("list.filters", item)
            elif isinstance(item, dict):
                _check_ref("list.filters", item.get("field") or item.get("id"))
                for sub in item.get("fields") or ():
                    if isinstance(sub, str):
                        _check_ref("list.filters", sub)
                    elif isinstance(sub, dict):
                        _check_ref("list.filters", sub.get("field") or sub.get("id"))
        for field_id in lst.get("searchFields") or ():
            if isinstance(field_id, str):
                _check_ref("list.searchFields", field_id)
        sort_cfg = lst.get("defaultSort")
        if isinstance(sort_cfg, dict):
            _check_ref("list.defaultSort", sort_cfg.get("field"))
        elif isinstance(sort_cfg, str):
            _check_ref("list.defaultSort", sort_cfg)
        data_source = lst.get("data_source")
        if isinstance(data_source, dict) and isinstance(data_source.get("params_map"), dict):
            for key, value in data_source["params_map"].items():
                _check_ref("list.data_source.params_map", key)
                _check_ref("list.data_source.params_map", value)
        for col in lst.get("columns") or ():
            if isinstance(col, dict) and col.get("filterable") is True:
                _check_ref("list.columns", col.get("field"))
    return violations


def main() -> int:
    result = validate_docs()
    total = (len(result["schema"]) + len(result["widget"])
             + len(result["field"]) + len(result.get("contract") or []))
    print("ui_view_config files: %d" % result["scanned"])
    print("schema errors: %d" % len(result["schema"]))
    for item in result["schema"][:50]:
        print("  S %s" % (item,))
    print("widget errors: %d" % len(result["widget"]))
    for item in result["widget"][:50]:
        print("  W %s" % (item,))
    print("field-ref errors: %d" % len(result["field"]))
    for item in result["field"][:50]:
        print("  F %s" % (item,))
    print("contract errors: %d" % len(result.get("contract") or []))
    for item in (result.get("contract") or [])[:50]:
        print("  C %s" % (item,))
    if total:
        print("FAIL: %d violation(s)" % total)
        return 1
    print("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())