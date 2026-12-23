# -*- coding: utf-8 -*-
"""[S9-1] DocFlow 通用累计指标执行器（声明式元数据驱动，只读）。

职责边界（对齐 spec-doc-flow-reversal-return §5.5 / Q-RR-07）：
- 指标定义/公式/过滤/展示名唯一真源 = ``meta/config/doc_flow_metrics.yaml``；
- 本模块只做通用校验器 + 聚合执行器，无 ``if metric == 'returned'`` 域分支；
- 统一数量符号函数（``SIGNED_ACTIVE_SUM_SQL`` / ``signed_active_sum_sql``）为唯一实现，
  ``v_doc_flow_consumed_qty`` 视图、``doc_flow_conversion.pool_consumed``、对账复算
  全部引用同一处，禁止再复制公式（R-SF-07 / G5）；
- 只读：仅 SELECT，不写边/单据、不取号、不写审计；批量查询用单条聚合 SQL（非 N+1）。

错误码：
- ``DOC_FLOW_METRIC_INVALID``：指标声明非法 / 请求参数非法；
- ``DOC_FLOW_METRIC_UNKNOWN``：未注册指标名；
- ``DOC_FLOW_METRIC_BASIS_UNRESOLVED``：严格模式（写路径）下原单行/基准不可解析；
- ``DOC_FLOW_METRIC_OVER_BASIS``：严格模式（写路径）下 used > base_qty。
"""
from __future__ import annotations

import ast
import math
import operator
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from meta.core.coercion import now_iso
from meta.core.doc_flow_schema import DOC_FLOW_EDGE_TABLE

DEFAULT_METRIC_CONFIG_REL = "meta/config/doc_flow_metrics.yaml"

_SIGN_SEMANTICS = {"follow_sign", "negative"}


def _yaml_sign_rules(path: Any = None) -> Dict[str, str]:
    """读取声明式 sign_by_edge_kind owner（仅原始 YAML，不触发校验/循环导入）。"""
    import yaml
    config_path = (Path(path) if path else
                   Path(__file__).resolve().parents[2] / DEFAULT_METRIC_CONFIG_REL)
    data = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    raw = data.get("sign_by_edge_kind")
    if not isinstance(raw, dict) or not raw:
        raise ValueError("sign_by_edge_kind 缺失或非法")
    return {str(k): str(v) for k, v in raw.items()}


def _yaml_non_quantity_kinds(path: Any = None) -> List[str]:
    """读取声明式非数量事实边 owner（缺省空列表，兼容旧配置）。"""
    import yaml
    config_path = (Path(path) if path else
                   Path(__file__).resolve().parents[2] / DEFAULT_METRIC_CONFIG_REL)
    data = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    raw = data.get("non_quantity_edge_kinds")
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError("non_quantity_edge_kinds 必须是列表")
    return [str(k) for k in raw]


def quantity_edge_kinds(sign_rules: Dict[str, str]) -> List[str]:
    """数量事实边集合（唯一派生：sign_by_edge_kind 键集合）。"""
    return sorted(str(k) for k in sign_rules)


def quantity_edge_kind_predicate_sql(sign_rules: Dict[str, str]) -> str:
    """数量事实边唯一 SQL 谓词（fail-closed：未声明/非数量 kind 一律排除）。"""
    kinds = quantity_edge_kinds(sign_rules)
    if not kinds:
        return "1 = 0"
    return "COALESCE(edge_kind,'normal') IN ({0})".format(
        ", ".join(_sql_literal(kind) for kind in kinds))


def _sql_literal(value: Any) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def signed_quantity_sql(sign_rules: Dict[str, str]) -> str:
    """由声明式 sign 规则生成唯一取号 SQL 表达式（active 由调用方包裹）。

    非数量事实边 / 未声明 edge_kind fail-closed 归零，不按正数计入。
    """
    negative = sorted(str(k) for k, v in sign_rules.items()
                      if str(v) == "negative")
    if negative:
        neg_cond = "COALESCE(edge_kind,'normal') IN ({0})".format(
            ", ".join(_sql_literal(kind) for kind in negative))
    else:
        neg_cond = "1 = 0"
    quantity_cond = quantity_edge_kind_predicate_sql(sign_rules)
    return (
        "CASE WHEN NOT ({qty}) THEN 0 "
        "WHEN {neg} THEN -ABS(quantity) "
        "WHEN COALESCE(quantity_sign,'normal')='red' THEN -ABS(quantity) "
        "ELSE ABS(quantity) END"
    ).format(qty=quantity_cond, neg=neg_cond)


def active_signed_sum_sql(sign_rules: Dict[str, str]) -> str:
    """消耗/视图/对账统一聚合表达式（按 sign 声明 owner 生成）。"""
    return "SUM(CASE WHEN status='active' THEN {0} ELSE 0 END)".format(
        signed_quantity_sql(sign_rules))


#: 数量符号唯一实现（消耗/视图/对账/引擎 Σ 共用；不得在别处复制公式）
SIGNED_ACTIVE_SUM_SQL = active_signed_sum_sql(_yaml_sign_rules())

_MEASURE_SQL: Dict[str, str] = {
    "quantity": "quantity",
    "abs_quantity": "ABS(quantity)",
    "signed_quantity": "signed_quantity",  # 占位：实际由 signed_quantity_sql 动态生成
}


def _measure_expr(measure: str, signed_expr: str) -> str:
    if measure == "signed_quantity":
        return signed_expr
    return _MEASURE_SQL[measure]

_ALLOWED_BASIS = {"source_line", "origin_line"}
_ALLOWED_VALUE_ROLE = {"used", "remaining"}
_ALLOWED_DIRECTIONS = {"forward", "reverse"}
_RESERVED_SYMBOLS = {"base_qty", "basis"}
_REQUEST_FILTER_KEYS = {"edge_kind", "quantity_sign", "rule_id", "flow_direction"}

_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
}


