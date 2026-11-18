# -*- coding: utf-8 -*-
"""raw SQL 租户绕过基线（只减不增）

依据: docs/specs/spec-tenant-model-2026-11-17/tasks.md T0.3
口径: 扫描 meta/services 与 meta/api 中的 SQL 字符串常量，凡 FROM <租户表>
      且同一字符串内没有 tenant_id，即记一次绕过。BASELINE 为实施时实测值，
      后续只允许下降；新增绕过会直接失败。
"""

import ast
import re
from pathlib import Path

import pytest

from meta.core import tenancy

pytestmark = pytest.mark.unit

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCAN_DIRS = (PROJECT_ROOT / "meta" / "services", PROJECT_ROOT / "meta" / "api")

# 实测基线（P0 冻结 438 → P2 治理后 431）；只允许下降。
BASELINE = 431

# 允许的例外：(相对路径, 表名, 理由)。新增需在本文件写清理由。
ALLOWLIST = set()

_FROM_RE = re.compile(r"\bFROM\s+([A-Za-z_][A-Za-z0-9_]*)", re.IGNORECASE)


def _iter_string_constants(path: Path):
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except SyntaxError:
        # 模板文件（如 API_TEMPLATE.py）不是合法 Python，跳过
        return
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            yield node.value


def _violations():
    found = []
    for base in SCAN_DIRS:
        for path in sorted(base.rglob("*.py")):
            rel = path.relative_to(PROJECT_ROOT).as_posix()
            for sql in _iter_string_constants(path):
                if "from" not in sql.lower():
                    continue
                tables = {t.lower() for t in _FROM_RE.findall(sql)}
                hits = sorted(t for t in tables if tenancy.is_tenant_scoped(t))
                if not hits or "tenant_id" in sql.lower():
                    continue
                for table in hits:
                    if (rel, table) in ALLOWLIST:
                        continue
                    found.append((rel, table))
    return found


def test_raw_sql_bypass_not_increased():
    found = _violations()
    if len(found) > BASELINE:
        preview = "\n".join(f"  - {p}: FROM {t}" for p, t in found[:10])
        pytest.fail(
            f"raw SQL 租户绕过 {len(found)} 处 > 基线 {BASELINE}；"
            f"新增查询须带 tenant_id 或走 tenant_sql_guard。示例:\n{preview}"
        )
    assert len(found) <= BASELINE
