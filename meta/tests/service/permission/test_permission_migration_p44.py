# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 批225 双后端化：SQLite 专有夹具/用例已显式 PG skip，保留 SQLite 基线路径
# ALLOW_RAW_SQL: 本文件含裸 SQL 构造迁移测试数据/DDL，守卫豁免（2026-11-09 恢复覆盖）
# ALLOW_SQLITE_SYNTAX: 两条 E2E 用例按 sqlite3 文件路径调用 DAO（仍登记 SQLITE_ONLY）
"""
P4.4 TDD 测试: legacy permission_rules 表迁移脚本 (补充测试)

[目标]
  补充 migrate_dimension_scopes_to_v2 已有测试未覆盖的场景:
  1. down() 回滚机制
  2. 边界场景 (NULL/空值/异常JSON)
  3. 迁移 → 推导 E2E 集成
  4. _migrations 表版本记录
  5. 幂等清理 (down + up 应等同首次迁移)

[设计原则]
  - 不修改现有 test_derivation_pipeline.py (避免回归)
  - 复用相同 fixture 模式
  - 每个测试独立 DB (避免污染)
"""
import json
import os
import sqlite3
import sys

import pytest

from meta.migrations import _migration_schema as _ms
from meta.tests import test_db_support as _tds

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__))))))
sys.path.insert(0, _PROJECT_ROOT)

os.environ['TEST_ENTRY'] = '1'


# ============================================================================
# Fixtures
# ============================================================================

_SCHEMA = '''
    CREATE TABLE permission_rules_v2 (
        id INTEGER PRIMARY KEY,
        role_id INTEGER NOT NULL,
        -- 后续 v138 把 role_id 重命名为 permission_set_id；迁移脚本只写 legacy
        -- role_id，这里用生成列模拟重命名后的现代读侧（derivation_pipeline）
        permission_set_id INTEGER GENERATED ALWAYS AS (role_id) STORED,
        resource_type VARCHAR(200) NOT NULL,
        permission_level VARCHAR(50) DEFAULT 'read',
        include_conditions TEXT,
        exclude_conditions TEXT,
        derivation_mode VARCHAR(20) DEFAULT 'static',
        source VARCHAR(50) DEFAULT 'manual',
        is_stale INTEGER DEFAULT 0,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
    );

    CREATE TABLE role_dimension_scopes (
        id INTEGER PRIMARY KEY,
        role_id INTEGER, dimension_code TEXT, scope_mode TEXT,
        dimension_values TEXT, inherit_children INTEGER DEFAULT 1
    );

    CREATE TABLE data_permission_rules (
        id INTEGER PRIMARY KEY,
        role_id INTEGER, rule_type VARCHAR(50) DEFAULT 'condition',
        resource_type VARCHAR(200), dimension_code VARCHAR(200),
        condition TEXT, scope_mode VARCHAR(50) DEFAULT 'include',
        permission_level VARCHAR(50) DEFAULT 'read',
        is_denied INTEGER DEFAULT 0, inherit_to_children INTEGER DEFAULT 1,
        source_table VARCHAR(100), source_id INTEGER,
        created_at VARCHAR(200), updated_at VARCHAR(200)
    );

    CREATE TABLE _migrations (
        version TEXT PRIMARY KEY,
        name TEXT,
        applied_at DATETIME DEFAULT CURRENT_TIMESTAMP
    );

    CREATE TABLE permission_set_effective_intents (
        id INTEGER PRIMARY KEY,
        permission_set_id INTEGER NOT NULL,
        bo_id VARCHAR(100) NOT NULL,
        action_name VARCHAR(100) NOT NULL,
        data_scope TEXT,
        derivation_mode VARCHAR(20) DEFAULT 'static',
        source VARCHAR(50) DEFAULT 'derived',
        is_stale INTEGER DEFAULT 0,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        UNIQUE (permission_set_id, bo_id, action_name)
    );
'''


@pytest.fixture
def fresh_migration_db(tmp_path):
    """每个测试独立 DB (含旧表 + 目标表)，返回双后端兼容连接。"""
    conn = _tds.new_compat_conn('mig_p44.db', tmp_path=tmp_path)
    conn.executescript(_SCHEMA)
    conn.commit()
    return conn


