import pytest

pytestmark = pytest.mark.unit

# -*- coding: utf-8 -*-
"""单位换算守卫测试（V1 / V2 / V4 / V5 / V7 / V8）

依据: docs/superpowers/specs/2026-10-24-uom-conversion-model-design.md §6
"""

from types import SimpleNamespace

from meta.core.exceptions import ValidationFailedError
from meta.services.uom_conversion_guard_interceptor import (
    UomConversionGuardInterceptor,
)
from meta.core.metadata_driven_validator import MetadataDrivenValidator
from meta.core.models import FieldType, MetaField
from meta.services.uom_conversion_guard_service import (
    UomConversionGuardError,
    UomConversionGuardService,
)


# ─────────────────────────────────────────────────────────────────────────────
# 假数据源（只实现守卫用到的两条 SQL 形态）
# ─────────────────────────────────────────────────────────────────────────────

class _FakeDS:
    def __init__(self, items=None, uoms=None, conv_by_item=None, conv_by_uom=None,
                 groups=None, group_conv_by_uom=None, group_conv_by_group=None,
                 groups_by_base=None, tx_by_item=None, balance_by_item=None,
                 conv_rows=None):
        self.items = items or {}
        self.uoms = uoms or {}
        self.conv_by_item = conv_by_item or {}
        self.conv_by_uom = conv_by_uom or {}
        self.groups = groups or {}
        self.group_conv_by_uom = group_conv_by_uom or {}
        self.group_conv_by_group = group_conv_by_group or {}
        self.groups_by_base = groups_by_base or {}
        self.tx_by_item = tx_by_item or {}
        self.balance_by_item = balance_by_item or {}
        self.conv_rows = conv_rows or {}

    def query(self, sql, params):
        if 'FROM items' in sql:
            row = self.items.get(params[0])
            return [row] if row else []
        if 'FROM uoms' in sql:
            row = self.uoms.get(params[0])
            return [row] if row else []
        if 'FROM uom_groups' in sql and 'COUNT(*)' not in sql:
            row = self.groups.get(params[0])
            return [row] if row else []
        if 'FROM item_uom_conversions' in sql and 'COUNT(*)' not in sql:
            return list(self.conv_rows.get(params[0], []))
        if 'COUNT(*)' in sql:
            if 'FROM item_uom_conversions' in sql:
                table = self.conv_by_item if 'WHERE item_id' in sql else self.conv_by_uom
            elif 'FROM uom_conversions' in sql:
                table = self.group_conv_by_group if 'WHERE uom_group_id' in sql \
                    else self.group_conv_by_uom
            elif 'FROM uom_groups' in sql:
                table = self.groups_by_base
            elif 'FROM inventory_transactions' in sql:
                table = self.tx_by_item
            elif 'FROM inventory_balances' in sql:
                table = self.balance_by_item
            else:
                raise AssertionError(f'未预期的 SQL: {sql}')
            return [{'cnt': table.get(params[0], 0)}]
        raise AssertionError(f'未预期的 SQL: {sql}')


ITEM_ACTIVE = {'id': 1, 'base_uom': 10, 'status': 'active'}
UOM_ACTIVE = {'id': 20, 'name': '箱', 'status': 'active', 'uom_group_id': 1}
GROUP_ACTIVE = {'id': 1, 'name': '数量', 'base_uom_id': 10, 'status': 'active'}


def _ctx(object_id, action, params, old_data=None, ds=None):
    return SimpleNamespace(
        meta_object=SimpleNamespace(id=object_id),
        action=action,
        params=params,
        old_data=old_data or {},
        object_id=params.get('id'),
        data_source=ds or _FakeDS(),
    )


# ─────────────────────────────────────────────────────────────────────────────
# V1 —— 字段级数值范围 / 小数位
# ─────────────────────────────────────────────────────────────────────────────

