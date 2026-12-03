# -*- coding: utf-8 -*-
"""[v445 2026-12-03] 战略合同条款条件触发（P2）。

依据: docs/specs/spec-strategic-contract-2026-12-03.md v1.4 §8.10
      docs/specs/spec-rule-model-scope-2026-12-03.md §9.3.3（M2）

语义:
  · 运行期真源 = ``contract_clause_rules`` 的 active 行（平台 tenant 0 +
    当前租户按 ``rule_key`` 合并，租户优先、``enabled=false`` 显式禁用）；
  · ``when`` 只读合同头字段，支持 >= / > / <= / < / == / != / in；
  · 命中规则的 ``required_clause_codes`` 与合同类型静态强制条款取并集，
    由发布门禁统一校验（缺任一即拒绝）；
  · 非法规则跳过并记 warning，配置缺失降级为空，绝不让配置错误阻断发布；
  · 对外签名 ``load_rules / evaluate / triggered_clause_codes`` 保持不变；
    显式传 ``path`` 时仍按 YAML 读取（种子/运维工具复用）。
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

import yaml

from meta.core.contract_clause_rule_engine import OPS, evaluate_codes, explain_rules
from meta.core.tenant_context import current_tenant_id
from meta.services.contract_clause_rule_service import (
    load_all_rules,
    rules_for_contract,
)

logger = logging.getLogger(__name__)

DEFAULT_RULES_PATH = (
    Path(__file__).resolve().parents[1]
    / 'seeds' / 'strategic_contract_clause_triggers.yaml')


def _valid_rule(rule: Any) -> bool:
    if not isinstance(rule, dict):
        return False
    when = rule.get('when')
    if not isinstance(when, dict):
        return False
    if not str(when.get('field') or '').strip():
        return False
    if when.get('op') not in OPS:
        return False
    if 'value' not in when:
        return False
    codes = rule.get('required_clause_codes')
    if not isinstance(codes, (list, tuple)) or not codes:
        return False
    return all(str(code).strip() for code in codes)


def _load_rules_from_yaml(rule_path: Path) -> List[Dict[str, Any]]:
    """读取 YAML 规则；缺失/解析失败/非法规则均降级为空或跳过。"""
    if not rule_path.exists():
        logger.warning('条款触发规则文件不存在: %s', rule_path)
        return []
    try:
        raw = yaml.safe_load(rule_path.read_text(encoding='utf-8')) or {}
    except (OSError, yaml.YAMLError) as error:
        logger.warning('条款触发规则解析失败 %s: %s', rule_path, error)
        return []

    rules = raw.get('rules') if isinstance(raw, dict) else raw
    if not isinstance(rules, (list, tuple)):
        logger.warning('条款触发规则格式非法（rules 不是列表）: %s', rule_path)
        return []

    valid: List[Dict[str, Any]] = []
    for rule in rules:
        if _valid_rule(rule):
            valid.append(rule)
        else:
            logger.warning('跳过非法条款触发规则 %s: %r', rule_path,
                           (rule or {}).get('id') if isinstance(rule, dict)
                           else rule)
    return valid


def load_rules(path: Optional[Any] = None, *, tenant_id: Optional[int] = None,
               ds: Any = None) -> List[Dict[str, Any]]:
    """加载规则：显式 ``path`` 读 YAML，否则读 DB 平台+租户合并结果。"""
    if path is not None:
        return _load_rules_from_yaml(Path(path))
    try:
        from meta.core.tenant_context import current_tenant_id
        scope = tenant_id if tenant_id is not None else current_tenant_id()
        return [rule.to_rule_dict() for rule in load_all_rules(scope, ds)]
    except Exception as error:  # noqa: BLE001 - 配置读取失败不得阻断发布
        logger.warning('读取合同条款规则失败（按空规则处理）: %s', error)
        return []


def evaluate(contract: Dict[str, Any],
             rules: Iterable[Dict[str, Any]]) -> List[str]:
    """返回命中规则要求的条款编码（去重升序）。"""
    return evaluate_codes(contract, rules)


def triggered_clause_codes(contract: Dict[str, Any],
                           rules: Optional[List[Dict[str, Any]]] = None
                           ) -> List[str]:
    """按合同头取生效规则并求命中条款编码；任何配置问题均返回空列表。"""
    if rules is None:
        try:
            rules = rules_for_contract(contract)
        except Exception as error:  # noqa: BLE001 - 运行期降级为空
            logger.warning('合同条款规则求值降级为空: %s', error)
            rules = []
    return evaluate(contract, rules)


SNAPSHOT_RULE_KEYS = (
    'rule_key', 'source_layer', 'overridden', 'version',
    'matched', 'skipped', 'reason', 'required_clause_codes',
)


def rule_snapshot(contract: Dict[str, Any],
                  rules: Optional[List[Dict[str, Any]]] = None,
                  ds: Any = None) -> Dict[str, Any]:
    """生成发布期规则快照（可复现 explain）。

    内容 = 本次求值使用的规则键/版本/命中结果/所需条款编码。任何配置或求值
    异常均降级为空快照，绝不让规则配置问题阻断发布；快照写入版本行后不可变。
    """
    contract = contract or {}
    raw_tenant = contract.get('tenant_id')
    try:
        tenant_id = int(raw_tenant) if raw_tenant not in (None, '') \
            else current_tenant_id()
    except (TypeError, ValueError):
        tenant_id = current_tenant_id()

    if rules is None:
        try:
            rules = rules_for_contract(contract, ds)
        except Exception as error:  # noqa: BLE001 - 快照降级
            logger.warning('合同条款规则快照降级为空: %s', error)
            rules = []
    try:
        details = explain_rules(contract, rules)
        required = evaluate_codes(contract, rules)
    except Exception as error:  # noqa: BLE001 - 快照降级
        logger.warning('合同条款规则快照求值失败（按空处理）: %s', error)
        details, required = [], []

    return {
        'snapshot_version': 1,
        'tenant_id': tenant_id,
        'contract_type_id': contract.get('contract_type_id'),
        'rules': [{key: item.get(key) for key in SNAPSHOT_RULE_KEYS}
                  for item in details],
        'required_clause_codes': list(required),
        'no_hit_policy': 'allow',
    }