# -*- coding: utf-8 -*-
"""销售订单计划行守卫 + billing_amount 口径测试（R-SCH-0 ~ R-SCH-17）

合并自 test_sales_order_schedule_guard.py（delivery/service/状态/删除）、
test_sales_order_schedule_billing_amount.py（billing_amount 口径锁定）
与 test_sales_order_schedule_billing.py（billing 比例/合计数/冻结）：
两者测试的是同一个 SalesOrderGuardService，且 `_FakeDS` 的 SQL 分流、
ORDERS / LINES 数据完全同构，仅 SCHEDULES 与 SUM 查询分支不同。
合并后 `_FakeDS` 取并集（billing_sum / delivery_sum / edges），
删除重复的 `test_billing_qty_not_allowed`，其余断言原样保留。

依据: meta/schemas/sales_order_schedule.yaml
      docs/superpowers/specs/2026-10-26-sales-order-schedule-line-spec.md §3
      docs/superpowers/specs/2026-10-26-sales-order-billing-and-header-discount-spec.md §3.2
"""

from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.unit

from meta.services import sales_order_guard_service as guard_module
from meta.services.sales_order_guard_service import (
    SalesOrderGuardError,
    SalesOrderGuardService,
)


class _FakeDS:
    """按 SQL 特征片段分流，覆盖计划行守卫用到的全部查询。"""

    def __init__(self, orders=None, lines=None, schedules=None,
                 billing_sum=0.0, delivery_sum=0.0, edges=None,
                 raise_on_query=False):
        self.orders = orders or {}
        self.lines = lines or {}
        self.schedules = schedules or {}
        self.billing_sum = billing_sum
        self.delivery_sum = delivery_sum
        self.edges = edges or set()
        self.raise_on_query = raise_on_query

    def query(self, sql, params=None):
        if self.raise_on_query:
            raise RuntimeError('db down')
        p = list(params or [])

        if 'COALESCE(SUM(billing_percent)' in sql:
            return [{'pct': self.billing_sum}]
        if 'COALESCE(SUM(promised_qty)' in sql:
            return [{'qty': self.delivery_sum}]
        if 'FROM doc_flow_edges' in sql:
            return [{'ok': 1}] if (p[0], p[1]) in self.edges else []
        if 'FROM sales_order_schedules WHERE id' in sql:
            row = self.schedules.get(p[0])
            return [row] if row else []
        if 'FROM sales_order_lines l' in sql:
            # 计划行上下文查询（JOIN type_definitions 取行类型交货相关性）
            row = self.lines.get(p[0])
            if not row:
                return []
            row = dict(row)
            row.setdefault('delivery_relevant', 1)  # 同 COALESCE(t.delivery_relevant, 1)
            return [row]
        if 'FROM sales_order_lines WHERE id' in sql:
            row = self.lines.get(p[0])
            return [row] if row else []
        if 'FROM sales_orders WHERE id' in sql:
            row = self.orders.get(p[0])
            return [row] if row else []
        raise AssertionError('unexpected sql: %s' % sql)


ORDERS = {
    10: {'id': 10, 'status': 'draft'},
    11: {'id': 11, 'status': 'submitted'},
}

LINES = {
    # 订单 10 的订单行：数量 10，订单行未指定发货点
    100: {'id': 100, 'order_id': 10, 'qty': 10, 'uom_id': 8,
          'plant_location_id': None},
    # 订单 11 的订单行：数量 5，订单行已指定发货点（默认继承）
    101: {'id': 101, 'order_id': 11, 'qty': 5, 'uom_id': 8,
          'plant_location_id': 900},
    # 订单 10 的另一条订单行：数量 4，订单行已指定发货点
    102: {'id': 102, 'order_id': 10, 'qty': 4, 'uom_id': 8,
          'plant_location_id': 900},
}

