# -*- coding: utf-8 -*-
"""商品主数据不变量守卫（spec §5.2 I-01 / I-02 / I-10 / I-30）

覆盖:
  - I-01 称重商品：基本单位小数位 ≥ 1、禁序列号、结构角色必须 none；
  - I-02 临期 / 最小剩余保质期：前提需保质期天数（或批次管理）且阈值小于保质期；
  - I-30 同款式：item_group_id / base_uom 必须一致；
  - I-10 非基本单位销售单位：换算行必须 is_sales_uom=true；
  - 查询失败 fail-open；拦截器 create / update 接线。

测试数据全部由假数据源注入，不连接真实库、不启动后端。
"""

from types import SimpleNamespace

import pytest
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))
pytestmark = pytest.mark.unit

from meta.core.exceptions import ValidationFailedError
from meta.services.uom_conversion_guard_interceptor import (
    UomConversionGuardInterceptor,
)
from meta.services.uom_conversion_guard_service import (
    UomConversionGuardError,
    UomConversionGuardService,
    _OPEN_DOC_UOM_REFS,
)

#: 未结单据表名（与守卫常量同源，避免测试与实现各写一份口径）
_OPEN_DOC_TABLES = tuple(table for table, _cond in _OPEN_DOC_UOM_REFS)


def _key(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return value


class _FakeDS:
    """按 SQL 特征片段分流的假数据源（仅覆盖本组守卫用到的查询）。"""

    def __init__(self, items=None, uoms=None, conversions=None, peers=None,
                 tx=None, open_docs=None, fail=False):
        self.items = items or {}
        self.uoms = uoms or {}
        self.conversions = conversions or {}   # (item_id, uom_id) -> row
        self.peers = peers or {}               # style_code -> [row, ...]
        self.tx = tx or {}                     # (item_id, uom_id) -> 过账事务数
        self.open_docs = open_docs or {}       # (table, item_id, uom_id) -> 未结行数
        self.fail = fail

    def query(self, sql, params=None):
        if self.fail:
            raise RuntimeError('db down')
        p = list(params or [])
        if 'FROM items' in sql:
            if 'style_code = ?' in sql:
                rows = list(self.peers.get(p[0], []))
                if len(p) >= 3:
                    rows = [r for r in rows if str(r.get('id')) != str(p[2])]
                return rows
            row = self.items.get(_key(p[0]))
            return [row] if row else []
        if 'FROM uoms' in sql:
            row = self.uoms.get(_key(p[0]))
            return [row] if row else []
        if 'FROM item_uom_conversions' in sql:
            row = self.conversions.get((_key(p[0]), _key(p[1])))
            return [row] if row else []
        if 'FROM inventory_transactions' in sql:
            # I-13：只服务 (item_id, uom_id) 计数
            return [{'cnt': self.tx.get((_key(p[0]), _key(p[1])), 0)}]
        for table in _OPEN_DOC_TABLES:
            if f'FROM {table}' in sql:
                cnt = self.open_docs.get((table, _key(p[0]), _key(p[1])), 0)
                return [{'cnt': cnt}]
        return []


def _svc(**kwargs):
    return UomConversionGuardService(_FakeDS(**kwargs))


def _guard(**kwargs):
    service = _svc(**kwargs)
    return service, lambda changes, item_id=None, old=None: \
        service.validate_item_master_fields(item_id, changes, old_data=old)


# ─────────────────────────────────────────────────────────────────────────────
# I-01：称重商品
# ─────────────────────────────────────────────────────────────────────────────

class TestWeightedItem:

    def test_integer_uom_rejected(self):
        _, validate = _guard(uoms={10: {'id': 10, 'decimal_places': 0}})
        with pytest.raises(UomConversionGuardError) as err:
            validate({'is_weighted': True, 'base_uom': 10})
        assert err.value.rule == 'weighted_uom_precision'
        assert err.value.field_name == '基本单位'

    def test_decimal_uom_passes(self):
        _, validate = _guard(uoms={10: {'id': 10, 'decimal_places': 3}})
        assert validate({'is_weighted': True, 'base_uom': 10}) is None

    def test_serial_tracking_rejected(self):
        _, validate = _guard()
        with pytest.raises(UomConversionGuardError) as err:
            validate({'is_weighted': True, 'serial_tracked': True})
        assert err.value.rule == 'weighted_serial_tracking'

    def test_model_role_rejected(self):
        _, validate = _guard()
        with pytest.raises(UomConversionGuardError) as err:
            validate({'is_weighted': True, 'structure_role': 'model'})
        assert err.value.rule == 'weighted_structure_role'

    def test_none_role_passes(self):
        _, validate = _guard()
        assert validate({'is_weighted': True, 'structure_role': 'none'}) is None

    def test_non_weighted_skips_checks(self):
        _, validate = _guard(uoms={10: {'id': 10, 'decimal_places': 0}})
        assert validate({'is_weighted': False, 'base_uom': 10}) is None

    def test_uom_missing_fails_open(self):
        _, validate = _guard()
        assert validate({'is_weighted': True, 'base_uom': 99}) is None


# ─────────────────────────────────────────────────────────────────────────────
# I-02：临期 / 最小剩余保质期
# ─────────────────────────────────────────────────────────────────────────────

class TestExpiryThresholds:

    def test_near_expiry_requires_shelf_life(self):
        _, validate = _guard()
        with pytest.raises(UomConversionGuardError) as err:
            validate({'near_expiry_days': 7})
        assert err.value.rule == 'near_expiry_requires_shelf_life'

    def test_near_expiry_must_be_less_than_shelf_life(self):
        _, validate = _guard()
        with pytest.raises(UomConversionGuardError) as err:
            validate({'near_expiry_days': 30, 'shelf_life_days': 30})
        assert err.value.rule == 'near_expiry_exceeds_shelf_life'

    def test_near_expiry_with_batch_tracking_passes(self):
        _, validate = _guard()
        assert validate({'near_expiry_days': 7, 'batch_tracked': True}) is None

    def test_min_remaining_requires_shelf_life(self):
        _, validate = _guard()
        with pytest.raises(UomConversionGuardError) as err:
            validate({'min_remaining_shelf_life_days': 3})
        assert err.value.rule == 'min_remaining_requires_shelf_life'

    def test_min_remaining_cannot_exceed_shelf_life(self):
        _, validate = _guard()
        with pytest.raises(UomConversionGuardError) as err:
            validate({'min_remaining_shelf_life_days': 31,
                      'shelf_life_days': 30})
        assert err.value.rule == 'min_remaining_exceeds_shelf_life'

    def test_valid_thresholds_pass(self):
        _, validate = _guard()
        assert validate({'near_expiry_days': 7,
                         'min_remaining_shelf_life_days': 3,
                         'shelf_life_days': 30}) is None


# ─────────────────────────────────────────────────────────────────────────────
# I-30：同款式一致性
# ─────────────────────────────────────────────────────────────────────────────

class TestStyleConsistency:

    def test_group_mismatch_rejected(self):
        _, validate = _guard(peers={'TS-B': [
            {'id': 9, 'item_group_id': 2, 'base_uom': 10}]})
        with pytest.raises(UomConversionGuardError) as err:
            validate({'style_code': 'TS-B', 'item_group_id': 1,
                      'base_uom': 10})
        assert err.value.rule == 'style_group_mismatch'
        assert err.value.field_name == '商品分类'

    def test_base_uom_mismatch_rejected(self):
        _, validate = _guard(peers={'TS-B': [
            {'id': 9, 'item_group_id': 1, 'base_uom': 10}]})
        with pytest.raises(UomConversionGuardError) as err:
            validate({'style_code': 'TS-B', 'item_group_id': 1,
                      'base_uom': 11})
        assert err.value.rule == 'style_base_uom_mismatch'

    def test_consistent_peer_passes(self):
        _, validate = _guard(peers={'TS-B': [
            {'id': 9, 'item_group_id': 1, 'base_uom': 10}]})
        assert validate({'style_code': 'TS-B', 'item_group_id': 1,
                         'base_uom': 10}) is None

    def test_self_is_excluded(self):
        service, _ = _guard(peers={'TS-B': [
            {'id': 1, 'item_group_id': 2, 'base_uom': 11}]})
        assert service.validate_item_master_fields(
            1, {'style_code': 'TS-B'}, old_data={'item_group_id': 1,
                                                 'base_uom': 10}) is None

    def test_blank_style_code_skips(self):
        _, validate = _guard(peers={'TS-B': [
            {'id': 9, 'item_group_id': 2, 'base_uom': 11}]})
        assert validate({'style_code': '  '}) is None


# ─────────────────────────────────────────────────────────────────────────────
# I-10：销售单位必须标记 is_sales_uom
# ─────────────────────────────────────────────────────────────────────────────

class TestSalesUomDeclared:

    def test_unflagged_conversion_rejected(self):
        _, validate = _guard(
            items={1: {'id': 1, 'base_uom': 10}},
            conversions={(1, 20): {'id': 5, 'is_sales_uom': False}})
        with pytest.raises(UomConversionGuardError) as err:
            validate({'sales_uom': 20}, item_id=1)
        assert err.value.rule == 'sales_uom_flag_required'
        assert err.value.field_name == '销售单位'

    def test_flagged_conversion_passes(self):
        _, validate = _guard(
            items={1: {'id': 1, 'base_uom': 10}},
            conversions={(1, 20): {'id': 5, 'is_sales_uom': True}})
        assert validate({'sales_uom': 20}, item_id=1) is None

    def test_sales_uom_equals_base_skips(self):
        _, validate = _guard(items={1: {'id': 1, 'base_uom': 10}})
        assert validate({'sales_uom': 10}, item_id=1) is None

    def test_missing_conversion_row_fails_open(self):
        _, validate = _guard(items={1: {'id': 1, 'base_uom': 10}})
        assert validate({'sales_uom': 20}, item_id=1) is None


# ─────────────────────────────────────────────────────────────────────────────
# fail-open + 拦截器接线
# ─────────────────────────────────────────────────────────────────────────────

def test_query_failure_is_fail_open():
    _, validate = _guard(fail=True)
    assert validate({'style_code': 'TS-B', 'is_weighted': True,
                     'base_uom': 10}) is None


def _ctx(ds, action, params, object_id='item', old_data=None):
    return SimpleNamespace(
        meta_object=SimpleNamespace(id=object_id),
        action=action,
        object_id=params.get('id'),
        params=params,
        old_data={} if old_data is None else old_data,
        extra={},
        data_source=ds,
    )


class TestInterceptorWiring:

    def test_create_weighted_with_serial_tracking_rejected(self):
        ctx = _ctx(_FakeDS(), 'crud_create',
                   {'is_weighted': True, 'serial_tracked': True})
        with pytest.raises(ValidationFailedError) as err:
            UomConversionGuardInterceptor().before_action(ctx)
        assert err.value.details[0]['rule'] == 'weighted_serial_tracking'

    def test_update_style_group_mismatch_rejected(self):
        ds = _FakeDS(
            items={1: {'id': 1, 'base_uom': 10, 'item_group_id': 1,
                       'style_code': 'TS-B', 'status': 'active'}},
            peers={'TS-B': [{'id': 9, 'item_group_id': 2, 'base_uom': 10}]})
        ctx = _ctx(ds, 'crud_update', {'id': 1, 'style_code': 'TS-B'})
        with pytest.raises(ValidationFailedError) as err:
            UomConversionGuardInterceptor().before_action(ctx)
        assert err.value.details[0]['rule'] == 'style_group_mismatch'

    def test_update_without_master_changes_passes(self):
        ds = _FakeDS(items={1: {'id': 1, 'base_uom': 10, 'status': 'active'}})
        ctx = _ctx(ds, 'crud_update', {'id': 1, 'name': '新名称'})
        assert UomConversionGuardInterceptor().before_action(ctx) is None


# ─────────────────────────────────────────────────────────────────────────────
# I-13 / Q7：换算行删除守卫
# ─────────────────────────────────────────────────────────────────────────────

class TestConversionDeleteGuard:
    """删除一条物料级换算行：被库存台账 / 销售单位 / 未结单据引用时拒绝。"""

    ROW = {'id': 7, 'item_id': 1, 'uom_id': 20, 'level_no': 1, 'factor': 12}

    def test_stock_transaction_blocks_delete(self):
        service = _svc(tx={(1, 20): 3})
        with pytest.raises(UomConversionGuardError) as err:
            service.validate_item_conversion_delete(self.ROW)
        assert err.value.rule == 'conversion_in_use_by_stock'
        assert err.value.field_name == '换算单位'

    def test_sales_uom_target_blocks_delete(self):
        service = _svc(items={1: {'id': 1, 'sales_uom': 20, 'base_uom': 10}})
        with pytest.raises(UomConversionGuardError) as err:
            service.validate_item_conversion_delete(self.ROW)
        assert err.value.rule == 'conversion_is_sales_uom'

    def test_open_document_line_blocks_delete(self):
        service = _svc(open_docs={('inventory_issue_line', 1, 20): 2})
        with pytest.raises(UomConversionGuardError) as err:
            service.validate_item_conversion_delete(self.ROW)
        assert err.value.rule == 'conversion_in_use_by_open_doc'

    def test_purchase_and_sales_open_lines_both_counted(self):
        service = _svc(open_docs={('purchase_order_line', 1, 20): 1,
                                  ('sales_order_line', 1, 20): 1})
        with pytest.raises(UomConversionGuardError) as err:
            service.validate_item_conversion_delete(self.ROW)
        assert '2 条未结单据行' in str(err.value)

    def test_unreferenced_row_can_be_deleted(self):
        service = _svc(
            items={1: {'id': 1, 'sales_uom': 10, 'base_uom': 10}},
            tx={(1, 21): 5})
        assert service.validate_item_conversion_delete(self.ROW) is None

    def test_missing_row_or_query_failure_fails_open(self):
        assert _svc().validate_item_conversion_delete(None) is None
        assert _svc().validate_item_conversion_delete({'id': 7}) is None
        assert _svc(fail=True).validate_item_conversion_delete(self.ROW) is None


class TestConversionDeleteInterceptorWiring:

    def test_should_execute_covers_delete_only_for_item_conversion(self):
        interceptor = UomConversionGuardInterceptor()
        conv = _ctx(_FakeDS(), 'crud_delete', {'id': 7},
                    object_id='item_uom_conversion')
        group = _ctx(_FakeDS(), 'crud_delete', {'id': 7},
                     object_id='uom_conversion')
        assert interceptor.should_execute(conv) is True
        assert interceptor.should_execute(group) is False

    def test_delete_with_stock_raises_validation_failed(self):
        ds = _FakeDS(tx={(1, 20): 1})
        ctx = _ctx(ds, 'crud_delete', {'id': 7},
                   object_id='item_uom_conversion',
                   old_data=dict(TestConversionDeleteGuard.ROW))
        with pytest.raises(ValidationFailedError) as err:
            UomConversionGuardInterceptor().before_action(ctx)
        assert err.value.details[0]['rule'] == 'conversion_in_use_by_stock'

    def test_delete_unreferenced_row_passes(self):
        ds = _FakeDS(items={1: {'id': 1, 'sales_uom': 10, 'base_uom': 10}})
        ctx = _ctx(ds, 'crud_delete', {'id': 7},
                   object_id='item_uom_conversion', old_data={'id': 7, 'item_id': 1,
                                                              'uom_id': 20})
        assert UomConversionGuardInterceptor().before_action(ctx) is None


# ─────────────────────────────────────────────────────────────────────────────
# T7 实证：items.barcode 是派生只读列 ⇒ BO 写路径直写不生效
# ─────────────────────────────────────────────────────────────────────────────

class TestBarcodeDerivedDirectWrite:
    """`items.barcode` 由 item_barcodes 派生（I-35）。

    `items.yaml` 声明 `semantics.readonly_always: true`，平台在 BO 写路径
    `ActionExecutor._prepare_data` 里统一剥离（更新直接跳过、创建回填默认值），
    故调用方在 `/api/v1/bo/item` 传 barcode 不会落库。此处用真实 schema 加载
    字段，实证该声明与剥离行为一致，避免「派生列被直写覆盖」的回归。
    """

    @pytest.fixture(scope='class')
    def item_fields(self):
        from meta.core.yaml_loader import (get_yaml_schema_dir, registry,
                                           register_from_directory)
        register_from_directory(get_yaml_schema_dir())
        return registry.get('item').fields

    @pytest.fixture()
    def executor(self):
        import sqlite3

        from meta.core.action_executor import ActionExecutor
        from meta.tests.shared.mocks import MemDataSource
        conn = _p2_mem_conn()
        return ActionExecutor(MemDataSource(conn))

    def test_barcode_is_declared_readonly_always(self, item_fields):
        field = next(f for f in item_fields if f.id == 'barcode')
        assert field.semantics.readonly_always is True

    def test_update_drops_barcode_but_keeps_writable_fields(self, item_fields,
                                                            executor):
        data = executor._prepare_data(
            item_fields, {'barcode': '6900000000000', 'name': '改名后'},
            for_update=True)
        assert 'barcode' not in data
        assert data.get('name') == '改名后'

    def test_create_drops_barcode(self, item_fields, executor):
        data = executor._prepare_data(
            item_fields, {'code': 'SKU-NEW', 'name': '新商品',
                          'barcode': '6900000000000', 'base_uom': 10,
                          'item_type': 'goods'},
            for_create=True)
        assert 'barcode' not in data
        assert data.get('code') == 'SKU-NEW'

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
