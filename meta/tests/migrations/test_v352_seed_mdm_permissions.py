# -*- coding: utf-8 -*-
"""v352 ``seed_mdm_permissions`` 迁移断言（MDM-P1 单一事实复审）。

验证：6 条权限码播种、幂等、verify 覆盖缺失场景。
"""

import sqlite3

from meta.migrations import v352__seed_mdm_permissions as v352


def _make_db(tmp_path, with_table=True):
    db_path = tmp_path / 'v352.db'
    conn = sqlite3.connect(str(db_path))
    if with_table:
        conn.execute(
            'CREATE TABLE permissions ('
            'id INTEGER PRIMARY KEY AUTOINCREMENT, '
            'code VARCHAR(200) UNIQUE NOT NULL, '
            'name VARCHAR(200) NOT NULL, '
            'resource_type VARCHAR(200), action VARCHAR(200), '
            "scope VARCHAR(200) DEFAULT 'all')")
    conn.commit()
    conn.close()
    return db_path


def _codes(db_path):
    conn = sqlite3.connect(str(db_path))
    try:
        return {row[0] for row in conn.execute('SELECT code FROM permissions')}
    finally:
        conn.close()


def test_migrate_seeds_all_codes_and_is_idempotent(tmp_path):
    db_path = _make_db(tmp_path)

    assert v352.migrate(db_path, skip_backup=True) is True
    assert v352.verify(db_path) is True
    assert {code for code, _ in v352.SEED} <= _codes(db_path)

    # 二次执行 no-op，不产生重复
    assert v352.migrate(db_path, skip_backup=True) is True
    conn = sqlite3.connect(str(db_path))
    try:
        total = conn.execute('SELECT COUNT(*) FROM permissions').fetchone()[0]
    finally:
        conn.close()
    assert total == len(v352.SEED)


def test_verify_fails_when_code_missing(tmp_path):
    db_path = _make_db(tmp_path)

    assert v352.verify(db_path) is False
    v352.migrate(db_path, skip_backup=True)
    assert v352.verify(db_path) is True


def test_migrate_skips_when_permissions_table_absent(tmp_path):
    db_path = _make_db(tmp_path, with_table=False)

    assert v352.migrate(db_path, skip_backup=True) is True
    assert v352.verify(db_path) is False
