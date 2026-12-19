# -*- coding: utf-8 -*-
"""客户信用档案服务：作用域派生 / 解析顺序 / CRUD 守卫 / 删除保护。

作用域:
  · sales_org_id 为空 → scope_key='GLOBAL'（全局档案）
  · sales_org_id 有值 → scope_key='SO:<sales_org_id>'（销售组织档案）
解析顺序: 精确销售组织档案 → GLOBAL 档案 → 无档案（NONE，走 credit.no_profile_policy）。
scope_key 为派生只读字段：客户端回写不一致一律拒绝。
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from meta.core.tenant_sql_guard import tenant_condition
from meta.services.customer_credit.common import (
    CustomerCreditError,
    PROFILE_TABLE,
    CHECK_LOG_TABLE,
    now_text,
    q4,
    to_dec,
)

def _tenant_condition(ds, table: str, prefix: str = '') -> Tuple[str, List[Any]]:
    clause, params = tenant_condition(table, ds, column_prefix=prefix)
    return clause, list(params or [])


def _and_tenant(clause: str) -> str:
    return (' AND ' + clause) if clause else ''


CREDIT_STATUSES = ('normal', 'frozen', 'exempt')
CONTROL_STRENGTHS = ('warn', 'special_approval', 'block')

_WRITABLE_FIELDS = (
    'customer_account_id', 'sales_org_id', 'credit_status',
    'credit_currency_id', 'credit_limit', 'tolerance_pct',
    'single_order_limit', 'overdue_days_threshold', 'control_strength',
    'description', 'next_review_date',
)
_REQUIRED_ON_CREATE = ('customer_account_id', 'credit_currency_id')
_DEFAULTS = {
    'credit_status': 'normal',
    'control_strength': 'block',
    'credit_limit': 0,
    'tolerance_pct': 0,
}


def scope_key_for(sales_org_id: Any) -> str:
    if sales_org_id in (None, ''):
        return 'GLOBAL'
    return 'SO:%s' % int(sales_org_id)


def _as_int(value: Any, name: str, required: bool = False) -> Optional[int]:
    if value in (None, ''):
        if required:
            raise CustomerCreditError(
                'CREDIT_PROFILE_VALIDATION', '%s 必填' % name,
                {'field': name})
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        raise CustomerCreditError(
            'CREDIT_PROFILE_VALIDATION', '%s 必须为整数: %r' % (name, value),
            {'field': name})


def _as_number(value: Any, name: str, *, gte: Optional[Decimal] = None,
               gt: Optional[Decimal] = None) -> Optional[Decimal]:
    if value in (None, ''):
        return None
    try:
        d = to_dec(value)
    except Exception:  # noqa: BLE001
        raise CustomerCreditError(
            'CREDIT_PROFILE_VALIDATION', '%s 必须为数值: %r' % (name, value),
            {'field': name})
    if gte is not None and d < gte:
        raise CustomerCreditError(
            'CREDIT_PROFILE_VALIDATION', '%s 不能小于 %s' % (name, gte),
            {'field': name})
    if gt is not None and d <= gt:
        raise CustomerCreditError(
            'CREDIT_PROFILE_VALIDATION', '%s 必须大于 %s' % (name, gt),
            {'field': name})
    return d


class ProfileService:
    def __init__(self, ds):
        self.ds = ds

    # ------------------------------------------------------------------ 读取/解析
    def get_profile(self, profile_id: Any) -> Optional[Dict[str, Any]]:
        clause, tparams = _tenant_condition(self.ds, PROFILE_TABLE)
        rows = self.ds.query(
            'SELECT * FROM %s WHERE id = ?%s' % (PROFILE_TABLE, _and_tenant(clause)),
            [int(profile_id)] + tparams)
        return rows[0] if rows else None

    def find_profile(self, customer_account_id: Any, scope_key: str
                     ) -> Optional[Dict[str, Any]]:
        clause, tparams = _tenant_condition(self.ds, PROFILE_TABLE)
        rows = self.ds.query(
            'SELECT * FROM %s WHERE customer_account_id = ? AND scope_key = ?%s'
            % (PROFILE_TABLE, _and_tenant(clause)),
            [int(customer_account_id), scope_key] + tparams)
        return rows[0] if rows else None

    def lock_profile(self, profile_id: Any) -> None:
        """锁住档案行（PG: FOR UPDATE；SQLite: 写事务内 no-op UPDATE 取写锁）。"""
        if profile_id in (None, ''):
            return
        from meta.services.customer_credit.common import is_pg_ds
        clause, tparams = _tenant_condition(self.ds, PROFILE_TABLE)
        if is_pg_ds(self.ds):
            self.ds.execute(
                'SELECT id FROM %s WHERE id = ?%s FOR UPDATE'
                % (PROFILE_TABLE, _and_tenant(clause)),
                [int(profile_id)] + tparams)
            return
        # SQLite：写事务内对档案行执行 no-op UPDATE，获取库级写锁并序列化并发检查
        self.ds.execute(
            'UPDATE %s SET updated_at = updated_at WHERE id = ?%s'
            % (PROFILE_TABLE, _and_tenant(clause)),
            [int(profile_id)] + tparams)

    def resolve_profile(self, customer_account_id: Any, sales_org_id: Any,
                        lock: bool = False) -> Dict[str, Any]:
        """解析顺序：精确 SO 档案 → GLOBAL 档案 → 无档案。"""
        cid = _as_int(customer_account_id, 'customer_account_id', required=True)
        sid = _as_int(sales_org_id, 'sales_org_id', required=False)
        profile = None
        scope = 'NONE'
        scope_key = 'GLOBAL'
        if sid is not None:
            scope_key = 'SO:%s' % sid
            profile = self.find_profile(cid, scope_key)
            if profile is not None:
                scope = 'SALES_ORG'
        if profile is None:
            scope_key = 'GLOBAL'
            profile = self.find_profile(cid, 'GLOBAL')
            if profile is not None:
                scope = 'GLOBAL'
        if profile is not None and lock:
            self.lock_profile(profile.get('id'))
            # 锁后重读，确保快照是串行化后的最新行
            refreshed = self.get_profile(profile.get('id'))
            if refreshed is not None:
                profile = refreshed
        return {
            'profile': profile,
            'scope': scope,
            'scope_key': scope_key if profile is not None else 'GLOBAL',
            'profile_id': int(profile['id']) if profile is not None else None,
        }

    # ------------------------------------------------------------------ 校验
    def _validate_scope_key(self, data: Dict[str, Any], derived: str,
                            is_create: bool) -> None:
        if 'scope_key' not in data:
            return
        supplied = data.get('scope_key')
        if supplied in (None, ''):
            return
        if str(supplied) != derived:
            raise CustomerCreditError(
                'CREDIT_PROFILE_INVALID_SCOPE',
                'scope_key 为派生只读字段，客户端不可改写（期望 %s，实际 %s）'
                % (derived, supplied),
                {'field': 'scope_key', 'expected': derived,
                 'actual': str(supplied)})

    def build_validated_data(self, data: Dict[str, Any],
                             old_data: Optional[Dict[str, Any]] = None
                             ) -> Tuple[Dict[str, Any], bool]:
        """校验并归一写入数据；返回 (payload, is_create)。"""
        is_create = old_data is None
        src = {k: v for k, v in (data or {}).items() if k in _WRITABLE_FIELDS or k == 'scope_key'}

        base = {}
        if not is_create:
            base = {k: old_data.get(k) for k in _WRITABLE_FIELDS}
        merged = dict(base)
        merged.update({k: v for k, v in src.items() if k != 'scope_key'})

        if is_create:
            for req in _REQUIRED_ON_CREATE:
                if merged.get(req) in (None, ''):
                    raise CustomerCreditError(
                        'CREDIT_PROFILE_VALIDATION', '%s 必填' % req,
                        {'field': req})
            for key, val in _DEFAULTS.items():
                if merged.get(key) in (None, ''):
                    merged[key] = val

        cid = _as_int(merged.get('customer_account_id'),
                      'customer_account_id', required=True)
        sid = _as_int(merged.get('sales_org_id'), 'sales_org_id',
                      required=False)
        cur = _as_int(merged.get('credit_currency_id'),
                      'credit_currency_id', required=True)
        derived_scope = scope_key_for(sid)
        self._validate_scope_key(src, derived_scope, is_create)

        status = str(merged.get('credit_status') or 'normal').strip()
        if status not in CREDIT_STATUSES:
            raise CustomerCreditError(
                'CREDIT_PROFILE_VALIDATION',
                'credit_status 非法: %r（允许 normal/frozen/exempt）' % status,
                {'field': 'credit_status'})
        strength = str(merged.get('control_strength') or 'block').strip()
        if strength not in CONTROL_STRENGTHS:
            raise CustomerCreditError(
                'CREDIT_PROFILE_VALIDATION',
                'control_strength 非法: %r（允许 warn/special_approval/block）'
                % strength, {'field': 'control_strength'})

        limit = _as_number(merged.get('credit_limit'), 'credit_limit',
                           gte=Decimal('0'))
        tolerance = _as_number(merged.get('tolerance_pct'), 'tolerance_pct',
                               gte=Decimal('0'))
        single = _as_number(merged.get('single_order_limit'),
                            'single_order_limit', gt=Decimal('0'))
        overdue = _as_number(merged.get('overdue_days_threshold'),
                             'overdue_days_threshold', gte=Decimal('0'))
        if overdue is not None and overdue != overdue.to_integral_value():
            raise CustomerCreditError(
                'CREDIT_PROFILE_VALIDATION',
                'overdue_days_threshold 必须为整数天数',
                {'field': 'overdue_days_threshold'})

        payload = {
            'customer_account_id': cid,
            'sales_org_id': sid,
            'scope_key': derived_scope,
            'credit_status': status,
            'credit_currency_id': cur,
            'credit_limit': float(q4(limit if limit is not None else 0)),
            'tolerance_pct': float(q4(tolerance if tolerance is not None else 0)),
            'single_order_limit': (float(q4(single)) if single is not None
                                   else None),
            'overdue_days_threshold': (int(overdue) if overdue is not None
                                       else None),
            'control_strength': strength,
            'description': merged.get('description'),
            'next_review_date': merged.get('next_review_date'),
        }
        return payload, is_create

    def assert_unique(self, payload: Dict[str, Any],
                      exclude_id: Optional[int] = None) -> None:
        clause, tparams = _tenant_condition(self.ds, PROFILE_TABLE)
        rows = self.ds.query(
            'SELECT id FROM %s WHERE customer_account_id = ? AND scope_key = ?%s'
            % (PROFILE_TABLE, _and_tenant(clause)),
            [int(payload['customer_account_id']), payload['scope_key']] + tparams)
        for row in rows:
            if exclude_id is None or int(row['id']) != int(exclude_id):
                raise CustomerCreditError(
                    'CREDIT_PROFILE_DUPLICATE',
                    '客户 %s 在作用域 %s 已存在信用档案'
                    % (payload['customer_account_id'], payload['scope_key']),
                    {'customer_account_id': int(payload['customer_account_id']),
                     'scope_key': payload['scope_key'],
                     'existing_profile_id': int(row['id'])})

    # ------------------------------------------------------------------ 写
    def create_profile(self, data: Dict[str, Any]) -> Dict[str, Any]:
        payload, _ = self.build_validated_data(data, None)
        self.assert_unique(payload)
        payload['created_at'] = now_text()
        payload['updated_at'] = now_text()
        new_id = self.ds.insert(PROFILE_TABLE, payload)
        return self.get_profile(new_id)

    def update_profile(self, profile_id: Any, data: Dict[str, Any]
                       ) -> Dict[str, Any]:
        old = self.get_profile(profile_id)
        if old is None:
            raise CustomerCreditError(
                'CREDIT_PROFILE_NOT_FOUND', '信用档案不存在: %s' % profile_id)
        payload, _ = self.build_validated_data(data, old)
        self.assert_unique(payload, exclude_id=int(old['id']))
        payload['updated_at'] = now_text()
        sets = ', '.join('%s = ?' % k for k in payload)
        clause, tparams = _tenant_condition(self.ds, PROFILE_TABLE)
        self.ds.execute(
            'UPDATE %s SET %s WHERE id = ?%s'
            % (PROFILE_TABLE, sets, _and_tenant(clause)),
            tuple(payload.values()) + (int(old['id']),) + tuple(tparams))
        return self.get_profile(old['id'])

    def delete_profile(self, profile_id: Any) -> bool:
        old = self.get_profile(profile_id)
        if old is None:
            raise CustomerCreditError(
                'CREDIT_PROFILE_NOT_FOUND', '信用档案不存在: %s' % profile_id)
        from meta.services.customer_credit.common import table_exists
        if table_exists(self.ds, CHECK_LOG_TABLE):
            log_clause, log_tparams = _tenant_condition(self.ds, CHECK_LOG_TABLE)
            rows = self.ds.query(
                'SELECT COUNT(*) AS cnt FROM %s WHERE profile_id = ?%s'
                % (CHECK_LOG_TABLE, _and_tenant(log_clause)),
                [int(old['id'])] + log_tparams)
            count = int((rows[0] or {}).get('cnt') or 0) if rows else 0
            if count > 0:
                raise CustomerCreditError(
                    'CREDIT_PROFILE_REFERENCED',
                    '信用档案已产生 %d 条检查日志，禁止删除；请改用 frozen/exempt 状态'
                    % count,
                    {'profile_id': int(old['id']), 'check_log_count': count})
        clause, tparams = _tenant_condition(self.ds, PROFILE_TABLE)
        self.ds.execute(
            'DELETE FROM %s WHERE id = ?%s' % (PROFILE_TABLE, _and_tenant(clause)),
            [int(old['id'])] + tparams)
        return True

    # ------------------------------------------------------------------ 派生
    @staticmethod
    def effective_limit(profile: Optional[Dict[str, Any]]) -> Optional[Decimal]:
        if not profile:
            return None
        base = to_dec(profile.get('credit_limit') or 0)
        tol = to_dec(profile.get('tolerance_pct') or 0)
        return q4(base * (Decimal('1') + tol / Decimal('100')))

    @staticmethod
    def snapshot(profile: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        if not profile:
            return {}
        keys = (
            'id', 'customer_account_id', 'sales_org_id', 'scope_key',
            'credit_status', 'credit_currency_id', 'credit_limit',
            'tolerance_pct', 'single_order_limit', 'overdue_days_threshold',
            'control_strength',
        )
        return {k: profile.get(k) for k in keys}


__all__ = [
    'ProfileService', 'scope_key_for', 'CREDIT_STATUSES',
    'CONTROL_STRENGTHS',
]