class DocFlowMetricsError(Exception):
    """指标校验/执行错误（服务层映射为 DocFlowServiceError）。"""

    def __init__(self, code: str, message: str, status: int = 400,
                 details: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.details = dict(details or {})


def _num(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _round(value: Optional[float]) -> Optional[float]:
    if value is None:
        return None
    return round(float(value), 9)


def signed_edge_qty(edge_kind: Any, quantity_sign: Any = "normal",
                    quantity: Any = 0.0, *,
                    sign_rules: Optional[Dict[str, str]] = None
                    ) -> Optional[float]:
    """单条 active 边的取号数量（与声明式 SQL 表达式同口径，唯一实现）。

    非数量事实边 / 未声明 edge_kind 返回 None（fail-closed，不按正数计入）。
    """
    rules = sign_rules if sign_rules is not None else _yaml_sign_rules()
    kind = str(edge_kind or "normal")
    rule = rules.get(kind)
    if rule not in _SIGN_SEMANTICS:
        return None
    value = abs(_num(quantity))
    if rule == "negative":
        return -value
    if str(quantity_sign or "normal") == "red":
        return -value
    return value


def signed_active_sum_sql(config: Any = None) -> str:
    """返回消耗净额聚合表达式（唯一符号实现的别名入口）。"""
    if config is None:
        return SIGNED_ACTIVE_SUM_SQL
    return active_signed_sum_sql(config["sign_by_edge_kind"])


def pool_consumed_sql(config: Any = None) -> str:
    """单池源行已消耗量 SQL（参数: source_bo, source_id, source_item, pool）。"""
    sign_rules = (config["sign_by_edge_kind"] if config is not None
                  else _yaml_sign_rules())
    expr = signed_quantity_sql(sign_rules)
    return (
        "SELECT "
        "COALESCE(SUM(CASE WHEN status='active' THEN {0} ELSE 0 END), 0) "
        "FROM {1} "
        "WHERE source_bo=? AND source_id=? AND source_item=? AND pool=? "
        "AND {2}"
    ).format(expr, DOC_FLOW_EDGE_TABLE,
             quantity_edge_kind_predicate_sql(sign_rules))


def _edge_columns() -> List[str]:
    from meta.core.doc_flow_schema import _build_edge_meta
    return [f.db_column or f.id for f in _build_edge_meta().fields]


def _actual_edge_columns(app_ds: Any) -> set:
    try:
        rows = app_ds.execute(
            "PRAGMA table_info('{0}')".format(DOC_FLOW_EDGE_TABLE)
        ).fetchall()
        cols = {row[1] for row in rows}
        if cols:
            return cols
    except Exception:  # noqa: BLE001 - 非 SQLite/桩连接时退回 schema 声明
        pass
    return set(_edge_columns())


# ─────────────────────────────────────────────────────────────────────────────
# 声明式元数据校验（V-RR-10）
# ─────────────────────────────────────────────────────────────────────────────

def _config_path(path: Any = None) -> Path:
    if path:
        return Path(path)
    return Path(__file__).resolve().parents[2] / DEFAULT_METRIC_CONFIG_REL


def _issue(field: str, code: str, message: str) -> Dict[str, Any]:
    return {"field": field, "code": code, "message": message}


def _formula_names(expr: str) -> List[str]:
    """解析公式 AST 并校验允许的节点/运算符，返回引用名列表。"""
    if not isinstance(expr, str) or not expr.strip():
        raise ValueError("公式不能为空")
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as exc:
        raise ValueError("公式语法非法: %s" % exc)

    names: List[str] = []

    def _walk(node: ast.AST) -> None:
        if isinstance(node, ast.Expression):
            _walk(node.body)
            return
        if isinstance(node, ast.Constant):
            if not isinstance(node.value, (int, float)):
                raise ValueError("公式仅允许数值常量")
            return
        if isinstance(node, ast.Name):
            names.append(node.id)
            return
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            _walk(node.operand)
            return
        if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
            _walk(node.left)
            _walk(node.right)
            return
        raise ValueError("公式包含不允许的语法节点: %s" % type(node).__name__)

    _walk(tree)
    return names


def _validate_filter_item(item: Any, allowed_columns: set,
                          field: str) -> List[Dict[str, Any]]:
    if not isinstance(item, dict):
        return [_issue(field, "FILTER_INVALID", "filter 必须是对象")]
    column = str(item.get("column") or "").strip()
    if not column:
        return [_issue(field, "FILTER_COLUMN_MISSING", "filter 缺少 column")]
    if column not in allowed_columns:
        return [_issue(
            field, "FILTER_COLUMN_UNKNOWN",
            "filter 列 %r 不在 doc_flow_edges 声明列中" % column)]
    if "in" in item:
        values = item.get("in")
        if not isinstance(values, list) or not values:
            return [_issue(field, "FILTER_IN_INVALID", "filter in 必须是非空列表")]
        return []
    if "value" not in item:
        return [_issue(field, "FILTER_VALUE_MISSING", "filter 缺少 value/in")]
    return []


def _validate_edge_sum_spec(spec: Any, allowed_columns: set,
                            field: str) -> List[Dict[str, Any]]:
    issues: List[Dict[str, Any]] = []
    if not isinstance(spec, dict):
        return [_issue(field, "EDGE_SUM_INVALID", "edge_sum 声明必须是对象")]
    if spec.get("kind", "edge_sum") != "edge_sum":
        issues.append(_issue(field, "EDGE_SUM_KIND_INVALID",
                             "inputs 内的 kind 必须为 edge_sum"))
    measure = str(spec.get("measure") or "").strip()
    if measure not in _MEASURE_SQL:
        issues.append(_issue(
            field + ".measure", "MEASURE_UNKNOWN",
            "measure 非法: %r（允许: %s）" %
            (measure, sorted(_MEASURE_SQL))))
    filters = spec.get("filters")
    if filters is not None:
        if not isinstance(filters, list):
            issues.append(_issue(field + ".filters", "FILTERS_INVALID",
                                 "filters 必须是列表"))
        else:
            for i, item in enumerate(filters):
                issues.extend(_validate_filter_item(
                    item, allowed_columns, "%s.filters[%d]" % (field, i)))
    requires = spec.get("requires_columns")
    if requires is not None:
        if not isinstance(requires, list) or any(
                not isinstance(c, str) or not c.strip() for c in requires):
            issues.append(_issue(
                field + ".requires_columns", "REQUIRES_COLUMNS_INVALID",
                "requires_columns 必须是非空字符串列表"))
    if not isinstance(spec.get("legacy_compat", False), bool):
        issues.append(_issue(field + ".legacy_compat", "LEGACY_COMPAT_INVALID",
                             "legacy_compat 必须是布尔值"))
    return issues


def validate_metric_config(config: Any) -> List[Dict[str, Any]]:
    """校验指标声明元数据；返回问题列表（空 = 通过）。"""
    issues: List[Dict[str, Any]] = []
    if not isinstance(config, dict):
        return [_issue("config", "CONFIG_INVALID", "指标配置顶层必须是对象")]
    if config.get("version") != 1:
        issues.append(_issue("version", "VERSION_INVALID", "version 必须为 1"))
    if not str(config.get("name") or "").strip():
        issues.append(_issue("name", "NAME_MISSING", "缺少 name"))
    direction_map = config.get("flow_direction_by_edge_kind")
    if not isinstance(direction_map, dict) or not direction_map:
        issues.append(_issue(
            "flow_direction_by_edge_kind", "FLOW_DIRECTION_MAP_INVALID",
            "flow_direction_by_edge_kind 必须是非空映射"))
        direction_map = {}
    for kind, direction in direction_map.items():
        if not isinstance(kind, str) or not kind.strip():
            issues.append(_issue("flow_direction_by_edge_kind", "KIND_INVALID",
                                 "edge_kind 键必须是非空字符串"))
        if direction not in _ALLOWED_DIRECTIONS:
            issues.append(_issue(
                "flow_direction_by_edge_kind.%s" % kind, "DIRECTION_INVALID",
                "flow_direction 必须是 forward/reverse，实际: %r" % direction))

    sign_map = config.get("sign_by_edge_kind")
    if not isinstance(sign_map, dict) or not sign_map:
        issues.append(_issue(
            "sign_by_edge_kind", "SIGN_MAP_INVALID",
            "sign_by_edge_kind 必须是非空映射（follow_sign/negative）"))
        sign_map = {}
    else:
        if set(sign_map) != set(direction_map):
            issues.append(_issue(
                "sign_by_edge_kind", "SIGN_MAP_KEYS_MISMATCH",
                "sign_by_edge_kind 键必须与 flow_direction_by_edge_kind 完全一致"))
        for kind, rule in sign_map.items():
            if rule not in _SIGN_SEMANTICS:
                issues.append(_issue(
                    "sign_by_edge_kind.%s" % kind, "SIGN_RULE_INVALID",
                    "sign 规则必须是 follow_sign/negative，实际: %r" % rule))
    non_quantity = config.get("non_quantity_edge_kinds", [])
    if non_quantity is None:
        non_quantity = []
    if (not isinstance(non_quantity, list)
            or any(not isinstance(k, str) or not k.strip() for k in non_quantity)
            or len(set(non_quantity)) != len(non_quantity)):
        issues.append(_issue(
            "non_quantity_edge_kinds", "NON_QUANTITY_KINDS_INVALID",
            "non_quantity_edge_kinds 必须是不重复的非空字符串列表"))
    else:
        overlap = sorted(set(non_quantity) & set(sign_map))
        if overlap:
            issues.append(_issue(
                "non_quantity_edge_kinds", "NON_QUANTITY_KIND_OVERLAP",
                "非数量边不能同时声明为数量边: %s" % ", ".join(overlap)))
        direction_overlap = sorted(set(non_quantity) & set(direction_map))
        if direction_overlap:
            issues.append(_issue(
                "non_quantity_edge_kinds", "NON_QUANTITY_KIND_OVERLAP",
                "非数量边不能声明流向映射: %s" % ", ".join(direction_overlap)))
    signs = config.get("quantity_signs")
    if (not isinstance(signs, list) or not signs
            or any(not isinstance(s, str) or not s.strip() for s in signs)
            or len(set(signs)) != len(signs)):
        issues.append(_issue(
            "quantity_signs", "QUANTITY_SIGNS_INVALID",
            "quantity_signs 必须是非空且不重复的字符串列表"))

    metrics = config.get("metrics")
    if not isinstance(metrics, list) or not metrics:
        issues.append(_issue("metrics", "METRICS_MISSING", "metrics 必须是非空列表"))
        return issues

    allowed_columns = set(_edge_columns())
    by_code: Dict[str, Dict[str, Any]] = {}
    for index, metric in enumerate(metrics):
        base_field = "metrics[%d]" % index
        if not isinstance(metric, dict):
            issues.append(_issue(base_field, "METRIC_INVALID", "指标必须是对象"))
            continue
        code = str(metric.get("metric_code") or "").strip()
        if not code:
            issues.append(_issue(base_field + ".metric_code", "CODE_MISSING",
                                 "缺少 metric_code"))
            continue
        if code in by_code:
            issues.append(_issue(base_field + ".metric_code", "CODE_DUPLICATE",
                                 "metric_code 重复: %r" % code))
            continue
        by_code[code] = metric
        for label_key in ("display_name", "description"):
            if not str(metric.get(label_key) or "").strip():
                issues.append(_issue(
                    "%s.%s" % (base_field, label_key), "LABEL_MISSING",
                    "指标 %s 缺少 %s" % (code, label_key)))
        basis = str(metric.get("basis") or "source_line").strip()
        if basis not in _ALLOWED_BASIS:
            issues.append(_issue(base_field + ".basis", "BASIS_INVALID",
                                 "basis 非法: %r" % basis))
        value_role = str(metric.get("value_role") or "used").strip()
        if value_role not in _ALLOWED_VALUE_ROLE:
            issues.append(_issue(base_field + ".value_role", "VALUE_ROLE_INVALID",
                                 "value_role 非法: %r" % value_role))
        kind = str(metric.get("kind") or "").strip()
        if kind == "edge_sum":
            issues.extend(_validate_edge_sum_spec(
                metric, allowed_columns, base_field))
        elif kind == "derived":
            for formula_key in ("formula", "used_formula"):
                if formula_key == "used_formula" and not metric.get(formula_key):
                    continue
                try:
                    _formula_names(str(metric.get(formula_key) or ""))
                except ValueError as exc:
                    issues.append(_issue(
                        "%s.%s" % (base_field, formula_key),
                        "FORMULA_INVALID", "指标 %s %s 非法: %s" %
                        (code, formula_key, exc)))
            inputs = metric.get("inputs")
            if inputs is not None:
                if not isinstance(inputs, dict):
                    issues.append(_issue(base_field + ".inputs", "INPUTS_INVALID",
                                         "inputs 必须是对象"))
                else:
                    for name, spec in inputs.items():
                        if (not isinstance(name, str) or not name.strip()
                                or name in _RESERVED_SYMBOLS):
                            issues.append(_issue(
                                base_field + ".inputs", "INPUT_NAME_INVALID",
                                "input 名非法/占用保留符号: %r" % name))
                            continue
                        issues.extend(_validate_edge_sum_spec(
                            spec, allowed_columns,
                            "%s.inputs.%s" % (base_field, name)))
            fallback = metric.get("basis_fallback")
            if fallback is not None and (
                    not isinstance(fallback, str) or not fallback.strip()):
                issues.append(_issue(base_field + ".basis_fallback",
                                     "BASIS_FALLBACK_INVALID",
                                     "basis_fallback 必须是标识符"))
        else:
            issues.append(_issue(base_field + ".kind", "KIND_INVALID",
                                 "kind 必须是 edge_sum/derived，实际: %r" % kind))

    # 派生公式符号/依赖/环校验
    for code, metric in by_code.items():
        if str(metric.get("kind") or "") != "derived":
            continue
        input_names = set((metric.get("inputs") or {}).keys()) \
            if isinstance(metric.get("inputs"), dict) else set()
        referenced: List[str] = []
        for formula_key in ("formula", "used_formula"):
            raw = metric.get(formula_key)
            if not raw:
                continue
            try:
                names = _formula_names(str(raw))
            except ValueError:
                continue
            for name in names:
                if name in _RESERVED_SYMBOLS or name in input_names:
                    continue
                if name == code:
                    issues.append(_issue(
                        "metrics.%s.%s" % (code, formula_key), "FORMULA_SELF_REF",
                        "指标 %s 公式自引用" % code))
                    continue
                if name not in by_code:
                    issues.append(_issue(
                        "metrics.%s.%s" % (code, formula_key),
                        "FORMULA_SYMBOL_UNKNOWN",
                        "指标 %s 公式引用未知符号 %r" % (code, name)))
                    continue
                referenced.append(name)
        fallback = metric.get("basis_fallback")
        if fallback and fallback not in input_names and fallback not in by_code:
            issues.append(_issue(
                "metrics.%s.basis_fallback" % code, "BASIS_FALLBACK_UNKNOWN",
                "指标 %s basis_fallback 引用未知符号 %r" % (code, fallback)))
        # 环检测（仅对派生依赖）
        seen: List[str] = []
        stack = list(referenced)
        while stack:
            current = stack.pop()
            if current == code:
                issues.append(_issue(
                    "metrics.%s" % code, "FORMULA_CYCLE",
                    "指标 %s 存在公式循环依赖" % code))
                break
            if current in seen or current not in by_code:
                continue
            seen.append(current)
            next_metric = by_code[current]
            if str(next_metric.get("kind") or "") != "derived":
                continue
            next_inputs = set((next_metric.get("inputs") or {}).keys()) \
                if isinstance(next_metric.get("inputs"), dict) else set()
            for key in ("formula", "used_formula"):
                raw = next_metric.get(key)
                if not raw:
                    continue
                try:
                    next_names = _formula_names(str(raw))
                except ValueError:
                    continue
                for name in next_names:
                    if name not in _RESERVED_SYMBOLS and name not in next_inputs:
                        stack.append(name)
    return issues


def metrics_declaration_snapshot(config: Any = None,
                                 path: Any = None) -> Dict[str, Any]:
    """[L25 B3] 指标声明只读规范化快照 + base_hash（供 Customizing/diff 对照）。

    仅平台基线、不开放租户覆盖（Q-RR-07）；快照前执行 V-RR-10 校验，
    非法配置 fail-closed 抛 DOC_FLOW_METRIC_INVALID。
    """
    import hashlib
    import json
    cfg = load_metric_config(config=config, path=path)
    canonical = json.dumps(
        cfg, sort_keys=True, ensure_ascii=False, separators=(",", ":"),
        default=str)
    metrics = cfg.get("metrics") if isinstance(cfg, dict) else []
    return {
        "source": DEFAULT_METRIC_CONFIG_REL,
        "version": cfg.get("version") if isinstance(cfg, dict) else None,
        "base_hash": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
        "metric_codes": [
            str(item.get("metric_code") or "")
            for item in (metrics or []) if isinstance(item, dict)
        ],
        "metrics": metrics or [],
        "tenant_override_allowed": False,
        "validated": True,
    }


def load_metric_config(config: Any = None, path: Any = None) -> Dict[str, Any]:
    """加载并校验指标声明元数据；非法抛 DOC_FLOW_METRIC_INVALID。"""
    if config is None:
        import yaml
        config_path = _config_path(path)
        try:
            config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001 - 统一转配置错误
            raise DocFlowMetricsError(
                "DOC_FLOW_METRIC_INVALID",
                "指标配置读取失败 %s: %s" % (config_path, exc))
    issues = validate_metric_config(config)
    if issues:
        first = issues[0]
        raise DocFlowMetricsError(
            "DOC_FLOW_METRIC_INVALID",
            "指标配置非法（%s）: %s" % (first.get("code"), first.get("message")),
            details={"issues": issues})
    return config


# ─────────────────────────────────────────────────────────────────────────────
# 请求解析与校验
# ─────────────────────────────────────────────────────────────────────────────

def _parse_subject(raw: Any, index: int) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        raise DocFlowMetricsError(
            "DOC_FLOW_METRIC_INVALID", "subject[%d] 必须是对象" % index)
    bo = str(raw.get("bo") or "").strip()
    if not bo:
        raise DocFlowMetricsError(
            "DOC_FLOW_METRIC_INVALID", "subject[%d] 缺少 bo" % index)
    rid = raw.get("id")
    if rid in (None, ""):
        raise DocFlowMetricsError(
            "DOC_FLOW_METRIC_INVALID", "subject[%d] 缺少 id" % index)
    pool = raw.get("pool")
    subject = {
        "bo": bo,
        "id": str(rid),
        "item": str(raw.get("item") if raw.get("item") is not None else ""),
        "pool": str(pool) if pool not in (None, "") else None,
    }
    base = raw.get("base_qty")
    if base is not None:
        subject["base_qty"] = _parse_base_qty(base, "subject[%d].base_qty" % index)
    return subject


def _parse_base_qty(value: Any, field: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise DocFlowMetricsError(
            "DOC_FLOW_METRIC_INVALID", "%s 必须是数值" % field)
    if not math.isfinite(number) or number < 0:
        raise DocFlowMetricsError(
            "DOC_FLOW_METRIC_INVALID", "%s 必须是有限非负数" % field)
    return number


def _parse_request(payload: Any, config: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(payload, dict):
        raise DocFlowMetricsError(
            "DOC_FLOW_METRIC_INVALID", "请求体必须是 JSON 对象")
    metric_code = str(payload.get("metric") or "").strip()
    if not metric_code:
        raise DocFlowMetricsError(
            "DOC_FLOW_METRIC_INVALID", "缺少 metric")
    metrics_by_code = {m["metric_code"]: m for m in config["metrics"]}
    if metric_code not in metrics_by_code:
        raise DocFlowMetricsError(
            "DOC_FLOW_METRIC_UNKNOWN", "未注册指标: %s" % metric_code,
            status=400, details={"metric": metric_code})
    if "tenant_id" not in payload or payload.get("tenant_id") in (None, ""):
        raise DocFlowMetricsError(
            "DOC_FLOW_METRIC_INVALID", "tenant_id 必填（租户隔离）")
    try:
        tenant_id = int(payload.get("tenant_id"))
    except (TypeError, ValueError):
        raise DocFlowMetricsError(
            "DOC_FLOW_METRIC_INVALID", "tenant_id 必须是整数")

    batch = isinstance(payload.get("subjects"), list)
    if batch:
        raw_subjects = payload.get("subjects") or []
        if not raw_subjects:
            raise DocFlowMetricsError(
                "DOC_FLOW_METRIC_INVALID", "subjects 不能为空列表")
        subjects = [_parse_subject(item, i)
                    for i, item in enumerate(raw_subjects)]
    elif isinstance(payload.get("subject"), dict):
        subjects = [_parse_subject(payload["subject"], 0)]
    else:
        raise DocFlowMetricsError(
            "DOC_FLOW_METRIC_INVALID", "缺少 subject 或 subjects")

    global_base = payload.get("base_qty")
    base_qty = None
    if global_base not in (None, ""):
        base_qty = _parse_base_qty(global_base, "base_qty")

    filters = payload.get("filters") or {}
    if not isinstance(filters, dict):
        raise DocFlowMetricsError(
            "DOC_FLOW_METRIC_INVALID", "filters 必须是对象")
    unknown = set(filters) - _REQUEST_FILTER_KEYS
    if unknown:
        raise DocFlowMetricsError(
            "DOC_FLOW_METRIC_INVALID",
            "不支持的 filters 键: %s" % sorted(unknown))
    for key, value in list(filters.items()):
        if value in (None, ""):
            filters.pop(key)
            continue
        if key == "flow_direction" and value not in _ALLOWED_DIRECTIONS:
            raise DocFlowMetricsError(
                "DOC_FLOW_METRIC_INVALID",
                "flow_direction 必须是 forward/reverse，实际: %r" % value)
    strict = bool(payload.get("strict") is True)
    return {
        "metric": metric_code,
        "metric_spec": metrics_by_code[metric_code],
        "metrics_by_code": metrics_by_code,
        "tenant_id": tenant_id,
        "subjects": subjects,
        "batch": batch,
        "base_qty": base_qty,
        "filters": filters,
        "direction_map": config["flow_direction_by_edge_kind"],
        "sign_rules": config["sign_by_edge_kind"],
        "quantity_kinds": quantity_edge_kinds(config["sign_by_edge_kind"]),
        "non_quantity_kinds": list(config.get("non_quantity_edge_kinds") or []),
        "signed_expr": signed_quantity_sql(config["sign_by_edge_kind"]),
        "strict": strict,
    }


# ─────────────────────────────────────────────────────────────────────────────
# 编译：依赖闭包 + 组件列表
# ─────────────────────────────────────────────────────────────────────────────

def _metric_basis(spec: Dict[str, Any]) -> str:
    return str(spec.get("basis") or "source_line").strip()


def _compile_request(request: Dict[str, Any]) -> Dict[str, Any]:
    metrics_by_code: Dict[str, Dict[str, Any]] = request["metrics_by_code"]
    root_code = request["metric"]
    components: List[Dict[str, Any]] = []
    comp_index_by_key: Dict[Tuple, int] = {}
    compiled_metrics: Dict[str, Dict[str, Any]] = {}
    visiting: set = set()

    def _register_component(spec: Dict[str, Any], basis: str) -> int:
        filters = tuple(
            (str(f.get("column")), "in" if "in" in f else "eq",
             tuple(f.get("in")) if "in" in f else str(f.get("value")))
            for f in (spec.get("filters") or [])
        )
        key = (str(spec.get("measure")), filters, basis,
               tuple(spec.get("requires_columns") or ()))
        if key in comp_index_by_key:
            return comp_index_by_key[key]
        index = len(components)
        comp_index_by_key[key] = index
        components.append({
            "spec": spec,
            "filters": spec.get("filters") or [],
            "measure": str(spec.get("measure")),
            "requires_columns": list(spec.get("requires_columns") or []),
            "basis": basis,
        })
        return index

    def _compile(code: str) -> None:
        if code in compiled_metrics:
            return
        if code in visiting:
            raise DocFlowMetricsError(
                "DOC_FLOW_METRIC_INVALID", "指标循环依赖: %s" % code)
        spec = metrics_by_code.get(code)
        if spec is None:
            raise DocFlowMetricsError(
                "DOC_FLOW_METRIC_UNKNOWN", "未注册指标: %s" % code)
        visiting.add(code)
        basis = _metric_basis(spec)
        kind = str(spec.get("kind") or "")
        entry: Dict[str, Any] = {"spec": spec, "kind": kind, "basis": basis}
        if kind == "edge_sum":
            entry["component"] = _register_component(spec, basis)
        else:
            inputs = spec.get("inputs") or {}
            formula = str(spec.get("formula") or "")
            used_formula = str(spec.get("used_formula") or "")
            symbols: Dict[str, Tuple[str, Any]] = {}
            for name in _formula_names(formula) + _formula_names(used_formula):
                if name in _RESERVED_SYMBOLS or name in symbols:
                    continue
                if name in inputs:
                    symbols[name] = ("input", _register_component(
                        inputs[name], basis))
                elif name in metrics_by_code:
                    if _metric_basis(metrics_by_code[name]) != basis:
                        raise DocFlowMetricsError(
                            "DOC_FLOW_METRIC_INVALID",
                            "指标 %s 与依赖 %s 的 basis 不一致" % (code, name))
                    _compile(name)
                    symbols[name] = ("metric", name)
                else:
                    raise DocFlowMetricsError(
                        "DOC_FLOW_METRIC_INVALID",
                        "指标 %s 公式引用未知符号 %r" % (code, name))
            entry["symbols"] = symbols
            entry["formula"] = formula
            entry["used_formula"] = used_formula
            fallback = spec.get("basis_fallback")
            if fallback:
                if fallback in inputs:
                    entry["basis_fallback"] = ("input", _register_component(
                        inputs[fallback], basis))
                elif fallback in metrics_by_code:
                    _compile(fallback)
                    entry["basis_fallback"] = ("metric", fallback)
                else:
                    raise DocFlowMetricsError(
                        "DOC_FLOW_METRIC_INVALID",
                        "指标 %s basis_fallback 未知: %r" % (code, fallback))
        if basis not in {c["basis"] for c in components} and kind == "edge_sum":
            pass
        compiled_metrics[code] = entry
        visiting.discard(code)

    _compile(root_code)
    bases = {entry["basis"] for entry in compiled_metrics.values()}
    if len(bases) > 1:
        raise DocFlowMetricsError(
            "DOC_FLOW_METRIC_INVALID",
            "指标 %s 依赖闭包包含混合 basis: %s" % (root_code, sorted(bases)))
    root_basis = _metric_basis(request["metric_spec"])
    return {
        "components": components,
        "compiled_metrics": compiled_metrics,
        "root": root_code,
        "basis": root_basis,
    }


# ─────────────────────────────────────────────────────────────────────────────
# 公式求值
# ─────────────────────────────────────────────────────────────────────────────

def _eval_formula(expr: str, env: Dict[str, Optional[float]]) -> Optional[float]:
    if not expr:
        return None
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as exc:
        raise DocFlowMetricsError(
            "DOC_FLOW_METRIC_INVALID", "公式语法非法: %s" % exc)

    def _ev(node: ast.AST) -> Optional[float]:
        if isinstance(node, ast.Expression):
            return _ev(node.body)
        if isinstance(node, ast.Constant):
            return float(node.value)
        if isinstance(node, ast.Name):
            value = env.get(node.id)
            if value is None:
                return None
            return float(value)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            inner = _ev(node.operand)
            return None if inner is None else -inner
        if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
            left, right = _ev(node.left), _ev(node.right)
            if left is None or right is None:
                return None
            if isinstance(node.op, ast.Div) and abs(right) < 1e-15:
                raise DocFlowMetricsError(
                    "DOC_FLOW_METRIC_INVALID", "公式除零")
            return _BIN_OPS[type(node.op)](left, right)
        raise DocFlowMetricsError(
            "DOC_FLOW_METRIC_INVALID", "公式包含不允许的语法节点")
    return _ev(tree)


# ─────────────────────────────────────────────────────────────────────────────
# SQL 生成与执行
# ─────────────────────────────────────────────────────────────────────────────

def _filter_sql(filters: Sequence[Dict[str, Any]],
                params: List[Any]) -> str:
    clauses: List[str] = []
    for item in filters:
        column = str(item.get("column") or "").strip()
        if "in" in item:
            values = list(item.get("in") or [])
            placeholders = ", ".join(["?"] * len(values))
            clauses.append("COALESCE({0},'') IN ({1})".format(
                column, placeholders))
            params.extend([str(v) for v in values])
        else:
            clauses.append("COALESCE({0},'') = ?".format(column))
            params.append(str(item.get("value")))
    return " AND ".join(clauses) if clauses else "1=1"


def _request_filter_sql(filters: Dict[str, Any], direction_map: Dict[str, str],
                        params: List[Any]) -> str:
    clauses: List[str] = []
    for key, value in sorted(filters.items()):
        if key == "flow_direction":
            kinds = sorted(k for k, d in direction_map.items() if d == value)
            if not kinds:
                clauses.append("0 = 1")
                continue
            placeholders = ", ".join(["?"] * len(kinds))
            clauses.append("COALESCE(edge_kind,'normal') IN (%s)" % placeholders)
            params.extend(kinds)
        else:
            clauses.append("COALESCE({0},'') = ?".format(key))
            params.append(str(value))
    return " AND ".join(clauses)


def _subject_clause(basis: str, subjects: Sequence[Dict[str, Any]],
                    params: List[Any]) -> str:
    column = ("source_bo" if basis == "source_line"
              else "biz_ref_type")
    id_column = ("source_id" if basis == "source_line"
                 else "biz_ref_id")
    grouped: Dict[str, List[str]] = {}
    for subject in subjects:
        grouped.setdefault(subject["bo"], [])
        sid = subject["id"]
        if sid not in grouped[subject["bo"]]:
            grouped[subject["bo"]].append(sid)
    clauses: List[str] = []
    for bo, ids in sorted(grouped.items()):
        for start in range(0, len(ids), 400):
            chunk = ids[start:start + 400]
            placeholders = ", ".join(["?"] * len(chunk))
            clauses.append(
                "({0} = ? AND {1} IN ({2}))".format(
                    column, id_column, placeholders))
            params.append(bo)
            params.extend(chunk)
    if not clauses:
        return "0 = 1"
    return "(" + " OR ".join(clauses) + ")"


def _select_and_group(basis: str,
                      components: Sequence[Dict[str, Any]],
                      signed_expr: str
                      ) -> Tuple[str, str, List[Any]]:
    if basis == "source_line":
        dim_exprs = [
            "source_bo", "source_id", "source_item", "pool",
            "COALESCE(edge_kind,'normal')",
            "COALESCE(quantity_sign,'normal')",
            "COALESCE(status,'active')",
        ]
    else:
        dim_exprs = [
            "biz_ref_type", "biz_ref_id", "''", "pool",
            "COALESCE(edge_kind,'normal')",
            "COALESCE(quantity_sign,'normal')",
            "COALESCE(status,'active')",
        ]
    select_parts = list(dim_exprs)
    select_parts.append("SUM(quantity)")
    select_parts.append("SUM({0})".format(signed_expr))
    comp_params: List[Any] = []
    for comp in components:
        cond = _filter_sql(comp["filters"], comp_params)
        measure = _measure_expr(comp["measure"], signed_expr)
        select_parts.append(
            "SUM(CASE WHEN {0} THEN {1} ELSE 0 END)".format(cond, measure))
    select_sql = "SELECT " + ", ".join(select_parts)
    # 维度表达式含 '' 常量（source_line 口径映射空 source_item）：
    # PG 禁止 GROUP BY 非整数常量，改用 SELECT 维度的序号位置（SQLite/PG 通用）。
    group_sql = " GROUP BY " + ", ".join(str(i + 1) for i in range(len(dim_exprs)))
    return select_sql, group_sql, comp_params


def _fetch_rows(app_ds: Any, request: Dict[str, Any],
                compiled: Dict[str, Any]) -> List[Tuple]:
    basis = compiled["basis"]
    components = compiled["components"]
    select_sql, group_sql, comp_params = _select_and_group(
        basis, components, request["signed_expr"])
    where_params: List[Any] = [request["tenant_id"]]
    subject_sql = _subject_clause(basis, request["subjects"], where_params)
    filter_sql = _request_filter_sql(
        request["filters"], request["direction_map"], where_params)
    where = ["tenant_id = ?", subject_sql,
             quantity_edge_kind_predicate_sql(request["sign_rules"])]
    if filter_sql:
        where.append(filter_sql)
    sql = (select_sql + " FROM {0} WHERE ".format(DOC_FLOW_EDGE_TABLE)
           + " AND ".join(where) + group_sql)
    rows = app_ds.execute(sql, tuple(comp_params + where_params)).fetchall()
    return list(rows or [])


# ─────────────────────────────────────────────────────────────────────────────
# 指标求值
# ─────────────────────────────────────────────────────────────────────────────

_KIND_ORDER = ("normal", "red_ink", "counter", "reversal")


def _subject_matches(row: Tuple, subject: Dict[str, Any]) -> bool:
    if row[0] != subject["bo"] or str(row[1]) != subject["id"]:
        return False
    if row[2] != subject.get("item", ""):
        return False
    return True


def _row_in_subject_pool(row: Tuple, subject: Dict[str, Any]) -> bool:
    return subject.get("pool") is None or row[3] == subject["pool"]


def _unresolved_entry(metric_code: str, spec: Dict[str, Any],
                      subject: Dict[str, Any], reason: str,
                      base_qty: Optional[float]) -> Dict[str, Any]:
    basis = _metric_basis(spec)
    return {
        "metric": metric_code,
        "display_name": spec.get("display_name") or metric_code,
        "subject": _public_subject(subject),
        "basis": {
            "mode": basis,
            "doc_type": subject["bo"],
            "doc_id": subject["id"],
            "line_id": subject.get("item", ""),
        },
        "base_qty": _round(base_qty),
        "used": None,
        "remaining": None,
        "breakdowns": [],
        "excluded": {"legacy_reversed_qty": 0.0, "other_pool_qty": 0.0},
        "warnings": ["basis_unresolved"],
        "status": "basis_unresolved",
        "reason": reason,
        "as_of": now_iso(),
    }


def _public_subject(subject: Dict[str, Any]) -> Dict[str, Any]:
    out = {"bo": subject["bo"], "id": subject["id"],
           "item": subject.get("item", "")}
    if subject.get("pool") is not None:
        out["pool"] = subject["pool"]
    return out


def _evaluate_subject(subject: Dict[str, Any], rows: List[Tuple],
                      compiled: Dict[str, Any], n_components: int,
                      request: Dict[str, Any], base_qty: Optional[float],
                      table_columns: set) -> Dict[str, Any]:
    metric_code = request["metric"]
    spec = request["metric_spec"]
    direction_map = request["direction_map"]

    matching = [row for row in rows if _subject_matches(row, subject)]
    comp_base = 7 + 2  # dims + raw qty + raw signed
    comp_values: List[float] = []
    for idx in range(n_components):
        comp_values.append(sum(_num(row[comp_base + idx])
                               for row in matching
                               if _row_in_subject_pool(row, subject)))

    # basis 前置校验（列缺失/原单引用缺失时 fail-closed）
    unresolved_reason = ""
    for comp in compiled["components"]:
        missing = [col for col in comp["requires_columns"]
                   if col not in table_columns]
        if missing:
            unresolved_reason = "missing_columns:%s" % ",".join(missing)
            break
    if not unresolved_reason and compiled["basis"] == "origin_line":
        missing = [col for col in ("biz_ref_type", "biz_ref_id")
                   if col not in table_columns]
        if missing:
            unresolved_reason = "missing_columns:%s" % ",".join(missing)
        elif request.get("origin_refs_present") is False:
            unresolved_reason = "missing_origin_ref:biz_ref_type,biz_ref_id"
    if unresolved_reason:
        return _unresolved_entry(metric_code, spec, subject,
                                 unresolved_reason, base_qty)

    # 求值入口：拆分 formula / used_formula
    def _resolve(code: str, stack: Tuple[str, ...] = ()) -> Dict[str, Any]:
        entry = compiled["compiled_metrics"][code]
        if entry["kind"] == "edge_sum":
            return {"value": comp_values[entry["component"]], "used_formula": None}
        env: Dict[str, Optional[float]] = {}
        for name, (kind, ref) in entry["symbols"].items():
            if kind == "input":
                env[name] = comp_values[ref]
            else:
                env[name] = _resolve(ref, stack + (code,))["value"]
                # 依赖值为 None 时向上传播（None 参与公式即不可解析）
        env["base_qty"] = base_qty
        env["basis"] = base_qty
        if env["basis"] is None and entry.get("basis_fallback"):
            fb_kind, fb_ref = entry["basis_fallback"]
            env["basis"] = (comp_values[fb_ref] if fb_kind == "input"
                            else _resolve(fb_ref, stack + (code,))["value"])
        value = _eval_formula(entry["formula"], env)
        used_val = (_eval_formula(entry["used_formula"], env)
                    if entry.get("used_formula") else None)
        return {"value": value, "used_formula": used_val}

    resolved = _resolve(metric_code)
    spec_value_role = str(spec.get("value_role") or "used")
    result_value = resolved["value"]
    used_formula_value = resolved["used_formula"]
    warnings: List[str] = []

    if spec_value_role == "remaining":
        remaining = result_value
        used = used_formula_value if used_formula_value is not None else result_value
        if remaining is None or used is None:
            warnings.append("basis_unresolved")
            return _unresolved_entry(
                metric_code, spec, subject,
                "base_qty_missing" if base_qty is None else "formula_unresolved",
                base_qty)
        if base_qty is None:
            warnings.append("base_qty_missing")
    else:
        used = result_value
        if used is None:
            return _unresolved_entry(
                metric_code, spec, subject, "formula_unresolved",
                base_qty)
        if base_qty is None:
            remaining = None
            warnings.append("base_qty_missing")
        else:
            remaining = base_qty - used

    if base_qty is not None and used is not None and \
            used > base_qty + 1e-9:
        warnings.append("over_basis")

    # breakdowns（按 edge_kind × quantity_sign 聚合 active 事实）
    buckets: Dict[Tuple[str, str], Dict[str, float]] = {}
    for row in matching:
        if not _row_in_subject_pool(row, subject):
            continue
        edge_kind = str(row[4] or "normal") if row[4] not in (None, "") \
            else "normal"
        qsign = str(row[5] or "normal") if row[5] not in (None, "") \
            else "normal"
        status = str(row[6] or "active") if row[6] not in (None, "") \
            else "active"
        if status != "active":
            continue
        bucket = buckets.setdefault(
            (edge_kind, qsign), {"qty": 0.0, "signed_qty": 0.0})
        bucket["qty"] += _num(row[7])
        bucket["signed_qty"] += _num(row[8])
    breakdowns: List[Dict[str, Any]] = []

    def _kind_sort(kind: str) -> Tuple[int, str]:
        return (_KIND_ORDER.index(kind) if kind in _KIND_ORDER else 99, kind)

    for (edge_kind, qsign) in sorted(buckets, key=lambda k: (_kind_sort(k[0]), k[1])):
        bucket = buckets[(edge_kind, qsign)]
        breakdowns.append({
            "edge_kind": edge_kind,
            "flow_direction": direction_map.get(edge_kind, "forward"),
            "quantity_sign": qsign,
            "qty": _round(bucket["qty"]),
            "signed_qty": _round(bucket["signed_qty"]),
        })

    from meta.core.doc_flow_legacy_adapter import is_legacy_reversed
    legacy_reversed_qty = sum(
        _num(row[7]) for row in matching
        if is_legacy_reversed(row[6])
        and _row_in_subject_pool(row, subject))
    other_pool_qty = 0.0
    if subject.get("pool") is not None:
        other_pool_qty = sum(
            _num(row[8]) for row in matching
            if row[3] != subject["pool"] and str(row[6] or "") == "active")
    # warnings 去重保序
    deduped: List[str] = []
    for warning in warnings:
        if warning not in deduped:
            deduped.append(warning)

    envelope = {
        "metric": metric_code,
        "display_name": spec.get("display_name") or metric_code,
        "subject": _public_subject(subject),
        "basis": {
            "mode": compiled["basis"],
            "doc_type": subject["bo"],
            "doc_id": subject["id"],
            "line_id": subject.get("item", ""),
        },
        "base_qty": _round(base_qty),
        "used": _round(used),
        "remaining": _round(remaining),
        "breakdowns": breakdowns,
        "excluded": {
            "legacy_reversed_qty": _round(legacy_reversed_qty),
            "other_pool_qty": _round(other_pool_qty),
        },
        "warnings": deduped,
        "status": "resolved",
        "as_of": now_iso(),
    }
    if request.get("strict"):
        if base_qty is not None and used is not None and \
                used > base_qty + 1e-9:
            raise DocFlowMetricsError(
                "DOC_FLOW_METRIC_OVER_BASIS",
                "指标 %s 用量 %.9g 超过基准 %.9g（subject=%s/%s）" %
                (metric_code, used, base_qty, subject["bo"], subject["id"]),
                status=409,
                details={"metric": metric_code,
                         "subject": _public_subject(subject),
                         "base_qty": base_qty, "used": used})
    return envelope


def query_metrics(app_ds: Any, payload: Dict[str, Any], *,
                  config: Any = None) -> Dict[str, Any]:
    """只读指标查询入口（单 subject 返回 envelope，批量返回 items）。"""
    cfg = load_metric_config(config)
    request = _parse_request(payload, cfg)
    compiled = _compile_request(request)
    table_columns = _actual_edge_columns(app_ds)
    rows: List[Tuple] = []
    missing_required = any(
        [col for col in comp["requires_columns"]
         if col not in table_columns]
        for comp in compiled["components"]
    )
    if compiled["basis"] == "origin_line":
        missing_required = missing_required or any(
            col not in table_columns for col in ("biz_ref_type", "biz_ref_id"))
    if not missing_required:
        rows = _fetch_rows(app_ds, request, compiled)
    if compiled["basis"] == "origin_line" and not missing_required:
        try:
            probe = app_ds.execute(
                "SELECT COUNT(*), "
                "SUM(CASE WHEN COALESCE(biz_ref_type,'')<>'' AND "
                "COALESCE(biz_ref_id,'')<>'' THEN 1 ELSE 0 END) "
                "FROM {0} WHERE tenant_id=?".format(DOC_FLOW_EDGE_TABLE),
                (request["tenant_id"],)
            ).fetchall()
            total = int(probe[0][0] or 0) if probe else 0
            structured = int(probe[0][1] or 0) if probe else 0
            request["origin_refs_present"] = (total == 0) or (structured > 0)
        except Exception:  # noqa: BLE001 - 无结构化引用列时保持 fail-closed 由上面分支处理
            request["origin_refs_present"] = False

    envelopes: List[Dict[str, Any]] = []
    for subject in request["subjects"]:
        base_qty = subject.get("base_qty", request["base_qty"])
        envelope = _evaluate_subject(
            subject, rows, compiled, len(compiled["components"]),
            request, base_qty, table_columns)
        if request["strict"] and envelope.get("status") != "resolved":
            raise DocFlowMetricsError(
                "DOC_FLOW_METRIC_BASIS_UNRESOLVED",
                "指标 %s 基准/原单引用不可解析（subject=%s/%s）" %
                (request["metric"], subject["bo"], subject["id"]),
                status=409,
                details={"metric": request["metric"],
                         "subject": _public_subject(subject),
                         "reason": envelope.get("reason"),
                         "warnings": envelope.get("warnings")})
        envelopes.append(envelope)

    if request["batch"]:
        return {
            "metric": request["metric"],
            "as_of": now_iso(),
            "count": len(envelopes),
            "items": envelopes,
        }
    return envelopes[0]


def list_metric_specs(config: Any = None) -> List[Dict[str, Any]]:
    """返回指标声明摘要（只读展示/校验用）。"""
    cfg = load_metric_config(config)
    return [
        {
            "metric_code": m["metric_code"],
            "display_name": m.get("display_name") or "",
            "description": m.get("description") or "",
            "kind": m.get("kind"),
            "basis": m.get("basis") or "source_line",
            "value_role": m.get("value_role") or "used",
        }
        for m in cfg["metrics"]
    ]
