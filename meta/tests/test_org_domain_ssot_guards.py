# ALLOW_TESTCASE: 存量 unittest.TestCase 用例文件，本批仅追加 PG 会话夹具（未新增用例）；改模块级 test_* + fixture 留 P2/M3。
# -*- coding: utf-8 -*-
"""OD-P0/P1 单一事实（SSOT）守卫测试。"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _text(rel):
    return (ROOT / rel).read_text(encoding='utf-8')


class OrgDomainSsotGuardTest(unittest.TestCase):
    def test_org_domain_tool_is_clean(self):
        from meta.tools.org_domain import run_check
        self.assertEqual(run_check(), [])

    def test_mirror_service_has_no_local_subject_function_copy(self):
        text = _text('meta/services/org_party_mirror_service.py')
        self.assertIsNone(
            re.search(r'^SUBJECT_FUNCTIONS\s*=', text, re.MULTILINE))
        self.assertNotIn("SUBJECT_FUNCTIONS = (LEGAL_ENTITY_FUNCTION", text)

    def test_function_subject_codes_are_policy_derived(self):
        from meta.core import org_domain
        from meta.services import org_function_service
        self.assertEqual(org_function_service.SUBJECT_FUNCTIONS,
                         org_domain.get_subject_function_codes())

    def test_org_scope_interceptor_has_no_local_label_table(self):
        text = _text('meta/services/org_scope_interceptor.py')
        self.assertNotIn('_FUNCTION_LABELS', text)

    def test_no_second_org_kind_or_subtype_literal_list_in_services(self):
        cfg_codes = {
            'org_kind': {'legal_entity', 'operating_unit', 'team', 'hcm_org'},
            'org_subtype': {
                'company', 'division', 'department', 'business_unit',
                'other', 'team'},
        }
        allowed = {
            'org_domain.py', 'org_domain_enums.py', 'org_classification_service.py',
        }
        literal_re = re.compile(r"['\"]([a-z_]+)['\"]")
        for path in (ROOT / 'meta' / 'services').glob('*.py'):
            if path.name in allowed:
                continue
            literals = set(literal_re.findall(path.read_text(encoding='utf-8')))
            for label, codes in cfg_codes.items():
                hit = literals & codes
                self.assertLess(
                    len(hit), 3,
                    '%s 疑似硬编码 %s 词表: %s' % (path.name, label, sorted(hit)))

    def test_schema_yaml_does_not_copy_function_vocab(self):
        from meta.core import yaml_compat as yaml
        with open(ROOT / 'meta/schemas/org_functions.yaml', 'r', encoding='utf-8') as fh:
            schema = yaml.safe_load(fh)
        for field in schema.get('fields') or ():
            if field.get('id') == 'function_type':
                self.assertFalse(field.get('enum_values'))
                return
        self.fail('org_functions.function_type 未声明')

    def test_views_generated_from_schema_declarations(self):
        from meta.core import yaml_compat as yaml
        sql = _text('meta/schemas/generated_schema.sql')
        for name in ('org_legal_entity', 'party_internal'):
            with open(ROOT / ('meta/schemas/%s.yaml' % name), 'r',
                      encoding='utf-8') as fh:
                raw = yaml.safe_load(fh)
            predicate = ' '.join(str(raw.get('view_definition') or '').split())
            tail = predicate.split('WHERE', 1)[1].strip().rstrip(';')
            normalized_sql = ' '.join(sql.split())
            self.assertIn(tail, normalized_sql,
                          '%s 视图 SQL 与 schema 声明不一致（禁止手改生成 SQL）' % name)

    def test_org_domain_migrations_present_and_unique_numbers(self):
        for name in ('v658__org_domain_enums.py',
                     'v659__org_domain_org_classification.py',
                     'v660__org_domain_employee_org_projection.py',
                     'v661__org_domain_hierarchy.py'):
            self.assertTrue((ROOT / 'meta' / 'migrations' / name).exists(), name)

    def test_hierarchy_service_is_single_writer_without_query_cte(self):
        service_text = _text('meta/services/org_hierarchy_service.py')
        self.assertNotIn('WITH RECURSIVE', service_text,
                         'OrgHierarchyService 不得自建递归 CTE，应读取闭包缓存')
        self.assertIn('ORG_HIERARCHY_READ_ONLY', service_text)
        self.assertIn('project_legacy_parent', service_text)
        core_helper = _text('meta/core/org_hierarchy_scope.py')
        self.assertNotIn('WITH RECURSIVE', core_helper)
        self.assertNotIn('meta.services', core_helper,
                         'core helper 不得 import meta.services（分层契约）')

    def test_org_scope_service_has_no_second_recursive_cte(self):
        text = _text('meta/services/org_scope_service.py')
        self.assertEqual(text.count('WITH RECURSIVE'), 1,
                         'OrgScopeService 仅保留过渡期旧 CTE，禁止新增第二套递归')
        self.assertIn("is_new_source('security')", text)

    def test_hierarchy_tables_not_granted_via_party_or_permission_direct_sql(self):
        # 新层级表不直接承载权限：仅经 OrgHierarchyService/闭包读取
        for rel in ('meta/services/permission_grant_resolver.py',
                    'meta/core/permission_grant_resolver.py'):
            path = ROOT / rel
            if path.exists():
                text = path.read_text(encoding='utf-8')
                self.assertNotIn('org_hierarchy_node', text, rel)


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
