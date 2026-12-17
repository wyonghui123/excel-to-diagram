# -*- coding: utf-8 -*-
"""资源技能持有适配层（方案 A：人员技能单真源）。

依据: docs/specs/spec-hcm-skills-capability-2026-12-17.md §3.3 / §6.8
口径:
  · 人员类资源（resource_kind ∈ {person, external} 且可解析到 person party）
    技能持有只读 `person_skills`；
  · 非人员资源（machine/vehicle/tool/facility/site）继续读 `resource_capabilities`；
  · 人员类资源解析不到 party 时回退读 `resource_capabilities`（兼容回填前数据）。
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, Dict, Iterable, List, Optional

from meta.core.tenant_sql_guard import apply_tenant_scope
from meta.services.resource_matching_service import _fetch_all, _fetch_one

PERSON_LIKE_KINDS = ('person', 'external')
NON_PERSON_KINDS = ('machine', 'vehicle', 'tool', 'facility', 'site')


def _as_of_text(as_of: Any) -> str:
    if as_of is None:
        return date.today().isoformat()
    if isinstance(as_of, datetime):
        return as_of.date().isoformat()
    if isinstance(as_of, date):
        return as_of.isoformat()
    text = str(as_of).strip()
    return text[:10] if text else date.today().isoformat()


def _has_table(conn, table: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name = ?",
        [table]).fetchone()
    return bool(row)


def _resource_column_exprs(conn) -> List[str]:
    """按实际存在的列构造 resources 投影（兼容最小测试夹具）。"""
    try:
        existing = {row[1] for row in conn.execute('PRAGMA table_info(resources)')}
    except Exception:  # noqa: BLE001
        existing = set()
    wanted = [
        ('id', 'id'), ('code', 'code'), ('name', 'name'),
        ('resource_kind', 'resource_kind'), ('person_ref', 'person_ref'),
        ('party_id', 'party_id'), ('external_worker_id', 'external_worker_id'),
        ('is_active', 'is_active'), ('valid_from', 'valid_from'),
        ('valid_to', 'valid_to'),
    ]
    return [('%s AS %s' % (col, alias)) if col in existing else ('NULL AS %s' % alias)
            for col, alias in wanted]


def load_resource(conn, resource_id: int) -> Optional[Dict[str, Any]]:
    exprs = _resource_column_exprs(conn)
    sql, params = apply_tenant_scope(
        'SELECT %s FROM resources WHERE id = ?' % ', '.join(exprs),
        [int(resource_id)], 'resources', data_source=conn)
    return _fetch_one(conn, sql, params)


def _is_person_party(conn, party_id: int) -> bool:
    if not _has_table(conn, 'parties'):
        return True
    sql, params = apply_tenant_scope(
        'SELECT party_type FROM parties WHERE id = ?',
        [int(party_id)], 'parties', data_source=conn)
    row = _fetch_one(conn, sql, params)
    if row is None:
        return False
    return str(row.get('party_type') or '').lower() == 'person'


def resolve_holder_party(conn, resource: Dict[str, Any]) -> Optional[int]:
    """资源 → 持有人 party（person_ref → person_profiles.party_id；external → party_id）。"""
    kind = str(resource.get('resource_kind') or 'person').strip().lower()
    if kind == 'person':
        person_ref = resource.get('person_ref')
        if person_ref not in (None, ''):
            if not _has_table(conn, 'person_profiles'):
                return None
            sql, params = apply_tenant_scope(
                'SELECT party_id FROM person_profiles WHERE id = ?',
                [int(person_ref)], 'person_profiles', data_source=conn)
            row = _fetch_one(conn, sql, params)
            if row and row.get('party_id') is not None:
                party_id = int(row['party_id'])
                return party_id if _is_person_party(conn, party_id) else None
        party_id = resource.get('party_id')
        if party_id not in (None, ''):
            party_id = int(party_id)
            return party_id if _is_person_party(conn, party_id) else None
        return None
    if kind == 'external':
        party_id = resource.get('party_id')
        if party_id in (None, ''):
            return None
        party_id = int(party_id)
        return party_id if _is_person_party(conn, party_id) else None
    return None


def _person_holdings(conn, holder_party_id: int,
                     as_of_text: str) -> List[Dict[str, Any]]:
    if not _has_table(conn, 'person_skills'):
        return []
    sql, params = apply_tenant_scope(
        "SELECT skill_id, level, acquired_date, expiry_date, status, "
        "verification_status, evidence_ref FROM person_skills "
        "WHERE holder_party_id = ? AND status NOT IN ('revoked', 'suspended') "
        "AND (expiry_date IS NULL OR expiry_date = '' "
        "OR substr(expiry_date, 1, 10) >= ?)",
        [int(holder_party_id), as_of_text], 'person_skills', data_source=conn)
    rows = _fetch_all(conn, sql, params)
    best: Dict[int, Dict[str, Any]] = {}
    for row in rows:
        sid = int(row['skill_id'])
        level = int(row.get('level') or 0)
        expiry = str(row.get('expiry_date') or '')[:10]
        current = best.get(sid)
        if current is None or level > current['level'] or (
                level == current['level'] and expiry > current['_expiry']):
            best[sid] = {
                'skill_id': sid,
                'level': level,
                'valid_from': str(row.get('acquired_date') or '')[:10] or None,
                'valid_to': expiry or None,
                'source': 'person_skill',
                'verification_status': row.get('verification_status'),
                'certification_ref': row.get('evidence_ref'),
                'resolution': 'person',
                '_expiry': expiry,
            }
    return list(best.values())


def _capability_holdings(conn, resource_id: int, as_of_text: str,
                         resolution: str) -> List[Dict[str, Any]]:
    if not _has_table(conn, 'resource_capabilities'):
        return []
    try:
        cap_cols = {row[1] for row in conn.execute(
            'PRAGMA table_info(resource_capabilities)')}
    except Exception:  # noqa: BLE001
        cap_cols = set()

    def _col(name: str) -> str:
        return name if name in cap_cols else 'NULL AS %s' % name

    query = (
        'SELECT skill_id, level, valid_from, valid_to, %s, %s '
        'FROM resource_capabilities '
        'WHERE resource_id = ? '
        "AND (valid_from IS NULL OR valid_from = '' "
        'OR substr(valid_from, 1, 10) <= ?) '
        "AND (valid_to IS NULL OR valid_to = '' "
        'OR substr(valid_to, 1, 10) >= ?)'
    ) % (_col('certification_ref'), _col('verified_at'))
    sql, params = apply_tenant_scope(
        query, [int(resource_id), as_of_text, as_of_text],
        'resource_capabilities', data_source=conn)
    rows = _fetch_all(conn, sql, params)
    return [{
        'skill_id': int(row['skill_id']),
        'level': int(row.get('level') or 0),
        'valid_from': str(row.get('valid_from') or '')[:10] or None,
        'valid_to': str(row.get('valid_to') or '')[:10] or None,
        'source': 'resource_capability',
        'verification_status': 'verified' if row.get('verified_at') else None,
        'certification_ref': row.get('certification_ref'),
        'resolution': resolution,
    } for row in rows]


def list_resource_skill_holdings(conn, resource_id: int,
                                 as_of: Any = None) -> List[Dict[str, Any]]:
    """列出资源在 as_of 时点的有效技能持有（按 kind 分流）。"""
    as_of_text = _as_of_text(as_of)
    resource = load_resource(conn, resource_id)
    if resource is None:
        return []
    kind = str(resource.get('resource_kind') or 'person').strip().lower()
    if kind in PERSON_LIKE_KINDS:
        party_id = resolve_holder_party(conn, resource)
        if party_id is not None:
            return _person_holdings(conn, party_id, as_of_text)
        return _capability_holdings(
            conn, int(resource['id']), as_of_text, 'legacy_fallback')
    return _capability_holdings(
        conn, int(resource['id']), as_of_text, 'resource_capability')


def get_resource_skill_level(conn, resource_id: int, skill_id: int,
                             as_of: Any = None) -> Optional[int]:
    """资源在 as_of 时点对某技能的最高有效等级（无持有返回 None）。"""
    try:
        target = int(skill_id)
    except (TypeError, ValueError):
        return None
    holdings = [h for h in list_resource_skill_holdings(
        conn, resource_id, as_of=as_of) if int(h['skill_id']) == target]
    if not holdings:
        return None
    return max(int(h['level']) for h in holdings)


def batch_holding_levels(conn, resources: Iterable[Dict[str, Any]],
                         skill_id: int, as_of: Any = None) -> Dict[int, int]:
    """批量取候选资源对某技能的有效等级（match_resources 用）。"""
    as_of_text = _as_of_text(as_of)
    try:
        target = int(skill_id)
    except (TypeError, ValueError):
        return {}
    resource_list = [dict(r) for r in resources]
    if not resource_list:
        return {}
    result: Dict[int, int] = {}
    party_to_resource: Dict[int, List[int]] = {}
    cap_resource_ids: List[int] = []
    for resource in resource_list:
        rid = int(resource.get('resource_id', resource.get('id')))
        kind = str(resource.get('resource_kind') or 'person').strip().lower()
        if kind in PERSON_LIKE_KINDS:
            party_id = resolve_holder_party(conn, resource)
            if party_id is not None:
                party_to_resource.setdefault(party_id, []).append(rid)
                continue
            cap_resource_ids.append(rid)
            continue
        cap_resource_ids.append(rid)

    if party_to_resource and _has_table(conn, 'person_skills'):
        party_ids = list(party_to_resource.keys())
        placeholders = ', '.join('?' for _ in party_ids)
        sql, params = apply_tenant_scope(
            "SELECT holder_party_id, MAX(level) AS level FROM person_skills "
            "WHERE skill_id = ? AND holder_party_id IN (%s) "
            "AND status NOT IN ('revoked', 'suspended') "
            "AND (expiry_date IS NULL OR expiry_date = '' "
            "OR substr(expiry_date, 1, 10) >= ?) "
            "GROUP BY holder_party_id" % placeholders,
            [target] + party_ids + [as_of_text], 'person_skills', data_source=conn)
        for row in _fetch_all(conn, sql, params):
            party_id = int(row['holder_party_id'])
            for rid in party_to_resource.get(party_id, []):
                result[rid] = int(row.get('level') or 0)

    if cap_resource_ids and _has_table(conn, 'resource_capabilities'):
        placeholders = ', '.join('?' for _ in cap_resource_ids)
        sql, params = apply_tenant_scope(
            'SELECT resource_id, MAX(level) AS level FROM resource_capabilities '
            'WHERE skill_id = ? AND resource_id IN (%s) '
            'AND (valid_from IS NULL OR valid_from = \'\' '
            'OR substr(valid_from, 1, 10) <= ?) '
            'AND (valid_to IS NULL OR valid_to = \'\' '
            'OR substr(valid_to, 1, 10) >= ?) '
            'GROUP BY resource_id' % placeholders,
            [target] + cap_resource_ids + [as_of_text, as_of_text],
            'resource_capabilities', data_source=conn)
        for row in _fetch_all(conn, sql, params):
            result[int(row['resource_id'])] = int(row.get('level') or 0)
    return result
