# -*- coding: utf-8 -*-
"""bo_api 内部业务辅助函数（T13 拆分）。"""

from meta.api.bo.common import *  # noqa: F401,F403
from meta.core.tenant_sql_guard import tenant_condition

def _attach_change_history(record: dict, object_type: str, obj_id) -> None:
    """[FIX 2026-06-09] 为 v2 BO 读取响应附加 change_history (含子对象/关联操作)

    与 v1 manage_api.get_record 行为一致, 使用 include_children=True 以包含:
    - 子对象 (parent_object_type=object_type) 的 CRUD 日志
    - ASSOCIATE/DISSOCIATE/ASSIGN/REVOKE 关联操作日志
    """
    if not record:
        return
    try:
        from meta.services.audit_service import AuditService
        # [§6.5.3 P0] 变更历史来自 audit_logs —— 恒从平台库读（应用库无审计表）
        from meta.core.datasource import resolve_audit_data_source
        audit_service = AuditService(resolve_audit_data_source(_get_data_source()))
        record['change_history'] = audit_service.get_object_history(
            object_type, obj_id, include_children=True
        )
    except Exception as e:
        logger.debug(f"[bo_api] change_history attach failed for {object_type}/{obj_id}: {e}")
        record['change_history'] = []


def _attach_available_actions(data, object_type):
    """为详情记录注入 ``available_actions``（失败不影响详情返回）。"""
    if not isinstance(data, dict):
        return
    meta_obj = registry.get(object_type)
    if meta_obj is None:
        return
    user = _get_current_user_safe()
    user_id = (user.get('user_id') or user.get('id')) if isinstance(user, dict) else None
    try:
        from meta.services.ui_action_availability import describe_available_actions
        data['available_actions'] = describe_available_actions(
            meta_obj,
            data,
            data_source=_get_data_source(),
            permission_checker=_eval_permission_checker(user_id),
            condition_evaluator=_eval_condition_evaluator(),
        )
    except Exception as exc:  # noqa: BLE001 - 可用性失败不阻断详情
        logger.warning('[bo_api] available_actions 注入失败 %s/%s: %s',
                       object_type, data.get('id'), exc)


def _attach_stage_info(data, object_type):
    """为声明了 stage_indicator 的对象注入 ``stage_info``（失败不影响详情）。"""
    if not isinstance(data, dict):
        return
    meta_obj = registry.get(object_type)
    if meta_obj is None:
        return
    try:
        from meta.services.stage_indicator_service import describe_stages
        stage_info = describe_stages(_get_data_source(), meta_obj, data)
        if stage_info:
            data['stage_info'] = stage_info
    except Exception as exc:  # noqa: BLE001 - 阶段配置失败不阻断详情
        logger.warning('[bo_api] stage_info 注入失败 %s/%s: %s',
                       object_type, data.get('id'), exc)


def _detail_tab_config(meta_obj, attr):
    """读取 detail.tabs 里的通用读模型配置（tasks_config / relation_config）。"""
    detail = getattr(getattr(meta_obj, 'ui_view_config', None), 'detail', None)
    for tab in getattr(detail, 'tabs', None) or []:
        config = getattr(tab, attr, None)
        if config:
            return config
    return {}


def _relation_config(meta_obj):
    """关系分区配置：detail.tabs 声明 + detail.related_cases 反向声明合并。"""
    config = dict(_detail_tab_config(meta_obj, 'relation_config') or {})
    detail = getattr(getattr(meta_obj, 'ui_view_config', None), 'detail', None)
    related = getattr(detail, 'related_cases', None)
    if isinstance(related, dict):
        extra = related.get('relation_config')
        if isinstance(extra, dict):
            config.update(extra)
    return config


def _activity_actor_id(user: dict) -> str:
    return str((user or {}).get('user_id') or (user or {}).get('id') or '')


def _activity_visibility_rejected(value) -> bool:
    """首期 customer 可见性只在 API 层拒绝，core 保留列与校验。"""
    return str(value or '').strip() == 'customer'


def _activity_object_denied(object_type: str, obj_id: int) -> bool:
    """留言/活动读写的对象可见性守卫：对象类型不存在或 dim scope 拒绝。"""
    if registry.get(object_type) is None:
        return True
    return bool(_check_single_bo_in_dim_scope(object_type, obj_id))


