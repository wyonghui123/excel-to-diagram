# -*- coding: utf-8 -*-
"""P0-8a T10 收货过账自动建卡的事件接线测试。

覆盖：
  · `receipt.posted` 订阅已注册且幂等；
  · 正向收货 → 调用 `create_from_receipt`；
  · 工单收货（WORK_ORDER）→ no-op，不重复建卡；
  · 红字单（reversal_of_receipt_id 非空）→ 不回撤/新建卡；
  · 建卡异常只告警，不向上抛（不回滚过账）；
  · 承诺处理器在无 work_order_id 时 no-op（全量派发后的兼容守卫）；
  · `ReceiptService._dispatch_receipt_posted` 的 payload 结构。
"""

import pytest

from meta.services import asset_card_handlers
from meta.services.asset_lifecycle_service import (
    AssetLifecycleError,
    AssetLifecycleService,
)
from meta.services.commitment_handlers import HANDLERS
from meta.services.receipt_service import ReceiptService


class _DummyDataSource:
    """最小数据源桩：仅保证 handler 构造不失败。"""


@pytest.fixture
def created(monkeypatch):
    calls = []

    def fake_create_from_receipt(self, receipt_id, *, asset_class=None,
                                 actor=None):
        calls.append({'receipt_id': receipt_id, 'asset_class': asset_class,
                      'actor': actor})
        return {'created': 1, 'existing': 0, 'equipment_ids': [1],
                'skipped': False, 'reason': None}

    monkeypatch.setattr(AssetLifecycleService, 'create_from_receipt',
                        fake_create_from_receipt)
    return calls


def test_handler_is_registered_once():
    handlers = HANDLERS.get('receipt.posted') or []
    assert handlers.count(asset_card_handlers._handle_receipt_posted) == 1


def test_forward_receipt_creates_cards(created):
    asset_card_handlers._handle_receipt_posted({
        'data_source': _DummyDataSource(),
        'receipt_id': 42,
        'source_doc_type': 'PURCHASE_ORDER',
        'reversal_of_receipt_id': None,
    })
    assert created == [{'receipt_id': 42, 'asset_class': None, 'actor': None}]


def test_work_order_receipt_is_noop(created):
    asset_card_handlers._handle_receipt_posted({
        'data_source': _DummyDataSource(),
        'receipt_id': 43,
        'source_doc_type': 'WORK_ORDER',
        'work_order_id': 7,
    })
    assert created == []


def test_reversal_receipt_does_not_touch_cards(created):
    asset_card_handlers._handle_receipt_posted({
        'data_source': _DummyDataSource(),
        'receipt_id': 44,
        'source_doc_type': 'PURCHASE_ORDER',
        'reversal_of_receipt_id': 42,
    })
    assert created == []


def test_missing_data_source_is_noop(created):
    asset_card_handlers._handle_receipt_posted({'receipt_id': 45})
    assert created == []


def test_creation_error_is_swallowed(monkeypatch):
    attempts = []

    def boom(self, receipt_id, *, asset_class=None, actor=None):
        attempts.append(receipt_id)
        raise AssetLifecycleError('ASSET_BOOM', '建卡失败')

    monkeypatch.setattr(AssetLifecycleService, 'create_from_receipt', boom)
    # 不抛异常即通过（不回滚收货过账）
    result = asset_card_handlers._handle_receipt_posted({
        'data_source': _DummyDataSource(),
        'receipt_id': 46,
        'source_doc_type': 'PURCHASE_ORDER',
    })
    assert attempts == [46]
    assert result is None


def test_commitment_handler_noops_without_work_order(monkeypatch):
    from meta.services import commitment_handlers

    class _Boom:
        def __init__(self, *args, **kwargs):
            raise AssertionError('无 work_order_id 时不得构造承诺服务')

    monkeypatch.setattr(
        'meta.services.commitment_service.CommitmentService', _Boom)
    result = commitment_handlers._handle_receipt_posted({
        'data_source': _DummyDataSource(), 'receipt_id': 46})
    assert result is None


def test_receipt_post_dispatches_payload(created):
    service = ReceiptService(data_source=_DummyDataSource())
    service._dispatch_receipt_posted(
        {'id': 47, 'source_doc_type': 'PURCHASE_ORDER',
         'source_doc_id': 9, 'reversal_of_receipt_id': None},
        {'id': 47, 'status': 'posted'})
    assert created == [{'receipt_id': 47, 'asset_class': None, 'actor': None}]


def test_receipt_post_dispatch_failure_does_not_raise(monkeypatch):
    attempts = []

    def boom(self, receipt_id, *, asset_class=None, actor=None):
        attempts.append(receipt_id)
        raise RuntimeError('未知异常')

    monkeypatch.setattr(AssetLifecycleService, 'create_from_receipt', boom)
    service = ReceiptService(data_source=_DummyDataSource())
    result = service._dispatch_receipt_posted(
        {'id': 48, 'source_doc_type': 'PURCHASE_ORDER'},
        {'id': 48, 'status': 'posted'})
    assert result is None
    assert attempts == [48]
