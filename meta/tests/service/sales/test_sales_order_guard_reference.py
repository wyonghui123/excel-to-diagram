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


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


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

class TestAddressSnapshot:

    def test_snapshot_filled_on_confirm(self):
        snapshot = SalesOrderGuardService(_ds()).snapshot_address_text(
            {'status': 'confirmed', 'ship_to_address_id': 301,
             'bill_to_address_id': 302}, ORDERS[11])
        assert snapshot == {
            'ship_to_address_text': '上海市浦东新区世纪大道 100 号',
            'bill_to_address_text': '上海市静安区南京西路 200 号'}

    def test_snapshot_skipped_when_already_confirmed(self):
        assert SalesOrderGuardService(_ds()).snapshot_address_text(
            {'status': 'confirmed', 'ship_to_address_id': 301}, ORDERS[12]) == {}

    def test_snapshot_skipped_without_address(self):
        assert SalesOrderGuardService(_ds()).snapshot_address_text(
            {'status': 'confirmed'}, ORDERS[11]) == {}

    def test_snapshot_fail_open_on_query_error(self):
        svc = SalesOrderGuardService(_ds(raise_on_query=True))
        assert svc.snapshot_address_text(
            {'status': 'confirmed', 'ship_to_address_id': 301}, ORDERS[11]) == {}

    def test_frozen_after_non_draft(self):
        with pytest.raises(SalesOrderGuardError) as e:
            SalesOrderGuardService(_ds()).validate_order_write(
                {'ship_to_address_text': '改过的地址'}, old_data=ORDERS[12])
        assert e.value.rule == 'address_snapshot_locked'
        assert e.value.field_name == 'ship_to_address_text'

    def test_confirm_allows_snapshot_write(self):
        assert SalesOrderGuardService(_ds()).validate_order_write(
            {'status': 'confirmed', 'ship_to_address_text': '快照值'},
            old_data=ORDERS[11]) is None

    def test_confirm_cannot_clear_snapshot(self):
        old = {**ORDERS[11], 'ship_to_address_text': '原快照'}
        with pytest.raises(SalesOrderGuardError) as e:
            SalesOrderGuardService(_ds()).validate_order_write(
                {'status': 'confirmed', 'ship_to_address_text': ''}, old_data=old)
        assert e.value.rule == 'address_snapshot_locked'

    def test_draft_can_edit_snapshot(self):
        assert SalesOrderGuardService(_ds()).validate_order_write(
            {'ship_to_address_text': '草稿手工填写'}, old_data=ORDERS[10]) is None


# ─────────────────────────────────────────────────────────────────────────────
# B7 行级地址文本快照（确认时逐行冻结 + 手工路径禁写）
# ─────────────────────────────────────────────────────────────────────────────

class TestLineAddressSnapshot:

    SNAPSHOT = {'ship_to_address_text': '上海市浦东新区世纪大道 100 号',
                'bill_to_address_text': '上海市静安区南京西路 200 号'}

    def test_freeze_writes_both_fields(self):
        ds = _ds()
        affected = SalesOrderGuardService(ds).freeze_line_address_text(
            11, self.SNAPSHOT)
        assert affected == 1
        sql, params = ds.executed[0]
        assert 'UPDATE sales_order_lines' in sql
        assert 'ship_to_address_text' in sql and 'bill_to_address_text' in sql
        # 取消行不写
        assert "status <> 'cancelled'" in sql
        assert params == [self.SNAPSHOT['ship_to_address_text'],
                          self.SNAPSHOT['bill_to_address_text'], 11]

    def test_freeze_skips_empty_snapshot(self):
        ds = _ds()
        assert SalesOrderGuardService(ds).freeze_line_address_text(11, {}) == 0
        assert ds.executed == []

    def test_freeze_ignores_blank_field(self):
        ds = _ds()
        SalesOrderGuardService(ds).freeze_line_address_text(
            11, {'ship_to_address_text': '  ', 'bill_to_address_text': '苏州街 1 号'})
        sql, params = ds.executed[0]
        assert 'ship_to_address_text' not in sql
        assert params == ['苏州街 1 号', 11]

    def test_freeze_fail_open_on_write_error(self):
        svc = SalesOrderGuardService(_ds(raise_on_query=True))
        assert svc.freeze_line_address_text(11, self.SNAPSHOT) == 0

    def test_manual_set_rejected_on_create(self):
        with pytest.raises(SalesOrderGuardError) as e:
            SalesOrderGuardService(_ds()).validate_line_write(
                {**BASE_LINE, 'ship_to_address_text': '手工地址'}, is_create=True)
        assert e.value.rule == 'line_address_snapshot_readonly'
        assert e.value.field_name == 'ship_to_address_text'

    def test_manual_change_rejected_on_update(self):
        old = dict(BASE_LINE, id=100, ship_to_address_text='原快照')
        with pytest.raises(SalesOrderGuardError) as e:
            SalesOrderGuardService(_ds()).validate_line_write(
                {**BASE_LINE, 'bill_to_address_text': '改过的账单地址'},
                old_data=old)
        assert e.value.rule == 'line_address_snapshot_readonly'
        assert e.value.field_name == 'bill_to_address_text'

    def test_same_value_echo_allowed_on_update(self):
        old = dict(BASE_LINE, id=100,
                   ship_to_address_text='原快照', bill_to_address_text='原账单')
        assert SalesOrderGuardService(_ds()).validate_line_write(
            {**BASE_LINE, 'ship_to_address_text': '原快照',
             'bill_to_address_text': '原账单'}, old_data=old) is None

    def test_confirmed_order_line_write_rejected(self):
        # 父单非草稿 → 行写入整体拒绝（确认后行地址快照天然不可改）
        with pytest.raises(SalesOrderGuardError) as e:
            SalesOrderGuardService(_ds()).validate_line_write(
                {**BASE_LINE, 'order_id': 12,
                 'ship_to_address_text': '确认后改地址'}, old_data=dict(BASE_LINE, id=200))
        assert e.value.rule == 'line_write_parent_not_draft'


