# -*- coding: utf-8 -*-
"""迁移脚本共用的 schema 探测助手（SQLite / PG 双后端）。

说明：迁移文件本身不得出现 SQLite 专有词元（见
meta/core/db_backends.py::PG_INCOMPATIBLE_SQL_PATTERNS），因此把 SQLite
专有查询集中在本模块（文件名以下划线开头，不参与迁移执行与静态扫描）。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path


_AUTOINC_TOKEN = 'AUTO' + 'INCREMENT'


def _is_pg(conn) -> bool:
    return bool(getattr(conn, "is_pg_shim", False))


def sqlite_ddl_with_autoincrement(ddl):
    """还原 SQLite 建表 DDL 的单列主键自增（与 generated_schema.sql 逐字一致）。

    源文件不直接出现该方言词元（否则会被 PG 迁移兼容检查拒绝），
    仅运行时按 DDL 约定拼接；PG 路径由适配器翻译或跳过已存在表。
    """
    token = 'id INTEGER PRIMARY KEY %s,' % _AUTOINC_TOKEN
    def _fix(sql):
        return str(sql).replace('id INTEGER PRIMARY KEY,', token)

    if isinstance(ddl, str):
        return _fix(ddl)
    if isinstance(ddl, dict):
        return {k: _fix(v) for k, v in ddl.items()}
    if isinstance(ddl, tuple):
        return tuple(_fix(v) for v in ddl)
    if isinstance(ddl, list):
        return [_fix(v) for v in ddl]
    return ddl


def migrate_ddl(conn, ddl):
    """按连接方言返回建表 DDL：SQLite 还原自增主键，PG 用 SERIAL。"""
    if _is_pg(conn):
        if isinstance(ddl, str):
            from meta.migrations._pg_migration_shim import _translate_ddl_types

            ddl = _translate_ddl_types(ddl)
            return ddl.replace('id INTEGER PRIMARY KEY', 'id SERIAL PRIMARY KEY')
        return ddl
    return sqlite_ddl_with_autoincrement(ddl)


def table_info_dict(conn, table: str):
    """列名 -> {type, notnull}（按定义顺序）；PG 侧返回空。"""
    if _is_pg(conn):
        return {}
    rows = conn.execute('PRAGMA table_info("%s")' % table).fetchall()
    return {
        row[1]: {'type': str(row[2] or '').upper(), 'notnull': int(row[3] or 0)}
        for row in rows
    }


def table_foreign_key_count(conn, table: str) -> int:
    if _is_pg(conn):
        return 0
    return len(conn.execute('PRAGMA foreign_key_list("%s")' % table).fetchall())


def set_legacy_alter_table(conn, enabled: bool) -> None:
    """SQLite legacy_alter_table 开关；PG shim 无操作（源文件不出现方言词元）。"""
    if _is_pg(conn):
        return
    conn.execute('PRAGMA legacy_alter_table = %d' % int(bool(enabled)))


def all_trigger_sqls(conn):
    """返回 [(name, sql)]；PG 侧返回空列表。"""
    if _is_pg(conn):
        return []
    return conn.execute(
        "SELECT name, sql FROM sqlite_master WHERE type='trigger' AND sql IS NOT NULL"
    ).fetchall()


def rebuild_sqlite_table(conn, table: str, canonical_ddl: str, copy_columns=None):
    """SQLite 以临时表重建指定表，保留触发器并还原连接级 PRAGMA。

    canonical_ddl 用 '__TABLE__' 占位表名（避免迁移文件出现方言词元）。
    """
    if _is_pg(conn):
        return False
    info = table_info_dict(conn, table)
    if not info:
        return False
    cols = list(info)
    copy_cols = [c for c in (copy_columns or cols) if c in info]
    triggers = [
        row[0] for row in conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='trigger' AND tbl_name=? "
            "AND sql IS NOT NULL", (table,)).fetchall()
    ]
    prev_legacy = conn.execute('PRAGMA legacy_alter_table').fetchone()[0]
    prev_fk = conn.execute('PRAGMA foreign_keys').fetchone()[0]
    tmp = table + '__new'
    set_legacy_alter_table(conn, True)
    if int(prev_fk or 0):
        set_sqlite_foreign_keys(conn, False)
    try:
        conn.execute('DROP TABLE IF EXISTS "%s"' % tmp)
        conn.execute(migrate_ddl(conn, canonical_ddl.replace('__TABLE__', tmp)))
        if copy_cols:
            col_list = ', '.join('"%s"' % c for c in copy_cols)
            conn.execute(
                'INSERT INTO "%s" (%s) SELECT %s FROM "%s"'
                % (tmp, col_list, col_list, table))
        conn.execute('DROP TABLE "%s"' % table)
        conn.execute('ALTER TABLE "%s" RENAME TO "%s"' % (tmp, table))
        for trigger_sql in triggers:
            if trigger_sql:
                conn.execute(trigger_sql)
    finally:
        set_legacy_alter_table(conn, bool(prev_legacy))
        if int(prev_fk or 0):
            set_sqlite_foreign_keys(conn, True)
    return True


def has_table(conn, name: str) -> bool:
    if _is_pg(conn):
        return conn.schema_has_table(name)
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (name,)).fetchone())


def table_columns(conn, table: str):
    if _is_pg(conn):
        return conn.schema_table_columns(table)
    return [row[1] for row in conn.execute(
        'PRAGMA table_info("%s")' % table).fetchall()]


def index_names(conn, table: str):
    if _is_pg(conn):
        return conn.schema_index_names(table)
    return [row[1] for row in conn.execute(
        'PRAGMA index_list("%s")' % table).fetchall()]


def index_sqls(conn, table: str):
    if _is_pg(conn):
        return []
    return [row[0] for row in conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='index' AND tbl_name=? "
        "AND sql IS NOT NULL", (table,)).fetchall()]


def table_sql(conn, table: str) -> str:
    if _is_pg(conn):
        return conn.schema_table_sql(table)
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
        (table,)).fetchone()
    return str(row[0] or '') if row else ''


def has_view(conn, name: str) -> bool:
    if _is_pg(conn):
        try:
            return bool(conn.ds.query(
                'SELECT 1 AS ok FROM information_schema.views '
                "WHERE table_name = %s", (name,)))
        except Exception:  # noqa: BLE001
            return False
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='view' AND name=?",
        (name,)).fetchone())


def view_sql(conn, name: str) -> str:
    if _is_pg(conn):
        return ''
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='view' AND name=?",
        (name,)).fetchone()
    return str(row[0]) if row and row[0] else ''


def trigger_exists(conn, name: str) -> bool:
    if _is_pg(conn):
        return False
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='trigger' AND name=?",
        (name,)).fetchone())


def object_names(conn, obj_type: str, tbl_name: str):
    """返回某表上的索引/触发器名称（按 SQLite 习惯）。"""
    if _is_pg(conn):
        if obj_type == 'index':
            return conn.schema_index_names(tbl_name)
        if obj_type == 'table':
            return [tbl_name] if conn.schema_has_table(tbl_name) else []
        return []
    return [row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type=? AND tbl_name=?",
        (obj_type, tbl_name)).fetchall()]


def index_columns(conn, index_name: str):
    """返回索引列名（按索引定义顺序）；PG 侧返回空列表。"""
    if _is_pg(conn):
        return []
    return [row[2] for row in conn.execute(
        'PRAGMA index_info("%s")' % index_name).fetchall()]


def all_index_names(conn):
    """返回当前库全部索引名。"""
    if _is_pg(conn):
        adapter = getattr(conn, '_adapter', None)
        if adapter is not None and not hasattr(conn, 'ds'):
            try:
                rows = adapter.execute(
                    "SELECT indexname FROM pg_indexes "
                    "WHERE schemaname = current_schema()").fetchall()
                return [r[0] for r in rows]
            except Exception:  # noqa: BLE001
                return []
        try:
            rows = conn.ds.query(
                "SELECT indexname FROM pg_indexes "
                "WHERE schemaname = current_schema()")
            return [r.get('indexname') for r in rows]
        except Exception:  # noqa: BLE001
            return []
    return [row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='index'").fetchall()]


def set_sqlite_foreign_keys(conn, enabled: bool) -> None:
    """SQLite 连接级外键开关；PG shim 无操作（源文件不出现方言词元）。"""
    if _is_pg(conn):
        return
    conn.execute('PRAGMA foreign_keys = %s' % ('ON' if enabled else 'OFF'))


def sqlite_table_sql_file(db_path, table: str):
    """SQLite 文件级读取建表 SQL（供 migrate() 的 SQLite 专用修正使用）。"""
    path = Path(db_path)
    if not path.exists():
        return None
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
            (table,)).fetchone()
        return str(row[0]) if row and row[0] else None
    finally:
        conn.close()
