# -*- coding: utf-8 -*-
"""PostgreSQL + RLS 契约常量（SSOT）。

依据: docs/specs/spec-tenant-pg-rls-2026-12-16/spec.md §3.10
职责:
- 全仓唯一的 PG 角色名 / GUC 名 / 策略名 / 版本下限真源；
- PG profile 默认值（PG_PROFILE_DEFAULTS / pg_profile_env）由
  meta.core.db_backends.BACKEND_PROFILES['pg'].env_defaults 派生，不在此二次声明；
- sql_adapters（Phase 1 上下文注入）、schema_generator（Phase 1 PG DDL）、
  gen_rls_policies（Phase 3 策略生成）均从这里取值，禁止各自硬编码字符串。
"""

from __future__ import annotations

# 最低支持版本（security_invoker 视图 + 成熟 RLS，spec §2 R1）
MIN_PG_VERSION = 15

# 三角色（部署侧建角色与密码，代码只引用名称）
ROLE_MIGRATOR = "meta_migrator"  # 表 owner，DDL/迁移专用
ROLE_APP = "meta_app"  # 应用运行时，仅 DML，非 owner，无 BYPASSRLS
ROLE_OPS = "meta_ops"  # 平台运维，独立连接池 + 显式 ops_platform 策略

# 事务级 GUC 名（set_config(name, value, true)）
GUC_TENANT_ID = "app.tenant_id"
GUC_OPS_REASON = "app.ops_reason"

# RLS 策略名
POLICY_TENANT_ISOLATION = "tenant_isolation"
POLICY_OPS_PLATFORM = "ops_platform"
POLICY_PLATFORM_DEFAULT_READ = "platform_default_read"

# PG profile 下的环境变量默认值（spec §2 R4 / §3.2）：
# 声明真源为 meta.core.db_backends.BACKEND_PROFILES['pg'].env_defaults，
# 这里通过模块级 __getattr__ 派生为只读别名（见文件末尾），不再二次声明。

# 白名单（Phase 3 策略审计使用；Phase 1 先落契约骨架，默认禁止任何例外）
# 每项格式: {"object": "schema.obj", "reason": "...", "owner": "..."}
SECURITY_DEFINER_VIEW_ALLOWLIST: tuple = ()
MATERIALIZED_VIEW_ALLOWLIST: tuple = ()
RLS_DISABLE_ALLOWLIST: tuple = ()
TRUNCATE_GRANT_ALLOWLIST: tuple = ()


def __getattr__(name: str):
    """PG_PROFILE_DEFAULTS 派生别名：始终等于注册表 pg profile 的 env_defaults。"""
    if name == "PG_PROFILE_DEFAULTS":
        from meta.core.db_backends import pg_profile_defaults

        return pg_profile_defaults()
    raise AttributeError("module %r has no attribute %r" % (__name__, name))


def pg_profile_env() -> dict:
    """返回 PG profile 应注入的环境变量默认值（供入口/测试装配使用）。"""
    from meta.core.db_backends import pg_profile_defaults

    return pg_profile_defaults()
