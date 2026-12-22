# -*- coding: utf-8 -*-
"""生成 uid 类型码注册表 ``meta/uid_type_codes.yaml``（S1）。

依据: docs/specs/spec-tenant-model-2026-11-17/spec-cross-instance-collaboration-2026-11-21.md
      §12.1 类型码注册表 / §13 S1 步骤 1

规则：
- 来源 = ``meta/schemas/*.yaml`` 中「单据头 + 主数据」对象（``meta/core/uid_scope.py``
  白名单）：行、配置、关系、系统/平台对象不生成（spec v1.2 收紧 FR-1）；
- 派生算法确定：表名去复数后缀 → 多词取词首字母 / 单词取前 4 位 → 大写 →
  截断至 6 位；冲突或命中保留段（SY/ST/TS）时追加数字（2 起）；
- **增量模式**：已登记表的类型码保持不变（视为已发布契约），只为新表分配码；
  已退出覆盖范围的表同样保留，避免类型码被复用（人工评审后才可删改）；
- 同一 ``type_code`` 不得映射两个表；一旦发布不复用（本文件是契约，改名需人工评审）。

用法：
    python tools/gen_uid_type_codes.py            # 重新生成
    python tools/gen_uid_type_codes.py --check     # 只校验，漂移则 exit 1
    python tools/gen_uid_type_codes.py --check --tracked-only
        # 只扫描 git 索引内的 schema（pre-commit 用；未跟踪草稿不参与）
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from meta.core import yaml_compat as yaml  # noqa: E402

SCHEMA_DIR = ROOT / "meta" / "schemas"
TARGET = ROOT / "meta" / "uid_type_codes.yaml"

RESERVED_CODES = frozenset({"SY", "ST", "TS"})

HEADER = """# uid 类型码注册表（自动生成，请勿手改）。
# 来源: meta/schemas/*.yaml 中「单据头 + 主数据」对象（meta/core/uid_scope.py 白名单）
# 生成器: tools/gen_uid_type_codes.py
# 规则: 2-6 位大写字母数字；SY/ST/TS 保留；对象废弃后类型码永久保留（不复用）。
"""


def _tracked_schema_paths():
    """返回 git 索引内的 meta/schemas/*.yaml（未跟踪草稿不参与）。"""
    import subprocess

    proc = subprocess.run(
        ['git', '-C', str(ROOT), 'ls-files', '-z', '--', 'meta/schemas/*.yaml'],
        capture_output=True, text=True)
    if proc.returncode != 0:
        raise SystemExit('[gen_uid_type_codes] --tracked-only 需要 git 仓库上下文：%s'
                         % ((proc.stderr or '').strip() or 'git ls-files 失败'))
    return [ROOT / name for name in proc.stdout.split('\0') if name]


def _schema_uid_tables(tracked_only: bool = False) -> set:
    """收集需要 uid 的表（与 :func:`meta.core.uid_scope.needs_uid` 同口径）。

    专家对象（core_entity / master_data）多数未显式声明 ``tenancy``，租户归属由
    ``tenancy.py`` 的分类集合决定，因此这里复用 ``resolve_tenancy`` 而不是自行推断。
    """
    sys.path.insert(0, str(ROOT))
    from types import SimpleNamespace

    from meta.core.schema_generator import resolve_tenancy
    from meta.core.uid_scope import UID_CATEGORIES, UID_DENYLIST, normalize_category

    paths = _tracked_schema_paths() if tracked_only else sorted(SCHEMA_DIR.glob("*.yaml"))
    tables = set()
    for path in paths:
        try:
            doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 - 单个文件损坏不中断收集
            continue
        if not isinstance(doc, dict):
            continue
        if doc.get("is_view") or str(doc.get("object_type") or "").lower() == "view":
            continue
        table = doc.get("table_name")
        if not table or str(table) in UID_DENYLIST:
            continue
        raw_category = (doc.get("semantics") or {}).get("category")
        if normalize_category(raw_category) not in UID_CATEGORIES:
            continue
        shim = SimpleNamespace(
            table_name=str(table),
            tenancy=str(doc.get("tenancy") or ""),
            semantics=SimpleNamespace(category=raw_category),
            is_view=False,
        )
        if resolve_tenancy(shim) != "tenant":
            continue
        tables.add(str(table))
    return tables


def collect_tables(tracked_only: bool = False) -> list:
    return sorted(_schema_uid_tables(tracked_only=tracked_only))


def _stem(table: str) -> str:
    stem = table.strip().lower()
    if stem.endswith("ies") and len(stem) > 4:
        stem = stem[:-3] + "y"
    elif stem.endswith("es") and len(stem) > 3:
        stem = stem[:-2]
    elif stem.endswith("s") and len(stem) > 2:
        stem = stem[:-1]
    return stem


def _base_code(table: str) -> str:
    stem = _stem(table)
    tokens = [t for t in re.split(r"[^a-z0-9]+", stem) if t]
    if len(tokens) >= 2:
        base = "".join(token[0] for token in tokens)
    elif tokens:
        base = tokens[0][:4]
    else:
        base = ""
    base = re.sub(r"[^A-Z0-9]", "", base.upper())
    if len(base) < 2:
        base = (re.sub(r"[^A-Z0-9]", "", table.upper()) + "XX")[:2]
    return base[:6]


def _existing_mapping() -> dict:
    """读取当前注册表（已发布类型码），作为增量分配的种子。"""
    if not TARGET.exists():
        return {}
    import yaml

    try:
        data = yaml.safe_load(TARGET.read_text(encoding="utf-8")) or {}
    except Exception:  # noqa: BLE001 - 损坏时按空表处理，由 --check 报漂移
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(table): str(code) for table, code in data.items()
            if isinstance(code, str)}


def build_mapping(tables: list, seed: dict = None) -> dict:
    """已发布码保持不变，只为新表分配码（冲突追加数字，保留段跳过）。"""
    mapping = dict(seed or {})
    used = set(RESERVED_CODES) | set(mapping.values())
    for table in tables:
        if table in mapping:
            continue
        base = _base_code(table)
        candidate = base
        suffix = 2
        while candidate in used:
            digits = str(suffix)
            candidate = base[: 6 - len(digits)] + digits
            suffix += 1
        mapping[table] = candidate
        used.add(candidate)
    return mapping


def render(mapping: dict) -> str:
    lines = [HEADER.rstrip("\n"), ""]
    for table in sorted(mapping):
        # 值必须加引号：YAML 1.1 会把 NO/ON/OFF/YES 等裸值解析成布尔，
        # 让注册表悄悄变成 False/True。
        lines.append('%s: "%s"' % (table, mapping[table]))
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--tracked-only", action="store_true",
                        help="只扫描 git 索引内的 schema（未跟踪草稿不参与）")
    args = parser.parse_args()

    tables = collect_tables(tracked_only=args.tracked_only)
    mapping = build_mapping(tables, _existing_mapping())
    content = render(mapping)

    if args.check:
        current = TARGET.read_text(encoding="utf-8") if TARGET.exists() else ""
        if current != content:
            print("[gen_uid_type_codes] DRIFT: %s 需要重新生成" % TARGET.name)
            return 1
        print("[gen_uid_type_codes] OK tables=%d" % len(mapping))
        return 0

    TARGET.write_text(content, encoding="utf-8")
    print("[gen_uid_type_codes] wrote %s tables=%d" % (TARGET.name, len(mapping)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
