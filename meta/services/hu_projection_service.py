# -*- coding: utf-8 -*-
"""HU 投影重建（FR-024）。

口径（spec §9.3.3 / FR-024 / NFR-008）：
  · 以 hu_transactions 事件账为唯一真源，重放得到 handling_units 的
    status / parent_hu_id / root_hu_id / location_id 与结构性内容行
    （content_type='hu' 子箱行、带 serial_id 的物料行）；
  · 冲销采用「跳过被冲销原事件 + 反向应用 reverse 事件」的折叠策略，
    与写路径的补偿事件（unseal/seal/move 等）天然幂等；
  · 事件账对 qty 型 pack / consolidate / split / clone 的内容不可无损还原，
    因此这些行保持快照、不做删除，只在结构可达时补齐缺失行；
  · dry_run 只输出差异不落库；写路径失败时以「事件已提交、投影待修复」
    为合法中间态，由本服务收敛。
"""
from meta.core.metadata_resolver import MetadataResolver

import logging
from typing import Any, Dict, List, Optional, Set
from meta.core.coercion import as_int
from meta.core.tenant_sql_guard import tenant_scoped_execute, tenant_scoped_query

logger = logging.getLogger(__name__)

HU_TABLE = MetadataResolver.table_name('handling_unit', 'handling_units')
ITEM_TABLE = MetadataResolver.table_name('handling_unit_item', 'handling_unit_items')
TX_TABLE = MetadataResolver.table_name('hu_transaction', 'hu_transactions')
SERIAL_TABLE = MetadataResolver.table_name('serial_number', 'serial_numbers')

#: 会改变结构投影（子箱/序列行、父子关系）的事件类型
STRUCTURAL_TXN = ('pack', 'unpack', 'consolidate', 'split', 'void')
#: 会改变状态或库位的事件类型（用于判断该箱是否具备可重放覆盖）
STATE_TXN = ('create', 'seal', 'unseal', 'ship', 'move', 'reuse', 'void')
#: 可由重建回写的 handling_units 列
HU_FIELDS = ('status', 'sealed_at', 'shipped_at', 'voided_at',
             'parent_hu_id', 'root_hu_id', 'location_id')


def _same(left: Any, right: Any) -> bool:
    return as_int(left) == as_int(right)


class _HuState:
    """单个容器的事件折叠中间态（None 表示「无事件覆盖，保持快照」）。"""

    def __init__(self, hu: Dict[str, Any]):
        self.hu_id = int(hu['id'])
        self.hu_no = hu.get('hu_no')
        self.baseline = hu
        self.status: Optional[str] = None
        self.has_status_event = False
        self.parent: Any = None
        self.parent_touched = False
        self.location: Any = hu.get('location_id')
        self.location_touched = False
        self.sealed_at: Any = hu.get('sealed_at')
        self.shipped_at: Any = hu.get('shipped_at')
        self.voided_at: Any = hu.get('voided_at')
        self.coverage = False
        self.last_event_id = as_int(hu.get('last_event_id')) or 0
        self.add_serials: Dict[int, Dict[str, Any]] = {}
        self.del_serials: Set[int] = set()
        self.add_children: Dict[int, Dict[str, Any]] = {}
        self.del_children: Set[int] = set()

    # -- 结构投影 ------------------------------------------------------
    def add_serial(self, serial_id: Any, event: Dict[str, Any]) -> None:
        sid = as_int(serial_id)
        if sid is None:
            return
        self.del_serials.discard(sid)
        self.add_serials[sid] = event
        self.coverage = True

    def remove_serial(self, serial_id: Any) -> None:
        sid = as_int(serial_id)
        if sid is None:
            return
        self.add_serials.pop(sid, None)
        self.del_serials.add(sid)
        self.coverage = True

    def add_child(self, child_id: Any, event: Dict[str, Any]) -> None:
        cid = as_int(child_id)
        if cid is None:
            return
        self.del_children.discard(cid)
        self.add_children[cid] = event
        self.coverage = True

    def remove_child(self, child_id: Any) -> None:
        cid = as_int(child_id)
        if cid is None:
            return
        self.add_children.pop(cid, None)
        self.del_children.add(cid)
        self.coverage = True


