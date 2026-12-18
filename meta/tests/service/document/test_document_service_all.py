# -*- coding: utf-8 -*-
"""单据服务合并测试：生命周期推导 / 取号 / 过账快照 / document profile 解析。

合并覆盖四块（原四个文件已由本文件取代）：
  ① 事实单据生命周期默认推导（state policy / deletability / FieldPolicyEngine 兜底）；
  ② 单据取号唯一入口（序列解析 / 幂等 / 失败策略 / 租户隔离）；
  ③ 过账时点强制快照（_document_posting_entry / record(forced=True)）；
  ④ document: 六件套声明解析与校验（含 numbering / reversal_profile 字段级消费）。
"""

import json
import os
import sys
from pathlib import Path

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

PROJECT_ROOT = Path(__file__).resolve().parents[4]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from meta.core.action_executor import _document_posting_entry  # noqa: E402
from meta.core.models import (  # noqa: E402
    FieldType,
    MetaDocumentProfile,
    MetaField,
    MetaObject,
    MetaStateDefinition,
    registry,
)

from meta.core.table_name_validator import register_table_name  # noqa: E402
from meta.core.tenant_context import tenant_scope  # noqa: E402
from meta.core.tenant_sql_guard import reset_tenant_column_cache  # noqa: E402
from meta.core.yaml_loader import (  # noqa: E402
    load_yaml_file,
    parse_aspects_yaml,
    parse_meta_object,
    parse_shared_properties,
    validate_document_profiles,
)
from meta.services.document_invariants import (  # noqa: E402
    derive_default_state_policy,
    derive_deletability,
)
from meta.services.document_number_service import (  # noqa: E402
    DocumentNumberError,
    DocumentNumberService,
)
from meta.services.field_policy_engine import (  # noqa: E402
    FieldPolicyEngine,
    PolicyContext,
)
from meta.services.revision_service import (  # noqa: E402
    CHANGES_TABLE,
    REVISIONS_TABLE,
    record,
)
from meta.tests.inventory_test_doubles import MemDS, build_db  # noqa: E402

# ===========================================================================
# ① 事实单据生命周期默认推导（纯元数据层）
# ===========================================================================

def _f(field_id, name):
    return MetaField(id=field_id, name=name, field_type="string", db_column=field_id)


def _inv_obj(object_id, profile):
    obj = MetaObject(
        id=object_id,
        name=object_id,
        table_name=object_id,
        fields=[_f("order_no", "单号"), _f("amount", "金额"), _f("remark", "备注")],
        states=[
            MetaStateDefinition(code="draft", label="草稿", category="initial", seq=1),
            MetaStateDefinition(code="confirmed", label="已确认", seq=2),
        ],
    )
    obj.document_profile = profile
    return obj


@pytest.fixture(autouse=True)
def temp_registry():
    """保存 / 恢复全局 registry，避免污染其他测试。"""
    saved = dict(registry._objects)
    try:
        yield
    finally:
        registry._objects = saved


def test_derive_default_state_policy():
    registry.register(_inv_obj("inv_doc", MetaDocumentProfile(
        number_field="order_no",
        state_field="status",
        posting_state="confirmed",
        snapshot_fields=["amount"],
    )))
    derived = derive_default_state_policy("inv_doc")
    assert derived == {"confirmed": {"readonly": ["order_no", "amount"]}}


def test_derive_default_state_policy_without_posting_state():
    registry.register(_inv_obj("inv_plain", MetaDocumentProfile(
        number_field="order_no",
        snapshot_fields=["amount"],
    )))
    assert derive_default_state_policy("inv_plain") == {}


def test_derive_default_state_policy_unknown_object():
    assert derive_default_state_policy("not_registered_at_all") == {}


def test_derive_deletability():
    registry.register(_inv_obj("inv_del", MetaDocumentProfile(
        number_field="order_no", posting_state="confirmed",
    )))
    assert derive_deletability("inv_del", "draft") is True
    assert derive_deletability("inv_del", "confirmed") is False
    # 未声明对象恒可删（不猜业务）
    assert derive_deletability("not_registered_at_all", "confirmed") is True


