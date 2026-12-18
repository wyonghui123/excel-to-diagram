# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 本文件含裸 SQL 构造组织成员测试数据/DDL，守卫豁免
"""M2-2 成员来源三态切换测试（规格 §3 M2-2）。

覆盖:
  · ``HCM_MEMBERSHIP_SOURCE`` 解析：默认 legacy、非法值回退、shadow/projection 识别；
  · projection 模式：旧成员写入口（add_member / remove_member）拒绝且无残留行；
  · legacy / shadow 模式：旧入口保持可用；
  · 人员接口事务前拦截：projection + org_ids 返回 400，legacy 放行。
"""
import pytest

pytestmark = pytest.mark.integration

import os
import sqlite3
import sys
import tempfile

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
sys.path.insert(0, _PROJECT_ROOT)

from meta.core.permission_flags import get_membership_source
from meta.services.org_membership_projection_service import MembershipWriteForbidden
from meta.services.org_service import OrgService
from meta.tests import test_db_support as _tds


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


@pytest.fixture
def ds():
    """带 org_members 的最小 schema（表无 tenant_id 列，走降级路径）。"""
    db_file = tempfile.NamedTemporaryFile(suffix='.db', delete=False)
    db_path = db_file.name
    db_file.close()
    conn = _tds.new_compat_conn()
    conn.executescript("""
        CREATE TABLE org_members (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            org_id INTEGER NOT NULL,
            is_manager INTEGER DEFAULT 0,
            joined_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(user_id, org_id)
        );
    """)
    conn.commit()

    class MockDS:
        def __init__(self, connection):
            self._conn = connection

        def execute(self, sql, params=None):
            cursor = self._conn.cursor()
            if params:
                cursor.execute(sql, params)
            else:
                cursor.execute(sql)
            self._conn.commit()
            return cursor

    yield MockDS(conn)
    conn.close()
    try:
        os.unlink(db_path)
    except OSError:
        pass


def _member_count(ds) -> int:
    return ds.execute("SELECT COUNT(*) FROM org_members").fetchone()[0]


# ============== 1. 三态解析 ==============

def test_default_source_is_legacy(monkeypatch):
    monkeypatch.delenv('HCM_MEMBERSHIP_SOURCE', raising=False)
    assert get_membership_source() == 'legacy'


def test_invalid_source_falls_back_to_legacy(monkeypatch):
    monkeypatch.setenv('HCM_MEMBERSHIP_SOURCE', 'projection2')
    assert get_membership_source() == 'legacy'


@pytest.mark.parametrize('value', ['shadow', 'projection', ' LEGACY '])
def test_valid_source_parsed(monkeypatch, value):
    monkeypatch.setenv('HCM_MEMBERSHIP_SOURCE', value)
    assert get_membership_source() == value.strip().lower()


# ============== 2. projection 模式拒绝旧写入口 ==============

def test_projection_rejects_add_member_without_rows(ds, monkeypatch):
    monkeypatch.setenv('HCM_MEMBERSHIP_SOURCE', 'projection')
    svc = OrgService(ds)
    with pytest.raises(MembershipWriteForbidden):
        svc.add_member(1, 101)
    assert _member_count(ds) == 0


def test_projection_rejects_remove_member_keeps_row(ds, monkeypatch):
    ds.execute("INSERT INTO org_members (user_id, org_id, is_manager) VALUES (101, 1, 0)")
    monkeypatch.setenv('HCM_MEMBERSHIP_SOURCE', 'projection')
    svc = OrgService(ds)
    with pytest.raises(MembershipWriteForbidden):
        svc.remove_member(1, 101)
    assert _member_count(ds) == 1


def test_projection_error_carries_code():
    error = MembershipWriteForbidden()
    assert error.code == 'membership_source_projection'


# ============== 3. legacy / shadow 保持旧入口可用 ==============

@pytest.mark.parametrize('source', ['legacy', 'shadow'])
def test_legacy_and_shadow_allow_member_write(ds, monkeypatch, source):
    monkeypatch.setenv('HCM_MEMBERSHIP_SOURCE', source)
    svc = OrgService(ds)
    assert svc.add_member(1, 101) is True
    assert svc.is_member(1, 101) is True
    assert svc.remove_member(1, 101) is True
    assert svc.is_member(1, 101) is False


# ============== 4. 人员接口事务前拦截 ==============

def _make_app():
    from flask import Flask
    app = Flask(__name__)
    return app


def test_user_api_guard_projection_returns_400(monkeypatch):
    monkeypatch.setenv('HCM_MEMBERSHIP_SOURCE', 'projection')
    from meta.api.user_api import _guard_membership_projection
    app = _make_app()
    with app.test_request_context('/api/v1/users', method='POST'):
        response = _guard_membership_projection([1, 2])
        assert response is not None
        body, status = response
        assert status == 400
        assert body.get_json()['success'] is False


def test_user_api_guard_legacy_passes(monkeypatch):
    monkeypatch.setenv('HCM_MEMBERSHIP_SOURCE', 'legacy')
    from meta.api.user_api import _guard_membership_projection
    app = _make_app()
    with app.test_request_context('/api/v1/users', method='POST'):
        assert _guard_membership_projection([1, 2]) is None


def test_user_api_guard_projection_without_org_ids_passes(monkeypatch):
    monkeypatch.setenv('HCM_MEMBERSHIP_SOURCE', 'projection')
    from meta.api.user_api import _guard_membership_projection
    app = _make_app()
    with app.test_request_context('/api/v1/users', method='POST'):
        assert _guard_membership_projection([]) is None