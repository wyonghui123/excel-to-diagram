# -*- coding: utf-8 -*-
"""AssociationEngine 场景测试：关联操作的分派表、kind 过滤、批量与批量回退。

业务场景（对齐 ``/api/v2/bo/<object_type>/associations`` 系列端点）：

  S1 分派表：operation × association type → 正确的私有实现（m2m / reference / composition）
  S2 `?kind=` 过滤：非法 kind 报错；与声明 kind 不一致时 query 返回空、count 返回 0
  S3 元数据里没声明该关联 → 走 fallback（不能直接 500）
  S4 composition 不支持 dissociate / unassign，给出可执行提示而非"未知类型"
  S5 批量：空 target_ids 短路；m2m 走单条多值 INSERT/DELETE；非 m2m 逐条回退
  S6 批量查询：空 source_ids / 无元数据 → 空结果；三种类型各自分派

ALLOW_RAW_SQL: 本文件不执行任何 raw SQL —— 所有 SQL 关键字只出现在对
「引擎生成的 SQL 文本」的断言里（数据源是 ``_FakeDS``，只记录不落库）。
"""
import types

import pytest

import meta.core.association_engine as engine_mod
from meta.core.action_context import ActionContext, ActionResult
from meta.core.association_engine import AssociationEngine

pytestmark = pytest.mark.unit


class _Cursor:
    def __init__(self, rows=None):
        self._rows = list(rows or [])

    def fetchall(self):
        return self._rows


class _FakeDS:
    def __init__(self, rows=None, fail=False):
        self.executed = []
        self._rows = rows or []
        self._fail = fail

    def execute(self, sql, params=None):
        self.executed.append((sql, params))
        if self._fail:
            raise RuntimeError('db is locked')
        return _Cursor(self._rows)


M2M_META = {
    'type': 'many_to_many',
    'through': 'bo_role',
    'source_key': 'bo_id',
    'target_key': 'role_id',
}


def _ctx(params=None, ds=None):
    return ActionContext(
        meta_object=types.SimpleNamespace(id='bo_a'),
        action='associate',
        params=params or {},
        data_source=ds or _FakeDS(),
    )


@pytest.fixture
def engine():
    return AssociationEngine()


def _patch_meta(monkeypatch, meta):
    monkeypatch.setattr(engine_mod, 'resolve_assoc_meta', lambda object_type, name: meta)


# ──────────────── S1 分派表 ────────────────

_PUBLIC_ENTRY = {
    'associate': 'associate',
    'dissociate': 'dissociate',
    'assign': 'assign',
    'unassign': 'unassign',
    'query': 'query_associations',
    'count': 'count',
}


@pytest.mark.parametrize('operation,assoc_type,method_name', [
    (operation, assoc_type, method_name)
    for operation, mapping in engine_mod._DISPATCH_TABLE.items()
    for assoc_type, method_name in mapping.items()
    if method_name
])
def test_dispatch_routes_to_declared_implementation(monkeypatch, engine, operation,
                                                    assoc_type, method_name):
    _patch_meta(monkeypatch, {'type': assoc_type})
    seen = {}

    def _recorder(context, meta):
        seen['meta'] = meta
        return ActionResult(success=True, data={'routed': method_name})

    monkeypatch.setattr(engine, method_name, _recorder)

    result = getattr(engine, _PUBLIC_ENTRY[operation])(_ctx({'association_name': 'roles'}))

    assert result.success is True
    assert result.data == {'routed': method_name}
    assert seen['meta'] == {'type': assoc_type}


def test_unknown_association_type_reports_error(monkeypatch, engine):
    _patch_meta(monkeypatch, {'type': 'weird_type'})

    result = engine.query_associations(_ctx({'association_name': 'roles'}))

    assert result.success is False
    assert 'Unknown association type' in result.message


# ──────────────── S2 kind 过滤 ────────────────

def test_unknown_kind_is_rejected(monkeypatch, engine):
    _patch_meta(monkeypatch, {'type': 'many_to_many', 'kind': 'association'})

    result = engine.query_associations(
        _ctx({'association_name': 'roles', 'kind': 'not_a_kind'}))

    assert result.success is False
    assert 'Unknown association kind' in result.message


def test_kind_mismatch_returns_empty_query(monkeypatch, engine):
    _patch_meta(monkeypatch, {'type': 'many_to_many', 'kind': 'association'})

    result = engine.query_associations(
        _ctx({'association_name': 'roles', 'kind': 'hierarchy'}))

    assert result.success is True
    assert result.data == {'items': [], 'total': 0, 'counts': {}}


