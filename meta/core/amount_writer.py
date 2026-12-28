# -*- coding: utf-8 -*-
"""[P6-B3 2026-12-12] 单据金额回写骨架（行重算 + 抬头汇总）。

下沉自 `meta/services/sales_order_amount_service.py`：SO / 采购订单 / 销售报价 /
供应商发票四条单据共用同一套流程与算术，此前靠继承销售服务复用。

边界（P6 决策，spec §4.4）:
  · 算术统一委托 `core.amount_kernel.compute_line`，本模块只做流程编排、
    主数据查询与落库参数转换（零业务口径）。
  · 5 个「加载 / 汇总 / 写回」钩子为抽象：各域表名与列集合不同，
    不得合并 SQL；子类未实现即 `NotImplementedError`（显式失败，
    不静默回落到销售口径）。同理，金额列集合**不从 YAML 派生**：
    477 个 schema 中仅 7 个声明 `snapshot_fields`，且 `sales_order` 未声明，
    故列集合仍由各域钩子（代码事实）提供，P7 再补声明。
  · 4 个查询钩子（币种精度 / 单据类别 / 税率 / 税码舍入）给出默认实现，
    均为平台主数据单表查询，与单据域无关。

覆写点:
  必须  `_load_line` / `_load_order` / `_sum_lines` / `_write_line` / `_write_order`
  按需  `_line_amounts` / `_header_amounts` / `_currency_decimals` /
        `_document_category` / `_lookup_rate_percent` / `_lookup_tax_rounding`
"""

import logging
from decimal import Decimal
from typing import Any, Dict, Optional

from meta.core.amount_errors import SalesOrderAmountError
from meta.core.amount_kernel import AmountError, compute_line
from meta.core.amount_types import (
    MoneyContext,
    resolve_amount_flags,
    to_storage_number,
)
from meta.core.coercion import as_bool, as_decimal
from meta.core.currency_convert import resolve_currency_meta
from meta.core.tax_rate_resolver import TaxRateMissingError
from meta.core.tenant_sql_guard import tenant_scoped_query
from meta.core.rounding import (
    DEFAULT_AMOUNT_DECIMALS,
    MAX_AMOUNT_DECIMALS,
    is_valid_rounding_mode,
    round_by_mode,
)

logger = logging.getLogger(__name__)

# 精度唯一真源 meta/core/rounding.py；此处仅保留历史名字供本模块引用。
DEFAULT_DECIMALS = DEFAULT_AMOUNT_DECIMALS
_ZERO = Decimal('0')


def _dec(value: Any) -> Decimal:
    return as_decimal(value, _ZERO)


def _round(value: Decimal, decimals: int) -> Decimal:
    """按币种精度四舍五入（负数对称：-2.5 → -3）。"""
    return round_by_mode(value, decimals, 'round')


def _resolve_tax_rounding(mode: Any) -> str:
    """税码舍入模式：严格开关开启时非法值抛错，否则 WARNING 兼容回落。

    兼容期保持旧行为（不中断计算，Spec FR-009 / NFR-003）；
    `AMOUNT_ROUNDING_STRICT=1` 时按 FR-016 抛 `AmountError`。
    """
    if mode in (None, ''):
        return 'half_up'
    if is_valid_rounding_mode(mode):
        return str(mode).strip().lower()
    if resolve_amount_flags().rounding_strict:
        raise AmountError(
            '税码舍入方式非法: %r' % (mode,),
            rule='AMOUNT_ROUNDING_INVALID',
            details={'field': 'tax_rounding', 'value': repr(mode)})
    logger.warning(
        '[sales_order_amount] tax_code.rounding 非法值 %r，回落为 half-up', mode)
    return 'half_up'


def _round_tax(value: Decimal, decimals: int, mode: Optional[str]) -> Decimal:
    """税额舍入：方向按税码的 `tax_code.rounding`，精度按币种。

    非法值 → 兼容期回落 ROUND_HALF_UP + WARNING；严格期抛 `AmountError`
    （Spec FR-009 / NFR-003 / FR-016）；VI 直录税额容差校验复用本函数。
    """
    return round_by_mode(value, decimals, _resolve_tax_rounding(mode))


