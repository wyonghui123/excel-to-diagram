# -*- coding: utf-8 -*-
"""商品门店可售服务（维护 + 可售判定 + 按类目批量生成）

依据: docs/specs/spec-item-master-data-2026-12-13.md
  §4.4 item_listings（字段 / 三态 / 索引）
  §5.1 单一事实矩阵：可售范围真源 = item_listings（F13，不承载价格与库存）
  §5.2 I-14 有效 listing = status='listed' 且 today ∈ [valid_from, valid_to]（空 = 不限）
       I-15 blocked 优先于 listed，block_reason 必填
       I-16 structure_role='model' 的父商品禁止建 listing
       I-17 停售 / 禁售不动库存
       I-18 批量生成按类目 × 门店展开成行，不在表内存规则
  §12.2 T10

硬口径:
  - 本服务不写任何库存 / 价格表（I-17）
  - (item_id, location_id) 为业务键，创建后不可改（改键 = 删旧建新）
  - 门店必须 warehouse_role='store'
"""

from datetime import date, datetime
from typing import Any, Dict, Iterable, List, Optional

from meta.core.audit_service import AuditService
from meta.core.tenant_sql_guard import apply_tenant_scope, tenant_scoped_query

_TABLE = 'item_listings'
_ITEM_TABLE = 'items'
_BARCODE_TABLE = 'item_barcodes'
_OBJECT = 'item_listing'

_STATUSES = frozenset({'listed', 'delisted', 'blocked'})
_SOURCES = frozenset({'manual', 'rule'})
# 允许由调用方写入的列（id/tenant_id/uid/审计列不在内；业务键 item_id/location_id 仅创建时写）
_WRITABLE = frozenset({
    'item_id', 'location_id', 'status', 'valid_from', 'valid_to',
    'source', 'block_reason',
})


class ItemListingError(Exception):
    """可售维护被拒绝。`code` 为对外错误码，`field_name` 指向出错字段。"""

    def __init__(self, message: str, code: str, field_name: str = ''):
        super().__init__(message)
        self.code = code
        self.field_name = field_name


