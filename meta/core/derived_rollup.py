# -*- coding: utf-8 -*-
"""CAP-29 派生汇总回写内核（U-G2a）。

把「子行事实 → 行状态 / 抬头派生字段」的编排收敛为一处：
只读子行 → 派生每行状态 → 行先写、抬头后写 → 返回抬头新值。

硬约束（见 docs/specs/plan-domain-capability-consolidation-2026-11-29.md §18.3）:

1. 状态词表由 `RollupSpec.status_map` 注入，内核不统一枚举
   （`open/received` 与 `not_started/fulfilled` 各自保留）。
2. 只写 `header_fields` + 状态列 + `derived_at`，禁止全字段 UPDATE。
3. `recompute` 不 commit（事务边界由调用方控制）；`check_drift` 只读。
4. 取消级联等单据级语义留在域内，不进本模块。

写入语义（与历史履约服务保持一致）:

- 派生值变化 → 写状态（含声明字段）并刷新 `derived_at` / `updated_at`；
- 派生值不变 → 只刷新 `derived_at`（巡检水位），不动 `updated_at`。
"""

import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Mapping, Optional

from meta.core.batch_runner import iter_batches
from meta.core.tenant_sql_guard import tenant_scoped_execute, tenant_scoped_query

#: 表名 / 列名白名单：只接受普通标识符，避免 spec 拼接出意外 SQL
_IDENT_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')


def _ident(name: str) -> str:
    if not name or not _IDENT_RE.match(str(name)):
        raise ValueError('非法的 SQL 标识符: %r' % (name,))
    return str(name)


@dataclass(frozen=True)
class RollupSpec:
    """一份「子行 → 抬头」派生规格。

    数据读取与派生规则均以钩子注入，默认实现只覆盖最朴素的同表查询；
    数值累计可先调 `core.rollup.sum_by_key`，本模块只做 DB 编排。
    """

    header_table: str
    line_table: str
    parent_field: str = 'order_id'
    header_id_field: str = 'id'
    line_id_field: str = 'id'
    #: 抬头需回写的数值（或其它）列，必须显式声明
    header_fields: tuple = ()
    #: 抬头状态列；`None` 表示只回写数值
    status_field: Optional[str] = None
    #: 状态词表适配：派生值 → 落库值（不配置则原样写入）
    status_map: Mapping[str, str] = field(default_factory=dict)
    #: 抬头派生确认时间水位（`None` 表示不维护）
    derived_at_field: Optional[str] = 'fulfillment_derived_at'
    #: 行状态列；`None` 表示不做行级派生
    line_status_field: Optional[str] = None
    line_derived_at_field: Optional[str] = 'fulfillment_derived_at'
    updated_at_field: Optional[str] = 'updated_at'
    #: 行过滤片段（如 "status <> 'cancelled'"），只用于默认查询
    line_filter: str = ''
    #: (ds, spec, header_id) -> header dict | None
    load_header: Optional[Callable[[Any, 'RollupSpec', Any], Optional[dict]]] = None
    #: (ds, spec, header_id) -> line rows
    fetch_lines: Optional[Callable[[Any, 'RollupSpec', Any], List[dict]]] = None
    #: line row -> 行状态
    derive_line: Optional[Callable[[dict], Optional[str]]] = None
    #: (header, lines) -> {列名: 新值}；lines 已带上派生的行状态
    derive_header: Optional[Callable[[dict, List[dict]], Dict[str, Any]]] = None


@dataclass(frozen=True)
class RollupOutcome:
    """单抬头一次派生的结果（`reconcile` 返回）。"""

    updates: Dict[str, Any]
    lines_written: int
    header_written: bool


def _default_load_header(ds, spec: RollupSpec, header_id: Any) -> Optional[dict]:
    rows = tenant_scoped_query(
        ds,
        'SELECT * FROM %s WHERE %s = ?'
        % (_ident(spec.header_table), _ident(spec.header_id_field)), [header_id])
    return rows[0] if rows else None


def _default_fetch_lines(ds, spec: RollupSpec, header_id: Any) -> List[dict]:
    where = '%s = ?' % _ident(spec.parent_field)
    if spec.line_filter:
        where += ' AND (%s)' % spec.line_filter
    return tenant_scoped_query(
        ds,
        'SELECT * FROM %s WHERE %s ORDER BY %s'
        % (_ident(spec.line_table), where, _ident(spec.line_id_field)), [header_id])


