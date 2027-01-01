# ALLOW_RAW_SQL: O1 元数据契约测试在独立临时库直查 DDL/枚举/触发器（v586）
# -*- coding: utf-8 -*-
"""全渠道 O1 元数据/迁移契约测试（O1-T1 / O1-T6）。

校验:
  1. 4 个 BO YAML 可加载，生成 DDL 与 v586 迁移 DDL 逐字一致（归一化空白）；
  2. 生成 schema 文件含四张表 DDL 与索引；
  3. locked 枚举三处一致（YAML enum_values ↔ 迁移 NEW_ENUMS ↔ DDL CHECK）；
  4. 权限种子与 YAML seeds.permissions 一致；
  5. YAML 守卫均已在 guard_registry 注册；
  6. 迁移可重复执行、verify 通过、rule_hit_logs 只追加触发器生效、可回滚。
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
import yaml

from meta.core.guard_registry import GUARDS
from meta.core.schema_generator import SchemaGenerator
from meta.core.yaml_loader import get_yaml_schema_dir, register_from_directory
from meta.migrations import v586__omni_policy_metadata as v586
from meta.migrations import v594__omni_validate_rule_type as v594
from meta.tests.test_db_support import new_compat_conn

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[3]
SCHEMA_DIR = REPO_ROOT / 'meta' / 'schemas'

SCHEMA_FILES = {
    'location_fulfillment_profile': SCHEMA_DIR / 'location_fulfillment_profile.yaml',
    'inventory_policy': SCHEMA_DIR / 'inventory_policy.yaml',
    'order_processing_rule': SCHEMA_DIR / 'order_processing_rule.yaml',
    'rule_hit_log': SCHEMA_DIR / 'rule_hit_log.yaml',
}

TABLE_BY_OBJECT = {
    'location_fulfillment_profile': 'location_fulfillment_profiles',
    'inventory_policy': 'inventory_policies',
    'order_processing_rule': 'order_processing_rules',
    'rule_hit_log': 'rule_hit_logs',
}


def _norm(text: str) -> str:
    return ' '.join(str(text or '').split())


def _yaml(object_id: str) -> dict:
    with open(SCHEMA_FILES[object_id], 'r', encoding='utf-8') as stream:
        return yaml.safe_load(stream)


def _effective_table_ddl(table: str) -> str:
    """v594 重建后的表 DDL 优先（order_processing_rules / rule_hit_logs）。"""
    if table in v594.TABLE_DDLS:
        return v594.TABLE_DDLS[table]
    return [sql for sql in v586.TABLE_SQLS if table in sql][0]


def _effective_index_sqls() -> tuple:
    extra = tuple(
        sql for sqls in v594.TABLE_INDEX_SQLS.values() for sql in sqls)
    return tuple(v586.INDEX_SQLS) + extra


def test_yaml_files_load_and_declarations_basic():
    for object_id, path in SCHEMA_FILES.items():
        data = _yaml(object_id)
        assert data['id'] == object_id
        assert data['table_name'] == TABLE_BY_OBJECT[object_id]
        assert data['tenancy'] == 'tenant'
        assert data['ui_view_config']['skip_auto_menu'] is True
        if object_id != 'rule_hit_log':
            assert data['category_config']['create_permission'] == \
                '%s:create' % object_id
        for guard in data.get('guards', []):
            assert guard['name'] in GUARDS, guard['name']
    profile = _yaml('location_fulfillment_profile')
    assert profile['document']['state_field'] == 'status'
    actions = {item['action'] for item in profile['transitions']}
    assert actions == {'pause', 'resume', 'disable', 'enable'}
    assert profile['field_policies']


def test_generated_ddl_matches_migration_ddl():
    register_from_directory(get_yaml_schema_dir())
    from meta import get_meta_object
    generator = SchemaGenerator('sqlite')
    generated_file = (SCHEMA_DIR / 'generated_schema.sql').read_text(
        encoding='utf-8')
    normalized_file = _norm(generated_file)
    for object_id, table in TABLE_BY_OBJECT.items():
        meta_object = get_meta_object(object_id)
        assert meta_object is not None, object_id
        ddl = generator.generate_create_table(meta_object)
        # 迁移中存在与生成器逐字一致（归一化后）的 DDL
        assert _norm(ddl) == _norm(_effective_table_ddl(table)), \
            'migration DDL drift: %s' % table
        assert _norm(ddl) in normalized_file, \
            'generated_schema.sql missing %s' % table
        for index_sql in generator.generate_create_index(meta_object):
            assert _norm(index_sql) in normalized_file, index_sql
            assert any(_norm(sql) == _norm(index_sql)
                       for sql in _effective_index_sqls()), index_sql


def test_locked_enums_three_way_consistent():
    seed_enums = {item[0]: [value[0] for value in item[3]]
                  for item in v586.NEW_ENUMS}
    seed_enums[v594.ENUM_TYPE_ID].extend(
        code for code, _name, _name_en in v594.NEW_ENUM_VALUES)
    declared = {}
    for object_id in SCHEMA_FILES:
        data = _yaml(object_id)
        for field in data.get('fields', []):
            values = field.get('enum_values')
            if not values:
                continue
            if isinstance(values, list) and values and \
                    isinstance(values[0], dict):
                codes = [value.get('value') for value in values]
            else:
                codes = list(values)
            source = ((field.get('value_help') or {}).get('source') or {})
            enum_type_id = source.get('enum_type_id')
            assert enum_type_id, field['id']
            declared[enum_type_id] = codes
    assert set(declared) == set(seed_enums)
    for enum_type_id, codes in declared.items():
        assert set(codes) == set(seed_enums[enum_type_id]), enum_type_id
    # DDL CHECK 覆盖每个枚举字段的每个取值
    for object_id in SCHEMA_FILES:
        data = _yaml(object_id)
        table = TABLE_BY_OBJECT[object_id]
        ddl = _effective_table_ddl(table)
        for field in data.get('fields', []):
            values = field.get('enum_values')
            if not values:
                continue
            codes = values if not isinstance(values[0], dict) else \
                [item.get('value') for item in values]
            expected = '%s IN (%s)' % (
                field['db_column'],
                ', '.join("'%s'" % code for code in codes))
            assert expected in _norm(ddl), expected


def test_permission_seed_matches_yaml():
    yaml_codes = set()
    for object_id in SCHEMA_FILES:
        data = _yaml(object_id)
        yaml_codes.update((data.get('seeds') or {}).get('permissions') or [])
    seed_codes = {item[0] for item in v586.PERMISSION_SEED}
    assert yaml_codes == seed_codes
    assert len(seed_codes) == 17
    assert 'location_fulfillment_profile:pause' in seed_codes
    assert 'rule_hit_log:read' in seed_codes
    assert not any(code.startswith('rule_hit_log:update') for code in seed_codes)


def test_guard_names_registered():
    for object_id in SCHEMA_FILES:
        data = _yaml(object_id)
        for guard in data.get('guards', []):
            assert guard['name'] in GUARDS, guard['name']


BASE_DDL = """
CREATE TABLE enum_types (
    id TEXT PRIMARY KEY,
    name TEXT,
    category TEXT,
    mutability TEXT,
    dimension_schema TEXT,
    description TEXT,
    created_at TEXT
);
CREATE TABLE enum_values (
    enum_type_id TEXT NOT NULL,
    code TEXT NOT NULL,
    name TEXT,
    name_en TEXT,
    sort_order INTEGER,
    is_active INTEGER DEFAULT 1,
    is_system INTEGER DEFAULT 0,
    created_at TEXT,
    PRIMARY KEY (enum_type_id, code)
);
CREATE TABLE permissions (
    code TEXT PRIMARY KEY,
    name TEXT,
    resource_type TEXT,
    action TEXT
);
"""


def test_migration_idempotent_verify_trigger_and_rollback(tmp_path):
    conn = new_compat_conn('omni_v586.db', tmp_path=tmp_path)
    try:
        conn.executescript(BASE_DDL)
        conn.commit()
        assert v586.migrate_conn(conn) is True
        conn.commit()
        assert v586.verify_conn(conn) is True
        assert v586.migrate_conn(conn) is True  # 幂等重跑
        conn.commit()
        assert v586.verify_conn(conn) is True

        assert conn.execute('SELECT COUNT(*) FROM inventory_policies')\
            .fetchone()[0] == 0
        assert conn.execute('SELECT COUNT(*) FROM permissions')\
            .fetchone()[0] == 17
        enum_count = conn.execute(
            'SELECT COUNT(*) FROM enum_values').fetchone()[0]
        assert enum_count == len(sum((item[3] for item in v586.NEW_ENUMS), ()))

        # 只追加触发器：INSERT 可，UPDATE/DELETE 被拒
        conn.execute(
            "INSERT INTO rule_hit_logs (rule_id, rule_version, rule_type, "
            "biz_object_type, biz_object_id, trace_key, is_matched, outcome, "
            "decided_at, tenant_id) VALUES (1, 1, 'route', 'sales_order', 88, "
            "'t:88:route', 1, 'applied', '2026-12-15 10:00:00', 1)")
        conn.commit()
        with pytest.raises(sqlite3.DatabaseError, match='append-only'):
            conn.execute("UPDATE rule_hit_logs SET outcome = 'skipped'")
        conn.rollback()
        with pytest.raises(sqlite3.DatabaseError, match='append-only'):
            conn.execute('DELETE FROM rule_hit_logs')
        conn.rollback()
        # 幂等唯一键：同 (tenant, trace_key, rule_id, rule_version) 重复插入被忽略
        conn.execute(
            "INSERT INTO rule_hit_logs (rule_id, rule_version, rule_type, "
            "biz_object_type, biz_object_id, trace_key, is_matched, outcome, "
            "decided_at, tenant_id) VALUES (1, 1, 'route', "
            "'sales_order', 88, 't:88:route', 1, 'applied', "
            "'2026-12-15 10:00:00', 1) ON CONFLICT DO NOTHING")
        conn.commit()
        assert conn.execute('SELECT COUNT(*) FROM rule_hit_logs')\
            .fetchone()[0] == 1

        assert v586.rollback_conn(conn) is True
        conn.commit()
        for table in v586.TABLES:
            assert not conn.schema_has_table(table), table
        assert conn.execute('SELECT COUNT(*) FROM permissions').fetchone()[0] == 0
        assert v586.verify_conn(conn) is False
    finally:
        conn.close()
