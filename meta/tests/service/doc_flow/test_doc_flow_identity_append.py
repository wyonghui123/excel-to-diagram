# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: A2 迁移升级用例需在隔离临时库构造旧结构边表并插入存量行验证终态。
"""[S9 A2/A3] 边表结构化身份迁移 + 追加写入原语验收。

覆盖:
- v677 additive 迁移（旧库升级幂等/二次终态一致/回滚只删索引/verify）
- doc_flow_schema 同步 biz_ref_* 列与 3 个索引
- doc_flow_identity 编码/解码/fail-closed
- append_reversal/append_red_ink/append_counter：原边不变、无级联、无前缀身份、
  结构化锚、重放幂等、超量拒绝、撤销红字、legacy 缺列 fail-closed
"""
from __future__ import annotations

import sqlite3

import pytest

from meta.core.datasource import (
    _clear_data_source_cache_for_testing, get_data_source,
)
from meta.core.doc_flow_identity import (
    DocFlowIdentityError, decode_biz_ref, encode_doc_line, encode_document,
    normalize_biz_ref, structured_rule_id,
)
from meta.core.doc_flow_metrics import query_metrics
from meta.core.doc_flow_reversal import (
    append_counter, append_red_ink, append_reversal,
)
from meta.core.doc_flow_schema import ensure_doc_flow_edge_tables
from meta.core.doc_flow_derive_engine import DocFlowDeriveError

pytestmark = pytest.mark.unit

_SRC = "app_bo_src"
_TGT = "app_bo_tgt"

_OLD_COLUMNS = """
CREATE TABLE doc_flow_edges (
    id TEXT PRIMARY KEY,
    source_bo TEXT NOT NULL,
    source_id TEXT NOT NULL,
    source_item TEXT DEFAULT '',
    target_bo TEXT NOT NULL,
    target_id TEXT NOT NULL,
    target_item TEXT DEFAULT '',
    quantity REAL NOT NULL,
    amount REAL DEFAULT 0,
    currency TEXT DEFAULT '',
    unit TEXT DEFAULT '',
    quantity_sign TEXT NOT NULL DEFAULT 'normal',
    rule_id TEXT NOT NULL,
    derived_at TEXT,
    derived_by TEXT DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active',
    pool TEXT NOT NULL DEFAULT 'default',
    tenant_id INTEGER DEFAULT 1,
    source_instance_id TEXT DEFAULT '',
    target_instance_id TEXT DEFAULT '',
    derive_key TEXT DEFAULT '',
    edge_kind TEXT NOT NULL DEFAULT 'normal',
    reverses_edge_id TEXT DEFAULT ''
)
"""


def _make_ds(tmp_path, name="identity.db"):
    _clear_data_source_cache_for_testing()
    data_source = get_data_source(
        "sqlite", database=str(tmp_path / name))
    ensure_doc_flow_edge_tables(data_source)
    return data_source


@pytest.fixture
def ds(tmp_path):
    data_source = _make_ds(tmp_path)
    yield data_source
    data_source.disconnect()
    _clear_data_source_cache_for_testing()


def _insert_edge(ds, *, edge_id="orig1", quantity=10.0,
                 quantity_sign="normal", edge_kind="normal",
                 status="active", rule_id="rule_a", derive_key="",
                 tenant_id=1):
    ds.insert("doc_flow_edges", {
        "id": edge_id,
        "source_bo": _SRC, "source_id": "S1", "source_item": "10",
        "target_bo": _TGT, "target_id": "T1", "target_item": "20",
        "quantity": quantity, "amount": 100.0, "currency": "CNY",
        "unit": "PCS", "quantity_sign": quantity_sign,
        "rule_id": rule_id, "derived_at": "2026-12-22T10:00:00+08:00",
        "derived_by": "test", "status": status, "pool": "default",
        "tenant_id": tenant_id, "source_instance_id": "",
        "target_instance_id": "", "derive_key": derive_key,
        "edge_kind": edge_kind, "reverses_edge_id": "",
        "biz_ref_type": "", "biz_ref_id": "",
    })


