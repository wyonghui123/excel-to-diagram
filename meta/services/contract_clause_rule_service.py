# -*- coding: utf-8 -*-
"""[M2 2026-12-03] 合同条款规则服务（spec-rule-model-scope §9.3.3）。

对外唯一入口：
  · ``effective_rules(tenant_id, contract_type_id, on_date, ds=None)``
    平台 / 租户合并后的生效规则，带**请求级缓存**；
  · ``load_all_rules(tenant_id, ds=None)``
    合并后的全部启用规则（不做合同类型/有效期过滤），供旧接口兼容；
  · ``rules_for_contract(contract, ds=None)``
    按合同头字段推导租户、合同类型与生效日，返回可直接求值的规则字典。

缓存失效：发布 / 回滚写路径必须调用 ``invalidate_effective_rules_cache()``；
缓存键含租户，禁止跨租户共享。
"""
from __future__ import annotations

import logging
from collections import OrderedDict
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Tuple

from meta.core.contract_clause_rule_engine import (
    EffectiveClauseRule,
    effective_rules as _engine_effective_rules,
    evaluate_codes,
    explain_rules,
    load_active_rows,
    merge_rows,
)
from meta.core.datasource import get_platform_data_source
from meta.core.tenant_context import current_tenant_id

logger = logging.getLogger(__name__)

_CACHE: 'OrderedDict[Tuple[Any, ...], List[EffectiveClauseRule]]' = \
    OrderedDict()
_CACHE_MAX = 128


def invalidate_effective_rules_cache() -> None:
    """发布 / 回滚后清空请求级缓存（跨租户同时失效）。"""
    _CACHE.clear()


def _as_date(value: Any) -> Optional[date]:
    if value is None or value == '':
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return datetime.fromisoformat(str(value).strip()[:10]).date()
    except ValueError:
        return None


def _cache_token(ds: Any) -> Any:
    return id(ds) if ds is not None else 'platform'


def _resolve_ds(ds: Any) -> Any:
    if ds is not None:
        return ds
    try:
        return get_platform_data_source()
    except Exception as error:  # noqa: BLE001 - 配置缺失按空规则降级
        logger.warning('获取数据源失败（按空规则处理）: %s', error)
        return None


def effective_rules(tenant_id: int, contract_type_id: Any = None,
                    on_date: Any = None, ds: Any = None
                    ) -> List[EffectiveClauseRule]:
    """平台 + 租户合并后的生效规则（按合同类型与有效期过滤）。"""
    target_date = _as_date(on_date) or date.today()
    wanted_type = None if contract_type_id in (None, '') \
        else int(contract_type_id)
    data_source = _resolve_ds(ds)
    key = (int(tenant_id), wanted_type, target_date.isoformat(),
           _cache_token(ds))
    cached = _CACHE.get(key)
    if cached is not None:
        _CACHE.move_to_end(key)
        return list(cached)

    result = _engine_effective_rules(
        tenant_id, wanted_type, target_date, data_source)
    _CACHE[key] = result
    if len(_CACHE) > _CACHE_MAX:
        _CACHE.popitem(last=False)
    return list(result)


def load_all_rules(tenant_id: int, ds: Any = None
                   ) -> List[EffectiveClauseRule]:
    """合并后的全部启用规则，不做合同类型 / 有效期过滤。"""
    data_source = _resolve_ds(ds)
    rows = load_active_rows(data_source, tenant_id)
    merged = merge_rows(rows, tenant_id)
    return [rule for rule in merged if rule.enabled]


def _contract_date(contract: Dict[str, Any]) -> date:
    for key in ('effective_from', 'sign_date', 'created_at'):
        parsed = _as_date(contract.get(key))
        if parsed is not None:
            return parsed
    return date.today()


def rules_for_contract(contract: Dict[str, Any],
                       ds: Any = None) -> List[Dict[str, Any]]:
    """按合同头推导租户 / 合同类型 / 生效日，返回求值用规则字典。"""
    contract = contract or {}
    raw_tenant = contract.get('tenant_id')
    if raw_tenant in (None, ''):
        tenant_id = current_tenant_id()
    else:
        try:
            tenant_id = int(raw_tenant)
        except (TypeError, ValueError):
            tenant_id = current_tenant_id()
    rules = effective_rules(
        tenant_id, contract.get('contract_type_id'),
        _contract_date(contract), ds)
    return [rule.to_rule_dict() for rule in rules]


def evaluate_contract(contract: Dict[str, Any], rules: Optional[List] = None,
                      ds: Any = None) -> List[str]:
    """返回合同命中的条款编码（缺省时按合同头自动取生效规则）。"""
    resolved = rules if rules is not None else rules_for_contract(contract, ds)
    return evaluate_codes(contract, resolved)


def explain_contract(contract: Dict[str, Any],
                     rules: Optional[List] = None,
                     ds: Any = None) -> List[Dict[str, Any]]:
    """逐条输出合同命中解释（供规则中心 explain / 发布门禁复用）。"""
    resolved = rules if rules is not None else rules_for_contract(contract, ds)
    return explain_rules(contract, resolved)