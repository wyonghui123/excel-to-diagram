# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 夹具 DDL 保留 SQLite 建表语法，兼容连接在 PG 模式自动翻译
# ALLOW_RAW_SQL: 本文件为架构守卫，需构造权限表并按迁移播种结果校验派生权限码
"""PII 揭示目标元数据化守卫（spec D-PT-07）。

三道闸门:
  1. 揭示链路源码不得再出现对象名 / 字段名 / 敏感标记等清单字面量；
  2. [P2-③] 派生出的权限码必须经 ``sync_all()`` 自动建码（YAML 声明即入库，
     不再依赖迁移播种；默认不授予任何角色）；
  3. [P2-②] 策略参数只在 ``control_parameter_defs.default_value`` 定义一次，
     代码不得保留 ``RATE_LIMIT_PER_HOUR`` / ``GRANT_TTL_SECONDS`` 默认值常量。
"""
import ast
import os
import re
import sys
from types import SimpleNamespace

import pytest

_PROJECT_ROOT = os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from meta.core import pii_targets  # noqa: E402
from meta.core.models import registry  # noqa: E402
from meta.tests import test_db_support as _tds  # noqa: E402
from meta.core.pii_access_audit import (  # noqa: E402
    RATE_LIMIT_BOUNDS,
    RATE_LIMIT_PARAM,
)
from meta.core.pii_reveal_grant import (  # noqa: E402
    GRANT_TTL_BOUNDS,
    GRANT_TTL_PARAM,
)
from meta.migrations.v464__access_audit_log import (  # noqa: E402
    migrate_conn as migrate_v464,
)
from meta.migrations.v469__dependent_pii_reveal_permission import (  # noqa: E402
    migrate_conn as migrate_v469,
)
from meta.migrations.v470__pii_policy_parameters import (  # noqa: E402
    migrate_conn as migrate_v470,
    verify_conn as verify_v470,
)
from meta.scripts.init_auth import seed_role_permissions  # noqa: E402
from meta.services.permission_sync_service import (  # noqa: E402
    PermissionSyncService,
    derive_object_permissions,
)

_GUARDED_FILES = (
    os.path.join('meta', 'core', 'pii_access_audit.py'),
    os.path.join('meta', 'core', 'pii_reveal_grant.py'),
    os.path.join('meta', 'api', 'pii_reveal_api.py'),
)

#: 既有 5 个揭示权限码：不孤立改名，后续随角色模板/权限迁移批量收敛
_LEGACY_REVEAL_PERMISSIONS = frozenset({
    'person_identification:decrypt',
    'person_bank_account:decrypt',
    'person_document:sensitive_read',
    'dependent:decrypt',
    'candidate:sensitive_read',
})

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


def test_new_reveal_permission_codes_follow_sensitive_read_naming():
    """新对象揭示码统一 ``<object>:sensitive_read``；既有 5 码白名单；禁止新增 ``:decrypt``。"""
    violations = []
    for obj in registry.all():
        object_id = str(getattr(obj, 'id', '') or '')
        sources = (
            ('object', getattr(obj, 'semantics', None)),
        ) + tuple(
            ('field:%s' % (getattr(field, 'id', '') or ''), getattr(field, 'semantics', None))
            for field in (getattr(obj, 'fields', None) or [])
        )
        for where, semantics in sources:
            pii = getattr(semantics, 'pii', None) if semantics is not None else None
            if not isinstance(pii, dict):
                continue
            code = str(pii.get('reveal_permission') or '').strip()
            if not code:
                continue
            if code in _LEGACY_REVEAL_PERMISSIONS:
                continue
            if not code.endswith(':sensitive_read'):
                violations.append(
                    '%s.%s 声明了非规范揭示码 %r（须以 :sensitive_read 结尾）'
                    % (object_id, where, code))

    pii_targets.reset_cache()
    for object_id, targets in pii_targets.get_targets().items():
        for target in targets.values():
            code = target.permission
            if code in _LEGACY_REVEAL_PERMISSIONS:
                continue
            if not code.endswith(':sensitive_read'):
                violations.append(
                    '%s.%s 派生默认揭示码 %r（须显式声明 <object>:sensitive_read 或 revealable: false）'
                    % (object_id, target.field, code))

    assert not violations, '\n'.join(violations)


@pytest.fixture(autouse=True)
def _p2_relax_tenant_guard(monkeypatch):
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