def _edge(ds, edge_id):
    rows = ds.execute(
        "SELECT edge_kind, quantity_sign, quantity, status, reverses_edge_id,"
        " biz_ref_type, biz_ref_id, rule_id, derive_key, amount"
        " FROM doc_flow_edges WHERE id=?", (edge_id,)).fetchall()
    keys = ("edge_kind", "quantity_sign", "quantity", "status",
            "reverses_edge_id", "biz_ref_type", "biz_ref_id", "rule_id",
            "derive_key", "amount")
    return dict(zip(keys, rows[0])) if rows else None


def _count(ds):
    return int(ds.execute(
        "SELECT COUNT(*) FROM doc_flow_edges").fetchone()[0])


# ---------------------------------------------------------------------------
# A2 迁移 / schema
# ---------------------------------------------------------------------------

def test_v677_migration_upgrade_idempotent_and_rollback(tmp_path):
    from meta.migrations import v677__doc_flow_edge_identity_and_indexes as v677

    db = tmp_path / "legacy.db"
    conn = sqlite3.connect(str(db))
    conn.execute(_OLD_COLUMNS)
    conn.execute(
        "INSERT INTO doc_flow_edges (id, source_bo, source_id, target_bo,"
        " target_id, quantity, rule_id) VALUES ('old1','a','1','b','2',3,'r')")
    conn.commit()
    conn.close()

    assert v677.migrate(str(db)) is True
    assert v677.verify(str(db)) is True
    assert v677.migrate(str(db)) is True
    assert v677.verify(str(db)) is True

    conn = sqlite3.connect(str(db))
    cols = {row[1] for row in conn.execute("PRAGMA table_info(doc_flow_edges)")}
    assert {"biz_ref_type", "biz_ref_id"} <= cols
    idx = {row[1] for row in conn.execute("PRAGMA index_list(doc_flow_edges)")}
    assert {"idx_doc_flow_edges_biz_ref", "idx_doc_flow_edges_reverses",
            "idx_doc_flow_edge_metrics"} <= idx
    row = conn.execute(
        "SELECT biz_ref_type, biz_ref_id, quantity FROM doc_flow_edges"
        " WHERE id='old1'").fetchone()
    assert row == ("", "", 3.0)
    conn.close()

    assert v677.rollback(str(db)) is True
    conn = sqlite3.connect(str(db))
    idx_after = {row[1] for row in conn.execute("PRAGMA index_list(doc_flow_edges)")}
    cols_after = {row[1] for row in conn.execute("PRAGMA table_info(doc_flow_edges)")}
    conn.close()
    assert "idx_doc_flow_edges_biz_ref" not in idx_after
    assert {"biz_ref_type", "biz_ref_id"} <= cols_after  # 列保留
    assert v677.verify(str(db)) is False
    assert v677.migrate(str(db)) is True
    assert v677.verify(str(db)) is True


def test_schema_ensure_creates_identity_columns_and_indexes(ds):
    rows = ds.execute("PRAGMA table_info(doc_flow_edges)").fetchall()
    cols = {row[1] for row in rows}
    assert {"biz_ref_type", "biz_ref_id", "edge_kind",
            "reverses_edge_id"} <= cols
    idx = {row[1] for row in ds.execute(
        "PRAGMA index_list(doc_flow_edges)").fetchall()}
    assert {"idx_doc_flow_edges_biz_ref", "idx_doc_flow_edges_reverses",
            "idx_doc_flow_edge_metrics"} <= idx


# ---------------------------------------------------------------------------
# 身份编码
# ---------------------------------------------------------------------------

