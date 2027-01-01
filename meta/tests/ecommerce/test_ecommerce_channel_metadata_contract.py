# ALLOW_RAW_SQL: 元数据契约测试在独立临时库直查 DDL/枚举/触发器（v587）
# -*- coding: utf-8 -*-
"""B2C 电商 P0 元数据/迁移契约测试（P0-T1 / P0-T6）。"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
import yaml

from meta.core.guard_registry import GUARDS
from meta.core.schema_generator import SchemaGenerator
from meta.core.yaml_loader import get_yaml_schema_dir, register_from_directory
from meta.migrations import v587__ecommerce_channel_metadata as v587
from meta.tests.test_db_support import new_compat_conn

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[3]
SCHEMA_DIR = REPO_ROOT / 'meta' / 'schemas'

OBJECTS = {
    'channel_shop': ('channel_shops', v587.NEW_ENUMS and 'channel_shop_status'),
    'channel_inbound_event': ('channel_inbound_events', 'channel_inbound_event_status'),
    'channel_order_raw': ('channel_order_raws', 'channel_order_raw_parse_status'),
    'channel_order_ext': ('channel_order_exts', None),
    'channel_listing': ('channel_listings', 'channel_listing_sync_status'),
}


def _norm(text: str) -> str:
    return ' '.join(str(text or '').split())


def _yaml(object_id: str) -> dict:
    path = SCHEMA_DIR / ('%s.yaml' % object_id)
    return yaml.safe_load(path.read_text(encoding='utf-8'))


def test_yaml_basic_declarations_and_guards():
    for object_id, (table, _) in OBJECTS.items():
        data = _yaml(object_id)
        assert data['id'] == object_id and data['table_name'] == table
        assert data['tenancy'] == 'tenant'
        assert data['org_scope']['mode'] == 'global'
        assert data['ui_view_config']['skip_auto_menu'] is True
        for guard in data.get('guards', []):
            assert guard['name'] in GUARDS, guard['name']
    shop = _yaml('channel_shop')
    assert shop['document']['state_field'] == 'status'
    assert {t['action'] for t in shop['transitions']} == {
        'activate', 'auth_expire', 'ren_authorize', 'disable'}


def test_generated_ddl_matches_migration_and_snapshot():
    register_from_directory(get_yaml_schema_dir())
    from meta import get_meta_object
    generator = SchemaGenerator('sqlite')
    snapshot = _norm((SCHEMA_DIR / 'generated_schema.sql').read_text(
        encoding='utf-8'))
    for object_id, (table, _) in OBJECTS.items():
        meta_object = get_meta_object(object_id)
        assert meta_object is not None, object_id
        ddl = generator.generate_create_table(meta_object)
        assert any(_norm(sql) == _norm(ddl) for sql in v587.TABLE_SQLS), \
            'migration DDL drift: %s' % table
        assert _norm(ddl) in snapshot, 'generated_schema missing %s' % table
        for index_sql in generator.generate_create_index(meta_object):
            assert any(_norm(sql) == _norm(index_sql)
                       for sql in v587.INDEX_SQLS), index_sql
            assert _norm(index_sql) in snapshot, index_sql


def test_locked_enums_twelve_groups_three_way_consistent():
    assert len(v587.NEW_ENUMS) == 12
    seed = {item[0]: [value[0] for value in item[3]]
            for item in v587.NEW_ENUMS}
    declared = {}
    for object_id in OBJECTS:
        data = _yaml(object_id)
        ddl = [sql for sql in v587.TABLE_SQLS
               if OBJECTS[object_id][0] in sql][0]
        for field in data.get('fields', []):
            values = field.get('enum_values')
            if not values:
                continue
            codes = values if not isinstance(values[0], dict) else \
                [item.get('value') for item in values]
            enum_id = ((field.get('value_help') or {}).get('source') or {}
                       ).get('enum_type_id')
            assert enum_id, field['id']
            declared[enum_id] = codes
            expected = '%s IN (%s)' % (
                field['db_column'],
                ', '.join("'%s'" % code for code in codes))
            assert expected in _norm(ddl), expected
    assert set(declared) == set(seed)
    for enum_id, codes in declared.items():
        assert set(codes) == set(seed[enum_id]), enum_id
    assert 'global' in seed['channel_code'] and 'taobao' in seed['channel_code']


def test_permissions_and_unique_indexes():
    codes = {item[0] for item in v587.PERMISSION_SEED}
    assert len(codes) == 20
    yaml_codes = set()
    for object_id in OBJECTS:
        data = _yaml(object_id)
        yaml_codes.update((data.get('seeds') or {}).get('permissions') or [])
    assert codes == yaml_codes
    joined = '\n'.join(v587.INDEX_SQLS)
    for name in (
            'uidx_cs_shop ON channel_shops(tenant_id, channel_code, external_shop_id)',
            'uidx_cie_event ON channel_inbound_events(tenant_id, shop_id, external_event_id)',
            'uidx_cor_key ON channel_order_raws(tenant_id, shop_id, raw_type, external_order_no, raw_payload_version)',
            'uidx_coe_order ON channel_order_exts(tenant_id, sales_order_id)',
            'uidx_coe_ext ON channel_order_exts(tenant_id, shop_id, external_order_no)',
            'uidx_cl_item ON channel_listings(tenant_id, shop_id, item_id)',
            'uidx_cl_sku ON channel_listings(tenant_id, shop_id, external_sku_id)'):
        assert name in joined, name


BASE_DDL = """
CREATE TABLE enum_types (
    id TEXT PRIMARY KEY, name TEXT, category TEXT, mutability TEXT,
    dimension_schema TEXT, description TEXT, created_at TEXT
);
CREATE TABLE enum_values (
    enum_type_id TEXT NOT NULL, code TEXT NOT NULL, name TEXT, name_en TEXT,
    sort_order INTEGER, is_active INTEGER DEFAULT 1, is_system INTEGER DEFAULT 0,
    created_at TEXT, PRIMARY KEY (enum_type_id, code)
);
CREATE TABLE permissions (
    code TEXT PRIMARY KEY, name TEXT, resource_type TEXT, action TEXT
);
"""


def test_migration_idempotent_triggers_verify_and_rollback(tmp_path):
    conn = new_compat_conn('ecom_v587.db', tmp_path=tmp_path)
    try:
        conn.executescript(BASE_DDL)
        conn.commit()
        assert v587.migrate_conn(conn) is True
        conn.commit()
        assert v587.verify_conn(conn) is True
        assert v587.migrate_conn(conn) is True  # 幂等重跑
        conn.commit()
        assert v587.verify_conn(conn) is True
        assert conn.execute('SELECT COUNT(*) FROM permissions').fetchone()[0] == 20
        enum_values = conn.execute(
            'SELECT COUNT(*) FROM enum_values').fetchone()[0]
        assert enum_values == len(sum((item[3] for item in v587.NEW_ENUMS), ()))

        # raw 版本行：插入成功；改核心证据列/删除被拒；parse_status 可流转
        conn.execute(
            "INSERT INTO channel_order_raws (shop_id, raw_type, external_order_no, "
            "raw_payload, raw_payload_hash, raw_payload_version, parse_status, "
            "fetched_at, tenant_id) VALUES (1, 'order', 'O-1', '{}', 'h1', 1, "
            "'received', '2026-12-15 10:00:00', 1)")
        conn.commit()
        with pytest.raises(sqlite3.DatabaseError, match='immutable'):
            conn.execute("UPDATE channel_order_raws SET raw_payload = '{\"x\":1}'")
        conn.rollback()
        with pytest.raises(sqlite3.DatabaseError, match='append-only'):
            conn.execute('DELETE FROM channel_order_raws')
        conn.rollback()
        conn.execute("UPDATE channel_order_raws SET parse_status = 'superseded'")
        conn.commit()
        # event payload 只读；状态字段可更新
        conn.execute(
            "INSERT INTO channel_inbound_events (shop_id, event_type, "
            "external_event_id, payload_hash, payload, status, received_at, "
            "tenant_id) VALUES (1, 'order_push', 'E-1', 'h', '{}', 'received', "
            "'2026-12-15 10:00:00', 1)")
        conn.commit()
        with pytest.raises(sqlite3.DatabaseError, match='immutable'):
            conn.execute("UPDATE channel_inbound_events SET payload = '{\"y\":2}'")
        conn.rollback()
        conn.execute("UPDATE channel_inbound_events SET status = 'processed', "
                     "processed_at = '2026-12-15 10:01:00'")
        conn.commit()

        assert v587.rollback_conn(conn) is True
        conn.commit()
        for table in v587.TABLES:
            assert not conn.schema_has_table(table), table
        assert v587.verify_conn(conn) is False
    finally:
        conn.close()
