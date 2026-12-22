# -*- coding: utf-8 -*-
"""[L25 S7-02] 文档类型 / 行类型运行期解析（元数据优先，不硬编码单一字段名）。

解析顺序：
  1. 字段 semantics.data_category 标注（doc_type/document_type、line_type/line_category）
  2. BO 字段命名约定（doc_type/order_type、line_type/line_type_id）
空规则值表示不限制/不设默认（兼容旧规则）。
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, Optional

_DOC_CATEGORIES = ('doc_type', 'document_type')
_LINE_CATEGORIES = ('line_type', 'line_category')
_DOC_IDS = ('doc_type', 'order_type')
_LINE_IDS = ('line_type', 'line_type_id')


def _category(field_obj: Any) -> str:
    semantics = getattr(field_obj, 'semantics', None)
    if semantics is None:
        return ''
    for attr in ('data_category', 'category', 'semantic_type'):
        value = str(getattr(semantics, attr, '') or '').strip().lower()
        if value:
            return value
    return ''


def _persistent_fields(obj: Any) -> Iterable[Any]:
    getter = getattr(obj, 'get_persistent_fields', None)
    if callable(getter):
        return getter()
    return getattr(obj, 'fields', []) or []


def resolve_type_field(obj: Any, kind: str) -> Optional[Any]:
    """解析 BO 的文档类型(kind='doc')/行类型(kind='line')字段。"""
    if obj is None:
        return None
    categories = _DOC_CATEGORIES if kind == 'doc' else _LINE_CATEGORIES
    ids = _DOC_IDS if kind == 'doc' else _LINE_IDS
    fields = list(_persistent_fields(obj))
    for field_obj in fields:
        if _category(field_obj) in categories:
            return field_obj
    for field_obj in fields:
        if str(getattr(field_obj, 'id', '')) in ids:
            return field_obj
    return None


def resolve_type_field_by_meta(fields_meta: Optional[Dict[str, Any]],
                               kind: str) -> Optional[str]:
    """按 schema 元数据字段表解析类型字段 id（校验期用）。"""
    if not fields_meta:
        return None
    categories = _DOC_CATEGORIES if kind == 'doc' else _LINE_CATEGORIES
    ids = _DOC_IDS if kind == 'doc' else _LINE_IDS
    for fid, raw in fields_meta.items():
        raw = raw or {}
        sem = raw.get('semantics') or {}
        category = str(sem.get('data_category') or sem.get('category')
                       or '').strip().lower()
        if category in categories:
            return str(fid)
    for fid in ids:
        if fid in fields_meta:
            return fid
    return None


def _blank(value: Any) -> bool:
    return value is None or str(value).strip() == ''


def source_type_error(rule: Dict[str, Any], source_obj: Any,
                      source_vals: Dict[str, Any]) -> Optional[str]:
    """返回来源类型不匹配的错误说明；None=通过/未限制。"""
    checks = (
        ('source_doc_type', 'doc', '来源单据类型'),
        ('source_line_type', 'line', '来源行类型'),
    )
    for rule_key, kind, label in checks:
        expected = str(rule.get(rule_key) or '').strip()
        if not expected:
            continue
        field_obj = resolve_type_field(source_obj, kind)
        if field_obj is None:
            return ('规则声明 %s=%r，但源 BO %s 未声明类型字段'
                    % (rule_key, expected, getattr(source_obj, 'id', '')))
        actual = source_vals.get(field_obj.id)
        if str(actual if actual is not None else '').strip() != expected:
            return ('%s不匹配: 规则 %s=%r，源行实际=%r'
                    % (label, rule_key, expected, actual))
    return None


def apply_target_type_defaults(rule: Dict[str, Any], target_obj: Any,
                               row_data: Dict[str, Any]) -> Dict[str, Any]:
    """目标类型作为默认值写入 row_data（db_column 键）；已有值不覆盖。"""
    applied: Dict[str, Any] = {}
    checks = (
        ('target_doc_type', 'doc'),
        ('target_line_type', 'line'),
    )
    for rule_key, kind in checks:
        value = str(rule.get(rule_key) or '').strip()
        if not value:
            continue
        field_obj = resolve_type_field(target_obj, kind)
        if field_obj is None:
            continue
        col = field_obj.db_column
        # 规则显式声明的目标类型优先于 *_id 自动直拷（类型映射为目标单据确定类型）
        if row_data.get(col) != value:
            row_data[col] = value
            applied[field_obj.id] = value
    return applied
