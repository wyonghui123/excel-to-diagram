# -*- coding: utf-8 -*-
"""分析接口访问控制（唯一入口）。

依据: docs/specs/spec-analytics-view-bo-ui-2026-11-30.md §6.1 / §14（R2/R4/R5）

契约:
    resolve_analytics_access(object_type, action='crud_read', data_source=None)
        -> (meta_obj, tenant_id)

五步判定（任一步不满足即抛 ``AnalyticsError``）:
1. 对象存在；
2. ``analytical_model.enabled`` 为真；
3. 权限：只读元数据声明的权限码（禁止硬编码），无声明时对非管理员 default-deny；
4. 租户上下文：显式上下文 → users.tenant_id，均缺失则 fail-closed；
5. 事实表安全：参与租户隔离的表必须真有 ``tenant_id`` 列，否则 fail-closed
   （避免 ``apply_tenant_scope`` 静默跳过形成假安全）。

平台表（``is_tenant_scoped`` 为 False）不参与行级隔离，tenant_id 返回 None。
"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from meta.core import analytics_errors as ae
from meta.core.analytics_errors import AnalyticsError
from meta.core.permission_gate import (
    evaluate_code,
    is_admin_user,
    resolve_declared_permission,
)
from meta.core.tenancy import is_tenant_scoped
from meta.core.tenant_context import explicit_tenant_id, resolve_user_tenant
from meta.core.tenant_sql_guard import has_tenant_column, tenant_condition

logger = logging.getLogger(__name__)

#: 「缺权限码」审计告警按对象去重；进程内只告警一次，避免每请求刷屏。
_warned_no_permission: set = set()


def _current_user(user_info: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if user_info is not None:
        return user_info
    try:
        from meta.services.auth_middleware import get_current_user

        return get_current_user() or {}
    except Exception:  # noqa: BLE001 - 无请求上下文/未登录
        return {}


def _fact_table(analytical_model: Dict[str, Any]) -> str:
    fact = analytical_model.get('fact') or {}
    if isinstance(fact, dict):
        return str(fact.get('table') or '')
    return ''


def _request_tenant_id(user: Dict[str, Any], data_source: Any = None) -> Optional[int]:
    """显式上下文优先，其次 users.tenant_id；不回落默认租户（fail-closed）。"""
    tid = explicit_tenant_id()
    if tid is not None:
        return int(tid)
    uid = user.get('user_id') or user.get('id')
    if uid is None:
        return None
    return resolve_user_tenant(uid, data_source=data_source)


def _check_permission(user: Dict[str, Any], object_type: str, action: str) -> None:
    """权限码只从 BO 元数据读；无声明时非管理员 403（Odoo access rights 语义）。"""
    if is_admin_user(user):
        return
    required = resolve_declared_permission(object_type, action)
    if not required:
        if object_type not in _warned_no_permission:
            _warned_no_permission.add(object_type)
            logger.warning(
                '[analytics] 对象 %s 未声明 %s 权限码，非管理员将按 default-deny 拒绝',
                object_type,
                action,
            )
        raise AnalyticsError(
            ae.NO_PERMISSION,
            '该对象未声明分析权限码，仅管理员可用',
            details={'object_type': object_type, 'action': action},
        )
    if not evaluate_code(user, required):
        raise AnalyticsError(
            ae.NO_PERMISSION,
            '无分析查询权限',
            details={'object_type': object_type, 'permission': required},
        )


def resolve_analytics_access(
    object_type: str,
    action: str = 'crud_read',
    data_source: Any = None,
    user_info: Optional[Dict[str, Any]] = None,
    require_model: bool = True,
) -> Tuple[Any, Optional[int]]:
    """返回 ``(meta_obj, tenant_id)``；不满足条件时抛 ``AnalyticsError``。

    ``require_model=False`` 供 legacy ``/analytics/<bo>`` 使用：老接口不要求
    ``analytical_model``，但仍必须过权限与租户安全两道关。
    """
    from meta.core.models import registry

    meta_obj = registry.get(object_type)
    if meta_obj is None:
        raise AnalyticsError(
            ae.NO_MODEL,
            f'对象不存在: {object_type}',
            details={'object_type': object_type},
        )

    analytical_model = getattr(meta_obj, 'analytical_model', None) or {}
    if require_model and (not isinstance(analytical_model, dict)
                          or not analytical_model.get('enabled')):
        raise AnalyticsError(
            ae.NO_MODEL,
            f'对象未启用分析模型: {object_type}',
            details={'object_type': object_type},
        )

    user = _current_user(user_info)
    _check_permission(user, object_type, action)

    table = _fact_table(analytical_model) if require_model else str(
        getattr(meta_obj, 'table_name', '') or ''
    )
    if not table:
        raise AnalyticsError(
            ae.NO_MODEL,
            f'分析模型缺少 fact.table: {object_type}',
            details={'object_type': object_type},
        )
    if not is_tenant_scoped(table):
        return meta_obj, None

    tenant_id = _request_tenant_id(user, data_source=data_source)
    if tenant_id is None:
        raise AnalyticsError(
            ae.TENANT_UNSAFE,
            '缺少租户上下文，拒绝查询',
            details={'object_type': object_type, 'table': table},
        )
    if data_source is not None and not has_tenant_column(data_source, table):
        raise AnalyticsError(
            ae.TENANT_UNSAFE,
            f'事实表 {table} 未纳入租户隔离（缺 tenant_id 列）',
            details={'object_type': object_type, 'table': table},
        )
    return meta_obj, int(tenant_id)


_INSERT_BEFORE = (' GROUP BY ', ' ORDER BY ', ' LIMIT ')


def apply_legacy_tenant_scope(
    sql: str,
    params: Sequence[Any],
    table: str,
    tenant_id: Optional[int],
    data_source: Any,
    column_prefix: str = 'r.',
) -> Tuple[str, List[Any]]:
    """给 legacy 手写 SQL 注入租户谓词（仅租户域表；平台表原样返回）。

    legacy builder 以 ``FROM <table> r`` 为基表，故谓词带 ``r.`` 前缀，
    避免与 JOIN 表的同名 ``tenant_id`` 列冲突。
    """
    clause, extra = tenant_condition(
        table, data_source, tenant_id, column_prefix=column_prefix
    )
    if not clause:
        return sql, list(params)

    upper = sql.upper()
    positions = [upper.find(k) for k in _INSERT_BEFORE if upper.find(k) >= 0]
    idx = min(positions) if positions else len(sql)
    has_where = ' WHERE ' in upper[:idx]
    joiner = ' AND ' if has_where else ' WHERE '
    return sql[:idx] + joiner + clause + sql[idx:], list(params) + list(extra)


# ---------------------------------------------------------------- 查询白名单
def validate_dimensions(model: Any, dimensions: Sequence[Any]) -> List[str]:
    if dimensions is None:
        dimensions = []
    if not isinstance(dimensions, (list, tuple)):
        raise AnalyticsError(ae.INVALID_FIELD, 'dimensions 必须是数组')
    if len(dimensions) > ae.MAX_DIMENSIONS:
        raise AnalyticsError(
            ae.TOO_MANY_DIMENSIONS,
            f'维度最多 {ae.MAX_DIMENSIONS} 个',
            details={'requested': len(dimensions), 'max': ae.MAX_DIMENSIONS},
        )
    unknown = [d for d in dimensions if not isinstance(d, str) or d not in model.dimensions]
    if unknown:
        raise AnalyticsError(
            ae.INVALID_FIELD,
            '存在未声明的维度',
            details={'unknown_dimensions': [str(d) for d in unknown],
                     'allowed': sorted(model.dimensions)},
        )
    return list(dimensions)


def validate_measures(model: Any, measures: Sequence[Any]) -> List[str]:
    if not measures or not isinstance(measures, (list, tuple)):
        raise AnalyticsError(ae.INVALID_FIELD, 'measures 不能为空且必须是数组')
    unknown = [m for m in measures if not isinstance(m, str) or m not in model.measures]
    if unknown:
        raise AnalyticsError(
            ae.INVALID_FIELD,
            '存在未声明的度量',
            details={'unknown_measures': [str(m) for m in unknown],
                     'allowed': sorted(model.measures)},
        )
    return list(measures)


#: 过滤算子白名单（与 analytical_engine.SUPPORTED_FILTER_OPS 保持一致）
_ALLOWED_FILTER_OPS = frozenset({'eq', 'in', 'gte', 'lte', 'contains'})
_MAX_IN_VALUES = 200
_MAX_SEARCH_LENGTH = 100
_DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
_SCALAR_TYPES = (str, int, float, bool)


def _validate_filter_value(dim_id: str, value: Any,
                           declared_ops: Sequence[str]) -> None:
    """校验单个维度的过滤值形态：标量=eq，对象=算子→值。"""
    if not isinstance(value, dict):
        if 'eq' not in declared_ops:
            raise AnalyticsError(
                ae.INVALID_FIELD, f'维度 {dim_id} 不支持等值过滤',
                details={'allowed_ops': sorted(declared_ops)},
            )
        if not isinstance(value, _SCALAR_TYPES) or value is None:
            raise AnalyticsError(ae.INVALID_FIELD, f'维度 {dim_id} 的过滤值非法')
        return

    if not value:
        raise AnalyticsError(ae.INVALID_FIELD, f'维度 {dim_id} 的过滤对象不能为空')
    for op, raw in value.items():
        if op not in _ALLOWED_FILTER_OPS:
            raise AnalyticsError(
                ae.INVALID_FIELD, f'未知过滤算子 {op}',
                details={'allowed_ops': sorted(_ALLOWED_FILTER_OPS)},
            )
        if op not in declared_ops:
            raise AnalyticsError(
                ae.INVALID_FIELD, f'维度 {dim_id} 未声明算子 {op}',
                details={'allowed_ops': sorted(declared_ops)},
            )
        if op == 'in':
            if not isinstance(raw, (list, tuple)) or not raw:
                raise AnalyticsError(ae.INVALID_FIELD, f'维度 {dim_id} 的 in 需非空数组')
            if len(raw) > _MAX_IN_VALUES:
                raise AnalyticsError(
                    ae.INVALID_FIELD, f'维度 {dim_id} 的 in 值过多',
                    details={'max': _MAX_IN_VALUES, 'requested': len(raw)},
                )
            if any(not isinstance(item, _SCALAR_TYPES) or item is None for item in raw):
                raise AnalyticsError(ae.INVALID_FIELD, f'维度 {dim_id} 的 in 含非法值')
        elif op == 'contains':
            if not isinstance(raw, str) or not raw.strip():
                raise AnalyticsError(ae.INVALID_FIELD, f'维度 {dim_id} 的 contains 需非空字符串')
            if len(raw) > _MAX_SEARCH_LENGTH:
                raise AnalyticsError(
                    ae.INVALID_FIELD, f'维度 {dim_id} 的 contains 过长',
                    details={'max': _MAX_SEARCH_LENGTH},
                )
        else:
            if not isinstance(raw, _SCALAR_TYPES) or raw is None:
                raise AnalyticsError(ae.INVALID_FIELD, f'维度 {dim_id} 的 {op} 值非法')


def validate_filters(model: Any, filters: Any) -> dict:
    if filters in (None, '', []):
        return {}
    if not isinstance(filters, dict):
        raise AnalyticsError(ae.INVALID_FIELD, 'filters 必须是对象')

    runtime_params = set(getattr(model, 'runtime_params', []) or [])
    search_columns = list(getattr(model, 'search_columns', []) or [])
    allowed = set(model.dimensions) | {'version_id'} | runtime_params
    if search_columns:
        allowed.add('search')
    unknown = [k for k in filters if k not in allowed]
    if unknown:
        raise AnalyticsError(
            ae.INVALID_FIELD,
            '存在未声明的筛选字段',
            details={'unknown_filters': unknown, 'allowed': sorted(allowed)},
        )

    normalized = dict(filters)
    for key, value in filters.items():
        if key in runtime_params:
            if key == 'as_of':
                if not isinstance(value, str) or not _DATE_RE.match(value):
                    raise AnalyticsError(ae.INVALID_FIELD, 'as_of 必须是 YYYY-MM-DD')
            continue
        if key == 'search':
            if not isinstance(value, str) or not value.strip():
                raise AnalyticsError(ae.INVALID_FIELD, 'search 必须是非空字符串')
            if len(value) > _MAX_SEARCH_LENGTH:
                raise AnalyticsError(
                    ae.INVALID_FIELD, 'search 过长',
                    details={'max': _MAX_SEARCH_LENGTH},
                )
            normalized[key] = value.strip()
            continue
        if key == 'version_id':
            if not isinstance(value, _SCALAR_TYPES) or value is None:
                raise AnalyticsError(ae.INVALID_FIELD, 'version_id 过滤值非法')
            continue
        dim = model.dimensions.get(key)
        declared_ops = list(getattr(dim, 'filter_ops', None) or ['eq'])
        _validate_filter_value(key, value, declared_ops)
    return normalized


def normalize_limit(limit: Any, default: int = ae.DEFAULT_LIMIT,
                    maximum: int = ae.MAX_LIMIT) -> int:
    if limit in (None, '', 0):
        return default
    try:
        value = int(limit)
    except (TypeError, ValueError):
        raise AnalyticsError(ae.INVALID_LIMIT, 'limit 必须是整数') from None
    if value < 1:
        raise AnalyticsError(ae.INVALID_LIMIT, 'limit 必须大于 0')
    if value > maximum:
        raise AnalyticsError(
            ae.INVALID_LIMIT,
            f'limit 不得超过 {maximum}',
            details={'requested': value, 'max': maximum},
        )
    return value