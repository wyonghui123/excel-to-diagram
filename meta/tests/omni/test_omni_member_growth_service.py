# ALLOW_RAW_SQL: O4-T3 账本测试需直建 parties/person_profiles 扩展表并直查台账校验幂等/缓存/非负
# -*- coding: utf-8 -*-
"""O4-T3 会员积分 / 成长账本服务测试。"""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.unit

from meta.migrations import v593__omni_member_metadata as v593  # noqa: E402
from meta.services.member_account_service import MemberAccountService  # noqa: E402
from meta.services.member_growth_service import MemberGrowthService  # noqa: E402
from meta.services.omni_common import OmniError  # noqa: E402
from meta.tests.omni.omni_fixtures import build_omni_conn  # noqa: E402

MEMBER_EXT_DDL = """
CREATE TABLE IF NOT EXISTS parties (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(50) NOT NULL,
    name VARCHAR(200) NOT NULL,
    party_type VARCHAR(30) NOT NULL DEFAULT 'person',
    source VARCHAR(50),
    org_id INTEGER,
    status VARCHAR(20) NOT NULL DEFAULT 'active',
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS person_profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    party_id INTEGER NOT NULL,
    mobile VARCHAR(50),
    email VARCHAR(200),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    created_at VARCHAR(30),
    created_by VARCHAR(50),
    updated_by VARCHAR(50)
);
CREATE TABLE IF NOT EXISTS tasks (
    id VARCHAR(200) PRIMARY KEY, code VARCHAR(200),
    title VARCHAR(200) NOT NULL, description TEXT, type VARCHAR(200),
    status VARCHAR(200) DEFAULT 'pending', priority VARCHAR(200),
    executor_type VARCHAR(200), task_kind VARCHAR(40), inputs TEXT,
    created_at TEXT
);
"""


@pytest.fixture
def env():
    conn, ds = build_omni_conn(shared_profile=False)
    conn.executescript(MEMBER_EXT_DDL)
    v593.migrate_conn(conn)
    accounts = MemberAccountService(ds)
    growth = MemberGrowthService(ds)
    return conn, ds, accounts, growth


def _member(accounts, phone='13800138101', name='成长会员'):
    return accounts.register({'phone': phone, 'name': name}, actor='tester')


def test_post_entry_idempotent_and_recompute_consistency(env):
    conn, _ds, accounts, growth = env
    member = _member(accounts)
    mid = member['id']

    posted = growth.post_entry({
        'member_id': mid, 'change_type': 'earn', 'points_delta': 100,
        'growth_delta': 50, 'biz_key': 'seed:earn:1',
    }, actor='tester')
    assert posted['posted'] is True
    assert posted['balance']['points_balance'] == 100.0
    assert posted['balance']['growth_total'] == 50.0

    repeat = growth.post_entry({
        'member_id': mid, 'change_type': 'earn', 'points_delta': 100,
        'growth_delta': 50, 'biz_key': 'seed:earn:1',
    }, actor='tester')
    assert repeat['idempotent'] is True
    assert repeat['posted'] is False
    count = conn.execute(
        'SELECT COUNT(*) FROM member_growth_ledgers WHERE biz_key=?',
        ('seed:earn:1',)).fetchone()[0]
    assert count == 1
    assert any(e['event'] == 'omni.member.points_posted'
               for e in growth.emitted_events)

    # 缓存被篡改后重算回正
    conn.execute(
        'UPDATE member_accounts SET points_balance=999 WHERE id=?', (mid,))
    recomputed = growth.recompute_member(mid, actor='tester')
    assert recomputed['changed'] is True
    assert recomputed['after']['points_balance'] == 100.0
    assert recomputed['after']['growth_total'] == 50.0
    cached = conn.execute(
        'SELECT points_balance, growth_total FROM member_accounts WHERE id=?',
        (mid,)).fetchone()
    assert cached == (100.0, 50.0)


def test_redeem_insufficient_rejects_and_never_negative(env):
    conn, _ds, accounts, growth = env
    mid = _member(accounts, phone='13800138102')['id']
    growth.post_entry({
        'member_id': mid, 'change_type': 'earn', 'points_delta': 50,
        'growth_delta': 0, 'biz_key': 'seed:earn:2',
    })
    with pytest.raises(OmniError) as exc:
        growth.redeem(mid, 80, 'redeem:too-much', remark='超额兑换')
    assert exc.value.code == 'MEMBER_POINTS_INSUFFICIENT'
    assert exc.value.details['required'] == 80.0
    assert growth._compute_balances(mid)['points_balance'] == 50.0
    rows = conn.execute(
        "SELECT COUNT(*) FROM member_growth_ledgers WHERE member_id=? "
        "AND change_type='redeem'", (mid,)).fetchone()[0]
    assert rows == 0
    assert any(e['event'] == 'omni.member.points_insufficient'
               for e in growth.emitted_events)

    ok = growth.redeem(mid, 30, 'redeem:ok', remark='正常兑换')
    assert ok['posted'] is True
    assert ok['balance']['points_balance'] == 20.0


