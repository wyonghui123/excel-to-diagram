# -*- coding: utf-8 -*-
"""运输执行服务（C2–C6）：月台交接、上架前置、趟次挂接、逆向映射与对账。

依据:
  - docs/specs/spec-wms-work-execution-impl-2026-11-23.md §12.1–§12.6
  - docs/specs/spec-wms-transport-execution-c1-c6-2026-11-25.md §3–§7

口径:
  · `record_handover()` 是月台交集的唯一写入口：只写 `transport_handovers`
    （R4 额外改 `handling_units.status`），永不写任务 / 库存事务 / 余额
    （AC-16 / AC-17 / SOT-E21）。
  · 装载强校验 stage 完成（§12.6-3）；外协装载必须有封条号（AC-19）。
  · F1 上架任务创建前置 = 已卸货 + 已过账收货 + 卸货早于过账（§12.2）。
  · 趟次 = `task_groups(transport_trip)` + `tasks.group_seq`，只挂接既有任务
    （SOT-E20），不写车辆 / 司机（S1）。
  · 逆向不新建单据族；R4 只改 HU 状态、0 数量事务（§12.4）。
"""
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional

from meta.core.meta_repository import MetaRepository
from meta.core.transition_service import TransitionService
from meta.core.metadata_resolver import MetadataResolver
from meta.core.asset_rule_codes import (
    TM_HANDOVER_DISCREPANCY_INVALID, TM_HANDOVER_SEQ_INVALID,
    TM_LOAD_SEAL_REQUIRED, TM_LOAD_STAGE_INCOMPLETE,
)
from meta.core.asset_rule_params import (
    PARAM_TM_DISCREPANCY_REASON_REQUIRED, PARAM_TM_SEAL_REQUIRED,
    typed_default,
)
from meta.core.parameter_reader import read_parameter
from meta.core.rule_trace import trace_error
from meta.core.tenant_sql_guard import (
    tenant_scoped_execute, tenant_scoped_query,
)
from meta.services.transport_dims import dims_for_shipment
from meta.core.guard_support import is_blank as _blank
from meta.core.coercion import as_int, as_float
from meta.core.carrier_ref import resolve_carrier_fields


def _table_has_column(ds, table: str, column: str) -> bool:
    try:
        if hasattr(ds, 'table_columns'):
            cols = ds.table_columns(table)
            if cols is not None:
                return column in set(cols)
    except Exception:  # noqa: BLE001
        pass
    try:
        rows = ds.query('PRAGMA table_info(%s)' % table, ())
    except Exception:  # noqa: BLE001
        return False
    for row in rows or []:
        if isinstance(row, dict):
            if row.get('name') == column:
                return True
        elif len(row) > 1 and row[1] == column:
            return True
    return False

HANDOVER_TABLE = MetadataResolver.table_name('transport_handover', 'transport_handovers')
TRACE_OBJECT_TYPE = 'transport_handover'
APPOINTMENT_TABLE = MetadataResolver.table_name('transport_appointment', 'transport_appointments')
TASK_TABLE = MetadataResolver.table_name('task', 'tasks')
WT_TABLE = MetadataResolver.table_name('warehouse_task', 'warehouse_tasks')
GROUP_TABLE = MetadataResolver.table_name('task_group', 'task_groups')

HANDOVER_TYPES = ('load', 'unload', 'return')
TRANSPORT_REASON_SCOPES = ('transport', 'common')

