# -*- coding: utf-8 -*-
"""DQ 只读扫描（MDM-P1 2026-11-22）。

覆盖 AC-MDM-11 / AC-MDM-12 / AC-MDM-20：
1. 规则加载：闭集 check、字段存在性、未知键 → ``DqRuleError``；
2. 各闭集检查器的 SQL 与计数口径；
3. 只读：所有语句 SELECT、脚本数据源无写入；连跑 3 次结果一致；
4. 报告落文件：latest.json + 历史文件，samples ≤ 5；
5. API：report 404/200、scan 403/200。
"""

import json
import os
import sys
from pathlib import Path

import pytest
import yaml
from flask import Flask

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
sys.path.insert(0, PROJECT_ROOT)

from meta.api import master_data_api
from meta.core import data_quality
from meta.core.data_quality import (
    DqReport,
    DqRule,
    DqRuleError,
    load_rules,
    scan_data_quality,
)
from meta.core.models import FieldStorage, FieldType, MetaField, MetaObject


# ─── 测试元数据 ─────────────────────────────────────────────────────────

def _field(field_id, field_type=FieldType.INTEGER):
    return MetaField(
        id=field_id,
        name=field_id,
        field_type=field_type,
        db_column=field_id,
        storage=FieldStorage.STORED,
    )


def _object(object_id, table, field_ids, string_fields=()):
    string_fields = set(string_fields)
    fields = [
        _field(field_id, FieldType.STRING if field_id in string_fields
               else FieldType.INTEGER)
        for field_id in field_ids
    ]
    return MetaObject(id=object_id, name=object_id, table_name=table,
                      fields=fields)


PARTY = _object('party', 'parties', ['id', 'name', 'code'],
                string_fields=('name', 'code'))
UOM = _object('item_uom_conversion', 'item_uom_conversions', ['id', 'factor'])
XREF = _object('item_xref', 'item_xrefs',
               ['id', 'item_id', 'partner_type', 'part_no'],
               string_fields=('partner_type', 'part_no'))
SALES_LINE = _object('sales_order_line', 'sales_order_lines',
                     ['id', 'item_id', 'customer_item_code', 'status'],
                     string_fields=('customer_item_code', 'status'))

_REGISTRY = {
    item.id: item for item in (PARTY, UOM, XREF, SALES_LINE)
}


def _resolver(object_id):
    return _REGISTRY.get(object_id)


def _rule(check, field='name', object_id='party', severity='warning',
          params=None, db_column=None):
    return DqRule(
        id='r1', object=object_id, severity=severity, check=check,
        field=field, params=params or {}, db_column=db_column or field,
        source_file='test.yaml',
    )


class _ScriptedDS:
    """按 SQL 片段返回固定行；拒绝任何非 SELECT 语句。"""

    def __init__(self, mapping=None):
        self.mapping = mapping or {}
        self.calls = []

    def query(self, sql, params=()):
        assert sql.lstrip().upper().startswith('SELECT'), sql
        self.calls.append((sql, list(params)))
        for token, rows in self.mapping.items():
            if token in sql:
                return rows
        return []


def _scan(rules, ds, output_dir=None, write=False):
    return scan_data_quality(
        rules=rules, data_source=ds, registry_get=_resolver,
        output_dir=output_dir, write_report=write,
    )


# ─── 规则加载 ───────────────────────────────────────────────────────────