@pytest.fixture
def legacy_sqlite_db_path(tmp_path):
    """供 DAO 文件路径用例使用的真实 SQLite 文件库（仍登记 SQLITE_ONLY）。"""
    from meta.tests import test_db_support as _tds
    if _tds.current_backend() != 'sqlite':
        pytest.skip(reason='EffectiveIntentDAO 生产实现硬编码 sqlite3 文件路径，PG 不可用')
    db_path = os.path.join(str(tmp_path), 'legacy_p44.db')
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(_SCHEMA)
        conn.commit()
    finally:
        conn.close()
    return db_path


def _insert_dim_scope(conn, permission_set_id, dim_code, scope_mode, dim_values):
    """辅助: 插入 role_dimension_scopes"""
    conn.execute(
        'INSERT INTO role_dimension_scopes '
        '(role_id, dimension_code, scope_mode, dimension_values) '
        'VALUES (?, ?, ?, ?)',
        (permission_set_id, dim_code, scope_mode, json.dumps(dim_values) if dim_values else None),
    )


def _insert_perm_rule(conn, permission_set_id, resource_type, condition, level, is_denied):
    """辅助: 插入 data_permission_rules"""
    conn.execute(
        'INSERT INTO data_permission_rules '
        '(role_id, resource_type, condition, permission_level, is_denied) '
        'VALUES (?, ?, ?, ?, ?)',
        (permission_set_id, resource_type, condition, level, is_denied),
    )


# ============================================================================
# 1. down() 回滚机制
# ============================================================================

class TestMigrationRollback:
    """down() 回滚机制测试"""

    def test_down_removes_migrated_records(self, fresh_migration_db):
        """down() 删除所有 migrated 来源的 v2 规则"""
        from meta.migrations.migrate_dimension_scopes_to_v2 import up_conn, down_conn

        conn = fresh_migration_db
        _insert_dim_scope(conn, 1, 'domain', 'include', [1, 2])
        _insert_perm_rule(conn, 10, 'product', "status = 'active'", 'read', 0)
        conn.commit()

        stats = up_conn(conn)
        assert stats['dimension_scopes'] >= 1
        assert stats['permission_rules'] >= 1

        before = conn.execute(
            "SELECT COUNT(*) FROM permission_rules_v2 "
            "WHERE source LIKE 'migrated_%'"
        ).fetchone()[0]
        assert before > 0

        down_conn(conn)

        after = conn.execute(
            "SELECT COUNT(*) FROM permission_rules_v2 "
            "WHERE source LIKE 'migrated_%'"
        ).fetchone()[0]
        assert after == 0

    def test_down_preserves_manual_records(self, fresh_migration_db):
        """down() 不删除 source='manual' 的手工记录"""
        from meta.migrations.migrate_dimension_scopes_to_v2 import up_conn, down_conn

        conn = fresh_migration_db
        conn.execute(
            "INSERT INTO permission_rules_v2 "
            "(role_id, resource_type, permission_level, source) "
            "VALUES (99, 'manual_bo', 'read', 'manual')"
        )
        _insert_dim_scope(conn, 1, 'domain', 'include', [1])
        conn.commit()

        up_conn(conn)
        down_conn(conn)

        count = conn.execute(
            "SELECT COUNT(*) FROM permission_rules_v2 "
            "WHERE source = 'manual' AND permission_set_id = 99"
        ).fetchone()[0]
        assert count == 1

    def test_down_clears_migration_record(self, fresh_migration_db):
        """down() 清除 _migrations 表中的版本记录"""
        from meta.migrations.migrate_dimension_scopes_to_v2 import (
            up_conn, down_conn, MIGRATION_VERSION)

        conn = fresh_migration_db
        up_conn(conn)

        row = conn.execute(
            "SELECT version FROM _migrations WHERE version = ?",
            [MIGRATION_VERSION],
        ).fetchone()
        assert row is not None

        down_conn(conn)

        row = conn.execute(
            "SELECT version FROM _migrations WHERE version = ?",
            [MIGRATION_VERSION],
        ).fetchone()
        assert row is None

    def test_down_idempotent(self, fresh_migration_db):
        """down() 可重复执行 (幂等, 不报错)"""
        from meta.migrations.migrate_dimension_scopes_to_v2 import down_conn

        conn = fresh_migration_db
        down_conn(conn)
        down_conn(conn)
        assert _ms.has_table(conn, '_migrations')