def _attach_shipment_inventory_mode(data):
    """退货交货读面补 `inventory_mode`：posted=已入库 / deferred=在途待收货。

    判定依据是库存事实（inventory_transactions 是否存在 `shipment:{id}:return` 事件），
    而不是配置开关——开关可能在单据生命周期内被切换。
    """
    if not isinstance(data, dict) or data.get('id') is None:
        return data
    shipment_id = data['id']
    try:
        ds = _get_data_source()
        o_clause, o_params = tenant_condition(
            'sales_orders', ds, column_prefix='o.')
        o_extra = (' AND ' + o_clause) if o_clause else ''
        category_rows = ds.query(
            'SELECT COALESCE(NULLIF(t.document_category, \'\'), '
            '       ot.document_category, \'\') AS category '
            'FROM shipments s '
            'LEFT JOIN type_definitions t ON t.id = s.document_type_id '
            'LEFT JOIN sales_orders o ON o.id = s.order_id'
            + o_extra + ' '
            'LEFT JOIN type_definitions ot ON ot.id = o.document_type_id '
            'WHERE s.id = ?', [shipment_id] + o_params)
        category = str((category_rows[0] or {}).get('category') or '').lower() \
            if category_rows else ''
        if category != 'return':
            return data
        posted_rows = ds.query(
            'SELECT 1 AS posted FROM inventory_transactions '
            'WHERE source_event_key = ? LIMIT 1',
            ['shipment:%s:return' % shipment_id])
    except Exception:  # noqa: BLE001 - 旧库/未装库存模块时不给该字段
        return data
    data = dict(data)
    data['inventory_mode'] = 'posted' if posted_rows else 'deferred'
    return data


