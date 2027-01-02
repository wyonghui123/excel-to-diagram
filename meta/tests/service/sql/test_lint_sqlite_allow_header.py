# -*- coding: utf-8 -*-
"""lint_tests.py 豁免头 / severity / 裸头棘轮单测（spec §4.2 / §4.3）。"""

import argparse
import json
import shutil
import uuid

from scripts import lint_tests as lint

_PROBE_DIR = lint.REPO_ROOT / "test_temp" / (
    "neutral_probe_%s" % uuid.uuid4().hex[:8])
_HDR_KEY = "ALLOW_SQLITE_" + "SYNTAX"
_AUTOINC = "AUTO" + "INCREMENT"
_MEMORY_URI = ":" + "memory:"
_EXISTING_REF = "meta/tests/service/sql/test_pg_debt_check.py"
_GOOD_META = (
    "reason=dialect probe; owner=test-infra; expires=2999-01-01; ref=%s"
    % _EXISTING_REF)
_DDL = 'DDL = "CREATE TABLE t (id INTEGER PRIMARY KEY %s)"\n' % _AUTOINC


def setup_module(module):
    _PROBE_DIR.mkdir(parents=True, exist_ok=True)


def teardown_module(module):
    shutil.rmtree(_PROBE_DIR, ignore_errors=True)


def _write(name, text):
    path = _PROBE_DIR / name
    path.write_text(text, encoding="utf-8")
    return path


def _header(meta):
    return "# %s: %s\n" % (_HDR_KEY, meta)


def _rel(path):
    return path.relative_to(lint.REPO_ROOT).as_posix()


def _codes(findings):
    return [f.code for f in findings]


def _findings(path, **kwargs):
    return lint.scan([path], **kwargs)[0]


def test_structured_valid_header_exempts_hits():
    path = _write("test_good.py", _header(_GOOD_META) + _DDL)
    findings = _findings(path, sqlite_patterns=True)
    assert _codes(findings) == []


def test_malformed_header_reported_and_not_exempt():
    path = _write("test_malformed.py", _header("reason=only reason") + _DDL)
    findings = _findings(path, sqlite_patterns=True)
    malformed = [f for f in findings
                 if f.code == "sqlite-allow-header-malformed"]
    assert malformed and malformed[0].to_dict()["severity"] == "medium"
    assert any(f.code == "sqlite-only-pattern" for f in findings)


def test_expired_header_reported_high_and_not_exempt():
    meta = ("reason=old; owner=test-infra; expires=2000-01-01; ref=%s"
            % _EXISTING_REF)
    path = _write("test_expired.py", _header(meta) + _DDL)
    findings = _findings(path, sqlite_patterns=True)
    expired = [f for f in findings
               if f.code == "sqlite-allow-header-expired"]
    assert expired and expired[0].to_dict()["severity"] == "high"
    assert any(f.code == "sqlite-only-pattern" for f in findings)


def test_orphan_ref_reported_medium():
    meta = ("reason=probe; owner=test-infra; expires=2999-01-01; "
            "ref=meta/tests/nope_xyz_404.py")
    path = _write("test_orphan.py", _header(meta) + _DDL)
    findings = _findings(path, sqlite_patterns=True)
    orphan = [f for f in findings
              if f.code == "sqlite-allow-header-orphan-ref"]
    assert orphan and orphan[0].to_dict()["severity"] == "medium"


def test_bare_header_uses_allow_baseline_counts():
    path = _write("test_bare.py", _header("legacy prose reason") + _DDL + _DDL)
    rel = _rel(path)
    findings = _findings(path, sqlite_patterns=True,
                         sqlite_allow_baseline={rel: {"autoincrement": 1}})
    hits = [f for f in findings if f.code == "sqlite-only-pattern"]
    assert len(hits) == 1
    findings = _findings(path, sqlite_patterns=True,
                         sqlite_allow_baseline={rel: {"autoincrement": 2}})
    assert [f for f in findings if f.code == "sqlite-only-pattern"] == []
    findings = _findings(path, sqlite_patterns=True, sqlite_allow_baseline={})
    assert len([f for f in findings if f.code == "sqlite-only-pattern"]) == 2


