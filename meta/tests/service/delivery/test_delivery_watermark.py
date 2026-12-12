# -*- coding: utf-8 -*-
"""分发水位只读推导（MDM-P1 2026-11-22）。

覆盖：
1. 无 version 对象 → ``version_unsupported``（不报错、不伪造）；
2. 水位 = ``delivered + outbound`` 投递行的最大业务 version；
3. 更高版本未投递 → ``blocking_count`` / ``blocking_ids``，水位不前进；
4. 对象身份经 ``change_events.object_id`` 回指（不支持时返回空）；
5. API：参数校验、404、JSON 结构、CSV 导出。
"""

import os
import sys
from types import SimpleNamespace

from flask import Flask

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
sys.path.insert(0, PROJECT_ROOT)

from meta.api import master_data_api
from meta.core import delivery_watermark
from meta.core.delivery_watermark import WatermarkResult, resolve_watermark
from meta.core.models import (
    FieldStorage,
    FieldType,
    MetaField,
    MetaObject,
)


def _field(field_id, field_type=FieldType.INTEGER):
    return MetaField(
        id=field_id,
        name=field_id,
        field_type=field_type,
        db_column=field_id,
        storage=FieldStorage.STORED,
    )


def _object_with_version(version_field='version', with_version=True):
    fields = [_field('id')]
    if with_version:
        fields.append(_field(version_field))
    obj = MetaObject(
        id='sales_order', name='销售订单', table_name='sales_orders',
        fields=fields,
    )
    obj.document_profile = SimpleNamespace(version_field=version_field)
    return obj


def _object_without_version():
    obj = MetaObject(
        id='item_xref', name='物料伙伴对照', table_name='item_xrefs',
        fields=[_field('id'), _field('part_no', FieldType.STRING)],
    )
    obj.document_profile = None
    return obj


class _ScriptedDS:
    """按 SQL 片段返回固定行；记录所有查询。"""

    def __init__(self, mapping=None):
        self.mapping = mapping or {}
        self.calls = []

    def query(self, sql, params=()):
        self.calls.append((sql, params))
        for token, rows in self.mapping.items():
            if token in sql:
                return rows
        return []


_DELIVERED_ROWS = [
    {'delivered_at': '2026-11-20T09:00:00', 'version': 3},
    {'delivered_at': '2026-11-21T10:00:00', 'version': 7},
]


# ─── 核心推导 ───────────────────────────────────────────────────────────

class TestResolveWatermark:

    def test_object_without_version_returns_unsupported(self):
        ds = _ScriptedDS()
        result = resolve_watermark(
            'item_xref', 4, meta_obj=_object_without_version(), data_source=ds)
        assert result.status == delivery_watermark.STATUS_VERSION_UNSUPPORTED
        assert result.synced_version is None
        assert ds.calls == []

    def test_synced_version_is_max_delivered_version(self):
        ds = _ScriptedDS({
            'FROM notification_deliveries': _DELIVERED_ROWS,
            'COUNT(*)': [{'n': 2}],
            'ORDER BY': [{'id': 9, 'version': 8}, {'id': 10, 'version': 9}],
        })
        result = resolve_watermark(
            'sales_order', 4, meta_obj=_object_with_version(), data_source=ds)

        assert result.status == delivery_watermark.STATUS_OK
        assert result.synced_version == 7
        assert result.last_delivered_at == '2026-11-21T10:00:00'
        assert result.blocking_count == 2
        assert result.blocking_ids == [9, 10]
        assert result.blocking_rows[0] == {'id': 9, 'version': 8}

    def test_query_only_counts_outbound_delivered_for_connection(self):
        ds = _ScriptedDS({'FROM notification_deliveries': _DELIVERED_ROWS})
        resolve_watermark(
            'sales_order', 4, meta_obj=_object_with_version(), data_source=ds)

        delivered_sql, params = ds.calls[0]
        assert "d.status = 'delivered'" in delivered_sql
        assert "d.direction = 'outbound'" in delivered_sql
        assert 'd.connection_id = ?' in delivered_sql
        assert 'e.object_type = ?' in delivered_sql
        # 对象身份经 change_events.object_id 回指，而非 d.source_id
        assert 'e.object_id' in delivered_sql
        assert params == [4, 'sales_order']

    def test_no_delivery_blocks_all_nonzero_versions(self):
        ds = _ScriptedDS({
            'FROM notification_deliveries': [],
            'COUNT(*)': [{'n': 3}],
        })
        result = resolve_watermark(
            'sales_order', 4, meta_obj=_object_with_version(), data_source=ds)

        assert result.synced_version is None
        assert result.blocking_count == 3
        count_sql, count_params = ds.calls[1]
        assert 'COUNT(*)' in count_sql
        assert count_params == [0]

    def test_unknown_object_returns_object_unknown(self, monkeypatch):
        monkeypatch.setattr(delivery_watermark, '_registry_get', lambda _: None)
        result = resolve_watermark('missing', 4, data_source=_ScriptedDS())
        assert result.status == delivery_watermark.STATUS_OBJECT_UNKNOWN

    def test_custom_version_field_from_document_profile(self):
        ds = _ScriptedDS({
            'FROM notification_deliveries': [{'version': 2}],
        })
        result = resolve_watermark(
            'sales_order', 4,
            meta_obj=_object_with_version('sync_version'), data_source=ds)
        assert result.synced_version == 2
        assert 'b.sync_version AS version' in ds.calls[0][0]


