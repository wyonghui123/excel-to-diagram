# -*- coding: utf-8 -*-
"""零售 D11 · R3 促销活动生命周期服务（状态机 + 求值上下文）。

依据: docs/specs/spec-retail-module-scope-2026-12-13.md §12.7.7（A / B / C）

口径:
  · **唯一求值入口**：POS / 读端点的促销求值一律经 ``evaluate_line``，内部调用
    纯函数求值器 ``promotion_evaluator.evaluate``（D-R37）；服务层不自算折扣。
  · **审批与生效分离**：``approved`` 只表示审批通道（``approval_policy`` +
    ``tasks(type='approval')``）已通过；``active`` 还须落在 ``[valid_from, valid_to)``。
    ``submit_approval`` 是进入审批的唯一入口（命中策略建待办，未命中按平台口径
    免审批直接 approved），发布只做 ``approved → active``，草稿直接发布一律拒
    （审批唯一通道 D-R39）。
  · **单表状态机**：只改 ``promotions.status``，一个 ``_transition()``（D-R35）；
    ``expired`` 由时间窗判定，不依赖后台作业；``revoked`` 不可复活。
  · **范围单点写入**：``promotion_scopes.scope_ref`` 是唯一真源，派生回填列
    （store_id / item_id / item_group_id）由本服务解析，禁止外部手填（D-R38）。
  · 本服务不写 ``rate_record`` / ``inventory_balance``，也不建第二套审批。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

from meta.core.coercion import as_int
from meta.services.approval_task_service import ApprovalTaskService
from meta.services.document_approval_gate import (
    DocumentApprovalGateError, resolve_submit_policy,
)
from meta.services.promotion_evaluator import PriceQuote, evaluate
from meta.services.retail_common import (
    RetailError, now, scoped_rows, tenant_id,
)

PROMOTION_TABLE = 'promotions'
RULE_TABLE = 'promotion_rules'
BINDING_TABLE = 'promotion_rule_bindings'
SCOPE_TABLE = 'promotion_scopes'

STATUS_DRAFT = 'draft'
STATUS_APPROVED = 'approved'
STATUS_ACTIVE = 'active'
STATUS_EXPIRED = 'expired'
STATUS_REVOKED = 'revoked'

STATUSES = frozenset({
    STATUS_DRAFT, STATUS_APPROVED, STATUS_ACTIVE, STATUS_EXPIRED, STATUS_REVOKED,
})
#: 可发布的前置状态：审批已通过（draft 必须先走审批通道）
PUBLISHABLE_STATUSES = frozenset({STATUS_APPROVED})
REVOCABLE_STATUSES = frozenset({
    STATUS_DRAFT, STATUS_APPROVED, STATUS_ACTIVE,
})
TERMINAL_STATUSES = frozenset({STATUS_EXPIRED, STATUS_REVOKED})

#: 范围维度 → 派生回填列（D-R38）
SCOPE_DERIVED_COLUMN = {
    'store': 'store_id',
    'item': 'item_id',
    'item_group': 'item_group_id',
}


def _moment(value: Any) -> str:
    """时刻归一：``YYYY-MM-DD[ HH:MM[:SS]]``（T 分隔统一成空格）。"""
    text = str(value or '').strip().replace('T', ' ')
    return text or now()


class PromotionService:
    """促销活动生命周期 + 求值上下文装配。"""

    def __init__(self, data_source):
        self.ds = data_source

    # ------------------------------------------------------------------ 读
    def get_promotion(self, promotion_id: Any) -> Optional[Dict[str, Any]]:
        rows = scoped_rows(
            self.ds, 'SELECT * FROM promotions WHERE id = ?',
            [promotion_id], PROMOTION_TABLE)
        return rows[0] if rows else None

    def require_promotion(self, promotion_id: Any) -> Dict[str, Any]:
        promotion = self.get_promotion(promotion_id)
        if promotion is None:
            raise RetailError('PROMOTION_NOT_FOUND',
                              '促销活动不存在: %s' % promotion_id,
                              {'promotion_id': promotion_id})
        return promotion

    def list_rules(self, promotion_id: Any) -> List[Dict[str, Any]]:
        """活动下规则：经交易侧绑定表（promotion_rule_bindings）装配。"""
        tid = tenant_id()
        return self.ds.query(
            'SELECT r.* FROM promotion_rule_bindings b '
            '  JOIN promotion_rules r ON r.id = b.promotion_rule_id '
            ' WHERE b.promotion_id = ? AND b.tenant_id = ? AND r.tenant_id = ? '
            ' ORDER BY b.priority ASC, r.version DESC, r.id ASC',
            [promotion_id, tid, tid])

    def list_scopes(self, promotion_id: Any) -> List[Dict[str, Any]]:
        return scoped_rows(
            self.ds,
            'SELECT * FROM promotion_scopes WHERE promotion_id = ? '
            'ORDER BY scope_type ASC, id ASC',
            [promotion_id], SCOPE_TABLE)

    def load_context(self, at: Any = None,
                     store_id: Any = None,
                     item_id: Any = None) -> List[Dict[str, Any]]:
        """装配求值上下文：时间窗内的 approved / active 活动 + 规则 + 范围。

        时间窗过滤在 SQL 里先粗筛（``valid_from <= at < valid_to``），
        最终生效判定仍由 ``promotion_evaluator.is_promotion_effective`` 复算
        （唯一判定，避免 SQL 与纯函数两套口径）。
        """
        moment = _moment(at)
        promotions = scoped_rows(
            self.ds,
            "SELECT * FROM promotions WHERE status IN ('approved', 'active') "
            'AND valid_from <= ? AND valid_to > ? '
            'ORDER BY valid_from ASC, id ASC',
            [moment, moment], PROMOTION_TABLE)
        if not promotions:
            return []
        ids = [row['id'] for row in promotions]
        placeholders = ', '.join('?' for _ in ids)
        tid = tenant_id()
        bindings = self.ds.query(
            'SELECT * FROM promotion_rule_bindings WHERE promotion_id IN (%s) '
            'AND tenant_id = ? ORDER BY priority ASC, id ASC' % placeholders,
            list(ids) + [tid])
        rule_ids = sorted({
            as_int(row.get('promotion_rule_id')) for row in bindings
            if as_int(row.get('promotion_rule_id'))
        })
        rules_by_id: Dict[Any, Dict[str, Any]] = {}
        if rule_ids:
            rule_placeholders = ', '.join('?' for _ in rule_ids)
            for rule in self.ds.query(
                    'SELECT * FROM promotion_rules WHERE id IN (%s) '
                    'AND tenant_id = ?' % rule_placeholders,
                    list(rule_ids) + [tid]):
                rules_by_id[rule.get('id')] = rule
        scopes = scoped_rows(
            self.ds,
            'SELECT * FROM promotion_scopes WHERE promotion_id IN (%s)'
            % placeholders, ids, SCOPE_TABLE)
        rules_by_promotion: Dict[Any, List[Dict[str, Any]]] = {}
        for binding in bindings:
            rule = rules_by_id.get(as_int(binding.get('promotion_rule_id')))
            if rule is None:
                continue
            rules_by_promotion.setdefault(
                binding.get('promotion_id'), []).append(rule)
        scopes_by_promotion: Dict[Any, List[Dict[str, Any]]] = {}
        for scope in scopes:
            scopes_by_promotion.setdefault(
                scope.get('promotion_id'), []).append(scope)
        for promotion in promotions:
            promotion['rules'] = rules_by_promotion.get(promotion.get('id'), [])
            promotion['scopes'] = scopes_by_promotion.get(promotion.get('id'), [])
        return promotions

    def evaluate_line(self, *, base_price: Any, qty: Any = 1,
                      at: Any = None, store_id: Any = None,
                      item_id: Any = None,
                      item_group_ids: Sequence[Any] = (),
                      member_tier: Any = None,
                      decimals: Any = None,
                      rounding: Any = None,
                      negative_net_policy: Any = None) -> Dict[str, Any]:
        """行级求价：基础价 + 促销命中预览（只读，不落库）。

        ``decimals`` / ``rounding`` / ``negative_net_policy`` 透传纯函数求值器
        （WP5/FR-019）；缺省走金额上下文默认（2 位 / half_up / 夹零并标记）。
        """
        ctx = {
            'base_price': base_price,
            'qty': qty,
            'at': _moment(at),
            'store_id': store_id,
            'item_id': item_id,
            'item_group_ids': list(item_group_ids or ()),
            'member_tier': member_tier,
            'promotions': self.load_context(at, store_id, item_id),
        }
        if decimals is not None:
            ctx['decimals'] = decimals
        if rounding is not None:
            ctx['rounding'] = rounding
        if negative_net_policy is not None:
            ctx['negative_net_policy'] = negative_net_policy
        quote: PriceQuote = evaluate(ctx)
        return quote.to_dict()

    # -------------------------------------------------------------- 状态机
    def publish(self, promotion_id: Any, payload: Dict[str, Any] = None,
                actor: Optional[str] = None) -> Dict[str, Any]:
        """发布：``approved → active``（时间窗 / scope / priority 唯一）。"""
        payload = dict(payload or {})
        promotion = self.require_promotion(promotion_id)
        status = str(promotion.get('status') or '').strip()
        if status == STATUS_ACTIVE:
            return promotion  # 幂等：已生效不重复发布
        if status in TERMINAL_STATUSES:
            raise RetailError(
                'PROMOTION_STATE_INVALID',
                '活动 %s 处于 %s，不能发布' % (promotion_id, status),
                {'promotion_id': promotion_id, 'status': status})
        if status not in PUBLISHABLE_STATUSES:
            raise RetailError(
                'PROMOTION_NOT_APPROVED',
                '活动 %s 处于 %s，必须先经审批落 approved 才能发布'
                % (promotion_id, status),
                {'promotion_id': promotion_id, 'status': status})

        valid_from, valid_to = self._ensure_window_and_scope(promotion)
        conflict = self._priority_conflict(promotion, valid_from, valid_to)
        if conflict:
            raise RetailError(
                'PROMOTION_PRIORITY_CONFLICT',
                '活动 %s 与活动 %s 在同一范围同一时间窗内存在同优先级规则'
                % (promotion_id, conflict),
                {'promotion_id': promotion_id, 'conflict_promotion_id': conflict})

        return self._transition(promotion_id, STATUS_APPROVED, STATUS_ACTIVE,
                                actor=actor)

    def revoke(self, promotion_id: Any, payload: Dict[str, Any] = None,
               actor: Optional[str] = None) -> Dict[str, Any]:
        """撤销：除 expired / revoked 外任一状态 → revoked（不可复活）。"""
        payload = dict(payload or {})
        reason = str(payload.get('reason') or '').strip()
        if not reason:
            raise RetailError('PROMOTION_REVOKE_REASON_REQUIRED',
                              '撤销促销必须填写 reason',
                              {'field_name': 'reason'})
        promotion = self.require_promotion(promotion_id)
        status = str(promotion.get('status') or '').strip()
        if status == STATUS_REVOKED:
            return promotion  # 幂等
        if status not in REVOCABLE_STATUSES:
            raise RetailError(
                'PROMOTION_STATE_INVALID',
                '活动 %s 处于 %s，不能撤销' % (promotion_id, status),
                {'promotion_id': promotion_id, 'status': status})
        return self._transition(promotion_id, status, STATUS_REVOKED,
                                actor=actor)

    # ---------------------------------------------------------- 审批通道
    def submit_approval(self, promotion_id: Any, payload: Dict[str, Any] = None,
                        actor: Optional[str] = None) -> Dict[str, Any]:
        """提交审批：``draft`` → 审批通道（不新建审批引擎，D-R39）。

        审批唯一通道 = ``approval_policy`` + ``tasks(type='approval')``：

          · 命中策略 → 建一条审批待办（``doc_ref_type='promotion'``），
            活动保持 ``draft``，审批决策由 ``promotion.approve`` / ``.reject`` 推进；
          · 未命中策略（含 ``approval_enabled=false``）→ 平台口径「免审批」，
            直接落 ``approved``，仍须过时间窗 / scope 校验。

        ``approved`` 只是审批完成，不等于生效——生效仍由 ``publish`` 负责。
        """
        payload = dict(payload or {})
        promotion = self.require_promotion(promotion_id)
        status = str(promotion.get('status') or '').strip()
        if status in (STATUS_APPROVED, STATUS_ACTIVE):
            return {'promotion': promotion, 'required': False,
                    'task_id': None, 'already_approved': True}
        if status in TERMINAL_STATUSES:
            raise RetailError(
                'PROMOTION_STATE_INVALID',
                '活动 %s 处于 %s，不能提交审批' % (promotion_id, status),
                {'promotion_id': promotion_id, 'status': status})
        if status != STATUS_DRAFT:
            raise RetailError(
                'PROMOTION_STATE_INVALID',
                '活动 %s 处于 %s，只有草稿可以提交审批' % (promotion_id, status),
                {'promotion_id': promotion_id, 'status': status})
        # 提交即预检发布前置（时间窗 / scope），避免审批通过后才发现不可发布
        self._ensure_window_and_scope(promotion)

        try:
            outcome = resolve_submit_policy(self.ds, 'promotion', promotion_id)
        except DocumentApprovalGateError as error:
            raise RetailError(
                'PROMOTION_APPROVAL_RESOLVE_FAILED', str(error),
                {'promotion_id': promotion_id}) from error

        if not outcome.get('required'):
            promotion = self._transition(promotion_id, STATUS_DRAFT,
                                         STATUS_APPROVED, actor=actor)
            return {'promotion': promotion, 'required': False,
                    'task_id': None, 'already_approved': False}

        task_id = ApprovalTaskService(self.ds).create_task(
            'promotion', promotion_id,
            policy_snapshot=outcome.get('policy_snapshot'),
            actor=str(actor or ''))
        return {'promotion': self.require_promotion(promotion_id),
                'required': True, 'task_id': task_id, 'already_approved': False}

    def reject(self, promotion_id: Any, payload: Dict[str, Any] = None,
               actor: Optional[str] = None) -> Dict[str, Any]:
        """审批驳回：活动**保持** ``draft``（可修改后重提），不改状态列。

        驳回事实由审批任务（``tasks``）与审计承载；已通过 / 已生效的活动
        不走驳回（需先 ``revoke``），避免审批结果被覆盖。
        """
        payload = dict(payload or {})
        promotion = self.require_promotion(promotion_id)
        status = str(promotion.get('status') or '').strip()
        if status != STATUS_DRAFT:
            raise RetailError(
                'PROMOTION_STATE_INVALID',
                '活动 %s 处于 %s，只有草稿可以被驳回' % (promotion_id, status),
                {'promotion_id': promotion_id, 'status': status})
        return promotion

    # ---------------------------------------------------------------- 内部
    def _ensure_window_and_scope(self, promotion: Dict[str, Any]):
        """时间窗与 scope 前置条件（提交审批 / 发布共用）。返回 (from, to)。"""
        promotion_id = promotion.get('id')
        valid_from = _moment(promotion.get('valid_from'))
        valid_to = _moment(promotion.get('valid_to'))
        if valid_from >= valid_to:
            raise RetailError(
                'PROMOTION_WINDOW_INVALID',
                '活动 %s 失效时间必须晚于生效时间（%s ≥ %s）'
                % (promotion_id, valid_from, valid_to),
                {'field_name': 'valid_to'})
        if not self.list_scopes(promotion_id):
            raise RetailError(
                'PROMOTION_SCOPE_REQUIRED',
                '活动 %s 未声明适用范围，不能提交审批 / 发布' % promotion_id,
                {'promotion_id': promotion_id})
        return valid_from, valid_to

    def _transition(self, promotion_id: Any, from_status: str,
                    to_status: str,
                    actor: Optional[str] = None) -> Dict[str, Any]:
        """单表状态机（D-R35）：CAS 语义，状态已变即拒。"""
        promotion = self.require_promotion(promotion_id)
        current = str(promotion.get('status') or '').strip()
        if current != from_status:
            if current == to_status:
                return promotion
            raise RetailError(
                'PROMOTION_STATE_INVALID',
                '活动 %s 处于 %s，不能转为 %s'
                % (promotion_id, current, to_status),
                {'promotion_id': promotion_id, 'status': current})
        self.ds.update(PROMOTION_TABLE, promotion_id, {
            'status': to_status,
            'updated_by': actor,
        })
        return self.get_promotion(promotion_id) or {}

    def _priority_conflict(self, promotion: Dict[str, Any], valid_from: str,
                           valid_to: str) -> Optional[Any]:
        """同 scope + 同时间窗 + 同 priority 的已生效活动（有则返回其 id）。

        多表 JOIN 不能走 ``scoped_rows``（租户谓词会因 ``tenant_id`` 歧义失败），
        故显式限定 ``p.tenant_id``。
        """
        promotion_id = promotion.get('id')
        rows = self.ds.query(
            'SELECT p.id AS promotion_id FROM promotions p '
            '  JOIN promotion_rule_bindings b ON b.promotion_id = p.id '
            '  JOIN promotion_rule_bindings b2 ON b2.promotion_id = ? '
            '  JOIN promotion_scopes s ON s.promotion_id = p.id '
            '  JOIN promotion_scopes s2 ON s2.promotion_id = ? '
            " WHERE p.status = 'active' AND p.id <> ? AND p.tenant_id = ? "
            '   AND b.tenant_id = p.tenant_id AND b2.tenant_id = p.tenant_id '
            '   AND b.priority = b2.priority '
            '   AND s.scope_type = s2.scope_type AND s.scope_ref = s2.scope_ref '
            '   AND p.valid_from < ? AND p.valid_to > ? '
            ' LIMIT 1',
            [promotion_id, promotion_id, promotion_id, tenant_id(), valid_to,
             valid_from])
        return as_int(rows[0].get('promotion_id')) if rows else None


__all__ = (
    'PromotionService', 'PROMOTION_TABLE', 'STATUSES', 'STATUS_DRAFT',
    'STATUS_APPROVED', 'STATUS_ACTIVE', 'STATUS_EXPIRED', 'STATUS_REVOKED',
    'SCOPE_DERIVED_COLUMN',
)
