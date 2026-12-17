"""remote_capability_probe.py - 一键扫描 yonaa 远端能力图谱

输出 (30 秒内完成):
  - 所有已知端口可达性 (TCP + HTTP)
  - 每个端口可用的 secret (枚举 KNOWN_SECRETS 全部候选)
  - 远端服务信息 (name/version/uptime/endpoints)
  - exec 白名单 + allowed_dirs (远端 live data)
  - upload 端点 (multipart test)

用法:
  python tools/remote_capability_probe.py            # 全量
  python tools/remote_capability_probe.py --quick   # 只 TCP 探活
"""
import hashlib
import http.client
import json
import os
import ssl
import sys
import time

# [V007.55] 强制 UTF-8 stdout (Windows PowerShell 默认 GBK 会让符号输出报错)
try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass
import urllib.parse

# 让脚本能从 tools/ 目录 import yonaa_exec
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import yonaa_exec as _ye  # noqa: E402
from yonaa_exec import (  # noqa: E402
    KNOWN_PORTS, KNOWN_SECRETS, _gen_tokens, _http_get, _http_post, _classify_error,
    yexec,  # [V007.55] --check-log-service 用
)


_TARGET_CACHE = {}


def _target(env):
    """经统一加载器读取环境拓扑（按环境缓存）。"""
    t = _TARGET_CACHE.get(env)
    if t is None:
        try:
            from lib.deploy_topology import DeployTarget
        except ImportError:
            from tools.lib.deploy_topology import DeployTarget
        t = DeployTarget.from_name(env)
        _TARGET_CACHE[env] = t
    return t


def _host():
    return _ye.HOST


def _build_health_paths():
    """端口 → health path，全部由 deploy_topology 派生。"""
    paths = {}
    for env in ('production', 'staging'):
        t = _target(env)
        for svc in (t.control_plane_services() or {}).values():
            if isinstance(svc, dict) and 'port' in svc:
                paths[int(svc['port'])] = svc.get('health_path') or '/api'
        for name in ('backend', 'unified'):
            svc = t.service(name)
            if isinstance(svc, dict) and 'port' in svc:
                paths[int(svc['port'])] = svc.get('health_path') or '/api'
    return paths

# exec 白名单 (来自 tools/core_service.py L78-90)
EXEC_WHITELIST = {
    "ls", "cat", "head", "tail", "wc", "find", "grep", "du", "df",
    "ps", "top", "ss", "netstat", "curl", "wget",
    "systemctl", "journalctl", "dmesg", "iostat", "free",
    "echo", "date", "whoami", "id", "uname", "hostname",
    "chmod", "chown", "mkdir", "cp", "mv", "ln", "touch",
    "python3", "python", "pip3", "pip",
    "md5sum", "sha256sum",
    "pkill", "kill", "killall", "pgrep",
    "bash", "sh", "unzip", "tar", "nohup",
    "sed", "awk", "sort", "uniq",
    "test", "true", "false", "sleep",
}


def _build_port_schemes():
    """端口 → scheme，全部由 deploy_topology 派生 (prod core_service 为 https)。"""
    schemes = {}
    for env in ('production', 'staging'):
        t = _target(env)
        for svc in (t.control_plane_services() or {}).values():
            if isinstance(svc, dict) and 'port' in svc:
                scheme = svc.get('scheme') or ('https' if svc.get('self_signed') else 'http')
                schemes[int(svc['port'])] = scheme
        for name in ('backend', 'unified'):
            svc = t.service(name)
            if isinstance(svc, dict) and 'port' in svc:
                scheme = svc.get('scheme') or ('https' if svc.get('self_signed') else 'http')
                schemes[int(svc['port'])] = scheme
    return schemes


# [V007.55] 每个端口的 health-check 路径（由拓扑派生；无 health_path 的服务默认 /api）
PORT_HEALTH_PATHS = _build_health_paths()
PORT_SCHEMES = _build_port_schemes()