def test_identity_encoding_roundtrip_and_fail_closed():
    assert encode_document("delivery", "D1") == "delivery:D1"
    assert encode_doc_line("delivery", "D1", "10") == "delivery:D1:10"
    assert encode_doc_line("delivery", "D1", "") == "delivery:D1"
    assert decode_biz_ref("doc_line", "delivery:D1:10") == {
        "type": "doc_line", "bo": "delivery", "id": "D1", "item": "10"}
    assert decode_biz_ref("document", "delivery:D1")["id"] == "D1"
    assert normalize_biz_ref("doc_flow_edge", "e1") == ("doc_flow_edge", "e1")
    assert structured_rule_id("rule_a#red:X", "document", "credit:1") == \
        "rule_a#document:credit:1"

    for ref_type, ref_id in (
        ("unknown", "x"), ("doc_line", "delivery:D1:10:extra"),
        ("doc_line", "delivery:"), ("document", ""),
        ("doc_flow_edge", "a:b"),
    ):
        with pytest.raises(DocFlowIdentityError) as exc:
            normalize_biz_ref(ref_type, ref_id)
        assert exc.value.code == "DOC_FLOW_SINGLE_FACT_IDENTITY_UNSUPPORTED"


# ---------------------------------------------------------------------------
# A3 追加写入
# ---------------------------------------------------------------------------

def test_append_red_ink_structured_no_legacy_prefix_and_idempotent(ds):
    _insert_edge(ds)
    result = append_red_ink(
        ds, "orig1", biz_ref_type="document", biz_ref_id="credit_memo:CM1",
        quantity=4.0, derived_by="tester")
    assert result.replay is False and result.kind == "red_ink"
    new = _edge(ds, result.edge_id)
    assert new["edge_kind"] == "red_ink"
    assert new["quantity_sign"] == "red"
    assert new["quantity"] == pytest.approx(4.0)
    assert new["reverses_edge_id"] == "orig1"
    assert new["biz_ref_type"] == "document"
    assert new["biz_ref_id"] == "credit_memo:CM1"
    assert new["derive_key"] == ""
    assert "#red:" not in new["rule_id"]
    assert new["rule_id"] == "rule_a#document:credit_memo:CM1"

    # 原边不变（无 status 翻转/无级联）
    orig = _edge(ds, "orig1")
    assert orig["status"] == "active"
    assert orig["quantity"] == pytest.approx(10.0)

    # 同锚重放：零新增
    before = _count(ds)
    replay = append_red_ink(
        ds, "orig1", biz_ref_type="document", biz_ref_id="credit_memo:CM1",
        quantity=4.0)
    assert replay.replay is True
    assert replay.edge_id == result.edge_id
    assert _count(ds) == before

    # 超红拒绝
    with pytest.raises(DocFlowDeriveError) as exc:
        append_red_ink(
            ds, "orig1", biz_ref_type="document",
            biz_ref_id="credit_memo:CM2", quantity=7.0)
    assert exc.value.code == "DOC_FLOW_REVERSAL_OVER_QTY"

    # 经统一 metrics 净额正确：10 - 4 = 6
    env = query_metrics(ds, {
        "tenant_id": 1, "metric": "consumed",
        "subject": {"bo": _SRC, "id": "S1", "item": "10",
                    "pool": "default"},
    })
    assert env["used"] == pytest.approx(6.0)
    red_env = query_metrics(ds, {
        "tenant_id": 1, "metric": "red",
        "subject": {"bo": _SRC, "id": "S1", "item": "10",
                    "pool": "default"},
    })
    assert red_env["used"] == pytest.approx(4.0)


