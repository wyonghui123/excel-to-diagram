# -*- coding: utf-8 -*-
"""规则中心 API（FR-014 / FR-015 / FR-017 / FR-018，IF-003 / IF-006 / IF-007 / IF-008）。

端点：
    GET  /api/v2/rules                  规则目录（多来源聚合 + 筛选）
    GET  /api/v2/rules/view-config      规则中心视图元数据
    GET  /api/v2/rules/<rule_key>       规则详情
    POST /api/v2/rules/simulate         规则试算（IF-008，只读）
    GET  /api/v2/rules/config/history   配置发布 / 回滚历史（audit_logs）
    POST /api/v2/rules/config/draft     保存配置草稿
    POST /api/v2/rules/config/publish   校验并发布草稿
    POST /api/v2/rules/config/rollback  按上一发布版本回滚
    POST /api/v2/bo/<object_type>/rules/explain       单场景解释（IF-003）
    GET  /api/v2/bo/<object_type>/<record_id>/rule-trace  单据推导链（IF-007）

试算 / 解释 / 推导只读：不落库、不改变业务数据。
"""

import json
import logging
from typing import Any, Optional

from flask import Blueprint, request

from meta.api._response_contract import error_response, ok
from meta.api.decorators import require_permission
from meta.core.rule_keys import DIMENSION_FIELDS
from meta.core.rule_trace_service import (
    RuleTraceError,
    RuleTraceNotFound,
    get_rule_trace_service,
)
from meta.services.auth_middleware import login_required
from meta.services.rule_catalog_service import (
    RuleCatalogError,
    RuleFilterError,
    get_rule_catalog_service,
)
from meta.services.rule_config_publish_service import (
    RuleConfigError,
    RuleConfigNotFound,
    get_rule_config_publish_service,
)
from meta.services.rule_simulate_service import (
    RuleSimulateError,
    get_rule_simulate_service,
)
from meta.services.decision_table_service import (
    DecisionTableError,
    DecisionTableNotFound,
    get_decision_table_service,
)
from meta.services import rule_package_delivery_service as package_delivery
from meta.services import master_data_seed_service as seed_import

logger = logging.getLogger(__name__)

rule_center_bp = Blueprint('rule_center_api', __name__, url_prefix='/api/v2/rules')
rule_trace_bp = Blueprint('rule_trace_api', __name__, url_prefix='/api/v2/bo')


# ----------------------------------------------------------------------
# 视图元数据 & 目录
# ----------------------------------------------------------------------

@rule_center_bp.route('/view-config', methods=['GET'])
@login_required
def get_view_config():
    """规则中心视图元数据（页签 / 列 / 详情分区唯一数据源）。"""
    try:
        return ok(get_rule_catalog_service().get_view_config())
    except RuleCatalogError as e:
        logger.warning('rule_center view-config 不可用: %s', e)
        return error_response('规则中心视图元数据不可用', status=500)
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to load rule center view config: %s', e)
        return error_response('加载规则中心视图元数据失败', status=500)


@rule_center_bp.route('', methods=['GET'])
@login_required
@require_permission('rule_center:read')
def list_rules():
    """规则目录：多来源聚合后按来源 / 类型 / 可配置 / 关键字筛选。"""
    args = request.args
    try:
        result = get_rule_catalog_service().list_rules(
            sources=_split_csv(args.get('sources') or args.get('source')),
            rule_type=args.get('rule_type') or None,
            configurable=_as_bool(args.get('configurable')),
            status=args.get('status') or None,
            keyword=args.get('keyword') or args.get('q') or None,
            domain=args.get('domain') or None,
            bo=args.get('bo') or None,
            layer=args.get('layer') or None,
            # [规则模型 M7-2 2026-11-12] 治理字段筛选透传（FILTER_KEYS 已声明）
            severity=args.get('severity') or None,
            enabled=_as_bool(args.get('enabled')),
            # [规则中心 UI 下沉 2026-11-17] 维度筛选下沉：由后端过滤，前端只透传
            scope_bo=args.get('scope_bo') or None,
            source_bo=args.get('source_bo') or None,
            target_bo=args.get('target_bo') or None,
            document_type=args.get('document_type') or None,
            line_type=args.get('line_type') or None,
            item_group=args.get('item_group') or None,
            # 管理面板默认可看到草稿；显式 include_draft=false 时只看生效态
            include_draft=_as_bool(args.get('include_draft')) is not False,
            limit=args.get('limit') or args.get('page_size') or 50,
            offset=_offset(args),
        )
        return ok(result)
    except RuleFilterError as e:
        return error_response(str(e), status=400, error_code='RULE_FILTER_UNKNOWN_VALUE')
    except RuleCatalogError as e:
        return error_response(str(e), status=400)
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to list rules: %s', e)
        return error_response('查询规则目录失败', status=500)


@rule_center_bp.route('/health', methods=['GET'])
@login_required
@require_permission('rule_center:read')
def get_rule_health():
    """规则声明健康检查（health 页签，R-A10）：聚合 validate_all 结果。"""
    try:
        data = get_rule_catalog_service().list_health()
        if isinstance(data, dict):
            from meta.core.rule_extensions import DEFAULT_EXTENSION_REGISTRY
            from tools.lib import package_delivery_ops as pkg_ops
            data['extensions'] = DEFAULT_EXTENSION_REGISTRY.health_summary()
            try:
                delivery_ds = package_delivery.get_rule_package_delivery_service().ds
                data['package_delivery'] = (
                    pkg_ops.collect_package_delivery_health(delivery_ds))
                data['package_delivery']['otel_attributes'] = (
                    pkg_ops.governance_otel_attributes(
                        data['package_delivery']))
            except Exception as health_exc:  # noqa: BLE001
                logger.warning(
                    'package_delivery health probe failed: %s', health_exc)
                data['package_delivery'] = {
                    'healthy': False,
                    'available': False,
                    'alerts': pkg_ops.evaluate_package_delivery_alerts(None),
                }
                data['package_delivery']['otel_attributes'] = (
                    pkg_ops.governance_otel_attributes(
                        data['package_delivery']))
        return ok(data)
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to load rule health: %s', e)
        return error_response('查询规则健康检查失败', status=500)


@rule_center_bp.route('/fact-catalog', methods=['GET'])
@login_required
@require_permission('rule_center:read')
def get_fact_catalog():
    """对象事实目录 + 算子能力声明（M6 / FR-007，前端条件构建器唯一真源）。"""
    from meta.services.rule_fact_catalog_service import (
        get_rule_fact_catalog_service,
    )

    try:
        object_type = request.args.get('object_type') or None
        catalog = get_rule_fact_catalog_service().get_catalog(object_type)
        return ok(catalog)
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to build fact catalog: %s', e)
        return error_response('查询事实目录失败', status=500)


@rule_center_bp.route('/operators', methods=['GET'])
@login_required
@require_permission('rule_center:read')
def get_operator_catalog():
    """算子能力声明（封闭白名单 + UI 符号映射 + 字段类型矩阵）。"""
    from meta.core.rule_fact_catalog import operators_payload

    return ok(operators_payload())


