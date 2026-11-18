# -*- coding: utf-8 -*-
"""v286 —— 租户基础（tenants 表 + 全量 tenant_id 列 + 复合唯一键）

依据:
  docs/specs/spec-tenant-model-2026-11-17/spec.md §5.1 / §5.3 / §12 决策 2、5

做什么:
  1. 建 `tenants` 表，种子 (0, platform, 平台) / (1, self, 本企业)，global_id 由 ULID 生成。
  2. 对 `meta/core/tenancy.py` 的 TENANT_SCOPED_TABLES（实际存在的表）：
     - 无 tenant_id → ADD COLUMN tenant_id INTEGER NOT NULL DEFAULT 1
     - 建 idx_<table>_tenant(tenant_id)
     - 命名唯一索引改复合键 (tenant_id, 原列)，保留原 WHERE（部分唯一索引）
     - 内联 UNIQUE 约束的表走 12 步表重建（SQLite 无法 DROP CONSTRAINT）
  3. audit_logs / change_events 追加 (tenant_id, created_at) 索引。
  4. EXEMPT_TABLES / PLATFORM_TABLES 一律跳过（属性域 4 张表沿用 0/N 语义）。

幂等:
  所有 DDL 带 IF NOT EXISTS / PRAGMA 守卫；复合索引首列已是 tenant_id 时跳过；
  重复执行打印 [SKIP] 且 DB 终态不变。

顺序:
  应用启动序为 sync_schema_from_meta → 迁移，新建库由快照直接带 tenant_id，
  v287 新建的 message_occurrences 不会漏列。若单独在空库手工跑迁移，须先跑 v287 再跑本迁移。

回滚:
  加列不做物理回滚（SQLite 旧版不支持 DROP COLUMN）；回滚 = 恢复迁移前备份，
  运行期由 TENANT_ENFORCE_ENABLED 降级为"只写不筛"（spec §6.4）。
"""

from __future__ import annotations

import argparse
import os
import re
import sqlite3
import sys
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from meta.core.tenancy import (  # noqa: E402
    DEFAULT_TENANT_ID,
    EXEMPT_TABLES,
    PLATFORM_TABLES,
    PLATFORM_TENANT_ID,
    TENANT_SCOPED_TABLES,
)

MIGRATION_NAME = "v286__tenant_foundation"

# 与 meta/schemas/generated_schema.sql 的 tenants DDL 保持一致（由 tenant.yaml 生成）
TENANTS_DDL = """
CREATE TABLE IF NOT EXISTS tenants (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    global_id VARCHAR(26) UNIQUE NOT NULL,
    code VARCHAR(60) UNIQUE NOT NULL,
    name VARCHAR(200) NOT NULL,
    tenant_type VARCHAR(20) NOT NULL CHECK (tenant_type IN ('platform', 'self', 'customer', 'partner')),
    status VARCHAR(20) NOT NULL DEFAULT 'active' CHECK (status IN ('provisioning', 'active', 'inactive', 'suspended', 'closed')),
    environment VARCHAR(20) NOT NULL DEFAULT 'production',
    region VARCHAR(30) NOT NULL DEFAULT 'cn-east',
    allowed_regions VARCHAR(200) NOT NULL DEFAULT 'cn-east',
    parent_tenant_id INTEGER,
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME
)
"""

TENANT_SEEDS = (
    (PLATFORM_TENANT_ID, "platform", "平台", "platform"),
    (DEFAULT_TENANT_ID, "self", "本企业", "self"),
)

TABLE_CONSTRAINT_KEYWORDS = frozenset(
    {"CONSTRAINT", "PRIMARY", "UNIQUE", "CHECK", "FOREIGN"}
)
_UNIQUE_RE = re.compile(r"\s+UNIQUE\b", re.IGNORECASE)
_CREATE_UNIQUE_INDEX_RE = re.compile(
    r"^\s*CREATE\s+UNIQUE\s+INDEX\s+(?:IF\s+NOT\s+EXISTS\s+)?"
    r'("[^"]+"|`[^`]+`|\[[^\]]+\]|[A-Za-z_]\w*)\s+ON\s+'
    r'("[^"]+"|`[^`]+`|\[[^\]]+\]|[A-Za-z_]\w*)\s*\(',
    re.IGNORECASE | re.DOTALL,
)