SCHEDULES = {
    # 草稿订单下的计划行（可删）
    200: {'id': 200, 'order_id': 10, 'line_id': 100, 'schedule_no': 10,
          'schedule_kind': 'delivery', 'promised_date': '2026-11-01',
          'promised_qty': 1, 'plant_location_id': 900,
          'milestone_code': None, 'service_visit_no': None,
          'status': 'planned'},
    # 已提交订单下的计划行（不可删）
    201: {'id': 201, 'order_id': 11, 'line_id': 101, 'schedule_no': 10,
          'schedule_kind': 'delivery', 'promised_date': '2026-11-01',
          'promised_qty': 1, 'plant_location_id': 900,
          'milestone_code': None, 'service_visit_no': None,
          'status': 'planned'},
    # 已提交订单下的 billing 计划行（非草稿冻结场景）
    300: {'id': 300, 'order_id': 11, 'line_id': 101, 'schedule_no': 20,
          'schedule_kind': 'billing', 'promised_date': '2026-11-30',
          'promised_qty': None, 'billing_percent': 30,
          'plant_location_id': None, 'milestone_code': None,
          'service_visit_no': None, 'status': 'planned'},
}


def _ds(**kwargs):
    return _FakeDS(orders=ORDERS, lines=LINES, schedules=SCHEDULES, **kwargs)


def _create(**over):
    """草稿订单 10 下的一条合法 delivery 计划行。"""
    data = {
        'schedule_no': 10,
        'line_id': 100,
        'order_id': 10,
        'schedule_kind': 'delivery',
        'promised_date': '2026-11-01',
        'promised_qty': 3,
        'plant_location_id': 900,
        'status': 'planned',
    }
    data.update(over)
    return data


def _billing(**over):
    """草稿订单 10 下的一条合法 billing 计划行。"""
    data = {
        'schedule_no': 20,
        'line_id': 100,
        'order_id': 10,
        'schedule_kind': 'billing',
        'promised_date': '2026-11-30',
        'billing_percent': 30,
        'promised_qty': None,
        'plant_location_id': None,
        'service_visit_no': None,
        'milestone_code': None,
        'status': 'planned',
    }
    data.update(over)
    return data


def _update(old, **over):
    data = dict(old)
    data.update(over)
    return data


def _rule(excinfo):
    return excinfo.value.rule


# =============================================================================
# 单条规则（delivery / service / 通用）
# =============================================================================

def test_kind_not_enabled(monkeypatch):
    """R-SCH-10：未启用的 kind 直接拒绝（回退门控到仅 delivery/billing）。"""
    monkeypatch.setattr(guard_module, 'SCHEDULE_KINDS_ENABLED',
                        ('delivery', 'billing'))
    with pytest.raises(SalesOrderGuardError) as exc:
        SalesOrderGuardService(_ds()).validate_schedule_write(
            _create(schedule_kind='service'))
    assert _rule(exc) == 'SCHEDULE_KIND_NOT_ENABLED'


def test_all_kinds_enabled():
    """R-SCH-10：三 kind 全部启用，service 不再被门控拒绝。"""
    assert SalesOrderGuardService(_ds()).validate_schedule_write(
        _create(schedule_kind='service', promised_qty=None,
                service_visit_no=1)) is None


def test_promised_date_required():
    """R-SCH-1：承诺日期必填。"""
    with pytest.raises(SalesOrderGuardError) as exc:
        SalesOrderGuardService(_ds()).validate_schedule_write(
            _create(promised_date=None))
    assert _rule(exc) == 'SCHEDULE_DATE_REQUIRED'


def test_milestone_code_too_long():
    """R-SCH-6：里程碑码长度上限 64。"""
    with pytest.raises(SalesOrderGuardError) as exc:
        SalesOrderGuardService(_ds()).validate_schedule_write(
            _create(milestone_code='M' * 65))
    assert _rule(exc) == 'MILESTONE_CODE_TOO_LONG'


def test_order_mismatch():
    """R-SCH-0：计划行订单必须与订单行一致。"""
    with pytest.raises(SalesOrderGuardError) as exc:
        SalesOrderGuardService(_ds()).validate_schedule_write(
            _create(order_id=11))
    assert _rule(exc) == 'SCHEDULE_ORDER_MISMATCH'


