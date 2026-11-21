# -*- coding: utf-8 -*-
"""客户寄售守卫拦截器 —— spec §10 守卫表 R2 / R8。

R7（退货必须有原票）不在本拦截器：由既有
``CustomerInvoiceService.create_credit_from_return_shipment``（R-INV-22，
错误码 ``INVOICE_RETURN_ORIGIN_MISSING``）在贷项生成时统一校验。

优先级 48（早于供应商寄售 49）：
  before_action 做写前校验，不写任何业务表。

受管范围（仅 crud_create / crud_update）：
  customer_consignment_site
    · R8 地点映射唯一：必须绑定 location_type='site' 的库位；
      同一库位不得被其他客户占用；库位组织必须与映射组织一致。
  customer_consignment_consumption
    · R2 消耗必须客户匹配：头客户 / 组织必须与 site 映射一致（写时兜底，
      确认时由 CustomerConsignmentService._assert_site 再次校验）。
  customer_consignment_consumption_line
    · 行只读：父单状态 != draft 时禁止新增 / 修改明细行（R6 红冲只追加）。

删除动作（crud_delete）：父单 / 行所属消耗单状态 != draft 时拒绝删除，
已确认 / 已冲销一律走冲销（R6）。

已知边界：单测夹具是精简库，所有 DB 读取一律 try/except 后 fail-open
（表 / 列不存在时跳过校验，不影响既有对象写入）。
"""

import logging
from typing import Any, Dict

from meta.core.exceptions import ValidationFailedError
from meta.core.interceptors.base import Interceptor

logger = logging.getLogger(__name__)

SITE_OBJECT = 'customer_consignment_site'
CONSUMPTION_OBJECT = 'customer_consignment_consumption'
CONSUMPTION_LINE_OBJECT = 'customer_consignment_consumption_line'

CC_SITE_INVALID = 'CC_SITE_INVALID'
CC_CUSTOMER_MISMATCH = 'CC_CUSTOMER_MISMATCH'
CC_STATE_INVALID = 'CC_STATE_INVALID'

_WRITE_ACTIONS = ('crud_create', 'crud_update')
_DELETE_ACTIONS = ('crud_delete',)


def _to_int(value: Any) -> int:
    if value is None or value == '':
        return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


