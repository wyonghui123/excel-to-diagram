# -*- coding: utf-8 -*-
"""BO 通用 CRUD / 批量 / 版本路由（T13 拆分）。"""

from meta.api.bo.blueprints import bo_bp
from meta.api.bo.common import *  # noqa: F401,F403
from meta.api.bo.helpers import *  # noqa: F401,F403
from meta.core.computed_field_query import ComputationNotSupportedError

@bo_bp.before_request
def _reject_skip_generic_api_objects():
    """[G7 2026-11-02] 平台机制对象（skip_generic_api=True）不开放通用 BO API。

    路径形如 /api/v2/bo/<object_type>；仅对已注册且声明了该开关的对象返回 404。
    （/api/v2/bo/architecture/... 等非对象路径 registry 查不到，直接放行。）

    [P3 2026-11-10] 新增 `generic_api_mode: read_only`：GET 放行，写操作 404。
    只读档位不放宽读权限：read_only 对象还要过对象级功能权限
    （canonical `<object_type>:read` 或 yaml authorization 声明）。
    """
    parts = (request.path or '').split('/')
    if len(parts) >= 5 and parts[1] == 'api' and parts[2] == 'v2' and parts[3] == 'bo':
        obj = registry.get(parts[4])
        if obj is not None:
            mode = generic_api_mode_of(obj)
            # [K8 2026-11-20] BO Action 是 read_only 对象唯一合法写面
            # （/bo/<type>/<id>/actions/<action>），不随通用 CRUD 档位一起关闭。
            if mode == 'read_only' and len(parts) >= 8 and parts[6] == 'actions':
                return None
            if not generic_api_allows(mode, request.method):
                return error_response(
                    f'对象 {parts[4]} 未开放通用 BO API',
                    error_code=('GENERIC_API_READ_ONLY' if mode == 'read_only'
                                else 'GENERIC_API_DISABLED'),
                    status=404,
                )
            if mode == 'read_only':
                denied = check_generic_read_permission(parts[4])
                if denied is not None:
                    return error_response(
                        f'无权读取对象 {parts[4]}（需要权限 {denied.required}）',
                        error_code='GENERIC_API_FORBIDDEN',
                        status=403,
                    )
    return None


@bo_bp.errorhandler(ComputationNotSupportedError)
def handle_computation_not_supported(e: ComputationNotSupportedError):
    """计算字段不被支持 → 422 + 明确错误码, 不再 silent fallback

    [决策5] 422 Unprocessable Entity 语义最准:
    请求格式正确, 但服务器无法处理 (computation.type 配错了对象类型)
    """
    logger.warning(
        f"[bo_api] ComputationNotSupported: comp_type={e.comp_type} "
        f"object_type={e.object_type} scope={e.scope}"
    )
    return error_response(
        str(e),
        error_code='COMPUTATION_NOT_SUPPORTED',
        status=422,
        details={
            'comp_type': e.comp_type,
            'object_type': e.object_type,
            'scope': e.scope,
        },
    )


