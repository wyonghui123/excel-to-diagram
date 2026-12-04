# -*- coding: utf-8 -*-
"""BO 关联关系与 related-tasks 路由（T13 拆分）。"""

from meta.api.bo.blueprints import bo_bp
from meta.api.bo.common import *  # noqa: F401,F403
from meta.api.bo.helpers import *  # noqa: F401,F403

@bo_bp.route('/<object_type>/<int:obj_id>/related-tasks', methods=['GET'])
@login_required
def read_related_tasks(object_type, obj_id):
    """对象相关任务（抬头 + 声明的子对象），平台通用读模型。"""
    meta_obj = registry.get(object_type)
    if meta_obj is None:
        return error_response(f'Object type not found: {object_type}', status=404)
    deny = _check_single_bo_in_dim_scope(object_type, obj_id)
    if deny:
        return error_response('对象不存在或无访问权限', status=404)

    from meta.services.related_tasks_service import list_related_tasks
    try:
        data = list_related_tasks(
            _get_data_source(), object_type, obj_id,
            config=_detail_tab_config(meta_obj, 'tasks_config'),
            task_type=request.args.get('type', ''),
            status=request.args.get('status', ''),
            page=request.args.get('page', 1),
            page_size=request.args.get('page_size', 0),
        )
    except ValueError as exc:
        return error_response(str(exc), status=400)
    return ok(data)


@bo_bp.route('/<object_type>/<int:obj_id>/relations', methods=['GET'])
@login_required
def read_object_relations(object_type, obj_id):
    """对象关系分区（来源/关联/执行/父子/挂起），平台通用读模型。"""
    meta_obj = registry.get(object_type)
    if meta_obj is None:
        return error_response(f'Object type not found: {object_type}', status=404)
    deny = _check_single_bo_in_dim_scope(object_type, obj_id)
    if deny:
        return error_response('对象不存在或无访问权限', status=404)

    bo = _get_bo()
    result = bo.read(object_type, obj_id)
    if not result.success:
        return error_response(result.message, status=404)

    from meta.services.object_relations_service import build_relation_groups
    groups = build_relation_groups(
        _get_data_source(), object_type, result.data,
        config=_relation_config(meta_obj))
    return ok({'groups': groups, 'total': sum(len(g['items']) for g in groups)})


# ── Association ──

@bo_bp.route('/<object_type>/<int:obj_id>/associations/<association_name>', methods=['POST'])
@login_required
@declare_permission('crud_update')
def associate_bo(object_type, obj_id, association_name):
    bo = _get_bo()
    data = request.get_json(silent=True) or {}
    target_id = data.get('target_id') or data.get('tgt_id')
    target_type = data.get('target_type') or data.get('tgt_type')
    metadata = data.get('metadata', {})

    if not target_id:
        return error_response('目标 ID 不能为空', status=400)

    if not target_type:
        target_type = _infer_target_type(object_type, association_name)

    result = bo.associate(
        src_type=object_type,
        src_id=obj_id,
        tgt_type=target_type,
        tgt_id=target_id,
        association_name=association_name,
        metadata=metadata,
    )

    if result.success:
        return ok_message(result.message)
    return error_response(result.message, status=(result.status_code or 400))


@bo_bp.route('/<object_type>/<int:obj_id>/associations/<association_name>', methods=['DELETE'])
@login_required
@declare_permission('crud_update')
def dissociate_bo(object_type, obj_id, association_name):
    bo = _get_bo()
    target_id = request.args.get('target_id')
    target_type = request.args.get('target_type')

    if not target_id:
        data = request.get_json(silent=True) or {}
        target_id = data.get('target_id') or data.get('tgt_id')
        target_type = target_type or data.get('target_type') or data.get('tgt_type')

    if not target_id:
        return error_response('target_id is required (via query param or JSON body)', status=400)

    if not target_type:
        target_type = _infer_target_type(object_type, association_name)

    result = bo.dissociate(
        src_type=object_type,
        src_id=obj_id,
        tgt_type=target_type,
        tgt_id=int(target_id),
        association_name=association_name,
    )

    if result.success:
        return ok_message(result.message)
    return error_response(result.message, status=(result.status_code or 400))


