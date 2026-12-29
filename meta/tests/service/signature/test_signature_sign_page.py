# -*- coding: utf-8 -*-
"""电子签署 P1：外部签署页 token 签发 / 查看 / 签署 / 拒绝。

覆盖：
  N-ES-03 外部签署人用一次性 token，不建账号
  D-ES-07 token 只落哈希
  §4.7 签署页权限 = token 哈希比对 + 未过期 + 任务未终结
"""

import hashlib
import json
import re

import pytest

from meta.migrations import v437__e_signature as v437
from meta.services.signature import service
from meta.tests.shared.mocks import MemDataSource
from meta.tests.shared.schema_subset import create_tables
from meta.tests.test_db_support import new_compat_conn


@pytest.fixture
def ds():
    conn = new_compat_conn('signature.db')
    create_tables(conn, list(v437.TABLES))
    return MemDataSource(conn)


def _seed_provider(ds, code='esign_cn', capabilities=None):
    return ds.insert(service.TABLE_PROVIDER, {
        'created_at': '2026-12-03 00:00:00',
        'code': code,
        'name': 'e签宝',
        'adapter': 'esign_cn',
        'capabilities_json': json.dumps(
            capabilities or ['evidence', 'remind']),
        'compliance_json': '["cn_ca"]',
        'region': 'CN',
        'deployment': 'cloud',
        'is_active': 1,
        'tenant_id': 1,
    })


def _submitted(ds, capabilities=None):
    provider_id = _seed_provider(ds, capabilities=capabilities)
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


def test_sign_view_includes_ui_context(ds):
    """S1：签署页上下文由后端一次下发（品牌/形态/水印/预览地址）。"""
    link = _submitted(ds)['sign_links'][0]
    view = service.get_sign_task(ds, link['token'])

    assert view['mode'] == 'embedded'
    assert view['sign_url'] is None
    assert set(view['brand']) == {'name', 'logo_url'}
    assert '供应商甲' in view['watermark_text']
    assert re.search(r'\d{4}-\d{2}-\d{2}', view['watermark_text'])
    assert view['document_preview_url'].endswith(
        '/documents/%s' % view['document']['id'])


def test_sign_view_exposes_actions_from_backend(ds):
    """S3 契约：签署页动作（文案/确认/样式）由后端下发，前端不复制。"""
    link = _submitted(ds)['sign_links'][0]
    view = service.get_sign_task(ds, link['token'])

    assert [a['id'] for a in view['actions']] == ['sign', 'decline']
    sign = view['actions'][0]
    assert set(sign) == {'id', 'label', 'confirm', 'style'}
    assert sign['label'] == '签署'
    assert sign['confirm'] is True
    assert sign['style'] == 'primary'
    decline = view['actions'][1]
    assert decline['label'] == '拒签'
    assert decline['confirm'] is False
    assert decline['style'] == 'danger'


def _submitted_pair(ds):
    provider_id = _seed_provider(ds)
    created = service.create_draft(
        ds,
        {
            'scene': 'purchase_contract',
            'business_object_type': 'purchase_contract',
            'business_object_id': 1002,
            'subject': '测试双人签署',
            'auth_level_required': 'face',
            'provider_id': provider_id,
            'requested_by': 'tester',
        },
        [
            {'role': 'signer', 'party_type': 'supplier_contact',
             'display_name': '供应商甲', 'auth_level': 'face', 'order_no': 1},
            {'role': 'signer', 'party_type': 'internal_user',
             'display_name': '采购员乙', 'auth_level': 'face', 'order_no': 2},
        ],
        [{
            'source_attachment_id': 9002,
            'file_name': 'pair.pdf',
            'mime_type': 'application/pdf',
            'sha256_before': 'c' * 64,
        }],
        tenant_id=1)
    return service.submit_request(ds, created['request']['id'], tenant_id=1)


