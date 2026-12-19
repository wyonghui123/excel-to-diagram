# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 保留期用例需要把 retention_until 回拨到过去以触发批量清理。
import pytest
"""B2-T6 PIPL 保留期与匿名化（§2.6.2 / §9.2，A-29）。

覆盖：purge 后明文 PII 清空、两个哈希与 consent_scope/opt_out_at 保留、
重复执行不改写（anonymized_at 幂等锚）、批量 purge 只处理到期数据、
保留期参数缺省回退 12 个月。
"""

from datetime import datetime, timedelta

from meta.services.recruiting_service import (
    purge_candidate,
    purge_expired_candidates,
    register_candidate,
)


def _row(db, candidate_id):
    return db.ds.query('SELECT * FROM candidates WHERE id = ?', [candidate_id])[0]


def test_retention_until_defaults_from_parameter(db):
    created = register_candidate(db.ds, {
        'name': '默认保留期', 'phone': '13900001001',
        'email': 'retention@example.com', 'source_channel': 'JOB_BOARD',
    })
    row = _row(db, created['id'])
    expected = (datetime.now() + timedelta(days=30 * 12)).strftime('%Y-%m-%d')
    assert str(row['retention_until'])[:10] == expected


def test_purge_clears_pii_but_keeps_hashes(db):
    created = register_candidate(db.ds, {
        'name': '李明', 'phone': '13900001002', 'email': 'liming@example.com',
        'source_channel': 'REFERRAL', 'id_card': '110101199001011234',
        'birth_date': '1990-01-01', 'current_company': '旧公司',
        'consent_scope': 'FUTURE_OK', 'recontact_allowed': 1,
    })
    before = _row(db, created['id'])

    result = purge_candidate(db.ds, created['id'], reason='retention_expired')
    assert result['anonymized'] is True
    assert result['already_purged'] is False

    after = _row(db, created['id'])
    assert after['name'] == '匿名候选人'
    assert after['phone'] == 'ANON-{0}'.format(before['candidate_no'])
    assert not after['email']
    assert not after['birth_date']
    assert not after['current_company']
    assert after['anonymized_at']
    assert after['opt_out_at']
    assert after['recontact_allowed'] == 0
    assert after['consent_scope'] == 'CURRENT_ONLY'
    # 去重键（手机号/邮箱/证件号哈希）与编号保留（A-29 / §2 字段表）
    assert after['candidate_key_hash'] == before['candidate_key_hash']
    assert after['email_key_hash'] == before['email_key_hash']
    assert after['id_card_hash'] == before['id_card_hash']
    assert after['candidate_no'] == before['candidate_no']


def test_purge_is_idempotent(db):
    created = register_candidate(db.ds, {
        'name': '王芳', 'phone': '13900001003', 'source_channel': 'CAMPUS',
    })
    first = purge_candidate(db.ds, created['id'])
    before = _row(db, created['id'])

    second = purge_candidate(db.ds, created['id'])
    assert second['already_purged'] is True
    assert second['anonymized_at'] == first['anonymized_at']

    after = _row(db, created['id'])
    assert after['anonymized_at'] == before['anonymized_at']
    assert after['updated_at'] == before['updated_at']


def test_batch_purge_only_targets_expired(db):
    expired = register_candidate(db.ds, {
        'name': '到期', 'phone': '13900001004', 'source_channel': 'WALK_IN',
    })
    alive = register_candidate(db.ds, {
        'name': '未到期', 'phone': '13900001005', 'source_channel': 'WALK_IN',
    })
    db.conn.execute("UPDATE candidates SET retention_until = '2026-01-01 00:00:00' "
                    'WHERE id = ?', [expired['id']])
    db.conn.commit()

    result = purge_expired_candidates(db.ds, '2026-12-14')

    assert result['purged_count'] == 1
    assert result['purged'] == [expired['id']]
    assert _row(db, expired['id'])['anonymized_at']
    assert not _row(db, alive['id'])['anonymized_at']

    again = purge_expired_candidates(db.ds, '2026-12-14')
    assert again['purged_count'] == 0


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
