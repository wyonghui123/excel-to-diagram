# -*- coding: utf-8 -*-
"""消息契约自动保障：E/W/I/S 采纳守卫（spec FR-14 / §16）。

三道闸：
1. 校验接口响应必须给出 `messages[]`，且每项含统一 Message DTO 关键字段；
2. `ValidationDetail` 缺消息号时按 rule 兜底，兜底号必须存在于消息目录；
3. 禁止绕过 `MessageRecorder` 直插 `message_occurrences`。
"""

import os
import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(_PROJECT_ROOT))

from meta.core.message_catalog import (  # noqa: E402
    fallback_code_for_rule,
    get_catalog,
    validate_catalog,
)
from meta.core.validation_messages import ValidationDetail  # noqa: E402

pytestmark = pytest.mark.integration

REQUIRED_MESSAGE_KEYS = {'message_code', 'message_type', 'message_kind', 'source'}

#: 拆分字面量：本文件只扫描源码，不执行 SQL（避免 conftest 的 raw-SQL 扫描误判）
_SQL_NEEDLE = 'INSERT' + ' INTO ' + 'message_occurrences'


@pytest.fixture(scope='module')
def api_client():
    from meta.tests.conftest import get_shared_app

    return get_shared_app()[1]


def test_validate_response_exposes_messages(api_client, admin_headers):
    """闸 1：校验接口必须暴露 messages[]，且每项符合统一 Message DTO。"""
    resp = api_client.post(
        '/api/v2/bo/enum_type/validate',
        json={'data': {}, 'mode': 'create'},
        headers=admin_headers,
    )

    assert resp.status_code == 200
    payload = resp.get_json()['data']
    assert isinstance(payload['messages'], list)
    assert isinstance(payload['errors'], list)
    for message in payload['messages']:
        assert REQUIRED_MESSAGE_KEYS <= set(message), message
        assert message['message_code'], message
        assert message['message_type'] in ('E', 'W', 'I', 'S')


def test_create_error_response_exposes_messages(api_client, admin_headers):
    """闸 1 补充：写入口失败响应同样暴露 messages[]，E 可追溯到消息目录。"""
    resp = api_client.post(
        '/api/v2/bo/enum_type',
        json={},
        headers=admin_headers,
    )

    assert resp.status_code == 400, resp.get_data(as_text=True)
    payload = resp.get_json()
    assert payload['success'] is False
    assert isinstance(payload['messages'], list) and payload['messages']
    for message in payload['messages']:
        assert REQUIRED_MESSAGE_KEYS <= set(message), message
        assert message['message_code']
        assert message['message_type'] in ('E', 'W', 'I', 'S')


def test_validation_message_dto_is_complete():
    """闸 1 补充：ValidationDetail → Message DTO 字段完整、可追溯。"""
    message = ValidationDetail(
        field_id='name', field_name='名称', rule='required', message='名称 为必填项',
    ).to_message()

    assert REQUIRED_MESSAGE_KEYS <= set(message)
    assert message['message_code'] == 'VAL-0001'
    assert message['message_type'] == 'E'
    assert message['text'] == '名称 为必填项'


def test_validation_detail_falls_back_to_catalog_code():
    """闸 2：无显式消息号时按 rule 兜底，且兜底号在目录中存在。"""
    required = ValidationDetail(
        field_id='name', field_name='名称', rule='required', message='名称 为必填项')
    assert required.message_code == 'VAL-0001'
    assert required.to_message()['params']['field_name'] == '名称'

    other = ValidationDetail(field_id='code', rule='unique_scope', message='编码重复')
    assert other.message_code == 'VAL-0002'
    assert other.to_message()['params']['reason'] == '编码重复'

    for rule in ('required', 'conditional_required', 'unique_scope', 'not_a_rule'):
        assert get_catalog().get(fallback_code_for_rule(rule)) is not None


def test_message_catalog_is_valid():
    """目录自检（pre-commit 同一入口）。"""
    assert validate_catalog() == []


def test_no_bypass_of_message_recorder():
    """闸 3：`message_occurrences` 只允许经 MessageRecorder 写入。"""
    offenders = []
    for path in (_PROJECT_ROOT / 'meta').rglob('*.py'):
        rel = path.relative_to(_PROJECT_ROOT).as_posix()
        if '/tests/' in rel or '/migrations/' in rel:
            continue
        text = path.read_text(encoding='utf-8', errors='ignore')
        if _SQL_NEEDLE in text:
            offenders.append(rel)

    assert not offenders, '禁止绕过 MessageRecorder 直插 message_occurrences: %s' % offenders


def test_import_message_codes_render():
    """导入消息号可渲染（文案与 tokens 对齐）。"""
    from meta.core.message_catalog import render_message

    assert render_message('IMP-0101', row=3, reason='编码重复') == '第 3 行导入失败：编码重复'
    assert render_message('IMP-0102', reason='文件损坏') == '导入文件处理失败：文件损坏'


def test_import_errors_are_annotated_and_recorded(monkeypatch):
    """ImportResult.errors 补 IMP-* 消息号，并经 MessageRecorder 落库。"""
    import meta.services.message_recorder as recorder_mod
    from meta.services.import_export_service import ImportExportService

    recorded = {}

    class _SpyRecorder:
        def __init__(self, data_source):
            recorded['data_source'] = data_source

        def record(self, messages, **kwargs):
            recorded['messages'] = list(messages)
            recorded['kwargs'] = kwargs
            return []

    monkeypatch.setattr(recorder_mod, 'MessageRecorder', _SpyRecorder)

    service = ImportExportService(data_source=object())
    errors = [
        {'object_type': 'product', 'row': 3, 'field': '编码', 'message': '编码重复'},
        {'message': 'File not found: a.xlsx'},
    ]
    service._record_import_error_messages(errors, trace_id='tx-1')

    assert errors[0]['message_code'] == 'IMP-0101'
    assert errors[0]['message_type'] == 'E'
    assert errors[1]['message_code'] == 'IMP-0102'

    messages = recorded['messages']
    assert [m['message_code'] for m in messages] == ['IMP-0101', 'IMP-0102']
    assert messages[0]['params'] == {'reason': '编码重复', 'row': 3}
    assert messages[1]['params'] == {'reason': 'File not found: a.xlsx'}
    assert recorded['kwargs']['source'] == 'import'
    assert recorded['kwargs']['transaction_id'] == 'tx-1'


def test_import_message_recording_is_fail_open(monkeypatch):
    """记录失败不得阻断导入返回。"""
    import meta.services.message_recorder as recorder_mod
    from meta.services.import_export_service import ImportExportService

    class _BoomRecorder:
        def __init__(self, data_source):
            pass

        def record(self, messages, **kwargs):
            raise RuntimeError('db locked')

    monkeypatch.setattr(recorder_mod, 'MessageRecorder', _BoomRecorder)

    service = ImportExportService(data_source=object())
    errors = [{'message': 'File not found: a.xlsx'}]
    service._record_import_error_messages(errors)  # 不应抛异常
    assert errors[0]['message_code'] == 'IMP-0102'


# --- P2 PG 兼容（批 51）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(platform_migrated_seed, tmp_path_factory):
    from meta.tests import test_db_support as _p2_tds
    # 会话级持久绑定：跨用例存活（用例级 cleanup_all 不回收），session 结束释放
    _p2_tds.bind_session_env(platform_migrated_seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
