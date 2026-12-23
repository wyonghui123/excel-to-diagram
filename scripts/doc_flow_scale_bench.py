# -*- coding: utf-8 -*-
"""[S9 T1/AC-RR-16] DocFlow 合成规模基准（非阻断，手动/夜间运行）。

用法（仓库根目录）：
    python scripts/doc_flow_scale_bench.py --edges 100000 --runs 5

只读：在临时 SQLite 文件建合成边表 + 索引并测量核心读路径 p95：
  - metrics 聚合（声明式取号 SQL）
  - trace 查询 + 根边批量解析 + doc_flow_projection Python 聚合
  - /edges?expand=true 型头→行关联边查询
  - list_sources 型消耗视图 JOIN 分页
不新增生产表/物化快照；仅输出 JSON 报告（不设阻断退出码，超软预算写入 warnings）。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Dict, List

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from meta.core.doc_flow_metrics import (  # noqa: E402
    load_metric_config, signed_quantity_sql,
)
from meta.core.doc_flow_projection import (  # noqa: E402
    aggregate_trace_edges, config_context,
)
from meta.core.doc_flow_schema import _build_consumed_view_meta  # noqa: E402

_EDGE_DDL = """
CREATE TABLE doc_flow_edges (
    id TEXT PRIMARY KEY,
    source_bo TEXT NOT NULL,
    source_id TEXT NOT NULL,
    source_item TEXT NOT NULL DEFAULT '',
    target_bo TEXT NOT NULL,
    target_id TEXT NOT NULL,
    target_item TEXT NOT NULL DEFAULT '',
    quantity REAL NOT NULL DEFAULT 0,
    quantity_sign TEXT NOT NULL DEFAULT 'normal',
    rule_id TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active',
    pool TEXT NOT NULL DEFAULT 'default',
    tenant_id INTEGER NOT NULL DEFAULT 1,
    edge_kind TEXT NOT NULL DEFAULT 'normal',
    reverses_edge_id TEXT NOT NULL DEFAULT '',
    biz_ref_type TEXT NOT NULL DEFAULT '',
    biz_ref_id TEXT NOT NULL DEFAULT '',
    unit TEXT NOT NULL DEFAULT '',
    derived_at TEXT NOT NULL DEFAULT '',
    derived_by TEXT NOT NULL DEFAULT ''
)
"""

_INDEXES = (
    "CREATE INDEX idx_doc_flow_edge_metrics ON doc_flow_edges"
    " (tenant_id, source_bo, source_id, source_item, pool, status, quantity_sign)",
    "CREATE INDEX idx_doc_flow_edges_biz_ref ON doc_flow_edges"
    " (tenant_id, biz_ref_type, biz_ref_id, status, edge_kind)",
    "CREATE INDEX idx_doc_flow_edges_reverses ON doc_flow_edges"
    " (tenant_id, reverses_edge_id, edge_kind, status)",
)

_SOURCE_DDL = """
CREATE TABLE bench_source_lines (
    id TEXT PRIMARY KEY,
    bo TEXT NOT NULL,
    source_id TEXT NOT NULL,
    source_item TEXT NOT NULL DEFAULT '',
    qty REAL NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'active',
    tenant_id INTEGER NOT NULL DEFAULT 1
)
"""

_EDGE_COLS = (
    "id", "source_bo", "source_id", "source_item", "target_bo", "target_id",
    "target_item", "quantity", "quantity_sign", "rule_id", "status", "pool",
    "tenant_id", "edge_kind", "reverses_edge_id", "biz_ref_type",
    "biz_ref_id", "unit", "derived_at", "derived_by",
)


def _seed(conn: sqlite3.Connection, edge_count: int) -> Dict[str, Any]:
    conn.execute(_EDGE_DDL)
    for ddl in _INDEXES:
        conn.execute(ddl)
    lines = max(1, edge_count // 5)
    rows: List[tuple] = []
    for idx in range(lines):
        sid = str(idx + 1)
        orig = "e:%s:0" % sid
        rows.append((
            orig, "sales_order_line", sid, "10", "outbound_order", sid, "",
            10.0, "normal", "rule_out", "active", "default", 1, "normal",
            "", "doc_line", "origin:SO:%s" % sid, "pcs",
            "2026-01-01T00:00:00", "bench"))
        rows.append((
            "e:%s:red" % sid, "sales_order_line", sid, "10",
            "outbound_order", sid, "", 2.0, "red", "rule_out#document:RED%s" % sid,
            "active", "default", 1, "red_ink", orig,
            "document", "RED%s" % sid, "pcs",
            "2026-01-01T00:00:01", "bench"))
        rows.append((
            "e:%s:cnt" % sid, "sales_order_line", sid, "10",
            "outbound_order", sid, "", 1.0, "normal",
            "rule_out#document:CNT%s" % sid, "active", "default", 1,
            "counter", orig, "document", "CNT%s" % sid, "pcs",
            "2026-01-01T00:00:02", "bench"))
        rows.append((
            "e:%s:rev" % sid, "sales_order_line", sid, "10",
            "outbound_order", sid, "", 1.0, "red",
            "rule_out#document:REV%s" % sid, "active", "default", 1,
            "reversal", orig, "document", "REV%s" % sid, "pcs",
            "2026-01-01T00:00:03", "bench"))
        rows.append((
            "e:%s:down" % sid, "outbound_order", sid, "",
            "delivery_line", sid, "1", 3.0, "normal",
            "rule_out", "active", "default", 1, "normal",
            "", "doc_line", "origin:SO:%s" % sid, "pcs",
            "2026-01-01T00:00:04", "bench"))
    rows = rows[:edge_count]
    conn.executemany(
        "INSERT INTO doc_flow_edges ({0}) VALUES ({1})".format(
            ", ".join(_EDGE_COLS), ", ".join("?" * len(_EDGE_COLS))),
        rows)
    conn.execute(_SOURCE_DDL)
    conn.executemany(
        "INSERT INTO bench_source_lines (id, bo, source_id, source_item,"
        " qty, status, tenant_id) VALUES (?,?,?,?,?,?,?)",
        [(str(i + 1), "sales_order_line", str(i + 1), "10", 10.0, "active", 1)
         for i in range(lines)])
    view_sql = str(_build_consumed_view_meta().view_definition or "").strip()
    if view_sql:
        conn.execute("CREATE VIEW v_doc_flow_consumed_qty AS " + view_sql)
    conn.commit()
    return {"edges": len(rows), "lines": lines}


def _rows(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> List[Dict[str, Any]]:
    cur = conn.execute(sql, params)
    cols = [item[0] for item in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def _metrics_sql(conn: sqlite3.Connection) -> Callable[[], Any]:
    expr = signed_quantity_sql(load_metric_config()["sign_by_edge_kind"])
    sql = (
        "SELECT source_bo, source_id, source_item, pool,"
        " COALESCE(edge_kind,'normal'), COALESCE(quantity_sign,'normal'),"
        " COALESCE(status,'active'), SUM(quantity), SUM({0})"
        " FROM doc_flow_edges WHERE tenant_id=?"
        " GROUP BY source_bo, source_id, source_item, pool,"
        " COALESCE(edge_kind,'normal'), COALESCE(quantity_sign,'normal'),"
        " COALESCE(status,'active')"
    ).format(expr)
    return lambda: conn.execute(sql, (1,)).fetchall()


def _trace_sql(conn: sqlite3.Connection, line_count: int) -> Callable[[], Any]:
    ctx = config_context()
    ids = [str(i + 1) for i in range(min(500, line_count))]
    placeholders = ", ".join("?" * len(ids))
    sql = (
        "SELECT {0} FROM doc_flow_edges WHERE tenant_id=?"
        " AND ((target_bo='outbound_order' AND target_id IN ({1}))"
        " OR (source_bo='outbound_order' AND source_id IN ({1})))"
        " ORDER BY derived_at, id LIMIT ?"
    ).format(", ".join(_EDGE_COLS), placeholders)
    params = tuple([1] + ids + ids + [1000])

    def run():
        rows = _rows(conn, sql, params)
        reverse_ids = sorted({
            str(row.get("reverses_edge_id")) for row in rows
            if row.get("reverses_edge_id")
        })
        root_map: Dict[str, Dict[str, Any]] = {}
        if reverse_ids:
            ph = ", ".join("?" * len(reverse_ids))
            roots = _rows(
                conn,
                "SELECT {0} FROM doc_flow_edges WHERE tenant_id=? AND id IN ({1})"
                .format(", ".join(_EDGE_COLS), ph),
                tuple([1] + reverse_ids))
            root_map = {str(r["id"]): r for r in roots}
        return aggregate_trace_edges(
            rows, "source", rows_by_id=root_map, context=ctx)

    return run


def _edges_expand_sql(conn: sqlite3.Connection, line_count: int) -> Callable[[], Any]:
    ids = [str(i + 1) for i in range(min(500, line_count))]
    placeholders = ", ".join("?" * len(ids))
    sql = (
        "SELECT {0} FROM doc_flow_edges WHERE tenant_id=?"
        " AND ((source_bo='outbound_order' AND source_id IN ({1}))"
        " OR (target_bo='outbound_order' AND target_id IN ({1})))"
        " ORDER BY derived_at, id LIMIT ?"
    ).format(", ".join(_EDGE_COLS), placeholders)
    params = tuple([1] + ids + ids + [1001])
    return lambda: conn.execute(sql, params).fetchall()


def _list_sources_sql(conn: sqlite3.Connection) -> Callable[[], Any]:
    sql = (
        "SELECT s.id, s.qty - COALESCE(c.consumed_qty, 0) AS remaining"
        " FROM bench_source_lines s LEFT JOIN v_doc_flow_consumed_qty c"
        " ON c.tenant_id = s.tenant_id AND c.source_bo = s.bo"
        " AND c.source_id = s.source_id AND c.source_item = s.source_item"
        " AND c.pool = 'default'"
        " WHERE s.tenant_id = ? AND s.status = 'active'"
        " AND (s.qty - COALESCE(c.consumed_qty, 0)) > 0"
        " ORDER BY s.id LIMIT 50 OFFSET 0"
    )
    return lambda: conn.execute(sql, (1,)).fetchall()


def _measure(fn: Callable[[], Any], runs: int) -> Dict[str, Any]:
    fn()  # warmup
    durations: List[float] = []
    for _ in range(runs):
        started = time.perf_counter()
        fn()
        durations.append((time.perf_counter() - started) * 1000.0)
    durations.sort()
    p95_index = min(len(durations) - 1, int(round(0.95 * (len(durations) - 1))))
    return {
        "runs": runs,
        "p50_ms": round(durations[len(durations) // 2], 2),
        "p95_ms": round(durations[p95_index], 2),
        "max_ms": round(durations[-1], 2),
    }


def run_benchmark(edge_count: int = 100000, runs: int = 5) -> Dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="doc_flow_bench_") as tmp:
        db_path = Path(tmp) / "bench.sqlite"
        conn = sqlite3.connect(str(db_path))
        try:
            seeded = _seed(conn, edge_count)
            results = {
                "seed": seeded,
                "metrics_aggregate": _measure(_metrics_sql(conn), runs),
                "trace_scope": _measure(
                    _trace_sql(conn, seeded["lines"]), runs),
                "edges_expand": _measure(
                    _edges_expand_sql(conn, seeded["lines"]), runs),
                "list_sources_join": _measure(_list_sources_sql(conn), runs),
            }
        finally:
            conn.close()
    # 非阻断软预算（仅 warnings；阈值可由评审调整）
    budgets = {
        "metrics_aggregate": 200.0,
        "trace_scope": 300.0,
        "edges_expand": 300.0,
        "list_sources_join": 200.0,
    }
    warnings = [
        "%s p95 %.1fms > soft budget %.0fms" % (
            name, results[name]["p95_ms"], budget)
        for name, budget in budgets.items()
        if results[name]["p95_ms"] > budget
    ]
    results["soft_budgets_ms"] = budgets
    results["warnings"] = warnings
    return results


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--edges", type=int, default=100000)
    parser.add_argument("--runs", type=int, default=5)
    args = parser.parse_args()
    report = run_benchmark(args.edges, max(1, args.runs))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
