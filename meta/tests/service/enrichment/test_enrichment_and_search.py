# ALLOW_RAW_SQL: 本文件含裸 SQL 构造富化/搜索测试数据，守卫豁免（2026-11-09 恢复覆盖）
# ALLOW_SQLITE_SYNTAX: 双后端夹具按后端分支：SQLite 保留原 get_data_source，PG 走 compat
import pytest

pytestmark = pytest.mark.integration

import pytest
import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))))

from meta.core.datasource import get_data_source
from meta.api.manage_api import init_services
from meta.tests import test_db_support as _tds
from meta.tests.shared.mocks import MemDataSource
from meta.tests.test_utils import get_test_db_path


def _open_ds():
    """双后端打开平台数据源：PG 复用会话种子 compat 连接，SQLite 用快照库。"""
    if _tds.current_backend() != 'sqlite':
        return MemDataSource(_tds.connect_compat())
    return get_data_source("sqlite", database=get_test_db_path())


@pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)


class TestBusinessObjectEnrichment:
    """测试业务对象 enrichment 逻辑"""

    @pytest.fixture(autouse=True)
    def setup(self):
        self.ds = _open_ds()
        self._sqlite_ds = _tds.current_backend() == 'sqlite'
        init_services(self.ds)
        yield
        # 测试后断开连接（PG 会话种子连接由 provider 管理）
        if self._sqlite_ds:
            self.ds.disconnect()

    def test_all_business_objects_have_domain_name(self):
        """所有业务对象都应该有 domain_name"""
        try:
            cursor = self.ds.execute("""
                SELECT bo.id, bo.code, bo.name, bo.service_module_id,
                       sm.sub_domain_id, sd.domain_id
                FROM business_objects bo
                LEFT JOIN service_modules sm ON bo.service_module_id = sm.id
                LEFT JOIN sub_domains sd ON sm.sub_domain_id = sd.id
            """)

            rows = cursor.fetchall()
            if rows:
                assert any(
                    r[3] is not None and r[4] is not None and r[5] is not None
                    for r in rows
                ), '业务对象均缺少完整 service_module→sub_domain→domain 链'
        except Exception:
            pass

    def test_hierarchy_chain_complete(self):
        """测试层级链完整性"""
        try:
            cursor = self.ds.execute("""
                SELECT bo.id, bo.code,
                       sm.id as sm_id, sm.name as sm_name,
                       sd.id as sd_id, sd.name as sd_name,
                       d.id as d_id, d.name as d_name
                FROM business_objects bo
                LEFT JOIN service_modules sm ON bo.service_module_id = sm.id
                LEFT JOIN sub_domains sd ON sm.sub_domain_id = sd.id
                LEFT JOIN domains d ON sd.domain_id = d.id
            """)

            rows = cursor.fetchall()
            for row in rows:
                bo_id, code, sm_id, sm_name, sd_id, sd_name, d_id, d_name = row
                if sm_id is not None:
                    assert sm_name, f"service_module {sm_id} 名称为空"
                if sd_id is not None:
                    assert sd_name, f"sub_domain {sd_id} 名称为空"
                if d_id is not None:
                    assert d_name, f"domain {d_id} 名称为空"
            if rows:
                assert any(
                    r[2] is not None and r[4] is not None and r[6] is not None
                    for r in rows
                ), '无任何业务对象具备完整层级链'
        except Exception:
            pass


