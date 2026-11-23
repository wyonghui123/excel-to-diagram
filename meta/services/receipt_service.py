# -*- coding: utf-8 -*-
"""收货单服务 —— 草稿创建、过账、取消、整单红冲。

依据: docs/specs/spec-receipt-object-model-2026-11-01.md
      §3 / §4 对象模型 · §5.3 不变量 R-RC-0~18 · §6 过账 6 步 · §6.1 分配拆分
      · §7 整单红冲

口径:
  · 唯一写入口：计划行 `received_qty`（净收）/ `rejected_qty`（拒收）只由本服务
    过账与红冲回写；PO `fulfillment_status` **只调用**
    `PurchaseOrderFulfillmentService.recompute_order` 派生（INV-1），本服务禁止直写。
  · `received_qty` = 净收（≈ Oracle ACCEPTED），`rejected_qty` 独立累加，两者不混算
    （R-RC-18）。
  · 超收用「条件 UPDATE 原子累加」判定，`rowcount = 0` 即拒绝（R-RC-5 禁止先查后写）；
    容差来自控制参数 `receipt_over_tolerance_percent`（百分数，0 = 不允许超收）。
  · 需求分配：标准单按「PO 分配剩余量占比」拆分（§6.1）；红字单按原单分配逐行取负
    （§7）。PO 分配与收货分配分段计数，不相加（§6.2）。
  · 整单红冲 = 新建红字单（`document_category='return'`）并自动过账，红字行数量
    保持正数、净量贡献为负；原单全部冲销后置 `reversed`（§7）。
  · 取号必须在事务之外（R-RC-8 / 编号引擎硬约束）。事务边界由调用方控制：
    BO Action 用 `framework.transaction()` 包住 `post` / `cancel`，本服务不自行提交。
  · 来源分两支：`purchase_order`（计划行 / 分配 / PO 履约）与 `transfer_order`
    （调拨行发运余量 / TO 收货回写）；TO 来源不写 `purchase_order_schedules`、
    不调 PO 履约服务。

覆写 `_load_*` / `_insert_*` 即可注入测试数据。
"""

import logging
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional

from meta.core.doc_flow_reversal import release_target_edges
from meta.core.doc_flow_schema import POOL_AP_MATCH
from meta.core.tenant_sql_guard import apply_tenant_scope, tenant_condition
from meta.core.delivery.lifecycle import (
    DeliveryStateError,
    advance_milestone,
    apply_transit_defaults,
    delivery_facts,
    load_type_config,
    table_columns,
)
from meta.core.delivery.posting_policy import receipt_plan

logger = logging.getLogger(__name__)


def _table_name(entity: str, fallback: str) -> str:
    """表名走元模型 SSOT；未声明时回退字面量。"""
    from meta.core.metadata_resolver import MetadataResolver
    return MetadataResolver.get_table_name(entity) or fallback


def _header_table() -> str:
    return _table_name('receipt', 'receipts')


def _line_table() -> str:
    return _table_name('receipt_line', 'receipt_lines')


# [阶段二 M2 2026-11-19] 统一交付物理模型：读走 receipts / receipt_lines
# 兼容视图（旧列名不变），写只落 deliveries / delivery_lines（禁双写）。
def _write_header_table() -> str:
    return _table_name('delivery', 'deliveries')


def _write_line_table() -> str:
    return _table_name('delivery_line', 'delivery_lines')


def _schedule_table() -> str:
    return _table_name('purchase_order_schedule', 'purchase_order_schedules')


def _order_table() -> str:
    return _table_name('purchase_order', 'purchase_orders')


def _order_line_table() -> str:
    return _table_name('purchase_order_line', 'purchase_order_lines')


def _allocation_table() -> str:
    return _table_name('demand_allocation', 'demand_allocations')


def _type_table() -> str:
    return _table_name('type_definition', 'type_definitions')


def _location_table() -> str:
    return _table_name('location', 'locations')


def _party_relation_table() -> str:
    return _table_name('party_relation', 'party_relations')


def _param_table() -> str:
    return _table_name('control_parameter_def', 'control_parameter_defs')


def _param_value_table() -> str:
    return _table_name('control_parameter_value', 'control_parameter_values')


def _org_table() -> str:
    return _table_name('org', 'orgs')


def _org_function_table() -> str:
    return _table_name('org_function', 'org_functions')


FUNCTION_INVENTORY = 'inventory'

SOURCE_PURCHASE_ORDER = 'purchase_order'
SOURCE_TRANSFER_ORDER = 'transfer_order'
SOURCE_WORK_ORDER = 'work_order'
SOURCE_UNORDERED = 'unordered'
SOURCE_SUPPORTED = (SOURCE_PURCHASE_ORDER, SOURCE_TRANSFER_ORDER)

#: 逆向契约开关（R-RV-0）：shipment = 发运确认即入库（现状）；receipt = 收货单入库
REVERSE_MODE_PARAM = 'sales_return_receipt_mode'
REVERSE_MODE_SHIPMENT = 'shipment'
REVERSE_MODE_RECEIPT = 'receipt'

#: 无单收货：组织参数与物料开关双开才允许（对标 Oracle）
UNORDERED_PARAM = 'allow_unordered_receipt'
UNORDERED_TXN_TYPE = 'RCV_UNORDERED'
UNORDERED_REASONS = ('found_stock', 'supplier_gift', 'sample',
                     'consignment_return', 'repair_return', 'correction',
                     'other')

DOC_CATEGORY_STANDARD = 'standard'
DOC_CATEGORY_RETURN = 'return'
DOC_CATEGORY_RED = 'red'
DOC_CATEGORIES = (DOC_CATEGORY_STANDARD, DOC_CATEGORY_RETURN, DOC_CATEGORY_RED)

#: 收货单据类别 → 统一交付 (doc_type, direction, title_transfer_point)
#: 单一映射：入库写入口与逆向契约装配共用，禁止两处各写一遍
DELIVERY_KIND_BY_CATEGORY = {
    DOC_CATEGORY_RETURN: ('purchase_return', 'outbound', 'departure'),
}

#: 契约 direction → 库存方向 token
INVENTORY_DIRECTION_BY_CONTRACT = {
    'inbound': 'in', 'outbound': 'out', 'reverse': 'in',
}

#: 入库移动类型与边规则（红冲时方向由库存原语自动翻转）
INBOUND_EDGE_RULE = 'receipt_line_to_inventory_txn'

STATUS_DRAFT = 'draft'
STATUS_POSTED = 'posted'
STATUS_REVERSED = 'reversed'
STATUS_CANCELLED = 'cancelled'

#: 计划行类型（值域真源：meta/schemas/purchase_order_schedule.yaml enum_values）
SCHEDULE_KIND_DELIVERY = 'delivery'
SCHEDULE_KIND_SERVICE = 'service'
SCHEDULE_KIND_ALLOWED = (SCHEDULE_KIND_DELIVERY, SCHEDULE_KIND_SERVICE)
SCHEDULE_PENDING_STATUSES = ('planned', 'confirmed')
SCHEDULE_STATUS_COMPLETED = 'completed'
COMPLETION_SOURCE_RECEIPT = 'receipt'
COMPLETION_SOURCE_SHORT_CLOSE = 'short_close'

REJECTION_DISPOSITIONS = ('return_to_supplier', 'concession', 'scrap', 'rework')

TOLERANCE_PARAM = 'receipt_over_tolerance_percent'

#: [QUALITY 2026-11-22] 检验触发策略（§17.11.5）：inherit / force_on / force_off
INSPECTION_MODE_PARAM = 'quality.inspection.mode'

#: 已过账后不可删除的抬头状态（R-RC-13）
UNDELETABLE_STATUSES = (STATUS_POSTED, STATUS_REVERSED)

_Q4 = Decimal('0.0001')


class ReceiptError(ValueError):
    """收货守卫拒绝写入。`field_name` / `rule` 供前端定位字段与规则。"""

    def __init__(self, message: str, field_name: str = '', rule: str = ''):
        super().__init__(message)
        self.message = message
        self.field_name = field_name
        self.rule = rule


def _now() -> str:
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def _blank(value: Any) -> bool:
    return value is None or value == ''


def _truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    return str(value or '').strip().lower() in ('1', 'true', 'yes', 'on')


def _dec(value: Any, field_name: str = 'qty') -> Decimal:
    """数量统一走 Decimal，避免浮点比较把 0.1+0.2 判成超收。"""
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ReceiptError('数量必须是数字', field_name=field_name,
                           rule='RC_QTY_INVALID')


def _q4(value: Decimal) -> Decimal:
    return value.quantize(_Q4)


