# -*- coding: utf-8 -*-
"""交货单服务 —— B1：交货单头/行状态机与销售订单计划行接线。

依据: docs/superpowers/specs/2026-10-29-so-wave3/spec.md §10.2 / §10.3 / §10.4 / §10.10

口径:
  · 状态机 draft → released → staged → shipped → delivered → closed，
    旁支 cancelled（仅 shipped 之前）。
  · 交货行只挂 delivery 计划行（`schedule_kind='delivery'`，R-DN-0），
    行级冗余 order_line_id / item_id / uom_id 由计划行反查，不一致拒绝。
  · 超交判定 = `qty` > `promised_qty − delivered_qty`（R-DN-1）；
    计划行 `promised_qty` 为空视为不限量（历史数据兜底）。
  · ship confirm 是 `delivered_qty` 的唯一写入口，且**不写** fulfillment_status
    （INV-1：履约派生仍由 sales_order_fulfillment_service 唯一写入）。
  · ship confirm 幂等（R-DN-3）：已 shipped 及之后状态再次调用直接返回，不重复累加。
  · 事务边界由调用方控制（与 SalesOrderFulfillmentService 同构，本服务不自行开事务）。

覆写 `_load_*` / `_write_*` 即可注入测试数据。
"""

import logging
from datetime import datetime
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from meta.core.data_access import atomic
from meta.core.doc_flow_reversal import release_target_edges
from meta.core.fulfillment_qty_materializer import shadow_compare
from meta.core.line_items import LineItems
from meta.core.rollup import sum_by_key
from meta.core.tenant_context import current_tenant_id
from meta.core.tenant_sql_guard import (
    has_tenant_column, tenant_condition, tenant_scoped_execute,
    tenant_scoped_query)
from meta.core.delivery.lifecycle import (
    DLV_TRANSIT_CONFIG_INVALID,
    DeliveryStateError,
    advance_milestone,
    apply_transit_defaults,
    delivery_facts,
)
from meta.core.delivery.posting_policy import shipment_plan
# [跨层收敛 P4 2026-12-03] 状态字面量下沉 L0，供 L0 拦截器复用。
from meta.core.document_status import STATUS_SHIPPED
from meta.core.bo_error import BoDomainError
from meta.core.guard_support import (
    REQUIRE_VALUE, as_decimal_or_raise, is_empty as _blank)
from meta.core.coercion import now_str
from meta.core.metadata_resolver import MetadataResolver
from meta.generated.doc_flow_rules import (
    RULE_ID_SHIPMENT_LINE_TO_ISSUE_TXN,
    RULE_ID_SHIPMENT_LINE_TO_RETURN_IN_TXN,
    RULE_ID_SO_SCHEDULE_TO_SHIPMENT_LINE,
)

logger = logging.getLogger(__name__)


def _header_table() -> str:
    return MetadataResolver.table_name('shipment')


def _line_table() -> str:
    return MetadataResolver.table_name('shipment_line')


def _schedule_table() -> str:
    return MetadataResolver.table_name('sales_order_schedule')


def _order_table() -> str:
    return MetadataResolver.table_name('sales_order')


def _order_line_table() -> str:
    return MetadataResolver.table_name('sales_order_line')


def _org_table() -> str:
    return MetadataResolver.table_name('org')


SCHEDULE_KIND_DELIVERY = 'delivery'
SCHEDULE_PENDING_STATUSES = ('planned', 'confirmed')
SCHEDULE_STATUS_COMPLETED = 'completed'

STATUS_DRAFT = 'draft'
STATUS_RELEASED = 'released'
STATUS_STAGED = 'staged'
STATUS_DELIVERED = 'delivered'
STATUS_CLOSED = 'closed'
STATUS_CANCELLED = 'cancelled'
#: 已发运 / 已签收后的数据错误红冲终态（退货业务走反向交货，不用本状态）
STATUS_REVERSED = 'reversed'

#: 数量汇总保留位数（`rollup` 只做 Decimal 求和，不改变存量精度）
_QTY_DECIMALS = 8

#: 发运出库过账事务类型与 DOC_FLOW 转单规则
ISSUE_TXN_TYPE = 'ISSUE_TO_SHIP'
DOC_FLOW_RULE_ID = RULE_ID_SHIPMENT_LINE_TO_ISSUE_TXN

#: 阶段 5（方案 A）：退货复用交货单，方向由抬头单据类别决定
RETURN_CATEGORY = 'return'
RETURN_TXN_TYPE = 'RETURN_IN'
RETURN_DOC_FLOW_RULE_ID = RULE_ID_SHIPMENT_LINE_TO_RETURN_IN_TXN
TYPE_TABLE = 'type_definitions'

#: 履约行数量影子比对锚点表（`shipment_lines` 是视图，物理行在 delivery_lines）
FULFILLMENT_LINK_TABLE = 'delivery_lines'

#: 销售交货行过滤（与 `shipment_lines` 视图 v302 的 SHIPMENT_FILTER 同源）：
#: 统一库直读物理 `delivery_lines` 时复用，排除采购收货 / 调拨 / 服务等行。
SALES_LINE_FILTER = (
    "delivery_id IN (SELECT d.id FROM deliveries d WHERE "
    "(d.doc_type = 'sales_delivery' OR (d.doc_type = 'sales_return' "
    "AND COALESCE(d.source_doc_type, '') <> 'sales_return')))")

#: 退货交货逆向契约判别键（line_bo + doc_type），方向/事务类型/边规则以契约为真源
REVERSE_LINE_BO = 'shipment_line'
RETURN_DOC_TYPE = 'sales_return'

#: 逆向契约开关（R-RV-0）：与 receipt_service 共用同一个控制参数
REVERSE_MODE_PARAM = 'sales_return_receipt_mode'
REVERSE_MODE_RECEIPT = 'receipt'

#: 可编辑 / 可取消 / 可发运确认的抬头状态集合
EDITABLE_HEADER_STATUSES = (STATUS_DRAFT, STATUS_RELEASED)
CANCELLABLE_HEADER_STATUSES = (STATUS_DRAFT, STATUS_RELEASED)
SHIP_IDEMPOTENT_STATUSES = (STATUS_SHIPPED, STATUS_DELIVERED, STATUS_CLOSED)

#: 行级锁定状态（R-DN-7：禁止改 qty / schedule_id）
LOCKED_LINE_STATUSES = (STATUS_SHIPPED, STATUS_DELIVERED, STATUS_CANCELLED,
                        STATUS_REVERSED)

#: 发运后不可删除的抬头状态（R-DN-8）
UNDELETABLE_HEADER_STATUSES = (STATUS_SHIPPED, STATUS_DELIVERED, STATUS_CLOSED,
                               STATUS_REVERSED)


class ShipmentError(BoDomainError, ValueError):
    """交货单守卫拒绝写入。`field_name` / `rule` 供前端定位字段与规则。"""

    def __init__(self, message: str, field_name: str = '', rule: str = '',
                 *, code: Optional[str] = None, details: Any = None):
        super().__init__(message, code=code, rule=rule,
                         field_name=field_name, details=details)


def _to_decimal(value: Any, field_name: str = 'qty') -> Decimal:
    """数值统一走 Decimal，避免浮点比较把 0.1+0.2 判成超交。"""
    return as_decimal_or_raise(
        value, default=REQUIRE_VALUE, error_cls=ShipmentError,
        message='数量必须是数字', field_name=field_name, rule='DN_QTY_EXCEED')


def _is_unique_conflict(error: Exception) -> bool:
    """唯一索引冲突（外部业务键并发双写兜底）。"""
    text = str(error).lower()
    return 'unique constraint' in text or 'duplicate' in text


def _is_view(ds, table: str) -> bool:
    """`table` 是否为视图（统一库 `shipments` / `shipment_lines` 是兼容视图）。

    INSTEAD OF INSERT 触发器写穿透后 `cursor.lastrowid` 不反映真实新主键
    （连接上残留的是上一次真实写入的行号），视图写完后必须按业务键回查。
    """
    try:
        rows = ds.execute(
            'SELECT type FROM sqlite_master WHERE name = ? LIMIT 1',
            [table]).fetchall()
    except Exception:  # noqa: BLE001 - 非 SQLite / 测试双桩按物理表处理
        return False
    return bool(rows) and str(rows[0][0] or '').lower() == 'view'