# ============================================================================
# 2. 边界场景
# ============================================================================

class TestMigrationEdgeCases:
    """边界场景: NULL / 异常 JSON / 空值"""

    def test_null_dimension_values(self, fresh_migration_db):
        """dimension_values=NULL 时被跳过 (scope_mode='include')"""
        from meta.migrations.migrate_dimension_scopes_to_v2 import up_conn

        conn = fresh_migration_db
        _insert_dim_scope(conn, 1, 'domain', 'include', None)
        conn.commit()

        stats = up_conn(conn)
        assert stats['dimension_scopes'] == 0

    def test_all_scope_mode_with_null_values(self, fresh_migration_db):
        """scope_mode='all' + dimension_values=NULL → include_conditions=[]"""
        from meta.migrations.migrate_dimension_scopes_to_v2 import up_conn

        conn = fresh_migration_db
        _insert_dim_scope(conn, 1, 'product', 'all', None)
        conn.commit()

        stats = up_conn(conn)
        assert stats['dimension_scopes'] >= 1

        row = conn.execute(
            "SELECT * FROM permission_rules_v2 WHERE permission_set_id = 1"
        ).fetchone()
        assert row is not None
        include = json.loads(row['include_conditions'])
        assert include == []

    def test_malformed_json_dimension_values(self, fresh_migration_db):
        """dimension_values 含异常 JSON → 跳过该条, 不中断迁移"""
        from meta.migrations.migrate_dimension_scopes_to_v2 import up_conn

        conn = fresh_migration_db
        conn.execute(
            "INSERT INTO role_dimension_scopes "
            "(role_id, dimension_code, scope_mode, dimension_values) "
            "VALUES (?, ?, ?, ?)",
            (1, 'domain', 'include', 'not_a_json'),
        )
        _insert_dim_scope(conn, 2, 'domain', 'include', [1, 2])
        conn.commit()

        stats = up_conn(conn)
        assert stats['dimension_scopes'] == 1  # 只有 permission_set_id=2 的成功

    def test_empty_condition_text(self, fresh_migration_db):
        """data_permission_rules condition='' → 转换为空 conditions"""
        from meta.migrations.migrate_dimension_scopes_to_v2 import up_conn

        conn = fresh_migration_db
        _insert_perm_rule(conn, 10, 'product', '', 'read', 0)
        conn.commit()

        stats = up_conn(conn)
        assert stats['permission_rules'] >= 1

    def test_null_condition_text(self, fresh_migration_db):
        """data_permission_rules condition=NULL → 转换为空 conditions"""
        from meta.migrations.migrate_dimension_scopes_to_v2 import up_conn

        conn = fresh_migration_db
        conn.execute(
            "INSERT INTO data_permission_rules "
            "(role_id, resource_type, condition, permission_level, is_denied) "
            "VALUES (?, ?, NULL, ?, ?)",
            (10, 'product', 'read', 0),
        )
        conn.commit()

        stats = up_conn(conn)
        assert stats['permission_rules'] >= 1

    def test_missing_resource_type_skipped(self, fresh_migration_db):
        """data_permission_rules resource_type=NULL → 跳过"""
        from meta.migrations.migrate_dimension_scopes_to_v2 import up_conn

        conn = fresh_migration_db
        conn.execute(
            "INSERT INTO data_permission_rules "
            "(role_id, resource_type, condition, permission_level, is_denied) "
            "VALUES (?, NULL, ?, ?, ?)",
            (10, "status='active'", 'read', 0),
        )
        conn.commit()

        stats = up_conn(conn)
        assert stats['permission_rules'] == 0

    def test_empty_old_tables(self, fresh_migration_db):
        """旧表为空时迁移正常完成"""
        from meta.migrations.migrate_dimension_scopes_to_v2 import up_conn

        stats = up_conn(fresh_migration_db)
        assert stats['dimension_scopes'] == 0
        assert stats['permission_rules'] == 0
        assert stats['skipped'] == 0

    def test_missing_old_tables(self, fresh_migration_db):
        """旧表不存在时迁移正常跳过 (向后兼容)"""
        from meta.migrations.migrate_dimension_scopes_to_v2 import up_conn

        conn = fresh_migration_db
        conn.execute("DROP TABLE role_dimension_scopes")
        conn.execute("DROP TABLE data_permission_rules")
        conn.commit()

        stats = up_conn(conn)
        assert stats['dimension_scopes'] == 0
        assert stats['permission_rules'] == 0


