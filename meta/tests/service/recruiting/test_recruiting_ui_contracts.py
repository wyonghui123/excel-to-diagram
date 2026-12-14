# -*- coding: utf-8 -*-
"""B2 §5.3 视图契约（操作型视图；报表/看板类不在本期）。

断言：7 个对象 ui_view_config 三态齐全、子表不进自动菜单、
候选人 PII 默认掩码声明、面试按面试官筛选、申请按候选人与需求筛选。
"""

from pathlib import Path

import yaml

SCHEMA_DIR = Path(__file__).resolve().parents[4] / 'meta' / 'schemas'

MAIN_OBJECTS = ('recruiting_requisition', 'candidate', 'job_application',
                'interview', 'offer')
SUB_OBJECTS = ('interview_participants', 'offer_revisions')


def _load(bo):
    with open(SCHEMA_DIR / ('%s.yaml' % bo), encoding='utf-8') as fh:
        return yaml.safe_load(fh)


def _list_config(bo):
    return (_load(bo).get('ui_view_config') or {}).get('list') or {}


def _column(bo, field):
    for item in (_list_config(bo).get('columns') or []):
        if item.get('field') == field:
            return item
    raise AssertionError('%s 缺少列 %s' % (bo, field))


def test_all_objects_have_three_state_ui_config():
    for bo in MAIN_OBJECTS + SUB_OBJECTS:
        ui = _load(bo).get('ui_view_config') or {}
        assert ui.get('list'), '%s 缺 list' % bo
        assert ui.get('form'), '%s 缺 form' % bo
        assert ui.get('detail'), '%s 缺 detail' % bo
        assert _list_config(bo).get('columns'), '%s 缺列表列' % bo


def test_sub_objects_skip_auto_menu():
    for bo in MAIN_OBJECTS:
        assert _load(bo)['ui_view_config'].get('skip_auto_menu') is False
    for bo in SUB_OBJECTS:
        assert _load(bo)['ui_view_config'].get('skip_auto_menu') is True


def test_candidate_pii_declared_and_reveal_permission_aligned():
    data = _load('candidate')
    # 对象级揭示权限落在 semantics.pii（pii_targets 的单一事实源口径）
    assert ((data.get('semantics') or {}).get('pii') or {}).get('reveal_permission') \
        == 'candidate:sensitive_read'

    fields = {field['id']: field for field in data['fields']}
    phone_pii = fields['phone']['semantics']['pii']
    assert phone_pii['level'] == 'L3'
    assert phone_pii['mask'] == 'last4'
    assert phone_pii['reveal_permission'] == 'candidate:sensitive_read'

    email_pii = fields['email']['semantics']['pii']
    assert email_pii['mask'] == 'redacted'
    assert email_pii['reveal_permission'] == 'candidate:sensitive_read'


def test_interview_list_filters_by_interviewer():
    column = _column('interview', 'interviewer_id')
    assert column.get('filterable') is True
    assert _column('interview', 'status').get('filterable') is True


def test_job_application_list_filters_by_candidate_and_requisition():
    assert _column('job_application', 'candidate_id').get('filterable') is True
    assert _column('job_application', 'requisition_id').get('filterable') is True
    assert _column('job_application', 'stage').get('filterable') is True


def test_offer_and_requisition_lists_filter_by_status():
    assert _column('offer', 'status').get('filterable') is True
    assert _column('recruiting_requisition', 'status').get('filterable') is True