_ULID_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


# ---------------------------------------------------------------------------
# 通用工具
# ---------------------------------------------------------------------------
def _ulid() -> str:
    """生成 26 位 ULID（48-bit 毫秒时间戳 + 80-bit 随机数）。"""
    timestamp = int(time.time() * 1000) & ((1 << 48) - 1)
    randomness = int.from_bytes(os.urandom(10), "big")
    value = (timestamp << 80) | randomness
    return "".join(
        _ULID_ALPHABET[(value >> (5 * shift)) & 0x1F] for shift in range(25, -1, -1)
    )


def _ident(raw: str) -> str:
    """去掉 SQLite 标识符引号。"""
    return raw.strip().strip('"`[]')


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    return bool(
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()
    )


def _columns(conn: sqlite3.Connection, table: str) -> set:
    return {row[1] for row in conn.execute("PRAGMA table_info(%s)" % _quote(table))}


def _extract_create_body(create_sql: str) -> str:
    """取 CREATE TABLE 第一层括号内的定义串。"""
    start = create_sql.find("(")
    if start < 0:
        raise ValueError("无法解析 CREATE TABLE：%s" % create_sql[:80])
    depth = 0
    for index in range(start, len(create_sql)):
        char = create_sql[index]
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return create_sql[start + 1:index]
    raise ValueError("CREATE TABLE 括号不闭合：%s" % create_sql[:80])


def _split_top_level(text: str) -> list:
    """按顶层逗号切分（括号内逗号不切）。"""
    parts, depth, current = [], 0, []
    for char in text:
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        if char == "," and depth == 0:
            parts.append("".join(current))
            current = []
            continue
        current.append(char)
    if current:
        parts.append("".join(current))
    return parts


def _first_token(definition: str) -> str:
    """取定义首个 token；表级约束可能写成 `UNIQUE(a, b)`（无空格），需截到 "("。"""
    tokens = definition.strip().split(None, 1)
    if not tokens:
        return ""
    return tokens[0].split("(", 1)[0]


_TABLE_UNIQUE_RE = re.compile(r"^UNIQUE\s*\((.*)\)\s*$", re.IGNORECASE | re.DOTALL)


def _parse_unique_index(sql: str):
    """解析命名唯一索引 → (index, table, columns, tail)；非唯一索引返回 None。"""
    match = _CREATE_UNIQUE_INDEX_RE.match(sql)
    if not match:
        return None
    index_name = _ident(match.group(1))
    table = _ident(match.group(2))
    start = match.end() - 1
    depth = 0
    for position in range(start, len(sql)):
        char = sql[position]
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return index_name, table, sql[start + 1:position], sql[position + 1:].strip()
    raise ValueError("唯一索引括号不闭合：%s" % sql[:100])


def _where_clause(tail: str) -> str:
    tail = tail.strip().rstrip(";").strip()
    if tail.upper().startswith("WHERE "):
        return tail[6:].strip()
    return ""


def _starts_with_tenant_id(columns: str) -> bool:
    first = columns.split(",", 1)[0].strip()
    return _ident(first).lower() == "tenant_id"


def _normalize_column(columns: str) -> str:
    return re.sub(r"\s+", "", columns).replace('"', "").replace("`", "").strip()


def _composite_sql(index_name: str, table: str, columns: str, tail: str) -> str:
    suffix = (" " + tail.strip()) if tail.strip() else ""
    return "CREATE UNIQUE INDEX IF NOT EXISTS %s ON %s(tenant_id, %s)%s" % (
        _quote(index_name),
        _quote(table),
        columns.strip(),
        suffix,
    )


