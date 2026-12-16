# -*- coding: utf-8 -*-
"""履约单建单服务 —— 批次 4a：编号 + 来源订单 / 客户 / 站点校验。

依据: docs/superpowers/specs/2026-10-29-so-wave3/spec.md §10.18.6
      docs/superpowers/specs/2026-10-29-so-wave3/tasks.md T4.5

口径:
  · 编号 `FO-<yyyyMM>-<3位seq>` 由 `_next_fulfillment_no()` 生成后回填。
  · 校验来源订单（必填且存在）、客户（若传入则必须存在，否则取订单抬头客户）、
    站点（正整数；站点对象批次 5 落地，暂不查表）。
  · **不建任务、不写 `workflow_runs`**（执行实例由 4b 编排批次驱动）。
  · 不写 `fulfillment_status`（INV-1 唯一写入口仍归 sales_order_fulfillment_service）。
"""

import logging
import sqlite3
from datetime import datetime
from typing import Any, Dict, Optional

from meta.core.change_event_emitter import ChangeEventEmitter
from meta.core.fulfillment_source_profile import (
    CHANNEL_BY_FULFILLMENT_TYPE,
    DIRECTIONS,
    resolve_profile,
)
from meta.core.sql_columns import existing_columns, filter_columns
from meta.core.guard_support import is_empty as _blank
from meta.core.coercion import now_str
from meta.core.tenant_sql_guard import tenant_scoped_execute, tenant_scoped_query

logger = logging.getLogger(__name__)

ORDERS_TABLE = 'fulfillment_orders'
SALES_ORDER_TABLE = 'sales_orders'
CUSTOMER_TABLE = 'customer_accounts'
CHANGE_EVENT_TABLE = 'change_events'

STATUS_DRAFT = 'draft'
FULFILLMENT_TYPES = ('delivery', 'pickup', 'onsite', 'remote')

#: [v495] 多态来源字段；显式出现任一即走 profile 解析（fail-closed）
SOURCE_FIELD_KEYS = ('source_object_type', 'source_object_id',
                     'execution_channel', 'direction', 'source_profile_key')
LEGACY_SOURCE_TYPE = 'sales_order'
OUTBOUND = 'outbound'
INBOUND = 'inbound'
INBOUND_FORBIDDEN_CHANNELS = ('ship', 'pickup')


