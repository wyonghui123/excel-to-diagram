# -*- coding: utf-8 -*-
"""全渠道 O1 · 策略匹配 / 规则评估 / 缓冲刷新与对账。

依据: docs/specs/spec-omnichannel-module-scope-2026-12-15.md §2.3 / §2.4 / §4.2 / §4.6

职责:
  · inventory_policy 匹配（作用域兼容 + specificity 得分 + 逐字段回落 + 门店默认兜底）
  · order_processing_rule 评估（声明式 DSL，唯一实现在 core.omni_rules_dsl）+ rule_hit_log 留痕
  · 展示锁/安全缓冲刷新（走库存域 InventoryReservationService，不直接 UPDATE 预占表）
  · 预占对账（漂移检测 + 自动修正 + INVENTORY_POLICY_DRIFT 审计告警）
"""
from __future__ import annotations

import math
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Sequence

from meta.core.omni_rules_dsl import (
    RULE_TYPES as DSL_RULE_TYPES,
    evaluate_condition, validate_action, validate_condition,
)
from meta.services.omni_common import (
    OmniError, add_minutes, as_bool, as_float, as_int, dumps_json,
    loads_json, now, parse_date, rows, scoped_rows, table_has_column,
    tenant_clause, tenant_id, today, transaction_scope,
)

POLICY_PARAM_FIELDS = (
    'display_lock_qty', 'display_lock_ratio', 'safety_buffer_qty',
    'safety_buffer_ratio', 'safety_buffer_days', 'sellable_ratio',
    'sync_buffer_qty', 'off_shelf_threshold_qty', 'soft_lock_ttl_minutes',
    'is_offline_priority', 'allocation_rule_id',
)

POLICY_DEFAULTS = {
    'display_lock_qty': None,
    'display_lock_ratio': None,
    'safety_buffer_qty': None,
    'safety_buffer_ratio': None,
    'safety_buffer_days': None,
    'sellable_ratio': None,
    'sync_buffer_qty': 0.0,
    'off_shelf_threshold_qty': None,
    'soft_lock_ttl_minutes': 30,
    'is_offline_priority': True,
    'allocation_rule_id': None,
}

BUFFER_DEMAND_TYPES = ('stock_display', 'stock_safety')
ACTIVE_RESERVATION_STATUSES = ('open', 'partially_fulfilled')


def _ceil(value: float) -> float:
    if value <= 0:
        return 0.0
    return float(math.ceil(value - 1e-9))


def _resolve_org_id(data_source, location_id: int) -> int:
    if not location_id:
        return 0
    found = rows(data_source,
                 'SELECT id, org_id FROM locations WHERE id = ?',
                 [location_id])
    return as_int(found[0].get('org_id')) if found else 0


def compute_atp_version(policy_part: Sequence[Any],
                        profile_part: Any = None) -> str:
    """缓存版本号：策略命中集合 + 门店档案默认值变化即失效。"""
    parts = ['ip']
    for item in policy_part or []:
        if isinstance(item, dict):
            parts.append('%s:%s:%s' % (
                item.get('id'), item.get('updated_at') or '',
                item.get('priority')))
        else:
            parts.append(str(item))
    if isinstance(profile_part, dict):
        parts.append('lfp:%s:%s' % (
            profile_part.get('id'), profile_part.get('updated_at') or ''))
    else:
        parts.append('lfp:%s' % (profile_part or 0))
    return '|'.join(parts)


