# -*- coding: utf-8 -*-
"""[DP-08 2026-11-22] BO 脚手架测试：生成物必须默认通过声明闸门。"""
import yaml

from meta.core.api_action_contract import check_actions
from meta.core.declaration_schema import ERROR, validate_declaration
from meta.tools import new_bo


def _errors(content):
    data = yaml.safe_load(content) or {}
    return [i for i in validate_declaration(data, source='scaffold.yaml')
            if i.level == ERROR]


def test_entity_skeleton_passes_gate():
    content = new_bo.render_yaml('demo_bo', '演示对象', 'entity')
    assert _errors(content) == []
    data = yaml.safe_load(content)
    assert data['id'] == 'demo_bo'
    assert data['table_name'] == 'demo_bos'


def test_document_skeleton_passes_gate():
    content = new_bo.render_yaml('demo_doc', '演示单据', 'document')
    assert _errors(content) == []
    data = yaml.safe_load(content)
    assert data['document']['number_field'] == 'demo_doc_no'
    assert [item['code'] for item in data['states']] == ['draft', 'posted']


def test_document_actions_pass_contract():
    content = new_bo.render_yaml('demo_doc', '演示单据', 'document')
    data = yaml.safe_load(content)
    assert check_actions(data['actions']) == []
    assert len(data['actions']) == 4


def test_migration_version_increases():
    assert new_bo.next_migration_version(new_bo.MIGRATION_DIR) >= 345


def test_build_files_names():
    files = new_bo.build_files('demo_bo', '演示对象', 'entity',
                               migration_version=999)
    names = [path.name for path, _ in files]
    assert names == [
        'demo_bo.yaml',
        'v999__demo_bo_init.py',
        'test_demo_bo_declaration.py',
    ]


def test_reject_invalid_id():
    assert new_bo.main(['--id', 'Demo-BO', '--name', '非法', '--dry-run']) == 2
