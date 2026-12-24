# -*- coding: utf-8 -*-
"""
Schema 生成器 - 从元数据对象生成数据库 Schema

支持：
- 从 MetaObject 生成 CREATE TABLE 语句
- 从 MetaField 生成列定义
- 从 MetaRelation 生成外键约束
- 生成索引创建语句
- Schema 差异比较和增量更新
- 多数据源支持（通过 DataSource 抽象）
"""

import logging
import re
import sqlite3
from pathlib import Path

logger = logging.getLogger(__name__)

from typing import Any, List, Dict, Tuple, Optional
from meta.core.models import (
    MetaObject, MetaField, MetaRelation, FieldType, RelationType,
    ObjectType, FieldStorage, ViewConfig, IndexType, IndexSource, MetaIndex,
    registry,
)
from meta.core.datasource import DataSource, DataSourceType, get_data_source
from meta.core.pg_rls import GUC_TENANT_ID
from meta.core.sql_adapters import SQLDataSource
from meta.core.tenancy import (
    DEFAULT_TENANT_ID,
    EXEMPT_TABLES,
    PLATFORM_TABLES,
    TENANT_SCOPED_TABLES,
)


# [E2 2026-11-11] STRING 缺省长度；CHECK 只渲染小枚举（大枚举走值帮助）
DEFAULT_STRING_LENGTH = 200
MAX_ENUM_CHECK_VALUES = 60


def _service_layer_unique_tables() -> set:
    """[I3] MDL-06 服务层唯一性例外表（业务键唯一性由服务层校验，DDL 不建唯一索引）。"""
    try:
        from meta.masterdata.lint_rules.declarations import MDL06_EXCEPTIONS
    except Exception:
        return set()
    return set(MDL06_EXCEPTIONS)


def is_write_anchor(meta_object: MetaObject) -> bool:
    """写锚对象：is_view 且语义类别以 ``_anchor`` 结尾。

    [阶段二 M2/M3 2026-11-19] 写锚的 table_name 指向其它对象负责的物理表
    （deliveries / delivery_lines），自身不能生成建表 DDL，否则同一张表会被
    多个写锚重复 CREATE TABLE。
    """
    if not getattr(meta_object, "is_view", False):
        return False
    semantics = getattr(meta_object, "semantics", None)
    category = str(getattr(semantics, "category", "") or "")
    return category.strip().endswith("_anchor")


def resolve_tenancy(meta_object) -> str:
    """解析对象租户归属：显式 `tenancy` > tenancy.py 分类 > semantics.category 推断。

    返回 `tenant` / `platform` / `exempt` 三值之一。
    """
    explicit = (getattr(meta_object, "tenancy", "") or "").strip().lower()
    if explicit in ("tenant", "platform", "exempt"):
        return explicit
    table = getattr(meta_object, "table_name", "") or ""
    if table in TENANT_SCOPED_TABLES:
        return "tenant"
    if table in EXEMPT_TABLES:
        return "exempt"
    if table in PLATFORM_TABLES:
        return "platform"
    category = getattr(getattr(meta_object, "semantics", None), "category", "") or ""
    return "tenant" if category.startswith("business") else "platform"


# [uid S1 2026-11-21] 跨实例身份列：S1 只增列，先可空（存量表需 ADD COLUMN →
# 回填 → 重建 NOT NULL，见 spec §13 S1 步骤 5），唯一性由 ux_<table>_uid 保证。
UID_COLUMN_DEFINITION = "uid TEXT(40)"


def resolve_system_fields(meta_object) -> List[str]:
    """系统身份字段列定义：仅「单据头 + 主数据」返回 ``uid`` 列。

    覆盖范围见 :mod:`meta.core.uid_scope`（v1.2 收紧：行、配置、关系、
    平台对象不参与跨实例身份，但仍保留租户隔离列 ``tenant_id``）。
    """
    from meta.core.uid_scope import needs_uid

    if not needs_uid(meta_object):
        return []
    return [UID_COLUMN_DEFINITION]


def _field_max_length(field: MetaField) -> int:
    """字段长度：semantics.max_length 优先，其次顶层 max_length，缺省 200。"""
    return (getattr(field.semantics, 'max_length', None)
            or getattr(field, 'max_length', None)
            or DEFAULT_STRING_LENGTH)


_BOOL_TRUE_LITERALS = {"true", "1", "yes", "on", "y", "t"}
_BOOL_FALSE_LITERALS = {"false", "0", "no", "off", "n", "f"}


def _boolean_check_literal(value) -> str:
    """BOOLEAN 枚举值 → '1'/'0'。

    SQLite 中布尔列实际写入的是 0/1；若把 YAML 里的 true/false 直接渲染成
    'True'/'False'，CHECK 会拦住所有正常写入（enum_values.is_active 存量 336 行
    就是 0/1）。
    """
    if isinstance(value, bool):
        return "1" if value else "0"
    text = str(value).strip().lower()
    if text in _BOOL_TRUE_LITERALS:
        return "1"
    if text in _BOOL_FALSE_LITERALS:
        return "0"
    return str(value)


def enum_check_values(field: MetaField) -> List[str]:
    """枚举列的候选值（按声明顺序去重；BOOLEAN 归一为 1/0）。"""
    enum_values = getattr(field, "enum_values", None) or []
    values = []
    for item in enum_values:
        value = item.get("value") if isinstance(item, dict) else item
        if value is None:
            continue
        text = (_boolean_check_literal(value)
                if field.field_type == FieldType.BOOLEAN else str(value))
        if text not in values:
            values.append(text)
    return values


# 运行时内部状态（审计成败 / 账号冻结）由业务代码写入，不受 YAML 枚举约束；
# 若自动生成 CHECK，会拦截 success/failure/denied 等合法写入，故豁免。
# [CD-3 2026-12-19] 运行期/Migration 拥有 DDL 的表：元数据声明进 meta/schemas
# （供规则目录/审计/字段契约派生），但 schema 基线不预建表——由迁移链按序建表
# 并在末尾迁移重建到 YAML 终态，避免旧迁移的 ON CONFLICT(rule_id) 与租户覆盖键冲突。
# [CD-4 2026-12-19] package_deployments 账本表同理：DDL 由 v624 迁移拥有（含索引），
# 避免运行期账本表提前进入 schema 基线快照。
RUNTIME_MANAGED_TABLES = frozenset({
    'doc_flow_rule',
    # [L25 S3 2026-12-22] doc_flow_lookup 含复合主键 (tenant_id, lookup_code,
    # source_value)，DDL 由 v672 迁移 + doc_flow_lookup_store 兜底拥有
    'doc_flow_lookup',
    # [L25 S4 2026-12-22] doc_flow_rule_revision 版本表 DDL 归 v673 迁移拥有
    'doc_flow_rule_revision',
    'package_deployments', 'seed_deployments',
    'extension_package_installations', 'feature_flag_overrides',
    # [治理控制面 PR-1.1 2026-12-20] 变更/审批/策略决策表 DDL 归 v633/v634 迁移拥有
    # （物理表名加 governance_ 前缀，避免与既有变更申请表 change_requests 冲突）
    'governance_change_requests', 'governance_change_request_targets',
    'governance_approval_requests', 'governance_approval_decisions',
    'governance_policy_decisions',
    # [治理控制面 PR-1.3 2026-12-20] 舰队发布表 DDL 归 v637；定向 flag 规则表归 v640
    'rollout_plans', 'rollout_steps', 'feature_flag_targeting_rules',
    'package_registry_artifacts',
    'agent_principals', 'agent_runs', 'agent_tool_invocations',
    # [L23 B 2026-12-21] 执行引用索引表/种子批次内容源 DDL 归 v671（runtime-managed）
    'governance_execution_refs', 'seed_manifest_batches',
})

