# -*- coding: utf-8 -*-
"""bo_api 公共依赖、常量与基础辅助（T13 拆分）。"""

# -*- coding: utf-8 -*-
import logging


import os


import json


from flask import Blueprint, request, g


from meta.api._response_contract import ok, ok_message, ok_list, error_response, json_response


from meta.core.query_spec import parse_query_spec


from meta.core.permission_gate import declare_permission


# 用户输入 page_size 的上限（防止 DoS 攻击）
# 注：内部硬编码调用（如预览端点 page_size=5000）不受此限制
MAX_USER_PAGE_SIZE = 500


from meta.core.bo_framework import bo_framework, _error_to_message


from meta.core.models import registry, resolve_write_anchor, generic_api_allows, generic_api_mode_of


from meta.core.rule_provider import get_rule_provider


from meta.core.work_order_commands import WORK_ORDER_COMMANDS


from meta.services.auth_middleware import (
    login_required, get_current_user, require_permission,
    check_generic_read_permission, is_admin)


from meta.services.field_policy_engine import FieldPolicyEngine, PolicyContext, ObjectContext, UserContext


from meta.services.view_config_service import view_config_service


from meta.services.computation_service import computation_service


from meta.services import revision_service


from meta.core.revision_errors import RevisionError


from meta.services.field_masking_service import mask_record, mask_records


from meta.api._audit_helper import write_permission_config_audit


from meta.core.db_path import get_meta_db_path


from meta.core.number_sequence_engine import NumberSequenceError


from meta.core.tenant_sql_guard import apply_tenant_scope, tenant_condition


from meta.services.document_number_service import DocumentNumberError


logger = logging.getLogger(__name__)


# raw SQL 表名常量：经 apply_tenant_scope 拼接，避免常量串内直出表名
_SALES_ORDERS_TABLE = 'sales_orders'


_AUDIT_LOGS_TABLE = 'audit_logs'


_NUMBER_SEQUENCES_TABLE = 'number_sequences'


def _enrich_audit_log_items(items):
    """[FIX 2026-06-12] audit_log 列表通用 enrich.
    1. 把 extra_data 字符串解析为 extra_data_parsed (前端 deleted-data-section 用)
    2. 注入 object_type_label / field_name_label / parent_object_type_label (中英文映射)

    跟 v1 /audit/logs 接口对齐, 解决"v2 BO 列表看不到删除明细 JSON"问题.
    复用 meta.api.audit_api 的 OBJECT_TYPE_LABELS / FIELD_NAME_LABELS 映射.
    """
    if not items:
        return
    try:
        from meta.api.audit_api import (
            OBJECT_TYPE_LABELS,
            FIELD_NAME_LABELS,
            _extract_deleted_data,
        )
    except Exception as e:
        logger.warning(f"[audit_log enrich] import failed: {e}")
        return
    for item in items:
        if not isinstance(item, dict):
            continue
        # 1) extra_data 解析
        ed_raw = item.get('extra_data')
        if ed_raw and not item.get('extra_data_parsed'):
            item['extra_data_parsed'] = _extract_deleted_data(ed_raw)
        # 2) label 注入
        ot = item.get('object_type', '') or ''
        fn = item.get('field_name', '') or ''
        pot = item.get('parent_object_type', '') or ''
        if ot and not item.get('object_type_label'):
            item['object_type_label'] = OBJECT_TYPE_LABELS.get(ot, ot)
        if fn and not item.get('field_name_label'):
            item['field_name_label'] = FIELD_NAME_LABELS.get(fn, fn)
        if pot and not item.get('parent_object_type_label'):
            item['parent_object_type_label'] = OBJECT_TYPE_LABELS.get(pot, pot)


def _set_user_context():
    try:
        current_user = get_current_user()
        if current_user:
            bo_framework.set_user_context(
                user_id=current_user.get('user_id') or current_user.get('id'),
                user_name=current_user.get('username') or current_user.get('display_name'),
                ip_address=request.remote_addr,
            )
    except Exception:
        pass


