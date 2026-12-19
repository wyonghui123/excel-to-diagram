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
# [2026-12-17 A3] 与 tools/lib/deploy_topology.py INSTANCE_ID_PATTERN 保持一致
INSTANCE_ID_RE = re.compile(r'^[a-z][a-z0-9_]{1,39}$')
PG_DSN_WITH_PASSWORD_RE = re.compile(r'^postgres(?:ql)?://[^/@:]+:[^/@]+@', re.I)

# [2026-12-17 A1] spec-ops §3.1: 拓扑结构校验常量
REMOTE_APPLICATION_ENVS = ('staging', 'production')
SERVICE_REQUIRED_FIELDS = ('unit', 'port', 'health_path')
REQUIRED_PATH_KEYS = (
    'frontend_dist_root', 'releases_root', 'backup_root',
    'backup_offsite_root', 'log_root', 'state_root',
)
FORBIDDEN_PATH_KEYS = frozenset({'deploy_root', 'apps_root', 'db_path', 'database'})
#: [2026-12-19 AI-L9] 扩展包/扩展模块存储根（可选但声明时必须绝对且互斥/跨环境隔离）
PACKAGE_PATH_KEYS = ('packages_root', 'extensions_root')
CROSS_ENV_PATH_KEYS = ('backup_root', 'state_root', 'releases_root') + PACKAGE_PATH_KEYS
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
    _validate_package_paths(ctx, target, paths, errors)


def _validate_package_paths(
    ctx: str,
    target: Dict[str, Any],
    paths: Dict[str, Any],
    errors: List[str],
) -> None:
    """AI-L9：packages_root / extensions_root 声明时须与 deploy/apps 根互斥。"""
    declared = {
        key: paths.get(key) for key in PACKAGE_PATH_KEYS
        if isinstance(paths.get(key), str) and paths.get(key).strip()
    }
    if len(declared) == 2:
        a, b = declared['packages_root'], declared['extensions_root']
        if _paths_overlap(a, b):
            errors.append(
                f'{ctx}: paths.packages_root 与 paths.extensions_root 不得重叠'
                f'（{a} / {b}）')
    occupied = {}
    for top_key in ('deploy_root', 'apps_root'):
        value = target.get(top_key)
        if isinstance(value, str) and value.strip():
            occupied[top_key] = value
    for path_key, path_value in declared.items():
        for top_key, top_value in occupied.items():
            if _paths_overlap(path_value, top_value):
                errors.append(
                    f'{ctx}: paths.{path_key} 不得与 {top_key} 重叠'
                    f'（{path_value} / {top_value}）')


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

        _validate_instances(name, target, errors)

    _validate_cross_env_isolation(cfg, errors)
    return errors


