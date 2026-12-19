# -*- coding: utf-8 -*-
"""属性字典三层来源（origin）与宿主 provenance 的唯一真源（CD-6 / spec §9 决策 6）。

层级优先级（低 → 高）::

    platform  <  extension  <  tenant

- ``platform``：平台默认行（``tenant_id = 0``，全租户可见）；
- ``extension``：扩展包基线物化到目标租户的行，带 ``source_package_code`` /
  ``source_package_version`` provenance；
- ``tenant``：租户覆盖 / 既有租户定义。

同一层内范围解析仍按 ``item_group > object``（具体度由 AttributeScopeService 叠加）。
同租户同 code 允许 baseline 与 override 并存，按本模块层级别解析。

schema 只存编码；枚举集合、优先级与宿主管理字段统一在本模块声明
（spec §13.3 #8：owner 元数据定义、schema 不重复枚举）。
"""

from __future__ import annotations

from typing import Any, Dict, Mapping, Optional, Tuple

ORIGIN_PLATFORM = 'platform'
ORIGIN_EXTENSION = 'extension'
ORIGIN_TENANT = 'tenant'

#: 封闭来源枚举（低 → 高优先级）
ATTRIBUTE_ORIGINS: Tuple[str, ...] = (
    ORIGIN_PLATFORM, ORIGIN_EXTENSION, ORIGIN_TENANT)

#: 租户行默认来源（UI / 通用 CRUD 新建）
DEFAULT_ORIGIN = ORIGIN_TENANT

#: 层级优先级数值（越大越优先）
ORIGIN_RANK: Dict[str, int] = {
    ORIGIN_PLATFORM: 0,
    ORIGIN_EXTENSION: 1,
    ORIGIN_TENANT: 2,
}

#: 由宿主环境维护、不随 Customizing Package 导出的 provenance 字段
PROVENANCE_FIELDS: Tuple[str, ...] = (
    'origin', 'source_package_code', 'source_package_version')


def _tenant_int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def normalize_origin(origin: Any, *, tenant_id: Any = 0) -> str:
    """归一化来源编码：平台行恒为 platform，其余未知值回退 tenant。"""
    if _tenant_int(tenant_id) == 0:
        return ORIGIN_PLATFORM
    raw = str(origin or '').strip()
    return raw if raw in ORIGIN_RANK else DEFAULT_ORIGIN


def effective_origin(row: Optional[Mapping[str, Any]]) -> str:
    """从行（或范围解析联表行）推导生效来源。

    兼容旧测试桩/旧行缺少 origin 列：``tenant_id = 0`` 视为平台层，
    其余缺省按租户层处理。
    """
    if not row:
        return ORIGIN_PLATFORM
    tenant = _tenant_int(row.get('tenant_id'))
    if tenant == 0:
        return ORIGIN_PLATFORM
    raw = ''
    for key in ('origin', 'scope_origin', 'definition_origin', 'd_origin'):
        value = row.get(key)
        if value:
            raw = str(value).strip()
            if raw:
                break
    return normalize_origin(raw, tenant_id=tenant)


def origin_rank(origin: Any, *, tenant_id: Any = None) -> int:
    """来源层级分：platform=0 / extension=1 / tenant=2。"""
    if tenant_id is not None and _tenant_int(tenant_id) == 0:
        return ORIGIN_RANK[ORIGIN_PLATFORM]
    raw = str(origin or '').strip()
    return ORIGIN_RANK.get(raw, ORIGIN_RANK[DEFAULT_ORIGIN])


def row_layer_rank(row: Optional[Mapping[str, Any]]) -> int:
    """行的来源层级分（tenant_id=0 强制平台层）。"""
    if not row:
        return ORIGIN_RANK[ORIGIN_PLATFORM]
    return origin_rank(
        effective_origin(row),
        tenant_id=row.get('tenant_id'))


def baseline_provenance(package_code: Any,
                        package_version: Any) -> Dict[str, str]:
    """扩展包基线物化到目标租户行时的 provenance 字段。"""
    return {
        'origin': ORIGIN_EXTENSION,
        'source_package_code': str(package_code or '').strip(),
        'source_package_version': str(package_version or '').strip(),
    }


def provenance_matches(row: Optional[Mapping[str, Any]],
                       package_code: Any) -> bool:
    """行是否为指定包来源的基线行（仅比较 origin + 包编码）。"""
    if not row:
        return False
    return (str(row.get('origin') or '').strip() == ORIGIN_EXTENSION
            and str(row.get('source_package_code') or '').strip()
            == str(package_code or '').strip())
