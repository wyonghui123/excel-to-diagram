# -*- coding: utf-8 -*-
"""
Schema drift 检查工具 - 对比本地 yaml 与本地/远端 DB schema

[v0.1 2026-09-22 PoC C 实证]
基于 meta.core.schema_generator.SchemaComparator 的封装,产出机读 drift 报告。
[L18 18.1 2026-12-20] 常态化修复：
  · 只比较可生成物理表对象（跳过 virtual / 视图 / 写锚 / 运行期托管表）；
  · SchemaComparator 已按生成器规则忽略 tenant_id / uid / updated_at 系统列；
  · 真正使用 --local 指定的 SQLite；非 --strict 仅报告不阻断，--strict 有 drift 才 exit 1；
  · 报告写入 --json 指定路径（CI 写 test_temp/，不覆盖入库快照）。

用法:
    python -m meta.tools.drift_check                          # 默认 sqlite meta/architecture.db
    python -m meta.tools.drift_check --local meta/architecture.db
    python -m meta.tools.drift_check --json .drift_report.json   # 输出 JSON
    python -m meta.tools.drift_check --strict                    # 严格模式 (任何 drift 即 exit 1)
"""
import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List

from meta.core.yaml_loader import register_from_directory, get_yaml_schema_dir
from meta import registry, get_meta_object
from meta.core.models import ObjectType
from meta.core.schema_generator import (
    RUNTIME_MANAGED_TABLES,
    SchemaComparator,
    is_write_anchor,
)
from meta.core.datasource import get_data_source
from meta.core.backend_contracts import BACKEND_SQLITE, resolve_backend_for_dialect


_SUPPORTED_BACKENDS = frozenset({BACKEND_SQLITE})
DRIFT_REPORT_FILE = "meta/schemas/.drift_report.json"
DRIFT_DB_PATH = "meta/architecture.db"
DRIFT_BASELINE_FILE = "meta/tools/drift_check_baseline.json"


def _drift_reasons(report: Dict[str, Any]) -> bool:
    return bool(
        not report.get("exists")
        or report.get("missing_columns")
        or report.get("extra_columns")
        or report.get("type_mismatches")
    )