class TestLoadRules:

    def test_unknown_check_is_rejected(self, tmp_path):
        path = tmp_path / 'bad.yaml'
        path.write_text(
            'version: 1\nrules:\n'
            '  - {id: bad, object: party, severity: error, '
            'check: script, field: name}\n',
            encoding='utf-8',
        )
        with pytest.raises(DqRuleError):
            load_rules(rules_dir=tmp_path, registry_get=_resolver)

    def test_unknown_field_is_rejected(self, tmp_path):
        path = tmp_path / 'bad.yaml'
        path.write_text(
            'version: 1\nrules:\n'
            '  - {id: bad, object: party, severity: error, '
            'check: required, field: nope}\n',
            encoding='utf-8',
        )
        with pytest.raises(DqRuleError):
            load_rules(rules_dir=tmp_path, registry_get=_resolver)

    def test_unknown_rule_key_is_rejected(self, tmp_path):
        path = tmp_path / 'bad.yaml'
        path.write_text(
            'version: 1\nrules:\n'
            '  - {id: bad, object: party, severity: error, '
            'check: required, field: name, script: x}\n',
            encoding='utf-8',
        )
        with pytest.raises(DqRuleError):
            load_rules(rules_dir=tmp_path, registry_get=_resolver)

    def test_valid_rule_caches_db_column(self, tmp_path):
        path = tmp_path / 'ok.yaml'
        path.write_text(
            'version: 1\nrules:\n'
            '  - {id: party_name, object: party, severity: error, '
            'check: required, field: name}\n',
            encoding='utf-8',
        )
        rules = load_rules(rules_dir=tmp_path, registry_get=_resolver)
        assert len(rules) == 1
        assert rules[0].db_column == 'name'

    def test_project_rule_files_use_real_schema_fields(self):
        from meta.core.yaml_loader import parse_meta_object

        schemas = Path(PROJECT_ROOT) / 'meta' / 'schemas'
        metas = {}
        for object_id, file_name in (
                ('party', 'party'), ('item_uom_conversion', 'item_uom_conversion'),
                ('sales_order_line', 'sales_order_line'),
                ('purchase_order_line', 'purchase_order_line'),
                ('item_xref', 'item_xref'),
                ('person_contact', 'person_contact'),
                ('person_bank_account', 'person_bank_account'),
                ('dependent', 'dependent'),
                ('person_document', 'person_document'),
                ('person_identification', 'person_identification'),
                # [EM-P0-3 2026-12-18] 首批 MDM 新增 DQ 规则（8 → 17）
                ('item', 'items'), ('location', 'location'), ('org', 'org'),
                ('org_unit', 'org_unit'), ('employee', 'employee'),
                ('equipment', 'equipment'), ('resource', 'resource'),
                ('work_definition', 'work_definition'),
                ('reason_code', 'reason_code')):
            raw = yaml.safe_load(
                (schemas / '{0}.yaml'.format(file_name)).read_text(encoding='utf-8'))
            metas[object_id] = parse_meta_object(raw, file_name + '.yaml')

        rules = load_rules(registry_get=metas.get)
        assert {
            'party_name_required',
            'party_code_required',
            'party_code_unique',
            'item_uom_factor_positive',
            'sales_line_customer_item_code_snapshot',
            'purchase_line_supplier_item_code_snapshot',
            'person_contact_person_ref',
            'person_contact_value_unique',
            'person_bank_account_no_hash_unique',
            'person_bank_account_no_hash_format',
            'dependent_member_person_ref',
            'person_document_no_unique',
            'person_identification_no_hash_unique',
            'person_identification_person_ref',
        } <= {rule.id for rule in rules}


# ─── 闭集检查器 ─────────────────────────────────────────────────────────

