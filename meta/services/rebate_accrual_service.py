# -*- coding: utf-8 -*-
"""[W2 2026-12-02] 返利应计（计提 / 冲回 / 手工调整）

依据:
  docs/superpowers/specs/2026-12-02-rebate-domain-spec.md v0.7 FR-007 / FR-008
  docs/superpowers/plans/2026-12-02-rebate-domain-execution-plan.md RB-13 / RB-14

口径:
  - 按合同 accrual_frequency 生成期间；期间计提 = 累计应得 − 已计提（差额）。
  - 幂等键 (contract_id, period, accrual_type, contract_version)，重跑不重复。
  - 已过账记录不可改，只能置 reversed；余额只统计 posted。
"""
from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from meta.core.datasource import get_data_source
from meta.core.rounding import round_amount
from meta.services.rebate_volume_service import (
    RebateVolumeService, _dec, _json,
)

CONTRACT_TABLE = 'rebate_contract'
CONDITION_TABLE = 'rebate_condition'
ACCRUAL_TABLE = 'rebate_accrual'
RATE_RECORD_TABLE = 'rate_records'
RATE_TYPE_TABLE = 'rate_types'

# 聚合口径只允许 released（与 RebateVolumeService 一致），应计同源。
ACCRUABLE_STATUSES = ('released',)
ROUNDING_MODE_MAP = {'half_up': 'round', 'half_even': 'round', 'down': 'floor'}
TIER_MODE_MAP = {'whole_band': 'total', 'progressive': 'incremental'}


class RebateAccrualError(ValueError):
    """应计错误；消息统一为 ``CODE: message``。"""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__('{0}: {1}'.format(code, message))


def _parse_date(value: Any, code: str = 'INVALID_DATE') -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        raise RebateAccrualError(code, '无法解析日期: {0!r}'.format(value))


