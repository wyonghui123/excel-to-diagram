# -*- coding: utf-8 -*-
"""销售订单行测试集合：数量/单位约束 + 项目任务 + 状态机声明

合并自:
  · test_sales_order_line_uom_qty_all.py（E9 / R-QTY-1~6、R-SU-1~5 / V-SU-3 / V-SU-4）
  · test_sales_order_line_project_task.py（G15 P2-1 R1-R5 项目任务守卫）
  · test_sales_order_line_state_transition.py（Spec §10 TBD-4 / §0 C3 / §4.8 INV）

依据: docs/superpowers/specs/2026-10-26-sales-order-master-data-gap-spec.md §11 / §2.4-2.8
      docs/specs/spec-project-g15-eto-solution-2026-11-04.md §4.1
      docs/superpowers/specs/2026-10-28-sales-order-fulfillment-status-writeback-spec.md
      meta/schemas/items.yaml（min_order_qty / order_multiple）
      meta/migrations/v143__item_order_quantity_rules.py
"""

import importlib.util
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

pytestmark = pytest.mark.unit

from meta.core.models import MetaStateTransition, RuleTrigger, RuleType
from meta.core.yaml_loader import parse_rule
from meta.services.sales_order_guard_interceptor import (
    SalesOrderGuardInterceptor,
)
from meta.services.sales_order_guard_service import (
    SO_LINE_PROJECT_MISMATCH,
    SO_LINE_SEGMENT_TASK_CONFLICT,
    SO_LINE_TASK_PROJECT_REQUIRED,
    SalesOrderGuardError,
    SalesOrderGuardService,
)
# 并发 conftest 的 raw SQL 守卫: DML 以参数形式表达 (factories 白名单内)
from meta.tests.factories._raw_sql_bridge import insert, update

_MIGRATION = (Path(__file__).resolve().parents[2]
              / 'migrations' / 'v143__item_order_quantity_rules.py')


# ─────────────────────────────────────────────────────────────────────────────
# 假数据源：只覆盖守卫 + UomQuantityService 用到的查询
# ─────────────────────────────────────────────────────────────────────────────

class _FakeDS:
    def __init__(self, types=None, orders=None, items=None,
                 uoms=None, groups=None, item_conversions=None,
                 group_conversions=None):
        self.types = types or {}
        self.orders = orders or {}
        self.items = items or {}
        self.uoms = uoms or {}
        self.groups = groups or {}
        self.item_conversions = item_conversions or {}
        self.group_conversions = group_conversions or {}

    def query(self, sql, params=None):
        p = list(params or [])

        if 'FROM type_definitions WHERE id' in sql:
            row = self.types.get(p[0])
            return [row] if row else []
        if 'FROM sales_orders WHERE id' in sql:
            row = self.orders.get(p[0])
            return [row] if row else []
        # 同时服务于守卫 _load_item 与 UomQuantityService.resolve
        if 'FROM items WHERE id' in sql:
            row = self.items.get(p[0])
            return [row] if row else []
        if 'FROM item_uom_conversions' in sql:
            factor = self.item_conversions.get((p[0], p[1]))
            return [{'factor': factor}] if factor is not None else []
        if 'FROM uom_conversions' in sql:
            factor = self.group_conversions.get((p[0], p[1]))
            return [{'factor': factor}] if factor is not None else []
        if 'FROM uom_groups WHERE id' in sql:
            row = self.groups.get(p[0])
            return [row] if row else []
        if 'FROM uoms WHERE id IN' in sql:
            return [row for key, row in self.uoms.items() if key in p]
        raise AssertionError('unexpected sql: %s' % sql)


TYPES = {
    1: {'id': 1, 'code': 'TA', 'scope_bo': 'sales_order', 'level': 'header',
        'document_category': 'standard'},
    2: {'id': 2, 'code': 'RE', 'scope_bo': 'sales_order', 'level': 'header',
        'document_category': 'return'},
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
         'sales_org_id': 318, 'org_id': 318, 'order_date': '2026-10-27',
         'customer_account_id': 501},
    14: {'id': 14, 'order_no': 'SO-202610-000005', 'document_type_id': 2,
         'status': 'draft', 'currency_id': 8, 'exchange_rate': 1,
         'sales_org_id': 318, 'org_id': 318, 'order_date': '2026-10-27',
         'customer_account_id': 501},
}

# 单位：1 = KG（组 1 基本单位），2 = BOX（1 BOX = 10 KG），99 = 未知单位
UOMS = {
    1: {'id': 1, 'uom_group_id': 1},
    2: {'id': 2, 'uom_group_id': 1},
}
GROUPS = {
    1: {'id': 1, 'base_uom_id': 1},
}
GROUP_CONVERSIONS = {
    (1, 2): 10,   # 1 BOX = 10 KG
}