@rule_center_bp.route('/decision-tables', methods=['GET'])
@login_required
@require_permission('rule_center:read')
def list_decision_tables():
    """决策表列表（read-only）。"""
    args = request.args
    try:
        include_inactive = _as_bool(args.get('include_inactive'))
        rows = get_decision_table_service().list_tables(
            include_inactive=include_inactive is not False,
            status=args.get('status') or None,
        )
        return ok({'items': rows, 'total': len(rows)})
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to list decision tables: %s', e)
        return error_response('查询决策表失败', status=500)


@rule_center_bp.route('/decision-tables/<code>', methods=['GET'])
@login_required
@require_permission('rule_center:read')
def get_decision_table(code: str):
    """决策表详情（表头 + 行，行序固定 seq ASC, id ASC）。"""
    try:
        status = request.args.get('status') or None
        data = get_decision_table_service().get_table(code, status=status)
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to load decision table %s: %s', code, e)
        return error_response('加载决策表失败', status=500)
    if data is None:
        return error_response('决策表不存在', status=404,
                              error_code='DECISION_TABLE_NOT_FOUND')
    return ok(data)


@rule_center_bp.route('/decision-tables/<code>/simulate', methods=['POST'])
@login_required
@require_permission('rule_center:read')
def simulate_decision_table(code: str):
    """决策表试算（baseline / draft / both），只读。"""
    payload = request.get_json(force=True, silent=True) or {}
    try:
        result = get_decision_table_service().simulate(
            code,
            record=payload.get('record') or payload.get('data') or {},
            config_mode=payload.get('config_mode') or 'baseline',
            customization_context=(payload.get('customization_context')
                                   or payload.get('context')),
            now=payload.get('now'),
        )
        return ok(result)
    except DecisionTableNotFound as e:
        return error_response(str(e), status=404,
                              error_code='DECISION_TABLE_NOT_FOUND')
    except DecisionTableError as e:
        return error_response(str(e), status=400,
                              error_code=getattr(e, 'code', None))
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to simulate decision table %s: %s', code, e)
        return error_response('决策表试算失败', status=500)


@rule_center_bp.route('/decision-tables/<code>/evaluate', methods=['POST'])
@login_required
@require_permission('rule_center:read')
def evaluate_decision_table(code: str):
    """决策表求值（active），只读。"""
    payload = request.get_json(force=True, silent=True) or {}
    try:
        result = get_decision_table_service().evaluate(
            code,
            payload.get('record') or payload.get('data') or {},
            now=payload.get('now'),
            include_draft=bool(payload.get('include_draft')),
            customization_context=(payload.get('customization_context')
                                   or payload.get('context')),
        )
        return ok(result)
    except DecisionTableNotFound as e:
        return error_response(str(e), status=404,
                              error_code='DECISION_TABLE_NOT_FOUND')
    except DecisionTableError as e:
        return error_response(str(e), status=400,
                              error_code=getattr(e, 'code', None))
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to evaluate decision table %s: %s', code, e)
        return error_response('决策表求值失败', status=500)


# ----------------------------------------------------------------------
# M10c 规则运营（测试场景 / CSV 导入导出 / where-used / diff）
# ----------------------------------------------------------------------

_RULE_OPS_HTTP_STATUS = {
    'RULE_OPS_NOT_FOUND': 404,
    'RULE_OPS_PERMISSION_DENIED': 403,
    'RULE_OPS_TARGET_INVALID': 400,
    'RULE_OPS_INVALID_INPUT': 400,
    'RULE_OPS_CSV_INVALID': 400,
    'RULE_OPS_CSV_FORMULA_FORBIDDEN': 400,
    'RULE_OPS_HASH_MISMATCH': 400,
    'RULE_OPS_VALIDATION_FAILED': 400,
}


def _rule_ops_service():
    from meta.core.tenant_context import current_tenant_id
    from meta.services.rule_ops_service import RuleOpsService

    user = _current_user()
    try:
        tenant_id = current_tenant_id()
    except Exception:  # noqa: BLE001
        tenant_id = None
    actor = str(user.get('username') or user.get('user_id') or 'api')
    return RuleOpsService(tenant_id=tenant_id, actor=actor)


def _rule_ops_error(exc) -> Any:
    return error_response(
        getattr(exc, 'message', None) or str(exc),
        status=_RULE_OPS_HTTP_STATUS.get(getattr(exc, 'code', ''), 400),
        error_code=getattr(exc, 'code', 'RULE_OPS_INVALID_INPUT'),
        details={'context': getattr(exc, 'context', {}) or {}})


def _custom_field_service():
    from meta.services.rule_custom_field_service import RuleCustomFieldService
    return RuleCustomFieldService()


def _custom_field_error(exc) -> Any:
    from meta.core.rule_custom_fields import (
        RULE_CUSTOM_FIELD_ALIAS_REUSED,
        RULE_CUSTOM_FIELD_ID_REUSED,
        RULE_CUSTOM_FIELD_IN_USE,
        RULE_CUSTOM_FIELD_MISSING,
        RULE_CUSTOM_FIELD_TYPE_CHANGE_FORBIDDEN,
    )
    code = getattr(exc, 'code', 'RULE_CUSTOM_FIELD_INCOMPATIBLE')
    status_map = {
        RULE_CUSTOM_FIELD_MISSING: 404,
        RULE_CUSTOM_FIELD_IN_USE: 409,
        RULE_CUSTOM_FIELD_ID_REUSED: 409,
        RULE_CUSTOM_FIELD_ALIAS_REUSED: 409,
        RULE_CUSTOM_FIELD_TYPE_CHANGE_FORBIDDEN: 409,
    }
    return error_response(
        str(exc), status=status_map.get(code, 400),
        error_code=code, details={'context': {'code': code}})


@rule_center_bp.route('/custom-fields', methods=['GET'])
@login_required
@require_permission('rule_center:read')
def list_rule_custom_fields():
    from meta.services.rule_custom_field_service import RuleCustomFieldError

    try:
        items = _custom_field_service().list_fields(
            request.args.get('object_id') or None,
            include_inactive=_as_bool(request.args.get('include_inactive')) is True,
            include_draft=_as_bool(request.args.get('include_draft')) is not False)
        return ok({'items': items, 'total': len(items)})
    except RuleCustomFieldError as e:
        return _custom_field_error(e)
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to list custom fields: %s', e)
        return error_response('查询自定义字段失败', status=500)


@rule_center_bp.route('/custom-fields', methods=['POST'])
@login_required
@require_permission('rule_center:write')
def create_rule_custom_field():
    from meta.services.rule_custom_field_service import RuleCustomFieldError

    payload = request.get_json(force=True, silent=True) or {}
    user = _current_user()
    try:
        created = _custom_field_service().create_field(
            payload, user_id=user.get('user_id') or user.get('username'))
        return ok(created)
    except RuleCustomFieldError as e:
        return _custom_field_error(e)
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to create custom field: %s', e)
        return error_response('创建自定义字段失败', status=500)


