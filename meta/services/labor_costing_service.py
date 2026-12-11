# -*- coding: utf-8 -*-
"""工时计价服务 —— `time_entries` 人工成本的唯一计价口径。

依据:
  docs/specs/research-mto-fulfillment-fusion-2026-12-11.md
    §4.5 T4 硬伤 H-T4-2（labor_actual_amount 恒 0 = 劳务零成本）
    §P1 第 6 条（工时费率 → labor_actual_amount 计价）

口径:
  ① 费率优先级：显式 `rate_id`（费率卡行）→ 资源角色匹配生效费率卡行 →
     无可用费率则不写金额（NULL = 未计价）。严禁写 0 冒充「已计价为零」。
  ② 可计价费率行须：`rate_unit='hour'`、所属费率卡 `status='active'`、
     `valid_from <= work_date`（`valid_to` 空 = 长期有效）。
  ③ 资源无角色、或费率行带 `skill_level` 时不做猜测：只匹配角色泛化行
     （`skill_level` 空），避免把高级技工费率套到普通工时。
  ④ 成本 = (minutes - ot_minutes) / 60 × 单价
            + ot_minutes / 60 × 单价 × 加班倍率（空倍率按 1 计）。
  ⑤ 单价 / 倍率随工时行快照，费率卡后续变更不改写历史成本。
  ⑥ 缺表 / 缺列 / 查询异常一律 fail-open 返回 None：旧库未迁移不影响工时落库。
"""
import logging
from typing import Any, Dict, Optional

from meta.core.guard_support import is_empty as _blank
from meta.core.tenant_sql_guard import apply_tenant_scope

logger = logging.getLogger(__name__)

TIME_ENTRY_TABLE = 'time_entries'
RESOURCE_TABLE = 'resources'
RATE_CARD_TABLE = 'rate_cards'
RATE_LINE_TABLE = 'rate_card_lines'

RATE_UNIT_HOUR = 'hour'
CARD_STATUS_ACTIVE = 'active'
MINUTES_PER_HOUR = 60.0


def _float(value: Any, default: float = 0.0) -> float:
    try:
        if _blank(value):
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _cell(row: Any, key: str) -> Any:
    """兼容 dict / sqlite3.Row / tuple 行取值。"""
    try:
        return row[key]
    except (TypeError, IndexError, KeyError):
        return None


class LaborCostingService:
    """按费率卡为工时行计价；只读引用数据，不写费率表。"""

    def __init__(self, data_source):
        self.ds = data_source

    # ------------------------------------------------------------------
    # 对外
    # ------------------------------------------------------------------
    def price(self, entry: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """返回计价字段（rate_id/rate_amount/ot_multiplier/cost_amount）。

        无可用费率、工时为 0 或执行环境缺表时返回 None：调用方应保持字段为空，
        由 `work_order_cost` 的 SUM 口径自然得到 0，而不是落一个假的 0 成本。
        """
        minutes = _float(entry.get('minutes'))
        if minutes <= 0:
            return None
        rate = self.resolve_rate(entry)
        if not rate:
            return None
        rate_amount = _float(rate.get('rate_amount'))
        multiplier = rate.get('ot_multiplier')
        ot_minutes = min(_float(entry.get('ot_minutes')), minutes)
        normal_minutes = minutes - ot_minutes
        multiplier_value = 1.0 if _blank(multiplier) else _float(multiplier, 1.0)
        cost = (normal_minutes / MINUTES_PER_HOUR * rate_amount
                + ot_minutes / MINUTES_PER_HOUR * rate_amount * multiplier_value)
        return {
            'rate_id': rate.get('id'),
            'rate_amount': round(rate_amount, 4),
            'ot_multiplier': (None if _blank(multiplier)
                              else round(_float(multiplier), 4)),
            'cost_amount': round(cost, 2),
        }

    def resolve_rate(self, entry: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """按优先级返回命中的费率卡行（含 id / rate_amount / ot_multiplier）。"""
        work_date = str(entry.get('work_date') or '')[:10]
        explicit = entry.get('rate_id')
        if not _blank(explicit):
            return self._line_by_id(explicit, work_date)
        role = self._resource_role(entry.get('resource_id'))
        if _blank(role):
            return None
        return self._line_by_role(str(role).strip(), work_date)

    # ------------------------------------------------------------------
    # 费率解析
    # ------------------------------------------------------------------
    def _line_by_id(self, rate_id: Any, work_date: str) -> Optional[Dict[str, Any]]:
        line = self._query_line(RATE_LINE_TABLE,
                                'SELECT * FROM %s WHERE id = ? LIMIT 1'
                                % RATE_LINE_TABLE, [rate_id])
        if not line or not self._line_usable(line, work_date):
            return None
        return line

    def _line_by_role(self, role: str, work_date: str) -> Optional[Dict[str, Any]]:
        sql = ("SELECT * FROM %s WHERE rate_unit = ? "
               "AND LOWER(TRIM(job_role)) = ? "
               "AND (skill_level IS NULL OR TRIM(skill_level) = '') "
               "ORDER BY id DESC" % RATE_LINE_TABLE)
        for line in self._query_all(
                RATE_LINE_TABLE, sql, [RATE_UNIT_HOUR, role.lower()]):
            if self._line_usable(line, work_date):
                return line
        return None

    def _line_usable(self, line: Dict[str, Any], work_date: str) -> bool:
        if str(_cell(line, 'rate_unit') or '').strip().lower() != RATE_UNIT_HOUR:
            return False
        card = self._card(_cell(line, 'rate_card_id'))
        if not card:
            return False
        if str(_cell(card, 'status') or '').strip().lower() != CARD_STATUS_ACTIVE:
            return False
        valid_from = str(_cell(card, 'valid_from') or '')[:10]
        valid_to = str(_cell(card, 'valid_to') or '')[:10]
        if valid_from and work_date and work_date < valid_from:
            return False
        if valid_to and work_date and work_date > valid_to:
            return False
        return True

    def _card(self, rate_card_id: Any) -> Optional[Dict[str, Any]]:
        if _blank(rate_card_id):
            return None
        return self._query_line(RATE_CARD_TABLE,
                                'SELECT * FROM %s WHERE id = ? LIMIT 1'
                                % RATE_CARD_TABLE, [rate_card_id])

    def _resource_role(self, resource_id: Any) -> Any:
        if _blank(resource_id):
            return None
        sql, params = apply_tenant_scope(
            'SELECT resource_role FROM %s WHERE id = ? LIMIT 1' % RESOURCE_TABLE,
            [resource_id], RESOURCE_TABLE, data_source=self.ds)
        rows = self._run(sql, params)
        return _cell(rows[0], 'resource_role') if rows else None

    # ------------------------------------------------------------------
    # 数据访问（fail-open）
    # ------------------------------------------------------------------
    def _query_line(self, table: str, sql: str,
                    params: list) -> Optional[Dict[str, Any]]:
        rows = self._query_all(table, sql, params)
        return rows[0] if rows else None

    def _query_all(self, table: str, sql: str, params: list) -> list:
        sql, params = apply_tenant_scope(sql, params, table,
                                        data_source=self.ds)
        return self._run(sql, params)

    def _run(self, sql: str, params: list) -> list:
        try:
            return list(self.ds.query(sql, params) or [])
        except Exception as error:  # noqa: BLE001
            logger.debug('[labor-costing] 费率查询跳过：%s', error)
            return []