# -*- coding: utf-8 -*-
"""按键反查端点（spec-alternative-keys-lookup-2026-11-20）。

覆盖：单键/组合键命中、未命中、非法 key、缺值、个数不符、多命中 409、
fields 只缩窄、dim scope 拒绝、business_key 默认不开放反查。
"""

import os
import sys
import types

# ALLOW_RAW_SQL: 仅租户反查用例在 tmp_path 临时库建表/插种子数据，
# 用文件自身声明豁免 raw-SQL 守卫；不写进程级 env，避免 --all 同进程泄漏。

import pytest
from flask import Flask

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
sys.path.insert(0, PROJECT_ROOT)

from meta.api import bo_api
from meta.api.bo import actions as bo_actions
from meta.core.models import (
    FieldStorage, FieldType, ImportExportConfig, MetaAlternativeKey, MetaField, MetaObject,
)
from meta.core.models_annotations import SemanticAnnotation
from meta.tests import test_db_support as _tds


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


def _field(field_id, business_key=False):
    return MetaField(
        id=field_id,
        name=field_id,
        field_type=FieldType.STRING,
        db_column=field_id,
        semantics=SemanticAnnotation(business_key=business_key, meaning=field_id),
        storage=FieldStorage.STORED,
    )


def _item_object():
    obj = MetaObject(
        id="item", name="物料", table_name="items",
        fields=[_field("code", business_key=True), _field("barcode"), _field("name")],
    )
    obj.import_export = ImportExportConfig()
    obj.alternative_keys = [
        MetaAlternativeKey(id="code", fields=["code"], unique=True, lookup=True, primary=True),
        MetaAlternativeKey(id="barcode", fields=["barcode"], unique=True, lookup=True),
    ]
    return obj


def _composite_object():
    obj = MetaObject(
        id="ext", name="外部单", table_name="ext_docs",
        fields=[_field("external_system"), _field("external_no")],
    )
    obj.import_export = ImportExportConfig()
    obj.alternative_keys = [
        MetaAlternativeKey(id="external", fields=["external_system", "external_no"],
                           unique=True, lookup=True),
    ]
    return obj


class _Result:
    def __init__(self, success=True, data=None, message="对象不存在或无访问权限"):
        self.success = success
        self.data = data
        self.message = message


class _FakeBO:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def read(self, object_type, obj_id):
        self.calls.append((object_type, obj_id))
        return self.result


class _FakeDS:
    def __init__(self, rows):
        self.rows = rows
        self.queries = []

    def query(self, sql, params=None):
        self.queries.append((sql, params))
        return self.rows


class _EchoBO:
    """按 id 回读（模拟租户内读取）。"""

    def read(self, object_type, obj_id):
        return _Result(True, {"id": obj_id, "code": "P1"})


def _json_status(response):
    if isinstance(response, tuple):
        return response[0].get_json(), response[1]
    return response.get_json(), response.status_code


def _view():
    view = bo_actions.lookup_bo_by_alternative_key
    return getattr(view, "__wrapped__", view)


def _call(monkeypatch, meta_obj, rows, query_string,
          read_success=True, record=None, deny=False):
    ds = _FakeDS(rows)
    fake_bo = _FakeBO(_Result(read_success, record if record is not None else {"id": 7}))
    # T13 拆分后路由实体位于 meta.api.bo.actions，补丁目标需同步
    monkeypatch.setattr(bo_actions, "registry",
                        types.SimpleNamespace(get=lambda object_type: meta_obj))
    monkeypatch.setattr(bo_actions, "_get_data_source", lambda: ds)
    monkeypatch.setattr(bo_actions, "_get_bo", lambda: fake_bo)
    monkeypatch.setattr(bo_actions, "mask_record", lambda object_type, data: dict(data))
    monkeypatch.setattr(bo_actions, "_check_single_bo_in_dim_scope",
                        lambda object_type, obj_id: deny)

    app = Flask(__name__)
    with app.test_request_context("/api/v2/bo/x/lookup", query_string=query_string):
        payload = _view()(meta_obj.id)
    if isinstance(payload, tuple):
        response, status = payload
    else:
        response, status = payload, 200
    return response.get_json(), status, ds, fake_bo


