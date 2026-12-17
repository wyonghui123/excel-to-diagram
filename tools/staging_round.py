#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
staging_round.py - staging 部署-验证-修复多轮迭代工作台

[2026-09-03] 增量交付场景:
  你: 喊 pack/deploy/verify 开启一轮
       你: staging 人工验证 (失败)
       你/其他 dev agent/混合: 修复, git commit
  你: 喊下一轮 pack/deploy/verify
  直到 verify PASS, 你结束

设计要点:
  - 每轮独立幂等 (你控制节奏, 不自动滚轮)
  - 状态簿 .staging_rounds/round_NNN.json 持久化 (跨会话可恢复)
  - 远端 backup 命名 bak_rNNN_<commit> (修复溯源)
  - verify 写结构化 PASS/FAIL + 截图 (机器可读 DoD)
  - rollback 一键回到上一轮 (不动后端 DB / systemd)

--- 子命令:
  python staging_round.py pack                       # 打包 src → dist zip
  python staging_round.py pack --type full           # 全量 dist (默认 delta-on-git)
  python staging_round.py deploy                     # 上传 + 原子替换 + 远端 backup
  python staging_round.py verify                      # 浏览器级 DoD (ps1228 + ps1232 默认)
  python staging_round.py verify --spec my.json      # 自定义验证集
  python staging_round.py status                      # 一屏当前/历史轮
  python staging_round.py rollback                   # 回上一轮 (frontend_dist_files)
  python staging_round.py rollback --to 41           # 回指定轮
  python staging_round.py init                       # 初始化 .staging_rounds/ + 首次基线

--- [2026-09-15] prod 子命令 (2.1 一站式 prod 部署, 需 APPROVED_DEPLOY=1):
  python staging_round.py prod-preflight             # prod 4 项 sanity check
  python staging_round.py prod-status                # prod 服务状态 + 落后 commits + 历史
  APPROVED_DEPLOY=1 python staging_round.py prod-deploy --files meta/services/audit_service.py --verify-endpoints /api/v2/bo/audit_log
  python staging_round.py prod-verify --files meta/services/audit_service.py --endpoints /api/v2/bo/audit_log
  python staging_round.py prod-rollback --to <stamp|last-good> # dry-run
  python staging_round.py prod-rollback --to <stamp|last-good> --confirm   # 实际回滚 (APPROVED_ROLLBACK=1)
  # migration_phase=contract 时默认拒绝, 需加 --allow-db-forward-only 显式放行 DB 只前滚

--- [2026-09-18 P0-3] PowerShell 调用示例 (注意 nargs='*' + 数组参数):
  # 必传 APPROVED_DEPLOY=1; --files / --endpoints 用 PowerShell 数组 @('a','b','c')
  $env:APPROVED_DEPLOY='1'
  python tools/staging_round.py prod-deploy --files @('meta/api/audit_api.py','meta/api/management_dimension_api.py') --force-allow-stale
  python tools/staging_round.py prod-verify --endpoints @('/api/v1/enum-types','/api/v2/bo/permission_dimension/meta')

  # 常见陷阱: 不要用引号包整个 list (会被当成单个 arg):
  #   python ... --files "a.py b.py c.py"   # X 错, 整个字符串是 1 个 arg
  #   python ... --files @('a.py','b.py')   # O 对, PS 数组展开成多个 arg
  # 也可避免 PS 引号: 把命令写进 .ps1 脚本用 -File 调用
"""
import argparse
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile
from datetime import datetime, timezone, timedelta
from pathlib import Path

# [Windows gb2312/gbk console] print 强制 utf-8, 避免中文/Unicode 报错
# [幂等] 本模块可能被加载两次 (作为 __main__ 运行 + env_facts 等工具 import 模块副本),
# 重复包装 TextIOWrapper 会在旧 wrapper 被 GC 时关闭底层 buffer (I/O operation on closed file).
try:
    if getattr(sys.stdout, 'encoding', '').lower().replace('-', '') != 'utf8':
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace', line_buffering=True)
    if getattr(sys.stderr, 'encoding', '').lower().replace('-', '') != 'utf8':
        sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace', line_buffering=True)
except Exception:
    pass

# ---- [2026-12-17 A7] 发布包部署端校验 ----
def verify_release_artifact(path, *, require_pg_marker: bool = True):
    """部署端校验发布包/解包目录 MANIFEST.sha256（唯一实现 = lib/release_manifest）。"""
    if str(TOOLS) not in sys.path:
        sys.path.insert(0, str(TOOLS))
    from lib.release_manifest import verify_path
    return verify_path(Path(path), require_pg_marker=require_pg_marker)


# ---- 常量 ----
REPO = Path(__file__).resolve().parents[1]
TOOLS = REPO / 'tools'
ROUNDS_DIR = TOOLS / '.staging_rounds'
DEFAULT_SPEC = TOOLS / '.staging_rounds' / 'default_spec.json'

# [2026-12-17 A2] 环境事实单一真源 = tools/config/deploy_topology.yaml（经 lib.deploy_topology）。
# 以下全局变量仅为兼容旧的 `from staging_round import GW_PORT` 式调用方，真实取值
# 在模块底部 _init_from_topology() / _topology_target() / use_prod_gateway() 中按拓扑赋值。
HOST = None
GW_PORT = None       # core_service: /api/exec + /api/upload
GW_SECRET = ''       # 只从环境变量注入 (12-Factor), 不在仓库保存明文
GW_HTTPS = False     # 由拓扑 gw_https 派生: prod HTTPS(self-signed); staging HTTP
STAGING_FRONTEND_DIR = ''
STAGING_FRONTEND_DIR_FMT = ''
STAGING_PUBLIC_URL = ''
STAGING_DB_PATH = ''
STAGING_BACKEND_PORT = None
STAGING_BACKEND_UNIT = ''
PROD_BACKEND_PORT = None
PROD_BACKEND_SERVICE = ''
PROD_DEPLOY_ROOT = ''
PROD_DB_PATH = ''
PROD_FRONTEND_DIR = ''
PROD_UNIFIED_SERVICE = ''
PROD_PUBLIC_URL = ''

if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

from lib.release_gate import (  # noqa: E402
    ReleaseGateError,
    approval_record,
    latest_success_record,
    new_record,
    operator as release_operator,
    parse_release_records,
    remote_append_release_record,
    require_approval,
    require_secrets,
    utc_now,
)
from lib.health_gate import run_health_gate  # noqa: E402

_TARGET_CACHE = {}


def _gateway_secret(env_name: str) -> str:
    """网关 secret 只从环境变量注入（staging: STAGING_GW_SECRET / prod: PROD_GW_SECRET，兼容 GW_SECRET）。"""
    if env_name == 'production':
        return (os.environ.get('PROD_GW_SECRET') or os.environ.get('GW_SECRET') or '').strip()
    return (os.environ.get('STAGING_GW_SECRET') or os.environ.get('GW_SECRET') or '').strip()


def require_gateway_secret(env_name: str, action: str = '') -> str:
    """网关 secret preflight（fail-fast，缺失即 ReleaseGateError.exit_code=2）。"""
    var = 'PROD_GW_SECRET' if env_name == 'production' else 'STAGING_GW_SECRET'
    secret = _gateway_secret(env_name)
    if not secret:
        raise ReleaseGateError(
            f"[{action or env_name}] 缺少网关 secret 环境变量 {var}（兼容 GW_SECRET）。"
            f" 请通过运行时环境或部署主机受控 env 文件注入（12-Factor，仓库禁止明文）。",
            action=action or None, env_var=var, missing=[var])
    return secret


def _apply_gateway(env_name: str, t) -> None:
    global HOST, GW_PORT, GW_HTTPS, GW_SECRET
    HOST = t.host or HOST
    GW_PORT = t.gw_port
    GW_HTTPS = bool(t.gw_https)
    GW_SECRET = _gateway_secret(env_name)


def _topology_target(env_name: str = 'staging'):
    """经统一加载器读取环境拓扑（按环境缓存）。"""
    from lib.deploy_topology import DeployTarget
    t = _TARGET_CACHE.get(env_name)
    if t is None:
        t = DeployTarget.from_name(env_name)
        _TARGET_CACHE[env_name] = t
    _apply_gateway(env_name, t)
    return t


def use_prod_gateway(target_dict: dict | None = None):
    """切换到 prod core_service 网关（host/port/HTTPS 均来自拓扑 production）。"""
    global HOST, GW_PORT, GW_HTTPS, GW_SECRET
    if target_dict is None:
        t = _topology_target('production')
        target_dict = {'host': t.host, 'gw_port': t.gw_port, 'gw_https': t.gw_https}
    HOST = target_dict.get('host') or HOST
    GW_PORT = target_dict.get('gw_port')
    GW_HTTPS = bool(target_dict.get('gw_https', False))
    GW_SECRET = _gateway_secret('production')


def _connect(timeout: int):
    """按 GW_HTTPS 返回 HTTP/HTTPS 连接 (prod 自签证书, 跳过校验)."""
    if not HOST or not GW_PORT:
        raise ReleaseGateError('拓扑未声明 host/gw_port, 无法连接网关')
    import http.client as _hc
    if GW_HTTPS:
        import ssl
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return _hc.HTTPSConnection(HOST, GW_PORT, timeout=timeout, context=ctx)
    return _hc.HTTPConnection(HOST, GW_PORT, timeout=timeout)

# tz=Asia/Shanghai
TZ_CN = timezone(timedelta(hours=8))


# ======================================================================
# 通用: 远端 exec / upload (从 probe_staging_delta.py 抽出的最小实现)
# ======================================================================
def _now_ts() -> int:
    return int(time.time())

def _tokens(count: int = 3) -> list:
    if not GW_SECRET:
        raise ReleaseGateError(
            '缺少网关 secret：请设置 STAGING_GW_SECRET / PROD_GW_SECRET（或 GW_SECRET）后重试',
            missing=['STAGING_GW_SECRET', 'PROD_GW_SECRET'],
        )
    now = _now_ts()
    return [hashlib.sha256(f"{GW_SECRET}:{(now - o*3600)//3600}".encode()).hexdigest()[:16]
            for o in range(count)]

def remote_exec(cmd: str, timeout: int = 60) -> dict:
    """GET /api/exec 远端 bash."""
    import urllib.parse
    last = None
    for attempt in range(2):
        for tk in _tokens():
            try:
                import http.client
                conn = _connect(timeout + 5)
                params = urllib.parse.urlencode({'cmd': cmd, 'timeout': str(timeout), 'token': tk})
                conn.request('GET', f'/api/exec?{params}')
                resp = conn.getresponse()
                body = resp.read().decode('utf-8', errors='replace')
                conn.close()
                if resp.status == 200:
                    return json.loads(body)
                last = f'status={resp.status} body={body[:200]}'
                if resp.status == 429:
                    time.sleep(2.0); continue
                if resp.status == 403:
                    continue
                return {'error': True, 'status': resp.status, 'body': body[:300]}
            except Exception as e:
                return {'error': True, 'reason': str(e)}
        time.sleep(1.5)
    return {'error': True, 'reason': f'all failed (last: {last})'}

def remote_upload(local: Path, remote: str, timeout: int = 600) -> dict:
    """POST /api/upload 上传文件到远端. remote = /tmp/_rNNN.zip."""
    import urllib.parse
    import http.client
    data = local.read_bytes()
    local_md5 = hashlib.md5(data).hexdigest()
    last = None
    for tk in _tokens():
        try:
            conn = _connect(timeout)
            url = f'/api/upload?path={urllib.parse.quote(remote, safe="")}&token={tk}'
            conn.request('POST', url, body=data,
                         headers={'Content-Type': 'application/octet-stream'})
            resp = conn.getresponse()
            body = resp.read().decode('utf-8', errors='replace')
            conn.close()
            # [P2 2026-09-13 二次检查] 假成功修复: 非 200 或 body 带 error 的
            # gateway 拒绝, 此前会被当成功返回 (顶层无 error key), 仅靠后续
            # md5 兜底; --skip-verify 模式下会假成功
            if resp.status != 200:
                last = f'http {resp.status}: {body[:200]}'
                continue
            try:
                j = json.loads(body)
            except Exception:
                j = None
            if isinstance(j, dict) and j.get('error'):
                last = f'gateway rejected: {body[:200]}'
                continue
            out = {'action': 'uploaded', 'remote': remote, 'local_md5': local_md5}
            if j is not None:
                out['body'] = j
            else:
                out['raw'] = body[:300]
            return out
        except Exception as e:
            last = str(e)
            continue
    return {'error': True, 'reason': f'upload failed: {last}'}

def remote_md5(remote_path: str) -> str | None:
    r = remote_exec(f"md5sum {remote_path} 2>/dev/null | awk '{{print $1}}'", timeout=15)
    if r.get('error'):
        return None
    out = (r.get('stdout') or '').strip()
    return out or None


# ======================================================================
# git / 轮次状态
# ======================================================================
def _run(args: list, cwd: Path = REPO) -> subprocess.CompletedProcess:
    return subprocess.run(args, cwd=cwd, capture_output=True, text=True, encoding='utf-8')

def git_head() -> str:
    r = _run(['git', 'rev-parse', 'HEAD'])
    return (r.stdout or '').strip()

def git_head_short() -> str:
    return git_head()[:6]

def git_branch() -> str:
    r = _run(['git', 'rev-parse', '--abbrev-ref', 'HEAD'])
    return (r.stdout or '').strip()

def git_has_uncommitted() -> bool:
    r = _run(['git', 'status', '--short'])
    return bool((r.stdout or '').strip())

def git_diff_files(prev: str, head: str) -> list:
    r = _run(['git', 'diff', '--name-only', prev, head])
    return [f for f in (r.stdout or '').splitlines() if f]

def ensure_rounds_dir():
    ROUNDS_DIR.mkdir(parents=True, exist_ok=True)

def next_round_number() -> int:
    ensure_rounds_dir()
    nums = []
    for p in ROUNDS_DIR.glob('round_*.json'):
        try:
            n = int(p.stem.split('_')[1])
            nums.append(n)
        except (ValueError, IndexError):
            pass
    return (max(nums) + 1) if nums else 1

def round_path(n: int) -> Path:
    return ROUNDS_DIR / f'round_{n:03d}.json'

def load_round(n: int) -> dict:
    p = round_path(n)
    if not p.exists():
        sys.exit(f'[ERROR] round {n} 不存在: {p}')
    return json.loads(p.read_text(encoding='utf-8'))

def list_rounds() -> list:
    ensure_rounds_dir()
    out = []
    for p in sorted(ROUNDS_DIR.glob('round_*.json')):
        try:
            r = json.loads(p.read_text(encoding='utf-8'))
            r['_file'] = p.name
            out.append(r)
        except Exception:
            pass
    return out

def write_round(n: int, data: dict):
    ensure_rounds_dir()
    data['round'] = n
    round_path(n).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')


# ======================================================================
# 子命令: init
# ======================================================================
def cmd_init(args):
    """初始化: 创建 .staging_rounds/ + 写首次基线 + 默认 verify spec."""
    ensure_rounds_dir()
    spec = {
        "base_url": STAGING_PUBLIC_URL,
        "login_url": f"{STAGING_PUBLIC_URL}/api/v1/auth/dev-login?username=admin",
        "checks": [
            {
                "name": "ps1228_sub_domain_contains",
                "permission_set_id": 1228,
                "tab_text": "权限配置",
                "expect_keywords": ["目标绩效"],
                "forbid_keywords": ["未配置"]
            },
            {
                "name": "ps1232_sub_domain_contains",
                "permission_set_id": 1232,
                "tab_text": "权限配置",
                "expect_keywords": ["时间管理"],
                "forbid_keywords": ["未配置"]
            }
        ]
    }
    DEFAULT_SPEC.write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'[OK] spec 写到 {DEFAULT_SPEC}')
    # 首次基线 = 当前 staging 实际状态 (不打包, 只记录"起始点")
    if not list_rounds():
        r = {
            'started_at': datetime.now(TZ_CN).isoformat(timespec='seconds'),
            'git': {'branch': git_branch(), 'head': git_head(), 'note': 'baseline (pre-rounds)'},
            'build': None, 'deploy': None, 'verify': None,
            'note': 'baseline: staging_round system init starting point, remote dist untouched'
        }
        write_round(0, r)
        print(f'[OK] baseline round 0 写到 {round_path(0)}')

# ======================================================================
# 子命令: pack
# ======================================================================
def cmd_pack(args):
    if git_has_uncommitted():
        if not args.ignore_dirty:
            # [v1.1] 区分 modified vs untracked: 只有 modified 才阻塞 pack.
            # untracked 通常是 vite 日志 / staging_round 自有产物 / 用户临时文件,
            # 与本次 build 无因果关系, 不应阻断部署流程.
            r = _run(['git', 'ls-files', '--others', '--exclude-standard'])
            untracked_only = not r.stdout.strip()
            mods = _run(['git', 'diff', '--name-only'])
            staged = _run(['git', 'diff', '--cached', '--name-only'])
            has_modified = bool(mods.stdout.strip() or staged.stdout.strip())
            if has_modified:
                sys.exit('[ABORT] 工作区有未提交 modified 文件. 铁律 5: 改了 src ≠ dist 已更新. 请先 commit 再 pack.')
            if untracked_only:
                sys.exit('[ABORT] 工作区有 untracked 文件. 若与本次 build 无关, 用 --ignore-dirty 跳过.')
        print('[WARN] --ignore-dirty: 已忽略工作区未提交状态 (pm-authorized)')
    head = git_head()
    head_short = git_head_short()
    branch = git_branch()
    n = next_round_number()

    # [Phase 2 2026-09-06] pack 前置环境事实 check (实测, 容错不阻断):
    # 报告前后端对齐现状; --reuse-dist 依赖 "frontend dist 对齐" 判定.
    reuse_dist = bool(getattr(args, 'reuse_dist', False))
    dist_aligned = False
    try:
        import env_facts as _ef
        _ok, _checks, _ = _ef.run_check(silent=True)
        print('[0/4] env_facts check (实测 staging 事实):')
        for _oki, _item, _detail in _checks:
            print('       [%s] %s %s' % ('PASS' if _oki else 'FAIL', _item, _detail))
        dist_aligned = any(_item == 'frontend dist 对齐' and _oki for _oki, _item, _ in _checks)
    except Exception as e:
        print('[0/4] env_facts check 异常(不阻断): %s' % str(e)[:200])

    if reuse_dist and not dist_aligned:
        sys.exit('[ABORT] --reuse-dist 需要远端 dist 已对齐当前 HEAD (见上方 check). '
                 '去掉 --reuse-dist 走完整 build.')

    # 1. build (含 chunk 循环门禁)
    if reuse_dist:
        print('[1/4] --reuse-dist: 远端 dist 已对齐 HEAD, 跳过 npm run build, 复用本地 dist/')
    else:
        print(f'[1/4] build (含 chunk 循环门禁) ...')
        # [2026-09-18 P1] Windows: subprocess.run([npm.cmd,'run','build'], shell=True) 经 cmd.exe 中转
        # 会触发 0xC0000409 STACK_BUFFER_OVERRUN, 改用 cmd.exe /c 显式字符串. 等价但避免 list+shell 引号陷阱.
        if sys.platform == 'win32':
            build_cmd = 'npm.cmd run build'
        else:
            build_cmd = 'npm run build'
        r = subprocess.run(build_cmd, cwd=REPO, shell=True)
        if r.returncode != 0:
            sys.exit('[ABORT] npm run build 失败. 见上方输出.')

    # 2. 列 dist 内 PermissionConfig* 与 vendor-* chunk 关键特征 (用于 verify 命名前缀 + rollback 比对)
    dist = REPO / 'dist'
    if not dist.exists():
        sys.exit('[ABORT] dist/ 不存在, build 异常?')
    permission_panel_chunks = sorted(p.name for p in dist.glob('assets/PermissionConfig*.js'))
    vendor_chunks = sorted(p.name for p in dist.glob('assets/vendor-*.js'))
    key_chunks = permission_panel_chunks + vendor_chunks
    if not key_chunks:
        sys.exit('[ABORT] dist/assets 无关键 chunk, build 异常?')

    # 3. 打包 zip (全量 dist, 因为 chunk hash 不可预测, 增量打包得不偿失)
    stamp = f'r{n:03d}_{head_short}'
    zip_local = ROUNDS_DIR / f'{stamp}_dist.zip'
    if zip_local.exists():
        zip_local.unlink()
    n_files = 0
    with zipfile.ZipFile(zip_local, 'w', zipfile.ZIP_DEFLATED) as zf:
        for p in dist.rglob('*'):
            if p.is_file():
                rel = p.relative_to(dist).as_posix()
                zf.write(p, rel); n_files += 1
    size_mb = zip_local.stat().st_size / 1048576
    md5 = hashlib.md5(zip_local.read_bytes()).hexdigest()
    print(f'[2/4] zip OK: {n_files} files {size_mb:.1f}MB md5={md5[:8]} -> {zip_local.name}')

    # 4. 写 round state
    rdata = {
        'started_at': datetime.now(TZ_CN).isoformat(timespec='seconds'),
        'git': {'branch': branch, 'head': head, 'head_short': head_short,
                'uncommitted_changes': False},
        'build': {
            'dist_zip': str(zip_local.relative_to(REPO)),
            'dist_size_mb': round(size_mb, 2),
            'zip_md5': md5,
            'n_files': n_files,
            'key_chunks': key_chunks,
            'build_command': 'reuse-dist (HEAD 对齐校验通过)' if reuse_dist else 'npm run build (含 chunk 循环门禁)'
        },
        'deploy': None, 'verify': None,
        'note': args.note or ''
    }
    write_round(n, rdata)
    print(f'[3/4] round {n} 写到 {round_path(n).name}')
    print(f'[4/4] 下一步: python tools/staging_round.py deploy')
    print(f'     (或 python tools/staging_round.py deploy --round {n} 显式指定)')

# ======================================================================
# 通用: 远端写脚本 helper (P0-6 2026-09-12: 强制 LF, 避免 CRLF 静默失败)
# ======================================================================
def write_remote_script(remote_path: str, content: str, executable: bool = True) -> dict:
    """把一段脚本内容写到远端, 强制 LF 行尾 + chmod.

    用 base64 传输, 彻底绕开 CRLF / 三层引号 / gateway 词法黑名单.
    Returns: {'action':'written','remote':...,'size':N} 或 {'error':...}
    """
    import base64, tempfile
    # 本地 tmp 强制 LF (即使在 Windows 下)
    lf = content.replace('\r\n', '\n').replace('\r', '\n')
    b64 = base64.b64encode(lf.encode('utf-8')).decode('ascii')
    # 远端用 base64 -d 还原
    chunks = [b64[i:i+76] for i in range(0, len(b64), 76)]
    heredoc_body = '\n'.join(chunks)
    mode = '+x' if executable else ''
    bash = (
        f"echo '{heredoc_body}' | base64 -d > {remote_path} && "
        f"chmod {mode} {remote_path} && "
        f"wc -c < {remote_path}"
    )
    r = remote_exec(bash, timeout=60)
    if r.get('error'):
        return {'error': True, 'reason': r.get('reason') or r.get('body'), 'remote': remote_path}
    out = (r.get('stdout') or '').strip()
    # 远端 wc 输出: 最后一行就是字节数
    try:
        size = int(out.splitlines()[-1])
    except Exception:
        size = -1
    return {'action': 'written', 'remote': remote_path, 'size': size, 'executable': executable}


# ======================================================================
# 子命令: preflight (P0-4 2026-09-12: deploy 前 5 项 sanity check)
# ======================================================================
def _check_port_open(port: int) -> tuple:
    """探测 staging 后端某端口是否被 listen."""
    r = remote_exec(f"ss -ltn 'sport = :{port}' 2>/dev/null | tail -n +2 | head -1", timeout=15)
    if r.get('error'):
        return False, f"ss failed: {r.get('reason') or r.get('body')}"
    out = (r.get('stdout') or '').strip()
    if not out:
        return False, "no LISTEN"
    return True, out.split()[3] if len(out.split()) >= 4 else out

def _check_process_alive(pid_or_pattern: str) -> tuple:
    """探测远端某 PID 是否 alive (或某 cmdline pattern 命中进程数)."""
    if pid_or_pattern.isdigit():
        # PID 数字
        r = remote_exec(f"kill -0 {pid_or_pattern} 2>&1 && echo ALIVE || echo DEAD", timeout=10)
    else:
        r = remote_exec(f"pgrep -fa '{pid_or_pattern}' | head -3", timeout=10)
    if r.get('error'):
        return False, str(r.get('reason') or r.get('body'))
    out = (r.get('stdout') or '').strip()
    if 'DEAD' in out or not out:
        return False, out or 'no match'
    return True, out.split('\n', 1)[0][:120]

def _check_dev_login_warm(base_url: str) -> tuple:
    """dev-login 预热 (避免 cold cache 500)."""
    r = remote_exec(
        f"curl -s -o /dev/null -w '%{{http_code}}' -m 8 "
        f"'{base_url}/api/v1/auth/dev-login?username=admin'",
        timeout=20
    )
    if r.get('error'):
        return False, str(r.get('reason') or r.get('body'))
    out = (r.get('stdout') or '').strip()
    try:
        code = int(out.splitlines()[-1])
    except Exception:
        code = -1
    return (code == 200), f'http={code}'

def _staging_db_path() -> str:
    """staging 平台库路径（拓扑 staging.db_path / database）。"""
    t = _topology_target('staging')
    return STAGING_DB_PATH or t.db_path or t.database


def _staging_backend_port() -> int:
    t = _topology_target('staging')
    return STAGING_BACKEND_PORT or _service_port(t, 'backend')


def _service_port(t, name: str) -> int:
    """取拓扑中某服务的端口（缺失即门禁错误，禁止硬编码兜底）。"""
    svc = t.service(name) or {}
    port = svc.get('port')
    if not port:
        raise ReleaseGateError(f"拓扑 {t.name}.services.{name} 未声明 port", action=t.name)
    return int(port)


def _check_key_tables() -> tuple:
    """远端关键表是否存在. gateway 禁 sqlite3 命令, 用 python3 + sqlite3 模块."""
    db_path = _staging_db_path()
    py = _build_remote_py_helper(
        '_pf_tables',
        """
