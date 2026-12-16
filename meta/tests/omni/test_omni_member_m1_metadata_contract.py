# ALLOW_RAW_SQL: M1 会员归属元数据契约测试在独立临时库直查 DDL/枚举/触发器/索引（v589）
# -*- coding: utf-8 -*-
"""M1 会员归属留痕元数据/迁移契约测试（MP-T16）。

校验:
  1. member_attribution.yaml 可加载、生成 DDL 与 v589 迁移 DDL 逐字一致（归一化空白）；
  2. 生成 schema 文件含 member_attributions DDL 与全部索引；
  3. 2 组 locked 枚举三处一致（YAML ↔ v589.NEW_ENUMS ↔ DDL CHECK）；
     channel 复用 channel_code，不在 NEW_ENUMS 重复种子；
  4. 权限增量 3 项种子与 YAML seeds.permissions 一致；
  5. YAML 守卫均已在 guard_registry 注册；
  6. 迁移可重复执行、verify 通过、append-only 触发器拒 UPDATE/DELETE、唯一索引生效；
  7. 可回滚。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
import yaml

from meta.core.guard_registry import GUARDS
from meta.core.schema_generator import SchemaGenerator
from meta.core.yaml_loader import get_yaml_schema_dir, register_from_directory
from meta.migrations import v589__omni_member_attribution as v589

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[3]
SCHEMA_DIR = REPO_ROOT / 'meta' / 'schemas'
SCHEMA_FILE = SCHEMA_DIR / 'member_attribution.yaml'
TABLE = 'member_attributions'
REUSED_ENUM_IDS = {'channel_code'}


def _norm(text: str) -> str:
    return ' '.join(str(text or '').split())


def _yaml() -> dict:
    with open(SCHEMA_FILE, 'r', encoding='utf-8') as stream:
        return yaml.safe_load(stream)


def _table_ddl() -> str:
    marker = 'CREATE TABLE IF NOT EXISTS %s (' % TABLE
    return [_norm(sql) for sql in v589.TABLE_SQLS
            if marker in _norm(sql)][0]


def test_yaml_loads_and_declarations_basic():
    data = _yaml()
    assert data['id'] == 'member_attribution'
    assert data['table_name'] == TABLE
    assert data['tenancy'] == 'tenant'
    assert data['ui_view_config']['skip_auto_menu'] is True
    for guard in data.get('guards', []):
        assert guard['name'] in GUARDS, guard['name']
    fields = {field['id'] for field in data['fields']}
    assert {'member_id', 'action', 'shop_id', 'staff_ref', 'channel',
            'source_doc_type', 'source_doc_id', 'reason', 'biz_key',
            'occurred_at', 'created_at'} <= fields


def test_generated_ddl_matches_migration_ddl():
    register_from_directory(get_yaml_schema_dir())
    from meta import get_meta_object
    meta_object = get_meta_object('member_attribution')
    assert meta_object is not None
    generator = SchemaGenerator('sqlite')
    ddl = generator.generate_create_table(meta_object)
    assert _norm(ddl) == _norm(_table_ddl())
    generated_file = (SCHEMA_DIR / 'generated_schema.sql').read_text(
        encoding='utf-8')
    normalized_file = _norm(generated_file)
    assert _norm(ddl) in normalized_file
    generated_indexes = generator.generate_create_index(meta_object)
    assert generated_indexes
    for index_sql in generated_indexes:
        assert _norm(index_sql) in normalized_file, index_sql
        assert any(_norm(sql) == _norm(index_sql)
                   for sql in v589.INDEX_SQLS), index_sql


def test_locked_enums_three_way_consistent():
    data = _yaml()
    seed_enums = {item[0]: [value[0] for value in item[3]]
                  for item in v589.NEW_ENUMS}
    assert not (set(seed_enums) & REUSED_ENUM_IDS)
    declared = {}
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
        if enum_type_id in REUSED_ENUM_IDS:
            assert enum_type_id not in seed_enums
            continue
        assert enum_type_id in seed_enums, enum_type_id
        declared[enum_type_id] = codes
    assert set(declared) == set(seed_enums)
    ddl = _table_ddl()
    for enum_type_id, codes in declared.items():
        assert set(codes) == set(seed_enums[enum_type_id]), enum_type_id
        literal = ', '.join("'%s'" % code for code in codes)
        assert literal in ddl, enum_type_id


def test_permissions_seed_matches_yaml():
    data = _yaml()
    declared = set((data.get('seeds') or {}).get('permissions') or [])
    account = yaml.safe_load(
        (SCHEMA_DIR / 'member_account.yaml').read_text(encoding='utf-8'))
    account_declared = set(
        (account.get('seeds') or {}).get('permissions') or [])
    seeded = {code for code, _, _ in v589.PERMISSION_SEED}
    assert 'member_account:resolve' in account_declared
    assert declared | account_declared >= seeded
    assert (declared | (account_declared & seeded)) == seeded
    assert len(v589.PERMISSION_SEED) == 3
    assert seeded == {
        'member_account:resolve',
        'member_attribution:read',
        'member_attribution:create',
    }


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
CREATE TABLE member_accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    member_no TEXT
);
CREATE TABLE locations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT
);
"""


