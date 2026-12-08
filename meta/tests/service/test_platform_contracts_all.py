# ALLOW_RAW_SQL: 构造临时 permissions 表，验证 v301 播种与幂等
# -*- coding: utf-8 -*-
"""平台通用件契约单测合并版（unit）。

覆盖:
  1. 事件名词表：格式校验 + 保留事件登记（§6.5.3）
  2. 关联角色词表：存量业务值不可删 + 平台通用值 + 历史值归一（§6.5.4）
  3. 附件目标声明式白名单：BO YAML `attachment.enabled` 解析（§6.5.5）
  4. table_const 闸门：服务层表名字面量只能在基线内
  5. 平台检查统一入口与单一事实源守卫（种子清单棘轮 / 豁免留痕 / 订阅解析单源）
  6. 平台级（跨租户）权限码：命名契约 + 判定 + v301 播种

合并来源: test_platform_common_contracts.py / test_platform_table_const.py /
          test_platform_single_source.py / test_platform_permissions.py
"""

import os
import sqlite3

import pytest

pytestmark = pytest.mark.unit

from meta.api.auth_api import _can_switch_tenant
from meta.core import bo_completeness
from meta.core import platform_permissions as pp
from meta.core.change_event_types import parse_subscription_types
from meta.core.event_names import (
    ALL_EVENTS,
    BO_STATUS_CHANGED,
    EventNameError,
    is_known_event,
    validate_event_name,
)
from meta.core.link_roles import (
    BUSINESS_ROLES,
    DEFAULT_ROLE,
    FALLBACK_ROLE,
    GENERIC_ROLES,
    LINK_ROLES,
    LinkRoleError,
    normalize_link_role,
    validate_link_role,
)
from meta.migrations import v301__platform_permissions as v301
from meta.tools import platform_check
from meta.tools.platform_check import ERROR, collect_table_const


# ── 来源 test_platform_common_contracts.py：M1-02 / M1-03 / M1-04 平台通用件契约 ──

# ─────────────────────────────────────────────── M1-02 事件词表

def test_event_name_accepts_snake_and_dotted():
    assert validate_event_name('outbound_completed') == 'outbound_completed'
    assert validate_event_name('bo.status_changed') == 'bo.status_changed'


@pytest.mark.parametrize('bad', ['', None, 'Bad Name', 'Upper', 'a' * 65,
                                 'with-dash', '1leading'])
def test_event_name_rejects_malformed(bad):
    with pytest.raises(EventNameError):
        validate_event_name(bad)


def test_reserved_event_registered():
    assert BO_STATUS_CHANGED == 'bo.status_changed'
    assert is_known_event(BO_STATUS_CHANGED)
    assert BO_STATUS_CHANGED in ALL_EVENTS


# ─────────────────────────────────────────────── M1-03 关联角色词表

def test_business_roles_preserved():
    # 存量 6 值不可删：历史行 + attachment_link.yaml UI 选项依赖
    for role in ('primary', 'supporting', 'signed', 'invoice_image',
                 'contract', 'other'):
        assert role in BUSINESS_ROLES
        assert role in LINK_ROLES


def test_generic_roles_available():
    for role in ('attachment', 'reference', 'evidence', 'generated',
                 'related'):
        assert role in GENERIC_ROLES
    assert DEFAULT_ROLE in LINK_ROLES
    assert FALLBACK_ROLE in LINK_ROLES


def test_validate_link_role():
    assert validate_link_role('primary') == 'primary'
    assert validate_link_role('generated') == 'generated'
    with pytest.raises(LinkRoleError):
        validate_link_role('unknown_role')
    with pytest.raises(LinkRoleError):
        validate_link_role('')


def test_normalize_link_role_falls_back():
    assert normalize_link_role('primary') == 'primary'
    assert normalize_link_role('legacy_unknown') == FALLBACK_ROLE
    assert normalize_link_role(None) == FALLBACK_ROLE


# ─────────────────────────────────────────────── M1-04 附件目标白名单