def _create_permissions_table(conn):
    conn.execute(
        'CREATE TABLE permissions ('
        'id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT UNIQUE, '
        'name TEXT, resource_type TEXT, action TEXT)')
    conn.commit()


def _read_permission_codes(conn):
    return {row[0] for row in conn.execute('SELECT code FROM permissions')}


def test_derived_permissions_are_seeded(tmp_path):
    """[P2-③] 口径：派生 → ``sync_all()`` → 权限表内必须存在。

    YAML 声明即自动建码（新对象零迁移）；存量 v464 / v469 权限只增不删。
    """
    conn = _tds.new_compat_conn('pii_guard.db', tmp_path=tmp_path)
    _create_permissions_table(conn)
    assert migrate_v464(conn) is True
    assert migrate_v469(conn) is True

    legacy = _read_permission_codes(conn)

    ds = _tds.CompatSchemaDS(conn)
    PermissionSyncService(ds).sync_all()
    seeded = _read_permission_codes(conn)

    pii_targets.reset_cache()
    expected_pii = {
        target.permission
        for fields in pii_targets.get_targets().values()
        for target in fields.values()
    }

    # 1) 派生入口必须纳入 PII 揭示权限码（单一入口，不得旁路）
    derived_by_entry = {
        code
        for obj in registry.all()
        for code in derive_object_permissions(obj)
    }
    missing_entry = sorted(expected_pii - derived_by_entry)
    assert not missing_entry, '派生入口未纳入 PII 揭示权限码: %s' % missing_entry

    # 2) 同步后表内必须存在（自动建码，无需迁移）
    missing = sorted(expected_pii - seeded)
    assert not missing, '派生权限码未自动播种: %s' % missing

    # 3) 存量播种不得被删除
    dropped = sorted(legacy - seeded)
    assert not dropped, '存量权限码被删除: %s' % dropped


def test_pii_reveal_permissions_not_auto_granted_to_editor_viewer(tmp_path):
    """默认角色矩阵守卫：揭示码只建码不授权，editor/viewer 不得自动拿到。"""
    conn = _tds.new_compat_conn('pii_role_binding.db', tmp_path=tmp_path)
    conn.execute(
        'CREATE TABLE permissions ('
        'id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT UNIQUE, '
        'name TEXT, resource_type TEXT, action TEXT)')
    conn.execute(
        'CREATE TABLE permission_sets ('
        'id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT UNIQUE, name TEXT)')
    conn.execute(
        'CREATE TABLE permission_set_permissions ('
        'permission_set_id INTEGER, permission_id INTEGER, '
        'UNIQUE(permission_set_id, permission_id))')
    conn.executemany(
        'INSERT INTO permission_sets (code, name) VALUES (?, ?)',
        [('admin', '系统管理员'), ('editor', '编辑者'), ('viewer', '查看者')])
    conn.commit()

    ds = _tds.CompatSchemaDS(conn)
    PermissionSyncService(ds).sync_all()

    seed_role_permissions(conn)
    granted = {
        row['code']
        for row in conn.execute(
            'SELECT p.code FROM permission_set_permissions psp '
            'JOIN permissions p ON p.id = psp.permission_id '
            'JOIN permission_sets ps ON ps.id = psp.permission_set_id '
            "WHERE ps.code IN ('editor', 'viewer')")
    }

    for code in ('candidate:sensitive_read',
                 'order_contact:sensitive_read',
                 'esign_contact:sensitive_read'):
        assert code not in granted, '揭示码不得自动授予 editor/viewer: %s' % code


