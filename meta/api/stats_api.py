# -*- coding: utf-8 -*-
"""分析查询 API。

安全约定（spec-analytics-view-bo-ui-2026-11-30 §6 / §14）:
- 所有路由必须登录（``@login_required``），聚合缓存管理仅管理员；
- 所有分析路由统一走 ``analytics_guard.resolve_analytics_access``，
  不允许在各路由内自行拼权限/租户判断；
- 错误统一 ``ANALYTICS_*`` 码表，SQL 失败不再吞成空数组。
"""

from flask import Blueprint, jsonify, request, g
from meta.api._response_contract import error_response, ok
from meta.api.analytics_guard import (
    normalize_limit,
    resolve_analytics_access,
    validate_dimensions,
    validate_filters,
    validate_measures,
)
from meta.core import analytics_errors as ae
from meta.core.analytics_errors import AnalyticsError
from meta.core.datasource import get_data_source
from meta.core.permission_gate import is_admin_user
from meta.services.auth_middleware import get_current_user, login_required
import json
from datetime import datetime, timedelta
from meta.core.db_path import get_meta_db_path
from meta.core.tenant_sql_guard import tenant_condition

stats_bp = Blueprint('stats', __name__, url_prefix='/api/v1')

_data_source = None
_analytical_engine = None
_aggregate_manager = None


def _get_data_source():
    global _data_source
    if _data_source is None:
        import os
        db_path = get_meta_db_path()
        _data_source = get_data_source("sqlite", database=db_path)
    return _data_source


def _get_analytical_engine():
    global _analytical_engine
    if _analytical_engine is None:
        from meta.core.analytical_engine import AnalyticalEngine
        _analytical_engine = AnalyticalEngine(_get_data_source())
    return _analytical_engine


def _get_aggregate_manager():
    global _aggregate_manager
    if _aggregate_manager is None:
        from meta.core.aggregate_manager import AggregateManager
        _aggregate_manager = AggregateManager(_get_data_source())
        _aggregate_manager.register_all()
    return _aggregate_manager


def _trace_id() -> str:
    try:
        from meta.services.trace_service import get_trace_id

        trace_id = get_trace_id()
    except Exception:  # noqa: BLE001 - 无请求上下文时回退
        trace_id = None
    return trace_id or getattr(g, 'trace_id', '') or ''


def _analytics_error(e: AnalyticsError):
    return error_response(
        e.message,
        error_code=e.code,
        status=e.status,
        details=e.details,
    )


def _require_admin():
    """缓存管理类接口只允许管理员；非管理员返回 None 表示已拒绝。"""
    if is_admin_user(get_current_user() or {}):
        return None
    return error_response(
        '仅管理员可操作聚合缓存',
        error_code=ae.NO_PERMISSION,
        status=403,
    )


def _safe_count(ds, table, where_clause='', params=None):
    try:
        sql = f"SELECT COUNT(*) FROM {table}"
        if where_clause:
            sql += f" WHERE {where_clause}"
        cursor = ds.execute(sql, params or [])
        return cursor.fetchone()[0]
    except Exception:
        return 0


def _stats_table(entity: str) -> str:
    """统计表名走层级 / 元模型 SSOT；未声明时回退复数化。"""
    from meta.core.hierarchy_loader import get_table_map
    from meta.core.metadata_resolver import MetadataResolver
    table = (get_table_map().get(entity)
             or MetadataResolver.get_table_name(entity))
    if table:
        return table
    if entity.endswith('y') and entity[-2] not in 'aeiou':
        return entity[:-1] + 'ies'
    return entity if entity.endswith('s') else entity + 's'


def _compute_trend(ds, table, date_field='created_at'):
    week_start = (datetime.utcnow() - timedelta(days=7)).strftime('%Y-%m-%d')
    month_start = (datetime.utcnow() - timedelta(days=30)).strftime('%Y-%m-%d')
    try:
        cursor = ds.execute(
            f"SELECT COUNT(*) FROM {table} WHERE {date_field} >= ?", [week_start]
        )
        week_count = cursor.fetchone()[0]
    except Exception:
        week_count = 0
    try:
        cursor = ds.execute(
            f"SELECT COUNT(*) FROM {table} WHERE {date_field} >= ?", [month_start]
        )
        month_count = cursor.fetchone()[0]
    except Exception:
        month_count = 0
    return {'week': week_count, 'month': month_count}


