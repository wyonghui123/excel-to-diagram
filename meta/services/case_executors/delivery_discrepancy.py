# -*- coding: utf-8 -*-
"""[K7b 2026-11-20] 交付签收差异领域动作执行器。

依据: docs/specs/spec-platform-case-2026-11-19/spec.md §11.3 / §11.5
分层纪律:
- 只登记 `DELIVERY_DISCREPANCY` 的 7 个领域动作；accept / credit_only 沿用内置通配执行器。
- 执行器不改 cases / case_lines / case_actions 状态，状态由 `CaseService` 独占。
- 所有写库走 `ctx.data_source`，**不得** commit（与 `execute_action` 同一事务）。
- 方向单 / 后续单以 `action_id`（及来源行）生成确定性单号，重复执行复用既有单据。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Mapping, Optional

from meta.core.case_kernel.executors import (
    CaseActionContext,
    CaseActionDef,
    CaseExecutionError,
    CaseExecutionResult,
    register_case_executor,
    registered_action_codes,
)
from meta.core.coercion import now_str
from meta.core.tenant_sql_guard import (
    tenant_scoped_execute, tenant_scoped_query,
)

CASE_TYPE_CODE = 'DELIVERY_DISCREPANCY'

SOURCE_DELIVERY = 'delivery'
SOURCE_DELIVERY_LINE = 'delivery_line'

CASE_SOURCE_INVALID = 'CASE_SOURCE_INVALID'
CASE_QTY_INVALID = 'CASE_QTY_INVALID'
CASE_QTY_EXCEEDED = 'CASE_QTY_EXCEEDED'

SIDE_EFFECT_DELIVERY_CREATED = 'delivery_created'


def _first_row(data_source: Any, sql: str, params: list) -> Optional[Dict[str, Any]]:
    rows = tenant_scoped_query(data_source, sql, params)
    return rows[0] if rows else None


def _tenant_id(ctx: CaseActionContext) -> int:
    return int((ctx.case or {}).get('tenant_id') or 1)


def _load_delivery(ctx: CaseActionContext) -> Optional[Dict[str, Any]]:
    source_id = (ctx.case or {}).get('source_object_id')
    if source_id in (None, ''):
        return None
    return _first_row(
        ctx.data_source,
        'SELECT * FROM deliveries WHERE id = ? AND tenant_id = ?',
        [source_id, _tenant_id(ctx)])


def _load_source_line(ctx: CaseActionContext) -> Optional[Dict[str, Any]]:
    line = ctx.line or {}
    source_line_id = line.get('source_line_id')
    if source_line_id in (None, ''):
        return None
    return _first_row(
        ctx.data_source,
        'SELECT * FROM delivery_lines WHERE id = ? AND tenant_id = ?',
        [source_line_id, _tenant_id(ctx)])


def _write_rejection_disposition(data_source: Any, line_id: Any, code: str) -> None:
    tenant_scoped_execute(
        data_source,
        'UPDATE delivery_lines SET rejection_disposition = ? WHERE id = ?',
        [code, line_id])


def _delivery_by_no(data_source: Any, delivery_no: str,
                    tenant_id: int) -> Optional[Dict[str, Any]]:
    return _first_row(
        data_source,
        'SELECT * FROM deliveries WHERE delivery_no = ? AND tenant_id = ?',
        [delivery_no, tenant_id])


def _insert_delivery(data_source: Any, values: Dict[str, Any]) -> int:
    return int(data_source.insert('deliveries', values))


def _insert_delivery_line(data_source: Any, values: Dict[str, Any]) -> int:
    return int(data_source.insert('delivery_lines', values))


class _DeliveryExecutorBase:
    """来源定位 + 前置校验（缺来源 / 来源行不存在 → CASE_SOURCE_INVALID）。"""

    action_code = ''
    requires_qty = False

    def validate(self, ctx: CaseActionContext) -> None:
        case = ctx.case or {}
        if str(case.get('source_object_type') or '') != SOURCE_DELIVERY:
            raise CaseExecutionError(
                CASE_SOURCE_INVALID,
                '案件来源类型必须为 delivery，实际 {0!r}'.format(
                    case.get('source_object_type')))
        if _load_delivery(ctx) is None:
            raise CaseExecutionError(
                CASE_SOURCE_INVALID,
                '原交付不存在: id={0!r}'.format(case.get('source_object_id')))

        line = ctx.line
        if not line or str(line.get('source_line_type') or '') != SOURCE_DELIVERY_LINE:
            raise CaseExecutionError(
                CASE_SOURCE_INVALID,
                '缺少来源交付行（source_line_type 需为 delivery_line）')
        if _load_source_line(ctx) is None:
            raise CaseExecutionError(
                CASE_SOURCE_INVALID,
                '来源交付行不存在: id={0!r}'.format(line.get('source_line_id')))

        if self.requires_qty:
            qty = (ctx.action or {}).get('qty')
            if qty is None or float(qty) <= 0:
                raise CaseExecutionError(
                    CASE_QTY_INVALID,
                    '动作 {0} 需要 > 0 的数量，实际 {1!r}'.format(
                        self.action_code, qty))

    def execute(self, ctx: CaseActionContext) -> CaseExecutionResult:
        raise NotImplementedError


class _DirectionDeliveryExecutor(_DeliveryExecutorBase):
    """退货 / 退回责任方 / 换货 / 返修：建一张方向单。"""

    requires_qty = True
    #: 'return' | 'replace'
    direction_kind = 'return'

    def _doc_type_direction(self, source_delivery: Mapping[str, Any]):
        if self.direction_kind == 'replace':
            return source_delivery.get('doc_type'), source_delivery.get('direction')
        if str(source_delivery.get('direction') or '') == 'inbound':
            return 'purchase_return', 'outbound'
        return 'sales_return', 'inbound'

    def _ensure_direction_delivery(self, ctx: CaseActionContext) -> int:
        """确定性方向单（`DSP-{action_id}-1`）；已存在直接复用 id。"""
        action = ctx.action or {}
        case = ctx.case or {}
        data_source = ctx.data_source
        tenant_id = _tenant_id(ctx)
        delivery_no = 'DSP-{0}-1'.format(action.get('id'))

        existing = _delivery_by_no(data_source, delivery_no, tenant_id)
        if existing:
            return int(existing.get('id'))

        source_delivery = _load_delivery(ctx)
        source_line = _load_source_line(ctx)
        doc_type, direction = self._doc_type_direction(source_delivery)
        qty = float(action.get('qty') or 0)
        now = now_str()

        delivery_id = _insert_delivery(data_source, {
            'tenant_id': tenant_id,
            'delivery_no': delivery_no,
            'doc_type': doc_type,
            'direction': direction,
            'status': 'draft',
            'source': 'case',
            'source_doc_type': SOURCE_DELIVERY,
            'source_doc_id': source_delivery.get('id'),
            'source_doc_no': source_delivery.get('delivery_no'),
            'reason_code': action.get('reason_code') or case.get('reason_code'),
            'org_id': source_delivery.get('org_id'),
            'project_id': source_delivery.get('project_id'),
            'remark': 'case_action:{0} {1}'.format(
                action.get('id'), action.get('action_code')),
            'created_at': now,
            'updated_at': now,
        })
        _insert_delivery_line(data_source, {
            'tenant_id': tenant_id,
            'delivery_id': delivery_id,
            'line_no': 1,
            'source_line_id': str(source_line.get('id')),
            'item_id': source_line.get('item_id'),
            'uom_id': source_line.get('uom_id'),
            'planned_qty': qty,
            'status': 'draft',
            'remark': 'src_line:{0}'.format(source_line.get('id')),
            'created_at': now,
            'updated_at': now,
        })
        _write_rejection_disposition(
            data_source, source_line.get('id'), self.action_code)
        return delivery_id

    def execute(self, ctx: CaseActionContext) -> CaseExecutionResult:
        delivery_id = self._ensure_direction_delivery(ctx)
        delivery_no = 'DSP-{0}-1'.format((ctx.action or {}).get('id'))
        return CaseExecutionResult(
            external_ref=str(delivery_id),
            result={'delivery_id': delivery_id, 'delivery_no': delivery_no},
            side_effects=(SIDE_EFFECT_DELIVERY_CREATED,),
        )


class _ReturnCreditExecutor(_DirectionDeliveryExecutor):
    action_code = 'return_credit'


class _ReturnToPartyExecutor(_DirectionDeliveryExecutor):
    action_code = 'return_to_party'


class _ReplaceExecutor(_DirectionDeliveryExecutor):
    action_code = 'replace'
    direction_kind = 'replace'


class _RepairExecutor(_DirectionDeliveryExecutor):
    action_code = 'repair'

    def execute(self, ctx: CaseActionContext) -> CaseExecutionResult:
        delivery_id = self._ensure_direction_delivery(ctx)
        return CaseExecutionResult(
            external_ref='REFURB-{0}'.format((ctx.action or {}).get('id')),
            result={
                'external_code': 'REFURB',
                'delivery_id': delivery_id,
                'delivery_no': 'DSP-{0}-1'.format((ctx.action or {}).get('id')),
            },
            side_effects=(SIDE_EFFECT_DELIVERY_CREATED,),
        )


class _ScrapExecutor(_DeliveryExecutorBase):
    """报废：不建方向单、不做过账，只回写来源行的处置冗余。"""

    action_code = 'scrap'
    requires_qty = True

    def execute(self, ctx: CaseActionContext) -> CaseExecutionResult:
        action_id = (ctx.action or {}).get('id')
        source_line = _load_source_line(ctx)
        _write_rejection_disposition(
            ctx.data_source, source_line.get('id'), 'scrap')
        return CaseExecutionResult(
            external_ref='SCRAP-{0}'.format(action_id),
            result={'external_code': 'SCRAP', 'action_id': action_id},
            side_effects=(),
        )


class _BackorderCreateExecutor(_DeliveryExecutorBase):
    """欠交建单：按 open_qty 建后续交付单（`BK-{delivery_id}-{line_id}`）。"""

    action_code = 'backorder_create'

    def execute(self, ctx: CaseActionContext) -> CaseExecutionResult:
        action = ctx.action or {}
        case = ctx.case or {}
        data_source = ctx.data_source
        tenant_id = _tenant_id(ctx)
        line = ctx.line or {}

        open_qty = float(line.get('qty_affected') or 0) - float(
            line.get('qty_dispositioned') or 0)
        if action.get('qty') is not None \
                and abs(float(action.get('qty')) - open_qty) > 1e-9:
            raise CaseExecutionError(
                CASE_QTY_EXCEEDED,
                'backorder 数量必须等于 open_qty={0}，实际 {1}'.format(
                    open_qty, action.get('qty')))
        if open_qty <= 0:
            raise CaseExecutionError(
                CASE_QTY_EXCEEDED,
                'backorder 无可欠交数量: open_qty={0}'.format(open_qty))

        source_delivery = _load_delivery(ctx)
        source_line = _load_source_line(ctx)
        delivery_no = 'BK-{0}-{1}'.format(
            source_delivery.get('id'), source_line.get('id'))

        existing = _delivery_by_no(data_source, delivery_no, tenant_id)
        if existing:
            delivery_id = int(existing.get('id'))
        else:
            now = now_str()
            delivery_id = _insert_delivery(data_source, {
                'tenant_id': tenant_id,
                'delivery_no': delivery_no,
                'doc_type': source_delivery.get('doc_type'),
                'direction': source_delivery.get('direction'),
                'status': 'draft',
                'source': 'case',
                'source_doc_type': SOURCE_DELIVERY,
                'source_doc_id': source_delivery.get('id'),
                'source_doc_no': source_delivery.get('delivery_no'),
                'reason_code': action.get('reason_code') or case.get('reason_code'),
                'org_id': source_delivery.get('org_id'),
                'project_id': source_delivery.get('project_id'),
                'remark': 'case_action:{0} {1}'.format(
                    action.get('id'), action.get('action_code')),
                'created_at': now,
                'updated_at': now,
            })
            _insert_delivery_line(data_source, {
                'tenant_id': tenant_id,
                'delivery_id': delivery_id,
                'line_no': 1,
                'source_line_id': str(source_line.get('id')),
                'item_id': source_line.get('item_id'),
                'uom_id': source_line.get('uom_id'),
                'planned_qty': open_qty,
                'status': 'draft',
                'remark': 'src_line:{0}'.format(source_line.get('id')),
                'created_at': now,
                'updated_at': now,
            })

        return CaseExecutionResult(
            external_ref=str(delivery_id),
            result={
                'delivery_id': delivery_id,
                'delivery_no': delivery_no,
                'open_qty': open_qty,
            },
            side_effects=(SIDE_EFFECT_DELIVERY_CREATED,),
        )


class _BackorderCloseExecutor(_DeliveryExecutorBase):
    """欠交关闭：把原交付行 planned_qty 收到实绩量，使 open_qty=0。"""

    action_code = 'backorder_close'

    def execute(self, ctx: CaseActionContext) -> CaseExecutionResult:
        source_delivery = _load_delivery(ctx)
        source_line = _load_source_line(ctx)
        if str(source_delivery.get('direction') or '') == 'inbound':
            planned_sql = 'COALESCE(arrived_qty, 0)'
        else:
            planned_sql = 'COALESCE(shipped_qty, 0)'
        tenant_scoped_execute(
            ctx.data_source,
            'UPDATE delivery_lines SET planned_qty = {0}, '
            "rejection_disposition = 'backorder_close', updated_at = ? "
            'WHERE id = ?'.format(planned_sql),
            [now_str(), source_line.get('id')])
        return CaseExecutionResult(
            external_ref='',
            result={'open_qty': 0},
            side_effects=(),
        )


DEFINITIONS = (
    (CaseActionDef('return_credit', '退货并冲减', 'disposition', 'required',
                   'DELIVERY_DISCREPANCY:return_credit'),
     _ReturnCreditExecutor()),
    (CaseActionDef('return_to_party', '退回责任方', 'disposition', 'required',
                   'DELIVERY_DISCREPANCY:return_to_party'),
     _ReturnToPartyExecutor()),
    (CaseActionDef('replace', '换货', 'disposition', 'required',
                   'DELIVERY_DISCREPANCY:replace'),
     _ReplaceExecutor()),
    (CaseActionDef('repair', '返修', 'disposition', 'required',
                   'DELIVERY_DISCREPANCY:repair'),
     _RepairExecutor()),
    (CaseActionDef('scrap', '报废', 'disposition', 'required',
                   'DELIVERY_DISCREPANCY:scrap'),
     _ScrapExecutor()),
    (CaseActionDef('backorder_create', '欠交建单', 'other', 'optional',
                   'DELIVERY_DISCREPANCY:backorder_create'),
     _BackorderCreateExecutor()),
    (CaseActionDef('backorder_close', '欠交关闭', 'other', 'optional',
                   'DELIVERY_DISCREPANCY:backorder_close'),
     _BackorderCloseExecutor()),
)


def register_delivery_discrepancy_executors() -> None:
    """幂等登记 7 个 `DELIVERY_DISCREPANCY` 领域动作（导入即调用）。

    按**本类型**已注册动作判重（不用全局 `is_action_registered`）：`scrap` 等
    动作码在 MAINT / QUALITY 类型下也存在，全局判重会把本类型动作误跳过。
    """
    present = set(registered_action_codes(CASE_TYPE_CODE))
    for definition, executor in DEFINITIONS:
        if definition.code in present:
            continue
        register_case_executor(executor, definition, CASE_TYPE_CODE)


register_delivery_discrepancy_executors()
