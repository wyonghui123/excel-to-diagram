# -*- coding: utf-8 -*-
"""设备装配 BOM（as-maintained）服务。

口径见 docs/specs/spec-equipment-bom-2026-12-20.md：
  · 唯一写入入口：register_baseline / replace_component / remove_component；
    通用 BO CUD 由 equipment_bom_guard_interceptor 拒绝（DIRECT_WRITE_FORBIDDEN）；
  · 设计侧结构口径：item_structures(item_id=equipment.item_id, usage='production',
    status='active', alternative_no=1, 日期窗) 恰 1 条；
  · 展开唯一实现：ItemStructureExplodeService.explode_item(include_lineage=True,
    include_optional_defaults=True)，禁止自行遍历 item_structure_lines；
  · 状态与有效期不变量：valid_to IS NULL ⇔ status='ACTIVE'；同设备同位置至多 1 条当前行；
  · 只读装配事实：不写 inventory_* / work_order_* 等其它域表。
"""

import logging
import sqlite3
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Dict, List, Optional

from meta.core.coercion import now_str, today_str
from meta.core.tenant_sql_guard import tenant_condition
from meta.services.item_structure_explode_service import (
    ItemStructureExplodeError,
    ItemStructureExplodeService,
)
from meta.services.uom_quantity_service import UomQuantityService

logger = logging.getLogger(__name__)

BO = 'equipment_bom_line'
TABLE = 'equipment_bom_lines'
EQUIPMENT_TABLE = 'equipment'
STRUCTURE_TABLE = 'item_structures'
LINE_TABLE = 'item_structure_lines'
ITEM_TABLE = 'items'
SERIAL_TABLE = 'serial_numbers'

#: 服务写入系统通道标记（守卫据此区分服务/通用 BO 通道）
SYSTEM_CHANNEL = 'equipment_bom_service'

DESIGN_USAGE = 'production'
DESIGN_STRUCTURE_STATUS = 'active'
DESIGN_ALTERNATIVE_NO = 1

ALLOWED_SOURCES = ('ITEM_STRUCTURE', 'MANUAL')
ALLOWED_STATUSES = ('ACTIVE', 'REPLACED', 'REMOVED')
RETIRED_STATUSES = ('RETIRED', 'SCRAPPED')

_QTY_STEP = Decimal('0.0001')
_QTY_TOL = Decimal('0.0001')
_FAR_FUTURE = '9999-12-31'
_DATE_WINDOW_DAYS = 365

_EXPLODE_ERROR_CODES = {
    'item_structure_not_found': 'STRUCTURE_NOT_FOUND',
    'item_structure_no_active_version': 'STRUCTURE_NOT_FOUND',
    'item_structure_version_ambiguous': 'STRUCTURE_AMBIGUOUS',
}


class EquipmentBomError(Exception):
    """设备装配 BOM 领域错误（code 参与动作回执与 API 状态映射）。"""

    def __init__(self, code: str, message: str, details: Optional[Dict[str, Any]] = None):
        super().__init__('{0}: {1}'.format(code, message))
        self.code = code
        self.message = message
        self.details = details or {}


# ---------------------------------------------------------------- 基础工具
def _is_blank(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    return False


def _dec(value: Any) -> Optional[Decimal]:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value).strip())
    except (InvalidOperation, ValueError, TypeError):
        return None


