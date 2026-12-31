# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 兼容连接（new_compat_conn）翻译建表 DDL 与 sqlite_master 查询，双后端已验证。
# ALLOW_RAW_SQL: 迁移测试用 sqlite_master/COUNT 查询验证索引与种子表状态。
"""销售主数据迁移测试（v127 销售员+客户分配 / v132 区域+区域分配）

合并自 test_salesperson_migration.py（7 例）+ test_territory_migration.py（7 例）：
两迁移脚本同构（补索引 + 菜单 + 权限 + 幂等 + 回滚），按迁移模块参数化，
只保留一份测试实现；两侧差异（表名 / 菜单路径 / 唯一索引名 / 重复数据构造）
集中在 MIGRATIONS 配置。

依据: docs/superpowers/specs/2026-10-25-sales-order-wave1-detailed-plan.md §6.6
      docs/superpowers/specs/2026-10-25-sales-order-wave2-detailed-plan.md
      §7.3（菜单与权限）/ §9.1（v132 幂等与回滚）

口径:
  用 YAML 表结构（不含迁移补建索引）在兼容连接重放 migrate —— 既验证
  「表已由 sync_schema 建好时能补索引 + 菜单 + 权限」，也验证复跑只 SKIP、
  有重复组合时拒绝建唯一索引、回滚只删菜单与索引而保留权限码。
"""
import importlib
import logging
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

from meta.tests.factories._pricing_w1_helpers import seed_row

SCHEMA_DIR = Path(__file__).resolve().parents[4] / 'meta' / 'schemas'


def _module(path):
    return importlib.import_module(path)


MIGRATIONS = {
    'v127_salesperson': {
        'module': _module('meta.migrations.v127__salesperson_and_assignment'),
        'header_table': 'SALESPERSON_TABLE',
        'schemas': ['salesperson', 'customer_salesperson_assignment',
                    'menu', 'permission', 'menu_permission'],
        'db_name': 'salesperson.db',
        'menu_path': '/salespersons',
        'duplicate_rows': [
            {'customer_account_id': 1, 'sales_org_id': 318,
             'salesperson_id': 1, 'is_primary': 0, 'status': 'active'},
            {'customer_account_id': 1, 'sales_org_id': 318,
             'salesperson_id': 1, 'is_primary': 0, 'status': 'active'},
        ],
        'duplicate_index': 'uidx_customer_salesperson_assign',
        'primary_rows': [
            {'customer_account_id': 2, 'sales_org_id': 318,
             'salesperson_id': 1, 'is_primary': 1, 'status': 'active'},
            {'customer_account_id': 2, 'sales_org_id': 318,
             'salesperson_id': 2, 'is_primary': 1, 'status': 'active'},
        ],
        'primary_index': 'uidx_customer_salesperson_primary',
    },
    'v132_territory': {
        'module': _module('meta.migrations.v132__territory'),
        'header_table': 'TERRITORY_TABLE',
        'schemas': ['territory', 'salesperson_territory_assignment',
                    'menu', 'permission', 'menu_permission'],
        'db_name': 'territory.db',
        'menu_path': '/territories',
        'duplicate_rows': [
            {'salesperson_id': 1, 'territory_id': 1,
             'effective_from': '2026-10-01', 'is_primary': 0},
            {'salesperson_id': 1, 'territory_id': 1,
             'effective_from': '2026-10-01', 'is_primary': 0},
        ],
        'duplicate_index': 'uq_sta_triple',
        'primary_rows': [
            {'salesperson_id': 1, 'territory_id': 1,
             'effective_from': '2026-10-01', 'is_primary': 1},
            {'salesperson_id': 1, 'territory_id': 2,
             'effective_from': '2026-10-01', 'is_primary': 1},
        ],
        'primary_index': 'uq_sta_primary',
    },
}

_PARAMS = list(MIGRATIONS.values())
_IDS = list(MIGRATIONS)


@pytest.fixture(scope='module', autouse=True)
def _schemas():
    """按真实 YAML 载入注册表（建表需要）。"""
    from meta.core.models import registry

    logging.disable(logging.CRITICAL)
    try:
        registry.reload(str(SCHEMA_DIR))
    finally:
        logging.disable(logging.NOTSET)


def _build_conn(tmp_path: Path, cfg):
    """按 YAML 建表（不建索引）的兼容连接 + 父菜单种子。"""
    from meta.core.models import registry
    from meta.core.schema_generator import SchemaGenerator
    from meta.tests.test_db_support import new_compat_conn

    mod = cfg['module']
    conn = new_compat_conn(cfg['db_name'], tmp_path=tmp_path)
    gen = SchemaGenerator('sqlite')
    for name in cfg['schemas']:
        mo = registry.get(name)
        assert mo is not None, f'{name} 未注册'
        conn.execute(gen.generate_create_table(mo))
    conn.commit()
    seed_row(conn, 'menus', menu_code=mod.PARENT_MENU, menu_name='主数据')
    conn.commit()
    return conn


