# ALLOW_RAW_SQL: M1 归属服务测试需在内存库自建会员最小扩展表，并直查 SQL 验证审计与只追加触发器
# -*- coding: utf-8 -*-
"""M1 会员归属留痕服务测试（MP-T16d/e）。

覆盖: 追加 bind/rebind/release、biz_key 幂等、409/404/400 校验、当前归属、
历史分页、只追加触发器、bind_auto 跳过与失败审计、POS 注册自动 bind。
"""
from __future__ import annotations

import json
import sqlite3

import pytest

from meta.migrations import v593__omni_member_metadata as v593
from meta.migrations import v595__omni_member_attribution as v595
from meta.services.member_account_service import MemberAccountService
from meta.services.member_attribution_service import MemberAttributionService
from meta.services.omni_common import OmniError
from meta.tests.omni.omni_fixtures import build_omni_conn

pytestmark = pytest.mark.unit

SHOP_ID = 7
OTHER_SHOP_ID = 8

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
    attr = MemberAttributionService(ds)
    return conn, ds, svc, attr


def _register(svc, phone, name='归属会员', **extra):
    payload = {'phone': phone, 'name': name}
    payload.update(extra)
    return svc.register(payload, actor='tester')


def test_append_bind_rebind_release_flow_and_validation(env):
    conn, _ds, svc, attr = env
    mid = _register(svc, '13800138101')['id']

    bound = attr.append_event(
        member_id=mid, action='bind', shop_id=SHOP_ID, channel='pos',
        staff_ref='S001', source_doc_type='manual', biz_key='attr:bind:t:1',
        occurred_at='2026-12-16 10:00:00', actor='admin')
    assert bound['action'] == 'bind'
    assert bound['shop_id'] == SHOP_ID
    assert bound['staff_ref'] == 'S001'
    assert bound['idempotent'] is False
    assert attr.current_attribution(mid)['id'] == bound['id']
    assert conn.execute(
        "SELECT COUNT(*) FROM audit_logs WHERE action='omni.member.attribution_bind' "
        'AND object_id=?', (mid,)).fetchone()[0] == 1
    assert any(item['event'] == 'omni.member.attribution_bind'
               for item in attr.emitted_events)

    # 同 biz_key 幂等：返回既有事件，不重复写审计
    again = attr.append_event(
        member_id=mid, action='bind', shop_id=SHOP_ID, channel='pos',
        staff_ref='S001', biz_key='attr:bind:t:1', actor='admin')
    assert again['idempotent'] is True
    assert again['id'] == bound['id']
    assert conn.execute(
        "SELECT COUNT(*) FROM audit_logs WHERE action='omni.member.attribution_bind' "
        'AND object_id=?', (mid,)).fetchone()[0] == 1

    # 已有当前归属再 bind → 409（details 带当前归属）
    with pytest.raises(OmniError) as exc:
        attr.append_event(member_id=mid, action='bind', shop_id=OTHER_SHOP_ID,
                          channel='pos', biz_key='attr:bind:t:2')
    assert exc.value.code == 'MEMBER_ATTRIBUTION_ALREADY_BOUND'
    assert exc.value.http_status == 409
    assert exc.value.details['current_attribution']['id'] == bound['id']

    # 校验错误
    with pytest.raises(OmniError) as exc:
        attr.append_event(member_id=mid, action='migrate', shop_id=SHOP_ID)
    assert exc.value.code == 'MEMBER_ATTRIBUTION_ACTION_INVALID'
    assert exc.value.http_status == 400
    with pytest.raises(OmniError) as exc:
        attr.append_event(member_id=mid, action='rebind', reason='换店')
    assert exc.value.code == 'MEMBER_ATTRIBUTION_SHOP_REQUIRED'
    with pytest.raises(OmniError) as exc:
        attr.append_event(member_id=mid, action='rebind', shop_id=OTHER_SHOP_ID)
    assert exc.value.code == 'MEMBER_ATTRIBUTION_REASON_REQUIRED'
    with pytest.raises(OmniError) as exc:
        attr.append_event(member_id=mid, action='rebind', shop_id=OTHER_SHOP_ID,
                          channel='bad-channel', reason='换店')
    assert exc.value.code == 'MEMBER_CHANNEL_INVALID'
    with pytest.raises(OmniError) as exc:
        attr.append_event(member_id=999999, action='bind', shop_id=SHOP_ID)
    assert exc.value.code == 'MEMBER_ACCOUNT_NOT_FOUND'
    assert exc.value.http_status == 404

    revive = attr.append_event(
        member_id=mid, action='rebind', shop_id=OTHER_SHOP_ID, channel='pos',
        staff_ref='S002', reason='调到二店', biz_key='attr:rebind:t:1',
        occurred_at='2026-12-16 11:00:00', actor='admin')
    assert revive['action'] == 'rebind'
    assert attr.current_attribution(mid)['shop_id'] == OTHER_SHOP_ID
    assert conn.execute(
        "SELECT COUNT(*) FROM audit_logs WHERE action='omni.member.attribution_rebind' "
        'AND object_id=?', (mid,)).fetchone()[0] == 1

    with pytest.raises(OmniError) as exc:
        attr.append_event(member_id=mid, action='release')
    assert exc.value.code == 'MEMBER_ATTRIBUTION_REASON_REQUIRED'
    released = attr.append_event(
        member_id=mid, action='release', reason='员工离职',
        biz_key='attr:release:t:1', actor='admin')
    assert released['action'] == 'release'
    assert released['shop_id'] == OTHER_SHOP_ID
    assert attr.current_attribution(mid) is None
    with pytest.raises(OmniError) as exc:
        attr.append_event(member_id=mid, action='rebind', shop_id=SHOP_ID,
                          reason='重新入职')
    assert exc.value.code == 'MEMBER_ATTRIBUTION_NOT_FOUND'
    assert exc.value.http_status == 404