# ─────────────────────────────────────────────────────────────────────────────
# 拦截器接线
# ─────────────────────────────────────────────────────────────────────────────

class TestGuardInterceptor:

    def _ctx(self, object_id, action, params=None, old_data=None):
        return SimpleNamespace(
            meta_object=SimpleNamespace(id=object_id),
            action=action,
            object_id=(params or {}).get('id'),
            params=params or {},
            old_data=old_data,
            extra={},
            data_source=_ds(),
            result=None,
        )

    def test_should_execute_matrix(self):
        it = SalesOrderGuardInterceptor()
        assert it.priority == 49
        assert it.should_execute(self._ctx('sales_order', 'crud_create'))
        assert it.should_execute(self._ctx('sales_order_line', 'crud_delete'))
        assert not it.should_execute(self._ctx('sales_order', 'crud_read'))
        assert not it.should_execute(self._ctx('customer_account', 'crud_create'))

    def test_before_action_converts_to_validation_error(self):
        it = SalesOrderGuardInterceptor()
        ctx = self._ctx('sales_order', 'crud_create',
                        {'document_type_id': 1, 'sales_org_id': 1})
        with pytest.raises(ValidationFailedError) as e:
            it.before_action(ctx)
        assert e.value.details[0]['rule'] == 'sales_org_not_sales'

    def test_before_action_merges_old_data_on_update(self):
        it = SalesOrderGuardInterceptor()
        ctx = self._ctx('sales_order', 'crud_update',
                        {'id': 10, 'status': 'submitted'}, old_data=ORDERS[10])
        it.before_action(ctx)  # 不抛出 = 冻结字段未被误改
        assert ctx.old_data == ORDERS[10]

    def test_before_action_line_delete_records_parent(self):
        it = SalesOrderGuardInterceptor()
        ctx = self._ctx('sales_order_line', 'crud_delete',
                        {'id': 100}, old_data=LINES[100])
        it.before_action(ctx)
        assert ctx.extra['so_parent_order_id'] == 10

    def test_create_fills_service_line_defaults(self):
        it = SalesOrderGuardInterceptor()
        ctx = self._ctx('sales_order_line', 'crud_create',
                        {'order_id': 10, 'line_no': '1', 'line_type_id': 102,
                         'item_id': 3, 'qty': 1, 'uom_id': 2})
        it.before_action(ctx)
        assert ctx.params['billing_method'] == 'fixed_price'
        assert ctx.params['service_duration'] == 8
        assert ctx.params['duration_type'] == 'hour'

    def test_confirm_update_fills_address_snapshot(self):
        it = SalesOrderGuardInterceptor()
        ctx = self._ctx('sales_order', 'crud_update',
                        {'id': 11, 'status': 'confirmed'}, old_data=ORDERS[11])
        it.before_action(ctx)
        assert ctx.params['ship_to_address_text'] == \
            '上海市浦东新区世纪大道 100 号'
        assert ctx.params['bill_to_address_text'] == \
            '上海市静安区南京西路 200 号'

    def test_create_fills_return_line_defaults(self):
        # E6：创建退货行时按引用行补空字段，且与写入参数同一份
        it = SalesOrderGuardInterceptor()
        ctx = self._ctx('sales_order_line', 'crud_create',
                        {'order_id': 14, 'line_no': '3', 'line_type_id': 103,
                         'reference_line_id': 200, 'qty': 1, 'uom_id': 2,
                         'unit_price': 10})
        it.before_action(ctx)
        assert ctx.params['item_id'] == 2
        assert ctx.params['description'] == '原行描述'
        assert ctx.params['customer_item_code'] == 'C-200'
        assert ctx.params['tax_code_id'] == 7


