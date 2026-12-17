"""yonaa_exec.py - 通用 yonaa 远端执行客户端

封装:
  - 限流 (sleep_between 1.2s, 适配 20 req/s 限制)
  - 跨小时 token 重试 (current + previous 2 hours)
  - 错误分类 (403=auth / 0=network / 429=rate / 4xx=logic / 5xx=server)
  - 自动 secret 探测 (env > config > fallback)
  - 简单 retry (transient 错误重试 2 次)

API:
  yexec(cmd, port=None, secret=None, timeout=60) -> dict       # 默认端口 = 拓扑 staging core_service
  yupload(local_path, remote_path, port=None, secret=None) -> dict
  yuploaderun(local_path, remote_path='/tmp/agent.py', port=None) -> dict
  sleep_between() -> None

环境事实（host / 端口）来自 tools/config/deploy_topology.yaml；
secret 只从环境变量注入（12-Factor），仓库不保存明文。

用法:
  from tools.yonaa_exec import yexec, yuploaderun
  r = yexec('ls -la /opt/app/staging')
  print(r['stdout'])

  r = yuploaderun('./my_health_check.py')
  print(r['stdout'])
"""
import hashlib
import http.client
import os
import sys
import time
import urllib.parse

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

_TARGET_CACHE = {}


def _target(env='production'):
    """经统一加载器读取环境拓扑（按环境缓存）。"""
    t = _TARGET_CACHE.get(env)
    if t is None:
        from tools.lib.deploy_topology import DeployTarget
        t = DeployTarget.from_name(env)
        _TARGET_CACHE[env] = t
    return t


def _service(env, name):
    svc = _target(env).service(name)
    if not isinstance(svc, dict) or 'port' not in svc:
        raise KeyError(f"deploy_topology[{env}].services 缺少 {name}.port")
    return svc


def _port(env, name):
    return int(_service(env, name)['port'])


# 环境事实唯一真源 = tools/config/deploy_topology.yaml
HOST = _target('production').host or _target('staging').host

# 已知端口 (按用途，全部由拓扑派生)
KNOWN_PORTS = {
    'observability': _port('production', 'observability_service'),
    'core_prod':     _port('production', 'core_service'),
    'core_staging':  _port('staging', 'core_service'),
    'log_prod':      _port('production', 'log_service'),
    'log_staging':   _port('staging', 'log_service'),
    'frontend':      _port('production', 'unified'),
    'backend':       _port('production', 'backend'),
}

# secret alias → 环境变量候选（12-Factor: 仓库不保存明文密钥）
_SECRET_ENV_CANDIDATES = {
    'prod_write':  ('YONAA_PROD_WRITE_SECRET', 'CORE_SERVICE_SECRET', 'YONAA_SECRET', 'PROD_GW_SECRET'),
    'prod_admin':  ('YONAA_PROD_ADMIN_SECRET', 'CORE_SERVICE_SECRET', 'YONAA_SECRET', 'PROD_GW_SECRET'),
    'prod_read':   ('YONAA_PROD_READ_SECRET', 'CORE_SERVICE_SECRET', 'YONAA_SECRET', 'PROD_GW_SECRET'),
    'prod_single': ('YONAA_PROD_SECRET', 'CORE_SERVICE_SECRET', 'YONAA_SECRET', 'PROD_GW_SECRET'),
    'infra':       ('YONAA_INFRA_SECRET', 'CORE_SERVICE_SECRET', 'YONAA_SECRET'),
    'staging':     ('YONAA_STAGING_SECRET', 'STAGING_CORE_SECRET', 'CORE_SERVICE_SECRET',
                    'YONAA_SECRET', 'STAGING_GW_SECRET'),
}


class _SecretAliasMap(dict):
    """alias → secret 解析映射：取值时从环境变量注入，缺失即报错（不回落明文）。"""

    def __init__(self):
        super().__init__({k: k for k in _SECRET_ENV_CANDIDATES})

    def __getitem__(self, alias):
        candidates = _SECRET_ENV_CANDIDATES.get(alias)
        if candidates is None:
            raise KeyError(alias)
        for env_name in candidates:
            v = (os.environ.get(env_name) or '').strip()
            if v:
                return v
        raise KeyError(
            f"secret alias '{alias}' 需要环境变量注入（候选: {', '.join(candidates)}）；"
            "仓库禁止明文密钥，请在运行环境设置后重试")