def _get_bo():
    _set_user_context()
    return bo_framework


def _messages_from_errors(errors) -> list:
    """把 BO 结果错误映射为统一 Message DTO（FR-14），与记录侧口径一致。"""
    return [m for m in (_error_to_message(err) for err in (errors or [])) if m]


_data_source = None


def _extract_assoc_query_params(args):
    """从 request.args 中提取关联查询的过滤/排序/搜索参数（FR-006 统一解析）。

    返回 (filters, ordering, search)：
    - filters: dict，key 为字段名（含 __in/__like/__gte/__lte/_start/_end 后缀），
               value 为标量或字符串
    - ordering: 字符串（可能为 '-field' 形式），空字符串表示未指定
    - search: 搜索关键词字符串
    """
    spec = parse_query_spec(args)
    filters = {k: v for k, v in spec.raw_filters.items()
               if not k.startswith('filters[') and k != 'filters'}
    return filters, spec.ordering, spec.search


def _get_data_source():
    """平台 BO 的默认数据源，但**优先返回请求绑定的应用库**（§6.5.3 改动 3）。

    应用 BO（如 `greeting`）同样由本模块的 `/api/v2/bo/<object_type>` 提供，
    归属靠 `app_registry` 的注册期映射推断、由 `server.py` 的 `before_request`
    完成绑定。未绑定（平台请求 / `APP_DB_ROUTING=0`）→ 平台库，行为不变。
    """
    # [P2 批 51] 平台默认库统一走平台数据源抽象（PG 等多后端下跟随当前平台库）；
    # SQLite 生产/测试回落到 meta 库，与旧逻辑等价。
    from meta.core.datasource import get_platform_data_source, resolve_data_source
    return resolve_data_source(get_platform_data_source())


def _validate_value_helps(object_type: str, data: dict, mode: str = 'create') -> list:
    """写入口校验（manage_api / bo_api / Excel 批量共用同一判据）。

    判据解释在 `meta.core.value_help_accessor`，这里只负责定位对象与数据源。
    视图面写入会转发到锚对象执行，因此按锚对象的字段声明校验。
    [DP-05 2026-11-22] 追加 YAML `validations:` 声明校验；未声明零影响。
    """
    from meta.core.value_help_accessor import validate_value_helps

    meta_obj = registry.get(object_type)
    if meta_obj is None:
        return []
    anchor = resolve_write_anchor(meta_obj) or meta_obj
    errors = validate_value_helps(_get_data_source(), anchor, data)
    from meta.core.record_validations import validate_record
    errors.extend(validate_record(anchor, data, mode=mode,
                                  data_source=_get_data_source()))
    # [H4] 配置类 JSON 字段结构契约（methods/ot_rates/pattern_json 等）
    from meta.core.json_contract import validate_object_json
    errors.extend(validate_object_json(
        getattr(anchor, 'name', object_type), data, _get_data_source()))
    return errors


# ── CRUD ──

SALES_ORDER_OBJECT = 'sales_order'


PURCHASE_ORDER_OBJECT = 'purchase_order'


RECEIPT_OBJECT = 'receipt'


VENDOR_INVOICE_OBJECT = 'vendor_invoice'


# [P1 2026-11-06] 取号绑定改由元数据 `document.number_field` 解析
# （见 DocumentNumberService.resolve_document_numbering），不再维护对象白名单。


def _same_value(a, b) -> bool:
    """宽松比较：空值等同；数字/文本按字符串比对（库内可能有文本存储）。"""
    if a in (None, '') and b in (None, ''):
        return True
    return str(a).strip() == str(b).strip()


