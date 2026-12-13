# -*- coding: utf-8 -*-
"""新建前查重预览端点（MDM-P0 2026-11-22）。

覆盖：强键 block、弱键 warn、无命中 clear、未知字段 400、空 candidate 400、对象不存在 404。
"""

import os
import sys
import types

from flask import Flask

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
sys.path.insert(0, PROJECT_ROOT)

from meta.api.bo import actions as bo_actions
from meta.core.models import (
    FieldStorage,
    FieldType,
    MetaAlternativeKey,
    MetaField,
    MetaObject,
)
from meta.core.models_annotations import SemanticAnnotation


def _field(field_id):
    return MetaField(
        id=field_id,
        name=field_id,
        field_type=FieldType.STRING,
        db_column=field_id,
        semantics=SemanticAnnotation(meaning=field_id),
        storage=FieldStorage.STORED,
    )


def _item_xref_object():
    obj = MetaObject(
        id='item_xref',
        name='物料伙伴对照',
        table_name='item_xrefs',
        fields=[
            _field('id'), _field('item_id'), _field('partner_type'),
            _field('partner_id'), _field('part_no'),
        ],
    )
    obj.alternative_keys = [
        MetaAlternativeKey(
            id='item_partner_key',
            fields=['item_id', 'partner_type', 'partner_id'],
            unique=True,
            primary=True,
        ),
        MetaAlternativeKey(
            id='partner_part_no_key',
            fields=['partner_type', 'partner_id', 'part_no'],
            unique=False,
            lookup=True,
        ),
    ]
    return obj


class _FakeDS:
    def __init__(self, mapping=None):
        self.mapping = mapping or {}
        self.calls = []

    def query(self, sql, params=None):
        self.calls.append((sql, params))
        for token, rows in self.mapping.items():
            if token in sql:
                return rows
        return []


def _view():
    view = bo_actions.duplicate_check_bo
    return getattr(view, "__wrapped__", view)


def _call(monkeypatch, meta_obj, mapping, body):
    ds = _FakeDS(mapping)
    monkeypatch.setattr(
        bo_actions, 'registry',
        types.SimpleNamespace(get=lambda object_type: meta_obj),
    )
    monkeypatch.setattr(bo_actions, '_get_data_source', lambda: ds)

    app = Flask(__name__)
    object_type = meta_obj.id if meta_obj is not None else 'missing'
    with app.test_request_context(
            '/api/v2/bo/x/duplicate-check', method='POST', json=body):
        payload = _view()(object_type)

    if isinstance(payload, tuple):
        response, status = payload
    else:
        response, status = payload, 200
    return response.get_json(), status, ds


_CANDIDATE = {
    'item_id': 1,
    'partner_type': 'customer',
    'partner_id': 9,
    'part_no': 'C-01',
}


class TestDuplicateCheckApi:

    def test_strong_key_hit_blocks(self, monkeypatch):
        body, status, ds = _call(
            monkeypatch, _item_xref_object(),
            {'item_id = ?': [{'id': 7, 'uid': 'U-7'}]},
            {'candidate': _CANDIDATE},
        )
        assert status == 200
        assert body['data']['decision'] == 'block'
        assert body['data']['level'] == 'external'
        assert body['data']['overridable'] is True
        assert body['data']['override_permission'] == 'duplicate_override'
        assert body['data']['hits'][0]['key_type'] == 'strong'
        assert body['data']['hits'][0]['object_id'] == 7
        assert any('item_id = ?' in sql for sql, _ in ds.calls)

    def test_weak_key_hit_warns(self, monkeypatch):
        body, status, _ds = _call(
            monkeypatch, _item_xref_object(),
            {'part_no = ?': [{'id': 11, 'uid': None}]},
            {'candidate': _CANDIDATE},
        )
        assert status == 200
        assert body['data']['decision'] == 'warn'
        assert body['data']['level'] == 'weak'
        assert body['data']['hits'][0]['key_type'] == 'weak'

    def test_no_hit_clears(self, monkeypatch):
        body, status, _ds = _call(
            monkeypatch, _item_xref_object(), {}, {'candidate': _CANDIDATE})
        assert status == 200
        assert body['data']['decision'] == 'clear'
        assert body['data']['hits'] == []
        assert body['data']['overridable'] is False
        assert body['data']['override_permission'] is None

    def test_unknown_field_returns_400(self, monkeypatch):
        body, status, ds = _call(
            monkeypatch, _item_xref_object(), {},
            {'candidate': {'bogus_field': 'x'}},
        )
        assert status == 400
        assert body['error_code'] == 'duplicate_field_unknown'
        assert ds.calls == []

    def test_empty_candidate_returns_400(self, monkeypatch):
        body, status, _ds = _call(
            monkeypatch, _item_xref_object(), {}, {'candidate': {}})
        assert status == 400
        assert body['success'] is False

    def test_missing_object_returns_404(self, monkeypatch):
        body, status, _ds = _call(
            monkeypatch, None, {}, {'candidate': _CANDIDATE})
        assert status == 404
        assert body['success'] is False
