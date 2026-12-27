# -*- coding: utf-8 -*-
"""[DTBO §13.20.1 M-E3 2026-12-27] 状态列写入守卫单测。"""
from __future__ import annotations

from meta.core import status_write_guard as g


def _make_guard(tmp_path, monkeypatch):
    cfg = tmp_path / "gov.yaml"

    def write(mode, exemptions=()):
        lines = ["status_write:", "  mode: %s" % mode]
        if exemptions:
            lines.append("  exemptions:")
            for table in exemptions:
                lines.append(
                    '    - {table: "%s", owner: o, reason: r, expires_on: "2099-01-01", '
                    'approved_by: a, decision_ref: d}' % table)
        cfg.write_text("\n".join(lines) + "\n", encoding="utf-8")

    monkeypatch.setattr(g, "_GOVERNANCE_PATH", cfg)
    g._reset_caches()
    g._STATE_FIELDS_CACHE = {"orders": "status"}
    return write


def test_enforce_blocks_direct_status_update(tmp_path, monkeypatch):
    write = _make_guard(tmp_path, monkeypatch)
    write("enforce")
    try:
        g.check_status_write("UPDATE orders SET status = ? WHERE id = ?")
        assert False, "应抛 StatusWriteBypassError"
    except g.StatusWriteBypassError as exc:
        assert exc.code == "E_STATUS_WRITE_BYPASS"
        assert exc.table == "orders"
        assert exc.field == "status"
    finally:
        g._reset_caches()


def test_transition_scope_allows(tmp_path, monkeypatch):
    write = _make_guard(tmp_path, monkeypatch)
    write("enforce")
    try:
        with g.transition_write_scope():
            g.check_status_write("UPDATE orders SET status = ? WHERE id = ?")
    finally:
        g._reset_caches()


def test_non_state_update_passes(tmp_path, monkeypatch):
    write = _make_guard(tmp_path, monkeypatch)
    write("enforce")
    try:
        g.check_status_write("UPDATE orders SET remark = ? WHERE id = ?")
        g.check_status_write("SELECT status FROM orders")
        g.check_status_write("UPDATE unknown_table SET status = ?")
    finally:
        g._reset_caches()


def test_exempt_table_passes(tmp_path, monkeypatch):
    write = _make_guard(tmp_path, monkeypatch)
    write("enforce", ["orders"])
    try:
        g.check_status_write("UPDATE orders SET status = ? WHERE id = ?")
    finally:
        g._reset_caches()


def test_warn_mode_records_not_raises(tmp_path, monkeypatch):
    write = _make_guard(tmp_path, monkeypatch)
    write("warn")
    try:
        g.check_status_write("UPDATE orders SET status = 'x' WHERE id = 1")
        assert g.observe_bypasses()[-1]["table"] == "orders"
    finally:
        g._reset_caches()


def test_repo_config_is_warn_and_state_fields_loaded():
    """仓库真实配置：mode=warn；状态字段映射来自已声明 transitions 的 BO。"""
    g._reset_caches()
    try:
        cfg = g._load_config()
        assert cfg["mode"] == "warn"
        fields = g._load_state_fields()
        assert fields.get("sales_orders") == "status"
    finally:
        g._reset_caches()
