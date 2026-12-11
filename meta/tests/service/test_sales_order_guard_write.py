# -*- coding: utf-8 -*-
"""销售订单守卫测试（W0-R1/R2/R4/R5/R6/R8/R9/R10 + 类型删除引用保护）

依据: meta/schemas/sales_order.yaml / sales_order_line.yaml 头注释
      docs/superpowers/specs/2026-10-24-sales-order-wave0-detailed-plan.md §1.4
"""

from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.unit

from meta.core.exceptions import ValidationFailedError
from meta.services.sales_order_guard_interceptor import (
    SalesOrderGuardInterceptor,
)
from meta.services.sales_order_guard_service import (
    SalesOrderGuardError,
    SalesOrderGuardService,
)
from meta.services.type_definition_guard_service import (
    TypeDefinitionGuardError,
    TypeDefinitionGuardService,
)


class _FakeDS:
    """按 SQL 特征片段分流，只覆盖守卫与删除引用检查用到的查询。"""

    def __init__(self, types=None, orders=None, lines=None,
                 org_functions=None, refs=None, items=None,
                 addresses=None, divisions=None, raise_on_query=False,
                 invoice_ref_lines=None, billing_schedules=None,
                 billing_billed=None):
        self.types = types or {}
        self.orders = orders or {}
        self.lines = lines or {}
        self.org_functions = org_functions or set()
        self.refs = refs or {}
        self.items = items or {}
        self.addresses = addresses or {}
        self.divisions = divisions or {}
        self.raise_on_query = raise_on_query
        # R-INV-18：被发票引用的订单行 / 已有 billing 期次 / 期次已开票金额
        self.invoice_ref_lines = invoice_ref_lines or set()
        self.billing_schedules = billing_schedules or set()
        self.billing_billed = billing_billed or {}
        # B7：直连 UPDATE 记录（freeze_line_address_text 用）
        self.executed = []
        self.rowcount = 1

    def execute(self, sql, params=None):
        if self.raise_on_query:
            raise RuntimeError('db down')
        # 桩库无列元数据：PRAGMA 探测视为失败（租户谓词降级，不参与业务断言）
        if sql.lstrip().upper().startswith('PRAGMA'):
            return SimpleNamespace(rowcount=0)
        self.executed.append((sql, list(params or [])))
        return SimpleNamespace(rowcount=self.rowcount)

    def query(self, sql, params=None):
        if self.raise_on_query:
            raise RuntimeError('db down')
        p = list(params or [])

        if 'FROM type_definitions WHERE id' in sql:
            row = self.types.get(p[0])
            return [row] if row else []
        if 'FROM items WHERE id' in sql:
            row = self.items.get(p[0])
            return [row] if row else []
        if 'FROM addresses WHERE id' in sql:
            row = self.addresses.get(p[0])
            return [row] if row else []
        if 'FROM divisions WHERE code' in sql:
            row = self.divisions.get(p[0])
            return [row] if row else []
        if 'FROM sales_orders WHERE id' in sql:
            row = self.orders.get(p[0])
            return [row] if row else []
        if 'FROM sales_order_lines WHERE parent_line_id' in sql:
            hit = any(str(v.get('parent_line_id')) == str(p[0])
                      for v in self.lines.values())
            return [{'ok': 1}] if hit else []
        # E6 / R-RET-8：累计退货量（排除已取消行 / 单，可排除当前行）
        if 'FROM sales_order_lines rl' in sql:
            exclude_id = p[1] if len(p) > 1 else None
            total = 0.0
            for line in self.lines.values():
                if str(line.get('reference_line_id')) != str(p[0]):
                    continue
                if str(line.get('status')) == 'cancelled':
                    continue
                order = self.orders.get(line.get('order_id')) or {}
                if str(order.get('status')) == 'cancelled':
                    continue
                if exclude_id is not None \
                        and str(line.get('id')) == str(exclude_id):
                    continue
                total += float(line.get('qty') or 0)
            return [{'qty': total}]
        # E6 / R-RET-2：引用行及其订单上下文（JOIN sales_orders）
        if 'FROM sales_order_lines l' in sql:
            row = self.lines.get(p[0])
            if not row:
                return []
            order = self.orders.get(row.get('order_id')) or {}
            merged = dict(row)
            merged['ref_document_type_id'] = order.get('document_type_id')
            merged['ref_order_status'] = order.get('status')
            merged['ref_customer_account_id'] = order.get('customer_account_id')
            return [merged]
        # E6 / R-RET-9：原行是否已被退货行引用
        if 'WHERE reference_line_id = ?' in sql:
            hit = any(str(v.get('reference_line_id')) == str(p[0])
                      for v in self.lines.values())
            return [{'ok': 1}] if hit else []
        if 'FROM sales_order_lines WHERE id' in sql:
            row = self.lines.get(p[0])
            return [row] if row else []
        if 'FROM org_functions' in sql:
            return [{'ok': 1}] if (p[0], p[1]) in self.org_functions else []
        # 审批策略：测试桩默认无命中策略 → 免审批（提交不被审批闸门阻断）
        if 'FROM approval_policies' in sql:
            return []
        # R-INV-18b：订单行发票引用（order_line_id 或 schedule 所属行）
        if 'FROM customer_invoice_lines cil' in sql:
            return [{'hit': 1}] if str(p[0]) in self.invoice_ref_lines else []
        # R-INV-18d：期次累计开票金额
        if 'SUM(billed_amount)' in sql:
            return [{'billed': self.billing_billed.get(str(p[0]), 0.0)}]
        # R-INV-18c：是否已有 billing 期次
        if 'FROM sales_order_schedules' in sql:
            return [{'ok': 1}] if str(p[0]) in self.billing_schedules else []
        if 'COUNT(*) AS cnt' in sql:
            table = sql.split('FROM ', 1)[1].split(' WHERE', 1)[0].strip()
            return [{'cnt': self.refs.get(table, {}).get(p[0], 0)}]
        raise AssertionError('unexpected sql: %s' % sql)