# ─────────────────────────────────────────────────────────────────────────────
# 类型删除引用保护（验收第 6 条）
# ─────────────────────────────────────────────────────────────────────────────

class TestTypeDefinitionDeleteGuard:

    def test_reject_when_referenced_by_orders(self):
        ds = _ds(refs={'sales_orders': {1: 2}})
        with pytest.raises(TypeDefinitionGuardError) as e:
            TypeDefinitionGuardService(ds).validate_delete(1)
        assert e.value.rule == 'referenced_in_use'
        assert '2 条销售订单' in str(e.value)

    def test_reject_when_referenced_by_lines(self):
        ds = _ds(refs={'sales_order_lines': {101: 3}})
        with pytest.raises(TypeDefinitionGuardError) as e:
            TypeDefinitionGuardService(ds).validate_delete(101)
        assert '3 条销售订单行' in str(e.value)

    def test_reject_when_referenced_as_default_type(self):
        ds = _ds(refs={'type_definitions': {101: 1}})
        with pytest.raises(TypeDefinitionGuardError):
            TypeDefinitionGuardService(ds).validate_delete(101)

    def test_reject_when_referenced_by_projects(self):
        ds = _ds(refs={'projects': {1: 2}})
        with pytest.raises(TypeDefinitionGuardError) as e:
            TypeDefinitionGuardService(ds).validate_delete(1)
        assert e.value.rule == 'referenced_in_use'
        assert '2 条' in str(e.value)

    def test_allow_when_unreferenced(self):
        assert TypeDefinitionGuardService(_ds()).validate_delete(999) is None

    def test_interceptor_handles_delete(self):
        from meta.services.type_definition_guard_interceptor import (
            TypeDefinitionGuardInterceptor,
        )
        it = TypeDefinitionGuardInterceptor()
        assert it.should_execute(SimpleNamespace(
            meta_object=SimpleNamespace(id='type_definition'),
            action='crud_delete'))


# ─────────────────────────────────────────────────────────────────────────────
# E6 退货引用链（R-RET-1 ~ R-RET-9）
# ─────────────────────────────────────────────────────────────────────────────

RETURN_LINE = {'order_id': 14, 'line_no': '1', 'line_type_id': 103,
               'item_id': 2, 'qty': 1, 'uom_id': 2, 'unit_price': 10}

# 累计退货夹具：201 有效（4 件）/ 202 已取消（5 件，不占额度）。
# 不并入全局 LINES，避免「引用 200」的行影响既有的行删除用例。
RETURN_HISTORY = {
    201: {'id': 201, 'order_id': 14, 'line_no': '1', 'line_type_id': 103,
          'reference_line_id': 200, 'item_id': 2, 'qty': 4, 'uom_id': 2,
          'status': 'active'},
    202: {'id': 202, 'order_id': 16, 'line_no': '1', 'line_type_id': 103,
          'reference_line_id': 200, 'item_id': 2, 'qty': 5, 'uom_id': 2,
          'status': 'cancelled'},
}


