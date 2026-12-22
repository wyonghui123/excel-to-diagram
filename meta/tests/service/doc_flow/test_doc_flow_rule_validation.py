# -*- coding: utf-8 -*-
"""L25 S2：DocFlow 高级校验（pool/BO 引用/类型兼容/旧 merge 字段/重复规则）。"""
from __future__ import annotations

import pytest

from meta.core.doc_conversion_contract import validate_rule_definition
from meta.core.schema_metadata import schema_field_map

pytestmark = pytest.mark.unit


def _base_rule(**overrides):
    rule = {
        "rule_id": "s2-validation-rule",
        "source_bo": "shipment_line",
        "target_bo": "inventory_transaction",
        "source_qty_field": "qty",
        "target_qty_field": "qty",
        "pool": "inventory_issue",
    }
    rule.update(overrides)
    return rule


def _codes(issues):
    return {issue["code"] for issue in issues}


def test_valid_rule_passes_advanced_validation():
    assert validate_rule_definition(_base_rule(), check_schema=True) == []


def test_unknown_pool_and_not_declared_pool_rejected():
    bad_unknown = _base_rule(pool="not_a_real_pool")
    assert "DOC_FLOW_POOL_UNKNOWN" in _codes(
        validate_rule_definition(bad_unknown, check_schema=True))

    bad_wrong = _base_rule(source_bo="shipment_line", pool="purchasing")
    assert "DOC_FLOW_POOL_NOT_DECLARED" in _codes(
        validate_rule_definition(bad_wrong, check_schema=True))


def test_target_line_bo_and_head_fk_and_display_fields_checked():
    bad_line = _base_rule(target_line_bo="no_such_line_bo")
    issues = validate_rule_definition(bad_line, check_schema=True)
    assert "DOC_FLOW_TARGET_LINE_BO_UNKNOWN" in _codes(issues)

    source_fields = schema_field_map("shipment_line")
    missing_display = _base_rule(display_fields=["no_such_display_field"])
    issues = validate_rule_definition(missing_display, check_schema=True)
    assert "DOC_FLOW_DISPLAY_FIELD_MISSING" in _codes(issues)

    # 用真实存在的另一 BO 作为 target_line_bo，但传不存在的 head_fk_field
    any_other_bo = "purchase_order_line"
    issues = validate_rule_definition(
        _base_rule(target_line_bo=any_other_bo,
                   head_fk_field="no_such_head_fk"),
        check_schema=True)
    assert "DOC_FLOW_HEAD_FK_FIELD_MISSING" in _codes(issues)
    assert source_fields


def test_type_compatibility_matrix_rejects_text_to_number():
    src_fields = schema_field_map("shipment_line")
    tgt_fields = schema_field_map("inventory_transaction")
    src_text = next((fid for fid, raw in src_fields.items()
                     if str(raw.get("type")) in ("string", "text")), None)
    tgt_number = next((fid for fid, raw in tgt_fields.items()
                       if str(raw.get("type")) in ("integer", "number", "float")), None)
    assert src_text and tgt_number
    issues = validate_rule_definition(
        _base_rule(field_map={src_text: tgt_number}), check_schema=True)
    assert "DOC_FLOW_FIELD_TYPE_INCOMPATIBLE" in _codes(issues)

    # 数值→文本允许（显式兼容矩阵）
    src_number = next((fid for fid, raw in src_fields.items()
                       if str(raw.get("type")) in ("integer", "number", "float")), None)
    tgt_text = next((fid for fid, raw in tgt_fields.items()
                     if str(raw.get("type")) in ("string", "text")), None)
    if src_number and tgt_text:
        issues = validate_rule_definition(
            _base_rule(field_map={src_number: tgt_text}), check_schema=True)
        assert "DOC_FLOW_FIELD_TYPE_INCOMPATIBLE" not in _codes(issues)


def test_legacy_merge_fields_rejected_with_fix_hint():
    issues = validate_rule_definition(
        _base_rule(merge_key=["qty"], merge_strategy="avg"), check_schema=True)
    merge_issues = [i for i in issues
                    if i["code"] == "DOC_FLOW_MERGE_LEGACY_UNSUPPORTED"]
    assert len(merge_issues) == 2
    assert all(i.get("fix_hint") for i in merge_issues)


def test_lookup_ref_missing_code_detected_with_data_source():
    class _FakeDS:
        def execute(self, sql, params=()):
            if "doc_flow_lookup" in sql:
                return _FakeCursor([])
            if "doc_flow_rule" in sql:
                return _FakeCursor([])
            return _FakeCursor([(1,)])

    class _FakeCursor:
        def __init__(self, rows):
            self._rows = rows
            self.description = [("ok",)]

        def fetchall(self):
            return self._rows

    issues = validate_rule_definition(
        _base_rule(lookup_ref={"item_id": "NO_SUCH_CODE"}),
        data_source=_FakeDS(), tenant_id=0, check_schema=True)
    assert "DOC_FLOW_LOOKUP_CODE_MISSING" in _codes(issues)

# --- P2 PG 兼容（批 71）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.tests import test_db_support as _p2_tds
    seed = request.getfixturevalue('platform_migrated_seed')
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
