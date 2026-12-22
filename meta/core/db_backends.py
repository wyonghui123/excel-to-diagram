# -*- coding: utf-8 -*-
"""多数据库后端契约（SSOT）。

依据: docs/specs/spec-tenant-pg-rls-2026-12-16/spec.md
      §3.10 #9/#13/#15/#16、§3.11/§3.11.1、§3.12、§3.13、Phase 1.5

职责（全仓唯一声明真源）:
- 后端名称、状态枚举（supported / experimental / retired）；
- 运行时环境变量命名空间（DB_BACKEND / PG_DSN / SQLITE_DB_PATH）与
  测试命名空间（TEST_DB_BACKEND / PG_TEST_DSN / PG_TEST_COMPAT），两套命名空间隔离：
  运行时不读 TEST_*，测试不隐式继承 DB_BACKEND；
- BACKEND_PROFILES 注册表：profile 默认值、能力位、测试隔离形态、最低版本；
- DIALECT_DIFFS：方言翻译差异有界清单（每条必须映射双后端测试）；
- TEST_COMPAT_OBJECTS：PG 测试兼容对象清单（PG_TEST_COMPAT=0 时关闭）；
- BACKEND_SPECIFIC_MODULE_ALLOWLIST：后端专属模块白名单；
- DSN 守卫与非法值 fail-fast 校验（未注册/非法后端一律 ValueError，不静默回落）。

注意: ``meta/core/pg_rls.py`` 的 ``PG_PROFILE_DEFAULTS`` 是本模块
``BACKEND_PROFILES['pg'].env_defaults`` 的派生别名，不再二次声明。
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Dict, Mapping, Optional, Tuple
from urllib.parse import unquote, urlsplit

from meta.core.pg_rls import MIN_PG_VERSION, ROLE_APP, ROLE_MIGRATOR, ROLE_OPS

__all__ = [
    'BACKEND_SQLITE',
    'BACKEND_PG',
    'STATUS_SUPPORTED',
    'STATUS_EXPERIMENTAL',
    'STATUS_RETIRED',
    'ALL_STATUSES',
    'ENV_RUNTIME_BACKEND',
    'ENV_RUNTIME_PG_DSN',
    'ENV_RUNTIME_SQLITE_PATH',
    'ENV_RUNTIME_SQLITE_PATH_ALIASES',
    'ENV_RUNTIME_PG_ROLE_DSNS',
    'allowed_dsn_env_names',
    'ENV_TEST_BACKEND',
    'ENV_TEST_PG_DSN',
    'ENV_TEST_PG_DSN_ALIASES',
    'ENV_TEST_PG_COMPAT',
    'ENV_TEST_PG_DSN_ALLOW_NON_TEST',
    'ENV_TEST_PG_STATEMENT_TIMEOUT_MS',
    'ENV_TEST_PG_SCHEMA_TTL_HOURS',
    'ENV_TEST_PG_APP_NAME',
    'ENV_AGENT_SLOT',
    'ENV_SM_SLOT',
    'ENV_AGENT_PORT',
    'ENV_BACKEND_PORT',
    'SLOT_PORT_STRIDE',
    'DEFAULT_SLOT',
    'resolve_slot_id',
    'pg_slot_schema_prefix',
    'pg_slot_application_name',
    'pg_slot_isolation',
    'BackendCapabilities',
    'BackendProfile',
    'BACKEND_PROFILES',
    'DIALECT_DIFFS',
    'SQLITE_AUTOINCREMENT_TOKEN',
    'PG_INCOMPATIBLE_SQL_PATTERNS',
    'TEST_COMPAT_OBJECTS',
    'BACKEND_SPECIFIC_MODULE_ALLOWLIST',
    'TEST_READY_FILES',
    'PG_READY_TEST_FILES',
    'ready_test_files',
    'SQLITE_ONLY_TESTS',
    'sqlite_only_test_reason',
    'SQLITE_ONLY_SCAFFOLDS',
    'sqlite_only_scaffold_reason',
    'SQLITE_ONLY_PATTERNS',
    'sqlite_only_pattern_hits',
    'schema_snapshot_path',
    'BackendConfigError',
    'normalize_backend_name',
    'get_profile',
    'list_backends',
    'supported_backends',
    'is_supported',
    'has_rls_capability',
    'resolve_runtime_backend',
    'resolve_test_backend',
    'pg_profile_defaults',
    'test_compat_enabled',
    'parse_dsn',
    'validate_test_dsn',
    'validate_runtime_pg_dsn',
    'validate_profile_registry',
]


# ---------------------------------------------------------------------------
# 后端名称与状态
# ---------------------------------------------------------------------------

BACKEND_SQLITE = 'sqlite'
BACKEND_PG = 'pg'

# supported    = 主路线可生产；必须满足全部必备能力（含 RLS）
# experimental = 准入试验中；禁止生产 DB_BACKEND 选中，测试可显式选用
# retired      = 退役中；仅过渡期保留（SQLite 按 R1 为退役过渡 profile），不得新增能力
STATUS_SUPPORTED = 'supported'
STATUS_EXPERIMENTAL = 'experimental'
STATUS_RETIRED = 'retired'
ALL_STATUSES = (STATUS_SUPPORTED, STATUS_EXPERIMENTAL, STATUS_RETIRED)


# ---------------------------------------------------------------------------
# 环境变量命名空间（运行时 vs 测试，互不继承）
# ---------------------------------------------------------------------------

# 运行时命名空间
ENV_RUNTIME_BACKEND = 'DB_BACKEND'
ENV_RUNTIME_PG_DSN = 'PG_DSN'
ENV_RUNTIME_SQLITE_PATH = 'SQLITE_DB_PATH'
ENV_RUNTIME_SQLITE_PATH_ALIASES = ('ARCH_DB_PATH',)

# PG 三角色专用 DSN 环境变量（部署/迁移/运维专用通道，与运行时 PG_DSN 分离）
ENV_RUNTIME_PG_ROLE_DSNS: Mapping[str, str] = MappingProxyType({
    ROLE_MIGRATOR: 'META_MIGRATOR_DSN',
    ROLE_APP: 'META_APP_DSN',
    ROLE_OPS: 'META_OPS_DSN',
})


def allowed_dsn_env_names() -> Tuple[str, ...]:
    """拓扑/配置中允许引用的 DSN 环境变量名（唯一合法集合，禁止自定义枚举）。"""
    names = [p.dsn_env for p in BACKEND_PROFILES.values() if p.dsn_env]
    names.extend(ENV_RUNTIME_PG_ROLE_DSNS.values())
    return tuple(dict.fromkeys(names))

# 测试命名空间（入口会强制写入 profile 默认值，禁止测试隐式读 DB_BACKEND）
ENV_TEST_BACKEND = 'TEST_DB_BACKEND'
ENV_TEST_PG_DSN = 'PG_TEST_DSN'
ENV_TEST_PG_DSN_ALIASES = ('TEST_PG_DSN',)
ENV_TEST_PG_COMPAT = 'PG_TEST_COMPAT'
ENV_TEST_PG_DSN_ALLOW_NON_TEST = 'PG_TEST_DSN_ALLOW_NON_TEST'
ENV_TEST_PG_STATEMENT_TIMEOUT_MS = 'PG_TEST_STATEMENT_TIMEOUT_MS'
ENV_TEST_PG_SCHEMA_TTL_HOURS = 'PG_TEST_SCHEMA_TTL_HOURS'
ENV_TEST_PG_APP_NAME = 'PG_TEST_APP_NAME'

# 兼容对象默认开启（过渡期宽松模式）；Phase 4 strict 门禁设为 0
DEFAULT_TEST_COMPAT = True
DEFAULT_PG_STATEMENT_TIMEOUT_MS = 15000
DEFAULT_PG_SCHEMA_TTL_HOURS = 6
DEFAULT_PG_APP_NAME = 'meta-test'

# 多 Agent 槽位 PG 隔离（P1-4）：
# - 槽位编号来源优先级: AGENT_SLOT / SM_SLOT -> BACKEND_PORT/AGENT_PORT 按 ports.json
#   基准端口 + 步长 20 反推 -> 默认 0（共享槽）；
# - schema 前缀: slot0 保持 profile.test_schema_prefix ('t_')，slotN 为 't_slotN_'；
# - application_name 带 '-slotN' 后缀，便于 pg_stat_activity 归因。
ENV_AGENT_SLOT = 'AGENT_SLOT'
ENV_SM_SLOT = 'SM_SLOT'
ENV_AGENT_PORT = 'AGENT_PORT'
ENV_BACKEND_PORT = 'BACKEND_PORT'
SLOT_PORT_STRIDE = 20
DEFAULT_SLOT = 0


class BackendConfigError(ValueError):
    """后端配置非法（未注册后端 / 非法 DSN / 能力不满足）。"""


# ---------------------------------------------------------------------------
# 能力位与 Profile 注册表
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class BackendCapabilities:
    """后端能力位；supported 后端必须满足 REQUIRED_SUPPORTED_CAPABILITIES。"""

    isolation_mechanism: str  # 'rls' | 'row_filter_app_only'
    rls_force: bool
    tenant_context_fail_closed: bool
    transactions: bool
    savepoints: bool
    platform_default_readonly: bool
    advisory_lock: bool
    migration_ddl: bool
    backup_restore: bool
    health_check: bool
    test_isolation: str  # 'schema' | 'temp_file'


# supported 必备能力位（含 RLS：无行级安全能力的后端不得 supported，§3.11.1）
REQUIRED_SUPPORTED_CAPABILITIES: Tuple[str, ...] = (
    'rls_force',
    'tenant_context_fail_closed',
    'transactions',
    'savepoints',
    'migration_ddl',
    'backup_restore',
    'health_check',
)


@dataclass(frozen=True)
class BackendProfile:
    """一个数据库后端的完整契约描述。"""

    name: str
    status: str
    runtime_env: str
    dsn_env: Optional[str]
    sqlite_path_env: Optional[str]
    sqlite_path_env_aliases: Tuple[str, ...]
    env_defaults: Mapping[str, str]
    capabilities: BackendCapabilities
    test_backend_env: str
    test_dsn_env: Optional[str]
    test_dsn_env_aliases: Tuple[str, ...]
    test_dsn_suffix: Optional[str]
    test_schema_prefix: Optional[str]
    min_version: Optional[int]
    # [full-suite PG 适配 P0-11] 测试 DDL 子集所用生成物快照文件名（meta/schemas/ 下）
    schema_snapshot_name: Optional[str] = None
    # [P0-7] 非默认后端测试期禁止构造的适配器类名（meta.core.sql_adapters 内）
    test_forbidden_adapters: Tuple[str, ...] = ()
    # [P0-7] 非默认后端测试期统计连接的驱动模块名（模块须暴露 connect）
    test_forbidden_drivers: Tuple[str, ...] = ()


BACKEND_PROFILES: Mapping[str, BackendProfile] = MappingProxyType({
    BACKEND_PG: BackendProfile(
        name=BACKEND_PG,
        status=STATUS_SUPPORTED,
        runtime_env=ENV_RUNTIME_BACKEND,
        dsn_env=ENV_RUNTIME_PG_DSN,
        sqlite_path_env=None,
        sqlite_path_env_aliases=(),
        # 由 pg_rls.PG_PROFILE_DEFAULTS 派生别名消费（§3.10 #9 唯一声明处）
        env_defaults=MappingProxyType({
            'TENANT_REQUIRE_CONTEXT': '1',
            'TENANT_SQL_REWRITE': 'off',
        }),
        capabilities=BackendCapabilities(
            isolation_mechanism='rls',
            rls_force=True,
            tenant_context_fail_closed=True,
            transactions=True,
            savepoints=True,
            platform_default_readonly=True,
            advisory_lock=True,
            migration_ddl=True,
            backup_restore=True,
            health_check=True,
            test_isolation='schema',
        ),
        test_backend_env=ENV_TEST_BACKEND,
        test_dsn_env=ENV_TEST_PG_DSN,
        test_dsn_env_aliases=ENV_TEST_PG_DSN_ALIASES,
        test_dsn_suffix='_test',
        test_schema_prefix='t_',
        min_version=MIN_PG_VERSION,
        schema_snapshot_name='generated_schema_pg.sql',
        test_forbidden_adapters=('SQLiteAdapter',),
        test_forbidden_drivers=('sqlite3',),
    ),
    BACKEND_SQLITE: BackendProfile(
        name=BACKEND_SQLITE,
        status=STATUS_RETIRED,  # 过渡期退役 profile（无 RLS，不得 supported，§3.11.1）
        runtime_env=ENV_RUNTIME_BACKEND,
        dsn_env=None,
        sqlite_path_env=ENV_RUNTIME_SQLITE_PATH,
        sqlite_path_env_aliases=ENV_RUNTIME_SQLITE_PATH_ALIASES,
        env_defaults=MappingProxyType({}),
        capabilities=BackendCapabilities(
            isolation_mechanism='row_filter_app_only',
            rls_force=False,
            tenant_context_fail_closed=False,
            transactions=True,
            savepoints=True,
            platform_default_readonly=False,
            advisory_lock=False,
            migration_ddl=True,
            backup_restore=True,
            health_check=True,
            test_isolation='temp_file',
        ),
        test_backend_env=ENV_TEST_BACKEND,
        test_dsn_env=None,
        test_dsn_env_aliases=(),
        test_dsn_suffix=None,
        test_schema_prefix=None,
        min_version=None,
        schema_snapshot_name='generated_schema.sql',
        test_forbidden_adapters=(),
        test_forbidden_drivers=(),
    ),
})


# ---------------------------------------------------------------------------
# 方言差异有界清单（每条必须映射至少一个双后端测试）
# ---------------------------------------------------------------------------

DIALECT_DIFFS: Tuple[Dict[str, Any], ...] = (
    {
        'id': 'placeholder_qmark',
        'sqlite': '? 占位符',
        'pg': '%s 占位符（translate_sql_to_postgres）',
        'impl': 'meta/core/sql_adapters.py::translate_sql_to_postgres',
        'tests': (
            'meta/tests/service/sql/test_dialect_compat_matrix.py::test_placeholder_qmark_both_backends',
        ),
        'removal_phase': 'Phase 5（SQLite 退役后统一 %s）',
    },
    {
        'id': 'placeholder_percent_escape',
        'sqlite': '字面量 % 原样',
        'pg': 'psycopg2 插值下手写字面量 % 需转义为 %%',
        'impl': 'meta/core/sql_adapters.py::translate_sql_to_postgres',
        'tests': (
            'meta/tests/service/sql/test_dialect_compat_matrix.py::test_placeholder_literal_percent_both_backends',
        ),
        'removal_phase': 'Phase 5',
    },
    {
        'id': 'ifnull_coalesce',
        'sqlite': 'IFNULL(a, b)',
        'pg': 'COALESCE(a, b)',
        'impl': 'meta/core/sql_adapters.py::PostgreSQLAdapter.execute',
        'tests': (
            'meta/tests/service/sql/test_dialect_compat_matrix.py::test_ifnull_coalesce_both_backends',
        ),
        'removal_phase': 'Phase 5',
    },
    {
        'id': 'datetime_now',
        'sqlite': "datetime('now')",
        'pg': 'CURRENT_TIMESTAMP（适配器归一为字符串）',
        'impl': 'meta/core/sql_adapters.py::PostgreSQLAdapter.execute',
        'tests': (
            'meta/tests/service/sql/test_dialect_compat_matrix.py::test_datetime_now_both_backends',
        ),
        'removal_phase': 'Phase 5',
    },
    {
        'id': 'insert_or_ignore',
        'sqlite': 'INSERT OR IGNORE INTO ...',
        'pg': 'INSERT INTO ... ON CONFLICT DO NOTHING',
        'impl': 'meta/core/sql_adapters.py::PostgreSQLAdapter._translate_sqlite_insert_or',
        'tests': (
            'meta/tests/service/sql/test_dialect_compat_matrix.py::test_insert_or_ignore_both_backends',
        ),
        'removal_phase': 'Phase 5',
    },
    {
        'id': 'insert_or_replace',
        'sqlite': 'INSERT OR REPLACE INTO ...（删旧插新，可换 id）',
        'pg': 'INSERT INTO ... ON CONFLICT (主键优先) DO UPDATE SET ...（多唯一列跨键冲突不等价，需改显式 ON CONFLICT）',
        'impl': 'meta/core/sql_adapters.py::PostgreSQLAdapter._translate_sqlite_insert_or',
        'tests': (
            'meta/tests/service/sql/test_dialect_compat_matrix.py::test_insert_or_replace_both_backends',
        ),
        'removal_phase': 'Phase 5',
    },
    {
        'id': 'on_conflict_do_update_columns',
        'sqlite': 'ON CONFLICT DO UPDATE SET col = excluded.col 允许裸列',
        'pg': 'SET/WHERE 表达式中裸目标列需表名限定避免与 excluded 混淆',
        'impl': 'meta/core/sql_adapters.py::_pg_qualify_on_conflict_columns',
        'tests': (
            'meta/tests/service/sql/test_dialect_compat_matrix.py::test_on_conflict_do_update_columns_both_backends',
        ),
        'removal_phase': 'Phase 5',
    },
    {
        'id': 'pragma_table_info',
        'sqlite': 'PRAGMA table_info(t)',
        'pg': 'pg_attribute/pg_constraint 查询（适配器内建）',
        'impl': 'meta/core/sql_adapters.py::PostgreSQLAdapter.execute',
        'tests': (
            'meta/tests/service/sql/test_dialect_compat_matrix.py::test_pragma_table_info_both_backends',
        ),
        'removal_phase': 'Phase 5',
    },
    {
        'id': 'rowid_to_id',
        'sqlite': 'rowid 伪列',
        'pg': '主键 id 列',
        'impl': 'meta/core/sql_adapters.py::_pg_rewrite_rowid',
        'tests': (
            'meta/tests/service/sql/test_dialect_compat_matrix.py::test_rowid_both_backends',
        ),
        'removal_phase': 'Phase 5',
    },
    {
        'id': 'group_concat_to_string_agg',
        'sqlite': 'GROUP_CONCAT(expr [, sep])',
        'pg': 'string_agg(CAST(expr AS TEXT), sep)',
        'impl': 'meta/core/sql_adapters.py::_pg_group_concat_sql',
        'tests': (
            'meta/tests/service/sql/test_dialect_compat_matrix.py::test_group_concat_both_backends',
        ),
        'removal_phase': 'Phase 5',
    },
    {
        'id': 'scalar_min_max_to_least_greatest',
        'sqlite': '标量 MIN(a, b) / MAX(a, b)',
        'pg': 'LEAST(a, b) / GREATEST(a, b)',
        'impl': 'meta/core/sql_adapters.py::_pg_rewrite_sqlite_functions',
        'tests': (
            'meta/tests/service/sql/test_dialect_compat_matrix.py::test_scalar_min_max_both_backends',
        ),
        'removal_phase': 'Phase 5',
    },
    {
        'id': 'julianday_to_epoch',
        'sqlite': "JULIANDAY('YYYY-MM-DD')（绝对 Julian Day）",
        'pg': 'EXTRACT(EPOCH ...)/86400.0（epoch 天数，与 SQLite 相差固定偏移，仅差值语义等价）',
        'impl': 'meta/core/sql_adapters.py::_pg_rewrite_sqlite_functions',
        'tests': (
            'meta/tests/service/sql/test_dialect_compat_matrix.py::test_julianday_both_backends',
        ),
        'removal_phase': 'Phase 5',
    },
    {
        'id': 'autoincrement_to_pk_trigger',
        'sqlite': 'INTEGER PRIMARY KEY AUTOINCREMENT（缺省 MAX(id)+1，显式 id 合法）',
        'pg': '普通 PRIMARY KEY + BEFORE INSERT 触发器模拟 MAX(id)+1',
        'impl': 'meta/core/sql_adapters.py::translate_sqlite_ddl_to_postgres',
        'tests': (
            'meta/tests/service/sql/test_dialect_compat_matrix.py::test_ddl_autoincrement_both_backends',
        ),
        'removal_phase': 'Phase 5（新表统一 GENERATED BY DEFAULT AS IDENTITY）',
    },
    {
        'id': 'insert_returning_id_lastrowid',
        'sqlite': 'INSERT 后 cursor.lastrowid',
        'pg': '自动追加 RETURNING id 并回填 lastrowid',
        'impl': 'meta/core/sql_adapters.py::PostgreSQLAdapter._maybe_append_returning_id',
        'tests': (
            'meta/tests/service/sql/test_dialect_compat_matrix.py::test_insert_lastrowid_both_backends',
        ),
        'removal_phase': 'Phase 5',
    },
    {
        'id': 'datetime_value_normalization',
        'sqlite': '日期/时间以 TEXT 返回',
        'pg': 'query() 路径把 datetime/date 对象归一为 SQLite 风格字符串（原始 execute 游标仍为驱动对象）',
        'impl': 'meta/core/sql_adapters.py::_pg_normalize_value',
        'tests': (
            'meta/tests/service/sql/test_dialect_compat_matrix.py::test_datetime_value_normalized_both_backends',
        ),
        'removal_phase': 'Phase 5',
    },
    {
        'id': 'savepoint_error_isolation',
        'sqlite': '单条语句失败不中止事务',
        'pg': '事务内每条语句包 SAVEPOINT，失败 ROLLBACK TO SAVEPOINT 后事务可继续',
        'impl': 'meta/core/sql_adapters.py::PostgreSQLAdapter._run_pg_statement',
        'tests': (
            'meta/tests/service/sql/test_dialect_compat_matrix.py::test_savepoint_error_isolation_both_backends',
        ),
        'removal_phase': 'Phase 5',
    },
    {
        'id': 'strict_type_comparison',
        'sqlite': 'TEXT 与 INTEGER 比较按动态类型宽松处理',
        'pg': '强类型：text = integer 报错（不做翻译，必须修 SQL/参数类型）',
        'impl': 'meta/core/sql_adapters.py::PostgreSQLAdapter.execute（边界，无翻译）',
        'tests': (
            'meta/tests/service/sql/test_dialect_compat_matrix.py::test_strict_type_comparison_boundary_both_backends',
        ),
        'removal_phase': 'Phase 5',
    },
    {
        'id': 'grouping_strictness',
        'sqlite': 'GROUP BY 允许选择未分组/未聚合列',
        'pg': '严格 GroupingError（不做翻译，必须修 SQL）',
        'impl': 'meta/core/sql_adapters.py::PostgreSQLAdapter.execute（边界，无翻译）',
        'tests': (
            'meta/tests/service/sql/test_dialect_compat_matrix.py::test_grouping_strictness_boundary_both_backends',
        ),
        'removal_phase': 'Phase 5',
    },
)

# SQLite 专有词元：供适配器 DDL 翻译 / 迁移兼容检查引用（字面量唯一登记处）
SQLITE_AUTOINCREMENT_TOKEN = 'AUTOINCREMENT'

# 新迁移 PG 兼容检查：命中任一项即拒绝执行（migration_runner 消费）
PG_INCOMPATIBLE_SQL_PATTERNS: Tuple[Tuple[Any, str], ...] = (
    (re.compile(r"\bAUTOINCREMENT\b", re.I), "AUTOINCREMENT"),
    (re.compile(r"\bPRAGMA\b", re.I), "PRAGMA"),
    (re.compile(r"\bsqlite_master\b", re.I), "sqlite_master"),
    (re.compile(r"\bINSERT\s+OR\s+(?:REPLACE|IGNORE)\b", re.I), "INSERT OR REPLACE/IGNORE"),
    (re.compile(r"\bdatetime\s*\(\s*['\"]now['\"]", re.I), "datetime('now')"),
    (re.compile(r"\bstrftime\s*\(", re.I), "strftime()"),
    # [P1-7] PgBouncer transaction pooling 契约：新迁移禁止会话级 SET / advisory lock
    (re.compile(r"^\s*SET\s+(?!LOCAL\b|TRANSACTION\b|CONSTRAINTS\b)", re.I | re.M),
     "session-level SET (use SET LOCAL)"),
    (re.compile(r"\bpg_(?:try_)?advisory_(?:un)?lock(?:_all)?\s*\(", re.I),
     "session-level pg_advisory_lock() (use pg_advisory_xact_lock)"),
)


# ---------------------------------------------------------------------------
# 测试集成：PG 兼容对象清单 / 后端专属模块白名单
# ---------------------------------------------------------------------------

# PG 测试 schema 兼容对象：让仅适配 SQLite 的历史服务 SQL 能在 PG 上跑通。
# 生产 PG 化在 Phase 2/4 收敛；PG_TEST_COMPAT=0 时关闭（strict 模式）。
TEST_COMPAT_OBJECTS: Tuple[Dict[str, str], ...] = (
    {
        'name': 'sqlite_master',
        'backend': BACKEND_PG,
        'kind': 'view',
        'statement': (
            "CREATE OR REPLACE VIEW sqlite_master AS "
            "SELECT CASE c.relkind "
            "WHEN 'r' THEN 'table' WHEN 'p' THEN 'table' "
            "WHEN 'v' THEN 'view' WHEN 'm' THEN 'view' "
            "WHEN 'i' THEN 'index' WHEN 'S' THEN 'trigger' END AS type, "
            "c.relname AS name, "
            "COALESCE(tc.relname, c.relname) AS tbl_name, "
            "c.relname AS rootpage, "
            "CASE WHEN c.relkind IN ('v','m') THEN pg_get_viewdef(c.oid) ELSE NULL END AS sql "
            "FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "LEFT JOIN pg_index ix ON ix.indexrelid = c.oid "
            "LEFT JOIN pg_class tc ON tc.oid = ix.indrelid "
            "WHERE n.nspname = current_schema() "
            "AND c.relkind IN ('r','p','v','m','i') "
            "AND c.relname <> 'sqlite_master'"
        ),
        'reason': '历史服务 SQL 查询 sqlite_master 获取表/视图清单',
    },
    {
        'name': 'json_valid',
        'backend': BACKEND_PG,
        'kind': 'function',
        'statement': (
            "CREATE OR REPLACE FUNCTION json_valid(t text) RETURNS boolean AS $jv$ "
            "BEGIN IF t IS NULL THEN RETURN NULL; END IF; "
            "BEGIN PERFORM t::json; RETURN TRUE; "
            "EXCEPTION WHEN others THEN RETURN FALSE; END; END $jv$ LANGUAGE plpgsql"
        ),
        'reason': 'SQLite json_valid() 校验 JSON 文本',
    },
    {
        'name': 'round(double precision, integer)',
        'backend': BACKEND_PG,
        'kind': 'function',
        'statement': (
            "CREATE OR REPLACE FUNCTION round(double precision, integer) "
            "RETURNS double precision AS $rd$ "
            "SELECT round($1::numeric, $2)::double precision $rd$ LANGUAGE sql IMMUTABLE"
        ),
        'reason': 'SQLite round(REAL, n) 在 PG 需显式 numeric 重载',
    },
    {
        'name': 'json_extract',
        'backend': BACKEND_PG,
        'kind': 'function',
        'statement': (
            "CREATE OR REPLACE FUNCTION json_extract(t text, path text) RETURNS text AS $je$ "
            "DECLARE v jsonb; p text; BEGIN "
            "IF t IS NULL OR path IS NULL THEN RETURN NULL; END IF; "
            "BEGIN v := t::jsonb; EXCEPTION WHEN others THEN RETURN NULL; END; "
            "IF path = '$' THEN RETURN t; END IF; "
            "p := regexp_replace(path, '^\\$\\.', ''); "
            "RETURN v #>> string_to_array(p, '.'); "
            "EXCEPTION WHEN others THEN RETURN NULL; END $je$ LANGUAGE plpgsql IMMUTABLE"
        ),
        'reason': 'SQLite json_extract(text, path) 在 PG 无同名函数',
    },
    {
        'name': 'json_extract(jsonb)',
        'backend': BACKEND_PG,
        'kind': 'function',
        'statement': (
            "CREATE OR REPLACE FUNCTION json_extract(t jsonb, path text) RETURNS text AS $jeb$ "
            "DECLARE p text; BEGIN "
            "IF t IS NULL OR path IS NULL THEN RETURN NULL; END IF; "
            "IF path = '$' THEN RETURN t::text; END IF; "
            "p := regexp_replace(path, '^\\$\\.', ''); "
            "RETURN t #>> string_to_array(p, '.'); "
            "EXCEPTION WHEN others THEN RETURN NULL; END $jeb$ LANGUAGE plpgsql IMMUTABLE"
        ),
        'reason': 'PG jsonb 列调用 json_extract(jsonb, path) 需重载',
    },
    {
        'name': 'json_valid(jsonb)',
        'backend': BACKEND_PG,
        'kind': 'function',
        'statement': (
            "CREATE OR REPLACE FUNCTION json_valid(t jsonb) RETURNS boolean AS $jvb$ "
            "BEGIN IF t IS NULL THEN RETURN NULL; END IF; RETURN TRUE; END $jvb$ LANGUAGE plpgsql IMMUTABLE"
        ),
        'reason': 'PG jsonb 列调用 json_valid(jsonb) 需重载',
    },
)

# 后端专属模块白名单：新增带后端专有逻辑的模块必须在此登记（spec §3.10 #16）
BACKEND_SPECIFIC_MODULE_ALLOWLIST: Tuple[Dict[str, str], ...] = (
    {
        'module': 'meta.core.pg_rls',
        'backend': BACKEND_PG,
        'reason': 'PG 角色/策略/GUC/白名单/版本下限契约',
    },
    {
        'module': 'meta.tests.pg_test_provider',
        'backend': BACKEND_PG,
        'reason': 'PG 测试隔离 provider：每用例 schema、种子模板克隆、兼容对象与孤儿 schema 清扫',
    },
    {
        'module': 'meta.tools.pg_readiness_report',
        'backend': BACKEND_PG,
        'reason': 'PG 迁移就绪度报告与 --check 漂移门禁',
    },
    {
        'module': 'meta.core.pg_ops',
        'backend': BACKEND_PG,
        'reason': 'PG 备份/恢复/健康检查/恢复演练运维分派',
    },
)

# 各后端就绪测试套件白名单（spec §3.12 #8 / 适配清单 P0-10）：
# --db=<backend> 只允许运行该后端的白名单文件，其余套件显式报错并标注
# ``<backend>_unsupported``，禁止静默跳过造成假绿；未登记后端默认空集。
TEST_READY_FILES: Mapping[str, Tuple[str, ...]] = MappingProxyType({
    BACKEND_PG: (
        'meta/tests/_yaml_driver/test_yaml_driven_constraints.py',
        'meta/tests/api/test_action_api.py',
        'meta/tests/api/test_action_evaluate_batch.py',
        'meta/tests/api/test_agent_api.py',
        'meta/tests/api/test_alternative_key_lookup_api.py',
        'meta/tests/api/test_api_action_contract.py',
        'meta/tests/api/test_api_smoke_tests.py',
        'meta/tests/api/test_audit_api_contract.py',
        'meta/tests/api/test_audit_api_endpoints.py',
        'meta/tests/api/test_audit_management_api.py',
        'meta/tests/api/test_auth_api_granular.py',
        'meta/tests/api/test_auth_api_optimized.py',
        'meta/tests/api/test_bo_action_api_openapi.py',
        'meta/tests/api/test_bo_api_openapi.py',
        'meta/tests/api/test_bo_framework_display_name_api.py',
        'meta/tests/api/test_bo_list_available_actions.py',
        'meta/tests/api/test_bo_validate_api.py',
        'meta/tests/api/test_collab_all.py',
        'meta/tests/api/test_configuration_api.py',
        'meta/tests/api/test_data_permission_api.py',
        'meta/tests/api/test_doc_flow_api.py',
        'meta/tests/api/test_duplicate_check_api.py',
        'meta/tests/api/test_equipment_runtime_api.py',
        'meta/tests/api/test_expense_metadata_contract.py',
        'meta/tests/api/test_export_import_api.py',
        'meta/tests/api/test_field_policies_api.py',
        'meta/tests/api/test_generic_api_mode.py',
        'meta/tests/api/test_helpdesk_metadata_contract.py',
        'meta/tests/api/test_hu_seal_api.py',
        'meta/tests/api/test_integration_api.py',
        'meta/tests/api/test_integration_options_api.py',
        'meta/tests/api/test_inventory_atp_api.py',
        'meta/tests/api/test_item_barcode_api.py',
        'meta/tests/api/test_item_style_api.py',
        'meta/tests/api/test_lint_ui_config.py',
        'meta/tests/api/test_m8_api.py',
        'meta/tests/api/test_management_dimension_api.py',
        'meta/tests/api/test_meta_enum_all.py',
        'meta/tests/api/test_meta_utility_routes_api.py',
        'meta/tests/api/test_object_meta_all.py',
        'meta/tests/api/test_owner_transfer_api.py',
        'meta/tests/api/test_permission_dimension_api.py',
        'meta/tests/api/test_permission_rule_all.py',
        'meta/tests/api/test_pricing_api.py',
        'meta/tests/api/test_print_api.py',
        'meta/tests/api/test_quality_inspection_api.py',
        'meta/tests/api/test_rebate_api.py',
        'meta/tests/api/test_retail_api.py',
        'meta/tests/api/test_retail_api_contract.py',
        'meta/tests/api/test_retail_day_close_api.py',
        'meta/tests/api/test_retail_member_lookup_api.py',
        'meta/tests/api/test_retail_prices_api.py',
        'meta/tests/api/test_retail_return_api.py',
        'meta/tests/api/test_revision_api.py',
        'meta/tests/api/test_rule_hold_api.py',
        'meta/tests/api/test_scheduler_api.py',
        'meta/tests/api/test_self_help_api.py',
        'meta/tests/api/test_sourcing_api.py',
        'meta/tests/api/test_state_api_and_formula.py',
        'meta/tests/api/test_stats_api.py',
        'meta/tests/api/test_task_api.py',
        'meta/tests/api/test_task_decision_api.py',
        'meta/tests/api/test_ui_helpdesk_contracts.py',
        'meta/tests/api/test_ui_meta_all.py',
        'meta/tests/api/test_ui_meta_list_views.py',
        'meta/tests/api/test_ui_meta_unit_all.py',
        'meta/tests/api/test_value_help_api.py',
        'meta/tests/api/test_workflow_api.py',
        'meta/tests/architecture/test_case_executor_registry.py',
        'meta/tests/architecture/test_declaration_nested_validation.py',
        'meta/tests/architecture/test_domain_ratchet_guard.py',
        'meta/tests/architecture/test_frontend_layering_guard.py',
        'meta/tests/architecture/test_generic_layer_boundary.py',
        'meta/tests/architecture/test_hcm_menu_coverage.py',
        'meta/tests/architecture/test_layer_write_boundaries.py',
        'meta/tests/architecture/test_numbering_declarations.py',
        'meta/tests/architecture/test_permission_single_source.py',
        'meta/tests/architecture/test_pii_metadata_guard.py',
        'meta/tests/architecture/test_rule_data_config_audit_paths_d5.py',
        'meta/tests/architecture/test_rule_data_config_guards.py',
        'meta/tests/architecture/test_rule_test_matrix_guards.py',
        'meta/tests/architecture/test_self_service_contract.py',
        'meta/tests/architecture/test_serial_number_lazy_tables.py',
        'meta/tests/architecture/test_task_kind_governance.py',
        'meta/tests/architecture/test_tenant_config_layering_guards.py',
        'meta/tests/architecture/test_ui_view_config_schema.py',
        'meta/tests/auth/test_token_service.py',
        'meta/tests/bo/test_formula_bo.py',
        'meta/tests/core/test_aggregate_projection.py',
        'meta/tests/core/test_analytics_query_builder.py',
        'meta/tests/core/test_approval_flow.py',
        'meta/tests/core/test_approval_request_flow.py',
        'meta/tests/core/test_asset_rule_params.py',
        'meta/tests/core/test_association_engine_dispatch.py',
        'meta/tests/core/test_association_engine_sql.py',
        'meta/tests/core/test_association_expander.py',
        'meta/tests/core/test_async_interceptor_engine.py',
        'meta/tests/core/test_batch_runner.py',
        'meta/tests/core/test_change_event_emitter.py',
        'meta/tests/core/test_child_task.py',
        'meta/tests/core/test_derived_rollup.py',
        'meta/tests/core/test_descendant_subquery.py',
        'meta/tests/core/test_dimension_mapping_position.py',
        'meta/tests/core/test_doc_flow_mapping_hooks.py',
        'meta/tests/core/test_doc_transform.py',
        'meta/tests/core/test_event_outbox_emit.py',
        'meta/tests/core/test_field_freeze.py',
        'meta/tests/core/test_fulfillment_qty_materializer.py',
        'meta/tests/core/test_fulfillment_reconcile.py',
        'meta/tests/core/test_json_contract.py',
        'meta/tests/core/test_menu_bo_linker.py',
        'meta/tests/core/test_orphan_tx_detector.py',
        'meta/tests/core/test_outbound_pipeline.py',
        'meta/tests/core/test_permission_grant_resolver.py',
        'meta/tests/core/test_posting_stage.py',
        'meta/tests/core/test_qty_counter.py',
        'meta/tests/core/test_query_plan_cache.py',
        'meta/tests/core/test_reversal_profiles.py',
        'meta/tests/core/test_rule_dispatcher.py',
        'meta/tests/core/test_service_executor.py',
        'meta/tests/core/test_settlement_summary.py',
        'meta/tests/core/test_sql_paging.py',
        'meta/tests/core/test_sql_predicates.py',
        'meta/tests/core/test_sql_slow_query_logger.py',
        'meta/tests/core/test_task_kind_profile.py',
        'meta/tests/core/test_tolerance.py',
        'meta/tests/core/test_upsert_children.py',
        'meta/tests/core/test_work_calendar.py',
        'meta/tests/declaration/test_action_declaration.py',
        'meta/tests/declaration/test_audit_declaration.py',
        'meta/tests/declaration/test_b5_seed_closure.py',
        'meta/tests/declaration/test_declaration_consumers.py',
        'meta/tests/declaration/test_declaration_gate.py',
        'meta/tests/declaration/test_declaration_gate_approval.py',
        'meta/tests/declaration/test_declaration_gate_secret_scan.py',
        'meta/tests/declaration/test_declaration_loader.py',
        'meta/tests/declaration/test_declaration_references.py',
        'meta/tests/declaration/test_declaration_set.py',
        'meta/tests/declaration/test_doc_effect_declarations.py',
        'meta/tests/declaration/test_migration_rollback_declaration.py',
        'meta/tests/declaration/test_rule_declaration_wiring.py',
        'meta/tests/declaration/test_supplier_lifecycle_declarations.py',
        'meta/tests/declaration/test_transition_declarations.py',
        'meta/tests/declaration/test_work_order_detail_actions.py',
        'meta/tests/e2e/test_retail_full_flow_e2e.py',
        'meta/tests/ecommerce/test_channel_inventory_sync.py',
        'meta/tests/ecommerce/test_channel_rule_service.py',
        'meta/tests/ecommerce/test_ecommerce_after_sale_service.py',
        'meta/tests/ecommerce/test_ecommerce_api.py',
        'meta/tests/ecommerce/test_ecommerce_c4_t3.py',
        'meta/tests/ecommerce/test_ecommerce_channel_metadata_contract.py',
        'meta/tests/ecommerce/test_ecommerce_delivery_restriction.py',
        'meta/tests/ecommerce/test_ecommerce_p2_api.py',
        'meta/tests/ecommerce/test_ecommerce_services.py',
        'meta/tests/ecommerce/test_ecommerce_settlement_metadata_contract.py',
        'meta/tests/ecommerce/test_ecommerce_settlement_service.py',
        'meta/tests/ecommerce/test_ecommerce_ssot_guard.py',
        'meta/tests/factories/tests/test_factories_phase1.py',
        'meta/tests/generated/test_rule_matrix_top_domains.py',
        'meta/tests/import_export/test_export_filename_v320.py',
        'meta/tests/import_export/test_import_template.py',
        'meta/tests/integration/test_benefit_p0_flow.py',
        'meta/tests/integration/test_integration_scenarios.py',
        'meta/tests/interceptors/test_cascade_interceptor_detailed.py',
        'meta/tests/interceptors/test_persistence_interceptor_detailed.py',
        'meta/tests/interceptors/test_validation_interceptors.py',
        'meta/tests/m8/test_m81_valuehelp.py',
        'meta/tests/m8/test_m82_nested_dsl.py',
        'meta/tests/m8/test_m83_aggregate.py',
        'meta/tests/m8/test_m84_reverse_expand.py',
        'meta/tests/m8/test_m85_etag.py',
        'meta/tests/m8/test_m86_custom_order.py',
        'meta/tests/m8/test_m8_e2e.py',
        'meta/tests/metadata/test_metadata_validators.py',
        'meta/tests/omni/test_omni_after_sale_extensions.py',
        'meta/tests/omni/test_omni_agent_intake.py',
        'meta/tests/omni/test_omni_atp_service.py',
        'meta/tests/omni/test_omni_e2e_regression.py',
        'meta/tests/omni/test_omni_member_api.py',
        'meta/tests/omni/test_omni_member_attribution_service.py',
        'meta/tests/omni/test_omni_member_consent_service.py',
        'meta/tests/omni/test_omni_member_growth_service.py',
        'meta/tests/omni/test_omni_member_m1_metadata_contract.py',
        'meta/tests/omni/test_omni_member_metadata_contract.py',
        'meta/tests/omni/test_omni_member_resolve_api.py',
        'meta/tests/omni/test_omni_member_resolve_service.py',
        'meta/tests/omni/test_omni_member_service.py',
        'meta/tests/omni/test_omni_order_flow_service.py',
        'meta/tests/omni/test_omni_order_rule_service.py',
        'meta/tests/omni/test_omni_pickup_service.py',
        'meta/tests/omni/test_omni_policy_metadata_contract.py',
        'meta/tests/omni/test_omni_policy_service.py',
        'meta/tests/omni/test_omni_profile_api.py',
        'meta/tests/omni/test_omni_promise_service.py',
        'meta/tests/omni/test_omni_read_model_api.py',
        'meta/tests/omni/test_omni_read_model_service.py',
        'meta/tests/omni/test_omni_read_model_views.py',
        'meta/tests/omni/test_omni_routing_dry_run.py',
        'meta/tests/omni/test_omni_routing_service.py',
        'meta/tests/omni/test_omni_rule_engine.py',
        'meta/tests/omni/test_omni_rule_management.py',
        'meta/tests/omni/test_omni_rule_type_contract.py',
        'meta/tests/omni/test_omni_ssot_guard.py',
        'meta/tests/omni/test_omni_validate_rule.py',
        'meta/tests/permission/test_phase14_cache_rebac.py',
        'meta/tests/permission_matrix/test_annotation_permission.py',
        'meta/tests/post_v2_1/audit_help/test_audit_translation.py',
        'meta/tests/post_v2_1/audit_help/test_audit_tx_trace_v2_1.py',
        'meta/tests/post_v2_1/audit_help/test_debug_hooks_v4.py',
        'meta/tests/post_v2_1/audit_help/test_help_drawer_iframe.py',
        'meta/tests/post_v2_1/audit_help/test_help_drawer_shortcut.py',
        'meta/tests/post_v2_1/audit_help/test_help_user_menu.py',
        'meta/tests/post_v2_1/audit_help/test_owner_chain_v2_1.py',
        'meta/tests/post_v2_1/cascade/test_cascade_bug_v013.py',
        'meta/tests/post_v2_1/cascade/test_cascade_bug_v014.py',
        'meta/tests/post_v2_1/cascade/test_cascade_e2e.py',
        'meta/tests/post_v2_1/frontend/test_frontend_bug_v015_detail.py',
        'meta/tests/post_v2_1/frontend/test_frontend_bug_v015_list.py',
        'meta/tests/post_v2_1/import_export/test_annotation_cascade_v2_1.py',
        'meta/tests/post_v2_1/import_export/test_cascade_v2_1.py',
        'meta/tests/post_v2_1/import_export/test_export_column_order_v2_1.py',
        'meta/tests/post_v2_1/import_export/test_export_filename_v3_24.py',
        'meta/tests/post_v2_1/import_export/test_export_operation_mode_v2_1.py',
        'meta/tests/post_v2_1/import_export/test_export_owner_id_v2_1.py',
        'meta/tests/post_v2_1/import_export/test_import_deep_delete_order.py',
        'meta/tests/post_v2_1/import_export/test_import_force_cascade_v2_1.py',
        'meta/tests/post_v2_1/import_export/test_import_force_override_v2_1.py',
        'meta/tests/post_v2_1/integration/test_e2e_v2_1_browser_bug_v015.py',
        'meta/tests/post_v2_1/integration/test_e2e_v2_1_integration_async.py',
        'meta/tests/post_v2_1/integration/test_e2e_v2_1_integration_audit.py',
        'meta/tests/post_v2_1/integration/test_e2e_v2_1_integration_force.py',
        'meta/tests/post_v2_1/integration/test_e2e_v2_1_integration_rbac.py',
        'meta/tests/post_v2_1/permission/test_h15_2_child_object_types.py',
        'meta/tests/post_v2_1/permission/test_h15_2_graceful_export.py',
        'meta/tests/post_v2_1/permission/test_h15_2_selectedmulti_initial.py',
        'meta/tests/post_v2_1/permission/test_h15_3_global_button_perm.py',
        'meta/tests/post_v2_1/permission/test_h15_3_import_rbac.py',
        'meta/tests/post_v2_1/permission/test_thread_local_user_h15_2.py',
        'meta/tests/post_v2_1/permission/test_write_scope_denied_v2_1.py',
        'meta/tests/post_v2_1/permission/test_write_scope_v2_1_5.py',
        'meta/tests/post_v2_1/permission/test_write_scope_v2_1_6_9.py',
        'meta/tests/service/2026/test_2026_08_28_org_function_service.py',
        'meta/tests/service/absence/test_absence_accrual_service.py',
        'meta/tests/service/absence/test_absence_batch_ops_service.py',
        'meta/tests/service/absence/test_absence_calc_service.py',
        'meta/tests/service/absence/test_absence_eligibility_service.py',
        'meta/tests/service/absence/test_absence_reason_reference.py',
        'meta/tests/service/action/test_action_dispatcher.py',
        'meta/tests/service/action/test_action_executor_validation_integration.py',
        'meta/tests/service/action/test_action_kernel.py',
        'meta/tests/service/action/test_action_metamodel.py',
        'meta/tests/service/action/test_action_models.py',
        'meta/tests/service/action/test_action_policy.py',
        'meta/tests/service/action/test_action_policy_fields.py',
        'meta/tests/service/activity/test_activity_due_reminder.py',
        'meta/tests/service/activity/test_activity_log.py',
        'meta/tests/service/activity/test_activity_timeline_service.py',
        'meta/tests/service/actor/test_actor_directory.py',
        'meta/tests/service/aggregate/test_aggregate_manager.py',
        'meta/tests/service/aggregate/test_aggregate_redundancy.py',
        'meta/tests/service/aggregate/test_aggregate_refresh_integration.py',
        'meta/tests/service/alert/test_alert_service.py',
        'meta/tests/service/alert/test_alert_service_bridge.py',
        'meta/tests/service/allocation/test_allocation_allocate.py',
        'meta/tests/service/allocation/test_allocation_by_rule.py',
        'meta/tests/service/allocation/test_allocation_plan.py',
        'meta/tests/service/amount/test_amount_kernel_golden.py',
        'meta/tests/service/amount/test_amount_trace.py',
        'meta/tests/service/analytics/test_analytics_aggregation.py',
        'meta/tests/service/analytics/test_analytics_p0_adaptation.py',
        'meta/tests/service/analytics/test_analytics_p1_adaptation.py',
        'meta/tests/service/app/test_app_dependency.py',
        'meta/tests/service/app/test_app_loader.py',
        'meta/tests/service/app/test_app_package.py',
        'meta/tests/service/app/test_app_registry.py',
        'meta/tests/service/approval/test_approval_condition_mode.py',
        'meta/tests/service/approval/test_approval_flow_all.py',
        'meta/tests/service/architecture/test_architecture_preview_optimization.py',
        'meta/tests/service/aspect/test_aspect_resolution.py',
        'meta/tests/service/asset/test_asset_card_handlers.py',
        'meta/tests/service/asset/test_asset_spec_contract.py',
        'meta/tests/service/assignment/test_assignment_package_service.py',
        'meta/tests/service/association/test_association_interceptor.py',
        'meta/tests/service/association/test_association_multi_hop.py',
        'meta/tests/service/association/test_association_service.py',
        'meta/tests/service/async/test_async_audit_writer.py',
        'meta/tests/service/async/test_async_audit_writer_comprehensive.py',
        'meta/tests/service/attendance/test_attendance_approval_service.py',
        'meta/tests/service/attendance/test_attendance_comp_time_service.py',
        'meta/tests/service/attendance/test_attendance_daily_result_calculator.py',
        'meta/tests/service/attendance/test_attendance_exception_appeal.py',
        'meta/tests/service/attendance/test_attendance_group_service.py',
        'meta/tests/service/attendance/test_attendance_makeup_service.py',
        'meta/tests/service/attendance/test_attendance_overtime_service.py',
        'meta/tests/service/attendance/test_attendance_payroll_export_service.py',
        'meta/tests/service/attendance/test_attendance_period_summary_service.py',
        'meta/tests/service/attendance/test_attendance_punch_service.py',
        'meta/tests/service/attendance/test_attendance_schedule_generator.py',
        'meta/tests/service/attendance/test_attendance_shift_swap_service.py',
        'meta/tests/service/attribute/test_attribute_dictionary.py',
        'meta/tests/service/attribute/test_attribute_promotion.py',
        'meta/tests/service/attribute/test_attribute_provider.py',
        'meta/tests/service/attribute/test_attribute_type_spec_contracts.py',
        'meta/tests/service/audit/test_audit_category_level.py',
        'meta/tests/service/audit/test_audit_compliance.py',
        'meta/tests/service/audit/test_audit_contracts.py',
        'meta/tests/service/audit/test_audit_integration.py',
        'meta/tests/service/audit/test_audit_interceptor_comprehensive.py',
        'meta/tests/service/audit/test_audit_interceptor_unified.py',
        'meta/tests/service/audit/test_audit_labels.py',
        'meta/tests/service/audit/test_audit_log_create_batch.py',
        'meta/tests/service/audit/test_audit_masking.py',
        'meta/tests/service/audit/test_audit_p1_p2_fix.py',
        'meta/tests/service/audit/test_audit_retry_worker_obs_g.py',
        'meta/tests/service/audit/test_audit_v1_permission_h1.py',
        'meta/tests/service/audit/test_rule_config_active_change_audit_d5.py',
        'meta/tests/service/auth/test_auth_helpers_eng.py',
        'meta/tests/service/auth/test_auth_middleware.py',
        'meta/tests/service/backfill/test_backfill_employment_assignment.py',
        'meta/tests/service/batch/test_batch_attribute_values.py',
        'meta/tests/service/batch/test_batch_eligibility_ssot.py',
        'meta/tests/service/batch/test_batch_guard_interceptor.py',
        'meta/tests/service/batch/test_batch_trace.py',
        'meta/tests/service/behavior/test_behavior_control.py',
        'meta/tests/service/benefit/test_benefit_contribution_service.py',
        'meta/tests/service/benefit/test_benefit_eligibility_service.py',
        'meta/tests/service/benefit/test_benefit_enrollment_service.py',
        'meta/tests/service/benefit/test_benefit_plan_service.py',
        'meta/tests/service/benefit/test_benefit_rate_service.py',
        'meta/tests/service/billing/test_billing_plan_service.py',
        'meta/tests/service/billing/test_billing_plan_trigger.py',
        'meta/tests/service/bo/test_bo_action_contract.py',
        'meta/tests/service/bo/test_bo_action_governance.py',
        'meta/tests/service/bo/test_bo_capabilities.py',
        'meta/tests/service/bo/test_bo_categories.py',
        'meta/tests/service/bo/test_bo_completeness.py',
        'meta/tests/service/bo/test_bo_framework_display_name.py',
        'meta/tests/service/bo/test_bo_status_event.py',
        'meta/tests/service/bo/test_bo_status_interceptor.py',
        'meta/tests/service/bom/test_bom_scenario_data.py',
        'meta/tests/service/boundary/test_boundary_conditions.py',
        'meta/tests/service/bug/test_bug_v008_fk_sections.py',
        'meta/tests/service/business/test_business_key_service.py',
        'meta/tests/service/cache/test_cache_monitor.py',
        'meta/tests/service/capability/test_capability_layer_lint.py',
        'meta/tests/service/cascade/test_cascade_service.py',
        'meta/tests/service/case/test_case_actions.py',
        'meta/tests/service/case/test_case_approval.py',
        'meta/tests/service/case/test_case_delivery_discrepancy.py',
        'meta/tests/service/case/test_case_kernel.py',
        'meta/tests/service/case/test_case_overdue.py',
        'meta/tests/service/case/test_case_p1_ui.py',
        'meta/tests/service/case/test_case_remediation_task.py',
        'meta/tests/service/case/test_case_service_grc.py',
        'meta/tests/service/case/test_case_ui_contracts.py',
        'meta/tests/service/case/test_helpdesk_service.py',
        'meta/tests/service/case/test_kb_article.py',
        'meta/tests/service/change/test_change_event_dispatch_all.py',
        'meta/tests/service/change/test_change_notification_config.py',
        'meta/tests/service/change/test_change_request_apply.py',
        'meta/tests/service/change/test_change_request_cancel.py',
        'meta/tests/service/change/test_change_request_decision.py',
        'meta/tests/service/change/test_change_request_schema.py',
        'meta/tests/service/cleanup/test_cleanup_integrity.py',
        'meta/tests/service/collab/test_collab_dangling.py',
        'meta/tests/service/collab/test_collab_policy.py',
        'meta/tests/service/collaboration/test_collaboration_port.py',
        'meta/tests/service/commitment/test_commitment_service.py',
        'meta/tests/service/compliance/test_compliance_record_service.py',
        'meta/tests/service/computation/test_computation_aggregation.py',
        'meta/tests/service/computation/test_computation_by_semantics.py',
        'meta/tests/service/computed/test_computed_fields.py',
        'meta/tests/service/computed/test_computed_subqueries_matrix.py',
        'meta/tests/service/concurrency/test_concurrency_policy.py',
        'meta/tests/service/concurrency/test_concurrency_safety.py',
        'meta/tests/service/condition/test_condition_permission_service.py',
        'meta/tests/service/config/test_config_integration.py',
        'meta/tests/service/config/test_config_rule.py',
        'meta/tests/service/configuration/test_configuration_match.py',
        'meta/tests/service/configuration/test_configuration_materialize_inert.py',
        'meta/tests/service/configuration/test_configuration_price.py',
        'meta/tests/service/consignment/test_consignment_advice_export.py',
        'meta/tests/service/consignment/test_consignment_consumption.py',
        'meta/tests/service/consignment/test_consignment_guards.py',
        'meta/tests/service/consignment/test_consignment_receipt_identity.py',
        'meta/tests/service/consignment/test_consignment_settlement_match.py',
        'meta/tests/service/consistency/test_consistency_guard.py',
        'meta/tests/service/constraint/test_constraint_validation_interceptor.py',
        'meta/tests/service/container/test_container_rules.py',
        'meta/tests/service/context/test_context_injection_ratchet.py',
        'meta/tests/service/control/test_control_parameter_tenant.py',
        'meta/tests/service/core/test_core_models.py',
        'meta/tests/service/core/test_core_services_contracts.py',
        'meta/tests/service/cpq/test_cpq_guards.py',
        'meta/tests/service/cross/test_cross_domain_relation_perm.py',
        'meta/tests/service/currency/test_currency.py',
        'meta/tests/service/currency/test_currency_convert.py',
        'meta/tests/service/currency/test_currency_rate_guard.py',
        'meta/tests/service/customer/test_customer_consignment_actions_registered.py',
        'meta/tests/service/customer/test_customer_consignment_balance.py',
        'meta/tests/service/customer/test_customer_consignment_consumption.py',
        'meta/tests/service/customer/test_customer_consignment_guard.py',
        'meta/tests/service/customer/test_customer_consignment_invoice_flow.py',
        'meta/tests/service/customer/test_customer_invoice_actions_all.py',
        'meta/tests/service/customer/test_customer_invoice_amount_schedule_all.py',
        'meta/tests/service/customer/test_customer_invoice_billing.py',
        'meta/tests/service/customer/test_customer_invoice_declaration_all.py',
        'meta/tests/service/customer/test_customer_invoice_guard.py',
        'meta/tests/service/customer/test_customer_invoice_lineage.py',
        'meta/tests/service/customer/test_customer_invoice_lines.py',
        'meta/tests/service/customer/test_customer_invoice_posting.py',
        'meta/tests/service/customer/test_customer_sales_org.py',
        'meta/tests/service/data/test_data_permission_interceptor.py',
        'meta/tests/service/data/test_data_permission_or_of_and_v1230.py',
        'meta/tests/service/data/test_data_permission_service.py',
        'meta/tests/service/data/test_data_quality.py',
        'meta/tests/service/data/test_data_scope_dimension_activation.py',
        'meta/tests/service/date/test_date_format_service.py',
        'meta/tests/service/db/test_db_path.py',
        'meta/tests/service/decision/test_decision_effect.py',
        'meta/tests/service/declarative/test_declarative_config.py',
        'meta/tests/service/declarative/test_declarative_guard.py',
        'meta/tests/service/declarative/test_declarative_write_paths.py',
        'meta/tests/service/default/test_default_rule_integration.py',
        'meta/tests/service/deletion/test_deletion_blocked_audit.py',
        'meta/tests/service/deletion/test_deletion_policy_restrict_on.py',
        'meta/tests/service/deletion/test_deletion_service.py',
        'meta/tests/service/delivery/test_delivery_action_service.py',
        'meta/tests/service/delivery/test_delivery_change.py',
        'meta/tests/service/delivery/test_delivery_lifecycle.py',
        'meta/tests/service/delivery/test_delivery_slot_service.py',
        'meta/tests/service/delivery/test_delivery_transit.py',
        'meta/tests/service/delivery/test_delivery_watermark.py',
        'meta/tests/service/demand/test_demand_allocation_schema.py',
        'meta/tests/service/demand/test_demand_trace_service.py',
        'meta/tests/service/deployment/test_deployment_units.py',
        'meta/tests/service/derivation/test_derivation.py',
        'meta/tests/service/detail/test_detail_derivation_samples.py',
        'meta/tests/service/dev/test_dev_login_prod.py',
        'meta/tests/service/device/test_device_event_ingest_service.py',
        'meta/tests/service/device/test_device_signal_mapping_service.py',
        'meta/tests/service/dim/test_dim_scope_bizkey.py',
        'meta/tests/service/dim/test_dim_scope_conflict.py',
        'meta/tests/service/dimension/test_dimension_scope_and_visibility_v105.py',
        'meta/tests/service/display/test_display_name_service.py',
        'meta/tests/service/doc_flow/test_doc_flow_compensation_adapter.py',
        'meta/tests/service/doc_flow/test_doc_flow_edges_all.py',
        'meta/tests/service/doc_flow/test_doc_flow_m5_acceptance.py',
        'meta/tests/service/doc_flow/test_doc_flow_registry_all.py',
        'meta/tests/service/doc_flow/test_doc_flow_service.py',
        'meta/tests/service/doc_flow/test_doc_flow_shared_helper.py',
        'meta/tests/service/doc_flow/test_doc_flow_trace.py',
        'meta/tests/service/document/test_document_lifecycle_all.py',
        'meta/tests/service/document/test_document_service_all.py',
        'meta/tests/service/effects/test_effects_loader.py',
        'meta/tests/service/employee/test_employee_compliance_service.py',
        'meta/tests/service/employee/test_employee_mobility_service.py',
        'meta/tests/service/employee/test_employee_service.py',
        'meta/tests/service/enrichment/test_enrichment_fk_display_format.py',
        'meta/tests/service/enum/test_enum_protection_interceptor.py',
        'meta/tests/service/enum/test_enum_protection_matrix.py',
        'meta/tests/service/equipment/test_equipment_group_runtime_service.py',
        'meta/tests/service/equipment/test_equipment_kind_compat.py',
        'meta/tests/service/equipment/test_equipment_runtime_service.py',
        'meta/tests/service/equipment/test_equipment_status_service.py',
        'meta/tests/service/error/test_error_contract.py',
        'meta/tests/service/excel/test_excel_design_system.py',
        'meta/tests/service/excel/test_excel_format.py',
        'meta/tests/service/exchangeable/test_exchangeable_declaration.py',
        'meta/tests/service/external/test_external_document_number.py',
        'meta/tests/service/external/test_external_worker_account.py',
        'meta/tests/service/external/test_external_worker_classification_service.py',
        'meta/tests/service/external/test_external_worker_settlement.py',
        'meta/tests/service/f1/test_f1_governance_contracts.py',
        'meta/tests/service/f1/test_f1_party_relation_display_target.py',
        'meta/tests/service/f1/test_f1_party_view_facets.py',
        'meta/tests/service/f2/test_f2_party_code_key_template.py',
        'meta/tests/service/f2/test_f2_party_relation.py',
        'meta/tests/service/f4/test_f4_address_library.py',
        'meta/tests/service/f4/test_f4_region_dictionary.py',
        'meta/tests/service/feature/test_feature_flags_eng.py',
        'meta/tests/service/field/test_field_history.py',
        'meta/tests/service/field/test_field_masking.py',
        'meta/tests/service/field/test_field_metadata_yaml.py',
        'meta/tests/service/field/test_field_policy_interceptor.py',
        'meta/tests/service/field/test_field_policy_role.py',
        'meta/tests/service/field/test_field_set.py',
        'meta/tests/service/filter/test_filter_field_semantics.py',
        'meta/tests/service/filter/test_filter_service.py',
        'meta/tests/service/fk/test_fk_detail_target_bo.py',
        'meta/tests/service/formula/test_formula_all.py',
        'meta/tests/service/friendly/test_friendly_condition.py',
        'meta/tests/service/fulfillment/test_fulfillment_action_declarations.py',
        'meta/tests/service/fulfillment/test_fulfillment_actions.py',
        'meta/tests/service/fulfillment/test_fulfillment_orchestration.py',
        'meta/tests/service/fulfillment/test_fulfillment_order_line_service.py',
        'meta/tests/service/fulfillment/test_fulfillment_routing.py',
        'meta/tests/service/fulfillment/test_fulfillment_sourcing.py',
        'meta/tests/service/generic/test_generic_action.py',
        'meta/tests/service/gig/test_gig_opportunity_service.py',
        'meta/tests/service/graphql/test_graphql_poc.py',
        'meta/tests/service/graphql/test_graphql_sdl_consistency.py',
        'meta/tests/service/grayscale/test_grayscale_rollout_p12.py',
        'meta/tests/service/guard/test_org_scope_single_source.py',
        'meta/tests/service/hcm/test_hcm_downstream_contracts.py',
        'meta/tests/service/headcount/test_headcount_check_service.py',
        'meta/tests/service/hierarchy/test_hierarchy_path_service.py',
        'meta/tests/service/hire/test_hire_flow.py',
        'meta/tests/service/holiday/test_holiday_calendar_service.py',
        'meta/tests/service/hu/test_hu_cross_org_serial.py',
        'meta/tests/service/hu/test_hu_events_all.py',
        'meta/tests/service/hu/test_hu_gates_all.py',
        'meta/tests/service/hu/test_hu_hardening_all.py',
        'meta/tests/service/hu/test_hu_links_posting_all.py',
        'meta/tests/service/hu/test_hu_reservation_all.py',
        'meta/tests/service/hu/test_hu_ship_align_all.py',
        'meta/tests/service/i18n/test_i18n_service.py',
        'meta/tests/service/import/test_import_barcode_resolution.py',
        'meta/tests/service/import/test_import_export_n1_optimization.py',
        'meta/tests/service/instance/test_instance_display_name_20261013.py',
        'meta/tests/service/integration/test_integration_connection_peer.py',
        'meta/tests/service/integration/test_integration_connection_policy.py',
        'meta/tests/service/integration/test_integration_connection_security_fields.py',
        'meta/tests/service/integration/test_integration_delivery_stats.py',
        'meta/tests/service/integration/test_integration_metadata_consistency.py',
        'meta/tests/service/integration/test_integration_route.py',
        'meta/tests/service/integration/test_integration_route_evaluator.py',
        'meta/tests/service/integration/test_integration_route_loader.py',
        'meta/tests/service/integration/test_integration_route_trace.py',
        'meta/tests/service/interceptors/test_interceptors_unit.py',
        'meta/tests/service/internal/test_internal_iso_all.py',
        'meta/tests/service/internal/test_internal_trade_ssot.py',
        'meta/tests/service/inventory/test_inventory_atp.py',
        'meta/tests/service/inventory/test_inventory_count_service.py',
        'meta/tests/service/inventory/test_inventory_count_variance_task.py',
        'meta/tests/service/inventory/test_inventory_counting_freeze.py',
        'meta/tests/service/inventory/test_inventory_inv2_invariants.py',
        'meta/tests/service/inventory/test_inventory_posting.py',
        'meta/tests/service/inventory/test_inventory_receipt_bridge.py',
        'meta/tests/service/inventory/test_inventory_segment_posting.py',
        'meta/tests/service/inventory/test_inventory_transfer_bridge.py',
        'meta/tests/service/invoice/test_invoice_pricing_adapter.py',
        'meta/tests/service/is/test_is_admin_v1.py',
        'meta/tests/service/item/test_item_group_attribute_service.py',
        'meta/tests/service/item/test_item_listing_service.py',
        'meta/tests/service/item/test_item_master_data_migrations.py',
        'meta/tests/service/item/test_item_master_guard.py',
        'meta/tests/service/item/test_item_sales_uom.py',
        'meta/tests/service/item/test_item_structure.py',
        'meta/tests/service/item/test_item_structure_config.py',
        'meta/tests/service/item/test_item_style_service.py',
        'meta/tests/service/items/test_items_default_rules.py',
        'meta/tests/service/job/test_job_dispatch_all.py',
        'meta/tests/service/journey/test_journey_service.py',
        'meta/tests/service/key/test_key_template_user_editable_v1_1.py',
        'meta/tests/service/labor/test_labor_costing_p1b.py',
        'meta/tests/service/leaf/test_leaf_domain_issue.py',
        'meta/tests/service/lifecycle/test_lifecycle_schema_contracts.py',
        'meta/tests/service/line/test_line_guard.py',
        'meta/tests/service/line/test_line_items.py',
        'meta/tests/service/location/test_location_resolver.py',
        'meta/tests/service/location/test_location_site_wiring.py',
        'meta/tests/service/lock/test_lock_interceptor.py',
        'meta/tests/service/log/test_log_filter_service.py',
        'meta/tests/service/log/test_log_interceptor_all.py',
        'meta/tests/service/log/test_log_model_all.py',
        'meta/tests/service/log/test_log_security_interceptor.py',
        'meta/tests/service/lookup/test_lookup_sequence_validator.py',
        'meta/tests/service/maintenance/test_maintenance_scheduler.py',
        'meta/tests/service/master/test_master_data.py',
        'meta/tests/service/master/test_master_data_change_events.py',
        'meta/tests/service/master/test_master_data_contracts.py',
        'meta/tests/service/master/test_master_data_merge.py',
        'meta/tests/service/membership/test_membership_reconcile.py',
        'meta/tests/service/membership/test_membership_source_switch.py',
        'meta/tests/service/menu/test_menu_eligibility.py',
        'meta/tests/service/message/test_message_catalog.py',
        'meta/tests/service/message/test_message_contract_adoption.py',
        'meta/tests/service/meta/test_meta_constraint_wiring.py',
        'meta/tests/service/meta/test_meta_fingerprint.py',
        'meta/tests/service/meta/test_meta_impact_service.py',
        'meta/tests/service/meta/test_meta_repository.py',
        'meta/tests/service/metadata/test_metadata_contract.py',
        'meta/tests/service/metrics/test_metrics_store_eng.py',
        'meta/tests/service/migration/test_migration_policy.py',
        'meta/tests/service/mobility/test_mobility_forms_e2e.py',
        'meta/tests/service/mto/test_mto_completion_shadow_p05.py',
        'meta/tests/service/mto/test_mto_consignment_flow.py',
        'meta/tests/service/mto/test_mto_fulfillment_p0.py',
        'meta/tests/service/mto/test_mto_fulfillment_p2d.py',
        'meta/tests/service/n/test_n_plus_one_optimization.py',
        'meta/tests/service/navigation/test_navigation.py',
        'meta/tests/service/nested/test_nested_where_dsl_eng.py',
        'meta/tests/service/new/test_new_bo.py',
        'meta/tests/service/notification/test_notification_reconcile.py',
        'meta/tests/service/notification/test_notification_security.py',
        'meta/tests/service/notification/test_notification_subscription_test.py',
        'meta/tests/service/notification/test_notification_task_bridge.py',
        'meta/tests/service/number/test_number_sequence.py',
        'meta/tests/service/object/test_object_identity_all.py',
        'meta/tests/service/operation/test_operation_log_interceptor.py',
        'meta/tests/service/optimistic/test_optimistic_update.py',
        'meta/tests/service/org/test_org_admin_guard_interceptor.py',
        'meta/tests/service/org/test_org_admin_scope_service.py',
        'meta/tests/service/org/test_org_hierarchy_closure.py',
        'meta/tests/service/org/test_org_party_mirror.py',
        'meta/tests/service/org/test_org_unit_security_org_mapping.py',
        'meta/tests/service/outbound/test_outbound_validation.py',
        'meta/tests/service/outsourcing/test_outsourcing_guard.py',
        'meta/tests/service/owner/test_owner_auto_permission_interceptor.py',
        'meta/tests/service/owner/test_owner_field_protection_v109.py',
        'meta/tests/service/owner/test_owner_scenarios_comprehensive.py',
        'meta/tests/service/owner/test_owner_unification_p2.py',
        'meta/tests/service/p0/test_p0_meta_enhancement.py',
        'meta/tests/service/package/test_customizing_package_contract.py',
        'meta/tests/service/package/test_extension_package_contract.py',
        'meta/tests/service/package/test_upgrade_preview_contract.py',
        'meta/tests/service/package/test_virtual_extension_distribution.py',
        'meta/tests/service/parametrized/test_parametrized_crud.py',
        'meta/tests/service/party/test_party_account.py',
        'meta/tests/service/party/test_party_account_consistency.py',
        'meta/tests/service/party/test_party_address.py',
        'meta/tests/service/party/test_party_module_gate.py',
        'meta/tests/service/party/test_party_relation_role_dict.py',
        'meta/tests/service/party/test_party_scope_intra_trade.py',
        'meta/tests/service/payment/test_payment_term_guard.py',
        'meta/tests/service/payment/test_payment_term_schedule.py',
        'meta/tests/service/payroll/test_payroll_export_profile_service.py',
        'meta/tests/service/payroll/test_payroll_item_service.py',
        'meta/tests/service/payroll/test_payroll_period_service.py',
        'meta/tests/service/payroll/test_payroll_profile_service.py',
        'meta/tests/service/payroll/test_payroll_result_service.py',
        'meta/tests/service/performance/test_performance_score.py',
        'meta/tests/service/permission/test_permission_code_guard.py',
        'meta/tests/service/permission/test_permission_coverage.py',
        'meta/tests/service/permission/test_permission_resolver_shadow.py',
        'meta/tests/service/permission/test_permission_service_all.py',
        'meta/tests/service/permission/test_permission_set.py',
        'meta/tests/service/permission/test_permission_set_delete_cascade_v061.py',
        'meta/tests/service/permission/test_permission_spec_eng.py',
        'meta/tests/service/permission/test_permission_sync_coverage.py',
        'meta/tests/service/permission/test_permission_v101.py',
        'meta/tests/service/person/test_person_credential_expiry.py',
        'meta/tests/service/person/test_person_merge_event.py',
        'meta/tests/service/person/test_person_profile.py',
        'meta/tests/service/phase3/test_phase3_final_verification.py',
        'meta/tests/service/phase3/test_phase3_integration.py',
        'meta/tests/service/pickup/test_pickup_service.py',
        'meta/tests/service/piece/test_piece_rate_service.py',
        'meta/tests/service/pii/test_pii_schema_declarations.py',
        'meta/tests/service/pii/test_pii_targets.py',
        'meta/tests/service/policy/test_policy_snapshot_schema.py',
        'meta/tests/service/position/test_position_master_data.py',
        'meta/tests/service/position/test_position_permission_binding.py',
        'meta/tests/service/position/test_position_permission_set_schema.py',
        'meta/tests/service/position/test_position_scope_readonly.py',
        'meta/tests/service/posting/test_posting_primitives.py',
        'meta/tests/service/preview/test_preview_contracts.py',
        'meta/tests/service/pricing/test_rule_config_semantic_guard_d4.py',
        'meta/tests/service/print/test_print_renderer.py',
        'meta/tests/service/print/test_print_service.py',
        'meta/tests/service/probation/test_probation_confirm.py',
        'meta/tests/service/process/test_process_instance_service.py',
        'meta/tests/service/pseudo/test_pseudo_variables.py',
        'meta/tests/service/purchase/test_purchase_contract_guard.py',
        'meta/tests/service/purchase/test_purchase_contract_invoice.py',
        'meta/tests/service/purchase/test_purchase_contract_price_break.py',
        'meta/tests/service/purchase/test_purchase_contract_schedule.py',
        'meta/tests/service/purchase/test_purchase_order_all.py',
        'meta/tests/service/purchase/test_purchase_pricing_service.py',
        'meta/tests/service/purchase/test_purchase_return_all.py',
        'meta/tests/service/qualification/test_qualification_recertification_service.py',
        'meta/tests/service/quality/test_quality_decision.py',
        'meta/tests/service/quality/test_quality_gate.py',
        'meta/tests/service/quality/test_quality_inspection_service.py',
        'meta/tests/service/query/test_assoc_query_service.py',
        'meta/tests/service/query/test_query_allow_list_eng.py',
        'meta/tests/service/query/test_query_interceptor.py',
        'meta/tests/service/query/test_query_service.py',
        'meta/tests/service/query/test_query_service_or_of_and_v1230.py',
        'meta/tests/service/query/test_query_spec.py',
        'meta/tests/service/rebate/test_rebate_accrual_service.py',
        'meta/tests/service/rebate/test_rebate_contract_service.py',
        'meta/tests/service/rebate/test_rebate_report_service.py',
        'meta/tests/service/rebate/test_rebate_volume_service.py',
        'meta/tests/service/receipt/test_receipt_allocation.py',
        'meta/tests/service/receipt/test_receipt_line_redundancy.py',
        'meta/tests/service/receipt/test_receipt_quality_hook.py',
        'meta/tests/service/receipt/test_receipt_reversal_serial.py',
        'meta/tests/service/receipt/test_receipt_schema.py',
        'meta/tests/service/receipt/test_receipt_service.py',
        'meta/tests/service/receipt/test_receipt_unordered.py',
        'meta/tests/service/record/test_record_validations.py',
        'meta/tests/service/record/test_validation_rule_execution.py',
        'meta/tests/service/recruiting/test_candidate_service.py',
        'meta/tests/service/recruiting/test_interview_service.py',
        'meta/tests/service/recruiting/test_job_application_service.py',
        'meta/tests/service/recruiting/test_offer_accept_to_hire.py',
        'meta/tests/service/recruiting/test_offer_revision.py',
        'meta/tests/service/recruiting/test_recruiting_approval.py',
        'meta/tests/service/recruiting/test_recruiting_demo_seed.py',
        'meta/tests/service/recruiting/test_recruiting_events.py',
        'meta/tests/service/recruiting/test_recruiting_reports.py',
        'meta/tests/service/recruiting/test_recruiting_retention.py',
        'meta/tests/service/recruiting/test_recruiting_schema_contracts.py',
        'meta/tests/service/recruiting/test_requisition_service.py',
        'meta/tests/service/recursive/test_recursive_operators.py',
        'meta/tests/service/redundancy/test_redundancy_registry.py',
        'meta/tests/service/redundancy/test_redundancy_registry_enum.py',
        'meta/tests/service/ref/test_ref_graph.py',
        'meta/tests/service/relation/test_relation_authorization.py',
        'meta/tests/service/relation/test_relation_endpoints.py',
        'meta/tests/service/relation/test_relation_metamodel.py',
        'meta/tests/service/relationship/test_relationship_scope_type.py',
        'meta/tests/service/require/test_require_permission_decorator.py',
        'meta/tests/service/requisition/test_requisition_contract_sourcing.py',
        'meta/tests/service/requisition/test_requisition_po_conversion.py',
        'meta/tests/service/resource/test_resource_inheritance_p5.py',
        'meta/tests/service/resource/test_resource_matching_service.py',
        'meta/tests/service/retail/test_promotion_evaluator.py',
        'meta/tests/service/retail/test_promotion_service.py',
        'meta/tests/service/retail/test_retail_audit.py',
        'meta/tests/service/retail/test_retail_availability.py',
        'meta/tests/service/retail/test_retail_day_close_guards.py',
        'meta/tests/service/retail/test_retail_declarations.py',
        'meta/tests/service/retail/test_retail_enum_consistency.py',
        'meta/tests/service/retail/test_retail_guards.py',
        'meta/tests/service/retail/test_retail_offline_policy.py',
        'meta/tests/service/retail/test_retail_offline_transaction.py',
        'meta/tests/service/retail/test_retail_return_approval.py',
        'meta/tests/service/retail/test_retail_return_guards.py',
        'meta/tests/service/retail/test_retail_return_service.py',
        'meta/tests/service/retail/test_retail_store_receipt.py',
        'meta/tests/service/retail/test_retail_store_services.py',
        'meta/tests/service/retail/test_retail_transaction_service.py',
        'meta/tests/service/retail/test_store_clearance_service.py',
        'meta/tests/service/retail/test_store_day_close_service.py',
        'meta/tests/service/retail/test_store_price.py',
        'meta/tests/service/reversal/test_reversal_orchestrator.py',
        'meta/tests/service/reversal/test_reversal_platform.py',
        'meta/tests/service/revision/test_revision_guard.py',
        'meta/tests/service/revision/test_revision_line_policy.py',
        'meta/tests/service/revision/test_revision_no_state_transition.py',
        'meta/tests/service/revision/test_revision_policy_load.py',
        'meta/tests/service/revision/test_revision_service.py',
        'meta/tests/service/rollup/test_rollup.py',
        'meta/tests/service/rule/test_decision_runtime.py',
        'meta/tests/service/rule/test_decision_table.py',
        'meta/tests/service/rule/test_master_data_seed_contract.py',
        'meta/tests/service/rule/test_rule_chain.py',
        'meta/tests/service/rule/test_rule_condition_ast.py',
        'meta/tests/service/rule/test_rule_core_all.py',
        'meta/tests/service/rule/test_rule_decisions.py',
        'meta/tests/service/rule/test_rule_dry_run.py',
        'meta/tests/service/rule/test_rule_explain_simulation_coverage.py',
        'meta/tests/service/rule/test_rule_extension_governance.py',
        'meta/tests/service/rule/test_rule_fact_catalog.py',
        'meta/tests/service/rule/test_rule_hold_service.py',
        'meta/tests/service/rule/test_rule_layered_phase0_guards.py',
        'meta/tests/service/rule/test_rule_m10a_extensions.py',
        'meta/tests/service/rule/test_rule_m10b0_field_policy_contract.py',
        'meta/tests/service/rule/test_rule_m9_bundle_contracts.py',
        'meta/tests/service/rule/test_rule_m9a_context.py',
        'meta/tests/service/rule/test_rule_m9c0_package_owner.py',
        'meta/tests/service/rule/test_rule_m9d_control_parameter_convergence.py',
        'meta/tests/service/rule/test_rule_metadata_m9_audit.py',
        'meta/tests/service/rule/test_rule_metadata_single_source.py',
        'meta/tests/service/rule/test_rule_metrics.py',
        'meta/tests/service/rule/test_rule_mode.py',
        'meta/tests/service/rule/test_rule_model_audit.py',
        'meta/tests/service/rule/test_rule_model_contract.py',
        'meta/tests/service/rule/test_rule_overlap_check.py',
        'meta/tests/service/rule/test_rule_predicate.py',
        'meta/tests/service/rule/test_rule_scenario_policy_fields.py',
        'meta/tests/service/rule/test_rule_scenarios_registry.py',
        'meta/tests/service/rule/test_rule_trace_all.py',
        'meta/tests/service/rule/test_schema_metadata_helpers.py',
        'meta/tests/service/runtime/test_runtime_services_contracts.py',
        'meta/tests/service/sales/test_sales_config_guard.py',
        'meta/tests/service/sales/test_sales_contract_guard.py',
        'meta/tests/service/sales/test_sales_order_amount.py',
        'meta/tests/service/sales/test_sales_order_defaults.py',
        'meta/tests/service/sales/test_sales_order_fulfillment_status.py',
        'meta/tests/service/sales/test_sales_order_guard_line.py',
        'meta/tests/service/sales/test_sales_order_guard_reference.py',
        'meta/tests/service/sales/test_sales_order_guard_write.py',
        'meta/tests/service/sales/test_sales_order_header_discount.py',
        'meta/tests/service/sales/test_sales_order_pricing_wire.py',
        'meta/tests/service/sales/test_sales_order_refund_contract.py',
        'meta/tests/service/sales/test_sales_order_schedule_all.py',
        'meta/tests/service/sales/test_sales_quotation_pricing.py',
        'meta/tests/service/sales/test_sales_return_order.py',
        'meta/tests/service/sales/test_sales_return_receipt.py',
        'meta/tests/service/sales/test_salesperson.py',
        'meta/tests/service/scaffold/test_scaffold_bo.py',
        'meta/tests/service/schedule/test_schedule_generator.py',
        'meta/tests/service/schema/test_schema_enum_consistency.py',
        'meta/tests/service/schema/test_schema_subset_helper.py',
        'meta/tests/service/secondment/test_secondment.py',
        'meta/tests/service/security/test_security_authorization.py',
        'meta/tests/service/security/test_security_log_interceptor.py',
        'meta/tests/service/security/test_security_pentest.py',
        'meta/tests/service/serial/test_serial_completion_genealogy.py',
        'meta/tests/service/serial/test_serial_return_flow.py',
        'meta/tests/service/serial/test_serial_ship_gate.py',
        'meta/tests/service/serial/test_serial_ship_inv_tx_link.py',
        'meta/tests/service/serial/test_serial_tracking_posting.py',
        'meta/tests/service/serial/test_serial_transfer_posting.py',
        'meta/tests/service/service/test_service_acceptance.py',
        'meta/tests/service/service/test_service_action.py',
        'meta/tests/service/service/test_service_coverage.py',
        'meta/tests/service/service/test_service_domain_contracts.py',
        'meta/tests/service/service/test_service_guard_base.py',
        'meta/tests/service/service/test_service_progress_payment.py',
        'meta/tests/service/service/test_service_style_guard.py',
        'meta/tests/service/service/test_services_integration.py',
        'meta/tests/service/shipment/test_shipment_guard_interceptor.py',
        'meta/tests/service/shipment/test_shipment_reverse.py',
        'meta/tests/service/shipment/test_shipment_service.py',
        'meta/tests/service/shipment/test_shipment_short_ship.py',
        'meta/tests/service/shipment/test_shipment_single_fact.py',
        'meta/tests/service/signature/test_signature_profile.py',
        'meta/tests/service/signature/test_signature_target_strategic_contract.py',
        'meta/tests/service/signature/test_signature_ui_meta.py',
        'meta/tests/service/skill/test_skill_evidence_service.py',
        'meta/tests/service/skill/test_skill_governance_service.py',
        'meta/tests/service/skill/test_skill_holding_adapter.py',
        'meta/tests/service/skill/test_skill_service.py',
        'meta/tests/service/sla/test_sla_ladder.py',
        'meta/tests/service/spec22/test_spec22_state_transition_action_pool.py',
        'meta/tests/service/sql/test_db_backends_contract.py',
        'meta/tests/service/sql/test_dialect_compat_matrix.py',
        'meta/tests/service/sql/test_pg_adapter_dialect.py',
        'meta/tests/service/sql/test_sql_adapters_filters.py',
        'meta/tests/service/sql/test_sql_config.py',
        'meta/tests/service/sql/test_test_db_support.py',
        'meta/tests/service/standard/test_standard_action_loader.py',
        'meta/tests/service/startup/test_startup_checks.py',
        'meta/tests/service/state/test_state_adoption_verification.py',
        'meta/tests/service/state/test_state_field_policy_all.py',
        'meta/tests/service/state/test_state_transition_all.py',
        'meta/tests/service/stock/test_stock_availability.py',
        'meta/tests/service/stocking/test_stocking_type_policy_p1a.py',
        'meta/tests/service/storage/test_storage_filtering.py',
        'meta/tests/service/strategic/test_strategic_contract_actions.py',
        'meta/tests/service/strategic/test_strategic_contract_clause_all.py',
        'meta/tests/service/strategic/test_strategic_contract_jobs.py',
        'meta/tests/service/strategic/test_strategic_contract_link.py',
        'meta/tests/service/strategic/test_strategic_contract_obligation.py',
        'meta/tests/service/strategic/test_strategic_contract_publish.py',
        'meta/tests/service/strategic/test_strategic_contract_redline.py',
        'meta/tests/service/strategic/test_strategic_contract_revision.py',
        'meta/tests/service/strategic/test_strategic_contract_signature.py',
        'meta/tests/service/structured/test_structured_logger.py',
        'meta/tests/service/subcontract/test_subcontract_cancel_guard.py',
        'meta/tests/service/subcontract/test_subcontract_operation.py',
        'meta/tests/service/subcontract/test_subcontract_ops_all.py',
        'meta/tests/service/subcontract/test_subcontract_receipt_quality.py',
        'meta/tests/service/subscription/test_subscription_filter_service.py',
        'meta/tests/service/sync/test_sync_schema_drift_allowlist.py',
        'meta/tests/service/sync/test_sync_schema_hash.py',
        'meta/tests/service/task/test_task_assignment_all.py',
        'meta/tests/service/task/test_task_async_guard_all.py',
        'meta/tests/service/task/test_task_lifecycle_all.py',
        'meta/tests/service/task/test_task_menu_entry_convergence.py',
        'meta/tests/service/task/test_task_release.py',
        'meta/tests/service/task/test_task_yaml_parity.py',
        'meta/tests/service/tenant/test_tenant_config_masterdata_boundary.py',
        'meta/tests/service/tenant/test_tenant_core_all.py',
        'meta/tests/service/tenant/test_tenant_cross_tenant_boundary.py',
        'meta/tests/service/tenant/test_tenant_isolation.py',
        'meta/tests/service/tenant/test_tenant_paths_all.py',
        'meta/tests/service/terminate/test_terminate_offboarding.py',
        'meta/tests/service/territory/test_territory.py',
        'meta/tests/service/test_dim_scope_relationship_includer.py',
        'meta/tests/service/test_view_meta.py',
        'meta/tests/service/time/test_time_entry.py',
        'meta/tests/service/token/test_token_version_service.py',
        'meta/tests/service/trace/test_trace_division.py',
        'meta/tests/service/trace/test_trace_id_eng.py',
        'meta/tests/service/transfer/test_transfer_cross_legal.py',
        'meta/tests/service/transfer/test_transfer_order_from_allocation.py',
        'meta/tests/service/transfer/test_transfer_order_guard.py',
        'meta/tests/service/transfer/test_transfer_order_receipt_bridge.py',
        'meta/tests/service/transfer/test_transfer_order_service.py',
        'meta/tests/service/transfer/test_transfer_order_tbd.py',
        'meta/tests/service/transfer/test_transfer_same_legal.py',
        'meta/tests/service/transfer/test_transfer_ship_reversal.py',
        'meta/tests/service/transition/test_transition_all.py',
        'meta/tests/service/ui/test_ui_actions.py',
        'meta/tests/service/ui/test_ui_config_enhanced.py',
        'meta/tests/service/ui/test_ui_detail_derivation.py',
        'meta/tests/service/ui/test_ui_panels_p11.py',
        'meta/tests/service/uid/test_uid_identity.py',
        'meta/tests/service/uid/test_uid_schema_generation.py',
        'meta/tests/service/unified/test_unified_meta_model.py',
        'meta/tests/service/uom/test_uom_conversion_guard.py',
        'meta/tests/service/v007/test_v007_40_no_truncate_default.py',
        'meta/tests/service/v007/test_v007_42_read_retry.py',
        'meta/tests/service/v10/test_v10_verify.py',
        'meta/tests/service/validation/test_validation_message_registry.py',
        'meta/tests/service/validation/test_validation_messages_eng.py',
        'meta/tests/service/value/test_value_help_pick_by_code.py',
        'meta/tests/service/value/test_value_help_validation.py',
        'meta/tests/service/value/test_value_help_write_all.py',
        'meta/tests/service/variant/test_variant_item_materialize_service.py',
        'meta/tests/service/vendor/test_vendor_invoice_amount.py',
        'meta/tests/service/version/test_version_cascade_delete.py',
        'meta/tests/service/version/test_version_context_interceptor.py',
        'meta/tests/service/view/test_view_config.py',
        'meta/tests/service/view/test_view_object_readonly_guard.py',
        'meta/tests/service/visibility/test_visibility_condition_mapper.py',
        'meta/tests/service/wave/test_wave_template_service.py',
        'meta/tests/service/webhook/test_webhook_service.py',
        'meta/tests/service/websocket/test_websocket_manager.py',
        'meta/tests/service/wildcard/test_wildcard_support_p1.py',
        'meta/tests/service/wms/test_wms_masterdata_guards.py',
        'meta/tests/service/work_order/test_work_order_assignment_contract.py',
        'meta/tests/service/work_order/test_work_order_completion_tolerance.py',
        'meta/tests/service/work_order/test_work_order_component_issue_posting.py',
        'meta/tests/service/work_order/test_work_order_coverage_p1c.py',
        'meta/tests/service/work_order/test_work_order_creation_all.py',
        'meta/tests/service/work_order/test_work_order_release_guards_all.py',
        'meta/tests/service/work_order/test_work_order_rework.py',
        'meta/tests/service/workflow/test_workflow_definition_all.py',
        'meta/tests/service/workflow/test_workflow_schedule_scheduler.py',
        'meta/tests/service/workflow/test_workflow_trigger_all.py',
        'meta/tests/service/write/test_write_scope_interceptor.py',
        'meta/tests/service/write/test_write_scope_perm_all.py',
        'meta/tests/service/yaml/test_yaml_loader.py',
        'meta/tests/service/yaml/test_yaml_single_source_of_truth.py',
        'meta/tests/services/test_action_policy_batch.py',
        'meta/tests/services/test_attendance_recalc_exception.py',
        'meta/tests/services/test_hu_exception_retry_worker.py',
        'meta/tests/services/test_return_disposition_guard.py',
        'meta/tests/services/test_reversal_unique_indexes.py',
        'meta/tests/services/test_rule_catalog_governance.py',
        'meta/tests/services/test_sales_order_return_idempotency.py',
        'meta/tests/services/test_transport_fulfillment_alignment.py',
        'meta/tests/services/test_user_services.py',
        'meta/tests/services/test_vendor_invoice_match.py',
        'meta/tests/services/test_vendor_invoice_posting_policy.py',
        'meta/tests/services/test_view_config_visibility.py',
        'meta/tests/test_api_v2_consumer_scenarios.py',
        'meta/tests/test_code_size_ratchet.py',
        'meta/tests/test_frontend_convention_guard.py',
        'meta/tests/test_masterdata_wms.py',
        'meta/tests/test_mes_masterdata.py',
        'meta/tests/test_page_type_contract.py',
        'meta/tests/test_performance.py',
        'meta/tests/test_pricing_kernel_contract.py',
        'meta/tests/test_ssot_adoption_ratchet.py',
        'meta/tests/test_ssot_convention_ratchet.py',
        'meta/tests/test_transport_p1.py',
        'meta/tests/test_work_order_execution_bridge.py',
        'meta/tests/unit/test_action_executor.py',
        'meta/tests/unit/test_action_executor_error_translation.py',
        'meta/tests/unit/test_analytical_engine.py',
        'meta/tests/unit/test_analytical_engine_v2.py',
        'meta/tests/unit/test_analytical_filters.py',
        'meta/tests/unit/test_app_builder.py',
        'meta/tests/unit/test_association_engine.py',
        'meta/tests/unit/test_association_validators.py',
        'meta/tests/unit/test_billing_readiness.py',
        'meta/tests/unit/test_calc_procedure_executor.py',
        'meta/tests/unit/test_case_executors.py',
        'meta/tests/unit/test_chain_owner_resolver.py',
        'meta/tests/unit/test_computation_service_unit.py',
        'meta/tests/unit/test_condition_evaluator.py',
        'meta/tests/unit/test_condition_evaluator_eng.py',
        'meta/tests/unit/test_control_parameter_resolver.py',
        'meta/tests/unit/test_cron_parser.py',
        'meta/tests/unit/test_cron_parser_eng.py',
        'meta/tests/unit/test_default_rule_unit.py',
        'meta/tests/unit/test_defaults_resolver.py',
        'meta/tests/unit/test_dimension_scope_engine.py',
        'meta/tests/unit/test_document_primitives.py',
        'meta/tests/unit/test_enrichment_engine.py',
        'meta/tests/unit/test_enrichment_engine_cache.py',
        'meta/tests/unit/test_enrichment_engine_enum.py',
        'meta/tests/unit/test_enum_color_single_source.py',
        'meta/tests/unit/test_field_policy_single_source.py',
        'meta/tests/unit/test_hook_registry.py',
        'meta/tests/unit/test_interceptor_contract.py',
        'meta/tests/unit/test_job_executor_registry.py',
        'meta/tests/unit/test_key_template_engine.py',
        'meta/tests/unit/test_line_matcher.py',
        'meta/tests/unit/test_log_interceptors.py',
        'meta/tests/unit/test_lookup_resolver.py',
        'meta/tests/unit/test_maintenance_case_executors.py',
        'meta/tests/unit/test_metadata_driven_validator.py',
        'meta/tests/unit/test_metadata_resolver.py',
        'meta/tests/unit/test_notification_rule_evaluator.py',
        'meta/tests/unit/test_org_context_resolver.py',
        'meta/tests/unit/test_pg_ops_offline.py',
        'meta/tests/unit/test_pii_crypto.py',
        'meta/tests/unit/test_pii_field_guard.py',
        'meta/tests/unit/test_query_builder.py',
        'meta/tests/unit/test_query_service_computed_unit.py',
        'meta/tests/unit/test_rate_record_match.py',
        'meta/tests/unit/test_rounding_unification.py',
        'meta/tests/unit/test_rule_constraint_evaluator.py',
        'meta/tests/unit/test_rule_engine.py',
        'meta/tests/unit/test_rule_provider_unit.py',
        'meta/tests/unit/test_runtime_resolver_v101.py',
        'meta/tests/unit/test_safe_expr_evaluator.py',
        'meta/tests/unit/test_sales_line_type_resolver.py',
        'meta/tests/unit/test_schema_generator.py',
        'meta/tests/unit/test_scope_evaluator_eng.py',
        'meta/tests/unit/test_sourcing_resolver.py',
        'meta/tests/unit/test_table_name_validator.py',
        'meta/tests/unit/test_task_assignee_resolver.py',
        'meta/tests/unit/test_task_executor_adapter.py',
        'meta/tests/unit/test_transition_engine.py',
        'meta/tests/unit/test_version_visibility_unit.py',
        'meta/tests/unit/test_workflow_engine.py',
        # service/tenant（首批业务目录：4 条历史 sqlite-only 用例 + 1 个 sqlite-only 文件已按 D-3 登记）
        # service/sql（后端契约与方言/配置单元测试）
        # service/external（单据编号校验，已改走后端无关测试库）
        # service 其他子目录（纯逻辑/契约/静态护栏测试，无 SQLite/HTTP 夹具）
        # services（顶层 services 套件，无 SQLite 直连）
        # m8（查询 DSL / 聚合 / 值帮助 / ETag，无 SQLite 直连）
        # unit（纯逻辑/假数据源单测，无 SQLite 直连；4 个假数据源用例补 tenant_scope）
        # declaration（静态声明/文档护栏，无 SQLite 依赖）
        # architecture（静态护栏/契约，无 SQLite 依赖）
        # post_v2_1（audit_help / cascade / frontend / import_export / integration / permission）
        # core（纯逻辑/SQL 生成/静态护栏单测，无 SQLite 直连）
        # 根目录（静态护栏/契约与纯逻辑测试，无 SQLite 直连）
        # api（无 SQLite/HTTP 夹具的契约与纯逻辑单测）
        # 其他小目录（纯逻辑/契约测试，无 SQLite/HTTP 夹具）
        # soft-hardless 候选批（无硬性 SQLite/HTTP 迹象，试跑后保留通过项）
        # other-bucket 大批量试跑通过（无硬性 SQLite/HTTP 关键词）
        # other-bucket 补测通过
        # P2 第十四批 codemod 批量转换通过
        # P2 第十五批 codemod 批量转换通过
        # P2 第十六批 接近通过文件修复
        # P2 第十七批 codemod 批量转换通过
        # P2 第十八批 共享夹具 DDL 兼容
        # P2 第十九批 近通过文件定向修复
        # P2 第二十批 剩余近通过候选
        # P2 第二十一批 剩余含方言语句候选
        # P2 第二十二批 纯逻辑软文件
        # P2 第二十三批 剩余纯逻辑软文件
        # P2 第二十四批 剩余纯逻辑软文件
        # P2 第二十五批 软文件批量
        # P2 第二十六批 软文件批量
        # P2 第二十七批 memory_template_conn 迁移
        # P2 第二十八批 库存/单据夹具迁移
        # P2 第二十九批 大批量软文件
        # P2 第三十批 hu/transfer 共享夹具迁移
        # P2 第三十一批 共享测试替身迁移 + 布尔/租户/JSONB 兼容
        # P2 第三十二批 直接构造 SQLiteAdapter 的测试夹具迁移 new_compat_conn
        # P2 第三十三批 直接构造 SQLiteAdapter 的测试夹具迁移 new_compat_conn
        # P2 第三十四批 大批量迁移 SQLiteAdapter/:memory: 夹具至 new_compat_conn
        # P2 第三十五批 批量迁移 sqlite3.connect/适配器夹具至 new_compat_conn
        # P2 第三十六批 模板复制型夹具改 new_compat_conn 直接建表
        # P2 第三十七批 get_data_source 夹具改 new_compat_conn
        # P2 第三十八批 模板复制型夹具 PG 兼容 + get_data_source/task JSONB 适配
        # P2 第三十九批 get_data_source 重试（共享兼容增强后复核）
        # P2 第四十批 夹具批量迁移（PRAGMA/JSONB/conn）
        # P2 第五十二批 会话级持久 seed + 平台数据源/事务修复
        'meta/tests/api/test_annotation_api.py',
        'meta/tests/api/test_api_v2_association_endpoints.py',
        'meta/tests/api/test_bo_api.py',
        'meta/tests/api/test_bo_api_value_help_guard.py',
        'meta/tests/api/test_case_message_visibility.py',
        'meta/tests/api/test_diagnostics_api.py',
        'meta/tests/api/test_extended_apis.py',
        'meta/tests/api/test_key_template_user_editable_v1_1.py',
        'meta/tests/api/test_notification_api.py',
        'meta/tests/api/test_org_api.py',
        'meta/tests/api/test_overlap_api.py',
        'meta/tests/api/test_permission_set_menu_audit.py',
        'meta/tests/api/test_relation_api.py',
        'meta/tests/api/test_rule_package_delivery_api.py',
        'meta/tests/core/test_core_utilities.py',
        'meta/tests/query/test_query_filters.py',
        'meta/tests/service/condition/test_condition_tree_architecture.py',
        'meta/tests/service/description/test_description_search_filter.py',
        'meta/tests/service/excel/test_excel_field_control_visual.py',
        'meta/tests/service/export/test_export_column_fixes.py',
        'meta/tests/service/item/test_item_purchase_uom.py',
        'meta/tests/service/rule/test_rule_center_view_contract.py',
        # P2 第五十三批 双绿纳入（14）
        'meta/tests/api/test_enum_all.py',
        'meta/tests/api/test_job_admin_api.py',
        'meta/tests/api/test_supplier_uninvoiced_api.py',
        'meta/tests/service/attribute/test_attribute_layered_origin.py',
        'meta/tests/service/benefit/test_benefit_self_service.py',
        'meta/tests/service/edge/test_edge_cases.py',
        'meta/tests/service/labor/test_labor_queries.py',
        'meta/tests/service/match/test_match_mode_resolution.py',
        'meta/tests/service/receipt/test_receipt_reversal.py',
        'meta/tests/service/supplier/test_supplier_uninvoiced_ledger_all.py',
        'meta/tests/service/vendor/test_vendor_invoice_charge_all.py',
        'meta/tests/service/vendor/test_vendor_invoice_guard.py',
        'meta/tests/service/vendor/test_vendor_invoice_match_all.py',
        'meta/tests/service/vendor/test_vendor_invoice_reversal_platform.py',
        # P2 第五十四批 双绿纳入（8）
        'meta/tests/service/prohibition/test_prohibition.py',
        'meta/tests/service/secure/test_secure_by_default.py',
        'meta/tests/service/p3/test_p3_p4_integration.py',
        'meta/tests/service/sales/test_sales_quotation_conversion.py',
        'meta/tests/service/sales/test_sales_order_fulfillment_orchestration.py',
        'meta/tests/unit/test_sales_order_pricing.py',
        'meta/tests/service/pricing/test_pricing_service.py',
        'meta/tests/service/self/test_self_service_fulfill.py',
        # P2 第五十五批 双绿纳入（3）
        'meta/tests/declaration/test_declaration_gate_full.py',
        'meta/tests/core/test_release_train_contract.py',
        'meta/tests/architecture/test_domain_rule_id_guards.py',
        # P2 第五十六批 双绿纳入（3）
        'meta/tests/test_import_export_export_api.py',
        'meta/tests/test_import_export_import_api.py',
        'meta/tests/service/transaction/test_transaction_consistency.py',
        # P2 第五十七批 双绿纳入（7）
        'meta/tests/declaration/test_warranty_hint_declaration.py',
        'meta/tests/api/test_extension_package_install_api.py',
        'meta/tests/api/test_equipment_warranty_api.py',
        'meta/tests/service/asset/test_equipment_bom_service.py',
        'meta/tests/service/equipment/test_equipment_warranty_service.py',
        'meta/tests/service/rule/test_rule_m10c_where_used_rule_sets.py',
        'meta/tests/service/sorting/test_sorting_object_relationship.py',
        # P2 第五十八批 双绿纳入（4）
        'meta/tests/_consolidated/test_p1_unit_domains.py',
        'meta/tests/_consolidated/test_p2_enhancements.py',
        'meta/tests/_consolidated/test_p1_api_domains.py',
        'meta/tests/api/test_query_filter_all.py',
        # P2 第五十九批 双绿纳入（21）
        'meta/tests/api/test_api.py',
        'meta/tests/service/association/test_association_crud_operations.py',
        'meta/tests/service/batch/test_batch_navigation.py',
        'meta/tests/service/bo/test_bo_framework.py',
        'meta/tests/service/change/test_change_notification_service.py',
        'meta/tests/service/customer_credit/test_check.py',
        'meta/tests/service/customer_credit/test_exposure.py',
        'meta/tests/service/customer_credit/test_release.py',
        'meta/tests/service/expense/test_expense_ex01_state_source.py',
        'meta/tests/service/expense/test_expense_ex03_audit_contract.py',
        'meta/tests/service/expense/test_expense_ex06_ai_tool_governance.py',
        'meta/tests/service/expense/test_expense_ex07_projection_invariants.py',
        'meta/tests/service/expense/test_expense_p1_services.py',
        'meta/tests/service/expense/test_expense_services.py',
        'meta/tests/service/expense/test_platformization_p0.py',
        'meta/tests/service/expense/test_platformization_p2.py',
        'meta/tests/service/shared_service/test_ssc_phase0.py',
        'meta/tests/service/shared_service/test_ssc_phase1_expense.py',
        'meta/tests/service/shared_service/test_ssc_phase2a_payment.py',
        'meta/tests/service/shared_service/test_ssc_phase2b_quality.py',
        'meta/tests/service/vendor/test_vendor_invoice_schedule.py',
        # P2 第六十批 双绿纳入（20）
        'meta/tests/api/test_bo_api_granular.py',
        'meta/tests/api/test_db_admin_api.py',
        'meta/tests/api/test_expense_api.py',
        'meta/tests/api/test_governance_api.py',
        'meta/tests/api/test_master_data_seed_api.py',
        'meta/tests/api/test_schema_api.py',
        'meta/tests/core/test_governance_contracts.py',
        'meta/tests/core/test_governance_projection.py',
        'meta/tests/e2e/test_delete_validation_e2e_regression.py',
        'meta/tests/service/expense/test_expense_ex04_finding_boundary.py',
        'meta/tests/service/governance/test_approval_policy_service.py',
        'meta/tests/service/governance/test_fleet_rollout_service.py',
        'meta/tests/service/grir/test_grir_accrual_service.py',
        'meta/tests/service/quality/test_quality_supplier_qualification.py',
        'meta/tests/service/quality/test_sampling_policy.py',
        'meta/tests/service/recruiting/test_offer_service.py',
        'meta/tests/service/rule/test_rule_m9b_alias_runtime.py',
        'meta/tests/service/rule/test_rule_m9b_custom_fields.py',
        'meta/tests/service/subflow/test_subflow_scenario.py',
        'meta/tests/service/vendor/test_vendor_invoice_adjustment.py',
        # P2 第六十一批 双绿纳入（20）
        'meta/tests/api/test_key_template_api.py',
        'meta/tests/api/test_manage_api.py',
        'meta/tests/api/test_menu_permission_api.py',
        'meta/tests/api/test_permission_bundle_api.py',
        'meta/tests/api/test_permission_set_all.py',
        'meta/tests/api/test_permission_sync_audit_all.py',
        'meta/tests/api/test_role_permission_apis.py',
        'meta/tests/api/test_v2_api_permissions.py',
        'meta/tests/core/test_migration_declaration_chain.py',
        'meta/tests/import_export/test_export_pagination_and_options.py',
        'meta/tests/service/governance/test_feature_flag_targeting.py',
        'meta/tests/service/inventory/test_inventory_adjustment_service.py',
        'meta/tests/service/package/test_release_flag_runtime.py',
        'meta/tests/service/reservation/test_reservation_single_writer.py',
        'meta/tests/service/sales/test_sales_return_lifecycle.py',
        'meta/tests/service/serial/test_serial_adjustment_count_posting.py',
        'meta/tests/service/sorting/test_sorting_computed_api.py',
        'meta/tests/service/structured/test_structured_logger_integration.py',
        'meta/tests/service/task/test_task_group_service.py',
        'meta/tests/unit/test_runtime_view_config_engine.py',
        # P2 第六十二批 双绿纳入（20）
        'meta/tests/service/computed/test_computed_field_robustness.py',
        'meta/tests/service/field/test_field_controls.py',
        'meta/tests/api/test_date_format_api.py',
        'meta/tests/service/sorting/test_sorting_computed_fields.py',
        'meta/tests/api/test_rule_ops_api.py',
        'meta/tests/api/test_rule_custom_field_api.py',
        'meta/tests/service/app/test_app_startup_contracts.py',
        'meta/tests/service/permission/test_permission_set_v1_cleanup.py',
        'meta/tests/service/role/test_role_v1_cleanup.py',
        'meta/tests/api/test_user_management_all.py',
        'meta/tests/unit/test_menu_auto_generator.py',
        'meta/tests/service/annotation/test_annotation_metadata_driven.py',
        'meta/tests/api/test_org_api_extended.py',
        'meta/tests/api/test_intent_api.py',
        'meta/tests/unit/test_data_permission_generator.py',
        'meta/tests/service/membership/test_membership_projection.py',
        'meta/tests/service/task/test_task_inbox_all.py',
        'meta/tests/service/pricing/test_pricing_condition_guards.py',
        'meta/tests/service/quality/test_quality_case_action_sync.py',
        'meta/tests/service/hcm/test_hcm_core_enums.py',
        # P2 第六十三批 双绿纳入（14）
        'meta/tests/api/test_skill_metadata_contract.py',
        'meta/tests/service/2026/test_2026_08_28_backend_dual_track.py',
        'meta/tests/service/attachment/test_attachment_metadata_ssot.py',
        'meta/tests/service/attachment/test_attachment_tenant_scope.py',
        'meta/tests/service/bo/test_bo_message_recording.py',
        'meta/tests/service/delivery/test_delivery_discrepancy_config.py',
        'meta/tests/service/notification/test_notification_p2_guards.py',
        'meta/tests/service/schema/test_drift_and_table_naming.py',
        'meta/tests/service/sourcing/test_sourcing_permission_normalization.py',
        'meta/tests/service/sourcing/test_sourcing_rule_seeds.py',
        'meta/tests/service/v007/test_v007_42_heartbeat.py',
        'meta/tests/service/work_order/test_work_order_operation_trace.py',
        'meta/tests/unit/test_l18_meta_policy.py',
        'meta/tests/service/signature/test_signature_model.py',
        # P2 第六十四批 双绿纳入（18）
        'meta/tests/_consolidated/test_p1_custom_domains.py',
        'meta/tests/service/dimension/test_dimension_aware_filtering.py',
        'meta/tests/service/serial/test_serial_write_ssot.py',
        'meta/tests/service/work/test_work_definition_sequence_schema.py',
        'meta/tests/service/assignment/test_assignment_permission_grant.py',
        'meta/tests/service/inventory/test_inventory_segment_migration.py',
        'meta/tests/api/test_skill_api.py',
        'meta/tests/service/signature/test_signature_target_writeback.py',
        'meta/tests/service/signature/test_signature_create_entry.py',
        'meta/tests/service/interceptor/test_interceptor_phase2_hook.py',
        'meta/tests/core/test_fulfillment_source_profile.py',
        'meta/tests/service/archive/test_archive_change_events.py',
        'meta/tests/service/audit/test_audit_platform_routing.py',
        'meta/tests/service/item/test_item_barcode_service.py',
        'meta/tests/service/real/test_real_data_scenario.py',
        'meta/tests/service/fulfillment/test_shipment_advice.py',
        'meta/tests/service/fulfillment/test_orchestration_ssot_guards.py',
        'meta/tests/service/fulfillment/test_step_hold_dispatch.py',
        # P2 第六十五批 双绿纳入（19）
        'meta/tests/architecture/test_flag_consumer_guard.py',
        'meta/tests/tools/test_agent_knowledge.py',
        'meta/tests/core/test_effect_adapter_registry.py',
        'meta/tests/core/test_evidence_contract.py',
        'meta/tests/test_org_domain_ssot_guards.py',
        'meta/tests/unit/test_governance_observability.py',
        'meta/tests/service/employment/test_employment_assignment_model.py',
        'meta/tests/test_masterdata_enterprise_mdm.py',
        'meta/tests/test_org_domain_adjustment_metadata.py',
        'meta/tests/test_org_domain_metadata.py',
        'meta/tests/test_org_domain_role_position_metadata.py',
        'meta/tests/tools/test_masterdata_confirmations.py',
        'meta/tests/service/org/test_org_domain_permission_regression.py',
        'meta/tests/service/self/test_self_service_document_registry.py',
        'meta/tests/service/signature/test_signature_api_list.py',
        'meta/tests/service/signature/test_signature_events_api.py',
        'meta/tests/test_org_domain_permissions.py',
        'meta/tests/tools/test_governance_ops_inspect.py',
        'meta/tests/service/fulfillment/test_fulfillment_routing_start_run.py',
        # P2 第六十六批 双绿纳入（13）
        'meta/tests/api/test_governance_flag_api.py',
        'meta/tests/tools/test_masterdata_ops_check.py',
        'meta/tests/test_masterdata_enterprise_boundaries.py',
        'meta/tests/api/test_meta_api.py',
        'meta/tests/core/test_effect_contract.py',
        'meta/tests/api/test_supplier_compare_api.py',
        'meta/tests/api/test_rf_telemetry_api.py',
        'meta/tests/omni/test_omni_task_kind_extension.py',
        'meta/tests/service/menu/test_menu_seed_fields.py',
        'meta/tests/service/self/test_self_service_seed.py',
        'meta/tests/service/signature/test_signature_expiry_job.py',
        'meta/tests/test_masterdata_enterprise_validation.py',
        'meta/tests/tools/test_quality_gate_seed.py',
        # P2 第六十七批 双绿纳入（20）
        'meta/tests/migrations/test_v640__feature_flag_targeting_rules.py',
        'meta/tests/migrations/test_v667__agent_governance_tables.py',
        'meta/tests/migrations/test_v631_feature_flag_overrides.py',
        'meta/tests/migrations/test_v666__package_registry_tables.py',
        'meta/tests/migrations/test_v351_collab_identity_alias.py',
        'meta/tests/migrations/test_v605_v606_decision_tables.py',
        'meta/tests/migrations/test_v352_seed_mdm_permissions.py',
        'meta/tests/migrations/test_v671__execution_ref_and_receipts.py',
        'meta/tests/migrations/test_v567_retail_promotion_approval.py',
        'meta/tests/migrations/test_v637__fleet_rollout_tables.py',
        'meta/tests/migrations/test_v629_seed_deployments.py',
        'meta/tests/migrations/test_v547_benefit_action_permissions.py',
        'meta/tests/migrations/test_v634__approval_policy_tables.py',
        'meta/tests/migrations/test_v531_hcm_piece_rate_warning.py',
        'meta/tests/migrations/test_v630_extension_package_installations.py',
        'meta/tests/migrations/test_task_kind_profile_mobile_migration.py',
        'meta/tests/migrations/test_v504_auto_menu_duplicate_p2.py',
        'meta/tests/migrations/test_v503_auto_menu_duplicate.py',
        'meta/tests/integration/test_migration_v295_fulfillment_closed.py',
        'meta/tests/migrations/test_vendor_account_match_mode_column.py',
        # P2 第六十八批 双绿纳入（20）
        'meta/tests/migrations/test_v577_retail_member_index.py',
        'meta/tests/migrations/test_wms_count_mobile_migration.py',
        'meta/tests/migrations/test_v498_hcm_attendance_request_enums.py',
        'meta/tests/migrations/test_v540_hcm_payroll_input_line_snapshot.py',
        'meta/tests/migrations/test_v530_hcm_piece_rate_retro_of_id.py',
        'meta/tests/migrations/test_wms_service_visit_offline_migration.py',
        'meta/tests/migrations/test_wms_service_acceptance_mobile_migration.py',
        'meta/tests/migrations/test_v305_purchase_return_origin_delivery.py',
        'meta/tests/migrations/test_v502_hcm_menu_cleanup.py',
        'meta/tests/migrations/test_v563_hcm_recruiting_types.py',
        'meta/tests/migrations/test_v559_schema_lint_enum_seed.py',
        'meta/tests/migrations/test_vendor_invoice_exception_disposition_migration.py',
        'meta/tests/migrations/test_asset_operation_kind_migration.py',
        'meta/tests/migrations/test_v533_hcm_absence_reason_dictionary.py',
        'meta/tests/unit/test_pii_access_audit_migration.py',
        'meta/tests/migrations/test_v539_hcm_payroll_export_profile.py',
        'meta/tests/migrations/test_v536_hcm_employee_payroll_profile.py',
        'meta/tests/migrations/test_v537_hcm_payroll_item.py',
        'meta/tests/migrations/test_document_extraction_migration.py',
        'meta/tests/migrations/test_v628_attribute_dictionary_stable_refs.py',
    ),

    BACKEND_SQLITE: (),
})
# 兼容别名（历史调用方/契约测试使用）
PG_READY_TEST_FILES: Tuple[str, ...] = TEST_READY_FILES[BACKEND_PG]


def ready_test_files(backend: Any) -> Tuple[str, ...]:
    """返回指定后端的就绪测试白名单；未登记后端返回空集（闸门显式 unsupported）。"""
    return TEST_READY_FILES.get(normalize_backend_name(backend), ())


# [多后端 P0-6 / D-3] sqlite-only 用例登记表：非 SQLite 后端下由 conftest 显式 skip
#（打印汇总 + skip reason，禁止静默跳过）。每项必须有 reason / removal_phase。
SQLITE_ONLY_TESTS: Tuple[Dict[str, str], ...] = (
    {
        'test': ('meta/tests/service/tenant/test_tenant_isolation.py'
                 '::test_permission_cache_manager_isolates_tenants'),
        'reason': 'PermissionCacheManager 内部用 sqlite3 :memory: 实现缓存（生产代码 SQLite 依赖）',
        'removal_phase': 'P2/M3：缓存存储后端无关化后移除',
    },
    {
        'test': ('meta/tests/service/tenant/test_tenant_cross_tenant_boundary.py'
                 '::test_job_run_store_cross_tenant_isolated'),
        'reason': '用例自建 sqlite3 :memory: 表验证 JobRunStore（测试写法 SQLite 专有）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': ('meta/tests/service/tenant/test_tenant_cross_tenant_boundary.py'
                 '::test_fulfillment_qty_materializer_cross_tenant_isolated'),
        'reason': '用例自建临时 .db 文件验证 FulfillmentQtyMaterializer（测试写法 SQLite 专有）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': ('meta/tests/service/tenant/test_tenant_cross_tenant_boundary.py'
                 '::test_status_projection_cross_tenant_isolated'),
        'reason': '用例自建临时 .db 文件验证 status_projection（测试写法 SQLite 专有）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/service/tenant/test_tenant_paths_all.py',
        'reason': '整文件验证 SQLiteAdapter / 原生 sqlite3 连接与 PRAGMA 探针的租户查询路径（含缓存键按库路径语义）',
        'removal_phase': 'P2/M3：按 make_ds/当前后端适配器重写查询路径与缓存探针后移除',
    },
    {
        'test': 'meta/tests/post_v2_1/audit_help/test_audit_translation.py',
        'reason': '整文件直连 meta/architecture.db（sqlite3）校验审计翻译（SQLite 专有独立库）',
        'removal_phase': 'P2/M3：改为平台 ds 查询或登记 SQLite 兼容桥后移除',
    },
    {
        'test': 'meta/tests/post_v2_1/audit_help/test_audit_tx_trace_v2_1.py',
        'reason': '整文件直连 meta/architecture.db（sqlite3 + PRAGMA table_info）校验审计事务轨迹',
        'removal_phase': 'P2/M3：改为平台 ds 查询后移除',
    },
    {
        'test': 'meta/tests/post_v2_1/audit_help/test_owner_chain_v2_1.py',
        'reason': '整文件直连 meta/architecture.db（sqlite3）校验 owner_chain',
        'removal_phase': 'P2/M3：改为平台 ds 查询后移除',
    },
    {
        'test': 'meta/tests/architecture/test_pii_metadata_guard.py',
        'reason': '整文件在内存 sqlite3 自建权限表并校验 sync_all 派生权限码（SQLite 专有测试写法）',
        'removal_phase': 'P2/M3：改走 make_ds/provider schema 后移除',
    },
    {
        'test': 'meta/tests/architecture/test_tenant_config_layering_guards.py',
        'reason': '整文件在内存 sqlite3 自建租户配置表跑种子（SQLite 专有测试写法）',
        'removal_phase': 'P2/M3：改走 make_ds/db fixture 后移除',
    },
    {
        'test': 'meta/tests/services/test_return_disposition_guard.py',
        'reason': '整文件依赖 memory_template_conn（sqlite 模板库复制夹具，已登记 SQLITE_ONLY_SCAFFOLDS）',
        'removal_phase': 'P2/M3：memory_template_conn 改 provider 种子/克隆后移除',
    },
    {
        'test': 'meta/tests/services/test_vendor_invoice_match.py',
        'reason': '整文件依赖 _vendor_invoice_helpers.make_env（直接构造 SQLiteAdapter，已登记 SQLITE_ONLY_SCAFFOLDS）',
        'removal_phase': 'P2/M3：_vendor_invoice_helpers 改 db/make_ds 后移除',
    },
    {
        'test': 'meta/tests/services/test_vendor_invoice_posting_policy.py',
        'reason': '整文件依赖 _vendor_invoice_helpers.make_env（直接构造 SQLiteAdapter，已登记 SQLITE_ONLY_SCAFFOLDS）',
        'removal_phase': 'P2/M3：_vendor_invoice_helpers 改 db/make_ds 后移除',
    },
    {
        'test': 'meta/tests/services/test_transport_fulfillment_alignment.py',
        'reason': '整文件在内存 sqlite3 自建 v508 视图/写穿透触发器并用 PRAGMA 校验索引（SQLite 触发器方言）',
        'removal_phase': 'P2/M3：v508 视图/触发器 PG 等价实现或改由迁移装载后移除',
    },
    {
        'test': 'meta/tests/services/test_reversal_unique_indexes.py',
        'reason': '整文件调用 v505.migrate/verify(db_path)（迁移实现直连 sqlite3 + PRAGMA index_list/index_info/table_info）',
        'removal_phase': 'P2/M3：v505 迁移支持当前后端适配器后移除',
    },
    {
        'test': 'meta/tests/unit/test_association_engine.py',
        'reason': '整文件依赖 conftest::db_connection 手写 SQLite DDL 建 7 张关联表并分页查询（SQLite 专有夹具）',
        'removal_phase': 'P2/M3：db_connection 依赖迁移到 make_ds/provider 后再评估移除',
    },
    {
        'test': 'meta/tests/unit/test_document_primitives.py::test_seal_provider_defaults_to_none',
        'reason': 'get_seal_provider(None) 触发 ControlParameterResolver 懒取 SQLite 平台库（get_data_source(\'sqlite\')）',
        'removal_phase': 'P2/M3：ControlParameterResolver(None) 后端无关化后移除',
    },
    {
        'test': ('meta/tests/service/runtime/test_runtime_services_contracts.py'
                 '::TestTokenBlacklistService::test_add_and_check_blacklist'),
        'reason': 'TokenBlacklistService 生产实现经 safe_connect 直连 sqlite 文件（meta/token_blacklist.db）',
        'removal_phase': 'P2/M3：token 黑名单存储后端无关化后移除',
    },
    {
        'test': ('meta/tests/service/runtime/test_runtime_services_contracts.py'
                 '::TestTokenBlacklistService::test_token_not_in_blacklist'),
        'reason': 'TokenBlacklistService 生产实现经 safe_connect 直连 sqlite 文件（meta/token_blacklist.db）',
        'removal_phase': 'P2/M3：token 黑名单存储后端无关化后移除',
    },
    {
        'test': ('meta/tests/service/runtime/test_runtime_services_contracts.py'
                 '::TestTokenBlacklistService::test_expired_token_not_blacklisted'),
        'reason': 'TokenBlacklistService 生产实现经 safe_connect 直连 sqlite 文件（meta/token_blacklist.db）',
        'removal_phase': 'P2/M3：token 黑名单存储后端无关化后移除',
    },
    {
        'test': ('meta/tests/service/hu/test_hu_events_all.py'
                 '::test_migration_is_idempotent_and_backfills_duplicates'),
        'reason': '用例自建 SQLite 文件并调用 conn.backup / v421.migrate(db_path)（SQLite 专有迁移入口）',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
    },
    {
        'test': ('meta/tests/service/hu/test_hu_links_posting_all.py'
                 '::test_migration_migrate_verify_backfill_and_rollback'),
        'reason': '用例自建 SQLite 文件并调用 v216.migrate/verify(db_path)（SQLite 专有迁移入口）',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
    },
    {
        'test': ('meta/tests/service/doc_flow/test_doc_flow_edges_all.py'
                 '::test_v215_migration_registers_six_rules_and_is_idempotent'),
        'reason': '用例自建 SQLite 文件并调用 v215.migrate(db_path)（SQLite 专有迁移入口）',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
    },
    {
        'test': ('meta/tests/service/doc_flow/test_doc_flow_edges_all.py'
                 '::test_attach_edge_writes_once_and_degrades_without_rule'),
        'reason': '用例直接 sqlite3.connect(\':memory:\') 建规则表（SQLite 专有测试写法）',
        'removal_phase': 'P2/M3：改走 make_ds/db fixture 后移除',
    },
    {
        'test': ('meta/tests/service/doc_flow/test_doc_flow_edges_all.py'
                 '::test_migration_upserts_two_transfer_rules'),
        'reason': '用例自建 SQLite 文件并调用 v231.migrate(db_path)（SQLite 专有迁移入口）',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
    },
    {
        'test': ('meta/tests/service/location/test_location_resolver.py'
                 '::test_scene_kind_seeds_cover_five'),
        'reason': '用例调用 build_profile_db_file + v425.migrate/verify(db_path)（SQLite 专有文件迁移入口）',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
    },
    {
        'test': ('meta/tests/service/data/test_data_scope_dimension_activation.py'
                 '::TestMigrationV135::test_switches_page_type'),
        'reason': '用例自建 SQLite 文件并调用 v135.migrate/verify(db_path)（SQLite 专有迁移入口）',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
    },
    {
        'test': ('meta/tests/service/data/test_data_scope_dimension_activation.py'
                 '::TestMigrationV135::test_rerun_is_idempotent'),
        'reason': '用例自建 SQLite 文件并调用 v135.migrate(db_path)（SQLite 专有迁移入口）',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
    },
    {
        'test': ('meta/tests/service/data/test_data_scope_dimension_activation.py'
                 '::TestMigrationV135::test_missing_menus_table_fails'),
        'reason': '用例自建 SQLite 文件并调用 v135.migrate/verify(db_path)（SQLite 专有迁移入口）',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
    },
    {
        'test': ('meta/tests/service/data/test_data_scope_dimension_activation.py'
                 '::TestMigrationV135::test_menu_row_missing_skips'),
        'reason': '用例自建 SQLite 文件并调用 v135.migrate/verify(db_path)（SQLite 专有迁移入口）',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
    },
    {
        'test': ('meta/tests/service/data/test_data_scope_dimension_activation.py'
                 '::TestMigrationV135::test_rollback_restores_object_list'),
        'reason': '用例自建 SQLite 文件并调用 v135.migrate(db_path)（SQLite 专有迁移入口）',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
    },
    {
        'test': ('meta/tests/service/f1/test_f1_party_view_facets.py'
                 '::TestSamplingRealSchema::test_schema_objects_created'),
        'reason': 'fixture facets_env 走 get_data_source + _snapshot_db 直连 SQLite 文件（PG profile 禁止回退）',
        'removal_phase': 'P2/M3：facets_env 改为后端无关 seed 后移除',
    },
    {
        'test': ('meta/tests/service/f1/test_f1_party_view_facets.py'
                 '::TestSamplingRealSchema::test_partial_unique_index_ddl'),
        'reason': 'fixture facets_env 走 get_data_source + _snapshot_db 直连 SQLite 文件（PG profile 禁止回退）',
        'removal_phase': 'P2/M3：facets_env 改为后端无关 seed 后移除',
    },
    {
        'test': ('meta/tests/service/permission/test_permission_set.py'
                 '::TestP13T4UIPermissionSetAPI::test_api_list_permission_sets'),
        'reason': '用例经 create_app() 走 API 栈，PG 测试命名空间需先绑定用例数据源（计划 D-2）',
        'removal_phase': 'P2/M3：create_app 测试绑定改造后移除',
    },
    {
        'test': ('meta/tests/service/position/test_position_master_data.py'
                 '::test_job_family_code_unique_and_status_enum'),
        'reason': '断言 SQLite schema 快照的 status CHECK 约束；PG 快照以 VARCHAR 表达枚举，无 CHECK',
        'removal_phase': 'P2/M3：PG 快照补 CHECK 或用例按后端断言后移除',
    },
    {
        'test': ('meta/tests/service/position/test_position_master_data.py'
                 '::test_position_defaults_and_enum_checks'),
        'reason': '断言 SQLite schema 快照的 hiring_status CHECK 约束；PG 快照以 VARCHAR 表达枚举，无 CHECK',
        'removal_phase': 'P2/M3：PG 快照补 CHECK 或用例按后端断言后移除',
    },
    {
        'test': ('meta/tests/unit/test_runtime_resolver_v101.py'
                 '::TestRuntimeResolverUpward::test_T2_version_direct'),
        'reason': '生产 RuntimeDimensionResolver._get_role_dim_scopes 经 safe_connect 直连 meta/architecture.db（SQLite 文件）',
        'removal_phase': 'P2/M3：架构维度作用域存储后端无关化后移除',
    },
    {
        'test': ('meta/tests/unit/test_runtime_resolver_v101.py'
                 '::TestRuntimeResolverUpward::test_T3_subdomain_from_version'),
        'reason': '生产 RuntimeDimensionResolver._get_role_dim_scopes 经 safe_connect 直连 meta/architecture.db（SQLite 文件）',
        'removal_phase': 'P2/M3：架构维度作用域存储后端无关化后移除',
    },
    {
        'test': 'meta/tests/service/billing/test_billing_due_list.py',
        'reason': '用例断言 billing_due_list CLI/只读工具直连 SQLite 文件（FileNotFoundError 依赖真实文件）',
        'removal_phase': 'P2/M3：billing_due_list 工具支持后端无关只读源后移除',
    },
    {
        'test': ('meta/tests/service/stocking/test_stocking_type_policy_p1a.py'
                 '::test_migration_v519_idempotent_and_backfills_transit'),
        'reason': '用例自建 SQLite 文件并调用 v519.migrate(db_path)（SQLite 专有迁移入口）',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
    },
    {
        'test': ('meta/tests/service/labor/test_labor_costing_p1b.py'
                 '::test_migration_v521_adds_columns_and_rebuilds_view'),
        'reason': '用例自建 SQLite 文件并调用 v521.migrate/verify(db_path)（SQLite 专有迁移入口）',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
    },
    {
        'test': ('meta/tests/service/work_order/test_work_order_coverage_p1c.py'
                 '::test_migration_v522_adds_columns_backfills_and_verifies'),
        'reason': '用例自建 SQLite 文件并调用 v522.migrate/verify(db_path)（SQLite 专有迁移入口）',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
    },
    {
        'test': ('meta/tests/service/transition/test_transition_all.py'
                 '::test_declared_edges_all_pass'),
        'reason': 'meta.tools.transition_conformance._open_table 使用 sqlite3 :memory: 构造判定表（纯内存测试替身）',
        'removal_phase': 'P2/M3：transition_conformance 改用后端无关内存连接后移除',
    },
    {
        'test': ('meta/tests/service/transition/test_transition_all.py'
                 '::test_undeclared_edge_is_detected'),
        'reason': 'meta.tools.transition_conformance._open_table 使用 sqlite3 :memory: 构造判定表（纯内存测试替身）',
        'removal_phase': 'P2/M3：transition_conformance 改用后端无关内存连接后移除',
    },
    {
        'test': ('meta/tests/service/transition/test_transition_all.py'
                 '::test_gate_is_seeded_so_declared_edge_passes'),
        'reason': 'meta.tools.transition_conformance._open_table 使用 sqlite3 :memory: 构造判定表（纯内存测试替身）',
        'removal_phase': 'P2/M3：transition_conformance 改用后端无关内存连接后移除',
    },
    {
        'test': ('meta/tests/service/transition/test_transition_all.py'
                 '::test_conformance_generates_cases_per_variant'),
        'reason': 'meta.tools.transition_conformance._open_table 使用 sqlite3 :memory: 构造判定表（纯内存测试替身）',
        'removal_phase': 'P2/M3：transition_conformance 改用后端无关内存连接后移除',
    },
    {
        'test': 'meta/tests/migrations/test_sales_uninvoiced_view_v420.py',
        'reason': '用例围绕 v420.migrate/verify(db_path) 的 SQLite 文件迁移与视图校验',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
    },
    {
        'test': ('meta/tests/service/attribute/test_attribute_promotion.py'
                 '::test_migration_is_idempotent'),
        'reason': '用例自建 SQLite 文件并调用 v232.migrate/verify(db_path)（SQLite 专有迁移入口）',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
    },
    {
        'test': ('meta/tests/omni/test_omni_rule_engine.py'
                 '::test_v588_seed_idempotent_verify_rollback_and_rules_valid'),
        'reason': '用例自建 SQLite 文件并调用 v588.migrate/verify(db_path)（SQLite 专有迁移入口）',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
    },
    {
        'test': ('meta/tests/service/rule/test_rule_hold_service.py'
                 '::test_v231_installs_table_and_partial_indexes'),
        'reason': '用例直查 sqlite_master 校验 holds 表与部分索引 DDL（SQLite 专有 schema 查询）',
        'removal_phase': 'P2/M3：改走 _migration_schema 后端无关探测后移除',
    },
    {
        'test': ('meta/tests/service/rule/test_rule_hold_service.py'
                 '::test_active_query_uses_partial_index_not_scan'),
        'reason': '用例使用 EXPLAIN QUERY PLAN 校验 SQLite 部分索引命中计划',
        'removal_phase': 'P2/M3：改走后端无关执行计划断言后移除',
    },
    {
        'test': ('meta/tests/omni/test_omni_member_m1_metadata_contract.py'
                 '::test_migration_idempotent_verify_trigger_and_unique_index'),
        'reason': '用例自建 SQLite 文件并调用 v595.migrate/verify(db_path)（SQLite 专有迁移入口）',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
    },
    {
        'test': ('meta/tests/omni/test_omni_policy_metadata_contract.py'
                 '::test_migration_idempotent_verify_trigger_and_rollback'),
        'reason': '用例自建 SQLite 文件并调用 v596.migrate/verify(db_path)（SQLite 专有迁移入口）',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
    },
    {
        'test': ('meta/tests/omni/test_omni_rule_type_contract.py'
                 '::test_v594_rebuild_preserves_rows_indexes_triggers'),
        'reason': '用例自建 SQLite 文件并调用 v594.migrate/verify/rollback(db_path)（SQLite 专有迁移入口）',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
    },
    {
        'test': ('meta/tests/omni/test_omni_member_metadata_contract.py'
                 '::test_migration_idempotent_verify_trigger_partial_index_and_seeds'),
        'reason': '用例自建 SQLite 文件并调用 v593.migrate/verify(db_path)（SQLite 专有迁移入口）',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
    },
    {
        'test': ('meta/tests/omni/test_omni_member_metadata_contract.py'
                 '::test_capability_matrix_defaults_unsupported'),
        'reason': '用例自建 SQLite 文件并调用 v593.migrate(db_path)（SQLite 专有迁移入口）',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
    },
    {
        'test': ('meta/tests/ecommerce/test_ecommerce_channel_metadata_contract.py'
                 '::test_migration_idempotent_triggers_verify_and_rollback'),
        'reason': '用例自建 SQLite 文件并调用 v587.migrate/verify/rollback(db_path)（SQLite 专有迁移入口）',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
    },
    {
        'test': ('meta/tests/ecommerce/test_ecommerce_settlement_metadata_contract.py'
                 '::test_migration_idempotent_triggers_verify_and_rollback'),
        'reason': '用例自建 SQLite 文件并调用 v592.migrate/verify/rollback(db_path)（SQLite 专有迁移入口）',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
    },
    {
        'test': ('meta/tests/service/approval/test_approval_condition_mode.py'
                 '::test_v608_migration_adds_default_all_and_rolls_back'),
        'reason': '用例自建 SQLite 文件并调用 v608.migrate/verify/rollback(db_path)（SQLite 专有迁移入口）',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
    },
    {
        'test': ('meta/tests/service/quality/test_sampling_policy.py'
                 '::test_v638_seed_idempotent_verify_rollback'),
        'reason': '用例自建 SQLite 文件并调用 v638.migrate/verify/rollback(db_path)（SQLite 专有迁移入口）',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
    },
    {
        'test': ('meta/tests/service/quality/test_sampling_policy.py'
                 '::test_v639_ddl_extend_idempotent_verify_rollback'),
        'reason': '用例自建 SQLite 文件并调用 v639.migrate/verify/rollback(db_path)（SQLite 专有迁移入口）',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
    },
    {
        'test': ('meta/tests/service/subflow/test_subflow_scenario.py'
                 '::test_template_store_lifecycle'),
        'reason': '用例 monkeypatch _get_db_path 指向临时 SQLite 文件，SubflowTemplateStore 走 safe_connect sqlite3 直连',
        'removal_phase': 'P2/M3：SubflowTemplateStore 改数据源注入后移除',
    },
    {
        'test': ('meta/tests/api/test_db_admin_api.py'
                 '::TestDBAdminAPI::test_db_backup_creates_file'),
        'reason': 'db.backup 端点对 SQLite 数据文件执行文件级备份（sqlite3 直连），PG 后端无文件级备份语义',
        'removal_phase': 'P2/M3：db_admin_api 备份/恢复实现 PG 分支后移除',
    },
    {
        'test': ('meta/tests/api/test_db_admin_api.py'
                 '::TestDBAdminAPI::test_db_recover_dry_run'),
        'reason': 'db.recover 端点对 SQLite 备份文件做 dry_run 校验（sqlite3 直连），PG 后端无文件级恢复语义',
        'removal_phase': 'P2/M3：db_admin_api 备份/恢复实现 PG 分支后移除',
    },
    # P2 第六十一批 sqlite-only 登记（11）
    {
        'test': ('meta/tests/api/test_menu_permission_api.py'
                 '::TestMenuPermissionAPI::test_create_then_update_then_delete_menu'),
        'reason': '菜单权限 CRUD 依赖 SQLite base_test 菜单种子（PG 种子未初始化 menus/menu_permissions）',
        'removal_phase': 'P2/M3：菜单种子纳入 PG 会话种子对齐后移除',
    },
    {
        'test': ('meta/tests/service/serial/test_serial_adjustment_count_posting.py'
                 '::test_status_transfer_changes_quality_only'),
        'reason': '用例以字符串 source_line_id（1:out）写入 PG INTEGER 列（SQLite 动态类型容忍）',
        'removal_phase': 'P2/M3：schema 类型漂移收敛或改用整型标识后移除',
    },
    {
        'test': ('meta/tests/service/sales/test_sales_return_lifecycle.py'
                 '::test_post_partial_restock_and_scrap'),
        'reason': '用例以字符串 source_line_id（201:1）写入 PG INTEGER 列（SQLite 动态类型容忍）',
        'removal_phase': 'P2/M3：schema 类型漂移收敛或改用整型标识后移除',
    },
    {
        'test': ('meta/tests/service/sales/test_sales_return_lifecycle.py'
                 '::test_post_is_idempotent_per_event_key'),
        'reason': '用例以字符串 source_line_id（201:1）写入 PG INTEGER 列（SQLite 动态类型容忍）',
        'removal_phase': 'P2/M3：schema 类型漂移收敛或改用整型标识后移除',
    },
    {
        'test': ('meta/tests/service/sales/test_sales_return_lifecycle.py'
                 '::test_post_return_to_customer_is_net_zero_and_counted'),
        'reason': '用例以字符串 source_line_id（201:1）写入 PG INTEGER 列（SQLite 动态类型容忍）',
        'removal_phase': 'P2/M3：schema 类型漂移收敛或改用整型标识后移除',
    },
    {
        'test': ('meta/tests/service/sales/test_sales_return_lifecycle.py'
                 '::test_post_repair_moves_to_blocked'),
        'reason': '用例以字符串 source_line_id（201:1）写入 PG INTEGER 列（SQLite 动态类型容忍）',
        'removal_phase': 'P2/M3：schema 类型漂移收敛或改用整型标识后移除',
    },
    {
        'test': ('meta/tests/service/task/test_task_group_service.py'
                 '::test_close_does_not_complete_tasks'),
        'reason': '用例建视图引用不存在的 waves 表（SQLite 延迟解析容忍、PG 严格校验）',
        'removal_phase': 'P2/M3：用例视图改引用真实表后移除',
    },
    {
        'test': ('meta/tests/service/inventory/test_inventory_adjustment_service.py'
                 '::test_status_transfer_posts_pair_and_keeps_batch_quality_status'),
        'reason': '用例以字符串 source_line_id（1:out）写入 PG INTEGER 列（SQLite 动态类型容忍）',
        'removal_phase': 'P2/M3：schema 类型漂移收敛或改用整型标识后移除',
    },
    {
        'test': ('meta/tests/service/inventory/test_inventory_adjustment_service.py'
                 '::test_status_transfer_from_blocked_bucket_allows_blocked_batch'),
        'reason': '用例以字符串 source_line_id（1:out）写入 PG INTEGER 列（SQLite 动态类型容忍）',
        'removal_phase': 'P2/M3：schema 类型漂移收敛或改用整型标识后移除',
    },
    {
        'test': ('meta/tests/service/structured/test_structured_logger_integration.py'
                 '::test_structured_logger_log_business'),
        'reason': '用例触发生产 audit_hash.py 直连 meta/architecture.db（sqlite3），PG profile 禁止驱动守卫拦截',
        'removal_phase': 'P2/M3：audit_hash 改走当前后端数据源后移除',
    },
    {
        'test': ('meta/tests/service/reservation/test_reservation_single_writer.py'
                 '::test_closed_reservation_allows_qty_fix_but_stays_closed'),
        'reason': 'inventory_reservations PG CHECK 约束未含 closed 状态（SQLite 无该约束）',
        'removal_phase': 'P2/M3：reservation 状态枚举与 CHECK 约束对齐后移除',
    },
    {
        'test': ('meta/tests/api/test_v2_api_permissions.py'
                 '::TestV2APIPermissions::test_09_permission_role_association'),
        'reason': '关联列表端点返回目标实体字段而非 target_id（SQLite 下该用例因角色创建失败未进入关联分支）',
        'removal_phase': 'P2/M3：关联列表响应契约统一为含 target_id 后移除',
    },
    {
        'test': ('meta/tests/import_export/test_export_pagination_and_options.py'
                 '::TestExportPagination::test_current_page_export_respects_page_size'),
        'reason': '用例断言导出 ≤2 行依赖 SQLite base_test 仅 1 条 domain（PG 种子 5 条 domain）',
        'removal_phase': 'P2/M3：用例改为自建数据或按实际种子行数断言后移除',
    },
    {
        'test': ('meta/tests/import_export/test_export_pagination_and_options.py'
                 '::TestEnumDropdownFix::test_relationship_export_has_enum_dropdown'),
        'reason': 'PG 会话种子下 relationship.relation_type 导出列未生成 enum 下拉（元数据枚举来源差异）',
        'removal_phase': 'P2/M3：枚举下拉元数据来源后端无关化后移除',
    },
    {
        'test': ('meta/tests/import_export/test_export_pagination_and_options.py'
                 '::TestEnumDropdownFix::test_relationship_template_has_enum_dropdown'),
        'reason': 'PG 会话种子下 relationship.relation_type 导入模板列未生成 enum 下拉（元数据枚举来源差异）',
        'removal_phase': 'P2/M3：枚举下拉元数据来源后端无关化后移除',
    },
    {
        'test': ('meta/tests/service/pricing/test_pricing_condition_guards.py'
                 '::TestRateTypeLimitsMigration::test_migrate_is_idempotent_and_verifiable'),
        'reason': 'v303 迁移用例自建 SQLite 文件并调用 sqlite3.connect / PRAGMA（测试写法 SQLite 专有）',
        'removal_phase': 'P2/M3：迁移用例改走后端无关适配器或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/quality/test_quality_case_action_sync.py'
                 '::test_v642_repairs_drift_and_is_idempotent'),
        'reason': 'v642 迁移用例以 sqlite3.connect 建临时 .db 文件验证（测试写法 SQLite 专有）',
        'removal_phase': 'P2/M3：迁移用例改走后端无关适配器或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/hcm/test_hcm_core_enums.py'
                 '::test_migrate_seeds_idempotently'),
        'reason': 'v475 枚举迁移用例以 sqlite3.connect 建临时 .db 文件验证（测试写法 SQLite 专有）',
        'removal_phase': 'P2/M3：迁移用例改走后端无关适配器或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/hcm/test_hcm_core_enums.py'
                 '::test_rollback_removes_only_own_enums'),
        'reason': 'v475 枚举迁移回滚用例以 sqlite3.connect 建临时 .db 文件验证（测试写法 SQLite 专有）',
        'removal_phase': 'P2/M3：迁移用例改走后端无关适配器或拆入 sqlite-only 套件后移除',
    },
    # P2 第六十三批 sqlite-only 用例级登记（37）
    {
        'test': ('meta/tests/unit/test_l18_meta_policy.py'
                 '::test_ddl_authority_uses_guarded_sync_only'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/schema/test_drift_and_table_naming.py'
                 '::test_comparator_ignores_generator_injected_system_columns'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/delivery/test_delivery_discrepancy_config.py'
                 '::test_verify_requires_variance_reason'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/delivery/test_delivery_discrepancy_config.py'
                 '::test_migrate_is_idempotent'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/sourcing/test_sourcing_permission_normalization.py'
                 '::test_migrate_normalizes_menus_and_keeps_double_segment'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/sourcing/test_sourcing_permission_normalization.py'
                 '::test_verify_fails_before_normalization'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/bo/test_bo_message_recording.py'
                 '::test_record_result_messages_writes_occurrence'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/bo/test_bo_message_recording.py'
                 '::test_same_transaction_is_deduped'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/bo/test_bo_message_recording.py'
                 '::test_record_failure_is_fail_open'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/bo/test_bo_message_recording.py'
                 '::test_success_result_is_not_recorded'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/v007/test_v007_42_heartbeat.py'
                 '::TestDBHeartbeat::test_heartbeat_init'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/v007/test_v007_42_heartbeat.py'
                 '::TestDBHeartbeat::test_heartbeat_start_stop'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/v007/test_v007_42_heartbeat.py'
                 '::TestDBHeartbeat::test_heartbeat_runs_quick_check'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/v007/test_v007_42_heartbeat.py'
                 '::TestDBHeartbeat::test_heartbeat_disabled'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/attachment/test_attachment_tenant_scope.py'
                 '::test_upload_writes_tenant_storage_key_and_row'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/attachment/test_attachment_tenant_scope.py'
                 '::test_cross_tenant_read_is_invisible'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/attachment/test_attachment_metadata_ssot.py'
                 '::test_t_ssot_2_migrated_db_matches_enum'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/notification/test_notification_p2_guards.py'
                 '::TestV290Migration::test_dedupe_and_indexes'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/notification/test_notification_p2_guards.py'
                 '::TestV290Migration::test_idempotent_and_verify'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/notification/test_notification_p2_guards.py'
                 '::TestV290Migration::test_skip_when_tables_missing'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/work_order/test_work_order_operation_trace.py'
                 '::TestDefinitionTraceMigration::test_migration_adds_columns_and_indexes'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/work_order/test_work_order_operation_trace.py'
                 '::TestDefinitionTraceMigration::test_migration_is_idempotent'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/work_order/test_work_order_operation_trace.py'
                 '::TestDefinitionTraceMigration::test_rollback_drops_indexes_keeps_columns'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/api/test_skill_metadata_contract.py'
                 '::test_new_tables_aligned_across_yaml_migration_and_generated'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/api/test_skill_metadata_contract.py'
                 '::test_v599_verify_on_temporary_db'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/2026/test_2026_08_28_backend_dual_track.py'
                 '::TestSchemaRename::test_new_tables_exist'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/2026/test_2026_08_28_backend_dual_track.py'
                 '::TestSchemaRename::test_old_tables_deprecated'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/2026/test_2026_08_28_backend_dual_track.py'
                 '::TestSchemaRename::test_permission_set_row_count'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/2026/test_2026_08_28_backend_dual_track.py'
                 '::TestSchemaRename::test_org_row_count'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/2026/test_2026_08_28_backend_dual_track.py'
                 '::TestSchemaRename::test_user_permission_set_row_count'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/2026/test_2026_08_28_backend_dual_track.py'
                 '::TestSchemaRename::test_org_functions_row_count'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/sourcing/test_sourcing_rule_seeds.py'
                 '::test_migration_idempotent_and_gate_clean[sourcing_rule-path0]'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/sourcing/test_sourcing_rule_seeds.py'
                 '::test_migration_idempotent_and_gate_clean[sourcing_mode_policy-path1]'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_model.py'
                 '::test_datasource_can_read_generated_tables'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_model.py'
                 '::test_migration_creates_all_tables_and_indexes'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_model.py'
                 '::test_migration_is_idempotent'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/inventory/test_inventory_segment_migration.py'
                 '::test_migration_applies'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/inventory/test_inventory_segment_migration.py'
                 '::test_backfill_owned_and_zero_sentinels'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/inventory/test_inventory_segment_migration.py'
                 '::test_segment_schema_seeds'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/inventory/test_inventory_segment_migration.py'
                 '::test_migration_is_idempotent'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/inventory/test_inventory_segment_migration.py'
                 '::test_verify_passes'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/inventory/test_inventory_segment_migration.py'
                 '::test_rollback_refuses_non_owned'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/inventory/test_inventory_segment_migration.py'
                 '::test_rollback_cleans_when_all_owned'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/_consolidated/test_p1_custom_domains.py'
                 '::TestValueHelpValidation::test_value_help_validation_pass_valid_value'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/_consolidated/test_p1_custom_domains.py'
                 '::TestOpsServer::test_ops_health_endpoint'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/_consolidated/test_p1_custom_domains.py'
                 '::TestOpsServer::test_ops_db_status'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    # P2 第六十四批 sqlite-only 用例级登记（131）
    {
        'test': ('meta/tests/_consolidated/test_p1_custom_domains.py'
                 '::TestOpsServer::test_ops_audit_logs'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/_consolidated/test_p1_custom_domains.py'
                 '::TestOpsServer::test_ops_security_dashboard'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_target_writeback.py'
                 '::test_completed_writes_signed_attachment'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_target_writeback.py'
                 '::test_writeback_is_idempotent'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_target_writeback.py'
                 '::test_not_supported_skips_without_fake_attachment'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_target_writeback.py'
                 '::test_original_attachment_bytes_unchanged'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/api/test_skill_api.py'
                 '::test_self_declare_evidence_submit_and_admin_verify'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/api/test_skill_api.py'
                 '::test_admin_adjust_level_and_reject_flow'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/api/test_skill_api.py'
                 '::test_permission_denied_without_verify_permission'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/api/test_skill_api.py'
                 '::test_self_skill_withdraw_and_duplicate_error'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/interceptor/test_interceptor_phase2_hook.py'
                 '::TestInterceptorFeatureFlagHook::test_flag_off_uses_legacy_path'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/interceptor/test_interceptor_phase2_hook.py'
                 '::TestInterceptorFeatureFlagHook::test_flag_on_calls_hook'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/interceptor/test_interceptor_phase2_hook.py'
                 '::TestInterceptorFeatureFlagHook::test_hook_returns_true_skips_legacy'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/interceptor/test_interceptor_phase2_hook.py'
                 '::TestInterceptorFeatureFlagHook::test_hook_returns_false_falls_back_to_legacy'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/interceptor/test_interceptor_phase2_hook.py'
                 '::TestInterceptorFeatureFlagHook::test_hook_with_intent_injects_condition'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/interceptor/test_interceptor_phase2_hook.py'
                 '::TestInterceptorFeatureFlagHook::test_hook_with_no_intent_allows_all'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/interceptor/test_interceptor_phase2_hook.py'
                 '::TestInterceptorFeatureFlagHook::test_hook_exception_falls_back_safely'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/interceptor/test_interceptor_phase2_hook.py'
                 '::TestInterceptorFeatureFlagHook::test_admin_skips_hook'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/core/test_fulfillment_source_profile.py'
                 '::TestResolveProfile::test_ambiguous_profiles'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/core/test_fulfillment_source_profile.py'
                 '::TestResolveProfile::test_channel_not_allowed'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/core/test_fulfillment_source_profile.py'
                 '::TestResolveProfile::test_csv_channels_fallback'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/core/test_fulfillment_source_profile.py'
                 '::TestResolveProfile::test_disabled_profile_rejected'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/core/test_fulfillment_source_profile.py'
                 '::TestResolveProfile::test_invalid_channel_rejected'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/core/test_fulfillment_source_profile.py'
                 '::TestResolveProfile::test_missing_profile_is_fail_closed'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/core/test_fulfillment_source_profile.py'
                 '::TestResolveProfile::test_resolve_by_explicit_key'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/core/test_fulfillment_source_profile.py'
                 '::TestResolveProfile::test_resolve_by_type_and_channel'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/core/test_fulfillment_source_profile.py'
                 '::TestSelfCheck::test_bad_basis_flagged'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/core/test_fulfillment_source_profile.py'
                 '::TestSelfCheck::test_clean_rows_pass'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/core/test_fulfillment_source_profile.py'
                 '::TestSelfCheck::test_inbound_with_ship_flagged'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/core/test_fulfillment_source_profile.py'
                 '::TestSelfCheck::test_missing_table'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/core/test_fulfillment_source_profile.py'
                 '::TestSeedMigration::test_migrate_is_idempotent'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/core/test_fulfillment_source_profile.py'
                 '::TestSeedMigration::test_rollback_removes_seeds'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/core/test_fulfillment_source_profile.py'
                 '::TestSeedMigration::test_seed_and_verify'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/core/test_fulfillment_source_profile.py'
                 '::TestEnumMigration::test_migrate_is_idempotent'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/core/test_fulfillment_source_profile.py'
                 '::TestEnumMigration::test_register_and_verify'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/core/test_fulfillment_source_profile.py'
                 '::TestEnumMigration::test_rollback_removes_enums'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/serial/test_serial_write_ssot.py'
                 '::test_create_or_get_is_idempotent_and_normalizes'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/serial/test_serial_write_ssot.py'
                 '::test_create_or_get_conflict_returns_existing'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/serial/test_serial_write_ssot.py'
                 '::test_create_or_get_skips_create_event_for_production_path'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/serial/test_serial_write_ssot.py'
                 '::test_restore_to_stores_is_idempotent'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/serial/test_serial_write_ssot.py'
                 '::test_rebuild_projection_repairs_tampered_projection'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/serial/test_serial_write_ssot.py'
                 '::test_verify_projection_reports_diff'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/serial/test_serial_write_ssot.py'
                 '::test_insert_txn_same_anchor_is_idempotent'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/serial/test_serial_write_ssot.py'
                 '::test_v419_migration_dedups_and_rolls_back'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/work/test_work_definition_sequence_schema.py'
                 '::TestTable::test_dangling_definition_rejected'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/work/test_work_definition_sequence_schema.py'
                 '::TestTable::test_operation_without_sequence_allowed'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/assignment/test_assignment_permission_grant.py'
                 '::test_migration_seeds_permission_codes'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/assignment/test_assignment_permission_grant.py'
                 '::test_migration_rollback_removes_codes'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_create_entry.py'
                 '::test_scenes_expose_business_object_and_defaults'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_create_entry.py'
                 '::test_list_requests_filters_by_business_object_id'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_create_entry.py'
                 '::test_documents_must_be_linked_to_business_object'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_create_entry.py'
                 '::test_signed_availability_and_variant_download'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/archive/test_archive_change_events.py'
                 '::TestArchiveChangeEvents::test_archives_only_expired'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/archive/test_archive_change_events.py'
                 '::TestArchiveChangeEvents::test_dry_run_does_not_modify'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/archive/test_archive_change_events.py'
                 '::TestArchiveChangeEvents::test_copy_failure_keeps_source_rows'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/archive/test_archive_change_events.py'
                 '::TestArchiveChangeEvents::test_legacy_archive_table_gets_missing_columns'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/archive/test_archive_change_events.py'
                 '::TestArchiveChangeEvents::test_batch_over_500_archives_all'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/archive/test_archive_change_events.py'
                 '::TestArchiveChangeEvents::test_archives_also_cleans_inbox_and_deliveries'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/archive/test_archive_change_events.py'
                 '::TestArchiveChangeEvents::test_archive_action_logged_to_audit'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/real/test_real_data_scenario.py'
                 '::TestRealDataScenario::test_select_parent_plus_leaf_domain'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/real/test_real_data_scenario.py'
                 '::TestRealDataScenario::test_only_leaf_domain_selected'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/real/test_real_data_scenario.py'
                 '::TestRealDataScenario::test_all_domains_including_leaves'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/item/test_item_barcode_service.py'
                 '::test_create_syncs_derived_column_and_audits'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/item/test_item_barcode_service.py'
                 '::test_primary_barcode_wins_over_earlier_global_code'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/item/test_item_barcode_service.py'
                 '::test_store_barcode_resolves_only_in_its_store'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/item/test_item_barcode_service.py'
                 '::test_conflicting_store_and_global_codes_are_rejected'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/item/test_item_barcode_service.py'
                 '::test_plu_resolves_with_quantity_left_to_pos'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/item/test_item_barcode_service.py'
                 '::test_unknown_barcode_returns_none'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/item/test_item_barcode_service.py'
                 '::test_duplicate_global_barcode_rejected'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/item/test_item_barcode_service.py'
                 '::test_second_primary_barcode_rejected'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/item/test_item_barcode_service.py'
                 '::test_uom_must_exist_in_item_conversions'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/item/test_item_barcode_service.py'
                 '::test_location_must_be_store'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/item/test_item_barcode_service.py'
                 '::test_plu_rejected_for_service_item'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/item/test_item_barcode_service.py'
                 '::test_derived_column_payload_is_stripped'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/item/test_item_barcode_service.py'
                 '::test_deactivate_primary_clears_derived_column'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/item/test_item_barcode_service.py'
                 '::test_delete_recomputes_derived_column'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/item/test_item_barcode_service.py'
                 '::test_update_barcode_value_resyncs_derived'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/item/test_item_barcode_service.py'
                 '::test_update_primary_flag_resyncs_derived'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/item/test_item_barcode_service.py'
                 '::test_update_status_inactive_resyncs_and_stops_resolving'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/item/test_item_barcode_service.py'
                 '::test_store_plu_resolves_in_store_only'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/item/test_item_barcode_service.py'
                 '::test_global_plu_resolves_in_any_store'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/item/test_item_barcode_service.py'
                 '::test_other_store_code_is_not_visible'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/item/test_item_barcode_service.py'
                 '::test_resolve_prefers_barcode_uom'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/item/test_item_barcode_service.py'
                 '::test_resolve_falls_back_to_sales_uom'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/item/test_item_barcode_service.py'
                 '::test_derived_column_matches_global_resolution'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_platform_routing.py'
                 '::TestResolveAuditDataSource::test_routing_off_returns_business_ds'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_platform_routing.py'
                 '::TestResolveAuditDataSource::test_routing_on_returns_platform_ds'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_platform_routing.py'
                 '::TestResolveAuditDataSource::test_get_platform_data_source_ignores_binding'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_platform_routing.py'
                 '::TestResolveAuditDataSource::test_platform_ds_falls_back_to_meta_db_path'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_platform_routing.py'
                 '::TestAuditConsumerWiring::test_audit_logger_uses_business_ds_when_routing_off'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_platform_routing.py'
                 '::TestAuditConsumerWiring::test_audit_logger_uses_platform_ds_when_routing_on'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_platform_routing.py'
                 '::TestAuditConsumerWiring::test_explicit_audit_data_source_wins'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_platform_routing.py'
                 '::TestAuditConsumerWiring::test_manage_service_audit_ds_follows_platform'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_platform_routing.py'
                 '::TestAuditWriteEndToEnd::test_audit_write_lands_in_platform_not_app'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_platform_routing.py'
                 '::TestAuditWriteEndToEnd::test_routing_off_writes_into_business_db'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_platform_routing.py'
                 '::TestAuditDerivedReadRouting::test_routing_on_reads_platform_db'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_platform_routing.py'
                 '::TestAuditDerivedReadRouting::test_routing_off_reads_business_db'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_platform_routing.py'
                 '::TestAuditDerivedReadRouting::test_routing_on_without_audit_tables_falls_back_to_created_at'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_platform_routing.py'
                 '::TestAssociationAuditRouting::test_association_engine_audit_uses_platform_ds'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_platform_routing.py'
                 '::TestAssociationAuditRouting::test_query_audit_logs_reads_platform_ds'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_shipment_advice.py'
                 '::test_advice_writes_event_only'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_shipment_advice.py'
                 '::test_advice_rejected_before_ship'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_shipment_advice.py'
                 '::test_advice_requires_at_least_one_field'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_shipment_advice.py'
                 '::test_advice_idempotent_by_advice_no'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_shipment_advice.py'
                 '::test_advice_without_advice_no_is_new_fact'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_shipment_advice.py'
                 '::test_advice_expected_at_uses_declared_hours'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_shipment_advice.py'
                 '::test_steps_without_declaration_have_no_advice_fields'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_shipment_advice.py'
                 '::test_advice_received_closes_overdue'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_shipment_advice.py'
                 '::test_advice_overdue_does_not_feed_jeopardy'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_orchestration_ssot_guards.py'
                 '::test_generic_hold_endpoint_defaults_to_record'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_orchestration_ssot_guards.py'
                 '::test_orchestration_hold_lands_stop_mode_and_yaml_change_is_inert'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_orchestration_ssot_guards.py'
                 '::test_apply_change_reads_snapshot_not_task_meta'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_orchestration_ssot_guards.py'
                 '::test_replan_supersedes_old_run_without_touching_snapshot'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_orchestration_ssot_guards.py'
                 '::test_publish_gate_uses_yaml_action_set'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_step_hold_dispatch.py'
                 '::test_pending_task_not_promoted_until_release'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_step_hold_dispatch.py'
                 '::test_ready_task_rejects_claim'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_step_hold_dispatch.py'
                 '::test_in_progress_task_suspended_and_released_back'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_step_hold_dispatch.py'
                 '::test_terminal_task_only_records_event'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_step_hold_dispatch.py'
                 '::test_compensating_task_rejects_hold'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_step_hold_dispatch.py'
                 '::test_unknown_hold_code_rejected'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_step_hold_dispatch.py'
                 '::test_progress_exposes_holds_detail'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
    },
    {
        'test': 'meta/tests/service/employment/test_employment_assignment_model.py::test_assignment_type_enum_and_secondary_coexistence',
        'reason': '用例断言 sqlite3.IntegrityError 异常语义（PG 抛 psycopg2 异常类型，测试写法 SQLite 专有）',
        'removal_phase': 'P2/M3：异常断言改为后端无关（捕获适配器异常基类）后移除',
    },
    {
        'test': 'meta/tests/service/employment/test_employment_assignment_model.py::test_probation_extension_creates_new_effective_version',
        'reason': '用例断言 sqlite3.IntegrityError 异常语义（PG 抛 psycopg2 异常类型，测试写法 SQLite 专有）',
        'removal_phase': 'P2/M3：异常断言改为后端无关（捕获适配器异常基类）后移除',
    },
    {
        'test': 'meta/tests/service/fulfillment/test_fulfillment_routing_start_run.py::test_fallback_uses_mixed_template',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/service/fulfillment/test_fulfillment_routing_start_run.py::test_service_route_hits_service_template',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/service/fulfillment/test_fulfillment_routing_start_run.py::test_start_run_is_idempotent_for_definition_versions',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/service/fulfillment/test_fulfillment_routing_start_run.py::test_stock_route_starts_run_with_line_refs',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/service/org/test_org_domain_permission_regression.py::OrgDomainPermissionRegressionTest::test_security_cutover_permission_scope_snapshot_zero_diff',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/service/self/test_self_service_document_registry.py::test_configure_person_document_registry_wires_real_adapter',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/service/self/test_self_service_document_registry.py::test_cross_tenant_lookup_by_verify_code',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/service/self/test_self_service_document_registry.py::test_expired_and_revoked_status_mapping',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/service/self/test_self_service_document_registry.py::test_unknown_code_returns_not_found',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/service/self/test_self_service_document_registry.py::test_valid_code_returns_whitelist_from_person_documents',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_api_list.py::test_business_object_type_filter',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_api_list.py::test_multi_status',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_api_list.py::test_pagination_and_total',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_api_list.py::test_q_combined_with_status',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_api_list.py::test_q_matches_subject_or_request_no',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_api_list.py::test_scene_and_origin',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_api_list.py::test_single_status',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_api_list.py::test_tenant_isolation',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_events_api.py::test_events_ordered_with_payload',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_events_api.py::test_events_request_not_found',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_events_api.py::test_events_tenant_isolation',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/test_org_domain_permissions.py::OrgDomainPermissionBoundaryTest::test_only_security_purpose_can_grant',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/test_org_domain_permissions.py::OrgDomainPermissionBoundaryTest::test_scope_delegates_to_new_hierarchy_when_security_new',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/test_org_domain_permissions.py::OrgDomainPermissionBoundaryTest::test_security_switch_fail_closed_when_hierarchy_missing',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/tools/test_governance_ops_inspect.py::test_cli_healthy_and_alert_exit_codes',
        'reason': '用例自建 sqlite3 连接/SQLiteAdapter 夹具（测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/tools/test_governance_ops_inspect.py::test_push_alerts_reuses_alert_monitor_and_skips_no_config',
        'reason': '用例自建 sqlite3 连接/SQLiteAdapter 夹具（测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/api/test_supplier_compare_api.py::test_blind_mode_masks_supplier_name_after_due',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/api/test_supplier_compare_api.py::test_comparison_converts_currency_and_marks_best',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/api/test_supplier_compare_api.py::test_comparison_converts_uom_to_negotiation_unit',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/api/test_supplier_compare_api.py::test_comparison_missing_fx_rate_returns_422',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/api/test_supplier_compare_api.py::test_comparison_uom_conversion_missing_returns_422',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/api/test_supplier_compare_api.py::test_effective_responses_exclude_old_revision',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/api/test_supplier_compare_api.py::test_expired_response_excluded_from_comparison',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/api/test_supplier_compare_api.py::test_open_mode_returns_comparison_matrix',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/api/test_supplier_compare_api.py::test_sealed_before_due_returns_403',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/api/test_rf_telemetry_api.py::test_duplicate_event_id_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/api/test_rf_telemetry_api.py::test_oversized_body_rejected',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/api/test_rf_telemetry_api.py::test_requires_login',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/api/test_rf_telemetry_api.py::test_sensitive_props_are_stripped',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/api/test_rf_telemetry_api.py::test_unknown_event_type_rejected',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/omni/test_omni_task_kind_extension.py::test_v590_rebuilds_task_kind_check_and_keeps_data',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/service/menu/test_menu_seed_fields.py::test_menu_fields_written_and_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/service/menu/test_menu_seed_fields.py::test_missing_required_permission_reports_error',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/service/menu/test_menu_seed_fields.py::test_required_any_permission_list_is_dumped',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/service/self/test_self_service_seed.py::test_manual_edit_is_not_overwritten',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/service/self/test_self_service_seed.py::test_migrate_requires_catalog_table',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/service/self/test_self_service_seed.py::test_qualification_renewal_is_inactive',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/service/self/test_self_service_seed.py::test_seed_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/service/self/test_self_service_seed.py::test_seed_scoped_by_tenant',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/service/self/test_self_service_seed.py::test_seed_writes_three_catalog_items',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/service/self/test_self_service_seed.py::test_verify_and_rollback',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_expiry_job.py::test_expiry_handler_reports_success_and_failed_tenants',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_expiry_job.py::test_run_expire_converges_all_tenants_and_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_expiry_job.py::test_run_expire_isolates_tenant_failure',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_expiry_job.py::test_run_expire_skips_not_due_and_terminal',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_expiry_job.py::test_status_poll_handler_no_longer_expires',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/test_masterdata_enterprise_validation.py::MasterDataValidationTest::test_check_duplicates_blocks_strong_and_advisory_warn_weak',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/test_masterdata_enterprise_validation.py::MasterDataValidationTest::test_hard_key_duplicate_is_rejected_by_shared_validator',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/test_masterdata_enterprise_validation.py::MasterDataValidationTest::test_import_path_routes_through_same_manage_service',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/test_masterdata_enterprise_validation.py::MasterDataValidationTest::test_inventory_balance_is_fact_not_master_data',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/test_masterdata_enterprise_validation.py::MasterDataValidationTest::test_valid_row_passes',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/tools/test_quality_gate_seed.py::test_confirmed_apply_missing_tables_then_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/tools/test_quality_gate_seed.py::test_template_dry_run_valid_and_apply_requires_confirmed',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v351_collab_identity_alias.py::test_migrate_and_verify_are_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v640__feature_flag_targeting_rules.py::test_migrate_verify_idempotent_and_rollback',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v640__feature_flag_targeting_rules.py::test_unique_flag_priority_and_indexes',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v605_v606_decision_tables.py::test_v605_v606_migrate_idempotent_verify_and_rollback',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v605_v606_decision_tables.py::test_v607_previous_ids_migrate_idempotent_verify',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v352_seed_mdm_permissions.py::test_migrate_seeds_all_codes_and_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v352_seed_mdm_permissions.py::test_verify_fails_when_code_missing',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v352_seed_mdm_permissions.py::test_migrate_skips_when_permissions_table_absent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v667__agent_governance_tables.py::test_migrate_verify_idempotent_and_rollback',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v667__agent_governance_tables.py::test_unique_and_indexes',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v671__execution_ref_and_receipts.py::test_v671_migrate_verify_idempotent_and_rollback',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v631_feature_flag_overrides.py::test_migrate_creates_table_indexes_idempotently',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v631_feature_flag_overrides.py::test_rollback_removes_table',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v666__package_registry_tables.py::test_migrate_verify_idempotent_and_rollback',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v666__package_registry_tables.py::test_unique_version_and_indexes',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v567_retail_promotion_approval.py::test_migrate_seeds_two_permission_codes',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v567_retail_promotion_approval.py::test_migrate_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v567_retail_promotion_approval.py::test_verify_fails_without_permissions',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v567_retail_promotion_approval.py::test_rollback_removes_unbound_permissions',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v567_retail_promotion_approval.py::test_migrate_skips_missing_permission_table',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_vendor_account_match_mode_column.py::test_migrate_adds_column_and_seeds_enum',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_vendor_account_match_mode_column.py::test_migrate_without_enum_tables_still_adds_column',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_vendor_account_match_mode_column.py::test_rollback_removes_column_and_enum',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v637__fleet_rollout_tables.py::test_migrate_verify_idempotent_and_rollback',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v637__fleet_rollout_tables.py::test_unique_constraints_and_indexes',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v629_seed_deployments.py::test_migrate_creates_table_indexes_and_permissions_idempotently',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v629_seed_deployments.py::test_migrate_without_permissions_table_and_rollback',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v547_benefit_action_permissions.py::test_权限码登记齐备',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v547_benefit_action_permissions.py::test_重复执行幂等',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v547_benefit_action_permissions.py::test_缺表跳过',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v547_benefit_action_permissions.py::test_权限码缺失不通过',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v547_benefit_action_permissions.py::test_回滚撤销权限码',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v634__approval_policy_tables.py::test_migrate_creates_tables_indexes_idempotently',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v634__approval_policy_tables.py::test_rollback_removes_tables',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v531_hcm_piece_rate_warning.py::test_建表_幂等_并落预警行',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v531_hcm_piece_rate_warning.py::test_回滚删除表且可重放',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v630_extension_package_installations.py::test_migrate_creates_table_indexes_idempotently',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v630_extension_package_installations.py::test_rollback_removes_table',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_task_kind_profile_mobile_migration.py::test_加列并按kind写入seed',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_task_kind_profile_mobile_migration.py::test_重复执行幂等且终态一致',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v504_auto_menu_duplicate_p2.py::test_migrate_retires_duplicate',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v504_auto_menu_duplicate_p2.py::test_migrate_skips_when_keeper_inactive',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v504_auto_menu_duplicate_p2.py::test_migrate_skips_when_ancestor_inactive',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v504_auto_menu_duplicate_p2.py::test_downgrade_restores',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v503_auto_menu_duplicate.py::test_migrate_retires_only_duplicate',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v503_auto_menu_duplicate.py::test_migrate_keeps_auto_menu_when_keeper_missing',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v503_auto_menu_duplicate.py::test_migrate_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v503_auto_menu_duplicate.py::test_downgrade_restores',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v503_auto_menu_duplicate.py::test_migrate_skips_without_menus_table',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/integration/test_migration_v295_fulfillment_closed.py::test_rebuild_preserves_alter_added_column_and_data',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/integration/test_migration_v295_fulfillment_closed.py::test_rebuild_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v577_retail_member_index.py::test_migrate_creates_member_index_idempotently',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_wms_count_mobile_migration.py::test_放开盘点手持执行',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_wms_count_mobile_migration.py::test_重复执行幂等',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_wms_count_mobile_migration.py::test_回滚恢复禁用',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_wms_count_mobile_migration.py::test_profile缺失时不改数据',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v498_hcm_attendance_request_enums.py::test_播种枚举与验证',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v498_hcm_attendance_request_enums.py::test_重复执行幂等',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v498_hcm_attendance_request_enums.py::test_保留存量枚举',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v498_hcm_attendance_request_enums.py::test_回滚再迁移',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v540_hcm_payroll_input_line_snapshot.py::test_补两列并可空',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v540_hcm_payroll_input_line_snapshot.py::test_重复执行幂等',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v540_hcm_payroll_input_line_snapshot.py::test_缺表时迁移与校验均跳过',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v540_hcm_payroll_input_line_snapshot.py::test_回滚',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v530_hcm_piece_rate_retro_of_id.py::test_加列_幂等_并保留存量行',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v530_hcm_piece_rate_retro_of_id.py::test_回滚移除列且保留数据与唯一约束',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_wms_service_visit_offline_migration.py::test_仅上门服务允许离线',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_wms_service_visit_offline_migration.py::test_重复执行幂等',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_wms_service_visit_offline_migration.py::test_回滚归零',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_wms_service_visit_offline_migration.py::test_service_result异常时前置断言失败',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_wms_service_acceptance_mobile_migration.py::test_放开验收与服务手持执行',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_wms_service_acceptance_mobile_migration.py::test_重复执行幂等',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_wms_service_acceptance_mobile_migration.py::test_回滚恢复禁用',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_wms_service_acceptance_mobile_migration.py::test_profile缺失时不改数据',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v305_purchase_return_origin_delivery.py::test_rename_keeps_data_and_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v305_purchase_return_origin_delivery.py::test_merge_when_both_columns_exist',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v305_purchase_return_origin_delivery.py::test_rollback_restores_old_column',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v502_hcm_menu_cleanup.py::test_migrate_retires_menu_and_permission',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v502_hcm_menu_cleanup.py::test_migrate_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v502_hcm_menu_cleanup.py::test_migrate_skips_when_target_entry_inactive',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v502_hcm_menu_cleanup.py::test_migrate_skips_without_menus_table',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v502_hcm_menu_cleanup.py::test_downgrade_restores_menu',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v563_hcm_recruiting_types.py::test_seeds_four_header_types_and_links_sequences',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v563_hcm_recruiting_types.py::test_migrate_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v563_hcm_recruiting_types.py::test_missing_sequence_raises',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v563_hcm_recruiting_types.py::test_downgrade_removes_new_types',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v563_hcm_recruiting_types.py::test_verify_detects_wrong_sequence',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v559_schema_lint_enum_seed.py::test_播种新枚举与追加值',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v559_schema_lint_enum_seed.py::test_重复执行幂等',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v559_schema_lint_enum_seed.py::test_回滚恢复迁移前',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_vendor_invoice_exception_disposition_migration.py::test_migrate_adds_columns_and_enum',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_vendor_invoice_exception_disposition_migration.py::test_disposition_check_rejects_unknown_value',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_vendor_invoice_exception_disposition_migration.py::test_migrate_without_enum_tables_still_adds_columns',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_vendor_invoice_exception_disposition_migration.py::test_rollback_removes_columns_and_enum',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_asset_operation_kind_migration.py::test_注册枚举与seed并回填存量资产任务',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_asset_operation_kind_migration.py::test_重复执行幂等',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_asset_operation_kind_migration.py::test_回滚恢复原状',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v533_hcm_absence_reason_dictionary.py::test_建表补列并建索引',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v533_hcm_absence_reason_dictionary.py::test_重放幂等',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v533_hcm_absence_reason_dictionary.py::test_回滚删表且保留请求列',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v533_hcm_absence_reason_dictionary.py::test_请求表缺失时只建字典表',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/unit/test_pii_access_audit_migration.py::test_migrate_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/unit/test_pii_access_audit_migration.py::test_permissions_seeded',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/unit/test_pii_access_audit_migration.py::test_last4_columns_added',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/unit/test_pii_access_audit_migration.py::test_audit_is_append_only',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/unit/test_pii_access_audit_migration.py::test_grant_token_unique',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/unit/test_pii_access_audit_migration.py::test_rollback_keeps_audit_tables',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v539_hcm_payroll_export_profile.py::test_建表索引与补列',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v539_hcm_payroll_export_profile.py::test_目标系统与文件格式枚举',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v539_hcm_payroll_export_profile.py::test_默认列映射种子且只在DTO白名单内',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v539_hcm_payroll_export_profile.py::test_重复执行幂等',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v539_hcm_payroll_export_profile.py::test_回滚',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v539_hcm_payroll_export_profile.py::test_快照建表时_verify_跳过',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v536_hcm_employee_payroll_profile.py::test_建表与索引落地',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v536_hcm_employee_payroll_profile.py::test_重复执行幂等',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v536_hcm_employee_payroll_profile.py::test_薪资频率枚举播种',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v536_hcm_employee_payroll_profile.py::test_月计薪天数参数播种',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v536_hcm_employee_payroll_profile.py::test_关闭动作权限播种',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v536_hcm_employee_payroll_profile.py::test_回滚删除表与种子',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v536_hcm_employee_payroll_profile.py::test_快照建表时_verify_跳过',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v537_hcm_payroll_item.py::test_建表与索引落地',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v537_hcm_payroll_item.py::test_种子13条与calc_type分类',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v537_hcm_payroll_item.py::test_枚举播种',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v537_hcm_payroll_item.py::test_重复执行幂等',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v537_hcm_payroll_item.py::test_回滚删除表与种子',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v537_hcm_payroll_item.py::test_快照建表时_verify_跳过',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_document_extraction_migration.py::test_migrate_creates_tables_and_indexes',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_document_extraction_migration.py::test_numeric_columns_are_real',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_document_extraction_migration.py::test_dedup_partial_unique_only_blocks_active_status',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_document_extraction_migration.py::test_field_unique_key_includes_line_no',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_document_extraction_migration.py::test_migrate_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_document_extraction_migration.py::test_downgrade_drops_tables_and_indexes',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v628_attribute_dictionary_stable_refs.py::test_migrate_adds_columns_and_backfills',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v628_attribute_dictionary_stable_refs.py::test_migrate_repairs_drifted_snapshot',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v628_attribute_dictionary_stable_refs.py::test_migrate_missing_tables_skips',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },
    {
        'test': 'meta/tests/migrations/test_v628_attribute_dictionary_stable_refs.py::test_rollback_keeps_snapshot_columns',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
    },

)


def sqlite_only_test_reason(nodeid: str) -> Optional[str]:
    """命中 sqlite-only 登记表时返回原因，否则 None。

    - `file.py::test_fn` 条目：按 nodeid 路径后缀匹配；
    - 仅 `file.py` 条目（文件级）：匹配该文件下所有用例 nodeid。
    """
    normalized = str(nodeid or '').replace('\\', '/')
    for entry in SQLITE_ONLY_TESTS:
        target = entry['test']
        if '::' in target:
            if normalized.endswith(target):
                return entry['reason']
        elif normalized == target or normalized.startswith(target + '::'):
            return entry['reason']
    return None


# [多后端 P1-3~P1-10 / D-3] sqlite-only 测试脚手架登记表：旧夹具/工厂/helper 的非 SQLite
# 后端行为 = 显式拒绝运行（raise RuntimeError，消息附 reason/removal_phase），禁止静默
# 回落到 SQLite 造成假绿。逐函数 ds 化属 P2/M3 批量写法改造，完成后移除登记。
SQLITE_ONLY_SCAFFOLDS: Tuple[Dict[str, str], ...] = (
    {
        'target': 'meta.tests.conftest::db_session',
        'kind': 'fixture',
        'reason': 'session 级裸 sqlite3 连接（TEST_DB_PATH）+ WAL PRAGMA',
        'removal_phase': 'P2/M3：改 worker 级 provider ds 或删除使用方后移除',
    },
    {
        'target': 'meta.tests.conftest::db_connection',
        'kind': 'fixture',
        'reason': '临时 .db 文件 + 手写 SQLite DDL（7 张表）',
        'removal_phase': 'P2/M3：改 schema_subset/TestDatabase 兼容连接后移除',
    },
    {
        'target': 'meta.tests.shared.fixtures::db_session',
        'kind': 'fixture',
        'reason': '裸 sqlite3.connect(TEST_DB_PATH) 只读连接',
        'removal_phase': 'P2/M3：改 provider 只读 ds 后移除',
    },
    {
        'target': 'meta.tests.shared.fixtures::db_isolated',
        'kind': 'fixture',
        'reason': '独立临时 .db + 手写 SQLite DDL（_create_test_schema）',
        'removal_phase': 'P2/M3：改用 db / make_ds 后移除',
    },
    {
        'target': 'meta.tests.factories._hcm_helpers::connect',
        'kind': 'factory',
        'reason': '裸 sqlite3.connect(:memory:) + 手写 SQLite DDL',
        'removal_phase': 'P2/M3：接受 SQLDataSource / provider 连接后移除',
    },
    {
        'target': 'meta.tests.factories._permission_grant_helpers::connect',
        'kind': 'factory',
        'reason': '裸 sqlite3.connect(:memory:) 权限授予测试库',
        'removal_phase': 'P2/M3：接受 SQLDataSource 后移除',
    },
    {
        'target': 'meta.tests.factories._customer_invoice_helpers::build_memory',
        'kind': 'factory',
        'reason': '内存 sqlite3 库 + SQLite DDL 开票测试脚手架',
        'removal_phase': 'P2/M3：接受 ds/provider 后移除',
    },
    {
        'target': 'meta.tests.factories._vendor_invoice_helpers::make_env',
        'kind': 'factory',
        'reason': '直接构造 SQLiteAdapter + 模板库复制',
        'removal_phase': 'P2/M3：改用 db / make_ds 后移除',
    },
    {
        'target': 'meta.tests.shared.import_export_helpers::_first_existing_version_id',
        'kind': 'helper',
        'reason': "get_data_source('sqlite') 固定 SQLite 测试库",
        'removal_phase': 'P2/M3：改用 make_ds 后移除',
    },
    {
        'target': 'meta.tests.factories._billing_plan_helpers',
        'kind': 'factory',
        'reason': 'sqlite3 :memory: + 手写 SQLite DDL 计费计划测试库',
        'removal_phase': 'P2/M3：接受 SQLDataSource 后移除',
    },
    {
        'target': 'meta.tests.factories._dimension_scope_engine_helpers',
        'kind': 'factory',
        'reason': 'sqlite3 :memory: + 手写 SQLite DDL 维度范围测试库',
        'removal_phase': 'P2/M3：接受 SQLDataSource 后移除',
    },
    {
        'target': 'meta.tests.factories._position_permission_set_helpers',
        'kind': 'factory',
        'reason': 'sqlite3 :memory: 职位权限集测试库',
        'removal_phase': 'P2/M3：接受 SQLDataSource 后移除',
    },
    {
        'target': 'meta.tests.factories._location_resolver_helpers',
        'kind': 'factory',
        'reason': 'sqlite3 :memory:/文件库地点解析测试脚手架',
        'removal_phase': 'P2/M3：接受 SQLDataSource 后移除',
    },
    {
        'target': 'meta.tests.shared.quality_fixtures',
        'kind': 'fixture-helper',
        'reason': 'e2e_connection 裸 sqlite3 连接 + PRAGMA 补列',
        'removal_phase': 'P2/M3：改走 db / make_ds 后移除',
    },
    {
        'target': 'meta.tests.shared.subcontract_fixtures',
        'kind': 'fixture-helper',
        'reason': 'sqlite3 :memory: + 手写 DDL/MemDataSource 委外测试夹具',
        'removal_phase': 'P2/M3：改走 db / make_ds 后移除',
    },
    {
        'target': 'meta.tests.shared.work_order_cost_fixtures',
        'kind': 'fixture-helper',
        'reason': 'sqlite3 :memory: + 手写 DDL 工单成本测试夹具',
        'removal_phase': 'P2/M3：改走 db / make_ds 后移除',
    },
    {
        'target': 'meta.tests.shared.transition_event_fixtures',
        'kind': 'fixture-helper',
        'reason': 'sqlite3 :memory: 状态迁移事件测试夹具',
        'removal_phase': 'P2/M3：改走 db / make_ds 后移除',
    },
    {
        'target': 'meta.tests.shared.meta_repository_fixtures',
        'kind': 'fixture-helper',
        'reason': 'sqlite3 :memory: MetaRepository 测试夹具',
        'removal_phase': 'P2/M3：改走 db / make_ds 后移除',
    },
)


def sqlite_only_scaffold_reason(target: str) -> Optional[str]:
    """命中 sqlite-only 脚手架登记表时返回原因，否则 None。

    精确匹配 `module::func`，或按模块级条目（target 为模块路径）匹配整个模块。
    """
    module = str(target or '').split('::', 1)[0]
    for entry in SQLITE_ONLY_SCAFFOLDS:
        if entry['target'] == target or entry['target'] == module:
            return entry['reason']
    return None


# [P1-7] SQLite 专有测试写法禁止模式表（lint 规则真源，按后端可扩展）。
# 每项: id / regex（编译期逐行匹配）/ reason。
SQLITE_ONLY_PATTERNS: Tuple[Dict[str, str], ...] = (
    {
        'id': 'sqlite3-driver',
        'regex': r'\bsqlite3\.connect\s*\(',
        'reason': '禁止 sqlite3 直连（非 SQLite 后端不可运行）',
    },
    {
        'id': 'sqlite-adapter',
        'regex': r'\bSQLiteAdapter\s*\(',
        'reason': '禁止直接构造 SQLiteAdapter（改用 make_ds / db fixture）',
    },
    {
        'id': 'get-data-source-sqlite',
        'regex': r"""get_data_source\(\s*['"]sqlite['"]""",
        'reason': "禁止 get_data_source('sqlite')（改用 make_ds / provider）",
    },
    {
        'id': 'pragma',
        'regex': r'\bPRAGMA\s+\w+',
        'reason': 'PRAGMA 为 SQLite 专有元指令',
    },
    {
        'id': 'sqlite-master',
        'regex': r'\bsqlite_(?:master|schema)\b',
        'reason': 'sqlite_master/sqlite_schema 为 SQLite 专有元表（PG 仅兼容视图，strict 目标应改 introspection）',
    },
    {
        'id': 'autoincrement',
        'regex': r'\bAUTOINCREMENT\b',
        'reason': 'AUTOINCREMENT 为 SQLite 专有语法（PG 用 IDENTITY）',
    },
    {
        'id': 'sqlite-now',
        'regex': r"\bdatetime\(\s*'now'\s*\)",
        'reason': "datetime('now') 为 SQLite 专有时间函数",
    },
)

