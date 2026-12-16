"""销售报价单取价服务（零新增定价引擎）

依据: docs/specs/spec-sales-quotation-object-model-2026-11-17.md v1.4 §6

做法: 继承 `SalesOrderPricingService`，只切换表名 / 列名 / 写回字段：
  - 报价行没有 `price_trace`（Spec v1.2 决策：回放唯一源 = calc_result/calc_detail），
    因此 `_write_line` 丢弃 trace，只写 unit_price / price_source。
  - 报价头用 quote_id / quote_date；汇总状态由 `_aggregate_status` 按
    price_source 计算（pending/determined/manual；无 trace 不产生 failed）。
"""

import json
import logging

from meta.core.line_items import LineItems
from meta.core.tenant_sql_guard import tenant_scoped_execute, tenant_scoped_query
from meta.services.sales_order_pricing_service import SalesOrderPricingService

from meta.services.sales_quotation_amount_service import (
    SalesQuotationAmountService,
)

logger = logging.getLogger(__name__)

QUOTE_TABLE = 'sales_quotations'
LINE_TABLE = 'sales_quotation_lines'

#: [CPQ T1/T2] 配置快照结构版本（快照自身格式版本，非配置 revision）
CONFIG_SNAPSHOT_VERSION = 'v1'
#: 配置来源合法取值（优先读 context_json.source，缺失时按 structure_id 推断）
CONFIG_SOURCES = ('constraint', 'bom', 'external')


def _json_obj(raw):
    """JSON 字符串 / dict → dict；非法值一律返回空 dict。"""
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        loaded = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return loaded if isinstance(loaded, dict) else {}

STATUS_PENDING = 'pending'
STATUS_DETERMINED = 'determined'
STATUS_MANUAL = 'manual'
SOURCE_MANUAL = 'manual'
SOURCE_RATE_TABLE = 'rate_table'


