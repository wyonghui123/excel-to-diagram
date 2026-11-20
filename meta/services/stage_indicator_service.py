# -*- coding: utf-8 -*-
"""[K10e 2026-11-20] 通用阶段步进读模型（stage_indicator）。

对象 YAML 在 ``detail.tabs`` 声明::

    - id: stage
      type: stage_indicator
      props:
        stages_source: case_types.stages
        current_field: stage
        type_field: case_type_code

阶段定义来自配置表（单一事实），不在代码里硬编码 Case 阶段。
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional


def find_stage_config(meta_obj) -> Optional[Dict[str, Any]]:
    """读取对象声明的 stage_indicator 配置（未声明返回 None）。"""
    detail = getattr(getattr(meta_obj, 'ui_view_config', None), 'detail', None)
    for tab in getattr(detail, 'tabs', None) or []:
        if str(getattr(tab, 'type', '') or '') != 'stage_indicator':
            continue
        cfg = dict(getattr(tab, 'props', None) or {})
        cfg.setdefault('stages_source', 'case_types.stages')
        cfg.setdefault('current_field', 'stage')
        return cfg
    return None


def _parse_stages(raw: Any) -> List[Dict[str, str]]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (TypeError, ValueError):
            raw = []
    if not isinstance(raw, list):
        return []
    stages: List[Dict[str, str]] = []
    for index, item in enumerate(raw):
        if isinstance(item, dict):
            value = (item.get('code') or item.get('value')
                     or item.get('id') or '')
            label = (item.get('label') or item.get('name')
                     or str(value) or str(index + 1))
        else:
            value, label = str(item), str(item)
        value = str(value or '')
        if not value:
            continue
        stages.append({'value': value, 'label': str(label or value)})
    return stages


def _load_stage_rows(data_source, table: str, column: str,
                     cfg: Dict[str, Any],
                     record: Dict[str, Any]) -> List[Any]:
    """按类型 code / id 定位配置行（缺字段则尝试 id 兜底）。"""
    type_field = str(cfg.get('type_field') or '')
    if type_field and record.get(type_field):
        rows = data_source.query(
            'SELECT "{0}" AS stages FROM "{1}" WHERE code = ? LIMIT 1'
            .format(column, table), [record.get(type_field)])
        if rows:
            return rows
    id_field = str(cfg.get('type_id_field') or '')
    if not id_field and table == 'case_types':
        id_field = 'case_type_id'
    if id_field and record.get(id_field):
        rows = data_source.query(
            'SELECT "{0}" AS stages FROM "{1}" WHERE id = ? LIMIT 1'
            .format(column, table), [record.get(id_field)])
        if rows:
            return rows
    return []


def describe_stages(data_source, meta_obj,
                    record: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """返回 ``{current, current_index, stages, total}``；未声明/无配置返回 None。"""
    cfg = find_stage_config(meta_obj)
    if not cfg or not isinstance(record, dict):
        return None
    # [v325] 允许在 props.stages 内联阶段定义，供无阶段配置表的对象复用
    inline = cfg.get('stages')
    if inline:
        stages = _parse_stages(inline)
    else:
        source = str(cfg.get('stages_source') or '')
        if '.' not in source:
            return None
        table, column = source.split('.', 1)
        if not table or not column:
            return None
        try:
            rows = _load_stage_rows(data_source, table, column, cfg, record)
        except Exception:  # noqa: BLE001 - 配置表缺失不阻断详情
            return None
        if not rows:
            return None
        stages = _parse_stages(rows[0].get('stages'))
    if not stages:
        return None
    current = str(record.get(cfg.get('current_field') or 'stage') or '')
    current_index = -1
    for index, stage in enumerate(stages):
        if stage['value'] == current:
            current_index = index
            break
    return {
        'current': current,
        'current_index': current_index,
        'stages': stages,
        'total': len(stages),
    }