@bo_bp.route('/<object_type>/<int:obj_id>/associations/<association_name>', methods=['GET'])
@login_required
def query_associations_bo(object_type, obj_id, association_name):
    bo = _get_bo()
    spec = parse_query_spec(request.args, default_page_size=50)
    page, page_size = spec.page, spec.page_size

    filters, ordering, search = _extract_assoc_query_params(request.args)

    result = bo.query_associations(
        src_type=object_type,
        src_id=obj_id,
        association_name=association_name,
        page=page,
        page_size=page_size,
        search=search,
        filters=filters,
        ordering=ordering,
        kind=request.args.get('kind'),  # [R-MM-01 §3.3] 关联语义过滤，缺省不过滤
    )

    if result.success:
        return ok(result.data)
    logger.error(f"[bo_api] query_associations failed: type={object_type}, id={obj_id}, assoc={association_name}, message={result.message}")
    return error_response(result.message, status=(result.status_code or 400))


# ── Association v2 ($associations 路由) ──

@bo_bp.route('/<object_type>/<int:obj_id>/$associations/<association_name>', methods=['GET'])
@login_required
def query_associations_v2(object_type, obj_id, association_name):
    """查询关联列表 - v2 API"""
    bo = _get_bo()
    spec = parse_query_spec(request.args, default_page_size=50)
    page, page_size = spec.page, spec.page_size

    filters, ordering, search = _extract_assoc_query_params(request.args)

    result = bo.query_associations(
        src_type=object_type,
        src_id=obj_id,
        association_name=association_name,
        page=page,
        page_size=page_size,
        search=search,
        filters=filters,
        ordering=ordering,
        kind=request.args.get('kind'),  # [R-MM-01 §3.3] 关联语义过滤，缺省不过滤
    )

    if result.success:
        return ok(result.data)
    return error_response(result.message, status=(result.status_code or 400))


@bo_bp.route('/<object_type>/<int:obj_id>/$associations/<association_name>/count', methods=['GET'])
@login_required
def count_associations_v2(object_type, obj_id, association_name):
    """统计关联数量 - v2 API"""
    bo = _get_bo()
    # [FIX 2026-06-12] BOFramework 没有 count_associations() 方法
    result = bo.execute(
        object_type=object_type,
        action='count',
        params={
            'src_id': obj_id,
            'association_name': association_name,
            'kind': request.args.get('kind'),  # [R-MM-01 §3.3]
        },
    )

    if result.success:
        return ok(result.data)
    return error_response(result.message, status=(result.status_code or 400))


@bo_bp.route('/<object_type>/<int:obj_id>/$associations/<association_name>/assign', methods=['POST'])
@login_required
@declare_permission('crud_update')
def assign_association_v2(object_type, obj_id, association_name):
    """分配单个关联 - v2 API (返回 204)"""
    bo = _get_bo()
    data = request.get_json(silent=True) or {}
    target_id = data.get('target_id') or data.get('tgt_id')
    target_type = data.get('target_type') or data.get('tgt_type')
    metadata = data.get('metadata', {})

    if not target_id:
        return error_response('目标 ID 不能为空', status=400)

    if not target_type:
        target_type = _infer_target_type(object_type, association_name)

    # [FIX 2026-06-12] BOFramework 没有 assign_association() 方法
    # 原 bo.assign_association(...) → AttributeError → 500
    # 改为 bo.associate(), 由 AssociationEngine._dispatch 处理
    try:
        result = bo.associate(
            src_type=object_type,
            src_id=obj_id,
            tgt_type=target_type,
            tgt_id=target_id,
            association_name=association_name,
            metadata=metadata,
        )
    except Exception as e:
        import traceback
        logger.error(f"[assign_association_v2] Traceback: {traceback.format_exc()}")
        return error_response('系统内部错误，请稍后重试', error_code='internal_error', status=500)

    if result.success:
        return '', 204
    return error_response(result.message, status=(result.status_code or 400))


