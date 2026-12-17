"""
[§3.3 阶段 A] 部署实例声明: 解析 / 五条不变量 / 隐式实例派生.

全部离线, 不触发任何远端部署. 本阶段**零行为变化**:
未声明 `instances:` 的 yaml 一行不改, `resolve_instances()` 派生
`<environment>_default` 隐式实例.
"""
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / 'tools'))
sys.path.insert(0, str(REPO / 'tools' / 'lib'))

from deploy_topology import (  # noqa: E402
    DeployTarget,
    InstanceDeclError,
)


def _env(**over):
    """staging 形态的环境级配置（可覆盖）。"""
    base = {
        'host': '172.20.59.7',
        'deploy_root': '/opt/app/staging/deploy/current',
        'resolver': 'symlink_namespace_package',
        'apps_root': '/opt/app/staging/deploy/current/apps',
        'apps': [],
        'db_path': '/opt/app/staging/meta/architecture.db',
        'health_check': {'base_url': 'http://172.20.59.7:13011'},
    }
    base.update(over)
    return base


def _inst(**over):
    base = {
        'id': 'wms_prod',
        'apps': ['warehouse'],
        'db_path': '/opt/app/staging/meta/wms_prod/platform.db',
        'fe_port': 3006,
        'be_port': 3010,
    }
    base.update(over)
    return base


def _target(**over):
    return DeployTarget.from_dict('staging', _env(**over))


# ----------------------------------------------------------------------
# 1. 未声明 ⇒ 隐式实例（向后兼容，零行为变化）
# ----------------------------------------------------------------------
def test_undeclared_derives_default_instance():
    target = _target()
    insts = target.resolve_instances()
    assert len(insts) == 1
    inst = insts[0]
    assert inst.id == 'staging_default'
    assert inst.db_path == '/opt/app/staging/meta/architecture.db'
    assert inst.host == '172.20.59.7'
    assert inst.deploy_root == '/opt/app/staging/deploy/current'
    assert inst.apps_root == '/opt/app/staging/deploy/current/apps'
    assert inst.health_base_url == 'http://172.20.59.7:13011'
    # 端口只在显式实例上出现
    assert inst.fe_port is None and inst.be_port is None


def test_declared_instances_replace_implicit_one():
    target = _target(instances=[_inst()])
    assert [i.id for i in target.resolve_instances()] == ['wms_prod']


# ----------------------------------------------------------------------
# 2. 合法解析 + 环境级默认值继承 / 覆盖
# ----------------------------------------------------------------------
def test_two_instances_parsed():
    target = _target(instances=[
        _inst(),
        _inst(id='tms_prod', apps=['tms'],
              db_path='/opt/app/staging/meta/tms_prod/platform.db',
              fe_port=3026, be_port=3031),
    ])
    insts = target.resolve_instances()
    assert [i.id for i in insts] == ['wms_prod', 'tms_prod']
    assert insts[0].apps == ['warehouse']
    assert insts[1].apps == ['tms']
    assert (insts[0].fe_port, insts[0].be_port) == (3006, 3010)
    assert (insts[1].fe_port, insts[1].be_port) == (3026, 3031)


def test_instance_inherits_env_defaults():
    inst = _target(instances=[_inst()]).resolve_instances()[0]
    assert inst.host == '172.20.59.7'
    assert inst.deploy_root == '/opt/app/staging/deploy/current'
    assert inst.apps_root == '/opt/app/staging/deploy/current/apps'
    assert inst.health_base_url == 'http://172.20.59.7:13011'


def test_instance_overrides_env_defaults():
    inst = _target(instances=[_inst(
        host='10.0.0.9',
        deploy_root='/opt/app/other',
        apps_root='/opt/app/other/apps',
        health_base_url='http://10.0.0.9:9000',
    )]).resolve_instances()[0]
    assert inst.host == '10.0.0.9'
    assert inst.deploy_root == '/opt/app/other'
    assert inst.apps_root == '/opt/app/other/apps'
    assert inst.health_base_url == 'http://10.0.0.9:9000'


def test_db_path_falls_back_to_env_default():
    item = {k: v for k, v in _inst().items() if k != 'db_path'}
    inst = _target(instances=[item]).resolve_instances()[0]
    assert inst.db_path == '/opt/app/staging/meta/architecture.db'