_SQLITE_ONLY_PATTERN_RE = tuple(
    (p['id'], re.compile(p['regex']), p['reason']) for p in SQLITE_ONLY_PATTERNS
)


def sqlite_only_pattern_hits(text: str) -> Tuple[str, ...]:
    """返回文本命中的 SQLite 专有模式 id（按登记顺序去重）；用于 lint 增量门禁。"""
    if not text:
        return ()
    hits = []
    for pattern_id, pattern_re, _reason in _SQLITE_ONLY_PATTERN_RE:
        if pattern_re.search(text) and pattern_id not in hits:
            hits.append(pattern_id)
    return tuple(hits)


def schema_snapshot_path(raw: Any) -> Path:
    """按后端返回测试用 schema 快照文件路径（meta/schemas/<profile 声明>）；缺失 fail-fast。"""
    profile = get_profile(raw)
    name = profile.schema_snapshot_name
    if not name:
        raise BackendConfigError('后端 %r 未声明 schema_snapshot_name' % profile.name)
    path = Path(__file__).resolve().parents[2] / 'meta' / 'schemas' / name
    if not path.is_file():
        raise FileNotFoundError(
            '后端 %r 的 schema 快照缺失: %s' % (profile.name, path)
        )
    return path


# ---------------------------------------------------------------------------
# 解析与校验
# ---------------------------------------------------------------------------

