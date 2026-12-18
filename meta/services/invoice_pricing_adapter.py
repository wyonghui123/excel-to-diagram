# -*- coding: utf-8 -*-
"""销售发票定价模式适配器 —— 控制参数解析 + 复制策略（对标 SAP 复制控制）。

依据:
  docs/specs/sales-invoice-pricing-spec-2026-11-10.md §3 FR-005
  §9.3.2（枚举与控制参数）/ NFR-005（禁止服务内写模式字面量分支）

三层一致:
  · 枚举字典 `enum_types.billing_pricing_mode` —— 值域真源
  · 控制参数 `control_parameter_def/values` —— 配置真源（类型级 / 组织级）
  · `customer_invoices.billing_pricing_mode` —— 建单快照（只读）

本模块是「配置 → 快照」的唯一解析入口：业务服务不得自行比较模式字符串，
只调用 `resolve_billing_pricing_mode()` 取码、`resolve_copy_strategy()` 取动作。
"""

import logging
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

PARAM_DEF_TABLE = 'control_parameter_defs'
PARAM_VALUE_TABLE = 'control_parameter_values'
PARAM_CODE = 'billing_pricing_mode'

#: M9d-4b 切换门禁：新旧语义审计报告通过并完成种子/夹具对齐后置 True。
BILLING_PRICING_MODE_SWITCH_APPROVED = False

#: 平台默认（与 v244 控制参数 default_value 一致）
DEFAULT_MODE = 'copy_frozen_redetermine_tax'
#: 历史发票回填值（is_system，不可手工选择）
LEGACY_MODE = 'legacy'

#: 模式 → 复制策略；键集合必须与枚举 `billing_pricing_mode` 值域一致
COPY_STRATEGIES = {
    'copy_frozen': {
        'sap_control': 'D', 'copy_net': True, 'copy_tax': True,
        'reprice': 'none', 'scale_update': False,
    },
    'copy_scale_update': {
        'sap_control': 'A', 'copy_net': True, 'copy_tax': True,
        'reprice': 'none', 'scale_update': True,
    },
    'copy_reprice_all': {
        'sap_control': 'B', 'copy_net': False, 'copy_tax': False,
        'reprice': 'all', 'scale_update': False,
    },
    'copy_manual_reprice_rest': {
        'sap_control': 'C', 'copy_net': False, 'copy_tax': False,
        'reprice': 'except_manual', 'scale_update': False,
    },
    'copy_frozen_redetermine_tax': {
        'sap_control': 'G', 'copy_net': True, 'copy_tax': False,
        'reprice': 'none', 'scale_update': False,
    },
    'legacy': {
        'sap_control': None, 'copy_net': True, 'copy_tax': True,
        'reprice': 'none', 'scale_update': False,
    },
}


def _clean(value: Any) -> str:
    return str(value or '').strip()


def _resolver_candidates(ds) -> Tuple[Any, Dict[str, Any]]:
    """经控制参数解析 owner 读取定义 + active 取值（不手写 SQL）。"""
    if ds is None:
        return None, {'defined': False, 'rows': [], 'hit': None,
                      'default_value': None}
    from meta.core.control_parameter_service import ControlParameterResolver
    from meta.core.parameter_reader import parameter_data_source

    resolver = ControlParameterResolver(parameter_data_source(ds))
    try:
        info = resolver.candidates(PARAM_CODE, {})
    except Exception as exc:  # noqa: BLE001 - 元数据表缺失 / 查询失败按未配置处理
        logger.debug('[invoice_pricing] 读取控制参数失败（按未配置处理）: %s', exc)
        info = {'defined': False, 'rows': [], 'hit': None,
                'default_value': None}
    return resolver, info or {}


def _fallback_of(info: Dict[str, Any], default: Optional[str]) -> str:
    fallback = _clean(default) or DEFAULT_MODE
    if not info.get('defined'):
        return fallback
    configured = _clean(info.get('default_value'))
    return configured or fallback


def _legacy_value(rows: List[Dict[str, Any]], document_type_id: Any,
                  org_id: Any) -> Optional[str]:
    """旧语义（切换前默认）：rank 越大越优先，且组织 +2 / 类型 +1 加分。"""
    best_value, best_score = None, -1
    for row in rows:
        if str(row.get('status') or 'active').lower() != 'active':
            continue
        row_org = row.get('org_id')
        row_type = row.get('document_type_id')
        if row_org is not None and (
                org_id is None or str(row_org) != str(org_id)):
            continue
        if row_type is not None and str(row_type) != str(document_type_id or ''):
            continue
        value = _clean(row.get('value'))
        if value not in COPY_STRATEGIES:
            logger.warning('[invoice_pricing] 忽略未知定价模式取值 %s', value)
            continue
        try:
            rank = int(row.get('specificity_rank') or 0)
        except (TypeError, ValueError):
            rank = 0
        score = rank * 10
        if row_org is not None:
            score += 2
        if row_type is not None:
            score += 1
        if score > best_score:
            best_value, best_score = value, score
    return best_value


