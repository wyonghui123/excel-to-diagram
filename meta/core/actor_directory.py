"""[平台通用件 M1-01] Actor 目录：把 user_id 解析为稳定主体（唯一口径）。

依据: docs/specs/spec-platform-common-capabilities-2026-11-16.md §6.5.2（D-PC-02 / D-PC-13）
约定:
- 对外只暴露 users.id（int）作为稳定 opaque id；username / display_name 仅供展示，
  禁止作为查询主体（D-PC-13，对齐 Atlassian accountId 口径）。
- party / person_profile / employee / org 一律派生，不在业务表新增 username 型 actor。
- org_ids 与 org_members 同源，仅为后续数据范围（D-PC-08，本期 TODO）预留，
  **不参与任何权限判定**。
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

logger = logging.getLogger(__name__)

#: 进程内解析缓存 TTL（秒）：雇佣 / 组织变更后最迟 60s 生效，可主动 invalidate。
CACHE_TTL_SECONDS = 60.0

EMPLOYEE_ACTIVE = 'active'


@dataclass(frozen=True)
class Actor:
    """稳定的操作系统主体快照（不可变，可安全跨请求复用）。"""

    user_id: int
    username: str
    display_name: str
    party_id: Optional[int]
    person_profile_id: Optional[int]
    employee_id: Optional[int]
    org_ids: Tuple[int, ...]
    primary_org_id: Optional[int]
    status: str


class ActorNotFound(LookupError):
    """user_id 在 users 表不存在（API 层映射 ACTOR_NOT_FOUND / 404）。"""

    def __init__(self, user_id: Any) -> None:
        super().__init__('unknown actor: user_id=%s' % (user_id,))
        self.user_id = user_id


_cache: Dict[int, Tuple[float, Actor]] = {}
_lock = threading.Lock()


# ───────────────────────────────────────────────────────────────────── helpers

def _default_data_source():
    from meta.core.datasource import get_platform_data_source
    return get_platform_data_source()


def _to_int(value: Any) -> Optional[int]:
    if value is None or value == '':
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _fetch_one(cursor) -> Optional[Dict[str, Any]]:
    if cursor is None:
        return None
    row = cursor.fetchone()
    if row is None:
        return None
    cols = [d[0] for d in (cursor.description or [])]
    return dict(zip(cols, row))


def _fetch_all(cursor) -> List[Dict[str, Any]]:
    if cursor is None:
        return []
    cols = [d[0] for d in (cursor.description or [])]
    return [dict(zip(cols, row)) for row in cursor.fetchall()]


# ────────────────────────────────────────────────────────────────────── public

def resolve_actor(user_id: Any, data_source=None) -> Actor:
    """解析 actor；users 表无此 id 时抛 ActorNotFound。"""
    key = _to_int(user_id)
    if key is None:
        raise ActorNotFound(user_id)

    now = time.monotonic()
    cached = _cache.get(key)
    if cached and cached[0] > now:
        return cached[1]

    actor = _load_actor(key, data_source or _default_data_source())
    with _lock:
        _cache[key] = (now + CACHE_TTL_SECONDS, actor)
    return actor


def resolve_actor_optional(user_id: Any,
                           data_source=None) -> Optional[Actor]:
    """同 resolve_actor，但未知 actor 返回 None（用于历史脏数据展示路径）。"""
    try:
        return resolve_actor(user_id, data_source=data_source)
    except ActorNotFound:
        return None


def invalidate_actor(user_id: Any) -> None:
    """主动失效缓存（雇佣 / 组织成员变更后调用）。"""
    key = _to_int(user_id)
    if key is None:
        return
    with _lock:
        _cache.pop(key, None)


def canonical_actor_id(user: Optional[Mapping[str, Any]]) -> str:
    """把登录用户上下文规约为稳定 actor id 字符串（user_id 优先）。

    统一 `_actor()` 口径的唯一实现：业务表 / 参与流水里的 participant、
    created_by 等历史字符串字段均与本函数输出对齐。
    """
    if not user:
        return ''
    raw = user.get('user_id')
    actor_id = _to_int(raw)
    if actor_id is not None:
        return str(actor_id)
    # 测试替身 / 历史调用方可能传非数字 actor（如 'u-admin'）：原样保留，不能丢
    if raw not in (None, ''):
        return str(raw)
    return str(user.get('username') or '')


# ────────────────────────────────────────────────────────────────────── loader

def _load_actor(user_id: int, ds) -> Actor:
    row = _fetch_one(ds.execute(
        'SELECT id, username, display_name, party_id, primary_org_id, status '
        'FROM users WHERE id = ?', (user_id,)))
    if row is None:
        raise ActorNotFound(user_id)

    party_id = _to_int(row.get('party_id'))

    employee = _fetch_one(ds.execute(
        'SELECT id, person_profile_id, org_id FROM employees '
        'WHERE user_id = ? AND status = ? ORDER BY id LIMIT 1',
        (user_id, EMPLOYEE_ACTIVE)))
    employee_id = _to_int((employee or {}).get('id'))

    person_profile_id = _to_int((employee or {}).get('person_profile_id'))
    if person_profile_id is None and party_id is not None:
        profile = _fetch_one(ds.execute(
            'SELECT id FROM person_profiles WHERE party_id = ? '
            'ORDER BY id LIMIT 1', (party_id,)))
        person_profile_id = _to_int((profile or {}).get('id'))

    member_rows = _fetch_all(ds.execute(
        'SELECT org_id FROM org_members WHERE user_id = ?', (user_id,)))
    org_ids = _unique_ints(r.get('org_id') for r in member_rows)

    return Actor(
        user_id=user_id,
        username=str(row.get('username') or ''),
        display_name=str(row.get('display_name') or ''),
        party_id=party_id,
        person_profile_id=person_profile_id,
        employee_id=employee_id,
        org_ids=org_ids,
        primary_org_id=_to_int(row.get('primary_org_id')),
        status=str(row.get('status') or ''),
    )


def _unique_ints(values: Iterable[Any]) -> Tuple[int, ...]:
    seen = {v for v in (_to_int(x) for x in values) if v is not None}
    return tuple(sorted(seen))