class ItemListingService:
    """商品 × 门店 可售范围维护与判定。注入方式同 ItemBarcodeService。"""

    def __init__(self, data_source, audit_service: Optional[Any] = None):
        self.ds = data_source
        self._audit_service = audit_service

    # ------------------------------------------------------------------
    # 入口：维护
    # ------------------------------------------------------------------
    def create(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """新增可售记录：校验 → 插入 → 审计（单事务）。"""
        payload = self._pick_writable(data)
        item = self._require_item(payload.get('item_id'))
        payload['location_id'] = self._require_store(payload.get('location_id'))
        payload = self._normalize(payload, item)
        if (payload.get('status') or 'listed') == 'listed':
            # I-06：有可售记录的商品必须至少 1 条 active 条码
            self._require_active_barcode(payload['item_id'])
        self._check_scope(payload['item_id'], payload['location_id'],
                          exclude_id=None)

        with self.ds.transaction():
            row_id = self.ds.insert(_TABLE, payload)
            self._audit('CREATE', row_id, new_data=dict(payload))
        return self.ds.find_by_id(_TABLE, row_id) or {}

    def update(self, listing_id: Any, data: Dict[str, Any]) -> Dict[str, Any]:
        """修改可售记录：业务键不可改；禁售必须给原因（I-15）。"""
        old = self._require_row(listing_id)
        payload = self._pick_writable(data)
        for key in ('item_id', 'location_id'):
            if key in payload and payload[key] != old.get(key):
                raise ItemListingError(
                    '商品与门店为可售记录的业务键，不可修改；请停用后重建',
                    'LISTING_SCOPE_IMMUTABLE', key)
            payload.pop(key, None)
        if not payload:
            return old
        item = self._require_item(old['item_id'])
        payload = self._normalize(payload, item, old=old)
        if (payload.get('status') or old.get('status')) == 'listed':
            # I-06：转为 / 保持 listed 时必须有 active 条码
            self._require_active_barcode(old['item_id'])

        with self.ds.transaction():
            self.ds.update(_TABLE, listing_id, payload)
            self._audit('UPDATE', listing_id, old_data=old, new_data=payload)
        return self.ds.find_by_id(_TABLE, listing_id) or {}

    def deactivate(self, listing_id: Any, block_reason: Optional[str] = None) -> Dict[str, Any]:
        """停售（不物理删除）：status → delisted；不动库存（I-17）。"""
        old = self._require_row(listing_id)
        if old.get('status') == 'delisted':
            return old
        payload: Dict[str, Any] = {'status': 'delisted'}
        if block_reason is not None:
            payload['block_reason'] = block_reason
        with self.ds.transaction():
            self.ds.update(_TABLE, listing_id, payload)
            self._audit('UPDATE', listing_id, old_data=old, new_data=payload)
        return self.ds.find_by_id(_TABLE, listing_id) or {}

    def block(self, listing_id: Any, reason: str) -> Dict[str, Any]:
        """禁售：status → blocked，原因必填（I-15）。"""
        reason = str(reason or '').strip()
        if not reason:
            raise ItemListingError('禁售必须填写禁售原因', 'BLOCK_REASON_REQUIRED',
                                   'block_reason')
        old = self._require_row(listing_id)
        payload = {'status': 'blocked', 'block_reason': reason}
        with self.ds.transaction():
            self.ds.update(_TABLE, listing_id, payload)
            self._audit('UPDATE', listing_id, old_data=old, new_data=payload)
        return self.ds.find_by_id(_TABLE, listing_id) or {}

    # ------------------------------------------------------------------
    # 判定：可售（POS 开单前调用）
    # ------------------------------------------------------------------
    def is_sellable(self, item_id: Any, location_id: Any,
                    on_date: Any = None) -> Dict[str, Any]:
        """返回 {sellable, reason, listing_id, status, block_reason}。

        NO_LISTING / BLOCKED / DELISTED / OUT_OF_WINDOW / ITEM_INACTIVE /
        ITEM_NOT_FOUND / NOT_STORE 均可开单前直接展示；不抛错（POS 判活路径）。
        """
        on_value = self._date_key(on_date) or date.today().isoformat()
        item = self.ds.find_by_id(_ITEM_TABLE, item_id)
        if not item:
            return self._not_sellable(None, 'ITEM_NOT_FOUND')
        location = self._find_location(location_id)
        if not location:
            return self._not_sellable(None, 'LOCATION_NOT_FOUND')
        if location.get('warehouse_role') != 'store':
            return self._not_sellable(None, 'NOT_STORE')

        row = self._find_scope(item_id, location_id)
        if not row:
            return self._not_sellable(None, 'NO_LISTING')
        result = {
            'sellable': False,
            'reason': None,
            'listing_id': row.get('id'),
            'status': row.get('status'),
            'block_reason': row.get('block_reason'),
        }
        if row.get('status') == 'blocked':
            result['reason'] = 'BLOCKED'
            return result
        if row.get('status') != 'listed':
            result['reason'] = 'DELISTED'
            return result
        if not self._in_window(row, on_value):
            result['reason'] = 'OUT_OF_WINDOW'
            return result
        # I-36：listing 与商品主状态取交集——商品停用即便 listed 也不可卖
        if item.get('status') != 'active':
            result['reason'] = 'ITEM_INACTIVE'
            return result
        result['sellable'] = True
        return result

    def list_for_item(self, item_id: Any) -> List[Dict[str, Any]]:
        """某商品的全部门店可售记录（按门店升序）。"""
        sql = f"SELECT * FROM {_TABLE} WHERE item_id = ? ORDER BY location_id ASC"
        sql, params = apply_tenant_scope(sql, [item_id], _TABLE,
                                         data_source=self.ds)
        return self.ds.query(sql, params)

    # ------------------------------------------------------------------
    # 批量生成（I-18：按类目 × 门店展开成行）
    # ------------------------------------------------------------------
    def batch_generate(self, item_group_ids: Iterable[Any],
                       location_ids: Iterable[Any],
                       valid_from: Any = None,
                       valid_to: Any = None) -> Dict[str, int]:
        """按类目 × 门店展开为 listed 行；已存在的 (item, location) 跳过。

        只纳入 status='active' 且 structure_role != 'model' 的商品（I-16）。
        返回 {'created': n, 'skipped': m}；不覆盖既有行（含 blocked / delisted）。
        """
        groups = [g for g in (item_group_ids or []) if g not in (None, '')]
        stores = [loc for loc in (location_ids or []) if loc not in (None, '')]
        if not groups or not stores:
            raise ItemListingError('必须指定类目与门店', 'LISTING_BATCH_SCOPE_REQUIRED')
        start = self._date_key(valid_from)
        end = self._date_key(valid_to)
        if start and end and end < start:
            raise ItemListingError('生效结束不能早于生效开始',
                                   'LISTING_WINDOW_INVALID', 'valid_to')
        for location_id in stores:
            self._require_store(location_id)

        items = self._active_items(groups)
        created = 0
        skipped = 0
        with self.ds.transaction():
            for item in items:
                # I-06：无 active 条码的商品不生成可售行（整行跳过）
                if self._has_active_barcode(item['id']) is False:
                    skipped += len(stores)
                    continue
                for location_id in stores:
                    if self._find_scope(item['id'], location_id):
                        skipped += 1
                        continue
                    payload = {
                        'item_id': item['id'],
                        'location_id': location_id,
                        'status': 'listed',
                        'source': 'rule',
                        'valid_from': start,
                        'valid_to': end,
                    }
                    row_id = self.ds.insert(_TABLE, payload)
                    self._audit('CREATE', row_id, new_data=dict(payload))
                    created += 1
        return {'created': created, 'skipped': skipped}

    # ------------------------------------------------------------------
    # 校验
    # ------------------------------------------------------------------
    def _pick_writable(self, data: Dict[str, Any]) -> Dict[str, Any]:
        return {k: v for k, v in (data or {}).items() if k in _WRITABLE}

    def _normalize(self, payload: Dict[str, Any], item: Dict[str, Any],
                   old: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """校验并规范化本次提交的列；未提交的列不参与校验、不回写。"""
        data = dict(payload)
        effective = dict(old or {})
        effective.update(data)

        status = effective.get('status') or 'listed'
        if status not in _STATUSES:
            raise ItemListingError(
                f'未知可售状态: {effective.get("status")}', 'LISTING_STATUS_INVALID',
                'status')
        if status == 'blocked':
            reason = str(effective.get('block_reason') or '').strip()
            if not reason:
                raise ItemListingError('禁售必须填写禁售原因',
                                       'BLOCK_REASON_REQUIRED', 'block_reason')

        source = effective.get('source') or 'manual'
        if source not in _SOURCES:
            raise ItemListingError(
                f'未知来源: {source}', 'LISTING_SOURCE_INVALID', 'source')
        if 'source' in data:
            data['source'] = source

        start = self._date_key(effective.get('valid_from'))
        end = self._date_key(effective.get('valid_to'))
        if start and end and end < start:
            raise ItemListingError('生效结束不能早于生效开始',
                                   'LISTING_WINDOW_INVALID', 'valid_to')
        for key, value in (('valid_from', start), ('valid_to', end)):
            if key in data:
                data[key] = value

        return data

    def _check_scope(self, item_id: Any, location_id: Any, exclude_id: Any) -> None:
        sql = (f"SELECT id FROM {_TABLE} WHERE item_id = ? AND location_id = ?")
        params = [item_id, location_id]
        if exclude_id is not None:
            sql += ' AND id <> ?'
            params.append(exclude_id)
        sql, params = apply_tenant_scope(sql, params, _TABLE, data_source=self.ds)
        if self.ds.query(sql, params):
            raise ItemListingError(
                f'商品 {item_id} 在门店 {location_id} 已有可售记录',
                'LISTING_DUPLICATED', 'location_id')

    def _require_item(self, item_id: Any) -> Dict[str, Any]:
        if item_id in (None, ''):
            raise ItemListingError('必须指定商品', 'ITEM_REQUIRED', 'item_id')
        item = self.ds.find_by_id(_ITEM_TABLE, item_id)
        if not item:
            raise ItemListingError(
                f'商品不存在: {item_id}', 'ITEM_NOT_FOUND', 'item_id')
        # I-16：父商品（结构模型）禁止建 listing，变体各自建
        if item.get('structure_role') == 'model':
            raise ItemListingError(
                f'父商品 {item_id} 不允许建可售记录；请对变体分别建',
                'LISTING_MODEL_FORBIDDEN', 'item_id')
        return item

    def _has_active_barcode(self, item_id: Any) -> Optional[bool]:
        """商品是否有 active 条码（I-06）。

        返回 True / False；查询失败或缺表返回 None（fail-open，不阻断写入）。
        """
        sql = (f"SELECT id FROM {_BARCODE_TABLE}"
               " WHERE item_id = ? AND status = 'active' LIMIT 1")
        sql, params = apply_tenant_scope(sql, [item_id], _BARCODE_TABLE,
                                         data_source=self.ds)
        try:
            return bool(self.ds.query(sql, params))
        except Exception:  # 缺表 / 查询异常 → 交由条码自身守卫负责
            return None

    def _require_active_barcode(self, item_id: Any) -> None:
        if self._has_active_barcode(item_id) is False:
            raise ItemListingError(
                f'商品 {item_id} 没有任何有效条码，不能建立可售记录（I-06）；'
                '请先在商品条码页维护至少一条 active 条码',
                'LISTING_BARCODE_REQUIRED', 'item_id')

    def _require_store(self, location_id: Any) -> Any:
        if location_id in (None, ''):
            raise ItemListingError('必须指定门店', 'LOCATION_REQUIRED', 'location_id')
        row = self._find_location(location_id)
        if not row:
            raise ItemListingError(
                f'地点不存在: {location_id}', 'LOCATION_NOT_FOUND', 'location_id')
        if row.get('warehouse_role') != 'store':
            raise ItemListingError(
                f'地点 {location_id} 不是门店（warehouse_role != store）',
                'LOCATION_NOT_STORE', 'location_id')
        return location_id

    def _require_row(self, listing_id: Any) -> Dict[str, Any]:
        row = self.ds.find_by_id(_TABLE, listing_id)
        if not row:
            raise ItemListingError(
                f'可售记录不存在: {listing_id}', 'LISTING_NOT_FOUND', 'id')
        return row

    def _find_location(self, location_id: Any) -> Optional[Dict[str, Any]]:
        if location_id in (None, ''):
            return None
        rows = tenant_scoped_query(
            self.ds,
            'SELECT id, warehouse_role FROM locations WHERE id = ?',
            [location_id])
        return rows[0] if rows else None

    def _find_scope(self, item_id: Any, location_id: Any) -> Optional[Dict[str, Any]]:
        sql = f"SELECT * FROM {_TABLE} WHERE item_id = ? AND location_id = ?"
        sql, params = apply_tenant_scope(sql, [item_id, location_id], _TABLE,
                                         data_source=self.ds)
        rows = self.ds.query(sql, params)
        return rows[0] if rows else None

    def _active_items(self, item_group_ids: List[Any]) -> List[Dict[str, Any]]:
        placeholders = ', '.join('?' for _ in item_group_ids)
        sql = (f"SELECT id, status, structure_role FROM {_ITEM_TABLE}"
               f" WHERE item_group_id IN ({placeholders})"
               " AND status = 'active'"
               " AND (structure_role IS NULL OR structure_role <> 'model')"
               " ORDER BY id ASC")
        sql, params = apply_tenant_scope(sql, list(item_group_ids), _ITEM_TABLE,
                                         data_source=self.ds)
        return self.ds.query(sql, params)

    # ------------------------------------------------------------------
    # 日期 / 结果
    # ------------------------------------------------------------------
    @staticmethod
    def _date_key(value: Any) -> Optional[str]:
        """统一为 'YYYY-MM-DD'；空值返回 None，非法格式报错。"""
        if value in (None, ''):
            return None
        if isinstance(value, datetime):
            return value.date().isoformat()
        if isinstance(value, date):
            return value.isoformat()
        text = str(value).strip()
        if len(text) >= 10:
            text = text[:10]
        try:
            datetime.strptime(text, '%Y-%m-%d')
        except ValueError as exc:
            raise ItemListingError(
                f'日期格式非法: {value}', 'LISTING_DATE_INVALID') from exc
        return text

    @staticmethod
    def _in_window(row: Dict[str, Any], on_value: str) -> bool:
        start = str(row.get('valid_from') or '')[:10]
        end = str(row.get('valid_to') or '')[:10]
        if start and on_value < start:
            return False
        if end and on_value > end:
            return False
        return True

    @staticmethod
    def _not_sellable(listing_id: Any, reason: str) -> Dict[str, Any]:
        return {'sellable': False, 'reason': reason, 'listing_id': listing_id,
                'status': None, 'block_reason': None}

    # ------------------------------------------------------------------
    # 审计
    # ------------------------------------------------------------------
    def _audit(self, action: str, object_id: Any,
               old_data: Optional[Dict[str, Any]] = None,
               new_data: Optional[Dict[str, Any]] = None) -> None:
        service = self._audit_service or AuditService(self.ds)
        service.log(_OBJECT, object_id, action,
                    old_data=old_data, new_data=new_data)