def test_locked_on_create_after_draft():
    """R-SCH-5：订单离开草稿后禁止新增。"""
    with pytest.raises(SalesOrderGuardError) as exc:
        SalesOrderGuardService(_ds()).validate_schedule_write(
            _create(line_id=101, order_id=11))
    assert _rule(exc) == 'SCHEDULE_LOCKED'


def test_locked_on_update_of_frozen_field():
    """R-SCH-5：非草稿订单只允许改期 / 改量 / 改发货点。"""
    old = SCHEDULES[201]
    with pytest.raises(SalesOrderGuardError) as exc:
        SalesOrderGuardService(_ds()).validate_schedule_write(
            _update(old, schedule_no=99), old_data=old, is_create=False)
    assert _rule(exc) == 'SCHEDULE_LOCKED'


def test_update_promised_date_after_draft_allowed():
    """R-SCH-5：非草稿订单仍可改承诺日期。"""
    old = SCHEDULES[201]
    assert SalesOrderGuardService(_ds()).validate_schedule_write(
        _update(old, promised_date='2026-12-01'), old_data=old,
        is_create=False) is None


# ── R-SCH-17：已开票期次只读 ──────────────────────────────────────────────

BILLING_SCHEDULE = {
    'id': 202, 'order_id': 10, 'line_id': 100, 'schedule_no': 10,
    'schedule_kind': 'billing', 'promised_date': '2026-11-15',
    'promised_qty': None, 'plant_location_id': None,
    'milestone_code': None, 'service_visit_no': None,
    'status': 'confirmed', 'billing_percent': 30, 'billed_amount': 300,
}


def _billing_ds(**over):
    schedules = dict(SCHEDULES)
    schedule = dict(BILLING_SCHEDULE)
    schedule.update(over)
    schedules[schedule['id']] = schedule
    return _FakeDS(orders=ORDERS, lines=LINES, schedules=schedules)


def _billing_update(**over):
    return _update(dict(BILLING_SCHEDULE), **over)


def test_billed_period_percent_frozen():
    with pytest.raises(SalesOrderGuardError) as exc:
        SalesOrderGuardService(_billing_ds()).validate_schedule_write(
            _billing_update(billing_percent=40),
            old_data=dict(BILLING_SCHEDULE), is_create=False)
    assert _rule(exc) == 'BILLING_SCHEDULE_IN_USE'
    assert exc.value.field_name == 'billing_percent'


def test_billed_period_date_frozen():
    with pytest.raises(SalesOrderGuardError) as exc:
        SalesOrderGuardService(_billing_ds()).validate_schedule_write(
            _billing_update(promised_date='2026-12-01'),
            old_data=dict(BILLING_SCHEDULE), is_create=False)
    assert _rule(exc) == 'BILLING_SCHEDULE_IN_USE'
    assert exc.value.field_name == 'promised_date'


def test_billed_period_cannot_cancel():
    with pytest.raises(SalesOrderGuardError) as exc:
        SalesOrderGuardService(_billing_ds()).validate_schedule_write(
            _billing_update(status='cancelled'),
            old_data=dict(BILLING_SCHEDULE), is_create=False)
    assert _rule(exc) == 'BILLING_SCHEDULE_IN_USE'
    assert exc.value.field_name == 'status'


def test_unbilled_period_percent_editable():
    assert SalesOrderGuardService(_billing_ds(billed_amount=0, status='planned')) \
        .validate_schedule_write(
            _billing_update(billing_percent=40, status='planned'),
            old_data=dict(BILLING_SCHEDULE, billed_amount=0,
                          status='planned'), is_create=False) is None


def test_billed_period_create_still_allowed():
    assert SalesOrderGuardService(_billing_ds()).validate_schedule_write(
        _create(schedule_kind='billing', promised_qty=None,
                plant_location_id=None, billing_percent=50)) is None


