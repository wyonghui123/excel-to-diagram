# ALLOW_TESTCASE: 存量 unittest.TestCase 用例文件，本批仅追加 PG 会话夹具（未新增用例）；改模块级 test_* + fixture 留 P2/M3。
# -*- coding: utf-8 -*-
"""OD-P0/P1 组织域元数据契约测试（schema-first / 无第二份词表）。"""
import unittest
from pathlib import Path

from meta.core import org_domain, org_function
from meta.core.org_domain_enums import enum_codes

ROOT = Path(__file__).resolve().parents[2]
SCHEMAS = ROOT / 'meta' / 'schemas'


def _load(name):
    from meta.core import yaml_compat as yaml
    with open(SCHEMAS / ('%s.yaml' % name), 'r', encoding='utf-8') as fh:
        return yaml.safe_load(fh) or {}


def _field(schema, field_id):
    for item in schema.get('fields') or ():
        if item.get('id') == field_id:
            return item
    return {}


def _enum_values(field):
    return [str(v.get('value') if isinstance(v, dict) else v)
            for v in field.get('enum_values') or ()]


class OrgMetadataTest(unittest.TestCase):
    def test_org_classification_fields_declared(self):
        org = _load('org')
        for field_id, enum_type in (('org_kind', 'org_kind'),
                                    ('org_subtype', 'org_subtype')):
            field = _field(org, field_id)
            self.assertTrue(field, '缺少字段 org.%s' % field_id)
            self.assertEqual(field.get('type'), 'string')
            self.assertTrue(field.get('required'))
            self.assertEqual(field.get('max_length'), 32)
            self.assertEqual((field.get('semantics') or {}).get('enum_type_ref'),
                             enum_type)
            source = ((field.get('value_help') or {}).get('source') or {})
            self.assertEqual(source.get('type'), 'enum')
            self.assertEqual(source.get('enum_type_id'), enum_type)
            behavior = ((field.get('value_help') or {}).get('behavior') or {})
            self.assertEqual(behavior.get('binding_strength'), 'strict')
            self.assertEqual((field.get('ui') or {}).get('widget'), 'select')
            self.assertEqual((field.get('ui') or {}).get('enum_type'), enum_type)
            self.assertEqual(set(_enum_values(field)),
                             set(enum_codes()[enum_type]))
        kind_source = (((_field(org, 'org_kind').get('value_help') or {}).get('source')) or {})
        self.assertEqual(
            set((kind_source.get('value_filter') or {}).get('code__in') or []),
            {'legal_entity', 'operating_unit', 'team'},
            'org 管理下拉不得暴露 hcm_org 专属分类')

    def test_org_type_is_readonly_projection(self):
        org = _load('org')
        field = _field(org, 'org_type')
        self.assertTrue(field)
        self.assertTrue((field.get('semantics') or {}).get('readonly_always'))
        self.assertEqual(set(_enum_values(field)),
                         {'department', 'team', 'division', 'company'})

    def test_org_classification_index_declared(self):
        idx = {i.get('name'): i for i in _load('org').get('indexes') or ()}
        self.assertIn('idx_org_classification', idx)
        self.assertEqual(idx['idx_org_classification'].get('fields'),
                         ['org_kind', 'org_subtype', 'status'])

    def test_org_functions_function_type_references_enum_without_copy(self):
        schema = _load('org_functions')
        field = _field(schema, 'function_type')
        self.assertTrue(field)
        self.assertFalse(field.get('enum_values'),
                         'YAML 不得复制 org_function.ALL 清单')
        self.assertEqual((field.get('semantics') or {}).get('enum_type_ref'),
                         'org_function_type')
        source = ((field.get('value_help') or {}).get('source') or {})
        self.assertEqual(source.get('type'), 'enum')
        self.assertEqual(source.get('enum_type_id'), 'org_function_type')
        behavior = ((field.get('value_help') or {}).get('behavior') or {})
        self.assertTrue(behavior.get('validation'))
        self.assertEqual(behavior.get('binding_strength'), 'strict')
        self.assertEqual(set(enum_codes()['org_function_type']),
                         set(org_function.ALL))

    def test_org_unit_types_match_hcm_org_subtypes(self):
        unit = _load('org_unit')
        self.assertEqual(set(_enum_values(_field(unit, 'org_type'))),
                         set(org_domain.get_config()['subtypes_by_kind']['hcm_org']))

    def test_legal_entity_view_uses_canonical_org_kind(self):
        view = _load('org_legal_entity')
        vd = ' '.join(str(view.get('view_definition') or '').split())
        self.assertIn("o.org_kind = 'legal_entity'", vd)
        self.assertNotIn('org_functions', vd)

    def test_party_internal_view_matches_mirror_policy(self):
        view = _load('party_internal')
        vd = ' '.join(str(view.get('view_definition') or '').split())
        policy = org_domain.get_party_mirror_policy()
        for kind in policy['mirror_kinds']:
            self.assertIn("o.org_kind IN ('%s')" % kind, vd)
        for subtype in policy['mirror_subtypes']:
            self.assertIn("o.org_subtype IN ('%s')" % subtype, vd)
        for function in policy['mirror_functions']:
            self.assertIn("f.function_type IN ('%s')" % function, vd)
        self.assertIn("p.source = 'org'", vd)

    def test_org_ui_view_config_metadata_driven(self):
        ui = _load('org').get('ui_view_config') or {}
        form_fields = []
        for section in ((ui.get('form') or {}).get('sections') or ()):
            for col in section.get('columns') or ():
                form_fields.extend(col.get('fields') or ())
        self.assertIn('org_kind', form_fields)
        self.assertIn('org_subtype', form_fields)
        self.assertNotIn('org_type', form_fields)
        filters = {f.get('field'): f for f in (ui.get('list') or {}).get('filters') or ()}
        self.assertNotIn('org_type', filters)
        self.assertIn('org_kind', filters)
        self.assertIn('org_subtype', filters)
        self.assertNotIn('options', filters['org_kind'])
        self.assertNotIn('options', filters['org_subtype'])

    def test_generated_schema_sql_reflects_new_columns_and_views(self):
        sqlite_sql = (SCHEMAS / 'generated_schema.sql').read_text(encoding='utf-8')
        self.assertIn('org_kind', sqlite_sql)
        self.assertIn('org_subtype', sqlite_sql)
        self.assertIn("WHERE o.org_kind = 'legal_entity'", sqlite_sql)
        self.assertIn("o.org_kind IN ('legal_entity')", sqlite_sql)
        pg_sql = (SCHEMAS / 'generated_schema_pg.sql').read_text(encoding='utf-8')
        self.assertIn('org_kind', pg_sql)
        self.assertIn("WHERE o.org_kind = 'legal_entity'", pg_sql)

    def test_org_domain_config_is_policy_only(self):
        text = Path(org_domain.CONFIG_PATH).read_text(encoding='utf-8')
        self.assertNotIn('label:', text)
        cfg = org_domain.get_config()
        for kind, item in cfg['org_kind_policy'].items():
            self.assertNotIn('label', item, kind)

    def test_metadata_tool_check_is_clean(self):
        from meta.tools.org_domain import run_check
        self.assertEqual(run_check(), [])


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
