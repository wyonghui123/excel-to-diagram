# -*- coding: utf-8 -*-
"""EX-01 状态单源：build_state_graph = YAML transitions；可编辑态声明驱动。"""
import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.core.transition_engine import TransitionError, build_state_graph
from meta.services import expense_state
from meta.services import expense_service as svc
from meta.services.document_state_service import (
    DocumentStateError,
    assert_action_allowed,
)
from meta.services.expense_common import ExpenseError
from meta.tests.service.expense._ex_helpers import (
    ACTOR_EMP,
    create_claim,
    make_env,
)

EXPENSE_OBJECTS = (
    'expense_claim', 'expense_request', 'expense_advance', 'expense_budget',
    'expense_policy', 'expense_payment', 'expense_card_transaction',
)


@pytest.fixture()
def env(tmp_path):
    adapter, _ = make_env(tmp_path)
    yield adapter
    adapter.disconnect()


def test_state_graph_matches_yaml_transitions_for_all_expense_objects():
    from meta.core.transition_engine import load_transitions
    declared = load_transitions()
    for object_id in EXPENSE_OBJECTS:
        graph = build_state_graph(object_id, use_cache=False)
        assert graph is not None, object_id
        assert graph.source == 'transitions', object_id
        expected = {(t.action, s, t.to_state)
                    for t in declared.get(object_id) or []
                    for s in t.from_states}
        actual = {(e.action, e.from_state, e.to_state) for e in graph.edges}
        assert actual == expected, object_id
        for state in graph.terminal:
            assert graph.allowed(state) == (), (
                '%s 终态 %s 存在出边' % (object_id, state))


def test_expense_claim_editable_states_declared_and_enforced(env):
    graph = build_state_graph('expense_claim')
    assert graph.editable_states == ('draft', 'returned')
    claim = create_claim(env)
    # draft 可编辑
    updated = svc.update_claim(env, claim['id'], {'title': '新标题'},
                               actor=ACTOR_EMP)
    assert updated['title'] == '新标题'
    # 构造 submitted 状态后禁止编辑（校验来自声明 editable_states）
    env.execute("UPDATE expense_claims SET status = 'submitted' WHERE id = ?",
                (claim['id'],))
    env.commit()
    with pytest.raises(ExpenseError) as exc:
        svc.update_claim(env, claim['id'], {'title': '非法修改'}, actor=ACTOR_EMP)
    assert exc.value.code == 'expense_claim_not_editable'


def test_invalid_transition_uses_platform_error_and_expense_mapping(env):
    claim = create_claim(env)
    # 声明驱动前置校验
    with pytest.raises(DocumentStateError) as exc:
        assert_action_allowed('expense_claim', 'draft', 'close', 'closed')
    assert exc.value.code == 'E_TRANSITION_NOT_ALLOWED'
    # 服务层映射为费控统一错误码
    with pytest.raises(ExpenseError) as svc_exc:
        svc.withdraw_claim(env, claim['id'], reason='非法撤回', actor=ACTOR_EMP)
    assert svc_exc.value.code == 'expense_invalid_status_transition'
    assert svc_exc.value.http_status == 409
    # expense_state 适配层同样走声明驱动
    with pytest.raises(ExpenseError) as st_exc:
        expense_state.assert_action('expense_claim', 'draft', 'close', 'closed')
    assert st_exc.value.code == 'expense_invalid_status_transition'


def test_state_graph_rejects_duplicate_and_terminal_out_edge(tmp_path):
    schemas = tmp_path / 'schemas'
    schemas.mkdir()
    (schemas / 'expense_demo.yaml').write_text(
        'id: expense_demo\n'
        'fields: []\n'
        'states:\n'
        '  - {code: draft, category: initial}\n'
        '  - {code: closed, category: terminal}\n'
        'transitions:\n'
        '  - {action: submit, from: [draft], to: closed}\n'
        '  - {action: submit, from: [draft], to: closed}\n', encoding='utf-8')
    with pytest.raises(TransitionError):
        build_state_graph('expense_demo', schema_dir=schemas, use_cache=False)

    (schemas / 'expense_demo.yaml').write_text(
        'id: expense_demo\n'
        'fields: []\n'
        'states:\n'
        '  - {code: draft, category: initial}\n'
        '  - {code: closed, category: terminal}\n'
        'transitions:\n'
        '  - {action: submit, from: [draft], to: closed}\n'
        '  - {action: reopen, from: [closed], to: draft}\n', encoding='utf-8')
    with pytest.raises(TransitionError):
        build_state_graph('expense_demo', schema_dir=schemas, use_cache=False)


# --- P2 PG 兼容（批 59）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        # SQLite 后端保持基线行为（不预建种子、不切租户上下文）
        yield
        return
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
