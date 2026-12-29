# -*- coding: utf-8 -*-
"""[REBATE 2026-12-05] 返利单据写前守卫（P62）。

红线：
- `posted` / `closed` / `reversed` 的返利结算单与应计单对通用 CRUD 全只读；
- `approval_status`、`status` 等控制字段只能由返利动作端点修改，
  通用 CRUD 不得直接写，防止绕过审批 / 状态机。

对象级短路（非返利对象零开销），删除与更新都覆盖。
"""
from meta.core.interceptors.service_guard_interceptor import ServiceGuardInterceptor


class RebateGuardError(ValueError):
    """带字段/规则定位的返利守卫异常。"""

    def __init__(self, code: str, message: str,
                 field_name: str = None):
        super().__init__(message)
        self.code = code
        self.rule = code
        self.field_name = field_name


#: 已锁定状态（通用 CRUD 不可修改 / 删除）
_LOCKED_STATUSES = {
    'rebate_settlement': ('posted', 'closed', 'reversed'),
    'rebate_accrual': ('posted', 'reversed'),
}

#: 仅允许返利动作端点修改的控制字段
_ACTION_ONLY_FIELDS = {
    'rebate_settlement': (
        'status', 'approval_status', 'is_approval_required',
        'approval_required', 'approval_policy_code', 'approval_snapshot',
        'approved_by', 'approved_at', 'rejected_by', 'rejected_at',
        'reject_reason', 'posted_at',
    ),
    'rebate_accrual': (
        'status', 'posted_at', 'reversed_at',
    ),
}


class RebateDocumentGuardInterceptor(ServiceGuardInterceptor):
    """返利结算单 / 应计单的只读与动作独占字段守卫。"""

    objects = ('rebate_settlement', 'rebate_accrual')
    actions = ('crud_update', 'crud_delete')
    guard_priority = 62
    error_types = (RebateGuardError,)

    def _guard(self, context, params, old):
        object_id = getattr(context.meta_object, 'id', None)
        if not old:
            row_id = params.get('id') or params.get('object_id')
            if row_id not in (None, ''):
                old = (context.data_source.find_by_id(
                    object_id, row_id) or {})
        status = old.get('status')
        if status in _LOCKED_STATUSES.get(object_id, ()):
            raise RebateGuardError(
                'REBATE_DOC_LOCKED',
                '返利单据已{0}，不可修改或删除'.format(status),
                field_name='status')
        if context.action != 'crud_update':
            return
        touched = [field for field in params
                   if field in _ACTION_ONLY_FIELDS.get(object_id, ())]
        if touched:
            raise RebateGuardError(
                'REBATE_ACTION_ONLY_FIELD',
                '字段 {0} 仅可通过返利动作修改'.format('、'.join(touched)),
                field_name=touched[0])


def register_rebate_guard_interceptors(bo_framework):
    """注册返利单据守卫（幂等由框架注册表保证）。"""
    bo_framework.register_interceptor(RebateDocumentGuardInterceptor())