def test_kind_mismatch_returns_zero_count(monkeypatch, engine):
    _patch_meta(monkeypatch, {'type': 'many_to_many', 'kind': 'association'})

    result = engine.count(_ctx({'association_name': 'roles', 'kind': 'hierarchy'}))

    assert result.success is True
    assert result.data == {'count': 0}


def test_matching_kind_falls_through_to_implementation(monkeypatch, engine):
    _patch_meta(monkeypatch, {'type': 'many_to_many', 'kind': 'association'})
    monkeypatch.setattr(engine, '_count_m2m',
                        lambda context, meta: ActionResult(success=True, data={'count': 3}))

    result = engine.count(_ctx({'association_name': 'roles', 'kind': 'association'}))

    assert result.data == {'count': 3}


# ──────────────── S3 未声明关联 → fallback ────────────────

@pytest.mark.parametrize('entry,fallback_name', [
    ('associate', 'fallback_associate'),
    ('assign', 'fallback_associate'),
    ('dissociate', 'fallback_dissociate'),
    ('unassign', 'fallback_dissociate'),
    ('query_associations', 'fallback_query_associations'),
])
def test_undeclared_association_falls_back(monkeypatch, engine, entry, fallback_name):
    _patch_meta(monkeypatch, None)
    seen = {}

    def _fallback(*args, **kwargs):
        seen['called'] = True
        return ActionResult(success=True, data={'fallback': True})

    monkeypatch.setattr(engine_mod, fallback_name, _fallback)

    result = getattr(engine, entry)(_ctx({'association_name': 'ghost'}))

    assert result.data == {'fallback': True}
    assert seen['called'] is True


def test_undeclared_association_count_is_zero(monkeypatch, engine):
    _patch_meta(monkeypatch, None)

    result = engine.count(_ctx({'association_name': 'ghost'}))

    assert result.success is True
    assert result.data == {'count': 0}


# ──────────────── S4 composition 不支持取消 ────────────────

@pytest.mark.parametrize('entry,keyword', [
    ('dissociate', '删除子对象'),
    ('unassign', '不支持取消关联'),
])
def test_composition_cannot_be_removed(monkeypatch, engine, entry, keyword):
    _patch_meta(monkeypatch, {'type': 'composition'})

    result = getattr(engine, entry)(_ctx({'association_name': 'lines'}))

    assert result.success is False
    assert keyword in result.message


# ──────────────── S5 批量 ────────────────

def test_batch_assign_without_targets_short_circuits(engine):
    result = engine.batch_assign(_ctx({'association_name': 'roles', 'target_ids': []}))

    assert result.success is True
    assert '没有需要' in result.message


def test_batch_assign_non_m2m_falls_back_to_per_item(engine):
    calls = []

    def _per_item(context):
        calls.append(context.params['tgt_id'])
        return ActionResult(success=True, message='ok')

    result = engine._batch_operation(
        _ctx({'association_name': 'owner', 'target_ids': [1, 2], 'metadata': {'k': 'v'}}),
        '分配', _per_item, pass_metadata=True)

    assert result.success is True
    assert result.data['success_count'] == 2
    assert result.data['total_count'] == 2
    assert calls == [1, 2]


def test_batch_assign_reports_partial_failure(engine):
    def _per_item(context):
        return ActionResult(success=context.params['tgt_id'] != 2, message='partial')

    result = engine._batch_operation(
        _ctx({'association_name': 'owner', 'target_ids': [1, 2, 3]}), '分配', _per_item)

    assert result.success is False
    assert result.data['success_count'] == 2


# ──────────────── S6 bulk m2m ────────────────

def test_bulk_m2m_assign_uses_single_insert(engine, monkeypatch):
    ds = _FakeDS()
    _patch_meta(monkeypatch, M2M_META)
    context = _ctx({'association_name': 'roles', 'target_ids': [5, 6], 'src_id': 9}, ds=ds)

    results = engine._try_bulk_m2m(context, [5, 6], engine.assign, False)

    assert [r['target_id'] for r in results] == [5, 6]
    assert all(r['success'] for r in results)
    assert ds.executed[0][0] == (
        'INSERT OR IGNORE INTO bo_role (bo_id,role_id) VALUES (?,?),(?,?)')
    assert ds.executed[0][1] == (9, 5, 9, 6)
    # 有效关联 ID 交给审计拦截器复用，避免提交后再查
    assert context.extra['_assoc_effective_ids'] == [5, 6]