def test_append_reversal_partial_and_full_then_undo_red(ds):
    _insert_edge(ds)
    part = append_reversal(
        ds, "orig1", biz_ref_type="document", biz_ref_id="cancel:C1",
        quantity=3.0, derived_by="tester")
    row = _edge(ds, part.edge_id)
    assert row["edge_kind"] == "reversal"
    assert row["quantity_sign"] == "red"
    assert row["quantity"] == pytest.approx(3.0)
    assert row["reverses_edge_id"] == "orig1"
    assert row["derive_key"] == ""
    assert row["amount"] == pytest.approx(30.0)
    assert _edge(ds, "orig1")["status"] == "active"

    # 同锚重放
    replay = append_reversal(
        ds, "orig1", biz_ref_type="document", biz_ref_id="cancel:C1",
        quantity=3.0)
    assert replay.replay is True and replay.edge_id == part.edge_id

    # 超额拒绝
    with pytest.raises(DocFlowDeriveError) as exc:
        append_reversal(
            ds, "orig1", biz_ref_type="document", biz_ref_id="cancel:C2",
            quantity=8.0)
    assert exc.value.code == "DOC_FLOW_REVERSAL_OVER_QTY"

    # 红字边撤销：对红字事实追加 reversal（反号 normal），不误冲原 normal 边
    _insert_edge(ds, edge_id="orig2", rule_id="rule_b")
    red = append_red_ink(
        ds, "orig2", biz_ref_type="document", biz_ref_id="credit_memo:CM9",
        quantity=5.0)
    undo = append_reversal(
        ds, red.edge_id, biz_ref_type="doc_flow_edge", biz_ref_id=red.edge_id,
        derived_by="tester")
    undo_row = _edge(ds, undo.edge_id)
    assert undo_row["edge_kind"] == "reversal"
    assert undo_row["quantity_sign"] == "normal"
    assert undo_row["reverses_edge_id"] == red.edge_id
    assert _edge(ds, red.edge_id)["status"] == "active"
    assert _edge(ds, "orig2")["status"] == "active"
    env = query_metrics(ds, {
        "tenant_id": 1, "metric": "consumed",
        "subject": {"bo": _SRC, "id": "S1", "item": "10",
                    "pool": "default"},
    })
    # orig1: 10 - 3 = 7; orig2: 10 - 5 + 5 = 10
    assert env["used"] == pytest.approx(17.0)


def test_append_counter_guards_and_structured_anchor(ds):
    _insert_edge(ds)
    res = append_counter(
        ds, "orig1", biz_ref_type="document", biz_ref_id="adj:A1",
        quantity=2.0)
    row = _edge(ds, res.edge_id)
    assert row["edge_kind"] == "counter"
    assert row["quantity_sign"] == "normal"
    assert row["reverses_edge_id"] == "orig1"
    assert row["biz_ref_type"] == "document"
    with pytest.raises(DocFlowDeriveError) as exc:
        append_counter(
            ds, "orig1", biz_ref_type="document", biz_ref_id="adj:A2",
            quantity=9.0)
    assert exc.value.code == "DOC_FLOW_REVERSAL_OVER_QTY"


def test_append_requires_identity_columns_fail_closed(tmp_path):
    _clear_data_source_cache_for_testing()
    data_source = get_data_source(
        "sqlite", database=str(tmp_path / "legacy_edge.db"))
    data_source.execute("CREATE TABLE doc_flow_edges (id TEXT PRIMARY KEY)")
    with pytest.raises(DocFlowDeriveError) as exc:
        append_red_ink(
            data_source, "orig1", biz_ref_type="document",
            biz_ref_id="credit_memo:CM1", quantity=1.0)
    assert exc.value.code == "DOC_FLOW_SINGLE_FACT_IDENTITY_UNSUPPORTED"
    data_source.disconnect()
    _clear_data_source_cache_for_testing()