def _apply_create_defaults(object_type: str, data: dict) -> dict:
    """[DP-03 2026-11-22] 优先按 YAML `defaults:` 声明补默认值。

    声明了 defaults 的对象走通用解析器（来源算法见
    meta/services/default_resolvers.py）；未声明的对象原样返回。
    """
    meta_obj = registry.get(object_type)
    if meta_obj is None or not getattr(meta_obj, 'defaults', None):
        return data
    try:
        from meta.services import default_resolvers  # noqa: F401 - 触发来源注册
        from meta.core.defaults_resolver import apply_defaults
        return apply_defaults(
            meta_obj, data, mode='create', data_source=_get_data_source())
    except Exception as e:
        # 默认值解析失败不阻断保存（与存量实现一致）
        logger.warning('[bo_api] 创建期默认值解析失败（不阻断保存）: %s', e)
        return data


def _reapply_declared_defaults(object_type: str, obj_id, data: dict):
    """[DP-03B 2026-11-22] 声明驱动的更新期默认值重算。

    返回 None 表示该对象未声明 defaults，调用方回退存量逻辑。
    判定口径与旧实现一致：触发器确实变化、调用方未显式给值、现值仍等于
    变更前解析结果，三者同时成立才改写；解析为空写 None。
    """
    meta_obj = registry.get(object_type)
    decls = list(getattr(meta_obj, 'defaults', None) or ())
    if not decls:
        return None
    if object_type != SALES_ORDER_OBJECT:
        return data  # 目前仅销售订单有更新期重算语义

    triggers = {t for decl in decls for t in (decl.get('triggers') or ())}
    payload = dict(data)
    if not any(t in payload for t in triggers):
        return payload

    ds = _get_data_source()
    try:
        rows = ds.query(*apply_tenant_scope(
            f'SELECT * FROM {_SALES_ORDERS_TABLE} WHERE id = ?',
            [obj_id], _SALES_ORDERS_TABLE, data_source=ds))
    except Exception as e:
        logger.warning('[bo_api] 读取订单现值失败（不重算默认值）: %s', e)
        return payload
    if not rows:
        return payload

    current = rows[0]
    if not any(t in payload and not _same_value(payload.get(t), current.get(t))
               for t in triggers):
        return payload

    from meta.services import default_resolvers  # noqa: F401 - 触发来源注册
    from meta.core.defaults_resolver import apply_defaults
    return apply_defaults(meta_obj, payload, current=current, mode='update',
                          data_source=ds)


def _allocate_document_no(object_type: str, data: dict) -> dict:
    """单据编号：按单据类型指向的序列取号（销售订单 / 采购订单 / 收货单）。

    取号必须独立成事务（NumberSequenceEngine.allocate 的硬约束：嵌入调用方
    事务会退化为「锁持有到 COMMIT + 回滚把号一并回滚」），而 BOFramework 对
    crud_create 自动包裹事务 ⇒ 只能在 API 层、进入 `bo.create()` 之前完成。

    已带单号、或缺少单据类型/单据日期时不取号，交由字段必填校验兜底；
    单据类型未挂序列（number_sequence_id 为空）时同样不取号。
    """
    from meta.services.document_number_service import (
        DocumentNumberService, resolve_document_numbering)

    config = resolve_document_numbering(object_type)
    if config is None:
        return data
    no_field = config['no_field']

    # [CRM 2026-12-04] created_at 由 audit_aspect 在持久化阶段自动填充，
    # 晚于取号；此处以当前时间兜底，保证日期型编号可正常生成。
    date_field = config.get('date_field')
    if date_field == 'created_at' and not data.get(date_field):
        from datetime import datetime as _dt
        data = dict(data)
        data[date_field] = _dt.now().strftime('%Y-%m-%d %H:%M:%S')

    service = DocumentNumberService(_get_data_source())
    # [T6.1 2026-11-06] 调用方自带单号时补齐校验（格式 / 起始值 / 位数 / 唯一性）：
    # 原实现直接跳过取号，等于绕过全部编号约束。
    if data.get(no_field):
        service.validate_external_number(object_type, data[no_field], data)
        return data

    allocated = service.allocate_for(object_type, data)
    if not allocated:
        return data

    payload = dict(data)
    payload[no_field] = allocated
    logger.info('[bo_api] allocated %s=%s (type=%s)', no_field, allocated,
                data.get('document_type_id'))
    return payload


