# -*- coding: utf-8 -*-
"""物料采购单位（D11 / SS-09）：与 sales_uom 守卫对称 + 换算行删除保护。

覆盖 spec-scm-sales-master-data-2026-12-19 §3.4 矩阵：
  - 采购单位不可换算 → purchase_uom_incompatible
  - 改 base_uom 导致已有采购单位不可换算 → purchase_uom_incompatible_with_base
  - 采购单位空 / 等于基本单位 / 可换算 → 通过
  - 换算行删除保护：items.purchase_uom_id 引用 → conversion_is_purchase_uom；
    supplier_item_infos.purchase_uom_id 引用 → conversion_in_use_by_supplier_item_info
  - 拦截器接线：create / update 均覆盖
"""

from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.unit

from meta.core.exceptions import ValidationFailedError
from meta.services.uom_conversion_guard_interceptor import (
    UomConversionGuardInterceptor,
)
from meta.services.uom_conversion_guard_service import (
    UomConversionGuardError,
    UomConversionGuardService,
)


def _key(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return value


class _FakeDS:
    """按 SQL 特征片段分流的假数据源（与 test_item_sales_uom 同构）。"""

    def __init__(self, items=None, uoms=None, groups=None,
                 item_convs=None, group_convs=None, supplier_refs=0):
        self.items = items or {}
        self.uoms = uoms or {}
        self.groups = groups or {}
        self.item_convs = item_convs or {}
        self.group_convs = group_convs or {}
        self.supplier_refs = supplier_refs

    def query(self, sql, params=None):
        p = list(params or [])
        if 'FROM supplier_item_infos' in sql:
            return [{'cnt': self.supplier_refs}]
        if 'COUNT(*)' in sql:
            return [{'cnt': self._count(sql, p)}]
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
        raise AssertionError('unexpected sql: %s' % sql)

    def _count(self, sql, p):
        if 'FROM inventory_transactions' in sql or 'FROM inventory_balances' in sql:
            return 0
        if 'FROM item_uom_conversions' in sql:
            idx = 0 if 'WHERE item_id' in sql else 1
            return sum(1 for key in self.item_convs if str(key[idx]) == str(p[0]))
        if 'FROM uom_conversions' in sql:
            idx = 0 if 'WHERE uom_group_id' in sql else 1
            return sum(1 for key in self.group_convs if str(key[idx]) == str(p[0]))
        if 'FROM uom_groups' in sql:
            return sum(1 for row in self.groups.values()
                       if str(row.get('base_uom_id')) == str(p[0]))
        return 0


def _units():
    return dict(
        groups={
            1: {'id': 1, 'name': '数量', 'base_uom_id': 10, 'status': 'active'},
            2: {'id': 2, 'name': '体积', 'base_uom_id': 30, 'status': 'active'},
        },
        uoms={
            10: {'id': 10, 'name': 'KG', 'status': 'active', 'uom_group_id': 1},
            11: {'id': 11, 'name': 'G', 'status': 'active', 'uom_group_id': 1},
            20: {'id': 20, 'name': 'BOX', 'status': 'active', 'uom_group_id': 1},
            30: {'id': 30, 'name': 'L', 'status': 'active', 'uom_group_id': 2},
        },
        group_convs={(1, 20): 10, (1, 11): 1000},
    )


def _ds(items=None, supplier_refs=0):
    return _FakeDS(items=items or {}, supplier_refs=supplier_refs, **_units())


class TestItemPurchaseUomWrite:

    def test_rejects_inconvertible_purchase_uom(self):
        ds = _ds({1: {'id': 1, 'status': 'active', 'base_uom': 10,
                      'purchase_uom_id': 30}})
        with pytest.raises(UomConversionGuardError) as e:
            UomConversionGuardService(ds).validate_item_purchase_uom(1, 30)
        assert e.value.rule == 'purchase_uom_incompatible'
        assert e.value.field_name == '采购单位'

    def test_rejects_inconvertible_purchase_uom_on_create(self):
        with pytest.raises(UomConversionGuardError) as e:
            UomConversionGuardService(_ds()).validate_item_purchase_uom(None, 30, 10)
        assert e.value.rule == 'purchase_uom_incompatible'

    def test_allows_blank_purchase_uom(self):
        assert UomConversionGuardService(_ds()).validate_item_purchase_uom(
            None, None, 10) is None

    def test_allows_purchase_uom_equal_to_base(self):
        ds = _ds({1: {'id': 1, 'status': 'active', 'base_uom': 10,
                      'purchase_uom_id': 10}})
        svc = UomConversionGuardService(ds)
        assert svc.validate_item_purchase_uom(None, 10, 10) is None
        assert svc.validate_item_purchase_uom(1, 10) is None

    def test_convertible_purchase_uom_passes(self):
        ds = _ds({1: {'id': 1, 'status': 'active', 'base_uom': 10,
                      'purchase_uom_id': 20}})
        assert UomConversionGuardService(ds).validate_item_purchase_uom(1, 20) is None

    def test_insufficient_conversion_data_allows(self):
        ds = _ds({1: {'id': 1, 'status': 'active', 'base_uom': 10,
                      'purchase_uom_id': 99}})
        assert UomConversionGuardService(ds).validate_item_purchase_uom(1, 99) is None


class TestItemBaseUomChangePurchase:

    def test_rejects_base_change_breaking_purchase_uom(self):
        ds = _ds({1: {'id': 1, 'status': 'active', 'base_uom': 10,
                      'sales_uom': None, 'purchase_uom_id': 20}})
        with pytest.raises(UomConversionGuardError) as e:
            UomConversionGuardService(ds).validate_item_update(1, 30)
        assert e.value.rule == 'purchase_uom_incompatible_with_base'
        assert e.value.field_name == '采购单位'

    def test_base_change_keeping_purchase_compatibility_passes(self):
        ds = _ds({1: {'id': 1, 'status': 'active', 'base_uom': 10,
                      'sales_uom': None, 'purchase_uom_id': 20}})
        assert UomConversionGuardService(ds).validate_item_update(1, 11) is None


class TestConversionDeleteProtection:

    def test_delete_blocked_by_item_purchase_uom(self):
        ds = _ds({1: {'id': 1, 'status': 'active', 'base_uom': 10,
                      'sales_uom': None, 'purchase_uom_id': 20}})
        with pytest.raises(UomConversionGuardError) as e:
            UomConversionGuardService(ds).validate_item_conversion_delete(
                {'item_id': 1, 'uom_id': 20})
        assert e.value.rule == 'conversion_is_purchase_uom'

    def test_delete_blocked_by_supplier_item_info(self):
        ds = _ds({1: {'id': 1, 'status': 'active', 'base_uom': 10,
                      'sales_uom': None, 'purchase_uom_id': None}},
                 supplier_refs=2)
        with pytest.raises(UomConversionGuardError) as e:
            UomConversionGuardService(ds).validate_item_conversion_delete(
                {'item_id': 1, 'uom_id': 20})
        assert e.value.rule == 'conversion_in_use_by_supplier_item_info'


class TestPurchaseUomInterceptorWiring:

    @staticmethod
    def _ctx(ds, action, params):
        return SimpleNamespace(
            meta_object=SimpleNamespace(id='item'),
            action=action,
            object_id=params.get('id'),
            params=params,
            old_data={},
            extra={},
            data_source=ds,
        )

    def test_create_with_incompatible_purchase_uom_raises(self):
        ctx = self._ctx(_ds(), 'crud_create',
                        {'base_uom': 10, 'purchase_uom_id': 30})
        with pytest.raises(ValidationFailedError) as e:
            UomConversionGuardInterceptor().before_action(ctx)
        assert e.value.details[0]['rule'] == 'purchase_uom_incompatible'

    def test_update_with_incompatible_purchase_uom_raises(self):
        ds = _ds({1: {'id': 1, 'status': 'active', 'base_uom': 10, 'sales_uom': None,
                      'purchase_uom_id': None}})
        ctx = self._ctx(ds, 'crud_update', {'id': 1, 'purchase_uom_id': 30})
        with pytest.raises(ValidationFailedError) as e:
            UomConversionGuardInterceptor().before_action(ctx)
        assert e.value.details[0]['rule'] == 'purchase_uom_incompatible'

    def test_create_without_purchase_uom_passes(self):
        params = {'base_uom': 10}
        ctx = self._ctx(_ds(), 'crud_create', params)
        assert UomConversionGuardInterceptor().before_action(ctx) is None


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


# --- P2 PG 兼容（批 52）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        # SQLite 后端保持基线行为（不预建种子、不切租户上下文）
        yield
        return
    # 会话级持久绑定：跨用例存活（用例级 cleanup_all 不回收），session 结束释放
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