def test_new_pii_field_is_auto_seeded_without_migration(tmp_path):
    """[P2-③] 验收：临时 PII 字段声明 → 同步后出现 ``probe:decrypt``，且不自动授权。"""
    conn = _tds.new_compat_conn('probe.db', tmp_path=tmp_path)
    conn.execute(
        'CREATE TABLE permissions ('
        'id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT UNIQUE, '
        'name TEXT, resource_type TEXT, action TEXT)')
    conn.execute(
        'CREATE TABLE permission_sets ('
        'id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT UNIQUE, name TEXT)')
    conn.execute(
        'CREATE TABLE permission_set_permissions ('
        'permission_set_id INTEGER, permission_id INTEGER, '
        'UNIQUE(permission_set_id, permission_id))')
    conn.executemany(
        'INSERT INTO permission_sets (code, name) VALUES (?, ?)',
        [('admin', '系统管理员'), ('editor', '编辑者'), ('viewer', '查看者')])
    conn.commit()

    probe = SimpleNamespace(
        id='probe',
        actions=[],
        fields=[SimpleNamespace(
            id='secret',
            semantics=SimpleNamespace(
                pii={'reveal_permission': 'probe:decrypt'}))],
        semantics=SimpleNamespace(pii={}),
        get_permission_label=lambda suffix: 'probe:%s' % suffix,
    )
    assert 'probe:decrypt' in derive_object_permissions(probe)

    ds = _tds.CompatSchemaDS(conn)
    registry.register(probe)
    try:
        result = PermissionSyncService(ds).sync_for_object('probe')
        assert 'probe:decrypt' in result['created']
    finally:
        registry.unregister('probe')

    assert conn.execute(
        "SELECT 1 FROM permissions WHERE code = 'probe:decrypt'").fetchone()

    # 默认拒绝：自动建码不得被角色白名单顺带授予
    seed_role_permissions(conn)
    bound = conn.execute(
        'SELECT 1 FROM permission_set_permissions psp '
        'JOIN permissions p ON p.id = psp.permission_id '
        "WHERE p.code = 'probe:decrypt'").fetchone()
    assert bound is None, 'decrypt 权限不得自动绑定任何角色'


def _read_source(relative_path):
    with open(os.path.join(_PROJECT_ROOT, relative_path), 'r',
              encoding='utf-8') as handle:
        return handle.read()


_PARAM_DEF_DDL = (
    'CREATE TABLE control_parameter_defs ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT UNIQUE, name TEXT, '
    'domain TEXT, value_type TEXT, target_bo TEXT, default_value TEXT, '
    'status TEXT, description TEXT, created_at TEXT)'
)
_PARAM_VALUE_DDL = (
    'CREATE TABLE control_parameter_values ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, control_parameter_id INTEGER, '
    'value TEXT, status TEXT, specificity_rank INTEGER)'
)


def test_policy_parameters_are_seeded_with_valid_defaults(tmp_path):
    """[P2-②] 两条参数定义存在，默认值 60/300 且在代码声明的合法范围内。"""
    conn = _tds.new_compat_conn('pii_policy_params.db', tmp_path=tmp_path)
    conn.execute(_PARAM_DEF_DDL)
    conn.execute(_PARAM_VALUE_DDL)
    conn.commit()

    assert migrate_v470(conn) is True
    assert verify_v470(conn) is True

    rows = {
        row[0]: row[1] for row in conn.execute(
            'SELECT code, default_value FROM control_parameter_defs')}

    assert int(rows[RATE_LIMIT_PARAM]) == 60
    assert int(rows[GRANT_TTL_PARAM]) == 300
    low, high = RATE_LIMIT_BOUNDS
    assert low <= int(rows[RATE_LIMIT_PARAM]) <= high
    low, high = GRANT_TTL_BOUNDS
    assert low <= int(rows[GRANT_TTL_PARAM]) <= high


def test_policy_modules_have_no_duplicated_defaults():
    """[P2-②] 默认值只存在于参数定义，模块不得保留同名常量或参数默认值。"""
    for relative_path in _GUARDED_FILES:
        source = _read_source(relative_path)
        assert 'RATE_LIMIT_PER_HOUR' not in source, relative_path
        assert 'GRANT_TTL_SECONDS' not in source, relative_path

    grant_source = _read_source(os.path.join('meta', 'core',
                                             'pii_reveal_grant.py'))
    assert not re.search(r'ttl_seconds\s*:\s*int\s*=', grant_source), (
        'issue_grant 不得再提供 ttl_seconds 默认值')

    # 函数默认参数里也不得再出现 60 / 300 这类硬编码策略值
    for relative_path in ('meta/core/pii_access_audit.py',
                          'meta/core/pii_reveal_grant.py'):
        tree = ast.parse(_read_source(relative_path))
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            defaults = list(node.args.defaults)
            defaults += [item for item in node.args.kw_defaults if item]
            for default in defaults:
                if isinstance(default, ast.Constant):
                    assert default.value not in (60, 300), (
                        '%s.%s 存在硬编码策略默认值 %r'
                        % (relative_path, node.name, default.value))