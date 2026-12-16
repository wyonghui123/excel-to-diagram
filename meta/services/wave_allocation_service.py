# -*- coding: utf-8 -*-
"""波次分配服务（B1）：需求行 → 预留 → 拣货任务。

依据:
  - docs/specs/spec-wms-work-execution-impl-2026-11-23.md §2.5 / SOT-E6 / SOT-E8
  - docs/specs/tasks-wms-work-execution-2026-11-25.md B1（走势 §2.3 研究结论）

口径:
  · 分配结果唯一落点 = `inventory_reservation.wave_line_id`（SOT-E6）；
    `wave_line` 不存分配量，分配进度读时聚合。
  · `allocate` 只写预留与任务：不写库存事务、不改 `wave.status`。
  · 去重键 `(doc_type, doc_id, line_id, event_key)` → `task.origin_key`；
    重复 allocate 只补足缺口，不重复建任务。
  · 波次任务不得写 `task.doc_ref`（EX-17）；来源经预留追溯。
  · 选货策略（研究 §2.3）：内建 `fefo / fifo / lifo`，不建策略表。
"""
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional

from meta.core import stocking_type_policy
from meta.core.meta_repository import MetaRepository
from meta.core.batch_eligibility import (
    QUALITY_UNRESTRICTED, expiry_clause, quality_clause, resolve_sort,
)
from meta.core.tenant_sql_guard import tenant_condition
from meta.core.inventory_errors import InventoryError
from meta.services.inventory_reservation_service import (
    InventoryReservationService,
)
from meta.services.stock_availability_service import pickable_balance_predicate
from meta.core.coercion import as_int, as_float

FEATURE_FLAG = 'ENABLE_WMS_WORK_EXECUTION'
TASK_KIND_PICK = 'wms_pick'
TASK_TYPE = 'story'
DEMAND_WAVE_LINE = 'wave_line'
ALLOCATABLE_STATUSES = ('released', 'in_progress')
POLICIES = ('fefo', 'fifo', 'lifo', 'lefo', 'qty_desc', 'qty_asc',
            'location_seq')
#: 数量优先策略（其主排序即数量，不再叠加 prefer_full_hu / clear_location）
QTY_POLICIES = ('qty_desc', 'qty_asc')
DEFAULT_POLICY = 'fefo'
#: 计入「已分配」的预留状态（cancelled / expired 不占需求）
OCCUPYING_STATUSES = ('open', 'partially_fulfilled', 'fulfilled', 'closed')

DEFAULT_TO_LOCATION_REQUIRED = 'WAVE_TO_LOCATION_REQUIRED'
WAVE_TO_LOCATION_SAME = 'WAVE_TO_LOCATION_SAME'
WAVE_STATUS_INVALID = 'WAVE_STATUS_INVALID'
WAVE_NOT_FOUND = 'WAVE_NOT_FOUND'
WAVE_ORG_REQUIRED = 'WAVE_ORG_REQUIRED'
WAVE_ITEM_UOM_MISSING = 'WAVE_ITEM_UOM_MISSING'
WAVE_POLICY_INVALID = 'WAVE_POLICY_INVALID'
#: P3-3：批次管理物料的候选余额无批且选批失败
WAVE_BATCH_ALLOCATION_FAILED = 'WAVE_BATCH_ALLOCATION_FAILED'
#: P3-A：缺口原因——保质期窗口过滤掉全部候选 / 无可拣余额
WAVE_SHELF_LIFE_FILTERED = 'WAVE_SHELF_LIFE_FILTERED'
WAVE_NO_AVAILABLE_BALANCE = 'WAVE_NO_AVAILABLE_BALANCE'


def _to_int(value: Any) -> int:
    return as_int(value, default=0)


def _num(value: Any) -> float:
    return as_float(value, default=0.0)


