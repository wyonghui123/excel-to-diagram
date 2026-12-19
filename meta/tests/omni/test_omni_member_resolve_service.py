# ALLOW_RAW_SQL: M1 识别服务测试需在内存库自建会员最小扩展表，并直查 SQL 验证审计与状态副作用
# -*- coding: utf-8 -*-
"""M1 会员识别服务测试（MP-T14）：多标识识别 / 渠道回退 / 状态语义 / 合并链 / 冲突 / 审计白名单。"""
from __future__ import annotations

import json

import pytest

from meta.migrations import v593__omni_member_metadata as v593
from meta.migrations import v595__omni_member_attribution as v595
from meta.services.member_account_service import MemberAccountService
from meta.services.member_attribution_service import MemberAttributionService
from meta.services.member_resolve_service import MemberResolveService
from meta.services.omni_common import OmniError
from meta.tests.omni.omni_fixtures import build_omni_conn

from meta.tests import test_db_support as _tds


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

pytestmark = pytest.mark.unit

SHOP_ID = 7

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
    v595.migrate_conn(conn)
    svc = MemberAccountService(ds)
    resolve = MemberResolveService(ds)
    attr = MemberAttributionService(ds)
    return conn, ds, svc, resolve, attr


def _register(svc, phone, name='识别会员', **extra):
    payload = {'phone': phone, 'name': name}
    payload.update(extra)
    return svc.register(payload, actor='tester')


def test_resolve_by_identifier_types_and_channel_fallback(env):
    conn, _ds, svc, resolve, _attr = env
    member = _register(svc, '13800138201', name='张三')
    mid = member['id']

    by_no = resolve.resolve('member_no', member['member_no'], actor='tester')
    assert by_no['found'] is True and by_no['usable'] is True
    assert by_no['member_id'] == mid
    assert by_no['member']['id'] == mid
    assert by_no['member']['status'] == 'active'
    assert by_no['member']['display_name'] == '张**'
    assert by_no['member']['primary_phone_mask'] == '138****8201'
    assert by_no['matched_by'] == 'member_no'
    assert by_no['normalized'] is False
    assert by_no['normalized_from_member_id'] is None
    assert by_no['warnings'] == []
    assert by_no['current_attribution'] is None
    assert '13800138201' not in str(by_no)

    # 手机号规范化 + channel 未命中精确渠道时回退 global
    by_phone = resolve.resolve('phone', '138-0013-8201', channel='web')
    assert by_phone['member_id'] == mid
    assert by_phone['matched_by'] == 'phone'
    assert by_phone['phone_mask'] == '138****8201'

    svc.identity.bind_identity({
        'member_id': mid, 'identity_type': 'member_card',
        'identity_value': 'CARD-0001', 'channel': 'pos', 'shop_id': SHOP_ID,
    }, actor='tester')
    card = resolve.resolve('member_card', 'CARD-0001', channel='pos')
    assert card['member_id'] == mid
    assert card['matched_by'] == 'member_card'

    # identity：external_member_no + channel + shop_id 精确
    svc.identity.bind_identity({
        'member_id': mid, 'identity_type': 'member_card',
        'identity_value': 'CARD-0002', 'channel': 'pos',
        'shop_id': SHOP_ID, 'external_member_no': 'EXT-0001',
    }, actor='tester')
    ext = resolve.resolve('identity', 'EXT-0001', channel='pos',
                          shop_id=SHOP_ID)
    assert ext['member_id'] == mid
    assert ext['matched_by'] == 'identity'

    # 成功识别不写审计
    assert conn.execute(
        "SELECT COUNT(*) FROM audit_logs WHERE action IN "
        "('member_resolve_denied', 'member_resolve_normalized')"
    ).fetchone()[0] == 0

    # channel 精确未命中且 global 无记录 → 404 并写拒绝审计
    with pytest.raises(OmniError) as exc:
        resolve.resolve('member_card', 'CARD-0001', channel='web')
    assert exc.value.code == 'MEMBER_RESOLVE_NOT_FOUND'
    assert exc.value.http_status == 404
    assert conn.execute(
        "SELECT COUNT(*) FROM audit_logs WHERE action='member_resolve_denied'"
    ).fetchone()[0] == 1


