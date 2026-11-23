# -*- coding: utf-8 -*-
"""供应商寄售结算 —— 期间级汇总（兼作消耗建议 / 发票唯一锚点）。

依据: docs/specs/spec-supplier-consignment-2026-11-20.md §3.2 / §4.2 / §6.3 / §13 S6

口径:
  ① `generate`：按供应商 + 期间收集 confirmed 且未被结算引用的消耗行，
     生成 1:1 结算行（只写引用，不复制数量/单价/金额）；
  ② `issue`：把行汇总冻结到表头，对供应商可见，此后成为发票唯一锚点；
  ③ 匹配进度由 `doc_flow_edges` 派生，不落 invoice_id、不设 invoiced 状态；
  ④ `reverse` 仅在无匹配边时允许；红冲即作废（释放消耗行但不改原消耗事实）；
  ⑤ 状态迁移由 `consignment_settlement.yaml` 声明，服务内不做二次状态机。
"""

import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

from meta.core.tenant_sql_guard import apply_tenant_scope
from meta.core.transition_service import TransitionConflict, TransitionService

logger = logging.getLogger(__name__)

STATUS_DRAFT = 'draft'
STATUS_ISSUED = 'issued'
STATUS_CLOSED = 'closed'
STATUS_REVERSED = 'reversed'

FREQUENCY_PARAM = 'inventory.consignment_settlement_frequency'
DEFAULT_FREQUENCY = 'monthly'
FREQUENCIES = ('daily', 'weekly', 'monthly')

CONSIGN_INVALID = 'CONSIGN_INVALID'
CONSIGN_NO_CONSUMPTION = 'CONSIGN_NO_CONSUMPTION'
CONSIGN_STATE_INVALID = 'CONSIGN_STATE_INVALID'
CONSIGN_PERIOD_CLOSED = 'CONSIGN_PERIOD_CLOSED'
CONSIGN_INVOICED_LOCKED = 'CONSIGN_INVOICED_LOCKED'


def _to_int(value: Any) -> int:
    if value is None or value == '':
        return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _num(value: Any) -> float:
    if value is None or value == '':
        return 0.0
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _now() -> str:
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


class ConsignmentSettlementError(ValueError):
    """结算单守卫拒绝写入。`field_name` / `rule` 供前端定位。"""

    def __init__(self, message: str, field_name: str = '', rule: str = ''):
        super().__init__(message)
        self.message = message
        self.field_name = field_name
        self.rule = rule


