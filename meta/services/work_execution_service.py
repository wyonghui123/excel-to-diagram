# -*- coding: utf-8 -*-
"""作业层执行服务：任务确认 / 冲销（A8）。

依据:
  - docs/specs/tasks-wms-work-execution-2026-11-25.md §14.4（确认契约）
  - docs/specs/tasks-wms-work-execution-2026-11-25.md §14.5（逆向规则）
  - docs/specs/tasks-wms-work-execution-2026-11-25.md §14.3（异常矩阵）

单一事实:
  · 确认数量唯一落在 `inventory_transactions`（带执行锚 `source_doc_type='warehouse_task'`）。
  · `reservation.qty_fulfilled` 由事务聚合重算，不累加。
  · 任务状态只经本服务迁移；`done` 无出边，撤销走冲销 + 新任务。
  · 异常不写账：数量后果由任务自身事务承担；升级只写 `task_exception.case_id`。

事务模式（`task_kind_profile.transaction_profile`）:
  · move_pair：MOVE_OUT + MOVE_IN 成对（P0-T2/T3/T4）。
  · 非移动类按 `result_profile` 分发到结果落点（B3，SOT-E14 只查配置不判 kind）：
      count_variance → 回写盘点行 + 差异 ADJ_INCREASE/ADJ_DECREASE；
      measurement    → 状态变更 STS_OUT/STS_IN 对（AC-07，见 `_post_status_pair`）；
      acceptance_result → 结论写被验收单据；
      operation_qty  → VAS 按 inventory_effect 过账；
      none           → 只写 task_events 结果行（pack 等无数量后果）。
  · 无事务的确认必须留结果行（§0-4「每次确认产生事务或结果行」）。
"""
import json
import logging
import math
import sqlite3
import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, List, NamedTuple, Optional

from meta.core.meta_repository import MetaRepository
from meta.core.state_action import apply_state
from meta.core.tenant_sql_guard import (
    apply_tenant_scope, tenant_scoped_query,
)
from meta.core.tenant_context import current_tenant_id
from meta.core.asset_rule_codes import (
    LOC_CAPACITY_EXCEEDED, LOC_DG_SEGREGATION_VIOLATION, LOC_MIX_FORBIDDEN,
    LOC_STORAGE_CONDITION_MISMATCH, PACK_MIXING_VIOLATION, RULES)
from meta.core.asset_rule_params import (
    PARAM_WMS_DG_SEGREGATION_MODE,
    PARAM_WMS_LOCATION_CAPACITY_MODE, PARAM_WMS_LOCATION_MIXING_MODE,
    PARAM_WMS_MIXING_TRACE_ENABLED, PARAM_WMS_STORAGE_CONDITION_MODE,
    typed_default)
from meta.core.coercion import is_blank, now_str
from meta.core.container_rules import (
    DG_SEGREGATION_DIMENSION, LOCATION_MIXING_DIMENSIONS, MIXING_DIMENSIONS,
    container_compatibility)
from meta.core.feature_flags import is_enabled
from meta.core.parameter_reader import read_parameter
from meta.core.task_kind_profile import (
    TaskKindProfileError,
    assert_doc_ref_allowed as _assert_doc_ref_allowed,
    parse_allowed_doc_ref_types,  # noqa: F401 - 保留模块级 API（实现已下沉 L0）
)
from meta.core.repository_support import column_exists, table_exists
from meta.core.rule_mode import read_mode
from meta.core.rule_trace import trace_blocked, trace_code
from meta.core.task_event_schema import record_task_event
from meta.services.handling_unit_service import HandlingUnitService
from meta.core.exception_queue import HuExceptionService
from meta.services.change_notification_service import (
    ChangeEventRequest,
    ChangeNotificationService,
)
from meta.core.hook_registry import get_hook
from meta.core.inventory_errors import InventoryError
from meta.services.inventory_posting_service import InventoryPostingService
from meta.services.notification_task_bridge import NotificationTaskBridge
import meta.services.status_reducers  # noqa: F401 - 触发状态投影注册
from meta.services.operation_status_projection import operation_ids_for_row
from meta.core.status_projection import apply_projection
from meta.core.guard_support import is_blank as _blank

logger = logging.getLogger(__name__)

EXEC_DOC_TYPE = 'warehouse_task'
FEATURE_FLAG = 'ENABLE_WMS_WORK_EXECUTION'
#: M6：按仓启用控制参数（org_id 维度；未注册该定义时沿用全局开关）
ORG_FEATURE_PARAM = 'wms_work_execution_enabled'
TOKEN_PREFIX_REVERSAL = 'rev:'
CONFIRMABLE_STATUSES = ('ready', 'claimed', 'in_progress')
#: 离线回放允许的任务状态（S14）；done/cancelled 走冲突码，其余非法状态走状态非法码
OFFLINE_CONFIRM_STATUSES = ('claimed', 'in_progress')
#: 离线回放允许的未来时钟偏差（秒）
OFFLINE_CLOCK_SKEW_SECONDS = 300
#: B4：作业异常升级案类型（v374）
CASE_TYPE_TASK_EXCEPTION = 'WMS_TASK_EXCEPTION'
SOURCE_TASK_EXCEPTION = 'task_exception'

#: W7/W8：库位级守卫适用的入库类作业（上架/合位；拣货出库不参与）
LOCATION_GUARD_KINDS = ('wms_putaway', 'wms_move', 'wms_replenish')
#: 库位级混装维度 → (确认行/WT 字段, location_class 允许混装标志)
#: 维度名取 ``MIXING_DIMENSIONS`` ∪ ``LOCATION_MIXING_DIMENSIONS``，
#: 不在本模块另立词表。``stock_status`` 仅库位级可用（来自库存余额）。
LOCATION_MIXING_FLAGS = (
    ('item_id', 'allow_mixed_item'),
    ('batch_id', 'allow_mixed_batch'),
    ('org_id', 'allow_mixed_org'),
    ('stock_status', 'allow_mixed_status'),
)
#: 库位级守卫适用档位；取值域唯一真源在 ``asset_rule_params.MODE_VALUES``
#: （未知值按 off 处理：配置错误不得扩大拦截面）。

#: transaction_profile -> (出 leg 类型码, 入 leg 类型码)；None 表示不过账
PROFILE_POSTING = {
    'move_pair': ('MOVE_OUT', 'MOVE_IN'),
    'status_pair': None,
    'adjust': None,
    'wo_pair': None,
    'effect_driven': None,
    'location_event': None,
    'none': None,
}

#: result_profile -> 结果落点方法名；None 表示确认只写结果行（无业务对象）
RESULT_LANDING = {
    'none': None,
    'count_variance': '_confirm_count',
    'measurement': '_confirm_measurement',
    'acceptance_result': '_confirm_acceptance',
    'operation_qty': '_confirm_vas',
    'service_result': '_confirm_service_visit',
    'pack': '_confirm_pack',
}

#: 验收结论落点：doc_ref_type -> (表, 结论列, 备注列, 时间列)
ACCEPTANCE_TARGETS = {
    'equipment_installation': ('equipment_installations',
                               'commission_result', 'commission_note',
                               'commissioned_at'),
}

#: 验收结论枚举：与 equipment_installations.commission_result CHECK 镜像（S6）
ACCEPTANCE_RESULTS = ('PASS', 'CONDITIONAL', 'FAIL')
#: 结论 -> 备注必填（S7：后端强校验，前端由 note_required_for 驱动）
CONCLUSION_NOTE_REQUIRED = frozenset({'CONDITIONAL', 'FAIL'})

#: 结果型 profile：结果已落业务单据 / 仅留结果行，确认行无业务含义（S8）
RESULT_ONLY_PROFILES = frozenset({'acceptance_result', 'service_result'})

#: 结果审计白名单：result_profile -> 写入 task_events.payload.result 的字段（S9）
RESULT_EVENT_FIELDS = {
    'acceptance_result': ('conclusion', 'note'),
    'service_result': ('note',),
}

#: 照片/签名证据门禁（P2-6 / S15，唯一真源）：
#: result_profile -> {kind: {'min': n, 'max': m} | {'required': bool}}
#: 未注册 profile 提交证据一律拒绝；下发与校验共用本注册表。
RESULT_EVIDENCE_POLICY = {
    'acceptance_result': {
        'photo': {'min': 1, 'max': 6},
        'signature': {'required': False},
    },
    'service_result': {
        'photo': {'min': 0, 'max': 6},
        'signature': {'required': True},
    },
}

#: 证据附件允许的 MIME 前缀（照片与签名位图）
EVIDENCE_MIME_PREFIX = 'image/'
#: 证据审计白名单字段（S16）
EVIDENCE_EVENT_FIELDS = ('attachment_id', 'kind', 'sha256', 'captured_at')

#: 服务族工单类型（与 work_order.yaml order_type 枚举同源，drift 测试守门；S13）
SERVICE_ORDER_TYPES = ('service', 'repair', 'install', 'maintenance')
#: 工单自动完成控制参数（默认 true；缺定义/缺值按开，仅该开关 fail-open）
PARAM_WORK_ORDER_AUTO_RESOLVE = 'work_order_auto_resolve'
#: 工序终态；全部终态且至少一个 completed 视为完工
TERMINAL_OPERATION_STATUSES = ('completed', 'cancelled')
#: 已结算 / 已取消工单不再推进（幂等保护）
SETTLED_WORK_ORDER_STATUSES = ('Resolved', 'Closed', 'Cancelled')

#: 异常矩阵（§14.3），值为允许的 resolution 集合
EXCEPTION_MATRIX = {
    'short_pick': {'reallocate', 'adjust', 'reserve_release',
                   'manual_review', 'escalate_case'},
    'damage': {'adjust', 'reserve_release', 'manual_review', 'escalate_case'},
    'wrong_item': {'reserve_release', 'return_to_stock', 'manual_review',
                   'escalate_case'},
    'empty_location': {'reallocate', 'reserve_release', 'manual_review',
                       'escalate_case'},
    'qty_mismatch': {'reallocate', 'adjust', 'reserve_release',
                     'return_to_stock', 'manual_review', 'escalate_case'},
    'hu_mismatch': {'return_to_stock', 'manual_review', 'escalate_case'},
    'other': {'manual_review', 'escalate_case'},
}

#: 处置结果 -> 任务状态（manual_review / escalate_case 保持 blocked）
RESOLUTION_STATUS = {
    'reallocate': 'done',
    'adjust': 'done',
    'reserve_release': 'done',
    'return_to_stock': 'done',
    'manual_review': 'blocked',
    'escalate_case': 'blocked',
}


def _now_us() -> str:
    """微秒时间戳：冲销行需避开 `uk_mr_obs`（秒级 observed_at + source_ref）。"""
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S.%f')


def _parse_client_time(value: Any) -> datetime:
    """解析离线回放的客户端时间（ISO8601 / 带 Z）；返回本地 naive 时间。"""
    text = str(value or '').strip()
    if text.endswith('Z'):
        text = text[:-1] + '+00:00'
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone().replace(tzinfo=None)
    return parsed


def _norm(value: Any) -> str:
    """扫码值规范化：去空白 + 大写（条码/库位码大小写不敏感比对）。"""
    return str(value or '').strip().upper()


def _serial_ref(ref: Any) -> Any:
    """序列号证据项归一：dict 取 serial_no / id，其余原样返回。"""
    return (ref.get('serial_no') or ref.get('id')) if isinstance(ref, dict) else ref


# ----------------------------------------------------------------------
# 扫码证据校验器注册表（C5）
#
# 主流程只按固定顺序遍历调用，不再按 task_kind 分支；
# 新增扫码对象类型 = 注册一个校验器，不改确认主流程。
# `ctx` 为归一化后的任务事实（库位/物料/批次/容器/库存状态）。
# ----------------------------------------------------------------------
def _validate_location(svc: 'WorkExecutionService', ctx: Dict[str, Any]) -> None:
    expected = svc._scalar('locations', 'code', ctx['location_id'])
    if _blank(expected) or _norm(expected) != ctx['location_code']:
        raise InventoryError(
            'TASK_SCAN_LOCATION_MISMATCH', '库位不符',
            {'task_id': ctx['task_id'], 'expected': expected,
             'scanned': ctx['evidence'].get('location_code')})


def _validate_item(svc: 'WorkExecutionService', ctx: Dict[str, Any]) -> None:
    """物料扫码校验：商品编码或 item_barcodes 任一命中即通过（T12）。

    条码唯一真源是 item_barcodes（I-35），不再读派生列 items.barcode。
    解析规则与 POS / 导入共用 `ItemBarcodeService.resolve_by_barcode`。
    """
    item_id = ctx['item_id']
    expected_item_code = svc._scalar('items', 'code', item_id)
    scanned_raw = ctx['evidence'].get('item_code')
    if _norm(scanned_raw) == _norm(expected_item_code):
        return

    from meta.services.item_barcode_service import ItemBarcodeService
    try:
        hit = ItemBarcodeService(svc.ds).resolve_by_barcode(
            scanned_raw, location_id=ctx.get('location_id'))
    except Exception:  # noqa: BLE001 - 缺表 / 脏码一律按未命中
        hit = None
    if hit and str(hit['item_id']) == str(item_id):
        return

    raise InventoryError(
        'TASK_SCAN_ITEM_MISMATCH', '物料不符',
        {'task_id': ctx['task_id'], 'expected': expected_item_code,
         'scanned': ctx['evidence'].get('item_code')})


def _validate_batch(svc: 'WorkExecutionService', ctx: Dict[str, Any]) -> None:
    batch_id = ctx['batch_id']
    if _blank(batch_id):
        return
    expected = svc._scalar('batches', 'batch_no', batch_id)
    if not ctx['batch_no']:
        raise InventoryError(
            'TASK_SCAN_EVIDENCE_INCOMPLETE', '该任务要求扫码批次',
            {'task_id': ctx['task_id'], 'expected': expected})
    if _norm(expected) != ctx['batch_no']:
        raise InventoryError(
            'TASK_SCAN_BATCH_MISMATCH', '批次不符',
            {'task_id': ctx['task_id'], 'expected': expected,
             'scanned': ctx['evidence'].get('batch_no')})


def _validate_serial(svc: 'WorkExecutionService', ctx: Dict[str, Any]) -> None:
    """物料启用序列追踪且提供证据时：属于该物料 / 不重复 / 数量一致。"""
    item_id = ctx['item_id']
    if not svc._scalar('items', 'serial_tracked', item_id):
        return
    refs = svc._scan_serials(ctx['evidence'])
    if not refs:
        return
    org_id = svc._resolve_org(ctx['org_location_id'])
    serials: List[str] = []
    seen = set()
    for ref in refs:
        serial_key = _norm(_serial_ref(ref))
        if serial_key in seen:
            raise InventoryError(
                'TASK_SERIAL_DUPLICATE', '序列号重复扫描',
                {'task_id': ctx['task_id'], 'serial_no': serial_key})
        seen.add(serial_key)
        row = svc._find_serial_row(item_id, org_id, serial_key)
        if row is None:
            raise InventoryError(
                'TASK_SERIAL_NOT_FOUND', '序列号不存在或不属于该物料/组织',
                {'task_id': ctx['task_id'],
                 'serial_no': str(_serial_ref(ref))})
        serials.append(str(row.get('serial_no') or serial_key))
    qty = svc._scan_qty(ctx['payload'])
    if qty is not None and len(serials) != qty:
        raise InventoryError(
            'TASK_SERIAL_MISMATCH', '序列号数量与确认数量不一致',
            {'task_id': ctx['task_id'], 'qty': qty, 'serials': len(serials)})
    ctx['serials'] = serials


def _validate_hu(svc: 'WorkExecutionService', ctx: Dict[str, Any]) -> None:
    hu_id = ctx['hu_id']
    if _blank(hu_id):
        return
    expected = svc._scalar('handling_units', 'hu_no', hu_id)
    if not ctx['hu_no']:
        raise InventoryError(
            'TASK_SCAN_EVIDENCE_INCOMPLETE', '该任务要求扫码容器',
            {'task_id': ctx['task_id'], 'expected': expected})
    if _norm(expected) != ctx['hu_no']:
        raise InventoryError(
            'TASK_SCAN_HU_MISMATCH', '容器码不符',
            {'task_id': ctx['task_id'], 'expected': expected,
             'scanned': ctx['evidence'].get('hu_no')})


def _validate_expiry(svc: 'WorkExecutionService', ctx: Dict[str, Any]) -> None:
    if not ctx['check_expiry'] or _blank(ctx['batch_id']):
        return
    expiry = svc._scalar('batches', 'expiry_date', ctx['batch_id'])
    if _blank(expiry):
        return
    today = datetime.now().strftime('%Y-%m-%d')
    if str(expiry)[:10] < today:
        raise InventoryError(
            'TASK_BATCH_EXPIRED', '批次已过期',
            {'task_id': ctx['task_id'],
             'batch_no': svc._scalar('batches', 'batch_no', ctx['batch_id']),
             'expiry_date': str(expiry)[:10], 'today': today})


def _validate_equipment(svc: 'WorkExecutionService',
                        ctx: Dict[str, Any]) -> None:
    """验收设备码比对：equipment.equipment_no ↔ 扫码 equipment_code。"""
    equipment_id = ctx.get('equipment_id')
    if _blank(equipment_id):
        return
    expected = svc._scalar('equipment', 'equipment_no', equipment_id)
    if not ctx.get('equipment_code'):
        raise InventoryError(
            'TASK_SCAN_EVIDENCE_INCOMPLETE', '该任务要求扫码设备',
            {'task_id': ctx['task_id'], 'expected': expected})
    if _norm(expected) != ctx['equipment_code']:
        raise InventoryError(
            'TASK_SCAN_EQUIPMENT_MISMATCH', '设备不符',
            {'task_id': ctx['task_id'], 'expected': expected,
             'scanned': ctx['evidence'].get('equipment_code')})


#: 固定校验顺序（AC-M01~M05 依赖）：库位 → 物料 → 批次 → 序列号 → 容器 → 效期
SCAN_VALIDATORS = {
    'location': _validate_location,
    'item': _validate_item,
    'batch': _validate_batch,
    'serial': _validate_serial,
    'hu': _validate_hu,
    'expiry': _validate_expiry,
    'equipment': _validate_equipment,
}

#: 盘点无 warehouse_tasks：只校验库位/物料/批次（允许盘冻结/过期货）
COUNT_SCAN_ORDER = ('location', 'item', 'batch')
#: 验收：只校验设备码（结论落单据，无库存事实）
ACCEPTANCE_SCAN_ORDER = ('equipment',)
SCAN_ORDER = ('location', 'item', 'batch', 'serial', 'hu', 'expiry')


class ScanContext(NamedTuple):
    """扫码上下文：来源单据 → (事实装载器, 校验顺序, 必填证据键, 效期/冻结开关)。

    存在 warehouse_task 的移动类作业用 ``DEFAULT_SCAN_CONTEXT``；
    其余按 ``doc_ref_type`` 查 ``SCAN_CONTEXTS``，未登记即 fail-closed。
    """

    load: Optional[Any]
    order: tuple
    required: tuple
    check_expiry: bool
    check_stock: bool


