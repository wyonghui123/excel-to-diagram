# -*- coding: utf-8 -*-
"""信用控制参数读取（control_parameter_defs/values）与校验。

参数（唯一默认值真源在本模块，schema YAML/迁移种子保持一致）:
  · credit.enforcement_mode    off / shadow / enforce  默认 shadow
  · credit.no_profile_policy   allow / warn / block    默认 allow
  · credit.rate_type           汇率类型                  默认 spot
  · credit.business_timezone   业务时区                  默认 Asia/Shanghai
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Dict, List

from meta.core.control_parameter_service import ControlParameterResolver
from meta.services.customer_credit.common import (
    CustomerCreditError,
    DEFAULT_TZ,
    parse_date_text,
    today_text,
)

logger = logging.getLogger(__name__)

MODE_OFF = 'off'
MODE_SHADOW = 'shadow'
MODE_ENFORCE = 'enforce'
MODES = (MODE_OFF, MODE_SHADOW, MODE_ENFORCE)

NO_PROFILE_ALLOW = 'allow'
NO_PROFILE_WARN = 'warn'
NO_PROFILE_BLOCK = 'block'
NO_PROFILE_POLICIES = (NO_PROFILE_ALLOW, NO_PROFILE_WARN, NO_PROFILE_BLOCK)

PARAM_ENFORCEMENT_MODE = 'credit.enforcement_mode'
PARAM_NO_PROFILE_POLICY = 'credit.no_profile_policy'
PARAM_RATE_TYPE = 'credit.rate_type'
PARAM_BUSINESS_TIMEZONE = 'credit.business_timezone'

DEFAULTS = {
    PARAM_ENFORCEMENT_MODE: MODE_SHADOW,
    PARAM_NO_PROFILE_POLICY: NO_PROFILE_ALLOW,
    PARAM_RATE_TYPE: 'spot',
    PARAM_BUSINESS_TIMEZONE: DEFAULT_TZ,
}


@dataclass
class CreditSettings:
    enforcement_mode: str = MODE_SHADOW
    no_profile_policy: str = NO_PROFILE_ALLOW
    rate_type: str = 'spot'
    business_timezone: str = DEFAULT_TZ
    warnings: List[str] = field(default_factory=list)

    def mode_allows_all(self) -> bool:
        return self.enforcement_mode in (MODE_OFF, MODE_SHADOW)

    def as_dict(self) -> Dict[str, Any]:
        return {
            'enforcement_mode': self.enforcement_mode,
            'no_profile_policy': self.no_profile_policy,
            'rate_type': self.rate_type,
            'business_timezone': self.business_timezone,
        }


def _validate_tz(name: str) -> str:
    from meta.services.customer_credit.common import is_valid_tz
    return name if is_valid_tz(name) else DEFAULT_TZ


def load_settings(ds) -> CreditSettings:
    """读取并校验信用控制参数；表缺失/解析异常回落显式默认值并记录警告。"""
    settings = CreditSettings()
    try:
        resolver = ControlParameterResolver(ds)
        resolved = resolver.resolve_many(list(DEFAULTS.keys()), {}) or {}
    except Exception as exc:  # noqa: BLE001 - 未迁移控制参数表时沿用默认值
        logger.debug('[customer_credit] 控制参数读取降级: %s', exc)
        return settings

    raw_mode = resolved.get(PARAM_ENFORCEMENT_MODE)
    mode = str(raw_mode).strip().lower() if raw_mode not in (None, '') else MODE_SHADOW
    if mode not in MODES:
        settings.warnings.append(
            'invalid credit.enforcement_mode=%r，回落 shadow' % (raw_mode,))
        mode = MODE_SHADOW
    settings.enforcement_mode = mode

    raw_np = resolved.get(PARAM_NO_PROFILE_POLICY)
    policy = str(raw_np).strip().lower() if raw_np not in (None, '') else NO_PROFILE_ALLOW
    if policy not in NO_PROFILE_POLICIES:
        settings.warnings.append(
            'invalid credit.no_profile_policy=%r，回落 allow' % (raw_np,))
        policy = NO_PROFILE_ALLOW
    settings.no_profile_policy = policy

    raw_rate = resolved.get(PARAM_RATE_TYPE)
    rate_type = str(raw_rate).strip() if raw_rate not in (None, '') else 'spot'
    settings.rate_type = rate_type or 'spot'

    raw_tz = resolved.get(PARAM_BUSINESS_TIMEZONE)
    tz = str(raw_tz).strip() if raw_tz not in (None, '') else DEFAULT_TZ
    checked = _validate_tz(tz)
    if checked != tz:
        settings.warnings.append(
            'invalid credit.business_timezone=%r，回落 %s' % (raw_tz, DEFAULT_TZ))
    settings.business_timezone = checked
    return settings


def resolve_as_of_date(value: Any, settings: CreditSettings) -> str:
    if value in (None, ''):
        return today_text(settings.business_timezone)
    parsed = parse_date_text(value)
    if parsed is None:
        raise CustomerCreditError(
            'CREDIT_INVALID_DATE', 'as_of_date 非法（需 YYYY-MM-DD）: %r' % (value,))
    return parsed.strftime('%Y-%m-%d')


def build_diagnostics(ds, customer_account_id: Any = None,
                      sales_org_id: Any = None) -> Dict[str, Any]:
    """FR-010 诊断：返回当前参数与解析后的档案来源（精确/全局/无）。"""
    settings = load_settings(ds)
    payload: Dict[str, Any] = {
        'mode': settings.enforcement_mode,
        'enforcement_mode': settings.enforcement_mode,
        'no_profile_policy': settings.no_profile_policy,
        'rate_type': settings.rate_type,
        'business_timezone': settings.business_timezone,
        'settings': settings.as_dict(),
        'warnings': list(settings.warnings),
        'profile_resolution': {'source': 'NOT_REQUESTED'},
    }
    if customer_account_id not in (None, ''):
        resolved: Dict[str, Any] = {
            'customer_account_id': (int(customer_account_id)
                                    if str(customer_account_id).lstrip('-').isdigit()
                                    else customer_account_id),
            'sales_org_id': (int(sales_org_id)
                             if sales_org_id not in (None, '')
                             and str(sales_org_id).lstrip('-').isdigit()
                             else sales_org_id),
            'source': 'NONE',
            'scope': 'NONE',
            'profile_id': None,
        }
        try:
            from meta.services.customer_credit.profile_service import ProfileService
            resolution = ProfileService(ds).resolve_profile(
                customer_account_id, sales_org_id)
            profile = resolution.get('profile')
            scope = resolution.get('scope') or 'NONE'
            resolved.update({
                'source': scope,
                'scope': scope,
                'scope_key': resolution.get('scope_key'),
                'profile_id': resolution.get('profile_id'),
                'credit_status': (profile or {}).get('credit_status'),
                'control_strength': (profile or {}).get('control_strength'),
                'credit_currency_id': (profile or {}).get('credit_currency_id'),
            })
        except Exception as exc:  # noqa: BLE001 - 诊断接口不因解析失败抛错
            resolved['source'] = 'ERROR'
            resolved['error'] = str(exc)
        payload['profile_resolution'] = resolved
    return payload


__all__ = [
    'CreditSettings', 'load_settings', 'resolve_as_of_date', 'build_diagnostics',
    'MODE_OFF', 'MODE_SHADOW', 'MODE_ENFORCE', 'MODES',
    'NO_PROFILE_ALLOW', 'NO_PROFILE_WARN', 'NO_PROFILE_BLOCK',
    'NO_PROFILE_POLICIES', 'DEFAULTS', 'PARAM_ENFORCEMENT_MODE',
    'PARAM_NO_PROFILE_POLICY', 'PARAM_RATE_TYPE', 'PARAM_BUSINESS_TIMEZONE',
]