def normalize_backend_name(raw: Any) -> str:
    """归一化并校验后端名；未注册/非法值 fail-fast。"""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        raise BackendConfigError(
            '数据库后端不能为空；已注册后端: %s' % ', '.join(BACKEND_PROFILES)
        )
    if not isinstance(raw, str):
        raise BackendConfigError('数据库后端必须是字符串，收到: %r' % (raw,))
    name = raw.strip().lower()
    if name not in BACKEND_PROFILES:
        raise BackendConfigError(
            '未注册的数据库后端 %r；已注册后端: %s'
            % (raw, ', '.join(BACKEND_PROFILES))
        )
    return name


def get_profile(raw: Any) -> BackendProfile:
    """按名称取 profile（非法值 fail-fast）。"""
    return BACKEND_PROFILES[normalize_backend_name(raw)]


def list_backends(status: Optional[str] = None) -> Tuple[str, ...]:
    """返回已注册后端；可按状态过滤（非法状态 fail-fast）。"""
    if status is not None and status not in ALL_STATUSES:
        raise BackendConfigError(
            '未知后端状态 %r；允许值: %s' % (status, ', '.join(ALL_STATUSES))
        )
    names = tuple(
        name for name, profile in BACKEND_PROFILES.items()
        if status is None or profile.status == status
    )
    return names


