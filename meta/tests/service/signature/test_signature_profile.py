# -*- coding: utf-8 -*-
"""电子签署 P1：场景 profile 校验 + target 适配器骨架。

覆盖 spec §5.1 fail-fast 项：
  scene 唯一 / business_object 已登记 / jurisdiction / deployment /
  auth_level / 至少一个 signer / order_no 连续 / 参与方等级 ≥ 场景值
以及 targets 注册表与 purchase_contract.can_start 守卫。
"""

import yaml
import pytest

from meta.services.signature import profile
from meta.services.signature import targets


def _base_profile(**overrides):
    data = {
        'version': 1,
        'scene': 'purchase_contract',
        'business_object': 'purchase_contract',
        'jurisdiction': 'CN',
        'deployment': 'any',
        'require_approved': True,
        'auth_level': 'face',
        'expiry_days': 15,
        'evidence': 'required',
        'participants': [
            {'role': 'signer', 'party_type': 'internal_user',
             'order_no': 1, 'auth_level': 'face'},
            {'role': 'signer', 'party_type': 'supplier_contact',
             'order_no': 2, 'auth_level': 'ca_cert'},
        ],
        'documents': [{'source': 'bo_attachment', 'attachment_role': 'contract'}],
    }
    data.update(overrides)
    return data


@pytest.fixture
def profile_dir(tmp_path, monkeypatch):
    path = tmp_path / 'signature_profiles'
    path.mkdir()
    monkeypatch.setattr(profile, 'PROFILE_DIR', str(path))
    profile.clear_cache()
    yield path
    profile.clear_cache()


def _write(dir_path, name, data):
    target = dir_path / name
    target.write_text(
        yaml.safe_dump(data, allow_unicode=True, sort_keys=False),
        encoding='utf-8')
    return str(target)


# ---------------------------------------------------------------- 正式档案

def test_purchase_contract_profile_loaded():
    prof = profile.get_profile('purchase_contract')
    assert prof.scene == 'purchase_contract'
    assert prof.business_object == 'purchase_contract'
    assert prof.auth_level == 'face'
    assert prof.jurisdiction == 'CN'
    assert [p.order_no for p in prof.signers()] == [1, 2]
    assert prof.documents[0].attachment_role == 'contract'


def test_unknown_scene_rejected():
    profile.clear_cache()
    with pytest.raises(profile.ProfileError):
        profile.get_profile('no_such_scene')


# ---------------------------------------------------------------- 非法档案

def test_illegal_jurisdiction(profile_dir):
    _write(profile_dir, 'bad.yaml', _base_profile(jurisdiction='MARS'))
    with pytest.raises(profile.ProfileError, match='jurisdiction'):
        profile.get_profile('purchase_contract')


def test_illegal_deployment(profile_dir):
    _write(profile_dir, 'bad.yaml', _base_profile(deployment='hybrid'))
    with pytest.raises(profile.ProfileError, match='deployment'):
        profile.get_profile('purchase_contract')


def test_at_least_one_signer(profile_dir):
    data = _base_profile(participants=[
        {'role': 'cc', 'party_type': 'external_email',
         'order_no': 1, 'auth_level': 'face'},
    ])
    _write(profile_dir, 'bad.yaml', data)
    with pytest.raises(profile.ProfileError, match='signer'):
        profile.get_profile('purchase_contract')


def test_order_no_must_be_consecutive(profile_dir):
    data = _base_profile(participants=[
        {'role': 'signer', 'party_type': 'internal_user',
         'order_no': 1, 'auth_level': 'face'},
        {'role': 'signer', 'party_type': 'supplier_contact',
         'order_no': 3, 'auth_level': 'face'},
    ])
    _write(profile_dir, 'bad.yaml', data)
    with pytest.raises(profile.ProfileError, match='order_no'):
        profile.get_profile('purchase_contract')


def test_participant_auth_cannot_be_below_scene(profile_dir):
    data = _base_profile(participants=[
        {'role': 'signer', 'party_type': 'internal_user',
         'order_no': 1, 'auth_level': 'sms'},
    ])
    _write(profile_dir, 'bad.yaml', data)
    with pytest.raises(profile.ProfileError, match='认证等级'):
        profile.get_profile('purchase_contract')


def test_document_source_whitelist(profile_dir):
    data = _base_profile(documents=[
        {'source': 'sharepoint', 'attachment_role': 'contract'},
    ])
    _write(profile_dir, 'bad.yaml', data)
    with pytest.raises(profile.ProfileError, match='source'):
        profile.get_profile('purchase_contract')


def test_duplicate_scene_rejected(profile_dir):
    _write(profile_dir, 'a.yaml', _base_profile())
    _write(profile_dir, 'b.yaml', _base_profile())
    with pytest.raises(profile.ProfileError, match='重复'):
        profile.get_profile('purchase_contract')


# ---------------------------------------------------------------- targets

class _FakeDS:
    def __init__(self, exists=True, row=None):
        self._exists = exists
        self._row = row

    def table_exists(self, table_name):
        return self._exists

    def find_by_id(self, table_name, id_value):
        return self._row


def _contract_row(status='active', approval_status='approved', tenant_id=1):
    return {'id': 1001, 'status': status,
            'approval_status': approval_status, 'tenant_id': tenant_id}


def test_targets_registered_and_profiles_valid():
    profile.clear_cache()
    assert 'purchase_contract' in targets.available()
    assert targets.get_target('purchase_contract').NAME == 'purchase_contract'
    targets.validate_profiles()


def test_profile_without_target_rejected(profile_dir):
    data = _base_profile(scene='purchase_order_sign', business_object='purchase_order')
    _write(profile_dir, 'no_target.yaml', data)
    with pytest.raises(ValueError, match='回写适配器'):
        targets.validate_profiles()


def test_can_start_requires_existing_bo():
    target = targets.get_target('purchase_contract')
    assert target.can_start(_FakeDS(row=None), 1001, tenant_id=1) is False


def test_can_start_rejects_other_tenant():
    target = targets.get_target('purchase_contract')
    row = _contract_row(tenant_id=2)
    assert target.can_start(_FakeDS(row=row), 1001, tenant_id=1) is False


def test_can_start_rejects_closed_or_unapproved():
    target = targets.get_target('purchase_contract')
    assert target.can_start(
        _FakeDS(row=_contract_row(status='terminated')), 1001, tenant_id=1) is False
    assert target.can_start(
        _FakeDS(row=_contract_row(approval_status='pending')), 1001, tenant_id=1) is False


def test_can_start_allows_active_approved():
    target = targets.get_target('purchase_contract')
    assert target.can_start(
        _FakeDS(row=_contract_row()), 1001, tenant_id=1) is True


def test_can_start_skips_when_bo_table_absent():
    """隔离测试库 / 未部署 BO 表时不阻断签署主流程。"""
    target = targets.get_target('purchase_contract')
    assert target.can_start(_FakeDS(exists=False), 1001, tenant_id=1) is True