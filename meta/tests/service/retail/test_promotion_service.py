# -*- coding: utf-8 -*-
"""零售 R3 促销服务：状态机（approved → active / revoked）+ 求值上下文。

依据: docs/specs/spec-retail-module-scope-2026-12-13.md §12.7.7（B）
"""

import json
import pytest
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))

pytestmark = pytest.mark.unit

from meta.migrations import v566__retail_pricing_promotion as v566  # noqa: E402
from meta.migrations import v684__promotion_rule_binding as v684  # noqa: E402
from meta.services import promotion_service as promotion_module  # noqa: E402
from meta.services.document_approval_gate import (  # noqa: E402
    DocumentApprovalGateError,
)
from meta.services.promotion_service import PromotionService  # noqa: E402
from meta.services.retail_common import RetailError  # noqa: E402
from meta.tests.shared.mocks import MemDataSource  # noqa: E402

AT = '2026-12-14 20:00'
VALID_FROM = '2026-12-14 00:00'
VALID_TO = '2026-12-15 00:00'


@pytest.fixture
def ds():
    conn = _p2_mem_conn()
    for ddl in v566.TABLE_SQLS:
        conn.execute(ddl)
    v684.migrate_conn(conn)
    # 审批策略表（空 = 未配置策略，走平台「免审批」口径）
    conn.execute(
        'CREATE TABLE IF NOT EXISTS approval_policies ('
        'id INTEGER PRIMARY KEY AUTOINCREMENT, scope_bo TEXT, '
        'trigger_action TEXT, status TEXT, code TEXT, name TEXT, '
        'priority INTEGER, effective_from TEXT)')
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
    rule_id = ds.insert('promotion_rules', {
        'type': 'percent_off',
        'concurrency_mode': 'exclusive', 'priority': priority,
        'benefit': json.dumps({'percent': percent}), 'version': version,
        'tenant_id': 1,
    })
    ds.insert('promotion_rule_bindings', {
        'promotion_id': promotion_id, 'promotion_rule_id': rule_id,
        'priority': priority, 'status': 'active', 'tenant_id': 1,
    })
    return rule_id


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


# ------------------------------------------------------------- 审批入口（R3.1）
def test_submit_approval_auto_approves_without_policy(ds):
    """未命中审批策略 = 平台「免审批」：直接 approved，仍不生效。"""
    promotion_id = _promotion(ds, status='draft')
    _scope(ds, promotion_id)
    result = PromotionService(ds).submit_approval(promotion_id, actor='qa')
    assert result['required'] is False
    assert result['promotion']['status'] == 'approved'
    assert ds.find_by_id('promotions', promotion_id)['status'] == 'approved'


def test_submit_approval_creates_task_and_keeps_draft(ds, monkeypatch):
    """命中策略：建审批待办，活动保持 draft（approved 由决策链推进）。"""
    promotion_id = _promotion(ds, status='draft')
    _scope(ds, promotion_id)
    monkeypatch.setattr(
        promotion_module, 'resolve_submit_policy',
        lambda *args, **kwargs: {'required': True, 'policy_code': 'PROMO',
                                 'policy_snapshot': {'steps': []}})
    monkeypatch.setattr(
        promotion_module.ApprovalTaskService, 'create_task',
        lambda self, object_type, record_id, **kwargs: 'task-1')

    result = PromotionService(ds).submit_approval(promotion_id)
    assert result['required'] is True
    assert result['task_id'] == 'task-1'
    assert ds.find_by_id('promotions', promotion_id)['status'] == 'draft'


def test_submit_approval_requires_scope(ds):
    promotion_id = _promotion(ds, status='draft')
    with pytest.raises(RetailError) as error:
        PromotionService(ds).submit_approval(promotion_id)
    assert error.value.code == 'PROMOTION_SCOPE_REQUIRED'


def test_submit_approval_rejects_invalid_window(ds):
    promotion_id = _promotion(ds, status='draft',
                              valid_from=VALID_TO, valid_to=VALID_FROM)
    _scope(ds, promotion_id)
    with pytest.raises(RetailError) as error:
        PromotionService(ds).submit_approval(promotion_id)
    assert error.value.code == 'PROMOTION_WINDOW_INVALID'