class OmniPolicyService:
    """inventory_policy 匹配 + 规则引擎 + 缓冲刷新/对账。"""

    def __init__(self, data_source, reservation_service=None):
        self.ds = data_source
        self._reservation_svc = reservation_service

    # ------------------------------------------------------------------
    # inventory_policy 匹配（§2.3 / §4.2.1）
    # ------------------------------------------------------------------
    def _load_policies(self, channel: str, on_date: str,
                       include_disabled: bool = False) -> List[Dict[str, Any]]:
        sql = ('SELECT * FROM inventory_policies WHERE 1 = 1')
        params: List[Any] = []
        if not include_disabled:
            sql += ' AND is_enabled = 1'
        sql += tenant_clause(self.ds, 'inventory_policies')[0]
        params.extend(tenant_clause(self.ds, 'inventory_policies')[1])
        candidates = scoped_rows(
            self.ds,
            'SELECT * FROM inventory_policies WHERE 1 = 1' +
            ('' if include_disabled else ' AND is_enabled = 1'),
            [], 'inventory_policies')
        matched: List[Dict[str, Any]] = []
        for row in candidates:
            if str(row.get('channel') or 'all') not in ('all', channel or 'all'):
                continue
            valid_from = parse_date(row.get('valid_from'))
            valid_to = parse_date(row.get('valid_to'))
            if valid_from and valid_from > on_date:
                continue
            if valid_to and valid_to < on_date:
                continue
            matched.append(row)
        return matched

    @staticmethod
    def _scope_compatible(row: Dict[str, Any], location_id: Optional[int],
                          location_group_ids: Sequence[int],
                          item_id: Optional[int],
                          category_id: Optional[int]) -> Optional[int]:
        """作用域兼容性 + specificity 得分；不兼容返回 None。"""
        score = 1 if str(row.get('channel') or 'all') != 'all' else 0
        loc = as_int(row.get('location_id'))
        if loc:
            if not location_id or loc != as_int(location_id):
                return None
            score += 4
        group = as_int(row.get('location_group_id'))
        if group:
            if not location_group_ids or group not in [
                    as_int(x) for x in location_group_ids]:
                return None
            score += 2
        item = as_int(row.get('item_id'))
        if item:
            if not item_id or item != as_int(item_id):
                return None
            score += 8
        category = as_int(row.get('category_id'))
        if category:
            if not category_id or category != as_int(category_id):
                return None
            score += 4
        return score

    def resolve_policy(self, channel: str = 'all',
                       location_id: Optional[int] = None,
                       location_group_ids: Sequence[int] = None,
                       item_id: Optional[int] = None,
                       category_id: Optional[int] = None,
                       on_date: Any = None,
                       include_profile_default: bool = True) -> Dict[str, Any]:
        """合并出目标 (channel, location, item, category) 的最终参数。"""
        day = parse_date(on_date) or today()
        candidates = self._load_policies(channel, day)
        scored: List[tuple] = []
        for row in candidates:
            score = self._scope_compatible(
                row, location_id, location_group_ids or [], item_id, category_id)
            if score is None:
                continue
            scored.append((-score, as_int(row.get('priority'), 100),
                           as_int(row.get('id')), row, score))
        scored.sort(key=lambda entry: (entry[0], entry[1], entry[2]))
        ordered = [entry[3] for entry in scored]

        params: Dict[str, Any] = dict(POLICY_DEFAULTS)
        field_sources: Dict[str, Any] = {}
        for field in POLICY_PARAM_FIELDS:
            for row in ordered:
                value = row.get(field)
                if value is not None:
                    params[field] = value
                    field_sources[field] = {
                        'type': 'policy', 'policy_id': row.get('id')}
                    break
        top_policy = ordered[0] if ordered else None
        profile = None
        if include_profile_default and location_id:
            profile_rows = scoped_rows(
                self.ds,
                'SELECT * FROM location_fulfillment_profiles '
                'WHERE location_id = ? ORDER BY id DESC LIMIT 1',
                [as_int(location_id)], 'location_fulfillment_profiles')
            profile = profile_rows[0] if profile_rows else None
            if profile and not ordered:
                # 无匹配策略时使用门店档案默认值兜底
                if params.get('display_lock_qty') is None and \
                        params.get('display_lock_ratio') is None:
                    params['display_lock_qty'] = as_float(
                        profile.get('default_display_lock_qty'), 0.0)
                    field_sources['display_lock_qty'] = {
                        'type': 'profile_default',
                        'profile_id': profile.get('id')}
                if params.get('safety_buffer_qty') is None and \
                        params.get('safety_buffer_ratio') is None and \
                        params.get('safety_buffer_days') is None:
                    params['safety_buffer_qty'] = as_float(
                        profile.get('default_safety_buffer_qty'), 0.0)
                    field_sources['safety_buffer_qty'] = {
                        'type': 'profile_default',
                        'profile_id': profile.get('id')}

        params['sync_buffer_qty'] = as_float(
            params.get('sync_buffer_qty'), 0.0)
        params['soft_lock_ttl_minutes'] = max(
            1, as_int(params.get('soft_lock_ttl_minutes'), 30))
        params['is_offline_priority'] = as_bool(
            params.get('is_offline_priority'), True)
        version = compute_atp_version(
            [{'id': row.get('id'), 'updated_at': row.get('updated_at'),
              'priority': row.get('priority')} for row in ordered], profile)
        return {
            'channel': channel or 'all',
            'location_id': as_int(location_id) or None,
            'item_id': as_int(item_id) or None,
            'category_id': as_int(category_id) or None,
            'on_date': day,
            'params': params,
            'field_sources': field_sources,
            'matched_policies': [
                {'id': row.get('id'), 'policy_name': row.get('policy_name'),
                 'priority': row.get('priority')}
                for row in ordered],
            'top_policy_id': as_int(top_policy.get('id')) if top_policy else 0,
            'resolved': bool(ordered),
            'profile': profile,
            'atp_version': version,
        }

    # ------------------------------------------------------------------
    # 规则引擎评估 + 命中留痕（§4.6）
    # ------------------------------------------------------------------
    def validate_rule_payload(self, rule_type: str, condition: Any,
                              action: Any) -> None:
        errors = validate_condition(rule_type, condition)
        if errors:
            raise OmniError(errors[0].split(':')[0],
                            'condition 非法: %s' % ','.join(errors),
                            {'errors': errors, 'field_name': 'condition'})
        errors = validate_action(rule_type, action)
        if errors:
            raise OmniError(errors[0].split(':')[0],
                            'action 非法: %s' % ','.join(errors),
                            {'errors': errors, 'field_name': 'action'})

    def _load_rules(self, rule_type: str, channel: str,
                    shop_id: Optional[int], at: str) -> List[Dict[str, Any]]:
        candidates = scoped_rows(
            self.ds,
            'SELECT * FROM order_processing_rules '
            'WHERE rule_type = ? AND is_enabled = 1 ORDER BY priority, id',
            [rule_type], 'order_processing_rules')
        result: List[Dict[str, Any]] = []
        moment = parse_date(at) or today()
        for row in candidates:
            row_channel = str(row.get('channel') or 'all')
            if row_channel not in ('all', channel or 'all'):
                continue
            row_shop = as_int(row.get('shop_id'))
            if row_shop and row_shop != as_int(shop_id):
                continue
            if parse_date(row.get('valid_from')) and \
                    parse_date(row.get('valid_from')) > moment:
                continue
            if parse_date(row.get('valid_to')) and \
                    parse_date(row.get('valid_to')) < moment:
                continue
            result.append(row)
        return result

    def candidate_rules(self, rule_type: str, channel: str = 'all',
                        shop_id: Optional[int] = None,
                        at: Any = None) -> List[Dict[str, Any]]:
        """按渠道/门店/有效期筛选已启用的候选规则（只读）。"""
        return self._load_rules(
            rule_type, channel or 'all', shop_id, str(at or now()))

    def log_rule_hit(self, rule_id: Any, rule_version: Any, rule_type: str,
                     biz_object_type: str, biz_object_id: Any,
                     biz_line_id: Any, trace_key: str, is_matched: bool,
                     outcome: str, action_result: Any = None,
                     decided_at: str = None, actor: str = None,
                     conn=None) -> int:
        """写入 rule_hit_log（只追加 + 幂等唯一键，重复写返回既有 id）。"""
        if not trace_key:
            raise OmniError('OMNI_TRACE_KEY_REQUIRED', 'rule_hit_log 缺少 trace_key',
                            {'field_name': 'trace_key'})
        rule_id_value = as_int(rule_id)
        version_value = as_int(rule_version)
        moment = decided_at or now()
        payload = {
            'rule_id': rule_id_value,
            'rule_version': version_value,
            'rule_type': rule_type,
            'biz_object_type': biz_object_type,
            'biz_object_id': as_int(biz_object_id),
            'biz_line_id': as_int(biz_line_id) or None,
            'trace_key': trace_key,
            'is_matched': 1 if is_matched else 0,
            'outcome': outcome,
            'action_result': dumps_json(action_result) if action_result is not None else None,
            'decided_at': moment,
            'created_at': moment,
            'updated_at': moment,
            'created_by': actor,
            'updated_by': actor,
            'tenant_id': tenant_id(),
        }
        existing = rows(
            self.ds,
            'SELECT id FROM rule_hit_logs WHERE tenant_id = ? AND trace_key = ? '
            'AND rule_id = ? AND rule_version = ?',
            [tenant_id(), trace_key, rule_id_value, version_value])
        if existing:
            return as_int(existing[0].get('id'))
        keys = list(payload.keys())
        cursor = self.ds.execute(
            'INSERT OR IGNORE INTO rule_hit_logs (%s) VALUES (%s)'
            % (', '.join(keys), ', '.join('?' for _ in keys)),
            [payload[key] for key in keys])
        if getattr(cursor, 'rowcount', 0) == 0:
            existing = rows(
                self.ds,
                'SELECT id FROM rule_hit_logs WHERE tenant_id = ? AND '
                'trace_key = ? AND rule_id = ? AND rule_version = ?',
                [tenant_id(), trace_key, rule_id_value, version_value])
            if existing:
                return as_int(existing[0].get('id'))
        return as_int(getattr(cursor, 'lastrowid', 0))

    RULE_TYPES = DSL_RULE_TYPES
    RULE_CHANNELS = ('all', 'b2b', 'retail', 'ecommerce')

    def _audit_rule(self, action: str, rule_id: int, old: Dict[str, Any],
                    new: Dict[str, Any], actor: Any = None) -> None:
        if not table_has_column(self.ds, 'audit_logs', 'action'):
            return
        try:
            self.ds.execute(
                'INSERT INTO audit_logs (created_by, updated_by, '
                'log_category, log_level, object_type, object_id, action, '
                'field_name, old_value, new_value, user_name, created_at) '
                "VALUES (?, ?, 'business', 'INFO', 'order_processing_rule', "
                "?, ?, '*', ?, ?, ?, ?)",
                [str(actor or 'system'), str(actor or 'system'),
                 as_int(rule_id), action, dumps_json(old or None),
                 dumps_json(new or None), str(actor or 'system'), now()])
        except Exception:  # noqa: BLE001 - 审计失败不影响规则写操作
            pass

    def list_rules(self, rule_type: Optional[str] = None,
                   channel: Optional[str] = None,
                   shop_id: Optional[int] = None,
                   is_enabled: Optional[bool] = None
                   ) -> List[Dict[str, Any]]:
        sql = 'SELECT * FROM order_processing_rules WHERE 1 = 1'
        params: List[Any] = []
        if rule_type:
            sql += ' AND rule_type = ?'
            params.append(rule_type)
        if channel:
            sql += ' AND channel = ?'
            params.append(channel)
        if shop_id:
            sql += ' AND shop_id = ?'
            params.append(as_int(shop_id))
        if is_enabled is not None:
            sql += ' AND is_enabled = ?'
            params.append(1 if is_enabled else 0)
        sql += ' ORDER BY priority, id'
        return scoped_rows(self.ds, sql, params, 'order_processing_rules')

    def get_rule(self, rule_id_or_key: Any) -> Dict[str, Any]:
        key = str(rule_id_or_key)
        if key.isdigit():
            found = scoped_rows(
                self.ds, 'SELECT * FROM order_processing_rules WHERE id = ?',
                [as_int(rule_id_or_key)], 'order_processing_rules')
        else:
            found = scoped_rows(
                self.ds,
                'SELECT * FROM order_processing_rules WHERE rule_key = ?',
                [key], 'order_processing_rules')
        if not found:
            raise OmniError('ORDER_PROCESSING_RULE_NOT_FOUND',
                            '规则不存在: %s' % rule_id_or_key,
                            {'rule_id': rule_id_or_key}, http_status=404)
        return found[0]

    @staticmethod
    def _json_or_value(value: Any, field_name: str) -> Any:
        if isinstance(value, str):
            try:
                return loads_json(value)
            except Exception:  # noqa: BLE001
                raise OmniError('RULE_PAYLOAD_INVALID',
                                '%s 不是合法 JSON' % field_name,
                                {'field_name': field_name})
        return value

    def _validate_rule_row(self, row: Dict[str, Any]) -> None:
        rule_type = str(row.get('rule_type') or '')
        if rule_type not in self.RULE_TYPES:
            raise OmniError('RULE_TYPE_INVALID', 'rule_type 不合法',
                            {'rule_type': rule_type,
                             'allowed': list(self.RULE_TYPES)})
        channel = str(row.get('channel') or 'all')
        if channel not in self.RULE_CHANNELS:
            raise OmniError('RULE_CHANNEL_INVALID', 'channel 不合法',
                            {'channel': channel,
                             'allowed': list(self.RULE_CHANNELS)})
        if not str(row.get('rule_key') or '').strip():
            raise OmniError('RULE_FIELD_REQUIRED', 'rule_key 必填',
                            {'field_name': 'rule_key'})
        if not str(row.get('name') or '').strip():
            raise OmniError('RULE_FIELD_REQUIRED', 'name 必填',
                            {'field_name': 'name'})
        condition = row.get('condition')
        action = row.get('action')
        if not isinstance(condition, dict):
            raise OmniError('RULE_PAYLOAD_INVALID', 'condition 必须为对象',
                            {'field_name': 'condition'})
        if not isinstance(action, dict):
            raise OmniError('RULE_PAYLOAD_INVALID', 'action 必须为对象',
                            {'field_name': 'action'})
        self.validate_rule_payload(rule_type, condition, action)
        valid_from = parse_date(row.get('valid_from'))
        valid_to = parse_date(row.get('valid_to'))
        if valid_from and valid_to and str(valid_to) <= str(valid_from):
            raise OmniError('RULE_VALIDITY_INVALID',
                            'valid_to 必须晚于 valid_from',
                            {'valid_from': valid_from, 'valid_to': valid_to})

    def create_rule(self, data: Dict[str, Any],
                    actor: Any = None) -> Dict[str, Any]:
        source = dict(data or {})
        row = {
            'rule_key': str(source.get('rule_key') or
                            source.get('id') or '').strip(),
            'name': str(source.get('name') or '').strip(),
            'rule_type': str(source.get('rule_type') or '').strip(),
            'channel': str(source.get('channel') or 'all').strip(),
            'shop_id': as_int(source.get('shop_id')) or None,
            'priority': as_int(source.get('priority'), 100),
            'condition': self._json_or_value(
                source.get('condition'), 'condition'),
            'action': self._json_or_value(source.get('action'), 'action'),
            'is_stop_on_match': 1 if as_bool(
                source.get('is_stop_on_match'), False) else 0,
            'valid_from': source.get('valid_from'),
            'valid_to': source.get('valid_to'),
            'is_enabled': 1 if as_bool(source.get('is_enabled'), True) else 0,
            'version': 1,
            'description': source.get('description'),
        }
        self._validate_rule_row(row)
        existing = scoped_rows(
            self.ds,
            'SELECT id FROM order_processing_rules WHERE rule_key = ?',
            [row['rule_key']], 'order_processing_rules')
        if existing:
            raise OmniError('ORDER_PROCESSING_RULE_KEY_DUPLICATE',
                            'rule_key 已存在: %s' % row['rule_key'],
                            {'rule_key': row['rule_key']}, http_status=409)
        stamp = now()
        row.update({
            'condition': dumps_json(row['condition']),
            'action': dumps_json(row['action']),
            'created_by': str(actor or 'system'),
            'updated_by': str(actor or 'system'),
            'created_at': stamp, 'updated_at': stamp,
            'tenant_id': tenant_id(),
        })
        cols = [key for key in row
                if table_has_column(self.ds, 'order_processing_rules', key)]
        with transaction_scope(self.ds):
            cursor = self.ds.execute(
                'INSERT INTO order_processing_rules (%s) VALUES (%s)'
                % (', '.join(cols), ', '.join('?' for _ in cols)),
                [row[key] for key in cols])
            rule_id = as_int(getattr(cursor, 'lastrowid', 0))
            self._audit_rule('rule_create', rule_id, {}, row, actor)
        return self.get_rule(rule_id)

    def update_rule(self, rule_id: int, data: Dict[str, Any],
                    actor: Any = None) -> Dict[str, Any]:
        existing = self.get_rule(rule_id)
        source = dict(data or {})
        if str(source.get('rule_key') or '') and \
                str(source.get('rule_key')) != str(existing.get('rule_key')):
            raise OmniError('RULE_KEY_IMMUTABLE', 'rule_key 不允许修改',
                            {'field_name': 'rule_key'})
        merged = dict(existing)
        merged['condition'] = loads_json(existing.get('condition'), {})
        merged['action'] = loads_json(existing.get('action'), {})
        semantic_changed = False
        for field in ('name', 'channel', 'shop_id', 'priority', 'condition',
                      'action', 'is_stop_on_match', 'valid_from', 'valid_to',
                      'is_enabled', 'description'):
            if field not in source:
                continue
            value = source[field]
            if field in ('condition', 'action'):
                value = self._json_or_value(value, field)
            if field == 'is_stop_on_match':
                value = 1 if as_bool(value, False) else 0
            if field == 'is_enabled':
                value = 1 if as_bool(value, True) else 0
            if field == 'shop_id':
                value = as_int(value) or None
            merged[field] = value
            if field in ('channel', 'shop_id', 'priority', 'condition',
                         'action', 'is_stop_on_match', 'valid_from',
                         'valid_to'):
                semantic_changed = True
        self._validate_rule_row(merged)
        version = as_int(existing.get('version'), 1)
        if semantic_changed:
            version += 1
        updates = {
            'name': merged.get('name'),
            'channel': merged.get('channel') or 'all',
            'shop_id': merged.get('shop_id'),
            'priority': as_int(merged.get('priority'), 100),
            'condition': dumps_json(merged.get('condition') or {}),
            'action': dumps_json(merged.get('action') or {}),
            'is_stop_on_match': 1 if as_bool(
                merged.get('is_stop_on_match'), False) else 0,
            'valid_from': merged.get('valid_from'),
            'valid_to': merged.get('valid_to'),
            'is_enabled': 1 if as_bool(merged.get('is_enabled'), True) else 0,
            'description': merged.get('description'),
            'version': version,
            'updated_by': str(actor or 'system'),
            'updated_at': now(),
        }
        valid_cols = self._rule_columns()
        updates = {key: value for key, value in updates.items()
                   if key in valid_cols}
        set_clause = ', '.join('%s = ?' % key for key in updates)
        with transaction_scope(self.ds):
            self.ds.execute(
                'UPDATE order_processing_rules SET %s WHERE id = ?'
                % set_clause,
                list(updates.values()) + [as_int(existing.get('id'))])
            self._audit_rule('rule_update', as_int(existing.get('id')),
                             existing, updates, actor)
        return self.get_rule(as_int(existing.get('id')))

    def toggle_rule(self, rule_id: int, is_enabled: bool,
                    actor: Any = None) -> Dict[str, Any]:
        return self.update_rule(rule_id, {'is_enabled': bool(is_enabled)},
                                actor)

    def delete_rule(self, rule_id: int, actor: Any = None) -> Dict[str, Any]:
        existing = self.get_rule(rule_id)
        target_id = as_int(existing.get('id'))
        with transaction_scope(self.ds):
            self.ds.execute(
                'DELETE FROM order_processing_rules WHERE id = ?',
                [target_id])
            self._audit_rule('rule_delete', target_id, existing, {}, actor)
        return {'deleted': True, 'id': target_id,
                'rule_key': existing.get('rule_key')}

    def _rule_columns(self) -> set:
        try:
            return {
                (row.get('name') if isinstance(row, dict) else row[1])
                for row in self.ds.query(
                    'PRAGMA table_info("order_processing_rules")')}
        except Exception:  # noqa: BLE001
            return set()

    def explain_rules(self, rule_type: str, context: Dict[str, Any],
                      channel: str = 'all',
                      shop_id: Optional[int] = None,
                      at: Any = None) -> Dict[str, Any]:
        """解释查询：不写 rule_hit_log，返回逐条规则匹配/跳过原因。"""
        return self.evaluate_rules(
            rule_type, context, channel=channel, shop_id=shop_id,
            biz_object_type='explain', biz_object_id=0, persist=False,
            at=at, explain=True)

    def evaluate_rules(self, rule_type: str, context: Dict[str, Any],
                       channel: str = 'all', shop_id: Optional[int] = None,
                       biz_object_type: str = 'sales_order',
                       biz_object_id: Any = 0, biz_line_id: Any = None,
                       trace_key: str = None, persist: bool = True,
                       at: Any = None, explain: bool = False
                       ) -> Dict[str, Any]:
        """按 priority 评估规则；命中/未命中均留痕（幂等）。"""
        ctx = dict(context or {})
        ctx.setdefault('channel', channel or 'all')
        if shop_id is not None:
            ctx.setdefault('shop_id', shop_id)
        moment = now()
        effective_at = parse_date(at) or moment[:10]
        rules = self._load_rules(rule_type, channel, shop_id,
                                 effective_at)
        trace = trace_key or '%s:%s:%s' % (
            biz_object_type, as_int(biz_object_id), rule_type)
        hits: List[Dict[str, Any]] = []
        matched_actions: List[Any] = []
        applied_rule_ids: List[int] = []
        skipped_invalid: List[int] = []
        details: List[Dict[str, Any]] = []
        stop = False
        for row in rules:
            rule_id = as_int(row.get('id'))
            rule_version = as_int(row.get('version'), 1)
            condition = loads_json(row.get('condition'), {})
            action = loads_json(row.get('action'), {})
            detail = {
                'rule_id': rule_id, 'rule_key': row.get('rule_key'),
                'name': row.get('name'), 'priority': as_int(
                    row.get('priority')),
                'rule_version': rule_version, 'condition': condition,
                'action': action,
            }
            cond_errors = validate_condition(rule_type, condition)
            action_errors = validate_action(rule_type, action)
            if cond_errors or action_errors:
                skipped_invalid.append(rule_id)
                if explain:
                    detail.update({
                        'matched': False, 'skipped': True,
                        'errors': (cond_errors + action_errors)[:5]})
                    details.append(detail)
                if persist:
                    self.log_rule_hit(
                        rule_id, rule_version, rule_type, biz_object_type,
                        biz_object_id, biz_line_id, trace, False, 'skipped',
                        {'errors': (cond_errors + action_errors)[:5]},
                        decided_at=moment)
                continue
            matched = evaluate_condition(condition, ctx)
            if explain:
                detail.update({'matched': matched, 'skipped': False,
                               'errors': []})
                details.append(detail)
            if persist:
                self.log_rule_hit(
                    rule_id, rule_version, rule_type, biz_object_type,
                    biz_object_id, biz_line_id, trace, matched,
                    'applied' if matched else 'skipped',
                    {'action': action} if matched else None,
                    decided_at=moment)
            if matched:
                hits.append({'rule_id': rule_id, 'rule_version': rule_version,
                             'action': action})
                matched_actions.append(action)
                applied_rule_ids.append(rule_id)
                if as_bool(row.get('is_stop_on_match'), False):
                    stop = True
                    break
        outcome = 'applied' if matched_actions else 'fallback'
        if persist and not matched_actions:
            self.log_rule_hit(
                0, 0, rule_type, biz_object_type, biz_object_id, biz_line_id,
                trace, False, 'fallback', None, decided_at=moment)
        result = {
            'rule_type': rule_type,
            'trace_key': trace,
            'evaluated_rules': len(rules),
            'matched': bool(matched_actions),
            'stopped': stop,
            'outcome': outcome,
            'actions': matched_actions,
            'hits': hits,
            'applied_rule_ids': applied_rule_ids,
            'skipped_invalid_rule_ids': skipped_invalid,
        }
        if explain:
            result['rule_details'] = details
        return result

    # ------------------------------------------------------------------
    # 缓冲刷新（§4.2.2 / §4.2.5）
    # ------------------------------------------------------------------
    def _reservation_service(self):
        if self._reservation_svc is None:
            from meta.services.inventory_reservation_service import (
                InventoryReservationService,
            )
            self._reservation_svc = InventoryReservationService(self.ds)
        return self._reservation_svc

    @staticmethod
    def _active_reservation_clause() -> str:
        return ("status IN ('open', 'partially_fulfilled') AND "
                "(valid_to IS NULL OR valid_to = '' OR valid_to > ?)")

    def _sum_on_hand(self, org_id: int, location_id: int,
                     item_id: int) -> float:
        sql = ('SELECT COALESCE(SUM(qty_on_hand), 0) AS qty '
               'FROM inventory_balances WHERE org_id = ? AND location_id = ? '
               "AND item_id = ? AND stock_status = 'unrestricted'")
        params: List[Any] = [org_id, location_id, item_id]
        if table_has_column(self.ds, 'inventory_balances', 'stock_segment_type'):
            sql += " AND stock_segment_type = 'owned'"
        clause, extra = tenant_clause(self.ds, 'inventory_balances')
        found = rows(self.ds, sql + clause, params + extra)
        return as_float(found[0].get('qty')) if found else 0.0

    def _avg_daily_sales_7d(self, location_id: int, item_id: int) -> float:
        """近 7 日 POS 有效出库日均；缺表/缺列安全回落 0。"""
        need = [
            ('retail_transactions', 'store_id'),
            ('retail_transactions', 'occurred_at'),
            ('retail_transactions', 'status'),
            ('retail_transaction_lines', 'transaction_id'),
            ('retail_transaction_lines', 'item_id'),
            ('retail_transaction_lines', 'quantity'),
        ]
        for table, column in need:
            if not table_has_column(self.ds, table, column):
                return 0.0
        sql = (
            'SELECT COALESCE(SUM(l.quantity), 0) AS qty '
            'FROM retail_transaction_lines l '
            'JOIN retail_transactions t ON t.id = l.transaction_id '
            "WHERE t.store_id = ? AND l.item_id = ? AND t.status = 'posted' "
            "AND t.occurred_at >= date('now', '-6 day')")
        clause, extra = tenant_clause(self.ds, 'retail_transactions', alias='t')
        try:
            found = rows(self.ds, sql + clause, [location_id, item_id] + extra)
        except Exception:  # noqa: BLE001
            return 0.0
        total = as_float(found[0].get('qty')) if found else 0.0
        return round(total / 7.0, 4)

    def compute_buffer_targets(self, resolved: Dict[str, Any],
                               on_hand: float, avg_daily_sales: Optional[float] = None
                               ) -> Dict[str, float]:
        params = resolved['params']
        profile = resolved.get('profile') or {}
        display_qty = params.get('display_lock_qty')
        display_ratio = params.get('display_lock_ratio')
        if (display_qty is None or as_float(display_qty) == 0.0) and \
                display_ratio is None and profile:
            display_qty = as_float(profile.get('default_display_lock_qty'), 0.0)
        display_target = max(
            as_float(display_qty, 0.0),
            _ceil(as_float(display_ratio, 0.0) * on_hand))
        safety_qty = params.get('safety_buffer_qty')
        safety_ratio = params.get('safety_buffer_ratio')
        safety_days = params.get('safety_buffer_days')
        if safety_qty is None and safety_ratio is None and profile:
            safety_qty = as_float(profile.get('default_safety_buffer_qty'), 0.0)
        daily = avg_daily_sales if avg_daily_sales is not None else 0.0
        safety_target = max(
            0.0,
            as_float(safety_qty, 0.0),
            _ceil(as_float(safety_ratio, 0.0) * on_hand),
            _ceil(as_float(safety_days, 0.0) * as_float(daily, 0.0)))
        return {'display_target': display_target,
                'safety_target': safety_target}

    @staticmethod
    def _buffer_key(kind: str, policy_id: int, location_id: int,
                    item_id: int, uom_id: int) -> str:
        return '%s:%s:%s:%s:%s' % (
            kind, policy_id, location_id, item_id, uom_id)

    def _current_buffers(self, location_id: int,
                         item_id: int) -> List[Dict[str, Any]]:
        clause, extra = tenant_clause(self.ds, 'inventory_reservations')
        return rows(
            self.ds,
            'SELECT * FROM inventory_reservations WHERE location_id = ? '
            'AND item_id = ? AND demand_object_type IN '
            "('stock_display', 'stock_safety') AND "
            + self._active_reservation_clause() + clause,
            [location_id, item_id, now()] + extra)

    def _base_uom(self, item_id: int) -> int:
        try:
            found = rows(self.ds, 'SELECT base_uom FROM items WHERE id = ?',
                         [item_id])
        except Exception:  # noqa: BLE001
            return 0
        return as_int(found[0].get('base_uom')) if found else 0

    def _sync_buffer(self, kind: str, key: str, target: float,
                     payload_base: Dict[str, Any]) -> Dict[str, Any]:
        existing = rows(
            self.ds,
            'SELECT * FROM inventory_reservations WHERE reservation_key = ?',
            [key])
        service = self._reservation_service()
        if target <= 0:
            if existing and existing[0].get('status') in ACTIVE_RESERVATION_STATUSES:
                service.release_reservation(
                    as_int(existing[0].get('id')),
                    reason='全渠道缓冲目标为 0 释放 %s' % kind)
                return {'key': key, 'action': 'released', 'qty': 0.0}
            return {'key': key, 'action': 'noop', 'qty': 0.0}
        payload = dict(payload_base)
        payload.update({
            'reservation_key': key,
            'demand_object_type': 'stock_display' if kind == 'display'
            else 'stock_safety',
            'qty_reserved': target,
            'peg_type': 'soft',
            'valid_to': None,
        })
        result = service.sync_reservation(payload)
        action = 'created' if result.get('created') else (
            'updated' if result.get('updated') else 'unchanged')
        return {'key': key, 'action': action, 'qty': target,
                'reservation_id': result.get('reservation', {}).get('id')}

    def refresh_buffers(self, org_id: Optional[int] = None,
                        location_id: int = 0, item_id: int = 0,
                        channel: str = 'retail', uom_id: Optional[int] = None,
                        avg_daily_sales: Optional[float] = None,
                        on_date: Any = None, actor: str = None,
                        trigger: str = 'manual') -> Dict[str, Any]:
        """按合并策略重算并 upsert 展示锁/安全缓冲预占（幂等）。"""
        location_id = as_int(location_id)
        item_id = as_int(item_id)
        if not location_id or not item_id:
            raise OmniError('OMNI_REFRESH_SCOPE_REQUIRED',
                            '刷新缓冲需要 location_id 与 item_id',
                            {'location_id': location_id, 'item_id': item_id})
        resolved = self.resolve_policy(
            channel=channel, location_id=location_id, item_id=item_id,
            on_date=on_date)
        profile = resolved.get('profile')
        org_id = as_int(org_id) or _resolve_org_id(self.ds, location_id)
        if not org_id:
            raise OmniError('OMNI_ORG_REQUIRED', '无法解析库存组织',
                            {'location_id': location_id})
        day = resolved.get('on_date') or today()

        summary: Dict[str, Any] = {
            'location_id': location_id, 'item_id': item_id,
            'org_id': org_id, 'channel': channel, 'on_date': day,
            'trigger': trigger, 'policy_id': resolved.get('top_policy_id') or 0,
            'resolved': resolved.get('resolved'),
            'atp_version': resolved.get('atp_version'),
            'warnings': [], 'actions': [],
        }
        # 非共享门店不生成全渠道展示锁/缓冲（并释放既有）
        share_policy = str((profile or {}).get('share_policy') or 'excluded')
        if not profile or share_policy != 'shared' or \
                str(profile.get('status') or '') != 'active':
            released = []
            for row in self._current_buffers(location_id, item_id):
                self._reservation_service().release_reservation(
                    as_int(row.get('id')),
                    reason='门店非共享/未启用，释放全渠道缓冲')
                released.append(as_int(row.get('id')))
            summary.update({
                'skipped': True,
                'reason': 'PROFILE_NOT_SHARED' if profile else 'PROFILE_MISSING',
                'share_policy': share_policy, 'released': released,
                'display_target': 0.0, 'safety_target': 0.0,
            })
            return summary

        on_hand = self._sum_on_hand(org_id, location_id, item_id)
        daily = avg_daily_sales if avg_daily_sales is not None \
            else self._avg_daily_sales_7d(location_id, item_id)
        targets = self.compute_buffer_targets(resolved, on_hand, daily)
        uom = as_int(uom_id) or self._base_uom(item_id)
        if not uom:
            raise OmniError('OMNI_UOM_REQUIRED', '缺少物料基本单位',
                            {'item_id': item_id})
        policy_id = resolved.get('top_policy_id') or 0
        expected_keys = set()
        actions = []
        payload_base = {
            'org_id': org_id,
            'item_id': item_id,
            'uom_id': uom,
            'location_id': location_id,
            'demand_object_id': location_id,
            'demand_line_id': item_id,
            'source_doc_type': 'omni_buffer',
            'source_doc_id': location_id,
            'source_line_id': item_id,
            'created_by': actor,
        }
        with transaction_scope(self.ds):
            for kind, target in (('display', targets['display_target']),
                                 ('safety', targets['safety_target'])):
                key = self._buffer_key(
                    kind, policy_id, location_id, item_id, uom)
                expected_keys.add(key)
                actions.append(self._sync_buffer(
                    kind, key, target, payload_base))
            # 释放策略漂移导致的过期缓冲 key（policy_id 变化的旧预占）
            for row in self._current_buffers(location_id, item_id):
                key = str(row.get('reservation_key') or '')
                if key not in expected_keys:
                    self._reservation_service().release_reservation(
                        as_int(row.get('id')),
                        reason='策略漂移释放过期缓冲 key=%s' % key)
                    actions.append({'key': key, 'action': 'released_stale',
                                    'qty': 0.0})
        if not resolved.get('resolved') and \
                targets['display_target'] == 0 and targets['safety_target'] == 0:
            summary['warnings'].append('NO_POLICY_DEFAULT_ZERO')
        summary.update({
            'skipped': False, 'share_policy': share_policy,
            'uom_id': uom, 'on_hand': on_hand,
            'avg_daily_sales_7d': daily,
            'display_target': targets['display_target'],
            'safety_target': targets['safety_target'],
            'actions': actions,
            'reservation_keys': {
                'display': self._buffer_key(
                    'display', policy_id, location_id, item_id, uom),
                'safety': self._buffer_key(
                    'safety', policy_id, location_id, item_id, uom),
            },
        })
        return summary

    # ------------------------------------------------------------------
    # 预占对账（§4.2.4 策略预占对账）
    # ------------------------------------------------------------------
    def _write_drift_audit(self, location_id: int, item_id: int,
                           drift: Dict[str, Any]) -> None:
        if not table_has_column(self.ds, 'audit_logs', 'action'):
            return
        try:
            self.ds.execute(
                'INSERT INTO audit_logs (created_by, updated_by, '
                'log_category, log_level, object_type, object_id, action, '
                'field_name, old_value, new_value, extra_data, created_at) '
                "VALUES (?, ?, 'business', 'WARN', 'inventory_policy', ?, "
                "'INVENTORY_POLICY_DRIFT', ?, ?, ?, ?, ?)",
                [drift.get('actor'), drift.get('actor'), location_id,
                 'stock_display/stock_safety',
                 dumps_json(drift.get('expected')),
                 dumps_json(drift.get('actual')),
                 dumps_json({'item_id': item_id,
                             'location_id': location_id,
                             'reason': drift.get('reason')}),
                 now()])
        except Exception:  # noqa: BLE001 - 告警落库失败不阻断对账
            pass

    def _expected_snapshot(self, location_id: int, item_id: int,
                           channel: str = 'retail',
                           on_date: Any = None) -> Dict[str, Any]:
        resolved = self.resolve_policy(
            channel=channel, location_id=location_id, item_id=item_id,
            on_date=on_date)
        profile = resolved.get('profile')
        if not profile or str(profile.get('share_policy') or '') != 'shared' \
                or str(profile.get('status') or '') != 'active':
            return {'resolved': resolved, 'skipped': True,
                    'expected': {'display': 0.0, 'safety': 0.0},
                    'keys': {}, 'on_hand': 0.0}
        org_id = _resolve_org_id(self.ds, location_id)
        on_hand = self._sum_on_hand(org_id, location_id, item_id)
        daily = self._avg_daily_sales_7d(location_id, item_id)
        targets = self.compute_buffer_targets(resolved, on_hand, daily)
        uom = self._base_uom(item_id)
        policy_id = resolved.get('top_policy_id') or 0
        return {
            'resolved': resolved, 'skipped': False,
            'expected': {'display': targets['display_target'],
                         'safety': targets['safety_target']},
            'keys': {
                'display': self._buffer_key(
                    'display', policy_id, location_id, item_id, uom),
                'safety': self._buffer_key(
                    'safety', policy_id, location_id, item_id, uom),
            },
            'on_hand': on_hand, 'uom_id': uom, 'org_id': org_id,
            'profile': profile,
        }

    def reconcile_reservations(self, location_ids: Sequence[int] = None,
                               item_ids: Sequence[int] = None,
                               channel: str = 'retail', on_date: Any = None,
                               dry_run: bool = False, actor: str = None,
                               trigger: str = 'reconcile') -> Dict[str, Any]:
        """对账期望缓冲与现有有效预占；差异自动修正并落 INVENTORY_POLICY_DRIFT 告警。"""
        loc_ids: List[int] = [as_int(x) for x in (location_ids or []) if as_int(x)]
        item_id_list: List[int] = [as_int(x) for x in (item_ids or []) if as_int(x)]
        if not loc_ids:
            profiles = scoped_rows(
                self.ds,
                'SELECT location_id FROM location_fulfillment_profiles '
                "WHERE status = 'active' AND share_policy = 'shared' "
                'ORDER BY location_id',
                [], 'location_fulfillment_profiles')
            loc_ids = [as_int(row.get('location_id')) for row in profiles]
        pairs: List[tuple] = []
        for loc_id in loc_ids:
            if item_id_list:
                for item_id in item_id_list:
                    pairs.append((loc_id, item_id))
                continue
            clause, extra = tenant_clause(self.ds, 'inventory_reservations')
            found = rows(
                self.ds,
                'SELECT DISTINCT location_id, item_id FROM inventory_reservations '
                'WHERE location_id = ? AND demand_object_type IN '
                "('stock_display', 'stock_safety') AND "
                + self._active_reservation_clause() + clause,
                [loc_id, now()] + extra)
            items = {as_int(row.get('item_id')) for row in found}
            clause2, extra2 = tenant_clause(self.ds, 'inventory_balances')
            found2 = rows(
                self.ds,
                'SELECT DISTINCT item_id FROM inventory_balances '
                'WHERE location_id = ? AND qty_on_hand <> 0' + clause2,
                [loc_id] + extra2)
            items.update(as_int(row.get('item_id')) for row in found2)
            for item_id in sorted(x for x in items if x):
                pairs.append((loc_id, item_id))

        checked = 0
        drifts: List[Dict[str, Any]] = []
        for loc_id, item_id in pairs:
            checked += 1
            snapshot = self._expected_snapshot(
                loc_id, item_id, channel=channel, on_date=on_date)
            current = self._current_buffers(loc_id, item_id)
            actual = {'display': 0.0, 'safety': 0.0}
            stale_keys = []
            for row in current:
                demand = str(row.get('demand_object_type') or '')
                key = str(row.get('reservation_key') or '')
                qty = max(0.0, as_float(row.get('qty_reserved')) -
                          as_float(row.get('qty_fulfilled')))
                if demand == 'stock_display':
                    actual['display'] += qty
                elif demand == 'stock_safety':
                    actual['safety'] += qty
                expected_key = snapshot['keys'].get(
                    'display' if demand == 'stock_display' else 'safety')
                if snapshot.get('skipped') or not expected_key or key != expected_key:
                    stale_keys.append(row)
            expected = snapshot['expected']
            drift_reasons = []
            if (abs(actual['display'] - expected['display']) > 1e-6 or
                    abs(actual['safety'] - expected['safety']) > 1e-6):
                drift_reasons.append('QTY_MISMATCH')
            if stale_keys:
                drift_reasons.append('STALE_KEY')
            if drift_reasons:
                entry = {
                    'location_id': loc_id, 'item_id': item_id,
                    'expected': expected, 'actual': actual,
                    'reason': ','.join(drift_reasons),
                    'dry_run': dry_run,
                }
                drifts.append(entry)
                if not dry_run:
                    refresh = self.refresh_buffers(
                        location_id=loc_id, item_id=item_id, channel=channel,
                        on_date=on_date, actor=actor, trigger=trigger)
                    entry['fixed'] = True
                    entry['refresh_actions'] = refresh.get('actions')
                entry['actor'] = actor
                self._write_drift_audit(loc_id, item_id, entry)
        return {
            'checked': checked,
            'drift_count': len(drifts),
            'drifts': drifts,
            'dry_run': dry_run,
            'trigger': trigger,
        }

    def reconcile_after_count(self, org_id: int, location_id: int,
                              item_id: int, channel: str = 'retail',
                              on_date: Any = None, actor: str = None,
                              trigger: str = 'calibration') -> Dict[str, Any]:
        """盘点/调整完成后校准：重算展示锁/安全缓冲并返回修正结果。"""
        return self.refresh_buffers(
            org_id=org_id, location_id=location_id, item_id=item_id,
            channel=channel, on_date=on_date, actor=actor, trigger=trigger)