class WaveAllocationService:
    """把波次需求行按策略分配为预留 + 拣货任务。"""

    def __init__(self, data_source, reservation_service=None):
        self.ds = data_source
        self.reservations = reservation_service \
            or InventoryReservationService(data_source)

    # ------------------------------------------------------------------
    # 入口
    # ------------------------------------------------------------------
    def allocate_wave(self, wave_id: Any,
                      payload: Optional[Dict[str, Any]] = None,
                      actor: Optional[str] = None) -> Dict[str, Any]:
        """按需求行分配库存并生成拣货任务（幂等）。"""
        data = dict(payload or {})
        wave = self._load_wave(wave_id)
        # [P2] 排序唯一权威 = wave.allocation_mode 快照（缺省回退 fefo，兼容无模板）；
        # 移除 payload.policy 覆盖（§11 单一事实审视：payload.policy 是第二权威）。
        policy = str(wave.get('allocation_mode') or DEFAULT_POLICY).strip().lower()
        if policy not in POLICIES:
            raise InventoryError(
                WAVE_POLICY_INVALID, '不支持的分配策略: %s' % policy,
                {'policy': policy, 'allowed': list(POLICIES)})

        if str(wave.get('status') or '') not in ALLOCATABLE_STATUSES:
            raise InventoryError(
                WAVE_STATUS_INVALID, '波次 %s 处于 %s，不可分配'
                % (wave.get('id'), wave.get('status')),
                {'wave_id': wave.get('id'), 'status': wave.get('status')})
        # [P2] 分配修饰符快照：整托优先（大数量优先）/ 清空库位优先
        prefer_full_hu = bool(wave.get('is_prefer_full_hu'))
        clear_location = bool(wave.get('is_clear_location'))
        # [P3-A] 保质期窗口快照：候选批次剩余保质期下限（天），0/空不过滤
        min_shelf_life_days = _to_int(wave.get('min_remaining_shelf_life_days'))
        org_id = _to_int(wave.get('org_id'))
        if not org_id:
            raise InventoryError(
                WAVE_ORG_REQUIRED, '波次缺少组织，无法确定库存范围',
                {'wave_id': wave.get('id')})

        to_location_id = _to_int(data.get('to_location_id')) \
            or self._default_staging_location(org_id)
        if not to_location_id:
            raise InventoryError(
                DEFAULT_TO_LOCATION_REQUIRED,
                '波次分配缺少拣货目标库位（暂存位），且组织内无暂存库位',
                {'wave_id': wave.get('id'), 'org_id': org_id})

        results = []
        with self.ds.transaction():
            for line in self._load_lines(wave.get('id')):
                results.append(self._allocate_line(
                    wave, line, org_id, to_location_id, policy,
                    prefer_full_hu, clear_location, min_shelf_life_days,
                    actor))

        created_tasks = sum(item['created_tasks'] for item in results)
        allocated = round(sum(item['allocated_now'] for item in results), 6)
        return {
            'wave_id': wave.get('id'),
            'wave_status': wave.get('status'),
            'policy': policy,
            'to_location_id': to_location_id,
            'created_tasks': created_tasks,
            'allocated_qty': allocated,
            'lines': results,
        }

    # ------------------------------------------------------------------
    # 单行分配
    # ------------------------------------------------------------------
    def _allocate_line(self, wave: Dict[str, Any], line: Dict[str, Any],
                       org_id: int, to_location_id: int, policy: str,
                       prefer_full_hu: bool, clear_location: bool,
                       min_shelf_life_days: int,
                       actor: Optional[str]) -> Dict[str, Any]:
        line_id = _to_int(line.get('id'))
        requested = _num(line.get('qty_requested'))
        allocated_total = self._allocated_qty(line_id)
        remaining = requested - allocated_total
        summary = {
            'wave_line_id': line_id,
            'item_id': _to_int(line.get('item_id')),
            'requested': requested,
            'allocated_total': allocated_total,
            'allocated_now': 0.0,
            'shortage': max(remaining, 0.0),
            'created_reservations': 0,
            'created_tasks': 0,
            'reservation_ids': [],
            'task_ids': [],
        }
        if remaining <= 1e-9:
            return summary

        item_id = _to_int(line.get('item_id'))
        uom_id = self._base_uom(item_id)
        if not uom_id:
            raise InventoryError(
                WAVE_ITEM_UOM_MISSING, '物料缺少基本单位，无法生成拣货任务',
                {'wave_line_id': line_id, 'item_id': item_id})

        allocated_now = 0.0
        candidates = self._candidate_balances(
            org_id, item_id, policy, prefer_full_hu, clear_location,
            min_shelf_life_days)
        for candidate in candidates:
            if remaining <= 1e-9:
                break
            available = (_num(candidate.get('qty_on_hand'))
                         - _num(candidate.get('qty_reserved')))
            if available <= 1e-9:
                continue
            from_location_id = _to_int(candidate.get('location_id'))
            if from_location_id == to_location_id:
                raise InventoryError(
                    WAVE_TO_LOCATION_SAME, '源库位与目标库位不能相同',
                    {'wave_line_id': line_id,
                     'location_id': from_location_id})
            batch_id = _to_int(candidate.get('batch_id'))
            take = min(available, remaining)
            key = self._reservation_key(wave.get('id'), line_id,
                                        from_location_id, batch_id)
            existing = self._reserved_qty_by_key(key)
            payload = {
                'reservation_key': key,
                'org_id': org_id,
                'item_id': item_id,
                'uom_id': uom_id,
                'location_id': from_location_id,
                'batch_id': batch_id or None,
                'qty_reserved': existing + take,
                'peg_type': 'soft',
                'stock_segment_type': 'owned',
                'project_id': 0,
                'project_task_id': 0,
                'sales_order_line_id': 0,
                'owner_party_id': 0,
                'demand_object_type': DEMAND_WAVE_LINE,
                'demand_object_id': line_id,
                'demand_line_id': line_id,
                'wave_line_id': line_id,
                'source_doc_type': 'wave',
                'source_doc_id': _to_int(wave.get('id')),
                'source_line_id': line_id,
                'created_by': actor,
            }
            result = self.reservations.sync_reservation(payload)
            reservation = result.get('reservation') or {}
            reservation_id = _to_int(reservation.get('id'))
            if result.get('created'):
                summary['created_reservations'] += 1
            reservation_qty = _num(reservation.get('qty_reserved')) or take
            task_id, created = self._ensure_task(
                wave, line, candidate, reservation_id, reservation_qty,
                to_location_id, uom_id, key, actor, org_id)
            if created:
                summary['created_tasks'] += 1
            summary['reservation_ids'].append(reservation_id)
            summary['task_ids'].append(task_id)
            remaining -= take
            allocated_total += take
            allocated_now += take

        summary['allocated_total'] = round(allocated_total, 6)
        summary['allocated_now'] = round(allocated_now, 6)
        summary['shortage'] = round(max(remaining, 0.0), 6)
        if summary['shortage'] > 1e-9 and summary['allocated_now'] <= 1e-9:
            summary['shortage_reason'] = self._shortage_reason(
                org_id, item_id, policy, prefer_full_hu, clear_location,
                min_shelf_life_days, candidates)
        return summary

    def _shortage_reason(self, org_id: int, item_id: int, policy: str,
                         prefer_full_hu: bool, clear_location: bool,
                         min_shelf_life_days: int,
                         candidates: List[Dict[str, Any]]) -> str:
        """缺口原因：保质期窗口过滤全部候选 / 无可拣余额。"""
        if min_shelf_life_days and not candidates:
            unfiltered = self._candidate_balances(
                org_id, item_id, policy, prefer_full_hu, clear_location)
            if unfiltered:
                return WAVE_SHELF_LIFE_FILTERED
        return WAVE_NO_AVAILABLE_BALANCE

    # ------------------------------------------------------------------
    # 任务
    # ------------------------------------------------------------------
    def _ensure_task(self, wave: Dict[str, Any], line: Dict[str, Any],
                     candidate: Dict[str, Any], reservation_id: int,
                     qty: float, to_location_id: int, uom_id: int,
                     origin_key: str, actor: Optional[str],
                     org_id: int = 0):
        """按 origin_key 幂等建 task + warehouse_task；已存在则跳过。"""
        existing = self.ds.query(
            'SELECT id FROM tasks WHERE origin_key = ?', [origin_key])
        if existing:
            return existing[0]['id'], False

        task_id = uuid.uuid4().hex
        now = MetaRepository.now()
        item_id = _to_int(line.get('item_id'))
        batch_id = _to_int(candidate.get('batch_id'))
        if not batch_id:
            # P3-3：批次管理物料在余额未带批时按策略补齐 WT 快照
            batch_id = self._allocate_batch(item_id, org_id, qty)
        # EX-17：波次任务经预留取来源，不写 doc_ref
        MetaRepository(self.ds, 'task').insert({
            'id': task_id,
            'title': '波次 %s 行 %s 拣货' % (wave.get('wave_no'),
                                            line.get('line_no')),
            'type': TASK_TYPE,
            'status': 'ready',
            'priority': 'P2',
            'executor_type': 'human',
            'task_kind': TASK_KIND_PICK,
            'origin_key': origin_key,
            'created_by': actor,
            'created_at': now,
            'updated_at': now,
        })
        MetaRepository(self.ds, 'warehouse_task').insert({
            'task_id': task_id,
            'from_location_id': _to_int(candidate.get('location_id')),
            'to_location_id': to_location_id,
            'item_id': item_id,
            'uom_id': uom_id,
            'qty': qty,
            'base_qty': qty,
            'batch_id': batch_id or None,
            'stock_status': candidate.get('stock_status') or 'unrestricted',
            'reservation_id': reservation_id or None,
            'wave_id': _to_int(wave.get('id')),
            'wave_line_id': _to_int(line.get('id')),
            'created_at': now,
        })
        return task_id, True

    def _allocate_batch(self, item_id: int, org_id: int, qty: float) -> int:
        """批次管理物料补批：单批不足即报错，不静默跨批（P3-3）。"""
        if not self._item_batch_tracked(item_id) or qty <= 0 or org_id <= 0:
            return 0
        from meta.services.batch_selection_service import (
            BatchSelectionService,
        )
        try:
            allocations = BatchSelectionService(self.ds).allocate(
                item_id, org_id, qty, single_batch=True)
        except Exception as exc:  # noqa: BLE001 - 统一转库存错误
            raise InventoryError(
                WAVE_BATCH_ALLOCATION_FAILED, '批次管理物料未能确定唯一批次',
                {'item_id': item_id, 'org_id': org_id, 'qty': qty,
                 'reason': str(exc)}) from exc
        if len(allocations) != 1:
            raise InventoryError(
                WAVE_BATCH_ALLOCATION_FAILED, '批次管理物料必须单批满足拣货量',
                {'item_id': item_id, 'qty': qty, 'allocations': allocations})
        return _to_int(allocations[0].get('batch_id'))

    def _item_batch_tracked(self, item_id: int) -> bool:
        if not item_id:
            return False
        try:
            rows = self.ds.query(
                'SELECT batch_tracked FROM items WHERE id = ?', [item_id])
        except Exception:  # noqa: BLE001 - 老库缺列时视为不跟踪
            return False
        return bool(_to_int(rows[0].get('batch_tracked'))) if rows else False

    # ------------------------------------------------------------------
    # 选货
    # ------------------------------------------------------------------
    def _candidate_balances(self, org_id: int, item_id: int,
                            policy: str, prefer_full_hu: bool = False,
                            clear_location: bool = False,
                            min_shelf_life_days: int = 0
                            ) -> List[Dict[str, Any]]:
        """按策略取可拣余额；只读，不写。

        候选集过滤口径统一：余额桶 / 段 / 批次归属走
        `pickable_balance_predicate`；质量与效期走 `batch_eligibility`
        纯谓词（与其他候选入口同一份事实，FR-01）。
        """
        select = ['b.location_id', 'b.batch_id', 'b.stock_status',
                  'b.qty_on_hand', 'b.qty_reserved']
        joins = ['LEFT JOIN batches bt ON bt.id = b.batch_id']
        predicate, predicate_params = pickable_balance_predicate(
            item_id, org_id, prefix='b.')
        where = ['b.org_id = ?', 'b.item_id = ?', predicate,
                 'b.qty_on_hand - b.qty_reserved > 0']
        params = [org_id, item_id] + predicate_params
        # P1-a ⑤：可用量/ATP 按库位用途过滤（仅 standard / line_side）；
        # 旧库无 stocking_type 列时跳过，保持既有候选集不变。
        if self._has_column('locations', 'stocking_type'):
            where.append(stocking_type_policy.pickable_sql('b.location_id', self.ds))

        # 质量：默认仅 unrestricted（与 eligible_batches 同一谓词）；
        # 无批余额放行（P3-3：建 WT 时按策略补批）
        quality = quality_clause(False, 'bt.', null_batch_ok=True)
        if quality:
            where.append(quality)
            params.append(QUALITY_UNRESTRICTED)
        # 效期：过期排除 + 剩余保质期下限（空效期 / 无批余额不约束）
        expiry_where, expiry_params = expiry_clause(
            None, False, min_shelf_life_days, 'bt.', null_batch_ok=True)
        where.extend(expiry_where)
        params.extend(expiry_params)

        has_received = self._has_column('inventory_balances',
                                        'first_received_date')
        if has_received:
            select.append('b.first_received_date')
        has_location_join = False
        if self._has_table('location_classes') \
                and self._has_column('locations', 'location_class_id'):
            has_location_join = True
            joins.append('LEFT JOIN locations l ON l.id = b.location_id')
            joins.append('LEFT JOIN location_classes lc '
                         'ON lc.id = l.location_class_id')
            if self._has_column('location_classes', 'is_pickable'):
                where.append('(lc.id IS NULL OR lc.is_pickable = 1)')

        # 排序：物料级策略 sort 覆盖波次级默认（否则回退策略枚举）
        sort_spec = self._resolve_sort(item_id, org_id)
        order = self._order_clause(policy, has_received,
                                   prefer_full_hu, clear_location,
                                   sort_spec=sort_spec,
                                   has_location_join=has_location_join)
        sql = ('SELECT %s FROM inventory_balances b %s WHERE %s ORDER BY %s'
               % (', '.join(select), ' '.join(joins), ' AND '.join(where),
                  order))
        return self.ds.query(sql, params)

    def _resolve_sort(self, item_id: int, org_id: int
                      ) -> Optional[List[Dict[str, Any]]]:
        """物料级 batch_selection_policy.rule_json.sort 覆盖波次级默认。

        命中 active 策略（scope item → item_group → org，priority 升序）且
        有 sort → 返回 DSL sort；否则 None（回退波次级 fefo/fifo/lifo）。
        """
        from meta.services.batch_selection_service import BatchSelectionService
        return BatchSelectionService(self.ds).resolve_sort(item_id, org_id)

    @staticmethod
    def _dsl_order(sort_spec: List[Dict[str, Any]]) -> str:
        """物料级 DSL sort → SQL（统一走 batch_eligibility.resolve_sort）。"""
        return resolve_sort(sort_spec, 'bt.')

    @staticmethod
    def _order_clause(policy: str, has_received: bool,
                      prefer_full_hu: bool = False,
                      clear_location: bool = False,
                      sort_spec: Optional[List[Dict[str, Any]]] = None,
                      has_location_join: bool = False) -> str:
        tail = 'b.location_id, b.batch_id'
        expiry_null = 'CASE WHEN bt.expiry_date IS NULL THEN 1 ELSE 0 END'
        available = '(b.qty_on_hand - b.qty_reserved)'
        if sort_spec:
            # 物料级覆盖：主排序键 = 物料级 DSL sort（batches 列）
            primary = WaveAllocationService._dsl_order(sort_spec)
        elif policy == 'lefo':
            primary = '%s, bt.expiry_date DESC' % expiry_null
        elif policy == 'qty_desc':
            primary = '%s DESC, %s' % (available, expiry_null)
        elif policy == 'qty_asc':
            primary = '%s ASC, %s' % (available, expiry_null)
        elif policy == 'location_seq':
            primary = ('COALESCE(l.pick_sequence, 999999)'
                       if has_location_join else 'b.location_id')
        elif policy in ('fifo', 'lifo') and has_received:
            if policy == 'fifo':
                primary = '%s, b.first_received_date, %s, bt.expiry_date' % (
                    'CASE WHEN b.first_received_date IS NULL '
                    'THEN 1 ELSE 0 END', expiry_null)
            else:
                primary = ('CASE WHEN b.first_received_date IS NULL '
                           'THEN 1 ELSE 0 END, b.first_received_date DESC')
        elif has_received:
            primary = '%s, bt.expiry_date, %s, b.first_received_date' % (
                expiry_null,
                'CASE WHEN b.first_received_date IS NULL THEN 1 ELSE 0 END')
        else:
            primary = '%s, bt.expiry_date' % expiry_null

        # 分配修饰符（主排序后的 tie-breaker；prefer_full_hu 取大，clear_location 取小）
        # 数量优先策略的主排序已是数量，不叠加修饰符。
        modifier = ''
        if policy not in QTY_POLICIES:
            if prefer_full_hu:
                modifier = ', (b.qty_on_hand - b.qty_reserved) DESC'
            elif clear_location:
                modifier = ', (b.qty_on_hand - b.qty_reserved) ASC'
        return '%s%s, %s' % (primary, modifier, tail)

    # ------------------------------------------------------------------
    # 读取 / 工具
    # ------------------------------------------------------------------
    def _load_wave(self, wave_id: Any) -> Dict[str, Any]:
        rows = self.ds.query('SELECT * FROM waves WHERE id = ?',
                             [_to_int(wave_id)])
        if not rows:
            raise InventoryError(WAVE_NOT_FOUND, '波次不存在',
                                 {'wave_id': wave_id})
        return rows[0]

    def _load_lines(self, wave_id: Any) -> List[Dict[str, Any]]:
        return self.ds.query(
            'SELECT * FROM wave_lines WHERE wave_id = ? ORDER BY line_no, id',
            [_to_int(wave_id)])

    def _allocated_qty(self, wave_line_id: int) -> float:
        rows = self.ds.query(
            'SELECT COALESCE(SUM(qty_reserved), 0) AS total '
            'FROM inventory_reservations WHERE wave_line_id = ? '
            'AND status IN (%s)' % ', '.join('?' for _ in OCCUPYING_STATUSES),
            [wave_line_id] + list(OCCUPYING_STATUSES))
        return round(_num(rows[0].get('total')) if rows else 0.0, 6)

    def _reserved_qty_by_key(self, key: str) -> float:
        rows = self.ds.query(
            'SELECT qty_reserved, status FROM inventory_reservations '
            'WHERE reservation_key = ?', [key])
        if not rows:
            return 0.0
        if str(rows[0].get('status') or '') not in OCCUPYING_STATUSES:
            return 0.0
        return _num(rows[0].get('qty_reserved'))

    def _default_staging_location(self, org_id: int) -> int:
        if not self._has_table('location_classes') \
                or not self._has_column('locations', 'location_class_id'):
            return 0
        l_sql, l_params = tenant_condition(
            'locations', self.ds, column_prefix='l.')
        lc_sql, lc_params = tenant_condition(
            'location_classes', self.ds, column_prefix='lc.')
        sql = (
            'SELECT l.id FROM locations l JOIN location_classes lc '
            'ON lc.id = l.location_class_id WHERE l.org_id = ? '
            "AND lc.is_staging = 1 AND l.status = 'active'"
        )
        if l_sql:
            sql += ' AND ' + l_sql
        if lc_sql:
            sql += ' AND ' + lc_sql
        rows = self.ds.query(
            sql + ' ORDER BY l.id LIMIT 1',
            [org_id] + list(l_params) + list(lc_params))
        return _to_int(rows[0].get('id')) if rows else 0

    def _base_uom(self, item_id: int) -> int:
        try:
            rows = self.ds.query('SELECT base_uom FROM items WHERE id = ?',
                                 [item_id])
        except Exception:  # noqa: BLE001 - 精简夹具无 items
            return 0
        return _to_int(rows[0].get('base_uom')) if rows else 0

    @staticmethod
    def _reservation_key(wave_id: Any, line_id: int, location_id: int,
                         batch_id: int) -> str:
        return 'wave:%s:line:%s:loc:%s:batch:%s' % (
            _to_int(wave_id), line_id, location_id, batch_id)

    def _has_table(self, name: str) -> bool:
        try:
            return bool(self.ds.query(
                "SELECT name FROM sqlite_master WHERE type = 'table' "
                'AND name = ?', [name]))
        except Exception:  # noqa: BLE001
            return False

    def _has_column(self, table: str, column: str) -> bool:
        try:
            rows = self.ds.query('PRAGMA table_info(%s)' % table)
        except Exception:  # noqa: BLE001
            return False
        return any(row.get('name') == column for row in rows)
