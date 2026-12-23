# -*- coding: utf-8 -*-
"""销售主数据迁移测试（v127 销售员+客户分配 / v132 区域+区域分配）

合并自 test_salesperson_migration.py（7 例）+ test_territory_migration.py（7 例）：
两迁移脚本同构（补索引 + 菜单 + 权限 + 幂等 + 回滚），按迁移模块参数化，
只保留一份测试实现；两侧差异（表名 / 菜单路径 / 唯一索引名 / 重复数据构造）
集中在 MIGRATIONS 配置。

依据: docs/superpowers/specs/2026-10-25-sales-order-wave1-detailed-plan.md §6.6
      docs/superpowers/specs/2026-10-25-sales-order-wave2-detailed-plan.md
      §7.3（菜单与权限）/ §9.1（v132 幂等与回滚）

口径:
  用开发库的表结构（不含数据、不含索引）在临时库重放 migrate —— 既验证
  「表已由 sync_schema 建好时能补索引 + 菜单 + 权限」，也验证复跑只 SKIP、
  有重复组合时拒绝建唯一索引、回滚只删菜单与索引而保留权限码。
  不写真实开发库。
"""
import importlib
import sqlite3
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

from meta.tests.factories._pricing_w1_helpers import clone_schema, seed_row

REAL_DB = Path(__file__).resolve().parents[3] / 'architecture.db'


def _module(path):
    return importlib.import_module(path)


MIGRATIONS = {
    'v127_salesperson': {
        'module': _module('meta.migrations.v127__salesperson_and_assignment'),
        'header_table': 'SALESPERSON_TABLE',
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


def _tables(cfg):
    mod = cfg['module']
    return (getattr(mod, cfg['header_table']), mod.ASSIGNMENT_TABLE,
            'menus', 'permissions', 'menu_permissions')


def _clone(tmp_path: Path, cfg) -> Path:
    if not REAL_DB.exists():
        pytest.skip('开发库不存在, 跳过迁移测试')
    dst = tmp_path / cfg['db_name']
    missing = clone_schema(REAL_DB, dst, _tables(cfg))
    if missing:
        pytest.skip(reason=f'缺前提：开发库缺表 {missing}（需先迁移到基线版本）')
    seed_row(dst, 'menus', menu_code=cfg['module'].PARENT_MENU,
             menu_name='主数据')
    return dst


def _index_names(path: Path) -> set:
    conn = sqlite3.connect(str(path))
    try:
        return {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index'")}
    finally:
        conn.close()


def _scalar(path: Path, sql: str, params=()):
    conn = sqlite3.connect(str(path))
    try:
        return conn.execute(sql, params).fetchone()
    finally:
        conn.close()


@pytest.mark.parametrize('cfg', _PARAMS, ids=_IDS)
class TestMigration:
    def test_fresh_creates_indexes_menu_and_permissions(self, cfg, tmp_path):
        mod = cfg['module']
        db = _clone(tmp_path, cfg)
        assert not (_index_names(db) & {name for name, _ddl in mod._INDEX_DDL})

        assert mod.migrate(db) is True

        names = _index_names(db)
        for name, _ddl in mod._INDEX_DDL:
            assert name in names, f'缺索引 {name}'

        row = _scalar(db, 'SELECT menu_path, parent_menu, show_in_sidebar '
                          'FROM menus WHERE menu_code = ?', (mod.MENU_CODE,))
        assert row == (cfg['menu_path'], mod.PARENT_MENU, 0)
        assert _scalar(db, 'SELECT COUNT(*) FROM menu_permissions '
                           'WHERE menu_code = ?', (mod.MENU_CODE,))[0] == 1
        for code, _name, _resource, _action in mod.PERMISSIONS:
            assert _scalar(db, 'SELECT 1 FROM permissions WHERE code = ?', (code,))
        assert mod.verify(db) is True

    def test_rerun_is_idempotent(self, cfg, tmp_path):
        mod = cfg['module']
        db = _clone(tmp_path, cfg)
        assert mod.migrate(db) is True

        before = (
            _scalar(db, 'SELECT COUNT(*) FROM menus WHERE menu_code = ?',
                    (mod.MENU_CODE,))[0],
            _scalar(db, 'SELECT COUNT(*) FROM menu_permissions '
                        'WHERE menu_code = ?', (mod.MENU_CODE,))[0],
            _scalar(db, 'SELECT COUNT(*) FROM permissions')[0],
            len(_index_names(db)),
        )
        assert mod.migrate(db) is True
        after = (
            _scalar(db, 'SELECT COUNT(*) FROM menus WHERE menu_code = ?',
                    (mod.MENU_CODE,))[0],
            _scalar(db, 'SELECT COUNT(*) FROM menu_permissions '
                        'WHERE menu_code = ?', (mod.MENU_CODE,))[0],
            _scalar(db, 'SELECT COUNT(*) FROM permissions')[0],
            len(_index_names(db)),
        )
        assert after == before
        assert mod.verify(db) is True

    def test_missing_tables_fails(self, cfg, tmp_path):
        mod = cfg['module']
        db = tmp_path / 'empty.db'
        sqlite3.connect(str(db)).close()
        assert mod.migrate(db) is False
        assert mod.verify(db) is False

    def test_duplicate_assignments_block_indexes(self, cfg, tmp_path):
        mod = cfg['module']
        db = _clone(tmp_path, cfg)
        for row in cfg['duplicate_rows']:
            seed_row(db, mod.ASSIGNMENT_TABLE, **row)

        assert mod.migrate(db) is False
        assert cfg['duplicate_index'] not in _index_names(db)

    def test_duplicate_primary_blocks_indexes(self, cfg, tmp_path):
        mod = cfg['module']
        db = _clone(tmp_path, cfg)
        for row in cfg['primary_rows']:
            seed_row(db, mod.ASSIGNMENT_TABLE, **row)

        assert mod.migrate(db) is False
        assert cfg['primary_index'] not in _index_names(db)

    def test_rollback_drops_menu_and_indexes_keeps_permissions(self, cfg, tmp_path):
        mod = cfg['module']
        db = _clone(tmp_path, cfg)
        assert mod.migrate(db) is True

        assert mod.rollback(db) is True
        assert _index_names(db).isdisjoint(
            {name for name, _ddl in mod._INDEX_DDL})
        assert _scalar(db, 'SELECT 1 FROM menus WHERE menu_code = ?',
                       (mod.MENU_CODE,)) is None
        assert _scalar(db, 'SELECT 1 FROM menu_permissions WHERE menu_code = ?',
                       (mod.MENU_CODE,)) is None
        for code, _name, _resource, _action in mod.PERMISSIONS:
            assert _scalar(db, 'SELECT 1 FROM permissions WHERE code = ?', (code,))
        assert mod.verify(db) is False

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