TYPES = {
    1: {'id': 1, 'code': 'TA', 'scope_bo': 'sales_order', 'level': 'header',
        'document_category': 'standard'},
    2: {'id': 2, 'code': 'RE', 'scope_bo': 'sales_order', 'level': 'header',
        'document_category': 'return'},
    5: {'id': 5, 'code': 'DLV', 'scope_bo': 'delivery', 'level': 'header',
        'document_category': 'standard'},
    101: {'id': 101, 'code': 'STD', 'scope_bo': 'sales_order', 'level': 'line',
          'document_category': None, 'line_category': 'material'},
    102: {'id': 102, 'code': 'SVC', 'scope_bo': 'sales_order', 'level': 'line',
          'document_category': None, 'line_category': 'service'},
    103: {'id': 103, 'code': 'RET', 'scope_bo': 'sales_order', 'level': 'line',
          'document_category': None, 'line_category': 'return'},
}

ORDERS = {
    10: {'id': 10, 'order_no': 'SO-202610-000001', 'document_type_id': 1,
         'status': 'draft', 'currency_id': 8, 'exchange_rate': 1,
         'sales_org_id': 318, 'org_id': 318, 'order_date': '2026-10-25',
         'customer_account_id': 501},
    11: {'id': 11, 'order_no': 'SO-202610-000002', 'document_type_id': 1,
         'status': 'submitted', 'currency_id': 8, 'exchange_rate': 1,
         'sales_org_id': 318, 'org_id': 318, 'order_date': '2026-10-25',
         'ship_to_address_id': 301, 'bill_to_address_id': 302,
         'customer_account_id': 501},
    12: {'id': 12, 'order_no': 'SO-202610-000003', 'document_type_id': 1,
         'status': 'confirmed', 'currency_id': 8, 'exchange_rate': 1,
         'sales_org_id': 318, 'org_id': 318, 'order_date': '2026-10-25',
         'customer_account_id': 501},
    13: {'id': 13, 'order_no': 'SO-202610-000004', 'document_type_id': 5,
         'status': 'draft', 'currency_id': 8, 'exchange_rate': 1,
         'sales_org_id': 318, 'org_id': 318, 'order_date': '2026-10-25',
         'customer_account_id': 501},
    14: {'id': 14, 'order_no': 'SO-202610-000005', 'document_type_id': 2,
         'status': 'draft', 'currency_id': 8, 'exchange_rate': 1,
         'sales_org_id': 318, 'org_id': 318, 'order_date': '2026-10-25',
         'customer_account_id': 501},
    15: {'id': 15, 'order_no': 'SO-202610-000006', 'document_type_id': 2,
         'status': 'draft', 'currency_id': 8, 'exchange_rate': 1,
         'sales_org_id': 318, 'org_id': 318, 'order_date': '2026-10-25',
         'customer_account_id': 502},
    16: {'id': 16, 'order_no': 'SO-202610-000007', 'document_type_id': 2,
         'status': 'draft', 'currency_id': 8, 'exchange_rate': 1,
         'sales_org_id': 318, 'org_id': 318, 'order_date': '2026-10-25',
         'customer_account_id': 501},
}

