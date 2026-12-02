# -*- coding: utf-8 -*-
"""[W4 2026-12-02] 返利三张报表（RB-26）

依据:
  docs/superpowers/specs/2026-12-02-rebate-domain-spec.md v0.7 FR-013
  docs/superpowers/plans/2026-12-02-rebate-domain-execution-plan.md RB-26

三张只读报表：
  - 业务量报表：按商品汇总，可下钻到事实行；有快照时直接读快照。
  - 应计报表：按期间列出应计台账与滚动余额。
  - 结算报表：列出结算单并可下钻到行/快照/回放证据。

回放规则：结算回放只读快照 + 合同配置，不写业务表，不触发重算。
"""
from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional

from meta.core.datasource import get_data_source
from meta.services.rebate_accrual_service import RebateAccrualService
from meta.services.rebate_settlement_service import (
    LINE_TABLE,
    SETTLEMENT_TABLE,
    RebateSettlementService,
)
from meta.services.rebate_volume_service import RebateVolumeService

ACTIVE_SETTLEMENT_STATUSES = ('posted', 'closed')


def _dec(value: Any, default: str = '0') -> Decimal:
    if value is None or value == '':
        return Decimal(default)
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return Decimal(default)


def _json(value: Any, default: Any) -> Any:
    if value is None or value == '':
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def _same_number(left: Any, right: Any) -> bool:
    return _dec(left) == _dec(right)


