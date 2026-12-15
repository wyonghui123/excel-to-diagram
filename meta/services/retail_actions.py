# -*- coding: utf-8 -*-
"""零售 D11 · R1 动作 handlers（声明于三张 R1 YAML 的 ``action_runtime``）。

动作清单：
  · `store_shift.open` / `suspend` / `resume` / `blind_close` / `close` / `void`
  · `store_shift_declaration.add`
  · `cash_drawer_session.open` / `close`
  · `promotion.submit_approval` / `reject`（发布 / 撤销 / 日清执行见 R3 段）

口径：
  · 只做机械转发：取 actor → 实例化服务 → 调方法 → 领域错误码透传；
  · 业务判定与事务边界都在服务层（``is_store_open`` / ``cash_totals`` /
    ``transaction_scope``），本模块不承载规则、不另开事务；
  · 数据源由平台动作数据源解析，避免 handler 自己拼库路径。
"""
from __future__ import annotations

from typing import Any, Dict

from meta.core.action_kernel import failure as _fail, success as _ok
from meta.services.cash_drawer_service import CashDrawerService
from meta.services.promotion_service import PromotionService
from meta.services.retail_common import RetailError
from meta.services.store_clearance_service import StoreClearanceService
from meta.services.store_receipt_service import StoreReceiptService
from meta.services.store_day_close_service import StoreDayCloseService
from meta.services.store_shift_service import StoreShiftService
from meta.services.retail_transaction_service import RetailTransactionService
from meta.services.retail_return_service import RetailReturnService


def _data_source():
    from meta.core.action_audit import resolve_action_data_source

    data_source = resolve_action_data_source()
    if data_source is None:
        raise RuntimeError('零售动作需要可用的数据源')
    return data_source


def _actor(params: Dict[str, Any]) -> Any:
    for key in ('actor', 'user_id', 'operator'):
        value = params.get(key)
        if value not in (None, ''):
            return value
    try:
        from meta.core.user_context import current_user

        user = current_user() or {}
    except Exception:  # noqa: BLE001 - 无请求上下文时回落 system
        user = {}
    return (user.get('user_id') or user.get('id') or user.get('username')
            or 'system')


def _run(action):
    """统一执行：领域错误转失败回执（错误码原样透传）。"""
    try:
        return action()
    except RetailError as exc:
        return _fail(exc.message, exc.code)


# --------------------------------------------------------------------- 班次
def open_shift_handler(params: Dict[str, Any],
                       context=None) -> Dict[str, Any]:
    """BO Action：`store_shift.open`（开班）。"""
    params = dict(params or {})

    def action():
        shift = StoreShiftService(_data_source()).open_shift(
            params, actor=_actor(params))
        return _ok(shift, '班次 %s 已开班' % shift.get('shift_no'))

    return _run(action)


def suspend_shift_handler(params: Dict[str, Any],
                          context=None) -> Dict[str, Any]:
    """BO Action：`store_shift.suspend`（挂起）。"""
    params = dict(params or {})
    return _run(lambda: _ok(
        StoreShiftService(_data_source()).suspend_shift(
            _shift_id(params), actor=_actor(params)), '班次已挂起'))


def resume_shift_handler(params: Dict[str, Any],
                         context=None) -> Dict[str, Any]:
    """BO Action：`store_shift.resume`（恢复）。"""
    params = dict(params or {})
    return _run(lambda: _ok(
        StoreShiftService(_data_source()).resume_shift(
            _shift_id(params), actor=_actor(params)), '班次已恢复'))


def blind_close_shift_handler(params: Dict[str, Any],
                              context=None) -> Dict[str, Any]:
    """BO Action：`store_shift.blind_close`（盲关，释放收银台）。"""
    params = dict(params or {})

    def action():
        shift = StoreShiftService(_data_source()).blind_close_shift(
            _shift_id(params), params, actor=_actor(params))
        return _ok(shift, '班次已盲关')

    return _run(action)


