# -*- coding: utf-8 -*-
"""零售 R3 促销服务：状态机（approved → active / revoked）+ 求值上下文。

依据: docs/specs/spec-retail-module-scope-2026-12-13.md §12.7.7（B）
"""

import json
import sqlite3

import pytest

pytestmark = pytest.mark.unit

from meta.migrations import v566__retail_pricing_promotion as v566  # noqa: E402
from meta.services.promotion_service import PromotionService  # noqa: E402
from meta.services.retail_common import RetailError  # noqa: E402
from meta.tests.shared.mocks import MemDataSource  # noqa: E402

AT = '2026-12-14 20:00'
VALID_FROM = '2026-12-14 00:00'
VALID_TO = '2026-12-15 00:00'


@pytest.fixture
def ds():
    conn = sqlite3.connect(':memory:', isolation_level=None)
    for ddl in v566.TABLE_SQLS:
        conn.execute(ddl)
    data_source = MemDataSource(conn)
    try:
        yield data_source
    finally:
        conn.close()


def _promotion(ds, status='approved', code='P1', valid_from=VALID_FROM,
               valid_to=VALID_TO):
    return ds.insert('promotions', {
        'code': code, 'name': code, 'channel': 'all', 'status': status,
        'valid_from': valid_from, 'valid_to': valid_to, 'tenant_id': 1,
    })


def _rule(ds, promotion_id, percent=0.2, priority=100, version=1):
    return ds.insert('promotion_rules', {
        'promotion_id': promotion_id, 'type': 'percent_off',
        'concurrency_mode': 'exclusive', 'priority': priority,
        'benefit': json.dumps({'percent': percent}), 'version': version,
        'tenant_id': 1,
    })


def _scope(ds, promotion_id, scope_type='store', scope_ref='7', **derived):
    row = {'promotion_id': promotion_id, 'scope_type': scope_type,
           'scope_ref': scope_ref, 'tenant_id': 1}
    row.update(derived)
    return ds.insert('promotion_scopes', row)


def test_publish_rejects_draft_without_approval(ds):
    promotion_id = _promotion(ds, status='draft')
    _scope(ds, promotion_id)
    with pytest.raises(RetailError) as error:
        PromotionService(ds).publish(promotion_id)
    assert error.value.code == 'PROMOTION_NOT_APPROVED'


def test_publish_requires_scope(ds):
    promotion_id = _promotion(ds)
    with pytest.raises(RetailError) as error:
        PromotionService(ds).publish(promotion_id)
    assert error.value.code == 'PROMOTION_SCOPE_REQUIRED'


def test_publish_rejects_invalid_window(ds):
    promotion_id = _promotion(ds, valid_from=VALID_TO, valid_to=VALID_FROM)
    _scope(ds, promotion_id)
    with pytest.raises(RetailError) as error:
        PromotionService(ds).publish(promotion_id)
    assert error.value.code == 'PROMOTION_WINDOW_INVALID'


def test_publish_transitions_to_active(ds):
    promotion_id = _promotion(ds)
    _rule(ds, promotion_id)
    _scope(ds, promotion_id, item_id=9, scope_ref='9', scope_type='item')
    result = PromotionService(ds).publish(promotion_id, actor='qa')
    assert result['status'] == 'active'
    assert ds.find_by_id('promotions', promotion_id)['updated_by'] == 'qa'


def test_publish_is_idempotent_when_already_active(ds):
    promotion_id = _promotion(ds, status='active')
    _scope(ds, promotion_id)
    assert PromotionService(ds).publish(promotion_id)['status'] == 'active'


def test_publish_rejects_priority_conflict(ds):
    active_id = _promotion(ds, status='active', code='A1')
    _rule(ds, active_id, priority=50)
    _scope(ds, active_id, item_id=9, scope_ref='9', scope_type='item')

    promotion_id = _promotion(ds, code='A2')
    _rule(ds, promotion_id, priority=50)
    _scope(ds, promotion_id, item_id=9, scope_ref='9', scope_type='item')

    with pytest.raises(RetailError) as error:
        PromotionService(ds).publish(promotion_id)
    assert error.value.code == 'PROMOTION_PRIORITY_CONFLICT'


def test_publish_allows_same_priority_on_disjoint_scope(ds):
    active_id = _promotion(ds, status='active', code='A1')
    _rule(ds, active_id, priority=50)
    _scope(ds, active_id, item_id=9, scope_ref='9', scope_type='item')

    promotion_id = _promotion(ds, code='A2')
    _rule(ds, promotion_id, priority=50)
    _scope(ds, promotion_id, item_id=10, scope_ref='10', scope_type='item')
    assert PromotionService(ds).publish(promotion_id)['status'] == 'active'


def test_revoke_requires_reason_and_is_idempotent(ds):
    promotion_id = _promotion(ds, status='active')
    service = PromotionService(ds)
    with pytest.raises(RetailError) as error:
        service.revoke(promotion_id)
    assert error.value.code == 'PROMOTION_REVOKE_REASON_REQUIRED'

    assert service.revoke(promotion_id, {'reason': '口径错误'})['status'] == 'revoked'
    assert service.revoke(promotion_id, {'reason': '重复撤销'})['status'] == 'revoked'


def test_revoke_rejects_expired_promotion(ds):
    promotion_id = _promotion(ds, status='expired')
    with pytest.raises(RetailError) as error:
        PromotionService(ds).revoke(promotion_id, {'reason': '晚了'})
    assert error.value.code == 'PROMOTION_STATE_INVALID'


def test_evaluate_line_uses_context_and_returns_snapshot(ds):
    promotion_id = _promotion(ds, status='active')
    rule_id = _rule(ds, promotion_id, percent=0.25)
    _scope(ds, promotion_id, item_id=9, scope_ref='9', scope_type='item')
    _scope(ds, promotion_id, scope_type='store', scope_ref='7', store_id=7)

    quote = PromotionService(ds).evaluate_line(
        base_price=10.0, qty=2, at=AT, store_id=7, item_id=9)
    assert quote['price_source'] == 'promotion'
    assert quote['unit_price'] == 7.5
    assert quote['discount_amount'] == 5.0
    assert quote['promotion_hits'][0]['promotion_id'] == promotion_id
    assert quote['promotion_hits'][0]['rule_id'] == rule_id

    other_store = PromotionService(ds).evaluate_line(
        base_price=10.0, qty=2, at=AT, store_id=8, item_id=9)
    assert other_store['price_source'] == 'base'

    expired = PromotionService(ds).evaluate_line(
        base_price=10.0, qty=2, at='2026-12-16 10:00', store_id=7, item_id=9)
    assert expired['price_source'] == 'base'


def test_load_context_excludes_not_yet_effective(ds):
    promotion_id = _promotion(ds, status='active')
    service = PromotionService(ds)
    assert service.load_context('2026-12-13 23:00') == []
    context = service.load_context(AT)
    assert [row['id'] for row in context] == [promotion_id]
    assert context[0]['rules'] == []
    assert context[0]['scopes'] == []