# ─── API ────────────────────────────────────────────────────────────────

def _view(func):
    while hasattr(func, '__wrapped__'):
        func = func.__wrapped__
    return func


def _call(func, path):
    app = Flask(__name__)
    with app.test_request_context(path):
        payload = _view(func)()
    if isinstance(payload, tuple):
        response, status = payload
    else:
        response, status = payload, 200
    return response, status


class TestWatermarkApi:

    def test_missing_object_type_returns_400(self):
        response, status = _call(
            master_data_api.get_watermark,
            '/api/v2/master-data/watermark?connection_id=4')
        assert status == 400
        assert response.get_json()['error_code'] == 'INVALID_ARGUMENT'

    def test_invalid_connection_id_returns_400(self):
        response, status = _call(
            master_data_api.get_watermark,
            '/api/v2/master-data/watermark?object_type=sales_order&connection_id=x')
        assert status == 400

    def test_unknown_object_returns_404(self, monkeypatch):
        monkeypatch.setattr(
            delivery_watermark, 'resolve_watermark',
            lambda object_type, connection_id: WatermarkResult(
                object_type, connection_id,
                status=delivery_watermark.STATUS_OBJECT_UNKNOWN))
        response, status = _call(
            master_data_api.get_watermark,
            '/api/v2/master-data/watermark?object_type=missing&connection_id=4')
        assert status == 404
        assert response.get_json()['success'] is False

    def test_ok_response_contains_contract_fields(self, monkeypatch):
        monkeypatch.setattr(
            delivery_watermark, 'resolve_watermark',
            lambda object_type, connection_id: WatermarkResult(
                object_type, connection_id, synced_version=7,
                last_delivered_at='2026-11-21T10:00:00',
                blocking_count=1, blocking_ids=[9]))
        response, status = _call(
            master_data_api.get_watermark,
            '/api/v2/master-data/watermark?object_type=sales_order&connection_id=4')

        assert status == 200
        data = response.get_json()['data']
        assert data == {
            'object_type': 'sales_order',
            'connection_id': 4,
            'status': 'ok',
            'synced_version': 7,
            'last_delivered_at': '2026-11-21T10:00:00',
            'blocking_count': 1,
            'blocking_ids': [9],
        }

    def test_export_csv_contains_summary_and_blocking_rows(self, monkeypatch):
        monkeypatch.setattr(
            delivery_watermark, 'resolve_watermark',
            lambda object_type, connection_id: WatermarkResult(
                object_type, connection_id, synced_version=7,
                blocking_count=1, blocking_ids=[9],
                blocking_rows=[{'id': 9, 'version': 8}]))
        response, status = _call(
            master_data_api.export_watermark,
            '/api/v2/master-data/watermark/export?object_type=sales_order&connection_id=4')

        assert status == 200
        text = response.get_data(as_text=True)
        assert text.startswith('\ufeff')
        lines = [line for line in text.lstrip('\ufeff').splitlines() if line.strip()]
        assert lines[0].split(',') == list(master_data_api.CSV_HEADER)
        assert lines[1] == 'sales_order,4,ok,7,1,9,8'

    def test_export_without_blocking_emits_summary_row(self, monkeypatch):
        monkeypatch.setattr(
            delivery_watermark, 'resolve_watermark',
            lambda object_type, connection_id: WatermarkResult(
                object_type, connection_id, synced_version=5))
        response, _status = _call(
            master_data_api.export_watermark,
            '/api/v2/master-data/watermark/export?object_type=sales_order&connection_id=4')

        lines = [line for line in response.get_data(as_text=True).splitlines()
                 if line.strip()]
        assert lines[1] == 'sales_order,4,ok,5,0,,'
