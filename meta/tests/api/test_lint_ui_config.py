# -*- coding: utf-8 -*-
"""M0：`lint_metamodel.py --ui-config` R-UI-01..08 契约测试。"""

import pytest

from meta.tools.lint_metamodel import lint_ui_config

pytestmark = [pytest.mark.unit]


def _doc(ui_view_config=None, fields=None):
    raw = {
        'id': 'demo',
        'fields': fields or [{'id': 'code'}, {'id': 'status'}],
    }
    if ui_view_config is not None:
        raw['ui_view_config'] = ui_view_config
    return [('demo.yaml', raw)]


def _reasons(docs):
    violations, _scanned = lint_ui_config(docs)
    return violations, ' '.join(item[2] for item in violations)


def test_valid_v2_config_passes():
    violations, _ = _reasons(_doc({
        'version': 2,
        'list': {
            'data_source': {
                'url': '/api/v2/demo',
                'method': 'get',
                'items_path': 'data.items',
                'total_path': 'data.total',
                'params_map': {'page_size': 'pageSize'},
            },
            'columns': [
                {'field': 'code', 'filterable': True, 'filter_type': 'text',
                 'visible_when': {'field': 'status', 'equals': 'draft'}},
            ],
            'actions': [
                {'id': 'run', 'position': 'toolbar',
                 'http': {'url': '/api/v2/demo/{row.code}'}, 'roles': ['admin']},
            ],
        },
        'variants': {
            'docs': {'title': '单据', 'list': {'columns': [{'field': 'status'}]}},
        },
    }))
    assert violations == []


def test_rui_01_variants_require_version_2():
    _violations, text = _reasons(_doc({'variants': {'docs': {}}}))
    assert 'R-UI-01' in text


def test_rui_01_bad_version():
    _violations, text = _reasons(_doc({'version': 3}))
    assert 'R-UI-01' in text


def test_rui_02_data_source_url_and_paths():
    _violations, text = _reasons(_doc({
        'version': 2,
        'list': {'data_source': {'url': '/v2/demo', 'method': 'patch'}},
    }))
    assert 'R-UI-02' in text


def test_rui_03_params_map():
    _violations, text = _reasons(_doc({
        'version': 2,
        'list': {'data_source': {
            'url': '/api/v2/demo', 'items_path': 'data.items',
            'total_path': 'data.total', 'params_map': {'x': 'bogus'}}},
    }))
    assert 'R-UI-03' in text


def test_rui_04_duplicate_action_and_bad_position():
    _violations, text = _reasons(_doc({
        'version': 2,
        'list': {'actions': [
            {'id': 'run', 'position': 'menu', 'http': {'url': '/api/v2/x'}},
            {'id': 'run', 'position': 'row', 'http': {'url': '/api/v2/x'}},
        ]},
    }))
    assert 'R-UI-04' in text


def test_rui_05_placeholder():
    _violations, text = _reasons(_doc({
        'version': 2,
        'list': {'actions': [
            {'id': 'run', 'position': 'row', 'http': {'url': '/api/v2/x/{foo}'}},
        ]},
    }))
    assert 'R-UI-05' in text


def test_rui_06_unknown_column_and_filter_type():
    _violations, text = _reasons(_doc({
        'version': 2,
        'list': {'columns': [{'field': 'nope', 'filterable': True}]},
    }))
    assert 'R-UI-06' in text


def test_rui_07_variant_name_and_nesting():
    _violations, text = _reasons(_doc({
        'version': 2,
        'variants': {
            'Docs-1': {},
            'nested': {'variants': {'x': {}}},
        },
    }))
    assert 'R-UI-07' in text


def test_rui_08_condition_and_roles():
    _violations, text = _reasons(_doc({
        'version': 2,
        'list': {'columns': [
            {'field': 'code', 'visible_when': {'field': 'code', 'between': [1, 2]},
             'roles': 'admin'},
        ]},
    }))
    assert 'R-UI-08' in text


def test_field_level_readonly_when():
    _violations, text = _reasons(_doc(
        {'version': 2},
        fields=[{'id': 'code', 'ui': {'readonly_when': {'field': 'nope', 'equals': 1}}}],
    ))
    assert 'R-UI-08' in text