# ============================================================================
# 3. 迁移 → 推导 E2E 集成
# ============================================================================

class TestMigrationToDerivationE2E:
    """迁移后立即推导, 验证数据完整性"""

    def test_migrated_rules_can_be_derived(self, legacy_sqlite_db_path):
        """迁移后的 v2 规则可被推导管道处理"""
        from meta.migrations.migrate_dimension_scopes_to_v2 import up
        from meta.core.derivation_pipeline import PermissionDerivationPipeline
        from meta.core.effective_intent_dao import EffectiveIntentDAO

        # 准备数据
        conn = sqlite3.connect(legacy_sqlite_db_path)
        _insert_dim_scope(conn, 1, 'domain', 'include', [1, 2, 3])
        _insert_perm_rule(conn, 1, 'product', "status = 'active'", 'read', 0)
        conn.commit()
        conn.close()

        # 迁移
        stats = up(legacy_sqlite_db_path)
        assert stats['dimension_scopes'] >= 1
        assert stats['permission_rules'] >= 1

        # 推导
        dao = EffectiveIntentDAO(legacy_sqlite_db_path)
        pipeline = PermissionDerivationPipeline(db_path=legacy_sqlite_db_path, dao=dao)
        result = pipeline.derive(permission_set_id=1)

        # 应该生成 Intents
        assert result['intent_count'] > 0
        assert result['rules_processed'] > 0
        assert 'read' in result['actions']

        conn = sqlite3.connect(legacy_sqlite_db_path)
        count = conn.execute(
            "SELECT COUNT(*) FROM permission_set_effective_intents WHERE permission_set_id = 1"
        ).fetchone()[0]
        assert count > 0
        conn.close()

    def test_migrated_data_scope_correctness(self, legacy_sqlite_db_path):
        """迁移后的 data_scope 可被 EffectiveIntentChecker 正确求值"""
        from meta.migrations.migrate_dimension_scopes_to_v2 import up
        from meta.core.derivation_pipeline import PermissionDerivationPipeline
        from meta.core.effective_intent_dao import EffectiveIntentDAO
        from meta.core.effective_intent_checker import EffectiveIntentChecker

        # 准备数据: permission_set 1 有 domain=[1,2] 权限
        conn = sqlite3.connect(legacy_sqlite_db_path)
        _insert_dim_scope(conn, 1, 'domain', 'include', [1, 2])
        # 业务对象表
        conn.executescript('''
            CREATE TABLE domains (id INTEGER PRIMARY KEY, code TEXT);
            INSERT INTO domains VALUES (1, 'D1'), (2, 'D2'), (3, 'D3');
        ''')
        conn.commit()
        conn.close()

        # 迁移 + 推导
        up(legacy_sqlite_db_path)
        dao = EffectiveIntentDAO(legacy_sqlite_db_path)
        pipeline = PermissionDerivationPipeline(db_path=legacy_sqlite_db_path, dao=dao)
        pipeline.derive(permission_set_id=1)

        # 检查权限
        checker = EffectiveIntentChecker(db_path=legacy_sqlite_db_path)
        r1 = checker.check(role_id=1, bo_id='domain', action_name='read',
                           record_id=1, user_id=999)
        r3 = checker.check(role_id=1, bo_id='domain', action_name='read',
                           record_id=3, user_id=999)
        assert r1 is not None
        assert r3 is not None

        intents = dao.get_for_bo_action(1, 'domain', 'read')
        assert len(intents) >= 1
        data_scope = json.loads(intents[0]['data_scope'])
        assert 'include' in data_scope
        assert len(data_scope['include']) >= 1
        assert data_scope['include'][0]['field'] == 'domain_id'
        assert data_scope['include'][0]['value'] == [1, 2]


# ============================================================================
# 4. _migrations 表版本记录
# ============================================================================