def _check_single_bo_in_dim_scope(object_type: str, obj_id: int):
    """[V1.1.10 2026-06-15] 单条 BO get 应用 dim scope 校验

    语义: 调用 DimensionScopeEngine.derive_data_conditions(permission_set_id) 派生当前 object_type 的 cond_expr,
          检查 obj_id 是否在派生范围内. 不在 → 返回 True (deny).

    [FIX 2026-06-17] owner 例外: 用户对自己 owner 的资源始终可见 (跟 _do_list 路径一致)
      - 拿 obj_id 对应 record 的 owner_id, 等于 user.id → allow
      - 这与 DataPermissionInterceptor._add_owner_exception 行为一致
      - 修复: TEST333 创建 product 493 (owner=TEST333) 后能直接看 detail
              之前 dim scope 派生条件不含 owner, TEST333 不是 product 派生范围 → 404

    例: TEST333 + 5970 读域外 BO 316:
      - 5970 dim scope: domain=[703] → 派生 BO cond: `id IN (chain 派生 → 8 个 BO)`
      - 316 不在 8 个内 → deny → 404

    Returns:
        True = 应拒绝, False = 允许
    """
    try:
        from flask import g
        user = getattr(g, 'current_user', None) or _get_current_user_safe()
        if not user:
            return False  # 无 user 上下文, 让其他拦截器处理
        # admin 跳过
        from meta.services.auth_middleware import is_admin
        if is_admin(user):
            return False
        # audit_log 等元数据对象不受 dim scope 限制
        if object_type in ('audit_log',):
            return False

        user_id = user.get('id') or user.get('user_id')
        ds = _get_data_source()

        # [FIX 2026-06-17] owner 例外: 用户对 owner=自己 的资源始终可见
        # 优先级最高, 先检查 (避免不必要的 dim scope 派生)
        meta_obj = registry.get(object_type)
        if meta_obj is not None and user_id:
            try:
                # 检查 BO 是否有 owner_id 字段
                has_owner_id = any(
                    getattr(f, 'id', getattr(f, 'name', '')) == 'owner_id'
                    for f in (getattr(meta_obj, 'fields', None) or [])
                )
                if has_owner_id:
                    table = meta_obj.table_name
                    owner_row = ds.execute(
                        f"SELECT 1 FROM {table} WHERE id = ? AND owner_id = ? LIMIT 1",
                        [obj_id, user_id]
                    ).fetchone()
                    if owner_row:
                        logger.info(
                            f'[_check_single_bo_in_dim_scope] ALLOW via owner_exception '
                            f'object_type={object_type} obj_id={obj_id} user={user_id}'
                        )
                        return False  # owner 例外放行
            except Exception as e:
                logger.debug(f'[_check_single_bo_in_dim_scope] owner check failed: {e}')

        # 拿 user 的所有 permission_set_id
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
            """SELECT DISTINCT gr.permission_set_id
               FROM org_permission_sets gr
               JOIN org_members ugm ON gr.org_id = ugm.org_id
               WHERE ugm.user_id = ?""" + extra,
            [user_id] + gr_params + ugm_params
        )
        role_ids = [row[0] for row in cursor.fetchall()]
        if not role_ids:
            return False

        # 多 role 任一允许 → 放行 (OR 语义)
        from meta.services.dimension_scope_engine import DimensionScopeEngine
        engine = DimensionScopeEngine(ds)
        for permission_set_id in role_ids:
            data_conds = engine.derive_data_conditions(permission_set_id)
            cond_expr = data_conds.get(object_type)
            if not cond_expr:
                continue  # 该 role 无 dim scope 派生
            # 用 cond_expr 跑单条 id 校验
            # 把 cond_expr 的 "id IN (...)" 改为 "id = ?", 或者直接在子查询里加 WHERE id=?
            # 简化: 用一个独立 SQL — 派生 "id" 字段 chain, 把 obj_id 加进去
            # 解析 cond_expr, 找 chain 的 leaf
            if not meta_obj:
                continue
            table = meta_obj.table_name
            sql = f"SELECT 1 FROM {table} WHERE id = ? AND ({cond_expr}) LIMIT 1"
            row = ds.execute(sql, [obj_id]).fetchone()
            if row:
                return False  # 在 dim scope 内 → 允许
        # 所有 role 都没匹配 → deny
        logger.info(
            f'[_check_single_bo_in_dim_scope] DENY object_type={object_type} obj_id={obj_id} '
            f'user={user.get("id")} roles={role_ids}'
        )
        return True
    except Exception as e:
        logger.warning(f'[_check_single_bo_in_dim_scope] check failed, ALLOW (fail-open): {e}')
        return False  # 校验失败 → 放行 (避免误杀)


def _read_audit_log_via_v1(obj_id):
    """[FIX 2026-06-12] audit_log 单条: 走 v1 /audit/logs/{id} (已有 extra_data_parsed)
    再 enrich 中英文 label, 跟 v2 BO 列表接口行为一致.
    """
    try:
        from meta.api.audit_api import _extract_deleted_data
        ds = _get_data_source()
        # [FIX 2026-07-19] 补齐 parent_object_type / parent_object_id 列,
        # 否则 parent_object_type_label 永远不会被注入.
        audit_sql, audit_params = apply_tenant_scope(
            f"""
            SELECT id, object_type, object_id, action, field_name, old_value, new_value,
                   user_id, user_name, ip_address, user_agent, created_at, trace_id,
                   transaction_id, status, retry_count, error_message, agent_id,
                   agent_session_id, tool_call_id, agent_reasoning, extra_data,
                   parent_object_type, parent_object_id
            FROM {_AUDIT_LOGS_TABLE} WHERE id = ?
        """, [obj_id], _AUDIT_LOGS_TABLE, data_source=ds)
        cursor = ds.execute(audit_sql, audit_params)
        row = cursor.fetchone()
        if not row:
            return error_response('审计日志不存在', status=404)
        columns = [d[0] for d in cursor.description]
        log = dict(zip(columns, row))
        for k, v in list(log.items()):
            if v is None:
                log[k] = ''
        log['extra_data_parsed'] = _extract_deleted_data(log.pop('extra_data', '') or '')

        # 注入中文 label (跟 list 端点对齐)
        try:
            from meta.api.audit_api import OBJECT_TYPE_LABELS, FIELD_NAME_LABELS
            ot = log.get('object_type', '') or ''
            fn = log.get('field_name', '') or ''
            pot = log.get('parent_object_type', '') or ''
            if ot:
                log['object_type_label'] = OBJECT_TYPE_LABELS.get(ot, ot)
            if fn:
                log['field_name_label'] = FIELD_NAME_LABELS.get(fn, fn)
            if pot:
                log['parent_object_type_label'] = OBJECT_TYPE_LABELS.get(pot, pot)
        except Exception:
            pass
        return ok(log)
    except Exception as e:
        import traceback
        traceback.print_exc()
        return error_response(str(e), status=500)