def test_sign_actions_disabled_after_peer_declines(ds):
    """S3/P0-2：同批其他参与方拒签后，剩余任务级联跳过、链接失效。"""
    submitted = _submitted_pair(ds)
    links = submitted['sign_links']
    assert len(links) == 2

    service.submit_sign_action(
        ds, links[0]['token'], 'decline',
        reason='合同金额与报价单不一致，需重新核对条款。')

    task = ds.find_by_id(service.TABLE_TASK, links[1]['task_id'])
    assert task['status'] == 'skipped'
    with pytest.raises(service.SignatureError) as exc:
        service.get_sign_task(ds, links[1]['token'])
    assert exc.value.status == 410
    assert exc.value.code == 'SIGNATURE_TOKEN_USED'


def test_sequential_second_signer_waits(ds):
    """P0-1：顺序模式下 seq 更大的任务必须等前序 signed 才能操作。"""
    submitted = _submitted_pair(ds)
    first, second = [link['token'] for link in submitted['sign_links']]

    waiting_view = service.get_sign_task(ds, second)
    assert waiting_view['waiting_for_previous'] is True
    assert waiting_view['actions'] == []
    with pytest.raises(service.SignatureError) as exc:
        service.submit_sign_action(ds, second, 'sign')
    assert exc.value.status == 409
    assert exc.value.code == 'SIGNATURE_TASK_NOT_READY'

    first_view = service.get_sign_task(ds, first)
    assert first_view['waiting_for_previous'] is False
    assert [a['id'] for a in first_view['actions']] == ['sign', 'decline']
    assert service.submit_sign_action(
        ds, first, 'sign')['request_status'] == 'in_progress'

    ready_view = service.get_sign_task(ds, second)
    assert ready_view['waiting_for_previous'] is False
    assert [a['id'] for a in ready_view['actions']] == ['sign', 'decline']
    assert service.submit_sign_action(
        ds, second, 'sign')['request_status'] == 'completed'


def test_parallel_same_seq_not_blocked(ds):
    """P0-1：并行组（同 seq）内互不影响。"""
    provider_id = _seed_provider(ds)
    created = service.create_draft(
        ds,
        {
            'scene': 'purchase_contract',
            'business_object_type': 'purchase_contract',
            'business_object_id': 1003,
            'subject': '测试并行签署',
            'auth_level_required': 'face',
            'provider_id': provider_id,
            'requested_by': 'tester',
        },
        [
            {'role': 'signer', 'party_type': 'supplier_contact',
             'display_name': '供应商甲', 'auth_level': 'face', 'order_no': 1},
            {'role': 'signer', 'party_type': 'internal_user',
             'display_name': '采购员乙', 'auth_level': 'face', 'order_no': 1},
        ],
        [{
            'source_attachment_id': 9003,
            'file_name': 'parallel.pdf',
            'mime_type': 'application/pdf',
            'sha256_before': 'e' * 64,
        }],
        tenant_id=1)
    submitted = service.submit_request(ds, created['request']['id'], tenant_id=1)

    for link in submitted['sign_links']:
        view = service.get_sign_task(ds, link['token'])
        assert view['waiting_for_previous'] is False
        assert [a['id'] for a in view['actions']] == ['sign', 'decline']


def test_cancel_cascades_skip(ds):
    """P0-2：撤回请求时剩余未终结任务级联跳过。"""
    submitted = _submitted_pair(ds)
    detail = service.cancel_request(
        ds, submitted['request']['id'], tenant_id=1, reason='发起人撤回')

    assert detail['request']['status'] == 'cancelled'
    assert all(task['status'] == 'skipped' for task in detail['tasks'])