def test_resolve_no_fallback_to_primary_phone_hash_and_deny_audit(env):
    conn, _ds, svc, resolve, _attr = env
    member = _register(svc, '13900139202', name='李四')
    identity_id = member['identities'][0]['id']
    conn.execute(
        "UPDATE member_identities SET status='unbound' WHERE id=?",
        (identity_id,))
    phone_hash = conn.execute(
        'SELECT primary_phone_hash FROM member_accounts WHERE id=?',
        (member['id'],)).fetchone()[0]
    assert phone_hash  # 账户主手机号哈希仍有值，但识别不得回退读取

    with pytest.raises(OmniError) as exc:
        resolve.resolve('phone', '13900139202', channel='global', actor='tester')
    assert exc.value.code == 'MEMBER_RESOLVE_NOT_FOUND'
    assert exc.value.http_status == 404

    row = conn.execute(
        "SELECT object_type, extra_data FROM audit_logs "
        "WHERE action='member_resolve_denied' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert row[0] == 'member_account'
    extra = _tds.loads_json(row[1])
    assert set(extra.keys()) == {
        'identifier_type', 'channel', 'shop_id', 'reason_code', 'value_mask'}
    assert extra['reason_code'] == 'not_found'
    assert extra['value_mask'] == '139****9202'
    blob = json.dumps(extra, ensure_ascii=False)
    assert '13900139202' not in blob
    assert phone_hash not in blob


@pytest.mark.parametrize('identifier_type,identifier,channel,code', [
    ('', 'M-ANY', 'global', 'MEMBER_RESOLVE_IDENTIFIER_REQUIRED'),
    ('member_no', '', 'global', 'MEMBER_RESOLVE_IDENTIFIER_REQUIRED'),
    ('email', 'a@b.c', 'global', 'MEMBER_RESOLVE_IDENTIFIER_TYPE_INVALID'),
    ('phone', '12345', 'global', 'MEMBER_RESOLVE_IDENTIFIER_INVALID'),
    ('member_no', 'M-ANY', 'bad-channel', 'MEMBER_CHANNEL_INVALID'),
])
def test_resolve_validation_errors(env, identifier_type, identifier, channel,
                                   code):
    _conn, _ds, _svc, resolve, _attr = env
    with pytest.raises(OmniError) as exc:
        resolve.resolve(identifier_type, identifier, channel=channel)
    assert exc.value.code == code
    assert exc.value.http_status == 400


def test_resolve_status_semantics_merge_normalize_and_attribution(env):
    conn, _ds, svc, resolve, attr = env
    frozen_member = _register(svc, '13800138204', name='冻结')
    svc.change_status(frozen_member['id'], 'frozen', reason='风控', actor='tester')
    frozen = resolve.resolve('member_no', frozen_member['member_no'])
    assert frozen['usable'] is False
    assert frozen['member']['status'] == 'frozen'
    assert 'MEMBER_ACCOUNT_FROZEN' in frozen['warnings']

    closed_member = _register(svc, '13800138205', name='关闭')
    svc.change_status(closed_member['id'], 'closed', reason='注销', actor='tester')
    with pytest.raises(OmniError) as exc:
        resolve.resolve('member_no', closed_member['member_no'], actor='tester')
    assert exc.value.code == 'MEMBER_ACCOUNT_NOT_ACTIVE'
    assert exc.value.http_status == 409
    denied = conn.execute(
        "SELECT extra_data FROM audit_logs WHERE action='member_resolve_denied' "
        'ORDER BY id DESC LIMIT 1').fetchone()
    assert _tds.loads_json(denied[0])['reason_code'] == 'not_active'

    source = _register(svc, '13800138206', name='来源')
    target = _register(svc, '13800138207', name='保留')
    attr.append_event(
        member_id=target['id'], action='bind', shop_id=SHOP_ID, channel='pos',
        staff_ref='S9', occurred_at='2026-12-16 09:30:00', actor='admin')
    svc.merge_accounts(source['id'], target['id'], '重复注册', actor='tester')
    merged = resolve.resolve('member_no', source['member_no'], actor='tester')
    assert merged['normalized'] is True
    assert merged['normalized_from_member_id'] == source['id']
    assert merged['member_id'] == target['id']
    assert merged['member']['status'] == 'active'
    assert 'MEMBER_MERGED_NORMALIZED' in merged['warnings']
    assert merged['current_attribution'] == {
        'shop_id': SHOP_ID, 'staff_ref': 'S9', 'action': 'bind',
        'since': '2026-12-16 09:30:00',
    }
    norm = conn.execute(
        "SELECT object_id, extra_data FROM audit_logs "
        "WHERE action='member_resolve_normalized' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert norm[0] == target['id']
    norm_extra = _tds.loads_json(norm[1])
    assert norm_extra['normalized_from_member_id'] == source['id']
    assert norm_extra['member_id'] == target['id']


def test_resolve_identity_conflict_and_merge_chain_limit(env):
    conn, ds, svc, resolve, _attr = env
    member_a = _register(svc, '13800138208', name='甲')
    member_b = _register(svc, '13800138209', name='乙')
    svc.identity.bind_identity({
        'member_id': member_a['id'], 'identity_type': 'member_card',
        'identity_value': 'CARD-A', 'channel': 'pos',
        'external_member_no': 'DUP-001',
    }, actor='tester')
    svc.identity.bind_identity({
        'member_id': member_b['id'], 'identity_type': 'member_card',
        'identity_value': 'CARD-B', 'channel': 'pos',
        'external_member_no': 'DUP-001',
    }, actor='tester')
    with pytest.raises(OmniError) as exc:
        resolve.resolve('identity', 'DUP-001', channel='pos', actor='tester')
    assert exc.value.code == 'MEMBER_IDENTITY_CONFLICT'
    assert exc.value.http_status == 409
    assert exc.value.details['suggestion'] == 'merge_or_unbind'
    assert {item['member_id'] for item in exc.value.details['candidates']} == {
        member_a['id'], member_b['id']}
    conflict_deny = conn.execute(
        "SELECT extra_data FROM audit_logs WHERE action='member_resolve_denied' "
        'ORDER BY id DESC LIMIT 1').fetchone()
    assert _tds.loads_json(conflict_deny[0])['reason_code'] == 'conflict'

    chain = [_register(svc, '1380013821%d' % idx, name='链%d' % idx)
             for idx in range(7)]
    for idx in range(5):  # 5 跳链：m0 -> ... -> m5（active）
        ds.execute(
            'UPDATE member_accounts SET status = ?, merged_into_member_id = ? '
            'WHERE id = ?', ['merged', chain[idx + 1]['id'], chain[idx]['id']])
    resolved = resolve.resolve('member_no', chain[0]['member_no'], actor='tester')
    assert resolved['member_id'] == chain[5]['id']
    assert resolved['normalized'] is True

    ds.execute(
        'UPDATE member_accounts SET status = ?, merged_into_member_id = ? '
        'WHERE id = ?', ['merged', chain[6]['id'], chain[5]['id']])
    with pytest.raises(OmniError) as exc:
        resolve.resolve('member_no', chain[0]['member_no'], actor='tester')
    assert exc.value.code == 'MEMBER_MERGE_CHAIN_TOO_DEEP'
    assert exc.value.http_status == 409
    assert exc.value.details['max_hops'] == 5

    cycle_a = _register(svc, '13800138220', name='环甲')
    cycle_b = _register(svc, '13800138221', name='环乙')
    ds.execute(
        'UPDATE member_accounts SET status = ?, merged_into_member_id = ? '
        'WHERE id = ?', ['merged', cycle_b['id'], cycle_a['id']])
    ds.execute(
        'UPDATE member_accounts SET status = ?, merged_into_member_id = ? '
        'WHERE id = ?', ['merged', cycle_a['id'], cycle_b['id']])
    with pytest.raises(OmniError) as exc:
        resolve.resolve('member_no', cycle_a['member_no'], actor='tester')
    assert exc.value.code == 'MEMBER_MERGE_CHAIN_TOO_DEEP'
