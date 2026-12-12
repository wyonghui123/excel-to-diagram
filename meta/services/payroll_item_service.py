# -*- coding: utf-8 -*-
"""工资项字典服务（只读）。

职责:
  · 提供工资项字典（payroll_items）的只读查询：内部项编码集合 / 金额口径
    calc_type / 计量单位枚举；
  · 供 attendance_payroll_export_service 收敛原模块常量（§3.1）：
    ITEM_CODES / UNITS / FIXED_AMOUNT_ITEMS / COMPUTED_WITH_AMOUNT_ITEMS。

单一事实:
  · 唯一可写源 = payroll_items（迁移 v537 播种全部考勤来源项），本模块不写库；
  · 兼容回退 = 旧库未执行 v537（表不存在或字典为空）时回退到 _LEGACY_CALC_TYPES，
    与历史三类金额规则逐一对应；有字典时禁止回退（字典缺失项即非法项）。

# ALLOW_RAW_SQL: 字典只读查询，SQL 均带 tenant_id；无写操作。
"""

import sqlite3
from typing import Any, Dict

TABLE = 'payroll_items'
ENUM_VALUE_TABLE = 'enum_values'
UNIT_ENUM_TYPE = 'payroll_line_unit'

CALC_FIXED = 'FIXED'
CALC_INPUT = 'INPUT'
CALC_COMPUTED = 'COMPUTED'
CALC_TYPES = frozenset((CALC_FIXED, CALC_INPUT, CALC_COMPUTED))

#: 兼容回退：旧库未执行 v537 时的内部项编码 → 金额口径（与历史常量等价）
_LEGACY_CALC_TYPES = {
    'ATT_WORK_MINUTES': CALC_INPUT,
    'ATT_OT_WEEKDAY': CALC_INPUT,
    'ATT_OT_REST_DAY': CALC_INPUT,
    'ATT_OT_HOLIDAY': CALC_INPUT,
    'ATT_NIGHT_SHIFT_ALLOWANCE': CALC_FIXED,
    'ATT_SHIFT_ALLOWANCE': CALC_FIXED,
    'ATT_FULL_ATTENDANCE': CALC_FIXED,
    'LEAVE_PAID_DAYS': CALC_INPUT,
    'LEAVE_UNPAID_DAYS': CALC_INPUT,
    'LATE_DEDUCTION': CALC_FIXED,
    'ATT_PIECE_RATE_AMOUNT': CALC_COMPUTED,
    'ATT_PIECE_RATE_RETRO': CALC_COMPUTED,
    'ATT_PIECE_OT_PREMIUM': CALC_COMPUTED,
}

_LEGACY_UNITS = ('MINUTE', 'HOUR', 'DAY', 'AMOUNT', 'PIECE')


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    try:
        return bool(conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
        ).fetchone())
    except sqlite3.Error:
        return False


def load_item_rules(conn: sqlite3.Connection, tenant_id: int) -> Dict[str, Any]:
    """读取租户工资项字典。

    Returns:
        {'source_codes': set[str], 'calc_types': dict[str, str]}
        字典表不存在或为空时返回兼容回退（与历史常量等价）。
    """
    rows = []
    if _has_table(conn, TABLE):
        try:
            rows = conn.execute(
                "SELECT source_item_code, calc_type FROM payroll_items "
                "WHERE tenant_id = ? AND status = 'ACTIVE' "
                "  AND source_item_code IS NOT NULL",
                (tenant_id,),
            ).fetchall()
        except sqlite3.Error:
            rows = []
    if not rows:
        return {
            'source_codes': set(_LEGACY_CALC_TYPES),
            'calc_types': dict(_LEGACY_CALC_TYPES),
        }
    return {
        'source_codes': {row[0] for row in rows},
        'calc_types': {row[0]: row[1] for row in rows},
    }


def load_unit_codes(conn: sqlite3.Connection) -> tuple:
    """读取计量单位枚举值（payroll_line_unit，按 sort_order 升序）。

    枚举缺失时回退到历史 UNITS 集合。
    """
    if _has_table(conn, ENUM_VALUE_TABLE):
        try:
            rows = conn.execute(
                "SELECT code FROM enum_values "
                "WHERE enum_type_id = ? AND is_active = 1 ORDER BY sort_order",
                (UNIT_ENUM_TYPE,),
            ).fetchall()
        except sqlite3.Error:
            rows = []
        if rows:
            return tuple(row[0] for row in rows)
    return _LEGACY_UNITS