@rule_center_bp.route('/custom-fields/<object_id>/<field_id>', methods=['GET'])
@login_required
@require_permission('rule_center:read')
def get_rule_custom_field(object_id: str, field_id: str):
    from meta.services.rule_custom_field_service import RuleCustomFieldError

    try:
        row = _custom_field_service().resolve_field(
            object_id, field_id, require_active=False)
        if row is None:
            return error_response(
                '自定义字段不存在: %s.%s' % (object_id, field_id),
                status=404, error_code='RULE_CUSTOM_FIELD_MISSING',
                details={'context': {'code': 'RULE_CUSTOM_FIELD_MISSING'}})
        return ok(row)
    except RuleCustomFieldError as e:
        return _custom_field_error(e)
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to get custom field: %s', e)
        return error_response('查询自定义字段失败', status=500)


@rule_center_bp.route('/custom-fields/<object_id>/<field_id>', methods=['PUT'])
@login_required
@require_permission('rule_center:write')
def update_rule_custom_field(object_id: str, field_id: str):
    from meta.services.rule_custom_field_service import RuleCustomFieldError

    payload = request.get_json(force=True, silent=True) or {}
    user = _current_user()
    try:
        updated = _custom_field_service().update_field(
            object_id, field_id, payload,
            user_id=user.get('user_id') or user.get('username'))
        return ok(updated)
    except RuleCustomFieldError as e:
        return _custom_field_error(e)
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to update custom field: %s', e)
        return error_response('更新自定义字段失败', status=500)


@rule_center_bp.route(
    '/custom-fields/<object_id>/<field_id>/rename', methods=['POST'])
@login_required
@require_permission('rule_center:write')
def rename_rule_custom_field(object_id: str, field_id: str):
    from meta.services.rule_custom_field_service import RuleCustomFieldError

    payload = request.get_json(force=True, silent=True) or {}
    new_field_id = payload.get('new_field_id') or payload.get('field_id') or ''
    user = _current_user()
    try:
        renamed = _custom_field_service().rename_field(
            object_id, field_id, new_field_id,
            user_id=user.get('user_id') or user.get('username'))
        return ok(renamed)
    except RuleCustomFieldError as e:
        return _custom_field_error(e)
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to rename custom field: %s', e)
        return error_response('重命名自定义字段失败', status=500)


@rule_center_bp.route(
    '/custom-fields/<object_id>/<field_id>/status', methods=['POST'])
@login_required
@require_permission('rule_center:write')
def set_rule_custom_field_status(object_id: str, field_id: str):
    from meta.services.rule_custom_field_service import RuleCustomFieldError

    payload = request.get_json(force=True, silent=True) or {}
    user = _current_user()
    try:
        updated = _custom_field_service().set_status(
            object_id, field_id, payload.get('status') or '',
            user_id=user.get('user_id') or user.get('username'))
        return ok(updated)
    except RuleCustomFieldError as e:
        return _custom_field_error(e)
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to set custom field status: %s', e)
        return error_response('更新自定义字段状态失败', status=500)


@rule_center_bp.route('/custom-fields/<object_id>/<field_id>', methods=['DELETE'])
@login_required
@require_permission('rule_center:write')
def delete_rule_custom_field(object_id: str, field_id: str):
    from meta.services.rule_custom_field_service import RuleCustomFieldError

    try:
        deleted = _custom_field_service().delete_field(object_id, field_id)
        if not deleted:
            return error_response(
                '自定义字段不存在: %s.%s' % (object_id, field_id),
                status=404, error_code='RULE_CUSTOM_FIELD_MISSING',
                details={'context': {'code': 'RULE_CUSTOM_FIELD_MISSING'}})
        return ok({'deleted': True, 'object_id': object_id,
                   'field_id': field_id})
    except RuleCustomFieldError as e:
        return _custom_field_error(e)
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to delete custom field: %s', e)
        return error_response('删除自定义字段失败', status=500)


@rule_center_bp.route(
    '/custom-fields/<object_id>/<field_id>/references', methods=['GET'])
@login_required
@require_permission('rule_center:read')
def get_rule_custom_field_references(object_id: str, field_id: str):
    from meta.services.rule_custom_field_service import RuleCustomFieldError

    try:
        refs = _custom_field_service().scan_references(object_id, field_id)
        return ok({'items': refs, 'total': len(refs)})
    except RuleCustomFieldError as e:
        return _custom_field_error(e)
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to scan custom field references: %s', e)
        return error_response('查询自定义字段引用失败', status=500)


@rule_center_bp.route('/ops/decision-tables/<code>/scenarios', methods=['GET'])
@login_required
@require_permission('rule_center:read')
def list_rule_ops_scenarios(code: str):
    from meta.services.rule_ops_service import RuleOpsError

    try:
        items = _rule_ops_service().list_scenarios(code)
        return ok({'items': items, 'total': len(items)})
    except RuleOpsError as e:
        return _rule_ops_error(e)
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to list rule ops scenarios: %s', e)
        return error_response('查询测试场景失败', status=500)


@rule_center_bp.route('/ops/decision-tables/<code>/scenarios', methods=['POST'])
@login_required
@require_permission('rule_center:write')
def save_rule_ops_scenario(code: str):
    from meta.services.rule_ops_service import RuleOpsError

    payload = request.get_json(force=True, silent=True) or {}
    user = _current_user()
    try:
        item = _rule_ops_service().save_scenario(
            code, payload.get('name') or '',
            payload.get('record') or payload.get('data') or {},
            context=payload.get('context'),
            customization_context=payload.get('customization_context'),
            case_id=payload.get('case_id'),
            user_id=user.get('user_id') or user.get('username'))
        return ok(item)
    except RuleOpsError as e:
        return _rule_ops_error(e)
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to save rule ops scenario: %s', e)
        return error_response('保存测试场景失败', status=500)


@rule_center_bp.route(
    '/ops/decision-tables/<code>/scenarios/<case_id>', methods=['DELETE'])
@login_required
@require_permission('rule_center:write')
def delete_rule_ops_scenario(code: str, case_id: str):
    from meta.services.rule_ops_service import RuleOpsError

    user = _current_user()
    try:
        _rule_ops_service().delete_scenario(
            case_id, user_id=user.get('user_id') or user.get('username'))
        return ok({'deleted': True, 'case_id': case_id, 'table_code': code})
    except RuleOpsError as e:
        return _rule_ops_error(e)
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to delete rule ops scenario: %s', e)
        return error_response('删除测试场景失败', status=500)


@rule_center_bp.route(
    '/ops/decision-tables/<code>/scenarios/run', methods=['POST'])
@login_required
@require_permission('rule_center:read')
def run_rule_ops_scenario(code: str):
    from meta.services.rule_ops_service import RuleOpsError

    payload = request.get_json(force=True, silent=True) or {}
    try:
        result = _rule_ops_service().run_scenario(
            code,
            record=payload.get('record') or payload.get('data'),
            context=payload.get('context'),
            config_mode=payload.get('config_mode') or 'baseline',
            customization_context=payload.get('customization_context'),
            case_id=payload.get('case_id'))
        return ok(result)
    except RuleOpsError as e:
        return _rule_ops_error(e)
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to run rule ops scenario: %s', e)
        return error_response('测试场景试算失败', status=500)


@rule_center_bp.route(
    '/ops/decision-tables/<code>/csv/export', methods=['GET'])
@login_required
@require_permission('rule_center:read')
def export_rule_ops_csv(code: str):
    from meta.services.rule_ops_service import RuleOpsError

    try:
        result = _rule_ops_service().export_table_csv(
            code, include_draft=_as_bool(request.args.get('include_draft')) is True)
        return ok(result)
    except RuleOpsError as e:
        return _rule_ops_error(e)
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to export decision table CSV: %s', e)
        return error_response('导出决策表 CSV 失败', status=500)