LINES = {
    100: {'id': 100, 'order_id': 10, 'line_no': '1', 'line_type_id': 101},
    101: {'id': 101, 'order_id': 11, 'line_no': '1', 'line_type_id': 101},
    # E6：已确认原单（12）的被引用行，供退货行复制字段 / 累计数量比对
    200: {'id': 200, 'order_id': 12, 'line_no': '2', 'line_type_id': 101,
          'item_id': 2, 'qty': 5, 'uom_id': 2, 'tax_code_id': 7,
          'customer_item_code': 'C-200', 'description': '原行描述',
          'unit_price': 99, 'plant_location_id': 7},
    # E6：退货单（14）内的退货行，供「同单引用」反向用例
    300: {'id': 300, 'order_id': 14, 'line_no': '2', 'line_type_id': 103,
          'item_id': 2, 'qty': 1, 'uom_id': 2},
}

ITEMS = {
    2: {'id': 2, 'item_type': 'goods', 'status': 'active'},
    3: {'id': 3, 'item_type': 'service', 'status': 'active',
        'billing_method_default': 'fixed_price',
        'required_resource_type': 'engineer',
        'standard_duration': 8,
        'duration_type': 'hour'},
    4: {'id': 4, 'item_type': 'service', 'status': 'draft'},
}


ADDRESSES = {
    301: {'id': 301, 'formatted_address': '上海市浦东新区世纪大道 100 号'},
    302: {'id': 302, 'formatted_address': '上海市静安区南京西路 200 号'},
}

DIVISIONS = {
    'DEFAULT': {'code': 'DEFAULT', 'status': 'active'},
    'OLD': {'code': 'OLD', 'status': 'inactive'},
}


def _ds(**kwargs):
    return _FakeDS(types=TYPES, orders=ORDERS, lines=LINES, items=ITEMS,
                   addresses=ADDRESSES, divisions=DIVISIONS,
                   org_functions={(318, 'sales')}, **kwargs)


# ─────────────────────────────────────────────────────────────────────────────
# 抬头
# ─────────────────────────────────────────────────────────────────────────────