def _load(schema_name):
    from meta.core.yaml_loader import (
        get_yaml_schema_dir,
        load_yaml_file,
        parse_aspects_yaml,
        parse_shared_properties,
    )
    import os

    schema_dir = get_yaml_schema_dir()
    return load_yaml_file(
        os.path.join(schema_dir, schema_name),
        parse_shared_properties(schema_dir),
        parse_aspects_yaml(schema_dir),
    )


@pytest.mark.parametrize('schema,max_mb', [
    ('purchase_order.yaml', 20),
    ('transfer_order.yaml', 20),
    ('work_order.yaml', 20),
    ('print_run.yaml', 50),  # D-PC-06 打印归档
])
def test_attachment_declared(schema, max_mb):
    obj = _load(schema)
    assert obj is not None, schema
    assert obj.attachment_enabled is True
    assert obj.attachment_max_size_mb == max_mb


def test_attachment_undeclared_defaults_false():
    obj = _load('user.yaml')
    assert obj is not None
    assert obj.attachment_enabled is False
    assert obj.attachment_max_size_mb is None
    assert obj.attachment_allowed_mime == []


# ── 来源 test_platform_table_const.py：table_const 闸门 ──

def _write_service(root, name, content):
    services = root / 'services'
    services.mkdir(parents=True, exist_ok=True)
    (services / name).write_text(content, encoding='utf-8')


def test_literal_table_constant_is_error(tmp_path):
    _write_service(tmp_path, 'demo_service.py', "DEMO_TABLE = 'demo_rows'\n")

    issues = collect_table_const(tmp_path)

    assert [item['item'] for item in issues] == ['DEMO_TABLE']
    assert issues[0]['level'] == ERROR
    assert issues[0]['mechanism'] == 'table_const'


def test_resolver_table_constant_is_allowed(tmp_path):
    _write_service(
        tmp_path, 'demo_service.py',
        "from meta.core.metadata_resolver import MetadataResolver\n"
        "DEMO_TABLE = MetadataResolver.get_table_name('demo') or 'demo_rows'\n")

    assert collect_table_const(tmp_path) == []


def test_non_table_assignment_is_ignored(tmp_path):
    _write_service(tmp_path, 'demo_service.py', "DEMO_TABLE_NAME = 'x'\nTABLE = 'y'\n")

    assert collect_table_const(tmp_path) == []


# ── 来源 test_platform_single_source.py：平台检查统一入口与单一事实源守卫 ──

class _Rows:
    """极简句柄：只为校验函数提供查询结果，不触碰真实数据库。"""

    def __init__(self, rows):
        self._rows = rows

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)


class _FakeHandle:
    def __init__(self, subscriptions):
        self._subscriptions = subscriptions

    def execute(self, sql, params=None):
        if 'sqlite_master' in sql:
            return _Rows([('change_subscriptions',)])
        return _Rows(self._subscriptions)

    def close(self):
        pass


#: 冻结的种子需求清单：只允许减少（迁移到 YAML `seeds:`），禁止新增 Python 条目。
LEGACY_SEED_REQUIREMENTS = frozenset({
    'purchase_contract', 'sales_contract', 'sales_quotation', 'purchase_order',
    'customer_invoice', 'receipt', 'transfer_shipment', 'transfer_order',
    'project', 'requisition', 'service_request', 'shipment', 'work_order',
})


class TestSingleSource:

    def test_seed_requirements_do_not_grow(self):
        added = set(bo_completeness.BO_SEED_REQUIREMENTS) - LEGACY_SEED_REQUIREMENTS
        assert not added, (
            '新 BO 请写 YAML `seeds:`，禁止在 BO_SEED_REQUIREMENTS 新增：{0}'
            .format(sorted(added)))

    def test_subscription_parser_is_shared(self):
        assert parse_subscription_types('["created", "update"]') == ('created', 'updated')
        assert parse_subscription_types('create,state_change') == ('created', 'state_changed')
        assert parse_subscription_types(None) == ()


