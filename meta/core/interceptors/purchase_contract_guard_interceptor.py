# -*- coding: utf-8 -*-
"""采购合同守卫拦截器 —— 合同头 / 行 + 采购订单侧合同释放的统一入口。

优先级 48（早于 PurchaseOrderGuardInterceptor 50 与 PersistenceInterceptor 95）：
  · before_action 做写前校验 / 默认值回填（Spec §7.1 C-PC-* / §7.2 G-PC-*）；
  · after_action 补建审批待办（D5）与维护 `purchase_contract_line_release` 释放边。

受管范围：
  purchase_contract       —— 创建 / 更新（C-PC-1~6 / 9 / 12 / 14~16）/ 删除（G-PC-8）
  purchase_contract_line  —— 创建 / 更新 / 删除（C-PC-7~11 / 13 / 15）
  purchase_order          —— 合同默认值 + G-PC-2/3/4/6/13（无 contract_id 零开销）
  purchase_order_line     —— G-PC-1/2/5/6/7/9/11~14（无 contract_line_id 零开销）

审批接线（D5，与销售合同逐条对称）：
  draft→active 与 closed→active 时先解析平台审批策略。
  命中 → approval_status=pending，且本次不推进状态（保持当前状态，待审批），
  after 建 tasks(type=approval) 待办；未命中 → approval_status=not_required 直通。

已知边界：拦截器链只覆盖 bo_api 写路径；manage_api 与 Excel 导入绕过本守卫。
"""

import logging
from typing import TYPE_CHECKING

from meta.core.approval_status import (
    APPROVAL_APPROVED as _APPROVAL_APPROVED,
    APPROVAL_NOT_REQUIRED as _APPROVAL_NOT_REQUIRED,
    APPROVAL_PENDING as _APPROVAL_PENDING,
)
from meta.core.exceptions import ValidationFailedError
from meta.core.interceptors.base import Interceptor
from meta.services.approval_task_service import ApprovalTaskService
from meta.services.document_approval_service import DocumentApprovalResolver
from meta.services.purchase_contract_guard_service import (
    CONTRACT_LINE_OBJECT,
    CONTRACT_OBJECT,
    ORDER_LINE_OBJECT,
    ORDER_OBJECT,
    PurchaseContractGuardError,
    PurchaseContractGuardService,
    SCHEDULE_OBJECT,
    STATUS_ACTIVE,
    STATUS_CLOSED,
    STATUS_DRAFT,
)

if TYPE_CHECKING:
    from meta.core.action_context import ActionContext

logger = logging.getLogger(__name__)

_WRITE_ACTIONS = ('crud_create', 'crud_update', 'crud_delete')

#: 提交审批解析结果（after 侧据此建待办）
_APPROVAL_FLAG = 'pc_approval'


