# -*- coding: utf-8 -*-
"""领料出库单服务（P0-8b / plan §13.12）。

职责边界（唯一写入方）：
- ``inventory_issues`` / ``inventory_issue_lines``：单头 / 行与状态机；
- 库存事实只由 ``InventoryPostingService.post`` 写（本服务不直写余额）；
- 序列状态（主档 usage_status + serial_transactions）随出库 / 红冲推进；
- 资产领用时调用 ``AssetLifecycleService.create_from_inventory_issue`` 建卡；
- 需求分配只改指向（target_bo / target_id / target_line_id），不删分配行。

硬约束：
1. 状态机：draft → submitted → approved → issued → closed；
   draft / submitted / approved 可 cancel；issued 可 reverse。
   终态只按 YAML 枚举 ``category == 'inactive'`` 判定，不硬编码值名。
2. issue / reverse 的取号与红字号必须在事务外完成（编号引擎硬约束）；
   事务内完成过账 / 序列 / 行头状态 / 分配回写 / 建卡，异常整体回滚。
3. 资产建卡需要取设备号，而 ``AssetLifecycleService`` 内部会调用编号引擎；
   为同时满足「同事务」与「取号不嵌事务」，本模块用 ``_SameTxnDataSource``
   代理把编号引擎的独立事务折叠进外层事务（提交 / 回滚仍由外层决定）。
4. 所有写库只用 ds.insert / update / find / query；中文注释；错误码集中在
   ``InventoryIssueError`` 的调用点，模块顶部集中状态 / 移动类型常量。

入口：BO Action ``meta/services/inventory_issue_actions.py``（2 个 handler）；
``submit`` / ``approve`` / ``issue`` / ``close`` / ``cancel`` 由 YAML ``service``
声明经 ``meta/core/service_action.py`` 直接调用本服务。
"""

from __future__ import annotations

import logging
from contextlib import contextmanager
from datetime import date, datetime
from typing import Any, Dict, FrozenSet, Iterable, List, Optional, Tuple

from meta.core import reversal_orchestrator
from meta.core.doc_flow_attach import attach_edge
from meta.core.event_names import INVENTORY_ISSUE_REVERSED, INVENTORY_ISSUED
from meta.core.event_outbox import PublisherContract, enqueue_event
from meta.core.reversal_orchestrator import ReversalError
from meta.services.asset_lifecycle_service import (
    AssetLifecycleError,
    AssetLifecycleService,
)
from meta.services.document_number_service import (
    DocumentNumberError,
    DocumentNumberService,
)
from meta.services.inventory_guard_service import InventoryError
from meta.services.inventory_posting_service import InventoryPostingService
from meta.services.serial_number_service import SerialNumberError, SerialNumberService
from meta.services.trace_link_service import link_serial

logger = logging.getLogger(__name__)

ENTITY = 'inventory_issue'
LINE_ENTITY = 'inventory_issue_line'
HEADER_TABLE = 'inventory_issues'
LINE_TABLE = 'inventory_issue_lines'
ALLOCATION_TABLE = 'demand_allocations'
ITEM_TABLE = 'items'
BATCH_TABLE = 'batches'
LOCATION_TABLE = 'locations'
TYPE_TABLE = 'type_definitions'
TXN_TABLE = 'inventory_transactions'
SERIAL_TABLE = 'serial_numbers'
SERIAL_TXN_TABLE = 'serial_transactions'

HEADER_SCOPE_BO = 'inventory_issue'
DEFAULT_HEADER_TYPE_CODE = 'ISSUE_STD'

#: 状态常量（值域真源仍是 YAML 枚举；此处只保留机器可读别名）
STATUS_DRAFT = 'draft'
STATUS_SUBMITTED = 'submitted'
STATUS_APPROVED = 'approved'
STATUS_ISSUED = 'issued'
STATUS_CLOSED = 'closed'
STATUS_CANCELLED = 'cancelled'
STATUS_REVERSED = 'reversed'

LINE_STATUS_DRAFT = 'draft'
LINE_STATUS_ISSUED = 'issued'
LINE_STATUS_REVERSED = 'reversed'

#: 取消允许的状态（其余一律 ISSUE_STATE_INVALID）
CANCELLABLE_STATUSES: FrozenSet[str] = frozenset(
    {STATUS_DRAFT, STATUS_SUBMITTED, STATUS_APPROVED})

#: 序列号用途状态（与 serial_number.usage_status 枚举同值域）
SERIAL_IN_STORES = 'in_stores'
SERIAL_ISSUED = 'issued'

#: 出库类型 → 库存移动类型（头优先）
MOVEMENT_TYPE_BY_ISSUE_TYPE: Dict[str, str] = {
    'production_issue': 'ISSUE_TO_WO',
    'asset_issue': 'ISSUE_TO_ASSET',
    'expense_issue': 'ISSUE_TO_COST_CENTER',
    'project_issue': 'ISSUE_TO_PROJECT',
}
#: other_issue 时按行 charge_basis 兜底（存货消耗统一落 ISSUE_TO_WO）
MOVEMENT_TYPE_BY_CHARGE_BASIS: Dict[str, str] = {
    'inventory': 'ISSUE_TO_WO',
    'project': 'ISSUE_TO_PROJECT',
    'expense': 'ISSUE_TO_COST_CENTER',
    'asset': 'ISSUE_TO_ASSET',
}
MOVEMENT_TYPE_FALLBACK = 'ISSUE_TO_WO'
MOVEMENT_TYPE_ASSET = 'ISSUE_TO_ASSET'

#: 记账口径 → 成本归属必填字段（守卫强制）
CHARGE_BASIS_REQUIRED_FIELD: Dict[str, str] = {
    'asset': 'asset_category_code',
    'project': 'project_id',
    'expense': 'cost_center_id',
}
CHARGE_BASIS_VALUES: FrozenSet[str] = frozenset(
    {'inventory', 'project', 'expense', 'asset'})