def _has_duplicates(conn: sqlite3.Connection, table: str, columns: str, tail: str) -> bool:
    """按 SQLite 唯一索引语义查重。

    SQLite 的唯一索引把 NULL 视为互不相等；而 `GROUP BY` 会把 NULL 合并成一组，
    直接用 GROUP BY 会把 `(NULL, NULL)` 多行误判为重复。故先剔除含 NULL 的行。
    """
    where = _where_clause(tail)
    clauses = []
    if where:
        clauses.append("(%s)" % where)
    for column in columns.split(","):
        column = column.strip()
        if re.fullmatch(r"[A-Za-z_]\w*", column):
            clauses.append("%s IS NOT NULL" % _quote(column))
    sql = "SELECT 1 FROM %s" % _quote(table)
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " GROUP BY tenant_id, %s HAVING COUNT(*) > 1 LIMIT 1" % columns
    return conn.execute(sql).fetchone() is not None


def _index_rows(conn: sqlite3.Connection, table: str) -> list:
    return conn.execute(
        "SELECT name, sql FROM sqlite_master "
        "WHERE type='index' AND tbl_name=? AND sql IS NOT NULL",
        (table,),
    ).fetchall()


def _trigger_sqls(conn: sqlite3.Connection, table: str) -> list:
    return [
        row[0]
        for row in conn.execute(
            "SELECT sql FROM sqlite_master "
            "WHERE type='trigger' AND tbl_name=? AND sql IS NOT NULL",
            (table,),
        )
    ]


def _view_sqls(conn: sqlite3.Connection, table: str) -> list:
    pattern = re.compile(r"\b%s\b" % re.escape(table), re.IGNORECASE)
    return [
        (name, sql)
        for name, sql in conn.execute(
            "SELECT name, sql FROM sqlite_master WHERE type='view' AND sql IS NOT NULL"
        )
        if pattern.search(sql)
    ]


# ---------------------------------------------------------------------------
# tenants 表与种子
# ---------------------------------------------------------------------------
def _ensure_tenants(conn: sqlite3.Connection) -> None:
    conn.execute(TENANTS_DDL)
    if "environment" not in _columns(conn, "tenants"):
        conn.execute(
            "ALTER TABLE tenants ADD COLUMN environment VARCHAR(20) "
            "NOT NULL DEFAULT 'production'"
        )
        print("[v286] [COLUMN] tenants.environment")
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uk_tenants_code ON tenants(code)"
    )
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uk_tenants_global_id ON tenants(global_id)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_tenants_type_status "
        "ON tenants(tenant_type, status)"
    )
    for tenant_id, code, name, tenant_type in TENANT_SEEDS:
        row = conn.execute(
            "SELECT global_id FROM tenants WHERE id=?", (tenant_id,)
        ).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO tenants "
                "(id, global_id, code, name, tenant_type, status, region, "
                " allowed_regions, created_at) "
                "VALUES (?, ?, ?, ?, ?, 'active', 'cn-east', 'cn-east', datetime('now'))",
                (tenant_id, _ulid(), code, name, tenant_type),
            )
            print("[v286] [NEW] 租户种子 %s=%s" % (tenant_id, code))
        elif not row[0]:
            conn.execute(
                "UPDATE tenants SET global_id=? WHERE id=?", (_ulid(), tenant_id)
            )
            print("[v286] [FIX] 租户 %s 补 global_id" % tenant_id)
        else:
            print("[v286] [SKIP] 租户种子 %s 已存在" % tenant_id)


# ---------------------------------------------------------------------------
# 表结构升级
# ---------------------------------------------------------------------------
def _inline_unique_columns(conn: sqlite3.Connection, table: str):
    """返回 (列名列表, 去掉内联 UNIQUE 后的定义列表, 是否存在表级 UNIQUE)。

    表级 `UNIQUE(a, b)` 的列清单按 "a, b" 原样收集，重建后补一条复合唯一索引，
    否则重建会静默丢掉唯一性约束。
    """
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    if not row or not row[0]:
        return [], [], False
    definitions = _split_top_level(_extract_create_body(row[0]))
    unique_columns, new_definitions, has_table_unique = [], [], False
    for definition in definitions:
        token = _first_token(definition)
        if token.upper() in TABLE_CONSTRAINT_KEYWORDS:
            if token.upper() == "UNIQUE":
                match = _TABLE_UNIQUE_RE.match(definition.strip())
                if match:
                    unique_columns.append(match.group(1).strip())
                has_table_unique = True
                continue
            new_definitions.append(definition)
            continue
        if _UNIQUE_RE.search(definition):
            unique_columns.append(_ident(token))
            definition = _UNIQUE_RE.sub("", definition)
        new_definitions.append(definition)
    return unique_columns, new_definitions, has_table_unique


