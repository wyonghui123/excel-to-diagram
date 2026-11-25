# ALLOW_RAW_SQL: 直接建 migration_profiles 表并核对 CLI 写入结果（守卫豁免）
# -*- coding: utf-8 -*-
"""迁移 profile 管理入口测试：`python -m meta.tools.migration profile ...`。

覆盖：
  · set 写入后读路径（load_profile）命中存储版本；
  · 同键 upsert 幂等（不产生重复行）；
  · 非法入参（版本 / 名称 / bindings / 导入模式）被拒绝；
  · 未注册对象与派生漂移沿用迁移错误码；
  · show / list / delete 与租户隔离。
"""

import contextlib
import io
import json

import pytest

from meta.core.migration import errors
from meta.core.migration.profile import load_profile, upsert_profile
from meta.migrations import v293__migration_profiles as v293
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
