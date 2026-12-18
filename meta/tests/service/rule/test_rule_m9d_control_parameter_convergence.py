# -*- coding: utf-8 -*-
"""M9d 存量 customizing 收敛测试（spec-rule-model-evolution §15.10 / §15.12）。

覆盖：
  M9d-1 dimension/key owner、上下文适配器、simulate / decision_meta 接线；
  M9d-2 语义守卫唯一 owner（同 scope 唯一 / 类型 / 引用 / fail-open-closed）；
  M9d-3 值类型 / 布尔字面量 / 解析校验单点；
  M9d-4 直查 SQL 审计守卫、billing_pricing_mode 审计报告与切换门禁。
"""
import json
from pathlib import Path

import pytest

from meta.core import rule_customization as rc
from meta.core import rule_keys as rk
from meta.core.control_parameter_service import (
    CONTROL_PARAMETER_FALSE_LITERALS,
    CONTROL_PARAMETER_TRUE_LITERALS,
    CONTROL_PARAMETER_VALUE_TYPES,
    ControlParameterResolver,
    ControlParameterValueError,
    parse_typed_value,
    validate_typed_value,
)
from meta.core.rule_customization import (
    PARAMETER_DIM_SPECS,
    control_parameter_dims,
    masked_context_snapshot,
)
from meta.core.schema_metadata import schema_enum_values, schema_field_meta
from meta.core.tenant_context import tenant_scope
from meta.services.rule_config_semantic_guard import (
    SEMANTIC_DIMENSION_CONFLICT,
    SEMANTIC_DUPLICATE_PRIORITY,
    SEMANTIC_INVALID_TYPE,
    SEMANTIC_REF_MISSING,
    SEMANTIC_VALIDATION_UNAVAILABLE,
    RuleConfigSemanticError,
    validate_control_parameter_value,
    validate_control_parameter_write_record,
)

pytestmark = pytest.mark.unit


def _schema_ds():
    """内存控制参数库（不带 tenant 列，避免干扰 key 归一口径）。"""
    from meta.tests.factories import control_parameter_convergence_factory as f
    return f.schema_ds()


# ---------------------------------------------------------------- M9d-1
def test_parameter_dim_owner_and_adapter_contract():
    assert tuple(spec.dim for spec in PARAMETER_DIM_SPECS) == tuple(
        rk.CONTROL_PARAMETER_DIM_FIELDS)
    by_dim = {spec.dim: spec for spec in PARAMETER_DIM_SPECS}
    assert by_dim['document_type_id'].context_attr == 'document_type'
    assert by_dim['org_id'].context_attr == 'org_id'
    assert by_dim['line_type_id'].context_attr == 'line_type_id'
    assert by_dim['item_group_id'].context_attr == 'item_group_id'

    # 异名映射 document_type → document_type_id；空/空白维度省略
    dims = control_parameter_dims({
        'org_id': 7, 'document_type': 'SINV',
        'line_type_id': '   ', 'item_group_id': '2',
    })
    assert dims == {
        'org_id': '7', 'document_type_id': 'SINV', 'item_group_id': '2'}
    assert control_parameter_dims({'document_type_id': 'SCR'}) == {
        'document_type_id': 'SCR'}
    assert control_parameter_dims(None) == {}
    with pytest.raises(ValueError) as exc:
        control_parameter_dims({'org_id': {'bad': 1}})
    assert rc.RULE_CUSTOMIZATION_CONTEXT_INVALID in str(exc.value)


