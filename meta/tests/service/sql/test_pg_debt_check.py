# -*- coding: utf-8 -*-
"""pg_debt.py check / metrics 子命令测试（spec §4.1 A3 / §4.7）。"""

import argparse
import json

from scripts import pg_debt


def _args(**overrides):
    base = {"json": False, "max": 0}
    base.update(overrides)
    return argparse.Namespace(**base)


def test_check_zero_debt_passes(capsys):
    assert pg_debt.cmd_check(_args()) == 0
    assert "[DEBT] ok" in capsys.readouterr().out


def test_check_json_schema(capsys):
    assert pg_debt.cmd_check(_args(json=True)) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["total"] == 0
    assert payload["files"] == 0
    assert payload["whole_file_entries"] == 0
    assert payload["entries"] == []


def test_check_injected_debt_fails(monkeypatch, capsys):
    monkeypatch.setattr(pg_debt, "load_entries", lambda: [
        {"test": "meta/tests/x/test_x.py::test_a", "reason": "r",
         "owner": "o", "removal_phase": "p"},
    ])
    assert pg_debt.cmd_check(_args()) == 1
    out = capsys.readouterr().out
    assert "FAIL" in out
    assert "meta/tests/x/test_x.py::test_a" in out


def test_check_max_override_allows(monkeypatch):
    monkeypatch.setattr(pg_debt, "load_entries", lambda: [{"test": "a.py::t"}])
    assert pg_debt.cmd_check(_args(max=1)) == 0


def test_check_source_failure_exit2(monkeypatch, capsys):
    def boom():
        raise SystemExit("registry broken")

    monkeypatch.setattr(pg_debt, "load_entries", boom)
    assert pg_debt.cmd_check(_args()) == 2
    assert "读取真源失败" in capsys.readouterr().err


def test_metrics_payload_schema(capsys):
    args = argparse.Namespace(json=True, since=None)
    assert pg_debt.cmd_metrics(args) == 0
    payload = json.loads(capsys.readouterr().out)
    for key in ("debt_total", "debt_files", "allow_header_files",
                "allow_structured_files", "allow_bare_files",
                "sqlite_pattern_hits", "new_hits_since",
                "changed_ready_ratio"):
        assert key in payload
    assert payload["debt_total"] == 0
    assert payload["changed_ready_ratio"] is None
    assert isinstance(payload["sqlite_pattern_hits"], dict)
