# -*- coding: utf-8 -*-
"""单据编号取号（INV-4：ADJ / CNT）—— 与 InventoryPostingService 同口径。

· 序列配置来自 number_sequences，流水状态落在 _sequences（与 NumberSequenceEngine 同表）。
· 取号不单独提交：随调用方事务一起回滚（gapless）→ 走 allocate_in_transaction。
· 令牌渲染、日期格式、分段 / 租户键派生一律由引擎负责，本模块不保留第二套实现。
"""

from datetime import date, datetime
from typing import Any

from meta.core.coercion import is_blank
from meta.core.key_template_engine import _SEQUENCES_TABLE
from meta.core.number_sequence_engine import (
    NumberSequenceEngine, NumberSequenceError)
from meta.services.inventory_guard_service import InventoryError

SEQUENCE_TABLE = _SEQUENCES_TABLE


def _as_date(value: Any) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if is_blank(value):
        return date.today()
    try:
        return datetime.strptime(str(value)[:10], '%Y-%m-%d').date()
    except ValueError:
        return date.today()


def next_document_no(ds, code: str, doc_date: Any = None,
                     default_pattern: str = None) -> str:
    """按序列配置生成单据号；缺配置时使用 default_pattern 兜底。

    与引擎 allocate() 的「独立事务」模式不同，本函数取号随调用方事务提交 /
    回滚（gapless），故使用 allocate_in_transaction()。
    """
    rows = ds.query('SELECT * FROM number_sequences WHERE code = ?', [code])
    rows = [row for row in rows
            if 'status' not in row or row.get('status') == 'active']
    if rows:
        config = dict(rows[0])
    else:
        if not default_pattern:
            raise InventoryError('INV_SEQUENCE_MISSING',
                                 '缺少单据编号序列 %s' % code)
        config = {'code': code, 'pattern': default_pattern,
                  'start_value': 1, 'on_exhaust': 'error'}

    config.setdefault('code', code)
    config.setdefault('on_exhaust', 'error')
    date_field = config.get('date_field') or 'order_date'
    try:
        return NumberSequenceEngine(ds).allocate_in_transaction(
            config, {}, {date_field: _as_date(doc_date)})
    except NumberSequenceError as error:
        message = str(error)
        rule = 'INV_SEQUENCE_EXHAUSTED' if '超出' in message \
            else 'INV_SEQUENCE_MISSING'
        raise InventoryError(rule, message) from error