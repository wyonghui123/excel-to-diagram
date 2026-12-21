# -*- coding: utf-8 -*-
"""迁移声明链解析与校验测试（TG-0.6 / PR-0.2）。"""
from __future__ import annotations

import pytest

from meta.core import migration_declaration as md
from meta.core import release_train_contract as rt

pytestmark = pytest.mark.unit


def test_validate_declarations_positive_expand_migrate_contract():
    result = md.validate_declarations([
        {'id': 'm1_expand', 'phase': 'expand', 'release_version': '0.9.5',
         'chain_id': 'c1', 'rollback_strategy': 'inverse_ddl'},
        {'id': 'm1_migrate', 'phase': 'migrate', 'release_version': '0.9.5',
         'chain_id': 'c1', 'depends_on': ['m1_expand'],
         'rollback_strategy': 'forward_only'},
        {'id': 'm1_contract', 'phase': 'contract', 'release_version': '0.9.6',
         'chain_id': 'c1', 'depends_on': ['m1_expand'],
         'rollback_strategy': 'forward_only'},
    ])
    assert [item['phase'] for item in result] == [
        'expand', 'migrate', 'contract']
    assert result[0]['rollback_strategy'] == 'inverse_ddl'
    assert result[0]['file'] is None


def test_default_rollback_strategy_and_invalid_rejected():
    result = md.validate_declarations([
        {'id': 'e1', 'phase': 'expand', 'release_version': '0.9.5'},
    ])
    assert result[0]['rollback_strategy'] == md.DEFAULT_ROLLBACK_STRATEGY
    with pytest.raises(md.MigrationDeclarationError) as exc_info:
        md.validate_declarations([
            {'id': 'e1', 'phase': 'expand', 'release_version': '0.9.5',
             'rollback_strategy': 'drop_database'},
        ])
    assert exc_info.value.code == md.MIGRATION_DECLARATION_ROLLBACK_INVALID


def test_duplicate_declaration_id_rejected():
    with pytest.raises(md.MigrationDeclarationError) as exc_info:
        md.validate_declarations([
            {'id': 'dup', 'phase': 'expand', 'release_version': '0.9.5'},
            {'id': 'dup', 'phase': 'expand', 'release_version': '0.9.5'},
        ])
    assert exc_info.value.code == md.MIGRATION_DECLARATION_DUPLICATE_ID
    with pytest.raises(md.MigrationDeclarationError) as exc_info:
        md.validate_declarations([{'phase': 'expand',
                                   'release_version': '0.9.5'}])
    assert exc_info.value.code == md.MIGRATION_DECLARATION_INVALID


def test_contract_must_be_later_than_expand_and_not_same_release():
    with pytest.raises(md.MigrationDeclarationError) as exc_info:
        md.validate_declarations([
            {'id': 'e1', 'phase': 'expand', 'release_version': '0.9.6',
             'chain_id': 'c1'},
            {'id': 'c1c', 'phase': 'contract', 'release_version': '0.9.6',
             'chain_id': 'c1', 'depends_on': ['e1']},
        ])
    assert exc_info.value.code == rt.RELEASE_MIGRATION_CONTRACT_SAME_RELEASE
    with pytest.raises(md.MigrationDeclarationError) as exc_info:
        md.validate_declarations([
            {'id': 'c1c', 'phase': 'contract', 'release_version': '0.9.6',
             'chain_id': 'c1', 'depends_on': ['e1']},
        ])
    assert exc_info.value.code == rt.RELEASE_MIGRATION_CONTRACT_WITHOUT_EXPAND
    with pytest.raises(md.MigrationDeclarationError) as exc_info:
        md.validate_declarations([
            {'id': 'e1', 'phase': 'expand', 'release_version': '0.9.6',
             'chain_id': 'c1', 'breaking': True},
        ])
    assert exc_info.value.code == rt.RELEASE_MIGRATION_EXPAND_BREAKING


def test_parse_declarations_scans_files_and_ignores_undeclared(tmp_path):
    (tmp_path / 'v900__expand_things.py').write_text(
        '"""d"""\n'
        'MIGRATION_DECLARATION = {\n'
        "    'id': 'v900_expand',\n"
        "    'chain_id': 'c900',\n"
        "    'phase': 'expand',\n"
        "    'release_version': '1.0.0',\n"
        "    'rollback_strategy': 'inverse_ddl',\n"
        '}\n'
        'def migrate(db_path, skip_backup=False):\n'
        '    return True\n',
        encoding='utf-8')
    (tmp_path / 'v901__contract_things.py').write_text(
        '"""d"""\n'
        'DECLARATION = {\n'
        "    'id': 'v901_contract',\n"
        "    'chain_id': 'c900',\n"
        "    'phase': 'contract',\n"
        "    'release_version': '1.1.0',\n"
        "    'depends_on': ['v900_expand'],\n"
        '}\n'
        'def migrate(db_path, skip_backup=False):\n'
        '    return True\n',
        encoding='utf-8')
    (tmp_path / 'v902__legacy_no_declaration.py').write_text(
        '"""historical"""\ndef migrate(db_path):\n    return True\n',
        encoding='utf-8')
    result = md.parse_declarations(tmp_path)
    assert [item['id'] for item in result] == ['v900_expand', 'v901_contract']
    assert result[1]['depends_on'] == ('v900_expand',)
    assert result[1]['file'] == 'v901__contract_things.py'
    assert md.parse_declarations(declarations=[]) == []


def test_parse_declarations_real_migrations_dir_has_no_invalid_chain():
    # 历史迁移未声明时返回空；若未来新增声明必须满足链约束
    assert isinstance(md.parse_declarations(), list)

# --- P2 PG 兼容（批 61）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