@rule_center_bp.route(
    '/ops/decision-tables/<code>/csv/import', methods=['POST'])
@login_required
@require_permission('rule_center:write')
def import_rule_ops_csv(code: str):
    from meta.services.rule_ops_service import RuleOpsError

    payload = request.get_json(force=True, silent=True) or {}
    user = _current_user()
    try:
        result = _rule_ops_service().import_entries_to_draft(
            code, payload.get('csv') or payload.get('csv_text') or '',
            dry_run=bool(payload.get('dry_run')),
            expected_hash=payload.get('expected_hash'),
            user_id=user.get('user_id') or user.get('username'),
            user_name=user.get('username'))
    except RuleOpsError as e:
        return _rule_ops_error(e)
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to import decision table CSV: %s', e)
        return error_response('导入决策表 CSV 失败', status=500)
    if not result.get('ok'):
        errors = result.get('errors') or []
        code_value = errors[0].get('code') if errors else 'RULE_OPS_CSV_INVALID'
        return error_response(
            'CSV 导入校验失败', status=400, error_code=code_value,
            details=result)
    return ok(result)


@rule_center_bp.route('/ops/where-used', methods=['GET'])
@login_required
@require_permission('rule_center:read')
def rule_ops_where_used():
    from meta.services.rule_ops_service import RuleOpsError

    try:
        result = _rule_ops_service().where_used(
            request.args.get('target_type') or '',
            request.args.get('target_key') or '')
        return ok(result)
    except RuleOpsError as e:
        return _rule_ops_error(e)
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to run where-used analysis: %s', e)
        return error_response('影响分析失败', status=500)


@rule_center_bp.route(
    '/ops/decision-tables/<code>/diff', methods=['GET'])
@login_required
@require_permission('rule_center:read')
def rule_ops_decision_table_diff(code: str):
    from meta.services.rule_ops_service import RuleOpsError

    try:
        return ok(_rule_ops_service().diff_draft_active(code))
    except RuleOpsError as e:
        return _rule_ops_error(e)
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to diff decision table %s: %s', code, e)
        return error_response('决策表差异计算失败', status=500)


@rule_center_bp.route('/ops/bundles/diff', methods=['POST'])
@login_required
@require_permission('rule_center:read')
def rule_ops_bundle_diff():
    from meta.services.rule_ops_service import RuleOpsError

    payload = request.get_json(force=True, silent=True) or {}
    try:
        return ok(_rule_ops_service().diff_bundles(
            payload.get('before') or {}, payload.get('after') or {}))
    except RuleOpsError as e:
        return _rule_ops_error(e)
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to diff bundles: %s', e)
        return error_response('bundle 差异计算失败', status=500)


@rule_center_bp.route('/decision-definitions', methods=['GET'])
@login_required
@require_permission('rule_center:read')
def list_decision_definitions():
    """命名决策定义列表（read-only，带依赖）。"""
    try:
        from meta.core.decision_runtime import default_meta_data_source
        from meta.core.tenant_sql_guard import tenant_scoped_query
        ds = default_meta_data_source()
        rows = tenant_scoped_query(
            ds, 'SELECT * FROM decision_definitions ORDER BY key ASC, id DESC',
            ()) or []
        chosen = {}
        priority = {'active': 2, 'draft': 1}
        for row in rows:
            key = row.get('key')
            if not key:
                continue
            current = chosen.get(key)
            if current is None:
                chosen[key] = row
                continue
            if priority.get(row.get('status'), 0) > priority.get(
                    current.get('status'), 0):
                chosen[key] = row
            elif (priority.get(row.get('status'), 0) ==
                  priority.get(current.get('status'), 0) and
                  int(row.get('id') or 0) > int(current.get('id') or 0)):
                chosen[key] = row
        items = list(chosen.values())
        return ok({'items': items, 'total': len(items)})
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to list decision definitions: %s', e)
        return error_response('查询命名决策失败', status=500)


@rule_center_bp.route('/decision-variants', methods=['GET'])
@login_required
@require_permission('rule_center:read')
def list_decision_variants():
    """决策变体列表（read-only）。"""
    try:
        from meta.core.decision_runtime import default_meta_data_source
        from meta.core.tenant_sql_guard import tenant_scoped_query
        ds = default_meta_data_source()
        status = request.args.get('status') or None
        rows = tenant_scoped_query(
            ds,
            'SELECT * FROM decision_variants ORDER BY code ASC, id DESC',
            ()) or []
        chosen = {}
        rank = {'active': 3, 'draft': 2, 'inactive': 1}
        for row in rows:
            code = row.get('code')
            if not code:
                continue
            if status and str(row.get('status') or '') != status:
                continue
            current = chosen.get(code)
            if current is None or rank.get(
                    str(row.get('status') or ''), 0) > rank.get(
                    str(current.get('status') or ''), 0):
                chosen[code] = row
        items = [chosen[code] for code in sorted(chosen)]
        return ok({'items': items, 'total': len(items)})
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to list decision variants: %s', e)
        return error_response('查询决策变体失败', status=500)


@rule_center_bp.route('/decision-variants/<code>', methods=['GET'])
@login_required
@require_permission('rule_center:read')
def get_decision_variant(code: str):
    """决策变体详情（含历史版本行）。"""
    try:
        from meta.core.decision_runtime import default_meta_data_source
        from meta.core.tenant_sql_guard import tenant_scoped_query
        ds = default_meta_data_source()
        rows = tenant_scoped_query(
            ds,
            'SELECT * FROM decision_variants WHERE code = ? ORDER BY id DESC',
            (code,)) or []
        if not rows:
            return error_response('决策变体不存在', status=404,
                                  error_code='NOT_FOUND')
        return ok({'code': code, 'items': rows,
                   'variant': rows[0]})
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to load decision variant %s: %s', code, e)
        return error_response('加载决策变体失败', status=500)


@rule_center_bp.route('/decision-definitions/<path:key>/evaluate', methods=['POST'])
@login_required
@require_permission('rule_center:read')
def evaluate_decision_definition(key: str):
    """命名决策求值（active DAG，请求级缓存），只读。"""
    from meta.core.decision_runtime import (
        DecisionRuntime,
        DecisionRuntimeError,
        default_meta_data_source,
    )
    payload = request.get_json(force=True, silent=True) or {}
    try:
        runtime = DecisionRuntime(ds=default_meta_data_source())
        result = runtime.evaluate(
            key, payload.get('record') or payload.get('data') or {},
            now=payload.get('now'),
            customization_context=(payload.get('customization_context')
                                   or payload.get('context')))
        return ok(result)
    except DecisionRuntimeError as e:
        status = 404 if e.code == 'DECISION_DEF_NOT_FOUND' else 400
        return error_response(e.message, status=status, error_code=e.code)
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to evaluate decision definition %s: %s', key, e)
        return error_response('命名决策求值失败', status=500)