def _probe_get(port, path, timeout):
    """按拓扑 scheme 发 GET；HTTPS 自签证书跳过校验。"""
    if PORT_SCHEMES.get(port, 'http') == 'https':
        conn = http.client.HTTPSConnection(
            _host(), port, timeout=timeout + 5, context=ssl._create_unverified_context())
        try:
            conn.request('GET', path)
            resp = conn.getresponse()
            return resp.status, resp.read().decode('utf-8', errors='replace')
        except Exception as e:
            return 0, str(e)
        finally:
            conn.close()
    return _http_get(_host(), port, path, timeout)


def _probe_post(port, path, data, timeout):
    """按拓扑 scheme 发 POST；HTTPS 自签证书跳过校验。"""
    if PORT_SCHEMES.get(port, 'http') == 'https':
        conn = http.client.HTTPSConnection(
            _host(), port, timeout=timeout + 5, context=ssl._create_unverified_context())
        try:
            conn.request('POST', path, body=data, headers={'Content-Type': 'application/octet-stream'})
            resp = conn.getresponse()
            return resp.status, resp.read().decode('utf-8', errors='replace')
        except Exception as e:
            return 0, str(e)
        finally:
            conn.close()
    return _http_post(_host(), port, path, data, timeout=timeout)


def probe_port(port, label):
    """TCP + GET {health_path} 健康检查
    [V007.55] 不同端口用不同路径, 避免 backend(Flask) 404→500 误判
    """
    path = PORT_HEALTH_PATHS.get(port, '/api')
    try:
        if PORT_SCHEMES.get(port, 'http') == 'https':
            conn = http.client.HTTPSConnection(
                _host(), port, timeout=5, context=ssl._create_unverified_context())
        else:
            conn = http.client.HTTPConnection(_host(), port, timeout=5)
        conn.request('GET', path)
        resp = conn.getresponse()
        body = resp.read().decode('utf-8', errors='replace')
        conn.close()
        return {'reachable': True, 'status': resp.status, 'body': body[:500], 'path': path}
    except Exception as e:
        return {'reachable': False, 'reason': str(e)[:100], 'path': path}


def find_working_secret(port, test_cmd='echo YONAA_PROBE_OK'):
    """枚举 KNOWN_SECRETS + env, 找能用的"""
    candidates = []
    # env 优先
    for env_name in ('YONAA_SECRET', 'CORE_SERVICE_SECRET'):
        v = os.environ.get(env_name)
        if v:
            candidates.append(('env:'+env_name, v))
    # 已知 secret alias（解析时从环境变量注入，缺失则跳过）
    for alias in list(KNOWN_SECRETS.keys()):
        try:
            sec = KNOWN_SECRETS[alias]
        except KeyError:
            continue
        candidates.append((alias, sec))

    for alias, sec in candidates:
        for tk in _gen_tokens(sec, count=2):
            try:
                params = urllib.parse.urlencode({'cmd': test_cmd, 'timeout': '10', 'token': tk})
                status, body = _probe_get(port, f'/api/exec?{params}', timeout=10)
                if status == 200:
                    try:
                        data = json.loads(body)
                        if data.get('stdout', '').strip() == 'YONAA_PROBE_OK':
                            return alias, sec
                    except Exception:
                        pass
            except Exception:
                pass
    return None, None


