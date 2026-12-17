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
    'PG_READY_TEST_FILES',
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
)

# 后端专属模块白名单：新增带后端专有逻辑的模块必须在此登记（spec §3.10 #16）
BACKEND_SPECIFIC_MODULE_ALLOWLIST: Tuple[Dict[str, str], ...] = (
    {
        'module': 'meta.core.pg_rls',
        'backend': BACKEND_PG,
        'reason': 'PG 角色/策略/GUC/白名单/版本下限契约',
    },
    {
        'module': 'meta.tests.pg_test_support',
        'backend': BACKEND_PG,
        'reason': 'PG 每用例 schema 隔离、兼容对象与孤儿 schema 清扫',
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

# PG 就绪测试套件白名单（spec §3.12 #8）：
# --db=pg 只允许运行这些文件（或全量范围裁剪到这些文件），其余套件显式报错
# 并标注 ``pg_unsupported``，禁止静默跳过造成假绿。
PG_READY_TEST_FILES: Tuple[str, ...] = (
    'meta/tests/service/tenant/test_tenant_core_all.py',
    'meta/tests/service/tenant/test_tenant_isolation.py',
    'meta/tests/service/tenant/test_tenant_cross_tenant_boundary.py',
    'meta/tests/service/sql/test_db_backends_contract.py',
    'meta/tests/service/sql/test_dialect_compat_matrix.py',
)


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
