# -*- coding: utf-8 -*-
"""销售订单守卫拦截器 —— 抬头 / 订单行写入的统一入口。

优先级 49（item_structure 46 / config_rule 47 / configuration 48 之后，
PersistenceInterceptor 95 之前）：
  · before_action 做写前校验（W0-R1/R2/R4/R5/R6/R8/R9/R10）；
  · after_action 做金额重算（W0-R7/R11/R12）—— 拦截器 after 为逆序执行，
    优先级 49 低于 PersistenceInterceptor 的 95，故重算时行已落库、新行 id 已回填。

受管范围：
  sales_order          —— 创建 / 更新 / 删除
  sales_order_line     —— 创建 / 更新 / 删除
  sales_order_schedule —— 创建 / 更新 / 删除（R-SCH-0 ~ R-SCH-10，
                          不参与金额 / 定价回写，只触发履约状态回写）
其余对象与动作零开销短路。

已知边界：拦截器链只覆盖 bo_api 写路径；manage_api 与 Excel 导入绕过拦截器链，
本守卫对这两条路径不生效（与 uom_conversion / payment_term 守卫同一限制）。
"""

import logging
from typing import TYPE_CHECKING

from meta.core.amount_errors import SalesOrderAmountError
from meta.core.interceptors.base import Interceptor
from meta.core.feature_flags import is_enabled
from meta.services.document_approval_gate import (
    DocumentApprovalGate,
    DocumentApprovalGateError,
    create_approval_task,
)
from meta.services.sales_contract_guard_service import (
    SalesContractGuardError,
    SalesContractGuardService,
)
from meta.services.sales_order_amount_service import (
    SalesOrderAmountService,
)
from meta.services.sales_order_fulfillment_service import (
    SalesOrderFulfillmentService,
)
from meta.services.sales_order_guard_service import (
    SalesOrderGuardError,
    SalesOrderGuardService,
)
from meta.services.sales_order_pricing_service import (
    SalesOrderPricingError,
    SalesOrderPricingService,
)

if TYPE_CHECKING:
    from meta.core.action_context import ActionContext

logger = logging.getLogger(__name__)

ORDER_OBJECT = 'sales_order'
LINE_OBJECT = 'sales_order_line'
SCHEDULE_OBJECT = 'sales_order_schedule'
_WRITE_ACTIONS = ('crud_create', 'crud_update', 'crud_delete')
_ORDER_ID_KEY = 'so_parent_order_id'
# 抬头变更触发重取价的维度（§3.7 触发时点 3）
_PRICE_HEADER_FIELDS = ('price_date', 'currency_id', 'sales_org_id', 'document_type_id')
# 行变更触发重取价的维度（§3.7 触发时点 2）
_PRICE_LINE_FIELDS = ('item_id', 'qty', 'uom_id')
# FR-014：抬头取消 → 订单行 / delivery 计划行级联
_ORDER_STATUS_CANCELLED = 'cancelled'
# Wave C T38：抬头确认 → 自动生成 billing 开票计划期次
_ORDER_STATUS_CONFIRMED = 'confirmed'
# T13b：billing 期次切新表后，通用 BO 写入口必须 fail-closed
_SPLIT_BILLING_FLAG = 'oms_split_billing'

#: 提交审批闸门（公共实现见 document_approval_gate）
_SO_APPROVAL_FLAG = 'so_approval'
_ORDER_GATE_KWARGS = {
    'line_table': 'sales_order_lines',
    'line_parent_field': 'order_id',
    'threshold_code': 'so_line_discount_threshold',
    'policy_code': 'SO_LINE_DISCOUNT',
    'policy_name': '订单行折扣/改价审批',
}


