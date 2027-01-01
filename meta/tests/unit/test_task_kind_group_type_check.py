# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 单测夹具内联建表 SQL（最小 task_kind_profiles 表），仅测试用
"""T3-02：task_kind_profiles.allowed_group_types 派工包类型 hard check。"""
import pytest

from meta.core import task_kind_profile as tkp


@pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    monkeypatch.setenv('TENANT_GUARD_STRICT', '0')
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)


@pytest.fixture()
def ds(tmp_path):
    from meta.tests.test_db_support import make_ds

    source = make_ds(tmp_path, "prof.db")
    with source.transaction():
        source.execute(
            "CREATE TABLE task_kind_profiles ("
            "id INTEGER PRIMARY KEY, kind TEXT, allowed_group_types TEXT, "
            "allowed_doc_ref_types TEXT, is_enabled INTEGER DEFAULT 1)")
        source.execute(
            "INSERT INTO task_kind_profiles (kind, allowed_group_types, "
            "allowed_doc_ref_types, is_enabled) VALUES "
            "('wms_pick', 'warehouse_order,location', '', 1)")
        source.execute(
            "INSERT INTO task_kind_profiles (kind, allowed_group_types, "
            "allowed_doc_ref_types, is_enabled) VALUES "
            "('store_pick', 'pick_batch', '', 1)")
        source.execute(
            "INSERT INTO task_kind_profiles (kind, allowed_group_types, "
            "allowed_doc_ref_types, is_enabled) VALUES "
            "('free_kind', NULL, '', 1)")
        source.execute(
            "CREATE TABLE task_groups (id INTEGER PRIMARY KEY, group_no TEXT, "
            "group_type TEXT, status TEXT, org_id INTEGER)")
        source.execute(
            "INSERT INTO task_groups (id, group_no, group_type, status, org_id) "
            "VALUES (1, 'G-001', 'warehouse_order', 'released', 1)")
    yield source


def test_parse_allowed_group_types_normalizes_legacy_location():
    profile = {"allowed_group_types": "warehouse_order, location"}
    assert tkp.parse_allowed_group_types(profile) == {"warehouse_order"}


def test_allowed_group_type_passes(ds):
    assert tkp.assert_group_type_allowed(ds, "wms_pick", "warehouse_order") is True
    assert tkp.assert_group_type_allowed(ds, "store_pick", "pick_batch") is True


def test_legacy_location_alias_normalized_to_warehouse_order(ds):
    assert tkp.assert_group_type_allowed(ds, "wms_pick", "location") is True


def test_disallowed_group_type_raises(ds):
    with pytest.raises(tkp.TaskKindProfileError) as exc:
        tkp.assert_group_type_allowed(ds, "store_pick", "production_dispatch")
    assert exc.value.code == "GROUP_TYPE_NOT_ALLOWED"
    assert exc.value.details["allowed"] == ["pick_batch"]


def test_blank_allowed_group_types_skips_check(ds):
    assert tkp.assert_group_type_allowed(ds, "free_kind", "any_type") is True
    assert tkp.assert_group_type_allowed(ds, "wms_pick", None) is True
    assert tkp.assert_group_type_allowed(ds, "wms_pick", "") is True


def test_task_group_service_asserts_task_kind_allowed(ds):
    from meta.services.task_group_service import TaskGroupService

    service = TaskGroupService(ds)
    assert service.assert_task_kind_allowed(1, "wms_pick") is True
    with pytest.raises(tkp.TaskKindProfileError) as exc:
        service.assert_task_kind_allowed(1, "store_pick")
    assert exc.value.code == "GROUP_TYPE_NOT_ALLOWED"