# ----------------------------------------------------------------------
# 3. 不变量 1: id 规范 + 唯一
# ----------------------------------------------------------------------
@pytest.mark.parametrize('bad_id', ['WMS_PROD', '1wms', 'wms-prod', ''])
def test_invalid_id_rejected(bad_id):
    with pytest.raises(InstanceDeclError, match='id'):
        _target(instances=[_inst(id=bad_id)])


def test_duplicate_id_rejected():
    with pytest.raises(InstanceDeclError, match='重复'):
        _target(instances=[_inst(), _inst(
            apps=['tms'], db_path='/opt/app/x/tms.db', fe_port=3026, be_port=3031)])


# ----------------------------------------------------------------------
# 4. 不变量 2: 同一环境内端口不得重复
# ----------------------------------------------------------------------
@pytest.mark.parametrize('dup', ['fe_port', 'be_port'])
def test_duplicate_port_rejected(dup):
    other = _inst(id='tms_prod', apps=['tms'],
                  db_path='/opt/app/staging/meta/tms_prod/platform.db')
    other[dup] = _inst()[dup]
    with pytest.raises(InstanceDeclError, match='端口'):
        _target(instances=[_inst(), other])


def test_fe_be_port_must_differ():
    with pytest.raises(InstanceDeclError, match='fe_port'):
        _target(instances=[_inst(fe_port=3006, be_port=3006)])


@pytest.mark.parametrize('bad', [0, 65536, '3006', True, None])
def test_invalid_port_value_rejected(bad):
    with pytest.raises(InstanceDeclError, match='fe_port'):
        _target(instances=[_inst(fe_port=bad)])


# ----------------------------------------------------------------------
# 5. 不变量 3: app 必须存在, 且同一环境内不重复落两个实例
# ----------------------------------------------------------------------
def test_missing_app_dir_rejected():
    with pytest.raises(InstanceDeclError, match='不存在'):
        _target(instances=[_inst(apps=['no_such_app'])])


def test_same_app_in_two_instances_rejected():
    with pytest.raises(InstanceDeclError, match='已属于'):
        _target(instances=[
            _inst(),
            _inst(id='wms_copy', apps=['warehouse'],
                  db_path='/opt/app/staging/meta/wms_copy/platform.db',
                  fe_port=3026, be_port=3031),
        ])


def test_duplicate_app_within_instance_rejected():
    with pytest.raises(InstanceDeclError, match='apps 内重复'):
        _target(instances=[_inst(apps=['warehouse', 'warehouse'])])


# ----------------------------------------------------------------------
# 6. 不变量 4: db_path 一实例一份
# ----------------------------------------------------------------------
def test_shared_db_path_rejected():
    with pytest.raises(InstanceDeclError, match='共享'):
        _target(instances=[
            _inst(),
            _inst(id='tms_prod', apps=['tms'], fe_port=3026, be_port=3031),
        ])


def test_missing_db_path_rejected():
    """实例与环境级都没有 db_path ⇒ 无法界定实例边界."""
    item = {k: v for k, v in _inst().items() if k != 'db_path'}
    env = _env(instances=[item])
    env.pop('db_path')
    with pytest.raises(InstanceDeclError, match='db_path'):
        DeployTarget.from_dict('staging', env)


# ----------------------------------------------------------------------
# 7. 结构非法
# ----------------------------------------------------------------------
def test_instances_must_be_list():
    with pytest.raises(InstanceDeclError, match='列表'):
        _target(instances={'id': 'wms_prod'})


def test_instance_item_must_be_object():
    with pytest.raises(InstanceDeclError, match='对象'):
        _target(instances=['wms_prod'])


# ----------------------------------------------------------------------
# 8. 现有 4 个 target 零影响（yaml 一行不改即可加载）
# ----------------------------------------------------------------------
@pytest.mark.parametrize('env_name', ['staging', 'production', 'dev'])
def test_existing_targets_load_with_implicit_instance(env_name):
    target = DeployTarget.from_name(env_name)
    insts = target.resolve_instances()
    assert len(insts) == 1
    assert insts[0].id == f'{env_name}_default'
    assert insts[0].deploy_root == target.deploy_root
    assert insts[0].db_path == (target.db_path or '')