class TestNumericRange:
    """V1：factor > 0 且最多 10 位小数（YAML constraints 驱动）。"""

    @staticmethod
    def _factor_field():
        return MetaField(
            id='factor', name='换算率', field_type=FieldType.FLOAT,
            db_column='factor', required=True,
            constraints=[{'type': 'numeric_range', 'gt': 0, 'decimal_places': 10}],
        )

    @pytest.mark.parametrize('value, expected_rule, plain_field', [
        (12.5, None, False),                          # 正整数通过
        (0.3333333333, None, False),                  # 恰好 10 位小数通过
        (0, 'numeric_range.gt', False),               # 0 拒绝
        (-1, 'numeric_range.gt', False),              # 负数拒绝
        (0.3333333333333, 'numeric_range.decimal_places', False),  # 超过 10 位小数
        (-5, None, True),                             # 无 constraints 不校验
    ], ids=['accept_positive', 'accept_ten_decimals', 'reject_zero',
            'reject_negative', 'reject_over_decimals', 'no_constraints'])
    def test_numeric_range(self, value, expected_rule, plain_field):
        field = (MetaField(id='x', name='X', field_type=FieldType.FLOAT, db_column='x')
                 if plain_field else self._factor_field())
        label = 'X' if plain_field else '换算率'
        errors = MetadataDrivenValidator(None)._check_numeric_range(field, value, label)
        if expected_rule is None:
            assert errors == []
        else:
            assert len(errors) == 1
            assert errors[0].rule == expected_rule


# ─────────────────────────────────────────────────────────────────────────────
# V2 / V4 / V5 —— 换算行写入
# ─────────────────────────────────────────────────────────────────────────────

class TestConversionWrite:
    def _service(self, **kwargs):
        return UomConversionGuardService(_FakeDS(**kwargs))

    @pytest.mark.parametrize('items, uoms, payload, expected_rule, message_text', [
        ({1: ITEM_ACTIVE}, {10: UOM_ACTIVE}, {'item_id': 1, 'uom_id': 10},
         'uom_equals_base', None),
        ({1: ITEM_ACTIVE}, {20: UOM_ACTIVE}, {'item_id': 1, 'uom_id': 20},
         None, None),
        ({1: ITEM_ACTIVE}, {20: {'id': 20, 'name': '箱', 'status': 'inactive'}},
         {'item_id': 1, 'uom_id': 20}, 'uom_inactive', '箱'),
        ({1: {'id': 1, 'base_uom': 10, 'status': 'draft'}}, {20: UOM_ACTIVE},
         {'item_id': 1, 'uom_id': 20}, 'item_not_issued', None),
        ({1: ITEM_ACTIVE}, {20: UOM_ACTIVE}, {'item_id': 1, 'uom_id': 20},
         None, None),
        ({}, {20: UOM_ACTIVE}, {'item_id': 999, 'uom_id': 20}, None, None),
    ], ids=['v2_uom_equals_base', 'v2_allows_other_uom', 'v4_inactive_uom',
            'v5_draft_item', 'v5_active_item', 'missing_item_fk_fallback'])
    def test_validate_conversion_write(self, items, uoms, payload,
                                       expected_rule, message_text):
        svc = self._service(items=items, uoms=uoms)
        if expected_rule is None:
            assert svc.validate_conversion_write(payload) is None
        else:
            with pytest.raises(UomConversionGuardError) as e:
                svc.validate_conversion_write(payload)
            assert e.value.rule == expected_rule
            if message_text:
                assert message_text in str(e.value)


# ─────────────────────────────────────────────────────────────────────────────
# V7 / V8 —— 物料改基本单位 / 单位停用
# ─────────────────────────────────────────────────────────────────────────────