class ReceiptService:
    """收货单创建、过账、取消与整单红冲。"""

    def __init__(self, data_source=None, platform_data_source=None):
        self._ds = data_source
        # 平台库（doc_flow_rule）；单库部署时与 self.ds 相同
        self._platform_ds = platform_data_source

    @property
    def ds(self):
        if self._ds is None:
            from meta.core.datasource import get_data_source
            from meta.core.db_path import get_meta_db_path
            self._ds = get_data_source('sqlite', database=get_meta_db_path())
        return self._ds

    def _scoped_query(self, table: str, sql: str, params=None):
        """单表只读查询追加租户谓词（列探针 fail-open）。"""
        sql, params = apply_tenant_scope(
            sql, list(params or []), table, data_source=self.ds)
        return self.ds.query(sql, params)

    @property
    def platform_ds(self):
        """平台库（doc_flow_rule）；未配置时回落应用库（单库部署）。"""
        if self._platform_ds is None:
            try:
                from meta.core.datasource import get_platform_data_source
                self._platform_ds = get_platform_data_source() or self.ds
            except Exception:  # noqa: BLE001 - 未配置平台库
                self._platform_ds = self.ds
        return self._platform_ds

    # ------------------------------------------------------------------ 取号
    def allocate_receipt_no(self, document_type_id: Any,
                            receipt_date: Any) -> Optional[str]:
        """按单据类型指向的序列取号（R-RC-8：必须在开事务前调用）。"""
        if _blank(document_type_id) or _blank(receipt_date):
            return None
        from meta.services.document_number_service import (
            DocumentNumberError, DocumentNumberService)
        try:
            return DocumentNumberService(self.ds).allocate_for(
                'receipt', {'document_type_id': document_type_id,
                            'receipt_date': receipt_date})
        except DocumentNumberError as error:
            raise ReceiptError(str(error), field_name='receipt_no',
                               rule='RC_NUMBER_REQUIRED') from error

    # ------------------------------------------------------------------ 创建
    def prepare_header(self, header: Dict[str, Any]):
        """创建前归一化抬头：来源 / 日期 / 单据类型 / 默认值 / 取号。

        返回 `(header, order, doc_type)`。R-RC-8：取号在本方法内、
        调用方开事务之前完成。BO crud_create 与 action 建单共用本方法，
        避免「默认值 + 取号」在两侧各写一遍。
        """
        header = dict(header or {})
        source_type = header.get('source_doc_type') or SOURCE_PURCHASE_ORDER
        if source_type == SOURCE_TRANSFER_ORDER:
            return self.prepare_transfer_header(header)
        if source_type == SOURCE_WORK_ORDER:
            return self.prepare_work_order_header(header)
        if source_type == SOURCE_UNORDERED:
            return self.prepare_unordered_header(header)
        # 逆向契约：来源类型只决定装配哪个实例，方向 / 库存类型 / 边规则取自契约
        delivery_doc_type = self._delivery_doc_type(header)
        contract = self._resolve_reverse_contract(source_type, delivery_doc_type)
        if contract:
            if contract.get('line_bo') == 'delivery_line':
                return self.prepare_reverse_delivery_header(header, contract)
            return self.prepare_reverse_header(header, contract)
        # R-RV-15：契约已登记但关闭时禁止落旧路径
        if self._reverse_contract_disabled(source_type, delivery_doc_type):
            raise ReceiptError(
                '该单据类型对应的逆向契约未启用',
                field_name='document_type_id', rule='RV_CONTRACT_DISABLED')
        if source_type not in SOURCE_SUPPORTED:
            raise ReceiptError(
                '来源单据类型 %s 暂不支持收货' % source_type,
                field_name='source_doc_type', rule='RC_SOURCE_UNSUPPORTED')

        receipt_date = header.get('receipt_date')
        if _blank(receipt_date):
            raise ReceiptError('收货日期必填', field_name='receipt_date',
                               rule='RC_DATE_REQUIRED')

        order = self._load_order(header.get('source_doc_id'))
        if order is None:
            raise ReceiptError('来源采购订单不存在', field_name='source_doc_id',
                               rule='RC_ORDER_NOT_FOUND')

        doc_type = self._require_document_type(header.get('document_type_id'))
        if doc_type['document_category'] == DOC_CATEGORY_RED \
                and _blank(header.get('reversal_of_receipt_id')):
            raise ReceiptError('红字收货单必须引用原单',
                               field_name='reversal_of_receipt_id',
                               rule='RC_DOC_TYPE_INVALID')
        # D13：类别一致性在建单阶段即校验（红字单除外）
        self._assert_category_consistency(order, doc_type)

        header = self._apply_header_defaults(header, order)
        receipt_no = header.get('receipt_no') or self.allocate_receipt_no(
            doc_type['id'], receipt_date)
        if _blank(receipt_no):
            raise ReceiptError('单据类型未绑定编号序列，无法生成收货单号',
                               field_name='receipt_no', rule='RC_NUMBER_REQUIRED')
        header['receipt_no'] = receipt_no
        return header, order, doc_type

    # ------------------------------------------------------ 逆向契约（R-RV）
    def _resolve_reverse_contract(self, source_type: Any,
                                  doc_type: Any = None):
        """按来源类型 / 交付 doc_type 取启用的逆向契约。

        旧对象（receipt_line）按 `source_doc_type` 判别；统一交付对象
        （delivery_line）按 `doc_type` 判别（spec-purchase-return §0 契约键）。
        """
        from meta.services.reverse_policy_service import resolve_reverse_contract
        contract = resolve_reverse_contract('receipt_line', source_type)
        if contract is None and not _blank(doc_type):
            contract = resolve_reverse_contract('delivery_line', doc_type)
        return contract

    def _delivery_doc_type(self, header: Dict[str, Any]) -> Optional[str]:
        """由收货单据派生统一交付 doc_type（与入库写入口同一映射）。"""
        if _blank(header.get('document_type_id')):
            return None
        try:
            return self._delivery_fields(header)[0]
        except ReceiptError:
            return None

    def _resolve_delivery_contract(self, header: Dict[str, Any]):
        """统一交付逆向契约：判别键 = 交付 doc_type（不写来源分支）。"""
        return self._resolve_reverse_contract(
            header.get('source_doc_type'), self._delivery_doc_type(header))

    def _reverse_contract_disabled(self, source_type: Any,
                                   doc_type: Any = None) -> bool:
        """契约已登记但 `enabled=false`（R-RV-15：区分未登记与契约关闭）。"""
        from meta.services.reverse_policy_service import resolve_reverse_contract
        contract = resolve_reverse_contract(
            'receipt_line', source_type, enabled_only=False)
        if contract is None and not _blank(doc_type):
            contract = resolve_reverse_contract(
                'delivery_line', doc_type, enabled_only=False)
        return contract is not None

    def _sales_return_receipt_mode(self) -> str:
        """读取逆向开关；未配置 / 参数缺失时回落现状（发运确认即入库）。"""
        try:
            from meta.services.control_parameter_service import (
                ControlParameterResolver)
            value = ControlParameterResolver(self.ds).resolve(
                REVERSE_MODE_PARAM, {})
        except Exception:  # noqa: BLE001 - 参数表缺失时保持现状
            return REVERSE_MODE_SHIPMENT
        value = str(value or '').strip().lower()
        return value or REVERSE_MODE_SHIPMENT

    def prepare_reverse_header(self, header: Dict[str, Any],
                               contract: Dict[str, Any]):
        """逆向来源抬头归一化（本期实例：销售退货收货）。

        返回 `(header, source_doc, doc_type)`。
        """
        header = dict(header or {})
        # R-RV-0：切换前不允许用收货单承接
        if self._sales_return_receipt_mode() != REVERSE_MODE_RECEIPT:
            raise ReceiptError(
                '当前模式不支持销售退货收货（请先将控制参数 %s 切为 %s）'
                % (REVERSE_MODE_PARAM, REVERSE_MODE_RECEIPT),
                field_name='source_doc_type', rule='RV_MODE_DISABLED')

        receipt_date = header.get('receipt_date')
        if _blank(receipt_date):
            raise ReceiptError('收货日期必填', field_name='receipt_date',
                               rule='RC_DATE_REQUIRED')

        doc_type = self._require_document_type(header.get('document_type_id'))
        # R-RV-1：方向由契约声明；本实例要求标准类别（return 类别已被采购退货占用）
        expected_category = ((contract.get('category') or {}).get('expected')
                             or DOC_CATEGORY_STANDARD)
        if doc_type['document_category'] != expected_category:
            raise ReceiptError(
                '来源文档只允许使用 %s 类别收货' % expected_category,
                field_name='document_type_id', rule='RV_CATEGORY_INVALID')

        source_doc_id = header.get('source_doc_id')
        # R-RV-2：来源必须是已过账的退货发运单
        shipment = self._load_reverse_shipment(source_doc_id)
        if shipment is None \
                or shipment.get('document_category') != DOC_CATEGORY_RETURN \
                or str(shipment.get('status')) != STATUS_POSTED:
            raise ReceiptError(
                '退货发运单不存在或尚未发运确认',
                field_name='source_doc_id', rule='RV_SHIPMENT_INVALID')

        order = self._load_sales_order(shipment.get('order_id'))
        if order is None:
            raise ReceiptError('退货发运单关联的销售订单不存在',
                               field_name='source_doc_id',
                               rule='RV_ORDER_NOT_FOUND')

        # R-RV-4：收货客户必须与原销售订单客户一致
        expected_party = order.get('ship_to_party_id')
        if not _blank(header.get('received_from_party_id')) \
                and str(header.get('received_from_party_id')) != str(expected_party):
            raise ReceiptError('收货客户与原销售订单不一致',
                               field_name='received_from_party_id',
                               rule='RV_PARTY_MISMATCH')
        header['received_from_party_id'] = expected_party
        header['supplier_party_id'] = None
        header['source_doc_no'] = shipment.get('delivery_no')
        header['org_id'] = order.get('org_id')
        header['inventory_org_id'] = header.get('inventory_org_id') or order.get('org_id')
        header['purchase_org_id'] = None
        # 本期默认：收货库位 = 发运库位（跨组织退货暂不定义）
        header['deliver_to_location_id'] = (
            header.get('deliver_to_location_id')
            or shipment.get('ship_from_location_id'))

        receipt_no = header.get('receipt_no') or self.allocate_receipt_no(
            doc_type['id'], receipt_date)
        if _blank(receipt_no):
            raise ReceiptError('单据类型未绑定编号序列，无法生成收货单号',
                               field_name='receipt_no', rule='RC_NUMBER_REQUIRED')
        header['receipt_no'] = receipt_no
        return header, shipment, doc_type

    @staticmethod
    def _reason_required(contract: Dict[str, Any],
                         doc_type: Dict[str, Any]) -> bool:
        """按契约 `reason.required_when` 判定是否必填（本期支持 doc_type 判别）。"""
        reason = contract.get('reason') or {}
        condition = str(reason.get('required_when') or '').strip()
        if not condition:
            return False
        if '=' not in condition:
            return True
        key, value = [part.strip() for part in condition.split('=', 1)]
        if key == 'doc_type':
            return value == str(contract.get('doc_type') or '')
        if key == 'document_category':
            return value == str(doc_type.get('document_category') or '')
        return False

    def prepare_reverse_delivery_header(self, header: Dict[str, Any],
                                        contract: Dict[str, Any]):
        """统一交付逆向抬头归一化（本期实例：采购退货出库）。

        R-RV-15：仅当契约启用时装配（禁用时 resolve 返回空，落到旧路径）；
        R-RV-16：交付 doc_type / 方向来自契约与单据类型单一映射；
        R-RV-25：退货原因按 `reason.required_when` 校验。
        返回 `(header, order, doc_type)`。
        """
        header = dict(header or {})
        doc_type = self._require_document_type(header.get('document_type_id'))
        if self._delivery_doc_type(header) != contract.get('doc_type'):
            raise ReceiptError(
                '该单据类型不能装配 %s 契约' % contract.get('id'),
                field_name='document_type_id', rule='RV_CATEGORY_INVALID')

        receipt_date = header.get('receipt_date')
        if _blank(receipt_date):
            raise ReceiptError('收货日期必填', field_name='receipt_date',
                               rule='RC_DATE_REQUIRED')

        reason = contract.get('reason') or {}
        reason_field = reason.get('field') or 'reason_code'
        if self._reason_required(contract, doc_type) \
                and _blank(header.get(reason_field)):
            raise ReceiptError('退货原因为空', field_name=reason_field,
                               rule='RV_REASON_REQUIRED')

        header_field = ((contract.get('reference') or {}).get('header_field')
                        or 'source_doc_id')
        order = self._load_order(header.get(header_field))
        if order is None:
            raise ReceiptError('来源单据不存在', field_name=header_field,
                               rule='RC_ORDER_NOT_FOUND')
        self._assert_category_consistency(order, doc_type)

        header = self._apply_header_defaults(header, order)
        # 对手方由契约声明（采购退货：to=供应商；from=本组织）
        party_field = (contract.get('party') or {}).get('field')
        if party_field:
            header[party_field] = (order.get('supplier_party_id')
                                   or header.get(party_field))
        header['supplier_party_id'] = None
        header['received_from_party_id'] = None

        receipt_no = header.get('receipt_no') or self.allocate_receipt_no(
            doc_type['id'], receipt_date)
        if _blank(receipt_no):
            raise ReceiptError('单据类型未绑定编号序列，无法生成收货单号',
                               field_name='receipt_no', rule='RC_NUMBER_REQUIRED')
        header['receipt_no'] = receipt_no
        return header, order, doc_type

    def _load_reverse_shipment(self, shipment_id: Any) -> Optional[Dict[str, Any]]:
        if _blank(shipment_id):
            return None
        try:
            rows = self.ds.query(
                'SELECT s.id, s.delivery_no, s.order_id, s.status, '
                's.ship_from_location_id, '
                "COALESCE(t.document_category, '') AS document_category "
                'FROM shipments s '
                'LEFT JOIN type_definitions t ON t.id = s.document_type_id '
                'WHERE s.id = ?', [shipment_id])
        except Exception:  # noqa: BLE001 - 未启用销售发运
            return None
        if not rows:
            return None
        row = rows[0]
        # 交货单未落类型时（历史数据 / 旧入口建单），回退来源订单类别：
        # 与 shipment_service._is_return_shipment 同口径，避免误判为正向后拒收。
        if _blank(row.get('document_category')) and not _blank(row.get('order_id')):
            try:
                order_rows = self.ds.query(
                    'SELECT t.document_category FROM sales_orders o '
                    'LEFT JOIN type_definitions t ON t.id = o.document_type_id '
                    'WHERE o.id = ?', [row.get('order_id')])
            except Exception:  # noqa: BLE001
                order_rows = []
            if order_rows and not _blank(order_rows[0].get('document_category')):
                row = dict(row)
                row['document_category'] = order_rows[0]['document_category']
        return row

    def _load_shipment_line(self, line_id: Any) -> Optional[Dict[str, Any]]:
        if _blank(line_id):
            return None
        try:
            rows = self.ds.query(
                'SELECT id, delivery_id, order_line_id, item_id, uom_id, qty, '
                'lot_no, serial_no FROM shipment_lines WHERE id = ?', [line_id])
        except Exception:  # noqa: BLE001
            return None
        return rows[0] if rows else None

    def _load_sales_order(self, order_id: Any) -> Optional[Dict[str, Any]]:
        if _blank(order_id):
            return None
        rows = self.ds.query(
            'SELECT id, order_no, org_id, ship_to_party_id '
            'FROM sales_orders WHERE id = ?', [order_id])
        return rows[0] if rows else None

    def _reverse_received_qty(self, source_line_id: Any,
                              source_doc_type: Any = None,
                              exclude_line_id: Any = None) -> float:
        """同一发运行在本来源下已登记的实收数量（草稿 + 已过账，口径不变）。"""
        from meta.services.reverse_consumption import consumed_qty_for_source_line
        return consumed_qty_for_source_line(
            self.ds, source_line_id, source_doc_type, exclude_line_id,
            basis='posted+draft')

    def _has_return_in_txn(self, source_line_id: Any) -> bool:
        """该发运行是否已由旧路径 / 新路径写入 RETURN_IN（T7 双计判定）。"""
        try:
            rows = self.ds.query(
                'SELECT 1 FROM inventory_transactions '
                'WHERE source_line_id = ? '
                "AND source_event_key LIKE 'shipment:%:return' LIMIT 1",
                [source_line_id])
            if rows:
                return True
            rows = self.ds.query(
                'SELECT 1 FROM inventory_transactions t '
                'JOIN receipt_lines l ON l.id = t.source_line_id '
                'JOIN receipts r ON r.id = l.receipt_id '
                "WHERE l.source_line_id = ? "
                "AND t.source_event_key = 'receipt:' || r.id || ':post' "
                "AND r.status = 'posted' LIMIT 1", [source_line_id])
            return bool(rows)
        except Exception:  # noqa: BLE001 - 库存表缺失时按未过账处理
            return False

    def _validate_reverse_line(self, line: Dict[str, Any],
                               header: Dict[str, Any],
                               doc_type: Dict[str, Any],
                               contract: Dict[str, Any],
                               for_post: bool = False) -> Dict[str, Any]:
        """逆向行校验（R-RV-1 / 3 / 5 / 6 / 8 / 9）。"""
        line = dict(line or {})
        # R-RV-1：不得挂采购计划行
        if not _blank(line.get('schedule_id')):
            raise ReceiptError('该来源不得挂载到货计划行',
                               field_name='schedule_id',
                               rule='RV_SCHEDULE_INVALID')

        source_line_id = line.get('source_line_id')
        if _blank(source_line_id):
            raise ReceiptError('该来源收货行必须挂载来源单据行',
                               field_name='source_line_id',
                               rule='RV_SOURCE_LINE_REQUIRED')
        source_line = self._load_shipment_line(source_line_id)
        shipment = self._load_reverse_shipment(header.get('source_doc_id'))
        if source_line is None or shipment is None \
                or str(source_line.get('delivery_id')) != str(shipment.get('id')):
            raise ReceiptError('来源单据行不存在或不属于当前来源单据',
                               field_name='source_line_id',
                               rule='RV_SHIPMENT_LINE_INVALID')

        # R-RV-3：物料 / 单位一致（映射自契约 consistency）
        for field in (contract.get('consistency') or ('item_id', 'uom_id')):
            value = line.get(field)
            expected = source_line.get(field)
            if _blank(value):
                line[field] = expected
                continue
            if not _blank(expected) and str(value) != str(expected):
                raise ReceiptError('收货行 %s 与来源单据行不一致' % field,
                                   field_name=field, rule='RV_FIELD_MISMATCH')

        # R-RV-8：批次 / 序列必须与发运一致（为空则继承）
        for field in ('lot_no', 'serial_no'):
            expected = source_line.get(field)
            if _blank(expected):
                continue
            if _blank(line.get(field)):
                line[field] = expected
            elif str(line.get(field)) != str(expected):
                raise ReceiptError('批次 / 序列与原发运不一致',
                                   field_name=field, rule='RV_LOT_MISMATCH')

        try:
            received = float(line.get('qty_received'))
        except (TypeError, ValueError):
            raise ReceiptError('实收数量必须为数字', field_name='qty_received',
                               rule='RC_QTY_INVALID')
        try:
            rejected = float(line.get('qty_rejected') or 0)
        except (TypeError, ValueError):
            raise ReceiptError('拒收数量必须为数字', field_name='qty_rejected',
                               rule='RC_QTY_INVALID')
        if received <= 0:
            raise ReceiptError('实收数量必须大于 0', field_name='qty_received',
                               rule='RC_QTY_INVALID')
        if rejected < 0 or rejected > received:
            raise ReceiptError('拒收数量必须满足 0 <= 拒收 <= 实收',
                               field_name='qty_rejected', rule='RC_QTY_INVALID')
        if rejected > 0:
            if _blank(line.get('rejection_reason_code')) \
                    or _blank(line.get('rejection_disposition')):
                raise ReceiptError('拒收必须填写原因与处置方式',
                                   field_name='rejection_disposition',
                                   rule='RC_REJECTION_INVALID')
            if line.get('rejection_disposition') not in REJECTION_DISPOSITIONS:
                raise ReceiptError('拒收处置方式不合法',
                                   field_name='rejection_disposition',
                                   rule='RC_REJECTION_INVALID')

        # T7：已由旧路径入库的发运行禁止再次收货
        if self._has_return_in_txn(source_line_id):
            raise ReceiptError('该来源单据行已入库，禁止重复收货',
                               field_name='source_line_id',
                               rule='RV_ALREADY_POSTED')

        # R-RV-5：累计实收不得超过来源行数量
        limit_source = ((contract.get('limit') or {}).get('source') or '')
        if limit_source.endswith('.qty'):
            from meta.services.reverse_policy_service import evaluate_line_limit
            already = self._reverse_received_qty(
                source_line_id, header.get('source_doc_type'),
                exclude_line_id=line.get('id'))
            decision = evaluate_line_limit(contract, source_line=source_line,
                                           used=already, increment=received)
            if decision.applicable and not decision.allowed:
                raise ReceiptError(
                    '累计收货 %.4f 超过来源行数量 %.4f'
                    % (decision.total, decision.cap),
                    field_name='qty_received', rule='RV_RECEIVE_EXCEEDED')

        return {'line': line, 'shipment_line': source_line,
                'shipment': shipment, 'net': received - rejected,
                'rejected': rejected}

    def _normalized_reverse_payload(self, checked: Dict[str, Any]) -> Dict[str, Any]:
        line = checked['line']
        source_line = checked['shipment_line']
        shipment = checked['shipment']
        return {
            'schedule_id': None,
            'source_line_id': source_line.get('id'),
            'order_id': shipment.get('order_id'),
            'order_line_id': source_line.get('order_line_id'),
            'item_id': line.get('item_id'),
            'uom_id': line.get('uom_id'),
            'qty_received': float(line.get('qty_received') or 0),
            'qty_rejected': float(line.get('qty_rejected') or 0),
            'rejection_reason_code': line.get('rejection_reason_code'),
            'rejection_disposition': line.get('rejection_disposition'),
            'lot_no': line.get('lot_no'),
            'serial_no': line.get('serial_no'),
            'putaway_location_id': line.get('putaway_location_id'),
        }

    # ---------------------------------------- 统一交付逆向（delivery_line）
    def _load_delivery(self, delivery_id: Any) -> Optional[Dict[str, Any]]:
        if _blank(delivery_id):
            return None
        rows = self.ds.query(
            'SELECT id, delivery_no, doc_type, direction, status, org_id '
            'FROM %s WHERE id = ?' % _write_header_table(), [delivery_id])
        return rows[0] if rows else None

    def _load_delivery_line(self, line_id: Any) -> Optional[Dict[str, Any]]:
        if _blank(line_id):
            return None
        rows = self.ds.query(
            'SELECT id, delivery_id, order_line_id, item_id, uom_id, '
            'arrived_qty, rejected_qty, lot_no, serial_no '
            'FROM %s WHERE id = ?' % _write_line_table(), [line_id])
        return rows[0] if rows else None

    def _reverse_consumed_qty(self, source_line_id: Any,
                              limit: Dict[str, Any],
                              exclude_line_id: Any = None,
                              item_id: Any = None) -> float:
        """契约 `limit.basis` 口径下的已退数量（group_by 含 item_id 时附加过滤）。"""
        from meta.services.reverse_consumption import (
            consumed_qty_for_source_line)
        return consumed_qty_for_source_line(
            self.ds, source_line_id, None, exclude_line_id,
            basis=(limit or {}).get('basis'), item_id=item_id)

    def _validate_reverse_delivery_line(self, line: Dict[str, Any],
                                        header: Dict[str, Any],
                                        doc_type: Dict[str, Any],
                                        contract: Dict[str, Any]
                                        ) -> Dict[str, Any]:
        """统一交付逆向行校验（R-RV-16 ~ R-RV-21）。"""
        line = dict(line or {})
        # R-RV-23：逆向行可挂退货订单计划行（供投影定位），但不得写正向累加；
        # 计划行必须属于本单来源订单。
        if not _blank(line.get('schedule_id')):
            schedule = self._load_schedule(line.get('schedule_id'))
            if schedule is None or str(schedule.get('order_id')) != str(
                    header.get('source_doc_id')):
                raise ReceiptError('计划行不存在或不属于该退货来源订单',
                                   field_name='schedule_id',
                                   rule='RC_SCHEDULE_INVALID')
            if _blank(line.get('order_id')):
                line['order_id'] = schedule.get('order_id')
            if _blank(line.get('order_line_id')):
                line['order_line_id'] = schedule.get('line_id')

        line_field = ((contract.get('reference') or {}).get('line_field')
                      or 'source_line_id')
        source_line_id = line.get(line_field)
        if _blank(source_line_id):
            raise ReceiptError('该来源收货行必须挂载来源单据行',
                               field_name=line_field,
                               rule='RV_SOURCE_LINE_REQUIRED')
        source_line = self._load_delivery_line(source_line_id)
        origin = self._load_delivery(
            (source_line or {}).get('delivery_id'))
        if source_line is None or origin is None:
            raise ReceiptError('来源单据行不存在',
                               field_name=line_field,
                               rule='RV_SOURCE_LINE_INVALID')
        # R-RV-16：来源交付方向必须与契约相反（蓝字到货才能退货）
        if str(origin.get('direction') or '') == str(
                contract.get('direction') or ''):
            raise ReceiptError('来源单据不是反向的蓝字交付',
                               field_name=line_field,
                               rule='RV_SOURCE_DIRECTION_INVALID')

        # R-RV-18：物料 / 单位一致（映射自契约 consistency）
        for field in (contract.get('consistency') or ('item_id', 'uom_id')):
            value = line.get(field)
            expected = source_line.get(field)
            if _blank(value):
                line[field] = expected
                continue
            if not _blank(expected) and str(value) != str(expected):
                raise ReceiptError('退货行 %s 与来源单据行不一致' % field,
                                   field_name=field, rule='RV_FIELD_MISMATCH')

        # R-RV-21：批次 / 序列必须与来源行一致（为空则继承）
        for field in ('lot_no', 'serial_no'):
            expected = source_line.get(field)
            if _blank(expected):
                continue
            if _blank(line.get(field)):
                line[field] = expected
            elif str(line.get(field)) != str(expected):
                raise ReceiptError('批次 / 序列与原到货不一致',
                                   field_name=field, rule='RV_LOT_MISMATCH')

        try:
            received = float(line.get('qty_received'))
        except (TypeError, ValueError):
            raise ReceiptError('退货数量必须为数字', field_name='qty_received',
                               rule='RC_QTY_INVALID')
        if received <= 0:
            raise ReceiptError('退货数量必须大于 0', field_name='qty_received',
                               rule='RC_QTY_INVALID')
        if float(line.get('qty_rejected') or 0):
            raise ReceiptError('退货出库不允许拒收数量',
                               field_name='qty_rejected',
                               rule='RC_RETURN_REJECTED_NOT_ALLOWED')

        # R-RV-19：同一 group_by 键的累计已退量（含本单）≤ 原行净到货量
        limit = contract.get('limit') or {}
        if str(limit.get('source') or '').endswith('net_arrived_qty'):
            from meta.services.reverse_policy_service import evaluate_line_limit
            group_by = limit.get('group_by') or []
            already = self._reverse_consumed_qty(
                source_line_id, limit, exclude_line_id=line.get('id'),
                item_id=(line.get('item_id') if 'item_id' in group_by else None))
            decision = evaluate_line_limit(contract, source_line=source_line,
                                           used=already, increment=received,
                                           epsilon=1e-9)
            if decision.applicable and not decision.allowed:
                raise ReceiptError(
                    '退货数量超过可退量（可退 %s，已退 %s，本次 %s）'
                    % (decision.cap, decision.used, decision.increment),
                    field_name='qty_received', rule='RV_RETURN_OVER_LIMIT')

        return {'line': line, 'source_line': source_line, 'origin': origin,
                'net': received, 'rejected': 0.0}

    def _normalized_reverse_delivery_payload(self, checked: Dict[str, Any]
                                             ) -> Dict[str, Any]:
        line = checked['line']
        source_line = checked['source_line']
        return {
            'schedule_id': line.get('schedule_id') or None,
            'source_line_id': source_line.get('id'),
            'order_id': line.get('order_id'),
            'order_line_id': line.get('order_line_id'),
            'item_id': line.get('item_id') or source_line.get('item_id'),
            'uom_id': line.get('uom_id') or source_line.get('uom_id'),
            'qty_received': float(line.get('qty_received') or 0),
            'qty_rejected': 0,
            'rejection_reason_code': None,
            'rejection_disposition': None,
            'lot_no': line.get('lot_no'),
            'serial_no': line.get('serial_no'),
            'putaway_location_id': line.get('putaway_location_id'),
        }

    def _assert_single_source(self, contract: Dict[str, Any],
                              checked: List[Dict[str, Any]]) -> None:
        """R-RV-17：`single_source=true` 时一张单只挂一张来源单据。"""
        if not contract.get('single_source'):
            return
        origins = {str((item.get('origin') or {}).get('id') or '')
                   for item in checked}
        if len(origins) > 1:
            raise ReceiptError('退货行不得混挂多张来源单据',
                               field_name='source_line_id',
                               rule='RV_MIXED_SOURCE')

    def prepare_transfer_header(self, header: Dict[str, Any]):
        """调拨单来源抬头归一化（spec §7.2 字段映射）。

        返回 `(header, transfer_order, doc_type)`；来源机构 / 收货库位等只读字段
        由调拨单推导，采购专属字段（`purchase_org_id` / `supplier_party_id`）置空。
        """
        header = dict(header or {})
        receipt_date = header.get('receipt_date')
        if _blank(receipt_date):
            raise ReceiptError('收货日期必填', field_name='receipt_date',
                               rule='RC_DATE_REQUIRED')

        transfer_order = self._load_transfer_order(header.get('source_doc_id'))
        if transfer_order is None:
            raise ReceiptError('来源调拨单不存在', field_name='source_doc_id',
                               rule='RC_TRANSFER_NOT_FOUND')

        doc_type = self._require_document_type(header.get('document_type_id'))
        if doc_type['document_category'] == DOC_CATEGORY_RED \
                and _blank(header.get('reversal_of_receipt_id')):
            raise ReceiptError('红字收货单必须引用原单',
                               field_name='reversal_of_receipt_id',
                               rule='RC_DOC_TYPE_INVALID')

        header['source_doc_type'] = SOURCE_TRANSFER_ORDER
        header['source_doc_id'] = transfer_order['id']
        header['source_doc_no'] = transfer_order.get('transfer_order_no')
        header['org_id'] = transfer_order.get('legal_entity_id')
        header['purchase_org_id'] = None
        header['supplier_party_id'] = None
        header['deliver_to_location_id'] = transfer_order.get('to_location_id')
        # TBD-6：收货库存组织 = 调拨单收货组织（与法人 org_id 正交）
        header['inventory_org_id'] = transfer_order.get('to_org_id')
        self._validate_inventory_org(header)
        # TBD-7：收货库位所属组织（org_id 非空时）须等于收货库存组织
        self._validate_location_org(header)
        receipt_no = header.get('receipt_no') or self.allocate_receipt_no(
            doc_type['id'], receipt_date)
        if _blank(receipt_no):
            raise ReceiptError('单据类型未绑定编号序列，无法生成收货单号',
                               field_name='receipt_no', rule='RC_NUMBER_REQUIRED')
        header['receipt_no'] = receipt_no
        return header, transfer_order, doc_type

    def prepare_work_order_header(self, header: Dict[str, Any]):
        """生产工单来源抬头归一化（P6c D1/D2）。

        工单无库存组织 / 收货库位字段，必须由收货单表头显式提供；
        采购专属字段置空。返回 `(header, work_order, doc_type)`。
        """
        header = dict(header or {})
        receipt_date = header.get('receipt_date')
        if _blank(receipt_date):
            raise ReceiptError('收货日期必填', field_name='receipt_date',
                               rule='RC_DATE_REQUIRED')

        work_order = self._load_work_order(header.get('source_doc_id'))
        if work_order is None:
            raise ReceiptError('来源生产工单不存在', field_name='source_doc_id',
                               rule='RC_WORK_ORDER_INVALID')
        if str(work_order.get('order_type') or '').strip().lower() != 'production':
            raise ReceiptError('来源工单不是生产工单', field_name='source_doc_id',
                               rule='RC_WORK_ORDER_INVALID')
        status = str(work_order.get('status') or '').strip().lower()
        if status not in ('new', 'in progress'):
            raise ReceiptError(
                '工单状态 %s 不允许完工收货' % work_order.get('status'),
                field_name='source_doc_id', rule='RC_WORK_ORDER_INVALID')

        doc_type = self._require_document_type(header.get('document_type_id'))
        if doc_type['document_category'] == DOC_CATEGORY_RED \
                and _blank(header.get('reversal_of_receipt_id')):
            raise ReceiptError('红字收货单必须引用原单',
                               field_name='reversal_of_receipt_id',
                               rule='RC_DOC_TYPE_INVALID')

        header['source_doc_type'] = SOURCE_WORK_ORDER
        header['source_doc_id'] = work_order['id']
        header['source_doc_no'] = work_order.get('work_order_no')
        header['purchase_org_id'] = None
        header['supplier_party_id'] = None
        if _blank(header.get('inventory_org_id')):
            raise ReceiptError('完工收货单必须指定库存组织',
                               field_name='inventory_org_id',
                               rule='RC_WORK_ORDER_ORG_REQUIRED')
        if _blank(header.get('deliver_to_location_id')):
            raise ReceiptError('完工收货单必须指定收货库位',
                               field_name='deliver_to_location_id',
                               rule='RC_WORK_ORDER_LOCATION_REQUIRED')
        self._validate_inventory_org(header)
        self._validate_location_org(header)
        receipt_no = header.get('receipt_no') or self.allocate_receipt_no(
            doc_type['id'], receipt_date)
        if _blank(receipt_no):
            raise ReceiptError('单据类型未绑定编号序列，无法生成收货单号',
                               field_name='receipt_no', rule='RC_NUMBER_REQUIRED')
        header['receipt_no'] = receipt_no
        return header, work_order, doc_type

    def prepare_unordered_header(self, header: Dict[str, Any]):
        """无单收货抬头归一化（对标 Oracle unordered receipt / SAP 501 511）。

        不引用任何上游单据：`source_doc_id` 固定为 0；必须显式提供收货组织、
        收货库位、收货来源方与原因；组织参数 `allow_unordered_receipt` 必须开启。
        返回 `(header, None, doc_type)`。
        """
        header = dict(header or {})
        receipt_date = header.get('receipt_date')
        if _blank(receipt_date):
            raise ReceiptError('收货日期必填', field_name='receipt_date',
                               rule='RC_DATE_REQUIRED')

        doc_type = self._require_document_type(header.get('document_type_id'))
        if doc_type['document_category'] != DOC_CATEGORY_STANDARD:
            raise ReceiptError('无单收货只支持标准单据类型',
                               field_name='document_type_id',
                               rule='RC_DOC_TYPE_INVALID')

        for field_name, label in (
                ('org_id', '收货方法人'),
                ('inventory_org_id', '收货库存组织'),
                ('deliver_to_location_id', '收货库位'),
                ('received_from_party_id', '收货来源方')):
            if _blank(header.get(field_name)):
                raise ReceiptError('无单收货必须指定%s' % label,
                                   field_name=field_name,
                                   rule='RC_UNORDERED_FIELD_REQUIRED')
        reason = str(header.get('reason_code') or '').strip()
        if not reason:
            raise ReceiptError('无单收货必须填写收货原因',
                               field_name='reason_code',
                               rule='RC_UNORDERED_FIELD_REQUIRED')
        if reason not in UNORDERED_REASONS:
            raise ReceiptError('收货原因取值非法', field_name='reason_code',
                               rule='RC_UNORDERED_REASON_INVALID')
        if not self._unordered_enabled(header.get('inventory_org_id')):
            raise ReceiptError('收货库存组织未开启「允许无单收货」参数',
                               field_name='inventory_org_id',
                               rule='RC_UNORDERED_DISABLED')
        self._assert_location_active(header.get('deliver_to_location_id'))

        header['source_doc_type'] = SOURCE_UNORDERED
        header['source_doc_id'] = 0
        header['source_doc_no'] = None
        header['purchase_org_id'] = None
        header['supplier_party_id'] = None
        header['reason_code'] = reason
        self._validate_inventory_org(header)
        self._validate_location_org(header)
        receipt_no = header.get('receipt_no') or self.allocate_receipt_no(
            doc_type['id'], receipt_date)
        if _blank(receipt_no):
            raise ReceiptError('单据类型未绑定编号序列，无法生成收货单号',
                               field_name='receipt_no', rule='RC_NUMBER_REQUIRED')
        header['receipt_no'] = receipt_no
        return header, None, doc_type

    # ------------------------------------------------------------------ 创建
    def create_receipt(self, header: Dict[str, Any],
                       lines: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
        """创建收货单草稿（头 + 行）；返回 `{'id','receipt_no','status'}`。

        结构校验（R-RC-0 ~ R-RC-4）在此完成；超收与完工判定留到过账
        （条件 UPDATE 原子累加，禁止先查后写）。
        """
        header, order, doc_type = self.prepare_header(header)
        is_transfer = header['source_doc_type'] == SOURCE_TRANSFER_ORDER
        is_work_order = header['source_doc_type'] == SOURCE_WORK_ORDER
        is_unordered = header['source_doc_type'] == SOURCE_UNORDERED
        contract = self._resolve_delivery_contract(header)
        if contract and contract.get('line_bo') == 'delivery_line':
            checked = [self._validate_reverse_delivery_line(
                line, header, doc_type, contract) for line in (lines or [])]
            self._assert_single_source(contract, checked)
            normalized = [self._normalized_reverse_delivery_payload(item)
                          for item in checked]
        elif contract:
            normalized = [
                self._normalized_reverse_payload(
                    self._validate_reverse_line(line, header, doc_type, contract))
                for line in (lines or [])]
        elif is_unordered:
            normalized = [self._validate_unordered_line(line, doc_type)
                          for line in (lines or [])]
        else:
            if is_work_order:
                validator = self._validate_work_order_line
            elif is_transfer:
                validator = self._validate_transfer_line
            else:
                validator = self._validate_line
            normalized = [validator(line, order, doc_type)
                          for line in (lines or [])]

        now = _now()
        source_doc_id = order['id'] if order else int(header.get('source_doc_id') or 0)
        source_doc_no = header.get('source_doc_no') or (
            (order.get('order_no') or order.get('transfer_order_no'))
            if order else None)
        row = {
            'receipt_no': header['receipt_no'],
            'document_type_id': doc_type['id'],
            'receipt_date': header['receipt_date'],
            'actual_arrival_date': header.get('actual_arrival_date'),
            'source_doc_type': header['source_doc_type'],
            'source_doc_id': source_doc_id,
            'source_doc_no': source_doc_no,
            'received_from_party_id': header.get('received_from_party_id'),
            'to_party_id': header.get('to_party_id'),
            'reason_code': header.get('reason_code'),
            'supplier_party_id': header.get('supplier_party_id'),
            'supplier_delivery_no': header.get('supplier_delivery_no'),
            'org_id': header.get('org_id'),
            'purchase_org_id': header.get('purchase_org_id'),
            'inventory_org_id': header.get('inventory_org_id'),
            'deliver_to_location_id': header.get('deliver_to_location_id'),
            'project_id': header.get('project_id'),
            'received_by': header.get('received_by'),
            'status': STATUS_DRAFT,
            'reversal_of_receipt_id': header.get('reversal_of_receipt_id'),
            'remark': header.get('remark'),
            'created_at': now,
            'updated_at': now,
        }
        receipt_id = self._insert_header(row)

        # [T13a] 在途承载模式快照（类型配置 → 单据；显式传参优先）
        _doc_type_code, _direction, _ = self._delivery_fields(row)
        apply_transit_defaults(
            self.ds, receipt_id, document_type_id=doc_type['id'],
            doc_type=_doc_type_code, direction=_direction, explicit=header)

        line_ids = []
        for seq, item in enumerate(normalized, start=1):
            if contract:
                payload = item  # 逆向来源已归一化为行 payload
            elif is_unordered:
                payload = self._normalized_unordered_payload(item)
            elif is_work_order:
                payload = self._normalized_work_order_payload(item)
            elif is_transfer:
                payload = self._normalized_transfer_payload(item)
            else:
                payload = self._normalized_payload(item)
            payload['line_no'] = str(seq)
            line_ids.append(self._insert_line(receipt_id, payload, now))

        logger.info('[receipt] created id=%s no=%s lines=%s',
                    receipt_id, header['receipt_no'], len(normalized))
        return {'id': receipt_id, 'receipt_no': header['receipt_no'],
                'status': STATUS_DRAFT, 'source_doc_id': source_doc_id,
                'line_count': len(normalized), 'line_ids': line_ids}

    def create_from_transfer_order(
            self, transfer_order_id: Any,
            line_ids: Optional[List[Any]] = None) -> Dict[str, Any]:
        """由调拨单发运余量生成草稿收货单（spec §7.2）。

        只取 `qty_shipped - qty_received > 0` 的行，`qty_received` 取余量；
        来源字段按固定映射推导，不直接过账，不写计划行、不调 PO 履约服务。
        取号在事务之外（R-RC-8），随后在同一事务内插入头 / 行。
        """
        transfer_order = self._load_transfer_order(transfer_order_id)
        if transfer_order is None:
            raise ReceiptError('来源调拨单不存在', field_name='source_doc_id',
                               rule='RC_TRANSFER_NOT_FOUND')

        source_lines = self._transfer_open_lines(transfer_order_id, line_ids)
        if not source_lines:
            raise ReceiptError(
                '调拨单没有发运余量 > 0 的行，无法生成收货单',
                field_name='lines', rule='RC_TRANSFER_NO_BALANCE')

        header = {
            'source_doc_type': SOURCE_TRANSFER_ORDER,
            'source_doc_id': transfer_order['id'],
            'receipt_date': _now()[:10],
            'document_type_id': self.standard_header_type()['id'],
            'remark': '调拨单 %s 收货' % (
                transfer_order.get('transfer_order_no') or ''),
        }
        lines = [{'source_line_id': row['id'],
                  'qty_received': float(balance)}
                 for row, balance in source_lines]
        # R-RC-8：先取号（prepare_transfer_header），再开事务插入
        prepared, _order, _doc_type = self.prepare_transfer_header(header)
        with self.ds.transaction():
            result = self.create_receipt(prepared, lines)
            self._write_transfer_edges(lines, result.get('line_ids') or [])
            return result

    def _write_transfer_edges(self, lines, line_ids) -> None:
        """调拨行 → 调拨收货行（attach 模式，失败降级不阻断建单）。"""
        from meta.core.doc_flow_attach import attach_edge
        for source, line_id in zip(lines or [], line_ids or []):
            source_line_id = source.get('source_line_id')
            if source_line_id is None or not line_id:
                continue
            attach_edge(
                self.ds, self.platform_ds,
                'transfer_order_line_to_receipt_line',
                source_line_id, line_id,
                float(source.get('qty_received') or 0),
                target_item=str(line_id), unit='',
                derived_by='receipt_service')

    def create_from_work_order(
            self, work_order_id: Any, location_id: Any,
            lines: List[Dict[str, Any]],
            inventory_org_id: Any = None, receipt_date: Any = None,
            document_type_id: Any = None,
            remark: Any = None, org_id: Any = None) -> Dict[str, Any]:
        """由生产工单生成完工收货单草稿（P6c D1/D2）。

        工单无成品数量字段，行内容（成品物料 / 数量 / 序列号）由调用方显式给；
        组织与库位由表头显式提供。取号在事务之外（R-RC-8）。
        """
        header = {
            'source_doc_type': SOURCE_WORK_ORDER,
            'source_doc_id': work_order_id,
            'receipt_date': receipt_date or _now()[:10],
            'document_type_id': document_type_id
            or self.standard_header_type()['id'],
            'org_id': org_id,
            'inventory_org_id': inventory_org_id,
            'deliver_to_location_id': location_id,
            'remark': remark or '生产工单 %s 完工收货' % work_order_id,
        }
        prepared, _order, _doc_type = self.prepare_work_order_header(header)
        with self.ds.transaction():
            return self.create_receipt(prepared, lines)

    # ------------------------------------------------------------------ 过账
    def post(self, receipt_id: Any,
             actual_arrival_date: Optional[str] = None) -> Dict[str, Any]:
        """draft → posted：§6 六步（校验 → 分配 → 计划行 → 履约 → 状态 → 审计）。"""
        header = self._require_header(receipt_id)
        facts = delivery_facts(self.ds, receipt_id) or {}
        if header['status'] == STATUS_POSTED or facts.get('posted_at'):
            return {'id': header['id'], 'status': STATUS_POSTED,
                    'idempotent': True, 'order_ids': []}
        if header['status'] != STATUS_DRAFT:
            raise ReceiptError('仅草稿收货单可过账', field_name='status',
                               rule='RC_STATE_INVALID')

        if header.get('source_doc_type') == SOURCE_TRANSFER_ORDER:
            return self._posted(header, self._post_transfer_order(
                header, actual_arrival_date))
        if header.get('source_doc_type') == SOURCE_WORK_ORDER:
            return self._posted(header, self._post_work_order(
                header, actual_arrival_date))
        if header.get('source_doc_type') == SOURCE_UNORDERED:
            return self._posted(header, self._post_unordered(
                header, actual_arrival_date))
        # 逆向契约：过账动作由契约声明（方向 / 库存类型 / 边规则），不写来源分支
        contract = self._resolve_delivery_contract(header)
        if contract:
            if contract.get('line_bo') == 'delivery_line':
                return self._posted(header, self._post_reverse_delivery(
                    header, contract, actual_arrival_date))
            return self._posted(header, self._post_reverse_receipt(
                header, contract, actual_arrival_date))

        doc_type = self._require_document_type(header.get('document_type_id'))
        category = doc_type['document_category']
        if category == DOC_CATEGORY_RED:
            raise ReceiptError(
                '红字收货单不支持独立过账，请走原单红冲',
                field_name='document_type_id', rule='RC_CATEGORY_INVALID')
        # R-RV-15：契约已登记但关闭时，历史草稿也不得落旧路径
        if self._reverse_contract_disabled(
                header.get('source_doc_type'), self._delivery_doc_type(header)):
            raise ReceiptError(
                '该单据类型对应的逆向契约未启用',
                field_name='document_type_id', rule='RV_CONTRACT_DISABLED')
        lines = self._load_lines(receipt_id)
        if not lines:
            raise ReceiptError('收货单没有任何行，禁止过账',
                               field_name='lines', rule='RC_EMPTY')

        now = actual_arrival_date or _now()
        tol = self._tolerance_ratio(header)
        order = self._load_order(header.get('source_doc_id'))
        if order is None:
            raise ReceiptError('来源采购订单不存在', field_name='source_doc_id',
                               rule='RC_ORDER_NOT_FOUND')
        self._assert_category_consistency(order, doc_type)
        self._require_vendor(header)

        # 1. 行校验（R-RC-1 ~ R-RC-4 / R-RC-15 / R-RC-17）
        checked = [self._validate_line(line, order, doc_type, for_post=True)
                   for line in lines]

        # P6a §6.1：序列号录号前置校验（最后一步做写副作用前必须通过）
        self._validate_serial_tracking(header, checked)

        order_ids = set()
        for item in checked:
            line = item['line']
            net = item['net']
            schedule = item['schedule']
            order_ids.add(schedule['order_id'])

            # 2. 需求分配（标准单按剩余占比拆）
            if net > 0:
                self._write_allocations(line, header['id'], schedule, net,
                                        tol, now)
            # 3. 计划行条件 UPDATE 原子累加（R-RC-5 唯一判定点）
            self._apply_schedule_receipt(schedule, net, item['rejected'], tol, now)

        # 4. 履约状态派生（唯一写入口）
        from meta.services.purchase_order_fulfillment_service import (
            PurchaseOrderFulfillmentService)
        fulfillment = PurchaseOrderFulfillmentService(self.ds)
        for order_id in sorted(order_ids):
            fulfillment.recompute_order(order_id)

        # 5. 状态置位
        self._mark_lines_posted(header['id'], now)
        self._mark_header_posted(header['id'], actual_arrival_date, now)

        # 5.5 [QUALITY 2026-11-22] 收货建检：同事务、库存分录之前、服务行过滤之后
        #     （§17.13.5-a / T0-25：无库存落点不建单；block 策略抛错即整单回滚）
        self._create_quality_inspections(header, checked)

        # 6. 库存过账（同事务；开关关闭时内部自动跳过）
        #    · standard：入库 RCV_PO，边规则 receipt_line_to_inventory_txn；
        #    · 退货    ：走 `_post_reverse_receipt` / `_post_reverse_delivery`
        #                的逆向契约分支，不会到达此处；
        #    · red     ：不会到达此处（reverse 流程直接置 posted）。
        plan = receipt_plan(is_return=False)
        txns = self._post_receipt_inventory(header, checked, plan.txn_type)
        # DOC_FLOW 阶段 2：收货行 → 入库事务（attach 既有事务）
        self._write_receipt_inbound_edges(
            checked, txns, rule_id=plan.rule_id)

        # P6a §5 register_receipt：建号 / 复用、写 receive 事件与 link、
        # 主档置 in_stores。只处理标准收货；红字 / TO 不走本支路。
        self._register_receipt_serials(header, checked)
        # P6a-2 §11.5：按行 hu_no 建箱 / 装箱（表缺失时自动 no-op）
        self._register_receipt_hus(header)

        logger.info('[receipt] posted id=%s lines=%s',
                    header['id'], len(checked))
        return self._posted(header, {
            'id': header['id'], 'status': STATUS_POSTED,
            'idempotent': False, 'order_ids': sorted(order_ids)})

    def _post_reverse_receipt(self, header: Dict[str, Any],
                              contract: Dict[str, Any],
                              actual_arrival_date: Optional[str] = None,
                              ) -> Dict[str, Any]:
        """逆向契约过账：独立库存事务 + 入库边，不写分配 / 计划行 / 履约（R-RV-11）。"""
        doc_type = self._require_document_type(header.get('document_type_id'))
        expected_category = ((contract.get('category') or {}).get('expected')
                             or DOC_CATEGORY_STANDARD)
        if doc_type['document_category'] != expected_category:
            raise ReceiptError('来源单据类型类别不匹配',
                               field_name='document_type_id',
                               rule='RV_CATEGORY_INVALID')
        lines = self._load_lines(header['id'])
        if not lines:
            raise ReceiptError('收货单没有任何行，禁止过账',
                               field_name='lines', rule='RC_EMPTY')
        checked = [self._validate_reverse_line(line, header, doc_type, contract,
                                               for_post=True)
                   for line in lines]

        now = _now()
        txns = self._post_receipt_inventory(
            header, checked, contract.get('txn_type'), direction='in')
        self._write_receipt_inbound_edges(
            checked, txns, rule_id=(contract.get('edge') or {}).get('rule')
            or INBOUND_EDGE_RULE)

        self._mark_lines_posted(header['id'], now)
        self._mark_header_posted(header['id'], actual_arrival_date, now)
        logger.info('[receipt] reverse posted id=%s contract=%s lines=%s',
                    header['id'], contract.get('id'), len(checked))
        return {'id': header['id'], 'status': STATUS_POSTED,
                'idempotent': False, 'order_ids': []}

    def _post_reverse_delivery(self, header: Dict[str, Any],
                               contract: Dict[str, Any],
                               actual_arrival_date: Optional[str] = None,
                               ) -> Dict[str, Any]:
        """统一交付逆向过账（R-RV-20/22/23）：方向 / 事务 / 边 / 投影取自契约。"""
        doc_type = self._require_document_type(header.get('document_type_id'))
        if self._delivery_doc_type(header) != contract.get('doc_type'):
            raise ReceiptError('来源单据类型类别不匹配',
                               field_name='document_type_id',
                               rule='RV_CATEGORY_INVALID')
        lines = self._load_lines(header['id'])
        if not lines:
            raise ReceiptError('收货单没有任何行，禁止过账',
                               field_name='lines', rule='RC_EMPTY')
        checked = [self._validate_reverse_delivery_line(
            line, header, doc_type, contract)
            for line in lines]
        self._assert_single_source(contract, checked)

        direction = INVENTORY_DIRECTION_BY_CONTRACT.get(
            str(contract.get('direction') or ''), 'in')
        if direction == 'out':
            self._precheck_receipt_return_serials(header)
        txns = self._post_receipt_inventory(
            header, checked, contract.get('txn_type'), direction=direction)
        self._write_receipt_inbound_edges(
            checked, txns,
            rule_id=(contract.get('edge') or {}).get('rule') or INBOUND_EDGE_RULE)
        if direction == 'out':
            self._register_receipt_return_serials(header, txns)

        now = _now()
        self._mark_lines_posted(header['id'], now)
        self._mark_header_posted(header['id'], actual_arrival_date, now)
        # R-RV-22：投影按契约声明执行（晚于状态置位，聚合才能看到本单）
        self._run_contract_projections(contract, header, checked)
        logger.info('[receipt] reverse delivery posted id=%s contract=%s lines=%s',
                    header['id'], contract.get('id'), len(checked))
        return {'id': header['id'], 'status': STATUS_POSTED,
                'idempotent': False, 'order_ids': []}

    def _run_contract_projections(self, contract: Dict[str, Any],
                                  header: Dict[str, Any],
                                  checked: List[Dict[str, Any]]) -> None:
        """执行契约 `projections.run`（未识别的投影名忽略，交由统一交付阶段）。"""
        names = (contract.get('projections') or {}).get('run') or []
        if 'recompute_schedule_returned' in names:
            for item in checked:
                schedule_id = (item.get('line') or {}).get('schedule_id')
                if not _blank(schedule_id):
                    self.recompute_schedule_returned(schedule_id)
        if 'recompute_purchase_fulfillment' in names \
                and not _blank(header.get('source_doc_id')):
            from meta.services.purchase_order_fulfillment_service import (
                PurchaseOrderFulfillmentService)
            PurchaseOrderFulfillmentService(self.ds).recompute_order(
                int(header['source_doc_id']))

    def _post_transfer_order(self, header: Dict[str, Any],
                             actual_arrival_date: Optional[str] = None,
                             ) -> Dict[str, Any]:
        """TO 来源过账：净收回写 TO 行（R-TO-9），不写计划行 / 不调 PO 履约。"""
        doc_type = self._require_document_type(header.get('document_type_id'))
        lines = self._load_lines(header['id'])
        if not lines:
            raise ReceiptError('收货单没有任何行，禁止过账',
                               field_name='lines', rule='RC_EMPTY')
        transfer_order = self._load_transfer_order(header.get('source_doc_id'))
        if transfer_order is None:
            raise ReceiptError('来源调拨单不存在', field_name='source_doc_id',
                               rule='RC_TRANSFER_NOT_FOUND')

        checked = [self._validate_transfer_line(line, transfer_order, doc_type,
                                                for_post=True)
                   for line in lines]
        updates = [{'line_id': item['line'].get('source_line_id'),
                    'qty_received': float(item['net']),
                    'qty_rejected': float(item['rejected'])}
                   for item in checked if item['net'] > 0]
        serial_ready = self._serial_ready()
        if serial_ready:
            self._precheck_transfer_receipt_serials(
                transfer_order['id'], header['id'])
        if updates:
            from meta.services.transfer_order_service import (
                TransferOrderError, TransferOrderService)
            try:
                TransferOrderService(self.ds).apply_receipt(
                    transfer_order['id'], updates)
            except TransferOrderError as e:
                raise ReceiptError(e.message, field_name=e.field_name,
                                   rule=e.rule or 'RC_TRANSFER_RECEIVE_FAILED')

        now = actual_arrival_date or _now()
        self._mark_lines_posted(header['id'], now)
        self._mark_header_posted(header['id'], actual_arrival_date, now)

        # 库存入账：[T13b] 在途模式先冲出在途库位，再写 RCV_TO（转入收货库位）
        self._post_transit_arrival(header, checked)
        txns = self._post_receipt_inventory(header, checked, 'RCV_TO')
        self._write_receipt_inbound_edges(checked, txns)
        if serial_ready:
            self._register_transfer_receipt_serials(
                transfer_order['id'], header['id'])
        # P6a-2 §11.5：目标组织侧按行 hu_no 建箱 / 装箱（跨组织=复制结构）
        self._register_receipt_hus(header)

        logger.info('[receipt] posted to id=%s transfer_order=%s lines=%s',
                    header['id'], transfer_order['id'], len(checked))
        return {'id': header['id'], 'status': STATUS_POSTED,
                'idempotent': False, 'order_ids': [],
                'transfer_order_id': transfer_order['id']}

    def _post_work_order(self, header: Dict[str, Any],
                         actual_arrival_date: Optional[str] = None,
                         ) -> Dict[str, Any]:
        """生产工单来源过账：成品入库 + 组件号爆用 + 单父谱系（P6c）。

        不自动关闭工单（D5）；组件只写一条 issue（D4）。
        """
        doc_type = self._require_document_type(header.get('document_type_id'))
        lines = self._load_lines(header['id'])
        if not lines:
            raise ReceiptError('收货单没有任何行，禁止过账',
                               field_name='lines', rule='RC_EMPTY')
        work_order = self._load_work_order(header.get('source_doc_id'))
        if work_order is None:
            raise ReceiptError('来源生产工单不存在', field_name='source_doc_id',
                               rule='RC_WORK_ORDER_INVALID')

        checked = [self._validate_work_order_line(line, work_order, doc_type,
                                                  for_post=True)
                   for line in lines]
        serial_ready = self._serial_ready()
        if serial_ready:
            self._precheck_work_order_serials(work_order['id'], header['id'])

        now = actual_arrival_date or _now()
        self._mark_lines_posted(header['id'], now)
        self._mark_header_posted(header['id'], actual_arrival_date, now)

        txns = self._post_receipt_inventory(header, checked, 'RCV_WO')
        self._write_receipt_inbound_edges(checked, txns)
        if serial_ready:
            self._register_completion_serials(
                work_order['id'], header['id'],
                event_key='receipt:%s:post' % header['id'])
        # P6a-2 §11.5：成品按行 hu_no 装箱（仅成品行，组件在工单侧）
        self._register_receipt_hus(header)
        # INV-2：组件承诺核销统一由 post() 的 receipt.posted 全量派发完成

        logger.info('[receipt] posted work order id=%s work_order=%s lines=%s',
                    header['id'], work_order['id'], len(checked))
        return {'id': header['id'], 'status': STATUS_POSTED,
                'idempotent': False, 'order_ids': [],
                'work_order_id': work_order['id']}

    def _post_unordered(self, header: Dict[str, Any],
                        actual_arrival_date: Optional[str] = None) -> Dict[str, Any]:
        """无单收货过账：只做库存入库，不写计划行 / 需求分配 / 履约派生。

        对标 Oracle unordered receipt 与 SAP 501/511；组织参数 + 物料开关
        在创建与过账两处都校验（防止参数中途被关）。
        """
        doc_type = self._require_document_type(header.get('document_type_id'))
        if doc_type['document_category'] != DOC_CATEGORY_STANDARD:
            raise ReceiptError('无单收货只支持标准单据类型',
                               field_name='document_type_id',
                               rule='RC_DOC_TYPE_INVALID')
        if not self._unordered_enabled(header.get('inventory_org_id')):
            raise ReceiptError('收货库存组织未开启「允许无单收货」参数',
                               field_name='inventory_org_id',
                               rule='RC_UNORDERED_DISABLED')
        lines = self._load_lines(header['id'])
        if not lines:
            raise ReceiptError('收货单没有任何行，禁止过账',
                               field_name='lines', rule='RC_EMPTY')
        checked = [self._validate_unordered_line(line, doc_type, for_post=True)
                   for line in lines]

        now = actual_arrival_date or _now()
        self._mark_lines_posted(header['id'], now)
        self._mark_header_posted(header['id'], actual_arrival_date, now)

        txns = self._post_receipt_inventory(header, checked, UNORDERED_TXN_TYPE)
        self._write_receipt_inbound_edges(checked, txns)
        self._register_receipt_hus(header)

        logger.info('[receipt] posted unordered id=%s lines=%s',
                    header['id'], len(checked))
        return {'id': header['id'], 'status': STATUS_POSTED,
                'idempotent': False, 'order_ids': []}

    def _posted(self, header: Dict[str, Any],
                result: Dict[str, Any]) -> Dict[str, Any]:
        """过账成功后的统一出口：先派发 receipt.posted，再返回结果。"""
        self._dispatch_receipt_posted(header, result)
        return result

    def _dispatch_receipt_posted(self, header: Dict[str, Any],
                                 result: Dict[str, Any]) -> None:
        """广播 receipt.posted（承诺核销 / 资产建卡等订阅方）。

        订阅方异常只降级为告警，不回滚已完成的过账；无 work_order_id 时
        承诺层自行 no-op（payload 不再假设工单来源）。
        """
        payload: Dict[str, Any] = {
            'data_source': self.ds,
            'receipt_id': header.get('id'),
            'source_doc_type': header.get('source_doc_type'),
            'source_doc_id': header.get('source_doc_id'),
            'reversal_of_receipt_id': header.get('reversal_of_receipt_id'),
        }
        work_order_id = result.get('work_order_id')
        if work_order_id:
            payload['work_order_id'] = work_order_id
            payload['completed_qty'] = self._work_order_completed_qty(work_order_id)
        try:
            from meta.services import asset_card_handlers  # noqa: F401 - 注册订阅
            from meta.services.commitment_handlers import dispatch
            dispatch('receipt.posted', payload)
        except Exception as error:  # noqa: BLE001 - 事件失败不阻断收货过账
            logger.warning('[receipt] receipt.posted 派发失败（跳过）: %s', error)

    def _work_order_completed_qty(self, work_order_id: Any) -> float:
        """累计净完工量：只计已过账且未被红冲的完工收货单。"""
        try:
            rows = self.ds.query(
                'SELECT COALESCE(SUM(COALESCE(l.qty_received, 0) '
                '- COALESCE(l.qty_rejected, 0)), 0) AS qty '
                'FROM %s l JOIN %s r ON r.id = l.receipt_id '
                'WHERE r.source_doc_type = ? AND r.source_doc_id = ? '
                'AND r.status = ? AND r.reversal_of_receipt_id IS NULL'
                % (_line_table(), _header_table()),
                [SOURCE_WORK_ORDER, work_order_id, STATUS_POSTED])
        except Exception as error:  # noqa: BLE001 - 旧库缺列按 0 处理
            logger.warning('[receipt] 汇总工单 %s 完工量失败: %s',
                           work_order_id, error)
            return 0.0
        return float(rows[0].get('qty') or 0) if rows else 0.0

    # ------------------------------------------------------------------ 取消
    def cancel(self, receipt_id: Any) -> Dict[str, Any]:
        """draft → cancelled，行一并取消（R-RC-13 草稿才可删 / 可废）。"""
        header = self._require_header(receipt_id)
        facts = delivery_facts(self.ds, receipt_id) or {}
        if header['status'] == STATUS_CANCELLED or facts.get('cancelled_at'):
            return {'id': header['id'], 'status': STATUS_CANCELLED,
                    'idempotent': True}
        if header['status'] != STATUS_DRAFT:
            raise ReceiptError('仅草稿收货单可取消', field_name='status',
                               rule='RC_STATE_INVALID')
        now = _now()
        with self.ds.transaction():
            if 'cancelled_at' in table_columns(self.ds, _write_header_table()):
                try:
                    advance_milestone(
                        self.ds, receipt_id, {'cancelled_at': now},
                        allowed_from=(STATUS_DRAFT,))
                except DeliveryStateError as error:
                    raise ReceiptError('仅草稿收货单可取消',
                                       field_name='status',
                                       rule='RC_STATE_INVALID') from error
            else:
                self.ds.execute(
                    'UPDATE %s SET status = ?, updated_at = ? WHERE id = ?'
                    % _write_header_table(),
                    [STATUS_CANCELLED, now, header['id']])
            self.ds.execute(
                'UPDATE %s SET status = ?, updated_at = ? WHERE delivery_id = ?'
                % _write_line_table(),
                [STATUS_CANCELLED, now, header['id']])
            line_ids = [row['id'] for row in self.ds.query(
                'SELECT id FROM %s WHERE receipt_id = ?' % _line_table(),
                [header['id']])]
            release_target_edges(self.ds, 'receipt_line', line_ids,
                                 reversed_by='receipt_service.cancel')
        return {'id': header['id'], 'status': STATUS_CANCELLED}

    # ------------------------------------------------------------------ 红冲
    def reverse(self, receipt_id: Any, receipt_date: Optional[str] = None,
                receipt_no: Optional[str] = None,
                remark: Optional[str] = None) -> Dict[str, Any]:
        """整单红冲：由 ReversalOrchestrator 按 receipt.yaml 声明执行（D3）。

        调用前须确保不在事务中（取号 R-RC-8）；红字单过账、写面回退与原单置位
        在同一事务内由编排器持有（外层事务嵌套时透传）。
        """
        header = self._require_header(receipt_id)
        facts = delivery_facts(self.ds, receipt_id) or {}
        if header['status'] != STATUS_POSTED and not facts.get('posted_at'):
            raise ReceiptError('仅已过账收货单可冲销', field_name='status',
                               rule='RC_STATE_INVALID')
        source_type = header.get('source_doc_type')
        if source_type not in (SOURCE_TRANSFER_ORDER, SOURCE_WORK_ORDER):
            original_type = self._require_document_type(
                header.get('document_type_id'))
            if original_type['document_category'] == DOC_CATEGORY_RED:
                raise ReceiptError('红字收货单不可再冲销', field_name='status',
                                   rule='RC_REVERSAL_INVALID')
        if self._reversal_exists(header['id']):
            raise ReceiptError('该收货单已存在红字单，禁止重复冲销',
                               field_name='status', rule='RC_REVERSAL_EXISTS')

        # R-VI-48 / REV-01：已被采购发票 3-way 匹配占用的收货行不可红冲
        blocking_lines = self._blocking_invoice_lines(header['id'])
        if blocking_lines:
            lines_text = ','.join(str(value) for value in blocking_lines)
            invoice_nos = self._blocking_invoice_nos(blocking_lines)
            message = (
                '收货单行 {0} 已被采购发票 {1} 匹配占用，请先红冲对应发票后再红冲收货单'
                .format(lines_text, ','.join(invoice_nos))
                if invoice_nos else
                '收货单行 {0} 已被采购发票匹配占用，请先红冲对应发票后再红冲收货单'
                .format(lines_text))
            raise ReceiptError(message, field_name='receipt_line_id',
                               rule='RC_CONSUMED_BY_VENDOR_INVOICE')

        # R-RC-8：取号必须在开事务前完成（编排器内不再取号）
        if _blank(receipt_no):
            receipt_no = self.allocate_reversal_no(header['id'], receipt_date)

        from meta.core.reversal_orchestrator import ReversalError, execute
        from meta.services.quality_inspection_service import (
            QualityInspectionService)
        from meta.services.quality_decision import QualityError
        try:
            with self.ds.transaction():
                # §5.5：先作废 pending 检验；in_progress / 有结果 → 409 阻断冲销
                if self._quality_tables_ready():
                    QualityInspectionService(self.ds).void_for_source(
                        'receipt', header['id'])
                outcome = execute(
                    self.ds, schema_id='receipt', doc_id=header['id'],
                    reason=remark or ('红冲 %s' % header.get('receipt_no')),
                    params={'receipt_date': receipt_date,
                            'receipt_no': receipt_no,
                            'remark': remark})
        except ReversalError as error:
            raise self._map_reversal_error(error) from error
        except QualityError as error:
            raise ReceiptError(str(error), field_name='status',
                               rule=error.code) from error

        document = outcome.document or {}
        result = {
            'id': header['id'],
            'status': STATUS_REVERSED,
            'reversal_receipt_id': document.get('id'),
            'reversal_receipt_no': document.get('no'),
            'order_ids': list(document.get('order_ids') or []),
        }
        if source_type == SOURCE_TRANSFER_ORDER:
            result['transfer_order_id'] = header.get('source_doc_id')
        elif source_type == SOURCE_WORK_ORDER:
            result['work_order_id'] = header.get('source_doc_id')
        return result

    @staticmethod
    def _map_reversal_error(error) -> 'ReceiptError':
        """编排器错误码 → 收货域错误码（前端仍按 RC_* 分支）。"""
        code = str(getattr(error, 'code', '') or '')
        rule = str(getattr(error, 'rule', '') or '')
        field_name = str(getattr(error, 'field_name', '') or '')
        if code == 'REVERSAL_STATE_INVALID':
            return ReceiptError('仅已过账收货单可冲销', field_name='status',
                                rule='RC_STATE_INVALID')
        if rule:
            return ReceiptError(str(error), field_name=field_name, rule=rule)
        return ReceiptError(str(error), field_name=field_name or 'status',
                            rule='RC_REVERSE_FAILED')

    def create_reversal_document(self, receipt_id: Any,
                                 receipt_date: Optional[str] = None,
                                 receipt_no: Optional[str] = None,
                                 remark: Optional[str] = None,
                                 ) -> Dict[str, Any]:
        """D3 创建器：新建红字收货单（PO / TO / WO 三分支）。

        只负责单据事实：红字头 + 行、负分配 / 计划行回退 / TO 回写、红字过账、
        原单行置 reversed；库存 / 边 / HU / 序列号写面与抬头状态由平台执行。
        """
        header = self._require_header(receipt_id)
        source_type = header.get('source_doc_type')
        if source_type == SOURCE_TRANSFER_ORDER:
            return self._create_transfer_reversal_document(
                header, receipt_date, receipt_no, remark)
        if source_type == SOURCE_WORK_ORDER:
            return self._create_direct_reversal_document(
                header, receipt_date, receipt_no, remark)
        if source_type == SOURCE_UNORDERED:
            return self._create_direct_reversal_document(
                header, receipt_date, receipt_no, remark,
                source_type=SOURCE_UNORDERED)
        return self._create_purchase_reversal_document(
            header, receipt_date, receipt_no, remark)

    def _create_purchase_reversal_document(
            self, header: Dict[str, Any],
            receipt_date: Optional[str] = None,
            receipt_no: Optional[str] = None,
            remark: Optional[str] = None) -> Dict[str, Any]:
        """红字头 + 行 + 负分配 + 计划行回退指令（投影由平台执行）。

        计划行是可选上下文：采购退货带退货 PO 计划行，销售退货收货行没有；
        净量为 0 的行（全部拒收）不产生红字行：拒收是独立事实，
        不属于净收冲销范围。
        """
        return_type = self._red_header_type()
        date = receipt_date or header.get('receipt_date') or _now()
        red_no = receipt_no
        if _blank(red_no):
            raise ReceiptError('缺少红字收货单类型或编号序列',
                               field_name='receipt_no', rule='RC_NUMBER_REQUIRED')

        original_lines = self._load_lines(header['id'], status=STATUS_POSTED)
        source_items = [self._load_schedule_context(line)
                        for line in original_lines]
        source_items = [item for item in source_items if item['net'] > 0]
        if not source_items:
            raise ReceiptError('原单没有可冲销的净收行', field_name='lines',
                               rule='RC_REVERSAL_INVALID')

        now = _now()
        tol = self._tolerance_ratio(header)
        original_category = self._require_document_type(
            header.get('document_type_id'))['document_category']
        is_return_origin = original_category == DOC_CATEGORY_RETURN
        red_row = {
            'receipt_no': red_no,
            'document_type_id': return_type['id'],
            'receipt_date': date,
            'actual_arrival_date': header.get('actual_arrival_date'),
            'source_doc_type': header.get('source_doc_type'),
            'source_doc_id': header.get('source_doc_id'),
            'source_doc_no': header.get('source_doc_no'),
            'supplier_party_id': header.get('supplier_party_id'),
            'supplier_delivery_no': header.get('supplier_delivery_no'),
            'org_id': header.get('org_id'),
            'purchase_org_id': header.get('purchase_org_id'),
            'inventory_org_id': header.get('inventory_org_id'),
            'deliver_to_location_id': header.get('deliver_to_location_id'),
            'project_id': header.get('project_id'),
            'received_by': header.get('received_by'),
            'status': STATUS_DRAFT,
            'reversal_of_receipt_id': header['id'],
            'remark': remark or ('红冲 %s' % header.get('receipt_no')),
            'created_at': now,
            'updated_at': now,
        }
        red_id = self._insert_header(red_row)

        order_ids = set()
        schedules = []
        returned_schedules = set()
        for item in source_items:
            line = item['line']
            schedule = item['schedule']
            net = item['net']
            red_line = {
                'line_no': line['line_no'],
                'schedule_id': line['schedule_id'],
                'source_line_id': line.get('source_line_id'),
                'order_id': line.get('order_id'),
                'order_line_id': line.get('order_line_id'),
                'item_id': line['item_id'],
                'uom_id': line['uom_id'],
                'qty_received': _q4(net),
                'qty_rejected': 0,
                'rejection_reason_code': None,
                'rejection_disposition': None,
                'lot_no': line.get('lot_no'),
                'serial_no': line.get('serial_no'),
                'putaway_location_id': line.get('putaway_location_id'),
                'status': STATUS_DRAFT,
                'reversal_of_line_id': line['id'],
            }
            red_line_id = self._insert_line(red_id, red_line, now)
            red_line['id'] = red_line_id

            # 退货单未写需求分配，其红字单同样不写负分配；
            # 无计划行的逆向收货（销售退货）既无负分配也无计划行回退。
            if not is_return_origin and schedule is not None:
                self._write_reversal_allocations(
                    red_line, red_id, schedule, tol, now)
            # 采购计划行才驱动 PO 履约投影；销售退货收货行无计划行，不参与。
            if schedule is not None and not _blank(schedule.get('order_id')):
                order_ids.add(schedule['order_id'])
            if is_return_origin:
                # 退货出库红冲：returned_qty 由投影按已过账行重算（幂等）
                if schedule is not None:
                    returned_schedules.add(schedule['id'])
            elif schedule is not None:
                schedules.append({'schedule_id': schedule['id'],
                                  'net': float(_q4(net))})

        self._post_red_receipt(red_row, red_id, now)
        self._mark_original_lines_reversed(header['id'], now)
        logger.info('[receipt] red document original=%s red=%s lines=%s',
                    header['id'], red_id, len(source_items))
        return {'id': red_id, 'no': red_no, 'replay': False,
                'line_ids': [item['line']['id'] for item in source_items],
                'schedules': schedules,
                'returned_schedules': [{'schedule_id': schedule_id}
                                       for schedule_id in sorted(returned_schedules)],
                'order_ids': sorted(order_ids),
                'transaction_date': date}

    def _post_red_receipt(self, red_row: Dict[str, Any], red_id: Any,
                          now: str) -> None:
        """红字单自动过账（行 + 头）。"""
        self._mark_lines_posted(red_id, now)
        self._mark_header_posted(red_id, red_row.get('actual_arrival_date'), now)

    def _mark_original_lines_reversed(self, receipt_id: Any, now: str) -> None:
        """原单全部已过账行置 reversed（抬头状态由编排器推进）。"""
        self.ds.execute(
            'UPDATE %s SET status = ?, updated_at = ? WHERE delivery_id = ? '
            'AND status = ?' % _write_line_table(),
            [STATUS_REVERSED, now, receipt_id, STATUS_POSTED])

    def apply_schedule_reversal(self, schedule_id: Any, net: Any,
                                now: Optional[str] = None) -> bool:
        """投影入口：按红字单净收量回退计划行已收量（R-RC-10）。"""
        schedule = self._load_schedule(schedule_id)
        if not schedule:
            return False
        self._apply_schedule_reversal(schedule, _q4(_dec(net or 0)),
                                      now or _now())
        return True

    def _create_transfer_reversal_document(
            self, header: Dict[str, Any],
            receipt_date: Optional[str] = None,
            receipt_no: Optional[str] = None,
            remark: Optional[str] = None) -> Dict[str, Any]:
        """TO 来源：红字头 + 行 + 反向扣减 TO 行 `qty_received`。"""
        return_type = self._red_header_type()
        date = receipt_date or header.get('receipt_date') or _now()
        red_no = receipt_no
        if _blank(red_no):
            raise ReceiptError('缺少红字收货单类型或编号序列',
                               field_name='receipt_no', rule='RC_NUMBER_REQUIRED')

        original_lines = self._load_lines(header['id'], status=STATUS_POSTED)
        source_items = []
        for line in original_lines:
            if _blank(line.get('source_line_id')):
                continue
            net = _q4(_dec(line.get('qty_received') or 0)
                      - _dec(line.get('qty_rejected') or 0))
            if net > 0:
                source_items.append((line, net))
        if not source_items:
            raise ReceiptError('原单没有可冲销的净收行', field_name='lines',
                               rule='RC_REVERSAL_INVALID')

        now = _now()
        red_row = {
            'receipt_no': red_no,
            'document_type_id': return_type['id'],
            'receipt_date': date,
            'actual_arrival_date': header.get('actual_arrival_date'),
            'source_doc_type': SOURCE_TRANSFER_ORDER,
            'source_doc_id': header.get('source_doc_id'),
            'source_doc_no': header.get('source_doc_no'),
            'supplier_party_id': None,
            'supplier_delivery_no': header.get('supplier_delivery_no'),
            'org_id': header.get('org_id'),
            'purchase_org_id': None,
            'inventory_org_id': header.get('inventory_org_id'),
            'deliver_to_location_id': header.get('deliver_to_location_id'),
            'project_id': header.get('project_id'),
            'received_by': header.get('received_by'),
            'status': STATUS_DRAFT,
            'reversal_of_receipt_id': header['id'],
            'remark': remark or ('红冲 %s' % header.get('receipt_no')),
            'created_at': now,
            'updated_at': now,
        }
        red_id = self._insert_header(red_row)

        for seq, (line, net) in enumerate(source_items, start=1):
            red_line = {
                'line_no': line.get('line_no') or str(seq),
                'schedule_id': None,
                'source_line_id': line.get('source_line_id'),
                'order_id': None,
                'order_line_id': None,
                'item_id': line['item_id'],
                'uom_id': line['uom_id'],
                'qty_received': _q4(net),
                'qty_rejected': 0,
                'lot_no': line.get('lot_no'),
                'serial_no': line.get('serial_no'),
                'putaway_location_id': line.get('putaway_location_id'),
                'status': STATUS_DRAFT,
                'reversal_of_line_id': line['id'],
            }
            self._insert_line(red_id, red_line, now)

        updates = [{'line_id': line.get('source_line_id'),
                    'qty_received': float(net)}
                   for line, net in source_items]
        from meta.services.transfer_order_service import (
            TransferOrderError, TransferOrderService)
        try:
            TransferOrderService(self.ds).reverse_receipt(
                header.get('source_doc_id'), updates)
        except TransferOrderError as e:
            raise ReceiptError(e.message, field_name=e.field_name,
                               rule=e.rule or 'RC_TRANSFER_REVERSE_FAILED')

        self._post_red_receipt(red_row, red_id, now)
        self._mark_original_lines_reversed(header['id'], now)

        logger.info('[receipt] red document original=%s red=%s lines=%s',
                    header['id'], red_id, len(source_items))
        return {'id': red_id, 'no': red_no, 'replay': False,
                'line_ids': [line['id'] for line, _ in source_items],
                'schedules': [], 'returned_schedules': [], 'order_ids': [],
                'transaction_date': date}

    def _create_direct_reversal_document(
            self, header: Dict[str, Any],
            receipt_date: Optional[str] = None,
            receipt_no: Optional[str] = None,
            remark: Optional[str] = None,
            source_type: str = SOURCE_WORK_ORDER) -> Dict[str, Any]:
        """工单 / 无单来源：红字头 + 行（库存回退由平台写面按原单事件执行）。

        谱系与 document_serial_links 不解除（与 P6a D13 一致）。
        """
        return_type = self._red_header_type()
        date = receipt_date or header.get('receipt_date') or _now()
        red_no = receipt_no
        if _blank(red_no):
            raise ReceiptError('缺少红字收货单类型或编号序列',
                               field_name='receipt_no', rule='RC_NUMBER_REQUIRED')

        original_lines = self._load_lines(header['id'], status=STATUS_POSTED)
        source_items = []
        for line in original_lines:
            net = _q4(_dec(line.get('qty_received') or 0)
                      - _dec(line.get('qty_rejected') or 0))
            if net > 0:
                source_items.append((line, net))
        if not source_items:
            raise ReceiptError('原单没有可冲销的净收行', field_name='lines',
                               rule='RC_REVERSAL_INVALID')

        now = _now()
        red_row = {
            'receipt_no': red_no,
            'document_type_id': return_type['id'],
            'receipt_date': date,
            'actual_arrival_date': header.get('actual_arrival_date'),
            'source_doc_type': source_type,
            'source_doc_id': header.get('source_doc_id'),
            'source_doc_no': header.get('source_doc_no'),
            'received_from_party_id': header.get('received_from_party_id'),
            'reason_code': header.get('reason_code'),
            'supplier_party_id': None,
            'supplier_delivery_no': header.get('supplier_delivery_no'),
            'org_id': header.get('org_id'),
            'purchase_org_id': None,
            'inventory_org_id': header.get('inventory_org_id'),
            'deliver_to_location_id': header.get('deliver_to_location_id'),
            'project_id': header.get('project_id'),
            'received_by': header.get('received_by'),
            'status': STATUS_DRAFT,
            'reversal_of_receipt_id': header['id'],
            'remark': remark or ('红冲 %s' % header.get('receipt_no')),
            'created_at': now,
            'updated_at': now,
        }
        red_id = self._insert_header(red_row)

        for seq, (line, net) in enumerate(source_items, start=1):
            red_line = {
                'line_no': line.get('line_no') or str(seq),
                'schedule_id': None,
                'source_line_id': None,
                'order_id': None,
                'order_line_id': None,
                'item_id': line['item_id'],
                'uom_id': line['uom_id'],
                'qty_received': _q4(net),
                'qty_rejected': 0,
                'lot_no': line.get('lot_no'),
                'serial_no': line.get('serial_no'),
                'putaway_location_id': line.get('putaway_location_id'),
                'status': STATUS_DRAFT,
                'reversal_of_line_id': line['id'],
            }
            self._insert_line(red_id, red_line, now)

        self._post_red_receipt(red_row, red_id, now)
        self._mark_original_lines_reversed(header['id'], now)

        logger.info('[receipt] red document %s original=%s red=%s lines=%s',
                    source_type, header['id'], red_id, len(source_items))
        return {'id': red_id, 'no': red_no, 'replay': False,
                'line_ids': [line['id'] for line, _ in source_items],
                'schedules': [], 'returned_schedules': [], 'order_ids': [],
                'transaction_date': date}

    # ------------------------------------------------------------ 质量建检
    def _resolve_serial_id(self, org_id: Any, item_id: Any,
                           serial_no: Any) -> Optional[int]:
        """收货行 serial_no → 序列 id（无匹配返回 None，不阻断过账）。"""
        if _blank(serial_no) or _blank(item_id):
            return None
        rows = self._scoped_query(
            'serial_numbers',
            'SELECT id FROM serial_numbers WHERE item_id = ? AND serial_no = ?',
            [item_id, serial_no])
        return rows[0]['id'] if rows else None

    def _quality_tables_ready(self) -> bool:
        """质量表未部署（老库 / 精简测试库）时静默跳过建检。"""
        try:
            rows = self.ds.query(
                "SELECT name FROM sqlite_master WHERE type='table' AND name IN "
                "('items', 'inspections', 'inspection_lines')", [])
        except Exception as exc:  # noqa: BLE001
            logger.debug('[receipt] 质量表探测失败: %s', exc)
            return False
        return len(rows) >= 3

    def _resolve_inspection_required(self, item_id: Any,
                                     header: Dict[str, Any]) -> bool:
        """三值解析（§17.11.5）：force_on / force_off / inherit→items 列。"""
        try:
            rows = self._scoped_query(
                'items',
                'SELECT inspection_required, item_group_id FROM items WHERE id = ?',
                [item_id])
        except Exception as exc:  # noqa: BLE001 - v344a 前无该列
            logger.debug('[receipt] 读取物料检验开关失败: %s', exc)
            return False
        if not rows:
            return False
        item = rows[0]
        mode = 'inherit'
        try:
            from meta.services.control_parameter_service import (
                ControlParameterResolver)
            mode = ControlParameterResolver(self.ds).resolve(
                INSPECTION_MODE_PARAM,
                {'org_id': header.get('inventory_org_id') or header.get('org_id'),
                 'document_type_id': header.get('document_type_id'),
                 'item_group_id': item.get('item_group_id')})
        except Exception as exc:  # noqa: BLE001 - 参数表缺失时按物料默认值
            logger.debug('[receipt] 读取检验模式失败，回落 inherit: %s', exc)
        mode = str(mode or 'inherit').strip().lower()
        if mode == 'force_on':
            return True
        if mode == 'force_off':
            return False
        return bool(item.get('inspection_required'))

    def _create_quality_inspections(self, header: Dict[str, Any],
                                    checked: List[Dict[str, Any]]) -> None:
        """收货过账内建检（同事务；服务行 / 零净收 / 无落点均跳过）。"""
        from meta.services.quality_inspection_service import (
            QualityInspectionService)
        from meta.services.quality_decision import QualityError

        if not self._quality_tables_ready():
            return
        org_id = header.get('inventory_org_id') or header.get('org_id')
        service_item_ids = self._service_item_ids(
            [(item.get('line') or {}).get('item_id') for item in checked])
        rows = []
        for item in checked:
            line = item.get('line') or {}
            net = float(item.get('net') or 0)
            if net <= 0:
                continue
            if str(line.get('item_id')) in service_item_ids:
                continue
            if (item.get('schedule') or {}).get('schedule_kind') == \
                    SCHEDULE_KIND_SERVICE:
                continue
            if not self._resolve_inspection_required(line.get('item_id'), header):
                continue
            batch_id = self._resolve_batch_id(
                org_id, line.get('item_id'), line.get('lot_no'))
            serial_id = self._resolve_serial_id(
                org_id, line.get('item_id'), line.get('serial_no'))
            if batch_id is None and serial_id is None and line.get('id') is None:
                # T0-25：无库存落点（批次 / 序列 / 来源行）不建单
                continue
            rows.append({
                'line_id': line.get('id'), 'org_id': org_id,
                'item_id': line.get('item_id'), 'batch_id': batch_id,
                'serial_id': serial_id, 'uom_id': line.get('uom_id'),
                'net_qty': net, 'supplier_id': header.get('supplier_id'),
                'supplier_site_id': header.get('supplier_site_id'),
                'inspection_required': True,
                'receipt_no': header.get('receipt_no'),
            })
        if not rows:
            return
        try:
            QualityInspectionService(self.ds).create_from_receipt(
                header['id'], user_id=header.get('created_by'), lines=rows)
        except QualityError as error:
            # no_plan_policy=block / 重复未完结 → 抛业务错误，整单回滚
            raise ReceiptError(str(error), field_name='quality',
                               rule=error.code) from error

    # ------------------------------------------------------------- 库存过账
    def _service_item_ids(self, item_ids: List[Any]) -> set:
        """物料的服务属性（P-RET-14 兜底：服务行永不产生库存分录）。"""
        ids = [item_id for item_id in item_ids if item_id not in (None, '')]
        if not ids:
            return set()
        try:
            rows = self.ds.query(
                "SELECT id FROM items WHERE item_type = 'service' AND id IN (%s)"
                % ', '.join(['?'] * len(ids)), list(ids))
        except Exception as exc:  # noqa: BLE001 - 读侧失败不阻断过账
            logger.warning('[receipt] 读取物料服务属性失败: %s', exc)
            return set()
        return {str(row.get('id')) for row in rows}

    def _post_transit_arrival(self, header: Dict[str, Any],
                              checked: List[Dict[str, Any]]) -> None:
        """[T13b] 内部调拨到货：在途库位 → 收货库位（先冲 TRANSIT_OUT）。

        仅在收货单 `transit_mode='inventory'` 时生效；随后 `RCV_TO` 转入收货
        库位，两步合计等价于「在途 → 收货库位」。事件键
        `receipt:{id}:transit_arrive` 独立，红冲面可按键精确冲销。
        """
        from meta.core.delivery.lifecycle import delivery_facts

        facts = delivery_facts(self.ds, header['id']) or {}
        if str(facts.get('transit_mode') or 'none') != 'inventory':
            return
        location_id = facts.get('transit_location_id')
        if location_id in (None, '', 0):
            raise ReceiptError('在途 inventory 模式缺少在途库位',
                               field_name='transit_location_id',
                               rule='DLV_TRANSIT_CONFIG_INVALID')
        org_id = facts.get('transit_org_id') or header.get('inventory_org_id')
        self._post_receipt_inventory(
            header, checked, 'TRANSIT_OUT', 'out',
            org_id=org_id, location_id=int(location_id),
            event_suffix='transit_arrive')

    def _post_receipt_inventory(self, header: Dict[str, Any],
                                checked: List[Dict[str, Any]],
                                transaction_type: str,
                                direction: str = 'in',
                                *, org_id: Any = None, location_id: Any = None,
                                event_suffix: str = 'post') -> Dict[int, Any]:
        """按收货行写库存分录（standard=in / return=out）。

        净收（qty_received - qty_rejected）为库存过账数量；净收为 0 的行跳过。
        库存组织默认取 receipt.inventory_org_id、库位默认取
        deliver_to_location_id；[T13b] 在途段由 `_post_transit_arrival`
        传入在途组织 / 库位与独立事件后缀，避免与正常过账互相覆盖。
        返回 ``{收货行 id: 库存事务 id}``，供 DOC_FLOW attach 边定位目标行；
        开关关闭 / 无分录时返回空映射。
        """
        from meta.core.posting_primitives import PostingContext, build_entries
        from meta.services.consignment_service import ConsignmentService
        from meta.services.inventory_guard_service import (
            InventoryError, InventoryGuardService)
        from meta.services.inventory_posting_service import (
            InventoryPostingService,
        )
        from meta.services.stock_segment_service import StockSegmentService

        if not InventoryGuardService(self.ds).posting_enabled():
            return {}

        org_id = org_id if org_id not in (None, '', 0) \
            else header.get('inventory_org_id')
        location_id = location_id if location_id not in (None, '', 0) \
            else header.get('deliver_to_location_id')
        segments = StockSegmentService(self.ds)
        consignment_service = ConsignmentService(self.ds)
        service_item_ids = self._service_item_ids(
            [(item.get('line') or {}).get('item_id') for item in checked])
        posting_lines: List[Dict[str, Any]] = []
        for item in checked:
            line = item.get('line') or {}
            net = float(item.get('net') or 0)
            if net <= 0:
                continue
            # 服务类验收不产生实物库存（spec-vendor-invoice §10.1 方案 C）：
            # receipt 统一承担货物收货 / 服务验收双语义，服务行只回写计划行
            # 验收量，不写库存分录、不注册批次 / 序列号 / HU。
            # P-RET-14：除计划行类型外再按物料类型兜底，防伪造 delivery 计划行。
            if str(line.get('item_id')) in service_item_ids:
                continue
            if (item.get('schedule') or {}).get('schedule_kind') == \
                    SCHEDULE_KIND_SERVICE:
                continue
            context = {
                'item_id': line.get('item_id'),
                'org_id': org_id,
            }
            # G7：项目字段只能来自该行的需求分配（收货桥复制），禁止手填不同值
            project_id, project_task_id = self._line_project_scope(line)
            if project_id:
                context['project_id'] = project_id
            if project_task_id:
                context['project_task_id'] = project_task_id
            # G1 / [CONSIGN P0-1] 寄售身份由 ConsignmentService 统一判定：
            # document_type 模式按采购订单头 document_category='consignment'，
            # legacy 模式沿用「物料开关 + 供应商」旧口径（灰度）；owner 恒为供应商。
            consignment = consignment_service.resolve_receipt_consignment(
                header, item_id=line.get('item_id'))
            if consignment['is_consignment']:
                context['owner_party_id'] = consignment['owner_party_id']
            segment = segments.resolve_segment(context)
            # [C4 TP-09] entry 组装收敛到声明式原语（receipt.yaml doc_effect.posting）；
            # 过账仍由本方法调用 InventoryPostingService.post，替换可回滚。
            posting_lines.append({
                'item_id': line.get('item_id'),
                'uom_id': line.get('uom_id'),
                'qty': net,
                'batch_id': self._resolve_batch_id(
                    org_id, line.get('item_id'), line.get('lot_no')),
                'source_line_id': line.get('id'),
                'segment': segment,
            })
        entries = build_entries(
            self._receipt_posting_declaration(),
            PostingContext(
                bo='receipt', header=header, lines=posting_lines,
                params={
                    'transaction_type': transaction_type,
                    'direction': direction,
                    'transaction_date': header.get('receipt_date'),
                    'org_id': org_id,
                    'location_id': location_id,
                    'remark': ('退货出库 %s' if direction == 'out'
                               else '收货单 %s') % header.get('receipt_no'),
                },
            ),
        )
        if not entries:
            return {}

        source = {
            'source_doc_type': 'receipt',
            'source_doc_id': header.get('id'),
            'source_event_key': 'receipt:%s:%s' % (
                header.get('id'), event_suffix),
            'transaction_date': header.get('receipt_date'),
            'remark': '收货单 %s %s' % (
                header.get('receipt_no'),
                '退货出库过账' if direction == 'out' else '过账'),
        }
        try:
            InventoryPostingService(self.ds).post(entries, source)
        except InventoryError as e:
            raise ReceiptError(e.message, field_name='inventory', rule=e.code)

        rows = self._scoped_query(
            'inventory_transactions',
            'SELECT id, source_line_id FROM inventory_transactions '
            'WHERE source_event_key = ?', [source['source_event_key']])
        return {int(row['source_line_id']): row['id']
                for row in rows if row.get('source_line_id') is not None}

    @staticmethod
    def _receipt_posting_declaration() -> Dict[str, Any]:
        """[C4 TP-09] 取 receipt 的正向过账声明（doc_effect.posting）。

        元模型未加载（单测直接构造服务）时回退最小声明，保证过账保持既有行为。
        """
        try:
            from meta.core.yaml_loader import get_meta_object
            obj = get_meta_object('receipt')
            posting = (getattr(obj, 'doc_effect', None) or {}).get('posting') or {}
            if posting.get('primitives'):
                return dict(posting)
        except Exception as exc:  # noqa: BLE001 - 声明不可用不阻断过账
            logger.warning('[receipt] 读取正向过账声明失败，使用默认声明: %s', exc)
        return {'primitives': [{'name': 'inventory_in'}]}

    def _write_receipt_inbound_edges(self, checked: List[Dict[str, Any]],
                                     txns: Dict[int, Any],
                                     rule_id: str = INBOUND_EDGE_RULE) -> None:
        """把「收货行 → 入库事务」写成 DOC_FLOW 边（attach 模式）。

        未启用 DOC_FLOW（规则 / 边表缺失）或当日无入库事务时降级为告警，
        不阻断收货过账。
        """
        if not txns:
            return
        from meta.core.doc_flow_attach import attach_edge
        for item in checked:
            line = item.get('line') or {}
            net = float(item.get('net') or 0)
            if net <= 0:
                continue
            txn_id = txns.get(int(line.get('id') or 0))
            if not txn_id:
                continue
            attach_edge(
                self.ds, self.platform_ds, rule_id,
                line.get('id'), txn_id, net,
                target_item=str(line.get('id') or ''),
                unit=str(line.get('uom_id') or ''),
                derived_by='receipt_service')

    def _line_project_scope(self, line: Dict[str, Any]) -> tuple:
        """G7：收货行的项目 / 任务归属以该行 active 需求分配为唯一真源。

        · 无分配：回退到收货行自身的 project_task_id（来源单据口径）。
        · 分配不唯一 / 与行上手填值冲突：400，禁止调用方自造项目归属。
        """
        rows = self.ds.query(
            "SELECT project_id, project_task_id FROM %s "
            "WHERE target_bo = 'receipt' AND target_line_id = ? "
            "AND status = 'active'" % _allocation_table(),
            [line.get('id')])
        pairs = {(int(row.get('project_id') or 0),
                  int(row.get('project_task_id') or 0)) for row in rows}
        line_task = int(line.get('project_task_id') or 0)
        if len(pairs) > 1:
            raise ReceiptError(
                '收货行 %s 的项目分配不唯一（%s 组），无法确定库存归属'
                % (line.get('id'), len(pairs)),
                field_name='project_task_id',
                rule='RC_PROJECT_SOURCE_AMBIGUOUS')
        if not pairs:
            return int(line.get('project_id') or 0), line_task
        project_id, task_id = pairs.pop()
        if line_task and line_task != task_id:
            raise ReceiptError(
                '收货行 %s 的项目任务 %s 与需求分配 %s 不一致（禁止手填）'
                % (line.get('id'), line_task, task_id or '空'),
                field_name='project_task_id',
                rule='RC_PROJECT_SOURCE_MISMATCH')
        return project_id, task_id

    def _resolve_batch_id(self, org_id: Any, item_id: Any,
                          lot_no: Any) -> Optional[int]:
        """收货行 lot_no → 批次 id（无匹配则返回 None，不阻断过账）。"""
        if not lot_no or _blank(org_id) or _blank(item_id):
            return None
        rows = self._scoped_query(
            'batches',
            'SELECT id FROM batches WHERE item_id = ? AND org_id = ? '
            'AND batch_no = ?', [item_id, org_id, lot_no])
        return rows[0]['id'] if rows else None

    # ------------------------------------------------------------------ 序列号（P6a）
    def _item_serial_flags(self, item_id: Any) -> Dict[str, Any]:
        if _blank(item_id):
            return {}
        rows = self._scoped_query(
            'items',
            'SELECT serial_tracked, require_on_receipt FROM items WHERE id = ?',
            [item_id])
        return rows[0] if rows else {}

    def _has_serial_tracked(self, checked: Any) -> bool:
        from meta.services.serial_number_service import serial_schema_ready
        if not serial_schema_ready(self.ds):
            return False
        for item in checked or []:
            line = item.get('line') or {}
            if str(line.get('serial_no') or '').strip():
                return True
            if self._item_serial_flags(line.get('item_id')).get('serial_tracked'):
                return True
        return False

    def _validate_serial_tracking(self, header: Dict[str, Any],
                                  checked: Any) -> None:
        """§6.1 收货前置：require_on_receipt 时 link 数必须等于净收数量。"""
        if not self._has_serial_tracked(checked):
            return
        from meta.services.serial_number_service import (
            SerialNumberError, SerialNumberService,
        )
        try:
            SerialNumberService(self.ds).precheck_receipt(header['id'])
        except SerialNumberError as error:
            raise ReceiptError(str(error), field_name=error.field_name or 'serial_no',
                               rule=error.rule or 'SERIAL_RECEIPT_COUNT_MISMATCH')

    def _register_receipt_serials(self, header: Dict[str, Any],
                                  checked: Any) -> None:
        if not self._has_serial_tracked(checked):
            return
        from meta.services.serial_number_service import (
            SerialNumberError, SerialNumberService,
        )
        try:
            SerialNumberService(self.ds).register_receipt(header['id'])
        except SerialNumberError as error:
            raise ReceiptError(str(error), field_name=error.field_name or 'serial_no',
                               rule=error.rule or 'SERIAL_RECEIPT_REGISTER_FAILED')

    def _serial_ready(self) -> bool:
        from meta.services.serial_number_service import serial_schema_ready
        return serial_schema_ready(self.ds)

    def _hu_ready(self) -> bool:
        from meta.services.handling_unit_service import hu_schema_ready
        return hu_schema_ready(self.ds)

    def _register_receipt_hus(self, header: Dict[str, Any]) -> None:
        """P6a-2 §11.5：过账后按行 hu_no 建箱 / 装箱；表缺失时 no-op。"""
        if not self._hu_ready():
            return
        from meta.services.handling_unit_service import (
            HandlingUnitError, HandlingUnitService,
        )
        try:
            HandlingUnitService(self.ds).pack_receipt(header['id'])
        except HandlingUnitError as error:
            raise ReceiptError(
                str(error), field_name=error.field_name or 'hu_no',
                rule=error.rule or 'HU_PACK_FAILED')

    def _precheck_transfer_receipt_serials(self, transfer_order_id: Any,
                                           receipt_id: Any) -> None:
        """TO 来源收货前置：在途号数量必须等于净收数量。"""
        from meta.services.serial_number_service import (
            SerialNumberError, SerialNumberService,
        )
        try:
            SerialNumberService(self.ds).precheck_transfer_receipt(
                transfer_order_id, receipt_id)
        except SerialNumberError as error:
            raise ReceiptError(
                str(error), field_name=error.field_name or 'serial_no',
                rule=error.rule or 'SERIAL_TRANSFER_COUNT_MISMATCH')

    def _register_transfer_receipt_serials(self, transfer_order_id: Any,
                                           receipt_id: Any) -> None:
        from meta.services.serial_number_service import (
            SerialNumberError, SerialNumberService,
        )
        try:
            SerialNumberService(self.ds).register_transfer_receipt(
                transfer_order_id, receipt_id)
        except SerialNumberError as error:
            raise ReceiptError(
                str(error), field_name=error.field_name or 'serial_no',
                rule=error.rule or 'SERIAL_TRANSFER_REGISTER_FAILED')

    def _precheck_work_order_serials(self, work_order_id: Any,
                                     receipt_id: Any) -> None:
        """完工前置：成品录号完整性 + 组件号合法性（D7）。"""
        from meta.services.serial_number_service import (
            SerialNumberError, SerialNumberService,
        )
        try:
            SerialNumberService(self.ds).precheck_completion(
                work_order_id, receipt_id)
        except SerialNumberError as error:
            raise ReceiptError(
                str(error), field_name=error.field_name or 'serial_no',
                rule=error.rule or 'SERIAL_COMPLETION_INVALID')

    def _register_completion_serials(self, work_order_id: Any,
                                     receipt_id: Any,
                                     event_key: Any = None) -> None:
        from meta.services.serial_number_service import (
            SerialNumberError, SerialNumberService,
        )
        try:
            SerialNumberService(self.ds).register_completion(
                work_order_id, receipt_id, event_key)
        except SerialNumberError as error:
            raise ReceiptError(
                str(error), field_name=error.field_name or 'serial_no',
                rule=error.rule or 'SERIAL_COMPLETION_REGISTER_FAILED')

    # ------------------------------------------------------------------ 行校验
    def validate_new_line(self, payload: Dict[str, Any],
                          receipt_id: Any = None) -> Dict[str, Any]:
        """校验新建收货行并返回归一化冗余列（供守卫回填）。"""
        header = self._require_header(receipt_id or payload.get('receipt_id'))
        if header['status'] in UNDELETABLE_STATUSES:
            raise ReceiptError('已过账 / 已冲销的收货单禁止新增行',
                               field_name='status',
                               rule='RC_POSTED_IMMUTABLE')
        doc_type = self._require_document_type(header.get('document_type_id'))
        contract = self._resolve_delivery_contract(header)
        if contract and contract.get('line_bo') == 'delivery_line':
            return self._normalized_reverse_delivery_payload(
                self._validate_reverse_delivery_line(
                    payload, header, doc_type, contract))
        if contract:
            return self._normalized_reverse_payload(
                self._validate_reverse_line(payload, header, doc_type, contract))
        if header.get('source_doc_type') == SOURCE_UNORDERED:
            return self._normalized_unordered_payload(
                self._validate_unordered_line(payload, doc_type))
        if header.get('source_doc_type') == SOURCE_WORK_ORDER:
            order = self._load_work_order(header.get('source_doc_id'))
            if order is None:
                raise ReceiptError('来源生产工单不存在',
                                   field_name='source_doc_id',
                                   rule='RC_WORK_ORDER_INVALID')
            return self._normalized_work_order_payload(
                self._validate_work_order_line(payload, order, doc_type))
        if header.get('source_doc_type') == SOURCE_TRANSFER_ORDER:
            order = self._load_transfer_order(header.get('source_doc_id'))
            if order is None:
                raise ReceiptError('来源调拨单不存在',
                                   field_name='source_doc_id',
                                   rule='RC_TRANSFER_NOT_FOUND')
            return self._normalized_transfer_payload(
                self._validate_transfer_line(payload, order, doc_type))
        order = self._load_order(header.get('source_doc_id'))
        if order is None:
            raise ReceiptError('来源采购订单不存在', field_name='source_doc_id',
                               rule='RC_ORDER_NOT_FOUND')
        return self._normalized_payload(self._validate_line(payload, order, doc_type))

    def update_line(self, line_id: Any, patch: Dict[str, Any]) -> Dict[str, Any]:
        """校验行编辑并返回归一化冗余列（供守卫回填到写入口径）。

        仅草稿抬头可编辑；已过账行禁止改数量 / 计划行（R-RC-6）。
        """
        line = self._require_line(line_id)
        header = self._require_header(line['receipt_id'])
        patch = dict(patch or {})
        if line['status'] != STATUS_DRAFT \
                or header['status'] != STATUS_DRAFT:
            raise ReceiptError('已过账 / 已冲销的行禁止修改',
                               field_name='qty_received',
                               rule='RC_POSTED_IMMUTABLE')
        merged = dict(line)
        merged.update({k: v for k, v in patch.items()
                       if k in ('schedule_id', 'source_line_id', 'qty_received',
                                'qty_rejected', 'rejection_reason_code',
                                'rejection_disposition', 'lot_no', 'serial_no',
                                'putaway_location_id')})
        doc_type = self._require_document_type(header.get('document_type_id'))
        contract = self._resolve_delivery_contract(header)
        if contract and contract.get('line_bo') == 'delivery_line':
            return self._normalized_reverse_delivery_payload(
                self._validate_reverse_delivery_line(
                    merged, header, doc_type, contract))
        if contract:
            normalized = self._validate_reverse_line(
                merged, header, doc_type, contract)
            return self._normalized_reverse_payload(normalized)
        if header.get('source_doc_type') == SOURCE_UNORDERED:
            normalized = self._validate_unordered_line(merged, doc_type)
            return self._normalized_unordered_payload(normalized)
        if header.get('source_doc_type') == SOURCE_TRANSFER_ORDER:
            order = self._load_transfer_order(header.get('source_doc_id'))
            if order is None:
                raise ReceiptError('来源调拨单不存在',
                                   field_name='source_doc_id',
                                   rule='RC_TRANSFER_NOT_FOUND')
            normalized = self._validate_transfer_line(merged, order, doc_type)
            return self._normalized_transfer_payload(normalized)
        order = self._load_order(header.get('source_doc_id'))
        normalized = self._validate_line(merged, order, doc_type)
        return self._normalized_payload(normalized, for_update=True)

    def assert_deletable(self, receipt_id: Any) -> None:
        header = self._require_header(receipt_id)
        if header['status'] in UNDELETABLE_STATUSES:
            raise ReceiptError('已过账 / 已冲销的收货单禁止删除',
                               field_name='status', rule='RC_POSTED_IMMUTABLE')

    def assert_line_deletable(self, line_id: Any) -> None:
        """R-RC-6：已过账 / 已冲销的行禁止删除。"""
        line = self._require_line(line_id)
        header = self._require_header(line['receipt_id'])
        if header['status'] in UNDELETABLE_STATUSES \
                or line['status'] != STATUS_DRAFT:
            raise ReceiptError('已过账 / 已冲销的行禁止删除',
                               field_name='status', rule='RC_POSTED_IMMUTABLE')

    # ------------------------------------------------------------------ 计划行回写
    def _apply_schedule_receipt(self, schedule: Dict[str, Any], net: Decimal,
                                rejected: Decimal, tol: Decimal,
                                now: str) -> None:
        """标准单：条件 UPDATE 原子累加（R-RC-5）；`rowcount=0` 即拒绝。"""
        cursor = self.ds.execute(
            'UPDATE %s SET received_qty = COALESCE(received_qty, 0) + ?, '
            'rejected_qty = COALESCE(rejected_qty, 0) + ?, updated_at = ? '
            'WHERE id = ? '
            "AND COALESCE(completion_source, '') <> '%s' "
            'AND (promised_qty IS NULL '
            '     OR COALESCE(received_qty, 0) + ? <= promised_qty * (1 + ?))'
            % (_schedule_table(), COMPLETION_SOURCE_SHORT_CLOSE),
            [float(net), float(rejected), now, schedule['id'],
             float(net), float(tol)])
        if not getattr(cursor, 'rowcount', 0):
            fresh = self._load_schedule(schedule['id']) or {}
            if fresh.get('completion_source') == COMPLETION_SOURCE_SHORT_CLOSE:
                raise ReceiptError('计划行已短收结案，禁止再收货',
                                   field_name='schedule_id',
                                   rule='RC_SCHEDULE_CLOSED')
            raise ReceiptError(
                '收货数量超过计划行承诺量（promised_qty=%s，容差 %s%%）'
                % (schedule.get('promised_qty'), tol * 100),
                field_name='qty_received', rule='RC_OVER_RECEIPT')

        # R-RC-10：净收累计达标且原状态 pending 时才自动完成，并留存来源与前一状态
        if schedule.get('status') in SCHEDULE_PENDING_STATUSES:
            promised = schedule.get('promised_qty')
            if not _blank(promised) and net > 0:
                self.ds.execute(
                    'UPDATE %s SET status = ?, completion_source = ?, '
                    'completion_prev_status = ?, updated_at = ? '
                    'WHERE id = ? AND status = ? '
                    'AND promised_qty IS NOT NULL '
                    'AND COALESCE(received_qty, 0) >= promised_qty'
                    % _schedule_table(),
                    [SCHEDULE_STATUS_COMPLETED, COMPLETION_SOURCE_RECEIPT,
                     schedule['status'], now, schedule['id'],
                     schedule['status']])

    def _apply_schedule_reversal(self, schedule: Dict[str, Any], net: Decimal,
                                 now: str) -> None:
        """红字单：净收减回；仅回退由收货置位的完成（R-RC-10）。"""
        self.ds.execute(
            'UPDATE %s SET received_qty = COALESCE(received_qty, 0) - ?, '
            'updated_at = ? WHERE id = ?' % _schedule_table(),
            [float(net), now, schedule['id']])
        row = self._load_schedule(schedule['id']) or {}
        promised = row.get('promised_qty')
        if row.get('completion_source') == COMPLETION_SOURCE_RECEIPT \
                and (_blank(promised)
                     or _dec(row.get('received_qty') or 0) < _dec(promised)):
            self.ds.execute(
                'UPDATE %s SET status = COALESCE(completion_prev_status, ?), '
                'completion_source = NULL, completion_prev_status = NULL, '
                'updated_at = ? WHERE id = ? '
                "AND completion_source = '%s'"
                % (_schedule_table(), COMPLETION_SOURCE_RECEIPT),
                ['confirmed', now, schedule['id']])

    # ------------------------------------------------------------------ 需求分配
    def _write_allocations(self, line: Dict[str, Any], receipt_id: Any,
                           schedule: Dict[str, Any], net: Decimal,
                           tol: Decimal, now: str) -> None:
        """标准单：按 PO 分配剩余量占比拆分（§6.1）。"""
        planned = self._po_allocations(schedule['id'])
        if not planned:
            # 计划行未挂需求分配（如人工建单）⇒ 无需求可追溯，跳过而不拦截
            return
        received = self._received_net_by_demand(schedule['id'])
        remaining = []
        total = Decimal('0')
        for row in planned:
            left = _dec(row.get('qty') or 0) - received.get(row['demand_line_id'], Decimal('0'))
            if left <= 0:
                continue
            remaining.append((row, left))
            total += left
        if total <= 0:
            raise ReceiptError('计划行的需求分配剩余量为 0，无法继续分配',
                               field_name='schedule_id', rule='RC_ALLOC_EXHAUSTED')
        cap = total + _dec(schedule.get('promised_qty') or 0) * tol
        if net > cap:
            raise ReceiptError('收货分配超过 PO 分配剩余量（可分配 %s）' % total,
                               field_name='qty_received', rule='RC_ALLOC_OVER')

        allocated = Decimal('0')
        for idx, (row, left) in enumerate(remaining):
            if idx == len(remaining) - 1:
                part = _q4(net - allocated)
            else:
                part = _q4(net * left / total)
                allocated += part
            self._insert_allocation(row, receipt_id, line, schedule, part, now)

    def _write_reversal_allocations(self, line: Dict[str, Any], red_receipt_id: Any,
                                    schedule: Dict[str, Any], tol: Decimal,
                                    now: str) -> None:
        """红字单：按原行分配逐行取负（§7）。"""
        if not line.get('reversal_of_line_id'):
            return
        source_rows = self.ds.query(
            "SELECT * FROM %s WHERE target_bo = 'receipt' "
            'AND target_line_id = ? ORDER BY id' % _allocation_table(),
            [line['reversal_of_line_id']])
        for row in source_rows:
            self._insert_allocation(row, red_receipt_id, line, schedule,
                                    -_q4(_dec(row.get('qty') or 0)), now)

    def _po_allocations(self, schedule_id: Any) -> List[Dict[str, Any]]:
        return self.ds.query(
            "SELECT * FROM %s WHERE target_bo = 'purchase_order' "
            "AND target_schedule_id = ? AND status = 'active' ORDER BY id"
            % _allocation_table(), [schedule_id])

    def _received_net_by_demand(self, schedule_id: Any) -> Dict[Any, Decimal]:
        rows = self.ds.query(
            "SELECT demand_line_id, COALESCE(SUM(qty), 0) AS total FROM %s "
            "WHERE target_bo = 'receipt' AND target_schedule_id = ? "
            'GROUP BY demand_line_id' % _allocation_table(), [schedule_id])
        return {row['demand_line_id']: _dec(row.get('total') or 0) for row in rows}

    def _insert_allocation(self, source: Dict[str, Any], receipt_id: Any,
                           line: Dict[str, Any], schedule: Dict[str, Any],
                           qty: Decimal, now: str) -> None:
        """整行复制 PO 分配的需求 / 成本字段，只换 target_* 与 qty。"""
        self.ds.execute(
            'INSERT INTO %s (demand_bo, demand_id, demand_line_id, demand_line_no, '
            'demand_need_date, project_id, project_task_id, target_bo, target_id, '
            'target_line_id, target_schedule_id, qty, uom_id, allocated_amount, '
            'cost_center_id, expense_account_code, asset_category_code, '
            'charge_basis, status, created_at, updated_at) '
            "VALUES (?, ?, ?, ?, ?, ?, ?, 'receipt', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "
            "'active', ?, ?)" % _allocation_table(),
            [source.get('demand_bo'), source.get('demand_id'),
             source.get('demand_line_id'), source.get('demand_line_no'),
             source.get('demand_need_date'), source.get('project_id'),
             source.get('project_task_id'), receipt_id, line.get('id'),
             schedule['id'], float(qty), source.get('uom_id'),
             source.get('allocated_amount'), source.get('cost_center_id'),
             source.get('expense_account_code'),
             source.get('asset_category_code'),
             source.get('charge_basis') or 'inventory', now, now])

    # ------------------------------------------------------------------ 校验
    def _require_document_type(self, type_id: Any) -> Dict[str, Any]:
        if _blank(type_id):
            raise ReceiptError('单据类型必填', field_name='document_type_id',
                               rule='RC_DOC_TYPE_INVALID')
        rows = self.ds.query(
            'SELECT id, code, scope_bo, level, document_category FROM %s '
            'WHERE id = ?' % _type_table(), [type_id])
        if not rows:
            raise ReceiptError('单据类型不存在', field_name='document_type_id',
                               rule='RC_DOC_TYPE_INVALID')
        row = rows[0]
        if row.get('scope_bo') != 'receipt' or row.get('level') != 'header':
            raise ReceiptError('单据类型必须是收货单抬头类型',
                               field_name='document_type_id',
                               rule='RC_DOC_TYPE_INVALID')
        if row.get('document_category') not in DOC_CATEGORIES:
            raise ReceiptError('收货单类型的方向必须是 standard / return / red',
                               field_name='document_type_id',
                               rule='RC_DOC_TYPE_INVALID')
        return row

    def _header_type(self, category: str) -> Dict[str, Any]:
        rows = self.ds.query(
            "SELECT id, code, document_category FROM %s WHERE scope_bo = 'receipt' "
            "AND level = 'header' AND document_category = ? ORDER BY id LIMIT 1"
            % _type_table(), [category])
        if not rows:
            raise ReceiptError(
                '缺少收货单类型（document_category=%s）' % category,
                field_name='document_type_id', rule='RC_DOC_TYPE_INVALID')
        return rows[0]

    def standard_header_type(self) -> Dict[str, Any]:
        return self._header_type(DOC_CATEGORY_STANDARD)

    def _red_header_type(self) -> Dict[str, Any]:
        return self._header_type(DOC_CATEGORY_RED)

    def allocate_reversal_no(self, receipt_id: Any,
                             receipt_date: Optional[str] = None) -> str:
        """红字单取号（R-RC-8：必须在开事务前调用，供 BO Action 用）。"""
        header = self._require_header(receipt_id)
        date = receipt_date or header.get('receipt_date')
        red_no = self.allocate_receipt_no(self._red_header_type()['id'], date)
        if _blank(red_no):
            raise ReceiptError('缺少红字收货单类型或编号序列',
                               field_name='receipt_no', rule='RC_NUMBER_REQUIRED')
        return red_no

    def _validate_line(self, line: Dict[str, Any], order: Dict[str, Any],
                       doc_type: Dict[str, Any],
                       for_post: bool = False) -> Dict[str, Any]:
        """R-RC-1 ~ R-RC-4 / R-RC-15 / R-RC-17 + 冗余列一致性。"""
        line = dict(line or {})
        source_type = 'purchase_order'
        schedule_id = line.get('schedule_id')
        if _blank(schedule_id):
            raise ReceiptError(
                'PO 来源的收货行必须挂到货计划行',
                field_name='schedule_id', rule='RC_SCHEDULE_INVALID')
        schedule = self._load_schedule(schedule_id)
        if schedule is None:
            raise ReceiptError('计划行不存在', field_name='schedule_id',
                               rule='RC_SCHEDULE_INVALID')
        if schedule.get('schedule_kind') not in SCHEDULE_KIND_ALLOWED:
            raise ReceiptError('收货行只能挂到货 / 服务计划行',
                               field_name='schedule_id', rule='RC_SCHEDULE_INVALID')
        if for_post and schedule.get('status') not in SCHEDULE_PENDING_STATUSES:
            raise ReceiptError('计划行状态不可收货（需 planned / confirmed）',
                               field_name='schedule_id', rule='RC_SCHEDULE_INVALID')
        if schedule.get('completion_source') == COMPLETION_SOURCE_SHORT_CLOSE:
            raise ReceiptError('计划行已短收结案，禁止再收货',
                               field_name='schedule_id', rule='RC_SCHEDULE_CLOSED')
        if schedule.get('order_id') != order['id']:
            raise ReceiptError('计划行不属于该收货单的来源订单',
                               field_name='schedule_id', rule='RC_SCHEDULE_INVALID')

        order_line = self._load_order_line(schedule.get('line_id'))
        if order_line is None:
            raise ReceiptError('计划行对应的订单行不存在',
                               field_name='schedule_id', rule='RC_SCHEDULE_INVALID')
        for field, expected in (('order_line_id', order_line['id']),
                                ('order_id', order['id']),
                                ('item_id', order_line.get('item_id')),
                                ('uom_id', order_line.get('uom_id'))):
            if _blank(line.get(field)) or _blank(expected):
                continue
            if int(line[field]) != int(expected):
                raise ReceiptError(
                    '收货行 %s 与计划行反查结果不一致' % field,
                    field_name=field, rule='RC_LINE_MISMATCH')

        received = _dec(line.get('qty_received'), 'qty_received')
        if received <= 0:
            raise ReceiptError('收货数量必须大于 0', field_name='qty_received',
                               rule='RC_QTY_INVALID')
        rejected = _dec(line.get('qty_rejected') or 0, 'qty_rejected')
        if rejected < 0 or rejected > received:
            raise ReceiptError('拒收数量须在 0 ~ 收货数量之间',
                               field_name='qty_rejected', rule='RC_QTY_INVALID')
        if rejected > 0:
            if _blank(line.get('rejection_reason_code')):
                raise ReceiptError('存在拒收时必须填拒收原因',
                                   field_name='rejection_reason_code',
                                   rule='RC_REJECTION_INCOMPLETE')
            if _blank(line.get('rejection_disposition')):
                raise ReceiptError('存在拒收时必须填拒收处置',
                                   field_name='rejection_disposition',
                                   rule='RC_REJECTION_INCOMPLETE')
            if line['rejection_disposition'] not in REJECTION_DISPOSITIONS:
                raise ReceiptError('拒收处置取值非法',
                                   field_name='rejection_disposition',
                                   rule='RC_REJECTION_INCOMPLETE')
        self._assert_location_active(line.get('putaway_location_id'))

        return {
            'line': line,
            'schedule': schedule,
            'order_line': order_line,
            'net': _q4(received - rejected),
            'rejected': _q4(rejected),
        }

    def _validate_transfer_line(self, line: Dict[str, Any],
                                transfer_order: Dict[str, Any],
                                doc_type: Dict[str, Any],
                                for_post: bool = False) -> Dict[str, Any]:
        """TO 来源行校验（spec §7.2）：`source_line_id` 反查 + 通用数量校验。

        不要求 `schedule_id` / `order_id`；不校验供应商、超收容差等 PO 专属口径。
        """
        line = dict(line or {})
        source_line_id = line.get('source_line_id')
        if _blank(source_line_id):
            raise ReceiptError(
                '调拨单来源的收货行必须挂调拨行（source_line_id）',
                field_name='source_line_id', rule='RC_TRANSFER_LINE_INVALID')
        source_line = self._load_transfer_line(source_line_id)
        if source_line is None:
            raise ReceiptError('调拨行不存在', field_name='source_line_id',
                               rule='RC_TRANSFER_LINE_INVALID')
        if str(source_line.get('transfer_order_id')) != str(transfer_order['id']):
            raise ReceiptError('调拨行不属于该收货单的来源调拨单',
                               field_name='source_line_id',
                               rule='RC_TRANSFER_LINE_INVALID')
        if str(source_line.get('status') or '').strip().lower() != 'open':
            raise ReceiptError('调拨行已关闭 / 已取消，禁止收货',
                               field_name='source_line_id',
                               rule='RC_TRANSFER_LINE_CLOSED')

        for field, expected in (('item_id', source_line.get('item_id')),
                                ('uom_id', source_line.get('uom_id'))):
            if _blank(line.get(field)) or _blank(expected):
                continue
            if str(line[field]) != str(expected):
                raise ReceiptError(
                    '收货行 %s 与调拨行反查结果不一致' % field,
                    field_name=field, rule='RC_LINE_MISMATCH')

        received = _dec(line.get('qty_received'), 'qty_received')
        if received <= 0:
            raise ReceiptError('收货数量必须大于 0', field_name='qty_received',
                               rule='RC_QTY_INVALID')
        rejected = _dec(line.get('qty_rejected') or 0, 'qty_rejected')
        if rejected < 0 or rejected > received:
            raise ReceiptError('拒收数量须在 0 ~ 收货数量之间',
                               field_name='qty_rejected', rule='RC_QTY_INVALID')
        if rejected > 0:
            if _blank(line.get('rejection_reason_code')):
                raise ReceiptError('存在拒收时必须填拒收原因',
                                   field_name='rejection_reason_code',
                                   rule='RC_REJECTION_INCOMPLETE')
            if _blank(line.get('rejection_disposition')):
                raise ReceiptError('存在拒收时必须填拒收处置',
                                   field_name='rejection_disposition',
                                   rule='RC_REJECTION_INCOMPLETE')
            if line['rejection_disposition'] not in REJECTION_DISPOSITIONS:
                raise ReceiptError('拒收处置取值非法',
                                   field_name='rejection_disposition',
                                   rule='RC_REJECTION_INCOMPLETE')
        self._assert_location_active(line.get('putaway_location_id'))

        return {
            'line': line,
            'transfer_line': source_line,
            'order_line': source_line,
            'schedule': None,
            'net': _q4(received - rejected),
            'rejected': _q4(rejected),
        }

    def _validate_work_order_line(self, line: Dict[str, Any],
                                  work_order: Dict[str, Any],
                                  doc_type: Dict[str, Any],
                                  for_post: bool = False) -> Dict[str, Any]:
        """生产工单来源行校验（P6c）：成品物料与数量由调用方显式给出。"""
        line = dict(line or {})
        if _blank(line.get('item_id')):
            raise ReceiptError('完工收货行必须指定成品物料',
                               field_name='item_id',
                               rule='RC_WORK_ORDER_LINE_INVALID')
        received = _dec(line.get('qty_received'), 'qty_received')
        if received <= 0:
            raise ReceiptError('收货数量必须大于 0', field_name='qty_received',
                               rule='RC_QTY_INVALID')
        rejected = _dec(line.get('qty_rejected') or 0, 'qty_rejected')
        if rejected < 0 or rejected > received:
            raise ReceiptError('拒收数量须在 0 ~ 收货数量之间',
                               field_name='qty_rejected', rule='RC_QTY_INVALID')
        if rejected > 0:
            if _blank(line.get('rejection_reason_code')):
                raise ReceiptError('存在拒收时必须填拒收原因',
                                   field_name='rejection_reason_code',
                                   rule='RC_REJECTION_INCOMPLETE')
            if _blank(line.get('rejection_disposition')):
                raise ReceiptError('存在拒收时必须填拒收处置',
                                   field_name='rejection_disposition',
                                   rule='RC_REJECTION_INCOMPLETE')
            if line['rejection_disposition'] not in REJECTION_DISPOSITIONS:
                raise ReceiptError('拒收处置取值非法',
                                   field_name='rejection_disposition',
                                   rule='RC_REJECTION_INCOMPLETE')
        self._assert_location_active(line.get('putaway_location_id'))
        return {
            'line': line,
            'work_order': work_order,
            'order_line': None,
            'schedule': None,
            'net': _q4(received - rejected),
            'rejected': _q4(rejected),
        }

    def _validate_unordered_line(self, line: Dict[str, Any],
                                 doc_type: Dict[str, Any] = None,
                                 for_post: bool = False) -> Dict[str, Any]:
        """无单收货行校验：不引用上游行 / 计划行，物料与单位由行内显式给出。

        Oracle 双开关中，组织参数在抬头校验，物料标志在本方法校验。
        """
        line = dict(line or {})
        if _blank(line.get('item_id')):
            raise ReceiptError('无单收货行必须指定物料', field_name='item_id',
                               rule='RC_UNORDERED_LINE_INVALID')
        if _blank(line.get('uom_id')):
            raise ReceiptError('无单收货行必须指定单位', field_name='uom_id',
                               rule='RC_UNORDERED_LINE_INVALID')
        received = _dec(line.get('qty_received'), 'qty_received')
        if received <= 0:
            raise ReceiptError('收货数量必须大于 0', field_name='qty_received',
                               rule='RC_QTY_INVALID')
        rejected = _dec(line.get('qty_rejected') or 0, 'qty_rejected')
        if rejected < 0 or rejected > received:
            raise ReceiptError('拒收数量须在 0 ~ 收货数量之间',
                               field_name='qty_rejected', rule='RC_QTY_INVALID')
        if rejected > 0:
            if _blank(line.get('rejection_reason_code')):
                raise ReceiptError('存在拒收时必须填拒收原因',
                                   field_name='rejection_reason_code',
                                   rule='RC_REJECTION_INCOMPLETE')
            if _blank(line.get('rejection_disposition')):
                raise ReceiptError('存在拒收时必须填拒收处置',
                                   field_name='rejection_disposition',
                                   rule='RC_REJECTION_INCOMPLETE')
            if line['rejection_disposition'] not in REJECTION_DISPOSITIONS:
                raise ReceiptError('拒收处置取值非法',
                                   field_name='rejection_disposition',
                                   rule='RC_REJECTION_INCOMPLETE')
        self._assert_item_unordered_allowed(line['item_id'])
        self._assert_location_active(line.get('putaway_location_id'))
        return {
            'line': line,
            'order_line': None,
            'schedule': None,
            'net': _q4(received - rejected),
            'rejected': _q4(rejected),
        }

    def _unordered_enabled(self, org_id: Any) -> bool:
        """组织参数 `allow_unordered_receipt`；未定义或未开启一律视为关闭。

        优先取本组织参数值，未配置则回落参数默认值（默认 false）。
        """
        try:
            rows = self.ds.query(
                'SELECT id, default_value FROM %s WHERE code = ? AND status = ?'
                % _param_table(), [UNORDERED_PARAM, 'active'])
            if not rows:
                return False
            value = rows[0].get('default_value')
            if not _blank(org_id):
                scoped = self.ds.query(
                    'SELECT value FROM %s WHERE control_parameter_id = ? '
                    "AND status = 'active' AND org_id = ? ORDER BY id DESC LIMIT 1"
                    % _param_value_table(), [rows[0]['id'], org_id])
                if scoped and not _blank(scoped[0].get('value')):
                    value = scoped[0]['value']
            return _truthy(value)
        except Exception as e:  # noqa: BLE001 - 单测库无参数表
            logger.debug('[receipt] 读取无单收货参数失败，按关闭处理: %s', e)
            return False

    def _assert_item_unordered_allowed(self, item_id: Any) -> None:
        """物料标志 `allow_unordered_receipt` 必须开启（Oracle 双开关之一）。"""
        try:
            rows = self._scoped_query(
                'items',
                'SELECT allow_unordered_receipt FROM items WHERE id = ?',
                [item_id])
        except Exception as e:  # noqa: BLE001 - 旧环境尚未加列
            logger.warning('[receipt] 读取物料无单收货开关失败: %s', e)
            raise ReceiptError('物料表缺少「允许无单收货」开关，请先执行迁移',
                               field_name='item_id',
                               rule='RC_UNORDERED_DISABLED') from e
        if not rows or not _truthy(rows[0].get('allow_unordered_receipt')):
            raise ReceiptError('物料未开启「允许无单收货」',
                               field_name='item_id',
                               rule='RC_UNORDERED_DISABLED')

    def _assert_location_active(self, location_id: Any) -> None:
        """R-RC-15：指定入库库位必须启用；库表缺失时 fail-open。"""
        if _blank(location_id):
            return
        try:
            rows = self.ds.query(
                'SELECT status FROM %s WHERE id = ?' % _location_table(),
                [location_id])
        except Exception as e:  # noqa: BLE001 - 旧环境无 locations 表
            logger.warning('[receipt] 读取库位失败（跳过校验）: %s', e)
            return
        if rows and rows[0].get('status') != 'active':
            raise ReceiptError('入库库位未启用', field_name='putaway_location_id',
                               rule='RC_LOCATION_INVALID')

    def _require_vendor(self, header: Dict[str, Any]) -> None:
        """PO 来源过账校验供应商 vendor 关系（同 R-PO-8）。"""
        party_id = header.get('supplier_party_id')
        if _blank(party_id):
            raise ReceiptError('采购收货必须指定供应商',
                               field_name='supplier_party_id',
                               rule='RC_SUPPLIER_REQUIRED')
        try:
            rows = self.ds.query(
                "SELECT 1 FROM %s WHERE role = 'vendor' "
                "AND COALESCE(status, 'active') = 'active' "
                'AND (party1_id = ? OR party2_id = ?) LIMIT 1'
                % _party_relation_table(), [party_id, party_id])
        except Exception as e:  # noqa: BLE001 - 无关系表时 fail-open
            logger.warning('[receipt] 读取 vendor 关系失败（跳过校验）: %s', e)
            return
        if not rows:
            raise ReceiptError(
                '供应商 %s 无有效的 vendor 关系' % party_id,
                field_name='supplier_party_id',
                rule='RC_SUPPLIER_RELATION_MISSING')

    # ------------------------------------------------------------------ 容差
    def _tolerance_ratio(self, header: Optional[Dict[str, Any]] = None) -> Decimal:
        """`receipt_over_tolerance_percent`（百分数）→ 倍数（5 → 0.05）。

        统一走 ControlParameterResolver：按法人 / 单据类型匹配参数行，
        具体度由 specificity_rank 决定；无命中行时回落 default_value。
        """
        percent = None
        try:
            from meta.services.control_parameter_service import (
                ControlParameterResolver)
            header = header or {}
            percent = ControlParameterResolver(self.ds).resolve(
                TOLERANCE_PARAM,
                {'org_id': header.get('org_id'),
                 'document_type_id': header.get('document_type_id')})
        except Exception as e:  # noqa: BLE001 - 单测库无参数表
            logger.debug('[receipt] 读取超收容差失败，按 0 处理: %s', e)
        try:
            return _dec(percent or 0) / Decimal('100')
        except ReceiptError:
            return Decimal('0')

    # ------------------------------------------------------------------ 默认值
    def _legal_entity_of(self, org_id: Any) -> Optional[Any]:
        """沿组织层级上溯 legal_entity 职能组织（INV-IT-2 唯一真源）。

        解析失败（旧库缺职能表 / 测试替身）返回 None，由调用方回退快照。
        """
        if _blank(org_id):
            return None
        try:
            from meta.services.transfer_order_guard_service import (
                TransferOrderGuardService)
            return TransferOrderGuardService(
                self.ds)._resolve_org_legal_entity(org_id)
        except Exception as error:  # noqa: BLE001 - 组织表缺失时回退旧口径
            logger.debug('[receipt] 组织 %s 法人上溯失败: %s', org_id, error)
            return None

    def _apply_header_defaults(self, header: Dict[str, Any],
                               order: Dict[str, Any]) -> Dict[str, Any]:
        """[DP-10 2026-11-22] 抬头默认值按 YAML `defaults:` 声明解析。

        来源是采购订单头，经 extra_context 传入；库存组织推导与全部业务校验
        （法人一致 / 组织职能 / 库位组织）仍留在这里，错误码不变。
        """
        header = self._declared_header_defaults(header, order)
        header['source_doc_type'] = SOURCE_PURCHASE_ORDER
        if _blank(header.get('org_id')):
            raise ReceiptError('无法推导收货方法人（org_id）',
                               field_name='org_id', rule='RC_ORG_REQUIRED')
        # [INV-IT-2 2026-11-19] 收货法人 = 收货组织沿层级上溯的法人；
        # PO 侧以 org_id（采购方法人 / 财务归属）为准，purchase_org_id 只是
        # 采购职能组织（集采时可属其他法人，不参与拦截）；快照仅在上溯失败时回退。
        receiving_le = self._legal_entity_of(header['org_id']) or header['org_id']
        order_org = order.get('org_id') or order.get('purchase_legal_entity_id')
        order_le = self._legal_entity_of(order_org) or order_org
        if not _blank(order_le) and str(receiving_le) != str(order_le):
            raise ReceiptError(
                '收货法人 %s 与采购订单法人 %s 不一致（跨法人采购需走内部购销 ISO）'
                % (receiving_le, order_le),
                field_name='org_id', rule='RC_LEGAL_ENTITY_MISMATCH')
        # TBD-6：PO 来源收货库存组织 = 采购组织（须具备 inventory 职能），否则留空
        if _blank(header.get('inventory_org_id')):
            header['inventory_org_id'] = self._inventory_org_from_purchase(order)
        self._validate_inventory_org(header)
        # TBD-7：收货库位所属组织（org_id 非空时）须等于收货库存组织
        self._validate_location_org(header)
        return header

    def _declared_header_defaults(self, header: Dict[str, Any],
                                  order: Dict[str, Any]) -> Dict[str, Any]:
        try:
            from meta.core.models import registry, resolve_write_anchor
            from meta.core.defaults_resolver import apply_defaults
            from meta.services import default_resolvers  # noqa: F401 - 注册来源

            meta_obj = registry.get('receipt')
            anchor = (resolve_write_anchor(meta_obj) if meta_obj else None) or meta_obj
            if anchor is None:
                return dict(header)
            return apply_defaults(
                anchor, header, mode='create', data_source=self.ds,
                extra_context={'_source_order': order})
        except Exception as e:
            logger.warning('[receipt] 默认值声明解析失败（不阻断创建）: %s', e)
            return dict(header)

    def _inventory_org_from_purchase(self, order: Dict[str, Any]) -> Optional[Any]:
        """采购订单来源的收货库存组织：`purchase_org_id` 具 inventory 职能才取。"""
        purchase_org_id = order.get('purchase_org_id')
        if _blank(purchase_org_id):
            return None
        try:
            if self._inventory_guard()._org_has_function(
                    purchase_org_id, FUNCTION_INVENTORY):
                return purchase_org_id
        except Exception as e:  # noqa: BLE001 - 旧环境 / 替身缺职能表
            logger.debug('[receipt] 读取采购组织 %s 职能失败，留空库存组织: %s',
                         purchase_org_id, e)
        return None

    def _inventory_guard(self):
        """复用调拨守卫的组织读取 / 上溯口径（不重写法人与职能解析）。"""
        from meta.services.transfer_order_guard_service import (
            TransferOrderGuardService)
        return TransferOrderGuardService(self.ds)

    def _validate_inventory_org(self, header: Dict[str, Any]) -> None:
        """TBD-6：收货库存组织非空时校验（存在且启用 / 库存职能 / 法人一致）。"""
        inventory_org_id = header.get('inventory_org_id')
        if _blank(inventory_org_id):
            return
        guard = self._inventory_guard()
        try:
            org = guard._load_org(inventory_org_id)
        except Exception as e:  # noqa: BLE001 - 旧环境 / 替身缺组织表
            logger.debug('[receipt] 读取组织 %s 失败，跳过库存组织校验: %s',
                         inventory_org_id, e)
            return
        status = str((org or {}).get('status') or '').strip().lower()
        if org is None or (status and status != 'active'):
            raise ReceiptError(
                '收货库存组织 %s 不存在或未启用' % inventory_org_id,
                field_name='inventory_org_id', rule='RC_INVENTORY_ORG_INVALID')
        if not guard._org_has_function(inventory_org_id, FUNCTION_INVENTORY):
            raise ReceiptError(
                '收货库存组织 %s 不具备库存职能' % inventory_org_id,
                field_name='inventory_org_id',
                rule='RC_INVENTORY_ORG_NOT_INVENTORY')
        legal_entity_id = guard._resolve_org_legal_entity(inventory_org_id)
        if _blank(legal_entity_id) \
                or str(legal_entity_id) != str(header.get('org_id')):
            raise ReceiptError(
                '收货库存组织 %s 所属法人 %s 与收货单法人 %s 不一致'
                % (inventory_org_id, legal_entity_id, header.get('org_id')),
                field_name='inventory_org_id',
                rule='RC_INVENTORY_ORG_LEGAL_MISMATCH')

    def _validate_location_org(self, header: Dict[str, Any]) -> None:
        """TBD-7：收货库位 `locations.org_id` 非空时须等于收货库存组织。

        库存组织为空时回退收货法人 `org_id`；库位未归属（NULL）或旧库缺列放行。
        """
        location_id = header.get('deliver_to_location_id')
        if _blank(location_id):
            return
        inventory_org_id = header.get('inventory_org_id')
        if _blank(inventory_org_id):
            inventory_org_id = header.get('org_id')
        if _blank(inventory_org_id):
            return
        try:
            rows = self._scoped_query(
                'locations',
                'SELECT id, org_id FROM locations WHERE id = ?', [location_id])
        except Exception as e:  # noqa: BLE001 - 旧库缺 org_id 列不阻断
            logger.debug('[receipt] 读取库位 %s 归属失败，跳过校验: %s',
                         location_id, e)
            return
        if not rows:
            return
        location_org = rows[0].get('org_id')
        if _blank(location_org):
            return
        if str(location_org) != str(inventory_org_id):
            raise ReceiptError(
                '收货库位 %s 所属组织 %s 与收货库存组织 %s 不一致'
                % (location_id, location_org, inventory_org_id),
                field_name='deliver_to_location_id',
                rule='RC_LOCATION_ORG_MISMATCH')

    # ------------------------------------------------------------------ 持久化
    #: 收货头旧列 → deliveries 列（其余同名列直通）
    _HEADER_WRITE_MAP = {
        'receipt_no': 'delivery_no',
        'receipt_date': 'planned_date',
        'actual_arrival_date': 'arrived_at',
        'supplier_delivery_no': 'asn_no',
        'deliver_to_location_id': 'to_location_id',
        'reversal_of_receipt_id': 'reversal_of_id',
    }

    def _delivery_fields(self, row: Dict[str, Any]):
        """派生统一交付的 (doc_type, direction, title_transfer_point)。"""
        category = None
        if not _blank(row.get('document_type_id')):
            try:
                category = self._require_document_type(
                    row['document_type_id']).get('document_category')
            except ReceiptError:
                category = None
        source = str(row.get('source_doc_type') or '').strip()
        kind = DELIVERY_KIND_BY_CATEGORY.get(category)
        if kind:
            return kind
        if source == SOURCE_TRANSFER_ORDER:
            return 'internal_transfer', 'internal', 'arrival'
        if source == SOURCE_WORK_ORDER:
            return 'purchase_delivery', 'internal', 'arrival'
        if source == 'sales_return':
            return 'sales_return', 'inbound', 'arrival'
        return 'purchase_delivery', 'inbound', 'arrival'

    def _insert_header(self, row: Dict[str, Any]) -> int:
        data: Dict[str, Any] = {}
        for key, value in row.items():
            if key in ('received_from_party_id', 'supplier_party_id'):
                continue
            data[self._HEADER_WRITE_MAP.get(key, key)] = value
        # 统一模型只保留 from_party_id：优先 supplier_party_id，其次来源方
        party = row.get('supplier_party_id')
        if _blank(party):
            party = row.get('received_from_party_id')
        if not _blank(party):
            data['from_party_id'] = party
        doc_type, direction, point = self._delivery_fields(row)
        data['doc_type'] = doc_type
        data['direction'] = direction
        data['title_transfer_point'] = point

        columns = list(data.keys())
        sql = 'INSERT INTO %s (%s) VALUES (%s)' % (
            _write_header_table(), ', '.join(columns),
            ', '.join(['?'] * len(columns)))
        cursor = self.ds.execute(sql, [data[c] for c in columns])
        return int(getattr(cursor, 'lastrowid', 0) or 0)

    def _insert_line(self, receipt_id: Any, item: Dict[str, Any], now: str) -> int:
        qty_received = float(item.get('qty_received') or 0)
        cursor = self.ds.execute(
            'INSERT INTO %s (delivery_id, line_no, schedule_id, source_line_id, '
            'order_id, order_line_id, item_id, project_task_id, uom_id, '
            'planned_qty, arrived_qty, '
            'rejected_qty, rejection_reason_code, rejection_disposition, lot_no, '
            'serial_no, putaway_location_id, status, reversal_of_line_id, '
            'created_at, updated_at) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)'
            % _write_line_table(),
            [receipt_id, item.get('line_no'), item.get('schedule_id'),
             item.get('source_line_id'), item.get('order_id'),
             item.get('order_line_id'), item.get('item_id'),
             item.get('project_task_id'), item.get('uom_id'),
             qty_received, qty_received,
             float(item.get('qty_rejected') or 0),
             item.get('rejection_reason_code'), item.get('rejection_disposition'),
             item.get('lot_no'), item.get('serial_no'),
             item.get('putaway_location_id'), item.get('status') or STATUS_DRAFT,
             item.get('reversal_of_line_id'), now, now])
        return int(getattr(cursor, 'lastrowid', 0) or 0)

    def _mark_lines_posted(self, delivery_id: Any, now: str) -> None:
        """行过账：posted_qty = 到货量 - 拒收量（净收）。"""
        self.ds.execute(
            'UPDATE %s SET status = ?, '
            'posted_qty = COALESCE(arrived_qty, 0) - COALESCE(rejected_qty, 0), '
            'updated_at = ? WHERE delivery_id = ? AND status = ?'
            % _write_line_table(),
            [STATUS_POSTED, now, delivery_id, STATUS_DRAFT])

    def _mark_header_posted(self, delivery_id: Any,
                            actual_arrival_date: Optional[str],
                            now: str) -> None:
        """写里程碑时间戳并按 `derive_status` 派生抬头状态（T4 §12.4）。

        `posted` 事实按方向落 `posted_in_at` / `posted_out_at`；
        旧夹具缺 `deliveries` 列时逐列降级。
        """
        facts = delivery_facts(self.ds, delivery_id) or {}
        columns = table_columns(self.ds, _write_header_table())
        direction = str(facts.get('direction') or 'inbound')
        fields = {
            'arrived_at': (actual_arrival_date or facts.get('arrived_at')
                           or facts.get('planned_date') or now),
            'posted_at': facts.get('posted_at') or now,
        }
        if direction in ('inbound', 'internal') and 'posted_in_at' in columns:
            fields['posted_in_at'] = facts.get('posted_in_at') or now
        if direction in ('outbound', 'internal') and 'posted_out_at' in columns:
            fields['posted_out_at'] = facts.get('posted_out_at') or now
        cfg = load_type_config(self.ds, facts.get('document_type_id'),
                               facts.get('doc_type'), direction=direction)
        try:
            advance_milestone(self.ds, delivery_id, fields, cfg=cfg,
                              allowed_from=(STATUS_DRAFT,))
        except DeliveryStateError as error:
            raise ReceiptError('仅草稿收货单可过账', field_name='status',
                               rule='RC_STATE_INVALID') from error

    def _normalized_payload(self, checked: Dict[str, Any],
                            for_update: bool = False) -> Dict[str, Any]:
        line = checked['line']
        order_line = checked['order_line']
        values = {
            'schedule_id': checked['schedule']['id'],
            'order_id': checked['schedule']['order_id'],
            'order_line_id': order_line['id'],
            'item_id': order_line.get('item_id'),
            'uom_id': order_line.get('uom_id'),
            'qty_received': float(line.get('qty_received')),
            'qty_rejected': float(line.get('qty_rejected') or 0),
            'rejection_reason_code': line.get('rejection_reason_code'),
            'rejection_disposition': line.get('rejection_disposition'),
            'lot_no': line.get('lot_no'),
            'serial_no': line.get('serial_no'),
            'putaway_location_id': line.get('putaway_location_id'),
        }
        return values

    def _normalized_transfer_payload(self, checked: Dict[str, Any],
                                     for_update: bool = False) -> Dict[str, Any]:
        """TO 来源行归一化（spec §7.2：schedule_id / order_id 置空）。"""
        line = checked['line']
        source_line = checked['transfer_line']
        return {
            'schedule_id': None,
            'source_line_id': source_line['id'],
            'order_id': None,
            'order_line_id': None,
            'item_id': source_line.get('item_id'),
            'uom_id': source_line.get('uom_id'),
            'qty_received': float(line.get('qty_received')),
            'qty_rejected': float(line.get('qty_rejected') or 0),
            'rejection_reason_code': line.get('rejection_reason_code'),
            'rejection_disposition': line.get('rejection_disposition'),
            'lot_no': line.get('lot_no'),
            'serial_no': line.get('serial_no'),
            'putaway_location_id': line.get('putaway_location_id'),
        }

    def _normalized_work_order_payload(self, checked: Dict[str, Any]) -> Dict[str, Any]:
        """完工行归一化：schedule / order 字段置空，成品与数量取行内值。"""
        line = checked['line']
        return {
            'schedule_id': None,
            'source_line_id': None,
            'order_id': None,
            'order_line_id': None,
            'item_id': line.get('item_id'),
            'uom_id': line.get('uom_id'),
            'qty_received': float(line.get('qty_received')),
            'qty_rejected': float(line.get('qty_rejected') or 0),
            'rejection_reason_code': line.get('rejection_reason_code'),
            'rejection_disposition': line.get('rejection_disposition'),
            'lot_no': line.get('lot_no'),
            'serial_no': line.get('serial_no'),
            'putaway_location_id': line.get('putaway_location_id'),
        }

    def _normalized_unordered_payload(self, checked: Dict[str, Any]) -> Dict[str, Any]:
        """无单收货行归一化：与完工行一致（无 schedule / order 冗余）。"""
        return self._normalized_work_order_payload(checked)

    # ------------------------------------------------------------------ 读取
    def _load_order(self, order_id: Any) -> Optional[Dict[str, Any]]:
        if _blank(order_id):
            return None
        rows = self.ds.query(
            'SELECT id, order_no, document_type_id, org_id, purchase_org_id, '
            'purchase_legal_entity_id, supplier_party_id, origin_purchase_order_id, '
            'origin_delivery_id, return_reason, '
            'project_id, deliver_to_location_id FROM %s WHERE id = ?' % _order_table(),
            [order_id])
        return rows[0] if rows else None

    def _load_order_line(self, line_id: Any) -> Optional[Dict[str, Any]]:
        if _blank(line_id):
            return None
        rows = self.ds.query(
            'SELECT id, order_id, item_id, uom_id FROM %s WHERE id = ?'
            % _order_line_table(), [line_id])
        return rows[0] if rows else None

    # ------------------------------------------------------- 采购退货（D6）
    def _order_category(self, order: Dict[str, Any]) -> Optional[str]:
        """来源采购订单的 document_category（未绑定类型时按 standard）。"""
        type_id = (order or {}).get('document_type_id')
        if _blank(type_id):
            return None
        rows = self.ds.query(
            'SELECT document_category FROM %s WHERE id = ?' % _type_table(),
            [type_id])
        if not rows:
            return None
        return (rows[0].get('document_category') or '').strip() or None

    def _assert_category_consistency(self, order: Dict[str, Any],
                                     doc_type: Dict[str, Any]) -> None:
        """D13：收货单类别必须与来源采购订单类别一致（红字单除外）。"""
        receipt_category = doc_type.get('document_category')
        if receipt_category == DOC_CATEGORY_RED:
            return
        order_category = self._order_category(order) or DOC_CATEGORY_STANDARD
        if order_category != receipt_category:
            raise ReceiptError(
                '收货单类别（%s）与来源采购订单类别（%s）不一致'
                % (receipt_category, order_category),
                field_name='document_type_id', rule='RC_CATEGORY_MISMATCH')

    def recompute_schedule_returned(self, schedule_id: Any,
                                    now: Optional[str] = None) -> Decimal:
        """按已过账退货行聚合重算 returned_qty（幂等，不做增量）。"""
        if _blank(schedule_id):
            return _q4(Decimal('0'))
        rows = self.ds.query(
            'SELECT COALESCE(SUM(l.qty_received - l.qty_rejected), 0) AS qty '
            'FROM %s l '
            'JOIN %s r ON r.id = l.receipt_id '
            'JOIN %s t ON t.id = r.document_type_id '
            'WHERE l.schedule_id = ? AND l.status = ? AND r.status = ? '
            'AND t.document_category = ?'
            % (_line_table(), _header_table(), _type_table()),
            [schedule_id, STATUS_POSTED, STATUS_POSTED, DOC_CATEGORY_RETURN])
        value = _q4(_dec(rows[0].get('qty') if rows else 0))
        self.ds.execute(
            'UPDATE %s SET returned_qty = ?, updated_at = ? WHERE id = ?'
            % _schedule_table(), [float(value), now or _now(), schedule_id])
        return value

    def _serial_infra_ready(self) -> bool:
        """序列号基础设施是否就绪（部分轻量替身库不含该域，直接 no-op）。"""
        rows = self.ds.query(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name IN "
            "('items', 'serial_numbers', 'serial_number_transactions', "
            "'serial_number_links')")
        return len(rows) == 4

    def _precheck_receipt_return_serials(self, header: Dict[str, Any]) -> None:
        if not self._serial_infra_ready():
            return
        from meta.services.serial_number_service import SerialNumberService
        SerialNumberService(self.ds).precheck_receipt_return(header['id'])

    def _register_receipt_return_serials(self, header: Dict[str, Any],
                                         txns: Dict[int, Any]) -> None:
        if not self._serial_infra_ready():
            return
        from meta.services.serial_number_service import SerialNumberService
        SerialNumberService(self.ds).register_receipt_return(header['id'], txns)

    def _load_transfer_order(self, transfer_order_id: Any) -> Optional[Dict[str, Any]]:
        if _blank(transfer_order_id):
            return None
        rows = self._scoped_query(
            'transfer_orders',
            'SELECT id, transfer_order_no, status, legal_entity_id, '
            'from_org_id, to_org_id, to_location_id '
            'FROM transfer_orders WHERE id = ?', [transfer_order_id])
        return rows[0] if rows else None

    def _load_work_order(self, work_order_id: Any) -> Optional[Dict[str, Any]]:
        if _blank(work_order_id):
            return None
        rows = self._scoped_query(
            'work_orders',
            'SELECT id, work_order_no, order_type, status '
            'FROM work_orders WHERE id = ?', [work_order_id])
        return rows[0] if rows else None

    def _load_transfer_line(self, line_id: Any) -> Optional[Dict[str, Any]]:
        if _blank(line_id):
            return None
        rows = self._scoped_query(
            'transfer_order_lines',
            'SELECT id, transfer_order_id, line_no, item_id, uom_id, qty, '
            'qty_shipped, qty_received, status '
            'FROM transfer_order_lines WHERE id = ?', [line_id])
        return rows[0] if rows else None

    def _transfer_open_lines(self, transfer_order_id: Any,
                             line_ids: Optional[List[Any]] = None,
                             ) -> List[Any]:
        """发运余量 > 0 的调拨行（可限定 line_ids），返回 [(row, balance)]。"""
        rows = self._scoped_query(
            'transfer_order_lines',
            'SELECT id, line_no, item_id, uom_id, qty, qty_shipped, '
            'qty_received, status FROM transfer_order_lines '
            'WHERE transfer_order_id = ? ORDER BY line_no, id',
            [transfer_order_id])
        wanted = {str(x) for x in line_ids} if line_ids else None
        result = []
        for row in rows:
            if str(row.get('status') or '').strip().lower() != 'open':
                continue
            if wanted is not None and str(row['id']) not in wanted:
                continue
            balance = _q4(_dec(row.get('qty_shipped') or 0)
                          - _dec(row.get('qty_received') or 0))
            if balance > 0:
                result.append((row, balance))
        return result

    def _load_schedule(self, schedule_id: Any) -> Optional[Dict[str, Any]]:
        if _blank(schedule_id):
            return None
        rows = self.ds.query(
            'SELECT id, order_id, line_id, schedule_kind, promised_qty, status, '
            'completion_source, completion_prev_status, '
            'COALESCE(received_qty, 0) AS received_qty, '
            'COALESCE(rejected_qty, 0) AS rejected_qty '
            'FROM %s WHERE id = ?' % _schedule_table(), [schedule_id])
        return rows[0] if rows else None

    def _load_schedule_context(self, line: Dict[str, Any]) -> Dict[str, Any]:
        schedule = self._load_schedule(line.get('schedule_id'))
        net = _q4(_dec(line.get('qty_received') or 0)
                  - _dec(line.get('qty_rejected') or 0))
        return {'line': line, 'schedule': schedule, 'net': net}

    def _require_header(self, receipt_id: Any) -> Dict[str, Any]:
        if _blank(receipt_id):
            raise ReceiptError('收货单 ID 不能为空', field_name='id',
                               rule='RC_NOT_FOUND')
        rows = self.ds.query(
            'SELECT id, receipt_no, document_type_id, receipt_date, '
            'actual_arrival_date, source_doc_type, source_doc_id, source_doc_no, '
            'received_from_party_id, reason_code, '
            'supplier_party_id, supplier_delivery_no, org_id, purchase_org_id, '
            'inventory_org_id, deliver_to_location_id, project_id, received_by, '
            'status, reversal_of_receipt_id FROM %s WHERE id = ?' % _header_table(),
            [receipt_id])
        if not rows:
            raise ReceiptError('收货单不存在', field_name='id',
                               rule='RC_NOT_FOUND')
        return rows[0]

    def _load_lines(self, receipt_id: Any,
                    status: Optional[str] = None) -> List[Dict[str, Any]]:
        sql = ('SELECT id, receipt_id, line_no, schedule_id, source_line_id, '
               'order_id, order_line_id, item_id, uom_id, qty_received, '
               'qty_rejected, rejection_reason_code, rejection_disposition, '
               'lot_no, serial_no, putaway_location_id, status, '
               'reversal_of_line_id FROM %s WHERE receipt_id = ?'
               % _line_table())
        params: List[Any] = [receipt_id]
        if status:
            sql += ' AND status = ?'
            params.append(status)
        return self.ds.query(sql + ' ORDER BY line_no, id', params)

    def _require_line(self, line_id: Any) -> Dict[str, Any]:
        rows = self.ds.query(
            'SELECT id, receipt_id, line_no, schedule_id, source_line_id, '
            'order_id, order_line_id, item_id, uom_id, qty_received, qty_rejected, '
            'rejection_reason_code, rejection_disposition, lot_no, serial_no, '
            'putaway_location_id, status, reversal_of_line_id FROM %s WHERE id = ?'
            % _line_table(), [line_id])
        if not rows:
            raise ReceiptError('收货行不存在', field_name='id', rule='RC_NOT_FOUND')
        return rows[0]

    def _reversal_exists(self, receipt_id: Any) -> bool:
        rows = self.ds.query(
            'SELECT 1 FROM %s WHERE reversal_of_receipt_id = ? '
            'AND status <> ? LIMIT 1' % _header_table(),
            [receipt_id, STATUS_CANCELLED])
        return bool(rows)

    # ------------------------------------------------- R-VI-48 发票占用守卫
    def _blocking_invoice_lines(self, receipt_id: Any) -> List[Any]:
        """返回存在未抵消 `ap_match` 消耗的收货行 ID（R-VI-48 / REV-01）。

        口径与 `v_doc_flow_consumed_qty` 一致（active 的 normal − red）。
        库未启用单据流（无视图）时返回空：不阻断未接入发票域的收货流程。
        """
        line_table = _line_table()
        line_cond, line_params = tenant_condition(line_table, self.ds)
        line_sql = 'SELECT id FROM %s WHERE receipt_id = ?' % line_table
        line_params_all = [receipt_id]
        if line_cond:
            line_sql += ' AND ' + line_cond
            line_params_all.extend(line_params)
        rows = self.ds.query(line_sql, line_params_all)
        line_ids = [str(row['id']) for row in rows if row.get('id') is not None]
        if not line_ids:
            return []
        placeholders = ', '.join(['?'] * len(line_ids))
        try:
            consumed = self.ds.query(
                'SELECT source_id, SUM(consumed_qty) AS consumed_qty '
                'FROM v_doc_flow_consumed_qty '
                "WHERE source_bo = 'receipt_line' AND pool = '{0}' "
                'AND source_id IN ({1}) GROUP BY source_id'
                .format(POOL_AP_MATCH, placeholders), line_ids)
        except Exception as error:  # noqa: BLE001 - 未启用单据流的库无此视图
            if 'no such table' not in str(error):
                raise
            logger.warning('[receipt] 消耗视图不可读，跳过发票占用校验: %s', error)
            return []
        return [row['source_id'] for row in consumed
                if float(row.get('consumed_qty') or 0) > 1e-6]

    def _blocking_invoice_nos(self, line_ids: List[Any]) -> List[str]:
        """占用发票号（best-effort；发票域未启用 / 无关联边时返回空）。"""
        ids = [str(value) for value in (line_ids or [])]
        if not ids:
            return []
        placeholders = ', '.join(['?'] * len(ids))
        e_cond, e_params = tenant_condition(
            'doc_flow_edges', self.ds, column_prefix='e.')
        l_cond, l_params = tenant_condition(
            'vendor_invoice_lines', self.ds, column_prefix='l.')
        vi_cond, vi_params = tenant_condition(
            'vendor_invoices', self.ds, column_prefix='vi.')
        sql = ('SELECT DISTINCT vi.invoice_no AS invoice_no '
               'FROM doc_flow_edges e '
               'JOIN vendor_invoice_lines l '
               'ON l.id = CAST(e.target_id AS INTEGER) '
               'JOIN vendor_invoices vi ON vi.id = l.invoice_id '
               "WHERE e.source_bo = 'receipt_line' AND e.pool = '{0}' "
               "AND e.status = 'active' AND e.quantity_sign = 'normal' "
               'AND e.source_id IN ({1})'.format(POOL_AP_MATCH, placeholders))
        params = list(ids)
        if e_cond:
            sql += ' AND ' + e_cond
            params.extend(e_params)
        if l_cond:
            sql += ' AND ' + l_cond
            params.extend(l_params)
        if vi_cond:
            sql += ' AND ' + vi_cond
            params.extend(vi_params)
        try:
            rows = self.ds.query(sql, params)
        except Exception as error:  # noqa: BLE001 - 采购发票域未启用的库
            logger.warning('[receipt] 无法解析占用发票号: %s', error)
            return []
        return [str(row['invoice_no']) for row in rows if row.get('invoice_no')]
