"""[平台通用件 M1-03] 关联角色词表：多态关联 `link_role` 的唯一取值集合。

依据: docs/specs/spec-platform-common-capabilities-2026-11-16.md §6.5.4（D-PC-01）
范围:
- `BUSINESS_ROLES` = 附件域存量 6 值（已落库 + YAML UI 选项），**不得删除**
  （删除会让历史行不可解释、下拉项失效）。
- `GENERIC_ROLES` = 平台通用 5 值，供打印产物 / 导出产物 / 证据 / 引用等域复用。
- 写入侧严格校验（非法值 400）；读取侧历史未知值经 `normalize_link_role`
  统一映射 `related`，不阻断展示。
"""

from __future__ import annotations

from typing import Optional, Tuple

#: 业务角色（存量，attachment_link.yaml UI 选项与历史数据依赖）
BUSINESS_ROLES: Tuple[str, ...] = (
    'primary', 'supporting', 'signed', 'invoice_image', 'contract', 'other',
)

#: 平台通用角色（跨域复用）
GENERIC_ROLES: Tuple[str, ...] = (
    'attachment', 'reference', 'evidence', 'generated', 'related',
)

#: 全部合法角色（写入校验口径）
LINK_ROLES: Tuple[str, ...] = BUSINESS_ROLES + GENERIC_ROLES

#: 业务默认值（与 attachment_links.link_role 列默认值一致）
DEFAULT_ROLE = 'supporting'

#: 历史未知值的归一目标
FALLBACK_ROLE = 'related'


class LinkRoleError(ValueError):
    """link_role 不在词表内。"""


def validate_link_role(link_role: Optional[str]) -> str:
    """写入侧校验：非词表值抛 LinkRoleError。"""
    if not link_role or link_role not in LINK_ROLES:
        raise LinkRoleError('非法的 link_role: %s' % (link_role,))
    return link_role


def normalize_link_role(link_role: Optional[str]) -> str:
    """读取侧归一：历史未知值 / 空值映射 FALLBACK_ROLE，不抛异常。"""
    if link_role and link_role in LINK_ROLES:
        return link_role
    return FALLBACK_ROLE
