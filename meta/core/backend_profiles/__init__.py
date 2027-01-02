# -*- coding: utf-8 -*-
"""后端 profile 包：懒加载并注册各后端 profile（WP2）。

依据: docs/specs/spec-tenant-pg-rls-2026-12-16/spec.md §3.11.5.3 WP2.2/WP2.3

职责:
- 动态加载 ``pg`` / ``sqlite`` profile 模块（避免通用契约核心静态 import 后端专有模块）；
- 聚合 profile 包导出名并登记 ``BACKEND_SPECIFIC_MODULE_ALLOWLIST``；
- 向 ``meta.core.backend_contracts`` 注册 profile 并执行注册表自检。

边界:
- 通用契约核心不得静态 import 本包中的 PG profile；本包由契约模块加载期回调触发；
- 后端专有 env 字面量只允许出现在本包/profile 与 provider 白名单文件。
"""

from __future__ import annotations

import importlib
from typing import Any, Dict, Tuple

_contracts = importlib.import_module('meta.core.backend_contracts')

_pg = importlib.import_module(__name__ + '.pg')
_sqlite = importlib.import_module(__name__ + '.sqlite')

PG_PROFILE = _pg.PROFILE
SQLITE_PROFILE = _sqlite.PROFILE

# 兼容旧 db_backends 模块级私有/派生名（到期 Phase 5，见 spec §3.11.5.3 WP2.6）
_mask_dsn = _pg._mask_dsn
MIN_PG_VERSION = _pg.MIN_PG_VERSION
ROLE_APP = _pg.ROLE_APP
ROLE_MIGRATOR = _pg.ROLE_MIGRATOR
ROLE_OPS = _pg.ROLE_OPS