class PurchaseContractGuardInterceptor(Interceptor):
    """采购合同头 / 行不变量 + 采购订单合同释放守卫。"""

    @property
    def priority(self) -> int:
        return 48

    def should_execute(self, context: 'ActionContext') -> bool:
        object_id = getattr(context.meta_object, 'id', None)
        if object_id not in (CONTRACT_OBJECT, CONTRACT_LINE_OBJECT,
                             SCHEDULE_OBJECT, ORDER_OBJECT, ORDER_LINE_OBJECT):
            return False
        return context.action in _WRITE_ACTIONS

    def before_action(self, context: 'ActionContext') -> None:
        object_id = getattr(context.meta_object, 'id', None)
        guard = PurchaseContractGuardService(context.data_source)
        try:
            if object_id == CONTRACT_OBJECT:
                if context.action == 'crud_delete':
                    guard.validate_contract_delete(context.object_id)
                    return
                if context.action == 'crud_update':
                    self._resolve_submit_approval(context)
                data, old_data = self._effective_data(context)
                guard.validate_contract_write(
                    data, old_data=old_data,
                    is_create=context.action == 'crud_create')
                # 激活快照 over_release_mode 可能由守卫写入，需回填到写入口径
                self._sync_params(context, data, old_data, ('over_release_mode',))
                return

            if object_id == CONTRACT_LINE_OBJECT:
                if context.action == 'crud_delete':
                    old_data = dict(context.old_data or {})
                    guard.validate_contract_line_write(
                        old_data, old_data=old_data, is_create=False)
                    return
                data, old_data = self._effective_data(context)
                # 行类型必填无默认 → 创建时按「单据类型 × 物料组」兜底解析
                if context.action == 'crud_create' and not data.get('line_type_id'):
                    line_type_id = guard.default_line_type_id(
                        data.get('contract_id'), data.get('item_group_id'))
                    if line_type_id is None:
                        raise ValidationFailedError(
                            message='无法确定合同行类型：请检查类型字典 PC 的默认行类型 '
                                    '或行类型分配配置',
                            details=[{
                                'field_name': 'line_type_id',
                                'rule': 'line_type_missing',
                                'message': '合同行类型解析失败',
                                'i18n_key': '',
                                'params': {},
                            }],
                        )
                    data['line_type_id'] = line_type_id
                    context.params['line_type_id'] = line_type_id
                guard.validate_contract_line_write(
                    data, old_data=old_data,
                    is_create=context.action == 'crud_create')
                return

            if object_id == SCHEDULE_OBJECT:
                if context.action == 'crud_delete':
                    return  # 删除期次无额外限制（G-PC-10）
                data, old_data = self._effective_data(context)
                guard.validate_schedule_write(
                    data, old_data=old_data,
                    is_create=context.action == 'crud_create')
                return

            if object_id == ORDER_OBJECT:
                if context.action == 'crud_delete':
                    return
                data, old_data = self._effective_data(context)
                if context.action == 'crud_create':
                    defaults = guard.order_defaults(data)
                    if defaults:
                        data.update(defaults)
                        self._apply_params(context, defaults)
                guard.validate_order_write(
                    data, old_data=old_data,
                    is_create=context.action == 'crud_create')
                return

            # 采购订单行
            if context.action == 'crud_delete':
                return
            data, old_data = self._effective_data(context)
            is_create = context.action == 'crud_create'
            defaults = guard.line_defaults(
                data, old_data=old_data, is_create=is_create)
            if defaults:
                data.update(defaults)
                self._apply_params(context, defaults)
            detach = guard.validate_line_write(
                data, old_data=old_data, is_create=is_create)
            if detach:
                # warn 模式超量 → 该行脱钩为普通行（after_action 反冲释放边）
                data['contract_line_id'] = None
                for field in defaults:
                    data.pop(field, None)
                self._apply_params(context, {'contract_line_id': None})
                if isinstance(context.params, dict):
                    for field in defaults:
                        context.params.pop(field, None)
        except PurchaseContractGuardError as e:
            self._raise_validation(e)

    def after_action(self, context: 'ActionContext') -> None:
        object_id = getattr(context.meta_object, 'id', None)
        if object_id == CONTRACT_OBJECT:
            self._create_approval_task(context)
            return
        if object_id != ORDER_LINE_OBJECT:
            return
        self._sync_release_edge(context)

    # ---------------- 审批接线（D5） ----------------

    def _resolve_submit_approval(self, context: 'ActionContext') -> None:
        """推进 active 时解析审批策略：命中置 pending 并保持当前状态，after 建任务。"""
        params = dict(context.params or {})
        old = dict(context.old_data or {})
        if str(params.get('status') or '').strip().lower() != STATUS_ACTIVE:
            return
        old_status = str(old.get('status') or STATUS_DRAFT).strip().lower()
        # draft→active（首次生效）/ closed→active（重开，C-PC-12 要求重走审批）
        if old_status not in (STATUS_DRAFT, STATUS_CLOSED):
            return
        # 审批决策回调自带 approved + approved_by/at，不再重复解析（否则永远 pending）
        if str(params.get('approval_status') or '').strip().lower() \
                == _APPROVAL_APPROVED:
            return
        record_id = context.object_id or params.get('id')
        if record_id in (None, ''):
            return
        try:
            decision = DocumentApprovalResolver(context.data_source).resolve(
                CONTRACT_OBJECT, record_id)
        except Exception as error:  # noqa: BLE001 - 策略表异常不得静默放行
            self._raise_validation(PurchaseContractGuardError(
                '审批策略解析失败: {0}'.format(error),
                field_name='approval_status', rule='C-PC-5'))
            return

        if not decision.get('required'):
            # 无命中策略 = 免审批；同时清理上一轮驳回留下的 rejected 缓存
            context.params['approval_status'] = _APPROVAL_NOT_REQUIRED
            return

        # 命中：本次只登记审批中，不推进状态（保持 draft / closed，待审批通过后生效）
        context.params['approval_status'] = _APPROVAL_PENDING
        context.params['status'] = old_status
        extra = getattr(context, 'extra', None)
        if extra is not None:
            extra[_APPROVAL_FLAG] = {
                'record_id': record_id,
                'policy_snapshot': decision.get('snapshot'),
            }
        logger.info('[PurchaseContract] id=%s 命中审批策略 %s，approval_status=pending',
                    record_id, decision.get('policy_code'))

    def _create_approval_task(self, context: 'ActionContext') -> None:
        """提交落库后补建审批待办（避免持久化失败留下孤儿任务）。"""
        extra = getattr(context, 'extra', None) or {}
        info = extra.pop(_APPROVAL_FLAG, None)
        if not info:
            return
        result = getattr(context, 'result', None)
        if result is not None and not getattr(result, 'success', True):
            return
        actor = str(getattr(context, 'user_id', '') or
                    getattr(context, 'user_name', '') or '')
        try:
            ApprovalTaskService(context.data_source).create_task(
                CONTRACT_OBJECT, info['record_id'],
                policy_snapshot=info.get('policy_snapshot'), actor=actor)
        except Exception as error:  # noqa: BLE001 - 建任务失败不阻断已完成的提交
            logger.warning('[PurchaseContract] 审批任务创建失败: %s', error)

    # ---------------- 释放边接线 ----------------

    def _sync_release_edge(self, context: 'ActionContext') -> None:
        """订单行落库后维护 purchase_contract_line_release 边。

        删除 / 取消 / 换合同行 / 改量 → 先反冲再 attach（服务内部判定），
        attach 失败仅告警（doc_flow_attach 降级口径），不阻断订单主链路。
        """
        line_id = context.object_id or (context.old_data or {}).get('id')
        if line_id in (None, ''):
            return
        try:
            PurchaseContractGuardService(context.data_source).sync_release_edge(
                context.action, line_id, context.old_data)
        except Exception as e:  # noqa: BLE001 - 释放边是附加能力
            logger.warning('[purchase_contract] PO 行 %s 释放边同步跳过: %s',
                           line_id, e)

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
    def _apply_params(context: 'ActionContext', values: dict) -> None:
        if isinstance(context.params, dict):
            context.params.update(values)

    @staticmethod
    def _sync_params(context: 'ActionContext', data: dict, old_data,
                     fields: tuple) -> None:
        """把守卫派生并写回 data 的字段同步到写入口径（仅当确有变化）。"""
        if not isinstance(context.params, dict):
            return
        for field in fields:
            value = data.get(field)
            if value is not None and value != (old_data or {}).get(field):
                context.params[field] = value

    @staticmethod
    def _raise_validation(error) -> None:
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
