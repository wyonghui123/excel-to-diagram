# -*- coding: utf-8 -*-
"""AI-L7 升级预览/兼容性评估纯契约测试（零写入、处置矩阵、审阅状态）。"""
from __future__ import annotations

import pytest

from meta.core import upgrade_preview_contract as preview

pytestmark = pytest.mark.unit


def test_dispositions_and_review_states_are_owner_vocabulary():
    assert preview.PREDICTED_DISPOSITIONS == (
        'insert', 'update', 'skip', 'preserve', 'manual_merge', 'revert')
    assert preview.REVIEW_STATUSES == (
        'unreviewed', 'reviewed', 'preserved', 'reverted')
    assert preview.DEFAULT_REVIEW_STATUS == 'unreviewed'
    assert 'none' in preview.CONFLICT_PRIORITIES


def test_classify_row_disposition_default_preserve_and_update_matrix():
    base = {'code': 'SO', 'name': '标准订单', 'status': 'active'}
    assert preview.classify_row_disposition(
        {'code': 'SO', 'name': '标准订单'}, None)['predicted_disposition'] == 'insert'
    same = preview.classify_row_disposition(base, dict(base), base)
    assert same['predicted_disposition'] == 'skip'
    assert same['conflict_priority'] == 'none'

    incoming_update = {'code': 'SO', 'name': '新名称', 'status': 'active'}
    update = preview.classify_row_disposition(incoming_update, base, base)
    assert update['predicted_disposition'] == 'update'
    assert update['conflict_priority'] == 'baseline_update'
    assert 'name' in update['changed_fields']

    tenant_changed = {'code': 'SO', 'name': '租户名', 'status': 'active'}
    tenant_override = preview.classify_row_disposition(
        base, tenant_changed, base)
    assert tenant_override['predicted_disposition'] == 'skip'
    assert tenant_override['conflict_priority'] == 'tenant_override'

    both_changed = preview.classify_row_disposition(
        incoming_update, tenant_changed, base)
    assert both_changed['predicted_disposition'] == 'manual_merge'
    assert both_changed['conflict_priority'] == 'both_modified'

    no_base = preview.classify_row_disposition(
        incoming_update, tenant_changed)
    assert no_base['predicted_disposition'] == 'skip'
    assert no_base['conflict_priority'] == 'tenant_override'

    preserved = preview.classify_row_disposition(None, tenant_changed, base)
    assert preserved['predicted_disposition'] == 'preserve'
    assert preserved['conflict_priority'] == 'tenant_new'
    assert preserved['requires_approval'] is False


def test_approved_revert_is_explicit_and_requires_approval_marker():
    base = {'code': 'SO', 'name': '标准订单', 'status': 'active'}
    tenant_changed = {'code': 'SO', 'name': '租户名', 'status': 'active'}
    revert = preview.classify_row_disposition(
        base, tenant_changed, base, approved_revert=True)
    assert revert['predicted_disposition'] == 'revert'
    assert revert['conflict_priority'] == 'explicit_revert'
    assert revert['requires_approval'] is True
    with pytest.raises(preview.UpgradePreviewError) as exc_info:
        preview.build_preview_report(
            [{'component': 'type_dictionary', 'entity': 'type_definition',
              'key': ['SO'], 'predicted_disposition': 'revert',
              'requires_approval': False}],
            package_code='pkg', version='1.0.0')
    assert exc_info.value.code == preview.UPGRADE_APPROVAL_REQUIRED


def test_preview_report_zero_write_sorted_hash_and_export():
    items = [
        {'component': 'type_dictionary', 'entity': 'type_definition',
         'key': ['B'], 'predicted_disposition': 'insert'},
        {'component': 'type_dictionary', 'entity': 'type_definition',
         'key': ['A'], 'predicted_disposition': 'preserve',
         'conflict_priority': 'tenant_new'},
    ]
    report = preview.build_preview_report(
        items, package_code='pkg', version='1.2.0', previous_version='1.1.0')
    assert report['dry_run'] is True
    assert report['applied'] is False
    assert report['write_count'] == 0
    assert [item['key'] for item in report['items']] == [['A'], ['B']]
    assert report['summary']['by_disposition']['insert'] == 1
    assert report['summary']['by_disposition']['preserve'] == 1
    assert report['summary']['total'] == 2
    assert len(report['report_hash']) == 64
    assert preview.verify_preview_report(report) is True
    exported = preview.preview_report_to_json(report)
    assert preview.preview_report_to_json(report) == exported
    tampered = dict(report, applied=True)
    with pytest.raises(preview.UpgradePreviewError) as exc_info:
        preview.verify_preview_report(tampered)
    assert exc_info.value.code == preview.UPGRADE_PREVIEW_INVALID


def test_update_review_status_recomputes_hash_without_mutating_source():
    report = preview.build_preview_report(
        [{'component': 'type_dictionary', 'entity': 'type_definition',
          'key': ['SO'], 'predicted_disposition': 'revert',
          'requires_approval': True,
          'conflict_priority': 'explicit_revert'}],
        package_code='pkg', version='1.0.0')
    reviewed = preview.update_review_status(
        report, component='type_dictionary', entity='type_definition',
        key=['SO'], status='reverted')
    assert reviewed['items'][0]['review_status'] == 'reverted'
    assert reviewed['report_hash'] != report['report_hash']
    assert report['items'][0]['review_status'] == 'unreviewed'
    assert preview.verify_preview_report(reviewed) is True

    skipped = preview.build_preview_report(
        [{'component': 'type_dictionary', 'entity': 'type_definition',
          'key': ['SO'], 'predicted_disposition': 'skip'}],
        package_code='pkg', version='1.0.0')
    with pytest.raises(preview.UpgradePreviewError) as exc_info:
        preview.update_review_status(
            skipped, component='type_dictionary', entity='type_definition',
            key=['SO'], status='reverted')
    assert exc_info.value.code == preview.UPGRADE_REVIEW_INVALID
