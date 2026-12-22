# -*- coding: utf-8 -*-
"""单据流映射码表存储（M4：`lookup_ref` 钩子的数据源；L25 S3 租户元数据化）。

依据:
  docs/specs/spec-integration-module-2026-11-15.md §5.2
  docs/specs/spec-doc-flow-metadata-platform-2026-12-22.md §4.4

口径:
  · 码表是配置对象（与 doc_flow_rule 同库），不是事实流水；
  · tenant_id=0 为平台默认，tenant_id>0 为租户覆盖/屏蔽；
  · 解析优先级：同 source_value 租户行 > 平台行；租户行 is_active=0 表示屏蔽平台值；
  · schema owner：meta/schemas/doc_flow_lookup.yaml。
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from meta.core.coercion import now_iso

logger = logging.getLogger(__name__)

#: 码表物理表名
LOOKUP_TABLE = "doc_flow_lookup"

LOOKUP_TABLE_DDL = """
CREATE TABLE IF NOT EXISTS doc_flow_lookup (
    tenant_id    INTEGER NOT NULL DEFAULT 0,
    lookup_code  TEXT NOT NULL,
    source_value TEXT NOT NULL,
    target_value TEXT,
    description  TEXT NOT NULL DEFAULT '',
    is_active    INTEGER NOT NULL DEFAULT 1,
    created_at   TEXT,
    updated_at   TEXT,
    PRIMARY KEY (tenant_id, lookup_code, source_value)
)
"""

LOOKUP_TABLE_INDEX_DDL = (
    "CREATE INDEX IF NOT EXISTS idx_doc_flow_lookup_tenant_code "
    "ON doc_flow_lookup(tenant_id, lookup_code)"
)


def ensure_doc_flow_lookup_table(platform_ds) -> None:
    """幂等建表/补索引（平台库；旧库启动时自动补齐）。"""
    platform_ds.execute(LOOKUP_TABLE_DDL)
    try:
        platform_ds.execute(
            "ALTER TABLE doc_flow_lookup ADD COLUMN tenant_id INTEGER NOT NULL DEFAULT 0")
    except Exception:  # noqa: BLE001 - 列已存在/表由 schema 同步建好
        pass
    platform_ds.execute(LOOKUP_TABLE_INDEX_DDL)


def _text(value) -> str:
    return "" if value is None else str(value)


def _current_tenant(tenant_id: Optional[int]) -> int:
    if tenant_id is not None:
        try:
            return int(tenant_id)
        except (TypeError, ValueError):
            return 0
    try:
        from meta.core.tenant_context import current_tenant_id
        return int(current_tenant_id() or 0)
    except Exception:  # noqa: BLE001
        return 0


def resolve_lookup(platform_ds, lookup_code: str, source_value,
                   tenant_id: Optional[int] = None) -> "str | None":
    """按 ``(lookup_code, source_value)`` 取目标值（租户覆盖优先，可屏蔽平台值）。"""
    if not lookup_code:
        return None
    tid = _current_tenant(tenant_id)
    rows = platform_ds.execute(
        "SELECT target_value, is_active, tenant_id FROM " + LOOKUP_TABLE +
        " WHERE lookup_code = ? AND source_value = ? AND tenant_id IN (0, ?)"
        " ORDER BY tenant_id DESC",
        (str(lookup_code), _text(source_value), tid),
    ).fetchall()
    if not rows:
        return None
    target, active, row_tenant = rows[0]
    if int(active or 0) != 1:
        # 租户行 is_active=0 表示屏蔽平台值；平台行停用同样返回 None
        return None
    assert int(row_tenant or 0) in (0, tid)
    return _text(target)


def load_lookup_map(platform_ds, lookup_code: str,
                    tenant_id: Optional[int] = None) -> dict:
    """整表载入某码表生效映射（平台底表 + 租户覆盖/屏蔽）。"""
    tid = _current_tenant(tenant_id)
    rows = platform_ds.execute(
        "SELECT source_value, target_value, is_active, tenant_id FROM " + LOOKUP_TABLE +
        " WHERE lookup_code = ? AND tenant_id IN (0, ?)"
        " ORDER BY tenant_id ASC",
        (str(lookup_code), tid),
    ).fetchall()
    mapping: Dict[str, str] = {}
    for src, tgt, active, _row_tenant in rows:
        key = _text(src)
        if int(active or 0) == 1:
            mapping[key] = _text(tgt)
        else:
            mapping.pop(key, None)
    return mapping


def get_lookup_map(platform_ds, lookup_code: str,
                   tenant_id: Optional[int] = None) -> dict:
    """规格 §4.4 命名：取某租户生效码表映射（等价于 load_lookup_map）。"""
    return load_lookup_map(platform_ds, lookup_code, tenant_id=tenant_id)


def replace_lookup_code(platform_ds, lookup_code: str, rows,
                        tenant_id: int = 0) -> int:
    """整表替换某租户下某 lookup_code 的码表行（先删该作用域旧行再 upsert）。"""
    code = _text(lookup_code).strip()
    if not code:
        raise ValueError("lookup_code 不能为空")
    tid = int(tenant_id)
    platform_ds.execute(
        "DELETE FROM " + LOOKUP_TABLE +
        " WHERE tenant_id = ? AND lookup_code = ?",
        (tid, code),
    )
    normalized = []
    for row in rows or []:
        item = dict(row)
        item["lookup_code"] = code
        item["tenant_id"] = tid
        normalized.append(item)
    return upsert_lookup_values(platform_ds, normalized, tenant_id=tid)


def _active_flag(value) -> int:
    if value is None:
        return 1
    if isinstance(value, str):
        return 1 if value.strip().lower() in ("1", "true", "yes") else 0
    return 1 if bool(value) else 0


def upsert_lookup_values(platform_ds, rows, tenant_id: int = 0) -> int:
    """批量写码表（幂等 upsert），默认写平台行；可传 row.tenant_id 覆盖租户。

    rows: ``[{"lookup_code": ..., "source_value": ..., "target_value": ...,
              "description": ..., "is_active": 1, "tenant_id": 0}, ...]``
    """
    now = now_iso()
    sql = (
        "INSERT INTO " + LOOKUP_TABLE +
        " (tenant_id, lookup_code, source_value, target_value, description,"
        "  is_active, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
        " ON CONFLICT(tenant_id, lookup_code, source_value) DO UPDATE SET"
        "   target_value = excluded.target_value,"
        "   description = excluded.description,"
        "   is_active = excluded.is_active,"
        "   updated_at = excluded.updated_at"
    )
    count = 0
    for row in rows or []:
        code = _text(row.get("lookup_code"))
        src = _text(row.get("source_value"))
        if not code or not src:
            raise ValueError("lookup_code / source_value 不能为空")
        row_tenant = row.get("tenant_id")
        tid = int(tenant_id if row_tenant is None else row_tenant)
        platform_ds.execute(sql, (
            tid, code, src, _text(row.get("target_value")),
            _text(row.get("description")), _active_flag(row.get("is_active")),
            now, now,
        ))
        count += 1
    return count


def list_lookup_values(platform_ds, lookup_code: "str | None" = None,
                       tenant_id: Optional[int] = None) -> list:
    """列码表行（可按 lookup_code / tenant_id 过滤），按租户 + code + source 排序。"""
    sql = (
        "SELECT tenant_id, lookup_code, source_value, target_value, description, is_active"
        " FROM " + LOOKUP_TABLE
    )
    clauses: List[str] = []
    params: List[Any] = []
    if lookup_code:
        clauses.append("lookup_code = ?")
        params.append(str(lookup_code))
    if tenant_id is not None:
        clauses.append("tenant_id = ?")
        params.append(int(tenant_id))
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY tenant_id, lookup_code, source_value"
    cursor = platform_ds.execute(sql, tuple(params))
    columns = [d[0] for d in (cursor.description or [])]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def list_lookup_codes(platform_ds, tenant_id: Optional[int] = None) -> List[str]:
    """列码表编码；给定 tenant_id 时仅返回平台 + 该租户可见的编码。"""
    if tenant_id is None:
        rows = platform_ds.execute(
            "SELECT DISTINCT lookup_code FROM " + LOOKUP_TABLE +
            " ORDER BY lookup_code"
        ).fetchall()
    else:
        tid = _current_tenant(tenant_id)
        rows = platform_ds.execute(
            "SELECT DISTINCT lookup_code FROM " + LOOKUP_TABLE +
            " WHERE tenant_id IN (0, ?) ORDER BY lookup_code",
            (tid,),
        ).fetchall()
    return [str(row[0]) for row in rows if row and row[0] is not None]