def test_scope_and_combo_keys_normalize_and_rank_contract():
    row_int = {
        'org_id': 7, 'document_type_id': ' SINV ',
        'line_type_id': '', 'item_group_id': None,
    }
    row_text = {
        'org_id': '7', 'document_type_id': 'SINV',
        'line_type_id': '  ', 'item_group_id': None,
    }
    assert rk.control_parameter_scope_key(row_int) == '7|SINV|*|*'
    assert rk.control_parameter_scope_key(row_text) == '7|SINV|*|*'
    assert rk.control_parameter_combo_key(1, '10', row_int) == (1, 10, '7|SINV|*|*')

    assert rk.normalize_control_parameter_rank(None) == 100
    assert rk.normalize_control_parameter_rank('  ') == 100
    assert rk.normalize_control_parameter_rank('0') == 0
    for bad in (True, 'abc', -1, 1.5):
        with pytest.raises(ValueError):
            rk.normalize_control_parameter_rank(bad)

    # key 函数是纯函数：不修改入参
    snapshot = dict(row_int)
    rk.control_parameter_scope_key(row_int)
    assert row_int == snapshot


def test_simulate_context_adapts_to_dims_and_outputs_scope_key(monkeypatch):
    from meta.tests.factories import control_parameter_convergence_factory as f
    ds = f.seed_billing_simulate(_schema_ds())
    from meta.services import control_parameter_service as cp_shim
    from meta.services.rule_simulate_service import (
        RuleSimulateService, invalidate_simulate_cache,
    )

    invalidate_simulate_cache()
    monkeypatch.setattr(
        cp_shim, 'get_control_parameter_resolver',
        lambda: ControlParameterResolver(ds))
    service = RuleSimulateService(ds)
    with tenant_scope(1):
        result = service.simulate(
            'control_parameter', codes=['billing_pricing_mode'],
            customization_context={
                'org_id': 7, 'document_type': 'SINV',
                'role_code': 'buyer', 'item_group_id': '2',
            })
    assert result['decision'] == 'hit'
    first = result['results'][0]
    assert first['value'] == 'copy_reprice_all'
    assert result['context_dims'] == {
        'org_id': '7', 'document_type_id': 'SINV', 'item_group_id': '2'}
    snapshot = result['customization_context']
    assert snapshot['document_type'] == 'SINV'
    assert snapshot['role_code'] == 'buyer'
    assert 'tenant_id' in snapshot
    scope_keys = {row['scope_key'] for row in first['candidates']}
    assert scope_keys == {'7|SINV|*|*', '*|*|*|*'}

    # 显式因子与 context 维度等价
    with tenant_scope(1):
        by_factors = service.simulate(
            'control_parameter', codes=['billing_pricing_mode'],
            factors={'org_id': 7, 'document_type_id': 'SINV'})
    assert by_factors['results'][0]['value'] == 'copy_reprice_all'
    assert 'customization_context' not in by_factors


def test_decision_meta_parameter_dims_derived_from_schema():
    from meta.services.rule_catalog_service import RuleCatalogService

    ds = _schema_ds()
    with tenant_scope(1):
        config = RuleCatalogService().get_view_config(data_source=ds)
    dims = config['decision_meta']['customization']['parameter_dims']
    assert [item['dim'] for item in dims] == list(
        rk.CONTROL_PARAMETER_DIM_FIELDS)
    assert [item['sort'] for item in dims] == list(
        range(len(rk.CONTROL_PARAMETER_DIM_FIELDS)))
    for item in dims:
        meta = schema_field_meta('control_parameter_value', item['dim']) or {}
        assert item['label'] == (meta.get('label') or item['dim'])
        assert item['data_type'] == (meta.get('type') or 'string')
        assert item['nullable'] == bool(meta.get('nullable', True))
        assert item['context_attr'] in ('org_id', 'document_type',
                                        'line_type_id', 'item_group_id')
    assert {item['dim']: item['context_attr'] for item in dims}[
        'document_type_id'] == 'document_type'


# ---------------------------------------------------------------- M9d-2
def _seed_guard_ds():
    from meta.tests.factories import control_parameter_convergence_factory as f
    return f.seed_guard(_schema_ds())


