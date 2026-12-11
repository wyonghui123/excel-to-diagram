# -*- coding: utf-8 -*-
"""``exchangeable`` 声明校验（S2）

依据: docs/specs/spec-tenant-model-2026-11-17/spec-cross-instance-collaboration-2026-11-21.md
      §3.2 FR-2 / FR-3、§4.3、§13 S2

规则（三项全部满足才允许声明 ``exchangeable: true``）：
1. 有状态字段（字段 id / db_column 含 ``status`` 或 ``state``）；
2. 有单据号列（``*_no`` / ``number``）；
3. 有行子表（其它 schema 的 ``parent_object`` 指向本对象）。

另外校验：
- ``exchangeable`` 必须是布尔值；
- 声明为 true 的对象必须在 uid 注册表 ``meta/uid_type_codes.yaml`` 中；
- 若字段 id 为 ``source_doc_uid``，其 ``reference_object``（如已声明）必须指向
  ``exchangeable: true`` 的对象 —— 跨边界引用只能指向可交换对象。

用法：
    python tools/validate_exchangeable.py           # 校验并列出声明对象
    python tools/validate_exchangeable.py --audit   # 额外列出 11 个边界对象候选的具备情况

退出码：0 = 通过；1 = 违规。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import yaml

# [perf-2026-12-11] 优先 libyaml C 实现（与 meta/core/yaml_compat.py 一致）：
# 460 个 schema 全量解析 17.5s → 约 2s，缺失时回退纯 Python SafeLoader。
_Loader = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)


def _safe_load(stream):
    return yaml.load(stream, Loader=_Loader)


ROOT = Path(__file__).resolve().parent.parent
SCHEMA_DIR = ROOT / "meta" / "schemas"
REGISTRY = ROOT / "meta" / "uid_type_codes.yaml"

#: 候选边界对象（部署期可跨实例流通的单据头，见 spec §3.3 与流程设计 §11）
#: 收货面以 delivery 为准：receipt 是视图、purchase_receipt_delivery 是写锚，
#: 两者都没有自有物理行（详见 spec §13 S2 实施状态）。
BOUNDARY_CANDIDATES = (
    "sales_quotation",
    "purchase_order",
    "purchase_contract",
    "sales_order",
    "delivery",
    "vendor_invoice",
    "customer_invoice",
    "service_request",
    "transfer_order",
    "fulfillment_order",
)

_STATUS_HINTS = ("status", "state")
_NUMBER_HINTS = ("_no", "number")


def load_schemas() -> list:
    items = []
    for path in sorted(SCHEMA_DIR.glob("*.yaml")):
        try:
            doc = _safe_load(path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001 - 单文件损坏单独报错
            items.append({"file": path.name, "error": str(exc)})
            continue
        if isinstance(doc, dict):
            doc["file"] = path.name
            items.append(doc)
    return items


def _field_names(doc: dict) -> list:
    names = []
    for field in doc.get("fields") or []:
        if not isinstance(field, dict):
            continue
        names.append(str(field.get("id") or "").lower())
        names.append(str(field.get("db_column") or "").lower())
    return [name for name in names if name]


def _has_status(names: list) -> bool:
    return any(any(hint in name for hint in _STATUS_HINTS) for name in names)


def _has_number(names: list) -> bool:
    return any(any(hint in name for hint in _NUMBER_HINTS) for name in names)


def _children_index(schemas: list) -> dict:
    index = {}
    for doc in schemas:
        parent = str(doc.get("parent_object") or "").strip()
        if parent:
            index.setdefault(parent, []).append(str(doc.get("id") or doc["file"]))
    return index


def evaluate(doc: dict, children: dict, registry: set) -> list:
    """返回不满足项列表（空列表 = 可声明）。"""
    problems = []
    object_id = str(doc.get("id") or "")
    table = str(doc.get("table_name") or "")
    if doc.get("is_view"):
        problems.append("视图 / 写锚没有自有物理表，不能作为可交换对象")
        return problems
    names = _field_names(doc)
    if not _has_status(names):
        problems.append("缺少状态字段（status/state）")
    if not _has_number(names):
        problems.append("缺少单据号列（*_no / number）")
    if not children.get(object_id):
        problems.append("没有行子表（parent_object 指向本对象）")
    if table not in registry:
        problems.append("不在 uid 注册表 %s 中" % REGISTRY.name)
    return problems


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="校验 exchangeable 声明")
    parser.add_argument("--audit", action="store_true", help="列出候选对象的具备情况")
    args = parser.parse_args(argv)

    schemas = load_schemas()
    errors = [item for item in schemas if "error" in item]
    children = _children_index(schemas)
    registry = set()
    if REGISTRY.is_file():
        registry = set((_safe_load(REGISTRY.read_text(encoding="utf-8")) or {}).keys())

    violations = []
    declared = []
    for doc in schemas:
        if "error" in doc:
            continue
        value = doc.get("exchangeable")
        if value is None:
            continue
        if not isinstance(value, bool):
            violations.append("%s: exchangeable 必须是布尔值（当前 %r）" % (doc["file"], value))
            continue
        if not value:
            continue
        problems = evaluate(doc, children, registry)
        if problems:
            violations.append(
                "%s: 声明 exchangeable 但 %s" % (doc["file"], "；".join(problems))
            )
        else:
            declared.append(str(doc.get("id")))

    # 跨边界引用：source_doc_uid 的 reference_object 必须可交换
    declared_set = set(declared)
    for doc in schemas:
        if "error" in doc:
            continue
        for field in doc.get("fields") or []:
            if not isinstance(field, dict):
                continue
            if str(field.get("id") or "") != "source_doc_uid":
                continue
            target = str(field.get("reference_object") or "").strip()
            if target and target not in declared_set:
                violations.append(
                    "%s.%s 引用 %s，但目标未声明 exchangeable"
                    % (doc["file"], field.get("id"), target)
                )

    for item in errors:
        violations.append("%s: YAML 解析失败: %s" % (item["file"], item["error"]))

    print("[exchangeable] 声明对象: %s" % (", ".join(sorted(declared)) or "（无）"))

    if args.audit:
        print("[exchangeable] 候选边界对象:")
        for object_id in BOUNDARY_CANDIDATES:
            doc = next((item for item in schemas if item.get("id") == object_id), None)
            if doc is None:
                print("  %-26s 未找到 schema" % object_id)
                continue
            problems = evaluate(doc, children, registry)
            state = "可声明" if not problems else "缺: " + "；".join(problems)
            print("  %-26s %s" % (object_id, state))

    if violations:
        for message in violations:
            print("[exchangeable] FAIL " + message, file=sys.stderr)
        return 1

    print("[exchangeable] OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
