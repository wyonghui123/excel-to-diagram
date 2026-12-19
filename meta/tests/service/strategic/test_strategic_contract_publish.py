# -*- coding: utf-8 -*-
"""[v442 2026-12-03] 战略合同发布服务契约测试（S-01 / S-02 / S-03）。

覆盖 AC:
  · 审批 / 签署 / 强制条款 / 金额日期四类门禁逐项拒绝；
  · 成功路径：旧版 superseded → 版本 publish → 写快照 → current_version_id；
  · 已有快照不重写（S-03）；并发唯一索引冲突转 SC_VERSION_CONFLICT。

说明:
  · data_source / framework 均为轻量替身，不落真实库；
  · 状态迁移用 monkeypatch 替换 apply_state，仅验证调用顺序与参数。
"""

import json
import types

import pytest

from meta.core.contract_errors import ContractError, ContractErrorCode
from meta.services.strategic_contract_publish import (
    ContractPublishService,
    publish_handler,
)


class FakeDS:
    """按 SQL 特征返回预设数据的替身。"""

    def __init__(self, *, contract=None, versions=None, snapshots=None,
                 template_clauses=None, contract_type=None, tasks=None,
                 signatures=None):
        self.contract = contract
        self.versions = list(versions or [])
        self.snapshots = list(snapshots or [])
        self.template_clauses = list(template_clauses or [])
        self.contract_type = contract_type or {}
        self.tasks = list(tasks or [])
        self.signatures = list(signatures or [])
        self.updates = []
        self.queries = []

    def query(self, sql, params=None):
        self.queries.append((sql, params))
        text = ' '.join(sql.lower().split())
        params = list(params or [])
        if 'from contracts where id' in text:
            row = self.contract
            return [row] if row and row.get('id') == params[0] else []
        if 'from contract_versions where id' in text:
            return [v for v in self.versions
                    if v['id'] == params[0] and v['contract_id'] == params[1]]
        if 'from contract_versions' in text and "status = 'pending'" in text:
            rows = [v for v in self.versions
                    if v['contract_id'] == params[0]
                    and v['status'] == 'pending']
            return rows[:1]
        if 'from contract_versions' in text and "status = 'published'" in text:
            return [v for v in self.versions
                    if v['contract_id'] == params[0]
                    and v['status'] == 'published'
                    and v['id'] != params[1]]
        if 'from contract_clause_snapshots' in text:
            return [s for s in self.snapshots
                    if s['version_id'] == params[0]]
        if 'from contract_template_clauses' in text:
            return list(self.template_clauses)
        if 'from contract_types' in text:
            return [self.contract_type] if self.contract_type else []
        if 'from tasks' in text:
            return list(self.tasks)
        if 'from signature_requests' in text:
            return list(self.signatures)
        raise AssertionError('unexpected query: ' + sql)

    def update(self, table_name, id_value, data):
        self.updates.append((table_name, id_value, dict(data)))
        return True


class FakeTransaction:
    def __init__(self, framework):
        self.framework = framework

    def __enter__(self):
        self.framework.entered += 1
        return self

    def __exit__(self, exc_type, exc, tb):
        self.framework.exited += 1
        self.framework.rolled_back = exc_type is not None
        return False


class FakeFramework:
    def __init__(self):
        self.creates = []
        self.entered = 0
        self.exited = 0
        self.rolled_back = False

    def transaction(self):
        return FakeTransaction(self)

    def execute(self, object_type, action, data):
        assert action == 'crud_create'
        self.creates.append((object_type, dict(data)))
        return types.SimpleNamespace(
            success=True, message='',
            data={'id': 900 + len(self.creates)})


@pytest.fixture
def state_calls(monkeypatch):
    calls = []

    def fake_apply(data_source, object_type, table, action, record_id, **kwargs):
        calls.append({'object_type': object_type, 'table': table,
                      'action': action, 'record_id': record_id,
                      'kwargs': kwargs})
        return {}

    monkeypatch.setattr('meta.core.state_action.apply_state', fake_apply)
    return calls


def make_contract(**overrides):
    data = {
        'id': 1,
        'status': 'pending',
        'contract_type_id': 7,
        'source_template_version_id': 3,
        'is_signature_required': 0,
        'amount': 1000,
        'effective_from': '2026-01-01',
        'effective_to': '2026-12-31',
        'current_version_id': None,
    }
    data.update(overrides)
    return data


