# -*- coding: utf-8 -*-
"""HCM 核心枚举注册（v475）与 YAML 声明一致性回归测试。

覆盖:
  · 五个 HCM YAML 的枚举字段均声明 value_help.source（LINT-2）；
  · 声明的 enum_type_id / 枚举值与 v475 ENUMS 一一对应；
  · v475 migrate 播种、幂等、verify；
  · rollback 只回收本迁移注册的字典。
"""
import pathlib

import pytest
import yaml

pytestmark = pytest.mark.unit

# ALLOW_RAW_SQL: 枚举表结构夹具需直接建最小 enum_types/enum_values，
# 业务 Factory 未覆盖字典表，且不得读写共享 architecture.db。
from meta.migrations import v475__hcm_core_enums as v475
from meta.tests import test_db_support as _tds

SCHEMA_DIR = pathlib.Path(__file__).resolve().parents[3] / 'schemas'

#: YAML 文件 -> {字段 id: 期望的 enum_type_id}
EXPECTED = {
    'org_unit': {
        'org_type': 'hcm_org_unit_type',
        'status': 'hcm_org_unit_status',
    },
    'position': {
        'hiring_status': 'hcm_position_hiring_status',
        'status': 'hcm_position_status',
    },
    'employment': {
        'employment_type': 'hcm_employment_type',
        'status': 'hcm_employment_status',
    },
    'assignment': {
        'assignment_type': 'hcm_assignment_type',
        'status': 'hcm_assignment_status',
        'probation_status': 'hcm_probation_status',
        'source': 'hcm_assignment_source',
    },
    'org_member': {
        'source': 'org_member_source',
        'access_mode': 'org_member_access_mode',
    },
}


def _load(name):
    with open(SCHEMA_DIR / (name + '.yaml'), encoding='utf-8') as f:
        return yaml.safe_load(f)


def _codes(field):
    values = field.get('enum_values') or []
    return [v if isinstance(v, str) else v.get('value') for v in values]


def _field_by_id(schema, field_id):
    for field in schema.get('fields') or []:
        if field.get('id') == field_id:
            return field
    return None


def _build_enum_db(conn):
    """最小 enum_types / enum_values 表（列与 architecture.db 对齐）。"""
    conn.execute(
        'CREATE TABLE enum_types ('
        'created_by VARCHAR(200), updated_by VARCHAR(200), '
        'id VARCHAR(200) PRIMARY KEY, name VARCHAR(200) NOT NULL, '
        'category VARCHAR(200) NOT NULL, mutability VARCHAR(200) NOT NULL, '
        'dimension_schema TEXT, description TEXT, created_at DATETIME, '
        'updated_at DATETIME, dimension_count INTEGER, value_count INTEGER)')
    conn.execute(
        'CREATE TABLE enum_values ('
        'created_by VARCHAR(200), updated_by VARCHAR(200), '
        'id INTEGER PRIMARY KEY, '
        'enum_type_id VARCHAR(200) NOT NULL, code VARCHAR(200) NOT NULL, '
        'name VARCHAR(200) NOT NULL, name_en VARCHAR(200), dimensions TEXT, '
        'sort_order INTEGER DEFAULT 0, is_active INTEGER DEFAULT 1, '
        'is_system INTEGER DEFAULT 0, parent_code VARCHAR(200), '
        'metadata TEXT, created_at DATETIME, updated_at DATETIME, '
        'enum_type_name VARCHAR(200))')
    conn.execute(
        "INSERT INTO enum_types (id, name, category, mutability) "
        "VALUES ('legacy_type', '存量字典', 'business', 'extensible')")
    conn.commit()


def test_yaml_enum_fields_declare_value_help():
    """每个枚举字段必须有 value_help.source(type=enum, enum_type_id)。"""
    for name, fields in EXPECTED.items():
        schema = _load(name)
        for field_id, enum_type_id in fields.items():
            field = _field_by_id(schema, field_id)
            assert field is not None, '{0}.{1} 不存在'.format(name, field_id)
            source = ((field.get('value_help') or {}).get('source') or {})
            assert source.get('type') == 'enum', \
                '{0}.{1} 缺 value_help.source.type=enum'.format(name, field_id)
            assert source.get('enum_type_id') == enum_type_id, \
                '{0}.{1} enum_type_id 不符'.format(name, field_id)


def test_yaml_values_match_registered_enums():
    """YAML enum_values 与 v475 ENUMS 值集合一致。"""
    registered = {enum_type_id: [code for code, _, _ in values]
                  for enum_type_id, _, values in v475.ENUMS}
    for name, fields in EXPECTED.items():
        schema = _load(name)
        for field_id, enum_type_id in fields.items():
            field = _field_by_id(schema, field_id)
            assert _codes(field) == registered[enum_type_id], \
                '{0}.{1} 值与注册字典不一致'.format(name, field_id)


def test_migrate_seeds_idempotently(tmp_path):
    conn = _tds.new_compat_conn('meta.db', tmp_path=tmp_path)
    try:
        _build_enum_db(conn)
        assert v475.migrate_conn(conn) is True
        conn.commit()
        assert v475.migrate_conn(conn) is True  # 幂等：第二次不重复插入
        conn.commit()
        for enum_type_id, _, values in v475.ENUMS:
            rows = conn.execute(
                'SELECT code FROM enum_values WHERE enum_type_id=? ORDER BY sort_order',
                (enum_type_id,)).fetchall()
            assert [row[0] for row in rows] == [code for code, _, _ in values]
        assert v475.verify_conn(conn) is True
    finally:
        conn.close()


def test_rollback_removes_only_own_enums(tmp_path):
    conn = _tds.new_compat_conn('meta.db', tmp_path=tmp_path)
    try:
        _build_enum_db(conn)
        assert v475.migrate_conn(conn) is True
        conn.commit()
        assert v475.rollback_conn(conn) is True
        conn.commit()
        assert conn.execute('SELECT COUNT(*) FROM enum_types WHERE id=?',
                            ('legacy_type',)).fetchone()[0] == 1
        for enum_type_id in v475.ENUM_TYPE_IDS:
            assert conn.execute('SELECT COUNT(*) FROM enum_types WHERE id=?',
                                (enum_type_id,)).fetchone()[0] == 0
            assert conn.execute('SELECT COUNT(*) FROM enum_values WHERE enum_type_id=?',
                                (enum_type_id,)).fetchone()[0] == 0
        assert v475.verify_conn(conn) is False
        assert v475.migrate_conn(conn) is True
        conn.commit()
        assert v475.verify_conn(conn) is True
    finally:
        conn.close()


# --- P2 PG 兼容（批 62）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
