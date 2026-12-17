"""A6 守卫：禁止明文 secret / 硬编码环境 IP/端口 与过期文档回潮。

扫描唯一入口 = tools/validate_deploy_topology.py --scan-all（scan_repo）。
"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOOLS_DIR = ROOT / 'tools'
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from validate_deploy_topology import scan_repo  # noqa: E402


def test_scan_all_zero_hits():
    files, hits = scan_repo(ROOT)
    assert hits == [], f'扫描发现硬编码/明文凭据: {hits}'
    assert len(files) >= 6, f'扫描目标过少: {files}'


def test_scan_all_cli_exit_zero():
    r = subprocess.run(
        [sys.executable, str(TOOLS_DIR / 'validate_deploy_topology.py'), '--scan-all', '--json'],
        cwd=str(ROOT), capture_output=True, text=True, encoding='utf-8',
    )
    assert r.returncode == 0, r.stdout + r.stderr
    payload = json.loads(r.stdout)
    assert payload['hit_count'] == 0
    assert payload['hits'] == []


def test_env_example_only_change_me_placeholders():
    text = (ROOT / '.env.example').read_text(encoding='utf-8')
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith('#') or '=' not in s:
            continue
        key, value = s.split('=', 1)
        if any(tag in key for tag in ('SECRET', 'TOKEN', 'API_KEY')):
            assert value.strip().startswith('CHANGE_ME'), f'{key} 不是 CHANGE_ME 占位'


def test_legacy_deprecated_markers_present():
    assert 'DEPRECATED' in (ROOT / 'config' / 'environment' / 'server-prod.toml').read_text(encoding='utf-8')
    assert 'DEPRECATED' in (ROOT / 'docs' / 'OPS_MANUAL.md').read_text(encoding='utf-8')
    assert 'DEPRECATED' in (ROOT / 'scripts' / 'README.md').read_text(encoding='utf-8')
    assert 'DEPRECATED' in (ROOT / 'docs' / 'AGENT_INFRA.md').read_text(encoding='utf-8')
    rule = ROOT / '.trae' / 'rules' / 'scenarios' / '2-deploy' / 'release-sync-workflow.md'
    assert 'DEPRECATED' in rule.read_text(encoding='utf-8')


def test_scanner_detects_injected_secret_and_ip(tmp_path):
    """扫描器必须能识别真实命中（防止空扫描假通过）。"""
    from validate_deploy_topology import _scan_text
    bad = tmp_path / 'bad.py'
    text = (
        'SECRET = "v007.35-infra"\n'
        'HOST = "172.20.59.7"\n'
        'PORT = 3011\n'
        'url = "http://example.com:8081"\n'
    )
    hits = _scan_text(bad, 'bad.py', text)
    rules = {h['rule'] for h in hits}
    assert {'plaintext_secret', 'hardcoded_ip', 'hardcoded_port'} <= rules