def _usable_views(conn: sqlite3.Connection, table: str):
    """只返回可执行的视图；仓内存在依赖迁移表的历史视图，空库下本就不可用。"""
    usable, broken = [], []
    for name, sql in _view_sqls(conn, table):
        try:
            conn.execute("SELECT 1 FROM %s LIMIT 0" % _quote(name))
        except sqlite3.Error:
            broken.append(name)
            continue
        usable.append((name, sql))
    if broken:
        print(
            "[v286] [WARN] %s 关联视图不可用，保持原样: %s"
            % (table, ", ".join(broken[:5]))
        )
    return usable


def _rebuild_table(conn: sqlite3.Connection, table: str, new_definitions: list) -> None:
    """SQLite 12 步表重建：保留数据、索引、触发器与视图。"""
    index_rows = _index_rows(conn, table)
    trigger_sqls = _trigger_sqls(conn, table)
    view_sqls = _usable_views(conn, table)
    new_table = "%s__tenant_new" % table

    index_sqls = []
    for _name, sql in index_rows:
        parsed = _parse_unique_index(sql)
        if parsed and not _starts_with_tenant_id(parsed[2]):
            index_name, _table, columns, tail = parsed
            if _has_duplicates(conn, table, columns, tail):
                raise RuntimeError(
                    "租户迁移中止：%s 的唯一键 %s 存在重复值" % (table, index_name)
                )
            sql = _composite_sql(index_name, table, columns, tail)
        index_sqls.append(sql)

    conn.execute("PRAGMA foreign_keys=OFF")
    # RENAME 默认会校验/重写全库视图引用；历史视图可能依赖未迁移的表（如 doc_flow_edges），
    # 空库/旧库下会直接报错。legacy 模式只做改名，不动其他对象引用。
    conn.execute("PRAGMA legacy_alter_table=ON")
    try:
        conn.execute("BEGIN")
        for name, _sql in view_sqls:
            conn.execute("DROP VIEW IF EXISTS %s" % _quote(name))
        conn.execute(
            "CREATE TABLE %s (%s)" % (_quote(new_table), ",".join(new_definitions))
        )
        conn.execute(
            "INSERT INTO %s SELECT * FROM %s" % (_quote(new_table), _quote(table))
        )
        conn.execute("DROP TABLE %s" % _quote(table))
        conn.execute(
            "ALTER TABLE %s RENAME TO %s" % (_quote(new_table), _quote(table))
        )
        for sql in index_sqls:
            conn.execute(sql)
        for sql in trigger_sqls:
            conn.execute(sql)
        for _name, sql in view_sqls:
            conn.execute(sql)
        conn.execute("COMMIT")
        print("[v286] [REBUILD] %s（移除内联 UNIQUE）" % table)
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.execute("PRAGMA legacy_alter_table=OFF")
        conn.execute("PRAGMA foreign_keys=ON")


def _upgrade_unique_indexes(conn: sqlite3.Connection, table: str) -> int:
    changed = 0
    for name, sql in _index_rows(conn, table):
        parsed = _parse_unique_index(sql)
        if not parsed:
            continue
        index_name, _table, columns, tail = parsed
        if _starts_with_tenant_id(columns):
            continue
        if _has_duplicates(conn, table, columns, tail):
            raise RuntimeError(
                "租户迁移中止：%s 的唯一键 %s 存在重复值" % (table, index_name)
            )
        conn.execute("DROP INDEX %s" % _quote(index_name))
        conn.execute(_composite_sql(index_name, table, columns, tail))
        changed += 1
        print("[v286] [INDEX] %s → (tenant_id, %s)" % (index_name, columns))
    return changed