def close_shift_handler(params: Dict[str, Any],
                        context=None) -> Dict[str, Any]:
    """BO Action：`store_shift.close`（关账，需现金盘点声明）。"""
    params = dict(params or {})

    def action():
        shift = StoreShiftService(_data_source()).close_shift(
            _shift_id(params), params, actor=_actor(params))
        return _ok(shift, '班次已关账')

    return _run(action)


def void_shift_handler(params: Dict[str, Any],
                       context=None) -> Dict[str, Any]:
    """BO Action：`store_shift.void`（作废，仅无 posted 交易）。"""
    params = dict(params or {})

    def action():
        shift = StoreShiftService(_data_source()).void_shift(
            _shift_id(params), params, actor=_actor(params))
        return _ok(shift, '班次已作废')

    return _run(action)


# --------------------------------------------------------------------- 声明
def add_declaration_handler(params: Dict[str, Any],
                            context=None) -> Dict[str, Any]:
    """BO Action：`store_shift_declaration.add`（追加声明）。"""
    params = dict(params or {})

    def action():
        declaration = StoreShiftService(_data_source()).add_declaration(
            _shift_id(params), params, actor=_actor(params))
        return _ok(declaration, '声明已追加')

    return _run(action)


# --------------------------------------------------------------------- 钱箱
def open_drawer_handler(params: Dict[str, Any],
                        context=None) -> Dict[str, Any]:
    """BO Action：`cash_drawer_session.open`（开箱，备用金派生）。"""
    params = dict(params or {})

    def action():
        session = CashDrawerService(_data_source()).open_session(
            params, actor=_actor(params))
        return _ok(session, '钱箱已开箱')

    return _run(action)


def close_drawer_handler(params: Dict[str, Any],
                         context=None) -> Dict[str, Any]:
    """BO Action：`cash_drawer_session.close`（关箱，记录溢短）。"""
    params = dict(params or {})

    def action():
        session = CashDrawerService(_data_source()).close_session(
            _session_id(params), params, actor=_actor(params))
        return _ok(session, '钱箱已关箱')

    return _run(action)


# --------------------------------------------------------------------- 收货
def post_receipt_note_handler(params: Dict[str, Any],
                              context=None) -> Dict[str, Any]:
    """BO Action：`store_receipt_note.post`（店侧确认收货，差异→tasks）。"""
    params = dict(params or {})

    def action():
        note = StoreReceiptService(_data_source()).confirm_note(
            _note_id(params), params, actor=_actor(params))
        return _ok(note, '收货确认已提交')

    return _run(action)


# --------------------------------------------------------------------- 促销
def submit_promotion_approval_handler(params: Dict[str, Any],
                                      context=None) -> Dict[str, Any]:
    """BO Action：`promotion.submit_approval`（draft → 审批通道）。

    命中审批策略建 ``tasks(type='approval')``，未命中按平台口径免审批直接
    ``approved``；活动状态推进交由服务层（审批与生效分离）。
    """
    params = dict(params or {})

    def action():
        outcome = PromotionService(_data_source()).submit_approval(
            _promotion_id(params), params, actor=_actor(params))
        if outcome.get('already_approved'):
            return _ok(outcome, '促销已审批通过，无需重复提交')
        if outcome.get('required'):
            if outcome.get('task_id'):
                return _ok(outcome, '促销已提交审批，待办 %s'
                           % outcome.get('task_id'))
            return _ok(outcome, '促销已在审批中（在途待办未重复创建）')
        return _ok(outcome, '促销免审批已置 approved，可发布生效')

    return _run(action)


def reject_promotion_handler(params: Dict[str, Any],
                             context=None) -> Dict[str, Any]:
    """BO Action：`promotion.reject`（审批驳回，活动保持 draft）。"""
    params = dict(params or {})

    def action():
        promotion = PromotionService(_data_source()).reject(
            _promotion_id(params), params, actor=_actor(params))
        # [D14-12] 决策-生效协议要求回执 new_status，驳回与通过同口径
        data = dict(promotion)
        data['new_status'] = data.get('status') or 'draft'
        return _ok(data, '促销审批已驳回，活动仍为草稿')

    return _run(action)