# 物料矩阵
ITEMS = {
    # 最小量 50 KG，锚单位退回 base_uom
    2: {'id': 2, 'item_type': 'goods', 'status': 'active', 'base_uom': 1,
        'sales_uom': None, 'min_order_qty': 50, 'order_multiple': None},
    # 服务物料：R-QTY 豁免
    3: {'id': 3, 'item_type': 'service', 'status': 'active', 'base_uom': 1,
        'sales_uom': None, 'min_order_qty': 50, 'order_multiple': 10},
    # 锚单位 = sales_uom（BOX），最小量 5 BOX
    4: {'id': 4, 'item_type': 'goods', 'status': 'active', 'base_uom': 1,
        'sales_uom': 2, 'min_order_qty': 5, 'order_multiple': None},
    # 只有订单倍数 10 KG
    5: {'id': 5, 'item_type': 'goods', 'status': 'active', 'base_uom': 1,
        'sales_uom': None, 'min_order_qty': None, 'order_multiple': 10},
    # 两项都为空：不约束
    6: {'id': 6, 'item_type': 'goods', 'status': 'active', 'base_uom': 1,
        'sales_uom': None, 'min_order_qty': None, 'order_multiple': None},
    # 两项同时存在：最小量 50 KG + 倍数 10 KG
    7: {'id': 7, 'item_type': 'goods', 'status': 'active', 'base_uom': 1,
        'sales_uom': None, 'min_order_qty': 50, 'order_multiple': 10},
}


def _ds(**kwargs):
    return _FakeDS(types=TYPES, orders=ORDERS, items=ITEMS, uoms=UOMS,
                   groups=GROUPS, group_conversions=GROUP_CONVERSIONS,
                   **kwargs)


def _line(**over):
    data = {'order_id': 10, 'line_type_id': 101, 'item_id': 2,
            'uom_id': 1, 'qty': 50, 'description': '测试行'}
    data.update(over)
    return data


def _validate(data, old_data=None, is_create=True):
    return SalesOrderGuardService(_ds()).validate_line_write(
        data, old_data=old_data, is_create=is_create)


# ─────────────────────────────────────────────────────────────────────────────
# 最小订单量
# ─────────────────────────────────────────────────────────────────────────────

class TestMinOrderQty:

    def test_below_min_rejected(self):
        with pytest.raises(SalesOrderGuardError) as e:
            _validate(_line(qty=49))
        assert e.value.rule == 'qty_below_min_order'
        assert e.value.field_name == 'qty'

    def test_equal_min_passes(self):
        assert _validate(_line(qty=50)) is None

    def test_blank_sales_uom_falls_back_to_base(self):
        # item 2 无 sales_uom → 锚单位取 base_uom（KG），50 为界
        _validate(_line(item_id=2, uom_id=1, qty=50))
        with pytest.raises(SalesOrderGuardError) as e:
            _validate(_line(item_id=2, uom_id=1, qty=49.9))
        assert e.value.rule == 'qty_below_min_order'

    def test_sales_uom_anchor_used(self):
        # item 4 锚单位 BOX，最小量 5 BOX：行单位同锚单位
        _validate(_line(item_id=4, uom_id=2, qty=5))
        with pytest.raises(SalesOrderGuardError) as e:
            _validate(_line(item_id=4, uom_id=2, qty=4))
        assert e.value.rule == 'qty_below_min_order'


# ─────────────────────────────────────────────────────────────────────────────
# 订单倍数
# ─────────────────────────────────────────────────────────────────────────────

class TestOrderMultiple:

    def test_non_multiple_rejected(self):
        with pytest.raises(SalesOrderGuardError) as e:
            _validate(_line(item_id=5, qty=35))
        assert e.value.rule == 'qty_not_order_multiple'
        assert e.value.field_name == 'qty'

    def test_multiple_passes(self):
        assert _validate(_line(item_id=5, qty=30)) is None

    def test_floating_noise_within_tolerance_passes(self):
        assert _validate(_line(item_id=5, qty=30.0000005)) is None

    def test_min_checked_before_multiple(self):
        # item 7：45 既低于最小量 50，也不是倍数 10 → 先报最小量
        with pytest.raises(SalesOrderGuardError) as e:
            _validate(_line(item_id=7, qty=45))
        assert e.value.rule == 'qty_below_min_order'

        with pytest.raises(SalesOrderGuardError) as e:
            _validate(_line(item_id=7, qty=55))
        assert e.value.rule == 'qty_not_order_multiple'

        _validate(_line(item_id=7, qty=50))


# ─────────────────────────────────────────────────────────────────────────────
# 换算 / fail-open
# ─────────────────────────────────────────────────────────────────────────────

