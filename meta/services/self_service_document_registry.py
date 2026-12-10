# -*- coding: utf-8 -*-
"""[HCM 自助门户 P1-K17] 已签发文档注册表适配器（person_documents）。

接线: ``public_verify_api`` → ``document_verification_service.verify``
     → ``PersonDocumentRegistry.find_by_verify_code`` → ``person_documents``

公开核验入口没有租户上下文，且 ``verify_code`` 的唯一位于
``(tenant_id, verify_code)``，因此查询必须跨租户：在 ``system_scope``
中按 ``verify_code`` 精确匹配（随机 12 位码，碰撞概率可忽略）。
通用层保持零 HCM 依赖；本适配器只由装配期注入。
"""

from typing import Optional

from meta.core.tenant_context import system_scope
from meta.services.document_verification_service import (
    IssuedDocumentRecord,
    configure_registry,
)

_SQL = """
SELECT d.document_type_code,
       t.name AS type_name,
       d.issue_date,
       d.issuing_authority,
       d.status,
       d.expiry_date
FROM person_documents d
LEFT JOIN person_document_types t
       ON t.tenant_id = d.tenant_id AND t.code = d.document_type_code
WHERE d.verify_code = ?
ORDER BY d.id DESC
LIMIT 1
"""


def _text(row, key) -> Optional[str]:
    value = row.get(key)
    return str(value) if value not in (None, '') else None


class PersonDocumentRegistry:
    """按核验码查 ``person_documents`` 最小只读视图。"""

    def find_by_verify_code(
            self, data_source, code: str
    ) -> Optional[IssuedDocumentRecord]:
        with system_scope('hcm:public_document_verify'):
            rows = data_source.query(_SQL, [str(code)])
        if not rows:
            return None
        row = rows[0]
        return IssuedDocumentRecord(
            document_type=_text(row, 'type_name')
            or _text(row, 'document_type_code') or '',
            issue_date=_text(row, 'issue_date') or '',
            issuer=_text(row, 'issuing_authority') or '',
            status=_text(row, 'status') or 'active',
            valid_until=_text(row, 'expiry_date'),
        )


def configure_person_document_registry() -> None:
    """装配期注入真实注册表（app_builder 调用）。"""
    configure_registry(PersonDocumentRegistry())


__all__ = ['PersonDocumentRegistry', 'configure_person_document_registry']