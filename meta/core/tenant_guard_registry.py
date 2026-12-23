# -*- coding: utf-8 -*-
"""[WP2 2026-12-23] 租户守卫 / 封装 helper 登记表（静态护栏单一信任源）。

静态扫描器只信任本文件登记的 helper（按函数名）；不再按名字相似度自动放行。
新增 helper 必须同时登记：证明的租户语义 + 对应测试，否则扫描器按绕过处理。

依据：docs/specs/spec-tenant-defense-hardening-2026-12-23.md WP2。
"""

from __future__ import annotations

#: 核心租户 helper（qualified name -> 语义证明 + 测试）
GUARD_FUNCTIONS = {
    'meta.core.tenant_sql_guard.apply_tenant_scope': {
        'semantics': '为 SELECT/UPDATE/DELETE 注入 tenant_id = ? 谓词（AST 校验已治理）',
        'test': 'meta/tests/service/tenant/test_tenant_guard_strict.py',
    },
    'meta.core.tenant_sql_guard.tenant_condition': {
        'semantics': '返回 tenant_id = ? 条件片段与参数',
        'test': 'meta/tests/service/tenant/test_tenant_guard_strict.py',
    },
    'meta.core.tenant_sql_guard.append_tenant_condition': {
        'semantics': '在已有 WHERE 追加 tenant_id = ? 条件',
        'test': 'meta/tests/service/tenant/test_tenant_guard_strict.py',
    },
    'meta.core.tenant_sql_guard.tenant_exists': {
        'semantics': '按 id + tenant_id 判断行存在性',
        'test': 'meta/tests/service/tenant/test_tenant_guard_strict.py',
    },
    'meta.core.tenant_sql_guard.tenant_insert_parts': {
        'semantics': 'INSERT 列片段新增 tenant_id',
        'test': 'meta/tests/service/tenant/test_tenant_guard_strict.py',
    },
    'meta.core.tenant_sql_guard.tenant_values_parts': {
        'semantics': 'INSERT VALUES 占位片段新增租户参数',
        'test': 'meta/tests/service/tenant/test_tenant_guard_strict.py',
    },
    'meta.core.tenant_sql_guard.tenant_scoped_query': {
        'semantics': '按强制口径改写 SQL（单表/JOIN 别名/写语句）后执行查询',
        'test': 'meta/tests/service/tenant/test_tenant_paths_all.py',
    },
    'meta.core.tenant_sql_guard.tenant_scoped_execute': {
        'semantics': '按强制口径改写写语句后执行',
        'test': 'meta/tests/service/tenant/test_tenant_paths_all.py',
    },
    'meta.core.tenant_sql_rewriter.rewrite_sql': {
        'semantics': 'SQL 租户改写器（enforce/shadow），覆盖 JOIN 别名与写语句租户列',
        'test': 'meta/tests/service/tenant/test_tenant_sql_rewriter.py',
    },
}

#: 仓储层 / 数据源统一封装（必须带表参数才视为租户守卫）
WRAPPER_FUNCTIONS = frozenset({
    '_scope',
    '_rows',
    '_one',
    '_fetch',
    '_fetch_first',
    '_query',
    '_execute',
    'scoped_query',
    'scoped_execute',
})

#: 数据访问方法（配合表参数 helper，如 ``_table()``）——仅在登记的后缀范围内信任
TABLE_HELPER_SUFFIXES = ('_table',)

#: 历史本地别名（已收口到登记 helper 的薄封装）
LEGACY_GUARD_ALIASES = frozenset({'_tenant_condition', '_apply_tenant_scope'})

#: 裸 SQL 扫描时按函数名识别为「租户守卫」的简单名集合
GUARD_NAMES = frozenset(
    {qualified.rsplit('.', 1)[-1] for qualified in GUARD_FUNCTIONS} | set(LEGACY_GUARD_ALIASES))


def guard_semantics(qualified_name: str):
    """返回登记语义与测试位置；未登记返回 None。"""
    return GUARD_FUNCTIONS.get(qualified_name)


def is_registered_guard(name: str) -> bool:
    return bool(name) and name in GUARD_NAMES


def is_registered_wrapper(name: str) -> bool:
    return bool(name) and name in WRAPPER_FUNCTIONS


def is_registered_table_helper(name: str) -> bool:
    return bool(name) and any(name.endswith(suffix) for suffix in TABLE_HELPER_SUFFIXES)
