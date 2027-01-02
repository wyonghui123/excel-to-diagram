# -*- coding: utf-8 -*-
"""check_test_neutral.py 单元测试（spec §4.4 D2）。"""

import json

from scripts import check_test_neutral as ctn

_CLEAN_TARGET = "meta/tests/service/sql/test_pg_debt_check.py"


def test_parse_runner_total_line():
    stats = ctn._parse_runner("Total:     28 (P=27, F=1, E=0, S=1)\n")
    assert stats["collected"] == 28
    assert stats["passed"] == 27
    assert stats["failed"] == 1
    assert stats["skipped"] == 1


def test_parse_runner_tokens_fallback():
    stats = ctn._parse_runner("5 passed, 2 skipped in 1.2s\n")
    assert stats["passed"] == 5
    assert stats["skipped"] == 2
    assert stats["collected"] == 7


def test_skip_verdicts_module_level_skip():
    violations, _warn = ctn._skip_verdicts("pg", {
        "collected": 3, "passed": 0, "failed": 0, "skipped": 3,
        "deselected": 0})
    assert any("module-level-skip" in v for v in violations)


def test_skip_verdicts_all_deselected():
    violations, _warn = ctn._skip_verdicts("pg", {
        "collected": 4, "passed": 0, "failed": 0, "skipped": 0,
        "deselected": 4})
    assert any("all-deselected" in v for v in violations)


def test_skip_verdicts_partial_skip_warns_only():
    violations, warnings = ctn._skip_verdicts("sqlite", {
        "collected": 5, "passed": 4, "failed": 0, "skipped": 1,
        "deselected": 0})
    assert violations == []
    assert any("partial skip" in w for w in warnings)


def test_skip_verdicts_empty_collection():
    violations, _warn = ctn._skip_verdicts("sqlite", {
        "collected": 0, "passed": 0, "failed": 0, "skipped": 0,
        "deselected": 0})
    assert any("collected == 0" in v for v in violations)


def test_missing_pg_dsn_exit2(monkeypatch, capsys):
    monkeypatch.delenv("PG_TEST_DSN", raising=False)
    monkeypatch.delenv("TEST_PG_DSN", raising=False)
    rc = ctn.main(["--file", _CLEAN_TARGET, "--db", "pg", "--no-lint"])
    assert rc == 2
    assert "PG 未验证" in capsys.readouterr().out


def test_invalid_path_exit2():
    assert ctn.main(["--file", "scripts/pg_debt.py", "--db", "sqlite"]) == 2


def test_list_only_changed_head(tmp_path):
    out = tmp_path / "gh_output.txt"
    rc = ctn.main(["--changed", "HEAD", "--db", "pg", "--skip-sqlite",
                   "--no-lint", "--list-only", "--github-output", str(out)])
    assert rc == 0
    content = out.read_text(encoding="utf-8")
    assert "files=" in content
    assert "count=0" in content


def test_check_one_success_mocked(monkeypatch, tmp_path):
    monkeypatch.setenv("PG_TEST_DSN",
                       "postgresql://u@127.0.0.1:5432/meta_test")
    stats = {"collected": 2, "passed": 2, "failed": 0, "skipped": 0,
             "deselected": 0, "exit": 0}
    monkeypatch.setattr(ctn, "_run_lint", lambda rel: ([], [], None))
    monkeypatch.setattr(
        ctn, "_run_backend",
        lambda rel, backend, timeout: (dict(stats), "ok"))
    out = tmp_path / "result.json"
    rc = ctn.main(["--file", _CLEAN_TARGET, "--db", "both",
                   "--json", str(out)])
    assert rc == 0
    payload = json.loads(out.read_text(encoding="utf-8"))
    for key in ("file", "lint", "sqlite", "pg", "verdict", "reasons"):
        assert key in payload
    assert payload["verdict"] == "pass"
    assert payload["sqlite"]["passed"] == 2
    assert payload["pg"]["passed"] == 2


def test_check_one_module_skip_fails(monkeypatch):
    monkeypatch.setenv("PG_TEST_DSN",
                       "postgresql://u@127.0.0.1:5432/meta_test")
    stats = {"collected": 2, "passed": 0, "failed": 0, "skipped": 2,
             "deselected": 0, "exit": 0}
    monkeypatch.setattr(ctn, "_run_lint", lambda rel: ([], [], None))
    monkeypatch.setattr(
        ctn, "_run_backend",
        lambda rel, backend, timeout: (dict(stats), "ok"))
    rc = ctn.main(["--file", _CLEAN_TARGET, "--db", "pg", "--no-lint"])
    assert rc == 1