def test_delivery_qty_invalid():
    """R-SCH-3：delivery 承诺量必填且 > 0。"""
    with pytest.raises(SalesOrderGuardError) as exc:
        SalesOrderGuardService(_ds()).validate_schedule_write(
            _create(promised_qty=None))
    assert _rule(exc) == 'DELIVERY_QTY_INVALID'


def test_delivery_qty_exceeded():
    """R-SCH-3：同一行 delivery 合计不得超过订单行数量。"""
    ds = _ds(delivery_sum=9)
    with pytest.raises(SalesOrderGuardError) as exc:
        SalesOrderGuardService(ds).validate_schedule_write(_create())
    assert _rule(exc) == 'DELIVERY_QTY_EXCEEDED'


def test_plant_required():
    """R-SCH-7：订单行与计划行均无发货点时拒绝。"""
    with pytest.raises(SalesOrderGuardError) as exc:
        SalesOrderGuardService(_ds()).validate_schedule_write(
            _create(plant_location_id=None))
    assert _rule(exc) == 'SCHEDULE_PLANT_REQUIRED'


def test_plant_inherited_from_line():
    """R-SCH-7：订单行已指定发货点时，计划行可留空。"""
    assert SalesOrderGuardService(_ds()).validate_schedule_write(
        _create(line_id=102, order_id=10, plant_location_id=None)) is None


def test_service_visit_no_required():
    """R-SCH-4：service 计划行必须填写服务次数。"""
    with pytest.raises(SalesOrderGuardError) as exc:
        SalesOrderGuardService(_ds()).validate_schedule_write(
            _create(schedule_kind='service', promised_qty=None,
                    service_visit_no=None))
    assert _rule(exc) == 'SERVICE_VISIT_NO_REQUIRED'


# ---------------- 删除（R-SCH-8） ----------------

def test_delete_forbidden_when_order_not_draft():
    with pytest.raises(SalesOrderGuardError) as exc:
        SalesOrderGuardService(_ds()).validate_schedule_delete(201)
    assert _rule(exc) == 'SCHEDULE_DELETE_FORBIDDEN'


def test_delete_forbidden_when_derivation_refs():
    ds = _ds(edges={('sales_order_schedule', '200')})
    with pytest.raises(SalesOrderGuardError) as exc:
        SalesOrderGuardService(ds).validate_schedule_delete(200)
    assert _rule(exc) == 'SCHEDULE_DELETE_FORBIDDEN'


def test_delete_allowed():
    assert SalesOrderGuardService(_ds()).validate_schedule_delete(200) is None


# ---------------- 状态流转（R-SCH-9） ----------------

def test_status_planned_to_confirmed():
    old = SCHEDULES[200]
    assert SalesOrderGuardService(_ds()).validate_schedule_write(
        _update(old, status='confirmed'), old_data=old, is_create=False) is None


def test_status_planned_to_completed_invalid():
    """跳过 confirmed 直接完成，非法。"""
    old = SCHEDULES[200]
    with pytest.raises(SalesOrderGuardError) as exc:
        SalesOrderGuardService(_ds()).validate_schedule_write(
            _update(old, status='completed'), old_data=old, is_create=False)
    assert _rule(exc) == 'SCHEDULE_STATUS_INVALID'


def test_status_terminal_immutable():
    """completed / cancelled 为终态，不可回退。"""
    old = _update(SCHEDULES[200], status='completed')
    with pytest.raises(SalesOrderGuardError) as exc:
        SalesOrderGuardService(_ds()).validate_schedule_write(
            _update(old, status='planned'), old_data=old, is_create=False)
    assert _rule(exc) == 'SCHEDULE_STATUS_INVALID'


def test_status_confirmed_to_cancelled():
    old = _update(SCHEDULES[200], status='confirmed')
    assert SalesOrderGuardService(_ds()).validate_schedule_write(
        _update(old, status='cancelled'), old_data=old, is_create=False) is None


