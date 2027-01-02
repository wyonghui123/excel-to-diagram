# ALLOW_RAW_SQL: 用例在内存 sqlite 自建配置表并执行种子（不触碰共享库）；本文件枚举 SQL 断言
# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 双后端夹具：PG 用 compat 隔离 schema，SQLite 用内存库自建配置表
# ALLOW_RAW_SQL: 夹具需自建配置表并直接校验种子保留客户值
"""租户配置扩展分层守卫（B21）。

分层口径:
  L1 平台 schema（只读，随发布升级刷新，不参与行级租户隔离）:
     enum_types / enum_values / menus / menu_permissions /
     permission_set_dimension_scopes / permission_set_permissions
  L2 租户配置（tenant_id 隔离 + schema 审计声明 + 升级只插缺省保留客户值）:
     control_parameter_defs / control_parameter_values /
     line_type_assignments / currency_rates / type_definitions（CD-2 租户化）
  L3 个人偏好（tenant_id 隔离 + 审计声明 + 仅本人可写）:
     filter_variants

钉死的行为:
  · L2/L3 表都按租户隔离（is_tenant_scoped 为真）且 schema 声明 audit.enabled=true；
  · L1 平台表在 PLATFORM_TABLES 中（不参与行级租户过滤）；
  · 销售配置种子重跑只插缺省，不覆盖客户改过的 L2 配置值、不碰其他租户定义；
  · filter_variant 的写操作仅限本人（共享变体只读，不可设为默认）；
  · 运行时 API/service 不存在写回 meta/schemas YAML 的路径。
"""

import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import contextlib
import json
import sqlite3

import pytest
import yaml

from meta.api import filter_variant_api as fv_api
from meta.core.tenancy import PLATFORM_TABLES, is_tenant_scoped
from meta.core.tenant_context import tenant_scope
from meta.core.tenant_sql_guard import reset_tenant_column_cache
from meta.scripts import init_sales_config_seed as seed
from meta.tests.shared.mocks import MemDataSource

pytestmark = pytest.mark.unit

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
SCHEMA_DIR = REPO_ROOT / 'meta' / 'schemas'

#: L2 租户配置: 表名 → schema 文件
L2_CONFIG_SCHEMAS = {
    'control_parameter_defs': 'control_parameter_def.yaml',
    'control_parameter_values': 'control_parameter_value.yaml',
    'line_type_assignments': 'line_type_assignment.yaml',
    'currency_rates': 'currency_rate.yaml',
}

#: L3 个人偏好: 表名 → schema 文件
L3_PREFERENCE_SCHEMAS = {
    'filter_variants': 'filter_variant.yaml',
}

#: L1 平台 schema（平台发布维护，租户只读）
L1_PLATFORM_TABLES = (
    'enum_types',
    'enum_values',
    'menus',
    'menu_permissions',
    'permission_set_dimension_scopes',
    'permission_set_permissions',
)

#: [CD-2 2026-12-19] 租户级配置字典（不再属于 L1 平台表）
TENANT_DICTIONARY_TABLES = ('type_definitions',)

_SEED_DDL = """
CREATE TABLE currencies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL
);
CREATE TABLE type_definitions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    code TEXT,
    name TEXT,
    scope_bo TEXT,
    level TEXT,
    line_category TEXT,
    document_category TEXT,
    default_type_id INTEGER,
    status TEXT DEFAULT 'active',
    description TEXT,
    created_at TEXT
);
CREATE TABLE control_parameter_defs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL,
    name TEXT,
    domain TEXT,
    value_type TEXT,
    target_bo TEXT,
    default_value TEXT,
    status TEXT DEFAULT 'active',
    description TEXT,
    created_at TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE control_parameter_values (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    control_parameter_id INTEGER,
    org_id INTEGER,
    document_type_id INTEGER,
    line_type_id INTEGER,
    item_group_id INTEGER,
    specificity_rank INTEGER DEFAULT 100,
    value TEXT,
    status TEXT DEFAULT 'active',
    description TEXT,
    created_at TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE line_type_assignments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    document_type_id INTEGER,
    item_group_id INTEGER,
    specificity_rank INTEGER DEFAULT 100,
    line_type_id INTEGER,
    status TEXT DEFAULT 'active',
    description TEXT,
    created_at TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE currency_rates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    currency_id INTEGER,
    to_currency_id INTEGER,
    rate_type TEXT,
    valid_from TEXT,
    rate REAL,
    description TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
"""


def _schema_audit_enabled(schema_file):
    schema = yaml.safe_load((SCHEMA_DIR / schema_file).read_text(encoding='utf-8'))
    return (schema.get('audit') or {}).get('enabled') is True


def _status_of(resp):
    if isinstance(resp, tuple):
        status = resp[1]
        return getattr(status, 'value', status)
    return resp.status_code


@pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)


