# ALLOW_SQLITE_SYNTAX: PRAGMA table_info 经 compat conn 翻译为 PG information_schema，默认值断言保持方言中性
# ALLOW_RAW_SQL: O4 会员元数据契约测试在独立临时库直查 DDL/枚举/触发器/部分唯一索引（v593）
# -*- coding: utf-8 -*-
"""全渠道 O4 会员元数据/迁移契约测试（O4-T1）。

校验:
  1. 7 个会员 BO YAML 可加载、生成 DDL 与 v593 迁移 DDL 逐字一致（归一化空白）；
  2. 生成 schema 文件含 7 张表 DDL 与索引（含部分唯一索引）；
  3. 11 组 locked 枚举三处一致（YAML enum_values ↔ 迁移 NEW_ENUMS ↔ DDL CHECK）；
     channel_code 复用统一枚举，不在 NEW_ENUMS 重复种子；
  4. 21 个权限码种子与 YAML seeds.permissions 一致；
  5. YAML 守卫均已在 guard_registry 注册；
  6. 迁移可重复执行、verify 通过、只追加触发器生效、部分唯一索引生效；
  7. 等级默认配置 / 能力矩阵（默认 unsupported）/ member_earn 规则 / 会员菜单种子；
  8. 可回滚。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
import yaml

from meta.core.guard_registry import GUARDS
from meta.core.omni_rules_dsl import validate_action, validate_condition
from meta.core.schema_generator import SchemaGenerator
from meta.core.yaml_loader import get_yaml_schema_dir, register_from_directory
from meta.migrations import v593__omni_member_metadata as v593
from meta.migrations import v595__omni_member_attribution as v595
from meta.tests.test_db_support import new_compat_conn

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    monkeypatch.setenv('TENANT_GUARD_STRICT', '0')
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)

REPO_ROOT = Path(__file__).resolve().parents[3]
SCHEMA_DIR = REPO_ROOT / 'meta' / 'schemas'

TABLE_BY_OBJECT = {
    'member_account': 'member_accounts',
    'member_identity': 'member_identities',
    'member_tier': 'member_tiers',
    'member_growth_ledger': 'member_growth_ledgers',
    'member_consent': 'member_consents',
    'member_merge_log': 'member_merge_logs',
    'member_channel_capability': 'member_channel_capabilities',
}

SCHEMA_FILES = {
    object_id: SCHEMA_DIR / ('%s.yaml' % object_id)
    for object_id in TABLE_BY_OBJECT
}

REUSED_ENUM_IDS = {'channel_code'}


def _norm(text: str) -> str:
    return ' '.join(str(text or '').split())


def _yaml(object_id: str) -> dict:
    with open(SCHEMA_FILES[object_id], 'r', encoding='utf-8') as stream:
        return yaml.safe_load(stream)


def _table_ddl(table: str) -> str:
    marker = 'CREATE TABLE IF NOT EXISTS %s (' % table
    return [_norm(sql) for sql in v593.TABLE_SQLS
            if marker in _norm(sql)][0]


def test_yaml_files_load_and_declarations_basic():
    for object_id, path in SCHEMA_FILES.items():
        data = _yaml(object_id)
        assert data['id'] == object_id
        assert data['table_name'] == TABLE_BY_OBJECT[object_id]
        assert data['tenancy'] == 'tenant'
        assert data['ui_view_config']['skip_auto_menu'] is True
        for guard in data.get('guards', []):
            assert guard['name'] in GUARDS, guard['name']
    profile = _yaml('member_account')
    assert profile['document']['state_field'] == 'status'
    actions = {item['action'] for item in profile['transitions']}
    assert actions == {'merge_into', 'unmerge', 'freeze', 'unfreeze', 'close'}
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
        assert _norm(ddl) == _norm(_table_ddl(table)), \
            'migration DDL drift: %s' % table
        assert _norm(ddl) in normalized_file, \
            'generated_schema.sql missing %s' % table
        for index_sql in generator.generate_create_index(meta_object):
            assert _norm(index_sql) in normalized_file, index_sql
            assert any(_norm(sql) == _norm(index_sql)
                       for sql in v593.INDEX_SQLS), index_sql
    # 部分唯一索引：仅 active 状态参与唯一约束
    partial = [sql for sql in v593.INDEX_SQLS
               if 'uidx_mi_active_identity' in sql][0]
    assert 'UNIQUE' in partial and "WHERE status = 'active'" in partial


def test_locked_enums_three_way_consistent():
    seed_enums = {item[0]: [value[0] for value in item[3]]
                  for item in v593.NEW_ENUMS}
    assert not (set(seed_enums) & REUSED_ENUM_IDS), \
        'channel_code 等统一枚举不得在 v593 重复种子'
    declared = {}
    for object_id in TABLE_BY_OBJECT:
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
            if enum_type_id in REUSED_ENUM_IDS:
                assert enum_type_id not in seed_enums
                continue
            assert enum_type_id in seed_enums, enum_type_id
            if enum_type_id in declared:
                assert declared[enum_type_id] == codes, enum_type_id
            declared[enum_type_id] = codes
    assert set(declared) == set(seed_enums)
    for enum_type_id, codes in declared.items():
        assert set(codes) == set(seed_enums[enum_type_id]), enum_type_id
    # 三处一致：YAML 枚举值必须落入 DDL CHECK IN 字面量
    for object_id, table in TABLE_BY_OBJECT.items():
        data = _yaml(object_id)
        ddl = _table_ddl(table)
        for field in data.get('fields', []):
            values = field.get('enum_values')
            if not values:
                continue
            codes = values if not isinstance(values[0], dict) else \
                [value.get('value') for value in values]
            literal = ', '.join("'%s'" % code for code in codes)
            assert literal in ddl, (table, field['id'])


def test_permissions_seed_matches_yaml():
    declared = set()
    for object_id in TABLE_BY_OBJECT:
        data = _yaml(object_id)
        declared.update((data.get('seeds') or {}).get('permissions') or [])
    attr = yaml.safe_load(
        (SCHEMA_DIR / 'member_attribution.yaml').read_text(encoding='utf-8'))
    declared.update((attr.get('seeds') or {}).get('permissions') or [])
    seeded = {code for code, _, _ in v593.PERMISSION_SEED}
    extra = {code for code, _, _ in v595.PERMISSION_SEED}
    assert declared == seeded | extra, declared ^ (seeded | extra)
    assert len(v593.PERMISSION_SEED) == 21
    assert len(v595.PERMISSION_SEED) == 3


def test_guard_names_registered():
    for object_id in TABLE_BY_OBJECT:
        data = _yaml(object_id)
        for guard in data.get('guards', []):
            assert guard['name'] in GUARDS, guard['name']


def test_member_earn_rule_seeds_valid_dsl():
    for _key, _name, _priority, condition, action in v593.MEMBER_EARN_RULES:
        assert validate_condition('member_earn', condition) == [], condition
        assert validate_action('member_earn', action) == [], action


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
CREATE TABLE menus (
    id INTEGER PRIMARY KEY,
    menu_code TEXT UNIQUE NOT NULL,
    menu_name TEXT NOT NULL,
    menu_path TEXT,
    page_type TEXT DEFAULT 'object_list',
    object_types TEXT,
    primary_object_type TEXT,
    bo_bindings TEXT,
    required_permissions TEXT,
    required_any_permission INTEGER DEFAULT 0,
    description TEXT,
    sort_order INTEGER DEFAULT 0,
    is_active INTEGER DEFAULT 1,
    show_in_sidebar INTEGER DEFAULT 1,
    auto_generated INTEGER DEFAULT 0
);
CREATE TABLE order_processing_rules (
    id INTEGER PRIMARY KEY,
    rule_key TEXT NOT NULL,
    name TEXT NOT NULL,
    rule_type TEXT NOT NULL,
    channel TEXT NOT NULL DEFAULT 'all',
    shop_id INTEGER,
    priority INTEGER NOT NULL DEFAULT 100,
    condition TEXT NOT NULL,
    action TEXT NOT NULL,
    is_stop_on_match INTEGER NOT NULL DEFAULT 0,
    valid_from TEXT,
    valid_to TEXT,
    is_enabled INTEGER NOT NULL DEFAULT 1,
    version INTEGER NOT NULL DEFAULT 1,
    description TEXT,
    created_at TEXT,
    updated_at TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
"""


