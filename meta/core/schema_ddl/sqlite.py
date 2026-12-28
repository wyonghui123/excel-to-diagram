# -*- coding: utf-8 -*-
"""SQLite DDL provider（Phase 1.6 WP5）。

依据: docs/specs/spec-tenant-pg-rls-2026-12-16/spec.md WP5.1

职责:
- 承载 SQLite 专有的 DDL 内省/重建能力：触发器快照恢复、缺失 FK 补落、
  冗余表级 UNIQUE 清理、索引对齐、过时 ``uidx_`` 索引清理；
- 提供 ``rebuild_table_with_checks``（类型/CHECK 同轮重建）。

边界:
- 本模块不得 import 任何 PG 专有模块（``meta.core.pg_rls`` 等）。
"""

from __future__ import annotations

import logging
import re
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from meta.core.models import ObjectType, RelationType, registry
from meta.core.schema_ddl import (
    SchemaDDLProvider,
    _replace_column_type,
    normalize_sql_type,
    parse_column_definition,
    split_top_level,
)

logger = logging.getLogger(__name__)

__all__ = [
    'SqliteDDLProvider',
    'create_provider',
    'expected_index_sig',
    'rebuild_table_with_checks',
    'split_quoted_top_level',
]


def split_quoted_top_level(text: str) -> List[str]:
    """按顶层逗号切分（感知引号与括号；用于解析现有 CREATE TABLE DDL）。"""
    parts = []
    depth = 0
    quote = None
    current = []
    for ch in text:
        if quote:
            current.append(ch)
            if ch == quote:
                quote = None
            continue
        if ch in ("'", '"', '`'):
            quote = ch
            current.append(ch)
        elif ch == '(':
            depth += 1
            current.append(ch)
        elif ch == ')':
            depth -= 1
            current.append(ch)
        elif ch == ',' and depth == 0:
            parts.append(''.join(current).strip())
            current = []
        else:
            current.append(ch)
    if ''.join(current).strip():
        parts.append(''.join(current).strip())
    return parts


def expected_index_sig(sql: str) -> Tuple[int, List[str], int]:
    """解析期望索引 SQL → (是否唯一, 列名列表, 是否部分索引)。"""
    uniq = 1 if re.search(r'CREATE\s+UNIQUE\s+INDEX', sql, re.IGNORECASE) else 0
    m = re.search(r'\((.*?)\)', sql, re.S)
    cols = []
    if m:
        cols = [c.strip().strip('"').strip('`').strip('[]').split(' ')[0]
                for c in m.group(1).split(',') if c.strip()]
    partial = 1 if re.search(r'\bWHERE\b', sql, re.IGNORECASE) else 0
    return uniq, cols, partial


