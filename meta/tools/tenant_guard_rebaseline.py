# -*- coding: utf-8 -*-
"""[WP6 2026-12-23] 租户静态护栏专用重算命令（带审批治理 + diff 报告）。

用法：
  python -m meta.tools.tenant_guard_rebaseline --reason "..." \
      --approval "spec-..." --owner tenant-guard-governance \
      --expires-at 2027-06-30 --report test_temp/rebaseline.json
  python -m meta.tools.tenant_guard_rebaseline ... --apply

无 --apply 只输出 diff 审计报告，不修改任何基线；--apply 才写入：
  - meta/tests/service/tenant/test_tenant_paths_all.py 的 BASELINES 常量
  - tenant_raw_sql_baseline.json（追加 rebaseline 条目 + 更新口径指纹 + 治理版本）
  - tenant_raw_sql_files.json（按文件快照全量对账）
  - tenant_blindspot_baseline.json（按文件基线全量对账）
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

TENANT_DIR = ROOT / "meta" / "tests" / "service" / "tenant"


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reason", required=True)
    parser.add_argument("--approval", required=True)
    parser.add_argument("--owner", default="tenant-guard-governance")
    parser.add_argument("--expires-at", required=True, help="YYYY-MM-DD")
    parser.add_argument("--report", default="")
    parser.add_argument("--apply", action="store_true")
    return parser.parse_args(argv)


def _raw_sql_report(mod):
    literal, dynamic, write = mod._collect()
    counts = {scope: {"literal": 0, "dynamic": 0, "write": 0}
              for scope in mod.BASELINES}
    for kind, items in zip(("literal", "dynamic", "write"),
                           (literal, dynamic, write)):
        for rel, *_ in items:
            scope = mod._scope_of(rel)
            if scope in counts:
                counts[scope][kind] += 1
    files = mod._per_file_counts()
    snapshot = mod._load_snapshot()
    new_files = sorted(rel for rel in files if rel not in snapshot)
    ledger = json.loads(mod.LEDGER_PATH.read_text(encoding="utf-8"))
    return {
        "counts": counts,
        "baselines": mod.BASELINES,
        "delta": {
            scope: {k: counts[scope][k] - mod.BASELINES[scope][k]
                    for k in ("literal", "dynamic", "write")}
            for scope in counts
        },
        "fingerprint_before": ledger.get("tenant_scope_fingerprint"),
        "fingerprint_after": mod._scope_fingerprint(),
        "files": files,
        "new_files": new_files,
    }


def _blindspot_report(mod):
    current = mod.collect_current()
    baseline = mod._load_baseline() or {}
    return {
        "current": current,
        "counts": {
            "pct_dynamic": sum(v.get("pct_dynamic", 0)
                               for v in current["files"].values()),
            "join_tenant": sum(v.get("join_tenant", 0)
                               for v in current["files"].values()),
            "files": len(current["files"]),
            "native_sqlite_files": len(current["native_sqlite_files"]),
        },
        "baseline_counts": {
            "files": len(baseline.get("files", {})),
            "native_sqlite_files": len(baseline.get("native_sqlite_files", [])),
        },
        "new_files": sorted(rel for rel in current["files"]
                            if rel not in baseline.get("files", {})),
    }


def _update_baselines_constant(counts):
    path = TENANT_DIR / "test_tenant_paths_all.py"
    text = path.read_text(encoding="utf-8")
    order = ["business", "meta_other", "scripts"]
    scopes = [s for s in order if s in counts] + [
        s for s in sorted(counts) if s not in order]
    lines = ["BASELINES = {"]
    for scope in scopes:
        value = counts[scope]
        lines.append(
            '    "%s": {"literal": %d, "dynamic": %d, "write": %d},'
            % (scope, value["literal"], value["dynamic"], value["write"]))
    lines.append("}\n")
    replacement = "\n".join(lines)
    pattern = re.compile(r"(?ms)^BASELINES = \{\n.*?\n\}\n")
    new_text, n = pattern.subn(replacement + "\n", text, count=1)
    if n != 1:
        raise RuntimeError("未找到 BASELINES 常量块，无法自动更新")
    path.write_text(new_text, encoding="utf-8")


def _apply_raw_sql(mod, report, args, today):
    _update_baselines_constant(report["counts"])
    ledger_path = mod.LEDGER_PATH
    ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    ledger["governance_version"] = 2
    ledger["governance_from"] = today
    ledger["tenant_scope_fingerprint"] = report["fingerprint_after"]
    series = ledger.setdefault("series", {})
    governance = {
        "reason": args.reason,
        "approval": args.approval,
        "owner": args.owner,
        "expires_at": args.expires_at,
    }
    for scope, counts in report["counts"].items():
        entries = series.setdefault(scope, [])
        entry = {
            "date": today,
            **{k: counts[k] for k in ("literal", "dynamic", "write")},
        }
        local_only = (counts["literal"] == 0 and counts["dynamic"] == 0
                      and counts["write"] == 0)
        if entries:
            last = entries[-1]
            if all(last.get(k) == counts[k]
                   for k in ("literal", "dynamic", "write")):
                continue  # 持平且指纹已更新时无需追加
            if not local_only:
                # 抬升或变化必须走 rebaseline；下降可直接追加
                if any(counts[k] > last.get(k, 0)
                       for k in ("literal", "dynamic", "write")):
                    entry["rebaseline"] = True
                    entry.update(governance)
                else:
                    entry["reason"] = args.reason
            else:
                entry["rebaseline"] = True
                entry.update(governance)
        else:
            entry["rebaseline"] = True
            entry.update(governance)
        entries.append(entry)
    ledger_path.write_text(
        json.dumps(ledger, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    snapshot = {
        "_note": (
            "按文件 raw SQL 绕过快照（棘轮：任何文件只能下降，新文件必须为 0）。"
            "刷新只能调低：设置 TENANT_RAW_SQL_SNAPSHOT_UPDATE=1 后跑本文件的测试；"
            "口径/存量对账必须由 meta.tools.tenant_guard_rebaseline 带审批重算。"
        ),
        "rebaseline": {
            "date": today, **governance,
        },
        "files": {rel: value for rel, value in sorted(report["files"].items())
                  if any(value.values())},
    }
    mod.SNAPSHOT_PATH.write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def _apply_blindspot(mod, report, args, today):
    governance = {
        "date": today,
        "reason": args.reason,
        "approval": args.approval,
        "owner": args.owner,
        "expires_at": args.expires_at,
    }
    current = report["current"]
    mod._write_baseline(current["files"], current["native_sqlite_files"], governance)


def main(argv=None):
    args = _parse_args(argv)
    try:
        expiry = date.fromisoformat(args.expires_at)
    except ValueError:
        raise SystemExit("--expires-at 必须为 YYYY-MM-DD")
    today = date.today().isoformat()
    if expiry.isoformat() < today:
        raise SystemExit("--expires-at 已过期，拒绝重算")

    paths_mod = _load_module(
        "tenant_paths_all_rebaseline",
        TENANT_DIR / "test_tenant_paths_all.py")
    blind_mod = _load_module(
        "tenant_blindspots_rebaseline",
        TENANT_DIR / "test_tenant_blindspots.py")

    raw_report = _raw_sql_report(paths_mod)
    blind_report = _blindspot_report(blind_mod)
    report = {
        "generated_at": today,
        "reason": args.reason,
        "approval": args.approval,
        "owner": args.owner,
        "expires_at": args.expires_at,
        "raw_sql": {
            "counts": raw_report["counts"],
            "baselines": raw_report["baselines"],
            "delta": raw_report["delta"],
            "fingerprint_before": raw_report["fingerprint_before"],
            "fingerprint_after": raw_report["fingerprint_after"],
            "new_files_count": len(raw_report["new_files"]),
            "new_files": raw_report["new_files"],
        },
        "blindspot": {
            "counts": blind_report["counts"],
            "baseline_counts": blind_report["baseline_counts"],
            "new_files_count": len(blind_report["new_files"]),
            "new_files": blind_report["new_files"],
        },
    }
    if args.report:
        report_path = Path(args.report)
        if not report_path.is_absolute():
            report_path = ROOT / report_path
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")

    print(json.dumps({k: report[k] for k in ("raw_sql", "blindspot")},
                     ensure_ascii=False, indent=2)[:4000])

    if not args.apply:
        print("\n[dry-run] 未修改基线；确认 diff 后加 --apply 写入。")
        return 0
    _apply_raw_sql(paths_mod, raw_report, args, today)
    _apply_blindspot(blind_mod, blind_report, args, today)
    print("\n[applied] BASELINES / ledger / snapshot / blindspot baseline 已更新。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
