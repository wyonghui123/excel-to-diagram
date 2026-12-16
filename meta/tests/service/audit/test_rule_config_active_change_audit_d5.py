# -*- coding: utf-8 -*-
"""D5 active 配置变更审计用例。

验证：active 规则化配置主数据修改经统一动作执行器落 audit_logs，
且审计行包含 actor（user_id/user_name）与关键字段前后值（old_value/new_value）。
"""
import pytest

from meta.core.action_executor import ActionExecutor
from meta.core.models import (
    ActionType, FieldType, MetaAction, MetaField, MetaObject,
)
from meta.core.rule_executor import RuleEngine
from meta.core.sql_adapters import SQLiteAdapter
from meta.tests.shared.db_schema import create_audit_logs

pytestmark = pytest.mark.unit


def _config_object():
    """control_parameter_value 配置 BO（最小可更新对象，对应 19 表之一）。"""
    return MetaObject(
        id='control_parameter_value',
        name='控制参数值',
        table_name='control_parameter_values',
        fields=[
            MetaField(id='id', name='ID', field_type=FieldType.INTEGER,
                      db_column='id', required=True),
            MetaField(id='code', name='编码', field_type=FieldType.STRING,
                      db_column='code', required=False),
            MetaField(id='value', name='取值', field_type=FieldType.STRING,
                      db_column='value', required=False),
            MetaField(id='status', name='状态', field_type=FieldType.STRING,
                      db_column='status', required=False),
        ],
        actions=[
            MetaAction(id='crud_update', name='更新', action_type=ActionType.CRUD,
                       method='PUT', path=''),
        ],
    )


@pytest.fixture
def config_ds(tmp_path):
    ds = SQLiteAdapter()
    ds.connect(path=str(tmp_path / 'rule_config_audit.db'))
    ds.execute("""
        CREATE TABLE IF NOT EXISTS control_parameter_values (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT,
            value TEXT,
            status TEXT
        )
    """)
    create_audit_logs(ds)
    ds.insert('control_parameter_values', {
        'id': 1, 'code': 'CTRL_ALLOW_OVERRIDE',
        'value': 'true', 'status': 'active',
    })
    yield ds
    ds.disconnect()


@pytest.fixture
def executor(config_ds, monkeypatch):
    monkeypatch.setenv('AUDIT_WRITE_IN_PYTEST', '1')
    ex = ActionExecutor(config_ds, RuleEngine(config_ds), audit_enabled=True)
    ex.set_audit_user(42, '配置管理员')
    return ex


def test_active_config_update_writes_audit_with_actor_and_diff(
        config_ds, executor):
    """active 配置修改经动作执行器 ⇒ audit_logs 含 actor + old/new 值。"""
    result = executor._do_update(
        _config_object(), {'id': 1, 'value': 'false'}, skip_rules=True)

    assert result.success is True, result.message
    row = config_ds.find_by_id('control_parameter_values', 1)
    assert row['value'] == 'false'
    assert row['status'] == 'active'

    rows = config_ds.execute(
        "SELECT action, field_name, old_value, new_value, user_id, user_name,"
        "       object_type, object_id, change_set_id"
        "  FROM audit_logs WHERE object_type = 'control_parameter_value'"
        " ORDER BY id"
    ).fetchall()
    assert rows, 'active 配置修改必须落 audit_logs'
    update_rows = [r for r in rows if r[0] == 'UPDATE' and r[1] == 'value']
    assert update_rows, f'缺少 value 字段前后值审计行: {rows}'
    action, field_name, old_value, new_value, user_id, user_name, \
        object_type, object_id, change_set_id = update_rows[0]
    assert old_value == 'true'
    assert new_value == 'false'
    assert user_id == 42
    assert user_name and '配置管理员' in user_name
    assert object_id == 1
    assert change_set_id, '审计行应归入变更集'


def test_audit_skipped_only_without_escape_hatch(
        config_ds, monkeypatch):
    """对照：未开 AUDIT_WRITE_IN_PYTEST 时 pytest 短路，不写审计（证明上面命中真实写入）。"""
    monkeypatch.delenv('AUDIT_WRITE_IN_PYTEST', raising=False)
    ex = ActionExecutor(config_ds, RuleEngine(config_ds), audit_enabled=True)
    ex.set_audit_user(42, '配置管理员')

    result = ex._do_update(
        _config_object(), {'id': 1, 'value': 'false'}, skip_rules=True)

    assert result.success is True, result.message
    count = config_ds.execute(
        "SELECT COUNT(*) FROM audit_logs"
        " WHERE object_type = 'control_parameter_value'"
    ).fetchone()[0]
    assert count == 0