def _validate_instances(name: str, target: Dict[str, Any], errors: List[str]) -> None:
    """spec-ops §3.1 规则 4 + A3：instances 显式声明校验（未声明允许，隐式派生 <env>_default）。

    与 tools/lib/deploy_topology.py `_parse_instances()` 的不变量对齐：
    id 规范/唯一、fe_port/be_port 必填且互异、端口/db_path 不跨实例重复、
    同一 app 只落一个实例、未知字段（含 name/weight）拒绝。
    """
    instances = target.get('instances')
    if instances is None:
        return
    ctx = f"target '{name}'"
    if not isinstance(instances, list):
        errors.append(f'{ctx}: instances 需为列表')
        return

    env_backend = target.get('backend')
    env_database = target.get('database')
    env_dsn_env = target.get('dsn_env')
    env_roles = target.get('roles') or {}
    env_db_path = target.get('db_path')
    env_db = env_db_path if isinstance(env_db_path, str) and env_db_path.strip() else None

    seen_ids: Dict[str, int] = {}
    seen_apps: Dict[str, str] = {}
    seen_db: Dict[str, str] = {}
    seen_ports: Dict[int, str] = {}
    seen_backend_db: Dict[Tuple[str, str], str] = {}
    for idx, inst in enumerate(instances):
        inst_ctx = f"{ctx} instances[{idx}]"
        if not isinstance(inst, dict):
            errors.append(f'{inst_ctx}: 需为对象')
            continue
        unknown = sorted(set(inst.keys()) - INSTANCE_ALLOWED_KEYS)
        if unknown:
            errors.append(
                f'{inst_ctx}: 含未知字段 {unknown}（允许: {sorted(INSTANCE_ALLOWED_KEYS)}）')

        inst_id = inst.get('id')
        if not isinstance(inst_id, str) or not inst_id.strip():
            errors.append(f'{inst_ctx}: 缺少 id')
            inst_label = inst_ctx
        else:
            inst_id = inst_id.strip()
            inst_label = inst_id
            if not INSTANCE_ID_RE.match(inst_id):
                errors.append(
                    f"{inst_ctx}: id '{inst_id}' 不符合规范 {INSTANCE_ID_RE.pattern}")
            elif inst_id in seen_ids:
                errors.append(
                    f"{inst_ctx}: id '{inst_id}' 重复（与 instances[{seen_ids[inst_id]}] 冲突）")
            else:
                seen_ids[inst_id] = idx

        apps_raw = inst.get('apps', [])
        if not isinstance(apps_raw, list):
            errors.append(f'{inst_ctx}: apps 需为列表')
            apps_raw = []
        local_apps: set = set()
        for app_id in apps_raw:
            if not isinstance(app_id, str) or not app_id.strip():
                errors.append(f'{inst_ctx}: apps 含空值')
                continue
            app_id = app_id.strip()
            if app_id in local_apps:
                errors.append(f"{inst_ctx}: apps 内重复: '{app_id}'")
                continue
            local_apps.add(app_id)
            owner = seen_apps.get(app_id)
            if owner is not None:
                errors.append(
                    f"{inst_ctx}: app '{app_id}' 已属于实例 '{owner}'"
                    "（同一环境内一个 app 只能落在一个实例）")
            else:
                seen_apps[app_id] = inst_label

        db_path = inst.get('db_path', env_db)
        if db_path is not None:
            if not isinstance(db_path, str) or not db_path.strip():
                errors.append(f'{inst_ctx}: db_path 需为非空字符串')
            else:
                db_path = db_path.strip()
                if db_path in seen_db:
                    errors.append(
                        f"{inst_ctx}: db_path 与实例 '{seen_db[db_path]}' 共享: {db_path}"
                        "（一实例一份）")
                else:
                    seen_db[db_path] = inst_label

        parsed_ports: Dict[str, int] = {}
        for pname in ('fe_port', 'be_port'):
            val = inst.get(pname)
            if val is None:
                errors.append(f'{inst_ctx}: 缺少 {pname}')
            elif not _valid_port(val):
                errors.append(f'{inst_ctx}: {pname} 需为 1-65535 整数端口，当前: {val!r}')
            else:
                parsed_ports[pname] = val
        if len(parsed_ports) == 2 and parsed_ports['fe_port'] == parsed_ports['be_port']:
            errors.append(
                f"{inst_ctx}: fe_port 与 be_port 相同: {parsed_ports['fe_port']}")
        for pname, val in parsed_ports.items():
            if val in seen_ports:
                errors.append(
                    f"{inst_ctx}: 端口 {val} 与实例 '{seen_ports[val]}' 冲突"
                    "（同一环境内端口不得重复）")
            else:
                seen_ports[val] = inst_label

        backend = inst['backend'] if 'backend' in inst else env_backend
        if 'database' in inst:
            database = inst['database']
        elif backend == BACKEND_SQLITE and isinstance(db_path, str) and db_path.strip():
            # sqlite 实例覆盖 db_path 时, database 事实即 db_path（未显式覆盖 database）
            database = db_path.strip()
        else:
            database = env_database
        dsn_env = inst['dsn_env'] if 'dsn_env' in inst else env_dsn_env
        roles = inst['roles'] if 'roles' in inst else env_roles
        key = _validate_effective(
            inst_ctx, backend, database, dsn_env, roles,
            db_path if isinstance(db_path, str) else None, errors)
        if key is None:
            continue
        # 同一 target 内 (backend, database) 不得重复
        if key in seen_backend_db:
            errors.append(
                f"{inst_ctx}: (backend, database)={key} 与 '{seen_backend_db[key]}' 共享")
        else:
            seen_backend_db[key] = inst_ctx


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


