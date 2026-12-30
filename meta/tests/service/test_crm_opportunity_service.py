# -*- coding: utf-8 -*-
"""[2026-12-04] CRM P0 服务层测试：商机阶段守卫 / 金额一致性 / 终态锁定。

运行: python d:\\filework\\test.py --file meta/tests/service/test_crm_opportunity_service.py
"""
import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest  # noqa: E402

from meta.services.crm_opportunity_service import (  # noqa: E402
    CODE_AMOUNT_MISMATCH,
    CODE_STAGE_REGRESS,
    CODE_STAGE_SKIP,
    CODE_TERMINAL_LOCKED,
    CrmOpportunityError,
    CrmOpportunityService,
    ensure_editable,
    recompute_amount,
    validate_amount_head,
    validate_stage_change,
)
from meta.tests.shared.crm_p0_support import (  # noqa: E402
    SqliteDS,
    insert_opportunity,
    new_connection,
    seed_customer,
)


@pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)


@pytest.fixture()
def env():
    conn = new_connection()
    seed_customer(conn, name='商机客户')
    yield conn, SqliteDS(conn)
    conn.close()


def _add_line(ds, opportunity_id, quantity=2, unit_price=50, discount_rate=0):
    # 行金额由 crm_opportunity_line 拦截器在通用写路径计算；
    # 这里直插 SQL 时需自行带上同样的口径。
    amount = round(quantity * unit_price * (1 - discount_rate / 100.0), 2)
    ds.insert('crm_opportunity_lines', {
        'opportunity_id': opportunity_id,
        'line_no': 1,
        'quantity': quantity,
        'unit_price': unit_price,
        'discount_rate': discount_rate,
        'amount': amount,
    })


def test_stage_cannot_skip(env):
    _, ds = env
    opp_id = insert_opportunity(ds._conn, stage='qualify')
    with pytest.raises(CrmOpportunityError) as exc:
        validate_stage_change(ds, opp_id, 'propose')
    assert exc.value.code == CODE_STAGE_SKIP

    # 多步回退同样按跳阶拒绝（即使有回退权限）
    far_id = insert_opportunity(ds._conn, stage='propose')
    with pytest.raises(CrmOpportunityError) as exc:
        validate_stage_change(ds, far_id, 'qualify',
                              has_regress_permission=True,
                              close_reason='重评')
    assert exc.value.code == CODE_STAGE_SKIP


def test_stage_cannot_regress_without_permission(env):
    _, ds = env
    opp_id = insert_opportunity(ds._conn, stage='develop')
    with pytest.raises(CrmOpportunityError) as exc:
        validate_stage_change(ds, opp_id, 'qualify')
    assert exc.value.code == CODE_STAGE_REGRESS

    with pytest.raises(CrmOpportunityError) as exc:
        validate_stage_change(ds, opp_id, 'qualify',
                              has_regress_permission=True)
    assert exc.value.code == CODE_STAGE_REGRESS  # 有权限但缺原因


def test_stage_regress_with_permission_and_reason(env):
    _, ds = env
    opp_id = insert_opportunity(ds._conn, stage='develop')
    validate_stage_change(ds, opp_id, 'qualify',
                          has_regress_permission=True,
                          close_reason='客户预算推迟')


def test_stage_order_comes_from_enum_metadata(env):
    """阶段顺序读 enum_values.sort_order，而不是代码常量。"""
    conn, ds = env
    opp_id = insert_opportunity(conn, stage='negotiate')
    with pytest.raises(CrmOpportunityError) as exc:
        validate_stage_change(ds, opp_id, 'qualify')
    assert exc.value.code == CODE_STAGE_SKIP

    # 把 negotiate 调到字典首位后，negotiate → qualify 变成前进一格
    conn.execute(
        "UPDATE enum_values SET sort_order = 0 "
        "WHERE enum_type_id = 'crm_opportunity_stage' AND code = 'negotiate'")
    validate_stage_change(ds, opp_id, 'qualify')


def test_terminal_opportunity_is_locked(env):
    conn, ds = env
    opp_id = insert_opportunity(conn)
    service = CrmOpportunityService(ds)
    service.win(opp_id, actor='tester')

    row = ds.query('SELECT * FROM crm_opportunities WHERE id = ?', [opp_id])[0]
    assert row['status'] == 'won'
    assert row['actual_close_date']
    with pytest.raises(CrmOpportunityError) as exc:
        ensure_editable(ds, opp_id)
    assert exc.value.code == CODE_TERMINAL_LOCKED


def test_reopen_clears_close_facts(env):
    conn, ds = env
    opp_id = insert_opportunity(conn)
    service = CrmOpportunityService(ds)
    service.lose(opp_id, actor='tester', loss_reason='价格')

    service.reopen(opp_id, actor='tester')

    row = ds.query('SELECT * FROM crm_opportunities WHERE id = ?', [opp_id])[0]
    assert row['status'] == 'open'
    assert row['actual_close_date'] is None
    assert row['loss_reason'] is None


def test_recompute_amount_from_lines(env):
    conn, ds = env
    opp_id = insert_opportunity(conn, amount=0)
    _add_line(ds, opp_id, quantity=3, unit_price=33.33, discount_rate=10)

    recompute_amount(ds, opp_id)

    row = ds.query('SELECT amount FROM crm_opportunities WHERE id = ?', [opp_id])[0]
    assert abs(row['amount'] - 89.99) < 0.005


def test_head_amount_must_match_lines(env):
    conn, ds = env
    opp_id = insert_opportunity(conn, amount=0)
    _add_line(ds, opp_id, quantity=1, unit_price=100)
    recompute_amount(ds, opp_id)

    with pytest.raises(CrmOpportunityError) as exc:
        validate_amount_head(ds, opp_id, 120)
    assert exc.value.code == CODE_AMOUNT_MISMATCH
    # 与行汇总一致时允许
    validate_amount_head(ds, opp_id, 100)


def test_no_lines_keeps_head_amount(env):
    conn, ds = env
    opp_id = insert_opportunity(conn, amount=250)
    recompute_amount(ds, opp_id)
    row = ds.query('SELECT amount FROM crm_opportunities WHERE id = ?', [opp_id])[0]
    assert abs(row['amount'] - 250) < 0.005