def rebuild_table_with_checks(db_path: str, table: str, checks: Dict[str, List[str]],
                              types: Optional[Dict[str, str]] = None,
                              conn: Optional[sqlite3.Connection] = None,
                              nullable_columns: Optional[List[str]] = None) -> bool:
    """SQLite：重建表，同时对齐列类型并补齐列级 CHECK。

    类型/CHECK 在同一次 CREATE ... __new 中完成，避免同一张表重建两遍。

    Args:
        db_path: SQLite 数据库路径
        table: 目标表
        checks: {列名: 允许值列表}；已带 CHECK 且值域一致时跳过，值域不同则替换
        types: {列名: 目标类型}；归一化后与现类型相同则不替换
        conn: 可选复用连接（须为 autocommit：isolation_level=None）
        nullable_columns: 需放宽为可空的列名；已无可放宽的 NOT NULL 时跳过

    Returns:
        是否发生重建
    """
    owns_conn = conn is None
    if owns_conn:
        conn = sqlite3.connect(str(Path(db_path)), timeout=30)
        conn.isolation_level = None
    try:
        row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
        if not row or not row[0]:
            return False
        create_sql = row[0]
        start = create_sql.find("(")
        if start < 0:
            return False
        depth, index = 0, start
        while index < len(create_sql):
            char = create_sql[index]
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0:
                    break
            index += 1
        definitions = split_top_level(create_sql[start + 1:index])

        changed = False
        updated = []
        types = types or {}
        nullable = set(nullable_columns or ())
        for definition in definitions:
            name, info = parse_column_definition(definition)
            if not name:
                updated.append(definition)
                continue
            target_type = types.get(name)
            if target_type and (info or {}).get("type") != normalize_sql_type(target_type):
                replaced = _replace_column_type(definition, name, target_type)
                if replaced != definition:
                    definition = replaced
                    changed = True
            if name in nullable and re.search(r"\bNOT\s+NULL\b", definition, flags=re.IGNORECASE):
                relaxed = re.sub(r"\s+NOT\s+NULL\b", "", definition, count=1,
                                 flags=re.IGNORECASE)
                if relaxed != definition:
                    definition = relaxed
                    changed = True
            if name in checks:
                want = checks[name]
                have = (info or {}).get("check")
                quoted = ", ".join("'{0}'".format(v.replace("'", "''")) for v in want)
                clause = " CHECK ({0} IN ({1}))".format(name, quoted)
                if not have:
                    # 无 CHECK：直接追加
                    definition = definition.rstrip() + clause
                    changed = True
                elif set(have) != set(want):
                    # 值域漂移：剥离本列旧 CHECK（仅 IN 形式，限定列名）后追加新值域
                    definition = re.sub(
                        r"\s*CHECK\s*\(\s*\"?{0}\"?\s+IN\s*\([^)]*\)\s*\)".format(
                            re.escape(name)),
                        "", definition, flags=re.IGNORECASE).rstrip()
                    definition = definition + clause
                    changed = True
            updated.append(definition)
        if not changed:
            return False

        index_sqls = [item[0] for item in conn.execute(
            "SELECT sql FROM sqlite_master WHERE type IN ('index','trigger') "
            "AND tbl_name=? AND sql IS NOT NULL", (table,))]
        # 引用本表的视图：DROP TABLE 后视图失效（SQLite 会报
        # "error in view ...: no such table"），必须先降后升。
        # 视图可能链式依赖（v_a 引用 v_b 引用本表），需按依赖波次传递闭包，
        # 否则重建表时 RENAME 会因残留的上层视图指向已降视图而失败。
        all_views = [
            (item[0], item[1]) for item in conn.execute(
                "SELECT name, sql FROM sqlite_master WHERE type='view' AND sql IS NOT NULL")
        ]
        view_sqls = []
        known = {table}
        while True:
            wave = [
                (name, sql) for name, sql in all_views
                if name not in known and any(
                    re.search(r"\b{0}\b".format(re.escape(dep)), sql, re.IGNORECASE)
                    for dep in known)
            ]
            if not wave:
                break
            view_sqls.extend(wave)
            known.update(name for name, _sql in wave)
        conn.execute("PRAGMA foreign_keys=OFF")
        try:
            conn.execute("BEGIN")
            for name, _sql in view_sqls:
                conn.execute("DROP VIEW IF EXISTS {0}".format(name))
            conn.execute("CREATE TABLE {0}__new ({1})".format(table, ",".join(updated)))
            conn.execute("INSERT INTO {0}__new SELECT * FROM {0}".format(table))
            conn.execute("DROP TABLE {0}".format(table))
            conn.execute("ALTER TABLE {0}__new RENAME TO {0}".format(table))
            for sql in index_sqls:
                conn.execute(sql)
            for _name, sql in view_sqls:
                conn.execute(sql)
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.execute("PRAGMA foreign_keys=ON")
        return True
    finally:
        if owns_conn:
            conn.close()


