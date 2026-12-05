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

from meta.core.metadata_resolver import MetadataResolver
from meta.core.datasource import get_data_source
from meta.core.rounding import round_amount
from meta.services.control_parameter_service import ControlParameterResolver
from meta.services.rebate_volume_service import (
    RebateVolumeService, _dec, _json,
)

CONTRACT_TABLE = MetadataResolver.table_name('rebate_contract', 'rebate_contract')
CONDITION_TABLE = MetadataResolver.table_name('rebate_condition', 'rebate_condition')
ACCRUAL_TABLE = MetadataResolver.table_name('rebate_accrual', 'rebate_accrual')
CALENDAR_TABLE = MetadataResolver.table_name('rebate_accrual_calendar', 'rebate_accrual_calendars')
RATE_RECORD_TABLE = MetadataResolver.table_name('rate_record', 'rate_records')
RATE_TYPE_TABLE = MetadataResolver.table_name('rate_type', 'rate_types')

# 聚合口径只允许 released（与 RebateVolumeService 一致），应计同源。
ACCRUABLE_STATUSES = ('released',)
CALENDAR_CONTRACT_STATUSES = ('released', 'locked')
ROUNDING_MODE_MAP = {'half_up': 'round', 'half_even': 'round', 'down': 'floor'}
TIER_MODE_MAP = {'whole_band': 'total', 'progressive': 'incremental'}

