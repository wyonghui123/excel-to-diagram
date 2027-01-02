# -*- coding: utf-8 -*-
"""打印模板合并测试（field_set / 服务纯逻辑 / 租户隔离）。

合并自:
  - meta/tests/service/test_print_template_field_set.py
  - meta/tests/service/test_print_template_service.py
  - meta/tests/service/test_print_template_tenant.py

覆盖:
  1. field_set 收窄 / 冻结 / 版本继承 / 失效显式失败（spec-print-fieldset-2026-11-20 §8）；
  2. 变量白名单派生 / 静态校验 / 净化 / 漂移签名 / 默认版式源
     （spec-print-platform-2026-11-15 §5、§8，纯逻辑口径）；
  3. 模板 / 绑定读写按租户过滤，create_draft 未显式给 scope_id 时落到当前租户（P0-E）。
"""

# ALLOW_SQLITE_SYNTAX: 双后端夹具：PG 走 new_compat_conn 隔离 schema（DDL/PRAGMA 由 compat 翻译），SQLite 走临时库
import json
import os

import pytest

os.environ.setdefault('ALLOW_RAW_SQL', '1')

from meta.core.models import registry
from meta.core.tenant_context import tenant_scope
from meta.core.tenant_sql_guard import reset_tenant_column_cache
from meta.core.yaml_loader import get_yaml_schema_dir, register_from_directory
from meta.migrations import v274__print_platform as v274
from meta.migrations import v321__print_template_field_set as v321
from meta.services import print_repository as repo
from meta.services import print_template_service as svc
from meta.tests import test_db_support as _tds
from meta.tests.shared.mocks import MemDataSource

pytestmark = pytest.mark.unit

BO = 'customer_invoice'
FIELD_SET = 'print_header'
HTML = '<p>{{ doc.invoice_no }}</p>'


@pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)


def _seed_type_definition(conn):
    conn.execute(
        'CREATE TABLE IF NOT EXISTS type_definitions ('
        ' id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT, name TEXT,'
        ' scope_bo TEXT, document_category TEXT, direction TEXT,'
        ' is_default INTEGER DEFAULT 0, number_sequence_id INTEGER,'
        ' level TEXT, status TEXT)')
    conn.execute(
        "INSERT INTO type_definitions (id, code, name, scope_bo, "
        "document_category, direction, is_default, level, status) "
        "VALUES (1, 'INV', '客户发票', ?, 'sales', 'out', 1, 'header', "
        "'active')", (BO,))


@pytest.fixture
def ds(tmp_path):
    from meta.services import print_capability as cap
    if registry.get(BO) is None:
        register_from_directory(get_yaml_schema_dir())
    conn = _tds.new_compat_conn('print_field_set.db', tmp_path=tmp_path)
    old_cap = cap._data_source
    try:
        assert v274.migrate_conn(conn) is True
        assert v321.migrate_conn(conn) is True
        _seed_type_definition(conn)
        conn.commit()
        data_source = MemDataSource(conn)
        repo.init_print_repository(data_source)
        cap.init_print_capability(data_source)
        yield data_source
    finally:
        repo.init_print_repository(None)
        cap.init_print_capability(old_cap)
        conn.close()


def _declared_fields():
    obj = registry.get(BO)
    declared = {fs.id: fs for fs in (obj.field_sets or [])}
    return set(declared[FIELD_SET].fields)


def _template_fields(row):
    variables = json.loads(row['variables_json'])
    return set(variables['fields'])


def _insert_raw(field_set, status='draft', code='RAW', version=1,
                variables_json='{}'):
    return repo.insert_template({
        'bo_code': BO, 'type_code': '', 'code': code, 'name': '裸插入',
        'version': version, 'status': status, 'html': HTML, 'css': '',
        'variables_json': variables_json, 'field_set': field_set,
        'created_by': 'tester',
    })


