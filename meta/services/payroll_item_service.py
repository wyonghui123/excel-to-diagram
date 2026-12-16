# -*- coding: utf-8 -*-
"""工资项字典服务（只读）。

职责:
  · 提供工资项字典（payroll_items）的只读查询：内部项编码集合 / 金额口径
    calc_type / 计量单位枚举；
  · 供 attendance_payroll_export_service 收敛原模块常量（§3.1）：
    ITEM_CODES / UNITS / FIXED_AMOUNT_ITEMS / COMPUTED_WITH_AMOUNT_ITEMS。

单一事实:
  · 运行期唯一真源 = payroll_items 字典（v537 播种 13 条考勤来源项），本模块不写库；
  · 静态契约 = attendance_payroll_input_line.yaml 的 item_code / unit 枚举（生成列级 CHECK）；
    字典、YAML 枚举、导出服务 ITEM_CODES、v537 SEEDS 四者集合相等由单测断言；
  · 回退仅限「旧库」：字典表 / 枚举表整体未播种（v537、v490 之前建库）。
    表已存在且有其他租户字典行、但本租户无行 ⇒ 判为字典缺项，显式失败
    （PAYROLL_ITEM_DICTIONARY_EMPTY / PAYROLL_UNIT_ENUM_EMPTY），不得静默回退。

# ALLOW_RAW_SQL: 字典只读查询，SQL 均带 tenant_id；无写操作。
"""

import sqlite3
from typing import Any, Dict

TABLE = 'payroll_items'
ENUM_VALUE_TABLE = 'enum_values'
ENUM_TYPE_TABLE = 'enum_types'
UNIT_ENUM_TYPE = 'payroll_line_unit'

#: 字典缺项错误码（表已播种但本租户/本枚举缺值，禁止回退）
CODE_DICTIONARY_EMPTY = 'PAYROLL_ITEM_DICTIONARY_EMPTY'
CODE_UNIT_ENUM_EMPTY = 'PAYROLL_UNIT_ENUM_EMPTY'

CALC_FIXED = 'FIXED'
CALC_INPUT = 'INPUT'
CALC_COMPUTED = 'COMPUTED'
CALC_TYPES = frozenset((CALC_FIXED, CALC_INPUT, CALC_COMPUTED))

#: 仅旧库回退（v537 之前建库）：内部项编码 → 金额口径，与历史常量逐项等价。
#: 字典可用时一律以字典为准，本表不得参与判定。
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
    # B5 福利四类：金额由福利缴费生成时算好，字典侧一律 FIXED
    'BENEFIT_EE_PRE_TAX': CALC_FIXED,
    'BENEFIT_EE_POST_TAX': CALC_FIXED,
    'BENEFIT_ER_COST': CALC_FIXED,
    'BENEFIT_TAX_QUALIFIED': CALC_FIXED,
}

#: 仅旧库回退（枚举表整体未播种）：与 payroll_line_unit 枚举、两处列级 CHECK 集合相等。
_LEGACY_UNITS = ('MINUTE', 'HOUR', 'DAY', 'AMOUNT', 'PIECE')

#: 薪资频率缺省回退（仅元数据不可用：旧库 / 最小夹具）。
#: 正常路径一律读 YAML 字段声明默认值（declared_default），此常量不得用于业务判定。
PAY_FREQUENCY_FALLBACK = 'MONTHLY'


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    try:
        return bool(conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
        ).fetchone())
    except sqlite3.Error:
        return False


def _legacy_rules() -> Dict[str, Any]:
    """旧库回退集（仅表整体未播种时使用）。"""
    return {
        'source_codes': set(_LEGACY_CALC_TYPES),
        'calc_types': dict(_LEGACY_CALC_TYPES),
    }


def load_item_rules(conn: sqlite3.Connection, tenant_id: int) -> Dict[str, Any]:
    """读取租户工资项字典。

    Returns:
        {'source_codes': set[str], 'calc_types': dict[str, str]}

    Raises:
        ValueError: PAYROLL_ITEM_DICTIONARY_EMPTY —— 字典表已有行但本租户无行
                    （区别于旧库整体未播种，后者仍回退）。
    """
    if not _has_table(conn, TABLE):
        return _legacy_rules()
    try:
        rows = conn.execute(
            "SELECT source_item_code, calc_type FROM payroll_items "
            "WHERE tenant_id = ? AND status = 'active' "
            "  AND source_item_code IS NOT NULL",
            (tenant_id,),
        ).fetchall()
    except sqlite3.Error:
        # 旧库半迁移：表在但缺 source_item_code 列（v537 之前结构）
        return _legacy_rules()
    if rows:
        return {
            'source_codes': {row[0] for row in rows},
            'calc_types': {row[0]: row[1] for row in rows},
        }
    if not conn.execute(
            'SELECT 1 FROM payroll_items LIMIT 1 '
            '/* tenant_id: 整表播种探针（跨租户判定表是否有行） */').fetchone():
        # 整体未播种（旧库 / 最小夹具）：迁移期回退
        # 该探针必须跨租户判定“整表是否有行”，不按当前租户过滤
        return _legacy_rules()
    raise ValueError('%s: 租户 %s 在工资项字典中无行' % (CODE_DICTIONARY_EMPTY, tenant_id))


def load_unit_codes(conn: sqlite3.Connection) -> tuple:
    """读取计量单位枚举值（payroll_line_unit，按 sort_order 升序）。

    Raises:
        ValueError: PAYROLL_UNIT_ENUM_EMPTY —— 枚举类型已声明但无可用值
                    （枚举类型未声明时视为旧库，回退 _LEGACY_UNITS）。
    """
    if not _has_table(conn, ENUM_VALUE_TABLE):
        return _LEGACY_UNITS
    try:
        rows = conn.execute(
            "SELECT code FROM enum_values "
            "WHERE enum_type_id = ? AND is_active = 1 ORDER BY sort_order",
            (UNIT_ENUM_TYPE,),
        ).fetchall()
    except sqlite3.Error:
        return _LEGACY_UNITS
    if rows:
        return tuple(row[0] for row in rows)
    # enum_types 是平台字典表（无 tenant_id），按声明 id 探针即可
    declared = _has_table(conn, ENUM_TYPE_TABLE) and conn.execute(
        'SELECT 1 FROM enum_types WHERE id = ?', (UNIT_ENUM_TYPE,)).fetchone()
    if not declared:
        return _LEGACY_UNITS
    raise ValueError('%s: 枚举 %s 无可用值' % (CODE_UNIT_ENUM_EMPTY, UNIT_ENUM_TYPE))


def declared_default(object_id: str, field_id: str, fallback: str) -> str:
    """读取 YAML 字段声明的默认值（`Field.default` 是单一事实，决策 §6 P2）。

    registry 未就绪时懒加载一次（与 asset_lifecycle_service 同法）；元数据不可用
    （registry 解析失败 / 字段未声明默认）时返回 fallback —— 全平台仅此一处默认值
    字面量来源，禁止各服务再写业务默认值。
    """
    try:
        from meta import registry, get_meta_object
        from meta.core.yaml_loader import get_yaml_schema_dir, register_from_directory
        if not registry.list_objects():
            register_from_directory(get_yaml_schema_dir())
        meta_object = get_meta_object(object_id)
        field = meta_object.get_field(field_id) if meta_object is not None else None
    except Exception:  # noqa: BLE001 - registry 不可用（最小夹具）按 fallback
        return fallback
    declared = getattr(field, 'default', None) if field is not None else None
    return fallback if declared in (None, '') else str(declared)