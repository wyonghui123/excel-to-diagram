# -*- coding: utf-8 -*-
"""收入证明取数端口（P1-K13 / P1 §4.6）。

依据: docs/specs/spec-hcm-self-service-portal-p1-2026-12-10.md §4.6 / §10

口径:
  · P1 只注册 ``none``：未配置或未知配置一律 fail-closed（目录不可用 + 提交 422）。
  · ``fetch()`` 只在履约渲染期调用；返回的金额仅进入制品 HTML，
    不写 payload、不写 ``person_documents``、不发事件。
  · 端口不建薪资表、不做薪资计算；真实数据源由后续阶段注册实现。
"""

from dataclasses import dataclass
from typing import Optional

PROVIDER_PARAM = 'hcm.income_cert.provider'
DEFAULT_PROVIDER = 'none'


class IncomeSourceUnavailable(RuntimeError):
    """收入数据源不可用（API 层映射 422 SELF_INCOME_SOURCE_UNAVAILABLE）。"""


@dataclass(frozen=True)
class IncomeStatement:
    """收入证明取数结果（渲染期一次性使用，不落库）。"""

    period_start: str
    period_end: str
    months: int
    currency: str
    monthly_taxable_amount: str


class IncomeStatementProvider:
    """收入数据源端口：``is_available`` 决定目录项可用性。"""

    name = DEFAULT_PROVIDER

    def is_available(self) -> bool:
        return False

    def fetch(self, ds, *, party_id: int, period_start, period_end
              ) -> Optional[IncomeStatement]:
        raise IncomeSourceUnavailable('收入数据源未接入')


class NoneIncomeProvider(IncomeStatementProvider):
    """未接入数据源：目录不可用，``fetch`` 恒返回 ``None``。"""

    name = 'none'

    def fetch(self, ds, *, party_id: int, period_start, period_end
              ) -> Optional[IncomeStatement]:
        return None


#: provider code → 实现类（P1 只注册 none）
_PROVIDERS = {'none': NoneIncomeProvider}


def get_income_provider(ds) -> IncomeStatementProvider:
    """按控制参数解析 provider；未知值一律回落 ``none``（不静默换源）。"""
    from meta.core.parameter_reader import read_parameter

    raw = str(read_parameter(ds, PROVIDER_PARAM, DEFAULT_PROVIDER) or '')
    factory = _PROVIDERS.get(raw.strip().lower())
    return factory() if factory else NoneIncomeProvider()


__all__ = [
    'DEFAULT_PROVIDER',
    'IncomeSourceUnavailable',
    'IncomeStatement',
    'IncomeStatementProvider',
    'NoneIncomeProvider',
    'PROVIDER_PARAM',
    'get_income_provider',
]