@bo_bp.route('/<object_type>', methods=['POST'])
@login_required
@declare_permission('crud_create')
def create_bo(object_type):
    logger.info(f"[bo_api] create_bo START: object_type={object_type}")
    bo = _get_bo()
    data = request.get_json(silent=True) or {}
    try:
        data = _apply_create_defaults(object_type, data)
        # value_help 校验放在取号之前：校验失败不消耗订单号
        errors = _validate_value_helps(object_type, data)
        if errors:
            return error_response(
                '值校验失败: ' + '; '.join(errors),
                error_code='VALUE_HELP_VALIDATION_FAILED',
                status=400,
                errors=[{'message': msg} for msg in errors],
            )
        data = _allocate_document_no(object_type, data)
        result = bo.create(object_type, data)
        logger.info(f"[bo_api] result: success={result.success}, message={result.message}")
        status_code = 201 if result.success else (result.status_code or 400)

        if result.success and result.data and result.data.get('id'):
            try:
                from meta.services.data_permission_generator import DataPermissionGenerator
                from meta.api.user_api import get_current_user
                from meta.core.models import registry
                meta_obj = registry.get(object_type)
                if meta_obj:
                    user = get_current_user()
                    if user and user.get('user_id'):
                        ds = _get_data_source()
                        gen = DataPermissionGenerator(ds)
                        count = gen.generate_on_create(
                            meta_obj,
                            result.data['id'],
                            user['user_id']
                        )
                        if count > 0:
                            logger.info(f"[bo_api] auto_granted {count} data_permissions for user={user['user_id']} on {object_type}:{result.data['id']}")
            except Exception as e:
                logger.warning(f"[bo_api] auto_grant failed (non-fatal): {e}")

        if result.success:
            return ok(result.data, message=result.message), status_code
        return error_response(result.message, status=status_code, errors=result.errors,
                              messages=_messages_from_errors(result.errors))
    except (NumberSequenceError, DocumentNumberError) as e:
        logger.warning(f"[bo_api] allocate order_no failed: {e}")
        meta_object = registry.get(object_type)
        label = getattr(meta_object, 'name', None) or '单据'
        return error_response(f'{label}取号失败：{e}', status=400)
    except Exception as e:
        import traceback
        logger.error(f"[bo_api] create error: {e}\n{traceback.format_exc()}")
        return error_response(str(e), status=500)


@bo_bp.route('/<object_type>/<int:obj_id>', methods=['GET'])
@login_required
def read_bo(object_type, obj_id):
    # [FIX 2026-06-12] audit_log 是只读对象 (persistent: false), BO framework 拒绝读 (404).
    # v2 BO 接口必须跟 v1 /audit/logs/{id} 对齐, 否则前端拿不到 extra_data_parsed.deleted_data.
    # 这里直接走 v1 端点拿到完整数据 + 注入中文 label.
    if object_type == 'audit_log':
        return _read_audit_log_via_v1(obj_id)

    # [FIX v1.1.10 2026-06-15] 单条 get 应用 dim scope (跟 list 一致)
    # 原 bug: DataPermissionInterceptor 派生的 query_conditions 是 list 用的,
    #         单条 crud_read 走 `WHERE id = ?` 直接查, 拦截器条件不生效
    #         → TEST333 能 GET 任意 BO 单条 (含域外), 拿到完整 description / change_history
    #         → 安全漏洞 (绕过 dim scope)
    # 修复: read_bo API 层加 dim scope 校验, 不在范围内 → 404 (不暴露存在性)
    # 注意: 关系 list 接口"上下文读取" (target_bo_name 等元数据) 走的是关系接口自
    #       己 SQL, 不走 BO 单条 get, 不受此限制 (符合 SAP 风格字段级授权)
    _deny = _check_single_bo_in_dim_scope(object_type, obj_id)
    if _deny:
        return error_response('对象不存在或无访问权限', status=404)

    bo = _get_bo()
    result = bo.read(object_type, obj_id)
    if result.success:
        _attach_change_history(result.data, object_type, obj_id)
        # [P2 2026-10-29] 读面脱敏：restricted / secret 字段直出前替换
        data = mask_record(object_type, result.data)
        if object_type == 'shipment':
            data = _attach_shipment_inventory_mode(data)
        # [K10a 2026-11-20] 详情动作可用性：权限/条件/领域状态统一在后端判定
        _attach_available_actions(data, object_type)
        # [K10e 2026-11-20] 通用阶段步进：对象 YAML 声明后注入 stage_info
        _attach_stage_info(data, object_type)
        # [§23.8 改造 2] 声明式汇总：detail 注入只读 __computed
        _attach_computed(object_type, [data])
        return ok(data)
    return error_response(result.message, status=404)


@bo_bp.route('/<object_type>/<path:obj_id>', methods=['GET'])
@login_required
def read_bo_by_string_id(object_type, obj_id):
    """支持字符串ID的读取路由"""
    # [FIX 2026-06-12] audit_log 走 v1 路径
    if object_type == 'audit_log':
        return _read_audit_log_via_v1(obj_id)

    bo = _get_bo()
    result = bo.read(object_type, obj_id)
    if result.success:
        _attach_change_history(result.data, object_type, obj_id)
        # [P2 2026-10-29] 读面脱敏（与 read_bo 同口径）
        data = mask_record(object_type, result.data)
        return ok(data)
    return error_response(result.message, status=404)