def test_status_unknown_value():
    with pytest.raises(SalesOrderGuardError) as exc:
        SalesOrderGuardService(_ds()).validate_schedule_write(
            _create(status='unknown'))
    assert _rule(exc) == 'SCHEDULE_STATUS_INVALID'


# =============================================================================
# billing 守卫（原 test_sales_order_schedule_billing.py）
# =============================================================================

# ---------------- 合法路径 ----------------

def test_billing_create_allowed():
    """billing 已启用：带收款比例与收款日即可创建。"""
    assert SalesOrderGuardService(_ds()).validate_schedule_write(_billing()) is None


def test_billing_percent_at_upper_bound_allowed():
    """R-SCH-11：100 是合法上界。"""
    assert SalesOrderGuardService(_ds()).validate_schedule_write(
        _billing(billing_percent=100)) is None


# ---------------- R-SCH-11 比例 ----------------

def test_billing_percent_required():
    """R-SCH-11：收款比例必填。"""
    with pytest.raises(SalesOrderGuardError) as exc:
        SalesOrderGuardService(_ds()).validate_schedule_write(
            _billing(billing_percent=None))
    assert _rule(exc) == 'BILLING_PERCENT_REQUIRED'


def test_billing_percent_range():
    """R-SCH-11：0 与 101 都越界。"""
    for bad in (0, 101):
        with pytest.raises(SalesOrderGuardError) as exc:
            SalesOrderGuardService(_ds()).validate_schedule_write(
                _billing(billing_percent=bad))
        assert _rule(exc) == 'BILLING_PERCENT_RANGE'


# ---------------- R-SCH-12 禁止字段 ----------------

def test_billing_plant_location_not_allowed():
    """R-SCH-12：billing 不得填写发货点。"""
    with pytest.raises(SalesOrderGuardError) as exc:
        SalesOrderGuardService(_ds()).validate_schedule_write(
            _billing(plant_location_id=900))
    assert _rule(exc) == 'BILLING_FIELD_NOT_ALLOWED'


def test_billing_service_visit_no_not_allowed():
    """R-SCH-12：billing 不得填写服务次数。"""
    with pytest.raises(SalesOrderGuardError) as exc:
        SalesOrderGuardService(_ds()).validate_schedule_write(
            _billing(service_visit_no=1))
    assert _rule(exc) == 'BILLING_FIELD_NOT_ALLOWED'


# ---------------- R-SCH-13 合计上限 ----------------

def test_billing_percent_sum_exceeded():
    """R-SCH-13：本行已计划 80 + 本次 30 = 110 > 100。"""
    with pytest.raises(SalesOrderGuardError) as exc:
        SalesOrderGuardService(_ds(billing_sum=80)).validate_schedule_write(
            _billing(billing_percent=30))
    assert _rule(exc) == 'BILLING_PERCENT_SUM_EXCEEDED'


def test_billing_percent_sum_exactly_100_allowed():
    """R-SCH-13：本行已计划 70 + 本次 30 = 100，允许。"""
    assert SalesOrderGuardService(_ds(billing_sum=70)).validate_schedule_write(
        _billing(billing_percent=30)) is None


# ---------------- R-SCH-14 收款日 ----------------

def test_billing_date_required():
    """R-SCH-14：billing 的承诺日期（收款日）必填。"""
    with pytest.raises(SalesOrderGuardError) as exc:
        SalesOrderGuardService(_ds()).validate_schedule_write(
            _billing(promised_date=None))
    assert _rule(exc) == 'BILLING_DATE_REQUIRED'


# ---------------- R-SCH-15 非草稿冻结 ----------------

def test_billing_percent_locked_after_draft():
    """R-SCH-15：非草稿订单修改收款比例被拒。"""
    old = SCHEDULES[300]
    data = dict(old)
    data['billing_percent'] = 40
    with pytest.raises(SalesOrderGuardError) as exc:
        SalesOrderGuardService(_ds()).validate_schedule_write(
            data, old_data=old, is_create=False)
    assert _rule(exc) == 'BILLING_PERCENT_LOCKED'


