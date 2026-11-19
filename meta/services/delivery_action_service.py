# -*- coding: utf-8 -*-
"""[T10 2026-11-19] 交付里程碑时间线 / 可用动作后端契约。

依据:
  docs/specs/spec-unified-delivery-2026-11-18.md §16.2 / §16.3 / §14 T10

职责:
  · 时间线：按类型配置返回全部里程碑节点，未启用节点 `applicable=false`；
  · 动作：按「当前状态 × 配置 × 权限」返回可用动作，前端不判断状态；
  · 权限：映射到旧页面既有权限点（`shipment:*` / `receipt:*` /
    `transfer_shipment:*`），保持改造前后一致。

分层:
  只读 `deliveries` / `delivery_lines` / `type_definitions` 与 delivery.yaml，
  不写状态、不发事件；权限判断由调用方注入回调。
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence

from meta.core.delivery.lifecycle import (
    DRAFT,
    TERMINAL_STATES,
    applicable_milestones,
    load_type_config,
    milestone_metadata,
    milestone_order,
    milestone_reached,
    transition_rules,
)

logger = logging.getLogger(__name__)

#: doc_type → 旧单据对象（权限码第一段）
_DOC_TYPE_OBJECT = {
    'sales_delivery': 'shipment',
    'sales_return': 'shipment',
    'purchase_return': 'shipment',
    'purchase_delivery': 'receipt',
    'internal_transfer': 'transfer_shipment',
}

#: 旧对象 → 统一动作 → 权限码后缀（第二段，保持旧页面权限点不变）
_PERMISSION_ACTION = {
    'shipment': {
        'release': 'release',
        'confirm_dispatched': 'ship',
        'confirm_received': 'receive',
        'confirm_posted': 'ship',
        'close': 'close',
        'cancel': 'cancel',
        'reverse': 'reverse',
    },
    'receipt': {
        'confirm_received': 'post',
        'confirm_posted': 'post',
        'close': 'close',
        'cancel': 'cancel',
        'reverse': 'reverse',
    },
    'transfer_shipment': {
        'confirm_dispatched': 'transfer_shipment_post',
        'confirm_received': 'transfer_shipment_post',
        'confirm_posted': 'transfer_shipment_post',
        'close': 'transfer_shipment_close',
        'cancel': 'transfer_shipment_cancel',
        'reverse': 'transfer_shipment_reverse',
    },
}

#: 动作展示元数据（label / icon / 是否二次确认）
_ACTION_META = {
    'release': {'label': '下达', 'icon': 'send'},
    'confirm_dispatched': {'label': '发运确认', 'icon': 'truck', 'confirm': True},
    'confirm_received': {'label': '到货确认', 'icon': 'inbox', 'confirm': True},
    'confirm_posted': {'label': '过账', 'icon': 'check', 'confirm': True},
    'close': {'label': '关闭', 'icon': 'lock'},
    'cancel': {'label': '取消', 'icon': 'x', 'confirm': True},
    'reverse': {'label': '冲销', 'icon': 'rotate-left', 'confirm': True},
}

#: 终态节点的展示元数据（不在 milestones 链中，但时间线需要展示）
_TERMINAL_NODES = (
    ('reversed', '已冲销', 'reversed_at'),
    ('cancelled', '已取消', 'cancelled_at'),
)


def _get(source: Any, key: str, default: Any = None) -> Any:
    if source is None:
        return default
    if isinstance(source, Mapping):
        return source.get(key, default)
    return getattr(source, key, default)


def _load_lines(ds: Any, delivery_id: Any) -> List[Any]:
    try:
        return ds.query(
            'SELECT * FROM delivery_lines WHERE delivery_id = ?', [delivery_id])
    except Exception:  # noqa: BLE001 - 旧库 / 夹具无行表
        return []


def permission_code(doc_type: Any, action: str) -> str:
    """统一动作 → 旧页面权限点（`shipment:release` / `receipt:post` ...）。"""
    doc_type = str(doc_type or '')
    obj = _DOC_TYPE_OBJECT.get(doc_type, doc_type or 'delivery')
    suffix = _PERMISSION_ACTION.get(obj, {}).get(action, action)
    return '{0}:{1}'.format(obj, suffix)


def _skipped_milestones(flow: Sequence[str], from_state: str,
                        to_state: str) -> List[str]:
    """跳步动作将越过的已启用里程碑（按 flow 顺序）。"""
    if from_state not in flow or to_state not in flow:
        return []
    start = flow.index(from_state)
    end = flow.index(to_state)
    return list(flow[start + 1:end]) if end > start + 1 else []


def build_delivery_timeline(ds: Any, record: Mapping[str, Any], *,
                            permission_checker: Optional[Callable[[str], bool]] = None
                            ) -> Dict[str, Any]:
    """构造交付详情时间线与可用动作。

    `record` 需含 `id / doc_type / direction / status / document_type_id`
    及各里程碑时间戳列；`permission_checker(code)` 返回该权限点是否授予，
    未注入时按全部授予处理（仅供内部只读展示）。
    """
    delivery_id = _get(record, 'id')
    doc_type = _get(record, 'doc_type')
    cfg = load_type_config(ds, _get(record, 'document_type_id'), doc_type,
                           _get(record, 'direction'))
    lines = _load_lines(ds, delivery_id)
    enabled = set(applicable_milestones(cfg))
    # 按 delivery.yaml 顺序构造启用链，保证跳步里程碑计算稳定
    flow = tuple(m for m in milestone_order()
                 if m != DRAFT and m in enabled)

    milestones: List[Dict[str, Any]] = []
    for node in milestone_metadata():
        code = node['id']
        applicable = code in enabled
        reached = milestone_reached(record, code, cfg, lines) if code != DRAFT \
            else True
        at_field = node.get('reached_at_field')
        milestones.append({
            'code': code,
            'label': node.get('label') or code,
            'stage': node.get('stage'),
            'applicable': applicable,
            'reached': bool(reached),
            'at': _get(record, at_field) if at_field else None,
        })
    for code, label, at_field in _TERMINAL_NODES:
        at = _get(record, at_field)
        milestones.append({
            'code': code, 'label': label, 'stage': None,
            'applicable': True, 'reached': bool(at), 'at': at,
        })

    status = str(_get(record, 'status') or DRAFT)
    actions: List[Dict[str, Any]] = []
    if status not in TERMINAL_STATES:
        for (from_state, to_state), action in transition_rules().items():
            if from_state != status:
                continue
            if to_state not in TERMINAL_STATES and to_state not in enabled:
                continue
            code = permission_code(doc_type, action)
            if permission_checker is not None and not permission_checker(code):
                continue
            meta = _ACTION_META.get(action, {})
            skipped = _skipped_milestones(flow, from_state, to_state)
            actions.append({
                'id': action,
                'label': meta.get('label') or action,
                'icon': meta.get('icon') or '',
                'to': to_state,
                'permission': code,
                'confirm': bool(meta.get('confirm') or skipped),
                'skipped_milestones': skipped,
            })

    return {
        'id': delivery_id,
        'delivery_no': _get(record, 'delivery_no'),
        'doc_type': doc_type,
        'direction': _get(record, 'direction'),
        'status': status,
        'milestones': milestones,
        'available_actions': actions,
    }
