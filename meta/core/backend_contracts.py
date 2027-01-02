# -*- coding: utf-8 -*-
"""多数据库后端中性契约核心（SSOT）。

依据: docs/specs/spec-tenant-pg-rls-2026-12-16/spec.md
      §3.10 #9/#13/#15/#16、§3.11.5.1、§3.11.5.2、Phase 1.6 WP2

职责（全仓唯一声明真源）:
- 后端名称、状态枚举（supported / experimental / retired）；
- 运行时环境变量命名空间与测试命名空间常量（两套命名空间隔离）；
- BACKEND_PROFILES 注册表与 profile/provider 契约、能力位、最低版本；
- DIALECT_DIFFS：方言翻译差异有界清单（每条必须映射双后端测试）；
- Provider 解析（懒加载）与 profile 校验；
- DSN/后端名 fail-fast 校验（未注册/非法后端一律 BackendConfigError）。

边界:
- 本模块不 import 任何后端专有模块或测试包；
- 后端 profile 由 ``meta.core.backend_profiles`` 包在加载时注册。
"""

from __future__ import annotations

import importlib
import json
import os
import re
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from types import MappingProxyType
from typing import Any, Callable, Dict, Mapping, Optional, Protocol, Tuple, runtime_checkable

__all__ = [
    'BACKEND_SQLITE',
    'BACKEND_PG',
    'STATUS_SUPPORTED',
    'STATUS_EXPERIMENTAL',
    'STATUS_RETIRED',
    'ALL_STATUSES',
    'ENV_RUNTIME_BACKEND',
    'ENV_RUNTIME_SQLITE_PATH',
    'ENV_RUNTIME_SQLITE_PATH_ALIASES',
    'ENV_TEST_BACKEND',
    'ENV_TENANT_REQUIRE_CONTEXT',
    'ENV_TENANT_SQL_REWRITE',
    'ENV_TENANT_GUARD_STRICT',
    'ENV_AGENT_SLOT',
    'ENV_SM_SLOT',
    'ENV_AGENT_PORT',
    'ENV_BACKEND_PORT',
    'SLOT_PORT_STRIDE',
    'DEFAULT_SLOT',
    'resolve_slot_id',
    'BackendCapabilities',
    'BackendProfile',
    'BACKEND_PROFILES',
    'DIALECT_DIFFS',
    'DIALECT_DIFF_BOUNDARIES',
    'DialectDiffImpl',
    'resolve_dialect_diff_impl',
    'ForbiddenSqlPattern',
    'ColumnInfo',
    'DialectStrategy',
    'select_forbidden_patterns',
    'COMPAT_ALIASES',
    'validate_compat_aliases',
    'REQUIRED_SUPPORTED_CAPABILITIES',
    'PROVIDER_KINDS',
    'REQUIRED_PROVIDER_KINDS',
    'BackendConfigError',
    'BackendProviderMissingError',
    'BackendCapabilityError',
    'BackendNotFoundError',
    'normalize_backend_name',
    'get_profile',
    'list_backends',
    'list_profiles',
    'supported_backends',
    'is_supported',
    'has_rls_capability',
    'allowed_dsn_env_names',
    'resolve_runtime_backend',
    'resolve_test_backend',
    'resolve_provider',
    'clear_provider_cache',
    'register_profile',
    'validate_profile',
    'validate_profile_registry',
    'schema_snapshot_name',
    'schema_snapshot_file',
    'schema_snapshot_path',
    'RuntimeTestHook',
    'register_runtime_override',
    'clear_runtime_override',
    'get_runtime_override',
    'is_runtime_override_active',
    'register_adapter',
    'get_adapter',
    'list_adapters',
    'dialect_to_backend_map',
    'resolve_backend_for_dialect',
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

# 运行时命名空间（中性部分；后端专有 env 名由各 profile.env_constants 声明）
ENV_RUNTIME_BACKEND = 'DB_BACKEND'
ENV_RUNTIME_SQLITE_PATH = 'SQLITE_DB_PATH'
ENV_RUNTIME_SQLITE_PATH_ALIASES = ('ARCH_DB_PATH',)

# 测试命名空间入口（入口会强制写入 profile 默认值，禁止测试隐式读 DB_BACKEND）
ENV_TEST_BACKEND = 'TEST_DB_BACKEND'

# 租户上下文/改写开关（跨后端中性 env 名）
ENV_TENANT_REQUIRE_CONTEXT = 'TENANT_REQUIRE_CONTEXT'
ENV_TENANT_SQL_REWRITE = 'TENANT_SQL_REWRITE'
ENV_TENANT_GUARD_STRICT = 'TENANT_GUARD_STRICT'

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


# ---------------------------------------------------------------------------
# 异常层级
# ---------------------------------------------------------------------------

class BackendConfigError(ValueError):
    """后端配置非法（未注册后端 / 非法 DSN / 能力不满足）。"""


class BackendNotFoundError(BackendConfigError):
    """请求的后端未注册。"""


class BackendProviderMissingError(BackendConfigError):
    """profile 未声明 provider、引用非法或模块加载失败。"""


class BackendCapabilityError(BackendConfigError):
    """profile 能力位/provider 声明不满足其状态要求。"""


# ---------------------------------------------------------------------------
# 能力位与 Profile 契约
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

# Provider 类型：supported/retired 必须声明前 6 类；test 为可选测试 provider
PROVIDER_KINDS: Tuple[str, ...] = (
    'dialect_strategy',
    'schema_ddl',
    'migration',
    'isolation',
    'ops',
    'runtime',
    'test',
)
REQUIRED_PROVIDER_KINDS: Tuple[str, ...] = PROVIDER_KINDS[:6]


def _empty_mapping() -> Mapping[str, str]:
    return MappingProxyType({})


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
    # [Phase 1.6 WP2] provider 引用：kind -> 'module:factory'（懒加载，避免循环 import）
    providers: Mapping[str, str] = field(default_factory=_empty_mapping)
    # [Phase 1.6 WP2] DSN scheme/适配器别名
    dialects: Tuple[str, ...] = ()
    # [Phase 1.6 WP2] 该后端 env 名/默认值/角色映射（只读消费）
    env_constants: Mapping[str, str] = field(default_factory=_empty_mapping)
    # [Phase 1.6 WP2] 缺项/限制说明（报告/守卫用，不替代能力位）
    capability_notes: Mapping[str, str] = field(default_factory=_empty_mapping)
    # [Phase 1.6 WP11.1] 展示名称（CI 矩阵/job 标签派生用，缺省回退 name）
    display_name: str = ''


BACKEND_PROFILES: Mapping[str, BackendProfile] = MappingProxyType({})

_PROVIDER_CACHE: Dict[Tuple[str, str, int, str], Any] = {}
_RESOLVING_PROVIDERS: set = set()

# 适配器工厂注册表：backend -> factory(db_path=None) -> DataSource（WP3.3）
_ADAPTER_FACTORIES: Dict[str, Callable[..., Any]] = {}

# 测试运行时覆盖钩子（WP3.2）：仅显式注册时生效，运行时核心不读测试 env 字面量
_RUNTIME_OVERRIDE: Optional['RuntimeTestHook'] = None


DIALECT_DIFFS: Tuple[Dict[str, Any], ...] = (
    {
        'id': 'placeholder_qmark',
        'sqlite': '? 占位符',
        'pg': '%s 占位符（translate_sql_to_postgres）',
        'impl': 'compat:pg#placeholder_qmark',
        'tests': (
            'meta/tests/service/sql/test_dialect_compat_matrix.py::test_placeholder_qmark_both_backends',
        ),
        'removal_phase': 'Phase 5（SQLite 退役后统一 %s）',
        'owner': 'platform-core',
        'reason': '方言差异登记：SQLite 与 PG 行为不同，由适配器/调用方显式处理',
    },
    {
        'id': 'placeholder_percent_escape',
        'sqlite': '字面量 % 原样',
        'pg': 'psycopg2 插值下手写字面量 % 需转义为 %%',
        'impl': 'compat:pg#placeholder_percent_escape',
        'tests': (
            'meta/tests/service/sql/test_dialect_compat_matrix.py::test_placeholder_literal_percent_both_backends',
        ),
        'removal_phase': 'Phase 5',
        'owner': 'platform-core',
        'reason': '方言差异登记：SQLite 与 PG 行为不同，由适配器/调用方显式处理',
    },
    {
        'id': 'ifnull_coalesce',
        'sqlite': 'IFNULL(a, b)',
        'pg': 'COALESCE(a, b)',
        'impl': 'compat:pg#ifnull_coalesce',
        'tests': (
            'meta/tests/service/sql/test_dialect_compat_matrix.py::test_ifnull_coalesce_both_backends',
        ),
        'removal_phase': 'Phase 5',
        'owner': 'platform-core',
        'reason': '方言差异登记：SQLite 与 PG 行为不同，由适配器/调用方显式处理',
    },
    {
        'id': 'datetime_now',
        'sqlite': "datetime('now')",
        'pg': 'CURRENT_TIMESTAMP（适配器归一为字符串）',
        'impl': 'compat:pg#datetime_now',
        'tests': (
            'meta/tests/service/sql/test_dialect_compat_matrix.py::test_datetime_now_both_backends',
        ),
        'removal_phase': 'Phase 5',
        'owner': 'platform-core',
        'reason': '方言差异登记：SQLite 与 PG 行为不同，由适配器/调用方显式处理',
    },
    {
        'id': 'insert_or_ignore',
        'sqlite': 'INSERT OR IGNORE INTO ...',
        'pg': 'INSERT INTO ... ON CONFLICT DO NOTHING',
        'impl': 'compat:pg#insert_or_ignore',
        'tests': (
            'meta/tests/service/sql/test_dialect_compat_matrix.py::test_insert_or_ignore_both_backends',
        ),
        'removal_phase': 'Phase 5',
        'owner': 'platform-core',
        'reason': '方言差异登记：SQLite 与 PG 行为不同，由适配器/调用方显式处理',
    },
    {
        'id': 'insert_or_replace',
        'sqlite': 'INSERT OR REPLACE INTO ...（删旧插新，可换 id）',
        'pg': 'INSERT INTO ... ON CONFLICT (主键优先) DO UPDATE SET ...（多唯一列跨键冲突不等价，需改显式 ON CONFLICT）',
        'impl': 'compat:pg#insert_or_replace',
        'tests': (
            'meta/tests/service/sql/test_dialect_compat_matrix.py::test_insert_or_replace_both_backends',
        ),
        'removal_phase': 'Phase 5',
        'owner': 'platform-core',
        'reason': '方言差异登记：SQLite 与 PG 行为不同，由适配器/调用方显式处理',
    },
    {
        'id': 'on_conflict_do_update_columns',
        'sqlite': 'ON CONFLICT DO UPDATE SET col = excluded.col 允许裸列',
        'pg': 'SET/WHERE 表达式中裸目标列需表名限定避免与 excluded 混淆',
        'impl': 'compat:pg#on_conflict_do_update_columns',
        'tests': (
            'meta/tests/service/sql/test_dialect_compat_matrix.py::test_on_conflict_do_update_columns_both_backends',
        ),
        'removal_phase': 'Phase 5',
        'owner': 'platform-core',
        'reason': '方言差异登记：SQLite 与 PG 行为不同，由适配器/调用方显式处理',
    },
    {
        'id': 'pragma_table_info',
        'sqlite': 'PRAGMA table_info(t)',
        'pg': 'pg_attribute/pg_constraint 查询（适配器内建）',
        'impl': 'compat:pg#pragma_table_info',
        'tests': (
            'meta/tests/service/sql/test_dialect_compat_matrix.py::test_pragma_table_info_both_backends',
        ),
        'removal_phase': 'Phase 5',
        'owner': 'platform-core',
        'reason': '方言差异登记：SQLite 与 PG 行为不同，由适配器/调用方显式处理',
    },
    {
        'id': 'rowid_to_id',
        'sqlite': 'rowid 伪列',
        'pg': '主键 id 列',
        'impl': 'compat:pg#rowid_to_id',
        'tests': (
            'meta/tests/service/sql/test_dialect_compat_matrix.py::test_rowid_both_backends',
        ),
        'removal_phase': 'Phase 5',
        'owner': 'platform-core',
        'reason': '方言差异登记：SQLite 与 PG 行为不同，由适配器/调用方显式处理',
    },
    {
        'id': 'group_concat_to_string_agg',
        'sqlite': 'GROUP_CONCAT(expr [, sep])',
        'pg': 'string_agg(CAST(expr AS TEXT), sep)',
        'impl': 'compat:pg#group_concat_to_string_agg',
        'tests': (
            'meta/tests/service/sql/test_dialect_compat_matrix.py::test_group_concat_both_backends',
        ),
        'removal_phase': 'Phase 5',
        'owner': 'platform-core',
        'reason': '方言差异登记：SQLite 与 PG 行为不同，由适配器/调用方显式处理',
    },
    {
        'id': 'scalar_min_max_to_least_greatest',
        'sqlite': '标量 MIN(a, b) / MAX(a, b)',
        'pg': 'LEAST(a, b) / GREATEST(a, b)',
        'impl': 'compat:pg#scalar_min_max_to_least_greatest',
        'tests': (
            'meta/tests/service/sql/test_dialect_compat_matrix.py::test_scalar_min_max_both_backends',
        ),
        'removal_phase': 'Phase 5',
        'owner': 'platform-core',
        'reason': '方言差异登记：SQLite 与 PG 行为不同，由适配器/调用方显式处理',
    },
    {
        'id': 'julianday_to_epoch',
        'sqlite': "JULIANDAY('YYYY-MM-DD')（绝对 Julian Day）",
        'pg': 'EXTRACT(EPOCH ...)/86400.0（epoch 天数，与 SQLite 相差固定偏移，仅差值语义等价）',
        'impl': 'compat:pg#julianday_to_epoch',
        'tests': (
            'meta/tests/service/sql/test_dialect_compat_matrix.py::test_julianday_both_backends',
        ),
        'removal_phase': 'Phase 5',
        'owner': 'platform-core',
        'reason': '方言差异登记：SQLite 与 PG 行为不同，由适配器/调用方显式处理',
    },
    {
        'id': 'autoincrement_to_pk_trigger',
        'sqlite': 'INTEGER PRIMARY KEY AUTOINCREMENT（缺省 MAX(id)+1，显式 id 合法）',
        'pg': '普通 PRIMARY KEY + BEFORE INSERT 触发器模拟 MAX(id)+1',
        'impl': 'compat:pg#autoincrement_to_pk_trigger',
        'tests': (
            'meta/tests/service/sql/test_dialect_compat_matrix.py::test_ddl_autoincrement_both_backends',
        ),
        'removal_phase': 'Phase 5（新表统一 GENERATED BY DEFAULT AS IDENTITY）',
        'owner': 'platform-core',
        'reason': '方言差异登记：SQLite 与 PG 行为不同，由适配器/调用方显式处理',
    },
    {
        'id': 'insert_returning_id_lastrowid',
        'sqlite': 'INSERT 后 cursor.lastrowid',
        'pg': '自动追加 RETURNING id 并回填 lastrowid',
        'impl': 'compat:pg#insert_returning_id_lastrowid',
        'tests': (
            'meta/tests/service/sql/test_dialect_compat_matrix.py::test_insert_lastrowid_both_backends',
        ),
        'removal_phase': 'Phase 5',
        'owner': 'platform-core',
        'reason': '方言差异登记：SQLite 与 PG 行为不同，由适配器/调用方显式处理',
    },
    {
        'id': 'datetime_value_normalization',
        'sqlite': '日期/时间以 TEXT 返回',
        'pg': 'query() 路径把 datetime/date 对象归一为 SQLite 风格字符串（原始 execute 游标仍为驱动对象）',
        'impl': 'compat:pg#datetime_value_normalization',
        'tests': (
            'meta/tests/service/sql/test_dialect_compat_matrix.py::test_datetime_value_normalized_both_backends',
        ),
        'removal_phase': 'Phase 5',
        'owner': 'platform-core',
        'reason': '方言差异登记：SQLite 与 PG 行为不同，由适配器/调用方显式处理',
    },
    {
        'id': 'savepoint_error_isolation',
        'sqlite': '单条语句失败不中止事务',
        'pg': '事务内每条语句包 SAVEPOINT，失败 ROLLBACK TO SAVEPOINT 后事务可继续',
        'impl': 'compat:pg#savepoint_error_isolation',
        'tests': (
            'meta/tests/service/sql/test_dialect_compat_matrix.py::test_savepoint_error_isolation_both_backends',
        ),
        'removal_phase': 'Phase 5',
        'owner': 'platform-core',
        'reason': '方言差异登记：SQLite 与 PG 行为不同，由适配器/调用方显式处理',
    },
    {
        'id': 'explicit_id_identity_sync',
        'sqlite': '显式写入 id 后自增序列自动推进',
        'pg': '显式写 id 后需 setval 同步 identity 序列（D-1 生产一并接入）',
        'impl': 'compat:pg#explicit_id_identity_sync',
        'tests': (
            'meta/tests/service/sql/test_dialect_compat_matrix.py::test_explicit_id_identity_sync_both_backends',
        ),
        'removal_phase': 'Phase 5',
        'owner': 'platform-core',
        'reason': '方言差异登记：SQLite 与 PG 行为不同，由适配器/调用方显式处理',
    },
    {
        'id': 'strict_type_comparison',
        'sqlite': 'TEXT 与 INTEGER 比较按动态类型宽松处理',
        'pg': '强类型：text = integer 报错（不做翻译，必须修 SQL/参数类型）',
        'impl': 'registry:pg#strict_type_comparison',
        'tests': (
            'meta/tests/service/sql/test_dialect_compat_matrix.py::test_strict_type_comparison_boundary_both_backends',
        ),
        'removal_phase': 'Phase 5',
        'owner': 'platform-core',
        'reason': '方言差异登记：SQLite 与 PG 行为不同，由适配器/调用方显式处理',
    },
    {
        'id': 'grouping_strictness',
        'sqlite': 'GROUP BY 允许选择未分组/未聚合列',
        'pg': '严格 GroupingError（不做翻译，必须修 SQL）',
        'impl': 'registry:pg#grouping_strictness',
        'tests': (
            'meta/tests/service/sql/test_dialect_compat_matrix.py::test_grouping_strictness_boundary_both_backends',
        ),
        'removal_phase': 'Phase 5',
        'owner': 'platform-core',
        'reason': '方言差异登记：SQLite 与 PG 行为不同，由适配器/调用方显式处理',
    },
)


# 无翻译边界（仅登记行为差异，不改写 SQL）；稳定 key 解析为元数据
DIALECT_DIFF_BOUNDARIES: Mapping[str, Mapping[str, str]] = MappingProxyType({
    'registry:pg#strict_type_comparison': {
        'backend': BACKEND_PG,
        'reason': 'PG 服务端强类型比较（text = integer 报错），不做翻译，必须修 SQL/参数类型',
    },
    'registry:pg#grouping_strictness': {
        'backend': BACKEND_PG,
        'reason': 'PG 严格 GROUP BY（未分组/未聚合列报错），不做翻译，必须修 SQL',
    },
})


@dataclass(frozen=True)
class DialectDiffImpl:
    """DIALECT_DIFFS impl 稳定 key 的解析结果。

    kind:
    - ``strategy``: 指向某后端的 ``DialectStrategy`` 可调用方法（handler 非空）；
    - ``compat``: 指向共享方言库 ``pg_dialect_compat.RULES[rule_id]``（handler 非空）；
    - ``boundary``: 仅登记行为边界（无翻译），元数据在 DIALECT_DIFF_BOUNDARIES。
    """

    key: str
    backend: str
    kind: str
    handler: Optional[Callable[..., Any]] = None
    reason: str = ''


_STRATEGY_IMPL_KEY_RE = re.compile(
    r'^strategy:(?P<backend>[a-z][a-z0-9_]*)#(?P<method>[A-Za-z_][A-Za-z0-9_]*)$'
)
_COMPAT_IMPL_KEY_RE = re.compile(
    r'^compat:(?P<backend>[a-z][a-z0-9_]*)#(?P<rule>[a-z][a-z0-9_]*)$'
)


# ---------------------------------------------------------------------------
# 方言策略契约（WP9.1 / WP6.2）
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ForbiddenSqlPattern:
    """禁用 SQL 规则（运行时 PgBouncer 约束与迁移兼容检查共用单一来源）。"""

    id: str
    regex: str
    reason: str
    scope: str
    backend: str
    removal_phase: str
    label: str = ''
    flags: int = 0

    def __post_init__(self) -> None:
        if self.scope not in ('runtime', 'migration', 'both'):
            raise BackendConfigError(
                'ForbiddenSqlPattern.scope 必须为 runtime/migration/both，收到: %r'
                % (self.scope,)
            )

    @property
    def display_label(self) -> str:
        return self.label or self.id

    @cached_property
    def compiled(self) -> 're.Pattern[str]':
        return re.compile(self.regex, self.flags)

    def search(self, text: str):
        return self.compiled.search(text)

    def match(self, text: str):
        return self.compiled.match(text)

    def __iter__(self):
        """兼容旧 ``for pattern, label in PATTERNS`` 解包形式。"""
        yield self.compiled
        yield self.display_label


@dataclass(frozen=True)
class ColumnInfo:
    """列内省结果（PRAGMA table_info / information_schema 统一形状）。"""

    cid: int
    name: str
    type: str
    notnull: int
    dflt_value: Any = None
    pk: int = 0


def select_forbidden_patterns(
    patterns: Tuple[ForbiddenSqlPattern, ...],
    scope: str = 'both',
) -> Tuple[ForbiddenSqlPattern, ...]:
    """按作用域筛选规则：both 返回全部；其余含显式 scope 与 both 规则。"""
    if scope == 'both':
        return tuple(patterns)
    if scope not in ('runtime', 'migration'):
        raise BackendConfigError(
            'scope 必须为 runtime/migration/both，收到: %r' % (scope,)
        )
    return tuple(
        item for item in patterns if item.scope in (scope, 'both')
    )


@runtime_checkable
class DialectStrategy(Protocol):
    """后端方言策略契约：翻译、参数归一、类型映射、内省与禁用规则。"""

    backend: str

    def normalize_sql(self, sql: str, has_params: bool = True) -> str:
        ...

    def forbidden_patterns(
        self, scope: str = 'both'
    ) -> Tuple[ForbiddenSqlPattern, ...]:
        ...

    def introspect_columns(self, conn: Any, table: str) -> Tuple[ColumnInfo, ...]:
        ...

    def type_mapping(self) -> Mapping[Any, str]:
        ...

    def translate_statement(self, sql: str, has_params: bool = True) -> str:
        ...

# ---------------------------------------------------------------------------
# 兼容别名登记表（WP2.6）
# ---------------------------------------------------------------------------
# 每个旧名/旧路径必须有明确 removal_phase，禁止永久双写（spec §3.11.5.1）。
COMPAT_ALIASES: Tuple[Dict[str, str], ...] = (
    {
        'alias': 'meta.core.db_backends',
        'target': 'meta.core.backend_contracts / meta.core.backend_profiles / meta.core.backend_test_registry',
        'kind': 'module_facade',
        'reason': '旧导入路径兼容门面（仅 re-export，不新增逻辑）',
        'owner': 'platform-core',
        'removal_phase': 'Phase 5',
    },
    {
        'alias': 'meta.core.pg_rls.PG_PROFILE_DEFAULTS',
        'target': 'meta.core.backend_profiles.pg.PROFILE.env_defaults',
        'kind': 'derived_attribute',
        'reason': 'PG profile 默认值派生只读别名，唯一真源在注册表',
        'owner': 'platform-core',
        'removal_phase': 'Phase 4',
    },
    {
        'alias': 'meta.core.db_backends.MIN_PG_VERSION/ROLE_APP/ROLE_MIGRATOR/ROLE_OPS/_mask_dsn',
        'target': 'meta.core.backend_profiles.pg',
        'kind': 'module_constant_reexport',
        'reason': '旧模块级 PG 常量/脱敏函数兼容访问',
        'owner': 'platform-core',
        'removal_phase': 'Phase 5',
    },
    {
        'alias': 'meta.core.db_backends.ENV_*',
        'target': 'meta.core.backend_profiles.pg / meta.core.backend_profiles.sqlite',
        'kind': 'env_constant_reexport',
        'reason': '旧 ENV_* 导入路径经门面转发至 profile env 常量',
        'owner': 'platform-core',
        'removal_phase': 'Phase 5',
    },
    {
        'alias': 'meta.core.db_backends.{TEST_READY_FILES,PG_READY_TEST_FILES,SQLITE_ONLY_*,sqlite_only_*}',
        'target': 'meta.core.backend_test_registry',
        'kind': 'test_registry_reexport',
        'reason': '测试清单兼容视图；WP4 生成 manifest 后由消费方改读 manifest',
        'owner': 'platform-core',
        'removal_phase': 'Phase 4',
    },
    {
        'alias': 'meta.core.db_backends._SQLITE_ONLY_PATTERN_RE',
        'target': 'meta.core.backend_test_registry',
        'kind': 'private_reexport',
        'reason': '旧私有正则元组兼容访问；WP4 manifest 化后删除',
        'owner': 'platform-core',
        'removal_phase': 'Phase 4',
    },
    {
        'alias': 'meta.core.sql_adapters.PGBOUNCER_FORBIDDEN_SQL_PATTERNS',
        'target': 'meta.core.dialect_strategies.pg.DialectStrategy.forbidden_patterns(runtime)',
        'kind': 'derived_attribute',
        'reason': 'PGBOUNCER 运行时禁用规则兼容视图，唯一规则源在 PG DialectStrategy（WP6.2）',
        'owner': 'platform-core',
        'removal_phase': 'Phase 4',
    },
    {
        'alias': 'meta.core.db_backends.PG_INCOMPATIBLE_SQL_PATTERNS',
        'target': 'meta.core.dialect_strategies.pg.DialectStrategy.forbidden_patterns(migration)',
        'kind': 'derived_attribute',
        'reason': '迁移兼容规则兼容视图，与运行时共用单一规则源（WP6.2）',
        'owner': 'platform-core',
        'removal_phase': 'Phase 4',
    },
)


def validate_compat_aliases() -> None:
    """校验兼容别名登记表：字段完整、别名唯一、removal_phase 非空。"""
    seen = set()
    for index, entry in enumerate(COMPAT_ALIASES):
        if not isinstance(entry, Mapping):
            raise BackendConfigError('COMPAT_ALIASES[%d] 必须是映射' % index)
        for field in ('alias', 'target', 'kind', 'reason', 'owner', 'removal_phase'):
            value = entry.get(field)
            if not isinstance(value, str) or not value.strip():
                raise BackendConfigError(
                    'COMPAT_ALIASES[%d] 缺少字段 %s' % (index, field)
                )
        alias = entry['alias']
        if alias in seen:
            raise BackendConfigError('COMPAT_ALIASES 重复别名: %s' % alias)
        seen.add(alias)


# ---------------------------------------------------------------------------
# 注册表 API / 校验
# ---------------------------------------------------------------------------

def _parse_provider_ref(ref: Any) -> Tuple[str, str]:
    if not isinstance(ref, str) or ':' not in ref:
        raise BackendConfigError(
            'provider 引用格式非法（应为 module:factory）: %r' % (ref,)
        )
    module_name, attr_name = ref.split(':', 1)
    module_name = module_name.strip()
    attr_name = attr_name.strip()
    if not module_name or not attr_name or '.' in attr_name:
        raise BackendConfigError(
            'provider 引用格式非法（应为 module:factory）: %r' % (ref,)
        )
    if not attr_name.isidentifier():
        raise BackendConfigError(
            'provider 工厂名非法: %r' % (attr_name,)
        )
    return module_name, attr_name


def _require_providers(profile: BackendProfile, *, experimental: bool = False) -> None:
    missing = [
        kind for kind in REQUIRED_PROVIDER_KINDS
        if not str(profile.providers.get(kind) or '').strip()
    ]
    if missing:
        prefix = '实验后端' if experimental else '后端'
        raise BackendCapabilityError(
            '%s %s 缺少必需 provider 声明: %s'
            % (prefix, profile.name, ', '.join(missing))
        )


def validate_profile(profile: BackendProfile) -> None:
    """校验单个 profile：名称/状态/能力位/provider 完整性（不加载 provider 模块）。"""
    if not isinstance(profile, BackendProfile):
        raise BackendConfigError('profile 必须是 BackendProfile，收到: %r' % (profile,))
    if not profile.name or not isinstance(profile.name, str):
        raise BackendConfigError('profile 缺少 name')
    if profile.status not in ALL_STATUSES:
        raise BackendConfigError(
            '后端 %s 状态 %r 非法（允许: %s）'
            % (profile.name, profile.status, ', '.join(ALL_STATUSES))
        )
    caps = profile.capabilities
    if not caps.test_isolation:
        raise BackendConfigError('后端 %s 缺少 test_isolation 声明' % profile.name)
    if profile.dsn_env and profile.test_dsn_env \
            and profile.dsn_env == profile.test_dsn_env:
        raise BackendConfigError(
            '后端 %s 运行时与测试 DSN 环境变量不得同名' % profile.name
        )
    if profile.runtime_env == profile.test_backend_env:
        raise BackendConfigError(
            '后端 %s 运行时与测试后端环境变量不得同名' % profile.name
        )

    if profile.status == STATUS_SUPPORTED:
        if caps.isolation_mechanism != 'rls':
            raise BackendConfigError(
                '后端 %s 无 RLS 能力，不得标记 supported' % profile.name
            )
        for field_name in REQUIRED_SUPPORTED_CAPABILITIES:
            if not getattr(caps, field_name):
                raise BackendConfigError(
                    'supported 后端 %s 缺少必备能力位 %s'
                    % (profile.name, field_name)
                )
        if not profile.min_version:
            raise BackendConfigError(
                'supported 后端 %s 必须声明 min_version' % profile.name
            )
        _require_providers(profile)
    elif profile.status == STATUS_RETIRED:
        _require_providers(profile)
    elif profile.status == STATUS_EXPERIMENTAL:
        for kind in ('dialect_strategy', 'test'):
            if kind not in profile.providers and kind not in profile.capability_notes:
                raise BackendCapabilityError(
                    '实验后端 %s 缺少 %s provider 且未在 capability_notes 显式声明'
                    % (profile.name, kind)
                )

    for kind, ref in profile.providers.items():
        if kind not in PROVIDER_KINDS:
            raise BackendConfigError(
                '后端 %s 声明了未知 provider 类型 %r' % (profile.name, kind)
            )
        _parse_provider_ref(ref)


def register_profile(profile: BackendProfile, *, allow_override: bool = False) -> None:
    """注册 profile；重复注册默认失败（测试插件可显式 allow_override=True）。"""
    global BACKEND_PROFILES
    validate_profile(profile)
    name = profile.name
    if name in BACKEND_PROFILES and not allow_override:
        raise BackendConfigError('后端 %r 重复注册' % (name,))
    updated = dict(BACKEND_PROFILES)
    updated[name] = profile
    BACKEND_PROFILES = MappingProxyType(updated)
    clear_provider_cache()


def clear_provider_cache() -> None:
    """清空 provider 解析缓存（测试/重新注册 profile 后使用）。"""
    _PROVIDER_CACHE.clear()
    _RESOLVING_PROVIDERS.clear()


def validate_profile_registry() -> None:
    """注册表自检：名称/状态/能力/provider 合法性；不合法时抛 BackendConfigError。"""
    if not BACKEND_PROFILES:
        raise BackendConfigError('BACKEND_PROFILES 为空')
    for key, profile in BACKEND_PROFILES.items():
        if key != profile.name:
            raise BackendConfigError(
                'profile 键 %r 与 name %r 不一致' % (key, profile.name)
            )
        validate_profile(profile)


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
        raise BackendNotFoundError(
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


def list_profiles(status: Optional[str] = None) -> Tuple[BackendProfile, ...]:
    """返回已注册 profile 元组；可按状态过滤。"""
    if status is not None and status not in ALL_STATUSES:
        raise BackendConfigError(
            '未知后端状态 %r；允许值: %s' % (status, ', '.join(ALL_STATUSES))
        )
    return tuple(
        profile for profile in BACKEND_PROFILES.values()
        if status is None or profile.status == status
    )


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


def allowed_dsn_env_names() -> Tuple[str, ...]:
    """拓扑/配置中允许引用的 DSN 环境变量名（仅由已注册 profile 派生）。"""
    names = []
    for profile in BACKEND_PROFILES.values():
        if profile.dsn_env:
            names.append(profile.dsn_env)
        for key, value in profile.env_constants.items():
            if key.startswith('role_dsn:') and value:
                names.append(value)
    return tuple(dict.fromkeys(names))


def resolve_provider(backend: Any, kind: str) -> Any:
    """懒加载 profile 声明的 provider；缺失/加载失败 fail-closed。"""
    profile = get_profile(backend)
    if kind not in PROVIDER_KINDS:
        raise BackendProviderMissingError(
            '后端 %s 请求未知 provider 类型 %r' % (profile.name, kind)
        )
    ref = profile.providers.get(kind)
    if not ref:
        raise BackendProviderMissingError(
            '后端 %s 未声明 %s provider' % (profile.name, kind)
        )
    key = (profile.name, kind, id(profile), str(ref))
    if key in _PROVIDER_CACHE:
        return _PROVIDER_CACHE[key]
    if key in _RESOLVING_PROVIDERS:
        raise BackendConfigError(
            'provider 循环依赖: %s/%s -> %s' % (profile.name, kind, ref)
        )
    try:
        module_name, attr_name = _parse_provider_ref(ref)
    except BackendConfigError as exc:
        raise BackendProviderMissingError(str(exc)) from exc
    _RESOLVING_PROVIDERS.add(key)
    try:
        module = importlib.import_module(module_name)
        factory = getattr(module, attr_name, None)
        if factory is None:
            raise BackendProviderMissingError(
                'provider 工厂缺失: %s (%s/%s)' % (ref, profile.name, kind)
            )
        if not callable(factory):
            raise BackendProviderMissingError(
                'provider 工厂不可调用: %s (%s/%s)' % (ref, profile.name, kind)
            )
        provider = factory()
    except BackendConfigError:
        raise
    except Exception as exc:  # noqa: BLE001 - 统一转为 fail-closed 契约错误
        raise BackendProviderMissingError(
            'provider 加载失败 %s (%s/%s): %s'
            % (ref, profile.name, kind, exc)
        ) from exc
    finally:
        _RESOLVING_PROVIDERS.discard(key)
    _PROVIDER_CACHE[key] = provider
    return provider


def resolve_dialect_diff_impl(key: Any) -> DialectDiffImpl:
    """解析 DIALECT_DIFFS.impl 稳定 key（compat:<backend>#<rule>、
    strategy:<backend>#<method>、boundary 元数据或 registry:<backend>#<id>）；
    非法/不可解析一律 fail-closed（BackendConfigError）。"""
    if not isinstance(key, str) or not key.strip():
        raise BackendConfigError('DIALECT_DIFFS impl key 必须为非空字符串: %r' % (key,))
    normalized = key.strip()
    boundary = DIALECT_DIFF_BOUNDARIES.get(normalized)
    if boundary is not None:
        backend = boundary['backend']
        get_profile(backend)
        return DialectDiffImpl(
            key=normalized,
            backend=backend,
            kind='boundary',
            reason=boundary.get('reason', ''),
        )
    compat_match = _COMPAT_IMPL_KEY_RE.match(normalized)
    if compat_match:
        backend = compat_match.group('backend')
        rule_id = compat_match.group('rule')
        get_profile(backend)
        if backend != BACKEND_PG:
            raise BackendConfigError(
                'DIALECT_DIFFS compat impl 仅支持 pg 方言共享库: %r' % (key,)
            )
        from meta.core.pg_dialect_compat import RULES

        rule = RULES.get(rule_id)
        if rule is None or not callable(rule.handler):
            raise BackendConfigError(
                'DIALECT_DIFFS compat impl 无法解析到共享库规则: %r' % (key,)
            )
        return DialectDiffImpl(
            key=normalized,
            backend=backend,
            kind='compat',
            handler=rule.handler,
        )
    match = _STRATEGY_IMPL_KEY_RE.match(normalized)
    if not match:
        raise BackendConfigError(
            'DIALECT_DIFFS impl key 格式非法（需 compat:<backend>#<rule>、'
            'strategy:<backend>#<method> 或 registry:<backend>#<id>）: %r' % (key,)
        )
    backend = match.group('backend')
    method_name = match.group('method')
    strategy = resolve_provider(backend, 'dialect_strategy')
    strategy_backend = getattr(strategy, 'backend', None)
    if strategy_backend != backend:
        raise BackendConfigError(
            'DIALECT_DIFFS impl key 后端不匹配: key=%r strategy.backend=%r'
            % (key, strategy_backend)
        )
    handler = getattr(strategy, method_name, None)
    if handler is None or not callable(handler):
        raise BackendConfigError(
            'DIALECT_DIFFS impl key 无法解析到策略方法: %r' % (key,)
        )
    return DialectDiffImpl(
        key=normalized,
        backend=backend,
        kind='strategy',
        handler=handler,
    )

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


def schema_snapshot_name(raw: Any) -> str:
    """按后端返回 profile 声明的 schema 快照文件名（不含目录）。"""
    profile = get_profile(raw)
    name = profile.schema_snapshot_name
    if not name:
        raise BackendConfigError('后端 %r 未声明 schema_snapshot_name' % profile.name)
    return name


def schema_snapshot_file(raw: Any, root: Optional[Any] = None) -> Path:
    """按后端返回 schema 快照文件路径（meta/schemas/<profile 声明>），不校验存在性。

    ``root`` 可覆盖仓库根（测试夹具临时根用）。
    """
    name = schema_snapshot_name(raw)
    base = Path(root).resolve() if root is not None else Path(__file__).resolve().parents[2]
    return base / 'meta' / 'schemas' / name


def schema_snapshot_path(raw: Any, root: Optional[Any] = None) -> Path:
    """按后端返回测试用 schema 快照文件路径（meta/schemas/<profile 声明>）；缺失 fail-fast。"""
    profile = get_profile(raw)
    path = schema_snapshot_file(profile.name, root=root)
    if not path.is_file():
        raise FileNotFoundError(
            '后端 %r 的 schema 快照缺失: %s' % (profile.name, path)
        )
    return path


# ---------------------------------------------------------------------------
# 适配器工厂注册表（WP3.3）与测试运行时覆盖钩子（WP3.2）
# ---------------------------------------------------------------------------

@runtime_checkable
class RuntimeTestHook(Protocol):
    """测试运行时覆盖钩子协议。

    - ``active()``: 当前是否处于测试命名空间（显式注册后才会被调用）；
    - ``create_data_source(backend, db_path=None)``: 返回测试 provider 提供的
      当前用例数据源（禁止静默回落生产路径）。
    """

    def active(self) -> bool:
        ...

    def create_data_source(self, backend: str, db_path: Optional[str] = None) -> Any:
        ...


def register_runtime_override(
    hook: RuntimeTestHook,
    *,
    allow_override: bool = False,
) -> None:
    """显式注册测试运行时覆盖钩子；重复注册默认失败。"""
    global _RUNTIME_OVERRIDE
    if hook is None:
        raise BackendConfigError('runtime override hook 不能为空')
    if not callable(getattr(hook, 'active', None)) or not callable(
        getattr(hook, 'create_data_source', None)
    ):
        raise BackendConfigError(
            'runtime override hook 必须实现 active() 与 create_data_source(backend, db_path=None)'
        )
    if _RUNTIME_OVERRIDE is not None and not allow_override:
        raise BackendConfigError('runtime override hook 已注册；如需替换请显式 allow_override=True')
    _RUNTIME_OVERRIDE = hook


def clear_runtime_override() -> None:
    """清除已注册的测试运行时覆盖钩子（生产路径恢复按 DB_BACKEND 分派）。"""
    global _RUNTIME_OVERRIDE
    _RUNTIME_OVERRIDE = None


def get_runtime_override() -> Optional[RuntimeTestHook]:
    """返回当前已注册的运行时覆盖钩子（未注册返回 None）。"""
    return _RUNTIME_OVERRIDE


def is_runtime_override_active() -> bool:
    """是否已注册钩子且钩子声明当前生效。"""
    hook = _RUNTIME_OVERRIDE
    if hook is None:
        return False
    return bool(hook.active())


def register_adapter(
    backend: Any,
    factory: Callable[..., Any],
    *,
    allow_override: bool = False,
) -> None:
    """按后端名注册数据源适配器工厂（``factory(db_path=None) -> DataSource``）。"""
    name = normalize_backend_name(backend)
    if not callable(factory):
        raise BackendConfigError('后端 %s 的适配器工厂必须可调用' % name)
    if name in _ADAPTER_FACTORIES and not allow_override:
        raise BackendConfigError('后端 %r 重复注册适配器工厂' % (name,))
    _ADAPTER_FACTORIES[name] = factory


def get_adapter(backend: Any) -> Callable[..., Any]:
    """按后端名取适配器工厂；未注册/禁用 fail-closed。"""
    name = normalize_backend_name(backend)
    factory = _ADAPTER_FACTORIES.get(name)
    if factory is None:
        raise BackendProviderMissingError(
            '后端 %s 未注册适配器工厂（get_adapter fail-closed）' % name
        )
    return factory


def list_adapters() -> Tuple[str, ...]:
    """返回已注册适配器工厂的后端名（按 profile 注册顺序）。"""
    ordered = [name for name in BACKEND_PROFILES if name in _ADAPTER_FACTORIES]
    ordered.extend(name for name in _ADAPTER_FACTORIES if name not in BACKEND_PROFILES)
    return tuple(ordered)


def dialect_to_backend_map() -> Mapping[str, str]:
    """由已注册 profile 的 ``dialects`` 派生 dialect -> backend 映射。"""
    mapping: Dict[str, str] = {}
    for name, profile in BACKEND_PROFILES.items():
        for dialect in profile.dialects:
            key = str(dialect).strip().lower()
            if not key:
                continue
            existing = mapping.get(key)
            if existing is not None and existing != name:
                raise BackendConfigError(
                    'dialect %r 同时被后端 %r 与 %r 声明' % (key, existing, name)
                )
            mapping[key] = name
    return MappingProxyType(mapping)


def resolve_backend_for_dialect(dialect: Any) -> Optional[str]:
    """按 dialect 解析后端名；未知 dialect 返回 None（由调用方 fail-fast）。"""
    key = str(dialect or '').strip().lower()
    if not key:
        return None
    return dialect_to_backend_map().get(key)


# ---------------------------------------------------------------------------
# 多 Agent 槽位（中性能力）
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


# ---------------------------------------------------------------------------
# 后端 profile 引导加载（避免循环 import：profile 包在加载时回调注册）
# ---------------------------------------------------------------------------

importlib.import_module('meta.core.backend_profiles')
