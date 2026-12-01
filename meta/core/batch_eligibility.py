# -*- coding: utf-8 -*-
"""批次可用性纯函数 —— 候选谓词 / 排序 / 过期 / 效期派生（SSOT: S1 / S2）。

口径:
  · 「过期」是派生判定：`expiry_date < as_of`，不新增 quality_status 枚举。
  · `expiry_date IS NULL` 表示不受效期约束，不视为过期。
  · 候选谓词只描述批次事实（生命周期冻结 / 质量 / 效期 / 余额 / 过滤），
    `stock_status` 桶策略由调用方（stock_status_policy）决定。
  · `batches.status` 为冻结字段：仅保留 `closed` 排除，不参与生命周期推进。
  · 本模块无 IO，全部为纯函数，供 stock_availability / batch_selection /
    wave_allocation 共用，避免第四套谓词实现。
"""

from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Sequence, Tuple

CLOSED_LIFECYCLE = 'closed'
QUALITY_UNRESTRICTED = 'unrestricted'

#: 允许排序的批次列（白名单，防注入）
SORTABLE_COLUMNS = (
    'batch_no', 'grade_code', 'expiry_date', 'created_at', 'produced_at',
    'potency_pct',
)

#: 允许过滤的批次物理列（与策略规则 FIELD_KINDS 对齐）
FILTERABLE_COLUMNS = (
    'batch_no', 'status', 'quality_status', 'qty', 'produced_at',
    'expiry_date', 'potency_pct', 'grade_code', 'source', 'parent_batch_id',
    'created_at',
)

FILTER_OPS = ('eq', 'ne', 'gt', 'gte', 'lt', 'lte', 'in', 'between',
              'is_null', 'is_not_null')


def _blank(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    return False


def as_date(value: Any) -> Optional[date]:
    """宽松解析日期；失败返回 None。"""
    if _blank(value):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value).strip()[:10])
    except (TypeError, ValueError):
        return None


def derive_expiry(produced_at: Any,
                  shelf_life_days: Any) -> Optional[date]:
    """效期派生：产出时间 + 保质期天数；任一缺失返回 None。"""
    produced = as_date(produced_at)
    if produced is None or _blank(shelf_life_days):
        return None
    try:
        days = int(shelf_life_days)
    except (TypeError, ValueError):
        return None
    if days < 0:
        return None
    return produced + timedelta(days=days)


def is_expired(expiry_date: Any, as_of: Any = None) -> bool:
    """过期判定：`expiry_date < as_of` 为过期；空效期视为不受约束。"""
    expiry = as_date(expiry_date)
    if expiry is None:
        return False
    base = as_date(as_of) or date.today()
    return expiry < base


def _guard(clause: str, prefix: str, null_batch_ok: bool) -> str:
    """非批次行（LEFT JOIN 后批次列为空）在 null_batch_ok 时放行。"""
    if not null_batch_ok:
        return clause
    return '(%sid IS NULL OR %s)' % (prefix, clause)


def quality_clause(allow_blocked: bool = False, batch_prefix: str = 'bt.',
                   null_batch_ok: bool = False) -> Optional[str]:
    """质量状态谓词：默认仅 unrestricted。"""
    if allow_blocked:
        return None
    clause = '%squality_status = ?' % batch_prefix
    return _guard(clause, batch_prefix, null_batch_ok)


def expiry_clause(as_of: Any = None, include_expired: bool = False,
                  min_remaining_shelf_life_days: Any = None,
                  batch_prefix: str = 'bt.',
                  null_batch_ok: bool = False) -> Tuple[List[str], List[Any]]:
    """效期谓词：过期排除 + 剩余保质期下限（空效期视为不受约束）。"""
    clauses: List[str] = []
    params: List[Any] = []
    base = as_date(as_of) or date.today()
    if not include_expired:
        clauses.append(_guard(
            '(%sexpiry_date IS NULL OR date(%sexpiry_date) >= ?)'
            % (batch_prefix, batch_prefix), batch_prefix, null_batch_ok))
        params.append(base.isoformat())
    if not _blank(min_remaining_shelf_life_days):
        try:
            days = int(min_remaining_shelf_life_days)
        except (TypeError, ValueError):
            days = 0
        if days > 0:
            threshold = (base + timedelta(days=days)).isoformat()
            clauses.append(_guard(
                '(%sexpiry_date IS NULL OR date(%sexpiry_date) >= ?)'
                % (batch_prefix, batch_prefix), batch_prefix, null_batch_ok))
            params.append(threshold)
    return clauses, params


