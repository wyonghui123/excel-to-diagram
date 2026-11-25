# -*- coding: utf-8 -*-
"""[P4-5a 2026-11-23] 状态动作乐观锁声明（T4）加载器用例。"""
import pytest
import yaml

from meta.core import concurrency_policy
from meta.core.concurrency_policy import ConcurrencyDeclarationError


def _write(directory, object_type, data):
    path = directory / '{0}.yaml'.format(object_type)
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding='utf-8')
    return path


@pytest.fixture()
def schemas(tmp_path, monkeypatch):
    monkeypatch.setattr(concurrency_policy, 'SCHEMA_DIR', tmp_path)
    concurrency_policy.clear_cache()
    yield tmp_path
    concurrency_policy.clear_cache()


def _base(**extra):
    data = {
        'id': 'demo',
        'document': {'version_field': 'version'},
        'fields': [
            {'id': 'version', 'type': 'integer'},
            {'id': 'name', 'type': 'string'},
        ],
    }
    data.update(extra)
    return data


def test_missing_block_returns_none(schemas):
    _write(schemas, 'demo', _base())

    assert concurrency_policy.get_policy('demo') is None


def test_defaults_to_document_version_field(schemas):
    _write(schemas, 'demo', _base(concurrency={'strategy': 'optimistic'}))

    policy = concurrency_policy.get_policy('demo')

    assert policy is not None
    assert policy.field == 'version'
    assert policy.strategy == 'optimistic'
    assert policy.required is False
    assert policy.enabled is True


def test_explicit_field_and_required(schemas):
    _write(schemas, 'demo', _base(
        concurrency={'field': 'version', 'required': True}))

    policy = concurrency_policy.get_policy('demo')

    assert policy.required is True


def test_unknown_key_is_rejected(schemas):
    _write(schemas, 'demo', _base(concurrency={'stategy': 'optimistic'}))

    with pytest.raises(ConcurrencyDeclarationError) as exc:
        concurrency_policy.get_policy('demo')

    assert '未知键' in str(exc.value)


def test_strategy_none_with_required_is_rejected(schemas):
    _write(schemas, 'demo', _base(
        concurrency={'strategy': 'none', 'required': True}))

    with pytest.raises(ConcurrencyDeclarationError) as exc:
        concurrency_policy.get_policy('demo')

    assert 'required' in str(exc.value)


def test_field_must_be_declared_integer(schemas):
    _write(schemas, 'demo', _base(concurrency={'field': 'name'}))

    with pytest.raises(ConcurrencyDeclarationError) as exc:
        concurrency_policy.get_policy('demo')

    assert '整型' in str(exc.value)


def test_unknown_field_is_rejected(schemas):
    _write(schemas, 'demo', _base(concurrency={'field': 'missing'}))

    with pytest.raises(ConcurrencyDeclarationError) as exc:
        concurrency_policy.get_policy('demo')

    assert '未在 fields' in str(exc.value)


def test_collect_errors_aggregates_bad_declarations(schemas):
    _write(schemas, 'demo', _base(concurrency={'field': 'name'}))

    issues = concurrency_policy.collect_errors()

    assert len(issues) == 1
    bo, path, message = issues[0]
    assert bo == 'demo'
    assert path.endswith('demo.yaml')
    assert '整型' in message
