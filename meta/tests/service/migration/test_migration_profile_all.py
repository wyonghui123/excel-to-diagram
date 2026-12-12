# ALLOW_RAW_SQL: 直接建/读写 migration_profiles 表并核对 CLI 与派生结果（守卫豁免）
# -*- coding: utf-8 -*-
"""迁移 profile 管理 / 元模型派生 / 租户隔离 合并测试。

覆盖:
  · CLI profile set/show/list/delete 读写路径与非法入参拒绝；
  · 同键 upsert 幂等，未注册对象与派生漂移沿用迁移错误码；
  · 字段/必填/唯一/枚举/外键/依赖顺序全部来自 registry；
  · 存储 profile 的派生结果与现算不一致 → TARGET_DRIFT，apply_rename 命中语义；
  · 同键跨租户并存时各读本租户行，缺行回落派生，默认租户 1。
"""

import contextlib
import io
import json
import sys
import uuid
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).parent.parent.parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from meta.core.datasource import get_data_source
from meta.core.migration import errors
from meta.core.migration.errors import MigrationError
from meta.core.migration.profile import (apply_rename, build_steps,
                                         derive_profile, load_profile,
                                         upsert_profile)
from meta.migrations import v293__migration_profiles as v293
from meta.tests.test_utils import get_test_db_path
from meta.tools import migration as cli

pytestmark = pytest.mark.unit

_BINDINGS = '[{"field": "code", "rename_from": "领域编码"}]'


@pytest.fixture()
def ds(tmp_path):
    data_source = cli._build_data_source(str(tmp_path / 'profile.db'))
    data_source.execute(v293.CREATE_TABLE)
    data_source.execute(v293.CREATE_INDEX)
    return data_source


def _run(data_source, *args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(['profile'] + list(args), data_source=data_source)
    return code, out.getvalue(), err.getvalue()


# ── profile 管理入口 ───────────────────────────────────────────────────

def test_set_is_readable_by_load_profile(ds):
    code, out, err = _run(ds, 'set', '--object-type', 'domain',
                          '--bindings', _BINDINGS)
    assert code == 0, err
    payload = json.loads(out)
    assert payload['action'] == 'created'

    profile = load_profile(ds, 'domain')
    assert profile['source'] == 'stored'
    assert profile['bindings'] == [
        {'field': 'code', 'rename_from': '领域编码'}]
    assert profile['table'] == 'domains'

    code, out, err = _run(ds, 'show', '--object-type', 'domain')
    assert code == 0, err
    shown = json.loads(out)
    assert shown['profile_name'] == 'default'
    assert shown['version'] == 1


def test_set_same_key_updates_without_duplicate(ds):
    assert _run(ds, 'set', '--object-type', 'domain',
                '--bindings', _BINDINGS)[0] == 0
    code, out, err = _run(ds, 'set', '--object-type', 'domain',
                          '--bindings', '[]')
    assert code == 0, err
    assert json.loads(out)['action'] == 'updated'

    code, out, err = _run(ds, 'list', '--object-type', 'domain')
    assert code == 0, err
    rows = json.loads(out)
    assert len(rows) == 1
    assert load_profile(ds, 'domain')['bindings'] == []


def test_set_accepts_derived_placeholder_and_consistent_explicit(ds):
    assert _run(ds, 'set', '--object-type', 'domain',
                '--bindings', '[]')[0] == 0
    profile = load_profile(ds, 'domain')
    assert profile['source'] == 'stored'

    # 显式 JSON 与现算一致 → 接受；偏差 → TARGET_DRIFT。
    code, _, err = _run(ds, 'set', '--object-type', 'domain',
                        '--bindings', '[]',
                        '--target-structure', '{"business_key": ["code"]}')
    assert code == 0, err

    code, _, err = _run(ds, 'set', '--object-type', 'domain',
                        '--bindings', '[]',
                        '--target-structure',
                        '{"fields": [{"id": "bogus_field"}]}')
    assert code == 1
    assert errors.TARGET_DRIFT in err


def test_set_rejects_invalid_inputs(ds):
    assert _run(ds, 'set', '--object-type', 'domain', '--bindings', _BINDINGS,
                '--version', '0')[0] == 2
    assert _run(ds, 'set', '--object-type', 'domain', '--bindings', _BINDINGS,
                '--name', '   ')[0] == 2
    assert _run(ds, 'set', '--object-type', 'domain',
                '--bindings', 'not-json')[0] == 2
    assert _run(ds, 'set', '--object-type', 'domain',
                '--bindings', '{"field": "code"}')[0] == 2
    assert _run(ds, 'set', '--object-type', 'domain',
                '--bindings', '[{"rename_from": "旧编码"}]')[0] == 2

    with pytest.raises(ValueError):
        upsert_profile(ds, 'domain', bindings=[], import_mode_default='replace')


def test_set_unknown_object_uses_dependency_missing(ds):
    code, _, err = _run(ds, 'set', '--object-type', 'ghost_object',
                        '--bindings', '[]')
    assert code == 1
    assert errors.DEPENDENCY_MISSING in err


def test_list_and_delete_respect_tenant(ds):
    assert _run(ds, 'set', '--object-type', 'domain', '--bindings', '[]')[0] == 0
    assert _run(ds, 'set', '--object-type', 'domain', '--bindings', '[]',
                '--tenant-id', '2')[0] == 0

    code, out, err = _run(ds, 'list', '--object-type', 'domain')
    assert code == 0, err
    assert len(json.loads(out)) == 1

    code, out, err = _run(ds, 'delete', '--object-type', 'domain')
    assert code == 0, err
    assert json.loads(out)['deleted'] == 1

    assert _run(ds, 'show', '--object-type', 'domain')[0] == 1
    code, out, err = _run(ds, 'list', '--object-type', 'domain',
                          '--tenant-id', '2')
    assert code == 0, err
    assert len(json.loads(out)) == 1


# ── 元模型派生 ─────────────────────────────────────────────────────────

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


# ── profile 读取租户隔离（P0-A）────────────────────────────────────────

def _bindings(label):
    return [{'field': 'code', 'rename_from': label}]


def test_load_profile_isolated_by_tenant(ds):
    upsert_profile(ds, 'domain', tenant_id=1, bindings=_bindings('租户1'))
    upsert_profile(ds, 'domain', tenant_id=2, bindings=_bindings('租户2'))

    p1 = load_profile(ds, 'domain', tenant_id=1)
    p2 = load_profile(ds, 'domain', tenant_id=2)

    assert p1['source'] == 'stored'
    assert p2['source'] == 'stored'
    assert p1['bindings'] == _bindings('租户1')
    assert p2['bindings'] == _bindings('租户2')


def test_load_profile_missing_tenant_row_falls_back_to_derived(ds):
    upsert_profile(ds, 'domain', tenant_id=2, bindings=_bindings('租户2'))

    profile = load_profile(ds, 'domain', tenant_id=1)

    assert profile['source'] == 'derived'
    assert profile['bindings'] == []


def test_load_profile_default_tenant_is_one(ds):
    upsert_profile(ds, 'domain', tenant_id=2, bindings=_bindings('租户2'))

    profile = load_profile(ds, 'domain')

    assert profile['source'] == 'derived'