def _seed_conn(tmp_path):
    from meta.core import db_backends as _db
    if _db.resolve_test_backend() == _db.BACKEND_PG:
        from meta.tests import test_db_support as _tds
        conn = _tds.new_compat_conn('tenant_config.db', tmp_path=tmp_path)
    else:
        conn = sqlite3.connect(':memory:')
        conn.row_factory = sqlite3.Row
    conn.executescript(_SEED_DDL)
    conn.execute("INSERT INTO currencies (code) VALUES ('CNY')")
    conn.execute("INSERT INTO currencies (code) VALUES ('USD')")
    conn.execute("INSERT INTO currencies (code) VALUES ('EUR')")
    conn.commit()
    return conn


def test_l2_config_tables_tenant_scoped_and_audited():
    for table, schema_file in L2_CONFIG_SCHEMAS.items():
        assert table not in PLATFORM_TABLES, table
        assert is_tenant_scoped(table), table
        assert _schema_audit_enabled(schema_file), schema_file


def test_l3_filter_variants_tenant_scoped_and_audited():
    for table, schema_file in L3_PREFERENCE_SCHEMAS.items():
        assert table not in PLATFORM_TABLES, table
        assert is_tenant_scoped(table), table
        assert _schema_audit_enabled(schema_file), schema_file


def test_l1_platform_config_tables_not_tenant_scoped():
    for table in L1_PLATFORM_TABLES:
        assert table in PLATFORM_TABLES, table
        assert is_tenant_scoped(table) is False, table


def test_type_dictionary_is_tenant_scoped():
    """CD-2：type_definitions 从 L1 平台表迁入租户域（复合唯一键含 tenant_id）。"""
    for table in TENANT_DICTIONARY_TABLES:
        assert table not in PLATFORM_TABLES, table
        assert is_tenant_scoped(table), table


def test_sales_config_seed_preserves_customer_values(tmp_path):
    conn = _seed_conn(tmp_path)
    ds = MemDataSource(conn)

    first = seed.init_sales_config_seed_data(ds)
    assert first['params'][0] == len(seed._PARAMS)
    assert first['currency_rates'][0] == len(seed._CURRENCY_RATES)

    # 模拟客户修改 L2 配置值（default_value / value / 行类型分配 / 汇率）
    conn.execute(
        "UPDATE control_parameter_defs SET default_value = 'false' "
        "WHERE code = 'allow_partial_delivery' AND tenant_id = 1")
    conn.execute(
        "UPDATE control_parameter_values SET value = 'true' "
        "WHERE tenant_id = 1 AND control_parameter_id = ("
        "  SELECT id FROM control_parameter_defs "
        "  WHERE code = 'qty_required' AND tenant_id = 1) "
        "AND line_type_id = ("
        "  SELECT id FROM type_definitions WHERE code = 'TXT' AND level = 'line')")
    conn.execute(
        "UPDATE line_type_assignments SET line_type_id = ("
        "  SELECT id FROM type_definitions WHERE code = 'SVC' AND level = 'line') "
        "WHERE tenant_id = 1 AND document_type_id = ("
        "  SELECT id FROM type_definitions WHERE code = 'TA' AND level = 'header')")
    conn.execute(
        "UPDATE currency_rates SET rate = 7.20 "
        "WHERE tenant_id = 1 AND currency_id = ("
        "  SELECT id FROM currencies WHERE code = 'USD')")
    # 模拟客户租户 2 自有同编码定义（种子不得覆盖它）
    conn.execute(
        "INSERT INTO control_parameter_defs "
        "(code, name, domain, value_type, default_value, status, tenant_id) "
        "VALUES ('allow_partial_delivery', '客户覆盖', 'sales', 'bool', "
        "'false', 'active', 2)")
    # 模拟升级新增缺省：删掉 EUR 汇率行，重跑种子应补回默认值
    conn.execute(
        "DELETE FROM currency_rates WHERE tenant_id = 1 AND currency_id = ("
        "  SELECT id FROM currencies WHERE code = 'EUR')")
    conn.commit()

    seed.init_sales_config_seed_data(ds)

    row = conn.execute(
        "SELECT default_value FROM control_parameter_defs "
        "WHERE code = 'allow_partial_delivery' AND tenant_id = 1").fetchone()
    assert row['default_value'] == 'false'

    row = conn.execute(
        "SELECT value FROM control_parameter_values "
        "WHERE tenant_id = 1 AND control_parameter_id = ("
        "  SELECT id FROM control_parameter_defs "
        "  WHERE code = 'qty_required' AND tenant_id = 1) "
        "AND line_type_id = ("
        "  SELECT id FROM type_definitions WHERE code = 'TXT' AND level = 'line')"
    ).fetchone()
    assert row['value'] == 'true'

    row = conn.execute(
        "SELECT td.code AS line_code FROM line_type_assignments a "
        "JOIN type_definitions td ON td.id = a.line_type_id "
        "WHERE a.tenant_id = 1 AND a.document_type_id = ("
        "  SELECT id FROM type_definitions WHERE code = 'TA' AND level = 'header')"
    ).fetchone()
    assert row['line_code'] == 'SVC'

    row = conn.execute(
        "SELECT rate FROM currency_rates "
        "WHERE tenant_id = 1 AND currency_id = ("
        "  SELECT id FROM currencies WHERE code = 'USD')").fetchone()
    assert row['rate'] == pytest.approx(7.20)

    # 新增缺省被补回
    row = conn.execute(
        "SELECT rate FROM currency_rates "
        "WHERE tenant_id = 1 AND currency_id = ("
        "  SELECT id FROM currencies WHERE code = 'EUR')").fetchone()
    assert row['rate'] == pytest.approx(7.70)

    # 客户租户 2 自有定义不被种子覆盖
    row = conn.execute(
        "SELECT name, default_value FROM control_parameter_defs "
        "WHERE code = 'allow_partial_delivery' AND tenant_id = 2").fetchone()
    assert row['name'] == '客户覆盖'
    assert row['default_value'] == 'false'


