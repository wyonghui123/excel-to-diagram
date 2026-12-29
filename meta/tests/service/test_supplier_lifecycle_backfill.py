# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 测试以 sqlite3 临时库验证 v707 回填迁移与闸门（已登记 SQLITE_ONLY_TESTS）
"""[2026-12-05] v707 供应商生命周期回填 + 灰度参数种子测试（m9）。

覆盖：
  · vendor 存量按 status 投影（active→qualified / inactive→suspended / 其他→registered）；
  · 人工已维护阶段不被覆盖；customer 阶段恒 NULL；
  · 幂等 & 参数种子唯一；
  · 回填后闸门端到端：默认 warn 放行、改成 enforce 后硬拒绝。
"""
import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import sqlite3  # noqa: E402

import pytest  # noqa: E402

from meta.migrations.v707__supplier_lifecycle_backfill import (  # noqa: E402
    PARAM_CODE,
    migrate,
    verify,
)
from meta.services.supplier_gate_service import (  # noqa: E402
    SupplierGateError,
    SupplierGateService,
)
from meta.tests.shared import crm_p0_support, schema_subset  # noqa: E402

pytestmark = pytest.mark.unit

_TABLES = ('party_relations', 'control_parameter_defs',
           'control_parameter_values')


def _build_db(path):
    conn = sqlite3.connect(str(path))
    schema_subset.create_tables(conn, _TABLES)
    rows = (
        (2, 'vendor', 'active', None),
        (3, 'vendor', 'inactive', None),
        (4, 'vendor', 'active', 'registered'),  # 人工已维护（未认证）
        (5, 'vendor', 'active', 'qualified'),   # 人工已维护
        (6, 'customer', 'active', None),
        (7, 'customer', 'active', 'qualified'),  # 历史误写，应清空
    )
    for party_id, role, status, stage in rows:
        conn.execute(
            "INSERT INTO party_relations "
            "(party1_id, party2_id, role, internal_mark, status, lifecycle_stage) "
            "VALUES (1, ?, ?, 'external', ?, ?)",
            (party_id, role, status, stage))
    conn.commit()
    conn.close()


def _stages(path):
    conn = sqlite3.connect(str(path))
    rows = conn.execute(
        'SELECT party2_id, lifecycle_stage FROM party_relations '
        'ORDER BY party2_id').fetchall()
    conn.close()
    return {party_id: stage for party_id, stage in rows}


def _param_count(path):
    conn = sqlite3.connect(str(path))
    count = conn.execute(
        'SELECT COUNT(*) FROM control_parameter_defs WHERE code = ?',
        (PARAM_CODE,)).fetchone()[0]
    conn.close()
    return count


def test_v707_backfills_vendor_and_clears_customer(tmp_path):
    db = tmp_path / 'supplier_lifecycle.db'
    _build_db(db)

    assert migrate(db) is True
    assert verify(db) is True

    stages = _stages(db)
    assert stages[2] == 'qualified'
    assert stages[3] == 'suspended'
    assert stages[4] == 'registered'  # 人工维护不被覆盖
    assert stages[5] == 'qualified'   # 人工维护不被覆盖
    assert stages[6] is None
    assert stages[7] is None          # customer 误写被清空
    assert _param_count(db) == 1


def test_v707_is_idempotent(tmp_path):
    db = tmp_path / 'supplier_lifecycle_idempotent.db'
    _build_db(db)
    assert migrate(db) is True
    before = _stages(db)

    assert migrate(db) is True
    assert _stages(db) == before
    assert _param_count(db) == 1


def test_v707_verify_detects_pending_vendor(tmp_path):
    db = tmp_path / 'supplier_lifecycle_verify.db'
    _build_db(db)
    assert migrate(db) is True

    conn = sqlite3.connect(str(db))
    conn.execute(
        "INSERT INTO party_relations "
        "(party1_id, party2_id, role, internal_mark, status, lifecycle_stage) "
        "VALUES (1, 99, 'vendor', 'external', 'active', NULL)")
    conn.commit()
    conn.close()

    assert verify(db) is False


def test_v707_backfill_then_gate_warn_to_enforce(tmp_path):
    """回填后：默认 warn 放行 registered；改为 enforce 后硬拒绝。"""
    db = tmp_path / 'supplier_lifecycle_gate.db'
    _build_db(db)
    assert migrate(db) is True

    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    ds = crm_p0_support.SqliteDS(conn)
    try:
        gate = SupplierGateService(ds)
        # 默认 warn：registered 只告警
        warned = gate.check_can_commit(party_id=4,
                                       object_type='purchase_order')
        assert warned['allowed'] is True
        assert warned['level'] == 'warn'
        assert warned['warning_code'] == 'SUPPLIER_NOT_QUALIFIED'

        # 切换 enforce：同一供应商被拒绝
        conn.execute(
            "UPDATE control_parameter_defs SET default_value = 'enforce' "
            'WHERE code = ?', (PARAM_CODE,))
        conn.commit()
        with pytest.raises(SupplierGateError) as error:
            gate.check_can_commit(party_id=4, object_type='purchase_order')
        assert error.value.code == 'SUPPLIER_NOT_QUALIFIED'

        # qualified 供应商在 enforce 下放行
        assert gate.check_can_commit(
            party_id=2, object_type='purchase_order')['allowed'] is True
    finally:
        conn.close()