def _index_names(conn) -> set:
    return {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='index'")}


def _scalar(conn, sql: str, params=()):
    return conn.execute(sql, params).fetchone()


@pytest.mark.parametrize('cfg', _PARAMS, ids=_IDS)
class TestMigration:
    def test_fresh_creates_indexes_menu_and_permissions(self, cfg, tmp_path):
        mod = cfg['module']
        conn = _build_conn(tmp_path, cfg)
        try:
            assert not (_index_names(conn) & {name for name, _ddl in mod._INDEX_DDL})

            assert mod.migrate_conn(conn) is True
            conn.commit()

            names = _index_names(conn)
            for name, _ddl in mod._INDEX_DDL:
                assert name in names, f'缺索引 {name}'

            row = _scalar(conn, 'SELECT menu_path, parent_menu, show_in_sidebar '
                                'FROM menus WHERE menu_code = ?', (mod.MENU_CODE,))
            assert row == (cfg['menu_path'], mod.PARENT_MENU, 0)
            assert _scalar(conn, 'SELECT COUNT(*) FROM menu_permissions '
                                 'WHERE menu_code = ?', (mod.MENU_CODE,))[0] == 1
            for code, _name, _resource, _action in mod.PERMISSIONS:
                assert _scalar(conn, 'SELECT 1 FROM permissions WHERE code = ?', (code,))
            assert mod.verify_conn(conn) is True
        finally:
            conn.close()

    def test_rerun_is_idempotent(self, cfg, tmp_path):
        mod = cfg['module']
        conn = _build_conn(tmp_path, cfg)
        try:
            assert mod.migrate_conn(conn) is True
            conn.commit()

            before = (
                _scalar(conn, 'SELECT COUNT(*) FROM menus WHERE menu_code = ?',
                        (mod.MENU_CODE,))[0],
                _scalar(conn, 'SELECT COUNT(*) FROM menu_permissions '
                              'WHERE menu_code = ?', (mod.MENU_CODE,))[0],
                _scalar(conn, 'SELECT COUNT(*) FROM permissions')[0],
                len(_index_names(conn)),
            )
            assert mod.migrate_conn(conn) is True
            conn.commit()
            after = (
                _scalar(conn, 'SELECT COUNT(*) FROM menus WHERE menu_code = ?',
                        (mod.MENU_CODE,))[0],
                _scalar(conn, 'SELECT COUNT(*) FROM menu_permissions '
                              'WHERE menu_code = ?', (mod.MENU_CODE,))[0],
                _scalar(conn, 'SELECT COUNT(*) FROM permissions')[0],
                len(_index_names(conn)),
            )
            assert after == before
            assert mod.verify_conn(conn) is True
        finally:
            conn.close()

    def test_missing_tables_fails(self, cfg, tmp_path):
        mod = cfg['module']
        from meta.tests.test_db_support import new_compat_conn

        conn = new_compat_conn('empty.db', tmp_path=tmp_path)
        try:
            assert mod.migrate_conn(conn) is False
            assert mod.verify_conn(conn) is False
        finally:
            conn.close()

    def test_duplicate_assignments_block_indexes(self, cfg, tmp_path):
        mod = cfg['module']
        conn = _build_conn(tmp_path, cfg)
        try:
            for row in cfg['duplicate_rows']:
                seed_row(conn, mod.ASSIGNMENT_TABLE, **row)
            conn.commit()

            assert mod.migrate_conn(conn) is False
            assert cfg['duplicate_index'] not in _index_names(conn)
        finally:
            conn.close()

    def test_duplicate_primary_blocks_indexes(self, cfg, tmp_path):
        mod = cfg['module']
        conn = _build_conn(tmp_path, cfg)
        try:
            for row in cfg['primary_rows']:
                seed_row(conn, mod.ASSIGNMENT_TABLE, **row)
            conn.commit()

            assert mod.migrate_conn(conn) is False
            assert cfg['primary_index'] not in _index_names(conn)
        finally:
            conn.close()

    def test_rollback_drops_menu_and_indexes_keeps_permissions(self, cfg, tmp_path):
        mod = cfg['module']
        conn = _build_conn(tmp_path, cfg)
        try:
            assert mod.migrate_conn(conn) is True
            conn.commit()

            assert mod.rollback_conn(conn) is True
            conn.commit()
            assert _index_names(conn).isdisjoint(
                {name for name, _ddl in mod._INDEX_DDL})
            assert _scalar(conn, 'SELECT 1 FROM menus WHERE menu_code = ?',
                           (mod.MENU_CODE,)) is None
            assert _scalar(conn, 'SELECT 1 FROM menu_permissions WHERE menu_code = ?',
                           (mod.MENU_CODE,)) is None
            for code, _name, _resource, _action in mod.PERMISSIONS:
                assert _scalar(conn, 'SELECT 1 FROM permissions WHERE code = ?', (code,))
            assert mod.verify_conn(conn) is False
        finally:
            conn.close()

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
