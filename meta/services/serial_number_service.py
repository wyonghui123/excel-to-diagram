# -*- coding: utf-8 -*-
"""序列号服务 —— 建档、录号校验、状态流转、过账登记与按号查历史（P6a）。

依据: docs/specs/p6-serial-number-model/spec.md §5 / §6
口径:
  · serial_numbers 是当前态投影；serial_transactions 是事件真相（D4）。
  · 唯一键 (item_id, org_id, serial_no)；跨组织同号允许（D2）。
  · 状态流转只走本服务的白名单，禁止任意跳转（D11）。
  · 数量账不加 serial_id；桥接放 serial_transactions.inventory_transaction_id（D5）。
  · 反冲只写反向事件并回退状态，不删除 document_serial_links（D13）。
  · 单据行 serial_no 只承载 qty=1 快捷录入；qty>1 必须已有等量 link（D7）。
"""

import logging
import sqlite3
from typing import Any, Dict, List, Optional

from meta.core.coercion import is_blank, now_str, as_float
from meta.core.document_status import (
    DOC_TYPE_RECEIPT as DOC_RECEIPT,
    DOC_TYPE_SHIPMENT as DOC_SHIPMENT,
    DOC_TYPE_TRANSFER_ORDER as DOC_TRANSFER,
)
from meta.core.hook_registry import get_hook
from meta.core.asset_rule_params import (
    PARAM_SERIAL_ALLOW_ISSUED_OUTBOUND,
    PARAM_SERIAL_BLANK_ISSUE_MODE,
    PARAM_SERIAL_STRICT_LOCATION,
    PARAM_SERIAL_RETURN_VALIDATE_MODE,
    typed_default,
)
from meta.core.parameter_reader import read_parameter
from meta.core.repository_support import require_row
from meta.core.state_machine_loader import get_state_machine
from meta.core.guard_support import is_blank as _blank
from meta.core.metadata_resolver import MetadataResolver
from meta.core.tenant_sql_guard import (
    tenant_scoped_execute, tenant_scoped_query,
)

logger = logging.getLogger(__name__)


def _serial_table() -> str:
    return MetadataResolver.table_name('serial_number')


def _serial_tx_table() -> str:
    return MetadataResolver.table_name('serial_transaction')


def _link_table() -> str:
    return MetadataResolver.table_name('document_serial_link')


def _item_table() -> str:
    return MetadataResolver.table_name('item')


def _org_table() -> str:
    return MetadataResolver.table_name('org')


def _location_table() -> str:
    return MetadataResolver.table_name('location')


def _receipt_table() -> str:
    return MetadataResolver.table_name('receipt')


def _receipt_line_table() -> str:
    return MetadataResolver.table_name('receipt_line')


def _shipment_table() -> str:
    return MetadataResolver.table_name('shipment')


def _shipment_line_table() -> str:
    return MetadataResolver.table_name('shipment_line')


def _inv_tx_table() -> str:
    return MetadataResolver.table_name('inventory_transaction')


DOC_ADJUSTMENT = 'inventory_adjustment'
DOC_COUNT = 'inventory_count'
DOC_WORK_ORDER = 'work_order'
#: [§17 G-14b] 履约行序列号预占：计划层只预占，不产生库存占用
DOC_FULFILLMENT_LINE = 'fulfillment_order_line'

TRANSFER_TABLE = 'transfer_orders'
TRANSFER_LINE_TABLE = 'transfer_order_lines'
ADJ_TABLE = 'inventory_adjustments'
ADJ_LINE_TABLE = 'inventory_adjustment_lines'
CNT_TABLE = 'inventory_counts'
CNT_LINE_TABLE = 'inventory_count_lines'
WORK_ORDER_TABLE = 'work_orders'
WORK_ORDER_COMPONENT_TABLE = 'work_order_components'

#: 单据行表映射（用于按行 id 补读 serial_no，兼容未加列的旧替身）
#: [B0] 惰性解析：模块导入期 registry 通常尚未加载，禁止在导入期调用无兜底的
#: MetadataResolver.table_name()。
_FIXED_LINE_TABLE_BY_DOC = {
    DOC_TRANSFER: TRANSFER_LINE_TABLE,
    DOC_ADJUSTMENT: ADJ_LINE_TABLE,
    DOC_COUNT: CNT_LINE_TABLE,
}


def _line_table_by_doc(doc_type: str) -> Optional[str]:
    """按单据类型返回行表名；YAML 声明的表名优先于固定映射。"""
    if doc_type == DOC_RECEIPT:
        return _receipt_line_table()
    if doc_type == DOC_SHIPMENT:
        return _shipment_line_table()
    return _FIXED_LINE_TABLE_BY_DOC.get(doc_type)

STATUS_DEFINED = 'defined'
STATUS_IN_STORES = 'in_stores'
STATUS_IN_TRANSIT = 'in_transit'
STATUS_ISSUED = 'issued'
STATUS_SHIPPED = 'shipped'
STATUS_CONSUMED = 'consumed'
STATUS_RETURNED = 'returned'
STATUS_SCRAPPED = 'scrapped'

USAGE_STATUSES = (STATUS_DEFINED, STATUS_IN_STORES, STATUS_IN_TRANSIT,
                  STATUS_ISSUED, STATUS_SHIPPED, STATUS_CONSUMED,
                  STATUS_RETURNED, STATUS_SCRAPPED)
QUALITY_STATUSES = ('unrestricted', 'inspection', 'blocked')
SOURCE_TYPES = ('received', 'produced', 'opening', 'issue_created')
RELATION_TYPES = ('assembly', 'packaging', 'transfer')

TXN_CREATE = 'create'
TXN_RECEIVE = 'receive'
TXN_SHIP = 'ship'
TXN_RETURN_VENDOR = 'return_to_vendor'
TXN_ADJUST = 'adjust'
TXN_STATUS_CHANGE = 'status_change'
TXN_TYPES = (TXN_CREATE, TXN_RECEIVE, 'issue', 'transfer_out', 'transfer_in',
             TXN_SHIP, TXN_RETURN_VENDOR, 'return', TXN_ADJUST,
             TXN_STATUS_CHANGE, 'scrap')

#: 状态流转白名单唯一真源 = meta/schemas/serial_number.yaml
#: （states 目录 + rules: type=state_transition）。scrapped 为终态，不可再流转。
def _usage_machine() -> Any:
    return get_state_machine('serial_number', 'usage_status')

#: 可发运 / 可领用的在库状态（§5 validate_line_serials）
OUTBOUND_ALLOWED = (STATUS_IN_STORES, STATUS_ISSUED)

#: 默认发运可用状态（issued 需参数 `asset.serial.allow_issued_outbound` 放行）
SHIP_ALLOWED = (STATUS_IN_STORES,)


def _truthy(value: Any) -> bool:
    return str(value).strip().lower() in ('1', 'true', 'yes', 'on')


def _mode(value: Any, default: str) -> str:
    text = str(value if value is not None else default).strip().lower()
    return text if text in ('off', 'warn', 'block') else default


def serial_schema_ready(ds: Any) -> bool:
    """P6a 前置：三表 + items 三开关齐全才启用录号钩子。

    未执行 v202 的库（含大量历史测试替身）应保持旧行为，调用方直接跳过。
    """
    try:
        rows = ds.query(
            'SELECT name FROM sqlite_master WHERE type = ? AND name IN (?, ?, ?)',
            ['table', _serial_table(), _serial_tx_table(), _link_table()])
        if len({row.get('name') for row in rows}) < 3:
            return False
        columns = {row.get('name') for row in ds.query(
            'PRAGMA table_info(%s)' % _item_table())}
        return {'serial_tracked', 'require_on_receipt',
                'require_on_issue'} <= columns
    except Exception:
        return False


class SerialNumberError(Exception):
    """序列号业务校验错误（拦截器转为 ValidationFailedError）。"""

    def __init__(self, message: str, field_name: Optional[str] = None,
                 rule: str = ''):
        super().__init__(message)
        self.field_name = field_name
        self.rule = rule


def _as_float(value: Any) -> float:
    return as_float(value, default=0.0)


def normalize_serial_no(value: Any) -> str:
    """序列号规范化（GAP-15）：全角/不换行空格转半角，去首尾空白，大小写敏感。"""
    text = str(value if value is not None else '')
    for source in ('\u3000', '\u00a0', '\t', '\r', '\n'):
        text = text.replace(source, ' ')
    return text.strip()