class TestLookupSingleKey:
    def test_code_hit_returns_record(self, monkeypatch):
        body, status, ds, fake_bo = _call(
            monkeypatch, _item_object(), [{"id": 7}], {"key": "code", "value": "ITEM-1"})
        assert status == 200
        assert body["data"]["id"] == 7
        assert body["data"]["key_id"] == "code"
        assert body["data"]["values"] == {"code": "ITEM-1"}
        assert body["data"]["record"]["id"] == 7
        assert "code = ?" in ds.queries[0][0]
        assert ds.queries[0][1] == ["ITEM-1"]
        assert fake_bo.calls == [("item", 7)]

    def test_barcode_is_lookup_enabled(self, monkeypatch):
        body, status, _ds, _bo = _call(
            monkeypatch, _item_object(), [{"id": 9}],
            {"key": "barcode", "value": "690123"})
        assert status == 200 and body["data"]["values"] == {"barcode": "690123"}

    def test_not_found_returns_404(self, monkeypatch):
        body, status, _ds, fake_bo = _call(
            monkeypatch, _item_object(), [], {"key": "code", "value": "NOPE"})
        assert status == 404
        assert body["success"] is False
        assert fake_bo.calls == []

    def test_unknown_key_returns_400(self, monkeypatch):
        body, status, _ds, _bo = _call(
            monkeypatch, _item_object(), [{"id": 1}],
            {"key": "order_no", "value": "X"})
        assert status == 400
        assert body["error_code"] == "alternative_key_unknown"

    def test_business_key_alone_is_not_lookup_enabled(self, monkeypatch):
        obj = MetaObject(id="user", name="用户", table_name="users",
                         fields=[_field("username", business_key=True)])
        obj.import_export = ImportExportConfig()
        body, status, _ds, _bo = _call(
            monkeypatch, obj, [{"id": 1}], {"key": "username", "value": "admin"})
        assert status == 400
        assert body["error_code"] == "alternative_key_unknown"

    def test_missing_value_returns_400(self, monkeypatch):
        body, status, _ds, _bo = _call(
            monkeypatch, _item_object(), [{"id": 1}], {"key": "code"})
        assert status == 400
        assert body["error_code"] == "lookup_invalid_value"

    def test_ambiguous_hit_returns_409(self, monkeypatch):
        body, status, _ds, _bo = _call(
            monkeypatch, _item_object(), [{"id": 1}, {"id": 2}],
            {"key": "code", "value": "DUP"})
        assert status == 409
        assert body["error_code"] == "lookup_ambiguous"

    def test_fields_only_narrow(self, monkeypatch):
        body, status, _ds, _bo = _call(
            monkeypatch, _item_object(), [{"id": 7}],
            {"key": "code", "value": "ITEM-1", "fields": "code"},
            record={"id": 7, "code": "ITEM-1", "name": "螺母"})
        assert status == 200
        assert set(body["data"]["record"]) == {"id", "code"}

    def test_dim_scope_deny_returns_404(self, monkeypatch):
        body, status, _ds, fake_bo = _call(
            monkeypatch, _item_object(), [{"id": 7}],
            {"key": "code", "value": "ITEM-1"}, deny=True)
        assert status == 404
        assert fake_bo.calls == []

    def test_read_failure_returns_404(self, monkeypatch):
        body, status, _ds, _bo = _call(
            monkeypatch, _item_object(), [{"id": 7}],
            {"key": "code", "value": "ITEM-1"}, read_success=False)
        assert status == 404


class TestLookupCompositeKey:
    def test_composite_hit_uses_all_columns(self, monkeypatch):
        body, status, ds, _bo = _call(
            monkeypatch, _composite_object(), [{"id": 3}],
            {"key": "external", "value": "SAP,PO-1"})
        assert status == 200
        assert body["data"]["values"] == {"external_system": "SAP", "external_no": "PO-1"}
        sql, params = ds.queries[0]
        assert "external_system = ?" in sql and "external_no = ?" in sql
        assert params == ["SAP", "PO-1"]

    def test_composite_missing_component_returns_400(self, monkeypatch):
        body, status, ds, _bo = _call(
            monkeypatch, _composite_object(), [{"id": 3}],
            {"key": "external", "value": "SAP"})
        assert status == 400
        assert body["error_code"] == "lookup_invalid_value"
        assert ds.queries == []


