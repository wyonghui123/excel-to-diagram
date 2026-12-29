# -*- coding: utf-8 -*-
"""Schema DDL provider 契约与中性公共逻辑（Phase 1.6 WP5）。

依据: docs/specs/spec-tenant-pg-rls-2026-12-16/spec.md WP5.1/WP5.2

职责:
- 承载跨方言的 DDL 解析/枚举/租户系统列等中性 helper；
- 定义 ``SchemaDDLProvider`` 能力契约（类型映射、列定义、CHECK、视图、
  索引表达式、整库生成、迁移内省钩子）；
- 默认实现为 SQLite 风格；PG/其它方言的差异由 ``sqlite.py`` / ``pg.py``
  子类覆盖。

边界:
- 本模块为通用核心，不得 import 任何 PG 专有模块（``meta.core.pg_rls`` 等）；
- 后端系统表 SQL（``sqlite_master``/``pg_indexes``）只允许出现在 provider
  子类中，不得回流到 ``schema_generator.py``。
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from meta.core.models import (
    FieldType,
    IndexType,
    MetaField,
    MetaIndex,
    MetaObject,
    ObjectType,
)
from meta.core.tenancy import DEFAULT_TENANT_ID, resolve_object_tenancy as resolve_tenancy

__all__ = [
    'CHECK_EXEMPT_COLUMNS',
    'DEFAULT_STRING_LENGTH',
    'MAX_ENUM_CHECK_VALUES',
    'PG_TYPE_MAPPING',
    'RUNTIME_MANAGED_TABLES',
    'SQLITE_TYPE_MAPPING',
    'SchemaDDLProvider',
    'LegacyGenericDDLProvider',
    'UID_COLUMN_DEFINITION',
    '_boolean_check_literal',
    '_field_max_length',
    '_replace_column_type',
    'allowed_check_values',
    'enum_check_values',
    'is_write_anchor',
    'iter_create_table_blocks',
    'normalize_sql_type',
    'parse_column_definition',
    'parse_schema_text',
    'resolve_system_fields',
    'split_top_level',
    'sqlite_type_affinity',
]

# [E2 2026-11-11] STRING 缺省长度；CHECK 只渲染小枚举（大枚举走值帮助）
DEFAULT_STRING_LENGTH = 200
MAX_ENUM_CHECK_VALUES = 60

# [uid S1 2026-11-21] 跨实例身份列：S1 只增列，先可空（存量表需 ADD COLUMN →
# 回填 → 重建 NOT NULL，见 spec §13 S1 步骤 5），唯一性由 ux_<table>_uid 保证。
UID_COLUMN_DEFINITION = "uid TEXT(40)"

SQLITE_TYPE_MAPPING = {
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


# [tenant-bo M0 2026-12-24] tenancy 解析唯一入口在 meta.core.tenancy.resolve_object_tenancy；
# 本模块通过上面的同名单入口消费（shared 不是 tenant，因此不注入 tenant_id/租户前缀索引）。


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
    # [PTOM J0 2026-12-25] journey_tasks.task_code：标准码表在 YAML enum_values 声明（UI 值帮助），
    # 任务编码允许按码表扩展（租户/历史自定义码），DB 不生成 CHECK 以免拦截合法扩展码。
    ("journey_tasks", "task_code"),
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


class SchemaDDLProvider:
    """DDL 方言 provider 基类（默认行为等价 SQLite，便于子类只覆盖差异）。"""

    backend: Optional[str] = None

    # -- 类型 / 列 -------------------------------------------------------
    def type_mapping(self) -> Dict[Any, str]:
        return SQLITE_TYPE_MAPPING

    def sql_type(self, field: MetaField) -> str:
        """列类型：STRING 按声明长度渲染（其余沿用映射）。"""
        if field.field_type == FieldType.STRING:
            return "VARCHAR({0})".format(_field_max_length(field))
        return self.type_mapping().get(field.field_type, "TEXT")

    def check_literal(self, field: MetaField, value: str) -> str:
        return "'{0}'".format(str(value).replace("'", "''"))

    def sql_check(self, field: MetaField, table_name: Optional[str] = None,
                  max_values: Optional[int] = None) -> Optional[str]:
        values = allowed_check_values(table_name, field)
        limit = MAX_ENUM_CHECK_VALUES if max_values is None else max_values
        if not values or len(values) > limit:
            return None
        quoted = ", ".join(self.check_literal(field, value) for value in values)
        return "CHECK ({0} IN ({1}))".format(field.db_column, quoted)

    def identity_clause(self, field: MetaField) -> str:
        if field.field_type == FieldType.INTEGER:
            return "PRIMARY KEY AUTOINCREMENT"
        return "PRIMARY KEY"

    def default_clause(self, field: MetaField) -> Optional[str]:
        if isinstance(field.default, bool):
            return "DEFAULT {0}".format(1 if field.default else 0)
        if isinstance(field.default, str):
            return "DEFAULT '{0}'".format(field.default)
        return "DEFAULT {0}".format(field.default)

    def column_definition(self, field: MetaField,
                          table_name: Optional[str] = None,
                          tenant_scoped: bool = False,
                          max_values: Optional[int] = None) -> str:
        """生成列定义。

        ``tenant_scoped=True``（租户表）时不输出列内联 ``UNIQUE``，改由
        :meth:`SchemaGenerator.generate_create_table` 生成
        ``UNIQUE (tenant_id, <col>)`` 复合约束，避免新表落成跨租户全局唯一（T7.6）。
        """
        parts = [field.db_column, self.sql_type(field)]

        if field.unique and field.id == "id":
            parts.append(self.identity_clause(field))
        elif field.unique and not tenant_scoped:
            parts.append("UNIQUE")

        if field.required and field.id != "id":
            parts.append("NOT NULL")

        if field.default is not None:
            default = self.default_clause(field)
            if default:
                parts.append(default)

        check = self.sql_check(field, table_name, max_values=max_values)
        if check:
            parts.append(check)

        return " ".join(parts)

    def tenant_column_definition(self) -> str:
        return "tenant_id INTEGER NOT NULL DEFAULT {0}".format(DEFAULT_TENANT_ID)

    def uid_column_definition(self) -> str:
        return UID_COLUMN_DEFINITION

    def audit_updated_at_definition(self) -> str:
        return "updated_at TEXT"

    # -- 视图 ------------------------------------------------------------
    def view_head(self, table_name: str) -> str:
        return "CREATE VIEW IF NOT EXISTS {0} AS".format(table_name)

    def rewrite_view_sql(self, meta_object: MetaObject, sql: str) -> str:
        return sql

    # -- 索引 ------------------------------------------------------------
    def tenant_leading_applies(self, is_unique: bool) -> bool:
        return bool(is_unique)

    def index_column_expression(self, meta_object: MetaObject, expr: str) -> str:
        return expr

    def partial_condition(self, meta_object: MetaObject, condition: str) -> str:
        return condition

    def fts_index_sql(self, meta_object: MetaObject, columns: List[str]) -> List[str]:
        fts_table = "{0}_fts".format(meta_object.table_name)
        columns_str = ", ".join(columns)
        return [
            "CREATE VIRTUAL TABLE IF NOT EXISTS {0} USING fts5({1}, content='{2}')".format(
                fts_table, columns_str, meta_object.table_name
            )
        ]

    def generate_fts_index(self, meta_object: MetaObject, index: MetaIndex) -> List[str]:
        columns = list(index.db_columns or [])
        if not columns:
            for field_name in index.fields:
                field = next((f for f in meta_object.fields if f.id == field_name), None)
                if field:
                    columns.append(field.db_column)
        if not columns:
            return []
        return self.fts_index_sql(meta_object, columns)

    def generate_create_indexes(self, meta_object: MetaObject,
                                unique_plan: Optional[Dict[str, Any]] = None) -> List[str]:
        """生成 CREATE INDEX 语句（元数据驱动 + 规则引擎推导）。"""
        if meta_object.object_type in [ObjectType.VIEW, ObjectType.VIRTUAL]:
            return []
        if meta_object.table_name in RUNTIME_MANAGED_TABLES:
            return []

        from meta.core.index_rule_engine import IndexRuleEngine
        from meta.core.business_key_resolver import unique_index_name
        rule_engine = IndexRuleEngine()
        all_indexes = rule_engine.derive_indexes(meta_object)

        # [I3 2026-12-24] 唯一索引规划与运行期身份同源（alt + canonical 唯一组）。
        # 声明索引 / field.unique / 等价冗余字段已承担的唯一约束不再重复建 uidx_*；
        # 替代键仅在与显式唯一索引列集完全一致时跳过。
        # [tenant-bo M5 2026-12-24] 唯一约束落点统一由 UniqueConstraintPlan 决策：
        #   · 身份组来自 canonical + alternative_keys.unique（与 resolver 同源）；
        #   · field.unique / 显式唯一索引仅作为 DDL 落点 hint，不再由生成器各自解析抑制规则；
        #   · 仅 landing == resolver_index 的组发射 uq_* 索引。
        if unique_plan is None:
            from meta.core.unique_constraint_plan import build_unique_plan

            unique_plan = build_unique_plan(
                meta_object, tenancy=resolve_tenancy(meta_object))
        resolver_cols_all = [
            tuple(item['columns']) for item in unique_plan['constraints']]
        resolver_entries = [
            tuple(item['columns']) for item in unique_plan['constraints']
            if item.get('landing') == 'resolver_index']
        declared_unique = {
            tuple(getattr(index, "fields", []) or [])
            for index in (meta_object.indexes or [])
            if getattr(index, "unique", False)
        }

        indexes = []
        for index in all_indexes:
            if not index.auto_create:
                continue

            if index.index_type == IndexType.FTS:
                indexes.extend(self.generate_fts_index(meta_object, index))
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
            if is_tenant_table and self.tenant_leading_applies(index.unique):
                if not any(str(col).lower() == "tenant_id" for col in columns):
                    columns = ["tenant_id"] + columns

            columns = [self.index_column_expression(meta_object, col) for col in columns]

            columns_str = ", ".join(columns)

            if index.index_type == IndexType.PARTIAL and index.condition:
                unique_clause = "UNIQUE " if index.unique else ""
                condition = self.partial_condition(meta_object, index.condition)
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

    # -- 整库生成 --------------------------------------------------------
    def generate_full_schema(self, generator, sorted_objects: List[MetaObject]) -> str:
        """生成完整的 Schema 定义（默认按 SQLite 风格输出）。"""
        statements = []

        for obj in sorted_objects:
            sql = generator.generate_create_table(obj)
            if sql:
                statements.append("-- {0}: {1}".format(obj.name, obj.description))
                statements.append(sql)
                statements.append("")

        for obj in sorted_objects:
            indexes = generator.generate_create_index(obj)
            if indexes:
                statements.append("-- Indexes for {0}".format(obj.name))
                statements.extend(indexes)
                statements.append("")

        return "\n".join(statements)

    # -- 比较 ------------------------------------------------------------
    def comparison_type(self, field: MetaField) -> str:
        return SQLITE_TYPE_MAPPING.get(field.field_type, "TEXT")

    def types_equivalent(self, declared: str, actual: str) -> bool:
        return sqlite_type_affinity(declared) == sqlite_type_affinity(actual)

    # -- 迁移内省钩子（默认无操作；SQLite/PG 子类覆盖） -------------------
    def snapshot_triggers(self, data_source, raw_conn=None) -> List[Tuple[str, str]]:
        return []

    def restore_triggers(self, data_source, raw_conn, saved_triggers) -> int:
        return 0

    def sync_missing_fks(self, migrator, obj, table_map, dry_run: bool = False) -> List[str]:
        return []

    def strip_redundant_inline_uniques(self, migrator, sorted_objects,
                                       dry_run: bool = False) -> None:
        return None

    def cleanup_stale_indexes(self, migrator, sorted_objects,
                              dry_run: bool = False) -> None:
        return None


class LegacyGenericDDLProvider(SchemaDDLProvider):
    """非 profile dialect（如历史 ``mysql``）的兼容 provider。

    保留旧行为：不渲染枚举 CHECK、整数主键使用 ``AUTO_INCREMENT``。
    """

    def sql_check(self, field: MetaField, table_name: Optional[str] = None,
                  max_values: Optional[int] = None) -> Optional[str]:
        return None

    def identity_clause(self, field: MetaField) -> str:
        if field.field_type == FieldType.INTEGER:
            return "PRIMARY KEY AUTO_INCREMENT"
        return "PRIMARY KEY"
