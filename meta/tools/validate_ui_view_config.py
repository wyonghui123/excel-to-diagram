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
    scanned = 0

    for label, raw in _iter_raw_docs(docs):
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

    return {
        "schema": schema_violations,
        "widget": widget_violations,
        "field": field_violations,
        "scanned": scanned,
    }


def main() -> int:
    result = validate_docs()
    total = (len(result["schema"]) + len(result["widget"])
             + len(result["field"]))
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
    if total:
        print("FAIL: %d violation(s)" % total)
        return 1
    print("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())