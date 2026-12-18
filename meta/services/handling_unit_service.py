# -*- coding: utf-8 -*-
"""包装容器服务（HU / LPN）—— P6a-2。

依据: docs/specs/p6-serial-number-model/spec.md §11
口径:
  · HU 是库存之上的物流层；inventory_balances 不增加 hu_id，余额仍按
    (item, org, location, batch) 记（§11.1 / §11.13.1）。
  · 单父 + 冗余根（parent_hu_id / root_hu_id），禁止 DAG（H2）。
  · open → sealed → shipped，加 void；状态只由本服务流转（H4）。
  · 组织内唯一 (org_id, hu_no)；跨组织靠复制结构，不改 org_id（H1）。
  · 不生成 SSCC，仅校验 18 位纯数字的 GS1 校验位（H6）。
  · 不自动汇总重量体积（H7）；允许混物料混批次（H9）。
  · content_type='hu' 行只表达嵌套且 qty=0；数量汇总只取 material 行（§11.13）。
  · 服务不 commit；由调用方 framework.transaction() 包裹。
"""

import logging
from typing import Any, Dict, List, Optional

from meta.core.coercion import is_blank, now_str, as_float
from meta.core.document_status import (
    DOC_TYPE_RECEIPT as DOC_RECEIPT,
    DOC_TYPE_SHIPMENT as DOC_SHIPMENT,
    DOC_TYPE_TRANSFER_ORDER as DOC_TRANSFER,
)
from meta.core.hook_registry import get_hook
from meta.core.repository_support import require_row
from meta.core.transition_service import TransitionConflict, TransitionService
from meta.services.hu_event_service import HuEventService
from meta.core.exception_queue import HuExceptionService
from meta.core.guard_support import is_blank as _blank
from meta.core.metadata_resolver import MetadataResolver
from meta.core.tenant_sql_guard import (
    tenant_scoped_execute, tenant_scoped_query,
)

logger = logging.getLogger(__name__)


def _hardening_enabled() -> bool:
    """HU 单一事实源加固开关（默认关，关闭时保留旧行为）。"""
    from meta.core.feature_flags import is_enabled
    return is_enabled('ENABLE_HU_SSOT_HARDENING')


def _alignment_enabled() -> bool:
    """批次-序列-容器一致性加固总开关（默认关，关闭时保持旧行为）。"""
    from meta.core.feature_flags import is_enabled
    return is_enabled('ENABLE_BATCH_SERIAL_HU_ALIGNMENT')


#: 抛错码 → (队列码, 阶段, 参数)；唯一注册表（spec §13.3.2）。
#: 队列码为 None 的码只能抛错，无 warn 语义。
ALIGNMENT_CODES = {
    'HU_BATCH_ORG_MISMATCH': (None, 'pack', 'hu.pack.batch_missing_mode'),
    'HU_BATCH_ITEM_MISMATCH': (None, 'pack', 'hu.pack.batch_missing_mode'),
    'HU_SERIAL_BATCH_MISMATCH': (None, 'pack', None),
    'SERIAL_BATCH_UNRESOLVED': ('SERIAL_BATCH_UNRESOLVED', 'pack', None),
    'HU_BATCH_NOT_FOUND': ('BATCH_UNRESOLVED', 'pack',
                           'hu.pack.batch_missing_mode'),
    'HU_MIXED_BATCH_FORBIDDEN': ('MIXED_BATCH', 'pack',
                                 'hu.pack.mixed_batch_mode'),
    'HU_PACK_CONTENT_INCOMPLETE': ('CONTENT_INCOMPLETE', 'pack',
                                   'hu.pack.under_pack_mode'),
    'HU_PACK_QTY_EXCEEDED': (None, 'pack', None),
    'HU_SHIP_CONTENT_MISMATCH': ('SHIP_CONTENT_MISMATCH', 'ship',
                                 'hu.ship.content_match_mode'),
    'HU_SHIP_BATCH_MISMATCH': ('SHIP_CONTENT_MISMATCH', 'ship',
                               'hu.ship.content_match_mode'),
    'HU_SHIP_QTY_MISMATCH': ('SHIP_CONTENT_MISMATCH', 'ship',
                             'hu.ship.content_match_mode'),
    'HU_BATCH_QUALITY_BLOCKED': ('BATCH_QUALITY_BLOCKED', 'seal',
                                 'hu.batch.quality_mode'),
    'HU_BATCH_EXPIRED': ('BATCH_EXPIRED', 'ship', 'hu.batch.expiry_mode'),
    'HU_BATCH_TERMINAL': ('BATCH_TERMINAL', 'seal', 'hu.batch.status_mode'),
    'HU_SERIAL_QUALITY_BLOCKED': ('SERIAL_QUALITY_BLOCKED', 'seal',
                                  'hu.serial.quality_mode'),
    'HU_UOM_CONVERSION_MISSING': (None, 'ship', None),
    # FR-005（Phase B）：装箱预占一致性
    'HU_RESERVATION_INSUFFICIENT': ('RESERVATION_INSUFFICIENT', 'pack',
                                    'hu.pack.reservation_mode'),
    'RESERVATION_MISSING': ('RESERVATION_MISSING', 'pack',
                            'hu.pack.reservation_mode'),
    # FR-006（Phase B）：余额-容器巡检
    'HU_BALANCE_DRIFT': ('BALANCE_HU_DRIFT', 'patrol', None),
    # FR-010（Phase B）：at_ship 模式下序列未补齐
    'HU_SERIAL_PENDING': (None, 'ship', None),
}


def _hu_table() -> str:
    return MetadataResolver.table_name('handling_unit')


ITEM_TABLE = 'handling_unit_items'
def _tx_table() -> str:
    return MetadataResolver.table_name('hu_transaction')


def _serial_table() -> str:
    return MetadataResolver.table_name('serial_number')


def _serial_tx_table() -> str:
    return MetadataResolver.table_name('serial_transaction')


def _link_table() -> str:
    return MetadataResolver.table_name('document_serial_link')


def _org_table() -> str:
    return MetadataResolver.table_name('org')


def _location_table() -> str:
    return MetadataResolver.table_name('location')


def _batch_table() -> str:
    return MetadataResolver.table_name('batch')


def _balance_table() -> str:
    return MetadataResolver.table_name('inventory_balance')


def _reservation_table() -> str:
    return MetadataResolver.table_name('inventory_reservation')


def _receipt_table() -> str:
    return MetadataResolver.table_name('receipt')


def _receipt_line_table() -> str:
    return MetadataResolver.table_name('receipt_line')


def _shipment_table() -> str:
    return MetadataResolver.table_name('shipment')


def _shipment_line_table() -> str:
    return MetadataResolver.table_name('shipment_line')


def _transfer_table() -> str:
    return MetadataResolver.table_name('transfer_order')


def _transfer_line_table() -> str:
    return MetadataResolver.table_name('transfer_order_line')


STATUS_PLANNED = 'planned'
STATUS_OPEN = 'open'
STATUS_SEALED = 'sealed'
STATUS_IN_TRANSIT = 'in_transit'
STATUS_SHIPPED = 'shipped'
STATUS_VOID = 'void'
HU_STATUSES = (STATUS_PLANNED, STATUS_OPEN, STATUS_SEALED, STATUS_IN_TRANSIT,
               STATUS_SHIPPED, STATUS_VOID)
HU_TYPES = ('pallet', 'carton', 'bin', 'container', 'other')

CONTENT_MATERIAL = 'material'
CONTENT_PACKAGING = 'packaging'
CONTENT_HU = 'hu'
CONTENT_TYPES = (CONTENT_MATERIAL, CONTENT_PACKAGING, CONTENT_HU)

TXN_CREATE = 'create'
TXN_PACK = 'pack'
TXN_UNPACK = 'unpack'
TXN_MOVE = 'move'
TXN_CONSOLIDATE = 'consolidate'
TXN_SPLIT = 'split'
TXN_SEAL = 'seal'
TXN_UNSEAL = 'unseal'
TXN_SHIP = 'ship'
TXN_REVERSE = 'reverse'
TXN_REUSE = 'reuse'
TXN_VOID = 'void'
TXN_TYPES = (TXN_CREATE, TXN_PACK, TXN_UNPACK, TXN_MOVE, TXN_CONSOLIDATE,
             TXN_SPLIT, TXN_SEAL, TXN_UNSEAL, TXN_SHIP, TXN_REVERSE,
             TXN_REUSE, TXN_VOID)

#: 需要校验单据行预留的单据类型（出库侧；收货侧无预留来源，FR-005）。
PACK_RESERVATION_DOC_TYPES = (DOC_SHIPMENT, DOC_TRANSFER)

#: v216 单据↔容器关系桥表（§11.15 D17）
DOC_HU_LINK_TABLE = 'document_hu_links'
LINK_TYPE_PLANNED = 'planned'
LINK_TYPE_PACKED = 'packed'
LINK_TYPE_SHIPPED = 'shipped'
LINK_TYPES = (LINK_TYPE_PLANNED, LINK_TYPE_PACKED, LINK_TYPE_SHIPPED)
LINK_RANK = {LINK_TYPE_PLANNED: 0, LINK_TYPE_PACKED: 1, LINK_TYPE_SHIPPED: 2}
DIRECTION_IN = 'in'
DIRECTION_OUT = 'out'


def document_links_ready(ds: Any) -> bool:
    """v216 前置：document_hu_links 存在才启用关系写入（旧库保持旧行为）。"""
    try:
        rows = ds.query(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?",
            [DOC_HU_LINK_TABLE])
        return bool(rows)
    except Exception:
        return False


def hu_schema_ready(ds: Any) -> bool:
    """P6a-2 前置：三张 HU 表齐全才启用装箱 / 整箱发运钩子。"""
    try:
        rows = ds.query(
            'SELECT name FROM sqlite_master WHERE type = ? AND name IN (?, ?, ?)',
            ['table', _hu_table(), ITEM_TABLE, _tx_table()])
        return len({row.get('name') for row in rows}) >= 3
    except Exception:
        return False


class HandlingUnitError(Exception):
    """包装容器业务校验错误。"""

    def __init__(self, message: str, field_name: str = '', rule: str = ''):
        super().__init__(message)
        self.field_name = field_name
        self.rule = rule


def _as_float(value: Any) -> float:
    return as_float(value, default=0.0)


#: 收货装箱可跳过（记 skipped_lines）的批次绑定错误（FR-001）。
SKIPPABLE_BINDING_RULES = (
    'HU_BATCH_NOT_FOUND', 'HU_BATCH_ORG_MISMATCH',
    'HU_BATCH_ITEM_MISMATCH', 'HU_SERIAL_BATCH_MISMATCH')

#: 批次终态：封箱/发运时只告警不拦截（FR-004 第三行）。
BATCH_TERMINAL_STATUSES = ('closed',)


def _contents_qty(contents: List[Dict[str, Any]]) -> float:
    """内容行实装量：序列行按 1 计，其余读 qty。"""
    total = 0.0
    for item in contents or []:
        if not _blank(item.get('serial_id')):
            total += 1.0
        else:
            total += _as_float(item.get('qty'))
    return total


def _sscc_valid(hu_no: str) -> bool:
    """18 位纯数字时校验 GS1 mod-10 校验位；其他格式放行（H6）。"""
    if len(hu_no) != 18 or not hu_no.isdigit():
        return True
    body, check = hu_no[:17], int(hu_no[17])
    total = 0
    for index, char in enumerate(reversed(body)):
        total += int(char) * (3 if index % 2 == 0 else 1)
    return (10 - total % 10) % 10 == check