def make_version(**overrides):
    data = {
        'id': 11,
        'contract_id': 1,
        'version_no': 1,
        'status': 'pending',
        'main_attachment_id': 5,
        'content_hash': '',
    }
    data.update(overrides)
    return data


def make_clause(**overrides):
    data = {
        'clause_id': 21,
        'clause_code': 'CL-001',
        'clause_version_no': 1,
        'title': '保密',
        'body_text': '双方应对保密信息保密。',
        'is_mandatory': 1,
    }
    data.update(overrides)
    return data


def make_type(required_codes='["CL-001"]'):
    return {'id': 7, 'required_clause_codes': required_codes}


def build(contract=None, version=None, **kwargs):
    contract = contract or make_contract()
    versions = kwargs.pop('versions', None)
    if versions is None:
        versions = [version or make_version()]
    ds = FakeDS(contract=contract, versions=versions,
                contract_type=kwargs.pop('contract_type', make_type()),
                **kwargs)
    framework = FakeFramework()
    return ContractPublishService(ds, framework), ds, framework


def test_publish_success_writes_snapshot_and_current_version(state_calls):
    service, ds, framework = build(
        template_clauses=[make_clause()],
        tasks=[{'status': 'done'}])

    result = service.publish(1)

    assert result['version_id'] == 11
    assert result['snapshot_count'] == 1
    assert len(result['content_hash']) == 64
    assert result['superseded_version_id'] is None

    assert framework.entered == 1 and framework.exited == 1
    assert framework.rolled_back is False
    assert [c[0] for c in framework.creates] == ['contract_clause_snapshot']
    snapshot = framework.creates[0][1]
    assert snapshot['version_id'] == 11
    assert snapshot['clause_code'] == 'CL-001'
    assert snapshot['deviation_level'] == 'none'
    assert len(snapshot['text_hash']) == 64

    assert ds.updates == [('contracts', 1, {'current_version_id': 11})]
    assert state_calls[0]['action'] == 'publish'
    assert state_calls[0]['object_type'] == 'contract_version'
    assert state_calls[1]['action'] == 'publish'
    assert state_calls[1]['object_type'] == 'contract'


def test_publish_writes_rule_snapshot_to_version(state_calls):
    service, _ds, _framework = build(
        template_clauses=[make_clause()],
        tasks=[{'status': 'done'}])

    service.publish(1)

    version_publish = [
        call for call in state_calls
        if call['object_type'] == 'contract_version'
        and call['action'] == 'publish'][0]
    raw = version_publish['kwargs']['extra_fields']['rule_snapshot']
    snapshot = json.loads(raw)

    assert snapshot['snapshot_version'] == 1
    assert snapshot['no_hit_policy'] == 'allow'
    assert isinstance(snapshot['rules'], list)
    assert snapshot['required_clause_codes'] == ['CL-001']


def test_publish_supersedes_old_version_before_publishing(state_calls):
    old = make_version(id=10, version_no=0, status='published')
    service, _ds, _framework = build(
        versions=[old, make_version()],
        template_clauses=[make_clause()],
        tasks=[{'status': 'done'}])

    result = service.publish(1)

    assert result['superseded_version_id'] == 10
    assert state_calls[0]['action'] == 'supersede'
    assert state_calls[0]['record_id'] == 10
    assert state_calls[1]['action'] == 'publish'
    assert state_calls[1]['record_id'] == 11


def test_publish_gate_approval_rejects_pending_task(state_calls):
    service, _ds, framework = build(
        template_clauses=[make_clause()],
        tasks=[{'status': 'waiting_approval'}])

    with pytest.raises(ContractError) as excinfo:
        service.publish(1)

    assert excinfo.value.code == ContractErrorCode.PUBLISH_GATE_APPROVAL
    assert framework.entered == 0
    assert state_calls == []


def test_publish_gate_signature_requires_completed(state_calls):
    service, _ds, _framework = build(
        contract=make_contract(is_signature_required=1),
        template_clauses=[make_clause()],
        tasks=[{'status': 'done'}],
        signatures=[{'status': 'in_progress'}])

    with pytest.raises(ContractError) as excinfo:
        service.publish(1)

    assert excinfo.value.code == ContractErrorCode.PUBLISH_GATE_SIGNATURE
    assert excinfo.value.details['signature_status'] == 'in_progress'