@rule_center_bp.route('/<path:rule_key>', methods=['GET'])
@login_required
def get_rule(rule_key: str):
    """规则详情（含表达式 / 因子 / 来源片段）。"""
    try:
        rule = get_rule_catalog_service().get_rule(rule_key)
    except RuleCatalogError as e:
        return error_response(str(e), status=400)
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to load rule %s: %s', rule_key, e)
        return error_response('加载规则详情失败', status=500)

    if rule is None:
        return error_response('规则不存在', status=404, error_code='RULE_NOT_FOUND')
    return ok(rule)


# ----------------------------------------------------------------------
# 单条规则 CRUD（仅 configurable 来源开放，写草稿不碰生效数据）
# ----------------------------------------------------------------------

@rule_center_bp.route('', methods=['POST'])
@login_required
@require_permission('rule_center:write')
def create_rule_draft():
    """按 rule_key 创建 / 更新配置草稿。"""
    payload = request.get_json(force=True, silent=True) or {}
    rule_key = payload.get('rule_key')
    if not rule_key:
        return error_response('rule_key 不能为空', status=400)
    return _save_draft_by_rule_key(str(rule_key), payload.get('payload') or payload)


@rule_center_bp.route('/<path:rule_key>', methods=['PUT'])
@login_required
@require_permission('rule_center:write')
def update_rule_draft(rule_key: str):
    """按路径 rule_key 更新配置草稿（语义同 POST，键取自路径）。"""
    payload = request.get_json(force=True, silent=True) or {}
    return _save_draft_by_rule_key(rule_key, payload.get('payload') or payload)


@rule_center_bp.route('/<path:rule_key>', methods=['DELETE'])
@login_required
@require_permission('rule_center:write')
def delete_rule_draft(rule_key: str):
    """删除 rule_key 对应草稿（无草稿 404）。"""
    payload = request.get_json(force=True, silent=True) or {}
    data = dict(request.args.to_dict())
    data.update(payload.get('payload') or payload)
    user = _current_user()
    try:
        result = get_rule_config_publish_service().discard_draft(
            rule_key, data,
            user_id=user.get('user_id'), user_name=user.get('username'))
        return ok(result)
    except RuleConfigNotFound as e:
        return error_response(str(e), status=404, error_code='NOT_FOUND')
    except RuleConfigError as e:
        return error_response(str(e), status=400, error_code='RULE_CONFIG_INVALID')
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to discard rule config draft: %s', e)
        return error_response('删除配置草稿失败', status=500)


def _save_draft_by_rule_key(rule_key: str, data: dict):
    user = _current_user()
    try:
        result = get_rule_config_publish_service().save_draft_from_rule_key(
            rule_key, data,
            user_id=user.get('user_id'), user_name=user.get('username'))
        return ok(result)
    except RuleConfigNotFound as e:
        return error_response(str(e), status=404, error_code='NOT_FOUND')
    except RuleConfigError as e:
        return error_response(str(e), status=400, error_code='RULE_CONFIG_INVALID')
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to save rule config draft by key: %s', e)
        return error_response('保存配置草稿失败', status=500)


# ----------------------------------------------------------------------
# 规则试算 / 配置发布流
# ----------------------------------------------------------------------

@rule_center_bp.route('/simulate', methods=['POST'])
@login_required
@require_permission('rule_center:read')
def simulate_rule():
    """规则试算（IF-008）：只读，不落库。"""
    payload = request.get_json(force=True, silent=True) or {}
    try:
        result = get_rule_simulate_service().simulate(
            payload.get('scenario'),
            factors=payload.get('factors'),
            record_id=payload.get('record_id'),
            codes=payload.get('codes'),
            config_mode=payload.get('config_mode') or 'baseline',
            object_type=payload.get('object_type'),
            data=payload.get('data'),
            event=payload.get('event'),
            from_state=payload.get('from_state'),
            to_state=payload.get('to_state'),
            table_code=payload.get('table_code') or payload.get('code'),
            decision_key=payload.get('decision_key'),
            customization_context=(payload.get('customization_context')
                                   or payload.get('context')),
            now=payload.get('now'),
        )
        return ok(result)
    except RuleSimulateError as e:
        return error_response(str(e), status=400)
    except RuleTraceNotFound as e:
        return error_response(str(e), status=404, error_code='NOT_FOUND')
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to simulate rule: %s', e)
        return error_response('规则试算失败', status=500)


@rule_center_bp.route('/config/history', methods=['GET'])
@login_required
@require_permission('rule_center:read')
def get_config_history():
    """配置发布 / 回滚历史（来自 audit_logs，biz_type=rule_config）。"""
    args = request.args
    try:
        result = get_rule_config_publish_service().history(
            target=args.get('target') or None,
            rule_key=args.get('rule_key') or None,
            limit=args.get('limit', 20, type=int) or 20,
        )
        return ok(result)
    except RuleConfigError as e:
        return error_response(str(e), status=400)
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to load rule config history: %s', e)
        return error_response('读取配置变更历史失败', status=500)


@rule_center_bp.route('/config/draft', methods=['POST'])
@login_required
@require_permission('rule_center:write')
def save_config_draft():
    """保存配置草稿（只写 status=draft，生产解析不受影响）。"""
    payload = request.get_json(force=True, silent=True) or {}
    user = _current_user()
    try:
        result = get_rule_config_publish_service().save_draft(
            payload.get('target'), payload.get('payload') or payload,
            user_id=user.get('user_id'), user_name=user.get('username'))
        return ok(result)
    except RuleConfigError as e:
        return error_response(str(e), status=400, error_code='RULE_CONFIG_INVALID')
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to save rule config draft: %s', e)
        return error_response('保存配置草稿失败', status=500)


@rule_center_bp.route('/config/publish', methods=['POST'])
@login_required
@require_permission('rule_center:write')
def publish_config():
    """校验并发布草稿：draft → active，同键旧版本置 inactive。"""
    payload = request.get_json(force=True, silent=True) or {}
    user = _current_user()
    try:
        result = get_rule_config_publish_service().publish(
            payload.get('target'),
            payload=payload.get('payload') or payload,
            draft_id=payload.get('draft_id'),
            user_id=user.get('user_id'), user_name=user.get('username'))
        # 发布后目录需立即反映新态（spec §13 F-13-13）
        get_rule_catalog_service().invalidate()
        return ok(result)
    except RuleConfigNotFound as e:
        return error_response(str(e), status=404, error_code='NOT_FOUND')
    except RuleConfigError as e:
        return error_response(str(e), status=400, error_code='RULE_CONFIG_INVALID')
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to publish rule config: %s', e)
        return error_response('发布配置失败', status=500)


@rule_center_bp.route('/config/rollback', methods=['POST'])
@login_required
@require_permission('rule_center:write')
def rollback_config():
    """按上一发布版本回滚；写入 ROLLBACK 审计。"""
    payload = request.get_json(force=True, silent=True) or {}
    user = _current_user()
    try:
        result = get_rule_config_publish_service().rollback(
            payload.get('target'), payload.get('payload') or payload,
            user_id=user.get('user_id'), user_name=user.get('username'))
        # 回滚后目录需立即反映新态（spec §13 F-13-13）
        get_rule_catalog_service().invalidate()
        return ok(result)
    except RuleConfigNotFound as e:
        return error_response(str(e), status=404, error_code='NOT_FOUND')
    except RuleConfigError as e:
        return error_response(str(e), status=400, error_code='RULE_CONFIG_INVALID')
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to rollback rule config: %s', e)
        return error_response('回滚配置失败', status=500)


