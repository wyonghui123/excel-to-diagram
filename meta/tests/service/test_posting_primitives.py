# -*- coding: utf-8 -*-
"""[C4 2026-11-21] posting 正向原语：entry 输出与手写逐笔相等 + 加载期引用校验。"""
import pytest

pytestmark = pytest.mark.unit

from meta.core.declaration_refs import build_snapshot, validate_local
from meta.core.declaration_schema import validate_declaration
from meta.core.posting_primitives import (
    PostingContext,
    PostingPrimitiveError,
    build_entries,
)


def _receipt_ctx(lines, params=None):
    return PostingContext(
        bo='receipt',
        header={'id': 9, 'receipt_no': 'RC0009', 'receipt_date': '2026-11-21'},
        lines=lines,
        params=params or {},
    )


def test_inventory_in_matches_hand_written_entries():
    """原语输出与替换前 receipt_service 手写 entry 逐笔相等。"""
    segment = {'stock_segment_type': 'project', 'project_id': 3,
               'project_task_id': 5, 'sales_order_line_id': 0,
               'owner_party_id': 0}
    lines = [
        {'item_id': 101, 'uom_id': 1, 'qty': 10.0, 'batch_id': 7,
         'source_line_id': 11, 'segment': segment},
        {'item_id': 102, 'uom_id': 1, 'qty': 2.5, 'batch_id': None,
         'source_line_id': 12, 'segment': {}},
        {'item_id': 103, 'uom_id': 1, 'qty': 0.0, 'batch_id': None,
         'source_line_id': 13, 'segment': {}},   # 净收 0 → 不过账
    ]
    params = {
        'transaction_type': 'RCV_TO', 'direction': 'in',
        'transaction_date': '2026-11-21', 'org_id': 1, 'location_id': 2,
        'remark': '收货单 RC0009',
    }
    expected = [
        {
            'transaction_type': 'RCV_TO', 'direction': 'in',
            'transaction_date': '2026-11-21', 'org_id': 1, 'location_id': 2,
            'item_id': 101, 'uom_id': 1, 'qty': 10.0, 'batch_id': 7,
            'stock_status': 'unrestricted', 'source_line_id': 11,
            'remark': '收货单 RC0009',
            **segment,
        },
        {
            'transaction_type': 'RCV_TO', 'direction': 'in',
            'transaction_date': '2026-11-21', 'org_id': 1, 'location_id': 2,
            'item_id': 102, 'uom_id': 1, 'qty': 2.5, 'batch_id': None,
            'stock_status': 'unrestricted', 'source_line_id': 12,
            'remark': '收货单 RC0009',
        },
    ]
    assert build_entries({'primitives': [{'name': 'inventory_in'}]},
                         _receipt_ctx(lines, params)) == expected


def test_inventory_in_field_mapping_args():
    """声明可把 entry 字段映射到行上的其它字段名（qty: net 等）。"""
    ctx = _receipt_ctx(
        [{'item_id': 1, 'uom_id': 1, 'net': 4, 'line_id': 88}],
        {'transaction_type': 'RCV_TO', 'direction': 'in'})
    entries = build_entries(
        {'primitives': [{'name': 'inventory_in',
                         'args': {'qty': 'net', 'item': 'item_id'}}]}, ctx)
    assert entries[0]['qty'] == 4.0
    assert entries[0]['item_id'] == 1


def test_ap_accrual_maps_amount_and_partner():
    ctx = _receipt_ctx(
        [{'item_id': 101, 'uom_id': 1, 'qty': 3, 'amount': 300.0,
          'supplier_id': 66, 'source_line_id': 11},
         {'item_id': 102, 'amount': 0}],   # 非正金额 → 跳过
        {'transaction_date': '2026-11-21'})
    entries = build_entries(
        {'primitives': [{'name': 'ap_accrual',
                         'args': {'amount': 'amount', 'partner': 'supplier_id'}}]},
        ctx)
    assert len(entries) == 1
    entry = entries[0]
    assert entry['transaction_type'] == 'AP_ACCRUAL'
    assert entry['partner_id'] == 66
    assert entry['amount'] == 300.0
    assert entry['qty'] == 3.0
    assert entry['accrual_date'] == '2026-11-21'


