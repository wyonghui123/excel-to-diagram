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
from meta.migrations import v317__delivery_discrepancy_config as v317  # noqa: E402

NEW_COLUMNS = ('tolerance_qty', 'tolerance_pct',
               'backorder_policy', 'claim_window_days')


@pytest.fixture()
def db_conn(tmp_path):
    """临时库：type_definitions 精简表 + delivery_lines(variance_reason)。"""
    from meta.tests import test_db_support as _tds
    conn = _tds.new_compat_conn('v317.db', tmp_path=tmp_path)
    conn.execute('CREATE TABLE type_definitions ('
                 'id INTEGER PRIMARY KEY, code VARCHAR(32))')
    conn.execute('CREATE TABLE delivery_lines ('
                 'id INTEGER PRIMARY KEY, variance_reason VARCHAR(200))')
    conn.commit()
    yield conn
    conn.close()


def _column_names(conn, table):
    from meta.migrations._migration_schema import table_columns
    return list(table_columns(conn, table))


def test_migrate_is_idempotent(db_conn):
    """连跑两次 migrate：verify 通过、4 列各出现一次、第三次仍成功。"""
    assert v317.migrate_conn(db_conn) is True
    db_conn.commit()
    assert v317.migrate_conn(db_conn) is True
    db_conn.commit()

    names = _column_names(db_conn, 'type_definitions')
    for column in NEW_COLUMNS:
        assert names.count(column) == 1, '%s 应恰好出现一次' % column

    assert v317.verify_conn(db_conn) is True
    assert v317.migrate_conn(db_conn) is True
    db_conn.commit()
    assert v317.verify_conn(db_conn) is True


def test_verify_requires_variance_reason(tmp_path):
    """verify 校验 delivery_lines.variance_reason（v303 提供，不新增）。"""
    from meta.tests import test_db_support as _tds
    conn = _tds.new_compat_conn('no_lines.db', tmp_path=tmp_path)
    try:
        conn.execute('CREATE TABLE type_definitions ('
                     'id INTEGER PRIMARY KEY, code VARCHAR(32))')
        conn.commit()
        assert v317.migrate_conn(conn) is True
        conn.commit()
        assert v317.verify_conn(conn) is False
    finally:
        conn.close()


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
