# -*- coding: utf-8 -*-
"""[B18 2026-12-16] platform_check --all 存量 ERROR 按域拆分棘轮（只降不升）。

口径：
  · 统计对象 = `platform_check.collect(MECHANISMS)` 中 level == ERROR 的条目
    （与 `python -m meta.tools.platform_check --all --json` 同口径，WARN 不纳入）；
  · 域划分 = 由 `bo` 确定性关键词归类（`classify_domain`），无随机/时间因素，
    保证基线与矩阵产物可重放；
  · 基线文件 `meta/config/platform_domain_ratchet.json`，任何
    `(domain, mechanism)` 计数不得高于基线；`--write-baseline` 只允许下降/持平，
    不允许上涨；不触碰既有 `platform_baseline.json`，不新增豁免。

用法：
    python -m meta.tools.domain_ratchet --write-baseline
    python -m meta.tools.domain_ratchet --check
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[2]
BASELINE_PATH = ROOT / "meta" / "config" / "platform_domain_ratchet.json"

#: 域分类关键词（按序匹配，先命中先归属；未命中归 other）
DOMAIN_KEYWORDS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("hcm", (
        "attendance", "absence", "benefit", "calibration", "comp_time",
        "employee", "external_worker", "gig", "goal", "headcount",
        "internal_opportunity", "journey", "labor", "offer", "payroll",
        "performance", "person", "piece_rate", "qualification",
        "recruiting", "skill", "payslip", "org_membership",
    )),
    ("retail", ("retail", "store_")),
    ("sales", ("sales", "customer", "quotation", "promotion", "pickup",
               "cash_drawer")),
    ("procurement", ("purchase", "supplier", "sourcing", "procurement",
                     "requisition", "vendor_invoice")),
    ("inventory", ("inventory", "stock", "receipt", "issue", "shipment",
                   "transfer", "warehouse", "allocation", "freight",
                   "delivery", "fulfillment", "barcode", "variant_item",
                   "wave_template", "item_", "handling_unit", "serial")),
    ("manufacturing", ("work_order", "production", "manufacturing", "bom",
                       "routing", "work_center", "engineering_change",
                       "quality", "inspection", "operation")),
    ("finance", ("finance", "invoice", "payment", "billing", "ledger",
                 "posting", "cost", "accrual", "settlement", "tax",
                 "journal", "accounting", "rebate", "gl_")),
    ("platform", ("<platform>", "platform", "audit", "schema", "tenant",
                  "auth", "role", "permission", "menu", "enum", "meta",
                  "number_sequence", "migration", "pii_", "process_instance")),
)

DOMAINS = tuple(name for name, _keywords in DOMAIN_KEYWORDS) + ("other",)


def classify_domain(bo: Any) -> str:
    """按 bo 关键词确定性归类；无法识别归 other。"""
    text = str(bo or "").strip().lower()
    if not text:
        return "other"
    for domain, keywords in DOMAIN_KEYWORDS:
        for keyword in keywords:
            if keyword in text:
                return domain
    return "other"


def build_counts(errors: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
    domains: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
    mechanisms: Counter = Counter()
    total = 0
    for issue in errors:
        if str(issue.get("level") or "").upper() != "ERROR":
            continue
        domain = classify_domain(issue.get("bo", ""))
        mechanism = str(issue.get("mechanism") or "unknown")
        domains[domain][mechanism] += 1
        mechanisms[mechanism] += 1
        total += 1
    return {
        "domains": {
            domain: dict(sorted(items.items()))
            for domain, items in sorted(domains.items())
        },
        "mechanisms": dict(sorted(mechanisms.items())),
        "total": total,
    }


def collect_current(mechanisms: Optional[Sequence[str]] = None
                    ) -> Dict[str, Any]:
    from meta.tools import platform_check as pc
    selected = tuple(mechanisms) if mechanisms else tuple(pc.MECHANISMS)
    issues = pc.collect(selected)
    return build_counts(issues)


def build_baseline_payload(counts: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "version": 1,
        "source": "python -m meta.tools.platform_check --all --json",
        "note": "存量 ERROR 按域×机制棘轮，只降不升；WARN 不计入；不新增豁免",
        "domains": counts.get("domains", {}),
        "mechanisms": counts.get("mechanisms", {}),
        "total": int(counts.get("total", 0)),
    }


def ratchet_violations(current: Dict[str, Any], baseline: Dict[str, Any]
                       ) -> List[str]:
    """比较当前计数与基线：任何 (domain, mechanism) / mechanism / total 上涨即违规。"""
    problems: List[str] = []
    base_domains = baseline.get("domains") or {}
    cur_domains = current.get("domains") or {}
    for domain in sorted(cur_domains):
        cur_items = cur_domains.get(domain) or {}
        base_items = base_domains.get(domain) or {}
        for mechanism in sorted(cur_items):
            cur_count = int(cur_items.get(mechanism, 0))
            base_count = int(base_items.get(mechanism, 0))
            if cur_count > base_count:
                problems.append(
                    "域 %s 机制 %s 计数上涨: %d > 基线 %d"
                    % (domain, mechanism, cur_count, base_count))
    base_mechanisms = baseline.get("mechanisms") or {}
    cur_mechanisms = current.get("mechanisms") or {}
    for mechanism in sorted(cur_mechanisms):
        cur_count = int(cur_mechanisms.get(mechanism, 0))
        base_count = int(base_mechanisms.get(mechanism, 0))
        if cur_count > base_count:
            problems.append(
                "机制 %s 计数上涨: %d > 基线 %d"
                % (mechanism, cur_count, base_count))
    cur_total = int(current.get("total", 0))
    base_total = int(baseline.get("total", 0))
    if cur_total > base_total:
        problems.append("ERROR 总数上涨: %d > 基线 %d" % (cur_total, base_total))
    return problems


def load_baseline(path: Path = BASELINE_PATH) -> Dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def save_baseline(counts: Dict[str, Any], path: Path = BASELINE_PATH) -> Path:
    payload = build_baseline_payload(counts)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    return path


def check_baseline(path: Path = BASELINE_PATH,
                   mechanisms: Optional[Sequence[str]] = None
                   ) -> Tuple[List[str], Dict[str, Any], Dict[str, Any]]:
    current = collect_current(mechanisms)
    baseline = load_baseline(path)
    return ratchet_violations(current, baseline), current, baseline


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="platform_check 全量 ERROR 按域棘轮")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--write-baseline", action="store_true",
                       help="写入/下降基线（禁止上涨）")
    group.add_argument("--check", action="store_true",
                       help="校验当前计数不高于基线")
    args = parser.parse_args(argv)

    current = collect_current()
    if args.write_baseline:
        if BASELINE_PATH.is_file():
            old = load_baseline()
            problems = ratchet_violations(current, old)
            if problems:
                for problem in problems:
                    print("RATCHET: %s" % problem)
                print("拒绝写入：基线只降不升")
                return 1
            old_total = int(old.get("total", 0))
        else:
            old_total = None
        save_baseline(current)
        print("wrote %s total=%d domains=%d mechanisms=%d (old_total=%s)" % (
            BASELINE_PATH, current["total"], len(current["domains"]),
            len(current["mechanisms"]), old_total))
        return 0

    problems, current, baseline = check_baseline()
    print("current_total=%d baseline_total=%d" % (
        current.get("total", 0), baseline.get("total", 0)))
    for problem in problems:
        print("RATCHET: %s" % problem)
    if problems:
        return 1
    print("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