class TestConversionAndFailOpen:

    def test_anchor_kg_line_box(self):
        # item 2 最小量 50 KG → 行单位 BOX 折算为 5
        _validate(_line(item_id=2, uom_id=2, qty=5))
        with pytest.raises(SalesOrderGuardError) as e:
            _validate(_line(item_id=2, uom_id=2, qty=4))
        assert e.value.rule == 'qty_below_min_order'

    def test_anchor_box_line_kg(self):
        # item 4 最小量 5 BOX → 行单位 KG 折算为 50
        _validate(_line(item_id=4, uom_id=1, qty=50))
        with pytest.raises(SalesOrderGuardError) as e:
            _validate(_line(item_id=4, uom_id=1, qty=45))
        assert e.value.rule == 'qty_below_min_order'

    def test_multiple_converted_to_line_uom(self):
        # item 5 倍数 10 KG → 行单位 BOX 折算为 1 BOX
        _validate(_line(item_id=5, uom_id=2, qty=1))
        with pytest.raises(SalesOrderGuardError) as e:
            _validate(_line(item_id=5, uom_id=2, qty=1.5))
        assert e.value.rule == 'qty_not_order_multiple'

    def test_unknown_uom_fail_open(self):
        # 单位 99 无法换算：convert 返回 None → 不判定
        assert _validate(_line(item_id=2, uom_id=99, qty=1)) is None
        assert _validate(_line(item_id=5, uom_id=99, qty=3)) is None

    def test_unknown_item_fail_open(self):
        assert _validate(_line(item_id=999, uom_id=1, qty=1)) is None


# ─────────────────────────────────────────────────────────────────────────────
# 更新：仅 qty / item_id / uom_id 变化时校验
# ─────────────────────────────────────────────────────────────────────────────

_OLD_LINE = {'order_id': 10, 'line_type_id': 101, 'item_id': 2,
             'uom_id': 1, 'qty': 40, 'description': '存量行'}


class TestUpdateSkip:

    def test_other_field_only_skips_legacy_value(self):
        # 存量 40 低于最小量 50，但 qty / item / uom 都没变 → 放行
        data = dict(_OLD_LINE, description='改描述')
        assert _validate(data, old_data=_OLD_LINE, is_create=False) is None

    def test_qty_change_triggers(self):
        data = dict(_OLD_LINE, qty=45)
        with pytest.raises(SalesOrderGuardError) as e:
            _validate(data, old_data=_OLD_LINE, is_create=False)
        assert e.value.rule == 'qty_below_min_order'

    def test_uom_change_triggers(self):
        # 换成 BOX：4 < 折算最小量 5
        data = dict(_OLD_LINE, uom_id=2, qty=4)
        with pytest.raises(SalesOrderGuardError) as e:
            _validate(data, old_data=_OLD_LINE, is_create=False)
        assert e.value.rule == 'qty_below_min_order'

    def test_item_change_triggers(self):
        # 换成 item 5（倍数 10 KG）：40 是整数倍 → 通过；35 拒绝
        data = dict(_OLD_LINE, item_id=5, qty=40)
        _validate(data, old_data=_OLD_LINE, is_create=False)

        data = dict(_OLD_LINE, item_id=5, qty=35)
        with pytest.raises(SalesOrderGuardError) as e:
            _validate(data, old_data=_OLD_LINE, is_create=False)
        assert e.value.rule == 'qty_not_order_multiple'


# ─────────────────────────────────────────────────────────────────────────────
# 豁免
# ─────────────────────────────────────────────────────────────────────────────

class TestExemptions:

    def test_return_order_exempt(self):
        assert _validate(_line(order_id=14, item_id=2, qty=1)) is None

    def test_return_line_exempt(self):
        assert _validate(_line(line_type_id=103, item_id=2, qty=1)) is None

    def test_service_item_exempt(self):
        assert _validate(_line(item_id=3, qty=1)) is None

    def test_no_limits_exempt(self):
        assert _validate(_line(item_id=6, qty=0.1)) is None


# ─────────────────────────────────────────────────────────────────────────────
# v143 迁移幂等
# ─────────────────────────────────────────────────────────────────────────────

def _load_migration():
    spec = importlib.util.spec_from_file_location(
        'v143_item_order_quantity_rules', _MIGRATION)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _build_db(path, with_table=True):
    conn = sqlite3.connect(str(path))
    try:
        if with_table:
            conn.execute('CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT)')
            insert(conn, 'items', rows=[{'id': 1, 'name': 'a'},
                                        {'id': 2, 'name': 'b'}])
        conn.commit()
    finally:
        conn.close()
    return path


def _columns(path):
    conn = sqlite3.connect(str(path))
    try:
        return {row[1]: row for row in conn.execute('PRAGMA table_info(items)')}
    finally:
        conn.close()


def _set_item(path, item_id, **values):
    conn = sqlite3.connect(str(path))
    try:
        update(conn, 'items', {'id': item_id}, **values)
        conn.commit()
    finally:
        conn.close()


