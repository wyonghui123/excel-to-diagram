# -*- coding: utf-8 -*-
"""战略合同发起签署服务契约测试（Spec v1.6 §8.2 / S-02）。

ALLOW_RAW_SQL: FakeDS 只做 SQL 字符串路由，不连接任何项目数据库。
"""

import pytest

from meta.core.contract_errors import ContractError, ContractErrorCode
from meta.services import strategic_contract_signature as mod
from meta.services.signature.service import SignatureError
from meta.services.strategic_contract_signature import ContractSignatureService

PARTICIPANTS = [
    {'role': 'signer', 'party_type': 'internal_user',
     'display_name': '张三', 'party_ref': 'u1', 'auth_level': 'face'},
    {'role': 'signer', 'party_type': 'external_email',
     'display_name': '李四', 'party_ref': 'lisi@example.com',
     'auth_level': 'ca_cert'},
]


def make_contract(**overrides):
    contract = {
        'id': 1,
        'tenant_id': 7,
        'status': 'pending',
        'is_signature_required': 1,
        'current_version_id': 11,
        'title': '战略合作框架协议',
        'contract_no': 'SC-2026-001',
    }
    contract.update(overrides)
    return contract


def make_version(**overrides):
    version = {
        'id': 11,
        'contract_id': 1,
        'status': 'pending',
        'main_attachment_id': 101,
        'version_no': 2,
    }
    version.update(overrides)
    return version


def make_attachment(**overrides):
    attachment = {
        'id': 101,
        'original_file_name': 'nda.pdf',
        'mime_type': 'application/pdf',
        'sha256': 'abc123',
    }
    attachment.update(overrides)
    return attachment


class FakeDS:
    """按 SQL 片段路由到测试行；不执行任何真实 SQL。"""

    def __init__(self, contract=None, versions=None, attachments=None):
        self.contract = contract if contract is not None else make_contract()
        self.versions = (versions if versions is not None
                         else {self.contract.get('current_version_id'):
                               make_version()})
        self.attachments = (attachments if attachments is not None
                            else {101: make_attachment()})
        self.queries = []

    def query(self, sql, params=None):
        self.queries.append((sql, params))
        params = params or []
        text = ' '.join(sql.split())
        if text.startswith('SELECT * FROM contracts WHERE id'):
            if self.contract and self.contract.get('id') == params[0]:
                return [self.contract]
            return []
        if text.startswith('SELECT * FROM contract_versions WHERE id'):
            version = self.versions.get(params[0])
            return [version] if version else []
        if text.startswith('SELECT * FROM contract_versions WHERE contract_id'):
            contract_id, status = params[0], params[1]
            rows = [v for v in self.versions.values()
                    if v.get('contract_id') == contract_id
                    and v.get('status') == status]
            rows.sort(key=lambda v: v.get('version_no', 0), reverse=True)
            return rows[:1]
        if text.startswith('SELECT * FROM attachments WHERE id'):
            attachment = self.attachments.get(params[0])
            return [attachment] if attachment else []
        return []


class FakeSignature:
    """记录 create_draft 入参并返回固定详情。"""

    def __init__(self):
        self.calls = []

    def __call__(self, ds, payload, participants, documents, *, tenant_id):
        self.calls.append({
            'ds': ds,
            'payload': payload,
            'participants': participants,
            'documents': documents,
            'tenant_id': tenant_id,
        })
        return {
            'request': {'id': 31, 'request_no': 'ES20261203A1',
                        'status': 'draft'},
            'created': True,
        }


# ------------------------------------------------------------------ 创建

def test_request_creates_draft_from_current_version():
    ds = FakeDS()
    signature = FakeSignature()
    result = ContractSignatureService(ds, create_draft=signature).request(
        1, PARTICIPANTS, requested_by='u1')

    assert result == {
        'contract_id': 1,
        'version_id': 11,
        'signature_request_id': 31,
        'request_no': 'ES20261203A1',
        'status': 'draft',
        'created': True,
        'skipped': False,
    }
    call = signature.calls[0]
    assert call['tenant_id'] == 7
    assert call['payload']['scene'] == 'strategic_contract'
    assert call['payload']['business_object_type'] == 'contract'
    assert call['payload']['business_object_id'] == 1
    assert call['payload']['subject'] == '战略合作框架协议'
    assert call['payload']['origin'] == 'platform'
    assert call['documents'] == [{
        'source_attachment_id': 101,
        'file_name': 'nda.pdf',
        'mime_type': 'application/pdf',
        'sha256_before': 'abc123',
    }]


def test_request_skips_when_signature_not_required():
    ds = FakeDS(contract=make_contract(is_signature_required=0))
    signature = FakeSignature()

    result = ContractSignatureService(ds, create_draft=signature).request(
        1, PARTICIPANTS)

    assert result['skipped'] is True
    assert result['reason'] == 'signature_not_required'
    assert signature.calls == []
    assert ds.queries[0][0].startswith('SELECT * FROM contracts')