def test_engine_uses_derived_policy_when_no_matrix():
    obj = _inv_obj("inv_engine", MetaDocumentProfile(
        number_field="order_no",
        state_field="status",
        posting_state="confirmed",
        snapshot_fields=["amount"],
    ))
    registry.register(obj)
    engine = FieldPolicyEngine(obj)
    ctx = PolicyContext(row={"status": "confirmed"}, state="confirmed", action="update")
    assert engine.is_field_editable("order_no", ctx) is False
    assert engine.is_field_editable("amount", ctx) is False
    # 未在推导集合中的字段仍可编辑
    assert engine.is_field_editable("remark", ctx) is True


def test_engine_no_profile_keeps_legacy_behavior():
    obj = _inv_obj("inv_legacy", None)
    registry.register(obj)
    engine = FieldPolicyEngine(obj)
    ctx = PolicyContext(row={"status": "confirmed"}, state="confirmed", action="update")
    assert engine.is_field_editable("order_no", ctx) is True


# ===========================================================================
# ② 单据取号唯一入口（解析序列 / 幂等 / 失败策略 / 租户隔离）
# ===========================================================================

def _number_ds(with_sequence=True, tenants=None):
    conn = build_db()
    conn.execute(
        'CREATE TABLE IF NOT EXISTS type_definitions '
        '(id INTEGER PRIMARY KEY, number_sequence_id INTEGER, '
        'scope_bo TEXT, level TEXT)')
    conn.execute(
        'CREATE TABLE IF NOT EXISTS number_sequences '
        '(id INTEGER PRIMARY KEY, code TEXT, pattern TEXT, '
        'scope_fields TEXT, date_field TEXT, start_value INTEGER, '
        'on_exhaust TEXT)')
    if tenants is not None:
        conn.execute('ALTER TABLE number_sequences '
                     'ADD COLUMN tenant_id INTEGER NOT NULL DEFAULT 1')
        for tenant_id in tenants:
            conn.execute(
                'INSERT INTO number_sequences '
                '(code, pattern, scope_fields, date_field, start_value, '
                'on_exhaust, status, tenant_id) VALUES '
                "('TRS', 'TS-{SEQ:4}', '', 'ship_date', 1, 'error', 'active', ?)",
                [tenant_id])
        conn.commit()
        reset_tenant_column_cache()
        return MemDS(conn)
    if with_sequence:
        conn.execute('INSERT INTO type_definitions '
                     '(id, number_sequence_id) VALUES (1, 11)')
        conn.execute(
            'INSERT INTO number_sequences '
            '(id, code, pattern, scope_fields, date_field, start_value, '
            'on_exhaust) VALUES '
            "(11, 'TO', 'TO-{SEQ:4}', '', 'transfer_date', 1, 'error')")
    conn.commit()
    return MemDS(conn)


def test_allocate_is_idempotent_when_number_present():
    service = DocumentNumberService(_number_ds(with_sequence=False))
    assert service.allocate_for(
        'transfer_order', {'transfer_order_no': 'TO-1'}, required=True) is None


def test_allocate_uses_type_sequence():
    number = DocumentNumberService(_number_ds()).allocate_for(
        'transfer_order',
        {'document_type_id': 1, 'transfer_date': '2026-11-06'})
    assert number.startswith('TO-')


def test_missing_sequence_is_silent_by_default():
    service = DocumentNumberService(_number_ds(with_sequence=False))
    assert service.allocate_for(
        'transfer_order',
        {'document_type_id': 9, 'transfer_date': '2026-11-06'}) is None


def test_missing_sequence_raises_when_required():
    service = DocumentNumberService(_number_ds(with_sequence=False))
    with pytest.raises(DocumentNumberError) as exc:
        service.allocate_for(
            'transfer_order',
            {'document_type_id': 9, 'transfer_date': '2026-11-06'},
            required=True)
    assert exc.value.rule == 'NUMBER_SEQUENCE_UNAVAILABLE'
    assert exc.value.field_name == 'transfer_order_no'


def test_missing_date_never_hits_sequence():
    service = DocumentNumberService(_number_ds())
    assert service.allocate_for('transfer_order', {'document_type_id': 1}) is None


def test_shipment_falls_back_to_sequence_code():
    ds = _number_ds(with_sequence=False)
    ds.execute(
        'INSERT INTO number_sequences '
        '(id, code, pattern, scope_fields, date_field, start_value, '
        'on_exhaust) VALUES '
        "(21, 'TRS', 'TS-{SEQ:4}', '', 'ship_date', 1, 'error')")
    ds.commit()
    number = DocumentNumberService(ds).allocate_for(
        'transfer_shipment', {'ship_date': '2026-11-06'}, required=True)
    assert number.startswith('TS-')


