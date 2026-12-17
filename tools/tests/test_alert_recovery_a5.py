"""A5: 告警恢复测试。

覆盖:
- 已启用通道凭据从 env 读取 + 缺失 fail-fast
- 结构化心跳 (成功/失败/累计) + 凭据缺失写失败心跳
- 反向告警独立通道 + 心跳阈值 = 2 × alert.interval_sec
- health-check 拓扑化 + 控制面检查
- Prometheus 规则 / 计划任务参数
"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOLS_DIR = REPO_ROOT / 'tools'
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import alert_monitor_v0760 as v0760  # noqa: E402
import check_alert_monitor_health as camh  # noqa: E402
import alert_monitor  # noqa: E402


@pytest.fixture(scope='module')
def real_cfg():
    with open(TOOLS_DIR / 'alert_monitor_config.json', 'r', encoding='utf-8') as f:
        return json.load(f)


# ---------------------------------------------------------------- credentials
def test_enabled_channel_reads_credentials_from_env(real_cfg):
    env = {'LARK_APP_ID': 'cli_a', 'LARK_APP_SECRET': 'sec', 'LARK_CHAT_ID': 'oc_1'}
    im_type, resolved = v0760.load_enabled_channel_credentials(real_cfg, environ=env)
    assert im_type == real_cfg['im']['default'] == 'lark_app'
    assert resolved['app_id'] == 'cli_a'
    assert resolved['app_secret'] == 'sec'
    assert resolved['chat_id'] == 'oc_1'


@pytest.mark.parametrize('missing', ['LARK_APP_ID', 'LARK_APP_SECRET', 'LARK_CHAT_ID'])
def test_missing_env_credential_fails_fast(real_cfg, missing):
    env = {'LARK_APP_ID': 'cli_a', 'LARK_APP_SECRET': 'sec', 'LARK_CHAT_ID': 'oc_1'}
    env.pop(missing)
    with pytest.raises(v0760.CredentialError) as ei:
        v0760.load_enabled_channel_credentials(real_cfg, environ=env)
    assert missing in str(ei.value)


def test_placeholder_credential_value_rejected(real_cfg):
    env = {'LARK_APP_ID': '<替换>', 'LARK_APP_SECRET': 'sec', 'LARK_CHAT_ID': 'oc_1'}
    with pytest.raises(v0760.CredentialError):
        v0760.load_enabled_channel_credentials(real_cfg, environ=env)


def test_config_enabled_channel_env_names_one_to_one(real_cfg):
    channel = real_cfg['im'][real_cfg['im']['default']]
    found = {}
    for key, val in channel.items():
        m = v0760._ENV_PLACEHOLDER_RE.match(str(val))
        if m:
            found[key] = m.group(1)
    assert found == {
        'app_id': 'LARK_APP_ID',
        'app_secret': 'LARK_APP_SECRET',
        'chat_id': 'LARK_CHAT_ID',
    }
    assert real_cfg['reverse_alert']['webhook'] == '<从环境变量 ALERT_REVERSE_WEBHOOK 读取>'


# ------------------------------------------------------------------ heartbeat
def test_write_heartbeat_success_and_failure(tmp_path):
    hb = tmp_path / 'hb' / 'heartbeat.json'
    data = v0760.write_heartbeat(str(hb), False, error='boom', now=1000)
    assert data['last_success_at'] is None
    assert data['last_attempt_at']
    assert data['consecutive_failures'] == 1
    assert data['last_error'] == 'boom'
    assert data['alerts_sent'] == 0
    assert json.loads(hb.read_text(encoding='utf-8'))['consecutive_failures'] == 1

    data = v0760.write_heartbeat(str(hb), False, error='boom2', now=1005)
    assert data['consecutive_failures'] == 2

    data = v0760.write_heartbeat(str(hb), True, alerts_sent_delta=3, now=1010)
    assert data['consecutive_failures'] == 0
    assert data['last_success_at']
    assert data['alerts_sent'] == 3
    assert 'last_error' not in data


def test_heartbeat_path_env_override(monkeypatch, tmp_path):
    target = tmp_path / 'x.json'
    monkeypatch.setenv('ALERT_HEARTBEAT_PATH', str(target))
    assert v0760.resolve_heartbeat_path() == str(target)
    assert camh.resolve_heartbeat_path() == str(target)
    assert v0760.resolve_heartbeat_path(str(tmp_path / 'arg.json')) == str(tmp_path / 'arg.json')


def test_heartbeat_path_default_from_topology(monkeypatch):
    monkeypatch.delenv('ALERT_HEARTBEAT_PATH', raising=False)
    path = v0760.resolve_heartbeat_path()
    assert path.replace('\\', '/').endswith('/production/alert_monitor_heartbeat.json')


def test_main_check_now_missing_creds_writes_failure_heartbeat(monkeypatch, tmp_path):
    hb = tmp_path / 'heartbeat.json'
    log = tmp_path / 'monitor.log'
    called = {'run': False}
    monkeypatch.delenv('LARK_APP_ID', raising=False)
    monkeypatch.delenv('LARK_APP_SECRET', raising=False)
    monkeypatch.delenv('LARK_CHAT_ID', raising=False)
    monkeypatch.setattr(v0760, 'run_once_v0760',
                        lambda *a, **k: called.__setitem__('run', True))
    monkeypatch.setattr(sys, 'argv', [
        'alert_monitor_v0760.py', '--config', str(TOOLS_DIR / 'alert_monitor_config.json'),
        '--log-file', str(log), '--heartbeat-path', str(hb), '--check-now',
    ])
    rc = v0760.main()
    assert rc == 2
    assert called['run'] is False
    data = json.loads(hb.read_text(encoding='utf-8'))
    assert data['consecutive_failures'] == 1
    assert data['last_success_at'] is None
    assert 'LARK_APP_ID' in data['last_error']


def test_main_check_now_success_writes_heartbeat(monkeypatch, tmp_path):
    hb = tmp_path / 'heartbeat.json'
    log = tmp_path / 'monitor.log'
    monkeypatch.setenv('LARK_APP_ID', 'a')
    monkeypatch.setenv('LARK_APP_SECRET', 'b')
    monkeypatch.setenv('LARK_CHAT_ID', 'c')
    # 预置失败历史
    v0760.write_heartbeat(str(hb), False, error='old')

    def fake_run_once(cfg, state_path, force=False):
        v0760.LAST_RUN_ALERTS_SENT = 2
        return 1

    monkeypatch.setattr(v0760, 'run_once_v0760', fake_run_once)
    monkeypatch.setattr(sys, 'argv', [
        'alert_monitor_v0760.py', '--config', str(TOOLS_DIR / 'alert_monitor_config.json'),
        '--log-file', str(log), '--heartbeat-path', str(hb), '--check-now',
    ])
    assert v0760.main() == 1
    data = json.loads(hb.read_text(encoding='utf-8'))
    assert data['consecutive_failures'] == 0
    assert data['last_success_at']
    assert data['alerts_sent'] == 2


def test_alert_interval_comes_from_config_only(real_cfg):
    cfg = {'alert': {'interval_sec': 120}}
    assert v0760.alert_interval_sec(cfg) == 120
    with pytest.raises(ValueError):
        v0760.alert_interval_sec({'alert': {}})


# -------------------------------------------------------------------- reverse
def test_heartbeat_stale_threshold_is_twice_alert_interval(real_cfg):
    assert camh.heartbeat_stale_sec(real_cfg) == 2 * real_cfg['alert']['interval_sec']
    assert camh.heartbeat_stale_sec({'alert': {'interval_sec': 120}}) == 240


def test_check_heartbeat_fresh(tmp_path):
    hb = tmp_path / 'hb.json'
    now = datetime(2026, 12, 17, 12, 0, 0, tzinfo=timezone.utc).timestamp()
    assert camh.check_heartbeat_fresh(str(hb), now, 600)[0] is False
    v0760.write_heartbeat(str(hb), True, now=now - 599)
    ok, msg = camh.check_heartbeat_fresh(str(hb), now, 600)
    assert ok is True, msg
    v0760.write_heartbeat(str(hb), True, now=now - 601)
    ok, msg = camh.check_heartbeat_fresh(str(hb), now, 600)
    assert ok is False
    assert '602' in msg or '601' in msg


def test_check_heartbeat_fresh_never_succeeded(tmp_path):
    hb = tmp_path / 'hb.json'
    v0760.write_heartbeat(str(hb), False, error='cred')
    ok, msg = camh.check_heartbeat_fresh(str(hb), 1000, 600)
    assert ok is False and 'last_success_at' in msg


def test_check_heartbeat_present_uses_stale_sec(tmp_path):
    """回归: HEARTBEAT_STALE_SEC 未定义导致 Check 3 抛 NameError。"""
    now_dt = datetime.now()
    now = now_dt.timestamp()
    log = tmp_path / 'monitor.log'
    recent = (now_dt - timedelta(seconds=30)).strftime('%Y-%m-%d %H:%M:%S')
    log.write_text(f'[{recent}] [HEARTBEAT-V00786F] alive\n', encoding='utf-8')
    ok, msg = camh.check_heartbeat_present(str(log), now, 180)
    assert ok is True, msg

    old = (now_dt - timedelta(seconds=700)).strftime('%Y-%m-%d %H:%M:%S')
    log.write_text(f'[{old}] [HEARTBEAT-V00786F] alive\n', encoding='utf-8')
    ok, msg = camh.check_heartbeat_present(str(log), now, 180)
    assert ok is False and '180' in msg


def test_reverse_alert_uses_independent_webhook(monkeypatch, tmp_path):
    seen = {}

    def fake_send_feishu(webhook, title, content, secret='', at_all=False):
        seen.update(webhook=webhook, title=title, secret=secret)
        return True, 'ok'

    monkeypatch.setattr(alert_monitor, 'send_feishu', fake_send_feishu)
    env = {'ALERT_REVERSE_WEBHOOK': 'https://open.feishu.cn/hook/independent', 'ALERT_REVERSE_SECRET': 's1'}
    ok = camh.send_reverse_alert(str(tmp_path / 'cfg.json'), 'T', 'C', environ=env)
    assert ok is True
    assert seen['webhook'] == 'https://open.feishu.cn/hook/independent'
    assert seen['secret'] == 's1'


def test_reverse_alert_fails_without_independent_channel(monkeypatch, tmp_path):
    cfg = tmp_path / 'cfg.json'
    cfg.write_text(json.dumps({'im': {'default': 'lark_app'}}), encoding='utf-8')
    ok = camh.send_reverse_alert(str(cfg), 'T', 'C', environ={})
    assert ok is False


# ------------------------------------------------------------ health-check.sh
def test_health_check_uses_topology_and_checks_control_plane():
    text = (REPO_ROOT / 'scripts' / 'health-check.sh').read_text(encoding='utf-8')
    assert 'tools.lib.deploy_topology' in text
    assert 'topology_control_plane_tsv' in text
    assert 'check_control_plane' in text
    assert 'server-prod.toml' not in text
    assert 'get_config' not in text
    assert '/opt/app' not in text


def test_prometheus_rules_cover_heartbeat_and_control_plane():
    text = (REPO_ROOT / 'config' / 'monitoring' / 'prometheus-alerts.yml').read_text(encoding='utf-8')
    for name in ('AlertMonitorHeartbeatStale', 'ControlPlaneDown', 'CoreServiceDown', 'LogServiceDown'):
        assert name in text
    assert '172.20.59.7' not in text


def test_task_register_assets_reference_current_paths():
    ps1 = (TOOLS_DIR / 'alert_task_register.ps1').read_text(encoding='utf-8')
    assert 'alert_monitor_v0760.bat' in ps1
    assert 'check_alert_monitor_health.py' in ps1
    assert 'alert_monitor_heartbeat.json' in ps1
    bat = (TOOLS_DIR / 'alert_monitor_v0760.bat').read_text(encoding='utf-8')
    assert '--heartbeat-path' in bat
    assert 'worktrees\\release-prep' not in bat
    xml = (TOOLS_DIR / 'alert_task_register.xml').read_text(encoding='utf-16')
    assert 'alert_monitor_v0760.bat' in xml
    assert 'D:\\filework\\excel-to-diagram\\tools' in xml
    reverse_xml = (TOOLS_DIR / 'alert_task_register.reverse.xml').read_text(encoding='utf-16')
    assert 'check_alert_monitor_health.py' in reverse_xml
