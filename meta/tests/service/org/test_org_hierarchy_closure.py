# -*- coding: utf-8 -*-
"""M1 验收：org_hierarchy 闭包表（规格 §3.2 / C4「生效日唯一历史」）。

覆盖：
  - 自身行 depth = 0，祖先链按 depth 返回完整根到叶路径；
  - 组织重组：旧版本封口 effective_end_date，新版本按生效日生效；
  - (ancestor, descendant, effective_start_date) 唯一，禁止同日重复版本。
"""
import sqlite3

import pytest

from meta.tests.factories import _hcm_helpers as h
from meta.tests.shared.schema_subset import create_tables


def _prepare_schema(conn):
    create_tables(conn, ['org_hierarchy'], with_indexes=True)


def _make_ds():
    from meta.tests.shared.db_schema import memory_template_conn
    return memory_template_conn(
        'hcm_org_hierarchy', _prepare_schema, autocommit=False)


def _ancestors(conn, descendant_id, as_of):
    rows = conn.execute(
        'SELECT ancestor_id FROM org_hierarchy '
        'WHERE descendant_id = ? AND effective_start_date <= ? '
        'AND (effective_end_date IS NULL OR effective_end_date >= ?) '
        'ORDER BY depth DESC, ancestor_id',
        (descendant_id, as_of, as_of)).fetchall()
    return [row[0] for row in rows]


def _descendants(conn, ancestor_id, as_of):
    rows = conn.execute(
        'SELECT descendant_id FROM org_hierarchy '
        'WHERE ancestor_id = ? AND effective_start_date <= ? '
        'AND (effective_end_date IS NULL OR effective_end_date >= ?) '
        'ORDER BY depth ASC, descendant_id',
        (ancestor_id, as_of, as_of)).fetchall()
    return [row[0] for row in rows]


def _seed_tree(conn):
    """1 → 2 → 3，2026-01-01 生效。"""
    h.seed(conn, 'org_hierarchy', [
        {'ancestor_id': 1, 'descendant_id': 1, 'depth': 0,
         'effective_start_date': '2026-01-01'},
        {'ancestor_id': 2, 'descendant_id': 2, 'depth': 0,
         'effective_start_date': '2026-01-01'},
        {'ancestor_id': 3, 'descendant_id': 3, 'depth': 0,
         'effective_start_date': '2026-01-01'},
        {'ancestor_id': 1, 'descendant_id': 2, 'depth': 1,
         'effective_start_date': '2026-01-01'},
        {'ancestor_id': 2, 'descendant_id': 3, 'depth': 1,
         'effective_start_date': '2026-01-01'},
        {'ancestor_id': 1, 'descendant_id': 3, 'depth': 2,
         'effective_start_date': '2026-01-01'},
    ])


def test_self_row_has_depth_zero():
    conn = _make_ds()
    _seed_tree(conn)

    assert _ancestors(conn, 1, '2026-06-01') == [1]
    assert _descendants(conn, 1, '2026-06-01') == [1, 2, 3]
    assert _descendants(conn, 3, '2026-06-01') == [3]


def test_ancestor_chain_before_and_after_reorg():
    conn = _make_ds()
    _seed_tree(conn)

    # 重组前：3 的祖先链为 1 → 2 → 3
    assert _ancestors(conn, 3, '2026-06-30') == [1, 2, 3]

    # 2026-07-01 起 3 直接挂到 1 下：封口旧版本，插入新版本
    for ancestor_id, depth in ((2, 1), (1, 2)):
        h.update_row(
            conn, 'org_hierarchy',
            {'effective_end_date': '2026-06-30'},
            {'ancestor_id': ancestor_id, 'descendant_id': 3,
             'effective_start_date': '2026-01-01'})
    h.seed(conn, 'org_hierarchy', [
        {'ancestor_id': 1, 'descendant_id': 3, 'depth': 1,
         'effective_start_date': '2026-07-01', 'effective_sequence': 2},
    ])

    assert _ancestors(conn, 3, '2026-06-15') == [1, 2, 3]
    assert _ancestors(conn, 3, '2026-07-15') == [1, 3]


def test_duplicate_version_is_rejected():
    conn = _make_ds()
    _seed_tree(conn)

    with pytest.raises(sqlite3.IntegrityError):
        h.seed(conn, 'org_hierarchy', [
            {'ancestor_id': 1, 'descendant_id': 2, 'depth': 1,
             'effective_start_date': '2026-01-01'},
        ])


def test_same_pair_allows_new_effective_version():
    conn = _make_ds()
    _seed_tree(conn)

    # 同一 (1, 2) 在更晚的生效日允许新版本
    h.update_row(
        conn, 'org_hierarchy',
        {'effective_end_date': '2026-07-31'},
        {'ancestor_id': 1, 'descendant_id': 2,
         'effective_start_date': '2026-01-01'})
    h.seed(conn, 'org_hierarchy', [
        {'ancestor_id': 1, 'descendant_id': 2, 'depth': 1,
         'effective_start_date': '2026-08-01', 'effective_sequence': 2},
    ])
    assert _ancestors(conn, 2, '2026-07-15') == [1, 2]
    assert _ancestors(conn, 2, '2026-08-15') == [1, 2]