def _get_user_domain_scopes(ds, user):
    if not user or '*' in (user.permissions if hasattr(user, 'permissions') else []):
        return None
    roles = getattr(user, 'roles', []) or []
    if 'admin' in roles:
        return None
    try:
        user_id = getattr(user, 'user_id', None)
        if user_id is None:
            return None
        gr_clause, gr_params = tenant_condition(
            'org_permission_sets', ds, column_prefix='gr.')
        ugm_clause, ugm_params = tenant_condition(
            'org_members', ds, column_prefix='ugm.')
        extra = ''
        if gr_clause:
            extra += ' AND ' + gr_clause
        if ugm_clause:
            extra += ' AND ' + ugm_clause
        cursor = ds.execute(
            """SELECT rds.dimension_values
               FROM permission_set_dimension_scopes rds
               JOIN org_permission_sets gr ON rds.permission_set_id = gr.permission_set_id
               JOIN org_members ugm ON gr.org_id = ugm.org_id
               WHERE ugm.user_id = ? AND rds.dimension_code = 'domain'""" + extra,
            [user_id] + gr_params + ugm_params
        )
        all_domain_ids = set()
        for row in cursor.fetchall():
            try:
                vals = json.loads(row[0]) if isinstance(row[0], str) else row[0]
                all_domain_ids.update(vals if isinstance(vals, list) else [])
            except (json.JSONDecodeError, TypeError):
                pass
        if not all_domain_ids:
            return None
        cursor = ds.execute(
            f"SELECT name FROM domains WHERE id IN ({','.join(['?'] * len(all_domain_ids))})",
            list(all_domain_ids)
        )
        labels = [row[0] for row in cursor.fetchall()]
        return {
            'domain_ids': list(all_domain_ids),
            'labels': labels
        }
    except Exception:
        return None


def _compute_scoped_stats(ds, domain_ids):
    try:
        placeholders = ','.join(['?'] * len(domain_ids))
        params = list(domain_ids)

        scoped_domains = _safe_count(
            ds, _stats_table('domain'),
            f'id IN ({placeholders})', params
        )

        scoped_bo = _safe_count(
            ds, f'{_stats_table("business_object")} bo',
            f"""bo.service_module_id IN (
                SELECT sm.id FROM {_stats_table("service_module")} sm
                JOIN {_stats_table("sub_domain")} sd ON sm.sub_domain_id = sd.id
                WHERE sd.domain_id IN ({placeholders})
            )""", params
        )

        scoped_rel = _safe_count(
            ds, f'{_stats_table("relationship")} r',
            f"""r.source_business_object_id IN (
                SELECT bo.id FROM {_stats_table("business_object")} bo
                JOIN {_stats_table("service_module")} sm ON bo.service_module_id = sm.id
                JOIN {_stats_table("sub_domain")} sd ON sm.sub_domain_id = sd.id
                WHERE sd.domain_id IN ({placeholders})
            )""", params
        )

        return {
            'domains': scoped_domains,
            'business_objects': scoped_bo,
            'relationships': scoped_rel
        }
    except Exception:
        return None


@stats_bp.route('/stats/overview', methods=['GET'])
@login_required
def get_stats_overview():
    try:
        ds = _get_data_source()

        result = {
            'products': _safe_count(ds, _stats_table('product')),
            'versions': _safe_count(ds, _stats_table('version')),
            'domains': _safe_count(ds, _stats_table('domain')),
            'business_objects': _safe_count(ds, _stats_table('business_object')),
            'relationships': _safe_count(ds, _stats_table('relationship')),
        }

        trends = {
            'products': _compute_trend(ds, _stats_table('product')),
            'versions': _compute_trend(ds, _stats_table('version')),
            'domains': _compute_trend(ds, _stats_table('domain')),
            'business_objects': _compute_trend(ds, _stats_table('business_object')),
            'relationships': _compute_trend(ds, _stats_table('relationship')),
        }

        user = get_current_user()
        domain_scopes = _get_user_domain_scopes(ds, user) if user else None
        scoped = None
        if domain_scopes and domain_scopes.get('domain_ids'):
            scoped_stats = _compute_scoped_stats(ds, domain_scopes['domain_ids'])
            if scoped_stats:
                scoped = {
                    'domains': scoped_stats['domains'],
                    'business_objects': scoped_stats['business_objects'],
                    'relationships': scoped_stats['relationships'],
                    'dimension_labels': domain_scopes.get('labels', [])
                }

        return jsonify({
            'success': True,
            'data': result,
            'trends': trends,
            'scoped': scoped
        })
    except Exception as e:
        return error_response(str(e), status=500)