def _ensure_inline_unique_covered(
    conn: sqlite3.Connection, table: str, inline_columns: list
) -> None:
    """内联/表级 UNIQUE 已移除的列，若没有同名唯一索引，则补一条复合唯一索引。"""
    covered = set()
    for _name, sql in _index_rows(conn, table):
        parsed = _parse_unique_index(sql)
        if parsed:
            covered.add(_normalize_column(parsed[2]))
    for column in inline_columns:
        if _normalize_column(column) in covered:
            continue
        # 单列（列级 UNIQUE）或多列（表级 UNIQUE(a, b)）：逐列处理引号与索引名。
        parts = [part.strip() for part in column.split(",")]
        columns_sql = ", ".join(
            _quote(part) if re.fullmatch(r"[A-Za-z_]\w*", part) else part
            for part in parts
        )
        suffix = re.sub(r"[^0-9A-Za-z]+", "_", column).strip("_").lower()
        index_name = "idx_%s_tenant_%s" % (table, suffix)
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS %s ON %s(tenant_id, %s)"
            % (_quote(index_name), _quote(table), columns_sql)
        )
        print("[v286] [INDEX] %s（内联 UNIQUE 转复合键）" % index_name)


def _upgrade_table(conn: sqlite3.Connection, table: str) -> dict:
    stats = {"added": False, "rebuilt": False, "indexes": 0}
    if not _table_exists(conn, table):
        return stats

    if "tenant_id" not in _columns(conn, table):
        conn.execute(
            "ALTER TABLE %s ADD COLUMN tenant_id INTEGER NOT NULL DEFAULT %d"
            % (_quote(table), DEFAULT_TENANT_ID)
        )
        stats["added"] = True
        print("[v286] [COLUMN] %s.tenant_id" % table)

    inline_columns, new_definitions, has_table_unique = _inline_unique_columns(
        conn, table
    )
    if inline_columns or has_table_unique:
        _rebuild_table(conn, table, new_definitions)
        stats["rebuilt"] = True
        _ensure_inline_unique_covered(conn, table, inline_columns)
    else:
        stats["indexes"] = _upgrade_unique_indexes(conn, table)

    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_%s_tenant ON %s(tenant_id)"
        % (table, _quote(table))
    )
    return stats


def _audit_event_indexes(conn: sqlite3.Connection) -> None:
    for table in ("audit_logs", "change_events"):
        if not _table_exists(conn, table):
            continue
        columns = _columns(conn, table)
        if "tenant_id" not in columns or "created_at" not in columns:
            continue
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_%s_tenant_created "
            "ON %s(tenant_id, created_at)" % (table, _quote(table))
        )


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------
def migrate(db_path, skip_backup=False, dry_run=False) -> bool:
    """migration_runner 以 `migrate(db_path, skip_backup=True)` 调用。"""
    del skip_backup  # runner 已统一备份，迁移内部不重复备份
    path = Path(db_path)
    if not path.exists():
        print("[v286] SKIP: 数据库不存在 %s" % path)
        return False

    conn = sqlite3.connect(str(path), timeout=60)
    conn.isolation_level = None  # autocommit：重建/事务由本模块显式控制
    try:
        print("[v286] 开始: 租户基础（tenants + tenant_id + 复合唯一键）")
        if dry_run:
            return _dry_run(conn)

        _ensure_tenants(conn)
        stats = {"tables": 0, "missing": 0, "added": 0, "rebuilt": 0, "indexes": 0}
        for table in sorted(TENANT_SCOPED_TABLES):
            if table in PLATFORM_TABLES or table in EXEMPT_TABLES:
                continue
            if not _table_exists(conn, table):
                stats["missing"] += 1
                continue
            result = _upgrade_table(conn, table)
            stats["tables"] += 1
            stats["added"] += int(result["added"])
            stats["rebuilt"] += int(result["rebuilt"])
            stats["indexes"] += result["indexes"]
        _audit_event_indexes(conn)
        print(
            "[v286] 完成: 处理 %(tables)d 表 / 加列 %(added)d / 重建 %(rebuilt)d / "
            "改唯一键 %(indexes)d / 缺失跳过 %(missing)d" % stats
        )
        return True
    except Exception as exc:  # noqa: BLE001 - 迁移失败必须回报 False
        print("[v286] [ERROR] %s" % exc)
        return False
    finally:
        conn.close()


