# -*- coding: utf-8 -*-
"""冲销声明守卫（M3 FR-M3-003）+ 错误映射（M3 FR-M3-002）。

覆盖：
  1. 档位表结构自检 `validate_profiles()`；
  2. schema `doc_effect.reversal` ↔ `REVERSAL_PROFILES` 一一对应（防单边漂移）；
  3. 负向用例：坏档位必须被检出（防止守卫空转）；
  4. `to_domain_error` 三路径：状态拒绝 / 带 rule 原样透传 / 兜底 rule。
"""

import pytest

from meta.core import reversal_contract
from meta.core.models import registry
from meta.core.reversal_orchestrator import ReversalError, to_domain_error
from meta.core.reversal_profiles import (
    REVERSAL_PROFILES,
    VALID_COMMITMENTS,
    VALID_MODES,
    validate_profiles,
)

pytestmark = pytest.mark.integration

#: 迁移前 REVERSAL_PROFILES 的逐项快照（作为 schema 声明迁移的黄金参照）
REFERENCE_PROFILES = {
    'receipt': {
        'mode': 'red_reverse', 'commitment': 'no_revert',
        'close_guard': True, 'reason_required': True,
        'edges': ({'rule_id': 'receipt_line_to_inventory_txn',
                   'source_bo': 'receipt_line'},),
    },
    'shipment': {
        'mode': 'counter', 'commitment': 'release_remaining',
        'close_guard': True, 'reason_required': True, 'edges': (),
    },
    'transfer_shipment': {
        'mode': 'counter', 'commitment': 'release_remaining',
        'close_guard': True, 'reason_required': True, 'edges': (),
    },
    'transfer_order': {
        'mode': 'counter', 'commitment': 'release_remaining',
        'close_guard': True, 'reason_required': True, 'edges': (),
    },
    'inventory_count': {
        'mode': 'red_reverse', 'commitment': 'no_revert',
        'close_guard': True, 'reason_required': True, 'edges': (),
    },
    'inventory_adjustment': {
        'mode': 'red_reverse', 'commitment': 'no_revert',
        'close_guard': True, 'reason_required': True, 'edges': (),
    },
    'inventory_issue': {
        'mode': 'red_reverse', 'commitment': 'release_remaining',
        'close_guard': True, 'reason_required': True,
        'edges': ({'rule_id': 'issue_line_to_inventory_txn',
                   'source_bo': 'inventory_issue_line'},),
    },
    'customer_invoice': {
        'mode': 'red_reverse', 'commitment': 'release_remaining',
        'close_guard': True, 'reason_required': True,
        'edges': ({'rule_id': 'customer_invoice_to_credit_memo',
                   'source_bo': 'customer_invoice_line'},),
    },
    'vendor_invoice': {
        'mode': 'red_ink', 'commitment': 'release_remaining',
        'close_guard': True, 'reason_required': True,
        'edges': ({'rule_id': 'po_schedule_to_vendor_invoice_line',
                   'source_bo': 'vendor_invoice_line'},
                  {'rule_id': 'receipt_line_to_vendor_invoice_line',
                   'source_bo': 'vendor_invoice_line'}),
    },
    # [DTBO-M7] 原 reversal.orchestrator_only 3 个对象档位迁入 schema（无库存边）
    'grir_accrual_run': {
        'mode': 'red_reverse', 'commitment': 'no_revert',
        'close_guard': False, 'reason_required': False, 'edges': (),
    },
    'rebate_accrual': {
        'mode': 'red_reverse', 'commitment': 'no_revert',
        'close_guard': False, 'reason_required': False, 'edges': (),
    },
    'rebate_settlement': {
        'mode': 'red_reverse', 'commitment': 'no_revert',
        'close_guard': False, 'reason_required': False, 'edges': (),
    },
}


def _load_registry():
    """惰性加载元数据（与 declaration 测试同口径）。"""
    if not registry.all():
        from meta.core.yaml_loader import get_yaml_schema_dir
        registry.reload(get_yaml_schema_dir())
    return registry


def _scan_schemas():
    """扫描 schema 侧两类声明位。

    返回 ``(with_reversal, profile_refs)``：
    - ``with_reversal``：``doc_effect.reversal`` 为 dict（真正携带冲销编排）的 schema id；
    - ``profile_refs``：``document_profile.reversal_profile`` 显式声明的映射
      （schema id → 档位键）。

    ``doc_effect.reversal: false`` 的对象靠 ``reversal_waiver`` 委托给父单，
    其档位仍由 ``document_profile.reversal_profile`` 声明（如 inventory_count）。
    """
    with_reversal = set()
    profile_refs = {}
    for obj in _load_registry().all():
        doc_effect = getattr(obj, 'doc_effect', None) or {}
        if isinstance(doc_effect, dict) and isinstance(
                doc_effect.get('reversal'), dict):
            with_reversal.add(obj.id)
        profile = getattr(obj, 'document_profile', None)
        declared = str(getattr(profile, 'reversal_profile', '') or '')
        if declared:
            profile_refs[obj.id] = declared
    return with_reversal, profile_refs