def test_unknown_object_raises():
    with pytest.raises(DocumentNumberError):
        DocumentNumberService(_number_ds()).allocate_for('no_such_doc', {})


def test_sequence_counters_are_isolated_per_tenant():
    service = DocumentNumberService(_number_ds(tenants=(1, 2)))

    with tenant_scope(2):
        first = service.allocate_for(
            'transfer_shipment', {'ship_date': '2026-11-06'}, required=True)
        second = service.allocate_for(
            'transfer_shipment', {'ship_date': '2026-11-06'}, required=True)

    with tenant_scope(1):
        other = service.allocate_for(
            'transfer_shipment', {'ship_date': '2026-11-06'}, required=True)

    assert first == 'TS-0001'
    assert second == 'TS-0002'
    assert other == 'TS-0001'


def test_external_number_uniqueness_is_tenant_scoped():
    ds = _number_ds(tenants=(1, 2))
    ds.execute('CREATE TABLE demo_docs '
               '(id INTEGER PRIMARY KEY, doc_no TEXT, '
               'tenant_id INTEGER NOT NULL DEFAULT 1)')
    ds.execute("INSERT INTO demo_docs (id, doc_no, tenant_id) "
               "VALUES (1, 'TS-0001', 1)")
    ds.commit()
    reset_tenant_column_cache()

    # [P7-B2] 判定源统一为 `tenancy.is_tenant_scoped`（未登记表=参与隔离），
    # 未登记的 demo_docs 默认即租户表，无需再补 `TENANT_SCOPED_TABLES`。
    service = DocumentNumberService(ds)
    config = {'no_field': 'doc_no'}

    with tenant_scope(1):
        with pytest.raises(DocumentNumberError) as excinfo:
            service._assert_unique('demo_docs', 'doc_no', 'TS-0001', None, config)
        assert excinfo.value.rule == 'NUMBER_DUPLICATE'

    with tenant_scope(2):
        service._assert_unique('demo_docs', 'doc_no', 'TS-0001', None, config)


# ===========================================================================
# ③ 过账时点强制快照（纯函数 + 临时 SQLite）
# ===========================================================================

DDL = {
    "posting_order": """
        CREATE TABLE IF NOT EXISTS posting_order (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_no TEXT,
            status TEXT,
            revision_no INTEGER DEFAULT 1
        )
    """,
    REVISIONS_TABLE: """
        CREATE TABLE IF NOT EXISTS document_revisions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            object_type TEXT NOT NULL,
            object_id TEXT NOT NULL,
            revision_no INTEGER NOT NULL,
            snapshot TEXT,
            change_request_id TEXT,
            reason_code TEXT,
            change_set_id TEXT,
            created_by TEXT,
            created_at TEXT
        )
    """,
    CHANGES_TABLE: """
        CREATE TABLE IF NOT EXISTS document_revision_changes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            revision_id INTEGER NOT NULL,
            line_key TEXT,
            field_name TEXT NOT NULL,
            old_value TEXT,
            new_value TEXT
        )
    """,
}


def _rev_obj(with_profile=True):
    obj = MetaObject(
        id="posting_order",
        name="过账单据",
        table_name="posting_order",
        fields=[
            MetaField(id="id", name="ID", field_type=FieldType.INTEGER,
                      db_column="id", required=True),
            MetaField(id="order_no", name="单号", field_type=FieldType.STRING,
                      db_column="order_no"),
            MetaField(id="status", name="状态", field_type=FieldType.STRING,
                      db_column="status"),
            MetaField(id="revision_no", name="版本号", field_type=FieldType.INTEGER,
                      db_column="revision_no"),
        ],
    )
    obj.document_profile = (
        MetaDocumentProfile(
            number_field="order_no",
            state_field="status",
            posting_state="confirmed",
            snapshot_fields=["order_no"],
        ) if with_profile else None
    )
    return obj


def test_posting_entry_detected():
    obj = _rev_obj()
    assert _document_posting_entry(obj, {"status": "draft"}, {"status": "confirmed"}) is True


