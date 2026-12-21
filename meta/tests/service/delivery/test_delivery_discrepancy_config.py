# -*- coding: utf-8 -*-
"""[K7a 2026-11-20] 交付签收差异配置：v317 迁移 + DeliveryTypeConfig 解析

依据: docs/specs/spec-platform-case-2026-11-19/spec.md §11.4
  · type_definitions 增量 4 列（tolerance_qty / tolerance_pct /
    backorder_policy / claim_window_days）
  · delivery_lines.variance_reason 由 v303 提供，本迁移只校验不新增
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

from meta.core.delivery.lifecycle import (  # noqa: E402
    BACKORDER_POLICIES,
    BACKORDER_POLICY_DEFAULT,
    DLV_CONFIG_INVALID,
    DeliveryStateError,
    DeliveryTypeConfig,
)
from meta.core.sql_adapters import SQLiteAdapter  # noqa: E402
from meta.migrations import v317__delivery_discrepancy_config as v317  # noqa: E402

NEW_COLUMNS = ('tolerance_qty', 'tolerance_pct',
               'backorder_policy', 'claim_window_days')


@pytest.fixture()
def db_path(tmp_path):
    """临时库：type_definitions 精简表 + delivery_lines(variance_reason)。"""
    path = str(tmp_path / 'v317.db')
    ds = SQLiteAdapter()
    ds.connect(path=path)
    ds.execute('CREATE TABLE type_definitions ('
               'id INTEGER PRIMARY KEY, code VARCHAR(32))')
    ds.execute('CREATE TABLE delivery_lines ('
               'id INTEGER PRIMARY KEY, variance_reason VARCHAR(200))')
    return path


def _column_names(ds, table):
    return [row['name'] for row in ds.query('PRAGMA table_info(%s)' % table)]


def test_migrate_is_idempotent(db_path):
    """连跑两次 migrate：verify 通过、4 列各出现一次、第三次仍成功。"""
    assert v317.migrate(db_path) is True
    assert v317.migrate(db_path) is True

    ds = SQLiteAdapter()
    ds.connect(path=db_path)
    names = _column_names(ds, 'type_definitions')
    for column in NEW_COLUMNS:
        assert names.count(column) == 1, '%s 应恰好出现一次' % column

    assert v317.verify(db_path) is True
    assert v317.migrate(db_path) is True
    assert v317.verify(db_path) is True


def test_verify_requires_variance_reason(tmp_path):
    """verify 校验 delivery_lines.variance_reason（v303 提供，不新增）。"""
    path = str(tmp_path / 'no_lines.db')
    ds = SQLiteAdapter()
    ds.connect(path=path)
    ds.execute('CREATE TABLE type_definitions ('
               'id INTEGER PRIMARY KEY, code VARCHAR(32))')
    assert v317.migrate(path) is True
    assert v317.verify(path) is False


def test_from_row_reads_discrepancy_fields():
    cfg = DeliveryTypeConfig.from_row({
        'milestone_flow': 'arrived,posted',
        'tolerance_qty': 5,
        'tolerance_pct': 2.5,
        'backorder_policy': 'create',
        'claim_window_days': 45,
    })
    assert cfg.tolerance_qty == 5.0
    assert cfg.tolerance_pct == 2.5
    assert cfg.backorder_policy == 'create'
    assert cfg.claim_window_days == 45


def test_from_row_defaults_when_empty():
    cfg = DeliveryTypeConfig.from_row({
        'milestone_flow': 'arrived',
        'tolerance_qty': None,
        'tolerance_pct': '',
        'backorder_policy': None,
        'claim_window_days': None,
    })
    assert cfg.tolerance_qty == 0.0
    assert cfg.tolerance_pct == 0.0
    assert cfg.backorder_policy == BACKORDER_POLICY_DEFAULT == 'ask'
    assert cfg.claim_window_days == 30


@pytest.mark.parametrize('field,value', [
    ('backorder_policy', 'foo'),
    ('tolerance_qty', -1),
    ('tolerance_pct', 101),
    ('claim_window_days', -1),
])
def test_from_row_rejects_invalid_values(field, value):
    row = {'milestone_flow': 'arrived', field: value}
    with pytest.raises(DeliveryStateError) as exc:
        DeliveryTypeConfig.from_row(row)
    assert exc.value.code == DLV_CONFIG_INVALID


def test_backorder_policy_whitelist():
    assert set(BACKORDER_POLICIES) == {'create', 'close', 'ask'}
    cfg = DeliveryTypeConfig.from_row({
        'milestone_flow': 'arrived',
        'backorder_policy': ' CLOSE ',
    })
    assert cfg.backorder_policy == 'close'


# --- P2 PG 兼容（批 63）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