def test_earn_for_order_rules_idempotent_tier_and_capability(env):
    conn, _ds, accounts, growth = env
    mid = _member(accounts, phone='13800138103')['id']
    payload = {
        'member_id': mid, 'event': 'order_completed',
        'source_doc_type': 'sales_order', 'source_doc_id': 9001,
        'paid_amount': 1000, 'shipping_amount': 0,
        'channel': 'all', 'order_source': 'ecommerce',
        'member_tier_rank': 1,
    }
    first = growth.earn_for_order(payload, actor='tester')
    assert first['posted'] is True
    assert first['points'] == 1000.0
    assert first['growth'] == 1000.0
    assert first['entry']['biz_key'] == 'sales_order:9001:earn'
    assert first['tier']['tier_code'] == 'silver'
    assert first['tier']['tier_changed'] is True

    again = growth.earn_for_order(payload, actor='tester')
    assert again['idempotent'] is True
    assert again['balance']['points_balance'] == 1000.0
    count = conn.execute(
        "SELECT COUNT(*) FROM member_growth_ledgers WHERE biz_key="
        "'sales_order:9001:earn'").fetchone()[0]
    assert count == 1
    tier_id = conn.execute(
        'SELECT tier_id FROM member_accounts WHERE id=?', (mid,)).fetchone()[0]
    silver_id = conn.execute(
        "SELECT id FROM member_tiers WHERE tier_code='silver'").fetchone()[0]
    assert tier_id == silver_id

    # 平台渠道未配置 points_sync 能力 → fail-closed
    with pytest.raises(OmniError) as exc:
        growth.earn_for_order(dict(
            payload, source_doc_id=9002, member_channel='taobao'))
    assert exc.value.code == 'MEMBER_CHANNEL_CAPABILITY_UNSUPPORTED'


def test_reverse_for_return_full_partial_and_idempotent(env):
    conn, _ds, accounts, growth = env
    mid = _member(accounts, phone='13800138104')['id']
    growth.post_entry({
        'member_id': mid, 'change_type': 'earn', 'points_delta': 200,
        'growth_delta': 200, 'biz_key': 'sales_order:9101:earn',
        'source_doc_type': 'sales_order', 'source_doc_id': 9101,
    })
    growth.redeem(mid, 150, 'redeem:9101')
    assert growth._compute_balances(mid) == {
        'points_balance': 50.0, 'growth_total': 200.0}

    partial = growth.reverse_for_return({
        'original_source_doc_type': 'sales_order',
        'original_source_doc_id': 9101,
        'return_type': 'sales_return', 'return_id': 7001,
        'reason': '退货',
    }, actor='tester')
    assert partial['adjusted'] is True
    balance = growth._compute_balances(mid)
    assert balance['points_balance'] == 0.0
    assert balance['growth_total'] == 0.0
    basis = partial['entry']['calc_basis']
    assert basis['want_points'] == 200.0
    assert basis['reversed_points'] == 50.0
    assert basis['adjusted'] is True

    again = growth.reverse_for_return({
        'original_source_doc_type': 'sales_order',
        'original_source_doc_id': 9101,
        'return_type': 'sales_return', 'return_id': 7001,
    })
    assert again['idempotent'] is True

    # 足额冲正
    mid2 = _member(accounts, phone='13800138105')['id']
    growth.post_entry({
        'member_id': mid2, 'change_type': 'earn', 'points_delta': 300,
        'growth_delta': 300, 'biz_key': 'sales_order:9102:earn',
        'source_doc_type': 'sales_order', 'source_doc_id': 9102,
    })
    full = growth.reverse_for_return({
        'original_source_doc_type': 'sales_order',
        'original_source_doc_id': 9102,
        'return_type': 'retail_return', 'return_id': 7002,
        'reason': '全额退货',
    }, actor='tester')
    assert full['adjusted'] is False
    assert full['entry']['points_delta'] == -300.0
    assert growth._compute_balances(mid2) == {
        'points_balance': 0.0, 'growth_total': 0.0}

    skipped = growth.reverse_for_return({
        'original_source_doc_type': 'sales_order',
        'original_source_doc_id': 999999,
        'return_type': 'sales_return', 'return_id': 7003,
    })
    assert skipped['skipped'] is True
    assert skipped['reason'] == 'no_original_earn'
    assert skipped['posted'] is False


def test_expire_points_job_and_idempotency(env):
    conn, _ds, accounts, growth = env
    mid = _member(accounts, phone='13800138106')['id']
    growth.post_entry({
        'member_id': mid, 'change_type': 'earn', 'points_delta': 100,
        'growth_delta': 100, 'biz_key': 'earn:expiring',
        'expires_at': '2026-01-01 00:00:00',
    })
    growth.redeem(mid, 40, 'redeem:before-expire')
    growth.post_entry({
        'member_id': mid, 'change_type': 'earn', 'points_delta': 50,
        'growth_delta': 50, 'biz_key': 'earn:future',
        'expires_at': '2030-01-01 00:00:00',
    })
    assert growth._compute_balances(mid)['points_balance'] == 110.0

    first = growth.expire_points(moment='2026-06-01 00:00:00', actor='job')
    assert first['expired_count'] == 1
    assert first['total_points_expired'] == 60.0
    assert growth._compute_balances(mid)['points_balance'] == 50.0

    second = growth.expire_points(moment='2026-06-01 00:00:00', actor='job')
    assert second['expired_count'] == 0
    expire_rows = conn.execute(
        "SELECT COUNT(*) FROM member_growth_ledgers WHERE member_id=? "
        "AND change_type='expire'", (mid,)).fetchone()[0]
    assert expire_rows == 1


