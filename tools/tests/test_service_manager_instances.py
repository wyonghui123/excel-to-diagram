"""
[§3.3.6 阶段 B] 声明式实例: 纯函数单测（不启进程、不碰真实注册表）.

覆盖:
  1. InstanceDecl → 运行期参数（端口 / env 注入 / SQLITE_DB_DIR 派生）
  2. apps 为空不注入 ENABLED_APPS（保持 legacy）
  3. --instance 与 --slot 互斥
  4. 未知 instance id 报错并列出可用 id
  5. 跨会话冲突判定（端口 / 同 id / 同 db_path）
  6. 注册表条目写入可选 instance 字段（旧条目不写）
  7. 默认路径（未传 --instance）端口仍等于 ports.json
"""
import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / 'tools' / 'lib'))
sys.path.insert(0, str(REPO / 'scripts'))

import service_manager as sm  # noqa: E402
from deploy_topology import InstanceDecl  # noqa: E402


def _decl(**over):
    base = dict(
        id='wms_prod',
        apps=['warehouse', 'tms'],
        db_path='/opt/app/staging/meta/wms_prod/platform.db',
        fe_port=3006,
        be_port=3010,
        host='172.20.59.7',
        deploy_root='/opt/app/staging/deploy/current',
        apps_root='/opt/app/staging/deploy/current/apps',
        health_base_url='http://172.20.59.7:13011',
    )
    base.update(over)
    return InstanceDecl(**base)


# ----------------------------------------------------------------------
# 1. InstanceDecl → 运行期参数
# ----------------------------------------------------------------------
def test_apply_instance_derives_ports_and_env():
    applied = sm._apply_instance(_decl())
    assert applied['instance_id'] == 'wms_prod'
    assert applied['ports'] == {'frontend': 3006, 'backend': 3010}
    assert applied['frontend_env'] == {'VITE_PORT': '3006', 'BACKEND_PORT': '3010'}
    assert applied['backend_env'] == {
        'AGENT_PORT': '3010',
        'SQLITE_DB_PATH': '/opt/app/staging/meta/wms_prod/platform.db',
        'SQLITE_DB_DIR': '/opt/app/staging/meta/wms_prod',
        'ENABLED_APPS': 'warehouse,tms',
    }


def test_apply_instance_without_apps_does_not_inject_enabled_apps():
    """apps 为空 ⇒ 不注入，保持 legacy（未设置 ENABLED_APPS 时零加载）."""
    applied = sm._apply_instance(_decl(apps=[]))
    assert 'ENABLED_APPS' not in applied['backend_env']


def test_apply_instance_does_not_mutate_services():
    before = {k: dict(v) for k, v in sm.SERVICES.items()}
    sm._apply_instance(_decl())
    assert sm.SERVICES['backend']['port'] == before['backend']['port']


# ----------------------------------------------------------------------
# 2. CLI 语义：互斥 / 未知 id
# ----------------------------------------------------------------------
def test_instance_and_slot_are_mutually_exclusive():
    with pytest.raises(ValueError, match='互斥'):
        sm._validate_instance_slot(1, 'wms_prod')


@pytest.mark.parametrize('slot,instance', [(None, 'wms_prod'), (1, None), (None, None)])
def test_instance_slot_validation_allows_single_source(slot, instance):
    sm._validate_instance_slot(slot, instance)  # 不抛错


def test_unknown_instance_lists_available():
    with pytest.raises(ValueError, match='可用'):
        sm._find_instance('dev', 'no_such_instance')


def test_instance_value_is_not_misread_as_service(monkeypatch):
    """`--instance probe_be` 的值含 "be"，不得被当成 backend 服务名。"""
    seen = {}
    monkeypatch.setattr(sm, '_find_instance', lambda env, iid: _decl())
    monkeypatch.setattr(sm, '_apply_instance', lambda decl: {
        'instance_id': 'wms_prod',
        'ports': {'frontend': 3006, 'backend': 3010},
        'frontend_env': {}, 'backend_env': {}, 'db_path': '',
    })
    monkeypatch.setattr(
        sm, '_apply_instance_to_globals',
        lambda applied, env_name: seen.update(applied=applied, env=env_name))
    monkeypatch.setattr(sm, '_registry_active_entries', lambda: {})
    monkeypatch.setattr(
        sm, 'start_command',
        lambda name=None: seen.update(target=name) or 0)
    monkeypatch.setattr(sm.sys, 'argv', [
        'service_manager.py', 'start', '--instance', 'probe_be', '--env', 'dev'])

    assert sm.main() == 0
    assert seen['target'] is None          # 未被误判为 backend
    assert seen['applied']['instance_id'] == 'wms_prod'
    assert seen['env'] == 'dev'


# ----------------------------------------------------------------------
# 3. 跨会话冲突判定（纯函数）
# ----------------------------------------------------------------------
def _entry(**over):
    base = {
        'slot': 0,
        'pid': 1234,
        'services': {'frontend': 3006, 'backend': 3010},
        'instance': {'id': 'wms_prod', 'db_path': '/db/wms.db'},
    }
    base.update(over)
    return base


