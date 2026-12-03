# -*- coding: utf-8 -*-
"""供应商寻源守卫拦截器 —— 头 / 行 / 受邀供应商的统一写入口径。

优先级 47（早于 PurchaseContractGuardInterceptor 48 与 PersistenceInterceptor 95）。

受管范围（仅 bo_api 写路径）:
  supplier_negotiation          —— 禁止通用创建；仅 draft 可改 / 可删，保护状态类字段
  supplier_negotiation_line     —— 父单必须为 draft（创建 / 更新 / 删除）
  supplier_negotiation_supplier —— 父单必须为 draft；有报价后禁止删除

设计口径（spec §17.3.1 / §17.8）:
  · 组合创建只经 `supplier_negotiation.create` BO action，通用创建直接拒绝；
  · 状态、编号、审批、授标结果字段不允许经通用 CRUD 改写；
  · 发布后的任何写操作一律拒绝，提示走业务动作；
  · 租户作用域沿用 `apply_tenant_scope`，待 TENANT_SCOPED_TABLES 补齐后自动生效
    （租户治理见 docs/TODOS.md 的 P0 条目）。

已知边界：manage_api 与 Excel 导入绕过本守卫。
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, Dict

from meta.core.exceptions import ValidationFailedError
from meta.core.interceptors.base import Interceptor
from meta.core.tenant_sql_guard import apply_tenant_scope

if TYPE_CHECKING:
    from meta.core.action_context import ActionContext

logger = logging.getLogger(__name__)

NEGOTIATION_OBJECT = 'supplier_negotiation'
NEGOTIATION_LINE_OBJECT = 'supplier_negotiation_line'
NEGOTIATION_SUPPLIER_OBJECT = 'supplier_negotiation_supplier'

_WRITE_ACTIONS = ('crud_create', 'crud_update', 'crud_delete')

#: 只允许业务动作 / 服务改写的头字段
_PROTECTED_HEADER_FIELDS = (
    'negotiation_no',
    'status',
    'approval_status',
    'revision_no',
    'parent_negotiation_id',
    'published_at',
    'awarded_at',
    'closed_at',
    'award_outcome',
)

_STATUS_DRAFT = 'draft'


def _validation(field: str, rule: str, message: str) -> ValidationFailedError:
    return ValidationFailedError(
        message=message,
        details=[{
            'field_name': field,
            'rule': rule,
            'message': message,
            'i18n_key': '',
            'params': {},
        }],
    )


class SupplierNegotiationGuardInterceptor(Interceptor):
    """询价单头 / 行 / 供应商的写前守卫。"""

    @property
    def priority(self) -> int:
        return 47

    def should_execute(self, context: 'ActionContext') -> bool:
        object_id = getattr(context.meta_object, 'id', None)
        if object_id not in (NEGOTIATION_OBJECT, NEGOTIATION_LINE_OBJECT,
                             NEGOTIATION_SUPPLIER_OBJECT):
            return False
        return context.action in _WRITE_ACTIONS

    def before_action(self, context: 'ActionContext') -> None:
        object_id = getattr(context.meta_object, 'id', None)
        ds = context.data_source
        if object_id == NEGOTIATION_OBJECT:
            self._guard_header(context, ds)
            return
        if object_id == NEGOTIATION_LINE_OBJECT:
            self._guard_child(context, ds, 'supplier_negotiation_lines')
            return
        self._guard_child(context, ds, 'supplier_negotiation_suppliers',
                          check_response=True)

    def after_action(self, context: 'ActionContext') -> None:
        return

    # ---------------- 头 ----------------

    def _guard_header(self, context: 'ActionContext', ds) -> None:
        if context.action == 'crud_create':
            raise _validation(
                'id', 'create_via_action',
                '询价单请通过「新建询价单」动作创建（supplier_negotiation.create）')

        record_id = self._record_id(context)
        row = self._load(ds, 'supplier_negotiations', record_id)
        if not row:
            raise _validation('id', 'not_found', '询价单不存在')

        status = str(row.get('status') or '')
        if status != _STATUS_DRAFT:
            raise _validation(
                'status', 'not_draft',
                '询价单当前状态为 {0}，仅草稿可修改'.format(status))

        if context.action == 'crud_delete':
            self._ensure_no_responses(ds, record_id)
            return

        # 更新：受保护字段一律回退为库内值（前端只读字段可能随表单回传）
        params = context.params if isinstance(context.params, dict) else {}
        for field in _PROTECTED_HEADER_FIELDS:
            if field in params and params.get(field) != row.get(field):
                params[field] = row.get(field)

    # ---------------- 行 / 供应商 ----------------

    def _guard_child(self, context: 'ActionContext', ds,
                     table: str, check_response: bool = False) -> None:
        parent_id = self._resolve_parent_id(context, ds, table)
        if parent_id in (None, ''):
            raise _validation('negotiation_id', 'parent_required',
                              '缺少所属询价单')

        parent = self._load(ds, 'supplier_negotiations', parent_id)
        if not parent:
            raise _validation('negotiation_id', 'parent_not_found',
                              '所属询价单不存在')
        if str(parent.get('status') or '') != _STATUS_DRAFT:
            raise _validation(
                'negotiation_id', 'parent_not_draft',
                '所属询价单已发布，行与供应商不可修改')

        if check_response and context.action == 'crud_delete':
            child_id = self._record_id(context)
            if child_id not in (None, '') and self._has_response(
                    ds, parent_id, (context.old_data or {}).get('supplier_party_id')):
                raise _validation(
                    'id', 'has_response',
                    '该供应商已提交报价，不能移除')

    @staticmethod
    def _resolve_parent_id(context: 'ActionContext', ds, table: str) -> Any:
        if context.action == 'crud_create':
            return (context.params or {}).get('negotiation_id')
        row = SupplierNegotiationGuardInterceptor._load(
            ds, table, SupplierNegotiationGuardInterceptor._record_id(context))
        return (row or {}).get('negotiation_id')

    # ---------------- 查询 ----------------

    @staticmethod
    def _record_id(context: 'ActionContext') -> Any:
        record_id = getattr(context, 'object_id', None)
        if record_id in (None, ''):
            record_id = (context.params or {}).get('id')
        return record_id

    @staticmethod
    def _load(ds, table: str, record_id: Any) -> Dict[str, Any]:
        if record_id in (None, ''):
            return {}
        sql = 'SELECT * FROM {0} WHERE id = ? LIMIT 1'.format(table)
        sql, params = apply_tenant_scope(sql, [record_id], table,
                                        data_source=ds)
        rows = ds.query(sql, params)
        return dict(rows[0]) if rows else {}

    @staticmethod
    def _ensure_no_responses(ds, negotiation_id: Any) -> None:
        sql = ('SELECT COUNT(*) AS c FROM supplier_responses '
               'WHERE negotiation_id = ?')
        sql, params = apply_tenant_scope(sql, [negotiation_id],
                                        'supplier_responses', data_source=ds)
        rows = ds.query(sql, params)
        count = int(rows[0].get('c') or 0) if rows else 0
        if count:
            raise _validation('id', 'has_responses',
                              '询价单已有报价，不能删除')

    @staticmethod
    def _has_response(ds, negotiation_id: Any, supplier_id: Any) -> bool:
        if supplier_id in (None, ''):
            return False
        sql = ('SELECT COUNT(*) AS c FROM supplier_responses '
               'WHERE negotiation_id = ? AND supplier_party_id = ?')
        sql, params = apply_tenant_scope(
            sql, [negotiation_id, supplier_id], 'supplier_responses',
            data_source=ds)
        rows = ds.query(sql, params)
        return bool(rows and int(rows[0].get('c') or 0))