def test_billing_date_editable_after_draft():
    """R-SCH-5 收窄：非草稿 billing 仍可改收款日。"""
    old = SCHEDULES[300]
    data = dict(old)
    data['promised_date'] = '2026-12-15'
    assert SalesOrderGuardService(_ds()).validate_schedule_write(
        data, old_data=old, is_create=False) is None


# ---------------- R-SCH-2 保持不动 ----------------

def test_billing_qty_not_allowed():
    """R-SCH-2：billing 仍不得携带承诺数量。"""
    with pytest.raises(SalesOrderGuardError) as exc:
        SalesOrderGuardService(_ds()).validate_schedule_write(
            _billing(promised_qty=3))
    assert _rule(exc) == 'BILLING_QTY_NOT_ALLOWED'


# ---------------- V-A3 三期 60 / 40 / 10 ----------------

def test_billing_percent_sum_60_plus_40_allowed():
    """V-A3：已排 60 + 本次 40 = 100，第二期通过。"""
    assert SalesOrderGuardService(_ds(billing_sum=60)).validate_schedule_write(
        _billing(billing_percent=40)) is None


def test_billing_percent_sum_60_plus_50_rejected():
    """V-A3：第三期再排 50 会让合计 150 > 100，被拒。"""
    with pytest.raises(SalesOrderGuardError) as exc:
        SalesOrderGuardService(_ds(billing_sum=60)).validate_schedule_write(
            _billing(billing_percent=50))
    assert _rule(exc) == 'BILLING_PERCENT_SUM_EXCEEDED'


# ---------------- V-A1 同一行 delivery + billing + service ----------------

def test_same_line_delivery_billing_service_all_enabled():
    """V-A1：同一订单行可同时排 delivery / billing / service（三 kind 全启用）。

    delivery：promised_qty=3（行 qty=10）、显式发货点；
    billing：收款比例 30、收款日；
    service：服务次数 1，门控已解禁，合法通过。
    """
    guard = SalesOrderGuardService(_ds())
    line_id = 100
    order_id = 10

    delivery = {
        'schedule_no': 20,
        'line_id': line_id,
        'order_id': order_id,
        'schedule_kind': 'delivery',
        'promised_date': '2026-11-30',
        'promised_qty': 3,
        'billing_percent': None,
        'plant_location_id': 900,
        'service_visit_no': None,
        'milestone_code': None,
        'status': 'planned',
    }
    assert guard.validate_schedule_write(delivery) is None

    assert guard.validate_schedule_write(_billing()) is None

    service = {
        'schedule_no': 21,
        'line_id': line_id,
        'order_id': order_id,
        'schedule_kind': 'service',
        'promised_date': '2026-11-30',
        'promised_qty': None,
        'billing_percent': None,
        'plant_location_id': None,
        'service_visit_no': 1,
        'milestone_code': None,
        'status': 'planned',
    }
    assert guard.validate_schedule_write(service) is None


# ============================================================================
# 计划行 billing_amount 口径锁定测试（B2 / SO Wave3 T1.2）
# 依据: meta/schemas/sales_order_schedule.yaml
#       docs/superpowers/specs/2026-10-29-so-wave3/spec.md D1
# 口径结论（已在 spec 取证）:
#   `sales_order_lines.net_amount` = 行基额 + 抬头折扣分摊 + 抬头附加费分摊
#   （`sales_order_amount_service.recompute_line`），且折扣列存负值，
#   故 net_amount 即「折后行净额」，billing_amount 不应再单独加减两调整列。
# ============================================================================

_SCHEMA_PATH = Path(__file__).resolve().parents[3] / 'schemas' / 'sales_order_schedule.yaml'
_DOUBLE_COUNT_FIELDS = ('header_discount_amount', 'header_surcharge_amount')


@pytest.fixture(scope='module')
def schema():
    with open(_SCHEMA_PATH, encoding='utf-8') as f:
        return yaml.safe_load(f)


