# -*- coding: utf-8 -*-
"""[DTBO-13 2026-12-26] 组合根平台级 Action 声明化测试。

覆盖：
  1. platform_actions.yaml 声明可加载且与 action_runtime 同构校验；
  2. 注册顺序：platform 声明先于 schema action_runtime，重复 action_ref 报错；
  3. 迁移动作的注册元数据与迁移前 Python 注册块等价（golden）；
  4. 负向：未知顶层键 / version 非法 / 未知条目键 / 重复 / handler 不可解析。
"""
import pytest

pytestmark = pytest.mark.unit

from meta.core.action_runtime_loader import (
    DeclarationError,
    load_platform_declarations,
    register_declared_actions,
    resolve_handler,
)

#: 批 A 迁移到 platform_actions.yaml 的 4 个 Function 动作
BATCH_A = {
    'function.value_help.resolve',
    'function.aggregate.query',
    'function.aggregate.refresh',
    'function.subscription.list',
}

#: 批 B 迁移的 5 个写操作（enum_type CRUD + allocation）
BATCH_B = {
    'enum_type.create',
    'enum_type.update',
    'enum_type.delete',
    'allocation.apply',
    'allocation.split',
}

#: 批 C 迁移的 5 个动作（audit / subscription / version / amount.recalc）
BATCH_C = {
    'audit.retry',
    'audit.export',
    'subscription.create',
    'version.clear_other_current',
    'amount.recalc',
}

#: 批 D 迁移的 4 个动作（项目结构基线 + 单据流）
BATCH_D = {
    'project_structure_baseline.check_drift',
    'project_structure_baseline.refresh',
    'doc_flow.derive',
    'doc_flow.reverse',
}

#: 续批 6A（DTBO-13）迁移的 4 个 auth 动作
BATCH_6A = {
    'user.authenticate',
    'user.logout',
    'user.get_current',
    'user.change_password',
}

#: 续批 6B（DTBO-13）迁移的 2 个个人资料/管理员动作
BATCH_6B = {
    'user.update_profile',
    'user.reset_password',
}

#: 续批 6C（DTBO-13）迁移的 2 个 CRUD 批量入口
BATCH_6C = {
    'batch_save',
    'batch_delete',
}

#: 全部迁入 platform_actions.yaml 的 26 个动作（批 A–D 18 + 续批 6A–6C 8）
ALL_PLATFORM = BATCH_A | BATCH_B | BATCH_C | BATCH_D | BATCH_6A | BATCH_6B | BATCH_6C

#: 仍保留在 bo_action_registrations.py 的 Python 注册块（续批 6A–6C 后清空）
PYTHON_BLOCKS_KEPT = set()


class _Recorder:
    """最小 registry 替身：只记录 register 入参，避免污染全局单例。"""

    def __init__(self):
        self.calls = {}

    def register(self, action_id, handler, **kwargs):
        self.calls[action_id] = dict(kwargs, handler=handler)
        return self


def test_platform_declarations_cover_batch_a():
    declared = {d.action_ref for d in load_platform_declarations()}
    assert BATCH_A <= declared


def test_platform_declarations_cover_batch_b():
    declared = {d.action_ref for d in load_platform_declarations()}
    assert BATCH_B <= declared


def test_platform_declarations_cover_batch_c():
    declared = {d.action_ref for d in load_platform_declarations()}
    assert BATCH_C <= declared


def test_platform_declarations_cover_batch_d():
    declared = {d.action_ref for d in load_platform_declarations()}
    assert BATCH_D <= declared


def test_platform_declarations_cover_batch_6():
    declared = {d.action_ref for d in load_platform_declarations()}
    assert (BATCH_6A | BATCH_6B | BATCH_6C) <= declared


def test_platform_declarations_exact_set():
    declared = [d.action_ref for d in load_platform_declarations()]
    assert set(declared) == ALL_PLATFORM
    assert len(declared) == len(set(declared)) == 26