SCAN_TARGET_FILES = (
    'tools/staging_round.py',
    'tools/deploy_upload.py',
    'tools/alert_monitor_config.json',
    'tools/alert_monitor.py',
    'tools/alert_monitor_v0760.py',
    'tools/check_alert_monitor_health.py',
    'tools/yonaa_exec.py',
    'tools/remote_capability_probe.py',
    'tools/remote_helper.py',
    'docs/OPS_MANUAL.md',
    'docs/DEPLOYMENT_STANDARDS.md',
    'config/environment/server-prod.toml',
)
# 文明禁止新增第二套扫描器：环境事实/明文凭据扫描唯一入口 = --scan-all。
_LEGACY_SECRET_RE = re.compile(r'v007\.\d+[-.][A-Za-z0-9_.-]+', re.IGNORECASE)
_IPV4_RE = re.compile(
    r'(?<![\d.])(?!127\.0\.0\.1|0\.0\.0\.0)(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}'
    r'(?:25[0-5]|2[0-4]\d|1?\d?\d)(?![\d.])'
)
# 已知 staging/production 端口；出现即硬编码环境事实。
# 高信号 legacy 端口（独立出现也报），其余端口必须带 port/端口/URL 上下文，
# 避免把 timeout=5000 / wait_for_timeout(5000) 这类超时数字误判成端口。
_PORT_NUMBERS = r'(?:3011|3010|13011|18081|19101|19200|19201|19202|19206|9200|9201|9206|9101|5001|8081|3006|5000)'
_LEGACY_PORT_STANDALONE = r'(?:3011|13011|18081|19101|19200|19201|19202|19206|9200|9201|9206|9101)'
_HARDCODED_PORT_RE = re.compile(
    rf'''(?ix)
    (?:port|端口)\s*[:=：]?\s*["']?{_PORT_NUMBERS}(?![\w.])
    | https?://[^\s"'`]+:{_PORT_NUMBERS}(?![\w.])
    | (?<![\w.]){_LEGACY_PORT_STANDALONE}(?![\w.])
    '''
)
_QUOTED_SECRET_RE = re.compile(
    r'''(?i)\b([A-Z0-9_]*(?:SECRET|PASSWORD|PASSWD|TOKEN|API_KEY|APP_SECRET|WEBHOOK)[A-Z0-9_]*)\s*["']?\s*[:=]\s*["']([^"']+)["']'''
)
_ENV_SECRET_RE = re.compile(
    r'^\s*([A-Z0-9_]*(?:SECRET|PASSWORD|PASSWD|TOKEN|API_KEY|APP_SECRET|WEBHOOK)[A-Z0-9_]*)\s*=\s*(.*)$'
)
_PLACEHOLDER_PREFIXES = ('change_me', 'your_', '<', '${', '$', 'os.environ', 'env(', 'none', '')
_WHITELIST_DIRS = (
    'docs/specs/spec-ops-topology-deploy-infra-2026-12-17',
    'docs/research',
)


def _is_placeholder(value: str) -> bool:
    raw = (value or '').strip().strip('"\'')
    low = raw.lower()
    if not low:
        return True
    if '从环境变量' in raw:
        return True
    return any(low.startswith(p) for p in _PLACEHOLDER_PREFIXES)


