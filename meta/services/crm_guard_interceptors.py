# -*- coding: utf-8 -*-
"""[2026-12-04] CRM 写前/写后守卫拦截器（spec-crm-platform §14.3 P0-08..P0-11）。

覆盖四个对象（对象级短路，其余对象零开销）:

  contact                    主联系人唯一（CONTACT_PRIMARY_CONFLICT）
  crm_opportunity            终态只读 / 阶段单步 / 金额一致性
  crm_opportunity_line       行金额计算（quantity*unit_price*(1-discount%)）
                             写后重算父单 amount = Σ line.amount
  activity                   五关联至少一个 / 归属一致 / 计划-完成时间 / 终态只读
  sales_quotation            CRM 报价链：商机存在性 / 有效报价唯一 / 金额不超商机

注册: meta/api/wiring.py::register_domain_interceptors()。
所有领域错误经 ServiceGuardInterceptor 转为 ValidationFailedError，
其 details.rule 保留领域错误码，供前端与测试断言。
"""
import logging

from meta.core.interceptors.service_guard_interceptor import (
    ServiceGuardInterceptor,
)
from meta.services.activity_service import ActivityError
from meta.services.contact_service import ContactError
from meta.services.crm_chain_rules import (
    CrmChainError,
    validate_activity_ownership,
    validate_quote_amount,
    validate_quote_opportunity,
    validate_quote_single_valid,
)
from meta.services.crm_opportunity_service import CrmOpportunityError

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------- 联系人
class ContactPrimaryGuardInterceptor(ServiceGuardInterceptor):
    """同一客商关系至多一个主联系人。"""

    objects = ('contact',)
    actions = ('crud_create', 'crud_update')
    guard_priority = 62
    error_types = (ContactError,)

    def _guard(self, context, params, old):
        from meta.services.contact_service import ContactService

        merged = dict(old)
        merged.update(params)
        if not merged.get('is_primary'):
            return
        exclude_id = context.object_id if context.action == 'crud_update' else None
        ContactService(context.data_source).assert_single_primary(
            merged.get('party_relation_id'), exclude_id)

    def after_action(self, context):
        result = getattr(context, 'result', None)
        if not (result and getattr(result, 'success', False)):
            return
        data = getattr(result, 'data', None) or {}
        params = context.params if isinstance(context.params, dict) else {}
        contact_id = (data.get('id') if isinstance(data, dict) else None)
        if contact_id in (None, ''):
            contact_id = context.object_id
        if contact_id in (None, ''):
            contact_id = params.get('id')
        if contact_id in (None, ''):
            return
        from meta.services.contact_service import ContactService

        ContactService(context.data_source).sync_person_contact(contact_id)


# ---------------------------------------------------------------- 商机
class CrmOpportunityGuardInterceptor(ServiceGuardInterceptor):
    """商机：终态只读 + 阶段单步 + 金额一致。"""

    objects = ('crm_opportunity',)
    actions = ('crud_create', 'crud_update')
    guard_priority = 62
    error_types = (CrmOpportunityError,)

    def _guard(self, context, params, old):
        from meta.services.crm_opportunity_service import (
            ensure_editable,
            validate_amount_head,
            validate_stage_change,
        )

        if context.action != 'crud_update' or context.object_id in (None, ''):
            return
        ds = context.data_source
        ensure_editable(ds, context.object_id)
        if 'stage' in params:
            validate_stage_change(
                ds, context.object_id, params.get('stage'),
                old_stage=old.get('stage'),
                has_regress_permission=self._has_regress_permission(context),
                close_reason=params.get('close_reason'),
            )
        if 'amount' in params:
            validate_amount_head(ds, context.object_id, params.get('amount'))

    @staticmethod
    def _has_regress_permission(context) -> bool:
        """阶段回退权限（无 user_id 的脚本路径按无权限处理）。"""
        user_id = getattr(context, 'user_id', None)
        if user_id in (None, ''):
            return False
        try:
            from meta.services.permission_service import PermissionService

            return PermissionService(context.data_source).has_permission(
                user_id, 'crm_opportunity:regress_stage')
        except Exception:  # noqa: BLE001 - 权限表缺失时按无权限处理
            logger.debug('regress_stage 权限查询失败', exc_info=True)
            return False


