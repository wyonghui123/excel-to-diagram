# -*- coding: utf-8 -*-
"""[P2-5] 迁移可回滚性标注 (IRREVERSIBLE / ROLLBACK_NOTE) 的解析与清单"""
import pytest

pytestmark = pytest.mark.unit

from meta.core.migration_runner import MigrationRunner


def _runner(tmp_path):
    """只用到迁移目录，不需要真实数据源"""
    return MigrationRunner(data_source=None, migrations_dir=str(tmp_path))


def test_declared_irreversible_is_reported(tmp_path):
    (tmp_path / 'v900__drop_legacy.py').write_text(
        "# -*- coding: utf-8 -*-\n"
        "IRREVERSIBLE = True\n"
        "ROLLBACK_NOTE = 'DROP TABLE legacy；数据不可恢复，需从备份还原'\n"
        "\n"
        "def migrate(db_path, skip_backup=False):\n"
        "    return True\n",
        encoding='utf-8',
    )
    irreversible, note = _runner(tmp_path).get_rollback_declaration(
        'v900__drop_legacy.py')
    assert irreversible is True
    assert 'DROP TABLE legacy' in note


def test_undeclared_migration_is_reversible_by_default(tmp_path):
    (tmp_path / 'v901__add_column.py').write_text(
        "def migrate(db_path, skip_backup=False):\n    return True\n",
        encoding='utf-8',
    )
    assert _runner(tmp_path).get_rollback_declaration('v901__add_column.py') == (False, '')


def test_rollback_note_alone_does_not_mark_irreversible(tmp_path):
    (tmp_path / 'v902__note_only.py').write_text(
        "ROLLBACK_NOTE = '仅说明'\n", encoding='utf-8')
    assert _runner(tmp_path).get_rollback_declaration('v902__note_only.py') == (False, '')


def test_irreversible_list_skips_sql_and_private_files(tmp_path):
    (tmp_path / 'v903__drop_a.py').write_text(
        "IRREVERSIBLE = True\nROLLBACK_NOTE = 'drop a'\n", encoding='utf-8')
    (tmp_path / 'v904__reversible.py').write_text(
        "IRREVERSIBLE = False\n", encoding='utf-8')
    (tmp_path / 'v905__drop_b.sql').write_text(
        "DROP TABLE IF EXISTS x;\n", encoding='utf-8')
    (tmp_path / '_helper.py').write_text(
        "IRREVERSIBLE = True\n", encoding='utf-8')

    listed = _runner(tmp_path).list_irreversible_migrations()
    assert listed == [('v903__drop_a.py', 'drop a')]
