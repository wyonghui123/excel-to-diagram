# -*- coding: utf-8 -*-
"""销售合同守卫拦截器 —— 合同头 / 合同行写入的统一入口。

优先级 48（sales_order 49 之前，PersistenceInterceptor 95 之前）：
  · before_action 做写前校验（Spec §3.1 C-R* / §7 G-8）；
  · 合同不产生库存 / 财务事实，after_action 只补建审批待办（D5，§5.3）。

受管范围：
  sales_contract       —— 创建 / 更新（C-R2/R3/R5/R6/R9）/ 删除（G-8 仅 draft）
  sales_contract_line  —— 创建 / 更新 / 删除（C-R7/C-R8 + 非 draft 头禁增删改行）
  sales_contract_schedule —— 创建 / 更新（G-10 期次区间 / 二选一 / Σ 上限）
其余对象与动作零开销短路。

审批接线（D5）：
  draft→active 且未带 approval_status=approved 时先解析平台审批策略（PO 范式）。
  命中 → approval_status=pending，且本次不推进状态（合同保持 draft，待审批），
  after 建 tasks(type=approval) 待办；未命中 → approval_status=not_required 直通。

订单侧引用（G-1 ~ G-7）由 `SalesOrderGuardInterceptor` 接线，
本拦截器只负责合同自身不变量。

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
from meta.services.sales_contract_guard_service import (
    CONTRACT_LINE_OBJECT,
    CONTRACT_OBJECT,
    CONTRACT_SCHEDULE_OBJECT,
    SalesContractGuardError,
    SalesContractGuardService,
)

if TYPE_CHECKING:
    from meta.core.action_context import ActionContext

logger = logging.getLogger(__name__)

_WRITE_ACTIONS = ('crud_create', 'crud_update', 'crud_delete')

#: 提交审批解析结果（after 侧据此建待办）
_APPROVAL_FLAG = 'sc_approval'
_STATUS_DRAFT = 'draft'
_STATUS_ACTIVE = 'active'


class SalesContractGuardInterceptor(Interceptor):
    """销售合同头 / 行不变量守卫。"""

    @property
    def priority(self) -> int:
        return 48

    def should_execute(self, context: 'ActionContext') -> bool:
        object_id = getattr(context.meta_object, 'id', None)
        if object_id not in (CONTRACT_OBJECT, CONTRACT_LINE_OBJECT,
                             CONTRACT_SCHEDULE_OBJECT):
            return False
        return context.action in _WRITE_ACTIONS

    def before_action(self, context: 'ActionContext') -> None:
        object_id = getattr(context.meta_object, 'id', None)
        guard = SalesContractGuardService(context.data_source)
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
                return

            # 合同期次：删除无入参，无需校验
            if object_id == CONTRACT_SCHEDULE_OBJECT:
                if context.action == 'crud_delete':
                    return
                data, old_data = self._effective_data(context)
                guard.validate_schedule_write(
                    data, old_data=old_data,
                    is_create=context.action == 'crud_create')
                return

            # 合同行：删除时无入参，用旧行还原父单再校验头状态
            if context.action == 'crud_delete':
                old_data = dict(context.old_data or {})
                guard.validate_contract_line_write(
                    old_data, old_data=old_data, is_create=False)
                return
            data, old_data = self._effective_data(context)
            # Wave D1：line_type_id 必填无默认 → 创建时按「单据类型 × 物料组」兜底解析
            if context.action == 'crud_create' and not data.get('line_type_id'):
                line_type_id = guard.default_line_type_id(
                    data.get('contract_id'), data.get('item_group_id'))
                if line_type_id is None:
                    raise ValidationFailedError(
                        message='无法确定合同行类型：请检查类型字典 CT 的默认行类型 '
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
        except SalesContractGuardError as e:
            self._raise_validation(e)

    def after_action(self, context: 'ActionContext') -> None:
        """合同不产生库存 / 财务事实；仅补建提交审批的待办（D5）。"""
        if getattr(context.meta_object, 'id', None) != CONTRACT_OBJECT:
            return
        self._create_approval_task(context)

    # ---------------- 审批接线（D5） ----------------

    def _resolve_submit_approval(self, context: 'ActionContext') -> None:
        """draft→active 时解析审批策略：命中置 pending 并保持草稿，after 建任务。"""
        params = dict(context.params or {})
        old = dict(context.old_data or {})
        if str(params.get('status') or '').strip().lower() != _STATUS_ACTIVE:
            return
        if str(old.get('status') or _STATUS_DRAFT).strip().lower() != _STATUS_DRAFT:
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
            self._raise_validation(SalesContractGuardError(
                '审批策略解析失败: {0}'.format(error),
                field_name='approval_status', rule='C-R5'))
            return

        if not decision.get('required'):
            # 无命中策略 = 免审批；同时清理上一轮驳回留下的 rejected 缓存
            context.params['approval_status'] = _APPROVAL_NOT_REQUIRED
            return

        # 命中：本次只登记审批中，不推进状态（合同保持 draft，待审批通过后生效）
        context.params['approval_status'] = _APPROVAL_PENDING
        context.params['status'] = _STATUS_DRAFT
        extra = getattr(context, 'extra', None)
        if extra is not None:
            extra[_APPROVAL_FLAG] = {
                'record_id': record_id,
                'policy_snapshot': decision.get('snapshot'),
            }
        logger.info('[SalesContract] id=%s 命中审批策略 %s，approval_status=pending',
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
            logger.warning('[SalesContract] 审批任务创建失败: %s', error)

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