def test_ap_accrual_debit_takes_abs_and_skips_zero():
    """GR/IR 借方原语：取绝对值（红冲负额也表示借方），0 跳过。"""
    ctx = _receipt_ctx(
        [{'item_id': 101, 'uom_id': 1, 'qty': 3, 'amount': 300.0,
          'supplier_id': 66, 'source_line_id': 11},
         {'item_id': 102, 'uom_id': 1, 'qty': -2, 'amount': -20.0,
          'supplier_id': 66, 'source_line_id': 12},
         {'item_id': 103, 'amount': 0}],
        {'transaction_date': '2026-11-30', 'currency': 'CNY'})
    entries = build_entries({'primitives': [{'name': 'ap_accrual_debit'}]}, ctx)

    assert len(entries) == 2
    assert all(entry['direction'] == 'debit' for entry in entries)
    assert all(entry['transaction_type'] == 'AP_ACCRUAL' for entry in entries)
    assert [entry['amount'] for entry in entries] == [300.0, 20.0]
    assert entries[1]['partner_id'] == 66
    assert entries[0]['accrual_date'] == '2026-11-30'


def test_build_entries_preserves_declared_order():
    """声明顺序 = 调用顺序 = entry 顺序（库存在前、应付在后）。"""
    ctx = _receipt_ctx(
        [{'item_id': 1, 'uom_id': 1, 'qty': 1, 'amount': 10,
          'supplier_id': 66, 'source_line_id': 11}],
        {'transaction_type': 'RCV_TO', 'direction': 'in'})
    entries = build_entries(
        {'primitives': [{'name': 'inventory_in'}, {'name': 'ap_accrual'}]}, ctx)
    assert [entry['transaction_type'] for entry in entries] == [
        'RCV_TO', 'AP_ACCRUAL']


def test_build_entries_unknown_primitive_raises():
    with pytest.raises(PostingPrimitiveError) as exc:
        build_entries({'primitives': [{'name': 'no_such_primitive'}]},
                      _receipt_ctx([]))
    assert exc.value.code == 'POSTING_PRIMITIVE_UNKNOWN'


def test_build_entries_without_declaration_is_empty():
    assert build_entries(None, _receipt_ctx([])) == []
    assert build_entries({'event_key': 'receipt:{id}:post'}, _receipt_ctx([])) == []


def test_validate_local_flags_unknown_posting_primitive():
    """加载期：doc_effect.posting.primitives[*].name 悬空 → ERROR。"""
    data = {
        'id': 'demo',
        'doc_effect': {
            'posting': {'primitives': [{'name': 'no_such_primitive'}]},
        },
    }
    issues = validate_local(data, source='demo.yaml', snapshot=build_snapshot())
    paths = [issue.path for issue in issues]
    assert 'doc_effect.posting.primitives[0].name' in paths
    assert all(issue.level == 'ERROR' for issue in issues)


def test_validate_local_accepts_registered_posting_primitive():
    data = {
        'id': 'demo',
        'doc_effect': {
            'posting': {'primitives': [{'name': 'inventory_in'}]},
        },
    }
    assert validate_local(data, source='demo.yaml',
                          snapshot=build_snapshot()) == []


def test_validate_declaration_posting_keys():
    """posting 段白名单：primitives 放行，条目内未知键报 ERROR。"""
    ok = {
        'id': 'demo',
        'doc_effect': {'posting': {
            'event_key': 'demo:{id}:post',
            'primitives': [{'name': 'inventory_in',
                            'args': {'qty': 'net'}}],
        }},
    }
    assert [issue for issue in validate_declaration(ok, source='demo.yaml')
            if issue.key == 'primitives'] == []

    bad = {
        'id': 'demo',
        'doc_effect': {'posting': {
            'primitives': [{'name': 'inventory_in', 'qty': 'net'}],
        }},
    }
    issues = validate_declaration(bad, source='demo.yaml')
    assert any(issue.key == 'qty'
               and issue.path == 'doc_effect.posting.primitives[0].qty'
               for issue in issues)
