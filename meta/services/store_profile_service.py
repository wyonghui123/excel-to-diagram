# -*- coding: utf-8 -*-
"""零售 D11 · R1 门店经营属性服务。

依据: docs/specs/spec-retail-module-scope-2026-12-13.md §4.4.1 / §12.3

口径:
  · 门店 = ``locations`` 中 ``warehouse_role='store'`` 的行（D-R1），其它角色 / 停用地点拒绝；
  · ``store_profile`` 一店一条（UNIQUE(tenant_id, location_id)），重复创建报
    ``STORE_PROFILE_DUPLICATE``；
  · ``location_id`` 创建后不可改（换门店 = 新建 profile），避免历史班次 / 钱箱错挂；
  · ``price_control_mode='store_range'`` 时 ``min_margin_pct`` / ``max_discount_pct``
    至少填一项（D-R11）；
  · 营业日切点 ``day_cutoff_time`` 是 ``business_date`` 的唯一声明点（D-R17），
    本服务只校验格式，业务日换算见 ``store_shift_service.resolve_business_date``；
  · 负库存开关不落本表（D-R12），读 ``allow_negative_stock`` 控制参数；
  · 「此刻能否开单」只有一个判定入口 ``is_store_open``（D-R31 / SSOT #1）：
    profile 状态 ∧ 该营业日营业日历，开班 / 建交易 / 日结共用。
"""
from __future__ import annotations

import re
import sqlite3
from typing import Any, Dict, Optional

from meta.core.coercion import as_int
from meta.services.retail_common import (
    RetailError, date_key, now, resolve_business_date, scoped_rows, tenant_id,
    transaction_scope,
)

PROFILE_TABLE = 'store_profiles'
LOCATION_TABLE = 'locations'
CALENDAR_TABLE = 'store_calendars'

STORE_ROLE = 'store'
LOCATION_ACTIVE = 'active'
PROFILE_ACTIVE = 'active'

FRANCHISE_TYPES = frozenset({'direct', 'franchise', 'joint'})
PRICE_CONTROL_MODES = frozenset({'central', 'store_editable', 'store_range'})
PROFILE_STATUSES = frozenset({PROFILE_ACTIVE, 'suspended', 'closed'})
CALENDAR_BLOCKED_STATUSES = frozenset({'closed', 'holiday'})

FK_COLUMNS = (
    'manager_employee_id', 'default_rate_table_id',
    'default_tax_classification_id',
)

_CUTOFF_RE = re.compile(r'^([01][0-9]|2[0-3]):[0-5][0-9](:[0-5][0-9])?$')


def _strict_float(value: Any, code: str, field_name: str) -> Optional[float]:
    """空值返回 None；非数字 / 无法转换报错（不静默丢弃非法输入）。"""
    if value is None or value == '':
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        raise RetailError(code, '%s 必须是数字: %r' % (field_name, value),
                          {'field_name': field_name})


