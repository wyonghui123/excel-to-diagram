# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: L25 S4 管理服务测试需建临时库、校验 revision 与 audit_logs 落库。
"""L25 S4：规则生命周期/版本/审计/权限 + 码表管理 + v673/v674 迁移。"""
from __future__ import annotations

import json

import pytest

from meta.core import doc_flow_lookup_store as lookup_store
from meta.core.doc_flow_rule_store import (
    ensure_doc_flow_rule_table, get_rule, upsert_rules,
)
from meta.migrations import (
    v673__doc_flow_rule_revision as v673,
    v674__doc_flow_permissions as v674,
)
from meta.services.doc_flow_rule_admin_service import DocFlowRuleAdminService
from meta.services.doc_flow_service import DocFlowServiceError
from meta.tests.shared.db_schema import create_audit_logs

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _p2_relax_tenant_guard(monkeypatch):
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)
    yield


def _rule(rule_id='test_rule', **overrides):
    rule = {
        'rule_id': rule_id,
        'source_bo': 'shipment_line',
        'target_bo': 'inventory_transaction',
        'source_qty_field': 'qty',
        'target_qty_field': 'qty',
        'pool': 'inventory_issue',
    }
    rule.update(overrides)
    return rule


@pytest.fixture()
def conn(tmp_path):
    from meta.core import db_backends as _p2_db
    from meta.tests import test_db_support as _tds

    c = _tds.new_compat_conn('admin.db', tmp_path=tmp_path)
    ensure_doc_flow_rule_table(c)
    create_audit_logs(c)
    if _p2_db.resolve_test_backend() == _p2_db.BACKEND_PG:
        for col in ('object_id', 'parent_object_id', 'user_id'):
            c.execute(
                'ALTER TABLE audit_logs ALTER COLUMN %s TYPE TEXT' % col)
    c.commit()
    yield c
    c.close()


def _audit_rows(conn):
    rows = conn.execute(
        "SELECT object_type, object_id, action, extra_data FROM audit_logs "
        "ORDER BY id").fetchall()
    result = []
    for object_type, object_id, action, extra in rows:
        if isinstance(extra, dict):
            parsed = extra
        elif extra:
            parsed = json.loads(extra)
        else:
            parsed = {}
        result.append({
            'object_type': object_type, 'object_id': str(object_id),
            'action': action, 'extra': parsed,
        })
    return result


def test_draft_does_not_affect_effective_and_publish_updates(conn):
    admin = DocFlowRuleAdminService(conn)
    draft = admin.save_draft(_rule(), actor='tester',
                             change_summary='初始草稿')
    assert draft['version_no'] == 1
    assert draft['status'] == 'draft'
    # 草稿不影响运行期 effective
    assert get_rule(conn, 'test_rule', tenant_id=0) is None
    assert admin.list_revisions('test_rule')['revisions'][0]['status'] == 'draft'

    published = admin.publish('test_rule', actor='tester',
                              expected_version=1)
    assert published['status'] == 'active'
    assert published['version_no'] == 1
    effective = get_rule(conn, 'test_rule', tenant_id=0)
    assert effective['status'] == 'active'
    assert effective['pool'] == 'inventory_issue'

    revs = admin.list_revisions('test_rule')['revisions']
    assert revs[0]['version_no'] == 1
    assert revs[0]['status'] == 'published'
    assert revs[0]['published_by'] == 'tester'

    audits = _audit_rows(conn)
    assert any(a['action'] == 'publish' and a['object_type'] == 'doc_flow_rule'
               for a in audits)
    publish_audit = [a for a in audits if a['action'] == 'publish'][0]
    extra = publish_audit['extra']
    assert extra['actor'] == 'tester'
    assert extra['tenant_id'] == 0
    assert extra['resource_type'] == 'doc_flow_rule'
    assert extra['resource_id'] == 'test_rule'
    assert extra['revision'] == 1
    assert extra['after_hash'] and extra['before_hash'] == ''