def test_history_pagination_and_append_only_trigger(env):
    conn, _ds, svc, attr = env
    mid = _register(svc, '13800138102')['id']
    attr.append_event(member_id=mid, action='bind', shop_id=SHOP_ID)
    attr.append_event(member_id=mid, action='rebind', shop_id=OTHER_SHOP_ID,
                      reason='调店')
    attr.append_event(member_id=mid, action='release', reason='离职')

    first_page = attr.history(mid, page=1, page_size=2)
    assert first_page['total'] == 3
    assert first_page['page'] == 1
    assert first_page['page_size'] == 2
    assert [item['action'] for item in first_page['items']] == [
        'release', 'rebind']
    second_page = attr.history(mid, page=2, page_size=2)
    assert [item['action'] for item in second_page['items']] == ['bind']
    with pytest.raises(OmniError) as exc:
        attr.history(999999)
    assert exc.value.code == 'MEMBER_ACCOUNT_NOT_FOUND'

    row_id = first_page['items'][0]['id']
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "UPDATE member_attributions SET reason='篡改' WHERE id=?", (row_id,))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute('DELETE FROM member_attributions WHERE id=?', (row_id,))


def test_bind_auto_skips_when_bound_and_audits_failure(env):
    conn, _ds, svc, attr = env
    member = _register(svc, '13800138103')
    mid = member['id']

    first = attr.bind_auto(
        member_id=mid, shop_id=SHOP_ID, channel='pos',
        source_doc_type='pos_transaction', source_doc_id='TX-100',
        member_no=member['member_no'], staff_ref='S100', actor='pos01')
    assert first['skipped'] is False
    assert first['biz_key'] == 'attr:bind:pos:TX-100'
    assert first['shop_id'] == SHOP_ID

    again = attr.bind_auto(
        member_id=mid, shop_id=OTHER_SHOP_ID, channel='pos',
        source_doc_type='pos_transaction', source_doc_id='TX-101',
        member_no=member['member_no'], staff_ref='S101', actor='pos01')
    assert again['skipped'] is True
    assert again['idempotent'] is False
    assert conn.execute(
        'SELECT COUNT(*) FROM member_attributions WHERE member_id=?',
        (mid,)).fetchone()[0] == 1

    failed = attr.bind_auto(
        member_id=999999, shop_id=SHOP_ID, channel='pos',
        source_doc_type='pos_transaction', source_doc_id='TX-102',
        member_no='M-MISSING', actor='pos01')
    assert failed['success'] is False
    assert failed['skipped'] is True
    assert failed['code'] == 'MEMBER_ACCOUNT_NOT_FOUND'
    audit_rows = conn.execute(
        "SELECT extra_data FROM audit_logs "
        "WHERE action='omni.member.attribution_auto_bind_failed' "
        'ORDER BY id DESC').fetchall()
    assert audit_rows
    extra = json.loads(audit_rows[0][0])
    assert extra['success'] is False
    assert extra['error_code'] == 'MEMBER_ACCOUNT_NOT_FOUND'
    assert any(item['event'] == 'omni.member.attribution_auto_bind_failed'
               for item in attr.emitted_events)


def test_register_pos_auto_binds_and_other_channels_do_not(env):
    conn, _ds, svc, attr = env
    pos = _register(svc, '13800138104', name='POS会员',
                    register_channel='pos', register_shop_id=SHOP_ID)
    rows_ = conn.execute(
        'SELECT action, shop_id, channel, source_doc_type, source_doc_id, '
        'staff_ref, biz_key FROM member_attributions WHERE member_id=?',
        (pos['id'],)).fetchall()
    assert len(rows_) == 1
    assert tuple(rows_[0]) == (
        'bind', SHOP_ID, 'pos', 'member_register', str(pos['id']), 'tester',
        'attr:bind:register:%s' % pos['id'])
    assert attr.current_attribution(pos['id'])['shop_id'] == SHOP_ID

    web = _register(svc, '13800138105', name='网页会员', register_channel='web')
    assert conn.execute(
        'SELECT COUNT(*) FROM member_attributions WHERE member_id=?',
        (web['id'],)).fetchone()[0] == 0
    pos_no_shop = _register(svc, '13800138106', name='无店POS',
                            register_channel='pos')
    assert conn.execute(
        'SELECT COUNT(*) FROM member_attributions WHERE member_id=?',
        (pos_no_shop['id'],)).fetchone()[0] == 0


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