def test_conflict_detects_port_owner():
    active = {'sess-other': _entry(instance={'id': 'tms', 'db_path': '/db/tms.db'})}
    problems = sm._instance_conflicts(
        active, 'wms', {'frontend': 3006, 'backend': 3010}, '/db/wms.db', 'me')
    assert len(problems) == 2
    assert all('3006' in p or '3010' in p for p in problems)


def test_conflict_detects_same_instance_id():
    active = {'sess-other': _entry(services={})}
    problems = sm._instance_conflicts(
        active, 'wms_prod', {'frontend': 4006, 'backend': 4010}, '/db/x.db', 'me')
    assert len(problems) == 1
    assert 'wms_prod' in problems[0]


def test_conflict_detects_shared_db_path():
    active = {'sess-other': _entry(services={})}
    problems = sm._instance_conflicts(
        active, 'wms_copy', {'frontend': 4006, 'backend': 4010},
        '/db/wms.db', 'me')
    assert len(problems) == 1
    assert 'db_path' in problems[0]


def test_conflict_ignores_self_session():
    active = {'me': _entry()}
    assert sm._instance_conflicts(
        active, 'wms_prod', {'frontend': 3006, 'backend': 3010},
        '/db/wms.db', 'me') == []


# ----------------------------------------------------------------------
# 4. 注册表：条目只增可选 instance 字段
# ----------------------------------------------------------------------
def test_registry_register_writes_instance(tmp_path, monkeypatch):
    monkeypatch.setattr(sm, 'REGISTRY_DIR', tmp_path)
    monkeypatch.setattr(sm, 'REGISTRY_FILE', tmp_path / 'port_registry.json')
    sm._registry_register({'backend': 4010},
                          instance={'id': 'wms_prod', 'db_path': '/db/wms.db'})
    data = json.loads((tmp_path / 'port_registry.json').read_text(encoding='utf-8'))
    entry = data['sessions'][sm.SESSION_ID]
    assert entry['services'] == {'backend': 4010}
    assert entry['instance']['id'] == 'wms_prod'


def test_registry_register_omits_instance_when_absent(tmp_path, monkeypatch):
    monkeypatch.setattr(sm, 'REGISTRY_DIR', tmp_path)
    monkeypatch.setattr(sm, 'REGISTRY_FILE', tmp_path / 'port_registry.json')
    sm._registry_register({'backend': 3010})
    data = json.loads((tmp_path / 'port_registry.json').read_text(encoding='utf-8'))
    assert 'instance' not in data['sessions'][sm.SESSION_ID]


# ----------------------------------------------------------------------
# 5. 默认路径零变化：端口仍来自 ports.json
# ----------------------------------------------------------------------
def test_default_ports_come_from_ports_json():
    ports = json.loads((REPO / 'scripts' / 'ports.json').read_text(encoding='utf-8'))
    assert sm.SERVICES['frontend']['port'] == ports['frontend']
    assert sm.SERVICES['backend']['port'] == ports['backend']
    assert sm.ACTIVE_INSTANCE is None


# ----------------------------------------------------------------------
# 6. [A3] 多 Agent 槽位 / 本机端口守卫（只防漂移，不改槽位逻辑）
# ----------------------------------------------------------------------
def test_ports_json_is_single_source_of_truth():
    ports = json.loads((REPO / 'scripts' / 'ports.json').read_text(encoding='utf-8'))
    assert isinstance(ports['frontend'], int) and not isinstance(ports['frontend'], bool)
    assert isinstance(ports['backend'], int) and not isinstance(ports['backend'], bool)
    assert ports['frontend'] == 3006
    assert ports['backend'] == 3010
    for key in ('wms_exec', 'mes_exec', 'delivery_exec'):
        assert isinstance(ports.get(key), int), f'ports.json 缺少 {key}'


def test_slot_stride_and_derived_ports_match_contract():
    ports = json.loads((REPO / 'scripts' / 'ports.json').read_text(encoding='utf-8'))
    assert sm.SLOT_STRIDE == 20
    assert sm._slot_ports(0) == (ports['frontend'], ports['backend'])
    assert sm._slot_ports(1) == (ports['frontend'] + 20, ports['backend'] + 20)
    # 按当前实现: FE=3006+20=3026, BE=3010+20=3030（槽位逻辑不改，守卫生效）
    assert sm._slot_ports(1) == (3026, 3030)
    assert sm._slot_ports(2) == (ports['frontend'] + 40, ports['backend'] + 40)


def test_slot_ports_do_not_collide_with_reserved_ports():
    ports = json.loads((REPO / 'scripts' / 'ports.json').read_text(encoding='utf-8'))
    reserved = {ports[k] for k in ('frontend', 'backend', 'wms_exec', 'mes_exec', 'delivery_exec')}
    for slot in range(1, 10):
        derived = set(sm._slot_ports(slot))
        assert not (derived & reserved), f'slot{slot} 派生端口 {derived} 撞保留端口 {reserved}'
