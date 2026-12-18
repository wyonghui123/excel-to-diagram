# -*- coding: utf-8 -*-
"""lookup_sequence.steps 结构校验（CPQ T4）

契约: steps = [{"seq": 1, "key_schema_id": 12}, ...]
运行时容错（坏步骤丢弃 + 告警）；存量体检严格（errors 非空即失败）。
"""

import json
import os
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.core.lookup_sequence_validator import normalize_steps, validate_repository


def test_empty_values_return_empty_result():
    for raw in (None, ''):
        cleaned, errors, warnings = normalize_steps(raw)
        assert cleaned == []
        assert errors == []
        assert warnings == []


def test_json_string_is_parsed_and_sorted_by_seq():
    raw = json.dumps([{'seq': 2, 'key_schema_id': 22},
                      {'seq': 1, 'key_schema_id': 11}])
    cleaned, errors, warnings = normalize_steps(raw)
    assert cleaned == [{'seq': 1, 'key_schema_id': 11},
                       {'seq': 2, 'key_schema_id': 22}]
    assert errors == []
    assert warnings == []


def test_unknown_keys_only_warn():
    cleaned, errors, warnings = normalize_steps(
        [{'seq': 1, 'key_schema_id': 11, 'exclusive': True}])
    assert cleaned == [{'seq': 1, 'key_schema_id': 11}]
    assert errors == []
    assert len(warnings) == 1 and 'exclusive' in warnings[0]


@pytest.mark.parametrize('step, keyword', [
    ({'key_schema_id': 11}, 'seq'),
    ({'seq': 0, 'key_schema_id': 11}, 'seq'),
    ({'seq': 1}, 'key_schema_id'),
    ({'seq': True, 'key_schema_id': 11}, 'seq'),
])
def test_missing_or_invalid_required_keys_are_errors(step, keyword):
    cleaned, errors, _warnings = normalize_steps([step])
    assert cleaned == []
    assert any(keyword in message for message in errors)


def test_duplicate_seq_is_error():
    cleaned, errors, _warnings = normalize_steps([
        {'seq': 1, 'key_schema_id': 11},
        {'seq': 1, 'key_schema_id': 12},
    ])
    assert cleaned == [{'seq': 1, 'key_schema_id': 11}]
    assert any('重复' in message for message in errors)


def test_non_list_and_empty_list_are_errors():
    for raw in ({'seq': 1}, [], 'not-json'):
        cleaned, errors, _warnings = normalize_steps(raw)
        assert cleaned == []
        assert errors


def test_validate_repository_checks_existing_rows():
    conn = _p2_mem_conn()
    conn.execute(
        'CREATE TABLE lookup_sequences (id INTEGER PRIMARY KEY, code TEXT, steps TEXT)')
    conn.execute(
        'INSERT INTO lookup_sequences (id, code, steps) VALUES (1, ?, ?)',
        ('ok', json.dumps([{'seq': 1, 'key_schema_id': 11}])))
    conn.execute(
        'INSERT INTO lookup_sequences (id, code, steps) VALUES (2, ?, ?)',
        ('bad', json.dumps([{'seq': 0, 'key_schema_id': 11}])))

    report = validate_repository(conn)
    assert report['checked'] == 2
    assert len(report['errors']) == 1
    assert 'bad' in report['errors'][0]


def test_validate_repository_missing_table_only_warns():
    conn = _p2_mem_conn()
    report = validate_repository(conn)
    assert report['checked'] == 0
    assert report['errors'] == []
    assert report['warnings']