class TestMigration:

    def test_migrate_adds_columns_and_is_idempotent(self, tmp_path, capsys):
        db = _build_db(tmp_path / 'v143_add.db')
        mod = _load_migration()

        assert mod.verify(db) is False
        assert mod.migrate(db) is True
        assert mod.verify(db) is True

        cols = _columns(db)
        assert cols['min_order_qty'][3] == 0   # notnull == 0 可空
        assert cols['order_multiple'][3] == 0
        assert '[ADD]' in capsys.readouterr().out

        # 复跑：列已存在 → SKIP，不报错
        assert mod.migrate(db) is True
        out = capsys.readouterr().out
        assert out.count('[SKIP]') == 2

    def test_non_positive_values_reported_not_blocked(self, tmp_path, capsys):
        db = _build_db(tmp_path / 'v143_dirty.db')
        mod = _load_migration()
        assert mod.migrate(db) is True
        capsys.readouterr()

        _set_item(db, 1, min_order_qty=0)
        _set_item(db, 2, order_multiple=-2)
        assert mod.migrate(db) is True

        out = capsys.readouterr().out
        assert 'min_order_qty <= 0：1 条' in out
        assert 'order_multiple <= 0：1 条' in out
        assert '只报告，不阻断' in out
        assert mod.verify(db) is True

    def test_rollback_keeps_columns(self, tmp_path):
        db = _build_db(tmp_path / 'v143_keep.db')
        mod = _load_migration()
        assert mod.migrate(db) is True

        assert mod.rollback(db) is True
        assert mod.downgrade is mod.rollback
        cols = _columns(db)
        assert 'min_order_qty' in cols and 'order_multiple' in cols
        assert mod.verify(db) is True

    def test_missing_table_returns_false(self, tmp_path):
        db = _build_db(tmp_path / 'v143_empty.db', with_table=False)
        mod = _load_migration()
        assert mod.migrate(db) is False
        assert mod.verify(db) is False

    def test_missing_db_returns_false(self, tmp_path):
        mod = _load_migration()
        missing = tmp_path / 'no_such.db'
        assert mod.migrate(missing) is False
        assert mod.verify(missing) is False
        assert mod.rollback(missing) is False


# ============================================================================
# 行默认单位与单位兼容校验（R-SU-1 ~ R-SU-5 / V-SU-3 / V-SU-4）
# ============================================================================

