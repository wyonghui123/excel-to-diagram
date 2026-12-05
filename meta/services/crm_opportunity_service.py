# -*- coding: utf-8 -*-
"""[2026-12-04] CRM 商机服务（spec-crm-platform §5.3 / §14.3 P0-06 / P0-10）。

职责:
  1. 阶段（stage）守卫：只允许单步前进，won / lost 为终态，
     只能由 win / lose 动作进入，不允许直接改 stage。
     阶段顺序的唯一真源是枚举字典 `enum_values.sort_order`
     （enum_type_id = crm_opportunity_stage），本模块不再硬编码。
  2. 终态只读：status ∈ (won, lost) 时拒绝普通更新。
  3. 金额一致性：有行时 amount = Σ line.amount（CRM_AMOUNT_MISMATCH）。
  4. 状态动作：suspend / resume / win / lose / reopen（带事务的领域副作用）。

纪律:
  - crm_opportunities 无 updated_at 列 ⇒ apply_state 一律 updated_at_column=None；
  - 行金额重算由 crm_opportunity_line 拦截器在写后调用 recompute_amount；
  - 不重造销售单据（quotation / contract / order 仍为 SSOT）。
"""
import logging
from datetime import date
from typing import Any, Dict, Mapping, Optional

from meta.core.state_action import apply_state
from meta.core.tenant_sql_guard import apply_tenant_scope

logger = logging.getLogger(__name__)

TABLE = 'crm_opportunities'
OBJECT_TYPE = 'crm_opportunity'
LINE_TABLE = 'crm_opportunity_lines'

STAGE_ENUM_TYPE = 'crm_opportunity_stage'
TERMINAL_STATUS = ('won', 'lost')
AMOUNT_EPSILON = 0.005

CODE_NOT_FOUND = 'CRM_OPP_NOT_FOUND'
CODE_STAGE_SKIP = 'CRM_STAGE_SKIP'
CODE_STAGE_REGRESS = 'CRM_STAGE_REGRESS_DENIED'
CODE_STAGE_UNKNOWN = 'CRM_STAGE_INVALID'
CODE_TERMINAL_LOCKED = 'CRM_OPP_TERMINAL_LOCKED'
CODE_TERMINAL_STAGE = 'CRM_STAGE_TERMINAL_USE_ACTION'
CODE_AMOUNT_MISMATCH = 'CRM_AMOUNT_MISMATCH'
CODE_TRANSITION_DENIED = 'CRM_OPP_TRANSITION_DENIED'


class CrmOpportunityError(ValueError):
    """商机领域错误。"""

    def __init__(self, code: str, message: str, *,
                 field_name: Optional[str] = None,
                 rule: Optional[str] = None):
        self.code = code
        self.field_name = field_name
        self.rule = rule or code
        super().__init__('{0}: {1}'.format(code, message))


def _fetch(ds, opportunity_id: Any) -> Dict[str, Any]:
    if opportunity_id in (None, ''):
        raise CrmOpportunityError(CODE_NOT_FOUND, '缺少商机 ID', field_name='id')
    sql = 'SELECT * FROM {0} WHERE id = ?'.format(TABLE)  # noqa: S608
    sql, params = apply_tenant_scope(
        sql, [opportunity_id], TABLE, data_source=ds)
    rows = ds.query(sql, params)
    if not rows:
        raise CrmOpportunityError(
            CODE_NOT_FOUND, '商机 {0} 不存在'.format(opportunity_id), field_name='id')
    return dict(rows[0])


def ensure_editable(ds, opportunity_id: Any) -> Dict[str, Any]:
    """终态（won / lost）只读守卫；返回当前行快照。"""
    row = _fetch(ds, opportunity_id)
    if row.get('status') in TERMINAL_STATUS:
        raise CrmOpportunityError(
            CODE_TERMINAL_LOCKED,
            '商机 {0} 已进入终态（{1}），请先执行 reopen'.format(
                opportunity_id, row.get('status')),
            field_name='status')
    return row