class _DummyTxn(object):
    def __enter__(self):
        return None

    def __exit__(self, *exc):
        return False


def _fv_db(tmp_path):
    db_path = tmp_path / 'filter_variants.db'
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        'CREATE TABLE filter_variants ('
        ' id INTEGER PRIMARY KEY AUTOINCREMENT,'
        ' name TEXT NOT NULL, object_type TEXT NOT NULL, filters TEXT NOT NULL,'
        ' user_id INTEGER, is_shared INTEGER DEFAULT 0,'
        ' is_default INTEGER DEFAULT 0, created_at TEXT, updated_at TEXT,'
        ' tenant_id INTEGER NOT NULL DEFAULT 1)')
    conn.execute(
        "INSERT INTO filter_variants "
        "(id, name, object_type, filters, user_id, is_shared, is_default, tenant_id) "
        "VALUES (1, '共享模板', 'sales_order', '{}', 1, 1, 0, 1)")
    conn.execute(
        "INSERT INTO filter_variants "
        "(id, name, object_type, filters, user_id, is_shared, is_default, tenant_id) "
        "VALUES (2, '我的变体', 'sales_order', '{}', 2, 0, 0, 1)")
    conn.execute(
        "INSERT INTO filter_variants "
        "(id, name, object_type, filters, user_id, is_shared, is_default, tenant_id) "
        "VALUES (3, '我的默认', 'sales_order', '{}', 2, 0, 1, 1)")
    conn.commit()
    conn.close()
    return db_path


def test_l3_filter_variant_only_owner_can_write(tmp_path, monkeypatch):
    from meta.core import db_backends as _db
    if _db.resolve_test_backend() != _db.BACKEND_SQLITE:
        pytest.skip(reason='filter_variant_api._db_path 硬编码 sqlite3 文件直连，PG 路径未适配')
    db_path = _fv_db(tmp_path)
    monkeypatch.setattr(fv_api, '_db_path', str(db_path))
    monkeypatch.setattr(
        fv_api.bo_framework, 'transaction',
        lambda *a, **k: contextlib.nullcontext(), raising=False)
    reset_tenant_column_cache()

    from flask import Flask, g

    app = Flask(__name__)
    with tenant_scope(1):
        # 他人共享变体：不可设为默认
        with app.test_request_context('/'):
            g.user_id = 2
            g.is_admin = False
            resp = fv_api.set_default_variant(1)
        assert _status_of(resp) == 404

        conn = sqlite3.connect(str(db_path))
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            'SELECT is_default FROM filter_variants WHERE id = 1').fetchone()
        assert row['is_default'] == 0
        row = conn.execute(
            'SELECT is_default FROM filter_variants WHERE id = 3').fetchone()
        assert row['is_default'] == 1
        conn.close()

        # 本人变体：可设为默认，并把本人其他变体取消默认
        with app.test_request_context('/'):
            g.user_id = 2
            g.is_admin = False
            resp = fv_api.set_default_variant(2)
        assert _status_of(resp) in (200, 201)

        conn = sqlite3.connect(str(db_path))
        conn.row_factory = sqlite3.Row
        defaults = {
            row['id']: row['is_default']
            for row in conn.execute(
                'SELECT id, is_default FROM filter_variants')
        }
        assert defaults[2] == 1
        assert defaults[3] == 0
        assert defaults[1] == 0

        # 未显式传 is_default 的更新保留原默认标记
        with app.test_request_context(
                '/', method='PUT',
                data=json.dumps({'name': '改名'}),
                content_type='application/json'):
            g.user_id = 2
            g.is_admin = False
            resp = fv_api.update_variant(2)
        assert _status_of(resp) in (200, 201)
        row = conn.execute(
            'SELECT name, is_default FROM filter_variants WHERE id = 2').fetchone()
        assert row['name'] == '改名'
        assert row['is_default'] == 1
        conn.close()


def test_runtime_api_and_services_never_write_schema_yaml():
    for base in (REPO_ROOT / 'meta' / 'api', REPO_ROOT / 'meta' / 'services'):
        for path in base.rglob('*.py'):
            src = path.read_text(encoding='utf-8')
            assert 'yaml.dump' not in src, str(path)
            for lineno, line in enumerate(src.splitlines(), 1):
                if 'schemas' not in line:
                    continue
                if "'w'" in line or '"w"' in line or 'write_text' in line:
                    pytest.fail(
                        '%s:%s 运行时写 schema YAML 路径: %s'
                        % (path, lineno, line.strip()))
