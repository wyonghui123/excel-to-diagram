# -*- coding: utf-8 -*-
"""生产报工服务（D1 / D2）。

依据: docs/specs/spec-wms-work-execution-d1-d6-2026-11-26.md §1.3 / §2（D1/D2）

口径:
  · 三量事实源 = `production_task_outputs`（按产出行）；`production_tasks` 存
    聚合投影，`recompute_header` 必须零漂移（SOT-E9）。
  · 入库回链唯一方式：`source_doc_type='production_task_output'` +
    `source_line_id=output_line_id`（G6），禁止另建关联表。
  · 成品序列号写 `serial_transactions`（G3，复用 A8 表），条数必须等于合格量。
  · 推拉分账：`supply_type='pull'` 由报工触发倒冲 `ISSUE_TO_WO`；`push` 不自动领料。
  · 工序 `qty_confirmed` 由本服务按 `production_tasks.qty_good` 重算写回（投影）。
"""
import json
import logging
import sqlite3
from datetime import datetime
from typing import Any, Dict, List, Optional
from uuid import uuid4

from meta.core.meta_repository import MetaRepository
from meta.core.metadata_resolver import MetadataResolver
from meta.core.repository_support import table_exists
from meta.core.tenant_sql_guard import (
    tenant_scoped_execute, tenant_scoped_query,
)
from meta.core.asset_rule_codes import (
    PRODUCTION_CONSUMPTION_OVER_TOLERANCE,
    PRODUCTION_DISPOSITION_REQUIRED,
    PRODUCTION_MEASUREMENT_REQUIRED,
    PRODUCTION_OUTPUT_ALREADY_REPORTED,
    PRODUCTION_OVER_TOLERANCE,
    PRODUCTION_REWORK_BATCH_REQUIRED,
    PRODUCTION_QUEUE_TIME_BELOW_MIN,
    PRODUCTION_QUEUE_TIME_EXCEEDED,
    PRODUCTION_SCRAP_REASON_INVALID,
    PRODUCTION_SCRAP_REASON_REQUIRED,
    PRODUCTION_UNDER_TOLERANCE,
    RULES,
    WO_OP_SEQUENCE_VIOLATION,
)
from meta.core.asset_rule_params import (
    PARAM_PRODUCTION_CONSUMPTION_OVER_TOLERANCE_PCT,
    PARAM_PRODUCTION_OVER_TOLERANCE_PCT,
    PARAM_PRODUCTION_SEQUENCE_ENFORCEMENT,
    PARAM_PRODUCTION_TOLERANCE_MODE,
    PARAM_PRODUCTION_UNDER_TOLERANCE_PCT,
    typed_default,
)
from meta.core.feature_flags import is_enabled
from meta.core.parameter_reader import read_parameter
from meta.core.rule_mode import read_mode
from meta.core.rule_trace import trace_blocked, trace_code
from meta.core.work_order_status import OPERATION_STATUS_COMPLETED
from meta.services.batch_service import BatchError
from meta.services.batch_write_service import BatchWriteService
from meta.core.inventory_errors import InventoryError
from meta.services.inventory_posting_service import InventoryPostingService
import meta.services.status_reducers  # noqa: F401 - 触发状态投影注册
from meta.core.status_projection import apply_projection
from meta.services.work_order_dims import dims_for_work_order
from meta.core.guard_support import is_blank as _blank
from meta.core.reason_code_ref import check_reason_code
from meta.services.production_reporting_definition_snapshot import queue_wait_minutes
from meta.core.coercion import as_float

logger = logging.getLogger(__name__)

FEATURE_FLAG = 'ENABLE_WMS_WORK_EXECUTION'
HEADER_TABLE = MetadataResolver.table_name('production_task', 'production_tasks')
OUTPUT_TABLE = MetadataResolver.table_name('production_task_output', 'production_task_outputs')
OPERATION_TABLE = MetadataResolver.table_name('work_order_operation', 'work_order_operations')
DEF_OUTPUT_TABLE = MetadataResolver.table_name('work_definition_operation_output', 'work_definition_operation_outputs')
DEF_OPERATION_TABLE = MetadataResolver.table_name('work_definition_operation', 'work_definition_operations')
REQUIREMENT_TABLE = MetadataResolver.table_name('work_definition_item_requirement', 'work_definition_item_requirements')
WORK_ORDER_TABLE = MetadataResolver.table_name('work_order', 'work_orders')
COMPONENT_TABLE = MetadataResolver.table_name('work_order_component', 'work_order_components')
DEF_SEQUENCE_TABLE = MetadataResolver.table_name('work_definition_sequence', 'work_definition_sequences')
EVENT_TABLE = MetadataResolver.table_name('task_event', 'task_events')
RCV_DOC_TYPE = 'production_task_output'
ISSUE_DOC_TYPE = 'production_task'
#: 产出/倒冲容差模式（与 `PARAM_PRODUCTION_TOLERANCE_MODE` 取值一致）
TOLERANCE_MODE_OFF = 'off'
TOLERANCE_MODE_WARN = 'warn'
TOLERANCE_MODE_BLOCK = 'block'
#: 并行序列类型（并行分支之间不构成前后顺序约束）
SEQUENCE_TYPE_PARALLEL = 'parallel'
#: 倒冲触发时点（仅 pull 需求行生效，空值按 pull→start 推导）
FLUSHING_PRINCIPLES = ('manual', 'start', 'finish', 'available_at_location')
#: 规则轨迹对象类型（P1-1：报工判定统一挂生产任务）
TRACE_OBJECT_TYPE = 'production_task'


def _rule_details(code: str, trace_id: str, task_id: Any,
                  **extra: Any) -> Dict[str, Any]:
    """规则判定错误详情：统一带 trace 定位四元组（trace_id 口径同 WorkOrderError）。"""
    details = {'trace_id': trace_id, 'rule': code,
               'object_type': TRACE_OBJECT_TYPE, 'object_id': task_id}
    details.update(extra)
    return details


def _num(value: Any) -> float:
    if value in (None, ''):
        return 0.0
    return float(value)