def _touch(ds, table: str, id_field: str, row_id: Any, column: str) -> None:
    tenant_scoped_execute(
        ds,
        "UPDATE %s SET %s = datetime('now') WHERE %s = ?"
        % (_ident(table), _ident(column), _ident(id_field)), [row_id])


def _write_if_changed(ds, *, table: str, id_field: str, row: dict, values: dict,
                      derived_at_field: Optional[str],
                      updated_at_field: Optional[str]) -> bool:
    """只写发生变化的声明列；无变化仅刷新派生水位。"""
    changed = {k: v for k, v in values.items() if row.get(k) != v}
    if not changed:
        if derived_at_field:
            _touch(ds, table, id_field, row.get(id_field), derived_at_field)
        return False

    sets = ['%s = ?' % _ident(column) for column in changed]
    params = list(changed.values())
    if derived_at_field:
        sets.append("%s = datetime('now')" % _ident(derived_at_field))
    if updated_at_field:
        sets.append("%s = datetime('now')" % _ident(updated_at_field))
    params.append(row.get(id_field))
    tenant_scoped_execute(
        ds,
        'UPDATE %s SET %s WHERE %s = ?'
        % (_ident(table), ', '.join(sets), _ident(id_field)), params)
    return True


def _evaluate(ds, spec: RollupSpec, header_id: Any):
    """只读求值：返回 (header, 原始行, 带派生状态的行, 抬头新值)。"""
    load_header = spec.load_header or _default_load_header
    header = load_header(ds, spec, header_id)
    if not header:
        return None

    fetch_lines = spec.fetch_lines or _default_fetch_lines
    raw_lines = fetch_lines(ds, spec, header_id) or []

    derived_lines: List[dict] = []
    for row in raw_lines:
        entry = dict(row)
        if spec.derive_line is not None and spec.line_status_field:
            entry[spec.line_status_field] = spec.derive_line(row)
        derived_lines.append(entry)

    updates: Dict[str, Any] = {}
    if spec.derive_header is not None:
        updates = dict(spec.derive_header(header, derived_lines) or {})
    if spec.status_field and spec.status_field in updates and spec.status_map:
        value = updates[spec.status_field]
        updates[spec.status_field] = spec.status_map.get(value, value)
    return header, raw_lines, derived_lines, updates


def apply_line(ds, spec: RollupSpec, row: dict,
               status: Optional[str] = None) -> Optional[str]:
    """重算单行并落库（不触碰抬头），返回状态；未声明行状态时返回 `None`。"""
    if spec.derive_line is None or not spec.line_status_field:
        return None
    if status is None:
        status = spec.derive_line(row)
    _write_if_changed(
        ds, table=spec.line_table, id_field=spec.line_id_field, row=row,
        values={spec.line_status_field: status},
        derived_at_field=spec.line_derived_at_field,
        updated_at_field=spec.updated_at_field)
    return status


def reconcile(ds, spec: RollupSpec, header_id: Any) -> Optional[RollupOutcome]:
    """重算单抬头并落库；抬头不存在返回 `None`。

    INV-2：先算全部行、先写行，再算并写抬头。
    """
    evaluated = _evaluate(ds, spec, header_id)
    if evaluated is None:
        return None
    header, raw_lines, derived_lines, updates = evaluated

    lines_written = 0
    if spec.derive_line is not None and spec.line_status_field:
        for raw, entry in zip(raw_lines, derived_lines):
            if _write_if_changed(
                    ds, table=spec.line_table, id_field=spec.line_id_field, row=raw,
                    values={spec.line_status_field: entry[spec.line_status_field]},
                    derived_at_field=spec.line_derived_at_field,
                    updated_at_field=spec.updated_at_field):
                lines_written += 1

    header_written = _write_if_changed(
        ds, table=spec.header_table, id_field=spec.header_id_field, row=header,
        values=updates, derived_at_field=spec.derived_at_field,
        updated_at_field=spec.updated_at_field)
    return RollupOutcome(updates=updates, lines_written=lines_written,
                         header_written=header_written)