class TestItemAndUomUpdate:
    def test_v7_rejects_base_uom_change_with_conversions(self):
        svc = UomConversionGuardService(
            _FakeDS(items={1: ITEM_ACTIVE}, conv_by_item={1: 2}))
        with pytest.raises(UomConversionGuardError) as e:
            svc.validate_item_update(1, 11)
        assert e.value.rule == 'base_uom_locked'
        assert '2' in str(e.value)

    def test_v7_allows_when_no_conversions(self):
        svc = UomConversionGuardService(_FakeDS(items={1: ITEM_ACTIVE}))
        assert svc.validate_item_update(1, 11) is None

    def test_v7_ignores_unchanged_base_uom(self):
        svc = UomConversionGuardService(
            _FakeDS(items={1: ITEM_ACTIVE}, conv_by_item={1: 2}))
        assert svc.validate_item_update(1, 10) is None

    def test_v8_rejects_deactivate_when_referenced(self):
        svc = UomConversionGuardService(
            _FakeDS(uoms={20: UOM_ACTIVE}, conv_by_uom={20: 3}))
        with pytest.raises(UomConversionGuardError) as e:
            svc.validate_uom_update(20, 'inactive')
        assert e.value.rule == 'uom_referenced'
        assert '3' in str(e.value)

    def test_v8_allows_deactivate_when_unreferenced(self):
        svc = UomConversionGuardService(_FakeDS(uoms={20: UOM_ACTIVE}))
        assert svc.validate_uom_update(20, 'inactive') is None

    def test_v8_ignores_non_deactivate_update(self):
        svc = UomConversionGuardService(
            _FakeDS(uoms={20: UOM_ACTIVE}, conv_by_uom={20: 3}))
        assert svc.validate_uom_update(20, 'active') is None


# ─────────────────────────────────────────────────────────────────────────────
# V9 / V10 —— 组内换算行写入
# ─────────────────────────────────────────────────────────────────────────────

class TestGroupConversionWrite:
    def _service(self, **kwargs):
        return UomConversionGuardService(_FakeDS(**kwargs))

    @pytest.mark.parametrize('groups, uoms, uom_id, expected_rule', [
        ({1: GROUP_ACTIVE}, {20: {**UOM_ACTIVE, 'uom_group_id': 2}}, 20,
         'uom_group_mismatch'),
        ({1: GROUP_ACTIVE}, {10: {**UOM_ACTIVE, 'id': 10}}, 10,
         'uom_equals_group_base'),
        ({1: {**GROUP_ACTIVE, 'base_uom_id': None}}, {20: UOM_ACTIVE}, 20,
         'group_base_uom_unset'),
        ({1: GROUP_ACTIVE}, {20: {**UOM_ACTIVE, 'status': 'inactive'}}, 20,
         'uom_inactive'),
        ({1: {**GROUP_ACTIVE, 'status': 'inactive'}}, {20: UOM_ACTIVE}, 20,
         'group_inactive'),
        ({1: GROUP_ACTIVE}, {20: UOM_ACTIVE}, 20, None),
        ({1: GROUP_ACTIVE}, {}, 999, None),
    ], ids=['v9_other_group', 'v10_group_base', 'v10_no_base',
            'inactive_uom', 'inactive_group', 'valid', 'missing_uom_fk_fallback'])
    def test_validate_group_conversion_write(self, groups, uoms, uom_id,
                                            expected_rule):
        svc = self._service(groups=groups, uoms=uoms)
        payload = {'uom_group_id': 1, 'uom_id': uom_id}
        if expected_rule is None:
            assert svc.validate_group_conversion_write(payload) is None
        else:
            with pytest.raises(UomConversionGuardError) as e:
                svc.validate_group_conversion_write(payload)
            assert e.value.rule == expected_rule


# ─────────────────────────────────────────────────────────────────────────────
# V11 / V12 —— 组改基本单位
# ─────────────────────────────────────────────────────────────────────────────