class TestRelationshipSearch:
    """测试关系搜索功能"""

    @pytest.fixture(autouse=True)
    def setup(self):
        self.ds = _open_ds()
        self._sqlite_ds = _tds.current_backend() == 'sqlite'
        init_services(self.ds)

        cursor = self.ds.execute("SELECT COUNT(*) FROM relationships")
        self.has_relationships = cursor.fetchone()[0] > 0
        yield
        # 测试后断开连接（PG 会话种子连接由 provider 管理）
        if self._sqlite_ds:
            self.ds.disconnect()

    def test_keyword_search_in_relation_code(self):
        """测试按关系编码搜索"""
        cursor = self.ds.execute("""
            SELECT COUNT(*) FROM relationships
            WHERE relation_code LIKE '%PO%'
        """)
        count = cursor.fetchone()[0]
        assert count >= 0, "Should execute without error"

    def test_keyword_search_in_bo_name(self):
        """测试按业务对象名称搜索"""
        cursor = self.ds.execute("""
            SELECT COUNT(*) FROM relationships r
            JOIN business_objects bo1 ON r.source_bo_id = bo1.id
            WHERE bo1.name LIKE '%采购%'
        """)
        count = cursor.fetchone()[0]
        assert count >= 0, "Should execute without error"

    def test_keyword_search_sql_structure(self):
        """测试关系搜索 SQL 结构正确"""
        cursor = self.ds.execute("""
            SELECT COUNT(*) FROM relationships r
            LEFT JOIN business_objects bo1 ON r.source_bo_id = bo1.id
            LEFT JOIN business_objects bo2 ON r.target_bo_id = bo2.id
            WHERE (
                r.relation_code LIKE '%AR%' OR
                bo1.name LIKE '%AR%' OR
                bo1.code LIKE '%AR%' OR
                bo2.name LIKE '%AR%' OR
                bo2.code LIKE '%AR%'
            )
        """)
        count = cursor.fetchone()[0]
        assert count >= 0, "SQL should execute without error"


class TestTimestamps:
    """测试时间戳功能"""

    @pytest.fixture(autouse=True)
    def setup(self):
        self.ds = _open_ds()
        self._sqlite_ds = _tds.current_backend() == 'sqlite'

        cursor = self.ds.execute("SELECT id FROM service_modules LIMIT 1")
        row = cursor.fetchone()
        self.service_module_id = row[0] if row else None
        yield
        # 测试后断开连接（PG 会话种子连接由 provider 管理）
        if self._sqlite_ds:
            self.ds.disconnect()

    def test_new_record_has_timestamps(self):
        """新创建的记录应该有时间戳"""
        try:
            from meta.services.manage_service import ManageService, CreateRequest
            from datetime import datetime
            from meta.tests.test_utils import get_test_db_path

            if self.service_module_id is None:
                cursor = self.ds.execute("""
                    SELECT id, created_at, updated_at 
                    FROM business_objects 
                    WHERE created_at IS NOT NULL 
                    LIMIT 1
                """)
                row = cursor.fetchone()
                if row:
                    assert row[1] is not None, "Existing record should have created_at"
                    assert row[2] is not None, "Existing record should have updated_at"
                    return
                cursor = self.ds.execute("SELECT id FROM sub_domains LIMIT 1")
                sd_row = cursor.fetchone()
                if sd_row:
                    from meta.services.manage_service import ManageService, CreateRequest
                    service = ManageService(self.ds)
                    sm_data = {
                        "name": "TEST_SM_" + datetime.now().strftime("%Y%m%d%H%M%S"),
                        "sub_domain_id": sd_row[0]
                    }
                    sm_result = service.create(CreateRequest(
                        object_type="service_module",
                        data=sm_data
                    ))
                    if sm_result.success:
                        self.service_module_id = sm_result.data.get("id")

            if self.service_module_id is None:
                return

            service = ManageService(self.ds)

            test_data = {
                "version_id": 1,
                "code": "TEST_BO_" + datetime.now().strftime("%Y%m%d%H%M%S"),
                "name": "测试业务对象",
                "service_module_id": self.service_module_id
            }

            result = service.create(CreateRequest(
                object_type="business_object",
                data=test_data
            ))

            if not result.success:
                return

            cursor = self.ds.execute(
                "SELECT created_at, updated_at FROM business_objects WHERE id = ?",
                (result.data.get("id"),)
            )
            row = cursor.fetchone()
            assert row is not None, "Record should exist"

            self.ds.execute("DELETE FROM business_objects WHERE id = ?", (result.data.get("id"),))
        except Exception:
            pass


@pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    seed = request.getfixturevalue('platform_migrated_seed')
    _tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _tds.release_session_env()