def recompute(ds, spec: RollupSpec, header_id: Any) -> Optional[Dict[str, Any]]:
    """重算单抬头，返回抬头新值 `{列名: 值}`；抬头不存在返回 `None`。"""
    if header_id is None or header_id == '':
        return None
    outcome = reconcile(ds, spec, header_id)
    return None if outcome is None else outcome.updates


def recompute_all(ds, spec: RollupSpec, *, batch_size: int = 200) -> Dict[str, int]:
    """幂等全量重算（巡检 / 修复入口），按抬头分页避免一次性载入。"""
    id_field = _ident(spec.header_id_field)
    select_sql = 'SELECT %s FROM %s ORDER BY %s LIMIT ? OFFSET ?' % (
        id_field, _ident(spec.header_table), id_field)
    stats = {'headers': 0, 'lines_written': 0, 'headers_written': 0}
    for rows in iter_batches(
            lambda limit, offset: tenant_scoped_query(
                ds, select_sql, [limit, offset]),
            batch_size=batch_size):
        for row in rows:
            outcome = reconcile(ds, spec, row.get(spec.header_id_field))
            if outcome is None:
                continue
            stats['headers'] += 1
            stats['lines_written'] += outcome.lines_written
            stats['headers_written'] += 1 if outcome.header_written else 0
    return stats


def _iter_header_ids(ds, spec: RollupSpec, batch_size: int = 200):
    id_field = _ident(spec.header_id_field)
    select_sql = 'SELECT %s FROM %s ORDER BY %s LIMIT ? OFFSET ?' % (
        id_field, _ident(spec.header_table), id_field)
    for rows in iter_batches(
            lambda limit, offset: tenant_scoped_query(
                ds, select_sql, [limit, offset]),
            batch_size=batch_size):
        for row in rows:
            yield row.get(spec.header_id_field)


def scan(ds, spec: RollupSpec, *, header_id: Any = None, limit: Optional[int] = None,
         batch_size: int = 200) -> Dict[str, Any]:
    """只读巡检：返回漂移清单与扫描统计（供域内拼装巡检报告）。

    `limit=None` 表示不限条数（仍全量扫描计数）。
    """
    report: List[Dict[str, Any]] = []
    scanned = {'headers': 0, 'lines': 0}
    header_ids: List[Any] = []
    line_owner: Dict[Any, Any] = {}

    if header_id is not None and header_id != '':
        header_ids_iter = [header_id]
    else:
        header_ids_iter = _iter_header_ids(ds, spec, batch_size)

    for hid in header_ids_iter:
        evaluated = _evaluate(ds, spec, hid)
        if evaluated is None:
            continue
        header, raw_lines, derived_lines, updates = evaluated
        header_ids.append(header.get(spec.header_id_field, hid))
        scanned['headers'] += 1
        for raw in raw_lines:
            scanned['lines'] += 1
            if spec.line_id_field in raw:
                line_owner[raw.get(spec.line_id_field)] = raw.get(
                    spec.parent_field, hid)

        if spec.status_field and spec.status_field in updates:
            stored = header.get(spec.status_field)
            expected = updates[spec.status_field]
            if stored != expected:
                report.append({'level': 'header', 'id': hid,
                               'field': spec.status_field,
                               'stored': stored, 'expected': expected})

        if spec.derive_line is not None and spec.line_status_field:
            for raw, entry in zip(raw_lines, derived_lines):
                stored = raw.get(spec.line_status_field)
                expected = entry[spec.line_status_field]
                if stored != expected:
                    report.append({'level': 'line',
                                   'id': raw.get(spec.line_id_field),
                                   'header_id': hid,
                                   'field': spec.line_status_field,
                                   'stored': stored, 'expected': expected})

        if limit is not None and len(report) >= limit:
            break
    return {'drift': report, 'scanned': scanned, 'header_ids': header_ids,
            'line_owner': line_owner}


def check_drift(ds, spec: RollupSpec, *, header_id: Any = None,
                limit: int = 100) -> List[Dict[str, Any]]:
    """巡检：列出派生值与库中值不符的行 / 抬头（只读，不写库）。"""
    return scan(ds, spec, header_id=header_id, limit=limit)['drift']