def _key(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return value


class _UomFakeDS:
    """按 SQL 特征片段分流的假数据源，覆盖守卫与换算判定用到的查询。"""

    def __init__(self, items=None, uoms=None, groups=None,
                 item_convs=None, group_convs=None, types=None,
                 orders=None, lines=None):
        self.items = items or {}
        self.uoms = uoms or {}
        self.groups = groups or {}
        self.item_convs = item_convs or {}
        self.group_convs = group_convs or {}
        self.types = types or {}
        self.orders = orders or {}
        self.lines = lines or {}

    def query(self, sql, params=None):
        p = list(params or [])
        if 'FROM type_definitions' in sql:
            row = self.types.get(_key(p[0]))
            return [row] if row else []
        if 'FROM items' in sql:
            row = self.items.get(_key(p[0]))
            return [row] if row else []
        if 'FROM uoms' in sql:
            if ' IN (' in sql:
                wanted = {str(v) for v in p}
                return [row for uid, row in self.uoms.items()
                        if str(uid) in wanted]
            row = self.uoms.get(_key(p[0]))
            return [row] if row else []
        if 'FROM uom_groups' in sql:
            row = self.groups.get(_key(p[0]))
            return [row] if row else []
        if 'FROM item_uom_conversions' in sql:
            factor = self.item_convs.get((_key(p[0]), _key(p[1])))
            return [{'factor': factor}] if factor is not None else []
        if 'FROM uom_conversions' in sql:
            factor = self.group_convs.get((_key(p[0]), _key(p[1])))
            return [{'factor': factor}] if factor is not None else []
        if 'FROM sales_orders WHERE id' in sql:
            row = self.orders.get(_key(p[0]))
            return [row] if row else []
        if 'FROM sales_order_lines WHERE parent_line_id' in sql:
            hit = any(str(v.get('parent_line_id')) == str(p[0])
                      for v in self.lines.values())
            return [{'ok': 1}] if hit else []
        if 'FROM sales_order_lines WHERE id' in sql:
            row = self.lines.get(_key(p[0]))
            return [row] if row else []
        raise AssertionError('unexpected sql: %s' % sql)


def _seed():
    """订单 10（draft）+ 行类型 + 4 个物料。

    item 1 基本单位 KG、销售单位 BOX，物料级可换算 1 BOX = 10 KG；
    item 2 只有基本单位 KG；
    item 3 服务物料，带销售单位与服务默认字段；
    item 4 基本单位 KG、销售单位 L（跨组不可换算）。
    """
    return _UomFakeDS(
        groups={
            1: {'id': 1, 'name': '数量', 'base_uom_id': 10, 'status': 'active'},
            2: {'id': 2, 'name': '体积', 'base_uom_id': 30, 'status': 'active'},
        },
        uoms={
            10: {'id': 10, 'name': 'KG', 'status': 'active', 'uom_group_id': 1},
            20: {'id': 20, 'name': 'BOX', 'status': 'active', 'uom_group_id': 1},
            30: {'id': 30, 'name': 'L', 'status': 'active', 'uom_group_id': 2},
        },
        group_convs={(1, 20): 10},
        item_convs={(1, 20): 10},
        items={
            1: {'id': 1, 'item_type': 'goods', 'status': 'active',
                'base_uom': 10, 'sales_uom': 20},
            2: {'id': 2, 'item_type': 'goods', 'status': 'active',
                'base_uom': 10, 'sales_uom': None},
            3: {'id': 3, 'item_type': 'service', 'status': 'active',
                'base_uom': 10, 'sales_uom': 20,
                'billing_method_default': 'fixed_price',
                'required_resource_type': 'engineer',
                'standard_duration': 8, 'duration_type': 'hour'},
            4: {'id': 4, 'item_type': 'goods', 'status': 'active',
                'base_uom': 10, 'sales_uom': 30},
        },
        types={
            1: {'id': 1, 'code': 'TA', 'scope_bo': 'sales_order',
                'level': 'header', 'document_category': 'standard'},
            101: {'id': 101, 'code': 'STD', 'scope_bo': 'sales_order',
                  'level': 'line', 'document_category': None},
            102: {'id': 102, 'code': 'SVC', 'scope_bo': 'sales_order',
                  'level': 'line', 'document_category': None},
        },
        orders={
            10: {'id': 10, 'order_no': 'SO-202610-000001', 'document_type_id': 1,
                 'order_date': '2026-10-26', 'status': 'draft',
                 'sales_org_id': 318, 'org_id': 318, 'currency_id': 8,
                 'exchange_rate': 1},
        },
    )


BASE_LINE = {'order_id': 10, 'line_no': '1', 'line_type_id': 101,
             'item_id': 1, 'qty': 1}


def _ctx(ds, action, params, old_data=None):
    return SimpleNamespace(
        meta_object=SimpleNamespace(id='sales_order_line'),
        action=action,
        object_id=params.get('id'),
        params=params,
        old_data=old_data or {},
        extra={},
        data_source=ds,
    )


# ─────────────────────────────────────────────────────────────────────────────
# T-A-1 / T-A-2 / T-A-3 —— 行默认单位（service_line_defaults）
# ─────────────────────────────────────────────────────────────────────────────

class TestLineUomDefaults:

    def test_t_a_1_defaults_to_sales_uom(self):
        defaults = SalesOrderGuardService(_seed()).service_line_defaults(
            {'item_id': 1})
        assert defaults == {'uom_id': 20}

    def test_t_a_2_defaults_to_base_uom(self):
        defaults = SalesOrderGuardService(_seed()).service_line_defaults(
            {'item_id': 2})
        assert defaults == {'uom_id': 10}

    def test_t_a_3_explicit_uom_not_overridden(self):
        defaults = SalesOrderGuardService(_seed()).service_line_defaults(
            {'item_id': 1, 'uom_id': 10})
        assert defaults == {}


# ─────────────────────────────────────────────────────────────────────────────
# T-A-1 / T-A-3 —— 拦截器创建路径（默认值并入写入参数）
# ─────────────────────────────────────────────────────────────────────────────

class TestLineInterceptorDefaults:

    def test_t_a_1_create_fills_sales_uom(self):
        ctx = _ctx(_seed(), 'crud_create', dict(BASE_LINE))
        SalesOrderGuardInterceptor().before_action(ctx)
        assert ctx.params['uom_id'] == 20

    def test_t_a_3_create_keeps_explicit_uom(self):
        ctx = _ctx(_seed(), 'crud_create', {**BASE_LINE, 'uom_id': 10})
        SalesOrderGuardInterceptor().before_action(ctx)
        assert ctx.params['uom_id'] == 10


# ─────────────────────────────────────────────────────────────────────────────
# T-A-4 / T-A-5 / R-SU-5 —— 行单位兼容校验
# ─────────────────────────────────────────────────────────────────────────────

class TestLineUomValidation:

    def test_t_a_4_rejects_inconvertible_line_uom(self):
        data = {**BASE_LINE, 'item_id': 4, 'uom_id': 30}
        with pytest.raises(SalesOrderGuardError) as e:
            SalesOrderGuardService(_seed()).validate_line_write(
                data, is_create=True)
        assert e.value.rule == 'item_uom_incompatible'
        assert e.value.field_name == 'uom_id'

    def test_t_a_5_insufficient_conversion_data_allows(self):
        """行单位不在 uoms 表中 → is_compatible = None → 放行。"""
        data = {**BASE_LINE, 'item_id': 4, 'uom_id': 99}
        assert SalesOrderGuardService(_seed()).validate_line_write(
            data, is_create=True) is None

    def test_r_su_5_description_only_update_skips_uom_check(self):
        """存量行单位本就不可换算，仅改描述不应被打回（R-SU-5）。"""
        old = {'id': 100, 'order_id': 10, 'line_no': '1',
               'line_type_id': 101, 'item_id': 4, 'qty': 1,
               'uom_id': 30, 'description': '旧描述'}
        ctx = _ctx(_seed(), 'crud_update', {'id': 100, 'description': '新描述'},
                   old_data=old)
        SalesOrderGuardInterceptor().before_action(ctx)
        assert 'uom_id' not in ctx.params


# ─────────────────────────────────────────────────────────────────────────────
# T-A-9 —— 服务物料仍补服务字段
# ─────────────────────────────────────────────────────────────────────────────

class TestServiceItemDefaults:

    def test_t_a_9_service_item_still_fills_service_fields(self):
        defaults = SalesOrderGuardService(_seed()).service_line_defaults(
            {'item_id': 3})
        assert defaults == {
            'uom_id': 20,
            'billing_method': 'fixed_price',
            'required_resource_type': 'engineer',
            'service_duration': 8,
            'duration_type': 'hour',
        }


# ============================================================================
# 行项目任务守卫（G15 P2-1 R1-R5）
# 来源 test_sales_order_line_project_task.py
#   依据: docs/specs/spec-project-g15-eto-solution-2026-11-04.md §4.1
#         docs/specs/spec-project-g15-eto-P2-tasks.md 阶段 A
# ============================================================================

class _PTFakeDS:
    """只覆盖行项目任务判定用到的查询。"""

    def __init__(self, orders=None, tasks=None, items=None, tables=None):
        self.orders = orders or {}
        self.tasks = tasks or {}
        self.items = items or {}
        #: 存在的表；缺省含 project_tasks / items / sales_orders
        self.tables = tables if tables is not None else {
            'project_tasks', 'items', 'sales_orders'}

    def query(self, sql, params=None):
        p = list(params or [])
        if "FROM sqlite_master WHERE type='table'" in sql:
            return [{'name': p[0]}] if p[0] in self.tables else []
        if 'FROM project_tasks WHERE id' in sql:
            row = self.tasks.get(p[0])
            return [row] if row else []
        if 'SELECT so_segment_enabled FROM items WHERE id' in sql:
            row = self.items.get(p[0])
            return [{'so_segment_enabled': row.get('so_segment_enabled', 0)}] \
                if row else []
        if 'FROM items WHERE id' in sql:
            row = self.items.get(p[0])
            return [row] if row else []
        if 'FROM sales_orders WHERE id' in sql:
            row = self.orders.get(p[0])
            return [row] if row else []
        raise AssertionError('unexpected sql: %s' % sql)

    def execute(self, sql, params=None):
        raise AssertionError('unexpected write: %s' % sql)


PT_ORDERS = {
    20: {'id': 20, 'order_no': 'SO-1', 'document_type_id': None,
         'status': 'draft', 'project_id': 9001},
    # 抬头未归集项目：行挂任务时无法归一化
    21: {'id': 21, 'order_no': 'SO-2', 'document_type_id': None,
         'status': 'draft', 'project_id': None},
}

PT_TASKS = {
    5001: {'id': 5001, 'project_id': 9001, 'task_type': 'activity',
           'status': 'planned'},
    5002: {'id': 5002, 'project_id': 9002, 'task_type': 'activity',
           'status': 'planned'},
    5003: {'id': 5003, 'project_id': 9001, 'task_type': 'activity',
           'status': 'done'},
    5004: {'id': 5004, 'project_id': 9001, 'task_type': 'phase',
           'status': 'planned'},
    5005: {'id': 5005, 'project_id': 9001, 'task_type': 'activity',
           'status': 'in_progress'},
}

PT_ITEMS = {
    7: {'id': 7, 'item_type': 'goods', 'status': 'active', 'base_uom': 1,
        'so_segment_enabled': 0},
    8: {'id': 8, 'item_type': 'goods', 'status': 'active', 'base_uom': 1,
        'so_segment_enabled': 1},
}


def _pt_ds(**kwargs):
    return _PTFakeDS(orders=PT_ORDERS, tasks=PT_TASKS, items=PT_ITEMS, **kwargs)


def _pt_line(**overrides):
    data = {'order_id': 20, 'qty': 1, 'uom_id': 1, 'description': '行描述'}
    data.update(overrides)
    return data


def _pt_validate(data, ds=None, old_data=None):
    return SalesOrderGuardService(ds or _pt_ds()).validate_line_write(
        data, old_data=old_data, is_create=True)


class TestProjectTaskLink:

    def test_task_with_line_project_ok(self):
        assert _pt_validate(_pt_line(project_id=9001, project_task_id=5001)) is None

    def test_task_normalized_from_header_project_ok(self):
        # 行项目为空 → 取抬头项目归一化后判定
        assert _pt_validate(_pt_line(project_task_id=5001)) is None

    def test_in_progress_task_ok(self):
        assert _pt_validate(_pt_line(project_task_id=5005)) is None

    def test_task_without_any_project_rejected(self):
        with pytest.raises(SalesOrderGuardError) as e:
            _pt_validate({'order_id': 21, 'qty': 1, 'uom_id': 1,
                          'description': '行描述', 'project_task_id': 5001})
        assert e.value.rule == SO_LINE_TASK_PROJECT_REQUIRED
        assert e.value.field_name == 'project_task_id'

    def test_task_of_other_project_rejected(self):
        with pytest.raises(SalesOrderGuardError) as e:
            _pt_validate(_pt_line(project_id=9001, project_task_id=5002))
        assert e.value.rule == 'PROJECT_TASK_PROJECT_MISMATCH'
        assert e.value.field_name == 'project_task_id'

    def test_task_missing_rejected(self):
        with pytest.raises(SalesOrderGuardError) as e:
            _pt_validate(_pt_line(project_id=9001, project_task_id=9999))
        assert e.value.rule == 'PROJECT_TASK_PROJECT_MISMATCH'

    def test_done_task_rejected(self):
        with pytest.raises(SalesOrderGuardError) as e:
            _pt_validate(_pt_line(project_id=9001, project_task_id=5003))
        assert e.value.rule == 'PROJECT_TASK_NOT_EXECUTABLE'

    def test_phase_task_rejected(self):
        with pytest.raises(SalesOrderGuardError) as e:
            _pt_validate(_pt_line(project_id=9001, project_task_id=5004))
        assert e.value.rule == 'PROJECT_TASK_NOT_EXECUTABLE'

    def test_line_and_header_project_mismatch_rejected(self):
        with pytest.raises(SalesOrderGuardError) as e:
            _pt_validate(_pt_line(project_id=9002))
        assert e.value.rule == SO_LINE_PROJECT_MISMATCH
        assert e.value.field_name == 'project_id'

    def test_segment_item_with_task_rejected(self):
        with pytest.raises(SalesOrderGuardError) as e:
            _pt_validate(_pt_line(item_id=8, project_id=9001, project_task_id=5001))
        assert e.value.rule == SO_LINE_SEGMENT_TASK_CONFLICT
        assert e.value.field_name == 'project_task_id'

    def test_segment_item_without_task_ok(self):
        # R5 只拒绝「SO 段 + 任务」组合，单独各行不受影响
        assert _pt_validate(_pt_line(item_id=8, project_id=9001)) is None

    def test_mts_line_without_task_unaffected(self):
        assert _pt_validate(_pt_line(item_id=7)) is None

    def test_task_table_missing_is_fail_open(self):
        assert _pt_validate(_pt_line(project_id=9001, project_task_id=5001),
                            ds=_pt_ds(tables={'items', 'sales_orders'})) is None

    def test_update_retarget_to_terminal_task_rejected(self):
        old = {'id': 1, 'order_id': 20, 'project_id': 9001,
               'project_task_id': 5001}
        data = dict(old, project_task_id=5003, qty=1, uom_id=1,
                    description='行描述')
        with pytest.raises(SalesOrderGuardError) as e:
            SalesOrderGuardService(_pt_ds()).validate_line_write(
                data, old_data=old, is_create=False)
        assert e.value.rule == 'PROJECT_TASK_NOT_EXECUTABLE'


# ============================================================================
# 行状态机声明（Spec §10 TBD-4 / §0 C3 / §4.8 INV）
# 来源 test_sales_order_line_state_transition.py
#   验收要点:
#     · 恰好 3 条 state_transition，全部作用于 status 字段
#     · 合法单向边只有 open→closed / open→cancelled / closed→cancelled
#     · cancelled 是终态，无出边；不声明 closed→open（重开）
#     · 不得对 fulfillment_status（派生字段）声明任何状态机
#     · 行状态机不复制抬头状态机（不含 draft / submitted / confirmed）
#     · YAML 能被真实解析器 parse_rule 解析为 MetaStateTransition
# ============================================================================

SCHEMA_PATH = Path(__file__).resolve().parents[2] / "schemas" / "sales_order_line.yaml"

# 设计口径：3 条合法单向边
EXPECTED_EDGES = {
    ("open", "closed"),
    ("open", "cancelled"),
    ("closed", "cancelled"),
}

LINE_STATES = {"open", "closed", "cancelled"}


@pytest.fixture(scope="module")
def schema() -> dict:
    with SCHEMA_PATH.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f)


