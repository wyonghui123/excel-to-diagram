# -*- coding: utf-8 -*-
"""匹配模式解析链（Spec §4.2）：发票头快照 → 供应商档案 → 组织参数 → po_based。

同时覆盖批量解析 `_resolve_match_modes` 的 N+1 规避口径：
一次 IN 查询供应商档案 + 一次参数解析，缺失档案统一回落。
"""

import os

import pytest

os.environ.setdefault('ALLOW_RAW_SQL', '1')

from meta.services.vendor_invoice_match_service import (
    MODE_CONSIGNMENT_BASED,
    MODE_GR_BASED,
    MODE_PO_BASED,
    MODE_SHIPMENT_BASED,
    VendorInvoiceMatchService,
)
from meta.tests.factories._vendor_invoice_helpers import (
    DOC_TYPE_ID,
    ORG_ID,
    SUPPLIER_ACCOUNT_ID,
    make_env,
    seed_vendor_account,
)

SECOND_ACCOUNT_ID = 8002


@pytest.fixture()
def env(tmp_path):
    ds = make_env(tmp_path)
    seed_vendor_account(ds)
    seed_vendor_account(ds, account_id=SECOND_ACCOUNT_ID)
    return ds


def _service(env):
    return VendorInvoiceMatchService(env)


def _set_supplier_mode(env, mode, account_id=SUPPLIER_ACCOUNT_ID):
    env.execute('UPDATE vendor_accounts SET invoice_match_mode = ? WHERE id = ?',
                [mode, account_id])
    env.commit()


def _seed_mode_param(env, *, default=None, org_value=None):
    env.execute(
        'INSERT INTO control_parameter_defs '
        '(code, name, domain, value_type, default_value, status) '
        "VALUES ('vi_match_mode', '匹配模式', 'procurement', 'string', ?, 'active')",
        [default])
    param_id = env.query(
        "SELECT id FROM control_parameter_defs WHERE code = 'vi_match_mode'")[0]['id']
    if org_value is not None:
        env.execute(
            'INSERT INTO control_parameter_values '
            '(control_parameter_id, org_id, specificity_rank, value, status) '
            "VALUES (?, ?, 0, ?, 'active')", [param_id, ORG_ID, org_value])
    env.commit()


def _header(**overrides):
    header = {'org_id': ORG_ID, 'document_type_id': DOC_TYPE_ID,
              'supplier_account_id': SUPPLIER_ACCOUNT_ID}
    header.update(overrides)
    return header


# ----------------------------------------------------------------------
# 单值解析
# ----------------------------------------------------------------------
def test_header_snapshot_wins(env):
    _set_supplier_mode(env, MODE_GR_BASED)
    _seed_mode_param(env, default=MODE_PO_BASED)

    assert _service(env)._resolve_match_mode(
        _header(match_mode=MODE_SHIPMENT_BASED)) == MODE_SHIPMENT_BASED


def test_supplier_mode_overrides_parameter(env):
    _set_supplier_mode(env, MODE_CONSIGNMENT_BASED)
    _seed_mode_param(env, default=MODE_PO_BASED, org_value=MODE_SHIPMENT_BASED)

    assert _service(env)._resolve_match_mode(_header()) == MODE_CONSIGNMENT_BASED


def test_parameter_used_when_supplier_empty(env):
    _seed_mode_param(env, default=MODE_PO_BASED, org_value=MODE_SHIPMENT_BASED)

    assert _service(env)._resolve_match_mode(_header()) == MODE_SHIPMENT_BASED


def test_default_is_po_based_when_nothing_configured(env):
    assert _service(env)._resolve_match_mode(_header()) == MODE_PO_BASED


def test_invalid_supplier_mode_falls_through_to_parameter(env):
    _set_supplier_mode(env, 'bogus')
    _seed_mode_param(env, default=MODE_PO_BASED, org_value=MODE_GR_BASED)

    assert _service(env)._resolve_match_mode(_header()) == MODE_GR_BASED


def test_invalid_header_mode_does_not_win(env):
    _set_supplier_mode(env, MODE_GR_BASED)

    assert _service(env)._resolve_match_mode(
        _header(match_mode='nonsense')) == MODE_GR_BASED


def test_supplier_mode_empty_string_inherits(env):
    _set_supplier_mode(env, '')
    _seed_mode_param(env, default=MODE_PO_BASED, org_value=MODE_CONSIGNMENT_BASED)

    assert _service(env)._resolve_match_mode(_header()) == MODE_CONSIGNMENT_BASED


def test_missing_supplier_account_falls_through(env):
    _seed_mode_param(env, default=MODE_PO_BASED, org_value=MODE_GR_BASED)

    assert _service(env)._resolve_match_mode(
        _header(supplier_account_id=None)) == MODE_GR_BASED


# ----------------------------------------------------------------------
# 批量解析（台账用）
# ----------------------------------------------------------------------
def test_resolve_match_modes_batch_mixes_supplier_and_fallback(env):
    _set_supplier_mode(env, MODE_CONSIGNMENT_BASED, SUPPLIER_ACCOUNT_ID)
    _seed_mode_param(env, default=MODE_PO_BASED, org_value=MODE_GR_BASED)

    modes = _service(env)._resolve_match_modes(
        [SUPPLIER_ACCOUNT_ID, SECOND_ACCOUNT_ID],
        org_id=ORG_ID, document_type_id=DOC_TYPE_ID)

    assert modes == {
        SUPPLIER_ACCOUNT_ID: MODE_CONSIGNMENT_BASED,
        SECOND_ACCOUNT_ID: MODE_GR_BASED,
    }


def test_resolve_match_modes_defaults_to_po_based(env):
    modes = _service(env)._resolve_match_modes(
        [SUPPLIER_ACCOUNT_ID], org_id=ORG_ID)

    assert modes == {SUPPLIER_ACCOUNT_ID: MODE_PO_BASED}


def test_resolve_match_modes_skips_empty_ids(env):
    modes = _service(env)._resolve_match_modes([None, '', SUPPLIER_ACCOUNT_ID])

    assert list(modes.keys()) == [SUPPLIER_ACCOUNT_ID]


# --- P2 PG 兼容（批 53）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        # SQLite 后端保持基线行为（不预建种子、不切租户上下文）
        yield
        return
    # 会话级持久绑定：跨用例存活（用例级 cleanup_all 不回收），session 结束释放
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