def test_publish_conflict_409_and_update_draft(conn):
    admin = DocFlowRuleAdminService(conn)
    admin.save_draft(_rule(pool='inventory_issue'))
    admin.publish('test_rule', expected_version=1)

    # 再建草稿 v2
    draft2 = admin.save_draft(_rule(pool='inventory_return'), actor='tester')
    assert draft2['version_no'] == 2
    # 并发期望旧版本 -> 409
    with pytest.raises(DocFlowServiceError) as exc:
        admin.publish('test_rule', expected_version=1)
    assert exc.value.code == 'DOC_FLOW_RULE_VERSION_CONFLICT'
    assert exc.value.status == 409
    # 更新草稿（expected_version=2），不新增版本
    updated = admin.update_draft(
        'test_rule', _rule(pool='inventory_return', condition='qty > 1'),
        expected_version=2)
    assert updated['version_no'] == 2
    published = admin.publish('test_rule', expected_version=2)
    assert published['version_no'] == 2
    assert published['pool'] == 'inventory_return'
    # 旧版本归档，新版本 published
    statuses = {r['version_no']: r['status'] for r in
                admin.list_revisions('test_rule')['revisions']}
    assert statuses == {2: 'published', 1: 'archived'}
    assert get_rule(conn, 'test_rule', tenant_id=0)['condition'] == 'qty > 1'


def test_rollback_creates_new_version_and_restores_old_snapshot(conn):
    admin = DocFlowRuleAdminService(conn)
    admin.save_draft(_rule(pool='inventory_issue', condition='qty > 0'))
    admin.publish('test_rule')
    admin.save_draft(_rule(pool='inventory_return', condition='qty > 5'))
    admin.publish('test_rule')
    assert get_rule(conn, 'test_rule', tenant_id=0)['pool'] == 'inventory_return'

    rolled = admin.rollback('test_rule', 1, actor='tester')
    assert rolled['version_no'] == 3
    assert rolled['pool'] == 'inventory_issue'
    assert rolled['based_on_version'] == 1
    effective = get_rule(conn, 'test_rule', tenant_id=0)
    assert effective['pool'] == 'inventory_issue'
    assert effective['condition'] == 'qty > 0'
    diff = admin.diff('test_rule', 2, 3)
    fields = {item['field'] for item in diff['changes']}
    assert {'pool', 'condition'} <= fields
    snap = admin.snapshot('test_rule', 3)
    assert snap['snapshot']['pool'] == 'inventory_issue'
    audit = [a for a in _audit_rows(conn) if a['action'] == 'rollback'][0]
    assert audit['extra']['revision'] == 3


def test_deprecate_and_tenant_isolation(conn):
    admin = DocFlowRuleAdminService(conn)
    # 平台基线
    admin.save_draft(_rule(pool='inventory_issue'), tenant_id=0)
    admin.publish('test_rule', tenant_id=0)

    # 租户覆盖独立版本
    tenant_rule = _rule(pool='inventory_return')
    admin.save_draft(tenant_rule, tenant_id=5)
    pub = admin.publish('test_rule', tenant_id=5)
    assert pub['version_no'] == 1
    assert pub['tenant_id'] == 5
    assert get_rule(conn, 'test_rule', tenant_id=5)['pool'] == 'inventory_return'
    assert get_rule(conn, 'test_rule', tenant_id=0)['pool'] == 'inventory_issue'
    assert get_rule(conn, 'test_rule', tenant_id=9)['pool'] == 'inventory_issue'

    detail = admin.get_detail('test_rule', tenant_id=5)
    assert detail['source'] == 'tenant_override'
    assert detail['version_no'] == 1
    detail0 = admin.get_detail('test_rule', tenant_id=0)
    assert detail0['source'] == 'platform'

    # 停用租户覆盖：不影响平台
    deprecated = admin.deprecate('test_rule', tenant_id=5, actor='tester')
    assert deprecated['status'] == 'deprecated'
    assert get_rule(conn, 'test_rule', tenant_id=5)['status'] == 'deprecated'
    assert get_rule(conn, 'test_rule', tenant_id=0)['status'] == 'active'
    # 重复停用 -> NOT_ACTIVE
    with pytest.raises(DocFlowServiceError) as exc:
        admin.deprecate('test_rule', tenant_id=5)
    assert exc.value.code == 'DOC_FLOW_RULE_NOT_ACTIVE'
    actions = [a['action'] for a in _audit_rows(conn)]
    assert actions.count('deprecate') == 1


