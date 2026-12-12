# -*- coding: utf-8 -*-
"""[T10 2026-11-19] 交付时间线 / 可用动作契约测试。

覆盖:
  · 未启用里程碑返回 applicable=false，且不可作为动作目标；
  · 可用动作按当前状态 + 权限过滤（旧页面权限点不变）；
  · 跳步动作标记 confirm + skipped_milestones；
  · 终态无推进动作，时间线保留终态节点。
"""
import os
import sys

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
sys.path.insert(0, _PROJECT_ROOT)

from meta.services.delivery_action_service import (  # noqa: E402
    build_delivery_timeline,
    permission_code,
)


class _DS:
    """只实现 type_definitions / delivery_lines 查询。"""

    def __init__(self, cfg=None, lines=None):
        self.cfg = cfg or []
        self.lines = lines or []

    def query(self, sql, params=None):
        if 'FROM type_definitions' in sql:
            return list(self.cfg)
        if 'FROM delivery_lines' in sql:
            return list(self.lines)
        return []


def _cfg(flow):
    return [{'milestone_flow': flow, 'advance_rule': 'all_lines'}]


def _record(**overrides):
    record = {
        'id': 1, 'delivery_no': 'DLV-202611-000001', 'doc_type': 'sales_delivery',
        'direction': 'outbound', 'document_type_id': 900, 'status': 'released',
        'released_at': '2026-11-19 09:00:00',
    }
    record.update(overrides)
    return record


def test_timeline_marks_disabled_milestones_not_applicable():
    payload = build_delivery_timeline(
        _DS(_cfg('released→shipped→arrived')), _record())

    nodes = {node['code']: node for node in payload['milestones']}
    assert nodes['released']['applicable'] is True
    assert nodes['shipped']['applicable'] is True
    assert nodes['arrived']['applicable'] is True
    assert nodes['posted']['applicable'] is False
    assert nodes['closed']['applicable'] is False
    assert nodes['draft']['reached'] is True
    assert nodes['released']['reached'] is True
    assert nodes['released']['at'] == '2026-11-19 09:00:00'


def test_actions_follow_state_config_and_permission():
    denied = {'shipment:receive'}
    payload = build_delivery_timeline(
        _DS(_cfg('released→shipped→arrived')), _record(),
        permission_checker=lambda code: code not in denied)

    actions = {action['id']: action for action in payload['available_actions']}
    assert set(actions) == {'confirm_dispatched', 'cancel'}
    assert actions['confirm_dispatched']['to'] == 'shipped'
    assert actions['confirm_dispatched']['permission'] == 'shipment:ship'
    assert actions['cancel']['to'] == 'cancelled'
    assert actions['cancel']['permission'] == 'shipment:cancel'


def test_skip_transition_requires_confirm_and_lists_skipped():
    payload = build_delivery_timeline(
        _DS(_cfg('released→shipped→arrived')), _record())

    actions = {action['id']: action for action in payload['available_actions']}
    assert actions['confirm_received']['to'] == 'arrived'
    assert actions['confirm_received']['confirm'] is True
    assert actions['confirm_received']['skipped_milestones'] == ['shipped']


def test_disabled_milestone_is_not_an_action_target():
    record = _record(doc_type='purchase_delivery', direction='inbound',
                     status='draft', released_at=None)
    payload = build_delivery_timeline(_DS(_cfg('arrived')), record)

    nodes = {node['code']: node for node in payload['milestones']}
    assert nodes['released']['applicable'] is False
    assert {action['id'] for action in payload['available_actions']} == {'cancel'}


def test_terminal_status_has_no_actions_and_marks_node():
    record = _record(status='reversed', reversed_at='2026-11-19 10:00:00')
    payload = build_delivery_timeline(_DS(_cfg('released→shipped→arrived')), record)

    assert payload['available_actions'] == []
    nodes = {node['code']: node for node in payload['milestones']}
    assert nodes['reversed']['reached'] is True
    assert nodes['reversed']['at'] == '2026-11-19 10:00:00'


def test_permission_code_keeps_legacy_points():
    assert permission_code('sales_delivery', 'release') == 'shipment:release'
    assert permission_code('purchase_delivery', 'confirm_received') == 'receipt:post'
    assert permission_code('internal_transfer', 'confirm_posted') == \
        'transfer_shipment:transfer_shipment_post'


def test_legacy_page_action_catalog_unchanged():
    """T12：旧页面仍走各自状态机规则，统一契约不删除兼容动作。"""
    from meta.core.yaml_loader import load_yaml_file

    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

    def _actions(name):
        obj = load_yaml_file(os.path.join(root, 'schemas', name))
        return {rule.action_ref for rule in obj.get_state_transitions()
                if rule.action_ref}

    shipment = _actions('shipment.yaml')
    assert {'shipment:release', 'shipment:stage', 'shipment:ship',
            'shipment:receive', 'shipment:reverse', 'shipment:close',
            'shipment:cancel'} <= shipment

    receipt = _actions('receipt.yaml')
    assert {'receipt:post', 'receipt:cancel', 'receipt:reverse'} <= receipt