CHECK_EXEMPT_COLUMNS = {
    ("users", "status"),
    ("audit_logs", "status"),
    # 审计日志的分类字段由调用方自由写入：object_type 覆盖 54 张表名，
    # log_level 含 WARN 等内部级别，action / log_category 同理无法穷举。
    ("audit_logs", "action"),
    ("audit_logs", "log_category"),
    ("audit_logs", "log_level"),
    ("audit_logs", "object_type"),
}


def allowed_check_values(table_name: Optional[str], field: MetaField) -> List[str]:
    """该列允许生成的 CHECK 候选值（豁免列返回空 → 不生成 CHECK）。"""
    if table_name and (table_name, field.db_column) in CHECK_EXEMPT_COLUMNS:
        return []
    return enum_check_values(field)


# ==================== DDL 比对 / CHECK 补齐 ====================

_CREATE_TABLE_RE = re.compile(
    r"CREATE\s+TABLE(?:\s+IF\s+NOT\s+EXISTS)?\s+[\"'`\[]?([A-Za-z_][\w]*)[\"'`\]]?",
    re.IGNORECASE)
_COLUMN_CHECK_RE = re.compile(
    r"CHECK\s*\(\s*\"?([A-Za-z_]\w*)\"?\s+IN\s*\(([^)]*)\)\s*\)", re.IGNORECASE)
_NON_COLUMN_PREFIXES = ("PRIMARY KEY", "UNIQUE", "FOREIGN KEY", "CONSTRAINT", "CHECK")


def normalize_sql_type(raw: Optional[str]) -> str:
    """类型归一化：去空白 + 大写，便于跨 DDL 风格比较。"""
    if not raw:
        return ""
    return re.sub(r"\s+", "", str(raw).upper())


def sqlite_type_affinity(raw: Optional[str]) -> str:
    """SQLite 类型亲和性（忽略声明长度 / 精度）。

    SQLite 的 `VARCHAR(n)` 不强制长度，存储与比较只取决于亲和性；
    因此 DDL 漂移按亲和性判定「真实类型变化」，纯长度/精度差异不算漂移。
    规则顺序与 SQLite 官方文档一致：INT → CHAR/CLOB/TEXT → BLOB →
    REAL/FLOA/DOUB → NUMERIC。
    """
    text = normalize_sql_type(raw)
    if not text:
        return "BLOB"
    if "INT" in text:
        return "INTEGER"
    if "CHAR" in text or "CLOB" in text or "TEXT" in text:
        return "TEXT"
    if "BLOB" in text:
        return "BLOB"
    if "REAL" in text or "FLOA" in text or "DOUB" in text:
        return "REAL"
    return "NUMERIC"


def iter_create_table_blocks(text: str):
    """依次产出 (表名, 括号内 body)，支持嵌套括号（CHECK IN (...)）。"""
    position = 0
    while True:
        match = _CREATE_TABLE_RE.search(text, position)
        if not match:
            return
        start = text.find("(", match.end())
        if start < 0:
            return
        depth, index = 0, start
        while index < len(text):
            char = text[index]
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0:
                    break
            index += 1
        yield match.group(1), text[start + 1:index]
        position = index + 1


def split_top_level(text: str) -> List[str]:
    """按顶层逗号切分（括号内的逗号不切）。"""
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


def parse_column_definition(definition: str) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
    """解析单条列定义 → (列名, {type, check})；表级约束返回 (None, None)。"""
    line = definition.strip()
    if not line:
        return None, None
    upper = line.upper()
    for prefix in _NON_COLUMN_PREFIXES:
        # 词边界判定：`check_digit VARCHAR(2)` 是普通列，不是表级 CHECK 约束。
        if upper == prefix or upper.startswith(prefix + " "):
            return None, None
    tokens = line.split()
    if len(tokens) < 2:
        return None, None
    name = tokens[0].strip('"`[]')
    col_type = tokens[1]
    if len(tokens) > 2 and tokens[2].startswith("("):
        col_type = col_type + tokens[2]
    checks = {}
    for match in _COLUMN_CHECK_RE.finditer(line):
        column = match.group(1).strip('"`[]')
        checks[column] = [item.strip().strip("'\"") for item in match.group(2).split(",")]
    return name, {"type": normalize_sql_type(col_type), "check": checks.get(name)}


def parse_schema_text(text: str) -> Dict[str, Dict[str, Any]]:
    """解析 DDL 文本 → {表名: {columns: {列名: {type, check}}}}。"""
    schema = {}
    for table, body in iter_create_table_blocks(text):
        columns = {}
        for definition in split_top_level(body):
            name, info = parse_column_definition(definition)
            if name:
                columns[name] = info
        schema[table] = {"columns": columns}
    return schema


_TRAILING_KEYWORDS = {
    "NOT", "NULL", "PRIMARY", "KEY", "UNIQUE", "DEFAULT", "CHECK",
    "REFERENCES", "COLLATE", "GENERATED", "CONSTRAINT", "AUTOINCREMENT",
}


def _replace_column_type(definition: str, column: str, target_type: str) -> str:
    """替换单条列定义的类型片段，保留其后所有约束。

    列名支持裸名 / 双引号 / 反引号 / 方括号；类型片段取「列名之后、
    第一个约束关键字之前」的部分（可含 `(n,m)`）。
    """
    match = re.match(
        r'^\s*("[^"]+"|`[^`]+`|\[[^\]]+\]|[A-Za-z_]\w*)(\s+)(.*)$',
        definition, re.DOTALL)
    if not match:
        return definition
    if match.group(1).strip('"`[]') != column:
        return definition
    tokens = match.group(3).split()
    cut = len(tokens)
    for index, token in enumerate(tokens):
        if token.upper().strip(",") in _TRAILING_KEYWORDS:
            cut = index
            break
    if cut == 0:
        return definition
    return "{0}\t{1}".format(
        match.group(1), " ".join([target_type] + tokens[cut:]))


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


