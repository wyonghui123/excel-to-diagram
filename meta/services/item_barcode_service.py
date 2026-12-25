# -*- coding: utf-8 -*-
"""商品条码服务（增删停用 + 派生列同步 + 扫码解析）

依据: docs/specs/spec-item-master-data-2026-12-13.md
  §4.2 item_barcodes（字段 / 码型 / 三条部分唯一）
  §5.1 单一事实矩阵：条码真源 = item_barcodes；items.barcode 为派生只读列
  §6.1 扫码解析固定顺序：店内码 → 全局码 → PLU（4–5 位纯数字）
  §12.2 T4：增删停用 + 审计 + 派生列同事务同步 + resolve_by_barcode

硬口径:
  - 条码不是库存维度（I-05）：本服务不写任何余额/流水表
  - 码冲突拒扫：同一 location 命中多个商品、店内码与全局码指向不同商品 ⇒ 抛错
  - items.barcode 只由 _sync_derived_barcode 派生写入；调用方传入的
    `items_barcode` 一律剥离（直写真源 = item_barcodes）
"""

from typing import Any, Dict, Optional

from meta.services.audit_service import AuditService
from meta.core.tenant_sql_guard import apply_tenant_scope

_TABLE = 'item_barcodes'
_ITEM_TABLE = 'items'
_OBJECT = 'item_barcode'

_BARCODE_TYPES = frozenset({'gtin', 'internal', 'plu', 'supplier'})
_BARCODE_ACTIVE = 'active'
_BARCODE_INACTIVE = 'inactive'
_STATUSES = frozenset({_BARCODE_ACTIVE, _BARCODE_INACTIVE})
# 允许由调用方写入的列（id/tenant_id/uid/审计列不在内）
_WRITABLE = frozenset({
    'item_id', 'barcode', 'barcode_type', 'uom_id', 'location_id',
    'is_primary', 'status', 'description',
})

_GTIN_LENGTHS = frozenset({8, 12, 13, 14})
_PLU_PREFIXES = frozenset({'2'})


class ItemBarcodeError(Exception):
    """条码维护被拒绝。`code` 为对外错误码，`field_name` 指向出错字段。"""

    def __init__(self, message: str, code: str, field_name: str = ''):
        super().__init__(message)
        self.code = code
        self.field_name = field_name