def _day_text(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = str(value).strip()
    if not text:
        return None
    return text[:10]


def _covers(as_of: str, valid_from: Any, valid_to: Any) -> bool:
    start = _day_text(valid_from)
    end = _day_text(valid_to) or _FAR_FUTURE
    if start and start > as_of:
        return False
    if end < as_of:
        return False
    return True


def _norm_date(value: Any, field: str) -> Optional[str]:
    """归一 YYYY-MM-DD；空返回 None；格式非法抛 VALIDATION_ERROR。"""
    if _is_blank(value):
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = str(value).strip()
    try:
        if len(text) != 10:
            raise ValueError('length')
        datetime.strptime(text, '%Y-%m-%d')
    except ValueError:
        raise EquipmentBomError(
            'VALIDATION_ERROR', '{0} 格式非法（应为 YYYY-MM-DD）: {1}'.format(field, value))
    return text


def _is_retired(equipment: Dict[str, Any]) -> bool:
    status = str(equipment.get('lifecycle_status') or '').strip().upper()
    return status in RETIRED_STATUSES


def _truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    return str(value).strip().lower() in ('1', 'true', 't', 'yes', 'y')


def parse_as_of(value: Any) -> str:
    """归一 as_of（空 = 今天；非法抛 VALIDATION_ERROR）；API 与服务共用一个口径。"""
    return _norm_date(value, 'as_of') or today_str()


class EquipmentBomService:
    """设备装配 BOM 写入 / 读取 / 设计 BOM 对账。"""

    def __init__(self, data_source=None):
        self._ds = data_source

    # ---------------------------------------------------------------- 基础
    @property
    def ds(self):
        if self._ds is None:
            from meta.core.datasource import get_data_source
            from meta.core.db_path import get_meta_db_path
            self._ds = get_data_source('sqlite', database=get_meta_db_path())
        return self._ds

    def _rows(self, sql: str, params: Optional[List[Any]] = None,
              table: Optional[str] = None, prefix: str = '') -> List[Dict[str, Any]]:
        params = list(params or [])
        if table:
            clause, extra = tenant_condition(table, self.ds, column_prefix=prefix)
            if clause:
                upper = sql.upper()
                order_idx = upper.rfind(' ORDER BY ')
                if order_idx != -1:
                    sql = sql[:order_idx] + ' AND ' + clause + sql[order_idx:]
                elif ' WHERE ' in upper:
                    sql = sql + ' AND ' + clause
                else:
                    sql = sql + ' WHERE ' + clause
                params.extend(extra)
        return self.ds.query(sql, params) or []

    def _one(self, sql: str, params: Optional[List[Any]] = None,
             table: Optional[str] = None) -> Optional[Dict[str, Any]]:
        rows = self._rows(sql, params, table=table)
        return rows[0] if rows else None

    def _required_id(self, value: Any, field: str) -> int:
        if _is_blank(value) or isinstance(value, bool):
            raise EquipmentBomError('VALIDATION_ERROR', '缺少 {0}'.format(field))
        try:
            number = int(str(value).strip())
        except (TypeError, ValueError):
            raise EquipmentBomError('VALIDATION_ERROR', '{0} 必须是整数'.format(field))
        if number <= 0:
            raise EquipmentBomError('VALIDATION_ERROR', '{0} 必须是正整数'.format(field))
        return number

    def _optional_id(self, value: Any, field: str) -> Optional[int]:
        if _is_blank(value):
            return None
        return self._required_id(value, field)

    def _required_text(self, value: Any, field: str) -> str:
        if _is_blank(value):
            raise EquipmentBomError('VALIDATION_ERROR', '缺少 {0}'.format(field))
        return str(value).strip()

    def _effective_date(self, value: Any) -> str:
        text = _norm_date(value, 'effective_at') or today_str()
        limit = (date.today() + timedelta(days=_DATE_WINDOW_DAYS)).isoformat()
        if text > limit:
            raise EquipmentBomError(
                'EFFECTIVE_DATE_TOO_FAR',
                '生效日期超过今天 +{0} 天：{1}'.format(_DATE_WINDOW_DAYS, text))
        return text

    def _as_of_date(self, value: Any) -> str:
        return parse_as_of(value)

    def _fetch_equipment(self, equipment_id: Any) -> Optional[Dict[str, Any]]:
        return self._one(
            "SELECT * FROM {0} WHERE id = ?".format(EQUIPMENT_TABLE),
            [equipment_id], table=EQUIPMENT_TABLE)

    def _require_equipment(self, equipment_id: Any, active: bool = True) -> Dict[str, Any]:
        equipment = self._fetch_equipment(equipment_id)
        if equipment is None:
            raise EquipmentBomError('EQUIPMENT_NOT_FOUND', '设备不存在：{0}'.format(equipment_id))
        if active and _is_retired(equipment):
            raise EquipmentBomError(
                'EQUIPMENT_NOT_ACTIVE',
                '设备已退役/报废（lifecycle_status={0}），不可维护装配行'.format(
                    equipment.get('lifecycle_status')))
        return equipment

    def _item_base_uom(self, item_id: Any) -> Optional[Any]:
        row = self._one(
            "SELECT base_uom FROM {0} WHERE id = ?".format(ITEM_TABLE),
            [item_id], table=ITEM_TABLE)
        return row.get('base_uom') if row else None

    def _current_rows(self, equipment_id: Any, position_no: Optional[str] = None
                      ) -> List[Dict[str, Any]]:
        sql = ("SELECT * FROM {0} WHERE equipment_id = ? AND valid_to IS NULL"
               .format(TABLE))
        params: List[Any] = [equipment_id]
        if not _is_blank(position_no):
            sql += " AND position_no = ?"
            params.append(str(position_no))
        sql += " ORDER BY position_no ASC, id ASC"
        return self._rows(sql, params, table=TABLE)

    def _current_row(self, equipment_id: Any, position_no: str) -> Dict[str, Any]:
        rows = self._current_rows(equipment_id, position_no)
        active = [r for r in rows if str(r.get('status') or '') == 'ACTIVE']
        if len(active) > 1 or len(rows) > 1:
            raise EquipmentBomError(
                'CURRENT_ROW_CONFLICT',
                '同设备同位置存在多条当前行：equipment_id={0} position_no={1}'.format(
                    equipment_id, position_no))
        if not active:
            raise EquipmentBomError(
                'POSITION_NOT_FOUND',
                '装配位无当前有效行：equipment_id={0} position_no={1}'.format(
                    equipment_id, position_no))
        return active[0]

    # ---------------------------------------------------------------- 设计结构
    def _resolve_design_structure(self, equipment: Dict[str, Any],
                                  structure_id: Any = None,
                                  as_of: Optional[str] = None) -> Dict[str, Any]:
        as_of = as_of or today_str()
        item_id = equipment.get('item_id')
        if _is_blank(item_id):
            raise EquipmentBomError('VALIDATION_ERROR', '设备未关联物料（item_id 为空）')
        if not _is_blank(structure_id):
            sid = self._required_id(structure_id, 'structure_id')
            row = self._one(
                "SELECT * FROM {0} WHERE id = ?".format(STRUCTURE_TABLE),
                [sid], table=STRUCTURE_TABLE)
            if (row is None
                    or str(row.get('item_id')) != str(item_id)
                    or str(row.get('usage') or '') != DESIGN_USAGE
                    or str(row.get('status') or '') != DESIGN_STRUCTURE_STATUS
                    or str(row.get('alternative_no') or '') != str(DESIGN_ALTERNATIVE_NO)
                    or not _covers(as_of, row.get('valid_from'), row.get('valid_to'))):
                raise EquipmentBomError(
                    'STRUCTURE_NOT_FOUND',
                    '设计结构不存在或不属于设备物料/无效：structure_id={0} as_of={1}'.format(
                        structure_id, as_of))
            return row
        rows = self._rows(
            "SELECT * FROM {0} WHERE item_id = ? AND usage = ? AND status = ? "
            "AND alternative_no = ?".format(STRUCTURE_TABLE),
            [item_id, DESIGN_USAGE, DESIGN_STRUCTURE_STATUS, DESIGN_ALTERNATIVE_NO],
            table=STRUCTURE_TABLE)
        matched = [r for r in rows if _covers(as_of, r.get('valid_from'), r.get('valid_to'))]
        if not matched:
            raise EquipmentBomError(
                'STRUCTURE_NOT_FOUND',
                '设备物料无生效的生产结构：item_id={0} as_of={1}'.format(item_id, as_of))
        if len(matched) > 1:
            raise EquipmentBomError(
                'STRUCTURE_AMBIGUOUS',
                '设备物料存在多条生效生产结构：item_id={0} as_of={1}'.format(item_id, as_of))
        return matched[0]

    def _explode_design(self, equipment: Dict[str, Any], structure_id: Any = None,
                        as_of: Optional[str] = None,
                        structure: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """设计侧唯一展开实现（baseline / diff / _validate_row 共用）。"""
        as_of = as_of or today_str()
        if structure is None:
            structure = self._resolve_design_structure(
                equipment, structure_id=structure_id, as_of=as_of)
        if _is_blank(equipment.get('item_id')):
            raise EquipmentBomError('VALIDATION_ERROR', '设备未关联物料（item_id 为空）')
        root_qty = equipment.get('quantity')
        if root_qty is None or _is_blank(root_qty) or _dec(root_qty) == 0:
            root_qty = 1
        try:
            result = ItemStructureExplodeService(self.ds).explode_item(
                equipment.get('item_id'), usage=DESIGN_USAGE,
                alternative_no=DESIGN_ALTERNATIVE_NO, qty=root_qty,
                as_of=as_of, include_lineage=True,
                include_optional_defaults=True)
        except ItemStructureExplodeError as error:
            code = _EXPLODE_ERROR_CODES.get(error.rule, 'STRUCTURE_LINE_INVALID')
            raise EquipmentBomError(code, str(error))
        resolved_id = result.get('structure_id')
        if resolved_id is not None and str(resolved_id) != str(structure.get('id')):
            raise EquipmentBomError(
                'STRUCTURE_AMBIGUOUS',
                '展开解析出的结构与基线结构不一致：{0} != {1}'.format(
                    resolved_id, structure.get('id')))
        lines = result.get('lines') or []
        if not lines:
            raise EquipmentBomError(
                'STRUCTURE_EMPTY',
                '设计结构无有效组件行：structure_id={0} as_of={1}'.format(
                    structure.get('id'), as_of))
        design_map: Dict[str, Dict[str, Any]] = {}
        for line in lines:
            line_no = line.get('line_no')
            line_id = line.get('structure_line_id', line.get('line_id'))
            position_no = ('' if line_no is None else str(line_no).strip())[:20]
            if not position_no or _is_blank(line_id):
                raise EquipmentBomError(
                    'STRUCTURE_LINE_INVALID',
                    '设计结构存在脏行（缺 line_no 或结构行 id）：structure_id={0}'.format(
                        structure.get('id')))
            if position_no in design_map:
                raise EquipmentBomError(
                    'STRUCTURE_LINE_INVALID',
                    '设计结构行号重复，无法映射装配位置：position_no={0}'.format(position_no))
            qty_dec = _dec(line.get('total_qty'))
            if qty_dec is None or qty_dec <= 0:
                raise EquipmentBomError(
                    'STRUCTURE_LINE_INVALID',
                    '设计结构行净需求非法：position_no={0} total_qty={1}'.format(
                        position_no, line.get('total_qty')))
            qty_dec = qty_dec.quantize(_QTY_STEP, rounding=ROUND_HALF_UP)
            if qty_dec <= 0:
                raise EquipmentBomError(
                    'STRUCTURE_LINE_INVALID',
                    '设计结构行净需求四舍五入后为 0：position_no={0}'.format(position_no))
            design_map[position_no] = {
                'position_no': position_no,
                'item_id': line.get('component_item_id'),
                'qty': float(qty_dec),
                'structure_line_id': line_id,
                'line_no': line_no,
            }
        return {
            'structure': structure,
            'structure_id': structure.get('id'),
            'structure_revision': structure.get('revision'),
            'design_map': design_map,
            'warnings': result.get('warnings') or [],
        }

    def _structure_belongs_to_equipment(self, equipment: Dict[str, Any],
                                        structure: Dict[str, Any],
                                        as_of: str) -> bool:
        """结构父项 == 设备物料；或结构父项是设备设计 BOM 经幻影件穿透可达的虚拟件。"""
        if str(structure.get('item_id')) == str(equipment.get('item_id')):
            return True
        return self._phantom_reaches_item(
            equipment.get('item_id'), structure.get('item_id'), as_of, set(), 0)

    def _phantom_reaches_item(self, root_item_id: Any, target_item_id: Any,
                              as_of: str, visited: set, depth: int) -> bool:
        if depth > 10:
            return False
        key = (str(root_item_id), str(target_item_id))
        if key in visited:
            return False
        visited.add(key)
        rows = self._rows(
            "SELECT * FROM {0} WHERE item_id = ? AND usage = ? AND status = ? "
            "AND alternative_no = ?".format(STRUCTURE_TABLE),
            [root_item_id, DESIGN_USAGE, DESIGN_STRUCTURE_STATUS, DESIGN_ALTERNATIVE_NO],
            table=STRUCTURE_TABLE)
        for row in rows:
            if not _covers(as_of, row.get('valid_from'), row.get('valid_to')):
                continue
            lines = self._rows(
                "SELECT component_item_id, phantom_flag FROM {0} WHERE structure_id = ?"
                .format(LINE_TABLE), [row.get('id')], table=LINE_TABLE)
            for line in lines:
                if not _truthy(line.get('phantom_flag')):
                    continue
                component = line.get('component_item_id')
                if str(component) == str(target_item_id):
                    return True
                if self._phantom_reaches_item(
                        component, target_item_id, as_of, visited, depth + 1):
                    return True
        return False

    # ---------------------------------------------------------------- 校验单一实现
    def _validate_row(self, row: Dict[str, Any],
                      equipment: Optional[Dict[str, Any]] = None,
                      structure: Optional[Dict[str, Any]] = None,
                      design_map: Optional[Dict[str, Dict[str, Any]]] = None,
                      ignore_line_id: Any = None,
                      reserved_serials: Optional[set] = None) -> None:
        """装配行全量校验（BR-01~BR-11）；baseline / replace / 守卫系统通道共用。"""
        if not isinstance(row, dict):
            raise EquipmentBomError('VALIDATION_ERROR', '装配行数据非法')
        equipment_id = self._required_id(row.get('equipment_id'), 'equipment_id')
        position_no = self._required_text(row.get('position_no'), 'position_no')
        if len(position_no) > 20:
            raise EquipmentBomError('VALIDATION_ERROR', 'position_no 超过 20 字符')
        item_id = self._required_id(row.get('item_id'), 'item_id')
        valid_from = _norm_date(row.get('valid_from'), 'valid_from')
        if valid_from is None:
            raise EquipmentBomError('VALIDATION_ERROR', '缺少 valid_from')
        valid_to = _norm_date(row.get('valid_to'), 'valid_to')

        status = str(row.get('status') or '').strip()
        if status not in ALLOWED_STATUSES:
            raise EquipmentBomError('VALIDATION_ERROR', 'status 非法：{0}'.format(status))
        if (valid_to is None) != (status == 'ACTIVE'):
            raise EquipmentBomError(
                'CURRENT_ROW_CONFLICT',
                '状态与失效日期不一致：仅 ACTIVE 行允许 valid_to 为空（status={0}, valid_to={1}）'
                .format(status, valid_to))
        if valid_to is not None and valid_to < valid_from:
            raise EquipmentBomError('VALIDATION_ERROR', 'valid_to 不得早于 valid_from')

        if equipment is None:
            equipment = self._fetch_equipment(equipment_id)
        if equipment is None:
            raise EquipmentBomError('EQUIPMENT_NOT_FOUND', '设备不存在：{0}'.format(equipment_id))
        if _is_retired(equipment):
            raise EquipmentBomError(
                'EQUIPMENT_NOT_ACTIVE',
                '设备已退役/报废（lifecycle_status={0}），不可维护装配行'.format(
                    equipment.get('lifecycle_status')))

        qty_dec = _dec(row.get('qty'))
        if qty_dec is None or qty_dec <= 0:
            raise EquipmentBomError('QTY_INVALID', '数量必须大于 0：{0}'.format(row.get('qty')))
        if qty_dec != qty_dec.quantize(_QTY_STEP):
            raise EquipmentBomError('QTY_INVALID', '数量精度最多 4 位小数：{0}'.format(row.get('qty')))

        item_row = self._one(
            "SELECT id, base_uom FROM {0} WHERE id = ?".format(ITEM_TABLE),
            [item_id], table=ITEM_TABLE)
        if item_row is None:
            raise EquipmentBomError('VALIDATION_ERROR', '组件物料不存在：{0}'.format(item_id))
        base_uom = item_row.get('base_uom')
        uom_id = self._optional_id(row.get('uom_id'), 'uom_id')
        if uom_id is not None:
            if _is_blank(base_uom):
                raise EquipmentBomError('UOM_INVALID', '物料未配置基本单位，不可指定换算单位')
            compatible = UomQuantityService(self.ds).is_compatible(item_id, uom_id, base_uom)
            if compatible is not True:
                raise EquipmentBomError(
                    'UOM_INVALID',
                    '单位与物料基本单位不可换算：item_id={0} uom_id={1} base_uom={2}'.format(
                        item_id, uom_id, base_uom))

        source = str(row.get('source') or '').strip()
        if source not in ALLOWED_SOURCES:
            raise EquipmentBomError('VALIDATION_ERROR', 'source 非法：{0}'.format(source))
        line_id = self._optional_id(
            row.get('source_structure_line_id'), 'source_structure_line_id')
        deviation_reason = row.get('deviation_reason')
        has_reason = not _is_blank(deviation_reason)

        if source == 'MANUAL':
            if line_id is not None:
                raise EquipmentBomError(
                    'SOURCE_LINE_FORBIDDEN', 'MANUAL 行不得引用设计结构行')
            if not has_reason:
                raise EquipmentBomError(
                    'DEVIATION_REASON_REQUIRED', 'MANUAL 行必须填写差异原因')
        else:
            if line_id is None:
                raise EquipmentBomError(
                    'SOURCE_LINE_REQUIRED', 'ITEM_STRUCTURE 行必须填写来源结构行')
            line = self._one(
                "SELECT * FROM {0} WHERE id = ?".format(LINE_TABLE),
                [line_id], table=LINE_TABLE)
            if line is None:
                raise EquipmentBomError(
                    'STRUCTURE_LINE_INVALID', '来源结构行不存在：{0}'.format(line_id))
            struct = self._one(
                "SELECT * FROM {0} WHERE id = ?".format(STRUCTURE_TABLE),
                [line.get('structure_id')], table=STRUCTURE_TABLE)
            if struct is None:
                raise EquipmentBomError(
                    'STRUCTURE_LINE_INVALID', '来源结构行所属结构不存在：{0}'.format(line_id))
            if not self._structure_belongs_to_equipment(equipment, struct, valid_from):
                raise EquipmentBomError(
                    'ITEM_NOT_IN_STRUCTURE', '结构行父项与设备物料不一致')
            if str(struct.get('usage') or '') != DESIGN_USAGE:
                raise EquipmentBomError(
                    'STRUCTURE_LINE_INVALID', '结构行不属于生产用途结构')
            if not _covers(valid_from, line.get('valid_from'), line.get('valid_to')):
                raise EquipmentBomError(
                    'STRUCTURE_LINE_INVALID', '结构行不在有效日期窗内：line_id={0}'.format(line_id))
            if str(line.get('component_item_id')) != str(item_id):
                raise EquipmentBomError(
                    'ITEM_NOT_IN_STRUCTURE',
                    '组件物料与结构行 component_item_id 不一致：{0} != {1}'.format(
                        item_id, line.get('component_item_id')))
            if not has_reason:
                if design_map is None:
                    design_map = self._explode_design(
                        equipment, None, as_of=valid_from)['design_map']
                design = design_map.get(position_no)
                if (design is None
                        or str(design.get('item_id')) != str(item_id)
                        or abs(_dec(design.get('qty')) - qty_dec) > _QTY_TOL):
                    raise EquipmentBomError(
                        'DEVIATION_REASON_REQUIRED',
                        'ITEM_STRUCTURE 行与设计净需求不一致时必须填写差异原因：position_no={0}'
                        .format(position_no))

        serial_number_id = self._optional_id(row.get('serial_number_id'), 'serial_number_id')
        if serial_number_id is not None:
            serial = self._one(
                "SELECT * FROM {0} WHERE id = ?".format(SERIAL_TABLE),
                [serial_number_id], table=SERIAL_TABLE)
            if serial is None:
                raise EquipmentBomError(
                    'SERIAL_NOT_FOUND', '序列号不存在：{0}'.format(serial_number_id))
            if (not _is_blank(serial.get('item_id'))
                    and str(serial.get('item_id')) != str(item_id)):
                raise EquipmentBomError(
                    'SERIAL_ITEM_MISMATCH',
                    '序列号与组件物料不一致：serial_number_id={0}'.format(serial_number_id))
            if reserved_serials is not None:
                key = str(serial_number_id)
                if key in reserved_serials:
                    raise EquipmentBomError(
                        'SERIAL_ALREADY_ACTIVE',
                        '序列号在同批基线中重复：{0}'.format(serial_number_id))
                reserved_serials.add(key)
            sql = ("SELECT id FROM {0} WHERE serial_number_id = ? AND valid_to IS NULL"
                   .format(TABLE))
            params: List[Any] = [serial_number_id]
            if not _is_blank(ignore_line_id):
                sql += " AND id != ?"
                params.append(ignore_line_id)
            if self._rows(sql, params, table=TABLE):
                raise EquipmentBomError(
                    'SERIAL_ALREADY_ACTIVE',
                    '序列号已有当前装配行：{0}'.format(serial_number_id))

        if valid_to is None:
            sql = ("SELECT id FROM {0} WHERE equipment_id = ? AND position_no = ? "
                   "AND valid_to IS NULL".format(TABLE))
            params = [equipment_id, position_no]
            if not _is_blank(ignore_line_id):
                sql += " AND id != ?"
                params.append(ignore_line_id)
            if self._rows(sql, params, table=TABLE):
                raise EquipmentBomError(
                    'CURRENT_ROW_CONFLICT',
                    '同设备同装配位置已存在当前有效行：position_no={0}'.format(position_no))

    # ---------------------------------------------------------------- 首次基线
    def register_baseline(self, equipment_id: Any, structure_id: Any = None,
                          deviations: Optional[List[Dict[str, Any]]] = None,
                          effective_at: Any = None, actor: Optional[str] = None,
                          strict: bool = False) -> Dict[str, Any]:
        equipment_id = self._required_id(equipment_id, 'equipment_id')
        effective_at = self._effective_date(effective_at)
        equipment = self._require_equipment(equipment_id, active=True)
        if _is_blank(equipment.get('item_id')):
            raise EquipmentBomError('VALIDATION_ERROR', '设备未关联物料（item_id 为空）')
        structure = self._resolve_design_structure(
            equipment, structure_id=structure_id, as_of=effective_at)
        current_rows = self._current_rows(equipment_id)
        if current_rows:
            if strict:
                raise EquipmentBomError(
                    'ALREADY_INITIALIZED',
                    '设备已存在装配基线（{0} 行）'.format(len(current_rows)))
            return {
                'idempotent': True,
                'created': 0,
                'existing': current_rows,
                'structure_id': structure.get('id'),
                'structure_revision': structure.get('revision'),
            }
        exploded = self._explode_design(
            equipment, structure_id=structure_id, as_of=effective_at, structure=structure)
        design_map = exploded['design_map']
        base_rows: List[Dict[str, Any]] = []
        for position_no in sorted(design_map.keys()):
            design = design_map[position_no]
            base_rows.append({
                'equipment_id': equipment_id,
                'position_no': position_no,
                'item_id': design['item_id'],
                'qty': design['qty'],
                'uom_id': self._item_base_uom(design['item_id']),
                'serial_number_id': None,
                'valid_from': effective_at,
                'valid_to': None,
                'source': 'ITEM_STRUCTURE',
                'source_structure_line_id': design['structure_line_id'],
                'deviation_reason': None,
                'status': 'ACTIVE',
                'note': None,
            })
        rows = self._apply_deviations(base_rows, deviations)
        reserved_serials: set = set()
        for row in rows:
            self._validate_row(
                row, equipment=equipment, structure=structure,
                design_map=design_map, reserved_serials=reserved_serials)
        created_rows: List[Dict[str, Any]] = []
        try:
            with self.ds.transaction():
                for row in rows:
                    payload = dict(row)
                    payload['created_at'] = now_str()
                    if actor:
                        payload['created_by'] = actor
                        payload['updated_by'] = actor
                    new_id = self.ds.insert(TABLE, payload)
                    created_rows.append({
                        'id': new_id,
                        'position_no': row['position_no'],
                        'item_id': row['item_id'],
                        'qty': row['qty'],
                        'source': row['source'],
                        'source_structure_line_id': row['source_structure_line_id'],
                        'valid_from': row['valid_from'],
                        'status': row['status'],
                        'deviation_reason': row['deviation_reason'],
                    })
        except sqlite3.IntegrityError as error:
            raise EquipmentBomError(
                'POSITION_CONFLICT', '装配位唯一键冲突（uk_bom_pos）：{0}'.format(error))
        return {
            'idempotent': False,
            'created': len(created_rows),
            'structure_id': structure.get('id'),
            'structure_revision': structure.get('revision'),
            'rows': created_rows,
        }

    def _apply_deviations(self, base_rows: List[Dict[str, Any]],
                          deviations: Any) -> List[Dict[str, Any]]:
        if deviations is None:
            return base_rows
        if not isinstance(deviations, (list, tuple)):
            raise EquipmentBomError('VALIDATION_ERROR', 'deviations 必须为数组')
        by_pos: Dict[str, Dict[str, Any]] = {
            str(row['position_no']): row for row in base_rows}
        by_line: Dict[str, Dict[str, Any]] = {}
        for row in base_rows:
            line_id = row.get('source_structure_line_id')
            if not _is_blank(line_id):
                by_line[str(line_id)] = row
        for index, dev in enumerate(deviations):
            if not isinstance(dev, dict):
                raise EquipmentBomError(
                    'VALIDATION_ERROR', 'deviations[{0}] 必须为对象'.format(index))
            target = None
            if not _is_blank(dev.get('position_no')):
                target = by_pos.get(str(dev.get('position_no')).strip())
            elif not _is_blank(dev.get('structure_line_id')):
                target = by_line.get(str(dev.get('structure_line_id')).strip())
            if target is None:
                raise EquipmentBomError(
                    'POSITION_NOT_FOUND',
                    '偏差目标未命中基线行：deviations[{0}]'.format(index))
            if 'item_id' in dev:
                new_item = self._required_id(dev.get('item_id'), 'deviations.item_id')
                if str(new_item) != str(target['item_id']):
                    was_manual = target.get('source') == 'MANUAL'
                    target['source'] = 'MANUAL'
                    target['source_structure_line_id'] = None
                    if not was_manual and 'uom_id' not in dev:
                        target['uom_id'] = self._item_base_uom(new_item)
                target['item_id'] = new_item
            if 'qty' in dev:
                target['qty'] = dev.get('qty')
            if 'uom_id' in dev:
                target['uom_id'] = self._optional_id(dev.get('uom_id'), 'deviations.uom_id')
            if 'serial_number_id' in dev:
                target['serial_number_id'] = self._optional_id(
                    dev.get('serial_number_id'), 'deviations.serial_number_id')
            if 'deviation_reason' in dev:
                target['deviation_reason'] = dev.get('deviation_reason')
        return base_rows

    # ---------------------------------------------------------------- 换件
    def _same_content(self, existing: Dict[str, Any], candidate: Dict[str, Any]) -> bool:
        if str(existing.get('item_id')) != str(candidate.get('item_id')):
            return False
        old_qty, new_qty = _dec(existing.get('qty')), _dec(candidate.get('qty'))
        if old_qty is None or new_qty is None or abs(old_qty - new_qty) > _QTY_TOL:
            return False
        for key in ('uom_id', 'serial_number_id', 'source_structure_line_id'):
            a, b = existing.get(key), candidate.get(key)
            if ('' if _is_blank(a) else str(a)) != ('' if _is_blank(b) else str(b)):
                return False
        if str(existing.get('source') or '') != str(candidate.get('source') or ''):
            return False
        if (str(existing.get('deviation_reason') or '').strip()
                != str(candidate.get('deviation_reason') or '').strip()):
            return False
        return True

    def replace_component(self, equipment_id: Any, position_no: Any, item_id: Any,
                          qty: Any = None, uom_id: Any = None,
                          serial_number_id: Any = None, source: Any = None,
                          source_structure_line_id: Any = None,
                          deviation_reason: Any = None, effective_at: Any = None,
                          actor: Optional[str] = None) -> Dict[str, Any]:
        equipment_id = self._required_id(equipment_id, 'equipment_id')
        position_no = self._required_text(position_no, 'position_no')
        item_id = self._required_id(item_id, 'item_id')
        effective_at = self._effective_date(effective_at)
        equipment = self._require_equipment(equipment_id, active=True)
        old = self._current_row(equipment_id, position_no)
        old_valid_from = _day_text(old.get('valid_from'))
        if old_valid_from and effective_at < old_valid_from:
            raise EquipmentBomError(
                'EFFECTIVE_DATE_BEFORE_CURRENT',
                '生效日期早于当前行生效日期：{0} < {1}'.format(effective_at, old_valid_from))
        if qty is None:
            qty = old.get('qty')
        if qty is None:
            qty = 1
        if _is_blank(uom_id):
            if str(old.get('item_id')) == str(item_id):
                uom_id = old.get('uom_id')
            else:
                uom_id = None
        uom_id = self._optional_id(uom_id, 'uom_id')
        if uom_id is None:
            uom_id = self._item_base_uom(item_id)
        line_id = self._optional_id(source_structure_line_id, 'source_structure_line_id')
        if _is_blank(source):
            source = 'ITEM_STRUCTURE' if line_id is not None else 'MANUAL'
        source = str(source).strip()
        serial_number_id = self._optional_id(serial_number_id, 'serial_number_id')
        position = str(old.get('position_no') or position_no)
        candidate = {
            'equipment_id': equipment_id,
            'position_no': position,
            'item_id': item_id,
            'qty': qty,
            'uom_id': uom_id,
            'serial_number_id': serial_number_id,
            'valid_from': effective_at,
            'valid_to': None,
            'source': source,
            'source_structure_line_id': line_id,
            'deviation_reason': deviation_reason,
            'status': 'ACTIVE',
            'note': None,
        }
        # 幂等 / 同日冲突
        same_day = self._rows(
            "SELECT * FROM {0} WHERE equipment_id = ? AND position_no = ? AND valid_from = ?"
            .format(TABLE), [equipment_id, position, effective_at], table=TABLE)
        active_same = [r for r in same_day
                       if str(r.get('status') or '') == 'ACTIVE' and r.get('valid_to') is None]
        if active_same:
            existing = active_same[0]
            if self._same_content(existing, candidate):
                prev = self._one(
                    "SELECT id FROM {0} WHERE equipment_id = ? AND position_no = ? "
                    "AND valid_to = ? AND status = 'REPLACED' ORDER BY id DESC".format(TABLE),
                    [equipment_id, position, effective_at], table=TABLE)
                return {
                    'idempotent': True,
                    'replaced_line_id': prev.get('id') if prev else None,
                    'new_line_id': existing.get('id'),
                    'position_no': position,
                    'effective_at': effective_at,
                    'source': existing.get('source'),
                    'deviation_reason': existing.get('deviation_reason'),
                }
            raise EquipmentBomError(
                'POSITION_CONFLICT',
                '同位置同日已存在内容不同的生效行：position_no={0} valid_from={1}'.format(
                    position, effective_at))
        if same_day:
            raise EquipmentBomError(
                'POSITION_CONFLICT',
                '同位置同日历史行已占用唯一键：position_no={0} valid_from={1}'.format(
                    position, effective_at))
        self._validate_row(candidate, equipment=equipment, ignore_line_id=old.get('id'))
        update_payload: Dict[str, Any] = {
            'valid_to': effective_at,
            'status': 'REPLACED',
        }
        if actor:
            update_payload['updated_by'] = actor
        insert_payload = dict(candidate)
        insert_payload['created_at'] = now_str()
        if actor:
            insert_payload['created_by'] = actor
            insert_payload['updated_by'] = actor
        try:
            with self.ds.transaction():
                self.ds.update(TABLE, old.get('id'), update_payload)
                new_id = self.ds.insert(TABLE, insert_payload)
        except sqlite3.IntegrityError as error:
            raise EquipmentBomError(
                'POSITION_CONFLICT', '装配位唯一键冲突（uk_bom_pos）：{0}'.format(error))
        return {
            'idempotent': False,
            'replaced_line_id': old.get('id'),
            'new_line_id': new_id,
            'position_no': position,
            'effective_at': effective_at,
            'source': candidate['source'],
            'deviation_reason': candidate['deviation_reason'],
        }

    # ---------------------------------------------------------------- 拆除
    def remove_component(self, equipment_id: Any, position_no: Any,
                         effective_at: Any = None, reason: Any = None,
                         actor: Optional[str] = None) -> Dict[str, Any]:
        equipment_id = self._required_id(equipment_id, 'equipment_id')
        position_no = self._required_text(position_no, 'position_no')
        effective_at = self._effective_date(effective_at)
        self._require_equipment(equipment_id, active=True)
        old = self._current_row(equipment_id, position_no)
        old_valid_from = _day_text(old.get('valid_from'))
        if old_valid_from and effective_at < old_valid_from:
            raise EquipmentBomError(
                'EFFECTIVE_DATE_BEFORE_CURRENT',
                '生效日期早于当前行生效日期：{0} < {1}'.format(effective_at, old_valid_from))
        payload: Dict[str, Any] = {
            'valid_to': effective_at,
            'status': 'REMOVED',
        }
        if not _is_blank(reason):
            note = '拆除原因：{0}'.format(str(reason).strip())
            if not _is_blank(old.get('note')):
                note = note + '\n' + str(old.get('note'))
            payload['note'] = note
        if actor:
            payload['updated_by'] = actor
        with self.ds.transaction():
            self.ds.update(TABLE, old.get('id'), payload)
        return {
            'line_id': old.get('id'),
            'position_no': old.get('position_no') or position_no,
            'effective_at': effective_at,
            'status': 'REMOVED',
        }

    # ---------------------------------------------------------------- 只读
    def get_valid_rows(self, equipment_id: Any, as_of: Any = None) -> List[Dict[str, Any]]:
        equipment_id = self._required_id(equipment_id, 'equipment_id')
        as_of = self._as_of_date(as_of)
        self._require_equipment(equipment_id, active=False)
        rows = self._rows(
            "SELECT * FROM {0} WHERE equipment_id = ? AND valid_from <= ? "
            "AND (valid_to IS NULL OR valid_to >= ?) "
            "ORDER BY position_no ASC, valid_from ASC, id ASC".format(TABLE),
            [equipment_id, as_of, as_of], table=TABLE)
        for row in rows:
            row['is_current'] = row.get('valid_to') is None
        return rows

    def list_history(self, equipment_id: Any, position_no: Any = None
                     ) -> List[Dict[str, Any]]:
        equipment_id = self._required_id(equipment_id, 'equipment_id')
        self._require_equipment(equipment_id, active=False)
        sql = "SELECT * FROM {0} WHERE equipment_id = ?".format(TABLE)
        params: List[Any] = [equipment_id]
        if not _is_blank(position_no):
            sql += " AND position_no = ?"
            params.append(str(position_no).strip())
        sql += " ORDER BY position_no ASC, valid_from ASC, id ASC"
        rows = self._rows(sql, params, table=TABLE)
        for row in rows:
            row['is_current'] = row.get('valid_to') is None
        return rows

    def structure_info(self, equipment_id: Any, as_of: Any = None) -> Dict[str, Any]:
        """尽力解析设计结构头（供只读 API 输出 structure_id/revision；失败返回空）。"""
        equipment = self._fetch_equipment(equipment_id)
        if equipment is None or _is_blank(equipment.get('item_id')):
            return {'structure_id': None, 'structure_revision': None}
        try:
            structure = self._resolve_design_structure(
                equipment, structure_id=None, as_of=self._as_of_date(as_of))
        except EquipmentBomError:
            return {'structure_id': None, 'structure_revision': None}
        return {'structure_id': structure.get('id'),
                'structure_revision': structure.get('revision')}

    def diff_design_bom(self, equipment_id: Any, structure_id: Any = None,
                        as_of: Any = None) -> Dict[str, Any]:
        equipment_id = self._required_id(equipment_id, 'equipment_id')
        as_of = self._as_of_date(as_of)
        equipment = self._require_equipment(equipment_id, active=False)
        if _is_blank(equipment.get('item_id')):
            raise EquipmentBomError('VALIDATION_ERROR', '设备未关联物料（item_id 为空）')
        exploded = self._explode_design(
            equipment, structure_id=structure_id, as_of=as_of)
        design_map = exploded['design_map']
        valid_rows = self.get_valid_rows(equipment_id, as_of=as_of)
        asset_map: Dict[str, Dict[str, Any]] = {}
        for row in valid_rows:
            if not row.get('is_current'):
                continue
            pos = str(row.get('position_no'))
            if pos in asset_map:
                raise EquipmentBomError(
                    'CURRENT_ROW_CONFLICT',
                    '同设备同位置存在多条当前行：position_no={0}'.format(pos))
            asset_map[pos] = row
        summary = {
            'ok': 0,
            'item_diff': 0,
            'qty_diff': 0,
            'missing_in_asset': 0,
            'extra_in_asset': 0,
            'deviation_rows': 0,
        }
        rows: List[Dict[str, Any]] = []
        for pos in sorted(set(design_map.keys()) | set(asset_map.keys())):
            design = design_map.get(pos)
            asset = asset_map.get(pos)
            if design is not None and asset is not None:
                if str(design.get('item_id')) != str(asset.get('item_id')):
                    diff = 'ITEM_DIFF'
                else:
                    design_qty = _dec(design.get('qty')) or Decimal('0')
                    asset_qty = _dec(asset.get('qty')) or Decimal('0')
                    diff = 'QTY_DIFF' if abs(design_qty - asset_qty) > _QTY_TOL else 'OK'
            elif design is not None:
                diff = 'MISSING_IN_ASSET'
            else:
                diff = 'EXTRA_IN_ASSET'
            summary[diff.lower()] += 1
            reason = asset.get('deviation_reason') if asset else None
            if not _is_blank(reason):
                summary['deviation_rows'] += 1
            rows.append({
                'position_no': pos,
                'design': ({
                    'item_id': design.get('item_id'),
                    'qty': design.get('qty'),
                    'structure_line_id': design.get('structure_line_id'),
                    'line_no': design.get('line_no'),
                } if design is not None else None),
                'asset': ({
                    'id': asset.get('id'),
                    'item_id': asset.get('item_id'),
                    'qty': asset.get('qty'),
                    'uom_id': asset.get('uom_id'),
                    'serial_number_id': asset.get('serial_number_id'),
                    'valid_from': asset.get('valid_from'),
                    'valid_to': asset.get('valid_to'),
                    'source': asset.get('source'),
                    'source_structure_line_id': asset.get('source_structure_line_id'),
                    'status': asset.get('status'),
                    'deviation_reason': reason,
                } if asset is not None else None),
                'diff': diff,
                'deviation_reason': reason,
            })
        return {
            'equipment_id': equipment_id,
            'as_of': as_of,
            'structure_id': exploded['structure_id'],
            'structure_revision': exploded['structure_revision'],
            'summary': summary,
            'rows': rows,
        }