def _truthy(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return value.strip().lower() in ('1', 'true', 'yes')
    return bool(value)


def derive_in_range(value_num: Any, spec_min: Any,
                    spec_max: Any) -> Optional[bool]:
    """读时派生是否在规格内（W-21 / SOT-E31，不落表）。

    · 返回 True / False；`value_num` 非数值或上下限均缺失 → None（未判定）
    · 只接快照 `spec_min_value` / `spec_max_value`，不反查 process_instruction
    """
    value = as_float(value_num)
    if value is None:
        return None
    lo = as_float(spec_min)
    hi = as_float(spec_max)
    if lo is None and hi is None:
        return None
    if lo is not None and value < lo:
        return False
    if hi is not None and value > hi:
        return False
    return True


class ProductionReportingService:
    """生产任务创建与报工（三量 / 入库 / 倒冲 / 序列 / 投影）。"""

    def __init__(self, data_source):
        self.ds = data_source
        self.posting = InventoryPostingService(data_source)

    # ------------------------------------------------------------------
    # 任务事实创建
    # ------------------------------------------------------------------
    def create_production_task(self, task_id: Any, operation_id: Any,
                               resource_id: Any = None,
                               resource_group_id: Any = None,
                               inspection_id: Any = None,
                               source_task_id: Any = None,
                               actor: Optional[str] = None) -> Dict[str, Any]:
        """建 `production_tasks` 头并快照 `work_definition.batch_policy`。"""
        trace_id = uuid4().hex
        try:
            with self.ds.transaction():
                return self._create_production_task(
                    task_id, operation_id, resource_id, resource_group_id,
                    inspection_id, source_task_id, actor, trace_id)
        except InventoryError as error:
            # P1-3：顺序守卫 block 随事务回滚，轨迹在回滚后补写
            self._trace_after_rollback(error, trace_id, task_id)
            raise

    def _create_production_task(self, task_id, operation_id, resource_id,
                                resource_group_id, inspection_id,
                                source_task_id, actor,
                                trace_id: str) -> Dict[str, Any]:
        task = self._load_task(task_id)
        if _blank(task.get('task_kind')) and not is_enabled(FEATURE_FLAG):
            raise InventoryError('TASK_FEATURE_DISABLED',
                                 '作业层未启用，不能创建生产任务',
                                 {'task_id': task_id})
        if task.get('task_kind') not in (None, '', 'production_operation'):
            raise InventoryError(
                'PRODUCTION_KIND_INVALID', '非生产工序任务不能建生产事实',
                {'task_id': task_id, 'task_kind': task.get('task_kind')})
        operation = self._load_operation(operation_id)
        # P1-3：开工前校验前序工序（返工任务以 source_task_id 判定豁免）
        self._assert_sequence(operation, {'source_task_id': source_task_id},
                              trace_id, task_id)
        batch_policy = self._definition_batch_policy(operation)
        if self._header(task_id):
            raise InventoryError('PRODUCTION_TASK_EXISTS', '生产任务事实已存在',
                                 {'task_id': task_id})
        if not _blank(source_task_id):
            self._assert_rework_source(task_id, source_task_id)
        self.ds.insert(HEADER_TABLE, {
            'task_id': task_id, 'operation_id': operation_id,
            'batch_policy': batch_policy, 'qty_good': 0,
            'qty_rejected': 0, 'qty_scrapped': 0,
            'resource_id': resource_id,
            'resource_group_id': (resource_group_id
                                  if not _blank(resource_group_id)
                                  else operation.get('resource_group_id')),
            'inspection_id': inspection_id,
            'source_task_id': source_task_id or None,
            'created_at': MetaRepository.now()})
        self._link_operation(task_id, operation_id)
        return self._header(task_id)

    def _assert_rework_source(self, task_id: Any, source_task_id: Any) -> None:
        """返工任务必须回链到“有返工量/返工处置”的原生产任务（SAP CO07 口径）。"""
        if str(source_task_id) == str(task_id):
            raise InventoryError('PRODUCTION_REWORK_SOURCE_INVALID',
                                 '返工来源不能是自身',
                                 {'task_id': task_id})
        source = self._header(source_task_id)
        if source is None:
            raise InventoryError('PRODUCTION_REWORK_SOURCE_INVALID',
                                 '返工来源任务不存在',
                                 {'source_task_id': source_task_id})
        has_rework = _num(source.get('qty_rejected')) > 0 \
            or str(source.get('disposition') or '') == 'rework'
        if not has_rework:
            raise InventoryError('PRODUCTION_REWORK_SOURCE_INVALID',
                                 '返工来源任务没有返工/返修数量',
                                 {'source_task_id': source_task_id})

    # ------------------------------------------------------------------
    # 报工
    # ------------------------------------------------------------------
    def report(self, task_id: Any, payload: Optional[Dict[str, Any]] = None,
               actor: Optional[str] = None) -> Dict[str, Any]:
        # P1-1：一次报工内多处判定共用同一 trace_id
        trace_id = uuid4().hex
        try:
            with self.ds.transaction():
                return self._report(task_id, payload or {}, actor, trace_id)
        except InventoryError as error:
            # block 判定随事务一起回滚，轨迹必须在回滚后补写，否则丢失
            self._trace_after_rollback(error, trace_id, task_id)
            raise
        except sqlite3.IntegrityError as exc:
            # 并发重复报工：过账唯一键 uq_inv_tx_source_line 兜底（§4）。
            token = str((payload or {}).get('client_token') or '').strip()
            if token and self._event_posted(task_id, token):
                return self._summary(task_id, token)
            if 'measurement_records' in str(exc):
                # 同测点同观测时间重复采集（uk_mr_obs），不静默覆盖原读数
                raise InventoryError(
                    'MEASUREMENT_DUPLICATE',
                    '同一测点同一观测时间已有读数，请确认是否重复提交',
                    {'task_id': task_id, 'constraint': 'uk_mr_obs'}) from exc
            raise

    def _trace_after_rollback(self, error: InventoryError, trace_id: str,
                              task_id: Any) -> None:
        """回滚后补写已登记规则的判定轨迹（统一走 trace_blocked）。"""
        details = dict(getattr(error, 'details', None) or {})
        inputs = {key: value for key, value in details.items()
                  if key not in ('trace_id', 'rule', 'object_type',
                                 'object_id')}
        trace_blocked(self.ds, code=getattr(error, 'code', None),
                      trace_id=trace_id, object_type=TRACE_OBJECT_TYPE,
                      object_id=task_id, inputs=inputs or None)

    def _assert_scrap_reason_valid(self, reason: Any, task_id: Any,
                                   trace_id: str, seq: Optional[int] = None) -> None:
        """PE-M1：报废原因码必须是允许 scope 内且启用的字典 code。"""
        result = check_reason_code(self.ds, reason)
        if result.get('valid'):
            return
        extra: Dict[str, Any] = {
            'scrap_reason_code': reason,
            'status': result.get('status'),
        }
        if seq is not None:
            extra['seq'] = seq
        raise InventoryError(
            PRODUCTION_SCRAP_REASON_INVALID,
            '报废原因码不存在、已停用或不在生产允许范围',
            _rule_details(PRODUCTION_SCRAP_REASON_INVALID, trace_id,
                          task_id, **extra))

    def _report(self, task_id: Any, payload: Dict[str, Any],
                actor: Optional[str], trace_id: str) -> Dict[str, Any]:
        client_token = str(payload.get('client_token') or '').strip()
        if not client_token:
            raise InventoryError('TASK_TOKEN_REQUIRED', '报工缺少 client_token',
                                 {'task_id': task_id})
        header = self._header(task_id)
        if header is None:
            raise InventoryError('PRODUCTION_TASK_NOT_FOUND',
                                 '生产任务事实不存在，请先建任务',
                                 {'task_id': task_id})
        task = self._load_task(task_id)
        if not _blank(task.get('task_kind')) and not is_enabled(FEATURE_FLAG):
            raise InventoryError('TASK_FEATURE_DISABLED',
                                 '作业层未启用，不能报工',
                                 {'task_id': task_id})
        if self._event_posted(task_id, client_token):
            return self._summary(task_id, client_token)

        operation = self._load_operation(header.get('operation_id'))
        # P1-3：报工同样校验前序工序（与建任务共用同一守卫）
        self._assert_sequence(operation, header, trace_id, task_id)
        # PE-M3：首次报工校验排队时间窗口
        self._assert_queue_time(operation, header, task, trace_id, task_id)
        lines = payload.get('lines') or []
        if not lines:
            raise InventoryError('TASK_LINE_REQUIRED', '报工至少需要一行',
                                 {'task_id': task_id})

        disposition = payload.get('disposition') or header.get('disposition')
        header_scrap_reason = payload.get('scrap_reason_code') \
            or header.get('scrap_reason_code')
        org_id = payload.get('org_id')
        if not _blank(disposition) and disposition not in (
                'scrap', 'rework', 'reverse_to_ready'):
            raise InventoryError(
                'PRODUCTION_DISPOSITION_INVALID', '未知的处置方式',
                {'task_id': task_id, 'disposition': disposition})

        # 转回可用 = 回 WIP 队列，不过账；与“完成”互斥（避免回炉却结单）
        if disposition == 'reverse_to_ready' and payload.get('complete'):
            raise InventoryError(
                'PRODUCTION_REVERSE_TO_READY_CANNOT_COMPLETE',
                '处置=转回可用时不得同时完成任务',
                {'task_id': task_id})
        # 检验绑定的工序强制采集（SOT-E10：读数落 measurement_records）
        measurements = payload.get('measurements') or []
        if not _blank(header.get('inspection_id')) and not measurements:
            raise InventoryError(
                PRODUCTION_MEASUREMENT_REQUIRED,
                '工序已绑定检验，报工必须提供采集读数',
                _rule_details(PRODUCTION_MEASUREMENT_REQUIRED, trace_id,
                              task_id,
                              inspection_id=header.get('inspection_id')))
        # 工艺参数必填校验（W-22）：必填 collect 参数未采集 → 阻断，不写账
        self._assert_required_parameters(operation, measurements, task_id)

        output_ids: List[Any] = []
        total_qty_good = 0.0
        for index, line in enumerate(lines, start=1):
            output_line_id = line.get('output_line_id')
            if _blank(output_line_id):
                raise InventoryError(
                    'PRODUCTION_OUTPUT_REQUIRED', '报工行必须指定产出定义行',
                    {'seq': index})
            definition_output = self._definition_output(operation,
                                                        output_line_id)
            qty_good = _num(line.get('qty_good'))
            qty_rejected = _num(line.get('qty_rejected'))
            qty_scrapped = _num(line.get('qty_scrapped'))
            total_qty_good += qty_good
            if min(qty_good, qty_rejected, qty_scrapped) < 0:
                raise InventoryError('PRODUCTION_QTY_INVALID',
                                     '三量不能为负', {'seq': index})
            if qty_good + qty_rejected + qty_scrapped <= 0:
                raise InventoryError('PRODUCTION_QTY_INVALID',
                                     '报工数量必须大于 0', {'seq': index})
            scrap_reason = line.get('scrap_reason_code') or header_scrap_reason
            if qty_scrapped > 0 and _blank(scrap_reason):
                raise InventoryError(
                    PRODUCTION_SCRAP_REASON_REQUIRED,
                    '报废数量 > 0 必须提供报废原因码',
                    _rule_details(PRODUCTION_SCRAP_REASON_REQUIRED, trace_id,
                                  task_id, seq=index,
                                  qty_scrapped=qty_scrapped))
            # PE-M1：任何非空报废原因码都必须是 reason_codes 允许 scope 的启用码
            if not _blank(header_scrap_reason):
                self._assert_scrap_reason_valid(
                    header_scrap_reason, task_id, trace_id, seq=index)
            if not _blank(line.get('scrap_reason_code')):
                self._assert_scrap_reason_valid(
                    line.get('scrap_reason_code'), task_id, trace_id,
                    seq=index)
            # 有返工/拒收量必须先给处置决策（Opcenter 关闭前强制口径）
            if qty_rejected > 0 and _blank(disposition):
                raise InventoryError(
                    PRODUCTION_DISPOSITION_REQUIRED,
                    '有返工/拒收量时必须给出处置方式',
                    _rule_details(PRODUCTION_DISPOSITION_REQUIRED, trace_id,
                                  task_id, seq=index,
                                  qty_rejected=qty_rejected))
            if (disposition == 'rework' and qty_rejected > 0
                    and _blank(line.get('to_batch_id'))
                    and _blank(line.get('to_batch_no'))):
                raise InventoryError(
                    PRODUCTION_REWORK_BATCH_REQUIRED,
                    '处置=返工必须指定回用目标批',
                    _rule_details(PRODUCTION_REWORK_BATCH_REQUIRED, trace_id,
                                  task_id, seq=index,
                                  qty_rejected=qty_rejected))
            if self._output_already_reported(task_id, output_line_id):
                raise InventoryError(
                    PRODUCTION_OUTPUT_ALREADY_REPORTED,
                    '该产出定义行已报工，不能重复报工',
                    _rule_details(PRODUCTION_OUTPUT_ALREADY_REPORTED,
                                  trace_id, task_id,
                                  output_line_id=output_line_id))

            uom_id = (line.get('uom_id') or definition_output.get('qty_uom_id')
                      or payload.get('uom_id'))
            item_id = definition_output.get('item_id') or line.get('item_id')
            batch_id = self._resolve_batch(
                header, operation, line, definition_output, index, org_id,
                payload, qty=qty_good + qty_rejected + qty_scrapped)
            output_id = self.ds.insert(OUTPUT_TABLE, {
                'task_id': task_id, 'output_line_id': output_line_id,
                'item_id': item_id, 'uom_id': uom_id, 'batch_id': batch_id,
                'qty_good': qty_good, 'qty_rejected': qty_rejected,
                'qty_scrapped': qty_scrapped,
                'scrap_reason_code': scrap_reason, 'created_at': MetaRepository.now()})
            output_ids.append(output_id)

            if qty_good > 0:
                self._post_receipt(
                    task_id, output_id, output_line_id, line,
                    definition_output, item_id, uom_id, batch_id, qty_good,
                    client_token, org_id, actor)
            if disposition == 'rework' and qty_rejected > 0:
                self._post_rework(
                    task_id, output_id, output_line_id, line,
                    item_id, uom_id, qty_rejected,
                    client_token + ':rework', org_id, actor)

        # P1-2：累计良品数超/欠产容差（数量取产出事实行聚合）
        self._assert_output_tolerance(task_id, operation, payload, trace_id)
        self._post_backflush(header, operation, payload, lines, client_token,
                             org_id, actor, trace_id)
        if measurements:
            self._write_measurements(operation, measurements, client_token,
                                     actor)

        if not _blank(header_scrap_reason):
            tenant_scoped_execute(self.ds, 
                'UPDATE %s SET scrap_reason_code = ? WHERE task_id = ?'
                % HEADER_TABLE, [header_scrap_reason, task_id])
        if not _blank(disposition):
            tenant_scoped_execute(self.ds, 
                'UPDATE %s SET disposition = ? WHERE task_id = ?'
                % HEADER_TABLE, [disposition, task_id])
        totals = self.recompute_header(task_id)
        self.recompute_operation_qty(header.get('operation_id'))
        self._write_event(task_id, client_token, payload, totals, output_ids,
                          actor)
        self._advance_task(task_id, payload, totals)
        # XD-6：工序状态投影唯一写入口（与任务迁移同事务）
        operation_id = header.get('operation_id')
        if not _blank(operation_id):
            apply_projection(self.ds, 'work_order_operation_status', [operation_id])
        self._mark_equipment_running(task)
        # [EM-P1-3 2026-12-18] 报工成功路径自动累计设备 COUNT 寿命
        # tasks 表无 resource_id 列，任务的调度资源快照在 production_tasks 头。
        life_context = dict(task)
        if _blank(life_context.get('resource_id')):
            life_context['resource_id'] = header.get('resource_id')
        self._accumulate_equipment_life(life_context, total_qty_good)
        return self._summary(task_id, client_token, totals,
                             len(output_ids))

    def _accumulate_equipment_life(self, task: Dict[str, Any],
                                   qty_good: float) -> None:
        """报工成功 ⇒ 按 task.resource_id 找设备，COUNT 计量累加寿命。

        仅调用 ``equipment_masterdata_service.record_life_usage``（算法/错误码唯一
        实现）；缺表/缺列 fail-open；TIME 计量跳过。
        """
        if not isinstance(task, dict):
            return
        resource_id = task.get('resource_id')
        if _blank(resource_id):
            return
        delta = int(qty_good) if qty_good and qty_good > 0 else 0
        if delta < 1:
            return
        if not self._table_exists('equipment'):
            return
        for column in ('resource_id', 'life_limit', 'life_used',
                       'life_warn_pct', 'life_uom_id'):
            if not self._column_exists('equipment', column):
                return
        if not self._table_exists('uoms') or not self._table_exists('uom_groups'):
            return
        if not self._column_exists('uoms', 'uom_group_id') \
                or not self._column_exists('uom_groups', 'code'):
            return
        try:
            rows = tenant_scoped_query(
                self.ds,
                'SELECT e.id FROM equipment e '
                'JOIN uoms u ON u.id = e.life_uom_id '
                'JOIN uom_groups g ON g.id = u.uom_group_id '
                'WHERE e.resource_id = ? AND e.life_limit IS NOT NULL '
                'AND e.life_uom_id IS NOT NULL '
                "AND UPPER(TRIM(g.code)) = 'COUNT'",
                [resource_id])
        except Exception:  # noqa: BLE001 - 缺表/缺列 fail-open
            logger.warning('报工累计设备寿命查询失败（fail-open）', exc_info=True)
            return
        if not rows:
            return
        from meta.services.equipment_masterdata_service import record_life_usage
        for row in rows:
            record_life_usage(self.ds, row.get('id'), delta)

    def _mark_equipment_running(self, task: Dict[str, Any]) -> None:
        """报工成功 ⇒ 反查设备（`equipment.resource_id` = 任务资源）置 RUNNING。

        异常仅告警：设备状态是投影，不影响报工事实落库。
        """
        resource_id = task.get('resource_id') if isinstance(task, dict) else None
        if _blank(resource_id):
            return
        try:
            rows = tenant_scoped_query(self.ds, 
                'SELECT id FROM equipment WHERE resource_id = ? LIMIT 1',
                [resource_id])
            if not rows:
                return
            from meta.services.equipment_status_service import (
                EquipmentStatusService,
            )
            status_service = EquipmentStatusService(self.ds)
            equipment_id = rows[0].get('id')
            # spec-device-runtime-p1 §6.3：有进行中停机时不改状态（避免覆盖 DOWN/SETUP）
            if status_service.open_downtime(equipment_id):
                return
            status_service.transition(
                equipment_id, 'RUNNING', source='PRODUCTION_REPORT',
                source_ref=str(task.get('id')))
        except Exception:  # noqa: BLE001 - 状态投影失败不阻断报工
            logger.warning('报工后设备状态置 RUNNING 失败', exc_info=True)

    # ------------------------------------------------------------------
    # 投影重算
    # ------------------------------------------------------------------
    def recompute_header(self, task_id: Any) -> Dict[str, float]:
        """按明细重算 `production_tasks` 三量（零漂移断言入口）。"""
        rows = tenant_scoped_query(self.ds, 
            'SELECT COALESCE(SUM(qty_good), 0) AS g, '
            'COALESCE(SUM(qty_rejected), 0) AS r, '
            'COALESCE(SUM(qty_scrapped), 0) AS s FROM %s WHERE task_id = ?'
            % OUTPUT_TABLE, [task_id])
        totals = {'qty_good': 0.0, 'qty_rejected': 0.0, 'qty_scrapped': 0.0}
        if rows:
            totals = {'qty_good': round(_num(rows[0]['g']), 6),
                      'qty_rejected': round(_num(rows[0]['r']), 6),
                      'qty_scrapped': round(_num(rows[0]['s']), 6)}
        tenant_scoped_execute(self.ds, 
            'UPDATE %s SET qty_good = ?, qty_rejected = ?, qty_scrapped = ? '
            'WHERE task_id = ?' % HEADER_TABLE,
            [totals['qty_good'], totals['qty_rejected'],
             totals['qty_scrapped'], task_id])
        return totals

    def recompute_operation_qty(self, operation_id: Any) -> float:
        """`work_order_operations.qty_confirmed` = 生产任务合格量合计（投影）。"""
        if _blank(operation_id):
            return 0.0
        rows = tenant_scoped_query(self.ds, 
            'SELECT COALESCE(SUM(qty_good), 0) AS q FROM %s WHERE operation_id = ?'
            % HEADER_TABLE, [operation_id])
        total = round(_num(rows[0]['q']) if rows else 0.0, 6)
        self.ds.update(OPERATION_TABLE, operation_id, {
            'qty_confirmed': total, 'updated_at': MetaRepository.now()})
        return total

    # ------------------------------------------------------------------
    # 过账
    # ------------------------------------------------------------------
    def _post_receipt(self, task_id, output_row_id, output_line_id, line,
                      definition_output, item_id, uom_id, batch_id, qty,
                      client_token, org_id, actor) -> List[Any]:
        location_id = line.get('location_id') or None
        if _blank(location_id):
            raise InventoryError('PRODUCTION_LOCATION_REQUIRED',
                                 '完工入库缺少库位',
                                 {'output_line_id': output_line_id})
        entry = {
            'org_id': org_id or line.get('org_id'),
            'location_id': location_id,
            'item_id': item_id,
            'uom_id': uom_id,
            'qty': qty,
            'batch_id': batch_id,
            'stock_status': line.get('stock_status') or 'unrestricted',
            'transaction_type': 'RCV_WO',
            'direction': 'in',
            'source_line_id': output_line_id,
        }
        result = self.posting.post(
            [entry],
            {'source_doc_type': RCV_DOC_TYPE,
             'source_doc_id': output_row_id,
             'source_event_key': client_token,
             'created_by': actor})
        if result.get('skipped'):
            raise InventoryError('INV_POSTING_DISABLED',
                                 '库存过账开关已关闭，无法报工',
                                 {'task_id': task_id})
        txn_ids = [txn['id'] for txn in result.get('transactions') or []]
        self._write_serials(output_row_id, output_line_id, item_id, uom_id,
                            batch_id, qty, line, txn_ids, location_id,
                            org_id or entry['org_id'], actor)
        return txn_ids

    def _post_rework(self, task_id, output_row_id, output_line_id, line,
                     item_id, uom_id, qty, client_token, org_id, actor):
        """返工回用：必须落目标批并产生事务（G2，禁止只改状态）。"""
        target_batch = line.get('to_batch_id')
        if _blank(target_batch):
            target_batch = self._ensure_batch(
                line.get('to_batch_no') or 'RW-%s-%s' % (task_id, output_line_id),
                item_id, org_id, qty)
        location_id = line.get('location_id')
        if _blank(location_id):
            raise InventoryError('PRODUCTION_LOCATION_REQUIRED',
                                 '返工回用缺少库位',
                                 {'output_line_id': output_line_id})
        entry = {
            'org_id': org_id or line.get('org_id'),
            'location_id': location_id,
            'item_id': item_id,
            'uom_id': uom_id,
            'qty': qty,
            'batch_id': target_batch,
            'stock_status': line.get('stock_status') or 'unrestricted',
            'transaction_type': 'RCV_WO',
            'direction': 'in',
            'source_line_id': output_line_id,
        }
        result = self.posting.post(
            [entry],
            {'source_doc_type': RCV_DOC_TYPE,
             'source_doc_id': output_row_id,
             'source_event_key': client_token,
             'created_by': actor})
        if result.get('skipped'):
            raise InventoryError('INV_POSTING_DISABLED',
                                 '库存过账开关已关闭，无法报工',
                                 {'task_id': task_id})

    def _post_backflush(self, header, operation, payload, lines, client_token,
                        org_id, actor, trace_id: str) -> List[Any]:
        """pull 拉式倒冲：报工触发 ISSUE_TO_WO；push 一律不自动领料。"""
        definition_id = operation.get('work_definition_id')
        if _blank(definition_id) or not self._table_exists(REQUIREMENT_TABLE):
            return []
        rows = tenant_scoped_query(self.ds, 
            'SELECT * FROM %s WHERE definition_id = ? '
            "AND supply_type = 'pull'" % REQUIREMENT_TABLE, [definition_id])
        if not rows:
            return []
        total_good = sum(_num(line.get('qty_good')) for line in lines)
        if total_good <= 0:
            return []
        operation_seq = operation.get('seq')
        line_side_id = payload.get('line_side_location_id') \
            or payload.get('location_id')
        if _blank(line_side_id):
            raise InventoryError(
                'PRODUCTION_LOCATION_REQUIRED',
                '倒冲缺少线边库位（line_side_location_id）', {})
        # Gap-10：倒冲只能从线边/暂存库位取料
        self._assert_line_side_location(line_side_id)
        entries: List[Dict[str, Any]] = []
        for req in rows:
            if req.get('operation_seq') not in (None, '', operation_seq):
                continue
            qty = round(_num(req.get('qty_per')) * total_good, 6)
            if qty <= 0:
                continue
            principle = self._flushing_principle(req)
            if principle == 'manual':
                # 手工倒冲：不随报工过账，由后续手工领料单处理
                continue
            location_id = line_side_id
            if principle == 'available_at_location':
                qty = self._available_flush_qty(req, location_id, qty)
            entries.append({
                'org_id': org_id or payload.get('org_id'),
                'location_id': location_id,
                'item_id': req.get('item_id'),
                'uom_id': req.get('uom_id'),
                'qty': qty,
                'batch_id': payload.get('consumed_batch_id')
                or self._allocate_backflush_batch(
                    req.get('item_id'), org_id or payload.get('org_id'),
                    qty, payload),
                'stock_status': payload.get('consumed_stock_status')
                or 'unrestricted',
                'transaction_type': 'ISSUE_TO_WO',
                'direction': 'out',
                'source_line_id': req.get('id'),
            })
        if not entries:
            return []
        # P1-4：倒冲过账前校验累计消耗 vs 组件需求量
        self._assert_consumption_tolerance(header, operation, entries, trace_id)
        result = self.posting.post(
            entries,
            {'source_doc_type': ISSUE_DOC_TYPE,
             'source_doc_id': header.get('task_id'),
             'source_event_key': client_token,
             'created_by': actor})
        if result.get('skipped'):
            raise InventoryError('INV_POSTING_DISABLED',
                                 '库存过账开关已关闭，无法倒冲',
                                 {'task_id': header.get('task_id')})
        return [txn['id'] for txn in result.get('transactions') or []]

    def _assert_line_side_location(self, location_id: Any) -> None:
        """Gap-10：倒冲库位必须是线边/暂存库位。

        资格 = `location_class.stocking_role='line_side'` 或 `is_staging=1`。
        旧库缺 `locations.location_class_id` / `location_classes` 时跳过，
        避免历史库因主数据未升级而无法报工。
        """
        if _blank(location_id) or not self._table_exists('locations'):
            return
        if not self._column_exists('locations', 'location_class_id') \
                or not self._table_exists('location_classes'):
            return
        rows = tenant_scoped_query(self.ds, 
            'SELECT lc.stocking_role, lc.is_staging FROM locations l '
            'LEFT JOIN location_classes lc ON lc.id = l.location_class_id '
            'WHERE l.id = ?', [location_id])
        if not rows:
            raise InventoryError(
                'PRODUCTION_LINE_SIDE_INVALID', '倒冲库位不存在',
                {'location_id': location_id})
        role = str(rows[0].get('stocking_role') or '').strip()
        staging = rows[0].get('is_staging')
        if role == 'line_side' or int(staging or 0) == 1:
            return
        raise InventoryError(
            'PRODUCTION_LINE_SIDE_INVALID',
            '倒冲库位必须是线边/暂存库位（stocking_role=line_side 或 is_staging=1）',
            {'location_id': location_id,
             'stocking_role': role or None, 'is_staging': staging})

    @staticmethod
    def _flushing_principle(req) -> str:
        """需求行倒冲原则；空值/非法值按 pull→start 推导（§11.1）。"""
        value = str(req.get('flushing_principle') or '').strip().lower()
        return value if value in FLUSHING_PRINCIPLES else 'start'

    def _available_flush_qty(self, req, location_id, required) -> float:
        """线边可用时倒冲：只冲已确认移入线边的数量，不足直接拒绝。"""
        moved = 0.0
        if self._table_exists('warehouse_tasks') \
                and self._table_exists('tasks'):
            rows = tenant_scoped_query(self.ds, 
                'SELECT COALESCE(SUM(w.qty), 0) AS moved FROM warehouse_tasks w '
                'JOIN tasks t ON t.id = w.task_id '
                'WHERE w.to_location_id = ? AND w.item_id = ? '
                "AND t.status = 'done'",
                [location_id, req.get('item_id')])
            if rows:
                moved = _num(rows[0].get('moved'))
        if moved <= 0:
            raise InventoryError(
                'PRODUCTION_FLUSH_NOT_AVAILABLE',
                '线边没有已确认移入的倒冲物料',
                {'requirement_id': req.get('id'),
                 'item_id': req.get('item_id'),
                 'location_id': location_id,
                 'required': required})
        if moved < required:
            raise InventoryError(
                'PRODUCTION_FLUSH_QTY_MISMATCH',
                '线边已确认移入量不足以倒冲',
                {'requirement_id': req.get('id'),
                 'required': required, 'available': moved})
        return min(moved, required)

    def _allocate_backflush_batch(self, item_id, org_id, qty, payload):
        """P3-3：倒冲缺省批按策略单批选择；不足抛 NoBatchMatchError。"""
        item_id = int(item_id or 0)
        org_id = int(org_id or 0)
        if not item_id or not org_id or qty <= 0:
            return None
        if not self._item_batch_tracked(item_id):
            return None
        from meta.services.batch_selection_service import (
            BatchSelectionService,
        )
        allocations = BatchSelectionService(self.ds).allocate(
            item_id, org_id, qty,
            required_date=(payload or {}).get('posting_date'),
            single_batch=True)
        if not allocations:
            return None
        return allocations[0].get('batch_id')

    def _item_batch_tracked(self, item_id) -> bool:
        try:
            rows = tenant_scoped_query(self.ds, 
                'SELECT batch_tracked FROM items WHERE id = ?', [item_id])
        except Exception:  # noqa: BLE001 - 老库缺列时视为不跟踪
            return False
        return bool(int(rows[0].get('batch_tracked') or 0)) if rows else False

    # ------------------------------------------------------------------
    # 序列号（G3）
    # ------------------------------------------------------------------
    def _write_serials(self, output_row_id, output_line_id, item_id, uom_id,
                       batch_id, qty, line, txn_ids, location_id, org_id,
                       actor) -> None:
        serials = line.get('serials') or []
        tracked = self._serial_tracked(item_id)
        if not tracked:
            return
        if len(serials) != int(qty):
            raise InventoryError(
                'PRODUCTION_SERIAL_COUNT_MISMATCH',
                '成品序列号条数必须等于合格量',
                {'output_line_id': output_line_id, 'qty_good': qty,
                 'serials': len(serials)})
        if not serials or not self._table_exists('serial_transactions'):
            return
        txn_id = txn_ids[0] if txn_ids else None
        now = MetaRepository.now()
        for ref in serials:
            serial_id = self._ensure_serial(
                ref, item_id, org_id, batch_id, location_id)
            self.ds.insert('serial_transactions', {
                'serial_id': serial_id, 'inventory_transaction_id': txn_id,
                'txn_type': 'receive', 'txn_date': now, 'org_to_id': org_id,
                'location_to_id': location_id, 'batch_to_id': batch_id,
                'usage_to': 'in_stores', 'quality_to': 'unrestricted',
                'doc_type': RCV_DOC_TYPE, 'doc_id': output_row_id,
                'line_id': output_line_id, 'created_by': actor,
                'created_at': now})

    def _serial_tracked(self, item_id: Any) -> bool:
        if _blank(item_id) or not self._column_exists('items', 'serial_tracked'):
            return False
        rows = tenant_scoped_query(self.ds, 'SELECT serial_tracked FROM items WHERE id = ?',
                             [item_id])
        return bool(rows and rows[0].get('serial_tracked'))

    def _ensure_serial(self, ref: Any, item_id, org_id, batch_id,
                       location_id) -> Any:
        from meta.services.serial_number_service import (
            SerialNumberService, normalize_serial_no)
        serial_no = normalize_serial_no(
            ref.get('serial_no') if isinstance(ref, dict) else ref)
        if not serial_no:
            raise InventoryError('PRODUCTION_SERIAL_INVALID',
                                 '序列号不能为空',
                                 {'item_id': item_id})
        row = SerialNumberService(self.ds).create_or_get({
            'item_id': item_id, 'org_id': org_id, 'serial_no': serial_no,
            'batch_id': batch_id, 'current_location_id': location_id,
            'source_type': 'produced', 'usage_status': 'in_stores',
            'write_create_event': False})
        return row.get('id')

    # ------------------------------------------------------------------
    # 批次（J5）
    # ------------------------------------------------------------------
    def _resolve_batch(self, header, operation, line, definition_output, index,
                       org_id, payload, qty=None) -> Any:
        policy = str(header.get('batch_policy') or 'own_each')
        if policy == 'none':
            return None
        if not _blank(line.get('batch_id')):
            return line.get('batch_id')
        if policy == 'same_number_as_primary':
            cached = payload.get('__primary_batch_id')
            if not _blank(cached):
                return cached
            rows = tenant_scoped_query(self.ds, 
                'SELECT o.batch_id FROM %s o JOIN %s d '
                'ON d.id = o.output_line_id '
                'WHERE o.task_id = ? AND d.is_primary = 1 AND o.batch_id IS NOT NULL '
                'LIMIT 1' % (OUTPUT_TABLE, DEF_OUTPUT_TABLE),
                [header.get('task_id')])
            if rows:
                payload['__primary_batch_id'] = rows[0]['batch_id']
                return rows[0]['batch_id']
            batch_id = self._ensure_batch(
                line.get('batch_no') or '%s-PRIMARY' % header.get('task_id'),
                definition_output.get('item_id'), org_id, qty)
            payload['__primary_batch_id'] = batch_id
            return batch_id
        # own_each：每行独立批次
        return self._ensure_batch(
            line.get('batch_no')
            or '%s-%s-%s' % (header.get('task_id'), definition_output.get('id'),
                             index),
            definition_output.get('item_id'), org_id, qty)

    def _ensure_batch(self, batch_no: Any, item_id: Any,
                      org_id: Any, qty: Any = None) -> Any:
        if _blank(batch_no):
            raise InventoryError('PRODUCTION_BATCH_REQUIRED',
                                 '批次策略要求生成批次号',
                                 {'item_id': item_id})
        if _blank(item_id):
            raise InventoryError('PRODUCTION_ITEM_REQUIRED',
                                 '缺少产出物料', {'batch_no': batch_no})
        if _blank(org_id):
            raise InventoryError('PRODUCTION_ORG_REQUIRED',
                                 '生成批次需要 org_id',
                                 {'batch_no': batch_no})
        qty = _num(qty)
        if qty <= 0:
            raise InventoryError('PRODUCTION_BATCH_QTY_INVALID',
                                 '生成批次需要正数报工数量',
                                 {'batch_no': batch_no, 'qty': qty})
        try:
            batch = BatchWriteService(self.ds).create_or_get({
                'batch_no': batch_no, 'item_id': item_id, 'org_id': org_id,
                'qty': qty, 'source': 'production',
                'status': 'planned', 'quality_status': 'unrestricted'})
        except BatchError as error:
            raise InventoryError('PRODUCTION_BATCH_INVALID', str(error),
                                 {'batch_no': batch_no, 'item_id': item_id,
                                  'rule': error.rule})
        return batch.get('id')

    # ------------------------------------------------------------------
    # 规则门禁（P1-2 产出容差 / P1-3 工序顺序 / P1-4 倒冲超耗）
    # ------------------------------------------------------------------
    def _dims_for_operation(self, operation: Optional[Dict[str, Any]]
                            ) -> Dict[str, Any]:
        """按工序所属工单解析参数维度（组织解析链统一走 work_order_dims）。"""
        work_order = None
        work_order_id = (operation or {}).get('work_order_id')
        if not _blank(work_order_id) and self._table_exists(WORK_ORDER_TABLE):
            rows = tenant_scoped_query(self.ds, 
                'SELECT * FROM %s WHERE id = ?' % WORK_ORDER_TABLE,
                [work_order_id])
            work_order = rows[0] if rows else None
        return dims_for_work_order(self.ds, work_order)

    def _tolerance_mode(self, operation: Optional[Dict[str, Any]]) -> str:
        """读产出/倒冲容差总开关；非法取值按 off 处理（统一走 rule_mode）。"""
        dims = self._dims_for_operation(operation)
        return read_mode(self.ds, PARAM_PRODUCTION_TOLERANCE_MODE, dims=dims)

    def expected_output_qty(self, operation: Optional[Dict[str, Any]]
                            ) -> Optional[float]:
        """工序应产出基准量（S6 唯一计算入口）。

        = 主产出行定额 × 工单计划量 / 工艺基准量；缺任一要素返回 None（不抛错），
        供容差判定 / UI / 后续报工共用。
        """
        operation = operation or {}
        definition_op_id = operation.get('work_definition_operation_id')
        work_order_id = operation.get('work_order_id')
        definition_id = operation.get('work_definition_id')
        if (_blank(definition_op_id) or _blank(work_order_id)
                or _blank(definition_id)
                or not self._table_exists(DEF_OUTPUT_TABLE)
                or not self._table_exists(WORK_ORDER_TABLE)):
            return None
        outputs = tenant_scoped_query(self.ds, 
            'SELECT qty FROM %s WHERE operation_id = ? '
            'ORDER BY is_primary DESC, id LIMIT 1' % DEF_OUTPUT_TABLE,
            [definition_op_id])
        work_orders = tenant_scoped_query(self.ds, 
            'SELECT planned_qty FROM %s WHERE id = ?' % WORK_ORDER_TABLE,
            [work_order_id])
        definitions = tenant_scoped_query(self.ds, 
            'SELECT base_qty FROM work_definitions WHERE id = ?',
            [definition_id])
        if not outputs or not work_orders or not definitions:
            return None
        qty = as_float(outputs[0].get('qty'))
        planned = as_float(work_orders[0].get('planned_qty'))
        base = as_float(definitions[0].get('base_qty'))
        if qty is None or planned is None or base is None or base <= 0:
            return None
        return qty * planned / base

    def _raise_or_trace_tolerance(self, mode: str, code: str, task_id: Any,
                                  trace_id: str, parameter_code: str,
                                  parameter_value: Any,
                                  inputs: Dict[str, Any]) -> None:
        """容差判定：warn 落 override 轨迹后放行；block 抛错由回滚后补写轨迹。"""
        if mode == TOLERANCE_MODE_BLOCK:
            raise InventoryError(code, RULES[code]['message'],
                                 _rule_details(code, trace_id, task_id,
                                               **inputs))
        trace_code(self.ds, code=code, trace_id=trace_id,
                   object_type=TRACE_OBJECT_TYPE, object_id=task_id,
                   parameter_code=parameter_code,
                   parameter_value=parameter_value, inputs=inputs)

    def _assert_output_tolerance(self, task_id: Any,
                                 operation: Dict[str, Any],
                                 payload: Dict[str, Any],
                                 trace_id: str) -> None:
        """P1-2：累计良品数超/欠产容差。

        数量口径（SSOT）= `production_task_outputs` 事实行聚合；禁止读
        `production_tasks.qty_good` / `work_order_operations.qty_confirmed`
        （均为投影，可能滞后或重复计数）。欠产仅在本次终报（complete）时校验。
        """
        mode = self._tolerance_mode(operation)
        if mode == TOLERANCE_MODE_OFF:
            return
        expected = self.expected_output_qty(operation)
        if expected is None or expected <= 0:
            return
        dims = self._dims_for_operation(operation)
        over_pct = _num(read_parameter(
            self.ds, PARAM_PRODUCTION_OVER_TOLERANCE_PCT,
            typed_default(PARAM_PRODUCTION_OVER_TOLERANCE_PCT), dims=dims))
        under_pct = _num(read_parameter(
            self.ds, PARAM_PRODUCTION_UNDER_TOLERANCE_PCT,
            typed_default(PARAM_PRODUCTION_UNDER_TOLERANCE_PCT), dims=dims))
        reported = self._aggregate(task_id).get('qty_good', 0.0)
        over_limit = round(expected * (1 + over_pct / 100.0), 6)
        if reported > over_limit:
            self._raise_or_trace_tolerance(
                mode, PRODUCTION_OVER_TOLERANCE, task_id, trace_id,
                PARAM_PRODUCTION_OVER_TOLERANCE_PCT, over_pct,
                {'expected_qty': round(expected, 6),
                 'reported_qty': round(reported, 6),
                 'over_tolerance_pct': over_pct})
            return
        if not _truthy(payload.get('complete')):
            return
        under_limit = round(expected * (1 - under_pct / 100.0), 6)
        if reported < under_limit:
            self._raise_or_trace_tolerance(
                mode, PRODUCTION_UNDER_TOLERANCE, task_id, trace_id,
                PARAM_PRODUCTION_UNDER_TOLERANCE_PCT, under_pct,
                {'expected_qty': round(expected, 6),
                 'reported_qty': round(reported, 6),
                 'under_tolerance_pct': under_pct})

    def _first_report(self, task_id: Any) -> bool:
        if not self._table_exists(OUTPUT_TABLE):
            return True
        try:
            rows = tenant_scoped_query(
                self.ds,
                'SELECT COUNT(*) AS n FROM %s WHERE task_id = ?' % OUTPUT_TABLE,
                [task_id])
        except Exception:  # noqa: BLE001 - 精简夹具 fail-open
            return True
        return not rows or int(rows[0].get('n') or 0) == 0

    def _assert_queue_time(self, operation: Dict[str, Any],
                           header: Dict[str, Any], task: Dict[str, Any],
                           trace_id: str, task_id: Any) -> None:
        """PE-M3：首次报工校验排队时间窗口（min/max_queue_minutes 快照）。"""
        operation = operation or {}
        header = header or {}
        task = task or {}
        min_raw = operation.get('min_queue_minutes')
        max_raw = operation.get('max_queue_minutes')
        if _blank(min_raw) and _blank(max_raw):
            return
        if not _blank(header.get('source_task_id')):
            return  # 返工任务豁免
        if not self._first_report(task_id):
            return
        work_order_id = operation.get('work_order_id')
        current_seq = operation.get('seq')
        if (_blank(work_order_id) or current_seq in (None, '')
                or not self._table_exists(OPERATION_TABLE)
                or not self._table_exists(HEADER_TABLE)):
            return
        try:
            prev_rows = tenant_scoped_query(
                self.ds,
                "SELECT id, seq FROM %s "
                "WHERE work_order_id = ? AND seq < ? "
                "AND COALESCE(count_point, FALSE) = TRUE "
                "AND COALESCE(is_outside_processing, FALSE) = FALSE "
                "AND status = ? ORDER BY seq DESC, id DESC LIMIT 1"
                % OPERATION_TABLE,
                [work_order_id, current_seq, OPERATION_STATUS_COMPLETED])
        except Exception:  # noqa: BLE001 - 缺列/精简夹具 fail-open
            return
        if not prev_rows:
            return
        prev_op_id = prev_rows[0].get('id')
        prev_headers = tenant_scoped_query(
            self.ds,
            'SELECT task_id FROM %s WHERE operation_id = ?' % HEADER_TABLE,
            [prev_op_id])
        prev_task_ids = [row.get('task_id') for row in prev_headers
                         if not _blank(row.get('task_id'))]
        if not prev_task_ids:
            return
        placeholders = ','.join('?' for _ in prev_task_ids)
        try:
            finish_rows = tenant_scoped_query(
                self.ds,
                'SELECT MAX(finished_at) AS finished_at FROM tasks '
                'WHERE id IN (%s) AND finished_at IS NOT NULL' % placeholders,
                prev_task_ids)
        except Exception:  # noqa: BLE001 - 缺列 fail-open
            return
        prev_finished = finish_rows[0].get('finished_at') if finish_rows else None
        started_at = task.get('started_at') or MetaRepository.now()
        wait_minutes = queue_wait_minutes(prev_finished, started_at)
        if wait_minutes is None:
            return
        details = {
            'operation_id': operation.get('id'),
            'prev_operation_id': prev_op_id,
            'wait_minutes': round(wait_minutes, 6),
            'min_queue_minutes': min_raw if not _blank(min_raw) else None,
            'max_queue_minutes': max_raw if not _blank(max_raw) else None,
        }
        if not _blank(min_raw):
            min_value = float(min_raw)
            if wait_minutes < min_value:
                raise InventoryError(
                    PRODUCTION_QUEUE_TIME_BELOW_MIN,
                    RULES[PRODUCTION_QUEUE_TIME_BELOW_MIN]['message'],
                    _rule_details(PRODUCTION_QUEUE_TIME_BELOW_MIN, trace_id,
                                  task_id, **details))
        if not _blank(max_raw):
            max_value = float(max_raw)
            if wait_minutes > max_value:
                raise InventoryError(
                    PRODUCTION_QUEUE_TIME_EXCEEDED,
                    RULES[PRODUCTION_QUEUE_TIME_EXCEEDED]['message'],
                    _rule_details(PRODUCTION_QUEUE_TIME_EXCEEDED, trace_id,
                                  task_id, **details))

    def _assert_sequence(self, operation: Dict[str, Any],
                         header: Optional[Dict[str, Any]], trace_id: str,
                         task_id: Any) -> None:
        """P1-3：前序工序未完成禁止开工/报工。

        前序定义：同工单内 `seq` 更小、`count_point=1`、非外协、状态未完成。
        豁免：当前工序为外协 / 当前任务为返工（`source_task_id` 非空）/
        与前序同属 `parallel` 序列的并行分支。
        """
        dims = self._dims_for_operation(operation)
        enforced = _truthy(read_parameter(
            self.ds, PARAM_PRODUCTION_SEQUENCE_ENFORCEMENT,
            typed_default(PARAM_PRODUCTION_SEQUENCE_ENFORCEMENT), dims=dims))
        if not enforced:
            return
        operation = operation or {}
        if _truthy(operation.get('is_outside_processing')):
            return
        if header is not None and not _blank(header.get('source_task_id')):
            return
        work_order_id = operation.get('work_order_id')
        current_seq = operation.get('seq')
        if _blank(work_order_id) or current_seq in (None, ''):
            return
        joined = (self._table_exists(DEF_OPERATION_TABLE)
                  and self._table_exists(DEF_SEQUENCE_TABLE))
        if joined:
            sql = (
                'SELECT o.id, o.seq, o.work_definition_operation_id, '
                'd.sequence_id, s.seq_type FROM {op} o '
                'LEFT JOIN {dop} d ON d.id = o.work_definition_operation_id '
                'LEFT JOIN {seq} s ON s.id = d.sequence_id '
                'WHERE o.work_order_id = ? AND o.seq < ? '
                'AND COALESCE(o.count_point, FALSE) = TRUE '
                'AND COALESCE(o.is_outside_processing, FALSE) = FALSE '
                'AND o.status <> ?').format(
                    op=OPERATION_TABLE, dop=DEF_OPERATION_TABLE,
                    seq=DEF_SEQUENCE_TABLE)
        else:
            sql = (
                'SELECT o.id, o.seq, o.work_definition_operation_id, '
                'NULL AS sequence_id, NULL AS seq_type FROM {op} o '
                'WHERE o.work_order_id = ? AND o.seq < ? '
                'AND COALESCE(o.count_point, FALSE) = TRUE '
                'AND COALESCE(o.is_outside_processing, FALSE) = FALSE '
                'AND o.status <> ?').format(op=OPERATION_TABLE)
        rows = tenant_scoped_query(self.ds, 
            sql, [work_order_id, current_seq, OPERATION_STATUS_COMPLETED])
        if not rows:
            return
        current_sequence_id = None
        if joined and not _blank(operation.get('work_definition_operation_id')):
            seq_rows = tenant_scoped_query(self.ds, 
                'SELECT sequence_id FROM %s WHERE id = ?' % DEF_OPERATION_TABLE,
                [operation.get('work_definition_operation_id')])
            current_sequence_id = (seq_rows[0].get('sequence_id')
                                   if seq_rows else None)
        rework_ops = self._rework_operation_ids(
            [row.get('id') for row in rows])
        blocking = []
        for row in rows:
            if (current_sequence_id is not None
                    and row.get('sequence_id') == current_sequence_id
                    and str(row.get('seq_type') or '') == SEQUENCE_TYPE_PARALLEL):
                continue  # 并行分支互不阻塞
            if row.get('id') in rework_ops:
                continue  # 返工工序不阻塞后续
            blocking.append(row.get('seq'))
        if not blocking:
            return
        raise InventoryError(
            WO_OP_SEQUENCE_VIOLATION, RULES[WO_OP_SEQUENCE_VIOLATION]['message'],
            _rule_details(WO_OP_SEQUENCE_VIOLATION, trace_id, task_id,
                          blocking_operation_seq=sorted(blocking)))

    def _rework_operation_ids(self, operation_ids: List[Any]) -> set:
        """前序工序中属于返工任务（`production_tasks.source_task_id` 非空）的集合。"""
        ids = [item for item in operation_ids if not _blank(item)]
        if not ids or not self._table_exists(HEADER_TABLE):
            return set()
        placeholders = ','.join('?' * len(ids))
        rows = tenant_scoped_query(self.ds, 
            "SELECT DISTINCT operation_id FROM %s WHERE operation_id IN (%s) "
            "AND source_task_id IS NOT NULL AND source_task_id <> ''"
            % (HEADER_TABLE, placeholders), ids)
        return {row.get('operation_id') for row in rows}

    def _assert_consumption_tolerance(self, header: Dict[str, Any],
                                      operation: Dict[str, Any],
                                      entries: List[Dict[str, Any]],
                                      trace_id: str) -> None:
        """P1-4：倒冲累计消耗超 `work_order_components.qty_required` 容差。

        口径：`qty_consumed`（NULL 按 0）+ 本次倒冲量，与组件需求量比较；
        领料用量的 `qty_issued` 是另一口径，禁止混用。
        """
        work_order_id = operation.get('work_order_id')
        if _blank(work_order_id) or not self._table_exists(COMPONENT_TABLE):
            return
        mode = self._tolerance_mode(operation)
        if mode == TOLERANCE_MODE_OFF:
            return
        dims = self._dims_for_operation(operation)
        over_pct = _num(read_parameter(
            self.ds, PARAM_PRODUCTION_CONSUMPTION_OVER_TOLERANCE_PCT,
            typed_default(PARAM_PRODUCTION_CONSUMPTION_OVER_TOLERANCE_PCT),
            dims=dims))
        flush_by_item: Dict[Any, float] = {}
        for entry in entries:
            item_id = entry.get('item_id')
            flush_by_item[item_id] = (flush_by_item.get(item_id, 0.0)
                                      + _num(entry.get('qty')))
        task_id = header.get('task_id')
        for item_id, flush_qty in flush_by_item.items():
            rows = tenant_scoped_query(self.ds, 
                'SELECT COALESCE(SUM(qty_required), 0) AS required_qty, '
                'COALESCE(SUM(qty_consumed), 0) AS consumed_qty FROM %s '
                'WHERE work_order_id = ? AND component_item_id = ?'
                % COMPONENT_TABLE, [work_order_id, item_id])
            row = rows[0] if rows else {}
            required = _num(row.get('required_qty'))
            consumed = _num(row.get('consumed_qty'))
            if required <= 0:
                continue
            limit = round(required * (1 + over_pct / 100.0), 6)
            projected = round(consumed + flush_qty, 6)
            if projected > limit:
                self._raise_or_trace_tolerance(
                    mode, PRODUCTION_CONSUMPTION_OVER_TOLERANCE, task_id,
                    trace_id, PARAM_PRODUCTION_CONSUMPTION_OVER_TOLERANCE_PCT,
                    over_pct,
                    {'item_id': item_id,
                     'qty_required': round(required, 6),
                     'qty_consumed': round(consumed, 6),
                     'flush_qty': round(flush_qty, 6),
                     'over_tolerance_pct': over_pct})

    # ------------------------------------------------------------------
    # 读取 / 校验
    # ------------------------------------------------------------------
    def _load_task(self, task_id: Any) -> Dict[str, Any]:
        rows = tenant_scoped_query(self.ds, 'SELECT * FROM tasks WHERE id = ?', [task_id])
        if not rows:
            raise InventoryError('TASK_NOT_FOUND', '任务不存在',
                                 {'task_id': task_id})
        return rows[0]

    def _header(self, task_id: Any) -> Optional[Dict[str, Any]]:
        if _blank(task_id) or not self._table_exists(HEADER_TABLE):
            return None
        rows = tenant_scoped_query(self.ds, 'SELECT * FROM %s WHERE task_id = ?' % HEADER_TABLE,
                             [task_id])
        return rows[0] if rows else None

    def _load_operation(self, operation_id: Any) -> Dict[str, Any]:
        if _blank(operation_id):
            raise InventoryError('PRODUCTION_OPERATION_REQUIRED',
                                 '生产任务必须关联工序（G4）',
                                 {'operation_id': operation_id})
        rows = tenant_scoped_query(self.ds, 'SELECT * FROM %s WHERE id = ?' % OPERATION_TABLE,
                             [operation_id])
        if not rows:
            raise InventoryError('PRODUCTION_OPERATION_NOT_FOUND', '工序不存在',
                                 {'operation_id': operation_id})
        return rows[0]

    def _definition_batch_policy(self, operation: Dict[str, Any]) -> str:
        definition_id = operation.get('work_definition_id')
        if _blank(definition_id) \
                or not self._column_exists('work_definitions', 'batch_policy'):
            return 'own_each'
        rows = tenant_scoped_query(self.ds, 
            'SELECT batch_policy FROM work_definitions WHERE id = ?',
            [definition_id])
        if rows and not _blank(rows[0].get('batch_policy')):
            return str(rows[0]['batch_policy'])
        return 'own_each'

    def _definition_output(self, operation: Dict[str, Any],
                           output_line_id: Any) -> Dict[str, Any]:
        if not self._table_exists(DEF_OUTPUT_TABLE):
            raise InventoryError('PRODUCTION_OUTPUT_REQUIRED',
                                 '产出定义表不存在',
                                 {'output_line_id': output_line_id})
        rows = tenant_scoped_query(self.ds, 
            'SELECT * FROM %s WHERE id = ?' % DEF_OUTPUT_TABLE,
            [output_line_id])
        if not rows:
            raise InventoryError('PRODUCTION_OUTPUT_NOT_FOUND',
                                 '产出定义行不存在',
                                 {'output_line_id': output_line_id})
        output = rows[0]
        if not self._output_belongs_to_operation(output, operation):
            raise InventoryError(
                'PRODUCTION_OUTPUT_OPERATION_MISMATCH',
                '产出定义行不属于该工序',
                {'output_line_id': output_line_id,
                 'operation_id': operation.get('id')})
        return output

    def _output_belongs_to_operation(self, output, operation) -> bool:
        op_id = output.get('operation_id')
        if _blank(op_id):
            return False
        if str(op_id) == str(operation.get('work_definition_operation_id')):
            return True
        definition_id = operation.get('work_definition_id')
        if _blank(definition_id) or not self._table_exists(DEF_OPERATION_TABLE):
            return False
        rows = tenant_scoped_query(self.ds, 
            'SELECT 1 FROM %s WHERE id = ? AND definition_id = ? LIMIT 1'
            % DEF_OPERATION_TABLE, [op_id, definition_id])
        return bool(rows)

    def _link_operation(self, task_id: Any, operation_id: Any) -> None:
        self.ds.update('tasks', task_id, {
            'line_refs': json.dumps([int(operation_id)])})

    # ------------------------------------------------------------------
    # 事件 / 结果
    # ------------------------------------------------------------------
    def _event_posted(self, task_id: Any, client_token: str) -> bool:
        # CAP-35 边界：这里是 task_events 的「同一事件不重复记账」，
        # 与 core/child_task 的「同一业务事实不重复建任务」语义不同，不合并。
        if not self._table_exists(EVENT_TABLE):
            return False
        rows = tenant_scoped_query(self.ds, 
            "SELECT 1 FROM task_events WHERE task_id = ? "
            "AND event_type = 'production_report' AND doc_ref = ? LIMIT 1",
            [task_id, client_token])
        return bool(rows)

    def _write_event(self, task_id: Any, client_token: str,
                     payload: Dict[str, Any], totals: Dict[str, float],
                     output_ids: List[Any], actor: Optional[str]) -> None:
        if not self._table_exists(EVENT_TABLE):
            return
        now = MetaRepository.now()
        snapshot = {
            'client_token': client_token,
            'result_profile': 'operation_qty',
            'totals': totals,
            'output_ids': output_ids,
            'disposition': payload.get('disposition'),
        }
        self.ds.insert(EVENT_TABLE, {
            'id': uuid4().hex,
            'task_id': task_id, 'event_type': 'production_report',
            'from_status': None, 'to_status': None, 'actor': actor,
            'payload': json.dumps(snapshot, ensure_ascii=False, default=str),
            'doc_ref': client_token, 'occurred_at': now, 'created_at': now})

    def _advance_task(self, task_id: Any, payload: Dict[str, Any],
                      totals: Dict[str, float]) -> None:
        status = 'done' if payload.get('complete') else 'in_progress'
        if status == 'done':
            # EX-12：存在未处置异常的任务不得进入 done
            open_count = self._open_exception_count(task_id)
            if open_count:
                raise InventoryError(
                    'TASK_EXCEPTION_OPEN', '存在未处置异常，不能完成任务',
                    {'task_id': task_id, 'open_exceptions': open_count})
        now = MetaRepository.now()
        repo = MetaRepository(self.ds, 'task')
        current = repo.fetch(task_id) or {}
        # started_at 保持首写语义（COALESCE），故先读后写而非直接覆盖
        fields = {
            'status': status,
            'started_at': current.get('started_at') or now,
            'updated_at': now,
        }
        if status == 'done':
            fields['finished_at'] = now
        repo.update_allowed(task_id, fields)

    def _summary(self, task_id: Any, client_token: Any,
                 totals: Optional[Dict[str, float]] = None,
                 output_count: int = 0) -> Dict[str, Any]:
        return {
            'task_id': task_id,
            'client_token': client_token,
            'totals': totals or self._aggregate(task_id),
            'output_count': output_count,
        }

    def _aggregate(self, task_id: Any) -> Dict[str, float]:
        if _blank(task_id):
            return {'qty_good': 0.0, 'qty_rejected': 0.0, 'qty_scrapped': 0.0}
        rows = tenant_scoped_query(self.ds, 
            'SELECT COALESCE(SUM(qty_good), 0) AS g, '
            'COALESCE(SUM(qty_rejected), 0) AS r, '
            'COALESCE(SUM(qty_scrapped), 0) AS s FROM %s WHERE task_id = ?'
            % OUTPUT_TABLE, [task_id])
        row = rows[0] if rows else {}
        return {'qty_good': round(_num(row.get('g')), 6),
                'qty_rejected': round(_num(row.get('r')), 6),
                'qty_scrapped': round(_num(row.get('s')), 6)}

    def _write_measurements(self, operation: Dict[str, Any],
                            measurements: List[Dict[str, Any]],
                            client_token: str,
                            actor: Optional[str]) -> List[Any]:
        """报工附带的工艺参数读数 → `measurement_records`（SOT-E10/E30，不复制结论）。

        §9.4 采集契约：按 `parameter_code` 定位本工序 `direction=collect` 的
        `process_instruction` → 校验数据类型 → 快照 `spec_min/max` → 落读数行；
        规格快照只读、不反查（W-20）。
        """
        if not self._table_exists('measurement_records'):
            raise InventoryError('PRODUCTION_MEASUREMENT_TABLE_MISSING',
                                 'measurement_records 表不存在',
                                 {'operation_id': operation.get('id')})
        subject_id = operation.get('work_order_id') or operation.get('id')
        source_ref = 'work_order_operation:%s' % operation.get('id')
        definition_op_id = operation.get('work_definition_operation_id')
        params = self._collect_parameters(definition_op_id)
        has_snapshot = self._column_exists('measurement_records',
                                           'process_instruction_id')
        now = MetaRepository.now()
        ids: List[Any] = []
        for index, item in enumerate(measurements, start=1):
            parameter_code = item.get('parameter_code')
            if _blank(item.get('measuring_point_id')) \
                    and _blank(item.get('characteristic_id')) \
                    and _blank(parameter_code):
                raise InventoryError(
                    'PRODUCTION_MEASUREMENT_POINT_REQUIRED',
                    '采集读数必须指定测点、检验特性或工艺参数编码',
                    {'seq': index})
            if item.get('value_num') is None \
                    and _blank(item.get('value_text')):
                raise InventoryError(
                    'PRODUCTION_MEASUREMENT_VALUE_REQUIRED',
                    '采集读数必须提供 value_num 或 value_text',
                    {'seq': index})
            instruction = self._resolve_parameter(params, parameter_code, index)
            if instruction is not None:
                self._assert_value_type(instruction, item, index)
            row: Dict[str, Any] = {
                'subject_type': 'WORK_ORDER', 'subject_id': subject_id,
                'measuring_point_id': item.get('measuring_point_id'),
                'characteristic_id': item.get('characteristic_id'),
                'value_num': item.get('value_num'),
                'value_text': item.get('value_text'),
                'uom_id': item.get('uom_id'),
                'observed_at': item.get('observed_at') or now,
                'source': 'WORK_ORDER', 'source_ref': source_ref,
                'entered_by': actor, 'note': item.get('note'),
                'created_at': now,
            }
            if has_snapshot and instruction is not None:
                row['process_instruction_id'] = instruction.get('id')
                row['spec_min_value'] = instruction.get('min_value')
                row['spec_max_value'] = instruction.get('max_value')
            ids.append(self.ds.insert('measurement_records', row))
        return ids

    def _collect_parameters(self, operation_id: Any) -> Dict[str, Dict[str, Any]]:
        """工序上 direction=collect 的工艺参数，按 parameter_code 索引（W-19）。"""
        if _blank(operation_id) \
                or not self._table_exists('process_instructions'):
            return {}
        rows = tenant_scoped_query(self.ds, 
            "SELECT id, parameter_code, data_type, min_value, max_value, "
            "is_required FROM process_instructions WHERE operation_id = ? "
            "AND instruction_kind = 'parameter' AND direction = 'collect'",
            [operation_id])
        return {str(r['parameter_code']): r for r in rows
                if not _blank(r.get('parameter_code'))}

    def _resolve_parameter(self, params: Dict[str, Dict[str, Any]],
                           parameter_code: Any,
                           index: int) -> Optional[Dict[str, Any]]:
        if _blank(parameter_code):
            return None
        row = params.get(str(parameter_code))
        if row is None:
            raise InventoryError(
                'PRODUCTION_PARAMETER_INVALID',
                '采集参数不是该工序的 collect 工艺参数',
                {'seq': index, 'parameter_code': parameter_code})
        return row

    def _assert_value_type(self, instruction: Dict[str, Any],
                           item: Dict[str, Any], index: int) -> None:
        """采集值类型必须与 process_instruction.data_type 一致（W-23 记录性不阻断越界）。"""
        data_type = instruction.get('data_type')
        if data_type == 'numeric' and item.get('value_num') is None:
            raise InventoryError(
                'PRODUCTION_PARAMETER_INVALID',
                '数值型工艺参数必须提供 value_num',
                {'seq': index,
                 'parameter_code': instruction.get('parameter_code')})
        if data_type in ('text', 'date') and _blank(item.get('value_text')):
            raise InventoryError(
                'PRODUCTION_PARAMETER_INVALID',
                '文本/日期型工艺参数必须提供 value_text',
                {'seq': index,
                 'parameter_code': instruction.get('parameter_code')})

    def _assert_required_parameters(self, operation: Dict[str, Any],
                                    measurements: List[Dict[str, Any]],
                                    task_id: Any) -> None:
        """必填 collect 参数缺失 → 阻断报工（W-22；在写账之前抛错）。"""
        operation_id = operation.get('id')
        # 参数定义挂在 work_definition_operations；无该列时不回退到工单工序 id，
        # 避免两张表相同 id 误命中（静默错配）或必填校验假通过。
        params = self._collect_parameters(
            operation.get('work_definition_operation_id'))
        required = {code: row for code, row in params.items()
                    if _truthy(row.get('is_required'))}
        if not required:
            return
        provided = {str(m.get('parameter_code')) for m in measurements
                    if not _blank(m.get('parameter_code'))}
        collected_ids = self._collected_parameter_ids(operation_id)
        missing = sorted(
            code for code, row in required.items()
            if code not in provided and row.get('id') not in collected_ids)
        if missing:
            raise InventoryError(
                'PRODUCTION_PARAMETER_REQUIRED',
                '必填工艺参数未采集',
                {'task_id': task_id, 'missing': missing})

    def _collected_parameter_ids(self, operation_id: Any) -> set:
        """同工序已采集（未冲销）的 process_instruction_id 集合（累计口径）。"""
        if _blank(operation_id) \
                or not self._column_exists('measurement_records',
                                           'process_instruction_id'):
            return set()
        rows = tenant_scoped_query(self.ds, 
            "SELECT process_instruction_id FROM measurement_records "
            "WHERE source = 'WORK_ORDER' AND source_ref = ? "
            "AND COALESCE(is_reversed, FALSE) = FALSE "
            "AND reversal_of_id IS NULL",
            ['work_order_operation:%s' % operation_id])
        return {r['process_instruction_id'] for r in rows
                if not _blank(r.get('process_instruction_id'))}

    def in_range_of(self, record_id: Any) -> Optional[bool]:
        """读时派生某条读数的 in_range（SOT-E31）；冲销行返回 None。"""
        rows = tenant_scoped_query(self.ds, 
            'SELECT * FROM measurement_records WHERE id = ?', [record_id])
        if not rows:
            return None
        row = rows[0]
        if _truthy(row.get('is_reversed')):
            return None
        if tenant_scoped_query(self.ds, 
                'SELECT 1 FROM measurement_records '
                'WHERE reversal_of_id = ? LIMIT 1', [record_id]):
            return None
        return derive_in_range(row.get('value_num'), row.get('spec_min_value'),
                               row.get('spec_max_value'))

    def _output_already_reported(self, task_id: Any,
                                 output_line_id: Any) -> bool:
        rows = tenant_scoped_query(self.ds, 
            'SELECT 1 FROM %s WHERE task_id = ? AND output_line_id = ? LIMIT 1'
            % OUTPUT_TABLE, [task_id, output_line_id])
        return bool(rows)

    def _open_exception_count(self, task_id: Any) -> int:
        if not self._table_exists('task_exceptions'):
            return 0
        rows = tenant_scoped_query(self.ds, 
            "SELECT COUNT(*) AS n FROM task_exceptions "
            "WHERE task_id = ? "
            "AND status IN ('open', 'pending_review', 'escalated')", [task_id])
        return int(rows[0]['n'] or 0) if rows else 0

    # ------------------------------------------------------------------
    def _table_exists(self, name: str) -> bool:
        return table_exists(self.ds, name)

    def _column_exists(self, table: str, column: str) -> bool:
        try:
            self.ds.query(
                f'SELECT {column} FROM {table} WHERE 1 = 0 '
                '/* tenant_id: schema 列探针，不读取数据行 */', [])
        except Exception:  # noqa: BLE001
            return False
        return True