class TestGroupUpdate:
    def test_v11_rejects_base_change_with_conversions(self):
        svc = UomConversionGuardService(
            _FakeDS(groups={1: GROUP_ACTIVE}, group_conv_by_group={1: 4}))
        with pytest.raises(UomConversionGuardError) as e:
            svc.validate_group_update(1, 11)
        assert e.value.rule == 'base_uom_locked'
        assert '4' in str(e.value)

    def test_v11_rejects_clearing_base_with_conversions(self):
        svc = UomConversionGuardService(
            _FakeDS(groups={1: GROUP_ACTIVE}, group_conv_by_group={1: 1}))
        with pytest.raises(UomConversionGuardError) as e:
            svc.validate_group_update(1, None)
        assert e.value.rule == 'base_uom_locked'

    def test_v12_rejects_base_from_other_group(self):
        svc = UomConversionGuardService(
            _FakeDS(groups={1: GROUP_ACTIVE},
                    uoms={11: {**UOM_ACTIVE, 'id': 11, 'uom_group_id': 2}}))
        with pytest.raises(UomConversionGuardError) as e:
            svc.validate_group_update(1, 11)
        assert e.value.rule == 'base_uom_group_mismatch'

    def test_v12_rejects_inactive_base(self):
        svc = UomConversionGuardService(
            _FakeDS(groups={1: GROUP_ACTIVE},
                    uoms={11: {**UOM_ACTIVE, 'id': 11, 'status': 'inactive'}}))
        with pytest.raises(UomConversionGuardError) as e:
            svc.validate_group_update(1, 11)
        assert e.value.rule == 'base_uom_inactive'

    def test_allows_base_change_without_conversions(self):
        svc = UomConversionGuardService(
            _FakeDS(groups={1: GROUP_ACTIVE},
                    uoms={11: {**UOM_ACTIVE, 'id': 11}}))
        assert svc.validate_group_update(1, 11) is None

    def test_ignores_unchanged_base(self):
        svc = UomConversionGuardService(
            _FakeDS(groups={1: GROUP_ACTIVE}, group_conv_by_group={1: 2}))
        assert svc.validate_group_update(1, 10) is None


# ─────────────────────────────────────────────────────────────────────────────
# V13 / V14 —— 单位改组 / 停用
# ─────────────────────────────────────────────────────────────────────────────

class TestUomGroupChangeAndDeactivate:
    def test_v13_rejects_group_change_with_group_conversions(self):
        svc = UomConversionGuardService(
            _FakeDS(uoms={20: UOM_ACTIVE}, group_conv_by_uom={20: 2}))
        with pytest.raises(UomConversionGuardError) as e:
            svc.validate_uom_group_change(20, 2)
        assert e.value.rule == 'uom_group_locked'
        assert '2' in str(e.value)

    def test_v13_allows_group_change_without_conversions(self):
        svc = UomConversionGuardService(_FakeDS(uoms={20: UOM_ACTIVE}))
        assert svc.validate_uom_group_change(20, 2) is None

    def test_v13_ignores_unchanged_group(self):
        svc = UomConversionGuardService(
            _FakeDS(uoms={20: UOM_ACTIVE}, group_conv_by_uom={20: 2}))
        assert svc.validate_uom_group_change(20, 1) is None

    def test_v14_rejects_deactivate_when_referenced_by_group_conversion(self):
        svc = UomConversionGuardService(
            _FakeDS(uoms={20: UOM_ACTIVE}, group_conv_by_uom={20: 3}))
        with pytest.raises(UomConversionGuardError) as e:
            svc.validate_uom_update(20, 'inactive')
        assert e.value.rule == 'uom_referenced'
        assert '3' in str(e.value)

    def test_v14_rejects_deactivate_when_used_as_group_base(self):
        svc = UomConversionGuardService(
            _FakeDS(uoms={20: UOM_ACTIVE}, groups_by_base={20: 1}))
        with pytest.raises(UomConversionGuardError) as e:
            svc.validate_uom_update(20, 'inactive')
        assert e.value.rule == 'uom_is_group_base'


# ─────────────────────────────────────────────────────────────────────────────
# 拦截器接线（对象 / 动作门控 + 异常转换）
# ─────────────────────────────────────────────────────────────────────────────