@pytest.fixture(scope="module")
def state_rules(schema) -> list:
    return [r for r in (schema.get("rules") or []) if r.get("type") == "state_transition"]


# ---------------- 声明结构 ----------------

def test_rules_section_exists(schema):
    """订单行 YAML 必须声明 rules 段（C3 零校验层已补齐）"""
    assert schema.get("rules"), "sales_order_line.yaml 缺少 rules 段"


def test_exactly_three_state_transitions(state_rules):
    assert len(state_rules) == 3, f"期望 3 条 state_transition，实际 {len(state_rules)}"


def test_all_state_transitions_target_status_field(state_rules):
    for r in state_rules:
        assert r.get("state_field") == "status", f"{r['id']} 的 state_field 必须是 status"


def test_rule_ids_unique(state_rules):
    ids = [r["id"] for r in state_rules]
    assert len(ids) == len(set(ids)), f"规则 id 重复: {ids}"


def test_each_rule_has_triggers_and_ui_hints(state_rules):
    for r in state_rules:
        assert r.get("triggers") == ["before_update"], f"{r['id']} 必须以 before_update 触发"
        hints = r.get("ui_hints") or {}
        assert hints.get("label"), f"{r['id']} 缺少 ui_hints.label"
        assert hints.get("icon"), f"{r['id']} 缺少 ui_hints.icon"
        assert hints.get("confirm_message"), f"{r['id']} 缺少 ui_hints.confirm_message"


