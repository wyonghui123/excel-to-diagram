# -*- coding: utf-8 -*-
"""客户信用管理公共工具（错误类型 / 金额精度 / JSON / 表探测 / 时间）。"""
from __future__ import annotations

import json
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Dict, Optional
from zoneinfo import ZoneInfo

from meta.core.domain_error import DomainError

QUANT = Decimal('0.0001')
DEFAULT_TZ = 'Asia/Shanghai'

PROFILE_TABLE = 'customer_credit_profiles'
CHECK_LOG_TABLE = 'customer_credit_check_logs'
RELEASE_TABLE = 'customer_credit_release_requests'


class CustomerCreditError(DomainError):
    """客户信用领域错误（携带规范错误码与结构化明细）。"""

    default_http_status = 400

    def __init__(self, code: str, message: str, data: Any = None,
                 http_status: Optional[int] = None):
        super().__init__(code, message, http_status, data)
        self.rule = code

    @property
    def error_code(self) -> str:
        return self.code


def to_dec(value: Any, default: Decimal = Decimal('0')) -> Decimal:
    if value is None or value == '':
        return default
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return default


def q4(value: Any) -> Decimal:
    """四舍五入保留 4 位小数（HALF_UP）。"""
    d = to_dec(value)
    return d.quantize(QUANT, rounding=ROUND_HALF_UP)


def q4_num(value: Any) -> float:
    return float(q4(value))


def q4_str(value: Any) -> str:
    return format(q4(value), 'f')


def json_dumps(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)


def json_loads(text: Any, default: Any = None) -> Any:
    if text in (None, ''):
        return default
    if isinstance(text, (dict, list)):
        return text
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return default


def jsonable(value: Any) -> Any:
    """转换为 JSON 友好结构：Decimal → 4 位小数 float。"""
    if isinstance(value, Decimal):
        return float(q4(value))
    if isinstance(value, dict):
        return {k: jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(v) for v in value]
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value


#: Windows 精简 Python 可能未安装 tzdata，常见业务时区退化为固定偏移
_FIXED_TZ_OFFSETS = {
    'Asia/Shanghai': 8, 'Asia/Chongqing': 8, 'Asia/Hong_Kong': 8,
    'Asia/Taipei': 8, 'Asia/Singapore': 8, 'PRC': 8,
    'UTC': 0, 'Etc/UTC': 0,
}


def is_valid_tz(tz_name: str) -> bool:
    name = str(tz_name or '').strip()
    if not name:
        return False
    try:
        ZoneInfo(name)
        return True
    except Exception:  # noqa: BLE001
        return name in _FIXED_TZ_OFFSETS


def get_tz(tz_name: str = DEFAULT_TZ):
    name = str(tz_name or DEFAULT_TZ).strip() or DEFAULT_TZ
    try:
        return ZoneInfo(name)
    except Exception:  # noqa: BLE001
        hours = _FIXED_TZ_OFFSETS.get(name, _FIXED_TZ_OFFSETS[DEFAULT_TZ])
        return timezone(timedelta(hours=hours))


def now_local(tz_name: str = DEFAULT_TZ) -> datetime:
    return datetime.now(get_tz(tz_name))


def now_text() -> str:
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def today_text(tz_name: str = DEFAULT_TZ) -> str:
    return now_local(tz_name).strftime('%Y-%m-%d')


def parse_date_text(value: Any) -> Optional[date]:
    if value in (None, ''):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if len(text) < 10:
        return None
    try:
        return datetime.strptime(text[:10], '%Y-%m-%d').date()
    except ValueError:
        return None


def parse_datetime_text(value: Any, tz_name: str = DEFAULT_TZ) -> Optional[datetime]:
    """宽松解析日期时间字符串（无时区按业务时区解释）。"""
    if value in (None, ''):
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        text = str(value).strip().replace('T', ' ')
        dt = None
        for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%d'):
            try:
                dt = datetime.strptime(text[:len(fmt) + 2].strip(), fmt)
                break
            except ValueError:
                continue
        if dt is None:
            try:
                dt = datetime.fromisoformat(text)
            except ValueError:
                return None
    tz = get_tz(tz_name)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=tz)
    return dt.astimezone(tz)


def gen_no(prefix: str) -> str:
    """业务编号（外观符合平台编号风格，唯一性由启动时间 + uuid 保证）。"""
    stamp = datetime.now().strftime('%Y%m%d%H%M%S')
    return '%s-%s-%s' % (prefix, stamp, uuid.uuid4().hex[:8].upper())


def table_exists(ds, table: str) -> bool:
    try:
        ds.execute('SELECT 1 FROM %s WHERE 1 = 0' % table)
        return True
    except Exception:  # noqa: BLE001
        return False


def credit_tables_ready(ds) -> bool:
    """核心表存在性探测：旧库/轻量单测夹具未迁移时跳过信用检查（保持旧行为）。"""
    return table_exists(ds, PROFILE_TABLE) and table_exists(ds, CHECK_LOG_TABLE)


def is_pg_ds(ds) -> bool:
    dialect = getattr(ds, 'dialect', None)
    if callable(dialect):
        try:
            dialect = dialect()
        except Exception:  # noqa: BLE001
            dialect = None
    if isinstance(dialect, str) and 'post' in dialect.lower():
        return True
    name = type(ds).__name__.lower()
    return 'postgres' in name or name.startswith('pg')


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


__all__ = [
    'CustomerCreditError', 'DEFAULT_TZ', 'PROFILE_TABLE', 'CHECK_LOG_TABLE',
    'RELEASE_TABLE', 'to_dec', 'q4', 'q4_num', 'q4_str', 'json_dumps',
    'json_loads', 'jsonable', 'now_local', 'now_text', 'today_text',
    'parse_date_text', 'parse_datetime_text', 'gen_no', 'table_exists',
    'get_tz', 'is_valid_tz',
    'credit_tables_ready', 'is_pg_ds', 'utc_now_iso', 'QUANT',
]