# ----------------------------------------------------------------------
# 解释 / 推导
# ----------------------------------------------------------------------

@rule_trace_bp.route('/<object_type>/rules/explain', methods=['POST'])
@login_required
def explain_rule(object_type: str):
    """单场景解释（IF-003）：default / permission / state_transition / approval /
    decision_table / decision_definition。"""
    payload = request.get_json(force=True, silent=True) or {}
    scenario = payload.get('scenario')
    if not scenario:
        return error_response('scenario 不能为空', status=400)

    try:
        from meta.core.rule_explainer import explain

        result = explain(
            object_type, scenario,
            data=payload.get('data'),
            user_id=payload.get('user_id'),
            action_id=payload.get('action_id') or 'read',
            record_id=payload.get('record_id'),
            state_field=payload.get('state_field') or 'status',
            from_state=payload.get('from_state'),
            to_state=payload.get('to_state'),
            table_code=payload.get('table_code'),
            decision_key=payload.get('decision_key'),
            customization_context=(payload.get('customization_context')
                                   or payload.get('context')),
        )
        return ok(result)
    except ValueError as e:
        return error_response(str(e), status=400)
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to explain rule for %s: %s', object_type, e)
        return error_response('规则解释失败', status=500)


@rule_trace_bp.route('/<object_type>/<record_id>/rule-trace', methods=['GET'])
@login_required
@require_permission('rule_center:trace')
def get_rule_trace(object_type: str, record_id: str):
    """单据推导链（IF-007）：返回各场景统一信封。"""
    args = request.args
    try:
        record_pk = _as_int(record_id)

        from meta.api.bo_api import _check_single_bo_in_dim_scope

        if _check_single_bo_in_dim_scope(object_type, record_pk):
            # 不暴露记录存在性（与 bo_api 单条 get 口径一致）
            return error_response('记录不存在', status=404, error_code='NOT_FOUND')

        customizing_context = None
        raw_context = (args.get('customization_context')
                       or args.get('context'))
        if raw_context:
            try:
                customizing_context = json.loads(raw_context)
            except ValueError:
                return error_response(
                    'customization_context 必须是 JSON 对象', status=400)
        result = get_rule_trace_service().build(
            object_type,
            record_id=record_pk,
            scenarios=_split_csv(args.get('scenarios')),
            dims=_dims(args),
            codes=_split_csv(args.get('codes')),
            from_state=args.get('from_state') or None,
            to_state=args.get('to_state') or None,
            customization_context=customizing_context,
        )
        return ok(result)
    except RuleTraceNotFound as e:
        return error_response(str(e), status=404, error_code='NOT_FOUND')
    except RuleTraceError as e:
        return error_response(str(e), status=400)
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to build rule trace for %s/%s: %s',
                         object_type, record_id, e)
        return error_response('生成规则推导链失败', status=500)


# ----------------------------------------------------------------------
# 参数解析（仅供本模块）
# ----------------------------------------------------------------------

def _current_user() -> dict:
    """当前登录用户（由 login_required 写入 g.current_user）。"""
    from flask import g

    return g.get('current_user') or {}


def _split_csv(value: Optional[str]):
    if not value:
        return None
    items = [item.strip() for item in str(value).split(',') if item.strip()]
    return items or None


def _as_bool(value: Optional[str]) -> Optional[bool]:
    if value is None or value == '':
        return None
    return str(value).lower() in ('1', 'true', 'yes', 'y')


def _as_int(value: Any):
    try:
        return int(value)
    except (TypeError, ValueError):
        return value


def _offset(args) -> int:
    if args.get('offset') is not None:
        return args.get('offset', 0, type=int) or 0
    page = args.get('page', 1, type=int) or 1
    page_size = args.get('page_size', 50, type=int) or 50
    return max(page - 1, 0) * page_size


def _dims(args) -> dict:
    dims = {}
    for field in DIMENSION_FIELDS:
        value = args.get(field, type=int)
        if value is not None:
            dims[field] = value
    return dims


# ----------------------------------------------------------------------
# CD-4 包交付：账本 + 导入 plan/apply
# ----------------------------------------------------------------------

_PACKAGE_ERROR_STATUS = {
    'PACKAGE_APPROVAL_REQUIRED': 403,
    'PACKAGE_LEDGER_NOT_FOUND': 404,
    'PACKAGE_LEDGER_REPLAY_CONFLICT': 409,
    'PACKAGE_CODE_EXTENSION_STAGE_PENDING': 409,
    'CUSTOMIZING_PACKAGE_SCOPE_DENIED': 403,
    'PACKAGE_INSTALLATION_NOT_FOUND': 404,
    'PACKAGE_INSTALLATION_CONFLICT': 409,
    'PACKAGE_PUSH_NOT_ALLOWED': 403,
    'PACKAGE_REVERT_APPROVAL_REQUIRED': 403,
    'PACKAGE_MIGRATION_APPROVAL_REQUIRED': 403,
    'EXTENSION_LIFECYCLE_NOT_INSTALLABLE': 409,
    'EXTENSION_MIGRATION_PLAN_REQUIRED': 409,
    'EXTENSION_VERSION_NOT_MONOTONIC': 409,
    'EXTENSION_ARTIFACT_HASH_MISMATCH': 409,
    'EXTENSION_PLATFORM_INCOMPATIBLE': 409,
}


_CLIENT_FORBIDDEN_APPROVAL_FIELDS = ('approval_env', 'approval', 'approved_env')


def _reject_client_approval_fields(payload):
    """拒绝客户端伪造审批环境字段（approval_env 只能由服务端授权解析生成）。"""
    for field in _CLIENT_FORBIDDEN_APPROVAL_FIELDS:
        if field in payload:
            logger.warning(
                '拒绝客户端提交审批字段: field=%s path=%s',
                field, request.path)
            return error_response(
                '客户端不可提交 %s 字段：审批环境由服务端授权解析生成' % field,
                error_code='data_invalid', status=400)
    return None


def _package_error_response(exc):
    status = _PACKAGE_ERROR_STATUS.get(getattr(exc, 'code', ''), 400)
    return error_response(
        getattr(exc, 'message', str(exc)), status=status)


def _strip_package_internal(result: dict) -> dict:
    out = dict(result)
    for key in ('manifest', 'baseline_manifest'):
        out.pop(key, None)
    if isinstance(out.get('plan'), dict):
        plan = dict(out['plan'])
        for key in ('manifest', 'baseline_manifest'):
            plan.pop(key, None)
        out['plan'] = plan
    return out