def _field_formula(schema) -> str:
    for field in schema.get('fields') or []:
        if field.get('id') == 'billing_amount':
            return ((field.get('computation') or {}).get('formula') or '')
    raise AssertionError('billing_amount 字段缺失')


def _column_formula(schema) -> str:
    columns = ((schema.get('ui_view_config') or {}).get('list') or {}).get('columns') or []
    for column in columns:
        if column.get('field') == 'billing_amount':
            return ((column.get('computation') or {}).get('formula') or '')
    raise AssertionError('billing_amount 列表列缺失')


class _BillingSchemaDS:
    """只提供跨对象解析所需的 find_by_id。"""

    def __init__(self, line_row):
        self.line_row = line_row
        self.calls = []

    def find_by_id(self, table, record_id):
        self.calls.append((table, record_id))
        return dict(self.line_row) if table == 'sales_order_lines' else None


def _evaluate(formula: str, record: dict, line_row: dict):
    from meta.core.models import registry
    from meta.core.rule_executor import ExpressionEvaluator, RuleContext
    from meta.core.yaml_loader import get_yaml_schema_dir, register_from_directory

    if not registry._objects:
        register_from_directory(get_yaml_schema_dir())

    meta_object = registry.get('sales_order_schedule')
    assert meta_object is not None, 'sales_order_schedule 元对象未加载'
    context = RuleContext(meta_object, record, data_source=_BillingSchemaDS(line_row))
    return ExpressionEvaluator.evaluate(formula, context)


# net_amount = 850.00 即「基额 1000 − 抬头折扣 150」，已是折后行净额
BASE_RECORD = {'id': 1, 'line_id': 7, 'billing_fixed_amount': None}
LINE_ROW = {'id': 7, 'net_amount': 850.0}


class TestBillingAmountFormula:

    def test_two_formula_definitions_identical(self, schema):
        assert _field_formula(schema) == _column_formula(schema)

    def test_formula_does_not_double_count_header_adjustments(self, schema):
        formula = _field_formula(schema)
        for name in _DOUBLE_COUNT_FIELDS:
            assert name not in formula, (
                f'公式引用了 {name}：net_amount 已含该调整，会重复计算')

    def test_full_percent_equals_after_discount_line_net(self, schema):
        formula = _field_formula(schema)
        value = _evaluate(formula, {**BASE_RECORD, 'billing_percent': 100}, LINE_ROW)
        assert value == pytest.approx(850.0)

    def test_thirty_percent_scales_line_net(self, schema):
        formula = _field_formula(schema)
        value = _evaluate(formula, {**BASE_RECORD, 'billing_percent': 30}, LINE_ROW)
        assert value == pytest.approx(255.0)

    def test_null_percent_yields_null(self, schema):
        formula = _field_formula(schema)
        value = _evaluate(formula, {**BASE_RECORD, 'billing_percent': None}, LINE_ROW)
        assert value is None

    def test_missing_line_net_falls_back_to_zero(self, schema):
        formula = _field_formula(schema)
        value = _evaluate(formula, {**BASE_RECORD, 'billing_percent': 100},
                          {'id': 7, 'net_amount': None})
        assert value == pytest.approx(0.0)

    def test_fixed_amount_takes_precedence_over_percent(self, schema):
        """TBD-11 C：固定金额优先，比例仅作兼容（正常由守卫保证互斥）。"""
        formula = _field_formula(schema)
        value = _evaluate(formula, {**BASE_RECORD, 'billing_percent': 30,
                                    'billing_fixed_amount': 600}, LINE_ROW)
        assert value == pytest.approx(600.0)

    def test_fixed_amount_alone_yields_amount(self, schema):
        formula = _field_formula(schema)
        value = _evaluate(formula, {**BASE_RECORD, 'billing_percent': None,
                                    'billing_fixed_amount': 1234.5678}, LINE_ROW)
        assert value == pytest.approx(1234.57)


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
