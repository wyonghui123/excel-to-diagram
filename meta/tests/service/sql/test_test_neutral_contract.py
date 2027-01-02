# -*- coding: utf-8 -*-
"""测试 DB 中性化门禁契约（spec 2027-01-02 §4.5 / §4.4 D3）。

校验模板 / 规则 / 文档 / manifest / 基线 / 脚本 / CI 观察 job 的交付形态。
"""

import json
import re
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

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


def _changed_pg_job_block(workflow):
    lines = workflow.splitlines()
    start = None
    for idx, line in enumerate(lines):
        if line.strip() == "backend-pg-changed:":
            start = idx
            break
    assert start is not None, "backend-pg-changed job missing"
    block = []
    for line in lines[start:]:
        if block and re.match(r"^  [A-Za-z0-9_-]+:\s*$", line):
            break
        block.append(line)
    return "\n".join(block)


def _observer_expired(plan_text, job_block, today):
    due = date.fromisoformat(
        plan_text.split("review_due:", 1)[1].strip().split()[0])
    return today > due and "continue-on-error: true" in job_block


def test_changed_pg_observer_has_expiry_guard():
    workflow = (REPO_ROOT / ".github" / "workflows" / "tests.yml").read_text(
        encoding="utf-8")
    marker = "# [CHANGED-PG-PLAN]"
    assert marker in workflow
    plan = workflow[workflow.index(marker):workflow.index("backend-pg-changed:")]
    for token in (
        "owner: platform-core",
        "status: observer",
        "created: 2027-01-02",
        "target_milestone: Phase 4 / P2-7",
        "review_due: 2027-03-31",
        "dependencies:",
        "10 次 PR 无假失败",
        "3 次真实执行",
        "check_test_neutral.py --db pg",
    ):
        assert token in plan, token

    job = _changed_pg_job_block(workflow)
    assert "continue-on-error: true" in job
    # 守卫自检：到期后仍为 observer 必须判过期，到期当日仍允许
    assert _observer_expired(plan, job, date(2027, 4, 1)) is True
    assert _observer_expired(plan, job, date(2027, 3, 31)) is False
    if _observer_expired(plan, job, date.today()):
        pytest.fail(
            "backend-pg-changed 观察期已到期(review_due=2027-03-31)，"
            "请评审后移除 continue-on-error 转为阻塞门禁；续期需更新 review_due 并说明原因")


def test_g1_dialect_consolidation_spec_registered():
    spec = SPEC_DIR / "spec-g1-dialect-consolidation-2027-01-02.md"
    assert spec.is_file(), "G-1 方言合并立项 spec 缺失"
    text = spec.read_text(encoding="utf-8")
    assert "owner: platform-core" in text
    assert "目标里程碑" in text
    index = (REPO_ROOT / "docs" / "specs" / "INDEX.md").read_text(encoding="utf-8")
    assert "spec-g1-dialect-consolidation-2027-01-02.md" in index
    inventory = SPEC_DIR / "spec-g1-dialect-diff-inventory-2027-01-02.md"
    assert inventory.is_file(), "G-1 M0 差异盘点文档缺失"
    inv_text = inventory.read_text(encoding="utf-8")
    assert "owner: platform-core" in inv_text
    assert "spec-g1-dialect-diff-inventory-2027-01-02.md" in index
