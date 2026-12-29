# -*- coding: utf-8 -*-
"""
返利结算与兑现服务（W3 / RB-16 ~ RB-23）
=======================================

职责：
- 结算单创建：冻结业务量快照，按结算口径（settlement_basis）取数；
- 结算计算：累计式 / 单独式、最终结算、差额结算；取整与行分摊；
- 审批阈值：净额超阈值或负向结算（借项）强制审批；
- 过账：复用 `grir_accrual_run` 的分录原语约定，不新建凭证表；
- 兑现：贷项金额 = 结算单净额，经注入的 credit_issuer 落地。

约定：
- 金额舍入统一走 `meta/core/rounding.py`（经 RebateAccrualService._round）；
- 业务量口径计算复用 `RebateAccrualService.entitled_amount(role='settlement')`；
- 结算一经计算即冻结，不再回读事实表。
"""
from __future__ import annotations

import json
import logging
import threading
from datetime import date, datetime
from decimal import Decimal, ROUND_DOWN
from typing import Any, Callable, Dict, List, Optional

from meta.core.document_lifecycle import ConfirmationSpec, DocumentLifecycleService
from meta.core.metadata_resolver import MetadataResolver
from meta.core.datasource import get_data_source
from meta.services.rebate_accrual_service import RebateAccrualService
from meta.services.rebate_volume_service import RebateVolumeService
from meta.core.coercion import now_iso
from meta.core.rounding import round_by_mode

SETTLEMENT_TABLE = MetadataResolver.table_name('rebate_settlement', 'rebate_settlement')
LINE_TABLE = MetadataResolver.table_name('rebate_settlement_line', 'rebate_settlement_line')
CALENDAR_TABLE = MetadataResolver.table_name('rebate_settlement_calendar', 'rebate_settlement_calendar')
CONTRACT_TABLE = MetadataResolver.table_name('rebate_contract', 'rebate_contract')
CONTRACT_TYPE_TABLE = MetadataResolver.table_name('rebate_contract_type', 'rebate_contract_type')
CONDITION_TABLE = MetadataResolver.table_name('rebate_condition', 'rebate_condition')

SETTLEMENT_TYPES = ('partial', 'final', 'delta')
PARTIAL_MODES = ('cumulative', 'separate')
SETTLEABLE_CONTRACT_STATUSES = ('released',)
SETTLED_STATUSES = ('posted', 'closed')

logger = logging.getLogger(__name__)