@rule_center_bp.route('/packages/plan', methods=['POST'])
@login_required
@require_permission('rule_center:read')
def plan_package_import():
    """包导入零写入计划：返回 plan_hash、处置预测与审批环境变量提示。"""
    payload = request.get_json(force=True, silent=True) or {}
    manifest = payload.get('manifest')
    tenant_id = payload.get('tenant_id')
    if manifest is None or tenant_id in (None, ''):
        return error_response('manifest 与 tenant_id 必填', status=400)
    try:
        result = package_delivery.get_rule_package_delivery_service(
        ).plan_import(
            manifest,
            tenant_id=tenant_id,
            env=str(payload.get('env') or 'default'),
            existing_rows=payload.get('existing_rows'),
            base_rows=payload.get('base_rows'),
            previous_version=payload.get('previous_version'),
            revert_requests=payload.get('revert_requests') or (),
            approved_reverts=payload.get('approved_reverts') or (),
            code_release_id=payload.get('code_release_id'),
            lifecycle_state=str(
                payload.get('lifecycle_state') or 'published'),
            platform_version=payload.get('platform_version'),
        )
        return ok(_strip_package_internal(result))
    except package_delivery.PackageDeliveryError as e:
        return _package_error_response(e)
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to plan package import: %s', e)
        return error_response('生成包导入计划失败', status=500)


@rule_center_bp.route('/packages/apply', methods=['POST'])
@login_required
@require_permission('rule_center:write')
def apply_package_import():
    """执行包导入 apply：环境审批闸门 → 组件级事务 → 账本幂等记录。"""
    payload = request.get_json(force=True, silent=True) or {}
    manifest = payload.get('manifest')
    tenant_id = payload.get('tenant_id')
    if manifest is None or tenant_id in (None, ''):
        return error_response('manifest 与 tenant_id 必填', status=400)
    rejected = _reject_client_approval_fields(payload)
    if rejected is not None:
        return rejected
    user = _current_user()
    try:
        result = package_delivery.get_rule_package_delivery_service(
        ).apply_import(
            manifest,
            tenant_id=tenant_id,
            env=str(payload.get('env') or 'default'),
            operator=str(payload.get('operator')
                         or user.get('username') or ''),
            user_id=user.get('user_id'), user_name=user.get('username'),
            existing_rows=payload.get('existing_rows'),
            base_rows=payload.get('base_rows'),
            previous_version=payload.get('previous_version'),
            revert_requests=payload.get('revert_requests') or (),
            approved_reverts=payload.get('approved_reverts') or (),
            approval_ref=payload.get('approval_ref'),
            change_code=payload.get('change_code'),
            code_release_id=payload.get('code_release_id'),
            lifecycle_state=str(
                payload.get('lifecycle_state') or 'published'),
            platform_version=payload.get('platform_version'),
            artifact_ref=payload.get('artifact_ref'),
        )
        return ok(_strip_package_internal(result))
    except package_delivery.PackageDeliveryError as e:
        return _package_error_response(e)
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to apply package import: %s', e)
        return error_response('执行包导入失败', status=500)


@rule_center_bp.route('/packages/export', methods=['POST'])
@login_required
@require_permission('rule_center:read')
def export_package():
    """导出指定租户配置行为 CP manifest zip（zip_base64 + sha256）。"""
    payload = request.get_json(force=True, silent=True) or {}
    required = ('package_code', 'publisher', 'version', 'tenant_id')
    missing = [field for field in required
               if payload.get(field) in (None, '')]
    if missing:
        return error_response(
            '缺少必填字段: %s' % ','.join(missing), status=400)
    try:
        result = package_delivery.get_rule_package_delivery_service(
        ).export_package(
            package_code=str(payload['package_code']),
            publisher=str(payload['publisher']),
            version=str(payload['version']),
            scope=payload.get('scope', '*'),
            tenant_id=payload['tenant_id'],
            component_kinds=payload.get('component_kinds'),
            name=payload.get('name'),
        )
        return ok(result)
    except package_delivery.PackageDeliveryError as e:
        return _package_error_response(e)
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to export package: %s', e)
        return error_response('导出包失败', status=500)


@rule_center_bp.route('/packages/deployments', methods=['GET'])
@login_required
@require_permission('rule_center:read')
def list_package_deployments():
    """查询包部署账本（显式 tenant_id/env/package_code 过滤）。"""
    args = request.args
    limit = args.get('limit', 100, type=int) or 100
    try:
        items = package_delivery.get_rule_package_delivery_service(
        ).list_deployments(
            tenant_id=args.get('tenant_id', type=int),
            env=args.get('env') or None,
            package_code=args.get('package_code') or None,
            limit=min(max(limit, 1), 500),
        )
        return ok({'items': items, 'total': len(items)})
    except package_delivery.PackageDeliveryError as e:
        return _package_error_response(e)
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to list package deployments: %s', e)
        return error_response('查询包部署账本失败', status=500)


@rule_center_bp.route(
    '/packages/deployments/<int:deployment_id>', methods=['GET'])
@login_required
@require_permission('rule_center:read')
def get_package_deployment(deployment_id: int):
    """查询单条包部署账本记录。"""
    try:
        record = package_delivery.get_rule_package_delivery_service(
        ).get_deployment(deployment_id)
        if record is None:
            return error_response(
                '包部署账本记录不存在', status=404,
                error_code='NOT_FOUND')
        return ok(record)
    except package_delivery.PackageDeliveryError as e:
        return _package_error_response(e)
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to get package deployment: %s', e)
        return error_response('查询包部署账本详情失败', status=500)


# ----------------------------------------------------------------------
# AI-L6r 扩展包安装态：查询 / 回滚 / 卸载
# ----------------------------------------------------------------------


@rule_center_bp.route('/packages/installations', methods=['GET'])
@login_required
@require_permission('rule_center:read')
def list_package_installations():
    """查询扩展包安装态（显式 tenant_id/status/package_code 过滤）。"""
    args = request.args
    limit = args.get('limit', 100, type=int) or 100
    try:
        items = package_delivery.get_rule_package_delivery_service(
        ).list_installations(
            tenant_id=args.get('tenant_id', type=int),
            status=args.get('status') or None,
            package_code=args.get('package_code') or None,
            limit=min(max(limit, 1), 500),
        )
        return ok({'items': items, 'total': len(items)})
    except package_delivery.PackageDeliveryError as e:
        return _package_error_response(e)
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to list package installations: %s', e)
        return error_response('查询扩展包安装态失败', status=500)


@rule_center_bp.route(
    '/packages/installations/<int:installation_id>', methods=['GET'])
@login_required
@require_permission('rule_center:read')
def get_package_installation(installation_id: int):
    """查询单条扩展包安装态。"""
    try:
        record = package_delivery.get_rule_package_delivery_service(
        ).get_installation(installation_id)
        if record is None:
            return error_response(
                '扩展包安装态不存在', status=404, error_code='NOT_FOUND')
        return ok(record)
    except package_delivery.PackageDeliveryError as e:
        return _package_error_response(e)
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to get package installation: %s', e)
        return error_response('查询扩展包安装态详情失败', status=500)


@rule_center_bp.route(
    '/packages/installations/<int:deployment_id>/rollback',
    methods=['POST'])
