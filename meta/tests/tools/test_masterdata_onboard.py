# -*- coding: utf-8 -*-
"""主数据纳管生成器（masterdata_onboard）单元测试。"""
from __future__ import annotations

import pytest
import yaml

from meta.tools import masterdata_onboard as onboard


def _fixture(tmp_path):
    (tmp_path / 'meta' / 'schemas').mkdir(parents=True)
    (tmp_path / 'meta' / 'config').mkdir(parents=True)
    (tmp_path / 'meta' / 'schemas' / 'demo_widget.yaml').write_text(
        'id: demo_widget\nname: 示例控件\nsemantics:\n  category: master_data\n',
        encoding='utf-8')
    (tmp_path / 'meta' / 'config' / 'masterdata_scope.yaml').write_text(
        'version: 1\ndomains:\n  - item\n  - workforce\n'
        'required_first_batch:\n  - existing_obj\n',
        encoding='utf-8')
    return tmp_path


def test_onboard_appends_profile_and_scope(tmp_path):
    root = _fixture(tmp_path)
    result = onboard.apply_onboarding(
        root, ['demo_widget'], kind='configuration', domain='workforce',
        owner='masterdata.workforce', reason='示例分类依据', regenerate=False)
    assert result['dry_run'] is False
    assert result['generated'] is False
    assert result['files'] == [
        'meta/config/masterdata_classification.yaml',
        'meta/config/masterdata_scope.yaml', 'meta/schemas/demo_widget.yaml']
    schema = yaml.safe_load(
        (root / 'meta' / 'schemas' / 'demo_widget.yaml').read_text(encoding='utf-8'))
    assert schema['master_data_profile'] == {
        'kind': 'configuration', 'domain': 'workforce',
        'owner': 'masterdata.workforce', 'sharing': 'tenant',
    }
    scope = yaml.safe_load(
        (root / 'meta' / 'config' / 'masterdata_scope.yaml').read_text(encoding='utf-8'))
    assert scope['required_first_batch'] == ['demo_widget', 'existing_obj']


def test_onboard_dry_run_does_not_write(tmp_path):
    root = _fixture(tmp_path)
    before_schema = (root / 'meta' / 'schemas' / 'demo_widget.yaml').read_text(encoding='utf-8')
    before_scope = (root / 'meta' / 'config' / 'masterdata_scope.yaml').read_text(encoding='utf-8')
    result = onboard.apply_onboarding(
        root, ['demo_widget'], kind='business', domain='item',
        owner='masterdata.item', reason='示例分类依据', dry_run=True,
        regenerate=False)
    assert result['dry_run'] is True
    assert (root / 'meta' / 'schemas' / 'demo_widget.yaml').read_text(encoding='utf-8') == before_schema
    assert (root / 'meta' / 'config' / 'masterdata_scope.yaml').read_text(encoding='utf-8') == before_scope
    assert not (root / 'meta' / 'config' / 'masterdata_classification.yaml').exists()


def test_onboard_rejects_unknown_domain_and_duplicate_profile(tmp_path):
    root = _fixture(tmp_path)
    with pytest.raises(onboard.OnboardingError, match='未在'):
        onboard.apply_onboarding(
            root, ['demo_widget'], kind='business', domain='unknown',
            owner='masterdata.item', reason='示例分类依据', regenerate=False)
    with pytest.raises(onboard.OnboardingError, match='reason 不能为空'):
        onboard.apply_onboarding(
            root, ['demo_widget'], kind='business', domain='item',
            owner='masterdata.item', regenerate=False)
    onboard.apply_onboarding(
        root, ['demo_widget'], kind='business', domain='item',
        owner='masterdata.item', reason='示例分类依据', regenerate=False)
    with pytest.raises(onboard.OnboardingError, match='已声明'):
        onboard.apply_onboarding(
            root, ['demo_widget'], kind='business', domain='item',
            owner='masterdata.item', reason='示例分类依据', regenerate=False)


def test_onboard_appends_classification_decision(tmp_path):
    root = _fixture(tmp_path)
    result = onboard.apply_onboarding(
        root, ['demo_widget'], kind='configuration', domain='workforce',
        owner='masterdata.workforce', reason='示例分类依据',
        decision_ref='DEMO-1', regenerate=False)
    assert 'meta/config/masterdata_classification.yaml' in result['files']
    ledger = yaml.safe_load(
        (root / 'meta/config/masterdata_classification.yaml').read_text(encoding='utf-8'))
    assert ledger['decisions'] == [{
        'object': 'demo_widget', 'kind': 'configuration', 'domain': 'workforce',
        'owner': 'masterdata.workforce', 'sharing': 'tenant',
        'reason': '示例分类依据', 'decision_ref': 'DEMO-1',
    }]


def test_onboard_cli_dry_run(tmp_path, capsys):
    root = _fixture(tmp_path)
    rc = onboard.main([
        'demo_widget', '--kind', 'core', '--domain', 'item',
        '--owner', 'masterdata.item', '--reason', '示例分类依据',
        '--root', str(root), '--dry-run', '--no-regenerate'])
    assert rc == 0
    out = capsys.readouterr().out
    assert 'dry-run masterdata_onboard: 1 object(s)' in out
    assert 'master_data_profile' not in (
        root / 'meta' / 'schemas' / 'demo_widget.yaml').read_text(encoding='utf-8')