def test_publish_invalid_rule_rejected(conn):
    admin = DocFlowRuleAdminService(conn)
    admin.save_draft(_rule(pool='nonexistent_pool'))
    with pytest.raises(DocFlowServiceError) as exc:
        admin.publish('test_rule')
    assert exc.value.code == 'DOC_FLOW_RULE_INVALID'
    assert exc.value.status == 400
    issues = exc.value.details.get('issues') or []
    assert issues and issues[0]['path'] == 'pool'


def test_lookup_admin_audit_and_tenant_fallback(conn):
    admin = DocFlowRuleAdminService(conn)
    lookup_store.upsert_lookup_values(conn, [
        {'lookup_code': 'unit', 'source_value': 'kg', 'target_value': 'KG'},
    ], tenant_id=0)
    conn.commit()
    result = admin.replace_lookup('unit', [
        {'source_value': 'kg', 'target_value': 'KILOGRAM'},
        {'source_value': 'box', 'target_value': 'BOX'},
    ], tenant_id=5, actor='tester')
    assert result['written'] == 2
    assert lookup_store.resolve_lookup(conn, 'unit', 'kg', tenant_id=5) == 'KILOGRAM'
    assert lookup_store.resolve_lookup(conn, 'unit', 'kg', tenant_id=9) == 'KG'
    detail = admin.get_lookup('unit', tenant_id=5, effective=True)
    assert detail['values']['box'] == 'BOX'
    audits = [a for a in _audit_rows(conn) if a['action'] == 'lookup_replace']
    assert len(audits) == 1
    extra = audits[0]['extra']
    assert extra['resource_type'] == 'doc_flow_lookup'
    assert extra['resource_id'] == 'unit'
    assert extra['tenant_id'] == 5
    assert extra['before_hash'] and extra['after_hash']

    # 删除租户覆盖后回落平台
    deleted = admin.delete_lookup('unit', tenant_id=5, actor='tester')
    assert deleted['deleted'] == 2
    assert deleted['effective'] == {'kg': 'KG'}
    assert admin.get_lookup('unit', tenant_id=5)['platform_items']
    delete_audit = [a for a in _audit_rows(conn) if a['action'] == 'lookup_delete']
    assert len(delete_audit) == 1


def test_service_permission_denied_with_user_context(conn, monkeypatch):
    from meta.services import doc_flow_permissions as perms
    monkeypatch.setattr(
        perms, 'current_user_info',
        lambda: {'user_id': 9, 'username': 'reader', 'permissions': []})
    admin = DocFlowRuleAdminService(conn)
    with pytest.raises(DocFlowServiceError) as exc:
        admin.save_draft(_rule())
    assert exc.value.code == 'DOC_FLOW_FORBIDDEN'
    assert exc.value.status == 403
    # 有 manage 权限可操作
    monkeypatch.setattr(
        perms, 'current_user_info',
        lambda: {'user_id': 1, 'username': 'mgr',
                 'permissions': ['doc_flow_rule:manage']})
    assert admin.save_draft(_rule())['status'] == 'draft'


