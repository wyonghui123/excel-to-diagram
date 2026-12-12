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


BASE_LINE = {'order_id': 10, 'line_no': '1', 'line_type_id': 101,
             'item_id': 2, 'qty': 1, 'uom_id': 2, 'unit_price': 10}

class TestExpandLineWrite:

    def test_rejects_expand_fields_on_create(self):
        for field, value in (('configuration_id', 901),
                             ('parent_line_id', 100),
                             ('component_no', 'L0010')):
            with pytest.raises(SalesOrderGuardError) as e:
                SalesOrderGuardService(_ds()).validate_line_write(
                    {**BASE_LINE, field: value}, is_create=True)
            assert e.value.rule == 'expand_field_readonly'
            assert e.value.field_name == field

    def test_rejects_changed_expand_field_on_update(self):
        old = dict(BASE_LINE, id=100, order_id=10, parent_line_id=100)
        with pytest.raises(SalesOrderGuardError) as e:
            SalesOrderGuardService(_ds()).validate_line_write(
                {**BASE_LINE, 'component_no': 'L0020'}, old_data=old)
        assert e.value.rule == 'expand_field_readonly'

    def test_allows_same_expand_field_on_update(self):
        old = dict(BASE_LINE, id=100, order_id=10, parent_line_id=100,
                   component_no='L0010')
        assert SalesOrderGuardService(_ds()).validate_line_write(
            {**BASE_LINE, 'component_no': 'L0010', 'parent_line_id': 100},
            old_data=old) is None

    def test_rejects_component_item_change(self):
        old = dict(BASE_LINE, id=100, order_id=10, parent_line_id=100)
        with pytest.raises(SalesOrderGuardError) as e:
            SalesOrderGuardService(_ds()).validate_line_write(
                {**BASE_LINE, 'item_id': 3}, old_data=old)
        assert e.value.rule == 'component_item_immutable'

    def test_rejects_component_no_format(self):
        old = dict(BASE_LINE, id=100, order_id=10, parent_line_id=100,
                   component_no='X0010')
        with pytest.raises(SalesOrderGuardError) as e:
            SalesOrderGuardService(_ds()).validate_line_write(
                {**BASE_LINE, 'component_no': 'X0010', 'parent_line_id': 100},
                old_data=old)
        assert e.value.rule == 'component_no_format'

    def test_rejects_unknown_pricing_mode(self):
        with pytest.raises(SalesOrderGuardError) as e:
            SalesOrderGuardService(_ds()).validate_line_write(
                {**BASE_LINE, 'pricing_mode': 'gift'}, is_create=True)
        assert e.value.rule == 'pricing_mode_invalid'

    def test_accepts_known_pricing_mode(self):
        for mode in ('standalone', 'bundle_price', 'component_price',
                     'base_plus_option'):
            assert SalesOrderGuardService(_ds()).validate_line_write(
                {**BASE_LINE, 'pricing_mode': mode}, is_create=True) is None

    def test_rejects_location_on_service_line(self):
        with pytest.raises(SalesOrderGuardError) as e:
            SalesOrderGuardService(_ds()).validate_line_write(
                {**BASE_LINE, 'line_type_id': 102, 'plant_location_id': 7},
                is_create=True)
        assert e.value.rule == 'service_line_no_location'

    def test_delete_rejects_parent_with_children(self):
        lines = dict(LINES)
        lines[200] = {'id': 200, 'order_id': 10, 'line_no': '2',
                      'line_type_id': 101, 'parent_line_id': 100}
        ds = _FakeDS(types=TYPES, orders=ORDERS, lines=lines,
                     org_functions={(318, 'sales')})
        with pytest.raises(SalesOrderGuardError) as e:
            SalesOrderGuardService(ds).validate_line_delete(100)
        assert e.value.rule == 'line_has_children'

    def test_delete_child_ok(self):
        lines = dict(LINES)
        lines[200] = {'id': 200, 'order_id': 10, 'line_no': '2',
                      'line_type_id': 101, 'parent_line_id': 100}
        ds = _FakeDS(types=TYPES, orders=ORDERS, lines=lines,
                     org_functions={(318, 'sales')})
        assert SalesOrderGuardService(ds).validate_line_delete(200) is None


# ─────────────────────────────────────────────────────────────────────────────
# W2-A 服务行属性
# ─────────────────────────────────────────────────────────────────────────────

SERVICE_LINE = {**BASE_LINE, 'line_type_id': 102, 'item_id': 3}


