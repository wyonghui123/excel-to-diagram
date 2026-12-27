# -*- coding: utf-8 -*-
"""[DTBO §13.15.11 G-O3 / §13.20.1 M-E1 2026-12-27] 状态列直写静态棘轮（只减不增）。

扫描 `meta/{core,services,api}`（排除 tests）中含「UPDATE <表> SET ... status =」的文件，
与 schema 交叉：若该表对应 BO 已声明 transitions，则该命中不得绕过 `apply_state` 直写，
必须保留在基线 `status_write_ratchet` 中（只减不增）；存量迁移后基线须同步收缩。
"""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from meta.core import yaml_compat as yaml

ROOT = Path(__file__).resolve().parents[3]
SCHEMAS_DIR = ROOT / "meta" / "schemas"
BASELINE_PATH = ROOT / "meta" / "config" / "meta_model_baselines.yaml"

#: 与 §13.20.1 取证同口径：UPDATE <表> SET <400 字符内> status =
UPDATE_STATUS_RE = re.compile(
    r"UPDATE\s+([A-Za-z_]\w*)\s+SET\s+([\s\S]{0,400}?)\bstatus\b\s*=", re.IGNORECASE)


@lru_cache(maxsize=1)
def _transition_tables():
    """表名 → 对象 id（仅收录已声明 transitions 的 BO）。"""
    tables = {}
    for path in sorted(SCHEMAS_DIR.glob("*.yaml")):
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except Exception:  # noqa: BLE001 - 解析失败由其它门禁负责
            continue
        if not isinstance(raw, dict) or not raw.get("id"):
            continue
        if not raw.get("transitions"):
            continue
        table = str(raw.get("table_name") or "")
        if table:
            tables[table] = str(raw["id"])
    return tables


def _baseline_pairs():
    raw = yaml.safe_load(BASELINE_PATH.read_text(encoding="utf-8")) or {}
    return set(raw.get("status_write_ratchet") or ())


@lru_cache(maxsize=1)
def _scan_pairs():
    tables = _transition_tables()
    pairs = set()
    for base in ("meta/services", "meta/core", "meta/api"):
        root = ROOT / base
        if not root.exists():
            continue
        for path in sorted(root.rglob("*.py")):
            if "tests" in path.parts or path.name.startswith("test_"):
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            hits = UPDATE_STATUS_RE.findall(text)
            if not hits:
                continue
            rel = str(path.relative_to(ROOT)).replace("\\", "/")
            for table in {t for t, _ in hits}:
                if table in tables:
                    pairs.add("%s|%s" % (rel, table))
    return pairs


def test_no_new_status_write_bypass():
    """新增「已声明 transitions 的 BO 的状态列直写」即失败（应改走 apply_state）。"""
    current = _scan_pairs()
    baseline = _baseline_pairs()
    added = sorted(current - baseline)
    assert not added, (
        "新增状态列直写（应改走 apply_state，或经评估进治理豁免后登记）：%s" % added
    )


def test_baseline_has_no_stale_entries():
    """基线只减不增：代码已迁移后基线条目必须同步删除（防基线虚高）。"""
    current = _scan_pairs()
    baseline = _baseline_pairs()
    stale = sorted(baseline - current)
    assert not stale, "基线中存在已不再命中的陈旧条目，请同步收缩：%s" % stale