def test_existing_schemas_have_zero_violations():
    violations, scanned = lint_ui_config()
    assert scanned > 0
    assert violations == []


# ---------------------------------------------------------------- [B2 §5.3 ②③]
def _views_doc(views, fields=None, actions=None, action_runtime=None):
    raw = {
        'id': 'demo',
        'fields': fields or [
            {'id': 'stage', 'type': 'string', 'enum_values': [
                {'value': 'A'}, {'value': 'B'}, {'value': 'CLOSED'}]},
            {'id': 'start_at', 'type': 'datetime'},
            {'id': 'status', 'type': 'string'},
        ],
        'ui_view_config': {
            'list': {
                'columns': [
                    {'field': 'stage', 'filterable': True, 'filter_type': 'select'},
                    {'field': 'start_at'},
                    {'field': 'status', 'filterable': True, 'filter_type': 'input'},
                ],
                'actions': actions if actions is not None else [
                    {'id': 'move', 'action': 'demo.move', 'position': 'row'},
                    {'id': 'bad_move', 'action': 'demo.bad_move', 'position': 'row'},
                ],
                'views': views,
            },
        },
    }
    if action_runtime is not None:
        raw['action_runtime'] = action_runtime
    return [('demo.yaml', raw)]


_VALID_RUNTIME = [{
    'action_ref': 'demo.move',
    'handler': 'meta.services.demo:move',
    'input_schema': {'type': 'object', 'properties': {
        'ids': {'type': 'array', 'items': {'type': 'integer'}},
        'to_stage': {'type': 'string'},
    }},
}]


def _view_text(views, **kwargs):
    _violations, text = _reasons(_views_doc(views, **kwargs))
    return text


def test_views_valid_board_and_calendar_pass():
    text = _view_text({
        'default': 'board',
        'enabled': ['table', 'board', 'calendar'],
        'board': {
            'group_field': 'stage',
            'card_fields': ['status'],
            'move_action': 'move',
            'collapsed_columns': ['CLOSED'],
        },
        'calendar': {
            'date_field': 'start_at',
            'default_view': 'week',
            'filter_fields': ['status'],
        },
    }, action_runtime=_VALID_RUNTIME)
    assert text == ''


def test_v1_rejects_unknown_view_and_default_not_enabled():
    text = _view_text({'default': 'gantt', 'enabled': ['table', 'gantt']})
    assert 'V1' in text


def test_v2_rejects_non_enum_group_field_and_unknown_column_order():
    text = _view_text({'enabled': ['table', 'board'], 'board': {
        'group_field': 'status', 'column_order': ['NOPE']}})
    assert 'V2' in text


def test_v3_rejects_card_field_not_in_columns():
    text = _view_text({'enabled': ['table', 'board'], 'board': {
        'group_field': 'stage', 'card_fields': ['ghost']}})
    assert 'V3' in text


def test_v4_rejects_move_action_not_in_list_actions():
    text = _view_text({'enabled': ['table', 'board'], 'board': {
        'group_field': 'stage', 'move_action': 'ghost_move'}})
    assert 'V4' in text


def test_v4_rejects_action_missing_from_action_runtime():
    text = _view_text({'enabled': ['table', 'board'], 'board': {
        'group_field': 'stage', 'move_action': 'bad_move'}},
        action_runtime=_VALID_RUNTIME)
    assert 'V4' in text


def test_v5_rejects_non_datetime_date_field():
    text = _view_text({'enabled': ['table', 'calendar'], 'calendar': {
        'date_field': 'status'}})
    assert 'V5' in text


def test_v6_rejects_filter_not_in_filters():
    text = _view_text({'enabled': ['table', 'calendar'], 'calendar': {
        'date_field': 'start_at', 'filter_fields': ['ghost']}})
    assert 'V6' in text


def test_v7_rejects_collapsed_value_not_in_enum():
    text = _view_text({'enabled': ['table', 'board'], 'board': {
        'group_field': 'stage', 'collapsed_columns': ['NOPE']}})
    assert 'V7' in text


def test_views_undeclared_keeps_zero_violations():
    violations, _ = _reasons(_doc({
        'list': {'columns': [{'field': 'status'}]},
    }))
    assert violations == []