class TestInterceptorWiring:
    def setup_method(self):
        self.itc = UomConversionGuardInterceptor()

    def test_only_guarded_objects_pass(self):
        ds = _FakeDS()
        assert self.itc.should_execute(_ctx('item_uom_conversion', 'crud_create', {}, ds=ds))
        assert self.itc.should_execute(_ctx('uom_conversion', 'crud_create', {}, ds=ds))
        assert self.itc.should_execute(_ctx('item', 'crud_create', {}, ds=ds))
        assert self.itc.should_execute(_ctx('item', 'crud_update', {}, ds=ds))
        assert self.itc.should_execute(_ctx('uom', 'crud_update', {}, ds=ds))
        assert self.itc.should_execute(_ctx('uom_group', 'crud_update', {}, ds=ds))

    def test_other_objects_and_reads_short_circuit(self):
        ds = _FakeDS()
        assert not self.itc.should_execute(_ctx('party', 'crud_create', {}, ds=ds))
        assert not self.itc.should_execute(_ctx('item', 'crud_read', {}, ds=ds))
        assert not self.itc.should_execute(_ctx('uom', 'crud_read', {}, ds=ds))
        assert not self.itc.should_execute(_ctx('uom_group', 'crud_create', {}, ds=ds))

    def test_conversion_create_raises_validation_failed(self):
        ds = _FakeDS(items={1: ITEM_ACTIVE}, uoms={10: UOM_ACTIVE})
        with pytest.raises(ValidationFailedError) as e:
            self.itc.before_action(
                _ctx('item_uom_conversion', 'crud_create',
                     {'item_id': 1, 'uom_id': 10}, ds=ds))
        assert '基本单位' in str(e.value)

    def test_conversion_update_merges_old_data(self):
        """更新只传 uom_id 时，item_id 由旧行补齐后仍能判定。"""
        ds = _FakeDS(items={1: ITEM_ACTIVE}, uoms={10: UOM_ACTIVE})
        with pytest.raises(ValidationFailedError):
            self.itc.before_action(
                _ctx('item_uom_conversion', 'crud_update',
                     {'id': 5, 'uom_id': 10},
                     old_data={'id': 5, 'item_id': 1, 'uom_id': 20}, ds=ds))

    def test_conversion_level_conflict_raises(self):
        """T6：同商品层级重复在写入前被拦。"""
        ds = _FakeDS(items={1: ITEM_ACTIVE}, uoms={20: UOM_ACTIVE},
                     conv_rows={1: _conv_rows((5, 1, 10))})
        with pytest.raises(ValidationFailedError) as e:
            self.itc.before_action(
                _ctx('item_uom_conversion', 'crud_create',
                     {'item_id': 1, 'uom_id': 20, 'level_no': 1, 'factor': 20},
                     ds=ds))
        assert '包装层级' in str(e.value)

    def test_conversion_update_level_excludes_self(self):
        """T6：更新自身层级/换算率时不与旧行比较。"""
        ds = _FakeDS(items={1: ITEM_ACTIVE}, uoms={20: UOM_ACTIVE},
                     conv_rows={1: _conv_rows((5, 1, 10), (6, 2, 12))})
        assert self.itc.before_action(
            _ctx('item_uom_conversion', 'crud_update',
                 {'id': 6, 'factor': 24},
                 old_data={'id': 6, 'item_id': 1, 'uom_id': 20,
                           'level_no': 2, 'factor': 12}, ds=ds)) is None

    def test_item_base_uom_change_raises(self):
        ds = _FakeDS(items={1: ITEM_ACTIVE}, conv_by_item={1: 1})
        with pytest.raises(ValidationFailedError):
            self.itc.before_action(
                _ctx('item', 'crud_update', {'id': 1, 'base_uom': 11}, ds=ds))

    def test_item_update_without_base_uom_is_noop(self):
        ds = _FakeDS(items={1: ITEM_ACTIVE}, conv_by_item={1: 1})
        assert self.itc.before_action(
            _ctx('item', 'crud_update', {'id': 1, 'name': '新名'}, ds=ds)) is None

    def test_uom_deactivate_raises(self):
        ds = _FakeDS(uoms={20: UOM_ACTIVE}, conv_by_uom={20: 2})
        with pytest.raises(ValidationFailedError):
            self.itc.before_action(
                _ctx('uom', 'crud_update', {'id': 20, 'status': 'inactive'}, ds=ds))

    def test_group_conversion_create_raises(self):
        ds = _FakeDS(groups={1: GROUP_ACTIVE},
                     uoms={20: {**UOM_ACTIVE, 'uom_group_id': 2}})
        with pytest.raises(ValidationFailedError) as e:
            self.itc.before_action(
                _ctx('uom_conversion', 'crud_create',
                     {'uom_group_id': 1, 'uom_id': 20}, ds=ds))
        assert '计量单位组' in str(e.value)

    def test_group_conversion_update_merges_old_data(self):
        """更新只传 uom_id 时，uom_group_id 由旧行补齐后仍能判定。"""
        ds = _FakeDS(groups={1: GROUP_ACTIVE},
                     uoms={20: {**UOM_ACTIVE, 'uom_group_id': 2}})
        with pytest.raises(ValidationFailedError):
            self.itc.before_action(
                _ctx('uom_conversion', 'crud_update',
                     {'id': 7, 'uom_id': 20},
                     old_data={'id': 7, 'uom_group_id': 1, 'uom_id': 10}, ds=ds))

    def test_uom_group_base_change_raises(self):
        ds = _FakeDS(groups={1: GROUP_ACTIVE}, group_conv_by_group={1: 1})
        with pytest.raises(ValidationFailedError):
            self.itc.before_action(
                _ctx('uom_group', 'crud_update', {'id': 1, 'base_uom_id': 11}, ds=ds))

    def test_uom_group_update_without_base_is_noop(self):
        ds = _FakeDS(groups={1: GROUP_ACTIVE}, group_conv_by_group={1: 1})
        assert self.itc.before_action(
            _ctx('uom_group', 'crud_update', {'id': 1, 'name': '新组名'}, ds=ds)) is None

    def test_item_frozen_field_raises_with_approval_hint(self):
        """T5：已签发且有交易 ⇒ 拦在 change_request 通道前。"""
        ds = _FakeDS(items={1: ITEM_ISSUED}, tx_by_item={1: 2})
        with pytest.raises(ValidationFailedError) as e:
            self.itc.before_action(
                _ctx('item', 'crud_update', {'id': 1, 'code': 'SKU009'}, ds=ds))
        assert 'change_request' in str(e.value)