@stats_bp.route('/stats/aggregates', methods=['GET'])
@login_required
def list_aggregates():
    try:
        manager = _get_aggregate_manager()

        return jsonify({
            'success': True,
            'data': manager.get_registered_aggregates()
        })

    except Exception as e:
        return error_response(str(e), status=500)


@stats_bp.route('/stats/aggregates/<aggregate_id>/query', methods=['POST'])
@login_required
def query_aggregate(aggregate_id):
    try:
        manager = _get_aggregate_manager()

        body = request.get_json() or {}

        results = manager.query(
            aggregate_id,
            filters=body.get('filters'),
            order_by=body.get('order_by'),
            limit=body.get('limit')
        )

        return jsonify({
            'success': True,
            'data': results,
            'meta': {
                'aggregate_id': aggregate_id,
                'row_count': len(results),
                'freshness': manager.get_freshness(aggregate_id),
            }
        })

    except Exception as e:
        return error_response(str(e), status=500)


@stats_bp.route('/stats/aggregates/<aggregate_id>/refresh', methods=['POST'])
@login_required
def refresh_aggregate(aggregate_id):
    denied = _require_admin()
    if denied is not None:
        return denied
    try:
        manager = _get_aggregate_manager()

        row_count = manager.refresh(aggregate_id, force=True)

        return ok({
            'aggregate_id': aggregate_id,
            'row_count': row_count,
            'freshness': manager.get_freshness(aggregate_id),
        })

    except Exception as e:
        return error_response(str(e), status=500)


@stats_bp.route('/stats/aggregates/freshness', methods=['GET'])
@login_required
def get_all_freshness():
    try:
        manager = _get_aggregate_manager()

        return jsonify({
            'success': True,
            'data': manager.get_all_freshness()
        })

    except Exception as e:
        return error_response(str(e), status=500)


@stats_bp.route('/stats/olap/<object_type>', methods=['POST'])
@login_required
def execute_olap_query(object_type):
    try:
        ds = _get_data_source()
        _, tenant_id = resolve_analytics_access(object_type, 'crud_read', ds)

        engine = _get_analytical_engine()
        model = engine.get_analytical_model(object_type)
        if not model or not model.enabled:
            raise AnalyticsError(ae.NO_MODEL, f'对象类型 {object_type} 未启用分析模型')

        body = request.get_json() or {}
        dimensions = validate_dimensions(model, body.get('dimensions'))
        measures = validate_measures(model, body.get('measures'))
        filters = validate_filters(model, body.get('filters'))
        order_by = body.get('order_by') or []
        limit = normalize_limit(body.get('limit'))
        use_cache = body.get('use_cache', True)

        result = engine.execute_olap_query(
            object_type, dimensions, measures, filters or None, order_by, limit,
            use_cache=use_cache, tenant_id=tenant_id, include_meta=True,
        )

        return jsonify({
            'success': True,
            'data': result['data'],
            'meta': {
                'object_type': object_type,
                'dimensions': dimensions,
                'measures': measures,
                'row_count': len(result['data']),
                'truncated': result['truncated'],
                'limit': result['limit'],
                'elapsed_ms': result['elapsed_ms'],
                'trace_id': _trace_id(),
            }
        })

    except AnalyticsError as e:
        return _analytics_error(e)
    except Exception as e:
        return error_response(str(e), error_code=ae.QUERY_FAILED, status=500)


