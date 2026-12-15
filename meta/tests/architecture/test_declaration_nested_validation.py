# -*- coding: utf-8 -*-
"""B7 嵌套声明校验守卫（semantics/pii 枚举、未知键、numbering/deletion/approval）。"""
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[3]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from meta.core.declaration_consumers import unconsumed_keys  # noqa: E402
from meta.core.declaration_schema import ERROR, validate_declaration  # noqa: E402


def _errors(doc):
    return [issue for issue in validate_declaration(doc) if issue.level == ERROR]


def test_semantics_sensitive_key_is_rejected_with_guidance():
    issues = _errors({
        'id': 'demo',
        'fields': [{
            'id': 'secret_field',
            'semantics': {'meaning': 'x', 'sensitive': True},
        }],
    })
    assert issues
    assert any('semantics.sensitive' in issue.message for issue in issues)
    assert any(issue.suggestion == 'pii' for issue in issues)


def test_pii_enum_and_unknown_key_are_rejected():
    issues = _errors({
        'id': 'demo',
        'fields': [{
            'id': 'mobile',
            'semantics': {'pii': {
                'level': 'L9', 'mask': 'plain', 'revealable': 'yes',
                'bogus_key': 1,
            }},
        }],
    })
    messages = '\n'.join(issue.message for issue in issues)
    assert 'pii.level' in messages
    assert 'pii.mask' in messages
    assert 'pii.revealable' in messages
    assert 'bogus_key' in messages


def test_document_numbering_and_deletion_approval_unknown_keys_rejected():
    issues = _errors({
        'id': 'demo',
        'document': {
            'number_field': 'doc_no',
            'numbering': {'code': 'D', 'unknown_number_key': 1},
        },
        'numbering': {'code': 'D', 'unknown_top_key': 1},
        'deletion_policy': {'mode': 'explode', 'unknown_delete_key': 1,
                            'restrict_on': [{'table': 'x', 'unknown_ref_key': 1}]},
        'approval': {'table': 'demos', 'unknown_approval_key': 1},
    })
    messages = '\n'.join(issue.message for issue in issues)
    assert 'unknown_number_key' in messages
    assert 'unknown_top_key' in messages
    assert 'deletion_policy.mode' in messages
    assert 'unknown_delete_key' in messages
    assert 'unknown_ref_key' in messages
    assert 'unknown_approval_key' in messages


def test_valid_nested_declaration_passes():
    issues = _errors({
        'id': 'demo',
        'document': {
            'number_field': 'doc_no',
            'business_date_field': 'doc_date',
            'state_field': 'status',
            'numbering': {
                'code': 'DEMO_NO',
                'pattern': 'DEMO-{DATE:yyyymm}-{SEQ:4}',
                'date_field': 'created_at',
                'fallback_sequence_code': 'DEMO_NO',
            },
        },
        'deletion_policy': {'mode': 'restrict', 'restrict_on': [],
                            'cascade_delete': []},
        'approval': {'table': 'demos', 'title_field': 'doc_no',
                     'amount_fields': []},
        'fields': [{
            'id': 'mobile',
            'semantics': {
                'pii': {'level': 'L3', 'mask': 'redacted',
                        'reveal_permission': 'demo:sensitive_read'},
            },
        }],
    })
    assert issues == []


def test_known_declaration_keys_all_have_consumers():
    assert unconsumed_keys() == {}