KNOWN_SECRETS = _SecretAliasMap()


def _gen_tokens(secret, count=3):
    """生成跨小时 token 列表: 当前 + 前 N-1 小时"""
    now = int(time.time())
    tokens = []
    for off in range(count):
        h = (now - off * 3600) // 3600
        tokens.append(hashlib.sha256(f"{secret}:{h}".encode()).hexdigest()[:16])
    return tokens


def _http_get(host, port, path, timeout):
    """底层 HTTP GET"""
    conn = http.client.HTTPConnection(host, port, timeout=timeout+5)
    try:
        conn.request('GET', path)
        resp = conn.getresponse()
        body = resp.read().decode('utf-8', errors='replace')
        return resp.status, body
    except Exception as e:
        return 0, str(e)
    finally:
        conn.close()


def _http_post(host, port, path, data, content_type='application/octet-stream', timeout=60):
    """底层 HTTP POST"""
    conn = http.client.HTTPConnection(host, port, timeout=timeout+5)
    try:
        conn.request('POST', path, body=data, headers={'Content-Type': content_type})
        resp = conn.getresponse()
        body = resp.read().decode('utf-8', errors='replace')
        return resp.status, body
    except Exception as e:
        return 0, str(e)
    finally:
        conn.close()


def _classify_error(status, body):
    """错误分类 (统一返回 dict)"""
    if status == 200:
        return None  # 无错误
    if status == 0:
        return {'error_class': 'network', 'reason': body[:200]}
    if status == 403:
        return {'error_class': 'auth', 'reason': 'token 全部 403, 检查 secret/小时窗口'}
    if status == 429:
        return {'error_class': 'rate_limit', 'reason': '触发限流, sleep 2s 后重试'}
    if 400 <= status < 500:
        return {'error_class': 'logic', 'status': status, 'reason': body[:200]}
    if 500 <= status < 600:
        return {'error_class': 'server', 'status': status, 'reason': body[:200]}
    return {'error_class': 'unknown', 'status': status, 'reason': body[:200]}


def _resolve_secret(secret):
    """解析 secret: None → env 注入; alias → env 注入（缺失即 KeyError）; 否则按运行时传入值。"""
    if secret is None:
        for env_name in ('YONAA_SECRET', 'CORE_SERVICE_SECRET'):
            v = (os.environ.get(env_name) or '').strip()
            if v:
                return v
        return KNOWN_SECRETS['prod_write']
    if secret in _SECRET_ENV_CANDIDATES:
        return KNOWN_SECRETS[secret]
    return secret  # 调用方运行时传入的显式值


def sleep_between(sec=None):
    """限流: 默认 1.2s 间隔 (兼容 20 req/s)"""
    if sec is None:
        sec = 1.2
    time.sleep(sec)


def yexec(cmd, port=KNOWN_PORTS['core_staging'], secret=None, timeout=60, retries=2, bg=False):
    """GET /api/exec?cmd=...&token=...

    Args:
        cmd: 要执行的命令 (不要 'cd X &&', 应该用 'bash -c "cd X && ..."')
        port: 端口 (默认取拓扑 staging core_service)
        secret: secret 字符串 / alias / None (None 时从环境变量注入)
        timeout: 命令超时 (秒, max 120)
        retries: 重试次数 (transient 错误: 429 / network)
        bg: 后台跑 (返回 Popen pid, 不等结果; 启服务用)

    Returns:
        dict: {'cmd': str, 'exit_code': int, 'stdout': str, 'stderr': str, 'elapsed_ms': float, ...}
        失败: {'error': True, 'error_class': str, 'reason': str, ...}
        bg=True: {'mode': 'background', 'cmd': str, 'pid': int, ...}
    """
    secret = _resolve_secret(secret)
    last_err = None
    for attempt in range(retries):
        for tk in _gen_tokens(secret):
            params = urllib.parse.urlencode({
                'cmd': cmd, 'timeout': str(timeout), 'token': tk,
                'bg': '1' if bg else '0',
            })
            status, body = _http_get(HOST, port, f'/api/exec?{params}', timeout=timeout + 10)
            if status == 200:
                try:
                    import json
                    return json.loads(body)
                except Exception:
                    return {'raw': body, 'stdout': body, 'stderr': '', 'exit_code': 0}
            err = _classify_error(status, body)
            last_err = err or {'error_class': 'http', 'status': status, 'body': body[:200]}
            if status == 403:
                continue  # 试下一个 token
            if status == 429:
                time.sleep(2.0)  # rate limited
                break  # 重试整个 attempt
            if status == 0:
                break  # network 错, 重试整个 attempt
            # 4xx/5xx 立即返回 (非 transient)
            return {'error': True, **err}
        time.sleep(1.0)  # 跨 attempt 间隔
    return {'error': True, **last_err}