def test_non_entry_not_detected():
    obj = _rev_obj()
    # 已在过账态 → 不是「跨入」
    assert _document_posting_entry(obj, {"status": "confirmed"}, {"status": "confirmed"}) is False
    # 离开过账态 → 不是「跨入」
    assert _document_posting_entry(obj, {"status": "confirmed"}, {"status": "closed"}) is False
    # 普通状态变化 → 不是「跨入」
    assert _document_posting_entry(obj, {"status": "draft"}, {"status": "submitted"}) is False


def test_no_profile_returns_false():
    obj = _rev_obj(with_profile=False)
    assert _document_posting_entry(obj, {"status": "draft"}, {"status": "confirmed"}) is False


@pytest.fixture
def ds(tmp_path):
    from meta.tests import test_db_support as _tds
    data_source = _tds.new_compat_conn()
    for name, ddl in DDL.items():
        data_source.execute(ddl)
        register_table_name(name)
    yield data_source
    data_source.disconnect()


def test_forced_record_writes_revision_without_policy(ds):
    obj = _rev_obj()
    row_id = ds.insert("posting_order", {
        "order_no": "PO-1", "status": "confirmed", "revision_no": 1,
    })

    with ds.transaction():
        result = record(
            ds, obj, row_id,
            before={"status": "draft"},
            after={"status": "confirmed", "order_no": "PO-1"},
            changed_fields=[],
            revision_no=2,
            reason_code="POST",
            forced=True,
        )

    assert result == 2
    rows = ds.find(REVISIONS_TABLE, {
        "object_type": "posting_order", "object_id": str(row_id),
    })
    assert len(rows) == 1
    assert rows[0]["revision_no"] == 2
    assert rows[0]["reason_code"] == "POST"
    snapshot = json.loads(rows[0]["snapshot"])
    assert snapshot["header"]["status"] == "confirmed"
    assert snapshot["header"]["order_no"] == "PO-1"


def test_non_forced_record_is_noop_without_policy(ds):
    obj = _rev_obj()
    row_id = ds.insert("posting_order", {
        "order_no": "PO-2", "status": "confirmed", "revision_no": 1,
    })

    with ds.transaction():
        result = record(
            ds, obj, row_id,
            before={"status": "draft"},
            after={"status": "confirmed"},
            changed_fields=[],
            revision_no=2,
            reason_code="POST",
            forced=False,
        )

    assert result == 2
    assert ds.find(REVISIONS_TABLE, {"object_type": "posting_order"}) == []


# ===========================================================================
# ④ document: 六件套声明解析与校验（纯元数据层，不依赖 DB）
# ===========================================================================

def _base(**overrides):
    data = {
        "id": "doc_po_test",
        "name": "单据测试",
        "table_name": "doc_po_test",
        "fields": [
            {"id": "order_no", "name": "单号", "type": "string"},
            {"id": "order_date", "name": "单据日期", "type": "date"},
            {"id": "status", "name": "状态", "type": "string"},
            {"id": "document_type_id", "name": "单据类型", "type": "integer"},
            {"id": "amount", "name": "金额", "type": "number"},
        ],
        "rules": [{
            "id": "doc_confirm", "name": "确认", "type": "state_transition",
            "state_field": "status", "from_states": ["draft"], "to_state": "confirmed",
        }],
        "states": [
            {"code": "draft", "label": "草稿", "category": "initial", "seq": 1},
            {"code": "confirmed", "label": "已确认", "category": "normal", "seq": 2},
        ],
    }
    data.update(overrides)
    return data


def test_parse_valid_document_profile():
    obj = parse_meta_object(_base(document={
        "number_field": "order_no",
        "business_date_field": "order_date",
        "state_field": "status",
        "posting_state": "confirmed",
        "document_type_field": "document_type_id",
        "snapshot_fields": ["order_no", "amount"],
    }))
    profile = obj.document_profile
    assert profile is not None
    assert profile.number_field == "order_no"
    assert profile.business_date_field == "order_date"
    assert profile.state_field == "status"
    assert profile.posting_state == "confirmed"
    assert profile.document_type_field == "document_type_id"
    assert profile.snapshot_fields == ["order_no", "amount"]


def test_no_document_section_returns_none():
    obj = parse_meta_object(_base())
    assert obj.document_profile is None


def test_unknown_number_field_fails_fast():
    with pytest.raises(ValueError, match=r"\[S7\].*number_field"):
        parse_meta_object(_base(document={"number_field": "ghost_no"}))