class SalesQuotationPricingService(SalesOrderPricingService):
    """报价行取价与抬头定价状态汇总。"""

    #: calc_results 的宿主单据类型（成本 / 毛利回放按此过滤）
    DOCUMENT_TYPE = 'sales_quotation'

    def __init__(self, data_source, determination=None, amount_service=None):
        super().__init__(
            data_source,
            determination=determination,
            amount_service=amount_service or SalesQuotationAmountService(data_source),
        )

    # ------------------------------------------------------------------
    # 查询钩子
    # ------------------------------------------------------------------
    def price_line(self, line_id, *, force=False, order=None, resolved=None):
        """取价后同步冻结配置快照（T1/T2）；配置变更时随重取价刷新。"""
        result = super().price_line(
            line_id, force=force, order=order, resolved=resolved)
        self._snapshot_configuration(line_id)
        return result

    def _snapshot_configuration(self, line_id):
        """按行上的 configuration_id 冻结一次配置快照（失败只告警不阻断）。"""
        try:
            line = self._load_line(line_id)
        except Exception as e:  # noqa: BLE001 - 快照失败不应影响取价
            logger.warning(
                '[sales_quotation_pricing] 读取报价行失败，跳过配置快照: %s', e)
            return
        if not line:
            return
        configuration_id = line.get('configuration_id')
        if configuration_id in (None, ''):
            return
        try:
            snapshot = self._build_config_snapshot(configuration_id)
        except Exception as e:  # noqa: BLE001 - 快照失败不应影响取价
            logger.warning(
                '[sales_quotation_pricing] 构建配置快照失败: %s', e)
            return
        if not snapshot:
            return
        try:
            self._write_line(line_id, {
                'config_snapshot': snapshot,
                'config_snapshot_version': CONFIG_SNAPSHOT_VERSION,
            })
        except Exception as e:  # noqa: BLE001 - 快照失败不应影响取价
            logger.warning(
                '[sales_quotation_pricing] 写入配置快照失败: %s', e)

    def _build_config_snapshot(self, configuration_id):
        """读取配置实例，产出可跨单据复制的自包含快照。"""
        rows = tenant_scoped_query(
            self.ds,
            'SELECT id, model_item_id, structure_id, revision, config_hash, '
            'source_level, match_policy_used, solved_at, frozen_at, status, '
            'context_json, validation_result_json '
            'FROM configurations WHERE id = ?', [configuration_id])
        if not rows:
            return None
        row = rows[0]
        context = _json_obj(row.get('context_json'))
        source = context.get('source')
        if source not in CONFIG_SOURCES:
            source = 'bom' if row.get('structure_id') else 'constraint'
        return {
            'configuration_id': row.get('id'),
            'source': source,
            'model_ref': {
                'item_id': row.get('model_item_id'),
                'structure_id': row.get('structure_id'),
                'revision': row.get('revision'),
            },
            'config_hash': row.get('config_hash'),
            'source_level': row.get('source_level'),
            'match_policy_used': row.get('match_policy_used'),
            'solved_at': row.get('solved_at'),
            'frozen_at': row.get('frozen_at'),
            'status': row.get('status'),
            'validation_result': _json_obj(row.get('validation_result_json')),
        }

    def _load_line(self, line_id):
        line = LineItems(self.ds, 'sales_quotation').load_one(
            line_id,
            columns=('id, quote_id, line_no, item_id, qty, unit_price, '
                     'price_source, line_type_id, configuration_id, '
                     'discount_percent, status'))
        if line:
            line['order_id'] = line.get('quote_id')
        return line

    def _load_order(self, order_id):
        rows = tenant_scoped_query(
            self.ds,
            'SELECT id, status, document_type_id, quote_date AS order_date, '
            'price_date, currency_id, sales_org_id, customer_account_id, '
            'price_list_id, pricing_procedure_id, exchange_rate, '
            'exchange_rate_type, exchange_rate_date '
            'FROM %s WHERE id = ?' % QUOTE_TABLE, [order_id])
        return rows[0] if rows else None

    def _lines_for_order(self, order_id):
        rows = LineItems(self.ds, 'sales_quotation').load(
            order_id,
            columns=('id, quote_id, line_no, item_id, qty, unit_price, '
                     'price_source, line_type_id, status'))
        for row in rows:
            row['order_id'] = row.get('quote_id')
        return rows

    # ------------------------------------------------------------------
    # 写回钩子
    # ------------------------------------------------------------------
    def _write_line(self, line_id, values):
        sets, params = [], []
        if 'unit_price' in values:
            sets.append('unit_price = ?')
            params.append(values['unit_price'])
        if 'price_source' in values:
            sets.append('price_source = ?')
            params.append(values['price_source'])
        # [CPQ T1] 行级取价快照（json）：报价行无 price_trace 列，快照即回放源
        if 'price_snapshot' in values:
            sets.append('price_snapshot = ?')
            snapshot = values['price_snapshot']
            params.append(snapshot if isinstance(snapshot, str)
                          else json.dumps(snapshot, ensure_ascii=False))
        # [CPQ T1/T2] 配置快照与结构版本
        if 'config_snapshot' in values:
            sets.append('config_snapshot = ?')
            config_snapshot = values['config_snapshot']
            params.append(config_snapshot if isinstance(config_snapshot, str)
                          else json.dumps(config_snapshot, ensure_ascii=False))
        if 'config_snapshot_version' in values:
            sets.append('config_snapshot_version = ?')
            params.append(values['config_snapshot_version'])
        # price_trace 不落库：回放唯一事实源是 calc_result / calc_detail
        if not sets:
            return
        sets.append("updated_at = datetime('now')")
        params.append(line_id)
        tenant_scoped_execute(
            self.ds,
            'UPDATE %s SET %s WHERE id = ?' % (LINE_TABLE, ', '.join(sets)),
            params)

    def _write_order(self, order_id, values):
        if not values:
            return
        allowed = {
            'pricing_status', 'price_list_id', 'pricing_procedure_id',
            'exchange_rate', 'exchange_rate_type', 'exchange_rate_date',
        }
        values = {key: value for key, value in values.items() if key in allowed}
        if not values:
            return
        sets = ['%s = ?' % key for key in values]
        params = list(values.values())
        sets.append("updated_at = datetime('now')")
        params.append(order_id)
        tenant_scoped_execute(
            self.ds,
            'UPDATE %s SET %s WHERE id = ?' % (QUOTE_TABLE, ', '.join(sets)),
            params)

    # ------------------------------------------------------------------
    # 状态汇总
    # ------------------------------------------------------------------
    @staticmethod
    def _aggregate_status(lines):
        priced = [line for line in lines
                  if line.get('item_id') not in (None, '')
                  and str(line.get('status') or 'open') == 'open']
        if not priced:
            return STATUS_DETERMINED
        if any(line.get('unit_price') in (None, '')
               or not line.get('price_source') for line in priced):
            return STATUS_PENDING
        if all(line.get('price_source') == SOURCE_MANUAL for line in priced):
            return STATUS_MANUAL
        return STATUS_DETERMINED

    def refresh_quote_pricing_status(self, quote_id):
        return self.refresh_order_pricing_status(quote_id)