def _attach_inline_actions(object_type, items):
    """[B3 2026-11-17] 列表响应内联行级动作可用性（失败不影响列表返回）。

    无登录上下文 / 对象未注册 / 未声明行级动作 → 不写字段，前端回退 evaluate。
    """
    try:
        user = _get_current_user_safe()
        if not isinstance(user, dict):
            return
        user_id = user.get('user_id') or user.get('id')
        if user_id is None:
            return
        meta_obj = registry.get(object_type)
        if meta_obj is None or not items:
            return
        from meta.services.row_action_availability import attach_available_actions
        attach_available_actions(
            meta_obj, items,
            object_type=object_type,
            permission_checker=_eval_permission_checker(user_id),
            condition_evaluator=_eval_condition_evaluator(),
            data_source=_get_data_source(),
        )
    except Exception as exc:  # noqa: BLE001 - 内联失败不得改变列表结果
        logger.warning('[bo_api] 行级动作内联失败（不影响列表）: %s', exc)


def _attach_list_markers(object_type, items):
    """[K10e 2026-11-20] 列表行标记（超期/挂起）内联；失败不影响列表。"""
    if not items:
        return
    meta_obj = registry.get(object_type)
    if meta_obj is None:
        return
    try:
        from meta.services.row_markers_service import attach_markers
        attach_markers(_get_data_source(), object_type, items, meta_obj)
    except Exception as exc:  # noqa: BLE001
        logger.warning('[bo_api] 列表行标记注入失败（不影响列表）: %s', exc)


def _apply_list_computed_columns(object_type, items):
    """[B2 §5.3 ① 2026-12-14] 列表行注入 UI 计算列（与导出/排序同口径）。

    取数口径统一走 ``computation_service.collect_computed_columns``：只对
    ``ui_view_config.list.columns`` 里声明了 ``computed: true`` + ``computation``
    的列做批量计算（count_children 等为 1 条 GROUP BY SQL，非 N+1）。
    无声明 → 零查询；计算失败 → 只告警，不改变列表返回。
    """
    if not items:
        return
    meta_obj = registry.get(object_type)
    if meta_obj is None:
        return
    try:
        from meta.services.computation_service import computation_service
        columns = computation_service.collect_computed_columns(meta_obj)
        if not columns:
            return
        computation_service.compute_batch(
            _get_data_source(), object_type, items, columns)
    except Exception as exc:  # noqa: BLE001 - 计算列失败不得影响列表
        logger.warning('[bo_api] 列表计算列注入失败（不影响列表）: %s', exc)


def _attach_computed(object_type, rows):
    """[§23.8 改造 2] 声明式计算字段：list/detail 自动注入只读 `__computed`。

    覆盖「父 + 单明细 + 单列 + 单表 AND 谓词」（§23.10/§23.13）；多跳 / 列不在
    明细上不注入，由服务层保持原有手写逻辑（零回归）。
    """
    meta_obj = registry.get(object_type)
    if meta_obj is None or not getattr(meta_obj, 'computed', None):
        return
    from meta.core.computed_fields import (
        ComputedSourceUnresolved,
        apply_computed_with_sources,
        is_auto_eligible,
        resolve_computed_sources,
    )
    try:
        resolved = [item for item in resolve_computed_sources(meta_obj)
                    if is_auto_eligible(item)]
    except ComputedSourceUnresolved as exc:
        logger.warning('[bo_api] computed 声明不可解析，跳过 %s: %s', object_type, exc)
        return
    if not resolved:
        return
    ds = _get_data_source()

    for row in rows:
        if not isinstance(row, dict) or row.get('id') is None:
            continue
        parent_id = row['id']

        def fetch_rows(source, filters=()):
            from meta.core.computed_fields import filter_sql
            from meta.core.meta_repository import MetaRepository
            where, params = filter_sql(filters)
            columns = [str(source.source_field)] if source.source_field else []
            for item in filters:
                if item.field not in columns:
                    columns.append(item.field)
            condition = '{0} = ?'.format(source.source_field)
            if where:
                condition += ' AND ' + where
            repo = MetaRepository(ds, source.object)
            return repo.query(condition, [_parent_id] + params,
                              columns=', '.join(columns) or '*')

        try:
            row['__computed'] = apply_computed_with_sources(
                meta_obj, resolved, fetch_rows)
        except Exception as exc:  # noqa: BLE001 - 展示字段失败不阻断读
            logger.warning('[bo_api] computed 注入失败 %s/%s: %s',
                           object_type, parent_id, exc)


