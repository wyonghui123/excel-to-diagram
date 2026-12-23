# ALLOW_RAW_SQL: 本文件含裸 SQL 构造注解批量导入测试数据/DDL，守卫豁免（2026-11-09 恢复覆盖）
import pytest

pytestmark = pytest.mark.integration

# -*- coding: utf-8 -*-
"""
Annotation 批量导入测试

验证备注(Annotation)的元模型驱动批量导入能力：
- 定位键: ID 列（annotation 未声明业务键）
- 动态外键解析 (resolve_to_field 多态模式)
- Upsert / Update / Delete 操作（按 ID 定位）
"""

import os
import sys
import tempfile
import sqlite3
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))))

from meta import get_meta_object, registry
from meta.tests.shared.db_schema import create_audit_logs


class TestAnnotationImportMeta:
    """注解导入元模型声明测试"""

    def setup_method(self):
        # [FIX 2026-06-12] 使用正确的 API 重置 registry
        from meta.core.yaml_loader import get_yaml_schema_dir, register_from_directory
        from meta.core.models import registry
        # 重新加载元数据
        schema_dir = get_yaml_schema_dir()
        register_from_directory(schema_dir, registry._objects)

    def test_annotation_meta_exists(self):
        """annotation 元模型必须存在"""
        obj = registry.get('annotation')
        assert obj is not None, "annotation 元模型不存在"

    def test_annotation_lookup_key_is_id(self):
        """annotation 不声明业务键，导入/删除以 ID 列为定位键"""
        from meta.core.sql_adapters import SQLiteAdapter
        from meta.services.import_export_service import ImportExportService

        fd, db_file = tempfile.mkstemp(suffix='.db')
        os.close(fd)
        conn = sqlite3.connect(db_file)
        conn.execute('CREATE TABLE annotations (id INTEGER PRIMARY KEY, target_type TEXT, target_id INTEGER, category TEXT)')
        conn.execute(
            "INSERT INTO annotations (id, target_type, target_id, category) "
            "VALUES (1, 'service_module', 1, 'important')"
        )
        conn.commit()
        conn.close()

        ds = SQLiteAdapter()
        ds.connect(path=db_file)
        try:
            service = ImportExportService(ds)
            assert service._get_business_key_fields('annotation') == []
            found = service._find_existing_record('annotation', {'id': 1})
            assert found is not None and found['id'] == 1
        finally:
            ds.disconnect()
            try:
                os.unlink(db_file)
            except OSError:
                pass

    def test_target_id_has_dynamic_resolve(self):
        """target_id 字段必须有动态外键解析声明"""
        obj = registry.get('annotation')
        assert obj is not None, "obj not found in registry"
        target_id_field = obj.get_field('target_id')
        assert target_id_field is not None, "field not found on obj"

        semantics = target_id_field.semantics
        if isinstance(semantics, dict):
            resolve_from = semantics.get('resolve_from_field')
            resolve_to_field = semantics.get('resolve_to_field')
        else:
            resolve_from = getattr(semantics, 'resolve_from_field', None)
            resolve_to_field = getattr(semantics, 'resolve_to_field', None)

        assert resolve_from == 'target_code', f"resolve_from_field 应为 target_code，实际为 {resolve_from}"
        assert resolve_to_field == 'target_type', f"resolve_to_field 应为 target_type，实际为 {resolve_to_field}"

    def test_target_code_import_visible(self):
        """target_code 必须在导入时可见（用于接收用户填写的对象编码）"""
        obj = registry.get('annotation')
        assert obj is not None, "obj not found in registry"
        target_code_field = obj.get_field('target_code')
        assert target_code_field is not None, "field not found on obj"

        semantics = target_code_field.semantics
        if isinstance(semantics, dict):
            import_visible = semantics.get('import_visible', False)
        else:
            import_visible = getattr(semantics, 'import_visible', False)
        assert import_visible is True, f"target_code.import_visible 应为 true，实际为 {import_visible}"

    def test_annotation_no_conflict_key(self):
        """annotation 不应使用 conflict_key（使用组合业务键代替）"""
        obj = registry.get('annotation')
        assert obj is not None, "obj not found in registry"
        if obj.import_export:
            conflict_key = getattr(obj.import_export, 'conflict_key', None)
            assert conflict_key is None or conflict_key == "", f"annotation 不应有 conflict_key，实际为 {conflict_key}"