def build_predicate(*, as_of: Any = None, allow_blocked: bool = False,
                    include_expired: bool = False,
                    include_zero_qty: bool = False,
                    min_remaining_shelf_life_days: Any = None,
                    filters: Any = None,
                    batch_prefix: str = 'bt.',
                    balance_prefix: str = 'b.',
                    null_batch_ok: bool = False
                    ) -> Tuple[str, List[Any]]:
    """构造候选批次谓词（不含 stock_status 桶，返回 WHERE 片段与参数）。"""
    clauses: List[str] = [_guard('%sstatus != ?' % batch_prefix,
                                 batch_prefix, null_batch_ok)]
    params: List[Any] = [CLOSED_LIFECYCLE]

    clause = quality_clause(allow_blocked, batch_prefix, null_batch_ok)
    if clause:
        clauses.append(clause)
        params.append(QUALITY_UNRESTRICTED)

    expiry_clauses, expiry_params = expiry_clause(
        as_of, include_expired, min_remaining_shelf_life_days,
        batch_prefix, null_batch_ok)
    clauses.extend(expiry_clauses)
    params.extend(expiry_params)

    if not include_zero_qty:
        clauses.append('(%sqty_on_hand - %sqty_reserved) > 0'
                       % (balance_prefix, balance_prefix))

    spec = filters or {}
    if isinstance(spec, dict):
        _append_named_filters(spec, clauses, params, batch_prefix)
    else:
        for item in spec:
            clause = _filter_clause(item, params, batch_prefix)
            if clause:
                clauses.append(clause)

    return ' AND '.join(clauses), params


def _append_named_filters(spec: Dict[str, Any], clauses: List[str],
                          params: List[Any], prefix: str) -> None:
    """便捷过滤：{'grade_code': ..., 'batch_no_prefix': ...}。"""
    grade_code = spec.get('grade_code')
    if not _blank(grade_code):
        clauses.append('%sgrade_code = ?' % prefix)
        params.append(str(grade_code).strip())
    batch_no_prefix = spec.get('batch_no_prefix')
    if not _blank(batch_no_prefix):
        clauses.append('%sbatch_no LIKE ?' % prefix)
        params.append('%s%%' % str(batch_no_prefix).strip())


def _filter_clause(item: Any, params: List[Any],
                   prefix: str) -> Optional[str]:
    """单条 {field, op, value} 过滤 → SQL 片段（字段 / 算子白名单）。"""
    if not isinstance(item, dict):
        return None
    field = str(item.get('field') or '').strip()
    op = str(item.get('op') or '').strip()
    if field not in FILTERABLE_COLUMNS or op not in FILTER_OPS:
        return None
    column = '%s%s' % (prefix, field)
    if op == 'is_null':
        return '%s IS NULL' % column
    if op == 'is_not_null':
        return '%s IS NOT NULL' % column
    value = item.get('value')
    if op == 'in':
        if not isinstance(value, (list, tuple)) or not value:
            return None
        params.extend(list(value))
        return '%s IN (%s)' % (column, ', '.join(['?'] * len(value)))
    if op == 'between':
        if not isinstance(value, (list, tuple)) or len(value) != 2:
            return None
        params.extend([value[0], value[1]])
        return '%s BETWEEN ? AND ?' % column
    if value is None:
        return None
    params.append(value)
    symbol = {'eq': '=', 'ne': '!=', 'gt': '>', 'gte': '>=',
              'lt': '<', 'lte': '<='}[op]
    return '%s %s ?' % (column, symbol)


def resolve_sort(sort_spec: Any = None,
                 batch_prefix: str = 'bt.') -> str:
    """排序规则 → ORDER BY 片段（不含关键字）。"""
    prefix = batch_prefix

    def nulls_last(column: str) -> List[str]:
        return ['(%s%s IS NULL) ASC' % (prefix, column),
                '%s%s ASC' % (prefix, column)]

    if isinstance(sort_spec, (list, tuple)):
        parts: List[str] = []
        for item in sort_spec:
            if not isinstance(item, dict):
                continue
            field = str(item.get('field') or '').strip()
            if field not in SORTABLE_COLUMNS:
                continue
            direction = 'DESC' if str(item.get('dir') or '').lower() == 'desc' \
                else 'ASC'
            parts.append('(%s%s IS NULL) ASC' % (prefix, field))
            parts.append('%s%s %s' % (prefix, field, direction))
        parts.append('%sid ASC' % prefix)
        return ', '.join(parts)

    key = str(sort_spec or 'fefo').strip().lower()
    if key == 'fifo':
        return ', '.join(nulls_last('created_at'))
    if key == 'lot':
        return '%sbatch_no ASC' % prefix
    if key == 'grade_first':
        return ', '.join(nulls_last('grade_code') + nulls_last('expiry_date'))
    return ', '.join(nulls_last('expiry_date'))


def remaining_shelf_life_days(expiry_date: Any,
                              as_of: Any = None) -> Optional[int]:
    """剩余保质期天数；空效期返回 None。"""
    expiry = as_date(expiry_date)
    if expiry is None:
        return None
    base = as_date(as_of) or date.today()
    return (expiry - base).days