# -*- coding: utf-8 -*-
"""零售（D11）服务层共享工具。

依据: docs/specs/spec-retail-module-scope-2026-12-13.md §12.3 / §12.5

口径:
  · 零售域错误统一为 ``RetailError(code, message, details)``，``code`` 为对外稳定错误码；
  · raw SQL 一律经 :func:`scoped_rows` 注入租户谓词（``apply_tenant_scope``），
    写语句由各服务在 SQL 内显式带 ``tenant_id``；
  · 事务只由 :func:`transaction_scope` 打开，服务内不做 ``BEGIN`` / ``commit``；
  · 本模块不写任何业务表。
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime, time as dtime, timedelta
from typing import Any, Dict, List, Sequence

from meta.core.coercion import now_str
from meta.core.tenant_context import current_tenant_id
from meta.core.tenant_sql_guard import apply_tenant_scope

__all__ = (
    'RetailError', 'ERROR_CLASSES', 'ERROR_CLASS_HTTP',
    'RETRYABLE_ERROR_CLASSES', 'classify_error', 'http_status_for_error',
    'now', 'tenant_id', 'scoped_rows', 'transaction_scope',
    'date_key', 'parse_cutoff', 'resolve_business_date',
)

ERROR_CLASSES = (
    'VALIDATION', 'AUTH', 'NOT_FOUND', 'CONFLICT', 'TRANSIENT', 'INTERNAL',
)
ERROR_CLASS_HTTP = {
    'VALIDATION': 400,
    'AUTH': 401,
    'NOT_FOUND': 404,
    'CONFLICT': 409,
    'TRANSIENT': 503,
    'INTERNAL': 500,
}
RETRYABLE_ERROR_CLASSES = ('TRANSIENT',)

NOT_FOUND_CODES = frozenset({
    'STORE_PROFILE_MISSING', 'STORE_LOCATION_NOT_FOUND',
    'STORE_LOCATION_NOT_STORE', 'STORE_LOCATION_INACTIVE',
    'RETAIL_TXN_NOT_FOUND', 'RETAIL_RETURN_NOT_FOUND',
    'RETAIL_DAY_CLOSE_NOT_FOUND',
})
CONFLICT_CODES = frozenset({
    'RETAIL_DAY_CLOSE_LOCKED', 'RETAIL_RETURN_STATE_INVALID',
    'RETAIL_RETURN_IDEMPOTENCY_CONFLICT', 'RETAIL_RETURN_REVERSAL_CONFLICT',
    'RETAIL_RETURN_EXCHANGE_CONFLICT',
    'RETAIL_RETURN_STOCK_DOC_ALREADY_POSTED',
    'RETAIL_RETURN_STOCK_DOC_STATE_INVALID',
    'RETAIL_RETURN_APPROVAL_TASK_FAILED',
    'RETAIL_RETURN_APPROVAL_RESOLVE_FAILED',
})


def classify_error(code: str) -> str:
    """按稳定错误码归类 6 类 ``error_class``（缺省 ``VALIDATION``）。"""
    text = str(code or '')
    if text == 'OFFLINE_ACTION_FORBIDDEN':
        return 'VALIDATION'
    if text in NOT_FOUND_CODES or text.endswith('_NOT_FOUND'):
        return 'NOT_FOUND'
    if text in CONFLICT_CODES:
        return 'CONFLICT'
    if text.endswith('_FORBIDDEN') or text in (
            'UNAUTHORIZED', 'RETAIL_AUTH_REQUIRED'):
        return 'AUTH'
    if ('TRANSIENT' in text or text.endswith('_TIMEOUT')
            or text.endswith('_BUSY')):
        return 'TRANSIENT'
    if text == 'INTERNAL_ERROR' or text.endswith('_INTERNAL_ERROR'):
        return 'INTERNAL'
    return 'VALIDATION'


def http_status_for_error(error: Any) -> int:
    """错误 → HTTP 状态码（``AUTH`` 按 FORBIDDEN 细分 403/401）。"""
    error_class = getattr(error, 'error_class', 'INTERNAL')
    if error_class == 'AUTH':
        code = str(getattr(error, 'code', '') or '')
        return 403 if code.endswith('_FORBIDDEN') else 401
    return ERROR_CLASS_HTTP.get(error_class, 500)


class RetailError(ValueError):
    """零售域业务错误；``code`` 稳定可对外，``details`` 携带定位信息。"""

    def __init__(self, code: str, message: str,
                 details: Dict[str, Any] = None,
                 error_class: str = None, retryable: bool = None,
                 trace_id: str = None):
        super().__init__('[%s] %s' % (code, message))
        self.code = code
        self.message = message
        self.details = details or {}
        resolved = str(error_class or classify_error(code)).upper()
        self.error_class = (resolved if resolved in ERROR_CLASS_HTTP
                            else 'INTERNAL')
        if retryable is None:
            self.retryable = self.error_class in RETRYABLE_ERROR_CLASSES
        else:
            self.retryable = bool(retryable)
        self.trace_id = trace_id

    def to_dict(self) -> Dict[str, Any]:
        payload = {'code': self.code, 'message': self.message,
                   'details': self.details, 'success': False,
                   'error_class': self.error_class,
                   'retryable': self.retryable}
        if self.trace_id:
            payload['trace_id'] = self.trace_id
        return payload


def now() -> str:
    """平台统一时间戳（秒级字符串）。"""
    return now_str()


def tenant_id() -> int:
    """当前租户 ID（无上下文回落默认租户 1）。"""
    return current_tenant_id()


def date_key(value: Any) -> str:
    """把日期 / 日期时间串截成 ``YYYY-MM-DD``（空值返回空串）。"""
    return str(value or '').strip().replace('T', ' ')[:10]


def parse_cutoff(value: Any) -> dtime:
    """解析营业日切点 ``HH:MM[:SS]``；非法报 ``STORE_DAY_CUTOFF_INVALID``。"""
    text = str(value or '00:00').strip()
    for fmt in ('%H:%M', '%H:%M:%S'):
        try:
            return datetime.strptime(text, fmt).time()
        except ValueError:
            continue
    raise RetailError('STORE_DAY_CUTOFF_INVALID',
                      '营业日切点格式非法（HH:MM[:SS]）: %r' % value,
                      {'field_name': 'day_cutoff_time'})


def resolve_business_date(moment: Any = None,
                          cutoff_time: Any = '00:00') -> str:
    """按营业日切点换算 ``business_date``（早于切点归前一营业日，D-R17）。

    唯一实现（SSOT #2）：班次、交易、日结共用，禁止各处另写换算。
    ``moment`` 可传 ``datetime`` / ``YYYY-MM-DD[ HH:MM[:SS]]``；空值取当前时刻。
    """
    if isinstance(moment, datetime):
        stamp = moment
    elif isinstance(moment, date):
        stamp = datetime.combine(moment, dtime(0, 0))
    elif moment in (None, ''):
        stamp = datetime.now()
    else:
        text = str(moment).strip().replace('T', ' ')
        try:
            stamp = datetime.fromisoformat(text)
        except ValueError as exc:
            raise RetailError('SHIFT_BUSINESS_DATE_INVALID',
                              '营业日格式非法: %r' % moment,
                              {'field_name': 'business_date'}) from exc

    cutoff = parse_cutoff(cutoff_time)
    business_day = stamp.date()
    if stamp.time() < cutoff:
        business_day -= timedelta(days=1)
    return business_day.isoformat()


def _rows(data_source: Any, sql: str, params: Sequence[Any]) -> List[Dict[str, Any]]:
    """兼容 DataSource.query 与裸连接两种情况的行读取。"""
    query = getattr(data_source, 'query', None)
    if callable(query):
        return [dict(row) for row in query(sql, list(params))]
    cursor = data_source.execute(sql, list(params))
    columns = [item[0] for item in (cursor.description or [])]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def scoped_rows(data_source: Any, sql: str, params: Sequence[Any],
                table: str) -> List[Dict[str, Any]]:
    """执行只读 SQL，并由 ``apply_tenant_scope`` 追加 ``tenant_id = ?``。"""
    scoped_sql, scoped_params = apply_tenant_scope(
        sql, list(params), table, data_source=data_source)
    return _rows(data_source, scoped_sql, scoped_params)


@contextmanager
def transaction_scope(data_source: Any):
    """复用 DataSource 事务；无事务能力（裸连接桩）时降级为不加事务。"""
    factory = getattr(data_source, 'transaction', None)
    if not callable(factory):
        yield
        return
    if getattr(data_source, 'in_transaction', False):
        yield
        return
    with factory():
        yield
