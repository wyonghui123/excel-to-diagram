# -*- coding: utf-8 -*-
"""[P4-3 2026-11-23] BO 脚手架（scaffold_bo）测试。"""
import yaml

from meta.tools import scaffold_bo

DEMO_SCHEMA = {
    'id': 'demo_bo',
    'table_name': 'demo_bos',
    'semantics': {'category': 'business_document'},
    'fields': [
        {'id': 'status', 'db_column': 'status',
         'enum_values': [{'value': 'draft'}, {'value': 'submitted'}]},
    ],
    'transitions': [
        {'action': 'submit', 'from': ['draft'], 'to': 'submitted'},
    ],
}


def _write_schema(tmp_path):
    schema_dir = tmp_path / 'schemas'
    schema_dir.mkdir()
    (schema_dir / 'demo_bo.yaml').write_text(
        yaml.safe_dump(DEMO_SCHEMA, allow_unicode=True), encoding='utf-8')
    return schema_dir


def test_build_files_generates_service_and_test(tmp_path):
    schema_dir = _write_schema(tmp_path)
    files = scaffold_bo.build_files('demo_bo', out_dir=tmp_path,
                                    schema_dir=schema_dir)

    paths = {path.name: content for path, content in files}
    assert set(paths) == {'demo_bo_service.py', 'test_demo_bo_service.py'}

    service = paths['demo_bo_service.py']
    assert "OBJECT_TYPE = 'demo_bo'" in service
    assert 'def submit(self, record_id, values=None):' in service
    assert 'apply_state(' in service
    assert 'class DemoBoError(BoDomainError):' in service
    # [R3-8] 仓储接线：表名来自 MetaRepository，不再生成 TABLE 常量
    assert 'self.repo = MetaRepository(data_source, OBJECT_TYPE)' in service
    assert 'self.repo.table' in service
    assert 'TABLE = ' not in service
    # 生成测试断言仓储表名
    assert "service.repo.table == 'demo_bos'" in paths['test_demo_bo_service.py']

    # 生成物必须语法正确
    compile(service, 'demo_bo_service.py', 'exec')
    compile(paths['test_demo_bo_service.py'], 'test_demo_bo_service.py', 'exec')


def test_line_object_wires_line_items(tmp_path):
    schema_dir = tmp_path / 'schemas_line'
    schema_dir.mkdir()
    schema = dict(DEMO_SCHEMA)
    schema['document'] = {'line_object': 'demo_bo_line'}
    (schema_dir / 'demo_bo.yaml').write_text(
        yaml.safe_dump(schema, allow_unicode=True), encoding='utf-8')

    paths = dict(
        (path.name, content)
        for path, content in scaffold_bo.build_files(
            'demo_bo', out_dir=tmp_path, schema_dir=schema_dir))

    service = paths['demo_bo_service.py']
    assert 'from meta.core.line_items import LineItems' in service
    assert 'self.lines = LineItems(data_source, OBJECT_TYPE)' in service
    assert "service.lines.line_object_id == 'demo_bo_line'" in \
        paths['test_demo_bo_service.py']
    compile(service, 'demo_bo_service.py', 'exec')


def test_hand_written_code_is_minimal(tmp_path):
    schema_dir = _write_schema(tmp_path)
    files = scaffold_bo.build_files('demo_bo', out_dir=tmp_path,
                                    schema_dir=schema_dir)
    service = dict((path.name, content) for path, content in files)[
        'demo_bo_service.py']
    # 脚手架产物不含手写业务逻辑：单动作 <= 45 行
    assert len(service.splitlines()) <= 45


def test_complex_action_renders_action_runtime(tmp_path):
    schema_dir = _write_schema(tmp_path)
    files = scaffold_bo.build_files('demo_bo', out_dir=tmp_path,
                                    schema_dir=schema_dir,
                                    complex_actions=['submit'])
    service = dict((path.name, content) for path, content in files)[
        'demo_bo_service.py']
    assert 'NotImplementedError' in service

    snippet = scaffold_bo.render_action_runtime('demo_bo', ['submit'])
    assert 'action_runtime:' in snippet
    assert 'reason:' in snippet


def test_missing_transitions_is_rejected(tmp_path):
    schema_dir = tmp_path / 'schemas'
    schema_dir.mkdir()
    (schema_dir / 'empty.yaml').write_text(
        yaml.safe_dump({'id': 'empty_bo', 'semantics': {'category': 'auxiliary'}},
                       allow_unicode=True), encoding='utf-8')

    try:
        scaffold_bo.build_files('empty_bo', out_dir=tmp_path,
                                schema_dir=schema_dir)
    except scaffold_bo.ScaffoldError as exc:
        assert 'transitions' in str(exc)
    else:  # pragma: no cover
        raise AssertionError('无 transitions 的对象应被拒绝')
