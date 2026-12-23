# -*- coding: utf-8 -*-
"""单据流规则版本存储（doc_flow_rule_revision 读写 owner，L25 S4）。

只负责 DML（不持有 DDL；建表归 meta/schemas/doc_flow_rule_revision.yaml +
v673 迁移）。租户隔离：所有查询都带 tenant_id 等值条件。
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from meta.core.coercion import now_iso

REVISION_TABLE = 'doc_flow_rule_revision'

REVISION_COLUMNS = (
    'id', 'tenant_id', 'rule_id', 'version_no', 'status', 'snapshot_json',
    'change_summary', 'created_by', 'created_at', 'published_by',
    'published_at', 'based_on_version',
)


def _row_to_dict(row, columns=REVISION_COLUMNS) -> Dict[str, Any]:
    item = dict(zip(columns, row))
    item['version_no'] = int(item.get('version_no') or 0)
    item['tenant_id'] = int(item.get('tenant_id') or 0)
    raw = item.get('snapshot_json')
    if isinstance(raw, str):
        try:
            item['snapshot'] = json.loads(raw) if raw else {}
        except (TypeError, ValueError):
            item['snapshot'] = {}
    elif isinstance(raw, dict):
        item['snapshot'] = raw
    else:
        item['snapshot'] = {}
    item.pop('snapshot_json', None)
    return item


def list_revisions(data_source, rule_id: str, tenant_id: int = 0,
                   *, status: Optional[str] = None) -> List[Dict[str, Any]]:
    sql = (
        "SELECT " + ', '.join(REVISION_COLUMNS) + " FROM " + REVISION_TABLE +
        " WHERE tenant_id = ? AND rule_id = ?"
    )
    params: List[Any] = [int(tenant_id), str(rule_id)]
    if status:
        sql += " AND status = ?"
        params.append(str(status))
    sql += " ORDER BY version_no DESC"
    rows = data_source.execute(sql, tuple(params)).fetchall()
    return [_row_to_dict(row) for row in rows]


def get_revision(data_source, rule_id: str, version_no: int,
                 tenant_id: int = 0) -> Optional[Dict[str, Any]]:
    rows = data_source.execute(
        "SELECT " + ', '.join(REVISION_COLUMNS) + " FROM " + REVISION_TABLE +
        " WHERE tenant_id = ? AND rule_id = ? AND version_no = ? LIMIT 1",
        (int(tenant_id), str(rule_id), int(version_no)),
    ).fetchall()
    return _row_to_dict(rows[0]) if rows else None


def latest_revision(data_source, rule_id: str, tenant_id: int = 0,
                    *, status: Optional[str] = None) -> Optional[Dict[str, Any]]:
    revisions = list_revisions(data_source, rule_id, tenant_id, status=status)
    return revisions[0] if revisions else None


def max_version_no(data_source, rule_id: str, tenant_id: int = 0) -> int:
    rows = data_source.execute(
        "SELECT COALESCE(MAX(version_no), 0) FROM " + REVISION_TABLE +
        " WHERE tenant_id = ? AND rule_id = ?",
        (int(tenant_id), str(rule_id)),
    ).fetchall()
    return int(rows[0][0] or 0) if rows else 0


def next_version_no(data_source, rule_id: str, tenant_id: int = 0) -> int:
    return max_version_no(data_source, rule_id, tenant_id) + 1


def insert_revision(data_source, *, tenant_id: int, rule_id: str,
                    version_no: int, status: str, snapshot: Dict[str, Any],
                    change_summary: str = '', created_by: str = '',
                    published_by: Optional[str] = None,
                    published_at: Optional[str] = None,
                    based_on_version: Optional[int] = None,
                    created_at: Optional[str] = None) -> int:
    now = created_at or now_iso()
    cursor = data_source.execute(
        "INSERT INTO " + REVISION_TABLE +
        " (tenant_id, rule_id, version_no, status, snapshot_json, "
        "  change_summary, created_by, created_at, published_by, "
        "  published_at, based_on_version) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            int(tenant_id), str(rule_id), int(version_no), str(status),
            json.dumps(snapshot or {}, ensure_ascii=False, sort_keys=True),
            change_summary or None, created_by or None, now,
            published_by or None, published_at,
            int(based_on_version) if based_on_version is not None else None,
        ),
    )
    return int(getattr(cursor, 'lastrowid', 0) or 0)


def update_revision_draft(data_source, revision_id: int, *,
                          snapshot: Dict[str, Any],
                          change_summary: Optional[str] = None,
                          based_on_version: Optional[int] = None) -> None:
    data_source.execute(
        "UPDATE " + REVISION_TABLE +
        " SET snapshot_json = ?, change_summary = ?, based_on_version = ? "
        "WHERE id = ?",
        (
            json.dumps(snapshot or {}, ensure_ascii=False, sort_keys=True),
            change_summary,
            int(based_on_version) if based_on_version is not None else None,
            int(revision_id),
        ),
    )


def mark_published(data_source, revision_id: int, *,
                   published_by: str = '',
                   published_at: Optional[str] = None) -> None:
    data_source.execute(
        "UPDATE " + REVISION_TABLE +
        " SET status = 'published', published_by = ?, published_at = ? "
        "WHERE id = ?",
        (published_by or None, published_at or now_iso(), int(revision_id)),
    )


def archive_published_except(data_source, tenant_id: int, rule_id: str,
                             keep_revision_id: int) -> None:
    data_source.execute(
        "UPDATE " + REVISION_TABLE +
        " SET status = 'archived' WHERE tenant_id = ? AND rule_id = ? "
        "AND status = 'published' AND id != ?",
        (int(tenant_id), str(rule_id), int(keep_revision_id)),
    )