def test_expire_due_requests(ds):
    """P0-3：到期请求逐任务落 task.expired，请求收敛为 expired，且幂等。"""
    submitted = _submitted_pair(ds)
    request_id = submitted['request']['id']
    ds.update(service.TABLE_REQUEST, request_id,
              {'expires_at': '2000-01-01 00:00:00'})

    result = service.expire_due_requests(ds, tenant_id=1)
    assert result['expired'] == [request_id]

    request = ds.find_by_id(service.TABLE_REQUEST, request_id)
    assert request['status'] == 'expired'
    for link in submitted['sign_links']:
        task = ds.find_by_id(service.TABLE_TASK, link['task_id'])
        assert task['status'] == 'expired'

    events = service.list_events(ds, request_id, tenant_id=1)
    assert sum(1 for e in events if e['event_type'] == 'task.expired') == 2

    again = service.expire_due_requests(ds, tenant_id=1)
    assert again['expired'] == []


def test_detail_lazily_expires(ds):
    """P0-3：详情读取时懒收敛到期请求。"""
    submitted = _submitted_pair(ds)
    request_id = submitted['request']['id']
    ds.update(service.TABLE_REQUEST, request_id,
              {'expires_at': '2000-01-01 00:00:00'})

    detail = service.get_request_detail(ds, request_id, tenant_id=1)
    assert detail['request']['status'] == 'expired'
    assert all(task['status'] == 'expired' for task in detail['tasks'])


def test_sign_actions_empty_after_terminal():
    """任务终结后不再下发动作（终态页只展示结果）。"""
    from meta.services.signature.ui import sign_actions

    assert sign_actions({}) == []
    assert sign_actions({'status': 'signed', 'action': 'sign'}) == []
    # 请求已拒签/撤回/过期时，即使任务未终结也不下发动作
    assert sign_actions({'status': 'pending', 'action': 'sign'}, 'declined') == []
    # 抄送（view）任务只读，不得出现拒签动作
    assert sign_actions({'status': 'pending', 'action': 'view'}) == []


def test_hosted_capability_without_resolver_falls_back(ds, monkeypatch):
    """能力声明 hosted_sign 但适配器无 sign_url 时回退内嵌，不阻断签署。

    当前 esign_cn 桩适配器未声明 hosted_sign，能力校验会拒绝该配置；
    这里放开校验以模拟「真实适配器已声明托管能力、但当前未配置解析器」。
    """
    monkeypatch.setattr(
        service.provider_registry, 'validate_capabilities',
        lambda adapter_name, enabled: set(enabled or ()))
    link = _submitted(
        ds, capabilities=['evidence', 'remind', 'hosted_sign'])['sign_links'][0]
    view = service.get_sign_task(ds, link['token'])
    assert view['mode'] == 'embedded'
    assert view['sign_url'] is None


# ---------------------------------------------------------------- 提交哈希冻结

ATTACHMENT_DDL = (
    'CREATE TABLE IF NOT EXISTS attachments ('
    'id INTEGER PRIMARY KEY, tenant_id INTEGER, '
    'original_file_name TEXT, sha256 TEXT)'
)


def _drafted(ds, *, source_attachment_id=9001, sha256_before='b' * 64):
    existing = ds.find(service.TABLE_PROVIDER,
                       {'tenant_id': 1, 'code': 'esign_cn'}, limit=1)
    provider_id = existing[0]['id'] if existing else _seed_provider(ds)
    return service.create_draft(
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
            'auth_level': 'face',
            'order_no': 1,
        }],
        [{
            'source_attachment_id': source_attachment_id,
            'file_name': 'contract.pdf',
            'mime_type': 'application/pdf',
            'sha256_before': sha256_before,
        }],
        tenant_id=1)


def _attach(ds, attachment_id=9001, *, tenant_id=1, sha256='a' * 64):
    ds.execute(ATTACHMENT_DDL)
    ds.insert(service.TABLE_ATTACHMENT, {
        'id': attachment_id,
        'tenant_id': tenant_id,
        'original_file_name': 'contract.pdf',
        'sha256': sha256,
    })
    ds.commit()


def _document(ds, request_id):
    return ds.find(service.TABLE_DOCUMENT, {'request_id': request_id})[0]


