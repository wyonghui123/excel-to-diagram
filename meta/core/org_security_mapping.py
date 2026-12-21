# -*- coding: utf-8 -*-
"""[OD-P4 2026-12-18] org_unit → security org 映射共享 helper（§2.7 唯一入口）。

映射规则: org_unit.security_org_id 为过渡期唯一映射；缺映射必须显式报告
（ORG_SECURITY_MAPPING_MISSING），禁止静默跳过。
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional

from meta.core.domain_error import DomainError
from meta.core.tenant_sql_guard import tenant_condition

ORG_UNIT_TABLE = 'org_unit'
MISSING_CODE = 'ORG_SECURITY_MAPPING_MISSING'


def _has_table(ds: Any, table: str) -> bool:
    try:
        row = ds.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
            [table]).fetchone()
        return row is not None
    except Exception:  # noqa: BLE001 - 非 sqlite 数据源回退探测
        try:
            ds.execute('SELECT 1 FROM {0} LIMIT 1'.format(table))
            return True
        except Exception:  # noqa: BLE001
            return False


def security_org_ids_for_org_units(ds: Any,
                                   org_unit_ids: Iterable[Any]) -> Dict[int, Optional[int]]:
    """批量返回 {org_unit_id: security_org_id|None}；不存在的 unit 不出现。"""
    ids = []
    for unit_id in org_unit_ids:
        if unit_id is None:
            continue
        try:
            ids.append(int(unit_id))
        except (TypeError, ValueError):
            continue
    ids = sorted(set(ids))
    if not ids or not _has_table(ds, ORG_UNIT_TABLE):
        return {}
    placeholders = ','.join('?' for _ in ids)
    params: List[Any] = list(ids)
    tc, tp = tenant_condition(ORG_UNIT_TABLE, ds)
    sql = 'SELECT id, security_org_id FROM org_unit WHERE id IN ({0})'.format(placeholders)
    if tc:
        sql += ' AND ' + tc
        params.extend(tp)
    result: Dict[int, Optional[int]] = {}
    for row in ds.execute(sql, params).fetchall():
        result[int(row[0])] = None if row[1] is None else int(row[1])
    return result


def unmapped_org_units(ds: Any, org_unit_ids: Iterable[Any]) -> List[int]:
    """返回缺 security_org_id 映射的人事组织 ID（有序）。"""
    mapping = security_org_ids_for_org_units(ds, org_unit_ids)
    return sorted(uid for uid, org_id in mapping.items() if org_id is None)


def assert_security_mappings(ds: Any, org_unit_ids: Iterable[Any]) -> Dict[int, int]:
    """校验映射齐全；缺失抛 DomainError(ORG_SECURITY_MAPPING_MISSING, 422)。"""
    mapping = security_org_ids_for_org_units(ds, org_unit_ids)
    missing = sorted(uid for uid, org_id in mapping.items() if org_id is None)
    if missing:
        raise DomainError(
            MISSING_CODE,
            '人事组织缺少 security_org_id 映射: %s' % ', '.join(str(x) for x in missing),
            422)
    return {uid: org_id for uid, org_id in mapping.items() if org_id is not None}