def test_request_rejects_non_pending_contract():
    ds = FakeDS(contract=make_contract(status='published'))
    with pytest.raises(ContractError) as exc:
        ContractSignatureService(ds, create_draft=FakeSignature()).request(
            1, PARTICIPANTS)
    assert exc.value.code == ContractErrorCode.SIGNATURE_STATE_INVALID


def test_request_requires_participants():
    signature = FakeSignature()
    with pytest.raises(ContractError) as exc:
        ContractSignatureService(FakeDS(), create_draft=signature).request(1, [])
    assert exc.value.code == ContractErrorCode.INVALID_ARGUMENT
    assert signature.calls == []


def test_request_requires_pending_version():
    ds = FakeDS(contract=make_contract(current_version_id=10),
                versions={10: make_version(id=10, status='published')})
    with pytest.raises(ContractError) as exc:
        ContractSignatureService(ds, create_draft=FakeSignature()).request(
            1, PARTICIPANTS)
    assert exc.value.code == ContractErrorCode.VERSION_NOT_FOUND


def test_request_prefers_pending_version_during_amendment():
    ds = FakeDS(contract=make_contract(current_version_id=10),
                versions={
                    10: make_version(id=10, status='published',
                                     main_attachment_id=100),
                    11: make_version(id=11, status='pending'),
                })
    signature = FakeSignature()
    result = ContractSignatureService(ds, create_draft=signature).request(
        1, PARTICIPANTS)
    assert result['version_id'] == 11
    assert signature.calls[0]['documents'][0]['source_attachment_id'] == 101


def test_request_rejects_version_without_attachment():
    ds = FakeDS(versions={11: make_version(main_attachment_id=None)})
    with pytest.raises(ContractError) as exc:
        ContractSignatureService(ds, create_draft=FakeSignature()).request(
            1, PARTICIPANTS)
    assert exc.value.code == ContractErrorCode.INVALID_ARGUMENT


def test_request_rejects_missing_attachment_row():
    ds = FakeDS(attachments={})
    with pytest.raises(ContractError) as exc:
        ContractSignatureService(ds, create_draft=FakeSignature()).request(
            1, PARTICIPANTS)
    assert exc.value.code == ContractErrorCode.INVALID_ARGUMENT


def test_request_accepts_explicit_documents():
    docs = [{'source_attachment_id': 205, 'file_name': 'signed-draft.pdf'}]
    ds = FakeDS(attachments={})
    signature = FakeSignature()

    ContractSignatureService(ds, create_draft=signature).request(
        1, PARTICIPANTS, docs)

    assert signature.calls[0]['documents'] == docs
    assert not any('attachments' in sql for sql, _ in ds.queries)


# ------------------------------------------------------------------ handler

def test_handler_returns_ok_receipt(monkeypatch):
    monkeypatch.setattr(
        mod.ContractSignatureService, 'request',
        lambda self, contract_id, **kwargs: {
            'contract_id': contract_id, 'version_id': 11,
            'signature_request_id': 31, 'status': 'draft',
            'created': True, 'skipped': False,
        })
    receipt = mod.request_signature_handler(
        {'id': 1, 'participants': PARTICIPANTS})
    assert receipt['success'] is True
    assert receipt['code'] == 'OK'
    assert receipt['data']['signature_request_id'] == 31


def test_handler_skipped_message(monkeypatch):
    monkeypatch.setattr(
        mod.ContractSignatureService, 'request',
        lambda self, contract_id, **kwargs: {
            'contract_id': contract_id, 'skipped': True,
            'reason': 'signature_not_required'})
    receipt = mod.request_signature_handler({'contract_id': 1})
    assert receipt['success'] is True
    assert receipt['message'] == '无需签署，已跳过'


def test_handler_requires_contract_id():
    receipt = mod.request_signature_handler({})
    assert receipt['success'] is False
    assert receipt['code'] == ContractErrorCode.ACTION_ERROR


def test_handler_converts_contract_error(monkeypatch):
    def boom(self, contract_id, **kwargs):
        raise ContractError(ContractErrorCode.CONTRACT_NOT_FOUND, '合同不存在')

    monkeypatch.setattr(mod.ContractSignatureService, 'request', boom)
    receipt = mod.request_signature_handler({'id': 1})
    assert receipt['success'] is False
    assert receipt['code'] == ContractErrorCode.CONTRACT_NOT_FOUND


def test_handler_converts_signature_error(monkeypatch):
    def boom(self, contract_id, **kwargs):
        raise SignatureError('SIGNATURE_NO_PARTICIPANT', '至少需要一个参与方')

    monkeypatch.setattr(mod.ContractSignatureService, 'request', boom)
    receipt = mod.request_signature_handler({'id': 1})
    assert receipt['success'] is False
    assert receipt['code'] == 'SIGNATURE_NO_PARTICIPANT'