def test_posting_state_without_states_fails_fast():
    data = _base(document={"posting_state": "confirmed"})
    data.pop("states")
    data["rules"] = []
    with pytest.raises(ValueError, match=r"\[S7\].*未声明 states"):
        parse_meta_object(data)


def test_posting_state_outside_catalog_fails_fast():
    with pytest.raises(ValueError, match=r"\[S7\].*不在 states 中"):
        parse_meta_object(_base(document={"posting_state": "ghost_state"}))


def test_unknown_snapshot_field_fails_fast():
    obj = parse_meta_object(_base(document={"snapshot_fields": ["ghost_field"]}))
    with pytest.raises(ValueError, match=r"\[S7\].*snapshot_fields"):
        validate_document_profiles([obj])


def test_line_object_must_exist():
    parent = parse_meta_object(_base(document={
        "line_object": "ghost_line",
        "line_parent_field": "order_id",
    }))
    with pytest.raises(ValueError, match=r"\[S7\].*line_object"):
        validate_document_profiles([parent])


def test_line_parent_field_must_exist_on_child():
    parent = parse_meta_object(_base(document={
        "line_object": "doc_po_line",
        "line_parent_field": "ghost_parent",
    }))
    child = parse_meta_object({
        "id": "doc_po_line",
        "name": "单据行",
        "table_name": "doc_po_line",
        "fields": [
            {"id": "order_id", "name": "父单", "type": "integer"},
            {"id": "line_no", "name": "行号", "type": "integer"},
        ],
    })
    with pytest.raises(ValueError, match=r"\[S7\].*line_parent_field"):
        validate_document_profiles([parent, child])


def test_line_object_resolves_when_loaded():
    parent = parse_meta_object(_base(document={
        "line_object": "doc_po_line",
        "line_parent_field": "order_id",
        "line_sequence_field": "line_no",
    }))
    child = parse_meta_object({
        "id": "doc_po_line",
        "name": "单据行",
        "table_name": "doc_po_line",
        "fields": [
            {"id": "order_id", "name": "父单", "type": "integer"},
            {"id": "line_no", "name": "行号", "type": "integer"},
        ],
    })
    assert validate_document_profiles([parent, child]) is None


def test_purchase_order_pilot_declared():
    """试点对象 purchase_order 的真实 document: 声明可解析。

    document_type_id 由 document_type_aspect 提供，故走 load_yaml_file（含切面合并）。
    """
    schema_dir = Path(__file__).resolve().parents[3] / "schemas"
    path = schema_dir / "purchase_order.yaml"
    obj = load_yaml_file(
        str(path),
        shared_props=parse_shared_properties(str(schema_dir)),
        aspects_defs=parse_aspects_yaml(str(schema_dir)),
    )

    profile = obj.document_profile
    assert profile is not None
    assert profile.number_field == "order_no"
    assert profile.business_date_field == "order_date"
    assert profile.state_field == "status"
    assert profile.posting_state == "confirmed"
    assert profile.document_type_field == "document_type_id"
    assert profile.line_object == "purchase_order_line"
    assert profile.line_parent_field == "order_id"
    assert profile.line_sequence_field == "line_no"
    assert "exchange_rate" in profile.snapshot_fields


@pytest.mark.parametrize("object_file, expected_number", [
    ("sales_order.yaml", "order_no"),
    ("receipt.yaml", "receipt_no"),
    ("work_order.yaml", "work_order_no"),
])
def test_other_documents_declared(object_file, expected_number):
    """T8.5 抽查：其余事实单据的 document: 声明可正常加载。"""
    schema_dir = Path(__file__).resolve().parents[3] / "schemas"
    obj = load_yaml_file(
        str(schema_dir / object_file),
        shared_props=parse_shared_properties(str(schema_dir)),
        aspects_defs=parse_aspects_yaml(str(schema_dir)),
    )
    assert obj.document_profile is not None
    assert obj.document_profile.number_field == expected_number
    assert obj.document_profile.state_field == "status"


# ── [P1 2026-11-06] 取号绑定元数据化（document.numbering） ──────────────

def test_numbering_block_parsed():
    obj = parse_meta_object(_base(document={
        "number_field": "order_no",
        "business_date_field": "order_date",
        "numbering": {"scope_bo": "doc_po_test", "fallback_sequence_code": "TST"},
    }))
    assert obj.document_profile.numbering == {
        "scope_bo": "doc_po_test", "fallback_sequence_code": "TST"}