def yupload(local_path, remote_path, port=KNOWN_PORTS['core_staging'], secret=None, timeout=120):
    """POST /api/upload?path=...&token=...

    Args:
        local_path: 本地文件路径
        remote_path: 远端路径 (受 ALLOWED_DIRS 限制)
        port: 端口 (默认取拓扑 staging core_service)
        secret: secret 字符串 / alias / None (None 时从环境变量注入)
        timeout: 超时

    Returns:
        dict: 成功 {'action': 'uploaded', 'path': str, 'size': int, 'md5': str, ...}
        失败: {'error': True, ...}
    """
    secret = _resolve_secret(secret)
    if not os.path.exists(local_path):
        return {'error': True, 'error_class': 'local', 'reason': f'file not found: {local_path}'}
    with open(local_path, 'rb') as f:
        data = f.read()
    for tk in _gen_tokens(secret):
        url = f'/api/upload?path={urllib.parse.quote(remote_path, safe="")}&token={tk}'
        status, body = _http_post(HOST, port, url, data, timeout=timeout)
        if status == 200:
            try:
                import json
                return json.loads(body)
            except Exception:
                return {'ok': True, 'raw': body}
        if status == 403:
            continue
        err = _classify_error(status, body)
        if err:
            return {'error': True, **err}
    return {'error': True, 'error_class': 'auth', 'reason': 'all tokens 403'}


def yuploaderun(local_path, remote_path='/tmp/agent.py', port=KNOWN_PORTS['core_staging'], secret=None, cleanup=True):
    """上传脚本 + 执行 + 清理 (一步到位)

    Returns:
        dict: yuploaderun 的执行结果 (含 stdout/stderr)
    """
    up = yupload(local_path, remote_path, port=port, secret=secret)
    if up.get('error'):
        return up
    # [P9] staging/prod 统一使用 /usr/local/bin/python3 wrapper (2026-09-30)
    cmd = f'python3 {remote_path}'
    if cleanup:
        cmd += f'; rm -f {remote_path}'
    return yexec(cmd, port=port, secret=secret, timeout=120)


# ============== 便捷入口 ==============

if __name__ == '__main__':
    if len(sys.argv) < 2:
        print('Usage:')
        print('  python tools/yonaa_exec.py exec <cmd> [port] [secret_alias]')
        print('  python tools/yonaa_exec.py upload <local> <remote> [port]')
        print('  python tools/yonaa_exec.py probe <port>')
        sys.exit(1)
    op = sys.argv[1]
    if op == 'exec':
        cmd = sys.argv[2]
        port = int(sys.argv[3]) if len(sys.argv) > 3 else KNOWN_PORTS['core_staging']
        secret = sys.argv[4] if len(sys.argv) > 4 else None
        print(yexec(cmd, port=port, secret=secret))
    elif op == 'upload':
        local, remote = sys.argv[2], sys.argv[3]
        port = int(sys.argv[4]) if len(sys.argv) > 4 else KNOWN_PORTS['core_staging']
        print(yupload(local, remote, port=port))
    elif op == 'probe':
        port = int(sys.argv[2])
        status, body = _http_get(HOST, port, '/api', timeout=5)
        print(f'GET /api → {status} {body[:500]}')
    else:
        print(f'Unknown op: {op}')
        sys.exit(1)