def test_limited_capability_degrades_and_inactive_or_expired_rejects(env):
    conn, _ds, accounts, growth = env
    mid = _member(accounts, phone='13800138107')['id']
    payload = {
        'member_id': mid, 'event': 'order_completed',
        'source_doc_type': 'sales_order', 'source_doc_id': 9201,
        'paid_amount': 100, 'shipping_amount': 0,
        'channel': 'all', 'order_source': 'ecommerce',
        'member_tier_rank': 0, 'member_channel': 'taobao',
    }

    def _set(status, enabled=1, valid_to=None, note=None):
        conn.execute(
            "UPDATE member_channel_capabilities SET support_status=?, "
            "is_enabled=?, valid_to=?, limitation_note=? WHERE "
            "channel_code='taobao' AND capability='points_sync'",
            (status, enabled, valid_to, note))
        conn.commit()

    # limited = 允许但降级标记（原样回传 capability 行）
    _set('limited', note='仅同步历史积分')
    degraded = growth.earn_for_order(payload, actor='tester')
    assert degraded['posted'] is True
    assert degraded['capability']['support_status'] == 'limited'
    assert degraded['capability']['limitation_note'] == '仅同步历史积分'

    # 拒绝路径：unsupported / 停用 / 过期（fail-closed）
    cases = (
        ('unsupported', 1, None),
        ('limited', 0, None),
        ('supported', 1, '2021-01-01 00:00:00'),
    )
    for idx, (status, enabled, valid_to) in enumerate(cases):
        _set(status, enabled, valid_to)
        with pytest.raises(OmniError) as exc:
            growth.earn_for_order(dict(payload, source_doc_id=9300 + idx))
        assert exc.value.code == 'MEMBER_CHANNEL_CAPABILITY_UNSUPPORTED'
        assert exc.value.details['configured'] is True

    _set('supported')
    ok = growth.earn_for_order(dict(payload, source_doc_id=9400),
                               actor='tester')
    assert ok['posted'] is True
    assert ok['capability']['support_status'] == 'supported'
    total = conn.execute(
        "SELECT COUNT(*) FROM member_growth_ledgers WHERE member_id=? "
        "AND change_type='earn'", (mid,)).fetchone()[0]
    assert total == 2


def test_concurrent_duplicate_posting_and_overspend_guard(env):
    conn, _ds, accounts, growth = env
    mid = _member(accounts, phone='13800138108')['id']
    growth.post_entry({
        'member_id': mid, 'change_type': 'earn', 'points_delta': 100,
        'growth_delta': 100, 'biz_key': 'race:earn:1',
    })
    # 并发同 biz_key：后到者走幂等分支，不重复计分
    dup = growth.post_entry({
        'member_id': mid, 'change_type': 'earn', 'points_delta': 100,
        'growth_delta': 100, 'biz_key': 'race:earn:1',
    })
    assert dup['idempotent'] is True
    assert dup['balance']['points_balance'] == 100.0

    # 余额重算在事务内执行：两次减分不超扣
    growth.redeem(mid, 60, 'race:redeem:1')
    with pytest.raises(OmniError) as exc:
        growth.redeem(mid, 60, 'race:redeem:2')
    assert exc.value.code == 'MEMBER_POINTS_INSUFFICIENT'
    assert exc.value.http_status == 409
    assert exc.value.details['points_balance'] == 40.0
    # 失败分支回滚：不落流水、余额保持 40，并生成人工处理任务
    redeem_rows = conn.execute(
        "SELECT COUNT(*) FROM member_growth_ledgers WHERE member_id=? "
        "AND change_type='redeem'", (mid,)).fetchone()[0]
    assert redeem_rows == 1
    assert growth._compute_balances(mid)['points_balance'] == 40.0
    task_rows = conn.execute(
        "SELECT COUNT(*) FROM tasks WHERE task_kind="
        "'member_points_insufficient'").fetchone()[0]
    assert task_rows == 1

    # 负向 adjust 越界同样拒绝，不允许负余额
    with pytest.raises(OmniError) as exc2:
        growth.adjust(mid, -41, 0, 'race:adjust:neg')
    assert exc2.value.code == 'MEMBER_POINTS_INSUFFICIENT'
    assert growth._compute_balances(mid)['points_balance'] == 40.0
    ledger_total = conn.execute(
        "SELECT COUNT(*) FROM member_growth_ledgers WHERE member_id=?",
        (mid,)).fetchone()[0]
    assert ledger_total == 2


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