class TestCheckers:

    def test_required_counts_blank_rows(self):
        ds = _ScriptedDS({
            'AS scanned': [{'scanned': 4, 'failed': 1}],
            'WHERE name IS NULL': [{'id': 7, 'value': None}],
        })
        result = _scan([_rule('required')], ds).rules[0]
        assert result.scanned == 4
        assert result.failed == 1
        assert result.samples == [{'id': 7, 'value': None}]

    def test_range_uses_exclusive_min(self):
        ds = _ScriptedDS({'AS scanned': [{'scanned': 5, 'failed': 2}]})
        result = _scan([_rule(
            'range', field='factor', object_id='item_uom_conversion',
            params={'min': 0, 'exclusive_min': True})], ds).rules[0]

        assert result.scanned == 5
        assert result.failed == 2
        assert 'factor <= ?' in ds.calls[0][0]
        assert ds.calls[0][1] == [0]

    def test_unique_groups_by_declared_fields(self):
        ds = _ScriptedDS({
            'AS scanned': [{'scanned': 3}],
            'AS failed': [{'failed': 1}],
            'ORDER BY n DESC': [{'value': 'A', 'n': 2}],
        })
        result = _scan([_rule(
            'unique', field='code',
            params={'group': ['name']})], ds).rules[0]

        assert result.failed == 1
        failed_sql = next(sql for sql, _ in ds.calls if 'AS failed' in sql)
        assert 'GROUP BY name, code' in failed_sql
        assert 'HAVING COUNT(*) > 1' in failed_sql

    def test_regex_caps_samples_at_five(self):
        values = [{'id': index, 'value': 'abc'} for index in range(7)]
        ds = _ScriptedDS({
            'SELECT COUNT(*) AS scanned FROM parties': [{'scanned': 10}],
            'SELECT id, code AS value FROM parties': values,
        })
        result = _scan([_rule(
            'regex', field='code',
            params={'pattern': r'^[A-Z]{3}$'})], ds).rules[0]

        assert result.scanned == 10
        assert result.failed == 7
        assert len(result.samples) == data_quality.MAX_SAMPLES

    def test_referential_exists_uses_not_exists(self):
        ds = _ScriptedDS({
            'AS scanned': [{'scanned': 6, 'failed': 2}],
            'SELECT s.id': [{'id': 9, 'value': 404}],
        })
        result = _scan([_rule(
            'referential_exists', field='item_id',
            object_id='sales_order_line',
            params={'target_object': 'item_xref', 'target_field': 'id'})],
            ds).rules[0]

        assert result.failed == 2
        assert 'NOT EXISTS' in ds.calls[0][0]
        assert 'item_xrefs' in ds.calls[0][0]

    def test_not_null_rate_reports_nulls_below_threshold(self):
        ds = _ScriptedDS({
            'AS scanned': [{'scanned': 10, 'nulls': 3}],
            'SELECT id': [{'id': 1, 'value': None}],
        })
        result = _scan([_rule(
            'not_null_rate', field='code',
            params={'threshold': 0.8})], ds).rules[0]

        assert result.scanned == 10
        assert result.failed == 3
        assert len(result.samples) == 1

    def test_not_null_rate_passes_above_threshold(self):
        ds = _ScriptedDS({'AS scanned': [{'scanned': 10, 'nulls': 1}]})
        result = _scan([_rule(
            'not_null_rate', field='code',
            params={'threshold': 0.8})], ds).rules[0]

        assert result.failed == 0
        assert result.samples == []
        assert len(ds.calls) == 1

    def test_enum_membership_uses_resolved_values(self, monkeypatch):
        from meta.core import enum_resolver

        monkeypatch.setattr(enum_resolver, 'get_enum_map',
                            lambda meta_field, ds: {'A': 'A', 'B': 'B'})
        monkeypatch.setattr(enum_resolver, 'get_enum_type_id',
                            lambda meta_field: 'party_status')
        ds = _ScriptedDS({
            'AS scanned': [{'scanned': 6, 'failed': 1}],
            'SELECT id': [{'id': 5, 'value': 'X'}],
        })
        result = _scan([_rule(
            'enum_membership', field='code',
            params={'enum_type': 'party_status'})], ds).rules[0]

        assert result.failed == 1
        assert 'NOT IN (?, ?)' in ds.calls[0][0]
        assert ds.calls[0][1] == ['A', 'B']

    def test_xref_snapshot_exempts_closed_rows(self):
        ds = _ScriptedDS({
            'AS scanned': [{'scanned': 5, 'failed': 1}],
            'SELECT s.id': [{'id': 11, 'value': 'OLD-001'}],
        })
        result = _scan([_rule(
            'xref_snapshot_mismatch', field='customer_item_code',
            object_id='sales_order_line',
            params={
                'item_field': 'item_id',
                'partner_type': 'customer',
                'target_object': 'item_xref',
                'target_field': 'part_no',
                'exempt': {'field': 'status', 'values': ['closed', 'cancelled']},
            })], ds).rules[0]

        assert result.failed == 1
        assert result.samples == [{'id': 11, 'value': 'OLD-001'}]
        count_sql, params = ds.calls[0]
        assert 'x.partner_type = ?' in count_sql
        assert 'NOT IN (?, ?)' in count_sql
        assert params == ['customer', 'closed', 'cancelled']


# ─── 只读 / 幂等 / 报告 ─────────────────────────────────────────────────