#: 出库可用库位状态（与 inventory_guard 同口径）
_ACTIVE_ORG_STATUSES = ('active', 'enabled', '1')

#: doc_flow 边规则标识（规则未注册时 attach_edge 只告警，不阻断业务）
EDGE_LINE_TO_TXN = 'issue_line_to_inventory_txn'
EDGE_LINE_TO_CARD = 'issue_line_to_asset_card'
EDGE_ALLOCATION_TO_LINE = 'allocation_to_issue_line'


class InventoryIssueError(ValueError):
    """领料出库单业务错误（机器可读 code + 阻断明细）。"""

    def __init__(self, code: str, message: str,
                 details: Optional[Dict[str, Any]] = None):
        self.code = code
        self.details = details or {}
        super().__init__('{0}: {1}'.format(code, message))


def _now() -> str:
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _num(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _day(value: Any) -> str:
    if isinstance(value, datetime):
        return value.strftime('%Y-%m-%d')
    if isinstance(value, date):
        return value.strftime('%Y-%m-%d')
    return str(value)[:10]


class _SameTxnDataSource:
    """把编号引擎的独立短事务折叠进外层事务的只读代理。

    ``AssetLifecycleService.create_from_inventory_issue`` 必须先取设备号
    （``NumberSequenceEngine.allocate`` 遇 in_transaction 直接抛错），但它
    又必须与出库过账同事务落库。该代理对外呈现 ``in_transaction = False``
    且 ``transaction()`` 为空上下文，全部读写仍落到外层真实 ds，因此：
      · 号段自增与外层业务写一起提交 / 回滚（失败不产生半截数据）；
      · 代理自身从不 commit / rollback，不会提前提交外层事务。
    """

    def __init__(self, ds):
        self._ds = ds

    @property
    def in_transaction(self) -> bool:
        return False

    @contextmanager
    def transaction(self):
        yield

    def commit(self) -> None:  # pragma: no cover - 显式吞掉，避免提前提交
        return None

    def rollback(self) -> None:  # pragma: no cover - 回滚由外层负责
        return None

    def __getattr__(self, name: str):
        return getattr(self._ds, name)


class InventoryIssueService:
    """领料出库单头 / 行 / 过账 / 序列 / 分配 / 建卡 / 红冲。"""

    def __init__(self, data_source=None):
        if data_source is None:
            from meta.core.db_path import get_meta_db_path
            from meta.core.datasource import get_data_source
            data_source = get_data_source(
                'sqlite', database=get_meta_db_path())
        self.ds = data_source
        self._enum_cache: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}

    # ------------------------------------------------------------------ 枚举
    def _enum_values(self, object_id: str, field_id: str) -> List[Dict[str, Any]]:
        """从 YAML registry 读取字段枚举（含 category），实例内缓存。"""
        key = (object_id, field_id)
        if key in self._enum_cache:
            return self._enum_cache[key]
        values: List[Dict[str, Any]] = []
        try:
            from meta import registry, get_meta_object
            from meta.core.yaml_loader import get_yaml_schema_dir, register_from_directory
            if not registry.list_objects():
                register_from_directory(get_yaml_schema_dir())
            obj = get_meta_object(object_id)
            field = obj.get_field(field_id) if obj is not None else None
            if field is not None and field.enum_values:
                values = list(field.enum_values)
        except Exception:  # noqa: BLE001 - registry 未就绪时退化为空集合
            logger.warning('读取枚举失败：%s.%s', object_id, field_id, exc_info=True)
        self._enum_cache[key] = values
        return values

    def _inactive_values(self, object_id: str, field_id: str) -> FrozenSet[str]:
        """终态派生：枚举 category == 'inactive'（禁止按值名硬编码）。"""
        return frozenset(
            str(v.get('value'))
            for v in self._enum_values(object_id, field_id)
            if v.get('category') == 'inactive'
        )

    def _is_inactive(self, value: Any) -> bool:
        return str(value or '') in self._inactive_values(ENTITY, 'status')

    # ------------------------------------------------------------------ 读
    def _get_header(self, issue_id: Any) -> Dict[str, Any]:
        if _blank(issue_id):
            raise InventoryIssueError('ISSUE_NOT_FOUND', '出库单 id 不能为空')
        rows = self.ds.find(HEADER_TABLE, {'id': issue_id})
        if not rows:
            raise InventoryIssueError(
                'ISSUE_NOT_FOUND', '出库单 {0} 不存在'.format(issue_id),
                {'inventory_issue_id': issue_id})
        return rows[0]

    def _get_lines(self, issue_id: Any) -> List[Dict[str, Any]]:
        return self.ds.query(
            'SELECT * FROM %s WHERE inventory_issue_id = ? '
            'ORDER BY line_no, id' % LINE_TABLE, [issue_id])

    def _get_item(self, item_id: Any) -> Dict[str, Any]:
        rows = self.ds.find(ITEM_TABLE, {'id': item_id}) if not _blank(item_id) else []
        if not rows:
            raise InventoryIssueError(
                'ISSUE_STATE_INVALID', '物料 {0} 不存在'.format(item_id),
                {'item_id': item_id})
        return rows[0]

    def _get_serial(self, serial_id: Any) -> Dict[str, Any]:
        rows = self.ds.find(SERIAL_TABLE, {'id': serial_id}) if not _blank(serial_id) else []
        if not rows:
            raise InventoryIssueError(
                'ISSUE_SERIAL_NOT_IN_STORES', '序列号 {0} 不存在'.format(serial_id),
                {'serial_id': serial_id})
        return rows[0]

    def _line_serial_links(self, line_id: Any) -> List[Dict[str, Any]]:
        return self.ds.query(
            'SELECT id, serial_id, doc_id FROM document_serial_links '
            'WHERE doc_type = ? AND line_id = ? ORDER BY id',
            [ENTITY, line_id])

    # ------------------------------------------------------------------ 取号
    def _header_type(self) -> Dict[str, Any]:
        """标准出库单类型（scope_bo + header + ISSUE_STD 优先）。"""
        rows = self.ds.query(
            'SELECT id, code, number_sequence_id FROM %s '
            "WHERE scope_bo = ? AND level = 'header' AND status = 'active' "
            'ORDER BY CASE WHEN code = ? THEN 0 ELSE 1 END, id LIMIT 1'
            % TYPE_TABLE, [HEADER_SCOPE_BO, DEFAULT_HEADER_TYPE_CODE])
        if not rows:
            raise InventoryIssueError(
                'ISSUE_STATE_INVALID',
                '缺少出库单类型（scope_bo={0}）'.format(HEADER_SCOPE_BO))
        return rows[0]

    def _allocate_issue_no(self, header_type: Dict[str, Any],
                           issue_date: Any) -> Optional[str]:
        """取号（必须在事务外调用；已带号或未绑序列返回 None）。"""
        from meta.services.document_number_service import (
            DocumentNumberError as _DocError,
            DocumentNumberService as _DocService)
        try:
            return _DocService(self.ds).allocate_for(
                ENTITY, {'document_type_id': header_type['id'],
                         'issue_date': issue_date})
        except _DocError as error:
            raise InventoryIssueError(
                'ISSUE_STATE_INVALID', '出库单取号失败：{0}'.format(error),
                {'field': 'issue_no'}) from error

    # ------------------------------------------------------------------ 守卫
    def _guard_state(self, header: Dict[str, Any], expected: Iterable[str],
                     action: str) -> str:
        status = str(header.get('status') or '')
        allowed = set(expected)
        if status not in allowed:
            raise InventoryIssueError(
                'ISSUE_STATE_INVALID',
                '出库单 {0} 当前状态 {1}，不能执行 {2}'.format(
                    header.get('issue_no') or header.get('id'), status, action),
                {'status': status, 'allowed': sorted(allowed)})
        return status

    def _resolve_movement_type(self, header: Dict[str, Any],
                               line: Dict[str, Any]) -> str:
        """头 issue_type 优先，行 charge_basis 兜底（前端禁止传移动类型）。"""
        issue_type = str(header.get('issue_type') or '').strip()
        if MOVEMENT_TYPE_BY_ISSUE_TYPE.get(issue_type):
            return MOVEMENT_TYPE_BY_ISSUE_TYPE[issue_type]
        charge_basis = str(line.get('charge_basis') or 'inventory').strip().lower()
        return (MOVEMENT_TYPE_BY_CHARGE_BASIS.get(charge_basis)
                or MOVEMENT_TYPE_FALLBACK)

    def _guard_lines(self, header: Dict[str, Any],
                     lines: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """行级校验：物料 / 服务拒绝 / 库位组织 / 批次 / 记账口径 / 分配量 / 序列。"""
        if not lines:
            raise InventoryIssueError('ISSUE_STATE_INVALID', '出库单没有有效出库行')
        org_id = header.get('org_id')
        normalized: List[Dict[str, Any]] = []
        for line in lines:
            qty = _num(line.get('qty'))
            if qty <= 0:
                raise InventoryIssueError(
                    'ISSUE_STATE_INVALID',
                    '出库行 {0} 数量必须大于 0'.format(line.get('line_no')),
                    {'line_id': line.get('id'), 'qty': qty})
            item = self._get_item(line.get('item_id'))
            if str(item.get('item_type') or '').strip().lower() == 'service':
                raise InventoryIssueError(
                    'ISSUE_STATE_INVALID',
                    '出库行 {0} 物料为服务类型，不允许出库'.format(line.get('line_no')),
                    {'line_id': line.get('id'), 'item_id': item.get('id')})
            uom_id = line.get('uom_id') or item.get('base_uom')
            if _blank(uom_id):
                raise InventoryIssueError(
                    'ISSUE_STATE_INVALID',
                    '出库行 {0} 缺少计量单位'.format(line.get('line_no')),
                    {'line_id': line.get('id')})
            location_id = line.get('from_location_id') or header.get('location_id')
            self._guard_location(location_id, org_id, line)
            self._guard_batch(line.get('batch_id'), line.get('item_id'), org_id, line)
            self._guard_charge_basis(line)
            self._guard_allocation_cap(line, qty)
            self._guard_serials(header, line, item, qty)
            normalized.append({
                'line': line,
                'item': item,
                'qty': qty,
                'uom_id': uom_id,
                'location_id': location_id,
                'batch_id': line.get('batch_id') or None,
                'movement_type': self._resolve_movement_type(header, line),
            })
        return normalized

    def _guard_location(self, location_id: Any, org_id: Any,
                        line: Dict[str, Any]) -> None:
        rows = self.ds.find(LOCATION_TABLE, {'id': location_id}) \
            if not _blank(location_id) else []
        if not rows:
            raise InventoryIssueError(
                'ISSUE_LOCATION_ORG_MISMATCH',
                '出库行 {0} 的发料库位 {1} 不存在'.format(
                    line.get('line_no'), location_id),
                {'line_id': line.get('id'), 'location_id': location_id})
        location_org = rows[0].get('org_id')
        if _blank(location_org) or str(location_org) != str(org_id):
            raise InventoryIssueError(
                'ISSUE_LOCATION_ORG_MISMATCH',
                '发料库位 {0} 归属组织 {1}，与单据组织 {2} 不一致'.format(
                    location_id, location_org, org_id),
                {'line_id': line.get('id'), 'location_id': location_id,
                 'location_org_id': location_org, 'org_id': org_id})

    def _guard_batch(self, batch_id: Any, item_id: Any, org_id: Any,
                     line: Dict[str, Any]) -> None:
        if _blank(batch_id):
            return
        rows = self.ds.find(BATCH_TABLE, {'id': batch_id})
        if not rows:
            raise InventoryIssueError(
                'ISSUE_LOCATION_ORG_MISMATCH',
                '出库行 {0} 的批次 {1} 不存在'.format(line.get('line_no'), batch_id),
                {'line_id': line.get('id'), 'batch_id': batch_id})
        batch = rows[0]
        if (str(batch.get('item_id')) != str(item_id)
                or str(batch.get('org_id')) != str(org_id)):
            raise InventoryIssueError(
                'ISSUE_LOCATION_ORG_MISMATCH',
                '批次 {0} 的物料 / 组织与出库行不一致'.format(batch_id),
                {'line_id': line.get('id'), 'batch_id': batch_id,
                 'batch_item_id': batch.get('item_id'),
                 'batch_org_id': batch.get('org_id')})

    def _guard_charge_basis(self, line: Dict[str, Any]) -> None:
        basis = str(line.get('charge_basis') or 'inventory').strip().lower()
        if basis not in CHARGE_BASIS_VALUES:
            raise InventoryIssueError(
                'ISSUE_CHARGE_BASIS_INCOMPLETE',
                '未知记账口径 {0}'.format(basis),
                {'line_id': line.get('id'), 'charge_basis': basis})
        required = CHARGE_BASIS_REQUIRED_FIELD.get(basis)
        if required and _blank(line.get(required)):
            raise InventoryIssueError(
                'ISSUE_CHARGE_BASIS_INCOMPLETE',
                '记账口径 {0} 缺少归属字段 {1}'.format(basis, required),
                {'line_id': line.get('id'), 'charge_basis': basis,
                 'missing': required})

    def _guard_allocation_cap(self, line: Dict[str, Any], qty: float) -> None:
        """单据行数量不得超过其挂载分配的可用数量。"""
        rows = self.ds.query(
            'SELECT id, qty FROM %s WHERE target_bo = ? AND target_line_id = ? '
            "AND status = 'active'" % ALLOCATION_TABLE,
            [ENTITY, line.get('id')])
        if not rows:
            return
        allocated = sum(_num(row.get('qty')) for row in rows)
        if qty > allocated + 1e-9:
            raise InventoryIssueError(
                'ISSUE_QTY_EXCEEDS_ALLOCATION',
                '出库行 {0} 数量 {1} 超过分配量 {2}'.format(
                    line.get('line_no'), qty, allocated),
                {'line_id': line.get('id'), 'qty': qty,
                 'allocated_qty': allocated})

    def _guard_serials(self, header: Dict[str, Any], line: Dict[str, Any],
                       item: Dict[str, Any], qty: float) -> None:
        if not int(item.get('serial_tracked') or 0):
            return
        links = self._line_serial_links(line.get('id'))
        if len(links) != int(qty):
            raise InventoryIssueError(
                'ISSUE_SERIAL_QTY_MISMATCH',
                '序列件行 {0} 指定序列 {1} 个，与数量 {2} 不符'.format(
                    line.get('line_no'), len(links), int(qty)),
                {'line_id': line.get('id'), 'qty': qty,
                 'serial_count': len(links)})
        for link in links:
            serial = self._get_serial(link.get('serial_id'))
            if (str(serial.get('usage_status') or '') != SERIAL_IN_STORES
                    or str(serial.get('org_id')) != str(header.get('org_id'))):
                raise InventoryIssueError(
                    'ISSUE_SERIAL_NOT_IN_STORES',
                    '序列号 {0} 不在本组织在库状态'.format(serial.get('serial_no')),
                    {'line_id': line.get('id'),
                     'serial_id': serial.get('id'),
                     'serial_no': serial.get('serial_no'),
                     'usage_status': serial.get('usage_status'),
                     'org_id': serial.get('org_id')})

    # ------------------------------------------------------------------ 状态机
    def submit(self, issue_id: Any, actor: Optional[str] = None) -> Dict[str, Any]:
        """draft → submitted（幂等；补号必须在事务外）。"""
        header = self._get_header(issue_id)
        status = str(header.get('status') or '')
        if status == STATUS_SUBMITTED:
            return self._summary(header, already=True)
        self._guard_state(header, (STATUS_DRAFT,), 'submit')
        lines = self._get_lines(header['id'])
        self._guard_lines(header, lines)
        issue_no = header.get('issue_no')
        if _blank(issue_no):
            issue_no = self._allocate_issue_no(self._header_type(),
                                               header.get('issue_date'))
        now = _now()
        with self.ds.transaction():
            self.ds.update(HEADER_TABLE, header['id'], {
                'status': STATUS_SUBMITTED,
                'issue_no': issue_no or header.get('issue_no'),
                'version': int(header.get('version') or 0) + 1,
                'updated_at': now,
            })
        return {'inventory_issue_id': header['id'],
                'issue_no': issue_no or header.get('issue_no'),
                'status': STATUS_SUBMITTED}

    def approve(self, issue_id: Any, approved_by: Optional[str] = None,
                actor: Optional[str] = None) -> Dict[str, Any]:
        """submitted → approved（幂等）。"""
        header = self._get_header(issue_id)
        status = str(header.get('status') or '')
        if status == STATUS_APPROVED:
            return self._summary(header, already=True)
        self._guard_state(header, (STATUS_SUBMITTED,), 'approve')
        now = _now()
        with self.ds.transaction():
            self.ds.update(HEADER_TABLE, header['id'], {
                'status': STATUS_APPROVED,
                'approved_by': approved_by or actor or header.get('approved_by'),
                'version': int(header.get('version') or 0) + 1,
                'updated_at': now,
            })
        return {'inventory_issue_id': header['id'],
                'issue_no': header.get('issue_no'),
                'status': STATUS_APPROVED,
                'approved_by': approved_by or actor}

    def close(self, issue_id: Any, actor: Optional[str] = None) -> Dict[str, Any]:
        """issued → closed（幂等）。"""
        header = self._get_header(issue_id)
        status = str(header.get('status') or '')
        if status == STATUS_CLOSED:
            return self._summary(header, already=True)
        self._guard_state(header, (STATUS_ISSUED,), 'close')
        now = _now()
        with self.ds.transaction():
            self.ds.update(HEADER_TABLE, header['id'], {
                'status': STATUS_CLOSED,
                'closed_at': now,
                'version': int(header.get('version') or 0) + 1,
                'updated_at': now,
            })
        return {'inventory_issue_id': header['id'],
                'issue_no': header.get('issue_no'),
                'status': STATUS_CLOSED,
                'closed_at': now}

    def cancel(self, issue_id: Any, remark: Optional[str] = None,
               actor: Optional[str] = None) -> Dict[str, Any]:
        """draft / submitted / approved → cancelled；分配解除指向（尽力而为）。"""
        header = self._get_header(issue_id)
        status = str(header.get('status') or '')
        if status == STATUS_CANCELLED:
            return self._summary(header, already=True)
        if status not in CANCELLABLE_STATUSES:
            raise InventoryIssueError(
                'ISSUE_STATE_INVALID',
                '出库单 {0} 已出库 / 已终态，不能取消'.format(
                    header.get('issue_no') or header.get('id')),
                {'status': status})
        now = _now()
        with self.ds.transaction():
            self.ds.update(HEADER_TABLE, header['id'], {
                'status': STATUS_CANCELLED,
                'remark': remark or header.get('remark'),
                'version': int(header.get('version') or 0) + 1,
                'updated_at': now,
            })
            self._release_allocations(header['id'], now)
        return {'inventory_issue_id': header['id'],
                'issue_no': header.get('issue_no'),
                'status': STATUS_CANCELLED}

    def _release_allocations(self, issue_id: Any, now: str) -> int:
        """解除分配指向（target_id / target_line_id 归零，分配保持 active）。"""
        rows = self.ds.query(
            'SELECT id FROM %s WHERE target_bo = ? AND target_id = ?'
            % ALLOCATION_TABLE, [ENTITY, issue_id])
        released = 0
        for row in rows:
            try:
                self.ds.update(ALLOCATION_TABLE, row['id'], {
                    'target_id': 0, 'target_line_id': 0, 'updated_at': now})
                released += 1
            except Exception as error:  # noqa: BLE001 - 唯一索引冲突时保留原指向
                logger.warning('[inventory_issue] 分配 %s 解除指向失败: %s',
                               row['id'], error)
        return released

    # ------------------------------------------------------------------ 出库
    def issue(self, issue_id: Any, actor: Optional[str] = None) -> Dict[str, Any]:
        """approved → issued：过账 / 序列 / 行头状态 / 分配回写 / 建卡（单事务）。"""
        header = self._get_header(issue_id)
        status = str(header.get('status') or '')
        if status == STATUS_ISSUED:
            # 幂等：直接回放原事务，不产生第二笔库存事实
            return self._issue_result(header)
        if status != STATUS_APPROVED:
            raise InventoryIssueError(
                'ISSUE_STATE_INVALID',
                '出库单 {0} 状态 {1}，只有 approved 才能出库'.format(
                    header.get('issue_no') or header.get('id'), status),
                {'status': status})
        lines = self._get_lines(header['id'])
        normalized = self._guard_lines(header, lines)
        event_key = 'inventory_issue:{0}:issue'.format(header['id'])
        now = _now()
        try:
            with self.ds.transaction():
                posted = InventoryPostingService(self.ds).post(
                    [self._entry(header, item) for item in normalized],
                    self._source(header, event_key, actor))
                if posted.get('skipped'):
                    raise InventoryIssueError(
                        'ISSUE_STATE_INVALID', '库存过账开关关闭，无法出库',
                        {'reason': posted.get('reason')})
                # 过账返回的 created 行不含 source_line_id，按事件键回查更稳
                # （同事务内可见刚写入的分录，且天然覆盖幂等命中场景）
                txn_by_line = self._txn_by_line(event_key)
                equipment_ids: List[int] = []
                for item in normalized:
                    line = item['line']
                    txn = txn_by_line.get(str(line.get('id')))
                    if txn is None:
                        raise InventoryIssueError(
                            'ISSUE_STATE_INVALID', '库存过账未返回行事务',
                            {'line_id': line.get('id')})
                    self._issue_line_effects(header, item, txn, actor)
                    self.ds.update(LINE_TABLE, line['id'], {
                        'issued_qty': item['qty'],
                        'line_status': LINE_STATUS_ISSUED,
                        'updated_at': now,
                    })
                    attach_edge(
                        self.ds, None, EDGE_LINE_TO_TXN, line['id'], txn['id'],
                        item['qty'], target_item=str(line.get('item_id')),
                        unit=str(item['uom_id']), derived_by=actor or '')
                    if item['movement_type'] == MOVEMENT_TYPE_ASSET:
                        equipment_ids.extend(
                            self._create_cards(header, item, txn, actor))
                self._writeback_allocations(header['id'], normalized, now)
                self.ds.update(HEADER_TABLE, header['id'], {
                    'status': STATUS_ISSUED,
                    'version': int(header.get('version') or 0) + 1,
                    'updated_at': now,
                })
                self._emit(INVENTORY_ISSUED, header['id'], {
                    'inventory_issue_id': header['id'],
                    'issue_no': header.get('issue_no'),
                    'org_id': header.get('org_id'),
                    'transaction_ids': [txn['id'] for txn in txn_by_line.values()],
                    'equipment_ids': equipment_ids,
                }, dedupe_key=event_key)
        except InventoryIssueError:
            raise
        except InventoryError as error:
            raise self._translate_inventory_error(error) from error
        except (AssetLifecycleError, SerialNumberError,
                DocumentNumberError) as error:
            raise InventoryIssueError(
                'ISSUE_STATE_INVALID', str(error),
                {'cause': type(error).__name__}) from error
        return self._issue_result(header, equipment_ids=None)

    def _entry(self, header: Dict[str, Any],
               item: Dict[str, Any]) -> Dict[str, Any]:
        line = item['line']
        return {
            'transaction_type': item['movement_type'],
            'transaction_date': header.get('issue_date'),
            'org_id': header.get('org_id'),
            'location_id': item['location_id'],
            'item_id': line.get('item_id'),
            'uom_id': item['uom_id'],
            'qty': item['qty'],
            'direction': 'out',
            'batch_id': item['batch_id'],
            'stock_status': 'unrestricted',
            'source_line_id': line.get('id'),
            'remark': header.get('remark'),
        }

    def _source(self, header: Dict[str, Any], event_key: str,
                actor: Optional[str]) -> Dict[str, Any]:
        return {
            'source_event_key': event_key,
            'source_doc_type': ENTITY,
            'source_doc_id': header['id'],
            'transaction_date': header.get('issue_date'),
            'created_by': actor,
            'remark': header.get('remark'),
        }

    def _issue_line_effects(self, header: Dict[str, Any], item: Dict[str, Any],
                            txn: Dict[str, Any], actor: Optional[str]) -> None:
        """序列推进 + 过账链接（资产建卡按事务拆分卡片时依赖该链接）。"""
        line = item['line']
        if not int(item['item'].get('serial_tracked') or 0):
            return
        now = _now()
        for link in self._line_serial_links(line.get('id')):
            serial = self._get_serial(link.get('serial_id'))
            self.ds.insert(SERIAL_TXN_TABLE, {
                'serial_id': serial.get('id'),
                'inventory_transaction_id': txn.get('id'),
                'txn_type': 'issue',
                'txn_date': now,
                'org_from_id': header.get('org_id'),
                'org_to_id': None,
                'location_from_id': item['location_id'],
                'location_to_id': None,
                'batch_from_id': item['batch_id'],
                'batch_to_id': None,
                'usage_from': SERIAL_IN_STORES,
                'usage_to': SERIAL_ISSUED,
                'quality_from': serial.get('quality_status'),
                'quality_to': serial.get('quality_status'),
                'doc_type': ENTITY,
                'doc_id': header['id'],
                'line_id': line.get('id'),
                'remark': '领料出库 {0}'.format(header.get('issue_no') or ''),
                'created_by': actor,
                'created_at': now,
            })
            self.ds.update(SERIAL_TABLE, serial.get('id'), {
                'usage_status': SERIAL_ISSUED,
                'current_location_id': None,
                'updated_at': now,
            })
            link_serial(self.ds, 'inventory_transaction', txn.get('id'),
                        line.get('id'), serial.get('id'), 'out')

    def _create_cards(self, header: Dict[str, Any], item: Dict[str, Any],
                      txn: Dict[str, Any], actor: Optional[str]) -> List[int]:
        """资产领用建卡（同事务；编号引擎的独立事务由代理折叠）。"""
        line = item['line']
        service = AssetLifecycleService(_SameTxnDataSource(self.ds))
        result = service.create_from_inventory_issue(
            txn['id'], asset_class=line.get('asset_category_code'), actor=actor)
        equipment_ids = list(result.get('equipment_ids') or [])
        for equipment_id in equipment_ids:
            attach_edge(
                self.ds, None, EDGE_LINE_TO_CARD, line['id'], equipment_id, 1,
                target_item=str(line.get('item_id')), unit='unit',
                derived_by=actor or '')
        return equipment_ids

    def _writeback_allocations(self, header_id: Any,
                               normalized: List[Dict[str, Any]],
                               now: str) -> int:
        """分配消耗回写：保持指向并刷新时间戳（消耗语义由单据状态表达）。"""
        written = 0
        for item in normalized:
            line = item['line']
            rows = self.ds.query(
                'SELECT id FROM %s WHERE target_bo = ? AND target_id = ? '
                "AND target_line_id = ? AND status = 'active'"
                % ALLOCATION_TABLE,
                [ENTITY, header_id, line.get('id')])
            for row in rows:
                self.ds.update(ALLOCATION_TABLE, row['id'],
                               {'updated_at': now})
                written += 1
        return written

    def _txn_by_line(self, event_key: str) -> Dict[str, Dict[str, Any]]:
        """按来源行索引出库分录（排除红字分录）。"""
        rows = self.ds.query(
            'SELECT id, source_line_id FROM %s WHERE source_event_key = ? '
            'AND (reversal_of_transaction_id IS NULL OR '
            'reversal_of_transaction_id = 0) ORDER BY id' % TXN_TABLE,
            [event_key])
        return {str(row.get('source_line_id')): row for row in rows}

    def _issue_result(self, header: Dict[str, Any],
                      equipment_ids: Optional[List[int]] = None) -> Dict[str, Any]:
        event_key = 'inventory_issue:{0}:issue'.format(header['id'])
        txns = self.ds.query(
            'SELECT * FROM %s WHERE source_event_key = ? ORDER BY id'
            % TXN_TABLE, [event_key])
        txn_ids = [row['id'] for row in txns]
        if equipment_ids is None:
            cards = self.ds.query(
                'SELECT id FROM equipment WHERE source_inventory_txn_id IN (%s) '
                'ORDER BY id' % ','.join(['?'] * len(txn_ids)), txn_ids) \
                if txn_ids else []
            equipment_ids = [row['id'] for row in cards]
        return {
            'inventory_issue_id': header['id'],
            'issue_no': header.get('issue_no'),
            'status': STATUS_ISSUED,
            'already_issued': True,
            'transactions': txns,
            'transaction_ids': txn_ids,
            'equipment_ids': equipment_ids,
        }

    def _translate_inventory_error(self, error: InventoryError) -> InventoryIssueError:
        code = str(getattr(error, 'code', '') or '')
        details = getattr(error, 'details', None) or {}
        if code.startswith('INV_NEGATIVE') or code == 'INV_INSUFFICIENT':
            return InventoryIssueError('ISSUE_INSUFFICIENT_ONHAND', str(error), details)
        if code in ('INV_LOCATION_ORG_MISMATCH', 'INV_BATCH_MISMATCH',
                    'INV_LOCATION_INVALID'):
            return InventoryIssueError('ISSUE_LOCATION_ORG_MISMATCH', str(error), details)
        return InventoryIssueError('ISSUE_STATE_INVALID', str(error), details)

    # ------------------------------------------------------------------ 红冲
    def reverse(self, issue_id: Any, remark: Optional[str] = None,
                actor: Optional[str] = None) -> Dict[str, Any]:
        """issued → reversed：红字单 + REVERSAL 事务 + 序列回库 + 卡状态校验。

        [P4] 执行链路由 `doc_effect.reversal` 声明驱动（红字创建器 + 写面 + 状态推进），
        本方法只保留：幂等/状态/事实前置判断、单号预分配、错误映射与事件。
        """
        header = self._get_header(issue_id)
        status = str(header.get('status') or '')
        if status == STATUS_REVERSED:
            return self._reverse_result(header)
        if status != STATUS_ISSUED:
            raise InventoryIssueError(
                'ISSUE_STATE_INVALID',
                '出库单 {0} 状态 {1}，只有 issued 才能红冲'.format(
                    header.get('issue_no') or header.get('id'), status),
                {'status': status})
        original = self.ds.query(
            'SELECT * FROM %s WHERE source_event_key = ? '
            'AND reversal_of_transaction_id IS NULL ORDER BY id' % TXN_TABLE,
            ['inventory_issue:{0}:issue'.format(header['id'])])
        if not original:
            raise InventoryIssueError(
                'ISSUE_NOT_REVERSIBLE',
                '出库单 {0} 没有可红冲的库存事务'.format(
                    header.get('issue_no') or header['id']),
                {'inventory_issue_id': header['id']})
        txn_ids = [row['id'] for row in original]
        # 逆向前置矩阵在事务外先判（保持「先失败、不占号」）
        self.reverse_guard(txn_ids)

        today = _day(date.today())
        red_no = self._allocate_issue_no(self._header_type(), today)
        if _blank(red_no):
            raise InventoryIssueError(
                'ISSUE_STATE_INVALID', '红字出库单取号失败', {'field': 'issue_no'})
        try:
            outcome = reversal_orchestrator.execute(
                self.ds, schema_id=ENTITY, doc_id=header['id'],
                reason=remark or '',
                user_info={'user_id': actor} if actor else None,
                params={'issue_no': red_no, 'issue_date': today,
                        'remark': remark, 'actor': actor or ''})
        except ReversalError as error:
            raise self._reversal_error(error) from error

        if outcome.replay:
            return self._reverse_result(header)
        document = outcome.document or {}
        faces = outcome.faces or {}
        red_id = document.get('id')
        red_issue_no = document.get('issue_no') or red_no
        self._emit(INVENTORY_ISSUE_REVERSED, header['id'], {
            'inventory_issue_id': header['id'],
            'issue_no': header.get('issue_no'),
            'red_issue_id': red_id,
            'red_issue_no': red_issue_no,
            'transaction_ids': (faces.get('inventory') or {}).get('txn_ids') or [],
            'equipment_ids': (faces.get('equipment') or {}).get('equipment_ids') or [],
        }, dedupe_key='inventory_issue:{0}:reverse'.format(header['id']))
        return self._reverse_result(header, red_id=red_id, red_no=red_issue_no)

    def create_reversal_document(self, issue_id: Any, *,
                                 issue_no: Optional[str] = None,
                                 issue_date: Optional[str] = None,
                                 remark: Optional[str] = None,
                                 actor: Optional[str] = None) -> Dict[str, Any]:
        """红字单创建器（`reversal.create_document` 引用）。

        只负责单据事实：红字头 + 行镜像（原单保留）；库存 / 序列 / 边 / 卡与
        抬头状态由编排器的写面执行。
        """
        existing = self.ds.query(
            'SELECT id, issue_no FROM %s WHERE reversal_of_issue_id = ? '
            'ORDER BY id DESC LIMIT 1' % HEADER_TABLE, [issue_id])
        if existing:
            return {'id': existing[0].get('id'),
                    'issue_no': existing[0].get('issue_no'), 'replay': True}
        header = self._get_header(issue_id)
        lines = self._get_lines(header['id'])
        now = _now()
        red_no = issue_no or self._allocate_issue_no(
            self._header_type(), issue_date or _day(date.today()))
        if _blank(red_no):
            raise InventoryIssueError(
                'ISSUE_STATE_INVALID', '红字出库单取号失败', {'field': 'issue_no'})
        red_id = self._insert_red_letter(header, lines, red_no, remark, actor, now)
        return {
            'id': red_id,
            'issue_no': red_no,
            'transaction_date': issue_date or _day(date.today()),
            # doc_flow 面按「原单行」补偿边（红字行不挂正向边）
            'line_ids': [line['id'] for line in lines],
            'source_line_ids': [line['id'] for line in lines],
            'actor': actor or '',
        }

    @staticmethod
    def _reversal_error(error: ReversalError) -> 'InventoryIssueError':
        """编排器错误 → 既有领料错误码（保持 API 契约）。"""
        code = str(getattr(error, 'rule', '') or getattr(error, 'code', '') or '')
        if code == 'ISSUE_NOT_REVERSIBLE':
            return InventoryIssueError('ISSUE_NOT_REVERSIBLE', str(error),
                                       {'cause': code})
        return InventoryIssueError('ISSUE_STATE_INVALID', str(error),
                                   {'cause': code or 'REVERSAL'})

    def reverse_guard(self, txn_ids: List[int]) -> List[Dict[str, Any]]:
        """逆向前置矩阵：仅 IN_STOCK / RETIRED 可红冲，且在库卡不得已资本化。"""
        if not txn_ids:
            return []
        cards = self.ds.query(
            'SELECT id, equipment_no, lifecycle_status, capitalization_status '
            'FROM equipment WHERE source_inventory_txn_id IN (%s) ORDER BY id'
            % ','.join(['?' for _ in txn_ids]), txn_ids)
        blocked: List[Dict[str, Any]] = []
        for card in cards:
            lifecycle = str(card.get('lifecycle_status') or '').upper()
            cap = str(card.get('capitalization_status') or '').upper()
            if cap in ('CAPITALIZED', 'PENDING_REVIEW'):
                blocked.append({'equipment_id': card['id'],
                                'reason': 'CAPITALIZED',
                                'capitalization_status': cap})
            elif lifecycle in ('IN_STOCK', 'RETIRED', ''):
                continue
            else:
                blocked.append({'equipment_id': card['id'],
                                'reason': 'INSTALLED_OR_IN_SERVICE',
                                'lifecycle_status': lifecycle})
        if blocked:
            raise InventoryIssueError(
                'ISSUE_NOT_REVERSIBLE',
                '出库单设备卡已安装使用或已资本化，不能直接红冲',
                {'blocked': blocked})
        return cards

    def _insert_red_letter(self, header: Dict[str, Any],
                           lines: List[Dict[str, Any]], red_no: str,
                           remark: Optional[str], actor: Optional[str],
                           now: str) -> int:
        """红字单（正向单保留；红字单 status=reversed 作终态凭证）。"""
        red_id = self.ds.insert(HEADER_TABLE, {
            'issue_no': red_no,
            'document_type_id': header.get('document_type_id'),
            'issue_date': _day(date.today()),
            'org_id': header.get('org_id'),
            'location_id': header.get('location_id'),
            'issue_type': header.get('issue_type'),
            'source_doc_type': None,
            'source_doc_id': None,
            'requested_by': header.get('requested_by'),
            'approved_by': header.get('approved_by'),
            'status': STATUS_REVERSED,
            'reversal_of_issue_id': header['id'],
            'version': 0,
            'remark': remark or '红冲出库单 {0}'.format(header.get('issue_no') or ''),
            'created_at': now,
            'updated_at': now,
        })
        for line in lines:
            self.ds.insert(LINE_TABLE, {
                'inventory_issue_id': red_id,
                'line_no': line.get('line_no'),
                'item_id': line.get('item_id'),
                'uom_id': line.get('uom_id'),
                'qty': _num(line.get('issued_qty')) or _num(line.get('qty')),
                'from_location_id': line.get('from_location_id'),
                'batch_id': line.get('batch_id'),
                'unit_cost': line.get('unit_cost'),
                'charge_basis': line.get('charge_basis'),
                'asset_category_code': line.get('asset_category_code'),
                'project_id': line.get('project_id'),
                'project_task_id': line.get('project_task_id'),
                'cost_center_id': line.get('cost_center_id'),
                'line_status': LINE_STATUS_REVERSED,
                'issued_qty': _num(line.get('issued_qty')) or _num(line.get('qty')),
                'created_at': now,
                'updated_at': now,
            })
        return red_id

    def retire_cards(self, cards: List[Dict[str, Any]], red_no: str,
                      remark: Optional[str], actor: Optional[str]) -> None:
        """在库卡置 RETIRED（不删卡）；已退役的保持原状。"""
        service = AssetLifecycleService(self.ds)
        for card in cards:
            if str(card.get('lifecycle_status') or '').upper() != 'IN_STOCK':
                continue
            service.retire(
                card['id'], retirement_reason=remark or '领料出库红冲',
                retirement_ref=red_no, actor=actor)

    def _reverse_result(self, header: Dict[str, Any],
                        red_id: Any = None,
                        red_no: Optional[str] = None) -> Dict[str, Any]:
        if red_id is None:
            rows = self.ds.query(
                'SELECT id, issue_no FROM %s WHERE reversal_of_issue_id = ? '
                'ORDER BY id DESC LIMIT 1' % HEADER_TABLE, [header['id']])
            if rows:
                red_id = rows[0].get('id')
                red_no = rows[0].get('issue_no')
        txns = self.ds.query(
            'SELECT * FROM %s WHERE source_event_key = ? ORDER BY id' % TXN_TABLE,
            ['inventory_issue:{0}:reverse'.format(header['id'])])
        return {
            'inventory_issue_id': header['id'],
            'issue_no': header.get('issue_no'),
            'status': STATUS_REVERSED,
            'already_reversed': True,
            'red_letter': {'id': red_id, 'issue_no': red_no},
            'transactions': txns,
            'transaction_ids': [row['id'] for row in txns],
        }

    # ------------------------------------------------------------------ 事件
    def _emit(self, event_name: str, issue_id: Any, payload: Dict[str, Any],
              dedupe_key: Optional[str] = None) -> Optional[str]:
        contract = PublisherContract(
            app_id='platform', name=event_name, entity=ENTITY, trigger='manual')
        body = dict(payload)
        body.setdefault('inventory_issue_id', issue_id)
        return enqueue_event(self.ds, contract, issue_id, body,
                             dedupe_key=dedupe_key)

    # ------------------------------------------------------------------ 汇总
    def _summary(self, header: Dict[str, Any], already: bool = False) -> Dict[str, Any]:
        return {
            'inventory_issue_id': header.get('id'),
            'issue_no': header.get('issue_no'),
            'status': header.get('status'),
            'already_done': already,
        }

    # ------------------------------------------------------------------ 建单
    def create_from_allocation(self, allocation_id: Any, issue_date: Any = None,
                               location_id: Any = None, remark: Optional[str] = None,
                               lines: Any = None, requested_by: Optional[str] = None,
                               document_type_id: Any = None,
                               actor: Optional[str] = None) -> Dict[str, Any]:
        """由 active 需求分配生成草稿出库单（委托 from_allocation 模块）。"""
        from meta.services.inventory_issue_from_allocation import (
            InventoryIssueFromAllocationService)
        return InventoryIssueFromAllocationService(self.ds).create_from_allocation(
            allocation_id, issue_date=issue_date, location_id=location_id,
            remark=remark, lines=lines, requested_by=requested_by or actor,
            document_type_id=document_type_id)