HANDOVER_FIELD_REQUIRED = 'HANDOVER_FIELD_REQUIRED'
HANDOVER_TYPE_INVALID = 'HANDOVER_TYPE_INVALID'
HANDOVER_SEQ_REQUIRED = TM_HANDOVER_SEQ_INVALID
LOAD_STAGE_INCOMPLETE = TM_LOAD_STAGE_INCOMPLETE
LOAD_SEAL_REQUIRED = TM_LOAD_SEAL_REQUIRED
HANDOVER_DISCREPANCY_INVALID = TM_HANDOVER_DISCREPANCY_INVALID
PUTAWAY_LINE_INVALID = 'PUTAWAY_LINE_INVALID'
INBOUND_UNLOAD_REQUIRED = 'INBOUND_UNLOAD_REQUIRED'
PUTAWAY_BEFORE_RECEIPT = 'PUTAWAY_BEFORE_RECEIPT'
INBOUND_ORDER_INVALID = 'INBOUND_ORDER_INVALID'
TRIP_STOP_INVALID = 'TRIP_STOP_INVALID'
TRIP_TASK_INVALID = 'TRIP_TASK_INVALID'
TRIP_ORG_REQUIRED = 'TRIP_ORG_REQUIRED'
REVERSE_FLOW_UNKNOWN = 'REVERSE_FLOW_UNKNOWN'

#: 逆向流程只描述「交接类型 + 库存后果 + 落点」，不新造单据码（§12.4）
REVERSE_FLOWS = {
    'R1': {'handover': 'unload', 'inventory_effect': 'receipt',
           'extra': 'inspection + task_exception(仓内差异)'},
    'R2': {'handover': 'load', 'inventory_effect': 'issue'},
    'R3': {'handover': 'load/unload', 'inventory_effect': 'reverse_pair'},
    'R4': {'handover': 'return', 'inventory_effect': 'none'},
    'R5': {'handover': 'unload', 'inventory_effect': 'receipt'},
}


def _to_int(value: Any) -> int:
    return as_int(value, default=0)


def _num(value: Any) -> float:
    return as_float(value, default=0.0)


def _truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if value in (None, ''):
        return False
    return str(value).strip().lower() in ('1', 'true', 'yes', 'y', 'on')


def _trace_error(ds: Any, trace_id: str,
                 error: 'TransportExecutionError',
                 object_id: Any = None) -> None:
    """block 轨迹补写：只对已入册规则码留痕（统一走 core.rule_trace.trace_error）。"""
    trace_error(ds, error=error, trace_id=trace_id,
                object_type=TRACE_OBJECT_TYPE, object_id=object_id)


class TransportExecutionError(ValueError):
    """运输执行域业务错误；`code` 为稳定错误码。"""

    def __init__(self, code: str, message: str,
                 details: Optional[Dict[str, Any]] = None):
        super().__init__('[%s] %s' % (code, message))
        self.code = code
        self.message = message
        self.details = details or {}

    def to_dict(self) -> Dict[str, Any]:
        return {'code': self.code, 'message': self.message,
                'details': self.details, 'success': False}