class SchemaGenerator:
    """Schema 生成器"""
    
    TYPE_MAPPING = {
        FieldType.STRING: "VARCHAR(200)",
        FieldType.INTEGER: "INTEGER",
        FieldType.FLOAT: "REAL",
        FieldType.BOOLEAN: "INTEGER",
        FieldType.DATETIME: "DATETIME",
        FieldType.TEXT: "TEXT",
        FieldType.JSON: "TEXT",
    }

    PG_TYPE_MAPPING = {
        FieldType.STRING: "VARCHAR(200)",
        FieldType.INTEGER: "INTEGER",
        FieldType.FLOAT: "DOUBLE PRECISION",
        FieldType.BOOLEAN: "BOOLEAN",
        FieldType.DATETIME: "TIMESTAMPTZ",
        FieldType.TEXT: "TEXT",
        FieldType.JSON: "JSONB",
    }
    
    def __init__(self, dialect: str = "sqlite"):
        self.dialect = dialect
        self.is_postgres = str(dialect).lower() in ("postgresql", "pg")

    def _sql_type(self, field: MetaField) -> str:
        """列类型：STRING 按声明长度渲染（其余沿用静态映射）。"""
        if field.field_type == FieldType.STRING:
            return "VARCHAR({0})".format(_field_max_length(field))
        mapping = self.PG_TYPE_MAPPING if self.is_postgres else self.TYPE_MAPPING
        return mapping.get(field.field_type, "TEXT")

    def _sql_check(self, field: MetaField,
                   table_name: Optional[str] = None) -> Optional[str]:
        """列级 CHECK：enum_values 非空且 <=50 时渲染 `CHECK (col IN (...))`。

        本轮只对 SQLite 生效（MySQL/PG 的 CHECK 语法差异留待后续）。
        """
        if self.dialect != "sqlite":
            return None
        values = allowed_check_values(table_name, field)
        if not values or len(values) > MAX_ENUM_CHECK_VALUES:
            return None
        quoted = ", ".join("'{0}'".format(v.replace("'", "''")) for v in values)
        return "CHECK ({0} IN ({1}))".format(field.db_column, quoted)
    
    def generate_create_table(self, meta_object: MetaObject) -> str:
        """生成 CREATE TABLE 或 CREATE VIEW 语句"""
        if meta_object.object_type == ObjectType.VIRTUAL:
            return ""

        # 写锚不生成 DDL：物理表结构由被锚定对象自身的 schema 负责。
        if is_write_anchor(meta_object):
            return ""
        if meta_object.table_name in RUNTIME_MANAGED_TABLES:
            return ""

        if not meta_object.table_name:
            return ""
        
        if meta_object.object_type == ObjectType.VIEW:
            return self._generate_create_view(meta_object)
        
        columns = []
        foreign_keys = []
        seen_db_columns = set()
        tenant_scope = resolve_tenancy(meta_object) == "tenant"
        tenant_unique_columns = []

        for field in meta_object.get_persistent_fields():
            if field.db_column in seen_db_columns:
                continue
            seen_db_columns.add(field.db_column)
            col_def = self._generate_column_definition(
                field, meta_object.table_name, tenant_scoped=tenant_scope
            )
            columns.append(col_def)
            # [T7.6] 租户表唯一列改为复合约束（tenant_id + 原列），避免跨租户冲突
            if tenant_scope and field.unique and field.id != "id" and field.db_column != "tenant_id":
                tenant_unique_columns.append(field.db_column)

        # [租户 P1 2026-11-17] tenant 表统一追加行级隔离列（与 v286 ALTER 列序一致）
        if tenant_scope and "tenant_id" not in seen_db_columns:
            if self.is_postgres:
                columns.append(
                    "tenant_id INTEGER NOT NULL DEFAULT (current_setting('{0}')::int)".format(
                        GUC_TENANT_ID
                    )
                )
            else:
                columns.append(
                    "tenant_id INTEGER NOT NULL DEFAULT {0}".format(DEFAULT_TENANT_ID)
                )

        # [uid S1 2026-11-21] 系统身份列紧邻 tenant_id 追加；platform/exempt 不生成。
        # 已有同名列（YAML 显式声明）时跳过，避免重复列。
        if tenant_scope:
            for column_def in resolve_system_fields(meta_object):
                column_name = column_def.split()[0]
                if column_name in seen_db_columns:
                    continue
                seen_db_columns.add(column_name)
                if self.is_postgres and column_def == UID_COLUMN_DEFINITION:
                    column_def = "uid VARCHAR(40)"
                columns.append(column_def)

        # [审计物化列 SSOT] audit_callback 策略表（users/enum_types/enum_values）
        # updated_at 由 audit_materialization 在审计写入后按 audit_logs 的
        # MAX(created_at) WHERE action='UPDATE' 刷新；两方言统一由生成器产出，
        # 不再依赖 legacy v007_51 的 ALTER TABLE。
        if "updated_at" not in seen_db_columns and self._is_audit_callback_table(
            meta_object.table_name
        ):
            seen_db_columns.add("updated_at")
            if self.is_postgres:
                columns.append("updated_at TIMESTAMPTZ")
            else:
                columns.append("updated_at TEXT")

        for column in tenant_unique_columns:
            columns.append("UNIQUE (tenant_id, {0})".format(column))
        
        for relation in meta_object.relations:
            # 【2026-10-06】原仅 PARENT_CHILD 生成 FK。但 yaml 中以 `type: reference`
            # 声明的"逻辑引用"（真 FK 语义）此前被静默丢弃 —— 现把 REFERENCE 一并纳入。
            # 为避免误伤：REFERENCE 必须显式声明 source_field（无 source_field 的旧式
            # `target_entity/source_key` 关系不生成 FK）。
            if relation.relation_type in (RelationType.PARENT_CHILD, RelationType.REFERENCE):
                if relation.relation_type == RelationType.REFERENCE and not relation.source_field:
                    continue
                fk_def = self._generate_foreign_key(relation)
                if fk_def:
                    foreign_keys.append(fk_def)
        
        all_columns = columns + foreign_keys
        
        sql = "CREATE TABLE IF NOT EXISTS {0} (\n    {1}\n)".format(
            meta_object.table_name,
            ",\n    ".join(all_columns)
        )
        
        return sql

    @staticmethod
    def _is_audit_callback_table(table_name: str) -> bool:
        """是否注册为 audit_callback 物化策略（物化列 updated_at 由生成器统一产出）。"""
        if not table_name:
            return False
        try:
            from meta.core.materialization_registry import get_registry

            tables = get_registry().get_audit_callback_tables()
            return any(name == table_name for name, _object_type in tables)
        except Exception:  # noqa: BLE001 - 注册表不可用时不阻塞生成
            return False
    
    def _create_view_head(self, table_name: str) -> str:
        """CREATE VIEW 前缀：PG 用 OR REPLACE + security_invoker；SQLite 用 IF NOT EXISTS。"""
        if self.is_postgres:
            return "CREATE OR REPLACE VIEW {0} WITH (security_invoker = true) AS".format(
                table_name
            )
        return "CREATE VIEW IF NOT EXISTS {0} AS".format(table_name)

    def _generate_create_view(self, meta_object: MetaObject) -> str:
        """生成 CREATE VIEW 语句"""
        if meta_object.view_config and meta_object.view_config.sql_definition:
            sql = "{0} {1}".format(
                self._create_view_head(meta_object.table_name),
                meta_object.view_config.sql_definition
            )
        elif meta_object.view_definition:
            sql = "{0} {1}".format(
                self._create_view_head(meta_object.table_name),
                meta_object.view_definition
            )
        elif meta_object.view_config:
            sql = self._generate_view_from_config(meta_object)
        else:
            return ""
        if sql and self.is_postgres:
            sql = self._pg_rewrite_view_sql(meta_object, sql)
        return sql

    def _pg_rewrite_view_sql(self, meta_object: MetaObject, sql: str) -> str:
        """PG 视图 SQL 适配：布尔 COALESCE 字面量 + SQLite datetime() 调用。"""
        sql = re.sub(
            r"\bdatetime\s*\(\s*'now'\s*\)", "CURRENT_TIMESTAMP", sql, flags=re.I)
        sql = re.sub(
            r"\bdatetime\s*\(\s*([A-Za-z_][\w.]*)\s*\)", r"\1", sql, flags=re.I)
        bool_columns = {
            f.db_column for f in meta_object.fields
            if getattr(f, "field_type", None) == FieldType.BOOLEAN and f.db_column
        }
        result = sql
        for col in bool_columns:
            pattern = re.compile(
                r"(COALESCE\s*\(\s*{0}\s*,\s*)([01])\s*\)".format(re.escape(col)),
                re.I,
            )
            result = pattern.sub(
                lambda m: "{0}{1})".format(
                    m.group(1), "TRUE" if m.group(2) == "1" else "FALSE"),
                result,
            )
        return result
    
    def _generate_view_from_config(self, meta_object: MetaObject) -> str:
        """从 view_config 生成 VIEW SQL"""
        config = meta_object.view_config
        if not config or not config.sources:
            return ""

        # [§23.8 改造 3] computed → LEFT JOIN (SELECT fk, AGG(col) … GROUP BY fk)
        parent_ref = config.sources[0].alias or config.sources[0].object
        computed_selects, computed_joins = self._computed_view_parts(
            meta_object, parent_ref)
        computed_names = {
            str(item.get('field')) for item in (getattr(meta_object, 'computed', None) or ())
            if isinstance(item, dict) and item.get('field')
        }

        parts = []

        select_fields = []
        for field in meta_object.fields:
            if field.db_column in computed_names:
                continue  # 聚合列由 computed 子查询提供，避免重名列
            if field.source:
                select_fields.append("{0} as {1}".format(field.source, field.db_column))
            else:
                select_fields.append(field.db_column)
        select_fields.extend(computed_selects)
        
        parts.append("SELECT {0}".format(", ".join(select_fields)))
        
        from_parts = []
        for src in config.sources:
            if src.alias:
                from_parts.append("{0} as {1}".format(src.object, src.alias))
            else:
                from_parts.append(src.object)
        parts.append("FROM {0}".format(", ".join(from_parts)))
        
        for join in config.joins:
            join_type = join.type.upper()
            parts.append("{0} JOIN {1} ON {2}".format(
                join_type, join.target, join.condition
            ))

        parts.extend(computed_joins)
        
        if config.filters:
            filter_parts = []
            for f in config.filters:
                if f.value is not None:
                    if isinstance(f.value, str):
                        filter_parts.append("{0} {1} '{2}'".format(f.field, f.operator.upper(), f.value))
                    else:
                        filter_parts.append("{0} {1} {2}".format(f.field, f.operator.upper(), f.value))
                else:
                    filter_parts.append("{0} {1}".format(f.field, f.operator.upper()))
            parts.append("WHERE {0}".format(" AND ".join(filter_parts)))
        
        if config.group_by:
            parts.append("GROUP BY {0}".format(", ".join(config.group_by)))
        
        if config.having:
            parts.append("HAVING {0}".format(config.having))
        
        if config.order_by:
            parts.append("ORDER BY {0}".format(", ".join(config.order_by)))
        
        sql = "{0} {1}".format(
            self._create_view_head(meta_object.table_name),
            " ".join(parts)
        )
        
        return sql

    #: computed 聚合 → SQL 函数（与 computed_fields.AGGREGATES 对齐）
    _COMPUTED_SQL_FUNCS = {'sum': 'SUM', 'avg': 'AVG', 'min': 'MIN', 'max': 'MAX'}

    def _computed_view_parts(self, meta_object: MetaObject, parent_ref: str):
        """[§23.8 改造 3] 生成 computed 的聚合子查询 SELECT 项与 LEFT JOIN。

        覆盖「父 + 单明细 + 单列 + 单表 AND 谓词」（§23.10/§23.13）；多跳等
        场景跳过，由视图自身 SQL / 服务层手写，避免静默生成错误聚合。
        """
        if not getattr(meta_object, 'computed', None):
            return [], []
        from meta.core.computed_fields import (
            ComputedSourceUnresolved, filter_sql, is_auto_eligible,
            resolve_computed_sources)
        try:
            items = [item for item in resolve_computed_sources(meta_object)
                     if is_auto_eligible(item)]
        except ComputedSourceUnresolved as exc:
            logger.warning('[SchemaGenerator] %s computed 声明不可解析，跳过: %s',
                           meta_object.id, exc)
            return [], []

        selects: List[str] = []
        joins: List[str] = []
        for index, item in enumerate(items):
            if item.aggregate == 'count':
                expr = 'COUNT(*)'
            else:
                func = self._COMPUTED_SQL_FUNCS.get(item.aggregate)
                if not func or not item.source_field:
                    continue
                expr = '{0}({1})'.format(func, item.source_field)
            fk = item.source.source_field
            alias = 'ca_{0}'.format(index)
            target = item.source.target_field or 'id'
            where, _ = filter_sql(item.filters, literal=True)
            where_sql = ' WHERE {0}'.format(where) if where else ''
            selects.append('{0}.{1} AS {1}'.format(alias, item.field))
            joins.append(
                'LEFT JOIN (SELECT {fk} AS ca_fk, {expr} AS {field} '
                'FROM {table}{where} GROUP BY {fk}) AS {alias} '
                'ON {alias}.ca_fk = {parent}.{target}'.format(
                    fk=fk, expr=expr, field=item.field,
                    table=item.source.table, where=where_sql, alias=alias,
                    parent=parent_ref, target=target))
        return selects, joins

    def _generate_column_definition(self, field: MetaField,
                                    table_name: Optional[str] = None,
                                    tenant_scoped: bool = False) -> str:
        """生成列定义

        ``tenant_scoped=True``（租户表）时不输出列内联 ``UNIQUE``，改由
        :meth:`generate_create_table` 生成 ``UNIQUE (tenant_id, <col>)`` 复合约束，
        避免新表落成跨租户全局唯一（T7.6）。
        """
        parts = [field.db_column]
        
        col_type = self._sql_type(field)
        parts.append(col_type)
        
        if field.unique and field.id == "id":
            if field.field_type == FieldType.INTEGER:
                if self.is_postgres:
                    parts.append("GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY")
                elif self.dialect == "sqlite":
                    parts.append("PRIMARY KEY AUTOINCREMENT")
                else:
                    parts.append("PRIMARY KEY AUTO_INCREMENT")
            else:
                parts.append("PRIMARY KEY")
        elif field.unique and not tenant_scoped:
            parts.append("UNIQUE")
        
        if field.required and field.id != "id":
            parts.append("NOT NULL")
        
        if field.default is not None:
            if self.is_postgres and field.field_type == FieldType.BOOLEAN:
                # YAML 里布尔默认值可能是 True / "1" / 1，PG BOOLEAN 列不接受整数默认值
                raw = str(field.default).strip().lower()
                is_true = field.default is True or raw in ("1", "true", "t", "yes", "on", "y")
                parts.append("DEFAULT {0}".format("TRUE" if is_true else "FALSE"))
            elif isinstance(field.default, bool):
                if self.is_postgres:
                    parts.append("DEFAULT {0}".format("TRUE" if field.default else "FALSE"))
                else:
                    parts.append("DEFAULT {0}".format(1 if field.default else 0))
            elif isinstance(field.default, str):
                if self.is_postgres:
                    parts.append("DEFAULT '{0}'".format(field.default.replace("'", "''")))
                else:
                    parts.append("DEFAULT '{0}'".format(field.default))
            else:
                parts.append("DEFAULT {0}".format(field.default))

        check = self._sql_check(field, table_name)
        if check:
            parts.append(check)

        return " ".join(parts)
    
    def _generate_foreign_key(self, relation: MetaRelation) -> Optional[str]:
        """生成外键约束（REL-C-12：只读声明真源，禁止写死语义/回退命名）。"""
        if getattr(relation, "enforcement", "database") != "database":
            return None  # application / virtual 关系不生成 DB FK
        # [ORG-ALIGN-P0-1] 多态判别关系由应用层守卫校验，不生成伪 FK
        if getattr(relation, "discriminator", None):
            return None
        if relation.cardinality not in ["N:1", "1:1"]:
            return None
        # [REL-C 2026-12-23] 禁止静默回退 {target_object}_id：必须显式声明 source_field
        fk_column = getattr(relation, "source_field", "") or ""
        if not fk_column:
            return None
        # code 型关系（target_field != id）不生成 DDL 外键，由运行时守卫校验
        if getattr(relation, "target_field", None) not in (None, "", "id"):
            return None
        target_obj = registry.get(relation.target_object)
        # SQLite 的 FK 父表必须是实表；指向视图会让任何 DML / foreign_key_check
        # 直接抛 "foreign key mismatch"（见 v426）。视图型目标仅保留逻辑关系。
        if target_obj is not None and target_obj.object_type == ObjectType.VIEW:
            return None
        ref_table = target_obj.table_name if target_obj and target_obj.table_name else relation.target_object
        ref_column = "id"
        
        return "FOREIGN KEY ({0}) REFERENCES {1}({2})".format(
            fk_column, ref_table, ref_column
        )
    
    def generate_create_index(self, meta_object: MetaObject) -> List[str]:
        """生成 CREATE INDEX 语句（增强版：元数据驱动 + 规则引擎推导）
        
        索引来源优先级（借鉴 SAP CDS @AbapCatalog.index 体系）：
        1. YAML 显式定义（source=SCHEMA）
        2. 规则引擎从语义标注推导（source=RULE_ENGINE）
        3. 查询分析推荐（source=QUERY_ANALYSIS）
        """
        if meta_object.object_type in [ObjectType.VIEW, ObjectType.VIRTUAL]:
            return []
        if meta_object.table_name in RUNTIME_MANAGED_TABLES:
            return []
        
        from meta.core.index_rule_engine import IndexRuleEngine
        from meta.core.business_key_resolver import (
            SOURCE_BUSINESS, group_db_columns, resolve_index_keys, unique_index_name,
        )
        rule_engine = IndexRuleEngine()
        all_indexes = rule_engine.derive_indexes(meta_object)

        # [I3 2026-12-24] 唯一索引规划与运行期身份同源（alt + canonical 唯一组）。
        # 声明索引 / field.unique / 等价冗余字段已承担的唯一约束不再重复建 uidx_*；
        # 替代键仅在与显式唯一索引列集完全一致时跳过。
        declared_unique = {
            tuple(getattr(index, "fields", []) or [])
            for index in (meta_object.indexes or [])
            if getattr(index, "unique", False)
        }
        field_map = {f.id: f for f in (meta_object.fields or [])}
        composite_unique_fields = set()
        for index in (meta_object.indexes or []):
            idx_fields = list(getattr(index, "fields", []) or [])
            if getattr(index, "unique", False) and len(idx_fields) > 1:
                composite_unique_fields.update(idx_fields)

        def _business_group_suppressed(group) -> bool:
            """canonical/legacy 兜底组：复现原规则引擎的抑制口径。"""
            field_ids = tuple(group.field_ids)
            if any(set(field_ids) <= set(declared) for declared in declared_unique):
                return True
            for field_id in field_ids:
                field = field_map.get(field_id)
                if field is None:
                    continue
                if getattr(field, 'unique', False):
                    return True
                if field_id in composite_unique_fields:
                    return True
                sem = getattr(field, 'semantics', None)
                redundancy = getattr(sem, 'redundancy', None) or {}
                source_field = (redundancy.get('source_field')
                                if isinstance(redundancy, dict)
                                else getattr(redundancy, 'source_field', ''))
                if source_field and source_field in composite_unique_fields:
                    return True
                resolve_from = getattr(sem, 'resolve_from_field', '') or ''
                if resolve_from and resolve_from in composite_unique_fields:
                    return True
            return False

        # [I3] MDL-06 服务层唯一性例外：业务键唯一性由服务层校验，不建 DB 唯一索引
        service_layer_unique_tables = _service_layer_unique_tables()
        skip_ddl_unique = meta_object.table_name in service_layer_unique_tables

        resolver_cols_all = []
        resolver_entries = []
        for group in resolve_index_keys(meta_object):
            columns = group_db_columns(meta_object, group)
            if not columns:
                continue
            resolver_cols_all.append(columns)
            if skip_ddl_unique:
                continue
            if group.source == SOURCE_BUSINESS:
                if _business_group_suppressed(group):
                    continue
            elif tuple(group.field_ids) in declared_unique:
                # YAML 已显式声明等价唯一索引，避免重复创建
                continue
            resolver_entries.append(columns)
        
        indexes = []
        for index in all_indexes:
            if not index.auto_create:
                continue
            
            if index.index_type == IndexType.FTS:
                fts_sqls = self._generate_fts_index(meta_object, index)
                indexes.extend(fts_sqls)
                continue
            
            idx_name = index.name if index.name else "idx_{0}_{1}".format(
                meta_object.table_name, "_".join(index.fields)
            )
            
            columns = index.db_columns or []
            if not columns:
                for field_name in index.fields:
                    field = next((f for f in meta_object.fields if f.id == field_name), None)
                    if field:
                        columns.append(field.db_column)
            
            if not columns:
                continue

            # [keys SSOT] 解析器组已覆盖的 unique 索引（相等或真子集）在此抑制，
            # 由下方 resolver_entries 统一产出，避免同一约束出现两种名字。
            # 例外：YAML 显式声明的等价唯一索引保留原名，否则「声明被抑制 + 解析器
            # 因 declared_unique 跳过」会两头落空，把唯一约束从新库里丢掉。
            if (index.unique
                    and tuple(getattr(index, "fields", []) or []) not in declared_unique
                    and any(set(columns) <= set(group_cols)
                            for group_cols in resolver_cols_all)):
                continue

            # [T7.6] 租户表的唯一索引补 tenant_id 前导列，避免新表跨租户同值冲突
            # [PG Phase 1] PG dialect 下租户表所有索引以 tenant_id 为前导列（spec §3.6）
            is_tenant_table = resolve_tenancy(meta_object) == "tenant"
            if is_tenant_table and (index.unique or self.is_postgres):
                if not any(str(col).lower() == "tenant_id" for col in columns):
                    columns = ["tenant_id"] + columns

            if self.is_postgres:
                columns = [self._pg_index_column_expression(meta_object, col) for col in columns]

            columns_str = ", ".join(columns)
            
            if index.index_type == IndexType.PARTIAL and index.condition:
                unique_clause = "UNIQUE " if index.unique else ""
                condition = (self._pg_partial_condition(meta_object, index.condition)
                             if self.is_postgres else index.condition)
                indexes.append(
                    "CREATE {0}INDEX IF NOT EXISTS {1} ON {2}({3}) WHERE {4}".format(
                        unique_clause, idx_name, meta_object.table_name, columns_str, condition
                    )
                )
            elif index.unique:
                indexes.append(
                    "CREATE UNIQUE INDEX IF NOT EXISTS {0} ON {1}({2})".format(
                        idx_name, meta_object.table_name, columns_str
                    )
                )
            else:
                indexes.append(
                    "CREATE INDEX IF NOT EXISTS {0} ON {1}({2})".format(
                        idx_name, meta_object.table_name, columns_str
                    )
                )

        # [keys SSOT 2026-11-20] 解析器唯一索引：列集合固定 (tenant_id?, <键列>)
        for key_columns in resolver_entries:
            out_columns = list(key_columns)
            if resolve_tenancy(meta_object) == "tenant":
                if not any(str(col).lower() == "tenant_id" for col in out_columns):
                    out_columns = ["tenant_id"] + out_columns
            indexes.append(
                "CREATE UNIQUE INDEX IF NOT EXISTS {0} ON {1}({2})".format(
                    unique_index_name(meta_object.table_name, key_columns),
                    meta_object.table_name,
                    ", ".join(out_columns),
                )
            )

        # [租户 P1 2026-11-17] 租户过滤索引（与 v286 迁移生成的索引同名）
        # [阶段二 2026-11-19] 写锚不拥有物理表，索引由主对象生成，避免同名 DDL 重复
        if resolve_tenancy(meta_object) == "tenant" and not is_write_anchor(meta_object):
            indexes.append(
                "CREATE INDEX IF NOT EXISTS idx_{0}_tenant ON {0}(tenant_id)".format(
                    meta_object.table_name
                )
            )

        # [uid S1 2026-11-21] 跨实例身份唯一索引：仅单据头 + 主数据（uid_scope）
        from meta.core.uid_scope import needs_uid

        if needs_uid(meta_object) and not is_write_anchor(meta_object):
            indexes.append(
                "CREATE UNIQUE INDEX IF NOT EXISTS ux_{0}_uid ON {0}(uid)".format(
                    meta_object.table_name
                )
            )

        return indexes
    
    def _generate_fts_index(self, meta_object: MetaObject, index: MetaIndex) -> List[str]:
        """生成全文索引 SQL（SQLite: FTS5 虚拟表；PG: GIN tsvector 索引）"""
        columns = index.db_columns or []
        if not columns:
            for field_name in index.fields:
                field = next((f for f in meta_object.fields if f.id == field_name), None)
                if field:
                    columns.append(field.db_column)
        
        if not columns:
            return []

        if self.is_postgres:
            tsvector = " || ' ' || ".join(
                "coalesce({0}::text, '')".format(col) for col in columns
            )
            return [
                "CREATE INDEX IF NOT EXISTS idx_{0}_fts ON {0} USING GIN "
                "(to_tsvector('simple', {1}))".format(meta_object.table_name, tsvector)
            ]
        
        fts_table = "{0}_fts".format(meta_object.table_name)
        columns_str = ", ".join(columns)
        
        return [
            "CREATE VIRTUAL TABLE IF NOT EXISTS {0} USING fts5({1}, content='{2}')".format(
                fts_table, columns_str, meta_object.table_name
            )
        ]
    
    def generate_full_schema(self, meta_objects: List[MetaObject]) -> str:
        """生成完整的 Schema 定义"""
        statements = []
        
        persistent_objects = [obj for obj in meta_objects 
                            if obj.object_type in [ObjectType.ENTITY, ObjectType.VIEW]]
        
        sorted_objects = sorted(
            persistent_objects,
            key=lambda x: x.semantics.hierarchy_level
        )
        
        # PG 基线文件需要逐句可执行（psql / migration_runner 按 ';' 切分）
        if self.is_postgres:
            return self._generate_pg_full_schema(sorted_objects)

        for obj in sorted_objects:
            sql = self.generate_create_table(obj)
            if sql:
                statements.append("-- {0}: {1}".format(obj.name, obj.description))
                statements.append(sql)
                statements.append("")
        
        for obj in sorted_objects:
            indexes = self.generate_create_index(obj)
            if indexes:
                statements.append("-- Indexes for {0}".format(obj.name))
                statements.extend(indexes)
                statements.append("")
        
        return "\n".join(statements)

    def _pg_index_column_expression(self, meta_object: MetaObject, expr: str) -> str:
        """PG 索引表达式修正：TIMESTAMPTZ 列不能用 `COALESCE(col, '')` 折叠 NULL。"""
        timestamp_columns = {
            f.db_column for f in meta_object.fields
            if getattr(f, "field_type", None) == FieldType.DATETIME and f.db_column
        }
        result = expr
        for col in timestamp_columns:
            pattern = r"COALESCE\(\s*{0}\s*,\s*''\s*\)".format(re.escape(col))
            result = re.sub(pattern, "COALESCE({0}, '-infinity'::timestamptz)".format(col),
                            result, flags=re.I)
        return result

    def _pg_partial_condition(self, meta_object: MetaObject, condition: str) -> str:
        """PG 布尔列不接受 `col = 1/0`（YAML 条件仍是 SQLite 写法），改写成 TRUE/FALSE。"""
        bool_columns = {
            f.db_column for f in meta_object.fields
            if getattr(f, "field_type", None) == FieldType.BOOLEAN and f.db_column
        }
        result = condition
        for col in bool_columns:
            result = re.sub(r"\b{0}\s*=\s*1\b".format(re.escape(col)),
                            "{0} = TRUE".format(col), result)
            result = re.sub(r"\b{0}\s*=\s*0\b".format(re.escape(col)),
                            "{0} = FALSE".format(col), result)
        return result

    def _generate_pg_full_schema(self, sorted_objects: List[MetaObject]) -> str:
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

        def _type_family(sql_type):
            t = sql_type.upper()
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

        for obj in tables:
            sql = self.generate_create_table(obj)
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
                    if src_type and _type_family(src_type) != _type_family(dst_type):
                        _comment(
                            "SKIPPED FK {0}.{1} ({2}) -> {3}.{4} ({5}) (type mismatch)"
                            .format(table_name, col, src_type, ref_table, ref_col, dst_type)
                        )
                        continue
                statements.append("ALTER TABLE {0} ADD {1};".format(table_name, fk_def))
            statements.append("")

        for obj in tables:
            indexes = self.generate_create_index(obj)
            if indexes:
                _comment("Indexes for {0}".format(obj.name))
                statements.extend(s.rstrip().rstrip(";") + ";" for s in indexes)
                statements.append("")

        # 视角：PG 建视图要求被引用表/视图已存在，需按依赖拓扑排序；
        # 引用关系缺失（SQLite 允许悬空视图，PG 不允许）的视图跳过并注明。
        view_sqls = {}
        for obj in views:
            sql = self.generate_create_table(obj)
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

    def generate_column_dict(self, field: MetaField) -> Dict:
        """将 MetaField 转换为 DataSource 使用的列定义字典"""
        return {
            "type": self._sql_type(field),
            "required": field.required,
            "unique": field.unique,
            "default": field.default,
        }


