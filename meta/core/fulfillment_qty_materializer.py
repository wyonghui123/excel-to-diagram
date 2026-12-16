# -*- coding: utf-8 -*-
"""履约行数量物化器（spec-oms-generic-fulfillment-execution §13.8.2 P1，影子阶段）

职责:
  · 按执行通道把「执行流水」SUM 成履约行数量（qty_shipped / qty_fulfilled）。
  · 影子模式只读流水、只输出对比结果（line_id / 字段 / 现值 / 重算值），绝不写库。

约束（§13.2 R3 / §13.8.1 / §13.8.3）:
  1. 数量字段唯一写入口是本模块；业务服务禁止 `+=` 或覆盖写。
  2. 本阶段（P1 影子）`write=True` 一律拒绝（`WRITE_NOT_ENABLED`），
     连续一周零差异后才允许切换写路径。
  3. 通道必须显式确定（`execution_channel` > `fulfillment_type` 映射）；
     无法确定或通道未注册时 fail-closed，不猜默认通道。
  4. 守恒式按通道分别成立（§13.7.2）：
       ship   : requested = cancelled + shipped + open_unshipped，0 ≤ fulfilled ≤ shipped
       pickup : requested = cancelled + fulfilled + open_unpicked，shipped = 0
       receipt: requested = cancelled + received_ok + rejected + open_unreceived
       acceptance: Σ accepted_qty + open_unaccepted = requested - cancelled
     onsite / remote 不产生数量事实，直接跳过。
"""

import json
import logging
import os
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple

from meta.core.document_object_refs import RECEIPT
from meta.core.fulfillment_source_profile import (
    CHANNEL_BY_FULFILLMENT_TYPE,
    CHANNELS,
)
from meta.core.tenant_sql_guard import tenant_condition

logger = logging.getLogger(__name__)

LINE_TABLE = 'fulfillment_order_lines'
ORDER_TABLE = 'fulfillment_orders'
PICKUP_LINE_TABLE = 'fulfillment_pickup_lines'
DELIVERY_LINE_TABLE = 'delivery_lines'
RECEIPT_LINE_TABLE = 'receipt_lines'
SCHEDULE_TABLE = 'sales_order_schedules'

QTY_EPS = 1e-4

MODE_SHADOW = 'shadow'
MODE_APPLY = 'apply'
ENV_MODE = 'FULFILLMENT_QTY_MATERIALIZER_MODE'

#: 通道全集定义在 profile 模块（多服务共用）

#: v486 之前没有 `execution_channel` 列，按履约类型做兼容映射（定义在 profile 模块）
TYPE_TO_CHANNEL = CHANNEL_BY_FULFILLMENT_TYPE

ERR_LINE_MISSING = 'LINE_NOT_FOUND'
ERR_ORDER_MISSING = 'ORDER_NOT_FOUND'
ERR_CHANNEL_UNRESOLVED = 'CHANNEL_UNRESOLVED'
ERR_CHANNEL_UNREGISTERED = 'CHANNEL_UNREGISTERED'
ERR_LINK_MISSING = 'LINK_MISSING'
ERR_WRITE_NOT_ENABLED = 'WRITE_NOT_ENABLED'


class FulfillmentQtyError(RuntimeError):
    """物化器拒绝执行（fail-closed）；code 稳定可诊断。"""

    def __init__(self, message: str, code: str = ERR_CHANNEL_UNRESOLVED, **detail):
        super(FulfillmentQtyError, self).__init__(message)
        self.code = code
        self.detail = detail

    def to_dict(self) -> Dict[str, Any]:
        payload = {'code': self.code, 'message': str(self)}
        payload.update(self.detail)
        return payload


@dataclass(frozen=True)
class ChannelSpec:
    """一条执行通道的数量物化规格。"""

    channel: str
    fields: Tuple[str, ...]
    description: str