def _count_scan_facts(svc: 'WorkExecutionService',
                      task: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """盘点扫码事实：库位 / 物料 / 批次（来自盘点行）。"""
    return svc._count_line_facts(task)


def _acceptance_scan_facts(svc: 'WorkExecutionService',
                           task: Dict[str, Any]
                           ) -> Optional[Dict[str, Any]]:
    """验收扫码事实：被验收设备（equipment_installations → equipment）。"""
    if (task.get('doc_ref_type') or '').strip() != 'equipment_installation':
        return None
    doc_id = task.get('doc_ref_id')
    if _blank(doc_id):
        return None
    try:
        rows = tenant_scoped_query(svc.ds, 
            'SELECT ei.equipment_id, ei.location_id, e.equipment_no '
            'FROM equipment_installations ei '
            'LEFT JOIN equipment e ON e.id = ei.equipment_id '
            'WHERE ei.id = ? LIMIT 1', [doc_id])
    except Exception as e:  # noqa: BLE001 - 老库缺表不阻断详情
        logger.warning('[work-exec] 验收设备事实读取失败: %s', e)
        return None
    if not rows:
        return None
    row = rows[0]
    return {
        'equipment_id': row.get('equipment_id'),
        'equipment_no': row.get('equipment_no'),
        'location_id': row.get('location_id'),
        'item_id': None, 'batch_id': None, 'hu_id': None,
        'org_location_id': None, 'stock_status': None,
    }


def _service_scan_facts(svc: 'WorkExecutionService',
                        task: Dict[str, Any]
                        ) -> Optional[Dict[str, Any]]:
    """服务作业扫码事实：工单工序无扫码校验项（工时/里程桌面补录）。

    仅接受 result_profile=service_result 的任务；其它 work_order_operation
    来源（VAS/生产）保持未登记语义，避免影子通过。
    """
    if (task.get('doc_ref_type') or '').strip() != 'work_order_operation':
        return None
    if _blank(task.get('doc_ref_id')):
        return None
    if (svc._load_profile(task.get('task_kind')).get('result_profile') or '') \
            != 'service_result':
        return None
    return {
        'equipment_id': None, 'item_id': None, 'batch_id': None,
        'hu_id': None, 'location_id': None, 'org_location_id': None,
        'stock_status': None,
    }


#: doc_ref_type -> 扫码上下文（S5：scan_targets 与 required 由此同一份生成）
SCAN_CONTEXTS = {
    'inventory_count_line': ScanContext(
        load=_count_scan_facts,
        order=COUNT_SCAN_ORDER,
        required=('location_code', 'item_code'),
        check_expiry=False,
        check_stock=False),
    'equipment_installation': ScanContext(
        load=_acceptance_scan_facts,
        order=ACCEPTANCE_SCAN_ORDER,
        required=('equipment_code',),
        check_expiry=False,
        check_stock=False),
    'work_order_operation': ScanContext(
        load=_service_scan_facts,
        order=(),
        required=(),
        check_expiry=False,
        check_stock=False),
}

#: 默认上下文：存在 warehouse_task 的移动类作业（效期/冻结硬阻断）
DEFAULT_SCAN_CONTEXT = ScanContext(
    load=None,
    order=SCAN_ORDER,
    required=('location_code', 'item_code'),
    check_expiry=True,
    check_stock=True)


class WorkExecutionService:
    """任务确认与冲销的领域服务。"""

    def __init__(self, data_source):
        self.ds = data_source
        self.posting = InventoryPostingService(data_source)

    # ------------------------------------------------------------------
    # 确认
    # ------------------------------------------------------------------
    def confirm_task(self, task_id: Any, payload: Optional[Dict[str, Any]] = None,
                     actor: Optional[str] = None) -> Dict[str, Any]:
        """确认一次作业执行（单事务）。"""
        payload = payload or {}
        # B4：开案取号必须在事务外（CaseService 拒绝事务内取号）
        case_no = None
        exception = payload.get('exception') or {}
        if str(exception.get('resolution') or '') == 'escalate_case' \
                and _blank(exception.get('case_id')):
            case_no = self._next_exception_case_no()
        summary = None
        try:
            with self.ds.transaction():
                summary = self._confirm_task(task_id, payload, actor,
                                             case_no=case_no)
        except sqlite3.IntegrityError as exc:
            # 并发重复确认：过账唯一键 uq_inv_tx_source_line 兜底（§4）。
            # 首个事务已提交则按幂等返回首次投影；否则原样抛出。
            token = str(payload.get('client_token') or '').strip()
            if token and self._event_posted(task_id, token):
                return self._summary(task_id, self._load_warehouse_task(task_id))
            if 'measurement_records' in str(exc):
                # 同测点同观测时间重复采集（uk_mr_obs），不静默覆盖原读数
                raise InventoryError(
                    'MEASUREMENT_DUPLICATE',
                    '同一测点同一观测时间已有读数，请确认是否重复提交',
                    {'task_id': task_id, 'constraint': 'uk_mr_obs'}) from exc
            raise
        except InventoryError as exc:
            # W7/W8：block 判定在事务回滚后补写 trace（事务内写会被回滚）
            self._trace_blocked_rule(exc)
            raise
        # B5：作业层事件广播（事务外，旁路投影，失败不阻断确认）
        self._publish_execution_events(
            task_id, summary, str(payload.get('client_token') or '').strip())
        return summary

    def _publish_execution_events(self, task_id: Any,
                                  summary: Dict[str, Any],
                                  event_key: str = '') -> None:
        """发布作业层 WS 事件：任务状态变更 + 异常创建。

        复用消息中心 `change_events → WebSocket` 流水线；事件是旁路投影，
        任何失败只记日志，不影响确认结果。
        """
        if not summary:
            return
        try:
            status = summary.get('task_status')
            previous = summary.get('previous_status')
            if status and status != previous:
                NotificationTaskBridge(self.ds).publish_task_event(
                    task_id, 'state_changed',
                    payload={'status': status,
                             'previous_status': previous,
                             'confirmed_qty': summary.get('confirmed_qty')},
                    changed_fields=['status'],
                    idempotency_key='work_execution:%s:%s:%s'
                    % (task_id, status, event_key))
            for exception_id in summary.get('exception_ids') or []:
                ChangeNotificationService(self.ds).publish_event(
                    ChangeEventRequest(
                        object_type='task_exception',
                        object_id=int(exception_id),
                        event_type='created',
                        force=True,
                        payload={'task_id': task_id,
                                 'exception_id': exception_id},
                        idempotency_key='task_exception:%s:created'
                        % exception_id))
        except Exception:  # noqa: BLE001 - 事件旁路，不得阻断确认
            logger.warning('作业层事件广播失败 task=%s', task_id,
                           exc_info=True)

    def _confirm_task(self, task_id: Any,
                      payload: Optional[Dict[str, Any]],
                      actor: Optional[str],
                      case_no: Optional[str] = None) -> Dict[str, Any]:
        payload = payload or {}
        client_token = str(payload.get('client_token') or '').strip()
        if not client_token:
            raise InventoryError('TASK_TOKEN_REQUIRED', '确认缺少 client_token')
        lines = payload.get('lines') or []
        # RF：序列号扫在 scan_evidence 中，单行确认时并入对应行的 serial_nos。
        self._attach_scan_serials(payload, lines)

        task = self._load_task(task_id)
        profile = self._load_profile(task.get('task_kind'))
        wt = self._load_warehouse_task(task_id)

        # S8：结果型 profile（验收/服务）结果落在业务单据或结果行，允许零行
        if not lines and (profile.get('result_profile') or 'none') \
                not in RESULT_ONLY_PROFILES:
            raise InventoryError('TASK_LINE_REQUIRED', '确认至少需要一行')

        if profile.get('is_warehouse_task_required') and wt is None:
            raise InventoryError(
                'TASK_WT_REQUIRED', '该作业类型必须存在 warehouse_task',
                {'task_id': task_id, 'task_kind': task.get('task_kind')})
        # EX-13：非移动类不得存在 warehouse_task（物理事实只属于移动类）
        if wt is not None and not profile.get('is_warehouse_task_required'):
            raise InventoryError(
                'TASK_WT_NOT_ALLOWED', '该作业类型不允许 warehouse_task',
                {'task_id': task_id, 'task_kind': task.get('task_kind')})
        # EX-23：WT 派工区必须与源/目标库位同仓
        if wt is not None:
            self._assert_work_area_warehouse(wt, task_id)

        # D2：wo_pair + operation_qty（生产工序）必须经 ProductionReportingService
        if (profile.get('transaction_profile') or '') == 'wo_pair' \
                and (profile.get('result_profile') or '') == 'operation_qty':
            raise InventoryError(
                'TASK_USE_PRODUCTION_REPORTING',
                '生产工序任务请使用生产报工服务（D2），不走通用确认',
                {'task_id': task_id, 'task_kind': task.get('task_kind')})

        # 1. 幂等：同一事件键已有分录 -> 返回首次结果的投影
        if self._event_posted(task_id, client_token):
            return self._summary(task_id, wt)

        # S14：离线回放复核（仅当请求携带 client_created_at）
        self._assert_offline_replay(task, profile, payload, actor)

        # M6：作业层开关（全局 + 按仓；重放路径不受影响）
        self._assert_feature_enabled(task, wt)

        if task.get('status') not in CONFIRMABLE_STATUSES:
            raise InventoryError(
                'TASK_STATUS_INVALID', '任务 %s 处于 %s，不可确认'
                % (task_id, task.get('status')),
                {'task_id': task_id, 'status': task.get('status')})

        # S15：照片/签名证据门禁（结果落点分发前统一校验）
        self._assert_evidence(task_id, profile, payload)

        # 2. 数量校验：Σ(已确认 + 本次) ≤ 计划量
        batch_qty = self._lines_qty(lines)
        planned = float(wt['qty']) if wt is not None else None
        confirmed = self._confirmed_qty(task_id)
        if planned is not None and confirmed + batch_qty > planned + 1e-9:
            raise InventoryError(
                'TASK_QTY_EXCEEDED', '确认数量超过计划量',
                {'planned': planned, 'confirmed': confirmed,
                 'batch': batch_qty})

        # 3. 序列号校验（A8：数量 + 主档存在/状态/当前位置，移动后写台账）
        serial_moves = self._assert_serials(wt, lines)

        # 4. 过账 / 结果落点（移动类走成对分录，其余按 result_profile 分发）
        prior_status = task.get('status')
        result_profile = profile.get('result_profile') or 'none'
        plan = PROFILE_POSTING.get(profile.get('transaction_profile') or 'none')
        txn_ids: List[Any] = []
        if plan and wt is not None:
            # W7/W8：库位级混装 / 容量守卫（默认 off：零业务查询、零留痕）
            self._guard_location_rules(task, wt, batch_qty)
            txn_ids = self._post_move_pair(task, wt, lines, client_token, actor)
            self._write_serial_moves(wt, serial_moves, task, actor,
                                     event_key=client_token)
        else:
            handler = RESULT_LANDING.get(result_profile)
            if handler:
                txn_ids = getattr(self, handler)(
                    task, task_id, payload, lines, client_token, actor)

        # 5. HU 事件（整容器跨库位移动；部分拆并 P1）
        if wt is not None and wt.get('hu_id') and wt.get('from_location_id') != \
                wt.get('to_location_id'):
            self._move_hu(wt, task_id, actor)

        # 6. 回写任务状态（先落状态，预留关闭判定才能看到 done）
        confirmed = self._confirmed_qty(task_id)
        status = self._next_status(confirmed, planned)
        self._set_task_status(task_id, status, actor)

        # 7. 异常落账（不写账，只写异常与状态映射）
        exception_ids: List[Any] = []
        exception = payload.get('exception')
        if exception:
            exception_ids.append(self._write_exception(
                task_id, task, exception, planned, confirmed, actor,
                case_no=case_no))
            status = self._apply_resolution(task_id, task, exception, status,
                                            actor)

        # 8. 无事务的确认必须留结果行（§0-4「事务或结果行」）
        if not txn_ids:
            self._write_confirm_event(task_id, prior_status, status,
                                      client_token, result_profile, payload,
                                      actor)

        # 9. 预留投影重算（含余量关闭）
        self._refresh_reservation(wt, actor)

        return {
            'task_status': status,
            'previous_status': prior_status,
            'confirmed_qty': confirmed,
            'remaining_qty': (None if planned is None
                              else max(planned - confirmed, 0.0)),
            'transaction_ids': txn_ids,
            'exception_ids': exception_ids,
            'reversal_ids': [],
        }

    # ------------------------------------------------------------------
    # 冲销
    # ------------------------------------------------------------------
    def reverse_task(self, task_id: Any,
                     payload: Optional[Dict[str, Any]] = None,
                     actor: Optional[str] = None) -> Dict[str, Any]:
        """冲销任务已确认事务；任务状态不回退（§14.5）。"""
        with self.ds.transaction():
            return self._reverse_task(task_id, payload, actor)

    def _reverse_task(self, task_id: Any,
                      payload: Optional[Dict[str, Any]],
                      actor: Optional[str]) -> Dict[str, Any]:
        payload = payload or {}
        task = self._load_task(task_id)
        wt = self._load_warehouse_task(task_id)
        self._assert_feature_enabled(task, wt)

        events = [row['source_event_key'] for row in tenant_scoped_query(self.ds, 
            'SELECT DISTINCT source_event_key FROM inventory_transactions '
            'WHERE source_doc_type = ? AND source_doc_id = ? '
            'AND reversal_of_transaction_id IS NULL',
            [EXEC_DOC_TYPE, task_id])]
        wanted = payload.get('event_keys')
        if wanted:
            events = [e for e in events if e in set(wanted)]
        if not events:
            raise InventoryError('TASK_REVERSAL_EMPTY', '任务没有可冲销的确认事务',
                                 {'task_id': task_id})

        created: List[Any] = []
        existing: List[Any] = []
        for index, event_key in enumerate(events):
            result = self.posting.reverse_by_source(
                event_key,
                {'source_doc_type': EXEC_DOC_TYPE,
                 'source_doc_id': task_id,
                 'source_event_key': '%s%s%s' % (TOKEN_PREFIX_REVERSAL,
                                                 event_key, '' if index == 0
                                                 else ':%s' % index),
                 'transaction_date': payload.get('transaction_date'),
                 'created_by': actor,
                 'remark': payload.get('reason')})
            created.extend(result.get('transactions') or [])
            existing.extend(result.get('existing') or [])
        if not created and existing:
            raise InventoryError('TASK_REVERSAL_DUPLICATE',
                                 '该任务的确认事务已被冲销',
                                 {'task_id': task_id, 'existing': existing})

        # HU 事件反向（配对校验：一原事件仅一条冲销）
        hu_reversed = self._reverse_hu_events(task_id)
        # 序列台账反向：主档位置回退 + adjust 反向事件（不删原记录）
        serial_reversed = self._reverse_serial_moves(task_id)

        # 重算预留投影；任务状态保持（done 无出边）
        self._refresh_reservation(wt, actor)
        return {
            'task_status': task.get('status'),
            'confirmed_qty': self._confirmed_qty(task_id),
            'reversal_ids': [txn['id'] for txn in created],
            'existing_reversal_ids': [txn['id'] for txn in existing
                                      if isinstance(txn, dict) and 'id' in txn],
            'hu_reversed': hu_reversed,
            'serial_reversed': serial_reversed,
        }

    # ------------------------------------------------------------------
    # 读数冲销（SOT-E33）
    # ------------------------------------------------------------------
    #: 冲销反向行从原行复制的列（列存在才写，兼容精简测试库）
    REVERSAL_COPY_COLUMNS = (
        'subject_type', 'subject_id', 'measuring_point_id',
        'characteristic_id', 'process_instruction_id', 'spec_min_value',
        'spec_max_value', 'value_num', 'value_text', 'uom_id', 'source',
        'is_rollover', 'logical_value', 'entered_by', 'note', 'tenant_id')

    def reverse_measurement(self, task_id: Any, record_id: Any,
                            payload: Optional[Dict[str, Any]] = None,
                            actor: Optional[str] = None) -> Dict[str, Any]:
        """冲销单条采集读数：反向行是权威，`is_reversed` 只是投影。

        · 0 库存事务、不改数量与快照列；
        · 幂等：已冲销（`is_reversed=1` 或已有反向行）→ 409；
        · 跨任务冲销 → 409。
        """
        with self.ds.transaction():
            return self._reverse_measurement(task_id, record_id, payload or {},
                                             actor)

    def _reverse_measurement(self, task_id: Any, record_id: Any,
                             payload: Dict[str, Any],
                             actor: Optional[str]) -> Dict[str, Any]:
        task = self._load_task(task_id)
        if not self._table_exists('measurement_records'):
            raise InventoryError('TASK_MEASUREMENT_TABLE_MISSING',
                                 'measurement_records 表不存在',
                                 {'task_id': task_id})
        rows = tenant_scoped_query(self.ds, 
            'SELECT * FROM measurement_records WHERE id = ?', [record_id])
        if not rows:
            raise InventoryError('MEASUREMENT_NOT_FOUND', '读数不存在',
                                 {'task_id': task_id, 'record_id': record_id})
        original = rows[0]
        source_ref = str(original.get('source_ref') or '')
        if source_ref not in self._task_measurement_refs(task):
            raise InventoryError(
                'MEASUREMENT_TASK_MISMATCH', '读数不属于该任务',
                {'task_id': task_id, 'record_id': record_id,
                 'source_ref': source_ref})
        if int(original.get('is_reversed') or 0) == 1 or tenant_scoped_query(self.ds, 
                'SELECT 1 FROM measurement_records WHERE reversal_of_id = ? '
                'LIMIT 1', [record_id]):
            raise InventoryError(
                'MEASUREMENT_ALREADY_REVERSED', '该读数已冲销',
                {'task_id': task_id, 'record_id': record_id})
        reversal_id = self.ds.insert(
            'measurement_records', self._reversal_row(original, record_id))
        self.ds.update('measurement_records', record_id, {'is_reversed': 1})
        self._write_measurement_reversal_event(
            task_id, source_ref, record_id, reversal_id,
            payload.get('reason'), actor)
        return {'task_id': task_id, 'record_id': record_id,
                'reversal_id': reversal_id,
                'inventory_transaction_ids': []}

    def _reversal_row(self, original: Dict[str, Any],
                      record_id: Any) -> Dict[str, Any]:
        row: Dict[str, Any] = {
            'observed_at': _now_us(), 'is_reversed': 0,
            'reversal_of_id': record_id}
        for column in self.REVERSAL_COPY_COLUMNS:
            if self._column_exists('measurement_records', column):
                row[column] = original.get(column)
        return row

    def _task_measurement_refs(self, task: Dict[str, Any]) -> set:
        """任务可冲销的读数来源集合（工序来源串），跨任务冲销据此拒绝。"""
        refs = {'work_order_operation:%s' % op
                for op in (operation_ids_for_row(task) or [])}
        if (task.get('doc_ref_type') or '') == 'work_order_operation' \
                and not _blank(task.get('doc_ref_id')):
            refs.add('work_order_operation:%s' % task.get('doc_ref_id'))
        return refs

    def _write_measurement_reversal_event(self, task_id: Any, source_ref: str,
                                          record_id: Any, reversal_id: Any,
                                          reason: Any,
                                          actor: Optional[str]) -> None:
        if not self._table_exists('task_events'):
            return
        record_task_event(
            self.ds, task_id=task_id, event_type='measurement_reversed',
            actor=actor or '',
            payload={'record_id': record_id, 'reversal_id': reversal_id,
                     'reason': reason},
            doc_ref=source_ref, occurred_at=MetaRepository.now())

    # ------------------------------------------------------------------
    # 读取
    # ------------------------------------------------------------------
    def _load_task(self, task_id: Any) -> Dict[str, Any]:
        rows = tenant_scoped_query(self.ds, 'SELECT * FROM tasks WHERE id = ?', [task_id])
        if not rows:
            raise InventoryError('TASK_NOT_FOUND', '任务不存在',
                                 {'task_id': task_id})
        return rows[0]

    #: 入口层只读投影（SOT-E32：API 不复制分流/配置判定逻辑）
    def load_task(self, task_id: Any) -> Dict[str, Any]:
        return self._load_task(task_id)

    def profile_for(self, task_kind: Any) -> Dict[str, Any]:
        return self._load_profile(task_kind)

    def confirmed_qty(self, task_id: Any) -> float:
        """入口层只读投影：任务实际确认量（权威口径见 `_confirmed_qty`）。"""
        return self._confirmed_qty(task_id)

    def _assert_feature_enabled(self, task: Dict[str, Any],
                                wt: Optional[Dict[str, Any]] = None) -> None:
        """M6：作业层门禁——全局关闭优先，其次按仓（org）启用。

        非作业类（`task_kind` 为空）不受影响。全局开关关闭时一律拒绝；
        全局开启时按控制参数 `wms_work_execution_enabled` 的 org 维度判定，
        该参数未注册（旧库 / 未配置）时沿用全局开关，保持既有行为。
        仓归属由 `warehouse_task` 的源/目标库位派生（库位带 org_id）；
        无物理库位（非移动类）无法判仓，按全局开关放行。
        """
        if _blank(task.get('task_kind')):
            return
        if not is_enabled(FEATURE_FLAG):
            raise InventoryError(
                'TASK_FEATURE_DISABLED', '作业层未启用，不能执行作业类任务',
                {'task_id': task.get('id'), 'task_kind': task.get('task_kind')})
        org_id = self._task_org_id(wt)
        if org_id is not None and not self._org_feature_enabled(org_id):
            raise InventoryError(
                'TASK_ORG_FEATURE_DISABLED', '该仓未启用作业层，不能执行作业类任务',
                {'task_id': task.get('id'), 'task_kind': task.get('task_kind'),
                 'org_id': org_id})

    def _task_org_id(self, wt: Optional[Dict[str, Any]]) -> Optional[Any]:
        """由物理事实的源/目标库位派生组织（库位无物理行时返回 None）。"""
        if not wt or not self._table_exists('locations'):
            return None
        for key in ('from_location_id', 'to_location_id'):
            location_id = wt.get(key)
            if _blank(location_id):
                continue
            rows = tenant_scoped_query(self.ds, 
                'SELECT org_id FROM locations WHERE id = ?', [location_id])
            if rows and not _blank(rows[0].get('org_id')):
                return rows[0].get('org_id')
        return None

    def _org_feature_enabled(self, org_id: Any) -> bool:
        """按 org 解析作业层开关；参数定义缺失时视为开启（兼容旧库）。"""
        from meta.services.control_parameter_service import (
            ControlParameterResolver)
        enabled = ControlParameterResolver(self.ds).resolve(
            ORG_FEATURE_PARAM, {'org_id': org_id})
        return enabled is not False

    def _load_warehouse_task(self, task_id: Any) -> Optional[Dict[str, Any]]:
        if not self._table_exists('warehouse_tasks'):
            return None
        rows = tenant_scoped_query(self.ds, 
            'SELECT * FROM warehouse_tasks WHERE task_id = ?', [task_id])
        return rows[0] if rows else None

    def _load_profile(self, kind: Any) -> Dict[str, Any]:
        """读配置对象；缺表 / 缺行时按「非作业类」降级，避免配置缺失阻断执行。"""
        if _blank(kind) or not self._table_exists('task_kind_profiles'):
            return {'is_warehouse_task_required': 0,
                    'transaction_profile': 'none'}
        rows = tenant_scoped_query(self.ds, 
            'SELECT * FROM task_kind_profiles WHERE tenant_id = ? AND kind = ?',
            [current_tenant_id(), kind])
        if not rows:
            raise InventoryError('TASK_KIND_UNKNOWN', '未注册的作业类型',
                                 {'task_kind': kind})
        profile = rows[0]
        if not profile.get('is_enabled'):
            raise InventoryError('TASK_KIND_DISABLED', '作业类型已停用',
                                 {'task_kind': kind})
        return profile

    def assert_doc_ref_allowed(self, task_kind: Any,
                               doc_ref_type: Any = None) -> bool:
        """建任务时校验来源单据类型（FR-004 / FR-008）。

        实现委托 L0 ``meta.core.task_kind_profile``；口径与回滚开关
        （``EXECUTION_KERNEL_V2``）保持一致，异常仍以 ``InventoryError`` 暴露。
        """
        try:
            return _assert_doc_ref_allowed(self.ds, task_kind, doc_ref_type)
        except TaskKindProfileError as error:
            raise InventoryError(error.code, error.message, error.details) \
                from error

    def _event_posted(self, task_id: Any, client_token: str) -> bool:
        rows = tenant_scoped_query(self.ds, 
            'SELECT 1 FROM inventory_transactions WHERE source_doc_type = ? '
            'AND source_doc_id = ? AND source_event_key = ? LIMIT 1',
            [EXEC_DOC_TYPE, task_id, client_token])
        if rows:
            return True
        # 非移动类不产事务：确认结果行即幂等锚（§0-4）
        if self._table_exists('task_events'):
            rows = tenant_scoped_query(self.ds, 
                "SELECT 1 FROM task_events WHERE task_id = ? "
                "AND event_type = 'confirm' AND doc_ref = ? LIMIT 1",
                [task_id, client_token])
            return bool(rows)
        return False

    def _assert_offline_replay(self, task: Dict[str, Any],
                               profile: Dict[str, Any],
                               payload: Dict[str, Any],
                               actor: Optional[str]) -> None:
        """S14：离线回放前置复核（请求携带 client_created_at 即视为离线回放）。

        顺序：许可 → 本人 → 任务状态 → 时钟偏差 → 时效。全部在业务分支之前，
        拒绝时服务端状态不改；幂等命中已在调用前返回，不受本复核影响。
        """
        raw_created_at = payload.get('client_created_at')
        if _blank(raw_created_at):
            return
        task_id = task.get('id')
        if int(profile.get('is_offline_allowed') or 0) != 1:
            raise InventoryError(
                'TASK_OFFLINE_NOT_ALLOWED', '该作业类型不允许离线确认',
                {'task_id': task_id, 'task_kind': task.get('task_kind')})
        assignee = str(task.get('executor_assignee') or '').strip()
        if not assignee or assignee != str(actor or '').strip():
            raise InventoryError(
                'TASK_OFFLINE_NOT_OWNER', '离线确认须由任务执行人本人提交',
                {'task_id': task_id, 'assignee': assignee, 'actor': actor})
        status = str(task.get('status') or '')
        if status not in OFFLINE_CONFIRM_STATUSES:
            raise InventoryError(
                'TASK_OFFLINE_STATUS_INVALID', '任务当前状态不允许离线确认',
                {'task_id': task_id, 'status': status})
        try:
            client_created_at = _parse_client_time(raw_created_at)
        except (TypeError, ValueError):
            raise InventoryError(
                'TASK_OFFLINE_CLOCK_SKEW', '离线时间格式非法',
                {'task_id': task_id, 'client_created_at': raw_created_at})
        now = datetime.now()
        if client_created_at - now > timedelta(
                seconds=OFFLINE_CLOCK_SKEW_SECONDS):
            raise InventoryError(
                'TASK_OFFLINE_CLOCK_SKEW', '客户端时间超前，请校准设备时钟',
                {'task_id': task_id, 'client_created_at': raw_created_at})
        ttl_minutes = int(profile.get('offline_ttl_minutes') or 0)
        if ttl_minutes <= 0 or now - client_created_at > timedelta(
                minutes=ttl_minutes):
            raise InventoryError(
                'TASK_OFFLINE_EXPIRED', '离线结果已超过允许的离线时效',
                {'task_id': task_id, 'client_created_at': raw_created_at,
                 'offline_ttl_minutes': ttl_minutes})

    def _confirmed_qty(self, task_id: Any) -> float:
        """任务实际量 = 执行锚下「未被冲销的出账腿」合计（SOT-E13）。"""
        if not self._table_exists('inventory_transactions'):
            return 0.0
        rows = tenant_scoped_query(self.ds, 
            'SELECT COALESCE(SUM(qty), 0) AS qty FROM inventory_transactions '
            'WHERE source_doc_type = ? AND source_doc_id = ? '
            "AND direction = 'out' AND reversal_of_transaction_id IS NULL "
            'AND id NOT IN (SELECT reversal_of_transaction_id '
            'FROM inventory_transactions '
            'WHERE reversal_of_transaction_id IS NOT NULL)',
            [EXEC_DOC_TYPE, task_id])
        return round(float(rows[0]['qty'] or 0), 6) if rows else 0.0

    # ------------------------------------------------------------------
    # 过账
    # ------------------------------------------------------------------
    # ------------------------------------------------------------------
    # W7/W8：库位级混装 / 容量守卫（默认 off；off 零业务查询、零留痕）
    # ------------------------------------------------------------------
    def _guard_location_rules(self, task: Dict[str, Any], wt: Dict[str, Any],
                              batch_qty: float) -> None:
        """入库类作业的目标库位守卫；非入库类直接跳过（拣货出库不参与）。

        档位先一次读完：四档全 off 时零业务查询（与逐守卫短路等价）。
        非 off 时装配**一份** ``_location_context`` 供四个守卫共用，避免各
        自写 SQL 造成重量/体积/数量口径漂移。
        """
        if str(task.get('task_kind') or '') not in LOCATION_GUARD_KINDS:
            return
        location_id = wt.get('to_location_id')
        if _blank(location_id):
            return
        mixing_mode = self._rule_mode(
            PARAM_WMS_LOCATION_MIXING_MODE, location_id)
        dg_mode = self._rule_mode(PARAM_WMS_DG_SEGREGATION_MODE, location_id)
        storage_mode = self._rule_mode(
            PARAM_WMS_STORAGE_CONDITION_MODE, location_id)
        capacity_mode = self._rule_mode(
            PARAM_WMS_LOCATION_CAPACITY_MODE, location_id)
        if 'off' == mixing_mode == dg_mode == storage_mode == capacity_mode:
            return
        context = self._location_context(
            location_id,
            need_flags=mixing_mode != 'off',
            need_contents=mixing_mode != 'off' or dg_mode != 'off',
            need_storage_condition=storage_mode != 'off',
            need_limits=capacity_mode != 'off',
            need_occupancy=capacity_mode != 'off')
        self._check_location_mixing(
            task, wt, location_id, mode=mixing_mode, context=context)
        self._check_dg_segregation(
            task, wt, location_id, mode=dg_mode, context=context)
        self._check_storage_condition(
            task, wt, location_id, mode=storage_mode, context=context)
        item_volume, volume_missing = self._item_volume(wt.get('item_id'))
        self._check_capacity(
            location_id,
            add_hu_count=0 if _blank(wt.get('hu_id')) else 1,
            add_qty=batch_qty, add_weight=self._hu_weight(wt.get('hu_id')),
            uom_id=wt.get('uom_id'),
            add_volume=item_volume * float(batch_qty or 0),
            volume_missing=volume_missing,
            allow_override=self._capacity_override_allowed(task, location_id),
            mode=capacity_mode, context=context)

    def _location_context(self, location_id: Any, *, need_flags: bool = False,
                          need_contents: bool = False,
                          need_storage_condition: bool = False,
                          need_limits: bool = False,
                          need_occupancy: bool = False) -> Dict[str, Any]:
        """库位守卫的**唯一读取点**：一次装配只读快照，按需取键。

        只读快照，不缓存跨事务、不落占用表；四个守卫拿同一份数据。
        """
        context: Dict[str, Any] = {}
        if need_flags:
            context['flags'] = self._location_mixing_flags(location_id)
        if need_contents:
            context['contents'] = self._location_contents(location_id)
        if need_storage_condition:
            context['storage_condition_id'] = \
                self._location_storage_condition(location_id)
        if need_limits:
            context['limits'] = self._location_limits(location_id)
        if need_occupancy:
            context['occupancy'] = self._location_occupancy(location_id)
        return context

    def _location_contents(self, location_id: Any) -> List[Dict[str, Any]]:
        """库位现有库存的维度快照（读时派生，SOT-36）。

        行含 ``item_id/batch_id/org_id/stock_status``，并尽量附带
        ``segregation_group``（``dangerous_goods``）与 ``storage_condition_id``
        （``items``）；缺表 / 缺列时该键为 None，不报错。
        """
        if not self._table_exists('inventory_balances'):
            return []
        columns = ['b.item_id', 'b.batch_id', 'b.org_id', 'b.stock_status']
        joins = ''
        if self._table_exists('dangerous_goods'):
            columns.append('dg.segregation_group AS segregation_group')
            joins += ' LEFT JOIN dangerous_goods dg ON dg.item_id = b.item_id'
        if self._table_exists('items') \
                and self._column_exists('items', 'storage_condition_id'):
            columns.append('i.storage_condition_id AS storage_condition_id')
            joins += ' LEFT JOIN items i ON i.id = b.item_id'
        rows = tenant_scoped_query(self.ds, 
            'SELECT %s FROM inventory_balances b%s '
            'WHERE b.location_id = ? AND b.qty_on_hand <> 0'
            % (', '.join(columns), joins), [location_id])
        contents: List[Dict[str, Any]] = []
        for row in rows:
            content = dict(row)
            # NULL 视为 unrestricted：历史行未写 stock_status 时不得误判混装
            content['stock_status'] = \
                content.get('stock_status') or 'unrestricted'
            group = content.get('segregation_group')
            content['segregation_group'] = (
                None if _blank(group) else str(group).strip())
            contents.append(content)
        return contents

    def _rule_mode(self, code: str, location_id: Any) -> str:
        """读 off/warn/block；非 off 时再按库位组织解析一次（SOT-E33）。

        归一与非法值口径统一走 ``rule_mode.read_mode``。
        """
        mode = read_mode(self.ds, code)
        if mode == 'off':
            return mode
        org_id = self._resolve_org(location_id)
        if not _blank(org_id):
            mode = read_mode(self.ds, code, dims={'org_id': org_id})
        return mode

    def _mixing_trace_enabled(self) -> bool:
        return bool(read_parameter(
            self.ds, PARAM_WMS_MIXING_TRACE_ENABLED,
            typed_default(PARAM_WMS_MIXING_TRACE_ENABLED)))

    def _check_location_mixing(self, task: Dict[str, Any],
                               wt: Dict[str, Any], location_id: Any,
                               *, mode: Optional[str] = None,
                               context: Optional[Dict[str, Any]] = None) -> None:
        """W7：库位级混装（allow_mixed_*）冲突留痕 / 拦截。

        维度取 ``MIXING_DIMENSIONS``（SOT-25 共用词表）∪
        ``LOCATION_MIXING_DIMENSIONS``（``stock_status``）；与库位现有库存
        逐维比较，缺失值按 ``container_compatibility`` 的不可比较语义处理。
        """
        if mode is None:
            mode = self._rule_mode(PARAM_WMS_LOCATION_MIXING_MODE, location_id)
        if mode == 'off':
            return
        flags = context.get('flags') if context is not None else None
        if flags is None:
            flags = self._location_mixing_flags(location_id)
        if not flags:
            return
        candidate = {
            'item_id': wt.get('item_id'),
            'batch_id': wt.get('batch_id'),
            'org_id': (self._resolve_org(wt.get('from_location_id'))
                       or self._resolve_org(location_id)),
            'stock_status': wt.get('stock_status') or 'unrestricted',
        }
        rows = context.get('contents') if context is not None else None
        if rows is None:
            rows = self._location_contents(location_id)
        conflicts: List[str] = []
        for dimension, flag in LOCATION_MIXING_FLAGS:
            if flags.get(flag):
                continue  # 该维度允许混装
            for row in rows:
                if container_compatibility(row, candidate, [dimension]):
                    conflicts.append(dimension)
                    break
        if not conflicts:
            return
        payload = {'task_id': task.get('id'), 'location_id': location_id,
                   'conflict_dimensions': conflicts}
        self._raise_or_trace(
            code=LOC_MIX_FORBIDDEN, mode=mode, object_type='location',
            object_id=location_id, payload=payload,
            parameter_code=PARAM_WMS_LOCATION_MIXING_MODE,
            trace_inputs=payload, gated_by_mixing_trace=True)

    def _location_mixing_flags(self, location_id: Any) -> Dict[str, Any]:
        """目标库位的 allow_mixed_* 标志；无库位分类 / 缺表时不做校验。"""
        if not self._table_exists('location_classes') \
                or not self._column_exists('locations', 'location_class_id'):
            return {}
        columns = ['lc.allow_mixed_item', 'lc.allow_mixed_batch',
                   'lc.allow_mixed_org']
        if self._column_exists('location_classes', 'allow_mixed_status'):
            columns.append('lc.allow_mixed_status')
        rows = tenant_scoped_query(self.ds, 
            'SELECT %s FROM locations l '
            'JOIN location_classes lc ON lc.id = l.location_class_id '
            'WHERE l.id = ?' % ', '.join(columns), [location_id])
        return rows[0] if rows else {}

    def _check_dg_segregation(self, task: Dict[str, Any], wt: Dict[str, Any],
                              location_id: Any, *,
                              mode: Optional[str] = None,
                              context: Optional[Dict[str, Any]] = None) -> None:
        """W10：危险品隔离组校验（MD-37）。

        候选隔离组来自物料 ``dangerous_goods``（派生维度，读时不落任务 / HU，
        SOT-36）；与库位现有库存的隔离组逐组比较，``container_compatibility``
        的 equal 语义即「不等即冲突」。物料未登记危险品时不做判定。
        """
        if mode is None:
            mode = self._rule_mode(PARAM_WMS_DG_SEGREGATION_MODE, location_id)
        if mode == 'off':
            return
        candidate = self._item_segregation_group(wt.get('item_id'))
        if _blank(candidate):
            return
        if context is not None and 'contents' in context:
            groups = sorted({
                row.get('segregation_group')
                for row in context['contents']
                if not _blank(row.get('segregation_group'))})
        else:
            if not self._table_exists('dangerous_goods') \
                    or not self._table_exists('inventory_balances'):
                return
            rows = tenant_scoped_query(self.ds, 
                'SELECT DISTINCT dg.segregation_group AS g '
                'FROM inventory_balances b '
                'JOIN dangerous_goods dg ON dg.item_id = b.item_id '
                'WHERE b.location_id = ? AND b.qty_on_hand <> 0 '
                'AND dg.segregation_group IS NOT NULL '
                "AND TRIM(dg.segregation_group) <> ''", [location_id])
            groups = [row.get('g') for row in rows]
        for existing in groups:
            if not container_compatibility(
                    {'segregation_group': existing},
                    {'segregation_group': candidate},
                    [DG_SEGREGATION_DIMENSION]):
                continue
            payload = {
                'task_id': task.get('id'), 'location_id': location_id,
                'conflict_dimensions': [DG_SEGREGATION_DIMENSION],
                'existing_group': existing, 'candidate_group': candidate,
            }
            self._raise_or_trace(
                code=LOC_DG_SEGREGATION_VIOLATION, mode=mode,
                object_type='location', object_id=location_id, payload=payload,
                parameter_code=PARAM_WMS_DG_SEGREGATION_MODE,
                trace_inputs=payload)
            return

    def _check_storage_condition(self, task: Dict[str, Any],
                                 wt: Dict[str, Any], location_id: Any, *,
                                 mode: Optional[str] = None,
                                 context: Optional[Dict[str, Any]] = None
                                 ) -> None:
        """W10：温区一致性校验（MD-38）。

        权威在物料侧 ``items.storage_condition_id``；目标库位取其分类
        ``location_classes.storage_condition_id``。任一为空不判定。
        判定仍按 ID 相等（v1 明确的近似）；轨迹同时记录两侧
        ``temp_min/temp_max``，便于事后识别「ID 不同但区间等价」的误报。
        """
        if mode is None:
            mode = self._rule_mode(PARAM_WMS_STORAGE_CONDITION_MODE,
                                   location_id)
        if mode == 'off':
            return
        item_sc = self._item_storage_condition(wt.get('item_id'))
        if context is not None and 'storage_condition_id' in context:
            location_sc = context['storage_condition_id']
        else:
            location_sc = self._location_storage_condition(location_id)
        if _blank(item_sc) or _blank(location_sc):
            return
        if str(item_sc) == str(location_sc):
            return
        payload = {
            'task_id': task.get('id'), 'location_id': location_id,
            'item_id': wt.get('item_id'),
            'item_storage_condition_id': item_sc,
            'location_storage_condition_id': location_sc,
        }
        trace_inputs = {
            'item_storage_condition_id': item_sc,
            'location_storage_condition_id': location_sc,
        }
        trace_inputs.update(
            self._storage_condition_ranges(item_sc, location_sc))
        self._raise_or_trace(
            code=LOC_STORAGE_CONDITION_MISMATCH, mode=mode,
            object_type='location', object_id=location_id, payload=payload,
            parameter_code=PARAM_WMS_STORAGE_CONDITION_MODE,
            trace_inputs=trace_inputs)

    def _storage_condition_ranges(self, item_sc: Any,
                                  location_sc: Any) -> Dict[str, Any]:
        """温区区间（可选写入轨迹）；判定不消费，仅作解释依据。

        区间缺失时不写键，保持既有轨迹精简（兼容历史断言）。
        """
        result: Dict[str, Any] = {}
        if not self._table_exists('storage_conditions'):
            return result
        for prefix, sc_id in (('item', item_sc), ('location', location_sc)):
            if _blank(sc_id):
                continue
            rows = tenant_scoped_query(self.ds, 
                'SELECT temp_min, temp_max FROM storage_conditions '
                'WHERE id = ?', [sc_id])
            if not rows:
                continue
            for name in ('temp_min', 'temp_max'):
                if rows[0].get(name) is not None:
                    result['%s_%s' % (prefix, name)] = rows[0][name]
        return result

    def _item_segregation_group(self, item_id: Any) -> Optional[str]:
        """物料的危险品隔离组；未登记 / 空值返回 None。"""
        if _blank(item_id) or not self._table_exists('dangerous_goods'):
            return None
        rows = tenant_scoped_query(self.ds, 
            'SELECT segregation_group FROM dangerous_goods WHERE item_id = ?',
            [item_id])
        if not rows:
            return None
        group = rows[0].get('segregation_group')
        return None if _blank(group) else str(group).strip()

    def _item_storage_condition(self, item_id: Any) -> Any:
        """物料要求的存储条件 id；缺表 / 缺列 / 空值返回 None。"""
        if _blank(item_id) or not self._table_exists('items') \
                or not self._column_exists('items', 'storage_condition_id'):
            return None
        rows = tenant_scoped_query(self.ds, 
            'SELECT storage_condition_id FROM items WHERE id = ?', [item_id])
        return rows[0].get('storage_condition_id') if rows else None

    def _location_storage_condition(self, location_id: Any) -> Any:
        """库位分类声明的存储条件 id；无分类 / 缺列返回 None。"""
        if _blank(location_id) \
                or not self._table_exists('location_classes') \
                or not self._column_exists('locations', 'location_class_id') \
                or not self._column_exists(
                    'location_classes', 'storage_condition_id'):
            return None
        rows = tenant_scoped_query(self.ds, 
            'SELECT lc.storage_condition_id FROM locations l '
            'JOIN location_classes lc ON lc.id = l.location_class_id '
            'WHERE l.id = ?', [location_id])
        return rows[0].get('storage_condition_id') if rows else None

    def _check_capacity(self, location_id: Any, *, add_hu_count: int = 0,
                        add_qty: float = 0.0, add_weight: float = 0.0,
                        uom_id: Any = None, add_volume: float = 0.0,
                        volume_missing: bool = False,
                        allow_override: bool = False,
                        mode: Optional[str] = None,
                        context: Optional[Dict[str, Any]] = None) -> None:
        """W8/W8.1：库位容量校验（上限取 location_class.max_* / usable_volume）。

        占用按 SOT-27 / SOT-35 读时派生：HU 数 / 重量取 ``handling_units``
        （仅根容器计数），数量取 ``inventory_balances.qty_on_hand``，体积取
        根 HU ``volume`` + 散货 ``items.volume × qty_on_hand``；数量换算只走
        ``uom_conversions.factor``（SOT-23）。mode=off 时除参数读取外零查询。
        ``allow_override`` 仅对补货来源生效（SOT-35 第 8 条）。
        """
        if _blank(location_id):
            return
        if mode is None:
            mode = self._rule_mode(PARAM_WMS_LOCATION_CAPACITY_MODE,
                                   location_id)
        if mode == 'off':
            return
        limits = context.get('limits') if context is not None else None
        if limits is None:
            limits = self._location_limits(location_id)
        if not limits:
            return
        occupancy = context.get('occupancy') if context is not None else None
        if occupancy is None:
            occupancy = self._location_occupancy(location_id)
        add_qty_converted = self._convert_qty(
            add_qty, uom_id, limits.get('max_qty_uom_id'))
        checks = (
            ('max_hu_count', occupancy['hu_count'] + int(add_hu_count or 0),
             limits.get('max_hu_count')),
            ('max_qty', occupancy['qty'] + add_qty_converted,
             limits.get('max_qty')),
            ('max_weight', occupancy['weight'] + float(add_weight or 0),
             limits.get('max_weight')),
            ('usable_volume', occupancy['volume'] + float(add_volume or 0),
             limits.get('usable_volume')),
        )
        exceeded = [name for name, actual, limit in checks
                    if limit is not None and actual > float(limit) + 1e-9]
        if not exceeded:
            return
        missing = ['volume'] if (occupancy.get('volume_missing')
                                 or volume_missing) else []
        payload = {
            'location_id': location_id,
            'exceeded': exceeded,
            'limits': {name: limit for name, _a, limit in checks
                       if limit is not None},
            'actual': {name: round(actual, 6) for name, actual, _l in checks},
            'add': {'hu_count': int(add_hu_count or 0),
                    'qty': round(add_qty_converted, 6),
                    'weight': float(add_weight or 0),
                    'volume': round(float(add_volume or 0), 6)},
        }
        if missing:
            payload['missing'] = missing
        if mode == 'block' and allow_override:
            # 补货来源 + 库位分类允许越容：抑制 block，只留 override 轨迹
            trace_code(self.ds, code=LOC_CAPACITY_EXCEEDED,
                       trace_id=uuid.uuid4().hex, object_type='location',
                       object_id=location_id,
                       parameter_code=PARAM_WMS_LOCATION_CAPACITY_MODE,
                       parameter_value=mode,
                       inputs=dict(payload, override='is_capacity_override'))
            return
        self._raise_or_trace(
            code=LOC_CAPACITY_EXCEEDED, mode=mode, object_type='location',
            object_id=location_id, payload=payload,
            parameter_code=PARAM_WMS_LOCATION_CAPACITY_MODE,
            trace_inputs=payload)

    def _location_limits(self, location_id: Any) -> Dict[str, Any]:
        """库位分类容量上限；无分类 / 无上限时返回空（不校验）。"""
        if not self._table_exists('location_classes') \
                or not self._column_exists('locations', 'location_class_id'):
            return {}
        rows = tenant_scoped_query(self.ds, 
            'SELECT lc.max_hu_count, lc.max_qty, lc.max_qty_uom_id, '
            'lc.max_weight, lc.usable_volume FROM locations l '
            'JOIN location_classes lc ON lc.id = l.location_class_id '
            'WHERE l.id = ?', [location_id])
        if not rows:
            return {}
        row = rows[0]
        limits: Dict[str, Any] = {}
        for name in ('max_hu_count', 'max_qty', 'max_weight', 'usable_volume'):
            if row.get(name) is not None:
                limits[name] = float(row[name])
        if limits:
            limits['max_qty_uom_id'] = row.get('max_qty_uom_id')
        return limits

    def _location_occupancy(self, location_id: Any) -> Dict[str, Any]:
        """SOT-27 / SOT-35：库位占用读时聚合（不新建占用列）。

        HU 数只算根容器（``parent_hu_id IS NULL``，避免嵌套子箱重复计数）；
        体积 = 根 HU ``volume`` + 散货 ``items.volume × qty_on_hand``，空值按
        0 计并置 ``volume_missing``，由调用方写入轨迹 ``missing`` 标记。
        """
        hu_count, weight, hu_volume = 0, 0.0, 0.0
        hu_volume_missing = False
        if self._table_exists('handling_units'):
            root_only = self._column_exists('handling_units', 'parent_hu_id')
            has_volume = self._column_exists('handling_units', 'volume')
            where = ("location_id = ? AND status <> 'shipped'"
                     + (' AND parent_hu_id IS NULL' if root_only else ''))
            rows = tenant_scoped_query(self.ds, 
                'SELECT COUNT(*) AS cnt, COALESCE(SUM(gross_weight), 0) AS w, '
                '%s AS v, %s AS vm FROM handling_units WHERE %s' % (
                    'COALESCE(SUM(volume), 0)' if has_volume else '0',
                    ('SUM(CASE WHEN volume IS NULL THEN 1 ELSE 0 END)'
                     if has_volume else '0'),
                    where), [location_id])
            if rows:
                hu_count = int(rows[0].get('cnt') or 0)
                weight = float(rows[0].get('w') or 0)
                hu_volume = float(rows[0].get('v') or 0)
                hu_volume_missing = bool(rows[0].get('vm') or 0)
        qty = 0.0
        if self._table_exists('inventory_balances'):
            rows = tenant_scoped_query(self.ds, 
                'SELECT COALESCE(SUM(qty_on_hand), 0) AS q '
                'FROM inventory_balances WHERE location_id = ?', [location_id])
            if rows:
                qty = float(rows[0].get('q') or 0)
        loose_volume, loose_missing = self._loose_volume(location_id)
        return {'hu_count': hu_count, 'weight': weight, 'qty': qty,
                'volume': round(hu_volume + loose_volume, 6),
                'volume_missing': hu_volume_missing or loose_missing}

    def _loose_volume(self, location_id: Any) -> tuple:
        """散货体积 = 库位库存体积 − 已装入 HU 的内容体积（SOT-35）。

        余额与 HU 内容行在既有流程中并存（作业确认会同时落二者），因此必须
        扣除 HU 内容避免重复计数；数据不一致时按 0 下限截断。
        """
        if not self._table_exists('inventory_balances') \
                or not self._table_exists('items') \
                or not self._column_exists('items', 'volume'):
            return 0.0, True
        rows = tenant_scoped_query(self.ds, 
            'SELECT COALESCE(SUM(COALESCE(i.volume, 0) * b.qty_on_hand), 0) '
            'AS v, SUM(CASE WHEN i.volume IS NULL THEN 1 ELSE 0 END) AS vm '
            'FROM inventory_balances b LEFT JOIN items i ON i.id = b.item_id '
            'WHERE b.location_id = ?', [location_id])
        total = float(rows[0].get('v') or 0) if rows else 0.0
        missing = bool(rows and (rows[0].get('vm') or 0))
        in_hu = 0.0
        if self._table_exists('handling_unit_items') \
                and self._table_exists('handling_units'):
            rows = tenant_scoped_query(self.ds, 
                'SELECT COALESCE(SUM(COALESCE(i.volume, 0) * hi.qty), 0) AS v '
                'FROM handling_unit_items hi '
                'JOIN handling_units h ON h.id = hi.hu_id '
                'LEFT JOIN items i ON i.id = hi.item_id '
                "WHERE h.location_id = ? AND h.status <> 'shipped'",
                [location_id])
            in_hu = float(rows[0].get('v') or 0) if rows else 0.0
        return max(total - in_hu, 0.0), missing

    def _item_volume(self, item_id: Any) -> tuple:
        """物料单件体积（基本单位）；缺表 / 缺列 / 空值返回 (0, True)。"""
        if _blank(item_id) or not self._table_exists('items') \
                or not self._column_exists('items', 'volume'):
            return 0.0, True
        rows = tenant_scoped_query(self.ds, 'SELECT volume FROM items WHERE id = ?',
                             [item_id])
        if not rows or rows[0].get('volume') is None:
            return 0.0, True
        return float(rows[0]['volume']), False

    def _capacity_override_allowed(self, task: Dict[str, Any],
                                   location_id: Any) -> bool:
        """补货来源 + 库位分类 ``is_capacity_override`` 才允许越容（SOT-35）。"""
        if str(task.get('task_kind') or '') != 'wms_replenish':
            return False
        if not self._table_exists('location_classes') \
                or not self._column_exists('locations', 'location_class_id') \
                or not self._column_exists(
                    'location_classes', 'is_capacity_override'):
            return False
        rows = tenant_scoped_query(self.ds, 
            'SELECT lc.is_capacity_override FROM locations l '
            'JOIN location_classes lc ON lc.id = l.location_class_id '
            'WHERE l.id = ?', [location_id])
        return bool(rows and int(rows[0].get('is_capacity_override') or 0))

    def _convert_qty(self, qty: Any, from_uom: Any, to_uom: Any) -> float:
        """按 ``uom_conversions.factor`` 换算；缺换算时原值返回不猜测。"""
        value = float(qty or 0)
        if _blank(from_uom) or _blank(to_uom) \
                or not self._table_exists('uom_conversions') \
                or not self._table_exists('uoms') \
                or not self._column_exists('uoms', 'uom_group_id'):
            return value
        try:
            from_key, to_key = int(from_uom), int(to_uom)
        except (TypeError, ValueError):
            return value
        if from_key == to_key:
            return value
        rows = tenant_scoped_query(self.ds, 
            'SELECT id, uom_group_id FROM uoms WHERE id IN (?, ?)',
            [from_key, to_key])
        groups = {row.get('id'): row.get('uom_group_id') for row in rows}
        group_id = groups.get(from_key)
        if _blank(group_id) or groups.get(to_key) != group_id:
            return value
        rows = tenant_scoped_query(self.ds, 
            'SELECT uom_id, factor FROM uom_conversions '
            'WHERE uom_group_id = ? AND uom_id IN (?, ?)',
            [group_id, from_key, to_key])
        factors = {row.get('uom_id'): float(row.get('factor') or 0)
                   for row in rows}
        src, dst = factors.get(from_key), factors.get(to_key)
        if not src or not dst:
            return value
        return value * src / dst

    def _hu_weight(self, hu_id: Any) -> float:
        if _blank(hu_id) or not self._table_exists('handling_units'):
            return 0.0
        rows = tenant_scoped_query(self.ds, 
            'SELECT COALESCE(gross_weight, 0) AS w FROM handling_units '
            'WHERE id = ?', [hu_id])
        return float(rows[0].get('w') or 0) if rows else 0.0

    def _raise_or_trace(self, *, code: str, mode: str, object_type: str,
                        object_id: Any, payload: Dict[str, Any],
                        parameter_code: str, trace_inputs: Dict[str, Any],
                        gated_by_mixing_trace: bool = False) -> None:
        """warn → trace 放行（override）；block → 抛错，trace 由外层补写。"""
        if mode == 'block':
            error = InventoryError(
                code, RULES[code]['message'],
                dict(payload, parameter_code=parameter_code,
                     parameter_value=mode))
            error.trace_payload = {
                'object_type': object_type, 'object_id': object_id,
                'parameter_code': parameter_code, 'parameter_value': mode,
                'inputs': trace_inputs}
            raise error
        if gated_by_mixing_trace and not self._mixing_trace_enabled():
            return
        trace_code(self.ds, code=code, trace_id=uuid.uuid4().hex,
                   object_type=object_type, object_id=object_id,
                   parameter_code=parameter_code, parameter_value=mode,
                   inputs=trace_inputs)

    def _trace_pack_mixing(self, task_id: Any, pack_spec_id: Any,
                           fields: List[str]) -> None:
        """W7：容器级混装命中；只记约束不记产出 HU（SOT-E34）。"""
        if not self._mixing_trace_enabled():
            return
        trace_code(self.ds, code=PACK_MIXING_VIOLATION,
                   trace_id=uuid.uuid4().hex, object_type='handling_unit',
                   object_id=None,
                   parameter_code=PARAM_WMS_MIXING_TRACE_ENABLED,
                   parameter_value='true',
                   inputs={'task_id': task_id, 'pack_spec_id': pack_spec_id,
                           'conflict_dimensions': list(fields)})

    def _trace_blocked_rule(self, error: InventoryError) -> None:
        """block 判定的事务外留痕（统一走 trace_blocked，fail-open）。"""
        payload = getattr(error, 'trace_payload', None)
        if not payload:
            return
        trace_blocked(self.ds, code=error.code, trace_id=uuid.uuid4().hex,
                      object_type=payload.get('object_type') or 'location',
                      object_id=payload.get('object_id'),
                      parameter_code=payload.get('parameter_code'),
                      parameter_value=payload.get('parameter_value'),
                      inputs=payload.get('inputs'))

    def _post_move_pair(self, task: Dict[str, Any], wt: Dict[str, Any],
                        lines: List[Dict[str, Any]], client_token: str,
                        actor: Optional[str]) -> List[Any]:
        from_location = wt.get('from_location_id')
        to_location = wt.get('to_location_id')
        if from_location in (None, '') or to_location in (None, ''):
            raise InventoryError('TASK_LOCATION_REQUIRED', '移动作业缺少源/目标库位',
                                 {'task_id': wt.get('task_id')})
        if int(from_location) == int(to_location):
            raise InventoryError('TASK_LOCATION_SAME', '源库位与目标库位不能相同',
                                 {'task_id': wt.get('task_id')})
        out_code, in_code = PROFILE_POSTING['move_pair']
        org_id = self._resolve_org(from_location)
        if _blank(org_id):
            raise InventoryError('TASK_ORG_REQUIRED',
                                 '无法从库位派生库存组织',
                                 {'location_id': from_location})
        entries: List[Dict[str, Any]] = []
        contents = self._move_contents(wt, lines)
        for seq, content in enumerate(contents, start=1):
            common = {
                'org_id': org_id,
                'item_id': content.get('item_id'),
                'uom_id': content.get('uom_id') or wt.get('uom_id'),
                'qty': content.get('qty'),
                'batch_id': content.get('batch_id'),
                'stock_status': wt.get('stock_status') or 'unrestricted',
                # 同一内容的两条腿用不同 line_id，避免 (event,line) 唯一键冲突
                'transfer_group_id': '%s:%s' % (client_token, seq),
                'remark': 'task confirm %s' % task.get('id'),
            }
            entries.append(dict(common, transaction_type=out_code,
                                location_id=from_location, direction='out',
                                source_line_id=seq * 10 + 1))
            entries.append(dict(common, transaction_type=in_code,
                                location_id=to_location, direction='in',
                                source_line_id=seq * 10 + 2))
        result = self.posting.post(
            entries,
            {'source_doc_type': EXEC_DOC_TYPE,
             'source_doc_id': task.get('id'),
             'source_event_key': client_token,
             'created_by': actor})
        if result.get('skipped'):
            raise InventoryError('INV_POSTING_DISABLED', '库存过账开关已关闭，无法确认',
                                 {'task_id': task.get('id')})
        return [txn['id'] for txn in result.get('transactions') or []]

    def _move_contents(self, wt: Dict[str, Any],
                       lines: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """把确认量落到实际 物料×批次；HU 按内容展开（AC-05 / SOT-E23）。

        散货：一条汇总内容，沿用任务快照的物料/批次。
        HU：逐 `handling_unit_items`（含子 HU 递归）展开，数量合计必须等于本次
        确认量——整 HU 不允许部分搬，部分取出必须先拆 HU。
        """
        total = 0.0
        for line in lines:
            seq = int(line.get('seq') or 0)
            if seq <= 0:
                raise InventoryError('TASK_LINE_INVALID', '确认行缺少 seq',
                                     {'line': line})
            qty = float(line.get('qty') or 0)
            if qty <= 0:
                raise InventoryError('TASK_LINE_INVALID', '确认行数量必须大于 0',
                                     {'line': line})
            total += qty
        if not _blank(wt.get('hu_id')):
            contents = self._hu_content_lines(wt.get('hu_id'))
            if contents:
                content_total = sum(item['qty'] for item in contents)
                if abs(content_total - total) > 1e-6:
                    raise InventoryError(
                        'TASK_HU_CONTENT_MISMATCH',
                        'HU 内容合计与确认数量不一致；部分取出须先拆 HU',
                        {'hu_id': wt.get('hu_id'),
                         'content_qty': content_total, 'confirmed_qty': total})
                for content in contents:
                    if (not _blank(content.get('uom_id'))
                            and not _blank(wt.get('uom_id'))
                            and int(content['uom_id']) != int(wt['uom_id'])):
                        raise InventoryError(
                            'TASK_HU_CONTENT_UOM_MISMATCH',
                            'HU 内容单位与任务单位不一致',
                            {'hu_id': wt.get('hu_id'),
                             'content_uom_id': content['uom_id'],
                             'task_uom_id': wt.get('uom_id')})
                return contents
        # 散货：确认行批次必须与 WT 快照一致（不能借确认改批次）
        for line in lines:
            line_batch = line.get('batch_id')
            if not _blank(line_batch) and not _blank(wt.get('batch_id')) \
                    and str(line_batch) != str(wt.get('batch_id')):
                raise InventoryError(
                    'TASK_BATCH_MISMATCH', '确认行批次与任务快照不一致',
                    {'seq': line.get('seq'), 'line_batch_id': line_batch,
                     'snapshot_batch_id': wt.get('batch_id')})
        return [{'item_id': wt.get('item_id'), 'batch_id': wt.get('batch_id'),
                 'qty': total, 'uom_id': wt.get('uom_id')}]

    def _hu_content_lines(self, hu_id: Any,
                          depth: int = 0) -> List[Dict[str, Any]]:
        """递归展开 HU 内容为 物料×批次 行；包装物料与子 HU 不直接记账。"""
        if depth > 10 or _blank(hu_id) or not self._table_exists('handling_unit_items'):
            return []
        rows = tenant_scoped_query(self.ds, 
            'SELECT content_type, item_id, batch_id, child_hu_id, qty, uom_id '
            'FROM handling_unit_items WHERE hu_id = ? ORDER BY id', [hu_id]) or []
        lines: List[Dict[str, Any]] = []
        for row in rows:
            child = row.get('child_hu_id')
            if (row.get('content_type') == 'hu'
                    or (_blank(row.get('item_id')) and not _blank(child))):
                lines.extend(self._hu_content_lines(child, depth + 1))
                continue
            if _blank(row.get('item_id')):
                continue
            qty = float(row.get('qty') or 0)
            if qty <= 0:
                continue
            lines.append({'item_id': row.get('item_id'),
                          'batch_id': row.get('batch_id'),
                          'qty': qty, 'uom_id': row.get('uom_id')})
        return lines

    def _move_hu(self, wt: Dict[str, Any], task_id: Any,
                 actor: Optional[str]) -> None:
        HandlingUnitService(self.ds).move(
            wt.get('hu_id'), wt.get('to_location_id'),
            {'doc_type': EXEC_DOC_TYPE, 'doc_id': task_id,
             'line_id': 1})

    def _confirm_count(self, task: Dict[str, Any], task_id: Any,
                       payload: Dict[str, Any], lines: List[Dict[str, Any]],
                       client_token: str,
                       actor: Optional[str]) -> List[Any]:
        """盘点：确认只回写盘点行；差异才走 ADJ_INCREASE / ADJ_DECREASE。"""
        if (task.get('doc_ref_type') or '') != 'inventory_count_line' \
                or _blank(task.get('doc_ref_id')):
            raise InventoryError(
                'TASK_COUNT_LINE_MISSING',
                '盘点确认缺少回链（doc_ref_type=inventory_count_line）',
                {'task_id': task_id})
        if not self._table_exists('inventory_count_lines'):
            raise InventoryError(
                'TASK_COUNT_LINE_MISSING', '盘点行表不存在',
                {'task_id': task_id})
        rows = tenant_scoped_query(self.ds, 
            'SELECT * FROM inventory_count_lines WHERE id = ?',
            [task.get('doc_ref_id')])
        if not rows:
            raise InventoryError(
                'TASK_COUNT_LINE_NOT_FOUND', '盘点行不存在',
                {'task_id': task_id, 'line_id': task.get('doc_ref_id')})
        line = rows[0]
        snapshot = float(line.get('snapshot_qty') or 0)
        counted = self._lines_qty(lines)
        variance = round(counted - snapshot, 6)
        self.ds.update('inventory_count_lines', line['id'], {
            'counted_qty': counted, 'variance_qty': variance,
            'updated_at': MetaRepository.now()})
        if abs(variance) <= 1e-9:
            return []
        org_id = (self._resolve_org(line.get('location_id'))
                  or payload.get('org_id'))
        entry = {
            'transaction_date': payload.get('transaction_date'),
            'org_id': org_id,
            'location_id': line.get('location_id'),
            'item_id': line.get('item_id'),
            'uom_id': line.get('uom_id'),
            'qty': abs(variance),
            'batch_id': line.get('batch_id'),
            'stock_status': line.get('stock_status') or 'unrestricted',
            'direction': 'in' if variance > 0 else 'out',
            'transaction_type': ('ADJ_INCREASE' if variance > 0
                                 else 'ADJ_DECREASE'),
            'source_line_id': 1,
        }
        result = self.posting.post(
            [entry],
            {'source_doc_type': EXEC_DOC_TYPE,
             'source_doc_id': task_id,
             'source_event_key': client_token,
             'created_by': actor})
        if result.get('skipped'):
            raise InventoryError('INV_POSTING_DISABLED', '库存过账开关已关闭，无法确认',
                                 {'task_id': task_id})
        return [txn['id'] for txn in result.get('transactions') or []]

    #: 测量主体类型（measurement_records.subject_type CHECK 白名单内）
    MEASURE_SUBJECT_TYPE = 'ITEM'
    #: 测量来源（measurement_records.source CHECK 白名单内）
    MEASURE_SOURCE = 'INSPECTION'

    def _confirm_measurement(self, task: Dict[str, Any], task_id: Any,
                             payload: Dict[str, Any],
                             lines: List[Dict[str, Any]], client_token: str,
                             actor: Optional[str]) -> List[Any]:
        """D4：采集/检验结果写 `measurement_records`（SOT-E10）。

        `inspection` 仍可附带库存状态变更（STS 对，既有行为不回归）；
        `inspection_line`（data_collection）必须提供采集值，任务不复制检验结论。
        """
        doc_ref_type = (task.get('doc_ref_type') or '').strip()
        doc_ref_id = task.get('doc_ref_id')
        if doc_ref_type == 'inspection_line':
            if _blank(doc_ref_id):
                raise InventoryError(
                    'TASK_MEASUREMENT_REF_MISSING',
                    '采集确认缺少回链（inspection_line + doc_ref_id）',
                    {'task_id': task_id, 'doc_ref_type': doc_ref_type,
                     'doc_ref_id': doc_ref_id})
            measurements = payload.get('measurements') or []
            if not measurements:
                raise InventoryError(
                    'TASK_MEASUREMENT_REQUIRED',
                    '数据采集必须提供 measurement 读数',
                    {'task_id': task_id, 'doc_ref_id': doc_ref_id})
            return self._write_measurements(
                task_id, doc_ref_type, doc_ref_id, measurements,
                client_token, actor)
        # inspection（A13）：保留既有回链校验错误码与状态事务行为
        txn_ids: List[Any] = []
        if not _blank(doc_ref_id) and payload.get('measurements'):
            txn_ids = self._write_measurements(
                task_id, doc_ref_type or 'inspection', doc_ref_id,
                payload.get('measurements') or [], client_token, actor)
        return txn_ids + self._confirm_inspection(
            task, task_id, payload, lines, client_token, actor)

    def _write_measurements(self, task_id: Any, doc_ref_type: str,
                            doc_ref_id: Any, measurements: List[Dict[str, Any]],
                            client_token: str,
                            actor: Optional[str]) -> List[Any]:
        if not self._table_exists('measurement_records'):
            raise InventoryError('TASK_MEASUREMENT_TABLE_MISSING',
                                 'measurement_records 表不存在',
                                 {'task_id': task_id})
        now = MetaRepository.now()
        source_ref = '%s:%s' % (doc_ref_type, doc_ref_id)
        ids: List[Any] = []
        for index, item in enumerate(measurements, start=1):
            item_id = item.get('item_id')
            if _blank(item_id):
                raise InventoryError(
                    'TASK_MEASUREMENT_SUBJECT_REQUIRED',
                    '采集读数必须指定 item_id 作为观测主体',
                    {'task_id': task_id, 'seq': index})
            if _blank(item.get('measuring_point_id')) \
                    and _blank(item.get('characteristic_id')):
                raise InventoryError(
                    'TASK_MEASUREMENT_POINT_REQUIRED',
                    '采集读数必须指定测点或检验特性',
                    {'task_id': task_id, 'seq': index})
            observed_at = item.get('observed_at') or now
            ids.append(self.ds.insert('measurement_records', {
                'subject_type': self.MEASURE_SUBJECT_TYPE,
                'subject_id': item_id,
                'measuring_point_id': item.get('measuring_point_id'),
                'characteristic_id': item.get('characteristic_id'),
                'value_num': item.get('value_num'),
                'value_text': item.get('value_text'),
                'uom_id': item.get('uom_id'),
                'observed_at': observed_at,
                'source': 'INSPECTION',
                'source_ref': source_ref,
                'entered_by': None,
                'note': item.get('note'),
                'created_at': now}))
        return ids

    def _confirm_service_visit(self, task: Dict[str, Any], task_id: Any,
                               payload: Dict[str, Any],
                               lines: List[Dict[str, Any]], client_token: str,
                               actor: Optional[str]) -> List[Any]:
        """D3：上门服务；备件只出账（ISSUE_TO_WO），0 warehouse_task、0 MOVE。"""
        if (task.get('doc_ref_type') or '').strip() != 'work_order_operation' \
                or _blank(task.get('doc_ref_id')):
            raise InventoryError(
                'TASK_SERVICE_REF_MISSING',
                '上门服务必须有工单工序回链（doc_ref_type=work_order_operation）',
                {'task_id': task_id,
                 'doc_ref_type': task.get('doc_ref_type'),
                 'doc_ref_id': task.get('doc_ref_id')})
        entries: List[Dict[str, Any]] = []
        for seq, line in enumerate(lines, start=1):
            item_id = line.get('item_id')
            qty = float(line.get('qty') or 0)
            if _blank(item_id) or qty <= 0:
                continue  # 非备件行（工时/里程等）不产账
            location_id = line.get('location_id') or payload.get('location_id')
            if _blank(location_id):
                raise InventoryError(
                    'TASK_LOCATION_REQUIRED', '备件出库缺少库位',
                    {'task_id': task_id, 'seq': seq})
            entries.append({
                'transaction_date': payload.get('transaction_date'),
                'org_id': (self._resolve_org(location_id)
                           or payload.get('org_id') or line.get('org_id')),
                'location_id': location_id,
                'item_id': item_id,
                'uom_id': line.get('uom_id') or payload.get('uom_id'),
                'qty': qty,
                'batch_id': line.get('batch_id') or payload.get('batch_id'),
                'stock_status': line.get('stock_status') or 'unrestricted',
                'transaction_type': 'ISSUE_TO_WO',
                'direction': 'out',
                'source_line_id': seq,
            })
        if not entries:
            return []
        result = self.posting.post(
            entries,
            {'source_doc_type': EXEC_DOC_TYPE,
             'source_doc_id': task_id,
             'source_event_key': client_token,
             'created_by': actor})
        if result.get('skipped'):
            raise InventoryError('INV_POSTING_DISABLED', '库存过账开关已关闭，无法确认',
                                 {'task_id': task_id})
        return [txn['id'] for txn in result.get('transactions') or []]

    def _confirm_inspection(self, task: Dict[str, Any], task_id: Any,
                            payload: Dict[str, Any],
                            lines: List[Dict[str, Any]], client_token: str,
                            actor: Optional[str]) -> List[Any]:
        """检验：改库存状态时写同库位同数量 STS_OUT / STS_IN 对。

        不改状态则不产事务（AC-07 全链断言留 P2）。
        """
        # A13：检验确认必须有 inspection 回链（doc_ref_type + doc_ref_id）
        if (task.get('doc_ref_type') or '') != 'inspection' \
                or _blank(task.get('doc_ref_id')):
            raise InventoryError(
                'TASK_INSPECTION_REF_MISSING',
                '检验确认缺少回链（doc_ref_type=inspection + doc_ref_id）',
                {'task_id': task_id,
                 'doc_ref_type': task.get('doc_ref_type'),
                 'doc_ref_id': task.get('doc_ref_id')})
        to_status = str(payload.get('to_stock_status') or '').strip()
        from_status = str(payload.get('from_stock_status') or '').strip()
        if not to_status or to_status == from_status:
            return []
        entries: List[Dict[str, Any]] = []
        for seq, line in enumerate(lines, start=1):
            location_id = line.get('location_id') or payload.get('location_id')
            qty = float(line.get('qty') or 0)
            org_id = (self._resolve_org(location_id)
                      or payload.get('org_id') or line.get('org_id'))
            common = {
                'transaction_date': payload.get('transaction_date'),
                'org_id': org_id,
                'location_id': location_id,
                'item_id': line.get('item_id') or payload.get('item_id'),
                'uom_id': line.get('uom_id') or payload.get('uom_id'),
                'qty': qty,
                'batch_id': line.get('batch_id') or payload.get('batch_id'),
            }
            entries.append(dict(
                common, transaction_type='STS_OUT', direction='out',
                stock_status=from_status or 'unrestricted',
                source_line_id=seq * 10 + 1))
            entries.append(dict(
                common, transaction_type='STS_IN', direction='in',
                stock_status=to_status, source_line_id=seq * 10 + 2))
        result = self.posting.post(
            entries,
            {'source_doc_type': EXEC_DOC_TYPE,
             'source_doc_id': task_id,
             'source_event_key': client_token,
             'created_by': actor},
            allow_non_unrestricted=True)
        if result.get('skipped'):
            raise InventoryError('INV_POSTING_DISABLED', '库存过账开关已关闭，无法确认',
                                 {'task_id': task_id})
        return [txn['id'] for txn in result.get('transactions') or []]

    def _confirm_acceptance(self, task: Dict[str, Any], task_id: Any,
                            payload: Dict[str, Any],
                            lines: List[Dict[str, Any]], client_token: str,
                            actor: Optional[str]) -> List[Any]:
        """验收：结论写被验收单据，不建验收单、不产事务（SOT-E11）。"""
        target = (task.get('doc_ref_type') or '').strip()
        doc_id = task.get('doc_ref_id')
        spec = ACCEPTANCE_TARGETS.get(target)
        if spec is None:
            raise InventoryError(
                'TASK_ACCEPTANCE_TARGET_UNSUPPORTED',
                '验收目标单据不支持结论落点: %s' % (target or '<空>'),
                {'task_id': task_id, 'doc_ref_type': target})
        table, result_col, note_col, at_col = spec
        conclusion = str(payload.get('conclusion') or '').strip()
        if not conclusion:
            raise InventoryError('TASK_CONCLUSION_REQUIRED', '验收结论不能为空',
                                 {'task_id': task_id})
        # S6：结论枚举只认常量（与 DB CHECK 镜像），未知值 fail-closed
        if conclusion not in ACCEPTANCE_RESULTS:
            raise InventoryError(
                'TASK_CONCLUSION_INVALID', '未知的验收结论: %s' % conclusion,
                {'task_id': task_id, 'conclusion': conclusion,
                 'allowed': list(ACCEPTANCE_RESULTS)})
        # S7：CONDITIONAL / FAIL 必须写备注
        note = str(payload.get('note') or '').strip()
        if conclusion in CONCLUSION_NOTE_REQUIRED and not note:
            raise InventoryError(
                'TASK_NOTE_REQUIRED', '该验收结论必须填写备注',
                {'task_id': task_id, 'conclusion': conclusion})
        if _blank(doc_id) or not self._table_exists(table):
            raise InventoryError(
                'TASK_ACCEPTANCE_DOC_NOT_FOUND', '被验收单据不存在',
                {'task_id': task_id, 'doc_ref_type': target,
                 'doc_ref_id': doc_id})
        rows = tenant_scoped_query(self.ds, 
            'SELECT id FROM %s WHERE id = ?' % table, [doc_id])
        if not rows:
            raise InventoryError(
                'TASK_ACCEPTANCE_DOC_NOT_FOUND', '被验收单据不存在',
                {'task_id': task_id, 'doc_ref_type': target,
                 'doc_ref_id': doc_id})
        self.ds.update(table, doc_id, {
            result_col: conclusion, note_col: note or None,
            at_col: MetaRepository.now()})
        return []

    def _confirm_vas(self, task: Dict[str, Any], task_id: Any,
                     payload: Dict[str, Any], lines: List[Dict[str, Any]],
                     client_token: str,
                     actor: Optional[str]) -> List[Any]:
        """增值作业：按 inventory_effect 决定是否过账。

        none / repack 不产数量事务（HU 重排属 B5）；consume_produce 写
        ISSUE_TO_WO + RCV_WO 成对分录。
        """
        effect = str(payload.get('inventory_effect') or 'none').strip()
        if effect in ('none', 'repack'):
            return []
        if effect != 'consume_produce':
            raise InventoryError(
                'TASK_VAS_EFFECT_INVALID', '未知的 inventory_effect',
                {'task_id': task_id, 'inventory_effect': effect})
        entries: List[Dict[str, Any]] = []
        for seq, line in enumerate(lines, start=1):
            location_id = line.get('location_id') or payload.get('location_id')
            org_id = (self._resolve_org(location_id)
                      or payload.get('org_id') or line.get('org_id'))
            from_item = line.get('from_item_id')
            to_item = line.get('to_item_id')
            from_qty = float(line.get('from_qty') or 0)
            to_qty = float(line.get('to_qty') or 0)
            if _blank(from_item) or _blank(to_item) or from_qty <= 0 \
                    or to_qty <= 0:
                raise InventoryError(
                    'TASK_VAS_LINE_INVALID',
                    'consume_produce 需 from/to 物料与数量',
                    {'task_id': task_id, 'seq': seq})
            common = {
                'transaction_date': payload.get('transaction_date'),
                'org_id': org_id,
                'location_id': location_id,
                'stock_status': line.get('stock_status') or 'unrestricted',
                'uom_id': line.get('uom_id') or payload.get('uom_id'),
            }
            entries.append(dict(
                common, item_id=from_item, qty=from_qty,
                batch_id=line.get('batch_id') or payload.get('batch_id'),
                transaction_type='ISSUE_TO_WO', direction='out',
                source_line_id=seq * 10 + 1))
            entries.append(dict(
                common, item_id=to_item, qty=to_qty,
                batch_id=line.get('to_batch_id'),
                transaction_type='RCV_WO', direction='in',
                source_line_id=seq * 10 + 2))
        result = self.posting.post(
            entries,
            {'source_doc_type': EXEC_DOC_TYPE,
             'source_doc_id': task_id,
             'source_event_key': client_token,
             'created_by': actor})
        if result.get('skipped'):
            raise InventoryError('INV_POSTING_DISABLED', '库存过账开关已关闭，无法确认',
                                 {'task_id': task_id})
        return [txn['id'] for txn in result.get('transactions') or []]

    def _confirm_pack(self, task: Dict[str, Any], task_id: Any,
                      payload: Dict[str, Any], lines: List[Dict[str, Any]],
                      client_token: str,
                      actor: Optional[str]) -> List[Any]:
        """包装作业：按 pack_spec 装箱产出嵌套 handling_unit（无数量事务）。

        `task.inputs.pack_spec_id` 引用 `pack_spec`（SOT-E4 配置引用）；空 = 无装箱，
        保持既有 `none` 行为（只写结果行）。数量来自确认行（wms_pack 无 warehouse_task）。
        """
        inputs = self._task_inputs(task)
        pack_spec_id = inputs.get('pack_spec_id')
        if _blank(pack_spec_id):
            return []

        spec_lines = self._load_pack_spec_lines(pack_spec_id)
        if not spec_lines:
            raise InventoryError(
                'PACK_SPEC_EMPTY', '包装规格无层级行',
                {'pack_spec_id': pack_spec_id})

        # 混装约束：按约束字段值分组，值变化即换箱（D365 mixing constraints）
        mixing_fields = self._mixing_fields(pack_spec_id)
        groups = (self._group_lines_by_mixing(lines, mixing_fields)
                  if mixing_fields else [lines])

        org_id = self._pack_org_id(payload, lines)
        location_id = payload.get('location_id') or (
            lines[0].get('location_id') if lines else None)

        # 账务换算与装箱数量冲突告警（SOT-E26：不静默覆盖）
        self._warn_pack_uom_mismatch(spec_lines)

        # W7：容器级混装命中留痕（只记约束，不记产出 HU）
        if mixing_fields and len(groups) > 1:
            self._trace_pack_mixing(task_id, pack_spec_id, mixing_fields)
        # W8：建箱入口容量校验（默认 off，零业务查询）
        self._check_capacity(
            location_id,
            add_hu_count=sum(self._top_hu_count(
                spec_lines, self._lines_qty(group)) for group in groups),
            add_qty=self._lines_qty(lines))

        hu_service = HandlingUnitService(self.ds)
        hu_ids: List[int] = []
        for group_lines in groups:
            qty = self._lines_qty(group_lines)
            hu_ids.extend(self._build_nested_hus(
                hu_service, spec_lines, qty, org_id, location_id,
                task_id, pack_spec_id))
        logger.info('[pack] task=%s spec=%s qty=%s hus=%s',
                    task_id, pack_spec_id, self._lines_qty(lines), len(hu_ids))
        return []  # 无数量事务；结果行由确认入口统一写

    def _task_inputs(self, task: Dict[str, Any]) -> Dict[str, Any]:
        inputs = task.get('inputs')
        if isinstance(inputs, str):
            try:
                inputs = json.loads(inputs or '{}')
            except (ValueError, TypeError):
                inputs = {}
        return inputs if isinstance(inputs, dict) else {}

    def _load_pack_spec_lines(self, pack_spec_id: Any) -> List[Dict[str, Any]]:
        if not self._table_exists('pack_spec_lines'):
            raise InventoryError(
                'PACK_SPEC_NOT_FOUND', '包装规格不存在',
                {'pack_spec_id': pack_spec_id})
        return tenant_scoped_query(self.ds, 
            'SELECT * FROM pack_spec_lines WHERE pack_spec_id = ? '
            'ORDER BY level', [pack_spec_id])

    def _mixing_fields(self, pack_spec_id: Any) -> List[str]:
        if not self._table_exists('pack_specs'):
            return []
        rows = tenant_scoped_query(self.ds, 
            'SELECT mixing_constraint FROM pack_specs WHERE id = ?',
            [pack_spec_id])
        if not rows:
            return []
        raw = rows[0].get('mixing_constraint')
        if isinstance(raw, str):
            try:
                raw = json.loads(raw or '[]')
            except (ValueError, TypeError):
                raw = []
        # 只认词表内维度（MD-34）；历史脏配置里的未知维度直接忽略，
        # 不阻断读取（守卫只在 create/update 拦截新写入）。
        return [str(field) for field in (raw or [])
                if str(field) and str(field) in MIXING_DIMENSIONS]

    def _group_lines_by_mixing(self, lines: List[Dict[str, Any]],
                               fields: List[str]) -> List[List[Dict[str, Any]]]:
        """按混装维度分组：同一组内每个维度值都一致。

        统一走 ``container_compatibility``（W5 原语）：缺失值不可比较，
        与任何值（含另一个缺失值）都冲突，因此缺失维度的行会各自成组。
        """
        groups: List[List[Dict[str, Any]]] = []
        for line in lines:
            for group in groups:
                if not container_compatibility(group[0], line, fields):
                    group.append(line)
                    break
            else:
                groups.append([line])
        return groups

    def _pack_org_id(self, payload: Dict[str, Any],
                     lines: List[Dict[str, Any]]) -> Any:
        org_id = payload.get('org_id') or (lines[0].get('org_id') if lines else None)
        if _blank(org_id):
            location_id = payload.get('location_id') or (
                lines[0].get('location_id') if lines else None)
            org_id = self._resolve_org(location_id)
        if _blank(org_id):
            raise InventoryError(
                'TASK_ORG_REQUIRED', '无法确定包装组织',
                {'payload_org_id': payload.get('org_id')})
        return org_id

    def _build_nested_hus(self, hu_service: HandlingUnitService,
                          spec_lines: List[Dict[str, Any]], qty: float,
                          org_id: Any, location_id: Any, task_id: Any,
                          pack_spec_id: Any) -> List[int]:
        """按层级自外向内建嵌套 HU；每层容器数 = ceil(qty / Π qty_per_parent[2..k])。"""
        by_level, container_levels, counts = self._hu_level_counts(
            spec_lines, qty)
        if not container_levels:
            return []

        token = uuid.uuid4().hex[:8]
        hu_by_level: Dict[int, List[int]] = {}
        for lv in container_levels:
            line = by_level[lv]
            container_type_id = line.get('container_type_id')
            hu_type = self._pack_hu_type(container_type_id)
            parent_ids = hu_by_level.get(lv + 1, [])
            per_parent = None
            if (lv + 1) in by_level and parent_ids:
                per_parent = int(float(by_level[lv + 1].get('qty_per_parent') or 1))
            created: List[int] = []
            for index in range(counts[lv]):
                parent_id = (parent_ids[index // per_parent]
                             if per_parent and parent_ids else None)
                hu = hu_service.create_hu({
                    'hu_no': 'PKG%s-L%d-%d-%s' % (pack_spec_id, lv, index, token),
                    'hu_type': hu_type,
                    'container_type_id': container_type_id,
                    'org_id': org_id,
                    'location_id': location_id,
                    'parent_hu_id': parent_id,
                    'remark': 'pack spec %s task %s' % (pack_spec_id, task_id),
                })
                created.append(hu['id'])
            hu_by_level[lv] = created
        # 返回全部创建的 HU id（自内向外，便于断言层级）
        return [hu_id for lv in sorted(container_levels)
                for hu_id in hu_by_level[lv]]

    def _hu_level_counts(self, spec_lines: List[Dict[str, Any]],
                         qty: float):
        """层级容器数：随顶层数量向上取整（建箱与容量估算共用同一实现）。"""
        by_level = {int(line['level']): line for line in spec_lines}
        container_levels = sorted(
            [lv for lv in by_level if lv >= 2], reverse=True)
        cumulative = 1.0
        counts: Dict[int, int] = {}
        for lv in sorted(container_levels):
            cumulative *= float(by_level[lv].get('qty_per_parent') or 1)
            counts[lv] = int(math.ceil(qty / cumulative))
        return by_level, container_levels, counts

    def _top_hu_count(self, spec_lines: List[Dict[str, Any]],
                      qty: float) -> int:
        """根容器数（最外层层级），供建箱前容量校验使用。"""
        _by_level, levels, counts = self._hu_level_counts(spec_lines, qty)
        return counts[levels[0]] if levels else 0

    def _pack_hu_type(self, container_type_id: Any) -> str:
        """容器类型 category 即 hu_type（同值域，MD-22）；缺失回退 carton。"""
        if _blank(container_type_id) or not self._table_exists('container_types'):
            return 'carton'
        rows = tenant_scoped_query(self.ds, 
            'SELECT category FROM container_types WHERE id = ?',
            [container_type_id])
        if rows and not _blank(rows[0].get('category')):
            return rows[0]['category']
        return 'carton'

    def _warn_pack_uom_mismatch(self, spec_lines: List[Dict[str, Any]]) -> None:
        """SOT-E26：装箱 qty_per_parent 与账务 uom_conversion.factor 冲突时告警。

        只校验首层容器（level 2）的「几件一箱」关系；告警不阻断装箱。
        """
        if not self._table_exists('uom_conversions') \
                or not self._table_exists('uoms') \
                or not self._column_exists('uoms', 'uom_group_id'):
            return
        level1 = next((line for line in spec_lines if int(line['level']) == 1),
                      None)
        level2 = next((line for line in spec_lines if int(line['level']) == 2),
                      None)
        if not level1 or not level2:
            return
        base_uom_id = level1.get('uom_id')
        pack_uom_id = level2.get('uom_id')
        qty_per_parent = float(level2.get('qty_per_parent') or 0)
        if _blank(base_uom_id) or _blank(pack_uom_id):
            return
        group_rows = tenant_scoped_query(self.ds, 
            'SELECT uom_group_id FROM uoms WHERE id = ?', [base_uom_id])
        if not group_rows or _blank(group_rows[0].get('uom_group_id')):
            return
        group_id = group_rows[0]['uom_group_id']
        conv = tenant_scoped_query(self.ds, 
            'SELECT factor FROM uom_conversions WHERE uom_group_id = ? '
            'AND uom_id = ?', [group_id, pack_uom_id])
        if not conv:
            return
        factor = float(conv[0].get('factor') or 0)
        if factor and abs(factor - qty_per_parent) > 1e-9:
            logger.warning(
                'PACK_SPEC_UOM_MISMATCH: pack_spec level2 qty_per_parent=%s '
                '与 uom_conversion factor=%s 冲突（uom_id=%s）',
                qty_per_parent, factor, pack_uom_id)

    # ------------------------------------------------------------------
    # 照片/签名证据（P2-6 / S15 / S16）
    # ------------------------------------------------------------------
    def _assert_evidence(self, task_id: Any, profile: Dict[str, Any],
                         payload: Dict[str, Any]) -> None:
        """确认前证据门禁：数量 / 归属 / MIME / 哈希 / 复用。

        校验顺序与 spec §4.8.3 一致；本方法只读附件表，不写任何状态。
        """
        evidence = payload.get('evidence')
        if evidence is None:
            evidence = []
        if not isinstance(evidence, list):
            raise InventoryError('TASK_EVIDENCE_INVALID', '证据必须为数组')
        profile_key = str(profile.get('result_profile') or 'none')
        policy = RESULT_EVIDENCE_POLICY.get(profile_key)
        if policy is None:
            if evidence:
                raise InventoryError(
                    'TASK_EVIDENCE_UNSUPPORTED',
                    '该结果类型不支持证据附件',
                    {'result_profile': profile_key})
            return
        items = [item for item in evidence if isinstance(item, dict)]
        if len(items) != len(evidence):
            raise InventoryError('TASK_EVIDENCE_INVALID', '证据项必须为对象')

        counts: Dict[str, int] = {}
        seen_ids = set()
        for item in items:
            kind = str(item.get('kind') or '')
            if kind not in policy:
                raise InventoryError(
                    'TASK_EVIDENCE_INVALID', '未知证据类型',
                    {'kind': kind})
            attachment_id = item.get('attachment_id')
            if _blank(attachment_id):
                raise InventoryError(
                    'TASK_EVIDENCE_INVALID', '证据缺少 attachment_id',
                    {'kind': kind})
            key = str(attachment_id)
            if key in seen_ids:
                raise InventoryError(
                    'TASK_EVIDENCE_INVALID', '同一附件被重复引用',
                    {'attachment_id': attachment_id})
            seen_ids.add(key)
            counts[kind] = counts.get(kind, 0) + 1

        photo = policy.get('photo') or {}
        photo_min = int(photo.get('min') or 0)
        photo_max = photo.get('max')
        photo_count = counts.get('photo', 0)
        if photo_count < photo_min:
            raise InventoryError(
                'TASK_EVIDENCE_REQUIRED', '缺少必需的照片证据',
                {'required': photo_min, 'actual': photo_count})
        if photo_max is not None and photo_count > int(photo_max):
            raise InventoryError(
                'TASK_EVIDENCE_TOO_MANY', '照片证据超过上限',
                {'max': int(photo_max), 'actual': photo_count})

        signature = policy.get('signature') or {}
        signature_count = counts.get('signature', 0)
        if signature.get('required') and signature_count < 1:
            raise InventoryError(
                'TASK_EVIDENCE_REQUIRED', '缺少必需的手写签名',
                {'kind': 'signature', 'actual': signature_count})
        if signature_count > 1:
            raise InventoryError(
                'TASK_EVIDENCE_TOO_MANY', '签名证据只允许 1 份',
                {'max': 1, 'actual': signature_count})

        client_token = str(payload.get('client_token') or '')
        for item in items:
            attachment_id = item.get('attachment_id')
            row = self._evidence_attachment(task_id, attachment_id)
            if row is None:
                raise InventoryError(
                    'TASK_EVIDENCE_INVALID', '证据附件不存在或不属于该任务',
                    {'attachment_id': attachment_id})
            if not str(row.get('mime_type') or '').lower().startswith(
                    EVIDENCE_MIME_PREFIX):
                raise InventoryError(
                    'TASK_EVIDENCE_INVALID', '证据附件必须是图片',
                    {'attachment_id': attachment_id,
                     'mime_type': row.get('mime_type')})
            if _blank(row.get('sha256')):
                raise InventoryError(
                    'TASK_EVIDENCE_INVALID', '证据附件缺少内容哈希',
                    {'attachment_id': attachment_id})
            if self._evidence_reused(task_id, attachment_id, client_token):
                raise InventoryError(
                    'TASK_EVIDENCE_INVALID', '证据附件已被其它任务或确认使用',
                    {'attachment_id': attachment_id})

    def _evidence_attachment(self, task_id: Any,
                             attachment_id: Any) -> Optional[Dict[str, Any]]:
        """按 task 归属取附件行（active 链接）；老库缺表返回 None。"""
        if not (self._table_exists('attachments')
                and self._table_exists('attachment_links')):
            return None
        rows = tenant_scoped_query(self.ds, 
            'SELECT a.id, a.sha256, a.mime_type, a.status AS attachment_status, '
            'l.target_type, l.target_id, l.status AS link_status '
            'FROM attachment_links l '
            'JOIN attachments a ON a.id = l.attachment_id '
            "WHERE l.attachment_id = ? AND l.target_type = 'task' "
            "AND l.status = 'active'", [attachment_id])
        for row in rows:
            if str(row.get('target_id')) == str(task_id):
                return row
        return None

    def _evidence_reused(self, task_id: Any, attachment_id: Any,
                         client_token: str) -> bool:
        """同一附件不得挂到其它任务，也不得出现在其它确认事件中。"""
        if not (self._table_exists('attachments')
                and self._table_exists('attachment_links')):
            return False
        links = tenant_scoped_query(self.ds, 
            "SELECT target_id FROM attachment_links "
            "WHERE attachment_id = ? AND target_type = 'task' "
            "AND status = 'active'", [attachment_id])
        for link in links:
            if str(link.get('target_id')) != str(task_id):
                return True
        if not self._table_exists('task_events'):
            return False
        events = tenant_scoped_query(self.ds, 
            "SELECT doc_ref, payload FROM task_events "
            "WHERE task_id = ? AND event_type = 'confirm'", [task_id])
        for event in events:
            if str(event.get('doc_ref') or '') == str(client_token):
                continue
            try:
                data = json.loads(event.get('payload') or '{}')
            except (TypeError, ValueError):
                continue
            used = ((data.get('result') or {}).get('evidence') or [])
            for item in used:
                if str(item.get('attachment_id')) == str(attachment_id):
                    return True
        return False

    def _evidence_snapshot(self, task_id: Any,
                           evidence: List[Dict[str, Any]],
                           client_created_at: Any,
                           received_at: str) -> List[Dict[str, Any]]:
        """审计证据白名单：sha256 取附件表，captured_at 逐级回退。"""
        snapshot: List[Dict[str, Any]] = []
        for item in evidence:
            if not isinstance(item, dict):
                continue
            attachment_id = item.get('attachment_id')
            row = self._evidence_attachment(task_id, attachment_id) or {}
            captured = item.get('captured_at')
            if _blank(captured):
                captured = client_created_at
            if _blank(captured):
                captured = received_at
            snapshot.append({
                'attachment_id': attachment_id,
                'kind': item.get('kind'),
                'sha256': row.get('sha256'),
                'captured_at': captured,
            })
        return snapshot

    def _write_confirm_event(self, task_id: Any, from_status: Any,
                             to_status: Any, client_token: str,
                             result_profile: str,
                             payload: Dict[str, Any],
                             actor: Optional[str]) -> None:
        """无事务落点的确认结果行（幂等锚 = doc_ref=client_token）。"""
        if not self._table_exists('task_events'):
            return
        now = MetaRepository.now()
        snapshot = {
            'client_token': client_token,
            'result_profile': result_profile,
            'doc_ref_type': payload.get('doc_ref_type'),
        }
        # S9：结果字段按白名单落审计，避免结论/备注只回显不落库
        result_fields = RESULT_EVENT_FIELDS.get(result_profile)
        if result_fields:
            snapshot['result'] = {
                key: payload.get(key) for key in result_fields
                if not _blank(payload.get(key))}
        # S14：离线回放保留客户端时间（双时间：occurred/created_at 为服务端）
        client_created_at = payload.get('client_created_at')
        if not _blank(client_created_at):
            snapshot.setdefault('result', {})['client_created_at'] = \
                client_created_at
        # S16：证据审计只写白名单，sha256 以附件表为准（不采用客户端值）
        evidence = payload.get('evidence')
        if isinstance(evidence, list) and evidence:
            snapshot.setdefault('result', {})['evidence'] = \
                self._evidence_snapshot(task_id, evidence, client_created_at,
                                        now)
        self.ds.insert('task_events', {
            'task_id': task_id, 'event_type': 'confirm',
            'from_status': from_status, 'to_status': to_status,
            'actor': actor,
            'payload': json.dumps(snapshot, ensure_ascii=False, default=str),
            'doc_ref': client_token, 'occurred_at': now, 'created_at': now})

    def _assert_work_area_warehouse(self, wt: Dict[str, Any],
                                    task_id: Any) -> None:
        """EX-23：WT 派工区所属仓库必须与源/目标库位同仓（SOT-E18）。"""
        work_area_id = wt.get('work_area_id')
        if _blank(work_area_id) or not self._table_exists('work_areas'):
            return
        rows = tenant_scoped_query(self.ds, 
            'SELECT warehouse_id FROM work_areas WHERE id = ?', [work_area_id])
        if not rows:
            raise InventoryError(
                'TASK_WORK_AREA_INVALID', '派工区不存在',
                {'task_id': task_id, 'work_area_id': work_area_id})
        warehouse_id = rows[0].get('warehouse_id')
        if _blank(warehouse_id):
            return
        for key in ('from_location_id', 'to_location_id'):
            location_id = wt.get(key)
            if _blank(location_id):
                continue
            if not self._location_within(location_id, warehouse_id):
                raise InventoryError(
                    'TASK_WORK_AREA_MISMATCH',
                    '派工区仓库与任务库位不一致（EX-23）',
                    {'task_id': task_id, 'work_area_id': work_area_id,
                     'warehouse_id': warehouse_id, key: location_id})

    def _location_within(self, location_id: Any, warehouse_id: Any) -> bool:
        """沿库位父链判断是否落在指定仓（精简库缺父链时只比自身）。"""
        if not self._table_exists('locations'):
            return True
        has_parent = self._column_exists('locations', 'parent_id')
        seen = set()
        current = location_id
        while current not in (None, '') and current not in seen:
            seen.add(current)
            if str(current) == str(warehouse_id):
                return True
            rows = tenant_scoped_query(self.ds, 
                'SELECT parent_id FROM locations WHERE id = ?', [current])
            if not rows:
                return False
            current = rows[0].get('parent_id') if has_parent else None
        return False

    def _resolve_org(self, location_id: Any) -> Any:
        """沿库位父链派生库存组织（SOT-E17：组织归属由库位派生）。"""
        if not self._table_exists('locations'):
            return None
        seen = set()
        current = location_id
        has_parent = self._column_exists('locations', 'parent_id')
        while current not in (None, '') and current not in seen:
            seen.add(current)
            rows = tenant_scoped_query(self.ds, 
                'SELECT org_id%s FROM locations WHERE id = ?'
                % (', parent_id' if has_parent else ''), [current])
            if not rows:
                return None
            if not _blank(rows[0].get('org_id')):
                return rows[0]['org_id']
            current = rows[0].get('parent_id') if has_parent else None
        return None

    # ------------------------------------------------------------------
    # 回写
    # ------------------------------------------------------------------
    def _next_status(self, confirmed: float, planned: Optional[float]) -> str:
        # 非移动类没有计划量（无 WT）：确认即完成（结果已落点）
        if planned is None:
            return 'done'
        if confirmed + 1e-9 >= planned:
            return 'done'
        return 'in_progress'

    def _set_task_status(self, task_id: Any, status: str,
                         actor: Optional[str]) -> None:
        # EX-12：存在 open 异常的任务不得进入 done
        if status == 'done':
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
        self._recompute_operation_status(task_id, actor)

    def _open_exception_count(self, task_id: Any) -> int:
        """EX-12：未处置异常数（open / 待审核 / 已升级）；缺表按 0 处理。"""
        if not self._table_exists('task_exceptions'):
            return 0
        rows = tenant_scoped_query(self.ds, 
            "SELECT COUNT(*) AS n FROM task_exceptions "
            "WHERE task_id = ? "
            "AND status IN ('open', 'pending_review', 'escalated')", [task_id])
        return int(rows[0]['n'] or 0) if rows else 0

    def _recompute_operation_status(self, task_id: Any,
                                    actor: Optional[str] = None) -> None:
        """XD-6：任务状态迁移后同事务重算工序投影（调用方已持有事务）。"""
        rows = tenant_scoped_query(self.ds, 
            'SELECT line_refs, doc_ref_type, doc_ref_id FROM tasks WHERE id = ?',
            [task_id])
        if not rows:
            return
        operation_ids = operation_ids_for_row(rows[0])
        if operation_ids:
            apply_projection(self.ds, 'work_order_operation_status', operation_ids)
            self._maybe_auto_resolve(operation_ids, actor)

    def _maybe_auto_resolve(self, operation_ids: List[Any],
                            actor: Optional[str] = None) -> None:
        """S13：工序全部终态时按参数自动推进服务工单（唯一入口 resolve_event）。

        不直写 ``work_orders.status`` / ``sla_milestones``（R-ST-5/6/7）；
        失败只记日志，不阻断确认主流程（工序投影已同事务完成）。
        """
        try:
            if not self._auto_resolve_enabled():
                return
            placeholders = ','.join('?' for _ in operation_ids)
            ops = tenant_scoped_query(self.ds, 
                'SELECT DISTINCT work_order_id FROM work_order_operations '
                'WHERE id IN (%s)' % placeholders, list(operation_ids))
            for row in ops or ():
                work_order_id = row.get('work_order_id')
                if _blank(work_order_id):
                    continue
                self._auto_resolve_work_order(work_order_id, actor)
        except Exception:  # noqa: BLE001 - 自动完成不得阻断确认
            logger.warning('工单自动完成失败 operations=%s', operation_ids,
                           exc_info=True)

    def _auto_resolve_enabled(self) -> bool:
        """读 ``work_order_auto_resolve``；缺定义 / 缺值按默认开（fail-open）。"""
        from meta.core.control_parameter_service import (
            ControlParameterResolver)
        enabled = ControlParameterResolver(self.ds).resolve(
            PARAM_WORK_ORDER_AUTO_RESOLVE, {})
        return enabled is not False

    def _auto_resolve_work_order(self, work_order_id: Any,
                                 actor: Optional[str]) -> None:
        sql, params = apply_tenant_scope(
            'SELECT id, status, order_type FROM work_orders WHERE id = ?',
            [work_order_id], 'work_orders', data_source=self.ds)
        rows = tenant_scoped_query(self.ds, sql, params)
        if not rows:
            return
        work_order = rows[0]
        if str(work_order.get('order_type') or '') not in SERVICE_ORDER_TYPES:
            return
        if str(work_order.get('status') or '') in SETTLED_WORK_ORDER_STATUSES:
            return
        statuses = [str(row.get('status') or '') for row in tenant_scoped_query(self.ds, 
            'SELECT status FROM work_order_operations WHERE work_order_id = ?',
            [work_order_id])]
        if not statuses or 'completed' not in statuses:
            return
        if not all(status in TERMINAL_OPERATION_STATUSES for status in statuses):
            return
        from meta.services.work_order_service import WorkOrderService
        WorkOrderService(self.ds).resolve_event(
            int(work_order_id), occurred_at=MetaRepository.now(), actor=actor)

    def _refresh_reservation(self, wt: Optional[Dict[str, Any]],
                             actor: Optional[str]) -> None:
        """按执行锚聚合重算预留已核销量；任务完成时关闭余量（P0-T7）。"""
        if not wt or _blank(wt.get('reservation_id')) \
                or not self._table_exists('inventory_reservations'):
            return
        rows = tenant_scoped_query(self.ds, 
            'SELECT COALESCE(SUM(t.qty), 0) AS qty FROM inventory_transactions t '
            'JOIN warehouse_tasks w ON w.task_id = t.source_doc_id '
            'WHERE w.reservation_id = ? AND t.source_doc_type = ? '
            "AND t.direction = 'out' AND t.reversal_of_transaction_id IS NULL "
            'AND t.id NOT IN (SELECT reversal_of_transaction_id '
            'FROM inventory_transactions '
            'WHERE reversal_of_transaction_id IS NOT NULL)',
            [wt.get('reservation_id'), EXEC_DOC_TYPE])
        fulfilled = round(float(rows[0]['qty'] or 0), 6) if rows else 0.0
        res = tenant_scoped_query(self.ds, 
            'SELECT qty_reserved, qty_fulfilled, status, org_id '
            'FROM inventory_reservations WHERE id = ?',
            [wt.get('reservation_id')])
        if not res:
            return
        reserved = float(res[0]['qty_reserved'] or 0)
        current_fulfilled = float(res[0]['qty_fulfilled'] or 0)
        task_done = self._task_done(wt.get('task_id'))
        if task_done:
            status = 'closed'
        elif reserved and fulfilled + 1e-9 >= reserved:
            status = 'fulfilled'
        elif fulfilled > 0:
            status = 'partially_fulfilled'
        else:
            status = res[0]['status']
        # [CAP-04] 预留数量与状态回写统一走预留服务（CAS 单写口），本服务不再直写
        get_hook('inventory.reservation')(self.ds).adjust_quantity(
            wt.get('reservation_id'),
            expected={'qty_fulfilled': res[0]['qty_fulfilled'],
                      'status': res[0]['status']},
            delta=fulfilled - current_fulfilled,
            status=status,
            actor=actor)

    def _task_done(self, task_id: Any) -> bool:
        rows = tenant_scoped_query(self.ds, 'SELECT status FROM tasks WHERE id = ?', [task_id])
        return bool(rows) and rows[0]['status'] == 'done'

    # ------------------------------------------------------------------
    # 异常
    # ------------------------------------------------------------------
    def _write_exception(self, task_id: Any, task: Dict[str, Any],
                         exception: Dict[str, Any], planned: Optional[float],
                         confirmed: float,
                         actor: Optional[str],
                         case_no: Optional[str] = None) -> Any:
        exception_type = str(exception.get('type') or '').strip()
        resolution = str(exception.get('resolution') or '').strip()
        if exception_type not in EXCEPTION_MATRIX:
            raise InventoryError('TASK_EXCEPTION_TYPE_INVALID', '未知异常类型',
                                 {'exception_type': exception_type})
        if resolution not in EXCEPTION_MATRIX[exception_type]:
            raise InventoryError(
                'TASK_EXCEPTION_MATRIX_INVALID', '异常与处置组合不在白名单内',
                {'exception_type': exception_type, 'resolution': resolution})
        case_id = exception.get('case_id')
        # EX-C1/C2：case_id 必填当且仅当 resolution='escalate_case'
        if resolution != 'escalate_case' and not _blank(case_id):
            raise InventoryError(
                'TASK_EXCEPTION_CASE_NOT_ALLOWED',
                '非升级处置不得携带 case_id',
                {'exception_type': exception_type, 'resolution': resolution,
                 'case_id': case_id})
        if not _blank(case_id) and self._table_exists('task_exceptions'):
            hit = tenant_scoped_query(self.ds, 
                'SELECT id FROM task_exceptions WHERE case_id = ?', [case_id])
            if hit:
                raise InventoryError('TASK_EXCEPTION_CASE_DUPLICATE',
                                     '一个异常最多升级为一个案',
                                     {'case_id': case_id,
                                      'exception_id': hit[0]['id']})
        seq = self._next_exception_seq(task_id)
        # B4：先落异常行（open），升级成功后再回写 case_id + escalated
        # v387：manual_review = 待主管处置的独立事实，写 pending_review 而非 resolved，
        #       否则任务 hold 解除后异常会从「待处理」列表消失（方案 §12.3-#6）。
        if resolution == 'manual_review':
            status = 'pending_review'
        elif resolution == 'escalate_case':
            status = 'open'
        else:
            status = 'resolved'
        now = MetaRepository.now()
        pending = status == 'pending_review'
        exception_id = self.ds.insert('task_exceptions', {
            'task_id': task_id, 'seq': seq,
            'exception_type': exception_type, 'status': status,
            'expected_qty': planned, 'actual_qty': confirmed,
            'reason_code': exception.get('reason_code'),
            'resolution': resolution,
            'case_id': None if resolution == 'escalate_case' else case_id,
            'resolved_by': None if pending else actor,
            'resolved_at': None if pending else now,
            'attachment_ref': exception.get('attachment_ref'),
            'note': exception.get('note'), 'created_at': now})
        if resolution == 'escalate_case':
            self._escalate_exception(
                exception_id, case_id=case_id, case_no=case_no, actor=actor)
        return exception_id

    def _next_exception_case_no(self) -> Optional[str]:
        """事务外预取案号；取号失败不阻断（open_case 会给出明确错误）。"""
        try:
            from meta.services.case_service import CaseService
            return CaseService(self.ds).next_case_no(CASE_TYPE_TASK_EXCEPTION)
        except Exception:  # noqa: BLE001 - 案类型未种子 / 序列缺失
            return None

    def _escalate_exception(self, exception_id: Any, case_id: Any = None,
                            case_no: Optional[str] = None,
                            actor: Optional[str] = None) -> Any:
        """升级异常为案（双向互指 + 不重复开案）；调用方已持有事务。"""
        from meta.services.case_service import CaseService

        if not self._table_exists('task_exceptions'):
            raise InventoryError('TASK_EXCEPTION_CASE_INVALID',
                                 'task_exceptions 表不存在')
        sql, params = apply_tenant_scope(
            'SELECT id, task_id FROM task_exceptions WHERE id = ?',
            [exception_id], 'task_exceptions', data_source=self.ds)
        rows = tenant_scoped_query(self.ds, sql, params)
        if not rows:
            raise InventoryError('TASK_EXCEPTION_CASE_INVALID',
                                 '异常不存在: {0!r}'.format(exception_id))
        if not _blank(case_id):
            if not self._table_exists('cases'):
                # 精简 schema（未装案表）：保留 case_id 弱引用行为
                target = case_id
            else:
                cases = tenant_scoped_query(self.ds, 
                    'SELECT id, case_type_code, source_object_type, source_object_id '
                    'FROM cases WHERE id = ?', [case_id])
                if not cases:
                    raise InventoryError('TASK_EXCEPTION_CASE_INVALID',
                                         '升级目标案不存在: {0!r}'.format(case_id))
                case = cases[0]
                if case.get('case_type_code') != CASE_TYPE_TASK_EXCEPTION \
                        or case.get('source_object_type') != SOURCE_TASK_EXCEPTION \
                        or str(case.get('source_object_id')) != str(exception_id):
                    raise InventoryError(
                        'TASK_EXCEPTION_CASE_MISMATCH',
                        '案与异常来源不互指（EX-19 / EX-20）',
                        {'case_id': case_id, 'exception_id': exception_id,
                         'case_source_type': case.get('source_object_type'),
                         'case_source_id': case.get('source_object_id'),
                         'case_type_code': case.get('case_type_code')})
                target = case.get('id')
        else:
            if not self._table_exists('cases'):
                raise InventoryError(
                    'TASK_EXCEPTION_CASE_REQUIRED',
                    '升级处置必须提供 case_id（当前库无案表）',
                    {'exception_id': exception_id})
            hits = tenant_scoped_query(self.ds, 
                "SELECT id FROM cases WHERE source_object_type = ? "
                "AND source_object_id = ? AND case_type_code = ? "
                "AND status <> 'cancelled' ORDER BY id LIMIT 1",
                [SOURCE_TASK_EXCEPTION, str(exception_id),
                 CASE_TYPE_TASK_EXCEPTION])
            if hits:
                target = hits[0]['id']
            else:
                opened = CaseService(self.ds).open_case({
                    'case_type_code': CASE_TYPE_TASK_EXCEPTION,
                    'case_no': case_no,
                    'source_object_type': SOURCE_TASK_EXCEPTION,
                    'source_object_id': str(exception_id),
                    'severity': 'major',
                    'title': '作业异常升级 #{0}'.format(exception_id),
                    'detected_at': MetaRepository.now(),
                }, actor=str(actor or ''), commit=False)
                target = opened.get('id') if isinstance(opened, dict) else opened
        now = MetaRepository.now()
        # 首写语义（COALESCE）用先读后写表达；状态迁移走 task_exception_escalate 声明边。
        repo = MetaRepository(self.ds, 'task_exception')
        current = repo.fetch(exception_id) or {}
        fields = {
            'case_id': target,
            'resolution': 'escalate_case',
            'resolved_by': current.get('resolved_by') or actor,
            'resolved_at': current.get('resolved_at') or now,
        }
        if str(current.get('status') or '') == 'open':
            # task_exceptions 无 updated_at 列（见 generated_schema.sql），
            # 迁移只落状态与处置字段。
            apply_state(self.ds, 'task_exception', 'task_exceptions',
                        'task_exception_escalate', exception_id,
                        extra_fields=fields, updated_at_column=None)
        else:
            repo.update_allowed(exception_id, fields)
        return target

    def escalate_exception(self, exception_id: Any,
                           payload: Optional[Dict[str, Any]] = None,
                           actor: Optional[str] = None) -> Dict[str, Any]:
        """把已落库的 open 异常升级为案；重复调用复用同案（AC-15）。"""
        payload = payload or {}
        rows = tenant_scoped_query(self.ds, 
            'SELECT id, status, case_id FROM task_exceptions WHERE id = ?',
            [exception_id])
        if not rows:
            raise InventoryError('TASK_EXCEPTION_CASE_INVALID',
                                 '异常不存在: {0!r}'.format(exception_id))
        current = rows[0]
        if not _blank(current.get('case_id')):
            return {'exception_id': exception_id,
                    'case_id': current.get('case_id'), 'created': False}
        if current.get('status') not in ('open', 'escalated'):
            raise InventoryError(
                'TASK_EXCEPTION_STATUS_INVALID',
                '异常 {0} 处于 {1}，不允许升级'.format(
                    exception_id, current.get('status')))
        case_id = payload.get('case_id')
        case_no = None
        if _blank(case_id):
            case_no = self._next_exception_case_no()
        with self.ds.transaction():
            target = self._escalate_exception(
                exception_id, case_id=case_id, case_no=case_no, actor=actor)
        return {'exception_id': exception_id, 'case_id': target,
                'created': _blank(case_id) and not _blank(case_no)}

    def report_exception(self, task_id: Any,
                         payload: Optional[Dict[str, Any]] = None,
                         actor: Optional[str] = None) -> Dict[str, Any]:
        """独立异常上报（不移动货物、不产生库存事务）。

        与 `confirm` 内联异常的区别：这里只落 `task_exceptions` + 任务状态 + 事件，
        用于 RF 端「到货发现损坏/错料/空库位」等无法完成确认的场景。

        幂等锚：`task_events(task_id, event_type='exception_report', doc_ref=client_token)`。
        部分唯一索引不覆盖该 event_type，故必须**事务内**先查后写（SQLite 单写者下
        事务外查询会与并发请求交错）。见 SSoT §14 / 方案 13.1-C4。
        """
        payload = payload or {}
        client_token = str(payload.get('client_token') or '').strip()
        if not client_token:
            raise InventoryError('TASK_TOKEN_REQUIRED', '异常上报缺少 client_token')
        exception_type = str(payload.get('type') or '').strip()
        if _blank(exception_type):
            raise InventoryError('TASK_EXCEPTION_TYPE_INVALID', '缺少异常类型',
                                 {'task_id': task_id})
        with self.ds.transaction():
            hit = self._exception_report_event(task_id, client_token)
            if hit:
                return {'task_status': hit.get('to_status'),
                        'exception_id': hit.get('exception_id'),
                        'exception_ids': ([hit.get('exception_id')]
                                          if hit.get('exception_id') else []),
                        'idempotent_replay': True}
            task = self._load_task(task_id)
            if task.get('status') not in CONFIRMABLE_STATUSES:
                raise InventoryError(
                    'TASK_STATUS_INVALID', '任务 %s 处于 %s，不可上报异常'
                    % (task_id, task.get('status')),
                    {'task_id': task_id, 'status': task.get('status')})
            if _blank(task.get('task_kind')):
                raise InventoryError('TASK_NOT_WORK_TASK', '任务不是作业类任务',
                                     {'task_id': task_id})
            wt = self._load_warehouse_task(task_id)
            planned = float(wt['qty']) if wt is not None else None
            confirmed = self._confirmed_qty(task_id)
            actual_qty = payload.get('actual_qty')
            if actual_qty is None:
                actual_qty = confirmed
            prior_status = task.get('status')
            exception_id = self._write_exception(
                task_id, task,
                {'type': exception_type,
                 'resolution': 'manual_review',
                 'reason_code': payload.get('reason_code'),
                 'note': payload.get('note'),
                 'attachment_ref': payload.get('attachment_ref')},
                planned, actual_qty, actor)
            status = self._apply_resolution(
                task_id, task, {'resolution': 'manual_review'},
                prior_status, actor)
            self._append_event(task_id, 'exception_report', prior_status, status,
                               client_token, actor,
                               {'exception_id': exception_id,
                                'exception_type': exception_type,
                                'reason_code': payload.get('reason_code')})
        # 事务提交后广播（旁路投影，失败不阻断）
        self._publish_execution_events(
            task_id,
            {'task_status': status, 'previous_status': prior_status,
             'exception_ids': [exception_id]},
            client_token)
        return {'task_status': status, 'previous_status': prior_status,
                'exception_id': exception_id, 'exception_ids': [exception_id],
                'idempotent_replay': False}

    def _exception_report_event(self, task_id: Any,
                                client_token: str) -> Optional[Dict[str, Any]]:
        """异常上报幂等查询；无表/无行均返回 None。"""
        if not self._table_exists('task_events'):
            return None
        rows = tenant_scoped_query(self.ds, 
            "SELECT to_status, payload FROM task_events WHERE task_id = ? "
            "AND event_type = 'exception_report' AND doc_ref = ? LIMIT 1",
            [task_id, client_token])
        if not rows:
            return None
        detail = {}
        try:
            detail = json.loads(rows[0].get('payload') or '{}')
        except (TypeError, ValueError):
            detail = {}
        return {'to_status': rows[0].get('to_status'),
                'exception_id': detail.get('exception_id')}

    def _append_event(self, task_id: Any, event_type: str,
                      from_status: Any, to_status: Any, client_token: str,
                      actor: Optional[str],
                      payload: Optional[Dict[str, Any]] = None) -> None:
        """写一条任务事件（append-only）；无 task_events 表时静默跳过。"""
        if not self._table_exists('task_events'):
            return
        now = MetaRepository.now()
        snapshot = dict(payload or {})
        snapshot['client_token'] = client_token
        self.ds.insert('task_events', {
            'id': uuid.uuid4().hex,   # task_events.id 无 DB 默认值，必须显式生成
            'task_id': task_id, 'event_type': event_type,
            'from_status': from_status, 'to_status': to_status,
            'actor': actor,
            'payload': json.dumps(snapshot, ensure_ascii=False, default=str),
            'doc_ref': client_token, 'occurred_at': now, 'created_at': now})

    def _next_exception_seq(self, task_id: Any) -> int:
        if not self._table_exists('task_exceptions'):
            return 1
        rows = tenant_scoped_query(self.ds, 
            'SELECT COALESCE(MAX(seq), 0) AS seq FROM task_exceptions '
            'WHERE task_id = ?', [task_id])
        return int(rows[0]['seq'] or 0) + 1 if rows else 1

    def _apply_resolution(self, task_id: Any, task: Dict[str, Any],
                          exception: Dict[str, Any], current: str,
                          actor: Optional[str]) -> str:
        resolution = str(exception.get('resolution') or '')
        if resolution == 'reallocate':
            self._reallocate(task_id, task)
            return 'done'
        status = RESOLUTION_STATUS.get(resolution, current)
        if status != current:
            self._set_task_status(task_id, status, actor)
        return status

    def _reallocate(self, task_id: Any, task: Dict[str, Any]) -> Any:
        """补拣 / 改派：原任务 done，新建同规格任务（origin_key 加 #rN）。"""
        self._set_task_status(task_id, 'done', None)
        suffix = 1
        while True:
            origin_key = '%s#r%s' % (task.get('origin_key') or task_id, suffix)
            if not tenant_scoped_query(self.ds, 'SELECT 1 FROM tasks WHERE origin_key = ?',
                                 [origin_key]):
                break
            suffix += 1
        new_id = uuid.uuid4().hex
        now = MetaRepository.now()
        self.ds.insert('tasks', {
            'id': new_id, 'title': '%s（补做）' % task.get('title'),
            'type': task.get('type') or 'story', 'status': 'ready',
            'priority': task.get('priority') or 'P2',
            'executor_type': task.get('executor_type') or 'human',
            'task_kind': task.get('task_kind'),
            'group_id': task.get('group_id'),
            'group_seq': task.get('group_seq'), 'origin_key': origin_key,
            'created_by': task.get('created_by'),
            'created_at': now, 'updated_at': now})
        wt = self._load_warehouse_task(task_id)
        if wt is not None:
            batch_id = wt.get('batch_id')
            if _blank(batch_id):
                batch_id = self._allocate_reallocate_batch(wt)
            self.ds.insert('warehouse_tasks', {
                'task_id': new_id, 'work_area_id': wt.get('work_area_id'),
                'from_location_id': wt.get('from_location_id'),
                'to_location_id': wt.get('to_location_id'),
                'item_id': wt.get('item_id'), 'uom_id': wt.get('uom_id'),
                'qty': wt.get('qty'), 'base_qty': wt.get('base_qty'),
                'batch_id': batch_id, 'stock_status': wt.get('stock_status'),
                'hu_id': wt.get('hu_id'),
                'reservation_id': wt.get('reservation_id'),
                'wave_id': wt.get('wave_id'),
                'wave_line_id': wt.get('wave_line_id'),
                'created_at': now})
        return new_id

    def _allocate_reallocate_batch(self, wt: Dict[str, Any]) -> Any:
        """P3-3：补做复制时补齐批次快照（单批不足即报错，不静默跨批）。"""
        item_id = int(wt.get('item_id') or 0)
        try:
            qty = float(wt.get('qty') or wt.get('base_qty') or 0)
        except (TypeError, ValueError):
            qty = 0.0
        if not self._item_batch_tracked(item_id) or qty <= 0:
            return None
        org_id = self._org_for_location(wt.get('from_location_id'))
        if not org_id:
            return None
        from meta.services.batch_selection_service import (
            BatchSelectionService,
        )
        try:
            allocations = BatchSelectionService(self.ds).allocate(
                item_id, org_id, qty, single_batch=True)
        except Exception as exc:  # noqa: BLE001 - 统一转库存错误
            raise InventoryError(
                'WAVE_BATCH_ALLOCATION_FAILED', '补做任务未能确定唯一批次',
                {'task_id': wt.get('task_id'), 'item_id': item_id,
                 'qty': qty, 'reason': str(exc)}) from exc
        if len(allocations) != 1:
            raise InventoryError(
                'WAVE_BATCH_ALLOCATION_FAILED', '补做任务必须单批满足数量',
                {'task_id': wt.get('task_id'), 'allocations': allocations})
        return allocations[0].get('batch_id')

    def _item_batch_tracked(self, item_id: int) -> bool:
        if not item_id:
            return False
        try:
            rows = tenant_scoped_query(self.ds, 
                'SELECT batch_tracked FROM items WHERE id = ?', [item_id])
        except Exception:  # noqa: BLE001 - 老库缺列时视为不跟踪
            return False
        return bool(int(rows[0].get('batch_tracked') or 0)) if rows else False

    def _org_for_location(self, location_id: Any) -> int:
        try:
            rows = tenant_scoped_query(self.ds, 
                'SELECT org_id FROM locations WHERE id = ?',
                [int(location_id or 0)])
        except Exception:  # noqa: BLE001 - 无库位表时跳过补批
            return 0
        return int(rows[0].get('org_id') or 0) if rows else 0

    # ------------------------------------------------------------------
    # HU 逆向
    # ------------------------------------------------------------------
    def _reverse_hu_events(self, task_id: Any) -> List[Any]:
        if not self._table_exists('hu_transactions') \
                or not self._column_exists('hu_transactions',
                                           'reversal_of_hu_transaction_id'):
            return []
        rows = tenant_scoped_query(self.ds, 
            'SELECT id FROM hu_transactions WHERE doc_type = ? AND doc_id = ? '
            'AND txn_type = ? AND id NOT IN (SELECT '
            'reversal_of_hu_transaction_id FROM hu_transactions '
            'WHERE reversal_of_hu_transaction_id IS NOT NULL)',
            [EXEC_DOC_TYPE, task_id, 'move'])
        service = HandlingUnitService(self.ds)
        reversed_ids: List[Any] = []
        for row in rows:
            try:
                service.reverse_hu_transaction(row['id'])
                reversed_ids.append(row['id'])
            except Exception as exc:  # noqa: BLE001 - 已发运等场景不阻断数量冲销
                try:
                    HuExceptionService(self.ds).enqueue(
                        stage='reverse', error_code='HU_REVERSE_FAILED',
                        error_message=str(exc), hu_txn_id=row['id'],
                        payload={'doc_type': EXEC_DOC_TYPE, 'doc_id': task_id})
                except Exception:
                    pass
                continue
        return reversed_ids

    # ------------------------------------------------------------------
    # 杂项
    # ------------------------------------------------------------------
    def _summary(self, task_id: Any, wt: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        rows = tenant_scoped_query(self.ds, 'SELECT status FROM tasks WHERE id = ?', [task_id])
        status = rows[0]['status'] if rows else None
        confirmed = self._confirmed_qty(task_id)
        planned = float(wt['qty']) if wt is not None else None
        return {
            'task_status': status,
            'confirmed_qty': confirmed,
            'remaining_qty': (None if planned is None
                              else max(planned - confirmed, 0.0)),
            'transaction_ids': [],
            'exception_ids': [],
            'reversal_ids': [],
            'idempotent_replay': True,
        }

    def _lines_qty(self, lines: Iterable[Dict[str, Any]]) -> float:
        return round(sum(float(line.get('qty') or 0) for line in lines), 6)

    def assert_scan_evidence(self, task_id: Any, payload: Dict[str, Any],
                             *, task: Optional[Dict[str, Any]] = None,
                             wt: Optional[Dict[str, Any]] = None
                             ) -> Dict[str, Any]:
        """RF 扫码证据校验（错料/错批/错库位/过期/冻结硬阻断）。

        语义（「提供即校验」）：
          · payload 无 `scan_evidence` 键 → 直接返回 {}（桌面端零影响）；
          · 有该键 → location_code / item_code 必填，其余按任务是否需要。
        校验顺序固定（AC-M01~M05 依赖）：库位 → 物料 → 批次 → 序列号 → 容器 → 效期 → 冻结。
        序列号仅在物料启用 `serial_tracked` 且提供了证据时校验：
        属于该物料 / 同批不重复 / 数量与确认数量一致。
        返回规范化证据（供调用方并入事件 payload 做审计）。
        """
        evidence = payload.get('scan_evidence')
        if evidence is None:
            return {}
        if not isinstance(evidence, dict):
            raise InventoryError('TASK_SCAN_EVIDENCE_INCOMPLETE',
                                 'scan_evidence 必须为对象',
                                 {'task_id': task_id})
        if task is None:
            task = self._load_task(task_id)
        if wt is None:
            wt = self._load_warehouse_task(task_id)
        if wt is None:
            scan_ctx = SCAN_CONTEXTS.get(str(task.get('doc_ref_type') or ''))
            facts = scan_ctx.load(self, task) if scan_ctx else None
            if facts is None:
                raise InventoryError(
                    'TASK_SCAN_CONTEXT_UNSUPPORTED',
                    '该来源单据没有可用的扫码上下文',
                    {'task_id': task_id, 'doc_ref_type': task.get('doc_ref_type')})
            if not scan_ctx.order and not scan_ctx.required:
                # 服务作业：无扫码校验项，显式证据一律丢弃（不产生影子通过）
                return {}
            ctx = {
                'task_id': task_id, 'evidence': evidence, 'payload': payload,
                'location_id': facts.get('location_id'),
                'item_id': facts.get('item_id'),
                'batch_id': facts.get('batch_id'),
                'hu_id': facts.get('hu_id'),
                'equipment_id': facts.get('equipment_id'),
                'org_location_id': facts.get('org_location_id'),
                'check_expiry': scan_ctx.check_expiry,
                'check_stock': scan_ctx.check_stock,
                'stock_status': facts.get('stock_status'), 'serials': [],
                'location_code': _norm(evidence.get('location_code')),
                'item_code': _norm(evidence.get('item_code')),
                'batch_no': _norm(evidence.get('batch_no')),
                'hu_no': _norm(evidence.get('hu_no')),
                'equipment_code': _norm(evidence.get('equipment_code')),
            }
        else:
            scan_ctx = DEFAULT_SCAN_CONTEXT
            # 主库位 = 源库位优先（取货防错），上架等无源库位时取目标库位
            main_location_id = (
                wt.get('from_location_id')
                if not _blank(wt.get('from_location_id'))
                else wt.get('to_location_id'))
            ctx = {
                'task_id': task_id, 'evidence': evidence, 'payload': payload,
                'location_id': main_location_id, 'item_id': wt.get('item_id'),
                'batch_id': wt.get('batch_id'), 'hu_id': wt.get('hu_id'),
                'equipment_id': None,
                'org_location_id': wt.get('from_location_id'),
                'check_expiry': True, 'check_stock': True,
                'stock_status': wt.get('stock_status'), 'serials': [],
                'location_code': _norm(evidence.get('location_code')),
                'item_code': _norm(evidence.get('item_code')),
                'batch_no': _norm(evidence.get('batch_no')),
                'hu_no': _norm(evidence.get('hu_no')),
                'equipment_code': _norm(evidence.get('equipment_code')),
            }

        missing = [key for key in scan_ctx.required if not ctx.get(key)]
        if missing:
            raise InventoryError(
                'TASK_SCAN_EVIDENCE_INCOMPLETE',
                '扫码证据不完整：缺少 %s' % ', '.join(missing),
                {'task_id': task_id, 'missing': missing,
                 'has_location': bool(ctx.get('location_code')),
                 'has_item': bool(ctx.get('item_code')),
                 'has_equipment': bool(ctx.get('equipment_code'))})

        for key in scan_ctx.order:
            SCAN_VALIDATORS[key](self, ctx)

        # 库存状态（冻结/质检等硬阻断；盘点豁免）
        if (ctx['check_stock'] and not _blank(ctx['stock_status'])
                and str(ctx['stock_status']) != 'unrestricted'):
            raise InventoryError(
                'TASK_STOCK_FROZEN', '库存状态不可用于作业',
                {'task_id': task_id, 'stock_status': ctx['stock_status']})

        serials = ctx['serials']
        result = {'location_code': ctx['location_code'],
                  'item_code': ctx['item_code'],
                  'batch_no': ctx['batch_no'] or None,
                  'hu_no': ctx['hu_no'] or None}
        if ctx.get('equipment_code'):
            result['equipment_code'] = ctx['equipment_code']
        if len(serials) == 1:
            result['serial_no'] = serials[0]
        elif serials:
            result['serial_no_list'] = serials
        return result

    def _count_line_facts(self, task: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """盘点任务对应的盘点行事实；非盘点 doc_ref 或缺失返回 None。"""
        if str(task.get('doc_ref_type') or '') != 'inventory_count_line':
            return None
        line_id = task.get('doc_ref_id')
        if _blank(line_id) or not self._table_exists('inventory_count_lines'):
            return None
        try:
            rows = tenant_scoped_query(self.ds, 
                'SELECT id, item_id, location_id, batch_id '
                'FROM inventory_count_lines WHERE id = ?', [line_id])
        except Exception:  # noqa: BLE001 - 缺表/缺列按无盘点事实
            return None
        return rows[0] if rows else None

    @staticmethod
    def _scan_serials(evidence: Dict[str, Any]) -> List[Any]:
        """收集序列号证据：列表按扫描顺序，单值去重后前置。"""
        refs: List[Any] = []
        raw = evidence.get('serial_no_list')
        if isinstance(raw, list):
            refs.extend(raw)
        elif not _blank(raw):
            refs.append(raw)
        single = evidence.get('serial_no')
        if not _blank(single):
            single_key = _norm(_serial_ref(single))
            if all(_norm(_serial_ref(ref)) != single_key for ref in refs):
                refs.insert(0, single)
        return [ref for ref in refs if not _blank(_serial_ref(ref))]

    @staticmethod
    def _scan_qty(payload: Dict[str, Any]) -> Optional[int]:
        """序列号数量基准：顶层 qty 优先，其次确认行合计。"""
        qty = payload.get('qty')
        if not _blank(qty):
            return int(float(qty))
        lines = payload.get('lines') or []
        if not lines:
            return None
        return int(round(sum(float(line.get('qty') or 0) for line in lines)))

    @staticmethod
    def _attach_scan_serials(payload: Dict[str, Any],
                             lines: List[Dict[str, Any]]) -> None:
        """RF 单行确认：把 scan_evidence 的序列号并入行的 serial_nos。"""
        evidence = payload.get('scan_evidence')
        if not isinstance(evidence, dict) or len(lines) != 1:
            return
        line = lines[0]
        if line.get('serial_nos'):
            return
        serials = WorkExecutionService._scan_serials(evidence)
        if serials:
            line['serial_nos'] = [_norm(_serial_ref(ref)) for ref in serials]

    def _scalar(self, table: str, column: str, row_id: Any) -> Optional[Any]:
        """读取单列；缺表 / 缺列 / 无行一律返回 None（不阻断主流程）。"""
        if _blank(row_id) or not self._table_exists(table):
            return None
        if not self._column_exists(table, column):
            return None
        try:
            rows = tenant_scoped_query(self.ds, 
                'SELECT {0} AS v FROM {1} WHERE id = ?'.format(column, table),
                [row_id])
        except Exception:  # noqa: BLE001 - 辅助字段不可读时降级
            return None
        return rows[0]['v'] if rows else None

    def _assert_serials(self, wt: Optional[Dict[str, Any]],
                        lines: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """A8：序列号数量必须等于确认量，且主档存在、在库、位置正确。

        返回待登记台账的序列行（移动成功后再写 `serial_transactions`）。
        """
        if wt is None or not self._table_exists('items') \
                or not self._column_exists('items', 'serial_tracked'):
            return []
        rows = tenant_scoped_query(self.ds, 
            'SELECT serial_tracked FROM items WHERE id = ?', [wt.get('item_id')])
        if not rows or not rows[0].get('serial_tracked'):
            return []
        resolved: List[Dict[str, Any]] = []
        ledger = self._table_exists('serial_numbers')
        org_id = self._resolve_org(wt.get('from_location_id'))
        from_location = wt.get('from_location_id')
        for line in lines:
            serials = line.get('serial_nos') or []
            if len(serials) != int(float(line.get('qty') or 0)):
                raise InventoryError(
                    'TASK_SERIAL_MISMATCH', '序列号数量与确认数量不一致',
                    {'seq': line.get('seq'), 'qty': line.get('qty'),
                     'serials': len(serials)})
            if not ledger:
                continue
            for ref in serials:
                serial = self._find_serial_row(wt.get('item_id'), org_id, ref)
                if serial is None:
                    raise InventoryError(
                        'TASK_SERIAL_NOT_FOUND', '序列号不存在或不属于该物料/组织',
                        {'seq': line.get('seq'), 'serial_no': str(ref)})
                if serial.get('usage_status') not in ('in_stores', 'issued'):
                    raise InventoryError(
                        'TASK_SERIAL_STATUS_INVALID', '序列号不在可移动状态',
                        {'serial_no': serial.get('serial_no'),
                         'usage_status': serial.get('usage_status')})
                current = serial.get('current_location_id')
                if not _blank(current) \
                        and str(current) != str(from_location):
                    raise InventoryError(
                        'TASK_SERIAL_LOCATION_MISMATCH',
                        '序列号当前位置与任务源库位不一致',
                        {'serial_no': serial.get('serial_no'),
                         'current_location_id': current,
                         'from_location_id': from_location})
                resolved.append({
                    'serial_id': serial.get('id'),
                    'serial_no': serial.get('serial_no'),
                    'seq': int(line.get('seq') or 0),
                    'usage_status': serial.get('usage_status'),
                    'quality_status': serial.get('quality_status'),
                    'batch_id': serial.get('batch_id'),
                })
        return resolved

    def _find_serial_row(self, item_id: Any, org_id: Any,
                         ref: Any) -> Optional[Dict[str, Any]]:
        """按 serial_no 或 id 定位序列号主档（物料 + 组织内）。"""
        if isinstance(ref, dict):
            ref = ref.get('serial_no') or ref.get('id')
        if _blank(ref) or _blank(org_id):
            return None
        rows = tenant_scoped_query(self.ds, 
            'SELECT id, serial_no, usage_status, quality_status, '
            'current_location_id, batch_id FROM serial_numbers '
            'WHERE item_id = ? AND org_id = ? '
            'AND (serial_no = ? OR CAST(id AS TEXT) = ?)',
            [item_id, org_id, str(ref), str(ref)])
        return rows[0] if rows else None

    def _write_serial_moves(self, wt: Dict[str, Any],
                            serial_moves: List[Dict[str, Any]],
                            task: Dict[str, Any],
                            actor: Optional[str],
                            event_key: Optional[str] = None) -> None:
        """移动成功登记序列台账：主档改位置 + transfer_out / transfer_in 两行。

        TS-8：两行事件按 `(seq, 出/入腿)` 桥接本次确认的数量分录
        （`serial_transactions.inventory_transaction_id`），保证序列事件可回溯到
        `inventory_transactions`；纯状态变更仍为空。
        """
        if not serial_moves or not self._table_exists('serial_transactions'):
            return
        from_location = wt.get('from_location_id')
        to_location = wt.get('to_location_id')
        task_id = task.get('id')
        txn_by_line = self._exec_txn_by_line(task_id, event_key)
        now = MetaRepository.now()
        for item in serial_moves:
            serial_id = item.get('serial_id')
            line_id = item.get('seq')
            hit = tenant_scoped_query(self.ds, 
                "SELECT 1 FROM serial_transactions WHERE serial_id = ? "
                "AND txn_type = 'transfer_in' AND doc_type = ? AND doc_id = ? "
                'AND line_id = ?', [serial_id, EXEC_DOC_TYPE, task_id, line_id])
            if hit:
                continue
            self.ds.update('serial_numbers', serial_id, {
                'current_location_id': to_location, 'updated_at': now})
            for txn_type, loc_from, loc_to in (
                    ('transfer_out', from_location, None),
                    ('transfer_in', None, to_location)):
                inv_txn_id = (txn_by_line.get(line_id) or {}).get(
                    'out' if txn_type == 'transfer_out' else 'in')
                self.ds.insert('serial_transactions', {
                    'serial_id': serial_id, 'txn_type': txn_type,
                    'inventory_transaction_id': inv_txn_id,
                    'txn_date': now, 'location_from_id': loc_from,
                    'location_to_id': loc_to,
                    'batch_from_id': item.get('batch_id'),
                    'batch_to_id': item.get('batch_id'),
                    'usage_from': item.get('usage_status'),
                    'usage_to': item.get('usage_status'),
                    'quality_from': item.get('quality_status'),
                    'quality_to': item.get('quality_status'),
                    'doc_type': EXEC_DOC_TYPE, 'doc_id': task_id,
                    'line_id': line_id,
                    'remark': 'task confirm %s' % task_id,
                    'created_by': actor, 'created_at': now})

    def _exec_txn_by_line(self, task_id: Any,
                          event_key: Optional[str]) -> Dict[Any, Dict[str, Any]]:
        """按确认事件键取本次分录，返回 {seq: {'out': txn_id, 'in': txn_id}}。

        `source_line_id` 口径由 `_post_move_pair` 固定为 `seq*10+1/2`，
        据此还原行号与出/入腿，不依赖事务类型字典是否可查。
        """
        if _blank(event_key) or not self._table_exists('inventory_transactions'):
            return {}
        rows = tenant_scoped_query(self.ds, 
            'SELECT id, source_line_id FROM inventory_transactions '
            'WHERE source_doc_type = ? AND source_doc_id = ? '
            'AND source_event_key = ? AND reversal_of_transaction_id IS NULL',
            [EXEC_DOC_TYPE, task_id, event_key])
        mapping: Dict[Any, Dict[str, Any]] = {}
        for row in rows:
            try:
                seq, leg = divmod(int(row.get('source_line_id') or 0), 10)
            except (TypeError, ValueError):
                continue
            mapping.setdefault(seq, {})['out' if leg == 1 else 'in'] = row.get('id')
        return mapping

    def _reverse_serial_moves(self, task_id: Any) -> int:
        """任务冲销：序列主档位置回退 + 追加 adjust 反向事件（不删原记录）。"""
        if not self._table_exists('serial_transactions') \
                or not self._table_exists('serial_numbers'):
            return 0
        sql, params = apply_tenant_scope(
            "SELECT serial_id, line_id, location_to_id, batch_from_id, "
            "usage_to, quality_to FROM serial_transactions "
            "WHERE doc_type = ? AND doc_id = ? AND txn_type = 'transfer_in' "
            'ORDER BY id', [EXEC_DOC_TYPE, task_id], 'serial_transactions',
            data_source=self.ds)
        rows = tenant_scoped_query(self.ds, sql, params)
        now = MetaRepository.now()
        reversed_count = 0
        for row in rows:
            serial_id = row.get('serial_id')
            line_id = row.get('line_id')
            if tenant_scoped_query(self.ds, 
                    "SELECT 1 FROM serial_transactions WHERE serial_id = ? "
                    "AND txn_type = 'adjust' AND doc_type = ? AND doc_id = ? "
                    'AND line_id = ?',
                    [serial_id, EXEC_DOC_TYPE, task_id, line_id]):
                continue
            outs = tenant_scoped_query(self.ds, 
                "SELECT location_from_id FROM serial_transactions "
                "WHERE serial_id = ? AND txn_type = 'transfer_out' "
                'AND doc_type = ? AND doc_id = ? AND line_id = ? '
                'ORDER BY id LIMIT 1',
                [serial_id, EXEC_DOC_TYPE, task_id, line_id])
            origin = outs[0].get('location_from_id') if outs else None
            self.ds.insert('serial_transactions', {
                'serial_id': serial_id, 'txn_type': 'adjust',
                'txn_date': now, 'location_from_id': row.get('location_to_id'),
                'location_to_id': origin,
                'batch_from_id': row.get('batch_from_id'),
                'batch_to_id': row.get('batch_from_id'),
                'usage_from': row.get('usage_to'),
                'usage_to': row.get('usage_to'),
                'quality_from': row.get('quality_to'),
                'quality_to': row.get('quality_to'),
                'doc_type': EXEC_DOC_TYPE, 'doc_id': task_id,
                'line_id': line_id,
                'remark': 'task reversal %s' % task_id, 'created_at': now})
            if not _blank(origin):
                self.ds.update('serial_numbers', serial_id, {
                    'current_location_id': origin, 'updated_at': now})
            reversed_count += 1
        return reversed_count

    def _table_exists(self, name: str) -> bool:
        return table_exists(self.ds, name)

    def _column_exists(self, table: str, column: str) -> bool:
        return column_exists(self.ds, table, column)