def _sqlite_affinity(type_name: str) -> str:
    """把列类型名归一到 SQLite 亲和类型（用于判定真实 drift）。

    YAML 声明 `VARCHAR(200)`、DB 实际 `TEXT` 在语义上是同一种存储，不应报 drift；
    而 `INTEGER` vs `TEXT` 才是真正的类型漂移（历史上 `number`/`timestamp`
    漏登记曾把金额、日期列建成了 VARCHAR）。
    """
    name = (type_name or "").upper()
    if "INT" in name:
        return "INTEGER"
    if "CHAR" in name or "CLOB" in name or "TEXT" in name:
        return "TEXT"
    if not name or "BLOB" in name:
        return "BLOB"
    if "REAL" in name or "FLOA" in name or "DOUB" in name:
        return "REAL"
    return "NUMERIC"


class SchemaComparator:
    """Schema 比较器 - 比较元数据定义和实际数据库结构"""
    
    def __init__(self, data_source: DataSource):
        self.ds = data_source
    
    def compare(self, meta_object: MetaObject) -> Dict:
        """比较元数据定义和实际数据库结构"""
        report = {
            "object_id": meta_object.id,
            "table_name": meta_object.table_name,
            "exists": False,
            "missing_columns": [],
            "extra_columns": [],
            "type_mismatches": [],
        }
        
        if meta_object.object_type == ObjectType.VIRTUAL:
            return report
        
        if not meta_object.table_name:
            return report
        
        if not self.ds.table_exists(meta_object.table_name):
            report["exists"] = False
            report["missing_columns"] = [f.db_column for f in meta_object.get_persistent_fields()]
            return report
        
        report["exists"] = True
        existing_columns = self.ds.get_table_columns(meta_object.table_name)
        meta_columns = {f.db_column: f for f in meta_object.get_persistent_fields()}
        expected_columns = set(meta_columns)
        # [L18 18.1] 生成器会按租户/uid/审计物化规则追加系统列，比较器必须按同一规则计算期望列，
        # 否则把 tenant_id / uid / updated_at 误报为 extra_columns（存量误报主因）。
        if resolve_tenancy(meta_object) == "tenant":
            if "tenant_id" not in expected_columns:
                expected_columns.add("tenant_id")
            for column_def in resolve_system_fields(meta_object):
                expected_columns.add(column_def.split()[0])
        if ("updated_at" not in expected_columns
                and SchemaGenerator._is_audit_callback_table(meta_object.table_name)):
            expected_columns.add("updated_at")

        for col_name, field in meta_columns.items():
            if col_name not in existing_columns:
                report["missing_columns"].append(col_name)
                continue
            # [P1-3 2026-11-06] 类型漂移：按 SQLite 亲和类型比较，避免 VARCHAR/TEXT 误报
            declared = SchemaGenerator.TYPE_MAPPING.get(field.field_type, "TEXT")
            actual = (existing_columns.get(col_name) or {}).get("type") or ""
            if _sqlite_affinity(declared) != _sqlite_affinity(actual):
                report["type_mismatches"].append({
                    "column": col_name,
                    "declared": declared,
                    "actual": actual,
                })

        for col_name in sorted(expected_columns - set(meta_columns)):
            if col_name not in existing_columns:
                report["missing_columns"].append(col_name)

        for col_name in existing_columns:
            if col_name not in expected_columns:
                report["extra_columns"].append(col_name)
        
        return report