def test_low_severity_patterns_emit_low_findings():
    path = _write("test_low.py", 'DSN = "%s"\n' % _MEMORY_URI)
    findings = _findings(path, sqlite_patterns=True)
    hits = [f for f in findings if f.code == "sqlite-only-pattern"]
    assert hits and all(f.to_dict()["severity"] == "low" for f in hits)


def test_pattern_registry_22_and_severities():
    patterns = list(lint._manifest_excluded_patterns())
    assert len(patterns) == 22
    legacy_ids = {"sqlite3-driver", "sqlite-adapter", "get-data-source-sqlite",
                  "pragma", "sqlite-master", "autoincrement", "sqlite-now"}
    for pattern in patterns:
        if pattern["id"] in legacy_ids:
            assert pattern.get("severity") == "medium", pattern
        else:
            assert pattern.get("severity") == "low", pattern


def test_write_allow_baseline_is_only_decrease():
    root = _PROBE_DIR / "allow_root"
    root.mkdir(parents=True, exist_ok=True)
    probe = root / "test_bare_probe.py"
    probe.write_text(_header("legacy prose") + _DDL, encoding="utf-8")
    rel = _rel(probe)
    target = _PROBE_DIR / "allow_baseline.json"
    target.write_text(json.dumps({
        "schema_version": 1, "files": {rel: {"autoincrement": 0}},
    }), encoding="utf-8")

    args = argparse.Namespace(
        write_sqlite_allow_baseline=str(target), allow_raise=False, reason=None)
    assert lint._write_sqlite_allow_baseline(args, root) == 2

    args = argparse.Namespace(
        write_sqlite_allow_baseline=str(target), allow_raise=True,
        reason="initial probe")
    assert lint._write_sqlite_allow_baseline(args, root) == 0
    data = json.loads(target.read_text(encoding="utf-8"))
    assert data["files"][rel]["autoincrement"] == 1


def test_files_cli_rejects_non_test_paths():
    assert lint.main(["--files", "scripts/pg_debt.py"]) == 2
    assert lint.main(["--files", "meta/tests/conftest.py"]) == 2


def test_files_cli_blocks_sqlite_probe(tmp_path, monkeypatch):
    monkeypatch.setattr(lint, "REPO_ROOT", tmp_path.resolve())
    probe = tmp_path / "meta" / "tests" / "service" / "test_probe_sqlite.py"
    probe.parent.mkdir(parents=True, exist_ok=True)
    connect = "sqlite3" + ".connect("
    probe.write_text('CONNECT = "%s"\n' % connect, encoding="utf-8")
    assert lint.main(["--files", str(probe), "--sqlite-patterns",
                      "--fail-on", "medium", "--max-detail", "5"]) == 1


def test_files_cli_allows_neutral_registered_file():
    target = "meta/tests/service/sql/test_pg_debt_check.py"
    assert lint.main(["--files", target, "--sqlite-patterns",
                      "--fail-on", "medium"]) == 0


def test_unregistered_message_mentions_neutral_workflow(
        tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(lint, "REPO_ROOT", tmp_path.resolve())
    probe = tmp_path / "meta" / "tests" / "service" / "test_probe_new.py"
    probe.parent.mkdir(parents=True, exist_ok=True)
    probe.write_text("def test_ok():\n    assert 1 == 1\n", encoding="utf-8")
    assert lint.main(["--files", str(probe), "--sqlite-patterns",
                      "--fail-on", "medium", "--max-detail", "5"]) == 1
    out = capsys.readouterr().out
    assert "unregistered-new-test" in out
    assert "TEST_READY_FILES['pg']" in out
    assert "gen_backend_manifests.py --write" in out
    assert "SQLITE_ONLY_TESTS" in out


def test_files_cli_ignores_helper_without_test_functions(
        tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(lint, "REPO_ROOT", tmp_path.resolve())
    helper = tmp_path / "meta" / "tests" / "test_db_helper.py"
    helper.parent.mkdir(parents=True, exist_ok=True)
    helper.write_text("HELPER_CONST = 1\n", encoding="utf-8")
    assert lint.main(["--files", str(helper), "--sqlite-patterns",
                      "--fail-on", "medium", "--max-detail", "5"]) == 0
    out = capsys.readouterr().out
    assert "unregistered-new-test" not in out