def supported_backends() -> Tuple[str, ...]:
    """返回 status == supported 的后端集合。"""
    return list_backends(STATUS_SUPPORTED)


def is_supported(raw: Any) -> bool:
    """判断后端是否为 supported（非法值直接抛错，不返回 False）。"""
    return get_profile(raw).status == STATUS_SUPPORTED


def has_rls_capability(raw: Any) -> bool:
    """后端是否具备 RLS FORCE 能力。"""
    profile = get_profile(raw)
    caps = profile.capabilities
    return caps.isolation_mechanism == 'rls' and caps.rls_force


def resolve_runtime_backend(
    raw: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
    allow_experimental: bool = False,
) -> str:
    """解析运行时后端：只读 DB_BACKEND（不读 TEST_DB_BACKEND），默认 sqlite。"""
    environ = os.environ if env is None else env
    value = raw if raw is not None else environ.get(ENV_RUNTIME_BACKEND)
    if value is None or not str(value).strip():
        value = BACKEND_SQLITE
    name = normalize_backend_name(value)
    profile = BACKEND_PROFILES[name]
    if profile.status == STATUS_EXPERIMENTAL and not allow_experimental:
        raise BackendConfigError(
            '实验后端 %r 禁止被生产 DB_BACKEND 选中（需显式 allow_experimental）'
            % name
        )
    return name


