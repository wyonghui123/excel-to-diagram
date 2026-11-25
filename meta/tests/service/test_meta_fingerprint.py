# -*- coding: utf-8 -*-
"""[R6b 2026-11-21] 规则声明进入元数据变更指纹。

此前 compute_meta_hash 只看列 + document / revision_policy，只改一条规则
（condition / 字段策略等）会被 detect_changes 判为「无变化」。

测试入口: python d:\\filework\\test.py --single meta/tests/test_meta_fingerprint.py
"""

from meta.core.models import (
    FieldType,
    MetaField,
    MetaObject,
    MetaRule,
    MetaStateTransition,
    StateTransitionUIHints,
)
from meta.tools import sync_schema
from meta.tools.sync_schema import (
    compute_meta_hash,
    detect_changes,
    write_schema_version_baseline,
)


def _field(db_column='id'):
    return MetaField(id=db_column, name=db_column,
                     field_type=FieldType.INTEGER, db_column=db_column)


def _validation_rule(rule_id='rule_a', condition='amount > 0'):
    return MetaRule(id=rule_id, name=rule_id, condition=condition)


def _state_rule(rule_id='rule_b', to_state='active'):
    return MetaStateTransition(
        id=rule_id,
        name=rule_id,
        state_field='status',
        from_states=['draft'],
        to_state=to_state,
        action_ref='activate',
        ui_hints=StateTransitionUIHints(label='激活', icon='check_circle'),
    )


def _obj(rules=None, fields=None):
    return MetaObject(
        id='fp_obj',
        name='指纹对象',
        table_name='fp_objs',
        fields=list(fields) if fields else [_field()],
        rules=list(rules) if rules else [],
    )


def test_hash_is_stable_for_same_rules():
    """① 同一对象两次调用哈希稳定。"""
    assert compute_meta_hash(_obj([_validation_rule(), _state_rule()])) == \
        compute_meta_hash(_obj([_validation_rule(), _state_rule()]))


def test_hash_changes_when_rule_condition_changes():
    """② 改一条规则的 condition 后哈希变化。"""
    baseline = compute_meta_hash(_obj([_validation_rule()]))
    changed = compute_meta_hash(_obj([_validation_rule(condition='amount > 1')]))
    assert changed != baseline


def test_hash_insensitive_to_rule_declaration_order():
    """③ 只改规则顺序（YAML 条目重排）哈希不变。"""
    first = _obj([_validation_rule('rule_a'), _state_rule('rule_b')])
    second = _obj([_state_rule('rule_b'), _validation_rule('rule_a')])
    assert compute_meta_hash(first) == compute_meta_hash(second)


def test_hash_still_changes_when_columns_change():
    """④ 只改列的哈希仍变化（列级指纹回归）。"""
    baseline = compute_meta_hash(_obj([_validation_rule()]))
    changed = compute_meta_hash(_obj(
        [_validation_rule()], fields=[_field(), _field('code')]))
    assert changed != baseline


def test_detect_changes_zero_after_baseline_rebuild(tmp_path, monkeypatch):
    """⑤ 基线重建后 detect_changes 全部返回 0 变更。"""
    version_file = tmp_path / '.schema_version.json'
    monkeypatch.setattr(sync_schema, 'SCHEMA_VERSION_FILE', str(version_file))

    objects = [
        _obj([_validation_rule(), _state_rule()]),
        MetaObject(id='fp_obj_2', name='指纹对象2', table_name='fp_objs_2',
                   fields=[_field()], rules=[]),
    ]
    assert write_schema_version_baseline(objects) == 0

    changes = detect_changes(objects)
    assert changes['new_objects'] == []
    assert changes['deleted_objects'] == []
    assert changes['modified_objects'] == []
    assert changes['new_fields'] == []
    assert changes['deleted_fields'] == []
    assert sorted(changes['no_change']) == ['fp_obj', 'fp_obj_2']