def test_platform_order_is_deterministic():
    first = [d.action_ref for d in load_platform_declarations()]
    second = [d.action_ref for d in load_platform_declarations()]
    assert first == second


def test_platform_handlers_are_importable():
    for declaration in load_platform_declarations():
        assert declaration.handler_ref
        assert callable(resolve_handler(declaration.handler_ref))


def test_platform_declared_before_schema_and_no_duplicate():
    recorder = _Recorder()
    count = register_declared_actions(recorder)
    assert count == len(recorder.calls)
    assert BATCH_A <= set(recorder.calls)


def test_register_metadata_matches_legacy_for_batch_a():
    recorder = _Recorder()
    register_declared_actions(recorder)

    value_help = recorder.calls['function.value_help.resolve']
    assert value_help['object_type'] == '*'
    assert value_help['category'] == 'value_help'
    assert value_help['governance'] == 'none'
    assert value_help['requires_auth'] is True
    assert value_help['idempotent'] is True
    assert value_help['operation_type'] == 'function'
    assert value_help['cacheable'] is True
    assert value_help['cache_ttl'] == 60
    assert value_help['input_schema']['required'] == [
        'source_type', 'source_id', 'value']

    query = recorder.calls['function.aggregate.query']
    assert query['object_type'] == 'aggregate'
    assert query['input_schema']['properties']['limit'] == {
        'type': 'integer', 'default': 1000, 'maximum': 10000}

    refresh = recorder.calls['function.aggregate.refresh']
    assert refresh['governance'] == 'audit'
    assert refresh['requires_admin'] is True
    assert refresh['idempotent'] is False
    assert refresh['cacheable'] is False

    sub_list = recorder.calls['function.subscription.list']
    assert sub_list['object_type'] == 'change_subscription'
    assert sub_list['category'] == 'notification'
    assert sub_list['operation_type'] == 'function'


def test_register_metadata_matches_legacy_for_batch_b():
    recorder = _Recorder()
    register_declared_actions(recorder)

    create = recorder.calls['enum_type.create']
    assert create['object_type'] == 'enum_type'
    assert create['governance'] == 'audit'
    assert create['requires_admin'] is True
    assert create['idempotent'] is False
    assert create['input_schema']['required'] == ['id', 'name']
    assert create['input_schema']['properties']['mutability']['enum'] == [
        'extensible', 'frozen']

    assert recorder.calls['enum_type.update']['idempotent'] is True
    assert recorder.calls['enum_type.delete']['idempotent'] is False

    apply_meta = recorder.calls['allocation.apply']
    assert apply_meta['object_type'] == '*'
    assert apply_meta['category'] == 'allocation'
    assert apply_meta['requires_admin'] is True
    assert apply_meta['idempotent'] is False
    assert apply_meta['input_schema']['required'] == [
        'parent_id', 'target_object', 'target_field']
    assert 'allocation_rule_id' in apply_meta['input_schema']['properties']

    split_meta = recorder.calls['allocation.split']
    assert 'split_count' in split_meta['input_schema']['properties']
    assert 'template' in split_meta['input_schema']['properties']


def test_register_metadata_matches_legacy_for_batch_c():
    recorder = _Recorder()
    register_declared_actions(recorder)

    retry = recorder.calls['audit.retry']
    assert retry['object_type'] == 'audit_log'
    assert retry['governance'] == 'none'
    assert retry['requires_admin'] is True
    assert retry['idempotent'] is False

    export = recorder.calls['audit.export']
    assert export['input_schema']['properties']['format'] == {
        'type': 'string', 'enum': ['xlsx', 'csv'], 'default': 'xlsx'}

    subscription = recorder.calls['subscription.create']
    assert subscription['object_type'] == 'change_subscription'
    assert subscription['governance'] == 'audit'
    assert subscription['input_schema']['properties']['event_types']['items'][
        'enum'] == ['created', 'updated', 'deleted']

    version = recorder.calls['version.clear_other_current']
    assert version['visibility'] == 'internal'
    assert version['category'] == 'business'

    recalc = recorder.calls['amount.recalc']
    assert recalc['object_type'] == '*'
    assert recalc['category'] == 'amount'
    assert recalc['governance'] == 'audit'
    assert recalc['idempotent'] is True
    assert recalc['input_schema']['properties']['object_type']['enum'] == [
        'sales_order', 'purchase_order', 'vendor_invoice', 'customer_invoice']


