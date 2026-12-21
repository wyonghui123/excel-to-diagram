# -*- coding: utf-8 -*-
"""交易领域 lint 插件测试（T-8：TINV-01 / TQL-01 / TFIN-01，advisory/WARN）。"""
from __future__ import annotations

from pathlib import Path

from meta.tools import transaction_lint as lint
from meta.transaction import config as tcfg
from meta.transaction.lint_rules import rules_for


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')


def _config(enabled='[TINV-01, TQL-01, TFIN-01]') -> str:
    return '''
version: 1
scope:
  categories: [business_document, business_document_line, transactional, relationship, fact]
  state_machine_categories: [business_document]
  status_field_patterns: ["status", "state", "*_status"]
declarations: {}
core_flows: []
domain_lint:
  enabled: %s
''' % enabled


def _inv_schema(unique: bool = True, field: bool = True) -> str:
    lines = ['id: inventory_transaction', 'table_name: inventory_transactions',
             'semantics: {category: business_document_line}', 'fields:']
    if field:
        lines.append('  - id: reversal_of_transaction_id')
    lines += ['indexes:', '  - fields: [reversal_of_transaction_id]',
              '    unique: %s' % ('true' if unique else 'false'),
              '    name: uq_inv_tx_reversal']
    return '\n'.join(lines) + '\n'


def _issue_schema() -> str:
    return '''
id: inventory_issue
table_name: inventory_issues
semantics: {category: business_document}
fields:
  - id: id
  - id: status
  - id: reversal_of_issue_id
'''


def _inspection_schema(states, enum_values) -> str:
    lines = ['id: inspection', 'table_name: inspections',
             'semantics: {category: business_document}', 'fields:',
             '  - id: status', '    enum_values:']
    lines += ['      - value: %s' % v for v in enum_values]
    lines.append('states:')
    lines += ['  - {code: %s, category: normal}' % s for s in states]
    return '\n'.join(lines) + '\n'


def _invoice_schema(obj: str, unique: bool = True) -> str:
    return '''
id: %s
table_name: %ss
semantics: {category: business_document}
fields:
  - id: reversal_of_invoice_id
indexes:
  - fields: [reversal_of_invoice_id]
    unique: %s
    name: uq_%s_reversal
''' % (obj, obj, 'true' if unique else 'false', obj)


def _base_root(tmp_path: Path) -> Path:
    _write(tmp_path / tcfg.CONFIG_REL, _config())
    _write(tmp_path / tcfg.BASELINE_REL,
           'version: 1\nbaselines: {TBG-01: [], TBG-02: [], TBG-03: [], TBG-05: []}\n')
    _write(tmp_path / 'meta/schemas/inventory_transaction.yaml', _inv_schema())
    _write(tmp_path / 'meta/schemas/inventory_issue.yaml', _issue_schema())
    _write(tmp_path / 'meta/schemas/inspection.yaml',
           _inspection_schema(['pending', 'accepted'], ['pending', 'accepted']))
    _write(tmp_path / 'meta/schemas/vendor_invoice.yaml', _invoice_schema('vendor_invoice'))
    _write(tmp_path / 'meta/schemas/customer_invoice.yaml', _invoice_schema('customer_invoice'))
    return tmp_path


def test_plugins_registered_and_advisory_not_mg05_duplicate():
    rules = rules_for()
    assert {r.rule_id for r in rules} == {'TINV-01', 'TQL-01', 'TFIN-01'}
    by_id = {r.rule_id: r for r in rules}
    assert by_id['TINV-01'].domain == 'inventory'
    assert by_id['TQL-01'].domain == 'quality'
    assert by_id['TFIN-01'].domain == 'finance'
    for rule in rules:
        assert rule.severity == 'WARN'
        assert rule.owner and rule.spec_ref
    source = (Path(__file__).resolve().parents[3] /
              'meta/transaction/lint_rules/domains.py').read_text(encoding='utf-8')
    assert 'validate_readonly_forms' not in source
    assert 'masterdata_service_bindings' not in source


def test_positive_fixture_passes(tmp_path):
    root = _base_root(tmp_path)
    report = lint.run_lint(root)
    assert report['ok'] is True
    assert report['summary']['error'] == 0
    assert report['summary']['warn'] == 0
    assert report['summary']['rule_ids'] == ['TINV-01', 'TQL-01', 'TFIN-01']


def test_negative_cases_are_advisory_warn_with_fix_hint(tmp_path):
    root = _base_root(tmp_path)
    # TINV-01: 去掉唯一索引 + 去掉 inventory_issue 溯源字段
    _write(root / 'meta/schemas/inventory_transaction.yaml', _inv_schema(unique=False))
    _write(root / 'meta/schemas/inventory_issue.yaml',
           _issue_schema().replace('  - id: reversal_of_issue_id\n', ''))
    report = lint.run_lint(root, domain='inventory')
    assert report['ok'] is True  # advisory/WARN 不阻断
    assert report['summary']['warn'] == 2
    for item in report['issues']:
        assert item['rule_id'] == 'TINV-01'
        assert item['fix_hint'] and item['file']

    # TQL-01: states 与 status.enum_values 漂移
    _write(root / 'meta/schemas/inspection.yaml',
           _inspection_schema(['pending', 'accepted'], ['pending', 'rejected']))
    tql = lint.run_lint(root, rule_id='TQL-01')
    assert tql['summary']['warn'] == 1
    assert '不一致' in tql['issues'][0]['message']

    # TFIN-01: 客户发票缺少唯一红冲索引
    _write(root / 'meta/schemas/customer_invoice.yaml',
           _invoice_schema('customer_invoice', unique=False))
    tfin = lint.run_lint(root, domain='finance')
    assert tfin['summary']['warn'] == 1
    assert tfin['issues'][0]['object'] == 'customer_invoice'


def test_unknown_domain_is_error_and_enabled_filter(tmp_path):
    root = _base_root(tmp_path)
    bad = lint.run_lint(root, domain='unknown_domain')
    assert bad['ok'] is False
    assert any(i['rule_id'] == 'TRANSACTION-LINT-DOMAIN' for i in bad['issues'])

    _write(root / tcfg.CONFIG_REL, _config('[TINV-01]'))
    filtered = lint.run_lint(root)
    assert filtered['summary']['rule_ids'] == ['TINV-01']

    # spec 示例：enabled 也允许领域名，而不是静默零规则
    _write(root / tcfg.CONFIG_REL, _config('[inventory, quality]'))
    by_domain = lint.run_lint(root)
    assert by_domain['summary']['rule_ids'] == ['TINV-01', 'TQL-01']

    # 未知 enabled 项必须 ERROR，不得静默跳过
    _write(root / tcfg.CONFIG_REL, _config('[inventory, no_such_rule]'))
    unknown_cfg = lint.run_lint(root)
    assert unknown_cfg['ok'] is False
    assert any(i['rule_id'] == 'TRANSACTION-LINT-ENABLED'
               for i in unknown_cfg['issues'])