class TestScanBehaviour:

    def test_three_runs_are_idempotent_and_read_only(self):
        mapping = {
            'AS scanned': [{'scanned': 4, 'failed': 1}],
            'WHERE name IS NULL': [{'id': 7, 'value': None}],
        }
        ds = _ScriptedDS(mapping)
        snapshots = []
        for _ in range(3):
            report = _scan([_rule('required')], ds)
            payload = report.as_dict()
            payload.pop('run_at')
            for item in payload['rules']:
                item.pop('run_at')
            snapshots.append(payload)

        assert snapshots[0] == snapshots[1] == snapshots[2]
        assert ds.calls
        assert all(sql.lstrip().upper().startswith('SELECT')
                   for sql, _ in ds.calls)

    def test_report_written_to_latest_and_history(self, tmp_path):
        ds = _ScriptedDS({
            'AS scanned': [{'scanned': 4, 'failed': 1}],
            'WHERE name IS NULL': [{'id': 7, 'value': None}],
        })
        _scan([_rule('required')], ds, output_dir=tmp_path, write=True)

        latest = tmp_path / data_quality.LATEST_REPORT_NAME
        assert latest.is_file()
        history = list(tmp_path.glob('dq_*.json'))
        assert len(history) == 1

        payload = json.loads(latest.read_text(encoding='utf-8'))
        assert payload['totals']['rules'] == 1
        assert len(payload['rules'][0]['samples']) <= data_quality.MAX_SAMPLES


# ─── API ────────────────────────────────────────────────────────────────

def _view(func):
    while hasattr(func, '__wrapped__'):
        func = func.__wrapped__
    return func


def _call(func, path, method='GET', body=None):
    app = Flask(__name__)
    kwargs = {'method': method}
    if body is not None:
        kwargs['data'] = json.dumps(body)
        kwargs['content_type'] = 'application/json'
    with app.test_request_context(path, **kwargs):
        payload = _view(func)()
    if isinstance(payload, tuple):
        return payload
    return payload, 200


class TestDqApi:

    def test_report_missing_returns_404(self, tmp_path, monkeypatch):
        monkeypatch.setattr(data_quality, 'EXPORT_DIR', tmp_path)
        response, status = _call(
            master_data_api.get_dq_report, '/api/v2/master-data/dq/report')
        assert status == 404
        assert response.get_json()['error_code'] == 'DQ_REPORT_NOT_FOUND'

    def test_report_reads_latest_projection(self, tmp_path, monkeypatch):
        payload = {'run_at': '2026-11-22T10:00:00', 'totals': {'rules': 0},
                   'rules': []}
        (tmp_path / data_quality.LATEST_REPORT_NAME).write_text(
            json.dumps(payload), encoding='utf-8')
        monkeypatch.setattr(data_quality, 'EXPORT_DIR', tmp_path)

        response, status = _call(
            master_data_api.get_dq_report, '/api/v2/master-data/dq/report')
        assert status == 200
        assert response.get_json()['data'] == payload

    def test_scan_requires_admin(self, monkeypatch):
        monkeypatch.setattr(master_data_api, 'is_admin', lambda: False)
        response, status = _call(
            master_data_api.trigger_dq_scan,
            '/api/v2/master-data/dq/scan', method='POST', body={})
        assert status == 403
        assert response.get_json()['error_code'] == 'FORBIDDEN'

    def test_scan_returns_report_for_admin(self, monkeypatch):
        captured = {}

        def _fake_scan(object_type=None, rule_id=None, **_kwargs):
            captured['object_type'] = object_type
            captured['rule_id'] = rule_id
            return DqReport(run_at='2026-11-22T10:00:00', rules=[])

        monkeypatch.setattr(master_data_api, 'is_admin', lambda: True)
        monkeypatch.setattr(data_quality, 'scan_data_quality', _fake_scan)

        response, status = _call(
            master_data_api.trigger_dq_scan,
            '/api/v2/master-data/dq/scan', method='POST',
            body={'object': 'party'})
        assert status == 200
        assert response.get_json()['data']['totals']['rules'] == 0
        assert captured == {'object_type': 'party', 'rule_id': None}