def test_v673_migration_backfills_baseline_and_idempotent(tmp_path):
    from meta.tests import test_db_support as _tds

    c = _tds.new_compat_conn('mig673.db', tmp_path=tmp_path)
    try:
        ensure_doc_flow_rule_table(c)
        upsert_rules(c, [_rule('legacy_rule')])
        c.commit()

        assert v673.migrate_conn(c) is True
        assert v673.verify_conn(c) is True
        rows = c.execute(
            "SELECT tenant_id, rule_id, version_no, status, snapshot_json "
            "FROM doc_flow_rule_revision").fetchall()
        assert len(rows) == 1
        assert rows[0][:4] == (0, 'legacy_rule', 1, 'published')
        raw_snap = rows[0][4]
        snap = raw_snap if isinstance(raw_snap, dict) else json.loads(raw_snap)
        assert snap['rule_id'] == 'legacy_rule'
        assert snap['pool'] == 'inventory_issue'
        # 重复执行幂等
        assert v673.migrate_conn(c) is True
        assert c.execute(
            "SELECT COUNT(*) FROM doc_flow_rule_revision").fetchone()[0] == 1
        # 回滚删除版本表但保留规则
        from meta.migrations._migration_schema import has_table
        assert v673.rollback_conn(c) is True
        assert has_table(c, 'doc_flow_rule_revision') is False
        assert has_table(c, 'doc_flow_rule') is True
    finally:
        c.close()


def test_v674_permission_seed_and_verify(tmp_path):
    from meta.tests import test_db_support as _tds

    c = _tds.new_compat_conn('perm674.db', tmp_path=tmp_path)
    try:
        c.executescript(
            "CREATE TABLE permissions (id INTEGER PRIMARY KEY, "
            "code TEXT UNIQUE NOT NULL, name TEXT NOT NULL, resource_type TEXT, "
            "action TEXT, description TEXT);"
            "CREATE TABLE permission_sets (id INTEGER PRIMARY KEY, "
            "code TEXT UNIQUE NOT NULL, name TEXT NOT NULL, description TEXT, "
            "is_active INTEGER DEFAULT 1, is_system INTEGER DEFAULT 0, "
            "created_at TIMESTAMP);"
            "CREATE TABLE permission_set_permissions (id INTEGER PRIMARY KEY, "
            "permission_set_id INTEGER NOT NULL, permission_id INTEGER NOT NULL, "
            "granted INTEGER DEFAULT 1, created_at TIMESTAMP, "
            "UNIQUE(permission_set_id, permission_id));"
            "INSERT INTO permission_sets (code, name) VALUES ('viewer', '查看者');"
            "INSERT INTO permission_sets (code, name) VALUES ('editor', '编辑者');")
        c.commit()

        assert v674.migrate_conn(c) is True
        assert v674.verify_conn(c) is True
        codes = {r[0] for r in c.execute("SELECT code FROM permissions")}
        assert {'doc_flow_rule:manage', 'doc_flow_lookup:manage'} <= codes
        granted = {
            r[0]: {x[0] for x in c.execute(
                "SELECT p.code FROM permission_set_permissions psp "
                "JOIN permissions p ON p.id=psp.permission_id "
                "WHERE psp.permission_set_id=? AND psp.granted=1", (r[1],))}
            for r in c.execute("SELECT name, id FROM permission_sets")}
        assert 'doc_flow_rule:manage' not in granted['查看者']
        assert 'doc_flow_rule:manage' in granted['编辑者']
        assert v674.rollback_conn(c) is True
    finally:
        c.close()


def _parse_xml_value(el):
    kind = el.get('type')
    if kind == 'dict':
        return {child.tag: _parse_xml_value(child) for child in el}
    if kind == 'list':
        return [_parse_xml_value(child) for child in el]
    if kind == 'null':
        return None
    if kind == 'bool':
        return (el.text or '') == 'true'
    if kind == 'number':
        text = el.text or '0'
        try:
            return int(text)
        except ValueError:
            return float(text)
    if len(list(el)):
        return {child.tag: _parse_xml_value(child) for child in el}
    return el.text or ''