class SchemaMigrator:
    """Schema 迁移器 - 执行 Schema 变更"""
    
    def __init__(self, data_source: DataSource):
        self.ds = data_source
        self.generator = SchemaGenerator(dialect=getattr(data_source, 'dialect', 'sqlite'))
        self.comparator = SchemaComparator(data_source)
    
    def migrate(self, meta_objects: List[MetaObject], dry_run: bool = False,
                include_views: bool = True) -> List[str]:
        """执行 Schema 迁移

        Args:
            include_views: False 时只建表/补列/补 FK/建索引，跳过 VIEW。
                视图的基表可能由迁移脚本补建（如 v405 建 v_supplier_uninvoiced_line），
                冷构建若先建视图会因 "no such table" 被静默跳过，后续依赖该视图的
                迁移即失败。故冷构建应「建表 → 迁移 → 再建视图」两阶段。
        """
        executed_sql = []
        
        persistent_objects = [obj for obj in meta_objects 
                            if obj.object_type in [ObjectType.ENTITY, ObjectType.VIEW]]
        if not include_views:
            persistent_objects = [obj for obj in persistent_objects
                                  if obj.object_type != ObjectType.VIEW]
        
        sorted_objects = sorted(
            persistent_objects,
            key=lambda x: x.semantics.hierarchy_level
        )
        table_map = {o.id: o.table_name for o in sorted_objects if o.table_name}
        raw_conn = getattr(self.ds, '_connection', None)
        saved_triggers = []
        if (not dry_run
                and str(getattr(self.ds, 'dialect', 'sqlite') or 'sqlite').lower() == 'sqlite'
                and raw_conn is not None):
            saved_triggers = list(raw_conn.execute(
                "SELECT name, sql FROM sqlite_master WHERE type='trigger' AND sql IS NOT NULL"
            ).fetchall())
        
        for obj in sorted_objects:
            report = self.comparator.compare(obj)
            
            if not report["exists"]:
                sql = self.generator.generate_create_table(obj)
                if sql:
                    executed_sql.append(sql)
                    if not dry_run:
                        try:
                            self.ds.execute(sql)
                            self.ds.commit()
                        except Exception as e:
                            # [2026-11-05] 视图基表可能尚未建（如 doc_flow 未启用）；
                            # 单个 VIEW 失败不应中断整轮 schema sync（与索引同款降级）。
                            if obj.object_type == ObjectType.VIEW:
                                logger.warning(
                                    "[SchemaMigrator] CREATE VIEW skipped: %s | SQL: %s",
                                    e, sql)
                                continue
                            raise
                    print("[CREATE] {0}: {1}".format(obj.table_name, obj.name))
            else:
                if report["missing_columns"]:
                    for col_name in report["missing_columns"]:
                        field = next((f for f in obj.get_persistent_fields() if f.db_column == col_name), None)
                        if field:
                            col_def = self.generator._generate_column_definition(field, obj.table_name)
                            sql = "ALTER TABLE {0} ADD COLUMN {1}".format(obj.table_name, col_def)
                            executed_sql.append(sql)
                            if not dry_run:
                                try:
                                    self.ds.execute(sql)
                                    self.ds.commit()
                                except Exception as e:
                                    logger.warning("[SchemaMigrator] ALTER TABLE ADD COLUMN failed: %s | SQL: %s", e, sql)
                            print("[ALTER] {0}: ADD COLUMN {1}".format(obj.table_name, col_name))

                # [2026-11-08] 补落新增 FK：SQLite 无 ADD CONSTRAINT，只能重建表。
                # 此前表已存在时只走 ADD COLUMN 分支，新增的 relations 永远不会落成真 FK。
                executed_sql.extend(self._sync_missing_fks(obj, table_map, dry_run))
        
        self._strip_redundant_inline_uniques(sorted_objects, dry_run)

        for obj in sorted_objects:
            indexes = self.generator.generate_create_index(obj)
            for sql in indexes:
                executed_sql.append(sql)
                if not dry_run:
                    try:
                        self.ds.execute(sql)
                        self.ds.commit()
                    except Exception as e:
                        pass
        
        # 清理不再需要的过时索引（基于当前 YAML 定义，删除多余的 UNIQUE 索引）
        self._cleanup_stale_indexes(sorted_objects, dry_run)

        # FK 重建会临时删除依赖视图，视图重建后需补回丢失的触发器。
        if saved_triggers and raw_conn is not None and not dry_run:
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
                print('[TRIGGER] 恢复 %d 个触发器' % restored)
        
        return executed_sql

    def _sync_missing_fks(self, obj, table_map, dry_run=False):
        """表已存在时补落新增 FK。

        SQLite 不支持 ADD CONSTRAINT，唯一合法路径是「建新表 → 拷数据 → 换名」。
        修复前 Migrator 对已存在表只走 ADD COLUMN，新增 relations 永远落不成真 FK。
        """
        if obj.object_type != ObjectType.ENTITY or not obj.table_name:
            return []
        # PG 外键由基线快照/迁移负责（SQLite PRAGMA + 重建表路径仅适用于 sqlite）
        if str(getattr(self.ds, 'dialect', 'sqlite') or 'sqlite').lower() != 'sqlite':
            return []

        try:
            cursor = self.ds.execute(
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
            violations = self.ds.execute(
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

        views = self._dependent_views(obj.table_name)
        sqls = self._rebuild_table_with_fks(obj.table_name, clauses)
        if dry_run:
            return sqls

        # 重建期间必须关闭 FK：新声明的 FK 会校验既有数据，DROP TABLE 也会触发
        # 引用校验。注意 SQLite 的 PRAGMA foreign_keys 在事务内是 no-op，故必须在
        # 无事务状态下设置（写队列连接为 autocommit）。
        self.ds.execute('PRAGMA foreign_keys=OFF')
        # 新版 SQLite 的 RENAME 会重解析全库视图；存量库若存在依赖缺失对象的
        # 历史视图，会以 "error in view ..." 打断重建。legacy 模式下只改名不重解析。
        self.ds.execute('PRAGMA legacy_alter_table=ON')
        # 视图会阻止 DROP/RENAME（schema 重解析报 no such table），重建前后摘挂
        for name, _ in views:
            self.ds.execute('DROP VIEW IF EXISTS "{0}"'.format(name))
        try:
            for sql in sqls:
                self.ds.execute(sql)
            self.ds.commit()
        finally:
            for _, view_sql in views:
                if view_sql:
                    self.ds.execute(view_sql)
            self.ds.execute('PRAGMA legacy_alter_table=OFF')
            self.ds.execute('PRAGMA foreign_keys=ON')
            self.ds.commit()
        print("[REBUILD] {0}: ADD FK {1}".format(obj.table_name, missing))
        orphans = self.ds.execute(
            'PRAGMA foreign_key_check("{0}")'.format(obj.table_name)).fetchall()
        if orphans:
            print("[FK-ORPHAN] {0}: 历史数据有 {1} 行悬空引用，建议清理".format(
                obj.table_name, len(orphans)))
        return sqls

    def _dependent_views(self, table):
        """返回 SQL 中引用了该表的视图 [(name, sql)]（按创建顺序）。"""
        import re
        pattern = re.compile(
            r'(?<![\w])"?{0}"?(?![\w])'.format(re.escape(table)), re.I)
        views = []
        cursor = self.ds.execute(
            "SELECT name, sql FROM sqlite_master WHERE type='view' ORDER BY rowid")
        for row in (cursor.fetchall() if cursor else []):
            name = row[0] if isinstance(row, tuple) else row['name']
            sql = row[1] if isinstance(row, tuple) else row['sql']
            if sql and pattern.search(sql):
                views.append((name, sql))
        return views

    def _rebuild_table_with_fks(self, table, fk_clauses):
        """把缺失的 FOREIGN KEY 子句补进现有 DDL 并重建表（保留列/数据/触发器）。"""
        import re
        row = self.ds.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
            (table,)).fetchone()
        ddl = row[0] if isinstance(row, tuple) else row['sql']
        if not ddl or 'CREATE TABLE' not in ddl.upper():
            return []

        triggers = []
        cursor = self.ds.execute(
            "SELECT sql FROM sqlite_master WHERE type='trigger' AND tbl_name=?",
            (table,))
        for r in (cursor.fetchall() if cursor else []):
            sql = r[0] if isinstance(r, tuple) else r['sql']
            if sql:
                triggers.append(sql)

        # DROP TABLE 会连带删除该表所有显式索引（sqlite_autoindex_* 随 DDL 重建），
        # 故重建后按原 SQL 补回，避免索引丢失。
        indexes = []
        cursor = self.ds.execute(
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
        cursor = self.ds.execute(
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

    @staticmethod
    def _split_top_level(text):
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

    def _strip_redundant_inline_uniques(self, sorted_objects, dry_run=False):
        """移除与显式唯一索引列等价的表级 UNIQUE 约束（SQLite 重建表）。"""
        if str(getattr(self.ds, 'dialect', 'sqlite') or 'sqlite').lower() != 'sqlite':
            return
        raw = getattr(self.ds, '_connection', None)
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
            parts = self._split_top_level(ddl[start + 1:end])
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
            for idx_sql in self.generator.generate_create_index(obj):
                uniq, idx_cols, partial = self._expected_index_sig(idx_sql)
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
                        for c in self._split_top_level(m.group(1)))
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

    @staticmethod
    def _expected_index_sig(sql):
        uniq = 1 if re.search(r'CREATE\s+UNIQUE\s+INDEX', sql, re.IGNORECASE) else 0
        m = re.search(r'\((.*?)\)', sql, re.S)
        cols = []
        if m:
            cols = [c.strip().strip('"').strip('`').strip('[]').split(' ')[0]
                    for c in m.group(1).split(',') if c.strip()]
        partial = 1 if re.search(r'\bWHERE\b', sql, re.IGNORECASE) else 0
        return uniq, cols, partial

    def _reconcile_expected_indexes(self, obj, expected_map, dry_run=False):
        cursor = self.ds.execute(
            "SELECT name, sql FROM sqlite_master WHERE type='index' AND tbl_name=? AND sql IS NOT NULL",
            (obj.table_name,))
        rows = cursor.fetchall() if cursor else []
        for row in rows:
            idx_name = row[0] if isinstance(row, tuple) else row['name']
            if idx_name not in expected_map:
                continue
            exp_sql = expected_map[idx_name]
            exp_uniq, exp_cols, exp_partial = self._expected_index_sig(exp_sql)
            info_cursor = self.ds.execute('PRAGMA index_list("{0}")'.format(obj.table_name))
            actual = None
            for ir in (info_cursor.fetchall() if info_cursor else []):
                if ir[1] == idx_name:
                    actual = (int(ir[2]), ir[4] if len(ir) > 4 else 0)
                    break
            if actual is None:
                continue
            act_cols = [r[2] if isinstance(r, tuple) else r['name']
                        for r in (self.ds.execute('PRAGMA index_info("{0}")'.format(idx_name)).fetchall() or [])]
            if (actual[0], act_cols, int(actual[1])) == (exp_uniq, exp_cols, exp_partial):
                continue
            print('[REINDEX] {0}.{1}: 对齐 YAML 索引定义'.format(obj.table_name, idx_name))
            if dry_run:
                continue
            try:
                self.ds.execute('DROP INDEX IF EXISTS "{0}"'.format(idx_name))
                self.ds.execute(exp_sql)
                self.ds.commit()
            except Exception as e:
                logger.warning('[SchemaMigrator] REINDEX failed: %s | SQL: %s', e, exp_sql)

    def _cleanup_stale_indexes(self, sorted_objects, dry_run=False):
        """删除基于过时 metadata 创建的 UNIQUE 索引"""
        import re
        dialect = str(getattr(self.ds, 'dialect', 'sqlite') or 'sqlite').lower()
        if dialect != 'sqlite':
            try:
                cur = self.ds.execute(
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
                for sql in self.generator.generate_create_index(obj):
                    m = re.search(r'INDEX\s+(?:IF\s+NOT\s+EXISTS\s+)?(\w+)', sql, re.IGNORECASE)
                    if m:
                        expected_names.add(m.group(1))
                for idx_name in actual_by_table.get(obj.table_name, []):
                    if idx_name.startswith('uidx_') and idx_name not in expected_names:
                        if not dry_run:
                            try:
                                self.ds.execute(f"DROP INDEX IF EXISTS {idx_name}")
                                self.ds.commit()
                            except Exception as e:
                                print(f"[CLEANUP] Failed to drop {idx_name}: {e}")
            return
        for obj in sorted_objects:
            expected_indexes = self.generator.generate_create_index(obj)
            expected_names = set()
            expected_map = {}
            for sql in expected_indexes:
                m = re.search(r'INDEX\s+(?:IF\s+NOT\s+EXISTS\s+)?(\w+)', sql, re.IGNORECASE)
                if m:
                    expected_names.add(m.group(1))
                    expected_map[m.group(1)] = sql
            self._reconcile_expected_indexes(obj, expected_map, dry_run)

            try:
                cursor = self.ds.execute(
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
                                self.ds.execute(drop_sql)
                                self.ds.commit()
                            except Exception as e:
                                print(f"[CLEANUP] Failed to drop {idx_name}: {e}")
            except Exception as e:
                print(f"[CLEANUP] Error processing {obj.table_name}: {e}")


def sync_schema_from_meta(data_source: DataSource, meta_objects: List[MetaObject],
                          dry_run: bool = False, include_views: bool = True):
    """从元数据同步数据库 Schema（include_views=False 时只建表，见 `SchemaMigrator.migrate`）"""
    migrator = SchemaMigrator(data_source)
    return migrator.migrate(meta_objects, dry_run, include_views)
