# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 本文件为架构守卫，需构造权限表并按迁移播种结果校验派生权限码
"""PII 揭示目标元数据化守卫（spec D-PT-07）。

两道闸门:
  1. 揭示链路源码不得再出现对象名 / 字段名 / 敏感标记等清单字面量；
  2. 派生出的权限码必须存在于 v464 迁移播种的权限表（新增目标不得悬空权限）。
"""
import os
import sqlite3
import sys

_PROJECT_ROOT = os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from meta.core import pii_targets  # noqa: E402
from meta.migrations.v464__access_audit_log import migrate as migrate_v464  # noqa: E402
from meta.migrations.v469__dependent_pii_reveal_permission import (  # noqa: E402
    migrate as migrate_v469,
)

_GUARDED_FILES = (
    os.path.join('meta', 'core', 'pii_access_audit.py'),
    os.path.join('meta', 'api', 'pii_reveal_api.py'),
)

#: 曾经硬编码在代码里的对象/字段/标记清单；后续新目标只允许写进 YAML
_FORBIDDEN_LITERALS = (
    'person_identification',
    'person_bank_account',
    'person_document',
    'id_number',
    'account_no',
    'iban',
    'document_ref',
    'document_no',
    'is_sensitive',
)


def test_reveal_chain_has_no_hardcoded_targets():
    violations = []
    for relative_path in _GUARDED_FILES:
        path = os.path.join(_PROJECT_ROOT, relative_path)
        with open(path, 'r', encoding='utf-8') as handle:
            source = handle.read()
        for literal in _FORBIDDEN_LITERALS:
            if literal in source:
                violations.append('%s 含硬编码目标字面量 %r'
                                  % (relative_path, literal))
    assert not violations, '\n'.join(violations)


def test_derived_permissions_are_seeded(tmp_path):
    db_path = str(tmp_path / 'pii_guard.db')
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            'CREATE TABLE permissions ('
            'id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT UNIQUE, '
            'name TEXT, resource_type TEXT, action TEXT)')
        conn.commit()
    finally:
        conn.close()
    assert migrate_v464(db_path) is True
    assert migrate_v469(db_path) is True

    conn = sqlite3.connect(db_path)
    try:
        seeded = {row[0] for row in conn.execute('SELECT code FROM permissions')}
    finally:
        conn.close()

    pii_targets.reset_cache()
    derived = {
        target.permission
        for fields in pii_targets.get_targets().values()
        for target in fields.values()
    }
    missing = sorted(derived - seeded)
    assert not missing, '派生权限码未播种: %s' % missing