def test_s7_base_metadata_copy_draft_xml_and_stale(conn):
    """[S7-06] 基线版本/哈希记录、过期标记、复制草稿、XML 只读视图。"""
    admin = DocFlowRuleAdminService(conn)
    admin.publish_definition(_rule('base_rule'), tenant_id=0, actor='tester')
    base_detail = admin.get_detail('base_rule', tenant_id=0)
    platform_hash = base_detail['snapshot_hash']

    published_t1 = admin.publish_definition(
        _rule('base_rule'), tenant_id=1, actor='tester')
    assert published_t1['base_version'] == 1
    assert published_t1['base_hash'] == platform_hash
    detail_t1 = admin.get_detail('base_rule', tenant_id=1)
    assert detail_t1['source'] == 'tenant_override'
    assert detail_t1['base']['stale'] is False
    assert str(detail_t1['base']['base_version']) == '1'

    # 平台基线发布新版本 → 租户覆盖标记过期
    admin.publish_definition(
        _rule('base_rule', split_key=['item_id']), tenant_id=0, actor='tester')
    detail_t1 = admin.get_detail('base_rule', tenant_id=1)
    assert detail_t1['base']['stale'] is True
    assert detail_t1['base']['platform_version'] == 2
    assert '基线' in detail_t1['base']['reason']
    assert detail_t1['baseline_rule']['split_key'] == ['item_id']
    hook_options = detail_t1['available_hooks']
    assert set(hook_options) == {'check', 'map', 'create'}
    map_ids = [item['hook_id'] for item in hook_options['map']]
    assert 'doc_flow.hook.delivery_freight_line_map' in map_ids
    baseline_diff = admin.diff_baseline('base_rule', tenant_id=1)
    assert baseline_diff['source'] == 'tenant_override'
    assert baseline_diff['stale'] is True
    assert any(c['field'] == 'split_key' for c in baseline_diff['changes'])
    # 服务层规则列表同样标记过期（UI 列表可显示）
    from meta.services.doc_flow_service import DocFlowService
    listed = DocFlowService(conn, conn).list_rules()
    listed_rules = {r['rule_id']: r for r in listed['rules']}
    assert listed_rules['base_rule']['stale'] is True
    assert listed_rules['base_rule']['base']['stale'] is True

    # 复制为草稿（另起 rule_id，不影响原规则生效）
    copied = admin.copy_draft('base_rule', new_rule_id='copied_rule',
                              source_version_no=1, actor='tester')
    assert copied['rule_id'] == 'copied_rule'
    assert copied['status'] == 'draft'
    assert copied['copied_from'] == 'base_rule'
    revs = admin.list_revisions('copied_rule')['revisions']
    assert len(revs) == 1 and revs[0]['status'] == 'draft'

    # XML 只读导出
    xml_text = admin.export_rule_xml('base_rule', version_no=1)
    assert '<docFlowRule' in xml_text and 'ruleId="base_rule"' in xml_text
    assert '<pool>inventory_issue</pool>' in xml_text
    assert 'version="1"' in xml_text

    # JSON 快照 ↔ XML 视图往返一致（嵌套 list/dict/number/bool/null 类型保真）
    admin.publish_definition(
        _rule('base_rule', split_key=['item_id'],
              selection_conditions={'select': 'source.qty > 0'},
              sort_by=[{'field': 'qty', 'direction': 'desc'}],
              priority=5),
        tenant_id=0, actor='tester')
    snapshot = admin.snapshot('base_rule', version_no=3)
    xml_v3 = admin.export_rule_xml('base_rule', version_no=3)
    import xml.etree.ElementTree as ET
    root = ET.fromstring(xml_v3)
    assert root.tag == 'docFlowRule'
    parsed = {child.tag: _parse_xml_value(child) for child in root}
    assert parsed == snapshot['snapshot']

    # diff 视图存在且能给出字段差异（S7 新字段可比对）
    diff = admin.diff('base_rule', 1, 2)
    assert diff['from_hash'] == platform_hash
    assert diff['total'] >= 1
    assert any(c['field'] == 'split_key' for c in diff['changes'])

# --- P2 PG 兼容（批 73）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.tests import test_db_support as _p2_tds
    seed = request.getfixturevalue('platform_migrated_seed')
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    try:
        # 不绑定租户上下文：与 SQLite 口径一致（管理服务默认平台 tenant_id=0）
        yield
    finally:
        _p2_tds.release_session_env()