# ─────────────────────────────────────────────────────────────────────────────
# T5 —— 商品签发后冻结项（spec §7.1 / I-03 / I-04）
# ─────────────────────────────────────────────────────────────────────────────

ITEM_ISSUED = {'id': 1, 'code': 'SKU001', 'item_type': 'goods', 'base_uom': 10,
               'sales_uom': None, 'is_weighted': 0, 'status': 'active'}


class TestItemImmutableFields:
    def _svc(self, items=None, tx=None, balances=None):
        return UomConversionGuardService(
            _FakeDS(items={1: ITEM_ISSUED} if items is None else items,
                    tx_by_item=tx, balance_by_item=balances))

    @pytest.mark.parametrize('changes', [
        {'base_uom': 11},
        {'code': 'SKU002'},
        {'item_type': 'service'},
        {'is_weighted': True},
    ], ids=['base_uom', 'code', 'item_type', 'is_weighted'])
    def test_rejects_frozen_field_after_posting(self, changes):
        with pytest.raises(UomConversionGuardError) as e:
            self._svc(tx={1: 3}).validate_item_immutable_fields(1, changes)
        assert e.value.rule == 'item_immutable_after_posting'
        assert 'change_request' in str(e.value)
        assert 'SKU001' in str(e.value)

    def test_rejects_when_nonzero_balance_without_transactions(self):
        with pytest.raises(UomConversionGuardError):
            self._svc(balances={1: 1}).validate_item_immutable_fields(
                1, {'base_uom': 11})

    def test_draft_item_is_not_frozen(self):
        svc = UomConversionGuardService(
            _FakeDS(items={1: {**ITEM_ISSUED, 'status': 'draft'}},
                    tx_by_item={1: 5}))
        assert svc.validate_item_immutable_fields(1, {'base_uom': 11}) is None

    def test_issued_without_postings_allows_change(self):
        assert self._svc().validate_item_immutable_fields(1, {'base_uom': 11}) is None

    def test_unchanged_value_is_noop(self):
        svc = self._svc(tx={1: 3})
        assert svc.validate_item_immutable_fields(
            1, {'base_uom': 10, 'is_weighted': 'false'}) is None

    def test_non_frozen_fields_are_ignored(self):
        assert self._svc(tx={1: 3}).validate_item_immutable_fields(
            1, {'name': '新名', 'barcode': '6901234567890'}) is None

    def test_missing_item_fails_open(self):
        assert self._svc(items={}).validate_item_immutable_fields(
            999, {'base_uom': 11}) is None


