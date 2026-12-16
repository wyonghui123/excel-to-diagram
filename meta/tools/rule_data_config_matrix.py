# -*- coding: utf-8 -*-
"""规则化配置主数据清单（D1）—— 生成 / 校验

定位：
  本清单治理的是**数据驱动的业务规则**（pricing_determination / calc_procedure /
  lookup_sequence / rate_* / sourcing_rule* / control_parameter_* 等配置 BO 表），
  **不是** YAML rules[] 规则：不申请 rule ID，也不进 rule_catalog / 执行矩阵。

职责：
  1. 逐表登记：域、层（L2 租户配置 / L3 个人偏好）、匹配维度键、排序/优先级字段、
     生效期字段、状态字段、属主字段、升级策略、种子来源、消费服务；
  2. 从 schema YAML 校验登记项：schema 存在、table_name 一致、元数据字段在 schema
     中真实存在、`tenancy` 为租户口径、`audit.enabled` 为 true；
  3. 漂移守卫：任何以配置域前缀命名的 schema 表（见 `CONFIG_PREFIXES`）都必须登记为
     配置资产或显式列入 `EXCLUDED_TABLES`（事实/结果数据），否则报错；
  4. 产物：`meta/generated/rule_data_config_matrix.json`（含 digest）。

用法：
  python -m meta.tools.rule_data_config_matrix --write
  python -m meta.tools.rule_data_config_matrix --check
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Tuple

from meta.core import yaml_compat as yaml
from meta.core.tenancy import is_tenant_scoped
from meta.tools.rule_execution_matrix import load_tracked_schema_docs

ROOT = Path(__file__).resolve().parents[2]
OUT_JSON = ROOT / "meta" / "generated" / "rule_data_config_matrix.json"
GENERATOR = "meta/tools/rule_data_config_matrix.py"
REFERENCE_DATE = "2026-12-16"

#: 配置域表名前缀：命中即必须登记（配置资产或显式事实表豁免）
CONFIG_PREFIXES = (
    "pricing_",
    "calc_",
    "lookup_sequence",
    "rate_",
    "sourcing_",
    "control_parameter_",
    "line_type_assignment",
    "currency_rate",
    "filter_variant",
)

#: 升级策略口径
TEMPLATE_DEFAULTS_ONLY = "template_insert_defaults_only"  # 只插缺省、保留客户值
TENANT_OWNED_RUNTIME = "tenant_owned_runtime"            # 租户运行期自建数据


def _asset(table: str, schema: str, domain: str, layer: str,
           dimensions: List[str], priority_fields: List[str],
           validity_fields: List[str], status_field: str,
           owner_field: str, upgrade_policy: str,
           seed_sources: List[str], consumers: List[str]) -> Dict[str, Any]:
    return {
        "table": table,
        "schema": schema,
        "domain": domain,
        "layer": layer,
        "dimensions": dimensions,
        "priority_fields": priority_fields,
        "validity_fields": validity_fields,
        "status_field": status_field,
        "owner_field": owner_field,
        "upgrade_policy": upgrade_policy,
        "seed_sources": seed_sources,
        "consumers": consumers,
    }


#: 配置资产登记表（新增配置表须在此登记；只登记配置语义，不申请 rule ID）
CONFIG_ASSETS: List[Dict[str, Any]] = [
    # ===== 定价域 =====
    _asset(
        "pricing_determinations", "pricing_determination.yaml", "pricing", "L2",
        ["sales_org_id", "order_type_id"], ["seq"], ["valid_from", "valid_to"],
        "status", "", TEMPLATE_DEFAULTS_ONLY,
        ["meta/core/pricing_seed.py"],
        ["meta/services/pricing_determination_service.py"],
    ),
    _asset(
        "pricing_periods", "pricing_period.yaml", "pricing", "L2",
        ["period_type"], [], [], "", "", TEMPLATE_DEFAULTS_ONLY,
        ["meta/core/pricing_seed.py"],
        ["meta/services/pricing_service.py"],
    ),
    _asset(
        "calc_procedures", "calc_procedure.yaml", "pricing", "L2",
        ["procedure_type"], [], [], "", "", TEMPLATE_DEFAULTS_ONLY,
        ["meta/core/pricing_seed.py"],
        ["meta/services/pricing_service.py"],
    ),
    _asset(
        "calc_procedure_steps", "calc_procedure_step.yaml", "pricing", "L2",
        ["calc_procedure_id", "element_type", "rate_type_id"], ["seq"],
        [], "", "", TEMPLATE_DEFAULTS_ONLY,
        ["meta/core/pricing_seed.py"],
        ["meta/services/pricing_service.py"],
    ),
    _asset(
        "lookup_sequences", "lookup_sequence.yaml", "pricing", "L2",
        ["code"], [], [], "", "", TEMPLATE_DEFAULTS_ONLY,
        ["meta/core/pricing_seed.py"],
        ["meta/services/pricing_service.py"],
    ),
    _asset(
        "rate_types", "rate_type.yaml", "pricing", "L2",
        ["code"], [], [], "", "", TEMPLATE_DEFAULTS_ONLY,
        ["meta/core/pricing_seed.py"],
        ["meta/services/pricing_service.py"],
    ),
    _asset(
        "rate_tables", "rate_table.yaml", "pricing", "L2",
        ["type", "currency", "owner_org_id", "party_id"], [], [],
        "status", "", TEMPLATE_DEFAULTS_ONLY,
        ["meta/core/pricing_seed.py"],
        ["meta/services/pricing_service.py"],
    ),
    _asset(
        "rate_records", "rate_record.yaml", "pricing", "L2",
        ["rate_table_id", "key_schema_id", "rate_type_id", "keys"],
        ["priority"], ["valid_from", "valid_to"], "status", "",
        TEMPLATE_DEFAULTS_ONLY,
        ["meta/core/pricing_seed.py"],
        ["meta/services/pricing_service.py"],
    ),
    _asset(
        "rate_cards", "rate_card.yaml", "pricing", "L2",
        ["supplier_party_id", "currency_code"], [], ["valid_from", "valid_to"],
        "status", "", TEMPLATE_DEFAULTS_ONLY,
        ["meta/core/pricing_seed.py"],
        ["meta/services/pricing_service.py"],
    ),
    _asset(
        "rate_card_lines", "rate_card_line.yaml", "pricing", "L2",
        ["rate_card_id", "job_role", "skill_level"], [], [], "", "",
        TEMPLATE_DEFAULTS_ONLY,
        ["meta/core/pricing_seed.py"],
        ["meta/services/pricing_service.py"],
    ),
    # ===== 寻源域 =====
    _asset(
        "sourcing_rules", "sourcing_rule.yaml", "sourcing", "L2",
        ["rule_usage"], [], ["effectivity_start", "effectivity_end"],
        "status", "", TEMPLATE_DEFAULTS_ONLY,
        ["meta/migrations/v340__sourcing_rule_seed.py"],
        ["meta/services/sourcing_service.py"],
    ),
    _asset(
        "sourcing_rule_lines", "sourcing_rule_line.yaml", "sourcing", "L2",
        ["rule_id", "source_type"], ["seq", "rank"],
        ["effectivity_start", "effectivity_end"], "", "",
        TEMPLATE_DEFAULTS_ONLY,
        ["meta/migrations/v340__sourcing_rule_seed.py"],
        ["meta/services/sourcing_service.py"],
    ),
    _asset(
        "sourcing_rule_assignments", "sourcing_rule_assignment.yaml", "sourcing", "L2",
        ["rule_id", "scope_type", "scope_ref_id"], ["specificity_rank", "seq"],
        ["effectivity_start", "effectivity_end"], "status", "",
        TEMPLATE_DEFAULTS_ONLY,
        ["meta/migrations/v340__sourcing_rule_seed.py"],
        ["meta/services/sourcing_service.py"],
    ),
    _asset(
        "sourcing_mode_policies", "sourcing_mode_policy.yaml", "sourcing", "L2",
        ["item_group_id", "item_id", "org_id"], [], [], "status", "",
        TEMPLATE_DEFAULTS_ONLY,
        ["meta/migrations/v341__sourcing_mode_policy_seed.py"],
        ["meta/services/sourcing_service.py"],
    ),
    # ===== 业务参数域（B21 最小切片）=====
    _asset(
        "control_parameter_defs", "control_parameter_def.yaml", "parameter", "L2",
        ["code", "domain", "target_bo"], [], [], "status", "",
        TEMPLATE_DEFAULTS_ONLY,
        ["meta/scripts/init_sales_config_seed.py"],
        ["meta/services/control_parameter_service.py"],
    ),
    _asset(
        "control_parameter_values", "control_parameter_value.yaml", "parameter", "L2",
        ["control_parameter_id", "org_id", "document_type_id", "line_type_id",
         "item_group_id"],
        ["specificity_rank"], [], "status", "", TEMPLATE_DEFAULTS_ONLY,
        ["meta/scripts/init_sales_config_seed.py"],
        ["meta/services/control_parameter_service.py"],
    ),
    _asset(
        "line_type_assignments", "line_type_assignment.yaml", "parameter", "L2",
        ["document_type_id", "item_group_id"], ["specificity_rank"],
        [], "status", "", TEMPLATE_DEFAULTS_ONLY,
        ["meta/scripts/init_sales_config_seed.py"],
        ["meta/services/control_parameter_service.py"],
    ),
    _asset(
        "currency_rates", "currency_rate.yaml", "parameter", "L2",
        ["currency_id", "to_currency_id", "rate_type"], [], ["valid_from"],
        "", "", TEMPLATE_DEFAULTS_ONLY,
        ["meta/scripts/init_sales_config_seed.py"],
        ["meta/services/currency_rate_guard_service.py"],
    ),
    # ===== 个人偏好域（L3）=====
    _asset(
        "filter_variants", "filter_variant.yaml", "preference", "L3",
        ["user_id", "object_type"], [], [], "", "user_id",
        TENANT_OWNED_RUNTIME,
        [],
        ["meta/api/filter_variant_api.py"],
    ),
]

#: 命中配置域前缀但属于事实/结果数据的表（显式豁免，需写明原因）
EXCLUDED_TABLES: List[Dict[str, str]] = [
    {"table": "calc_details", "schema": "calc_detail.yaml",
     "reason": "定价计算结果明细（事实数据），非配置"},
    {"table": "calc_results", "schema": "calc_result.yaml",
     "reason": "定价计算结果头（事实数据），非配置"},
]


def _canonical(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"))


def _digest(payload: Any) -> str:
    return hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()


@lru_cache(maxsize=1)
def _base_docs() -> Tuple[Any, ...]:
    """全量 tracked schema 解析一次后缓存（540+ 文件解析约 6-7s）。"""
    return tuple(load_tracked_schema_docs())


def _schema_index(docs: List[Any]) -> Dict[str, Dict[str, Any]]:
    """schema 文件名 → 原始 YAML doc。"""
    index: Dict[str, Dict[str, Any]] = {}
    for fname, raw in docs:
        if isinstance(raw, dict) and not raw.get("_error"):
            index[fname] = raw
    return index


def _field_ids(raw: Dict[str, Any]) -> set:
    ids = set()
    for field in raw.get("fields") or []:
        if isinstance(field, dict) and field.get("id"):
            ids.add(str(field["id"]))
    return ids


def _table_of(raw: Dict[str, Any]) -> str:
    for key in ("table_name", "table", "physical_table"):
        value = raw.get(key)
        if value:
            return str(value).strip()
    return ""


def _audit_enabled(raw: Dict[str, Any]) -> bool:
    audit = raw.get("audit") or {}
    return bool(isinstance(audit, dict) and audit.get("enabled") is True)


def validate_registry(docs: List[Any] | None = None) -> List[str]:
    """登记项与 schema 源的一致性校验；返回问题列表（空 = 通过）。"""
    if docs is None:
        docs = list(_base_docs())
    index = _schema_index(docs)
    issues: List[str] = []

    registered = set()
    for asset in CONFIG_ASSETS:
        table = asset["table"]
        if table in registered:
            issues.append("配置资产重复登记：%s" % table)
        registered.add(table)

        schema_name = asset["schema"]
        raw = index.get(schema_name)
        if raw is None:
            issues.append("%s：schema 不存在或未跟踪：meta/schemas/%s"
                          % (table, schema_name))
            continue
        table_in_schema = _table_of(raw)
        if table_in_schema != table:
            issues.append("%s：schema.table_name=%s 与登记不一致"
                          % (table, table_in_schema or "<空>"))
        if not is_tenant_scoped(table):
            issues.append("%s：未按租户隔离（is_tenant_scoped=False）" % table)
        if not _audit_enabled(raw):
            issues.append("%s：schema audit.enabled 不为 true" % table)

        fields = _field_ids(raw)
        checked_fields = list(asset["dimensions"]) + list(asset["priority_fields"]) \
            + list(asset["validity_fields"])
        for key in ("status_field", "owner_field"):
            if asset.get(key):
                checked_fields.append(asset[key])
        for field_id in checked_fields:
            if field_id not in fields:
                issues.append("%s：登记字段 %s 不在 schema fields 中"
                              % (table, field_id))

        if asset["layer"] == "L3" and not asset.get("owner_field"):
            issues.append("%s：L3 个人偏好必须登记 owner_field" % table)

    excluded = {item["table"] for item in EXCLUDED_TABLES}
    for table in sorted(registered & excluded):
        issues.append("%s：同时出现在 CONFIG_ASSETS 与 EXCLUDED_TABLES" % table)

    # 漂移守卫：配置域前缀命中的 schema 表必须登记（或显式事实表豁免）
    for _fname, raw in docs:
        if not isinstance(raw, dict) or raw.get("_error"):
            continue
        table = _table_of(raw)
        if not table or not table.startswith(CONFIG_PREFIXES):
            continue
        if table not in registered and table not in excluded:
            issues.append("%s：命中配置域前缀但未登记（请在 CONFIG_ASSETS 或 "
                          "EXCLUDED_TABLES 登记）" % table)
    return issues


def build_matrix() -> Dict[str, Any]:
    index = _schema_index(list(_base_docs()))
    assets: List[Dict[str, Any]] = []
    for asset in sorted(CONFIG_ASSETS, key=lambda a: a["table"]):
        raw = index.get(asset["schema"]) or {}
        entry = dict(asset)
        entry["object_id"] = str(raw.get("id") or "")
        entry["audit_enabled"] = _audit_enabled(raw)
        entry["tenant_scoped"] = is_tenant_scoped(asset["table"])
        assets.append(entry)

    body: Dict[str, Any] = {
        "generator": GENERATOR,
        "date": REFERENCE_DATE,
        "config_prefixes": list(CONFIG_PREFIXES),
        "assets": assets,
        "excluded_tables": sorted(EXCLUDED_TABLES, key=lambda x: x["table"]),
        "summary": {
            "assets": len(assets),
            "by_layer": dict(sorted(Counter(a["layer"] for a in assets).items())),
            "by_domain": dict(sorted(Counter(a["domain"] for a in assets).items())),
            "excluded": len(EXCLUDED_TABLES),
        },
    }
    body["digest"] = _digest(body)
    return body


def render_matrix_json(matrix: Dict[str, Any]) -> str:
    return json.dumps(matrix, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def _write(matrix: Dict[str, Any]) -> None:
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(render_matrix_json(matrix), encoding="utf-8")


def _check(matrix: Dict[str, Any], issues: List[str]) -> List[str]:
    problems = list(issues)
    expected = render_matrix_json(matrix)
    if not OUT_JSON.exists():
        problems.append("缺少生成物：%s" % OUT_JSON.relative_to(ROOT))
    elif OUT_JSON.read_text(encoding="utf-8") != expected:
        problems.append("清单 JSON 已过期：%s" % OUT_JSON.relative_to(ROOT))
    return problems


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="规则化配置主数据清单生成/校验（D1）")
    parser.add_argument("--write", action="store_true", help="写入清单 JSON")
    parser.add_argument("--check", action="store_true", help="校验清单与登记一致性")
    args = parser.parse_args(argv)
    if not args.write and not args.check:
        parser.print_help()
        return 2

    matrix = build_matrix()
    issues = validate_registry()
    if args.write:
        if issues:
            for issue in issues:
                print("ERROR: " + issue, file=sys.stderr)
            return 1
        _write(matrix)
        print("rule_data_config_matrix: wrote %s (digest=%s, assets=%d)" % (
            OUT_JSON.relative_to(ROOT), matrix["digest"][:12],
            matrix["summary"]["assets"]))
    if args.check:
        problems = _check(matrix, issues)
        if problems:
            for problem in problems:
                print("ERROR: " + problem, file=sys.stderr)
            return 1
        print("rule_data_config_matrix: OK (digest=%s, assets=%d)" % (
            matrix["digest"][:12], matrix["summary"]["assets"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
