# -*- coding: utf-8 -*-
"""电子签署 P1：外部签署页 token 签发 / 查看 / 签署 / 拒绝。

覆盖：
  N-ES-03 外部签署人用一次性 token，不建账号
  D-ES-07 token 只落哈希
  §4.7 签署页权限 = token 哈希比对 + 未过期 + 任务未终结
"""

import hashlib
import sqlite3

import pytest

from meta.core.datasource import get_data_source
from meta.migrations import v437__e_signature as v437
from meta.services.signature import service


@pytest.fixture
def ds(tmp_path):
    path = tmp_path / 'signature.db'
    sqlite3.connect(str(path)).close()
    assert v437.migrate(path) is True
    return get_data_source('sqlite', database=str(path))


def _seed_provider(ds, code='esign_cn'):
    return ds.insert(service.TABLE_PROVIDER, {
        'created_at': '2026-12-03 00:00:00',
        'code': code,
        'name': 'e签宝',
        'adapter': 'esign_cn',
        'capabilities_json': '["evidence","remind"]',
        'compliance_json': '["cn_ca"]',
        'region': 'CN',
        'deployment': 'cloud',
        'is_active': 1,
        'tenant_id': 1,
    })


def _submitted(ds):
    provider_id = _seed_provider(ds)
    created = service.create_draft(
        ds,
        {
            'scene': 'purchase_contract',
            'business_object_type': 'purchase_contract',
            'business_object_id': 1001,
            'subject': '测试采购合同签署',
            'auth_level_required': 'face',
            'provider_id': provider_id,
            'requested_by': 'tester',
        },
        [{
            'role': 'signer',
            'party_type': 'supplier_contact',
            'display_name': '供应商甲',
            'email': 'a@example.com',
            'mobile': '13800000000',
            'auth_level': 'face',
            'order_no': 1,
        }],
        [{
            'source_attachment_id': 9001,
            'file_name': 'contract.pdf',
            'mime_type': 'application/pdf',
            'sha256_before': 'b' * 64,
        }],
        tenant_id=1)
    return service.submit_request(ds, created['request']['id'], tenant_id=1)


def test_submit_issues_token_hash_only(ds):
    submitted = _submitted(ds)
    links = submitted['sign_links']
    assert len(links) == 1
    link = links[0]
    assert link['action'] == 'sign'

    task = ds.find_by_id(service.TABLE_TASK, link['task_id'])
    assert task['access_token_hash'] == hashlib.sha256(
        link['token'].encode('utf-8')).hexdigest()
    assert link['token'] not in (task.get('access_token_hash') or '')


def test_sign_view_exposes_no_contact(ds):
    link = _submitted(ds)['sign_links'][0]
    view = service.get_sign_task(ds, link['token'])
    assert view['request']['request_no']
    assert view['task']['action'] == 'sign'
    assert view['document']['file_name'] == 'contract.pdf'
    assert view['participant']['display_name'] == '供应商甲'
    assert 'email' not in view['participant']
    assert 'mobile' not in view['participant']


def test_sign_action_completes_request(ds):
    submitted = _submitted(ds)
    link = submitted['sign_links'][0]
    result = service.submit_sign_action(
        ds, link['token'], 'sign', ip='203.0.113.9', user_agent='pytest-agent')
    assert result['task_status'] == 'signed'
    assert result['request_status'] == 'completed'

    task = ds.find_by_id(service.TABLE_TASK, link['task_id'])
    assert task['sign_ip'] == '203.0.113.9'
    assert task['sign_user_agent'] == 'pytest-agent'


def test_decline_action(ds):
    link = _submitted(ds)['sign_links'][0]
    result = service.submit_sign_action(
        ds, link['token'], 'decline', reason='条款不符', ip='203.0.113.9')
    assert result['task_status'] == 'declined'
    assert result['request_status'] == 'declined'

    task = ds.find_by_id(service.TABLE_TASK, link['task_id'])
    assert task['decline_reason'] == '条款不符'


def test_action_mismatch_rejected(ds):
    link = _submitted(ds)['sign_links'][0]
    with pytest.raises(service.SignatureError) as exc:
        service.submit_sign_action(ds, link['token'], 'approve')
    assert exc.value.code == 'SIGNATURE_INVALID_ACTION'


def test_invalid_token(ds):
    _submitted(ds)
    with pytest.raises(service.SignatureError) as exc:
        service.get_sign_task(ds, 'not-a-real-token')
    assert exc.value.status == 404
    assert exc.value.code == 'SIGNATURE_TOKEN_INVALID'


def test_expired_token(ds):
    link = _submitted(ds)['sign_links'][0]
    ds.update(service.TABLE_TASK, link['task_id'],
              {'token_expires_at': '2000-01-01 00:00:00'})
    with pytest.raises(service.SignatureError) as exc:
        service.get_sign_task(ds, link['token'])
    assert exc.value.status == 410
    assert exc.value.code == 'SIGNATURE_TOKEN_EXPIRED'


def test_token_reused_after_signed(ds):
    link = _submitted(ds)['sign_links'][0]
    service.submit_sign_action(ds, link['token'], 'sign')
    with pytest.raises(service.SignatureError) as exc:
        service.submit_sign_action(ds, link['token'], 'sign')
    assert exc.value.status == 410
    assert exc.value.code == 'SIGNATURE_TOKEN_USED'