def test_migration_adds_field_set_column(tmp_path):
    conn = _tds.new_compat_conn('migrate.db', tmp_path=tmp_path)
    try:
        assert v274.migrate_conn(conn) is True
        assert v321.migrate_conn(conn) is True
        # 幂等：重复执行不报错、不重复加列
        assert v321.migrate_conn(conn) is True
        conn.commit()
        columns = [row[1] for row in conn.execute('PRAGMA table_info(print_templates)')]
        assert 'field_set' in columns
        conn.execute(
            "INSERT INTO print_templates (bo_code, type_code, code, name, version, "
            "status, html, variables_json, created_by, created_at) "
            "VALUES ('b', '', 'c', 'n', 1, 'draft', '<p/>', '{}', 't', 'now')")
        conn.commit()
        assert conn.execute(
            'SELECT field_set FROM print_templates').fetchone()[0] == ''
        assert v321.verify_conn(conn)['ok'] is True
    finally:
        conn.close()


def test_create_draft_narrows_variables(ds):
    created = svc.create_draft(BO, 'FS-1', '字段集模板', HTML, field_set=FIELD_SET)
    row = created['template']
    assert row['field_set'] == FIELD_SET
    assert _template_fields(row) == _declared_fields()
    # D2：集合(v1)不收窄，与全量派生一致
    full = json.loads(json.dumps(svc.derive_variables(BO)))
    narrow = json.loads(row['variables_json'])
    assert narrow['collections'] == full['collections']


def test_update_draft_can_change_field_set(ds):
    row = svc.create_draft(BO, 'FS-2', '全量模板', HTML)['template']
    assert row['field_set'] == ''

    updated = svc.update_draft(row['id'], '收窄模板', HTML, field_set=FIELD_SET)
    assert updated['template']['field_set'] == FIELD_SET
    assert _template_fields(updated['template']) == _declared_fields()


def test_publish_keeps_narrowing(ds):
    row = svc.create_draft(BO, 'FS-3', '字段集模板', HTML, field_set=FIELD_SET)['template']
    published = svc.publish_template(row['id'])['template']
    assert published['status'] == 'active'
    assert published['field_set'] == FIELD_SET
    assert _template_fields(published) == _declared_fields()
    # 若发布时错误地用全量派生，字段集合会被放宽
    assert _template_fields(published) != set(svc.derive_variables(BO)['fields'])


def test_create_version_copies_field_set(ds):
    row = svc.create_draft(BO, 'FS-4', '字段集模板', HTML, field_set=FIELD_SET)['template']
    svc.publish_template(row['id'])

    version = svc.create_version(row['id'])
    assert version['field_set'] == FIELD_SET
    assert version['status'] == 'draft'
    assert version['version'] == row['version'] + 1


def test_mark_stale_not_confused_by_narrowing(ds):
    row = svc.create_draft(BO, 'FS-5', '字段集模板', HTML, field_set=FIELD_SET)['template']
    svc.publish_template(row['id'])

    assert svc.mark_stale(BO) == []
    assert repo.get_template(row['id'])['status'] == 'active'


def test_mark_stale_flags_unknown_field_set(ds):
    ghost = _insert_raw('ghost_set', status='active', code='GHOST',
                        variables_json=json.dumps(svc.derive_variables(BO)))
    result = svc.mark_stale(BO)
    assert {'id': ghost, 'reason': 'field_set_unknown'} in result
    assert repo.get_template(ghost)['status'] == 'stale'


def test_unknown_field_set_create_is_400(ds):
    with pytest.raises(svc.PrintTemplateError) as exc:
        svc.create_draft(BO, 'FS-X', '未知字段集', HTML, field_set='ghost_set')
    assert exc.value.code == 'field_set_unknown'
    assert exc.value.status == 400
    assert repo.list_templates(bo_code=BO) == []


def test_unknown_field_set_publish_is_409(ds):
    draft = _insert_raw('ghost_set', status='draft', code='GHOST-PUB')
    with pytest.raises(svc.PrintTemplateError) as exc:
        svc.publish_template(draft)
    assert exc.value.code == 'field_set_unknown'
    assert exc.value.status == 409
    assert repo.get_template(draft)['status'] == 'draft'


def test_empty_field_set_keeps_full_whitelist(ds):
    row = svc.create_draft(BO, 'FS-6', '全量模板', HTML)['template']
    assert row['field_set'] == ''
    assert _template_fields(row) == set(svc.derive_variables(BO)['fields'])