@login_required
@require_permission('rule_center:write')
def rollback_package_installation(deployment_id: int):
    """回滚扩展包安装：显式审批 revert 处置 + 安装态/账本一致更新。"""
    payload = request.get_json(force=True, silent=True) or {}
    tenant_id = payload.get('tenant_id')
    if tenant_id in (None, ''):
        return error_response('tenant_id 必填', status=400)
    rejected = _reject_client_approval_fields(payload)
    if rejected is not None:
        return rejected
    user = _current_user()
    try:
        result = package_delivery.get_rule_package_delivery_service(
        ).rollback_installation(
            deployment_id,
            tenant_id=tenant_id,
            operator=str(payload.get('operator')
                         or user.get('username') or ''),
            user_id=user.get('user_id'), user_name=user.get('username'),
            approval_ref=payload.get('approval_ref'),
            change_code=payload.get('change_code'),
            revert_requests=payload.get('revert_requests') or (),
            approved_reverts=payload.get('approved_reverts') or (),
        )
        return ok(result)
    except package_delivery.PackageDeliveryError as e:
        return _package_error_response(e)
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to rollback package installation: %s', e)
        return error_response('回滚扩展包失败', status=500)


@rule_center_bp.route(
    '/packages/installations/<int:installation_id>/uninstall',
    methods=['POST'])
@login_required
@require_permission('rule_center:write')
def uninstall_package_installation(installation_id: int):
    """卸载扩展包安装态（需 config-revert 审批，账本同步 reverted）。"""
    payload = request.get_json(force=True, silent=True) or {}
    tenant_id = payload.get('tenant_id')
    if tenant_id in (None, ''):
        return error_response('tenant_id 必填', status=400)
    rejected = _reject_client_approval_fields(payload)
    if rejected is not None:
        return rejected
    user = _current_user()
    try:
        result = package_delivery.get_rule_package_delivery_service(
        ).uninstall_installation(
            installation_id,
            tenant_id=tenant_id,
            operator=str(payload.get('operator')
                         or user.get('username') or ''),
            user_id=user.get('user_id'), user_name=user.get('username'),
            approval_ref=payload.get('approval_ref'),
            change_code=payload.get('change_code'),
        )
        return ok(result)
    except package_delivery.PackageDeliveryError as e:
        return _package_error_response(e)
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to uninstall package installation: %s', e)
        return error_response('卸载扩展包失败', status=500)


# ----------------------------------------------------------------------
# AI-L4r 主数据种子导入：独立 L4 轨（plan/apply/账本）
# ----------------------------------------------------------------------

_SEED_ERROR_STATUS = {
    'SEED_APPROVAL_REQUIRED': 403,
    'SEED_REVERT_APPROVAL_REQUIRED': 403,
    'SEED_SCOPE_DENIED': 403,
    'SEED_LEDGER_NOT_FOUND': 404,
    'SEED_LEDGER_REPLAY_CONFLICT': 409,
    'SEED_HASH_MISMATCH': 409,
}


def _seed_error_response(exc):
    status = _SEED_ERROR_STATUS.get(getattr(exc, 'code', ''), 400)
    return error_response(
        getattr(exc, 'message', str(exc)), status=status)


def _strip_seed_internal(result: dict) -> dict:
    out = dict(result)
    out.pop('digest', None)
    if isinstance(out.get('plan'), dict):
        plan = dict(out['plan'])
        plan.pop('digest', None)
        out['plan'] = plan
    return out


@rule_center_bp.route('/seeds/plan', methods=['POST'])
@login_required
@require_permission('master_data:read')
def plan_master_data_seed_import():
    """种子导入零写入计划：返回 plan_hash、处置预测与行级错误。"""
    payload = request.get_json(force=True, silent=True) or {}
    manifest = payload.get('manifest')
    rows = payload.get('rows')
    tenant_id = payload.get('tenant_id')
    if manifest is None or rows is None or tenant_id in (None, ''):
        return error_response('manifest / rows / tenant_id 必填', status=400)
    if not isinstance(rows, list):
        return error_response('rows 必须为数组', status=400)
    try:
        result = seed_import.get_master_data_seed_service().plan_import(
            manifest,
            rows,
            tenant_id=tenant_id,
            env=str(payload.get('env') or 'default'),
            existing_rows=payload.get('existing_rows'),
            revert_requests=payload.get('revert_requests') or (),
            approved_reverts=payload.get('approved_reverts') or (),
        )
        return ok(_strip_seed_internal(result))
    except seed_import.MasterDataSeedError as e:
        return _seed_error_response(e)
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to plan seed import: %s', e)
        return error_response('生成种子导入计划失败', status=500)


@rule_center_bp.route('/seeds/apply', methods=['POST'])
@login_required
@require_permission('master_data:write')
def apply_master_data_seed_import():
    """执行种子导入 apply：审批闸门 → 行级 upsert → 独立种子账本。"""
    payload = request.get_json(force=True, silent=True) or {}
    manifest = payload.get('manifest')
    rows = payload.get('rows')
    tenant_id = payload.get('tenant_id')
    if manifest is None or rows is None or tenant_id in (None, ''):
        return error_response('manifest / rows / tenant_id 必填', status=400)
    if not isinstance(rows, list):
        return error_response('rows 必须为数组', status=400)
    rejected = _reject_client_approval_fields(payload)
    if rejected is not None:
        return rejected
    user = _current_user()
    try:
        result = seed_import.get_master_data_seed_service().apply_import(
            manifest,
            rows,
            tenant_id=tenant_id,
            env=str(payload.get('env') or 'default'),
            operator=str(payload.get('operator')
                         or user.get('username') or ''),
            user_id=user.get('user_id'), user_name=user.get('username'),
            existing_rows=payload.get('existing_rows'),
            revert_requests=payload.get('revert_requests') or (),
            approved_reverts=payload.get('approved_reverts') or (),
            approval_ref=payload.get('approval_ref'),
            change_code=payload.get('change_code'),
            code_release_id=payload.get('code_release_id'),
        )
        return ok(_strip_seed_internal(result))
    except seed_import.MasterDataSeedError as e:
        return _seed_error_response(e)
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to apply seed import: %s', e)
        return error_response('执行种子导入失败', status=500)


@rule_center_bp.route('/seeds/deployments', methods=['GET'])
@login_required
@require_permission('master_data:read')
def list_master_data_seed_deployments():
    """查询种子部署账本（显式 tenant_id/env/seed_code 过滤）。"""
    args = request.args
    limit = args.get('limit', 100, type=int) or 100
    try:
        items = seed_import.get_master_data_seed_service().list_deployments(
            tenant_id=args.get('tenant_id', type=int),
            env=args.get('env') or None,
            seed_code=args.get('seed_code') or None,
            limit=min(max(limit, 1), 500),
        )
        return ok({'items': items, 'total': len(items)})
    except seed_import.MasterDataSeedError as e:
        return _seed_error_response(e)
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to list seed deployments: %s', e)
        return error_response('查询种子部署账本失败', status=500)


@rule_center_bp.route(
    '/seeds/deployments/<int:deployment_id>', methods=['GET'])
@login_required
@require_permission('master_data:read')
def get_master_data_seed_deployment(deployment_id: int):
    """查询单条种子部署账本记录（含行级结果/错误）。"""
    try:
        record = seed_import.get_master_data_seed_service().get_deployment(
            deployment_id)
        if record is None:
            return error_response(
                '种子部署账本记录不存在', status=404,
                error_code='NOT_FOUND')
        return ok(record)
    except seed_import.MasterDataSeedError as e:
        return _seed_error_response(e)
    except Exception as e:  # noqa: BLE001
        logger.exception('Failed to get seed deployment: %s', e)
        return error_response('查询种子部署账本详情失败', status=500)