def probe_exec_whitelist(port, secret):
    """通过 /api/exec 探活远端白名单实际支持情况 (本机白名单 + 服务端)"""
    # 我们只探测: 服务端是否真的接受这些命令 (本机白名单已知)
    # 用一个无害命令测试 3 个代表性命令
    test_cmds = [
        ('ls_test', 'ls /tmp | head -1'),
        ('python3_test', 'python3 -c "print(1)"'),
        ('bash_test', 'bash -c "echo bash_works"'),
        ('cd_test', 'cd /tmp; pwd'),  # 已知 cd 不在白名单
    ]
    results = []
    for label, cmd in test_cmds:
        params = urllib.parse.urlencode({'cmd': cmd, 'timeout': '5', 'token': _gen_tokens(secret)[0]})
        status, body = _probe_get(port, f'/api/exec?{params}', timeout=10)
        if status == 200:
            try:
                data = json.loads(body)
                ok = data.get('exit_code') == 0
                results.append((label, 'OK' if ok else 'FAIL', data.get('stdout', '')[:30]))
            except Exception:
                results.append((label, '?', body[:30]))
        else:
            err = _classify_error(status, body)
            results.append((label, 'FAIL', err.get('error_class', '?') if err else '?'))
    return results


def probe_upload(port, secret):
    """测试 /api/upload 与 /api/upload_multi 端点"""
    # 创建测试文件
    test_path = os.path.join(os.environ.get('TEMP', 'C:\\Windows\\Temp'), 'yonaa_probe.txt')
    with open(test_path, 'w') as f:
        f.write('yonaa_capability_probe\n')
    try:
        with open(test_path, 'rb') as f:
            data = f.read()
        # /api/upload (octet-stream)
        for ep in ['/api/upload', '/api/upload_multi']:
            for tk in _gen_tokens(secret):
                sep = '?' if '?' not in ep else '&'
                url = f'{ep}{sep}path=%2Ftmp%2Fyonaa_probe.txt&token={tk}'
                if ep == '/api/upload_multi':
                    # multipart 协议, 这里只测端点存在性
                    status, body = _probe_get(port, url, timeout=5)
                else:
                    status, body = _probe_post(port, url, data, timeout=10)
                if status in (200, 400):  # 400 也算端点存在 (参数问题)
                    return ep, status, body[:200]
        return None, 0, 'no upload endpoint'
    finally:
        try: os.remove(test_path)
        except: pass


def main():
    quick = '--quick' in sys.argv
    print('='*70)
    print(f'yonaa 远端能力扫描 → {_host()}')
    print(f'已知端口: {len(KNOWN_PORTS)} | 已知 secret: {len(KNOWN_SECRETS)}')
    print('='*70)

    # Step 1: 端口 TCP 探活
    print('\n[1] 端口探活 (TCP + GET /api)')
    port_results = {}
    for label, port in KNOWN_PORTS.items():
        r = probe_port(port, label)
        port_results[label] = r
        status = 'OK' if r['reachable'] else 'FAIL'
        info = ''
        if r['reachable']:
            try:
                data = json.loads(r['body'])
                info = f'{data.get("service", "?")} v{data.get("version", "?")} ' \
                       f'uptime={data.get("uptime_sec", "?")}s ' \
                       f'ports={data.get("port", "?")} ' \
                       f'eps={data.get("endpoints", "?")}'
            except Exception:
                info = r['body'][:80]
        else:
            info = r['reason'][:80]
        print(f'  [{status}] {label:20s} port={port:5d} → {info}')

    # Step 2: 每个可达的 core_service 端口找 working secret
    if not quick:
        print('\n[2] core_service 端口找 working secret (枚举 KNOWN_SECRETS + env)')
        for label, port in KNOWN_PORTS.items():
            if 'core' not in label:
                continue
            r = port_results.get(label, {})
            if not r.get('reachable'):
                print(f'  [SKIP] {label}: 不可达')
                continue
            alias, secret = find_working_secret(port)
            if alias:
                print(f'  [OK] {label} port={port} → secret={alias} ({secret[:8]}...)')
                # 探测白名单实际工作
                wl = probe_exec_whitelist(port, secret)
                print(f'      白名单实测:')
                for wlabel, wstatus, winfo in wl:
                    print(f'        [{wstatus}] {wlabel:18s} → {winfo}')
                # 探测 upload 端点
                ep, ustatus, ubody = probe_upload(port, secret)
                if ep:
                    print(f'      upload 端点: {ep} → {ustatus}')
                else:
                    print(f'      upload 端点: 未发现 ({ubody})')
            else:
                print(f'  [FAIL] {label} port={port} → 无有效 secret (试了 {len(KNOWN_SECRETS)} 个)')

    # Step 3: 总结建议
    print('\n[3] 总结 / 推荐用法')
    prod_ok = port_results.get('core_prod', {}).get('reachable')
    staging_ok = port_results.get('core_staging', {}).get('reachable')
    obs_ok = port_results.get('observability', {}).get('reachable')
    print(f'  prod core_service ({KNOWN_PORTS["core_prod"]}): {"OK" if prod_ok else "FAIL"}')
    print(f'  staging core_service ({KNOWN_PORTS["core_staging"]}): {"OK" if staging_ok else "FAIL"}')
    print(f'  observability ({KNOWN_PORTS["observability"]}): {"OK" if obs_ok else "FAIL"}')
    print()
    if staging_ok:
        print(f'  → 推荐 staging 操作: yexec(cmd, port={KNOWN_PORTS["core_staging"]}, secret=None)')
    if prod_ok:
        print(f'  → 推荐 prod 操作:   yexec(cmd, port={KNOWN_PORTS["core_prod"]}, secret=None)')

    print('\n' + '='*70)
    print('本机 EXEC_WHITELIST (来自 tools/core_service.py):')
    print('  ' + ', '.join(sorted(EXEC_WHITELIST)))
    print('='*70)


