# -*- coding: utf-8 -*-
"""跨实例身份别名服务（MDM-P1 FR-7 / W3 表提前落地）。

单一事实约束：
- 别名唯一真源 = ``collab_identity_alias``，本模块不维护任何旁路映射；
- `uid_alias` 关系只解析**一层**：``A -> B`` 有效，``A -> B -> C`` 视为无效；
- 冲突不覆盖：同一规范化别名已指向其他 uid 时抛 ``IdentityAliasConflict``；
- 只读写本表，不修改业务对象。

依据：
  docs/specs/spec-tenant-model-2026-11-17/spec-master-data-governance-2026-11-22.md §14
  docs/specs/spec-tenant-model-2026-11-17/spec-cross-instance-roadmap-2026-11-22.md §3.1
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional
from meta.core.coercion import now_iso
from meta.core.tenant_sql_guard import apply_tenant_scope, tenant_insert_parts

TABLE = 'collab_identity_alias'

ALIAS_UID = 'uid_alias'
ALIAS_EXTERNAL = 'external_ref'
ALIAS_TYPES = (ALIAS_UID, ALIAS_EXTERNAL)

LOCAL_SCOPE = 'local'

STATUS_ACTIVE = 'active'
STATUS_RETIRED = 'retired'


class IdentityAliasError(Exception):
    """别名服务基类异常。"""


class IdentityAliasConflict(IdentityAliasError):
    """同一别名已指向其他 uid（不可覆盖）。"""


def normalize(value: Any) -> str:
    """别名规范化：去所有空白 + 小写。"""
    if value is None:
        return ''
    return ''.join(str(value).split()).lower()


def write_uid_alias(data_source, *, alias_uid: str, canonical_uid: str,
                    object_type: str = '', scope: str = LOCAL_SCOPE,
                    reason: str = '') -> Dict[str, Any]:
    """写入 ``uid_alias``（源 uid → 主记录 uid）。

    幂等口径：
    - 已存在且指向同一主记录 → 返回 ``created=False``，不重复写；
    - 已存在但为 ``retired`` 且指向同一主记录 → 重新置 ``active``；
    - 已存在且指向其他 uid → ``IdentityAliasConflict``，不覆盖。
    """
    ds = data_source or _default_data_source()
    if ds is None:
        raise IdentityAliasError('数据源不可用')

    alias_uid = (alias_uid or '').strip()
    canonical_uid = (canonical_uid or '').strip()
    if not alias_uid or not canonical_uid:
        raise IdentityAliasError('alias_uid / canonical_uid 不能为空')
    if alias_uid == canonical_uid:
        raise IdentityAliasError('alias_uid 不能等于 canonical_uid')

    normalized = normalize(alias_uid)
    existing = get_active_or_latest(ds, ALIAS_UID, scope, normalized)
    if existing:
        if str(existing.get('uid') or '') != canonical_uid:
            raise IdentityAliasConflict(
                '别名 %s 已指向 %s，不能改为 %s'
                % (alias_uid, existing.get('uid'), canonical_uid))
        if existing.get('status') == STATUS_ACTIVE:
            return {'created': False, 'reactivated': False,
                    'alias_uid': alias_uid, 'canonical_uid': canonical_uid}
        upd_sql, upd_params = apply_tenant_scope(
            'UPDATE {0} SET status = ?, reason = ? WHERE id = ?'.format(TABLE),
            [STATUS_ACTIVE, (reason or '')[:200], existing.get('id')],
            TABLE, data_source=ds)
        ds.execute(upd_sql, upd_params)
        return {'created': False, 'reactivated': True,
                'alias_uid': alias_uid, 'canonical_uid': canonical_uid}

    created_at = now_iso()
    # [B1-4 2026-12-23] 写路径用 tenant_insert_parts 盖章（兼容旧库无 tenant_id 列）
    t_cols, t_vals = tenant_insert_parts(ds, TABLE)
    ds.execute(
        'INSERT INTO {0} (alias_type, scope, alias_value, alias_normalized, '
        'uid, object_type, status, reason, created_at{1}) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?{2})'.format(
            TABLE, t_cols, ', ?' * len(t_vals)),
        [ALIAS_UID, scope or LOCAL_SCOPE, alias_uid, normalized,
         canonical_uid, object_type or '', STATUS_ACTIVE,
         (reason or '')[:200], created_at] + list(t_vals))
    return {'created': True, 'reactivated': False,
            'alias_uid': alias_uid, 'canonical_uid': canonical_uid}


def resolve_uid_alias(data_source, uid: str,
                      scope: Optional[str] = None) -> Optional[str]:
    """解析源 uid → 主记录 uid；无别名或链式关系返回 ``None``。"""
    normalized = normalize(uid)
    if not normalized:
        return None
    ds = data_source or _default_data_source()
    if ds is None:
        return None

    where = ("alias_type = ? AND alias_normalized = ? AND status = ?")
    params: List[Any] = [ALIAS_UID, normalized, STATUS_ACTIVE]
    if scope:
        where += ' AND scope = ?'
        params.append(scope)
    sql, params = apply_tenant_scope(
        'SELECT uid FROM {0} WHERE {1} ORDER BY id LIMIT 1'.format(TABLE, where),
        params, TABLE, data_source=ds)
    rows = ds.query(sql, params)
    if not rows:
        return None

    canonical = str(rows[0].get('uid') or '').strip()
    if not canonical or canonical == (uid or '').strip():
        return None

    # 只允许一层：主记录本身若也是别名，视为链式关系，拒绝解析。
    nested_sql, nested_params = apply_tenant_scope(
        'SELECT 1 FROM {0} WHERE alias_type = ? AND alias_normalized = ? '
        'AND status = ? LIMIT 1'.format(TABLE),
        [ALIAS_UID, normalize(canonical), STATUS_ACTIVE],
        TABLE, data_source=ds)
    nested = ds.query(nested_sql, nested_params)
    if nested:
        return None
    return canonical


def resolve_party_id(data_source, party_id: Any,
                     max_hops: int = 5):
    """读路径统一：沿 ``parties.merged_into_party_id`` 解析到当前目标 party。

    - 无合并映射 / 列或表缺失时返回原 id / None；
    - 每次读取 schema 真源，不缓存映射，合并/拆分后立即生效；
    - 环路用 seen 截断，最多 max_hops 跳。
    """
    if party_id in (None, ''):
        return None
    ds = data_source or _default_data_source()
    if ds is None:
        return party_id
    current = party_id
    seen = set()
    for _ in range(max_hops):
        if current in seen:
            break
        seen.add(current)
        try:
            from meta.core.tenant_sql_guard import tenant_condition
            clause, tparams = tenant_condition('parties', ds)
            rows = ds.query(
                'SELECT merged_into_party_id FROM parties WHERE id = ?'
                + (' AND ' + clause if clause else '') + ' LIMIT 1',
                [current] + list(tparams))
        except Exception:  # noqa: BLE001 - schema 缺列/表时保持原 id
            break
        if not rows:
            break
        next_id = rows[0].get('merged_into_party_id')
        if next_id in (None, ''):
            break
        current = next_id
    return current


def get_active_or_latest(data_source, alias_type: str, scope: str,
                         normalized: str) -> Optional[Dict[str, Any]]:
    ds = data_source or _default_data_source()
    if ds is None:
        return None
    sql, params = apply_tenant_scope(
        'SELECT id, alias_value, alias_normalized, uid, status, scope '
        'FROM {0} WHERE alias_type = ? AND scope = ? AND alias_normalized = ? '
        'ORDER BY id DESC LIMIT 1'.format(TABLE),
        [alias_type, scope, normalized], TABLE, data_source=ds)
    rows = ds.query(sql, params)
    return rows[0] if rows else None


def list_uid_aliases(data_source, canonical_uid: str) -> List[Dict[str, Any]]:
    """主记录下所有生效别名（反查/审计用）。"""
    ds = data_source or _default_data_source()
    if ds is None:
        return []
    sql, params = apply_tenant_scope(
        'SELECT alias_value, alias_normalized, status, object_type, created_at '
        'FROM {0} WHERE alias_type = ? AND uid = ? AND status = ? '
        'ORDER BY id'.format(TABLE),
        [ALIAS_UID, canonical_uid, STATUS_ACTIVE], TABLE, data_source=ds)
    return ds.query(sql, params) or []


def retire_uid_alias(data_source, alias_uid: str,
                     canonical_uid: Optional[str] = None,
                     scope: str = LOCAL_SCOPE) -> int:
    """置别名 ``retired``（拆分/撤销用）；返回受影响行数。"""
    ds = data_source or _default_data_source()
    if ds is None:
        return 0
    sql = ('UPDATE {0} SET status = ? WHERE alias_type = ? AND scope = ? '
           'AND alias_normalized = ? AND status = ?').format(TABLE)
    params: List[Any] = [STATUS_RETIRED, ALIAS_UID, scope,
                         normalize(alias_uid), STATUS_ACTIVE]
    if canonical_uid:
        sql += ' AND uid = ?'
        params.append(canonical_uid)
    sql, params = apply_tenant_scope(sql, params, TABLE, data_source=ds)
    cursor = ds.execute(sql, params)
    return int(getattr(cursor, 'rowcount', 0) or 0)


def _current_tenant_id() -> int:
    try:
        from meta.core.tenant_context import current_tenant_id
        return int(current_tenant_id())
    except Exception:
        return 1


def _default_data_source():
    from meta.core.data_source_access import get_data_source
    try:
        return get_data_source()
    except Exception:
        return None