class ConsignmentSettlementService:
    """寄售结算 generate / issue / close / reverse / confirm_supplier。"""

    def __init__(self, data_source=None):
        self._ds = data_source

    @property
    def ds(self):
        if self._ds is None:
            from meta.core.datasource import get_data_source
            from meta.core.db_path import get_meta_db_path
            self._ds = get_data_source('sqlite', database=get_meta_db_path())
        return self._ds

    def _scoped_query(self, table: str, sql: str,
                      params: Optional[list] = None):
        sql, params = apply_tenant_scope(
            sql, list(params or []), table, data_source=self.ds)
        return self.ds.query(sql, params)

    def _apply_transition(self, action: str, header: Dict[str, Any], *,
                          to_state: str,
                          extra_sets: Optional[Dict[str, Any]] = None) -> None:
        """[P3-2b] 状态写入统一走 TransitionService（guard → CAS）。

        调用方已开事务；CAS 冲突转成领域错误，保持既有 rule 语义。
        """
        try:
            TransitionService(self.ds, 'consignment_settlement',
                              'consignment_settlements').apply(
                action, header.get('id'),
                from_state=str(header.get('status')),
                to_state=to_state, extra_sets=extra_sets or {})
        except TransitionConflict as error:
            raise ConsignmentSettlementError(
                '状态已被并发修改，请刷新后重试', field_name='status',
                rule=CONSIGN_STATE_INVALID) from error

    # ------------------------------------------------------------------
    # 读取
    # ------------------------------------------------------------------
    def _load_header(self, settlement_id: Any = None,
                     settlement_no: Any = None) -> Optional[Dict[str, Any]]:
        if _to_int(settlement_id):
            rows = self._scoped_query(
                'consignment_settlements',
                'SELECT * FROM consignment_settlements WHERE id = ?',
                [_to_int(settlement_id)])
        elif settlement_no:
            rows = self._scoped_query(
                'consignment_settlements',
                'SELECT * FROM consignment_settlements WHERE settlement_no = ?',
                [settlement_no])
        else:
            return None
        return rows[0] if rows else None

    def _load_lines(self, settlement_id: int) -> List[Dict[str, Any]]:
        return self._scoped_query(
            'consignment_settlement_lines',
            'SELECT * FROM consignment_settlement_lines WHERE settlement_id = ? '
            'ORDER BY line_no', [settlement_id])

    def advice_data(self, settlement_id: Any = None) -> Dict[str, Any]:
        """[P2-1 2026-11-21] 消耗建议导出视图（只读）。

        建议单在 issued 后才对供应商可见，因此 draft 一律拒绝；closed
        仍允许补导（供应商存档）。明细按结算行顺序取消耗行快照价。
        """
        header = self._load_header(settlement_id=settlement_id)
        if not header:
            raise ConsignmentSettlementError(
                '结算单不存在', field_name='id', rule='CONSIGN_NOT_FOUND')
        if str(header.get('status')) not in ('issued', 'closed'):
            raise ConsignmentSettlementError(
                '仅已发布或已关闭的结算单可导出消耗建议',
                field_name='status', rule=CONSIGN_STATE_INVALID)
        # 结算行 → 消耗行 → 物料名；跨表 JOIN 用裸 query 避免别名租户谓词歧义
        rows = self.ds.query(
            'SELECT l.line_no, c.consumption_no, c.consumption_date, '
            'c.item_id, i.name AS item_name, c.qty, c.uom_id, c.lot_no, '
            'c.unit_price, c.amount, c.price_source '
            'FROM consignment_settlement_lines l '
            'JOIN consignment_consumption_lines c ON c.id = l.consumption_line_id '
            'LEFT JOIN items i ON i.id = c.item_id '
            'WHERE l.settlement_id = ? ORDER BY l.line_no',
            [int(header['id'])])
        return {'header': header, 'lines': rows}

    def _frequency(self) -> str:
        try:
            from meta.services.control_parameter_service import (
                ControlParameterResolver)
            value = str(ControlParameterResolver(self.ds).resolve(
                FREQUENCY_PARAM, {}) or '').strip().lower()
            if value in FREQUENCIES:
                return value
        except Exception as exc:  # noqa: BLE001 - 参数表缺失
            logger.debug('[consignment] 读取结算频率失败: %s', exc)
        return DEFAULT_FREQUENCY

    @staticmethod
    def _summary(header: Dict[str, Any], *, idempotent: bool,
                 lines: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
        data = {
            'id': _to_int(header.get('id')),
            'settlement_no': header.get('settlement_no'),
            'status': header.get('status'),
            'total_qty': _num(header.get('total_qty')),
            'total_amount': _num(header.get('total_amount')),
            'idempotent': idempotent,
        }
        if lines is not None:
            data['line_count'] = len(lines)
            data['lines'] = lines
        return data

    def _totals(self, settlement_id: int) -> Dict[str, float]:
        rows = self.ds.query(
            'SELECT COALESCE(SUM(l.qty), 0) AS qty, '
            '       COALESCE(SUM(l.amount), 0) AS amount '
            '  FROM consignment_settlement_lines sl '
            '  JOIN consignment_consumption_lines l '
            '    ON l.id = sl.consumption_line_id '
            ' WHERE sl.settlement_id = ?', [settlement_id])
        row = rows[0] if rows else {}
        return {'qty': _num(row.get('qty')), 'amount': _num(row.get('amount'))}

    # ------------------------------------------------------------------
    # generate
    # ------------------------------------------------------------------
    def generate(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """按供应商 + 期间生成草稿结算单（同一期间幂等）。"""
        payload = dict(payload or {})
        org_id = _to_int(payload.get('org_id'))
        supplier_id = _to_int(payload.get('supplier_party_id'))
        period_start = payload.get('period_start')
        period_end = payload.get('period_end')
        if not org_id or not supplier_id or not period_start or not period_end:
            raise ConsignmentSettlementError(
                '结算单必须指定库存组织 / 供应商 / 期间',
                field_name='period_start', rule=CONSIGN_INVALID)

        existing = self._scoped_query(
            'consignment_settlements',
            'SELECT * FROM consignment_settlements WHERE supplier_party_id = ? '
            'AND period_start = ? AND period_end = ?',
            [supplier_id, period_start, period_end])
        if existing:
            header = existing[0]
            if header.get('status') == STATUS_REVERSED:
                raise ConsignmentSettlementError(
                    '该供应商期间已被红冲，不能重新生成结算单',
                    field_name='period_start', rule=CONSIGN_PERIOD_CLOSED)
            return self._summary(header, idempotent=True,
                                 lines=self._load_lines(header['id']))

        rows = self.ds.query(
            'SELECT l.id, l.qty, l.amount, l.consumption_date FROM ('
            '  SELECT l.*, h.consumption_date FROM consignment_consumption_lines l '
            '    JOIN consignment_consumptions h ON h.id = l.consignment_id '
            '   WHERE h.org_id = ? AND h.supplier_party_id = ? '
            "     AND h.status = 'confirmed' "
            '     AND date(h.consumption_date) >= date(?) '
            '     AND date(h.consumption_date) <= date(?) '
            '     AND NOT EXISTS (SELECT 1 FROM consignment_settlement_lines sl '
            '                      WHERE sl.consumption_line_id = l.id)'
            ') l ORDER BY l.consumption_date, l.id',
            [org_id, supplier_id, period_start, period_end])
        if not rows:
            raise ConsignmentSettlementError(
                '期间内没有可结算的已确认消耗行',
                field_name='period_start', rule=CONSIGN_NO_CONSUMPTION)

        from meta.services.document_number_service import DocumentNumberService
        settlement_no = DocumentNumberService(self.ds).allocate_for(
            'consignment_settlement', {'period_end': period_end}, required=True)
        frequency = self._frequency()
        # [DP-04 2026-11-22] 表头合计走 computed: 声明（字段/聚合/精度见 YAML）
        from meta.core.computed_fields import apply_computed
        from meta.core.yaml_loader import get_meta_object
        computed = apply_computed(get_meta_object('consignment_settlement'), rows)
        total_qty = computed['total_qty']
        total_amount = computed['total_amount']

        with self.ds.transaction():
            cur = self.ds.execute(
                'INSERT INTO consignment_settlements '
                '(settlement_no, org_id, supplier_party_id, currency_id, '
                ' period_start, period_end, frequency, total_qty, total_amount, '
                ' status, created_at, updated_at) '
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'draft', ?, ?)",
                [settlement_no, org_id, supplier_id,
                 payload.get('currency_id'), period_start, period_end,
                 frequency, total_qty, total_amount, _now(), _now()])
            settlement_id = cur.lastrowid
            for index, row in enumerate(rows, start=1):
                self.ds.execute(
                    'INSERT INTO consignment_settlement_lines '
                    '(settlement_id, line_no, consumption_line_id, '
                    ' created_at, updated_at) VALUES (?, ?, ?, ?, ?)',
                    [settlement_id, index, _to_int(row.get('id')),
                     _now(), _now()])

        header = self._load_header(settlement_id)
        logger.info('[consignment] 生成结算单 %s（%s 行）',
                    settlement_no, len(rows))
        return self._summary(header, idempotent=False,
                             lines=self._load_lines(settlement_id))

    # ------------------------------------------------------------------
    # issue / close / confirm_supplier
    # ------------------------------------------------------------------
    def issue(self, settlement_id: Any = None,
              settlement_no: Any = None) -> Dict[str, Any]:
        """草稿 → 已发布：汇总冻结到表头。重复发布幂等。"""
        header = self._load_header(settlement_id, settlement_no)
        if not header:
            raise ConsignmentSettlementError(
                '结算单不存在', field_name='settlement_id', rule=CONSIGN_INVALID)
        header_id = _to_int(header.get('id'))
        if header.get('status') == STATUS_ISSUED:
            return self._summary(header, idempotent=True,
                                 lines=self._load_lines(header_id))
        if header.get('status') != STATUS_DRAFT:
            raise ConsignmentSettlementError(
                '仅草稿结算单可发布（当前 %s）' % header.get('status'),
                field_name='status', rule=CONSIGN_STATE_INVALID)
        lines = self._load_lines(header_id)
        if not lines:
            raise ConsignmentSettlementError(
                '结算单没有行，不能发布', field_name='lines',
                rule=CONSIGN_NO_CONSUMPTION)

        totals = self._totals(header_id)
        now = _now()
        with self.ds.transaction():
            # [P3-2b] 状态写入统一走 TransitionService（guard → CAS）
            self._apply_transition(
                'issue', header, to_state=STATUS_ISSUED,
                extra_sets={'total_qty': totals['qty'],
                            'total_amount': totals['amount'],
                            'issued_at': now})

        header = self._load_header(header_id)
        logger.info('[consignment] 发布结算单 %s', header.get('settlement_no'))
        return self._summary(header, idempotent=False, lines=lines)

    def close(self, settlement_id: Any = None,
              settlement_no: Any = None) -> Dict[str, Any]:
        """已发布 → 已关闭（写 updated_at）。"""
        header = self._load_header(settlement_id, settlement_no)
        if not header:
            raise ConsignmentSettlementError(
                '结算单不存在', field_name='settlement_id', rule=CONSIGN_INVALID)
        header_id = _to_int(header.get('id'))
        if header.get('status') == STATUS_CLOSED:
            return self._summary(header, idempotent=True,
                                 lines=self._load_lines(header_id))
        if header.get('status') != STATUS_ISSUED:
            raise ConsignmentSettlementError(
                '仅已发布结算单可关闭（当前 %s）' % header.get('status'),
                field_name='status', rule=CONSIGN_STATE_INVALID)
        with self.ds.transaction():
            # [P3-2b] 状态写入统一走 TransitionService（guard → CAS）
            self._apply_transition('close', header, to_state=STATUS_CLOSED)
        header = self._load_header(header_id)
        return self._summary(header, idempotent=False,
                             lines=self._load_lines(header_id))

    def confirm_supplier(self, settlement_id: Any = None,
                         settlement_no: Any = None) -> Dict[str, Any]:
        """记录供应商确认时间（不阻断开票）。"""
        header = self._load_header(settlement_id, settlement_no)
        if not header:
            raise ConsignmentSettlementError(
                '结算单不存在', field_name='settlement_id', rule=CONSIGN_INVALID)
        header_id = _to_int(header.get('id'))
        if header.get('status') != STATUS_ISSUED:
            raise ConsignmentSettlementError(
                '仅已发布结算单可登记供应商确认（当前 %s）' % header.get('status'),
                field_name='status', rule=CONSIGN_STATE_INVALID)
        if header.get('supplier_confirmed_at'):
            return self._summary(header, idempotent=True,
                                 lines=self._load_lines(header_id))
        with self.ds.transaction():
            self.ds.execute(
                'UPDATE consignment_settlements SET supplier_confirmed_at = ?, '
                'updated_at = ? WHERE id = ?', [_now(), _now(), header_id])
        header = self._load_header(header_id)
        return self._summary(header, idempotent=False,
                             lines=self._load_lines(header_id))

    # ------------------------------------------------------------------
    # reverse
    # ------------------------------------------------------------------
    def reverse(self, settlement_id: Any = None,
                settlement_no: Any = None, reason: str = '') -> Dict[str, Any]:
        """草稿/已发布 → 已红冲；存在发票匹配边时拒绝。"""
        header = self._load_header(settlement_id, settlement_no)
        if not header:
            raise ConsignmentSettlementError(
                '结算单不存在', field_name='settlement_id', rule=CONSIGN_INVALID)
        header_id = _to_int(header.get('id'))
        if header.get('status') == STATUS_REVERSED:
            return self._summary(header, idempotent=True,
                                 lines=self._load_lines(header_id))
        if header.get('status') not in (STATUS_DRAFT, STATUS_ISSUED):
            raise ConsignmentSettlementError(
                '仅草稿 / 已发布结算单可红冲（当前 %s）' % header.get('status'),
                field_name='status', rule=CONSIGN_STATE_INVALID)

        lines = self._load_lines(header_id)
        if lines and self._matched_qty([_to_int(row['id']) for row in lines]) > 0:
            raise ConsignmentSettlementError(
                '结算单已存在发票匹配，必须先红字发票再红冲结算',
                field_name='status', rule=CONSIGN_INVOICED_LOCKED)

        with self.ds.transaction():
            # 释放消耗行（1:1 唯一键占用），消耗事实本身不变
            self.ds.execute(
                'DELETE FROM consignment_settlement_lines WHERE settlement_id = ?',
                [header_id])
            # [P3-2b] 状态写入统一走 TransitionService（guard → CAS）
            self._apply_transition(
                'reverse', header, to_state=STATUS_REVERSED,
                extra_sets={'total_qty': 0, 'total_amount': 0})

        header = self._load_header(header_id)
        logger.info('[consignment] 红冲结算单 %s（%s）',
                    header.get('settlement_no'), reason or '-')
        return self._summary(header, idempotent=False,
                             lines=self._load_lines(header_id))

    def _matched_qty(self, settlement_line_ids: List[int]) -> float:
        placeholders = ', '.join('?' for _ in settlement_line_ids)
        try:
            rows = self.ds.query(
                'SELECT COALESCE(SUM(consumed_qty), 0) AS qty '
                '  FROM v_doc_flow_consumed_qty '
                " WHERE source_bo = 'consignment_settlement_line' "
                '   AND pool = ? AND source_id IN (%s)' % placeholders,
                ['ap_match'] + [str(item) for item in settlement_line_ids])
        except Exception as exc:  # noqa: BLE001 - 视图缺失
            logger.debug('[consignment] 匹配量查询跳过: %s', exc)
            return 0.0
        return _num(rows[0].get('qty')) if rows else 0.0