def test_semantic_guard_uniqueness_contract():
    ds = _seed_guard_ds()
    with tenant_scope(1):
        # 同 scope 同 rank → duplicate_priority（缺省 rank 归一 100）
        with pytest.raises(RuleConfigSemanticError) as exc:
            validate_control_parameter_value(
                ds, {'control_parameter_id': 1, 'value': '6',
                     'status': 'active'})
        assert exc.value.code == SEMANTIC_DUPLICATE_PRIORITY

        # 同 scope 不同 rank → dimension_conflict
        with pytest.raises(RuleConfigSemanticError) as exc:
            validate_control_parameter_value(
                ds, {'control_parameter_id': 1, 'value': '6',
                     'specificity_rank': 900, 'status': 'active'})
        assert exc.value.code == SEMANTIC_DIMENSION_CONFLICT

        # 编辑自身 / 草稿 / 显式跳过唯一性均放行
        validate_control_parameter_value(
            ds, {'control_parameter_id': 1, 'value': '6',
                 'status': 'active'}, exclude_id=10)
        validate_control_parameter_value(
            ds, {'control_parameter_id': 1, 'value': '6',
                 'status': 'draft'})
        validate_control_parameter_value(
            ds, {'control_parameter_id': 1, 'value': '6',
                 'status': 'active'}, check_uniqueness=False)

        # 类型校验（值类型 owner）与枚举值引用校验
        with pytest.raises(RuleConfigSemanticError) as exc:
            validate_control_parameter_value(
                ds, {'control_parameter_id': 1, 'value': 'abc',
                     'status': 'draft'})
        assert exc.value.code == SEMANTIC_INVALID_TYPE
        with pytest.raises(RuleConfigSemanticError) as exc:
            validate_control_parameter_value(
                ds, {'control_parameter_id': 2, 'value': 'B',
                     'status': 'draft'})
        assert exc.value.code == SEMANTIC_REF_MISSING
        with pytest.raises(RuleConfigSemanticError) as exc:
            validate_control_parameter_value(
                ds, {'control_parameter_id': 1, 'value': '6',
                     'document_type_id': 99, 'status': 'draft'})
        assert exc.value.code == SEMANTIC_REF_MISSING


def test_semantic_guard_fail_open_and_fail_closed(monkeypatch):
    ds = _seed_guard_ds()
    from meta.services import rule_config_semantic_guard as guard

    def _boom(*_args, **_kwargs):
        raise RuntimeError('db unavailable')

    monkeypatch.setattr(guard, '_rows', _boom)
    with tenant_scope(1):
        # 交互 CRUD fail-open
        assert validate_control_parameter_value(
            ds, {'control_parameter_id': 1, 'value': '6',
                 'status': 'active'}) is None
        # 发布 / 导入 fail-closed
        with pytest.raises(RuleConfigSemanticError) as exc:
            validate_control_parameter_value(
                ds, {'control_parameter_id': 1, 'value': '6',
                     'status': 'active'}, fail_closed=True)
        assert exc.value.code == SEMANTIC_VALIDATION_UNAVAILABLE