def test_fork_default_accepts_field_set(ds):
    row = svc.fork_default(BO, code='FS-7', field_set=FIELD_SET)['template']
    assert row['field_set'] == FIELD_SET
    assert _template_fields(row) == _declared_fields()


# ----------------------------------------------------------------------
# 合并自 test_print_template_service.py
# ----------------------------------------------------------------------
def setup_module(module):
    if not registry.list_objects():
        register_from_directory(get_yaml_schema_dir())


def test_derive_variables_from_bo_metadata():
    variables = svc.derive_variables(BO)
    assert variables['root'] == 'doc'
    assert 'bill_to_account_id' in variables['fields']
    assert 'customer_invoice_line' in variables['collections']
    inner = variables['collections']['customer_invoice_line']['inner_alias']
    assert inner == 'customer_invoice_line'
    assert variables['collections']['customer_invoice_line']['fields']


def test_derive_variables_unknown_bo():
    with pytest.raises(svc.PrintTemplateError) as exc:
        svc.derive_variables('__not_a_bo__')
    assert exc.value.code == 'bo_not_found'


def test_validate_valid_template():
    variables = svc.derive_variables(BO)
    line_field = sorted(variables['collections']['customer_invoice_line']['fields'])[0]
    html = (
        '<h1>{{ doc.bill_to_account_id }}</h1>'
        '{{#if doc.bill_to_account_id}}<span>x</span>{{else}}<span>-</span>{{/if}}'
        '{{#each customer_invoice_line}}'
        '<tr><td>{{ customer_invoice_line.' + line_field + ' }}</td></tr>'
        '{{/each}}'
    )
    errors, warnings = svc.validate_template(html, variables)
    assert errors == []
    assert warnings == []


def test_validate_allows_tenant_variables():
    """tenant.name / tenant.code 由上下文注入，模板静态校验放行。"""
    variables = svc.derive_variables(BO)
    assert set(variables['tenant']['fields']) == {'name', 'code'}
    errors, warnings = svc.validate_template(
        '<h1>{{ tenant.name }}</h1><p>{{ tenant.code }}</p>', variables)
    assert errors == []
    assert warnings == []


def test_validate_rejects_unknown_variables_and_blocks():
    variables = svc.derive_variables(BO)
    html = (
        '{{ doc.__nope__ }} {{ oops }} '
        '{{#each not_a_collection}}x{{/each}} '
        '{{#if doc.bill_to_account_id}}unclosed'
    )
    errors, _ = svc.validate_template(html, variables)
    codes = {item['code'] for item in errors}
    assert 'unknown_variable' in codes
    assert 'unknown_collection' in codes
    assert 'unclosed_block' in codes


def test_validate_empty_template():
    errors, _ = svc.validate_template('   ', svc.derive_variables(BO))
    assert [item['code'] for item in errors] == ['template_empty']


def test_sanitize_html_strips_scripts_handlers_and_links():
    clean, warnings = svc.sanitize_html(
        '<script>alert(1)</script>'
        '<img src="x" onerror="alert(2)">'
        '<link rel="stylesheet" href="//cdn.example/x.css">'
        '<p style="background:url(https://example.test/a.png)">ok</p>'
    )
    assert '<script' not in clean
    assert 'onerror' not in clean
    assert '<link' not in clean
    assert 'https://example.test' not in clean
    assert warnings


def test_sanitize_css_strips_page_and_import():
    clean, warnings = svc.sanitize_css(
        '@page { size: A5 } @import url("http://x/y.css"); body{color:red}')
    assert '@page' not in clean
    assert '@import' not in clean
    assert 'body{color:red}' in clean
    assert len(warnings) == 2


def test_validate_css_rejects_expression_and_remote():
    errors = svc.validate_css('@import url("http://x"); body{width:expression(1)}')
    assert len(errors) == 3
    assert {item['code'] for item in errors} == {'unsupported_css'}


