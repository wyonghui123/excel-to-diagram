# -*- coding: utf-8 -*-
"""销售报价单守卫拦截器 —— 报价头 / 报价行写入的统一入口。

优先级 47（早于 sales_contract 48 / sales_order 49，PersistenceInterceptor 95 之前）：
  · before_action 做写前校验、默认值补齐、lazy 过期与提交审批解析；
  · after_action 做行取价、行金额、抬头汇总与定价状态回写（after 逆序执行，
    95 的持久化先完成，故报价行 id / 金额均已落库）。

受管范围：
  sales_quotation       —— 创建 / 更新 / 删除
  sales_quotation_line  —— 创建 / 更新 / 删除

审批接线：
  draft → submitted 时解析平台审批策略（DocumentApprovalResolver）：
    命中 → approval_status=pending（status 仍为 submitted，报价已发出）；
    未命中 → approval_status=not_required。
  接受（submitted → accepted）由守卫校验 approval_status ∈ {not_required, approved}。
  撤回（submitted → draft）把 approval_status 复位为 not_required（R-SQ-17）。

已知边界：只覆盖 bo_api 写路径；manage_api / Excel 导入绕过本守卫。
"""

import logging
from typing import TYPE_CHECKING

from meta.core.approval_status import (
    APPROVAL_APPROVED as _APPROVAL_APPROVED,
    APPROVAL_NOT_REQUIRED as _APPROVAL_NOT_REQUIRED,
    STATUS_SUBMITTED as _STATUS_SUBMITTED,
)
from meta.core.exceptions import ValidationFailedError
from meta.core.interceptors.base import Interceptor
from meta.services.document_approval_gate import (
    DocumentApprovalGate,
    DocumentApprovalGateError,
    create_approval_task,
)
from meta.services.sales_order_amount_service import SalesOrderAmountError
from meta.services.sales_quotation_amount_service import (
    SalesQuotationAmountService,
)
from meta.services.sales_quotation_guard_service import (
    LINE_OBJECT,
    QUOTE_OBJECT,
    SalesQuotationGuardError,
    SalesQuotationGuardService,
)
from meta.services.sales_quotation_pricing_service import (
    SalesQuotationPricingService,
)

if TYPE_CHECKING:
    from meta.core.action_context import ActionContext

logger = logging.getLogger(__name__)

_WRITE_ACTIONS = ('crud_create', 'crud_update', 'crud_delete')

_APPROVAL_FLAG = 'sq_approval'
_STATUS_DRAFT = 'draft'
_STATUS_ACCEPTED = 'accepted'

#: [CPQ T6] 行折扣/改价审批闸门（公共实现见 document_approval_gate）
_QUOTE_GATE_KWARGS = {
    'line_table': 'sales_quotation_lines',
    'line_parent_field': 'quote_id',
    'threshold_code': 'sq_line_discount_threshold',
    'policy_code': 'SQ_LINE_DISCOUNT',
    'policy_name': '报价行折扣/改价审批',
    'override_sql': "is_price_override = 1 OR price_source = 'manual'",
}

#: 抬头变更触发重取价的维度（§6.2：「草稿保存行」；抬头维度变化时整单重取）
_PRICE_HEADER_FIELDS = ('price_date', 'currency_id', 'sales_org_id',
                        'document_type_id')
#: 行变更触发重新取价的维度
_PRICE_LINE_FIELDS = ('item_id', 'qty', 'uom_id')
#: 行删除时记录父单，供 after_action 汇总
_QUOTE_ID_KEY = 'sq_parent_quote_id'


