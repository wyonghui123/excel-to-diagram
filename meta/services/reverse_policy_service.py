"""逆向契约（reverse_policy）解析与校验。

语义（docs/specs/spec-sales-return-receipt-2026-11-18.md §3.5）:
  - 冲销（红字, mode=reversal）：新单据输入全部可由蓝字推导，默认具备，仅登记；
  - 退货（mode=return）：存在不可推导的自由参数，需 1 份契约 + 段间 doc_flow_rule。

服务层只通过 `resolve_reverse_contract(line_bo, source_doc_type)` 取契约，
禁止在服务代码中写 `if source_doc_type == 'sales_return'` 这类实例分支。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, NamedTuple, Optional

import yaml

POLICY_PATH = Path(__file__).resolve().parents[1] / "seeds" / "reverse_policy.yaml"

_ALLOWED_TOP_KEYS = {
    "id", "mode", "role", "bo", "line_bo", "doc_type", "source_doc_type", "direction",
    "txn_type", "reference", "limit", "posting", "numbering", "idempotency",
    "edge", "single_source", "consistency", "projections", "party", "reason", "enabled",
}
_ALLOWED_MODES = {"return", "reversal"}
_ALLOWED_DIRECTIONS = {"inbound", "outbound", "reverse"}
_ALLOWED_LIMIT_SOURCES = {
    "reference_line.qty", "posted_qty", "invoiced_qty", "received_qty", "shipment_line.qty",
    "delivery_line.net_arrived_qty",
}
#: 可退量统计口径：posted = 只算已过账（草稿不占额度）
_ALLOWED_LIMIT_BASIS = {"posted", "posted+draft"}
#: 退货原因在抬头还是行级
_ALLOWED_REASON_SCOPES = {"header", "line"}
_ALLOWED_POSTING = {"independent", "compensating"}
_ALLOWED_NUMBERING = {"own", "suffix", "none"}
_ALLOWED_IDEMPOTENCY = {"repeatable", "one_shot"}
_ALLOWED_EDGE_KINDS = {"normal", "counter", "red_ink", "reversal"}

_CACHE: Optional[List[Dict[str, Any]]] = None


def reset_reverse_policy_cache() -> None:
    """测试或热加载时清空缓存。"""
    global _CACHE
    _CACHE = None


def load_reverse_policies(path: Optional[Path] = None) -> List[Dict[str, Any]]:
    """读取契约文件（模块级缓存）。文件缺失时返回空列表，不阻断启动。"""
    global _CACHE
    if path is None and _CACHE is not None:
        return _CACHE
    policy_path = Path(path) if path else POLICY_PATH
    if not policy_path.exists():
        if path is None:
            _CACHE = []
        return []
    with policy_path.open("r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh) or {}
    contracts = raw.get("contracts") or []
    if not isinstance(contracts, list):
        contracts = []
    parsed = [dict(item) for item in contracts if isinstance(item, dict)]
    if path is None:
        _CACHE = parsed
    return parsed


def resolve_reverse_contract(bo: str, source_doc_type: Optional[str],
                             enabled_only: bool = True) -> Optional[Dict[str, Any]]:
    """按行 BO + 类型取契约实例。

    判别键优先 `doc_type`（统一交付对象），缺失时回落 `source_doc_type`（旧对象）。
    `enabled_only=False` 时也返回已登记但 `enabled=false` 的契约，用于区分
    「未登记」与「契约关闭」（R-RV-15）。
    """
    if not source_doc_type:
        return None
    for contract in load_reverse_policies():
        if enabled_only and not contract.get("enabled"):
            continue
        if contract.get("line_bo") != bo:
            continue
        doc_type = contract.get("doc_type") or contract.get("source_doc_type")
        if doc_type != source_doc_type:
            continue
        return contract
    return None


def get_contract_by_role(role: str) -> Optional[Dict[str, Any]]:
    for contract in load_reverse_policies():
        if contract.get("role") == role:
            return contract
    return None


def _lint_str_list(value: Any, name: str, prefix: str) -> List[str]:
    if value is None:
        return []
    if not isinstance(value, list) or not value:
        return ["%s: %s 必须为非空字符串数组" % (prefix, name)]
    if any(not isinstance(item, str) or not item.strip() for item in value):
        return ["%s: %s 必须为非空字符串数组" % (prefix, name)]
    return []


def _lint_limit(limit: Dict[str, Any], prefix: str) -> List[str]:
    errors: List[str] = []
    basis = limit.get("basis")
    if basis is not None and basis not in _ALLOWED_LIMIT_BASIS:
        errors.append("%s: limit.basis 必须属于 %s"
                      % (prefix, sorted(_ALLOWED_LIMIT_BASIS)))
    errors.extend(_lint_str_list(limit.get("group_by"), "limit.group_by", prefix))
    return errors


def _lint_projections(projections: Any, prefix: str) -> List[str]:
    if projections is None:
        return []
    if not isinstance(projections, dict):
        return ["%s: projections 必须是对象" % prefix]
    return _lint_str_list(projections.get("run"), "projections.run", prefix)


def _lint_party(party: Any, prefix: str) -> List[str]:
    if party is None:
        return []
    if not isinstance(party, dict):
        return ["%s: party 必须是对象" % prefix]
    field = party.get("field")
    if not isinstance(field, str) or not field.strip():
        return ["%s: party.field 必填" % prefix]
    return []


def _lint_reason(reason: Any, prefix: str) -> List[str]:
    if reason is None:
        return []
    if not isinstance(reason, dict):
        return ["%s: reason 必须是对象" % prefix]
    scope = reason.get("scope")
    if scope is not None and scope not in _ALLOWED_REASON_SCOPES:
        return ["%s: reason.scope 必须属于 %s"
                % (prefix, sorted(_ALLOWED_REASON_SCOPES))]
    return []


def lint_reverse_policies(policies: Optional[List[Dict[str, Any]]] = None) -> List[str]:
    """返回契约问题列表；空列表表示通过。"""
    items = policies if policies is not None else load_reverse_policies()
    errors: List[str] = []
    seen_ids = set()
    for index, contract in enumerate(items):
        prefix = "contracts[%d]" % index
        cid = contract.get("id") or ""
        if not cid:
            errors.append("%s: 缺少 id" % prefix)
        elif cid in seen_ids:
            errors.append("%s: id 重复 %s" % (prefix, cid))
        else:
            seen_ids.add(cid)
        prefix = "contract[%s]" % (cid or index)

        unknown = set(contract) - _ALLOWED_TOP_KEYS
        if unknown:
            errors.append("%s: 未知字段 %s" % (prefix, sorted(unknown)))

        mode = contract.get("mode")
        if mode not in _ALLOWED_MODES:
            errors.append("%s: mode 必须属于 %s" % (prefix, sorted(_ALLOWED_MODES)))
        if not contract.get("role"):
            errors.append("%s: 缺少 role" % prefix)

        if mode == "return":
            for key in ("direction", "posting", "numbering", "idempotency"):
                if not contract.get(key):
                    errors.append("%s: mode=return 时 %s 必填" % (prefix, key))
            direction = contract.get("direction")
            if direction and direction not in _ALLOWED_DIRECTIONS:
                errors.append("%s: direction 必须属于 %s" % (prefix, sorted(_ALLOWED_DIRECTIONS)))
            posting = contract.get("posting")
            if posting and posting not in _ALLOWED_POSTING:
                errors.append("%s: posting 必须属于 %s" % (prefix, sorted(_ALLOWED_POSTING)))
            numbering = contract.get("numbering")
            if numbering and numbering not in _ALLOWED_NUMBERING:
                errors.append("%s: numbering 必须属于 %s" % (prefix, sorted(_ALLOWED_NUMBERING)))
            idem = contract.get("idempotency")
            if idem and idem not in _ALLOWED_IDEMPOTENCY:
                errors.append("%s: idempotency 必须属于 %s" % (prefix, sorted(_ALLOWED_IDEMPOTENCY)))
            edge = contract.get("edge") or {}
            if not isinstance(edge, dict):
                errors.append("%s: edge 必须是对象" % prefix)
            else:
                kind = edge.get("kind")
                if kind not in _ALLOWED_EDGE_KINDS:
                    errors.append("%s: edge.kind 必须属于 %s" % (prefix, sorted(_ALLOWED_EDGE_KINDS)))
            limit = contract.get("limit") or {}
            if not isinstance(limit, dict) or limit.get("source") not in _ALLOWED_LIMIT_SOURCES:
                errors.append("%s: limit.source 必须属于 %s" % (prefix, sorted(_ALLOWED_LIMIT_SOURCES)))
            if isinstance(limit, dict):
                errors.extend(_lint_limit(limit, prefix))
            reference = contract.get("reference") or {}
            if not isinstance(reference, dict):
                errors.append("%s: reference 必须是对象" % prefix)
            elif reference.get("required") and not reference.get("line_field"):
                errors.append("%s: reference.required=true 时 line_field 必填" % prefix)
            errors.extend(_lint_projections(contract.get("projections"), prefix))
            errors.extend(_lint_party(contract.get("party"), prefix))
            errors.extend(_lint_reason(contract.get("reason"), prefix))

        if contract.get("enabled"):
            for key in ("source_doc_type", "txn_type"):
                if not contract.get(key):
                    errors.append("%s: enabled 契约 %s 必填" % (prefix, key))
            edge = contract.get("edge") or {}
            if not (isinstance(edge, dict) and edge.get("rule")):
                errors.append("%s: enabled 契约 edge.rule 必填" % prefix)

    return errors


# ---------------------------------------------------------------------------
# 额度判定（契约解释器）
#
# 形态固定为「父行额度 + 已用量」，由 `limit.source` 决定上限取值来源；
# 已用量由调用方按 `limit.basis` / `limit.group_by` 聚合后传入，本层不访问 DB。
# 这样 receipt / purchase_return 等多处调用点共用同一判定，避免各写一份
# `source.endswith(...)` 分支。
# ---------------------------------------------------------------------------


class LimitDecision(NamedTuple):
    """额度判定结果。`applicable=False` 表示该契约未声明行级额度。"""

    applicable: bool
    allowed: bool
    cap: float
    used: float
    increment: float

    @property
    def total(self) -> float:
        """本次记录后的累计量。"""
        return self.used + self.increment


def _resolve_line_cap(source: str, source_line: Dict[str, Any]) -> Optional[float]:
    """按 `limit.source` 解析行级上限；非行级来源返回 None（由调用方自行处理）。"""
    if not source:
        return None
    if source.endswith("net_arrived_qty"):
        return (float(source_line.get("arrived_qty") or 0)
                - float(source_line.get("rejected_qty") or 0))
    if source.endswith(".qty"):
        return float(source_line.get("qty") or 0)
    return None


def evaluate_line_limit(contract: Optional[Dict[str, Any]], *,
                        source_line: Dict[str, Any],
                        used: float, increment: float,
                        epsilon: float = 0.0) -> LimitDecision:
    """判定「已用量 + 本次量」是否超过父行额度。

    `epsilon` 用于浮点容差：`used + increment > cap + epsilon` 才算超限。
    """
    limit = (contract or {}).get("limit") or {}
    cap = _resolve_line_cap(str(limit.get("source") or ""), source_line or {})
    if cap is None:
        return LimitDecision(False, True, 0.0, float(used), float(increment))
    allowed = (float(used) + float(increment)) <= cap + float(epsilon)
    return LimitDecision(True, allowed, cap, float(used), float(increment))