CHANNEL_REGISTRY: Dict[str, ChannelSpec] = {
    'ship': ChannelSpec('ship', ('qty_shipped', 'qty_fulfilled'),
                        '交付行实发 / 签收事实'),
    'pickup': ChannelSpec('pickup', ('qty_shipped', 'qty_fulfilled'),
                          '提货核销流水（shipped 恒为 0）'),
    RECEIPT: ChannelSpec(RECEIPT, ('qty_fulfilled',),
                         '收货行过账实收（qty_received - qty_rejected）'),
    'acceptance': ChannelSpec('acceptance', ('qty_fulfilled',),
                              '销售服务计划行 accepted_qty 汇总'),
    'onsite': ChannelSpec('onsite', (), '现场服务：不产生数量事实'),
    'remote': ChannelSpec('remote', (), '远程交付：不产生数量事实'),
}

#: 适配器签名：(data_source, line) -> (字段值字典, 跳过原因)
Resolver = Callable[[Any, Dict[str, Any]], Tuple[Dict[str, float], Optional[str]]]


def _fetch(data_source: Any, sql: str, params=()) -> List[Dict[str, Any]]:
    """兼容 DataSource（.query）与裸 sqlite3 连接（.execute）。"""
    if hasattr(data_source, 'query'):
        return list(data_source.query(sql, params) or [])
    cursor = data_source.execute(sql, params)
    columns = [item[0] for item in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def _scalar(data_source: Any, sql: str, params=()) -> float:
    rows = _fetch(data_source, sql, params)
    if not rows:
        return 0.0
    return float(list(rows[0].values())[0] or 0)


def _column_exists(data_source: Any, table: str, column: str) -> bool:
    clause, extra = tenant_condition(table, data_source)
    sql = 'SELECT %s FROM %s' % (column, table)
    if clause:
        sql += ' WHERE ' + clause
    sql += ' LIMIT 1'
    try:
        _fetch(data_source, sql, extra)
        return True
    except Exception:  # noqa: BLE001 —— 缺列时 sqlite 抛 OperationalError
        return False


def current_mode() -> str:
    """读开关；未知取值按影子处理（只影响是否允许写，不影响读）。"""
    value = str(os.getenv(ENV_MODE, MODE_SHADOW) or '').strip().lower()
    return value if value in (MODE_SHADOW, MODE_APPLY) else MODE_SHADOW


def _require_row(data_source: Any, table: str, row_id: Any,
                 code: str) -> Dict[str, Any]:
    clause, extra = tenant_condition(table, data_source)
    sql = 'SELECT * FROM %s WHERE id = ?' % table
    params = [row_id]
    if clause:
        sql += ' AND ' + clause
        params.extend(extra)
    rows = _fetch(data_source, sql, params)
    if not rows:
        raise FulfillmentQtyError('记录不存在：%s#%s' % (table, row_id),
                                  code=code, table=table, id=row_id)
    return rows[0]


def resolve_channel(header: Dict[str, Any]) -> str:
    """确定执行通道：显式 `execution_channel` 优先，否则按履约类型映射。"""
    channel = str(header.get('execution_channel') or '').strip()
    if channel:
        if channel not in CHANNELS:
            raise FulfillmentQtyError('执行通道非法：%s' % channel,
                                      code=ERR_CHANNEL_UNRESOLVED,
                                      execution_channel=channel)
        return channel

    fulfillment_type = str(header.get('fulfillment_type') or '').strip()
    channel = TYPE_TO_CHANNEL.get(fulfillment_type)
    if not channel:
        raise FulfillmentQtyError(
            '无法确定执行通道：fulfillment_type=%s（缺失 execution_channel）'
            % (fulfillment_type or '<empty>'),
            code=ERR_CHANNEL_UNRESOLVED,
            fulfillment_type=fulfillment_type,
            order_id=header.get('id'))
    return channel


# ---------------------------------------------------------------- 通道适配器

def _resolve_ship(data_source: Any,
                  line: Dict[str, Any]) -> Tuple[Dict[str, float], Optional[str]]:
    clause, extra = tenant_condition(DELIVERY_LINE_TABLE, data_source)
    sql = (
        'SELECT COALESCE(SUM(COALESCE(shipped_qty, 0)), 0) AS qty_shipped, '
        '       COALESCE(SUM(COALESCE(arrived_qty, 0) - COALESCE(rejected_qty, 0)), 0) '
        '           AS qty_fulfilled '
        'FROM %s WHERE fulfillment_line_id = ? '
        "  AND COALESCE(status, '') NOT IN ('cancelled', 'reversed')"
        % DELIVERY_LINE_TABLE)
    params = [line.get('id')]
    if clause:
        sql += ' AND ' + clause
        params.extend(extra)
    row = _fetch(data_source, sql, params) or [{}]
    return ({'qty_shipped': float(row[0].get('qty_shipped') or 0),
             'qty_fulfilled': float(row[0].get('qty_fulfilled') or 0)}, None)


def _resolve_pickup(data_source: Any,
                    line: Dict[str, Any]) -> Tuple[Dict[str, float], Optional[str]]:
    clause, extra = tenant_condition(PICKUP_LINE_TABLE, data_source)
    sql = ('SELECT COALESCE(SUM(qty_picked), 0) FROM %s '
           'WHERE fulfillment_line_id = ?' % PICKUP_LINE_TABLE)
    params = [line.get('id')]
    if clause:
        sql += ' AND ' + clause
        params.extend(extra)
    picked = _scalar(data_source, sql, params)
    # pickup 通道 shipped 恒为 0（§13.7.2）
    return ({'qty_shipped': 0.0, 'qty_fulfilled': picked}, None)


def _resolve_receipt(data_source: Any,
                     line: Dict[str, Any]) -> Tuple[Dict[str, float], Optional[str]]:
    order_line_id = line.get('order_line_id')
    if order_line_id is None:
        raise FulfillmentQtyError(
            '收货通道缺少来源行锚点（order_line_id 为空）',
            code=ERR_LINK_MISSING, line_id=line.get('id'))
    clause, extra = tenant_condition(RECEIPT_LINE_TABLE, data_source)
    sql = (
        'SELECT COALESCE(SUM(COALESCE(qty_received, 0) - COALESCE(qty_rejected, 0)), 0) '
        "FROM %s WHERE order_line_id = ? AND status = 'posted'" % RECEIPT_LINE_TABLE)
    params = [order_line_id]
    if clause:
        sql += ' AND ' + clause
        params.extend(extra)
    received = _scalar(data_source, sql, params)
    return ({'qty_fulfilled': received}, None)


def _resolve_acceptance(data_source: Any,
                        line: Dict[str, Any]) -> Tuple[Dict[str, float], Optional[str]]:
    # accepted_qty 随 P3 建字段（v486 可空）；缺列时跳过而非猜测
    if not _column_exists(data_source, SCHEDULE_TABLE, 'accepted_qty'):
        return {}, 'COLUMN_MISSING:%s.accepted_qty' % SCHEDULE_TABLE
    order_line_id = line.get('order_line_id')
    if order_line_id is None:
        raise FulfillmentQtyError(
            '验收通道缺少来源行锚点（order_line_id 为空）',
            code=ERR_LINK_MISSING, line_id=line.get('id'))
    clause, extra = tenant_condition(SCHEDULE_TABLE, data_source)
    sql = (
        'SELECT COALESCE(SUM(accepted_qty), 0) FROM %s '
        "WHERE line_id = ? AND schedule_kind = 'service' "
        "  AND COALESCE(status, '') <> 'cancelled'" % SCHEDULE_TABLE)
    params = [order_line_id]
    if clause:
        sql += ' AND ' + clause
        params.extend(extra)
    accepted = _scalar(data_source, sql, params)
    return ({'qty_fulfilled': accepted}, None)


def _resolve_none(data_source: Any,
                  line: Dict[str, Any]) -> Tuple[Dict[str, float], Optional[str]]:
    return {}, 'NO_QTY_FACT'


RESOLVERS: Dict[str, Resolver] = {
    'ship': _resolve_ship,
    'pickup': _resolve_pickup,
    RECEIPT: _resolve_receipt,
    'acceptance': _resolve_acceptance,
    'onsite': _resolve_none,
    'remote': _resolve_none,
}


# ---------------------------------------------------------------- 主入口

def recompute_line(data_source: Any, line_id: Any, reason: str = '',
                   write: bool = False) -> Dict[str, Any]:
    """重算一条履约行的数量字段，并与现值比对（影子模式不写库）。

    返回:
        {
          'line_id', 'order_id', 'channel', 'reason', 'mode', 'status',
          'fields': [{'field','current','recomputed','diff','match'}],
          'skip_reason': str | None,
          'written': bool  # 仅 apply 模式且发生漂移回写时为 True
        }
    `status` ∈ {match, drift, skipped}；通道无法确定时抛 FulfillmentQtyError。
    """
    mode = current_mode()
    if write and mode != MODE_APPLY:
        raise FulfillmentQtyError(
            'P1 影子阶段禁止写库（%s=%s）' % (ENV_MODE, mode),
            code=ERR_WRITE_NOT_ENABLED, line_id=line_id, mode=mode)

    line = _require_row(data_source, LINE_TABLE, line_id, ERR_LINE_MISSING)
    order_id = line.get('fulfillment_order_id')
    header = _require_row(data_source, ORDER_TABLE, order_id, ERR_ORDER_MISSING)

    channel = resolve_channel(header)
    spec = CHANNEL_REGISTRY.get(channel)
    resolver = RESOLVERS.get(channel)
    if spec is None or resolver is None:
        raise FulfillmentQtyError('通道未注册物化规格：%s' % channel,
                                  code=ERR_CHANNEL_UNREGISTERED, channel=channel)

    expected, skip_reason = resolver(data_source, line)
    fields: List[Dict[str, Any]] = []
    drift = False
    for field in spec.fields:
        if field not in expected:
            continue
        current = float(line.get(field) or 0)
        recomputed = float(expected[field])
        diff = recomputed - current
        match = abs(diff) <= QTY_EPS
        drift = drift or not match
        fields.append({'field': field, 'current': current,
                       'recomputed': recomputed, 'diff': diff, 'match': match})

    if not fields:
        status = 'skipped'
    else:
        status = 'drift' if drift else 'match'

    # [P1→apply] 仅 apply 模式落库；逐字段过滤缺失列，值相同不写
    written = False
    if write and status == 'drift':
        updates: Dict[str, float] = {}
        for item in fields:
            if item['match']:
                continue
            if not _column_exists(data_source, LINE_TABLE, item['field']):
                continue
            updates[item['field']] = item['recomputed']
        if updates:
            columns = sorted(updates)
            clause, extra = tenant_condition(LINE_TABLE, data_source)
            sql = 'UPDATE %s SET %s WHERE id = ?' % (
                LINE_TABLE,
                ', '.join('%s = ?' % column for column in columns))
            params = [updates[column] for column in columns] + [line_id]
            if clause:
                sql += ' AND ' + clause
                params.extend(extra)
            data_source.execute(sql, params)
            written = True

    outcome = {
        'line_id': line.get('id'),
        'order_id': order_id,
        'channel': channel,
        'reason': reason or '',
        'mode': mode,
        'status': status,
        'fields': fields,
        'skip_reason': skip_reason,
        'written': written,
    }
    payload = json.dumps(outcome, ensure_ascii=False, sort_keys=True)
    if status == 'drift':
        logger.warning('[fulfillment_qty_materializer] drift %s', payload)
    else:
        logger.info('[fulfillment_qty_materializer] %s %s', status, payload)
    return outcome


def shadow_compare(data_source: Any, line_ids: Any,
                   reason: str = '') -> List[Dict[str, Any]]:
    """影子比对批量入口：逐行重算并对比现值，异常只记日志、绝不打断业务。

    供业务服务在旧写路径落库后调用（§13.8.3 第 2 条）。`line_ids` 去重并忽略
    空值；无法归一的行以 `status='error'` 返回，调用方无需 try/except。
    """
    results: List[Dict[str, Any]] = []
    seen = set()
    for line_id in line_ids or ():
        if line_id is None:
            continue
        marker = str(line_id)
        if marker in seen:
            continue
        seen.add(marker)
        try:
            results.append(recompute_line(data_source, line_id, reason=reason))
        except Exception as exc:  # noqa: BLE001 —— 影子阶段以业务不中断为最高优先级
            logger.warning(
                '[fulfillment_qty_materializer] shadow_error line=%s reason=%s err=%s',
                line_id, reason, exc)
            results.append({
                'line_id': line_id,
                'status': 'error',
                'reason': reason or '',
                'mode': current_mode(),
                'fields': [],
                'skip_reason': None,
                'error': str(exc),
                'written': False,
            })
    return results