class FulfillmentOrderError(ValueError):
    """履约单守卫拒绝写入。`field_name` / `rule` 供前端定位字段与规则。"""

    def __init__(self, message: str, field_name: str = '', rule: str = '',
                 details: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.field_name = field_name
        self.rule = rule
        self.details = details or {}


class FulfillmentOrderService:
    """履约单建单（业务锚），不含编排。"""

    def __init__(self, data_source):
        self.ds = data_source

    def create_fulfillment_order(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """创建履约单；返回 `{'id', 'fulfillment_no', 'status', 'fulfillment_type', ...}`。"""
        payload = dict(payload or {})

        order_id = payload.get('order_id')
        if _blank(order_id):
            raise FulfillmentOrderError('履约单必须关联来源订单',
                                        field_name='order_id',
                                        rule='FO_ORDER_REQUIRED')
        order = self._require_order(order_id)

        customer_account_id = payload.get('customer_account_id')
        if _blank(customer_account_id):
            customer_account_id = order.get('customer_account_id')
        else:
            self._require_customer(customer_account_id)

        site_id = payload.get('site_id')
        if not _blank(site_id):
            site_id = self._require_site(site_id)

        fulfillment_type = payload.get('fulfillment_type') or 'delivery'
        if str(fulfillment_type) not in FULFILLMENT_TYPES:
            raise FulfillmentOrderError(
                '履约类型非法：%s' % fulfillment_type,
                field_name='fulfillment_type', rule='FO_TYPE_INVALID')

        planned_date = payload.get('planned_date')
        if not _blank(planned_date):
            planned_date = self._require_date(planned_date)

        source = self._resolve_source(payload, order_id, str(fulfillment_type))

        now = now_str()
        fulfillment_no = payload.get('fulfillment_no') \
            or self._allocate_fulfillment_no(payload, planned_date, now)
        status = payload.get('status') or STATUS_DRAFT
        row = {
            'fulfillment_no': fulfillment_no,
            'order_id': order_id,
            'customer_account_id': customer_account_id,
            'site_id': site_id,
            'fulfillment_type': str(fulfillment_type),
            'status': status,
            'workflow_run_id': None,
            'planned_date': planned_date,
            'notes': payload.get('notes'),
            'created_at': now,
            'updated_at': now,
        }
        row.update(source)
        row = filter_columns(row, existing_columns(self.ds, ORDERS_TABLE))
        try:
            fulfillment_id = self._insert(ORDERS_TABLE, row)
        except Exception as exc:  # noqa: BLE001 —— 唯一索引冲突转稳定错误码
            if isinstance(exc, sqlite3.IntegrityError) \
                    or 'UNIQUE' in str(exc).upper():
                raise FulfillmentOrderError(
                    '同一来源与执行通道已存在履约单',
                    field_name='source_object_id', rule='FO_SOURCE_DUPLICATE',
                    details={'source_object_type': source.get('source_object_type'),
                             'source_object_id': source.get('source_object_id'),
                             'execution_channel': source.get('execution_channel')})
            raise

        self._append_change_event(fulfillment_id, 'state_changed',
                                  {'status': (None, status)})
        result = {
            'id': fulfillment_id,
            'fulfillment_no': fulfillment_no,
            'status': status,
            'fulfillment_type': str(fulfillment_type),
            'order_id': order_id,
            'customer_account_id': customer_account_id,
            'site_id': site_id,
            'planned_date': planned_date,
        }
        result.update(source)
        return result

    # -------------------------------------------------------------- 内部

    def _resolve_source(self, payload: Dict[str, Any], order_id: Any,
                        fulfillment_type: str) -> Dict[str, Any]:
        """[v495] 解析多态来源；legacy 只传 order_id 时双写销售订单来源。

        显式来源字段走 `resolve_profile`（fail-closed，验收 60）；未命中配置时
        原样抛 `SOURCE_PROFILE_*`，不吞成默认值。
        """
        explicit = any(not _blank(payload.get(key)) for key in SOURCE_FIELD_KEYS)
        if not explicit:
            return {
                'source_object_type': LEGACY_SOURCE_TYPE,
                'source_object_id': order_id,
                'execution_channel': CHANNEL_BY_FULFILLMENT_TYPE.get(
                    fulfillment_type),
                'direction': OUTBOUND,
                'source_profile_key': None,
            }

        source_object_type = payload.get('source_object_type')
        source_object_id = payload.get('source_object_id')
        if _blank(source_object_type) != _blank(source_object_id):
            raise FulfillmentOrderError(
                '来源对象类型与来源对象必须同空或同非空',
                field_name='source_object_id', rule='FO_SOURCE_PAIR_REQUIRED')

        execution_channel = payload.get('execution_channel')
        if _blank(execution_channel):
            execution_channel = CHANNEL_BY_FULFILLMENT_TYPE.get(fulfillment_type)
        if _blank(execution_channel):
            raise FulfillmentOrderError(
                '无法确定执行通道：%s' % fulfillment_type,
                field_name='execution_channel',
                rule='FO_SOURCE_CHANNEL_INVALID')

        profile_key = payload.get('source_profile_key')
        profile = resolve_profile(self.ds, source_object_type,
                                  execution_channel, profile_key)

        direction = str(payload.get('direction')
                        or profile.get('default_direction') or OUTBOUND)
        if direction not in DIRECTIONS:
            raise FulfillmentOrderError(
                '方向非法：%s' % direction, field_name='direction',
                rule='FO_SOURCE_DIRECTION_INVALID')
        if direction == INBOUND and execution_channel in INBOUND_FORBIDDEN_CHANNELS:
            raise FulfillmentOrderError(
                '入库方向不允许发运/提货通道：%s' % execution_channel,
                field_name='execution_channel',
                rule='FO_SOURCE_CHANNEL_INVALID')

        return {
            'source_object_type': source_object_type,
            'source_object_id': source_object_id,
            'execution_channel': execution_channel,
            'direction': direction,
            'source_profile_key': profile_key or profile.get('profile_key'),
        }

    def _require_order(self, order_id: Any) -> Dict[str, Any]:
        try:
            rows = tenant_scoped_query(
                self.ds,
                'SELECT id, customer_account_id FROM %s WHERE id = ?'
                % SALES_ORDER_TABLE, [order_id])
        except Exception as e:
            logger.warning('[fulfillment_order] 读取来源订单失败: %s', e)
            rows = []
        if not rows:
            raise FulfillmentOrderError('来源销售订单不存在',
                                        field_name='order_id',
                                        rule='FO_ORDER_NOT_FOUND')
        return rows[0]

    def _require_customer(self, customer_account_id: Any) -> None:
        try:
            rows = tenant_scoped_query(
                self.ds,
                'SELECT id FROM %s WHERE id = ?' % CUSTOMER_TABLE,
                [customer_account_id])
        except Exception as e:
            logger.warning('[fulfillment_order] 读取客户失败: %s', e)
            rows = []
        if not rows:
            raise FulfillmentOrderError('客户不存在',
                                        field_name='customer_account_id',
                                        rule='FO_CUSTOMER_NOT_FOUND')

    @staticmethod
    def _require_site(site_id: Any) -> int:
        """站点对象批次 5 落地，这里只做正整数校验（不查表）。"""
        try:
            value = int(site_id)
        except (TypeError, ValueError):
            raise FulfillmentOrderError('站点必须是正整数：%s' % site_id,
                                        field_name='site_id',
                                        rule='FO_SITE_INVALID')
        if value <= 0:
            raise FulfillmentOrderError('站点必须是正整数：%s' % site_id,
                                        field_name='site_id',
                                        rule='FO_SITE_INVALID')
        return value

    @staticmethod
    def _require_date(value: Any) -> str:
        text = str(value).strip()[:10]
        try:
            datetime.strptime(text, '%Y-%m-%d')
        except ValueError:
            raise FulfillmentOrderError('日期格式非法：%s' % value,
                                        field_name='planned_date',
                                        rule='FO_DATE_INVALID')
        return text

    def _allocate_fulfillment_no(self, payload, planned_date, now: str) -> str:
        from meta.services.document_number_service import DocumentNumberService

        number, _via_facade = DocumentNumberService(self.ds).allocate_or_fallback(
            'fulfillment_order',
            {'fulfillment_no': payload.get('fulfillment_no'),
             'planned_date': planned_date, 'created_at': now},
            self._next_fulfillment_no)
        return number

    def _next_fulfillment_no(self) -> str:
        prefix = 'FO-%s-' % datetime.now().strftime('%Y%m')
        rows = tenant_scoped_query(
            self.ds,
            'SELECT fulfillment_no FROM %s WHERE fulfillment_no LIKE ? '
            'ORDER BY id DESC LIMIT 1' % ORDERS_TABLE, [prefix + '%'])
        seq = 1
        if rows:
            tail = str(rows[0].get('fulfillment_no')).rsplit('-', 1)[-1]
            try:
                seq = int(tail) + 1
            except ValueError:
                seq = 1
        return '%s%03d' % (prefix, seq)

    def _insert(self, table: str, row: Dict[str, Any]) -> int:
        columns = list(row.keys())
        sql = 'INSERT INTO %s (%s) VALUES (%s)' % (
            table, ', '.join(columns), ', '.join('?' * len(columns)))
        cursor = tenant_scoped_execute(
            self.ds, sql, [row[c] for c in columns])
        return int(getattr(cursor, 'lastrowid', 0) or 0)

    def _append_change_event(self, fulfillment_id: Any, event_type: str,
                             changes: Dict[str, Any]) -> None:
        """§10.17 关系 C：复用 change_events（object_type='fulfillment_order'），fail-open。

        P1-a 统一发布入口：不再直插 change_events，改由
        ChangeNotificationService.publish_event 落库 + 派发订阅；
        请求装配与 fail-open 口径由 ChangeEventEmitter 统一承担。
        """
        ChangeEventEmitter(self.ds, 'fulfillment_order', logger_=logger).emit(
            fulfillment_id, event_type, changes)