class RebateReportService:
    """返利报表查询（只读，不产生任何副作用）。"""

    def __init__(self, data_source: Any = None):
        self._ds = data_source
        self._volume = RebateVolumeService(data_source)
        self._accrual = RebateAccrualService(data_source)
        self._settlement = RebateSettlementService(data_source)

    @property
    def ds(self):
        if self._ds is None:
            self._ds = get_data_source()
        return self._ds

    # ------------------------------------------------------------ 业务量报表
    def volume_report(self, contract_id: Any, period_from: Any,
                      period_to: Any, use_accrual_basis: bool = False,
                      snapshot_id: Any = None) -> Dict[str, Any]:
        """按商品汇总业务量；传 snapshot_id 时优先读冻结快照。"""
        contract = self._volume.get_contract(contract_id)
        if snapshot_id:
            snapshot = self._volume.get_snapshot(snapshot_id)
            details = _json(snapshot.get('detail_json'), [])
            total_value = snapshot.get('total_volume')
            total_qty = snapshot.get('total_qty')
            fact_count = snapshot.get('fact_count')
            period_from = snapshot.get('period_from')
            period_to = snapshot.get('period_to')
            date_basis = (snapshot.get('accrual_basis') if use_accrual_basis
                          else snapshot.get('settlement_basis'))
        else:
            result = self._volume.aggregate(
                contract_id, period_from, period_to,
                use_accrual_basis=use_accrual_basis)
            details = result['details']
            total_value = result['total_value']
            total_qty = result['total_qty']
            fact_count = result['fact_count']
            date_basis = result['date_basis']

        rows = []
        for detail in details:
            facts = detail.get('facts') or []
            rows.append({
                'item_id': detail.get('item_id'),
                'qty': str(_dec(detail.get('qty'))),
                'value': str(_dec(detail.get('value'))),
                'fact_count': len(facts) or len(detail.get('fact_ids') or []),
                'fact_ids': detail.get('fact_ids') or [],
                'facts': facts,
            })
        rows.sort(key=lambda r: r.get('item_id') or 0)
        return {
            'contract_id': contract_id,
            'direction': contract.get('direction') or 'customer',
            'period_from': str(period_from),
            'period_to': str(period_to),
            'use_accrual_basis': bool(use_accrual_basis),
            'date_basis': date_basis,
            'snapshot_id': snapshot_id,
            'total_value': str(_dec(total_value)),
            'total_qty': str(_dec(total_qty)),
            'fact_count': fact_count,
            'rows': rows,
        }

    def volume_drilldown(self, snapshot_id: Any,
                         item_id: Any = None) -> List[Dict[str, Any]]:
        """从冻结快照下钻到事实行，可选按商品过滤。"""
        snapshot = self._volume.get_snapshot(snapshot_id)
        details = _json(snapshot.get('detail_json'), [])
        facts = []
        for detail in details:
            if item_id is not None and detail.get('item_id') != item_id:
                continue
            for fact in detail.get('facts') or []:
                row = dict(fact)
                row['item_id'] = detail.get('item_id')
                facts.append(row)
        return facts

    # ------------------------------------------------------------ 应计报表
    def accrual_report(self, contract_id: Any,
                       period_from: Any = None,
                       period_to: Any = None) -> Dict[str, Any]:
        contract = self._accrual.get_contract(contract_id)
        frequency = contract.get('accrual_frequency') or 'month'
        rows = self._accrual.list_accruals(contract_id)
        rows.sort(key=lambda r: str(r.get('period') or ''))

        out = []
        running = Decimal('0')
        posted_total = Decimal('0')
        reversed_total = Decimal('0')
        for row in rows:
            if not self._period_overlaps(
                    frequency, row.get('period'), period_from, period_to):
                continue
            amount = _dec(row.get('amount'))
            status = row.get('status')
            if status == 'posted':
                running += amount
                posted_total += amount
            elif status == 'reversed':
                reversed_total += amount
            out.append({
                'id': row.get('id'),
                'period': row.get('period'),
                'accrual_type': row.get('accrual_type'),
                'amount': str(amount),
                'status': status,
                'contract_version': row.get('contract_version'),
                'running_balance': str(running),
            })
        return {
            'contract_id': contract_id,
            'frequency': frequency,
            'rows': out,
            'posted_total': str(posted_total),
            'reversed_total': str(reversed_total),
            'balance': str(self._accrual.balance(contract_id)),
        }

    def _period_overlaps(self, frequency: str, period: Any,
                         period_from: Any, period_to: Any) -> bool:
        if not period_from and not period_to:
            return True
        if not period:
            return True
        try:
            start, end = self._accrual._period_bounds(frequency, str(period))
        except Exception:  # noqa: BLE001 - 无法解析时按周期编码字面比较
            code = str(period)
            if period_from and code < str(period_from)[:len(code)]:
                return False
            if period_to and code > str(period_to)[:len(code)]:
                return False
            return True
        if period_from and str(end) < str(period_from):
            return False
        if period_to and str(start) > str(period_to):
            return False
        return True

    # ------------------------------------------------------------ 结算报表
    def settlement_report(self, contract_id: Any = None,
                          status: Optional[str] = None) -> Dict[str, Any]:
        filters = {}
        if contract_id is not None:
            filters['contract_id'] = contract_id
        if status:
            filters['status'] = status
        rows = self.ds.find(SETTLEMENT_TABLE, filters) or []
        rows.sort(key=lambda r: (str(r.get('period_from') or ''),
                                 r.get('id') or 0))
        out = []
        total_net = Decimal('0')
        for row in rows:
            net = _dec(row.get('net_amount'))
            out.append({
                'id': row.get('id'),
                'code': row.get('code'),
                'contract_id': row.get('contract_id'),
                'contract_version': row.get('contract_version'),
                'settlement_type': row.get('settlement_type'),
                'period_from': row.get('period_from'),
                'period_to': row.get('period_to'),
                'status': row.get('status'),
                'currency': row.get('currency'),
                'gross_amount': str(_dec(row.get('gross_amount'))),
                'previously_settled': str(_dec(row.get('previously_settled'))),
                'net_amount': str(net),
                'snapshot_id': row.get('snapshot_id'),
                'calendar_id': row.get('calendar_id'),
            })
            if row.get('status') in ACTIVE_SETTLEMENT_STATUSES:
                total_net += net
        return {
            'contract_id': contract_id,
            'status': status,
            'rows': out,
            'settlement_count': len(out),
            'posted_net_total': str(total_net),
        }

    def settlement_drilldown(self, settlement_id: Any) -> Dict[str, Any]:
        settlement = self._settlement.get_settlement(settlement_id)
        lines = self.ds.find(LINE_TABLE, {
            'settlement_id': settlement_id}) or []
        lines.sort(key=lambda r: r.get('line_no') or 0)
        snapshot = None
        if settlement.get('snapshot_id'):
            snapshot = self._volume.get_snapshot(settlement['snapshot_id'])
        return {
            'settlement': settlement,
            'lines': lines,
            'snapshot': snapshot,
            'replay': self.replay_settlement(settlement_id),
        }

    def replay_settlement(self, settlement_id: Any) -> Dict[str, Any]:
        """只读回放：用冻结快照 + 合同配置重算，不写任何业务表。"""
        settlement = self._settlement.get_settlement(settlement_id)
        contract = self._settlement.get_contract(settlement['contract_id'])
        snapshot = self._volume.ensure_snapshot(settlement.get('snapshot_id'))
        volume = _dec(snapshot.get('total_volume'))

        gross = self._accrual.entitled_amount(
            contract, volume, role='settlement')
        previously = self._settlement._previously_settled(settlement)
        net = self._accrual._round(contract, gross - previously)

        stored = {
            'gross_amount': _dec(settlement.get('gross_amount')),
            'previously_settled': _dec(settlement.get('previously_settled')),
            'net_amount': _dec(settlement.get('net_amount')),
        }
        replayed = {
            'gross_amount': gross,
            'previously_settled': previously,
            'net_amount': net,
        }
        matches = all(_same_number(stored[k], replayed[k]) for k in stored)
        return {
            'settlement_id': settlement_id,
            'snapshot_id': settlement.get('snapshot_id'),
            'contract_version': settlement.get('contract_version'),
            'config_hash': snapshot.get('config_hash'),
            'snapshot_volume': str(volume),
            'stored': {k: str(v) for k, v in stored.items()},
            'replayed': {k: str(v) for k, v in replayed.items()},
            'matches': matches,
        }