class TestServiceLine:

    def test_service_line_ok(self):
        assert SalesOrderGuardService(_ds()).validate_line_write(
            {**SERVICE_LINE, 'service_start_date': '2026-11-01',
             'service_end_date': '2026-11-02', 'billing_method': 'fixed_price',
             'service_duration': 4, 'duration_type': 'hour'},
            is_create=True) is None

    def test_goods_item_rejects_service_fields(self):
        with pytest.raises(SalesOrderGuardError) as e:
            SalesOrderGuardService(_ds()).validate_line_write(
                {**BASE_LINE, 'billing_method': 'fixed_price'}, is_create=True)
        assert e.value.rule == 'service_field_non_service_item'

    def test_no_item_rejects_service_fields(self):
        data = {k: v for k, v in BASE_LINE.items() if k != 'item_id'}
        data.update({'description': '咨询', 'service_start_date': '2026-11-01'})
        with pytest.raises(SalesOrderGuardError) as e:
            SalesOrderGuardService(_ds()).validate_line_write(data, is_create=True)
        assert e.value.rule == 'service_field_non_service_item'

    def test_service_item_must_be_active(self):
        with pytest.raises(SalesOrderGuardError) as e:
            SalesOrderGuardService(_ds()).validate_line_write(
                {**SERVICE_LINE, 'item_id': 4}, is_create=True)
        assert e.value.rule == 'service_item_not_sellable'

    def test_sellable_status_follows_schema(self, monkeypatch):
        """W2-SVC-2 的判据来自 schema 的 value_help 过滤，不在 Python 里另写一份。"""
        import meta.services.sales_order_guard_service as guard_service
        monkeypatch.setattr(guard_service, '_sellable_statuses',
                            lambda: ('active', 'issued'))
        items = dict(ITEMS)
        items[5] = {'id': 5, 'item_type': 'service', 'status': 'issued'}
        ds = _FakeDS(types=TYPES, orders=ORDERS, lines=LINES, items=items,
                     org_functions={(318, 'sales')})
        assert SalesOrderGuardService(ds).validate_line_write(
            {**SERVICE_LINE, 'item_id': 5}, is_create=True) is None

    def test_status_outside_schema_rejected(self, monkeypatch):
        import meta.services.sales_order_guard_service as guard_service
        monkeypatch.setattr(guard_service, '_sellable_statuses', lambda: ('active',))
        items = dict(ITEMS)
        items[5] = {'id': 5, 'item_type': 'service', 'status': 'issued'}
        ds = _FakeDS(types=TYPES, orders=ORDERS, lines=LINES, items=items,
                     org_functions={(318, 'sales')})
        with pytest.raises(SalesOrderGuardError) as e:
            SalesOrderGuardService(ds).validate_line_write(
                {**SERVICE_LINE, 'item_id': 5}, is_create=True)
        assert e.value.rule == 'service_item_not_sellable'

    def test_end_before_start_rejected(self):
        with pytest.raises(SalesOrderGuardError) as e:
            SalesOrderGuardService(_ds()).validate_line_write(
                {**SERVICE_LINE, 'service_start_date': '2026-11-02',
                 'service_end_date': '2026-11-01'}, is_create=True)
        assert e.value.rule == 'service_date_range'

    def test_duration_must_be_positive(self):
        with pytest.raises(SalesOrderGuardError) as e:
            SalesOrderGuardService(_ds()).validate_line_write(
                {**SERVICE_LINE, 'service_duration': 0, 'duration_type': 'hour'},
                is_create=True)
        assert e.value.rule == 'service_duration_invalid'

    def test_duration_requires_duration_type(self):
        with pytest.raises(SalesOrderGuardError) as e:
            SalesOrderGuardService(_ds()).validate_line_write(
                {**SERVICE_LINE, 'service_duration': 2}, is_create=True)
        assert e.value.rule == 'duration_type_required'

    def test_enum_must_be_whitelisted(self):
        with pytest.raises(SalesOrderGuardError) as e:
            SalesOrderGuardService(_ds()).validate_line_write(
                {**SERVICE_LINE, 'billing_method': 'free'}, is_create=True)
        assert e.value.rule == 'service_enum_invalid'

    def test_item_missing_is_fail_open(self):
        data = {**SERVICE_LINE, 'item_id': 999, 'billing_method': 'fixed_price'}
        assert SalesOrderGuardService(_ds()).validate_line_write(
            data, is_create=True) is None

    def test_defaults_from_item(self):
        defaults = SalesOrderGuardService(_ds()).service_line_defaults({'item_id': 3})
        assert defaults == {'billing_method': 'fixed_price',
                            'required_resource_type': 'engineer',
                            'service_duration': 8, 'duration_type': 'hour'}

    def test_defaults_do_not_override_explicit_values(self):
        defaults = SalesOrderGuardService(_ds()).service_line_defaults(
            {'item_id': 3, 'billing_method': 'milestone'})
        assert 'billing_method' not in defaults
        assert defaults['duration_type'] == 'hour'

    def test_defaults_empty_for_goods(self):
        assert SalesOrderGuardService(_ds()).service_line_defaults(
            {'item_id': 2}) == {}


# ─────────────────────────────────────────────────────────────────────────────
# R-INV-18：billing_relevance 受控字段（Wave B）
# ─────────────────────────────────────────────────────────────────────────────

