# -*- coding: utf-8 -*-
"""物料结构 effectivity 解析 API（只读解释视图）。

    POST /api/v1/item-structures/effectivity/resolve

依据:
  docs/specs/spec-plm-config-effectivity-mbom-recon-2026-12-06.md
  FR-D5-01 / FR-D5-02 / FR-D5-03 / IF-001 / §9.3.3

口径:
  · 只读查询；判定统一走 `EffectivityResolver`，本层只做参数解包、权限与
    HTTP 状态映射，不另写判定逻辑。
  · 权限显式 `@require_permission('item_structure:read')`（权限拦截器只拦
    crud_* 动作）。
  · 统一响应契约（ok / error_response），禁止直接 jsonify。
"""
import logging
from typing import Any, Optional

from flask import Blueprint, request

from meta.api._response_contract import error_response, ok
from meta.services.auth_middleware import require_permission
from meta.services.item_structure_effectivity_resolver import (
    CODE_AMBIGUOUS,
    CODE_CONTEXT_INVALID,
    CODE_RANGE_OVERLAP,
    EffectivityError,
    EffectivityResolver,
)

logger = logging.getLogger(__name__)

item_structure_effectivity_bp = Blueprint(
    'item_structure_effectivity', __name__,
    url_prefix='/api/v1/item-structures/effectivity')

_resolver: Optional[EffectivityResolver] = None


def init_service(data_source=None) -> EffectivityResolver:
    """初始化解析器。测试传入内存 / 临时数据源；生产懒取 meta 库。"""
    global _resolver
    if data_source is not None:
        _resolver = EffectivityResolver(data_source)
    elif _resolver is None:
        from meta.core.datasource import get_data_source
        from meta.core.db_path import get_meta_db_path
        data_source = get_data_source('sqlite', database=get_meta_db_path())
        _resolver = EffectivityResolver(data_source)
    return _resolver


def _get_resolver() -> EffectivityResolver:
    init_service()
    return _resolver


def _payload() -> dict:
    body = request.get_json(silent=True)
    return body if isinstance(body, dict) else {}


def _error(e: EffectivityError):
    if e.code == CODE_CONTEXT_INVALID:
        status = 400
    elif e.code in ('item_structure_not_found',
                    'item_structure_no_active_version'):
        status = 404
    elif e.code in (CODE_AMBIGUOUS, CODE_RANGE_OVERLAP,
                    'item_structure_version_ambiguous'):
        status = 409
    else:
        status = 400
    details = dict(e.details or {})
    if e.field_name:
        details.setdefault('field', e.field_name)
    return error_response(str(e), code=e.code, status=status,
                          details=details or None)


@item_structure_effectivity_bp.route('/resolve', methods=['POST'])
@require_permission('item_structure:read')
def resolve_effectivity():
    payload: dict[str, Any] = _payload()
    resolver = _get_resolver()
    try:
        result = resolver.resolve_structure(
            structure_id=payload.get('structure_id'),
            item_id=payload.get('item_id'),
            usage=payload.get('usage'),
            alternative_no=payload.get('alternative_no'),
            effectivity_context=payload.get('effectivity_context'),
            as_of=payload.get('as_of'),
        )
    except EffectivityError as e:
        return _error(e)
    except Exception as e:  # noqa: BLE001
        logger.exception('[item_structure_effectivity] effectivity 解析失败')
        return error_response('effectivity 解析失败',
                              code='ITEM_STRUCTURE_EFFECTIVITY_ERROR',
                              status=500, details=str(e))
    return ok(result)