def _load_baseline(path: str = DRIFT_BASELINE_FILE) -> Dict[str, Any]:
    baseline_path = Path(path)
    if not baseline_path.exists():
        return {}
    try:
        data = json.loads(baseline_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    allowed = data.get("allowed_drift") if isinstance(data, dict) else {}
    return allowed if isinstance(allowed, dict) else {}


def _type_mismatch_columns(report: Dict[str, Any]) -> List[str]:
    result: List[str] = []
    for item in report.get("type_mismatches") or ():
        if isinstance(item, dict):
            result.append(str(item.get("column") or ""))
        else:
            result.append(str(item))
    return [col for col in result if col]


def _is_baselined(report: Dict[str, Any],
                  allowed_drift: Dict[str, Any]) -> bool:
    if not _drift_reasons(report):
        return True
    allowed = allowed_drift.get(str(report.get("object_id"))) or {}
    if not isinstance(allowed, dict):
        return False
    if not report.get("exists"):
        return bool(allowed.get("exists_false"))
    if not set(report.get("missing_columns") or ()) <= set(
            allowed.get("missing_columns") or ()):
        return False
    if not set(report.get("extra_columns") or ()) <= set(
            allowed.get("extra_columns") or ()):
        return False
    if not set(_type_mismatch_columns(report)) <= set(
            allowed.get("type_mismatches") or ()):
        return False
    return True


def _skip_reason(obj) -> str:
    if not obj.table_name:
        return "no_table"
    if obj.object_type == ObjectType.VIRTUAL:
        return "virtual"
    if (obj.object_type == ObjectType.VIEW
            or getattr(obj, "is_view", False) or is_write_anchor(obj)):
        return "view_or_anchor"
    if obj.table_name in RUNTIME_MANAGED_TABLES:
        return "runtime_managed"
    return ""


def check_all_objects(strict_mode: bool = False,
                      db_path: str = DRIFT_DB_PATH,
                      baseline_path: str = DRIFT_BASELINE_FILE,
                      use_baseline: bool = True) -> Dict[str, Any]:
    """对所有 yaml 物理表对象做 drift 检测（基线内既有 drift 不算违规）。"""
    if not registry.list_objects():
        register_from_directory(get_yaml_schema_dir())

    ds = get_data_source(BACKEND_SQLITE, database=str(db_path))
    comparator = SchemaComparator(ds)

    reports: List[Dict[str, Any]] = []
    skipped: Dict[str, str] = {}
    for obj_id in registry.list_objects():
        obj = get_meta_object(obj_id)
        if not obj:
            continue
        reason = _skip_reason(obj)
        if reason:
            skipped[obj_id] = reason
            continue
        report = comparator.compare(obj)
        reports.append(report)

    allowed_drift = _load_baseline(baseline_path) if use_baseline else {}
    drifted = [report for report in reports if _drift_reasons(report)]
    baselined = [report["object_id"] for report in drifted
                 if _is_baselined(report, allowed_drift)]
    violations = [report["object_id"] for report in drifted
                  if not _is_baselined(report, allowed_drift)]
    return {
        "source": BACKEND_SQLITE,
        "local_db": str(db_path),
        "yaml_objects_scanned": len(reports),
        "yaml_objects_with_drift": len(drifted),
        "drift_violations": violations,
        "baselined_drift_objects": baselined,
        "skipped_objects": skipped,
        "reports": reports,
        "timestamp": __import__("datetime").datetime.now().isoformat(),
    }


def print_summary(drift: Dict[str, Any]):
    print("=== Schema drift 检测 ===")
    print(f"数据库: {drift.get('local_db')}")
    print(f"yaml 对象: {drift['yaml_objects_scanned']}")
    print(f"含 drift: {drift['yaml_objects_with_drift']}")
    baselined = drift.get("baselined_drift_objects") or []
    violations = drift.get("drift_violations") or []
    if baselined:
        print(f"基线内既有 drift: {len(baselined)} 个对象")
    skipped = drift.get("skipped_objects") or {}
    if skipped:
        print(f"跳过(视图/运行期/虚拟): {len(skipped)}")
    print()

    if drift["yaml_objects_with_drift"] == 0 or not violations:
        print("[OK] 无新增 drift, schema 与 yaml 一致")
        return

    print(f"[FAIL] 发现 {len(violations)} 个对象的新增 drift:")
    violation_set = set(violations)
    for r in drift["reports"]:
        if r.get("object_id") not in violation_set:
            continue
        print(f"\n  - {r['object_id']} ({r['table_name']})")
        if not r["exists"]:
            print("    表不存在")
        if r["missing_columns"]:
            print(f"    缺失列: {r['missing_columns']}")
        if r["extra_columns"]:
            print(f"    多余列: {r['extra_columns']}")
        if r["type_mismatches"]:
            print(f"    类型漂移: {r['type_mismatches']}")


def save_report(drift: Dict[str, Any], path: str = DRIFT_REPORT_FILE):
    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(drift, f, indent=2, ensure_ascii=False)
    print(f"[WRITE] {out_path} size={os.path.getsize(out_path)} bytes")


def main():
    parser = argparse.ArgumentParser(description="Schema drift 检查工具")
    parser.add_argument("--source", default=BACKEND_SQLITE,
                        help="数据源后端（当前仅支持 sqlite）")
    parser.add_argument("--local", default=DRIFT_DB_PATH,
                        help="本地数据库路径（默认 meta/architecture.db）")
    parser.add_argument("--json", default=DRIFT_REPORT_FILE, help="输出 JSON 路径")
    parser.add_argument("--strict", action="store_true",
                        help="严格模式 (存在基线外新增 drift 即 exit 1)")
    parser.add_argument("--no-baseline", action="store_true",
                        help="不使用存量基线，所有 drift 均视为违规")
    args = parser.parse_args()

    if resolve_backend_for_dialect(args.source) not in _SUPPORTED_BACKENDS:
        print("[ERROR] drift_check 当前仅支持 sqlite 数据源")
        sys.exit(2)

    try:
        drift = check_all_objects(
            db_path=args.local, use_baseline=not args.no_baseline)
    except Exception as e:
        print(f"[ERROR] drift check 失败: {e}")
        sys.exit(2)

    print_summary(drift)
    save_report(drift, args.json)

    if args.strict and drift.get("drift_violations"):
        sys.exit(1)


if __name__ == "__main__":
    main()