def _get_current_user_safe():
    try:
        from flask import g
        return g.get('current_user') if hasattr(g, 'current_user') else None
    except Exception:
        return None


def _current_user_roles() -> list:
    """[S7.2 2026-11-06] 当前用户的权限集 code 列表，供字段策略角色规则求值。

    优先用会话里已解析的 roles；否则按 org_members → org_permission_sets →
    permission_sets.code 反查（与 data_permission 同源）。任何异常返回空列表，
    保证「无角色信息 = 无意见」，不阻断读路径。
    """
    user = _get_current_user_safe()
    if not isinstance(user, dict):
        return []
    roles = user.get('roles')
    if isinstance(roles, list) and roles:
        return [str(r) for r in roles]
    user_id = user.get('user_id') or user.get('id')
    if user_id is None:
        return []
    try:
        ds = _get_data_source()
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
            """SELECT DISTINCT ps.code
               FROM permission_sets ps
               JOIN org_permission_sets gr ON gr.permission_set_id = ps.id
               JOIN org_members ugm ON gr.org_id = ugm.org_id
               WHERE ugm.user_id = ?""" + extra,
            [user_id] + gr_params + ugm_params
        )
        return [str(row[0]) for row in cursor.fetchall() if row[0]]
    except Exception as exc:
        logger.debug(f'[_current_user_roles] resolve failed: {exc}')
        return []


def _data_source_default():
    """兼容旧调用方 — 直接用 _get_data_source()."""
    return _get_data_source()


# ───────────────────────────────────────────
# [B1-2 2026-11-13] 动作可用性 / 条件求值下沉
# 前端不再本地求值 permission / condition，统一由后端返回判定结果。
# 必须放在 '/<object_type>/<path:obj_id>' 之前，否则被贪婪匹配吞掉。
# ───────────────────────────────────────────

def _eval_permission_checker(user_id):
    """构造动作权限检查器（fail-closed：无用户 / 服务异常 / 检查异常一律 False）。"""
    if user_id is None:
        return lambda _code: False
    try:
        from meta.services.permission_service import PermissionService
        service = PermissionService(_get_data_source())
    except Exception as exc:
        logger.warning('[bo_api] 权限服务初始化失败，动作权限检查 fail-closed: %s', exc)
        return lambda _code: False

    def _check(code):
        try:
            return bool(service.has_permission(user_id, code))
        except Exception as exc:
            logger.warning('[bo_api] 权限检查异常，动作 fail-closed（%s）: %s', code, exc)
            return False

    return _check


def _eval_condition_evaluator():
    """构造条件评估器（fail-closed：评估异常一律 False）。"""
    from meta.core.condition_evaluator import ConditionEvaluator
    evaluator = ConditionEvaluator()

    def _evaluate(condition, record=None):
        try:
            return bool(evaluator.evaluate(
                condition, {'self': record} if record is not None else None))
        except Exception as exc:
            logger.warning('[bo_api] 条件求值异常，动作 fail-closed: %s', exc)
            return False

    return _evaluate


def _load_eval_records(meta_obj, ids):
    """按 ids 读取记录（per-record 条件求值用）；失败返回空映射 → 条件 fail-closed。"""
    if not ids:
        return {}
    table_name = getattr(meta_obj, 'table_name', None)
    if not table_name:
        return {}
    try:
        rows = _get_data_source().find(table_name, {'id__in': list(ids)})
    except Exception as exc:
        logger.warning('[bo_api] 动作评估读取记录失败，条件 fail-closed: %s', exc)
        return {}
    return {str(row.get('id')): row for row in rows if isinstance(row, dict)}


__all__ = [n for n in dir() if not n.startswith("__")]