def _canonical_value(resolver, rows: List[Dict[str, Any]],
                     document_type_id: Any, org_id: Any) -> Optional[str]:
    """canonical 语义：resolver 行序（租户优先 → rank 升序 → id 升序）+ 维度匹配。"""
    dims: Dict[str, Any] = {}
    if org_id is not None and _clean(org_id):
        dims['org_id'] = org_id
    if document_type_id is not None and _clean(document_type_id):
        dims['document_type_id'] = document_type_id
    for row in rows:
        if str(row.get('status') or 'active').lower() != 'active':
            continue
        if not resolver._matches(row, dims):
            continue
        value = _clean(row.get('value'))
        if value not in COPY_STRATEGIES:
            logger.warning('[invoice_pricing] 忽略未知定价模式取值 %s', value)
            continue
        return value
    return None


def resolve_billing_pricing_mode(ds, document_type_id: Any = None,
                                 org_id: Any = None,
                                 default: Optional[str] = None) -> str:
    """解析建单时使用的定价模式码。

    切换前（``BILLING_PRICING_MODE_SWITCH_APPROVED=False``）保持旧语义：
    组织 + 发票类型 > 仅组织 > 仅发票类型 > 全局，`specificity_rank` 越大越优先。
    审计报告通过并切换后使用 ``ControlParameterResolver`` 的 canonical 语义：
    rank 升序、id 升序、租户优先（通配维度不加分）。

    未配置 / 元数据表缺失 / 取值不在值域内 → 回落，不抛错（FR-005 验收）。
    """
    _resolver, info = _resolver_candidates(ds)
    fallback = _fallback_of(info, default)
    if not info.get('defined'):
        return fallback
    rows = list(info.get('rows') or [])
    if BILLING_PRICING_MODE_SWITCH_APPROVED:
        value = _canonical_value(_resolver, rows, document_type_id, org_id)
    else:
        value = _legacy_value(rows, document_type_id, org_id)
    return value or fallback


def billing_pricing_mode_semantic_report(ds) -> Dict[str, Any]:
    """M9d-4b 只读语义审计：列出 active 行并对照旧/新口径在关键上下文的结果。"""
    resolver, info = _resolver_candidates(ds)
    fallback_default = _fallback_of(info, None)
    rows = [
        dict(row) for row in (info.get('rows') or [])
        if str(row.get('status') or 'active').lower() == 'active'
    ]
    contexts = {(None, None)}
    for row in rows:
        org = row.get('org_id')
        doc = row.get('document_type_id')
        if org is not None or doc is not None:
            contexts.add((org, doc))
    differences: List[Dict[str, Any]] = []
    for org, doc in sorted(contexts, key=lambda item: (str(item[0]), str(item[1]))):
        legacy = _legacy_value(rows, doc, org) or fallback_default
        canonical = _canonical_value(resolver, rows, doc, org) or fallback_default
        if legacy != canonical:
            differences.append({
                'org_id': org,
                'document_type_id': doc,
                'legacy': legacy,
                'canonical': canonical,
            })
    return {
        'gate': ('canonical' if BILLING_PRICING_MODE_SWITCH_APPROVED
                 else 'legacy'),
        'switch_approved': bool(BILLING_PRICING_MODE_SWITCH_APPROVED),
        'defined': bool(info.get('defined')),
        'default_value': info.get('default_value'),
        'rows': [
            {
                'id': row.get('id'),
                'org_id': row.get('org_id'),
                'document_type_id': row.get('document_type_id'),
                'specificity_rank': row.get('specificity_rank'),
                'value': row.get('value'),
            }
            for row in rows
        ],
        'differences': differences,
        'safe_to_switch': not differences,
        'legacy_semantics': 'score = rank*10 + org(2) + type(1); higher wins',
        'canonical_semantics': 'tenant preference, rank asc, id asc; no scope bonus',
    }


def validate_pricing_mode(mode: Any) -> str:
    """校验并存快照：未知取值回落平台默认（防止脏配置写入单据）。"""
    value = _clean(mode)
    if not value or value not in COPY_STRATEGIES:
        if value:
            logger.warning('[invoice_pricing] 非法定价模式快照 %s，回落默认', value)
        return DEFAULT_MODE
    return value


def resolve_copy_strategy(mode: Any) -> Dict[str, Any]:
    """返回模式的复制动作描述（只读副本，调用方不得改写常量）。"""
    value = _clean(mode)
    strategy = COPY_STRATEGIES.get(value)
    if strategy is None:
        logger.warning('[invoice_pricing] 未知定价模式 %s，按默认策略处理', value)
        strategy = COPY_STRATEGIES[DEFAULT_MODE]
    return dict(strategy)