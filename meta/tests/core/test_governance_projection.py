# -*- coding: utf-8 -*-
"""治理控制面只读投影 PoC 与权限单源契约测试（TG-0.3/TG-0.4 / PR-0.3）。"""
from __future__ import annotations

import pytest

from meta.core import governance_permissions_contract as perm
from meta.core import governance_projection as projection
from meta.core.extension_package_contract import INSTALLATION_TABLE
from meta.core.master_data_seed_contract import SEED_LEDGER_TABLE
from tools.lib.package_delivery_contract import PACKAGE_LEDGER_TABLE

pytestmark = pytest.mark.unit

SHA = 'b' * 64


class _FakeDS:
    """只读假数据源：仅允许 SELECT，参数化过滤 tenant_id/env。"""

    def __init__(self, rows_by_table, unavailable=()):
        self.rows_by_table = rows_by_table
        self.unavailable = set(unavailable)
        self.calls = []

    def query(self, sql, params=()):
        self.calls.append((sql, tuple(params)))
        if not sql.lstrip().upper().startswith('SELECT'):
            raise AssertionError('投影不得执行非 SELECT 语句: %s' % sql)
        for table in self.unavailable:
            if 'FROM {0}'.format(table) in sql:
                raise RuntimeError('no such table: %s' % table)
        table = None
        for name in self.rows_by_table:
            if 'FROM {0}'.format(name) in sql:
                table = name
                break
        rows = [dict(row) for row in self.rows_by_table.get(table, ())]
        values = list(params)
        if 'tenant_id = ?' in sql and values:
            tenant = values.pop(0)
            rows = [row for row in rows if row.get('tenant_id') == tenant]
        if 'env = ?' in sql and values:
            env = values.pop(0)
            rows = [row for row in rows if row.get('env') == env]
        return rows


def _rows_by_table():
    return {
        PACKAGE_LEDGER_TABLE: [{
            'id': 11, 'tenant_id': 1, 'env': 'production',
            'package_code': 'acme.industry.erp',
            'package_type': 'industry', 'version': '1.2.0',
            'package_sha256': SHA, 'plan_hash': SHA,
            'status': 'applied', 'operator': 'u1',
            'approval': 'approved', 'updated_at': '2026-12-20T10:00:00',
        }],
        SEED_LEDGER_TABLE: [{
            'id': 21, 'tenant_id': 1, 'env': 'production',
            'seed_code': 'platform.base', 'version': '1.0.0',
            'seed_sha256': SHA, 'plan_hash': SHA,
            'status': 'partial', 'applied_by': 'u2',
            'applied_at': '2026-12-20T11:00:00',
        }],
        INSTALLATION_TABLE: [{
            'id': 31, 'tenant_id': 2, 'publisher': 'acme',
            'namespace': 'platform', 'package_code': 'acme.industry.erp',
            'installed_version': '1.2.0', 'package_type': 'industry',
            'status': 'installed', 'updated_at': '2026-12-20T12:00:00',
        }],
    }


def _release_records():
    return [
        {
            'id': 'rel-1', 'env': 'production', 'action': 'prod-deploy',
            'version': '0.9.5', 'artifact_sha256': SHA, 'operator': 'ops',
            'approval': {'deploy': True, 'rollback': False,
                         'migration': None, 'secret': 'x'},
            'result': 'DEPLOYED', 'finished_at': '2026-12-20T13:00:00',
        },
        {
            'id': 'rel-2', 'env': 'production', 'action': 'prod-rollback',
            'version': '0.9.4', 'operator': 'ops',
            'result': 'ROLLED_BACK', 'finished_at': '2026-12-20T14:00:00',
        },
    ]


def test_projection_aggregates_ledgers_and_release_history_read_only():
    ds = _FakeDS(_rows_by_table())
    result = projection.project_virtual_changes(
        ds, release_records=_release_records())
    assert result['read_only'] is True
    assert result['total'] == 5
    assert result['counts'] == {
        PACKAGE_LEDGER_TABLE: 1,
        SEED_LEDGER_TABLE: 1,
        INSTALLATION_TABLE: 1,
        'release_history': 2,
    }
    assert all(
        source['available'] is True
        for source in result['sources'].values())
    by_code = {item['change_code']: item for item in result['items']}
    package = by_code['LDG-PKG-11']
    assert package['change_type'] == 'extension_package'
    assert package['status'] == 'applied'
    assert package['result_ref'] == '%s:11' % PACKAGE_LEDGER_TABLE
    seed = by_code['LDG-SEED-21']
    assert seed['change_type'] == 'seed'
    assert seed['status'] == 'partially_applied'
    install = by_code['LDG-EPI-31']
    assert install['source_deployment_id'] is None
    assert install['status'] == 'applied'
    release = by_code['LDG-REL-rel-1']
    assert release['change_type'] == 'code_release'
    assert release['status'] == 'applied'
    assert release['approval'] == {
        'deploy': True, 'rollback': False, 'migration': None}
    assert by_code['LDG-REL-rel-2']['status'] == 'rolled_back'
    # 不泄露 payload 列/原始 approval 敏感键
    for item in result['items']:
        for forbidden in ('components_json', 'result_json', 'managed_json',
                          'payload', 'secret'):
            assert forbidden not in item
        assert item['projection_only'] is True
    assert all(
        sql.lstrip().upper().startswith('SELECT')
        for sql, _params in ds.calls)