def test_publish_gate_signature_completed_passes(state_calls):
    service, _ds, _framework = build(
        contract=make_contract(is_signature_required=1),
        template_clauses=[make_clause()],
        tasks=[{'status': 'done'}],
        signatures=[{'status': 'completed'}])

    result = service.publish(1)

    assert result['version_id'] == 11


def test_publish_gate_clause_reports_missing_codes(state_calls):
    service, _ds, _framework = build(
        template_clauses=[make_clause()],
        tasks=[{'status': 'done'}],
        contract_type=make_type('["CL-001", "CL-002"]'))

    with pytest.raises(ContractError) as excinfo:
        service.publish(1)

    assert excinfo.value.code == ContractErrorCode.PUBLISH_GATE_CLAUSE
    assert excinfo.value.details['missing_clause_codes'] == ['CL-002']


def test_publish_gate_invalid_amount(state_calls):
    service, _ds, _framework = build(
        contract=make_contract(amount=None),
        template_clauses=[make_clause()],
        tasks=[{'status': 'done'}],
        contract_type=make_type('[]'))

    with pytest.raises(ContractError) as excinfo:
        service.publish(1)

    assert excinfo.value.code == ContractErrorCode.PUBLISH_GATE_INVALID
    assert excinfo.value.details['field'] == 'amount'


def test_publish_without_pending_version_conflicts(state_calls):
    service, _ds, _framework = build(
        versions=[make_version(status='draft')],
        template_clauses=[make_clause()],
        tasks=[{'status': 'done'}])

    with pytest.raises(ContractError) as excinfo:
        service.publish(1)

    assert excinfo.value.code == ContractErrorCode.VERSION_CONFLICT


def test_publish_rejects_already_published_version(state_calls):
    service, _ds, _framework = build(
        versions=[make_version(status='published')],
        template_clauses=[make_clause()],
        tasks=[{'status': 'done'}])

    with pytest.raises(ContractError) as excinfo:
        service.publish(1, version_id=11)

    assert excinfo.value.code == ContractErrorCode.VERSION_CONFLICT
    assert state_calls == []


def test_publish_existing_snapshots_are_not_rewritten(state_calls):
    service, _ds, framework = build(
        snapshots=[{'version_id': 11, 'clause_id': 21,
                    'clause_code': 'CL-001', 'clause_version_no': 1,
                    'title': '保密', 'body_text': '原文',
                    'is_mandatory': 1, 'text_hash': 'a' * 64}],
        template_clauses=[make_clause()],
        tasks=[{'status': 'done'}])

    result = service.publish(1)

    assert result['snapshot_count'] == 0
    assert framework.creates == []


def test_publish_maps_unique_conflict_to_version_conflict(monkeypatch):
    def conflict_apply(data_source, object_type, table, action, record_id, **kwargs):
        if object_type == 'contract_version' and action == 'publish':
            raise RuntimeError(
                'UNIQUE constraint failed: contract_versions.contract_id')
        return {}

    monkeypatch.setattr('meta.core.state_action.apply_state', conflict_apply)
    service, _ds, framework = build(
        template_clauses=[make_clause()],
        tasks=[{'status': 'done'}])

    with pytest.raises(ContractError) as excinfo:
        service.publish(1)

    assert excinfo.value.code == ContractErrorCode.VERSION_CONFLICT
    assert framework.rolled_back is True


def test_publish_handler_requires_contract_id():
    receipt = publish_handler({})

    assert receipt['success'] is False
    assert receipt['code'] == ContractErrorCode.ACTION_ERROR


def test_publish_handler_wraps_service_result(monkeypatch):
    class StubService:
        def publish(self, contract_id, version_id=None):
            return {'contract_id': contract_id, 'version_id': version_id or 11}

    monkeypatch.setattr(
        'meta.services.strategic_contract_publish.ContractPublishService',
        lambda: StubService())

    receipt = publish_handler({'id': 1, 'version_id': 12})

    assert receipt['success'] is True
    assert receipt['data']['version_id'] == 12