def test_v679_rebuilds_consumed_view_with_edge_kind_sign(tmp_path):
    from meta.migrations import v677__doc_flow_edge_identity_and_indexes as v677
    from meta.migrations import v679__doc_flow_consumed_view_sign_v2 as v679

    db = tmp_path / "view_sign.db"
    conn = sqlite3.connect(str(db))
    conn.execute(_OLD_COLUMNS)
    conn.execute(
        "CREATE VIEW v_doc_flow_consumed_qty AS "
        "SELECT tenant_id, source_bo, source_id, source_item, pool, "
        "0 AS consumed_qty FROM doc_flow_edges GROUP BY tenant_id, "
        "source_bo, source_id, source_item, pool")
    conn.commit()
    conn.close()

    assert v677.migrate(str(db)) is True
    assert v679.migrate(str(db)) is True
    assert v679.verify(str(db)) is True
    assert v679.migrate(str(db)) is True

    conn = sqlite3.connect(str(db))
    try:
        for edge_id, kind, sign, qty in (
            ("n1", "normal", "normal", 10.0),
            ("c1", "counter", "normal", 2.0),
            ("r1", "reversal", "normal", 1.0),
        ):
            conn.execute(
                "INSERT INTO doc_flow_edges (id, source_bo, source_id,"
                " source_item, target_bo, target_id, quantity, quantity_sign,"
                " rule_id, status, pool, tenant_id, edge_kind)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (edge_id, _SRC, "S1", "10", _TGT, "T1", qty, sign,
                 "r1", "active", "default", 1, kind))
        conn.commit()
        consumed = conn.execute(
            "SELECT consumed_qty FROM v_doc_flow_consumed_qty"
            " WHERE source_bo=? AND source_id=? AND source_item=? AND pool=?",
            (_SRC, "S1", "10", "default")).fetchone()[0]
        assert consumed == pytest.approx(10.0 - 2.0 + 1.0)
    finally:
        conn.close()
    assert v679.rollback(str(db)) is True

# --- P2 PG 兼容（批 73）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.tests import test_db_support as _p2_tds
    seed = request.getfixturevalue('platform_migrated_seed')
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()


def test_v680_consumed_view_excludes_non_quantity_edges(tmp_path):
    from meta.migrations import v677__doc_flow_edge_identity_and_indexes as v677
    from meta.migrations import v679__doc_flow_consumed_view_sign_v2 as v679
    from meta.migrations import v680__doc_flow_consumed_view_exclude_external as v680

    db = tmp_path / "view_collab.db"
    conn = sqlite3.connect(str(db))
    conn.execute(_OLD_COLUMNS)
    conn.execute(
        "CREATE VIEW v_doc_flow_consumed_qty AS "
        "SELECT tenant_id, source_bo, source_id, source_item, pool, "
        "0 AS consumed_qty FROM doc_flow_edges GROUP BY tenant_id, "
        "source_bo, source_id, source_item, pool")
    conn.commit()
    conn.close()

    assert v677.migrate(str(db)) is True
    assert v679.migrate(str(db)) is True
    assert v680.migrate(str(db)) is True
    assert v680.verify(str(db)) is True
    # 幂等重跑
    assert v680.migrate(str(db)) is True

    conn = sqlite3.connect(str(db))
    try:
        for edge_id, kind, qty in (
            ("n1", "normal", 10.0),
            ("c1", "collab", 50.0),
            ("r1", "red_ink", 4.0),
        ):
            sign = "red" if kind == "red_ink" else "normal"
            conn.execute(
                "INSERT INTO doc_flow_edges (id, source_bo, source_id,"
                " source_item, target_bo, target_id, quantity, quantity_sign,"
                " rule_id, status, pool, tenant_id, edge_kind)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (edge_id, _SRC, "S1", "10", _TGT, "T1", qty, sign,
                 "r1", "active", "default", 1, kind))
        conn.commit()
        consumed = conn.execute(
            "SELECT consumed_qty FROM v_doc_flow_consumed_qty"
            " WHERE source_bo=? AND source_id=? AND source_item=? AND pool=?",
            (_SRC, "S1", "10", "default")).fetchone()[0]
        assert consumed == pytest.approx(10.0 - 4.0)
    finally:
        conn.close()

    # 回滚恢复 v679 视图（collab 按正数计入）且 verify 识别出旧口径
    assert v680.rollback(str(db)) is True
    assert v680.verify(str(db)) is False
    conn = sqlite3.connect(str(db))
    try:
        consumed = conn.execute(
            "SELECT consumed_qty FROM v_doc_flow_consumed_qty"
            " WHERE source_bo=? AND source_id=? AND source_item=? AND pool=?",
            (_SRC, "S1", "10", "default")).fetchone()[0]
        assert consumed == pytest.approx(10.0 - 4.0 + 50.0)
    finally:
        conn.close()
