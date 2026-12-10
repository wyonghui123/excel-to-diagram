# -*- coding: utf-8 -*-
"""销售侧服务验收服务（spec §13.8.2 P3 / §15.5 / §15.6 / §16.6）

唯一职责:
  · 客户验收事实的唯一写入口：追加 `service_events(event_type='accept')`，
    幂等键 `{work_order_id}:{schedule_id}:{accept_seq}`（唯一索引兜底）。
  · `sales_order_schedules.accepted_qty` 只由本服务按事件汇总口径重算（禁止 +=）。
  · 终验判定：accepted_qty ≥ promised_qty 才置 completed；验收未达标时工单 resolve
    不得解锁开票（由 `requires_customer_signoff` 供 work_order_service 判定）。
  · 部分验收 → 履约行 partially_fulfilled；达标 → fulfilled（通道仅 acceptance）。
  · 无法完成：`close(outcome='unable')` 追加 `service_events(close)`，计划行置
    cancelled，并同步取消工单（R-ST-8 的 ST_SCHEDULE_DESYNC 守卫口径）。

不在本模块:
  · 采购侧验收 = `receipt_lines`（qty_received − qty_rejected），由收货过账负责。
  · `qty_fulfilled` 的最终写入口是 fulfillment_qty_materializer（P1 影子期）。

事务边界由调用方控制（本服务不自行 commit）。
"""
import json
import logging
from typing import Any, Dict, Optional
from uuid import uuid4

from meta.core.coercion import as_float, now_str

logger = logging.getLogger(__name__)

SCHEDULE_TABLE = 'sales_order_schedules'
EVENT_TABLE = 'service_events'
ORDER_LINE_TABLE = 'sales_order_lines'
WORK_ORDER_TABLE = 'work_orders'
FULFILLMENT_LINE_TABLE = 'fulfillment_order_lines'
FULFILLMENT_ORDER_TABLE = 'fulfillment_orders'
PROFILE_TABLE = 'fulfillment_source_profiles'

ACCEPT_EVENT_TYPE = 'accept'
CLOSE_EVENT_TYPE = 'close'
CUSTOMER_ACCEPTANCE_KIND = 'customer_acceptance'
OUTCOME_ACCEPTED = 'accepted'
OUTCOME_REJECTED = 'rejected'
OUTCOME_UNABLE = 'unable'
QTY_EPS = 1e-4

ERR_SCHEDULE_MISSING = 'SERVICE_SCHEDULE_NOT_FOUND'
ERR_SCHEDULE_KIND = 'SERVICE_SCHEDULE_KIND_INVALID'
ERR_SCHEDULE_STATUS = 'SERVICE_SCHEDULE_STATUS_INVALID'
ERR_QTY_INVALID = 'SERVICE_ACCEPT_QTY_INVALID'
ERR_QTY_OVERFLOW = 'SERVICE_ACCEPT_QTY_OVERFLOW'
ERR_WORK_ORDER_MISSING = 'SERVICE_ACCEPT_WORK_ORDER_MISSING'
ERR_SEQ_CONFLICT = 'SERVICE_ACCEPT_SEQ_CONFLICT'
ERR_COLUMN_MISSING = 'SERVICE_ACCEPT_COLUMN_MISSING'
ERR_CLOSE_OUTCOME = 'SERVICE_CLOSE_OUTCOME_INVALID'


class ServiceAcceptanceError(RuntimeError):
    """验收写入被拒绝；code 稳定可诊断。"""

    def __init__(self, message: str, code: str = ERR_QTY_INVALID, **detail):
        super(ServiceAcceptanceError, self).__init__(message)
        self.code = code
        self.detail = detail

    def to_dict(self) -> Dict[str, Any]:
        payload = {'code': self.code, 'message': str(self)}
        payload.update(self.detail)
        return payload


def _row(ds: Any, sql: str, params=()) -> Optional[Dict[str, Any]]:
    rows = list(ds.query(sql, params) or [])
    return rows[0] if rows else None


def _rows(ds: Any, sql: str, params=()) -> list:
    return list(ds.query(sql, params) or [])


def _column_missing(ds: Any, table: str, column: str) -> bool:
    try:
        ds.query('SELECT %s FROM %s LIMIT 1' % (column, table))
        return False
    except Exception:  # noqa: BLE001 —— sqlite 缺列抛 OperationalError
        return True