def test_manage_and_publish_paths_converge_on_semantic_guard(monkeypatch):
    ds = _seed_guard_ds()
    from meta.services.rule_config_publish_service import (
        RuleConfigError, RuleConfigPublishService,
    )

    with tenant_scope(1):
        # manage_api / Excel 导入统一入口（合并 old_data）
        with pytest.raises(RuleConfigSemanticError) as exc:
            validate_control_parameter_write_record(
                ds, 'control_parameter_value', {'value': '9'},
                old_data={'control_parameter_id': 1, 'specificity_rank': 100})
        assert exc.value.code == SEMANTIC_DUPLICATE_PRIORITY
        # control_parameter_def 仍复用 D1-D4 校验并映射为同一异常类型
        with pytest.raises(RuleConfigSemanticError) as exc:
            validate_control_parameter_write_record(
                ds, 'control_parameter_def', {'default_value': 'abc'},
                old_data={'id': 1, 'code': 'retail.threshold',
                          'value_type': 'int', 'status': 'active'})
        assert exc.value.code in (SEMANTIC_INVALID_TYPE, 'invalid_value')

        # publish 路径统一唯一性：同 scope_key 冲突（空白维度 vs NULL 不被 supersede）
        from meta.services import rule_config_semantic_guard as guard
        service = RuleConfigPublishService(ds)
        with pytest.raises(RuleConfigError) as dup_exc:
            service.validate(
                'control_parameter_value',
                {'control_parameter_id': 1, 'value': '6',
                 'org_id': '', 'document_type_id': None,
                 'line_type_id': None, 'item_group_id': None,
                 'specificity_rank': 100, 'status': 'draft'},
                publishing=True)
        assert SEMANTIC_DUPLICATE_PRIORITY in str(dup_exc.value)

        # publish 路径 fail-closed：查询异常阻断并带稳定语义码
        monkeypatch.setattr(
            guard, '_rows',
            lambda *a, **k: (_ for _ in ()).throw(RuntimeError('db down')))
        with pytest.raises(RuleConfigError) as exc:
            service.validate(
                'control_parameter_value',
                {'control_parameter_id': 1, 'value': '6',
                 'org_id': None, 'document_type_id': None,
                 'line_type_id': None, 'item_group_id': None,
                 'specificity_rank': 100, 'status': 'draft'},
                publishing=True)
        assert SEMANTIC_VALIDATION_UNAVAILABLE in str(exc.value)


# ---------------------------------------------------------------- M9d-3
def test_value_type_owner_contract_and_parse_validation():
    schema_types = tuple(schema_enum_values(
        'control_parameter_def', 'value_type'))
    assert tuple(CONTROL_PARAMETER_VALUE_TYPES) == schema_types
    assert set(CONTROL_PARAMETER_TRUE_LITERALS).isdisjoint(
        CONTROL_PARAMETER_FALSE_LITERALS)

    int_def = {'value_type': 'int'}
    assert parse_typed_value(int_def, ' 7 ') == 7
    with pytest.raises(ControlParameterValueError):
        parse_typed_value(int_def, '7.5')

    bool_def = {'value_type': 'bool'}
    assert parse_typed_value(bool_def, 'YES') is True
    assert parse_typed_value(bool_def, '否') is False
    with pytest.raises(ControlParameterValueError):
        parse_typed_value(bool_def, 'off')

    for raw in ('NaN', 'inf', '-Infinity', 'abc'):
        with pytest.raises(ControlParameterValueError):
            parse_typed_value({'value_type': 'decimal'}, raw)
    assert parse_typed_value({'value_type': 'number'}, '0.15') == 0.15
    assert parse_typed_value({'value_type': 'decimal'}, '0.15') == 0.15

    ref_def = {'value_type': 'ref', 'target_bo': 'orgs'}
    assert validate_typed_value(ref_def, '3') == 3
    with pytest.raises(ControlParameterValueError):
        validate_typed_value({'value_type': 'ref'}, '3')
    enum_def = {'value_type': 'enum', 'enum_type_id': 9}
    assert validate_typed_value(enum_def, 'A') == 'A'
    with pytest.raises(ControlParameterValueError):
        validate_typed_value({'value_type': 'enum'}, 'A')
    with pytest.raises(ControlParameterValueError):
        validate_typed_value({'value_type': 'mystery'}, 'x')

    # resolver 与 parse owner 同源：合法值结果一致
    resolver_defs = [
        ({'value_type': 'bool', 'default_value': 'true'}, 'yes', True),
        ({'value_type': 'int'}, '7', 7),
        ({'value_type': 'decimal'}, '0.5', 0.5),
        ({'value_type': 'number'}, '2', 2.0),
        ({'value_type': 'ref', 'target_bo': 'orgs'}, '3', 3),
        ({'value_type': 'enum', 'enum_type_id': 9}, 'A', 'A'),
        ({'value_type': 'string'}, 'abc', 'abc'),
    ]
    ds = _schema_ds()
    resolver = ControlParameterResolver(ds)
    for definition, raw, expected in resolver_defs:
        assert parse_typed_value(definition, raw) == expected
        assert resolver._convert(dict(definition, code='x'), raw) == expected