class SalesQuotationGuardInterceptor(Interceptor):
    """销售报价单头 / 行不变量守卫与取价金额接线。"""

    @property
    def priority(self) -> int:
        return 47

    def should_execute(self, context: 'ActionContext') -> bool:
        object_id = getattr(context.meta_object, 'id', None)
        if object_id not in (QUOTE_OBJECT, LINE_OBJECT):
            return False
        return context.action in _WRITE_ACTIONS

    # ------------------------------------------------------------------
    # before
    # ------------------------------------------------------------------
    def before_action(self, context: 'ActionContext') -> None:
        object_id = getattr(context.meta_object, 'id', None)
        guard = SalesQuotationGuardService(context.data_source)
        try:
            if object_id == QUOTE_OBJECT:
                self._before_quote(context, guard)
                return
            self._before_line(context, guard)
        except SalesQuotationGuardError as error:
            self._raise_validation(error)

    def _before_quote(self, context, guard) -> None:
        if context.action == 'crud_delete':
            guard.validate_delete(context.object_id)
            return

        is_create = context.action == 'crud_create'
        data, old_data = self._effective_data(context)

        # R-SQ-7：提交过期单 → 先落 expired，再拒绝提交
        if (not is_create
                and str(data.get('status') or '') == _STATUS_SUBMITTED
                and str((old_data or {}).get('status') or '') != _STATUS_SUBMITTED):
            if guard.expire_if_stale(context.object_id):
                raise SalesQuotationGuardError(
                    '报价已过期，不能提交；请先延期', 'valid_to',
                    'SQ_ERR_QUOTE_EXPIRED', context.object_id)

        if is_create:
            data = guard.header_defaults(data)
        else:
            # 更新时只补缺失默认值，不重置已填有效期
            data = guard.header_defaults(data) if not data.get('valid_to') else dict(data)

        # 提交审批解析：draft/expired → submitted
        self._resolve_submit_approval(context, data, old_data)

        # 撤回：submitted → draft 复位审批缓存（R-SQ-17）
        if (not is_create
                and str((old_data or {}).get('status') or '') == _STATUS_SUBMITTED
                and str(data.get('status') or '') == _STATUS_DRAFT
                and str(data.get('approval_status') or '') != _APPROVAL_APPROVED):
            data['approval_status'] = _APPROVAL_NOT_REQUIRED

        merged = guard.validate_header_write(
            data, old=old_data, quote_id=context.object_id)
        self._sync_params(context, {
            key: merged[key] for key in
            ('quote_date', 'valid_to', 'price_date', 'status',
             'approval_status', 'pricing_status', 'revision_no')
            if key in merged
        })

    def _before_line(self, context, guard) -> None:
        if context.action == 'crud_delete':
            old_data = dict(context.old_data or {})
            context.extra[_QUOTE_ID_KEY] = old_data.get('quote_id')
            guard.validate_line_delete(context.object_id)
            return

        is_create = context.action == 'crud_create'
        data, old_data = self._effective_data(context)

        quote_id = data.get('quote_id') or (old_data or {}).get('quote_id')
        if quote_id in (None, ''):
            raise SalesQuotationGuardError(
                '报价行必须挂在一张报价单上', 'quote_id', 'SQ_ERR_QUOTE_REQUIRED')
        context.extra[_QUOTE_ID_KEY] = quote_id

        # 惰性过期：报价已提交且过期 → 落 expired 并拒绝行写入
        if guard.expire_if_stale(quote_id):
            raise SalesQuotationGuardError(
                '报价已过期，不能修改行；请先延期', 'quote_id',
                'SQ_ERR_QUOTE_EXPIRED', quote_id)

        if is_create:
            data = guard.line_defaults(data)
            if not data.get('line_no'):
                data['line_no'] = guard.next_line_no(quote_id)
        if not data.get('line_type_id'):
            resolved = guard.resolve_line_type(data)
            if resolved in (None, ''):
                raise SalesQuotationGuardError(
                    '无法确定报价行类型：物料主数据缺失且单据类型未配默认行类型',
                    'line_type_id', 'SQ_ERR_LINE_TYPE_REQUIRED', quote_id)
            data['line_type_id'] = resolved

        # 手工价标记：入参显式带 unit_price 且未声明 price_source
        if 'unit_price' in data and data.get('unit_price') not in (None, '') \
                and not data.get('price_source'):
            data['price_source'] = 'manual'

        # [CPQ T6] 改价标记：用户显式提交 unit_price 或声明手工价 → 置标记
        #   取价服务直写 unit_price 不走本拦截器，故参数里出现 unit_price 即人工改价
        if ('unit_price' in dict(context.params or {})
                and dict(context.params or {}).get('unit_price') not in (None, '')):
            data['is_price_override'] = True
        if data.get('price_source') == 'manual':
            data['is_price_override'] = True

        guard.validate_line_write(data, old=old_data)
        self._sync_params(context, {
            key: data[key] for key in
            ('line_no', 'line_type_id', 'price_source', 'status',
             'price_transfer_mode', 'is_price_override',
             'net_amount', 'tax_amount', 'gross_amount')
            if key in data
        })

    # ------------------------------------------------------------------
    # after
    # ------------------------------------------------------------------
    def after_action(self, context: 'ActionContext') -> None:
        object_id = getattr(context.meta_object, 'id', None)
        if object_id == QUOTE_OBJECT:
            self._after_quote(context)
            return
        if object_id == LINE_OBJECT:
            self._after_line(context)

    def _after_quote(self, context) -> None:
        self._create_approval_task(context)
        # 抬头定价维度变化 → 重取全部非手工行（仅草稿）
        if context.action != 'crud_update':
            return
        if not (set(dict(context.params or {})) & set(_PRICE_HEADER_FIELDS)):
            return
        pricing = SalesQuotationPricingService(context.data_source)
        amount = SalesQuotationAmountService(context.data_source)
        quote_id = context.object_id
        for line in pricing._lines_for_order(quote_id):
            if line.get('price_source') == 'manual':
                continue
            try:
                pricing.price_line(line.get('id'))
            except Exception as error:  # noqa: BLE001 - 单行取价失败不阻断保存
                logger.warning('[sales_quotation] 行 %s 重取价失败: %s',
                               line.get('id'), error)
        status = pricing.refresh_quote_pricing_status(quote_id)
        totals = None
        try:
            totals = amount.recompute_order(quote_id)
        except Exception as error:  # noqa: BLE001
            logger.warning('[sales_quotation] 抬头金额重算失败: %s', error)
        self._merge_result(context, totals)
        if status and context.result and context.result.data is not None:
            context.result.data['pricing_status'] = status

    def _after_line(self, context) -> None:
        pricing = SalesQuotationPricingService(context.data_source)
        amount = SalesQuotationAmountService(context.data_source)
        try:
            line_id = context.object_id \
                if context.action in ('crud_create', 'crud_update') else None
            if line_id not in (None, ''):
                line = pricing._load_line(line_id)
                if line and line.get('price_source') != 'manual':
                    if context.action == 'crud_create':
                        pricing.price_line(line_id)
                    elif set(dict(context.params or {})) & set(_PRICE_LINE_FIELDS):
                        pricing.price_line(line_id)
                values = amount.recompute_line(line_id)
                self._merge_result(context, values)

            quote_id = context.extra.get(_QUOTE_ID_KEY)
            if quote_id in (None, '') and context.old_data:
                quote_id = context.old_data.get('quote_id')
            if quote_id in (None, ''):
                return

            totals = amount.recompute_order(quote_id)
            self._merge_result(context, totals)
            status = pricing.refresh_quote_pricing_status(quote_id)
            if status and context.result and context.result.data is not None:
                context.result.data['pricing_status'] = status
        except SalesOrderAmountError as error:
            self._raise_validation(error)
        except Exception as error:  # noqa: BLE001 - 取价失败不阻断草稿保存
            logger.warning('[sales_quotation] 行后处理失败: %s', error)

    # ------------------------------------------------------------------
    # 审批接线
    # ------------------------------------------------------------------
    def _resolve_submit_approval(self, context, data, old_data) -> None:
        gate = DocumentApprovalGate(context.data_source, QUOTE_OBJECT,
                                    **_QUOTE_GATE_KWARGS)
        record_id = context.object_id or data.get('id')
        try:
            outcome = gate.resolve_submit(record_id, data, old_data)
        except DocumentApprovalGateError as error:
            self._raise_validation(SalesQuotationGuardError(
                str(error), field_name='approval_status',
                rule='SQ_ERR_APPROVAL_RESOLVE'))
            return
        if not outcome:
            return
        data['approval_status'] = outcome['approval_status']
        snapshot = outcome.get('policy_snapshot')
        if snapshot:
            extra = getattr(context, 'extra', None)
            if extra is not None:
                extra[_APPROVAL_FLAG] = {
                    'record_id': record_id,
                    'policy_snapshot': snapshot,
                }

    def _create_approval_task(self, context) -> None:
        extra = getattr(context, 'extra', None) or {}
        info = extra.pop(_APPROVAL_FLAG, None)
        if not info:
            return
        result = getattr(context, 'result', None)
        if result is not None and not getattr(result, 'success', True):
            return
        actor = str(getattr(context, 'user_id', '') or
                    getattr(context, 'user_name', '') or '')
        create_approval_task(context.data_source, QUOTE_OBJECT,
                             info['record_id'],
                             info.get('policy_snapshot'), actor)

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------
    @staticmethod
    def _effective_data(context) -> tuple:
        params = dict(context.params or {})
        if context.action != 'crud_update':
            return params, context.old_data
        merged = dict(context.old_data or {})
        merged.update(params)
        return merged, context.old_data

    @staticmethod
    def _sync_params(context, values) -> None:
        if not values:
            return
        if isinstance(context.params, dict):
            context.params.update(values)

    @staticmethod
    def _merge_result(context, values) -> None:
        if not values or not context.result or not context.result.data:
            return
        for key, value in values.items():
            context.result.data[key] = (
                None if value is None else float(value))

    @staticmethod
    def _raise_validation(error) -> None:
        raise ValidationFailedError(
            message=str(error),
            details=[{
                'field_name': getattr(error, 'field_name', None),
                'rule': getattr(error, 'rule', 'SQ_ERR_GUARD'),
                'message': str(error),
                'i18n_key': '',
                'params': {},
            }],
        )
