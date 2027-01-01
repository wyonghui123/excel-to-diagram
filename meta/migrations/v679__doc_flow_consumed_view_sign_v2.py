# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 仅重建只读消耗视图定义（不写边数据、不改表结构）。
# [ALLOW_DESTRUCTIVE] rollback/升级需 DROP VIEW 后按声明重建（生产不执行 down）。
"""v679 — 消耗视图按声明式 sign 公式重建（S9 T1）。

背景：S9 统一取号公式改为按 ``edge_kind``（red_ink/counter 扣减、
normal/reversal 跟随 quantity_sign），旧视图只按 quantity_sign 取号；
边数据与表结构不变，仅重建只读视图定义。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Dict

VIEW = "v_doc_flow_consumed_qty"

_LEGACY_VIEW_SQL = (
    "SELECT tenant_id, source_bo, source_id, source_item, pool, "
    "SUM(CASE WHEN status='active' AND quantity_sign='normal' "
    "         THEN quantity ELSE 0 END) "
    "- SUM(CASE WHEN status='active' AND quantity_sign='red' "
    "         THEN quantity ELSE 0 END) AS consumed_qty "
    "FROM doc_flow_edges "
    "GROUP BY tenant_id, source_bo, source_id, source_item, pool"
)


def requires_tables() -> list:
    return ["doc_flow_edges"]


def prerequisites() -> list:
    return []


def _view_sql() -> str:
    from meta.core.doc_flow_schema import _build_consumed_view_meta
    return str(_build_consumed_view_meta().view_definition or "").strip()


def _apply(conn) -> Dict[str, Any]:
    definition = _view_sql()
    if not definition:
        raise RuntimeError("消耗视图定义缺失")
    conn.execute("DROP VIEW IF EXISTS %s" % VIEW)
    conn.execute("CREATE VIEW %s AS %s" % (VIEW, definition))
    return {"view": VIEW, "rebuilt": True}


def _verify_conn(conn) -> bool:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='view' AND name=?",
        (VIEW,)).fetchone()
    if not row:
        print("[v679 verify] FAIL: 缺视图 %s" % VIEW)
        return False
    sql = str(row[0] or "").lower().replace("(", " ").replace(")", " ")
    norm = " ".join(sql.split())
    if "edge_kind" not in norm or "abs quantity" not in norm:
        print("[v679 verify] FAIL: 视图未使用统一 sign 公式")
        return False
    print("[v679 verify] PASS")
    return True


def migrate_conn(conn) -> bool:
    """在已打开连接上重建消耗视图（双后端 / 测试复用，本函数负责提交）。"""
    _apply(conn)
    conn.commit()
    print("[v679] 完成: 消耗视图已按声明式 sign 公式重建")
    return True


def verify_conn(conn) -> bool:
    return _verify_conn(conn)


def rollback_conn(conn) -> bool:
    conn.execute("DROP VIEW IF EXISTS %s" % VIEW)
    conn.execute("CREATE VIEW %s AS %s" % (VIEW, _LEGACY_VIEW_SQL))
    conn.commit()
    return True


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print("[v679 verify] FAIL: DB 不存在")
        return False
    conn = sqlite3.connect(str(path))
    try:
        return _verify_conn(conn)
    finally:
        conn.close()


def migrate(db_path, skip_backup: bool = False) -> bool:
    path = Path(db_path)
    if not path.exists():
        print("[v679] DB 不存在: %s" % path)
        return False
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        _apply(conn)
        conn.commit()
        print("[v679] 完成: 消耗视图已按声明式 sign 公式重建")
        return True
    except Exception as error:
        conn.rollback()
        print("[v679] 失败: %s" % error)
        raise
    finally:
        conn.close()


def rollback(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        conn.execute("DROP VIEW IF EXISTS %s" % VIEW)
        conn.execute("CREATE VIEW %s AS %s" % (VIEW, _LEGACY_VIEW_SQL))
        conn.commit()
        return True
    except Exception as error:
        conn.rollback()
        print("[v679 rollback] 失败: %s" % error)
        return False
    finally:
        conn.close()


def migrate_pg(data_source) -> bool:
    try:
        definition = _view_sql()
        if not definition:
            return False
        data_source.execute(
            "CREATE OR REPLACE VIEW %s AS %s" % (VIEW, definition))
        return True
    except Exception as error:
        print("[v679 pg] 失败: %s" % error)
        return False


downgrade = rollback