class TestExemptionTraceability:

    def test_valid_exemption_active(self, monkeypatch):
        monkeypatch.setattr(bo_completeness, 'EXEMPTIONS', {
            'x': ('reason', 'owner', 'justification', 'PM', '2099-01-01')})
        active, note = bo_completeness._exemption_state('x')
        assert active is True
        assert 'approved_by=PM' in note

    def test_missing_justification_inactive(self, monkeypatch):
        monkeypatch.setattr(bo_completeness, 'EXEMPTIONS', {
            'x': ('reason', 'owner', '  ', 'PM', '2099-01-01')})
        active, note = bo_completeness._exemption_state('x')
        assert active is False
        assert 'justification' in note

    def test_missing_approver_inactive(self, monkeypatch):
        monkeypatch.setattr(bo_completeness, 'EXEMPTIONS', {
            'x': ('reason', 'owner', 'justification', '', '2099-01-01')})
        active, note = bo_completeness._exemption_state('x')
        assert active is False
        assert 'approved_by' in note

    def test_expired_inactive(self, monkeypatch):
        monkeypatch.setattr(bo_completeness, 'EXEMPTIONS', {
            'x': ('reason', 'owner', 'justification', 'PM', '2000-01-01')})
        active, note = bo_completeness._exemption_state('x')
        assert active is False
        assert '过期' in note


class TestPlatformCheck:

    def test_collect_schema_shape(self):
        issues = platform_check.collect_schema()
        assert isinstance(issues, list)
        for issue in issues:
            assert issue['mechanism'] == 'schema'
            assert issue['level'] in (platform_check.ERROR, platform_check.WARN)
            assert {'bo', 'item', 'message'} <= set(issue)

    def test_subscription_unknown_type_flagged(self):
        handle = _FakeHandle([
            ('s1', '["created", "updated"]'),
            ('s2', 'create,update'),
            ('s3', '["created", "bogus"]'),
        ])
        issues = platform_check.collect_subscriptions(handle)
        assert len(issues) == 1
        assert issues[0]['bo'] == 's3'
        assert issues[0]['level'] == platform_check.ERROR


# ── 来源 test_platform_permissions.py：平台级（跨租户）权限码 ──

def _perm_db(tmp_path):
    path = tmp_path / 'perm.db'
    conn = sqlite3.connect(str(path))
    conn.execute(
        'CREATE TABLE permissions (id INTEGER PRIMARY KEY AUTOINCREMENT, '
        'code VARCHAR(200) UNIQUE NOT NULL, name VARCHAR(200) NOT NULL, '
        'resource_type VARCHAR(200), action VARCHAR(200))')
    conn.commit()
    conn.close()
    return path


def test_platform_permission_naming():
    assert pp.TENANT_SWITCH.startswith(pp.PLATFORM_PERMISSION_PREFIX)
    assert pp.is_platform_permission(pp.TENANT_SWITCH)
    assert not pp.is_platform_permission('migration:plan')
    # 每个平台码都必须能拆成 resource_type='platform' + 非空 action
    for code, _name in pp.PLATFORM_PERMISSIONS:
        resource_type, action = code.split('.', 1)
        assert resource_type == 'platform'
        assert action


def test_has_platform_permission():
    assert pp.has_platform_permission(['*'], pp.TENANT_SWITCH)
    assert pp.has_platform_permission([pp.TENANT_SWITCH], pp.TENANT_SWITCH)
    assert not pp.has_platform_permission(['migration:apply'], pp.TENANT_SWITCH)
    assert not pp.has_platform_permission([], pp.TENANT_SWITCH)


def test_can_switch_tenant_uses_platform_code():
    assert _can_switch_tenant(['*']) is True
    assert _can_switch_tenant([pp.TENANT_SWITCH]) is True
    assert _can_switch_tenant(['rule_center:read']) is False
    assert _can_switch_tenant(None) is False


def test_v301_seeds_permission_idempotently(tmp_path):
    db = _perm_db(tmp_path)

    assert v301.migrate(str(db)) is True
    assert v301.migrate(str(db)) is True
    assert v301.verify(str(db)) is True

    conn = sqlite3.connect(str(db))
    row = conn.execute(
        'SELECT name, resource_type, action FROM permissions WHERE code=?',
        [pp.TENANT_SWITCH]).fetchone()
    conn.close()
    assert row is not None
    assert row[1] == 'platform' and row[2] == 'tenant.switch'


def test_v301_verify_detects_missing(tmp_path):
    assert v301.verify(str(_perm_db(tmp_path))) is False