def test_submit_freezes_attachment_hash(ds):
    """D-ES-03：声明哈希与附件一致时提交通过，指纹以附件为准。"""
    created = _drafted(ds, sha256_before='a' * 64)
    _attach(ds, sha256='a' * 64)
    service.submit_request(ds, created['request']['id'], tenant_id=1)
    assert _document(ds, created['request']['id'])['sha256_before'] == 'a' * 64


def test_submit_backfills_hash_from_attachment(ds):
    """D-ES-03：调用方未声明哈希时，以 attachments.sha256 回写冻结值。"""
    created = _drafted(ds, sha256_before=None)
    _attach(ds, sha256='a' * 64)
    service.submit_request(ds, created['request']['id'], tenant_id=1)
    assert _document(ds, created['request']['id'])['sha256_before'] == 'a' * 64


def test_submit_rejects_hash_mismatch(ds):
    created = _drafted(ds, sha256_before='b' * 64)
    _attach(ds, sha256='a' * 64)
    with pytest.raises(service.SignatureError) as exc:
        service.submit_request(ds, created['request']['id'], tenant_id=1)
    assert exc.value.status == 409
    assert ds.find_by_id(service.TABLE_REQUEST,
                         created['request']['id'])['status'] == 'draft'


def test_submit_rejects_missing_or_cross_tenant_attachment(ds):
    created = _drafted(ds)
    _attach(ds, attachment_id=9002)
    with pytest.raises(service.SignatureError) as exc:
        service.submit_request(ds, created['request']['id'], tenant_id=1)
    assert exc.value.status == 409

    created = _drafted(ds)
    _attach(ds, attachment_id=9001, tenant_id=2)
    with pytest.raises(service.SignatureError) as exc:
        service.submit_request(ds, created['request']['id'], tenant_id=1)
    assert exc.value.status == 409


# ---------------------------------------------------------------- 失败收敛与钩子

def test_fail_request_cascades_skip(ds):
    """request.failed 是唯一落点：请求 failed、剩余任务级联跳过、重放不回退。"""
    submitted = _submitted_pair(ds)
    request_id = submitted['request']['id']

    detail = service.fail_request(ds, request_id, tenant_id=1, reason='provider down')
    assert detail['request']['status'] == 'failed'
    assert all(task['status'] == 'skipped' for task in detail['tasks'])

    events = service.list_events(ds, request_id, tenant_id=1)
    assert any(e['event_type'] == 'request.failed' for e in events)

    with pytest.raises(service.SignatureError) as exc:
        service.fail_request(ds, request_id, tenant_id=1)
    assert exc.value.status == 409
    assert exc.value.code == 'SIGNATURE_CONFLICT'

    assert service.rebuild_status(
        ds, request_id, tenant_id=1)['status'] == 'failed'


def _capture_hooks(monkeypatch):
    calls = []
    monkeypatch.setattr(
        service, '_notify_target',
        lambda ds_, request, hook, tenant_id: calls.append(hook))
    return calls


def test_decline_notifies_target_hook(ds, monkeypatch):
    calls = _capture_hooks(monkeypatch)
    link = _submitted(ds)['sign_links'][0]
    service.submit_sign_action(ds, link['token'], 'decline', reason='条款不符')
    assert calls == ['on_declined']


def test_fail_notifies_target_hook(ds, monkeypatch):
    calls = _capture_hooks(monkeypatch)
    submitted = _submitted_pair(ds)
    service.fail_request(ds, submitted['request']['id'], tenant_id=1,
                         reason='provider down')
    assert calls == ['on_failed']


def test_expire_notifies_target_hook(ds, monkeypatch):
    calls = _capture_hooks(monkeypatch)
    submitted = _submitted_pair(ds)
    ds.update(service.TABLE_REQUEST, submitted['request']['id'],
              {'expires_at': '2000-01-01 00:00:00'})
    service.expire_due_requests(ds, tenant_id=1)
    assert calls == ['on_expired']

# --- P2 PG 兼容（批 70）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.tests import test_db_support as _p2_tds
    seed = request.getfixturevalue('platform_migrated_seed')
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
