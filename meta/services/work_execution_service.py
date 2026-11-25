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
  · move_pair：本次实现（MOVE_OUT + MOVE_IN 成对，P0-T2/T3/T4）。
  · 其余模式由各自领域服务接入（count / inspection / production），本服务只做
    状态与异常落账，避免在 service 内 `if kind in [...]` 分支（SOT-E14）。
"""
import uuid
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional

from meta.core.feature_flags import is_enabled
from meta.services.handling_unit_service import HandlingUnitService
from meta.services.inventory_guard_service import InventoryError
from meta.services.inventory_posting_service import InventoryPostingService
from meta.services.operation_status_projection import (
    operation_ids_for_row, recompute)

EXEC_DOC_TYPE = 'warehouse_task'
FEATURE_FLAG = 'ENABLE_WMS_WORK_EXECUTION'
TOKEN_PREFIX_REVERSAL = 'rev:'
CONFIRMABLE_STATUSES = ('ready', 'claimed', 'in_progress')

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


def _now() -> str:
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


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
        with self.ds.transaction():
            return self._confirm_task(task_id, payload, actor)

    def _confirm_task(self, task_id: Any,
                      payload: Optional[Dict[str, Any]],
                      actor: Optional[str]) -> Dict[str, Any]:
        payload = payload or {}
        client_token = str(payload.get('client_token') or '').strip()
        if not client_token:
            raise InventoryError('TASK_TOKEN_REQUIRED', '确认缺少 client_token')
        lines = payload.get('lines') or []
        if not lines:
            raise InventoryError('TASK_LINE_REQUIRED', '确认至少需要一行')

        task = self._load_task(task_id)
        profile = self._load_profile(task.get('task_kind'))
        wt = self._load_warehouse_task(task_id)

        if profile.get('is_warehouse_task_required') and wt is None:
            raise InventoryError(
                'TASK_WT_REQUIRED', '该作业类型必须存在 warehouse_task',
                {'task_id': task_id, 'task_kind': task.get('task_kind')})
        # EX-13：非移动类不得存在 warehouse_task（物理事实只属于移动类）
        if wt is not None and not profile.get('is_warehouse_task_required'):
            raise InventoryError(
                'TASK_WT_NOT_ALLOWED', '该作业类型不允许 warehouse_task',
                {'task_id': task_id, 'task_kind': task.get('task_kind')})

        # 1. 幂等：同一事件键已有分录 -> 返回首次结果的投影
        if self._event_posted(task_id, client_token):
            return self._summary(task_id, wt)

        # M6：作业层总开关（重放路径不受影响）
        self._assert_feature_enabled(task)

        if task.get('status') not in CONFIRMABLE_STATUSES:
            raise InventoryError(
                'TASK_STATUS_INVALID', '任务 %s 处于 %s，不可确认'
                % (task_id, task.get('status')),
                {'task_id': task_id, 'status': task.get('status')})

        # 2. 数量校验：Σ(已确认 + 本次) ≤ 计划量
        batch_qty = self._lines_qty(lines)
        planned = float(wt['qty']) if wt is not None else None
        confirmed = self._confirmed_qty(task_id)
        if planned is not None and confirmed + batch_qty > planned + 1e-9:
            raise InventoryError(
                'TASK_QTY_EXCEEDED', '确认数量超过计划量',
                {'planned': planned, 'confirmed': confirmed,
                 'batch': batch_qty})

        # 3. 序列号校验（序列台账落点 P1，先保证数量一致）
        self._assert_serials(wt, lines)

        # 4. 过账（成对分录，带执行锚）
        plan = PROFILE_POSTING.get(profile.get('transaction_profile') or 'none')
        txn_ids: List[Any] = []
        if plan and wt is not None:
            txn_ids = self._post_move_pair(task, wt, lines, client_token, actor)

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
                task_id, task, exception, planned, confirmed, actor))
            status = self._apply_resolution(task_id, task, exception, status,
                                            actor)

        # 8. 预留投影重算（含余量关闭）
        self._refresh_reservation(wt, actor)

        return {
            'task_status': status,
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
        self._assert_feature_enabled(task)
        wt = self._load_warehouse_task(task_id)

        events = [row['source_event_key'] for row in self.ds.query(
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

        # 重算预留投影；任务状态保持（done 无出边）
        self._refresh_reservation(wt, actor)
        return {
            'task_status': task.get('status'),
            'confirmed_qty': self._confirmed_qty(task_id),
            'reversal_ids': [txn['id'] for txn in created],
            'existing_reversal_ids': [txn['id'] for txn in existing
                                      if isinstance(txn, dict) and 'id' in txn],
            'hu_reversed': hu_reversed,
        }

    # ------------------------------------------------------------------
    # 读取
    # ------------------------------------------------------------------
    def _load_task(self, task_id: Any) -> Dict[str, Any]:
        rows = self.ds.query('SELECT * FROM tasks WHERE id = ?', [task_id])
        if not rows:
            raise InventoryError('TASK_NOT_FOUND', '任务不存在',
                                 {'task_id': task_id})
        return rows[0]

    def _assert_feature_enabled(self, task: Dict[str, Any]) -> None:
        """M6：作业层总开关关闭时拒绝 task_kind 非空的任务（非作业类不受影响）。"""
        if _blank(task.get('task_kind')):
            return
        if not is_enabled(FEATURE_FLAG):
            raise InventoryError(
                'TASK_FEATURE_DISABLED', '作业层未启用，不能执行作业类任务',
                {'task_id': task.get('id'), 'task_kind': task.get('task_kind')})

    def _load_warehouse_task(self, task_id: Any) -> Optional[Dict[str, Any]]:
        if not self._table_exists('warehouse_tasks'):
            return None
        rows = self.ds.query(
            'SELECT * FROM warehouse_tasks WHERE task_id = ?', [task_id])
        return rows[0] if rows else None

    def _load_profile(self, kind: Any) -> Dict[str, Any]:
        """读配置对象；缺表 / 缺行时按「非作业类」降级，避免配置缺失阻断执行。"""
        if _blank(kind) or not self._table_exists('task_kind_profiles'):
            return {'is_warehouse_task_required': 0,
                    'transaction_profile': 'none'}
        rows = self.ds.query(
            'SELECT * FROM task_kind_profiles WHERE tenant_id = 1 AND kind = ?',
            [kind])
        if not rows:
            raise InventoryError('TASK_KIND_UNKNOWN', '未注册的作业类型',
                                 {'task_kind': kind})
        profile = rows[0]
        if not profile.get('is_enabled'):
            raise InventoryError('TASK_KIND_DISABLED', '作业类型已停用',
                                 {'task_kind': kind})
        return profile

    def _event_posted(self, task_id: Any, client_token: str) -> bool:
        rows = self.ds.query(
            'SELECT 1 FROM inventory_transactions WHERE source_doc_type = ? '
            'AND source_doc_id = ? AND source_event_key = ? LIMIT 1',
            [EXEC_DOC_TYPE, task_id, client_token])
        return bool(rows)

    def _confirmed_qty(self, task_id: Any) -> float:
        """任务实际量 = 执行锚下「未被冲销的出账腿」合计（SOT-E13）。"""
        if not self._table_exists('inventory_transactions'):
            return 0.0
        rows = self.ds.query(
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
        for line in lines:
            seq = int(line.get('seq') or 0)
            if seq <= 0:
                raise InventoryError('TASK_LINE_INVALID', '确认行缺少 seq',
                                     {'line': line})
            qty = float(line.get('qty') or 0)
            if qty <= 0:
                raise InventoryError('TASK_LINE_INVALID', '确认行数量必须大于 0',
                                     {'line': line})
            common = {
                'org_id': org_id,
                'item_id': wt.get('item_id'),
                'uom_id': wt.get('uom_id'),
                'qty': qty,
                'batch_id': wt.get('batch_id'),
                'stock_status': wt.get('stock_status') or 'unrestricted',
                # 同一确认行的两条腿用不同 line_id，避免 (event,line) 唯一键冲突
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

    def _move_hu(self, wt: Dict[str, Any], task_id: Any,
                 actor: Optional[str]) -> None:
        HandlingUnitService(self.ds).move(
            wt.get('hu_id'), wt.get('to_location_id'),
            {'doc_type': EXEC_DOC_TYPE, 'doc_id': task_id,
             'line_id': 1})

    def _resolve_org(self, location_id: Any) -> Any:
        """沿库位父链派生库存组织（SOT-E17：组织归属由库位派生）。"""
        if not self._table_exists('locations'):
            return None
        seen = set()
        current = location_id
        has_parent = self._column_exists('locations', 'parent_id')
        while current not in (None, '') and current not in seen:
            seen.add(current)
            rows = self.ds.query(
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
        if planned is not None and confirmed + 1e-9 >= planned:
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
        now = _now()
        if status == 'done':
            self.ds.execute(
                'UPDATE tasks SET status = ?, started_at = COALESCE(started_at, ?), '
                'finished_at = ?, updated_at = ? WHERE id = ?',
                [status, now, now, now, task_id])
        else:
            self.ds.execute(
                'UPDATE tasks SET status = ?, started_at = COALESCE(started_at, ?), '
                'updated_at = ? WHERE id = ?', [status, now, now, task_id])
        self._recompute_operation_status(task_id)

    def _open_exception_count(self, task_id: Any) -> int:
        """EX-12：未处置（open）异常数；缺表按 0 处理。"""
        if not self._table_exists('task_exceptions'):
            return 0
        rows = self.ds.query(
            "SELECT COUNT(*) AS n FROM task_exceptions "
            "WHERE task_id = ? AND status = 'open'", [task_id])
        return int(rows[0]['n'] or 0) if rows else 0

    def _recompute_operation_status(self, task_id: Any) -> None:
        """XD-6：任务状态迁移后同事务重算工序投影（调用方已持有事务）。"""
        rows = self.ds.query('SELECT line_refs FROM tasks WHERE id = ?',
                             [task_id])
        if not rows:
            return
        operation_ids = operation_ids_for_row(rows[0])
        if operation_ids:
            recompute(self.ds, operation_ids)

    def _refresh_reservation(self, wt: Optional[Dict[str, Any]],
                             actor: Optional[str]) -> None:
        """按执行锚聚合重算预留已核销量；任务完成时关闭余量（P0-T7）。"""
        if not wt or _blank(wt.get('reservation_id')) \
                or not self._table_exists('inventory_reservations'):
            return
        rows = self.ds.query(
            'SELECT COALESCE(SUM(t.qty), 0) AS qty FROM inventory_transactions t '
            'JOIN warehouse_tasks w ON w.task_id = t.source_doc_id '
            'WHERE w.reservation_id = ? AND t.source_doc_type = ? '
            "AND t.direction = 'out' AND t.reversal_of_transaction_id IS NULL "
            'AND t.id NOT IN (SELECT reversal_of_transaction_id '
            'FROM inventory_transactions '
            'WHERE reversal_of_transaction_id IS NOT NULL)',
            [wt.get('reservation_id'), EXEC_DOC_TYPE])
        fulfilled = round(float(rows[0]['qty'] or 0), 6) if rows else 0.0
        res = self.ds.query(
            'SELECT qty_reserved, status FROM inventory_reservations WHERE id = ?',
            [wt.get('reservation_id')])
        if not res:
            return
        reserved = float(res[0]['qty_reserved'] or 0)
        task_done = self._task_done(wt.get('task_id'))
        if task_done:
            status = 'closed'
        elif reserved and fulfilled + 1e-9 >= reserved:
            status = 'fulfilled'
        elif fulfilled > 0:
            status = 'partially_fulfilled'
        else:
            status = res[0]['status']
        self.ds.execute(
            'UPDATE inventory_reservations SET qty_fulfilled = ?, status = ?, '
            'updated_by = ?, updated_at = ? WHERE id = ?',
            [fulfilled, status, actor, _now(), wt.get('reservation_id')])

    def _task_done(self, task_id: Any) -> bool:
        rows = self.ds.query('SELECT status FROM tasks WHERE id = ?', [task_id])
        return bool(rows) and rows[0]['status'] == 'done'

    # ------------------------------------------------------------------
    # 异常
    # ------------------------------------------------------------------
    def _write_exception(self, task_id: Any, task: Dict[str, Any],
                         exception: Dict[str, Any], planned: Optional[float],
                         confirmed: float,
                         actor: Optional[str]) -> Any:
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
        if resolution == 'escalate_case' and _blank(case_id):
            raise InventoryError('TASK_EXCEPTION_CASE_REQUIRED',
                                 '升级处置必须提供 case_id',
                                 {'exception_type': exception_type})
        if not _blank(case_id) and self._table_exists('task_exceptions'):
            hit = self.ds.query(
                'SELECT id FROM task_exceptions WHERE case_id = ?', [case_id])
            if hit:
                raise InventoryError('TASK_EXCEPTION_CASE_DUPLICATE',
                                     '一个异常最多升级为一个案',
                                     {'case_id': case_id,
                                      'exception_id': hit[0]['id']})
        seq = self._next_exception_seq(task_id)
        status = 'escalated' if resolution == 'escalate_case' else 'resolved'
        now = _now()
        cursor = self.ds.execute(
            'INSERT INTO task_exceptions (task_id, seq, exception_type, status, '
            'expected_qty, actual_qty, reason_code, resolution, case_id, '
            'resolved_by, resolved_at, attachment_ref, note, created_at) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            [task_id, seq, exception_type, status, planned, confirmed,
             exception.get('reason_code'), resolution,
             case_id if not _blank(case_id) else None,
             actor, now, exception.get('attachment_ref'),
             exception.get('note'), now])
        return getattr(cursor, 'lastrowid', None)

    def _next_exception_seq(self, task_id: Any) -> int:
        if not self._table_exists('task_exceptions'):
            return 1
        rows = self.ds.query(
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
            if not self.ds.query('SELECT 1 FROM tasks WHERE origin_key = ?',
                                 [origin_key]):
                break
            suffix += 1
        new_id = uuid.uuid4().hex
        now = _now()
        self.ds.execute(
            'INSERT INTO tasks (id, title, type, status, priority, executor_type, '
            'task_kind, group_id, group_seq, origin_key, created_by, created_at, '
            'updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            [new_id, '%s（补做）' % task.get('title'), task.get('type') or 'story',
             'ready', task.get('priority') or 'P2',
             task.get('executor_type') or 'human', task.get('task_kind'),
             task.get('group_id'), task.get('group_seq'), origin_key, task.get('created_by'),
             now, now])
        wt = self._load_warehouse_task(task_id)
        if wt is not None:
            self.ds.execute(
                'INSERT INTO warehouse_tasks (task_id, work_area_id, '
                'from_location_id, to_location_id, item_id, uom_id, qty, '
                'base_qty, batch_id, stock_status, hu_id, reservation_id, '
                'wave_id, wave_line_id, created_at) '
                'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                [new_id, wt.get('work_area_id'), wt.get('from_location_id'),
                 wt.get('to_location_id'), wt.get('item_id'), wt.get('uom_id'),
                 wt.get('qty'), wt.get('base_qty'), wt.get('batch_id'),
                 wt.get('stock_status'), wt.get('hu_id'),
                 wt.get('reservation_id'), wt.get('wave_id'),
                 wt.get('wave_line_id'), now])
        return new_id

    # ------------------------------------------------------------------
    # HU 逆向
    # ------------------------------------------------------------------
    def _reverse_hu_events(self, task_id: Any) -> List[Any]:
        if not self._table_exists('hu_transactions') \
                or not self._column_exists('hu_transactions',
                                           'reversal_of_hu_transaction_id'):
            return []
        rows = self.ds.query(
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
            except Exception:  # noqa: BLE001 - 已发运等场景不阻断数量冲销
                continue
        return reversed_ids

    # ------------------------------------------------------------------
    # 杂项
    # ------------------------------------------------------------------
    def _summary(self, task_id: Any, wt: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        rows = self.ds.query('SELECT status FROM tasks WHERE id = ?', [task_id])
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

    def _assert_serials(self, wt: Optional[Dict[str, Any]],
                        lines: List[Dict[str, Any]]) -> None:
        """序列号数量必须等于确认数量（明细台账落点 P1）。"""
        if wt is None or not self._table_exists('items') \
                or not self._column_exists('items', 'serial_tracked'):
            return
        rows = self.ds.query(
            'SELECT serial_tracked FROM items WHERE id = ?', [wt.get('item_id')])
        if not rows or not rows[0].get('serial_tracked'):
            return
        for line in lines:
            serials = line.get('serial_nos') or []
            if len(serials) != int(float(line.get('qty') or 0)):
                raise InventoryError(
                    'TASK_SERIAL_MISMATCH', '序列号数量与确认数量不一致',
                    {'seq': line.get('seq'), 'qty': line.get('qty'),
                     'serials': len(serials)})

    def _table_exists(self, name: str) -> bool:
        try:
            return bool(self.ds.query(
                "SELECT name FROM sqlite_master WHERE type = 'table' "
                'AND name = ?', [name]))
        except Exception:  # noqa: BLE001 - 精简夹具无 sqlite_master
            return False

    def _column_exists(self, table: str, column: str) -> bool:
        try:
            rows = self.ds.query('PRAGMA table_info(%s)' % table)
        except Exception:  # noqa: BLE001
            return False
        return any(row.get('name') == column for row in rows)