# ---------------- 转移边 ----------------

def test_transition_edges_match_design(state_rules):
    edges = {(f, r["to_state"]) for r in state_rules for f in r.get("from_states", [])}
    assert edges == EXPECTED_EDGES, f"转移边不符设计，实际 {sorted(edges)}"


def test_cancelled_is_terminal(state_rules):
    """cancelled 为终态：不得作为任何规则 from_states"""
    for r in state_rules:
        assert "cancelled" not in r.get("from_states", []), f"{r['id']} 从 cancelled 出发，违反终态约束"


def test_no_reopen_edge(state_rules):
    """closed → open（重开）本轮不声明"""
    for r in state_rules:
        if r["to_state"] == "open":
            pytest.fail(f"{r['id']} 声明了回到 open 的边，本轮不支持重开")


def test_states_belong_to_status_enum(schema, state_rules):
    """from_states / to_state 必须是 status 字段声明的枚举值"""
    status_field = next(f for f in schema["fields"] if f["id"] == "status")
    enum_values = {e["value"] for e in status_field["enum_values"]}

    assert enum_values == LINE_STATES
    for r in state_rules:
        assert r["to_state"] in enum_values, f"{r['id']} 的 to_state 不在枚举内"
        for f in r.get("from_states", []):
            assert f in enum_values, f"{r['id']} 的 from_states 含非法值 {f}"