def stage_order(ds) -> tuple:
    """阶段顺序：唯一真源为枚举字典 ``enum_values.sort_order``。

    CRM 商机阶段的取值与顺序均由元数据维护（v459 种子 / 后台枚举管理），
    代码只按 sort_order 读取，避免与字典双源漂移。
    """
    rows = ds.query(
        'SELECT code FROM enum_values '
        'WHERE enum_type_id = ? AND is_active = 1 '
        'ORDER BY sort_order ASC, id ASC',
        [STAGE_ENUM_TYPE])
    return tuple(str(row.get('code')) for row in rows)


def validate_stage_change(ds, opportunity_id: Any, new_stage: Any,
                          old_stage: Any = None,
                          has_regress_permission: bool = False,
                          close_reason: Any = None) -> None:
    """阶段单步前进/受控回退守卫（spec §14.4 签名）。

    - 阶段顺序来自枚举字典 ``enum_values.sort_order``（见 ``stage_order``）；
    - 终态 status 拒绝任何变更（含 stage）；
    - won / lost 不是 stage 取值，必须使用 win / lose 动作；
    - 前进只允许相邻 +1 步，跳级 → CRM_STAGE_SKIP；
    - 回退一格需 ``crm_opportunity:regress_stage`` 权限 + ``close_reason``，
      否则 → CRM_STAGE_REGRESS_DENIED；多步回退按跳阶拒绝。
    """
    if new_stage in (None, ''):
        return
    row = ensure_editable(ds, opportunity_id)
    current = old_stage or row.get('stage')
    new_stage = str(new_stage)
    if new_stage == current:
        return
    if new_stage in TERMINAL_STATUS:
        raise CrmOpportunityError(
            CODE_TERMINAL_STAGE,
            'won / lost 必须通过赢单 / 输单动作进入，不能直接修改阶段',
            field_name='stage')
    order = stage_order(ds)
    if not order:
        raise CrmOpportunityError(
            CODE_STAGE_UNKNOWN,
            '阶段字典 {0} 未配置或已全部停用'.format(STAGE_ENUM_TYPE),
            field_name='stage')
    if current not in order or new_stage not in order:
        raise CrmOpportunityError(
            CODE_STAGE_UNKNOWN,
            '未知阶段 {0!r}（字典 {1}）'.format(new_stage, STAGE_ENUM_TYPE),
            field_name='stage')
    delta = order.index(new_stage) - order.index(current)
    if delta == 1:
        return
    if delta == -1:
        if not has_regress_permission:
            raise CrmOpportunityError(
                CODE_STAGE_REGRESS,
                '阶段回退需要 crm_opportunity:regress_stage 权限',
                field_name='stage')
        if not close_reason or not str(close_reason).strip():
            raise CrmOpportunityError(
                CODE_STAGE_REGRESS,
                '阶段回退必须填写原因（close_reason）',
                field_name='close_reason')
        return
    raise CrmOpportunityError(
        CODE_STAGE_SKIP,
        '阶段只能单步前进或回退：{0} → {1}'.format(current, new_stage),
        field_name='stage')


def _line_total(ds, opportunity_id: Any):
    """返回 (行数, 行金额合计)。"""
    sql = ('SELECT COUNT(*) AS cnt, COALESCE(SUM(amount), 0) AS total '
           'FROM {0} WHERE opportunity_id = ?'.format(LINE_TABLE))  # noqa: S608
    sql, params = apply_tenant_scope(
        sql, [opportunity_id], LINE_TABLE, data_source=ds)
    rows = ds.query(sql, params)
    if not rows:
        return 0, 0.0
    return int(rows[0].get('cnt') or 0), float(rows[0].get('total') or 0)


def recompute_amount(ds, opportunity_id: Any) -> Optional[float]:
    """行变动后重算父单 amount；无行则不动，返回最新 amount。"""
    count, total = _line_total(ds, opportunity_id)
    if not count:
        rows = ds.query(
            'SELECT amount FROM {0} WHERE id = ?'.format(TABLE), [opportunity_id])
        return float(rows[0]['amount']) if rows and rows[0]['amount'] is not None else None
    ds.execute(
        'UPDATE {0} SET amount = ? WHERE id = ?'.format(TABLE),  # noqa: S608
        (total, opportunity_id))
    return total


