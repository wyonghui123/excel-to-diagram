# -*- coding: utf-8 -*-
import pytest
"""B2-T4 候选人服务（§2.3 / §3.1 / §0 D13）。

覆盖：建档取号、PII 哈希、精确键查重只标重不合、保留期默认值、幂等匿名化。
"""

from datetime import datetime

from meta.services.recruiting_service import (
    detect_duplicate_candidate,
    purge_candidate,
    register_candidate,
)


def test_register_candidate_with_number_and_hashes(db, make_candidate):
    result = make_candidate(phone='13800001111', email='zhangsan@example.com')
    assert result['candidate_no'].startswith('CD-')
    assert result['duplicate_of_candidate_id'] is None

    row = db.ds.query('SELECT * FROM candidates WHERE id = ?', [result['id']])[0]
    assert row['phone'] == '13800001111'
    assert row['candidate_key_hash']
    assert row['email_key_hash']
    assert row['consent_scope'] == 'CURRENT_ONLY'
    assert row['recontact_allowed'] == 0
    assert row['retention_until'] > datetime.now().strftime('%Y-%m-%d')


def test_register_requires_phone_and_source(db):
    try:
        register_candidate(db.ds, {'name': '无电话', 'source_channel': 'REFERRAL'})
        assert False, '缺少手机号应报错'
    except ValueError as error:
        assert 'PHONE_REQUIRED' in str(error)

    try:
        register_candidate(db.ds, {'name': '无来源', 'phone': '13800002222'})
        assert False, '缺少来源渠道应报错'
    except ValueError as error:
        assert 'SOURCE_CHANNEL_REQUIRED' in str(error)


def test_duplicate_candidate_is_flagged_not_merged(db, make_candidate):
    # A-29：同手机号被 ux_candidate_phone 唯一索引拦住，查重场景是「号码不同但邮箱命中」
    first = make_candidate(phone='13800003333', email='dup@example.com')
    second = make_candidate(phone='13800003334', email='dup@example.com',
                            name='张三（重复投递）')

    assert second['duplicate_of_candidate_id'] == first['id']
    assert second['matched_by'] == 'email'

    hit = detect_duplicate_candidate(db.ds, phone='13800003333')
    assert hit['duplicate_of_candidate_id'] == first['id']
    # 只标记不合并：两条候选人记录都保留
    total = db.ds.query('SELECT COUNT(*) AS n FROM candidates')[0]['n']
    assert total >= 2


def test_purge_candidate_is_idempotent(db, make_candidate):
    candidate = make_candidate(phone='13800004444', email='purge@example.com')
    first = purge_candidate(db.ds, candidate['id'], reason='保留期到期')

    assert first['anonymized'] is True
    row = db.ds.query('SELECT * FROM candidates WHERE id = ?', [candidate['id']])[0]
    assert row['name'] == '匿名候选人'
    assert row['phone'].startswith('ANON-CD-')
    assert row['email'] is None
    assert row['anonymized_at']
    assert row['opt_out_at']

    second = purge_candidate(db.ds, candidate['id'])
    assert second['already_purged'] is True
    assert second['anonymized_at'] == first['anonymized_at']


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
