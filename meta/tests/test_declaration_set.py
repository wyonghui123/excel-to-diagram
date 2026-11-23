# -*- coding: utf-8 -*-
"""[P3-0 2026-11-23] 声明集快照单元测试（临时目录，不碰 .runtime）。"""
import json

import pytest

from meta.core import declaration_set as dset


def _seed(schema_dir):
    (schema_dir / 'action_schemas').mkdir(parents=True, exist_ok=True)
    (schema_dir / 'a.yaml').write_text('id: a\nname: A\n', encoding='utf-8')
    (schema_dir / 'b.yaml').write_text('id: b\nname: B\n', encoding='utf-8')
    (schema_dir / 'action_schemas' / 'in.json').write_text(
        json.dumps({'type': 'object'}), encoding='utf-8')


def _build(schema_dir, root, version='2026.11.23-1'):
    snapshot = dset.build(schema_dir=schema_dir, version=version, approved_by='pm')
    dset.save(snapshot, root=root)
    return snapshot


def test_build_covers_yaml_and_action_schemas(tmp_path):
    schema_dir = tmp_path / 'schemas'
    schema_dir.mkdir()
    _seed(schema_dir)
    snapshot = _build(schema_dir, tmp_path / 'sets')
    paths = [item['path'] for item in snapshot['files']]
    assert paths == ['a.yaml', 'b.yaml', 'action_schemas/in.json']
    assert snapshot['fingerprint'] == dset.fingerprint(snapshot['files'])


def test_fingerprint_is_order_insensitive():
    files = [{'path': 'a', 'sha256': '1'}, {'path': 'b', 'sha256': '2'}]
    assert dset.fingerprint(files) == dset.fingerprint(list(reversed(files)))


def test_save_refuses_overwrite(tmp_path):
    schema_dir = tmp_path / 'schemas'
    schema_dir.mkdir()
    _seed(schema_dir)
    root = tmp_path / 'sets'
    _build(schema_dir, root)
    with pytest.raises(FileExistsError):
        _build(schema_dir, root)


def test_verify_without_active_is_clean(tmp_path):
    schema_dir = tmp_path / 'schemas'
    schema_dir.mkdir()
    _seed(schema_dir)
    assert dset.verify(schema_dir=schema_dir, root=tmp_path / 'sets') == []


def test_activate_and_verify_clean(tmp_path):
    schema_dir = tmp_path / 'schemas'
    schema_dir.mkdir()
    _seed(schema_dir)
    root = tmp_path / 'sets'
    snapshot = _build(schema_dir, root)
    activated = dset.activate(snapshot['version'], root=root)
    assert activated['published_at']
    assert dset.active(root=root)['version'] == snapshot['version']
    assert dset.verify(schema_dir=schema_dir, root=root) == []


def test_verify_detects_drift(tmp_path):
    schema_dir = tmp_path / 'schemas'
    schema_dir.mkdir()
    _seed(schema_dir)
    root = tmp_path / 'sets'
    snapshot = _build(schema_dir, root)
    dset.activate(snapshot['version'], root=root)

    (schema_dir / 'a.yaml').write_text('id: a\nname: A2\n', encoding='utf-8')
    (schema_dir / 'c.yaml').write_text('id: c\nname: C\n', encoding='utf-8')

    problems = dset.verify(schema_dir=schema_dir, root=root)
    text = '\n'.join(problems)
    assert '内容已修改: a.yaml' in text
    assert '工作区新增未发布: c.yaml' in text


def test_next_version_increments_same_day(tmp_path):
    first = dset.next_version(tmp_path)
    (tmp_path / (first + '.json')).write_text('{}', encoding='utf-8')
    second = dset.next_version(tmp_path)
    assert first.rsplit('-', 1)[0] == second.rsplit('-', 1)[0]
    assert int(second.rsplit('-', 1)[1]) == int(first.rsplit('-', 1)[1]) + 1


def test_build_rejects_empty_dir(tmp_path):
    empty = tmp_path / 'empty'
    empty.mkdir()
    with pytest.raises(ValueError):
        dset.build(schema_dir=empty, version='x')
