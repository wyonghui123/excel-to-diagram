# -*- coding: utf-8 -*-
"""供应商生命周期写保护拦截器（P0）。

Spec: docs/superpowers/specs/2026-12-05-supplier-lifecycle-spec.md §3.1/§3.2/§6.2

规则：
1. ``party_relation.lifecycle_stage`` / 四个审计字段只能经生命周期动作修改，
   通用 CRUD 直改一律拒绝；
2. vendor 的 ``status`` 是阶段投影，通用 CRUD 不得直改；
3. customer 行的 ``lifecycle_stage`` 必须为 NULL；
4. 新建 vendor 关系时不得直接落在 blacklisted / exited；
5. ``vendor_account`` 不得挂到非 vendor / blacklisted / exited 的关系上；
   ``suspended``（inactive）按 ``supplier.lifecycle.enforcement`` 灰度处理。

优先级 46（在 PartyRelationGuardInterceptor 43 / PartyAccountGuardInterceptor 44
之后执行）；仅这两个对象、两个写动作生效，其余零开销短路。
"""

import logging

from meta.core.exceptions import ValidationFailedError
from meta.core.interceptors.service_guard_interceptor import (
    ServiceGuardInterceptor,
)

logger = logging.getLogger(__name__)

#: 仅动作可写的阶段列 + 审计列 + 临时有效期列
STAGE_PROTECTED_FIELDS = (
    'lifecycle_stage',
    'lifecycle_changed_at',
    'lifecycle_changed_by',
    'lifecycle_reason',
    'lifecycle_reason_code',
    'temporary_valid_from',
    'temporary_valid_to',
)

#: 新建 vendor 关系时禁止直落的终端阶段
FORBIDDEN_CREATE_STAGES = ('blacklisted', 'exited')

#: vendor_account 不允许挂载的阶段
FORBIDDEN_ACCOUNT_STAGES = ('blacklisted', 'exited')

#: inactive（仅 suspended）在 enforce 下同样拒绝挂载
INACTIVE_ACCOUNT_STAGES = ('suspended',)

ERROR_WRITE_FORBIDDEN = 'SUPPLIER_LIFECYCLE_WRITE_FORBIDDEN'
ERROR_STAGE_INVALID = 'SUPPLIER_LIFECYCLE_STAGE_INVALID'
ERROR_RELATION_INVALID = 'VENDOR_ACCOUNT_RELATION_INVALID'


def _reject(field_name, rule, message):
    return ValidationFailedError(
        message=message,
        details=[{
            'field_name': field_name,
            'rule': rule,
            'message': message,
            'i18n_key': '',
            'params': {},
        }],
    )


class SupplierLifecycleGuardInterceptor(ServiceGuardInterceptor):
    """party_relation / vendor_account 的生命周期写保护（P46）。"""

    objects = ('party_relation', 'vendor_account')
    actions = ('crud_create', 'crud_update')
    guard_priority = 46

    def _guard(self, context, params, old):
        if context.meta_object.id == 'vendor_account':
            self._guard_vendor_account(context, params, old)
            return
        self._guard_party_relation(context, params, old)

    # ── party_relation ──

    def _guard_party_relation(self, context, params, old):
        merged = dict(old)
        merged.update(params)
        role = merged.get('role')
        stage = merged.get('lifecycle_stage')

        if role == 'customer':
            if stage not in (None, ''):
                raise _reject(
                    'lifecycle_stage', ERROR_STAGE_INVALID,
                    '客户关系不允许设置生命周期阶段（lifecycle_stage 必须为空）')
            return
        if role != 'vendor':
            return

        if context.action == 'crud_update':
            self._reject_direct_changes(params, old)
            return

        if stage in FORBIDDEN_CREATE_STAGES:
            raise _reject(
                'lifecycle_stage', ERROR_STAGE_INVALID,
                '新建供应商关系不能直接处于 %s 阶段' % stage)

    def _reject_direct_changes(self, params, old):
        changed = [
            field for field in STAGE_PROTECTED_FIELDS
            if field in params and params.get(field) != old.get(field)
        ]
        if 'status' in params and params.get('status') != old.get('status'):
            changed.append('status')
        if not changed:
            return
        raise _reject(
            changed[0], ERROR_WRITE_FORBIDDEN,
            '供应商生命周期字段（%s）只能通过生命周期动作修改，'
            '不允许通用 CRUD 直改' % ', '.join(changed))

    # ── vendor_account ──

    def _guard_vendor_account(self, context, params, old):
        merged = dict(old)
        merged.update(params)
        relation_id = merged.get('relation_id')
        if relation_id in (None, ''):
            return
        rows = context.data_source.query(
            'SELECT role, lifecycle_stage FROM party_relations WHERE id = ?',
            [relation_id])
        if not rows:
            # 存在性 / 角色由 PartyAccountGuardInterceptor（P44）负责
            return
        row = rows[0]
        if row.get('role') != 'vendor':
            raise _reject(
                'relation_id', ERROR_RELATION_INVALID,
                'relation_id=%s 的角色不是 vendor，不能挂载供应商档案'
                % relation_id)
        stage = row.get('lifecycle_stage')
        if stage in FORBIDDEN_ACCOUNT_STAGES:
            raise _reject(
                'relation_id', ERROR_RELATION_INVALID,
                '该供应商关系当前阶段为 %s，不允许挂载或变更供应商档案' % stage)
        if stage in INACTIVE_ACCOUNT_STAGES \
                and self._enforcement_enforced(context.data_source):
            raise _reject(
                'relation_id', ERROR_RELATION_INVALID,
                '该供应商关系当前阶段为 %s（非活跃），enforce 模式下不允许挂载'
                '或变更供应商档案' % stage)

    @staticmethod
    def _enforcement_enforced(data_source) -> bool:
        from meta.services.supplier_gate_service import (
            ENFORCEMENT_ENFORCE,
            enforcement_level,
        )

        return enforcement_level(data_source, 'vendor_account') \
            == ENFORCEMENT_ENFORCE