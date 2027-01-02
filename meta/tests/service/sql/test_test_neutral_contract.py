# -*- coding: utf-8 -*-
"""测试 DB 中性化门禁契约（spec 2027-01-02 §4.5 / §4.4 D3）。

校验模板 / 规则 / 文档 / manifest / 基线 / 脚本 / CI 观察 job 的交付形态。
"""

import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[4]
SPEC_DIR = REPO_ROOT / "docs" / "specs" / "spec-tenant-pg-rls-2026-12-16"


def test_template_requires_neutrality():
    text = (REPO_ROOT / "meta" / "tests" / "_templates"
            / "test_file_template.py.tpl").read_text(encoding="utf-8")
    assert "--sqlite-patterns" in text
    assert "SQLITE_ONLY_PATTERNS" in text
    assert "check_test_neutral" in text
    assert "DoD" in text


def test_docs_and_rules_updated():
    readme = (REPO_ROOT / "docs" / "testing" / "README.md").read_text(
        encoding="utf-8")
    assert "PG_READY_TEST_FILES" not in readme
    rules = (REPO_ROOT / ".trae" / "rules" / "test-case-standards.md").read_text(
        encoding="utf-8")
    legacy_call = "get_data_source(" + "'sqlite'"
    assert legacy_call not in rules
    assert "TEST_READY_FILES['pg']" in rules
    assert "check_test_neutral.py" in rules


def test_manifests_and_baseline_zero_debt():
    pg = json.loads(
        (REPO_ROOT / "meta" / "core" / "backend_manifests" / "pg.json").read_text(
            encoding="utf-8"))
    assert pg["excluded_tests"] == []
    baseline = json.loads(
        (SPEC_DIR / "backend_manifest_baseline.json").read_text(encoding="utf-8"))
    assert baseline["backends"]["pg"]["excluded_tests"] == {"count": 0, "keys": []}
    assert baseline["snapshot_date"] == "2027-01-02"


def test_check_test_neutral_help_flags():
    script = REPO_ROOT / "scripts" / "check_test_neutral.py"
    assert script.is_file()
    proc = subprocess.run(
        [sys.executable, str(script), "--help"],
        cwd=str(REPO_ROOT), capture_output=True, text=True,
        encoding="utf-8", errors="replace")
    assert proc.returncode == 0
    for flag in ("--changed", "--file", "--db", "--require-pg"):
        assert flag in proc.stdout


def test_workflow_has_observer_job():
    text = (REPO_ROOT / ".github" / "workflows" / "tests.yml").read_text(
        encoding="utf-8")
    assert "backend-pg-changed:" in text
    assert "continue-on-error: true" in text
    assert "review_due: 2027-03-31" in text