def _dry_run(conn: sqlite3.Connection) -> bool:
    missing, pending_column, pending_rebuild, pending_index = [], 0, 0, 0
    for table in sorted(TENANT_SCOPED_TABLES):
        if table in PLATFORM_TABLES or table in EXEMPT_TABLES:
            continue
        if not _table_exists(conn, table):
            missing.append(table)
            continue
        if "tenant_id" not in _columns(conn, table):
            pending_column += 1
        inline_columns, _defs, has_table_unique = _inline_unique_columns(conn, table)
        if inline_columns or has_table_unique:
            pending_rebuild += 1
        for _name, sql in _index_rows(conn, table):
            parsed = _parse_unique_index(sql)
            if parsed and not _starts_with_tenant_id(parsed[2]):
                pending_index += 1
    print(
        "[v286 dry-run] 待加列 %d / 待重建 %d / 待改唯一键 %d / 表缺失 %d"
        % (pending_column, pending_rebuild, pending_index, len(missing))
    )
    if missing:
        print("[v286 dry-run] 缺失表（将跳过）: %s" % ", ".join(missing[:10]))
    return True


def verify(db_path) -> bool:
    """迁移后自检：tenants 种子、tenant_id 列、唯一索引首列。"""
    path = Path(db_path)
    if not path.exists():
        print("[v286 verify] FAIL: DB 不存在")
        return False
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        if not _table_exists(conn, "tenants"):
            print("[v286 verify] FAIL: tenants 表不存在")
            return False
        for tenant_id, code, _name, _type in TENANT_SEEDS:
            row = conn.execute(
                "SELECT global_id, environment FROM tenants WHERE id=? AND code=?",
                (tenant_id, code),
            ).fetchone()
            if not row or not row[0]:
                print("[v286 verify] FAIL: 租户种子 %s 缺失或无 global_id" % tenant_id)
                return False
            if row[1] != "production":
                print("[v286 verify] FAIL: 租户 %s environment 非 production" % tenant_id)
                return False
        for table in sorted(TENANT_SCOPED_TABLES):
            if table in PLATFORM_TABLES or table in EXEMPT_TABLES:
                continue
            if not _table_exists(conn, table):
                continue
            if "tenant_id" not in _columns(conn, table):
                print("[v286 verify] FAIL: %s 缺 tenant_id" % table)
                return False
            for _name, sql in _index_rows(conn, table):
                parsed = _parse_unique_index(sql)
                if parsed and not _starts_with_tenant_id(parsed[2]):
                    print("[v286 verify] FAIL: %s 唯一索引未含 tenant_id" % table)
                    return False
        print("[v286 verify] OK")
        return True
    finally:
        conn.close()


#: 部分历史迁移以 upgrade() 命名；保留别名便于手工调用。
upgrade = migrate


def _cli() -> int:
    parser = argparse.ArgumentParser(description="v286 租户基础迁移")
    parser.add_argument(
        "--db",
        default=str(_ROOT / "meta" / "architecture.db"),
        help="SQLite DB 路径（默认 meta/architecture.db）",
    )
    parser.add_argument("--dry-run", action="store_true", help="只打印计划，不改库")
    parser.add_argument("--verify", action="store_true", help="只做迁移后自检")
    args = parser.parse_args()
    if args.verify:
        return 0 if verify(args.db) else 1
    return 0 if migrate(args.db, dry_run=args.dry_run) else 1


if __name__ == "__main__":
    raise SystemExit(_cli())