@bo_bp.route('/<object_type>/<int:obj_id>/revisions/<int:revision_no>', methods=['GET'])
@login_required
@declare_permission('crud_read')
def get_bo_revision(object_type, obj_id, revision_no):
    """[S7.3 2026-11-06] 单个版本快照 + 字段级差异（只读，不提供编辑/删除）。"""
    ds = _get_data_source()
    row = revision_service._find_revision(ds, object_type, obj_id, revision_no)
    if not row:
        return error_response('版本不存在', error_code='REVISION_NOT_FOUND', status=404)
    snapshot = row.get('snapshot')
    try:
        snapshot = json.loads(snapshot) if isinstance(snapshot, str) else snapshot
    except (TypeError, ValueError):
        pass
    changes = ds.find(revision_service.CHANGES_TABLE, {'revision_id': row.get('id')}) or []
    return ok({
        'revision_no': row.get('revision_no'),
        'created_at': row.get('created_at'),
        'created_by': row.get('created_by'),
        'reason_code': row.get('reason_code'),
        'snapshot': snapshot,
        'changes': changes,
    })


@bo_bp.route('/<object_type>', methods=['GET'])
@login_required
def query_bo(object_type):
    bo = _get_bo()
    request_filters = dict(request.args)
    spec = parse_query_spec(request.args)
    page, page_size, offset, ordering = spec.page, spec.page_size, spec.offset, spec.ordering

    # 移除分页和排序参数，只保留过滤参数
    clean_filters = {k: v for k, v in request_filters.items()
                     if k not in ('page', 'page_size', 'pageSize', 'ordering', '_limit', '_offset', '_order_by')}

    # [FIX 2026-06-10] relationship 对象对 category_label / category_type 排序需要
    # 内联子查询计算层级 scope, 因为 DB 中这 2 列大多为 NULL (enrichment 发生在 SQL 后).
    # 这里直接走 special_routes_api 同款 SQL, 绕过 crud_query 静默忽略未知列的问题.
    scope_order_sql = None
    scope_order_is_desc = False
    if object_type == 'relationship' and ordering:
        bare = ordering.lstrip('-')
        if bare in ('category_label', 'category_type'):
            from meta.api.special_routes_api import _build_relationship_scope_sort_sql
            from meta.core.virtual_field_transform import load_scope_rules_from_ref
            rules = load_scope_rules_from_ref('hierarchies.hierarchy_scopes')
            logger.info(f"[query_bo] relationship sorting: ordering={ordering}, bare={bare}, rules_count={len(rules) if rules else 0}")
            if rules:
                scope_order_sql = _build_relationship_scope_sort_sql(rules, bare)
                scope_order_is_desc = ordering.startswith('-')
                logger.info(f"[query_bo] scope_order_sql={scope_order_sql[:200]}..., is_desc={scope_order_is_desc}")
                return _query_relationship_with_scope(
                    page=page, page_size=page_size, offset=offset,
                    clean_filters=clean_filters,
                    scope_sql=scope_order_sql, is_desc=scope_order_is_desc,
                )
            else:
                logger.warning(f"[query_bo] rules is empty, falling back to crud_query (virtual field sorting may not work)")

    # 构建查询参数，只传递过滤参数
    query_params = clean_filters.copy()
    if ordering:
        query_params['_order_by'] = ordering
    query_params['_limit'] = page_size
    query_params['_offset'] = offset

    logger.info(f"[query_bo] object_type={object_type}, page={page}, page_size={page_size}, ordering={ordering}, offset={offset}")
    logger.info(f"[query_bo] query_params={query_params}")

    # 直接使用crud_query action
    result = bo.execute(object_type, 'crud_query', query_params)

    if not result.success:
        logger.warning("[query_bo] query failed: object_type=%s msg=%s errors=%s",
                       object_type, result.message, result.errors)

    logger.info(f"[query_bo] result.success={result.success}, result.data type={type(result.data)}, len={len(result.data) if hasattr(result.data, '__len__') else 'N/A'}")

    # 转换数据格式以匹配前端期望
    if result.success:
        raw_data = result.data

        # 从 ActionResult 获取 total
        total = getattr(result, 'total', None)
        if total is None:
            # 如果 result.total 不存在，使用 len(raw_data)
            total = len(raw_data) if isinstance(raw_data, list) else 0

        # 获取 filters 数组（从 view-config 中获取）
        filters = []
        try:
            config = view_config_service.get_or_build_view_config(object_type, None)
            if config and hasattr(config, 'list') and config.list:
                filters = config.list.filters if hasattr(config.list, 'filters') else []
        except Exception as e:
            logger.warning(f"[query_bo] Failed to get filters from view-config: {e}")

        # 检查是否是数组格式（来自 _do_list）
        if isinstance(raw_data, list):
            computation_service.compute_by_semantics(object_type, raw_data)
            # [FIX 2026-06-12] audit_log 通用 enrich: 解析 extra_data 为 extra_data_parsed,
            # 注入 object_type_label / field_name_label / parent_object_type_label.
            # 让所有用 v2 BO /audit_log 列表的页面 (系统管理-审计日志管理, 全局搜索等)
            # 都能直接展示"删除对象完整明细" JSON + 中英文标签, 跟 v1 /audit/logs 接口对齐.
            if object_type == 'audit_log':
                _enrich_audit_log_items(raw_data)
            # [P2 2026-10-29] 列表读脱敏（与单条读同口径）
            raw_data = mask_records(object_type, raw_data)
            # [B3 2026-11-17] 行级动作可用性内联（纯新增键，失败不影响列表）
            _attach_inline_actions(object_type, raw_data)
            # [K10e 2026-11-20] 超期/挂起行标记（纯新增键）
            _attach_list_markers(object_type, raw_data)
            # [B2 §5.3 ①] UI 计算列（入职进度等）注入列表行
            _apply_list_computed_columns(object_type, raw_data)
            # [§23.8 改造 2] 声明式汇总：list 注入只读 __computed
            _attach_computed(object_type, raw_data)
            # 返回 { items: [], total: 20, filters: [] } 格式
            return ok({
                'items': raw_data,
                'total': total,
                'page': page,
                'page_size': page_size,
                'filters': filters
            }, message=result.message)
        else:
            # 已经是正确格式
            if object_type == 'audit_log' and isinstance(result.data, dict) and isinstance(result.data.get('items'), list):
                _enrich_audit_log_items(result.data['items'])
            if isinstance(result.data, dict) and isinstance(result.data.get('items'), list):
                # [P2 2026-10-29] 列表读脱敏（与单条读同口径）
                result.data['items'] = mask_records(object_type, result.data['items'])
                # [B3 2026-11-17] 行级动作可用性内联（纯新增键，失败不影响列表）
                _attach_inline_actions(object_type, result.data['items'])
                # [K10e 2026-11-20] 超期/挂起行标记（纯新增键）
                _attach_list_markers(object_type, result.data['items'])
                # [B2 §5.3 ①] UI 计算列（入职进度等）注入列表行
                _apply_list_computed_columns(object_type, result.data['items'])
                # [§23.8 改造 2] 声明式汇总：list 注入只读 __computed
                _attach_computed(object_type, result.data['items'])
            return ok(result.data, message=result.message)
    else:
        logger.error(f"[query_bo] Error: {result.message}")
        status_code = result.status_code or 400
        return error_response(result.message, status=status_code)


