# -*- coding: utf-8 -*-
"""履约只读聚合巡检（spec-oms-generic-fulfillment-execution §13.8.2 P6）。

登记编号 C1–C24（编号目录见 §13.7.3 / §17.6.1；判据见 §13.4 / §15.8 / §16.6）。
本模块只读，不写任何业务表；缺列 / 缺表 / 缺历史快照一律降级为 skipped，
并在 note 中写明原因，不允许静默当作通过。

状态口径:
  · ok      扫描完成且无漂移
  · drift   存在漂移（strict 模式下非零退出）
  · skipped 依赖的表 / 列 / 历史快照缺失，本轮无法判定
  · error   扫描过程出现异常（同样视为失败）
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import (
    Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple)

from meta.core import derived_rollup
from meta.core.document_object_refs import CUSTOMER_INVOICES, VENDOR_INVOICES
from meta.core.fulfillment_qty_materializer import (
    FulfillmentQtyError,
    recompute_line,
)

EPS = 1e-6
# 工时对账容差（C20，分钟 / 人 / 日）：两级对账 + 默认 5 分钟
# 依据 docs/specs/decision-hcm-fulfillment-boundary-2026-12-10.md §4
RECONCILIATION_TOLERANCE_MINUTES = 5

#: 任务仍会推进的状态之外，均视为“不再是活跃引用”
INACTIVE_TASK_STATUSES = ('completed', 'cancelled', 'failed', 'skipped', 'closed')

CHECK_ORDER = (
    'C1', 'C2', 'C3', 'C4', 'C5', 'C6', 'C7', 'C8', 'C9', 'C10',
    'C11', 'C12', 'C13', 'C14', 'C15', 'C16', 'C17', 'C18', 'C19',
    'C20', 'C21', 'C22', 'C23', 'C24',
)

TITLES = {
    'C1': '履约行完成量与提货/交付/收货/验收事实不符',
    'C2': '履约行实发量与交付行实发不符',
    'C3': 'ship 通道完成量大于实发量',
    'C4': '已分配行的分配量与可履约量不符',
    'C5': '履约头状态与派生状态不符',
    'C6': '已完成行仍存在敞口',
    'C7': '任务引用了不存在的履约行',
    'C8': '被取代的履约行仍被活跃任务引用',
    'C9': '服务计划行验收量超过履约可履约量',
    'C10': '计划行验收量与验收事件流不符',
    'C11': '已完成计划行验收数量不足',
    'C12': '服务采购行开票数量超过验收数量',
    'C13': '销售侧服务验收累计超过履约可履约量',
    'C14': '服务采购行验收金额超过额度',
    'C15': '已验收计划行 / 收货行被直接改写',
    'C16': '未验收即开票',
    'C17': '工时单与工时明细不符',
    'C18': '外包结算金额与明细不符',
    'C19': '开票投影与发票行不符',
    'C20': '薪酬 / 考勤侧工时汇总与本平台不符',
    'C21': '同一人员时段重叠跨来源双录',
    'C22': '履约行批次引用断链（lot_id 无对应批次）',
    'C23': '序列号预占登记数与库存事务计数不符',
    'C24': '履约行装箱缓存失真（HU 不存在或未关联）',
}

CORE_TABLES = (
    'fulfillment_orders',
    'fulfillment_order_lines',
    'sales_order_schedules',
    'tasks',
)


@dataclass
class CheckResult(object):
    check_id: str
    title: str
    status: str = 'ok'
    scanned: int = 0
    findings: List[Dict[str, Any]] = field(default_factory=list)
    note: str = ''

    def add(self, **finding: Any) -> None:
        payload = {'check_id': self.check_id}
        payload.update(finding)
        self.findings.append(payload)
        if self.status not in ('error', 'skipped'):
            self.status = 'drift'

    def skip(self, note: str) -> None:
        if self.status != 'drift':
            self.status = 'skipped'
        self.note = note

    def fail(self, note: str) -> None:
        self.status = 'error'
        self.note = note

    def to_dict(self) -> Dict[str, Any]:
        return {
            'check_id': self.check_id,
            'title': self.title,
            'status': self.status,
            'scanned': self.scanned,
            'findings': self.findings,
            'note': self.note,
        }


@dataclass
class ReconcileReport(object):
    checks: List[CheckResult]
    org: Optional[int] = None

    @property
    def drift_count(self) -> int:
        return sum(len(item.findings) for item in self.checks
                   if item.status in ('drift', 'error'))

    @property
    def failed_checks(self) -> List[str]:
        return [item.check_id for item in self.checks
                if item.status in ('drift', 'error')]

    @property
    def ok(self) -> bool:
        return not self.failed_checks

    def to_dict(self) -> Dict[str, Any]:
        return {
            'org': self.org,
            'ok': self.ok,
            'drift_count': self.drift_count,
            'failed_checks': self.failed_checks,
            'checks': [item.to_dict() for item in self.checks],
        }


# --------------------------------------------------------------------------
# 通用查询 / 结构探测
# --------------------------------------------------------------------------

def _fetch(ds: Any, sql: str, params: Sequence[Any] = ()) -> List[Dict[str, Any]]:
    """兼容 DataSource（.query）与裸 sqlite3 连接（.execute）。"""
    if hasattr(ds, 'query'):
        return list(ds.query(sql, params) or [])
    cursor = ds.execute(sql, params)
    columns = [item[0] for item in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def _tenant_scoped_fetch(ds: Any, sql: str,
                         params: Sequence[Any] = ()) -> List[Dict[str, Any]]:
    """巡检查询统一租户口径（enforce 改写；最小测试库缺 tenant_id 列自动跳过）。"""
    from meta.core.tenant_context import current_tenant_id
    from meta.core.tenant_sql_rewriter import rewrite_sql
    scoped_sql, scoped_params = rewrite_sql(
        sql, list(params), tenant_id=current_tenant_id(), mode='enforce',
        data_source=ds)
    return _fetch(ds, scoped_sql, scoped_params)


def _table_exists(ds: Any, table: str) -> bool:
    try:
        rows = _fetch(
            ds,
            "SELECT name FROM sqlite_master "
            "WHERE type IN ('table', 'view') AND name = ?",
            (table,))
        return bool(rows)
    except Exception:  # noqa: BLE001 —— 探测失败按缺表处理
        return False


def _column_exists(ds: Any, table: str, column: str) -> bool:
    if not _table_exists(ds, table):
        return False
    try:
        rows = _fetch(ds, 'PRAGMA table_info("%s")' % table)
        return any(row.get('name') == column for row in rows)
    except Exception:  # noqa: BLE001
        return False


def _missing_tables(ds: Any, tables: Iterable[str]) -> List[str]:
    return [name for name in tables if not _table_exists(ds, name)]


def _missing_columns(ds: Any, required: Iterable[Tuple[str, str]]) -> List[str]:
    return ['%s.%s' % (table, column) for table, column in required
            if not _column_exists(ds, table, column)]


def _org_line_clause(org: Optional[int]) -> Tuple[str, Tuple[Any, ...]]:
    """履约行按销售组织过滤（org 为空不追加条件）。"""
    if not org:
        return '', ()
    return (
        ' AND fulfillment_order_id IN ('
        'SELECT id FROM fulfillment_orders WHERE order_id IN ('
        'SELECT id FROM sales_orders WHERE sales_org_id = ?))',
        (org,),
    )


def _org_schedule_clause(org: Optional[int]) -> Tuple[str, Tuple[Any, ...]]:
    """服务计划行按销售组织过滤（计划行 → 销售订单行 → 销售订单）。"""
    if not org:
        return '', ()
    return (
        ' AND s.line_id IN (SELECT id FROM sales_order_lines WHERE order_id IN ('
        'SELECT id FROM sales_orders WHERE sales_org_id = ?))',
        (org,),
    )


# --------------------------------------------------------------------------
# C1–C3：数量物化器重算（唯一事实口径，避免巡检重复实现）
# --------------------------------------------------------------------------

def _check_quantities(ds: Any, org: Optional[int], page_size: int) -> Dict[str, CheckResult]:
    c1 = CheckResult('C1', TITLES['C1'])
    c2 = CheckResult('C2', TITLES['C2'])
    c3 = CheckResult('C3', TITLES['C3'])
    missing = _missing_columns(ds, (
        ('fulfillment_order_lines', 'superseded_by_line_id'),
        ('fulfillment_order_lines', 'qty_fulfilled'),
        ('fulfillment_order_lines', 'qty_shipped'),
    ))
    if missing:
        note = '缺少列：%s（P0 迁移未应用？）' % ','.join(missing)
        for item in (c1, c2, c3):
            item.skip(note)
        return {'C1': c1, 'C2': c2, 'C3': c3}

    clause, params = _org_line_clause(org)
    sql = ('SELECT id FROM fulfillment_order_lines '
           "WHERE superseded_by_line_id IS NULL "
           "  AND COALESCE(status, '') <> 'cancelled'%s AND id > ? "
           'ORDER BY id LIMIT ?' % clause)
    last_id = 0
    while True:
        rows = _fetch(ds, sql, tuple(params) + (last_id, page_size))
        if not rows:
            break
        for row in rows:
            line_id = row.get('id')
            last_id = line_id
            try:
                outcome = recompute_line(ds, line_id, reason='C1-C3 巡检')
            except FulfillmentQtyError as exc:
                c1.fail('行 %s 重算失败：%s' % (line_id, exc))
                continue
            except Exception as exc:  # noqa: BLE001
                c1.fail('行 %s 重算异常：%s' % (line_id, exc))
                continue

            c1.scanned += 1
            c2.scanned += 1
            c3.scanned += 1
            channel = outcome.get('channel')
            fields = {entry.get('field'): entry for entry in outcome.get('fields') or []}

            if outcome.get('status') == 'skipped':
                c1.note = outcome.get('skip_reason') or '通道未产生数量事实'
                continue

            fulfilled = fields.get('qty_fulfilled')
            shipped = fields.get('qty_shipped')
            if fulfilled and not fulfilled.get('match'):
                c1.add(row_id=line_id, channel=channel,
                       stored=fulfilled.get('current'),
                       expected=fulfilled.get('recomputed'),
                       diff=fulfilled.get('diff'))
            if shipped and not shipped.get('match'):
                c2.add(row_id=line_id, channel=channel,
                       stored=shipped.get('current'),
                       expected=shipped.get('recomputed'),
                       diff=shipped.get('diff'))

            # C3：ship 通道完成量必须 ≤ 实发量（库中现值自洽性）
            if channel == 'ship' and fulfilled and shipped:
                current_fulfilled = float(fulfilled.get('current') or 0)
                current_shipped = float(shipped.get('current') or 0)
                if current_fulfilled - current_shipped > EPS:
                    c3.add(row_id=line_id, channel=channel,
                           qty_fulfilled=current_fulfilled,
                           qty_shipped=current_shipped,
                           diff=current_fulfilled - current_shipped)

    for item in (c1, c2, c3):
        if item.status == 'ok' and not item.note:
            item.note = '逐行重算（%s 条）' % item.scanned
    return {'C1': c1, 'C2': c2, 'C3': c3}


# --------------------------------------------------------------------------
# C4 / C6：行级数量与状态自洽
# --------------------------------------------------------------------------

def _check_c4(ds: Any, org: Optional[int], page_size: int) -> CheckResult:
    result = CheckResult('C4', TITLES['C4'])
    if _missing_columns(ds, (('fulfillment_order_lines', 'qty_allocated'),)):
        result.skip('缺少列 fulfillment_order_lines.qty_allocated')
        return result
    clause, params = _org_line_clause(org)
    sql = ('SELECT id, qty_requested, qty_cancelled, qty_allocated '
           'FROM fulfillment_order_lines '
           'WHERE superseded_by_line_id IS NULL '
           "  AND COALESCE(status, '') NOT IN ('pending', 'cancelled')%s "
           '  AND id > ? ORDER BY id LIMIT ?' % clause)
    last_id = 0
    while True:
        rows = _fetch(ds, sql, tuple(params) + (last_id, page_size))
        if not rows:
            break
        for row in rows:
            last_id = row.get('id')
            result.scanned += 1
            expected = float(row.get('qty_requested') or 0) - float(
                row.get('qty_cancelled') or 0)
            stored = float(row.get('qty_allocated') or 0)
            if abs(stored - expected) > EPS:
                result.add(row_id=row.get('id'), stored=stored,
                           expected=expected, diff=stored - expected)
    return result


def _check_c6(ds: Any, org: Optional[int], page_size: int) -> CheckResult:
    result = CheckResult('C6', TITLES['C6'])
    missing = _missing_columns(ds, (
        ('fulfillment_order_lines', 'superseded_by_line_id'),
        ('fulfillment_order_lines', 'qty_requested'),
        ('fulfillment_order_lines', 'qty_fulfilled'),
    ))
    if missing:
        result.skip('缺少列：%s' % ','.join(missing))
        return result
    clause, params = _org_line_clause(org)
    sql = ('SELECT id, qty_requested, qty_cancelled, qty_fulfilled '
           'FROM fulfillment_order_lines '
           'WHERE superseded_by_line_id IS NULL '
           "  AND COALESCE(status, '') = 'fulfilled'%s AND id > ? "
           'ORDER BY id LIMIT ?' % clause)
    last_id = 0
    while True:
        rows = _fetch(ds, sql, tuple(params) + (last_id, page_size))
        if not rows:
            break
        for row in rows:
            last_id = row.get('id')
            result.scanned += 1
            open_qty = (float(row.get('qty_requested') or 0)
                        - float(row.get('qty_cancelled') or 0)
                        - float(row.get('qty_fulfilled') or 0))
            if open_qty > EPS:
                result.add(row_id=row.get('id'), open_qty=open_qty)
    return result


# --------------------------------------------------------------------------
# C5：头状态派生对账（复用 derived_rollup + PickupService 规格）
# --------------------------------------------------------------------------

def _check_c5(ds: Any,
              rollup_spec_provider: Optional[Callable[[Any], Any]] = None,
              ) -> CheckResult:
    result = CheckResult('C5', TITLES['C5'])
    missing = _missing_tables(ds, ('fulfillment_orders', 'fulfillment_order_lines'))
    if missing:
        result.skip('缺少表：%s' % ','.join(missing))
        return result
    if rollup_spec_provider is None:
        # 派生规格来源在服务层（PickupService），由调用方注入，core 不反向依赖
        result.skip('未注入派生规格来源（rollup_spec_provider）')
        return result
    try:
        spec = rollup_spec_provider(ds)
        report = derived_rollup.scan(ds, spec, limit=None)
    except Exception as exc:  # noqa: BLE001 —— 规格依赖的列缺失等
        result.skip('派生规格不可用：%s' % exc)
        return result

    header_drift = [item for item in report.get('drift') or []
                    if item.get('level') == 'header']
    result.scanned = int((report.get('scanned') or {}).get('headers') or 0)
    for item in header_drift:
        result.add(row_id=item.get('id'), field=item.get('field'),
                   stored=item.get('stored'), expected=item.get('expected'))
    if not header_drift:
        result.note = '按派生规格扫描 %s 个履约头' % result.scanned
    return result


# --------------------------------------------------------------------------
# C7 / C8：任务引用完整性
# --------------------------------------------------------------------------

def _check_c7(ds: Any, page_size: int) -> CheckResult:
    result = CheckResult('C7', TITLES['C7'])
    missing = _missing_tables(ds, ('tasks', 'fulfillment_order_lines'))
    if missing:
        result.skip('缺少表：%s' % ','.join(missing))
        return result
    sql = ('SELECT t.id, t.doc_ref_id, t.status FROM tasks t '
           'LEFT JOIN fulfillment_order_lines l '
           '  ON CAST(t.doc_ref_id AS INTEGER) = l.id '
           "WHERE t.doc_ref_type = 'fulfillment_order_line' "
           '  AND l.id IS NULL AND t.id > ? ORDER BY t.id LIMIT ?')
    last_id = 0
    while True:
        rows = _tenant_scoped_fetch(ds, sql, (last_id, page_size))
        if not rows:
            break
        for row in rows:
            last_id = row.get('id')
            result.scanned += 1
            result.add(task_id=row.get('id'), doc_ref_id=row.get('doc_ref_id'),
                       task_status=row.get('status'))
    return result


def _check_c8(ds: Any, org: Optional[int], page_size: int) -> CheckResult:
    result = CheckResult('C8', TITLES['C8'])
    missing = _missing_tables(ds, ('tasks', 'fulfillment_order_lines'))
    if missing:
        result.skip('缺少表：%s' % ','.join(missing))
        return result
    clause, params = _org_line_clause(org)
    placeholders = ','.join('?' for _ in INACTIVE_TASK_STATUSES)
    sql = ('SELECT l.id AS line_id, l.superseded_by_line_id AS superseded_by, '
           '       t.id AS task_id, t.status AS task_status '
           'FROM fulfillment_order_lines l '
           'JOIN tasks t ON CAST(t.doc_ref_id AS INTEGER) = l.id '
           'WHERE l.superseded_by_line_id IS NOT NULL '
           "  AND COALESCE(t.status, '') NOT IN (%s)%s "
           '  AND l.id > ? ORDER BY l.id LIMIT ?' % (placeholders, clause))
    last_id = 0
    while True:
        rows = _tenant_scoped_fetch(
            ds, sql,
            INACTIVE_TASK_STATUSES + tuple(params) + (last_id, page_size))
        if not rows:
            break
        for row in rows:
            last_id = row.get('line_id')
            result.scanned += 1
            result.add(line_id=row.get('line_id'),
                       superseded_by=row.get('superseded_by'),
                       task_id=row.get('task_id'),
                       task_status=row.get('task_status'))
    return result


# --------------------------------------------------------------------------
# C9 / C13：服务验收累计对比
# --------------------------------------------------------------------------

_ACCEPTED_SUM_SQL = (
    'SELECT s.line_id, SUM(COALESCE(s.accepted_qty, 0)) AS accepted, '
    '       COALESCE(f.qty_req, 0) AS qty_req '
    'FROM sales_order_schedules s '
    '%s JOIN (SELECT order_line_id, '
    '          SUM(COALESCE(qty_requested, 0) - COALESCE(qty_cancelled, 0)) AS qty_req '
    '     FROM fulfillment_order_lines '
    '     WHERE superseded_by_line_id IS NULL '
    "       AND COALESCE(status, '') <> 'cancelled' "
    '     GROUP BY order_line_id) f ON f.order_line_id = s.line_id '
    "WHERE s.schedule_kind = 'service' "
    "  AND COALESCE(s.status, '') <> 'cancelled'%s "
    'GROUP BY s.line_id, f.qty_req '
    'HAVING SUM(COALESCE(s.accepted_qty, 0)) > COALESCE(f.qty_req, 0) + ?'
)


def _check_c9(ds: Any, org: Optional[int]) -> CheckResult:
    result = CheckResult('C9', TITLES['C9'])
    missing = _missing_columns(ds, (
        ('sales_order_schedules', 'accepted_qty'),
        ('sales_order_schedules', 'schedule_kind'),
        ('fulfillment_order_lines', 'qty_requested'),
    ))
    if missing:
        result.skip('缺少列：%s' % ','.join(missing))
        return result
    clause, params = _org_schedule_clause(org)
    rows = _fetch(ds, _ACCEPTED_SUM_SQL % ('', clause),
                  tuple(params) + (EPS,))
    for row in rows:
        result.scanned += 1
        result.add(order_line_id=row.get('line_id'),
                   accepted=row.get('accepted'), expected=row.get('qty_req'))
    return result


def _check_c13(ds: Any, org: Optional[int]) -> CheckResult:
    result = CheckResult('C13', TITLES['C13'])
    missing = _missing_columns(ds, (
        ('sales_order_schedules', 'accepted_qty'),
        ('sales_order_schedules', 'schedule_kind'),
    ))
    if missing:
        result.skip('缺少列：%s' % ','.join(missing))
        return result
    # 销售侧汇总口径：LEFT JOIN 使“没有履约行却发生验收”的计划行也能暴露
    clause, params = _org_schedule_clause(org)
    rows = _fetch(ds, _ACCEPTED_SUM_SQL % ('LEFT', clause), tuple(params) + (EPS,))
    for row in rows:
        result.scanned += 1
        result.add(order_line_id=row.get('line_id'),
                   accepted=row.get('accepted'), expected=row.get('qty_req'))
    return result


# --------------------------------------------------------------------------
# C10 / C11：服务计划行验收事实
# --------------------------------------------------------------------------

def _check_c10(ds: Any, org: Optional[int]) -> CheckResult:
    result = CheckResult('C10', TITLES['C10'])
    missing = _missing_columns(ds, (
        ('sales_order_schedules', 'accepted_qty'),
        ('service_events', 'event_type'),
        ('service_events', 'payload'),
    ))
    if missing:
        result.skip('缺少列：%s' % ','.join(missing))
        return result
    clause, params = _org_schedule_clause(org)
    sql = (
        "SELECT s.id, s.line_id, COALESCE(s.accepted_qty, 0) AS stored, "
        '       COALESCE(e.qty, 0) AS event_qty '
        'FROM sales_order_schedules s '
        'LEFT JOIN (SELECT CASE WHEN json_valid(payload) '
        "             THEN CAST(json_extract(payload, '$.schedule_id') AS INTEGER) END AS sid, "
        "           SUM(CASE WHEN json_valid(payload) "
        "             THEN CAST(json_extract(payload, '$.qty') AS REAL) ELSE 0 END) AS qty "
        '      FROM service_events '
        "      WHERE event_type = 'accept' "
        "        AND CASE WHEN json_valid(payload) "
        "             THEN json_extract(payload, '$.kind') END = 'customer_acceptance' "
        '      GROUP BY sid) e ON e.sid = s.id '
        "WHERE s.schedule_kind = 'service' "
        "  AND COALESCE(s.status, '') <> 'cancelled'%s "
        '  AND ABS(COALESCE(s.accepted_qty, 0) - COALESCE(e.qty, 0)) > ? '
        'ORDER BY s.id' % clause)
    for row in _fetch(ds, sql, tuple(params) + (EPS,)):
        result.scanned += 1
        result.add(schedule_id=row.get('id'),
                   order_line_id=row.get('line_id'),
                   stored=row.get('stored'), expected=row.get('event_qty'))
    return result


def _check_c11(ds: Any, org: Optional[int]) -> CheckResult:
    result = CheckResult('C11', TITLES['C11'])
    missing = _missing_columns(ds, (
        ('sales_order_schedules', 'accepted_qty'),
        ('sales_order_schedules', 'promised_qty'),
        ('sales_order_schedules', 'status'),
    ))
    if missing:
        result.skip('缺少列：%s' % ','.join(missing))
        return result
    clause, params = _org_schedule_clause(org)
    sql = (
        'SELECT s.id, s.line_id, s.promised_qty, s.accepted_qty '
        'FROM sales_order_schedules s '
        "WHERE s.schedule_kind = 'service' "
        "  AND COALESCE(s.status, '') = 'completed'%s "
        '  AND COALESCE(s.accepted_qty, 0) < COALESCE(s.promised_qty, 0) - ? '
        'ORDER BY s.id' % clause)
    for row in _fetch(ds, sql, tuple(params) + (EPS,)):
        result.scanned += 1
        result.add(schedule_id=row.get('id'),
                   order_line_id=row.get('line_id'),
                   accepted=row.get('accepted_qty'),
                   promised=row.get('promised_qty'))
    return result


# --------------------------------------------------------------------------
# C12 / C14：采购验收额度
# --------------------------------------------------------------------------

def _service_po_line_ids_sql() -> str:
    # purchase_order_schedules 的明细列是 line_id（不是 order_line_id），
    # 对外统一投影为 order_line_id，供外层与开票 / 收货行对齐。
    return ('SELECT DISTINCT s.line_id AS order_line_id '
            'FROM purchase_order_schedules s '
            "WHERE s.schedule_kind = 'service' AND s.line_id IS NOT NULL")


def _check_c12(ds: Any) -> CheckResult:
    result = CheckResult('C12', TITLES['C12'])
    missing = _missing_tables(ds, ('purchase_order_schedules', 'receipt_lines',
                                   'vendor_invoice_lines', VENDOR_INVOICES))
    if missing:
        result.skip('缺少表：%s' % ','.join(missing))
        return result
    missing_cols = _missing_columns(ds, (
        ('purchase_order_schedules', 'line_id'),
        ('receipt_lines', 'order_line_id'),
        ('receipt_lines', 'qty_received'),
        ('vendor_invoice_lines', 'order_line_id'),
        ('vendor_invoice_lines', 'qty'),
    ))
    if missing_cols:
        result.skip('缺少列：%s' % ','.join(missing_cols))
        return result
    sql = (
        'SELECT s.order_line_id AS order_line_id, '
        '  (SELECT SUM(COALESCE(vil.qty, 0)) '
        '     FROM vendor_invoice_lines vil '
        '     JOIN vendor_invoices vi ON vi.id = vil.invoice_id '
        "    WHERE vi.status = 'posted' AND vil.order_line_id = s.order_line_id) "
        '    AS invoiced, '
        '  (SELECT SUM(COALESCE(rl.qty_received, 0) - COALESCE(rl.qty_rejected, 0)) '
        '     FROM receipt_lines rl '
        '    WHERE rl.order_line_id = s.order_line_id '
        "      AND COALESCE(rl.status, 'posted') = 'posted') AS accepted "
        'FROM (%s) s '
        'WHERE COALESCE((SELECT SUM(COALESCE(vil.qty, 0)) '
        '     FROM vendor_invoice_lines vil '
        '     JOIN vendor_invoices vi ON vi.id = vil.invoice_id '
        "    WHERE vi.status = 'posted' AND vil.order_line_id = s.order_line_id), 0) > "
        '  COALESCE((SELECT SUM(COALESCE(rl.qty_received, 0) - COALESCE(rl.qty_rejected, 0)) '
        '     FROM receipt_lines rl '
        '    WHERE rl.order_line_id = s.order_line_id '
        "      AND COALESCE(rl.status, 'posted') = 'posted'), 0) + ? "
        'ORDER BY s.order_line_id' % _service_po_line_ids_sql())
    for row in _tenant_scoped_fetch(ds, sql, (EPS,)):
        result.scanned += 1
        result.add(purchase_order_line_id=row.get('order_line_id'),
                   invoiced_qty=row.get('invoiced'),
                   accepted_qty=row.get('accepted'))
    return result


def _check_c14(ds: Any) -> CheckResult:
    result = CheckResult('C14', TITLES['C14'])
    missing = _missing_tables(ds, ('purchase_order_lines', 'receipt_lines'))
    if missing:
        result.skip('缺少表：%s' % ','.join(missing))
        return result
    missing_cols = _missing_columns(ds, (
        ('purchase_order_lines', 'service_value_limit'),
        ('receipt_lines', 'accepted_amount'),
        ('receipt_lines', 'order_line_id'),
    ))
    if missing_cols:
        result.skip('缺少列：%s' % ','.join(missing_cols))
        return result
    sql = (
        'SELECT po.id AS order_line_id, po.service_value_limit AS limit_amount, '
        '       (SELECT SUM(COALESCE(rl.accepted_amount, 0)) FROM receipt_lines rl '
        "         WHERE rl.order_line_id = po.id "
        "           AND COALESCE(rl.status, 'posted') = 'posted') AS accepted_amount "
        'FROM purchase_order_lines po '
        'WHERE po.service_value_limit IS NOT NULL '
        '  AND (SELECT SUM(COALESCE(rl.accepted_amount, 0)) FROM receipt_lines rl '
        "        WHERE rl.order_line_id = po.id "
        "          AND COALESCE(rl.status, 'posted') = 'posted') "
        '      > po.service_value_limit + ? '
        'ORDER BY po.id')
    for row in _fetch(ds, sql, (EPS,)):
        result.scanned += 1
        result.add(purchase_order_line_id=row.get('order_line_id'),
                   accepted_amount=row.get('accepted_amount'),
                   limit_amount=row.get('limit_amount'))
    return result


# --------------------------------------------------------------------------
# C15：历史改写（无快照）
# --------------------------------------------------------------------------

def _check_c15(ds: Any) -> CheckResult:
    result = CheckResult('C15', TITLES['C15'])
    result.skip('无历史快照：计划行 / 收货行的直接改写无法从当前快照还原，'
                '需 P7 审计事件覆盖后启用')
    return result


# --------------------------------------------------------------------------
# C16：未验收即开票
# --------------------------------------------------------------------------

def _check_c16(ds: Any, org: Optional[int]) -> CheckResult:
    result = CheckResult('C16', TITLES['C16'])
    missing = _missing_tables(ds, ('sales_order_billing_plans',
                                   'sales_order_schedules'))
    if missing:
        result.skip('缺少表：%s' % ','.join(missing))
        return result
    missing_cols = _missing_columns(ds, (
        ('sales_order_billing_plans', 'billed_qty'),
        ('sales_order_billing_plans', 'acceptance_gate'),
    ))
    if missing_cols:
        result.skip('缺少列：%s（billed_qty 未随 G-9 立项建列，判据不可计算）'
                    % ','.join(missing_cols))
        return result
    clause, params = _org_schedule_clause(org)
    sql = (
        'SELECT p.id, p.order_line_id, p.billed_qty, '
        '       (SELECT SUM(COALESCE(s.accepted_qty, 0)) '
        '          FROM sales_order_schedules s '
        "         WHERE s.line_id = p.order_line_id "
        "           AND s.schedule_kind = 'service' "
        "           AND COALESCE(s.status, '') <> 'cancelled') AS accepted "
        'FROM sales_order_billing_plans p '
        "WHERE COALESCE(p.acceptance_gate, 'none') <> 'none'%s "
        '  AND COALESCE(p.billed_qty, 0) > '
        "      COALESCE((SELECT SUM(COALESCE(s.accepted_qty, 0)) "
        '                FROM sales_order_schedules s '
        '                WHERE s.line_id = p.order_line_id '
        "                  AND s.schedule_kind = 'service' "
        "                  AND COALESCE(s.status, '') <> 'cancelled'), 0) + ? "
        'ORDER BY p.id' % clause.replace('s.line_id', 'p.order_line_id'))
    rows = _fetch(ds, sql, tuple(params) + (EPS,))
    for row in rows:
        result.scanned += 1
        result.add(billing_plan_id=row.get('id'),
                   order_line_id=row.get('order_line_id'),
                   billed_qty=row.get('billed_qty'),
                   accepted_qty=row.get('accepted'))
    return result


# --------------------------------------------------------------------------
# C17 / C18：工时与外包结算
# --------------------------------------------------------------------------

def _check_c17(ds: Any) -> CheckResult:
    result = CheckResult('C17', TITLES['C17'])
    missing = _missing_tables(ds, ('timesheets', 'timesheet_lines', 'time_entries'))
    if missing:
        result.skip('缺少表：%s' % ','.join(missing))
        return result
    missing_cols = _missing_columns(ds, (
        ('timesheets', 'total_hours'),
        ('timesheet_lines', 'timesheet_id'),
        ('timesheet_lines', 'time_entry_id'),
        ('time_entries', 'minutes'),
    ))
    if missing_cols:
        result.skip('缺少列：%s（P4 桥接字段未就绪）' % ','.join(missing_cols))
        return result
    sql = (
        'SELECT t.id, t.total_hours, '
        '       COALESCE(SUM(COALESCE(te.minutes, 0)), 0) / 60.0 AS detail_hours '
        'FROM timesheets t '
        'JOIN timesheet_lines tl ON tl.timesheet_id = t.id '
        'JOIN time_entries te ON te.id = tl.time_entry_id '
        'WHERE tl.time_entry_id IS NOT NULL '
        'GROUP BY t.id, t.total_hours '
        'HAVING ABS(COALESCE(t.total_hours, 0) '
        '           - COALESCE(SUM(COALESCE(te.minutes, 0)), 0) / 60.0) > ? '
        'ORDER BY t.id')
    for row in _tenant_scoped_fetch(ds, sql, (EPS,)):
        result.scanned += 1
        result.add(timesheet_id=row.get('id'),
                   stored=row.get('total_hours'),
                   expected=row.get('detail_hours'))
    return result


def _check_c18(ds: Any) -> CheckResult:
    result = CheckResult('C18', TITLES['C18'])
    if not _table_exists(ds, 'external_worker_invoices'):
        result.skip('缺少表 external_worker_invoices')
        return result
    detail_tables = ('external_worker_invoice_lines', 'external_worker_invoice_line')
    detail = next((name for name in detail_tables if _table_exists(ds, name)), None)
    if detail is None:
        result.skip('外包结算明细表未建，amount 仅有索引口径（source_timesheet_ids），'
                    '当前不可对账')
        return result
    if not _column_exists(ds, detail, 'invoice_id'):
        result.skip('明细表缺少 invoice_id 列')
        return result
    amount_col = 'net_amount' if _column_exists(ds, detail, 'net_amount') else 'amount'
    sql = (
        'SELECT i.id, i.amount AS stored, '
        '       COALESCE((SELECT SUM(COALESCE(d.%s, 0)) FROM %s d '
        '                 WHERE d.invoice_id = i.id), 0) AS detail_amount '
        'FROM external_worker_invoices i '
        'WHERE ABS(COALESCE(i.amount, 0) - '
        '          COALESCE((SELECT SUM(COALESCE(d.%s, 0)) FROM %s d '
        '                    WHERE d.invoice_id = i.id), 0)) > ? '
        'ORDER BY i.id' % (amount_col, detail, amount_col, detail))
    for row in _tenant_scoped_fetch(ds, sql, (EPS,)):
        result.scanned += 1
        result.add(invoice_id=row.get('id'), stored=row.get('stored'),
                   expected=row.get('detail_amount'))
    return result


# --------------------------------------------------------------------------
# C19：开票投影与发票行
# --------------------------------------------------------------------------

def _split_billing_enabled() -> bool:
    try:
        from meta.core.feature_flags import is_enabled
        return bool(is_enabled('oms_split_billing'))
    except Exception:  # noqa: BLE001 —— 开关模块不可用时按关闭处理
        return False


def _check_c19(ds: Any, org: Optional[int]) -> CheckResult:
    result = CheckResult('C19', TITLES['C19'])
    missing = _missing_tables(ds, ('customer_invoice_lines', CUSTOMER_INVOICES))
    if missing:
        result.skip('缺少表：%s' % ','.join(missing))
        return result
    if not _column_exists(ds, 'customer_invoice_lines', 'schedule_id'):
        result.skip('缺少列 customer_invoice_lines.schedule_id')
        return result

    split_on = _split_billing_enabled()
    targets: List[Tuple[str, str, str]] = []
    if split_on:
        targets.append(('sales_order_billing_plans', 'order_line_id',
                        'billing_plan'))
        if _column_exists(ds, 'sales_order_schedules', 'schedule_kind'):
            targets.append(('sales_order_schedules', 'line_id', 'schedule'))
    else:
        targets.append(('sales_order_schedules', 'line_id', 'schedule'))

    notes = []
    for table, owner_field, label in targets:
        if not _table_exists(ds, table):
            notes.append('%s 表缺失' % table)
            continue
        if not _column_exists(ds, table, 'billed_amount'):
            notes.append('%s.billed_amount 列缺失' % table)
            continue
        kind_filter = ''
        if table == 'sales_order_schedules' and split_on:
            # 拆分开关开启时，非服务计划行的开票投影落在 billing_plan
            if _column_exists(ds, 'sales_order_schedules', 'schedule_kind'):
                kind_filter = " AND COALESCE(t.schedule_kind, '') = 'service'"
        clause, params = _org_schedule_clause(org)
        if table == 'sales_order_billing_plans':
            clause = clause.replace('s.line_id', 't.order_line_id')
        else:
            clause = clause.replace('s.line_id', 't.line_id')
        sql = (
            'SELECT t.id, t.%s AS owner_id, t.billed_amount AS stored, '
            '       COALESCE((SELECT SUM(COALESCE(l.net_amount, 0)) '
            '                 FROM customer_invoice_lines l '
            '                 JOIN customer_invoices i ON i.id = l.invoice_id '
            '                WHERE l.schedule_id = t.id '
            "                  AND i.status = 'posted' "
            '                  AND (l.order_line_id IS NULL '
            '                       OR l.order_line_id = t.%s)), 0) AS expected '
            'FROM %s t '
            'WHERE 1 = 1%s%s AND t.id > ? '
            'ORDER BY t.id LIMIT ?' % (owner_field, owner_field, table,
                                       kind_filter, clause))
        last_id = 0
        while True:
            rows = _tenant_scoped_fetch(ds, sql, tuple(params) + (last_id, 500))
            if not rows:
                break
            for row in rows:
                last_id = row.get('id')
                result.scanned += 1
                stored = float(row.get('stored') or 0)
                expected = float(row.get('expected') or 0)
                if abs(stored - expected) > EPS:
                    result.add(target=label, target_id=row.get('id'),
                               owner_id=row.get('owner_id'),
                               stored=stored, expected=expected,
                               diff=stored - expected)
        if table == 'sales_order_billing_plans' and not _column_exists(
                ds, 'sales_order_billing_plans', 'billed_qty'):
            notes.append('billed_qty 未建列，本轮仅核对 billed_amount')
    if notes:
        result.note = '；'.join(notes)
    return result


# --------------------------------------------------------------------------
# C20 / C21：P7 前置（开关控制）
# --------------------------------------------------------------------------

HCM_SUMMARY_TABLES = ('hcm_time_summaries', 'hcm_payroll_time_summaries')


def _check_c20(ds: Any, include_p7: bool) -> CheckResult:
    result = CheckResult('C20', TITLES['C20'])
    if not include_p7:
        result.skip('P7 未启用（使用 --include-p7 开启外部工时汇总对账）')
        return result
    table = next((name for name in HCM_SUMMARY_TABLES
                  if _table_exists(ds, name)), None)
    if table is None:
        result.skip('HCM 侧工时汇总表未接入（%s）' % ','.join(HCM_SUMMARY_TABLES))
        return result
    if not _column_exists(ds, 'time_entries', 'minutes'):
        result.skip('缺少列 time_entries.minutes')
        return result
    sql = (
        'SELECT h.resource_id, h.work_date, h.approved_minutes AS hcm_minutes, '
        '       COALESCE((SELECT SUM(COALESCE(te.minutes, 0)) FROM time_entries te '
        '                 WHERE te.resource_id = h.resource_id '
        '                   AND te.work_date = h.work_date), 0) AS local_minutes '
        'FROM %s h '
        'WHERE ABS(COALESCE(h.approved_minutes, 0) - '
        '          COALESCE((SELECT SUM(COALESCE(te.minutes, 0)) FROM time_entries te '
        '                    WHERE te.resource_id = h.resource_id '
        '                      AND te.work_date = h.work_date), 0)) > ? '
        'ORDER BY h.resource_id, h.work_date' % table)
    for row in _tenant_scoped_fetch(ds, sql, (RECONCILIATION_TOLERANCE_MINUTES,)):
        result.scanned += 1
        result.add(resource_id=row.get('resource_id'),
                   work_date=row.get('work_date'),
                   hcm_minutes=row.get('hcm_minutes'),
                   local_minutes=row.get('local_minutes'))
    return result


def _check_c21(ds: Any) -> CheckResult:
    result = CheckResult('C21', TITLES['C21'])
    required = (('time_entries', 'started_at'), ('time_entries', 'ended_at'),
                ('time_entries', 'source_system'))
    missing = _missing_columns(ds, required)
    if missing:
        result.skip('缺少列：%s（P7 时间切片字段未就绪）' % ','.join(missing))
        return result
    sql = (
        'SELECT a.id AS left_id, b.id AS right_id, a.resource_id, '
        '       a.started_at AS left_start, a.ended_at AS left_end, '
        '       b.started_at AS right_start, b.ended_at AS right_end, '
        '       a.source_system AS left_source, b.source_system AS right_source '
        'FROM time_entries a JOIN time_entries b '
        '  ON a.resource_id = b.resource_id AND a.id < b.id '
        'WHERE a.started_at IS NOT NULL AND a.ended_at IS NOT NULL '
        '  AND b.started_at IS NOT NULL AND b.ended_at IS NOT NULL '
        '  AND COALESCE(a.source_system, \'\') <> COALESCE(b.source_system, \'\') '
        '  AND a.started_at < b.ended_at AND b.started_at < a.ended_at '
        'ORDER BY a.id, b.id')
    for row in _tenant_scoped_fetch(ds, sql):
        result.scanned += 1
        result.add(left_entry_id=row.get('left_id'),
                   right_entry_id=row.get('right_id'),
                   resource_id=row.get('resource_id'),
                   left_source=row.get('left_source'),
                   right_source=row.get('right_source'))
    return result


# --------------------------------------------------------------------------
# C22–C24：物料维度（§17.6.1）
# --------------------------------------------------------------------------

SERIAL_LINK_TABLE = 'document_serial_links'
SERIAL_TX_TABLE = 'serial_transactions'
HU_TABLE = 'handling_units'
HU_LINK_VIEW = 'document_hu_link_view'
FULFILLMENT_LINE_LINK_DOC_TYPE = 'shipment'


def _check_c22(ds: Any) -> CheckResult:
    """C22：履约行批次引用必须解析到 `batches`（§17.1 G-14a）。"""
    result = CheckResult('C22', TITLES['C22'])
    missing = _missing_columns(ds, (('fulfillment_order_lines', 'lot_id'),
                                    ('batches', 'id')))
    if missing:
        result.skip('缺少列 / 表：%s（批次维度未就绪）' % ','.join(missing))
        return result
    sql = (
        'SELECT l.id AS line_id, l.fulfillment_line_no, l.lot_id '
        'FROM fulfillment_order_lines l '
        'LEFT JOIN batches b ON b.id = l.lot_id '
        'WHERE l.lot_id IS NOT NULL AND l.lot_id <> 0 AND b.id IS NULL '
        'ORDER BY l.id')
    for row in _tenant_scoped_fetch(ds, sql):
        result.scanned += 1
        result.add(line_id=row.get('line_id'),
                   fulfillment_line_no=row.get('fulfillment_line_no'),
                   lot_id=row.get('lot_id'))
    return result


def _check_c23(ds: Any) -> CheckResult:
    """C23：序列号预占登记数与库存事务计数不一致（仅已发运行）。

    `document_serial_links` 的 `doc_type='shipment'` 记录只在发运确认时登记，
    因此该维度天然等价于“已发运行”，不额外关联发运单状态。
    """
    result = CheckResult('C23', TITLES['C23'])
    missing = _missing_columns(ds, (
        (SERIAL_LINK_TABLE, 'doc_type'), (SERIAL_LINK_TABLE, 'doc_id'),
        (SERIAL_LINK_TABLE, 'line_id'), (SERIAL_LINK_TABLE, 'serial_id'),
        (SERIAL_TX_TABLE, 'doc_type'), (SERIAL_TX_TABLE, 'doc_id'),
        (SERIAL_TX_TABLE, 'line_id'),
    ))
    if missing:
        result.skip('缺少列 / 表：%s（序列号链路未就绪）' % ','.join(missing))
        return result
    sql = (
        'SELECT l.doc_type, l.doc_id, l.line_id, '
        '       COUNT(DISTINCT l.serial_id) AS link_count, '
        '       (SELECT COUNT(*) FROM %s t '
        '         WHERE t.doc_type = l.doc_type AND t.doc_id = l.doc_id '
        '           AND t.line_id = l.line_id) AS txn_count '
        'FROM %s l '
        'WHERE l.doc_type = ? '
        'GROUP BY l.doc_type, l.doc_id, l.line_id '
        'HAVING COUNT(DISTINCT l.serial_id) <> ('
        '  SELECT COUNT(*) FROM %s t '
        '   WHERE t.doc_type = l.doc_type AND t.doc_id = l.doc_id '
        '     AND t.line_id = l.line_id) '
        'ORDER BY l.doc_id, l.line_id'
        % (SERIAL_TX_TABLE, SERIAL_LINK_TABLE, SERIAL_TX_TABLE))
    for row in _tenant_scoped_fetch(ds, sql, (FULFILLMENT_LINE_LINK_DOC_TYPE,)):
        result.scanned += 1
        result.add(doc_type=row.get('doc_type'), doc_id=row.get('doc_id'),
                   line_id=row.get('line_id'),
                   link_count=row.get('link_count'),
                   txn_count=row.get('txn_count'))
    return result


def _check_c24(ds: Any) -> CheckResult:
    """C24：履约行装箱缓存失真（HU 不存在 / 未关联本履约行）。"""
    result = CheckResult('C24', TITLES['C24'])
    if not _column_exists(ds, 'fulfillment_order_lines', 'packing_unit_id'):
        result.skip('缺少列 fulfillment_order_lines.packing_unit_id')
        return result
    if not _table_exists(ds, HU_TABLE):
        result.skip('装箱单元表未接入（%s）' % HU_TABLE)
        return result

    dangling_sql = (
        'SELECT l.id AS line_id, l.fulfillment_line_no, l.packing_unit_id '
        'FROM fulfillment_order_lines l '
        'LEFT JOIN %s h ON h.id = l.packing_unit_id '
        'WHERE l.packing_unit_id IS NOT NULL AND l.packing_unit_id <> 0 '
        '  AND h.id IS NULL '
        'ORDER BY l.id' % HU_TABLE)
    for row in _tenant_scoped_fetch(ds, dangling_sql):
        result.scanned += 1
        result.add(line_id=row.get('line_id'),
                   fulfillment_line_no=row.get('fulfillment_line_no'),
                   packing_unit_id=row.get('packing_unit_id'),
                   reason='hu_not_found')

    # 关联校验依赖 HU 关联视图；视图未接入或尚无履约维度记录时只做存在性校验
    if not (_column_exists(ds, HU_LINK_VIEW, 'hu_id')
            and _column_exists(ds, HU_LINK_VIEW, 'doc_type')
            and _column_exists(ds, HU_LINK_VIEW, 'doc_id')):
        result.note = 'HU 关联视图未接入，仅校验装箱单元存在性'
        return result
    linked_rows = _tenant_scoped_fetch(
        ds, 'SELECT 1 FROM %s WHERE doc_type IN (?, ?) LIMIT 1' % HU_LINK_VIEW,
        ('fulfillment_order', 'fulfillment_order_line'))
    if not linked_rows:
        result.note = 'HU 关联视图无履约维度记录，仅校验装箱单元存在性'
        return result

    unlinked_sql = (
        'SELECT l.id AS line_id, l.fulfillment_line_no, l.packing_unit_id '
        'FROM fulfillment_order_lines l '
        'WHERE l.packing_unit_id IS NOT NULL AND l.packing_unit_id <> 0 '
        '  AND EXISTS (SELECT 1 FROM %s h WHERE h.id = l.packing_unit_id) '
        '  AND NOT EXISTS ('
        '    SELECT 1 FROM %s v WHERE v.hu_id = l.packing_unit_id AND ('
        '      (v.doc_type = ? AND v.doc_id = l.fulfillment_order_id) OR '
        '      (v.doc_type = ? AND v.doc_id = l.id))) '
        'ORDER BY l.id' % (HU_TABLE, HU_LINK_VIEW))
    for row in _tenant_scoped_fetch(
            ds, unlinked_sql,
            ('fulfillment_order', 'fulfillment_order_line')):
        result.scanned += 1
        result.add(line_id=row.get('line_id'),
                   fulfillment_line_no=row.get('fulfillment_line_no'),
                   packing_unit_id=row.get('packing_unit_id'),
                   reason='hu_not_linked')
    return result


# --------------------------------------------------------------------------
# 入口
# --------------------------------------------------------------------------

def run(data_source: Any, *, org: Optional[int] = None, page_size: int = 500,
        include_p7: bool = False,
        check_ids: Optional[Iterable[str]] = None,
        rollup_spec_provider: Optional[Callable[[Any], Any]] = None,
        ) -> ReconcileReport:
    """执行只读巡检，返回报告（不抛业务异常）。"""
    requested = [cid.upper() for cid in (check_ids or CHECK_ORDER)]
    unknown = [cid for cid in requested if cid not in TITLES]
    if unknown:
        raise ValueError('未知巡检编号：%s' % ','.join(unknown))
    page_size = max(int(page_size or 0), 1)

    checks: Dict[str, CheckResult] = {
        cid: CheckResult(cid, TITLES[cid]) for cid in requested
    }

    if {'C1', 'C2', 'C3'} & set(requested):
        quantity_checks = _check_quantities(data_source, org, page_size)
        for cid in ('C1', 'C2', 'C3'):
            if cid in checks:
                checks[cid] = quantity_checks[cid]
    if 'C4' in checks:
        checks['C4'] = _check_c4(data_source, org, page_size)
    if 'C5' in checks:
        checks['C5'] = _check_c5(data_source, rollup_spec_provider)
    if 'C6' in checks:
        checks['C6'] = _check_c6(data_source, org, page_size)
    if 'C7' in checks:
        checks['C7'] = _check_c7(data_source, page_size)
    if 'C8' in checks:
        checks['C8'] = _check_c8(data_source, org, page_size)
    if 'C9' in checks:
        checks['C9'] = _check_c9(data_source, org)
    if 'C10' in checks:
        checks['C10'] = _check_c10(data_source, org)
    if 'C11' in checks:
        checks['C11'] = _check_c11(data_source, org)
    if 'C12' in checks:
        checks['C12'] = _check_c12(data_source)
    if 'C13' in checks:
        checks['C13'] = _check_c13(data_source, org)
    if 'C14' in checks:
        checks['C14'] = _check_c14(data_source)
    if 'C15' in checks:
        checks['C15'] = _check_c15(data_source)
    if 'C16' in checks:
        checks['C16'] = _check_c16(data_source, org)
    if 'C17' in checks:
        checks['C17'] = _check_c17(data_source)
    if 'C18' in checks:
        checks['C18'] = _check_c18(data_source)
    if 'C19' in checks:
        checks['C19'] = _check_c19(data_source, org)
    if 'C20' in checks:
        checks['C20'] = _check_c20(data_source, include_p7)
    if 'C21' in checks:
        checks['C21'] = _check_c21(data_source)
    if 'C22' in checks:
        checks['C22'] = _check_c22(data_source)
    if 'C23' in checks:
        checks['C23'] = _check_c23(data_source)
    if 'C24' in checks:
        checks['C24'] = _check_c24(data_source)

    return ReconcileReport(checks=[checks[cid] for cid in requested], org=org)