def _as_float(value: Any) -> Optional[float]:
    """落库参数：sqlite3 不接受 Decimal，统一走存储边界转换（列本身是 REAL）。"""
    if value is None:
        return None
    return to_storage_number(value, backend='sqlite')


def _truthy(value: Any) -> bool:
    """布尔判定（历史 core helper，委托 coercion.as_bool 统一口径）。"""
    return as_bool(value)


def compute_line_amounts(*, qty: Decimal, unit_price: Decimal,
                         price_includes_tax: Any = None,
                         tax_rate_percent: Optional[Decimal] = None,
                         tax_rounding: Optional[str] = None,
                         decimals: int = DEFAULT_DECIMALS,
                         sign: Decimal = Decimal('1'),
                         net_adjustment: Decimal = _ZERO,
                         declared_tax_amount: Optional[Decimal] = None,
                         tax_mode: Any = None,
                         tax_tolerance: Any = None,
                         discount_pct: Any = 0,
                         trace_id: Optional[str] = None) -> Dict[str, Any]:
    """行金额适配层 —— 算术统一委托 `core.amount_kernel.compute_line`。

    本函数保留原签名与返回键（含 `tax_base_amount` 别名），供 SO / PO / VI /
    合同守卫继续调用；公式唯一实现在 `meta/core/amount_kernel.py`（CAP-01）。

    路径 A（默认，不含税价）：`net = R(R(q×p×sign) + 调整额)`；
        `tax = R_tax(net×r/100)`；`gross = net + tax`。
    路径 B（`price_includes_tax` 为真且税率非空，含税价倒算）：
        `gross = R(q×p×sign)`；`net = R(gross/(1+r/100))`；
        `tax = R(gross−net)`。

    `declared_tax_amount / tax_mode / tax_tolerance` 为直录税额扩展点
    （Spec §22.2 规则 2 / R-VI-30）：默认实现不读取，SO/PO 行为逐位不变；
    VI 子类在路径 A 且 `tax_mode='line_direct'` 时校验并采用直录税额。
    """
    inclusive = _truthy(price_includes_tax) and tax_rate_percent is not None
    if tax_rounding not in (None, ''):
        tax_rounding = _resolve_tax_rounding(tax_rounding)
    values = compute_line(
        qty, unit_price, discount_pct=discount_pct,
        tax_rate=tax_rate_percent,
        tax_mode='inclusive' if inclusive else 'exclusive',
        decimals=decimals, rounding='round', tax_rounding=tax_rounding,
        sign=sign, net_adjustment=net_adjustment, trace_id=trace_id)
    return {
        'line_amount': values['line_amount'],
        'discount_amount': values['discount_amount'],
        'net_amount': values['net_amount'],
        'tax_base_amount': values['net_amount'],
        'tax_amount': values['tax_amount'],
        'gross_amount': values['gross_amount'],
    }