def _prepare_db(tmp_path: Path):
    conn = new_compat_conn('omni_v593.db', tmp_path=tmp_path)
    conn.executescript(BASE_DDL)
    conn.commit()
    return conn


def test_migration_idempotent_verify_trigger_partial_index_and_seeds(tmp_path):
    conn = _prepare_db(tmp_path)
    try:
        assert v593.migrate_conn(conn) is True
        conn.commit()
        assert v593.verify_conn(conn) is True

        # 幂等重跑
        assert v593.migrate_conn(conn) is True
        conn.commit()
        assert v593.verify_conn(conn) is True

        # 7 表 / 触发器 / 枚举 / 权限 / 种子计数
        for table in v593.TABLES:
            assert conn.schema_has_table(table), table
        assert conn.execute('SELECT COUNT(*) FROM permissions')\
            .fetchone()[0] == len(v593.PERMISSION_SEED)
        enum_count = conn.execute(
            'SELECT COUNT(*) FROM enum_values').fetchone()[0]
        assert enum_count == len(sum((item[3] for item in v593.NEW_ENUMS), ()))
        assert conn.execute(
            'SELECT COUNT(*) FROM member_tiers WHERE tenant_id=1')\
            .fetchone()[0] == len(v593.TIER_SEED)
        tiers = {row[0]: (row[1], row[2]) for row in conn.execute(
            'SELECT tier_code, rank, min_growth FROM member_tiers').fetchall()}
        assert tiers == {'normal': (1, 0.0), 'silver': (2, 1000.0),
                         'gold': (3, 5000.0)}
        assert conn.execute(
            'SELECT COUNT(*) FROM member_channel_capabilities')\
            .fetchone()[0] == len(v593.CAPABILITY_SEED)
        assert conn.execute(
            "SELECT COUNT(*) FROM order_processing_rules "
            "WHERE rule_type='member_earn'")\
            .fetchone()[0] == len(v593.MEMBER_EARN_RULES)
        assert conn.execute(
            "SELECT COUNT(*) FROM menus WHERE menu_code='omni_member_center'")\
            .fetchone()[0] == 1

        # 只追加触发器：ledger / merge_log INSERT 可，UPDATE/DELETE 被拒
        conn.execute(
            "INSERT INTO member_growth_ledgers (member_id, change_type, "
            "points_delta, growth_delta, biz_key, source_doc_type, occurred_at, "
            "created_at, tenant_id) VALUES (1, 'earn', 10, 10, 'order:1:earn', "
            "'sales_order', '2026-12-15 10:00:00', '2026-12-15 10:00:00', 1)")
        conn.commit()
        with pytest.raises(sqlite3.DatabaseError, match='append-only'):
            conn.execute('UPDATE member_growth_ledgers SET points_delta = 99')
        conn.rollback()
        with pytest.raises(sqlite3.DatabaseError, match='append-only'):
            conn.execute('DELETE FROM member_growth_ledgers')
        conn.rollback()
        conn.execute(
            "INSERT INTO member_merge_logs (action, survivor_member_id, "
            "merged_member_id, reason, occurred_at, created_at, tenant_id) "
            "VALUES ('merge', 1, 2, 'same phone', '2026-12-15 10:00:00', "
            "'2026-12-15 10:00:00', 1)")
        conn.commit()
        with pytest.raises(sqlite3.DatabaseError, match='append-only'):
            conn.execute("UPDATE member_merge_logs SET reason = 'x'")
        conn.rollback()
        with pytest.raises(sqlite3.DatabaseError, match='append-only'):
            conn.execute('DELETE FROM member_merge_logs')
        conn.rollback()

        # 部分唯一索引：active 同元组重复被拒；unbound 可重复
        conn.execute(
            "INSERT INTO member_identities (member_id, identity_type, "
            "identity_value_hash, identity_value_mask, channel, status, "
            "created_at, tenant_id) VALUES (1, 'phone', 'h1', '138****0000', "
            "'global', 'active', '2026-12-15 10:00:00', 1)")
        conn.commit()
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO member_identities (member_id, identity_type, "
                "identity_value_hash, identity_value_mask, channel, status, "
                "created_at, tenant_id) VALUES (2, 'phone', 'h1', '138****0000', "
                "'global', 'active', '2026-12-15 10:00:00', 1)")
        conn.rollback()
        conn.execute(
            "INSERT INTO member_identities (member_id, identity_type, "
            "identity_value_hash, identity_value_mask, channel, status, "
            "created_at, tenant_id) VALUES (1, 'phone', 'h1', '138****0000', "
            "'global', 'unbound', '2026-12-15 10:00:00', 1)")
        conn.execute(
            "INSERT INTO member_identities (member_id, identity_type, "
            "identity_value_hash, identity_value_mask, channel, status, "
            "created_at, tenant_id) VALUES (2, 'phone', 'h1', '138****0000', "
            "'global', 'unbound', '2026-12-15 10:00:00', 1)")
        conn.commit()

        assert v593.rollback_conn(conn) is True
        conn.commit()
        for table in v593.TABLES:
            assert not conn.schema_has_table(table), table
        assert conn.execute('SELECT COUNT(*) FROM permissions').fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM order_processing_rules WHERE "
            "rule_type='member_earn'").fetchone()[0] == 0
        assert v593.verify_conn(conn) is False
    finally:
        conn.close()