# [SPR-08 T-S14-01] relationship 过滤白名单数据化
# 简易白名单过滤 (前端用 crud_query 行为对齐: 多值字段用 __in, 逗号分隔)
# 注: relation_code 不在这里, 因为它跟 relation_code__in 互斥 (优先级 __in > 精确)
# [CHANGED 2026-06-13] 移除 version_code - relationships 表无此列, 使用 version_id 过滤
_RELATIONSHIP_SIMPLE_EQ_FIELDS = ('version_id', 'product_code')


_RELATIONSHIP_IN_FIELD_KEYS = ('category_types__in', 'category_type__in', 'category_types', 'category_type')  # 复用同一 SQL 字段 category_type


# [FIX 2026-06-15] 增加 relation_type IN 支持
# 过滤面板的"关系类型"选的是 relation_type 枚举值 (GENERATES/UPDATES/TRIGGERS/REFERENCES),
# 这些值会通过 relation_type__in 传到这里. 旧版本只支持 relation_code (历史字段) 导致查询返回空.
_RELATIONSHIP_IN_FIELD_KEYS_FOR_TYPE = ('relation_type__in', 'relation_types__in', 'relation_type', 'relation_types')


def _build_relationship_filter_clause(clean_filters: dict) -> tuple:
    """[SPR-08 T-S14-01] 构建 relationship 表 WHERE 子句, 严格走白名单防 SQL 注入.

    支持:
    - 简单 EQ: version_id / product_code / version_code
    - relation_code 精确 / __in 多值 (互斥, __in 优先)
    - relation_type__in / relation_types__in 多值 IN (来自过滤面板"关系类型"选择)
    - category_type(s) 多值 IN (category_types__in / category_type__in / 简写都支持)

    Returns:
        (where_clause, params): where_clause 至少 '1=1' (无任何条件时)
    """
    conditions = []
    bind_params = []

    for field in _RELATIONSHIP_SIMPLE_EQ_FIELDS:
        if field in clean_filters:
            conditions.append(f'{field} = ?')
            bind_params.append(clean_filters[field])

    # relation_code 精确 / __in 互斥 (__in 优先, 与原 if/elif 行为对齐)
    if 'relation_code__in' in clean_filters:
        codes = [c.strip() for c in str(clean_filters['relation_code__in']).split(',') if c.strip()]
        if codes:
            placeholders = ','.join('?' for _ in codes)
            conditions.append(f'relation_code IN ({placeholders})')
            bind_params.extend(codes)
    elif 'relation_code' in clean_filters:
        conditions.append('relation_code = ?')
        bind_params.append(clean_filters['relation_code'])

    # [FIX 2026-06-15] relation_type / relation_types 多值 IN
    # 过滤面板"关系类型"下选的是 relation_type 枚举值, 走这个分支
    for key in _RELATIONSHIP_IN_FIELD_KEYS_FOR_TYPE:
        if key in clean_filters and clean_filters[key]:
            rts = [c.strip() for c in str(clean_filters[key]).split(',') if c.strip()]
            if rts:
                placeholders = ','.join('?' for _ in rts)
                conditions.append(f'relation_type IN ({placeholders})')
                bind_params.extend(rts)
            break  # 只取第一个非空的 key

    # category_type(s) 多值 IN (取第一个非空 key)
    for key in _RELATIONSHIP_IN_FIELD_KEYS:
        if key in clean_filters and clean_filters[key]:
            cts = [c.strip() for c in str(clean_filters[key]).split(',') if c.strip()]
            if cts:
                placeholders = ','.join('?' for _ in cts)
                conditions.append(f'category_type IN ({placeholders})')
                bind_params.extend(cts)
            break  # 只取第一个非空的 key

    where_clause = ' AND '.join(conditions) if conditions else '1=1'
    return where_clause, bind_params


