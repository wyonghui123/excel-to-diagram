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

from typing import Any, Dict, List, Mapping, Optional, Sequence

from meta.core.coercion import as_bool, as_int
from meta.core.guard_registry import GuardContext, GuardResult, register

RETAIL_SHIFT_INVALID = 'RETAIL_SHIFT_INVALID'
RETAIL_SHIFT_CLOSE_BLOCKED = 'RETAIL_SHIFT_CLOSE_BLOCKED'
RETAIL_DECLARATION_INVALID = 'RETAIL_DECLARATION_INVALID'
RETAIL_DRAWER_INVALID = 'RETAIL_DRAWER_INVALID'
RETAIL_DRAWER_CLOSE_INVALID = 'RETAIL_DRAWER_CLOSE_INVALID'
RETAIL_RECEIPT_NOTE_INVALID = 'RETAIL_RECEIPT_NOTE_INVALID'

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


def _to_float(value: Any) -> float:
    try:
        return float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _to_int(value: Any) -> int:
    return as_int(value, default=0)


def _text(value: Any) -> str:
    return str(value or '').strip()


def _load_one(ctx: GuardContext, sql: str,
              params: Sequence[Any]) -> Optional[Dict[str, Any]]:
    """单行查询；表 / 列缺失返回 ``None``（fail-open），无记录返回 ``{}``。"""
    try:
        rows = ctx.query(sql, params)
    except Exception:  # noqa: BLE001 - 精简夹具缺表
        return None
    return dict(rows[0]) if rows else {}


def _count(ctx: GuardContext, sql: str,
           params: Sequence[Any]) -> Optional[int]:
    """计数查询；表缺失返回 ``None``（fail-open）。"""
    row = _load_one(ctx, sql, params)
    if row is None:
        return None
    return int(row.get('n') or 0)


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

    profile = _load_one(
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

    register = _load_one(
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
        pending = _count(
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

    declared = _count(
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

    shift = _load_one(ctx, 'SELECT id, status FROM store_shifts WHERE id = ?',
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
        exists = _count(
            ctx,
            "SELECT COUNT(*) AS n FROM store_shift_declarations "
            "WHERE shift_id = ? AND type = 'start_amount'", [shift_id])
        if exists is None:
            return GuardResult.pass_()
        if exists:
            return GuardResult.fail(
                '班次 %s 已有初始金额声明（每班恰好一次）' % shift_id, 'type',
                RETAIL_DECLARATION_INVALID)
        first = _load_one(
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

    shift = _load_one(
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

    opened = _count(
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
        note = _load_one(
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

    receipt = _load_one(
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

    unlisted = _count(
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


__all__: List[str] = [
    'RETAIL_SHIFT_INVALID', 'RETAIL_SHIFT_CLOSE_BLOCKED',
    'RETAIL_DECLARATION_INVALID', 'RETAIL_DRAWER_INVALID',
    'RETAIL_DRAWER_CLOSE_INVALID', 'RETAIL_RECEIPT_NOTE_INVALID',
]
