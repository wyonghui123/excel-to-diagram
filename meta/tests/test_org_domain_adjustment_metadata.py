# ALLOW_TESTCASE: 存量 unittest.TestCase 用例文件，本批仅追加 PG 会话夹具（未新增用例）；改模块级 test_* + fixture 留 P2/M3。
# -*- coding: utf-8 -*-
"""OD-P3 组织调整单/明细/组织版本元数据契约测试。"""
import unittest
from pathlib import Path

from meta.core import org_domain, yaml_compat as yaml
from meta.core.bo_capabilities import type_for_category

ROOT = Path(__file__).resolve().parents[2]
SCHEMAS = ROOT / 'meta' / 'schemas'


def _load(name):
    with open(SCHEMAS / ('%s.yaml' % name), 'r', encoding='utf-8') as fh:
        return yaml.safe_load(fh) or {}


def _field(schema, field_id):
    for item in schema.get('fields') or ():
        if item.get('id') == field_id:
            return item
    return {}


class OrgAdjustmentMetadataTest(unittest.TestCase):
    def test_adjustment_header_document_contract(self):
        schema = _load('org_adjustment')
        self.assertEqual(schema.get('table_name'), 'org_adjustments')
        self.assertEqual(schema.get('tenancy'), 'tenant')
        self.assertEqual((schema.get('semantics') or {}).get('category'),
                         'business_document')
        document = schema.get('document') or {}
        self.assertEqual(document.get('state_field'), 'status')
        self.assertEqual(document.get('number_field'), 'adjustment_no')
        self.assertEqual(document.get('business_date_field'), 'effective_date')
        self.assertEqual(document.get('line_object'), 'org_adjustment_item')
        self.assertEqual(document.get('line_parent_field'), 'adjustment_id')
        status = _field(schema, 'status')
        self.assertEqual(
            {v.get('value') for v in status.get('enum_values') or ()},
            {'draft', 'submitted', 'approved', 'published', 'cancelled'})
        self.assertEqual((status.get('semantics') or {}).get('enum_type_ref'),
                         'org_adjustment_status')
        self.assertEqual(set(org_domain.enum_codes()['org_adjustment_status']),
                         {'draft', 'submitted', 'approved', 'published', 'cancelled'})
        transitions = schema.get('transitions') or []
        flows = {(t.get('action'), tuple(t.get('from') or ()), t.get('to'))
                 for t in transitions}
        self.assertEqual(flows, {
            ('submit', ('draft',), 'submitted'),
            ('approve', ('submitted',), 'approved'),
            ('publish', ('approved',), 'published'),
            ('cancel', ('draft', 'submitted', 'approved'), 'cancelled'),
        })
        actions = {a.get('id') for a in schema.get('actions') or ()}
        for action_id in ('org_adjustment_read', 'org_adjustment_list',
                          'org_adjustment_create', 'org_adjustment_update',
                          'org_adjustment_submit', 'org_adjustment_approve',
                          'org_adjustment_publish', 'org_adjustment_cancel'):
            self.assertIn(action_id, actions)
        ui_actions = schema.get('ui_actions') or {}
        self.assertEqual(set(ui_actions), {'submit', 'approve', 'publish', 'cancel'})
        seeds = {code for code, _name in ((c, c) for c in
                 (schema.get('seeds') or {}).get('permissions') or ())}
        used_permissions = {a.get('permission') for a in schema.get('actions') or ()}
        used_permissions.update(
            (v or {}).get('permission') for v in ui_actions.values())
        used_permissions.update(
            (r or {}).get('permission') for r in schema.get('action_runtime') or ())
        used_permissions.discard(None)
        self.assertTrue(used_permissions)
        self.assertTrue(used_permissions <= seeds,
                        '未登记权限码: %s' % sorted(used_permissions - seeds))
        runtime = {r.get('action_ref') for r in schema.get('action_runtime') or ()}
        # [OM-UI-P3 2026-12-19] 追加向导草稿创建 service action
        self.assertEqual(runtime, {
            'org_adjustment.create', 'org_adjustment.submit', 'org_adjustment.approve',
            'org_adjustment.publish', 'org_adjustment.cancel',
        })
        cap = type_for_category((schema.get('semantics') or {}).get('category'))
        self.assertEqual(cap.id, 'document_header')
        self.assertEqual(cap.capabilities.get('state_machine'), 'required')
        # 生效/失败字段声明齐全
        field_ids = {f.get('id') for f in schema.get('fields') or ()}
        for field_id in ('effective_date', 'retry_count', 'last_error',
                         'last_attempt_at', 'compensates_adjustment_id',
                         'submitted_by', 'approved_by', 'published_by'):
            self.assertIn(field_id, field_ids)

    def test_adjustment_item_document_line_no_state_machine(self):
        schema = _load('org_adjustment_item')
        self.assertEqual(schema.get('table_name'), 'org_adjustment_items')
        self.assertEqual(schema.get('tenancy'), 'tenant')
        self.assertEqual((schema.get('semantics') or {}).get('category'),
                         'business_document_line')
        self.assertEqual(schema.get('parent_object'), 'org_adjustment')
        self.assertTrue(schema.get('skip_generic_api'))
        self.assertFalse(schema.get('transitions'))
        self.assertFalse(schema.get('action_runtime'))
        self.assertFalse(schema.get('actions'))
        status = _field(schema, 'status')
        self.assertEqual(
            {v.get('value') for v in status.get('enum_values') or ()},
            {'pending', 'applied', 'failed', 'skipped'})
        self.assertEqual((status.get('semantics') or {}).get('enum_type_ref'),
                         'org_adjustment_item_result')
        item_type = _field(schema, 'item_type')
        self.assertEqual(
            {v.get('value') for v in item_type.get('enum_values') or ()},
            {'create_org', 'update_org', 'deactivate_org', 'activate_org',
             'move_parent', 'change_manager', 'change_subtype',
             'publish_hierarchy'})
        target = _field(schema, 'target_entity')
        self.assertEqual({v.get('value') for v in target.get('enum_values') or ()},
                         {'org', 'org_unit'})
        for field_id in ('payload_json', 'before_json', 'error_message', 'applied_at'):
            self.assertIn(field_id, {f.get('id') for f in schema.get('fields') or ()})
        cap = type_for_category((schema.get('semantics') or {}).get('category'))
        self.assertEqual(cap.id, 'document_line')
        self.assertEqual(cap.capabilities.get('state_machine'), 'forbidden')

    def test_entity_version_append_only_fact(self):
        schema = _load('org_entity_version')
        self.assertEqual(schema.get('table_name'), 'org_entity_versions')
        self.assertEqual(schema.get('tenancy'), 'tenant')
        self.assertEqual((schema.get('semantics') or {}).get('category'), 'fact')
        self.assertTrue(schema.get('skip_generic_api'))
        self.assertFalse(schema.get('transitions'))
        self.assertFalse(schema.get('action_runtime'))
        self.assertNotIn('master_data_profile', schema)
        field_ids = {f.get('id') for f in schema.get('fields') or ()}
        for field_id in ('org_entity', 'org_id', 'version_no', 'effective_from',
                         'effective_to', 'adjustment_id', 'code', 'name',
                         'org_kind', 'org_subtype', 'parent_id', 'status',
                         'manager_ref', 'attributes_json'):
            self.assertIn(field_id, field_ids)
        cap = type_for_category((schema.get('semantics') or {}).get('category'))
        self.assertEqual(cap.id, 'transaction')
        self.assertEqual(cap.capabilities.get('state_machine'), 'forbidden')

    def test_versioned_fields_policy_matches_spec(self):
        self.assertEqual(
            set(org_domain.get_versioned_fields()),
            {'code', 'name', 'parent_id', 'status',
             'org_kind', 'org_subtype', 'manager_ref'})

    def test_generated_schema_contains_p3_tables_and_indexes(self):
        sql = (SCHEMAS / 'generated_schema.sql').read_text(encoding='utf-8')
        for table in ('org_adjustments', 'org_adjustment_items',
                      'org_entity_versions'):
            self.assertIn('CREATE TABLE IF NOT EXISTS %s (' % table, sql)
        for index in ('idx_org_adjustment_no', 'idx_org_adjustment_due',
                      'idx_org_adjustment_compensates',
                      'idx_org_adjustment_item_parent',
                      'idx_org_entity_version_unique',
                      'idx_org_entity_version_effective'):
            self.assertIn('INDEX IF NOT EXISTS %s' % index, sql)
        pg = (SCHEMAS / 'generated_schema_pg.sql').read_text(encoding='utf-8')
        for table in ('org_adjustments', 'org_adjustment_items',
                      'org_entity_versions'):
            self.assertIn('CREATE TABLE IF NOT EXISTS %s' % table, pg)

    def test_migration_v627_present(self):
        self.assertTrue(
            (ROOT / 'meta/migrations/v662__org_domain_adjustment.py').exists())


if __name__ == '__main__':
    unittest.main()


# --- P2 PG 兼容（批 65）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        # SQLite 后端保持基线行为（不预建种子、不切租户上下文）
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