def test_publish_handler_returns_contract_error_code(monkeypatch):
    class StubService:
        def publish(self, contract_id, version_id=None):
            raise ContractError(ContractErrorCode.PUBLISH_GATE_SIGNATURE,
                                '需签未签', {'signature_status': 'missing'})

    monkeypatch.setattr(
        'meta.services.strategic_contract_publish.ContractPublishService',
        lambda: StubService())

    receipt = publish_handler({'id': 1})

    assert receipt['success'] is False
    assert receipt['code'] == ContractErrorCode.PUBLISH_GATE_SIGNATURE
    assert receipt['details']['signature_status'] == 'missing'


def test_publish_triggers_link_sync_after_commit(state_calls, monkeypatch):
    calls = []

    class StubLinkService:
        def __init__(self, data_source=None, framework=None):
            self.ds = data_source

        def sync(self, contract_id):
            calls.append(contract_id)
            return {'contract_id': contract_id, 'skipped': False,
                    'synced': 1, 'failed': 0}

    monkeypatch.setattr(
        'meta.services.strategic_contract_link.ContractLinkService',
        StubLinkService)
    service, _ds, framework = build(
        template_clauses=[make_clause()],
        tasks=[{'status': 'done'}])

    result = service.publish(1)

    assert calls == [1]
    assert result['link_sync']['synced'] == 1
    assert framework.exited == 1


def test_publish_link_sync_failure_does_not_block(state_calls, monkeypatch):
    class BoomLinkService:
        def __init__(self, data_source=None, framework=None):
            pass

        def sync(self, contract_id):
            raise RuntimeError('link backend down')

    monkeypatch.setattr(
        'meta.services.strategic_contract_link.ContractLinkService',
        BoomLinkService)
    service, _ds, _framework = build(
        template_clauses=[make_clause()],
        tasks=[{'status': 'done'}])

    result = service.publish(1)

    assert result['version_id'] == 11
    assert result['link_sync']['skipped'] is True
    assert result['link_sync']['reason'] == 'sync_failed'


def test_publish_gate_clause_includes_triggered_codes(state_calls, monkeypatch):
    """§8.10：条件触发条款与静态强制条款取并集后统一校验。"""
    monkeypatch.setattr(
        'meta.services.strategic_contract_publish.triggered_clause_codes',
        lambda contract: ['CL-T01'])
    service, _ds, _framework = build(
        template_clauses=[make_clause()],
        tasks=[{'status': 'done'}],
        contract_type=make_type('[]'))

    with pytest.raises(ContractError) as excinfo:
        service.publish(1)

    assert excinfo.value.code == ContractErrorCode.PUBLISH_GATE_CLAUSE
    assert excinfo.value.details['missing_clause_codes'] == ['CL-T01']


def test_publish_deviation_level_major_against_previous_version(state_calls):
    """上一 published 版本正文差异大 → deviation_level=major。"""
    old = make_version(id=10, version_no=0, status='published')
    service, _ds, framework = build(
        versions=[old, make_version()],
        snapshots=[{'version_id': 10, 'clause_code': 'CL-001',
                    'body_text': '完全不同的内容'}],
        template_clauses=[make_clause(body_text='双方应对保密信息保密。')],
        tasks=[{'status': 'done'}])

    service.publish(1)

    snapshot = framework.creates[0][1]
    assert snapshot['deviation_level'] == 'major'


def test_publish_deviation_level_minor_against_previous_version(state_calls):
    """上一版本仅一个字符差异 → deviation_level=minor。"""
    old = make_version(id=10, version_no=0, status='published')
    service, _ds, framework = build(
        versions=[old, make_version()],
        snapshots=[{'version_id': 10, 'clause_code': 'CL-001',
                    'body_text': '双方应对保密信息保密！'}],
        template_clauses=[make_clause(body_text='双方应对保密信息保密。')],
        tasks=[{'status': 'done'}])

    service.publish(1)

    snapshot = framework.creates[0][1]
    assert snapshot['deviation_level'] == 'minor'


def test_publish_first_version_has_no_deviation(state_calls):
    """无上一 published 版本（首次发布）→ none。"""
    service, _ds, framework = build(
        template_clauses=[make_clause()],
        tasks=[{'status': 'done'}])

    service.publish(1)

    assert framework.creates[0][1]['deviation_level'] == 'none'


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


@pytest.fixture(autouse=True)
def _p2_bind_platform_ds(tmp_path):
    from meta.tests import test_db_support as _tds
    if _tds.current_backend() != 'sqlite':
        _tds.make_ds(tmp_path, 'bind.db')
    yield