@bo_bp.route('/<object_type>/deep', methods=['POST'])
@login_required
@declare_permission('crud_create')
def deep_insert_bo(object_type):
    bo = _get_bo()
    data = request.get_json(silent=True) or {}
    try:
        result = bo.deep_insert(object_type, data)
        if result.success:
            return ok(result.data, message=result.message), 201
        return error_response(result.message, status=(result.status_code or 400), errors=result.errors)
    except Exception as e:
        logger.error(f"[bo_api] deep_insert error: {e}")
        return error_response(str(e), status=500)


@bo_bp.route('/<object_type>/<int:obj_id>', methods=['PUT'])
@login_required
@declare_permission('crud_update')
def update_bo(object_type, obj_id):
    bo = _get_bo()
    payload = request.get_json(silent=True) or {}
    data = _reapply_declared_defaults(object_type, obj_id, payload)
    if data is None:
        # 未声明 defaults 的对象回退时要用原始 payload，
        # 否则 data 保持 None 会让后续值校验/写库直接 500。
        data = payload
    errors = _validate_value_helps(object_type, data, mode='update')
    if errors:
        return error_response(
            '值校验失败: ' + '; '.join(errors),
            error_code='VALUE_HELP_VALIDATION_FAILED',
            status=400,
            errors=[{'message': msg} for msg in errors],
        )
    result = bo.update(object_type, obj_id, data)
    if result.success:
        return ok(result.data, message=result.message)
    return error_response(result.message, code=result.code,
                          status=(result.status_code or 400), errors=result.errors,
                          messages=_messages_from_errors(result.errors))