def test_projection_is_idempotent_and_release_order_independent():
    ds = _FakeDS(_rows_by_table())
    first = projection.project_virtual_changes(
        ds, release_records=_release_records())
    second = projection.project_virtual_changes(
        ds, release_records=_release_records())
    assert first['items'] == second['items']
    reversed_result = projection.project_virtual_changes(
        _FakeDS(_rows_by_table()),
        release_records=list(reversed(_release_records())))
    assert reversed_result['items'] == first['items']


def test_projection_degrades_gracefully_when_sources_missing():
    ds = _FakeDS({}, unavailable=(
        PACKAGE_LEDGER_TABLE, SEED_LEDGER_TABLE, INSTALLATION_TABLE))
    result = projection.project_virtual_changes(ds)
    assert result['items'] == []
    assert result['total'] == 0
    for name in (PACKAGE_LEDGER_TABLE, SEED_LEDGER_TABLE, INSTALLATION_TABLE):
        assert result['sources'][name]['available'] is False
    codes = [item['code'] for item in result['warnings']]
    assert codes.count('PROJECTION_SOURCE_UNAVAILABLE') == 3


def test_projection_filters_limit_and_unmapped_status_warning():
    rows = _rows_by_table()
    rows[PACKAGE_LEDGER_TABLE].append({
        'id': 12, 'tenant_id': 2, 'env': 'staging',
        'package_code': 'acme.industry.erp', 'package_type': 'industry',
        'version': '1.3.0', 'package_sha256': SHA, 'plan_hash': SHA,
        'status': 'weird_status', 'operator': 'u1',
        'updated_at': '2026-12-20T15:00:00',
    })
    result = projection.project_virtual_changes(
        _FakeDS(rows), tenant_id=1, env='production')
    assert {item['change_code'] for item in result['items']} == {
        'LDG-PKG-11', 'LDG-SEED-21'}
    limited = projection.project_virtual_changes(
        _FakeDS(_rows_by_table()), limit=2)
    assert len(limited['items']) == 2
    assert limited['total'] == 3
    warned = projection.project_virtual_changes(_FakeDS(rows))
    assert any(
        warning['code'] == 'PROJECTION_STATUS_UNMAPPED'
        and warning['source'] == PACKAGE_LEDGER_TABLE
        for warning in warned['warnings'])
    with pytest.raises(ValueError):
        projection.project_virtual_changes(
            _FakeDS(_rows_by_table()), limit=-1)


# ---------------------------- TG-0.4 权限单源 ----------------------------
def test_governance_permission_codes_single_source():
    codes = perm.all_governance_permission_codes()
    assert len(codes) == len(set(codes))
    assert set(perm.GOVERNANCE_PERMISSION_CODES) == {
        'governance:approve', 'governance:admin', 'registry:publish'}
    assert set(perm.REUSED_PERMISSION_CODES) == {
        'rule_center:read', 'rule_center:write'}
    assert perm.is_governance_permission('governance:approve') is True
    assert perm.is_governance_permission('unknown:code') is False
    assert perm.validate_permission_code('registry:publish') == \
        'registry:publish'
    with pytest.raises(perm.GovernancePermissionError) as exc_info:
        perm.validate_permission_code('unknown:code')
    assert exc_info.value.code == 'GOVERNANCE_PERMISSION_UNKNOWN'


def test_governance_role_permissions_no_default_escalation():
    granted = perm.validate_role_permissions(
        'release_approver', ['governance:approve'])
    assert granted == ('governance:approve',)
    with pytest.raises(perm.GovernancePermissionError) as exc_info:
        perm.validate_role_permissions(
            'release_approver', ['governance:approve', 'governance:admin'])
    assert exc_info.value.code == 'GOVERNANCE_ROLE_ESCALATION'
    with pytest.raises(perm.GovernancePermissionError):
        perm.validate_role_permissions('default_developer', ['governance:approve'])

# --- P2 PG 兼容（批 60）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