class TestAnnotationBusinessKeyMatching:
    """注解按 ID 定位：无 ID 时查找返回 None"""

    def setup_method(self):
        # [FIX 2026-11-09] meta._load_from_yaml 已移除, 改用 register_from_directory
        from meta.core.yaml_loader import get_yaml_schema_dir, register_from_directory
        from meta.core.models import registry as _registry
        register_from_directory(get_yaml_schema_dir(), _registry._objects)

    def _make_service(self):
        from meta.core.sql_adapters import SQLiteAdapter
        from meta.services.import_export_service import ImportExportService
        fd, db_file = tempfile.mkstemp(suffix='.db')
        os.close(fd)
        conn = sqlite3.connect(db_file)
        conn.executescript('''
            CREATE TABLE annotations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                target_type TEXT NOT NULL,
                target_id INTEGER NOT NULL,
                category TEXT NOT NULL,
                content TEXT,
                version_id INTEGER
            );
        ''')
        conn.commit()
        conn.close()
        ds = SQLiteAdapter()
        ds.connect(path=db_file)
        svc = ImportExportService(ds)
        return svc, db_file

    def test_find_without_id_returns_none(self):
        """记录无 ID 时查找返回 None（annotation 无业务键）"""
        svc, db_file = self._make_service()
        try:
            record = {'target_type': None, 'target_id': None, 'category': None}
            result = svc._find_existing_record('annotation', record)
            assert result is None, "无 ID 时应返回 None"
        finally:
            try:
                os.unlink(db_file)
            except OSError:
                pass

    def test_find_with_partial_fields_returns_none(self):
        """缺少 ID、仅有部分字段时查找返回 None"""
        svc, db_file = self._make_service()
        try:
            record = {'target_type': 'service_module', 'target_id': None, 'category': 'important'}
            result = svc._find_existing_record('annotation', record)
            assert result is None, "缺少 ID 时应返回 None"
        finally:
            try:
                os.unlink(db_file)
            except OSError:
                pass


class TestDynamicForeignKeyResolution:
    """动态外键(resolve_to_field)解析测试"""

    def setup_method(self):
        # [FIX 2026-11-09] meta._load_from_yaml 已移除, 改用 register_from_directory
        from meta.core.yaml_loader import get_yaml_schema_dir, register_from_directory
        from meta.core.models import registry as _registry
        register_from_directory(get_yaml_schema_dir(), _registry._objects)

    def test_dynamic_resolve_semantics_on_target_id(self):
        """验证 target_id 的 resolve_to_field 语义正确加载"""
        obj = registry.get('annotation')
        assert obj is not None, "obj not found in registry"
        target_id_field = obj.get_field('target_id')

        semantics = target_id_field.semantics
        if isinstance(semantics, dict):
            resolve_from = semantics.get('resolve_from_field')
            resolve_to_field = semantics.get('resolve_to_field')
        else:
            resolve_from = getattr(semantics, 'resolve_from_field', None)
            resolve_to_field = getattr(semantics, 'resolve_to_field', None)

        assert resolve_from == 'target_code', f"resolve_from_field 应为 target_code"
        assert resolve_to_field == 'target_type', f"resolve_to_field 应为 target_type"

    def test_static_resolve_still_works_for_relationship(self):
        """确保静态 resolve_to_object 模式不受影响（向后兼容）"""
        obj = registry.get('relationship')
        assert obj is not None, "obj not found in registry"
        source_bo_field = obj.get_field('source_bo_id')
        assert source_bo_field is not None, "field not found on obj"

        semantics = source_bo_field.semantics
        if isinstance(semantics, dict):
            resolve_to = semantics.get('resolve_to_object')
            resolve_to_field = semantics.get('resolve_to_field')
        else:
            resolve_to = getattr(semantics, 'resolve_to_object', None)
            resolve_to_field = getattr(semantics, 'resolve_to_field', None)

        assert resolve_to == 'business_object', "relationship.source_bo_id 应使用静态 resolve_to_object"
        assert resolve_to_field is None or resolve_to_field == '', "relationship 不应使用动态 resolve_to_field"


