# -*- coding: utf-8 -*-
"""需求分配 → 领料出库单（P0-8b / plan §13.12.2）。

镜像 ``transfer_order_from_allocation``：
  · 只接受 ``demand_allocations.status = active`` 且尚未挂载执行单据的分配；
  · 同一次调用按分配行生成「一张出库单头 + 多行」，行字段沿用分配上的
    记账口径 / 资产类别 / 项目 / 成本中心；
  · 分配回写 ``target_bo = 'inventory_issue'``、``target_id``、``target_line_id``；
  · 写 ``allocation_to_issue_line`` 转单边（规则未注册时仅告警，不阻断）；
  · 幂等：分配已指向本类单据时直接回放已生成的出库单，不重复建单。

与 ``transfer_order_from_allocation`` 的差异：这里不依赖 BO 框架（framework
execute），改用 ``ds.insert/update/query``，便于在内存 SQLite 单测中直接覆盖，
同时保持「头 + 行 + 分配 + 边」在同一事务内落库。
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Any, Dict, List, Optional

from meta.core.doc_flow_conversion import (
    allocate_conversion_number, write_conversion_edge,
)
from meta.services.document_number_service import DocumentNumberError
from meta.services.inventory_issue_service import (
    ALLOCATION_TABLE,
    DEFAULT_HEADER_TYPE_CODE,
    EDGE_ALLOCATION_TO_LINE,
    ENTITY,
    HEADER_SCOPE_BO,
    HEADER_TABLE,
    InventoryIssueError,
    LINE_TABLE,
    LINE_STATUS_DRAFT,
    STATUS_DRAFT,
)
from meta.core.guard_support import is_blank as _blank
from meta.core.coercion import as_float, now_str, today_str
from meta.core.tenant_sql_guard import tenant_scoped_query

logger = logging.getLogger(__name__)

REQUISITION_LINE_TABLE = 'requisition_lines'
LOCATION_TABLE = 'locations'
TYPE_TABLE = 'type_definitions'

#: 未挂载执行单据时 target_bo 的合法空值
_EMPTY_TARGETS = (None, '', 'inventory')

#: 记账口径 → 出库类型
_ISSUE_TYPE_BY_CHARGE_BASIS = {
    'asset': 'asset_issue',
    'project': 'project_issue',
    'expense': 'expense_issue',
    'inventory': 'production_issue',
}
ISSUE_TYPE_MIXED = 'other_issue'


def _num(value: Any) -> float:
    return as_float(value, default=0.0)


def _day(value: Any) -> str:
    if isinstance(value, date):
        return value.strftime('%Y-%m-%d')
    return str(value or '')[:10] or today_str()


def _ids(value: Any) -> List[Any]:
    if isinstance(value, (list, tuple, set)):
        return [item for item in value if not _blank(item)]
    return [value] if not _blank(value) else []


class InventoryIssueFromAllocationService:
    """把 active 需求分配转换为领料出库草稿。"""

    def __init__(self, data_source):
        self.ds = data_source

    # ------------------------------------------------------------------ 读取
    def _load_allocations(self, ids: List[Any]) -> List[Dict[str, Any]]:
        rows = tenant_scoped_query(
            self.ds,
            'SELECT * FROM %s WHERE id IN (%s) ORDER BY id'
            % (ALLOCATION_TABLE, ','.join(['?' for _ in ids])), ids)
        missing = set(str(i) for i in ids) - set(str(r.get('id')) for r in rows)
        if missing:
            raise InventoryIssueError(
                'ISSUE_NOT_FOUND',
                '需求分配不存在：{0}'.format(', '.join(sorted(missing))),
                {'demand_allocation_ids': sorted(missing)})
        return rows

    def _load_requisition_lines(self,
                                allocations: List[Dict[str, Any]]
                                ) -> Dict[Any, Dict[str, Any]]:
        ids = [row.get('demand_line_id') for row in allocations
               if not _blank(row.get('demand_line_id'))]
        if not ids:
            raise InventoryIssueError(
                'ISSUE_STATE_INVALID', '需求分配缺少需求行引用')
        rows = tenant_scoped_query(
            self.ds,
            'SELECT * FROM %s WHERE id IN (%s)'
            % (REQUISITION_LINE_TABLE, ','.join(['?' for _ in ids])), ids)
        return {row['id']: row for row in rows}

    # ------------------------------------------------------------------ 校验
    def _assert_convertible(self, allocations: List[Dict[str, Any]]) -> None:
        for row in allocations:
            if str(row.get('status') or '') != 'active':
                raise InventoryIssueError(
                    'ISSUE_STATE_INVALID',
                    '需求分配 {0} 非有效状态，不能生成出库单'.format(row.get('id')),
                    {'demand_allocation_id': row.get('id'),
                     'status': row.get('status')})
            if str(row.get('demand_bo') or '') != 'requisition':
                raise InventoryIssueError(
                    'ISSUE_STATE_INVALID',
                    '需求分配 {0} 来源 {1} 暂不支持领料出库'.format(
                        row.get('id'), row.get('demand_bo')),
                    {'demand_allocation_id': row.get('id')})
            target_bo = row.get('target_bo')
            target_id = row.get('target_id')
            if target_bo not in _EMPTY_TARGETS and target_id not in (None, 0, ''):
                if target_bo == ENTITY:
                    continue  # 已转换，交给幂等分支
                raise InventoryIssueError(
                    'ISSUE_STATE_INVALID',
                    '需求分配 {0} 已挂载 {1}#{2}'.format(
                        row.get('id'), target_bo, target_id),
                    {'demand_allocation_id': row.get('id'),
                     'target_bo': target_bo, 'target_id': target_id})

    def _existing_issue(self, allocations: List[Dict[str, Any]]) -> Optional[Any]:
        """分配全部指向同一张出库单时返回该头 id（幂等回放）。"""
        targets: Dict[str, Any] = {}
        for row in allocations:
            if row.get('target_bo') != ENTITY or row.get('target_id') in (None, 0, ''):
                return None
            targets[str(row.get('target_id'))] = row.get('target_id')
        if len(targets) != 1:
            raise InventoryIssueError(
                'ISSUE_STATE_INVALID',
                '需求分配已分别挂载到多张出库单，无法合并生成',
                {'target_ids': sorted(targets)})
        return next(iter(targets.values()))

    def _resolve_org(self, allocations: List[Dict[str, Any]],
                     req_lines: Dict[Any, Dict[str, Any]]) -> Any:
        orgs = set()
        for row in allocations:
            line = req_lines.get(row.get('demand_line_id')) or {}
            org = (line.get('resolved_source_org_id')
                   or line.get('requested_source_org_id'))
            if _blank(org):
                raise InventoryIssueError(
                    'ISSUE_STATE_INVALID',
                    '需求行 {0} 缺少发料组织'.format(row.get('demand_line_id')),
                    {'demand_line_id': row.get('demand_line_id')})
            orgs.add(str(org))
        if len(orgs) != 1:
            raise InventoryIssueError(
                'ISSUE_STATE_INVALID',
                '需求分配跨组织，无法合并为一张出库单',
                {'org_ids': sorted(orgs)})
        return list(orgs)[0]

    def _resolve_location(self, allocations: List[Dict[str, Any]],
                          req_lines: Dict[Any, Dict[str, Any]],
                          org_id: Any, location_id: Any) -> Any:
        if not _blank(location_id):
            return self._assert_location(location_id, org_id)
        locations = set()
        for row in allocations:
            line = req_lines.get(row.get('demand_line_id')) or {}
            if not _blank(line.get('deliver_to_location_id')):
                locations.add(str(line.get('deliver_to_location_id')))
        if len(locations) > 1:
            raise InventoryIssueError(
                'ISSUE_LOCATION_ORG_MISMATCH',
                '需求行发料库位不一致，请显式指定库位',
                {'location_ids': sorted(locations)})
        if locations:
            return self._assert_location(next(iter(locations)), org_id)
        orgs = self.ds.find('orgs', {'id': org_id}) if not _blank(org_id) else []
        return orgs[0].get('default_inventory_location_id') if orgs else None

    def _assert_location(self, location_id: Any, org_id: Any) -> Any:
        rows = self.ds.find(LOCATION_TABLE, {'id': location_id})
        if not rows or str(rows[0].get('org_id')) != str(org_id):
            raise InventoryIssueError(
                'ISSUE_LOCATION_ORG_MISMATCH',
                '发料库位 {0} 不存在或不属于组织 {1}'.format(location_id, org_id),
                {'location_id': location_id, 'org_id': org_id})
        return location_id

    def _guard_demand_qty(self, allocations: List[Dict[str, Any]],
                          req_lines: Dict[Any, Dict[str, Any]]) -> None:
        """分配量不得超过需求行数量，且同需求行的有效分配累计不得超量。"""
        per_line: Dict[Any, float] = {}
        for row in allocations:
            line_id = row.get('demand_line_id')
            req_line = req_lines.get(line_id) or {}
            demand_qty = _num(req_line.get('qty'))
            if demand_qty and _num(row.get('qty')) > demand_qty + 1e-9:
                raise InventoryIssueError(
                    'ISSUE_QTY_EXCEEDS_ALLOCATION',
                    '分配 {0} 数量 {1} 超过需求行数量 {2}'.format(
                        row.get('id'), row.get('qty'), demand_qty),
                    {'demand_allocation_id': row.get('id'),
                     'qty': _num(row.get('qty')), 'demand_qty': demand_qty})
            per_line[line_id] = per_line.get(line_id, 0.0) + _num(row.get('qty'))
        for line_id, allocated in per_line.items():
            demand_qty = _num((req_lines.get(line_id) or {}).get('qty'))
            if demand_qty and allocated > demand_qty + 1e-9:
                raise InventoryIssueError(
                    'ISSUE_QTY_EXCEEDS_ALLOCATION',
                    '需求行 {0} 的有效分配累计 {1} 超过需求量 {2}'.format(
                        line_id, allocated, demand_qty),
                    {'demand_line_id': line_id, 'allocated_qty': allocated,
                     'demand_qty': demand_qty})

    def _issue_type(self, allocations: List[Dict[str, Any]]) -> str:
        types = set()
        for row in allocations:
            basis = str(row.get('charge_basis') or 'inventory').lower()
            types.add(_ISSUE_TYPE_BY_CHARGE_BASIS.get(basis, 'production_issue'))
        return next(iter(types)) if len(types) == 1 else ISSUE_TYPE_MIXED

    def _header_type(self, document_type_id: Any) -> Dict[str, Any]:
        if not _blank(document_type_id):
            rows = self.ds.find(TYPE_TABLE, {'id': document_type_id})
            if not rows:
                raise InventoryIssueError(
                    'ISSUE_STATE_INVALID',
                    '出库单类型 {0} 不存在'.format(document_type_id))
            return rows[0]
        rows = tenant_scoped_query(
            self.ds,
            'SELECT id, code FROM %s WHERE scope_bo = ? AND level = ? '
            "AND status = 'active' "
            'ORDER BY CASE WHEN code = ? THEN 0 ELSE 1 END, id LIMIT 1'
            % TYPE_TABLE, [HEADER_SCOPE_BO, 'header', DEFAULT_HEADER_TYPE_CODE])
        if not rows:
            raise InventoryIssueError(
                'ISSUE_STATE_INVALID',
                '缺少出库单类型（scope_bo={0}）'.format(HEADER_SCOPE_BO))
        return rows[0]

    def _allocate_issue_no(self, header_type: Dict[str, Any],
                           issue_date: Any) -> str:
        """取号在事务外（编号引擎硬约束）。"""
        try:
            number = allocate_conversion_number(
                self.ds, ENTITY, document_type_id=header_type['id'],
                business_date=issue_date, date_field='issue_date')
        except DocumentNumberError as error:
            raise InventoryIssueError(
                'ISSUE_STATE_INVALID', '出库单取号失败：{0}'.format(error),
                {'field': 'issue_no'}) from error
        if _blank(number):
            raise InventoryIssueError(
                'ISSUE_STATE_INVALID', '出库单取号失败（未配置序列）',
                {'field': 'issue_no'})
        return number

    # ------------------------------------------------------------------ 主流程
    def create_from_allocation(self, allocation_id: Any, issue_date: Any = None,
                               location_id: Any = None, remark: Optional[str] = None,
                               lines: Any = None, requested_by: Optional[str] = None,
                               document_type_id: Any = None) -> Dict[str, Any]:
        """按需求分配生成领料出库单（CAP-16：同分配集重放返回首次结果）。"""
        ids = _ids(allocation_id)
        if not ids:
            raise InventoryIssueError('ISSUE_NOT_FOUND', '缺少需求分配 id')
        # [CAP-16 2026-11-29] 幂等键 = 分配 id 集（服务端派生、用户不可编辑）
        from meta.core.idempotency import build_key
        from meta.core.task_idempotency import (
            ensure_idempotency_table, idempotency_table_exists, run_idempotent)
        idem_key = build_key(
            'inventory_issue', '-'.join(sorted({str(item) for item in ids})))
        if not idempotency_table_exists(self.ds):
            ensure_idempotency_table(self.ds)
        # 串行重放由「分配已有目标单」业务检查兜底；幂等键只兜并发双建。
        # 取号必须在事务外（NumberSequenceEngine 硬约束）：先准备，再进写入
        prepared = self._prepare_from_allocation(
            ids, issue_date, location_id, remark, lines, requested_by,
            document_type_id)
        if prepared.get('idempotent'):
            return prepared
        outcome = run_idempotent(
            self.ds, idem_key,
            lambda _ds: self._write_from_allocation(prepared))
        result = outcome['result']
        if outcome['status'] == 'duplicate' and isinstance(result, dict):
            result = dict(result)
            result['idempotent'] = True
        return result

    def _prepare_from_allocation(self, ids: List[Any], issue_date: Any,
                                 location_id: Any, remark: Optional[str],
                                 lines: Any, requested_by: Optional[str],
                                 document_type_id: Any) -> Dict[str, Any]:
        """校验 + 取号（取号必须在事务外），返回写入阶段所需上下文。"""
        allocations = self._load_allocations(ids)
        self._assert_convertible(allocations)
        existing = self._existing_issue(allocations)
        if existing is not None:
            header = self.ds.find(HEADER_TABLE, {'id': existing})
            return {
                'inventory_issue_id': existing,
                'issue_no': header[0].get('issue_no') if header else None,
                'status': header[0].get('status') if header else None,
                'allocation_ids': [row['id'] for row in allocations],
                'idempotent': True,
            }
        req_lines = self._load_requisition_lines(allocations)
        self._guard_demand_qty(allocations, req_lines)
        org_id = self._resolve_org(allocations, req_lines)
        location = self._resolve_location(allocations, req_lines, org_id,
                                          location_id)
        issue_type = self._issue_type(allocations)
        header_type = self._header_type(document_type_id)
        issue_day = _day(issue_date)
        issue_no = self._allocate_issue_no(header_type, issue_day)
        line_override = self._line_overrides(lines)
        demands = {str(row.get('demand_id')) for row in allocations}
        return {
            'allocations': allocations,
            'req_lines': req_lines,
            'org_id': org_id,
            'location': location,
            'issue_type': issue_type,
            'header_type': header_type,
            'issue_day': issue_day,
            'issue_no': issue_no,
            'line_override': line_override,
            'source_doc_type': 'requisition' if len(demands) == 1 else None,
            'source_doc_id': next(iter(demands)) if len(demands) == 1 else None,
            'requested_by': requested_by,
            'remark': remark,
            'now': _timestamp(),
            'idempotent': False,
        }

    def _write_from_allocation(self, prepared: Dict[str, Any]) -> Dict[str, Any]:
        """写入阶段（可包在幂等事务内；号码已由准备阶段分配）。"""
        allocations = prepared['allocations']
        req_lines = prepared['req_lines']
        org_id = prepared['org_id']
        location = prepared['location']
        issue_type = prepared['issue_type']
        header_type = prepared['header_type']
        issue_day = prepared['issue_day']
        issue_no = prepared['issue_no']
        line_override = prepared['line_override']
        source_doc_type = prepared['source_doc_type']
        source_doc_id = prepared['source_doc_id']
        requested_by = prepared['requested_by']
        remark = prepared['remark']
        now = prepared['now']
        with self.ds.transaction():
            issue_id = self.ds.insert(HEADER_TABLE, {
                'issue_no': issue_no,
                'document_type_id': header_type['id'],
                'issue_date': issue_day,
                'org_id': org_id,
                'location_id': location,
                'issue_type': issue_type,
                'source_doc_type': source_doc_type,
                'source_doc_id': source_doc_id,
                'requested_by': requested_by,
                'status': STATUS_DRAFT,
                'version': 0,
                'remark': remark,
                'created_at': now,
                'updated_at': now,
            })
            created_lines: List[Dict[str, Any]] = []
            for index, allocation in enumerate(allocations, start=1):
                line = self._insert_line(issue_id, index, allocation, req_lines,
                                         location, line_override, now)
                created_lines.append(line)
                self.ds.update(ALLOCATION_TABLE, allocation['id'], {
                    'target_bo': ENTITY,
                    'target_id': issue_id,
                    'target_line_id': line['id'],
                    'updated_at': now,
                })
                write_conversion_edge(
                    self.ds, None, EDGE_ALLOCATION_TO_LINE,
                    allocation['id'], line['id'], _num(line.get('qty')),
                    target_item=str(line.get('item_id')),
                    unit=str(line.get('uom_id') or ''),
                    derived_by=requested_by or '')
        return {
            'inventory_issue_id': issue_id,
            'issue_no': issue_no,
            'status': STATUS_DRAFT,
            'org_id': org_id,
            'location_id': location,
            'issue_type': issue_type,
            'line_ids': [line['id'] for line in created_lines],
            'allocation_ids': [row['id'] for row in allocations],
            'idempotent': False,
        }

    def _line_overrides(self, lines: Any) -> Dict[Any, Dict[str, Any]]:
        if not isinstance(lines, (list, tuple)):
            return {}
        overrides: Dict[Any, Dict[str, Any]] = {}
        for item in lines:
            if not isinstance(item, dict):
                continue
            key = item.get('demand_line_id') or item.get('allocation_id')
            if not _blank(key):
                overrides[str(key)] = item
        return overrides

    def _insert_line(self, issue_id: Any, index: int,
                     allocation: Dict[str, Any],
                     req_lines: Dict[Any, Dict[str, Any]], location: Any,
                     overrides: Dict[Any, Dict[str, Any]], now: str) -> Dict[str, Any]:
        req_line = req_lines.get(allocation.get('demand_line_id')) or {}
        override = overrides.get(str(allocation.get('demand_line_id'))) \
            or overrides.get(str(allocation.get('id'))) or {}
        item_id = override.get('item_id') or req_line.get('item_id')
        if _blank(item_id):
            raise InventoryIssueError(
                'ISSUE_STATE_INVALID',
                '需求行 {0} 缺少物料'.format(allocation.get('demand_line_id')),
                {'demand_line_id': allocation.get('demand_line_id')})
        uom_id = allocation.get('uom_id') or req_line.get('uom_id')
        qty = _num(override.get('qty')) or _num(allocation.get('qty'))
        line_id = self.ds.insert(LINE_TABLE, {
            'inventory_issue_id': issue_id,
            'line_no': index * 10,
            'item_id': item_id,
            'uom_id': uom_id,
            'qty': qty,
            'from_location_id': override.get('from_location_id') or location,
            'batch_id': override.get('batch_id'),
            'unit_cost': override.get('unit_cost'),
            'charge_basis': allocation.get('charge_basis') or 'inventory',
            'asset_category_code': allocation.get('asset_category_code'),
            'project_id': allocation.get('project_id'),
            'project_task_id': allocation.get('project_task_id'),
            'cost_center_id': allocation.get('cost_center_id'),
            'line_status': LINE_STATUS_DRAFT,
            'issued_qty': 0,
            'created_at': now,
            'updated_at': now,
        })
        return {'id': line_id, 'qty': qty, 'item_id': item_id, 'uom_id': uom_id}


def _timestamp() -> str:
    return now_str()