def publish_promotion_handler(params: Dict[str, Any],
                              context=None) -> Dict[str, Any]:
    """BO Action：`promotion.publish`（approved → active）。"""
    params = dict(params or {})

    def action():
        promotion = PromotionService(_data_source()).publish(
            _promotion_id(params), params, actor=_actor(params))
        return _ok(promotion, '促销已发布')

    return _run(action)


def revoke_promotion_handler(params: Dict[str, Any],
                             context=None) -> Dict[str, Any]:
    """BO Action：`promotion.revoke`（→ revoked，不可复活）。"""
    params = dict(params or {})

    def action():
        promotion = PromotionService(_data_source()).revoke(
            _promotion_id(params), params, actor=_actor(params))
        return _ok(promotion, '促销已撤销')

    return _run(action)


# --------------------------------------------------------------------- 日清
def apply_clearance_handler(params: Dict[str, Any],
                            context=None) -> Dict[str, Any]:
    """BO Action：`store_stock_clearance.apply`（促销实例 + 报损调整单）。"""
    params = dict(params or {})

    def action():
        result = StoreClearanceService(_data_source()).apply(
            _clearance_id(params), params, actor=_actor(params))
        return _ok(result, '日清已执行')

    return _run(action)


# --------------------------------------------------------------- POS 交易（R4）
def submit_transaction_handler(params: Dict[str, Any],
                               context=None) -> Dict[str, Any]:
    """BO Action：`retail_transaction.submit`（幂等提交，重复补传返回原单）。"""
    params = dict(params or {})

    def action():
        receipt = RetailTransactionService(_data_source()).submit(
            params, actor=_actor(params))
        if receipt.get('duplicate'):
            return _ok(receipt, '交易已存在，返回原单（不重复扣库）')
        if not receipt.get('settlement_posted', True):
            return _ok(receipt, '交易已落账（迟到交易，settlement_posted=false）')
        return _ok(receipt, '交易已落账，库存过账待执行')

    return _run(action)


def post_transaction_handler(params: Dict[str, Any],
                             context=None) -> Dict[str, Any]:
    """BO Action：`retail_transaction.post`（库存过账 / 重试，幂等）。"""
    params = dict(params or {})

    def action():
        receipt = RetailTransactionService(_data_source()).post(
            _transaction_id(params), actor=_actor(params))
        if receipt.get('posting_state') == 'failed':
            return _fail('库存过账失败，已生成重试任务',
                         'RETAIL_TXN_POSTING_FAILED')
        return _ok(receipt, '库存已过账')

    return _run(action)


def void_transaction_handler(params: Dict[str, Any],
                             context=None) -> Dict[str, Any]:
    """BO Action：`retail_transaction.void`（当日作废，生成反向交易）。"""
    params = dict(params or {})

    def action():
        result = RetailTransactionService(_data_source()).void(
            _transaction_id(params), params, actor=_actor(params))
        message = ('交易已作废（已存在反向交易）' if result.get('duplicate')
                   else '交易已作废，反向交易已生成')
        return _ok(result, message)

    return _run(action)


# --------------------------------------------------------------------- 日结
def reconcile_day_close_handler(params: Dict[str, Any],
                                context=None) -> Dict[str, Any]:
    """BO Action：`store_day_close.reconcile`（重算并写行快照）。"""
    params = dict(params or {})

    def action():
        data = StoreDayCloseService(_data_source()).reconcile(
            _day_close_id(params), actor=_actor(params))
        return _ok(data, '日结已重算（%s）' % data.get('status'))

    return _run(action)