# 总账过账参数（control_parameter）
POSTING_ENABLED_PARAM = 'finance_rebate_posting_enabled'
EXPENSE_ACCOUNT_PARAM = 'rebate_accrual_expense_account_id'
PAYABLE_ACCOUNT_PARAM = 'rebate_accrual_payable_account_id'
POSTING_WARNING_MISSING = 'REBATE_GL_ACCOUNT_MISSING'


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

    def __init__(self, data_source: Any = None, parameter_resolver: Any = None):
        self._ds = data_source
        self._parameter_resolver = parameter_resolver

    @property
    def ds(self):
        if self._ds is None:
            self._ds = get_data_source()
        return self._ds

    @property
    def resolver(self):
        if self._parameter_resolver is None:
            self._parameter_resolver = ControlParameterResolver(self.ds)
        return self._parameter_resolver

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

    # ------------------------------------------------------------ 总账过账（F-1）
    def posting_context(self, contract: Dict[str, Any]) -> Dict[str, Any]:
        """读取总账开关与科目；默认关闭，读取失败按关闭处理。"""
        try:
            resolver = self.resolver
            dims = {'tenant_id': contract.get('tenant_id') or 1}
            if contract.get('org_id') is not None:
                dims['org_id'] = contract.get('org_id')
            enabled = resolver.resolve(POSTING_ENABLED_PARAM, dims)
            if isinstance(enabled, dict):
                enabled = enabled.get('value')
            if not enabled:
                return {'enabled': False}
            expense = resolver.resolve(EXPENSE_ACCOUNT_PARAM, dims)
            payable = resolver.resolve(PAYABLE_ACCOUNT_PARAM, dims)
        except Exception:
            return {'enabled': False}
        missing = [
            code for code, value in (
                (EXPENSE_ACCOUNT_PARAM, expense),
                (PAYABLE_ACCOUNT_PARAM, payable),
            ) if value in (None, '')
        ]
        return {
            'enabled': True,
            'expense_account_id': expense,
            'payable_account_id': payable,
            'missing': missing,
        }

    def gl_entries(self, contract: Dict[str, Any], row: Dict[str, Any],
                   context: Dict[str, Any]) -> List[Dict[str, Any]]:
        """借贷平衡的分录原语（沿用 GR/IR 模式：不落凭证表）。"""
        amount = _dec(row.get('amount'))
        if amount == 0:
            return []
        expense = int(context['expense_account_id'])
        payable = int(context['payable_account_id'])
        debit_account = expense if amount > 0 else payable
        credit_account = payable if amount > 0 else expense
        base = {
            'transaction_type': 'REBATE_ACCRUAL',
            'amount': str(abs(amount)),
            'currency': row.get('currency') or contract.get('currency') or 'CNY',
            'bo': 'rebate_accrual',
            'bo_id': row.get('id'),
            'period': row.get('period'),
        }
        return [
            dict(base, direction='debit', account_id=debit_account),
            dict(base, direction='credit', account_id=credit_account),
        ]

    def _apply_posting(self, contract: Dict[str, Any], row: Dict[str, Any],
                       actor: Optional[str] = None) -> Dict[str, Any]:
        context = self.posting_context(contract)
        if not context.get('enabled') or row.get('gl_batch_id'):
            return row
        if context.get('missing'):
            result = dict(row)
            result['gl_warning'] = POSTING_WARNING_MISSING
            result['gl_missing'] = context['missing']
            return result
        batch_id = 'REB-ACC-{0}'.format(row.get('id'))
        now = datetime.now().isoformat(timespec='seconds')
        self.ds.update(ACCRUAL_TABLE, row['id'], {
            'gl_batch_id': batch_id, 'updated_at': now, 'updated_by': actor,
        })
        result = self.ds.find_by_id(ACCRUAL_TABLE, row['id']) or dict(
            row, gl_batch_id=batch_id)
        result['gl_entries'] = self.gl_entries(contract, result, context)
        return result

    def post(self, accrual_id: Any, actor: Optional[str] = None) -> Dict[str, Any]:
        """过账待提应计：落台账并（可选）生成总账批次；重复调用复用批次。"""
        row = self.ds.find_by_id(ACCRUAL_TABLE, accrual_id)
        if not row:
            raise RebateAccrualError(
                'ACCRUAL_NOT_FOUND', '应计记录不存在: {0}'.format(accrual_id))
        contract = self.get_contract(row['contract_id'])
        if row.get('status') == 'posted':
            return self._apply_posting(contract, row, actor)
        if row.get('status') != 'pending':
            raise RebateAccrualError(
                'ACCRUAL_NOT_POSTABLE',
                '仅 pending 可过账，当前 {0}'.format(row.get('status')))
        now = datetime.now().isoformat(timespec='seconds')
        self.ds.update(ACCRUAL_TABLE, row['id'], {
            'status': 'posted', 'posted_at': now,
            'updated_at': now, 'updated_by': actor,
        })
        row = self.ds.find_by_id(ACCRUAL_TABLE, row['id']) or row
        return self._apply_posting(contract, row, actor)

    def _reverse_prior(self, contract: Dict[str, Any], period: str,
                       actor: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """次期首个应计批次自动生成负数冲回（仅开关开启时）。"""
        if not self.posting_context(contract).get('enabled'):
            return None
        existing = self.ds.find(ACCRUAL_TABLE, {
            'contract_id': contract['id'], 'period': period,
            'accrual_type': 'reversal'}) or []
        if existing:
            return existing[0]
        candidates: List[Dict[str, Any]] = []
        for cid in self.family_contract_ids(contract['id']):
            for row in self.ds.find(
                    ACCRUAL_TABLE, {'contract_id': cid, 'status': 'posted'}) or []:
                if (row.get('accrual_type') or '') not in ('periodic', 'delta'):
                    continue
                if str(row.get('period') or '') >= str(period):
                    continue
                reversed_rows = self.ds.find(
                    ACCRUAL_TABLE, {'reversal_of_accrual_id': row['id']}) or []
                if reversed_rows:
                    continue
                candidates.append(row)
        if not candidates:
            return None
        amount = -sum((_dec(r.get('amount')) for r in candidates), Decimal('0'))
        if amount == 0:
            return None
        ordered = sorted(candidates, key=lambda r: r.get('id') or 0)
        anchor = ordered[-1]
        return self._insert(
            contract, period, 'reversal', self._round(contract, amount),
            'reversal:{0}'.format(
                ','.join(str(r['id']) for r in ordered)),
            actor, True, reversal_of_accrual_id=anchor['id'],
            remark='次期冲回 {0} 条（原批次 {1}）'.format(
                len(ordered), anchor['id']))

    # ------------------------------------------------------------ 应计日历（F-6）
    @staticmethod
    def calendar_period_code(frequency: str, period_start: Any) -> str:
        """日历期间编码：YYYY-MM-DD / YYYY-Www / YYYY-Mmm / YYYY-Qn / YYYY。"""
        start = _parse_date(period_start)
        frequency = frequency or 'month'
        if frequency == 'day':
            return start.isoformat()
        if frequency == 'week':
            iso = start.isocalendar()
            return '{0}-W{1:02d}'.format(iso[0], iso[1])
        if frequency == 'month':
            return start.strftime('%Y-M%m')
        if frequency == 'quarter':
            return '{0}-Q{1}'.format(start.year, (start.month - 1) // 3 + 1)
        if frequency == 'year':
            return str(start.year)
        raise RebateAccrualError(
            'FREQUENCY_UNSUPPORTED', '不支持的应计频率: {0}'.format(frequency))

    def list_calendar(self, contract_id: Any) -> List[Dict[str, Any]]:
        rows = self.ds.find(
            CALENDAR_TABLE, {'contract_id': contract_id}) or []
        return sorted(rows, key=lambda r: (r.get('period_code') or '',
                                           r.get('id') or 0))

    def _calendar_exists(self, contract_id: Any, period_code: str) -> bool:
        return bool(self.ds.find(CALENDAR_TABLE, {
            'contract_id': contract_id, 'period_code': period_code}))

    def ensure_calendar(self, contract_id: Any, through: Any = None,
                        actor: Optional[str] = None) -> List[str]:
        """按合同频率补齐日历行（幂等）；仅 released/locked 合同。"""
        contract = self.get_contract(contract_id)
        if contract.get('status') not in CALENDAR_CONTRACT_STATUSES:
            return []
        raw_from = contract.get('valid_from')
        if not raw_from:
            return []
        frequency = contract.get('accrual_frequency') or 'month'
        valid_from = _parse_date(raw_from)
        limit = _parse_date(through) if through else date.today()
        raw_to = contract.get('valid_to')
        valid_to = _parse_date(raw_to) if raw_to else limit
        end = min(valid_to, limit)
        if end < valid_from:
            return []
        version = contract.get('version') or 1
        created: List[str] = []
        cursor = valid_from
        guard = 0
        while cursor <= end and guard < 20000:
            guard += 1
            _, period_start, period_end = self.period_of(frequency, cursor)
            code = self.calendar_period_code(frequency, period_start)
            if not self._calendar_exists(contract_id, code):
                now = datetime.now().isoformat(timespec='seconds')
                self.ds.insert(CALENDAR_TABLE, {
                    'contract_id': contract['id'],
                    'contract_version': version,
                    'period_code': code,
                    'period_start': period_start,
                    'period_end': period_end,
                    'execution_date': period_end,
                    'status': 'open',
                    'created_at': now,
                    'updated_at': now,
                    'created_by': actor,
                    'updated_by': actor,
                })
                created.append(code)
            cursor = _parse_date(period_end) + timedelta(days=1)
        return created

    def regenerate(self, contract_id: Any = None, through: Any = None,
                   actor: Optional[str] = None) -> Dict[str, Any]:
        """手工补行：指定合同或全部 released/locked 合同。"""
        if contract_id not in (None, ''):
            ids = [contract_id]
        else:
            ids = [
                c['id'] for c in (self.ds.find(CONTRACT_TABLE, {}) or [])
                if c.get('status') in CALENDAR_CONTRACT_STATUSES
            ]
        created = 0
        for cid in ids:
            created += len(self.ensure_calendar(cid, through=through, actor=actor))
        return {'contracts': len(ids), 'created': created}

    def reopen_for_backdate(self, contract_id: Any, from_date: Any,
                            to_date: Any, actor: Optional[str] = None) -> int:
        """backdate 仅重算未结期间：区间内 accrued 行回到 open，skipped 不动。"""
        start = _parse_date(from_date)
        end = _parse_date(to_date)
        now = datetime.now().isoformat(timespec='seconds')
        reopened = 0
        for row in self.ds.find(CALENDAR_TABLE, {'contract_id': contract_id}) or []:
            if row.get('status') != 'accrued':
                continue
            period_start = _parse_date(row.get('period_start'))
            period_end = _parse_date(row.get('period_end'))
            if period_start >= start and period_end <= end:
                self.ds.update(CALENDAR_TABLE, row['id'], {
                    'status': 'open',
                    'remark': 'backdate 重算',
                    'updated_at': now,
                    'updated_by': actor,
                })
                reopened += 1
        return reopened

    def due_calendar(self, as_of: Any = None) -> List[Dict[str, Any]]:
        """补齐日历后，返回 execution_date ≤ as_of 的 open 行。"""
        target = _parse_date(as_of) if as_of else date.today()
        for contract in self.ds.find(CONTRACT_TABLE, {}) or []:
            if contract.get('status') in CALENDAR_CONTRACT_STATUSES:
                self.ensure_calendar(contract['id'], through=target)
        rows = self.ds.find(CALENDAR_TABLE, {'status': 'open'}) or []
        due = [r for r in rows if _parse_date(r.get('execution_date')) <= target]
        return sorted(due, key=lambda r: (
            str(r.get('execution_date')), str(r.get('contract_id')),
            str(r.get('period_code'))))

    def _mark_calendar(self, row: Dict[str, Any], status: str,
                       accrual_id: Any = None, remark: Optional[str] = None,
                       actor: Optional[str] = None) -> None:
        now = datetime.now().isoformat(timespec='seconds')
        self.ds.update(CALENDAR_TABLE, row['id'], {
            'status': status,
            'accrual_id': accrual_id,
            'remark': remark,
            'updated_at': now,
            'updated_by': actor,
        })

    def accrue_calendar_row(self, row: Dict[str, Any],
                            actor: Optional[str] = None) -> Dict[str, Any]:
        """按日历行计提：期间取行 period_start/end，结果回写行状态。"""
        contract = self.get_contract(row['contract_id'])
        if contract.get('status') not in ACCRUABLE_STATUSES:
            reason = '合同状态 {0} 不可计提'.format(contract.get('status'))
            self._mark_calendar(row, 'skipped', None, reason, actor)
            return {'created': False, 'calendar_status': 'skipped',
                    'reason': reason, 'period_code': row.get('period_code')}
        frequency = contract.get('accrual_frequency') or 'month'
        period = self.period_of(frequency, row.get('period_start'))[0]
        try:
            result = self.accrue(
                contract['id'], period=period, as_of=row.get('period_end'),
                actor=actor, post=True)
        except RebateAccrualError as error:
            self._mark_calendar(row, 'error', None, str(error), actor)
            raise
        if not result.get('id'):
            self._mark_calendar(row, 'skipped', None, '期间无业务量', actor)
            return dict(result, calendar_status='skipped',
                        period_code=row.get('period_code'))
        self._mark_calendar(row, 'accrued', result.get('id'), None, actor)
        return dict(result, calendar_status='accrued')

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
        result = self.ds.find_by_id(ACCRUAL_TABLE, new_id) or dict(row, id=new_id)
        if post:
            result = self._apply_posting(contract, result, actor)
        return result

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
        reversal = self._reverse_prior(contract, period, actor) if post else None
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
                row = self.ds.find_by_id(ACCRUAL_TABLE, existing['id'])
                if post:
                    return self._apply_posting(contract, row, actor)
                return row
            if delta != 0:
                return self.accrue_delta(
                    contract_id, period, as_of=as_of, actor=actor, post=post)
            return existing
        if delta == 0:
            if reversal:
                return reversal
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