class TestRouteMatching:
    def test_lookup_literal_wins_over_path_obj_id(self):
        app = Flask(__name__)
        app.register_blueprint(bo_api.bo_bp)
        adapter = app.url_map.bind("localhost")
        endpoint, _args = adapter.match("/api/v2/bo/item/lookup", method="GET")
        assert endpoint == "bo_v2.lookup_bo_by_alternative_key"


class TestDeclaredSchemas:
    """真实 YAML 声明（A 组）经 registry 加载后可用于反查。"""

    def test_item_declares_code_only(self):
        """商品主数据重构（item-master I-35）后条码真源是 item_barcodes 子表，
        条码反查走 `/api/v1/items/resolve-barcode`（ItemBarcodeService），
        items.yaml 不再声明 barcode 替代键。"""
        from meta.core.business_key_resolver import resolve_lookup_keys
        from meta.core.models import registry

        obj = registry.get("item")
        if obj is None:
            pytest.skip("registry 未加载")
        key_ids = [group.key_id for group in resolve_lookup_keys(obj)]
        assert key_ids == ["code"]

    def test_party_declares_code(self):
        from meta.core.business_key_resolver import resolve_lookup_keys
        from meta.core.models import registry

        obj = registry.get("party")
        if obj is None:
            pytest.skip("registry 未加载")
        assert [group.key_id for group in resolve_lookup_keys(obj)] == ["code"]


def test_display_key_uses_primary_alternative_key(monkeypatch):
    """展示键（id → 业务键）与主键声明同源，不再只读 semantics.business_key。"""
    from meta.core.models import registry
    from meta.services.business_key_service import BusinessKeyService

    obj = registry.get('customer_invoice')
    if obj is None:
        pytest.skip('registry 未加载')

    class _Cursor:
        def fetchone(self):
            return ('INV-0001',)

    class _DS:
        def __init__(self):
            self.sql = ''

        def execute(self, sql, params):
            self.sql = sql
            return _Cursor()

    ds = _DS()
    value = BusinessKeyService(ds).id_to_business_key('customer_invoice', 1)
    assert value == 'INV-0001'
    assert 'invoice_no' in ds.sql


def test_lookup_is_tenant_scoped_under_enforce(monkeypatch, tmp_path):
    """TENANT_SQL_REWRITE=enforce 时反查 SQL 注入租户谓词。

    两个租户持有同 code 的记录，各自反查只能命中自己租户的 id；
    防止「跨租户同键 → 409/读到他人记录」。
    """
    from meta.core.datasource import get_data_source
    from meta.core.tenant_context import system_scope, tenant_scope
    from meta.core.tenant_sql_guard import reset_tenant_column_cache

    monkeypatch.setenv('TENANT_SQL_REWRITE', 'enforce')
    ds = _tds.new_compat_conn()
    with system_scope('test-setup'):
        ds.execute(
            "CREATE TABLE items (id INTEGER PRIMARY KEY, code TEXT, "
            "barcode TEXT, name TEXT, tenant_id INTEGER NOT NULL)")
        ds.execute("INSERT INTO items (id, code, tenant_id) VALUES (1, 'P1', 1)")
        ds.execute("INSERT INTO items (id, code, tenant_id) VALUES (2, 'P1', 2)")
        ds.commit()
    reset_tenant_column_cache()

    obj = _item_object()
    monkeypatch.setattr(bo_actions, 'registry',
                        types.SimpleNamespace(get=lambda object_type: obj))
    monkeypatch.setattr(bo_actions, '_get_data_source', lambda: ds)
    monkeypatch.setattr(bo_actions, '_get_bo', lambda: _EchoBO())
    monkeypatch.setattr(bo_actions, 'mask_record', lambda object_type, data: dict(data))
    monkeypatch.setattr(bo_actions, '_check_single_bo_in_dim_scope',
                        lambda object_type, obj_id: False)

    app = Flask(__name__)
    with app.test_request_context('/api/v2/bo/item/lookup',
                                  query_string='key=code&value=P1'):
        with tenant_scope(1):
            tenant_1 = _view()(obj.id)
        with tenant_scope(2):
            tenant_2 = _view()(obj.id)

    body_1, status_1 = _json_status(tenant_1)
    body_2, status_2 = _json_status(tenant_2)
    assert status_1 == 200
    assert body_1['data']['id'] == 1
    assert status_2 == 200
    assert body_2['data']['id'] == 2