def test_variables_signature_stable_and_discriminating():
    first = svc.variables_signature(svc.derive_variables(BO))
    second = svc.variables_signature(svc.derive_variables(BO))
    assert first == second
    assert first != svc.variables_signature(svc.derive_variables('sales_order'))
    assert first != svc.variables_signature({})


# ------------------------------------------------------------ 默认版式源 (D-PR-16)

def test_default_template_source_is_valid_and_whitelisted():
    source = svc.default_template_source(BO)
    html = source['html']
    assert source['css'] == svc.DEFAULT_TEMPLATE_CSS
    assert '@page' not in source['css']
    assert '<div class="print-doc">' in html
    assert '{{ doc.bill_to_account_id }}' in html
    assert '{{#each customer_invoice_line}}' in html
    assert '{{ customer_invoice_line.' in html

    errors, warnings = svc.validate_template(html, svc.derive_variables(BO))
    assert errors == []
    assert warnings == []


def test_default_template_source_unknown_bo():
    with pytest.raises(svc.PrintTemplateError) as exc:
        svc.default_template_source('__not_a_bo__')
    assert exc.value.code == 'bo_not_found'


def test_fork_default_avoids_existing_code_and_passes_context(monkeypatch):
    monkeypatch.setattr(svc.repo, 'find_template',
                        lambda bo, type_code, code: {'id': 1} if code == 'default' else None)
    captured = {}

    def fake_create_draft(bo_code, code, name, html, **kwargs):
        captured.update({'bo_code': bo_code, 'code': code, 'name': name,
                         'html': html, **kwargs})
        return {'template': {'id': 9, 'code': code}, 'errors': [], 'warnings': []}

    monkeypatch.setattr(svc, 'create_draft', fake_create_draft)

    result = svc.fork_default(BO, type_code='standard', created_by='u7')
    assert result['template']['id'] == 9
    assert captured['code'] == 'default_2'
    assert captured['bo_code'] == BO
    assert captured['type_code'] == 'standard'
    assert captured['created_by'] == 'u7'
    assert captured['css'] == svc.DEFAULT_TEMPLATE_CSS
    assert '{{ doc.bill_to_account_id }}' in captured['html']
    assert captured['name'].endswith('默认版式')


def test_fork_default_unknown_bo():
    with pytest.raises(svc.PrintTemplateError) as exc:
        svc.fork_default('__not_a_bo__')
    assert exc.value.code == 'bo_not_found'


# ----------------------------------------------------------------------
# 合并自 test_print_template_tenant.py
# ----------------------------------------------------------------------
@pytest.fixture
def tenant_ds(tmp_path):
    from meta.services import print_capability as cap
    if registry.get(BO) is None:
        register_from_directory(get_yaml_schema_dir())
    conn = _tds.new_compat_conn('print_tenant.db', tmp_path=tmp_path)
    old_cap = cap._data_source
    try:
        assert v274.migrate_conn(conn) is True
        assert v321.migrate_conn(conn) is True
        _seed_type_definition(conn)
        for table in ('print_templates', 'print_bindings'):
            conn.execute('ALTER TABLE %s '
                         'ADD COLUMN tenant_id INTEGER NOT NULL DEFAULT 1' % table)
        # 与 v286 一致：唯一索引改为含 tenant_id 的复合键
        conn.execute('DROP INDEX IF EXISTS uq_print_template_version')
        conn.execute('CREATE UNIQUE INDEX uq_print_template_version '
                     'ON print_templates (tenant_id, bo_code, type_code, code, '
                     'version)')
        conn.commit()
        reset_tenant_column_cache()
        data_source = MemDataSource(conn)
        repo.init_print_repository(data_source)
        cap.init_print_capability(data_source)
        yield data_source
    finally:
        repo.init_print_repository(None)
        cap.init_print_capability(old_cap)
        conn.close()


def _insert_template(tenant_id, name):
    with tenant_scope(tenant_id):
        return repo.insert_template({
            'bo_code': BO, 'type_code': 'standard', 'code': 'INV',
            'name': name, 'version': 1, 'status': 'published',
            'html': '<p>x</p>', 'css': '', 'variables_json': '{}',
            'scope_type': 'tenant', 'scope_id': str(tenant_id),
            'created_by': 'tester',
        })