class HandlingUnitService:
    """容器主档 / 内容投影 / 事件账的唯一写入口。"""

    def __init__(self, data_source=None):
        self._ds = data_source

    @property
    def ds(self):
        if self._ds is None:
            from meta.core.datasource import get_data_source
            from meta.core.db_path import get_meta_db_path
            self._ds = get_data_source('sqlite', database=get_meta_db_path())
        return self._ds

    # ------------------------------------------------------------------
    # 基础读取
    # ------------------------------------------------------------------
    def _require_row(self, table: str, row_id: Any, label: str,
                     rule: str) -> Dict[str, Any]:
        return require_row(self.ds, table, row_id, error=HandlingUnitError,
                           field='id', rule=rule,
                           not_found='%s不存在：%s' % (label, row_id))

    def _get_hu(self, hu_id: Any) -> Dict[str, Any]:
        return self._require_row(_hu_table(), hu_id, '包装容器', 'HU_NOT_FOUND')

    def _find_hu(self, hu_no: Any, org_id: Any = None) -> Optional[Dict[str, Any]]:
        sql = 'SELECT * FROM %s WHERE hu_no = ?' % _hu_table()
        params: List[Any] = [str(hu_no or '').strip()]
        if not _blank(org_id):
            sql += ' AND org_id = ?'
            params.append(org_id)
        rows = tenant_scoped_query(self.ds, sql + ' ORDER BY id', params)
        return rows[0] if rows else None

    def _resolve_hu(self, ref: Any, org_id: Any = None) -> Dict[str, Any]:
        """按 id 或容器号解析；容器号需配合 org_id。"""
        if isinstance(ref, int):
            return self._get_hu(ref)
        hu = self._find_hu(ref, org_id)
        if hu is None:
            raise HandlingUnitError('包装容器不存在：%s' % ref,
                                    field_name='hu_no', rule='HU_NOT_FOUND')
        return hu

    def _column_exists(self, table: str, column: str) -> bool:
        """表列是否存在（旧库未补 container_type_id 时降级，避免硬编码列）。"""
        try:
            rows = self.ds.query('PRAGMA table_info(%s)' % table)
        except Exception:  # noqa: BLE001
            return False
        return any(row.get('name') == column for row in rows)

    def _contents(self, hu_id: Any) -> List[Dict[str, Any]]:
        return tenant_scoped_query(self.ds, 
            'SELECT * FROM %s WHERE hu_id = ? ORDER BY id' % ITEM_TABLE, [hu_id])

    def _children(self, hu_id: Any) -> List[Dict[str, Any]]:
        return tenant_scoped_query(self.ds, 
            'SELECT * FROM %s WHERE hu_id = ? AND content_type = ? '
            'AND child_hu_id IS NOT NULL ORDER BY id' % ITEM_TABLE,
            [hu_id, CONTENT_HU])

    def _ancestors(self, hu_id: Any) -> List[int]:
        """自身 + 向上父链（防环时最多走 100 层）。"""
        chain: List[int] = []
        current = hu_id
        for _ in range(100):
            if current is None or int(current) in chain:
                break
            chain.append(int(current))
            rows = tenant_scoped_query(self.ds, 
                'SELECT parent_hu_id FROM %s WHERE id = ?' % _hu_table(), [current])
            current = rows[0].get('parent_hu_id') if rows else None
        return chain

    def _descendant_ids(self, hu_id: Any) -> List[int]:
        """含自身的子树 id（BFS）。"""
        result = [int(hu_id)]
        queue = [int(hu_id)]
        while queue:
            current = queue.pop(0)
            for row in self._children(current):
                child_id = int(row['child_hu_id'])
                if child_id in result:
                    continue
                result.append(child_id)
                queue.append(child_id)
        return result

    def _location_org(self, location_id: Any) -> Any:
        if _blank(location_id):
            return None
        try:
            rows = tenant_scoped_query(self.ds, 
                'SELECT org_id FROM %s WHERE id = ?' % _location_table(),
                [location_id])
        except Exception:
            return None
        return rows[0].get('org_id') if rows else None

    def _assert_org_location(self, org_id: Any, location_id: Any) -> None:
        if _blank(location_id):
            return
        org_of_location = self._location_org(location_id)
        if org_of_location is not None and int(org_of_location) != int(org_id):
            raise HandlingUnitError('库位不属于该库存组织',
                                    field_name='location_id',
                                    rule='HU_ORG_MISMATCH')

    def _raise_wms_error(self, exc: Exception,
                         fallback: str = 'WMS_MASTERDATA_INVALID') -> None:
        code = str(getattr(exc, 'code', '') or fallback)
        if not getattr(exc, 'code', None):
            raise exc
        raise HandlingUnitError(str(getattr(exc, 'message', None) or exc),
                                field_name='location_id', rule=code) from exc

    def _assert_wms_location_allowed(self, location_id: Any, org_id: Any,
                                     container_type_id: Any = None) -> None:
        """MD-F4/F5：容器允许组 + 库位混组织（元数据驱动，表缺失时 no-op）。"""
        from meta.services.location_masterdata_service import (
            assert_location_org_allowed, validate_container_type_allowed,
        )
        try:
            validate_container_type_allowed(
                self.ds, location_id, container_type_id)
            assert_location_org_allowed(self.ds, location_id, org_id)
        except Exception as exc:
            self._raise_wms_error(exc)

    # ------------------------------------------------------------------
    # 事件账
    # ------------------------------------------------------------------
    def _event_service(self):
        """事件账唯一写入口 HuEventService（幂等 append_event）。"""
        svc = getattr(self, '_hu_event_service', None)
        if svc is None:
            svc = HuEventService(self.ds)
            self._hu_event_service = svc
        return svc

    # ------------------------------------------------------------------
    # 批次-序列-容器一致性（spec batch-serial-hu-alignment）
    # ------------------------------------------------------------------
    def _param(self, code: str, default: Any, org_id: Any = None) -> Any:
        """读控制参数；缺失 / 未登记时回退调用方给出的字面默认值。

        hu.pack.* 等码尚未登记在 asset_rule_params，不能走 typed_default
        （未登记码会抛 KeyError），默认值由调用方按 spec §6 传入。
        """
        from meta.core.parameter_reader import read_parameter
        return read_parameter(self.ds, code, default, org_id=org_id)

    def _enqueue_once(self, code: str, hu_id: Any = None,
                      org_id: Any = None,
                      payload: Optional[Dict[str, Any]] = None,
                      error_message: Optional[str] = None) -> Optional[int]:
        """按 ALIGNMENT_CODES 把「已放行但有问题」的事实写入异常队列。"""
        queue_code, stage, _param_code = ALIGNMENT_CODES.get(
            code, (None, None, None))
        if not queue_code:
            return None
        body = dict(payload or {})
        body.setdefault('raise_code', code)
        try:
            return HuExceptionService(self.ds).enqueue(
                stage or 'pack', queue_code,
                error_message=error_message, org_id=org_id, hu_id=hu_id,
                payload=body)
        except Exception:  # noqa: BLE001 - 入队失败不阻断主流程
            logger.warning('[hu] alignment enqueue failed code=%s', code,
                           exc_info=True)
            return None

    def count_exceptions(self, error_code: Optional[str] = None,
                         status: str = 'pending') -> int:
        """异常队列只读计数（FR-009.3）。"""
        return HuExceptionService(self.ds).count(error_code=error_code,
                                                 status=status)

    def check_hu_balance_consistency(
            self, org_id: Any,
            location_id: Any = None) -> Dict[str, Any]:
        """只读巡检：顶层 sealed 容器内容 vs 库存余额（FR-006 / Phase B）。

        · 仅取 `parent_hu_id IS NULL AND status='sealed'` 的顶层容器，递归汇总
          叶子 material 行，按 (item, batch, 顶层容器 location) 与
          `inventory_balances.qty_on_hand` 比对；
        · 仅当箱内数量 > 账面数量时记为差异（HU 不得超过账面；账面多出的
          散货不属容器，不报）；
        · 不修复数据、不改变 move 的「物理位移、不进库存事务」语义；
        · 差异汇总写入 hu_exceptions(BALANCE_HU_DRIFT)，重复运行幂等。
        """
        result: Dict[str, Any] = {'org_id': org_id, 'location_id': location_id,
                                  'checked': 0, 'drifts': []}
        if not hu_schema_ready(self.ds):
            return result
        sql = ('SELECT id, hu_no, location_id FROM %s WHERE org_id = ? '
               "AND parent_hu_id IS NULL AND status = ?" % _hu_table())
        params: List[Any] = [org_id, STATUS_SEALED]
        if not _blank(location_id):
            sql += ' AND location_id = ?'
            params.append(location_id)
        tops = tenant_scoped_query(self.ds, sql, params)
        result['checked'] = len(tops)
        hu_totals: Dict[Any, float] = {}
        for top in tops:
            loc = top.get('location_id')
            for row in self._subtree_material(top['id']):
                key = (row.get('item_id'), row.get('batch_id') or 0, loc)
                hu_totals[key] = hu_totals.get(key, 0.0) + _as_float(
                    row.get('qty'))
        if not hu_totals:
            return result
        try:
            rows = tenant_scoped_query(self.ds, 
                'SELECT item_id, batch_id, location_id, '
                'SUM(qty_on_hand) AS qty FROM %s WHERE org_id = ? '
                'GROUP BY item_id, batch_id, location_id' % _balance_table(),
                [org_id])
        except Exception:  # noqa: BLE001 - 旧库无余额表时按无差异处理
            rows = []
        balances = {(row.get('item_id'), row.get('batch_id') or 0,
                     row.get('location_id')): _as_float(row.get('qty'))
                    for row in rows}
        drifts: List[Dict[str, Any]] = []
        for key in sorted(hu_totals, key=lambda item: tuple(
                str(part) for part in item)):
            hu_qty = hu_totals[key]
            balance_qty = balances.get(key, 0.0)
            if hu_qty - balance_qty <= 1e-9:
                continue
            drifts.append({
                'item_id': key[0], 'batch_id': key[1],
                'location_id': key[2], 'hu_qty': round(hu_qty, 4),
                'balance_qty': round(balance_qty, 4),
                'diff': round(hu_qty - balance_qty, 4)})
        result['drifts'] = drifts
        if drifts:
            self._enqueue_once(
                'HU_BALANCE_DRIFT', org_id=org_id,
                payload={'org_id': org_id, 'location_id': location_id,
                         'drifts': drifts},
                error_message='容器内容超出库存余额 %d 项' % len(drifts))
        return result

    def _validate_batch_binding(self, hu: Dict[str, Any],
                                line: Dict[str, Any],
                                serial: Optional[Dict[str, Any]] = None) -> Any:
        """校验内容行批次与序列批次归属（INV-1 / INV-2），返回生效批次。"""
        batch_id = line.get('batch_id')
        serial_batch_id = (serial or {}).get('batch_id')
        if not _blank(serial_batch_id) and not _blank(batch_id) \
                and int(serial_batch_id) != int(batch_id):
            raise HandlingUnitError('内容行批次与序列号批次不一致',
                                    field_name='batch_id',
                                    rule='HU_SERIAL_BATCH_MISMATCH')
        if serial is not None and _blank(serial_batch_id) \
                and not _blank(batch_id):
            # Phase A 不回写序列主档：批次 owner 仍是 serial_numbers.batch_id。
            self._enqueue_once('SERIAL_BATCH_UNRESOLVED', hu_id=hu['id'],
                               org_id=hu.get('org_id'),
                               payload={'serial_id': serial.get('id'),
                                        'line_batch_id': batch_id})
        effective = serial_batch_id or batch_id
        if not _blank(effective):
            batch = self._require_row(_batch_table(), effective, '批次',
                                      'HU_BATCH_NOT_FOUND')
            if int(batch['org_id']) != int(hu['org_id']):
                raise HandlingUnitError('批次与容器不属于同一组织',
                                        field_name='batch_id',
                                        rule='HU_BATCH_ORG_MISMATCH')
            item_id = (serial or {}).get('item_id') or line.get('item_id')
            if not _blank(item_id) and int(batch['item_id']) != int(item_id):
                raise HandlingUnitError('批次不属于该物料',
                                        field_name='batch_id',
                                        rule='HU_BATCH_ITEM_MISMATCH')
        return effective

    def _check_mixed_batch(self, hu: Dict[str, Any],
                           lines: List[Dict[str, Any]]) -> None:
        """混批预检（只读）：同一物料在箱内出现多个批次时按参数处理。"""
        org_id = hu.get('org_id')
        mode = str(self._param('hu.pack.mixed_batch_mode', 'allow',
                               org_id=org_id) or 'allow').strip().lower()
        if mode == 'allow':
            return
        existing = tenant_scoped_query(self.ds, 
            'SELECT item_id, batch_id FROM %s WHERE hu_id = ? '
            'AND content_type = ? AND batch_id IS NOT NULL' % ITEM_TABLE,
            [hu['id'], CONTENT_MATERIAL])
        combos = {(row.get('item_id'), row.get('batch_id')) for row in existing}
        for raw in lines or []:
            line = dict(raw or {})
            content_type = str(line.get('content_type') or '').strip()
            if not content_type:
                content_type = (CONTENT_HU
                                if not _blank(line.get('child_hu_id'))
                                else CONTENT_MATERIAL)
            if content_type != CONTENT_MATERIAL:
                continue
            if _blank(line.get('item_id')) or _blank(line.get('batch_id')):
                continue
            combos.add((line.get('item_id'), line.get('batch_id')))
        by_item: Dict[Any, set] = {}
        for item_id, batch_id in combos:
            by_item.setdefault(item_id, set()).add(batch_id)
        mixed = {k: v for k, v in by_item.items() if len(v) > 1}
        if not mixed:
            return
        if mode == 'block':
            raise HandlingUnitError('同一容器内同一物料出现多个批次',
                                    field_name='batch_id',
                                    rule='HU_MIXED_BATCH_FORBIDDEN')
        self._enqueue_once('HU_MIXED_BATCH_FORBIDDEN', hu_id=hu['id'],
                           org_id=org_id,
                           payload={'items': {str(k): sorted(
                               str(b) for b in v)
                               for k, v in mixed.items()}})

    # ------------------------------------------------------------------
    # 装箱预留一致性（FR-005 / Phase B）
    # ------------------------------------------------------------------
    @staticmethod
    def _is_true(value: Any) -> bool:
        return str(value or '').strip().lower() in (
            '1', 'true', 'yes', 'on', 'y')

    def _pack_material_need(self, hu: Dict[str, Any],
                            lines: List[Dict[str, Any]]) -> Dict[Any, float]:
        """本次装箱的物料需求量，按 (item_id, batch_id) 聚合（FR-005）。"""
        need: Dict[Any, float] = {}
        for raw in lines or []:
            line = dict(raw or {})
            content_type = str(line.get('content_type') or '').strip()
            if not content_type:
                content_type = (CONTENT_HU if not _blank(line.get('child_hu_id'))
                                else CONTENT_MATERIAL)
            if content_type != CONTENT_MATERIAL:
                continue
            item_id = line.get('item_id')
            batch_id = line.get('batch_id')
            qty = _as_float(line.get('qty'))
            if not _blank(line.get('serial_id')):
                rows = tenant_scoped_query(self.ds, 
                    'SELECT item_id, batch_id FROM %s WHERE id = ?'
                    % _serial_table(), [line.get('serial_id')])
                if rows:
                    item_id = item_id or rows[0].get('item_id')
                    batch_id = batch_id or rows[0].get('batch_id')
                qty = 1.0
            if qty <= 0:
                qty = 1.0
            if _blank(item_id):
                continue
            key = (int(item_id),
                   int(batch_id) if not _blank(batch_id) else 0)
            need[key] = need.get(key, 0.0) + qty
        return need

    def _existing_packed_qty(self, doc_type: Any, doc_id: Any,
                             line_id: Any) -> float:
        """该单据行已装箱数量（document_hu_links.qty；旧库无桥表返回 0）。"""
        if not document_links_ready(self.ds):
            return 0.0
        direction = (DIRECTION_OUT
                     if doc_type in (DOC_SHIPMENT, DOC_TRANSFER)
                     else DIRECTION_IN)
        rows = tenant_scoped_query(self.ds, 
            'SELECT qty FROM %s WHERE doc_type = ? AND doc_id = ? '
            'AND COALESCE(line_id, 0) = ? AND direction = ?'
            % DOC_HU_LINK_TABLE,
            [doc_type, doc_id, line_id or 0, direction])
        if any(row.get('qty') is None for row in rows):
            return 0.0
        return sum(_as_float(row.get('qty')) for row in rows)

    def _validate_pack_reservation(self, hu: Dict[str, Any],
                                   need: Dict[Any, float],
                                   doc: Dict[str, Any]) -> List[Dict[str, Any]]:
        """装箱前校验单据行有效预留（FR-005，只读）；返回可核销预留行。

        · 仅出库单据（发运 / 调拨）且携带 doc_type/doc_id/line_id 时启用；
        · 无预留按 hu.pack.reservation_mode（默认 warn）处理；不足同码；
        · 已装量 + 本次装箱量 > 有效预留即视为不足。
        """
        doc = dict(doc or {})
        doc_type = doc.get('doc_type')
        doc_id = doc.get('doc_id')
        line_id = doc.get('line_id')
        if doc_type not in PACK_RESERVATION_DOC_TYPES \
                or _blank(doc_id) or _blank(line_id) or not need:
            return []
        org_id = hu.get('org_id')
        mode = str(self._param('hu.pack.reservation_mode', 'warn',
                               org_id=org_id) or 'warn').strip().lower()
        if mode == 'off':
            return []
        packed = self._existing_packed_qty(doc_type, doc_id, line_id)
        matched: List[Dict[str, Any]] = []
        for (item_id, batch_id), qty in need.items():
            required = packed + qty
            rows = tenant_scoped_query(self.ds, 
                'SELECT id, qty_reserved, qty_fulfilled FROM %s '
                'WHERE org_id = ? AND item_id = ? AND status IN (?, ?) '
                'AND (valid_to IS NULL OR valid_to >= ?) '
                'AND (batch_id IS NULL OR batch_id = ?) '
                'AND (location_id IS NULL OR location_id = ?) '
                'AND source_doc_type = ? AND source_doc_id = ? '
                'AND (source_line_id = ? OR source_line_id IS NULL) '
                'ORDER BY id' % _reservation_table(),
                [org_id, item_id, 'open', 'partially_fulfilled', now_str(),
                 batch_id, hu.get('location_id'), doc_type, doc_id, line_id])
            payload = {'line_id': line_id, 'item_id': item_id,
                       'batch_id': batch_id, 'required': required}
            if not rows:
                self._reservation_gate('RESERVATION_MISSING', mode, hu,
                                       payload)
                continue
            available = sum(
                _as_float(row.get('qty_reserved'))
                - _as_float(row.get('qty_fulfilled')) for row in rows)
            payload['available'] = available
            if available + 1e-9 < required:
                self._reservation_gate('HU_RESERVATION_INSUFFICIENT', mode,
                                       hu, payload)
                continue
            matched.extend(rows)
        return matched

    def _reservation_gate(self, code: str, mode: str, hu: Dict[str, Any],
                          payload: Dict[str, Any]) -> None:
        """预留不足 / 缺失：block 抛错；其余按 warn 入队（FR-005）。"""
        if mode == 'block':
            raise HandlingUnitError('装箱数量超出单据行有效预留',
                                    field_name='qty', rule=code)
        self._enqueue_once(code, hu_id=hu['id'], org_id=hu.get('org_id'),
                           payload=payload,
                           error_message='装箱预留校验未通过：%s' % code)

    def _consume_pack_reservations(self, hu: Dict[str, Any],
                                   rows: List[Dict[str, Any]],
                                   need: Dict[Any, float]) -> None:
        """hu.pack.reservation_consume=true 时按行核销预留（FR-005）。"""
        if not rows:
            return
        consume = self._param('hu.pack.reservation_consume', 'false',
                              org_id=hu.get('org_id'))
        if not self._is_true(consume):
            return
        total = sum(need.values())
        if total <= 1e-9:
            return
        service = get_hook('inventory.reservation')(self.ds)
        remaining = total
        for row in rows:
            if remaining <= 1e-9:
                break
            available = (_as_float(row.get('qty_reserved'))
                         - _as_float(row.get('qty_fulfilled')))
            if available <= 1e-9:
                continue
            take = min(available, remaining)
            try:
                service.fulfill_reservation(int(row['id']), take)
            except Exception:  # noqa: BLE001 - 核销失败不阻断已完成的装箱
                logger.warning('[hu] 装箱预留核销失败 id=%s', row.get('id'),
                               exc_info=True)
                return
            remaining -= take

    # ------------------------------------------------------------------
    # 发运内容匹配（FR-003 / T8）
    # ------------------------------------------------------------------
    def _ship_line_context(self, line: Dict[str, Any],
                           org_id: Any) -> Dict[str, Any]:
        """单据行 → 校验上下文；批次优先取行字段，其次按 lot_no 解析。"""
        batch_id = line.get('batch_id')
        if _blank(batch_id) and not _blank(line.get('lot_no')):
            rows = tenant_scoped_query(self.ds, 
                'SELECT id FROM %s WHERE item_id = ? AND org_id = ? '
                'AND batch_no = ?' % _batch_table(),
                [line.get('item_id'), org_id,
                 str(line.get('lot_no')).strip()])
            batch_id = rows[0]['id'] if rows else None
        return {'line_id': line.get('id'), 'item_id': line.get('item_id'),
                'batch_id': batch_id, 'qty': line.get('qty'),
                'uom_id': line.get('uom_id')}

    def _subtree_material(self, hu_id: Any) -> List[Dict[str, Any]]:
        """子树叶子 material 行按 (item_id, batch_id) 聚合（FR-003）。"""
        sql = (
            'WITH RECURSIVE tree(id) AS ('
            'SELECT ? UNION ALL '
            'SELECT i.child_hu_id FROM %s i JOIN tree t ON i.hu_id = t.id '
            "WHERE i.content_type = 'hu' AND i.child_hu_id IS NOT NULL) "
            'SELECT i.item_id, i.batch_id, SUM(i.qty) AS qty FROM %s i '
            'JOIN tree t ON i.hu_id = t.id '
            "WHERE i.content_type = 'material' "
            'GROUP BY i.item_id, i.batch_id'
            % (ITEM_TABLE, ITEM_TABLE))
        return tenant_scoped_query(self.ds, sql, [hu_id])

    def _rows_by_id(self, table: str,
                    ids: List[int]) -> Dict[int, Dict[str, Any]]:
        ids = sorted({int(row_id) for row_id in ids if not _blank(row_id)})
        if not ids:
            return {}
        placeholders = ','.join('?' * len(ids))
        rows = tenant_scoped_query(self.ds, 
            'SELECT * FROM %s WHERE id IN (%s)' % (table, placeholders), ids)
        return {int(row['id']): row for row in rows}

    def _ship_tolerance(self, line_qty: Any, org_id: Any) -> float:
        absolute = _as_float(self._param('hu.ship.qty_tolerance', 0,
                                         org_id=org_id))
        pct = _as_float(self._param('hu.ship.qty_tolerance_pct', 0,
                                    org_id=org_id))
        return max(absolute, _as_float(line_qty) * pct / 100.0)

    def _ship_mismatch(self, code: str, hu: Dict[str, Any],
                       context: Optional[Dict[str, Any]],
                       content: List[Dict[str, Any]], message: str) -> None:
        """内容不符：block 抛错；warn 入队 SHIP_CONTENT_MISMATCH 并继续。"""
        payload = {
            'hu_no': hu.get('hu_no'),
            'line': None if context is None else {
                key: context.get(key)
                for key in ('line_id', 'item_id', 'batch_id', 'qty')},
            'content': [{'item_id': row.get('item_id'),
                         'batch_id': row.get('batch_id'),
                         'qty': _as_float(row.get('qty'))} for row in content],
            'reason': message,
        }
        mode = str(self._param('hu.ship.content_match_mode', 'block',
                               org_id=hu.get('org_id')) or 'block')
        if mode.strip().lower() != 'warn':
            logger.warning('[hu] ship content gate blocked code=%s hu=%s',
                           code, hu.get('hu_no'))
            raise HandlingUnitError('%s（容器 %s）' % (message, hu.get('hu_no')),
                                    field_name='hu_no', rule=code)
        self._enqueue_once(code, hu_id=hu['id'], org_id=hu.get('org_id'),
                           payload=payload, error_message=message)

    def _validate_ship_content(
            self, hu: Dict[str, Any],
            contexts: Optional[List[Dict[str, Any]]]) -> None:
        """容器内容与交货行比对：item / batch / qty / 行外物料（FR-003）。"""
        if not _alignment_enabled():
            return
        lines = [ctx for ctx in (contexts or [])
                 if not _blank(ctx.get('item_id'))]
        if not lines:
            return
        content = self._subtree_material(hu['id'])
        groups: Dict[Any, Dict[Any, float]] = {}
        for row in content:
            item_groups = groups.setdefault(row.get('item_id'), {})
            batch_id = row.get('batch_id')
            item_groups[batch_id] = (item_groups.get(batch_id, 0.0)
                                     + _as_float(row.get('qty')))
        expected: Dict[Any, Dict[str, Any]] = {}
        for ctx in lines:
            batch_id = ctx.get('batch_id')
            key = (ctx.get('item_id'),
                   None if _blank(batch_id) else batch_id)
            slot = expected.setdefault(
                key, {'qty': 0.0, 'has_qty': False, 'context': ctx})
            if not _blank(ctx.get('qty')):
                slot['qty'] += _as_float(ctx.get('qty'))
                slot['has_qty'] = True
        covered: Dict[Any, set] = {}
        for (item_id, batch_id), slot in expected.items():
            ctx = slot['context']
            item_groups = groups.get(item_id) or {}
            if not item_groups:
                self._ship_mismatch('HU_SHIP_CONTENT_MISMATCH', hu, ctx,
                                    content, '物料 %s 不在容器内' % item_id)
                continue
            if batch_id is not None:
                if batch_id not in item_groups:
                    self._ship_mismatch(
                        'HU_SHIP_BATCH_MISMATCH', hu, ctx, content,
                        '批次 %s 与容器内容不符（物料 %s）'
                        % (batch_id, item_id))
                    continue
                packed_qty = item_groups[batch_id]
                covered.setdefault(item_id, set()).add(batch_id)
            else:
                packed_qty = sum(item_groups.values())
                covered[item_id] = set(item_groups)
                self._enqueue_once(
                    'HU_SHIP_BATCH_MISMATCH', hu_id=hu['id'],
                    org_id=hu.get('org_id'),
                    payload={'reason': 'BATCH_BASELINE_MISSING',
                             'line_id': ctx.get('line_id'),
                             'item_id': item_id})
            if not slot['has_qty']:
                continue
            tolerance = self._ship_tolerance(slot['qty'], hu.get('org_id'))
            if abs(packed_qty - slot['qty']) > tolerance:
                self._ship_mismatch(
                    'HU_SHIP_QTY_MISMATCH', hu, ctx, content,
                    '数量不符（行 %s / 箱 %s）' % (slot['qty'], packed_qty))
        uncovered = [
            (item_id, batch_id) for item_id, item_groups in groups.items()
            for batch_id, qty in item_groups.items()
            if batch_id not in covered.get(item_id, set())
            and _as_float(qty) > 0]
        if uncovered:
            self._ship_mismatch('HU_SHIP_CONTENT_MISMATCH', hu, None, content,
                                '容器存在行外物料批次：%s' % uncovered)

    # ------------------------------------------------------------------
    # 质量与效期门槛（FR-004 / T9）
    # ------------------------------------------------------------------
    def _quality_outcome(self, code: str, field_name: str,
                         payload: Dict[str, Any], org_id: Any, hu_id: Any,
                         bypass: bool, mode: Optional[str], default: str,
                         param: Optional[str], message: str) -> None:
        """block 抛错；warn 入队；replay 降级为静默放行。"""
        if bypass:
            logger.info('[hu] quality gate replay bypass code=%s', code)
            return
        if mode is None:
            mode = str(self._param(param, default, org_id=org_id)
                       or default)
        if mode.strip().lower() == 'block':
            logger.warning('[hu] quality gate blocked code=%s payload=%s',
                           code, payload)
            raise HandlingUnitError(message, field_name=field_name, rule=code)
        self._enqueue_once(code, hu_id=hu_id, org_id=org_id,
                           payload=payload, error_message=message)

    def _check_quality_gate(self, hu_ids: Any, stage: str,
                            replay: bool = False) -> None:
        """按阶段矩阵校验批次质量 / 效期 / 终态与序列质量（FR-004）。"""
        if not _alignment_enabled():
            return
        roots = (hu_ids if isinstance(hu_ids, (list, tuple, set))
                 else [hu_ids])
        root_ids = [int(hu_id) for hu_id in roots if not _blank(hu_id)]
        if not root_ids:
            return
        org_id = self._get_hu(root_ids[0]).get('org_id')
        material: List[Dict[str, Any]] = []
        serial_ids: List[int] = []
        for root_id in root_ids:
            material.extend(self._subtree_material(root_id))
            serial_ids.extend(self._leaf_serial_ids(root_id))
        batch_ids = [row.get('batch_id') for row in material
                     if not _blank(row.get('batch_id'))]
        batches = self._rows_by_id(_batch_table(), batch_ids)
        serials = self._rows_by_id(_serial_table(), serial_ids)
        bypass = replay and bool(self._param('hu.gate.replay_bypass', True,
                                             org_id=org_id))
        today = now_str()[:10]
        for batch_id in sorted(batches):
            batch = batches[batch_id]
            payload = {'stage': stage, 'batch_id': batch_id,
                       'batch_no': batch.get('batch_no')}
            quality = str(batch.get('quality_status') or '').strip().lower()
            if quality == 'blocked':
                self._quality_outcome(
                    'HU_BATCH_QUALITY_BLOCKED', 'batch_id', payload, org_id,
                    root_ids[0], bypass,
                    'warn' if stage == 'pack' else None, 'block',
                    'hu.batch.quality_mode',
                    '批次 %s 已冻结' % batch.get('batch_no'))
            expiry = str(batch.get('expiry_date') or '')[:10]
            if expiry and expiry < today:
                self._quality_outcome(
                    'HU_BATCH_EXPIRED', 'batch_id', dict(payload, expiry=expiry),
                    org_id, root_ids[0], bypass,
                    'block' if stage == 'ship' else None, 'warn',
                    'hu.batch.expiry_mode',
                    '批次 %s 已过期（%s）' % (batch.get('batch_no'), expiry))
            status = str(batch.get('status') or '').strip().lower()
            if status in BATCH_TERMINAL_STATUSES and stage != 'pack':
                self._quality_outcome(
                    'HU_BATCH_TERMINAL', 'batch_id',
                    dict(payload, status=status), org_id, root_ids[0],
                    bypass, 'warn', 'warn', 'hu.batch.status_mode',
                    '批次 %s 已关闭' % batch.get('batch_no'))
        for serial_id in sorted(serials):
            serial = serials[serial_id]
            quality = str(serial.get('quality_status') or '').strip().lower()
            if quality and quality != 'unrestricted':
                payload = {'stage': stage, 'serial_id': serial_id,
                           'serial_no': serial.get('serial_no'),
                           'quality_status': quality}
                self._quality_outcome(
                    'HU_SERIAL_QUALITY_BLOCKED', 'serial_id', payload, org_id,
                    root_ids[0], bypass,
                    'warn' if stage == 'pack' else None, 'block',
                    'hu.serial.quality_mode',
                    '序列号 %s 质量状态为 %s'
                    % (serial.get('serial_no'), quality))

    # ------------------------------------------------------------------
    # 建箱
    # ------------------------------------------------------------------
    def create_hu(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        data = dict(payload or {})
        hu_no = str(data.get('hu_no') or '').strip()
        if not hu_no:
            raise HandlingUnitError('容器号不能为空', field_name='hu_no',
                                    rule='HU_NO_REQUIRED')
        if len(hu_no) > 40:
            raise HandlingUnitError('容器号不能超过 40 个字符',
                                    field_name='hu_no', rule='HU_NO_TOO_LONG')
        if not _sscc_valid(hu_no):
            raise HandlingUnitError('SSCC 校验位不正确：%s' % hu_no,
                                    field_name='hu_no',
                                    rule='HU_SSCC_CHECKSUM_INVALID')
        org_id = data.get('org_id')
        if _blank(org_id):
            raise HandlingUnitError('库存组织不能为空', field_name='org_id',
                                    rule='HU_ORG_MISMATCH')
        self._require_row(_org_table(), org_id, '库存组织', 'HU_ORG_MISMATCH')
        hu_type = str(data.get('hu_type') or 'carton').strip().lower()
        if hu_type not in HU_TYPES:
            raise HandlingUnitError('容器类型不合法：%s' % hu_type,
                                    field_name='hu_type', rule='HU_TYPE_INVALID')
        if self._find_hu(hu_no, org_id):
            raise HandlingUnitError('同一组织内容器号已存在：%s' % hu_no,
                                    field_name='hu_no', rule='HU_NO_DUPLICATE')
        location_id = data.get('location_id')
        self._assert_org_location(org_id, location_id)
        # [WM 主数据 MD-F4/F5 2026-12-18] 容器允许组 + 混组织校验（元数据驱动）
        if not _blank(location_id):
            self._assert_wms_location_allowed(
                location_id, org_id, data.get('container_type_id'))

        parent_id = data.get('parent_hu_id')
        root_id = None
        if not _blank(parent_id):
            parent = self._get_hu(parent_id)
            if parent.get('status') != STATUS_OPEN:
                raise HandlingUnitError('上层容器必须为打开状态',
                                        field_name='parent_hu_id',
                                        rule='HU_PARENT_NOT_OPEN')
            if int(parent['org_id']) != int(org_id):
                raise HandlingUnitError('父子容器必须属于同一组织',
                                        field_name='parent_hu_id',
                                        rule='HU_PARENT_ORG_MISMATCH')
            root_id = parent.get('root_hu_id') or parent['id']

        now = now_str()
        columns = ['hu_no', 'hu_type', 'packaging_item_id', 'org_id',
                   'location_id', 'parent_hu_id', 'root_hu_id', 'status',
                   'is_reusable', 'cycle_no', 'gross_weight', 'tare_weight',
                   'net_weight', 'volume', 'uom_id', 'source_doc_type',
                   'source_doc_id', 'remark', 'created_at', 'updated_at']
        values = [hu_no, hu_type, data.get('packaging_item_id'), org_id,
                  location_id, parent_id, root_id, STATUS_OPEN,
                  1 if data.get('is_reusable') else 0,
                  int(data.get('cycle_no') or 1),
                  data.get('gross_weight'), data.get('tare_weight'),
                  data.get('net_weight'), data.get('volume'),
                  data.get('uom_id'), data.get('source_doc_type'),
                  data.get('source_doc_id'), data.get('remark'), now, now]
        # MD-22：容器类型引用列在旧库可缺，存在才写（避免硬编码列名破坏旧表）
        if self._column_exists(_hu_table(), 'container_type_id'):
            columns.insert(2, 'container_type_id')
            values.insert(2, data.get('container_type_id'))
        with self.ds.transaction():
            cursor = tenant_scoped_execute(self.ds, 
                'INSERT INTO %s (%s) VALUES (%s)'
                % (_hu_table(), ', '.join(columns),
                   ', '.join('?' * len(columns))),
                values)
            hu_id = int(cursor.lastrowid)
            tenant_scoped_execute(self.ds, 
                'UPDATE %s SET root_hu_id = ? WHERE id = ?' % _hu_table(),
                [hu_id if _blank(root_id) else root_id, hu_id])
            self._event_service().append_event(hu_id, TXN_CREATE, now,
                             from_hu_id=None, to_hu_id=hu_id,
                             doc_type=data.get('source_doc_type'),
                             doc_id=data.get('source_doc_id'),
                             remark=data.get('remark') or '建箱')
            # FR-001 建箱原子性：带 parent 时必须同时写父箱嵌套行 + pack 事件，
            # 避免产生「父箱看不到子箱」的壳箱（三者同事务）。
            if _hardening_enabled() and not _blank(root_id):
                existing = tenant_scoped_query(self.ds, 
                    'SELECT id FROM %s WHERE hu_id = ? AND content_type = ? '
                    'AND child_hu_id = ?' % ITEM_TABLE,
                    [parent_id, CONTENT_HU, hu_id])
                if not existing:
                    tenant_scoped_execute(self.ds, 
                        'INSERT INTO %s (hu_id, content_type, child_hu_id, qty, '
                        'created_at) VALUES (?, ?, ?, 0, ?)' % ITEM_TABLE,
                        [parent_id, CONTENT_HU, hu_id, now])
                self._event_service().append_event(parent_id, TXN_PACK, now,
                                 child_hu_id=hu_id, from_hu_id=hu_id,
                                 to_hu_id=parent_id,
                                 doc_type=data.get('source_doc_type'),
                                 doc_id=data.get('source_doc_id'),
                                 remark='建箱自动装箱')
        logger.info('[hu] created id=%s no=%s org=%s', hu_id, hu_no, org_id)
        return {'id': hu_id, 'hu_no': hu_no, 'org_id': org_id,
                'status': STATUS_OPEN, 'root_hu_id': hu_id}

    # ------------------------------------------------------------------
    # 装箱 / 拆箱
    # ------------------------------------------------------------------
    def pack(self, hu_id: Any, lines: List[Dict[str, Any]],
             doc: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        hu = self._get_hu(hu_id)
        if hu.get('status') != STATUS_OPEN:
            raise HandlingUnitError('仅打开状态的容器可装箱，当前 %s'
                                    % hu.get('status'), field_name='status',
                                    rule='HU_STATUS_INVALID')
        doc = dict(doc or {})
        # [WM 主数据 MD-F5 2026-12-18] 同一 HU 不允许混装不同组织库存
        for raw_line in lines or []:
            try:
                from meta.services.location_masterdata_service import (
                    assert_hu_line_org,
                )
                assert_hu_line_org(hu.get('org_id'),
                                   (raw_line or {}).get('org_id'))
            except Exception as exc:
                self._raise_wms_error(exc)
        reservation_need: Dict[Any, float] = {}
        reservation_rows: List[Dict[str, Any]] = []
        if _alignment_enabled():
            self._check_mixed_batch(hu, lines)
            # FR-005：装箱前校验单据行有效预留（只读，block 在事务前抛出）。
            reservation_need = self._pack_material_need(hu, lines)
            reservation_rows = self._validate_pack_reservation(
                hu, reservation_need, doc)
        packed = 0
        location = hu.get('location_id')
        with self.ds.transaction():
            for raw in lines or []:
                line = dict(raw or {})
                content_type = str(line.get('content_type') or '').strip()
                if not content_type:
                    content_type = (CONTENT_HU if not _blank(line.get('child_hu_id'))
                                    else CONTENT_MATERIAL)
                self._assert_content_type(content_type, line)
                if content_type == CONTENT_HU:
                    self._pack_child(hu, line, doc)
                else:
                    location = self._pack_material(
                        hu, line, content_type, doc, location)
                packed += 1
            if not _blank(location) and int(location) != int(hu.get('location_id') or 0):
                tenant_scoped_execute(self.ds, 
                    'UPDATE %s SET location_id = ?, updated_at = ? WHERE id = ?'
                    % _hu_table(), [location, now_str(), hu['id']])
            # FR-004：pack 阶段质量/效期只告警，入队放在主写入之后。
            if _alignment_enabled():
                self._check_quality_gate(hu['id'], 'pack')
        logger.info('[hu] pack id=%s lines=%s', hu['id'], packed)
        # FR-005：装箱成功后再核销预留（consume=false 时仅校验不核销）。
        self._consume_pack_reservations(hu, reservation_rows, reservation_need)
        return {'hu_id': hu['id'], 'packed': packed,
                'location_id': location}

    def _assert_content_type(self, content_type: str,
                             line: Dict[str, Any]) -> None:
        if content_type not in CONTENT_TYPES:
            raise HandlingUnitError('内容类型不合法：%s' % content_type,
                                    field_name='content_type',
                                    rule='HU_SERIAL_CONTENT_TYPE_INVALID')
        if content_type == CONTENT_PACKAGING:
            if _blank(line.get('item_id')):
                raise HandlingUnitError('包装物行必须填写物料',
                                        field_name='item_id',
                                        rule='HU_SERIAL_CONTENT_TYPE_INVALID')
            if not _blank(line.get('serial_id')) or not _blank(line.get('batch_id')):
                raise HandlingUnitError(
                    '包装物行不能挂序列号或批次',
                    field_name='serial_id',
                    rule='HU_SERIAL_CONTENT_TYPE_INVALID')
        if content_type == CONTENT_HU:
            if _blank(line.get('child_hu_id')):
                raise HandlingUnitError('子容器行必须填写子容器',
                                        field_name='child_hu_id',
                                        rule='HU_SERIAL_CONTENT_TYPE_INVALID')
            if (not _blank(line.get('item_id'))
                    or not _blank(line.get('batch_id'))
                    or not _blank(line.get('serial_id'))):
                raise HandlingUnitError(
                    '子容器行不能挂物料 / 批次 / 序列号',
                    field_name='child_hu_id',
                    rule='HU_SERIAL_CONTENT_TYPE_INVALID')
        if content_type == CONTENT_MATERIAL and _blank(line.get('item_id')) \
                and _blank(line.get('serial_id')):
            raise HandlingUnitError('物料行必须填写物料或序列号',
                                    field_name='item_id',
                                    rule='HU_SERIAL_CONTENT_TYPE_INVALID')

    def _pack_child(self, hu: Dict[str, Any], line: Dict[str, Any],
                    doc: Dict[str, Any]) -> None:
        child_id = int(line['child_hu_id'])
        child = self._get_hu(child_id)
        if child.get('status') != STATUS_SEALED:
            raise HandlingUnitError(
                '子容器必须处于已密封状态，当前 %s' % child.get('status'),
                field_name='child_hu_id', rule='HU_CHILD_STATUS_INVALID')
        if int(child['org_id']) != int(hu['org_id']):
            raise HandlingUnitError('子容器与父容器必须属于同一组织',
                                    field_name='child_hu_id',
                                    rule='HU_PARENT_ORG_MISMATCH')
        if child_id in self._ancestors(hu['id']):
            raise HandlingUnitError('父子关系不能成环',
                                    field_name='child_hu_id',
                                    rule='HU_PARENT_CYCLE')
        # FR-002 单父硬约束：子容器已有其他父箱时拒绝（DB 唯一索引在 Phase 3 兜底）。
        if _hardening_enabled():
            current_parent = child.get('parent_hu_id')
            if not _blank(current_parent) and int(current_parent) != int(hu['id']):
                raise HandlingUnitError(
                    '子容器已属于其他上层容器：%s' % current_parent,
                    field_name='child_hu_id', rule='HU_CHILD_HAS_PARENT')
        existing = tenant_scoped_query(self.ds, 
            'SELECT id FROM %s WHERE hu_id = ? AND child_hu_id = ?' % ITEM_TABLE,
            [hu['id'], child_id])
        if existing:
            return
        tenant_scoped_execute(self.ds, 
            'INSERT INTO %s (hu_id, content_type, child_hu_id, qty, created_at) '
            "VALUES (?, ?, ?, 0, ?)" % ITEM_TABLE,
            [hu['id'], CONTENT_HU, child_id, now_str()])
        root = hu.get('root_hu_id') or hu['id']
        tenant_scoped_execute(self.ds, 
            'UPDATE %s SET parent_hu_id = ?, root_hu_id = ?, updated_at = ? '
            'WHERE id = ?' % _hu_table(), [hu['id'], root, now_str(), child_id])
        self._recalc_root(child_id, root)
        self._event_service().append_event(hu['id'], TXN_PACK, child_hu_id=child_id,
                         from_hu_id=child_id, to_hu_id=hu['id'],
                         **self._doc_keys(doc))

    def _recalc_root(self, hu_id: Any, root_id: Any) -> None:
        for descendant in self._descendant_ids(hu_id):
            tenant_scoped_execute(self.ds, 
                'UPDATE %s SET root_hu_id = ? WHERE id = ?' % _hu_table(),
                [root_id, descendant])

    def _pack_material(self, hu: Dict[str, Any], line: Dict[str, Any],
                       content_type: str, doc: Dict[str, Any],
                       location: Any) -> Any:
        serial_id = line.get('serial_id')
        serial_batch_id = None
        if _blank(serial_id) and not _blank(line.get('serial_no')):
            rows = tenant_scoped_query(self.ds, 
                'SELECT id FROM %s WHERE item_id = ? AND org_id = ? '
                'AND serial_no = ?' % _serial_table(),
                [line.get('item_id'), hu['org_id'],
                 str(line.get('serial_no')).strip()])
            if not rows:
                raise HandlingUnitError('序列号不存在：%s' % line.get('serial_no'),
                                        field_name='serial_no',
                                        rule='HU_NOT_FOUND')
            serial_id = rows[0]['id']

        if not _blank(serial_id):
            serial = self._require_row(_serial_table(), serial_id, '序列号',
                                       'HU_NOT_FOUND')
            if int(serial['org_id']) != int(hu['org_id']):
                raise HandlingUnitError('序列号与容器不属于同一组织',
                                        field_name='serial_id',
                                        rule='HU_ORG_MISMATCH')
            if serial.get('usage_status') != 'in_stores':
                raise HandlingUnitError(
                    '序列号 %s 不在库，当前 %s' % (
                        serial.get('serial_no'), serial.get('usage_status')),
                    field_name='serial_id', rule='HU_SERIAL_NOT_IN_STORES')
            existing = tenant_scoped_query(self.ds, 
                'SELECT hu_id FROM %s WHERE serial_id = ?' % ITEM_TABLE,
                [serial_id])
            if existing:
                if int(existing[0]['hu_id']) == int(hu['id']):
                    return location
                raise HandlingUnitError(
                    '序列号 %s 已属于其他容器' % serial.get('serial_no'),
                    field_name='serial_id', rule='HU_SERIAL_ALREADY_PACKED')
            serial_location = serial.get('current_location_id')
            if _blank(location):
                location = serial_location
            elif not _blank(serial_location) \
                    and int(serial_location) != int(location):
                raise HandlingUnitError(
                    '序列号 %s 的库位与容器不一致' % serial.get('serial_no'),
                    field_name='serial_id',
                    rule='HU_CONTENT_LOCATION_MISMATCH')
            item_id = serial.get('item_id')
            serial_batch_id = serial.get('batch_id')
            qty = 1.0
        else:
            serial = None
            serial_id = None
            item_id = line.get('item_id')
            qty = _as_float(line.get('qty'))
            if qty <= 0:
                qty = 1.0

        if _alignment_enabled():
            batch_id = self._validate_batch_binding(hu, line, serial)
        else:
            batch_id = line.get('batch_id') or serial_batch_id
        tenant_scoped_execute(self.ds, 
            'INSERT INTO %s (hu_id, content_type, item_id, batch_id, serial_id, '
            ' qty, uom_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)'
            % ITEM_TABLE,
            [hu['id'], content_type, item_id, batch_id, serial_id, qty,
             line.get('uom_id'), now_str()])
        self._event_service().append_event(hu['id'], TXN_PACK, serial_id=serial_id,
                         from_hu_id=None, to_hu_id=hu['id'],
                         **self._doc_keys(doc))
        return location

    # ------------------------------------------------------------------
    # FR-010（Phase B）：延后录序列 at_ship
    #   pending 为派生态（序列管控物料 + serial_id 为空 + qty>0），不落库，
    #   以避免 schema 生成链改动；仅在总开关开启且 capture_mode=at_ship 生效。
    # ------------------------------------------------------------------
    def _capture_mode(self, org_id: Any) -> str:
        value = self._param('hu.serial.capture_mode', 'at_pack',
                            org_id=org_id)
        return str(value or 'at_pack').strip().lower()

    def _item_serial_tracked(self, item_id: Any) -> bool:
        if _blank(item_id):
            return False
        try:
            rows = tenant_scoped_query(self.ds, 
                'SELECT serial_tracked FROM %s WHERE id = ?'
                % MetadataResolver.table_name('item'), [item_id])
        except Exception:
            return False
        return bool(rows and int(rows[0].get('serial_tracked') or 0))

    def _pending_serial_rows(self, hu: Dict[str, Any],
                             subtree: bool = True) -> List[Dict[str, Any]]:
        """返回待补录序列的 material 行（派生，不落库）。"""
        if not _alignment_enabled() \
                or self._capture_mode(hu.get('org_id')) != 'at_ship':
            return []
        if subtree:
            rows = self._exploded(hu)
        else:
            rows = [row for row in self._contents(hu['id'])
                    if row.get('content_type') == CONTENT_MATERIAL]
        return [row for row in rows
                if _blank(row.get('serial_id'))
                and _as_float(row.get('qty')) > 0
                and self._item_serial_tracked(row.get('item_id'))]

    def _assert_no_serial_pending(self, hu: Dict[str, Any]) -> None:
        pending = self._pending_serial_rows(hu)
        if not pending:
            return
        total = sum(_as_float(row.get('qty')) for row in pending)
        raise HandlingUnitError(
            '容器 %s 仍有 %g 件序列待补录，不能发运'
            % (hu.get('hu_no'), total),
            field_name='serial_id', rule='HU_SERIAL_PENDING')

    def assign_serials(self, hu_id: Any, lines: Optional[List[Any]] = None,
                       doc: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """为 at_ship 待补录行绑定具体序列（逐件落成 qty=1 的 material 行）。"""
        hu = self._get_hu(hu_id)
        if hu.get('status') not in (STATUS_OPEN, STATUS_SEALED):
            raise HandlingUnitError(
                '仅打开或已密封的容器可补录序列', field_name='status',
                rule='HU_STATUS_INVALID')
        doc = dict(doc or {})
        assigned = 0
        with self.ds.transaction():
            for raw in (lines or []):
                line = dict(raw or {})
                serial_id, serial = self._resolve_assign_serial(hu, line)
                self._consume_pending_row(hu, serial)
                tenant_scoped_execute(self.ds, 
                    'INSERT INTO %s (hu_id, content_type, item_id, batch_id, '
                    ' serial_id, qty, uom_id, created_at) '
                    'VALUES (?, ?, ?, ?, ?, ?, ?, ?)' % ITEM_TABLE,
                    [hu['id'], CONTENT_MATERIAL, serial.get('item_id'),
                     serial.get('batch_id'), serial_id, 1.0,
                     line.get('uom_id'), now_str()])
                self._event_service().append_event(
                    hu['id'], TXN_PACK, serial_id=serial_id,
                    from_hu_id=None, to_hu_id=hu['id'], **self._doc_keys(doc))
                assigned += 1
        remaining = sum(_as_float(row.get('qty'))
                        for row in self._pending_serial_rows(hu))
        return {'hu_id': hu['id'], 'assigned': assigned,
                'pending': remaining}

    def _resolve_assign_serial(self, hu: Dict[str, Any],
                               line: Dict[str, Any]):
        serial_id = line.get('serial_id')
        if _blank(serial_id) and not _blank(line.get('serial_no')):
            rows = tenant_scoped_query(self.ds, 
                'SELECT * FROM %s WHERE item_id = ? AND org_id = ? '
                'AND serial_no = ?' % _serial_table(),
                [line.get('item_id'), hu.get('org_id'),
                 line.get('serial_no')])
            if not rows:
                raise HandlingUnitError(
                    '序列不存在：%s' % line.get('serial_no'),
                    field_name='serial_no', rule='HU_NOT_FOUND')
            serial_id = rows[0]['id']
        if _blank(serial_id):
            raise HandlingUnitError(
                '补录序列缺少 serial_id 或 serial_no',
                field_name='serial_no', rule='HU_NOT_FOUND')
        serial = self._require_row(_serial_table(), serial_id, '序列号',
                                   'HU_NOT_FOUND')
        if not _blank(serial.get('org_id')) and not _blank(hu.get('org_id')) \
                and int(serial['org_id']) != int(hu['org_id']):
            raise HandlingUnitError(
                '序列与容器不属于同一组织', field_name='serial_id',
                rule='HU_BATCH_ORG_MISMATCH')
        if str(serial.get('usage_status') or '') != 'in_stores':
            raise HandlingUnitError(
                '序列不处于在库状态，不能补录', field_name='serial_id',
                rule='HU_SERIAL_NOT_IN_STORES')
        existing = tenant_scoped_query(self.ds, 
            'SELECT hu_id FROM %s WHERE serial_id = ? AND content_type = ?'
            % ITEM_TABLE, [serial_id, CONTENT_MATERIAL])
        if existing and int(existing[0].get('hu_id') or 0) != int(hu['id']):
            raise HandlingUnitError(
                '序列已被其他容器占用', field_name='serial_id',
                rule='HU_SERIAL_ALREADY_PACKED')
        return serial_id, serial

    def _consume_pending_row(self, hu: Dict[str, Any],
                             serial: Dict[str, Any]) -> None:
        pending = self._pending_serial_rows(hu, subtree=False)
        matched = [row for row in pending
                   if int(row.get('item_id') or -1)
                   == int(serial.get('item_id') or -2)
                   and (_blank(row.get('batch_id'))
                        or int(row['batch_id'])
                        == int(serial.get('batch_id') or -1))]
        if not matched:
            raise HandlingUnitError(
                '该序列在容器内没有对应的待补录数量',
                field_name='serial_id', rule='HU_SERIAL_PENDING')
        row = matched[0]
        left = _as_float(row.get('qty')) - 1.0
        if left > 0:
            tenant_scoped_execute(self.ds, 
                'UPDATE %s SET qty = ? WHERE id = ?' % ITEM_TABLE,
                [left, row['id']])
        else:
            tenant_scoped_execute(self.ds, 'DELETE FROM %s WHERE id = ?' % ITEM_TABLE,
                            [row['id']])

    def unpack(self, hu_id: Any, lines: Optional[List[Any]] = None,
               doc: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        hu = self._get_hu(hu_id)
        if hu.get('status') != STATUS_OPEN:
            raise HandlingUnitError('仅打开状态的容器可拆箱；已密封请先开封',
                                    field_name='status', rule='HU_STATUS_INVALID')
        rows = self._contents(hu['id'])
        targets = self._line_ids(lines, rows) if lines else rows
        removed = 0
        with self.ds.transaction():
            for row in targets:
                if row.get('content_type') == CONTENT_HU and row.get('child_hu_id'):
                    child_id = row['child_hu_id']
                    tenant_scoped_execute(self.ds, 
                        'UPDATE %s SET parent_hu_id = NULL, root_hu_id = id, '
                        'updated_at = ? WHERE id = ?' % _hu_table(),
                        [now_str(), child_id])
                    self._recalc_root(child_id, child_id)
                tenant_scoped_execute(self.ds, 'DELETE FROM %s WHERE id = ?' % ITEM_TABLE,
                                [row['id']])
                self._event_service().append_event(hu['id'], TXN_UNPACK,
                                 serial_id=row.get('serial_id'),
                                 child_hu_id=row.get('child_hu_id'),
                                 from_hu_id=hu['id'], to_hu_id=None,
                                 **self._doc_keys(doc or {}))
                removed += 1
        return {'hu_id': hu['id'], 'unpacked': removed}

    def _line_ids(self, lines: List[Any], rows: List[Dict[str, Any]]) \
            -> List[Dict[str, Any]]:
        by_id = {int(row['id']): row for row in rows}
        selected: List[Dict[str, Any]] = []
        for ref in lines or []:
            line_id = ref.get('line_id') if isinstance(ref, dict) else ref
            row = by_id.get(int(line_id)) if not _blank(line_id) else None
            if row is None:
                raise HandlingUnitError('内容行不属于该容器：%s' % line_id,
                                        field_name='line_id',
                                        rule='HU_NOT_FOUND')
            selected.append(row)
        return selected

    # ------------------------------------------------------------------
    # 密封 / 开封 / 复用 / 作废
    # ------------------------------------------------------------------
    def seal_check(self, hu_id: Any) -> Dict[str, Any]:
        """密封预检：返回 HU + 库位 + 全部阻断项；seal() 复用本方法。

        扫码头 / 封箱台先调本方法，避免前端复制规则，也保证「预检」与
        「真封」永不漂移。
        """
        hu = self._get_hu(hu_id)
        blockers: List[Dict[str, str]] = []
        if hu.get('status') != STATUS_OPEN:
            blockers.append({'rule': 'HU_STATUS_INVALID', 'field_name': 'status',
                             'message': '仅打开状态的容器可密封'})
            return {'hu': hu, 'location_id': hu.get('location_id'),
                    'blockers': blockers}
        rows = self._contents(hu['id'])
        # FR-003：无任何 material / packaging / hu 行的容器（空箱 / 壳箱）直接判空。
        has_content = any(row.get('content_type') in CONTENT_TYPES for row in rows)
        if not rows or (_hardening_enabled() and not has_content):
            blockers.append({'rule': 'HU_CONTENT_EMPTY', 'field_name': 'status',
                             'message': '容器无内容，不能密封'})
            return {'hu': hu, 'location_id': hu.get('location_id'),
                    'blockers': blockers}
        location = hu.get('location_id')
        for row in rows:
            if row.get('content_type') == CONTENT_HU:
                child = self._get_hu(row['child_hu_id'])
                if child.get('status') != STATUS_SEALED:
                    blockers.append({
                        'rule': 'HU_CHILD_STATUS_INVALID', 'field_name': 'status',
                        'message': '子容器 %s 未密封，不能密封父容器'
                                   % child.get('hu_no')})
                    continue
            serial_id = row.get('serial_id')
            if not _blank(serial_id):
                serial = self._require_row(_serial_table(), serial_id, '序列号',
                                           'HU_NOT_FOUND')
                serial_location = serial.get('current_location_id')
                if _blank(location):
                    location = serial_location
                elif not _blank(serial_location) \
                        and int(serial_location) != int(location):
                    blockers.append({
                        'rule': 'HU_CONTENT_LOCATION_MISMATCH',
                        'field_name': 'location_id',
                        'message': '容器内容库位不一致'})
        if _blank(location):
            blockers.append({'rule': 'HU_CONTENT_LOCATION_MISMATCH',
                             'field_name': 'location_id',
                             'message': '容器无库位，不能密封'})
        pending_total = sum(_as_float(row.get('qty'))
                            for row in self._pending_serial_rows(hu))
        return {'hu': hu, 'location_id': location, 'blockers': blockers,
                'serial_pending': pending_total}

    def seal(self, hu_id: Any,
             doc: Optional[Dict[str, Any]] = None,
             replay: bool = False) -> Dict[str, Any]:
        check = self.seal_check(hu_id)
        if check['blockers']:
            first = check['blockers'][0]
            raise HandlingUnitError(first['message'],
                                    field_name=first['field_name'],
                                    rule=first['rule'])
        hu = check['hu']
        location = check['location_id']
        # FR-004：封箱前校验批次/序列质量，失败时状态与事件均不变。
        self._check_quality_gate(hu['id'], 'seal', replay=replay)
        now = now_str()
        with self.ds.transaction():
            try:
                # [P3-2b] 封箱走 CAS（sealed→sealed 幂等已在声明中）
                TransitionService(self.ds, 'handling_unit', _hu_table(),
                                  updated_at_column=None).apply(
                    'seal', hu['id'], from_state=str(hu.get('status') or ''),
                    to_state=STATUS_SEALED,
                    extra_sets={'location_id': location, 'sealed_at': now,
                                'updated_at': now})
            except TransitionConflict as error:
                raise HandlingUnitError(
                    '容器状态已变化，无法封箱', field_name='status',
                    rule='HU_STATUS_INVALID') from error
            self._event_service().append_event(hu['id'], TXN_SEAL, now,
                             from_location_id=hu.get('location_id'),
                             to_location_id=location, remark='密封',
                             **self._doc_keys(doc))
        return {'hu_id': hu['id'], 'status': STATUS_SEALED,
                'location_id': location}

    def unseal(self, hu_id: Any) -> Dict[str, Any]:
        hu = self._get_hu(hu_id)
        if hu.get('status') != STATUS_SEALED:
            raise HandlingUnitError('仅已密封的容器可开封', field_name='status',
                                    rule='HU_STATUS_INVALID')
        now = now_str()
        with self.ds.transaction():
            try:
                # [P3-2b] 开封走 CAS
                TransitionService(self.ds, 'handling_unit', _hu_table(),
                                  updated_at_column=None).apply(
                    'unseal', hu['id'], from_state=STATUS_SEALED,
                    to_state=STATUS_OPEN,
                    extra_sets={'sealed_at': None, 'updated_at': now})
            except TransitionConflict as error:
                raise HandlingUnitError(
                    '容器状态已变化，无法开封', field_name='status',
                    rule='HU_STATUS_INVALID') from error
            self._event_service().append_event(hu['id'], TXN_UNSEAL, now, remark='开封')
        return {'hu_id': hu['id'], 'status': STATUS_OPEN}

    def reuse(self, hu_id: Any) -> Dict[str, Any]:
        hu = self._get_hu(hu_id)
        if not bool(hu.get('is_reusable')):
            raise HandlingUnitError('该容器不是复用型，不能复用',
                                    field_name='is_reusable',
                                    rule='HU_NOT_REUSABLE')
        # 空容器即可复用：密封态直接开新循环；打开态（拆空后）同样允许
        if hu.get('status') not in (STATUS_SEALED, STATUS_OPEN):
            raise HandlingUnitError('仅空容器可复用，当前 %s' % hu.get('status'),
                                    field_name='status', rule='HU_STATUS_INVALID')
        if self._contents(hu['id']):
            raise HandlingUnitError('容器仍有内容，不能复用', field_name='status',
                                    rule='HU_NOT_EMPTY')
        cycle_no = int(hu.get('cycle_no') or 1) + 1
        now = now_str()
        with self.ds.transaction():
            try:
                # [P3-2b] 复用（新循环）走 CAS
                TransitionService(self.ds, 'handling_unit', _hu_table(),
                                  updated_at_column=None).apply(
                    'reuse', hu['id'],
                    from_state=str(hu.get('status') or ''), to_state=STATUS_OPEN,
                    extra_sets={'cycle_no': cycle_no, 'sealed_at': None,
                                'shipped_at': None, 'updated_at': now})
            except TransitionConflict as error:
                raise HandlingUnitError(
                    '容器状态已变化，无法复用', field_name='status',
                    rule='HU_STATUS_INVALID') from error
            self._event_service().append_event(hu['id'], TXN_REUSE, now,
                             remark='复用第 %s 次' % cycle_no)
        return {'hu_id': hu['id'], 'status': STATUS_OPEN, 'cycle_no': cycle_no}

    def void_hu(self, hu_id: Any, reason: str = '') -> Dict[str, Any]:
        hu = self._get_hu(hu_id)
        if hu.get('status') in (STATUS_VOID, STATUS_SHIPPED):
            raise HandlingUnitError('容器已发运或已作废，不能再次作废',
                                    field_name='status', rule='HU_STATUS_INVALID')
        rows = self._contents(hu['id'])
        if rows:
            raise HandlingUnitError('容器仍有内容，请先拆箱', field_name='status',
                                    rule='HU_NOT_EMPTY')
        # FR-004：仍有已发运单据关系时拒绝作废，不做静默删除。
        if _hardening_enabled() and document_links_ready(self.ds):
            shipped = tenant_scoped_query(self.ds, 
                'SELECT id FROM %s WHERE hu_id = ? AND link_type = ? LIMIT 1'
                % DOC_HU_LINK_TABLE, [hu['id'], LINK_TYPE_SHIPPED])
            if shipped:
                raise HandlingUnitError('容器仍有已发运单据关系，不能作废',
                                        field_name='status',
                                        rule='HU_STATUS_INVALID')
        now = now_str()
        with self.ds.transaction():
            if not _blank(hu.get('parent_hu_id')):
                # FR-004：解除嵌套必须写 unpack 事件，并回填父/子关系。
                self._event_service().append_event(hu['parent_hu_id'], TXN_UNPACK, now,
                                 child_hu_id=hu['id'],
                                 from_hu_id=hu['parent_hu_id'],
                                 to_hu_id=None, remark='作废解除嵌套')
                tenant_scoped_execute(self.ds, 
                    'DELETE FROM %s WHERE child_hu_id = ?' % ITEM_TABLE,
                    [hu['id']])
            # FR-004：清理本容器在单据桥表中的 planned / packed 行（shipped 已前置拒绝）。
            if _hardening_enabled() and document_links_ready(self.ds):
                tenant_scoped_execute(self.ds, 
                    'DELETE FROM %s WHERE hu_id = ? AND link_type IN (?, ?)'
                    % DOC_HU_LINK_TABLE,
                    [hu['id'], LINK_TYPE_PLANNED, LINK_TYPE_PACKED])
            try:
                # [P3-2b] 作废走 CAS（已发运/已作废由前置校验拦截）
                TransitionService(self.ds, 'handling_unit', _hu_table(),
                                  updated_at_column=None).apply(
                    'void', hu['id'], from_state=str(hu.get('status') or ''),
                    to_state=STATUS_VOID,
                    extra_sets={'voided_at': now, 'parent_hu_id': None,
                                'updated_at': now})
            except TransitionConflict as error:
                raise HandlingUnitError(
                    '容器状态已变化，无法作废', field_name='status',
                    rule='HU_STATUS_INVALID') from error
            self._event_service().append_event(hu['id'], TXN_VOID, now,
                             remark=reason or '作废')
        return {'hu_id': hu['id'], 'status': STATUS_VOID}

    # ------------------------------------------------------------------
    # 移库 / 合并 / 拆分
    # ------------------------------------------------------------------
    def move(self, hu_id: Any, to_location_id: Any,
             doc: Optional[Dict[str, Any]] = None,
             allow_sealed: bool = False) -> Dict[str, Any]:
        hu = self._get_hu(hu_id)
        blocked = (STATUS_SHIPPED, STATUS_VOID)
        if _hardening_enabled() and not allow_sealed:
            # FR-008：密封容器需先拆封，在途容器禁止移库。
            # allow_sealed 仅供同组织调拨整箱移库（系统驱动）放行。
            blocked = blocked + (STATUS_SEALED, STATUS_IN_TRANSIT)
        if hu.get('status') in blocked:
            raise HandlingUnitError('已发运 / 已作废 / 已密封 / 在途的容器不能移库',
                                    field_name='status', rule='HU_STATUS_INVALID')
        if _blank(to_location_id):
            raise HandlingUnitError('目标库位不能为空', field_name='location_id',
                                    rule='HU_NOT_FOUND')
        self._require_row(_location_table(), to_location_id, '库位', 'HU_NOT_FOUND')
        self._assert_org_location(hu['org_id'], to_location_id)
        # [WM 主数据 MD-F4/F5/F6 2026-12-18] 目标库位容器允许组/混组织/禁止HU拆包
        self._assert_wms_location_allowed(
            to_location_id, hu.get('org_id'), hu.get('container_type_id'))
        auto_unpacked = 0
        try:
            from meta.services.location_masterdata_service import (
                hu_policy_requires_unpack, record_auto_unpack_audit,
            )
            if hu_policy_requires_unpack(self.ds, to_location_id):
                if self._contents(hu['id']):
                    if hu.get('status') != STATUS_OPEN:
                        raise HandlingUnitError(
                            '目标库位禁止容器，且容器非打开状态无法自动拆包',
                            field_name='location_id',
                            rule='HU_AUTO_UNPACK_FAILED')
                    unpacked = self.unpack(hu['id'], doc=doc or {})
                    auto_unpacked = int(unpacked.get('unpacked') or 0)
                record_auto_unpack_audit(
                    self.ds, hu['id'], to_location_id, auto_unpacked)
        except HandlingUnitError:
            raise
        except Exception as exc:
            self._raise_wms_error(exc, fallback='HU_AUTO_UNPACK_FAILED')
        moved = self._descendant_ids(hu['id'])
        now = now_str()
        with self.ds.transaction():
            for descendant in moved:
                rows = tenant_scoped_query(self.ds, 
                    'SELECT location_id FROM %s WHERE id = ?' % _hu_table(),
                    [descendant])
                from_location = rows[0].get('location_id') if rows else None
                tenant_scoped_execute(self.ds, 
                    'UPDATE %s SET location_id = ?, updated_at = ? WHERE id = ?'
                    % _hu_table(), [to_location_id, now, descendant])
                self._event_service().append_event(descendant, TXN_MOVE, now,
                                 from_location_id=from_location,
                                 to_location_id=to_location_id,
                                 **self._doc_keys(doc or {}))
            # FR-008：整树移库后同步叶子序列库位（序列 owner = SerialNumberService）。
            if _hardening_enabled():
                from meta.services.serial_number_service import SerialNumberService
                SerialNumberService(self.ds).relocate(
                    self._leaf_serial_ids(hu['id']), to_location_id,
                    doc=doc or {}, remark='容器移库同步')
        result = {'hu_id': hu['id'], 'moved': len(moved),
                  'location_id': to_location_id}
        if auto_unpacked:
            result['auto_unpacked'] = auto_unpacked
        return result

    def consolidate(self, source_hu_ids: List[Any], target_hu_id: Any,
                    doc: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        target = self._get_hu(target_hu_id)
        if target.get('status') != STATUS_OPEN:
            raise HandlingUnitError('目标容器必须为打开状态',
                                    field_name='status', rule='HU_STATUS_INVALID')
        sources = [self._get_hu(source_id) for source_id in source_hu_ids or []]
        if not sources:
            raise HandlingUnitError('来源容器不能为空', field_name='source_hu_ids',
                                    rule='HU_NOT_FOUND')
        moved = 0
        now = now_str()
        with self.ds.transaction():
            for source in sources:
                if int(source['id']) == int(target['id']):
                    raise HandlingUnitError('来源容器不能是目标容器本身',
                                            field_name='source_hu_ids',
                                            rule='HU_PARENT_SELF')
                blocked = (STATUS_SHIPPED, STATUS_VOID)
                if _hardening_enabled():
                    blocked = blocked + (STATUS_SEALED, STATUS_IN_TRANSIT)
                if source.get('status') in blocked:
                    raise HandlingUnitError(
                        '已发运 / 已作废 / 已密封 / 在途的容器不能合并',
                        field_name='status', rule='HU_STATUS_INVALID')
                if int(source['org_id']) != int(target['org_id']):
                    raise HandlingUnitError('来源与目标容器必须属于同一组织',
                                            field_name='source_hu_ids',
                                            rule='HU_ORG_MISMATCH')
                if not _blank(target.get('location_id')) \
                        and not _blank(source.get('location_id')) \
                        and int(target['location_id']) != int(source['location_id']):
                    raise HandlingUnitError('来源与目标容器库位不一致',
                                            field_name='location_id',
                                            rule='HU_CONTENT_LOCATION_MISMATCH')
                if _blank(target.get('location_id')) \
                        and not _blank(source.get('location_id')):
                    tenant_scoped_execute(self.ds, 
                        'UPDATE %s SET location_id = ? WHERE id = ?' % _hu_table(),
                        [source['location_id'], target['id']])
                    target['location_id'] = source['location_id']
                rows = self._contents(source['id'])
                for row in rows:
                    tenant_scoped_execute(self.ds, 
                        'UPDATE %s SET hu_id = ? WHERE id = ?' % ITEM_TABLE,
                        [target['id'], row['id']])
                    if row.get('content_type') == CONTENT_HU:
                        tenant_scoped_execute(self.ds, 
                            'UPDATE %s SET parent_hu_id = ?, root_hu_id = ?, '
                            'updated_at = ? WHERE id = ?' % _hu_table(),
                            [target['id'], target.get('root_hu_id') or target['id'],
                             now, row['child_hu_id']])
                        self._recalc_root(
                            row['child_hu_id'],
                            target.get('root_hu_id') or target['id'])
                    self._event_service().append_event(target['id'], TXN_CONSOLIDATE, now,
                                     serial_id=row.get('serial_id'),
                                     child_hu_id=row.get('child_hu_id'),
                                     from_hu_id=source['id'],
                                     to_hu_id=target['id'],
                                     **self._doc_keys(doc or {}))
                    moved += 1
                try:
                    # [P3-2b] 合并后源容器作废走 CAS
                    TransitionService(self.ds, 'handling_unit', _hu_table(),
                                      updated_at_column=None).apply(
                        'merge', source['id'],
                        from_state=str(source.get('status') or ''),
                        to_state=STATUS_VOID,
                        extra_sets={'voided_at': now, 'parent_hu_id': None,
                                    'updated_at': now})
                except TransitionConflict as error:
                    raise HandlingUnitError(
                        '源容器状态已变化，无法合并', field_name='status',
                        rule='HU_STATUS_INVALID') from error
                self._event_service().append_event(source['id'], TXN_VOID, now,
                                 from_hu_id=source['id'],
                                 remark='合并到容器 %s' % target.get('hu_no'))
        return {'target_hu_id': target['id'], 'sources': len(sources),
                'moved': moved}

    def split(self, hu_id: Any, lines: List[Any], target_hu_id: Any,
              doc: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        source = self._get_hu(hu_id)
        target = self._get_hu(target_hu_id)
        blocked = (STATUS_SHIPPED, STATUS_VOID)
        if _hardening_enabled():
            blocked = blocked + (STATUS_SEALED, STATUS_IN_TRANSIT)
        if source.get('status') in blocked:
            raise HandlingUnitError('已发运 / 已作废 / 已密封 / 在途的容器不能拆分',
                                    field_name='status', rule='HU_STATUS_INVALID')
        if target.get('status') != STATUS_OPEN:
            raise HandlingUnitError('目标容器必须为打开状态',
                                    field_name='status', rule='HU_STATUS_INVALID')
        if int(source['org_id']) != int(target['org_id']):
            raise HandlingUnitError('来源与目标容器必须属于同一组织',
                                    field_name='source_hu_ids',
                                    rule='HU_ORG_MISMATCH')
        if not _blank(source.get('location_id')) \
                and not _blank(target.get('location_id')) \
                and int(source['location_id']) != int(target['location_id']):
            raise HandlingUnitError('来源与目标容器库位不一致',
                                    field_name='location_id',
                                    rule='HU_CONTENT_LOCATION_MISMATCH')
        rows = self._line_ids(lines, self._contents(source['id']))
        now = now_str()
        with self.ds.transaction():
            if _blank(target.get('location_id')) \
                    and not _blank(source.get('location_id')):
                tenant_scoped_execute(self.ds, 
                    'UPDATE %s SET location_id = ? WHERE id = ?' % _hu_table(),
                    [source['location_id'], target['id']])
            for row in rows:
                tenant_scoped_execute(self.ds, 
                    'UPDATE %s SET hu_id = ? WHERE id = ?' % ITEM_TABLE,
                    [target['id'], row['id']])
                if row.get('content_type') == CONTENT_HU:
                    tenant_scoped_execute(self.ds, 
                        'UPDATE %s SET parent_hu_id = ?, root_hu_id = ?, '
                        'updated_at = ? WHERE id = ?' % _hu_table(),
                        [target['id'], target.get('root_hu_id') or target['id'],
                         now, row['child_hu_id']])
                    self._recalc_root(
                        row['child_hu_id'],
                        target.get('root_hu_id') or target['id'])
                self._event_service().append_event(target['id'], TXN_SPLIT, now,
                                 serial_id=row.get('serial_id'),
                                 child_hu_id=row.get('child_hu_id'),
                                 from_hu_id=source['id'], to_hu_id=target['id'],
                                 **self._doc_keys(doc or {}))
        return {'source_hu_id': source['id'], 'target_hu_id': target['id'],
                'moved': len(rows)}

    # ------------------------------------------------------------------
    # 发运 / 反冲
    # ------------------------------------------------------------------
    def ship_hu(self, hu_id: Any, shipment_id: Any = None,
                doc: Optional[Dict[str, Any]] = None,
                line_ids: Optional[List[Any]] = None,
                in_transit: bool = False,
                line_contexts: Optional[List[Dict[str, Any]]] = None,
                replay: bool = False) -> Dict[str, Any]:
        hu = self._get_hu(hu_id)
        if hu.get('status') != STATUS_SEALED:
            raise HandlingUnitError('仅已密封的容器可整箱发运，当前 %s'
                                    % hu.get('status'), field_name='status',
                                    rule='HU_SHIP_STATUS_INVALID')
        if _blank(hu.get('location_id')):
            raise HandlingUnitError('容器无库位，不能发运',
                                    field_name='location_id',
                                    rule='HU_SHIP_STATUS_INVALID')
        # FR-003 / FR-004：写主事件与关系前完成质量与内容 gate。
        if _alignment_enabled():
            self._check_quality_gate(hu['id'], 'ship', replay=replay)
            self._validate_ship_content(hu, line_contexts)
        doc = dict(doc or {})
        doc_type = doc.get('doc_type') or (DOC_SHIPMENT if not _blank(shipment_id) else None)
        doc_id = doc.get('doc_id') if not _blank(doc.get('doc_id')) else shipment_id
        # 同一容器出现在同一单据多行时，主事件记首行，其余行补事件（§11.15 P1-1）
        extra_lines: List[Any] = []
        for line_id in (line_ids or []):
            if _blank(line_id) or line_id == doc.get('line_id'):
                continue
            if line_id not in extra_lines:
                extra_lines.append(line_id)
        tree = self._descendant_ids(hu['id'])
        for hu_item in tree:
            node = self._get_hu(hu_item)
            if node.get('status') != STATUS_SEALED:
                raise HandlingUnitError(
                    '容器 %s 未密封，不能整箱发运' % node.get('hu_no'),
                    field_name='status', rule='HU_SHIP_STATUS_INVALID')
        serial_ids = self._leaf_serial_ids(hu['id'])
        # FR-010：at_ship 模式下发运前必须补齐序列，缺失则阻断（无 warn）。
        if _alignment_enabled():
            self._assert_no_serial_pending(hu)
        now = now_str()
        # FR-010：发运接受的序列状态。加固开启后兼容跨组织在途序列；
        # 已发运序列仍拒绝重复置位。
        allowed_serial_states = ('in_stores',)
        if _hardening_enabled():
            allowed_serial_states = ('in_stores', STATUS_IN_TRANSIT)
            # FR-011：先整树预检，校验失败不产生任何事件与状态变更。
            for serial_id in serial_ids:
                serial = self._require_row(_serial_table(), serial_id, '序列号',
                                           'HU_NOT_FOUND')
                if serial.get('usage_status') not in allowed_serial_states:
                    raise HandlingUnitError(
                        '序列号 %s 状态为 %s，不能发运'
                        % (serial.get('serial_no'), serial.get('usage_status')),
                        field_name='serial_id', rule='HU_SERIAL_NOT_IN_STORES')
        target_status = STATUS_IN_TRANSIT if in_transit else STATUS_SHIPPED
        with self.ds.transaction():
            for serial_id in serial_ids:
                serial = self._require_row(_serial_table(), serial_id, '序列号',
                                           'HU_NOT_FOUND')
                if serial.get('usage_status') not in allowed_serial_states:
                    raise HandlingUnitError(
                        '序列号 %s 不在库，不能发运' % serial.get('serial_no'),
                        field_name='serial_id', rule='HU_SERIAL_NOT_IN_STORES')
                self._ship_serial(serial, hu, now, doc_type, doc_id)
            for hu_item in tree:
                try:
                    # [P3-2b] 整树发运逐行 CAS（根节点已校验 sealed）
                    TransitionService(self.ds, 'handling_unit', _hu_table(),
                                      updated_at_column=None).apply(
                        'ship' if in_transit else 'ship_direct', hu_item,
                        from_state=str(self._get_hu(hu_item).get('status') or ''),
                        to_state=target_status,
                        extra_sets={'location_id': None,
                                    'shipped_at': None if in_transit else now,
                                    'updated_at': now})
                except (TransitionConflict, HandlingUnitError) as error:
                    raise HandlingUnitError(
                        '容器状态已变化，无法发运', field_name='status',
                        rule='HU_SHIP_STATUS_INVALID') from error
                self._event_service().append_event(hu_item, TXN_SHIP, now,
                                 from_location_id=hu.get('location_id'),
                                 from_hu_id=hu_item,
                                 doc_type=doc_type, doc_id=doc_id,
                                 line_id=doc.get('line_id'),
                                 remark='整箱发运（在途）' if in_transit else '整箱发运')
            for line_id in extra_lines:
                self._event_service().append_event(hu['id'], TXN_SHIP, now,
                                 from_location_id=hu.get('location_id'),
                                 from_hu_id=hu['id'],
                                 doc_type=doc_type, doc_id=doc_id,
                                 line_id=line_id,
                                 remark='整箱发运（同箱多行）')
            if doc_type in (DOC_SHIPMENT, DOC_TRANSFER):
                self._write_link(doc_type, doc_id, doc.get('line_id'), hu['id'],
                                 DIRECTION_OUT, LINK_TYPE_SHIPPED, org_id=hu.get('org_id'))
                for line_id in extra_lines:
                    self._write_link(doc_type, doc_id, line_id, hu['id'],
                                     DIRECTION_OUT, LINK_TYPE_SHIPPED,
                                     org_id=hu.get('org_id'))
        return {'hu_id': hu['id'], 'status': target_status,
                'shipped_serials': len(serial_ids),
                'shipped_hus': len(tree)}

    def _ship_serial(self, serial: Dict[str, Any], hu: Dict[str, Any],
                     now: str, doc_type: Any, doc_id: Any) -> None:
        from meta.services.serial_number_service import (
            SerialNumberError, SerialNumberService)
        try:
            SerialNumberService(self.ds).change_status(
                serial['id'], 'shipped', '整箱发运 %s' % hu.get('hu_no'),
                {'doc_type': doc_type, 'doc_id': doc_id})
        except SerialNumberError as error:
            raise HandlingUnitError(str(error), field_name='serial_id',
                                    rule=error.rule or 'HU_SERIAL_NOT_IN_STORES')

    def reverse_hu_transaction(self, hu_txn_id: Any) -> Dict[str, Any]:
        rows = tenant_scoped_query(self.ds, 'SELECT * FROM %s WHERE id = ?' % _tx_table(), [hu_txn_id])
        if not rows:
            raise HandlingUnitError('容器事件不存在：%s' % hu_txn_id,
                                    field_name='id', rule='HU_NOT_FOUND')
        txn = rows[0]
        hu = self._get_hu(txn['hu_id'])
        now = now_str()
        reversed_kind = txn.get('txn_type')
        if not _hardening_enabled():
            if reversed_kind == TXN_MOVE:
                # move 自带事务，放在外层避免事务嵌套
                if not _blank(txn.get('from_location_id')):
                    self.move(hu['id'], txn.get('from_location_id'),
                              {'doc_type': txn.get('doc_type'),
                               'doc_id': txn.get('doc_id'),
                               'line_id': txn.get('line_id')})
            with self.ds.transaction():
                if reversed_kind == TXN_SHIP and hu.get('status') == STATUS_SHIPPED:
                    self._restore_shipped_tree(hu, now, txn)
                elif reversed_kind == TXN_PACK:
                    self._undo_pack(txn, hu, now)
                rev_id = int(self._event_service().append_event(
                    hu['id'], TXN_REVERSE, now,
                    serial_id=txn.get('serial_id'),
                    child_hu_id=txn.get('child_hu_id'),
                    from_hu_id=txn.get('to_hu_id'),
                    to_hu_id=txn.get('from_hu_id'),
                    doc_type=txn.get('doc_type'),
                    doc_id=txn.get('doc_id'),
                    line_id=txn.get('line_id'),
                    remark='反冲事件 #%s (%s)' % (hu_txn_id, reversed_kind))['txn_id'])
                # P0-T9：冲销事件回指原事件（一原事件仅一条冲销）
                tenant_scoped_execute(self.ds, 
                    'UPDATE %s SET reversal_of_hu_transaction_id = ? '
                    'WHERE id = ? AND reversal_of_hu_transaction_id IS NULL'
                    % _tx_table(), [txn['id'], rev_id])
            return {'hu_txn_id': hu_txn_id, 'reversed': reversed_kind,
                    'reversal_txn_id': rev_id}
        # FR-014~FR-017：flag-on 下整个冲销原子化；嵌套时用保存点隔离单事件，
        # 保证 reverse_document 收集异常继续处理时不留下半成品（-1 占位残留）。
        nested = bool(getattr(self.ds, 'in_transaction', False))
        savepoint = None
        if nested and hasattr(self.ds, 'set_savepoint'):
            savepoint = self.ds.set_savepoint()
        try:
            with self.ds.transaction():
                # CAS 占位：-1 表示「冲销中」；已被冲销/正在冲销则拒绝重复。
                cursor = tenant_scoped_execute(self.ds, 
                    'UPDATE %s SET reversal_of_hu_transaction_id = -1 '
                    'WHERE id = ? AND reversal_of_hu_transaction_id IS NULL'
                    % _tx_table(), [txn['id']])
                if getattr(cursor, 'rowcount', -1) == 0:
                    raise HandlingUnitError(
                        '容器事件 #%s 已冲销，不能重复冲销' % txn['id'],
                        field_name='id', rule='HU_ALREADY_REVERSED')
                self._apply_reversal(txn, hu, now)
                rev_id = int(self._event_service().append_event(
                    hu['id'], TXN_REVERSE, now,
                    serial_id=txn.get('serial_id'),
                    child_hu_id=txn.get('child_hu_id'),
                    from_hu_id=txn.get('to_hu_id'),
                    to_hu_id=txn.get('from_hu_id'),
                    doc_type=txn.get('doc_type'),
                    doc_id=txn.get('doc_id'),
                    line_id=txn.get('line_id'),
                    remark='反冲事件 #%s (%s)' % (hu_txn_id, reversed_kind),
                    key_suffix='src:%s' % txn['id'])['txn_id'])
                # 冲销事件 id 回写源事件（替换 -1 占位）
                tenant_scoped_execute(self.ds, 
                    'UPDATE %s SET reversal_of_hu_transaction_id = ? '
                    'WHERE id = ?' % _tx_table(), [rev_id, txn['id']])
        except Exception:
            if savepoint:
                self.ds.rollback_to(savepoint)
                self.ds.release_savepoint(savepoint)
            raise
        if savepoint:
            self.ds.release_savepoint(savepoint)
        return {'hu_txn_id': hu_txn_id, 'reversed': reversed_kind,
                'reversal_txn_id': rev_id}

    def _apply_reversal(self, txn: Dict[str, Any], hu: Dict[str, Any],
                        now: str) -> None:
        """按事件类型回退业务状态（flag-on；调用方已持有事务与 CAS 占位）。"""
        kind = txn.get('txn_type')
        doc = {'doc_type': txn.get('doc_type'), 'doc_id': txn.get('doc_id'),
               'line_id': txn.get('line_id')}
        if kind == TXN_MOVE:
            if not _blank(txn.get('from_location_id')):
                self.move(hu['id'], txn.get('from_location_id'), doc)
        elif kind == TXN_SHIP:
            status = hu.get('status')
            if status == STATUS_SHIPPED:
                self._restore_shipped_tree(hu, now, txn)
            elif status == STATUS_IN_TRANSIT:
                self._restore_in_transit_tree(hu, now, txn)
            else:
                raise HandlingUnitError(
                    '容器当前状态为 %s，无法冲销发运' % status,
                    field_name='status', rule='HU_SHIP_STATUS_INVALID')
        elif kind == TXN_PACK:
            self._ensure_open(hu, '冲销装箱')
            self._undo_pack(txn, hu, now)
        elif kind == TXN_SEAL:
            self.unseal(hu['id'])
        elif kind == TXN_UNSEAL:
            check = self.seal_check(hu['id'])
            if check['blockers']:
                first = check['blockers'][0]
                raise HandlingUnitError(
                    '无法冲销开封：%s' % first['message'],
                    field_name=first['field_name'],
                    rule='HU_REVERSE_NOT_SUPPORTED')
            self.seal(hu['id'])
        elif kind == TXN_CREATE:
            self._undo_create(hu)
        else:
            raise HandlingUnitError(
                '事件类型 %s 不支持冲销' % kind, field_name='txn_type',
                rule='HU_REVERSE_NOT_SUPPORTED')

    def _ensure_open(self, hu: Dict[str, Any], action: str) -> None:
        if hu.get('status') != STATUS_OPEN:
            raise HandlingUnitError(
                '容器当前状态为 %s，不能%s' % (hu.get('status'), action),
                field_name='status', rule='HU_STATUS_INVALID')

    def _undo_create(self, hu: Dict[str, Any]) -> None:
        """冲销建箱：仅内容为空时软作废（保留审计，不物理删除）。"""
        if self._contents(hu['id']):
            raise HandlingUnitError('容器已有内容，不能冲销建箱',
                                    field_name='status',
                                    rule='HU_REVERSE_NOT_SUPPORTED')
        self.void_hu(hu['id'], reason='冲销建箱')

    def _restore_in_transit_tree(self, hu: Dict[str, Any], now: str,
                                 txn: Dict[str, Any]) -> None:
        """冲销在途发运：in_transit → sealed，序列还原在库（FR-015）。"""
        location = txn.get('from_location_id')
        for hu_item in self._descendant_ids(hu['id']):
            node = self._get_hu(hu_item)
            if node.get('status') != STATUS_IN_TRANSIT:
                continue
            extra_sets: Dict[str, Any] = {
                'shipped_at': None, 'location_id': location, 'updated_at': now}
            try:
                # 冲销在途发运：in_transit → sealed 走 CAS（unship 已声明 in_transit 源态）。
                TransitionService(self.ds, 'handling_unit', _hu_table(),
                                  updated_at_column=None).apply(
                    'unship', hu_item, from_state=STATUS_IN_TRANSIT,
                    to_state=STATUS_SEALED, extra_sets=extra_sets)
            except TransitionConflict as error:
                raise HandlingUnitError(
                    '容器状态已变化，无法冲销在途发运', field_name='status',
                    rule='HU_SHIP_STATUS_INVALID') from error
        from meta.services.serial_number_service import SerialNumberService
        SerialNumberService(self.ds).restore_to_stores(
            self._leaf_serial_ids(hu['id']), location,
            doc={'doc_type': txn.get('doc_type'), 'doc_id': txn.get('doc_id'),
                 'line_id': txn.get('line_id')},
            remark='容器反冲还原在库（在途）')

    def _restore_shipped_tree(self, hu: Dict[str, Any], now: str,
                              txn: Dict[str, Any]) -> None:
        location = hu.get('location_id') or txn.get('from_location_id')
        for hu_item in self._descendant_ids(hu['id']):
            node = self._get_hu(hu_item)
            if node.get('status') != STATUS_SHIPPED:
                continue
            extra_sets: Dict[str, Any] = {'shipped_at': None, 'updated_at': now}
            if _hardening_enabled():
                # FR-020：发运冲销须把容器库位恢复到发运前（旧行为留空）。
                extra_sets['location_id'] = location
            try:
                # [P3-2b] 冲销发运：shipped → sealed 走 CAS
                TransitionService(self.ds, 'handling_unit', _hu_table(),
                                  updated_at_column=None).apply(
                    'unship', hu_item, from_state=STATUS_SHIPPED,
                    to_state=STATUS_SEALED, extra_sets=extra_sets)
            except TransitionConflict as error:
                raise HandlingUnitError(
                    '容器状态已变化，无法冲销发运', field_name='status',
                    rule='HU_SHIP_STATUS_INVALID') from error
        from meta.services.serial_number_service import SerialNumberService
        SerialNumberService(self.ds).restore_to_stores(
            self._leaf_serial_ids(hu['id']), location,
            doc={'doc_type': txn.get('doc_type'), 'doc_id': txn.get('doc_id'),
                 'line_id': txn.get('line_id')},
            remark='容器反冲还原在库')

    def _undo_pack(self, txn: Dict[str, Any], hu: Dict[str, Any],
                   now: str) -> None:
        if txn.get('serial_id'):
            tenant_scoped_execute(self.ds, 
                'DELETE FROM %s WHERE hu_id = ? AND serial_id = ?' % ITEM_TABLE,
                [hu['id'], txn['serial_id']])
        if txn.get('child_hu_id'):
            tenant_scoped_execute(self.ds, 
                'DELETE FROM %s WHERE hu_id = ? AND child_hu_id = ?' % ITEM_TABLE,
                [hu['id'], txn['child_hu_id']])
            tenant_scoped_execute(self.ds, 
                'UPDATE %s SET parent_hu_id = NULL, root_hu_id = id, '
                'updated_at = ? WHERE id = ?' % _hu_table(),
                [now, txn['child_hu_id']])
            self._recalc_root(txn['child_hu_id'], txn['child_hu_id'])
        elif not txn.get('serial_id') and _hardening_enabled():
            # FR-019：qty 型装箱事件不携带物料信息，按「同箱 + 无序列/无子箱」
            # 取最新一条 material/packaging 行配对（reverse_document 按 id DESC）。
            rows = tenant_scoped_query(self.ds, 
                'SELECT id FROM %s WHERE hu_id = ? AND serial_id IS NULL '
                'AND child_hu_id IS NULL AND content_type IN (?, ?) '
                'ORDER BY id DESC LIMIT 1' % ITEM_TABLE,
                [hu['id'], CONTENT_MATERIAL, CONTENT_PACKAGING])
            if rows:
                tenant_scoped_execute(self.ds, 
                    'DELETE FROM %s WHERE id = ?' % ITEM_TABLE, [rows[0]['id']])

    def reverse_document(self, doc_type: str, doc_id: Any,
                         org_id: Any = None) -> Dict[str, Any]:
        """按单据反冲：倒序回退该单据产生的容器事件（红冲接线用）。

        flag-off 保留旧语义：命中即冲，异常入队后上抛。
        flag-on（FR-014~FR-022）：追加 SEAL/UNSEAL、跳过已冲销事件、
        可按 org_id 限定作用域，单条失败入队后继续。
        """
        if not _hardening_enabled():
            rows = tenant_scoped_query(self.ds, 
                'SELECT id FROM %s WHERE doc_type = ? AND doc_id = ? '
                'AND txn_type IN (?, ?, ?, ?) ORDER BY id DESC' % _tx_table(),
                [doc_type, doc_id, TXN_PACK, TXN_SHIP, TXN_MOVE, TXN_CREATE])
            reversed_count = 0
            for row in rows:
                try:
                    self.reverse_hu_transaction(row['id'])
                except Exception as exc:
                    # 入队为最佳努力：失败仍按原语义向上抛出，不掩盖原始异常
                    try:
                        HuExceptionService(self.ds).enqueue(
                            stage='reverse_document', error_code='HU_REVERSE_FAILED',
                            error_message=str(exc), hu_txn_id=row['id'],
                            payload={'doc_type': doc_type, 'doc_id': doc_id})
                    except Exception:
                        pass
                    raise
                reversed_count += 1
            # 关系行只回退不删除（审计优先，D13 口径）：shipped → packed → planned
            self._rollback_links(doc_type, doc_id)
            return {'doc_type': doc_type, 'doc_id': doc_id,
                    'reversed': reversed_count}
        sql = ('SELECT t.id FROM %s t JOIN %s h ON h.id = t.hu_id '
               'WHERE t.doc_type = ? AND t.doc_id = ? '
               'AND t.txn_type IN (?, ?, ?, ?, ?, ?) '
               'AND t.reversal_of_hu_transaction_id IS NULL'
               % (_tx_table(), _hu_table()))
        params: List[Any] = [doc_type, doc_id, TXN_PACK, TXN_SHIP, TXN_MOVE,
                             TXN_CREATE, TXN_SEAL, TXN_UNSEAL]
        if not _blank(org_id):
            sql += ' AND h.org_id = ?'
            params.append(org_id)
        rows = tenant_scoped_query(self.ds, sql + ' ORDER BY t.id DESC', params)
        reversed_count = 0
        exceptions: List[Dict[str, Any]] = []
        for row in rows:
            try:
                self.reverse_hu_transaction(row['id'])
            except Exception as exc:
                # FR-022：单事件失败不阻断整单，入队 + 返回明细供调用方决策。
                try:
                    HuExceptionService(self.ds).enqueue(
                        stage='reverse_document', error_code='HU_REVERSE_FAILED',
                        error_message=str(exc), hu_txn_id=row['id'],
                        payload={'doc_type': doc_type, 'doc_id': doc_id,
                                 'org_id': org_id})
                except Exception:
                    pass
                exceptions.append({
                    'hu_txn_id': row['id'],
                    'message': str(exc),
                    'rule': getattr(exc, 'rule', '')})
                continue
            reversed_count += 1
        # 关系行只回退不删除（审计优先，D13 口径）：shipped → packed → planned
        self._rollback_links(doc_type, doc_id, org_id)
        return {'doc_type': doc_type, 'doc_id': doc_id,
                'reversed': reversed_count, 'exceptions': exceptions}

    # ------------------------------------------------------------------
    # 查询口径（§11.13）
    # ------------------------------------------------------------------
    def hu_contents(self, hu_no: Any, org_id: Any = None,
                    mode: str = 'direct') -> Dict[str, Any]:
        hu = self._resolve_hu(hu_no, org_id)
        if mode not in ('direct', 'exploded'):
            raise HandlingUnitError('查询模式不合法：%s' % mode,
                                    field_name='mode', rule='HU_STATUS_INVALID')
        if mode == 'direct':
            items = [self._decorate_item(row, hu) for row in self._contents(hu['id'])]
        else:
            items = self._exploded(hu)
        return {'hu': hu, 'mode': mode, 'items': items,
                'transactions': self._txn_history(hu['id'])}

    def _exploded(self, hu: Dict[str, Any], path: Optional[List[Dict[str, Any]]] = None) \
            -> List[Dict[str, Any]]:
        current_path = list(path or []) + [{'hu_id': hu['id'],
                                            'hu_no': hu.get('hu_no')}]
        leaves: List[Dict[str, Any]] = []
        for row in self._contents(hu['id']):
            if row.get('content_type') == CONTENT_HU:
                child = self._get_hu(row['child_hu_id'])
                leaves.extend(self._exploded(child, current_path))
            elif row.get('content_type') == CONTENT_MATERIAL:
                item = self._decorate_item(row, hu)
                item['path'] = current_path
                leaves.append(item)
        return leaves

    def _decorate_item(self, row: Dict[str, Any], hu: Dict[str, Any]) \
            -> Dict[str, Any]:
        item = dict(row)
        item['hu_no'] = hu.get('hu_no')
        item['hu_status'] = hu.get('status')
        item['location_id'] = hu.get('location_id')
        serial_id = row.get('serial_id')
        if not _blank(serial_id):
            serials = tenant_scoped_query(self.ds, 
                'SELECT serial_no, usage_status, quality_status, item_id, '
                'batch_id, current_location_id FROM %s WHERE id = ?' % _serial_table(),
                [serial_id])
            if serials:
                item['serial_no'] = serials[0].get('serial_no')
                item['serial_status'] = serials[0].get('usage_status')
                item['serial_quality_status'] = serials[0].get('quality_status')
                if _blank(item.get('item_id')):
                    item['item_id'] = serials[0].get('item_id')
                if _blank(item.get('batch_id')):
                    item['batch_id'] = serials[0].get('batch_id')
        child_id = row.get('child_hu_id')
        if not _blank(child_id):
            child = self._get_hu(child_id)
            item['child_hu_no'] = child.get('hu_no')
            item['child_status'] = child.get('status')
        return item

    def _txn_history(self, hu_id: Any) -> List[Dict[str, Any]]:
        return tenant_scoped_query(self.ds, 
            'SELECT * FROM %s WHERE hu_id = ? ORDER BY txn_at, id' % _tx_table(),
            [hu_id])

    def hu_stock(self, hu_id: Any, mode: str = 'exploded') -> Dict[str, Any]:
        hu = self._get_hu(hu_id)
        rows = self._exploded(hu) if mode == 'exploded' \
            else [self._decorate_item(row, hu) for row in self._contents(hu['id'])
                  if row.get('content_type') == CONTENT_MATERIAL]
        aggregated: Dict[Any, Dict[str, Any]] = {}
        for row in rows:
            key = (row.get('item_id'), row.get('batch_id'), row.get('serial_id'))
            bucket = aggregated.setdefault(key, {
                'item_id': row.get('item_id'),
                'batch_id': row.get('batch_id'),
                'serial_id': row.get('serial_id'),
                'qty': 0.0,
                'lines': 0,
            })
            bucket['qty'] += _as_float(row.get('qty'))
            bucket['lines'] += 1
        return {'hu_id': hu['id'], 'hu_no': hu.get('hu_no'),
                'location_id': hu.get('location_id'),
                'rows': list(aggregated.values()),
                'total_qty': sum(bucket['qty'] for bucket in aggregated.values())}

    def hu_where_used(self, serial_no: Any, org_id: Any = None) -> Dict[str, Any]:
        serial_no = str(serial_no or '').strip()
        if not serial_no:
            raise HandlingUnitError('序列号不能为空', field_name='serial_no',
                                    rule='HU_NOT_FOUND')
        sql = 'SELECT * FROM %s WHERE serial_no = ?' % _serial_table()
        params: List[Any] = [serial_no]
        if not _blank(org_id):
            sql += ' AND org_id = ?'
            params.append(org_id)
        serials = tenant_scoped_query(self.ds, sql, params)
        if not serials:
            raise HandlingUnitError('序列号不存在：%s' % serial_no,
                                    field_name='serial_no', rule='HU_NOT_FOUND')
        matches = []
        for serial in serials:
            item_rows = tenant_scoped_query(self.ds, 
                'SELECT * FROM %s WHERE serial_id = ?' % ITEM_TABLE, [serial['id']])
            current = None
            path: List[Dict[str, Any]] = []
            if item_rows:
                hu = self._get_hu(item_rows[0]['hu_id'])
                current = {'hu_id': hu['id'], 'hu_no': hu.get('hu_no'),
                           'status': hu.get('status'),
                           'root_hu_id': hu.get('root_hu_id')}
                chain = self._ancestors(hu['id'])
                for ancestor_id in reversed(chain):
                    ancestor = self._get_hu(ancestor_id)
                    path.append({'hu_id': ancestor['id'],
                                 'hu_no': ancestor.get('hu_no'),
                                 'status': ancestor.get('status')})
                current['root_hu_no'] = path[0]['hu_no'] if path else hu.get('hu_no')
            matches.append({
                'org_id': serial.get('org_id'),
                'serial': serial,
                'current_hu': current,
                'path': path,
                'history': tenant_scoped_query(self.ds, 
                    'SELECT * FROM %s WHERE serial_id = ? ORDER BY txn_at, id'
                    % _tx_table(), [serial['id']]),
            })
        return {'serial_no': serial_no, 'matches': matches}

    # ------------------------------------------------------------------
    # 单据接线（§11.5）：门控调用，表缺失时 no-op
    # ------------------------------------------------------------------
    def _hu_content_qty(self, hu_id: Any, item_id: Any) -> float:
        """子树内该物料实装量合计（序列行按 1 计，取叶子 material 行）。"""
        sql = (
            'WITH RECURSIVE tree(id) AS ('
            'SELECT ? UNION ALL '
            'SELECT i.child_hu_id FROM %s i JOIN tree t ON i.hu_id = t.id '
            "WHERE i.content_type = 'hu' AND i.child_hu_id IS NOT NULL) "
            'SELECT COALESCE(SUM(i.qty), 0) AS qty FROM %s i '
            'JOIN tree t ON i.hu_id = t.id '
            "WHERE i.content_type = 'material' AND i.item_id = ?"
            % (ITEM_TABLE, ITEM_TABLE))
        rows = tenant_scoped_query(self.ds, sql, [hu_id, item_id])
        return _as_float(rows[0].get('qty')) if rows else 0.0

    def _assert_packed_qty(self, hu_id: Any, org_id: Any,
                           line: Dict[str, Any], real_qty: Any,
                           line_qty: Any) -> None:
        """实装量与单据行数量差异处理（FR-002.4）。"""
        diff = _as_float(real_qty) - _as_float(line_qty)
        if abs(diff) <= 1e-9:
            return
        mode = str(self._param('hu.pack.under_pack_mode', 'warn',
                               org_id=org_id) or 'warn').strip().lower()
        if mode == 'block':
            raise HandlingUnitError(
                '实装量与单据行数量不一致（实装 %s / 行 %s）'
                % (real_qty, line_qty), field_name='qty',
                rule='HU_PACK_CONTENT_INCOMPLETE')
        self._enqueue_once('HU_PACK_CONTENT_INCOMPLETE', hu_id=hu_id,
                           org_id=org_id,
                           payload={'doc_type': DOC_RECEIPT,
                                    'doc_id': line.get('receipt_id'),
                                    'line_id': line.get('id'),
                                    'packed_qty': _as_float(real_qty),
                                    'line_qty': _as_float(line_qty),
                                    'diff': diff})

    def _write_receipt_link(self, receipt_id: Any, line: Dict[str, Any],
                            hu_id: Any, line_qty: Any, org_id: Any,
                            contents: Optional[List[Dict[str, Any]]] = None
                            ) -> None:
        """收货写 link：加固开启时 qty=实装量，并校验与净收量的差异。"""
        if not _alignment_enabled():
            self._write_link(DOC_RECEIPT, receipt_id, line.get('id'), hu_id,
                             DIRECTION_IN, LINK_TYPE_PACKED, qty=line_qty,
                             org_id=org_id)
            return
        if contents is not None:
            real_qty = _contents_qty(contents)
        else:
            real_qty = self._hu_content_qty(hu_id, line.get('item_id'))
        self._assert_packed_qty(hu_id, org_id, line, real_qty, line_qty)
        links_ready = document_links_ready(self.ds)
        existing: List[Dict[str, Any]] = []
        if links_ready:
            existing = tenant_scoped_query(self.ds, 
                'SELECT id FROM %s WHERE doc_type = ? AND doc_id = ? '
                'AND COALESCE(line_id, 0) = ? AND direction = ? LIMIT 1'
                % DOC_HU_LINK_TABLE,
                [DOC_RECEIPT, receipt_id, line.get('id') or 0, DIRECTION_IN])
        if links_ready and not existing:
            # 首次分配统一走 pack_line：超分配校验与拣选侧同源（FR-002.2）。
            self.pack_line(DOC_RECEIPT, receipt_id, line.get('id'), hu_id,
                           qty=real_qty, direction=DIRECTION_IN,
                           org_id=org_id, line_qty=line_qty)
        else:
            self._write_link(DOC_RECEIPT, receipt_id, line.get('id'), hu_id,
                             DIRECTION_IN, LINK_TYPE_PACKED, qty=real_qty,
                             org_id=org_id)

    def pack_receipt(self, receipt_id: Any) -> Dict[str, Any]:
        """收货 / 完工过账后按行 hu_no 建箱并装箱；完工只装成品行。"""
        if not hu_schema_ready(self.ds):
            return {'skipped': True, 'packed': 0}
        header = self._require_row(_receipt_table(), receipt_id, '收货单',
                                   'HU_NOT_FOUND')
        org_id = header.get('inventory_org_id') or header.get('org_id')
        location_id = header.get('deliver_to_location_id')
        lines = tenant_scoped_query(self.ds, 
            'SELECT * FROM %s WHERE receipt_id = ? AND status <> ?'
            % _receipt_line_table(), [receipt_id, 'cancelled'])
        packed = 0
        skipped_lines: List[Dict[str, Any]] = []
        seal_candidates: List[int] = []
        for line in lines:
            hu_no = str(line.get('hu_no') or '').strip()
            if not hu_no:
                continue
            try:
                contents = self._receipt_contents(line, org_id)
            except HandlingUnitError as error:
                if _alignment_enabled() and error.rule in SKIPPABLE_BINDING_RULES:
                    skipped_lines.append({'line_id': line.get('id'),
                                          'reason': error.rule,
                                          'hu_no': hu_no})
                    continue
                raise
            # §11.5：仅当装箱数量 = 行净收数量；不满足则本行不装箱
            if not contents:
                skipped_lines.append({'line_id': line.get('id'),
                                      'reason': 'CONTENT_INCOMPLETE',
                                      'hu_no': hu_no})
                continue
            line_qty = _as_float(line.get('qty_received')) \
                - _as_float(line.get('qty_rejected'))
            hu = self._find_hu(hu_no, org_id)
            if hu is not None and hu.get('status') == STATUS_SEALED:
                # 同组织调拨：容器整体 move 到收货库位，不在收货侧重装
                target_location = line.get('putaway_location_id') or location_id
                if hu.get('location_id') != target_location:
                    # 同组织调拨：密封容器随箱移库（系统驱动，放行 sealed）。
                    self.move(hu['id'], target_location,
                              {'doc_type': DOC_RECEIPT, 'doc_id': receipt_id,
                               'line_id': line.get('id')}, allow_sealed=True)
                self._write_receipt_link(receipt_id, line, hu['id'],
                                         line_qty, org_id)
                packed += 1
                continue
            if hu is not None and hu.get('status') != STATUS_OPEN:
                skipped_lines.append({'line_id': line.get('id'),
                                      'reason': 'HU_STATUS_INVALID',
                                      'hu_no': hu_no})
                continue
            if hu is None:
                # 跨组织调拨：源组织同号容器已发运 → 复制整棵子树到目标组织
                source = self._find_hu(hu_no)
                if source is not None and source.get('status') in (
                        STATUS_SEALED, STATUS_SHIPPED, STATUS_IN_TRANSIT):
                    target_id = self._clone_tree(
                        source, org_id,
                        line.get('putaway_location_id') or location_id,
                        {'doc_type': DOC_RECEIPT, 'doc_id': receipt_id,
                         'line_id': line.get('id')})
                    if source.get('status') == STATUS_IN_TRANSIT:
                        self._complete_transit(source, receipt_id, line.get('id'))
                    self._write_receipt_link(receipt_id, line, target_id,
                                             line_qty, org_id)
                    packed += 1
                    continue
                hu = self.create_hu({
                    'hu_no': hu_no,
                    'hu_type': str(line.get('hu_type') or 'carton').strip(),
                    'org_id': org_id,
                    'location_id': line.get('putaway_location_id') or location_id,
                    'source_doc_type': DOC_RECEIPT,
                    'source_doc_id': receipt_id,
                })
            try:
                self.pack(hu['id'], contents,
                          {'doc_type': DOC_RECEIPT, 'doc_id': receipt_id,
                           'line_id': line.get('id')})
            except HandlingUnitError as error:
                if _alignment_enabled() and error.rule in SKIPPABLE_BINDING_RULES:
                    skipped_lines.append({'line_id': line.get('id'),
                                          'reason': error.rule,
                                          'hu_no': hu_no})
                    continue
                raise
            seal_candidates.append(int(hu['id']))
            self._write_receipt_link(receipt_id, line, hu['id'], line_qty,
                                     org_id, contents=contents)
            packed += 1
        # §11.15 缺口 #5：收货装箱完成后封箱（同箱多行的行全部装完再封）
        for hu_id in seal_candidates:
            if self._get_hu(hu_id).get('status') == STATUS_OPEN:
                # 封箱是收货装箱的组成动作：携带单据关联，供红冲按单据回退。
                self.seal(hu_id, {'doc_type': DOC_RECEIPT, 'doc_id': receipt_id})
        return {'receipt_id': receipt_id, 'packed': packed,
                'skipped_lines': skipped_lines}

    def _complete_transit(self, source: Dict[str, Any], receipt_id: Any,
                          line_id: Any) -> int:
        """目标组织收货确认：源子树 in_transit → shipped（v217 / D19）。"""
        now = now_str()
        completed = 0
        for hu_item in self._descendant_ids(source['id']):
            node = self._get_hu(hu_item)
            if node.get('status') != STATUS_IN_TRANSIT:
                continue
            try:
                # [P3-2b] 在途 → 已收走 CAS
                TransitionService(self.ds, 'handling_unit', _hu_table(),
                                  updated_at_column=None).apply(
                    'receive', hu_item, from_state=STATUS_IN_TRANSIT,
                    to_state=STATUS_SHIPPED,
                    extra_sets={'shipped_at': now, 'updated_at': now})
            except TransitionConflict as error:
                raise HandlingUnitError(
                    '容器状态已变化，无法确认收货', field_name='status',
                    rule='HU_SHIP_STATUS_INVALID') from error
            self._event_service().append_event(hu_item, TXN_SHIP, now, from_hu_id=hu_item,
                             doc_type=DOC_RECEIPT, doc_id=receipt_id,
                             line_id=line_id,
                             remark='目标组织收货确认（在途转已发运）')
            completed += 1
        return completed

    def _receipt_contents(self, line: Dict[str, Any], org_id: Any) \
            -> List[Dict[str, Any]]:
        serials = tenant_scoped_query(self.ds, 
            'SELECT serial_id FROM %s WHERE doc_type = ? AND line_id = ? '
            'ORDER BY id' % _link_table(), [DOC_RECEIPT, line.get('id')])
        qty = _as_float(line.get('qty_received')) - _as_float(line.get('qty_rejected'))
        expected = int(round(qty))
        if serials:
            if len(serials) != expected:
                return []
            return [{'content_type': CONTENT_MATERIAL,
                     'serial_id': row['serial_id']} for row in serials]
        if expected <= 0:
            return []
        batch_id = self._resolve_batch(org_id, line.get('item_id'), line.get('lot_no'))
        return [{'content_type': CONTENT_MATERIAL,
                 'item_id': line.get('item_id'), 'batch_id': batch_id,
                 'qty': float(expected), 'uom_id': line.get('uom_id')}]

    def _resolve_batch(self, org_id: Any, item_id: Any, lot_no: Any) -> Any:
        if _blank(lot_no):
            return None
        rows = tenant_scoped_query(self.ds, 
            'SELECT id FROM %s WHERE item_id = ? AND org_id = ? AND batch_no = ?'
            % _batch_table(), [item_id, org_id, str(lot_no).strip()])
        if rows:
            return rows[0]['id']
        if not _alignment_enabled():
            return None
        # 开关打开后不再静默：block 抛错、warn 入队并留空（不自动建批次）。
        mode = str(self._param('hu.pack.batch_missing_mode', 'block',
                               org_id=org_id) or 'block').strip().lower()
        if mode == 'warn':
            self._enqueue_once('HU_BATCH_NOT_FOUND', org_id=org_id,
                               payload={'item_id': item_id,
                                        'lot_no': str(lot_no).strip()},
                               error_message='批次未建档：%s' % lot_no)
            return None
        raise HandlingUnitError('批次未建档：%s' % lot_no,
                                field_name='batch_id',
                                rule='HU_BATCH_NOT_FOUND')

    def ship_shipment(self, shipment_id: Any) -> Dict[str, Any]:
        """发运确认后按行 hu_no 整箱发运（级联成员号）。

        同一容器出现在同一单据多行时只发运一次，全部 line_id 写入事件（§11.15 P1-1）；
        已发运容器按幂等跳过，避免重复过账导致整单回滚。
        """
        if not hu_schema_ready(self.ds):
            return {'skipped': True, 'shipped': 0, 'skipped_lines': 0}
        header = self._require_row(_shipment_table(), shipment_id, '交货单',
                                   'HU_NOT_FOUND')
        org_id = self._location_org(header.get('ship_from_location_id'))
        lines = tenant_scoped_query(self.ds, 
            'SELECT * FROM %s WHERE delivery_id = ? AND status <> ?'
            % _shipment_line_table(), [shipment_id, 'cancelled'])
        groups: Dict[str, List[Dict[str, Any]]] = {}
        for line in lines:
            hu_no = str(line.get('hu_no') or '').strip()
            if not hu_no:
                continue
            groups.setdefault(hu_no, []).append(line)
        shipped = skipped_lines = 0
        for hu_no, rows in groups.items():
            hu = self._find_hu(hu_no, org_id)
            if hu is None:
                raise HandlingUnitError('包装容器不存在：%s' % hu_no,
                                        field_name='hu_no', rule='HU_NOT_FOUND')
            if hu.get('status') in (STATUS_SHIPPED, STATUS_IN_TRANSIT):
                skipped_lines += len(rows)
                logger.info('[handling_unit] 容器 %s 已发运/在途，跳过 %s 行',
                            hu_no, len(rows))
                continue
            primary = rows[0]
            self.ship_hu(hu['id'], shipment_id,
                         {'doc_type': DOC_SHIPMENT, 'doc_id': shipment_id,
                          'line_id': primary.get('id')},
                         line_ids=[row.get('id') for row in rows],
                         line_contexts=[self._ship_line_context(
                             row, hu.get('org_id')) for row in rows])
            shipped += 1
        return {'shipment_id': shipment_id, 'shipped': shipped,
                'skipped_lines': skipped_lines}

    def ship_transfer(self, transfer_order_id: Any) -> Dict[str, Any]:
        """调拨发运：同组织整体移库；跨组织整箱发运（源容器置 in_transit）。

        §11.5：同组织 HU 整体 move 到目标库位；跨组织只把源子树置 in_transit，
        目标组织侧的结构复制与「在途→已发运」确认在收货过账时由
        `_clone_tree` / `_complete_transit` 完成。
        同一容器多行只处理一次（§11.15 P1-1），已发运/在途容器幂等跳过。
        """
        if not hu_schema_ready(self.ds):
            return {'skipped': True, 'moved': 0, 'shipped': 0,
                    'skipped_lines': 0}
        header = self._require_row(_transfer_table(), transfer_order_id, '调拨单',
                                   'HU_NOT_FOUND')
        from_org = header.get('from_org_id')
        to_org = header.get('to_org_id')
        to_location = header.get('to_location_id')
        lines = tenant_scoped_query(self.ds, 
            'SELECT * FROM %s WHERE transfer_order_id = ? AND status <> ?'
            % _transfer_line_table(), [transfer_order_id, 'cancelled'])
        groups: Dict[str, List[Dict[str, Any]]] = {}
        for line in lines:
            hu_no = str(line.get('hu_no') or '').strip()
            if not hu_no:
                continue
            groups.setdefault(hu_no, []).append(line)
        same_org = _blank(to_org) or int(to_org) == int(from_org)
        moved = shipped = skipped_lines = 0
        for hu_no, rows in groups.items():
            hu = self._find_hu(hu_no, from_org)
            if hu is None:
                raise HandlingUnitError('包装容器不存在：%s' % hu_no,
                                        field_name='hu_no', rule='HU_NOT_FOUND')
            primary = rows[0]
            doc = {'doc_type': DOC_TRANSFER, 'doc_id': transfer_order_id,
                   'line_id': primary.get('id')}
            if same_org:
                if _blank(to_location):
                    skipped_lines += len(rows)
                    continue
                # FR-003：同组织移库前同样校验容器内容与调拨行。
                self._validate_ship_content(
                    hu, [self._ship_line_context(row, from_org)
                         for row in rows])
                if hu.get('location_id') != to_location:
                    # 同组织整箱移库：密封容器随箱移动（系统驱动，放行 sealed）。
                    self.move(hu['id'], to_location, doc, allow_sealed=True)
                self._write_link(DOC_TRANSFER, transfer_order_id,
                                 primary.get('id'), hu['id'], DIRECTION_OUT,
                                 LINK_TYPE_SHIPPED, org_id=from_org)
                moved += 1
            else:
                if hu.get('status') in (STATUS_SHIPPED, STATUS_IN_TRANSIT):
                    skipped_lines += len(rows)
                    logger.info('[handling_unit] 容器 %s 已发运/在途，跳过 %s 行',
                                hu_no, len(rows))
                    continue
                # FR-007 / Phase 3：跨组织只标记源容器 shipped，不再产生新 in_transit；
                # 在途由库存域的在途库位承载（HU 不改写库存余额）。
                self.ship_hu(hu['id'], None, doc,
                             line_ids=[row.get('id') for row in rows],
                             in_transit=False,
                             line_contexts=[self._ship_line_context(
                                 row, from_org) for row in rows])
                shipped += 1
        return {'transfer_order_id': transfer_order_id,
                'moved': moved, 'shipped': shipped,
                'skipped_lines': skipped_lines}

    # ------------------------------------------------------------------
    # 单据 ↔ 容器关系（v216，§11.15 D17 / D18）
    # ------------------------------------------------------------------
    def _write_link(self, doc_type: Any, doc_id: Any, line_id: Any, hu_id: Any,
                    direction: str, link_type: str = LINK_TYPE_PACKED,
                    qty: Any = None, tentative: int = 0,
                    org_id: Any = None) -> None:
        """推进关系行：只前进（planned → packed → shipped），不回退。"""
        if not document_links_ready(self.ds):
            return
        if _blank(doc_id) or _blank(hu_id):
            return
        from meta.services.trace_link_service import link_hu
        link_hu(self.ds, doc_type, doc_id, line_id, hu_id, direction,
                link_type=link_type, qty=qty, tentative=tentative,
                org_id=org_id)

    def pack_line(self, doc_type: str, doc_id: Any, line_id: Any, hu_id: Any,
                  qty: Any = None, direction: Optional[str] = None,
                  org_id: Any = None, tentative: int = 0,
                  line_qty: Any = None) -> Dict[str, Any]:
        """把单据行的一个数量段装进指定容器（一行多箱的写入口）。

        qty 为空仅在「该行第一次装箱」时允许（视为整行全量）；同一行出现第二个
        容器时必须显式 qty，且 SUM(qty) 不得超过行数量。
        line_qty 用于行数量口径与 line.qty 不同的单据（收货行写净收量）。
        """
        line_tables = {
            DOC_RECEIPT: _receipt_line_table(),
            DOC_SHIPMENT: _shipment_line_table(),
            DOC_TRANSFER: _transfer_line_table(),
        }
        if doc_type not in line_tables:
            raise HandlingUnitError('不支持的单据类型：%s' % doc_type,
                                    field_name='doc_type',
                                    rule='HU_LINK_DOC_UNSUPPORTED')
        if not document_links_ready(self.ds):
            raise HandlingUnitError('未执行 v216，单据容器关系不可用',
                                    field_name='hu_id',
                                    rule='HU_LINK_SCHEMA_MISSING')
        self._require_row(_hu_table(), hu_id, '包装容器', 'HU_NOT_FOUND')
        line = self._require_row(line_tables[doc_type], line_id, '单据行',
                                 'HU_LINE_NOT_FOUND')
        total = _as_float(line_qty if line_qty is not None
                          else line.get('qty'))
        allocated_rows = tenant_scoped_query(self.ds, 
            'SELECT qty FROM %s WHERE doc_type = ? AND COALESCE(line_id, 0) = ? '
            'AND direction = ?' % DOC_HU_LINK_TABLE,
            [doc_type, line_id or 0, direction or (
                DIRECTION_OUT if doc_type in (DOC_SHIPMENT, DOC_TRANSFER)
                else DIRECTION_IN)])
        if any(row.get('qty') is None for row in allocated_rows):
            raise HandlingUnitError(
                '该行已存在整行容器，拆箱前请先明确各行数量',
                field_name='qty', rule='HU_LINK_QTY_REQUIRED')
        allocated = sum(_as_float(row.get('qty')) for row in allocated_rows)
        if _blank(qty):
            if allocated_rows:
                raise HandlingUnitError(
                    '同一行出现第二个容器时必须填写数量',
                    field_name='qty', rule='HU_LINK_QTY_REQUIRED')
            qty = total
        if allocated + _as_float(qty) > total + 1e-9:
            raise HandlingUnitError(
                '容器分配数量超过单据行数量（已分配 %s / 行数量 %s）'
                % (allocated, total), field_name='qty',
                rule='HU_LINK_QTY_EXCEEDED')
        direction = direction or (DIRECTION_OUT
                                  if doc_type in (DOC_SHIPMENT, DOC_TRANSFER)
                                  else DIRECTION_IN)
        self._write_link(doc_type, doc_id, line_id, hu_id, direction,
                         LINK_TYPE_PACKED, qty=qty, tentative=tentative,
                         org_id=org_id if not _blank(org_id)
                         else line.get('org_id'))
        return {'doc_type': doc_type, 'doc_id': doc_id, 'line_id': line_id,
                'hu_id': hu_id, 'qty': qty, 'direction': direction}

    def document_hus(self, doc_type: str, doc_id: Any) -> List[Dict[str, Any]]:
        """单据 → 容器正向清单（含容器号与状态）。"""
        if not document_links_ready(self.ds):
            return []
        return tenant_scoped_query(self.ds, 
            'SELECT l.*, h.hu_no, h.status AS hu_status, h.hu_type, '
            'h.org_id AS hu_org_id '
            'FROM %s l JOIN %s h ON h.id = l.hu_id '
            'WHERE l.doc_type = ? AND l.doc_id = ? ORDER BY l.id'
            % (DOC_HU_LINK_TABLE, _hu_table()), [doc_type, doc_id])

    def hu_documents(self, hu_id: Any) -> List[Dict[str, Any]]:
        """容器 → 单据反查清单。"""
        if not document_links_ready(self.ds):
            return []
        return tenant_scoped_query(self.ds, 
            'SELECT * FROM %s WHERE hu_id = ? ORDER BY id' % DOC_HU_LINK_TABLE,
            [hu_id])

    def unassigned_hus(self, org_id: Any = None) -> List[Dict[str, Any]]:
        """预分配查询：tentative=1 的关系行。"""
        if not document_links_ready(self.ds):
            return []
        if _blank(org_id):
            return tenant_scoped_query(self.ds, 
                'SELECT * FROM %s WHERE tentative = 1 ORDER BY id'
                % DOC_HU_LINK_TABLE)
        return tenant_scoped_query(self.ds, 
            'SELECT * FROM %s WHERE tentative = 1 AND org_id = ? ORDER BY id'
            % DOC_HU_LINK_TABLE, [org_id])

    def _rollback_links(self, doc_type: Any, doc_id: Any,
                        org_id: Any = None) -> None:
        """反冲：关系状态后退一级，不删行（审计优先）。"""
        if not document_links_ready(self.ds):
            return
        sql = 'SELECT id, link_type FROM %s WHERE doc_type = ? AND doc_id = ?' \
              % DOC_HU_LINK_TABLE
        params: List[Any] = [doc_type, doc_id]
        if not _blank(org_id):
            sql += ' AND org_id = ?'
            params.append(org_id)
        rows = tenant_scoped_query(self.ds, sql, params)
        now = now_str()
        for row in rows:
            current = row.get('link_type')
            if current == LINK_TYPE_SHIPPED:
                target = LINK_TYPE_PACKED
            elif current == LINK_TYPE_PACKED:
                target = LINK_TYPE_PLANNED
            else:
                continue
            tenant_scoped_execute(self.ds, 
                'UPDATE %s SET link_type = ?, updated_at = ? WHERE id = ?'
                % DOC_HU_LINK_TABLE, [target, now, row['id']])

    def _clone_tree(self, source: Dict[str, Any], org_id: Any,
                    location_id: Any, doc: Optional[Dict[str, Any]] = None,
                    parent_id: Any = None) -> int:
        """跨组织调拨收货：把源容器子树复制到目标组织。

        容器号按 (org_id, hu_no) 唯一，跨组织允许同号；物料行保留 item / qty /
        batch_no（按目标组织重建批次关联）。序列号主档按组织隔离：总开关开启
        （FR-011）时按同 `serial_no` 在目标组织建号并回链源序列（transfer），
        关闭时保持旧行为不复制序列。已存在同号容器时直接复用（幂等）。
        """
        hu_no = str(source.get('hu_no') or '').strip()
        existing = self._find_hu(hu_no, org_id)
        if existing is not None:
            return int(existing['id'])
        now = now_str()
        doc = doc or {}
        cursor = tenant_scoped_execute(self.ds, 
            'INSERT INTO %s (hu_no, hu_type, packaging_item_id, org_id, '
            ' location_id, parent_hu_id, root_hu_id, status, is_reusable, '
            ' cycle_no, gross_weight, tare_weight, net_weight, volume, uom_id, '
            ' source_doc_type, source_doc_id, sealed_at, created_at, updated_at) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)'
            % _hu_table(),
            [hu_no, source.get('hu_type') or 'carton',
             source.get('packaging_item_id'), org_id, location_id,
             parent_id, None, STATUS_SEALED,
             int(source.get('is_reusable') or 0),
             int(source.get('cycle_no') or 1),
             source.get('gross_weight'), source.get('tare_weight'),
             source.get('net_weight'), source.get('volume'),
             source.get('uom_id'), doc.get('doc_type'), doc.get('doc_id'),
             now, now, now])
        target_id = int(cursor.lastrowid)
        root_id = target_id
        if parent_id is not None:
            parent = self._get_hu(parent_id)
            root_id = parent.get('root_hu_id') or target_id
        tenant_scoped_execute(self.ds, 'UPDATE %s SET root_hu_id = ? WHERE id = ?' % _hu_table(),
                        [root_id, target_id])
        self._event_service().append_event(target_id, TXN_CREATE, now, **doc)

        for row in self._contents(source['id']):
            if row.get('content_type') == CONTENT_HU:
                child = self._get_hu(row['child_hu_id'])
                child_id = self._clone_tree(child, org_id, location_id, doc,
                                            target_id)
                tenant_scoped_execute(self.ds, 
                    'INSERT INTO %s (hu_id, content_type, child_hu_id, qty, '
                    ' created_at) VALUES (?, ?, ?, 0, ?)' % ITEM_TABLE,
                    [target_id, CONTENT_HU, child_id, now])
                continue
            batch_id = None
            if row.get('batch_id'):
                src_batch = tenant_scoped_query(self.ds, 
                    'SELECT batch_no FROM %s WHERE id = ?' % _batch_table(),
                    [row['batch_id']])
                batch_no = src_batch[0].get('batch_no') if src_batch else None
                batch_id = self._resolve_batch(org_id, row.get('item_id'), batch_no)
            tenant_scoped_execute(self.ds, 
                'INSERT INTO %s (hu_id, content_type, item_id, batch_id, serial_id, qty, '
                ' uom_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)' % ITEM_TABLE,
                [target_id, row.get('content_type') or CONTENT_MATERIAL,
                 row.get('item_id'), batch_id,
                 self._clone_serial(row.get('serial_id'), org_id,
                                    row.get('item_id'), batch_id, doc),
                 _as_float(row.get('qty')),
                 row.get('uom_id'), now])
        return target_id

    def _clone_serial(self, source_serial_id: Any, org_id: Any, item_id: Any,
                      batch_id: Any,
                      doc: Optional[Dict[str, Any]] = None) -> Optional[int]:
        """跨组织调拨：按同 serial_no 在目标组织建号并回链源序列（FR-011）。

        总开关关闭或源序列不存在时返回 None（保持旧行为：不复制序列）。
        已存在同号目标序列直接复用；仅在其尚无父号时补齐 transfer 关系，幂等。
        """
        if not _alignment_enabled() or _blank(source_serial_id):
            return None
        rows = tenant_scoped_query(self.ds, 
            'SELECT * FROM %s WHERE id = ?' % _serial_table(),
            [source_serial_id])
        if not rows:
            return None
        source = rows[0]
        serial_no = str(source.get('serial_no') or '').strip()
        if not serial_no:
            return None
        from meta.services.serial_number_service import (
            STATUS_IN_STORES, SerialNumberService)
        target = SerialNumberService(self.ds).create_or_get({
            'item_id': item_id, 'org_id': org_id, 'serial_no': serial_no,
            'batch_id': batch_id,
            'quality_status': source.get('quality_status') or 'unrestricted',
            'usage_status': STATUS_IN_STORES,
            'parent_serial_id': source_serial_id,
            'relation_type': 'transfer',
            'source_type': 'received',
            'source_doc_type': (doc or {}).get('doc_type'),
            'source_doc_id': (doc or {}).get('doc_id'),
            'remark': '跨组织调拨接收',
        })
        target_id = int(target['id'])
        if target_id != int(source_serial_id) \
                and _blank(target.get('parent_serial_id')):
            tenant_scoped_execute(self.ds, 
                'UPDATE %s SET parent_serial_id = ?, relation_type = ?, '
                ' updated_at = ? WHERE id = ?' % _serial_table(),
                [source_serial_id, 'transfer', now_str(), target_id])
        return target_id

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------
    def _leaf_serial_ids(self, hu_id: Any) -> List[int]:
        return [int(row['serial_id']) for row in self._exploded(self._get_hu(hu_id))
                if row.get('serial_id')]

    @staticmethod
    def _doc_keys(doc: Dict[str, Any]) -> Dict[str, Any]:
        doc = dict(doc or {})
        return {'doc_type': doc.get('doc_type'), 'doc_id': doc.get('doc_id'),
                'line_id': doc.get('line_id')}