def test_semantic_guard_and_resolver_share_type_validation():
    ds = _seed_guard_ds()
    with tenant_scope(1):
        with pytest.raises(RuleConfigSemanticError) as exc:
            validate_control_parameter_value(
                ds, {'control_parameter_id': 1, 'value': '1.5',
                     'status': 'draft'})
        assert exc.value.code == SEMANTIC_INVALID_TYPE
        # resolver 对非法值不抛错：记录错误并回落默认值
        resolver = ControlParameterResolver(ds)
        info = resolver.candidates('retail.threshold', {})
        definition = info['definition']
        assert resolver._convert(definition, '1.5') == 5


# ---------------------------------------------------------------- M9d-4
def test_direct_control_parameter_sql_audit_guard(tmp_path):
    from meta.tools.rule_model_audit import (
        audit_control_parameter_direct_sql,
    )

    # 现有生产代码已收敛，无新增直查
    assert audit_control_parameter_direct_sql() == []

    bad = tmp_path / 'meta' / 'services' / 'bad_customizing_service.py'
    bad.parent.mkdir(parents=True, exist_ok=True)
    bad.write_text(
        'SQL = "SELECT value FROM control_parameter_values WHERE id = ?"\n',
        encoding='utf-8')
    findings = audit_control_parameter_direct_sql(root=tmp_path)
    assert [item['code'] for item in findings] == ['CONTROL_PARAMETER_DIRECT_SQL']

    # 白名单内的 owner 直查不报
    allowed = tmp_path / 'meta' / 'services' / 'control_parameter_service.py'
    allowed.write_text(bad.read_text(encoding='utf-8'), encoding='utf-8')
    bad.unlink()
    assert audit_control_parameter_direct_sql(root=tmp_path) == []


def test_billing_pricing_mode_report_and_switch_gate(monkeypatch):
    from meta.services import invoice_pricing_adapter as ipa
    from meta.tools.rule_model_audit import audit_customizing_convergence

    from meta.tests.factories import control_parameter_convergence_factory as f
    ds = f.seed_billing_conflict(_schema_ds())
    with tenant_scope(1):
        report = ipa.billing_pricing_mode_semantic_report(ds)
        assert report['gate'] == 'legacy'
        assert report['switch_approved'] is False
        assert report['safe_to_switch'] is False
        assert any(item['org_id'] == 7 for item in report['differences'])
        # 切换前保持旧语义
        assert ipa.resolve_billing_pricing_mode(ds, 'SINV', 7) == 'copy_reprice_all'

        # 未过门禁强行切换 → 审计报错
        monkeypatch.setattr(ipa, 'BILLING_PRICING_MODE_SWITCH_APPROVED', True)
        findings = audit_customizing_convergence(ds)
        assert any(item['code'] == 'BILLING_PRICING_MODE_SWITCH_UNSAFE'
                   for item in findings)
        # canonical 语义（rank 升序）下结果为 rank=1 的 copy_frozen
        assert ipa.resolve_billing_pricing_mode(ds, 'SINV', 7) == 'copy_frozen'

    # 无差异数据：切换门禁通过且前后结果一致
    ds2 = f.seed_billing_clean(_schema_ds())
    with tenant_scope(1):
        report2 = ipa.billing_pricing_mode_semantic_report(ds2)
        assert report2['safe_to_switch'] is True
        assert report2['differences'] == []
        legacy_value = ipa.resolve_billing_pricing_mode(ds2, 'SINV', 7)
        monkeypatch.setattr(ipa, 'BILLING_PRICING_MODE_SWITCH_APPROVED', True)
        canonical_value = ipa.resolve_billing_pricing_mode(ds2, 'SINV', 7)
        assert legacy_value == canonical_value == 'copy_reprice_all'
        findings2 = audit_customizing_convergence(ds2)
        assert not any(item['code'] == 'BILLING_PRICING_MODE_SWITCH_UNSAFE'
                       for item in findings2)
