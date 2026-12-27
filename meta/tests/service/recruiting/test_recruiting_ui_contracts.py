# -*- coding: utf-8 -*-
"""B2 §5.3 视图契约（操作型视图；报表/看板类不在本期）。

断言：7 个对象 ui_view_config 三态齐全、子表不进自动菜单、
候选人 PII 默认掩码声明、面试按面试官筛选、申请按候选人与需求筛选。
"""

from pathlib import Path
from types import SimpleNamespace

import yaml

from meta.core.models_annotations import SemanticAnnotation
from meta.core.ui_config.field_extractor import FieldExtractor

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


def test_offer_expires_on_countdown_renderer():
    """§5.3 Offer 列表：expires_on 倒计时，且只在「已签发」状态生效。"""
    column = _column('offer', 'expires_on')
    assert column.get('renderer') == 'countdown'
    options = column.get('renderer_options') or {}
    assert options.get('warning_days') == 3
    active_when = options.get('active_when') or {}
    assert active_when.get('field') == 'status'
    assert active_when.get('in') == ['ISSUED']


def test_requisition_hired_progress_column():
    """§5.3 ① 需求列表：入职进度按 stage='HIRED' 读时派生，不落 filled 列。"""
    column = _column('recruiting_requisition', 'hired_count')
    assert column.get('computed') is True
    computation = column.get('computation') or {}
    assert computation.get('type') == 'count_children'
    assert computation.get('child_object') == 'job_application'
    assert computation.get('foreign_key') == 'requisition_id'
    assert computation.get('where') == {'stage': 'HIRED'}


def test_requisition_detail_actions_follow_status_machine():
    """§5.3 ① 详情页动作入口：action 引用 action_runtime，按 status 显隐。"""
    detail = _load('recruiting_requisition')['ui_view_config']['detail']
    actions = {item['id']: item for item in detail.get('actions') or []}
    assert set(actions) == {'submit', 'hold', 'resume', 'close', 'cancel'}
    assert actions['submit']['action'] == 'recruiting_requisition.submit'
    # detail 动作 visible_when 只允许字符串表达式（[D14-03] 架构守卫：
    # 对象形态会被前端 evaluateCondition 判恒真，等于显隐失效）。
    assert actions['submit']['visible_when'] == "status == 'DRAFT'"
    assert actions['resume']['visible_when'] == "status == 'ON_HOLD'"
    assert actions['close']['visible_when'] == "status in ['OPEN', 'ON_HOLD']"
    assert actions['cancel']['visible_when'] == \
        "status in ['DRAFT', 'PENDING_APPROVAL']"


def test_all_objects_have_three_state_ui_config():
    for bo in MAIN_OBJECTS + SUB_OBJECTS:
        ui = _load(bo).get('ui_view_config') or {}
        assert ui.get('list'), '%s 缺 list' % bo
        assert ui.get('form'), '%s 缺 form' % bo
        assert ui.get('detail'), '%s 缺 detail' % bo
        assert _list_config(bo).get('columns'), '%s 缺列表列' % bo


def test_job_application_board_view_declaration():
    """§5.3 ② 申请看板：列 = 枚举值、移动动作引用 list.actions 既有 id。"""
    views = _list_config('job_application').get('views') or {}
    assert views.get('default') == 'board'
    assert views.get('enabled') == ['table', 'board']
    board = views.get('board') or {}
    assert board.get('group_field') == 'stage'
    assert board.get('collapsed_columns') == ['REJECTED', 'WITHDRAWN']
    action_ids = {item.get('id') for item in _list_config('job_application').get('actions') or []}
    assert board.get('move_action') in action_ids


def test_job_application_move_stage_is_row_action_and_drag_payload_derivable():
    """B11/B3：看板拖拽消费行级可用性；目标字段与行 id 参数可从 input_schema 推导。"""
    from meta.core.action_runtime_loader import load_declarations
    from meta.core.models import registry
    from meta.services.row_action_availability import collect_row_actions

    meta = registry.get('job_application')
    assert meta is not None
    row_action_ids = {item.get('id') for item in collect_row_actions(meta)}
    assert 'move_stage' in row_action_ids

    declaration = next(item for item in load_declarations()
                       if item.action_ref == 'job_application.move_stage')
    schema = declaration.kwargs.get('input_schema') or {}
    properties = schema.get('properties') or {}
    # move_field：group_field=stage ⇒ to_stage；id 参数：整数数组 ⇒ application_ids
    assert 'to_stage' in properties
    assert 'application_ids' in properties
    assert properties['application_ids'].get('type') == 'array'


def test_interview_calendar_view_declaration():
    """§5.3 ③ 面试日历：日期字段 = 既有 datetime，面试官筛选复用既有可筛选列。"""
    views = _list_config('interview').get('views') or {}
    assert views.get('default') == 'calendar'
    assert views.get('enabled') == ['table', 'calendar']
    calendar = views.get('calendar') or {}
    assert calendar.get('date_field') == 'scheduled_start'
    assert calendar.get('end_field') == 'scheduled_end'
    assert calendar.get('filter_fields') == ['interviewer_id']
    assert _column('interview', 'interviewer_id').get('filterable') is True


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


def test_field_extractor_exposes_pii_to_ui():
    """§5.3 前端揭示入口依赖：字段级 pii 必须随 ui-config 下发给前端。"""
    fields = {field['id']: field for field in _load('candidate')['fields']}

    def _extract(field_id):
        semantics = SemanticAnnotation()
        semantics.pii = dict(fields[field_id]['semantics']['pii'])
        field = SimpleNamespace(
            id=field_id, name=fields[field_id].get('name', ''),
            field_type=None, declared_type='string', required=False,
            unique=False, ui=None, semantics=semantics,
            computed=False, compute_expr=None,
        )
        return FieldExtractor().extract(field)

    phone = _extract('phone')
    assert phone['semantics']['pii'] == {
        'level': 'L3', 'mask': 'last4',
        'reveal_permission': 'candidate:sensitive_read',
    }
    # redacted 策略同样透出（前端仅据 mask 判定「是否需要揭示」，不重复脱敏）
    assert _extract('email')['semantics']['pii']['mask'] == 'redacted'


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