def test_bulk_m2m_unassign_reads_existing_before_delete(engine, monkeypatch):
    ds = _FakeDS(rows=[(5,)])
    _patch_meta(monkeypatch, M2M_META)
    context = _ctx({'association_name': 'roles', 'target_ids': [5, 6], 'src_id': 9}, ds=ds)

    results = engine._try_bulk_m2m(context, [5, 6], engine.unassign, False)

    assert ds.executed[0][0].startswith('SELECT role_id FROM bo_role')
    assert ds.executed[1][0].startswith('DELETE FROM bo_role')
    assert [r['target_id'] for r in results] == [5]  # 只报真正删掉的
    assert context.extra['_assoc_effective_ids'] == [5]


def test_bulk_m2m_unassign_without_existing_skips_delete(engine, monkeypatch):
    ds = _FakeDS(rows=[])
    _patch_meta(monkeypatch, M2M_META)
    context = _ctx({'association_name': 'roles', 'target_ids': [5], 'src_id': 9}, ds=ds)

    results = engine._try_bulk_m2m(context, [5], engine.unassign, False)

    assert len(ds.executed) == 1  # 只有 SELECT，没有 DELETE
    assert results[0]['message'] == '批量取消分配成功(无现存关联)'
    assert context.extra['_assoc_effective_ids'] == []


def test_bulk_m2m_falls_back_when_sql_fails(engine, monkeypatch):
    _patch_meta(monkeypatch, M2M_META)
    context = _ctx({'association_name': 'roles', 'target_ids': [5], 'src_id': 9},
                   ds=_FakeDS(fail=True))

    assert engine._try_bulk_m2m(context, [5], engine.assign, False) is None


@pytest.mark.parametrize('meta,params', [
    (None, {'src_id': 9}),                                   # 未声明关联
    ({'type': 'reference', 'source_key': 'a', 'target_key': 'b'}, {'src_id': 9}),  # 非 m2m
    ({'type': 'many_to_many', 'source_key': 'a', 'target_key': 'b'}, {'src_id': 9}),  # 缺 through
    ({'type': 'many_to_many', 'through': 't', 'target_key': 'b'}, {'src_id': 9}),     # 缺 source_key
    ({'type': 'many_to_many', 'through': 't', 'source_key': 'a'}, {'src_id': 9}),     # 缺 target_key
    (M2M_META, {}),                                          # 缺 src_id
])
def test_bulk_m2m_requires_complete_metadata(engine, monkeypatch, meta, params):
    _patch_meta(monkeypatch, meta)
    context = _ctx({'association_name': 'roles', **params})

    assert engine._try_bulk_m2m(context, [5], engine.assign, False) is None


# ──────────────── S7 批量查询 ────────────────

def test_batch_query_without_source_ids_returns_empty(engine):
    result = engine.batch_query_associations(_ctx({'association_name': 'roles', 'source_ids': []}))

    assert result.success is True
    assert result.data == {'items': [], 'total': 0, 'counts': {}}


def test_batch_query_without_metadata_returns_empty(engine, monkeypatch):
    _patch_meta(monkeypatch, None)

    result = engine.batch_query_associations(
        _ctx({'association_name': 'ghost', 'source_ids': [1]}))

    assert result.data == {'items': [], 'total': 0, 'counts': {}}


@pytest.mark.parametrize('assoc_type,method_name', [
    ('many_to_many', '_batch_query_m2m'),
    ('composition', '_batch_query_composition'),
    ('one_to_many', '_batch_query_composition'),
    ('reverse_many_to_many', '_batch_query_reverse_m2m'),
])
def test_batch_query_routes_by_type(engine, monkeypatch, assoc_type, method_name):
    _patch_meta(monkeypatch, {'type': assoc_type})
    monkeypatch.setattr(engine, method_name,
                        lambda context, meta, ids: ActionResult(success=True,
                                                                data={'ids': ids}))

    result = engine.batch_query_associations(
        _ctx({'association_name': 'roles', 'source_ids': [1, 2]}))

    assert result.data == {'ids': [1, 2]}


def test_batch_query_unknown_type_returns_empty(engine, monkeypatch):
    _patch_meta(monkeypatch, {'type': 'weird_type'})

    result = engine.batch_query_associations(
        _ctx({'association_name': 'roles', 'source_ids': [1]}))

    assert result.success is True
    assert result.data == {'items': [], 'total': 0, 'counts': {}}
