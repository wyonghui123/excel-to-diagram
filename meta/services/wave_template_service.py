# -*- coding: utf-8 -*-
"""波次模板服务（P2）：从模板快照建波次 + 显式选单生成波次行。

依据: docs/specs/spec-wms-wave-template-2026-11-26.md §3.2 / §9.3
纪律:
  - 快照模式（§11 单一事实审视）：执行段参数在波次创建时从模板快照，
    发布后只读；模板后续编辑不回溯已建波次。
  - 排序唯一权威 = wave.allocation_mode（快照），不再走 payload.policy。
  - 选单分两档：显式 `selection_rule_json.lines`（本服务已实现）；
    自动查询需求表 + 未分配量反查（wave_line + reservation 联查）留后续。
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Dict, List, Optional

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
    """从波次模板快照建波次（只读模板，写 wave + wave_line）。"""

    def __init__(self, data_source):
        self.ds = data_source

    def create_wave_from_template(self, template_id: Any, org_id: Any,
                                  wave_no: Optional[str] = None,
                                  actor: Optional[str] = None) -> Dict[str, Any]:
        """读 active 模板并快照建波次 + 显式选单生成波次行。

        Returns: {wave_id, wave_no, created_lines}
        """
        template = self._load_template(template_id)
        if template is None:
            raise InventoryError(
                WAVE_TEMPLATE_NOT_FOUND, '波次模板不存在',
                {'template_id': template_id})
        if str(template.get('status') or '') != 'active':
            raise InventoryError(
                WAVE_TEMPLATE_NOT_ACTIVE, '波次模板未启用，不可用于建波次',
                {'template_id': template_id, 'status': template.get('status')})

        no = wave_no or self._allocate_wave_no(template)
        lines = self._selection_lines(template)

        with self.ds.transaction():
            wave_id = self._insert_wave(no, org_id, template)
            for idx, line in enumerate(lines, 1):
                self._insert_wave_line(wave_id, idx, line)

        return {'wave_id': wave_id, 'wave_no': no,
                'created_lines': len(lines)}

    # ------------------------------------------------------------------
    # 建波次 / 波次行
    # ------------------------------------------------------------------
    def _insert_wave(self, wave_no: str, org_id: Any,
                     template: Dict[str, Any]) -> int:
        columns = ['wave_no', 'status', 'org_id', 'wave_template_id', 'created_at']
        values: List[Any] = [wave_no, 'draft', org_id, template.get('id'),
                             datetime.now().isoformat(timespec='seconds')]
        for tpl_field, wave_field in _SNAPSHOT_FIELDS:
            columns.append(wave_field)
            values.append(template.get(tpl_field))
        placeholders = ', '.join('?' for _ in columns)
        self.ds.execute(
            'INSERT INTO waves (%s) VALUES (%s)'
            % (', '.join(columns), placeholders), values)
        row = self.ds.query('SELECT id FROM waves WHERE wave_no = ?', [wave_no])
        if not row:
            raise InventoryError('WAVE_CREATE_FAILED', '波次创建失败',
                                 {'wave_no': wave_no})
        return int(row[0].get('id'))

    def _insert_wave_line(self, wave_id: int, line_no: int,
                          line: Dict[str, Any]) -> None:
        self.ds.execute(
            'INSERT INTO wave_lines (wave_id, line_no, demand_object_type, '
            'demand_object_id, demand_line_id, item_id, qty_requested, '
            'created_at) VALUES (?, ?, ?, ?, ?, ?, ?, datetime(\'now\'))',
            [wave_id, line_no, line.get('demand_object_type'),
             line.get('demand_object_id'), line.get('demand_line_id'),
             line.get('item_id'), line.get('qty_requested')])

    # ------------------------------------------------------------------
    # 选单 / 读取
    # ------------------------------------------------------------------
    @staticmethod
    def _selection_lines(template: Dict[str, Any]) -> List[Dict[str, Any]]:
        """解析 selection_rule_json 的显式 lines（自动查询需求表留后续）。"""
        raw = template.get('selection_rule_json')
        if raw is None or raw == '':
            return []
        rule = raw
        if isinstance(raw, str):
            try:
                rule = json.loads(raw)
            except (TypeError, ValueError):
                return []
        lines = rule.get('lines') if isinstance(rule, dict) else None
        return lines if isinstance(lines, list) else []

    def _load_template(self, template_id: Any) -> Optional[Dict[str, Any]]:
        try:
            rows = self.ds.query(
                'SELECT * FROM wave_templates WHERE id = ?', [template_id])
        except Exception:  # noqa: BLE001 - 表未建 / 精简夹具无此表
            return None
        return rows[0] if rows else None

    def _allocate_wave_no(self, template: Dict[str, Any]) -> str:
        """取号：声明 numbering 走门面，否则回落旧格式（模板号-日期-当日流水）。"""
        from meta.services.document_number_service import DocumentNumberService

        number, _via_facade = DocumentNumberService(self.ds).allocate_or_fallback(
            'wave', {'wave_no': None}, lambda: self._next_wave_no(template))
        return number

    def _next_wave_no(self, template: Dict[str, Any]) -> str:
        """旧格式回落：<模板号>-<yyyyMMdd>-<6 位当日流水>。

        [CAP-08] 原为秒级时间戳（并发建波次必撞号），改为按当日流水递增；
        时间维度由 waves.created_at 承载。
        """
        code = str(template.get('code') or 'WAVE').replace(' ', '_')
        prefix = '%s-%s-' % (code, datetime.now().strftime('%Y%m%d'))
        rows = self.ds.query(
            'SELECT wave_no FROM waves WHERE wave_no LIKE ? '
            'ORDER BY wave_no DESC LIMIT 1', [prefix + '%'])
        seq = 1
        if rows:
            tail = str(rows[0].get('wave_no') or '').rsplit('-', 1)[-1]
            try:
                seq = int(tail) + 1
            except ValueError:
                seq = 1
        return '%s%06d' % (prefix, seq)