def test_template_reads_are_tenant_scoped(tenant_ds):
    tenant1 = _insert_template(1, '租户1模板')
    tenant2 = _insert_template(2, '租户2模板')

    with tenant_scope(1):
        assert repo.get_template(tenant1)['id'] == tenant1
        assert repo.get_template(tenant2) is None
        assert {row['id'] for row in repo.list_templates()} == {tenant1}

    with tenant_scope(2):
        assert repo.get_template(tenant2)['id'] == tenant2
        assert {row['id'] for row in repo.list_templates()} == {tenant2}


def test_bindings_are_tenant_scoped(tenant_ds):
    tenant2 = _insert_template(2, '租户2模板')

    with tenant_scope(2):
        repo.insert_binding({
            'bo_code': BO, 'type_code': 'standard', 'scope_type': 'tenant',
            'scope_id': '2', 'template_id': tenant2,
        })

    with tenant_scope(1):
        assert repo.candidate_bindings(BO, 'standard') == []

    with tenant_scope(2):
        candidates = repo.candidate_bindings(BO, 'standard')
        assert [item['template_id'] for item in candidates] == [tenant2]


def test_create_draft_defaults_scope_id_to_current_tenant(tenant_ds):
    with tenant_scope(2):
        created = svc.create_draft(
            BO, 'standard', 'DPT', '草稿',
            '<p>{{ doc.bill_to_account_id }}</p>', scope_type='tenant')

    row = created['template']
    assert row['scope_id'] == '2'
    assert row['tenant_id'] == 2


# ----------------------------------------------------------------------
# HCM P1 T13：非单据类模板目标（person_document）+ extra 只读命名空间
# ----------------------------------------------------------------------
def test_person_document_declares_extra_cert_namespace():
    if not registry.list_objects():
        register_from_directory(get_yaml_schema_dir())
    variables = svc.derive_variables('person_document')
    cert = (variables.get('extra') or {}).get('cert') or {}
    fields = cert.get('fields') or {}
    # 二维码为服务端内联 SVG：声明 html 以跳过渲染期转义
    assert fields['qr_svg']['type'] == 'html'
    # 金额类型决定渲染层千分位口径
    assert fields['monthly_taxable_amount']['type'] == 'money'


def test_validate_template_accepts_declared_cert_paths():
    if not registry.list_objects():
        register_from_directory(get_yaml_schema_dir())
    variables = svc.derive_variables('person_document')
    errors, _ = svc.validate_template(
        '<p>{{ cert.employee_name }}{{ cert.qr_svg }}</p>', variables)
    assert errors == []


def test_validate_template_rejects_undeclared_cert_path():
    if not registry.list_objects():
        register_from_directory(get_yaml_schema_dir())
    variables = svc.derive_variables('person_document')
    errors, _ = svc.validate_template('<p>{{ cert.unknown_x }}</p>', variables)
    assert [item['code'] for item in errors] == ['unknown_variable']


def test_person_document_is_template_target(ds):
    created = svc.create_draft(
        'person_document', 't_employment', '在职证明',
        '<p>{{ cert.employee_name }}</p>', type_code='employment_certificate')
    assert created['errors'] == []
    assert created['template']['bo_code'] == 'person_document'
    assert created['template']['status'] == 'draft'


def test_render_keeps_html_variable_raw_and_formats_money():
    if not registry.list_objects():
        register_from_directory(get_yaml_schema_dir())
    from meta.services.print_renderer import render_template

    variables = svc.derive_variables('person_document')
    html = '<p>{{ cert.qr_svg }}</p><p>{{ cert.monthly_taxable_amount }}</p>'
    rendered = render_template(html, {
        'root': 'doc', 'doc': {}, 'collections': {}, 'tenant': {},
        'cert': {'qr_svg': '<svg><circle r="1"/></svg>',
                 'monthly_taxable_amount': '20000'},
    }, variables=variables)
    assert '<svg><circle r="1"/></svg>' in rendered
    assert '20,000.00' in rendered