class TestReturnReference:

    def _guard(self):
        lines = dict(LINES)
        lines.update(RETURN_HISTORY)
        ds = _FakeDS(types=TYPES, orders=ORDERS, lines=lines, items=ITEMS,
                     addresses=ADDRESSES, divisions=DIVISIONS,
                     org_functions={(318, 'sales')})
        return SalesOrderGuardService(ds)

    def test_return_line_with_reference_ok(self):
        assert self._guard().validate_line_write(
            {**RETURN_LINE, 'reference_line_id': 200}, is_create=True) is None

    def test_reference_rejected_on_standard_order(self):
        # R-RET-1：非退货单（10 是标准单）
        with pytest.raises(SalesOrderGuardError) as e:
            self._guard().validate_line_write(
                {**RETURN_LINE, 'order_id': 10, 'reference_line_id': 200},
                is_create=True)
        assert e.value.rule == 'return_ref_not_allowed'

    def test_reference_rejected_on_non_return_line(self):
        # R-RET-1：退货单内的非退货行（101 是物料行）
        with pytest.raises(SalesOrderGuardError) as e:
            self._guard().validate_line_write(
                {**RETURN_LINE, 'line_type_id': 101,
                 'reference_line_id': 200}, is_create=True)
        assert e.value.rule == 'return_ref_not_allowed'

    def test_reference_line_not_found(self):
        # R-RET-2：引用行不存在
        with pytest.raises(SalesOrderGuardError) as e:
            self._guard().validate_line_write(
                {**RETURN_LINE, 'reference_line_id': 999}, is_create=True)
        assert e.value.rule == 'return_ref_not_found'

    def test_reference_same_order_rejected(self):
        # R-RET-3：引用本单内的行（300 属于 14）
        with pytest.raises(SalesOrderGuardError) as e:
            self._guard().validate_line_write(
                {**RETURN_LINE, 'reference_line_id': 300}, is_create=True)
        assert e.value.rule == 'return_ref_same_order'

    def test_reference_return_line_rejected(self):
        # R-RET-4：被引用行本身是退货行（201 属于 14）
        with pytest.raises(SalesOrderGuardError) as e:
            self._guard().validate_line_write(
                {**RETURN_LINE, 'order_id': 16,
                 'reference_line_id': 201}, is_create=True)
        assert e.value.rule == 'return_ref_not_return'

    def test_reference_order_not_confirmed(self):
        # R-RET-5：原单（11）仅 submitted
        with pytest.raises(SalesOrderGuardError) as e:
            self._guard().validate_line_write(
                {**RETURN_LINE, 'reference_line_id': 101}, is_create=True)
        assert e.value.rule == 'return_ref_order_not_confirmed'

    def test_reference_customer_mismatch(self):
        # R-RET-6：退货单（15）客户 502 与原单（12）客户 501 不一致
        with pytest.raises(SalesOrderGuardError) as e:
            self._guard().validate_line_write(
                {**RETURN_LINE, 'order_id': 15,
                 'reference_line_id': 200}, is_create=True)
        assert e.value.rule == 'return_ref_customer_mismatch'

    def test_reference_item_mismatch(self):
        # R-RET-7：退货行物料 3 与原行物料 2 不一致
        with pytest.raises(SalesOrderGuardError) as e:
            self._guard().validate_line_write(
                {**RETURN_LINE, 'item_id': 3,
                 'reference_line_id': 200}, is_create=True)
        assert e.value.rule == 'return_ref_item_mismatch'

    def test_reference_qty_exceeded(self):
        # R-RET-8：已退 4 + 本次 2 > 原行 5
        with pytest.raises(SalesOrderGuardError) as e:
            self._guard().validate_line_write(
                {**RETURN_LINE, 'qty': 2, 'reference_line_id': 200},
                is_create=True)
        assert e.value.rule == 'return_qty_exceeded'

    def test_cancelled_return_not_counted(self):
        # R-RET-8：202 已取消不占额度，4 + 1 = 5 恰好等于原行数量
        assert self._guard().validate_line_write(
            {**RETURN_LINE, 'reference_line_id': 200}, is_create=True) is None

    def test_no_reference_skips_return_checks(self):
        # R-RET-1：引用为空时整段跳过（标准单物料行照常写入）
        assert self._guard().validate_line_write(
            dict(BASE_LINE), is_create=True) is None

    def test_delete_rejected_when_referenced_by_return(self):
        # R-RET-9：原行被退货行引用时禁止删除
        lines = dict(LINES)
        lines[211] = {'id': 211, 'order_id': 14, 'line_no': '9',
                      'line_type_id': 103, 'reference_line_id': 100}
        ds = _FakeDS(types=TYPES, orders=ORDERS, lines=lines,
                     org_functions={(318, 'sales')})
        with pytest.raises(SalesOrderGuardError) as e:
            SalesOrderGuardService(ds).validate_line_delete(100)
        assert e.value.rule == 'line_has_return_refs'

    def test_defaults_copy_blank_fields(self):
        # E6：只复制空值字段，且不含 qty / unit_price / plant_location_id
        defaults = SalesOrderGuardService(_ds()).return_line_defaults(
            {'reference_line_id': 200})
        assert defaults == {'item_id': 2, 'customer_item_code': 'C-200',
                            'description': '原行描述', 'uom_id': 2,
                            'tax_code_id': 7}
        for field in ('qty', 'unit_price', 'plant_location_id'):
            assert field not in defaults

    def test_defaults_do_not_override_explicit_values(self):
        defaults = SalesOrderGuardService(_ds()).return_line_defaults(
            {'reference_line_id': 200, 'item_id': 3,
             'description': '手工描述'})
        assert 'item_id' not in defaults
        assert 'description' not in defaults
        assert defaults['customer_item_code'] == 'C-200'

    def test_defaults_empty_without_reference(self):
        assert SalesOrderGuardService(_ds()).return_line_defaults({}) == {}

    def test_defaults_empty_when_reference_missing(self):
        assert SalesOrderGuardService(_ds()).return_line_defaults(
            {'reference_line_id': 999}) == {}
