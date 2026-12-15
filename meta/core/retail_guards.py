# -*- coding: utf-8 -*-
"""[R1.5 2026-12-14] 零售（D11）声明式守卫实现（D-R32）。

用途：拦截**绕过服务层直接写表**的通用 CRUD 路径（``crud_create`` / ``crud_update``）。
正常业务路径由服务层（``store_shift_service`` / ``cash_drawer_service``）承担——
服务层仍是「能否开班 / 关班 / 开箱」的判定 SSOT（``is_store_open`` /
``cash_totals``）；本模块只复刻**阻塞性事实**，不承载营业日历 / 营业日换算等
业务口径（那些只在服务层判定）。

纪律（与 ``guard_registry`` 一致）：
  · 守卫只读，不写任何业务表；
  · 表 / 列缺失（精简测试夹具）一律 fail-open，由服务层测试保证真库行为；
  · 注册在 ``guard_registry`` 导入末尾触发，保证 YAML 加载期守卫名可解析。
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any, Dict, List, Mapping, Optional, Sequence

from meta.core.coercion import as_bool, as_int, now_str
from meta.core.guard_registry import GuardContext, GuardResult, register
from meta.core.tenant_context import current_tenant_id as tenant_id

RETAIL_SHIFT_INVALID = 'RETAIL_SHIFT_INVALID'
RETAIL_SHIFT_CLOSE_BLOCKED = 'RETAIL_SHIFT_CLOSE_BLOCKED'
RETAIL_DECLARATION_INVALID = 'RETAIL_DECLARATION_INVALID'
RETAIL_DRAWER_INVALID = 'RETAIL_DRAWER_INVALID'
RETAIL_DRAWER_CLOSE_INVALID = 'RETAIL_DRAWER_CLOSE_INVALID'
RETAIL_RECEIPT_NOTE_INVALID = 'RETAIL_RECEIPT_NOTE_INVALID'
RETAIL_PROMOTION_PUBLISH_INVALID = 'RETAIL_PROMOTION_PUBLISH_INVALID'
RETAIL_CLEARANCE_APPLY_INVALID = 'RETAIL_CLEARANCE_APPLY_INVALID'
RETAIL_STORE_PRICE_INVALID = 'RETAIL_STORE_PRICE_INVALID'
RETAIL_TXN_SUBMIT_INVALID = 'RETAIL_TXN_SUBMIT_INVALID'
RETAIL_TXN_VOID_INVALID = 'RETAIL_TXN_VOID_INVALID'
RETAIL_DAY_CLOSE_LOCKED = 'RETAIL_DAY_CLOSE_LOCKED'
RETAIL_DAY_CLOSE_SHIFT_OPEN = 'RETAIL_DAY_CLOSE_SHIFT_OPEN'
RETAIL_DAY_CLOSE_DECLARATION_MISSING = 'RETAIL_DAY_CLOSE_DECLARATION_MISSING'
RETAIL_DAY_CLOSE_DRAWER_MISSING = 'RETAIL_DAY_CLOSE_DRAWER_MISSING'
RETAIL_DAY_CLOSE_DRAWER_AMBIGUOUS = 'RETAIL_DAY_CLOSE_DRAWER_AMBIGUOUS'
RETAIL_DAY_CLOSE_TXN_IN_TRANSIT = 'RETAIL_DAY_CLOSE_TXN_IN_TRANSIT'
RETAIL_DAY_CLOSE_VARIANCE_UNAPPROVED = 'RETAIL_DAY_CLOSE_VARIANCE_UNAPPROVED'
RETAIL_RETURN_INVALID = 'RETAIL_RETURN_INVALID'
RETAIL_RETURN_POST_INVALID = 'RETAIL_RETURN_POST_INVALID'
RETAIL_RETURN_REVERSE_INVALID = 'RETAIL_RETURN_REVERSE_INVALID'

#: 退货（R5）状态与处置字面量（与 YAML / v575 seed / DDL CHECK 一致）
RETURN_STATUSES = frozenset({
    'draft', 'pending_approval', 'approved', 'posted', 'rejected', 'reversed',
})
RETURN_APPROVAL_STATUSES = frozenset({'approved', 'posted'})
RETURN_DISPOSITIONS = frozenset({
    'restock', 'repair', 'scrap', 'return_to_vendor',
    'return_to_customer', 'none',
})

SHIFT_ACTIVE_STATUSES = frozenset({'open', 'suspended'})
SHIFT_TERMINAL_STATUSES = frozenset({'closed', 'voided'})
SHIFT_STATUSES = frozenset({
    'open', 'suspended', 'blind_closed', 'closed', 'voided',
})
DECLARATION_TYPES = frozenset({'start_amount', 'tender_declaration'})

STATUS_OPEN = 'open'
STATUS_CLOSED = 'closed'
STATUS_BLIND_CLOSED = 'blind_closed'

RECEIPT_NOTE_DRAFT = 'draft'
RECEIPT_NOTE_CONFIRMED = 'confirmed'
RECEIPT_NOTE_DISPUTED = 'disputed'
RECEIPT_NOTE_STATUSES = frozenset({
    RECEIPT_NOTE_DRAFT, RECEIPT_NOTE_CONFIRMED, RECEIPT_NOTE_DISPUTED,
})

#: 促销 / 日清（R3）状态字面量：与 YAML enum_values、v566 seed、DDL CHECK 一致
PROMOTION_ACTIVE = 'active'
PROMOTION_PUBLISHABLE_STATUSES = frozenset({'approved'})
CLEARANCE_APPROVED = 'approved'
CLEARANCE_EXECUTED = 'executed'

#: 门店价格管控三档（store_price_control_mode 枚举）
PRICE_CONTROL_CENTRAL = 'central'
PRICE_CONTROL_STORE = 'store'
PRICE_CONTROL_STORE_RANGE = 'store_range'

#: POS 交易（R4）状态字面量：与 YAML enum_values、v568 seed、DDL CHECK 一致
TXN_STATUS_POSTED = 'posted'
TXN_STATUS_VOIDED = 'voided'
TXN_STATUSES = frozenset({'draft', 'suspended', 'posted', 'voided'})

AMOUNT_EPS = 1e-4


def _to_float(value: Any) -> float:
    try:
        return float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _to_int(value: Any) -> int:
    return as_int(value, default=0)


def _text(value: Any) -> str:
    return str(value or '').strip()


def _scoped_load_one(ctx: GuardContext, sql: str,
              params: Sequence[Any]) -> Optional[Dict[str, Any]]:
    """单行查询；表 / 列缺失返回 ``None``（fail-open），无记录返回 ``{}``。"""
    try:
        rows = ctx.query(sql, params)
    except Exception:  # noqa: BLE001 - 精简夹具缺表
        return None
    return dict(rows[0]) if rows else {}


def _scoped_count(ctx: GuardContext, sql: str,
           params: Sequence[Any]) -> Optional[int]:
    """计数查询；表缺失返回 ``None``（fail-open）。"""
    row = _scoped_load_one(ctx, sql, params)
    if row is None:
        return None
    return int(row.get('n') or 0)


def _scoped_load_all(ctx: GuardContext, sql: str,
              params: Sequence[Any]) -> Optional[List[Dict[str, Any]]]:
    """多行查询；表 / 列缺失返回 ``None``（fail-open），空结果返回 ``[]``。"""
    try:
        return [dict(row) for row in ctx.query(sql, params)]
    except Exception:  # noqa: BLE001 - 精简夹具缺表
        return None


def _json_list(value: Any) -> List[Any]:
    """json 列可能是已解析数组或文本；非数组一律视为空（档位未声明）。"""
    if isinstance(value, list):
        return value
    if not value:
        return []
    try:
        loaded = json.loads(value)
    except (TypeError, ValueError):
        return []
    return loaded if isinstance(loaded, list) else []


def _json_dict(value: Any) -> Dict[str, Any]:
    """json 键列可能是已解析对象或文本；非对象一律视为空。"""
    if isinstance(value, dict):
        return value
    if not value:
        return {}
    try:
        loaded = json.loads(value)
    except (TypeError, ValueError):
        return {}
    return loaded if isinstance(loaded, dict) else {}


def _optional_float(value: Any) -> Optional[float]:
    if value is None or str(value).strip() == '':
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _base_price_of(ctx: GuardContext, data: Mapping,
                   item_id: int) -> Optional[float]:
    """同价目表中「只含 item_id 键」的物料基础价（门店价区间校验的基准）。"""
    table_id = _to_int(data.get('rate_table_id'))
    if not item_id or not table_id:
        return None
    rows = _scoped_load_all(
        ctx, "SELECT keys, value, rate FROM rate_records "
             "WHERE rate_table_id = ? AND status = 'active'", [table_id])
    if not rows:
        return None
    for row in rows:
        keys = _json_dict(row.get('keys'))
        if _to_int(keys.get('location_id')):
            continue
        if _to_int(keys.get('item_id')) != item_id:
            continue
        raw = row.get('value') if row.get('value') is not None else row.get('rate')
        return _optional_float(raw)
    return None


def _item_cost(ctx: GuardContext, item_id: int) -> Optional[float]:
    """物料成本（用于 min_margin_pct）；成本列缺失返回 ``None``（不猜）。"""
    row = _scoped_load_one(ctx, 'SELECT * FROM items WHERE id = ?', [item_id])
    if not row:
        return None
    for column in ('standard_cost', 'moving_average_cost', 'last_cost'):
        cost = _optional_float(row.get(column))
        if cost is not None:
            return cost
    return None


def _force_without_reason(data: Mapping, field_name: str = 'force') -> bool:
    return bool(as_bool(data.get('force'))) and not _text(
        data.get('force_reason'))


# --------------------------------------------------------------------- 班次
@register('retail_shift_open')
def retail_shift_open(ctx: GuardContext) -> GuardResult:
    """开班：门店 profile 有效、收银台归属且启用、新建状态只能 open。"""
    data = ctx.effective_data
    store_id = _to_int(data.get('store_id'))
    register_id = _to_int(data.get('register_id'))
    if not store_id:
        return GuardResult.fail('开班必须指定门店', 'store_id',
                                RETAIL_SHIFT_INVALID)
    if not register_id:
        return GuardResult.fail('开班必须指定收银台', 'register_id',
                                RETAIL_SHIFT_INVALID)

    status = _text(data.get('status')) or STATUS_OPEN
    if status != STATUS_OPEN:
        return GuardResult.fail(
            '班次新建状态只能为 open（当前 %r）' % status, 'status',
            RETAIL_SHIFT_INVALID)
    if _force_without_reason(data):
        return GuardResult.fail('强制开班必须填写 force_reason', 'force_reason',
                                RETAIL_SHIFT_INVALID)

    profile = _scoped_load_one(
        ctx, 'SELECT id, status FROM store_profiles WHERE location_id = ?',
        [store_id])
    if profile is None:
        return GuardResult.pass_()  # 夹具缺表
    if not profile:
        return GuardResult.fail(
            '门店 %s 未配置经营属性，不能开班次 / 建交易' % store_id,
            'store_id', RETAIL_SHIFT_INVALID)
    if _text(profile.get('status')) != 'active':
        return GuardResult.fail(
            '门店 %s 经营状态为 %s，不能开班次'
            % (store_id, profile.get('status')),
            'store_id', RETAIL_SHIFT_INVALID)

    register = _scoped_load_one(
        ctx, 'SELECT id, store_id, status FROM store_cash_registers '
        'WHERE id = ?', [register_id])
    if register is None:
        return GuardResult.pass_()
    if not register:
        return GuardResult.fail('收银台 %s 不存在' % register_id, 'register_id',
                                RETAIL_SHIFT_INVALID)
    if _to_int(register.get('store_id')) != store_id:
        return GuardResult.fail(
            '收银台 %s 不属于门店 %s' % (register_id, store_id), 'register_id',
            RETAIL_SHIFT_INVALID)
    if _text(register.get('status')) != 'active':
        return GuardResult.fail('收银台 %s 已停用' % register_id, 'register_id',
                                RETAIL_SHIFT_INVALID)
    return GuardResult.pass_()


@register('retail_shift_close')
def retail_shift_close(ctx: GuardContext) -> GuardResult:
    """关班：终态不可回退；盲关要求无待过账；关账要求现金盘点已声明。"""
    data = ctx.effective_data
    old_status = _text((ctx.old_data or {}).get('status'))
    target = _text(data.get('status'))
    if not target or target == old_status:
        return GuardResult.pass_()
    if target not in SHIFT_STATUSES:
        return GuardResult.pass_()  # 枚举由元数据 / 服务层负责
    if old_status in SHIFT_TERMINAL_STATUSES:
        return GuardResult.fail(
            '班次处于终态 %s，不能改为 %s' % (old_status, target), 'status',
            RETAIL_SHIFT_CLOSE_BLOCKED)
    if target not in (STATUS_BLIND_CLOSED, STATUS_CLOSED):
        return GuardResult.pass_()
    if _force_without_reason(data):
        return GuardResult.fail('强制关班必须填写 force_reason', 'force_reason',
                                RETAIL_SHIFT_CLOSE_BLOCKED)

    shift_id = _to_int(ctx.row_id) or _to_int(data.get('id'))
    if not shift_id:
        return GuardResult.pass_()

    if target == STATUS_BLIND_CLOSED:
        pending = _scoped_count(
            ctx,
            "SELECT COUNT(*) AS n FROM retail_transactions "
            "WHERE shift_id = ? AND posting_state = 'pending'", [shift_id])
        if pending is None:
            return GuardResult.pass_()
        if pending and not as_bool(data.get('force')):
            return GuardResult.fail(
                '班次 %s 仍有 %s 笔待过账交易，不能盲关（如需强制请带 force）'
                % (shift_id, pending),
                'status', RETAIL_SHIFT_CLOSE_BLOCKED)
        return GuardResult.pass_()

    declared = _scoped_count(
        ctx,
        "SELECT COUNT(*) AS n FROM store_shift_declarations "
        "WHERE shift_id = ? AND type = 'tender_declaration' "
        "AND tender_type = 'cash'", [shift_id])
    if declared is None:
        return GuardResult.pass_()
    if not declared:
        return GuardResult.fail(
            '班次 %s 缺少现金盘点声明（tender_declaration + cash），不能关账'
            % shift_id, 'status', RETAIL_SHIFT_CLOSE_BLOCKED)
    return GuardResult.pass_()


# --------------------------------------------------------------------- 声明
@register('retail_declaration_add')
def retail_declaration_add(ctx: GuardContext) -> GuardResult:
    """声明：起始金额每班一次且早于首笔 posted；盲关后补录必须写 note。"""
    data = ctx.effective_data
    shift_id = _to_int(data.get('shift_id'))
    declaration_type = _text(data.get('type'))
    if not shift_id or declaration_type not in DECLARATION_TYPES:
        return GuardResult.pass_()  # 必填 / 枚举由元数据与服务层负责

    shift = _scoped_load_one(ctx, 'SELECT id, status FROM store_shifts WHERE id = ?',
                      [shift_id])
    if shift is None:
        return GuardResult.pass_()
    if not shift:
        return GuardResult.fail('班次 %s 不存在' % shift_id, 'shift_id',
                                RETAIL_DECLARATION_INVALID)

    status = _text(shift.get('status'))
    if status in SHIFT_TERMINAL_STATUSES:
        return GuardResult.fail(
            '班次 %s 处于 %s，不能追加声明' % (shift_id, status), 'shift_id',
            RETAIL_DECLARATION_INVALID)
    if status == STATUS_BLIND_CLOSED and not _text(data.get('note')):
        return GuardResult.fail('盲关后补录声明必须填写 note', 'note',
                                RETAIL_DECLARATION_INVALID)
    if status != STATUS_BLIND_CLOSED and as_bool(data.get('is_post_blind')):
        return GuardResult.fail(
            '班次 %s 尚未盲关，不能标记 post_blind' % shift_id,
            'is_post_blind', RETAIL_DECLARATION_INVALID)

    if declaration_type == 'start_amount':
        exists = _scoped_count(
            ctx,
            "SELECT COUNT(*) AS n FROM store_shift_declarations "
            "WHERE shift_id = ? AND type = 'start_amount'", [shift_id])
        if exists is None:
            return GuardResult.pass_()
        if exists:
            return GuardResult.fail(
                '班次 %s 已有初始金额声明（每班恰好一次）' % shift_id, 'type',
                RETAIL_DECLARATION_INVALID)
        first = _scoped_load_one(
            ctx,
            "SELECT MIN(occurred_at) AS first_at FROM retail_transactions "
            "WHERE shift_id = ? AND status = 'posted'", [shift_id])
        if first is None:
            return GuardResult.pass_()
        declared_at = _text(data.get('declared_at'))
        first_at = _text(first.get('first_at'))
        if declared_at and first_at and declared_at > first_at:
            return GuardResult.fail(
                '起始金额必须早于首笔 posted 交易（%s）' % first_at,
                'declared_at', RETAIL_DECLARATION_INVALID)
        return GuardResult.pass_()

    if not _text(data.get('tender_type')):
        return GuardResult.fail('支付方式声明缺少 tender_type', 'tender_type',
                                RETAIL_DECLARATION_INVALID)
    return GuardResult.pass_()


# ------------------------------------------------------------------- 钱箱
@register('retail_drawer_open')
def retail_drawer_open(ctx: GuardContext) -> GuardResult:
    """开箱：备用金只读派生、班次须 open（或强制）、同班次最多一个未关会话。"""
    data = ctx.effective_data
    if data.get('opening_float') not in (None, ''):
        return GuardResult.fail(
            'opening_float 为派生快照，只能由 start_amount 声明回填（D-R22）',
            'opening_float', RETAIL_DRAWER_INVALID)

    shift_id = _to_int(data.get('shift_id'))
    if not shift_id:
        return GuardResult.fail('必须指定班次', 'shift_id',
                                RETAIL_DRAWER_INVALID)

    forced = as_bool(data.get('is_forced_open'))
    if forced and not _text(data.get('force_reason')):
        return GuardResult.fail(
            '手工开钱箱必须填写 force_reason（D-R18）', 'force_reason',
            RETAIL_DRAWER_INVALID)

    shift = _scoped_load_one(
        ctx, 'SELECT id, store_id, status FROM store_shifts WHERE id = ?',
        [shift_id])
    if shift is None:
        return GuardResult.pass_()
    if not shift:
        return GuardResult.fail('班次 %s 不存在' % shift_id, 'shift_id',
                                RETAIL_DRAWER_INVALID)
    shift_status = _text(shift.get('status'))
    if not forced and shift_status != STATUS_OPEN:
        return GuardResult.fail(
            '班次 %s 处于 %s，不能开钱箱' % (shift_id, shift_status),
            'shift_id', RETAIL_DRAWER_INVALID)

    store_id = _to_int(data.get('store_id')) or _to_int(shift.get('store_id'))
    shift_store_id = _to_int(shift.get('store_id'))
    if shift_store_id and store_id != shift_store_id:
        return GuardResult.fail(
            '钱箱门店 %s 与班次门店 %s 不一致' % (store_id, shift_store_id),
            'store_id', RETAIL_DRAWER_INVALID)

    opened = _scoped_count(
        ctx,
        "SELECT COUNT(*) AS n FROM cash_drawer_sessions "
        "WHERE shift_id = ? AND status = 'open'", [shift_id])
    if opened is None:
        return GuardResult.pass_()
    if opened:
        return GuardResult.fail('班次 %s 已有未关闭的钱箱会话' % shift_id,
                                'shift_id', RETAIL_DRAWER_INVALID)
    return GuardResult.pass_()


@register('retail_drawer_close')
def retail_drawer_close(ctx: GuardContext) -> GuardResult:
    """关箱：实点必填且非负，只有 open 会话可关。"""
    data = ctx.effective_data
    if _text(data.get('status')) != STATUS_CLOSED:
        return GuardResult.pass_()

    old_status = _text((ctx.old_data or {}).get('status'))
    if old_status and old_status != STATUS_OPEN:
        return GuardResult.fail('钱箱会话已关闭，不能重复关箱', 'status',
                                RETAIL_DRAWER_CLOSE_INVALID)

    value = data.get('closing_count')
    if value in (None, ''):
        return GuardResult.fail('关箱必须填写实点金额 closing_count',
                                'closing_count', RETAIL_DRAWER_CLOSE_INVALID)
    try:
        closing_count = float(value)
    except (TypeError, ValueError):
        return GuardResult.fail('实点金额必须是数字: %r' % value,
                                'closing_count', RETAIL_DRAWER_CLOSE_INVALID)
    if closing_count < 0:
        return GuardResult.fail('实点金额必须 ≥ 0: %r' % closing_count,
                                'closing_count', RETAIL_DRAWER_CLOSE_INVALID)
    return GuardResult.pass_()


# ------------------------------------------------------------------- 收货确认
@register('retail_receipt_note_post')
def retail_receipt_note_post(ctx: GuardContext) -> GuardResult:
    """店侧收货确认：收货单归属 / 已过账 / 差异必须挂任务 / confirmed 不可改。

    只拦绕过服务层的通用 CRUD 写（``crud_create`` / ``crud_update``）；
    正常路径由 ``StoreReceiptService`` 承担，差异任务也由它派生。
    """
    data = ctx.effective_data
    old = ctx.old_data or {}
    row_id = _to_int(ctx.row_id)

    receipt_id = _to_int(data.get('receipt_id')) or _to_int(old.get('receipt_id'))
    store_id = _to_int(data.get('store_id')) or _to_int(old.get('store_id'))
    if not receipt_id and row_id:
        note = _scoped_load_one(
            ctx, 'SELECT receipt_id, store_id FROM store_receipt_notes '
            'WHERE id = ?', [row_id])
        if note:
            receipt_id = _to_int(note.get('receipt_id'))
            store_id = store_id or _to_int(note.get('store_id'))
    if not receipt_id:
        return GuardResult.fail('必须指定收货单', 'receipt_id',
                                RETAIL_RECEIPT_NOTE_INVALID)
    if not store_id:
        return GuardResult.fail('必须指定门店', 'store_id',
                                RETAIL_RECEIPT_NOTE_INVALID)

    old_status = _text(old.get('status'))
    if old_status == RECEIPT_NOTE_CONFIRMED:
        return GuardResult.fail(
            '已确认的收货确认单不可修改（更正走冲销 + 新确认单）', 'status',
            RETAIL_RECEIPT_NOTE_INVALID)

    receipt = _scoped_load_one(
        ctx, 'SELECT id, status, deliver_to_location_id, source_doc_type, '
        'source_doc_id FROM receipts WHERE id = ?', [receipt_id])
    if receipt is None:
        return GuardResult.pass_()  # 夹具缺表
    if not receipt:
        return GuardResult.fail('收货单 %s 不存在' % receipt_id, 'receipt_id',
                                RETAIL_RECEIPT_NOTE_INVALID)

    receipt_store = _to_int(receipt.get('deliver_to_location_id'))
    if receipt_store and receipt_store != store_id:
        return GuardResult.fail(
            '门店 %s 与收货单目的库位 %s 不一致' % (store_id, receipt_store),
            'store_id', RETAIL_RECEIPT_NOTE_INVALID)
    if (_text(receipt.get('source_doc_type')) == 'transfer_order'
            and not _to_int(receipt.get('source_doc_id'))):
        return GuardResult.fail(
            '调拨来源收货单缺少来源单据（transfer_linked）', 'receipt_id',
            RETAIL_RECEIPT_NOTE_INVALID)
    if _text(receipt.get('status')) != 'posted':
        return GuardResult.fail(
            '收货单 %s 状态为 %s，只有已过账收货单可做店侧确认'
            % (receipt_id, receipt.get('status')),
            'receipt_id', RETAIL_RECEIPT_NOTE_INVALID)

    target = _text(data.get('status')) or old_status or RECEIPT_NOTE_DRAFT
    if target not in RECEIPT_NOTE_STATUSES:
        return GuardResult.fail('确认状态非法: %r' % target, 'status',
                                RETAIL_RECEIPT_NOTE_INVALID)
    has_variance = (
        abs(_to_float(data.get('variance_qty', old.get('variance_qty')))) > 1e-9
        or abs(_to_float(data.get('variance_amount',
                                  old.get('variance_amount')))) > 1e-9)
    if target == RECEIPT_NOTE_CONFIRMED and has_variance:
        return GuardResult.fail(
            '存在差异必须置 disputed 并生成差异任务，不能直接 confirmed',
            'status', RETAIL_RECEIPT_NOTE_INVALID)
    if target == RECEIPT_NOTE_DISPUTED:
        if not has_variance:
            return GuardResult.fail('无差异不应置 disputed', 'status',
                                    RETAIL_RECEIPT_NOTE_INVALID)
        if not _text(data.get('dispute_task_id')):
            return GuardResult.fail(
                '差异必须生成差异处理任务并回填 dispute_task_id',
                'dispute_task_id', RETAIL_RECEIPT_NOTE_INVALID)

    unlisted = _scoped_count(
        ctx,
        'SELECT COUNT(*) AS n FROM receipt_lines rl WHERE rl.receipt_id = ? '
        'AND NOT EXISTS (SELECT 1 FROM item_listings il '
        'WHERE il.item_id = rl.item_id AND il.location_id = ? '
        "AND il.status = 'listed')", [receipt_id, store_id])
    if unlisted is None:
        return GuardResult.pass_()
    if unlisted:
        return GuardResult.fail(
            '收货行存在门店未上架商品 %d 个（listing_required）' % unlisted,
            'store_id', RETAIL_RECEIPT_NOTE_INVALID)
    return GuardResult.pass_()


# ------------------------------------------------------------------- 门店改价
@register('retail_store_price_change')
def retail_store_price_change(ctx: GuardContext) -> GuardResult:
    """门店价三档约束（D-R11 / §12.7.7 D「三档改价约束」）。

    只对**含 ``location_id`` 键**的费率记录生效（即门店价）；其余费率记录
    （物料基础价、运输价等）一律放行——门槛由各自的业务守卫负责。

      · ``central``     集中管控：门店价只能由总部价目表下发，门店不得维护；
      · ``store``       门店自主：放行；
      · ``store_range`` 区间管控：``min_margin_pct`` / ``max_discount_pct``
        至少配一项（YAML 不变量），并按同价目表的物料基础价校验折扣上限。
    """
    data = ctx.effective_data
    keys = _json_dict(data.get('keys'))
    location_id = _to_int(keys.get('location_id'))
    if not location_id:
        return GuardResult.pass_()

    profile = _scoped_load_one(
        ctx, 'SELECT price_control_mode, min_margin_pct, max_discount_pct '
        'FROM store_profiles WHERE location_id = ?', [location_id])
    if profile is None:
        return GuardResult.pass_()  # 夹具缺表
    if not profile:
        return GuardResult.fail(
            '门店 %s 未配置经营属性，不能维护门店价' % location_id, 'keys',
            RETAIL_STORE_PRICE_INVALID)

    mode = _text(profile.get('price_control_mode'))
    if mode == PRICE_CONTROL_CENTRAL:
        return GuardResult.fail(
            '门店 %s 为集中管控（central），门店价只能由总部价目表下发'
            % location_id, 'keys', RETAIL_STORE_PRICE_INVALID)
    if mode == PRICE_CONTROL_STORE:
        return GuardResult.pass_()
    if mode != PRICE_CONTROL_STORE_RANGE:
        return GuardResult.fail(
            '门店 %s 的价格管控档位 %r 非法（central / store / store_range）'
            % (location_id, mode), 'keys', RETAIL_STORE_PRICE_INVALID)

    max_discount = _optional_float(profile.get('max_discount_pct'))
    min_margin = _optional_float(profile.get('min_margin_pct'))
    if max_discount is None and min_margin is None:
        return GuardResult.fail(
            '门店 %s 为 store_range，但未配置 min_margin_pct / max_discount_pct，'
            '门店改价一律拒绝' % location_id, 'keys',
            RETAIL_STORE_PRICE_INVALID)

    price = _to_float(data.get('value') if data.get('value') is not None
                      else data.get('rate'))
    if price <= 0:
        return GuardResult.fail(
            '门店价必须为正数（当前 %s）' % price, 'value',
            RETAIL_STORE_PRICE_INVALID)

    item_id = _to_int(keys.get('item_id'))
    base_price = _base_price_of(ctx, data, item_id)
    if base_price is None:
        return GuardResult.fail(
            '同价目表缺少物料 %s 的基础价，无法校验门店价区间' % item_id,
            'keys', RETAIL_STORE_PRICE_INVALID)
    if base_price <= 0:
        return GuardResult.fail(
            '物料 %s 基础价非正（%s），无法校验门店价区间'
            % (item_id, base_price), 'keys', RETAIL_STORE_PRICE_INVALID)

    discount = 1.0 - price / base_price
    if max_discount is not None and discount > max_discount + 1e-9:
        return GuardResult.fail(
            '门店价折扣 %s 超过上限 %s（基础价 %s / 门店价 %s）'
            % (round(discount, 4), max_discount, base_price, price), 'value',
            RETAIL_STORE_PRICE_INVALID)

    if min_margin is not None:
        cost = _item_cost(ctx, item_id)
        if cost is None:
            return GuardResult.fail(
                '物料 %s 缺少成本口径，无法校验 min_margin_pct' % item_id,
                'value', RETAIL_STORE_PRICE_INVALID)
        margin = (price - cost) / price if price else 0.0
        if margin < min_margin - 1e-9:
            return GuardResult.fail(
                '门店价毛利率 %s 低于下限 %s（成本 %s / 门店价 %s）'
                % (round(margin, 4), min_margin, cost, price), 'value',
                RETAIL_STORE_PRICE_INVALID)
    return GuardResult.pass_()


# ------------------------------------------------------------------- 促销发布
@register('retail_promotion_publish')
def retail_promotion_publish(ctx: GuardContext) -> GuardResult:
    """促销发布：``approved → active`` 且时间窗合法 / scope 非空 / 同 scope 窗口内
    ``priority`` 唯一（§12.7.7 B）。

    只拦绕过服务层的通用 CRUD 写（``crud_update``）；正常路径由
    ``PromotionService.publish`` 承担，本守卫复刻阻塞性事实。
    注：求值器对「无 scope 行」按「全门店」处理（§4.4.6），发布守卫仍要求显式
    声明 scope —— 避免「上线忘了圈范围」把活动误投全部门店。
    """
    data = ctx.effective_data
    old = ctx.old_data or {}
    if _text(data.get('status')) != PROMOTION_ACTIVE:
        return GuardResult.pass_()
    if _text(old.get('status')) == PROMOTION_ACTIVE:
        return GuardResult.pass_()  # 已生效行的其它字段更新不重复裁决
    old_status = _text(old.get('status'))
    if old_status and old_status not in PROMOTION_PUBLISHABLE_STATUSES:
        return GuardResult.fail(
            '活动当前状态为 %s，发布只能从 approved 发起（审批唯一通道）'
            % old_status, 'status', RETAIL_PROMOTION_PUBLISH_INVALID)

    valid_from = _text(data.get('valid_from'))
    valid_to = _text(data.get('valid_to'))
    if not valid_from or not valid_to:
        return GuardResult.fail(
            '发布促销必须声明生效时间与失效时间', 'valid_from',
            RETAIL_PROMOTION_PUBLISH_INVALID)
    if valid_from >= valid_to:
        return GuardResult.fail(
            '促销失效时间必须晚于生效时间（%s ≥ %s）' % (valid_from, valid_to),
            'valid_to', RETAIL_PROMOTION_PUBLISH_INVALID)

    promotion_id = _to_int(data.get('id')) or _to_int(ctx.row_id)
    if not promotion_id:
        return GuardResult.fail(
            '发布促销必须指向已存在的活动（先 draft / approved 再发布）', 'id',
            RETAIL_PROMOTION_PUBLISH_INVALID)

    scopes = _scoped_count(
        ctx, 'SELECT COUNT(*) AS n FROM promotion_scopes WHERE promotion_id = ?',
        [promotion_id])
    if scopes is None:
        return GuardResult.pass_()  # 夹具缺表
    if not scopes:
        return GuardResult.fail(
            '促销 %s 未声明适用范围，不能发布（scope_min_one）' % promotion_id,
            'promotion_id', RETAIL_PROMOTION_PUBLISH_INVALID)

    conflicts = _scoped_count(
        ctx,
        'SELECT COUNT(*) AS n FROM promotions p '
        '  JOIN promotion_rules r ON r.promotion_id = p.id '
        '  JOIN promotion_rules r2 ON r2.promotion_id = ? '
        '  JOIN promotion_scopes s ON s.promotion_id = p.id '
        '  JOIN promotion_scopes s2 ON s2.promotion_id = ? '
        " WHERE p.status = 'active' AND p.id <> ? "
        '   AND r.priority = r2.priority '
        '   AND s.scope_type = s2.scope_type AND s.scope_ref = s2.scope_ref '
        '   AND p.valid_from < ? AND p.valid_to > ?',
        [promotion_id, promotion_id, promotion_id, valid_to, valid_from])
    if conflicts is None:
        return GuardResult.pass_()
    if conflicts:
        return GuardResult.fail(
            '同一范围同一时间窗内已有同优先级活动生效（priority_unique 冲突 %d 处）'
            % conflicts, 'priority', RETAIL_PROMOTION_PUBLISH_INVALID)
    return GuardResult.pass_()


# ------------------------------------------------------------------- 日清执行
@register('retail_clearance_apply')
def retail_clearance_apply(ctx: GuardContext) -> GuardResult:
    """日清执行：``approved → executed``，且数量勾稽 / 档位存在 / 报损去向完整。

    数量勾稽（§4.4.9 不变量）：``qty_before = qty_cleared + qty_damaged``；
    折价不写价目表（D-R40），故执行前必须在行上声明档位契约 ``discount_tiers``。
    """
    data = ctx.effective_data
    old = ctx.old_data or {}
    if _text(data.get('status')) != CLEARANCE_EXECUTED:
        return GuardResult.pass_()
    if _text(old.get('status')) != CLEARANCE_APPROVED:
        return GuardResult.fail(
            '日清单只有 approved 状态可执行（当前 %s）'
            % (_text(old.get('status')) or '未知'),
            'status', RETAIL_CLEARANCE_APPLY_INVALID)

    clearance_id = (_to_int(old.get('id')) or _to_int(ctx.row_id)
                    or _to_int(data.get('id')))
    if not clearance_id:
        return GuardResult.fail('日清执行必须指定日清单', 'id',
                                RETAIL_CLEARANCE_APPLY_INVALID)

    lines = _scoped_load_all(
        ctx,
        'SELECT id, line_no, qty_before, qty_cleared, qty_damaged, '
        'disposal_mode, discount_tiers FROM store_stock_clearance_lines '
        'WHERE store_stock_clearance_id = ?', [clearance_id])
    if lines is None:
        return GuardResult.pass_()  # 夹具缺表
    if not lines:
        return GuardResult.fail(
            '日清单 %s 没有明细行，不能执行' % clearance_id, 'id',
            RETAIL_CLEARANCE_APPLY_INVALID)

    for line in lines:
        line_no = _to_int(line.get('line_no'))
        before = _to_float(line.get('qty_before'))
        cleared = _to_float(line.get('qty_cleared'))
        damaged = _to_float(line.get('qty_damaged'))
        if abs(before - (cleared + damaged)) > 1e-4:
            return GuardResult.fail(
                '日清行 %s 数量不勾稽：qty_before=%s ≠ qty_cleared+qty_damaged=%s'
                % (line_no, before, cleared + damaged), 'qty_before',
                RETAIL_CLEARANCE_APPLY_INVALID)
        if cleared < 0 or damaged < 0:
            return GuardResult.fail(
                '日清行 %s 数量不能为负' % line_no, 'qty_cleared',
                RETAIL_CLEARANCE_APPLY_INVALID)
        if cleared + damaged <= 0:
            continue
        if not _json_list(line.get('discount_tiers')):
            return GuardResult.fail(
                '日清行 %s 缺少折价档位 discount_tiers（tier_required）' % line_no,
                'discount_tiers', RETAIL_CLEARANCE_APPLY_INVALID)
        if damaged > 0 and not _text(line.get('disposal_mode')):
            return GuardResult.fail(
                '日清行 %s 报损数量大于 0，必须填写废弃方式 disposal_mode'
                % line_no, 'disposal_mode', RETAIL_CLEARANCE_APPLY_INVALID)
    return GuardResult.pass_()


# ------------------------------------------------------------------- POS 交易
def _business_date_of(moment: Any, cutoff: Any) -> str:
    """营业日复刻（D-R17）：唯一实现仍是 ``retail_common.resolve_business_date``，
    本守卫只做阻塞性复刻（core 不得反向依赖 services，见分层棘轮）。"""
    text = str(moment or '').strip().replace('T', ' ')
    stamp = None
    for parser in (datetime.fromisoformat, lambda value: datetime.strptime(
            value[:16], '%Y-%m-%d %H:%M'), lambda value: datetime.strptime(
            value[:10], '%Y-%m-%d')):
        try:
            stamp = parser(text)
            break
        except (TypeError, ValueError):
            continue
    if stamp is None:
        stamp = datetime.now()
    day = stamp.date()
    parts = str(cutoff or '00:00').strip().split(':')
    try:
        hour, minute = int(parts[0]), int(parts[1] if len(parts) > 1 else 0)
    except (TypeError, ValueError):
        hour, minute = 0, 0
    if (stamp.hour, stamp.minute) < (hour, minute):
        day -= timedelta(days=1)
    return day.isoformat()


@register('retail_txn_submit')
def retail_txn_submit(ctx: GuardContext) -> GuardResult:
    """POS 交易直写：只复刻头级阻塞性事实（服务层 ``_assert_amounts`` 是 SSOT）。

    · 门店已配置经营属性且 active；
    · 收银台 / 班次归属门店（班次已关不阻塞：迟到交易，D-R48）；
    · 头级金额恒等式：``net = gross − discount``、``paid = net + tax + rounding``、
      ``change = paid − net``。
    """
    data = ctx.effective_data
    store_id = _to_int(data.get('store_id'))
    register_id = _to_int(data.get('register_id'))
    shift_id = _to_int(data.get('shift_id'))
    if not store_id:
        return GuardResult.fail('交易必须指定门店', 'store_id',
                                RETAIL_TXN_SUBMIT_INVALID)
    if not register_id:
        return GuardResult.fail('交易必须指定收银台', 'register_id',
                                RETAIL_TXN_SUBMIT_INVALID)
    if not shift_id:
        return GuardResult.fail('交易必须指定班次', 'shift_id',
                                RETAIL_TXN_SUBMIT_INVALID)

    profile = _scoped_load_one(
        ctx, 'SELECT id, status, day_cutoff_time FROM store_profiles '
        'WHERE location_id = ?', [store_id])
    if profile is None:
        return GuardResult.pass_()  # 夹具缺表
    if not profile:
        return GuardResult.fail(
            '门店 %s 未配置经营属性，不能建交易' % store_id, 'store_id',
            RETAIL_TXN_SUBMIT_INVALID)
    if _text(profile.get('status')) != 'active':
        return GuardResult.fail(
            '门店 %s 经营状态为 %s，不能建交易'
            % (store_id, profile.get('status')), 'store_id',
            RETAIL_TXN_SUBMIT_INVALID)

    register = _scoped_load_one(
        ctx, 'SELECT id, store_id FROM store_cash_registers WHERE id = ?',
        [register_id])
    if register is not None:
        if not register:
            return GuardResult.fail('收银台 %s 不存在' % register_id,
                                    'register_id', RETAIL_TXN_SUBMIT_INVALID)
        if _to_int(register.get('store_id')) != store_id:
            return GuardResult.fail(
                '收银台 %s 不属于门店 %s' % (register_id, store_id),
                'register_id', RETAIL_TXN_SUBMIT_INVALID)

    shift = _scoped_load_one(
        ctx, 'SELECT id, store_id FROM store_shifts WHERE id = ?', [shift_id])
    if shift is not None:
        if not shift:
            return GuardResult.fail('班次 %s 不存在' % shift_id, 'shift_id',
                                    RETAIL_TXN_SUBMIT_INVALID)
        if _to_int(shift.get('store_id')) != store_id:
            return GuardResult.fail(
                '班次 %s 不属于门店 %s（归属错，不是迟到交易）'
                % (shift_id, store_id), 'shift_id',
                RETAIL_TXN_SUBMIT_INVALID)

    status = _text(data.get('status')) or 'draft'
    if status not in TXN_STATUSES:
        return GuardResult.fail('交易状态非法: %r' % status, 'status',
                                RETAIL_TXN_SUBMIT_INVALID)
    gross = _to_float(data.get('gross_amount'))
    discount = _to_float(data.get('discount_amount'))
    net = _to_float(data.get('net_amount'))
    tax = _to_float(data.get('tax_amount'))
    rounding = _to_float(data.get('rounding_amount'))
    paid = _to_float(data.get('paid_amount'))
    change = _to_float(data.get('change_amount'))
    if abs(net - (gross - discount)) > AMOUNT_EPS:
        return GuardResult.fail(
            '净额不勾稽：net=%s ≠ gross−discount=%s'
            % (net, gross - discount), 'net_amount',
            RETAIL_TXN_SUBMIT_INVALID)
    if abs(paid - (net + tax + rounding)) > AMOUNT_EPS:
        return GuardResult.fail(
            '实收不勾稽：paid=%s ≠ net+tax+rounding=%s'
            % (paid, net + tax + rounding), 'paid_amount',
            RETAIL_TXN_SUBMIT_INVALID)
    if abs(change - (paid - net)) > AMOUNT_EPS:
        return GuardResult.fail(
            '找零不勾稽：change=%s ≠ paid−net=%s' % (change, paid - net),
            'change_amount', RETAIL_TXN_SUBMIT_INVALID)
    return GuardResult.pass_()


@register('retail_txn_void')
def retail_txn_void(ctx: GuardContext) -> GuardResult:
    """作废边界（D-R50）：仅 ``posted`` 且当日未日结；跨日 / 已日结 → R5 退货。"""
    data = ctx.effective_data
    old = ctx.old_data or {}
    target = _text(data.get('status'))
    if target != TXN_STATUS_VOIDED:
        return GuardResult.pass_()
    old_status = _text(old.get('status'))
    if old_status and old_status != TXN_STATUS_POSTED:
        return GuardResult.fail(
            '只有 posted 交易可作废（当前 %s）' % old_status, 'status',
            RETAIL_TXN_VOID_INVALID)

    business_date = _text(old.get('business_date') or data.get('business_date'))
    if business_date:
        store_id = _to_int(old.get('store_id') or data.get('store_id'))
        profile = _scoped_load_one(
            ctx, 'SELECT day_cutoff_time FROM store_profiles WHERE location_id = ?',
            [store_id]) if store_id else None
        if profile is not None:
            today = _business_date_of(
                now_str(), (profile or {}).get('day_cutoff_time'))
            if business_date[:10] != today:
                return GuardResult.fail(
                    '交易营业日 %s 非当前营业日 %s（跨日作废禁止，走退货）'
                    % (business_date[:10], today), 'status',
                    RETAIL_TXN_VOID_INVALID)

    closed = _scoped_count(
        ctx,
        "SELECT COUNT(*) AS n FROM store_day_closes "
        "WHERE store_id = ? AND business_date <= ? AND status = 'closed'",
        [_to_int(old.get('store_id') or data.get('store_id')), business_date])
    if closed is None:
        return GuardResult.pass_()  # 夹具缺表 / R6 未建
    if closed:
        return GuardResult.fail(
            '营业日 %s 已日结，不能作废（走退货）' % business_date,
            'status', RETAIL_TXN_VOID_INVALID)
    return GuardResult.pass_()


# ------------------------------------------------------------------- 日结
@register('retail_day_close_reconcile')
def retail_day_close_reconcile(ctx: GuardContext) -> GuardResult:
    """日结重算：``closed`` 后快照冻结，禁止再算 / 再改（D-R67 / not_closed）。"""
    old_status = _text((ctx.old_data or {}).get('status'))
    if old_status == 'closed':
        return GuardResult.fail(
            '日结已关账，快照冻结，不能重算或修改（不提供 reopen）', 'status',
            RETAIL_DAY_CLOSE_LOCKED)
    return GuardResult.pass_()


@register('retail_day_close')
def retail_day_close(ctx: GuardContext) -> GuardResult:
    """关账前置（§12.7.3 / V3–V9）：班次全关 / 钱箱恰一条 / 声明齐全 /
    无在途 / 差异已审批。只拦绕过服务层的通用 CRUD 写。"""
    data = ctx.effective_data
    old = ctx.old_data or {}
    if _text(data.get('status')) != 'closed':
        return GuardResult.pass_()
    old_status = _text(old.get('status'))
    if old_status == 'closed':
        return GuardResult.pass_()  # 幂等回执由服务层处理

    store_id = _to_int(old.get('store_id') or data.get('store_id'))
    business_date = _text(
        old.get('business_date') or data.get('business_date'))[:10]
    if not store_id or not business_date:
        return GuardResult.pass_()

    open_shifts = _scoped_count(
        ctx,
        'SELECT COUNT(*) AS n FROM store_shifts WHERE store_id = ? '
        "AND date(business_date) = ? "
        "AND status IN ('open', 'suspended', 'blind_closed')",
        [store_id, business_date])
    if open_shifts:
        return GuardResult.fail(
            '仍有 %s 个班次未 closed，不能关账' % open_shifts, 'status',
            RETAIL_DAY_CLOSE_SHIFT_OPEN)

    coverage = _scoped_load_all(
        ctx,
        'SELECT s.id AS shift_id, COUNT(cs.id) AS n '
        'FROM store_shifts s '
        'LEFT JOIN cash_drawer_sessions cs ON cs.shift_id = s.id '
        "AND cs.status = 'closed' AND cs.closing_count IS NOT NULL "
        'WHERE s.store_id = ? AND date(s.business_date) = ? '
        "AND s.status = 'closed' GROUP BY s.id",
        [store_id, business_date])
    if coverage is not None:
        missing = [row.get('shift_id') for row in coverage
                   if _to_int(row.get('n')) == 0]
        ambiguous = [row.get('shift_id') for row in coverage
                     if _to_int(row.get('n')) > 1]
        if ambiguous:
            return GuardResult.fail(
                '班次 %s 存在多条 closed 钱箱记录，不能关账' % ambiguous,
                'status', RETAIL_DAY_CLOSE_DRAWER_AMBIGUOUS)
        if missing:
            return GuardResult.fail(
                '班次 %s 缺少 closed 钱箱记录，不能关账' % missing, 'status',
                RETAIL_DAY_CLOSE_DRAWER_MISSING)

    expected_rows = _scoped_load_all(
        ctx,
        'SELECT p.tender_type AS tender_type, '
        "COALESCE(SUM(CASE WHEN p.direction = 'in' THEN p.amount "
        'ELSE -p.amount END), 0) AS net_amount '
        'FROM retail_payments p '
        'JOIN retail_transactions t ON t.id = p.transaction_id '
        "WHERE p.status = 'registered' AND t.status = 'posted' "
        'AND t.store_id = ? AND date(t.business_date) = ? '
        'GROUP BY p.tender_type',
        [store_id, business_date])
    if expected_rows is not None:
        declared_tenders = {row.get('tender_type') for row in (_scoped_load_all(
            ctx,
            'SELECT DISTINCT d.tender_type AS tender_type '
            'FROM store_shift_declarations d '
            'JOIN store_shifts s ON s.id = d.shift_id '
            "WHERE d.type = 'tender_declaration' AND s.store_id = ? "
            'AND date(s.business_date) = ?',
            [store_id, business_date]) or [])}
        drawer_cash = _scoped_count(
            ctx,
            'SELECT COUNT(*) AS n FROM cash_drawer_sessions cs '
            'JOIN store_shifts s ON s.id = cs.shift_id '
            "WHERE cs.status = 'closed' AND s.store_id = ? "
            'AND date(s.business_date) = ?',
            [store_id, business_date])
        missing = []
        for row in expected_rows:
            tender = _text(row.get('tender_type'))
            amount = _to_float(row.get('net_amount'))
            if abs(amount) < AMOUNT_EPS:
                continue
            if tender == 'cash':
                if not drawer_cash:
                    missing.append('cash')
            elif tender not in declared_tenders:
                missing.append(tender)
        if missing:
            return GuardResult.fail(
                '支付方式 %s 期望非零但缺少声明，不能关账' % sorted(missing),
                'status', RETAIL_DAY_CLOSE_DECLARATION_MISSING)

    in_transit = _scoped_count(
        ctx,
        'SELECT COUNT(*) AS n FROM retail_transactions '
        'WHERE store_id = ? AND date(business_date) = ? '
        "AND posting_state IN ('pending', 'failed')",
        [store_id, business_date])
    if in_transit:
        return GuardResult.fail(
            '仍有 %s 笔在途交易（pending / failed），不能关账' % in_transit,
            'status', RETAIL_DAY_CLOSE_TXN_IN_TRANSIT)

    day_close_id = _to_int(old.get('id')) or _to_int(ctx.row_id)
    lines = _scoped_load_all(
        ctx,
        'SELECT tender_type, diff_amount, diff_type, diff_reason '
        'FROM store_day_close_lines WHERE store_day_close_id = ?',
        [day_close_id])
    if lines is None:
        return GuardResult.pass_()  # 夹具缺表
    threshold = _cash_variance_threshold(ctx, store_id)
    for line in lines:
        tender = _text(line.get('tender_type'))
        diff = _to_float(line.get('diff_amount'))
        if _text(line.get('diff_type')) in ('', 'none'):
            continue
        blocking = (abs(diff) > threshold if tender == 'cash'
                    else abs(diff) >= AMOUNT_EPS)
        if not blocking:
            continue
        if not _text(line.get('diff_reason')):
            return GuardResult.fail(
                '支付方式 %s 差异 %s 超阈值，必须填写差异原因' % (tender, diff),
                'status', RETAIL_DAY_CLOSE_VARIANCE_UNAPPROVED)
        origin_key = 'store_day_close:%s:variance:%s' % (day_close_id, tender)
        status = _scoped_load_one(
            ctx, 'SELECT status FROM tasks WHERE origin_key = ? '
                 'ORDER BY created_at DESC, id DESC LIMIT 1', [origin_key])
        if status is None:
            continue  # 夹具缺 tasks 表
        if _text(status.get('status')) != 'done':
            return GuardResult.fail(
                '支付方式 %s 差异 %s 未审批完成（任务未 done），不能关账'
                % (tender, diff), 'status',
                RETAIL_DAY_CLOSE_VARIANCE_UNAPPROVED)
    return GuardResult.pass_()


def _cash_variance_threshold(ctx: GuardContext, store_id: int) -> float:
    """现金差异阈值（控制参数；缺表 / 缺值回落 20）。"""
    row = _scoped_load_one(
        ctx,
        'SELECT v.value AS value, d.default_value AS default_value '
        'FROM control_parameter_defs d '
        'LEFT JOIN control_parameter_values v '
        'ON v.control_parameter_id = d.id AND v.status = ? '
        'AND (v.org_id = ? OR v.org_id IS NULL) '
        'WHERE d.code = ? ORDER BY (v.org_id IS NULL) ASC, '
        'v.specificity_rank ASC LIMIT 1',
        ['active', store_id, 'retail.cash_variance_threshold'])
    if not row:
        return 20.0
    value = row.get('value')
    if value in (None, ''):
        value = row.get('default_value')
    try:
        return float(value)
    except (TypeError, ValueError):
        return 20.0


# ------------------------------------------------------------------- 退货
def _param_bool(ctx: GuardContext, store_id: int, code: str,
                default: bool = False) -> bool:
    """读取布尔型控制参数（缺表 / 缺值回落默认值）。"""
    row = _scoped_load_one(
        ctx,
        'SELECT v.value AS value, d.default_value AS default_value '
        'FROM control_parameter_defs d '
        'LEFT JOIN control_parameter_values v '
        'ON v.control_parameter_id = d.id AND v.status = ? '
        'AND v.tenant_id = d.tenant_id '
        'AND (v.org_id = ? OR v.org_id IS NULL) '
        'WHERE d.code = ? AND d.tenant_id = ? '
        'ORDER BY (v.org_id IS NULL) ASC, v.specificity_rank ASC LIMIT 1',
        ['active', store_id, code, tenant_id()])
    if not row:
        return default
    value = row.get('value')
    if value in (None, ''):
        value = row.get('default_value')
    if value in (None, ''):
        return default
    return bool(as_bool(value))


@register('retail_return_create')
def retail_return_create(ctx: GuardContext) -> GuardResult:
    """退货建单直写：只复刻阻塞性事实（服务层 ``create_return`` 是 SSOT）。

    · 上下文必填（store / register / shift）与状态合法；
    · ``original_transaction_id`` 非空 ⇒ 原交易存在且 ``posted``（origin_status）；
    · 跨店（``store_id ≠ original_store_id``）⇒ ``retail.return.cross_store`` 必须为真；
    · 需审批事实（无原单 / 跨店 / override / 离线）不得直通 approved / posted。
    """
    data = ctx.effective_data
    store_id = _to_int(data.get('store_id'))
    if not store_id:
        return GuardResult.fail('退货单必须指定退款门店', 'store_id',
                                RETAIL_RETURN_INVALID)
    status = _text(data.get('status')) or 'draft'
    if status not in RETURN_STATUSES:
        return GuardResult.fail('退货状态非法: %r' % status, 'status',
                                RETAIL_RETURN_INVALID)
    if status in ('posted', 'reversed'):
        return GuardResult.fail('退货单不可直写为 %s（须经服务过账 / 冲正）'
                                % status, 'status', RETAIL_RETURN_INVALID)

    original_txn_id = _to_int(data.get('original_transaction_id'))
    original_store_id = _to_int(data.get('original_store_id'))
    if original_txn_id:
        txn = _scoped_load_one(
            ctx, 'SELECT id, store_id, status FROM retail_transactions '
                 'WHERE id = ? AND tenant_id = ?',
            [original_txn_id, tenant_id()])
        if txn is not None:
            if not txn:
                return GuardResult.fail(
                    '原交易 %s 不存在' % original_txn_id,
                    'original_transaction_id', RETAIL_RETURN_INVALID)
            if _text(txn.get('status')) != TXN_STATUS_POSTED:
                return GuardResult.fail(
                    '原交易 %s 状态为 %s，仅 posted 可退货'
                    % (original_txn_id, txn.get('status')),
                    'original_transaction_id', RETAIL_RETURN_INVALID)
            if not original_store_id:
                original_store_id = _to_int(txn.get('store_id'))

    cross_store = bool(original_store_id
                       and original_store_id != store_id)
    if cross_store and not _param_bool(
            ctx, store_id, 'retail.return.cross_store'):
        return GuardResult.fail(
            '门店 %s 未开启跨店退货（retail.return.cross_store=false）'
            % store_id, 'original_store_id', RETAIL_RETURN_INVALID)

    needs = []
    if not original_txn_id:
        needs.append('no_receipt')
    if cross_store:
        needs.append('cross_store')
    if _text(data.get('refund_tender_mode')) == 'override':
        needs.append('override')
    if as_bool(data.get('is_offline')):
        needs.append('offline')
    if needs and status in RETURN_APPROVAL_STATUSES:
        return GuardResult.fail(
            '退货单命中审批集合 %s，不得直通 %s' % (sorted(needs), status),
            'status', RETAIL_RETURN_INVALID)
    return GuardResult.pass_()


@register('retail_return_post')
def retail_return_post(ctx: GuardContext) -> GuardResult:
    """退货过账直写：``approved_only`` + 三账相等 + 处置映射合法。"""
    data = ctx.effective_data
    old = ctx.old_data or {}
    if _text(data.get('status')) != 'posted':
        return GuardResult.pass_()
    old_status = _text(old.get('status'))
    if old_status and old_status != 'approved':
        return GuardResult.fail(
            '只有 approved 退货单可过账（当前 %s）' % old_status, 'status',
            RETAIL_RETURN_POST_INVALID)

    return_id = _to_int(old.get('id')) or _to_int(ctx.row_id)
    if not return_id:
        return GuardResult.pass_()

    lines = _scoped_load_all(
        ctx, 'SELECT line_refund_amount, inventory_disposition '
             'FROM retail_return_lines WHERE retail_return_id = ? '
             'AND tenant_id = ?',
        [return_id, tenant_id()])
    if lines is None:
        return GuardResult.pass_()  # 夹具缺表
    for line in lines:
        disposition = _text(line.get('inventory_disposition'))
        if disposition and disposition not in RETURN_DISPOSITIONS:
            return GuardResult.fail(
                '退货行处置非法: %r' % disposition,
                'inventory_disposition', RETAIL_RETURN_POST_INVALID)

    payments = _scoped_load_all(
        ctx,
        "SELECT COALESCE(SUM(amount), 0) AS total FROM retail_payments "
        "WHERE retail_return_id = ? AND direction = 'out' "
        "AND status = 'registered' AND tenant_id = ?",
        [return_id, tenant_id()])
    if payments is None:
        return GuardResult.pass_()  # 夹具缺表
    head_total = _to_float(data.get('refund_total'))
    line_total = sum(_to_float(row.get('line_refund_amount'))
                     for row in lines)
    pay_total = _to_float((payments or [{}])[0].get('total'))
    if abs(line_total - head_total) > AMOUNT_EPS:
        return GuardResult.fail(
            '退款头行不相等：refund_total=%s ≠ Σ行=%s'
            % (head_total, line_total), 'refund_total',
            RETAIL_RETURN_POST_INVALID)
    if abs(pay_total - head_total) > AMOUNT_EPS:
        return GuardResult.fail(
            '三账不等：refund_total=%s ≠ Σ退款支付行=%s'
            % (head_total, pay_total), 'refund_total',
            RETAIL_RETURN_POST_INVALID)
    return GuardResult.pass_()


@register('retail_return_reverse')
def retail_return_reverse(ctx: GuardContext) -> GuardResult:
    """退货冲正直写：``posted_only`` + 冲正唯一（原单只能被冲正一次）。"""
    data = ctx.effective_data
    old = ctx.old_data or {}
    if _text(data.get('status')) != 'reversed':
        return GuardResult.pass_()
    old_status = _text(old.get('status'))
    if old_status and old_status != 'posted':
        return GuardResult.fail(
            '只有 posted 退货单可冲正（当前 %s）' % old_status, 'status',
            RETAIL_RETURN_REVERSE_INVALID)
    return_id = _to_int(old.get('id')) or _to_int(ctx.row_id)
    if not return_id:
        return GuardResult.pass_()
    existing = _scoped_load_all(
        ctx,
        'SELECT id FROM retail_returns WHERE reversal_of_return_id = ? '
        'AND id != ? AND tenant_id = ?',
        [return_id, return_id, tenant_id()])
    if existing is None:
        return GuardResult.pass_()  # 夹具缺表
    if len(existing) > 1:
        return GuardResult.fail(
            '退货单 %s 存在多张冲正单，违反冲正唯一' % return_id,
            'reversal_of_return_id', RETAIL_RETURN_REVERSE_INVALID)
    return GuardResult.pass_()


__all__: List[str] = [
    'RETAIL_RETURN_INVALID', 'RETAIL_RETURN_POST_INVALID',
    'RETAIL_RETURN_REVERSE_INVALID',
    'RETAIL_SHIFT_INVALID', 'RETAIL_SHIFT_CLOSE_BLOCKED',
    'RETAIL_DECLARATION_INVALID', 'RETAIL_DRAWER_INVALID',
    'RETAIL_DRAWER_CLOSE_INVALID', 'RETAIL_RECEIPT_NOTE_INVALID',
    'RETAIL_PROMOTION_PUBLISH_INVALID', 'RETAIL_CLEARANCE_APPLY_INVALID',
    'RETAIL_STORE_PRICE_INVALID', 'RETAIL_TXN_SUBMIT_INVALID',
    'RETAIL_TXN_VOID_INVALID',
    'RETAIL_DAY_CLOSE_LOCKED', 'RETAIL_DAY_CLOSE_SHIFT_OPEN',
    'RETAIL_DAY_CLOSE_DECLARATION_MISSING', 'RETAIL_DAY_CLOSE_DRAWER_MISSING',
    'RETAIL_DAY_CLOSE_DRAWER_AMBIGUOUS', 'RETAIL_DAY_CLOSE_TXN_IN_TRANSIT',
    'RETAIL_DAY_CLOSE_VARIANCE_UNAPPROVED',
]