class ShipmentService:
    """交货单创建、状态流转与计划行交付量回写。"""

    def __init__(self, data_source, platform_data_source=None):
        self.ds = data_source
        # [P4-R2] 行明细读取统一走 LineItems（表名/父键/序号来自 BO YAML）
        self.lines = LineItems(data_source, 'shipment')
        # 平台库（doc_flow_rule）数据源；单库部署时与 self.ds 相同
        self.platform_ds = platform_data_source

    # ------------------------------------------------------------------ 创建

    def create_shipment(self, header: Dict[str, Any], lines: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
        """创建交货单头 + 行；返回 `{'id', 'delivery_no', 'status'}`。

        行可以为空（草稿允许后补行）；但一旦给行，逐行执行 R-DN-0 / R-DN-1。
        """
        header = dict(header or {})
        order = self._load_order(header.get('order_id'))
        if order is None:
            raise ShipmentError('来源销售订单不存在', field_name='order_id',
                                rule='DN_ORDER_NOT_FOUND')

        normalized = [self._validate_line(line, order) for line in (lines or [])]
        header = self._apply_header_defaults(header, order, normalized)

        now = now_str()
        delivery_no = self.allocate_delivery_no(header, order)
        from meta.services.transport_masterdata_service import (
            TransportMasterdataService)
        carrier_fields = TransportMasterdataService(
            self.ds).resolve_carrier_fields(
                carrier_id=header.get('carrier_id'),
                carrier_name=header.get('carrier_name'))
        row = {
            'delivery_no': delivery_no,
            'order_id': order['id'],
            'ship_from_location_id': header['ship_from_location_id'],
            'ship_to_party_id': header.get('ship_to_party_id'),
            'ship_to_address_text': header['ship_to_address_text'],
            'carrier_name': (carrier_fields.get('carrier_name')
                             if carrier_fields.get('carrier_id') is not None
                             else header.get('carrier_name')),
            'tracking_no': header.get('tracking_no'),
            'waybill_no': header.get('waybill_no'),
            'planned_ship_date': header.get('planned_ship_date'),
            'actual_ship_date': header.get('actual_ship_date'),
            'actual_arrival_date': header.get('actual_arrival_date'),
            'signature_ref': header.get('signature_ref'),
            'status': header.get('status') or STATUS_DRAFT,
            'source': header.get('source') or 'manual',
            'remark': header.get('remark'),
            'created_at': now,
            'updated_at': now,
        }
        if carrier_fields.get('carrier_id') is not None:
            row['carrier_id'] = carrier_fields['carrier_id']
        # 方案 A：退货交货可显式指定单据类型；未给则按来源订单类型类别解释
        if not _blank(header.get('document_type_id')):
            row['document_type_id'] = header['document_type_id']
        # [A2 2026-12-11] 外部业务键：仅建单一次性写入（F-8 immutable），不参与取号。
        external_system = header.get('external_system')
        external_ref = header.get('external_ref')
        if not _blank(external_system):
            row['external_system'] = external_system
        if not _blank(external_ref):
            row['external_ref'] = external_ref
        # [A2 2026-12-11] 统一库 `shipments` 是视图，INSTEAD OF INSERT 触发器直接搬
        # NEW.tenant_id；服务层直调不显式给租户会被写成 NULL 而撞 NOT NULL（v302 起）。
        if has_tenant_column(self.ds, _header_table()):
            row.setdefault('tenant_id', current_tenant_id())
        try:
            delivery_id = self._insert_header(row)
        except Exception as error:  # noqa: BLE001 - 唯一冲突走幂等 / 冲突两分支
            if _blank(external_system) or _blank(external_ref) \
                    or not _is_unique_conflict(error):
                raise
            existing = self._find_by_external_ref(external_system, external_ref)
            if existing is None:
                raise
            return self._idempotent_creation(existing, order, normalized)

        # [T13a] 在途承载模式快照（类型配置 → 单据；显式传参优先）
        apply_transit_defaults(
            self.ds, delivery_id,
            document_type_id=header.get('document_type_id'),
            doc_type=header.get('doc_type') or 'sales_delivery',
            direction='outbound', explicit=header)

        created_lines = []
        for item in normalized:
            line_id = self._insert_line(delivery_id, item, now)
            created_lines.append((item, line_id))
        # DOC_FLOW 阶段 2：销售订单计划行 → 交货行（attach 模式）
        self._write_so_edges(created_lines)

        logger.info('[shipment] created id=%s no=%s lines=%s',
                    delivery_id, delivery_no, len(normalized))
        return {'id': delivery_id, 'delivery_no': delivery_no,
                'status': row['status'], 'order_id': order['id'],
                'line_ids': [item['order_line']['id'] for item in normalized]}

    # ------------------------------------------------------------------ 外部业务键（A2）

    def _find_by_external_ref(self, external_system: Any,
                              external_ref: Any) -> Optional[Dict[str, Any]]:
        """按 `(tenant, external_system, external_ref)` 读既有单（唯一冲突之后才调用）。"""
        scope, scope_params = tenant_condition('deliveries', self.ds)
        where = ' AND ' + scope if scope else ''
        rows = self.ds.query(
            'SELECT id, delivery_no, order_id FROM deliveries '
            'WHERE external_system = ? AND external_ref = ?' + where + ' LIMIT 1',
            [external_system, external_ref] + list(scope_params))
        return rows[0] if rows else None

    def _request_fingerprint(self, order_id: Any,
                             normalized: List[Dict[str, Any]]) -> Tuple:
        """请求指纹：`order_id` + 行多重集 `{(schedule_id, qty)}`。"""
        return (int(order_id or 0),
                tuple(sorted((int(item['schedule']['id']), float(item['qty']))
                             for item in normalized)))

    def _existing_fingerprint(self, existing: Dict[str, Any]) -> Tuple:
        """既有单指纹：`order_id` + 物理表 `delivery_lines` 的 `{(schedule_id, planned_qty)}`。"""
        rows = tenant_scoped_query(
            self.ds,
            'SELECT schedule_id, planned_qty FROM delivery_lines WHERE delivery_id = ?',
            [int(existing['id'])])
        lines = tuple(sorted((int(row['schedule_id']),
                              float(row['planned_qty'] or 0)) for row in rows))
        return (int(existing.get('order_id') or 0), lines)

    def _idempotent_creation(self, existing: Dict[str, Any], order: Dict[str, Any],
                             normalized: List[Dict[str, Any]]) -> Dict[str, Any]:
        """唯一冲突后的幂等/冲突分派：指纹一致纯读返回，不一致抛 `DN_EXTERNAL_REF_CONFLICT`。"""
        if self._existing_fingerprint(existing) != self._request_fingerprint(
                order['id'], normalized):
            raise ShipmentError('外部单号相同但内容不一致', field_name='external_ref',
                                rule='DN_EXTERNAL_REF_CONFLICT')
        logger.info('[shipment] idempotent hit id=%s no=%s',
                    existing['id'], existing['delivery_no'])
        return {'id': int(existing['id']), 'delivery_no': existing['delivery_no'],
                'status': self._view_status(existing['id']),
                'order_id': order['id'], 'line_ids': [], 'idempotent': True}

    def _write_so_edges(self, created_lines) -> None:
        """销售订单计划行 → 交货行（attach 模式，失败降级不阻断）。

        未启用 DOC_FLOW（规则 / 边表缺失）时只告警，不影响建单。
        """
        from meta.core.doc_flow_attach import attach_edge
        for item, line_id in created_lines:
            attach_edge(
                self.ds, self.platform_ds, RULE_ID_SO_SCHEDULE_TO_SHIPMENT_LINE,
                item['schedule']['id'], line_id, float(item['qty']),
                target_item=str(line_id),
                unit=str(item['order_line'].get('uom_id') or ''),
                derived_by='shipment_service')

    # ------------------------------------------------------------------ 状态流转

    def release(self, delivery_id: Any) -> Dict[str, Any]:
        """draft → released（拣货释放）。

        [T4] 统一库写 `released_at` 事实并由 `derive_status` 派生（§12.4）；
        旧库（无 deliveries 物理表）保持视图状态写入。
        """
        header = self._require_header(delivery_id)
        if not self._unified():
            if header['status'] != STATUS_DRAFT:
                raise ShipmentError('仅草稿交货单可释放', field_name='status',
                                    rule='DN_STATE_INVALID')
            return self._legacy_transition(delivery_id, 'release', STATUS_RELEASED,
                                           record=header)
        self._guard_header_transition(header, STATUS_RELEASED, '仅草稿交货单可释放')
        try:
            advance_milestone(self.ds, delivery_id, {'released_at': now_str()},
                              allowed_from=(STATUS_DRAFT,))
        except DeliveryStateError as error:
            raise self._state_error(error, '仅草稿交货单可释放') from error
        return {'id': int(delivery_id), 'status': self._view_status(delivery_id)}

    def stage(self, delivery_id: Any) -> Dict[str, Any]:
        """released → 备货（拣货确认 / 装箱；只写 `staged_at`，不是里程碑状态）。"""
        header = self._require_header(delivery_id)
        if not self._unified():
            if header['status'] != STATUS_RELEASED:
                raise ShipmentError('仅已释放交货单可拣货确认',
                                    field_name='status', rule='DN_STATE_INVALID')
            return self._legacy_transition(delivery_id, 'stage', STATUS_STAGED,
                                           record=header)
        facts = self._facts(delivery_id)
        if not facts.get('released_at') or facts.get('staged_at'):
            raise ShipmentError('仅已释放交货单可拣货确认', field_name='status',
                                rule='DN_STATE_INVALID')
        self._guard_header_transition(header, STATUS_STAGED, '仅已释放交货单可拣货确认')
        try:
            advance_milestone(self.ds, delivery_id, {'staged_at': now_str()},
                              allowed_from=(STATUS_RELEASED,))
        except DeliveryStateError as error:
            raise self._state_error(error, '仅已释放交货单可拣货确认') from error
        return {'id': int(delivery_id), 'status': self._view_status(delivery_id)}

    def ship_confirm(self, delivery_id: Any,
                     actual_ship_date: Optional[str] = None,
                     ship_lines: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
        """staged → shipped：回写计划行 `delivered_qty` + 计划行状态（R-DN-1/3/4）。

        `ship_lines` 为行级实发量（`[{'line_id': 1, 'shipped_qty': 3}]`），
        缺省表示逐行按计划量整单发运；显式给出时才允许短装。

        返回 `{'id', 'status', 'order_id', 'line_ids'}`，调用方据此触发
        `SalesOrderFulfillmentService.recompute_order(order_id)`（INV-1）。
        全部写面在同一事务域内提交或回滚（R-SF-01）。
        """
        with atomic(self.ds):
            return self._ship_confirm_impl(delivery_id, actual_ship_date,
                                           ship_lines)

    def _ship_confirm_impl(self, delivery_id: Any,
                           actual_ship_date: Optional[str] = None,
                           ship_lines: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
        header = self._require_header(delivery_id)
        if not self._unified():
            if header['status'] in SHIP_IDEMPOTENT_STATUSES:
                return {'id': header['id'], 'status': header['status'],
                        'order_id': header['order_id'], 'line_ids': [],
                        'idempotent': True}
            if header['status'] != STATUS_STAGED:
                raise ShipmentError('仅拣货确认后的交货单可发运确认',
                                    field_name='status', rule='DN_STATE_INVALID')
        else:
            facts = self._facts(delivery_id)
            if facts.get('shipped_at'):
                return {'id': header['id'],
                        'status': self._view_status(delivery_id),
                        'order_id': header['order_id'], 'line_ids': [],
                        'idempotent': True}
            if not facts.get('staged_at'):
                raise ShipmentError('仅拣货确认后的交货单可发运确认',
                                    field_name='status', rule='DN_STATE_INVALID')

        lines = self._load_lines(delivery_id)
        if not lines:
            raise ShipmentError('交货单没有任何行，禁止发运确认',
                                field_name='lines', rule='DN_EMPTY')

        # A0：行级实发量归一化（短装）。未给出的行按计划量整行发运；
        # 覆写后的 qty 是本次发运各下游段（计划行回写 / 库存 / 序列号 /
        # 履约核销 / DOC_FLOW 边）的唯一数量口径。
        lines, qty_map = self._normalize_ship_qty(lines, ship_lines)

        # 方案 A：方向由单据类别决定（return → 退货入库；其余正向出库）
        is_return = self._is_return_shipment(delivery_id, header.get('order_id'))

        # R-RV-13：退货订单行必须填写退货原因，否则拒绝发运确认
        if is_return:
            self._assert_return_reasons(header.get('order_id'))

        # P6a §6.1：发运录号前置校验（require_on_issue 时 link 数必须等于实发量）
        # 退货为入库方向，不校验出库序列号；P0.5 边界：退货序列号/HU 回收入库后续补
        if not is_return:
            self._validate_serial_tracking(delivery_id, qty_map)

        try:
            grouped = sum_by_key(
                [line for line in lines if line['status'] != STATUS_CANCELLED],
                'schedule_id', 'qty', decimals=_QTY_DECIMALS)
        except ValueError:
            raise ShipmentError('数量必须是数字', field_name='qty',
                                rule='DN_QTY_EXCEED')

        schedules: Dict[Any, Dict[str, Any]] = {}
        for schedule_id, qty in grouped.items():
            schedule = self._load_schedule(schedule_id)
            if schedule is None or schedule['schedule_kind'] != SCHEDULE_KIND_DELIVERY:
                raise ShipmentError('交货行指向的计划行无效或已删除',
                                    field_name='schedule_id',
                                    rule='DN_SCHEDULE_INVALID')
            self._assert_not_exceed(schedule, qty)
            schedules[schedule_id] = schedule

        now = actual_ship_date or now_str()
        # 退货模式分流（R-RV-0 / T8）：
        #   shipment = 发运确认即入库（现状）；
        #   receipt  = 仅承载在途，由收货单过账 RETURN_IN（不写库存、不写边）。
        if is_return and self._sales_return_receipt_mode() == REVERSE_MODE_RECEIPT:
            issue_txns, inventory_mode = {}, 'deferred'
        elif not is_return and self._transit_inventory(delivery_id):
            # [T13b] inventory 模式：发货库位 → 在途库位（替代 ISSUE_TO_SHIP）
            issue_txns = self._post_transit_ship(header, lines, now)
            inventory_mode = 'posted'
            self._write_issue_edges(
                header, lines, now, issue_txns, is_return=is_return)
        else:
            issue_txns, inventory_mode = self._post_issue_inventory(
                header, lines, now, is_return=is_return)
            self._write_issue_edges(
                header, lines, now, issue_txns, is_return=is_return)

        # 先落状态，再按交货行事实重算计划行（R-SF-05：禁止第二套算术）
        if self._unified():
            # 统一库：逐行写实发量（`shipped_qty` 的唯一生产写入口），
            # 物理表直写，避免依赖 `shipment_lines` 视图的写穿透触发器。
            for line in lines:
                if line.get('status') == STATUS_CANCELLED:
                    continue
                tenant_scoped_execute(
                    self.ds,
                    'UPDATE %s SET status = ?, shipped_qty = ?, updated_at = ? '
                    'WHERE id = ?' % FULFILLMENT_LINK_TABLE,
                    [STATUS_SHIPPED, line['shipped_qty'], now,
                     int(line['id'])])
        else:
            tenant_scoped_execute(
                self.ds,
                'UPDATE %s SET status = ?, updated_at = ? WHERE delivery_id = ? '
                'AND status <> ?' % _line_table(),
                [STATUS_SHIPPED, now, delivery_id, STATUS_CANCELLED])
        if self._unified():
            self._guard_header_transition(
                header, STATUS_SHIPPED, '仅拣货确认后的交货单可发运确认')
            try:
                advance_milestone(self.ds, delivery_id, {'shipped_at': now},
                                  allowed_from=(STATUS_RELEASED,))
            except DeliveryStateError as error:
                raise self._state_error(
                    error, '仅拣货确认后的交货单可发运确认') from error
        else:
            tenant_scoped_execute(
                self.ds,
                'UPDATE %s SET status = ?, actual_ship_date = ?, updated_at = ? '
                'WHERE id = ?' % _header_table(),
                [STATUS_SHIPPED, now, now, delivery_id])
        self._refresh_schedule_delivery(grouped.keys())
        # P1 影子比对：旧事实已落库，只读重算履约行数量对账，不写库、不阻断发运
        self._shadow_fulfillment_qty(delivery_id, 'ship_confirm')

        # 退货入库不推进 HU/序列号出库状态，也不核销履约预留（P0.5 边界）
        if not is_return:
            # P6a-2 §11.5：先按行 hu_no 整箱发运（容器须 sealed，成员号须在库）
            self._ship_hus(delivery_id)
            # P6a §5 register_shipment：校验在库、写 ship 事件与 link、置 shipped。
            # 顺序在 HU 之后：ship_hu 要求成员号 in_stores，register_shipment 再推进到 shipped
            # （同单据已由 ship_hu 置 shipped 的号按幂等跳过，见 §11.15 P1-2）。
            self._register_shipment_serials(lines, delivery_id, issue_txns)

            # INV-2：发运核销需求预留并写 shipment → SO 行 trace（未建表时空操作）。
            self._fulfill_reservations(lines, delivery_id, header.get('order_id'))
        else:
            # [M3 T-17] 退货发运：序列号由 shipped 退回（receipt 模式交收货侧）。
            self._register_return_serials(delivery_id, lines, issue_txns)

        order_line_ids = sorted({int(line['order_line_id']) for line in lines})
        logger.info('[shipment] ship_confirm id=%s schedules=%s', delivery_id,
                    list(grouped.keys()))
        return {'id': header['id'], 'status': STATUS_SHIPPED,
                'order_id': header['order_id'], 'line_ids': order_line_ids,
                'idempotent': False, 'inventory_mode': inventory_mode}

    def _normalize_ship_qty(self, lines: List[Dict[str, Any]],
                            ship_lines: Optional[List[Dict[str, Any]]]):
        """A0：行级实发量归一化，返回 `(lines, {line_id: 实发量})`。

        · 未出现在 `ship_lines` 的行按计划量（视图 `qty` = `planned_qty`）整行发运；
        · `0 < shipped_qty <= planned_qty`，越界拒绝 `DN_SHIP_QTY_EXCEED`；
        · 行必须属于本交货单且未取消，否则 `DN_LINE_NOT_FOUND`；
        · 已挂周转箱（`hu_no`）的行整箱发运，不接受短装
          （`DN_HU_SHORT_SHIP_FORBIDDEN`）。
        """
        by_id: Dict[int, Dict[str, Any]] = {}
        for line in lines:
            try:
                by_id[int(line.get('id'))] = line
            except (TypeError, ValueError):
                continue

        actual: Dict[int, Decimal] = {}
        for raw in ship_lines or []:
            if not isinstance(raw, dict):
                raise ShipmentError('发运行数量格式无效', field_name='ship_lines',
                                    rule='DN_LINE_NOT_FOUND')
            try:
                line_id = int(raw.get('line_id') or raw.get('id') or 0)
            except (TypeError, ValueError):
                line_id = 0
            line = by_id.get(line_id)
            if line is None or line.get('status') == STATUS_CANCELLED:
                raise ShipmentError(
                    '交货行 %s 不属于本交货单或已取消' % line_id,
                    field_name='ship_lines', rule='DN_LINE_NOT_FOUND')
            planned = _to_decimal(line.get('qty'))
            raw_qty = raw.get('shipped_qty')
            if raw_qty is None:
                raw_qty = raw.get('qty')
            qty = _to_decimal(raw_qty, 'shipped_qty')
            if qty <= 0 or qty > planned:
                raise ShipmentError(
                    '发运数量必须大于 0 且不超过计划量（计划 %s）' % planned,
                    field_name='shipped_qty', rule='DN_SHIP_QTY_EXCEED')
            if not _blank(line.get('hu_no')) and qty != planned:
                raise ShipmentError(
                    '周转箱 %s 按整箱发运，不支持短装' % line.get('hu_no'),
                    field_name='shipped_qty',
                    rule='DN_HU_SHORT_SHIP_FORBIDDEN')
            actual[line_id] = qty

        result: Dict[int, float] = {}
        for line in lines:
            try:
                line_id = int(line.get('id'))
            except (TypeError, ValueError):
                continue
            planned = _to_decimal(line.get('qty'))
            qty = actual.get(line_id, planned)
            # 内存覆写：`qty` 保留实发量供下游沿用，计划量另存备查
            line['planned_qty'] = float(planned)
            line['shipped_qty'] = float(qty)
            line['qty'] = float(qty)
            result[line_id] = float(qty)
        return lines, result

    def _sales_return_receipt_mode(self) -> str:
        """读取逆向开关；未配置时回落现状（发运确认即入库）。"""
        try:
            from meta.services.control_parameter_service import (
                ControlParameterResolver)
            value = ControlParameterResolver(self.ds).resolve(
                REVERSE_MODE_PARAM, {})
        except Exception:  # noqa: BLE001 - 参数表缺失时保持现状
            return 'shipment'
        return str(value or '').strip().lower() or 'shipment'

    def _assert_return_reasons(self, order_id: Any) -> None:
        """R-RV-13：退货订单行必须填写 return_reason（列不存在时跳过兼容旧库）。"""
        if _blank(order_id):
            return
        try:
            rows = tenant_scoped_query(
                self.ds,
                'SELECT o.id, COALESCE(t.document_category, \'\') '
                'AS document_category FROM sales_orders o '
                'LEFT JOIN type_definitions t ON t.id = o.document_type_id '
                'WHERE o.id = ?', [order_id])
            if not rows or rows[0].get('document_category') != RETURN_CATEGORY:
                return
            lines = tenant_scoped_query(
                self.ds,
                'SELECT id, return_reason FROM sales_order_lines '
                "WHERE order_id = ? "
                "AND (status IS NULL OR status <> 'cancelled')", [order_id])
        except Exception:  # noqa: BLE001 - 旧库无 return_reason 列
            return
        for line in lines or []:
            if _blank(line.get('return_reason')):
                raise ShipmentError(
                    '退货订单行 id=%s 未填写退货原因，禁止发运确认'
                    % line.get('id'),
                    field_name='return_reason', rule='RV_REASON_REQUIRED')

    def _post_issue_inventory(self, header, lines, now, *,
                              is_return: bool = False):
        """发运库存过账：写入出库（正向）/ 退货入库事务并更新库存余额。

        返回 ``(txn_map, mode)``：``txn_map = {发运行 id: 库存事务 id}``；
        ``mode ∈ {'posted', 'disabled'}``。

        过账开关关闭属过渡期**显式降级**：记 ERROR 日志并返回 `disabled`，
        不写事实边（由调用方在返回体透出 `inventory_mode`）。
        开关开启时 fail-closed：`post()` 被跳过、或任一有效行没有事务 id，
        即抛 ``DN_ISSUE_NOT_POSTED`` 并整体回滚（R-SF-02）。
        段优先级由 StockSegmentService 决定（项目任务 / SO 专用 / 自有）；
        项目任务与销售订单行互斥，避免 INV_SEGMENT_INVALID；
        解析出供应商寄售段直接拒绝（寄售库存禁止销售出库）。

        方案 A：退货交货走 ``RETURN_IN`` / ``direction='in'``，事件键后缀 ``return``，
        与正向 ``ISSUE_TO_SHIP`` / ``ship`` 互不覆盖（同一交货单可各自幂等）。
        """
        from meta.core.inventory_errors import InventoryError
        from meta.services.inventory_guard_service import (
            CONSIGN_SEGMENT_FORBIDDEN, InventoryGuardService)
        from meta.services.inventory_posting_service import InventoryPostingService
        from meta.services.stock_segment_service import (
            SEGMENT_SUPPLIER_CONSIGNMENT, StockSegmentService)

        if not InventoryGuardService(self.ds).posting_enabled():
            logger.error('[shipment] 库存过账开关关闭，发运显式降级无事实边 id=%s',
                         header.get('id'))
            return {}, 'disabled'

        plan = shipment_plan(is_return=is_return)
        contract = self._return_delivery_contract() if is_return else None
        txn_type = (contract or {}).get('txn_type') or plan.txn_type
        direction = (contract or {}).get('direction')
        is_inbound = (direction == 'inbound') if direction else (plan.direction == 'in')
        txn_direction = 'in' if is_inbound else 'out'
        txn_label = '退货入库' if is_inbound else '出库'

        order = self._load_order(header.get('order_id')) or {}
        org_id = int(order.get('org_id') or 0)
        location_id = header.get('ship_from_location_id')
        if not org_id or _blank(location_id):
            raise ShipmentError('发运缺少发货组织或库位，禁止出库过账',
                                field_name='ship_from_location_id',
                                rule='DN_LOCATION_REQUIRED')

        project_id = int(header.get('project_id') or 0)
        segment_service = StockSegmentService(self.ds)

        entries = []
        for line in lines:
            if line.get('status') == STATUS_CANCELLED:
                continue
            qty = float(_to_decimal(line.get('qty')))
            if qty <= 0:
                continue
            task_id = int(line.get('project_task_id') or 0)
            order_line_id = int(line.get('order_line_id') or 0)
            item_id = int(line.get('item_id') or 0)
            entry = {
                'item_id': item_id,
                'uom_id': int(line.get('uom_id') or 0),
                'qty': qty,
                'transaction_type': txn_type,
                'direction': txn_direction,
                'stock_status': 'unrestricted',
                'org_id': org_id,
                'location_id': int(location_id),
                'batch_id': self._resolve_batch_id(line, org_id) or None,
                'source_line_id': line.get('id'),
                'remark': '交货单 %s %s' % (
                    header.get('delivery_no') or '', txn_label),
            }
            # 段解析（互斥优先级）：项目任务 > SO 专用行 > 自有
            flags = segment_service.item_flags(item_id)
            ctx = {'item_id': item_id, 'org_id': org_id}
            if task_id:
                ctx['project_task_id'] = task_id
                if project_id:
                    ctx['project_id'] = project_id
            elif order_line_id and flags['so_segment_enabled']:
                ctx['sales_order_line_id'] = order_line_id
            entry.update(segment_service.resolve_segment(ctx))
            # 寄售库存守卫（spec §7）：供应商寄售段禁止销售出库
            if entry.get('stock_segment_type') == SEGMENT_SUPPLIER_CONSIGNMENT:
                raise ShipmentError(
                    '供应商寄售库存禁止销售出库（仅允许寄售消耗 / 退货 / 转自有）',
                    field_name='inventory', rule=CONSIGN_SEGMENT_FORBIDDEN)
            entries.append(entry)

        if not entries:
            return {}, 'posted'

        source = {
            'source_doc_type': 'shipment',
            'source_doc_id': header.get('id'),
            'source_event_key': 'shipment:%s:%s' % (
                header.get('id'), 'return' if is_return else 'ship'),
            'transaction_date': now,
            'remark': '交货单 %s %s过账' % (
                header.get('delivery_no') or '', txn_label),
        }
        try:
            result = InventoryPostingService(self.ds).post_entries(entries, source)
        except InventoryError as exc:
            raise ShipmentError(exc.message, field_name='inventory',
                                rule=exc.code) from exc
        if result.get('skipped'):
            raise ShipmentError('库存过账被跳过，禁止推进发运状态',
                                field_name='inventory',
                                rule='DN_ISSUE_NOT_POSTED')

        rows = tenant_scoped_query(
            self.ds,
            'SELECT id, source_line_id FROM inventory_transactions '
            'WHERE source_event_key = ?',
            [source['source_event_key']])
        txns = {int(row['source_line_id']): row['id']
                for row in rows if row.get('source_line_id') is not None}
        missing = [
            line.get('id') for line in lines
            if line.get('status') != STATUS_CANCELLED
            and _to_decimal(line.get('qty')) > 0
            and int(line.get('id') or 0) not in txns
        ]
        if missing:
            raise ShipmentError(
                '发运行 %s 未生成库存过账事务，禁止推进发运状态'
                % ', '.join(str(item) for item in missing),
                field_name='inventory', rule='DN_ISSUE_NOT_POSTED')
        return txns, 'posted'

    # ------------------------------------------------------------ 在途段（T13b）

    def _transit_inventory(self, delivery_id: Any) -> bool:
        """单据是否以在途库存承载（`deliveries.transit_mode == 'inventory'`）。"""
        if not self._unified():
            return False
        return str(self._facts(delivery_id).get('transit_mode') or '') == 'inventory'

    def _require_transit_location(self, facts: Dict[str, Any]) -> int:
        location_id = facts.get('transit_location_id')
        if _blank(location_id):
            raise ShipmentError('transit_mode=inventory 但未配置在途库位',
                                field_name='transit_location_id',
                                rule=DLV_TRANSIT_CONFIG_INVALID)
        return int(location_id)

    @staticmethod
    def _line_ship_qty(line: Dict[str, Any]) -> Any:
        """行数量口径：内存覆写（发运段）优先，其次实发量，最后计划量兜底。

        物理行（`delivery_lines`）只有 `planned_qty / shipped_qty`，没有视图别名
        `qty`，因此到货段等在途分录必须按本顺序取值。
        """
        for key in ('qty', 'shipped_qty', 'planned_qty'):
            if line.get(key) is not None:
                return line.get(key)
        return 0

    def _transit_entries(self, header, lines, *, org_id, location_id,
                         direction, label):
        """在途段单侧分录：`direction='out'` 从库位转出，`'in'` 转入库位。

        段口径与 `_post_issue_inventory` 一致（项目任务 > 寄售 > SO 专用 > 自有），
        避免同一物料在普通出库与在途段落到不同库存段。
        """
        from meta.services.stock_segment_service import StockSegmentService

        txn_type = 'TRANSIT_OUT' if direction == 'out' else 'TRANSIT_IN'
        project_id = int(header.get('project_id') or 0)
        owner_party_id = int(header.get('owner_party_id') or 0)
        segment_service = StockSegmentService(self.ds)
        entries = []
        for line in lines:
            if line.get('status') == STATUS_CANCELLED:
                continue
            qty = float(_to_decimal(self._line_ship_qty(line)))
            if qty <= 0:
                continue
            item_id = int(line.get('item_id') or 0)
            flags = segment_service.item_flags(item_id)
            ctx = {'item_id': item_id, 'org_id': org_id}
            task_id = int(line.get('project_task_id') or 0)
            order_line_id = int(line.get('order_line_id') or 0)
            if task_id:
                ctx['project_task_id'] = task_id
                if project_id:
                    ctx['project_id'] = project_id
            elif owner_party_id and flags['consignment_enabled']:
                ctx['owner_party_id'] = owner_party_id
            elif order_line_id and flags['so_segment_enabled']:
                ctx['sales_order_line_id'] = order_line_id
            entry = {
                'item_id': item_id,
                'uom_id': int(line.get('uom_id') or 0),
                'qty': qty,
                'transaction_type': txn_type,
                'direction': direction,
                'stock_status': 'unrestricted',
                'org_id': org_id,
                'location_id': int(location_id),
                'batch_id': self._resolve_batch_id(line, org_id) or None,
                'source_line_id': line.get('id'),
                'remark': '交货单 %s %s' % (
                    header.get('delivery_no') or '', label),
            }
            entry.update(segment_service.resolve_segment(ctx))
            entries.append(entry)
        return entries

    def _post_transit(self, header, lines, *, leg, now, org_id,
                      from_location_id, to_location_id, label):
        """过账在途段；返回 `{行 id: 来源库位出库事务 id}`。

        出 / 入分两次过账（事件键 `...:<leg>` 与 `...:<leg>_in`）：
        `inventory_transactions` 的唯一键是 `(source_event_key, source_line_id)`，
        同一行在同一事件键下只能有一条分录，拆键同时让红冲面可按键精确冲销。
        """
        from meta.core.inventory_errors import InventoryError
        from meta.services.inventory_guard_service import (
            InventoryGuardService)
        from meta.core.posting_stage import post_stage

        if not InventoryGuardService(self.ds).posting_enabled():
            logger.error('[shipment] 库存过账开关关闭，在途段显式降级 id=%s',
                         header.get('id'))
            raise ShipmentError('库存过账开关关闭，禁止在途过账',
                                field_name='inventory',
                                rule='DN_ISSUE_NOT_POSTED')

        base_key = 'shipment:%s:transit:%s' % (header.get('id'), leg)
        txns: Dict[int, Any] = {}
        for direction, location_id, suffix in (
                ('out', from_location_id, ''),
                ('in', to_location_id, '_in')):
            if _blank(location_id):
                continue
            entries = self._transit_entries(
                header, lines, org_id=org_id, location_id=location_id,
                direction=direction, label=label)
            if not entries:
                continue
            event_key = base_key + suffix
            try:
                stage = post_stage(
                    self.ds, doc_type='shipment', doc_id=header.get('id'),
                    stage='transit:%s' % leg, entries=entries,
                    event_key=event_key,
                    source={
                        'transaction_date': now,
                        'remark': '交货单 %s %s过账' % (
                            header.get('delivery_no') or '', label),
                    })
            except InventoryError as exc:
                raise ShipmentError(exc.message, field_name='inventory',
                                    rule=exc.code) from exc
            if stage.skipped:
                raise ShipmentError('在途库存过账被跳过，禁止推进交付状态',
                                    field_name='inventory',
                                    rule='DN_ISSUE_NOT_POSTED')
            if direction != 'out':
                continue
            for line_id, txn_id in stage.txns.items():
                txns.setdefault(int(line_id), txn_id)
        return txns

    def _post_transit_ship(self, header, lines, now):
        """`shipped` 段：发货库位 → 在途库位。"""
        facts = self._facts(header.get('id'))
        transit_location_id = self._require_transit_location(facts)
        from_location_id = header.get('ship_from_location_id')
        order = self._load_order(header.get('order_id')) or {}
        org_id = int(order.get('org_id') or 0)
        if not org_id or _blank(from_location_id):
            raise ShipmentError('在途库存模式缺少发货组织或库位',
                                field_name='ship_from_location_id',
                                rule=DLV_TRANSIT_CONFIG_INVALID)
        return self._post_transit(
            header, lines, leg='ship', now=now, org_id=org_id,
            from_location_id=int(from_location_id),
            to_location_id=transit_location_id, label='在途发出')

    def _post_transit_arrival(self, header, lines, now):
        """`arrived` 段：在途库位 → 外部（出库，不再落到自有库位）。"""
        facts = self._facts(header.get('id'))
        transit_location_id = self._require_transit_location(facts)
        order = self._load_order(header.get('order_id')) or {}
        org_id = int(order.get('org_id') or 0)
        if not org_id:
            raise ShipmentError('在途库存模式缺少发货组织',
                                field_name='org_id',
                                rule=DLV_TRANSIT_CONFIG_INVALID)
        return self._post_transit(
            header, lines, leg='arrive', now=now, org_id=org_id,
            from_location_id=transit_location_id,
            to_location_id=None, label='在途到达')

    def _write_issue_edges(self, header, lines, now, issue_txns, *,
                           is_return: bool = False) -> None:
        """把「发运行 → 库存事务」写成 DOC_FLOW 边（attach 模式，只写事实不建行）。

        未启用 DOC_FLOW（规则不存在/表未建）或当日无库存事务时降级为告警，
        不阻断发运；其他派生失败同样告警，由对账命令发现缺失。

        方案 A：退货交货使用 ``shipment_line_to_return_in_txn``（池 ``inventory_return``），
        与正向 ``shipment_line_to_issue_txn``（池 ``inventory_issue``）分池，避免共用额度。
        """
        if not issue_txns:
            return
        try:
            from meta.core.datasource import get_platform_data_source
            from meta.core.doc_flow_derive_engine import derive
            from meta.core.rule_provider import get_doc_flow_rule as get_rule
        except Exception:  # pragma: no cover - 核心模块缺失时保持发运可用
            logger.warning('[shipment] DOC_FLOW 模块不可用，跳过转单边')
            return

        plan = shipment_plan(is_return=is_return)
        contract = self._return_delivery_contract() if is_return else None
        rule_id = ((contract or {}).get('edge') or {}).get('rule') or plan.rule_id

        platform_ds = self.platform_ds
        if platform_ds is None:
            try:
                platform_ds = get_platform_data_source()
            except Exception:
                platform_ds = self.ds

        try:
            rule = get_rule(platform_ds, rule_id)
        except Exception as exc:
            logger.warning('[shipment] DOC_FLOW 规则表不可读，跳过转单边: %s', exc)
            return
        if rule is None:
            logger.warning('[shipment] DOC_FLOW 规则 %s 未注册，跳过转单边',
                           rule_id)
            return

        for line in lines:
            if line.get('status') == STATUS_CANCELLED:
                continue
            qty = float(_to_decimal(line.get('qty')))
            if qty <= 0:
                continue
            txn_id = issue_txns.get(int(line.get('id') or 0))
            if not txn_id:
                logger.warning('[shipment] 发运行 %s 无库存事务，跳过转单边',
                               line.get('id'))
                continue
            try:
                derive(
                    self.ds, platform_ds, rule_id, line.get('id'),
                    quantity=qty,
                    target_data={
                        'id': int(txn_id),
                        'item': str(line.get('id')),
                        'amount': 0,
                        'unit': str(line.get('uom_id') or ''),
                    },
                    derived_by='shipment_service',
                )
            except Exception as exc:
                logger.warning('[shipment] DOC_FLOW 派生失败 line=%s: %s',
                               line.get('id'), exc)

    def _is_return_shipment(self, delivery_id, order_id) -> bool:
        """判定交货单方向：抬头单据类别（缺省继承来源订单类型类别）为 return 即退货。

        方案 A：退货不是独立对象，方向只落在抬头 `document_category`；两类同时存在
        且不一致时报 ``DN_CATEGORY_MISMATCH``，避免「退货单发正向料」的静默错账。
        类别只做一致性守卫：方向真源是逆向契约 ``return_delivery``，契约未启用时
        fail-closed 抛 ``RV_CONTRACT_DISABLED``（与收货侧同口径）。
        """
        ship_category = self._load_document_category(
            self._column_value(_header_table(), delivery_id, 'document_type_id'))
        order_category = self._load_document_category(
            self._column_value(_order_table(), order_id, 'document_type_id'))
        if ship_category and order_category and ship_category != order_category:
            raise ShipmentError(
                '交货单类型类别（%s）与来源订单类型类别（%s）不一致'
                % (ship_category, order_category),
                field_name='document_type_id', rule='DN_CATEGORY_MISMATCH')
        is_return = (ship_category or order_category) == RETURN_CATEGORY
        if is_return and self._return_delivery_contract() is None:
            raise ShipmentError(
                '退货交货契约未启用（line_bo=%s, doc_type=%s）'
                % (REVERSE_LINE_BO, RETURN_DOC_TYPE),
                field_name='document_type_id', rule='RV_CONTRACT_DISABLED')
        return is_return

    def _return_delivery_contract(self):
        """读取启用中的退货交货逆向契约；未启用 / 读取失败返回 None。"""
        try:
            from meta.services.reverse_policy_service import resolve_reverse_contract
            return resolve_reverse_contract(REVERSE_LINE_BO, RETURN_DOC_TYPE)
        except Exception as exc:  # noqa: BLE001 - 契约表不可读按未启用处理
            logger.warning('[shipment] 逆向契约读取失败: %s', exc)
            return None

    def _load_document_category(self, document_type_id) -> str:
        """读单据类型的 document_category；表/行缺失按 ''（正向）解释。"""
        if _blank(document_type_id):
            return ''
        ds = self.platform_ds
        if ds is None:
            try:
                from meta.core.datasource import get_platform_data_source
                ds = get_platform_data_source()
            except Exception:
                ds = self.ds
        try:
            clause, extra = tenant_condition(TYPE_TABLE, ds)
            sql = 'SELECT document_category FROM %s WHERE id = ?' % TYPE_TABLE
            params = [document_type_id]
            if clause:
                sql += ' AND ' + clause
                params += extra
            rows = ds.query(sql, params)
        except Exception:
            return ''
        if not rows:
            return ''
        return str(rows[0].get('document_category') or '').strip().lower()

    def _column_value(self, table, row_id, column) -> str:
        """容错读单列（旧测试库可能无该列）：缺失/异常一律返回 ''。"""
        if _blank(row_id):
            return ''
        try:
            rows = tenant_scoped_query(
                self.ds,
                'SELECT %s FROM %s WHERE id = ?' % (column, table), [row_id])
        except Exception:
            return ''
        if not rows:
            return ''
        value = rows[0].get(column)
        return '' if _blank(value) else str(value)

    def _resolve_batch_id(self, line, org_id) -> int:
        """解析批次（spec-batch-domain FR-06，唯一解析入口）。

        · 行上已有 batch_id → 直接使用；
        · 非批次物料 → 0（忽略 lot_no）；
        · 批次物料缺 lot_no → BATCH_REQUIRED；
        · 批次物料按 (item_id, org_id, batch_no) 解析，查无 → BATCH_NOT_FOUND；
        · 解析异常不吞，由调用方整体回滚。
        """
        item_id = line.get('item_id')
        if not _blank(line.get('batch_id')):
            return int(line.get('batch_id'))
        if _blank(item_id) or not self._item_batch_tracked(item_id):
            return 0
        lot_no = line.get('lot_no')
        if _blank(lot_no):
            raise ShipmentError(
                '批次物料发运必须填写批号（lot_no）。',
                field_name='lot_no', rule='BATCH_REQUIRED')
        from meta.services.batch_write_service import BatchWriteService
        from meta.services.batch_service import BatchError
        try:
            batch = BatchWriteService(self.ds).resolve(item_id, org_id, lot_no)
        except BatchError as error:
            raise ShipmentError(
                str(error), field_name=error.field_name or 'lot_no',
                rule=error.rule or 'BATCH_NOT_FOUND')
        if not batch:
            raise ShipmentError(
                '批号 %s 在物料 %s 下不存在' % (lot_no, item_id),
                field_name='lot_no', rule='BATCH_NOT_FOUND')
        return int(batch.get('id') or 0)

    def _item_batch_tracked(self, item_id) -> bool:
        if _blank(item_id):
            return False
        try:
            rows = tenant_scoped_query(
                self.ds,
                'SELECT batch_tracked FROM items WHERE id = ?', [item_id])
        except Exception:  # noqa: BLE001 - 精简夹具缺列按非批次处理
            return False
        if not rows:
            return False
        return bool(int(rows[0].get('batch_tracked') or 0))

    def _fulfill_reservations(self, lines, delivery_id, order_id) -> None:
        """发运核销：按 SO 行汇总数量核销预留，并链接 shipment → SO 行 trace。"""
        from meta.services.demand_trace_service import DemandTraceService
        from meta.services.inventory_reservation_service import (
            InventoryReservationService,
        )

        grouped: Dict[int, Decimal] = {}
        for line in lines:
            if line.get('status') == STATUS_CANCELLED:
                continue
            order_line_id = int(line.get('order_line_id') or 0)
            if not order_line_id:
                continue
            grouped[order_line_id] = grouped.get(order_line_id, Decimal('0')) \
                + _to_decimal(line.get('qty'))
        if not grouped:
            return
        reservations = InventoryReservationService(self.ds)
        traces = DemandTraceService(self.ds)
        for order_line_id, qty in grouped.items():
            try:
                reservations.fulfill_by_demand(
                    'sales_order_line', order_line_id, qty)
                traces.link_supply_demand({
                    'supply_object_type': 'shipment',
                    'supply_object_id': int(delivery_id),
                    'supply_line_id': 0,
                    'demand_object_type': 'sales_order_line',
                    'demand_object_id': order_line_id,
                    'demand_line_id': order_line_id,
                    'trace_type': 'reservation',
                    'peg_type': 'soft',
                    'allocated_qty': float(qty),
                    'source_doc_type': 'sales_order',
                    'source_doc_id': order_id,
                })
            except Exception as exc:  # 预留/trace 为附加能力，不阻断发运
                logger.warning('[shipment] 预留核销跳过 order_line=%s: %s',
                               order_line_id, exc)

    def receive(self, delivery_id: Any, signature_ref: Optional[str] = None,
                actual_arrival_date: Optional[str] = None) -> Dict[str, Any]:
        """shipped → delivered（签收，可选环节）。"""
        with atomic(self.ds):
            return self._receive_impl(delivery_id, signature_ref,
                                      actual_arrival_date)

    def _receive_impl(self, delivery_id: Any, signature_ref: Optional[str] = None,
                      actual_arrival_date: Optional[str] = None) -> Dict[str, Any]:
        header = self._require_header(delivery_id)
        if not self._unified():
            if header['status'] == STATUS_DELIVERED:
                return {'id': header['id'], 'status': STATUS_DELIVERED,
                        'idempotent': True}
            if header['status'] != STATUS_SHIPPED:
                raise ShipmentError('仅已发运交货单可签收', field_name='status',
                                    rule='DN_STATE_INVALID')
            now = actual_arrival_date or now_str()
            tenant_scoped_execute(
                self.ds,
                'UPDATE %s SET status = ?, actual_arrival_date = ?, '
                'signature_ref = ?, updated_at = ? WHERE id = ?' % _header_table(),
                [STATUS_DELIVERED, now, signature_ref, now, delivery_id])
        else:
            facts = self._facts(delivery_id)
            if facts.get('arrived_at'):
                return {'id': header['id'],
                        'status': self._view_status(delivery_id),
                        'idempotent': True}
            if not facts.get('shipped_at'):
                raise ShipmentError('仅已发运交货单可签收', field_name='status',
                                    rule='DN_STATE_INVALID')
            now = actual_arrival_date or now_str()
            fields = {'arrived_at': now,
                      'pod_received_at': facts.get('pod_received_at') or now}
            if signature_ref is not None:
                fields['pod_ref'] = signature_ref
            self._guard_header_transition(
                header, STATUS_DELIVERED, '仅已发运交货单可签收')
            try:
                advance_milestone(self.ds, delivery_id, fields,
                                  allowed_from=(STATUS_SHIPPED,))
            except DeliveryStateError as error:
                raise self._state_error(error, '仅已发运交货单可签收') from error
            # [T13b] inventory 模式：在途库位 → 外部（POD 后不再回落自有库位）
            if self._transit_inventory(delivery_id):
                transit_lines = tenant_scoped_query(
                    self.ds,
                    'SELECT * FROM %s WHERE delivery_id = ? AND status <> ?'
                    % FULFILLMENT_LINK_TABLE, [delivery_id, STATUS_CANCELLED])
                self._post_transit_arrival(header, transit_lines, now)
        if self._unified():
            # A0：签收即写到货量（`arrived_qty` 的唯一生产写入口）。
            # 短装行按实发量到货；历史行无实发量时回落计划量。
            tenant_scoped_execute(
                self.ds,
                'UPDATE %s SET status = ?, '
                'arrived_qty = COALESCE(shipped_qty, planned_qty), '
                'updated_at = ? WHERE delivery_id = ? AND status <> ?'
                % FULFILLMENT_LINK_TABLE,
                [STATUS_DELIVERED, now, delivery_id, STATUS_CANCELLED])
        else:
            tenant_scoped_execute(
                self.ds,
                'UPDATE %s SET status = ?, updated_at = ? WHERE delivery_id = ? '
                'AND status <> ?' % _line_table(),
                [STATUS_DELIVERED, now, delivery_id, STATUS_CANCELLED])
        # P1 影子比对：签收后重算到货数量，只读对账
        self._shadow_fulfillment_qty(delivery_id, 'ship_receive')
        return {'id': header['id'],
                'status': self._view_status(delivery_id) if self._unified()
                else STATUS_DELIVERED,
                'idempotent': False}

    def cancel(self, delivery_id: Any) -> Dict[str, Any]:
        """draft / released → cancelled（R-DN-2：shipped 之后不可取消）。"""
        with self.ds.transaction():
            header = self._require_header(delivery_id)
            now = now_str()
            if not self._unified():
                if header['status'] not in CANCELLABLE_HEADER_STATUSES:
                    raise ShipmentError('仅草稿或已释放的交货单可取消',
                                        field_name='status', rule='DN_STATE_INVALID')
                self._legacy_transition(delivery_id, 'cancel', STATUS_CANCELLED,
                                        record=header)
            else:
                facts = self._facts(delivery_id)
                if facts.get('cancelled_at') or facts.get('staged_at') \
                        or facts.get('shipped_at') or facts.get('arrived_at'):
                    raise ShipmentError('仅草稿或已释放的交货单可取消',
                                        field_name='status', rule='DN_STATE_INVALID')
                self._guard_header_transition(
                    header, STATUS_CANCELLED, '仅草稿或已释放的交货单可取消')
                try:
                    advance_milestone(
                        self.ds, delivery_id, {'cancelled_at': now},
                        allowed_from=(STATUS_DRAFT, STATUS_RELEASED))
                except DeliveryStateError as error:
                    raise self._state_error(
                        error, '仅草稿或已释放的交货单可取消') from error
            tenant_scoped_execute(
                self.ds,
                'UPDATE %s SET status = ?, updated_at = ? WHERE delivery_id = ?' % _line_table(),
                [STATUS_CANCELLED, now, delivery_id])
            line_ids = [row['id'] for row in tenant_scoped_query(
                self.ds,
                'SELECT id FROM %s WHERE delivery_id = ?' % _line_table(),
                [header['id']])]
            release_target_edges(self.ds, 'shipment_line', line_ids,
                                 reversed_by='shipment_service.cancel')
            return {'id': header['id'],
                    'status': self._view_status(header['id'])
                    if self._unified() else STATUS_CANCELLED}

    def reverse(self, delivery_id: Any, reason: Optional[str] = None) -> Dict[str, Any]:
        """shipped / delivered → reversed：数据错误红冲（非退货业务）。

        由 ReversalOrchestrator 按 shipment.yaml 声明执行（D4）：库存 REVERSAL →
        （非退货）序列号 / HU / 预留 → 单据边补偿 → 行置 reversed → 计划行重算
        → 订单履约重算，全部写面与抬头推进在同一事务内提交或回滚（R-SF-01）。
        """
        header = self._require_header(delivery_id)
        if not self._unified():
            if header['status'] == STATUS_REVERSED:
                return {'id': header['id'], 'status': STATUS_REVERSED,
                        'order_id': header.get('order_id'), 'idempotent': True}
            if header['status'] not in (STATUS_SHIPPED, STATUS_DELIVERED):
                raise ShipmentError('仅已发运 / 已签收的交货单可冲销',
                                    field_name='status', rule='DN_STATE_INVALID')
        else:
            facts = self._facts(delivery_id)
            if facts.get('reversed_at'):
                return {'id': header['id'], 'status': STATUS_REVERSED,
                        'order_id': header.get('order_id'), 'idempotent': True}
            if not facts.get('shipped_at') and not facts.get('arrived_at'):
                raise ShipmentError('仅已发运 / 已签收的交货单可冲销',
                                    field_name='status', rule='DN_STATE_INVALID')

        lines = self._load_lines(delivery_id)
        is_return = self._is_return_shipment(delivery_id, header.get('order_id'))
        line_ids = [line.get('id') for line in lines
                    if line.get('status') != STATUS_CANCELLED and line.get('id')]

        from meta.core.reversal_orchestrator import ReversalError, execute
        try:
            outcome = execute(
                self.ds, schema_id='shipment', doc_id=header['id'],
                reason=(reason or '').strip(),
                params={'direction': 'return' if is_return else 'standard',
                        'line_ids': line_ids})
        except ReversalError as error:
            raise self._map_reversal_error(error) from error

        return {'id': header['id'], 'status': STATUS_REVERSED,
                'order_id': header.get('order_id'),
                'idempotent': bool(outcome.replay)}

    @staticmethod
    def _map_reversal_error(error) -> 'ShipmentError':
        """编排器错误码 → 交货域错误码。"""
        from meta.core.reversal_orchestrator import to_domain_error
        return to_domain_error(
            error, ShipmentError,
            state_message='仅已发运 / 已签收的交货单可冲销',
            state_rule='DN_STATE_INVALID',
            failed_rule='DN_REVERSE_FAILED',
            field_name_default='status',
            raw_message=True)

    def _shadow_fulfillment_qty(self, delivery_id: Any, reason: str) -> None:
        """P1 影子比对：对本交货单挂载了履约行的交付行重算数量，只读不写。

        锚点走物理表 `delivery_lines`（`shipment_lines` 只是兼容视图，不含
        `fulfillment_line_id`）；老库无该表或未接线时静默跳过。
        """
        try:
            rows = tenant_scoped_query(
                self.ds,
                'SELECT DISTINCT fulfillment_line_id FROM %s '
                'WHERE delivery_id = ? AND fulfillment_line_id IS NOT NULL'
                % FULFILLMENT_LINK_TABLE, [delivery_id])
        except Exception as exc:  # noqa: BLE001 —— 影子阶段不阻断业务
            logger.debug('[shipment] 影子比对跳过 delivery=%s: %s', delivery_id, exc)
            return
        line_ids = [row.get('fulfillment_line_id') for row in rows or []]
        if line_ids:
            shadow_compare(self.ds, line_ids, reason=reason)

    def _refresh_schedule_delivery(self, schedule_ids) -> None:
        """按交货行事实重算计划行交付量（R-SF-05：唯一权威，禁止增量算术）。

        ``delivered_qty = Σ COALESCE(shipped_qty, planned_qty)``（旧库为视图
        ``qty``），仅计 ``shipped / delivered / closed`` 状态的行；冲销后行转
        ``reversed`` 自然退出合计。
        """
        ids: List[int] = []
        for raw in schedule_ids or []:
            try:
                schedule_id = int(raw or 0)
            except (TypeError, ValueError):
                continue
            if schedule_id and schedule_id not in ids:
                ids.append(schedule_id)
        if not ids:
            return

        counted = "'{0}', '{1}', '{2}'".format(
            STATUS_SHIPPED, STATUS_DELIVERED, STATUS_CLOSED)
        if self._unified():
            # A0：实发量口径 `COALESCE(shipped_qty, planned_qty)`（与签收写入口一致），
            # 直读物理行并复用交货面过滤，避免依赖尚未暴露 shipped_qty 的视图。
            line_table = FULFILLMENT_LINK_TABLE
            qty_expr = 'COALESCE(shipped_qty, planned_qty)'
            scope = ' AND ' + SALES_LINE_FILTER
        else:
            line_table = _line_table()
            qty_expr = 'qty'
            scope = ''
        schedule_table = _schedule_table()
        line_cond, line_params = tenant_condition(line_table, self.ds)
        sched_cond, sched_params = tenant_condition(schedule_table, self.ds)
        line_tenant = (' AND ' + line_cond) if line_cond else ''
        delivered_sum = (
            '(SELECT COALESCE(SUM({3}), 0) FROM {0} '
            ' WHERE schedule_id = ?{2}{4} AND status IN ({1}))'.format(
                line_table, counted, line_tenant, qty_expr, scope))
        last_delivery = (
            '(SELECT delivery_id FROM {0} '
            ' WHERE schedule_id = ?{2}{4} AND status IN ({1}) '
            ' ORDER BY id DESC LIMIT 1)'.format(
                line_table, counted, line_tenant, qty_expr, scope))
        now = now_str()
        for schedule_id in ids:
            sql = (
                'UPDATE %s SET delivered_qty = %s, '
                'status = CASE WHEN promised_qty IS NOT NULL '
                '              AND %s >= promised_qty '
                '         THEN ? ELSE ? END, '
                'delivery_id = %s, '
                'updated_at = ? WHERE id = ?' % (
                    schedule_table, delivered_sum, delivered_sum,
                    last_delivery))
            params = (
                ([schedule_id] + line_params)          # delivered_qty 子查询
                + ([schedule_id] + line_params)        # CASE 比较子查询
                + [SCHEDULE_STATUS_COMPLETED, 'confirmed']
                + ([schedule_id] + line_params)        # delivery_id 子查询
                + [now, schedule_id]
            )
            if sched_cond:
                sql += ' AND ' + sched_cond
                params.extend(sched_params)
            self.ds.execute(sql, params)

    def _recompute_order_fulfillment(self, order_id) -> None:
        if _blank(order_id):
            return
        try:
            from meta.services.sales_order_fulfillment_service import (
                SalesOrderFulfillmentService,
            )
            SalesOrderFulfillmentService(self.ds).recompute_order(order_id)
        except Exception as exc:  # noqa: BLE001 - 派生状态失败不阻断红冲
            logger.warning('[shipment] 履约状态重算跳过 order=%s: %s',
                           order_id, exc)

    def _mark_reversed(self, delivery_id, now, reason) -> None:
        header_table = _header_table()
        line_table = _line_table()
        h_cond, h_params = tenant_condition(header_table, self.ds)
        l_cond, l_params = tenant_condition(line_table, self.ds)
        header_sql = (
            'UPDATE %s SET status = ?, reversed_at = ?, reversal_reason = ?, '
            'updated_at = ? WHERE id = ?' % header_table)
        header_params = [STATUS_REVERSED, now, reason, now, delivery_id]
        if h_cond:
            header_sql += ' AND ' + h_cond
            header_params.extend(h_params)
        self.ds.execute(header_sql, header_params)
        line_sql = (
            'UPDATE %s SET status = ?, updated_at = ? WHERE delivery_id = ? '
            'AND status <> ?' % line_table)
        line_params = [STATUS_REVERSED, now, delivery_id, STATUS_CANCELLED]
        if l_cond:
            line_sql += ' AND ' + l_cond
            line_params.extend(l_params)
        self.ds.execute(line_sql, line_params)

    # ------------------------------------------------------------------ 行编辑 / 删除

    def update_line(self, line_id: Any, patch: Dict[str, Any]) -> Dict[str, Any]:
        """编辑交货行（仅 draft / released 抬头；R-DN-7 行锁）。"""
        line = self._require_line(line_id)
        header = self._require_header(line['delivery_id'])

        patch = dict(patch or {})
        # R-DN-7 优先于抬头可编辑判定：已发运行改 qty / schedule_id 报 DN_LINE_LOCKED
        touches_locked = any(key in patch for key in ('qty', 'schedule_id'))
        if touches_locked and line['status'] in LOCKED_LINE_STATUSES:
            raise ShipmentError('已发运 / 已签收的行禁止修改数量或计划行',
                                field_name='qty', rule='DN_LINE_LOCKED')
        if header['status'] not in EDITABLE_HEADER_STATUSES:
            raise ShipmentError('仅草稿或已释放的交货单可编辑行',
                                field_name='status', rule='DN_STATE_INVALID')

        order = self._load_order(header['order_id'])
        merged = dict(line)
        merged.update({k: v for k, v in patch.items()
                       if k in ('schedule_id', 'qty', 'lot_no', 'serial_no')})
        if 'schedule_id' in patch and patch['schedule_id'] != line['schedule_id']:
            # 换计划行时冗余列由新计划行重算，旧值不得参与一致性校验
            merged.pop('order_line_id', None)
        normalized = self._validate_line(merged, order)

        values = {
            'schedule_id': normalized['schedule']['id'],
            'order_line_id': normalized['order_line']['id'],
            'item_id': normalized['order_line'].get('item_id'),
            'uom_id': normalized['order_line'].get('uom_id'),
            'qty': float(normalized['qty']),
            'lot_no': merged.get('lot_no'),
            'serial_no': merged.get('serial_no'),
            'updated_at': now_str(),
        }
        tenant_scoped_execute(
            self.ds,
            'UPDATE %s SET schedule_id = ?, order_line_id = ?, item_id = ?, '
            'uom_id = ?, qty = ?, lot_no = ?, serial_no = ?, updated_at = ? '
            'WHERE id = ?' % _line_table(),
            [values['schedule_id'], values['order_line_id'], values['item_id'],
             values['uom_id'], values['qty'], values['lot_no'],
             values['serial_no'], values['updated_at'], line['id']])
        result = dict(line)
        result.update(values)
        return result

    def validate_new_line(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """校验新建交货行并返回归一化冗余列（供守卫回填）。

        payload 需含 `delivery_id` 与 `schedule_id`；抬头须处于可编辑状态。
        """
        payload = dict(payload or {})
        header = self._require_header(payload.get('delivery_id'))
        if header['status'] not in EDITABLE_HEADER_STATUSES:
            raise ShipmentError('仅草稿或已释放的交货单可新增行',
                                field_name='status', rule='DN_STATE_INVALID')
        order = self._load_order(header['order_id'])
        if order is None:
            raise ShipmentError('来源销售订单不存在', field_name='order_id',
                                rule='DN_ORDER_NOT_FOUND')
        normalized = self._validate_line(payload, order)
        return {
            'schedule_id': normalized['schedule']['id'],
            'order_line_id': normalized['order_line']['id'],
            'item_id': normalized['order_line'].get('item_id'),
            'uom_id': normalized['order_line'].get('uom_id'),
            'qty': float(normalized['qty']),
        }

    def assert_deletable(self, delivery_id: Any) -> None:
        """R-DN-8：已发运 / 已签收单据不可删除（作废走批次 4 反向交货单）。"""
        header = self._require_header(delivery_id)
        if header['status'] in UNDELETABLE_HEADER_STATUSES:
            raise ShipmentError('已发运的交货单不可删除，请用反向交货单冲销',
                                field_name='status', rule='DN_DELETE_FORBIDDEN')

    # ------------------------------------------------------------------ 序列号（P6a）
    def _item_serial_flags(self, item_id: Any) -> Dict[str, Any]:
        if _blank(item_id):
            return {}
        rows = tenant_scoped_query(
            self.ds,
            'SELECT serial_tracked, require_on_issue FROM items WHERE id = ?',
            [item_id])
        return rows[0] if rows else {}

    def _validate_serial_tracking(self, delivery_id: Any,
                                  qty_map: Optional[Dict[int, Any]] = None) -> None:
        """§6.1 发运前置：require_on_issue 时 link 数必须等于实发量。"""
        from meta.services.serial_number_service import (
            SerialNumberError, SerialNumberService, serial_schema_ready,
        )
        if not serial_schema_ready(self.ds):
            return
        try:
            SerialNumberService(self.ds).precheck_shipment(delivery_id, qty_map)
        except SerialNumberError as error:
            raise ShipmentError(str(error),
                                field_name=error.field_name or 'serial_no',
                                rule=error.rule or 'SERIAL_ISSUE_COUNT_MISMATCH')

    def _register_shipment_serials(self, lines: List[Dict[str, Any]],
                                   delivery_id: Any,
                                   txns: Optional[Dict[int, Any]] = None) -> None:
        from meta.services.serial_number_service import serial_schema_ready
        if not serial_schema_ready(self.ds):
            return
        tracked = any(
            self._item_serial_flags(line.get('item_id')).get('serial_tracked')
            for line in lines or []
            if line.get('status') != STATUS_CANCELLED)
        if not tracked:
            return
        from meta.services.serial_number_service import (
            SerialNumberError, SerialNumberService,
        )
        try:
            SerialNumberService(self.ds).register_shipment(delivery_id, txns)
        except SerialNumberError as error:
            raise ShipmentError(str(error),
                                field_name=error.field_name or 'serial_no',
                                rule=error.rule or 'SERIAL_SHIPMENT_REGISTER_FAILED')

    def _register_return_serials(self, delivery_id: Any,
                                 lines: List[Dict[str, Any]],
                                 txns: Optional[Dict[int, Any]] = None) -> None:
        """[M3 T-17] 退货发运：序列号 shipped→returned；receipt 模式交收货侧。"""
        if self._sales_return_receipt_mode() == REVERSE_MODE_RECEIPT:
            return
        from meta.services.serial_number_service import serial_schema_ready
        if not serial_schema_ready(self.ds):
            return
        tracked = any(
            self._item_serial_flags(line.get('item_id')).get('serial_tracked')
            for line in lines or []
            if line.get('status') != STATUS_CANCELLED)
        if not tracked:
            return
        from meta.services.serial_number_service import (
            SerialNumberError, SerialNumberService,
        )
        try:
            SerialNumberService(self.ds).register_sales_return(delivery_id, txns)
        except SerialNumberError as error:
            raise ShipmentError(str(error),
                                field_name=error.field_name or 'serial_no',
                                rule=error.rule or 'SERIAL_RETURN_REGISTER_FAILED')

    def _ship_hus(self, delivery_id: Any) -> None:
        """P6a-2 §11.5：整箱发运；容器必须已密封且成员号在库。"""
        from meta.services.handling_unit_service import hu_schema_ready
        if not hu_schema_ready(self.ds):
            return
        from meta.services.handling_unit_service import (
            HandlingUnitError, HandlingUnitService,
        )
        try:
            HandlingUnitService(self.ds).ship_shipment(delivery_id)
        except HandlingUnitError as error:
            raise ShipmentError(str(error),
                                field_name=error.field_name or 'hu_no',
                                rule=error.rule or 'HU_SHIP_FAILED')

    # ------------------------------------------------------------------ 编号

    def allocate_delivery_no(self, header: Dict[str, Any],
                             order: Dict[str, Any]) -> str:
        """交付单取号（T7：统一走 DocumentNumberService）。

        必须在事务外调用（NumberSequenceEngine 硬约束，R-DN-9）；`create_shipment`
        本身不开事务，调用方若已开事务会在此 fail-closed。
        序列未配置（旧库 / 测试夹具）时回落 `_next_delivery_no` 旧格式，
        保证建单不被编号配置阻塞。
        """
        if not _blank(header.get('delivery_no')):
            return str(header['delivery_no'])
        if not self._numbering_ready():
            return self._next_delivery_no(order)
        if getattr(self.ds, 'in_transaction', False):
            raise ShipmentError('取号必须在事务外执行', field_name='delivery_no',
                                rule='DN_NUMBER_IN_TRANSACTION')

        date = (header.get('actual_ship_date') or header.get('planned_ship_date')
                or order.get('order_date') or now_str())
        from meta.services.document_number_service import (
            DocumentNumberError, DocumentNumberService)
        try:
            number = DocumentNumberService(self.ds).allocate_for(
                'shipment', {'actual_ship_date': date,
                             'document_type_id': header.get('document_type_id')})
        except DocumentNumberError as error:
            logger.warning('[shipment] 交付单取号回落旧格式: %s', error)
            return self._next_delivery_no(order)
        return number or self._next_delivery_no(order)

    def _numbering_ready(self) -> bool:
        """取号依赖的表/列是否就绪（旧库与精简夹具无 number_sequences）。"""
        for table in ('type_definitions', 'number_sequences'):
            checker = getattr(self.ds, 'table_exists', None)
            if callable(checker):
                try:
                    if not checker(table):
                        return False
                    continue
                except Exception:  # noqa: BLE001 - 桩数据源不实现
                    pass
            try:
                clause, extra = tenant_condition(table, self.ds)
                sql = 'SELECT 1 FROM %s' % table
                if clause:
                    sql += ' WHERE ' + clause
                sql += ' LIMIT 1'
                self.ds.query(sql, extra)
            except Exception:  # noqa: BLE001 - 表不存在
                return False
        try:
            self.ds.query(
                'SELECT scope_bo, number_sequence_id FROM type_definitions LIMIT 1')
        except Exception:  # noqa: BLE001 - 旧列结构
            return False
        return True

    def _next_delivery_no(self, order: Dict[str, Any]) -> str:
        """旧格式 `<ORG>-DN-<yyyyMM>-<seq>`（序列未配置时的兼容回落）。"""
        prefix = '%s-DN-%s-' % (self._org_code(order.get('org_id')),
                                self._period(order.get('order_date')))
        rows = tenant_scoped_query(
            self.ds,
            'SELECT delivery_no FROM %s WHERE delivery_no LIKE ? '
            'ORDER BY delivery_no DESC LIMIT 1' % _header_table(),
            [prefix + '%'])
        seq = 1
        if rows:
            tail = str(rows[0].get('delivery_no') or '').rsplit('-', 1)[-1]
            try:
                seq = int(tail) + 1
            except ValueError:
                seq = 1
        return '%s%04d' % (prefix, seq)

    @staticmethod
    def _period(order_date: Any) -> str:
        text = str(order_date or '')[:10]
        if len(text) >= 7 and text[4] == '-':
            return text[:4] + text[5:7]
        return datetime.now().strftime('%Y%m')

    def _org_code(self, org_id: Any) -> str:
        if _blank(org_id):
            return 'ORG'
        rows = tenant_scoped_query(
            self.ds, 'SELECT code FROM %s WHERE id = ?' % _org_table(),
            [org_id])
        code = rows[0].get('code') if rows else None
        return str(code) if not _blank(code) else 'ORG'

    # ------------------------------------------------------------------ 校验

    def _validate_line(self, line: Dict[str, Any],
                       order: Dict[str, Any]) -> Dict[str, Any]:
        """R-DN-0 / R-DN-1 + 冗余列一致性；返回归一化行。"""
        schedule_id = (line or {}).get('schedule_id')
        if _blank(schedule_id):
            raise ShipmentError('交货行必须挂 delivery 计划行',
                                field_name='schedule_id',
                                rule='DN_SCHEDULE_INVALID')
        schedule = self._load_schedule(schedule_id)
        if schedule is None:
            raise ShipmentError('计划行不存在', field_name='schedule_id',
                                rule='DN_SCHEDULE_INVALID')
        if schedule['schedule_kind'] != SCHEDULE_KIND_DELIVERY:
            raise ShipmentError('交货行只能挂 delivery 类计划行',
                                field_name='schedule_id',
                                rule='DN_SCHEDULE_INVALID')
        if schedule['status'] not in SCHEDULE_PENDING_STATUSES:
            raise ShipmentError('计划行状态不可交付（需 planned / confirmed）',
                                field_name='schedule_id',
                                rule='DN_SCHEDULE_INVALID')
        if schedule.get('order_id') != order['id']:
            raise ShipmentError('计划行不属于该交货单的来源订单',
                                field_name='schedule_id',
                                rule='DN_SCHEDULE_INVALID')

        order_line = self._load_order_line(schedule['line_id'])
        if order_line is None:
            raise ShipmentError('计划行对应的订单行不存在',
                                field_name='schedule_id',
                                rule='DN_SCHEDULE_INVALID')
        if not _blank(line.get('order_line_id')) \
                and int(line['order_line_id']) != int(order_line['id']):
            raise ShipmentError('交货行 order_line_id 与计划行反查结果不一致',
                                field_name='order_line_id',
                                rule='DN_SCHEDULE_INVALID')

        qty = _to_decimal(line.get('qty'))
        if qty <= 0:
            raise ShipmentError('交货数量必须大于 0', field_name='qty',
                                rule='DN_QTY_EXCEED')
        self._assert_not_exceed(schedule, qty)

        return {'schedule': schedule, 'order_line': order_line, 'qty': qty,
                'lot_no': line.get('lot_no'), 'serial_no': line.get('serial_no')}

    @staticmethod
    def _assert_not_exceed(schedule: Dict[str, Any], qty: Decimal) -> None:
        promised = schedule.get('promised_qty')
        if _blank(promised):
            return
        remaining = _to_decimal(promised) - _to_decimal(schedule.get('delivered_qty') or 0)
        if qty > remaining:
            raise ShipmentError(
                '交货数量超过计划行剩余可交付量（剩余 %s）' % remaining,
                field_name='qty', rule='DN_QTY_EXCEED')

    # ------------------------------------------------------------------ 默认值

    def _apply_header_defaults(self, header: Dict[str, Any],
                               order: Dict[str, Any],
                               lines: List[Dict[str, Any]]) -> Dict[str, Any]:
        """[DP-10 2026-11-22] 抬头默认值按 YAML `defaults:` 声明解析。

        值来源是「源销售订单 + 计划行」，经 extra_context 传给解析器，
        不写入库字段；解析失败不阻断创建（与声明层其它入口一致）。
        """
        header = self._declared_header_defaults(header, order, lines)
        if _blank(header.get('ship_to_address_text')):
            raise ShipmentError('缺少收货地址快照', field_name='ship_to_address_text',
                                rule='DN_ADDRESS_REQUIRED')
        if _blank(header.get('ship_from_location_id')):
            raise ShipmentError('缺少发货库位', field_name='ship_from_location_id',
                                rule='DN_LOCATION_REQUIRED')
        return header

    def _declared_header_defaults(self, header: Dict[str, Any],
                                  order: Dict[str, Any],
                                  lines: List[Dict[str, Any]]) -> Dict[str, Any]:
        try:
            from meta.core.models import registry, resolve_write_anchor
            from meta.core.defaults_resolver import apply_defaults
            from meta.services import default_resolvers  # noqa: F401 - 注册来源

            meta_obj = registry.get('shipment')
            anchor = (resolve_write_anchor(meta_obj) if meta_obj else None) or meta_obj
            if anchor is None:
                return dict(header)
            return apply_defaults(
                anchor, header, mode='create', data_source=self.ds,
                extra_context={'_source_order': order, '_source_lines': lines})
        except Exception as e:
            logger.warning('[shipment] 默认值声明解析失败（不阻断创建）: %s', e)
            return dict(header)

    # ------------------------------------------------------------------ 持久化

    def _insert_header(self, row: Dict[str, Any]) -> int:
        columns = list(row.keys())
        sql = 'INSERT INTO %s (%s) VALUES (%s)' % (
            _header_table(), ', '.join(columns), ', '.join('?' * len(columns)))
        cursor = self.ds.execute(sql, [row[c] for c in columns])
        new_id = int(getattr(cursor, 'lastrowid', 0) or 0)
        if not new_id or _is_view(self.ds, _header_table()):
            # [阶段二 M3] shipments 已降级为兼容视图 + 写穿透触发器，
            # INSTEAD OF INSERT 不更新 lastrowid（残留的是上一次真实插入的行号），
            # 视图写入后一律按单号回查，避免把旧行号当成新主键。
            rows = tenant_scoped_query(
                self.ds,
                'SELECT id FROM %s WHERE delivery_no = ? ORDER BY id DESC LIMIT 1'
                % _header_table(), [row.get('delivery_no')])
            new_id = int(rows[0]['id']) if rows else 0
        return new_id

    def _insert_line(self, delivery_id: int, item: Dict[str, Any], now: str) -> int:
        # G15 P2：发运行继承订单行的项目任务维度。
        # 注意：当前发运（ship confirm）没有自动库存过账；后续接入出库过账时
        # 必须以 shipment_lines.project_task_id（+ 抬头 project_id）为段维度，
        # 否则会扣错库存段。
        columns = ['delivery_id', 'schedule_id', 'order_line_id', 'item_id',
                   'uom_id', 'qty', 'lot_no', 'serial_no', 'project_task_id',
                   'status', 'created_at', 'updated_at']
        values = [delivery_id, item['schedule']['id'], item['order_line']['id'],
                  item['order_line'].get('item_id'),
                  item['order_line'].get('uom_id'),
                  float(item['qty']), item.get('lot_no'), item.get('serial_no'),
                  int(item['order_line'].get('project_task_id') or 0),
                  STATUS_DRAFT, now, now]
        # 同抬头：视图写穿透触发器直接搬 NEW.tenant_id，须显式带租户。
        if has_tenant_column(self.ds, _line_table()):
            columns.append('tenant_id')
            values.append(current_tenant_id())
        cursor = self.ds.execute(
            'INSERT INTO %s (%s) VALUES (%s)'
            % (_line_table(), ', '.join(columns), ', '.join('?' * len(columns))),
            values)
        new_id = int(getattr(cursor, 'lastrowid', 0) or 0)
        if not new_id or _is_view(self.ds, _line_table()):
            # 同上：视图触发写穿透后 lastrowid 失效，按抬头取最新行。
            rows = tenant_scoped_query(
                self.ds,
                'SELECT id FROM %s WHERE delivery_id = ? ORDER BY id DESC LIMIT 1'
                % _line_table(), [delivery_id])
            new_id = int(rows[0]['id']) if rows else 0
        return new_id

    def _legacy_transition(self, delivery_id: Any, action: str,
                           status: str, record: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """旧库（无 deliveries 物理表）兼容：走声明式迁移（shipment.yaml 单一真源）。

        ``record`` 为调用方已读的抬头快照，避免 apply_state 再查一次（假库/只读夹具
        没有抬头行，重复查询会拿到空状态）。
        """
        from meta.core.state_action import apply_state

        apply_state(self.ds, 'shipment', _header_table(), action, delivery_id,
                    record=record, audit=False)
        return {'id': int(delivery_id), 'status': status}

    def _unified(self) -> bool:
        """是否统一交付物理库（有 deliveries 表）；旧库/夹具走兼容分支。"""
        cached = getattr(self, '_unified_cache', None)
        if cached is None:
            try:
                tenant_scoped_query(self.ds, 'SELECT 1 FROM deliveries LIMIT 1')
                cached = True
            except Exception:  # noqa: BLE001 - 旧库/夹具无 deliveries
                cached = False
            self._unified_cache = cached
        return cached

    def _facts(self, delivery_id: Any) -> Dict[str, Any]:
        """物理交付头事实（时间戳 / 方向 / 单类型），视图行不含这些列。"""
        facts = delivery_facts(self.ds, delivery_id)
        if facts is None:
            raise ShipmentError('交货单不存在', field_name='id',
                                rule='DN_NOT_FOUND')
        return facts

    def _view_status(self, delivery_id: Any) -> str:
        """回查兼容视图状态（旧字符串只从视图映射读取）。"""
        rows = tenant_scoped_query(
            self.ds,
            'SELECT status FROM %s WHERE id = ?' % _header_table(), [delivery_id])
        return str(rows[0].get('status')) if rows else ''

    @staticmethod
    def _state_error(error: DeliveryStateError, message: str) -> 'ShipmentError':
        return ShipmentError(message, field_name='status', rule='DN_STATE_INVALID')

    def _guard_header_transition(self, header: Dict[str, Any], target: str,
                                 message: str) -> None:
        """按 shipment.yaml 声明的 header 状态边校验（R1 收敛）。

        里程碑事实（released_at / staged_at / shipped_at / arrived_at）仍由
        `delivery/lifecycle.py:advance_milestone` 负责，二者并存（spec §5.1）。
        """
        from meta.core.exceptions import StateMachineViolationError
        from meta.core.state_machine_guard import check_declared_state_transition
        from meta.services.state_rule_meta import get_meta_object

        try:
            check_declared_state_transition(
                get_meta_object('shipment'),
                {'id': header.get('id'), 'status': header.get('status')},
                {'status': target})
        except StateMachineViolationError as error:
            raise ShipmentError(message, field_name='status',
                                rule='DN_STATE_INVALID') from error

    # ------------------------------------------------------------------ 读取

    def _load_order(self, order_id: Any) -> Optional[Dict[str, Any]]:
        if _blank(order_id):
            return None
        rows = tenant_scoped_query(
            self.ds,
            'SELECT id, order_no, org_id, order_date, status, '
            'ship_to_party_id, ship_to_address_text FROM %s WHERE id = ?' % _order_table(),
            [order_id])
        return rows[0] if rows else None

    def _load_schedule(self, schedule_id: Any) -> Optional[Dict[str, Any]]:
        if _blank(schedule_id):
            return None
        rows = tenant_scoped_query(
            self.ds,
            'SELECT id, order_id, line_id, schedule_kind, plant_location_id, '
            'promised_date, promised_qty, status, '
            'COALESCE(delivered_qty, 0) AS delivered_qty '
            'FROM %s WHERE id = ?' % _schedule_table(), [schedule_id])
        return rows[0] if rows else None

    def _load_order_line(self, line_id: Any) -> Optional[Dict[str, Any]]:
        if _blank(line_id):
            return None
        # G15 P2：整行读取，兼容未加 project_task_id 的旧库/测试库；
        # 需要时取 order_line['project_task_id']（缺省视为 0）。
        rows = tenant_scoped_query(
            self.ds,
            'SELECT * FROM %s WHERE id = ?' % _order_line_table(), [line_id])
        return rows[0] if rows else None

    def _require_header(self, delivery_id: Any) -> Dict[str, Any]:
        if _blank(delivery_id):
            raise ShipmentError('交货单 ID 不能为空', field_name='id',
                                rule='DN_NOT_FOUND')
        # 整行读取：兼容旧库缺 project_id / owner_party_id 列
        rows = tenant_scoped_query(
            self.ds,
            'SELECT * FROM %s WHERE id = ?' % _header_table(), [delivery_id])
        if not rows:
            raise ShipmentError('交货单不存在', field_name='id',
                                rule='DN_NOT_FOUND')
        return rows[0]

    def _load_lines(self, delivery_id: Any) -> List[Dict[str, Any]]:
        # 整行读取：兼容旧库缺 project_task_id 列
        return self.lines.load(delivery_id)

    def _require_line(self, line_id: Any) -> Dict[str, Any]:
        line = self.lines.load_one(
            line_id,
            columns=('id, delivery_id, schedule_id, order_line_id, item_id, '
                     'uom_id, qty, lot_no, serial_no, status'))
        if not line:
            raise ShipmentError('交货行不存在', field_name='id', rule='DN_NOT_FOUND')
        return line