def check_log_service():
    """[V007.55] 单独检查 prod/staging log_service 状态 (绕开 probe 的 full scan)

    用法: python tools/remote_capability_probe.py --check-log-service
    返回 exit code: 0=全活, 1=部分死, 2=全死
    """
    print('=== [V007.55] log_service 健康检查 ===\n')
    log_ports = [
        (KNOWN_PORTS['log_prod'], 'prod log_service'),
        (KNOWN_PORTS['log_staging'], 'staging log_service'),
    ]
    alive = 0
    dead = 0
    for port, label in log_ports:
        r = probe_port(port, label)
        if r.get('reachable') and 200 <= r.get('status', 0) < 500:
            alive += 1
            print(f'  [OK] {label:25s} port={port:5d} status={r.get("status")} path={r.get("path", "?")}')
        else:
            dead += 1
            reason = r.get('reason') or f'status={r.get("status")}'
            print(f'  [FAIL] {label:25s} port={port:5d} {reason}')

    # 进程检查 (通过 prod core_service 远端)
    print('\n  log_service 进程 (远端):')
    r = yexec('bash -c "ps -ef | grep log_service | grep -v grep || echo NO_PROCESS"',
              port=KNOWN_PORTS['core_prod'], secret=None, timeout=10)
    out = (r.get('stdout') or '').strip()
    if out and 'NO_PROCESS' not in out:
        for line in out.split('\n')[:5]:
            print(f'    {line[:160]}')
    else:
        print('    (无)')

    print(f'\n  总结: {alive} alive / {dead} dead / {alive + dead} total')
    if dead == 0:
        return 0
    elif alive == 0:
        return 2
    else:
        return 1