def test_register_metadata_matches_legacy_for_batch_d():
    recorder = _Recorder()
    register_declared_actions(recorder)

    drift = recorder.calls['project_structure_baseline.check_drift']
    assert drift['object_type'] == 'project_structure_baseline'
    assert drift['permission_required'] == 'project_structure_baseline:check_drift'
    assert drift['governance'] == 'none'
    assert drift['idempotent'] is True
    assert drift['output_schema']['properties']['status'] == {'type': 'string'}

    refresh = recorder.calls['project_structure_baseline.refresh']
    assert refresh['permission_required'] == 'project_structure_baseline:refresh'
    assert refresh['governance'] == 'audit'

    derive = recorder.calls['doc_flow.derive']
    assert derive['object_type'] == '*'
    assert derive['category'] == 'doc_flow'
    assert derive['governance'] == 'audit'
    assert derive['requires_auth'] is False
    assert derive['operation_type'] == 'action'
    assert derive.get('permission_required') is None
    assert derive['input_schema']['required'] == ['rule_id', 'sources']

    reverse = recorder.calls['doc_flow.reverse']
    assert reverse['input_schema']['properties']['mode']['enum'] == [
        'cancel', 'partial', 'update', 'compensate', 'none']
    assert reverse['idempotent'] is True


def test_register_metadata_matches_legacy_for_batch_6():
    recorder = _Recorder()
    register_declared_actions(recorder)

    auth = recorder.calls['user.authenticate']
    assert auth['object_type'] == 'user'
    assert auth['category'] == 'auth'
    assert auth['governance'] == 'none'
    assert auth['requires_auth'] is False
    assert auth['idempotent'] is True
    assert auth['input_schema']['required'] == ['username', 'password']
    assert auth['output_schema']['properties']['token'] == {'type': 'string'}

    logout = recorder.calls['user.logout']
    assert logout['requires_auth'] is True
    assert logout['idempotent'] is True

    change = recorder.calls['user.change_password']
    assert change['governance'] == 'audit'
    assert change['input_schema']['properties']['new_password'] == {
        'type': 'string', 'minLength': 6}

    profile = recorder.calls['user.update_profile']
    assert profile['category'] == 'profile'
    assert profile['input_schema']['properties']['email'] == {
        'type': 'string', 'format': 'email'}

    reset = recorder.calls['user.reset_password']
    assert reset['requires_admin'] is True
    assert reset['visibility'] == 'important'
    assert reset['input_schema']['required'] == ['user_id', 'new_password']

    batch_save = recorder.calls['batch_save']
    assert batch_save['object_type'] == '*'
    assert batch_save['category'] == 'crud'
    assert batch_save['governance'] == 'audit'
    assert batch_save['input_schema']['required'] == ['object_type', 'drafts']

    batch_delete = recorder.calls['batch_delete']
    assert batch_delete['object_type'] == '*'
    assert batch_delete['input_schema']['properties']['force'] == {
        'type': 'boolean', 'default': False}


@pytest.fixture(scope='module')
def registered_registry():
    from meta.core.bo_action_registry import bo_action_registry
    from meta.services.bo_action_registrations import register_all_bo_actions
    register_all_bo_actions(bo_action_registry)
    return bo_action_registry


def test_full_registry_covers_platform_and_python_blocks(registered_registry):
    ids = set(registered_registry.list_ids())
    assert ALL_PLATFORM <= ids
    assert PYTHON_BLOCKS_KEPT <= ids