class TestMigrationVersionRecording:
    """_migrations 表版本记录"""

    def test_migration_version_recorded(self, fresh_migration_db):
        """迁移后 _migrations 表有版本记录"""
        from meta.migrations.migrate_dimension_scopes_to_v2 import (
            up_conn, MIGRATION_VERSION, MIGRATION_NAME)

        conn = fresh_migration_db
        up_conn(conn)

        row = conn.execute(
            "SELECT version, name FROM _migrations WHERE version = ?",
            [MIGRATION_VERSION],
        ).fetchone()
        assert row is not None
        assert row[1] == MIGRATION_NAME

    def test_migration_version_idempotent(self, fresh_migration_db):
        """多次迁移只记录一次版本 (幂等写入)"""
        from meta.migrations.migrate_dimension_scopes_to_v2 import (
            up_conn, MIGRATION_VERSION)

        conn = fresh_migration_db
        up_conn(conn)
        up_conn(conn)

        count = conn.execute(
            "SELECT COUNT(*) FROM _migrations WHERE version = ?",
            [MIGRATION_VERSION],
        ).fetchone()[0]
        assert count == 1


# ============================================================================
# 5. 幂等清理: down + up 应等同首次迁移
# ============================================================================

class TestMigrationIdempotentCleanup:
    """down + up 等同首次迁移 (干净重跑)"""

    def test_down_then_up_equals_first_migration(self, fresh_migration_db):
        """down + up 后的记录数等于首次 up"""
        from meta.migrations.migrate_dimension_scopes_to_v2 import up_conn, down_conn

        conn = fresh_migration_db
        _insert_dim_scope(conn, 1, 'domain', 'include', [1, 2])
        _insert_perm_rule(conn, 10, 'product', "status='active'", 'read', 0)
        conn.commit()

        stats1 = up_conn(conn)
        count1 = conn.execute(
            "SELECT COUNT(*) FROM permission_rules_v2 WHERE source LIKE 'migrated_%'"
        ).fetchone()[0]

        down_conn(conn)
        count_after_down = conn.execute(
            "SELECT COUNT(*) FROM permission_rules_v2 WHERE source LIKE 'migrated_%'"
        ).fetchone()[0]
        assert count_after_down == 0

        stats2 = up_conn(conn)
        count2 = conn.execute(
            "SELECT COUNT(*) FROM permission_rules_v2 WHERE source LIKE 'migrated_%'"
        ).fetchone()[0]

        assert count2 == count1
        assert stats2['dimension_scopes'] == stats1['dimension_scopes']
        assert stats2['permission_rules'] == stats1['permission_rules']

    def test_double_up_duplicates_records(self, fresh_migration_db):
        """连续两次 up (不 down) 会产生重复记录 (已知行为)"""
        from meta.migrations.migrate_dimension_scopes_to_v2 import up_conn

        conn = fresh_migration_db
        _insert_dim_scope(conn, 1, 'domain', 'include', [1])
        conn.commit()

        up_conn(conn)
        count1 = conn.execute(
            "SELECT COUNT(*) FROM permission_rules_v2 WHERE source = 'migrated_dim_scope'"
        ).fetchone()[0]

        up_conn(conn)
        count2 = conn.execute(
            "SELECT COUNT(*) FROM permission_rules_v2 WHERE source = 'migrated_dim_scope'"
        ).fetchone()[0]

        assert count2 == count1 * 2

    def test_recommended_workflow_down_then_up(self, fresh_migration_db):
        """推荐工作流: 每次迁移前先 down, 避免重复"""
        from meta.migrations.migrate_dimension_scopes_to_v2 import up_conn, down_conn

        conn = fresh_migration_db
        _insert_dim_scope(conn, 1, 'domain', 'include', [1])
        conn.commit()

        down_conn(conn)
        up_conn(conn)
        count1 = conn.execute(
            "SELECT COUNT(*) FROM permission_rules_v2 WHERE source = 'migrated_dim_scope'"
        ).fetchone()[0]

        down_conn(conn)
        up_conn(conn)
        count2 = conn.execute(
            "SELECT COUNT(*) FROM permission_rules_v2 WHERE source = 'migrated_dim_scope'"
        ).fetchone()[0]

        assert count1 == count2