# ----------------------------------------------------------------------
# 9. [A3] validate_deploy_topology 校验器与加载器不变量对齐（共用同一逻辑）
# ----------------------------------------------------------------------
import copy  # noqa: E402

import yaml  # noqa: E402

from tools.validate_deploy_topology import DEFAULT_TOPOLOGY, validate_topology  # noqa: E402


def _cfg():
    return yaml.safe_load(Path(DEFAULT_TOPOLOGY).read_text(encoding='utf-8'))


def _validator_inst(**over):
    base = {
        'id': 'wms_one',
        'apps': ['warehouse'],
        'db_path': '/opt/app/staging/meta/wms_one/platform.db',
        'fe_port': 3206,
        'be_port': 3210,
    }
    base.update(over)
    return base


def test_validator_accepts_real_yaml_and_implicit_instances():
    cfg = _cfg()
    assert 'instances' not in cfg['staging']
    assert validate_topology(cfg) == []


def test_validator_accepts_valid_explicit_instances():
    cfg = _cfg()
    cfg['staging']['instances'] = [
        _validator_inst(),
        _validator_inst(id='tms_one', apps=['tms'],
                        db_path='/opt/app/staging/meta/tms_one/platform.db',
                        fe_port=3226, be_port=3231),
    ]
    assert validate_topology(cfg) == []


def test_validator_rejects_unknown_instance_fields_including_weight():
    for field in ('name', 'weight'):
        cfg = _cfg()
        item = _validator_inst()
        item[field] = 'x'
        cfg['staging']['instances'] = [item]
        errors = validate_topology(cfg)
        assert any('未知字段' in e and field in e for e in errors), errors


@pytest.mark.parametrize('patch, keyword', [
    ({'id': 'WMS_ONE'}, '不符合规范'),
    ({'fe_port': None}, '缺少 fe_port'),
    ({'be_port': '3210'}, 'be_port'),
    ({'fe_port': 3206, 'be_port': 3206}, '相同'),
])
def test_validator_rejects_bad_instance_shape(patch, keyword):
    cfg = _cfg()
    item = _validator_inst(**patch)
    if patch.get('fe_port') is None and 'fe_port' in patch:
        item.pop('fe_port', None)
    cfg['staging']['instances'] = [item]
    errors = validate_topology(cfg)
    assert any(keyword in e for e in errors), errors


def test_validator_rejects_duplicate_id_and_ports_and_db_and_app():
    cfg = _cfg()
    cfg['staging']['instances'] = [
        _validator_inst(),
        _validator_inst(apps=['tms'],
                        db_path='/opt/app/staging/meta/tms_one/platform.db',
                        fe_port=3226, be_port=3231),
    ]
    assert any('重复' in e for e in validate_topology(cfg))

    cfg = _cfg()
    cfg['staging']['instances'] = [
        _validator_inst(),
        _validator_inst(id='wms_two', apps=['tms'],
                        db_path='/opt/app/staging/meta/wms_two/platform.db',
                        fe_port=3206, be_port=3231),
    ]
    assert any('端口 3206' in e and '冲突' in e for e in validate_topology(cfg))

    cfg = _cfg()
    shared_db = '/opt/app/staging/meta/shared.db'
    cfg['staging']['instances'] = [
        _validator_inst(db_path=shared_db),
        _validator_inst(id='wms_two', apps=['tms'], db_path=shared_db,
                        fe_port=3226, be_port=3231),
    ]
    assert any('db_path' in e and '共享' in e for e in validate_topology(cfg))

    cfg = _cfg()
    cfg['staging']['instances'] = [
        _validator_inst(apps=['warehouse']),
        _validator_inst(id='wms_two', apps=['warehouse'],
                        db_path='/opt/app/staging/meta/wms_two/platform.db',
                        fe_port=3226, be_port=3231),
    ]
    errors = validate_topology(cfg)
    assert any("app 'warehouse'" in e and '已属于' in e for e in errors), errors


def test_validator_rejects_duplicate_app_within_one_instance():
    cfg = _cfg()
    cfg['staging']['instances'] = [_validator_inst(apps=['warehouse', 'warehouse'])]
    errors = validate_topology(cfg)
    assert any('apps 内重复' in e for e in errors), errors
