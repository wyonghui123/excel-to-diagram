# ALLOW_RAW_SQL: 读写 migration_profiles 验证存储派生漂移（守卫豁免）
# -*- coding: utf-8 -*-
"""迁移对象定义派生测试（spec FR-013/014/015 / M2-07~09）。

只验证"元模型是唯一事实源"：
  · 字段 / 必填 / 唯一 / 枚举 / 外键全部来自 registry；
  · 依赖顺序与 depends_on 来自元模型依赖；
  · 存储 profile 的派生结果与现算不一致 → TARGET_DRIFT；
  · apply_rename 的命中 / 未命中语义。
"""

import sys
import uuid
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).parent.parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from meta.core.datasource import get_data_source
from meta.core.migration import errors
from meta.core.migration.errors import MigrationError
from meta.core.migration.profile import (apply_rename, build_steps,
                                         derive_profile, load_profile)
from meta.tests.test_utils import get_test_db_path

pytestmark = pytest.mark.unit


def _ds():
    return get_data_source('sqlite', database=get_test_db_path())


def _ensure_profiles_table(ds):
    from meta.migrations.v293__migration_profiles import CREATE_TABLE

    try:
        ds.execute(CREATE_TABLE)
    except Exception:  # noqa: BLE001 - 已存在或非 sqlite 场景
        pass


class TestDeriveProfile:
    def test_fields_required_unique_and_fk_from_meta(self):
        profile = derive_profile(['domain'])['domain']

        assert profile['object_type'] == 'domain'
        assert profile['table'] == 'domains'
        assert profile['business_key'] == ['code']

        fields = {item['id']: item for item in profile['fields']}
        assert fields['code']['required'] is True
        assert fields['code']['unique'] is True
        assert fields['code']['name'] == '编码'
        # 外键目标来自 semantics.resolve_to_object / value_help
        assert fields['version_id']['fk_target'] == 'version'
        # virtual 字段不进入持久字段清单
        assert 'version_code' not in fields

    def test_enum_ref_and_dependencies_from_meta(self):
        derived = derive_profile(['relationship', 'sub_domain'])

        relationship_fields = {item['id']: item
                               for item in derived['relationship']['fields']}
        assert relationship_fields['relation_type']['enum_ref'] == 'relation_type'

        assert 'domain' in derived['sub_domain']['dependencies']
        assert 'sub_domain' not in derived['sub_domain']['dependencies']

    def test_unknown_object_raises_dependency_missing(self):
        with pytest.raises(MigrationError) as exc:
            load_profile(_ds(), 'no_such_object')
        assert exc.value.code == errors.DEPENDENCY_MISSING


class TestBuildSteps:
    def test_parent_before_child_and_depends_on(self):
        steps = build_steps(_ds(), ['sub_domain', 'domain'])

        order = [step.object for step in steps]
        assert order.index('domain') < order.index('sub_domain')
        by_object = {step.object: step for step in steps}
        assert 'domain' in by_object['sub_domain'].depends_on
        assert by_object['sub_domain'].reason
        assert all(step.action == 'import' for step in steps)

    def test_unknown_target_raises(self):
        with pytest.raises(MigrationError) as exc:
            build_steps(_ds(), ['domain', 'ghost_object'])
        assert exc.value.code == errors.DEPENDENCY_MISSING


class TestStoredProfile:
    def test_drift_raises_target_drift(self):
        ds = _ds()
        _ensure_profiles_table(ds)
        suffix = uuid.uuid4().hex[:8]
        try:
            ds.execute(
                'INSERT INTO migration_profiles (object_type, profile_name, '
                'version, target_structure, bindings, created_at, tenant_id) '
                "VALUES (?, ?, 1, ?, '[]', datetime('now'), 1)",
                ('domain', 'drift_%s' % suffix,
                 '{"fields": [{"id": "bogus_field", "name": "伪造"}]}'))
            with pytest.raises(MigrationError) as exc:
                load_profile(ds, 'domain', 'drift_%s' % suffix)
            assert exc.value.code == errors.TARGET_DRIFT
        finally:
            try:
                ds.execute('DELETE FROM migration_profiles WHERE object_type=? '
                           'AND profile_name=?',
                           ('domain', 'drift_%s' % suffix))
            except Exception:  # noqa: BLE001
                pass

    def test_missing_profile_falls_back_to_derived(self):
        profile = load_profile(_ds(), 'domain', 'not_exists_%s'
                               % uuid.uuid4().hex[:8])
        assert profile['source'] == 'derived'
        assert profile['table'] == 'domains'

    def test_stored_derived_placeholder_is_accepted(self):
        ds = _ds()
        _ensure_profiles_table(ds)
        suffix = uuid.uuid4().hex[:8]
        profile_name = 'placeholder_%s' % suffix
        try:
            ds.execute(
                'INSERT INTO migration_profiles (object_type, profile_name, '
                'version, target_structure, bindings, dependencies, '
                "created_at, tenant_id) VALUES (?, ?, 1, 'derived', ?, "
                "'derived', datetime('now'), 1)",
                ('domain', profile_name,
                 '[{"field": "code", "rename_from": "领域编码"}]'))
            profile = load_profile(ds, 'domain', profile_name)
            assert profile['source'] == 'stored'
            assert profile['bindings'][0]['rename_from'] == '领域编码'
            assert profile['business_key'] == ['code']
        finally:
            try:
                ds.execute('DELETE FROM migration_profiles WHERE object_type=? '
                           'AND profile_name=?', ('domain', profile_name))
            except Exception:  # noqa: BLE001
                pass


class TestApplyRename:
    def test_rename_from_hit(self):
        mapping, unmatched = apply_rename(
            [{'field': 'code', 'rename_from': '领域编码'}], ['领域编码', '名称'])
        assert mapping == {'领域编码': 'code'}
        assert unmatched == []

    def test_field_already_in_headers(self):
        mapping, unmatched = apply_rename(
            [{'field': 'code', 'rename_from': '旧编码'}], ['code', '名称'])
        assert mapping == {'code': 'code'}
        assert unmatched == []

    def test_declared_target_without_source_is_unmatched(self):
        mapping, unmatched = apply_rename(
            [{'field': 'code', 'rename_from': '不存在列'}], ['名称'])
        assert mapping == {}
        assert unmatched == ['code']

    def test_undeclared_absent_field_is_not_reported(self):
        mapping, unmatched = apply_rename([{'field': 'code'}], ['名称'])
        assert mapping == {}
        assert unmatched == []