def check_systemd():
    """[V007.55] 检查 systemd unit 守护状态 (V007.55 新装)

    检查:
      - log_service_prod.service  (prod log_service)
      - log_service_staging.service  (staging log_service)

    用法: python tools/remote_capability_probe.py --check-systemd
    返回 exit code: 0=全活, 1=部分死, 2=全死
    """
    print('=== [V007.55] systemd unit 健康检查 ===\n')
    targets = [
        ('log_service_prod',    'prod log_service',
         KNOWN_PORTS['core_prod'],    KNOWN_PORTS['log_prod']),
        ('log_service_staging', 'staging log_service',
         KNOWN_PORTS['core_staging'], KNOWN_PORTS['log_staging']),
    ]
    active_count = 0
    failed_count = 0
    for unit, label, ctl_port, log_port in targets:
        # 1. systemctl is-active
        r = yexec(f"bash -c 'systemctl is-active {unit}.service 2>&1; echo EXIT=$?'",
                  port=ctl_port, secret=None, timeout=10)
        out = (r.get('stdout') or '').strip()
        is_active = 'active' in out and 'inactive' not in out and 'failed' not in out
        # 2. systemctl is-enabled
        r2 = yexec(f"bash -c 'systemctl is-enabled {unit}.service 2>&1; echo EXIT=$?'",
                   port=ctl_port, secret=None, timeout=10)
        out2 = (r2.get('stdout') or '').strip()
        is_enabled = 'enabled' in out2
        # 3. log_service 端口可达
        r3 = probe_port(log_port, label)
        port_ok = r3.get('reachable') and 200 <= r3.get('status', 0) < 500

        # 输出
        status_icon = 'OK' if (is_active and is_enabled and port_ok) else 'FAIL'
        print(f'  [{status_icon}] {label:25s} unit={unit:25s}')
        print(f'      is-active : {out.splitlines()[0] if out else "?"}')
        print(f'      is-enabled: {out2.splitlines()[0] if out2 else "?"}')
        print(f'      port {log_port:5d}    : {"OK " + str(r3.get("status")) if port_ok else "FAIL " + (r3.get("reason") or "?")}')

        if is_active and is_enabled and port_ok:
            active_count += 1
        else:
            failed_count += 1

    print(f'\n  总结: {active_count} active / {failed_count} failed / {active_count + failed_count} total')
    if failed_count == 0:
        return 0
    elif active_count == 0:
        return 2
    else:
        return 1


def _log_targets():
    return [
        (KNOWN_PORTS['log_prod'], 'prod log_service'),
        (KNOWN_PORTS['log_staging'], 'staging log_service'),
    ]


def _core_targets():
    return [
        (KNOWN_PORTS['core_prod'], 'prod core'),
        (KNOWN_PORTS['core_staging'], 'staging core'),
        (KNOWN_PORTS['observability'], 'observability'),
    ]


def watch_loop(interval_sec):
    """[V007.55] 持续监控模式: 每 N 秒跑一次 probe, 输出变化"""
    import time
    last_state = None
    print(f'[watch] 每 {interval_sec}s 跑一次, Ctrl+C 退出\n')
    while True:
        # 清屏 (ANSI)
        print('\033[2J\033[H', end='')
        print(f'=== yonaa 远端监控 @ {time.strftime("%Y-%m-%d %H:%M:%S")} ===\n')
        # 跑 log_service 检查
        alive_n = 0
        for port, label in _log_targets():
            r = probe_port(port, label)
            ok = r.get('reachable') and 200 <= r.get('status', 0) < 500
            alive_n += int(ok)
            status = f'OK status={r.get("status")}' if ok else f'FAIL {r.get("reason") or "?"}'
            print(f'  {label:25s} port={port:5d} {status}')
        # 跑核心端口
        print()
        for port, label in _core_targets():
            r = probe_port(port, label)
            ok = r.get('reachable') and 200 <= r.get('status', 0) < 500
            status = f'OK status={r.get("status")}' if ok else f'FAIL {r.get("reason") or "?"}'
            print(f'  {label:25s} port={port:5d} {status}')

        print(f'\n  log_service: {alive_n}/2 alive')
        if alive_n < last_state if last_state else False:
            print(f'  [ALERT] log_service 数量下降! {last_state} -> {alive_n}')
        last_state = alive_n
        time.sleep(interval_sec)


