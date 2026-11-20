# -*- coding: utf-8 -*-
"""[M2 2026-11-20] 打印模板 field_set：收窄 / 冻结 / 版本继承 / 失效显式失败。

覆盖 spec-print-fieldset-2026-11-20 §8 验收 1-6：
  1. field_set='print_header' 创建 → variables_json.fields ⊆ 集合
  2. 发布后快照不被放宽
  3. create_version 复制 field_set
  4. 元数据未变时 mark_stale 不误判收窄模板
  5. 未知字段集：创建 400、发布 409（field_set_unknown）
  6. field_set='' 历史行为不变
"""

import json
import os
import sqlite3

import pytest

os.environ.setdefault('ALLOW_RAW_SQL', '1')

from meta.core.datasource import get_data_source
from meta.core.models import registry
from meta.core.yaml_loader import get_yaml_schema_dir, register_from_directory
from meta.migrations import v274__print_platform as v274
from meta.migrations import v321__print_template_field_set as v321
from meta.services import print_repository as repo
from meta.services import print_template_service as svc

pytestmark = pytest.mark.unit

BO = 'customer_invoice'
FIELD_SET = 'print_header'
HTML = '<p>{{ doc.invoice_no }}</p>'


@pytest.fixture
def ds(tmp_path):
    if not registry.list_objects():
        register_from_directory(get_yaml_schema_dir())
    path = tmp_path / 'print_field_set.db'
    assert v274.migrate(path) is True
    assert v321.migrate(path) is True

    data_source = get_data_source('sqlite', database=str(path))
    repo.init_print_repository(data_source)
    try:
        yield data_source
    finally:
        repo.init_print_repository(None)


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
    path = tmp_path / 'migrate.db'
    assert v274.migrate(path) is True
    assert v321.migrate(path) is True
    # 幂等：重复执行不报错、不重复加列
    assert v321.migrate(path) is True
    conn = sqlite3.connect(str(path))
    try:
        columns = [row[1] for row in conn.execute('PRAGMA table_info(print_templates)')]
        assert 'field_set' in columns
        conn.execute(
            "INSERT INTO print_templates (bo_code, type_code, code, name, version, "
            "status, html, variables_json, created_by, created_at) "
            "VALUES ('b', '', 'c', 'n', 1, 'draft', '<p/>', '{}', 't', 'now')")
        assert conn.execute(
            'SELECT field_set FROM print_templates').fetchone()[0] == ''
    finally:
        conn.close()
    assert v321.verify(path)['ok'] is True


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
