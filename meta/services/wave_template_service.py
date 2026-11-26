# -*- coding: utf-8 -*-
"""波次模板服务（P2）：从模板快照建波次。

依据: docs/specs/spec-wms-wave-template-2026-11-26.md §3.2 / §9.3
纪律:
  - 快照模式（§11 单一事实审视）：执行段参数在波次创建时从模板快照，
    发布后只读；模板后续编辑不回溯已建波次。
  - 排序唯一权威 = wave.allocation_mode（快照），不再走 payload.policy。
  - 选单（selection_rule_json → 生成 wave_line）留 P2 后续；本服务只做
    「读 active 模板 → 快照建 wave」最小闭环，wave_line 由调用方经通用 API 建。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Optional

from meta.services.inventory_guard_service import InventoryError

WAVE_TEMPLATE_NOT_ACTIVE = 'WAVE_TEMPLATE_NOT_ACTIVE'
WAVE_TEMPLATE_NOT_FOUND = 'WAVE_TEMPLATE_NOT_FOUND'

#: 快照到 wave 的执行段参数（模板字段 → wave 字段）
_SNAPSHOT_FIELDS = (
    ('allocation_mode', 'allocation_mode'),
    ('is_prefer_full_hu', 'is_prefer_full_hu'),
    ('is_clear_location', 'is_clear_location'),
    ('min_remaining_shelf_life_days', 'min_remaining_shelf_life_days'),
    ('task_split_rule_json', 'task_split_rule_json'),
)


class WaveTemplateService:
    """从波次模板快照建波次（只读模板，写 wave）。"""

    def __init__(self, data_source):
        self.ds = data_source

    def create_wave_from_template(self, template_id: Any, org_id: Any,
                                  wave_no: Optional[str] = None,
                                  actor: Optional[str] = None) -> Dict[str, Any]:
        """读 active 模板并快照建波次（status=draft）。Returns: {wave_id, wave_no}"""
        template = self._load_template(template_id)
        if template is None:
            raise InventoryError(
                WAVE_TEMPLATE_NOT_FOUND, '波次模板不存在',
                {'template_id': template_id})
        if str(template.get('status') or '') != 'active':
            raise InventoryError(
                WAVE_TEMPLATE_NOT_ACTIVE, '波次模板未启用，不可用于建波次',
                {'template_id': template_id, 'status': template.get('status')})

        no = wave_no or self._next_wave_no(template)
        columns = ['wave_no', 'status', 'org_id', 'wave_template_id', 'created_at']
        values: list = [no, 'draft', org_id, template.get('id'), datetime.now().isoformat(timespec='seconds')]
        for _tpl_field, _wave_field in _SNAPSHOT_FIELDS:
            columns.append(_wave_field)
            values.append(template.get(_tpl_field))
        placeholders = ', '.join('?' for _ in columns)
        self.ds.execute(
            'INSERT INTO waves (%s) VALUES (%s)' % (', '.join(columns), placeholders),
            values)
        row = self.ds.query('SELECT id, wave_no FROM waves WHERE wave_no = ?', [no])
        if not row:
            raise InventoryError(
                'WAVE_CREATE_FAILED', '波次创建失败', {'wave_no': no})
        return {'wave_id': row[0].get('id'), 'wave_no': no}

    def _load_template(self, template_id: Any) -> Optional[Dict[str, Any]]:
        try:
            rows = self.ds.query(
                'SELECT * FROM wave_templates WHERE id = ?', [template_id])
        except Exception:  # noqa: BLE001 - 表未建 / 精简夹具无此表
            return None
        return rows[0] if rows else None

    @staticmethod
    def _next_wave_no(template: Dict[str, Any]) -> str:
        code = str(template.get('code') or 'WAVE').replace(' ', '_')
        return '%s-%s' % (code, datetime.now().strftime('%Y%m%d%H%M%S'))