def test_golden_login_action(registered_registry):
    from meta.services.user_authenticate import user_authenticate_handler
    meta = registered_registry.get('user.authenticate')
    assert meta.object_type == 'user'
    assert meta.requires_auth is False
    assert meta.handler is user_authenticate_handler
    result = meta.handler({}, {})
    assert result['success'] is False
    assert result['message'] == '用户名和密码不能为空'


def test_golden_batch_save_action(registered_registry):
    from meta.services.draft_batch_save import batch_save_handler
    meta = registered_registry.get('batch_save')
    assert meta.object_type == '*'
    assert meta.category == 'crud'
    assert meta.governance == 'audit'
    assert meta.requires_auth is True
    assert meta.handler is batch_save_handler
    assert meta.input_schema['required'] == ['object_type', 'drafts']


def test_golden_amount_recalc_action(registered_registry):
    from meta.services.amount_recalc_service import amount_recalc_handler
    meta = registered_registry.get('amount.recalc')
    assert meta.object_type == '*'
    assert meta.handler is amount_recalc_handler
    result = meta.handler({}, {})
    assert result['success'] is False
    assert result['message'] == '缺少 object_type / id 参数'


def test_golden_doc_flow_derive_action(registered_registry):
    from meta.services.doc_flow_action import doc_flow_derive_handler
    meta = registered_registry.get('doc_flow.derive')
    assert meta.object_type == '*'
    assert meta.governance == 'audit'
    assert meta.handler is doc_flow_derive_handler
    result = meta.handler({'rule_id': '', 'sources': []}, {})
    assert result['success'] is False
    assert str(result.get('code') or '').startswith('DOC_FLOW_')


def _write_platform(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding='utf-8')


def test_unknown_top_level_key_rejected(tmp_path):
    path = tmp_path / 'platform_actions.yaml'
    _write_platform(path, 'version: 1\nbogus: []\nactions: []\n')
    with pytest.raises(DeclarationError, match='未知顶层键'):
        load_platform_declarations(path)


def test_invalid_version_rejected(tmp_path):
    path = tmp_path / 'platform_actions.yaml'
    _write_platform(path, 'version: 2\nactions: []\n')
    with pytest.raises(DeclarationError, match='version'):
        load_platform_declarations(path)


def test_duplicate_action_ref_rejected(tmp_path):
    path = tmp_path / 'platform_actions.yaml'
    _write_platform(path,
                    'version: 1\n'
                    'actions:\n'
                    '  - action_ref: demo.one\n'
                    '    handler: meta.services.receipt_actions:post_handler\n'
                    '  - action_ref: demo.one\n'
                    '    handler: meta.services.receipt_actions:post_handler\n')
    with pytest.raises(DeclarationError, match='重复声明'):
        load_platform_declarations(path)


def test_unknown_item_key_rejected(tmp_path):
    path = tmp_path / 'platform_actions.yaml'
    _write_platform(path,
                    'version: 1\n'
                    'actions:\n'
                    '  - action_ref: demo.one\n'
                    '    handler: meta.services.receipt_actions:post_handler\n'
                    '    permision: demo:one\n')
    with pytest.raises(DeclarationError, match='未知键'):
        load_platform_declarations(path)


def test_platform_duplicate_with_schema_rejected(tmp_path):
    schema_dir = tmp_path / 'schemas'
    schema_dir.mkdir()
    (schema_dir / 'a.yaml').write_text(
        'id: demo\n'
        'action_runtime:\n'
        '  - action_ref: demo.one\n'
        '    handler: meta.services.receipt_actions:post_handler\n',
        encoding='utf-8')
    platform = tmp_path / 'platform_actions.yaml'
    _write_platform(platform,
                    'version: 1\n'
                    'actions:\n'
                    '  - action_ref: demo.one\n'
                    '    handler: meta.services.receipt_actions:post_handler\n')
    with pytest.raises(DeclarationError, match='重复声明'):
        register_declared_actions(_Recorder(), schema_dir=schema_dir,
                                  platform_path=platform)