@bo_bp.route('/<object_type>/<path:obj_id>', methods=['PUT'])
@login_required
@declare_permission('crud_update')
def update_bo_by_string_id(object_type, obj_id):
    bo = _get_bo()
    payload = request.get_json(silent=True) or {}
    data = _reapply_declared_defaults(object_type, obj_id, payload)
    if data is None:
        # 未声明 defaults 的对象回退时要用原始 payload，
        # 否则 data 保持 None 会让后续值校验/写库直接 500。
        data = payload
    errors = _validate_value_helps(object_type, data, mode='update')
    if errors:
        return error_response(
            '值校验失败: ' + '; '.join(errors),
            error_code='VALUE_HELP_VALIDATION_FAILED',
            status=400,
            errors=[{'message': msg} for msg in errors],
        )
    result = bo.update(object_type, obj_id, data)
    if result.success:
        return ok(result.data, message=result.message)
    return error_response(result.message, code=result.code,
                          status=(result.status_code or 400), errors=result.errors,
                          messages=_messages_from_errors(result.errors))


@bo_bp.route('/<object_type>/<int:obj_id>', methods=['DELETE'])
@login_required
@declare_permission('crud_delete')
def delete_bo(object_type, obj_id):
    bo = _get_bo()
    result = bo.delete(object_type, obj_id)
    if result.success:
        return ok_message(result.message)
    if hasattr(result, 'error') and result.error == 'NOT_FOUND':
        return error_response(result.message, status=404, errors=result.errors)
    if '不存在' in result.message or 'NOT_FOUND' in result.message:
        return error_response(result.message, status=404, errors=result.errors)
    return error_response(result.message, status=(result.status_code or 400), errors=result.errors)


@bo_bp.route('/<object_type>/<path:obj_id>', methods=['DELETE'])
@login_required
@declare_permission('crud_delete')
def delete_bo_by_string_id(object_type, obj_id):
    bo = _get_bo()
    result = bo.delete(object_type, obj_id)
    if result.success:
        return ok_message(result.message)
    if hasattr(result, 'error') and result.error == 'NOT_FOUND':
        return error_response(result.message, status=404, errors=result.errors)
    if '不存在' in result.message or 'NOT_FOUND' in result.message:
        return error_response(result.message, status=404, errors=result.errors)
    return error_response(result.message, status=(result.status_code or 400), errors=result.errors)