def _require_columns(ds: Any) -> None:
    for table, column in (
            (SCHEDULE_TABLE, 'accepted_qty'),
            (EVENT_TABLE, 'dedupe_key'),
    ):
        if _column_missing(ds, table, column):
            raise ServiceAcceptanceError(
                '缺少验收字段 %s.%s（请先执行 v489 迁移）' % (table, column),
                code=ERR_COLUMN_MISSING, table=table, column=column)


def _parse_payload(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def accepted_qty_total(ds: Any, schedule_id: Any) -> float:
    """按事件汇总已验收数量（唯一口径；不读 accepted_qty 现值）。"""
    rows = _rows(
        ds,
        "SELECT COALESCE(SUM(CASE WHEN json_valid(payload) "
        "THEN CAST(json_extract(payload, '$.qty') AS REAL) ELSE 0 END), 0) AS qty "
        "FROM %s WHERE event_type = ? "
        "  AND CASE WHEN json_valid(payload) "
        "           THEN CAST(json_extract(payload, '$.schedule_id') AS INTEGER) END = ? "
        "  AND CASE WHEN json_valid(payload) "
        "           THEN json_extract(payload, '$.kind') END = ?" % EVENT_TABLE,
        (ACCEPT_EVENT_TYPE, schedule_id, CUSTOMER_ACCEPTANCE_KIND))
    return float(rows[0].get('qty') or 0) if rows else 0.0


def requires_customer_signoff(ds: Any, schedule_id: Any) -> bool:
    """判断该服务计划行是否要求客户签字验收（元数据驱动，缺配置 = 不要求）。"""
    schedule = _row(ds,
                    'SELECT id, line_id FROM %s WHERE id = ?' % SCHEDULE_TABLE,
                    (schedule_id,))
    if not schedule or schedule.get('line_id') is None:
        return False
    line = _row(
        ds,
        'SELECT id, fulfillment_order_id FROM %s '
        "WHERE order_line_id = ? AND COALESCE(status, '') <> 'cancelled' "
        'ORDER BY id LIMIT 1' % FULFILLMENT_LINE_TABLE,
        (schedule['line_id'],))
    if not line:
        return False
    order = _row(
        ds,
        'SELECT source_profile_key, source_object_type, execution_channel '
        'FROM %s WHERE id = ?' % FULFILLMENT_ORDER_TABLE,
        (line['fulfillment_order_id'],))
    if not order or order.get('execution_channel') != 'acceptance':
        return False
    profile = None
    if order.get('source_profile_key'):
        profile = _row(
            ds, 'SELECT acceptance_source FROM %s WHERE profile_key = ?' % PROFILE_TABLE,
            (order['source_profile_key'],))
    if profile is None:
        profile = _row(
            ds,
            'SELECT acceptance_source FROM %s '
            'WHERE source_object_type = ? AND enabled = 1 '
            '  AND allowed_channels LIKE ? ORDER BY id LIMIT 1' % PROFILE_TABLE,
            (order.get('source_object_type'), '%acceptance%'))
    return bool(profile and profile.get('acceptance_source') == 'customer_signoff')


class ServiceAcceptanceService(object):
    """销售侧服务验收（事件追加 + 计划行数量物化 + 履约行状态推进）。"""

    def __init__(self, data_source: Any):
        self.ds = data_source

    # ------------------------------------------------------------------ 查询
    def _load_schedule(self, schedule_id: Any) -> Dict[str, Any]:
        schedule = _row(self.ds, 'SELECT * FROM %s WHERE id = ?' % SCHEDULE_TABLE,
                        (schedule_id,))
        if not schedule:
            raise ServiceAcceptanceError(
                '服务计划行不存在：%s' % schedule_id,
                code=ERR_SCHEDULE_MISSING, schedule_id=schedule_id)
        if schedule.get('schedule_kind') != 'service':
            raise ServiceAcceptanceError(
                '仅服务计划行可验收（schedule_kind=%s）' % schedule.get('schedule_kind'),
                code=ERR_SCHEDULE_KIND, schedule_id=schedule_id)
        if str(schedule.get('status') or '') == 'cancelled':
            raise ServiceAcceptanceError(
                '已取消计划行不可验收', code=ERR_SCHEDULE_STATUS,
                schedule_id=schedule_id, status=schedule.get('status'))
        return schedule

    def _resolve_work_order(self, schedule_id: Any,
                            work_order_id: Any) -> int:
        if work_order_id not in (None, ''):
            return int(work_order_id)
        row = _row(
            self.ds,
            'SELECT id FROM %s WHERE schedule_id = ? '
            "  AND COALESCE(status, '') <> 'cancelled' ORDER BY id DESC LIMIT 1"
            % WORK_ORDER_TABLE, (schedule_id,))
        if not row:
            raise ServiceAcceptanceError(
                '无法确定验收工单（请显式传 work_order_id）',
                code=ERR_WORK_ORDER_MISSING, schedule_id=schedule_id)
        return int(row['id'])

    def _promised_qty(self, schedule: Dict[str, Any]) -> float:
        promised = as_float(schedule.get('promised_qty'))
        if promised > 0:
            return promised
        line = _row(self.ds, 'SELECT qty FROM %s WHERE id = ?' % ORDER_LINE_TABLE,
                    (schedule.get('line_id'),))
        return as_float(line.get('qty')) if line else 0.0

    def _event_seq(self, event_type: str, schedule_id: Any,
                   explicit: Any = None) -> int:
        if explicit not in (None, ''):
            return int(explicit)
        row = _row(
            self.ds,
            "SELECT COUNT(*) AS cnt FROM %s WHERE event_type = ? "
            "  AND CASE WHEN json_valid(payload) "
            "           THEN json_extract(payload, '$.kind') END = ? "
            "  AND CASE WHEN json_valid(payload) "
            "           THEN CAST(json_extract(payload, '$.schedule_id') AS INTEGER) END = ?"
            % EVENT_TABLE,
            (event_type, CUSTOMER_ACCEPTANCE_KIND, schedule_id))
        return int((row or {}).get('cnt') or 0) + 1

    def _accept_seq(self, schedule_id: Any, accept_seq: Any) -> int:
        return self._event_seq(ACCEPT_EVENT_TYPE, schedule_id, accept_seq)

    def _find_event(self, dedupe_key: str) -> Optional[Dict[str, Any]]:
        return _row(self.ds, 'SELECT * FROM %s WHERE dedupe_key = ?' % EVENT_TABLE,
                    (dedupe_key,))

    # ------------------------------------------------------------------ 写入
    def accept(self, schedule_id: Any, work_order_id: Any = None,
               qty: Any = None, actor: Optional[int] = None,
               evidence_ref: Optional[str] = None,
               accept_seq: Any = None, outcome: str = OUTCOME_ACCEPTED,
               occurred_at: Optional[str] = None) -> Dict[str, Any]:
        """登记一次客户验收（幂等）。

        outcome='accepted' 时 qty 必填且 > 0；outcome='rejected' 时记 qty=0。
        同一幂等键重复调用返回首次结果（duplicate=True），不再落库。
        """
        _require_columns(self.ds)
        schedule = self._load_schedule(schedule_id)
        work_order_id = self._resolve_work_order(schedule_id, work_order_id)
        seq = self._accept_seq(schedule_id, accept_seq)
        dedupe_key = '%s:%s:%s' % (work_order_id, schedule_id, seq)

        existing = self._find_event(dedupe_key)
        if existing:
            return self._replay(existing, schedule_id, dedupe_key)

        if outcome not in (OUTCOME_ACCEPTED, OUTCOME_REJECTED):
            raise ServiceAcceptanceError(
                '验收结果非法：%s' % outcome, code=ERR_QTY_INVALID, outcome=outcome)

        promised = self._promised_qty(schedule)
        current = accepted_qty_total(self.ds, schedule_id)
        if outcome == OUTCOME_REJECTED:
            accepted = 0.0
        else:
            accepted = as_float(qty)
            if accepted <= 0:
                raise ServiceAcceptanceError(
                    '验收数量必须大于 0', code=ERR_QTY_INVALID,
                    schedule_id=schedule_id, qty=qty)
        # C9：累计验收量 ≤ min(承诺量, 履约行 qty_requested − qty_cancelled)
        cap = promised
        remaining = self._acceptance_remaining(schedule)
        if remaining is not None:
            if cap <= 0 or remaining < cap:
                cap = remaining
        if cap > 0 and current + accepted > cap + QTY_EPS:
            raise ServiceAcceptanceError(
                '累计验收数量超出上限：%s + %s > %s'
                % (current, accepted, cap),
                code=ERR_QTY_OVERFLOW, schedule_id=schedule_id,
                accepted=current, incoming=accepted, promised=promised,
                remaining=remaining)

        now = occurred_at or now_str()
        payload = {
            'kind': CUSTOMER_ACCEPTANCE_KIND,
            'schedule_id': int(schedule_id),
            'qty': accepted,
            'outcome': outcome,
        }
        event_id = str(uuid4())
        self.ds.execute(
            'INSERT INTO %s (id, work_order_id, event_type, occurred_at, actor, '
            'payload, note, dedupe_key, created_at) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)' % EVENT_TABLE,
            (event_id, work_order_id, ACCEPT_EVENT_TYPE, now,
             actor or 'system', json.dumps(payload, ensure_ascii=False),
             evidence_ref or '', dedupe_key, now))

        total = accepted_qty_total(self.ds, schedule_id)
        self._write_back(schedule, total, now, actor, evidence_ref)
        self._advance_fulfillment_line(schedule, total, promised)
        return {
            'event_id': event_id, 'duplicate': False, 'schedule_id': int(schedule_id),
            'work_order_id': work_order_id, 'dedupe_key': dedupe_key,
            'accepted_qty': total, 'promised_qty': promised,
            'outcome': outcome,
            'schedule_status': self._current_status(schedule_id),
        }

    def close(self, schedule_id: Any, work_order_id: Any = None,
              outcome: str = OUTCOME_UNABLE, reason: str = '',
              actor: Optional[int] = None,
              evidence_ref: Optional[str] = None,
              close_seq: Any = None,
              occurred_at: Optional[str] = None) -> Dict[str, Any]:
        """登记无法完成 / 客户拒收（幂等）。

        §15.5：追加 `service_events(close, outcome='unable')`，计划行置 cancelled，
        并同步取消工单（R-ST-8 的 ST_SCHEDULE_DESYNC 守卫口径）。
        """
        _require_columns(self.ds)
        if outcome not in (OUTCOME_UNABLE, OUTCOME_REJECTED):
            raise ServiceAcceptanceError(
                '关闭结果非法：%s' % outcome, code=ERR_CLOSE_OUTCOME,
                outcome=outcome)
        work_order_id = self._resolve_work_order(schedule_id, work_order_id)
        seq = self._event_seq(CLOSE_EVENT_TYPE, schedule_id, close_seq)
        dedupe_key = '%s:%s:close:%s' % (work_order_id, schedule_id, seq)

        # 幂等重放先于状态校验（已 cancelled 的计划行重复提交同一事件应放行）
        existing = self._find_event(dedupe_key)
        if existing:
            return self._replay(existing, schedule_id, dedupe_key)

        schedule = self._load_schedule(schedule_id)
        if str(schedule.get('status') or '') == 'completed':
            raise ServiceAcceptanceError(
                '已完成计划行不可关闭', code=ERR_SCHEDULE_STATUS,
                schedule_id=schedule_id, status=schedule.get('status'))

        now = occurred_at or now_str()
        payload = {
            'kind': CUSTOMER_ACCEPTANCE_KIND,
            'schedule_id': int(schedule_id),
            'qty': 0.0,
            'outcome': outcome,
            'reason': reason or '',
        }
        event_id = str(uuid4())
        self.ds.execute(
            'INSERT INTO %s (id, work_order_id, event_type, occurred_at, actor, '
            'payload, note, dedupe_key, created_at) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)' % EVENT_TABLE,
            (event_id, work_order_id, CLOSE_EVENT_TYPE, now,
             actor if actor not in (None, '') else 'system',
             json.dumps(payload, ensure_ascii=False),
             evidence_ref or reason or '', dedupe_key, now))

        self.ds.execute(
            'UPDATE %s SET status = ? WHERE id = ?' % SCHEDULE_TABLE,
            ('cancelled', schedule['id']))
        self._cancel_work_order(work_order_id, now)
        return {
            'event_id': event_id, 'duplicate': False,
            'schedule_id': int(schedule_id), 'work_order_id': work_order_id,
            'dedupe_key': dedupe_key,
            'accepted_qty': accepted_qty_total(self.ds, schedule_id),
            'outcome': outcome, 'schedule_status': 'cancelled',
        }

    def _cancel_work_order(self, work_order_id: Any, now: str) -> None:
        """计划行取消时同步工单（仅对可取消状态；失败不阻断验收事实）。"""
        try:
            self.ds.execute(
                'UPDATE %s SET status = ?, updated_at = ? WHERE id = ? '
                "  AND LOWER(COALESCE(status, '')) IN "
                "      ('new', 'in progress', 'in_progress', 'waiting')"
                % WORK_ORDER_TABLE, ('Cancelled', now, work_order_id))
        except Exception as exc:  # noqa: BLE001 —— 旧库缺列时仅记录
            logger.info('[service-accept] 工单同步取消失败 wo=%s: %s',
                        work_order_id, exc)

    def _replay(self, event: Dict[str, Any], schedule_id: Any,
                dedupe_key: str) -> Dict[str, Any]:
        schedule = _row(self.ds, 'SELECT * FROM %s WHERE id = ?' % SCHEDULE_TABLE,
                        (schedule_id,)) or {}
        payload = _parse_payload(event.get('payload'))
        return {
            'event_id': event.get('id'), 'duplicate': True,
            'schedule_id': int(schedule_id),
            'work_order_id': event.get('work_order_id'),
            'dedupe_key': dedupe_key,
            'accepted_qty': as_float(schedule.get('accepted_qty')),
            'promised_qty': self._promised_qty(schedule),
            'outcome': payload.get('outcome'),
            'schedule_status': schedule.get('status'),
            'replayed_at': event.get('occurred_at'),
        }

    def _current_status(self, schedule_id: Any) -> Any:
        row = _row(self.ds, 'SELECT status FROM %s WHERE id = ?' % SCHEDULE_TABLE,
                   (schedule_id,))
        return row.get('status') if row else None

    def _write_back(self, schedule: Dict[str, Any], total: float, now: str,
                    actor: Optional[int], evidence_ref: Optional[str]) -> None:
        promised = self._promised_qty(schedule)
        status = str(schedule.get('status') or '')
        next_status = status
        if promised > 0 and total >= promised - QTY_EPS:
            if status == 'planned':
                # 状态机 planned → confirmed → completed，禁止跳级
                self.ds.execute(
                    'UPDATE %s SET status = ? WHERE id = ? AND status = ?'
                    % SCHEDULE_TABLE, ('confirmed', schedule['id'], 'planned'))
            next_status = 'completed'
        elif status == 'planned':
            next_status = 'confirmed'
        self.ds.execute(
            'UPDATE %s SET accepted_qty = ?, accepted_at = ?, accepted_by = ?, '
            'acceptance_evidence_ref = ?, status = ? '
            'WHERE id = ?' % SCHEDULE_TABLE,
            (total, now, actor, evidence_ref or '', next_status,
             schedule['id']))

    def _acceptance_remaining(self, schedule: Dict[str, Any]) -> Optional[float]:
        """履约行剩余可验收量 = qty_requested − qty_cancelled（C9 汇总口径）。"""
        line_id = schedule.get('line_id')
        if line_id is None:
            return None
        line = _row(
            self.ds,
            'SELECT fl.qty_requested, fl.qty_cancelled FROM %s fl '
            'JOIN %s fo ON fo.id = fl.fulfillment_order_id '
            "WHERE fl.order_line_id = ? AND fo.execution_channel = 'acceptance' "
            "  AND COALESCE(fl.status, '') NOT IN ('cancelled', 'rejected') "
            'ORDER BY fl.id LIMIT 1'
            % (FULFILLMENT_LINE_TABLE, FULFILLMENT_ORDER_TABLE),
            (line_id,))
        if not line or line.get('qty_requested') in (None, ''):
            return None
        return as_float(line.get('qty_requested')) - as_float(
            line.get('qty_cancelled'))

    def _advance_fulfillment_line(self, schedule: Dict[str, Any], total: float,
                                  promised: float) -> None:
        line_id = schedule.get('line_id')
        if line_id is None:
            return
        line = _row(
            self.ds,
            'SELECT fl.id, fl.status FROM %s fl '
            'JOIN %s fo ON fo.id = fl.fulfillment_order_id '
            "WHERE fl.order_line_id = ? AND fo.execution_channel = 'acceptance' "
            "  AND COALESCE(fl.status, '') NOT IN ('cancelled', 'rejected', 'fulfilled') "
            'ORDER BY fl.id LIMIT 1' % (FULFILLMENT_LINE_TABLE, FULFILLMENT_ORDER_TABLE),
            (line_id,))
        if not line:
            return
        action = 'complete' if (promised > 0 and total >= promised - QTY_EPS) else 'partial'
        if action == 'partial' and total <= 0:
            return
        from meta.services.fulfillment_order_line_service import (
            FulfillmentOrderLineService)
        try:
            if action == 'partial':
                # 部分验收：把累计验收量作为履约行已完成量（绝对量）
                FulfillmentOrderLineService(self.ds).transition(
                    line['id'], action, quantity=total)
            else:
                FulfillmentOrderLineService(self.ds).transition(line['id'], action)
        except Exception as exc:  # noqa: BLE001 —— 状态已推进时仅记录，不阻断验收事实
            logger.info('[service-accept] 履约行状态推进跳过 line=%s action=%s: %s',
                        line['id'], action, exc)