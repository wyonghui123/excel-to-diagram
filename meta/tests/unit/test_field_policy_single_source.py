# -*- coding: utf-8 -*-
"""[T4 2026-12-04] 只读 / 可见 / 必填单源契约测试。

验收口径：
1. 后端 FieldPolicyEngine 是唯一判定源：readonly_always > immutable > computed > ui.editable(false)
   > 策略 > mutability > 字段定义兜底；ui.editable=true 不得突破前置限制。
2. 可见性统一消费 ui.visible / ui.hidden。
3. 必填统一消费字段顶层 required / ui 层 / constraints 层。
4. /api/v2/meta/{object_type}/field-policies 的返回与引擎逐字段一致（前端只消费该接口）。
"""
import pytest

from meta.core.models import registry
from meta.services.field_policy_engine import (
    FieldPolicyEngine,
    ObjectContext,
    PolicyContext,
    UserContext,
)

pytestmark = pytest.mark.integration

MAX_OBJECTS = 10


def _ctx(object_type, action):
    return PolicyContext(
        object_context=ObjectContext(mutability=None, object_type=object_type),
        action=action,
        state=None,
        user_context=UserContext(roles=[]),
    )


def _sem(field, key):
    sem = getattr(field, 'semantics', None)
    if isinstance(sem, dict):
        return bool(sem.get(key, False))
    return bool(getattr(sem, key, False))


def _ui(field, key, default=False):
    ui = getattr(field, 'ui', None)
    return bool(getattr(ui, key, default)) if ui else default


def _objects_with(predicate, limit=MAX_OBJECTS):
    """按谓词抽取对象，避免被无关声明挤占名额。"""
    found = []
    for obj_id in registry.list_objects():
        obj = registry.get(obj_id)
        if obj and any(predicate(f) for f in obj.fields):
            found.append(obj)
        if len(found) >= limit:
            break
    return found


def _sampled_objects():
    """抽取最多 10 个含策略相关声明的对象，保证覆盖三类规则。"""
    seen = {}
    for pred in (
        lambda f: _sem(f, 'readonly_always'),
        lambda f: getattr(f, 'computed', False),
        lambda f: _ui(f, 'visible', True) is False or _ui(f, 'hidden', False),
        lambda f: getattr(f, 'required', False),
    ):
        for obj in _objects_with(pred):
            seen.setdefault(obj.id, obj)
            if len(seen) >= MAX_OBJECTS:
                return list(seen.values())
    return list(seen.values())


class TestFieldPolicySingleSource:

    def test_readonly_always_not_editable_even_if_ui_editable(self):
        checked = 0
        for obj in _objects_with(lambda f: _sem(f, 'readonly_always')):
            engine = FieldPolicyEngine(meta_object=obj)
            for f in obj.fields:
                if not _sem(f, 'readonly_always'):
                    continue
                assert engine.is_field_editable(f.id, _ctx(obj.id, 'create')) is False, \
                    f'{obj.id}.{f.id} readonly_always 在 create 仍可编辑'
                assert engine.is_field_editable(f.id, _ctx(obj.id, 'update')) is False, \
                    f'{obj.id}.{f.id} readonly_always 在 update 仍可编辑'
                checked += 1
        assert checked > 0, '未找到 readonly_always 字段，测试失效'

    def test_computed_not_editable(self):
        checked = 0
        for obj in _objects_with(lambda f: getattr(f, 'computed', False)):
            engine = FieldPolicyEngine(meta_object=obj)
            for f in obj.fields:
                if not getattr(f, 'computed', False):
                    continue
                assert engine.is_field_editable(f.id, _ctx(obj.id, 'update')) is False, \
                    f'{obj.id}.{f.id} computed 字段仍可编辑'
                checked += 1
        assert checked > 0, '未找到 computed 字段，测试失效'

    def test_ui_hidden_not_visible(self):
        checked = 0
        for obj in _objects_with(
            lambda f: _ui(f, 'visible', True) is False or _ui(f, 'hidden', False)
        ):
            engine = FieldPolicyEngine(meta_object=obj)
            for f in obj.fields:
                if not (_ui(f, 'visible', True) is False or _ui(f, 'hidden', False)):
                    continue
                assert engine.is_field_visible(f.id, _ctx(obj.id, 'read')) is False, \
                    f'{obj.id}.{f.id} ui 隐藏字段仍可见'
                checked += 1
        assert checked > 0, '未找到 ui 隐藏字段，测试失效'

    def test_required_from_field_definition(self):
        checked = 0
        for obj in _objects_with(lambda f: getattr(f, 'required', False)):
            engine = FieldPolicyEngine(meta_object=obj)
            for f in obj.fields:
                if not getattr(f, 'required', False):
                    continue
                assert engine.is_field_required(f.id, _ctx(obj.id, 'create')) is True, \
                    f'{obj.id}.{f.id} 顶层 required 未生效'
                checked += 1
        assert checked > 0, '未找到 required 字段，测试失效'

    def test_api_matches_engine_for_sampled_objects(self, api_client, admin_headers):
        """前端唯一消费的 field-policies 接口必须与引擎结论逐字段一致。"""
        sampled = _sampled_objects()
        assert len(sampled) >= 3, '抽样对象不足，测试失效'
        for obj in sampled:
            resp = api_client.get(
                f'/api/v2/meta/{obj.id}/field-policies?context=create',
                headers=admin_headers,
            )
            assert resp.status_code == 200, f'{obj.id} field-policies 返回 {resp.status_code}'
            data = resp.get_json()['data']
            engine = FieldPolicyEngine(meta_object=obj)
            ctx = _ctx(obj.id, 'create')
            for f in obj.fields:
                policy = data[f.id]
                assert policy['editable'] is engine.is_field_editable(f.id, ctx), \
                    f'{obj.id}.{f.id} editable 与引擎不一致'
                assert policy['visible'] is engine.is_field_visible(f.id, ctx), \
                    f'{obj.id}.{f.id} visible 与引擎不一致'
                assert policy['required'] is engine.is_field_required(f.id, ctx), \
                    f'{obj.id}.{f.id} required 与引擎不一致'