@bo_bp.route('/<object_type>/batch-delete', methods=['POST'])
@login_required
@declare_permission('crud_delete')
def batch_delete_bo(object_type):
    """批量删除记录"""
    from meta.services.manage_service import ManageService
    
    body = request.get_json(silent=True) or {}
    ids = body.get('ids', [])
    force = body.get('force', False)
    
    if not ids:
        return error_response('请提供要删除的记录ID', status=400)
    
    try:
        bo = _get_bo()
        manage_service = ManageService(bo._ds())  # [§6.5.3 改动 3]
        
        # 设置审计用户
        current_user = getattr(g, 'current_user', None) or {}
        user_id = current_user.get('user_id') or request.headers.get('X-User-Id')
        user_name = current_user.get('display_name') or current_user.get('username') or request.headers.get('X-User-Name', '')
        user_ip = request.headers.get('X-Forwarded-For', request.remote_addr) or ''
        user_ua = request.headers.get('User-Agent', '')
        manage_service.set_audit_user(user_id, user_name, user_ip, user_ua)
        
        result = manage_service.batch_delete(object_type, ids, force)

        return json_response({
            'success': result.failed_count == 0,
            'success_count': result.success_count,
            'failed_count': result.failed_count,
            'results': [r.to_dict() if hasattr(r, 'to_dict') else {'success': r.success, 'data': r.data, 'message': r.message, 'error': r.error} for r in result.results],
            'errors': result.errors,
        }, 200 if result.failed_count == 0 else 207)
    except Exception as e:
        import traceback
        logger.error(f"[bo_api] batch-delete error: {e}\n{traceback.format_exc()}")
        return error_response(str(e), status=500)


@bo_bp.route('/<object_type>/list', methods=['POST'])
@login_required
@declare_permission('crud_read')
def v2_list_records_post(object_type):
    """POST 列表查询 (URL 过长场景) — 委托给 v1 manage_api"""
    return _v1_handlers()['list_records_post'](object_type)


@bo_bp.route('/<object_type>/batch-create', methods=['POST'])
@login_required
@declare_permission('crud_create')
def v2_batch_create(object_type):
    """批量创建 — 委托给 v1 manage_api"""
    return _v1_handlers()['batch_create'](object_type)


@bo_bp.route('/<object_type>/batch-update', methods=['POST'])
@login_required
@declare_permission('crud_update')
def v2_batch_update(object_type):
    """批量更新 — 委托给 v1 manage_api"""
    return _v1_handlers()['batch_update'](object_type)


@bo_bp.route('/<object_type>/<int:obj_id>/recover', methods=['POST'])
@login_required
@declare_permission('crud_update')
def v2_recover_from_log(object_type, obj_id):
    """从 audit_log 恢复已删除 — 委托给 v1 manage_api"""
    return _v1_handlers()['recover_from_log'](object_type, obj_id)


@bo_bp.route('/<object_type>/deleted', methods=['GET'])
@login_required
def v2_list_deleted_objects(object_type):
    """查询已删除对象 — 委托给 v1 manage_api"""
    return _v1_handlers()['list_deleted_objects'](object_type)


@bo_bp.route('/<object_type>/<int:obj_id>/revisions', methods=['GET'])
@login_required
def v2_list_object_revisions(object_type, obj_id):
    """文档版本列表（IF-001，spec §8）

    契约：200 → {'success': True, 'data': [{revision_no, created_at,
    created_by, reason_code, change_set_id, summary}]}
    对象未启用版本管理 → 404 REVISION_NOT_ENABLED
    """
    policy = _revision_policy(object_type)
    if policy is None or not getattr(policy, 'enabled', False):
        return _revision_not_enabled()

    rows = revision_service.list_revisions(
        _get_data_source(), object_type, obj_id)
    return ok(rows)


@bo_bp.route('/<object_type>/<int:obj_id>/revisions/<int:rev_a>/diff/<int:rev_b>',
             methods=['GET'])
@login_required
def v2_object_revision_diff(object_type, obj_id, rev_a, rev_b):
    """两个版本的结构化差异（IF-002，spec §8）

    契约：200 → {'success': True, 'data': {'header': [...], 'lines': [...]}}
    任一版本不存在 → 404 REVISION_NOT_FOUND；a == b → 空差异
    """
    policy = _revision_policy(object_type)
    if policy is None or not getattr(policy, 'enabled', False):
        return _revision_not_enabled()

    try:
        data = revision_service.diff(
            _get_data_source(), object_type, obj_id, rev_a, rev_b)
    except RevisionError as e:
        return error_response(e.message, error_code=e.code, status=404)
    return ok(data)

