# -*- coding: utf-8 -*-
"""部署拓扑数据库后端校验（§3.13 #4）。

用法:
    python tools/validate_deploy_topology.py
    python tools/validate_deploy_topology.py --file tools/config/deploy_topology.yaml --json

规则:
- 每个 target 必须显式声明 owner / backend / database；
- backend 必须为 meta/core/db_backends.py 注册值（禁止自定义枚举）；
- backend=sqlite: database 必填，dsn_env/roles 必须缺省或为空；有 db_path 时需与 database 一致；
- backend=pg: database（逻辑库名）、dsn_env（必须属于 allowed_dsn_env_names）、
  roles（migrator/app/ops 必须与 pg_rls 注册角色一致）均必填；不得声明 db_path；
- 实例覆盖后按同一规则校验，且同一 target 内 (backend, database) 不得重复；
- local(dev)/integration/staging/production 四类环境归属必须显式声明；
- 拓扑中禁止出现明文口令/密钥。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from meta.core.db_backends import (  # noqa: E402
    BACKEND_PG,
    BACKEND_PROFILES,
    BACKEND_SQLITE,
    allowed_dsn_env_names,
)
from meta.core.pg_rls import ROLE_APP, ROLE_MIGRATOR, ROLE_OPS  # noqa: E402
from tools.lib.deploy_topology import INSTANCE_ALLOWED_KEYS  # noqa: E402

DEFAULT_TOPOLOGY = REPO_ROOT / 'tools' / 'config' / 'deploy_topology.yaml'
REQUIRED_ENV_CLASSES = (
    ('local', 'dev'),
    ('integration', 'integration'),
    ('staging', 'staging'),
    ('production', 'production'),
)
EXPECTED_ROLES = {
    'migrator': ROLE_MIGRATOR,
    'app': ROLE_APP,
    'ops': ROLE_OPS,
}
SECRET_KEY_NAMES = {
    'password', 'passwd', 'secret', 'token', 'pgpassword',
    'dsn_password', 'client_secret',
}
PG_DB_NAME_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')
ENV_NAME_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')
PG_DSN_WITH_PASSWORD_RE = re.compile(r'^postgres(?:ql)?://[^/@:]+:[^/@]+@', re.I)

# [2026-12-17 A1] spec-ops §3.1: 拓扑结构校验常量
REMOTE_APPLICATION_ENVS = ('staging', 'production')
SERVICE_REQUIRED_FIELDS = ('unit', 'port', 'health_path')
REQUIRED_PATH_KEYS = (
    'frontend_dist_root', 'releases_root', 'backup_root',
    'backup_offsite_root', 'log_root', 'state_root',
)
FORBIDDEN_PATH_KEYS = frozenset({'deploy_root', 'apps_root', 'db_path', 'database'})
CROSS_ENV_PATH_KEYS = ('backup_root', 'state_root', 'releases_root')
CROSS_ENV_BACKEND_DEPLOY_ROOT = 'deploy_root'


def _valid_port(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 65535


def _parse_url_host_port(url: Any) -> Optional[Tuple[str, int]]:
    if not isinstance(url, str) or not url.strip():
        return None
    try:
        parsed = urlparse(url.strip())
    except ValueError:
        return None
    if parsed.scheme not in ('http', 'https') or not parsed.hostname:
        return None
    try:
        port = parsed.port
    except ValueError:
        return None
    if port is None or not 1 <= port <= 65535:
        return None
    return parsed.hostname, port


def _paths_overlap(a: str, b: str) -> bool:
    a = a.rstrip('/')
    b = b.rstrip('/')
    if not a or not b:
        return False
    return a == b or a.startswith(b + '/') or b.startswith(a + '/')


def _validate_remote_topology(
    name: str,
    target: Dict[str, Any],
    errors: List[str],
) -> None:
    """spec-ops §3.1 规则 1–3：services / health_check / paths。"""
    ctx = f"target '{name}'"
    host = target.get('host')

    services = target.get('services')
    declared_ports: set = set()
    backend_port = None
    unified_port = None
    if not isinstance(services, dict):
        errors.append(f"{ctx}: 缺少 services（需声明 backend 与 unified）")
        services = {}
    for svc_name in ('backend', 'unified'):
        svc = services.get(svc_name)
        if not isinstance(svc, dict):
            errors.append(f"{ctx}: services 缺少 {svc_name}")
            continue
        for field_name in SERVICE_REQUIRED_FIELDS:
            if field_name not in svc:
                errors.append(f"{ctx}: services.{svc_name} 缺少 {field_name}")
        unit = svc.get('unit')
        if 'unit' in svc and (not isinstance(unit, str) or not unit.strip()):
            errors.append(f"{ctx}: services.{svc_name}.unit 需为非空字符串")
        port = svc.get('port')
        if 'port' in svc and not _valid_port(port):
            errors.append(f"{ctx}: services.{svc_name}.port 非法: {port!r}")
        if 'port' in svc and _valid_port(port):
            declared_ports.add(port)
            if svc_name == 'backend':
                backend_port = port
            else:
                unified_port = port
        hp = svc.get('health_path')
        if 'health_path' in svc and (not isinstance(hp, str) or not hp.startswith('/')):
            errors.append(f"{ctx}: services.{svc_name}.health_path 需以 / 开头")

    cp = services.get('control_plane')
    if cp is not None:
        if not isinstance(cp, dict):
            errors.append(f"{ctx}: services.control_plane 需为对象")
        else:
            for cp_name, cp_svc in cp.items():
                if not isinstance(cp_svc, dict):
                    errors.append(f"{ctx}: services.control_plane.{cp_name} 需为对象")
                    continue
                if 'port' not in cp_svc or not _valid_port(cp_svc.get('port')):
                    errors.append(
                        f"{ctx}: services.control_plane.{cp_name}.port 非法: {cp_svc.get('port')!r}")
                else:
                    declared_ports.add(cp_svc['port'])
                if 'unit' in cp_svc and (not isinstance(cp_svc['unit'], str) or not cp_svc['unit'].strip()):
                    errors.append(f"{ctx}: services.control_plane.{cp_name}.unit 需为非空字符串")
                if 'scheme' in cp_svc and cp_svc['scheme'] not in ('http', 'https'):
                    errors.append(
                        f"{ctx}: services.control_plane.{cp_name}.scheme 仅支持 http/https")
                if 'self_signed' in cp_svc and not isinstance(cp_svc['self_signed'], bool):
                    errors.append(
                        f"{ctx}: services.control_plane.{cp_name}.self_signed 需为布尔值")

    gw_port = target.get('gw_port')
    if _valid_port(gw_port):
        declared_ports.add(gw_port)

    # 规则 2: health_check
    hc = target.get('health_check')
    if not isinstance(hc, dict):
        errors.append(f'{ctx}: 缺少 health_check（需含 base_url 与 checks）')
        hc = {}
    base_parsed = _parse_url_host_port(hc.get('base_url'))
    if base_parsed is None:
        errors.append(f"{ctx}: health_check.base_url 非法: {hc.get('base_url')!r}")
    else:
        b_host, b_port = base_parsed
        if host and b_host != host:
            errors.append(
                f"{ctx}: health_check.base_url host {b_host} 与本环境 host {host} 不一致")
        if b_port not in (backend_port, unified_port):
            errors.append(
                f"{ctx}: health_check.base_url 端口 {b_port} 与 services.backend/unified 端口"
                f" ({backend_port}/{unified_port}) 不一致")
    checks = hc.get('checks')
    if not isinstance(checks, list) or not checks:
        errors.append(f'{ctx}: health_check.checks 必须为非空列表（staging/production 必填）')
        checks = []
    seen_check_names: set = set()
    for idx, chk in enumerate(checks):
        cctx = f"{ctx} health_check.checks[{idx}]"
        if not isinstance(chk, dict):
            errors.append(f'{cctx}: 需为对象')
            continue
        cname = chk.get('name')
        if not isinstance(cname, str) or not cname.strip():
            errors.append(f'{cctx}: 缺少 name')
        elif cname in seen_check_names:
            errors.append(f'{cctx}: name 重复: {cname}')
        else:
            seen_check_names.add(cname)
        parsed = _parse_url_host_port(chk.get('url'))
        if parsed is None:
            errors.append(f"{cctx}: url 非法: {chk.get('url')!r}")
        else:
            c_host, c_port = parsed
            if host and c_host != host:
                errors.append(f"{cctx}: url host {c_host} 与本环境 host {host} 不一致")
            if c_port not in declared_ports:
                errors.append(
                    f"{cctx}: url 端口 {c_port} 不在本环境 services 已声明端口集合 {sorted(declared_ports)} 内")
        exp = chk.get('expected_status')
        if (not isinstance(exp, list) or not exp
                or any(not isinstance(s, int) or isinstance(s, bool) or not 100 <= s <= 599 for s in exp)):
            errors.append(f'{cctx}: expected_status 需为非空 HTTP 状态码整数列表')
        timeout_s = chk.get('timeout_s')
        if (not isinstance(timeout_s, (int, float)) or isinstance(timeout_s, bool)
                or timeout_s <= 0):
            errors.append(f'{cctx}: timeout_s 需为正数')

    # 规则 3: paths
    paths = target.get('paths')
    if not isinstance(paths, dict):
        errors.append(f'{ctx}: 缺少 paths（需声明 {list(REQUIRED_PATH_KEYS)}）')
        paths = {}
    for forbidden in sorted(FORBIDDEN_PATH_KEYS & set(paths.keys())):
        errors.append(
            f"{ctx}: paths 不得重复声明 {forbidden}（该事实由顶层字段声明，单一事实源）")
    for key in REQUIRED_PATH_KEYS:
        value = paths.get(key)
        if not isinstance(value, str) or not value.strip():
            errors.append(f"{ctx}: paths 缺少 {key} 或非字符串")
            continue
        if not value.startswith('/') or value.startswith('//'):
            errors.append(f"{ctx}: paths.{key} 必须为绝对路径: {value!r}")
    for key, value in paths.items():
        if key in FORBIDDEN_PATH_KEYS:
            continue
        if not isinstance(value, str) or not value.strip():
            errors.append(f"{ctx}: paths.{key} 需为非空字符串")
        elif not value.startswith('/') or value.startswith('//'):
            errors.append(f"{ctx}: paths.{key} 必须为绝对路径: {value!r}")


def _safe_dsn_env_label(value: str) -> str:
    """错误信息中的 dsn_env 展示值：非环境变量名（如误填含口令 DSN）不回显原文。"""
    return value if ENV_NAME_RE.match(value) else '<非环境变量名>'


def _scan_plaintext_secrets(node: Any, path: str, errors: List[str]) -> None:
    if isinstance(node, dict):
        for key, value in node.items():
            key_path = f'{path}.{key}' if path else str(key)
            if str(key).strip().lower() in SECRET_KEY_NAMES:
                errors.append(f'{key_path}: 禁止在拓扑中声明明文凭证字段')
            _scan_plaintext_secrets(value, key_path, errors)
    elif isinstance(node, list):
        for idx, value in enumerate(node):
            _scan_plaintext_secrets(value, f'{path}[{idx}]', errors)
    elif isinstance(node, str):
        if PG_DSN_WITH_PASSWORD_RE.match(node.strip()):
            errors.append(f'{path}: 禁止在拓扑中出现含口令的 DSN（应只引用 dsn_env）')


def _validate_effective(ctx: str,
                        backend: Any,
                        database: Any,
                        dsn_env: Any,
                        roles: Any,
                        db_path: Optional[str],
                        errors: List[str]) -> Optional[Tuple[str, str]]:
    """校验一条生效的后端声明，返回 (backend, database) 去重键。"""
    if not isinstance(backend, str) or not backend.strip():
        errors.append(f"{ctx}: 缺少 backend（合法: {sorted(BACKEND_PROFILES)}）")
        return None
    backend = backend.strip()
    if backend not in BACKEND_PROFILES:
        errors.append(f"{ctx}: backend '{backend}' 未注册（合法: {sorted(BACKEND_PROFILES)}）")
        return None

    if not isinstance(database, str) or not database.strip():
        errors.append(f'{ctx}: 缺少 database')
        return None
    database = database.strip()

    if dsn_env is not None and (not isinstance(dsn_env, str) or not dsn_env.strip()):
        errors.append(f'{ctx}: dsn_env 需为非空环境变量名')
        dsn_env = None
    if dsn_env:
        dsn_env = dsn_env.strip()

    if roles is None:
        roles = {}
    if not isinstance(roles, dict):
        errors.append(f'{ctx}: roles 需为对象')
        roles = {}

    if backend == BACKEND_SQLITE:
        if dsn_env:
            errors.append(f"{ctx}: backend=sqlite 不应声明 dsn_env（当前: {_safe_dsn_env_label(dsn_env)}）")
        if roles:
            errors.append(f'{ctx}: backend=sqlite 不应声明 roles')
        if db_path and str(db_path).strip() and database != str(db_path).strip():
            errors.append(
                f"{ctx}: backend=sqlite 时 database ({database}) 与 db_path ({db_path}) 不一致")
        return backend, database

    if backend == BACKEND_PG:
        if db_path:
            errors.append(f'{ctx}: backend=pg 不应声明 SQLite db_path ({db_path})')
        if not PG_DB_NAME_RE.match(database):
            errors.append(f"{ctx}: backend=pg 的 database 需为合法库名（不含路径斜杠）: {database!r}")
        if not dsn_env:
            errors.append(
                f"{ctx}: backend=pg 必须声明 dsn_env（合法: {list(allowed_dsn_env_names())}）")
        elif dsn_env not in allowed_dsn_env_names():
            errors.append(
                f"{ctx}: dsn_env '{_safe_dsn_env_label(dsn_env)}' 未注册"
                f"（合法: {list(allowed_dsn_env_names())}）")
        if set(roles) != set(EXPECTED_ROLES):
            errors.append(
                f"{ctx}: roles 需声明 {sorted(EXPECTED_ROLES)}，当前: {sorted(roles)}")
        else:
            for slot, expected_role in EXPECTED_ROLES.items():
                if roles.get(slot) != expected_role:
                    errors.append(
                        f"{ctx}: roles.{slot} 不自洽，应为 {expected_role}，当前: {roles.get(slot)!r}")
        return backend, database

    errors.append(f'{ctx}: 未支持的 backend 分支: {backend}')
    return None


def validate_topology(cfg: Any) -> List[str]:
    """校验拓扑配置，返回错误列表（空 = 通过）。"""
    errors: List[str] = []
    if not isinstance(cfg, dict) or not cfg:
        return ['拓扑配置必须为非空对象']

    _scan_plaintext_secrets(cfg, '', errors)

    for env_class, target_name in REQUIRED_ENV_CLASSES:
        if target_name not in cfg:
            errors.append(f"缺少 {env_class} 环境目标 '{target_name}'（归属必须显式声明）")

    for name, target in cfg.items():
        if not isinstance(target, dict):
            errors.append(f"target '{name}': 需为对象")
            continue
        ctx = f"target '{name}'"
        owner = target.get('owner')
        if not isinstance(owner, str) or not owner.strip():
            errors.append(f'{ctx}: 缺少 owner（环境归属必须显式声明）')
        if 'backend' not in target:
            errors.append(f'{ctx}: 缺少 backend 字段')
        if 'database' not in target:
            errors.append(f'{ctx}: 缺少 database 字段')

        env_backend = target.get('backend')
        env_database = target.get('database')
        env_dsn_env = target.get('dsn_env')
        env_roles = target.get('roles') or {}
        env_db_path = target.get('db_path')

        env_key = _validate_effective(
            ctx, env_backend, env_database, env_dsn_env, env_roles,
            env_db_path if isinstance(env_db_path, str) else None, errors)

        if name in REMOTE_APPLICATION_ENVS:
            _validate_remote_topology(name, target, errors)
        else:
            paths = target.get('paths')
            if paths is not None:
                if not isinstance(paths, dict):
                    errors.append(f'{ctx}: paths 需为对象')
                else:
                    for forbidden in sorted(FORBIDDEN_PATH_KEYS & set(paths.keys())):
                        errors.append(
                            f"{ctx}: paths 不得重复声明 {forbidden}（该事实由顶层字段声明）")
                    for key, value in paths.items():
                        if key in FORBIDDEN_PATH_KEYS:
                            continue
                        if not isinstance(value, str) or not value.strip():
                            errors.append(f'{ctx}: paths.{key} 需为非空字符串')
                        elif not value.startswith('/') or value.startswith('//'):
                            errors.append(f'{ctx}: paths.{key} 必须为绝对路径: {value!r}')

        instances = target.get('instances')
        if instances is None:
            continue
        if not isinstance(instances, list):
            errors.append(f'{ctx}: instances 需为列表')
            continue
        seen_db: Dict[Tuple[str, str], str] = {}
        for idx, inst in enumerate(instances):
            if not isinstance(inst, dict):
                errors.append(f'{ctx} instances[{idx}]: 需为对象')
                continue
            inst_ctx = f"{ctx} instances[{idx}]"
            unknown = sorted(set(inst.keys()) - INSTANCE_ALLOWED_KEYS)
            if unknown:
                errors.append(
                    f"{inst_ctx}: 含未知字段 {unknown}（允许: {sorted(INSTANCE_ALLOWED_KEYS)}）")
            backend = inst['backend'] if 'backend' in inst else env_backend
            database = inst['database'] if 'database' in inst else env_database
            dsn_env = inst['dsn_env'] if 'dsn_env' in inst else env_dsn_env
            roles = inst['roles'] if 'roles' in inst else env_roles
            db_path = inst.get('db_path', env_db_path)
            key = _validate_effective(
                inst_ctx, backend, database, dsn_env, roles,
                db_path if isinstance(db_path, str) else None, errors)
            if key is None:
                continue
            # 未声明 instances 时的隐式实例基于环境级配置校验；显式实例与环境级共享同一 DB 视为冲突
            if key in seen_db:
                errors.append(
                    f"{inst_ctx}: (backend, database)={key} 与 '{seen_db[key]}' 共享")
            else:
                seen_db[key] = inst_ctx

    _validate_cross_env_isolation(cfg, errors)
    return errors


def _validate_cross_env_isolation(cfg: Dict[str, Any], errors: List[str]) -> None:
    """spec-ops §3.1 规则 5：staging 与 production 跨环境隔离红线。"""
    staging = cfg.get('staging')
    production = cfg.get('production')
    if not isinstance(staging, dict) or not isinstance(production, dict):
        return
    pairs = (('staging', staging), ('production', production))
    for key in CROSS_ENV_PATH_KEYS:
        s_paths = staging.get('paths') if isinstance(staging.get('paths'), dict) else {}
        p_paths = production.get('paths') if isinstance(production.get('paths'), dict) else {}
        a = s_paths.get(key)
        b = p_paths.get(key)
        if isinstance(a, str) and isinstance(b, str) and _paths_overlap(a, b):
            errors.append(
                f"跨环境隔离: paths.{key} 重叠（staging={a} / production={b}）")
    a = staging.get(CROSS_ENV_BACKEND_DEPLOY_ROOT)
    b = production.get(CROSS_ENV_BACKEND_DEPLOY_ROOT)
    if isinstance(a, str) and isinstance(b, str) and _paths_overlap(a, b):
        errors.append(f'跨环境隔离: deploy_root 重叠（staging={a} / production={b}）')

    s_host = staging.get('host')
    p_host = production.get('host')
    if isinstance(s_host, str) and s_host.strip() and s_host == p_host:
        for env_name, target in pairs:
            iso = target.get('isolation')
            if not isinstance(iso, dict):
                errors.append(
                    f"target '{env_name}': 与另一环境共用 host {s_host}，必须声明 isolation.shared_host=true 与 risk_ack")
                continue
            if iso.get('shared_host') is not True:
                errors.append(
                    f"target '{env_name}': host 与其他环境相同，isolation.shared_host 必须为 true")
            ack = iso.get('risk_ack')
            if not isinstance(ack, str) or not ack.strip():
                errors.append(
                    f"target '{env_name}': host 与其他环境相同，isolation.risk_ack 必须声明日期")


def load_and_validate(path: Path) -> Tuple[Dict[str, Any], List[str]]:
    import yaml  # type: ignore
    cfg = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
    return cfg, validate_topology(cfg)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='校验 deploy_topology.yaml 数据库后端声明')
    parser.add_argument('--file', default=str(DEFAULT_TOPOLOGY))
    parser.add_argument('--json', action='store_true')
    parser.add_argument('--print-backend', metavar='TARGET', default=None,
                        help='输出指定 target 声明的 backend（供脚本按拓扑分派）')
    args = parser.parse_args(argv)
    path = Path(args.file)
    if not path.is_file():
        print(f'[FAIL] 文件不存在: {path}', file=sys.stderr)
        return 1
    if args.print_backend:
        try:
            import yaml  # type: ignore
            cfg = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
        except Exception as exc:  # noqa: BLE001
            print(f'[FAIL] 解析失败: {exc}', file=sys.stderr)
            return 1
        target = cfg.get(args.print_backend) if isinstance(cfg, dict) else None
        backend = target.get('backend') if isinstance(target, dict) else None
        if not backend:
            print(f'[FAIL] target 未声明 backend: {args.print_backend}', file=sys.stderr)
            return 1
        print(str(backend).strip())
        return 0
    try:
        cfg, errors = load_and_validate(path)
    except Exception as exc:  # noqa: BLE001
        print(f'[FAIL] 解析失败: {exc}', file=sys.stderr)
        return 1
    result = {
        'file': str(path),
        'valid': not errors,
        'targets': sorted(cfg.keys()) if isinstance(cfg, dict) else [],
        'errors': errors,
    }
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif errors:
        print(f'[FAIL] 拓扑校验失败 ({len(errors)} 项):')
        for err in errors:
            print(f'  - {err}')
    else:
        print(f"[OK] 拓扑校验通过: {path} targets={result['targets']}")
    return 0 if not errors else 1


if __name__ == '__main__':
    sys.exit(main())