def watch_loop_with_auto_restart(interval_sec):
    """[V007.55] 持续监控 + 自动重启 log_service (取代手工 restart)"""
    import time
    import subprocess
    last_alive = 2  # 假设一开始都活
    restart_count = 0
    print(f'[watch+auto-restart] 每 {interval_sec}s 检查, log_service 死后自动 restart, Ctrl+C 退出\n',
          flush=True)
    try:
        while True:
            print('\033[2J\033[H', end='', flush=True)
            print(f'=== yonaa 监控 @ {time.strftime("%Y-%m-%d %H:%M:%S")} '
                  f'(restart_count={restart_count}) ===\n', flush=True)

            # 1. 探活 log_service
            alive_n = 0
            dead_ports = []
            for port, label in _log_targets():
                r = probe_port(port, label)
                ok = r.get('reachable') and 200 <= r.get('status', 0) < 500
                alive_n += int(ok)
                status = f'OK status={r.get("status")}' if ok else f'FAIL {r.get("reason") or "?"}'
                print(f'  {label:25s} port={port:5d} {status}', flush=True)
                if not ok:
                    dead_ports.append(port)

            # 2. 探活核心
            print(flush=True)
            for port, label in _core_targets():
                r = probe_port(port, label)
                ok = r.get('reachable') and 200 <= r.get('status', 0) < 500
                status = f'OK status={r.get("status")}' if ok else f'FAIL {r.get("reason") or "?"}'
                print(f'  {label:25s} port={port:5d} {status}', flush=True)

            # 3. 自动重启 (如果 log_service 死了) - V007.56 改用 systemctl
            if dead_ports:
                print(f'\n  [AUTO] 发现 {len(dead_ports)} 个 log_service 死了, 调 systemctl restart',
                      flush=True)
                # --auto-restart-log 跑在本地 (windows), 通过对应环境的 core_service 远端执行
                port_to_unit = {
                    KNOWN_PORTS['log_prod']: 'log_service_prod',
                    KNOWN_PORTS['log_staging']: 'log_service_staging',
                }
                port_to_ctl = {
                    KNOWN_PORTS['log_prod']: KNOWN_PORTS['core_prod'],
                    KNOWN_PORTS['log_staging']: KNOWN_PORTS['core_staging'],
                }
                for port in dead_ports:
                    unit = port_to_unit.get(port, 'log_service_prod')
                    ctl = port_to_ctl.get(port, KNOWN_PORTS['core_prod'])
                    try:
                        r = yexec(f"bash -c 'systemctl restart {unit}.service 2>&1; systemctl is-active {unit}.service 2>&1'",
                                  port=ctl, secret=None, timeout=15)
                        restart_count += 1
                        print(f'  [AUTO] {unit} restart #{restart_count}: {(r.get("stdout") or "").strip()[:200]}',
                              flush=True)
                    except Exception as e:
                        print(f'  [AUTO] {unit} restart 失败: {e}', flush=True)

            print(f'\n  log_service: {alive_n}/2 alive (last={last_alive})', flush=True)
            if alive_n < last_alive:
                print(f'  [ALERT] log_service 数量下降! {last_alive} -> {alive_n}', flush=True)
            last_alive = alive_n
            time.sleep(interval_sec)
    except KeyboardInterrupt:
        print('\n[watch] 退出', flush=True)


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description='yonaa 远端能力扫描')
    parser.add_argument('--quick', action='store_true', help='只 TCP 探活')
    parser.add_argument('--check-log-service', action='store_true',
                        help='[V007.55] 单独检查 prod/staging log_service 状态')
    parser.add_argument('--check-systemd', action='store_true',
                        help='[V007.55] 检查 systemd unit 守护状态 (is-active + is-enabled + 端口)')
    parser.add_argument('--watch', type=int, default=0, metavar='SEC',
                        help='[V007.55] 持续监控, 每 SEC 秒跑一次')
    parser.add_argument('--auto-restart-log', action='store_true',
                        help='[V007.55] --watch 模式下, log_service 死后自动 restart')
    args = parser.parse_args()

    if args.check_log_service:
        sys.exit(check_log_service())
    if args.check_systemd:
        sys.exit(check_systemd())
    if args.watch > 0:
        if args.auto_restart_log:
            watch_loop_with_auto_restart(args.watch)
        else:
            watch_loop(args.watch)
    else:
        main()