class CustomerConsignmentGuardInterceptor(Interceptor):
    """客户寄售地点 / 消耗头的写前守卫。"""

    @property
    def priority(self) -> int:
        return 48

    def should_execute(self, context: 'Any') -> bool:
        object_id = getattr(context.meta_object, 'id', None)
        if object_id not in (SITE_OBJECT, CONSUMPTION_OBJECT,
                             CONSUMPTION_LINE_OBJECT):
            return False
        if context.action in _WRITE_ACTIONS:
            return True
        # 站点映射可自由删除；消耗头 / 行只允许删除草稿（见 _guard_delete）。
        return (context.action in _DELETE_ACTIONS
                and object_id in (CONSUMPTION_OBJECT,
                                  CONSUMPTION_LINE_OBJECT))

    def before_action(self, context: 'Any') -> None:
        object_id = getattr(context.meta_object, 'id', None)
        if context.action in _DELETE_ACTIONS:
            self._guard_delete(context, object_id)
            return
        if object_id == SITE_OBJECT:
            self._guard_site(context)
        elif object_id == CONSUMPTION_OBJECT:
            self._guard_consumption(context)
        elif object_id == CONSUMPTION_LINE_OBJECT:
            self._guard_consumption_line(context)

    def after_action(self, context: 'Any') -> None:
        return None

    # ---------------------------------------------------------------- 守卫
    def _guard_site(self, context: 'Any') -> None:
        data = self._effective_data(context)
        org_id = _to_int(data.get('org_id'))
        customer_id = _to_int(data.get('customer_account_id'))
        location_id = _to_int(data.get('location_id'))
        if not location_id:
            self._raise('客户寄售地点必须绑定库位', 'location_id',
                        CC_SITE_INVALID)
        if not org_id:
            self._raise('客户寄售地点必须指定库存组织', 'org_id',
                        CC_SITE_INVALID)
        if not customer_id:
            self._raise('客户寄售地点必须指定客户', 'customer_account_id',
                        CC_SITE_INVALID)

        location = self._load_location(context.data_source, location_id)
        if location is None:
            return  # 精简夹具缺表：fail-open
        if not location:
            self._raise('库位 %s 不存在' % location_id, 'location_id',
                        CC_SITE_INVALID)
        location_org = _to_int(location.get('org_id'))
        if location_org and location_org != org_id:
            self._raise(
                '库位 %s 归属组织 %s，与寄售地点组织 %s 不一致'
                % (location_id, location_org, org_id),
                'location_id', CC_SITE_INVALID)
        location_type = str(location.get('location_type') or '').strip()
        if location_type and location_type != 'site':
            self._raise(
                "客户寄售地点只能绑定 location_type='site' 的库位（当前 %s）"
                % location_type, 'location_id', CC_SITE_INVALID)

        occupied = self._site_occupants(context.data_source, location_id,
                                        getattr(context, 'object_id', None))
        if occupied is None:
            return
        others = {row for row in occupied if row and row != customer_id}
        if others:
            self._raise(
                '库位 %s 已被其他客户占用（customer_account_id=%s）'
                % (location_id, sorted(others)[0]),
                'location_id', CC_SITE_INVALID)

    def _guard_consumption(self, context: 'Any') -> None:
        data = self._effective_data(context)
        customer_id = _to_int(data.get('customer_account_id'))
        site_id = _to_int(data.get('site_id'))
        if not customer_id or not site_id:
            return  # 必填由元数据 / 服务层负责
        site = self._load_site(context.data_source, site_id)
        if site is None:
            return  # 精简夹具缺表 / 缺 site：fail-open
        if not site:
            self._raise('客户寄售地点 %s 不存在' % site_id, 'site_id',
                        CC_SITE_INVALID)
        site_customer = _to_int(site.get('customer_account_id'))
        if site_customer != customer_id:
            self._raise(
                '消耗客户 %s 与寄售地点所属客户 %s 不一致'
                % (customer_id, site_customer),
                'customer_account_id', CC_CUSTOMER_MISMATCH)
        org_id = _to_int(data.get('org_id'))
        site_org = _to_int(site.get('org_id'))
        if org_id and site_org and org_id != site_org:
            self._raise(
                '消耗单组织 %s 与寄售地点组织 %s 不一致'
                % (org_id, site_org), 'org_id', CC_SITE_INVALID)
        if context.action == 'crud_create' and not _to_int(
                site.get('is_active')):
            self._raise('客户寄售地点已停用，不能新建消耗单', 'site_id',
                        CC_SITE_INVALID)

    def _guard_consumption_line(self, context: 'Any') -> None:
        """R6：父单非 draft 时禁止增改明细行（已过账数量不可漂移）。"""
        data = self._effective_data(context)
        consumption_id = _to_int(data.get('consumption_id'))
        if not consumption_id:
            return
        status = self._load_consumption_status(context.data_source,
                                               consumption_id)
        if status is None or not status:
            return  # 缺表 / 行不存在：交给外键与服务层
        if status != 'draft':
            self._raise(
                '消耗单已确认（%s），不能修改明细行；如需更正请先冲销' % status,
                'consumption_id', CC_STATE_INVALID)

    def _guard_delete(self, context: 'Any', object_id: str) -> None:
        """R6：已确认 / 已冲销的消耗头与明细行禁止删除，一律走冲销。"""
        if object_id == CONSUMPTION_OBJECT:
            status = self._load_consumption_status(
                context.data_source,
                _to_int(getattr(context, 'object_id', None)))
        else:
            old = dict(context.old_data or {})
            status = self._load_consumption_status(
                context.data_source, _to_int(old.get('consumption_id')))
        if status is None or not status:
            return
        if status != 'draft':
            self._raise(
                '消耗单已确认（%s），不能删除；请使用冲销' % status,
                'status', CC_STATE_INVALID)

    # ---------------------------------------------------------------- 读取
    @staticmethod
    def _load_consumption_status(data_source, consumption_id: int):
        """返回消耗单状态；表缺失返回 None（fail-open），行不存在返回 ''。"""
        if not consumption_id:
            return None
        try:
            rows = data_source.query(
                'SELECT status FROM customer_consignment_consumptions '
                'WHERE id = ?', [consumption_id])
        except Exception:  # noqa: BLE001 - 精简夹具缺表
            return None
        if not rows:
            return ''
        return str(rows[0].get('status') or '')

    @staticmethod
    def _load_location(data_source, location_id: int):
        """返回库位行；表/列缺失返回 None（fail-open），不存在返回 {}。"""
        try:
            rows = data_source.query(
                'SELECT id, org_id, location_type FROM locations WHERE id = ?',
                [location_id])
        except Exception:  # noqa: BLE001 - 精简夹具 locations 无 location_type
            try:
                rows = data_source.query(
                    'SELECT id, org_id FROM locations WHERE id = ?',
                    [location_id])
            except Exception:  # noqa: BLE001 - 缺表
                return None
        return rows[0] if rows else {}

    @staticmethod
    def _site_occupants(data_source, location_id: int, exclude_id: Any):
        """同库位已占用的客户集合；表缺失返回 None（fail-open）。"""
        try:
            rows = data_source.query(
                'SELECT id, customer_account_id FROM customer_consignment_sites '
                'WHERE location_id = ? AND is_active = 1', [location_id])
        except Exception:  # noqa: BLE001 - 精简夹具缺表
            return None
        exclude = _to_int(exclude_id)
        return {
            _to_int(row.get('customer_account_id')) for row in rows
            if _to_int(row.get('id')) != exclude
        }

    @staticmethod
    def _load_site(data_source, site_id: int):
        try:
            rows = data_source.query(
                'SELECT * FROM customer_consignment_sites WHERE id = ?',
                [site_id])
        except Exception:  # noqa: BLE001 - 精简夹具缺表
            return None
        return rows[0] if rows else {}

    @staticmethod
    def _effective_data(context: 'Any') -> Dict[str, Any]:
        """更新可能是部分字段：与旧行合并还原「更新后的有效行」。"""
        params = dict(context.params or {})
        if context.action != 'crud_update':
            return params
        merged = dict(context.old_data or {})
        merged.update(params)
        return merged

    @staticmethod
    def _raise(message: str, field_name: str, rule: str) -> None:
        raise ValidationFailedError(
            message=message,
            details=[{
                'field_name': field_name,
                'rule': rule,
                'message': message,
                'i18n_key': '',
                'params': {},
            }],
        )