# ─────────────────────────────────────────────────────────────────────────────
# T6 —— 换算层级（spec §4.3 / I-09：level_no 唯一 + factor 严格递增）
# ─────────────────────────────────────────────────────────────────────────────

def _conv_rows(*rows):
    """按 (id, level_no, factor) 生成单商品换算行。"""
    return [{'id': i, 'level_no': lv, 'factor': ft} for i, lv, ft in rows]


class TestItemLevels:
    def _svc(self, rows, item_id=1):
        return UomConversionGuardService(
            _FakeDS(conv_rows={item_id: rows}) if rows is not None
            else _RaisingDS())

    def test_rejects_duplicate_level(self):
        svc = self._svc(_conv_rows((5, 1, 10)))
        with pytest.raises(UomConversionGuardError) as e:
            svc.validate_item_levels(1, 1, 20)
        assert e.value.rule == 'level_no_duplicate'
        assert e.value.field_name == '包装层级'

    def test_rejects_factor_not_greater_than_lower_level(self):
        svc = self._svc(_conv_rows((5, 1, 10)))
        with pytest.raises(UomConversionGuardError) as e:
            svc.validate_item_levels(1, 2, 10)
        assert e.value.rule == 'factor_not_increasing'
        assert e.value.field_name == '换算率'

    def test_rejects_factor_greater_than_upper_level(self):
        svc = self._svc(_conv_rows((5, 1, 10), (6, 3, 100)))
        with pytest.raises(UomConversionGuardError) as e:
            svc.validate_item_levels(1, 2, 100)
        assert e.value.rule == 'factor_not_increasing'

    def test_accepts_strictly_increasing(self):
        svc = self._svc(_conv_rows((5, 1, 10)))
        assert svc.validate_item_levels(1, 2, 12) is None

    def test_update_excludes_self(self):
        svc = self._svc(_conv_rows((5, 1, 10), (6, 2, 12)))
        assert svc.validate_item_levels(1, 2, 24, exclude_id=6) is None
        with pytest.raises(UomConversionGuardError):
            svc.validate_item_levels(1, 2, 8, exclude_id=6)

    def test_legacy_disorder_does_not_block_unrelated_write(self):
        """其他层级之间已乱序（2 层 20 > 4 层 5）不影响 1 层写入。"""
        svc = self._svc(_conv_rows((5, 2, 20), (6, 4, 5)))
        assert svc.validate_item_levels(1, 1, 10) is None

    @pytest.mark.parametrize('level_no, factor', [
        (None, 10), (1, None), ('x', 10), (1, 'y'),
    ], ids=['no_level', 'no_factor', 'bad_level', 'bad_factor'])
    def test_missing_or_invalid_params_fail_open(self, level_no, factor):
        svc = self._svc(_conv_rows((5, 1, 10)))
        assert svc.validate_item_levels(1, level_no, factor) is None

    def test_query_failure_fails_closed(self):
        # [B1-5a 2026-12-23] 查询失败 fail-closed：抛 MASTER_DATA_GUARD_UNAVAILABLE
        with pytest.raises(UomConversionGuardError) as exc_info:
            self._svc(None).validate_item_levels(1, 1, 10)
        assert exc_info.value.rule == 'MASTER_DATA_GUARD_UNAVAILABLE'


class _RaisingDS:
    def query(self, sql, params):
        raise RuntimeError('db down')