def close_day_close_handler(params: Dict[str, Any],
                            context=None) -> Dict[str, Any]:
    """BO Action：`store_day_close.close`（关账锁单 + 差异任务，幂等）。"""
    params = dict(params or {})

    def action():
        data = StoreDayCloseService(_data_source()).close(
            _day_close_id(params), params, actor=_actor(params))
        if data.get('duplicate'):
            return _ok(data, '日结已关账，返回原快照（不重复建任务）')
        return _ok(data, '日结已关账')

    return _run(action)


# --------------------------------------------------------------- 退货（R5）
def _return_service() -> RetailReturnService:
    return RetailReturnService(_data_source())


def create_return_handler(params: Dict[str, Any],
                          context=None) -> Dict[str, Any]:
    """BO Action：`retail_return.create`（建单 + 免审直通 / 待审批）。"""
    params = dict(params or {})

    def action():
        result = _return_service().create_return(
            params, actor=_actor(params))
        message = ('退货单 %s 已建单（待审批）' % result.get('return_no')
                   if result.get('approval_required')
                   else '退货单 %s 已建单（已审批）' % result.get('return_no'))
        return _ok(result, message)

    return _run(action)


def submit_return_approval_handler(params: Dict[str, Any],
                                   context=None) -> Dict[str, Any]:
    """BO Action：`retail_return.submit_approval`（提交审批）。"""
    params = dict(params or {})

    def action():
        result = _return_service().submit_approval(
            _return_id(params), params, actor=_actor(params))
        return _ok(result, '退货单已提交审批')

    return _run(action)


def approve_return_handler(params: Dict[str, Any],
                           context=None) -> Dict[str, Any]:
    """BO Action：`retail_return.approve`（审批通过）。"""
    params = dict(params or {})

    def action():
        result = _return_service().approve(
            _return_id(params), params, actor=_actor(params))
        return _ok(result, '退货单审批通过')

    return _run(action)


def reject_return_handler(params: Dict[str, Any],
                          context=None) -> Dict[str, Any]:
    """BO Action：`retail_return.reject`（审批驳回）。"""
    params = dict(params or {})

    def action():
        result = _return_service().reject(
            _return_id(params), params, actor=_actor(params))
        return _ok(result, '退货单已驳回')

    return _run(action)


def post_return_handler(params: Dict[str, Any],
                        context=None) -> Dict[str, Any]:
    """BO Action：`retail_return.post`（过账：处置 + 退款支付行）。"""
    params = dict(params or {})

    def action():
        result = _return_service().post_return(
            _return_id(params), params, actor=_actor(params))
        return _ok(result, '退货单已过账')

    return _run(action)


def reverse_return_handler(params: Dict[str, Any],
                           context=None) -> Dict[str, Any]:
    """BO Action：`retail_return.reverse`（冲正：新单 + 原单 reversed）。"""
    params = dict(params or {})

    def action():
        result = _return_service().reverse_return(
            _return_id(params), params, actor=_actor(params))
        return _ok(result, '退货单已冲正')

    return _run(action)


# --------------------------------------------------------------------- 入参
def _shift_id(params: Dict[str, Any]) -> Any:
    return params.get('shift_id') or params.get('id')


def _session_id(params: Dict[str, Any]) -> Any:
    return params.get('session_id') or params.get('id')


def _note_id(params: Dict[str, Any]) -> Any:
    return params.get('note_id') or params.get('id')


def _promotion_id(params: Dict[str, Any]) -> Any:
    return params.get('promotion_id') or params.get('id')


def _clearance_id(params: Dict[str, Any]) -> Any:
    return (params.get('store_stock_clearance_id')
            or params.get('clearance_id') or params.get('id'))


def _transaction_id(params: Dict[str, Any]) -> Any:
    return (params.get('transaction_id')
            or params.get('retail_transaction_id') or params.get('id'))


def _day_close_id(params: Dict[str, Any]) -> Any:
    return (params.get('day_close_id')
            or params.get('store_day_close_id') or params.get('id'))


def _return_id(params: Dict[str, Any]) -> Any:
    return (params.get('return_id') or params.get('retail_return_id')
            or params.get('id'))