class StoreProfileService:
    """门店经营属性维护与「能否开单」前置校验。"""

    def __init__(self, data_source):
        self.ds = data_source

    # ------------------------------------------------------------------ 读
    def get_profile(self, profile_id: Any) -> Optional[Dict[str, Any]]:
        rows = scoped_rows(
            self.ds, 'SELECT * FROM store_profiles WHERE id = ?',
            [profile_id], PROFILE_TABLE)
        return rows[0] if rows else None

    def find_by_location(self, location_id: Any) -> Optional[Dict[str, Any]]:
        rows = scoped_rows(
            self.ds, 'SELECT * FROM store_profiles WHERE location_id = ?',
            [location_id], PROFILE_TABLE)
        return rows[0] if rows else None

    def require_profile(self, location_id: Any) -> Dict[str, Any]:
        """门店必须已配置 profile（R1 验收③：无 profile 不能开班次 / 建交易）。"""
        row = self.find_by_location(location_id)
        if row is None:
            raise RetailError(
                'STORE_PROFILE_MISSING',
                '门店 %s 未配置经营属性，不能开班次 / 建交易' % location_id,
                {'location_id': location_id})
        return row

    def require_active_profile(self, location_id: Any) -> Dict[str, Any]:
        """要求门店可营业；返回 profile（错误码与 ``is_store_open`` 一致）。"""
        verdict = self.is_store_open(location_id)
        if verdict['open']:
            return self.find_by_location(location_id) or {}
        if verdict['reason'] == 'profile_missing':
            raise RetailError(
                'STORE_PROFILE_MISSING',
                '门店 %s 未配置经营属性，不能开班次 / 建交易' % location_id,
                {'location_id': location_id})
        if verdict['reason'] == 'profile_inactive':
            raise RetailError(
                'STORE_PROFILE_INACTIVE',
                '门店 %s 经营状态为 %s，不能开班次'
                % (location_id, verdict['profile_status']),
                {'location_id': location_id,
                 'status': verdict['profile_status']})
        raise RetailError(
            'STORE_NOT_OPEN',
            '门店 %s 营业日 %s 为 %s，当前不可开单'
            % (location_id, verdict['business_date'],
               verdict['calendar_status']),
            {'location_id': location_id,
             'business_date': verdict['business_date'],
             'calendar_status': verdict['calendar_status']})

    def is_store_open(self, location_id: Any, at: Any = None,
                      business_date: Any = None) -> Dict[str, Any]:
        """门店「此刻能否开单」唯一判定（D-R31 / SSOT #1）。

        ``open = profile.status=='active' ∧ 该营业日营业日历未闭店``；
        营业日由 ``store_profile.day_cutoff_time`` 从 ``at`` 换算，调用方已冻结
        营业日时可直接传 ``business_date``。

        返回 ``{open, reason, location_id, profile_status, calendar_status,
        business_date, open_time, close_time}``；``reason`` ∈
        ``profile_missing / profile_inactive / calendar_closed /
        calendar_holiday``。本函数不抛业务错，由调用方据 ``reason`` 决定错误码
        与是否接受 ``force``。
        """
        verdict = {
            'open': False,
            'reason': 'profile_missing',
            'location_id': as_int(location_id),
            'profile_status': None,
            'calendar_status': None,
            'business_date': date_key(business_date) or None,
            'open_time': None,
            'close_time': None,
        }
        profile = self.find_by_location(location_id)
        if profile is None:
            return verdict

        verdict['profile_status'] = str(profile.get('status') or '').strip()
        if not verdict['business_date']:
            verdict['business_date'] = resolve_business_date(
                at, profile.get('day_cutoff_time'))
        calendar = self._calendar_row(location_id, verdict['business_date'])
        if calendar is None:
            verdict['calendar_status'] = 'open'  # 无记录按营业处理
        else:
            verdict['calendar_status'] = str(
                calendar.get('status') or '').strip()
            verdict['open_time'] = calendar.get('open_time')
            verdict['close_time'] = calendar.get('close_time')

        if verdict['profile_status'] != PROFILE_ACTIVE:
            verdict['reason'] = 'profile_inactive'
            return verdict
        if verdict['calendar_status'] in CALENDAR_BLOCKED_STATUSES:
            verdict['reason'] = 'calendar_' + verdict['calendar_status']
            return verdict
        verdict['open'] = True
        verdict['reason'] = None
        return verdict

    # ------------------------------------------------------------ 地点校验
    def assert_store_location(self, location_id: Any) -> Dict[str, Any]:
        """``location`` 必须存在、``warehouse_role='store'`` 且启用。"""
        if location_id in (None, ''):
            raise RetailError('STORE_LOCATION_REQUIRED', '必须指定门店',
                              {'field_name': 'location_id'})
        rows = scoped_rows(
            self.ds,
            'SELECT id, code, name, location_type, warehouse_role, status '
            'FROM locations WHERE id = ?',
            [location_id], LOCATION_TABLE)
        row = rows[0] if rows else None
        if row is None:
            raise RetailError('STORE_LOCATION_NOT_FOUND',
                              '地点不存在: %s' % location_id,
                              {'location_id': location_id})
        if str(row.get('warehouse_role') or '').strip() != STORE_ROLE:
            raise RetailError(
                'STORE_LOCATION_NOT_STORE',
                '地点 %s 不是门店（warehouse_role != store）' % location_id,
                {'location_id': location_id,
                 'warehouse_role': row.get('warehouse_role')})
        if str(row.get('status') or '').strip() != LOCATION_ACTIVE:
            raise RetailError(
                'STORE_LOCATION_INACTIVE',
                '地点 %s 已停用，不能作为门店' % location_id,
                {'location_id': location_id, 'status': row.get('status')})
        return row

    # ------------------------------------------------------------------ 写
    def create_profile(self, payload: Dict[str, Any],
                       actor: Optional[str] = None) -> Dict[str, Any]:
        """新建门店经营属性；一店一条。"""
        payload = dict(payload or {})
        location_id = as_int(payload.get('location_id'))
        self.assert_store_location(location_id)
        if self.find_by_location(location_id) is not None:
            raise RetailError(
                'STORE_PROFILE_DUPLICATE',
                '门店 %s 已配置经营属性（一店一条）' % location_id,
                {'location_id': location_id})

        values = self._validated(payload)
        for column in FK_COLUMNS:
            values[column] = as_int(payload.get(column))
        values.update({
            'location_id': location_id,
            'tenant_id': tenant_id(),
            'created_at': now(),
            'created_by': actor,
        })
        with transaction_scope(self.ds):
            try:
                profile_id = self.ds.insert(PROFILE_TABLE, values)
            except sqlite3.IntegrityError as exc:
                raise RetailError(
                    'STORE_PROFILE_DUPLICATE',
                    '门店 %s 已配置经营属性（一店一条）' % location_id,
                    {'location_id': location_id}) from exc
        return self.get_profile(profile_id) or {}

    def update_profile(self, profile_id: Any, payload: Dict[str, Any],
                       actor: Optional[str] = None) -> Dict[str, Any]:
        """修改经营属性；``location_id`` 不可改。"""
        current = self.get_profile(profile_id)
        if current is None:
            raise RetailError('STORE_PROFILE_NOT_FOUND',
                              '门店经营属性不存在: %s' % profile_id,
                              {'profile_id': profile_id})
        payload = dict(payload or {})
        if ('location_id' in payload
                and as_int(payload.get('location_id'))
                != as_int(current.get('location_id'))):
            raise RetailError(
                'STORE_PROFILE_LOCATION_IMMUTABLE',
                'location_id 创建后不可修改；换门店请新建 profile',
                {'field_name': 'location_id'})

        values = self._validated(payload, current)
        for column in FK_COLUMNS:
            if column in payload:
                values[column] = as_int(payload.get(column))
        values['updated_by'] = actor
        with transaction_scope(self.ds):
            self.ds.update(PROFILE_TABLE, profile_id, values)
        return self.get_profile(profile_id) or {}

    # ---------------------------------------------------------------- 内部
    def _calendar_row(self, store_id: Any,
                      business_date: Any) -> Optional[Dict[str, Any]]:
        rows = scoped_rows(
            self.ds,
            'SELECT status, open_time, close_time FROM store_calendars '
            'WHERE store_id = ? AND date(business_date) = ? '
            'ORDER BY id DESC LIMIT 1',
            [store_id, date_key(business_date)], CALENDAR_TABLE)
        return rows[0] if rows else None

    # ---------------------------------------------------------------- 校验
    def _validated(self, payload: Dict[str, Any],
                   current: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """按「提交值 + 现值」合并后校验，返回可写列（不含业务键）。"""
        merged = dict(current or {})
        merged.update(payload or {})

        franchise_type = str(merged.get('franchise_type') or 'direct').strip()
        if franchise_type not in FRANCHISE_TYPES:
            raise RetailError(
                'STORE_FRANCHISE_TYPE_INVALID',
                '未知门店类型: %r' % merged.get('franchise_type'),
                {'field_name': 'franchise_type'})

        price_control_mode = str(
            merged.get('price_control_mode') or 'central').strip()
        if price_control_mode not in PRICE_CONTROL_MODES:
            raise RetailError(
                'STORE_PRICE_CONTROL_INVALID',
                '未知价格管控模式: %r' % merged.get('price_control_mode'),
                {'field_name': 'price_control_mode'})

        cutoff = str(merged.get('day_cutoff_time') or '00:00').strip()
        if not _CUTOFF_RE.match(cutoff):
            raise RetailError(
                'STORE_DAY_CUTOFF_INVALID',
                '营业日切点格式非法（HH:MM[:SS]）: %r' % cutoff,
                {'field_name': 'day_cutoff_time'})

        min_margin = _strict_float(merged.get('min_margin_pct'),
                                   'STORE_PCT_INVALID', 'min_margin_pct')
        max_discount = _strict_float(merged.get('max_discount_pct'),
                                     'STORE_PCT_INVALID', 'max_discount_pct')
        for field_name, value in (('min_margin_pct', min_margin),
                                  ('max_discount_pct', max_discount)):
            if value is not None and not 0.0 <= value <= 1.0:
                raise RetailError(
                    'STORE_PCT_OUT_OF_RANGE',
                    '%s 必须在 0–1 之间: %r' % (field_name, value),
                    {'field_name': field_name})
        if (price_control_mode == 'store_range'
                and min_margin is None and max_discount is None):
            raise RetailError(
                'STORE_RANGE_BOUNDS_REQUIRED',
                'price_control_mode=store_range 时 min_margin_pct / '
                'max_discount_pct 至少填一项',
                {'field_name': 'price_control_mode'})

        status = str(merged.get('status') or 'active').strip()
        if status not in PROFILE_STATUSES:
            raise RetailError(
                'STORE_PROFILE_STATUS_INVALID',
                '未知门店经营状态: %r' % merged.get('status'),
                {'field_name': 'status'})

        return {
            'franchise_type': franchise_type,
            'price_control_mode': price_control_mode,
            'day_cutoff_time': cutoff,
            'min_margin_pct': min_margin,
            'max_discount_pct': max_discount,
            'status': status,
        }