class SqliteDDLProvider(SchemaDDLProvider):
    """SQLite 方言 provider（默认行为即 SQLite，覆盖迁移内省/重建钩子）。"""

    backend = 'sqlite'

    # -- 触发器快照/恢复 --------------------------------------------------
    def snapshot_triggers(self, data_source, raw_conn=None) -> List[Tuple[str, str]]:
        if raw_conn is None:
            return []
        return list(raw_conn.execute(
            "SELECT name, sql FROM sqlite_master WHERE type='trigger' AND sql IS NOT NULL"
        ).fetchall())

    def restore_triggers(self, data_source, raw_conn, saved_triggers) -> int:
        if not saved_triggers or raw_conn is None:
            return 0
        restored = 0
        for trigger_name, trigger_sql in saved_triggers:
            exists = raw_conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='trigger' AND name=?",
                (trigger_name,)).fetchone()
            if exists:
                continue
            try:
                raw_conn.execute(trigger_sql)
                restored += 1
            except Exception as e:
                logger.warning('[SchemaMigrator] TRIGGER restore failed: %s | SQL: %s',
                               e, trigger_sql)
        if restored:
            raw_conn.commit()
        return restored

    # -- FK 补落 ----------------------------------------------------------
    def sync_missing_fks(self, migrator, obj, table_map, dry_run: bool = False) -> List[str]:
        """表已存在时补落新增 FK。

        SQLite 不支持 ADD CONSTRAINT，唯一合法路径是「建新表 → 拷数据 → 换名」。
        修复前 Migrator 对已存在表只走 ADD COLUMN，新增 relations 永远落不成真 FK。
        """
        if obj.object_type != ObjectType.ENTITY or not obj.table_name:
            return []

        try:
            cursor = migrator.ds.execute(
                'PRAGMA foreign_key_list("{0}")'.format(obj.table_name))
            actual = set()
            for row in (cursor.fetchall() if cursor else []):
                actual.add(row[3] if isinstance(row, tuple) else row['from'])
        except Exception:
            return []

        clauses, missing = [], []
        for relation in obj.relations:
            if relation.relation_type not in (RelationType.PARENT_CHILD,
                                              RelationType.REFERENCE):
                continue
            if (relation.relation_type == RelationType.REFERENCE
                    and not relation.source_field):
                continue
            if getattr(relation, 'enforcement', 'database') != 'database':
                continue  # application / virtual 不补 DB FK
            if relation.cardinality not in ('N:1', '1:1'):
                continue
            if getattr(relation, 'target_field', None) not in (None, '', 'id'):
                continue  # code 型关系由运行时守卫校验，不建 DDL 外键
            fk_column = getattr(relation, 'source_field', '') or ''
            if not fk_column:
                continue  # [REL-C-12] 禁止静默回退 {target_object}_id
            if fk_column in actual:
                continue
            target_obj = registry.get(relation.target_object)
            if target_obj is not None and target_obj.object_type == ObjectType.VIEW:
                # 视图不能作为 SQLite FK 父表；仅保留逻辑关系（v426）
                continue
            ref_table = table_map.get(relation.target_object,
                                      relation.target_object)
            clauses.append('FOREIGN KEY ({0}) REFERENCES {1}(id)'.format(
                fk_column, ref_table))
            missing.append(fk_column)

        if not clauses:
            return []

        try:
            violations = migrator.ds.execute(
                'PRAGMA foreign_key_check("{0}")'.format(
                    obj.table_name)).fetchall()
        except Exception as e:
            # 存量库可能还有指向视图的历史 FK，foreign_key_check 会直接抛
            # "foreign key mismatch"；此时跳过本表，不让整轮同步失败。
            print("[SKIP-FK] {0}: 外键检查失败，跳过重建 ({1})".format(
                obj.table_name, e))
            return []
        if violations:
            print("[SKIP-FK] {0}: 存在 {1} 条外键违规，跳过重建以免丢数据".format(
                obj.table_name, len(violations)))
            return []

        views = migrator._dependent_views(obj.table_name)
        sqls = migrator._rebuild_table_with_fks(obj.table_name, clauses)
        if dry_run:
            return sqls

        # 重建期间必须关闭 FK：新声明的 FK 会校验既有数据，DROP TABLE 也会触发
        # 引用校验。注意 SQLite 的 PRAGMA foreign_keys 在事务内是 no-op，故必须在
        # 无事务状态下设置（写队列连接为 autocommit）。
        migrator.ds.execute('PRAGMA foreign_keys=OFF')
        # 新版 SQLite 的 RENAME 会重解析全库视图；存量库若存在依赖缺失对象的
        # 历史视图，会以 "error in view ..." 打断重建。legacy 模式下只改名不重解析。
        migrator.ds.execute('PRAGMA legacy_alter_table=ON')
        # 视图会阻止 DROP/RENAME（schema 重解析报 no such table），重建前后摘挂
        for name, _ in views:
            migrator.ds.execute('DROP VIEW IF EXISTS "{0}"'.format(name))
        try:
            for sql in sqls:
                migrator.ds.execute(sql)
            migrator.ds.commit()
        finally:
            for _, view_sql in views:
                if view_sql:
                    migrator.ds.execute(view_sql)
            migrator.ds.execute('PRAGMA legacy_alter_table=OFF')
            migrator.ds.execute('PRAGMA foreign_keys=ON')
            migrator.ds.commit()
        print("[REBUILD] {0}: ADD FK {1}".format(obj.table_name, missing))
        orphans = migrator.ds.execute(
            'PRAGMA foreign_key_check("{0}")'.format(obj.table_name)).fetchall()
        if orphans:
            print("[FK-ORPHAN] {0}: 历史数据有 {1} 行悬空引用，建议清理".format(
                obj.table_name, len(orphans)))
        return sqls

    def dependent_views(self, data_source, table: str) -> List[Tuple[str, str]]:
        """返回 SQL 中引用了该表的视图 [(name, sql)]（按创建顺序）。"""
        pattern = re.compile(
            r'(?<![\w])"?{0}"?(?![\w])'.format(re.escape(table)), re.I)
        views = []
        cursor = data_source.execute(
            "SELECT name, sql FROM sqlite_master WHERE type='view' ORDER BY rowid")
        for row in (cursor.fetchall() if cursor else []):
            name = row[0] if isinstance(row, tuple) else row['name']
            sql = row[1] if isinstance(row, tuple) else row['sql']
            if sql and pattern.search(sql):
                views.append((name, sql))
        return views

    def rebuild_table_with_fks(self, data_source, table: str,
                               fk_clauses) -> List[str]:
        """把缺失的 FOREIGN KEY 子句补进现有 DDL 并重建表（保留列/数据/触发器）。"""
        row = data_source.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
            (table,)).fetchone()
        ddl = row[0] if isinstance(row, tuple) else row['sql']
        if not ddl or 'CREATE TABLE' not in ddl.upper():
            return []

        triggers = []
        cursor = data_source.execute(
            "SELECT sql FROM sqlite_master WHERE type='trigger' AND tbl_name=?",
            (table,))
        for r in (cursor.fetchall() if cursor else []):
            sql = r[0] if isinstance(r, tuple) else r['sql']
            if sql:
                triggers.append(sql)

        # DROP TABLE 会连带删除该表所有显式索引（sqlite_autoindex_* 随 DDL 重建），
        # 故重建后按原 SQL 补回，避免索引丢失。
        indexes = []
        cursor = data_source.execute(
            "SELECT sql FROM sqlite_master WHERE type='index' AND tbl_name=?"
            " AND sql IS NOT NULL", (table,))
        for r in (cursor.fetchall() if cursor else []):
            sql = r[0] if isinstance(r, tuple) else r['sql']
            if sql:
                indexes.append(sql)

        body = ddl.rstrip()
        if not body.endswith(')'):
            return []
        body = body[:-1].rstrip()
        new_ddl = body + ',\n    ' + ',\n    '.join(fk_clauses) + '\n)'

        tmp = '_rebuild_{0}'.format(table)
        new_ddl = re.sub(
            r'(?is)^(\s*CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?)(?:["\[]?\w+["\]]?)',
            lambda m: '{0}"{1}"'.format(m.group(1), tmp),
            new_ddl, count=1)

        columns = []
        cursor = data_source.execute(
            'PRAGMA table_info("{0}")'.format(table))
        for r in (cursor.fetchall() if cursor else []):
            columns.append(r[1] if isinstance(r, tuple) else r['name'])
        col_list = ', '.join('"{0}"'.format(c) for c in columns)

        sqls = [
            'DROP TABLE IF EXISTS "{0}"'.format(tmp),
            new_ddl,
            'INSERT INTO "{0}" ({1}) SELECT {1} FROM "{2}"'.format(
                tmp, col_list, table),
            'DROP TABLE "{0}"'.format(table),
            'ALTER TABLE "{0}" RENAME TO "{1}"'.format(tmp, table),
        ]
        sqls.extend(indexes)
        sqls.extend(triggers)
        return sqls

    # -- 冗余表级 UNIQUE 清理 ---------------------------------------------
    def strip_redundant_inline_uniques(self, migrator, sorted_objects,
                                       dry_run: bool = False) -> None:
        """移除与显式唯一索引列等价的表级 UNIQUE 约束（SQLite 重建表）。"""
        raw = getattr(migrator.ds, '_connection', None)
        if raw is None:
            return
        for obj in sorted_objects:
            if obj.object_type != ObjectType.ENTITY or not obj.table_name:
                continue
            table = obj.table_name
            row = raw.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
                (table,)).fetchone()
            if not row or not row[0]:
                continue
            ddl = row[0]
            start = ddl.find('(')
            end = ddl.rfind(')')
            if start < 0 or end <= start:
                continue
            parts = split_quoted_top_level(ddl[start + 1:end])
            explicit = {}
            info_rows = raw.execute('PRAGMA index_list("{0}")'.format(table)).fetchall()
            for ir in info_rows:
                idx_name, unique, origin = ir[1], int(ir[2] or 0), ir[3]
                if not unique or origin != 'c' or len(ir) > 4 and int(ir[4] or 0):
                    continue
                cols = tuple(
                    (r[2] if isinstance(r, tuple) else r['name']) or ''
                    for r in raw.execute('PRAGMA index_info("{0}")'.format(idx_name)).fetchall())
                explicit[cols] = idx_name
            # YAML 索引会在后续 index 循环创建；用其列集合识别待清理的冗余行内唯一键。
            expected_unique = {}
            for idx_sql in migrator.generator.generate_create_index(obj):
                uniq, idx_cols, partial = expected_index_sig(idx_sql)
                if uniq and not partial:
                    m_name = re.search(
                        r'INDEX\s+(?:IF\s+NOT\s+EXISTS\s+)?(\w+)', idx_sql, re.IGNORECASE)
                    expected_unique[tuple(idx_cols)] = (
                        m_name.group(1) if m_name else 'yaml_unique_index')
            if not explicit and not expected_unique:
                continue
            kept = []
            removed = []
            for part in parts:
                m = re.match(
                    r'^(?:CONSTRAINT\s+"?[^"\s]+"?\s+)?UNIQUE\s*\((.+)\)$',
                    part, re.IGNORECASE | re.S)
                if m:
                    cols = tuple(
                        c.strip().strip('"').strip('`').strip('[]')
                        for c in split_quoted_top_level(m.group(1)))
                    if cols in explicit or cols in expected_unique:
                        idx_name = explicit.get(cols) or expected_unique.get(cols)
                        removed.append((cols, idx_name))
                        continue
                kept.append(part)
            if not removed:
                continue
            for cols, idx_name in removed:
                print('[STRIP-UNIQUE] {0}: 移除冗余表级 UNIQUE({1})（唯一索引 {2}）'.format(
                    table, ', '.join(cols), idx_name))
            if dry_run:
                continue
            new_ddl = ddl[:start + 1] + '\n    ' + ',\n    '.join(kept) + '\n)'
            tmp = table + '__strip_unique_tmp'
            triggers = raw.execute(
                "SELECT sql FROM sqlite_master WHERE type='trigger' AND tbl_name=? AND sql IS NOT NULL",
                (table,)).fetchall()
            index_sqls = [r[0] for r in raw.execute(
                "SELECT sql FROM sqlite_master WHERE type='index' AND tbl_name=? "
                "AND sql IS NOT NULL", (table,)).fetchall()]
            cols_info = raw.execute('PRAGMA table_info("{0}")'.format(table)).fetchall()
            col_names = [ci[1] for ci in cols_info]
            raw.commit()
            raw.execute('PRAGMA foreign_keys = OFF')
            raw.execute('PRAGMA legacy_alter_table = ON')
            try:
                raw.execute('DROP TABLE IF EXISTS "{0}"'.format(tmp))
                tmp_ddl = new_ddl.replace(
                    'CREATE TABLE "{0}"'.format(table),
                    'CREATE TABLE "{0}"'.format(tmp)).replace(
                    'CREATE TABLE {0}'.format(table),
                    'CREATE TABLE "{0}"'.format(tmp))
                raw.execute(tmp_ddl)
                col_list = ', '.join('"{0}"'.format(c) for c in col_names)
                raw.execute(
                    'INSERT INTO "{0}" ({1}) SELECT {1} FROM "{2}"'.format(
                        tmp, col_list, table))
                raw.execute('DROP TABLE "{0}"'.format(table))
                raw.execute(
                    'ALTER TABLE "{0}" RENAME TO "{1}"'.format(tmp, table))
                for idx_sql in index_sqls:
                    if idx_sql:
                        try:
                            raw.execute(idx_sql)
                        except Exception as e:
                            logger.warning(
                                '[SchemaMigrator] STRIP-UNIQUE index restore failed: %s | SQL: %s',
                                e, idx_sql)
                for tr in triggers:
                    if tr[0]:
                        raw.execute(tr[0])
                raw.commit()
            finally:
                raw.execute('PRAGMA legacy_alter_table = OFF')
                raw.execute('PRAGMA foreign_keys = ON')

    # -- 索引对齐 / 清理 --------------------------------------------------
    def reconcile_expected_indexes(self, migrator, obj, expected_map,
                                   dry_run: bool = False) -> None:
        cursor = migrator.ds.execute(
            "SELECT name, sql FROM sqlite_master WHERE type='index' AND tbl_name=? AND sql IS NOT NULL",
            (obj.table_name,))
        rows = cursor.fetchall() if cursor else []
        for row in rows:
            idx_name = row[0] if isinstance(row, tuple) else row['name']
            if idx_name not in expected_map:
                continue
            exp_sql = expected_map[idx_name]
            exp_uniq, exp_cols, exp_partial = expected_index_sig(exp_sql)
            info_cursor = migrator.ds.execute('PRAGMA index_list("{0}")'.format(obj.table_name))
            actual = None
            for ir in (info_cursor.fetchall() if info_cursor else []):
                if ir[1] == idx_name:
                    actual = (int(ir[2]), ir[4] if len(ir) > 4 else 0)
                    break
            if actual is None:
                continue
            act_cols = [r[2] if isinstance(r, tuple) else r['name']
                        for r in (migrator.ds.execute('PRAGMA index_info("{0}")'.format(idx_name)).fetchall() or [])]
            if (actual[0], act_cols, int(actual[1])) == (exp_uniq, exp_cols, exp_partial):
                continue
            print('[REINDEX] {0}.{1}: 对齐 YAML 索引定义'.format(obj.table_name, idx_name))
            if dry_run:
                continue
            try:
                migrator.ds.execute('DROP INDEX IF EXISTS "{0}"'.format(idx_name))
                migrator.ds.execute(exp_sql)
                migrator.ds.commit()
            except Exception as e:
                logger.warning('[SchemaMigrator] REINDEX failed: %s | SQL: %s', e, exp_sql)

    def cleanup_stale_indexes(self, migrator, sorted_objects,
                              dry_run: bool = False) -> None:
        """删除基于过时 metadata 创建的 UNIQUE 索引（SQLite 分支）。"""
        for obj in sorted_objects:
            expected_indexes = migrator.generator.generate_create_index(obj)
            expected_names = set()
            expected_map = {}
            for sql in expected_indexes:
                m = re.search(r'INDEX\s+(?:IF\s+NOT\s+EXISTS\s+)?(\w+)', sql, re.IGNORECASE)
                if m:
                    expected_names.add(m.group(1))
                    expected_map[m.group(1)] = sql
            self.reconcile_expected_indexes(migrator, obj, expected_map, dry_run)

            try:
                cursor = migrator.ds.execute(
                    "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name=?",
                    (obj.table_name,)
                )
                actual_rows = cursor.fetchall() if cursor else []
                for row in actual_rows:
                    idx_name = row[0] if isinstance(row, tuple) else row['name']
                    if idx_name.startswith('uidx_') and idx_name not in expected_names:
                        drop_sql = f"DROP INDEX IF EXISTS {idx_name}"
                        print(f"[CLEANUP] Dropping stale UNIQUE index: {idx_name} on {obj.table_name}")
                        if not dry_run:
                            try:
                                migrator.ds.execute(drop_sql)
                                migrator.ds.commit()
                            except Exception as e:
                                print(f"[CLEANUP] Failed to drop {idx_name}: {e}")
            except Exception as e:
                print(f"[CLEANUP] Error processing {obj.table_name}: {e}")


def create_provider() -> SqliteDDLProvider:
    """profile provider 工厂（meta.core.schema_ddl.sqlite:create_provider）。"""
    return SqliteDDLProvider()
