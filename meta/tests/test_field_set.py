# -*- coding: utf-8 -*-
"""FieldSet v1：声明 / 解析 / lint / API / 导出缩窄 / 打印候选缩窄。

覆盖 spec-fieldset-2026-11-20 的 6 条验收：
  1. 未声明对象零变化；2. 导出按 field_set 缩窄；3. 不可导出字段仍被拦截；
  4. 打印候选收窄；5. 查询 API 契约；6. lint 引用校验。
"""
import pytest
from flask import Flask

pytestmark = pytest.mark.unit

from meta.core.models import registry
from meta.core.models_enums import FieldStorage
from meta.core.yaml_loader import (
    get_yaml_schema_dir,
    parse_field_sets,
    register_from_directory,
)
from meta.services import print_template_service as print_svc
from meta.services.import_export_service import (
    FieldSetUnknownError,
    ImportExportService,
)
from meta.tools.lint_metamodel import lint_field_sets

BO = 'customer_invoice'
DECLARED = {'export_min', 'print_header'}


def setup_module(module):
    if not registry.list_objects():
        register_from_directory(get_yaml_schema_dir())


# ---------------------------------------------------------------- 解析（结构）

def test_parse_field_sets_valid():
    sets = parse_field_sets(
        [{'id': 'export_min', 'name': '最简导出', 'fields': ['a', 'b']}], 'demo')
    assert [s.id for s in sets] == ['export_min']
    assert sets[0].fields == ['a', 'b']
    assert sets[0].deprecated is False


def test_parse_field_sets_absent_is_empty():
    assert parse_field_sets(None, 'demo') == []
    assert parse_field_sets('', 'demo') == []


@pytest.mark.parametrize('raw, keyword', [
    ({'id': 'x'}, '必须是列表'),
    ([123], '必须是映射'),
    ([{'fields': ['a']}], '缺少 id'),
    ([{'id': 'x', 'fields': ['a']}, {'id': 'x', 'fields': ['b']}], '重复'),
    ([{'id': 'x', 'fields': []}], '非空列表'),
    ([{'id': 'x', 'fields': [42]}], '非法项'),
    ([{'id': 'x', 'fields': ['a', 'a']}], '重复'),
])
def test_parse_field_sets_rejects_invalid(raw, keyword):
    with pytest.raises(ValueError) as exc:
        parse_field_sets(raw, 'demo')
    assert keyword in str(exc.value)


# ---------------------------------------------------------------- 声明加载

def test_declared_objects_loaded():
    obj = registry.get(BO)
    assert {fs.id for fs in obj.field_sets} == DECLARED
    field_map = {f.id: f for f in obj.fields}
    for field_set in obj.field_sets:
        for field_id in field_set.fields:
            assert field_id in field_map
            assert field_map[field_id].storage != FieldStorage.VIRTUAL


def test_undeclared_object_has_empty_field_sets():
    assert registry.get('party').field_sets == []


# ---------------------------------------------------------------- lint

def test_lint_flags_unknown_virtual_and_duplicate():
    docs = [('demo.yaml', {
        'id': 'demo',
        'fields': [{'id': 'code'}, {'id': 'virt', 'storage': 'virtual'}],
        'field_sets': [
            {'id': 'a', 'fields': ['code', 'nope', 'virt']},
            {'id': 'a', 'fields': ['code']},
        ],
    })]
    violations, scanned = lint_field_sets(docs)
    assert scanned == 1
    reasons = [reason for _, _, reason in violations]
    assert any('nope' in reason for reason in reasons)
    assert any('virtual' in reason for reason in reasons)
    assert any('id 重复' in reason for reason in reasons)


def test_lint_clean_on_real_schemas():
    violations, scanned = lint_field_sets()
    assert scanned >= 200
    assert violations == []


# ---------------------------------------------------------------- API

def _client():
    from meta.api.meta_api import meta_bp
    app = Flask(__name__)
    app.register_blueprint(meta_bp)
    return app.test_client()


def test_api_lists_declared_field_sets():
    response = _client().get('/api/v1/meta/objects/%s/field-sets' % BO)
    assert response.status_code == 200
    payload = response.get_json()
    assert payload['success'] is True
    assert {item['id'] for item in payload['data']} == DECLARED
    assert payload['total'] == 2


def test_api_undeclared_returns_empty():
    response = _client().get('/api/v1/meta/objects/party/field-sets')
    assert response.status_code == 200
    payload = response.get_json()
    assert payload['success'] is True
    assert payload['data'] == []


def test_api_unknown_object_404():
    response = _client().get('/api/v1/meta/objects/__not_a_bo__/field-sets')
    assert response.status_code == 404
    assert response.get_json()['success'] is False


# ---------------------------------------------------------------- 导出缩窄

def test_export_narrowed_by_field_set():
    obj = registry.get(BO)
    svc = ImportExportService(None)
    full = svc._get_export_headers_with_editable(obj, {}, mode='update')
    mini = svc._get_export_headers_with_editable(
        obj, {'field_set': 'export_min'}, mode='update')

    assert len(mini[0]) < len(full[0])
    # header_to_field: 列 → 字段 id；剔除层级路径等结构性列后应全部落在清单内
    field_ids = {f.id for f in obj.fields}
    exported = {v for v in mini[6].values() if v in field_ids}
    declared_fields = next(
        fs.fields for fs in obj.field_sets if fs.id == 'export_min')
    assert 'invoice_no' in exported
    assert exported <= set(declared_fields)
    assert 'bill_to_account_id' not in exported


def test_export_unknown_field_set_raises():
    svc = ImportExportService(None)
    with pytest.raises(FieldSetUnknownError) as exc:
        svc._get_export_headers_with_editable(
            registry.get(BO), {'field_set': 'no_such_set'})
    assert exc.value.code == 'field_set_unknown'


# ---------------------------------------------------------------- 打印候选

def test_derive_variables_narrowed_by_field_set():
    full = print_svc.derive_variables(BO)
    mini = print_svc.derive_variables(BO, 'export_min')
    assert set(mini['fields']) < set(full['fields'])
    assert 'invoice_no' in mini['fields']
    assert 'bill_to_account_id' not in mini['fields']
    assert mini['collections'] == full['collections']


def test_derive_variables_unknown_field_set():
    with pytest.raises(print_svc.PrintTemplateError) as exc:
        print_svc.derive_variables(BO, 'no_such_set')
    assert exc.value.code == 'field_set_unknown'


# ---------------------------------------------------------------- 导入模板端点

def test_import_template_accepts_field_set(monkeypatch):
    """GET /import/template/<bo>?field_set=... 必须透传到导出服务。"""
    from meta.api import export_import_api as api

    captured = {}

    class _Result:
        success = False
        errors = []

    class _Service:
        def export_template(self, object_types, options, menu_code=None):
            captured.update(options)
            return _Result()

    monkeypatch.setattr(api, 'get_import_export_service', lambda: _Service())
    view = getattr(api.download_template, '__wrapped__', api.download_template)

    app = Flask(__name__)
    with app.test_request_context('/x?field_set=export_min'):
        view(BO)

    assert captured.get('field_set') == 'export_min'