def test_numbering_must_be_mapping():
    with pytest.raises(ValueError) as exc:
        parse_meta_object(_base(document={
            "number_field": "order_no",
            "business_date_field": "order_date",
            "numbering": "TST",
        }))
    assert "numbering 必须是映射" in str(exc.value)


def test_transfer_shipment_declares_scope_numbering():
    """调拨发货单无 document_type 维度，靠 scope_bo + 序列 code 兜底。"""
    schema_dir = Path(__file__).resolve().parents[3] / "schemas"
    obj = load_yaml_file(
        str(schema_dir / "transfer_shipment.yaml"),
        shared_props=parse_shared_properties(str(schema_dir)),
        aspects_defs=parse_aspects_yaml(str(schema_dir)),
    )
    profile = obj.document_profile
    assert profile.number_field == "shipment_no"
    assert profile.numbering.get("scope_bo") == "transfer_shipment"
    assert profile.numbering.get("fallback_sequence_code") == "TRS"


def _register(meta_object):
    from meta.core.models import registry
    registry.register(meta_object)
    return meta_object


def test_resolve_numbering_prefers_metadata():
    from meta.core.models import MetaDocumentProfile, MetaObject
    from meta.services.document_number_service import resolve_document_numbering

    obj = _register(MetaObject(
        id="p1_doc_scope", name="P1单据", table_name="p1_doc_scope",
        document_profile=MetaDocumentProfile(
            number_field="biz_no", business_date_field="biz_date",
            numbering={"scope_bo": "p1_doc_scope",
                       "fallback_sequence_code": "P1S"}),
    ))
    try:
        config = resolve_document_numbering("p1_doc_scope")
    finally:
        from meta.core.models import registry
        registry.unregister(obj.id)

    assert config == {
        "no_field": "biz_no", "date_field": "biz_date",
        "scope_bo": "p1_doc_scope", "fallback_sequence_code": "P1S"}


def test_resolve_numbering_defaults_type_table():
    from meta.core.models import MetaDocumentProfile, MetaObject, registry
    from meta.services.document_number_service import resolve_document_numbering

    obj = _register(MetaObject(
        id="p1_doc_type", name="P1单据", table_name="p1_doc_type",
        document_profile=MetaDocumentProfile(
            number_field="doc_no", business_date_field="doc_date"),
    ))
    try:
        config = resolve_document_numbering("p1_doc_type")
    finally:
        registry.unregister(obj.id)

    assert config["no_field"] == "doc_no"
    assert config["date_field"] == "doc_date"
    assert config["type_table"] == "type_definitions"
    assert "scope_bo" not in config


def test_resolve_numbering_falls_back_to_legacy_table():
    """未声明 document: 的对象回落 NUMBERING（存量兼容）。"""
    from meta.services.document_number_service import resolve_document_numbering

    assert resolve_document_numbering("transfer_order")["no_field"] == \
        "transfer_order_no"
    assert resolve_document_numbering("no_such_object") is None


# ── [C7 2026-11-21] document profile 字段级消费（TP-14） ─────────────────

def test_parse_reversal_profile():
    """document.reversal_profile 可解析（声明面到位）。"""
    obj = parse_meta_object(_base(document={
        "number_field": "order_no",
        "business_date_field": "order_date",
        "reversal_profile": "receipt",
    }))
    assert obj.document_profile.reversal_profile == "receipt"


def test_reversal_profile_selects_orchestrator_strategy():
    """reversal_profile 声明 → 冲销编排按声明档位选择策略。"""
    from meta.core.models import MetaDocumentProfile, MetaObject, registry
    from meta.core.reversal_orchestrator import resolve_mode, resolve_profile

    obj = _register(MetaObject(
        id="tp14_rev_decl", name="冲销声明", table_name="tp14_rev_decl",
        document_profile=MetaDocumentProfile(
            number_field="doc_no", reversal_profile="shipment"),
    ))
    try:
        assert resolve_profile("tp14_rev_decl")["mode"] == "counter"
        assert resolve_mode("tp14_rev_decl") == "counter"
    finally:
        registry.unregister(obj.id)