def test_capability_matrix_defaults_unsupported(tmp_path):
    conn = _prepare_db(tmp_path)
    try:
        assert v593.migrate_conn(conn) is True
        conn.commit()
        platform_channels = [row[0] for row in conn.execute(
            "SELECT DISTINCT channel_code FROM member_channel_capabilities "
            "WHERE channel_code NOT IN ('global', 'pos', 'web', 'miniprogram')"
        ).fetchall()]
        assert platform_channels
        for channel in platform_channels:
            bad = conn.execute(
                "SELECT capability, support_status FROM "
                "member_channel_capabilities WHERE channel_code=? AND "
                "support_status != 'unsupported'", (channel,)).fetchall()
            assert bad == [], (channel, bad)
            notes = conn.execute(
                "SELECT COUNT(*) FROM member_channel_capabilities WHERE "
                "channel_code=? AND (limitation_note IS NULL OR "
                "limitation_note = '')", (channel,)).fetchone()[0]
            assert notes == 0, channel
        # 表默认值即 unsupported（PG 为 'unsupported'::character varying）
        row = conn.execute(
            "PRAGMA table_info('member_channel_capabilities')").fetchall()
        status_col = [item for item in row if item[1] == 'support_status'][0]
        assert str(status_col[4] or '').startswith("'unsupported'"), status_col
    finally:
        conn.close()