# 后端专属模块白名单：新增带后端专有逻辑的模块必须在此登记（spec §3.10 #16）
BACKEND_SPECIFIC_MODULE_ALLOWLIST: Tuple[Dict[str, str], ...] = (
    {
        'module': 'meta.core.pg_rls',
        'backend': _contracts.BACKEND_PG,
        'reason': 'PG 角色/策略/GUC/白名单/版本下限契约',
    },
    {
        'module': 'meta.tests.pg_test_provider',
        'backend': _contracts.BACKEND_PG,
        'reason': 'PG 测试隔离 provider：每用例 schema、种子模板克隆、兼容对象与孤儿 schema 清扫',
    },
    {
        'module': 'meta.tools.pg_readiness_report',
        'backend': _contracts.BACKEND_PG,
        'reason': 'PG 迁移就绪度报告与 --check 漂移门禁',
    },
    {
        'module': 'meta.core.pg_ops',
        'backend': _contracts.BACKEND_PG,
        'reason': 'PG 备份/恢复/健康检查/恢复演练运维分派',
    },
    {
        'module': 'scripts.pg_debt',
        'backend': _contracts.BACKEND_PG,
        'reason': 'PG 测试债务盘点/门禁 CLI（pg_debt check/metrics）',
    },
    {
        'module': 'meta.core.backend_profiles.pg',
        'backend': _contracts.BACKEND_PG,
        'reason': 'PG profile 与 PG env/角色 DSN/槽位常量声明处（Phase 1.6 WP2.2）',
    },
    {
        'module': 'meta.core.backend_profiles.sqlite',
        'backend': _contracts.BACKEND_SQLITE,
        'reason': 'SQLite profile 与 SQLite 路径/env 常量声明处（Phase 1.6 WP2.3）',
    },
    {
        'module': 'meta.core.schema_ddl.pg',
        'backend': _contracts.BACKEND_PG,
        'reason': 'PG DDL provider：类型/列/视图/索引/GIN/整库基线生成（Phase 1.6 WP5.1）',
    },
    {
        'module': 'meta.core.schema_ddl.sqlite',
        'backend': _contracts.BACKEND_SQLITE,
        'reason': 'SQLite DDL provider：迁移内省/重建表/索引对齐（Phase 1.6 WP5.1）',
    },
    {
        'module': 'meta.core.dialect_strategies.pg',
        'backend': _contracts.BACKEND_PG,
        'reason': 'PG 方言策略 provider：禁用 SQL 规则单一来源与 SQLite→PG 改写（Phase 1.6 WP6.2/WP9.1）',
    },
    {
        'module': 'meta.core.dialect_strategies.sqlite',
        'backend': _contracts.BACKEND_SQLITE,
        'reason': 'SQLite 方言策略 provider：恒等翻译与表结构内省（Phase 1.6 WP9.1）',
    },
    {
        'module': 'meta.core.migration_providers.pg',
        'backend': _contracts.BACKEND_PG,
        'reason': 'PG 迁移策略 provider：基线/迁移表/锁配置/版本边界/兼容规则（Phase 1.6 WP6.1）',
    },
    {
        'module': 'meta.core.migration_providers.sqlite',
        'backend': _contracts.BACKEND_SQLITE,
        'reason': 'SQLite 迁移策略 provider：迁移表 DDL 与表级锁配置（Phase 1.6 WP6.1）',
    },
    {
        'module': 'meta.core.ops_providers.pg_ops',
        'backend': _contracts.BACKEND_PG,
        'reason': 'PG 运维 provider：备份/恢复/健康检查/恢复演练（Phase 1.6 WP7.2）',
    },
    {
        'module': 'meta.core.ops_providers.sqlite_ops',
        'backend': _contracts.BACKEND_SQLITE,
        'reason': 'SQLite 运维 provider：文件备份/恢复/诊断（Phase 1.6 WP7.2）',
    },
    {
        'module': 'meta.core.runtime_providers.pg',
        'backend': _contracts.BACKEND_PG,
        'reason': 'PG 运行时 provider：预检/健康监控/无隐式 DDL 声明（Phase 1.6 WP7.1）',
    },
    {
        'module': 'meta.core.runtime_providers.sqlite',
        'backend': _contracts.BACKEND_SQLITE,
        'reason': 'SQLite 运行时 provider：文件/WAL 预检、直连初始化与健康监控（Phase 1.6 WP7.1）',
    },
    {
        'module': 'meta.core.isolation_providers.pg',
        'backend': _contracts.BACKEND_PG,
        'reason': 'PG 隔离 provider：RLS 机制声明与事务级租户 GUC 绑定（Phase 1.6 WP7.1）',
    },
    {
        'module': 'meta.core.isolation_providers.sqlite',
        'backend': _contracts.BACKEND_SQLITE,
        'reason': 'SQLite 隔离 provider：应用层行过滤机制声明（Phase 1.6 WP7.1）',
    },
    {
        'module': 'meta.core.sqlite_tx_state',
        'backend': _contracts.BACKEND_SQLITE,
        'reason': 'SQLite 事务级状态：连接池事务标志与嵌套深度管理（Phase 1.6 WP11.4 登记）',
    },
    {
        'module': 'meta.core.sqlite_version_guard',
        'backend': _contracts.BACKEND_SQLITE,
        'reason': 'SQLite 版本与特性下限守卫（Phase 1.6 WP11.4 登记）',
    },
    {
        'module': 'scripts.gen_pg_reference_seed',
        'backend': _contracts.BACKEND_PG,
        'reason': 'PG 参考种子生成脚本（Phase 1.6 WP11.4 登记）',
    },
    {
        'module': 'scripts.pg_baseline_drift_screen',
        'backend': _contracts.BACKEND_PG,
        'reason': 'PG 基线漂移筛选脚本，消费 manifest 与 PG 测试命名空间 env（Phase 1.6 WP11.4 登记）',
    },
)

__all__ = [
    'BACKEND_SPECIFIC_MODULE_ALLOWLIST',
    'PG_PROFILE',
    'SQLITE_PROFILE',
]

# 注册顺序固定（PG 先于 SQLite），注册表键顺序稳定可断言
_contracts.register_profile(PG_PROFILE)
_contracts.register_profile(SQLITE_PROFILE)
_contracts.validate_profile_registry()

# 聚合子模块导出名（含 PG 惰性兼容名，需在 profile 注册完成后执行）
for _module in (_pg, _sqlite):
    for _name in getattr(_module, '__all__', ()):
        if _name == 'PROFILE':
            continue
        if _name not in __all__:
            __all__.append(_name)
        globals()[_name] = getattr(_module, _name)

# 适配器工厂随 profile 注册（WP3.3）：工厂内部懒加载 datasource，避免循环 import
_contracts.register_adapter(_contracts.BACKEND_PG, _pg.create_adapter)
_contracts.register_adapter(_contracts.BACKEND_SQLITE, _sqlite.create_adapter)
