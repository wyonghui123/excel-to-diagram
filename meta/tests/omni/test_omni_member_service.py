# ALLOW_RAW_SQL: O4-T2 会员服务测试需在内存库自建 parties/person_profiles 最小扩展表，并直查 SQL 验证脱敏与账本副作用
# -*- coding: utf-8 -*-
"""O4-T2 会员 OneID 服务测试：注册 / 绑定 / 解绑 / 换绑 / 合并 / 拆分 / 状态机。"""
from __future__ import annotations

import hashlib

import pytest

from meta.migrations import v593__omni_member_metadata as v593
from meta.services.member_account_service import MemberAccountService
from meta.services.omni_common import OmniError
from meta.tests.omni.omni_fixtures import build_omni_conn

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
"""


@pytest.fixture
def env():
    conn, ds = build_omni_conn(shared_profile=False)
    conn.executescript(MEMBER_EXT_DDL)
    v593.migrate_conn(conn)
    svc = MemberAccountService(ds)
    return conn, ds, svc


def _register(svc, phone='13800138000', name='张三', **extra):
    payload = {'phone': phone, 'name': name}
    payload.update(extra)
    return svc.register(payload, actor='tester')


def test_register_normalizes_masks_and_creates_person_party(env):
    conn, _ds, svc = env
    result = _register(svc, phone='138-0013-8000', name='张三',
                       register_channel='web')
    assert result['success'] is True
    assert result['member_no'].startswith('M')
    assert result['status'] == 'active'
    assert result['primary_phone'] == '138****8000'
    assert result['tier_code'] == 'normal'
    assert result['points_balance'] == 0
    assert result['identity_count'] == 1
    ident = result['identities'][0]
    assert ident['identity_type'] == 'phone'
    assert ident['channel'] == 'global'
    assert ident['is_primary'] is True
    assert ident['identity_value_mask'] == '138****8000'

    raw = conn.execute(
        'SELECT primary_phone, primary_phone_hash, party_id FROM member_accounts '
        'WHERE id=?', (result['id'],)).fetchone()
    assert raw[0] == '+8613800138000'
    assert raw[1] == hashlib.sha256('+8613800138000'.encode('utf-8')).hexdigest()
    party = conn.execute('SELECT name, party_type FROM parties WHERE id=?',
                         (raw[2],)).fetchone()
    assert party == ('张三', 'person')
    stored = conn.execute(
        "SELECT identity_value_hash, identity_value_mask FROM member_identities "
        "WHERE member_id=?", (result['id'],)).fetchone()
    assert stored[0] == raw[1]
    assert '13800138000' not in str(stored)
    events = [item['event'] for item in svc.emitted_events]
    assert 'omni.member.registered' in events
    assert 'omni.member.identity_bound' in events

    with pytest.raises(OmniError) as exc:
        _register(svc, phone='12345', name='坏号码')
    assert exc.value.code == 'MEMBER_PHONE_INVALID'


def test_register_conflict_and_party_validation(env):
    conn, _ds, svc = env
    first = _register(svc, phone='13800138001', name='甲')
    with pytest.raises(OmniError) as exc:
        _register(svc, phone='13800138001', name='乙')
    assert exc.value.code == 'MEMBER_IDENTITY_CONFLICT'
    assert exc.value.http_status == 409
    assert exc.value.details['existing_member_id'] == first['id']
    assert exc.value.details['suggested_merge']['requires_merge'] is True
    count = conn.execute('SELECT COUNT(*) FROM member_accounts').fetchone()[0]
    assert count == 1
    conflict_audit = conn.execute(
        "SELECT COUNT(*) FROM audit_logs WHERE action='omni.member.identity_conflict'"
    ).fetchone()[0]
    assert conflict_audit >= 1

    conn.execute(
        "INSERT INTO parties (code, name, party_type, status, tenant_id) "
        "VALUES ('ORG001', '某公司', 'org', 'active', 1)")
    org_party_id = conn.execute(
        "SELECT id FROM parties WHERE code='ORG001'").fetchone()[0]
    with pytest.raises(OmniError) as exc:
        _register(svc, phone='13800138002', party_id=org_party_id)
    assert exc.value.code == 'MEMBER_PARTY_NOT_PERSON'
    with pytest.raises(OmniError) as exc:
        _register(svc, phone='13800138002', party_id=999999)
    assert exc.value.code == 'MEMBER_PARTY_NOT_FOUND'

    conn.execute(
        "INSERT INTO parties (code, name, party_type, status, tenant_id) "
        "VALUES ('PER001', '自然人', 'person', 'active', 1)")
    person_party_id = conn.execute(
        "SELECT id FROM parties WHERE code='PER001'").fetchone()[0]
    ok = _register(svc, phone='13800138003', party_id=person_party_id)
    assert ok['party_id'] == person_party_id
    with pytest.raises(OmniError) as exc:
        _register(svc, phone='13800138004', party_id=person_party_id)
    assert exc.value.code == 'MEMBER_PARTY_ALREADY_REGISTERED'


def test_bind_identity_idempotent_conflict_and_capability(env):
    _conn, ds, svc = env
    m1 = _register(svc, phone='13800138011', name='甲')
    m2 = _register(svc, phone='13800138012', name='乙')
    ident = svc.identity

    bound = ident.bind_identity({
        'member_id': m1['id'], 'identity_type': 'phone',
        'identity_value': '13900139001', 'channel': 'global',
        'is_primary': False,
    }, actor='tester')
    assert bound['success'] is True and bound['idempotent'] is False
    again = ident.bind_identity({
        'member_id': m1['id'], 'identity_type': 'phone',
        'identity_value': '13900139001', 'channel': 'global',
    }, actor='tester')
    assert again['idempotent'] is True
    # 非主手机号绑定不覆盖账户主手机号
    account = svc.get_account(m1['id'])
    assert account['primary_phone'] == '138****8011'
    assert account['identity_count'] == 2

    with pytest.raises(OmniError) as exc:
        ident.bind_identity({
            'member_id': m2['id'], 'identity_type': 'phone',
            'identity_value': '13900139001', 'channel': 'global',
        }, actor='tester')
    assert exc.value.code == 'MEMBER_IDENTITY_CONFLICT'
    assert exc.value.http_status == 409
    assert exc.value.details['existing_member_id'] == m1['id']
    assert exc.value.details['suggested_merge']['source_member_id'] == m1['id']

    # 平台类身份禁止落自营渠道
    with pytest.raises(OmniError) as exc:
        ident.bind_identity({
            'member_id': m1['id'], 'identity_type': 'openid',
            'identity_value': 'openid-001', 'channel': 'web',
        }, actor='tester')
    assert exc.value.code == 'MEMBER_CHANNEL_CAPABILITY_UNSUPPORTED'

    # 平台渠道默认能力矩阵不支持（fail-closed）
    with pytest.raises(OmniError) as exc:
        ident.bind_identity({
            'member_id': m1['id'], 'identity_type': 'openid',
            'identity_value': 'openid-001', 'channel': 'taobao',
            'shop_id': 1,
        }, actor='tester')
    assert exc.value.code == 'MEMBER_CHANNEL_CAPABILITY_UNSUPPORTED'
    assert exc.value.details['support_status'] == 'unsupported'
    assert exc.value.details['configured'] is True

    ds.execute(
        "UPDATE member_channel_capabilities SET support_status='supported' "
        "WHERE channel_code='taobao' AND capability='identity_bind'")
    with pytest.raises(OmniError) as exc:
        ident.bind_identity({
            'member_id': m1['id'], 'identity_type': 'openid',
            'identity_value': 'openid-001', 'channel': 'taobao',
        }, actor='tester')
    assert exc.value.code == 'MEMBER_SHOP_REQUIRED'
    ok = ident.bind_identity({
        'member_id': m1['id'], 'identity_type': 'openid',
        'identity_value': 'openid-001', 'channel': 'taobao',
        'shop_id': 8, 'external_member_no': 'TB-001',
    }, actor='tester')
    assert ok['identity']['channel'] == 'taobao'
    assert ok['identity']['shop_id'] == 8


def test_unbind_and_rebind_identity(env):
    conn, _ds, svc = env
    m = _register(svc, phone='13800138021', name='丙')
    ident = svc.identity
    primary_id = m['identities'][0]['id']

    with pytest.raises(OmniError) as exc:
        ident.unbind_identity(primary_id, '', actor='tester')
    assert exc.value.code == 'MEMBER_UNBIND_REASON_REQUIRED'
    done = ident.unbind_identity(primary_id, '用户申请解绑', actor='tester')
    assert done['identity']['status'] == 'unbound'
    account = svc.get_account(m['id'])
    assert account['primary_phone'] is None
    assert account['identity_count'] == 0
    log = conn.execute(
        "SELECT action, reason FROM member_merge_logs WHERE merged_member_id IS NULL "
        "AND survivor_member_id=? ORDER BY id DESC LIMIT 1", (m['id'],)).fetchone()
    assert log == ('unbind', '用户申请解绑')

    # 换绑：旧身份 replaced，新身份 active 且账户主手机号更新
    m2 = _register(svc, phone='13800138022', name='丁')
    old_id = m2['identities'][0]['id']
    rebound = ident.rebind_identity({
        'identity_id': old_id, 'identity_value': '13700137022',
        'reason': '换手机号',
    }, actor='tester')
    assert rebound['old_identity_id'] == old_id
    assert rebound['identity']['identity_value_mask'] == '137****7022'
    assert rebound['identity']['is_primary'] is True
    old_row = ident.get_identity(old_id)
    assert old_row['status'] == 'replaced'
    assert old_row['unbind_reason'] == 'rebind: 换手机号'
    refreshed = svc.get_account(m2['id'])
    assert refreshed['primary_phone'] == '137****7022'
    assert refreshed['identity_count'] == 1
    logs = conn.execute(
        "SELECT action FROM member_merge_logs WHERE survivor_member_id=? "
        "ORDER BY id ASC", (m2['id'],)).fetchall()
    assert [item[0] for item in logs].count('unbind') >= 1


def test_merge_transfers_identities_balances_tier_and_is_idempotent(env):
    conn, ds, svc = env
    source = _register(svc, phone='13800138031', name='来源', tier_code='gold')
    target = _register(svc, phone='13800138032', name='保留')
    s_id, t_id = source['id'], target['id']
    ds.execute(
        'UPDATE member_accounts SET points_balance=300, growth_total=200 '
        'WHERE id=?', [s_id])
    ds.execute(
        'UPDATE member_accounts SET points_balance=50, growth_total=100 '
        'WHERE id=?', [t_id])
    # 来源手机号验证时间更晚 -> 合并后采用来源手机号
    ds.execute(
        "UPDATE member_identities SET verified_at='2099-01-01 00:00:00' "
        "WHERE member_id=?", [s_id])

    with pytest.raises(OmniError) as exc:
        svc.merge_accounts(s_id, t_id, '')
    assert exc.value.code == 'MEMBER_MERGE_REASON_REQUIRED'
    with pytest.raises(OmniError) as exc:
        svc.merge_accounts(s_id, s_id, '自合并')
    assert exc.value.code == 'MEMBER_MERGE_SELF'

    merged = svc.merge_accounts(s_id, t_id, '同一人重复注册', actor='tester')
    assert merged['success'] is True and merged['idempotent'] is False
    assert merged['id'] == t_id
    assert merged['points_balance'] == 350
    assert merged['growth_total'] == 300
    assert merged['tier_code'] == 'gold'
    assert merged['tier_rank'] == 3
    assert merged['primary_phone'] == '138****8031'
    src_ident = [i for i in merged['identities']
                 if i['identity_value_mask'] == '138****8031']
    assert len(src_ident) == 1 and src_ident[0]['member_id'] == t_id
    primary_phones = [i for i in merged['identities']
                      if i['identity_type'] == 'phone'
                      and i['channel'] == 'global' and i['is_primary']]
    assert len(primary_phones) == 1
    assert primary_phones[0]['identity_value_mask'] == '138****8031'

    source_row = conn.execute(
        'SELECT status, merged_into_member_id, points_balance, growth_total '
        'FROM member_accounts WHERE id=?', (s_id,)).fetchone()
    assert source_row == ('merged', t_id, 0, 0)
    ledger = conn.execute(
        'SELECT change_type, points_delta, growth_delta, biz_key '
        'FROM member_growth_ledgers WHERE member_id=? AND biz_key=?',
        (t_id, 'merge:%s:%s:transfer' % (s_id, t_id))).fetchone()
    assert ledger == ('adjust', 300, 200, 'merge:%s:%s:transfer' % (s_id, t_id))
    log = conn.execute(
        "SELECT id, snapshot FROM member_merge_logs WHERE action='merge' "
        "AND survivor_member_id=? AND merged_member_id=?", (t_id, s_id)).fetchone()
    assert log is not None
    assert 'merge:%s:%s' % (s_id, t_id) in log[1]
    events = [item['event'] for item in svc.emitted_events]
    assert 'omni.member.merged' in events

    # 幂等：重复合并不重复迁移余额
    again = svc.merge_accounts(s_id, t_id, '重复提交', actor='tester')
    assert again['idempotent'] is True
    assert again['merge_log_id'] == log[0]
    target_after = conn.execute(
        'SELECT points_balance, growth_total FROM member_accounts WHERE id=?',
        (t_id,)).fetchone()
    assert target_after == (350, 300)
    ledger_count = conn.execute(
        'SELECT COUNT(*) FROM member_growth_ledgers WHERE biz_key=?',
        ('merge:%s:%s:transfer' % (s_id, t_id),)).fetchone()[0]
    assert ledger_count == 1

    other = _register(svc, phone='13800138033', name='第三')
    with pytest.raises(OmniError) as exc:
        svc.merge_accounts(s_id, other['id'], '换目标')
    assert exc.value.code == 'MEMBER_ALREADY_MERGED'


def test_unmerge_restores_identities_and_conserves_balance(env):
    conn, ds, svc = env
    source = _register(svc, phone='13800138041', name='来源')
    target = _register(svc, phone='13800138042', name='保留')
    s_id, t_id = source['id'], target['id']
    ds.execute(
        'UPDATE member_accounts SET points_balance=100, growth_total=60 '
        'WHERE id=?', [s_id])
    merged = svc.merge_accounts(s_id, t_id, '误合并', actor='tester')
    assert merged['points_balance'] == 100
    # 合并后保留账户消费掉部分积分，仅剩 30
    ds.execute(
        'UPDATE member_accounts SET points_balance=30, growth_total=40 '
        'WHERE id=?', [t_id])

    with pytest.raises(OmniError) as exc:
        svc.unmerge_account(t_id)
    assert exc.value.code == 'MEMBER_NOT_MERGED'

    result = svc.unmerge_account(s_id, reason='拆分还原', actor='tester')
    assert result['status'] == 'active'
    assert result['merged_into_member_id'] is None
    assert result['points_balance'] == 30
    assert result['growth_total'] == 40
    assert result['adjusted'] is True
    assert result['points_moved_back'] == 30
    assert result['restored_identity_ids']
    masks = [i['identity_value_mask'] for i in result['identities']]
    assert masks == ['138****8041']
    survivor = svc.get_account(t_id)
    assert survivor['points_balance'] == 0
    assert survivor['growth_total'] == 0
    assert [i['identity_value_mask'] for i in survivor['identities']] == [
        '138****8042']
    # 台账成对且不出现负余额
    out_row = conn.execute(
        'SELECT points_delta FROM member_growth_ledgers WHERE biz_key LIKE ?',
        ('unmerge:%s:%%:out' % s_id,)).fetchone()
    in_row = conn.execute(
        'SELECT points_delta FROM member_growth_ledgers WHERE biz_key LIKE ?',
        ('unmerge:%s:%%:in' % s_id,)).fetchone()
    assert out_row == (-30,)
    assert in_row == (30,)
    unmerge_log = conn.execute(
        "SELECT id FROM member_merge_logs WHERE action='unmerge' AND "
        "survivor_member_id=? AND merged_member_id=?", (t_id, s_id)).fetchone()
    assert unmerge_log is not None
    events = [item['event'] for item in svc.emitted_events]
    assert 'omni.member.unmerged' in events


def test_unmerge_clears_adopted_phone_hash_on_survivor(env):
    conn, ds, svc = env
    source = _register(svc, phone='13800138051', name='来源')
    target = _register(svc, phone='13800138052', name='保留')
    s_id, t_id = source['id'], target['id']
    ds.execute(
        "UPDATE member_identities SET verified_at='2099-01-02 00:00:00' "
        "WHERE member_id=?", [s_id])
    merged = svc.merge_accounts(s_id, t_id, '合并取更晚手机号', actor='tester')
    assert merged['primary_phone'] == '138****8051'
    svc.unmerge_account(s_id, reason='还原', actor='tester')
    survivor = svc.get_account(t_id)
    # 被采用手机号已随身份迁回，保留账户明文派生列清空，不残留他人号码
    assert survivor['primary_phone'] is None
    masks = sorted(i['identity_value_mask'] for i in survivor['identities'])
    assert masks == ['138****8052']
    raw_hash = conn.execute(
        'SELECT primary_phone, primary_phone_hash FROM member_accounts WHERE id=?',
        (t_id,)).fetchone()
    assert raw_hash == (None, None)


def test_change_status_freeze_unfreeze_close(env):
    conn, _ds, svc = env
    member = _register(svc, phone='13800138061', name='状态测试')
    member_id = member['id']
    identity_id = member['identities'][0]['id']

    frozen = svc.change_status(member_id, 'frozen', '风控冻结', actor='tester')
    assert frozen['status'] == 'frozen'
    with pytest.raises(OmniError) as exc:
        svc.change_status(member_id, 'frozen')
    assert exc.value.code == 'MEMBER_STATUS_TRANSITION_INVALID'
    with pytest.raises(OmniError) as exc:
        svc.identity.bind_identity({
            'member_id': member_id, 'identity_type': 'phone',
            'identity_value': '13900139061', 'channel': 'global',
        }, actor='tester')
    assert exc.value.code == 'MEMBER_ACCOUNT_NOT_ACTIVE'
    active = svc.change_status(member_id, 'active', '解冻', actor='tester')
    assert active['status'] == 'active'
    with pytest.raises(OmniError) as exc:
        svc.change_status(member_id, 'active')
    assert exc.value.code == 'MEMBER_STATUS_TRANSITION_INVALID'

    conn.execute('UPDATE member_accounts SET points_balance=10 WHERE id=?',
                 (member_id,))
    with pytest.raises(OmniError) as exc:
        svc.change_status(member_id, 'closed', '注销')
    assert exc.value.code == 'MEMBER_CLOSE_BALANCE_NOT_ZERO'
    conn.execute('UPDATE member_accounts SET points_balance=0 WHERE id=?',
                 (member_id,))
    conn.execute(
        "INSERT INTO member_consents (member_id, consent_type, channel, "
        "status, policy_version, granted_at, tenant_id, created_at) "
        "VALUES (?, 'marketing_sms', 'global', 'granted', 'v1', "
        "'2026-12-01 00:00:00', 1, '2026-12-01 00:00:00')", (member_id,))
    with pytest.raises(OmniError) as exc:
        svc.change_status(member_id, 'closed', '注销')
    assert exc.value.code == 'MEMBER_CONSENT_ACTIVE_ON_CLOSE'
    conn.execute(
        "UPDATE member_consents SET status='revoked', revoked_at=? "
        "WHERE member_id=?", ('2026-12-15 00:00:00', member_id))

    closed = svc.change_status(member_id, 'closed', '用户注销', actor='tester')
    assert closed['status'] == 'closed'
    assert closed['identity_count'] == 0
    assert closed['primary_phone'] == '138****8061'
    assert svc.identity.get_identity(identity_id)['status'] == 'unbound'
    events = [item['event'] for item in svc.emitted_events]
    assert 'omni.member.status_changed' in events
    with pytest.raises(OmniError) as exc:
        svc.get_account(999999)
    assert exc.value.code == 'MEMBER_ACCOUNT_NOT_FOUND'
    assert exc.value.http_status == 404


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
