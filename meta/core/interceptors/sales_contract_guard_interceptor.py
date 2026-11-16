# -*- coding: utf-8 -*-
"""销售合同守卫拦截器 —— 合同头 / 合同行写入的统一入口。

优先级 48（sales_order 49 之前，PersistenceInterceptor 95 之前）：
  · before_action 做写前校验（Spec §3.1 C-R* / §7 G-8）；
  · 合同不产生库存 / 财务事实，after_action 无副作用（§5.3）。

受管范围：
  sales_contract       —— 创建 / 更新（C-R2/R3/R5/R6/R9）/ 删除（G-8 仅 draft）
  sales_contract_line  —— 创建 / 更新 / 删除（C-R7/C-R8 + 非 draft 头禁增删改行）
  sales_contract_schedule —— 创建 / 更新（G-10 期次区间 / 二选一 / Σ 上限）
其余对象与动作零开销短路。

订单侧引用（G-1 ~ G-7）由 `SalesOrderGuardInterceptor` 接线，
本拦截器只负责合同自身不变量。

已知边界：拦截器链只覆盖 bo_api 写路径；manage_api 与 Excel 导入绕过本守卫。
"""

import logging
from typing import TYPE_CHECKING

from meta.core.exceptions import ValidationFailedError
from meta.core.interceptors.base import Interceptor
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
        """合同不产生库存 / 财务事实，无写入后副作用（§5.3）。"""
        return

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