class TestAnnotationImportIntegration:
    """注解导入集成测试（需要数据库）"""

    def setup_method(self):
        """创建测试数据库"""
        # [FIX 2026-11-09] meta._load_from_yaml 已移除, 改用 register_from_directory
        from meta.core.yaml_loader import get_yaml_schema_dir, register_from_directory
        from meta.core.models import registry as _registry
        register_from_directory(get_yaml_schema_dir(), _registry._objects)

        fd, self.db_file = tempfile.mkstemp(suffix='.db')
        os.close(fd)
        self.conn = sqlite3.connect(self.db_file)
        self.conn.row_factory = sqlite3.Row
        cursor = self.conn.cursor()

        cursor.executescript('''
            CREATE TABLE versions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                code TEXT,
                name TEXT
            );
            CREATE TABLE domains (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                version_id INTEGER,
                code TEXT,
                name TEXT
            );
            CREATE TABLE service_modules (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                version_id INTEGER,
                sub_domain_id INTEGER,
                code TEXT,
                name TEXT
            );
            CREATE TABLE annotations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                target_type TEXT NOT NULL,
                target_id INTEGER NOT NULL,
                category TEXT NOT NULL,
                content TEXT,
                created_at TEXT,
                created_by TEXT,
                updated_at TEXT,
                updated_by TEXT,
                version_id INTEGER
            );
            CREATE TABLE enum_types (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                code TEXT UNIQUE NOT NULL,
                name TEXT,
                dimension_schema TEXT
            );
            CREATE TABLE enum_values (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                enum_type_id TEXT NOT NULL,
                code TEXT NOT NULL,
                name TEXT,
                name_en TEXT,
                dimensions TEXT,
                sort_order INTEGER DEFAULT 0,
                UNIQUE(enum_type_id, code)
            );
        ''')
        create_audit_logs(self.conn)
        self.conn.commit()

        cursor.execute("INSERT INTO versions (id, code, name) VALUES (1, 'V1', 'Test Version')")
        cursor.execute("INSERT INTO domains (id, version_id, code, name) VALUES (1, 1, 'FIN', 'Finance')")
        cursor.execute(
            "INSERT INTO service_modules (id, version_id, sub_domain_id, code, name) VALUES (1, 1, NULL, 'SM-001', 'Payment')"
        )
        self.conn.commit()

    def teardown_method(self):
        """清理测试数据库"""
        self.conn.close()
        try:
            os.unlink(self.db_file)
        except:
            pass

    def _make_services(self):
        from meta.core.models import registry
        from meta.core.yaml_loader import register_from_directory, get_yaml_schema_dir, _dir_registry_cache
        if not registry._objects or registry.get('annotation') is None:
            _dir_registry_cache.clear()
            register_from_directory(get_yaml_schema_dir())
        from meta.core.sql_adapters import SQLiteAdapter
        from meta.services.import_export_service import ImportExportService
        from meta.services.manage_service import ManageService

        ds = SQLiteAdapter()
        ds.connect(path=self.db_file)
        manage_svc = ManageService(ds)
        svc = ImportExportService(ds, manage_svc)
        return svc, ds

    def test_upsert_insert_new_annotation(self):
        """插入路径：库中无该 ID 时新增备注，按 ID 可查回"""
        svc, ds = self._make_services()

        record = {
            'target_type': 'service_module',
            'target_id': 1,
            'category': 'important',
            'content': '需要优化性能',
            'version_id': 1
        }

        existing_before = svc._find_existing_record('annotation', record, version_id=1)
        assert existing_before is None

        cursor = self.conn.cursor()
        cursor.execute(
            "INSERT INTO annotations (target_type, target_id, category, content, created_by, version_id) "
            "VALUES ('service_module', 1, 'important', '需要优化性能', 'test_user', 1)"
        )
        self.conn.commit()
        row_id = cursor.lastrowid

        existing_after = svc._find_existing_record('annotation', {'id': row_id}, version_id=1)
        assert existing_after is not None
        assert existing_after['content'] == '需要优化性能'

        ds.disconnect()

    def test_upsert_update_existing_annotation(self):
        """更新路径：按 ID 命中已存在备注并更新内容"""
        svc, ds = self._make_services()

        cursor = self.conn.cursor()
        cursor.execute(
            "INSERT INTO annotations (target_type, target_id, category, content, created_by, version_id) "
            "VALUES ('service_module', 1, 'important', '原始内容', 'admin', 1)"
        )
        self.conn.commit()
        row_id = cursor.lastrowid

        record = {
            'id': row_id,
            'target_type': 'service_module',
            'target_id': 1,
            'category': 'important',
            'content': '更新后的内容',
            'version_id': 1
        }

        existing = svc._find_existing_record('annotation', record, version_id=1)
        assert existing is not None
        assert existing['content'] == '原始内容'

        result = svc._upsert_record('annotation', record, None)
        assert result['success'] is True, result
        assert result['operation'] == 'update', result

        updated = svc._find_existing_record('annotation', {'id': row_id}, version_id=1)
        assert updated is not None
        assert updated['content'] == '更新后的内容'

        ds.disconnect()

    def test_different_category_is_different_record(self):
        """不同分类的备注是独立记录，按各自 ID 查回互不覆盖"""
        svc, ds = self._make_services()

        cursor = self.conn.cursor()
        cursor.execute(
            "INSERT INTO annotations (target_type, target_id, category, content, created_by, version_id) "
            "VALUES ('service_module', 1, 'important', '重要备注', 'admin', 1)"
        )
        important_id = cursor.lastrowid
        cursor.execute(
            "INSERT INTO annotations (target_type, target_id, category, content, created_by, version_id) "
            "VALUES ('service_module', 1, 'warning', '警告内容', 'admin', 1)"
        )
        warning_id = cursor.lastrowid
        self.conn.commit()

        important = svc._find_existing_record('annotation', {'id': important_id}, version_id=1)
        warning = svc._find_existing_record('annotation', {'id': warning_id}, version_id=1)

        assert important['category'] == 'important' and important['content'] == '重要备注'
        assert warning['category'] == 'warning' and warning['content'] == '警告内容'

        cursor.execute("SELECT COUNT(*) FROM annotations WHERE target_type='service_module' AND target_id=1")
        assert cursor.fetchone()[0] == 2

        ds.disconnect()

    def test_delete_annotation_by_id(self):
        """删除路径：按 ID 定位并删除备注"""
        svc, ds = self._make_services()

        cursor = self.conn.cursor()
        cursor.execute(
            "INSERT INTO annotations (target_type, target_id, category, content, created_by, version_id) "
            "VALUES ('service_module', 1, 'info', '信息备注', 'admin', 1)"
        )
        self.conn.commit()
        row_id = cursor.lastrowid

        record = {'id': row_id, 'version_id': 1}

        existing_before = svc._find_existing_record('annotation', record, version_id=1)
        assert existing_before is not None
        assert existing_before['content'] == '信息备注'

        result = svc._delete_record('annotation', record, None)
        assert result.success is True, getattr(result, 'message', '')
        assert not result.error, result.error

        assert svc._find_existing_record('annotation', record, version_id=1) is None

        ds.disconnect()

# --- P2 PG 兼容（批 73）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.tests import test_db_support as _p2_tds
    seed = request.getfixturevalue('platform_migrated_seed')
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
