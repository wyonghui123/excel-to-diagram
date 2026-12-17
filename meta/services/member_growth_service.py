# -*- coding: utf-8 -*-
"""全渠道 O4 会员积分 / 成长账本服务。

依据: docs/specs/spec-omnichannel-module-scope-2026-12-15.md §2.5.4 / §2.5.5 / §4.7 / §7.5

口径:
  · member_growth_ledgers 为 append-only 事实表（DB 触发器拦截 UPDATE/DELETE）；
    冲正/过期一律追加反向/过期流水，绝不改写原流水；
  · 幂等：唯一索引 uidx_mgl_biz(tenant_id, biz_key)，重复提交返回已有流水
    （idempotent=True），不重复计分；
  · 余额口径：points_balance = max(0, Σ points_delta WHERE status='posted')，
    growth_total = max(0, Σ growth_delta WHERE status='posted')；
    member_accounts 上的两个字段只是缓存，recompute_member 可对账修复；
  · 扣减不得使余额为负：不足抛 MEMBER_POINTS_INSUFFICIENT（写任务留痕）；
    退货冲正不足则扣至 0 并在 calc_basis 记 adjusted=True + 写任务；
  · 等级只升不降（downgrade_enabled=0 默认）；min_growth 命中且 rank 更高则升级；
  · 计分规则走 order_processing_rules(rule_type='member_earn')，由 OmniRuleEngine
    命中后按 earn_points / earn_growth / tier_upgrade 动作汇总。
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from meta.services.omni_common import (
    OmniError, as_float, as_int, dumps_json, loads_json, now, rows,
    table_has_column, tenant_id, transaction_scope,
)
from meta.services.omni_rule_engine import OmniRuleEngine

__all__ = ('MemberGrowthService',)

EPS = 1e-9
CHANGE_TYPES = ('earn', 'redeem', 'expire', 'adjust', 'reverse')
SOURCE_DOC_TYPES = (
    'sales_order', 'retail_transaction', 'sales_return', 'retail_return',
    'manual', 'expire_job',
)


def _add_months(moment: str, months: int) -> str:
    try:
        stamp = datetime.strptime(str(moment)[:19], '%Y-%m-%d %H:%M:%S')
    except ValueError:
        stamp = datetime.now()
    total = stamp.month - 1 + int(months)
    year = stamp.year + total // 12
    month = total % 12 + 1
    day = stamp.day
    while day > 28:
        try:
            candidate = stamp.replace(year=year, month=month, day=day)
            break
        except ValueError:
            day -= 1
    else:
        candidate = stamp.replace(year=year, month=month, day=day)
    return candidate.strftime('%Y-%m-%d %H:%M:%S')


def _add_days(moment: str, days: int) -> str:
    try:
        stamp = datetime.strptime(str(moment)[:19], '%Y-%m-%d %H:%M:%S')
    except ValueError:
        stamp = datetime.now().replace(microsecond=0)
    return (stamp + timedelta(days=int(days))).strftime('%Y-%m-%d %H:%M:%S')


class MemberGrowthService:
    def __init__(self, data_source):
        self.ds = data_source
        self.rules = OmniRuleEngine(data_source)
        self._col_cache: Dict[str, set] = {}
        self.emitted_events: List[Dict[str, Any]] = []

    # ------------------------------------------------------------------ SQL 基础
    def _cols(self, table: str) -> set:
        if table not in self._col_cache:
            cols = set()
            try:
                for row in rows(self.ds, 'PRAGMA table_info("%s")' % table, []):
                    name = row.get('name')
                    if name:
                        cols.add(name)
            except Exception:  # noqa: BLE001
                pass
            self._col_cache[table] = cols
        return self._col_cache[table]

    def _has_table(self, table: str) -> bool:
        try:
            return bool(rows(
                self.ds,
                "SELECT 1 AS ok FROM sqlite_master WHERE type='table' AND name=?",
                [table]))
        except Exception:  # noqa: BLE001
            return bool(self._cols(table))

    def _insert(self, table: str, row: Dict[str, Any]) -> int:
        cols = self._cols(table)
        keys = [key for key in row if key in cols]
        if not keys:
            return 0
        cursor = self.ds.execute(
            'INSERT INTO %s (%s) VALUES (%s)'
            % (table, ', '.join(keys), ', '.join('?' for _ in keys)),
            [row[key] for key in keys])
        return as_int(getattr(cursor, 'lastrowid', 0))

    def _update(self, table: str, row_id: Any, values: Dict[str, Any]) -> None:
        cols = self._cols(table)
        updates = {key: value for key, value in (values or {}).items()
                   if key in cols}
        if not updates:
            return
        self.ds.execute(
            'UPDATE %s SET %s WHERE id = ?'
            % (table, ', '.join('%s = ?' % key for key in updates)),
            list(updates.values()) + [row_id])

    def _first(self, sql: str, params: Optional[List[Any]] = None):
        found = rows(self.ds, sql, params or [])
        return found[0] if found else None

    # ------------------------------------------------------------------ 审计/事件/任务
    def _audit(self, object_id: Any, action: str, extra: Any = None,
               actor: Any = None, old: Any = None, new: Any = None,
               object_type: str = 'member_growth_ledger') -> None:
        if not self._has_table('audit_logs'):
            return
        try:
            self._insert('audit_logs', {
                'created_by': str(actor or 'system'),
                'updated_by': str(actor or 'system'),
                'log_category': 'business', 'log_level': 'INFO',
                'object_type': object_type,
                'object_id': as_int(object_id),
                'action': action, 'field_name': '*',
                'old_value': dumps_json(old) if old is not None else None,
                'new_value': dumps_json(new) if new is not None else None,
                'extra_data': dumps_json(extra or {}),
                'created_at': now(),
            })
        except Exception:  # noqa: BLE001 - 审计失败不阻断业务
            pass

    def _emit(self, object_id: Any, name: str, payload: Dict[str, Any],
              actor: Any = None) -> None:
        self.emitted_events.append({'event': name, 'payload': payload})
        self._audit(object_id, name, payload, actor=actor)

    def _task(self, kind: str, code: str, title: str, inputs: Dict[str, Any],
              priority: str = 'P1') -> Optional[str]:
        if not table_has_column(self.ds, 'tasks', 'id'):
            return None
        if table_has_column(self.ds, 'tasks', 'code'):
            existing = rows(self.ds, 'SELECT id FROM tasks WHERE code = ?',
                            [code])
            if existing:
                return str(existing[0].get('id'))
        row = {
            'id': code, 'code': code, 'title': title[:200],
            'description': inputs.get('reason') or title,
            'type': 'exception', 'status': 'pending', 'priority': priority,
            'executor_type': 'human', 'task_kind': kind,
            'inputs': dumps_json(inputs or {}), 'created_at': now(),
        }
        cols = [key for key in row if table_has_column(self.ds, 'tasks', key)]
        self.ds.execute(
            'INSERT INTO tasks (%s) VALUES (%s)'
            % (', '.join(cols), ', '.join('?' for _ in cols)),
            [row[key] for key in cols])
        return code

    # ------------------------------------------------------------------ 查询
    def _member(self, member_id: int) -> Dict[str, Any]:
        row = self._first(
            'SELECT * FROM member_accounts WHERE id = ? AND tenant_id = ?',
            [as_int(member_id), tenant_id()])
        if not row:
            raise OmniError('MEMBER_ACCOUNT_NOT_FOUND', '会员账户不存在',
                            details={'member_id': as_int(member_id)},
                            http_status=404)
        return row

    def _ensure_active(self, member: Dict[str, Any]) -> None:
        status = str(member.get('status') or '')
        if status != 'active':
            raise OmniError(
                'MEMBER_ACCOUNT_NOT_ACTIVE', '会员账户状态为 %s，禁止变更账本' % status,
                details={'member_id': as_int(member.get('id')),
                         'status': status}, http_status=409)

    def _entry_by_biz(self, biz_key: str) -> Optional[Dict[str, Any]]:
        return self._first(
            'SELECT * FROM member_growth_ledgers WHERE tenant_id = ? '
            'AND biz_key = ?', [tenant_id(), biz_key])

    def _compute_balances(self, member_id: int) -> Dict[str, float]:
        found = self._first(
            "SELECT COALESCE(SUM(points_delta), 0) AS points_sum, "
            "COALESCE(SUM(growth_delta), 0) AS growth_sum "
            "FROM member_growth_ledgers WHERE tenant_id = ? AND member_id = ? "
            "AND status = 'posted'",
            [tenant_id(), as_int(member_id)]) or {}
        return {
            'points_balance': max(0.0, as_float(found.get('points_sum'))),
            'growth_total': max(0.0, as_float(found.get('growth_sum'))),
        }

    def serialize_entry(self, row: Dict[str, Any]) -> Dict[str, Any]:
        return {
            'id': as_int(row.get('id')),
            'member_id': as_int(row.get('member_id')),
            'change_type': row.get('change_type'),
            'points_delta': as_float(row.get('points_delta')),
            'growth_delta': as_float(row.get('growth_delta')),
            'biz_key': row.get('biz_key'),
            'source_doc_type': row.get('source_doc_type'),
            'source_doc_id': (as_int(row.get('source_doc_id'))
                              if row.get('source_doc_id') is not None else None),
            'calc_basis': loads_json(row.get('calc_basis'), {}),
            'occurred_at': row.get('occurred_at'),
            'expires_at': row.get('expires_at'),
            'status': row.get('status'),
            'remark': row.get('remark'),
            'created_at': row.get('created_at'),
        }

    def _tier_snapshot(self, member: Dict[str, Any]) -> Dict[str, Any]:
        tier = None
        if member.get('tier_id'):
            tier = self._first(
                'SELECT * FROM member_tiers WHERE id = ? AND tenant_id = ?',
                [as_int(member.get('tier_id')), tenant_id()])
        return {
            'tier_id': as_int(member.get('tier_id')) or None,
            'tier_code': (tier or {}).get('tier_code'),
            'tier_name': (tier or {}).get('name'),
            'tier_rank': as_int((tier or {}).get('rank')) or None,
            'tier_valid_until': member.get('tier_valid_until'),
        }

    def _evaluate_tier(self, growth_total: float, current_tier_id: Any,
                       downgrade_allowed: bool = False
                       ) -> Optional[Dict[str, Any]]:
        tiers = rows(
            self.ds,
            'SELECT * FROM member_tiers WHERE tenant_id = ? AND is_enabled = 1 '
            'ORDER BY rank ASC, id ASC', [tenant_id()])
        if not tiers:
            return None
        current = None
        if current_tier_id:
            for tier in tiers:
                if as_int(tier.get('id')) == as_int(current_tier_id):
                    current = tier
                    break
        eligible = tiers[0]
        for tier in tiers:
            if as_float(tier.get('min_growth')) <= growth_total + EPS:
                eligible = tier
        if current is None:
            return eligible
        cur_rank = as_int(current.get('rank'))
        new_rank = as_int(eligible.get('rank'))
        if new_rank > cur_rank:
            return eligible
        if new_rank < cur_rank and downgrade_allowed \
                and as_int(current.get('downgrade_enabled'), 0) == 1:
            return eligible
        return current

    def _refresh_member(self, member: Dict[str, Any], actor: Any = None,
                        downgrade_allowed: bool = False
                        ) -> Dict[str, Any]:
        member_id = as_int(member.get('id'))
        balances = self._compute_balances(member_id)
        growth_total = balances['growth_total']
        current_tier_id = member.get('tier_id')
        target_tier = self._evaluate_tier(
            growth_total, current_tier_id, downgrade_allowed)
        target_tier_id = as_int((target_tier or {}).get('id')) or None
        tier_changed = target_tier_id != (as_int(current_tier_id) or None)
        updates: Dict[str, Any] = {
            'points_balance': balances['points_balance'],
            'growth_total': growth_total,
            'updated_at': now(),
            'updated_by': str(actor or ''),
        }
        if target_tier_id:
            updates['tier_id'] = target_tier_id
            if tier_changed:
                months = as_int((target_tier or {}).get('validity_months'))
                current_valid = member.get('tier_valid_until')
                if months > 0:
                    # 保底取「当前时间 / 原有效期」较晚者，避免升级缩短有效期
                    base = max(str(current_valid or ''), now())
                    updates['tier_valid_until'] = _add_months(base, months)
        self._update('member_accounts', member_id, updates)
        refreshed = dict(member)
        refreshed.update(updates)
        if tier_changed:
            payload = {
                'member_id': member_id,
                'tier_id': target_tier_id,
                'tier_code': (target_tier or {}).get('tier_code'),
                'tier_rank': as_int((target_tier or {}).get('rank')),
                'from_tier_id': as_int(current_tier_id) or None,
                'growth_total': growth_total,
            }
            self.emitted_events.append(
                {'event': 'omni.member.tier_changed', 'payload': payload})
            self._audit(member_id, 'omni.member.tier_changed', payload,
                        actor=actor, old={'tier_id': current_tier_id},
                        new={'tier_id': target_tier_id},
                        object_type='member_account')
        result = {
            'points_balance': balances['points_balance'],
            'growth_total': growth_total,
            'tier_id': target_tier_id,
            'tier_code': (target_tier or {}).get('tier_code'),
            'tier_rank': as_int((target_tier or {}).get('rank')) or None,
            'tier_valid_until': refreshed.get('tier_valid_until'),
            'tier_changed': tier_changed,
        }
        return result

    # ------------------------------------------------------------------ 流水写入
    def post_entry(self, payload: Dict[str, Any], actor: Any = None
                   ) -> Dict[str, Any]:
        payload = payload or {}
        member_id = as_int(payload.get('member_id'))
        if not member_id:
            raise OmniError('MEMBER_ACCOUNT_REQUIRED', 'member_id 必填')
        change_type = str(payload.get('change_type') or 'earn').strip()
        if change_type not in CHANGE_TYPES:
            raise OmniError('MEMBER_LEDGER_CHANGE_TYPE_INVALID',
                            'change_type 非法: %s' % change_type,
                            details={'change_type': change_type})
        biz_key = str(payload.get('biz_key') or '').strip()
        if not biz_key:
            raise OmniError('MEMBER_LEDGER_BIZ_KEY_REQUIRED', 'biz_key 必填')
        source_doc_type = str(payload.get('source_doc_type') or 'manual')
        if source_doc_type not in SOURCE_DOC_TYPES:
            raise OmniError('MEMBER_LEDGER_SOURCE_TYPE_INVALID',
                            'source_doc_type 非法: %s' % source_doc_type,
                            details={'source_doc_type': source_doc_type})
        points_delta = as_float(payload.get('points_delta'))
        growth_delta = as_float(payload.get('growth_delta'))
        source_doc_id = payload.get('source_doc_id')
        occurred_at = str(payload.get('occurred_at') or now())
        expires_at = payload.get('expires_at')
        remark = payload.get('remark')
        calc_basis = payload.get('calc_basis')
        shortfall: Optional[Dict[str, Any]] = None
        with transaction_scope(self.ds):
            existing = self._entry_by_biz(biz_key)
            if existing:
                return {
                    'success': True, 'posted': False, 'idempotent': True,
                    'entry': self.serialize_entry(existing),
                    'balance': self._compute_balances(
                        as_int(existing.get('member_id'))),
                    'tier': self._tier_snapshot(
                        self._member(as_int(existing.get('member_id')))),
                }
            member = self._member(member_id)
            self._ensure_active(member)
            balances = self._compute_balances(member_id)
            if points_delta < 0 and \
                    balances['points_balance'] + points_delta < -EPS:
                shortfall = {
                    'member_id': member_id, 'biz_key': biz_key,
                    'change_type': change_type,
                    'points_balance': balances['points_balance'],
                    'points_delta': points_delta,
                    'required': -points_delta,
                }
            else:
                entry_id = self._insert('member_growth_ledgers', {
                    'member_id': member_id,
                    'change_type': change_type,
                    'points_delta': points_delta,
                    'growth_delta': growth_delta,
                    'biz_key': biz_key,
                    'source_doc_type': source_doc_type,
                    'source_doc_id': (as_int(source_doc_id)
                                      if source_doc_id is not None else None),
                    'calc_basis': dumps_json(calc_basis or {}),
                    'occurred_at': occurred_at,
                    'expires_at': expires_at,
                    'status': 'posted',
                    'remark': remark,
                    'created_at': now(),
                    'tenant_id': tenant_id(),
                    'created_by': str(actor or ''),
                    'updated_by': str(actor or ''),
                })
                refreshed = self._refresh_member(
                    member, actor=actor,
                    downgrade_allowed=bool(payload.get('downgrade_allowed')))
                entry = self._first(
                    'SELECT * FROM member_growth_ledgers WHERE id = ?',
                    [entry_id]) or {}
                event_payload = {
                    'member_id': member_id, 'entry_id': entry_id,
                    'biz_key': biz_key, 'change_type': change_type,
                    'points_delta': points_delta,
                    'growth_delta': growth_delta,
                    'points_balance': refreshed['points_balance'],
                    'growth_total': refreshed['growth_total'],
                }
                self._emit(entry_id, 'omni.member.points_posted',
                           event_payload, actor=actor)
                return {
                    'success': True, 'posted': True, 'idempotent': False,
                    'entry': self.serialize_entry(entry),
                    'balance': {
                        'points_balance': refreshed['points_balance'],
                        'growth_total': refreshed['growth_total'],
                    },
                    'tier': {
                        'tier_id': refreshed['tier_id'],
                        'tier_code': refreshed['tier_code'],
                        'tier_rank': refreshed['tier_rank'],
                        'tier_valid_until': refreshed['tier_valid_until'],
                        'tier_changed': refreshed['tier_changed'],
                    },
                }
        if shortfall is not None:
            self._task(
                'member_points_insufficient',
                'member_points_insufficient:%s:%s' % (member_id, biz_key),
                '会员积分不足：%s' % biz_key,
                dict(shortfall, reason='积分不足，扣减被拒绝'))
            self._emit(member_id, 'omni.member.points_insufficient',
                       shortfall, actor=actor)
            raise OmniError(
                'MEMBER_POINTS_INSUFFICIENT', '会员积分余额不足',
                details=shortfall, http_status=409)
        raise OmniError('MEMBER_LEDGER_POST_FAILED', '积分流水写入失败')

    def redeem(self, member_id: int, points: float, biz_key: str,
               remark: Optional[str] = None, actor: Any = None
               ) -> Dict[str, Any]:
        amount = abs(as_float(points))
        return self.post_entry({
            'member_id': member_id, 'change_type': 'redeem',
            'points_delta': -amount, 'growth_delta': 0,
            'biz_key': biz_key, 'source_doc_type': 'manual',
            'remark': remark,
        }, actor=actor)

    def adjust(self, member_id: int, points_delta: float, growth_delta: float,
               biz_key: str, remark: Optional[str] = None,
               actor: Any = None) -> Dict[str, Any]:
        return self.post_entry({
            'member_id': member_id, 'change_type': 'adjust',
            'points_delta': points_delta, 'growth_delta': growth_delta,
            'biz_key': biz_key, 'source_doc_type': 'manual',
            'remark': remark,
        }, actor=actor)

    def _points_valid_days(self) -> int:
        """默认积分有效期（天）；经控制参数 SSOT 读取，0 = 不过期。"""
        try:
            from meta.core.parameter_reader import read_parameter
            return as_int(read_parameter(
                self.ds, 'member.points_valid_days', 0), 0)
        except Exception:  # noqa: BLE001 - 参数不可用按不过期处理
            return 0

    # ------------------------------------------------------------------ 计分规则
    def earn_for_order(self, payload: Dict[str, Any], actor: Any = None
                       ) -> Dict[str, Any]:
        payload = payload or {}
        event = str(payload.get('event') or 'order_completed')
        source_doc_type = str(payload.get('source_doc_type') or 'sales_order')
        if source_doc_type not in ('sales_order', 'retail_transaction'):
            raise OmniError('MEMBER_LEDGER_SOURCE_TYPE_INVALID',
                            'source_doc_type 非法: %s' % source_doc_type)
        source_doc_id = as_int(payload.get('source_doc_id'))
        if not source_doc_id:
            raise OmniError('MEMBER_EARN_SOURCE_REQUIRED',
                            'source_doc_id 必填')
        member_id = as_int(payload.get('member_id'))
        if not member_id:
            raise OmniError('MEMBER_ACCOUNT_REQUIRED', 'member_id 必填')
        biz_key = str(payload.get('biz_key')
                      or '%s:%s:earn' % (source_doc_type, source_doc_id))
        existing = self._entry_by_biz(biz_key)
        if existing:
            member = self._member(as_int(existing.get('member_id')))
            return {
                'success': True, 'posted': False, 'idempotent': True,
                'entry': self.serialize_entry(existing),
                'balance': self._compute_balances(
                    as_int(existing.get('member_id'))),
                'tier': self._tier_snapshot(member),
                'hits': [],
            }
        # 平台渠道积分同步需 points_sync 能力（fail-closed；limited 降级标记）
        capability = None
        member_channel = payload.get('member_channel')
        if member_channel:
            from meta.services.member_identity_service import (
                CHANNELS, SELF_CHANNELS, MemberIdentityService,
            )
            if member_channel not in CHANNELS:
                raise OmniError('MEMBER_CHANNEL_INVALID',
                                '渠道非法: %s' % member_channel,
                                details={'channel': member_channel})
            if member_channel not in SELF_CHANNELS:
                capability = MemberIdentityService(self.ds).ensure_capability(
                    member_channel, 'points_sync')

        paid_amount = max(0.0, as_float(payload.get('paid_amount')))
        shipping_amount = max(0.0, as_float(payload.get('shipping_amount')))
        rule_channel = str(payload.get('channel') or 'all')
        tier = None
        if payload.get('member_tier_rank') in (None, ''):
            member = self._member(member_id)
            if member.get('tier_id'):
                tier = self._first(
                    'SELECT rank FROM member_tiers WHERE id = ?',
                    [as_int(member.get('tier_id'))])
        tier_rank = (as_int(payload.get('member_tier_rank'))
                     if payload.get('member_tier_rank') not in (None, '')
                     else as_int((tier or {}).get('rank')))
        context = {
            'channel': rule_channel,
            'shop_id': as_int(payload.get('shop_id')) or None,
            'order_source': payload.get('order_source') or source_doc_type,
            'member_tier_rank': tier_rank,
            'category_id': as_int(payload.get('category_id')) or None,
            'item_tag': payload.get('item_tag'),
            'paid_amount': paid_amount,
            'shipping_amount': shipping_amount,
            'is_offline': bool(payload.get('is_offline',
                                           source_doc_type == 'retail_transaction')),
        }
        decision = self.rules.evaluate(
            rule_type='member_earn', context=context, channel=rule_channel,
            shop_id=as_int(payload.get('shop_id')) or None,
            biz_object_type=source_doc_type, biz_object_id=source_doc_id,
            trace_key=str(payload.get('trace_key') or ('earn:%s' % biz_key)),
            persist=True)
        hits = decision.get('hits') or []
        points = 0.0
        growth = 0.0
        tier_upgrade = False
        hit_summaries: List[Dict[str, Any]] = []
        for hit in hits:
            action = hit.get('action') or {}
            action_type = str(action.get('type') or '')
            params = action.get('params') or {}
            hit_summaries.append({
                'rule_id': hit.get('rule_id'),
                'rule_key': hit.get('rule_key'),
                'rule_version': hit.get('rule_version'),
                'action_type': action_type,
                'params': params,
            })
            if params.get('event') and params.get('event') != event:
                continue
            basis = str(params.get('basis') or 'paid_amount')
            exclude_shipping = bool(params.get('exclude_shipping', True))
            base = paid_amount - (shipping_amount if exclude_shipping else 0.0)
            base = max(0.0, base) if basis == 'net_amount' else max(0.0, base)
            if action_type == 'earn_points':
                rate = as_float(params.get('rate'))
                points += float(int(base * rate + EPS))
                growth_rate = as_float(params.get('growth_rate'))
                if growth_rate > 0:
                    growth += float(int(base * growth_rate + EPS))
            elif action_type == 'earn_growth':
                growth_rate = as_float(params.get('growth_rate'))
                growth += float(int(base * growth_rate + EPS))
            elif action_type == 'tier_upgrade':
                tier_upgrade = True
        if points <= 0 and growth <= 0:
            return {
                'success': True, 'posted': False, 'idempotent': False,
                'points': 0.0, 'growth': 0.0,
                'balance': self._compute_balances(member_id),
                'tier': self._tier_snapshot(self._member(member_id)),
                'hits': hit_summaries, 'capability': capability,
            }
        occurred_at = str(payload.get('occurred_at') or now())
        expires_at = payload.get('expires_at')
        if not expires_at:
            valid_days = self._points_valid_days()
            if valid_days > 0:
                expires_at = _add_days(occurred_at, valid_days)
        result = self.post_entry({
            'member_id': member_id, 'change_type': 'earn',
            'points_delta': points, 'growth_delta': growth,
            'biz_key': biz_key, 'source_doc_type': source_doc_type,
            'source_doc_id': source_doc_id,
            'occurred_at': occurred_at,
            'expires_at': expires_at,
            'remark': payload.get('remark'),
            'calc_basis': {
                'event': event, 'hits': hit_summaries,
                'paid_amount': paid_amount,
                'shipping_amount': shipping_amount,
                'tier_upgrade_requested': tier_upgrade,
            },
        }, actor=actor)
        result['points'] = points
        result['growth'] = growth
        result['hits'] = hit_summaries
        result['capability'] = capability
        return result

    # ------------------------------------------------------------------ 退货冲正
    def reverse_for_return(self, payload: Dict[str, Any], actor: Any = None
                           ) -> Dict[str, Any]:
        payload = payload or {}
        original_type = str(payload.get('original_source_doc_type')
                            or 'sales_order')
        original_id = as_int(payload.get('original_source_doc_id'))
        return_type = str(payload.get('return_type') or 'sales_return')
        return_id = as_int(payload.get('return_id') or payload.get('source_doc_id'))
        if return_type not in ('sales_return', 'retail_return'):
            raise OmniError('MEMBER_LEDGER_SOURCE_TYPE_INVALID',
                            'return_type 非法: %s' % return_type)
        if not return_id:
            raise OmniError('MEMBER_REVERSE_SOURCE_REQUIRED',
                            'return_id 必填')
        reason = str(payload.get('reason') or 'return_reverse')
        biz_key = str(payload.get('biz_key')
                      or '%s:%s:reverse' % (return_type, return_id))
        existing = self._entry_by_biz(biz_key)
        if existing:
            member_id = as_int(existing.get('member_id'))
            return {
                'success': True, 'posted': False, 'idempotent': True,
                'entry': self.serialize_entry(existing),
                'balance': self._compute_balances(member_id),
                'tier': self._tier_snapshot(self._member(member_id)),
                'adjusted': False,
            }
        with transaction_scope(self.ds):
            existing = self._entry_by_biz(biz_key)
            if existing:
                member_id = as_int(existing.get('member_id'))
                return {
                    'success': True, 'posted': False, 'idempotent': True,
                    'entry': self.serialize_entry(existing),
                    'balance': self._compute_balances(member_id),
                    'tier': self._tier_snapshot(self._member(member_id)),
                    'adjusted': False,
                }
            originals = rows(
                self.ds,
                "SELECT * FROM member_growth_ledgers WHERE tenant_id = ? "
                "AND source_doc_type = ? AND source_doc_id = ? "
                "AND change_type = 'earn' AND status = 'posted' "
                "ORDER BY id ASC",
                [tenant_id(), original_type, original_id])
            if not originals:
                skipped_member = as_int(payload.get('member_id'))
                skipped_balance = None
                skipped_tier = None
                if skipped_member:
                    account = self._first(
                        'SELECT * FROM member_accounts WHERE id = ? '
                        'AND tenant_id = ?',
                        [skipped_member, tenant_id()])
                    if account:
                        skipped_balance = self._compute_balances(skipped_member)
                        skipped_tier = self._tier_snapshot(account)
                try:
                    from meta.core.audit_service import write_business_audit
                    write_business_audit(
                        self.ds, 'member_growth_ledger', original_id or 0,
                        'omni.member.points_reverse_skipped',
                        user_id=actor,
                        extra={'original_source_doc_type': original_type,
                               'original_source_doc_id': original_id,
                               'return_type': return_type,
                               'return_id': return_id,
                               'reason': 'no_original_earn'})
                except Exception:  # noqa: BLE001 - 审计失败不阻断
                    pass
                return {
                    'success': True, 'posted': False, 'idempotent': False,
                    'skipped': True, 'reason': 'no_original_earn',
                    'entry': None, 'adjusted': False,
                    'balance': skipped_balance, 'tier': skipped_tier,
                }
            member_id = as_int(payload.get('member_id')
                               or originals[0].get('member_id'))
            member = self._member(member_id)
            balances = self._compute_balances(member_id)
            want_points = sum(as_float(item.get('points_delta'))
                              for item in originals)
            want_growth = sum(as_float(item.get('growth_delta'))
                              for item in originals)
            refund_amount = payload.get('refund_amount')
            original_paid_amount = payload.get('original_paid_amount')
            partial = (refund_amount is not None
                       and original_paid_amount is not None)
            target_points = want_points
            target_growth = want_growth
            if partial:
                paid = as_float(original_paid_amount)
                if paid <= 0:
                    ratio = 1.0
                else:
                    ratio = min(
                        1.0, max(0.0, as_float(refund_amount)) / paid)
                target_points = float(
                    int(max(0.0, want_points) * ratio + EPS))
                target_growth = float(
                    int(max(0.0, want_growth) * ratio + EPS))
                reversed_points, reversed_growth = self._reversed_actual(
                    member_id, original_type, original_id)
                want_points = max(0.0, target_points - reversed_points)
                want_growth = max(0.0, target_growth - reversed_growth)
            if want_points <= EPS and want_growth <= EPS:
                return {
                    'success': True, 'posted': False, 'idempotent': False,
                    'skipped': True, 'reason': 'nothing_to_reverse',
                    'entry': None, 'adjusted': False,
                    'balance': balances,
                    'tier': self._tier_snapshot(member),
                }
            applied_points = min(want_points, balances['points_balance'])
            applied_growth = min(want_growth, balances['growth_total'])
            applied_points = max(0.0, applied_points)
            applied_growth = max(0.0, applied_growth)
            adjusted = (applied_points + EPS < want_points) or \
                (applied_growth + EPS < want_growth)
            void_reverse = bool(payload.get('void_reverse'))
            remark = ('void_reverse: %s' if void_reverse
                      else 'return reverse: %s') % reason
            if adjusted:
                remark += ' (adjusted)'
            calc_basis = {
                'original_source_doc_type': original_type,
                'original_source_doc_id': original_id,
                'original_ledger_ids': [
                    as_int(item.get('id')) for item in originals],
                'want_points': want_points, 'want_growth': want_growth,
                'reversed_points': applied_points,
                'reversed_growth': applied_growth,
                'adjusted': adjusted,
                'reason': reason,
                'void_reverse': void_reverse,
            }
            if partial:
                calc_basis.update({
                    'refund_amount': as_float(refund_amount),
                    'original_paid_amount': as_float(original_paid_amount),
                    'target_cum_points': target_points,
                    'target_cum_growth': target_growth,
                })
            entry_id = self._insert('member_growth_ledgers', {
                'member_id': member_id, 'change_type': 'reverse',
                'points_delta': -applied_points,
                'growth_delta': -applied_growth,
                'biz_key': biz_key, 'source_doc_type': return_type,
                'source_doc_id': return_id,
                'calc_basis': dumps_json(calc_basis),
                'occurred_at': str(payload.get('occurred_at') or now()),
                'status': 'posted', 'remark': remark,
                'created_at': now(), 'tenant_id': tenant_id(),
                'created_by': str(actor or ''),
                'updated_by': str(actor or ''),
            })
            refreshed = self._refresh_member(member, actor=actor)
            entry = self._first(
                'SELECT * FROM member_growth_ledgers WHERE id = ?',
                [entry_id]) or {}
            event_payload = {
                'member_id': member_id, 'entry_id': entry_id,
                'biz_key': biz_key, 'change_type': 'reverse',
                'points_delta': -applied_points,
                'growth_delta': -applied_growth,
                'points_balance': refreshed['points_balance'],
                'growth_total': refreshed['growth_total'],
            }
            self._emit(entry_id, 'omni.member.points_posted', event_payload,
                       actor=actor)
            if adjusted:
                self._task(
                    'member_reverse_adjusted',
                    'member_reverse_adjusted:%s' % biz_key,
                    '退货冲正积分不足：%s' % biz_key,
                    {
                        'member_id': member_id, 'biz_key': biz_key,
                        'want_points': want_points,
                        'reversed_points': applied_points,
                        'want_growth': want_growth,
                        'reversed_growth': applied_growth,
                        'reason': '积分不足，已扣至 0 并调整',
                    })
            return {
                'success': True, 'posted': True, 'idempotent': False,
                'entry': self.serialize_entry(entry),
                'balance': {
                    'points_balance': refreshed['points_balance'],
                    'growth_total': refreshed['growth_total'],
                },
                'tier': {
                    'tier_id': refreshed['tier_id'],
                    'tier_code': refreshed['tier_code'],
                    'tier_rank': refreshed['tier_rank'],
                    'tier_valid_until': refreshed['tier_valid_until'],
                    'tier_changed': refreshed['tier_changed'],
                },
                'adjusted': adjusted,
            }
        raise OmniError('MEMBER_LEDGER_POST_FAILED', '冲正流水写入失败')

    def _reversed_actual(self, member_id: int, original_type: str,
                         original_id: int) -> tuple:
        """累计已冲正（实际入账数）：指向同一原单的 reverse 流水之和。"""
        entries = rows(
            self.ds,
            "SELECT points_delta, growth_delta, calc_basis "
            "FROM member_growth_ledgers WHERE tenant_id = ? AND member_id = ? "
            "AND change_type = 'reverse' AND status = 'posted'",
            [tenant_id(), member_id])
        points = 0.0
        growth = 0.0
        for item in entries:
            basis = loads_json(item.get('calc_basis'), {})
            if (str(basis.get('original_source_doc_type') or '')
                    != original_type):
                continue
            if as_int(basis.get('original_source_doc_id')) != original_id:
                continue
            points += max(0.0, -as_float(item.get('points_delta')))
            growth += max(0.0, -as_float(item.get('growth_delta')))
        return points, growth

    # ------------------------------------------------------------------ 过期任务
    def _fifo_batch_remaining(self, member_id: int) -> Dict[int, float]:
        """FIFO 归因：按流水 id 升序，负向流水平滑消耗最老的正向积分批次。

        返回 {正向批次流水 id: 剩余可用积分}，避免过期时侵蚀未到期批次余额。
        """
        entries = rows(
            self.ds,
            "SELECT * FROM member_growth_ledgers WHERE tenant_id = ? "
            "AND member_id = ? AND status = 'posted' ORDER BY id ASC",
            [tenant_id(), member_id])
        batches: List[List[float]] = []
        for item in entries:
            delta = as_float(item.get('points_delta'))
            if delta > EPS:
                batches.append([as_int(item.get('id')), delta])
            elif delta < -EPS:
                need = -delta
                for batch in batches:
                    if need <= EPS:
                        break
                    if batch[1] <= EPS:
                        continue
                    take = min(batch[1], need)
                    batch[1] -= take
                    need -= take
        return {int(batch[0]): max(0.0, batch[1]) for batch in batches}

    def expire_points(self, moment: Optional[str] = None,
                      actor: Any = None, *,
                      batch_size: int = 200,
                      max_expire: Optional[int] = None,
                      dry_run: bool = False,
                      cursor: Optional[Any] = None) -> Dict[str, Any]:
        stamp = str(moment or now())
        started_at = now()
        size = max(1, min(1000, as_int(batch_size, 200)))
        limit = None if max_expire is None else max(0, as_int(max_expire, 0))
        cursor_id = as_int(cursor, 0) or 0
        expired: List[Dict[str, Any]] = []
        failed: List[Dict[str, Any]] = []
        total = 0.0
        scanned = 0
        skipped_inactive = 0
        last_cursor = cursor_id
        finished = True
        while True:
            candidates = rows(
                self.ds,
                "SELECT l.*, a.status AS member_status "
                "FROM member_growth_ledgers l "
                "LEFT JOIN member_accounts a ON a.id = l.member_id "
                "AND a.tenant_id = l.tenant_id "
                "WHERE l.tenant_id = ? AND l.change_type = 'earn' "
                "AND l.status = 'posted' AND l.expires_at IS NOT NULL "
                "AND l.expires_at != '' AND l.expires_at <= ? "
                "AND l.id > ? AND NOT EXISTS ("
                "SELECT 1 FROM member_growth_ledgers e "
                "WHERE e.tenant_id = l.tenant_id "
                "AND e.biz_key = 'expire:' || l.id) "
                "ORDER BY l.id ASC LIMIT ?",
                [tenant_id(), stamp, cursor_id, size])
            if not candidates:
                finished = True
                break
            stop = False
            for origin in candidates:
                if limit is not None and len(expired) >= limit:
                    finished = False
                    stop = True
                    break
                origin_id = as_int(origin.get('id'))
                last_cursor = origin_id
                cursor_id = origin_id
                scanned += 1
                if str(origin.get('member_status') or '') != 'active':
                    skipped_inactive += 1
                    continue
                biz_key = 'expire:%s' % origin_id
                member_id = as_int(origin.get('member_id'))
                original_points = max(0.0, as_float(origin.get('points_delta')))
                try:
                    if dry_run:
                        remaining = self._fifo_batch_remaining(member_id)
                        fresh = self._compute_balances(member_id)
                        amount = min(original_points,
                                     remaining.get(origin_id, 0.0),
                                     fresh['points_balance'])
                        if amount > EPS:
                            expired.append({
                                'origin_ledger_id': origin_id,
                                'member_id': member_id,
                                'points': amount,
                                'dry_run': True,
                            })
                            total += amount
                        continue
                    with transaction_scope(self.ds):
                        existing = self._entry_by_biz(biz_key)
                        if existing:
                            continue
                        member = self._member(member_id)
                        self._ensure_active(member)
                        fresh = self._compute_balances(member_id)
                        fresh_fifo = self._fifo_batch_remaining(member_id)
                        amount = min(original_points,
                                     fresh_fifo.get(origin_id, 0.0),
                                     fresh['points_balance'])
                        if amount <= EPS:
                            continue
                        entry_id = self._insert('member_growth_ledgers', {
                            'member_id': member_id, 'change_type': 'expire',
                            'points_delta': -amount, 'growth_delta': 0.0,
                            'biz_key': biz_key,
                            'source_doc_type': 'expire_job',
                            'source_doc_id': origin_id,
                            'calc_basis': dumps_json({
                                'original_ledger_id': origin_id,
                                'original_points': original_points,
                                'expired_points': amount,
                                'expires_at': origin.get('expires_at'),
                            }),
                            'occurred_at': stamp, 'status': 'posted',
                            'remark': 'points expired', 'created_at': now(),
                            'tenant_id': tenant_id(),
                            'created_by': str(actor or ''),
                            'updated_by': str(actor or ''),
                        })
                        refreshed = self._refresh_member(member, actor=actor)
                        entry = self._first(
                            'SELECT * FROM member_growth_ledgers WHERE id = ?',
                            [entry_id]) or {}
                        self._emit(entry_id, 'omni.member.points_posted', {
                            'member_id': member_id, 'entry_id': entry_id,
                            'biz_key': biz_key, 'change_type': 'expire',
                            'points_delta': -amount, 'growth_delta': 0.0,
                            'points_balance': refreshed['points_balance'],
                            'growth_total': refreshed['growth_total'],
                        }, actor=actor)
                        expired.append(self.serialize_entry(entry))
                        total += amount
                except Exception as exc:  # noqa: BLE001 - 单条失败隔离
                    failed.append({
                        'origin_id': origin_id,
                        'error': '%s: %s' % (type(exc).__name__, exc),
                    })
                    continue
            if stop:
                break
            if len(candidates) < size:
                finished = True
                break
        finished_at = now()
        if not dry_run:
            try:
                from meta.core.audit_service import write_business_audit
                write_business_audit(
                    self.ds, 'member_growth_ledger', 0,
                    'omni.member.points_expire_run',
                    user_id=actor,
                    extra={
                        'moment': stamp,
                        'started_at': started_at,
                        'finished_at': finished_at,
                        'scanned': scanned,
                        'expired': len(expired),
                        'points': total,
                        'skipped_inactive': skipped_inactive,
                        'failed': failed[:20],
                        'last_cursor': last_cursor,
                        'dry_run': bool(dry_run),
                        'cursor_finished': finished,
                    })
            except Exception:  # noqa: BLE001 - 审计失败不阻断过期任务
                pass
        return {
            'success': True,
            'expired_count': len(expired),
            'total_points_expired': total,
            'entries': expired,
            'scanned': scanned,
            'skipped_inactive': skipped_inactive,
            'failed': failed,
            'last_cursor': last_cursor,
            'dry_run': bool(dry_run),
            'finished': finished,
        }

    # ------------------------------------------------------------------ 对账 / 列表
    def recompute_member(self, member_id: int, actor: Any = None
                         ) -> Dict[str, Any]:
        member_id = as_int(member_id)
        with transaction_scope(self.ds):
            member = self._member(member_id)
            old = {
                'points_balance': as_float(member.get('points_balance')),
                'growth_total': as_float(member.get('growth_total')),
                'tier_id': as_int(member.get('tier_id')) or None,
            }
            refreshed = self._refresh_member(member, actor=actor)
            new = {
                'points_balance': refreshed['points_balance'],
                'growth_total': refreshed['growth_total'],
                'tier_id': refreshed['tier_id'],
            }
            changed = (abs(old['points_balance'] - new['points_balance']) > EPS
                       or abs(old['growth_total'] - new['growth_total']) > EPS
                       or old['tier_id'] != new['tier_id'])
            if changed:
                self._audit(
                    member_id, 'omni.member.ledger_recomputed',
                    {'changed': True}, actor=actor, old=old, new=new,
                    object_type='member_account')
            return {
                'success': True, 'member_id': member_id,
                'changed': changed, 'before': old, 'after': new,
                'tier': {
                    'tier_id': refreshed['tier_id'],
                    'tier_code': refreshed['tier_code'],
                    'tier_rank': refreshed['tier_rank'],
                    'tier_valid_until': refreshed['tier_valid_until'],
                    'tier_changed': refreshed['tier_changed'],
                },
            }

    def list_entries(self, member_id: int, change_type: Optional[str] = None,
                     limit: int = 100) -> Dict[str, Any]:
        member_id = as_int(member_id)
        member = self._member(member_id)
        sql = ('SELECT * FROM member_growth_ledgers WHERE tenant_id = ? '
               'AND member_id = ?')
        params: List[Any] = [tenant_id(), member_id]
        if change_type:
            sql += ' AND change_type = ?'
            params.append(str(change_type))
        sql += ' ORDER BY id DESC LIMIT ?'
        params.append(max(1, min(as_int(limit, 100), 500)))
        found = rows(self.ds, sql, params)
        return {
            'success': True, 'member_id': member_id,
            'balance': {
                'points_balance': max(
                    0.0, as_float(member.get('points_balance'))),
                'growth_total': max(0.0, as_float(member.get('growth_total'))),
            },
            'entries': [self.serialize_entry(item) for item in found],
        }