def _scan_text(path: Path, rel: str, text: str) -> List[Dict[str, Any]]:
    hits: List[Dict[str, Any]] = []
    is_env_example = rel == '.env.example'
    for lineno, line in enumerate(text.splitlines(), 1):
        masked = line
        for m in _LEGACY_SECRET_RE.finditer(line):
            hits.append({'file': rel, 'line': lineno, 'rule': 'plaintext_secret',
                         'detail': 'legacy v007 literal'})
            masked = masked.replace(m.group(0), '***')
        for m in _IPV4_RE.finditer(line):
            hits.append({'file': rel, 'line': lineno, 'rule': 'hardcoded_ip',
                         'detail': m.group(0)})
            masked = masked.replace(m.group(0), '***')
        if not is_env_example:
            for m in _HARDCODED_PORT_RE.finditer(line):
                hits.append({'file': rel, 'line': lineno, 'rule': 'hardcoded_port',
                             'detail': m.group(0)})
                masked = masked.replace(m.group(0), '***')
        if path.suffix in ('.env', '.example', '.production') or rel.startswith('.env'):
            m = _ENV_SECRET_RE.match(line)
            if m and not _is_placeholder(m.group(2)):
                hits.append({'file': rel, 'line': lineno, 'rule': 'plaintext_secret',
                             'detail': f'{m.group(1)}=<redacted>'})
        else:
            for m in _QUOTED_SECRET_RE.finditer(line):
                if not _is_placeholder(m.group(2)):
                    hits.append({'file': rel, 'line': lineno, 'rule': 'plaintext_secret',
                                 'detail': f'{m.group(1)}=<redacted>'})
                    masked = masked.replace(m.group(2), '***')
        if 'SHA256(secret+hour)' in line or 'hashlib.sha256' in line and 'v007' in line:
            hits.append({'file': rel, 'line': lineno, 'rule': 'token_formula',
                         'detail': 'default secret/token formula'})
    return hits


def scan_repo(repo_root: Optional[Path] = None) -> Tuple[List[str], List[Dict[str, Any]]]:
    root = repo_root or REPO_ROOT
    files: List[str] = []
    for rel in SCAN_TARGET_FILES:
        if (root / rel).is_file():
            files.append(rel)
    # tracked .env* (git ls-files)，避免把本地未提交 .env 当仓库内容
    try:
        import subprocess
        out = subprocess.run(
            ['git', '-C', str(root), 'ls-files', '.env*'],
            capture_output=True, text=True, timeout=15, check=False,
        )
        tracked_env = [line.strip() for line in out.stdout.splitlines() if line.strip()]
    except Exception:  # noqa: BLE001
        tracked_env = [p.name for p in root.glob('.env*') if p.is_file()]
    for rel in tracked_env:
        rel = rel.replace('\\', '/')
        if rel not in files and (root / rel).is_file():
            files.append(rel)
    files = [f for f in files if not any(f.startswith(d + '/') for d in _WHITELIST_DIRS)]
    hits: List[Dict[str, Any]] = []
    for rel in files:
        path = root / rel
        try:
            text = path.read_text(encoding='utf-8', errors='replace')
        except Exception as exc:  # noqa: BLE001
            hits.append({'file': rel, 'line': 0, 'rule': 'read_error', 'detail': str(exc)})
            continue
        hits.extend(_scan_text(path, rel, text))
    return files, hits


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='校验 deploy_topology.yaml 数据库后端声明')
    parser.add_argument('--file', default=str(DEFAULT_TOPOLOGY))
    parser.add_argument('--json', action='store_true')
    parser.add_argument('--scan-all', action='store_true',
                        help='扫描明文 secret/token 公式与硬编码环境 IP/端口（唯一入口）')
    parser.add_argument('--print-backend', metavar='TARGET', default=None,
                        help='输出指定 target 声明的 backend（供脚本按拓扑分派）')
    args = parser.parse_args(argv)
    if args.scan_all:
        files, hits = scan_repo()
        if args.json:
            print(json.dumps({'files': files, 'hit_count': len(hits), 'hits': hits},
                             ensure_ascii=False, indent=2))
        elif hits:
            print(f'[FAIL] 扫描发现 {len(hits)} 项命中 ({len(files)} 文件):')
            for h in hits:
                print(f"  - {h['file']}:{h['line']} [{h['rule']}] {h['detail']}")
        else:
            print(f'[OK] 扫描通过: 0 项命中 ({len(files)} 文件)')
        return 0 if not hits else 1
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