def test_reversal_profile_unknown_fails_closed():
    """声明了未注册的档位 → 直接报错，不做隐式兜底（TP-18 起带可用档位）。"""
    from meta.core.models import MetaDocumentProfile, MetaObject, registry
    from meta.core.reversal_orchestrator import resolve_profile

    obj = _register(MetaObject(
        id="tp14_rev_bad", name="冲销声明", table_name="tp14_rev_bad",
        document_profile=MetaDocumentProfile(reversal_profile="ghost_profile"),
    ))
    try:
        with pytest.raises(ValueError) as exc:
            resolve_profile("tp14_rev_bad")
        assert "ghost_profile" in str(exc.value)
        assert "可用档位" in str(exc.value)
    finally:
        registry.unregister(obj.id)


def test_snapshot_fields_feed_readonly_fields():
    """snapshot_fields + number_field → document_invariants.readonly_fields。"""
    from meta.core.models import MetaDocumentProfile, MetaObject, registry
    from meta.services.document_invariants import (
        derive_default_state_policy,
        readonly_fields,
    )

    obj = _register(MetaObject(
        id="tp14_snapshot", name="快照单据", table_name="tp14_snapshot",
        document_profile=MetaDocumentProfile(
            number_field="doc_no", posting_state="posted",
            snapshot_fields=["doc_no", "amount", "partner_id"]),
    ))
    try:
        assert readonly_fields("tp14_snapshot") == \
            ["doc_no", "amount", "partner_id"]
        assert derive_default_state_policy("tp14_snapshot") == {
            "posted": {"readonly": ["doc_no", "amount", "partner_id"]}}
    finally:
        registry.unregister(obj.id)


def test_receipt_declares_reversal_profile(monkeypatch):
    """迁移样例：receipt.yaml 通过 document.reversal_profile 接通冲销档位。"""
    schema_dir = Path(__file__).resolve().parents[3] / "schemas"
    obj = load_yaml_file(
        str(schema_dir / "receipt.yaml"),
        shared_props=parse_shared_properties(str(schema_dir)),
        aspects_defs=parse_aspects_yaml(str(schema_dir)),
    )
    assert obj.document_profile.reversal_profile == "receipt"

    import meta.core.reversal_orchestrator as orchestrator
    monkeypatch.setattr(orchestrator, "_load_schema", lambda _id: obj)
    assert orchestrator.resolve_profile("receipt")["mode"] == "red_reverse"


# ── [C7 加固 2026-11-21] reversal_profile 加载期校验与错误语义（TP-18） ─────

def test_reversal_profile_typo_fails_at_load_with_suggestion(monkeypatch):
    """拼错的档位在加载期失败，错误信息给出近似候选。"""
    monkeypatch.setenv("METADATA_CONTRACT", "enforce")
    with pytest.raises(ValueError) as exc:
        parse_meta_object(_base(document={"reversal_profile": "reciept"}))
    message = str(exc.value)
    assert "document.reversal_profile" in message
    assert "是否想写" in message
    assert "receipt" in message


def test_custom_reversal_profile_passes_load(monkeypatch):
    """本文件顶层自定义 reversal_profiles 的档位可通过加载期校验。"""
    monkeypatch.setenv("METADATA_CONTRACT", "enforce")
    obj = parse_meta_object(_base(
        reversal_profiles={"site_transfer": {"mode": "counter"}},
        document={"reversal_profile": "site_transfer"},
    ))
    assert obj.document_profile.reversal_profile == "site_transfer"


def test_reversal_profile_typo_warn_mode_does_not_block(monkeypatch):
    """默认 warn 模式只告警，不阻断加载（保留降级回滚通道）。"""
    monkeypatch.delenv("METADATA_CONTRACT", raising=False)
    obj = parse_meta_object(_base(document={"reversal_profile": "reciept"}))
    assert obj.document_profile.reversal_profile == "reciept"


def test_resolve_profile_undeclared_object_gives_readable_error():
    """未声明档位且对象名不在档位表 → 可读错误（带对象名与可用档位）。

    注：transfer_order 自 TP-23 起已登记平台档位，故改用未登记对象名。
    """
    from meta.core.reversal_orchestrator import resolve_profile

    with pytest.raises(ValueError) as exc:
        resolve_profile("demo_unregistered_doc")
    message = str(exc.value)
    assert "demo_unregistered_doc" in message
    assert "未声明 document.reversal_profile" in message
    assert "可用档位" in message