class SerialNumberService:
    """序列号主档 / 事件账 / 单据关系的唯一写入口。"""

    def __init__(self, data_source):
        self.ds = data_source

    # ------------------------------------------------------------------
    # 建档
    # ------------------------------------------------------------------
    def create_serial(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """手工建档：初始 usage_status=defined，并写 create 事件。"""
        data = self._validate_create_payload(payload)
        self._require_row(_org_table(), data['org_id'], '库存组织',
                          'SERIAL_ORG_NOT_FOUND')
        return self._insert_serial(data, STATUS_DEFINED, True)

    def create_or_get(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """幂等建号唯一入口：已存在返回既有主档，否则建号。

        并发同号由 v419 唯一索引兜底：INSERT 冲突后回读既有行返回。
        `usage_status` / `write_create_event` 供"接收即入库"路径（生产完工）使用。
        """
        data = dict(payload or {})
        item_id = data.get('item_id')
        org_id = data.get('org_id')
        serial_no = normalize_serial_no(data.get('serial_no'))
        data['serial_no'] = serial_no
        existing = None
        if not _blank(item_id) and not _blank(org_id) and serial_no:
            existing = self._find_serial(item_id, org_id, serial_no)
        if existing:
            return existing
        data = self._validate_create_payload(data)
        usage_status = str(data.get('usage_status') or STATUS_DEFINED)
        if usage_status not in USAGE_STATUSES:
            raise SerialNumberError('未知序列状态：%s' % usage_status,
                                    field_name='usage_status',
                                    rule='SERIAL_STATUS_INVALID')
        try:
            return self._insert_serial(
                data, usage_status, bool(data.get('write_create_event', True)))
        except SerialNumberError as error:
            if error.rule != 'SERIAL_DUPLICATE':
                raise
            existing = self._find_serial(
                data.get('item_id'), data.get('org_id'),
                normalize_serial_no(data.get('serial_no')))
            if existing:
                return existing
            raise

    def _validate_create_payload(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        data = dict(payload or {})
        item_id = data.get('item_id')
        org_id = data.get('org_id')
        serial_no = normalize_serial_no(data.get('serial_no'))
        if _blank(item_id):
            raise SerialNumberError('物料不能为空', field_name='item_id',
                                    rule='SERIAL_ITEM_REQUIRED')
        if _blank(org_id):
            raise SerialNumberError('库存组织不能为空', field_name='org_id',
                                    rule='SERIAL_ORG_REQUIRED')
        if not serial_no:
            raise SerialNumberError('序列号不能为空', field_name='serial_no',
                                    rule='SERIAL_NO_REQUIRED')
        if len(serial_no) > 64:
            raise SerialNumberError('序列号不能超过 64 个字符',
                                    field_name='serial_no',
                                    rule='SERIAL_NO_TOO_LONG')
        item = self._require_item(item_id)
        if not bool(item.get('serial_tracked')):
            raise SerialNumberError('该物料未启用序列号管理',
                                    field_name='item_id',
                                    rule='SERIAL_ITEM_NOT_TRACKED')
        source_type = str(data.get('source_type') or 'received')
        self._assert_source_type(source_type)
        quality_status = str(data.get('quality_status') or 'unrestricted')
        self._assert_quality_status(quality_status)
        if self._find_serial(item_id, org_id, serial_no):
            raise SerialNumberError(
                '同一物料同一组织下序列号已存在',
                field_name='serial_no', rule='SERIAL_DUPLICATE')
        data.update(item_id=item_id, org_id=org_id, serial_no=serial_no,
                    source_type=source_type, quality_status=quality_status)
        return data

    def _insert_serial(self, data: Dict[str, Any], usage_status: str,
                       write_create_event: bool) -> Dict[str, Any]:
        now = now_str()
        with self.ds.transaction():
            try:
                cursor = tenant_scoped_execute(self.ds, 
                    'INSERT INTO %s (item_id, org_id, serial_no, uii, batch_id, '
                    ' revision, usage_status, quality_status, current_location_id, '
                    ' parent_serial_id, relation_type, parent_item_id, source_type, '
                    ' source_doc_type, source_doc_id, received_at, produced_at, '
                    ' remark, created_at, updated_at) '
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
                    % _serial_table(),
                    [data.get('item_id'), data.get('org_id'),
                     data.get('serial_no'), data.get('uii'),
                     data.get('batch_id'), data.get('revision'), usage_status,
                     data.get('quality_status'), data.get('current_location_id'),
                     data.get('parent_serial_id'), data.get('relation_type'),
                     data.get('parent_item_id'), data.get('source_type'),
                     data.get('source_doc_type'), data.get('source_doc_id'),
                     data.get('received_at'), data.get('produced_at'),
                     data.get('remark'), now, now])
            except sqlite3.IntegrityError as exc:
                raise SerialNumberError(
                    '同一物料同一组织下序列号已存在',
                    field_name='serial_no',
                    rule='SERIAL_DUPLICATE') from exc
            serial_id = cursor.lastrowid
            if write_create_event:
                self._insert_txn(
                    serial_id, TXN_CREATE, now,
                    org_to_id=data.get('org_id'),
                    usage_to=usage_status,
                    quality_to=data.get('quality_status'),
                    doc_type=data.get('source_doc_type'),
                    doc_id=data.get('source_doc_id'),
                    remark=data.get('remark') or '建档')
        logger.info('[serial] created id=%s no=%s item=%s org=%s',
                    serial_id, data.get('serial_no'), data.get('item_id'),
                    data.get('org_id'))
        return {'id': serial_id, 'item_id': data.get('item_id'),
                'org_id': data.get('org_id'),
                'serial_no': data.get('serial_no'),
                'usage_status': usage_status}

    # ------------------------------------------------------------------
    # 行级录号校验
    # ------------------------------------------------------------------
    def validate_line_serials(self, item_id: Any, org_id: Any, qty: Any,
                              serials: Optional[List[Any]], direction: str,
                              doc: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
        """校验一行单据的序列号集合，返回主档行。

        · serial_tracked=0 时 serials 必须为空；
        · 数量必须等于 qty；同批不得重复；
        · out 方向所有号必须 in_stores / issued。
        """
        item = self._require_item(item_id)
        refs = list(serials or [])
        if not bool(item.get('serial_tracked')):
            if refs:
                raise SerialNumberError('该物料未启用序列号管理，不能录入序列号',
                                        field_name='serial_no',
                                        rule='SERIAL_ITEM_NOT_TRACKED')
            return []
        expected = int(_as_float(qty))
        if expected <= 0:
            raise SerialNumberError('数量必须大于 0', field_name='qty',
                                    rule='SERIAL_COUNT_MISMATCH')
        if len(refs) != expected:
            raise SerialNumberError(
                '序列号数量必须等于单据数量 %s，实际 %s' % (expected, len(refs)),
                field_name='serial_no', rule='SERIAL_COUNT_MISMATCH')

        seen = set()
        rows: List[Dict[str, Any]] = []
        for ref in refs:
            serial_no = self._serial_ref(ref)
            if serial_no in seen:
                raise SerialNumberError('同一行内序列号重复：%s' % serial_no,
                                        field_name='serial_no',
                                        rule='SERIAL_DUPLICATE_IN_LINE')
            seen.add(serial_no)
            row = self._find_serial(item_id, org_id, serial_no)
            if row is None:
                raise SerialNumberError('序列号不存在：%s' % serial_no,
                                        field_name='serial_no',
                                        rule='SERIAL_NOT_FOUND')
            self._assert_org(row, org_id)
            if direction == 'out' \
                    and row.get('usage_status') not in OUTBOUND_ALLOWED:
                raise SerialNumberError(
                    '序列号 %s 当前状态 %s 不可出库' % (
                        serial_no, row.get('usage_status')),
                    field_name='serial_no', rule='SERIAL_NOT_AVAILABLE')
            rows.append(row)
        return rows

    # ------------------------------------------------------------------
    # 过账前置校验（§6.1）
    # ------------------------------------------------------------------
    def precheck_receipt(self, receipt_id: Any) -> None:
        """收货过账前置：逐行校验快捷录入与 require_on_receipt 数量。"""
        lines = tenant_scoped_query(self.ds, 
            'SELECT * FROM %s WHERE receipt_id = ? AND status <> ?'
            % _receipt_line_table(), [receipt_id, 'cancelled'])
        for line in lines:
            net = _as_float(line.get('qty_received')) \
                - _as_float(line.get('qty_rejected'))
            self._precheck_line(line, net, DOC_RECEIPT, 'require_on_receipt',
                                'SERIAL_RECEIPT_COUNT_MISMATCH')

    def _param(self, code: str, org_id: Any) -> Any:
        """读取序列域控制参数（默认值取自 asset_rule_params 单一真源）。"""
        return read_parameter(self.ds, code, typed_default(code),
                              dims={'org_id': org_id})

    def _ship_allowed_statuses(self, org_id: Any) -> tuple:
        """R4：发运可用状态；issued 仅在参数放行时允许。"""
        if _truthy(self._param(PARAM_SERIAL_ALLOW_ISSUED_OUTBOUND, org_id)):
            return OUTBOUND_ALLOWED
        return SHIP_ALLOWED

    def _load_inv_txn(self, inv_tx_id: Any) -> Dict[str, Any]:
        """按 id 读库存事务行；无锚点 / 行不存在时返回空字典。"""
        if _blank(inv_tx_id):
            return {}
        rows = tenant_scoped_query(self.ds, 
            'SELECT * FROM %s WHERE id = ?' % _inv_tx_table(), [inv_tx_id])
        return rows[0] if rows else {}

    def _validate_ship_placement(self, serial: Dict[str, Any],
                                 txn: Dict[str, Any],
                                 strict_location: bool) -> None:
        """R2/R3：发运库位与批次一致性。

        库位仅在 `asset.serial.strict_location` 开启时阻断，否则告警；
        批次不一致一律阻断（D4）。
        """
        location_id = txn.get('location_id')
        actual_location = serial.get('current_location_id')
        if not _blank(location_id) and not _blank(actual_location) \
                and str(actual_location) != str(location_id):
            if strict_location:
                raise SerialNumberError(
                    '序列号 %s 库位 %s 与出库库位 %s 不一致' % (
                        serial.get('serial_no'), actual_location, location_id),
                    field_name='serial_no', rule='SERIAL_LOCATION_MISMATCH')
            logger.warning('[serial] 发运库位不一致（未开启强校验）serial=%s '
                           'actual=%s expect=%s', serial.get('serial_no'),
                           actual_location, location_id)
        batch_id = txn.get('batch_id')
        actual_batch = serial.get('batch_id')
        if not _blank(batch_id) and not _blank(actual_batch) \
                and str(actual_batch) != str(batch_id):
            raise SerialNumberError(
                '序列号 %s 批次 %s 与出库批次 %s 不一致' % (
                    serial.get('serial_no'), actual_batch, batch_id),
                field_name='serial_no', rule='SERIAL_BATCH_MISMATCH')

    def precheck_shipment(self, shipment_id: Any,
                          qty_map: Optional[Dict[Any, Any]] = None) -> None:
        """发运过账前置：零号门禁（R1）+ 逐行快捷录入与 require_on_issue 数量。

        `qty_map` 为本次发运行级实发量（`{line_id: shipped_qty}`）；缺省时按
        视图 `qty`（计划量）校验，兼容整单发运与既有调用方。
        """
        header = self._require_row(_shipment_table(), shipment_id, '交货单',
                                   'SERIAL_SHIPMENT_NOT_FOUND')
        org_id = self._shipment_org_id(header)
        lines = tenant_scoped_query(self.ds, 
            'SELECT * FROM %s WHERE delivery_id = ? AND status <> ?'
            % _shipment_line_table(), [shipment_id, 'cancelled'])
        for line in lines:
            qty = _as_float((qty_map or {}).get(line.get('id'), line.get('qty')))
            self._precheck_line(line, qty, DOC_SHIPMENT,
                                'require_on_issue',
                                'SERIAL_ISSUE_COUNT_MISMATCH',
                                org_id=org_id)

    def precheck_receipt_return(self, receipt_id: Any) -> None:
        """采购退货出库前置：逐行校验 require_on_issue 序列号数量。"""
        lines = tenant_scoped_query(self.ds, 
            'SELECT * FROM %s WHERE receipt_id = ? AND status <> ?'
            % _receipt_line_table(), [receipt_id, 'cancelled'])
        for line in lines:
            net = _as_float(line.get('qty_received')) \
                - _as_float(line.get('qty_rejected'))
            self._precheck_line(line, net, DOC_RECEIPT, 'require_on_issue',
                                'SERIAL_ISSUE_COUNT_MISMATCH')

    def _precheck_line(self, line: Dict[str, Any], qty: float,
                       doc_type: str, require_field: str,
                       count_rule: str, org_id: Any = None) -> None:
        if qty <= 0:
            return
        item = self._require_item(line.get('item_id'))
        line_serial = normalize_serial_no(line.get('serial_no'))
        if not bool(item.get('serial_tracked')):
            if line_serial:
                raise SerialNumberError(
                    '物料未启用序列号管理，行内不能填写序列号',
                    field_name='serial_no', rule='SERIAL_ITEM_NOT_TRACKED')
            return
        links = self.line_link_count(doc_type, line.get('id'))
        if line_serial and qty > 1 and not links:
            raise SerialNumberError(
                '数量大于 1 时不能用单值序列号快捷录入，请走序列号子表',
                field_name='serial_no',
                rule='SERIAL_SINGLE_VALUE_WITH_MULTI_QTY')
        if bool(item.get(require_field)):
            expected = int(round(qty))
            actual = links if links else (1 if line_serial else 0)
            # 仅发货管理模式：发货登记时按数量自动建档，前置未录号时放行（D6）
            legacy_blank = (actual == 0 and doc_type == DOC_SHIPMENT
                            and not bool(item.get('require_on_receipt')))
            if legacy_blank:
                # R1：零号发运门禁 —— block 直接拒绝；warn 记录后放行；off 放行。
                mode = _mode(self._param(PARAM_SERIAL_BLANK_ISSUE_MODE, org_id),
                             'block')
                if mode == 'block':
                    raise SerialNumberError(
                        '序列化物料发运行必须已录序列号（零号发运已阻断）',
                        field_name='serial_no',
                        rule='SERIAL_BLANK_ISSUE_BLOCKED')
                if mode == 'warn':
                    logger.warning(
                        '[serial] 零号发运放行 line=%s qty=%s',
                        line.get('id'), qty)
                return
            if actual != expected:
                raise SerialNumberError(
                    '序列号数量必须等于单据数量 %s，实际 %s' % (expected, actual),
                    field_name='serial_no', rule=count_rule)

    # ------------------------------------------------------------------
    # 过账登记
    # ------------------------------------------------------------------
    def register_receipt(self, receipt_id: Any) -> Dict[str, Any]:
        """收货过账后登记：建号或复用、写 receive 事件与 link、置 in_stores。"""
        header = self._require_row(_receipt_table(), receipt_id, '收货单',
                                   'SERIAL_RECEIPT_NOT_FOUND')
        org_id = header.get('inventory_org_id') or header.get('org_id')
        location_id = header.get('deliver_to_location_id')
        lines = tenant_scoped_query(self.ds, 
            'SELECT * FROM %s WHERE receipt_id = ? AND status <> ?'
            % _receipt_line_table(), [receipt_id, 'cancelled'])
        registered = 0
        for line in lines:
            registered += self._register_receipt_line(
                header, line, org_id, location_id)
        logger.info('[serial] receipt=%s registered=%s', receipt_id, registered)
        return {'receipt_id': receipt_id, 'registered': registered}

    def _register_receipt_line(self, header: Dict[str, Any],
                               line: Dict[str, Any], org_id: Any,
                               location_id: Any) -> int:
        net = _as_float(line.get('qty_received')) \
            - _as_float(line.get('qty_rejected'))
        if net <= 0:
            return 0
        item = self._require_item(line.get('item_id'))
        line_serial = normalize_serial_no(line.get('serial_no'))
        if not bool(item.get('serial_tracked')):
            if line_serial:
                raise SerialNumberError(
                    '物料未启用序列号管理，行内不能填写序列号',
                    field_name='serial_no', rule='SERIAL_ITEM_NOT_TRACKED')
            return 0

        links = self._links(DOC_RECEIPT, line.get('id'))
        require = bool(item.get('require_on_receipt'))
        if not links and line_serial:
            if net > 1:
                raise SerialNumberError(
                    '数量大于 1 时不能用单值序列号快捷录入，请走序列号子表',
                    field_name='serial_no',
                    rule='SERIAL_SINGLE_VALUE_WITH_MULTI_QTY')
            serial = self._ensure_serial(
                item, org_id, line_serial, header, line,
                source_type='received')
            self._ensure_link(DOC_RECEIPT, header.get('id'), line.get('id'),
                              serial['id'], 'in')
            links = self._links(DOC_RECEIPT, line.get('id'))
        if require and int(round(net)) != len(links):
            raise SerialNumberError(
                '收货行序列号数量必须等于净收数量 %s，实际 %s' % (
                    int(round(net)), len(links)),
                field_name='serial_no', rule='SERIAL_RECEIPT_COUNT_MISMATCH')

        batch_id = self._resolve_batch_id(
            org_id, line.get('item_id'), line.get('lot_no'))
        event_key = 'receipt:%s:post' % header.get('id')
        inv_tx_id = self._find_inv_tx(event_key, line.get('id'))
        usage_location = line.get('putaway_location_id') or location_id
        txn_date = header.get('actual_arrival_date') or now_str()
        count = 0
        for link in links:
            self._receive_one(
                link.get('serial_id'), org_id, usage_location, batch_id,
                header, line, inv_tx_id, txn_date)
            count += 1
        return count

    def _receive_one(self, serial_id: Any, org_id: Any, location_id: Any,
                     batch_id: Any, header: Dict[str, Any],
                     line: Dict[str, Any], inv_tx_id: Any,
                     txn_date: str) -> None:
        serial = self._require_row(_serial_table(), serial_id, '序列号',
                                   'SERIAL_NOT_FOUND')
        if serial.get('usage_status') == STATUS_SCRAPPED:
            raise SerialNumberError('已报废序列号不能再收货',
                                    field_name='serial_no',
                                    rule='SERIAL_STATUS_TRANSITION_INVALID')
        self._assert_org(serial, org_id)
        existing = tenant_scoped_query(self.ds, 
            'SELECT id FROM %s WHERE serial_id = ? AND txn_type = ? '
            'AND doc_type = ? AND doc_id = ? AND line_id = ?' % _serial_tx_table(),
            [serial_id, TXN_RECEIVE, DOC_RECEIPT, header.get('id'),
             line.get('id')])
        now = now_str()
        if not existing:
            usage_from = serial.get('usage_status')
            if usage_from not in (STATUS_DEFINED, STATUS_RETURNED,
                                  STATUS_IN_STORES):
                raise SerialNumberError(
                    '序列号 %s 当前状态 %s 不可收货' % (
                        serial.get('serial_no'), usage_from),
                    field_name='serial_no',
                    rule='SERIAL_STATUS_TRANSITION_INVALID')
            self._insert_txn(
                serial_id, TXN_RECEIVE, txn_date or now,
                inventory_transaction_id=inv_tx_id, org_to_id=org_id,
                location_to_id=location_id, batch_to_id=batch_id,
                usage_from=usage_from, usage_to=STATUS_IN_STORES,
                doc_type=DOC_RECEIPT, doc_id=header.get('id'),
                line_id=line.get('id'), remark='收货单 %s' % header.get('receipt_no'))
        tenant_scoped_execute(self.ds, 
            'UPDATE %s SET usage_status = ?, current_location_id = ?, '
            'batch_id = COALESCE(?, batch_id), received_at = COALESCE(received_at, ?), '
            'updated_at = ? WHERE id = ?' % _serial_table(),
            [STATUS_IN_STORES, location_id, batch_id, now, now, serial_id])

    def register_receipt_return(self, receipt_id: Any,
                                txn_by_line: Optional[Dict[Any, Any]] = None
                                ) -> Dict[str, Any]:
        """采购退货出库登记：校验在库、写 return_to_vendor 事件、置 shipped。"""
        header = self._require_row(_receipt_table(), receipt_id, '收货单',
                                   'SERIAL_RECEIPT_NOT_FOUND')
        org_id = header.get('inventory_org_id') or header.get('org_id')
        lines = tenant_scoped_query(self.ds, 
            'SELECT * FROM %s WHERE receipt_id = ? AND status <> ?'
            % _receipt_line_table(), [receipt_id, 'cancelled'])
        txn_by_line = txn_by_line or {}
        registered = 0
        for line in lines:
            registered += self._register_receipt_return_line(
                header, line, org_id,
                txn_by_line.get(line.get('id')))
        logger.info('[serial] receipt_return=%s registered=%s',
                    receipt_id, registered)
        return {'receipt_id': receipt_id, 'registered': registered}

    def _register_receipt_return_line(self, header: Dict[str, Any],
                                      line: Dict[str, Any], org_id: Any,
                                      inv_tx_id: Any = None) -> int:
        net = _as_float(line.get('qty_received')) \
            - _as_float(line.get('qty_rejected'))
        if net <= 0:
            return 0
        item = self._require_item(line.get('item_id'))
        line_serial = normalize_serial_no(line.get('serial_no'))
        if not bool(item.get('serial_tracked')):
            if line_serial:
                raise SerialNumberError(
                    '物料未启用序列号管理，行内不能填写序列号',
                    field_name='serial_no', rule='SERIAL_ITEM_NOT_TRACKED')
            return 0

        links = self._links(DOC_RECEIPT, line.get('id'))
        if not links and line_serial:
            if net > 1:
                raise SerialNumberError(
                    '数量大于 1 时不能用单值序列号快捷录入，请走序列号子表',
                    field_name='serial_no',
                    rule='SERIAL_SINGLE_VALUE_WITH_MULTI_QTY')
            serial = self._find_serial(item.get('id'), org_id, line_serial)
            if serial is None:
                raise SerialNumberError('序列号不存在：%s' % line_serial,
                                        field_name='serial_no',
                                        rule='SERIAL_NOT_FOUND')
            self._ensure_link(DOC_RECEIPT, header.get('id'), line.get('id'),
                              serial['id'], 'out')
            links = self._links(DOC_RECEIPT, line.get('id'))
        if bool(item.get('require_on_issue')) \
                and int(round(net)) != len(links):
            raise SerialNumberError(
                '退货行序列号数量必须等于退货数量 %s，实际 %s' % (
                    int(round(net)), len(links)),
                field_name='serial_no', rule='SERIAL_ISSUE_COUNT_MISMATCH')

        if inv_tx_id is None:
            inv_tx_id = self._find_inv_tx(
                'receipt:%s:post' % header.get('id'), line.get('id'))
        txn_date = header.get('actual_arrival_date') or now_str()
        count = 0
        for link in links:
            serial = self._require_row(
                _serial_table(), link.get('serial_id'), '序列号', 'SERIAL_NOT_FOUND')
            self._assert_org(serial, org_id)
            if serial.get('usage_status') not in OUTBOUND_ALLOWED:
                raise SerialNumberError(
                    '序列号 %s 当前状态 %s 不可退货出库' % (
                        serial.get('serial_no'), serial.get('usage_status')),
                    field_name='serial_no', rule='SERIAL_NOT_AVAILABLE')
            existing = tenant_scoped_query(self.ds, 
                'SELECT id FROM %s WHERE serial_id = ? AND txn_type = ? '
                'AND doc_type = ? AND doc_id = ? AND line_id = ?'
                % _serial_tx_table(),
                [serial['id'], TXN_RETURN_VENDOR, DOC_RECEIPT,
                 header.get('id'), line.get('id')])
            now = now_str()
            if not existing:
                self._insert_txn(
                    serial['id'], TXN_RETURN_VENDOR, txn_date or now,
                    inventory_transaction_id=inv_tx_id, org_from_id=org_id,
                    location_from_id=serial.get('current_location_id'),
                    batch_from_id=serial.get('batch_id'),
                    usage_from=serial.get('usage_status'),
                    usage_to=STATUS_SHIPPED, doc_type=DOC_RECEIPT,
                    doc_id=header.get('id'), line_id=line.get('id'),
                    remark='采购退货出库 %s' % header.get('receipt_no'))
            tenant_scoped_execute(self.ds, 
                'UPDATE %s SET usage_status = ?, current_location_id = NULL, '
                'shipped_at = COALESCE(shipped_at, ?), updated_at = ? WHERE id = ?'
                % _serial_table(), [STATUS_SHIPPED, now, now, serial['id']])
            count += 1
        return count

    def register_shipment(self, shipment_id: Any,
                          txns: Optional[Dict[Any, Any]] = None) -> Dict[str, Any]:
        """发运过账后登记：校验在库、写 ship 事件与 link、置 shipped。

        `txns` 为发运库存过账结果 ``{行 id: 库存事务 id}``，用于给 ship 事件
        写入真实锚点（M0/FR-01）；为 `None` 时按事件键兜底补锚（直调路径）。
        """
        header = self._require_row(_shipment_table(), shipment_id, '交货单',
                                   'SERIAL_SHIPMENT_NOT_FOUND')
        org_id = self._shipment_org_id(header)
        location_id = header.get('ship_from_location_id')
        lines = tenant_scoped_query(self.ds, 
            'SELECT * FROM %s WHERE delivery_id = ? AND status <> ?'
            % _shipment_line_table(), [shipment_id, 'cancelled'])
        txn_map: Dict[int, Any] = {}
        for key, value in (txns or {}).items():
            try:
                txn_map[int(key)] = value
            except (TypeError, ValueError):
                continue
        registered = 0
        for line in lines:
            registered += self._register_shipment_line(
                header, line, org_id, location_id,
                inv_tx_id=txn_map.get(int(line.get('id') or 0)))
        logger.info('[serial] shipment=%s registered=%s', shipment_id, registered)
        return {'shipment_id': shipment_id, 'registered': registered}

    def _create_issue_serials(self, header: Dict[str, Any],
                              line: Dict[str, Any], item: Dict[str, Any],
                              org_id: Any, qty: int) -> List[Dict[str, Any]]:
        """仅发货建档：按数量生成号并登记 link（FR-007）。"""
        if qty <= 0:
            return []
        base = '%s-L%s' % (header.get('delivery_no') or 'DN',
                          line.get('id'))
        for index in range(1, qty + 1):
            serial_no = ('%s-%d' % (base, index))[-64:]
            serial = self._ensure_serial(
                item, org_id, serial_no, header, line, 'issue_created',
                source_doc_type=DOC_SHIPMENT)
            self._ensure_link(DOC_SHIPMENT, header.get('id'), line.get('id'),
                              serial['id'], 'out')
        return self._links(DOC_SHIPMENT, line.get('id'))

    def _register_shipment_line(self, header: Dict[str, Any],
                                line: Dict[str, Any], org_id: Any,
                                location_id: Any,
                                inv_tx_id: Any = None) -> int:
        qty = _as_float(line.get('qty'))
        if qty <= 0:
            return 0
        item = self._require_item(line.get('item_id'))
        line_serial = normalize_serial_no(line.get('serial_no'))
        if not bool(item.get('serial_tracked')):
            if line_serial:
                raise SerialNumberError(
                    '物料未启用序列号管理，行内不能填写序列号',
                    field_name='serial_no', rule='SERIAL_ITEM_NOT_TRACKED')
            return 0

        links = self._links(DOC_SHIPMENT, line.get('id'))
        require = bool(item.get('require_on_issue'))
        if not links and line_serial:
            if qty > 1:
                raise SerialNumberError(
                    '数量大于 1 时不能用单值序列号快捷录入，请走序列号子表',
                    field_name='serial_no',
                    rule='SERIAL_SINGLE_VALUE_WITH_MULTI_QTY')
            serial = self._find_serial(item.get('id'), org_id, line_serial)
            if serial is None:
                raise SerialNumberError('序列号不存在：%s' % line_serial,
                                        field_name='serial_no',
                                        rule='SERIAL_NOT_FOUND')
            self._ensure_link(DOC_SHIPMENT, header.get('id'), line.get('id'),
                              serial['id'], 'out')
            links = self._links(DOC_SHIPMENT, line.get('id'))
        # FR-007 仅发货建档：仅在发货时建号，前置未录号按数量自动建档（D6）
        if require and not links and not line_serial \
                and not bool(item.get('require_on_receipt')):
            links = self._create_issue_serials(
                header, line, item, org_id, int(round(qty)))
        if require and int(round(qty)) != len(links):
            raise SerialNumberError(
                '发运行序列号数量必须等于发运数量 %s，实际 %s' % (
                    int(round(qty)), len(links)),
                field_name='serial_no', rule='SERIAL_ISSUE_COUNT_MISMATCH')

        txn_date = header.get('actual_ship_date') or now_str()
        # M0/FR-01：ship 事件必须落库存事务锚点，否则冲销按 txn 反查 0 行。
        # 调用方未传（直调 / 脚本）时按事件键兜底补锚（标准出库 / 在途发出）。
        if _blank(inv_tx_id):
            inv_tx_id = self._find_inv_tx(
                'shipment:%s:ship' % header.get('id'), line.get('id'))
            if _blank(inv_tx_id):
                inv_tx_id = self._find_inv_tx(
                    'shipment:%s:transit:ship' % header.get('id'),
                    line.get('id'))
        txn_row = self._load_inv_txn(inv_tx_id)
        strict_location = _truthy(
            self._param(PARAM_SERIAL_STRICT_LOCATION, org_id))
        ship_allowed = self._ship_allowed_statuses(org_id)
        count = 0
        for link in links:
            serial = self._require_row(
                _serial_table(), link.get('serial_id'), '序列号', 'SERIAL_NOT_FOUND')
            self._assert_org(serial, org_id)
            self._validate_ship_placement(serial, txn_row, strict_location)
            # 整箱发运先于录号执行：同单据已由 ship_hu 置 shipped 的号不再校验在库（§11.15 P1-2）
            shipped_by_doc = tenant_scoped_query(self.ds, 
                'SELECT id FROM %s WHERE serial_id = ? AND doc_type = ? '
                'AND doc_id = ? AND usage_to = ?'
                % _serial_tx_table(),
                [serial['id'], DOC_SHIPMENT, header.get('id'), STATUS_SHIPPED])
            if not shipped_by_doc \
                    and serial.get('usage_status') not in ship_allowed \
                    and not (serial.get('source_type') == 'issue_created'
                             and serial.get('usage_status') == STATUS_DEFINED):
                raise SerialNumberError(
                    '序列号 %s 当前状态 %s 不可发运' % (
                        serial.get('serial_no'), serial.get('usage_status')),
                    field_name='serial_no', rule='SERIAL_NOT_AVAILABLE')
            existing = tenant_scoped_query(self.ds, 
                'SELECT id FROM %s WHERE serial_id = ? AND txn_type = ? '
                'AND doc_type = ? AND doc_id = ? AND line_id = ?'
                % _serial_tx_table(),
                [serial['id'], TXN_SHIP, DOC_SHIPMENT, header.get('id'),
                 line.get('id')])
            now = now_str()
            if not existing and not shipped_by_doc:
                self._insert_txn(
                    serial['id'], TXN_SHIP, txn_date or now,
                    inventory_transaction_id=inv_tx_id, org_from_id=org_id,
                    location_from_id=serial.get('current_location_id'),
                    batch_from_id=serial.get('batch_id'),
                    usage_from=serial.get('usage_status'),
                    usage_to=STATUS_SHIPPED, doc_type=DOC_SHIPMENT,
                    doc_id=header.get('id'), line_id=line.get('id'),
                    remark='交货单 %s' % header.get('delivery_no'))
            tenant_scoped_execute(self.ds, 
                'UPDATE %s SET usage_status = ?, current_location_id = NULL, '
                'shipped_at = COALESCE(shipped_at, ?), updated_at = ? WHERE id = ?'
                % _serial_table(), [STATUS_SHIPPED, now, now, serial['id']])
            count += 1
        return count

    # ------------------------------------------------------------------
    # 销售退货（M3 / spec-serial-domain §4.5）
    # ------------------------------------------------------------------
    def register_sales_return(self, delivery_id: Any,
                              txns: Optional[Dict[Any, Any]] = None
                              ) -> Dict[str, Any]:
        """销售退货入库登记：写 `return` 事件并置 `returned`（幂等）。

        · 序列来源 = 退货交货行的 link（或 qty=1 行内 serial_no 快捷录入）。
        · 校验：序列必须存在于原发运（其他交货单）的 out link 或 ship 事件；
          模式取 `asset.serial.return_validate_mode`（warn 放行 / block 阻断）。
        · `txns` 为 {退货交货行 id: 入库库存事务 id}，缺省按
          `shipment:<id>:return` 事件键回查。
        """
        header = self._require_row(
            _shipment_table(), delivery_id, '退货交货单',
            'SERIAL_SHIPMENT_NOT_FOUND')
        org_id = self._shipment_org_id(header)
        location_id = header.get('ship_from_location_id')
        lines = tenant_scoped_query(self.ds, 
            'SELECT * FROM %s WHERE delivery_id = ? AND status <> ?'
            % _shipment_line_table(), [delivery_id, 'cancelled'])
        txn_map: Dict[int, Any] = {}
        for key, value in (txns or {}).items():
            try:
                txn_map[int(key)] = value
            except (TypeError, ValueError):
                continue
        mode = _mode(self._param(PARAM_SERIAL_RETURN_VALIDATE_MODE, org_id),
                     'warn')
        registered = 0
        with self.ds.transaction():
            for line in lines:
                registered += self._register_return_line(
                    header, line, org_id, location_id, txn_map, mode)
        logger.info('[serial] sales_return delivery=%s registered=%s',
                    delivery_id, registered)
        return {'delivery_id': delivery_id, 'registered': registered}

    def _register_return_line(self, header: Dict[str, Any],
                              line: Dict[str, Any], org_id: Any,
                              location_id: Any, txn_map: Dict[Any, Any],
                              mode: str) -> int:
        line_id = line.get('id')
        if float(line.get('qty') or 0) <= 0:
            return 0
        item = self._require_item(line.get('item_id'))
        line_serial = normalize_serial_no(line.get('serial_no'))
        if not bool(item.get('serial_tracked')):
            if line_serial:
                raise SerialNumberError(
                    '物料未启用序列号管理，行内不能填写序列号',
                    field_name='serial_no', rule='SERIAL_ITEM_NOT_TRACKED')
            return 0
        links = self._links(DOC_SHIPMENT, line_id)
        if not links and line_serial:
            if float(line.get('qty') or 0) > 1:
                raise SerialNumberError(
                    '数量大于 1 时不能用单值序列号快捷录入，请走序列号子表',
                    field_name='serial_no',
                    rule='SERIAL_SINGLE_VALUE_WITH_MULTI_QTY')
            serial = self._find_serial(item.get('id'), org_id, line_serial)
            if serial is None:
                raise SerialNumberError('序列号不存在：%s' % line_serial,
                                        field_name='serial_no',
                                        rule='SERIAL_NOT_FOUND')
            self._ensure_link(DOC_SHIPMENT, header.get('id'), line_id,
                              serial['id'], 'out')
            links = self._links(DOC_SHIPMENT, line_id)
        inv_tx_id = txn_map.get(line_id)
        if _blank(inv_tx_id):
            inv_tx_id = self._find_inv_tx(
                'shipment:%s:return' % header.get('id'), line_id)
        txn_date = (header.get('actual_arrival_date')
                    or header.get('actual_ship_date') or now_str())
        count = 0
        for link in links:
            serial = self._require_row(_serial_table(), link.get('serial_id'),
                                       '序列号', 'SERIAL_NOT_FOUND')
            self._assert_org(serial, org_id)
            repeated = tenant_scoped_query(self.ds, 
                'SELECT id FROM %s WHERE serial_id = ? AND txn_type = ? '
                'AND doc_type = ? AND doc_id = ? AND line_id = ?'
                % _serial_tx_table(),
                [serial['id'], 'return', DOC_SHIPMENT, header.get('id'),
                 line_id])
            if repeated:
                continue
            if serial.get('usage_status') != STATUS_SHIPPED:
                raise SerialNumberError(
                    '序列号 %s 当前状态 %s 不可退货' % (
                        serial.get('serial_no'), serial.get('usage_status')),
                    field_name='serial_no', rule='SERIAL_NOT_AVAILABLE')
            self._assert_return_origin(serial, header.get('id'), mode)
            now = now_str()
            self._insert_txn(
                serial['id'], 'return', txn_date or now,
                inventory_transaction_id=inv_tx_id,
                org_from_id=serial.get('org_id'), org_to_id=org_id,
                location_from_id=serial.get('current_location_id'),
                location_to_id=location_id,
                usage_from=STATUS_SHIPPED, usage_to=STATUS_RETURNED,
                doc_type=DOC_SHIPMENT, doc_id=header.get('id'),
                line_id=line_id,
                remark='退货交货 %s' % (header.get('delivery_no') or ''))
            tenant_scoped_execute(self.ds, 
                'UPDATE %s SET usage_status = ?, current_location_id = ?, '
                'updated_at = ? WHERE id = ?' % _serial_table(),
                [STATUS_RETURNED, location_id, now, serial['id']])
            count += 1
        return count

    def _assert_return_origin(self, serial: Dict[str, Any], delivery_id: Any,
                              mode: str) -> None:
        """退货序列必须能追溯到原发运；warn 仅告警，block 抛错（D5）。"""
        serial_id = serial.get('id')
        links = tenant_scoped_query(self.ds, 
            'SELECT doc_id FROM %s WHERE doc_type = ? AND direction = ? '
            'AND serial_id = ?' % _link_table(),
            [DOC_SHIPMENT, 'out', serial_id])
        found = any(str(row.get('doc_id')) != str(delivery_id) for row in links)
        if not found:
            events = tenant_scoped_query(self.ds, 
                'SELECT doc_id FROM %s WHERE serial_id = ? AND txn_type = ? '
                'AND doc_type = ?' % _serial_tx_table(),
                [serial_id, TXN_SHIP, DOC_SHIPMENT])
            found = any(str(row.get('doc_id')) != str(delivery_id)
                        for row in events)
        if found:
            return
        message = '序列号 %s 不在原发运记录中' % serial.get('serial_no')
        if mode == 'block':
            raise SerialNumberError(message, field_name='serial_no',
                                    rule='SERIAL_RETURN_MISMATCH')
        logger.warning('[serial] %s（delivery=%s，%s 模式放行）',
                       message, delivery_id, mode)

    # ------------------------------------------------------------------
    # 状态流转 / 反冲 / 追溯
    # ------------------------------------------------------------------
    def change_status(self, serial_id: Any, to_status: str,
                      reason: str = '',
                      doc: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """按 §3.5 白名单流转；非法跳转抛 SERIAL_STATUS_TRANSITION_INVALID。"""
        serial = self._require_row(_serial_table(), serial_id, '序列号',
                                   'SERIAL_NOT_FOUND')
        if to_status not in USAGE_STATUSES:
            raise SerialNumberError('未知用途状态：%s' % to_status,
                                    field_name='usage_status',
                                    rule='SERIAL_STATUS_INVALID')
        current = serial.get('usage_status')
        machine = _usage_machine()
        if machine is None:
            logger.warning(
                '[serial_number] serial_number 未声明状态机，跳过状态流转校验')
        else:
            if current in machine.terminal:
                raise SerialNumberError('已报废序列号为终态，不可再流转',
                                        field_name='usage_status',
                                        rule='SERIAL_STATUS_TRANSITION_INVALID')
            if to_status not in machine.allowed(current):
                raise SerialNumberError(
                    '不允许从 %s 流转到 %s' % (current, to_status),
                    field_name='usage_status',
                    rule='SERIAL_STATUS_TRANSITION_INVALID')
        doc = dict(doc or {})
        now = now_str()
        with self.ds.transaction():
            self._insert_txn(
                serial_id, TXN_STATUS_CHANGE, now,
                org_from_id=serial.get('org_id'),
                org_to_id=serial.get('org_id'),
                location_from_id=serial.get('current_location_id'),
                location_to_id=(None if to_status == STATUS_SHIPPED
                                else serial.get('current_location_id')),
                usage_from=current, usage_to=to_status,
                doc_type=doc.get('doc_type'), doc_id=doc.get('doc_id'),
                line_id=doc.get('line_id'), remark=reason or '状态变更')
            updates = ['usage_status = ?', 'updated_at = ?']
            params: List[Any] = [to_status, now]
            if to_status == STATUS_SHIPPED:
                updates.append('current_location_id = NULL')
                updates.append('shipped_at = COALESCE(shipped_at, ?)')
                params.append(now)
            if to_status == STATUS_SCRAPPED:
                updates.append('scrapped_at = COALESCE(scrapped_at, ?)')
                params.append(now)
            params.append(serial_id)
            tenant_scoped_execute(self.ds, 
                'UPDATE %s SET %s WHERE id = ?' % (_serial_table(),
                                                   ', '.join(updates)), params)
        return {'id': serial_id, 'from_status': current, 'to_status': to_status}

    def reverse_serial_event(self, inventory_transaction_id: Any) -> Dict[str, Any]:
        """库存反冲：写反向事件并回退主档状态，不删除原 link（D13）。

        M0/FR-01：缺锚点 fail-fast —— 该库存事务对应的单据行存在未挂锚点的
        序列事件时抛 `SERIAL_REVERSE_TXN_MISSING`，不再静默返回 0 行。
        非序列化物料的库存事务没有任何序列事件，保持空操作。
        """
        if _blank(inventory_transaction_id):
            raise SerialNumberError(
                '序列号冲销缺少库存事务 id', field_name='inventory_transaction_id',
                rule='SERIAL_REVERSE_TXN_MISSING')
        rows = tenant_scoped_query(self.ds, 
            'SELECT * FROM %s WHERE inventory_transaction_id = ? ORDER BY id'
            % _serial_tx_table(), [inventory_transaction_id])
        if not rows:
            self._assert_no_unlinked_serial_event(inventory_transaction_id)
            return {'inventory_transaction_id': inventory_transaction_id,
                    'reversed': 0}
        now = now_str()
        reversed_count = 0
        with self.ds.transaction():
            for row in rows:
                if not row.get('usage_to') or not row.get('usage_from'):
                    continue
                serial = self._require_row(
                    _serial_table(), row.get('serial_id'), '序列号',
                    'SERIAL_NOT_FOUND')
                is_receive = row.get('txn_type') == TXN_RECEIVE
                if serial.get('usage_status') != row.get('usage_to'):
                    if is_receive:
                        # [M4 T-20] 收货红冲：序列已被后续单据占用，整单阻断
                        raise SerialNumberError(
                            '序列号 %s 已被后续单据占用（当前状态 %s），'
                            '不能红冲收货'
                            % (serial.get('serial_no') or serial.get('id'),
                               serial.get('usage_status')),
                            field_name='serial_no',
                            rule='SERIAL_NOT_AVAILABLE')
                    continue
                # [M4 T-20] 收货红冲一律回到 defined（D13）
                back = STATUS_DEFINED if is_receive else row.get('usage_from')
                self._insert_txn(
                    row.get('serial_id'), TXN_ADJUST, now,
                    inventory_transaction_id=inventory_transaction_id,
                    org_from_id=row.get('org_to_id'),
                    org_to_id=row.get('org_from_id'),
                    location_from_id=row.get('location_to_id'),
                    location_to_id=row.get('location_from_id'),
                    batch_from_id=row.get('batch_to_id'),
                    batch_to_id=row.get('batch_from_id'),
                    usage_from=row.get('usage_to'), usage_to=back,
                    doc_type=row.get('doc_type'), doc_id=row.get('doc_id'),
                    line_id=row.get('line_id'),
                    remark='库存反冲 #%s' % inventory_transaction_id)
                updates = ['usage_status = ?', 'updated_at = ?']
                params: List[Any] = [back, now]
                if back == STATUS_IN_STORES:
                    updates.append('current_location_id = ?')
                    params.append(row.get('location_from_id'))
                if back == STATUS_DEFINED:
                    updates.append('current_location_id = NULL')
                if is_receive:
                    # 收货红冲回到 defined：库位 / 批次均清空（D13）
                    updates.append('batch_id = NULL')
                if row.get('usage_to') == STATUS_SHIPPED:
                    updates.append('shipped_at = NULL')
                params.append(row.get('serial_id'))
                tenant_scoped_execute(self.ds, 
                    'UPDATE %s SET %s WHERE id = ?'
                    % (_serial_table(), ', '.join(updates)), params)
                reversed_count += 1
        return {'inventory_transaction_id': inventory_transaction_id,
                'reversed': reversed_count}

    def _assert_no_unlinked_serial_event(self, inventory_transaction_id: Any) -> None:
        """缺锚点检测：按库存事务反查单据行，存在未挂 `inventory_transaction_id`
        的序列事件即视为冲销断层（P0-1），抛 `SERIAL_REVERSE_TXN_MISSING`。"""
        txns = tenant_scoped_query(self.ds, 
            'SELECT * FROM %s WHERE id = ?' % _inv_tx_table(),
            [inventory_transaction_id])
        if not txns:
            return
        txn = txns[0]
        doc_type = txn.get('source_doc_type')
        doc_id = txn.get('source_doc_id')
        line_id = txn.get('source_line_id')
        if _blank(doc_type) or _blank(doc_id):
            return
        orphans = tenant_scoped_query(self.ds, 
            'SELECT id FROM %s WHERE inventory_transaction_id IS NULL '
            'AND doc_type = ? AND doc_id = ? AND line_id = ?'
            % _serial_tx_table(), [doc_type, doc_id, line_id])
        if orphans:
            raise SerialNumberError(
                '序列号事件未绑定库存事务锚点，禁止冲销：tx=%s doc=%s/%s line=%s'
                % (inventory_transaction_id, doc_type, doc_id, line_id),
                field_name='inventory_transaction_id',
                rule='SERIAL_REVERSE_TXN_MISSING')

    def trace_serial(self, serial_no: Any,
                     org_id: Optional[Any] = None) -> Dict[str, Any]:
        """按号查历史：主档 + 事件时间线 + 关联单据；跨组织按 org 分组。"""
        serial_no = normalize_serial_no(serial_no)
        if not serial_no:
            raise SerialNumberError('序列号不能为空', field_name='serial_no',
                                    rule='SERIAL_NO_REQUIRED')
        sql = 'SELECT * FROM %s WHERE serial_no = ?' % _serial_table()
        params: List[Any] = [serial_no]
        if not _blank(org_id):
            sql += ' AND org_id = ?'
            params.append(org_id)
        rows = tenant_scoped_query(self.ds, sql + ' ORDER BY org_id, id', params)
        if not rows:
            raise SerialNumberError('序列号不存在：%s' % serial_no,
                                    field_name='serial_no',
                                    rule='SERIAL_NOT_FOUND')
        matches = []
        for serial in rows:
            transactions = tenant_scoped_query(self.ds, 
                'SELECT * FROM %s WHERE serial_id = ? ORDER BY txn_date, id'
                % _serial_tx_table(), [serial['id']])
            documents = tenant_scoped_query(self.ds, 
                'SELECT * FROM %s WHERE serial_id = ? ORDER BY id'
                % _link_table(), [serial['id']])
            matches.append({
                'org_id': serial.get('org_id'),
                'serial': serial,
                'transactions': transactions,
                'documents': documents,
            })
        return {'serial_no': serial_no, 'matches': matches}

    # ------------------------------------------------------------------
    # 质量状态 / 退货 / 通用链接（P6b）
    # ------------------------------------------------------------------
    def change_quality_status(self, serial_id: Any, to_quality: str,
                              reason: str = '',
                              doc: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """三值质量状态流转；改 quality_status，不动用途轴（D12）。

        `inspection|blocked → unrestricted` 走质量释放闸门：需要覆盖该序列的
        accepted 检验，或 `quality_inspection:override_release` 授权 + 理由 ≥5 字。
        """
        serial = self._require_row(_serial_table(), serial_id, '序列号',
                                   'SERIAL_NOT_FOUND')
        self._assert_quality_status(to_quality)
        if serial.get('usage_status') == STATUS_SCRAPPED:
            raise SerialNumberError('已报废序列号不可变更质量状态',
                                    field_name='quality_status',
                                    rule='SERIAL_STATUS_TRANSITION_INVALID')
        current = serial.get('quality_status') or 'unrestricted'
        if current == to_quality:
            return {'id': serial_id, 'from': current, 'to': to_quality,
                    'idempotent': True}
        doc = dict(doc or {})
        self._assert_quality_release(serial_id, current, to_quality,
                                     reason, doc)
        now = now_str()
        with self.ds.transaction():
            self._insert_txn(
                serial_id, TXN_STATUS_CHANGE, now,
                org_from_id=serial.get('org_id'),
                org_to_id=serial.get('org_id'),
                quality_from=current, quality_to=to_quality,
                doc_type=doc.get('doc_type'), doc_id=doc.get('doc_id'),
                line_id=doc.get('line_id'),
                remark=reason or '质量状态变更')
            tenant_scoped_execute(self.ds, 
                'UPDATE %s SET quality_status = ?, updated_at = ? WHERE id = ?'
                % _serial_table(), [to_quality, now, serial_id])
        return {'id': serial_id, 'from': current, 'to': to_quality,
                'idempotent': False}

    def _assert_quality_release(self, serial_id: Any, from_quality: str,
                                to_quality: str, reason: str,
                                doc: Dict[str, Any]) -> None:
        """解冻序列号质量状态前的释放闸门（§17.11.3）。"""
        # [PLAT 2026-12-05] 质量闸门属 L5，经 hook 延迟解析，避免 L2→L5 反向依赖
        quality_error = get_hook('quality.decision').QualityError
        gate = get_hook('quality.gate_service')
        try:
            gate.assert_status_transfer_allowed(
                self.ds, from_quality, to_quality, reason=reason,
                user_id=doc.get('user_id'),
                serial_id=serial_id,
                has_override=bool(doc.get('has_override')))
        except quality_error as error:
            raise SerialNumberError(str(error),
                                    field_name='quality_status',
                                    rule=error.code) from error

    def return_serial(self, serial_id: Any, location_id: Any = None,
                      batch_id: Any = None, to_stores: bool = False,
                      reason: str = '',
                      doc: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """退货预留：`issued/shipped→returned`；`to_stores=True` 再落库 `returned→in_stores`。"""
        serial = self._require_row(_serial_table(), serial_id, '序列号',
                                   'SERIAL_NOT_FOUND')
        current = serial.get('usage_status')
        if current not in (STATUS_ISSUED, STATUS_SHIPPED, STATUS_RETURNED):
            raise SerialNumberError(
                '序列号 %s 当前状态 %s 不可退回' % (
                    serial.get('serial_no'), current),
                field_name='serial_no',
                rule='SERIAL_STATUS_TRANSITION_INVALID')
        doc = dict(doc or {})
        now = now_str()
        origin = current
        with self.ds.transaction():
            if current in (STATUS_ISSUED, STATUS_SHIPPED):
                self._insert_txn(
                    serial_id, 'return', now,
                    inventory_transaction_id=doc.get('inventory_transaction_id'),
                    org_from_id=serial.get('org_id'),
                    org_to_id=serial.get('org_id'),
                    location_from_id=serial.get('current_location_id'),
                    location_to_id=location_id,
                    usage_from=current, usage_to=STATUS_RETURNED,
                    doc_type=doc.get('doc_type'), doc_id=doc.get('doc_id'),
                    line_id=doc.get('line_id'), remark=reason or '退回')
                tenant_scoped_execute(self.ds, 
                    'UPDATE %s SET usage_status = ?, current_location_id = ?, '
                    'batch_id = COALESCE(?, batch_id), updated_at = ? WHERE id = ?'
                    % _serial_table(),
                    [STATUS_RETURNED, location_id, batch_id, now, serial_id])
                current = STATUS_RETURNED
                if not to_stores:
                    return {'id': serial_id, 'from_status': origin,
                            'to_status': STATUS_RETURNED}
            machine = _usage_machine()
            if (machine is not None
                    and STATUS_IN_STORES not in machine.allowed(current)):
                raise SerialNumberError(
                    '不允许从 %s 流转到 %s' % (current, STATUS_IN_STORES),
                    field_name='usage_status',
                    rule='SERIAL_STATUS_TRANSITION_INVALID')
            self._insert_txn(
                serial_id, 'return', now,
                inventory_transaction_id=doc.get('inventory_transaction_id'),
                org_from_id=serial.get('org_id'),
                org_to_id=serial.get('org_id'),
                location_from_id=serial.get('current_location_id'),
                location_to_id=location_id,
                usage_from=current, usage_to=STATUS_IN_STORES,
                doc_type=doc.get('doc_type'), doc_id=doc.get('doc_id'),
                line_id=doc.get('line_id'), remark=reason or '退回入库')
            tenant_scoped_execute(self.ds, 
                'UPDATE %s SET usage_status = ?, current_location_id = ?, '
                'batch_id = COALESCE(?, batch_id), received_at = '
                'COALESCE(received_at, ?), updated_at = ? WHERE id = ?'
                % _serial_table(),
                [STATUS_IN_STORES, location_id, batch_id, now, now, serial_id])
        return {'id': serial_id, 'from_status': origin,
                'to_status': STATUS_IN_STORES}

    def restore_to_stores(self, serial_ids: List[Any], location_id: Any = None,
                          doc: Optional[Dict[str, Any]] = None,
                          remark: Optional[str] = None) -> Dict[str, Any]:
        """容器反冲还原在库（shipped → in_stores），写 adjust 事件，幂等。"""
        doc = dict(doc or {})
        restored = 0
        for ref in serial_ids or []:
            serial_id = ref.get('serial_id') if isinstance(ref, dict) else ref
            if _blank(serial_id):
                continue
            with self.ds.transaction():
                serial = self._require_row(_serial_table(), serial_id, '序列号',
                                           'SERIAL_NOT_FOUND')
                if serial.get('usage_status') != STATUS_SHIPPED:
                    continue
                self._insert_txn(
                    serial_id, TXN_ADJUST, now_str(),
                    org_from_id=serial.get('org_id'),
                    org_to_id=serial.get('org_id'),
                    location_from_id=serial.get('current_location_id'),
                    location_to_id=location_id,
                    usage_from=STATUS_SHIPPED, usage_to=STATUS_IN_STORES,
                    doc_type=doc.get('doc_type'), doc_id=doc.get('doc_id'),
                    line_id=doc.get('line_id'),
                    remark=remark or '容器反冲还原在库')
                self._apply_status(serial_id, STATUS_IN_STORES,
                                   location_id=location_id,
                                   batch_id=serial.get('batch_id'))
                restored += 1
        return {'restored': restored}

    def relocate(self, serial_ids: List[Any], location_id: Any,
                 doc: Optional[Dict[str, Any]] = None,
                 remark: Optional[str] = None) -> Dict[str, Any]:
        """仅变更在库序列的当前库位（usage_status 不变），写 adjust 事件。

        供 HU 整树移库同步叶子序列库位（spec FR-008 / FR-023）。
        """
        doc = dict(doc or {})
        moved = 0
        for ref in serial_ids or []:
            serial_id = ref.get('serial_id') if isinstance(ref, dict) else ref
            if _blank(serial_id):
                continue
            with self.ds.transaction():
                serial = self._require_row(_serial_table(), serial_id, '序列号',
                                           'SERIAL_NOT_FOUND')
                if serial.get('usage_status') != STATUS_IN_STORES:
                    continue
                old_location = serial.get('current_location_id')
                if not _blank(old_location) and not _blank(location_id) \
                        and int(old_location) == int(location_id):
                    continue
                self._insert_txn(
                    serial_id, TXN_ADJUST, now_str(),
                    org_from_id=serial.get('org_id'),
                    org_to_id=serial.get('org_id'),
                    location_from_id=old_location,
                    location_to_id=location_id,
                    usage_from=STATUS_IN_STORES, usage_to=STATUS_IN_STORES,
                    doc_type=doc.get('doc_type'), doc_id=doc.get('doc_id'),
                    line_id=doc.get('line_id'),
                    remark=remark or '容器移库同步序列库位')
                self._apply_status(serial_id, STATUS_IN_STORES,
                                   location_id=location_id,
                                   batch_id=serial.get('batch_id'))
                moved += 1
        return {'moved': moved}

    def _apply_status(self, serial_id: Any, usage_status: str,
                      location_id: Any = None,
                      batch_id: Any = None) -> None:
        """统一状态 / 库位 / 批次投影写入；None 表示清空。新增代码必须走此方法。"""
        if usage_status not in USAGE_STATUSES:
            raise SerialNumberError('未知序列状态：%s' % usage_status,
                                    field_name='usage_status',
                                    rule='SERIAL_STATUS_INVALID')
        self._require_row(_serial_table(), serial_id, '序列号', 'SERIAL_NOT_FOUND')
        now = now_str()
        columns = self._serial_columns()
        assigns = ['usage_status = ?', 'current_location_id = ?', 'batch_id = ?']
        params: List[Any] = [usage_status, location_id, batch_id]
        if 'shipped_at' in columns:
            assigns.append(
                'shipped_at = CASE WHEN ? = ? THEN COALESCE(shipped_at, ?) '
                'WHEN usage_status = ? THEN NULL ELSE shipped_at END')
            params += [usage_status, STATUS_SHIPPED, now, STATUS_SHIPPED]
        if 'scrapped_at' in columns:
            assigns.append(
                'scrapped_at = CASE WHEN ? = ? THEN COALESCE(scrapped_at, ?) '
                'ELSE scrapped_at END')
            params += [usage_status, STATUS_SCRAPPED, now]
        if 'updated_at' in columns:
            assigns.append('updated_at = ?')
            params.append(now)
        params.append(serial_id)
        tenant_scoped_execute(self.ds, 
            'UPDATE %s SET %s WHERE id = ?'
            % (_serial_table(), ', '.join(assigns)), params)

    def _serial_columns(self) -> set:
        """serial_numbers 实际列集合（轻量替身库可能缺时间戳列）。"""
        cached = getattr(self, '_serial_cols_cache', None)
        if cached is None:
            try:
                rows = self.ds.query('PRAGMA table_info(%s)' % _serial_table())
                cached = {row.get('name') for row in rows}
            except Exception:  # noqa: BLE001 - 精简夹具无该表
                cached = set()
            self._serial_cols_cache = cached
        return cached

    def _replay_state(self, serial_id: Any) -> Optional[Dict[str, Any]]:
        """按事件账重放单个序列号的当前态；无事件返回 None。"""
        rows = tenant_scoped_query(self.ds, 
            'SELECT txn_type, usage_to, location_to_id, batch_to_id FROM %s '
            'WHERE serial_id = ? ORDER BY id' % _serial_tx_table(),
            [serial_id])
        if not rows:
            return None
        state = {'usage_status': STATUS_DEFINED,
                 'current_location_id': None, 'batch_id': None}
        for row in rows:
            usage_to = row.get('usage_to')
            if usage_to:
                state['usage_status'] = usage_to
            if row.get('location_to_id') is not None:
                state['current_location_id'] = row.get('location_to_id')
            elif usage_to in (STATUS_DEFINED, STATUS_SHIPPED):
                state['current_location_id'] = None
            elif row.get('txn_type') == 'issue':
                state['current_location_id'] = None
            if row.get('batch_to_id') is not None:
                state['batch_id'] = row.get('batch_to_id')
            elif usage_to == STATUS_DEFINED:
                state['batch_id'] = None
        return state

    def rebuild_projection(self, serial_id: Any = None) -> int:
        """按 serial_transactions 重放修复投影；返回修复行数。"""
        if serial_id is None:
            rows = tenant_scoped_query(self.ds, 
                'SELECT DISTINCT serial_id FROM %s' % _serial_tx_table())
            serial_ids = [row.get('serial_id') for row in rows]
        else:
            serial_ids = [serial_id]
        fixed = 0
        for sid in serial_ids:
            expected = self._replay_state(sid)
            if expected is None:
                continue
            serial = self._require_row(_serial_table(), sid, '序列号',
                                       'SERIAL_NOT_FOUND')
            if (serial.get('usage_status') == expected['usage_status']
                    and serial.get('current_location_id')
                    == expected['current_location_id']
                    and serial.get('batch_id') == expected['batch_id']):
                continue
            self._apply_status(sid, expected['usage_status'],
                               expected['current_location_id'],
                               expected['batch_id'])
            fixed += 1
        return fixed

    def verify_projection(self, doc_type: Any,
                          doc_id: Any) -> List[Dict[str, Any]]:
        """只读对账：按单据事件重放，返回投影不一致行（空列表 = 一致）。"""
        rows = tenant_scoped_query(self.ds, 
            'SELECT DISTINCT serial_id FROM %s WHERE doc_type = ? AND doc_id = ?'
            % _serial_tx_table(), [doc_type, doc_id])
        issues: List[Dict[str, Any]] = []
        for row in rows:
            sid = row.get('serial_id')
            expected = self._replay_state(sid)
            if expected is None:
                continue
            serial = tenant_scoped_query(self.ds, 
                'SELECT id, serial_no, usage_status, current_location_id, '
                'batch_id FROM %s WHERE id = ?' % _serial_table(), [sid])
            if not serial:
                issues.append({'serial_id': sid, 'serial_no': None,
                               'diff': ['missing'], 'expected': expected,
                               'actual': None})
                continue
            actual = {key: serial[0].get(key) for key in
                      ('usage_status', 'current_location_id', 'batch_id')}
            diff = [key for key in actual if expected.get(key) != actual.get(key)]
            if diff:
                issues.append({'serial_id': sid,
                               'serial_no': serial[0].get('serial_no'),
                               'diff': diff, 'expected': expected,
                               'actual': actual})
        return issues

    def link_serials(self, doc_type: str, doc_id: Any, line_id: Any,
                     serials: List[Any], direction: str) -> Dict[str, Any]:
        """统一链接登记入口（幂等）；serial 项可为主档 id 或 {serial_id}。"""
        linked = 0
        with self.ds.transaction():
            for ref in serials or []:
                serial_id = ref.get('serial_id') if isinstance(ref, dict) else ref
                if _blank(serial_id):
                    raise SerialNumberError('序列号不能为空',
                                            field_name='serial_no',
                                            rule='SERIAL_NO_REQUIRED')
                self._require_row(_serial_table(), serial_id, '序列号',
                                  'SERIAL_NOT_FOUND')
                self._ensure_link(doc_type, doc_id, line_id, serial_id,
                                  direction)
                linked += 1
        return {'linked': linked}

    # ------------------------------------------------------------------
    # 调拨发货 / 收货（FR-001 / FR-002）
    # ------------------------------------------------------------------
    def precheck_transfer_ship(self, transfer_order_id: Any,
                               items: Dict[Any, Any]) -> None:
        header = self._require_row(TRANSFER_TABLE, transfer_order_id, '调拨单',
                                   'SERIAL_TRANSFER_NOT_FOUND')
        for line_id, qty in (items or {}).items():
            line = self._require_row(TRANSFER_LINE_TABLE, line_id, '调拨行',
                                     'SERIAL_TRANSFER_LINE_NOT_FOUND')
            item = self._require_item(line.get('item_id'))
            self._line_serials(
                line, DOC_TRANSFER, qty, 'out', header.get('from_org_id'),
                item, 'SERIAL_TRANSFER_COUNT_MISMATCH',
                allowed=(STATUS_IN_STORES,), link=False, header=header)

    def register_transfer_ship(self, transfer_order_id: Any,
                               items: Dict[Any, Any], event_key: Any = None,
                               location_id: Any = None,
                               txn_date: Any = None) -> Dict[str, Any]:
        """发货登记：写 transfer_out 事件、主档置 in_transit（FR-001）。"""
        header = self._require_row(TRANSFER_TABLE, transfer_order_id, '调拨单',
                                   'SERIAL_TRANSFER_NOT_FOUND')
        org_id = header.get('from_org_id')
        txn_date = txn_date or header.get('actual_ship_date') or now_str()
        registered = 0
        with self.ds.transaction():
            for line_id, qty in (items or {}).items():
                line = self._require_row(TRANSFER_LINE_TABLE, line_id,
                                         '调拨行', 'SERIAL_TRANSFER_LINE_NOT_FOUND')
                item = self._require_item(line.get('item_id'))
                rows = self._line_serials(
                    line, DOC_TRANSFER, qty, 'out', org_id, item,
                    'SERIAL_TRANSFER_COUNT_MISMATCH',
                    header=header, allowed=(STATUS_IN_STORES,))
                inv_tx_id = self._find_inv_tx(event_key, line_id) \
                    if event_key else None
                for serial in rows:
                    exists = tenant_scoped_query(self.ds, 
                        'SELECT id FROM %s WHERE serial_id = ? AND txn_type = ? '
                        'AND doc_type = ? AND doc_id = ? AND line_id = ?'
                        % _serial_tx_table(),
                        [serial['id'], 'transfer_out', DOC_TRANSFER,
                         header.get('id'), line.get('id')])
                    if not exists:
                        self._insert_txn(
                            serial['id'], 'transfer_out', txn_date,
                            inventory_transaction_id=inv_tx_id,
                            org_from_id=org_id,
                            location_from_id=serial.get('current_location_id'),
                            batch_from_id=serial.get('batch_id'),
                            usage_from=serial.get('usage_status'),
                            usage_to=STATUS_IN_TRANSIT,
                            doc_type=DOC_TRANSFER,
                            doc_id=header.get('id'),
                            line_id=line.get('id'),
                            remark='调拨单 %s 发货' % header.get('transfer_order_no'))
                    tenant_scoped_execute(self.ds, 
                        'UPDATE %s SET usage_status = ?, current_location_id = NULL, '
                        'updated_at = ? WHERE id = ?' % _serial_table(),
                        [STATUS_IN_TRANSIT, now_str(), serial['id']])
                    registered += 1
        return {'transfer_order_id': transfer_order_id,
                'registered': registered}

    def precheck_transfer_receipt(self, transfer_order_id: Any,
                                  receipt_id: Any) -> None:
        self._transfer_receipt_groups(transfer_order_id, receipt_id)

    def register_transfer_receipt(self, transfer_order_id: Any,
                                  receipt_id: Any) -> Dict[str, Any]:
        """TO 来源收货过账：写 transfer_in 事件、主档落库并迁移组织（FR-002）。"""
        header = self._require_row(TRANSFER_TABLE, transfer_order_id, '调拨单',
                                   'SERIAL_TRANSFER_NOT_FOUND')
        receipt = self._require_row(_receipt_table(), receipt_id, '收货单',
                                    'SERIAL_RECEIPT_NOT_FOUND')
        target_org = header.get('to_org_id')
        target_location = (receipt.get('deliver_to_location_id')
                           or header.get('to_location_id'))
        groups = self._transfer_receipt_groups(transfer_order_id, receipt_id)
        registered = 0
        with self.ds.transaction():
            for rline, line, links in groups:
                for link in links:
                    serial = self._require_row(
                        _serial_table(), link.get('serial_id'), '序列号',
                        'SERIAL_NOT_FOUND')
                    exists = tenant_scoped_query(self.ds, 
                        'SELECT id FROM %s WHERE serial_id = ? AND txn_type = ? '
                        'AND doc_type = ? AND doc_id = ? AND line_id = ?'
                        % _serial_tx_table(),
                        [serial['id'], 'transfer_in', DOC_TRANSFER,
                         header.get('id'), line.get('id')])
                    if exists:
                        continue
                    if serial.get('usage_status') != STATUS_IN_TRANSIT:
                        raise SerialNumberError(
                            '序列号 %s 当前状态 %s 不可调入' % (
                                serial.get('serial_no'),
                                serial.get('usage_status')),
                            field_name='serial_no',
                            rule='SERIAL_NOT_AVAILABLE')
                    duplicate = self._find_serial(
                        serial.get('item_id'), target_org,
                        serial.get('serial_no'))
                    if duplicate and duplicate.get('id') != serial.get('id'):
                        raise SerialNumberError(
                            '目标组织已存在同号序列号：%s'
                            % serial.get('serial_no'),
                            field_name='serial_no', rule='SERIAL_DUPLICATE')
                    batch_id = self._resolve_batch_id(
                        target_org, serial.get('item_id'), rline.get('lot_no'))
                    inv_tx_id = self._find_inv_tx(
                        'receipt:%s:post' % receipt_id, rline.get('id'))
                    now = now_str()
                    self._insert_txn(
                        serial['id'], 'transfer_in', now,
                        inventory_transaction_id=inv_tx_id,
                        org_from_id=serial.get('org_id'),
                        org_to_id=target_org,
                        location_from_id=serial.get('current_location_id'),
                        location_to_id=target_location,
                        batch_from_id=serial.get('batch_id'),
                        batch_to_id=batch_id,
                        usage_from=STATUS_IN_TRANSIT,
                        usage_to=STATUS_IN_STORES,
                        doc_type=DOC_TRANSFER,
                        doc_id=header.get('id'),
                        line_id=line.get('id'),
                        remark='调拨单 %s 收货' % header.get('transfer_order_no'))
                    tenant_scoped_execute(self.ds, 
                        'UPDATE %s SET org_id = ?, usage_status = ?, '
                        'current_location_id = ?, batch_id = COALESCE(?, batch_id), '
                        'received_at = COALESCE(received_at, ?), updated_at = ? '
                        'WHERE id = ?' % _serial_table(),
                        [target_org, STATUS_IN_STORES, target_location, batch_id,
                         now, now, serial['id']])
                    registered += 1
        return {'transfer_order_id': transfer_order_id,
                'receipt_id': receipt_id, 'registered': registered}

    def _transfer_receipt_groups(self, transfer_order_id: Any,
                                 receipt_id: Any) -> List[Any]:
        header = self._require_row(TRANSFER_TABLE, transfer_order_id, '调拨单',
                                   'SERIAL_TRANSFER_NOT_FOUND')
        self._require_row(_receipt_table(), receipt_id, '收货单',
                          'SERIAL_RECEIPT_NOT_FOUND')
        rlines = tenant_scoped_query(self.ds, 
            'SELECT * FROM %s WHERE receipt_id = ? AND status <> ?'
            % _receipt_line_table(), [receipt_id, 'cancelled'])
        groups: List[Any] = []
        for rline in rlines:
            net = _as_float(rline.get('qty_received')) \
                - _as_float(rline.get('qty_rejected'))
            if net <= 0:
                continue
            line = self._require_row(
                TRANSFER_LINE_TABLE, rline.get('source_line_id'), '调拨行',
                'SERIAL_TRANSFER_LINE_NOT_FOUND')
            item = self._require_item(line.get('item_id'))
            if not bool(item.get('serial_tracked')):
                continue
            links = self._links(DOC_RECEIPT, rline.get('id')) \
                or self._links(DOC_TRANSFER, line.get('id'))
            if len(links) != int(round(net)):
                raise SerialNumberError(
                    '收货序列号数量必须等于净收数量 %s，实际 %s' % (
                        int(round(net)), len(links)),
                    field_name='serial_no',
                    rule='SERIAL_TRANSFER_COUNT_MISMATCH')
            for link in links:
                serial = self._require_row(
                    _serial_table(), link.get('serial_id'), '序列号',
                    'SERIAL_NOT_FOUND')
                exists = tenant_scoped_query(self.ds, 
                    'SELECT id FROM %s WHERE serial_id = ? AND txn_type = ? '
                    'AND doc_type = ? AND doc_id = ? AND line_id = ?'
                    % _serial_tx_table(),
                    [serial['id'], 'transfer_in', DOC_TRANSFER,
                     header.get('id'), line.get('id')])
                if exists:
                    continue
                if serial.get('usage_status') != STATUS_IN_TRANSIT:
                    raise SerialNumberError(
                        '序列号 %s 当前状态 %s 不可调入' % (
                            serial.get('serial_no'),
                            serial.get('usage_status')),
                        field_name='serial_no', rule='SERIAL_NOT_AVAILABLE')
            groups.append((rline, line, links))
        return groups

    # ------------------------------------------------------------------
    # 库存调整（FR-002 / FR-003 / FR-004）
    # ------------------------------------------------------------------
    def precheck_adjustment(self, adjustment_id: Any) -> None:
        header = self._require_row(ADJ_TABLE, adjustment_id, '调整单',
                                   'INV_ADJ_NOT_FOUND')
        lines = tenant_scoped_query(self.ds, 
            'SELECT * FROM %s WHERE adjustment_id = ? ORDER BY line_no, id'
            % ADJ_LINE_TABLE, [adjustment_id])
        adj_type = header.get('adjustment_type')
        for line in lines:
            item = self._require_item(line.get('item_id'))
            if not bool(item.get('serial_tracked')):
                continue
            qty = _as_float(line.get('qty'))
            if adj_type == 'status_transfer':
                rows = self._line_serials(
                    line, DOC_ADJUSTMENT, qty, 'none',
                    header.get('org_id'), item, 'SERIAL_STATUS_PAIR_INVALID',
                    header=header, link=False)
                source = line.get('from_stock_status')
                if source == line.get('to_stock_status'):
                    raise SerialNumberError(
                        '状态转移前后状态不能相同',
                        field_name='to_stock_status',
                        rule='SERIAL_STATUS_PAIR_INVALID')
                for serial in rows:
                    self._assert_quality(serial, source)
            elif adj_type in ('qty_decrease', 'scrap'):
                rows = self._line_serials(
                    line, DOC_ADJUSTMENT, qty, 'out',
                    header.get('org_id'), item, 'SERIAL_ADJUST_COUNT_MISMATCH',
                    header=header, allowed=(STATUS_IN_STORES,), link=False)
                for serial in rows:
                    self._assert_quality(serial, line.get('from_stock_status'))
            elif adj_type in ('qty_increase', 'opening'):
                rows = self._line_serials(
                    line, DOC_ADJUSTMENT, qty, 'in',
                    header.get('org_id'), item, 'SERIAL_ADJUST_COUNT_MISMATCH',
                    header=header, source_type='opening', link=False,
                    allow_new=True,
                    quality_status=(line.get('to_stock_status')
                                    or 'unrestricted'))
                for serial in rows:
                    self._assert_quality(serial, line.get('to_stock_status'))

    def register_adjustment(self, adjustment_id: Any) -> Dict[str, Any]:
        header = self._require_row(ADJ_TABLE, adjustment_id, '调整单',
                                   'INV_ADJ_NOT_FOUND')
        lines = tenant_scoped_query(self.ds, 
            'SELECT * FROM %s WHERE adjustment_id = ? ORDER BY line_no, id'
            % ADJ_LINE_TABLE, [adjustment_id])
        adj_type = header.get('adjustment_type')
        event_key = 'adjustment:%s' % header.get('adjustment_no')
        txn_date = header.get('posting_date') or now_str()
        org_id = header.get('org_id')
        registered = 0
        skipped = 0
        with self.ds.transaction():
            for line in lines:
                item = self._require_item(line.get('item_id'))
                if not bool(item.get('serial_tracked')):
                    continue
                qty = _as_float(line.get('qty'))
                if adj_type == 'status_transfer':
                    rows = self._line_serials(
                        line, DOC_ADJUSTMENT, qty, 'none', org_id, item,
                        'SERIAL_STATUS_PAIR_INVALID', header=header, link=False)
                    self._apply_quality_transfer(header, line, rows, txn_date)
                    registered += len(rows)
                    continue
                direction = 'in' if adj_type in ('qty_increase', 'opening') \
                    else 'out'
                create = direction == 'in'
                rows = self._line_serials(
                    line, DOC_ADJUSTMENT, qty, direction, org_id, item,
                    'SERIAL_ADJUST_COUNT_MISMATCH',
                    header=header, create=create, source_type='opening',
                    quality_status=(line.get('to_stock_status')
                                    if create else None),
                    allowed=(STATUS_IN_STORES,) if not create else None)
                inv_tx_id = self._find_inv_tx(event_key, str(line.get('id')))
                for serial in rows:
                    if direction == 'in':
                        if self._apply_adjust_in(
                                header, line, serial, org_id, inv_tx_id,
                                txn_date):
                            registered += 1
                        else:
                            skipped += 1
                    else:
                        if self._apply_scrap(
                                header, line, serial, org_id, inv_tx_id,
                                txn_date):
                            registered += 1
                        else:
                            skipped += 1
        return {'adjustment_id': adjustment_id, 'registered': registered,
                'skipped': skipped}

    def _apply_quality_transfer(self, header: Dict[str, Any],
                                line: Dict[str, Any],
                                rows: List[Dict[str, Any]],
                                txn_date: Any) -> None:
        source = line.get('from_stock_status')
        target = line.get('to_stock_status')
        for serial in rows:
            self._assert_quality(serial, source)
            self._insert_txn(
                serial['id'], TXN_STATUS_CHANGE, txn_date,
                org_from_id=serial.get('org_id'),
                org_to_id=serial.get('org_id'),
                quality_from=source, quality_to=target,
                doc_type=DOC_ADJUSTMENT, doc_id=header.get('id'),
                line_id=line.get('id'), remark='调整单状态转移')
            tenant_scoped_execute(self.ds, 
                'UPDATE %s SET quality_status = ?, updated_at = ? WHERE id = ?'
                % _serial_table(), [target, now_str(), serial['id']])

    def _apply_adjust_in(self, header: Dict[str, Any],
                         line: Dict[str, Any], serial: Dict[str, Any],
                         org_id: Any, inv_tx_id: Any,
                         txn_date: Any) -> bool:
        exists = tenant_scoped_query(self.ds, 
            'SELECT id FROM %s WHERE serial_id = ? AND txn_type = ? '
            'AND doc_type = ? AND doc_id = ? AND line_id = ?'
            % _serial_tx_table(),
            [serial['id'], TXN_ADJUST, DOC_ADJUSTMENT, header.get('id'),
             line.get('id')])
        if exists:
            return False
        if serial.get('usage_status') not in (STATUS_DEFINED, STATUS_RETURNED):
            raise SerialNumberError(
                '序列号 %s 当前状态 %s 不可增加入库' % (
                    serial.get('serial_no'), serial.get('usage_status')),
                field_name='serial_no', rule='SERIAL_NOT_AVAILABLE')
        now = now_str()
        self._ensure_link(DOC_ADJUSTMENT, header.get('id'), line.get('id'),
                          serial['id'], 'in')
        self._insert_txn(
            serial['id'], TXN_ADJUST, txn_date,
            inventory_transaction_id=inv_tx_id,
            org_from_id=org_id, org_to_id=org_id,
            location_from_id=serial.get('current_location_id'),
            location_to_id=line.get('location_id'),
            batch_from_id=serial.get('batch_id'),
            batch_to_id=line.get('batch_id'),
            usage_from=serial.get('usage_status'),
            usage_to=STATUS_IN_STORES,
            doc_type=DOC_ADJUSTMENT, doc_id=header.get('id'),
            line_id=line.get('id'),
            remark='调整单 %s 增加' % header.get('adjustment_no'))
        tenant_scoped_execute(self.ds, 
            'UPDATE %s SET usage_status = ?, quality_status = ?, '
            'current_location_id = ?, batch_id = COALESCE(?, batch_id), '
            'received_at = COALESCE(received_at, ?), updated_at = ? WHERE id = ?'
            % _serial_table(),
            [STATUS_IN_STORES,
             line.get('to_stock_status') or serial.get('quality_status'),
             line.get('location_id'), line.get('batch_id'), now, now,
             serial['id']])
        return True

    def _apply_scrap(self, header: Dict[str, Any], line: Dict[str, Any],
                     serial: Dict[str, Any], org_id: Any, inv_tx_id: Any,
                     txn_date: Any) -> bool:
        exists = tenant_scoped_query(self.ds, 
            'SELECT id FROM %s WHERE serial_id = ? AND txn_type = ? '
            'AND doc_type = ? AND doc_id = ? AND line_id = ?'
            % _serial_tx_table(),
            [serial['id'], 'scrap', DOC_ADJUSTMENT, header.get('id'),
             line.get('id')])
        if exists:
            return False
        if serial.get('usage_status') != STATUS_IN_STORES:
            raise SerialNumberError(
                '序列号 %s 当前状态 %s 不可减少 / 报废' % (
                    serial.get('serial_no'), serial.get('usage_status')),
                field_name='serial_no', rule='SERIAL_NOT_AVAILABLE')
        now = now_str()
        self._ensure_link(DOC_ADJUSTMENT, header.get('id'), line.get('id'),
                          serial['id'], 'out')
        self._insert_txn(
            serial['id'], 'scrap', txn_date,
            inventory_transaction_id=inv_tx_id,
            org_from_id=org_id, org_to_id=org_id,
            location_from_id=serial.get('current_location_id'),
            batch_from_id=serial.get('batch_id'),
            usage_from=STATUS_IN_STORES, usage_to=STATUS_SCRAPPED,
            doc_type=DOC_ADJUSTMENT, doc_id=header.get('id'),
            line_id=line.get('id'),
            remark='调整单 %s 减少 / 报废' % header.get('adjustment_no'))
        tenant_scoped_execute(self.ds, 
            'UPDATE %s SET usage_status = ?, current_location_id = NULL, '
            'scrapped_at = COALESCE(scrapped_at, ?), updated_at = ? WHERE id = ?'
            % _serial_table(), [STATUS_SCRAPPED, now, now, serial['id']])
        return True

    # ------------------------------------------------------------------
    # 盘点差异（FR-005 / FR-006）
    # ------------------------------------------------------------------
    def precheck_count(self, count_id: Any) -> None:
        header = self._require_row(CNT_TABLE, count_id, '盘点单',
                                   'INV_COUNT_NOT_FOUND')
        lines = tenant_scoped_query(self.ds, 
            'SELECT * FROM %s WHERE count_id = ? ORDER BY line_no, id'
            % CNT_LINE_TABLE, [count_id])
        for line in lines:
            variance = (_as_float(line.get('counted_qty'))
                        - _as_float(line.get('snapshot_qty')))
            if abs(variance) <= 1e-9:
                continue
            item = self._require_item(line.get('item_id'))
            if not bool(item.get('serial_tracked')):
                continue
            direction = 'in' if variance > 0 else 'out'
            self._line_serials(
                line, DOC_COUNT, abs(variance), direction,
                header.get('org_id'), item, 'SERIAL_COUNT_SERIAL_REQUIRED',
                header=header, source_type='opening', link=False,
                allow_new=(variance > 0),
                quality_status=(line.get('stock_status')
                                if variance > 0 else None),
                allowed=(STATUS_IN_STORES,) if variance < 0 else None)

    def register_count(self, count_id: Any) -> Dict[str, Any]:
        header = self._require_row(CNT_TABLE, count_id, '盘点单',
                                   'INV_COUNT_NOT_FOUND')
        lines = tenant_scoped_query(self.ds, 
            'SELECT * FROM %s WHERE count_id = ? ORDER BY line_no, id'
            % CNT_LINE_TABLE, [count_id])
        event_key = 'count:%s' % header.get('count_no')
        txn_date = header.get('posting_date') or now_str()
        org_id = header.get('org_id')
        registered = 0
        with self.ds.transaction():
            for line in lines:
                variance = (_as_float(line.get('counted_qty'))
                            - _as_float(line.get('snapshot_qty')))
                if abs(variance) <= 1e-9:
                    continue
                item = self._require_item(line.get('item_id'))
                if not bool(item.get('serial_tracked')):
                    continue
                direction = 'in' if variance > 0 else 'out'
                rows = self._line_serials(
                    line, DOC_COUNT, abs(variance), direction, org_id, item,
                    'SERIAL_COUNT_SERIAL_REQUIRED', header=header,
                    create=(variance > 0), source_type='opening',
                    quality_status=(line.get('stock_status')
                                    if variance > 0 else None),
                    allowed=(STATUS_IN_STORES,) if variance < 0 else None)
                inv_tx_id = self._find_inv_tx(event_key, str(line.get('id')))
                for serial in rows:
                    if direction == 'in':
                        registered += int(self._apply_count_in(
                            header, line, serial, org_id, inv_tx_id, txn_date))
                    else:
                        registered += int(self._apply_count_out(
                            header, line, serial, org_id, inv_tx_id, txn_date))
        return {'count_id': count_id, 'registered': registered}

    def _apply_count_in(self, header: Dict[str, Any], line: Dict[str, Any],
                        serial: Dict[str, Any], org_id: Any, inv_tx_id: Any,
                        txn_date: Any) -> bool:
        exists = tenant_scoped_query(self.ds, 
            'SELECT id FROM %s WHERE serial_id = ? AND txn_type = ? '
            'AND doc_type = ? AND doc_id = ? AND line_id = ?'
            % _serial_tx_table(),
            [serial['id'], TXN_ADJUST, DOC_COUNT, header.get('id'),
             line.get('id')])
        if exists:
            return False
        if serial.get('usage_status') not in (STATUS_DEFINED, STATUS_RETURNED):
            raise SerialNumberError(
                '序列号 %s 当前状态 %s 不可盘盈入库' % (
                    serial.get('serial_no'), serial.get('usage_status')),
                field_name='serial_no', rule='SERIAL_NOT_AVAILABLE')
        now = now_str()
        self._ensure_link(DOC_COUNT, header.get('id'), line.get('id'),
                          serial['id'], 'in')
        self._insert_txn(
            serial['id'], TXN_ADJUST, txn_date,
            inventory_transaction_id=inv_tx_id,
            org_from_id=org_id, org_to_id=org_id,
            location_from_id=serial.get('current_location_id'),
            location_to_id=line.get('location_id'),
            batch_from_id=serial.get('batch_id'),
            batch_to_id=line.get('batch_id'),
            usage_from=serial.get('usage_status'),
            usage_to=STATUS_IN_STORES,
            doc_type=DOC_COUNT, doc_id=header.get('id'),
            line_id=line.get('id'), remark='盘点单 %s 盘盈' % header.get('count_no'))
        tenant_scoped_execute(self.ds, 
            'UPDATE %s SET usage_status = ?, quality_status = ?, '
            'current_location_id = ?, batch_id = COALESCE(?, batch_id), '
            'received_at = COALESCE(received_at, ?), updated_at = ? WHERE id = ?'
            % _serial_table(),
            [STATUS_IN_STORES,
             line.get('stock_status') or serial.get('quality_status'),
             line.get('location_id'), line.get('batch_id'), now, now,
             serial['id']])
        return True

    def _apply_count_out(self, header: Dict[str, Any], line: Dict[str, Any],
                         serial: Dict[str, Any], org_id: Any, inv_tx_id: Any,
                         txn_date: Any) -> bool:
        exists = tenant_scoped_query(self.ds, 
            'SELECT id FROM %s WHERE serial_id = ? AND txn_type = ? '
            'AND doc_type = ? AND doc_id = ? AND line_id = ?'
            % _serial_tx_table(),
            [serial['id'], 'scrap', DOC_COUNT, header.get('id'),
             line.get('id')])
        if exists:
            return False
        if serial.get('usage_status') != STATUS_IN_STORES:
            raise SerialNumberError(
                '序列号 %s 当前状态 %s 不可盘亏' % (
                    serial.get('serial_no'), serial.get('usage_status')),
                field_name='serial_no', rule='SERIAL_NOT_AVAILABLE')
        now = now_str()
        self._ensure_link(DOC_COUNT, header.get('id'), line.get('id'),
                          serial['id'], 'out')
        self._insert_txn(
            serial['id'], 'scrap', txn_date,
            inventory_transaction_id=inv_tx_id,
            org_from_id=org_id, org_to_id=org_id,
            location_from_id=serial.get('current_location_id'),
            batch_from_id=serial.get('batch_id'),
            usage_from=STATUS_IN_STORES, usage_to=STATUS_SCRAPPED,
            doc_type=DOC_COUNT, doc_id=header.get('id'),
            line_id=line.get('id'), remark='盘点单 %s 盘亏' % header.get('count_no'))
        tenant_scoped_execute(self.ds, 
            'UPDATE %s SET usage_status = ?, current_location_id = NULL, '
            'scrapped_at = COALESCE(scrapped_at, ?), updated_at = ? WHERE id = ?'
            % _serial_table(), [STATUS_SCRAPPED, now, now, serial['id']])
        return True

    # ------------------------------------------------------------------
    # 完工入库与组件谱系（P6c）
    # ------------------------------------------------------------------
    def precheck_completion(self, work_order_id: Any,
                            receipt_id: Any) -> None:
        """完工过账前置（无副作用）：成品录号 + 组件号合法性（D7）。"""
        header = self._require_row(_receipt_table(), receipt_id, '收货单',
                                   'SERIAL_RECEIPT_NOT_FOUND')
        work_order = self._require_production_order(work_order_id)
        org_id = header.get('inventory_org_id') or header.get('org_id')
        lines = tenant_scoped_query(self.ds, 
            'SELECT * FROM %s WHERE receipt_id = ? AND status <> ?'
            % _receipt_line_table(), [receipt_id, 'cancelled'])
        for line in lines:
            net = _as_float(line.get('qty_received')) \
                - _as_float(line.get('qty_rejected'))
            self._precheck_line(line, net, DOC_RECEIPT, 'require_on_receipt',
                                'SERIAL_RECEIPT_COUNT_MISMATCH')
        self._completion_groups(work_order, org_id)

    def register_completion(self, work_order_id: Any, receipt_id: Any,
                            event_key: Any = None,
                            parent_serial_id: Any = None) -> Dict[str, Any]:
        """完工过账登记：成品建档入库 + 组件耗用 + 写单父谱系（D3/D4/D6）。"""
        header = self._require_row(_receipt_table(), receipt_id, '收货单',
                                   'SERIAL_RECEIPT_NOT_FOUND')
        work_order = self._require_production_order(work_order_id)
        org_id = header.get('inventory_org_id') or header.get('org_id')
        location_id = header.get('deliver_to_location_id')
        txn_date = (header.get('actual_arrival_date')
                    or header.get('receipt_date') or now_str())
        lines = tenant_scoped_query(self.ds, 
            'SELECT * FROM %s WHERE receipt_id = ? AND status <> ?'
            % _receipt_line_table(), [receipt_id, 'cancelled'])
        # 先做全量校验，任何不合法都不落库
        groups = self._completion_groups(work_order, org_id)
        produced: List[Dict[str, Any]] = []
        consumed = 0
        with self.ds.transaction():
            for line in lines:
                produced.extend(self._produce_line(
                    header, line, org_id, location_id, txn_date, event_key))
            parent_id = self._completion_parent(
                produced, groups, org_id, parent_serial_id)
            for component, rows in groups:
                for serial in rows:
                    if self._consume_component(
                            header, work_order, component, serial, org_id,
                            parent_id, txn_date):
                        consumed += 1
        logger.info('[serial] completion receipt=%s work_order=%s produced=%s '
                    'consumed=%s parent=%s', receipt_id, work_order_id,
                    len(produced), consumed, parent_id)
        return {'work_order_id': work_order_id, 'receipt_id': receipt_id,
                'produced': len(produced), 'consumed': consumed,
                'parent_serial_id': parent_id}

    def reverse_completion(self, work_order_id: Any,
                           receipt_id: Any) -> Dict[str, Any]:
        """完工红冲：成品 receive 与组件 issue 状态回退，保留谱系与 link。"""
        events = tenant_scoped_query(self.ds, 
            'SELECT * FROM %s WHERE txn_type IN (?, ?) AND '
            '((doc_type = ? AND doc_id = ?) OR (doc_type = ? AND doc_id = ?)) '
            'ORDER BY id' % _serial_tx_table(),
            [TXN_RECEIVE, 'issue', DOC_RECEIPT, receipt_id,
             DOC_WORK_ORDER, work_order_id])
        now = now_str()
        reverted = 0
        with self.ds.transaction():
            for event in events:
                serial = self._require_row(
                    _serial_table(), event.get('serial_id'), '序列号',
                    'SERIAL_NOT_FOUND')
                if serial.get('usage_status') != event.get('usage_to'):
                    continue
                back = event.get('usage_from')
                self._insert_txn(
                    serial['id'], TXN_ADJUST, now,
                    org_from_id=event.get('org_to_id'),
                    org_to_id=event.get('org_from_id'),
                    location_from_id=event.get('location_to_id'),
                    location_to_id=event.get('location_from_id'),
                    usage_from=event.get('usage_to'), usage_to=back,
                    doc_type=event.get('doc_type'), doc_id=event.get('doc_id'),
                    line_id=event.get('line_id'),
                    remark='完工红冲 收货单 %s' % receipt_id)
                updates = ['usage_status = ?', 'updated_at = ?']
                params: List[Any] = [back, now]
                if back == STATUS_IN_STORES:
                    updates.append('current_location_id = ?')
                    params.append(event.get('location_from_id'))
                elif back == STATUS_DEFINED:
                    updates.append('current_location_id = NULL')
                if event.get('txn_type') == TXN_RECEIVE:
                    updates.append('produced_at = NULL')
                params.append(serial['id'])
                tenant_scoped_execute(self.ds, 
                    'UPDATE %s SET %s WHERE id = ?'
                    % (_serial_table(), ', '.join(updates)), params)
                reverted += 1
        return {'work_order_id': work_order_id, 'receipt_id': receipt_id,
                'reverted': reverted}

    def genealogy(self, serial_id: Any, depth: Any = 1) -> Dict[str, Any]:
        """只读谱系：向上找父号、向下找子号；depth 截断 1..5，防环。"""
        serial = self._require_row(_serial_table(), serial_id, '序列号',
                                   'SERIAL_NOT_FOUND')
        try:
            depth = int(depth or 1)
        except (TypeError, ValueError):
            depth = 1
        depth = max(1, min(depth, 5))
        return {
            'serial': serial,
            'parents': self._genealogy_up(serial, depth, {serial['id']}),
            'children': self._genealogy_down(serial['id'], depth,
                                             {serial['id']}),
        }

    # ------------------------------ 内部工具
    def _require_production_order(self, work_order_id: Any) -> Dict[str, Any]:
        order = self._require_row(WORK_ORDER_TABLE, work_order_id, '生产工单',
                                  'SERIAL_COMPLETION_WORK_ORDER_INVALID')
        if str(order.get('order_type') or '').strip().lower() != 'production':
            raise SerialNumberError('来源工单不是生产工单',
                                    field_name='work_order_id',
                                    rule='SERIAL_COMPLETION_WORK_ORDER_INVALID')
        status = str(order.get('status') or '').strip().lower()
        if status not in ('new', 'in progress'):
            raise SerialNumberError(
                '工单状态 %s 不允许完工' % order.get('status'),
                field_name='work_order_id',
                rule='SERIAL_COMPLETION_WORK_ORDER_INVALID')
        return order

    def _completion_groups(self, work_order: Dict[str, Any],
                           org_id: Any) -> List[Any]:
        """校验组件链接并返回 [(component, rows)]（D7，无副作用）。"""
        components = tenant_scoped_query(self.ds, 
            'SELECT * FROM %s WHERE work_order_id = ? ORDER BY line_no, id'
            % WORK_ORDER_COMPONENT_TABLE, [work_order.get('id')])
        groups: List[Any] = []
        for component in components:
            item = self._require_item(component.get('component_item_id'))
            links = self._links(DOC_WORK_ORDER, component.get('id'))
            if not bool(item.get('serial_tracked')):
                if links:
                    raise SerialNumberError(
                        '组件物料未启用序列号管理，不能录入组件序列号',
                        field_name='serial_no', rule='SERIAL_ITEM_NOT_TRACKED')
                continue
            required = int(round(_as_float(component.get('qty_required'))))
            if bool(component.get('optional_flag')):
                if len(links) > required:
                    raise SerialNumberError(
                        '可选组件序列号数量不能超过需求数量 %s，实际 %s'
                        % (required, len(links)),
                        field_name='serial_no',
                        rule='SERIAL_COMPONENT_COUNT_MISMATCH')
            elif len(links) != required:
                raise SerialNumberError(
                    '组件序列号数量必须等于需求数量 %s，实际 %s'
                    % (required, len(links)),
                    field_name='serial_no',
                    rule='SERIAL_COMPONENT_COUNT_MISMATCH')
            rows: List[Dict[str, Any]] = []
            for link in links:
                serial = self._require_row(
                    _serial_table(), link.get('serial_id'), '序列号',
                    'SERIAL_NOT_FOUND')
                if str(serial.get('item_id')) \
                        != str(component.get('component_item_id')):
                    raise SerialNumberError(
                        '序列号 %s 的物料与组件行不一致' % serial.get('serial_no'),
                        field_name='serial_no',
                        rule='SERIAL_COMPONENT_ITEM_MISMATCH')
                self._assert_org(serial, org_id)
                if serial.get('usage_status') != STATUS_IN_STORES:
                    raise SerialNumberError(
                        '组件序列号 %s 当前状态 %s 不在库' % (
                            serial.get('serial_no'),
                            serial.get('usage_status')),
                        field_name='serial_no',
                        rule='SERIAL_COMPONENT_NOT_IN_STORES')
                if not _blank(serial.get('parent_serial_id')):
                    raise SerialNumberError(
                        '组件序列号 %s 已有父号，不允许重复挂接'
                        % serial.get('serial_no'),
                        field_name='serial_no',
                        rule='SERIAL_PARENT_ALREADY_SET')
                rows.append(serial)
            groups.append((component, rows))
        return groups

    def _produce_line(self, header: Dict[str, Any], line: Dict[str, Any],
                      org_id: Any, location_id: Any, txn_date: Any,
                      event_key: Any = None) -> List[Dict[str, Any]]:
        net = _as_float(line.get('qty_received')) \
            - _as_float(line.get('qty_rejected'))
        if net <= 0:
            return []
        item = self._require_item(line.get('item_id'))
        line_serial = self._line_serial_no(DOC_RECEIPT, line)
        if not bool(item.get('serial_tracked')):
            if line_serial:
                raise SerialNumberError(
                    '物料未启用序列号管理，行内不能填写序列号',
                    field_name='serial_no', rule='SERIAL_ITEM_NOT_TRACKED')
            return []

        links = self._links(DOC_RECEIPT, line.get('id'))
        if not links and line_serial:
            if net > 1:
                raise SerialNumberError(
                    '数量大于 1 时不能用单值序列号快捷录入，请走序列号子表',
                    field_name='serial_no',
                    rule='SERIAL_SINGLE_VALUE_WITH_MULTI_QTY')
            serial = self._ensure_serial(
                item, org_id, line_serial, header, line, 'produced',
                source_doc_type=DOC_RECEIPT)
            self._ensure_link(DOC_RECEIPT, header.get('id'), line.get('id'),
                              serial['id'], 'in')
            links = self._links(DOC_RECEIPT, line.get('id'))
        if bool(item.get('require_on_receipt')) \
                and int(round(net)) != len(links):
            raise SerialNumberError(
                '完工行序列号数量必须等于净收数量 %s，实际 %s'
                % (int(round(net)), len(links)),
                field_name='serial_no', rule='SERIAL_RECEIPT_COUNT_MISMATCH')

        inv_tx_id = self._find_inv_tx(event_key, line.get('id')) \
            if event_key else None
        now = now_str()
        produced: List[Dict[str, Any]] = []
        for link in links:
            serial = self._require_row(_serial_table(), link.get('serial_id'),
                                       '序列号', 'SERIAL_NOT_FOUND')
            if serial.get('usage_status') == STATUS_SCRAPPED:
                raise SerialNumberError('已报废序列号不能再完工入库',
                                        field_name='serial_no',
                                        rule='SERIAL_STATUS_TRANSITION_INVALID')
            self._assert_org(serial, org_id)
            existing = tenant_scoped_query(self.ds, 
                'SELECT id FROM %s WHERE serial_id = ? AND txn_type = ? '
                'AND doc_type = ? AND doc_id = ? AND line_id = ?'
                % _serial_tx_table(),
                [serial['id'], TXN_RECEIVE, DOC_RECEIPT, header.get('id'),
                 line.get('id')])
            if not existing:
                usage_from = serial.get('usage_status')
                if usage_from not in (STATUS_DEFINED, STATUS_RETURNED,
                                      STATUS_IN_STORES):
                    raise SerialNumberError(
                        '序列号 %s 当前状态 %s 不可完工入库' % (
                            serial.get('serial_no'), usage_from),
                        field_name='serial_no',
                        rule='SERIAL_STATUS_TRANSITION_INVALID')
                self._insert_txn(
                    serial['id'], TXN_RECEIVE, txn_date,
                    inventory_transaction_id=inv_tx_id, org_to_id=org_id,
                    location_to_id=location_id, usage_from=usage_from,
                    usage_to=STATUS_IN_STORES, doc_type=DOC_RECEIPT,
                    doc_id=header.get('id'), line_id=line.get('id'),
                    remark='完工收货单 %s' % header.get('receipt_no'))
            tenant_scoped_execute(self.ds, 
                'UPDATE %s SET usage_status = ?, source_type = ?, '
                'current_location_id = ?, produced_at = COALESCE(produced_at, ?), '
                'received_at = COALESCE(received_at, ?), updated_at = ? '
                'WHERE id = ?' % _serial_table(),
                [STATUS_IN_STORES, 'produced', location_id, txn_date, txn_date,
                 now, serial['id']])
            produced.append(dict(serial, usage_status=STATUS_IN_STORES))
        return produced

    def _completion_parent(self, produced: List[Dict[str, Any]],
                            groups: Any, org_id: Any,
                            parent_serial_id: Any = None) -> Optional[Any]:
        has_components = any(rows for _component, rows in groups)
        if not _blank(parent_serial_id):
            parent = self._require_row(_serial_table(), parent_serial_id, '序列号',
                                       'SERIAL_NOT_FOUND')
            self._assert_org(parent, org_id)
            return parent['id']
        if not has_components:
            return None
        if not produced:
            # 成品未启序列号管理时不存在父号，组件仍可耗用（无谱系）
            return None
        if len(produced) > 1:
            raise SerialNumberError(
                '成品序列号多于 1 个，请显式指定组件父号',
                field_name='parent_serial_id',
                rule='SERIAL_COMPLETION_PARENT_AMBIGUOUS')
        return produced[0]['id']

    def _consume_component(self, header: Dict[str, Any],
                           work_order: Dict[str, Any],
                           component: Dict[str, Any],
                           serial: Dict[str, Any], org_id: Any,
                           parent_serial_id: Any, txn_date: Any) -> bool:
        existing = tenant_scoped_query(self.ds, 
            'SELECT id FROM %s WHERE serial_id = ? AND txn_type = ? '
            'AND doc_type = ? AND doc_id = ? AND line_id = ?'
            % _serial_tx_table(),
            [serial['id'], 'issue', DOC_WORK_ORDER, work_order.get('id'),
             component.get('id')])
        if existing:
            return False
        now = now_str()
        self._insert_txn(
            serial['id'], 'issue', txn_date,
            org_from_id=org_id, org_to_id=org_id,
            location_from_id=serial.get('current_location_id'),
            usage_from=STATUS_IN_STORES, usage_to=STATUS_ISSUED,
            doc_type=DOC_WORK_ORDER, doc_id=work_order.get('id'),
            line_id=component.get('id'),
            remark='生产工单 %s 组件耗用' % work_order.get('work_order_no'))
        updates = ['usage_status = ?', 'current_location_id = NULL',
                   'updated_at = ?']
        params: List[Any] = [STATUS_ISSUED, now]
        if not _blank(parent_serial_id):
            updates.append('parent_serial_id = ?')
            updates.append('relation_type = ?')
            params.extend([parent_serial_id, 'assembly'])
        params.append(serial['id'])
        tenant_scoped_execute(self.ds, 
            'UPDATE %s SET %s WHERE id = ?'
            % (_serial_table(), ', '.join(updates)), params)
        return True

    def _genealogy_up(self, serial: Dict[str, Any], remaining: int,
                      seen: set) -> List[Dict[str, Any]]:
        if remaining <= 0:
            return []
        parent_id = serial.get('parent_serial_id')
        if _blank(parent_id) or parent_id in seen:
            return []
        rows = tenant_scoped_query(self.ds, 'SELECT * FROM %s WHERE id = ?' % _serial_table(),
                             [parent_id])
        if not rows:
            return []
        parent = rows[0]
        seen.add(parent['id'])
        return [{'serial': parent,
                 'relation_type': serial.get('relation_type'),
                 'parents': self._genealogy_up(parent, remaining - 1, seen)}]

    def _genealogy_down(self, serial_id: Any, remaining: int,
                        seen: set) -> List[Dict[str, Any]]:
        if remaining <= 0:
            return []
        rows = tenant_scoped_query(self.ds, 
            'SELECT * FROM %s WHERE parent_serial_id = ? ORDER BY id'
            % _serial_table(), [serial_id])
        children: List[Dict[str, Any]] = []
        for row in rows:
            if row['id'] in seen:
                continue
            seen.add(row['id'])
            children.append({
                'serial': row,
                'relation_type': row.get('relation_type'),
                'children': self._genealogy_down(row['id'], remaining - 1, seen),
            })
        return children

    # ------------------------------------------------------------------
    # 供过账钩子 / 拦截器使用的小工具
    # ------------------------------------------------------------------
    def validate_item_switches(self, payload: Dict[str, Any],
                               existing: Optional[Dict[str, Any]] = None) -> None:
        """require_on_receipt / require_on_issue 为 1 时 serial_tracked 必须为 1。"""
        merged = dict(existing or {})
        merged.update(payload or {})
        tracked = bool(merged.get('serial_tracked'))
        if not tracked and (merged.get('require_on_receipt')
                            or merged.get('require_on_issue')):
            raise SerialNumberError(
                '启用收货 / 发货强制录号前必须先启用序列号管理',
                field_name='serial_tracked',
                rule='SERIAL_ITEM_SWITCH_INVALID')

    def line_link_count(self, doc_type: str, line_id: Any) -> int:
        rows = tenant_scoped_query(self.ds, 
            'SELECT COUNT(*) AS cnt FROM %s WHERE doc_type = ? AND line_id = ?'
            % _link_table(), [doc_type, line_id])
        return int(rows[0]['cnt']) if rows else 0

    # ------------------------------------------------------------------
    # 内部工具
    # ------------------------------------------------------------------
    def _require_item(self, item_id: Any) -> Dict[str, Any]:
        return self._require_row(_item_table(), item_id, '物料',
                                 'SERIAL_ITEM_NOT_FOUND')

    def _require_row(self, table: str, row_id: Any, label: str,
                     rule: str) -> Dict[str, Any]:
        return require_row(
            self.ds, table, row_id, error=SerialNumberError,
            field='%s_id' % table.rstrip('s'), rule=rule,
            blank='%s不能为空' % label,
            not_found='%s不存在：%s' % (label, row_id))

    def _find_serial(self, item_id: Any, org_id: Any,
                     serial_no: str) -> Optional[Dict[str, Any]]:
        rows = tenant_scoped_query(self.ds, 
            'SELECT * FROM %s WHERE item_id = ? AND org_id = ? AND serial_no = ?'
            % _serial_table(), [item_id, org_id, serial_no])
        return rows[0] if rows else None

    def _ensure_serial(self, item: Dict[str, Any], org_id: Any, serial_no: str,
                       header: Dict[str, Any], line: Dict[str, Any],
                       source_type: str, quality_status: str = 'unrestricted',
                       source_doc_type: Optional[str] = None) -> Dict[str, Any]:
        serial_no = normalize_serial_no(serial_no)
        row = self._find_serial(item.get('id'), org_id, serial_no)
        if row:
            return row
        return self.create_or_get({
            'item_id': item.get('id'), 'org_id': org_id,
            'serial_no': serial_no, 'source_type': source_type,
            'quality_status': quality_status,
            'source_doc_type': source_doc_type or (
                'receipt' if header.get('receipt_no') else 'shipment'),
            'source_doc_id': header.get('id'), 'received_at': now_str(),
            'remark': '过账快捷录入建档'})

    def _line_serials(self, line: Dict[str, Any], doc_type: str, qty: Any,
                      direction: str, org_id: Any, item: Dict[str, Any],
                      rule: str, create: bool = False,
                      source_type: str = 'opening',
                      header: Optional[Dict[str, Any]] = None,
                      quality_status: Optional[str] = None,
                      allowed: Optional[tuple] = None,
                      link: bool = True,
                      allow_new: bool = False) -> List[Dict[str, Any]]:
        """解析一行序列号：链接优先，qty=1 允许 `serial_no` 快捷录入。"""
        header = dict(header or {})
        qty_int = int(round(_as_float(qty)))
        if qty_int <= 0:
            return []
        line_serial = self._line_serial_no(doc_type, line)
        if not bool(item.get('serial_tracked')):
            if line_serial:
                raise SerialNumberError(
                    '该物料未启用序列号管理，不能录入序列号',
                    field_name='serial_no', rule='SERIAL_ITEM_NOT_TRACKED')
            return []
        links = self._links(doc_type, line.get('id'))
        if not links and line_serial:
            if qty_int > 1:
                raise SerialNumberError(
                    '数量大于 1 时不能用单值序列号快捷录入，请走序列号子表',
                    field_name='serial_no',
                    rule='SERIAL_SINGLE_VALUE_WITH_MULTI_QTY')
            serial = self._find_serial(item.get('id'), org_id, line_serial)
            if serial is None:
                if allow_new:
                    return []
                if not create:
                    raise SerialNumberError(
                        '序列号不存在：%s' % line_serial,
                        field_name='serial_no', rule='SERIAL_NOT_FOUND')
                serial = self._ensure_serial(
                    item, org_id, line_serial, header, line, source_type,
                    quality_status=quality_status or 'unrestricted',
                    source_doc_type=doc_type)
            if link:
                self._ensure_link(doc_type, header.get('id'), line.get('id'),
                                  serial['id'], direction)
                links = self._links(doc_type, line.get('id'))
            else:
                self._assert_serial_available(serial, org_id, direction, allowed)
                return [serial]
        if len(links) != qty_int:
            raise SerialNumberError(
                '序列号数量必须等于单据数量 %s，实际 %s' % (qty_int, len(links)),
                field_name='serial_no', rule=rule)
        rows: List[Dict[str, Any]] = []
        for link_row in links:
            serial = self._require_row(_serial_table(), link_row.get('serial_id'),
                                       '序列号', 'SERIAL_NOT_FOUND')
            self._assert_serial_available(serial, org_id, direction, allowed)
            rows.append(serial)
        return rows

    def _line_serial_no(self, doc_type: str, line: Dict[str, Any]) -> str:
        """读取行 `serial_no`；行字典缺列时按行 id 回查，旧替身无列返回空。"""
        if 'serial_no' in line:
            return normalize_serial_no(line.get('serial_no'))
        table = _line_table_by_doc(doc_type)
        if not table or _blank(line.get('id')):
            return ''
        try:
            rows = tenant_scoped_query(self.ds, 
                'SELECT serial_no FROM %s WHERE id = ?' % table,
                [line.get('id')])
            return normalize_serial_no(rows[0].get('serial_no')) if rows else ''
        except Exception:  # noqa: BLE001 - 旧库 / 旧替身无该列
            return ''

    def _assert_serial_available(self, serial: Dict[str, Any], org_id: Any,
                                 direction: str, allowed: Optional[tuple]) -> None:
        self._assert_org(serial, org_id)
        if direction == 'out':
            allow = allowed or OUTBOUND_ALLOWED
            if serial.get('usage_status') not in allow:
                raise SerialNumberError(
                    '序列号 %s 当前状态 %s 不可出库' % (
                        serial.get('serial_no'), serial.get('usage_status')),
                    field_name='serial_no', rule='SERIAL_NOT_AVAILABLE')

    def _assert_quality(self, serial: Dict[str, Any], expected: Any) -> None:
        if not expected:
            return
        current = serial.get('quality_status') or 'unrestricted'
        if current != expected:
            raise SerialNumberError(
                '序列号 %s 质量状态 %s 与单据要求 %s 不一致' % (
                    serial.get('serial_no'), current, expected),
                field_name='serial_no', rule='SERIAL_STATUS_PAIR_INVALID')

    def _ensure_link(self, doc_type: str, doc_id: Any, line_id: Any,
                     serial_id: Any, direction: str) -> None:
        from meta.services.trace_link_service import link_serial
        link_serial(self.ds, doc_type, doc_id, line_id, serial_id, direction)

    def _links(self, doc_type: str, line_id: Any) -> List[Dict[str, Any]]:
        return tenant_scoped_query(self.ds, 
            'SELECT * FROM %s WHERE doc_type = ? AND line_id = ? ORDER BY id'
            % _link_table(), [doc_type, line_id])

    def _find_inv_tx(self, event_key: str, line_id: Any) -> Optional[Any]:
        rows = tenant_scoped_query(self.ds, 
            'SELECT id FROM %s WHERE source_event_key = ? AND source_line_id = ?'
            % _inv_tx_table(), [event_key, line_id])
        return rows[0]['id'] if rows else None

    def _resolve_batch_id(self, org_id: Any, item_id: Any,
                          lot_no: Any) -> Optional[Any]:
        if _blank(org_id) or _blank(item_id) or _blank(lot_no):
            return None
        rows = tenant_scoped_query(self.ds, 
            'SELECT id FROM batches WHERE item_id = ? AND org_id = ? '
            'AND batch_no = ?', [item_id, org_id, str(lot_no).strip()])
        return rows[0]['id'] if rows else None

    def _shipment_org_id(self, header: Dict[str, Any]) -> Optional[Any]:
        location_id = header.get('ship_from_location_id')
        if not _blank(location_id):
            rows = tenant_scoped_query(self.ds, 
                'SELECT org_id FROM %s WHERE id = ?' % _location_table(),
                [location_id])
            if rows:
                return rows[0].get('org_id')
        return header.get('org_id')

    def _insert_txn(self, serial_id: Any, txn_type: str, txn_date: Any,
                    **fields: Any) -> int:
        if txn_type not in TXN_TYPES:
            raise SerialNumberError('未知事件类型：%s' % txn_type,
                                    field_name='txn_type',
                                    rule='SERIAL_TXN_TYPE_INVALID')
        columns = ['serial_id', 'txn_type', 'txn_date']
        values = [serial_id, txn_type, txn_date]
        for key in ('inventory_transaction_id', 'org_from_id', 'org_to_id',
                    'location_from_id', 'location_to_id', 'batch_from_id',
                    'batch_to_id', 'usage_from', 'usage_to', 'quality_from',
                    'quality_to', 'doc_type', 'doc_id', 'line_id', 'remark'):
            columns.append(key)
            values.append(fields.get(key))
        columns.append('created_at')
        values.append(now_str())
        try:
            cursor = tenant_scoped_execute(self.ds, 
                'INSERT INTO %s (%s) VALUES (%s)' % (
                    _serial_tx_table(), ', '.join(columns),
                    ', '.join(['?'] * len(columns))), values)
            return cursor.lastrowid
        except sqlite3.IntegrityError:
            existing = self._find_txn_id(serial_id, txn_type, fields)
            if existing is not None:
                return existing
            raise

    def _find_txn_id(self, serial_id: Any, txn_type: str,
                     fields: Dict[str, Any]) -> Optional[int]:
        """按 (serial_id, txn_type, doc_type, doc_id, line_id) 反查既有事件。"""
        if fields.get('doc_id') is None or fields.get('line_id') is None:
            return None
        doc_type = fields.get('doc_type')
        rows = tenant_scoped_query(self.ds, 
            'SELECT id FROM %s WHERE serial_id = ? AND txn_type = ? '
            'AND ((doc_type = ?) OR (doc_type IS NULL AND ? IS NULL)) '
            'AND doc_id = ? AND line_id = ?'
            % _serial_tx_table(),
            [serial_id, txn_type, doc_type, doc_type,
             fields.get('doc_id'), fields.get('line_id')])
        return rows[0].get('id') if rows else None

    def _serial_ref(self, ref: Any) -> str:
        if isinstance(ref, dict):
            return normalize_serial_no(ref.get('serial_no') or ref.get('id'))
        return normalize_serial_no(ref)

    def _assert_org(self, serial: Dict[str, Any], org_id: Any) -> None:
        if not _blank(org_id) and serial.get('org_id') != org_id:
            raise SerialNumberError(
                '序列号 %s 不属于当前库存组织' % serial.get('serial_no'),
                field_name='serial_no', rule='SERIAL_ORG_MISMATCH')

    def _assert_source_type(self, source_type: str) -> None:
        if source_type not in SOURCE_TYPES:
            raise SerialNumberError('未知来源类型：%s' % source_type,
                                    field_name='source_type',
                                    rule='SERIAL_SOURCE_TYPE_INVALID')

    def _assert_quality_status(self, quality_status: str) -> None:
        if quality_status not in QUALITY_STATUSES:
            raise SerialNumberError('未知质量状态：%s' % quality_status,
                                    field_name='quality_status',
                                    rule='SERIAL_QUALITY_STATUS_INVALID')