# ------------------------------------------------------- 商机明细行
class CrmOpportunityLineGuardInterceptor(ServiceGuardInterceptor):
    """行金额计算 + 写后重算父单金额。"""

    objects = ('crm_opportunity_line',)
    actions = ('crud_create', 'crud_update', 'crud_delete')
    guard_priority = 62
    error_types = ()

    def _guard(self, context, params, old):
        if context.action == 'crud_delete':
            return
        merged = dict(old)
        merged.update(params)
        if not any(key in params for key in
                   ('quantity', 'unit_price', 'discount_rate')):
            return
        quantity = merged.get('quantity')
        if quantity in (None, ''):
            return
        unit_price = float(merged.get('unit_price') or 0)
        discount = float(merged.get('discount_rate') or 0)
        params['amount'] = round(
            float(quantity) * unit_price * (1 - discount / 100.0), 2)

    def after_action(self, context):
        if not context.result or not getattr(context.result, 'success', False):
            return
        from meta.services.crm_opportunity_service import recompute_amount

        opportunity_id = self._resolve_opportunity_id(context)
        if opportunity_id in (None, ''):
            return
        recompute_amount(context.data_source, opportunity_id)

    @staticmethod
    def _resolve_opportunity_id(context):
        params = context.params if isinstance(context.params, dict) else {}
        if params.get('opportunity_id') not in (None, ''):
            return params.get('opportunity_id')
        old = dict(context.old_data or {})
        if old.get('opportunity_id') not in (None, ''):
            return old.get('opportunity_id')
        data = getattr(context.result, 'data', None) if context.result else None
        if isinstance(data, dict) and data.get('opportunity_id') not in (None, ''):
            return data.get('opportunity_id')
        return None


# ------------------------------------------------------------ CRM 报价链
class CrmQuoteChainGuardInterceptor(ServiceGuardInterceptor):
    """报价单挂接 CRM 商机时的上下游守卫。

    只有 opportunity_id 非空才生效，非 CRM 报价零影响。
    """

    objects = ('sales_quotation',)
    actions = ('crud_create', 'crud_update')
    guard_priority = 61
    error_types = (CrmChainError,)

    def _guard(self, context, params, old):
        ds = context.data_source
        validate_quote_opportunity(ds, params, old)
        validate_quote_single_valid(ds, context.object_id, params, old)
        validate_quote_amount(ds, params, old)


# ---------------------------------------------------------------- 活动
class ActivityGuardInterceptor(ServiceGuardInterceptor):
    """活动：五关联至少一个 + 时间一致性 + 终态只读。"""

    objects = ('activity',)
    actions = ('crud_create', 'crud_update')
    guard_priority = 62
    error_types = (ActivityError,)

    def _guard(self, context, params, old):
        from meta.services.activity_service import (
            ensure_editable,
            validate_refs,
            validate_times,
        )

        ds = context.data_source
        if context.action == 'crud_update' and context.object_id not in (None, ''):
            ensure_editable(ds, context.object_id)
            merged = dict(old)
            merged.update(params)
        else:
            merged = dict(params)
        validate_refs(ds, merged)
        validate_activity_ownership(ds, merged)
        validate_times(merged.get('status', 'planned'),
                       merged.get('scheduled_at'), merged.get('occurred_at'))


def register_crm_guard_interceptors(bo_framework) -> None:
    """供 wiring.register_domain_interceptors() 调用。"""
    bo_framework.register_interceptor(ContactPrimaryGuardInterceptor())
    bo_framework.register_interceptor(CrmOpportunityGuardInterceptor())
    bo_framework.register_interceptor(CrmOpportunityLineGuardInterceptor())
    bo_framework.register_interceptor(ActivityGuardInterceptor())
    bo_framework.register_interceptor(CrmQuoteChainGuardInterceptor())