class RebateAccrualService:
    """返利应计服务。"""

    def __init__(self, data_source: Any = None):
        self._ds = data_source

    @property
    def ds(self):
        if self._ds is None:
            self._ds = get_data_source()
        return self._ds

    # ------------------------------------------------------------ 合同与台账
    def get_contract(self, contract_id: Any) -> Dict[str, Any]:
        contract = self.ds.find_by_id(CONTRACT_TABLE, contract_id)
        if not contract:
            raise RebateAccrualError(
                'CONTRACT_NOT_FOUND', '合同不存在: {0}'.format(contract_id))
        return contract

    def family_contract_ids(self, contract_id: Any) -> List[Any]:
        """同一合同族（版本链）的全部 id，保证修订后余额不重复。"""
        seen = {contract_id}
        frontier = [contract_id]
        while frontier:
            current = frontier.pop()
            row = self.ds.find_by_id(CONTRACT_TABLE, current)
            if not row:
                continue
            candidates = list(self.ds.find(
                CONTRACT_TABLE, {'parent_version_id': current}) or [])
            parent_id = row.get('parent_version_id')
            if parent_id and parent_id not in seen:
                parent = self.ds.find_by_id(CONTRACT_TABLE, parent_id)
                if parent:
                    candidates.append(parent)
            for item in candidates:
                if item['id'] not in seen:
                    seen.add(item['id'])
                    frontier.append(item['id'])
        return sorted(seen, key=str)

    def accrued_total(self, contract_id: Any) -> Decimal:
        total = Decimal('0')
        for cid in self.family_contract_ids(contract_id):
            for row in self.ds.find(
                    ACCRUAL_TABLE, {'contract_id': cid, 'status': 'posted'}) or []:
                total += _dec(row.get('amount'))
        return total

    def balance(self, contract_id: Any) -> Decimal:
        contract = self.get_contract(contract_id)
        return self._round(contract, self.accrued_total(contract_id))

    # ------------------------------------------------------------ 期间
    def period_of(self, frequency: str, as_of: Any) -> Tuple[str, str, str]:
        """返回 (period_code, start, end)，end 为闭区间末日。"""
        day = _parse_date(as_of)
        frequency = frequency or 'month'
        if frequency == 'day':
            return day.isoformat(), day.isoformat(), day.isoformat()
        if frequency == 'week':
            iso = day.isocalendar()
            start = day - timedelta(days=iso[2] - 1)
            end = start + timedelta(days=6)
            return '{0}-W{1:02d}'.format(iso[0], iso[1]), start.isoformat(), end.isoformat()
        if frequency == 'month':
            start = day.replace(day=1)
            end = (start.replace(year=start.year + 1, month=1)
                   if start.month == 12 else start.replace(month=start.month + 1))
            end = end - timedelta(days=1)
            return start.strftime('%Y-%m'), start.isoformat(), end.isoformat()
        if frequency == 'quarter':
            q = (day.month - 1) // 3 + 1
            start = date(day.year, (q - 1) * 3 + 1, 1)
            end_month = (q - 1) * 3 + 1
            end = (date(day.year + 1, 1, 1) if end_month == 10
                   else date(day.year, end_month + 3, 1)) - timedelta(days=1)
            return '{0}-Q{1}'.format(day.year, q), start.isoformat(), end.isoformat()
        if frequency == 'year':
            start = date(day.year, 1, 1)
            end = date(day.year, 12, 31)
            return str(day.year), start.isoformat(), end.isoformat()
        raise RebateAccrualError(
            'FREQUENCY_UNSUPPORTED', '不支持的应计频率: {0}'.format(frequency))

    def _period_bounds(self, frequency: str, period: str) -> Tuple[str, str]:
        """由期间编码推导 (start, end)；编码格式与 period_of 一致。"""
        frequency = frequency or 'month'
        text = str(period)
        if frequency == 'day':
            day = _parse_date(text)
            return day.isoformat(), day.isoformat()
        if frequency == 'week':
            year, week = text.split('-W')
            start = date.fromisocalendar(int(year), int(week), 1)
            return start.isoformat(), (start + timedelta(days=6)).isoformat()
        if frequency == 'month':
            year, month = (int(x) for x in text.split('-'))
            return self.period_of('month', date(year, month, 1))[1:]
        if frequency == 'quarter':
            year, q = text.split('-Q')
            month = (int(q) - 1) * 3 + 1
            start = date(int(year), month, 1)
            return self.period_of('quarter', start)[1:]
        if frequency == 'year':
            start = date(int(text), 1, 1)
            return self.period_of('year', start)[1:]
        raise RebateAccrualError(
            'FREQUENCY_UNSUPPORTED', '不支持的应计频率: {0}'.format(frequency))

    # ------------------------------------------------------------ 计算
    def _round(self, contract: Dict[str, Any], amount: Decimal) -> Decimal:
        scale = contract.get('rounding_scale')
        decimals = int(scale) if scale is not None else 2
        mode = ROUNDING_MODE_MAP.get(
            contract.get('rounding_mode') or 'half_up', 'round')
        return round_amount(amount, decimals, mode)

    def _condition_rate(self, contract: Dict[str, Any],
                        role: str = 'accrual') -> Dict[str, Any]:
        rows = self.ds.find(
            CONDITION_TABLE, {'contract_id': contract['id'], 'role': role}) or []
        actives = [r for r in rows if (r.get('status') or 'active') == 'active']
        if not actives:
            raise RebateAccrualError(
                'ACCRUAL_CONDITION_MISSING', '合同缺少{0}条件: {1}'.format(
                    role, contract['id']))
        condition = sorted(actives, key=lambda r: r.get('id') or 0)[0]
        rate_record = self.ds.find_by_id(
            RATE_RECORD_TABLE, condition.get('rate_record_id'))
        if not rate_record:
            raise RebateAccrualError(
                'RATE_RECORD_NOT_FOUND', '应计条件费率为空: {0}'.format(
                    condition.get('id')))
        rate_type = self.ds.find_by_id(
            RATE_TYPE_TABLE, condition.get('rate_type_id')) or {}
        return {
            'condition': condition,
            'rate_record': rate_record,
            'rate_type': rate_type,
            'calc_type': rate_type.get('calc_type') or 'percent',
            'scale': _json(rate_record.get('scale'), []),
            'semantic': TIER_MODE_MAP.get(
                contract.get('tier_mode') or '',
                rate_record.get('scale_semantic') or 'total'),
        }

    @staticmethod
    def _tier_rate(tier: Dict[str, Any], calc_type: str) -> Decimal:
        key = 'value' if calc_type == 'fixed' else 'rate'
        raw = tier.get(key)
        if raw is None:
            raw = tier.get('rate', tier.get('value', 0))
        return _dec(raw)

    def _scale_amount(self, volume: Decimal, scale: List[Dict[str, Any]],
                      semantic: str, calc_type: str) -> Decimal:
        tiers = sorted(scale, key=lambda t: _dec(t.get('from')))
        if volume <= 0:
            rate = self._tier_rate(tiers[0], calc_type)
            return volume * rate / Decimal('100') if calc_type == 'percent' else volume * rate
        if semantic == 'incremental':
            total = Decimal('0')
            for tier in tiers:
                low = _dec(tier.get('from'))
                high = tier.get('to')
                upper = volume if high is None else min(volume, _dec(high))
                if upper <= low:
                    continue
                rate = self._tier_rate(tier, calc_type)
                segment = upper - low
                total += (segment * rate / Decimal('100')
                          if calc_type == 'percent' else segment * rate)
            return total
        chosen = tiers[-1]
        for tier in tiers:
            low = _dec(tier.get('from'))
            high = tier.get('to')
            if volume >= low and (high is None or volume < _dec(high)):
                chosen = tier
                break
        rate = self._tier_rate(chosen, calc_type)
        return volume * rate / Decimal('100') if calc_type == 'percent' else volume * rate

    def entitled_amount(self, contract: Dict[str, Any], volume: Decimal,
                        role: str = 'accrual') -> Decimal:
        rate = self._condition_rate(contract, role)
        calc_type = rate['calc_type']
        if rate['scale']:
            amount = self._scale_amount(
                volume, rate['scale'], rate['semantic'], calc_type)
        else:
            record = rate['rate_record']
            if calc_type == 'fixed':
                rate_qty = _dec(record.get('rate_qty'), '1') or Decimal('1')
                amount = volume / rate_qty * _dec(record.get('value'))
            else:
                amount = volume * _dec(record.get('rate')) / Decimal('100')
        return self._round(contract, amount)

    # ------------------------------------------------------------ 计提
    def _fact_hash(self, contract: Dict[str, Any], period: str,
                   volume: Dict[str, Any]) -> str:
        payload = {
            'contract_id': contract['id'],
            'version': contract.get('version'),
            'period': period,
            'total_value': str(volume['total_value']),
            'fact_count': volume['fact_count'],
        }
        text = json.dumps(payload, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(text.encode('utf-8')).hexdigest()[:32]

    def _insert(self, contract: Dict[str, Any], period: str, accrual_type: str,
                amount: Decimal, fact_hash: str, actor: Optional[str],
                post: bool, **extra) -> Dict[str, Any]:
        now = datetime.now().isoformat(timespec='seconds')
        row = {
            'contract_id': contract['id'],
            'contract_version': contract.get('version') or 1,
            'period': period,
            'accrual_type': accrual_type,
            'amount': str(amount),
            'currency': contract.get('currency') or 'CNY',
            'status': 'posted' if post else 'pending',
            'posted_at': now if post else None,
            'fact_hash': fact_hash,
            'created_at': now,
            'updated_at': now,
            'created_by': actor,
            'updated_by': actor,
        }
        row.update(extra)
        new_id = self.ds.insert(ACCRUAL_TABLE, row)
        return self.ds.find_by_id(ACCRUAL_TABLE, new_id) or dict(row, id=new_id)

    def accrue(self, contract_id: Any, period: Optional[str] = None,
               as_of: Any = None, actor: Optional[str] = None,
               post: bool = True) -> Dict[str, Any]:
        """按期间计提；已存在时返回原记录（重跑幂等）。"""
        contract = self.get_contract(contract_id)
        if contract.get('status') not in ACCRUABLE_STATUSES:
            raise RebateAccrualError(
                'CONTRACT_NOT_ACCRUABLE',
                '仅 released/locked 合同可计提，当前 {0}'.format(
                    contract.get('status')))
        frequency = contract.get('accrual_frequency') or 'month'
        if period:
            period_from, period_to = self._period_bounds(frequency, period)
        else:
            period, period_from, period_to = self.period_of(
                frequency, as_of or date.today())

        volume = RebateVolumeService(self.ds).aggregate(
            contract_id,
            contract.get('valid_from') or period_from,
            period_to,
            use_accrual_basis=True)
        entitled = self.entitled_amount(contract, volume['total_value'])
        posted = self.accrued_total(contract_id)
        delta = self._round(contract, entitled - posted)
        fact_hash = self._fact_hash(contract, period, volume)
        version = contract.get('version') or 1

        periodic = self.ds.find(ACCRUAL_TABLE, {
            'contract_id': contract_id,
            'period': period,
            'accrual_type': 'periodic',
            'contract_version': version,
        }) or []
        if periodic:
            existing = periodic[0]
            if existing['status'] == 'pending':
                self.ds.update(ACCRUAL_TABLE, existing['id'], {
                    'amount': str(delta), 'fact_hash': fact_hash,
                    'status': 'posted' if post else 'pending',
                    'posted_at': (datetime.now().isoformat(timespec='seconds')
                                  if post else None),
                    'updated_at': datetime.now().isoformat(timespec='seconds'),
                    'updated_by': actor,
                })
                return self.ds.find_by_id(ACCRUAL_TABLE, existing['id'])
            if delta != 0:
                return self.accrue_delta(
                    contract_id, period, as_of=as_of, actor=actor, post=post)
            return existing
        if delta == 0:
            return {'created': False, 'amount': '0', 'period': period}

        return self._insert(
            contract, period, 'periodic', delta, fact_hash, actor, post,
            remark='累计应得 {0}，已计提 {1}'.format(entitled, posted))

    def accrue_delta(self, contract_id: Any, period: str,
                     as_of: Any = None, actor: Optional[str] = None,
                     post: bool = True) -> Dict[str, Any]:
        """同一期间已过账后继续补提差额（accrual_type=delta）。"""
        contract = self.get_contract(contract_id)
        frequency = contract.get('accrual_frequency') or 'month'
        period_from, period_to = self._period_bounds(frequency, period)
        volume = RebateVolumeService(self.ds).aggregate(
            contract_id, contract.get('valid_from') or period_from, period_to,
            use_accrual_basis=True)
        entitled = self.entitled_amount(contract, volume['total_value'])
        posted = self.accrued_total(contract_id)
        delta = self._round(contract, entitled - posted)
        fact_hash = self._fact_hash(contract, period, volume)
        rows = self.ds.find(ACCRUAL_TABLE, {
            'contract_id': contract_id, 'period': period,
            'accrual_type': 'delta',
            'contract_version': contract.get('version') or 1}) or []
        if rows:
            return rows[0]
        if delta == 0:
            return {'created': False, 'amount': '0', 'period': period}
        return self._insert(
            contract, period, 'delta', delta, fact_hash, actor, post,
            remark='差额补提（应得 {0}，已计提 {1}）'.format(entitled, posted))

    def manual_adjust(self, contract_id: Any, amount: Any, reason: str,
                      actor: Optional[str] = None,
                      period: Optional[str] = None,
                      post: bool = True) -> Dict[str, Any]:
        if not reason:
            raise RebateAccrualError('MANUAL_REASON_REQUIRED', '手工调整必须填写原因')
        contract = self.get_contract(contract_id)
        value = self._round(contract, _dec(amount))
        if value == 0:
            raise RebateAccrualError('MANUAL_AMOUNT_INVALID', '手工调整金额不能为 0')
        frequency = contract.get('accrual_frequency') or 'month'
        period = period or self.period_of(frequency, date.today())[0]
        version = contract.get('version') or 1
        existing = self.ds.find(ACCRUAL_TABLE, {
            'contract_id': contract_id, 'period': period,
            'accrual_type': 'manual', 'contract_version': version}) or []
        if existing:
            raise RebateAccrualError(
                'ACCRUAL_DUPLICATE', '该期间已有手工调整: {0}'.format(period))
        fact_hash = 'manual:{0}:{1}'.format(period, actor or 'system')
        return self._insert(
            contract, period, 'manual', value, fact_hash, actor, post,
            manual_reason=reason, manual_by=actor,
            remark='手工调整 {0}'.format(value))

    # ------------------------------------------------------------ 冲回
    def reverse(self, contract_id: Any, period: Optional[str] = None,
                actor: Optional[str] = None) -> List[Dict[str, Any]]:
        """冲回已过账应计；不删除原记录，仅置 reversed。"""
        ids = self.family_contract_ids(contract_id)
        rows: List[Dict[str, Any]] = []
        for cid in ids:
            filters = {'contract_id': cid, 'status': 'posted'}
            if period:
                filters['period'] = period
            rows.extend(self.ds.find(ACCRUAL_TABLE, filters) or [])
        if not rows:
            raise RebateAccrualError(
                'ACCRUAL_NOT_FOUND', '没有可冲回的已过账应计')
        now = datetime.now().isoformat(timespec='seconds')
        result = []
        for row in rows:
            self.ds.update(ACCRUAL_TABLE, row['id'], {
                'status': 'reversed', 'reversed_at': now,
                'updated_at': now, 'updated_by': actor,
            })
            result.append(self.ds.find_by_id(ACCRUAL_TABLE, row['id']))
        return result

    def cancel(self, contract_id: Any, period: Optional[str] = None,
               actor: Optional[str] = None) -> List[Dict[str, Any]]:
        """取消尚未过账的应计（pending → cancelled）；已过账只能冲回。"""
        filters = {'contract_id': contract_id, 'status': 'pending'}
        if period:
            filters['period'] = period
        rows = self.ds.find(ACCRUAL_TABLE, filters) or []
        if not rows:
            raise RebateAccrualError(
                'ACCRUAL_NOT_FOUND', '没有可取消的待过账应计')
        now = datetime.now().isoformat(timespec='seconds')
        result = []
        for row in rows:
            self.ds.update(ACCRUAL_TABLE, row['id'], {
                'status': 'cancelled', 'updated_at': now, 'updated_by': actor,
            })
            result.append(self.ds.find_by_id(ACCRUAL_TABLE, row['id']))
        return result

    def list_accruals(self, contract_id: Any) -> List[Dict[str, Any]]:
        rows: List[Dict[str, Any]] = []
        for cid in self.family_contract_ids(contract_id):
            rows.extend(self.ds.find(ACCRUAL_TABLE, {'contract_id': cid}) or [])
        return sorted(rows, key=lambda r: (r.get('period') or '', r.get('id') or 0))