def resolve_test_backend(
    raw: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> str:
    """解析测试后端：只读 TEST_DB_BACKEND（绝不继承运行时 DB_BACKEND），默认 sqlite。"""
    environ = os.environ if env is None else env
    value = raw if raw is not None else environ.get(ENV_TEST_BACKEND)
    if value is None or not str(value).strip():
        value = BACKEND_SQLITE
    return normalize_backend_name(value)


def pg_profile_defaults() -> Dict[str, str]:
    """返回 pg profile 的环境变量默认值拷贝（PG_PROFILE_DEFAULTS 的派生源）。"""
    return dict(BACKEND_PROFILES[BACKEND_PG].env_defaults)


def test_compat_enabled(env: Optional[Mapping[str, str]] = None) -> bool:
    """PG 测试兼容对象开关；默认开启，PG_TEST_COMPAT=0/false/off 关闭（strict）。"""
    environ = os.environ if env is None else env
    raw = environ.get(ENV_TEST_PG_COMPAT)
    if raw is None or not str(raw).strip():
        return DEFAULT_TEST_COMPAT
    return str(raw).strip().lower() not in ('0', 'false', 'off', 'no')


def parse_dsn(dsn: str) -> Dict[str, Any]:
    """解析 PostgreSQL DSN；要求 postgresql:// 或 postgres:// 且含库名。"""
    if not dsn or not str(dsn).strip():
        raise BackendConfigError('PG DSN 不能为空')
    text = str(dsn).strip()
    parts = urlsplit(text)
    if parts.scheme not in ('postgresql', 'postgres'):
        raise BackendConfigError(
            'PG DSN 必须以 postgresql:// 或 postgres:// 开头，收到: %r'
            % (parts.scheme,)
        )
    database = (parts.path or '').lstrip('/')
    if '/' in database:
        database = database.split('/', 1)[0]
    if not database:
        raise BackendConfigError('PG DSN 缺少数据库名: %s' % _mask_dsn(text))
    return {
        'dsn': text,
        'scheme': parts.scheme,
        'host': parts.hostname or '127.0.0.1',
        'port': parts.port or 5432,
        'user': unquote(parts.username or 'postgres'),
        'password': unquote(parts.password or ''),
        'database': unquote(database),
    }


def _mask_dsn(dsn: str) -> str:
    """隐藏 DSN 中的密码，供错误信息/日志使用。"""
    try:
        parts = urlsplit(dsn)
        if parts.password:
            netloc = parts.netloc.replace(':' + parts.password, ':***', 1)
            return parts._replace(netloc=netloc).geturl()
    except Exception:  # noqa: BLE001 - 仅用于脱敏展示
        pass
    return dsn


def validate_runtime_pg_dsn(dsn: Optional[str] = None,
                            env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """运行时 PG_DSN 校验（仅结构校验，不限制库名后缀）。"""
    environ = os.environ if env is None else env
    value = dsn if dsn is not None else environ.get(ENV_RUNTIME_PG_DSN)
    if not value or not str(value).strip():
        raise BackendConfigError(
            'DB_BACKEND=pg 需要 %s（例如 postgresql://meta_app@host:5432/meta）'
            % ENV_RUNTIME_PG_DSN
        )
    return parse_dsn(value)


def validate_test_dsn(dsn: Optional[str] = None,
                      env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """测试 PG_TEST_DSN 守卫：库名必须以 ``_test`` 结尾。

    逃生口：``PG_TEST_DSN_ALLOW_NON_TEST=1``（显著标记并警告，仍拒绝非 PostgreSQL DSN）。
    返回值附带 ``non_test_acknowledged`` 标记，入口据此打印显著横幅。
    """
    environ = os.environ if env is None else env
    value = dsn
    if value is None:
        value = environ.get(ENV_TEST_PG_DSN)
        if not value:
            for alias in ENV_TEST_PG_DSN_ALIASES:
                value = environ.get(alias)
                if value:
                    break
    if not value or not str(value).strip():
        raise BackendConfigError(
            'TEST_DB_BACKEND=pg 需要 %s（例如 '
            'postgresql://meta_migrator@127.0.0.1:5432/meta_test）' % ENV_TEST_PG_DSN
        )
    info = parse_dsn(value)
    database = info['database']
    suffix = BACKEND_PROFILES[BACKEND_PG].test_dsn_suffix or '_test'
    non_test_acknowledged = False
    if not database.lower().endswith(suffix):
        allow = str(environ.get(ENV_TEST_PG_DSN_ALLOW_NON_TEST) or '').strip() == '1'
        if not allow:
            raise BackendConfigError(
                '测试 DSN 库名 %r 必须以 %r 结尾，拒绝在非测试库运行 PG 测试'
                '（确需临时覆盖请设 %s=1 并确认该库可丢弃）'
                % (database, suffix, ENV_TEST_PG_DSN_ALLOW_NON_TEST)
            )
        non_test_acknowledged = True
    info['non_test_acknowledged'] = non_test_acknowledged
    return info


# ---------------------------------------------------------------------------
# 多 Agent 槽位 PG 隔离（P1-4）
# ---------------------------------------------------------------------------

def _ports_json_backend_port() -> Optional[int]:
    """读取 scripts/ports.json 的 backend 基准端口（唯一真源，不硬编码）。"""
    ports_file = Path(__file__).resolve().parents[2] / 'scripts' / 'ports.json'
    try:
        with open(ports_file, 'r', encoding='utf-8') as fh:
            data = json.load(fh)
        return int(data['backend'])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def resolve_slot_id(env: Optional[Mapping[str, str]] = None) -> int:
    """解析多 Agent 槽位编号（slot0 共享，slot1+ 私有沙箱）。"""
    environ = os.environ if env is None else env
    for name in (ENV_AGENT_SLOT, ENV_SM_SLOT):
        raw = environ.get(name)
        if raw is None or not str(raw).strip():
            continue
        try:
            value = int(str(raw).strip())
        except ValueError as exc:
            raise BackendConfigError(
                '%s 必须是整数槽位编号，收到: %r' % (name, raw)
            ) from exc
        if value < 0:
            raise BackendConfigError('%s 不能为负数: %r' % (name, raw))
        return value
    base_port = _ports_json_backend_port()
    if base_port is not None:
        for name in (ENV_BACKEND_PORT, ENV_AGENT_PORT):
            raw = environ.get(name)
            if raw is None or not str(raw).strip():
                continue
            try:
                port = int(str(raw).strip())
            except ValueError:
                continue
            if port >= base_port and (port - base_port) % SLOT_PORT_STRIDE == 0:
                return (port - base_port) // SLOT_PORT_STRIDE
    return DEFAULT_SLOT


def pg_slot_schema_prefix(slot: Optional[int] = None,
                          env: Optional[Mapping[str, str]] = None) -> str:
    """PG 测试 schema 前缀：slot0 = 't_'，slotN = 't_slotN_'。"""
    value = resolve_slot_id(env) if slot is None else slot
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise BackendConfigError('槽位编号必须是非负整数，收到: %r' % (value,))
    base = BACKEND_PROFILES[BACKEND_PG].test_schema_prefix or 't_'
    if value == DEFAULT_SLOT:
        return base
    stem = base.rstrip('_')
    return '%s_slot%d_' % (stem, value)


def pg_slot_application_name(slot: Optional[int] = None,
                             base: Optional[str] = None,
                             env: Optional[Mapping[str, str]] = None) -> str:
    """PG application_name 的槽位后缀（base-slotN）。"""
    environ = os.environ if env is None else env
    value = resolve_slot_id(environ) if slot is None else slot
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise BackendConfigError('槽位编号必须是非负整数，收到: %r' % (value,))
    name_base = base or environ.get(ENV_TEST_PG_APP_NAME) or DEFAULT_PG_APP_NAME
    return ('%s-slot%d' % (name_base, value))[:52]


def pg_slot_isolation(env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """返回槽位 PG 隔离信息（schema 前缀 / application_name / 测试库名）。

    测试库名仅取 DSN 的 database 字段，不含任何凭证，可直接写入注册表/日志。
    """
    environ = os.environ if env is None else env
    slot = resolve_slot_id(environ)
    info: Dict[str, Any] = {
        'slot': slot,
        'schema_prefix': pg_slot_schema_prefix(slot),
        'application_name': pg_slot_application_name(slot, env=environ),
        'test_database': None,
    }
    dsn = environ.get(ENV_TEST_PG_DSN)
    if not dsn:
        for alias in ENV_TEST_PG_DSN_ALIASES:
            dsn = environ.get(alias)
            if dsn:
                break
    if dsn:
        try:
            info['test_database'] = parse_dsn(dsn)['database']
        except BackendConfigError:
            info['test_database'] = None
    return info


def validate_profile_registry() -> None:
    """注册表自检：名称/状态/能力/默认值合法性；不合法时抛 BackendConfigError。"""
    if not BACKEND_PROFILES:
        raise BackendConfigError('BACKEND_PROFILES 为空')
    for key, profile in BACKEND_PROFILES.items():
        if key != profile.name:
            raise BackendConfigError('profile 键 %r 与 name %r 不一致' % (key, profile.name))
        if profile.status not in ALL_STATUSES:
            raise BackendConfigError(
                '后端 %s 状态 %r 非法（允许: %s）'
                % (key, profile.status, ', '.join(ALL_STATUSES))
            )
        caps = profile.capabilities
        if not caps.test_isolation:
            raise BackendConfigError('后端 %s 缺少 test_isolation 声明' % key)
        if profile.status == STATUS_SUPPORTED:
            if caps.isolation_mechanism != 'rls':
                raise BackendConfigError(
                    '后端 %s 无 RLS 能力，不得标记 supported' % key
                )
            for field in REQUIRED_SUPPORTED_CAPABILITIES:
                if not getattr(caps, field):
                    raise BackendConfigError(
                        'supported 后端 %s 缺少必备能力位 %s' % (key, field)
                    )
            if not profile.min_version:
                raise BackendConfigError('supported 后端 %s 必须声明 min_version' % key)
        if profile.dsn_env and profile.test_dsn_env \
                and profile.dsn_env == profile.test_dsn_env:
            raise BackendConfigError('后端 %s 运行时与测试 DSN 环境变量不得同名' % key)
        if profile.runtime_env == profile.test_backend_env:
            raise BackendConfigError('后端 %s 运行时与测试后端环境变量不得同名' % key)


validate_profile_registry()