@stats_bp.route('/stats/olap/<object_type>/drill-down', methods=['POST'])
@login_required
def drill_down_query(object_type):
    try:
        ds = _get_data_source()
        _, tenant_id = resolve_analytics_access(object_type, 'crud_read', ds)

        engine = _get_analytical_engine()
        model = engine.get_analytical_model(object_type)
        if not model or not model.enabled:
            raise AnalyticsError(ae.NO_MODEL, f'对象类型 {object_type} 未启用分析模型')

        body = request.get_json() or {}
        current_dimensions = validate_dimensions(model, body.get('current_dimensions'))
        drill_dimension = body.get('drill_dimension', '')
        if not drill_dimension:
            raise AnalyticsError(ae.INVALID_FIELD, '需要指定下钻维度')
        if drill_dimension not in model.dimensions:
            raise AnalyticsError(
                ae.INVALID_FIELD, '下钻维度未在模型中声明',
                details={'drill_dimension': drill_dimension},
            )
        measures = validate_measures(model, body.get('measures'))
        filters = validate_filters(model, body.get('filters'))

        result = engine.drill_down(
            object_type, current_dimensions, drill_dimension, measures,
            filters or None, tenant_id=tenant_id, include_meta=True,
        )

        nav = engine.get_hierarchy_navigation(
            object_type, current_dimensions + [drill_dimension]
        )

        return jsonify({
            'success': True,
            'data': result['data'],
            'meta': {
                'object_type': object_type,
                'dimensions': current_dimensions + [drill_dimension],
                'measures': measures,
                'drill_dimension': drill_dimension,
                'row_count': len(result['data']),
                'truncated': result['truncated'],
                'limit': result['limit'],
                'elapsed_ms': result['elapsed_ms'],
                'trace_id': _trace_id(),
                'navigation': {
                    'drill_down_options': nav.drill_down_options,
                    'roll_up_options': nav.roll_up_options,
                    'hierarchy_path': nav.hierarchy_path,
                },
            }
        })

    except AnalyticsError as e:
        return _analytics_error(e)
    except Exception as e:
        return error_response(str(e), error_code=ae.QUERY_FAILED, status=500)


@stats_bp.route('/stats/olap/<object_type>/roll-up', methods=['POST'])
@login_required
def roll_up_query(object_type):
    try:
        ds = _get_data_source()
        _, tenant_id = resolve_analytics_access(object_type, 'crud_read', ds)

        engine = _get_analytical_engine()
        model = engine.get_analytical_model(object_type)
        if not model or not model.enabled:
            raise AnalyticsError(ae.NO_MODEL, f'对象类型 {object_type} 未启用分析模型')

        body = request.get_json() or {}
        current_dimensions = validate_dimensions(model, body.get('current_dimensions'))
        # 空数组 = 上卷到合计（spec §6.2），不再要求必须指定维度
        roll_to_dimensions = validate_dimensions(model, body.get('roll_to_dimensions'))
        measures = validate_measures(model, body.get('measures'))
        filters = validate_filters(model, body.get('filters'))

        result = engine.roll_up(
            object_type, current_dimensions, roll_to_dimensions, measures,
            filters or None, tenant_id=tenant_id, include_meta=True,
        )

        nav = engine.get_hierarchy_navigation(object_type, roll_to_dimensions)

        return jsonify({
            'success': True,
            'data': result['data'],
            'meta': {
                'object_type': object_type,
                'dimensions': roll_to_dimensions,
                'measures': measures,
                'row_count': len(result['data']),
                'truncated': result['truncated'],
                'limit': result['limit'],
                'elapsed_ms': result['elapsed_ms'],
                'trace_id': _trace_id(),
                'navigation': {
                    'drill_down_options': nav.drill_down_options,
                    'roll_up_options': nav.roll_up_options,
                    'hierarchy_path': nav.hierarchy_path,
                },
            }
        })

    except AnalyticsError as e:
        return _analytics_error(e)
    except Exception as e:
        return error_response(str(e), error_code=ae.QUERY_FAILED, status=500)