class AmountWriter:
    """行金额计算与抬头汇总回写（单据域共用流程）。

    覆写 `_load_line` / `_load_order` / `_currency_decimals` /
    `_document_category` / `_lookup_rate_percent` / `_write_line` / `_write_order`
    即可注入测试数据（不依赖真实库）。

    行 / 抬头的加载与写回（`_load_line` / `_load_order` / `_sum_lines` /
    `_write_line` / `_write_order`）必须由子类实现：表名与列集合随单据域不同，
    合并即改变口径（spec §4.4 差异表）。
    """

    def __init__(self, data_source):
        self.ds = data_source

    # ---------------- 行 ----------------

    def recompute_line(self, line_id: Any) -> Optional[Dict[str, Any]]:
        """重算单行并落库，返回写入的字段（Decimal 原值）。"""
        values = self.preview_line(line_id)
        if values is None:
            return None
        self._write_line(line_id, values)
        return values

    def preview_line(self, line_id: Any) -> Optional[Dict[str, Any]]:
        """只读重算单行（不落库），返回内核中间值。

        金额回溯 `amount-trace` 与显式重算共用本方法，保证「展示口径 = 落库口径」；
        子类覆写 `_line_amounts` 后自动生效（VI 的路径 B / 直录税额同样覆盖）。
        """
        line = self._load_line(line_id)
        if not line:
            return None
        order = self._load_order(line.get('order_id'))
        if not order:
            return None
        return self.preview_line_values(line, order)

    def preview_line_values(self, line: Dict[str, Any],
                            order: Dict[str, Any]) -> Dict[str, Any]:
        """按内存「行 + 抬头」预演行金额（不查行/抬头、不写库）。

        与落库路径共用 `_line_amounts`，供合同守卫 G-11 等写前校验使用；
        税码税率 / 币种精度仍按配置查询（只读）。
        """
        decimals = self._currency_decimals(order.get('currency_id'))
        sign = Decimal('-1') if self._document_category(
            order.get('document_type_id')) == 'return' else Decimal('1')

        qty = _dec(line.get('qty'))
        unit_price = _dec(line.get('unit_price'))

        tax_rate_percent: Optional[Decimal] = None
        tax_rounding: Optional[str] = None
        tax_code_id = line.get('tax_code_id')
        if tax_code_id not in (None, ''):
            try:
                tax_rate_percent = self._lookup_rate_percent(
                    tax_code_id, order.get('order_date'))
            except TaxRateMissingError as exc:
                raise SalesOrderAmountError(
                    str(exc), field_name='tax_code_id',
                    rule='tax_rate_missing') from exc
            if tax_rate_percent is None:
                raise SalesOrderAmountError(
                    f'税码 {tax_code_id} 在订单日期 {order.get("order_date")} '
                    f'无生效税率，无法计算税额',
                    field_name='tax_code_id', rule='tax_rate_missing')
            # [D 2026-10-27] 税额舍入方向按税码配置执行（此前一律 half-up）。
            tax_rounding = self._lookup_tax_rounding(tax_code_id)

        line_id = line.get('id')
        amounts = self._line_amounts(
            qty=qty, unit_price=unit_price,
            price_includes_tax=line.get('price_includes_tax'),
            tax_rate_percent=tax_rate_percent, tax_rounding=tax_rounding,
            decimals=decimals, sign=sign,
            # [ADR-10] 行折扣作为独立 discount_pct 入内核，不预计算塞入调整额；
            # net_adjustment 只表示抬头折扣/附加费分摊额（signed）。
            discount_pct=line.get('discount_percent'),
            net_adjustment=(_dec(line.get('header_discount_amount'))
                            + _dec(line.get('header_surcharge_amount'))),
            # 直录税额扩展（Spec §22.2 / R-VI-30）：SO/PO 加载钩子不返回这两项，
            # 默认实现忽略；VI 子类通过 _load_line / _load_order 提供后启用校验。
            tax_mode=line.get('tax_mode') or order.get('tax_mode'),
            declared_tax_amount=(_dec(line.get('tax_amount'))
                                 if line.get('tax_amount') not in (None, '') else None),
            tax_tolerance=order.get('tax_tolerance_abs'),
            trace_id=(f'line:{line_id}' if line_id is not None else None))
        return {
            **amounts,
            'tax_rate_percent': tax_rate_percent,
        }

    # ---------------- 抬头 ----------------

    def recompute_order(self, order_id: Any) -> Optional[Dict[str, Any]]:
        """按行合计回写抬头三项（R7）。"""
        values = self.preview_order(order_id)
        if values is None:
            return None
        self._write_order(order_id, values)
        return values

    def preview_order(self, order_id: Any) -> Optional[Dict[str, Any]]:
        """只读汇总抬头（不落库），口径与 `recompute_order` 逐位一致。"""
        order = self._load_order(order_id)
        if not order:
            return None
        decimals = self._currency_decimals(order.get('currency_id'))
        net = tax = gross = _ZERO
        for row in self._sum_lines(order_id):
            net += _dec(row.get('net_amount'))
            tax += _dec(row.get('tax_amount'))
            gross += _dec(row.get('gross_amount'))
        values = self._header_amounts(
            sum_net=net, sum_tax=tax, sum_gross=gross,
            supplier_gross=order.get('supplier_gross_amount'),
            decimals=decimals)
        return values

    # ---------------- 算术钩子（可覆写；默认 = 现行 SO/PO 口径） ----------------
    # [D-VI-27 2026-11-12] 采购发票金额复用本内核：VI 子类只覆写加载 / 写回与
    # 这两个钩子，禁止复制公式或新建平行金额服务（R-VI-33）。

    def _line_amounts(self, *, qty: Decimal, unit_price: Decimal,
                      price_includes_tax: Any = None,
                      tax_rate_percent: Optional[Decimal] = None,
                      tax_rounding: Optional[str] = None,
                      decimals: int = DEFAULT_DECIMALS,
                      sign: Decimal = Decimal('1'),
                      net_adjustment: Decimal = _ZERO,
                      declared_tax_amount: Optional[Decimal] = None,
                      tax_mode: Any = None,
                      tax_tolerance: Any = None,
                      discount_pct: Any = 0,
                      trace_id: Optional[str] = None) -> Dict[str, Any]:
        """行金额算术（委托 `compute_line_amounts`；子类覆写本方法仍生效）。"""
        return compute_line_amounts(
            qty=qty, unit_price=unit_price,
            price_includes_tax=price_includes_tax,
            tax_rate_percent=tax_rate_percent, tax_rounding=tax_rounding,
            decimals=decimals, sign=sign, net_adjustment=net_adjustment,
            declared_tax_amount=declared_tax_amount,
            tax_mode=tax_mode, tax_tolerance=tax_tolerance,
            discount_pct=discount_pct, trace_id=trace_id)

    def net_unit_price(self, *, unit_price: Any,
                       price_includes_tax: Any = None,
                       tax_rate_percent: Any = None,
                       decimals: int = DEFAULT_DECIMALS) -> Decimal:
        """不含税单价（价格比较唯一口径，Spec §22.2 规则 7）。

        含税价按 1 单位走 `_line_amounts` 路径 B 倒算，保证与行金额逐位一致；
        子类覆写 `_line_amounts` 后自动生效。不含税价原值返回。
        """
        return self._line_amounts(
            qty=Decimal('1'), unit_price=_dec(unit_price),
            price_includes_tax=price_includes_tax,
            tax_rate_percent=(_dec(tax_rate_percent)
                              if tax_rate_percent is not None else None),
            decimals=decimals)['net_amount']

    def _header_amounts(self, *, sum_net: Decimal, sum_tax: Decimal,
                        sum_gross: Decimal, supplier_gross: Any = None,
                        decimals: int = DEFAULT_DECIMALS,
                        rounding_tolerance: Any = None) -> Dict[str, Any]:
        """抬头金额（默认 = Σ 行三项，逐项按币种精度舍入）。

        SO/PO 只回三项；`supplier_gross / rounding_tolerance` 供 VI 子类覆写。
        子类若增加返回键，必须同时覆写 `_write_order`（默认只写三列）。
        """
        return {
            'net_amount': _round(sum_net, decimals),
            'tax_amount': _round(sum_tax, decimals),
            'gross_amount': _round(sum_gross, decimals),
        }

    # ---------------- 主数据查询（可覆写，便于单测注入） ----------------

    def _money_context(self, currency_id: Any) -> MoneyContext:
        """币种金额上下文（唯一查询入口：租户作用域 `resolve_currency_meta`）。

        非法/越界精度回落 `DEFAULT_DECIMALS`（旧兼容口径，不中断计算）。
        """
        if currency_id in (None, ''):
            return MoneyContext(currency_id=currency_id)
        try:
            meta = resolve_currency_meta(self.ds, currency_id)
        except Exception as e:  # noqa: BLE001 - 主数据不可用不得阻断金额重算
            logger.warning(f'[sales_order_amount] 读取币种精度失败: {e}')
            return MoneyContext(currency_id=currency_id)
        if not meta:
            return MoneyContext(currency_id=currency_id)
        raw = meta.get('decimal_places')
        try:
            decimals = int(raw)
        except (TypeError, ValueError):
            decimals = DEFAULT_DECIMALS
        if decimals < 0 or decimals > MAX_AMOUNT_DECIMALS:
            decimals = DEFAULT_DECIMALS
        return MoneyContext(
            currency_id=meta.get('id') if meta.get('id') is not None else currency_id,
            currency_code=meta.get('code') or '',
            decimals=decimals, rounding='half_up', source='currency')

    def _currency_decimals(self, currency_id: Any) -> int:
        return self._money_context(currency_id).decimals

    def _document_category(self, document_type_id: Any) -> Optional[str]:
        if document_type_id in (None, ''):
            return None
        try:
            rows = tenant_scoped_query(self.ds, 
                'SELECT document_category FROM type_definitions WHERE id = ?',
                [document_type_id])
        except Exception as e:
            logger.warning(f'[sales_order_amount] 读取单据类别失败: {e}')
            return None
        return rows[0].get('document_category') if rows else None

    def _lookup_rate_percent(self, tax_code_id: Any,
                             order_date: Any) -> Optional[Decimal]:
        """取 [effective_from, effective_to) 覆盖订单日期的税率（B1-2 委托唯一解析器）。"""
        from meta.core.tax_rate_resolver import resolve_tax_rate
        row = resolve_tax_rate(self.ds, tax_code_id, order_date)
        if not row:
            return None
        return _dec(row.get('rate_percent'))

    def _lookup_tax_rounding(self, tax_code_id: Any) -> Optional[str]:
        """取税码的舍入方式（`tax_code.rounding`）。

        [D 2026-10-27] 补齐该字段的执行消费方（此前是死字段）。
        查不到 / 查失败 → 返回 None，调用方按 half-up 处理（回落默认，不中断）。
        """
        try:
            rows = tenant_scoped_query(self.ds, 
                'SELECT rounding FROM tax_codes WHERE id = ?', [tax_code_id])
        except Exception as e:
            logger.warning(f'[sales_order_amount] 读取税码舍入方式失败: {e}')
            return None
        if not rows:
            return None
        return rows[0].get('rounding')

    # ---------------- 加载 / 写回（必须由子类实现） ----------------

    def _load_line(self, line_id: Any) -> Optional[Dict[str, Any]]:
        raise NotImplementedError(
            f'{type(self).__name__} 未实现 _load_line：行表名与列集合随单据域不同，'
            '必须由子类提供')

    def _load_order(self, order_id: Any) -> Optional[Dict[str, Any]]:
        raise NotImplementedError(
            f'{type(self).__name__} 未实现 _load_order：抬头表名与列集合随单据域不同，'
            '必须由子类提供')

    def _sum_lines(self, order_id: Any):
        raise NotImplementedError(
            f'{type(self).__name__} 未实现 _sum_lines：行表名随单据域不同，'
            '必须由子类提供')

    def _write_line(self, line_id: Any, values: Dict[str, Any]) -> None:
        raise NotImplementedError(
            f'{type(self).__name__} 未实现 _write_line：行表名与列集合随单据域不同，'
            '必须由子类提供')

    def _write_order(self, order_id: Any, values: Dict[str, Any]) -> None:
        raise NotImplementedError(
            f'{type(self).__name__} 未实现 _write_order：抬头表名与列集合随单据域不同，'
            '必须由子类提供')


__all__ = [
    'AmountWriter', 'DEFAULT_DECIMALS', 'compute_line_amounts',
]