# -*- coding: utf-8 -*-
"""文档类型注册表（P1-K19：类型属性唯一真源）。

依据: docs/specs/spec-hcm-self-service-portal-p1-2026-12-10.md §2.2 / §4.4

口径:
  · 编号前缀 / 有效期 / 模板编码只读 person_document_types，不落目录项、不硬编码。
  · get_document_type 对未注册或 inactive 抛 DocumentTypeUnavailable，不静默兜底。
  · is_self_service=false 的类型不可被自助目录项引用（防止把 HR 内部文书误开给员工）。
"""
from dataclasses import dataclass
from typing import Dict, Optional

from meta.core.tenant_sql_guard import apply_tenant_scope

_TABLE = 'person_document_types'
_COLUMNS = ('code', 'name', 'category', 'number_prefix', 'validity_months',
            'template_code', 'is_self_service', 'status')


class DocumentTypeUnavailable(ValueError):
    """文档类型未注册 / 已停用 / 未开放自助。"""


@dataclass(frozen=True)
class DocumentTypeSpec:
    """文档类型属性快照（字段与 person_document_type.yaml 一一对应）。"""

    code: str
    name: str
    category: str
    number_prefix: str
    validity_months: Optional[int]
    template_code: str
    is_self_service: bool
    status: str


def load_document_types(ds) -> Dict[str, DocumentTypeSpec]:
    """一次性装载全部文档类型（按 code 索引，供请求内复用）。"""
    sql = 'SELECT %s FROM %s ORDER BY id' % (', '.join(_COLUMNS), _TABLE)
    sql, params = apply_tenant_scope(sql, [], _TABLE, data_source=ds)
    specs: Dict[str, DocumentTypeSpec] = {}
    for row in ds.query(sql, list(params)):
        spec = DocumentTypeSpec(
            code=row['code'],
            name=row.get('name') or '',
            category=row.get('category') or '',
            number_prefix=row.get('number_prefix') or '',
            validity_months=row.get('validity_months'),
            template_code=row.get('template_code') or '',
            is_self_service=bool(row.get('is_self_service')),
            status=row.get('status') or '',
        )
        specs[spec.code] = spec
    return specs


def get_document_type(ds, code: str) -> DocumentTypeSpec:
    """按 code 取类型；未注册或非 active 抛错（不静默兜底）。"""
    spec = load_document_types(ds).get(code)
    if spec is None:
        raise DocumentTypeUnavailable('文档类型未注册: %s' % code)
    if spec.status != 'active':
        raise DocumentTypeUnavailable(
            '文档类型未启用: %s (%s)' % (code, spec.status))
    return spec


def is_document_type_usable(ds, code: str) -> bool:
    """注册 + 启用 + 开放自助，三者同时满足才可用于自助目录项。"""
    try:
        spec = get_document_type(ds, code)
    except DocumentTypeUnavailable:
        return False
    return spec.is_self_service