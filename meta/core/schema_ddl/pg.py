# -*- coding: utf-8 -*-
"""PostgreSQL DDL provider（Phase 1.6 WP5）。

依据: docs/specs/spec-tenant-pg-rls-2026-12-16/spec.md WP5.1/WP5.2

职责:
- 承载 PG 专有的 DDL 差异：类型映射、列约束/默认值、租户列 GUC 默认值、
  视图（OR REPLACE + security_invoker + 表达式改写）、索引表达式/部分条件、
  GIN 全文索引、整库基线生成（延迟外键/视图拓扑）、类型家族比较、过时索引清理。

边界:
- 本模块是唯一允许 import ``meta.core.pg_rls`` 的 schema_ddl 子模块。
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from meta.core.models import FieldType, MetaField, MetaObject, ObjectType
from meta.core.pg_rls import GUC_TENANT_ID
from meta.core.pg_dialect_compat import ddl as _compat_ddl
from meta.core.pg_dialect_compat.types import (
    BOOL_FALSE_LITERALS,
    BOOL_TRUE_LITERALS,
)
from meta.core.schema_ddl import (
    PG_TYPE_MAPPING,
    SchemaDDLProvider,
)

__all__ = [
    'PgDDLProvider',
    'create_provider',
]


def _pg_type_family(sql_type: str) -> str:
    """PG 类型家族（用于跨声明/内省类型等价判定，忽略长度/精度）。"""
    t = (sql_type or "").upper()
    if any(k in t for k in ("INT", "DOUBLE", "FLOAT", "NUMERIC", "REAL")):
        return "num"
    if any(k in t for k in ("CHAR", "TEXT")):
        return "str"
    if "TIMESTAMP" in t or t == "DATE":
        return "time"
    if "BOOL" in t:
        return "bool"
    if "JSON" in t:
        return "json"
    return t


class PgDDLProvider(SchemaDDLProvider):
    """PostgreSQL 方言 provider。"""

    backend = 'pg'

    # -- 类型 / 列 -------------------------------------------------------
    def type_mapping(self) -> Dict[Any, str]:
        return PG_TYPE_MAPPING

    def check_literal(self, field: MetaField, value: str) -> str:
        if field.field_type == FieldType.BOOLEAN:
            text = str(value).strip().lower()
            if text in BOOL_TRUE_LITERALS:
                return "TRUE"
            if text in BOOL_FALSE_LITERALS:
                return "FALSE"
        return "'{0}'".format(str(value).replace("'", "''"))

    def identity_clause(self, field: MetaField) -> str:
        if field.field_type == FieldType.INTEGER:
            return _compat_ddl.identity_clause(
                _compat_ddl.PRODUCTION.identity_mode)
        return "PRIMARY KEY"

    def default_clause(self, field: MetaField) -> Optional[str]:
        if field.field_type == FieldType.BOOLEAN:
            # YAML 里布尔默认值可能是 True / "1" / 1，PG BOOLEAN 列不接受整数默认值
            raw = str(field.default).strip().lower()
            is_true = field.default is True or raw in BOOL_TRUE_LITERALS
            return "DEFAULT {0}".format("TRUE" if is_true else "FALSE")
        if isinstance(field.default, bool):
            return "DEFAULT {0}".format("TRUE" if field.default else "FALSE")
        if isinstance(field.default, str):
            return "DEFAULT '{0}'".format(field.default.replace("'", "''"))
        return "DEFAULT {0}".format(field.default)

    def tenant_column_definition(self) -> str:
        return "tenant_id INTEGER NOT NULL DEFAULT (current_setting('{0}')::int)".format(
            GUC_TENANT_ID
        )

    def uid_column_definition(self) -> str:
        return "uid VARCHAR(40)"

    def audit_updated_at_definition(self) -> str:
        return "updated_at TIMESTAMPTZ"

    # -- 视图 ------------------------------------------------------------
    def view_head(self, table_name: str) -> str:
        return "CREATE OR REPLACE VIEW {0} WITH (security_invoker = true) AS".format(
            table_name
        )

    def rewrite_view_sql(self, meta_object: MetaObject, sql: str) -> str:
        """PG 视图 SQL 适配：布尔 COALESCE 字面量 + SQLite datetime() 调用。"""
        bool_columns = {
            f.db_column for f in meta_object.fields
            if getattr(f, "field_type", None) == FieldType.BOOLEAN and f.db_column
        }
        return _compat_ddl.rewrite_view_body(sql, bool_columns)

    @staticmethod
    def _rewrite_sqlite_negative_substr(sql: str) -> str:
        """PG ``substr(text, -N)`` 语义与 SQLite 不同；改写为 ``RIGHT(text, N)``。"""
        return _compat_ddl.rewrite_negative_substr(sql)

    # -- 索引 ------------------------------------------------------------
    def tenant_leading_applies(self, is_unique: bool) -> bool:
        # [PG Phase 1] PG dialect 下租户表所有索引以 tenant_id 为前导列（spec §3.6）
        return True

    def index_column_expression(self, meta_object: MetaObject, expr: str) -> str:
        """PG 索引表达式修正：TIMESTAMPTZ 列不能用 `COALESCE(col, '')` 折叠 NULL。"""
        timestamp_columns = {
            f.db_column for f in meta_object.fields
            if getattr(f, "field_type", None) == FieldType.DATETIME and f.db_column
        }
        return _compat_ddl.rewrite_index_column_expression(expr, timestamp_columns)

    def partial_condition(self, meta_object: MetaObject, condition: str) -> str:
        """PG 布尔列不接受 `col = 1/0`（YAML 条件仍是 SQLite 写法），改写成 TRUE/FALSE。"""
        bool_columns = {
            f.db_column for f in meta_object.fields
            if getattr(f, "field_type", None) == FieldType.BOOLEAN and f.db_column
        }
        return _compat_ddl.rewrite_partial_condition(condition, bool_columns)

    def fts_index_sql(self, meta_object: MetaObject, columns: List[str]) -> List[str]:
        tsvector = " || ' ' || ".join(
            "coalesce({0}::text, '')".format(col) for col in columns
        )
        return [
            "CREATE INDEX IF NOT EXISTS idx_{0}_fts ON {0} USING GIN "
            "(to_tsvector('simple', {1}))".format(meta_object.table_name, tsvector)
        ]

    # -- 整库生成 --------------------------------------------------------
    def generate_full_schema(self, generator, sorted_objects: List[MetaObject]) -> str:
        """PostgreSQL 基线：无 FK 建表 → 后置 ALTER ADD FK → 索引 → 视图。

        PG 的 CREATE TABLE 会立即校验被引用表存在，且 FK 环无法按任一顺序内联；
        因此把全部 FOREIGN KEY 后置为 ALTER TABLE ADD，保证单文件逐句可执行。
        """
        statements = []
        deferred_fks = []

        def _comment(text):
            # 描述文本可能多行，必须逐行加 '--' 否则会变成可执行垃圾 SQL
            for line in str(text).splitlines() or [""]:
                statements.append("-- " + line)

        def _emit(comment, sql):
            _comment(comment)
            statements.append(sql.rstrip().rstrip(";") + ";")
            statements.append("")

        tables = [o for o in sorted_objects if o.object_type != ObjectType.VIEW]
        views = [o for o in sorted_objects if o.object_type == ObjectType.VIEW]

        pg_column_types = {}

        for obj in tables:
            sql = generator.generate_create_table(obj)
            if not sql:
                continue
            kept_lines = []
            cols = {}
            for line in sql.split("\n"):
                stripped = line.strip().rstrip(",")
                if stripped.startswith("FOREIGN KEY "):
                    deferred_fks.append((obj.table_name, stripped))
                else:
                    kept_lines.append(line)
                    cm = re.match(r"^([A-Za-z_]\w*)\s+([A-Za-z]+(?:\s+[A-Za-z]+)?)", stripped)
                    if cm and not stripped.startswith(
                        ("UNIQUE", "PRIMARY", "CHECK", "CONSTRAINT", "CREATE", ")")
                    ):
                        cols[cm.group(1)] = cm.group(2)
            pg_column_types[obj.table_name] = cols
            table_sql = re.sub(r",\s*\n\)\s*$", "\n)", "\n".join(kept_lines).rstrip())
            _emit("{0}: {1}".format(obj.name, obj.description), table_sql)

        if deferred_fks:
            statements.append("-- Deferred foreign keys (referenced tables are created first)")
            fk_re = re.compile(
                r"^FOREIGN KEY \((\w+)\) REFERENCES (\w+)\((\w+)\)$"
            )
            for table_name, fk_def in deferred_fks:
                fm = fk_re.match(fk_def)
                if fm:
                    col, ref_table, ref_col = fm.groups()
                    src_type = pg_column_types.get(table_name, {}).get(col)
                    dst_type = pg_column_types.get(ref_table, {}).get(ref_col)
                    if ref_table not in pg_column_types or dst_type is None:
                        _comment(
                            "SKIPPED FK {0}.{1} -> {2}.{3} (referenced table/column absent)"
                            .format(table_name, col, ref_table, ref_col)
                        )
                        continue
                    if src_type and _pg_type_family(src_type) != _pg_type_family(dst_type):
                        _comment(
                            "SKIPPED FK {0}.{1} ({2}) -> {3}.{4} ({5}) (type mismatch)"
                            .format(table_name, col, src_type, ref_table, ref_col, dst_type)
                        )
                        continue
                statements.append("ALTER TABLE {0} ADD {1};".format(table_name, fk_def))
            statements.append("")

        for obj in tables:
            indexes = generator.generate_create_index(obj)
            if indexes:
                _comment("Indexes for {0}".format(obj.name))
                statements.extend(s.rstrip().rstrip(";") + ";" for s in indexes)
                statements.append("")

        # 视角：PG 建视图要求被引用表/视图已存在，需按依赖拓扑排序；
        # 引用关系缺失（SQLite 允许悬空视图，PG 不允许）的视图跳过并注明。
        view_sqls = {}
        for obj in views:
            sql = generator.generate_create_table(obj)
            if sql:
                view_sqls[obj.table_name] = (obj, sql)

        known_tables = set(pg_column_types)
        known_views = set(view_sqls)
        ref_re = re.compile(r"\b(?:FROM|JOIN)\s+([A-Za-z_]\w*)", re.I)
        sql_keywords = {"select", "lateral", "only", "as"}
        view_deps, missing_refs = {}, {}
        for name, (_, sql) in view_sqls.items():
            refs = {r for r in ref_re.findall(sql) if r.lower() not in sql_keywords}
            view_deps[name] = sorted(r for r in refs if r in known_views and r != name)
            missing_refs[name] = sorted(
                r for r in refs if r not in known_tables and r not in known_views
            )

        valid = [n for n in view_sqls if not missing_refs[n]]
        skipped_views = {}
        for name, misses in missing_refs.items():
            if misses:
                skipped_views[name] = misses
        changed = True
        while changed:
            changed = False
            for name in list(valid):
                bad = [d for d in view_deps[name] if d not in valid]
                if bad:
                    valid.remove(name)
                    skipped_views[name] = bad
                    changed = True

        ordered_views = []
        visiting, visited = set(), set()

        def _visit(name):
            if name in visited or name in visiting:
                return
            visiting.add(name)
            for dep in view_deps[name]:
                if dep in valid:
                    _visit(dep)
            visiting.discard(name)
            visited.add(name)
            ordered_views.append(name)

        for name in sorted(valid):
            _visit(name)

        for name in sorted(skipped_views):
            _comment("SKIPPED VIEW {0} (missing: {1})".format(
                name, ", ".join(skipped_views[name])))
        for name in ordered_views:
            obj, sql = view_sqls[name]
            _emit("{0}: {1}".format(obj.name, obj.description), sql)

        return "\n".join(statements)

    # -- 比较 ------------------------------------------------------------
    def comparison_type(self, field: MetaField) -> str:
        return PG_TYPE_MAPPING.get(field.field_type, "TEXT")

    def types_equivalent(self, declared: str, actual: str) -> bool:
        return _pg_type_family(declared) == _pg_type_family(actual)

    # -- 清理过时索引（PG 分支） ------------------------------------------
    def cleanup_stale_indexes(self, migrator, sorted_objects,
                              dry_run: bool = False) -> None:
        """删除基于过时 metadata 创建的 UNIQUE 索引（PG 分支）。"""
        try:
            cur = migrator.ds.execute(
                "SELECT tablename, indexname FROM pg_indexes "
                "WHERE schemaname = current_schema()"
            )
            actual_by_table = {}
            for row in (cur.fetchall() if cur else []):
                actual_by_table.setdefault(row[0], []).append(row[1])
        except Exception as e:
            print(f"[CLEANUP] PG index metadata query failed: {e}")
            return
        for obj in sorted_objects:
            expected_names = set()
            for sql in migrator.generator.generate_create_index(obj):
                m = re.search(r'INDEX\s+(?:IF\s+NOT\s+EXISTS\s+)?(\w+)', sql, re.IGNORECASE)
                if m:
                    expected_names.add(m.group(1))
            for idx_name in actual_by_table.get(obj.table_name, []):
                if idx_name.startswith('uidx_') and idx_name not in expected_names:
                    if not dry_run:
                        try:
                            migrator.ds.execute(f"DROP INDEX IF EXISTS {idx_name}")
                            migrator.ds.commit()
                        except Exception as e:
                            print(f"[CLEANUP] Failed to drop {idx_name}: {e}")


def create_provider() -> PgDDLProvider:
    """profile provider 工厂（meta.core.schema_ddl.pg:create_provider）。"""
    return PgDDLProvider()