class SalesOrderGuardInterceptor(Interceptor):
    """销售订单头 / 行的守卫与金额回写。"""

    @property
    def priority(self) -> int:
        return 49

    def should_execute(self, context: 'ActionContext') -> bool:
        object_id = getattr(context.meta_object, 'id', None)
        if object_id not in (ORDER_OBJECT, LINE_OBJECT, SCHEDULE_OBJECT):
            return False
        return context.action in _WRITE_ACTIONS

    def before_action(self, context: 'ActionContext') -> None:
        guard = SalesOrderGuardService(context.data_source)
        contract_guard = SalesContractGuardService(context.data_source)
        object_id = getattr(context.meta_object, 'id', None)
        try:
            if object_id == ORDER_OBJECT:
                if context.action == 'crud_delete':
                    guard.validate_order_delete(context.object_id)
                    return
                data, old_data = self._effective_data(context)
                # TER-M3：新建订单按客户主区域带出销售区域（手工已填不覆盖）
                if context.action == 'crud_create':
                    territory = guard.territory_default(data)
                    if territory:
                        data.update(territory)
                        if isinstance(context.params, dict):
                            context.params.update(territory)
                    # 合同默认值：挂合同时带出合同级付款条件（手工已填不覆盖）
                    contract_defaults = contract_guard.order_defaults(data)
                    if contract_defaults:
                        data.update(contract_defaults)
                        if isinstance(context.params, dict):
                            context.params.update(contract_defaults)
                # W1-C：草稿期改客户即清空联系人引用与快照（联系人属旧客户）
                #   必须在快照回填之前执行：清空后无联系人可快照
                contact_clear = guard.contact_clear_on_customer_change(data, old_data)
                if contact_clear:
                    data.update(contact_clear)
                    if isinstance(context.params, dict):
                        context.params.update(contact_clear)
                # W2-D：确认动作同一请求内回填地址文本快照（只补/覆盖自地址库全文）
                snapshot = guard.snapshot_address_text(data, old_data)
                if snapshot:
                    data.update(snapshot)
                    if isinstance(context.params, dict):
                        context.params.update(snapshot)
                    # B7：确认瞬间把抬头快照逐行落到订单行（下行单据引用行级地址）
                    if context.action == 'crud_update':
                        guard.freeze_line_address_text(context.object_id, snapshot)
                # W1-C：确认动作同一请求内回填联系人姓名 / 电话快照
                contact_snapshot = guard.snapshot_contact_text(data, old_data)
                if contact_snapshot:
                    data.update(contact_snapshot)
                    if isinstance(context.params, dict):
                        context.params.update(contact_snapshot)
                # 提交审批：draft → submitted 时解析策略 / 行折扣闸门
                self._resolve_submit_approval(context, data, old_data)
                guard.validate_pair_lock(
                    data, old_data=old_data,
                    is_create=context.action == 'crud_create')
                guard.validate_order_write(
                    data, old_data=old_data,
                    is_create=context.action == 'crud_create')
                # G-2/G-3/G-4/G-6：订单与合同的一致性（无合同零开销）
                contract_guard.validate_order_write(
                    data, old_data=old_data,
                    is_create=context.action == 'crud_create')
                return

            if object_id == SCHEDULE_OBJECT:
                data, old_data = self._effective_data(context)
                self._reject_split_billing_write(data, old_data)
                if context.action == 'crud_delete':
                    guard.validate_schedule_delete(context.object_id)
                    return
                guard.validate_schedule_write(
                    data, old_data=old_data,
                    is_create=context.action == 'crud_create')
                return

            # 订单行
            if context.action == 'crud_delete':
                # 删除前先记下父单（after_action 时行已不在了）
                context.extra[_ORDER_ID_KEY] = (context.old_data or {}).get('order_id')
                guard.validate_line_delete(context.object_id)
                return

            data, old_data = self._effective_data(context)
            is_create = context.action == 'crud_create'
            # ISO：内部购销行价只读（唯一 owner = 内部 PO 行）
            guard.validate_internal_price_readonly(data, old_data)
            # ISO：内部 SO 禁止手工加行
            guard.validate_pair_lock(data, old_data=old_data, is_create=is_create)
            # E6：退货行按引用行补空字段（先于服务行默认值，后者可继续补单位）
            if is_create:
                ref_defaults = guard.return_line_defaults(data)
                if ref_defaults:
                    data.update(ref_defaults)
                    if isinstance(context.params, dict):
                        context.params.update(ref_defaults)
            # W2-A：服务行默认值（计费方式 / 资源类型 / 时长 / 时长单位）随创建写入
            if is_create:
                defaults = guard.service_line_defaults(data)
                if defaults:
                    data.update(defaults)
                    if isinstance(context.params, dict):
                        context.params.update(defaults)
            # 合同行引用取值：单位 / 单价 / 税码 / 税率（手工已填不覆盖，
            #   先于定价回写 —— params 带价即视为 manual，不会被重取价覆盖）
            contract_defaults = contract_guard.line_defaults(
                data, old_data=old_data, is_create=is_create)
            if contract_defaults:
                data.update(contract_defaults)
                if isinstance(context.params, dict):
                    context.params.update(contract_defaults)
            context.extra[_ORDER_ID_KEY] = data.get('order_id')
            guard.validate_line_write(
                data, old_data=old_data, is_create=is_create)
            # G-1/G-5/G-6/G-7/G-9：释放量 / 最小起订量 / 合同与行状态 /
            #   行类匹配（无合同行零开销）
            detach = contract_guard.validate_line_write(
                data, old_data=old_data, is_create=is_create)
            if detach:
                # OQ-4 warn：超量 → 该行脱钩为普通行（after_action 反冲释放边）
                data['contract_line_id'] = None
                for field in (contract_defaults or {}):
                    data.pop(field, None)
                if isinstance(context.params, dict):
                    context.params['contract_line_id'] = None
                    for field in (contract_defaults or {}):
                        context.params.pop(field, None)
        except (SalesOrderGuardError, SalesContractGuardError) as e:
            self._raise_validation(e)

    def after_action(self, context: 'ActionContext') -> None:
        object_id = getattr(context.meta_object, 'id', None)
        if object_id == SCHEDULE_OBJECT:
            # 计划行不参与行金额 / 定价回写，只触发履约状态派生（§4.4）
            self._after_schedule_write(context)
            return
        if object_id == ORDER_OBJECT:
            self._create_approval_task(context)
            self._after_order_write(context)
            self._after_order_cancel(context)
            self._after_order_confirm(context)
            return
        if object_id != LINE_OBJECT:
            return

        pricing = SalesOrderPricingService(context.data_source)
        self._apply_line_pricing(context, pricing)

        amount = SalesOrderAmountService(context.data_source)
        fulfill = SalesOrderFulfillmentService(context.data_source)
        try:
            line_id = context.object_id \
                if context.action in ('crud_create', 'crud_update') else None
            if line_id not in (None, ''):
                values = amount.recompute_line(line_id)
                self._merge_result(context, values)

            # Spec §14.11：释放边在金额重算之后 —— 价值合同边须携带最终净额
            # （net_amount 由 recompute_line 落库，先写边会拿到空值 → 金额不占额）
            self._after_line_contract(context)

            order_id = context.extra.get(_ORDER_ID_KEY)
            if order_id in (None, '') and context.old_data:
                order_id = context.old_data.get('order_id')
            if order_id in (None, ''):
                return
            totals = amount.recompute_order(order_id)
            self._merge_result(context, totals)

            # §4.4：订单行 status 变更 → 该 order_id 派生（行先写、抬头后写）
            if line_id not in (None, ''):
                self._merge_status(context, fulfill.recompute_line(line_id))
            fulfill.recompute_order(order_id)

            status = pricing.refresh_order_pricing_status(order_id)
            if status and context.result and context.result.data is not None:
                context.result.data['pricing_status'] = status
        except SalesOrderAmountError as e:
            self._raise_validation(e)

        self._after_line_reservation(context)

    # ---------------- 合同释放边接线 ----------------

    def _after_line_contract(self, context: 'ActionContext') -> None:
        """Spec §14.11：订单行落库后维护 contract_line_release 边。

        删除 / 取消 / 换合同行 / 改量 → 先反冲再 attach（服务内部判定），
        attach 失败仅告警（doc_flow_attach 降级口径），不阻断订单主链路。
        """
        line_id = context.object_id or (context.old_data or {}).get('id')
        if line_id in (None, ''):
            return
        try:
            SalesContractGuardService(context.data_source).sync_release_edge(
                context.action, line_id, context.old_data)
        except Exception as e:  # 释放边是附加能力，不阻断订单主流程
            logger.warning('[sales_contract] SO 行 %s 释放边同步跳过: %s',
                           line_id, e)

    # ---------------- 预留接线（INV-2） ----------------

    def _after_line_reservation(self, context: 'ActionContext') -> None:
        """订单行落库后同步库存预留；删除行按来源释放。"""
        from meta.services.inventory_reservation_service import (
            InventoryReservationService,
        )

        service = InventoryReservationService(context.data_source)
        try:
            if context.action == 'crud_delete':
                order_id = context.extra.get(_ORDER_ID_KEY) \
                    or (context.old_data or {}).get('order_id')
                service.release_by_source(
                    'sales_order', order_id, line_id=context.object_id,
                    reason='销售订单行删除')
                return
            if context.object_id in (None, ''):
                return
            service.sync_sales_order_line(context.object_id)
        except Exception as e:  # 预留是附加能力，不阻断订单主流程
            logger.warning('[inv2] SO 行 %s 预留同步跳过: %s',
                           context.object_id, e)

    # ---------------- 履约状态接线 ----------------

    def _after_schedule_write(self, context: 'ActionContext') -> None:
        """§4.4：计划行写入 → 该 line_id → 该 order_id 履约派生。"""
        line_id, order_id = self._schedule_scope(context)
        if line_id in (None, '') and order_id in (None, ''):
            return
        fulfill = SalesOrderFulfillmentService(context.data_source)
        if line_id not in (None, ''):
            fulfill.recompute_line(line_id)
        if order_id in (None, ''):
            return
        fulfill.recompute_order(order_id)

    def _after_order_cancel(self, context: 'ActionContext') -> None:
        """FR-014：抬头取消 → 未终态行 / delivery 计划行 cascade，再派生一次。"""
        if context.action != 'crud_update':
            return
        params = dict(context.params or {})
        if str(params.get('status') or '') != _ORDER_STATUS_CANCELLED:
            return
        old_status = (context.old_data or {}).get('status')
        if str(old_status or '') == _ORDER_STATUS_CANCELLED:
            return

        result = SalesOrderFulfillmentService(
            context.data_source).cascade_cancel(context.object_id)
        if result and context.result and context.result.data is not None:
            context.result.data['fulfillment_status'] = \
                result.get('fulfillment_status')

    def _after_order_confirm(self, context: 'ActionContext') -> None:
        """Wave C T38：draft → confirmed 同事务生成 billing 开票计划期次。

        生成失败抛 ValidationFailedError，整个确认动作回滚（spec §6.2）。
        """
        if context.action != 'crud_update':
            return
        params = dict(context.params or {})
        if str(params.get('status') or '') != _ORDER_STATUS_CONFIRMED:
            return
        old_status = (context.old_data or {}).get('status')
        if str(old_status or '') == _ORDER_STATUS_CONFIRMED:
            return

        from meta.services.billing_plan_service import (
            BillingPlanError,
            BillingPlanService,
        )
        try:
            created = BillingPlanService(
                context.data_source).generate_for_order(
                    context.object_id, triggered_by='confirm')
        except BillingPlanError as e:
            self._raise_validation(e)
            return
        if created and context.result and context.result.data is not None:
            context.result.data['billing_plan_created'] = created

    @staticmethod
    def _schedule_scope(context: 'ActionContext') -> tuple:
        """计划行的回写目标：删除走 old_data，其余走响应体（缺则退回入参）。"""
        data = {}
        if context.result and context.result.data:
            data = dict(context.result.data)
        if context.action == 'crud_delete':
            data.update(context.old_data or {})
        else:
            merged = dict(context.params or {})
            merged.update(data)
            data = merged
        return data.get('line_id'), data.get('order_id')

    # ---------------- 定价接线 ----------------

    def _apply_line_pricing(self, context: 'ActionContext',
                            pricing: SalesOrderPricingService) -> None:
        """按 §3.7 触发时点对行取价；手工改价只打标记不重取。"""
        line_id = context.object_id
        if line_id in (None, ''):
            return
        params = dict(context.params or {})

        if context.action == 'crud_create':
            manual = params.get('unit_price') not in (None, '')
        elif context.action == 'crud_update':
            if 'unit_price' in params and params.get('unit_price') is not None:
                pricing.mark_manual(line_id)
                return
            if not (set(params) & set(_PRICE_LINE_FIELDS)):
                return
            manual = False
        else:
            return

        if manual:
            pricing.mark_manual(line_id)
            return
        pricing.price_line(line_id)

    def _after_order_write(self, context: 'ActionContext') -> None:
        """抬头定价维度变更 → 重解析并重取全部非手工行（§3.7 触发时点 3）。"""
        if context.action != 'crud_update':
            return
        if not (set(dict(context.params or {})) & set(_PRICE_HEADER_FIELDS)):
            return

        pricing = SalesOrderPricingService(context.data_source)
        try:
            summary = pricing.reprice_order(context.object_id, force=False,
                                            strict=False)
        except SalesOrderPricingError as e:
            self._raise_validation(e)
            return
        if not summary or not context.result or context.result.data is None:
            return
        context.result.data['pricing_status'] = summary['pricing_status']
        self._merge_result(context, {
            'net_amount': summary.get('net_amount'),
            'tax_amount': summary.get('tax_amount'),
            'gross_amount': summary.get('gross_amount'),
        })

    # ---------------- 审批接线 ----------------

    def _resolve_submit_approval(self, context: 'ActionContext',
                                 data: dict, old_data) -> None:
        """draft → submitted 时解析审批：行折扣闸门优先，其次平台策略。"""
        gate = DocumentApprovalGate(context.data_source, ORDER_OBJECT,
                                    **_ORDER_GATE_KWARGS)
        record_id = context.object_id or data.get('id')
        try:
            outcome = gate.resolve_submit(record_id, data, old_data)
        except DocumentApprovalGateError as error:
            self._raise_validation(SalesOrderGuardError(
                str(error), field_name='approval_status',
                rule='SO_ERR_APPROVAL_RESOLVE'))
            return
        if not outcome:
            return
        data['approval_status'] = outcome['approval_status']
        if isinstance(context.params, dict):
            context.params['approval_status'] = outcome['approval_status']
        snapshot = outcome.get('policy_snapshot')
        if snapshot:
            extra = getattr(context, 'extra', None)
            if extra is not None:
                extra[_SO_APPROVAL_FLAG] = {
                    'record_id': record_id,
                    'policy_snapshot': snapshot,
                }

    def _create_approval_task(self, context: 'ActionContext') -> None:
        extra = getattr(context, 'extra', None) or {}
        info = extra.pop(_SO_APPROVAL_FLAG, None)
        if not info:
            return
        result = getattr(context, 'result', None)
        if result is not None and not getattr(result, 'success', True):
            return
        actor = str(getattr(context, 'user_id', '') or
                    getattr(context, 'user_name', '') or '')
        create_approval_task(context.data_source, ORDER_OBJECT,
                             info['record_id'],
                             info.get('policy_snapshot'), actor)

    # ---------------- 内部 ----------------

    @staticmethod
    def _effective_data(context: 'ActionContext') -> tuple:
        """更新可能是部分字段：与旧行合并还原「更新后的有效行」。"""
        params = dict(context.params or {})
        if context.action != 'crud_update':
            return params, context.old_data
        merged = dict(context.old_data or {})
        merged.update(params)
        return merged, context.old_data

    @staticmethod
    def _reject_split_billing_write(data, old_data) -> None:
        """flag on：billing 期次唯一 owner 是新表，旧表写入 fail-closed。"""
        if not is_enabled(_SPLIT_BILLING_FLAG):
            return
        kinds = (str((data or {}).get('schedule_kind') or ''),
                 str((old_data or {}).get('schedule_kind') or ''))
        if 'billing' not in kinds:
            return
        raise SalesOrderGuardError(
            '开票计划已迁移至 sales_order_billing_plans（oms_split_billing），'
            '请通过开票计划服务维护，禁止通用接口写 sales_order_schedules '
            '的 billing 行',
            field_name='schedule_kind', rule='SCHEDULE_BILLING_SPLIT')

    @staticmethod
    def _merge_result(context: 'ActionContext', values) -> None:
        """把重算结果并回响应体（Decimal → float，便于 JSON 序列化）。"""
        if not values or not context.result or not context.result.data:
            return
        for key, value in values.items():
            context.result.data[key] = (
                None if value is None else float(value))

    @staticmethod
    def _merge_status(context: 'ActionContext', status) -> None:
        """把履约状态（字符串）并回响应体，不走 _merge_result 的 float 转换。"""
        if status is None or not context.result or not context.result.data:
            return
        context.result.data['fulfillment_status'] = status

    @staticmethod
    def _raise_validation(error) -> None:
        from meta.core.exceptions import ValidationFailedError

        raise ValidationFailedError(
            message=str(error),
            details=[{
                'field_name': error.field_name,
                'rule': error.rule,
                'message': str(error),
                'i18n_key': '',
                'params': {},
            }],
        )