@bo_bp.route('/<object_type>/<int:obj_id>/$associations/<association_name>/unassign', methods=['POST'])
@login_required
@declare_permission('crud_update')
def unassign_association_v2(object_type, obj_id, association_name):
    """取消分配单个关联 - v2 API (返回 204)"""
    bo = _get_bo()
    data = request.get_json(silent=True) or {}
    association_record_id = data.get('association_record_id')
    target_id = data.get('target_id') or data.get('tgt_id')
    target_type = data.get('target_type') or data.get('tgt_type')

    if not target_id and not association_record_id:
        return error_response('target_id or association_record_id is required', status=400)

    if association_record_id:
        from meta.core.yaml_loader import get_meta_object
        meta_obj = get_meta_object(object_type)
        if meta_obj and meta_obj.associations:
            assoc_def = meta_obj.associations.get(association_name)
            if assoc_def and hasattr(assoc_def, 'through') and assoc_def.through:
                ds = bo._ds()  # [§6.5.3 改动 3] 关联中间表属业务数据 → 随请求库
                sql = f"SELECT * FROM {assoc_def.through} WHERE id = ?"
                logger.info(f"[unassign] Looking up record: {sql} with params: [{association_record_id}]")
                cursor = ds.execute(sql, [int(association_record_id)])
                row = cursor.fetchone()
                if not row:
                    return error_response('Association record not found', status=404)
                columns = [desc[0] for desc in cursor.description]
                record = dict(zip(columns, row))
                src_key = assoc_def.source_key if hasattr(assoc_def, 'source_key') else 'source_id'
                tgt_key = assoc_def.target_key if hasattr(assoc_def, 'target_key') else 'target_id'
                target_id = record.get(tgt_key)
                if not target_id:
                    return error_response('Cannot resolve target_id from association record', status=400)
                if not target_type:
                    target_type = getattr(assoc_def, 'target_entity', None) or getattr(assoc_def, 'target_object', None)
            else:
                return error_response('Association does not use through table', status=400)
        else:
            return error_response('Cannot resolve association definition', status=400)
    else:
        target_id = int(target_id) if target_id else None

    if not target_id:
        return error_response('目标 ID 不能为空', status=400)

    if not target_type:
        target_type = _infer_target_type(object_type, association_name)

    # [FIX 2026-06-12] BOFramework 没有 unassign_association() 方法
    try:
        result = bo.dissociate(
            src_type=object_type,
            src_id=obj_id,
            tgt_type=target_type,
            tgt_id=target_id,
            association_name=association_name,
        )
    except Exception as e:
        import traceback
        logger.error(f"[unassign_association_v2] Traceback: {traceback.format_exc()}")
        return error_response('系统内部错误，请稍后重试', error_code='internal_error', status=500)

    if result.success:
        return '', 204
    return error_response(result.message, status=(result.status_code or 400))


@bo_bp.route('/<object_type>/<int:obj_id>/$associations/<association_name>/batch_assign', methods=['POST'])
@login_required
@declare_permission('crud_update')
def batch_assign_associations_v2(object_type, obj_id, association_name):
    """批量分配关联 - v2 API"""
    bo = _get_bo()
    data = request.get_json(silent=True) or {}
    target_ids = data.get('target_ids', [])
    target_type = data.get('target_type') or data.get('tgt_type')
    metadata = data.get('metadata', {})

    if not target_ids:
        return error_response('target_ids is required', status=400)

    if not target_type:
        target_type = _infer_target_type(object_type, association_name)

    # [FIX 2026-06-12] BOFramework 没有 batch_assign_associations() 方法
    try:
        result = bo.execute(
            object_type=object_type,
            action='batch_assign',
            params={
                'src_id': obj_id,
                'tgt_type': target_type,
                'target_ids': target_ids,
                'association_name': association_name,
                'metadata': metadata,
            },
        )
    except Exception as e:
        import traceback
        logger.error(f"[batch_assign_associations_v2] Traceback: {traceback.format_exc()}")
        return error_response('系统内部错误，请稍后重试', error_code='internal_error', status=500)

    if result.success:
        return ok(result.data, message=result.message)
    return error_response(result.message, status=(result.status_code or 400))


