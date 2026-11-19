# -*- coding: utf-8 -*-
"""迁移 profile 读取租户隔离（P0-A）。

覆盖：
  · 同 `(object_type, profile_name, version)` 在两租户并存时，读取各取本租户行；
  · 本租户无行时不命中他租户，回落派生；
  · 无请求上下文（默认租户 1）不读到租户 2 的行。
"""

import pytest

from meta.core.migration.profile import load_profile, upsert_profile
from meta.migrations import v293__migration_profiles as v293
from meta.tools import migration as cli

pytestmark = pytest.mark.unit


@pytest.fixture()
def ds(tmp_path):
    data_source = cli._build_data_source(str(tmp_path / 'profile.db'))
    data_source.execute(v293.CREATE_TABLE)
    data_source.execute(v293.CREATE_INDEX)
    return data_source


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