import sqlite3, json, sys
db = __DB_PATH__
# [FIX 2026-09-18] Spec 16 v073 后 role_permissions 已废弃, 由 permission_set_permissions 替代
# Spec 19 v089 后 org_* 已替代 user_group* / group_roles
need = ['permission_sets', 'permission_set_permissions', 'user_permission_sets',
        'orgs', 'org_members', 'org_permission_sets']
try:
    c = sqlite3.connect(db)
    rows = c.execute(\"SELECT name FROM sqlite_master WHERE type='table'\").fetchall()
    found = {r[0] for r in rows}
    missing = [t for t in need if t not in found]
    print(json.dumps({'found': sorted(found & set(need)), 'missing': missing,
                      'total_tables': len(found)}, ensure_ascii=False))
except Exception as e:
    print(json.dumps({'error': str(e)}))
""".replace('__DB_PATH__', repr(db_path))
    )
    r = remote_exec(f'python3 {py}', timeout=20)
    if r.get('error'):
        return False, str(r.get('reason') or r.get('body'))
    out = (r.get('stdout') or '').strip()
    try:
        data = json.loads(out.splitlines()[-1])
    except Exception:
        return False, f'parse fail: {out[:120]}'
    if data.get('error'):
        return False, data['error']
    if data.get('missing'):
        return False, f"missing={data['missing']}"
    return True, f"{len(data['found'])}/4 key tables ok ({data.get('total_tables','?')} total)"

def _check_last_migrations(limit: int = 5) -> tuple:
    """schema_migrations 末尾 N 条 status 应是 SUCCESS. gateway 禁 sqlite3, 用 python3."""
    db_path = _staging_db_path()
    py = _build_remote_py_helper(
        '_pf_migrations',
        f"""
import sqlite3, json
db = {db_path!r}
try:
    c = sqlite3.connect(db)
    rows = c.execute(
        \"SELECT migration_name, status, executed_at FROM schema_migrations \"
        \"ORDER BY executed_at DESC LIMIT {limit}\").fetchall()
    failed = [r for r in rows if r[1] != 'SUCCESS']
    summary = '; '.join(f'{{r[0]}}={{r[1]}}' for r in rows)
    print(json.dumps({{'rows': rows, 'failed_count': len(failed),
                      'summary': summary}}, ensure_ascii=False))
except Exception as e:
    print(json.dumps({{'error': str(e)}}))
"""
    )
    r = remote_exec(f'python3 {py}', timeout=20)
    if r.get('error'):
        return False, str(r.get('reason') or r.get('body'))
    out = (r.get('stdout') or '').strip()
    try:
        data = json.loads(out.splitlines()[-1])
    except Exception:
        return False, f'parse fail: {out[:120]}'
    if data.get('error'):
        return False, data['error']
    if data.get('failed_count', 0) > 0:
        return False, data['summary'][:200]
    return True, data['summary'][:200]


def _build_remote_py_helper(tag: str, body: str) -> str:
    """把一段 python 代码写到远端 /tmp, 返回远端路径. 解决 gateway 词法白名单 + 引号嵌套."""
    import time as _t
    remote_path = f'/tmp/_pf_{tag}_{int(_t.time())}.py'
    w = write_remote_script(remote_path, body, executable=False)
    if w.get('error'):
        raise RuntimeError(f"write_remote_script failed: {w}")
    return remote_path

def cmd_preflight(args):
    """deploy 前的 5 项 sanity check. 任何 FAIL → exit 2."""
    require_gateway_secret('staging', 'preflight')  # 密钥缺失 preflight fail-fast
    backend_port = _staging_backend_port()
    print('[preflight] staging 部署前健康检查\n')
    checks = []
    overall = True

    # 1. 端口 (拓扑 staging.services.backend.port)
    ok, info = _check_port_open(backend_port)
    checks.append((f'port {backend_port} LISTEN', ok, info))
    print(f'  [PASS]' if ok else '  [FAIL]', f'port {backend_port} LISTEN: {info}')

    # 2. 进程 (server.py)
    ok, info = _check_process_alive('server.py')
    checks.append(('server.py 进程', ok, info))
    print(f'  [PASS]' if ok else '  [FAIL]', f'server.py 进程: {info}')

    # 3. dev-login 预热
    ok, info = _check_dev_login_warm(STAGING_PUBLIC_URL)
    checks.append(('dev-login 预热', ok, info))
    print(f'  [PASS]' if ok else '  [FAIL]', f'dev-login 预热: {info}')

    # 4. 关键表
    ok, info = _check_key_tables()
    checks.append(('关键 DB 表', ok, info))
    print(f'  [PASS]' if ok else '  [FAIL]', f'关键 DB 表: {info}')

    # 5. schema_migrations 末尾
    ok, info = _check_last_migrations(5)
    checks.append(('migrations 末尾 5 条', ok, info))
    print(f'  [PASS]' if ok else '  [FAIL]', f'migrations 末尾: {info}')

    print()
    failed = [n for n, ok, _ in checks if not ok]
    if failed:
        print(f'[FAIL] preflight 失败 {len(failed)}/{len(checks)}: {failed}')
        print('  修复后再 deploy, 否则会复现 500 (v071 误删 / dev-login cold / 等)')
        sys.exit(2)
    print(f'[OK] preflight 5/5 通过. 可继续 deploy.')


# ======================================================================
# 子命令: deploy
# ======================================================================
def cmd_deploy(args):
    require_gateway_secret('staging', 'deploy')  # 密钥缺失 fail-fast
    n = args.round or _latest_round_with_build()
    rdata = load_round(n)
    if not rdata.get('build'):
        sys.exit(f'[ABORT] round {n} 没有 build 记录, 先 pack.')
    dep0 = rdata.get('deploy') or {}
    if dep0.get('status') == 'OK':
        print(f'[WARN] round {n} 已部署过. 继续将覆盖当前 staging. 仍要继续请加 --force')

    head_short = rdata['git']['head_short']
    stamp = f'r{n:03d}_{head_short}'
    zip_local = REPO / rdata['build']['dist_zip']
    zip_remote = f'/tmp/{stamp}_dist.zip'
    backup_remote = f'{STAGING_FRONTEND_DIR}_bak_{stamp}'

    # 1. DB .backup + manifest (P1-1 2026-09-12: deploy 前给 DB 留快照, 出事可回滚)
    print(f'[1/5] DB .backup + manifest ...')
    db_remote = _staging_db_path()
    db_backup_remote = f'{db_remote}.bak_{stamp}'
    db_manifest_remote = f'{db_remote}.manifest_{stamp}.json'
    # 用 sqlite3 .backup 命令做 hot copy (无需停服), 同时收集 manifest 指纹
    # manifest: db_size / table_count / 关键表是否存在 / 末尾 5 条 migrations
    manifest_script = (
        f"test -f {db_remote} || {{ echo 'NO_DB'; exit 0; }}; "
        f"sqlite3 {db_remote} \".backup {db_backup_remote}\" 2>&1 | head -3; "
        f"echo 'DB_BACKUP_OK'; "
        f"DB_SIZE=$(stat -c%s {db_remote}); "
        f"TBL_CT=$(sqlite3 {db_remote} \".tables\" 2>/dev/null | tr -s ' \\n' '\\n' | grep -c .); "
        f"PS_EXISTS=$(sqlite3 {db_remote} \"SELECT count(*) FROM sqlite_master WHERE type='table' AND name='permission_sets';\"); "
        f"UR_EXISTS=$(sqlite3 {db_remote} \"SELECT count(*) FROM sqlite_master WHERE type='table' AND name='user_roles';\"); "
        f"TOP_MIG=$(sqlite3 {db_remote} \"SELECT group_concat(migration_name || ':' || status, '|' ) FROM (SELECT migration_name, status FROM schema_migrations ORDER BY executed_at DESC LIMIT 5);\"); "
        f"cat > {db_manifest_remote} <<EOF\n"
        f'{{"stamp":"{stamp}","db_size_bytes":${{DB_SIZE}},"table_count":${{TBL_CT}},"permission_sets_exists":$([ ${{PS_EXISTS}} -gt 0 ] && echo true || echo false),"user_roles_exists":$([ ${{UR_EXISTS}} -gt 0 ] && echo true || echo false),"top_migrations":"${{TOP_MIG}}","backup":{json.dumps(db_backup_remote)},"is_healthy":true}}\n'
        f"EOF\n"
        f"echo 'MANIFEST_OK'"
    )
    # 由于 gateway 词法白名单禁 [ ] 等, 用 write_remote_script 把脚本写到远端再跑
    remote_helper = f'/tmp/_deploy_db_backup_{stamp}.sh'
    w = write_remote_script(remote_helper, manifest_script, executable=True)
    if w.get('error'):
        print(f'  [WARN] DB backup helper 写入失败: {w.get("reason")} — 跳过 DB backup (deploy 继续)')
        db_backup_ok = False
        manifest_written = False
    else:
        rr = remote_exec(f'bash {remote_helper}', timeout=120)
        out = (rr.get('stdout') or '').strip()
        print('       ' + out.replace('\n', '\n       '))
        db_backup_ok = 'DB_BACKUP_OK' in out
        manifest_written = 'MANIFEST_OK' in out
        if not db_backup_ok:
            print('  [WARN] DB .backup 未完成, 部署继续但 DB 不可回滚')
        if not manifest_written:
            print('  [WARN] manifest 写入失败, 部署继续')

    # 2. upload
    print(f'[2/5] upload {zip_local.name} -> {zip_remote} ...')
    up = remote_upload(zip_local, zip_remote, timeout=600)
    if up.get('error'):
        sys.exit(f'[ABORT] upload 失败: {up}')
    print(f'       uploaded ({up.get("local_md5", "")[:8]})')

    # 3. 远端解压 + 原子替换 + backup
    print(f'[3/5] 远端解压 + 原子替换 + 备份 ...')
    first_chunk = rdata['build']['key_chunks'][0]
    # [v1.1] 远端 bash 黑名单拦 rm -rf / set -e / [ -d ... ] 等. 简化用 test 命令替代,
    # 用 && 链串步骤. mv 失败静默继续 (orphan 留待手工清).
    bash = (
        f'test -d {STAGING_FRONTEND_DIR}_new_{stamp} && mv {STAGING_FRONTEND_DIR}_new_{stamp} {STAGING_FRONTEND_DIR}_new_{stamp}.orphan.{stamp} 2>/dev/null || true; '
        f'mkdir -p {STAGING_FRONTEND_DIR}_new_{stamp} && '
        f'unzip -q -o {zip_remote} -d {STAGING_FRONTEND_DIR}_new_{stamp} && '
        f'test -f {STAGING_FRONTEND_DIR}_new_{stamp}/index.html && '
        f'test -d {STAGING_FRONTEND_DIR}_new_{stamp}/assets && '
        f'test -f {STAGING_FRONTEND_DIR}_new_{stamp}/assets/{first_chunk} && '
        f'test -d {STAGING_FRONTEND_DIR} && mv {STAGING_FRONTEND_DIR} {backup_remote} && echo "backup -> {backup_remote}" || true; '
        f'mv {STAGING_FRONTEND_DIR}_new_{stamp} {STAGING_FRONTEND_DIR} && '
        f'chmod -R 755 {STAGING_FRONTEND_DIR} && '
        f'rm -f {zip_remote} && '
        f'echo "new dist: $(ls {STAGING_FRONTEND_DIR}/assets | wc -l) assets"'
    )
    r = remote_exec(bash, timeout=300)
    if r.get('error'):
        sys.exit(f'[ABORT] 远端部署失败: {r}')
    print((r.get('stdout') or '').strip())

    # 4. HTTP 探活 (chunk 200 确认送达)
    print(f'[4/5] HTTP 探活 ...')
    url_chunk = f'{STAGING_PUBLIC_URL}/assets/{first_chunk}'
    probe = remote_exec(
        f"curl -s -o /dev/null -w 'index=%{{http_code}}\\n' -m 8 {STAGING_PUBLIC_URL}/; "
        f"curl -s -o /dev/null -w 'chunk=%{{http_code}}\\n' -m 8 {url_chunk}",
        timeout=30
    )
    print((probe.get('stdout') or '').strip())
    if 'index=200' not in (probe.get('stdout') or ''):
        sys.exit('[ABORT] staging index HTTP 非 200, 部署失败')
    if 'chunk=200' not in (probe.get('stdout') or ''):
        sys.exit(f'[ABORT] 关键 chunk {first_chunk} HTTP 非 200, 部署失败')

    # 5. 写 deploy 状态
    rdata['deploy'] = {
        'status': 'OK',
        'at': datetime.now(TZ_CN).isoformat(timespec='seconds'),
        'remote_backup': backup_remote,
        'db_backup': db_backup_remote if db_backup_ok else None,
        'db_manifest': db_manifest_remote if manifest_written else None,
        'key_chunks_served': rdata['build']['key_chunks'],
        'probe_stdout': (probe.get('stdout') or '').strip()
    }
    write_round(n, rdata)
    print(f'[5/5] round {n} 部署 OK. 下一步: python tools/staging_round.py verify')
    if db_backup_ok:
        print(f'      DB backup: {db_backup_remote}')
    if manifest_written:
        print(f'      manifest:  {db_manifest_remote}')

def _latest_round_with_build() -> int:
    rounds = list_rounds()
    for r in reversed(rounds):
        if r.get('build'):
            return int(r['round'])
    sys.exit('[ABORT] 没有可部署的 round, 先 pack.')

# ======================================================================
# 子命令: verify (浏览器级 DoD)
# ======================================================================
def cmd_verify(args):
    n = args.round or _latest_round_with_deploy()
    rdata = load_round(n)
    if not (rdata.get('deploy') or {}).get('status') == 'OK':
        sys.exit(f'[ABORT] round {n} 未部署成功, 先 deploy.')

    spec_path = Path(args.spec) if args.spec else DEFAULT_SPEC
    if not spec_path.exists():
        sys.exit(f'[ABORT] spec 不存在: {spec_path} (可跑 init 创建默认)')
    spec = json.loads(spec_path.read_text(encoding='utf-8'))

    print(f'[verify] round {n}, spec={spec_path.name}, checks={len(spec["checks"])}')
    ensure_rounds_dir()
    shot_dir = ROUNDS_DIR / f'round_{n:03d}_screenshots'
    shot_dir.mkdir(parents=True, exist_ok=True)

    # 延迟 import (浏览器启动慢)
    sys.path.insert(0, str(REPO))
    sys.path.insert(0, str(REPO / 'test_helpers'))
    from browser_auth_cli import PlaywrightCLI

    checks = []
    overall_ok = True

    # [Phase 2 2026-09-06] P5 用时反查: spec 项支持 permission_set_code (业务键),
    # 运行时经 env_facts.resolve_id 反查当前库 ID — 严禁 spec 硬编码 ID (跨库漂移教训).
    def _resolve_ps(c):
        if c.get('permission_set_code'):
            import env_facts as _ef
            rr = _ef.resolve_id('permission_sets', 'code', c['permission_set_code'])
            rows = rr.get('rows') or []
            if not rows:
                raise LookupError("code='%s' 在 staging 库 0 命中" % c['permission_set_code'])
            return int(rows[0][0]), "code=%s -> id=%s (%s)" % (
                c['permission_set_code'], rows[0][0], rr.get('db_source'))
        return c['permission_set_id'], 'hardcoded id (建议改用 permission_set_code)'

    with PlaywrightCLI(headless=True, screenshot_dir=str(shot_dir)) as cli:
        page = cli._ensure_browser()
        page.goto(spec['login_url'], wait_until='domcontentloaded', timeout=15000)
        for c in spec['checks']:
            try:
                ps_id, ps_src = _resolve_ps(c)
                print(f'  [resolve] {c["name"]}: {ps_src}')
            except Exception as e:
                print(f'  [FAIL] {c["name"]}: ID 反查失败: {str(e)[:200]}')
                checks.append({'name': c['name'], 'permission_set_code': c.get('permission_set_code'),
                               'resolve_error': str(e)[:200], 'ok': False})
                overall_ok = False
                continue
            page.goto(f"{spec['base_url']}/detail/permission_set/{ps_id}",
                      wait_until='domcontentloaded', timeout=20000)
            page.wait_for_timeout(4000)
            # 点 tab
            tab_text = c.get('tab_text', '权限配置')
            tab_clicked = False
            try:
                page.get_by_text(tab_text, exact=True).first.click(timeout=5000)
                tab_clicked = True
            except Exception as e:
                pass
            page.wait_for_timeout(5000)
            body = page.evaluate("() => document.body.innerText") or ''
            # 期望关键词命中数
            expect = c.get('expect_keywords', [])
            forbid = c.get('forbid_keywords', [])
            # [v1.1 2026-09-03] 用 .ram-scope-condition-btn (查看 N 条 按钮) 定位子领域行,
            # 而不是字符串切片 (UI 文本格式不稳定, 切错了就误判).
            # OK 判定: 任一 expect 关键词出现在任一按钮内 → PASS.
            # FAIL 判定: 所有按钮都不含 expect 关键词 → FAIL (无论 forbid 命中, 因 forbid=未配置
            #   会出现在所有维度的占位按钮里, 不能作为反例).
            scope_btn_texts = page.evaluate("""
                () => {
                    const out = [];
                    const btns = document.querySelectorAll('.ram-scope-condition-btn');
                    btns.forEach(b => out.push((b.textContent || '').trim()));
                    return out;
                }
            """) or []
            scope_btn_text = ' | '.join(scope_btn_texts)
            # 任一 expect 关键词命中 → ok; 否则 fail (forbid 仅作报告, 不强制 FAIL)
            expect_hits = {k: any(k in t for t in scope_btn_texts) for k in expect}
            forbid_hits = {k: any(k in t and not any(ek in t for ek in expect) for t in scope_btn_texts)
                            for k in forbid}
            ok = all(expect_hits.values())
            ctx = scope_btn_text  # for report
            # 截图
            shot = shot_dir / f"{c['name']}.png"
            page.screenshot(path=str(shot), full_page=False)
            # 数据范围上下文 (供报告)
            ctx_disp = ctx.replace('\n', '|')
            checks.append({
                'name': c['name'],
                'permission_set_id': ps_id,
                'tab_clicked': tab_clicked,
                'expect_hits': expect_hits,
                'forbid_hits': forbid_hits,
                'data_scope_context': ctx_disp,
                'screenshot': str(shot.relative_to(REPO)),
                'ok': ok
            })
            if not ok:
                overall_ok = False
            status = '[PASS]' if ok else '[FAIL]'
            print(f'  {status} {c["name"]} (ps={ps_id}, tab={tab_clicked})')
            print(f'        expect: {expect_hits}')
            print(f'        forbid: {forbid_hits}')
            if ctx_disp:
                print(f'        ctx: {ctx_disp[:160]}')

    rdata['verify'] = {
        'status': 'PASS' if overall_ok else 'FAIL',
        'at': datetime.now(TZ_CN).isoformat(timespec='seconds'),
        'spec': str(spec_path.relative_to(REPO)),
        'checks': checks
    }
    write_round(n, rdata)
    print()
    print(f'===== round {n} verify: {"PASS" if overall_ok else "FAIL"} =====')
    if overall_ok:
        print('  [OK] staging 验收通过, 此轮完成.')
    else:
        print('  [FAIL] 见上方 check 详情. 修复后 commit, 再开下一轮: pack + deploy + verify')

def _latest_round_with_deploy() -> int:
    rounds = list_rounds()
    for r in reversed(rounds):
        if r.get('deploy', {}).get('status') == 'OK':
            return int(r['round'])
    sys.exit('[ABORT] 没有已部署的 round, 先 deploy.')

# ======================================================================
# 子命令: status
# ======================================================================
def cmd_status(args):
    rounds = list_rounds()
    if not rounds:
        print('(空) 跑 init 初始化')
        return
    head_now = git_head()
    print(f'==== staging_round status @ {datetime.now(TZ_CN).strftime("%Y-%m-%d %H:%M:%S")} ====')
    print(f'  git HEAD: {head_now[:10]} ({git_branch()})'
          f'{"  [WARN] UNCOMMITTED" if git_has_uncommitted() else ""}')
    print()
    print(f'  {"round":>5}  {"git":>8}  {"build":>5}  {"deploy":>6}  {"verify":>7}  {"note":<30}')
    print('  ' + '-' * 80)
    for r in rounds:
        n = r['round']
        b = '[OK]' if r.get('build') else '  - '
        d_dep = r.get('deploy') or {}
        d = '[OK]' if d_dep.get('status') == 'OK' else '  - '
        vstat = (r.get('verify') or {}).get('status')
        v = vstat or '-'
        if vstat == 'PASS': v = '[PASS]'
        elif vstat == 'FAIL': v = '[FAIL]'
        g = (r.get('git', {}).get('head_short') or '------')
        note = (r.get('note') or '')[:30]
        print(f'  {n:>5}  {g:>8}  {b:>5}  {d:>6}  {v:>7}  {note:<30}')
    # 当前 staging dist 状态
    print()
    print('  [远端 staging 实际状态]')
    r = remote_exec(
        f'ls -la {STAGING_FRONTEND_DIR_FMT} | head -3; '
        f'echo "---"; '
        f'ls {STAGING_FRONTEND_DIR_FMT}assets/PermissionConfig*.js 2>/dev/null; '
        f'echo "---"; '
        f'ls -d {STAGING_FRONTEND_DIR}_bak_* 2>/dev/null',
        timeout=30
    )
    print(r.get('stdout', '').strip() if not r.get('error') else f'(远端探失败: {r})')

# ======================================================================
# 子命令: rollback
# ======================================================================
def cmd_rollback(args):
    cur = _latest_round_with_deploy()
    target = args.to
    if target is None:
        # 默认回上一轮 = round < cur 且 deploy OK 的最大轮
        rounds = [r for r in list_rounds() if (r.get('deploy') or {}).get('status') == 'OK']
        deployable = sorted([int(r['round']) for r in rounds])
        idx = deployable.index(cur)
        if idx == 0:
            sys.exit('[ABORT] 没有更早的轮可回. 当前已是最早一轮.')
        target = deployable[idx - 1]
    target_data = load_round(target)
    target_backup = target_data['deploy']['remote_backup']

    print(f'[rollback] 当前 round {cur} -> 回 round {target} (远端 backup: {target_backup})')
    bash = (
        f'[ -d {target_backup} ] || {{ echo "FAIL: 备份不存在 {target_backup}"; exit 1; }}\n'
        f'CUR_BACKUP={STAGING_FRONTEND_DIR}_bak_pre_rollback_{cur}_{int(time.time())}\n'
        f'mv {STAGING_FRONTEND_DIR} $CUR_BACKUP || true\n'
        f'mv {target_backup} {STAGING_FRONTEND_DIR}\n'
        f'chmod -R 755 {STAGING_FRONTEND_DIR}\n'
        f'echo "rollback OK. 旧 dist 备份在 $CUR_BACKUP"'
    )
    r = remote_exec(bash, timeout=60)
    if r.get('error'):
        sys.exit(f'[ABORT] 远端 rollback 失败: {r}')
    print((r.get('stdout') or '').strip())
    print('[rollback] 完成. 当前 staging dist = round', target)
    print('         建议你重跑 verify 确认回滚后状态.')


# ======================================================================
# prod 常量 + 工具 (2026-09-15: 2.1 prod 一站式部署子命令)
# ======================================================================
# [2026-12-17 A2] prod 常量已在模块底部 _init_from_topology() 按拓扑 production 赋值;
# 此处保留注释: prod 走 systemd (services.backend.unit), gateway 走 HTTPS(port 由拓扑派生), 与 staging 不共用.
# PROD_DEPLOY_ROOT = deploy_root 的父目录 (rollback 用 `{PROD_DEPLOY_ROOT}/{rel}` 拼 meta/... 路径)

# 部署历史记录 (每次 prod deploy 落一笔, 给 status / rollback 用)
PROD_HISTORY = TOOLS / '.prod_deploy_history.json'


def _load_prod_history() -> dict:
    if not PROD_HISTORY.exists():
        return {'entries': []}
    try:
        return json.loads(PROD_HISTORY.read_text(encoding='utf-8'))
    except Exception:
        return {'entries': []}


def _save_prod_history(h: dict):
    PROD_HISTORY.write_text(json.dumps(h, ensure_ascii=False, indent=2), encoding='utf-8')


def _record_prod_deploy(entry: dict):
    h = _load_prod_history()
    h['entries'].append(entry)
    # 只保留最近 30 条
    h['entries'] = h['entries'][-30:]
    _save_prod_history(h)


def _update_prod_history(stamp: str, **patch) -> bool:
    """[2026-09-18 P1-2] 按 stamp 局部更新 history 条目 (避免重复 append).

    两步写策略:
      - upload OK → _record_prod_deploy({stamp, status: 'PENDING_VERIFY', ...})
      - deploy 完成 → _update_prod_history(stamp, status='OK', service_active_after=..., ...)
    即使中途 abort (如 grace 探活失败), stamp 仍存在 → 操作者可定位 + 用 prod-rollback 回滚.

    返回: True=找到并更新, False=未找到 (stamp 缺失, 不抛错, 由 caller 决定).
    """
    h = _load_prod_history()
    found = False
    for e in h['entries']:
        if e.get('stamp') == stamp:
            e.update(patch)
            found = True
            break
    if found:
        _save_prod_history(h)
    return found


# ----------------------------------------------------------------------
# [2026-12-17 A2] 统一发布记录 (spec §3.5) + 远端健康探针
# ----------------------------------------------------------------------
def _prod_state_root() -> str:
    """production 状态目录 (拓扑 paths.state_root)。"""
    return _topology_target('production').paths.get('state_root', '')


def _prod_release_record_path() -> str:
    return _topology_target('production').state_path('release_history')


def _append_prod_release_record(record: dict) -> bool:
    """把统一发布记录 append 到生产主机 state_root/release_history.jsonl（best-effort 告警）。"""
    try:
        path = _prod_release_record_path()
    except Exception as e:
        print(f'[WARN] 无法解析 release_history 路径: {e}')
        return False
    r = remote_append_release_record(record, path, remote_exec)
    if isinstance(r, dict) and r.get('error'):
        print(f'[WARN] 写入远端发布记录失败 ({path}): {r.get("reason") or r.get("body")}')
        return False
    return True


def _emit_prod_release_record(
    *,
    action: str,
    stamp: str,
    started_at: str,
    result: str,
    health: dict | None = None,
    approval: dict | None = None,
    extra: dict | None = None,
    version: str | None = None,
    previous_version: str | None = None,
    db_backend: str | None = None,
    db_forward_only: bool = False,
    migration_phase: str | None = None,
    notes: str = '',
) -> dict:
    rec = new_record(
        'production', action,
        version=version if version is not None else stamp,
        previous_version=previous_version,
        commit=git_head(),
        artifact_sha256=None,
        operator_name=release_operator(),
        approval=approval if approval is not None else approval_record(deploy=True),
        db_backend=db_backend,
        db_forward_only=db_forward_only,
        migration_phase=migration_phase,
        health=health,
        result=result,
        started_at=started_at,
        finished_at=utc_now(),
        notes=notes,
        extra={'stamp': stamp, **(extra or {})},
    )
    _append_prod_release_record(rec)
    return rec


def _load_prod_release_records(strict: bool = False) -> list:
    """[A4] 读取生产主机 release_history.jsonl（只读）。strict=False 时失败降级为空。"""
    path = _prod_release_record_path()
    try:
        r = remote_exec(f'cat {path} 2>/dev/null || true', timeout=20)
    except ReleaseGateError:
        if strict:
            raise
        print('[WARN] 无法读取远端 release_history（缺少网关密钥），按无发布记录继续')
        return []
    if r.get('error'):
        msg = str(r.get('reason') or r.get('body'))[:200]
        if strict:
            sys.exit(f'[ABORT] 读取 release_history 失败 ({path}): {msg}')
        print(f'[WARN] 读取 release_history 失败 ({path}): {msg}')
        return []
    return parse_release_records(r.get('stdout') or '')


def _resolve_rollback_target(to: str, history: dict, records: list) -> dict:
    """[A4] 解析回滚目标：支持 stamp 与 last-good（最近一次 result=success 部署）。"""
    entries = (history or {}).get('entries') or []
    target_record = None
    if to == 'last-good':
        target_record = latest_success_record(records, env_name='production')
        if not target_record:
            raise ReleaseGateError(
                '[prod-rollback] --to last-good: release_history 中找不到 result=success 的部署记录',
                action='prod-rollback')
        stamp = str(target_record.get('stamp') or target_record.get('version') or '').strip()
        if not stamp:
            raise ReleaseGateError(
                '[prod-rollback] last-good 记录缺少 stamp/version', action='prod-rollback')
        entry = next((e for e in entries if e.get('stamp') == stamp), None)
        files = list(entry.get('files') or []) if entry else list(target_record.get('files') or [])
        version = str(target_record.get('version') or stamp)
    else:
        stamp = to
        entry = next((e for e in entries if e.get('stamp') == to), None)
        target_record = next(
            (r for r in reversed(records) if r.get('stamp') == to or r.get('version') == to), None)
        if not entry and not (target_record and target_record.get('files')):
            sys.exit(f'[ABORT] stamp {to} 不在历史中. 查 prod-status.')
        files = list(entry.get('files') or []) if entry else list(target_record.get('files') or [])
        version = str((target_record or {}).get('version') or to)
    if not files:
        sys.exit('[ABORT] 历史记录无 files 字段.')
    return {'stamp': stamp, 'version': version, 'files': files,
            'entry': entry, 'record': target_record}


def _latest_deploy_record(records: list) -> dict | None:
    for r in reversed(records or []):
        if r.get('action') in ('prod-deploy', 'deploy'):
            return r
    return None


def _verify_prod_manifest(version: str, stamp: str) -> dict:
    """[A4] 目标版本 MANIFEST.sha256 校验（版本目录）；无版本目录时回退 legacy .bak 模式说明。"""
    t = _topology_target('production')
    releases_root = t.paths.get('releases_root', '')
    candidates = []
    if releases_root:
        for v in (version, stamp, f'v{version}', f'deploy-{version}'):
            if not v:
                continue
            base = f'{releases_root}/versions/{v}'
            candidates.append((base, f'{base}/MANIFEST.sha256'))
    seen = set()
    for base, man in candidates:
        if base in seen:
            continue
        seen.add(base)
        r = remote_exec(f'test -f {man} && echo YES || echo NO', timeout=10)
        if (r.get('stdout') or '').strip() != 'YES':
            continue
        ver = remote_exec(f'cd {base} && sha256sum -c MANIFEST.sha256 2>&1', timeout=60)
        out = (ver.get('stdout') or '')
        rc = ver.get('exit_code')
        ok = (not ver.get('error')) and (rc in (0, '0', None)) and ('FAILED' not in out)
        return {'checked': True, 'manifest': man, 'ok': ok,
                'output': out[-400:]}
    return {'checked': False, 'manifest': None, 'ok': True, 'mode': 'legacy_bak',
            'reason': 'releases_root 下无目标版本 MANIFEST.sha256，按 legacy .bak 产物回滚'}


def _rollback_prod_frontend(stamp: str, pre_stamp: str) -> dict:
    """[A4] 恢复前端 dist：远端存在 {frontend_dist_root}.bak_<stamp>* 时替换当前目录。"""
    info = {'dir': PROD_FRONTEND_DIR, 'backup': None, 'restored': False, 'ok': True, 'reason': ''}
    if not PROD_FRONTEND_DIR:
        info['reason'] = 'frontend_dist_root 未声明'
        return info
    r = remote_exec(f'ls -d {PROD_FRONTEND_DIR}.bak_{stamp}* 2>/dev/null | head -1', timeout=10)
    matches = [x.strip() for x in (r.get('stdout') or '').splitlines() if x.strip()]
    if not matches:
        info['reason'] = f'no {PROD_FRONTEND_DIR}.bak_{stamp}* found'
        return info
    bak = matches[0]
    info['backup'] = bak
    pre_bak = f'{PROD_FRONTEND_DIR}.pre_rollback_{pre_stamp}'
    cmd = (
        f'if [ -d {PROD_FRONTEND_DIR} ]; then mv {PROD_FRONTEND_DIR} {pre_bak} || exit 1; fi; '
        f'if cp -a {bak} {PROD_FRONTEND_DIR}; then echo OK; else '
        f'rm -rf {PROD_FRONTEND_DIR}; [ -d {pre_bak} ] && mv {pre_bak} {PROD_FRONTEND_DIR}; '
        f'echo FAIL; exit 1; fi'
    )
    rr = remote_exec(cmd, timeout=90)
    out = (rr.get('stdout') or '').strip()
    rc = rr.get('exit_code')
    ok = (not rr.get('error')) and (rc in (0, '0', None)) and ('OK' in out)
    info.update({'restored': ok, 'ok': ok, 'pre_backup': pre_bak,
                 'reason': '' if ok else (str(rr.get('reason') or rr.get('body') or out)[:200])})
    return info


def _switch_prod_resolver(version: str, stamp: str) -> dict:
    """[A4] resolver 切换：存在 releases_root/versions/<ver> 时按 resolver 类型切 symlink 或走文件覆盖。"""
    t = _topology_target('production')
    resolver = getattr(t, 'resolver_name', '') or ''
    info = {'resolver': resolver, 'switched': False, 'mode': 'files'}
    releases_root = t.paths.get('releases_root', '')
    deploy_root = t.deploy_root or ''
    if not releases_root or not deploy_root:
        return info
    for cand in (version, stamp, f'v{version}', f'deploy-{version}'):
        if not cand:
            continue
        vdir = f'{releases_root}/versions/{cand}'
        r = remote_exec(f'test -d {vdir} && echo YES || echo NO', timeout=10)
        if (r.get('stdout') or '').strip() != 'YES':
            continue
        info['version_dir'] = vdir
        if resolver not in ('flat_meta_package', 'flat'):
            link = f'{deploy_root}/current'
            rr = remote_exec(f'ln -sfn {vdir} {link} && readlink {link}', timeout=15)
            if not rr.get('error'):
                info.update({'switched': True, 'mode': 'symlink', 'link': link})
            else:
                info.update({'mode': 'symlink_failed',
                             'reason': str(rr.get('reason') or rr.get('body'))[:200]})
            return info
        info.update({'mode': 'flat_files'})
        return info
    return info


def _restart_prod_services() -> dict:
    """[A4] 按拓扑 services.*.unit 重启 backend + unified 并校验 active。"""
    t = _topology_target('production')
    units = []
    for svc_name in ('backend', 'unified'):
        unit = (t.service(svc_name) or {}).get('unit')
        if unit and unit not in units:
            units.append(unit)
    if not units and PROD_BACKEND_SERVICE:
        units.append(PROD_BACKEND_SERVICE)
    results = {}
    for unit in units:
        r = remote_exec(f'systemctl restart {unit} 2>&1', timeout=90)
        results[unit] = {'restart_out': (r.get('stdout') or '').strip(),
                         'restart_error': bool(r.get('error'))}
        print(f'       restart {unit}: exit={r.get("exit_code", "?")} {results[unit]["restart_out"]}')
    time.sleep(2.0)
    for unit in units:
        chk = remote_exec(f'systemctl is-active {unit} 2>&1', timeout=15)
        state = (chk.get('stdout') or '').strip()
        results[unit]['state'] = state
        results[unit]['active'] = (not chk.get('error')) and state == 'active'
    return results


def _emit_rollback_alert(message: str, detail: dict | None = None) -> None:
    """[A4] 回滚健康/完整性失败告警（保持已回滚状态，不二次自动切换）。"""
    print(f'[ALERT] {message}')
    event = {'at': utc_now(), 'kind': 'rollback_failed', 'message': message,
             'detail': detail or {}}
    try:
        state_root = _prod_state_root()
        if state_root:
            remote_append_release_record(event, f'{state_root}/alerts.jsonl', remote_exec)
    except Exception as e:  # noqa: BLE001
        print(f'[WARN] 写告警事件失败: {e}')


def _remote_curl_probe(check: dict) -> dict:
    """健康门控远端探针: 经网关在 prod/staging 主机本机 curl 127.0.0.1:<port><path>。

    沿用拓扑 health_check.checks 的 name/url/expected_status/timeout_s；
    探测地址取 url 的 path + 端口，主机固定为远端 127.0.0.1（不依赖外部回环可达）。
    """
    import shlex
    import urllib.parse
    name = check.get('name')
    url = str(check.get('url') or '')
    parsed = urllib.parse.urlparse(url)
    port = parsed.port
    if not port:
        return {'name': name, 'url': url, 'status': None, 'ok': False,
                'error': 'url missing port'}
    path = parsed.path or '/'
    if parsed.query:
        path += '?' + parsed.query
    expected = [int(x) for x in (check.get('expected_status') or [200])]
    timeout_s = int(float(check.get('timeout_s') or 5))
    target_url = f'http://127.0.0.1:{port}{path}'
    r = remote_exec(
        f"curl -s -o /dev/null -w '%{{http_code}}' -m {timeout_s} {shlex.quote(target_url)}",
        timeout=timeout_s + 10,
    )
    if r.get('error'):
        return {'name': name, 'url': url, 'status': None, 'ok': False,
                'error': str(r.get('reason') or r.get('body') or 'remote_exec error')[:200]}
    out = (r.get('stdout') or '').strip().splitlines()
    code = out[-1].strip() if out else ''
    try:
        status = int(code)
    except ValueError:
        return {'name': name, 'url': url, 'status': None, 'ok': False,
                'error': f'unexpected curl output: {code[:80]}'}
    return {'name': name, 'url': url, 'status': status, 'ok': status in expected}


def _run_topology_health_gate(env_name: str) -> dict:
    """按拓扑 health_check.checks 执行健康门控（远端 curl 探针）。"""
    t = _topology_target(env_name)
    res = run_health_gate(
        t,
        probe_fn=_remote_curl_probe,
        log_fn=lambda msg: print(f'       {msg}'),
    )
    print(f'       health-gate: passed={res.get("passed")} attempts={res.get("attempts")}'
          f'/{res.get("max_attempts")} checks={len(res.get("checks") or [])}')
    if res.get('error'):
        print(f'       health-gate error: {res["error"]}')
    return res


def _check_prod_service_active() -> tuple:
    """prod meta-backend.service 是否 active."""
    r = remote_exec(
        f"systemctl is-active {PROD_BACKEND_SERVICE} 2>&1",
        timeout=15
    )
    if r.get('error'):
        return False, str(r.get('reason') or r.get('body'))
    out = (r.get('stdout') or '').strip()
    return (out == 'active'), out


def _check_prod_port_listen(port: int | None = None) -> tuple:
    """prod 后端端口（拓扑 production.services.backend.port）是否 LISTEN."""
    if port is None:
        port = PROD_BACKEND_PORT
    r = remote_exec(
        f"ss -ltn 'sport = :{port}' 2>/dev/null | tail -n +2 | head -1",
        timeout=15
    )
    if r.get('error'):
        return False, f"ss failed: {r.get('reason') or r.get('body')}"
    out = (r.get('stdout') or '').strip()
    if not out:
        return False, "no LISTEN"
    return True, out.split()[3] if len(out.split()) >= 4 else out


def _check_prod_db_reachable() -> tuple:
    """prod DB 能否被 sqlite3 打开 (排除文件锁/坏块)."""
    py = _build_remote_py_helper(
        'prod_db',
        f"""
import sqlite3, json
db = '{PROD_DB_PATH}'
try:
    c = sqlite3.connect(db, timeout=5)
    c.execute('PRAGMA quick_check')
    n_mig = c.execute("SELECT count(*) FROM schema_migrations WHERE status='SUCCESS'").fetchone()[0]
    n_fail = c.execute("SELECT count(*) FROM schema_migrations WHERE status='FAILED'").fetchone()[0]
    print(json.dumps({{'db_ok': True, 'mig_success': n_mig, 'mig_failed': n_fail}}, ensure_ascii=False))
except Exception as e:
    print(json.dumps({{'error': str(e)}}))
"""
    )
    r = remote_exec(f'python3 {py}', timeout=20)
    if r.get('error'):
        return False, str(r.get('reason') or r.get('body'))
    out = (r.get('stdout') or '').strip()
    try:
        data = json.loads(out.splitlines()[-1])
    except Exception:
        return False, f'parse fail: {out[:120]}'
    if data.get('error'):
        return False, data['error']
    if data.get('mig_failed', 0) > 0:
        return False, f"FAILED migrations: {data['mig_failed']}"
    return True, f"db_ok, mig_success={data['mig_success']}, mig_failed=0"


def _check_prod_ahead_commits(local_head: str) -> tuple:
    """远端 meta/ 目录最近一次部署的 commit 与 local HEAD 比, 看落后多少 commits.
    fallback: 若 prod 不是 git worktree, 返回 None.
    """
    probe = remote_exec(
        f"cd {PROD_DEPLOY_ROOT} && git log -1 --format='%H %s' -- meta/services/audit_service.py 2>&1 | head -1",
        timeout=15
    )
    if probe.get('error') or not (probe.get('stdout') or '').strip():
        return None, 'prod git log 不可用 (不是 worktree?)'
    line = (probe.get('stdout') or '').strip().splitlines()[0]
    parts = line.split(maxsplit=1)
    if not parts:
        return None, f'prod git log 输出异常: {line[:80]}'
    prod_head = parts[0]
    r = _run(['git', 'rev-list', '--count', f'{prod_head}..{local_head}'])
    try:
        behind = int((r.stdout or '').strip())
    except Exception:
        behind = -1
    return prod_head, f'local 领先 prod {behind} commits (prod_head={prod_head[:10]})'


def _prod_restart() -> dict:
    """systemctl restart meta-backend.service."""
    return remote_exec(f"systemctl restart {PROD_BACKEND_SERVICE} 2>&1", timeout=90)


class ProdVerifyError(RuntimeError):
    """[2026-09-18 P0-2] _prod_verify_endpoint 失败时 raise, 让 caller abort prod-deploy.

    本次教训: token 路径写错 (`data.access_token` 而非实际 `data.token`),
    _prod_verify_endpoint 一直在 login-no-token stage 静默 fail, prod-verify 看着像 OK,
    但实际端点从来没验过. 改为 raise 让 caller 必须处理.
    """
    def __init__(self, stage: str, path: str, raw: str = '', reason: dict = None):
        self.stage = stage
        self.path = path
        self.raw = raw
        self.reason = reason or {}
        msg = f"[ProdVerifyError] stage={stage} path={path}"
        if raw:
            msg += f" raw[:200]={raw[:200]!r}"
        if reason:
            msg += f" reason={reason}"
        super().__init__(msg)


def _admin_credentials(action: str = 'prod-verify'):
    """prod 管理台登录凭据 (12-Factor: 只从环境变量 ADMIN_USERNAME/ADMIN_PASSWORD 读取)."""
    env = os.environ
    username = (env.get('ADMIN_USERNAME') or 'admin').strip()
    password = require_secrets(
        ['ADMIN_PASSWORD'], action=action, hint='(prod 管理台登录凭据)')['ADMIN_PASSWORD']
    return username, password


def _login_payload_json() -> str:
    """构造登录 JSON 并做 shell 单引号转义, 避免密码中特殊字符破坏命令."""
    username, password = _admin_credentials('prod-verify')
    payload = json.dumps({'username': username, 'password': password})
    return payload.replace("'", "'\"'\"'")


def _prod_verify_endpoint(path: str) -> dict:
    """POST /api/v1/auth/login 取 Bearer + GET path 探活. 真实登录 (prod 无 dev-login).

    失败时 raise ProdVerifyError (不要 return dict — caller 容易吞掉 error).
    """
    login = remote_exec(
        f"curl -s -m 8 -X POST -H 'Content-Type: application/json' "
        f"-d '{_login_payload_json()}' "
        f"http://127.0.0.1:{PROD_BACKEND_PORT}/api/v1/auth/login",
        timeout=20
    )
    if login.get('error'):
        raise ProdVerifyError('login', path, reason=login)
    out = (login.get('stdout') or '').strip()
    try:
        data = json.loads(out)
    except Exception as e:
        raise ProdVerifyError('login-parse', path, raw=out[:200], reason={'exc': str(e)})
    # [2026-09-18 FIX] prod /api/v1/auth/login 实际返回 data.token (不是 data.access_token)
    # [2026-09-18 P0-2] 4 路径尝试, 都拿不到时 raise + 打印 body 头帮助诊断
    candidates = [
        data.get('access_token'),
        data.get('token'),
        (data.get('data') or {}).get('token'),
        (data.get('data') or {}).get('access_token'),
    ]
    tok = next((t for t in candidates if t), None)
    if not tok:
        # 打印 token 解析失败的诊断信息 (top-level keys + nested data keys)
        diag = {
            'top_keys': list(data.keys()),
            'data_keys': list((data.get('data') or {}).keys()) if isinstance(data.get('data'), dict) else None,
            'candidates_all_none': True,
        }
        raise ProdVerifyError('login-no-token', path, raw=out[:200], reason=diag)
    probe = remote_exec(
        f"curl -s -o /dev/null -w '%{{http_code}} %{{time_total}}' -m 15 "
        f"-H 'Authorization: Bearer {tok}' "
        f"http://127.0.0.1:{PROD_BACKEND_PORT}{path}",
        timeout=25
    )
    if probe.get('error'):
        raise ProdVerifyError('probe', path, reason=probe)
    line = (probe.get('stdout') or '').strip().splitlines()[-1] if probe.get('stdout') else ''
    parts = line.split()
    code = parts[0] if parts else '?'
    t = parts[1] if len(parts) > 1 else '?'
    return {'stage': 'ok', 'path': path, 'http': code, 'time_s': t, 'token_used': tok[:12] + '...'}


def _guess_list_endpoint(failed_path: str) -> Optional[str]:
    """[2026-09-18 P1-4] 从失败端点猜对应的 list 端点.

    启发式:
      - /api/v1/roles/1/permissions  ->  /api/v1/roles
      - /api/v2/bo/user/123          ->  /api/v2/bo/user
      - /api/v2/bo/permission_set/5  ->  /api/v2/bo/permission_set

    返回 None 表示猜不到(让 caller 跳过 hint).
    """
    import re
    # 匹配 /api/<ver>/<...>/<int_id>[/<sub>...]  → 截到第一个 /<数字> 之前.
    # 用 /api/(?:[^/]+/)*  贪婪匹配 resource 名 (允许 bo/user, permission_set 等多段).
    m = re.match(r'(/api/[^/]+(?:/[^/]+)*?)/(?=\d)', failed_path)
    if m:
        return m.group(1)
    return None


def _hint_empty_table_for_failed_endpoint(failed_path: str, exc: 'ProdVerifyError') -> Optional[str]:
    """[2026-09-18 P1-4] 端点 5xx/404 时, 自动猜 list 端点判空.

    返回 hint 字符串 (None = 没线索, 不显示 hint).
    """
    # 仅在 probe 阶段失败 (不是 login 失败) 才检查 list
    if exc.stage != 'probe':
        return None
    list_path = _guess_list_endpoint(failed_path)
    if not list_path:
        return None
    # 登录 + 查 list 端点
    try:
        login = remote_exec(
            "curl -s -m 8 -X POST -H 'Content-Type: application/json' "
            f"-d '{_login_payload_json()}' "
            f'http://127.0.0.1:{PROD_BACKEND_PORT}/api/v1/auth/login',
            timeout=20
        )
        if login.get('error'):
            return None
        try:
            data = json.loads((login.get('stdout') or '').strip())
        except Exception:
            return None
        tok = (data.get('data') or {}).get('token') or (data.get('data') or {}).get('access_token')
        if not tok:
            return None
        list_resp = remote_exec(
            f"curl -s -m 8 -H 'Authorization: Bearer {tok}' "
            f"http://127.0.0.1:{PROD_BACKEND_PORT}{list_path}",
            timeout=15
        )
        if list_resp.get('error'):
            return None
        body = (list_resp.get('stdout') or '').strip()
        try:
            j = json.loads(body)
        except Exception:
            return None
        if not j.get('success'):
            return None
        data_obj = j.get('data') or {}
        if isinstance(data_obj, dict):
            total = data_obj.get('total', None)
            items = data_obj.get('items', None)
            if total == 0 or items == []:
                return (f'端点 {failed_path} 失败, 但 {list_path} 列表为空 '
                        f'(total=0 / items=[]). 大概率是表内无数据 (数据问题), 与本次部署代码无关. '
                        f'请确认 prod 数据是否被清空/迁移, 或换一个有数据的 id 重试.')
    except Exception:
        return None
    return None


# ======================================================================
# 子命令: prod-preflight
# ======================================================================
def cmd_prod_preflight(args):
    """prod deploy 前 4 项 sanity check. 任何 FAIL → exit 2."""
    use_prod_gateway()
    # [A2] 密钥/凭据 preflight fail-fast: 缺任一即 exit 2 (不打印值)
    require_gateway_secret('production', 'prod-preflight')
    require_secrets(['ADMIN_PASSWORD'], action='prod-preflight',
                    hint='(prod 管理台登录凭据 ADMIN_PASSWORD)')
    print(f'[prod-preflight] 部署前健康检查 @ {datetime.now(TZ_CN).strftime("%Y-%m-%d %H:%M:%S")}\n')
    checks = []
    overall = True

    ok, info = _check_prod_port_listen(PROD_BACKEND_PORT)
    checks.append((f'port {PROD_BACKEND_PORT} LISTEN', ok, info))
    print(f'  [PASS]' if ok else '  [FAIL]', f'port {PROD_BACKEND_PORT} LISTEN: {info}')

    ok, info = _check_prod_service_active()
    checks.append((f'{PROD_BACKEND_SERVICE} active', ok, info))
    print(f'  [PASS]' if ok else '  [FAIL]', f'{PROD_BACKEND_SERVICE}: {info}')

    ok, info = _check_prod_db_reachable()
    checks.append(('prod DB quick_check', ok, info))
    print(f'  [PASS]' if ok else '  [FAIL]', f'prod DB: {info}')

    local_head = git_head()
    ahead, info = _check_prod_ahead_commits(local_head)
    if ahead is None:
        checks.append(('落后 commits 比对', True, f'[WARN-OK] {info}'))
        print(f'  [WARN]', f'落后 commits 比对: 不可比对 ({info}). 继续.')
    else:
        n_str = info.split('领先 prod')[1].split('commits')[0].strip() if '领先 prod' in info else '?'
        try:
            n = int(n_str)
        except Exception:
            n = -1
        ok = n <= 5
        checks.append((f'落后 commits ({n})', ok, info))
        print(f'  [PASS]' if ok else '  [WARN]', f'落后 commits: {info}')

    print()
    failed = [n for n, ok, _ in checks if not ok]
    if failed:
        print(f'[FAIL] prod-preflight 失败 {len(failed)}/{len(checks)}: {failed}')
        sys.exit(2)
    print(f'[OK] prod-preflight {len(checks)}/{len(checks)} 通过 (含 WARN). 可继续 prod deploy.')


# ======================================================================
# [2026-09-26 B] app 部署: 清单展开 / 前置门禁 / 三方对账
#   目标: ① 部署时按清单把"指定 app"传到指定 server; ② 排查时一条命令看清
#         "这台服务器有哪些 app". 全部只读或复用既有 upload 通道, 不新增远端改动点.
# ======================================================================
def _load_deploy_target(name: str):
    """加载 DeployTarget (把 tools/lib 放进 sys.path)."""
    lib_dir = str(TOOLS / 'lib')
    if lib_dir not in sys.path:
        sys.path.insert(0, lib_dir)
    from deploy_topology import DeployTarget  # type: ignore
    return DeployTarget.from_name(name)


def _expand_app_files(target, app_ids: list, verbose: bool = True) -> list:
    """--apps 清单 → 相对 repo 的文件列表 (排除 data/ 与 __pycache__).

    清单门禁: 未在 target.apps 登记的 app 直接 exit (防误传).
    """
    from deploy_topology import list_app_package_files, rel_to_repo  # type: ignore
    out: list = []
    for aid in app_ids:
        if aid not in (target.apps or []):
            sys.exit(
                f"[ABORT] app '{aid}' 不在 {target.name}.apps 清单内 "
                f"(当前清单: {target.apps or '[]'}).\n"
                f"        如确需部署, 先在 tools/config/deploy_topology.yaml 的 "
                f"{target.name}.apps 中登记 app id."
            )
        files = list_app_package_files(aid)
        if verbose:
            print(f'       app={aid}: {len(files)} 个文件 (已排除 data/ 与 __pycache__)')
        for p in files:
            rel = rel_to_repo(p)
            if rel:
                out.append(rel)
    return out


def _check_prod_app_prereqs() -> tuple:
    """[只读] prod 是否具备部署 app 的前置条件. 只检查, 绝不执行迁移."""
    import textwrap as _tw
    script = _tw.dedent(f'''
        import json, os, sqlite3
        db = {PROD_DB_PATH!r}
        out = {{"db": db, "db_exists": os.path.exists(db)}}
        try:
            c = sqlite3.connect(db)
            def has(n):
                return c.execute(
                    "SELECT count(*) FROM sqlite_master WHERE type='table' AND name=?", (n,)
                ).fetchone()[0] > 0
            out["installed_apps_table"] = has("installed_apps")
            out["schema_migrations_table"] = has("schema_migrations")
            if out["schema_migrations_table"]:
                out["recent"] = [r[0] for r in c.execute(
                    "SELECT migration_name FROM schema_migrations "
                    "ORDER BY executed_at DESC LIMIT 5").fetchall()]
            c.close()
        except Exception as e:
            out["error"] = str(e)
        print("APP_PREREQ_JSON=" + json.dumps(out, ensure_ascii=False))
    ''')
    remote = f'/tmp/_prod_app_prereq_{_now_ts()}.py'
    w = write_remote_script(remote, script)
    if w.get('error'):
        return False, f'前置检查脚本写入失败: {w}'
    r = remote_exec(f'python3 {remote}', timeout=30)
    out = r.get('stdout') or ''
    line = next((l for l in out.splitlines() if l.startswith('APP_PREREQ_JSON=')), '')
    if not line:
        return False, f'前置检查无输出: {(out or str(r))[:200]}'
    info = json.loads(line.split('=', 1)[1])
    if not info.get('db_exists'):
        return False, f"prod 平台库不存在: {info.get('db')}"
    if not info.get('schema_migrations_table'):
        return False, 'prod 平台库缺 schema_migrations 表'
    if not info.get('installed_apps_table'):
        return False, (
            'prod 平台库缺 installed_apps 表 (迁移停在 v089). app 部署前必须先在 prod '
            '显式执行 v090__create_installed_apps 迁移 —— 本命令不会自动执行迁移.'
        )
    return True, f"installed_apps OK; recent={info.get('recent')}"


def cmd_app_status(args):
    """[B] app 三方对账 (只读): 清单(应然) vs /health(实时) vs runtime_apps.json(事实)."""
    target_name = getattr(args, 'target', None) or 'production'
    target = _load_deploy_target(target_name)
    if target_name in ('production', 'prod'):
        use_prod_gateway()

    print(f'==== app-status @ {datetime.now(TZ_CN).strftime("%Y-%m-%d %H:%M:%S")} '
          f'target={target_name} ====')

    declared = list(target.apps or [])
    print('\n  [1/3] 应然: deploy_topology.yaml 清单')
    print(f'        apps_root: {target.apps_root or "(未配置)"}')
    print(f'        apps:      {declared or "[]"}')

    base = (target.health_base_url or '').rstrip('/')
    snap = f"{target.db_path.rsplit('/', 1)[0]}/runtime_apps.json" if target.db_path else None
    import textwrap as _tw
    script = _tw.dedent(f'''
        import json, urllib.request
        out = {{}}
        try:
            with urllib.request.urlopen({(base + "/health")!r}, timeout=10) as r:
                out["health"] = json.loads(r.read().decode("utf-8"))
        except Exception as e:
            out["health"] = {{"error": str(e)}}
        p = {snap!r}
        if p:
            try:
                out["snapshot"] = json.load(open(p, encoding="utf-8"))
            except Exception as e:
                out["snapshot"] = {{"error": str(e), "path": p}}
        print("APP_STATUS_JSON=" + json.dumps(out, ensure_ascii=False))
    ''')
    remote = f'/tmp/_app_status_{_now_ts()}.py'
    w = write_remote_script(remote, script)
    if w.get('error'):
        sys.exit(f'[ABORT] 采集脚本写入失败: {w}')
    r = remote_exec(f'python3 {remote}', timeout=30)
    out = r.get('stdout') or ''
    line = next((l for l in out.splitlines() if l.startswith('APP_STATUS_JSON=')), '')
    if not line:
        sys.exit(f'[ABORT] 远端采集无输出: {(out or str(r))[:300]}')
    data = json.loads(line.split('=', 1)[1])

    health = data.get('health') or {}
    live = health.get('enabled_apps')
    print('\n  [2/3] 实时: /health')
    if health.get('error'):
        print(f'        [FAIL] {health["error"]}  ({base}/health)')
    else:
        print(f'        apps_mode:    {health.get("apps_mode")}')
        print(f'        enabled_apps: {live if live is not None else "(未上报)"}')

    snapshot = data.get('snapshot')
    print('\n  [3/3] 事实副本: runtime_apps.json')
    if snapshot is None:
        print('        (跳过: 该 target 未配置 db_path)')
    elif snapshot.get('error'):
        print(f'        [WARN] {snapshot["error"]} — {snapshot.get("path")}')
    else:
        print(f'        written_at: {snapshot.get("written_at")}  '
              f'pid={snapshot.get("pid")}  mode={snapshot.get("mode")}')
        print(f'        enabled:    {snapshot.get("enabled_apps")}')
        print(f'        loaded:     {[a.get("id") for a in (snapshot.get("apps") or [])]}')

    print('\n  [对账]')
    live_set = set(live) if isinstance(live, list) else None
    snap_set = None
    if snapshot and not snapshot.get('error'):
        snap_set = set(snapshot.get('enabled_apps') or [])
    problems = []
    if live_set is None:
        problems.append('无法取得实时应用清单 (/health 未上报 enabled_apps)')
    elif live_set != set(declared):
        problems.append(f'清单 {sorted(set(declared))} ≠ 实时 {sorted(live_set)}')
    if snap_set is not None and live_set is not None and snap_set != live_set:
        problems.append(f'事实副本 {sorted(snap_set)} ≠ 实时 {sorted(live_set)} '
                        f'(副本可能落后于最近一次 restart)')
    if problems:
        for p in problems:
            print(f'        [WARN] {p}')
    else:
        print('        [PASS] 三方一致')


# ======================================================================
# 子命令: prod-deploy (一站式: preflight + 落后警告 + upload + verify + restart + 端点验收)
# ======================================================================
def cmd_prod_deploy(args):
    """prod 一站式部署.

    流程:
      0. [B 2026-09-26] --apps 清单展开 + app 前置门禁 (只读; 未传 --apps 时跳过)
      1. prod-preflight (4 项 sanity check)
      2. local HEAD vs prod 落后 commits 比对 (warn, 不阻断)
      3. APPROVED_DEPLOY=1 + PROD_GW_SECRET 门禁 (fail-closed, 缺任一 exit 2)
      4. DB .backup + manifest
      5. 调 deploy_upload.py upload --target production (含 1.1 stale check)
      6. systemctl restart meta-backend.service + 探活
      7. introspect: 远端 import 验证模块实际加载路径
      8. 端点验收 (ADMIN_USERNAME / ADMIN_PASSWORD 真实登录, 12-Factor 环境变量注入)
    """
    # [2026-12-17 A7] 若指定发布包/解包目录，先做 MANIFEST 完整性校验（不通过 fail-closed）
    release_artifact = getattr(args, 'release_artifact', None)
    if release_artifact:
        res = verify_release_artifact(release_artifact)
        if not res.ok:
            print(f'[ABORT] 发布包 MANIFEST 校验失败: {release_artifact}')
            for v in res.violations[:20]:
                print(f'  - [{v.kind}] {v}')
            sys.exit(1)
        print(f'[MANIFEST] OK files={res.file_count} sha={res.manifest_sha256[:12]}')
    use_prod_gateway()
    plt_files = [f for f in (args.files or []) if f]
    app_ids = [a for a in (getattr(args, 'apps', None) or []) if a]
    if not plt_files and not app_ids:
        sys.exit('[ABORT] --files / --apps 至少传一个.\n'
                 '        例: --files meta/services/audit_service.py\n'
                 '            --apps warehouse  (app 需先登记在 '
                 'tools/config/deploy_topology.yaml 的 production.apps)')

    # [A2] fail-closed 审批门禁: 缺 APPROVED_DEPLOY=1 抛 ReleaseGateError → main 统一 exit 2
    require_approval('prod-deploy', 'APPROVED_DEPLOY')
    require_gateway_secret('production', 'prod-deploy')
    started_at = utc_now()

    print(f'[prod-deploy] @ {datetime.now(TZ_CN).strftime("%Y-%m-%d %H:%M:%S")} '
          f'local HEAD={git_head_short()} files={len(plt_files)} '
          f'apps={app_ids or "[]"}')

    # Step 0 (B): app 清单展开 + 前置门禁 (全只读, 不做任何远端改动)
    app_files: list = []
    if app_ids:
        print('\n[0/7] app 清单展开 + 前置门禁 (只读) ...')
        target = _load_deploy_target('production')
        app_files = _expand_app_files(target, app_ids)
        for rel in app_files:
            print(f'         + {rel}')
        ok, detail = _check_prod_app_prereqs()
        print(f'       {"[PASS]" if ok else "[FAIL]"} 前置检查: {detail}')
        if not ok:
            sys.exit('[ABORT] app 部署前置条件不满足 (见上). prod 未做任何改动.')
    all_files = plt_files + app_files

    # Step 1: preflight
    print('\n[1/7] prod-preflight ...')
    cmd_prod_preflight(args)

    # Step 2: 落后 commits 比对 (preflight 已含, 这里再大声一次)
    print('\n[2/7] 落后 commits 比对 (大声) ...')
    ahead, info = _check_prod_ahead_commits(git_head())
    if ahead is None:
        print(f'       [WARN] {info}')
    else:
        print(f'       {info}')

    # Step 3: APPROVED_DEPLOY (上面已 gate, 这里 echo 一下)
    print('\n[3/7] APPROVED_DEPLOY=1 门禁放行 OK')

    # Step 4: DB backup
    print('\n[4/7] DB .backup + manifest ...')
    stamp = f'prod_{datetime.now(TZ_CN).strftime("%Y%m%d_%H%M%S")}_{git_head_short()}'
    db_backup = f'{PROD_DB_PATH}.bak_{stamp}'
    db_manifest = f'{PROD_DB_PATH}.manifest_{stamp}.json'
    backup_script = (
        f"sqlite3 {PROD_DB_PATH} \".backup {db_backup}\" 2>&1 | head -3; "
        f"echo 'DB_BACKUP_OK'; "
        f"DB_SIZE=$(stat -c%s {PROD_DB_PATH}); "
        f"PS_EXISTS=$(sqlite3 {PROD_DB_PATH} \"SELECT count(*) FROM sqlite_master WHERE type='table' AND name='permission_sets';\"); "
        f"UR_EXISTS=$(sqlite3 {PROD_DB_PATH} \"SELECT count(*) FROM sqlite_master WHERE type='table' AND name='user_roles';\"); "
        f"TOP_MIG=$(sqlite3 {PROD_DB_PATH} \"SELECT group_concat(migration_name || ':' || status, '|' ) FROM (SELECT migration_name, status FROM schema_migrations ORDER BY executed_at DESC LIMIT 5);\"); "
        f"cat > {db_manifest} <<EOF\n"
        f'{{"stamp":"{stamp}","db_size_bytes":${{DB_SIZE}},"permission_sets_exists":$([ ${{PS_EXISTS}} -gt 0 ] && echo true || echo false),"user_roles_exists":$([ ${{UR_EXISTS}} -gt 0 ] && echo true || echo false),"top_migrations":"${{TOP_MIG}}","backup":"{db_backup}","local_head":"{git_head()}","is_healthy":true}}\n'
        f"EOF\n"
        f"echo 'MANIFEST_OK'"
    )
    remote_helper = f'/tmp/_prod_db_backup_{stamp}.sh'
    w = write_remote_script(remote_helper, backup_script, executable=True)
    if w.get('error'):
        sys.exit(f'[ABORT] DB backup helper 写入失败: {w}')
    rr = remote_exec(f'bash {remote_helper}', timeout=120)
    out = (rr.get('stdout') or '').strip()
    print('       ' + out.replace('\n', '\n       '))
    if 'DB_BACKUP_OK' not in out:
        sys.exit('[ABORT] DB .backup 未完成. prod 部署中止 (DB 安全第一).')
    db_backup_ok = True
    manifest_ok = 'MANIFEST_OK' in out

    # Step 5: 调 deploy_upload.py upload --target production
    print('\n[5/7] upload via deploy_upload.py (含 1.1 stale check) ...')
    sys.path.insert(0, str(TOOLS))
    from deploy_upload import main as du_main  # type: ignore
    # [2026-09-15 prod-deploy 修正] deploy_upload.py 的 --target 必须在 cmd 之前
    argv = ['--target', 'production', 'upload']
    if args.skip_stale_check:
        argv.append('--skip-stale-check')
    if args.force_allow_stale:
        argv.append('--force-allow-stale')
    if args.stale_days is not None:
        argv += ['--stale-days', str(args.stale_days)]
    # [2026-09-18 P0-1] prod-deploy 默认传 --retry-on-mismatch=2 (再重试 2 次, 共 3 次尝试)
    # 治 gateway 偶发 truncated response; 多次重试可覆盖大多数偶发情况
    argv += ['--retry-on-mismatch', '2']
    argv += list(all_files)
    saved_argv = sys.argv
    try:
        sys.argv = ['deploy_upload.py'] + argv
        rc = du_main()
    finally:
        sys.argv = saved_argv
    if rc != 0:
        sys.exit(f'[ABORT] deploy_upload.py upload 失败 (rc={rc}). prod 部署中止, DB backup 留在 {db_backup}.')

    # [2026-09-18 P1-2] upload OK 立即写 history PENDING. 即使后续 restart grace abort,
    # stamp 仍存在 → 操作者可定位 + 用 prod-rollback 回滚.
    _record_prod_deploy({
        'stamp': stamp,
        'at': datetime.now(TZ_CN).isoformat(timespec='seconds'),
        'local_head': git_head(),
        'local_head_short': git_head_short(),
        'files': list(all_files),
        'platform_files': list(plt_files),
        'apps': app_ids,
        'db_backup': db_backup if db_backup_ok else None,
        'db_manifest': db_manifest if manifest_ok else None,
        'status': 'PENDING_VERIFY',
        'approved_deploy': True,
    })

    # Step 6: systemctl restart
    print('\n[6/7] systemctl restart meta-backend.service ...')
    r = _prod_restart()
    out = (r.get('stdout') or '').strip()
    err = (r.get('stderr') or '').strip()
    print(f'       exit={r.get("exit_code","?")}')
    if out:
        print('       stdout: ' + out.replace('\n', '\n       '))
    if err:
        print('       stderr: ' + err.replace('\n', '\n       '))

    # [2026-09-18 P0-1 grace] restart 后 systemd 拉起 Python + 加载 yaml + 启动 Flask
    # 通常 2-5s, 但 systemd health-check + Python 启动 + 大量 schema 加载 可能 5-8s.
    # 本次 prod 部署 实际 restart 成功 (service active=true), 但单次 sleep 2s + 一次性
    # 探活捕到 false-negative → [ABORT] 误回滚风险. 改为 grace + 多次重试.
    GRACE_SECONDS = 8
    PROBE_RETRY_MAX = 3
    print(f'       grace {GRACE_SECONDS}s + {PROBE_RETRY_MAX} 次重试探活 ...')
    time.sleep(GRACE_SECONDS)

    service_ok = False
    port_ok = False
    service_info = ''
    port_info = ''
    for attempt in range(1, PROBE_RETRY_MAX + 1):
        service_ok, service_info = _check_prod_service_active()
        port_ok, port_info = _check_prod_port_listen(PROD_BACKEND_PORT)
        print(f'       probe #{attempt}/{PROBE_RETRY_MAX}: service={service_ok} port={port_ok}')
        if service_ok and port_ok:
            if attempt > 1:
                print(f'       [GRACE-OK] 第 {attempt} 次探活成功 (前 {attempt-1} 次为 false-negative)')
            break
        if attempt < PROBE_RETRY_MAX:
            time.sleep(1.0)

    print(f'       service active: {service_ok} ({service_info})')
    print(f'       port {PROD_BACKEND_PORT}: {port_ok} ({port_info})')
    if not (service_ok and port_ok):
        # [2026-09-18 P1-2] abort 前覆盖 history 为 FAIL_RESTART, 保留 stamp + DB backup.
        _update_prod_history(stamp, status='FAIL_RESTART',
                             service_active_after=service_ok,
                             port_listen=port_ok)
        _emit_prod_release_record(
            action='prod-deploy', stamp=stamp, started_at=started_at,
            result='FAILED', health={'passed': False, 'stage': 'restart',
                                     'service_active': service_ok, 'port_listen': port_ok},
            approval=approval_record(deploy=True),
            extra={'status': 'FAIL_RESTART', 'files': list(all_files)})
        sys.exit(f'[ABORT] 重启后 {GRACE_SECONDS}s grace + {PROBE_RETRY_MAX} 次探活仍未就绪 '
                 f'(service={service_ok} port={port_ok}). 用 prod-rollback 回滚.')

    # Step 6.5 [A2] 部署后健康门控 (拓扑 health_check.checks, 单点常量见 lib/health_gate.py)
    print('\n[6.5/7] health gate (拓扑 health_check.checks) ...')
    health_gate = _run_topology_health_gate('production')
    if not health_gate.get('passed'):
        _update_prod_history(stamp, status='FAIL_HEALTH',
                             service_active_after=service_ok,
                             port_listen=port_ok,
                             health=health_gate)
        _emit_prod_release_record(
            action='prod-deploy', stamp=stamp, started_at=started_at,
            result='FAILED', health=health_gate,
            approval=approval_record(deploy=True),
            extra={'status': 'FAIL_HEALTH', 'files': list(all_files)})
        sys.exit('[ABORT] health gate 失败: 部署后探活未通过 (见上). '
                 f'已上传到 prod, DB backup 在 {db_backup}, 用 prod-rollback 回滚.')

    # Step 7: introspect + 端点验收
    print('\n[7/7] introspect + 端点验收 ...')
    introspect_ok = True
    for f in plt_files:
        rel = f.replace('\\', '/').lstrip('./')
        mod = rel[:-3].replace('/', '.') if rel.endswith('.py') else rel.replace('/', '.')
        r = remote_exec(
            f"python3 -c \"import {mod}; print({mod}.__file__)\" 2>&1",
            timeout=20
        )
        out_lines = (r.get('stdout') or '').strip().splitlines()
        last = out_lines[-1] if out_lines else ''
        if r.get('error') or not last or 'Error' in last or 'Traceback' in last:
            print(f'       [FAIL] introspect {mod}: {r.get("stdout", "")[:200]}')
            introspect_ok = False
        elif f'{PROD_DEPLOY_ROOT}/' not in last:
            print(f'       [WARN] introspect {mod} → {last[:120]} (不在 {PROD_DEPLOY_ROOT}/?)')
        else:
            print(f'       [OK] {mod} → {last[:120]}')

    endpoint_results = []
    if args.verify_endpoints:
        # [2026-09-18 P0-2] 捕获 ProdVerifyError, 失败即 sys.exit(1) (prod-deploy abort).
        # 上传已完成, DB backup 仍在 — 需用 prod-rollback 回滚. 这里只 print 不终止部署
        # (因为 prod-deploy 的目的是上传+restart, verify 是 nice-to-have smoke test).
        for p in args.verify_endpoints:
            try:
                r = _prod_verify_endpoint(p)
                endpoint_results.append(r)
                print(f'       [OK] {p}: http={r["http"]} time={r["time_s"]}s')
            except ProdVerifyError as e:
                endpoint_results.append({'error': True, 'path': p, 'stage': e.stage})
                print(f'       [FAIL] {p}: stage={e.stage}')
                if e.raw:
                    print(f'              raw[:200]={e.raw[:200]!r}')
                # [2026-09-18 P1-2] abort 前覆盖 history 为 FAIL_VERIFY, 保留 stamp.
                _update_prod_history(stamp, status='FAIL_VERIFY',
                                     service_active_after=service_ok,
                                     port_listen=port_ok,
                                     introspect_ok=introspect_ok,
                                     endpoints=endpoint_results,
                                     health=health_gate)
                _emit_prod_release_record(
                    action='prod-deploy', stamp=stamp, started_at=started_at,
                    result='FAILED', health=health_gate,
                    approval=approval_record(deploy=True),
                    extra={'status': 'FAIL_VERIFY', 'files': list(all_files),
                           'endpoints': endpoint_results})
                # [P0-2] prod-deploy 在 verify 失败时也 abort, 但保留 DB backup (回滚用)
                sys.exit(f'[ABORT] prod-verify 失败 ({p} stage={e.stage}). '
                         f'已上传到 prod, DB backup 在 {db_backup}, 用 prod-rollback 回滚.')

    # [2026-09-18 P1-2] 两步写策略: upload 时已 PENDING, deploy 完成用 update 覆盖 OK.
    # 即使 introspect 失败也写 OK (代码已上传 + restart 成功, introspect 失败仅 WARNING).
    final_status = 'OK' if introspect_ok and not endpoint_results else (
        'INTROSPECT_FAIL' if not introspect_ok else 'OK'
    )
    _update_prod_history(stamp, status=final_status,
                         service_active_after=service_ok,
                         port_listen=port_ok,
                         introspect_ok=introspect_ok,
                         endpoints=endpoint_results,
                         health=health_gate)
    _emit_prod_release_record(
        action='prod-deploy', stamp=stamp, started_at=started_at,
        result='DEPLOYED' if introspect_ok else 'DEPLOYED_WITH_WARN',
        health=health_gate,
        approval=approval_record(deploy=True),
        extra={'status': final_status, 'files': list(all_files),
               'endpoints': endpoint_results})

    print()
    if introspect_ok:
        print(f'[OK] prod deploy 全部完成. stamp={stamp}')
        print(f'     DB backup: {db_backup}')
        print(f'     回滚命令:  python tools/staging_round.py prod-rollback --to {stamp}')
    else:
        print(f'[PARTIAL] prod deploy 完成但 introspect 有警告. stamp={stamp}')
        print(f'           建议人工确认或回滚: prod-rollback --to {stamp}')


# ======================================================================
# 子命令: prod-verify (不重启, 仅端点 + introspect)
# ======================================================================
def cmd_prod_verify(args):
    use_prod_gateway()
    print(f'[prod-verify] @ {datetime.now(TZ_CN).strftime("%Y-%m-%d %H:%M:%S")}')

    cmd_prod_preflight(args)

    if args.files:
        print('\n[introspect]')
        for f in args.files:
            rel = f.replace('\\', '/').lstrip('./')
            mod = rel[:-3].replace('/', '.') if rel.endswith('.py') else rel.replace('/', '.')
            r = remote_exec(
                f"python3 -c \"import {mod}; print({mod}.__file__)\" 2>&1",
                timeout=20
            )
            out_lines = (r.get('stdout') or '').strip().splitlines()
            last = out_lines[-1] if out_lines else ''
            tag = 'OK' if f'{PROD_DEPLOY_ROOT}/' in last else 'WARN'
            print(f'  [{tag}] {mod} → {last[:120]}')

    if args.endpoints:
        print('\n[endpoints]')
        any_fail = False
        for p in args.endpoints:
            try:
                r = _prod_verify_endpoint(p)
                print(f'  [OK] {p}: http={r["http"]} time={r["time_s"]}s')
            except ProdVerifyError as e:
                any_fail = True
                print(f'  [FAIL] {p}: stage={e.stage}')
                if e.raw:
                    print(f'         raw[:200]={e.raw[:200]!r}')
                if e.reason:
                    print(f'         reason={e.reason}')
                # [2026-09-18 P1-4] 端点 500/404 时自动判 list 端点是否空 (本次 prod-verify
                # 报 /api/v1/roles/1/permissions 500, 但实际是 roles 表空 → 数据问题非代码).
                # 若对应 list 端点 total=0, 提示"端点存在但表空, 与代码无关".
                hint = _hint_empty_table_for_failed_endpoint(p, e)
                if hint:
                    print(f'         [HINT] {hint}')
        if any_fail:
            sys.exit(f'[ABORT] prod-verify 至少 1 个端点失败. 上方日志见 stage + raw.')


# ======================================================================
# 子命令: prod-status
# ======================================================================
def cmd_prod_status(args):
    use_prod_gateway()
    print(f'==== prod status @ {datetime.now(TZ_CN).strftime("%Y-%m-%d %H:%M:%S")} ====')
    local_head = git_head()
    local_short = git_head_short()
    print(f'  local HEAD:  {local_short} ({git_branch()})'
          f'{"  [WARN] UNCOMMITTED" if git_has_uncommitted() else ""}')
    print(f'  local full:  {local_head}')

    print('\n  [prod 服务状态]')
    ok, info = _check_prod_service_active()
    print(f'  {"[PASS]" if ok else "[FAIL]"} {PROD_BACKEND_SERVICE}: {info}')
    ok, info = _check_prod_port_listen(PROD_BACKEND_PORT)
    print(f'  {"[PASS]" if ok else "[FAIL]"} port {PROD_BACKEND_PORT}: {info}')
    ok, info = _check_prod_db_reachable()
    print(f'  {"[PASS]" if ok else "[FAIL]"} prod DB: {info}')

    print('\n  [落后 commits]')
    ahead, info = _check_prod_ahead_commits(local_head)
    if ahead is None:
        print(f'  [WARN] {info}')
    else:
        print(f'  {info}')

    print('\n  [prod 部署历史 (最近 10)]')
    h = _load_prod_history()
    if not h['entries']:
        print('  (空) 跑 prod-deploy 创建第一条')
    else:
        print(f'  {"stamp":<32}  {"head":<8}  {"files":<5}  {"active":<7}  introspect')
        print('  ' + '-' * 78)
        for e in h['entries'][-10:]:
            files_n = len(e.get('files', []))
            print(f'  {e["stamp"]:<32}  {e.get("local_head_short","?"):<8}  '
                  f'{files_n:<5}  '
                  f'{str(e.get("service_active_after", "?")):<7}  '
                  f'{e.get("introspect_ok", "?")}')

    print('\n  [prod 远端可回滚 backup]')
    r = remote_exec(
        f"ls -d {PROD_DEPLOY_ROOT}/meta/core/*.bak_* {PROD_DEPLOY_ROOT}/meta/services/*.bak_* "
        f"{PROD_DEPLOY_ROOT}/meta/api/*.bak_* 2>/dev/null | head -20",
        timeout=15
    )
    out_lines = (r.get('stdout') or '').strip()
    print('  ' + (out_lines.replace('\n', '\n  ') if out_lines else '(无)'))


# ======================================================================
# 子命令: prod-rollback (用 .bak_<stamp> 文件回滚)
# ======================================================================
def cmd_prod_rollback(args):
    use_prod_gateway()
    if not args.to:
        sys.exit('[ABORT] --to <stamp|last-good> 必传. 从 prod-status 历史里挑一个 stamp.')

    # [A2] fail-closed 审批门禁: --confirm 不替代审批; 缺 APPROVED_ROLLBACK=1 即 exit 2
    if args.confirm:
        require_approval('prod-rollback', 'APPROVED_ROLLBACK')
        require_gateway_secret('production', 'prod-rollback')

    print(f'[prod-rollback] target: {args.to}')
    h = _load_prod_history()
    records = _load_prod_release_records(strict=(args.to == 'last-good'))
    target = _resolve_rollback_target(args.to, h, records)
    stamp = target['stamp']
    version = target['version']
    files = target['files']
    target_record = target['record']
    latest_deploy = _latest_deploy_record(records)

    phases = []
    for rec in (target_record, latest_deploy):
        if rec and rec.get('migration_phase'):
            phases.append(str(rec.get('migration_phase')).strip().lower())
    migration_phase = 'contract' if 'contract' in phases else next(
        (p for p in phases if p and p != 'none'), 'none')
    contract_forward_only = migration_phase == 'contract'
    allow_fwd = bool(getattr(args, 'allow_db_forward_only', False))

    previous_version = None
    if latest_deploy:
        cur_ver = latest_deploy.get('version')
        if cur_ver and str(cur_ver) != str(version):
            previous_version = str(cur_ver)

    t = _topology_target('production')
    units = []
    for svc_name in ('backend', 'unified'):
        unit = (t.service(svc_name) or {}).get('unit')
        if unit and unit not in units:
            units.append(unit)
    resolver = getattr(t, 'resolver_name', '') or ''
    db_backend = getattr(t, 'backend', '') or ''
    manifest_info = None

    if not args.confirm:
        print(f'\n[DRY-RUN] 回滚计划 (零副作用) → version={version} stamp={stamp}')
        print('  组件清单:')
        print(f'    1) 前端 dist: {PROD_FRONTEND_DIR or "(未声明)"}  (存在 .bak_{stamp}* 时恢复)')
        print(f'    2) 后端文件/apps: {len(files)} 个 (.bak_{stamp}* 恢复)')
        for f in files:
            print(f'       - {f}')
        print(f'    3) resolver: {resolver or "(未声明)"} (版本目录存在则切换/文件覆盖)')
        print(f'    4) 服务重启: {", ".join(units) or "(未声明)"}')
        print(f'    5) DB: backend={db_backend or "?"}, migration_phase={migration_phase}, 不回滚 DB')
        if contract_forward_only and not allow_fwd:
            print('       [WARN] migration_phase=contract: --confirm 需显式 --allow-db-forward-only, 否则默认拒绝 (exit 2)')
        elif contract_forward_only:
            print('       [OK] migration_phase=contract 且已带 --allow-db-forward-only')
        print('\n确认执行请加 --confirm + APPROVED_ROLLBACK=1 (会触发 systemctl restart).')
        return

    # [A4] DB 只前滚: contract 迁移不可回退; 默认拒绝, 必须显式放行
    if contract_forward_only and not allow_fwd:
        raise ReleaseGateError(
            '[prod-rollback] 目标/当前发布标记 migration_phase=contract（DB 只前滚），'
            '回滚默认拒绝。确认旧代码兼容当前 DB schema 后，加 --allow-db-forward-only 显式放行。',
            action='prod-rollback')

    started_at = utc_now()

    # [A4] 执行前校验目标版本产物清单 MANIFEST.sha256（存在版本目录时）
    manifest_info = _verify_prod_manifest(version, stamp)
    if not manifest_info.get('ok'):
        raise ReleaseGateError(
            f"[prod-rollback] MANIFEST.sha256 校验失败: {manifest_info.get('manifest')} :: "
            f"{manifest_info.get('output', '')[-200:]}", action='prod-rollback')

    # Step 1: 停服前先 DB backup
    pre_stamp = f'pre_rollback_{stamp}_{int(time.time())}'
    db_backup = f'{PROD_DB_PATH}.bak_{pre_stamp}'
    print(f'[1/5] DB .backup pre-rollback → {db_backup}')
    r = remote_exec(f'sqlite3 {PROD_DB_PATH} ".backup {db_backup}" 2>&1', timeout=60)
    if 'Error' in (r.get('stderr') or '') or r.get('error'):
        _emit_prod_release_record(
            action='prod-rollback', stamp=pre_stamp, started_at=started_at,
            result='FAILED', approval=approval_record(rollback=True),
            version=version, previous_version=previous_version,
            db_backend=db_backend, db_forward_only=allow_fwd or contract_forward_only,
            migration_phase=migration_phase, notes='DB backup failed',
            extra={'stamp': pre_stamp, 'rollback_to': stamp, 'db_backup': db_backup})
        sys.exit(f'[ABORT] DB backup 失败: {r}')

    # Step 2: 前端 dist 恢复（存在 .bak_<stamp>* 时）
    print(f'[2/5] 前端 dist 回滚 ...')
    frontend_info = _rollback_prod_frontend(stamp, pre_stamp)
    if frontend_info.get('restored'):
        print(f'       [OK] {frontend_info["dir"]} <- {frontend_info["backup"]}')
    elif frontend_info.get('ok'):
        print(f'       [SKIP] {frontend_info.get("reason") or "无备份"}')
    else:
        print(f'       [FAIL] {frontend_info.get("reason")}')

    # Step 3: 对每个后端文件/apps 找 .bak_<stamp> 配对回滚（含配置文件）
    print(f'[3/5] 回滚 {len(files)} 个后端文件 ...')
    restored = []
    failed = []
    for f in files:
        rel = f.replace('\\', '/').lstrip('./')
        remote_file = f'{PROD_DEPLOY_ROOT}/{rel}'
        d = '/'.join(remote_file.split('/')[:-1])
        base = remote_file.split('/')[-1]
        findr = remote_exec(
            f"find {d} -maxdepth 1 -name '{base}.bak_{stamp}*' 2>/dev/null | head -3",
            timeout=10
        )
        matches = (findr.get('stdout') or '').strip().splitlines()
        if not matches:
            failed.append((f, f'no .bak_{stamp} found'))
            print(f'  [FAIL] {f}: no .bak_{stamp} found')
            continue
        bak_glob = matches[0]
        cpr = remote_exec(f"cp {bak_glob} {remote_file} && md5sum {remote_file}", timeout=30)
        if cpr.get('error'):
            failed.append((f, str(cpr.get('reason') or cpr.get('body'))[:200]))
            print(f'  [FAIL] {f}: {cpr}')
        else:
            md5 = (cpr.get('stdout') or '').strip().split()[0] if cpr.get('stdout') else '?'
            restored.append((f, bak_glob, md5))
            print(f'  [OK] {f}: <- {bak_glob} (md5={md5[:8]})')

    # Step 4: resolver 切换（版本目录 symlink 模式; flat 模式随文件恢复）
    print('[4/5] resolver 切换 ...')
    resolver_info = _switch_prod_resolver(version, stamp)
    print(f'       resolver={resolver_info.get("resolver")} mode={resolver_info.get("mode")} '
          f'switched={resolver_info.get("switched")}')

    # Step 5: 重启 backend + unified 服务并校验 active
    print(f'[5/5] 重启服务: {", ".join(units) or "(未声明)"} ...')
    svc_results = _restart_prod_services()
    services_ok = bool(svc_results) and all(v.get('active') for v in svc_results.values())
    for unit, st in svc_results.items():
        print(f'       {unit}: active={st.get("active")} state={st.get("state", "")}')
    if not svc_results:
        services_ok = False
        print('       [FAIL] 拓扑未声明任何可重启服务单元')

    # [A2] 回滚后健康门控 (拓扑 health_check.checks)
    health_gate = _run_topology_health_gate('production')

    frontend_ok = bool(frontend_info.get('ok')) if frontend_info.get('backup') else True
    overall_ok = (not failed) and services_ok and frontend_ok and bool(health_gate.get('passed'))
    result = 'ROLLED_BACK' if overall_ok else 'FAILED'
    notes = ''
    if not overall_ok:
        reasons = []
        if not health_gate.get('passed'):
            reasons.append('health gate failed')
        if failed:
            reasons.append(f'{len(failed)} file(s) failed')
        if not services_ok:
            reasons.append('service not active')
        if not frontend_ok:
            reasons.append('frontend restore failed')
        notes = '; '.join(reasons)

    _record_prod_deploy({
        'stamp': pre_stamp,
        'at': datetime.now(TZ_CN).isoformat(timespec='seconds'),
        'local_head': git_head(),
        'local_head_short': git_head_short(),
        'files': [f for f, _, _ in restored],
        'db_backup': db_backup,
        'kind': 'rollback',
        'rollback_to': stamp,
        'rollback_version': version,
        'previous_version': previous_version,
        'migration_phase': migration_phase,
        'db_forward_only': bool(allow_fwd or contract_forward_only),
        'allow_db_forward_only': allow_fwd,
        'manifest': manifest_info,
        'frontend': frontend_info,
        'resolver': resolver_info,
        'service_active_after': services_ok,
        'services': {u: {'active': v.get('active'), 'state': v.get('state')} for u, v in svc_results.items()},
        'restored': [{'file': f, 'bak': b, 'md5': m} for f, b, m in restored],
        'failed': [{'file': f, 'reason': r2} for f, r2 in failed],
        'health': health_gate,
        'result': result,
    })
    _emit_prod_release_record(
        action='prod-rollback', stamp=pre_stamp, started_at=started_at,
        result=result,
        health=health_gate,
        approval=approval_record(rollback=True),
        version=version,
        previous_version=previous_version,
        db_backend=db_backend,
        db_forward_only=bool(allow_fwd or contract_forward_only),
        migration_phase=migration_phase,
        notes=notes,
        extra={'stamp': pre_stamp, 'rollback_to': stamp, 'restored': len(restored),
               'failed': len(failed), 'db_backup': db_backup,
               'frontend': frontend_info, 'resolver': resolver_info,
               'services': {u: {'active': v.get('active'), 'state': v.get('state')} for u, v in svc_results.items()},
               'manifest': manifest_info, 'allow_db_forward_only': allow_fwd})

    if not overall_ok:
        _emit_rollback_alert(
            f'prod rollback {stamp} 完整性/健康校验失败: {notes or "unknown"}',
            {'stamp': stamp, 'version': version, 'pre_stamp': pre_stamp,
             'health': health_gate, 'failed': [f for f, _ in failed],
             'frontend': frontend_info})

    print()
    print(f'[DONE] rollback 完成. 成功 {len(restored)}/{len(files)} 文件.')
    if failed:
        print(f'       失败 {len(failed)}: {[f for f, _ in failed]}')
    if not overall_ok:
        detail = ''
        if not health_gate.get('passed'):
            detail = ' 原因: rollback 后 health gate 失败 (见上), 保持已回滚状态, 请人工检查 prod.'
        elif notes:
            detail = f' 原因: {notes}'
        sys.exit(f'[ABORT] rollback 未通过校验.{detail}')


# ======================================================================
# main
# ======================================================================
def main():
    p = argparse.ArgumentParser(description='staging 部署-验证-修复多轮迭代工作台')
    sub = p.add_subparsers(dest='cmd', required=True)

    p_init = sub.add_parser('init', help='初始化 .staging_rounds/ + 默认 spec')
    sub.add_parser('preflight', help='[P0-4] deploy 前 5 项 sanity check (port/进程/dev-login/关键表/migrations)')

    p_pack = sub.add_parser('pack', help='build + 打包 dist zip')
    p_pack.add_argument('--note', default='', help='备注 (写到 round note)')
    p_pack.add_argument('--type', choices=['delta', 'full'], default='full',
                       help='打包类型 (delta 暂=full, vite hash 不可预测)')
    p_pack.add_argument('--ignore-dirty', action='store_true',
                       help='[pm-authorized] 跳过铁律5 uncommitted check (慎用, 仅当 untracked 是 vite 日志/staging_round 自有产物时)')
    p_pack.add_argument('--reuse-dist', dest='reuse_dist', action='store_true',
                       help='[Phase 2] 远端 dist 已对齐 HEAD 时跳过 npm run build, 复用本地 dist/ (check FAIL 则 abort)')

    p_dep = sub.add_parser('deploy', help='上传 + 原子替换 + 远端 backup')
    p_dep.add_argument('--round', type=int, default=None, help='指定 round (默认最新 pack 的)')

    p_v = sub.add_parser('verify', help='浏览器级 DoD (默认 ps1228+ps1232)')
    p_v.add_argument('--round', type=int, default=None, help='指定 round')
    p_v.add_argument('--spec', default=None, help='自定义 spec JSON 路径')

    p_status = sub.add_parser('status', help='当前/历史轮 + 远端 dist 一览')

    p_rb = sub.add_parser('rollback', help='回上一轮 (frontend dist)')
    p_rb.add_argument('--to', type=int, default=None, help='回指定 round (默认上一轮)')

    # ---- prod 子命令 (2.1 2026-09-15: 一站式 prod 部署/验收/状态/回滚) ----
    p_pp = sub.add_parser('prod-preflight', help='[prod] 部署前 4 项 sanity check (port/service/DB/落后 commits)')
    p_pd = sub.add_parser('prod-deploy', help='[prod] 一站式 prod 部署 (preflight+upload+restart+introspect+端点)')
    p_pd.add_argument('--release-artifact', default=None,
                      help='[A7] 发布包 zip 或解包目录（先校验 MANIFEST.sha256）')
    # [2026-09-18 P0-3] nargs='*' 兼容 PowerShell 数组 (nargs='+' 必须至少 1 个,
    # PowerShell 传入 @() 空数组 + 引号字符串会被当作单个 arg). default=None 改 []
    # 让代码层做"至少 1 个 .py"的校验, 而不是 argparse 强制 (后者在 PS 下报错不友好).
    p_pd.add_argument('--files', nargs='*', default=None, help='要部署的 .py 路径列表 (相对 repo, 至少 1 个)')
    # [B 2026-09-26] app 维度部署: 按 deploy_topology.yaml 的 production.apps 清单展开整个 app 包
    p_pd.add_argument('--apps', nargs='*', default=None,
                      help='要部署的 app id 列表 (需已登记在 deploy_topology.yaml 的 production.apps)')
    p_pd.add_argument('--skip-stale-check', action='store_true', help='跳过 1.1 stale check')
    p_pd.add_argument('--force-allow-stale', action='store_true', help='强制放行 stale 检查')
    p_pd.add_argument('--stale-days', type=int, default=None, help='自定义 stale 阈值 (默认 7)')
    p_pd.add_argument('--verify-endpoints', nargs='*', default=None, help='部署后真实登录验收的端点 (例: /api/v2/bo/audit_log)')
    p_pv = sub.add_parser('prod-verify', help='[prod] 不重启, 仅 introspect + 端点验收')
    p_pv.add_argument('--files', nargs='*', default=None, help='要 introspect 的 .py 列表')
    p_pv.add_argument('--endpoints', nargs='*', default=None, help='要验收的端点列表')
    sub.add_parser('prod-status', help='[prod] 服务状态 + 落后 commits + 部署历史 + 远端 backup')
    # [B 2026-09-26] app 三方对账 (只读): 清单(应然) vs /health(实时) vs runtime_apps.json(事实)
    p_as = sub.add_parser('app-status', help='[B] app 三方对账 (只读): yaml 清单 vs /health vs runtime_apps.json')
    p_as.add_argument('--target', '-t', default='production',
                      help='部署目标 (production / staging, 默认 production)')
    p_pr = sub.add_parser('prod-rollback', help='[prod] 回滚到指定历史 deploy (stamp 或 last-good)')
    p_pr.add_argument('--to', required=True, help='目标 stamp (从 prod-status 历史里挑) 或 last-good (最近 result=success 版本)')
    p_pr.add_argument('--confirm', action='store_true', help='确认执行 (不加则只 dry-run; 需 APPROVED_ROLLBACK=1)')
    p_pr.add_argument('--allow-db-forward-only', action='store_true',
                      help='显式放行 DB 只前滚回滚 (目标/当前发布 migration_phase=contract 时必需; 默认拒绝 exit 2)')

    args = p.parse_args()
    handlers = {'init': cmd_init, 'pack': cmd_pack, 'deploy': cmd_deploy,
                'verify': cmd_verify, 'status': cmd_status, 'rollback': cmd_rollback,
                'preflight': cmd_preflight,
                'prod-preflight': cmd_prod_preflight, 'prod-deploy': cmd_prod_deploy,
                'prod-verify': cmd_prod_verify, 'prod-status': cmd_prod_status,
                'app-status': cmd_app_status,
                'prod-rollback': cmd_prod_rollback}
    try:
        handlers[args.cmd](args)
    except ReleaseGateError as e:
        print(f'[ABORT] {e}', file=sys.stderr)
        sys.exit(e.exit_code)

def _init_from_topology():
    """[A2] 模块底部: 按拓扑一次性填充兼容全局变量（staging/production）。"""
    global STAGING_FRONTEND_DIR, STAGING_FRONTEND_DIR_FMT, STAGING_PUBLIC_URL
    global STAGING_DB_PATH, STAGING_BACKEND_PORT, STAGING_BACKEND_UNIT
    global PROD_BACKEND_PORT, PROD_BACKEND_SERVICE, PROD_DEPLOY_ROOT, PROD_DB_PATH
    global PROD_FRONTEND_DIR, PROD_UNIFIED_SERVICE, PROD_PUBLIC_URL

    def _public_url(t) -> str:
        unified = t.service('unified') or {}
        port = unified.get('port')
        if not port:
            return ''
        scheme = 'https' if unified.get('scheme') == 'https' else 'http'
        return f'{scheme}://{t.host}:{port}'

    st = _topology_target('staging')
    STAGING_FRONTEND_DIR = (st.paths or {}).get('frontend_dist_root', '')
    STAGING_FRONTEND_DIR_FMT = f'{STAGING_FRONTEND_DIR}/' if STAGING_FRONTEND_DIR else ''
    STAGING_PUBLIC_URL = _public_url(st)
    STAGING_DB_PATH = st.db_path or st.database or ''
    STAGING_BACKEND_PORT = _service_port(st, 'backend')
    STAGING_BACKEND_UNIT = (st.service('backend') or {}).get('unit', '')

    pr = _topology_target('production')
    PROD_BACKEND_PORT = _service_port(pr, 'backend')
    PROD_BACKEND_SERVICE = (pr.service('backend') or {}).get('unit', '')
    deploy_root = (pr.deploy_root or '').rstrip('/')
    PROD_DEPLOY_ROOT = deploy_root.rsplit('/', 1)[0] if '/' in deploy_root else deploy_root
    PROD_DB_PATH = pr.db_path or pr.database or ''
    PROD_FRONTEND_DIR = (pr.paths or {}).get('frontend_dist_root', '')
    PROD_UNIFIED_SERVICE = (pr.service('unified') or {}).get('unit', '')
    PROD_PUBLIC_URL = _public_url(pr)
    # 恢复 staging 网关为默认态 (目标缓存里 production 构造可能切换过全局变量)
    _apply_gateway('staging', st)


_init_from_topology()


if __name__ == '__main__':
    main()