class TestProfileTable:
    """档位表结构自检。"""

    def test_profiles_match_legacy_reference_snapshot(self):
        """schema 声明解析结果必须与迁移前档位表逐项等价（黄金快照）。"""
        current = reversal_contract.get_all_profiles()
        assert set(current) == set(REFERENCE_PROFILES), current.keys()
        for name, expected in REFERENCE_PROFILES.items():
            assert current[name] == expected, name
            assert list(current[name]) == [
                'mode', 'commitment', 'close_guard', 'reason_required', 'edges']

    def test_validate_profiles_clean(self):
        assert validate_profiles() == []

    def test_flag_helpers_match_profiles(self):
        """[DTBO-05 补遗] reversal_contract 暴露 requires_reason / close_guard_enabled。"""
        for name, profile in REVERSAL_PROFILES.items():
            assert reversal_contract.requires_reason(name) is bool(
                profile['reason_required']), name
            assert reversal_contract.close_guard_enabled(name) is bool(
                profile['close_guard']), name
        assert reversal_contract.requires_reason('no_such_object') is False
        assert reversal_contract.close_guard_enabled('no_such_object') is False

    def test_every_profile_mode_and_commitment_valid(self):
        for name, profile in REVERSAL_PROFILES.items():
            assert profile['mode'] in VALID_MODES, name
            assert profile['commitment'] in VALID_COMMITMENTS, name

    def test_invalid_profile_detected(self):
        bad = {
            'probe': {
                'mode': 'no_such_mode',
                'commitment': 'no_such_commitment',
                'close_guard': 'yes',
                'reason_required': True,
                'edges': ({'rule_id': ''},),
            },
        }
        problems = validate_profiles(bad)
        assert any('mode' in item for item in problems)
        assert any('commitment' in item for item in problems)
        assert any('close_guard' in item for item in problems)
        assert any('source_bo' in item for item in problems)


class TestSchemaParity:
    """schema 声明与档位表必须互不悬空。"""

    def test_profile_refs_are_registered(self):
        _, profile_refs = _scan_schemas()
        unknown = {schema_id: key for schema_id, key in profile_refs.items()
                   if key not in REVERSAL_PROFILES}
        assert not unknown, 'document_profile.reversal_profile 指向未登记档位: {0}'.format(
            unknown)

    def test_reversal_schemas_have_profiles(self):
        """声明了 doc_effect.reversal 的对象必须能解析到档位（否则档位策略失效）。

        仅编排器声明驱动（无库存边、不经档位分派）的对象登记在
        `lint_metamodel.ORCHESTRATOR_ONLY_REVERSAL`，与 lint 闸 2-2 同口径豁免。
        """
        from meta.tools.lint_metamodel import ORCHESTRATOR_ONLY_REVERSAL
        with_reversal, profile_refs = _scan_schemas()
        missing = sorted(
            schema_id for schema_id in with_reversal
            if schema_id not in ORCHESTRATOR_ONLY_REVERSAL
            and (profile_refs.get(schema_id) or schema_id) not in REVERSAL_PROFILES)
        assert not missing, '有 doc_effect.reversal 但无档位: {0}'.format(missing)

    def test_profiles_are_referenced(self):
        """每个档位都必须被某个 schema 引用（防止删除对象后留下死档位）。"""
        with_reversal, profile_refs = _scan_schemas()
        referenced = set(profile_refs.values()) | {
            profile_refs.get(schema_id) or schema_id
            for schema_id in with_reversal}
        orphan = sorted(set(REVERSAL_PROFILES) - referenced)
        assert not orphan, '档位无任何 schema 引用: {0}'.format(orphan)


class _ProbeError(ValueError):
    """测试用域错误（模拟 receipt / shipment 的构造签名）。"""

    def __init__(self, message, field_name='', rule=''):
        super().__init__(message)
        self.message = message
        self.field_name = field_name
        self.rule = rule


class TestToDomainError:
    """ReversalError → 域错误的三条路径。"""

    _COMMON = dict(state_message='不可冲销', state_rule='X_STATE_INVALID',
                   failed_rule='X_FAILED')

    def test_state_invalid_branch(self):
        error = ReversalError('REVERSAL_STATE_INVALID', '原单状态不可冲销')
        out = to_domain_error(error, _ProbeError, field_name_default='status',
                              raw_message=True, **self._COMMON)
        assert out.rule == 'X_STATE_INVALID'
        assert out.field_name == 'status'

    def test_rule_passthrough(self):
        error = ReversalError('REVERSAL_DECL_INVALID', '声明错误',
                              field_name='doc_id', rule='X_DECL_INVALID')
        out = to_domain_error(error, _ProbeError, field_name_default='status',
                              raw_message=True, **self._COMMON)
        assert out.rule == 'X_DECL_INVALID'
        assert out.field_name == 'doc_id'
        # raw_message=True 保留旧行为：消息带 [code] 前缀
        assert out.message.startswith('[REVERSAL_DECL_INVALID]')

    def test_failed_rule_fallback(self):
        error = ReversalError('REVERSAL_FACT_MISSING', '无冲销事实')
        out = to_domain_error(error, _ProbeError, field_name_default='status',
                              raw_message=True, **self._COMMON)
        assert out.rule == 'X_FAILED'
        assert out.field_name == 'status'

    def test_rule_fallback_to_code(self):
        error = ReversalError('REVERSAL_FACT_MISSING', '无冲销事实')
        out = to_domain_error(error, _ProbeError,
                              rule_fallback_to_code=True, **self._COMMON)
        assert out.rule == 'REVERSAL_FACT_MISSING'
        assert out.field_name == ''
        # raw_message=False 时取纯文案（调拨单旧行为）
        assert out.message == '无冲销事实'