@stats_bp.route('/stats/model/<object_type>', methods=['GET'])
@login_required
def get_analytical_model_info(object_type):
    try:
        ds = _get_data_source()
        resolve_analytics_access(object_type, 'crud_read', ds)

        engine = _get_analytical_engine()
        model = engine.get_analytical_model(object_type)
        if not model or not model.enabled:
            raise AnalyticsError(ae.NO_MODEL, f'对象类型 {object_type} 未启用分析模型')

        return ok(engine.get_analytical_summary(object_type))

    except AnalyticsError as e:
        return _analytics_error(e)
    except Exception as e:
        return error_response(str(e), status=500)


@stats_bp.route('/stats/model/<object_type>/navigation', methods=['POST'])
@login_required
def get_hierarchy_navigation(object_type):
    try:
        ds = _get_data_source()
        resolve_analytics_access(object_type, 'crud_read', ds)

        engine = _get_analytical_engine()
        model = engine.get_analytical_model(object_type)
        if not model or not model.enabled:
            raise AnalyticsError(ae.NO_MODEL, f'对象类型 {object_type} 未启用分析模型')

        body = request.get_json() or {}
        current_dimensions = validate_dimensions(model, body.get('current_dimensions'))

        nav = engine.get_hierarchy_navigation(object_type, current_dimensions)

        return ok({
            'object_type': nav.object_type,
            'current_dimensions': nav.current_dimensions,
            'drill_down_options': nav.drill_down_options,
            'roll_up_options': nav.roll_up_options,
            'hierarchy_path': nav.hierarchy_path,
        })

    except AnalyticsError as e:
        return _analytics_error(e)
    except Exception as e:
        return error_response(str(e), status=500)


@stats_bp.route('/stats/model/<object_type>/dimensions/<dimension_id>/members', methods=['GET'])
@login_required
def get_dimension_members(object_type, dimension_id):
    try:
        ds = _get_data_source()
        _, tenant_id = resolve_analytics_access(object_type, 'crud_read', ds)

        engine = _get_analytical_engine()
        model = engine.get_analytical_model(object_type)
        if not model or not model.enabled:
            raise AnalyticsError(ae.NO_MODEL, f'对象类型 {object_type} 未启用分析模型')
        if dimension_id not in model.dimensions:
            raise AnalyticsError(
                ae.INVALID_FIELD, '维度未在模型中声明',
                details={'dimension_id': dimension_id},
            )

        filters = {}
        for key, value in request.args.items():
            if key.startswith('filter_'):
                filter_key = key[7:]
                try:
                    filters[filter_key] = int(value)
                except (ValueError, TypeError):
                    filters[filter_key] = value
        filters = validate_filters(model, filters)

        search = request.args.get('search')
        limit = normalize_limit(request.args.get('limit'), default=100, maximum=500)

        members = engine.get_dimension_members(
            object_type, dimension_id,
            filters=filters or None,
            search=search,
            limit=limit,
            tenant_id=tenant_id,
        )

        return jsonify({
            'success': True,
            'data': [
                {
                    'value': m.value,
                    'display_name': m.display_name,
                    'count': m.count,
                }
                for m in members
            ],
            'meta': {
                'object_type': object_type,
                'dimension_id': dimension_id,
                'member_count': len(members),
            }
        })

    except AnalyticsError as e:
        return _analytics_error(e)
    except Exception as e:
        return error_response(str(e), status=500)


@stats_bp.route('/stats/cache', methods=['GET'])
@login_required
def get_cache_stats():
    denied = _require_admin()
    if denied is not None:
        return denied
    try:
        engine = _get_analytical_engine()

        return ok(engine.get_cache_stats())

    except Exception as e:
        return error_response(str(e), status=500)


@stats_bp.route('/stats/cache/invalidate', methods=['POST'])
@login_required
def invalidate_cache():
    denied = _require_admin()
    if denied is not None:
        return denied
    try:
        engine = _get_analytical_engine()

        body = request.get_json() or {}
        object_type = body.get('object_type', '')

        engine.invalidate_cache(object_type)

        return ok({
            'invalidated': object_type or 'all',
            'cache_stats': engine.get_cache_stats(),
        })

    except Exception as e:
        return error_response(str(e), status=500)