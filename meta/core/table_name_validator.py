# -*- coding: utf-8 -*-
import re
from meta.core.models import registry

# SQL injection prevention: only allow safe identifier names
# Format: starts with letter or underscore, followed by letters/digits/underscores
_SAFE_TABLE_NAME = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')

_VALID_TABLES_CACHE = None
_EXTRA_TABLES = set()

# [Spec 16 2026-08-29] 新表名（permission_sets/orgs 等）已由 registry.all() 动态加入
# [v138 2026-10-30] 权限双轨收口：roles / role_permissions / role_data_permissions /
#   role_dimension_scopes / role_menu 已退役（YAML 删除 + 迁移 v138 落库），
#   不再出现在静态白名单；permission_set_* 由 registry 动态加入。
_SYSTEM_TABLES = frozenset({
    'users', 'permissions',
    # [Spec 19 2026-09-15] user_group_members / group_roles / user_groups 已 DROP (v089)
    # 由 org_members / org_permission_sets / orgs 替代
    'annotations', 'audit_logs',
    # [CAP-27 2026-11-30] 单据留言与活动（平台表，非 BO / 无 YAML schema）
    'activity_log',
    'change_events', 'change_subscriptions', 'filter_variants',
    # [Spec 20 2026-11-14] 消息中心 P1-b：投递记录 + 站内收件箱
    'notification_deliveries', 'notification_inbox',
    # [Spec 20 v2.2 2026-11-17] 消息历史唯一真源（E/W/I/S）
    'message_occurrences',
    'menu', 'menu_permissions',
    'permission_rules', 'permission_bundles',
    'enum_values', 'enum_types',
    'hierarchies', 'hierarchy_scopes',
    'data_permissions',
    'orgs', 'org_members', 'org_permission_sets',
    'employee_data_scopes',
    # [PII P0 2026-12-07] 访问审计（只追加）与揭示授权令牌（平台表 / 无 YAML schema）
    'access_audit_logs', 'pii_reveal_grants',
    # [PII P1-c 2026-12-07] 保留清理上下文（受控删除开关，事务内占位）
    'audit_purge_ctx',
    # [PII P1-d 2026-12-07] L3 导出一次性下载令牌（平台表 / 无 YAML schema）
    'pii_export_tokens',
    # [PII P1-e 2026-12-07] 存量加密回填状态（平台表 / 无 YAML schema）
    'pii_backfill_state',
    # 平台异常队列（v421 物理表 / 无 YAML schema）
    'hu_exceptions',
    'sqlite_master', 'sqlite_sequence',
})


def _build_valid_tables():
    global _VALID_TABLES_CACHE
    if _VALID_TABLES_CACHE is not None:
        return _VALID_TABLES_CACHE
    _VALID_TABLES_CACHE = set(_SYSTEM_TABLES)
    _VALID_TABLES_CACHE.update(_EXTRA_TABLES)
    for meta_obj in registry.all():
        if hasattr(meta_obj, 'table_name') and meta_obj.table_name:
            _VALID_TABLES_CACHE.add(meta_obj.table_name)
    return _VALID_TABLES_CACHE


def validate_table_name(table_name):
    valid_tables = _build_valid_tables()
    if table_name not in valid_tables:
        raise ValueError(
            f"Invalid table name: '{table_name}'. "
            f"Must be one of registered tables from YAML schemas."
        )
    return table_name


def is_valid_table_name(table_name):
    valid_tables = _build_valid_tables()
    return table_name in valid_tables


def register_table_name(table_name):
    """Register a table name. Reject unsafe names to prevent SQL injection.

    Args:
        table_name: Table name to register. Must be a safe SQL identifier
                    (letters, digits, underscores; cannot start with digit).

    Raises:
        ValueError: If the table name is not a safe SQL identifier.
    """
    global _EXTRA_TABLES, _VALID_TABLES_CACHE
    if not _SAFE_TABLE_NAME.match(table_name or ''):
        raise ValueError(
            f"Invalid table name: '{table_name}'. "
            f"Must match {_SAFE_TABLE_NAME.pattern}"
        )
    _EXTRA_TABLES.add(table_name)
    _VALID_TABLES_CACHE = None


def invalidate_cache():
    global _VALID_TABLES_CACHE
    _VALID_TABLES_CACHE = None