class RebateSettlementError(ValueError):
    """带业务错误码的结算异常。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _dec(value: Any) -> Decimal:
    if value is None or value == '':
        return Decimal('0')
    return Decimal(str(value))


def _parse_date(value: Any) -> Optional[date]:
    if value is None or value == '':
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    return date.fromisoformat(str(value)[:10])


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


class RebateSettlementService:
    """返利结算单业务服务（无状态，可单测）。"""

    def __init__(self, data_source: Any = None,
                 credit_issuer: Optional[Callable[[Dict[str, Any]], Any]] = None,
                 fulfillment_service: Any = None):
        self._ds = data_source
        self.credit_issuer = credit_issuer
        self.fulfillment_service = fulfillment_service
        self._locks: Dict[Any, threading.Lock] = {}
        self._locks_guard = threading.Lock()

    # ------------------------------------------------------------ 基础
    @property
    def ds(self):
        if self._ds is None:
            self._ds = get_data_source()
        return self._ds

    def _accrual(self) -> RebateAccrualService:
        return RebateAccrualService(self.ds)

    def _volume(self) -> RebateVolumeService:
        return RebateVolumeService(self.ds)

    def contract_lock(self, contract_id: Any) -> threading.Lock:
        """同一合同的结算运行串行化（进程内）。"""
        with self._locks_guard:
            lock = self._locks.get(contract_id)
            if lock is None:
                lock = threading.Lock()
                self._locks[contract_id] = lock
            return lock

    def get_contract(self, contract_id: Any) -> Dict[str, Any]:
        contract = self.ds.find_by_id(CONTRACT_TABLE, contract_id)
        if not contract:
            raise RebateSettlementError(
                'CONTRACT_NOT_FOUND', '返利合同不存在: {0}'.format(contract_id))
        return contract

    def get_contract_type(self, contract: Dict[str, Any]) -> Dict[str, Any]:
        ctype = self.ds.find_by_id(
            CONTRACT_TYPE_TABLE, contract.get('contract_type_id'))
        return ctype or {}

    def get_settlement(self, settlement_id: Any) -> Dict[str, Any]:
        row = self.ds.find_by_id(SETTLEMENT_TABLE, settlement_id)
        if not row:
            raise RebateSettlementError(
                'SETTLEMENT_NOT_FOUND', '返利结算单不存在: {0}'.format(settlement_id))
        return row

    def get_calendar(self, calendar_id: Any) -> Dict[str, Any]:
        row = self.ds.find_by_id(CALENDAR_TABLE, calendar_id)
        if not row:
            raise RebateSettlementError(
                'CALENDAR_NOT_FOUND', '结算日历行不存在: {0}'.format(calendar_id))
        return row

    def list_settlements(self, contract_id: Any = None,
                         status: Optional[str] = None) -> List[Dict[str, Any]]:
        filters: Dict[str, Any] = {}
        if contract_id is not None:
            filters['contract_id'] = contract_id
        if status:
            filters['status'] = status
        return self.ds.find(SETTLEMENT_TABLE, filters) or []

    # ------------------------------------------------------------ 状态迁移
    def _ensure_declared_transition(self, settlement: Dict[str, Any],
                                    to_status: str, message: str) -> None:
        """按 YAML 声明的合法边校验状态迁移（状态机唯一事实源）。

        非法边 → `INVALID_SETTLEMENT_STATUS`（与历史错误码一致）；
        元数据不可用时 guard fail-open（与平台既有约定一致）。
        """
        from meta.core.exceptions import StateMachineViolationError
        from meta.core.state_machine_guard import check_declared_state_transition
        from meta.services.state_rule_meta import get_meta_object

        current = settlement.get('status')
        try:
            check_declared_state_transition(
                get_meta_object('rebate_settlement'),
                {'status': current},
                {'status': to_status},
            )
        except StateMachineViolationError as error:
            raise RebateSettlementError(
                'INVALID_SETTLEMENT_STATUS',
                '{0}: {1}'.format(message, current if current else '空'),
            ) from error

    # ------------------------------------------------------------ 创建
    def create_settlement(self, contract_id: Any, settlement_type: str,
                          period_from: Any = None, period_to: Any = None,
                          calendar_id: Any = None,
                          reference_settlement_id: Any = None,
                          snapshot_id: Any = None,
                          currency: Any = None,
                          actor: Optional[str] = None) -> Dict[str, Any]:
        """创建结算单（draft），并冻结业务量快照。"""
        if settlement_type not in SETTLEMENT_TYPES:
            raise RebateSettlementError(
                'INVALID_SETTLEMENT_TYPE',
                '非法结算类型: {0}'.format(settlement_type))
        contract = self.get_contract(contract_id)
        self._assert_contract_settleable(contract, settlement_type)

        if calendar_id:
            calendar = self.get_calendar(calendar_id)
            if calendar.get('contract_id') != contract_id:
                raise RebateSettlementError(
                    'CALENDAR_CONTRACT_MISMATCH', '日历行与合同不一致')
            if calendar.get('status') not in (None, 'open'):
                raise RebateSettlementError(
                    'CALENDAR_NOT_OPEN',
                    '日历行状态不可结算: {0}'.format(calendar.get('status')))
            existing = self._settlement_by_calendar(calendar_id)
            if existing:
                return existing
            period_from = calendar.get('period_from') or period_from
            period_to = calendar.get('period_to') or period_to
            if calendar.get('settlement_type') in SETTLEMENT_TYPES:
                settlement_type = calendar['settlement_type']

        contract_from = _parse_date(period_from or contract.get('valid_from'))
        contract_to = _parse_date(period_to or contract.get('valid_to'))
        if not contract_from or not contract_to:
            raise RebateSettlementError(
                'PERIOD_REQUIRED', '结算区间不能为空')
        if contract_from > contract_to:
            raise RebateSettlementError(
                'INVALID_PERIOD', '结算区间起不能晚于止')

        ref = None
        if settlement_type == 'delta':
            ref = self._resolve_delta_reference(reference_settlement_id)
            if not period_from and not period_to:
                contract_from = _parse_date(ref.get('period_from'))
                contract_to = _parse_date(ref.get('period_to'))

        if settlement_type in ('final', 'delta'):
            self._assert_settlement_uniqueness({
                'contract_id': contract_id,
                'settlement_type': settlement_type,
                'reference_settlement_id': ref.get('id') if ref else None,
            })

        if snapshot_id:
            snapshot = self._volume().ensure_snapshot(snapshot_id)
            if snapshot.get('contract_id') != contract_id:
                raise RebateSettlementError(
                    'SNAPSHOT_CONTRACT_MISMATCH', '快照与合同不一致')
        else:
            snapshot = self._volume().create_snapshot(
                contract_id, contract_from, contract_to, actor=actor)

        now = now_iso()
        row = {
            'code': self._next_code(contract, settlement_type, contract_to),
            'contract_id': contract_id,
            'calendar_id': calendar_id,
            'settlement_type': settlement_type,
            'period_from': contract_from.isoformat(),
            'period_to': contract_to.isoformat(),
            'contract_version': contract.get('version') or 1,
            'settlement_method': contract.get('settlement_method') or 'credit_note',
            'approval_required': 1 if contract.get('approval_required') else 0,
            'tax_inclusive': 1 if contract.get('tax_inclusive') else 0,
            'currency': currency or contract.get('currency') or 'CNY',
            'snapshot_id': snapshot.get('id'),
            'reference_settlement_id': ref.get('id') if ref else None,
            'status': 'draft',
            'attempt': 1,
            'created_at': now,
            'updated_at': now,
            'created_by': actor,
            'updated_by': actor,
        }
        settlement_id = self.ds.insert(SETTLEMENT_TABLE, row)
        saved = self.get_settlement(settlement_id)
        if calendar_id:
            self._mark_calendar(calendar_id, 'settled', actor)
        return saved

    # ------------------------------------------------------------ 计算
    def calculate(self, settlement_id: Any,
                  actor: Optional[str] = None,
                  approver_roles: Optional[Any] = None) -> Dict[str, Any]:
        """计算结算金额、审批标记与结算行（RB-18 ~ RB-21）。"""
        settlement = self.get_settlement(settlement_id)
        if settlement.get('status') in ('calculated', 'approved', 'posted',
                                        'closed', 'reversed'):
            return settlement
        self._ensure_declared_transition(
            settlement, 'calculated', '结算单状态不可计算')

        contract = self.get_contract(settlement['contract_id'])
        ctype = self.get_contract_type(contract)
        snapshot = self._volume().ensure_snapshot(settlement.get('snapshot_id'))
        volume = _dec(snapshot.get('total_volume'))

        accrual = self._accrual()
        gross = accrual.entitled_amount(contract, volume, role='settlement')
        previously = self._previously_settled(settlement)

        accrual_reversed = None
        if settlement.get('settlement_type') == 'final':
            accrual_reversed = accrual.balance(settlement['contract_id'])

        # F-5：含税合同先把应得（含税）还原为不含税应付额；税码来源 原发票行→合同默认。
        tax_inclusive = bool(settlement.get('tax_inclusive'))
        on_date = settlement.get('period_to') or settlement.get('period_from')
        tax_defaults = self._tax_defaults(contract, on_date)
        gross_net = gross
        if tax_inclusive:
            rate = self._effective_tax_rate(snapshot, tax_defaults)
            if rate > 0:
                gross_net = accrual._round(
                    contract, gross / (Decimal('1') + rate / Decimal('100')))
        net = accrual._round(contract, gross_net - previously)

        if net < 0:
            if not self._clawback_allowed(ctype):
                raise RebateSettlementError(
                    'CLAWBACK_NOT_ALLOWED',
                    '合同类型不允许负向结算（clawback）')

        approval_required = self._approval_required(contract, ctype, net)
        settlement_rate, rate_date = self._settlement_rate(
            contract, settlement, snapshot)
        target_tax = (accrual._round(contract, gross - gross_net)
                      if tax_inclusive else None)
        lines = self._allocate_lines(
            contract, net, snapshot, tax_inclusive=tax_inclusive,
            target_tax=target_tax, tax_defaults=tax_defaults)
        tax_amount = sum((_dec(line.get('tax_amount')) for line in lines),
                         Decimal('0'))

        self._replace_lines(settlement_id, lines, actor)
        now = now_iso()
        # 先落金额，策略条件（金额分段）求值时才能读到本次计算值
        self.ds.update(SETTLEMENT_TABLE, settlement_id, {
            'gross_amount': str(gross),
            'previously_settled': str(previously),
            'accrual_reversed': str(accrual_reversed) if accrual_reversed is not None else None,
            'net_amount': str(net),
            'tax_amount': str(tax_amount),
            'settlement_rate': str(settlement_rate),
            'rate_date': rate_date,
            'updated_at': now,
            'updated_by': actor,
        })
        approval = self._resolve_approval(
            settlement_id, net, approver_roles, fallback=approval_required)
        self.ds.update(SETTLEMENT_TABLE, settlement_id, {
            'approval_required': 1 if approval['required'] else 0,
            'approval_status': approval['status'],
            'approval_policy_code': approval.get('policy_code'),
            'approval_snapshot': approval.get('snapshot'),
            'status': 'calculated',
            'updated_at': now,
            'updated_by': actor,
        })
        return self.get_settlement(settlement_id)

    def _settlement_rate(self, contract: Dict[str, Any],
                         settlement: Dict[str, Any],
                         snapshot: Dict[str, Any]):
        """F-4：结算币种≠合同币种时按结算日汇率换算；同币种记 1。

        金额仍以合同币种计算（GL 口径），结算汇率供兑现/换算使用。
        """
        contract_currency = contract.get('currency') or 'CNY'
        settlement_currency = settlement.get('currency') or contract_currency
        if settlement_currency == contract_currency:
            return (Decimal('1'),
                    snapshot.get('rate_date') or str(settlement.get('period_to') or ''))
        rate, rate_date, _source = self._volume()._rate_on(
            contract_currency, settlement_currency,
            settlement.get('period_to') or settlement.get('period_from'))
        if rate is None:
            raise RebateSettlementError(
                'MISSING_EXCHANGE_RATE',
                '结算日缺少 {0}->{1} 汇率'.format(
                    contract_currency, settlement_currency))
        return rate, rate_date

    # ------------------------------------------------------------ 审批
    def approve(self, settlement_id: Any, approved_by: str,
                actor: Optional[str] = None) -> Dict[str, Any]:
        settlement = self.get_settlement(settlement_id)
        if settlement.get('status') == 'approved':
            return settlement
        self._ensure_declared_transition(
            settlement, 'approved', '仅已计算的结算单可审批，当前')
        now = now_iso()
        self.ds.update(SETTLEMENT_TABLE, settlement_id, {
            'status': 'approved',
            'approval_status': 'approved',
            'approved_by': approved_by,
            'approved_at': now,
            'updated_at': now,
            'updated_by': actor or approved_by,
        })
        return self.get_settlement(settlement_id)

    def reject(self, settlement_id: Any, rejected_by: str,
               reason: Optional[str] = None,
               actor: Optional[str] = None) -> Dict[str, Any]:
        """驳回结算单：回到 draft，允许修改后重新计算（保留审批任务审计）。"""
        settlement = self.get_settlement(settlement_id)
        if settlement.get('status') == 'draft':
            return settlement
        self._ensure_declared_transition(
            settlement, 'draft', '仅已计算的结算单可驳回，当前')
        now = now_iso()
        self.ds.update(SETTLEMENT_TABLE, settlement_id, {
            'status': 'draft',
            'approval_status': 'rejected',
            'rejected_by': rejected_by,
            'rejected_at': now,
            'reject_reason': reason,
            'updated_at': now,
            'updated_by': actor or rejected_by,
        })
        return self.get_settlement(settlement_id)

    # ------------------------------------------------------------ 过账
    def post(self, settlement_id: Any, actor: Optional[str] = None,
             credit_issuer: Optional[Callable[[Dict[str, Any]], Any]] = None
             ) -> Dict[str, Any]:
        """过账并尝试兑现；返回 {'settlement', 'doc_effect', 'credit_error'}。"""
        issuer = credit_issuer or self.credit_issuer
        can_fulfill = self.fulfillment_service is not None or issuer is not None
        settlement = self.get_settlement(settlement_id)

        if settlement.get('status') in ('posted', 'closed'):
            # 已过账但未兑现时允许重试兑现（FR-013）。
            if (settlement.get('status') == 'posted' and can_fulfill
                    and not settlement.get('fulfillment_doc_id')
                    and not settlement.get('credit_invoice_id')):
                return self._issue_credit(settlement, issuer, actor)
            return {'settlement': settlement, 'doc_effect': None,
                    'credit_error': None}

        def precheck(row: Dict[str, Any]) -> Dict[str, Any]:
            self._ensure_declared_transition(
                row, 'posted', '结算单状态不可过账')
            self._assert_settlement_uniqueness(row)
            contract = self.get_contract(row['contract_id'])
            ctype = self.get_contract_type(contract)
            net = _dec(row.get('net_amount'))
            if net < 0 and not self._clawback_allowed(ctype):
                raise RebateSettlementError(
                    'CLAWBACK_NOT_ALLOWED', '合同类型不允许负向结算（clawback）')
            if (row.get('approval_required')
                    and row.get('status') != 'approved'
                    and row.get('approval_status') != 'approved'):
                raise RebateSettlementError(
                    'APPROVAL_REQUIRED', '金额超阈值或负向结算，需审批后才能过账')
            return {'accrual_reversed': None}

        def work(row: Dict[str, Any], context: Dict[str, Any]) -> None:
            if row.get('settlement_type') == 'final':
                context['accrual_reversed'] = self._accrual().balance(
                    row['contract_id'])
                self._accrual().reverse(row['contract_id'], actor=actor)

        def apply_status(row: Dict[str, Any], context: Dict[str, Any]) -> None:
            accrual_reversed = context.get('accrual_reversed')
            now = now_iso()
            self.ds.update(SETTLEMENT_TABLE, settlement_id, {
                'status': 'posted',
                'accrual_reversed': (str(accrual_reversed)
                                     if accrual_reversed is not None
                                     else row.get('accrual_reversed')),
                'posted_at': now,
                'updated_at': now,
                'updated_by': actor,
            })

        def replay(row: Dict[str, Any]) -> Dict[str, Any]:
            return {'settlement': row, 'doc_effect': None,
                    'credit_error': None}

        def state_error(_message: str, current: str) -> RebateSettlementError:
            return RebateSettlementError(
                'INVALID_SETTLEMENT_STATUS',
                '结算单状态不可过账: {0}'.format(current if current else '空'))

        outcome = DocumentLifecycleService(self.ds).run_confirmation(
            ConfirmationSpec(
                record_id=settlement_id,
                to_status='posted',
                load=lambda: self.get_settlement(settlement_id),
                from_status=('calculated', 'approved'),
                replay=replay,
                precheck=precheck,
                work=work,
                apply_status=apply_status,
                action='post',
                error=state_error))
        if outcome.replayed:
            return outcome.payload
        posted = self.get_settlement(settlement_id)
        doc_effect = self._posting_effect(posted)

        if can_fulfill:
            result = self._issue_credit(posted, issuer, actor)
            result['doc_effect'] = doc_effect
            return result
        return {'settlement': posted, 'doc_effect': doc_effect,
                'credit_error': None}

    # ------------------------------------------------------------ 冲回 / 关闭 / 取消
    def reverse(self, settlement_id: Any, actor: Optional[str] = None
                ) -> Dict[str, Any]:
        settlement = self.get_settlement(settlement_id)
        if settlement.get('status') == 'reversed':
            return {'settlement': settlement, 'doc_effect': None}
        self._ensure_declared_transition(
            settlement, 'reversed', '仅已过账结算单可冲回，当前')
        net = _dec(settlement.get('net_amount'))
        now = now_iso()
        self.ds.update(SETTLEMENT_TABLE, settlement_id, {
            'status': 'reversed',
            'updated_at': now,
            'updated_by': actor,
        })
        effect = {
            'event_key': 'rebate_settlement:{0}:reversal'.format(settlement_id),
            'primitives': [{
                'name': 'rebate_settlement_reversal',
                'amount': str(-net),
                'currency': settlement.get('currency'),
            }],
        }
        return {'settlement': self.get_settlement(settlement_id),
                'doc_effect': effect}

    def close(self, settlement_id: Any, actor: Optional[str] = None
              ) -> Dict[str, Any]:
        settlement = self.get_settlement(settlement_id)
        if settlement.get('status') == 'closed':
            return settlement
        self._ensure_declared_transition(
            settlement, 'closed', '仅已过账结算单可关闭，当前')
        now = now_iso()
        self.ds.update(SETTLEMENT_TABLE, settlement_id, {
            'status': 'closed',
            'updated_at': now,
            'updated_by': actor,
        })
        return self.get_settlement(settlement_id)

    def cancel(self, settlement_id: Any, actor: Optional[str] = None
               ) -> Dict[str, Any]:
        settlement = self.get_settlement(settlement_id)
        if settlement.get('status') == 'cancelled':
            return settlement
        self._ensure_declared_transition(
            settlement, 'cancelled', '仅草稿/已计算结算单可取消，当前')
        now = now_iso()
        self.ds.update(SETTLEMENT_TABLE, settlement_id, {
            'status': 'cancelled',
            'updated_at': now,
            'updated_by': actor,
        })
        if settlement.get('calendar_id'):
            calendar = self.ds.find_by_id(CALENDAR_TABLE, settlement['calendar_id'])
            if calendar and self._settlement_by_calendar(settlement['calendar_id']) is None:
                self._mark_calendar(settlement['calendar_id'], 'open', actor)
        return self.get_settlement(settlement_id)

    # ------------------------------------------------------------ 内部：校验
    def _assert_contract_settleable(self, contract: Dict[str, Any],
                                    settlement_type: str) -> None:
        status = contract.get('status')
        if status not in SETTLEABLE_CONTRACT_STATUSES:
            raise RebateSettlementError(
                'CONTRACT_NOT_SETTLEABLE',
                '合同状态不可结算: {0}'.format(status))

    def _assert_settlement_uniqueness(self, settlement: Dict[str, Any]) -> None:
        """结算唯一性红线：final 仅一次、final 后禁 partial、同引用仅一个 delta。"""
        settlement_type = settlement.get('settlement_type')
        contract_id = settlement.get('contract_id')
        exclude_id = settlement.get('id')
        if settlement_type == 'final':
            existing = self._settled_settlement(
                contract_id, 'final', exclude_id)
            if existing:
                raise RebateSettlementError(
                    'FINAL_ALREADY_SETTLED',
                    '合同已有最终结算 {0}，最终结算只能成功一次'.format(
                        existing.get('code') or existing.get('id')))
        elif settlement_type == 'partial':
            final = self._settled_settlement(contract_id, 'final', exclude_id)
            if final:
                raise RebateSettlementError(
                    'FINAL_ALREADY_SETTLED',
                    '最终结算 {0} 已过账，不允许再部分结算'.format(
                        final.get('code') or final.get('id')))
        elif settlement_type == 'delta':
            reference_id = settlement.get('reference_settlement_id')
            rows = self.ds.find(
                SETTLEMENT_TABLE,
                {'reference_settlement_id': reference_id}) or []
            for row in rows:
                if row.get('id') == exclude_id:
                    continue
                if (row.get('settlement_type') == 'delta'
                        and row.get('status') in SETTLED_STATUSES):
                    raise RebateSettlementError(
                        'DELTA_ALREADY_SETTLED',
                        '引用结算单已有差额结算 {0}，不允许重复差额'.format(
                            row.get('code') or row.get('id')))

    def _settled_settlement(self, contract_id: Any, settlement_type: str,
                            exclude_id: Any = None
                            ) -> Optional[Dict[str, Any]]:
        ids = self._accrual().family_contract_ids(contract_id)
        for cid in ids:
            for row in self.ds.find(SETTLEMENT_TABLE, {'contract_id': cid}) or []:
                if row.get('id') == exclude_id:
                    continue
                if (row.get('settlement_type') == settlement_type
                        and row.get('status') in SETTLED_STATUSES):
                    return row
        return None

    def _resolve_delta_reference(self, reference_settlement_id: Any) -> Dict[str, Any]:
        if not reference_settlement_id:
            raise RebateSettlementError(
                'DELTA_REFERENCE_REQUIRED', '差额结算必须引用已完成的 final/delta 结算单')
        ref = self.get_settlement(reference_settlement_id)
        if ref.get('settlement_type') not in ('final', 'delta'):
            raise RebateSettlementError(
                'INVALID_DELTA_REFERENCE', '差额结算只能引用 final/delta')
        if ref.get('status') not in SETTLED_STATUSES:
            raise RebateSettlementError(
                'INVALID_DELTA_REFERENCE', '引用结算单尚未完成')
        return ref

    def _settlement_by_calendar(self, calendar_id: Any) -> Optional[Dict[str, Any]]:
        rows = self.ds.find(SETTLEMENT_TABLE, {'calendar_id': calendar_id}) or []
        for row in rows:
            if row.get('status') not in ('cancelled',):
                return row
        return None

    def _clawback_allowed(self, ctype: Dict[str, Any]) -> bool:
        flag = ctype.get('allow_clawback')
        return True if flag is None else bool(flag)

    def _approval_required(self, contract: Dict[str, Any],
                           ctype: Dict[str, Any], net: Decimal) -> bool:
        if contract.get('approval_required'):
            return True
        if net < 0:
            return True
        threshold = ctype.get('approval_threshold')
        if threshold is not None and abs(net) > _dec(threshold):
            return True
        return False

    def _resolve_approval(self, settlement_id: Any, net: Decimal,
                          approver_roles: Optional[Any] = None,
                          fallback: bool = False) -> Dict[str, Any]:
        """平台审批策略为唯一真源；策略不可用时回退阈值规则（F-3 / TBD-5）。"""
        requirement = None
        try:
            from meta.services.document_approval_service import (
                DocumentApprovalResolver,
            )
            requirement = DocumentApprovalResolver(self.ds).resolve(
                'rebate_settlement', settlement_id)
        except Exception as exc:  # 策略表未就绪时保持旧行为
            logger.warning('[rebate] 审批策略解析失败，回退阈值规则: %s', exc)

        if requirement is None:
            return {
                'required': fallback,
                'status': 'pending' if fallback else 'not_required',
                'policy_code': None,
                'snapshot': None,
            }

        required = bool(requirement.get('required')) or net < 0 or fallback
        if not required:
            return {
                'required': False, 'status': 'not_required',
                'policy_code': None, 'snapshot': None,
            }

        steps = requirement.get('steps') or []
        roles = set(approver_roles or ())
        direct = bool(roles) and any(
            str(step.get('approver_type') or '').lower() == 'role'
            and step.get('approver_ref') in roles
            for step in steps)
        snapshot = requirement.get('snapshot')
        return {
            'required': True,
            'status': 'approved' if direct else 'pending',
            'policy_code': requirement.get('policy_code'),
            'snapshot': json.dumps(snapshot, ensure_ascii=False) if snapshot else None,
        }

    # ------------------------------------------------------------ 内部：金额
    def _previously_settled(self, settlement: Dict[str, Any]) -> Decimal:
        settlement_type = settlement.get('settlement_type')
        mode = self._partial_mode(settlement['contract_id'])
        if settlement_type == 'delta':
            ref = self.ds.find_by_id(
                SETTLEMENT_TABLE, settlement.get('reference_settlement_id'))
            return _dec((ref or {}).get('gross_amount'))
        if settlement_type == 'partial' and mode != 'cumulative':
            return Decimal('0')
        ids = self._accrual().family_contract_ids(settlement['contract_id'])
        total = Decimal('0')
        for cid in ids:
            rows = self.ds.find(SETTLEMENT_TABLE, {'contract_id': cid}) or []
            for row in rows:
                if row.get('id') == settlement.get('id'):
                    continue
                if row.get('status') not in SETTLED_STATUSES:
                    continue
                if row.get('settlement_type') not in ('partial',):
                    continue
                total += _dec(row.get('net_amount'))
        return total

    def _partial_mode(self, contract_id: Any) -> str:
        contract = self.get_contract(contract_id)
        mode = contract.get('partial_mode')
        if not mode:
            mode = self.get_contract_type(contract).get('default_partial_mode')
        return mode or 'cumulative'

    # ------------------------------------------------------------ 内部：税
    def _tax_defaults(self, contract: Dict[str, Any],
                      on_date: Any) -> Dict[str, Any]:
        """合同默认税码与税率（原发票行无税码时兜底）。"""
        tax_code_id = contract.get('tax_code_id')
        if not tax_code_id:
            return {'tax_code_id': None, 'rate_percent': Decimal('0')}
        # [B1-2 2026-12-23] 委托唯一解析器（补 half-open 上界）
        from meta.core.tax_rate_resolver import resolve_tax_rate
        row = resolve_tax_rate(self.ds, tax_code_id, str(on_date))
        rate = _dec(row['rate_percent']) if row else Decimal('0')
        return {'tax_code_id': tax_code_id, 'rate_percent': rate}

    def _effective_tax_rate(self, snapshot: Dict[str, Any],
                            tax_defaults: Dict[str, Any]) -> Decimal:
        try:
            details = json.loads(snapshot.get('detail_json') or '[]')
        except (TypeError, ValueError):
            details = []
        total = Decimal('0')
        weighted = Decimal('0')
        for detail in details or []:
            value = abs(_dec(detail.get('value')))
            rate = self._detail_tax_rate(detail, tax_defaults)
            weighted += value * rate
            total += value
        if total <= 0:
            return tax_defaults.get('rate_percent') or Decimal('0')
        return weighted / total

    @staticmethod
    def _detail_tax_rate(detail: Dict[str, Any],
                         tax_defaults: Dict[str, Any]) -> Decimal:
        rate = detail.get('tax_rate_percent')
        if rate is not None and rate != '':
            return _dec(rate)
        return tax_defaults.get('rate_percent') or Decimal('0')

    @staticmethod
    def _detail_tax_source(detail: Dict[str, Any],
                           tax_defaults: Dict[str, Any]) -> str:
        rate = detail.get('tax_rate_percent')
        if rate is not None and rate != '':
            return 'invoice_line'
        if tax_defaults.get('tax_code_id') is not None:
            return 'contract'
        return 'manual'

    def _allocate_lines(self, contract: Dict[str, Any], net: Decimal,
                        snapshot: Dict[str, Any],
                        tax_inclusive: bool = False,
                        target_tax: Optional[Decimal] = None,
                        tax_defaults: Optional[Dict[str, Any]] = None
                        ) -> List[Dict[str, Any]]:
        """最大余数法把单头净额分摊到明细行，保证合计等于单头（RB-20）。

        F-5：逐行按税率拆分税额（half_up），尾差落最后一行；红冲自然取负。
        """
        tax_defaults = tax_defaults or {}
        scale = contract.get('rounding_scale')
        decimals = int(scale) if scale is not None else 2
        quantum = Decimal(1).scaleb(-decimals)
        net = round_by_mode(net, decimals, 'round')
        if net == 0:
            return []

        try:
            details = json.loads(snapshot.get('detail_json') or '[]')
        except (TypeError, ValueError):
            details = []
        details = [d for d in details if d.get('value') is not None]

        if not details:
            return [{'item_id': None, 'category_id': None,
                     'volume_amount': str(_dec(snapshot.get('total_volume'))),
                     'volume_qty': str(_dec(snapshot.get('total_qty'))),
                     'rate': None, 'amount': str(net),
                     'tax_amount': str(target_tax if target_tax is not None
                                       else Decimal('0')),
                     'tax_code_id': tax_defaults.get('tax_code_id'),
                     'tax_rate_percent': (str(tax_defaults.get('rate_percent'))
                                          if tax_defaults.get('rate_percent')
                                          is not None else None),
                     'tax_source': ('contract'
                                    if tax_defaults.get('tax_code_id') is not None
                                    else 'manual'),
                     'basis': _json({'method': 'single_line'})}]

        weights = [abs(_dec(d.get('value'))) for d in details]
        total_weight = sum(weights)
        if total_weight == 0:
            weights = [Decimal('1') for _ in details]
            total_weight = Decimal(len(details))

        target = abs(net)
        sign = Decimal('-1') if net < 0 else Decimal('1')
        raw = [target * w / total_weight for w in weights]
        floors = [r.quantize(quantum, rounding=ROUND_DOWN) for r in raw]
        remainder = target - sum(floors)
        steps = int((remainder / quantum).to_integral_value(rounding=ROUND_DOWN))

        order = sorted(range(len(raw)), key=lambda i: raw[i] - floors[i],
                       reverse=True)
        index = 0
        while steps > 0 and order:
            floors[order[index % len(order)]] += quantum
            steps -= 1
            index += 1

        lines = []
        raw_taxes = []
        for detail, weight, amount in zip(details, weights, floors):
            rate = self._detail_tax_rate(detail, tax_defaults)
            source = self._detail_tax_source(detail, tax_defaults)
            signed_amount = amount * sign
            if tax_inclusive and rate:
                tax = signed_amount * rate / (Decimal('100') + rate)
            else:
                tax = signed_amount * rate / Decimal('100')
            raw_taxes.append(tax)
            lines.append({
                'item_id': detail.get('item_id'),
                'category_id': detail.get('category_id'),
                'volume_amount': str(_dec(detail.get('value'))),
                'volume_qty': str(_dec(detail.get('qty'))),
                'rate': None,
                'amount': str(signed_amount),
                'tax_amount': str(round_by_mode(tax, decimals, 'round')),
                'tax_code_id': (detail.get('tax_code_id')
                                if source == 'invoice_line'
                                else tax_defaults.get('tax_code_id')),
                'tax_rate_percent': str(rate),
                'tax_source': source,
                'basis': _json({
                    'method': 'largest_remainder',
                    'weight': 'value',
                    'weight_value': str(weight),
                    'net_amount': str(net),
                    'tax_inclusive': tax_inclusive,
                }),
            })

        # 尾差归零：差额落在最后一行，保证行税额合计 = 单头税额。
        if lines:
            if target_tax is None:
                target_tax = round_by_mode(sum(raw_taxes, Decimal('0')),
                                           decimals, 'round')
            diff = target_tax - sum(
                (_dec(line['tax_amount']) for line in lines), Decimal('0'))
            if diff:
                lines[-1]['tax_amount'] = str(
                    _dec(lines[-1]['tax_amount']) + diff)
        return lines

    def _replace_lines(self, settlement_id: Any, lines: List[Dict[str, Any]],
                       actor: Optional[str]) -> None:
        existing = self.ds.find(LINE_TABLE, {'settlement_id': settlement_id}) or []
        for row in existing:
            self.ds.delete(LINE_TABLE, row['id'])
        now = now_iso()
        for no, line in enumerate(lines, start=1):
            self.ds.insert(LINE_TABLE, {
                'settlement_id': settlement_id,
                'line_no': no,
                'item_id': line.get('item_id'),
                'category_id': line.get('category_id'),
                'rate_record_id': None,
                'tier_from': None,
                'tier_to': None,
                'volume_amount': line.get('volume_amount'),
                'volume_qty': line.get('volume_qty'),
                'rate': line.get('rate'),
                'amount': line['amount'],
                'tax_amount': line.get('tax_amount'),
                'tax_code_id': line.get('tax_code_id'),
                'tax_rate_percent': line.get('tax_rate_percent'),
                'tax_source': line.get('tax_source'),
                'basis': line.get('basis'),
                'created_at': now,
                'created_by': actor,
                'updated_at': now,
                'updated_by': actor,
            })

    # ------------------------------------------------------------ 内部：过账 / 兑现
    def _posting_effect(self, settlement: Dict[str, Any]) -> Dict[str, Any]:
        net = _dec(settlement.get('net_amount'))
        return {
            'event_key': 'rebate_settlement:{0}:post'.format(settlement.get('id')),
            'primitives': [{
                'name': ('rebate_settlement_credit_note' if net >= 0
                         else 'rebate_settlement_debit_note'),
                'amount': str(abs(net)),
                'currency': settlement.get('currency'),
            }],
        }

    def _issue_credit(self, settlement: Dict[str, Any],
                      issuer: Optional[Callable[[Dict[str, Any]], Any]],
                      actor: Optional[str]) -> Dict[str, Any]:
        """调用兑现入口；失败不撤销过账（FR-013 可重试）。"""
        try:
            method = (settlement.get('settlement_method')
                      or 'credit_note').lower()
            if self.fulfillment_service is not None:
                contract = self.get_contract(settlement['contract_id'])
                fulfilled = self.fulfillment_service.issue(
                    settlement, direction=contract.get('direction'))
                doc_type = fulfilled['doc_type']
                doc_id = fulfilled['doc_id']
            else:
                from meta.services.rebate_fulfillment import resolve_doc_type
                contract = self.get_contract(settlement['contract_id'])
                doc_type = resolve_doc_type(
                    contract.get('direction'), method)
                doc_id = issuer(settlement)
                if isinstance(doc_id, dict):
                    doc_id = doc_id.get('doc_id')
        except Exception as exc:  # noqa: BLE001 - 边界：兑现外部入口失败可重试
            return {'settlement': self.get_settlement(settlement['id']),
                    'doc_effect': None,
                    'credit_error': {'code': 'CREDIT_ISSUE_FAILED',
                                     'message': str(exc)}}
        now = now_iso()
        updates = {
            'fulfillment_doc_type': doc_type,
            'fulfillment_doc_id': doc_id,
            'status': 'closed',
            'updated_at': now,
            'updated_by': actor,
        }
        if doc_type == 'customer_invoice':
            updates['credit_invoice_id'] = doc_id
        self.ds.update(SETTLEMENT_TABLE, settlement['id'], updates)
        return {'settlement': self.get_settlement(settlement['id']),
                'doc_effect': None, 'credit_error': None}

    def _mark_calendar(self, calendar_id: Any, status: str,
                       actor: Optional[str]) -> None:
        # 唯一真源为 rebate_settlement.calendar_id；日历侧不再回填结算单 id
        now = now_iso()
        self.ds.update(CALENDAR_TABLE, calendar_id, {
            'status': status,
            'updated_at': now,
            'updated_by': actor,
        })

    def _next_code(self, contract: Dict[str, Any], settlement_type: str,
                   period_to: date) -> str:
        contract_code = contract.get('code') or contract.get('id')
        rows = self.ds.find(SETTLEMENT_TABLE, {'contract_id': contract['id']}) or []
        seq = len(rows) + 1
        return 'RS-{0}-{1}-{2:04d}'.format(contract_code, settlement_type.upper(), seq)