class ItemBarcodeService:
    """商品条码维护与解析。注入方式同 UomConversionGuardService。"""

    def __init__(self, data_source, audit_service: Optional[Any] = None):
        self.ds = data_source
        self._audit_service = audit_service

    # ------------------------------------------------------------------
    # 入口：维护
    # ------------------------------------------------------------------
    def create(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """新增条码：校验 → 插入 → 同步 items.barcode → 审计（单事务）。"""
        payload = self._pick_writable(data)
        item = self._require_item(payload.get('item_id'))
        payload = self._normalize(payload, item)
        self._check_conflicts(
            payload['barcode'], payload.get('location_id'),
            payload.get('is_primary'), payload['item_id'], exclude_id=None)

        with self.ds.transaction():
            row_id = self.ds.insert(_TABLE, payload)
            self._sync_derived_barcode(payload['item_id'])
            self._audit('CREATE', row_id, new_data=dict(payload))
        return self.ds.find_by_id(_TABLE, row_id) or {}

    def update(self, barcode_id: Any, data: Dict[str, Any]) -> Dict[str, Any]:
        """修改条码：仅白名单列；改码/停用主码均审计。"""
        old = self._require_row(barcode_id)
        payload = {k: v for k, v in self._pick_writable(data).items()
                   if k != 'item_id'}
        if not payload:
            return old
        item = self._require_item(old['item_id'])
        payload = self._normalize(payload, item, old=old)
        merged = dict(old)
        merged.update(payload)
        self._check_conflicts(
            merged['barcode'], merged.get('location_id'),
            merged.get('is_primary'), old['item_id'], exclude_id=barcode_id)

        with self.ds.transaction():
            self.ds.update(_TABLE, barcode_id, payload)
            self._sync_derived_barcode(old['item_id'])
            self._audit('UPDATE', barcode_id, old_data=old,
                        new_data=payload)
        return self.ds.find_by_id(_TABLE, barcode_id) or {}

    def deactivate(self, barcode_id: Any, description: Optional[str] = None) -> Dict[str, Any]:
        """停用条码（不物理删除）：仅 active → inactive；历史扫码引用保留。"""
        old = self._require_row(barcode_id)
        if old.get('status') == 'inactive':
            return old
        payload: Dict[str, Any] = {'status': 'inactive'}
        if description is not None:
            payload['description'] = description
        with self.ds.transaction():
            self.ds.update(_TABLE, barcode_id, payload)
            self._sync_derived_barcode(old['item_id'])
            self._audit('UPDATE', barcode_id, old_data=old,
                        new_data=payload)
        return self.ds.find_by_id(_TABLE, barcode_id) or {}

    def delete(self, barcode_id: Any) -> bool:
        """物理删除一条条码（未接入交易引用的子表；停用优先）。"""
        old = self._require_row(barcode_id)
        with self.ds.transaction():
            deleted = self.ds.delete(_TABLE, barcode_id)
            self._sync_derived_barcode(old['item_id'])
            self._audit('DELETE', barcode_id, old_data=old)
        return bool(deleted)

    # ------------------------------------------------------------------
    # 派生列
    # ------------------------------------------------------------------
    def _sync_derived_barcode(self, item_id: Any) -> Optional[str]:
        """items.barcode = 主码优先，其次最早一条 active 全局码；无则 NULL。

        items.barcode 是过渡派生列（§5.1），唯一写入点在本方法；条码真源永远是
        item_barcodes。店内码不入派生列（items.barcode 为连锁级展示口径）。
        """
        sql, params = apply_tenant_scope(
            f"SELECT barcode FROM {_TABLE}"
            " WHERE item_id = ? AND location_id IS NULL AND status = 'active'"
            " ORDER BY is_primary DESC, id ASC LIMIT 1",
            [item_id], _TABLE, data_source=self.ds)
        rows = self.ds.query(sql, params)
        derived = rows[0]['barcode'] if rows else None
        item = self.ds.find_by_id(_ITEM_TABLE, item_id) or {}
        if item.get('barcode') == derived:
            return derived
        try:
            self.ds.update(_ITEM_TABLE, item_id, {'barcode': derived})
        except Exception as exc:  # noqa: BLE001 - 唯一键冲突给出可读错误
            raise ItemBarcodeError(
                f'派生条码列写入失败（items.barcode 唯一冲突）: {exc}',
                'BARCODE_DERIVED_CONFLICT', 'barcode') from exc
        return derived

    # ------------------------------------------------------------------
    # 扫码解析（§6.1 固定顺序）
    # ------------------------------------------------------------------
    def resolve_by_barcode(self, code: str, location_id: Any = None) -> Optional[Dict[str, Any]]:
        """按固定顺序解析条码；未命中返回 None，冲突抛错（拒扫）。

        顺序: ① 4–5 位纯数字 → PLU（店内 → 全局）；② 店内码 → 全局码。
        返回 {item_id, item_code, item_name, uom_id, quantity, amount,
              source, barcode_type, is_weighted}；数量/金额由 POS 输入（秤码不入表，I-08）。
        """
        value = str(code or '').strip()
        if not value:
            raise ItemBarcodeError('条码不能为空', 'BARCODE_REQUIRED', 'barcode')

        row = None
        source = None
        if value.isdigit() and 4 <= len(value) <= 5:
            row, source = self._resolve_plu(value, location_id)
        if row is None:
            row, source = self._resolve_generic(value, location_id)
        if row is None:
            return None

        item = self._require_item(row['item_id'])
        uom_id = row.get('uom_id') or item.get('sales_uom') or item.get('base_uom')
        return {
            'item_id': item['id'],
            'item_code': item.get('code'),
            'item_name': item.get('name'),
            'uom_id': uom_id,
            'quantity': None,
            'amount': None,
            'source': source,
            'barcode_type': row.get('barcode_type'),
            'is_weighted': bool(item.get('is_weighted')),
        }

    def _resolve_generic(self, code: str, location_id: Any):
        store_row = None
        if location_id is not None:
            rows = self._active_rows(code, location_id=location_id)
            if len(rows) > 1:
                raise self._conflict(code, '同一门店命中多个商品')
            store_row = rows[0] if rows else None
        global_rows = self._active_rows(code, location_id=None)
        if len(global_rows) > 1:
            raise self._conflict(code, '全局码命中多个商品')
        global_row = global_rows[0] if global_rows else None
        if (store_row and global_row
                and store_row['item_id'] != global_row['item_id']):
            raise self._conflict(code, '店内码与全局码指向不同商品')
        if store_row:
            return store_row, 'store'
        if global_row:
            return global_row, 'global'
        return None, None

    def _resolve_plu(self, code: str, location_id: Any):
        """PLU 优先：店内 PLU → 全局 PLU；冲突口径同全局码。"""
        store_rows = []
        if location_id is not None:
            store_rows = self._active_rows(code, location_id=location_id,
                                          barcode_type='plu')
            if len(store_rows) > 1:
                raise self._conflict(code, '同一门店命中多个 PLU')
        global_rows = self._active_rows(code, location_id=None,
                                        barcode_type='plu')
        if len(global_rows) > 1:
            raise self._conflict(code, '全局 PLU 命中多个商品')
        store_row = store_rows[0] if store_rows else None
        global_row = global_rows[0] if global_rows else None
        if (store_row and global_row
                and store_row['item_id'] != global_row['item_id']):
            raise self._conflict(code, '店内 PLU 与全局 PLU 指向不同商品')
        if store_row:
            return store_row, 'plu'
        if global_row:
            return global_row, 'plu'
        return None, None

    def _active_rows(self, code: str, location_id: Any,
                     barcode_type: Optional[str] = None):
        sql = (f"SELECT id, item_id, barcode, barcode_type, uom_id, location_id"
               f" FROM {_TABLE} WHERE barcode = ? AND status = 'active'")
        params = [code]
        if location_id is None:
            sql += ' AND location_id IS NULL'
        else:
            sql += ' AND location_id = ?'
            params.append(location_id)
        if barcode_type:
            sql += ' AND barcode_type = ?'
            params.append(barcode_type)
        sql, params = apply_tenant_scope(
            sql, params, _TABLE, data_source=self.ds)
        return self.ds.query(sql, params)

    @staticmethod
    def _conflict(code: str, detail: str) -> ItemBarcodeError:
        return ItemBarcodeError(
            f'条码 {code} 冲突，拒绝扫码：{detail}',
            'BARCODE_CONFLICT', 'barcode')

    # ------------------------------------------------------------------
    # 校验
    # ------------------------------------------------------------------
    def _pick_writable(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """白名单取列；`items_barcode` 等派生写入口一律剥离。"""
        return {k: v for k, v in (data or {}).items() if k in _WRITABLE}

    def _normalize(self, payload: Dict[str, Any], item: Dict[str, Any],
                   old: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """校验并规范化本次提交的列；未提交的列不参与校验、不回写。"""
        data = dict(payload)
        effective = dict(old or {})
        effective.update(data)

        barcode = str(effective.get('barcode') or '').strip()
        if not barcode:
            raise ItemBarcodeError('条码不能为空', 'BARCODE_REQUIRED', 'barcode')
        if len(barcode) > 30:
            raise ItemBarcodeError('条码长度不能超过 30', 'BARCODE_TOO_LONG',
                                   'barcode')
        barcode_type = effective.get('barcode_type') or 'gtin'
        if barcode_type not in _BARCODE_TYPES:
            raise ItemBarcodeError(
                f'未知条码类型: {barcode_type}', 'BARCODE_TYPE_INVALID',
                'barcode_type')
        if 'barcode' in data or 'barcode_type' in data:
            self._validate_code_format(barcode, barcode_type, item)
        if 'barcode' in data:
            data['barcode'] = barcode
        if 'barcode_type' in data:
            data['barcode_type'] = barcode_type

        if data.get('uom_id') is not None:
            self._require_conversion(item['id'], data['uom_id'])
        if data.get('location_id') is not None:
            self._require_store(data['location_id'])
        if 'status' in data and data['status'] not in _STATUSES:
            raise ItemBarcodeError(
                f'未知状态: {data["status"]}', 'BARCODE_STATUS_INVALID',
                'status')
        if 'is_primary' in data:
            data['is_primary'] = 1 if data['is_primary'] else 0
        return data

    def _validate_code_format(self, barcode: str, barcode_type: str,
                              item: Dict[str, Any]) -> None:
        if barcode_type == 'plu':
            if not (barcode.isdigit() and 4 <= len(barcode) <= 5):
                raise ItemBarcodeError(
                    'PLU 必须是 4–5 位纯数字', 'PLU_FORMAT_INVALID', 'barcode')
            if item.get('item_type') != 'goods':
                raise ItemBarcodeError(
                    'PLU 仅适用于实物物料', 'PLU_ITEM_TYPE_INVALID', 'barcode')
            return
        if barcode_type in ('gtin', 'internal'):
            if not barcode.isdigit() or len(barcode) not in _GTIN_LENGTHS:
                raise ItemBarcodeError(
                    'GTIN/店内码必须是 8/12/13/14 位纯数字且校验位正确',
                    'BARCODE_CHECK_DIGIT_INVALID', 'barcode')
            if not _gtin_check_digit_ok(barcode):
                raise ItemBarcodeError(
                    'GTIN/店内码校验位不正确',
                    'BARCODE_CHECK_DIGIT_INVALID', 'barcode')
            if barcode_type == 'internal' and len(barcode) == 13:
                if barcode[0] not in _PLU_PREFIXES and not (
                        barcode[:2].isdigit() and 20 <= int(barcode[:2]) <= 29):
                    raise ItemBarcodeError(
                        '店内码须使用 EAN-13 前缀 2 / 20–29',
                        'INTERNAL_PREFIX_INVALID', 'barcode')

    def _check_conflicts(self, barcode: str, location_id: Any,
                         is_primary: Any, item_id: Any,
                         exclude_id: Any) -> None:
        sql = f"SELECT id FROM {_TABLE} WHERE barcode = ?"
        params = [barcode]
        if location_id is None:
            sql += ' AND location_id IS NULL'
        else:
            sql += ' AND location_id = ?'
            params.append(location_id)
        if exclude_id is not None:
            sql += ' AND id <> ?'
            params.append(exclude_id)
        sql, params = apply_tenant_scope(
            sql, params, _TABLE, data_source=self.ds)
        if self.ds.query(sql, params):
            scope = '全局码' if location_id is None else '该门店'
            raise ItemBarcodeError(
                f'{scope}已存在相同条码: {barcode}',
                'BARCODE_DUPLICATED', 'barcode')

        if is_primary:
            sql = (f"SELECT id FROM {_TABLE}"
                   " WHERE item_id = ? AND is_primary = 1")
            params = [item_id]
            if exclude_id is not None:
                sql += ' AND id <> ?'
                params.append(exclude_id)
            sql, params = apply_tenant_scope(
                sql, params, _TABLE, data_source=self.ds)
            if self.ds.query(sql, params):
                raise ItemBarcodeError(
                    '每个商品至多一个主码', 'BARCODE_PRIMARY_DUPLICATED',
                    'is_primary')

    def _require_item(self, item_id: Any) -> Dict[str, Any]:
        if item_id in (None, ''):
            raise ItemBarcodeError('必须指定商品', 'ITEM_REQUIRED', 'item_id')
        item = self.ds.find_by_id(_ITEM_TABLE, item_id)
        if not item:
            raise ItemBarcodeError(
                f'商品不存在: {item_id}', 'ITEM_NOT_FOUND', 'item_id')
        return item

    def _require_row(self, barcode_id: Any) -> Dict[str, Any]:
        row = self.ds.find_by_id(_TABLE, barcode_id)
        if not row:
            raise ItemBarcodeError(
                f'条码记录不存在: {barcode_id}', 'BARCODE_NOT_FOUND', 'id')
        return row

    def _require_conversion(self, item_id: Any, uom_id: Any) -> None:
        sql, params = apply_tenant_scope(
            'SELECT id FROM item_uom_conversions WHERE item_id = ? AND uom_id = ?'
            ' LIMIT 1', [item_id, uom_id], 'item_uom_conversions',
            data_source=self.ds)
        if not self.ds.query(sql, params):
            raise ItemBarcodeError(
                f'单位 {uom_id} 不在商品 {item_id} 的换算表中（空 = 基本单位）',
                'UOM_NOT_CONVERTIBLE', 'uom_id')

    def _require_store(self, location_id: Any) -> None:
        sql, params = apply_tenant_scope(
            'SELECT id, warehouse_role FROM locations WHERE id = ?',
            [location_id], 'locations', data_source=self.ds)
        rows = self.ds.query(sql, params)
        if not rows:
            raise ItemBarcodeError(
                f'地点不存在: {location_id}', 'LOCATION_NOT_FOUND',
                'location_id')
        if rows[0].get('warehouse_role') != 'store':
            raise ItemBarcodeError(
                f'地点 {location_id} 不是门店（warehouse_role != store）',
                'LOCATION_NOT_STORE', 'location_id')

    # ------------------------------------------------------------------
    # 审计
    # ------------------------------------------------------------------
    def _audit(self, action: str, object_id: Any,
              old_data: Optional[Dict[str, Any]] = None,
              new_data: Optional[Dict[str, Any]] = None) -> None:
        service = self._audit_service or AuditService(self.ds)
        service.log(_OBJECT, object_id, action,
                    old_data=old_data, new_data=new_data)


def _gtin_check_digit_ok(code: str) -> bool:
    """GS1 mod-10 校验（右起 3/1 交替加权）。"""
    body, check = code[:-1], int(code[-1])
    total = 0
    for index, char in enumerate(reversed(body)):
        total += int(char) * (3 if index % 2 == 0 else 1)
    return (10 - total % 10) % 10 == check