def validate_amount_head(ds, opportunity_id: Any, amount: Any) -> None:
    """有行时表头金额必须等于行合计（CRM_AMOUNT_MISMATCH）。"""
    if amount in (None, ''):
        return
    count, total = _line_total(ds, opportunity_id)
    if not count:
        return
    if abs(float(amount) - total) > AMOUNT_EPSILON:
        raise CrmOpportunityError(
            CODE_AMOUNT_MISMATCH,
            '表头金额 {0} 与行合计 {1} 不一致'.format(amount, total),
            field_name='amount')


class CrmOpportunityService:
    """商机写服务（action_runtime service 目标）。"""

    def __init__(self, data_source):
        self.ds = data_source

    def _apply(self, opportunity_id: Any, action: str, *,
               extra_fields: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        from meta.core.transition_service import TransitionConflict

        row = _fetch(self.ds, opportunity_id)
        if row.get('status') in TERMINAL_STATUS and action != 'reopen':
            raise CrmOpportunityError(
                CODE_TERMINAL_LOCKED,
                '商机 {0} 已进入终态（{1}），请先执行 reopen'.format(
                    opportunity_id, row.get('status')),
                field_name='status')
        try:
            return apply_state(
                self.ds, OBJECT_TYPE, TABLE, action, opportunity_id,
                extra_fields=extra_fields, updated_at_column=None,
            )
        except TransitionConflict as exc:
            raise CrmOpportunityError(
                CODE_TRANSITION_DENIED,
                '商机动作 {0} 不允许：{1}'.format(action, exc),
                rule=getattr(exc, 'code', '') or CODE_TRANSITION_DENIED,
            ) from exc

    # ---- 状态动作 ----
    def suspend(self, opportunity_id: Any = None, actor: Any = None) -> Dict[str, Any]:
        extra = {'updated_by': actor} if actor else None
        return self._apply(opportunity_id, 'suspend', extra_fields=extra)

    def resume(self, opportunity_id: Any = None, actor: Any = None) -> Dict[str, Any]:
        extra = {'updated_by': actor} if actor else None
        return self._apply(opportunity_id, 'resume', extra_fields=extra)

    def win(self, opportunity_id: Any = None, actor: Any = None,
            actual_close_date: Any = None, win_reason: Any = None,
            forecast_category: Any = None) -> Dict[str, Any]:
        extra: Dict[str, Any] = {
            'actual_close_date': actual_close_date or date.today().isoformat(),
        }
        if win_reason:
            extra['win_reason'] = win_reason
        if forecast_category:
            extra['forecast_category'] = forecast_category
        if actor:
            extra['updated_by'] = actor
        return self._apply(opportunity_id, 'win', extra_fields=extra)

    def lose(self, opportunity_id: Any = None, actor: Any = None,
             actual_close_date: Any = None, loss_reason: Any = None,
             close_reason: Any = None) -> Dict[str, Any]:
        extra: Dict[str, Any] = {
            'actual_close_date': actual_close_date or date.today().isoformat(),
        }
        if loss_reason:
            extra['loss_reason'] = loss_reason
        if close_reason:
            extra['close_reason'] = close_reason
        if actor:
            extra['updated_by'] = actor
        return self._apply(opportunity_id, 'lose', extra_fields=extra)

    def reopen(self, opportunity_id: Any = None, actor: Any = None) -> Dict[str, Any]:
        extra: Dict[str, Any] = {
            'actual_close_date': None,
            'win_reason': None,
            'loss_reason': None,
            'close_reason': None,
        }
        if actor:
            extra['updated_by'] = actor
        return self._apply(opportunity_id, 'reopen', extra_fields=extra)


def recompute_amount_for(ds, opportunity_id: Any) -> Optional[float]:
    """模块级别名（测试 / 拦截器使用）。"""
    return recompute_amount(ds, opportunity_id)