class TransportExecutionService:
    """月台交接与运输执行编排约束。"""

    def __init__(self, data_source):
        self.ds = data_source

    # ------------------------------------------------------------------
    # C3 / C6：月台交接（唯一写入口）
    # ------------------------------------------------------------------
    def assert_load_allowed(self, doc_ref_type: Any, doc_ref_id: Any) -> None:
        """§12.6-3：本单据的 wms_stage 任务必须全部 done。"""
        rows = tenant_scoped_query(
            self.ds,
            'SELECT id, status FROM %s WHERE doc_ref_type = ? AND doc_ref_id = ? '
            "AND task_kind = 'wms_stage'" % TASK_TABLE,
            [doc_ref_type, str(_to_int(doc_ref_id))])
        if not rows:
            raise TransportExecutionError(
                LOAD_STAGE_INCOMPLETE, '单据没有已完成的集货任务，禁止装车',
                {'doc_ref_type': doc_ref_type, 'doc_ref_id': doc_ref_id})
        pending = [row.get('id') for row in rows
                   if str(row.get('status')) != 'done']
        if pending:
            raise TransportExecutionError(
                LOAD_STAGE_INCOMPLETE, '集货任务未完成，禁止装车',
                {'doc_ref_type': doc_ref_type, 'doc_ref_id': doc_ref_id,
                 'pending_task_ids': pending})

    def record_handover(self, doc_ref_type: Any, doc_ref_id: Any,
                        handover_type: Any, seq: Any,
                        payload: Optional[Dict[str, Any]] = None,
                        actor: Optional[str] = None) -> Dict[str, Any]:
        trace_id = uuid.uuid4().hex
        try:
            return self._record_handover(
                doc_ref_type, doc_ref_id, handover_type, seq, payload,
                actor)
        except TransportExecutionError as error:
            _trace_error(self.ds, trace_id, error)
            raise

    def _record_handover(self, doc_ref_type: Any, doc_ref_id: Any,
                         handover_type: Any, seq: Any,
                         payload: Optional[Dict[str, Any]],
                         actor: Optional[str]) -> Dict[str, Any]:
        """记录一次月台交接；同 (doc, type, seq) 幂等返回原行（AC-20）。"""
        data = dict(payload or {})
        if _blank(doc_ref_type) or not _to_int(doc_ref_id):
            raise TransportExecutionError(
                HANDOVER_FIELD_REQUIRED, '交接缺少单据类型或单据 ID',
                {'doc_ref_type': doc_ref_type, 'doc_ref_id': doc_ref_id})
        if handover_type not in HANDOVER_TYPES:
            raise TransportExecutionError(
                HANDOVER_TYPE_INVALID, '交接类型不在枚举内',
                {'handover_type': handover_type,
                 'allowed': list(HANDOVER_TYPES)})
        seq_int = _to_int(seq)
        if seq_int < 1:
            raise TransportExecutionError(
                HANDOVER_SEQ_REQUIRED, '交接序号必填且 >= 1',
                {'seq': seq})

        existing = tenant_scoped_query(
            self.ds,
            'SELECT * FROM %s WHERE doc_ref_type = ? AND doc_ref_id = ? '
            'AND handover_type = ? AND seq = ?' % HANDOVER_TABLE,
            [doc_ref_type, _to_int(doc_ref_id), handover_type, seq_int])
        if existing:
            return existing[0]

        dims = dims_for_shipment(self.ds, handover=data)
        seal_required = _truthy(read_parameter(
            self.ds, PARAM_TM_SEAL_REQUIRED,
            typed_default(PARAM_TM_SEAL_REQUIRED), dims=dims))
        discrepancy_required = _truthy(read_parameter(
            self.ds, PARAM_TM_DISCREPANCY_REASON_REQUIRED,
            typed_default(PARAM_TM_DISCREPANCY_REASON_REQUIRED), dims=dims))
        if handover_type == 'load':
            self.assert_load_allowed(doc_ref_type, doc_ref_id)
            if str(data.get('carrier_ownership') or '') == 'external' \
                    and _blank(data.get('seal_no')) and seal_required:
                raise TransportExecutionError(
                    LOAD_SEAL_REQUIRED, '外协装车必须记录封条号',
                    {'doc_ref_type': doc_ref_type,
                     'doc_ref_id': doc_ref_id, 'seq': seq_int,
                     'parameter_code': PARAM_TM_SEAL_REQUIRED,
                     'parameter_value': seal_required})

        discrepancy_code = data.get('discrepancy_code')
        if not _blank(discrepancy_code) and discrepancy_required:
            self._assert_discrepancy_code(discrepancy_code)

        now = MetaRepository.now()
        resolved_carrier = resolve_carrier_fields(
            self.ds,
            carrier_id=data.get('actual_carrier_id'),
            party_id=data.get('actual_carrier_party_id'),
            carrier_name=(data.get('actual_carrier_name')
                          or data.get('carrier_name')))
        actual_carrier_id = data.get('actual_carrier_id')
        actual_carrier_party_id = data.get('actual_carrier_party_id')
        if resolved_carrier.get('carrier_id') is not None:
            actual_carrier_id = resolved_carrier['carrier_id']
            actual_carrier_party_id = resolved_carrier.get('carrier_party_id')
        support_carrier_id = _table_has_column(
            self.ds, HANDOVER_TABLE, 'actual_carrier_id')
        with self.ds.transaction():
            if support_carrier_id:
                cursor = tenant_scoped_execute(
                    self.ds,
                    'INSERT INTO %s (doc_ref_type, doc_ref_id, handover_type, '
                    'seq, appointment_id, actual_dock_resource_id, '
                    'actual_carrier_id, actual_carrier_party_id, '
                    'actual_vehicle_resource_id, actual_trailer_resource_id, '
                    'actual_driver_resource_id, plate_no, driver_name, seal_no, '
                    'actual_start_at, actual_end_at, handover_by, signature_ref, '
                    'attachment_ref, discrepancy_code, note, created_at) '
                    'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '
                    '?, ?, ?, ?, ?)' % HANDOVER_TABLE,
                    [doc_ref_type, _to_int(doc_ref_id), handover_type, seq_int,
                     _to_int(data.get('appointment_id')) or None,
                     _to_int(data.get('actual_dock_resource_id')) or None,
                     _to_int(actual_carrier_id) or None,
                     _to_int(actual_carrier_party_id) or None,
                     _to_int(data.get('actual_vehicle_resource_id')) or None,
                     _to_int(data.get('actual_trailer_resource_id')) or None,
                     _to_int(data.get('actual_driver_resource_id')) or None,
                     data.get('plate_no'), data.get('driver_name'),
                     data.get('seal_no'),
                     data.get('actual_start_at') or now,
                     data.get('actual_end_at'),
                     data.get('handover_by') or actor,
                     data.get('signature_ref'), data.get('attachment_ref'),
                     discrepancy_code, data.get('note'), now])
            else:
                cursor = tenant_scoped_execute(
                    self.ds,
                    'INSERT INTO %s (doc_ref_type, doc_ref_id, handover_type, '
                    'seq, appointment_id, actual_dock_resource_id, '
                    'actual_carrier_party_id, actual_vehicle_resource_id, '
                    'actual_trailer_resource_id, actual_driver_resource_id, '
                    'plate_no, driver_name, seal_no, actual_start_at, '
                    'actual_end_at, handover_by, signature_ref, attachment_ref, '
                    'discrepancy_code, note, created_at) '
                    'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '
                    '?, ?, ?, ?)' % HANDOVER_TABLE,
                    [doc_ref_type, _to_int(doc_ref_id), handover_type, seq_int,
                     _to_int(data.get('appointment_id')) or None,
                     _to_int(data.get('actual_dock_resource_id')) or None,
                     _to_int(actual_carrier_party_id) or None,
                     _to_int(data.get('actual_vehicle_resource_id')) or None,
                     _to_int(data.get('actual_trailer_resource_id')) or None,
                     _to_int(data.get('actual_driver_resource_id')) or None,
                     data.get('plate_no'), data.get('driver_name'),
                     data.get('seal_no'),
                     data.get('actual_start_at') or now,
                     data.get('actual_end_at'),
                     data.get('handover_by') or actor,
                     data.get('signature_ref'), data.get('attachment_ref'),
                     discrepancy_code, data.get('note'), now])
            handover_id = cursor.lastrowid
            if handover_type == 'return':
                self._return_handling_unit(data.get('hu_id'))

        return tenant_scoped_query(
            self.ds, 'SELECT * FROM %s WHERE id = ?' % HANDOVER_TABLE,
            [handover_id])[0]

    def reconcile_handovers(self, doc_ref_type: Any, doc_ref_id: Any,
                            expected: Optional[Dict[str, Any]] = None
                            ) -> Dict[str, Any]:
        """本表内一致性：类型计数 + return 类型不得有数量事务。"""
        rows = tenant_scoped_query(
            self.ds,
            'SELECT handover_type, COUNT(*) AS cnt FROM %s '
            'WHERE doc_ref_type = ? AND doc_ref_id = ? GROUP BY handover_type'
            % HANDOVER_TABLE, [doc_ref_type, _to_int(doc_ref_id)])
        counts = {str(row.get('handover_type')): _to_int(row.get('cnt'))
                  for row in rows}
        issues: List[Dict[str, Any]] = []
        for handover_type, want in (expected or {}).items():
            actual = counts.get(str(handover_type), 0)
            if actual != _to_int(want):
                issues.append({
                    'code': 'HANDOVER_COUNT_MISMATCH',
                    'detail': {'handover_type': handover_type,
                               'expected': _to_int(want), 'actual': actual},
                })
        if counts.get('return'):
            ledger = tenant_scoped_query(
                self.ds,
                'SELECT COUNT(*) AS cnt FROM inventory_transactions '
                'WHERE source_doc_type = ? AND source_doc_id = ?',
                [doc_ref_type, str(doc_ref_id)])
            tx_count = _to_int(ledger[0].get('cnt')) if ledger else 0
            if tx_count:
                issues.append({
                    'code': 'RETURN_HAS_INVENTORY_TX',
                    'detail': {'doc_ref_type': doc_ref_type,
                               'doc_ref_id': _to_int(doc_ref_id),
                               'transaction_count': tx_count},
                })
        return {'ok': not issues, 'counts': counts, 'issues': issues}

    # ------------------------------------------------------------------
    # C2：F1 入库卸货 → 上架
    # ------------------------------------------------------------------
    def create_putaway_tasks(self, doc_ref_type: Any, doc_ref_id: Any,
                             lines: List[Dict[str, Any]],
                             receipt_ref: Optional[Any] = None,
                             stow_after_receipt: bool = True,
                             actor: Optional[str] = None) -> Dict[str, Any]:
        if _blank(doc_ref_type) or not _to_int(doc_ref_id):
            raise TransportExecutionError(
                PUTAWAY_LINE_INVALID, '缺少单据类型或单据 ID',
                {'doc_ref_type': doc_ref_type, 'doc_ref_id': doc_ref_id})
        # FR-008：建上架任务时按 wms_putaway.allowed_doc_ref_types 校验来源单据类型
        # （配置表缺失/未声明时安全跳过，不改变旧行为；EXECUTION_KERNEL_V2=false 可回滚）。
        from meta.core.inventory_errors import InventoryError
        from meta.core.task_kind_profile import (
            TaskKindProfileError, assert_doc_ref_allowed)
        try:
            assert_doc_ref_allowed(self.ds, 'wms_putaway', doc_ref_type)
        except TaskKindProfileError as error:
            raise InventoryError(error.code, error.message, error.details)
        if not lines:
            raise TransportExecutionError(
                PUTAWAY_LINE_INVALID, '上架任务至少需要一行', {})
        for index, line in enumerate(lines, start=1):
            for field in ('item_id', 'uom_id', 'qty',
                          'from_location_id', 'to_location_id'):
                if _blank(line.get(field)):
                    raise TransportExecutionError(
                        PUTAWAY_LINE_INVALID,
                        '第 %s 行缺少必填字段 %s' % (index, field),
                        {'line': index, 'field': field})

        unload = tenant_scoped_query(
            self.ds,
            'SELECT actual_start_at FROM %s WHERE doc_ref_type = ? '
            "AND doc_ref_id = ? AND handover_type = 'unload' "
            'ORDER BY actual_start_at ASC' % HANDOVER_TABLE,
            [doc_ref_type, _to_int(doc_ref_id)])
        if not unload:
            raise TransportExecutionError(
                INBOUND_UNLOAD_REQUIRED, '未登记卸货交接，禁止创建上架任务',
                {'doc_ref_type': doc_ref_type, 'doc_ref_id': doc_ref_id})

        if stow_after_receipt:
            first_receipt = self._first_receipt_at(doc_ref_type, doc_ref_id,
                                                  receipt_ref)
            if first_receipt is None:
                raise TransportExecutionError(
                    PUTAWAY_BEFORE_RECEIPT, '收货尚未过账，禁止创建上架任务',
                    {'doc_ref_type': doc_ref_type,
                     'doc_ref_id': _to_int(doc_ref_id)})
            first_unload = str(unload[0].get('actual_start_at') or '')
            if first_unload and first_unload > str(first_receipt):
                raise TransportExecutionError(
                    INBOUND_ORDER_INVALID, '卸货晚于收货过账',
                    {'first_unload_at': first_unload,
                     'first_receipt_at': first_receipt})

        task_ids: List[Any] = []
        created = 0
        now = MetaRepository.now()
        for index, line in enumerate(lines, start=1):
            line_key = str(line.get('line_key') or index)
            origin_key = 'putaway:%s:%s:%s' % (doc_ref_type,
                                               _to_int(doc_ref_id), line_key)
            exists = tenant_scoped_query(
                self.ds,
                'SELECT id FROM %s WHERE origin_key = ?' % TASK_TABLE,
                [origin_key])
            if exists:
                task_ids.append(exists[0].get('id'))
                continue
            task_id = uuid.uuid4().hex
            qty = _num(line.get('qty'))
            with self.ds.transaction():
                tenant_scoped_execute(
                    self.ds,
                    'INSERT INTO %s (id, title, type, status, priority, '
                    'executor_type, task_kind, doc_ref_type, doc_ref_id, '
                    'origin_key, created_by, created_at, updated_at) '
                    "VALUES (?, ?, 'story', 'ready', 'P2', 'human', "
                    "'wms_putaway', ?, ?, ?, ?, ?, ?)" % TASK_TABLE,
                    [task_id, '收货上架 %s#%s' % (doc_ref_type, line_key),
                     str(doc_ref_type), str(_to_int(doc_ref_id)), origin_key,
                     actor, now, now])
                tenant_scoped_execute(
                    self.ds,
                    'INSERT INTO %s (task_id, from_location_id, '
                    'to_location_id, item_id, uom_id, qty, base_qty, batch_id, '
                    'stock_status, hu_id, created_at) '
                    'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)' % WT_TABLE,
                    [task_id, _to_int(line.get('from_location_id')),
                     _to_int(line.get('to_location_id')),
                     _to_int(line.get('item_id')), _to_int(line.get('uom_id')),
                     qty, _num(line.get('base_qty') or qty),
                     _to_int(line.get('batch_id')) or None,
                     line.get('stock_status') or 'unrestricted',
                     _to_int(line.get('hu_id')) or None, now])
            task_ids.append(task_id)
            created += 1
        return {'task_ids': task_ids, 'created': created}

    # ------------------------------------------------------------------
    # C4：趟次（只挂接既有任务）
    # ------------------------------------------------------------------
    def create_transport_trip(self, group_no: Any, stops: List[Dict[str, Any]],
                              title: Optional[str] = None,
                              org_id: Any = None,
                              actor: Optional[str] = None) -> Dict[str, Any]:
        if _blank(group_no):
            raise TransportExecutionError(
                TRIP_STOP_INVALID, '趟次号必填', {'group_no': group_no})
        org_id_int = _to_int(org_id)
        if not org_id_int:
            raise TransportExecutionError(
                TRIP_ORG_REQUIRED, '趟次必须指定组织', {'group_no': group_no})
        if not stops:
            raise TransportExecutionError(
                TRIP_STOP_INVALID, '趟次至少需要一个停靠', {'group_no': group_no})

        seqs = []
        for stop in stops:
            seq_int = _to_int(stop.get('seq'))
            if seq_int < 1 or seq_int in seqs:
                raise TransportExecutionError(
                    TRIP_STOP_INVALID, '停靠序号必须 >= 1 且不重复',
                    {'group_no': group_no, 'seq': stop.get('seq')})
            seqs.append(seq_int)
            task_id = stop.get('task_id')
            tasks = tenant_scoped_query(
                self.ds,
                'SELECT id, group_id FROM %s WHERE id = ?' % TASK_TABLE,
                [task_id]) if not _blank(task_id) else []
            if not tasks:
                raise TransportExecutionError(
                    TRIP_TASK_INVALID, '停靠任务不存在',
                    {'group_no': group_no, 'task_id': task_id})
            if _to_int(tasks[0].get('group_id')):
                raise TransportExecutionError(
                    TRIP_TASK_INVALID, '任务已属于其他派工包',
                    {'group_no': group_no, 'task_id': task_id,
                     'group_id': tasks[0].get('group_id')})

        now = MetaRepository.now()
        with self.ds.transaction():
            cursor = tenant_scoped_execute(
                self.ds,
                'INSERT INTO %s (group_no, group_type, title, status, org_id, '
                "created_by, created_at) VALUES (?, 'transport_trip', ?, "
                "'draft', ?, ?, ?)" % GROUP_TABLE,
                [str(group_no), title, org_id_int, actor, now])
            group_id = cursor.lastrowid
            for stop in stops:
                tenant_scoped_execute(
                    self.ds,
                    'UPDATE %s SET group_id = ?, group_seq = ? WHERE id = ?'
                    % TASK_TABLE,
                    [group_id, _to_int(stop.get('seq')), stop.get('task_id')])
        return {'group_id': group_id, 'group_no': group_no,
                'stop_count': len(stops)}

    def trip_stops(self, group_id: Any) -> List[Dict[str, Any]]:
        return tenant_scoped_query(
            self.ds,
            'SELECT id, group_seq, task_kind, doc_ref_type, doc_ref_id, status '
            'FROM %s WHERE group_id = ? ORDER BY group_seq ASC' % TASK_TABLE,
            [_to_int(group_id)])

    # ------------------------------------------------------------------
    # C5：逆向映射
    # ------------------------------------------------------------------
    def reverse_flow(self, code: Any) -> Dict[str, Any]:
        key = str(code or '').upper()
        if key not in REVERSE_FLOWS:
            raise TransportExecutionError(
                REVERSE_FLOW_UNKNOWN, '未知逆向流程', {'code': code})
        result = dict(REVERSE_FLOWS[key])
        result['code'] = key
        return result

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------
    def _assert_discrepancy_code(self, code: Any) -> None:
        rows = tenant_scoped_query(
            self.ds,
            'SELECT 1 FROM reason_codes WHERE code = ? AND is_active = 1 '
            'AND scope IN (%s)' % ', '.join('?' for _ in TRANSPORT_REASON_SCOPES),
            [code] + list(TRANSPORT_REASON_SCOPES))
        if not rows:
            raise TransportExecutionError(
                HANDOVER_DISCREPANCY_INVALID, '差异码不在运输域受控码表内',
                {'discrepancy_code': code,
                 'allowed_scopes': list(TRANSPORT_REASON_SCOPES)})

    def _first_receipt_at(self, doc_ref_type: Any, doc_ref_id: Any,
                          receipt_ref: Optional[Any] = None) -> Optional[str]:
        if isinstance(receipt_ref, (tuple, list)) and len(receipt_ref) == 2:
            ref_type, ref_id = receipt_ref[0], _to_int(receipt_ref[1])
        else:
            ref_type, ref_id = doc_ref_type, _to_int(doc_ref_id)
        rows = tenant_scoped_query(
            self.ds,
            'SELECT MIN(COALESCE(t.created_at, t.transaction_date)) AS first_at '
            'FROM inventory_transactions t '
            'JOIN inventory_transaction_types ty '
            'ON ty.id = t.transaction_type_id '
            "WHERE t.source_doc_type = ? AND t.source_doc_id = ? "
            "AND ty.category = 'receipt'", [ref_type, str(ref_id)])
        if not rows:
            return None
        value = rows[0].get('first_at')
        return str(value) if value else None

    def _return_handling_unit(self, hu_id: Any) -> None:
        hu_int = _to_int(hu_id)
        if not hu_int:
            return
        rows = tenant_scoped_query(
            self.ds, "SELECT status FROM handling_units WHERE id = ?", [hu_int])
        current = str(rows[0].get("status") or "") if rows else ""
        if current not in ("shipped", "in_transit"):
            return
        TransitionService(self.ds, "handling_unit", "handling_units",
                          updated_at_column=None).apply(
            "return_empty", hu_int, from_state=current, to_state="open")