# ---------------- 与抬头状态机隔离 ----------------

def test_line_machine_does_not_copy_header_machine(state_rules):
    """行状态极简，不复制抬头的 draft/submitted/confirmed"""
    header_only = {"draft", "submitted", "confirmed"}
    for r in state_rules:
        touched = set(r.get("from_states", [])) | {r["to_state"]}
        assert not (touched & header_only), f"{r['id']} 引入了抬头状态 {touched & header_only}"


def test_fulfillment_status_never_declared(schema, state_rules):
    """§4.8 INV：派生字段禁止纳入状态机（否则人工转移与事实回写互相覆盖）"""
    for r in state_rules:
        assert r.get("state_field") != "fulfillment_status"
        touched = set(r.get("from_states", [])) | {r["to_state"]}
        assert "fulfillment_status" not in touched
    # 全文兜底：任何 rules 条目都不得以 fulfillment_* 为状态字段
    for r in schema.get("rules") or []:
        assert not str(r.get("state_field", "")).startswith("fulfillment_")


# ---------------- 真实解析器 ----------------

def test_parse_rule_produces_meta_state_transition(state_rules):
    parsed = [parse_rule(r) for r in state_rules]

    for obj, raw in zip(parsed, state_rules):
        assert isinstance(obj, MetaStateTransition), f"{raw['id']} 未解析为 MetaStateTransition"
        assert obj.id == raw["id"]
        assert obj.state_field == "status"
        assert obj.to_state == raw["to_state"]
        assert obj.from_states == raw["from_states"]
        assert RuleTrigger.BEFORE_UPDATE in obj.triggers
        assert obj.enabled is True
        assert obj.ui_hints is not None and obj.ui_hints.label

    assert all(isinstance(obj.rule_type, RuleType) for obj in parsed)
    assert {obj.rule_type for obj in parsed} == {RuleType.STATE_TRANSITION}