def _prepare_db(tmp_path: Path) -> Path:
    db_file = tmp_path / 'omni_v589.db'
    conn = sqlite3.connect(str(db_file))
    conn.executescript(BASE_DDL)
    conn.commit()
    conn.close()
    return db_file


def test_migration_idempotent_verify_trigger_and_unique_index(tmp_path):
    db_file = _prepare_db(tmp_path)
    assert v589.migrate(str(db_file)) is True
    assert v589.verify(str(db_file)) is True

    conn = sqlite3.connect(str(db_file))
    conn.execute('BEGIN IMMEDIATE')
    v589.migrate_conn(conn)
    conn.commit()
    assert v589.verify_conn(conn) is True

    for table in v589.TABLES:
        assert conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
            (table,)).fetchone(), table
    assert conn.execute('SELECT COUNT(*) FROM permissions').fetchone()[0] \
        == len(v589.PERMISSION_SEED)
    assert conn.execute('SELECT COUNT(*) FROM enum_values').fetchone()[0] \
        == len(sum((item[3] for item in v589.NEW_ENUMS), ()))
    for name in v589.TRIGGER_NAMES:
        assert conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='trigger' AND name=?",
            (name,)).fetchone(), name

    # 插入基线数据
    conn.execute("INSERT INTO locations (id, name) VALUES (1, '总店')")
    conn.execute(
        "INSERT INTO member_accounts (id, member_no) VALUES (1, 'M0001')")
    conn.execute(
        "INSERT INTO member_attributions (member_id, action, shop_id, channel, "
        "source_doc_type, biz_key, occurred_at, created_at, tenant_id) VALUES "
        "(1, 'bind', 1, 'pos', 'member_register', 'attr:bind:register:1', "
        "'2026-12-16 10:00:00', '2026-12-16 10:00:00', 1)")
    conn.commit()

    # biz_key 租户内唯一
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO member_attributions (member_id, action, shop_id, "
            "channel, source_doc_type, biz_key, occurred_at, created_at, "
            "tenant_id) VALUES (1, 'bind', 1, 'pos', 'member_register', "
            "'attr:bind:register:1', '2026-12-16 10:00:00', "
            "'2026-12-16 10:00:00', 1)")
    conn.rollback()

    # append-only：拒绝 UPDATE / DELETE
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE member_attributions SET reason='x' WHERE id=1")
    conn.rollback()
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("DELETE FROM member_attributions WHERE id=1")
    conn.rollback()
    conn.close()

    assert v589.rollback(str(db_file)) is True
    conn = sqlite3.connect(str(db_file))
    assert not conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (TABLE,)).fetchone()
    assert conn.execute('SELECT COUNT(*) FROM permissions').fetchone()[0] == 0
    assert conn.execute('SELECT COUNT(*) FROM enum_types').fetchone()[0] == 0
    conn.close()