@bo_bp.route('/<object_type>/<int:obj_id>/$associations/<association_name>/batch_unassign', methods=['POST'])
@login_required
@declare_permission('crud_update')
def batch_unassign_associations_v2(object_type, obj_id, association_name):
    """批量取消分配关联 - v2 API"""
    bo = _get_bo()
    data = request.get_json(silent=True) or {}
    target_ids = data.get('target_ids', [])
    target_type = data.get('target_type') or data.get('tgt_type')
    association_record_ids = data.get('association_record_ids', [])

    if association_record_ids:
        from meta.core.yaml_loader import get_meta_object
        meta_obj = get_meta_object(object_type)
        if meta_obj and meta_obj.associations:
            assoc_def = meta_obj.associations.get(association_name)
            if assoc_def and hasattr(assoc_def, 'through') and assoc_def.through:
                ds = bo._ds()  # [§6.5.3 改动 3] 关联中间表属业务数据 → 随请求库
                tgt_key = assoc_def.target_key if hasattr(assoc_def, 'target_key') else 'target_id'
                placeholders = ','.join(['?' for _ in association_record_ids])
                sql = f"SELECT id, {tgt_key} FROM {assoc_def.through} WHERE id IN ({placeholders})"
                cursor = ds.execute(sql, [int(rid) for rid in association_record_ids])
                rows = cursor.fetchall()
                resolved_ids = [row[1] for row in rows if row[1] is not None]
                if not resolved_ids:
                    return error_response('No valid target IDs found', status=400)
                target_ids = list(set(resolved_ids + target_ids))
                if not target_type:
                    target_type = assoc_def.target_entity
            else:
                return error_response('Association does not use through table', status=400)
        else:
            return error_response('Cannot resolve association definition', status=400)

    if not target_ids:
        return error_response('target_ids or association_record_ids is required', status=400)

    if not target_type:
        target_type = _infer_target_type(object_type, association_name)

    # [FIX 2026-06-12] BOFramework 没有 batch_unassign_associations() 方法
    try:
        result = bo.execute(
            object_type=object_type,
            action='batch_unassign',
            params={
                'src_id': obj_id,
                'tgt_type': target_type,
                'target_ids': target_ids,
                'association_name': association_name,
            },
        )
    except Exception as e:
        import traceback
        logger.error(f"[batch_unassign_associations_v2] Traceback: {traceback.format_exc()}")
        return error_response('系统内部错误，请稍后重试', error_code='internal_error', status=500)

    if result.success:
        return ok(result.data, message=result.message)
    return error_response(result.message, status=(result.status_code or 400))


@bo_bp.route('/<object_type>/$associations/<association_name>/batch-query', methods=['POST'])
@login_required
@declare_permission('crud_read')
def batch_query_associations(object_type, association_name):
    bo = _get_bo()
    data = request.get_json(silent=True) or {}
    source_ids = data.get('source_ids', [])
    page = data.get('page', 1)
    page_size = data.get('page_size', data.get('pageSize', 20))
    try:
        page_size = max(1, min(int(page_size), MAX_USER_PAGE_SIZE))  # 防止 DoS：限制用户输入
    except (TypeError, ValueError):
        page_size = 20
    search = data.get('search', '')

    if not source_ids:
        return ok({'items': [], 'total': 0, 'counts': {}})

    result = bo.batch_query_associations(
        src_type=object_type,
        source_ids=source_ids,
        association_name=association_name,
        page=page,
        page_size=page_size,
        search=search,
    )

    if result.success:
        return ok(result.data)
    return error_response(result.message, status=(result.status_code or 400))


@bo_bp.route('/<object_type>/<int:obj_id>/retrieve', methods=['GET'])
@login_required
def retrieve_with_associations(object_type, obj_id):
    """深度获取对象及其关联 - v2 API"""
    bo = _get_bo()

    associations_param = request.args.get('associations', '')
    associations = [a.strip() for a in associations_param.split(',') if a.strip()] if associations_param else None
    depth = int(request.args.get('depth', 1))

    if depth > 2:
        return error_response('深度限制为2，防止循环引用', status=400)

    result = bo.retrieve_with_associations(
        object_type=object_type,
        obj_id=obj_id,
        associations=associations,
        depth=depth
    )

    if result.success:
        return ok(result.data, message=result.message)
    return error_response(result.message, status=404)