class TestOrderWrite:

    def test_create_ok(self):
        assert SalesOrderGuardService(_ds()).validate_order_write(
            {'document_type_id': 1, 'sales_org_id': 318, 'order_no': 'SO-X'},
            is_create=True) is None

    def test_order_type_must_be_header_scope(self):
        with pytest.raises(SalesOrderGuardError) as e:
            SalesOrderGuardService(_ds()).validate_order_write(
                {'document_type_id': 101, 'sales_org_id': 318}, is_create=True)
        assert e.value.rule == 'document_type_scope'

    # D46：关闭前置 —— 只阻断 partial
    def _close_order(self, billing_status):
        ds = _ds()
        ds.orders = {12: dict(ORDERS[12], billing_status=billing_status)}
        return SalesOrderGuardService(ds).validate_order_write(
            {'id': 12, 'status': 'closed'}, old_data=dict(ORDERS[12]),
            is_create=False)

    def test_guard_close_blocked_when_billing_partial(self):
        with pytest.raises(SalesOrderGuardError) as e:
            self._close_order('partial')
        assert e.value.rule == 'ORDER_BILLING_INCOMPLETE'
        assert e.value.field_name == 'billing_status'

    def test_guard_close_allowed_when_billing_full(self):
        assert self._close_order('full') is None

    def test_guard_close_allowed_when_billing_none(self, monkeypatch):
        messages = []
        monkeypatch.setattr(
            'meta.services.sales_order_guard_service.logger.info',
            lambda msg, *args: messages.append(msg % args if args else msg))
        self._close_order('none')
        assert any('尚未开票' in m for m in messages)

    # 审批闸门：submitted → confirmed 要求 approval_status ∈ {not_required, approved}
    def _confirm_order(self, approval_status):
        data = {'id': 11, 'status': 'confirmed'}
        if approval_status is not None:
            data['approval_status'] = approval_status
        old = dict(ORDERS[11])
        old.setdefault('approval_status', 'not_required')
        return SalesOrderGuardService(_ds()).validate_order_write(
            data, old_data=old, is_create=False)

    def test_confirm_requires_approval(self):
        with pytest.raises(SalesOrderGuardError) as e:
            self._confirm_order('pending')
        assert e.value.rule == 'ORDER_APPROVAL_REQUIRED'

    def test_confirm_allowed_after_approval(self):
        assert self._confirm_order('approved') is None

    def test_confirm_allowed_when_not_required(self):
        assert self._confirm_order('not_required') is None

    def test_sales_org_requires_sales_function(self):
        with pytest.raises(SalesOrderGuardError) as e:
            SalesOrderGuardService(_ds()).validate_order_write(
                {'document_type_id': 1, 'sales_org_id': 1}, is_create=True)
        assert e.value.rule == 'sales_org_not_sales'

    def test_division_ok_on_create(self):
        assert SalesOrderGuardService(_ds()).validate_order_write(
            {'document_type_id': 1, 'sales_org_id': 318, 'division_code': 'DEFAULT'},
            is_create=True) is None

    def test_division_not_found(self):
        with pytest.raises(SalesOrderGuardError) as e:
            SalesOrderGuardService(_ds()).validate_order_write(
                {'document_type_id': 1, 'sales_org_id': 318, 'division_code': 'NOPE'},
                is_create=True)
        assert e.value.rule == 'division_not_found'
        assert e.value.field_name == 'division_code'

    def test_division_inactive(self):
        with pytest.raises(SalesOrderGuardError) as e:
            SalesOrderGuardService(_ds()).validate_order_write(
                {'document_type_id': 1, 'sales_org_id': 318, 'division_code': 'OLD'},
                is_create=True)
        assert e.value.rule == 'division_inactive'

    def test_division_unchanged_on_update_ok(self):
        """存量订单已带停用产品组时，改其他字段不因历史值被拦。"""
        assert SalesOrderGuardService(_ds()).validate_order_write(
            {'division_code': 'OLD', 'note': '改备注'},
            old_data={'division_code': 'OLD'}) is None

    def test_division_query_failure_fail_open(self):
        assert SalesOrderGuardService(_ds(raise_on_query=True)).validate_order_write(
            {'document_type_id': 1, 'sales_org_id': 318, 'division_code': 'NOPE'},
            is_create=True) is None

    def test_order_no_immutable(self):
        with pytest.raises(SalesOrderGuardError) as e:
            SalesOrderGuardService(_ds()).validate_order_write(
                {'order_no': 'SO-NEW'}, old_data=ORDERS[10])
        assert e.value.rule == 'order_no_immutable'
        assert e.value.field_name == 'order_no'

    def test_order_no_unchanged_ok(self):
        assert SalesOrderGuardService(_ds()).validate_order_write(
            {'order_no': 'SO-202610-000001'}, old_data=ORDERS[10]) is None

    def test_frozen_fields_after_draft(self):
        for field, value in (('currency_id', 9), ('document_type_id', 2)):
            with pytest.raises(SalesOrderGuardError) as e:
                SalesOrderGuardService(_ds()).validate_order_write(
                    {field: value}, old_data=ORDERS[11])
            assert e.value.rule == 'field_frozen_after_draft'
            assert e.value.field_name == field

    def test_exchange_rate_frozen_after_confirm(self):
        with pytest.raises(SalesOrderGuardError) as e:
            SalesOrderGuardService(_ds()).validate_order_write(
                {'exchange_rate': 7.5}, old_data=ORDERS[12])
        assert e.value.rule == 'exchange_rate_frozen'

    def test_exchange_rate_same_value_ok(self):
        assert SalesOrderGuardService(_ds()).validate_order_write(
            {'exchange_rate': 1}, old_data=ORDERS[12]) is None

    def test_exchange_rate_date_required_when_converted(self):
        with pytest.raises(SalesOrderGuardError) as e:
            SalesOrderGuardService(_ds()).validate_order_write(
                {'exchange_rate': 7.08}, old_data=ORDERS[10])
        assert e.value.rule == 'exchange_rate_date_required'
        assert e.value.field_name == 'exchange_rate_date'

    def test_exchange_rate_date_not_required_for_local(self):
        assert SalesOrderGuardService(_ds()).validate_order_write(
            {'exchange_rate': 1}, old_data=ORDERS[10]) is None

    def test_exchange_rate_date_present_ok(self):
        assert SalesOrderGuardService(_ds()).validate_order_write(
            {'exchange_rate': 7.08, 'exchange_rate_date': '2026-10-25'},
            old_data=ORDERS[10]) is None

    def test_exchange_rate_date_required_on_create(self):
        with pytest.raises(SalesOrderGuardError) as e:
            SalesOrderGuardService(_ds()).validate_order_write(
                {'document_type_id': 1, 'sales_org_id': 318, 'exchange_rate': 7.08},
                is_create=True)
        assert e.value.rule == 'exchange_rate_date_required'

    def test_exchange_rate_type_frozen_after_confirm(self):
        with pytest.raises(SalesOrderGuardError) as e:
            SalesOrderGuardService(_ds()).validate_order_write(
                {'exchange_rate_type': 'corporate'}, old_data=ORDERS[12])
        assert e.value.rule == 'exchange_rate_frozen'
        assert e.value.field_name == 'exchange_rate_type'

    def test_exchange_rate_date_frozen_after_confirm(self):
        with pytest.raises(SalesOrderGuardError) as e:
            SalesOrderGuardService(_ds()).validate_order_write(
                {'exchange_rate_date': '2026-10-24'}, old_data=ORDERS[12])
        assert e.value.rule == 'exchange_rate_frozen'
        assert e.value.field_name == 'exchange_rate_date'

    def test_delete_only_draft(self):
        svc = SalesOrderGuardService(_ds())
        svc.validate_order_delete(10)
        with pytest.raises(SalesOrderGuardError) as e:
            svc.validate_order_delete(11)
        assert e.value.rule == 'order_delete_not_draft'

    def test_fail_open_on_query_error(self):
        svc = SalesOrderGuardService(_ds(raise_on_query=True))
        assert svc.validate_order_write(
            {'document_type_id': 1, 'sales_org_id': 1}, is_create=True) is None
        assert svc.validate_order_delete(11) is None