def test_submit_approval_is_idempotent_when_approved(ds):
    promotion_id = _promotion(ds, status='approved')
    result = PromotionService(ds).submit_approval(promotion_id)
    assert result['already_approved'] is True
    assert result['promotion']['status'] == 'approved'


def test_submit_approval_rejects_terminal_status(ds):
    promotion_id = _promotion(ds, status='revoked')
    with pytest.raises(RetailError) as error:
        PromotionService(ds).submit_approval(promotion_id)
    assert error.value.code == 'PROMOTION_STATE_INVALID'


def test_submit_approval_wraps_policy_error(ds, monkeypatch):
    promotion_id = _promotion(ds, status='draft')
    _scope(ds, promotion_id)

    def _boom(*args, **kwargs):
        raise DocumentApprovalGateError('审批策略解析失败: boom')

    monkeypatch.setattr(promotion_module, 'resolve_submit_policy', _boom)
    with pytest.raises(RetailError) as error:
        PromotionService(ds).submit_approval(promotion_id)
    assert error.value.code == 'PROMOTION_APPROVAL_RESOLVE_FAILED'


def test_reject_keeps_draft_and_rejects_approved(ds):
    draft_id = _promotion(ds, status='draft', code='D1')
    service = PromotionService(ds)
    assert service.reject(draft_id)['status'] == 'draft'

    approved_id = _promotion(ds, status='approved', code='A9')
    with pytest.raises(RetailError) as error:
        service.reject(approved_id)
    assert error.value.code == 'PROMOTION_STATE_INVALID'


def test_reject_decision_chain_returns_receipt_and_settles_task(ds, monkeypatch):
    """D14-12：真实 create_task + 决策驳回主链；回执 new_status 使任务归位 failed。"""
    from meta.core.bo_action_registry import bo_action_registry
    from meta.core.decision_effect import DecisionEffectProtocol
    from meta.core.task_event_schema import ensure_task_event_tables
    from meta.core.task_idempotency import ensure_idempotency_table
    from meta.core.task_schema import ensure_task_tables
    from meta.core import approval_meta_loader
    from meta.services import retail_actions
    from meta.services import task_stage  # noqa: F401 - 注册 task_stage hook

    ensure_task_tables(ds)
    ensure_task_event_tables(ds)
    ensure_idempotency_table(ds)
    approval_meta_loader.reload()

    promotion_id = _promotion(ds, status='draft')
    _scope(ds, promotion_id)
    monkeypatch.setattr(
        promotion_module, 'resolve_submit_policy',
        lambda *args, **kwargs: {'required': True, 'policy_code': 'PROMO',
                                 'policy_snapshot': {'steps': []}})
    monkeypatch.setattr(retail_actions, '_data_source', lambda: ds)

    submitted = PromotionService(ds).submit_approval(promotion_id, actor='u-sub')
    task_id = submitted['task_id']
    assert task_id, 'create_task 必须真实建出待办（不得 mock）'

    saved = dict(bo_action_registry._actions)
    try:
        bo_action_registry.clear()
        bo_action_registry.register(
            'promotion.reject', retail_actions.reject_promotion_handler,
            description='test reject', object_type='promotion',
            category='business',
            input_schema={'type': 'object', 'properties': {}})
        outcome = DecisionEffectProtocol(bo_action_registry).decide(
            ds, task_id, decision='reject', comment='资料不全',
            actor='u-1001', reviewer_permission=True, submitter_id='u-sub')
    finally:
        bo_action_registry.clear()
        bo_action_registry._actions.update(saved)

    assert outcome['status'] == 'completed'
    assert outcome['task_status'] == 'failed'
    assert outcome['receipt']['new_status'] == 'draft'
    assert ds.query(
        'SELECT status FROM tasks WHERE id = ?', [task_id])[0]['status'] == 'failed'
    assert ds.find_by_id('promotions', promotion_id)['status'] == 'draft'

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