PLAN_LINE = {**SERVICE_LINE, 'id': 100,
             'billing_relevance': 'delivery', 'billing_method': 'milestone'}


class TestBillingRelevance:

    def test_create_plan_requires_milestone_method(self):
        data = {**PLAN_LINE, 'id': None, 'billing_relevance': 'plan',
                'billing_method': 'fixed_price'}
        with pytest.raises(SalesOrderGuardError) as e:
            SalesOrderGuardService(_ds()).validate_line_write(
                data, is_create=True)
        assert e.value.rule == 'BILLING_PLAN_REQUIRED'
        assert e.value.field_name == 'billing_method'

    def test_create_plan_ok_without_schedule(self):
        data = {**PLAN_LINE, 'id': None, 'billing_relevance': 'plan'}
        assert SalesOrderGuardService(_ds()).validate_line_write(
            data, is_create=True) is None

    def test_update_plan_requires_existing_schedule(self):
        data = {**PLAN_LINE, 'billing_relevance': 'plan'}
        with pytest.raises(SalesOrderGuardError) as e:
            SalesOrderGuardService(_ds()).validate_line_write(
                data, old_data=dict(PLAN_LINE), is_create=False)
        assert e.value.rule == 'BILLING_PLAN_REQUIRED'
        assert e.value.field_name == 'billing_relevance'

    def test_update_plan_ok_with_schedule(self):
        data = {**PLAN_LINE, 'billing_relevance': 'plan'}
        assert SalesOrderGuardService(_ds(billing_schedules={'100'})) \
            .validate_line_write(data, old_data=dict(PLAN_LINE),
                                 is_create=False) is None

    def test_guard_plan_fields_locked_after_schedule(self):
        """D40：期次生成后行级计划字段冻结。"""
        data = {**PLAN_LINE, 'billing_period_count': 12}
        with pytest.raises(SalesOrderGuardError) as e:
            SalesOrderGuardService(_ds(billing_schedules={'100'})) \
                .validate_line_write(
                    data, old_data={**PLAN_LINE, 'billing_period_count': 6},
                    is_create=False)
        assert e.value.rule == 'ORDER_BILLING_PLAN_LOCKED'
        assert e.value.field_name == 'billing_period_count'

    def test_plan_fields_editable_before_schedule(self):
        """D40：草稿且无期次时计划字段可改。"""
        data = {**PLAN_LINE, 'billing_period_count': 12}
        assert SalesOrderGuardService(_ds()).validate_line_write(
            data, old_data={**PLAN_LINE, 'billing_period_count': 6},
            is_create=False) is None

    def test_relevance_frozen_after_submit(self):
        with pytest.raises(SalesOrderGuardError) as e:
            SalesOrderGuardService(_ds())._validate_billing_relevance(
                {'billing_relevance': 'plan'},
                {'id': 200, 'billing_relevance': 'delivery'},
                False, {'status': 'confirmed'})
        assert e.value.rule == 'BILLING_RELEVANCE_LOCKED'

    def test_relevance_frozen_when_invoiced(self):
        data = {**PLAN_LINE, 'billing_relevance': 'plan'}
        with pytest.raises(SalesOrderGuardError) as e:
            SalesOrderGuardService(_ds(invoice_ref_lines={'100'})) \
                .validate_line_write(data, old_data=dict(PLAN_LINE),
                                     is_create=False)
        assert e.value.rule == 'BILLING_RELEVANCE_LOCKED'

    def test_invalid_relevance_rejected(self):
        data = {**PLAN_LINE, 'billing_relevance': 'sometimes'}
        with pytest.raises(SalesOrderGuardError) as e:
            SalesOrderGuardService(_ds()).validate_line_write(
                data, old_data=dict(PLAN_LINE), is_create=False)
        assert e.value.rule == 'BILLING_RELEVANCE_LOCKED'

    def test_plan_to_delivery_blocked_when_billed(self):
        data = {**PLAN_LINE, 'billing_relevance': 'delivery'}
        old = {**PLAN_LINE, 'billing_relevance': 'plan'}
        with pytest.raises(SalesOrderGuardError) as e:
            SalesOrderGuardService(_ds(billing_billed={'100': 300})) \
                .validate_line_write(data, old_data=old, is_create=False)
        assert e.value.rule == 'BILLING_PLAN_IN_USE'

    def test_plan_to_delivery_ok_when_unbilled(self):
        data = {**PLAN_LINE, 'billing_relevance': 'delivery'}
        old = {**PLAN_LINE, 'billing_relevance': 'plan'}
        assert SalesOrderGuardService(_ds(billing_billed={'100': 0})) \
            .validate_line_write(data, old_data=old, is_create=False) is None


# ─────────────────────────────────────────────────────────────────────────────
# W2-D 地址文本快照
# ─────────────────────────────────────────────────────────────────────────────

