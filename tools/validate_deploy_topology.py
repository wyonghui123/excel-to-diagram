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
    return errors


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
