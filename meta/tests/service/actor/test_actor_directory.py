# ALLOW_RAW_SQL: 本文件含裸 SQL 构造 Actor 目录依赖的四张最小表，守卫豁免
"""M1-01 Actor 目录单测（docs/specs/spec-platform-common-capabilities-2026-11-16.md §6.5.2）

覆盖：
  1. 完整链路：users → party → person_profile → employee(在职) → org_members
  2. 无 party / 无员工：party_id / person_profile_id / employee_id 为 None
  3. 多组织：org_ids 去重升序
  4. 离职员工：employee_id 置空（仅在职）
  5. 未知 user：ActorNotFound / resolve_actor_optional 返回 None
  6. 缓存命中与主动失效
  7. canonical_actor_id：user_id 优先、退 username、空上下文为空串
"""

import pytest
from meta.tests import test_db_support as _tds

pytestmark = pytest.mark.unit

from meta.core.actor_directory import (
    Actor,
    ActorNotFound,
    canonical_actor_id,
    invalidate_actor,
    resolve_actor,
    resolve_actor_optional,
)


@pytest.fixture()
def ds(tmp_path):
    """独立临时库：只建 Actor 目录依赖的四张表。"""
    from meta.core.datasource import get_data_source

    source = _tds.make_ds(tmp_path, "actor.db")
    with source.transaction():
        source.execute(
            "CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT, "
            "display_name TEXT, party_id INTEGER, primary_org_id INTEGER, status TEXT)"
        )
        source.execute(
            "CREATE TABLE employees (id INTEGER PRIMARY KEY, user_id INTEGER, "
            "person_profile_id INTEGER, org_id INTEGER, status TEXT)"
        )
        source.execute(
            "CREATE TABLE person_profiles (id INTEGER PRIMARY KEY, party_id INTEGER)"
        )
        source.execute(
            "CREATE TABLE org_members (id INTEGER PRIMARY KEY, user_id INTEGER, "
            "org_id INTEGER)"
        )
    yield source
    for uid in (1, 2, 3, 4):
        invalidate_actor(uid)


def _user(ds, uid, **kwargs):
    with ds.transaction():
        ds.execute(
            "INSERT INTO users (id, username, display_name, party_id, "
            "primary_org_id, status) VALUES (?, ?, ?, ?, ?, ?)",
            (uid, kwargs.get("username", "u%s" % uid),
             kwargs.get("display_name", "User %s" % uid),
             kwargs.get("party_id"), kwargs.get("primary_org_id"),
             kwargs.get("status", "active")),
        )


def test_full_chain(ds):
    _user(ds, 1, party_id=11, primary_org_id=100)
    with ds.transaction():
        ds.execute("INSERT INTO person_profiles (id, party_id) VALUES (7, 11)")
        ds.execute(
            "INSERT INTO employees (id, user_id, person_profile_id, org_id, status) "
            "VALUES (9, 1, 7, 100, 'active')"
        )
        ds.execute("INSERT INTO org_members (id, user_id, org_id) VALUES (1, 1, 100)")

    actor = resolve_actor(1, data_source=ds)

    assert isinstance(actor, Actor)
    assert actor.user_id == 1
    assert actor.username == "u1"
    assert actor.display_name == "User 1"
    assert actor.party_id == 11
    assert actor.person_profile_id == 7
    assert actor.employee_id == 9
    assert actor.org_ids == (100,)
    assert actor.primary_org_id == 100
    assert actor.status == "active"


def test_no_party_no_employee(ds):
    _user(ds, 2)

    actor = resolve_actor(2, data_source=ds)

    assert actor.party_id is None
    assert actor.person_profile_id is None
    assert actor.employee_id is None
    assert actor.org_ids == ()


def test_multi_org_deduped(ds):
    _user(ds, 3)
    with ds.transaction():
        ds.execute("INSERT INTO org_members (id, user_id, org_id) VALUES (1, 3, 200)")
        ds.execute("INSERT INTO org_members (id, user_id, org_id) VALUES (2, 3, 100)")
        ds.execute("INSERT INTO org_members (id, user_id, org_id) VALUES (3, 3, 200)")

    actor = resolve_actor(3, data_source=ds)

    assert actor.org_ids == (100, 200)


def test_terminated_employee_excluded(ds):
    _user(ds, 4, party_id=12)
    with ds.transaction():
        ds.execute(
            "INSERT INTO employees (id, user_id, person_profile_id, org_id, status) "
            "VALUES (5, 4, 8, 100, 'terminated')"
        )

    actor = resolve_actor(4, data_source=ds)

    assert actor.employee_id is None


def test_unknown_actor(ds):
    with pytest.raises(ActorNotFound):
        resolve_actor(999, data_source=ds)
    assert resolve_actor_optional(999, data_source=ds) is None
    assert resolve_actor_optional(None, data_source=ds) is None


def test_cache_and_invalidate(ds):
    _user(ds, 1, party_id=11)
    first = resolve_actor(1, data_source=ds)

    with ds.transaction():
        ds.execute("UPDATE users SET display_name = 'Renamed' WHERE id = 1")
    cached = resolve_actor(1, data_source=ds)
    assert cached.display_name == "User 1"  # 命中缓存，未重读

    invalidate_actor(1)
    refreshed = resolve_actor(1, data_source=ds)
    assert refreshed.display_name == "Renamed"
    assert first is not refreshed


def test_canonical_actor_id():
    assert canonical_actor_id({"user_id": 42, "username": "admin"}) == "42"
    assert canonical_actor_id({"user_id": "42", "username": "admin"}) == "42"
    # 非数字 actor（测试替身 / 历史调用方）必须原样保留，不能被 username 覆盖
    assert canonical_actor_id({"user_id": "u-admin"}) == "u-admin"
    assert canonical_actor_id({"username": "admin"}) == "admin"
    assert canonical_actor_id(None) == ""
    assert canonical_actor_id({}) == ""


def test_dataclass_frozen():
    actor = Actor(1, "u", "U", None, None, None, (), None, "active")
    with pytest.raises(Exception):
        actor.user_id = 2  # type: ignore[misc]