# ─────────────────────────────────────────────────────────────────────────────
# 订单行
# ─────────────────────────────────────────────────────────────────────────────

BASE_LINE = {'order_id': 10, 'line_no': '1', 'line_type_id': 101,
             'item_id': 2, 'qty': 1, 'uom_id': 2, 'unit_price': 10}


class TestLineWrite:

    def test_create_ok(self):
        assert SalesOrderGuardService(_ds()).validate_line_write(
            dict(BASE_LINE), is_create=True) is None

    def test_parent_must_be_draft(self):
        with pytest.raises(SalesOrderGuardError) as e:
            SalesOrderGuardService(_ds()).validate_line_write(
                {**BASE_LINE, 'order_id': 11}, is_create=True)
        assert e.value.rule == 'line_write_parent_not_draft'

    def test_qty_must_be_positive(self):
        with pytest.raises(SalesOrderGuardError) as e:
            SalesOrderGuardService(_ds()).validate_line_write(
                {**BASE_LINE, 'qty': 0}, is_create=True)
        assert e.value.rule == 'qty_not_positive'

    def test_line_type_must_be_line_level(self):
        with pytest.raises(SalesOrderGuardError) as e:
            SalesOrderGuardService(_ds()).validate_line_write(
                {**BASE_LINE, 'line_type_id': 1}, is_create=True)
        assert e.value.rule == 'line_type_scope'

    def test_line_type_scope_must_match_order_type(self):
        with pytest.raises(SalesOrderGuardError) as e:
            SalesOrderGuardService(_ds()).validate_line_write(
                {**BASE_LINE, 'order_id': 13}, is_create=True)
        assert e.value.rule == 'line_type_scope_mismatch'

    def test_uom_required(self):
        with pytest.raises(SalesOrderGuardError) as e:
            SalesOrderGuardService(_ds()).validate_line_write(
                {k: v for k, v in BASE_LINE.items() if k != 'uom_id'}, is_create=True)
        assert e.value.rule == 'uom_required'

    def test_description_required_when_no_item(self):
        with pytest.raises(SalesOrderGuardError) as e:
            SalesOrderGuardService(_ds()).validate_line_write(
                {k: v for k, v in BASE_LINE.items() if k != 'item_id'}, is_create=True)
        assert e.value.rule == 'description_required'

    def test_no_item_with_description_ok(self):
        data = {k: v for k, v in BASE_LINE.items() if k != 'item_id'}
        data['description'] = '运费'
        assert SalesOrderGuardService(_ds()).validate_line_write(
            data, is_create=True) is None

    def test_delete_requires_draft_parent(self):
        svc = SalesOrderGuardService(_ds())
        svc.validate_line_delete(100)
        with pytest.raises(SalesOrderGuardError) as e:
            svc.validate_line_delete(101)
        assert e.value.rule == 'line_delete_parent_not_draft'


# ─────────────────────────────────────────────────────────────────────────────
# 结构展开守卫（W2-R1 ~ W2-R6）
# ─────────────────────────────────────────────────────────────────────────────

