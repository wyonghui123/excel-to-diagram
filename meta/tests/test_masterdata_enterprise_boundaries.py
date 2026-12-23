# ALLOW_TESTCASE: 存量 unittest.TestCase 用例文件，本批仅追加 PG 会话夹具（未新增用例）；改模块级 test_* + fixture 留 P2/M3。
# -*- coding: utf-8 -*-
"""[EM-P1-1] 跨域边界裁定：只登记 owner / 引用方向，不做对象合并。

依据：docs/specs/spec-masterdata-enterprise-followup-2026-12-18 §1.2 / EM-P1-1。
"""
from __future__ import annotations

import unittest
from pathlib import Path

from meta.core import yaml_compat as yaml
from meta.core.masterdata_registry import collect_registry, load_scope_config
from meta.core.yaml_loader import load_yaml_directory

SCHEMAS_DIR = Path(__file__).resolve().parents[1] / 'schemas'


def _raw(file_name: str) -> dict:
    return yaml.safe_load(
        (SCHEMAS_DIR / (file_name + '.yaml')).read_text(encoding='utf-8'))


def _field_ids(raw: dict) -> set:
    return {f.get('id') for f in raw.get('fields') or [] if isinstance(f, dict)}


def _enum_values(raw: dict, field_id: str) -> list:
    for field in raw.get('fields') or []:
        if isinstance(field, dict) and field.get('id') == field_id:
            return [item.get('value') for item in
                    (field.get('enum_values') or []) if isinstance(item, dict)]
    return []


class MasterDataBoundaryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.objects = load_yaml_directory(str(SCHEMAS_DIR))
        cls.by_id = {obj.id: obj for obj in cls.objects}
        cls.scope = load_scope_config()
        cls.registry = {row['id']: row for row in
                        collect_registry(cls.objects, cls.scope)}

    def test_organization_boundary_org_vs_org_unit(self):
        org = _raw('org')
        org_unit = _raw('org_unit')
        employee = _raw('employee')
        # org_unit 通过 security_org_id 弱引用 org；不把 org_id 复制/混用为归属
        self.assertIn('security_org_id', _field_ids(org_unit))
        self.assertIn('code', _field_ids(org))
        self.assertNotIn('org_id', _field_ids(org_unit))
        self.assertIn('org_id', _field_ids(employee))
        # employee.org_id 语义是法人雇主（指向 org），不是人事组织
        employee_org = next(
            field for field in employee.get('fields', []) if field.get('id') == 'org_id')
        self.assertIn('法人雇主', employee_org.get('description', ''))
        self.assertEqual(
            employee_org.get('value_help', {}).get('source', {}).get('target_bo'), 'org')
        # 人事组织归属由 assignment.org_unit_id 表达
        assignment = _raw('assignment')
        self.assertIn('org_unit_id', _field_ids(assignment))
        self.assertEqual(self.registry['org']['owner'], 'masterdata.organization')
        self.assertEqual(self.registry['org_unit']['owner'], 'masterdata.organization')
        # 两者均有独立表，不合并
        self.assertNotEqual(org.get('table_name'), org_unit.get('table_name'))
        # L11 类别修正后 org 能力类型不再是 support
        self.assertEqual(self.registry['org']['bo_type'], 'master_data')
        self.assertEqual(org.get('semantics', {}).get('category'), 'core_entity')

    def test_org_functions_registered_without_second_table(self):
        raw = _raw('org_functions')
        self.assertEqual(raw.get('table_name'), 'org_functions')
        self.assertEqual(raw.get('tenancy'), 'exempt')
        self.assertTrue(raw.get('tenancy_reason'))
        self.assertTrue(raw.get('skip_generic_api'))
        # is_primary 唯一性不在本表建部分唯一索引
        index_names = {idx.get('name') for idx in raw.get('indexes') or []}
        self.assertIn('ux_org_functions_org_type', index_names)
        self.assertEqual(self.registry['org_functions']['owner'],
                         'masterdata.organization')

    def test_store_profiles_vs_fulfillment_profile(self):
        store = _raw('store_profiles')
        fulfillment = _raw('location_fulfillment_profile')
        self.assertIn('location_id', _field_ids(store))
        self.assertIn('location_id', _field_ids(fulfillment))
        # 两类字段不互相复制
        store_fields = _field_ids(store)
        fulfillment_fields = _field_ids(fulfillment)
        self.assertIn('price_control_mode', store_fields)
        self.assertIn('share_policy', fulfillment_fields)
        self.assertNotIn('share_policy', store_fields)
        self.assertNotIn('price_control_mode', fulfillment_fields)
        self.assertEqual(self.registry['store_profile']['owner'], 'masterdata.retail')
        self.assertEqual(self.registry['location_fulfillment_profile']['owner'],
                         'masterdata.warehouse')

    def test_rate_family_four_objects_kept_separate(self):
        first_batch = ['rate_table', 'rate_record', 'rate_type', 'rate_card']
        tables = set()
        for oid in first_batch:
            row = self.registry[oid]
            self.assertEqual(row['domain'], 'finance')
            self.assertEqual(row['owner'], 'masterdata.finance')
            tables.add(row['table_name'])
        self.assertEqual(len(tables), 4)
        # S5 四套费率对象均存在且各自独立表，不合并为第五套通用费率表
        family = first_batch + [
            'rate_card_line', 'resource_rate', 'piece_rate_rule']
        family_tables = {oid: _raw(oid).get('table_name') for oid in family}
        for oid in family:
            self.assertIn(oid, self.by_id)
            self.assertTrue(family_tables[oid], oid)
        self.assertEqual(len(set(family_tables.values())), len(family))
        card = _raw('rate_card')
        record = _raw('rate_record')
        # 费率卡与运价记录不同表、不互写
        self.assertNotEqual(card.get('table_name'), record.get('table_name'))
        self.assertNotEqual(card.get('table_name'),
                            _raw('rate_card_line').get('table_name'))
        self.assertEqual(self.registry['rate_table']['bo_type'], 'config')
        self.assertEqual(self.registry['rate_record']['bo_type'], 'config')
        self.assertEqual(self.registry['rate_type']['bo_type'], 'config')
        self.assertNotIn(self.registry['rate_card']['bo_type'],
                         ('transaction', 'support'))

    def test_skill_three_paths_single_source_of_truth(self):
        skill_req = _raw('skill_requirement')
        op_req = _raw('operation_resource_requirement')
        op = _raw('work_definition_operation')
        # skill_requirement 只服务 HCM 岗位/人员资格，scope_type 不含工序
        scope_values = set(_enum_values(skill_req, 'scope_type'))
        self.assertTrue({'job', 'position', 'assignment', 'org'}
                        .issubset(scope_values))
        self.assertNotIn('operation', scope_values)
        self.assertNotIn('work_definition_operation', scope_values)
        self.assertNotIn('process', scope_values)
        # 工序技能/设备要求唯一真源为 operation_resource_requirement
        op_req_fields = _field_ids(op_req)
        self.assertIn('required_skill_id', op_req_fields)
        self.assertIn('min_level', op_req_fields)
        # work_definition_operation 不新增技能等级列
        op_fields = _field_ids(op)
        self.assertNotIn('required_skill_id', op_fields)
        self.assertNotIn('min_level', op_fields)
        # 人员持证唯一真源 person_skill，独立于 skill/skill_requirement
        person_skill = _raw('person_skill')
        self.assertTrue(person_skill.get('table_name'))
        self.assertEqual(len({
            _raw('skill').get('table_name'),
            skill_req.get('table_name'),
            person_skill.get('table_name'),
        }), 3)
        self.assertEqual(self.registry['skill']['owner'], 'masterdata.manufacturing')
        self.assertEqual(self.registry['skill_requirement']['owner'],
                         'masterdata.manufacturing')
        # 发现缺口（skill_requirement 缺 ui_view_config）已补
        self.assertTrue(self.registry['skill_requirement']['ui_view_config'])

    def test_calendar_shift_family_not_merged(self):
        registered = ['calendar', 'calendar_shift', 'shift']
        other = ['resource_availability', 'attendance_shift_pattern',
                 'employee_shift_assignment', 'store_calendar']
        ids = registered + other
        tables = {oid: _raw(
            'store_calendars' if oid == 'store_calendar' else oid
        ).get('table_name') for oid in ids}
        self.assertEqual(len(set(tables.values())), len(ids))
        for oid in registered:
            self.assertTrue(self.registry[oid]['owner'].startswith('masterdata.'))
        self.assertTrue(self.registry['store_calendar']['ui_view_config'])
        self.assertEqual(self.registry['store_calendar']['owner'],
                         'masterdata.retail')

    def test_qualification_family_kept_per_domain(self):
        files = sorted(p.stem for p in SCHEMAS_DIR.glob('*qualification*.yaml'))
        self.assertIn('supplier_qualification', files)
        self.assertIn('carrier_qualification', files)
        for hcm in ('qualification_def', 'qualification_evidence',
                    'qualification_holding', 'qualification_requirement',
                    'qualification_verification'):
            self.assertIn(hcm, files)
        tables = {stem: _raw(stem).get('table_name') for stem in files}
        self.assertEqual(len(set(tables.values())), len(files))
        self.assertEqual(self.registry['supplier_qualification']['domain'], 'party')
        self.assertEqual(self.registry['carrier_qualification']['domain'], 'transport')
        for hcm in ('qualification_def', 'qualification_evidence',
                    'qualification_holding', 'qualification_requirement',
                    'qualification_verification'):
            self.assertIn(hcm, self.by_id)

    def test_reason_code_boundary(self):
        reason = _raw('reason_code')
        scope_values = set(_enum_values(reason, 'scope'))
        self.assertTrue({'production', 'quality', 'wms', 'transport', 'common'}
                        .issubset(scope_values))
        lock_code = _raw('lock_code')
        # 域内硬枚举不并入全局 reason_code
        self.assertNotEqual(lock_code.get('table_name'), reason.get('table_name'))
        # 不存在第二张全局原因码字典表（absence_reason 为域内枚举）
        reason_tables = []
        for path in SCHEMAS_DIR.glob('*reason*.yaml'):
            raw = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
            table = raw.get('table_name')
            if table and table != lock_code.get('table_name'):
                reason_tables.append((path.stem, table))
        self.assertIn(('reason_code', reason.get('table_name')), reason_tables)
        absence = _raw('absence_reason')
        self.assertNotEqual(absence.get('table_name'), reason.get('table_name'))
        self.assertEqual(self.registry['reason_code']['sharing'], 'shared')
        self.assertEqual(self.registry['reason_code']['owner'], 'masterdata.platform')
        self.assertEqual(self.registry['lock_code']['owner'], 'masterdata.location')

    def test_five_known_ui_gaps_and_requirement_filled(self):
        for oid in ('rate_card', 'fulfillment_source_profile',
                    'inventory_allocation_rule', 'skill_requirement'):
            self.assertTrue(self.registry[oid]['ui_view_config'], oid)
            ui = _raw(oid).get('ui_view_config')
            self.assertIn('list', ui)
            self.assertIn('detail', ui)


if __name__ == '__main__':
    unittest.main()


# --- P2 PG 兼容（批 66）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
