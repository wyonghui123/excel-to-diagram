# -*- coding: utf-8 -*-
"""HCM 计件计量服务（piece_rate_record）。

依据: docs/specs/spec-hcm-piece-rate-2026-12-11.md §3 / §4 / §5 / §6

口径:
  · amount 唯一计算源 = compute_amount(good_qty, unit_price)，4 位小数 ROUND_HALF_UP；
    导入 / API 传入的 amount 一律忽略并覆盖（避免 MES 精度口径差异导致批量失败）。
  · 单价只读记录上的 unit_price 快照；建单时 resolve_unit_price 解析规则（工序 > 物料、
    组织专属 > 全局、有效期不覆盖即不命中），无命中一律 block PIECE_UNIT_PRICE_REQUIRED；
    解析结果（rule_id / rule_version / price_origin / rule_snapshot_json）随记录冻结，不回溯。
  · 阶梯（tier_mode=MARGINAL）按 piece_rate_rule_tiers 分段累进：基数段原价、超出段乘 factor，
    金额唯一入口 compute_amount_with_tier（4 位小数 ROUND_HALF_UP）。
  · origin_key 必填唯一：同键重复推送只更新 DRAFT；CONFIRMED / REVERSED 只读。
  · 冲正 = 原记录置 REVERSED + 生成一条负数 CONFIRMED 行（reversal_of_id 指原记录）；
    一条记录只允许冲正一次，负数行禁止再冲正。
  · 期间计件工资率 rate 读时派生（不落库、不建缓存表）；minutes 为 0 时拒绝生成加班行。
  · 加班加成（T7）：UNIT_PRICE_ADJUST 口径下按日 × 加班类型切分，倍率唯一源
    attendance_work_time_systems.ot_rates，缺失即 block（PIECE_OT_RATE_MISSING），
    禁止代码静默 1.5/2/3；HOURLY_RATE 口径不生成加成行（回滚开关）。
  · 纯函数风格：接收 sqlite3.Connection（或 ds），不建连接、不 commit（事务由调用方控制）。
  · 所有原生 SQL 均带 tenant_id 谓词。
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Dict, Iterable, List, Optional, Sequence
from meta.core.coercion import now_str

# 薪资项 / 单位 / 来源类型（与 attendance_payroll_export_service、枚举种子保持一致）
ITEM_PIECE_RATE_AMOUNT = 'ATT_PIECE_RATE_AMOUNT'
ITEM_PIECE_RATE_RETRO = 'ATT_PIECE_RATE_RETRO'
ITEM_PIECE_OT_PREMIUM = 'ATT_PIECE_OT_PREMIUM'
UNIT_PIECE = 'PIECE'
UNIT_AMOUNT = 'AMOUNT'
SOURCE_TYPE_PIECE_RECORD = 'PIECE_RECORD'

STATUS_DRAFT = 'DRAFT'
STATUS_CONFIRMED = 'CONFIRMED'
STATUS_REVERSED = 'REVERSED'

SOURCE_TYPE_RETRO = 'RETRO'
SOURCE_TYPES = frozenset(('MES', 'WORK_REPORT', 'MANUAL', SOURCE_TYPE_RETRO))

# 控制参数键（禁止代码常量，见 spec §12.2 P0-3）
PARAM_MIN_HOURLY_WAGE = 'attendance_piece_min_hourly_wage'
PARAM_OT_MODE = 'attendance_piece_ot_mode'
# 产量突增三件套（倍数 / 最小产量 / 回看窗口天数）
PARAM_SPIKE_FACTOR = 'attendance_piece_spike_factor'
PARAM_SPIKE_MIN_QTY = 'attendance_piece_spike_min_qty'
PARAM_SPIKE_WINDOW_DAYS = 'attendance_piece_spike_window_days'
# 加班加成口径（参数取值）
OT_MODE_UNIT_PRICE_ADJUST = 'UNIT_PRICE_ADJUST'
OT_MODE_HOURLY_RATE = 'HOURLY_RATE'
# 预警码（与 v526 播种的 piece_rate_warning_code 枚举一致）
WARNING_CODE_BELOW_MIN_WAGE = 'PIECE_RATE_BELOW_MIN_WAGE'
WARNING_CODE_QTY_MISMATCH_OPERATION = 'PIECE_QTY_MISMATCH_OPERATION'
WARNING_CODE_RULE_AMBIGUOUS = 'PIECE_RULE_AMBIGUOUS'
WARNING_CODE_QTY_SPIKE = 'PIECE_QTY_SPIKE'
WARNING_CODE_DUP_PROCESS = 'PIECE_DUP_PROCESS'
WARNING_SEVERITY_WARN = 'WARN'

# 单价来源（piece_rate_price_origin，v526 已播种）
PRICE_ORIGIN_RULE = 'RULE'
PRICE_ORIGIN_INPUT = 'INPUT'

# 阶梯模式（piece_rate_tier_mode，v528 播种）
TIER_MODE_NONE = 'NONE'
TIER_MODE_MARGINAL = 'MARGINAL'

RULE_STATUS_ACTIVE = 'ACTIVE'

# 报工上限 / 加班倍率 / 单价解析错误码
ERROR_QTY_EXCEEDS_ASSIGNED = 'PIECE_QTY_EXCEEDS_ASSIGNED'
ERROR_OT_RATE_MISSING = 'PIECE_OT_RATE_MISSING'
ERROR_UNIT_PRICE_REQUIRED = 'PIECE_UNIT_PRICE_REQUIRED'

_AMOUNT_QUANT = Decimal('0.0001')
_RATE_QUANT = Decimal('0.01')
# 两表产量偏差容差（小数 4 位口径）
_QTY_TOLERANCE = Decimal('0.0001')

_OT_RATE_DEFAULT = {
    'WEEKDAY': Decimal('1.5'),
    'REST_DAY': Decimal('2'),
    'HOLIDAY': Decimal('3'),
}


def _in_clause(values: Sequence[int]) -> str:
    return ', '.join('?' for _ in values)


class PieceQtyLimitError(ValueError):
    """报工超工序应完成量（PIECE_QTY_EXCEEDS_ASSIGNED）。

    回执 `{assigned_qty, used_qty, incoming_qty}` 随失败信封返回，供前端提示
    "还能报多少"；异常文本保持纯错误码，便于动作层推导错误码。
    """

    def __init__(self, assigned_qty: float, used_qty: float,
                 incoming_qty: float) -> None:
        super().__init__(ERROR_QTY_EXCEEDS_ASSIGNED)
        self.receipt = {
            'assigned_qty': float(assigned_qty),
            'used_qty': float(used_qty),
            'incoming_qty': float(incoming_qty),
        }


def compute_amount(good_qty: Any, unit_price: Any) -> float:
    """计件金额唯一计算源：round(good_qty × unit_price, 4)，ROUND_HALF_UP。"""
    qty = Decimal(str(good_qty or 0))
    price = Decimal(str(unit_price or 0))
    return float((qty * price).quantize(_AMOUNT_QUANT, rounding=ROUND_HALF_UP))


def derive_on_create_hook(data_source, data: Dict[str, Any]) -> Dict[str, Any]:
    """创建期派生（覆盖 API 创建 / Excel 导入两条写路径）。

    · origin_key 缺失时生成 `manual:{uuid4}`（幂等键必填，唯一索引兜底去重）；
    · amount 一律按 good_qty × unit_price 重算，忽略调用方传值（导入列亦被覆盖）；
    · 手工单价必须留痕：price_origin=INPUT + 快照 {"source":"INPUT","price":x}。
    规则解析走 :func:`resolve_unit_price`（同步 API / MES 推送路径），
    创建钩子拿不到规则匹配所需的稳定连接，不做规则命中。
    确认动作会按快照再重算一次，见 :func:`confirm_records`。
    """
    if not isinstance(data, dict):
        return data
    if not data.get('origin_key'):
        data['origin_key'] = 'manual:{0}'.format(uuid.uuid4())
    qty = data.get('good_qty')
    price = data.get('unit_price')
    if price not in (None, ''):
        data.setdefault('price_origin', PRICE_ORIGIN_INPUT)
        if not data.get('rule_snapshot_json'):
            data['rule_snapshot_json'] = json.dumps(
                {'source': PRICE_ORIGIN_INPUT, 'price': float(Decimal(str(price)))},
                ensure_ascii=False, sort_keys=True)
    if qty is not None and price not in (None, ''):
        try:
            data['amount'] = compute_amount(qty, price)
        except (InvalidOperation, ValueError):
            # 非法数值交由字段校验报错，派生阶段不改变错误语义
            pass
    return data


def compute_amount_with_tier(good_qty: Any, base_price: Any,
                             tiers: Optional[Sequence[Dict[str, Any]]] = None) -> float:
    """阶梯金额计算（分段累进，唯一入口）。

    口径（spec §12.8.2 阶梯）:
      · tiers 按 from_qty 升序；某段 factor 作用于 [from_qty, 下一段 from_qty) 的数量；
      · 首个分段起点之前（含 from_qty=0）的数量按 factor=1 计价 —— 即"基数部分原价"；
      · 例：base_price=1，tiers=[{from_qty:800, factor:1.2}]，qty=1000 → 800×1 + 200×1.2 = 1040；
      · 结果 4 位小数 ROUND_HALF_UP（与 compute_amount 同口径）。
    """
    qty = Decimal(str(good_qty or 0))
    price = Decimal(str(base_price or 0))
    if qty <= 0 or not tiers:
        return float((qty * price).quantize(_AMOUNT_QUANT, rounding=ROUND_HALF_UP))

    points = sorted(
        ((Decimal(str(t.get('from_qty') or 0)), Decimal(str(t.get('factor') or 1)))
         for t in tiers),
        key=lambda item: item[0],
    )

    total = Decimal('0')
    lower = Decimal('0')
    factor = Decimal('1')
    for start, seg_factor in points:
        if start <= 0:
            factor = seg_factor
            continue
        if start >= qty:
            break
        total += (start - lower) * price * factor
        lower = start
        factor = seg_factor
    total += (qty - lower) * price * factor
    return float(total.quantize(_AMOUNT_QUANT, rounding=ROUND_HALF_UP))


def _load_rule_rows(conn: sqlite3.Connection, tenant_id: int) -> List[Dict[str, Any]]:
    """读取租户下全部计件规则（含非 ACTIVE，供 explain 标注淘汰原因）。"""
    cur = conn.execute(
        'SELECT * FROM piece_rate_rules WHERE tenant_id = ? ORDER BY id',
        (tenant_id,),
    )
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def _date_str(value: Any) -> Optional[str]:
    if value in (None, ''):
        return None
    return str(value)[:10]


def _match_rules(conn: sqlite3.Connection, tenant_id: int,
                 payload: Dict[str, Any],
                 work_date: Any) -> Dict[str, Any]:
    """规则匹配（不抛错）：返回 {candidates, eliminated, warning_codes}。

    排序键: 工序命中(match_rank 0) > 物料命中(1) → 组织专属(0) > 全局(1)
            → priority 升序 → updated_at 降序（最新优先）。
    歧义: 前两名在 (match_rank, org_rank, priority) 全部并列时打 PIECE_RULE_AMBIGUOUS。
    """
    operation_id = payload.get('work_definition_operation_id')
    item_id = payload.get('item_id')
    org_id = payload.get('org_id')
    wd = _date_str(work_date)

    candidates: List[Dict[str, Any]] = []
    eliminated: List[Dict[str, Any]] = []

    for rule in _load_rule_rows(conn, tenant_id):
        rule_id = int(rule['id'])
        reason = None
        match_rank = None

        if str(rule.get('status')) != RULE_STATUS_ACTIVE:
            reason = 'STATUS_NOT_ACTIVE'
        elif operation_id not in (None, '') and rule.get('work_definition_operation_id') not in (None, ''):
            if int(rule['work_definition_operation_id']) == int(operation_id):
                match_rank = 0
            else:
                reason = 'TARGET_MISMATCH'
        elif item_id not in (None, '') and rule.get('item_id') not in (None, ''):
            # 工序规则（规则带工序但记录无工序）不参与物料兜底；物料规则才可兜底
            if rule.get('work_definition_operation_id') in (None, ''):
                if int(rule['item_id']) == int(item_id):
                    match_rank = 1
                else:
                    reason = 'TARGET_MISMATCH'
            else:
                reason = 'TARGET_MISMATCH'
        else:
            reason = 'TARGET_MISMATCH'

        rule_org = rule.get('org_id')
        org_rank = None
        if reason is None:
            if rule_org in (None, ''):
                org_rank = 1
            elif org_id not in (None, '') and int(rule_org) == int(org_id):
                org_rank = 0
            else:
                reason = 'ORG_MISMATCH'

        if reason is None and wd:
            effective_from = _date_str(rule.get('effective_from'))
            effective_to = _date_str(rule.get('effective_to'))
            if effective_from and effective_from > wd:
                reason = 'PERIOD_NOT_COVERED'
            elif effective_to and effective_to < wd:
                reason = 'PERIOD_NOT_COVERED'

        if reason is not None:
            eliminated.append({
                'rule_id': rule_id,
                'name': rule.get('name'),
                'reason': reason,
            })
            continue

        candidates.append({
            'rule_id': rule_id,
            'name': rule.get('name'),
            'base_price': float(rule.get('base_price') or 0),
            'tier_mode': str(rule.get('tier_mode') or TIER_MODE_NONE),
            'version': int(rule.get('version') or 1),
            'priority': int(rule.get('priority') or 0),
            'updated_at': str(rule.get('updated_at') or ''),
            'match_rank': int(match_rank),
            'org_rank': int(org_rank),
        })

    candidates.sort(key=lambda c: (
        c['match_rank'], c['org_rank'], c['priority'],
        _negated_timestamp(c['updated_at']), c['rule_id'],
    ))

    warning_codes: List[str] = []
    if len(candidates) >= 2:
        head, second = candidates[0], candidates[1]
        if (head['match_rank'], head['org_rank'], head['priority']) == (
                second['match_rank'], second['org_rank'], second['priority']):
            warning_codes.append(WARNING_CODE_RULE_AMBIGUOUS)

    return {
        'candidates': candidates,
        'eliminated': eliminated,
        'warning_codes': warning_codes,
    }


def _negated_timestamp(value: str) -> int:
    """updated_at 降序排序键（解析失败按 0 处理，不阻断匹配）。"""
    try:
        return -int(datetime.strptime(value, '%Y-%m-%d %H:%M:%S').timestamp())
    except (TypeError, ValueError):
        return 0


def _load_rule_tiers(conn: sqlite3.Connection, tenant_id: int,
                     rule_id: int) -> List[Dict[str, Any]]:
    rows = conn.execute(
        'SELECT from_qty, factor, sort_order FROM piece_rate_rule_tiers '
        'WHERE tenant_id = ? AND rule_id = ? ORDER BY from_qty',
        (tenant_id, rule_id),
    ).fetchall()
    return [
        {'from_qty': float(row[0] or 0), 'factor': float(row[1] or 0),
         'sort_order': int(row[2] or 0)}
        for row in rows
    ]


def _factor_at_qty(good_qty: Any, tiers: Sequence[Dict[str, Any]]) -> float:
    """当前数量对应的边际 factor（无阶梯命中则 1）。"""
    qty = Decimal(str(good_qty or 0))
    factor = Decimal('1')
    for tier in sorted(tiers, key=lambda t: Decimal(str(t.get('from_qty') or 0))):
        if Decimal(str(tier.get('from_qty') or 0)) <= qty:
            factor = Decimal(str(tier.get('factor') or 1))
    return float(factor)


def resolve_unit_price(conn: sqlite3.Connection, tenant_id: int,
                       payload: Dict[str, Any],
                       work_date: Any = None,
                       good_qty: Any = None) -> Dict[str, Any]:
    """解析单价并生成快照（唯一解析入口）。

    优先级（spec §12.8.2）:
      1. 入参显式 unit_price → 手工单价，price_origin=INPUT（留痕 {"source":"INPUT"}）；
      2. 规则命中：工序匹配 > 物料匹配 → 组织专属 > 全局 → priority 升序 → 最新更新；
      3. 无命中 → block `PIECE_UNIT_PRICE_REQUIRED`（绝不静默兜底）。

    Returns:
        {unit_price, price_origin, rule_id, rule_version, factor, tier_mode,
         tiers, rule_snapshot, warning_codes}

    Raises:
        ValueError: PIECE_UNIT_PRICE_REQUIRED
    """
    wd = _date_str(work_date if work_date not in (None, '') else payload.get('work_date'))
    raw = payload.get('unit_price')
    if raw not in (None, ''):
        price = Decimal(str(raw))
        if price <= 0:
            raise ValueError(ERROR_UNIT_PRICE_REQUIRED)
        return {
            'unit_price': float(price),
            'price_origin': PRICE_ORIGIN_INPUT,
            'rule_id': None,
            'rule_version': None,
            'factor': 1.0,
            'tier_mode': TIER_MODE_NONE,
            'tiers': [],
            'rule_snapshot': {
                'source': PRICE_ORIGIN_INPUT,
                'price': float(price),
            },
            'warning_codes': [],
        }

    matched = _match_rules(conn, tenant_id, payload, wd)
    if not matched['candidates']:
        raise ValueError(ERROR_UNIT_PRICE_REQUIRED)

    chosen = matched['candidates'][0]
    tiers: List[Dict[str, Any]] = []
    factor = 1.0
    if chosen['tier_mode'] == TIER_MODE_MARGINAL:
        tiers = _load_rule_tiers(conn, tenant_id, chosen['rule_id'])
        factor = _factor_at_qty(good_qty if good_qty is not None else payload.get('good_qty'), tiers)

    snapshot: Dict[str, Any] = {
        'source': PRICE_ORIGIN_RULE,
        'rule_id': chosen['rule_id'],
        'rule_version': chosen['version'],
        'base_price': chosen['base_price'],
        'price': chosen['base_price'],
        'tier_mode': chosen['tier_mode'],
        'factor': factor,
        'tiers': tiers,
        'candidate_count': len(matched['candidates']),
        'work_definition_operation_id': payload.get('work_definition_operation_id'),
        'item_id': payload.get('item_id'),
        'org_id': payload.get('org_id'),
        'work_date': wd,
    }
    return {
        'unit_price': chosen['base_price'],
        'price_origin': PRICE_ORIGIN_RULE,
        'rule_id': chosen['rule_id'],
        'rule_version': chosen['version'],
        'factor': factor,
        'tier_mode': chosen['tier_mode'],
        'tiers': tiers,
        'rule_snapshot': snapshot,
        'warning_codes': matched['warning_codes'],
    }


def explain_price(conn: sqlite3.Connection, tenant_id: int,
                  payload: Dict[str, Any], work_date: Any = None) -> Dict[str, Any]:
    """单价解析解释器（只读）：候选规则 / 淘汰原因 / 最终单价。

    与 :func:`resolve_unit_price` 同源匹配，但无命中不抛错，供前端"为什么是这个价"排查。
    """
    wd = _date_str(work_date if work_date not in (None, '') else payload.get('work_date'))
    matched = _match_rules(conn, tenant_id, payload, wd)
    warning_codes = list(matched['warning_codes'])
    final: Optional[Dict[str, Any]] = None

    raw = payload.get('unit_price')
    if raw not in (None, ''):
        price = Decimal(str(raw))
        final = {
            'unit_price': float(price),
            'price_origin': PRICE_ORIGIN_INPUT,
            'rule_id': None,
            'rule_version': None,
            'factor': 1.0,
            'tier_mode': TIER_MODE_NONE,
            'reason': 'INPUT_PRICE',
        }
    elif matched['candidates']:
        chosen = matched['candidates'][0]
        tiers: List[Dict[str, Any]] = []
        factor = 1.0
        if chosen['tier_mode'] == TIER_MODE_MARGINAL:
            tiers = _load_rule_tiers(conn, tenant_id, chosen['rule_id'])
            factor = _factor_at_qty(payload.get('good_qty'), tiers)
        final = {
            'unit_price': chosen['base_price'],
            'price_origin': PRICE_ORIGIN_RULE,
            'rule_id': chosen['rule_id'],
            'rule_version': chosen['version'],
            'factor': factor,
            'tier_mode': chosen['tier_mode'],
            'tiers': tiers,
            'reason': 'RULE_MATCHED',
        }
    else:
        warning_codes.append(ERROR_UNIT_PRICE_REQUIRED)

    return {
        'work_date': wd,
        'final': final,
        'candidates': matched['candidates'],
        'eliminated': matched['eliminated'],
        'warning_codes': warning_codes,
    }


def _resolve_minutes(conn: sqlite3.Connection, tenant_id: int,
                     payload: Dict[str, Any]) -> Optional[int]:
    """工序工时快照：优先取 time_entry.minutes，其次入参。"""
    time_entry_id = payload.get('time_entry_id')
    if time_entry_id not in (None, ''):
        row = conn.execute(
            'SELECT minutes FROM time_entries WHERE tenant_id = ? AND id = ? LIMIT 1',
            (tenant_id, int(time_entry_id)),
        ).fetchone()
        if row is not None and row[0] is not None:
            return int(row[0])
    raw = payload.get('minutes')
    if raw in (None, ''):
        return None
    minutes = int(raw)
    if minutes < 0:
        raise ValueError('PIECE_MINUTES_NEGATIVE')
    return minutes


def _load_record(conn: sqlite3.Connection, tenant_id: int,
                 record_id: int) -> Optional[Dict[str, Any]]:
    cur = conn.execute(
        'SELECT * FROM piece_rate_records WHERE tenant_id = ? AND id = ? LIMIT 1',
        (tenant_id, record_id),
    )
    row = cur.fetchone()
    if row is None:
        return None
    cols = [d[0] for d in cur.description]
    return dict(zip(cols, row))


def upsert_from_source(conn: sqlite3.Connection, tenant_id: int,
                       payload: Dict[str, Any]) -> Dict[str, Any]:
    """按 origin_key 幂等写入 / 更新计件记录（只允许更新 DRAFT）。

    Raises:
        ValueError: PIECE_EMPLOYEE_REQUIRED / PIECE_WORK_DATE_REQUIRED
                    / PIECE_SOURCE_TYPE_INVALID / PIECE_UNIT_PRICE_REQUIRED
                    / PIECE_GOOD_QTY_INVALID / PIECE_RECORD_CONFIRMED_READONLY
                    / PIECE_RECORD_REVERSED_READONLY
    """
    employee_id = payload.get('employee_id')
    if employee_id in (None, ''):
        raise ValueError('PIECE_EMPLOYEE_REQUIRED')
    work_date = payload.get('work_date')
    if work_date in (None, ''):
        raise ValueError('PIECE_WORK_DATE_REQUIRED')

    source_type = str(payload.get('source_type') or 'MANUAL')
    if source_type not in SOURCE_TYPES:
        raise ValueError('PIECE_SOURCE_TYPE_INVALID')

    origin_key = payload.get('origin_key')
    if not origin_key:
        # 手工录入不留 NULL（唯一索引要求非空）
        origin_key = 'manual:%s' % uuid.uuid4()

    good_qty = Decimal(str(payload.get('good_qty') or 0))
    if good_qty < 0:
        raise ValueError('PIECE_GOOD_QTY_INVALID')
    defect_qty = Decimal(str(payload.get('defect_qty') or 0))
    if defect_qty < 0:
        raise ValueError('PIECE_DEFECT_QTY_INVALID')

    resolution = resolve_unit_price(conn, tenant_id, payload, work_date, good_qty)
    unit_price = resolution['unit_price']
    amount = compute_amount_with_tier(good_qty, unit_price, resolution['tiers'])
    minutes = _resolve_minutes(conn, tenant_id, payload)
    rule_snapshot_json = json.dumps(
        resolution['rule_snapshot'], ensure_ascii=False, sort_keys=True, default=str)

    values = {
        'employee_id': int(employee_id),
        'work_date': str(work_date),
        'org_id': payload.get('org_id'),
        'item_id': payload.get('item_id'),
        'process_code': payload.get('process_code'),
        'work_order_id': payload.get('work_order_id'),
        'work_order_operation_id': payload.get('work_order_operation_id'),
        'time_entry_id': payload.get('time_entry_id'),
        'source_type': source_type,
        'good_qty': float(good_qty),
        'defect_qty': float(defect_qty),
        'unit_price': unit_price,
        'amount': amount,
        'minutes': minutes,
        'rule_id': resolution['rule_id'],
        'rule_version': resolution['rule_version'],
        'price_origin': resolution['price_origin'],
        'rule_snapshot_json': rule_snapshot_json,
    }

    existing = conn.execute(
        'SELECT id, status FROM piece_rate_records '
        'WHERE tenant_id = ? AND origin_key = ? LIMIT 1',
        (tenant_id, origin_key),
    ).fetchone()
    now = now_str()
    if existing is not None:
        record_id, status = int(existing[0]), str(existing[1])
        if status == STATUS_CONFIRMED:
            raise ValueError('PIECE_RECORD_CONFIRMED_READONLY')
        if status == STATUS_REVERSED:
            raise ValueError('PIECE_RECORD_REVERSED_READONLY')
        conn.execute(
            'UPDATE piece_rate_records SET '
            'employee_id = ?, work_date = ?, org_id = ?, item_id = ?, '
            'process_code = ?, work_order_id = ?, work_order_operation_id = ?, '
            'time_entry_id = ?, source_type = ?, good_qty = ?, defect_qty = ?, '
            'unit_price = ?, amount = ?, minutes = ?, rule_id = ?, '
            'rule_version = ?, price_origin = ?, rule_snapshot_json = ?, updated_at = ? '
            'WHERE tenant_id = ? AND id = ?',
            (values['employee_id'], values['work_date'], values['org_id'],
             values['item_id'], values['process_code'], values['work_order_id'],
             values['work_order_operation_id'], values['time_entry_id'],
             values['source_type'], values['good_qty'], values['defect_qty'],
             values['unit_price'], values['amount'], values['minutes'],
             values['rule_id'], values['rule_version'], values['price_origin'],
             values['rule_snapshot_json'], now, tenant_id, record_id),
        )
        return {'record_id': record_id, 'created': False,
                'status': status, 'amount': amount,
                'unit_price': unit_price, 'price_origin': resolution['price_origin'],
                'rule_id': resolution['rule_id'],
                'warning_codes': resolution['warning_codes']}

    cur = conn.execute(
        'INSERT INTO piece_rate_records '
        '(tenant_id, employee_id, work_date, org_id, item_id, process_code, '
        ' work_order_id, work_order_operation_id, time_entry_id, source_type, '
        ' origin_key, good_qty, defect_qty, unit_price, amount, minutes, status, '
        ' rule_id, rule_version, price_origin, rule_snapshot_json, '
        ' created_at, updated_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (tenant_id, values['employee_id'], values['work_date'], values['org_id'],
         values['item_id'], values['process_code'], values['work_order_id'],
         values['work_order_operation_id'], values['time_entry_id'],
         values['source_type'], origin_key, values['good_qty'],
         values['defect_qty'], values['unit_price'], values['amount'],
         values['minutes'], STATUS_DRAFT, values['rule_id'],
         values['rule_version'], values['price_origin'],
         values['rule_snapshot_json'], now, now),
    )
    return {'record_id': int(cur.lastrowid), 'created': True,
            'status': STATUS_DRAFT, 'amount': amount,
            'unit_price': unit_price, 'price_origin': resolution['price_origin'],
            'rule_id': resolution['rule_id'],
            'warning_codes': resolution['warning_codes']}


def _assigned_qty(conn: sqlite3.Connection, tenant_id: int,
                  work_order_id: Any,
                  definition_operation_id: Any) -> Optional[Decimal]:
    """应完成量 = `work_order.planned_qty × coalesce(qty_per, 1)`。

    缺工单 / 计划量为空 → None（不设上限，不误伤无计划量的工单）。
    """
    if work_order_id in (None, ''):
        return None
    row = conn.execute(
        'SELECT planned_qty FROM work_orders WHERE tenant_id = ? AND id = ? LIMIT 1',
        (tenant_id, int(work_order_id)),
    ).fetchone()
    if row is None or row[0] in (None, ''):
        return None
    qty_per = Decimal('1')
    if definition_operation_id not in (None, ''):
        option = conn.execute(
            'SELECT qty_per FROM work_definition_operations '
            'WHERE tenant_id = ? AND id = ? LIMIT 1',
            (tenant_id, int(definition_operation_id)),
        ).fetchone()
        if option is not None and option[0] not in (None, ''):
            qty_per = Decimal(str(option[0]))
    return Decimal(str(row[0])) * qty_per


def _check_qty_limit(conn: sqlite3.Connection, tenant_id: int,
                     record: Dict[str, Any]) -> Optional[Dict[str, float]]:
    """确认期报工上限校验（DRAFT 不拦）。

    生效条件：`work_order_operation_id` 非空；已用量只读
    `work_order_operations.qty_confirmed`（权威口径 D6，不再 SUM piece_rate_records）。
    返回回执快照（未生效 / 无上限时返回 None）；超限抛 :class:`PieceQtyLimitError`。
    """
    operation_id = record.get('work_order_operation_id')
    if operation_id in (None, ''):
        return None
    row = conn.execute(
        'SELECT work_order_id, qty_confirmed, work_definition_operation_id '
        'FROM work_order_operations WHERE tenant_id = ? AND id = ? LIMIT 1',
        (tenant_id, int(operation_id)),
    ).fetchone()
    if row is None:
        return None
    assigned = _assigned_qty(conn, tenant_id, row[0], row[2])
    if assigned is None:
        return None
    used = Decimal(str(row[1] or 0))
    incoming = Decimal(str(record.get('good_qty') or 0))
    receipt = {'assigned_qty': float(assigned), 'used_qty': float(used),
               'incoming_qty': float(incoming)}
    if used + incoming > assigned:
        raise PieceQtyLimitError(**receipt)
    return receipt


def _recompute_amount(record: Dict[str, Any]) -> float:
    """按记录快照重算金额（确认时校验一次；阶梯记录按快照分段走累进）。"""
    tiers: Sequence[Dict[str, Any]] = ()
    snapshot_raw = record.get('rule_snapshot_json')
    if snapshot_raw:
        try:
            snapshot = json.loads(snapshot_raw)
        except (TypeError, ValueError):
            snapshot = {}
        if snapshot.get('tier_mode') == TIER_MODE_MARGINAL:
            tiers = snapshot.get('tiers') or ()
    return compute_amount_with_tier(
        record.get('good_qty'), record.get('unit_price'), tiers)


def _apply_status(conn: sqlite3.Connection, action: str, record_id: int,
                  extra_fields: Optional[Dict[str, Any]] = None) -> None:
    """状态写回唯一入口（边声明见 piece_rate_record.yaml `transitions`）。

    `audit=False`：存量为直接 UPDATE，无字段级审计，收敛后保持同等留痕口径。
    """
    from meta.core.state_action import apply_state

    apply_state(conn, 'piece_rate_record', 'piece_rate_records', action,
                record_id, extra_fields=extra_fields, audit=False)


def confirm_records(conn: sqlite3.Connection, tenant_id: int,
                    ids: Iterable[int]) -> Dict[str, Any]:
    """批量确认（DRAFT → CONFIRMED），确认时按快照重算一次金额。

    Raises:
        ValueError: PIECE_RECORD_NOT_FOUND / PIECE_RECORD_NOT_DRAFT
        PieceQtyLimitError: PIECE_QTY_EXCEEDS_ASSIGNED（工序实例已用量 + 本次 > 应完成量）
    """
    record_ids = [int(i) for i in ids]
    if not record_ids:
        raise ValueError('PIECE_RECORD_IDS_REQUIRED')
    confirmed = 0
    for record_id in record_ids:
        record = _load_record(conn, tenant_id, record_id)
        if record is None:
            raise ValueError('PIECE_RECORD_NOT_FOUND')
        if str(record['status']) != STATUS_DRAFT:
            raise ValueError('PIECE_RECORD_NOT_DRAFT')
        _check_qty_limit(conn, tenant_id, record)
        amount = _recompute_amount(record)
        _apply_status(conn, 'confirm', record_id, {'amount': amount})
        confirmed += 1
    return {'confirmed_count': confirmed, 'skipped_count': 0}


def _ensure_not_locked(conn: sqlite3.Connection, tenant_id: int,
                       record_id: int) -> None:
    """批内锁定：反查薪资输入明细 source_id → 批次 status=EXPORTED。"""
    row = conn.execute(
        'SELECT 1 FROM attendance_payroll_input_lines l '
        'JOIN attendance_payroll_inputs b ON b.id = l.batch_id '
        "WHERE l.tenant_id = ? AND l.source_type = 'PIECE_RECORD' "
        "  AND l.source_id = ? AND b.status = 'EXPORTED' LIMIT 1",
        (tenant_id, record_id),
    ).fetchone()
    if row is not None:
        raise ValueError('PIECE_RECORD_LOCKED')


def reverse_record(conn: sqlite3.Connection, tenant_id: int, record_id: int,
                   reason: str) -> Dict[str, Any]:
    """冲正：原记录 → REVERSED，并生成负数 CONFIRMED 行（同事务由调用方保证）。

    Raises:
        ValueError: PIECE_REVERSE_REASON_REQUIRED / PIECE_RECORD_NOT_FOUND
                    / PIECE_REVERSAL_OF_REVERSAL / PIECE_RECORD_ALREADY_REVERSED
                    / PIECE_RECORD_NOT_CONFIRMED / PIECE_RECORD_LOCKED
    """
    if not reason or not str(reason).strip():
        raise ValueError('PIECE_REVERSE_REASON_REQUIRED')
    record = _load_record(conn, tenant_id, int(record_id))
    if record is None:
        raise ValueError('PIECE_RECORD_NOT_FOUND')
    if record['reversal_of_id'] not in (None, ''):
        raise ValueError('PIECE_REVERSAL_OF_REVERSAL')
    status = str(record['status'])
    if status == STATUS_REVERSED:
        raise ValueError('PIECE_RECORD_ALREADY_REVERSED')
    if status != STATUS_CONFIRMED:
        raise ValueError('PIECE_RECORD_NOT_CONFIRMED')

    _ensure_not_locked(conn, tenant_id, int(record_id))

    now = now_str()
    _apply_status(conn, 'reverse', int(record_id))

    minutes = record['minutes']
    cur = conn.execute(
        'INSERT INTO piece_rate_records '
        '(tenant_id, employee_id, work_date, org_id, item_id, process_code, '
        ' work_order_id, work_order_operation_id, time_entry_id, source_type, '
        ' origin_key, good_qty, defect_qty, unit_price, amount, minutes, status, '
        ' rule_id, rule_version, price_origin, rule_snapshot_json, reversal_of_id, '
        ' created_at, updated_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (tenant_id, record['employee_id'], record['work_date'], record['org_id'],
         record['item_id'], record['process_code'], record['work_order_id'],
         record.get('work_order_operation_id'), record['time_entry_id'],
         record['source_type'],
         'reversal:%s' % record_id,
         -float(record['good_qty'] or 0),
         -float(record['defect_qty'] or 0),
         record['unit_price'], -float(record['amount'] or 0),
         int(minutes) if minutes is not None else None,
         STATUS_CONFIRMED, record.get('rule_id'), record.get('rule_version'),
         record.get('price_origin') or PRICE_ORIGIN_INPUT,
         record.get('rule_snapshot_json'), int(record_id), now, now),
    )
    return {'reversal_id': int(cur.lastrowid), 'new_status': STATUS_REVERSED,
            'already_applied': False, 'reason': str(reason).strip()}


def retro_upsert(conn: sqlite3.Connection, tenant_id: int, original_record_id: int,
                 payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """跨期补发：历史期间不改数，新期间生成「负数冲抵 + 正数重算」两行。

    口径（spec §12.8.3 补发）:
      · `retro_of_id` 显式指向原记录；`source_type=RETRO`；`origin_key='retro:{id}:{seq}'`
        仅作幂等键，不再被下游解析；
      · 负数行沿用原记录单价 / 金额 / 快照（取反），正数行按**新 work_date** 重新解析单价
        （规则可能已换代），无命中仍 block `PIECE_UNIT_PRICE_REQUIRED`；
      · 两行直接 CONFIRMED（补发即入账），导出走 `ATT_PIECE_RATE_RETRO`；
      · 同 origin_key 已存在 → 幂等复用既有行，不重复补发。

    Args:
        payload: `work_date`（新期间日期，必填）、`good_qty`（更正后良品数，默认同原记录）、
                 `unit_price`（可选，缺省按新日期走规则解析）、`minutes`（默认同原记录），
                 其余目标字段（org/item/process/work_order/工序实例）缺省继承原记录。

    Raises:
        ValueError: PIECE_RECORD_NOT_FOUND / PIECE_RETRO_OF_NOT_CONFIRMED
                    / PIECE_WORK_DATE_REQUIRED / PIECE_GOOD_QTY_INVALID
                    / PIECE_UNIT_PRICE_REQUIRED
    """
    payload = dict(payload or {})
    legacy = _load_record(conn, tenant_id, int(original_record_id))
    if legacy is None:
        raise ValueError('PIECE_RECORD_NOT_FOUND')
    if str(legacy['status']) != STATUS_CONFIRMED:
        # 补发对象必须是已确认记录：REVERSED / DRAFT 不得再补发
        raise ValueError('PIECE_RETRO_OF_NOT_CONFIRMED')

    work_date = payload.get('work_date')
    if work_date in (None, ''):
        raise ValueError('PIECE_WORK_DATE_REQUIRED')

    raw_qty = payload.get('good_qty')
    if raw_qty in (None, ''):
        raw_qty = legacy['good_qty'] or 0
    good_qty = Decimal(str(raw_qty))
    if good_qty < 0:
        raise ValueError('PIECE_GOOD_QTY_INVALID')

    def _inherit(key: str) -> Any:
        value = payload.get(key)
        return legacy.get(key) if value in (None, '') else value

    # 记录侧不落 work_definition_operation_id（只有工序实例关联），补发时按
    # 工序实例反查回工序定义，保证"按工序命中"的规则仍能重新解析单价
    operation_id = _inherit('work_definition_operation_id')
    if operation_id in (None, '') and legacy.get('work_order_operation_id') not in (None, ''):
        row = conn.execute(
            'SELECT work_definition_operation_id FROM work_order_operations '
            'WHERE tenant_id = ? AND id = ?',
            (tenant_id, legacy['work_order_operation_id'])).fetchone()
        if row is not None:
            operation_id = row[0]

    resolve_payload = {
        'employee_id': legacy['employee_id'],
        'org_id': _inherit('org_id'),
        'item_id': _inherit('item_id'),
        'process_code': _inherit('process_code'),
        'work_order_id': _inherit('work_order_id'),
        'work_definition_operation_id': operation_id,
        'unit_price': payload.get('unit_price'),
    }
    resolution = resolve_unit_price(conn, tenant_id, resolve_payload, work_date, good_qty)
    amount = compute_amount_with_tier(good_qty, resolution['unit_price'], resolution['tiers'])
    snapshot_json = json.dumps(
        resolution['rule_snapshot'], ensure_ascii=False, sort_keys=True, default=str)

    raw_minutes = payload.get('minutes')
    if raw_minutes in (None, ''):
        adjusted_minutes = legacy.get('minutes')
    else:
        adjusted_minutes = int(raw_minutes)
    legacy_minutes = legacy.get('minutes')

    keys = {
        1: 'retro:%s:1' % int(original_record_id),
        2: 'retro:%s:2' % int(original_record_id),
    }
    existing = {
        str(origin_key): int(row_id)
        for origin_key, row_id in conn.execute(
            'SELECT origin_key, id FROM piece_rate_records '
            'WHERE tenant_id = ? AND origin_key IN (?, ?)',
            (tenant_id, keys[1], keys[2])).fetchall()
    }

    now = now_str()
    common = (
        tenant_id, legacy['employee_id'], str(work_date), resolve_payload['org_id'],
        resolve_payload['item_id'], resolve_payload['process_code'],
        resolve_payload['work_order_id'], resolve_payload['work_definition_operation_id'],
        legacy.get('time_entry_id'), SOURCE_TYPE_RETRO,
    )
    rows = [
        # 负数冲抵行：完全沿用原记录价格 / 快照，只把数量金额取反
        (keys[1], -float(legacy['good_qty'] or 0), -float(legacy['defect_qty'] or 0),
         legacy['unit_price'], -float(legacy['amount'] or 0),
         -int(legacy_minutes) if legacy_minutes is not None else None,
         legacy.get('rule_id'), legacy.get('rule_version'),
         legacy.get('price_origin') or PRICE_ORIGIN_INPUT,
         legacy.get('rule_snapshot_json')),
        # 正数重算行：按新期间日期重新解析单价与阶梯
        (keys[2], float(good_qty), 0.0, resolution['unit_price'], amount,
         int(adjusted_minutes) if adjusted_minutes is not None else None,
         resolution['rule_id'], resolution['rule_version'], resolution['price_origin'],
         snapshot_json),
    ]

    record_ids: Dict[int, int] = {}
    created = False
    for seq, row in enumerate(rows, start=1):
        origin_key, qty, defect_qty, unit_price, row_amount, minutes, \
            rule_id, rule_version, price_origin, rule_snapshot_json = row
        if origin_key in existing:
            record_ids[seq] = existing[origin_key]
            continue
        cur = conn.execute(
            'INSERT INTO piece_rate_records '
            '(tenant_id, employee_id, work_date, org_id, item_id, process_code, '
            ' work_order_id, work_order_operation_id, time_entry_id, source_type, '
            ' origin_key, good_qty, defect_qty, unit_price, amount, minutes, status, '
            ' rule_id, rule_version, price_origin, rule_snapshot_json, retro_of_id, '
            ' created_at, updated_at) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            common + (origin_key, qty, defect_qty, unit_price, row_amount, minutes,
                      STATUS_CONFIRMED, rule_id, rule_version, price_origin,
                      rule_snapshot_json, int(original_record_id), now, now),
        )
        record_ids[seq] = int(cur.lastrowid)
        created = True

    net_amount = float((Decimal(str(amount)) - Decimal(str(legacy['amount'] or 0)))
                       .quantize(_AMOUNT_QUANT, rounding=ROUND_HALF_UP))
    return {
        'original_record_id': int(original_record_id),
        'reversal_record_id': record_ids[1],
        'adjust_record_id': record_ids[2],
        'net_qty': float(good_qty - Decimal(str(legacy['good_qty'] or 0))),
        'net_amount': net_amount,
        'created': created,
        'warning_codes': resolution['warning_codes'],
    }


def _param_ds(conn, ds):
    """参数读取数据源：显式 ds 优先；兼容测试连接自带 query 时直接复用，避免回落生产库。"""
    if ds is not None:
        return ds
    return conn if hasattr(conn, 'query') else None


def resolve_min_hourly_wage(ds=None) -> Optional[float]:
    """读最低小时工资阈值（元/小时）；未配置 / ≤0 / 解析失败 → None（不预警）。

    阈值唯一源 = 控制参数 `attendance_piece_min_hourly_wage`，禁止写成代码常量。
    """
    from meta.core.parameter_reader import read_parameter
    if ds is None:
        try:
            ds = _data_source()
        except Exception:  # noqa: BLE001 - 配置不可用不得打断计件核算
            return None
    raw = read_parameter(ds, PARAM_MIN_HOURLY_WAGE, None)
    try:
        threshold = float(raw)
    except (TypeError, ValueError):
        return None
    return threshold if threshold > 0 else None


def resolve_piece_ot_mode(ds=None) -> str:
    """读计件加班口径（UNIT_PRICE_ADJUST / HOURLY_RATE），默认 UNIT_PRICE_ADJUST。

    口径唯一源 = 控制参数 `attendance_piece_ot_mode`；非法取值回退默认口径（不 block），
    因为口径本身缺省可判定，而加班倍率缺失必须 block（见 compute_piece_ot_premium）。
    """
    from meta.core.parameter_reader import read_parameter
    if ds is None:
        try:
            ds = _data_source()
        except Exception:  # noqa: BLE001 - 配置不可用按默认口径
            return OT_MODE_UNIT_PRICE_ADJUST
    raw = read_parameter(ds, PARAM_OT_MODE, OT_MODE_UNIT_PRICE_ADJUST)
    mode = str(raw or '').strip().upper()
    if mode not in (OT_MODE_UNIT_PRICE_ADJUST, OT_MODE_HOURLY_RATE):
        return OT_MODE_UNIT_PRICE_ADJUST
    return mode


def compute_piece_rate(conn: sqlite3.Connection, tenant_id: int, employee_id: int,
                       period_start: str, period_end: str, *,
                       ds=None) -> Dict[str, Any]:
    """期间计件工资率：rate = Σamount / (Σminutes / 60)，读时派生不落库。

    口径：汇总 CONFIRMED + REVERSED（负数行只冲抵被置 REVERSED 的原记录，
    两者合计为 0；若只取 CONFIRMED 会把已冲正记录重复扣减一次）。
    最低工资三态：命中 → below_min_wage=True + warning_code；未配置 / ≤0 → 不预警。

    Raises:
        ValueError: PIECE_OT_RATE_UNAVAILABLE（期间无计件工时）
    """
    row = conn.execute(
        'SELECT COALESCE(SUM(amount), 0), COALESCE(SUM(minutes), 0) '
        'FROM piece_rate_records '
        'WHERE tenant_id = ? AND employee_id = ? AND status IN (?, ?) '
        '  AND work_date BETWEEN ? AND ?',
        (tenant_id, int(employee_id), STATUS_CONFIRMED, STATUS_REVERSED,
         period_start, period_end),
    ).fetchone()
    amount_total = Decimal(str(row[0] or 0))
    minutes_total = int(row[1] or 0)
    if minutes_total <= 0:
        raise ValueError('PIECE_OT_RATE_UNAVAILABLE')
    rate = float((amount_total / (Decimal(minutes_total) / Decimal(60)))
                 .quantize(_RATE_QUANT, rounding=ROUND_HALF_UP))
    threshold = resolve_min_hourly_wage(_param_ds(conn, ds))
    below = threshold is not None and rate < threshold
    return {
        'amount_total': float(amount_total),
        'minutes_total': minutes_total,
        'rate': rate,
        'min_hourly_wage': threshold,
        'below_min_wage': below,
        'warning_code': WARNING_CODE_BELOW_MIN_WAGE if below else None,
    }


def _operation_qty_mismatches(conn: sqlite3.Connection, tenant_id: int,
                              period_start: str, period_end: str) -> List[Dict[str, Any]]:
    """工序偏差：期间计件净产量（CONFIRMED + REVERSED）≠ 工序 `qty_confirmed`。

    偏差按工序实例聚合，不归属到单个员工（`employee_id` 为 None）；
    容差 0.0001（4 位小数口径）。工序实例缺失（跨库脏引用）跳过。
    """
    rows = conn.execute(
        'SELECT r.work_order_operation_id, COALESCE(SUM(r.good_qty), 0) '
        'FROM piece_rate_records r '
        'WHERE r.tenant_id = ? AND r.work_order_operation_id IS NOT NULL '
        '  AND r.status IN (?, ?) AND r.work_date BETWEEN ? AND ? '
        'GROUP BY r.work_order_operation_id',
        (tenant_id, STATUS_CONFIRMED, STATUS_REVERSED, period_start, period_end),
    ).fetchall()
    warnings: List[Dict[str, Any]] = []
    for operation_id, recorded_qty in rows:
        operation = conn.execute(
            'SELECT o.work_order_id, o.qty_confirmed, o.operation_name '
            'FROM work_order_operations o WHERE o.tenant_id = ? AND o.id = ? LIMIT 1',
            (tenant_id, int(operation_id)),
        ).fetchone()
        if operation is None:
            continue
        recorded = Decimal(str(recorded_qty or 0))
        confirmed = Decimal(str(operation[1] or 0))
        if abs(recorded - confirmed) <= _QTY_TOLERANCE:
            continue
        warnings.append({
            'code': WARNING_CODE_QTY_MISMATCH_OPERATION,
            'severity': WARNING_SEVERITY_WARN,
            'employee_id': None,
            'actual_value': float(recorded),
            'threshold_value': float(confirmed),
            'detail': {
                'period_start': period_start,
                'period_end': period_end,
                'work_order_operation_id': int(operation_id),
                'work_order_id': int(operation[0]) if operation[0] is not None else None,
                'operation_name': operation[2],
                'recorded_qty': float(recorded),
                'confirmed_qty': float(confirmed),
            },
        })
    return warnings


def _shift_date(value: Any, days: int) -> str:
    """日期字符串平移（YYYY-MM-DD），用于突增窗口边界。"""
    return (date.fromisoformat(str(value)[:10]) + timedelta(days=days)).isoformat()


def _spike_settings(ds=None) -> Optional[Dict[str, Any]]:
    """读产量突增控制参数（倍数 / 最小产量 / 窗口天数）；任一缺失或非法 → None。"""
    from meta.core.parameter_reader import read_parameter
    if ds is None:
        try:
            ds = _data_source()
        except Exception:  # noqa: BLE001 - 配置不可用不得打断计件核算
            return None
    try:
        factor = float(read_parameter(ds, PARAM_SPIKE_FACTOR, None))
        min_qty = float(read_parameter(ds, PARAM_SPIKE_MIN_QTY, None))
        window = int(read_parameter(ds, PARAM_SPIKE_WINDOW_DAYS, None))
    except (TypeError, ValueError):
        return None
    if factor <= 1 or min_qty <= 0 or window <= 0:
        return None
    return {'factor': factor, 'min_qty': min_qty, 'window_days': window}


def _qty_spikes(conn: sqlite3.Connection, tenant_id: int,
                period_start: str, period_end: str,
                employee_ids: Sequence[int],
                ds=None) -> List[Dict[str, Any]]:
    """产量突增（PIECE_QTY_SPIKE）：某日产量 > 前 N 日均值 × 倍数 且 ≥ 最小产量。

    口径（spec §12.8.3）:
      · 日产量 = 当日 CONFIRMED + REVERSED 净产量（REVERSED 由负数冲正行抵回）；
      · 基线 = 前 N 日窗口总产量 / N（N = attendance_piece_spike_window_days，
        无报工日按 0 计入）；
      · 基线 ≤ 0（无历史）不预警，避免首个报工日误报；
      · 三参数任一缺失 / 非法 → 不预警（禁止代码兜底常量）。
    """
    settings = _spike_settings(ds)
    if settings is None:
        return []
    ids = sorted({int(v) for v in employee_ids})
    if not ids:
        return []
    window = settings['window_days']
    factor = Decimal(str(settings['factor']))
    min_qty = Decimal(str(settings['min_qty']))
    lookback_start = _shift_date(period_start, -window)
    rows = conn.execute(
        'SELECT employee_id, work_date, COALESCE(SUM(good_qty), 0) '
        'FROM piece_rate_records '
        'WHERE tenant_id = ? AND status IN (?, ?) AND employee_id IN (%s) '
        '  AND work_date BETWEEN ? AND ? '
        'GROUP BY employee_id, work_date' % _in_clause(ids),
        [tenant_id, STATUS_CONFIRMED, STATUS_REVERSED] + ids
        + [lookback_start, period_end],
    ).fetchall()

    by_employee: Dict[int, List[Any]] = {}
    for employee_id, work_date, qty in rows:
        by_employee.setdefault(int(employee_id), []).append(
            (str(work_date)[:10], Decimal(str(qty or 0))))

    warnings: List[Dict[str, Any]] = []
    for employee_id, days in by_employee.items():
        days.sort(key=lambda item: item[0])
        window_total = Decimal('0')
        start_ptr = 0
        for index, (day, qty) in enumerate(days):
            if index > 0:
                window_total += days[index - 1][1]
            lower = _shift_date(day, -window)
            while start_ptr < index and days[start_ptr][0] < lower:
                window_total -= days[start_ptr][1]
                start_ptr += 1
            if day < period_start or day > period_end:
                continue
            baseline = window_total / Decimal(window)
            if baseline <= 0:
                continue
            threshold = (baseline * factor).quantize(
                _AMOUNT_QUANT, rounding=ROUND_HALF_UP)
            if qty <= threshold or qty < min_qty:
                continue
            warnings.append({
                'code': WARNING_CODE_QTY_SPIKE,
                'severity': WARNING_SEVERITY_WARN,
                'employee_id': employee_id,
                'work_date': day,
                'actual_value': float(qty),
                'threshold_value': float(threshold),
                'detail': {
                    'period_start': period_start,
                    'period_end': period_end,
                    'daily_qty': float(qty),
                    'baseline_daily_qty': float(baseline.quantize(
                        _AMOUNT_QUANT, rounding=ROUND_HALF_UP)),
                    'factor': settings['factor'],
                    'window_days': window,
                    'min_qty': settings['min_qty'],
                },
            })
    return warnings


def _duplicate_processes(conn: sqlite3.Connection, tenant_id: int,
                         period_start: str, period_end: str,
                         employee_ids: Sequence[int]) -> List[Dict[str, Any]]:
    """同工序重复计件（PIECE_DUP_PROCESS）：同员工同日同物料同工序 ≥ 2 条确认记录。

    只统计 CONFIRMED（REVERSED 原记录已被负数行冲抵，不应再算作重复）；
    process_code 为空的记录无法判定"同工序"，跳过。
    """
    ids = sorted({int(v) for v in employee_ids})
    if not ids:
        return []
    rows = conn.execute(
        'SELECT employee_id, work_date, item_id, process_code, COUNT(*) AS cnt, '
        '       GROUP_CONCAT(origin_key, \'||\') '
        'FROM piece_rate_records '
        'WHERE tenant_id = ? AND status = ? AND employee_id IN (%s) '
        '  AND work_date BETWEEN ? AND ? AND process_code IS NOT NULL '
        '  AND process_code <> \'\' '
        'GROUP BY employee_id, work_date, item_id, process_code '
        'HAVING COUNT(*) >= 2' % _in_clause(ids),
        [tenant_id, STATUS_CONFIRMED] + ids + [period_start, period_end],
    ).fetchall()
    warnings: List[Dict[str, Any]] = []
    for employee_id, work_date, item_id, process_code, count, origin_keys in rows:
        warnings.append({
            'code': WARNING_CODE_DUP_PROCESS,
            'severity': WARNING_SEVERITY_WARN,
            'employee_id': int(employee_id),
            'work_date': str(work_date)[:10],
            'actual_value': float(count),
            'threshold_value': 1,
            'detail': {
                'period_start': period_start,
                'period_end': period_end,
                'item_id': int(item_id) if item_id is not None else None,
                'process_code': process_code,
                'origin_keys': str(origin_keys or '').split('||'),
            },
        })
    return warnings


def _rule_ambiguities(conn: sqlite3.Connection, tenant_id: int,
                      period_start: str, period_end: str,
                      employee_ids: Sequence[int]) -> List[Dict[str, Any]]:
    """规则歧义（PIECE_RULE_AMBIGUOUS）：期间确认记录按当前规则重匹配出现并列命中。

    记录不落 `work_definition_operation_id`，按 `work_order_operation_id` 反查工序实例；
    匹配结果按 (工序, 物料, 组织, 业务日) 缓存，避免逐条重复加载规则。
    """
    ids = sorted({int(v) for v in employee_ids})
    if not ids:
        return []
    rows = conn.execute(
        'SELECT r.id, r.employee_id, r.work_date, r.item_id, r.org_id, '
        '       r.origin_key, o.work_definition_operation_id '
        'FROM piece_rate_records r '
        'LEFT JOIN work_order_operations o '
        '  ON o.id = r.work_order_operation_id AND o.tenant_id = r.tenant_id '
        'WHERE r.tenant_id = ? AND r.status = ? AND r.employee_id IN (%s) '
        '  AND r.work_date BETWEEN ? AND ?' % _in_clause(ids),
        [tenant_id, STATUS_CONFIRMED] + ids + [period_start, period_end],
    ).fetchall()
    cache: Dict[tuple, List[int]] = {}
    warnings: List[Dict[str, Any]] = []
    for (record_id, employee_id, work_date, item_id, org_id, origin_key,
         operation_id) in rows:
        payload = {
            'work_definition_operation_id': operation_id,
            'item_id': item_id,
            'org_id': org_id,
        }
        key = (operation_id, item_id, org_id, str(work_date)[:10])
        if key not in cache:
            matched = _match_rules(conn, tenant_id, payload, work_date)
            cache[key] = ([int(c['rule_id']) for c in matched['candidates']]
                          if WARNING_CODE_RULE_AMBIGUOUS in matched['warning_codes']
                          else [])
        rule_ids = cache[key]
        if not rule_ids:
            continue
        warnings.append({
            'code': WARNING_CODE_RULE_AMBIGUOUS,
            'severity': WARNING_SEVERITY_WARN,
            'employee_id': int(employee_id),
            'work_date': str(work_date)[:10],
            'actual_value': float(len(rule_ids)),
            'threshold_value': 1,
            'detail': {
                'period_start': period_start,
                'period_end': period_end,
                'record_id': int(record_id),
                'origin_key': origin_key,
                'candidate_rule_ids': rule_ids,
            },
        })
    return warnings


def list_piece_rate_warnings(conn: sqlite3.Connection, tenant_id: int,
                             period_start: str, period_end: str,
                             employee_ids: Optional[Iterable[int]] = None,
                             *, ds=None) -> List[Dict[str, Any]]:
    """期间计件稽核预警（读时派生 DTO）。

    覆盖 5 个稽核码：最低工资 / 产量突增 / 同工序重复计件 / 规则歧义（员工维度），
    以及产量与工序确认量不一致（工序实例维度，`employee_id` 为 None）。
    无计件工时的员工（PIECE_OT_RATE_UNAVAILABLE）跳过，不产生预警。
    落库副本由 :func:`save_piece_rate_warnings` 写 `piece_rate_warnings`（T10）。
    """
    sql = ('SELECT DISTINCT employee_id FROM piece_rate_records '
           'WHERE tenant_id = ? AND status IN (?, ?) AND work_date BETWEEN ? AND ?')
    params: List[Any] = [tenant_id, STATUS_CONFIRMED, STATUS_REVERSED,
                         period_start, period_end]
    scope = None if employee_ids is None else {int(v) for v in employee_ids}
    if scope is not None:
        if not scope:
            return []
        sql += '  AND employee_id IN (%s)' % _in_clause(sorted(scope))
        params.extend(sorted(scope))
    rows = conn.execute(sql, params).fetchall()

    warnings: List[Dict[str, Any]] = []
    param_ds = _param_ds(conn, ds)
    threshold = resolve_min_hourly_wage(param_ds)
    for row in rows:
        employee_id = int(row[0])
        try:
            result = compute_piece_rate(conn, tenant_id, employee_id,
                                        period_start, period_end, ds=param_ds)
        except ValueError:
            continue
        if not result['below_min_wage']:
            continue
        warnings.append({
            'code': WARNING_CODE_BELOW_MIN_WAGE,
            'severity': WARNING_SEVERITY_WARN,
            'employee_id': employee_id,
            'actual_value': result['rate'],
            'threshold_value': threshold,
            'detail': {
                'period_start': period_start,
                'period_end': period_end,
                'amount_total': result['amount_total'],
                'minutes_total': result['minutes_total'],
            },
        })
    warnings.extend(_operation_qty_mismatches(conn, tenant_id,
                                              period_start, period_end))
    involved = [int(row[0]) for row in rows]
    warnings.extend(_qty_spikes(conn, tenant_id, period_start, period_end,
                                involved, ds=param_ds))
    warnings.extend(_duplicate_processes(conn, tenant_id,
                                         period_start, period_end, involved))
    warnings.extend(_rule_ambiguities(conn, tenant_id,
                                      period_start, period_end, involved))
    warnings.sort(key=lambda w: (w['employee_id'] or 0, w['code'],
                                 str(w.get('work_date') or '')))
    return warnings


def save_piece_rate_warnings(conn: sqlite3.Connection, tenant_id: int, batch_id: int,
                             period_start: str, period_end: str,
                             warnings: Sequence[Dict[str, Any]]) -> int:
    """把当期预警落 `piece_rate_warnings`（批次展示快照的库内副本）。

    每次 build 按 batch_id 先删后插，全量覆盖（不累积）；
    批次表 warning_json 与库内副本同源同批写入，二者保持一致（T10）。
    """
    conn.execute(
        'DELETE FROM piece_rate_warnings WHERE tenant_id = ? AND batch_id = ?',
        (tenant_id, int(batch_id)),
    )
    stamp = now_str()
    for warning in warnings:
        conn.execute(
            'INSERT INTO piece_rate_warnings (tenant_id, period_start, period_end, '
            'batch_id, employee_id, work_date, code, severity, actual_value, '
            'threshold_value, detail_json, created_at) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (tenant_id, period_start, period_end, int(batch_id),
             warning.get('employee_id'), warning.get('work_date'), warning['code'],
             warning.get('severity') or WARNING_SEVERITY_WARN,
             warning.get('actual_value'), warning.get('threshold_value'),
             json.dumps(warning.get('detail') or {}, ensure_ascii=False,
                        sort_keys=True), stamp),
        )
    return len(warnings)


def compute_overtime_amount(hourly_rate: float, ot_minutes: int,
                            ot_type: str = 'WEEKDAY') -> float:
    """加班费 = (ot_minutes / 60) × rate × ot_rate；ot_rate 未配置用内置默认。"""
    factor = _OT_RATE_DEFAULT.get(str(ot_type or 'WEEKDAY'), _OT_RATE_DEFAULT['WEEKDAY'])
    amount = (Decimal(int(ot_minutes or 0)) / Decimal(60)) * Decimal(str(hourly_rate)) * factor
    return float(amount.quantize(_AMOUNT_QUANT, rounding=ROUND_HALF_UP))


def build_piece_rate_lines(conn: sqlite3.Connection, tenant_id: int, batch_id: int,
                           period_start: str, period_end: str) -> List[Dict[str, Any]]:
    """生成计件导出行 DTO（只产 DTO，不写库）。

    聚合粒度：员工 × 薪资项一行；负数额与金额参与同键求和自然冲抵
    （汇总 CONFIRMED + REVERSED：被冲正原记录与其负数行互相抵消为 0）。
    补发行（source_type=RETRO）单独汇总到 ATT_PIECE_RATE_RETRO，
    避免与当期计件主项混在一起，历史期间仍保持原金额。
    无已确认记录时返回空列表（不定义错误码）。
    """
    rows = conn.execute(
        'SELECT employee_id, source_type, COALESCE(SUM(good_qty), 0), '
        '       COALESCE(SUM(amount), 0), MIN(id) '
        'FROM piece_rate_records '
        'WHERE tenant_id = ? AND status IN (?, ?) AND work_date BETWEEN ? AND ? '
        'GROUP BY employee_id, source_type '
        'ORDER BY employee_id, source_type',
        (tenant_id, STATUS_CONFIRMED, STATUS_REVERSED, period_start, period_end),
    ).fetchall()
    lines: List[Dict[str, Any]] = []
    for employee_id, source_type, quantity, amount, first_id in rows:
        retro = str(source_type) == SOURCE_TYPE_RETRO
        lines.append({
            'employee_id': int(employee_id),
            'item_code': ITEM_PIECE_RATE_RETRO if retro else ITEM_PIECE_RATE_AMOUNT,
            'quantity': float(quantity or 0),
            'unit': UNIT_PIECE,
            'amount': float(amount or 0),
            'source_type': SOURCE_TYPE_PIECE_RECORD,
            'source_id': int(first_id),
        })
    return lines


# ---------------------------------------------------------------------------
# T7 计件加班加成（UNIT_PRICE_ADJUST 口径）
# ---------------------------------------------------------------------------

def _resolve_attendance_group_id(conn: sqlite3.Connection, tenant_id: int,
                                 employee_id: int, work_date: str) -> Optional[int]:
    """员工在该日所属考勤组（按生效区间取最新一条）。"""
    row = conn.execute(
        'SELECT gm.group_id FROM attendance_group_members gm '
        'WHERE gm.tenant_id = ? AND gm.employee_id = ? '
        '  AND (gm.effective_from IS NULL OR date(gm.effective_from) <= ?) '
        '  AND (gm.effective_to IS NULL OR date(gm.effective_to) >= ?) '
        'ORDER BY gm.effective_from DESC, gm.id DESC LIMIT 1',
        (tenant_id, int(employee_id), work_date, work_date),
    ).fetchone()
    return int(row[0]) if row is not None and row[0] is not None else None


def _load_ot_rates(conn: sqlite3.Connection, tenant_id: int, employee_id: int,
                   work_date: str) -> Dict[str, float]:
    """读员工所属考勤组的加班倍率（ot_rates JSON）；缺失 / 非法 → 空字典。

    空字典由调用方判定为 PIECE_OT_RATE_MISSING，这里不做任何默认值兜底。
    """
    group_id = _resolve_attendance_group_id(conn, tenant_id, employee_id, work_date)
    if group_id is None:
        return {}
    row = conn.execute(
        'SELECT wts.ot_rates FROM attendance_groups g '
        'JOIN attendance_work_time_systems wts ON wts.id = g.work_time_system_id '
        '  AND wts.tenant_id = g.tenant_id '
        'WHERE g.tenant_id = ? AND g.id = ? LIMIT 1',
        (tenant_id, group_id),
    ).fetchone()
    if row is None or row[0] in (None, ''):
        return {}
    raw = row[0]
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return {}
    if not isinstance(raw, dict):
        return {}
    rates: Dict[str, float] = {}
    for key, value in raw.items():
        try:
            rates[str(key).strip().upper()] = float(value)
        except (TypeError, ValueError):
            continue
    return rates


def piece_minutes_by_employee(conn: sqlite3.Connection, tenant_id: int,
                              employee_id: int, period_start: str,
                              period_end: str) -> float:
    """期间计件工时（分钟）：口径与 compute_piece_rate 一致（CONFIRMED + REVERSED）。"""
    row = conn.execute(
        'SELECT COALESCE(SUM(minutes), 0) FROM piece_rate_records '
        'WHERE tenant_id = ? AND employee_id = ? AND status IN (?, ?) '
        '  AND work_date BETWEEN ? AND ?',
        (tenant_id, int(employee_id), STATUS_CONFIRMED, STATUS_REVERSED,
         period_start, period_end),
    ).fetchone()
    return float(row[0] or 0)


def compute_piece_ot_premium(conn: sqlite3.Connection, tenant_id: int,
                             employee_id: int, period_start: str,
                             period_end: str, *, ds=None) -> Dict[str, Any]:
    """计件加班加成（按日 × 加班类型切分，只产 DTO）。

    口径（spec §12.8.3）：
      premium = Σ_日 Σ_类型 当日计件金额 × min(1, 该类加班分钟 / 当日出勤分钟) × (倍率 - 1)

    · 当日计件金额只取 CONFIRMED（冲正对为 REVERSED + 负数 CONFIRMED，自然抵消）；
    · 出勤分钟取 attendance_daily_results.worked_minutes，加班分钟取
      overtime_records.approved_minutes（均只看当天，跨天不摊）；
    · 倍率唯一源 = attendance_work_time_systems.ot_rates；缺失 → ValueError
      PIECE_OT_RATE_MISSING（block），禁止代码静默 1.5/2/3；
    · HOURLY_RATE 口径（回滚开关）直接返回 0，不生成加成行。

    Returns:
        {'mode', 'premium', 'details': [{work_date, ot_type, day_amount,
         ot_minutes, worked_minutes, factor, premium}]}
    """
    mode = resolve_piece_ot_mode(_param_ds(conn, ds))
    result: Dict[str, Any] = {'mode': mode, 'premium': 0.0, 'details': []}
    if mode != OT_MODE_UNIT_PRICE_ADJUST:
        return result

    day_amounts: Dict[str, Decimal] = {}
    for work_date, amount in conn.execute(
            'SELECT work_date, COALESCE(SUM(amount), 0) FROM piece_rate_records '
            'WHERE tenant_id = ? AND employee_id = ? AND status = ? '
            '  AND work_date BETWEEN ? AND ? GROUP BY work_date',
            (tenant_id, int(employee_id), STATUS_CONFIRMED,
             period_start, period_end)).fetchall():
        value = Decimal(str(amount or 0))
        if value > 0:
            day_amounts[str(work_date)] = value
    if not day_amounts:
        return result

    worked_map: Dict[str, Decimal] = {}
    for work_date, minutes in conn.execute(
            'SELECT work_date, COALESCE(SUM(worked_minutes), 0) '
            'FROM attendance_daily_results '
            'WHERE tenant_id = ? AND employee_id = ? AND work_date BETWEEN ? AND ? '
            'GROUP BY work_date',
            (tenant_id, int(employee_id), period_start, period_end)).fetchall():
        worked_map[str(work_date)] = Decimal(str(minutes or 0))

    ot_rows = conn.execute(
        'SELECT work_date, ot_type, COALESCE(SUM(approved_minutes), 0) '
        'FROM overtime_records '
        'WHERE tenant_id = ? AND employee_id = ? AND status = ? '
        '  AND work_date BETWEEN ? AND ? GROUP BY work_date, ot_type',
        (tenant_id, int(employee_id), STATUS_CONFIRMED,
         period_start, period_end)).fetchall()

    details: List[Dict[str, Any]] = []
    total = Decimal('0')
    rates_by_day: Dict[str, Dict[str, float]] = {}
    for work_date, ot_type, ot_minutes in ot_rows:
        day_key = str(work_date)
        day_amount = day_amounts.get(day_key)
        if day_amount is None:
            continue
        worked = worked_map.get(day_key, Decimal('0'))
        if worked <= 0:
            continue
        ot_minutes_value = Decimal(str(ot_minutes or 0))
        if ot_minutes_value <= 0:
            continue
        if day_key not in rates_by_day:
            rates_by_day[day_key] = _load_ot_rates(conn, tenant_id, employee_id, day_key)
        rates = rates_by_day[day_key]
        type_key = str(ot_type or '').strip().upper()
        factor = rates.get(type_key)
        if factor is None or factor <= 0:
            raise ValueError(ERROR_OT_RATE_MISSING)
        share = min(Decimal('1'), ot_minutes_value / worked)
        premium = day_amount * share * (Decimal(str(factor)) - Decimal('1'))
        total += premium
        details.append({
            'work_date': day_key,
            'ot_type': type_key,
            'day_amount': float(day_amount),
            'ot_minutes': float(ot_minutes_value),
            'worked_minutes': float(worked),
            'factor': float(factor),
            'premium': float(premium.quantize(_AMOUNT_QUANT, rounding=ROUND_HALF_UP)),
        })
    result['premium'] = float(total.quantize(_AMOUNT_QUANT, rounding=ROUND_HALF_UP))
    result['details'] = details
    return result


def build_piece_ot_premium_lines(conn: sqlite3.Connection, tenant_id: int,
                                 period_start: str, period_end: str,
                                 employee_ids: Iterable[int], *,
                                 ds=None) -> List[Dict[str, Any]]:
    """批量生成 ATT_PIECE_OT_PREMIUM 行 DTO（一人一期一行，只产 DTO）。

    加成 ≤ 0 的员工不出行（含 HOURLY_RATE 口径）；倍率缺失时抛
    PIECE_OT_RATE_MISSING，整批 block。
    """
    lines: List[Dict[str, Any]] = []
    for employee_id in employee_ids:
        data = compute_piece_ot_premium(conn, tenant_id, int(employee_id),
                                        period_start, period_end, ds=ds)
        amount = float(data['premium'] or 0)
        if amount <= 0:
            continue
        lines.append({
            'employee_id': int(employee_id),
            'item_code': ITEM_PIECE_OT_PREMIUM,
            'quantity': 1.0,
            'unit': UNIT_AMOUNT,
            'amount': amount,
            'source_type': SOURCE_TYPE_PIECE_RECORD,
            'source_id': None,
        })
    return lines


# ---------------------------------------------------------------------------
# action_runtime 适配层（动作信封 → 参数归一 → 事务边界）
# ---------------------------------------------------------------------------

def _data_source():
    from meta.core.datasource import get_data_source
    from meta.core.db_path import get_meta_db_path
    return get_data_source('sqlite', database=get_meta_db_path())


def _run_in_transaction(work):
    ds = _data_source()
    ds.begin_transaction()
    try:
        result = work(ds)
        ds.commit()
        return result
    except Exception:
        ds.rollback()
        raise


def _tenant_id() -> int:
    from meta.core.tenant_context import current_tenant_id
    return int(current_tenant_id())


def _ids_from_params(params) -> List[int]:
    raw = (params or {}).get('ids')
    if raw:
        return [int(i) for i in raw]
    single = (params or {}).get('id')
    if single in (None, ''):
        single = (params or {}).get('piece_rate_record_id')
    try:
        return [int(single)]
    except (TypeError, ValueError):
        raise ValueError('PIECE_RECORD_IDS_REQUIRED')


def confirm_handler(params, context=None):
    """批量确认计件记录（幂等：仅 DRAFT 可确认，其余报 PIECE_RECORD_NOT_DRAFT）。"""
    from meta.core.action_kernel import failure_from_exception, success
    try:
        tenant_id = _tenant_id()
        record_ids = _ids_from_params(params)
        result = _run_in_transaction(
            lambda ds: confirm_records(ds, tenant_id, record_ids))
        return success(dict(result), '计件记录已确认')
    except PieceQtyLimitError as exc:
        # 超上限回执：assigned_qty / used_qty / incoming_qty 随失败信封返回
        return failure_from_exception(exc, 'PIECE_RATE_FAILED', receipt=exc.receipt)
    except Exception as exc:  # noqa: BLE001 - 动作统一转失败信封
        return failure_from_exception(exc, 'PIECE_RATE_FAILED')


def reverse_handler(params, context=None):
    """冲正计件记录（原记录 REVERSED + 生成负数 CONFIRMED 行，写审计原因）。"""
    from meta.core.action_kernel import failure_from_exception, success
    try:
        tenant_id = _tenant_id()
        record_ids = _ids_from_params(params)
        reason = (params or {}).get('reason')
        result = _run_in_transaction(
            lambda ds: reverse_record(ds, tenant_id, record_ids[0], reason))
        return success(dict(result), '计件记录已冲正')
    except Exception as exc:  # noqa: BLE001
        return failure_from_exception(exc, 'PIECE_RATE_FAILED')