class HuProjectionService:
    """事件账 → 投影重建（只读重放 + 可选落库）。"""

    def __init__(self, ds):
        self.ds = ds

    # ------------------------------------------------------------------
    # 对外入口
    # ------------------------------------------------------------------
    def rebuild_hu_projection(self, hu_id: Any = None, org_id: Any = None,
                              dry_run: bool = False) -> Dict[str, Any]:
        hus = self._load_hus(hu_id, org_id)
        if not hus:
            return {'checked': 0, 'different': 0, 'updated': 0,
                    'inserted': 0, 'deleted': 0, 'diffs': [],
                    'dry_run': bool(dry_run)}
        states = {int(hu['id']): _HuState(hu) for hu in hus}
        events = self._load_events(hu_id, org_id)
        self._replay(events, states)
        roots = self._resolve_roots(states)
        diffs = self._collect_diffs(states, roots)
        diffs.extend(self._collect_item_diffs(states))
        result = {'checked': len(hus), 'different': len({d['hu_id'] for d in diffs}),
                  'updated': 0, 'inserted': 0, 'deleted': 0,
                  'diffs': diffs, 'dry_run': bool(dry_run)}
        if dry_run:
            return result
        result.update(self._apply(states, roots, diffs))
        return result

    # ------------------------------------------------------------------
    # 读取
    # ------------------------------------------------------------------
    def _load_hus(self, hu_id: Any, org_id: Any) -> List[Dict[str, Any]]:
        sql = 'SELECT * FROM %s WHERE 1 = 1' % HU_TABLE
        params: List[Any] = []
        if hu_id is not None:
            sql += ' AND id = ?'
            params.append(hu_id)
        if org_id is not None:
            sql += ' AND org_id = ?'
            params.append(org_id)
        return tenant_scoped_query(self.ds, sql + ' ORDER BY id', params)

    def _load_events(self, hu_id: Any, org_id: Any) -> List[Dict[str, Any]]:
        table_ready = tenant_scoped_query(self.ds, 
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?",
            [TX_TABLE])
        if not table_ready:
            return []
        if hu_id is not None:
            return tenant_scoped_query(self.ds, 
                'SELECT * FROM %s WHERE hu_id = ? OR child_hu_id = ? ORDER BY id'
                % TX_TABLE, [hu_id, hu_id])
        if org_id is not None:
            return tenant_scoped_query(self.ds, 
                'SELECT * FROM %s WHERE hu_id IN (SELECT id FROM %s WHERE org_id = ?) '
                'OR child_hu_id IN (SELECT id FROM %s WHERE org_id = ?) ORDER BY id'
                % (TX_TABLE, HU_TABLE, HU_TABLE), [org_id, org_id])
        return tenant_scoped_query(self.ds, 'SELECT * FROM %s ORDER BY id' % TX_TABLE, [])

    # ------------------------------------------------------------------
    # 事件折叠
    # ------------------------------------------------------------------
    def _replay(self, events: List[Dict[str, Any]],
                states: Dict[int, _HuState]) -> None:
        by_id = {as_int(e.get('id')): e for e in events}
        rev_origin: Dict[int, int] = {}
        reversed_ids: Set[int] = set()
        for event in events:
            rev = as_int(event.get('reversal_of_hu_transaction_id'))
            if rev is None or rev < 0:
                continue
            rev_origin[rev] = as_int(event.get('id'))
            reversed_ids.add(as_int(event.get('id')))
        for event in events:
            event_id = as_int(event.get('id'))
            if event_id in reversed_ids:
                continue  # 已被冲销，交给 reverse 事件反向应用
            if str(event.get('txn_type')) == 'reverse':
                origin = by_id.get(rev_origin.get(event_id))
                if origin is not None:
                    self._apply_reverse(origin, event, states)
                continue
            self._apply_forward(event, states)

    def _apply_forward(self, event: Dict[str, Any],
                       states: Dict[int, _HuState]) -> None:
        hu_id = as_int(event.get('hu_id'))
        state = states.get(hu_id)
        if state is None:
            child_id = as_int(event.get('child_hu_id'))
            state = states.get(child_id) if child_id is not None else None
        txn = str(event.get('txn_type') or '')
        if state is not None:
            state.last_event_id = max(state.last_event_id, as_int(event.get('id')) or 0)
        if txn == 'create':
            if state is None:
                return
            state.has_status_event = True
            state.status = 'open'
            state.sealed_at = None
            state.shipped_at = None
            state.voided_at = None
            return
        if txn == 'pack':
            if state is None:
                return
            child_id = as_int(event.get('child_hu_id'))
            serial_id = as_int(event.get('serial_id'))
            if child_id is not None:
                state.add_child(child_id, event)
                self._link_child(states, child_id, hu_id)
            elif serial_id is not None:
                state.add_serial(serial_id, event)
            else:
                state.coverage = True
            return
        if txn == 'unpack':
            if state is None:
                return
            child_id = as_int(event.get('child_hu_id'))
            serial_id = as_int(event.get('serial_id'))
            if child_id is not None:
                state.remove_child(child_id)
                self._link_child(states, child_id, None)
            elif serial_id is not None:
                state.remove_serial(serial_id)
            else:
                state.coverage = True
            return
        if txn in ('consolidate', 'split'):
            target_id = as_int(event.get('to_hu_id')) or hu_id
            target = states.get(target_id)
            source = states.get(as_int(event.get('from_hu_id')))
            child_id = as_int(event.get('child_hu_id'))
            serial_id = as_int(event.get('serial_id'))
            if target is not None:
                if child_id is not None:
                    target.add_child(child_id, event)
                elif serial_id is not None:
                    target.add_serial(serial_id, event)
                else:
                    target.coverage = True
            if source is not None:
                if child_id is not None:
                    source.remove_child(child_id)
                elif serial_id is not None:
                    source.remove_serial(serial_id)
                else:
                    source.coverage = True
            if child_id is not None:
                self._link_child(states, child_id, target_id)
            return
        if state is None:
            return
        if txn == 'move':
            state.location_touched = True
            state.location = event.get('to_location_id')
            return
        if txn == 'seal':
            state.has_status_event = True
            state.status = 'sealed'
            state.sealed_at = event.get('txn_at')
            if event.get('to_location_id') is not None:
                state.location_touched = True
                state.location = event.get('to_location_id')
            return
        if txn == 'unseal':
            state.has_status_event = True
            state.status = 'open'
            state.sealed_at = None
            return
        if txn == 'ship':
            state.has_status_event = True
            state.location_touched = True
            state.location = None
            if '在途' in str(event.get('remark') or ''):
                state.status = 'in_transit'
                state.shipped_at = None
            else:
                state.status = 'shipped'
                state.shipped_at = event.get('txn_at')
            return
        if txn == 'reuse':
            state.has_status_event = True
            state.status = 'open'
            state.sealed_at = None
            state.shipped_at = None
            return
        if txn == 'void':
            state.has_status_event = True
            state.status = 'void'
            state.voided_at = event.get('txn_at')
            return

    def _apply_reverse(self, origin: Dict[str, Any], reverse: Dict[str, Any],
                       states: Dict[int, _HuState]) -> None:
        txn = str(origin.get('txn_type') or '')
        hu_id = as_int(origin.get('hu_id'))
        state = states.get(hu_id)
        if txn == 'pack':
            if state is None:
                return
            child_id = as_int(origin.get('child_hu_id'))
            serial_id = as_int(origin.get('serial_id'))
            if child_id is not None:
                state.remove_child(child_id)
                self._link_child(states, child_id, None)
            elif serial_id is not None:
                state.remove_serial(serial_id)
            else:
                state.coverage = True
            return
        if state is None:
            return
        if txn == 'seal':
            state.has_status_event = True
            state.status = 'open'
            state.sealed_at = None
        elif txn == 'unseal':
            state.has_status_event = True
            state.status = 'sealed'
            state.sealed_at = reverse.get('txn_at')
        elif txn == 'ship':
            state.has_status_event = True
            state.status = 'sealed'
            state.shipped_at = None
            state.location_touched = True
            state.location = origin.get('from_location_id')
        elif txn == 'move':
            state.location_touched = True
            state.location = origin.get('from_location_id')
        elif txn == 'create':
            state.has_status_event = True
            state.status = 'void'
            state.voided_at = reverse.get('txn_at')

    @staticmethod
    def _link_child(states: Dict[int, _HuState], child_id: int,
                    parent_id: Optional[int]) -> None:
        child = states.get(child_id)
        if child is None:
            return
        child.parent_touched = True
        child.parent = parent_id

    # ------------------------------------------------------------------
    # 期望值 / 差异
    # ------------------------------------------------------------------
    @staticmethod
    def _resolve_roots(states: Dict[int, _HuState]) -> Dict[int, Any]:
        """沿父链求冗余根；父链超出作用域时返回 None（不产生差异）。"""
        roots: Dict[int, Any] = {}

        def walk(hu_id: int, seen: Set[int]) -> Optional[int]:
            if hu_id in seen:
                return None
            state = states.get(hu_id)
            if state is None:
                return None
            if not state.parent_touched:
                return as_int(state.baseline.get('root_hu_id')) or hu_id
            parent = as_int(state.parent)
            if parent is None:
                return hu_id
            return walk(parent, seen | {hu_id})

        for hu_id, state in states.items():
            if not state.parent_touched:
                continue
            root = walk(hu_id, set())
            if root is not None:
                roots[hu_id] = root
        return roots

    def _collect_diffs(self, states: Dict[int, _HuState],
                       roots: Dict[int, Any]) -> List[Dict[str, Any]]:
        diffs: List[Dict[str, Any]] = []
        for hu_id in sorted(states):
            state = states[hu_id]
            base = state.baseline
            if state.has_status_event and state.status is not None \
                    and state.status != base.get('status'):
                diffs.append(self._diff(state, 'status', base.get('status'), state.status))
            if state.has_status_event:
                for field, expected in (
                        ('sealed_at', state.sealed_at),
                        ('shipped_at', state.shipped_at),
                        ('voided_at', state.voided_at)):
                    if (expected or None) != (base.get(field) or None):
                        diffs.append(self._diff(state, field, base.get(field), expected))
            if state.parent_touched and not _same(state.parent, base.get('parent_hu_id')):
                diffs.append(self._diff(state, 'parent_hu_id',
                                        base.get('parent_hu_id'), state.parent))
            if hu_id in roots and not _same(roots[hu_id], base.get('root_hu_id')):
                diffs.append(self._diff(state, 'root_hu_id',
                                        base.get('root_hu_id'), roots[hu_id]))
            if state.location_touched and not _same(state.location, base.get('location_id')):
                diffs.append(self._diff(state, 'location_id',
                                        base.get('location_id'), state.location))
        return diffs

    @staticmethod
    def _diff(state: _HuState, field: str, current: Any, expected: Any) -> Dict[str, Any]:
        return {'hu_id': state.hu_id, 'hu_no': state.hu_no,
                'field': field, 'current': current, 'expected': expected}

    def _collect_item_diffs(self, states: Dict[int, _HuState]) -> List[Dict[str, Any]]:
        """结构内容行差异：只报告可精确重放的子箱/序列行。"""
        diffs: List[Dict[str, Any]] = []
        for hu_id in sorted(states):
            state = states[hu_id]
            if not state.coverage:
                continue
            for serial_id in sorted(state.del_serials):
                if self._item_exists(hu_id, 'serial_id', serial_id):
                    diffs.append(self._diff(state, 'item_delete:serial',
                                            serial_id, None))
            for child_id in sorted(state.del_children):
                if self._item_exists(hu_id, 'child_hu_id', child_id):
                    diffs.append(self._diff(state, 'item_delete:child',
                                            child_id, None))
            for serial_id in sorted(state.add_serials):
                if not self._item_exists(hu_id, 'serial_id', serial_id):
                    diffs.append(self._diff(state, 'item_insert:serial',
                                            None, serial_id))
            for child_id in sorted(state.add_children):
                if not self._item_exists(hu_id, 'child_hu_id', child_id):
                    diffs.append(self._diff(state, 'item_insert:child',
                                            None, child_id))
        return diffs

    # ------------------------------------------------------------------
    # 落库
    # ------------------------------------------------------------------
    def _apply(self, states: Dict[int, _HuState], roots: Dict[int, Any],
               diffs: List[Dict[str, Any]]) -> Dict[str, Any]:
        updated = inserted = deleted = 0
        updates: Dict[int, Dict[str, Any]] = {}
        for diff in diffs:
            if diff['field'] in HU_FIELDS:
                updates.setdefault(diff['hu_id'], {})[diff['field']] = diff['expected']
        with self.ds.transaction():
            for hu_id in sorted(states):
                state = states[hu_id]
                row = dict(updates.get(hu_id) or {})
                if state.last_event_id > (as_int(
                        state.baseline.get('last_event_id')) or 0):
                    row['last_event_id'] = state.last_event_id
                if row:
                    updated += 1
                    self._update_hu(hu_id, row)
                added, removed = self._sync_items(state)
                inserted += added
                deleted += removed
        return {'updated': updated, 'inserted': inserted, 'deleted': deleted}

    def _update_hu(self, hu_id: int, values: Dict[str, Any]) -> None:
        columns = [key for key in values if key not in ('id',)]
        if not columns:
            return
        sql = 'UPDATE %s SET %s WHERE id = ?' % (
            HU_TABLE, ', '.join('%s = ?' % col for col in columns))
        tenant_scoped_execute(self.ds, sql, [values[col] for col in columns] + [hu_id])

    def _sync_items(self, state: _HuState) -> tuple:
        if not state.coverage:
            return 0, 0
        deleted = 0
        for serial_id in sorted(state.del_serials):
            if self._item_exists(state.hu_id, 'serial_id', serial_id):
                deleted += 1
            tenant_scoped_execute(self.ds, 
                'DELETE FROM %s WHERE hu_id = ? AND serial_id = ?' % ITEM_TABLE,
                [state.hu_id, serial_id])
        for child_id in sorted(state.del_children):
            if self._item_exists(state.hu_id, 'child_hu_id', child_id):
                deleted += 1
            tenant_scoped_execute(self.ds, 
                'DELETE FROM %s WHERE hu_id = ? AND child_hu_id = ?' % ITEM_TABLE,
                [state.hu_id, child_id])
        inserted = 0
        for serial_id, event in sorted(state.add_serials.items()):
            if self._item_exists(state.hu_id, 'serial_id', serial_id):
                continue
            serial = self._serial_row(serial_id)
            self._insert_item({
                'hu_id': state.hu_id, 'content_type': 'material',
                'item_id': serial.get('item_id') if serial else None,
                'batch_id': serial.get('batch_id') if serial else None,
                'serial_id': serial_id, 'child_hu_id': None, 'qty': 1.0,
                'uom_id': None, 'created_at': event.get('txn_at'),
            })
            inserted += 1
        for child_id, event in sorted(state.add_children.items()):
            if self._item_exists(state.hu_id, 'child_hu_id', child_id):
                continue
            self._insert_item({
                'hu_id': state.hu_id, 'content_type': 'hu',
                'item_id': None, 'batch_id': None, 'serial_id': None,
                'child_hu_id': child_id, 'qty': 0, 'uom_id': None,
                'created_at': event.get('txn_at'),
            })
            inserted += 1
        return inserted, deleted

    def _item_exists(self, hu_id: int, column: str, value: int) -> bool:
        rows = tenant_scoped_query(self.ds, 
            'SELECT id FROM %s WHERE hu_id = ? AND %s = ? LIMIT 1'
            % (ITEM_TABLE, column), [hu_id, value])
        return bool(rows)

    def _serial_row(self, serial_id: int) -> Optional[Dict[str, Any]]:
        try:
            rows = tenant_scoped_query(self.ds, 
                'SELECT id, item_id, batch_id FROM %s WHERE id = ?' % SERIAL_TABLE,
                [serial_id])
        except Exception:  # noqa: BLE001 - 缺表时按空处理
            return None
        return rows[0] if rows else None

    def _insert_item(self, values: Dict[str, Any]) -> None:
        columns = [key for key in values]
        sql = 'INSERT INTO %s (%s) VALUES (%s)' % (
            ITEM_TABLE, ', '.join(columns), ', '.join('?' for _ in columns))
        tenant_scoped_execute(self.ds, sql, [values[col] for col in columns])


def rebuild_hu_projection(ds, hu_id: Any = None, org_id: Any = None,
                          dry_run: bool = False) -> Dict[str, Any]:
    """模块级便捷入口（CLI / 运维脚本复用）。"""
    return HuProjectionService(ds).rebuild_hu_projection(
        hu_id=hu_id, org_id=org_id, dry_run=dry_run)