def _query_relationship_with_scope(page, page_size, offset, clean_filters, scope_sql, is_desc):
    """[FIX 2026-06-10] relationship + scope 排序专用查询路径.

    DB 中 category_label / category_type 列大多为 NULL, 排序必须用 CASE WHEN 内联子查询
    计算层级 scope. 直接走 data_source.execute, 复用 special_routes_api 的 scope SQL.

    过滤白名单见 _RELATIONSHIP_SIMPLE_EQ_FIELDS / _RELATIONSHIP_IN_FIELD_KEYS.
    """
    ds = _get_data_source()

    # [SPR-08 T-S14-01] WHERE 子句委托给白名单 helper
    where_clause, bind_params = _build_relationship_filter_clause(clean_filters)

    # count
    count_sql = f"SELECT COUNT(*) FROM relationships WHERE {where_clause}"
    total_cursor = ds.execute(count_sql, tuple(bind_params))
    total = total_cursor.fetchone()[0]

    # data
    direction = 'DESC' if is_desc else 'ASC'
    logger.info(f"[_query_relationship_with_scope] is_desc={is_desc}, direction={direction}")
    # 注意: scope_sql 使用了别名 r (r.source_bo_id, r.target_bo_id 等)
    # 因此 FROM 子句必须使用相同的别名
    data_sql = f"""
        SELECT r.* FROM relationships r
        WHERE {where_clause}
        ORDER BY ({scope_sql}) {direction}, r.id ASC
        LIMIT ? OFFSET ?
    """
    data_params = list(bind_params) + [page_size, offset]
    logger.info(f"[_query_relationship_with_scope] data_sql ORDER BY: ({scope_sql}) {direction}")
    cursor = ds.execute(data_sql, tuple(data_params))
    columns_desc = [desc[0] for desc in cursor.description]
    raw_data = [dict(zip(columns_desc, row)) for row in cursor.fetchall()]

    # [FIX 2026-06-11] 必须在 compute_by_semantics 前显式填充 source/target hierarchy ids,
    # 否则 compute_scope 把所有关系 fallback 为 '同服务模块' (因为 source_domain_id 全是 None),
    # 用户看到所有行 category_label 都是 '同服务模块', 误以为排序乱序.
    # SQL 排序实际是对的 (id=29 sort_key=1, id=2-28 sort_key=3, id=1-27 sort_key=4),
    # 但前端展示因 category_label 都是 '同服务模块' 而显得毫无变化.
    from meta.services.query.computed_utils import ensure_hierarchy_ids_for_relationships
    ensure_hierarchy_ids_for_relationships(ds, raw_data)
    computation_service.compute_by_semantics('relationship', raw_data)

    # 获取 filters 数组
    filters = []
    try:
        config = view_config_service.get_or_build_view_config('relationship', None)
        if config and hasattr(config, 'list') and config.list:
            filters = config.list.filters if hasattr(config.list, 'filters') else []
    except Exception as e:
        logger.warning(f"[_query_relationship_with_scope] Failed to get filters: {e}")

    return ok({
        'items': raw_data,
        'total': total,
        'page': page,
        'page_size': page_size,
        'filters': filters
    })


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# [FIX GAP-008 2026-06-07] v2 端点补齐 — 8 个原仅 v1 存在的端点迁移到 v2
# v1 端点 (manage_api) 已被 sunset_at=2026-06-05, v2 路径未实现 → 测试报 500
# 解决: 在 v2 重新注册 8 个路由, 委托给 v1 handler (共享业务逻辑)
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

