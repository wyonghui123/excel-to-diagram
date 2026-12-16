# -*- coding: utf-8 -*-
"""库位用途（stocking_type）策略 —— P1-a 五项同批的唯一读入口。

依据:
  docs/specs/research-mto-fulfillment-fusion-2026-12-11.md §4.5.5

口径（五件事同批，缺一不可）:
  ① 枚举 7 值            → location.yaml / 本文件 STOCKING_TYPES
  ② 段×用途允许矩阵      → stock_segment_stocking_policies（元数据种子）
  ③ 过账前置校验          → StockSegmentService.assert_stocking_allowed
  ④ 盘点范围过滤          → count_scope_clause（默认排除 transit）
  ⑤ 可用量/ATP 用途过滤   → pickable_location_sql（仅 standard / line_side）

fail-open 约定: 缺表 / 缺列 / 缺策略行一律放行。升级期旧库没有
`locations.stocking_type` 与矩阵表，若 fail-closed 会让全部库存过账停摆。
矩阵本身是配置数据（不是代码常量）；本模块只读，不复制 42 行种子。
"""

from typing import Any, Dict, Optional, Tuple

from meta.core.tenant_sql_guard import tenant_condition, tenant_scoped_query

STOCKING_STANDARD = 'standard'
STOCKING_TRANSIT = 'transit'
STOCKING_QC_HOLD = 'qc_hold'
STOCKING_RECEIVING = 'receiving'
STOCKING_LINE_SIDE = 'line_side'
STOCKING_SERVICE_VAN = 'service_van'
STOCKING_RETURNS = 'returns'

STOCKING_TYPES = (
    STOCKING_STANDARD,
    STOCKING_TRANSIT,
    STOCKING_QC_HOLD,
    STOCKING_RECEIVING,
    STOCKING_LINE_SIDE,
    STOCKING_SERVICE_VAN,
    STOCKING_RETURNS,
)

DEFAULT_STOCKING_TYPE = STOCKING_STANDARD

#: 可用量 / ATP 默认只统计这两类用途（其余视为不可拣）
PICKABLE_STOCKING_TYPES = (STOCKING_STANDARD, STOCKING_LINE_SIDE)

#: 盘点默认排除（在途库位不参与普通盘点）
COUNT_DEFAULT_EXCLUDED = (STOCKING_TRANSIT,)

POLICY_TABLE = 'stock_segment_stocking_policies'
LOCATION_TABLE = 'locations'


def _in_list(values) -> str:
    return ', '.join("'%s'" % value for value in values)


def supports_stocking_type(ds, table: str = LOCATION_TABLE) -> bool:
    """探测 ``locations.stocking_type`` 是否已建（升级期旧库为 False）。"""
    try:
        tenant_scoped_query(ds, 'SELECT stocking_type FROM %s LIMIT 1' % table)
        return True
    except Exception:  # noqa: BLE001 - 缺列即视为不支持
        return False


def pickable_sql(column: str = 'b.location_id', ds=None) -> str:
    """用途谓词（不探测列；调用方已确认 supports_stocking_type）。

    给了 ``ds`` 时为库位子查询追加租户条件（内联当前租户整型值，保持零参数
    片段契约）；库位表无 tenant_id 列 / 降级模式时条件为空。
    """
    tenant_clause, tenant_params = (
        tenant_condition(LOCATION_TABLE, ds) if ds is not None else ('', []))
    extra = ''
    if tenant_clause and tenant_params:
        extra = ' AND tenant_id = %d' % int(tenant_params[0])
    return (
        '(%s IS NULL OR %s IN (SELECT id FROM %s WHERE stocking_type IN (%s)%s))'
        % (column, column, LOCATION_TABLE,
           _in_list(PICKABLE_STOCKING_TYPES), extra))


def pickable_location_sql(ds, column: str = 'b.location_id') -> str:
    """可用量/ATP 用途谓词（零参数片段；无列时返回空串）。

    生成形如::

        (b.location_id IS NULL OR b.location_id IN
         (SELECT id FROM locations WHERE stocking_type IN ('standard', 'line_side')))

    调用方只把它按 `` AND <片段>`` 拼进 WHERE；不追加参数，故不影响既有
    参数列表顺序（多个既有调用点手写参数顺序，插入占位符风险高）。
    """
    if not supports_stocking_type(ds):
        return ''
    return pickable_sql(column, ds)


def count_scope_clause(ds, stocking_type: Optional[str] = None,
                       column: str = 'l.') -> str:
    """盘点快照范围谓词（零参数片段）。

    - 显式给了 ``stocking_type``：只盘点该用途；
    - 未给：默认排除 ``transit``（在途库位不参与普通盘点）；
    - 无列：返回空串（旧库保持原范围）
    """
    if not supports_stocking_type(ds):
        return ''
    value = (stocking_type or '').strip()
    if value:
        return ' AND %sstocking_type = %s' % (column, _quote(value))
    return ' AND %sstocking_type NOT IN (%s)' % (
        column, _in_list(COUNT_DEFAULT_EXCLUDED))


def _quote(value: str) -> str:
    return "'%s'" % value.replace("'", "''")


def location_stocking_type(ds, location_id: Any) -> Optional[str]:
    """读库位用途（库位不存在 / 无列时返回 None）。"""
    if not location_id or not supports_stocking_type(ds):
        return None
    try:
        rows = tenant_scoped_query(
            ds,
            'SELECT stocking_type FROM %s WHERE id = ? LIMIT 1' % LOCATION_TABLE,
            [location_id])
    except Exception:  # noqa: BLE001
        return None
    if not rows:
        return None
    return rows[0].get('stocking_type')


def policy_allowed(ds, stocking_type: Any,
                   stock_segment_type: Any) -> Optional[bool]:
    """查矩阵；缺表/缺行/未知用途返回 None（调用方按放行处理）。"""
    stock_type = (stocking_type or '').strip()
    seg_type = (stock_segment_type or '').strip()
    if not stock_type or not seg_type:
        return None
    if stock_type not in STOCKING_TYPES:
        return None
    try:
        rows = tenant_scoped_query(
            ds,
            'SELECT allowed FROM %s WHERE stocking_type = ? '
            'AND stock_segment_type = ? LIMIT 1' % POLICY_TABLE,
            [stock_type, seg_type])
    except Exception:  # noqa: BLE001 - 升级期矩阵表未建
        return None
    if not rows:
        return None
    return bool(rows[0].get('allowed'))


def check_stocking_allowed(ds, stocking_type: Any,
                           stock_segment_type: Any) -> Tuple[bool, Dict[str, Any]]:
    """返回 (是否允许, 拒绝上下文)。允许时上下文为空字典。"""
    verdict = policy_allowed(ds, stocking_type, stock_segment_type)
    if verdict is None or verdict:
        return True, {}
    return False, {
        'stocking_type': stocking_type,
        'stock_segment_type': stock_segment_type,
        'policy_table': POLICY_TABLE,
    }