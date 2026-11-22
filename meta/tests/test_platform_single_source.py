# -*- coding: utf-8 -*-
"""[PLAT-01 2026-11-22] 平台检查统一入口与单一事实源守卫。

覆盖：
  1. 种子需求清单「只减不增」棘轮；
  2. 豁免必须留痕（justification / approved_by / expire）；
  3. 事件类型解析规则单源（change_event_types.parse_subscription_types）；
  4. 订阅引用未登记事件类型 → ERROR。
"""
import pytest

from meta.core import bo_completeness
from meta.core.change_event_types import parse_subscription_types
from meta.tools import platform_check

pytestmark = pytest.mark.unit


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