# 延迟导入避免循环依赖
def _v1_handlers():
    """延迟导入 v1 handler 函数 (避免 manage_api 导入 bo_api 形成循环)"""
    from meta.api.manage_api import (
        list_records_post as _list_records_post,
        batch_create as _batch_create,
        batch_update as _batch_update,
        list_actions as _list_actions,
        recover_from_log as _recover_from_log,
        list_deleted_objects as _list_deleted_objects,
        get_state_history as _get_state_history,
        get_stage_metrics as _get_stage_metrics,
    )
    return {
        'list_records_post': _list_records_post,
        'batch_create': _batch_create,
        'batch_update': _batch_update,
        'list_actions': _list_actions,
        'recover_from_log': _recover_from_log,
        'list_deleted_objects': _list_deleted_objects,
        'get_state_history': _get_state_history,
        'get_stage_metrics': _get_stage_metrics,
    }


def _revision_policy(object_type):
    """取对象级版本策略；未知名对象 / 未配置策略返回 None"""
    meta_obj = registry.get(object_type)
    if meta_obj is None:
        return None
    return getattr(meta_obj, 'revision_policy', None)


def _revision_not_enabled():
    return error_response('对象未启用版本管理', error_code='REVISION_NOT_ENABLED', status=404)


def _with_command_endpoint(object_type, obj_id, transition_info, rule_id):
    """工单状态迁移 → 专用命令接口（相对 /api/v1，唯一拼接点）。"""
    command = (WORK_ORDER_COMMANDS.get(rule_id)
               if object_type == 'work_order' else None)
    if command:
        transition_info['commandEndpoint'] = (
            '/work-orders/%s%s' % (obj_id, command['endpoint']))
    return transition_info


def _make_json_safe(obj):
    if isinstance(obj, dict):
        return {k: _make_json_safe(v) for k, v in obj.items()}
    elif isinstance(obj, list):
        return [_make_json_safe(item) for item in obj]
    elif isinstance(obj, (str, int, float, bool)) or obj is None:
        return obj
    elif hasattr(obj, '__dict__'):
        return _make_json_safe(obj.__dict__)
    else:
        return str(obj)


def _load_scope_rules():
    """加载 scope_rules 配置"""
    try:
        from meta.core.virtual_field_transform import load_scope_rules_from_ref
        rules = load_scope_rules_from_ref()
        if rules:
            return [
                {
                    'id': r.get('id'),
                    'name': r.get('name'),
                    'description': r.get('description', ''),
                    'rule': r.get('rule', ''),
                    'color': r.get('color', '#999999')
                }
                for r in rules
            ]
    except Exception as e:
        logger.warning(f"[bo_api] Failed to load scope_rules: {e}")
    return None


def _load_annotation_categories():
    """加载备注分类配置"""
    try:
        ds = _get_data_source()
        cursor = ds.execute(
            "SELECT code, name, name_en FROM enum_values WHERE enum_type_id = 'annotation_category' AND is_active = 1 ORDER BY sort_order"
        )
        rows = cursor.fetchall()
        return [
            {'code': r[0], 'name': r[1], 'name_en': r[2] if len(r) > 2 else r[1]}
            for r in rows
        ]
    except Exception as e:
        logger.warning(f"[bo_api] Failed to load annotation categories: {e}")
    return None


def _to_json_dict(obj) -> dict:
    if isinstance(obj, dict):
        return dict(obj)
    if hasattr(obj, '__dict__'):
        result = {}
        for k, v in obj.__dict__.items():
            if hasattr(v, '__dict__') and not isinstance(v, (str, int, float, bool, list, dict)):
                result[k] = str(v)
            elif isinstance(v, (list, dict, str, int, float, bool)) or v is None:
                result[k] = v
            else:
                result[k] = str(v)
        return result
    return {'value': str(obj)}


def _infer_target_type(src_type: str, association_name: str) -> str:
    from meta.core.metadata_resolver import MetadataResolver
    return MetadataResolver.get_association_target(src_type, association_name)


def _get_permission_set_service():
    """[P13-T4] 获取 PermissionSetService 实例"""
    from meta.services.permission_set_service import PermissionSetService
    from meta.core.bo_framework import bo_framework
    return PermissionSetService(bo_framework._data_source)


__all__ = [n for n in dir() if not n.startswith("__")]
