# -*- coding: utf-8 -*-
"""数据库运维中性门面（Phase 1.6 WP7.2）。

依据: docs/specs/spec-tenant-pg-rls-2026-12-16/spec.md WP7.2

职责:
- 为备份/恢复/健康检查/诊断/恢复演练提供后端中性 API；
- 通过 profile ``ops`` provider 懒加载后端实现，禁止调用方按后端名分支；
- 提供统一 CLI（backend / mask-dsn / health / backup / verify-backup /
  restore-drill），供 shell 脚本与运维入口消费。

边界:
- 本模块不得 import 任何后端专有模块，不得比较后端字面量或读取后端 env 字面量。
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Dict, List, Mapping, Optional, Sequence

from meta.core.backend_contracts import (
    get_profile,
    resolve_backend_for_dialect,
    resolve_provider,
    resolve_runtime_backend,
)

__all__ = [
    'resolve_backend',
    'dispatch_backend',
    'provider_for',
    'provider_for_dialect',
    'provider_info',
    'maintenance_capabilities',
    'maintenance_unsupported_message',
    'resolve_dsn',
    'mask_dsn',
    'health_checks',
    'diagnose',
    'backup',
    'backup_to',
    'verify_backup',
    'restore_drill',
    'list_backups',
    'cleanup_old_backups',
    'recover',
    'can_recover_in_place',
    'backup_source_label',
    'describe_backend',
]


def resolve_backend(
    env: Optional[Mapping[str, str]] = None,
    raw: Optional[str] = None,
) -> str:
    return resolve_runtime_backend(raw=raw, env=env)


def dispatch_backend(env: Optional[Mapping[str, str]] = None) -> str:
    return resolve_runtime_backend(env=env)


def provider_for(
    backend: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Any:
    name = backend or resolve_backend(env=env)
    return resolve_provider(name, 'ops')


def provider_for_dialect(
    dialect: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Any:
    """按数据源方言解析 ops provider；未知方言时回退运行时后端。"""
    backend = resolve_backend_for_dialect(dialect) if dialect else None
    return provider_for(backend=backend, env=env)


def maintenance_capabilities(
    backend: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Dict[str, bool]:
    return provider_for(backend, env=env).maintenance_capabilities()


def maintenance_unsupported_message(
    operation: str,
    backend: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> str:
    return provider_for(backend, env=env).maintenance_unsupported_message(operation)


def provider_info(
    backend: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Dict[str, Any]:
    name = backend or resolve_backend(env=env)
    profile = get_profile(name)
    provider = resolve_provider(name, 'ops')
    return {
        'backend': profile.name,
        'label': getattr(provider, 'label', profile.name),
        'is_file_based': bool(getattr(provider, 'is_file_based', False)),
        'backup_suffixes': list(getattr(provider, 'backup_suffixes', ())),
        'can_recover_in_place': bool(getattr(provider, 'can_recover_in_place', False)),
    }


def describe_backend(
    backend: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Dict[str, Any]:
    return provider_info(backend=backend, env=env)


def resolve_dsn(
    backend: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
    *,
    role: Optional[str] = None,
    dsn: Optional[str] = None,
    allow_runtime_dsn: bool = True,
) -> Dict[str, Any]:
    provider = provider_for(backend, env=env)
    return provider.resolve_dsn(
        role=role, dsn=dsn, env=env, allow_runtime_dsn=allow_runtime_dsn)


def mask_dsn(
    backend: Optional[str] = None,
    dsn: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> str:
    provider = provider_for(backend, env=env)
    return provider.mask_dsn(dsn)


def health_checks(
    backend: Optional[str] = None,
    dsn: Optional[str] = None,
    role: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
    allow_test_schemas: bool = False,
) -> Dict[str, Any]:
    provider = provider_for(backend, env=env)
    return provider.health_checks(
        dsn=dsn, role=role, env=env, allow_test_schemas=allow_test_schemas)


def diagnose(
    backend: Optional[str] = None,
    db_path: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Dict[str, Any]:
    provider = provider_for(backend, env=env)
    return provider.diagnose(db_path=db_path, env=env)


def backup(
    backend: Optional[str] = None,
    db_path: Optional[str] = None,
    backup_dir: Optional[str] = None,
    keep: int = 24,
    env: Optional[Mapping[str, str]] = None,
) -> Dict[str, Any]:
    provider = provider_for(backend, env=env)
    return provider.backup(
        db_path=db_path, backup_dir=backup_dir, keep=keep, env=env)


def backup_to(
    backend: Optional[str] = None,
    output_path: Optional[str] = None,
    dsn: Optional[str] = None,
    role: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Dict[str, Any]:
    if not output_path:
        raise ValueError('output_path required')
    provider = provider_for(backend, env=env)
    return provider.backup_to(
        output_path=output_path, dsn=dsn, role=role, env=env)


def verify_backup(
    backend: Optional[str] = None,
    backup_path: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Dict[str, Any]:
    if not backup_path:
        raise ValueError('backup_path required')
    provider = provider_for(backend, env=env)
    return provider.verify_backup(backup_path, env=env)


def restore_drill(
    backend: Optional[str] = None,
    backup_path: Optional[str] = None,
    dsn: Optional[str] = None,
    role: Optional[str] = None,
    scratch_db: str = 'meta_restore_drill',
    keep: bool = False,
    env: Optional[Mapping[str, str]] = None,
) -> Dict[str, Any]:
    provider = provider_for(backend, env=env)
    return provider.restore_drill(
        backup_path=backup_path, dsn=dsn, role=role,
        scratch_db=scratch_db, keep=keep, env=env)


def list_backups(
    backend: Optional[str] = None,
    backup_dir: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> List[Dict[str, Any]]:
    provider = provider_for(backend, env=env)
    return provider.list_backups(backup_dir or '')


def cleanup_old_backups(
    backend: Optional[str] = None,
    backup_dir: Optional[str] = None,
    keep: int = 24,
    env: Optional[Mapping[str, str]] = None,
) -> int:
    provider = provider_for(backend, env=env)
    return provider.cleanup_old_backups(backup_dir or '', keep=keep)


def recover(
    backend: Optional[str] = None,
    db_path: Optional[str] = None,
    backup_path: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Dict[str, Any]:
    provider = provider_for(backend, env=env)
    return provider.recover(db_path=db_path, backup_path=backup_path, env=env)


def can_recover_in_place(
    backend: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> bool:
    provider = provider_for(backend, env=env)
    return bool(getattr(provider, 'can_recover_in_place', False))


def backup_source_label(
    backend: Optional[str] = None,
    db_path: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> str:
    provider = provider_for(backend, env=env)
    return provider.backup_source_label(db_path=db_path)


def _cli_main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog='meta.core.db_ops')
    sub = parser.add_subparsers(dest='command', required=True)

    sub.add_parser('backend', help='输出运行时数据库后端')

    p_mask = sub.add_parser('mask-dsn', help='DSN 脱敏输出')
    p_mask.add_argument('--dsn', default=None)
    p_mask.add_argument('--backend', default=None)

    p_health = sub.add_parser('health', help='数据库健康检查')
    p_health.add_argument('--dsn', default=None)
    p_health.add_argument('--role', default=None)
    p_health.add_argument('--json', action='store_true')
    p_health.add_argument('--backend', default=None)

    p_backup = sub.add_parser('backup', help='执行备份')
    p_backup.add_argument('--output', required=True)
    p_backup.add_argument('--dsn', default=None)
    p_backup.add_argument('--role', default=None)
    p_backup.add_argument('--backend', default=None)

    p_verify = sub.add_parser('verify-backup', help='校验备份')
    p_verify.add_argument('--file', required=True)
    p_verify.add_argument('--backend', default=None)

    p_drill = sub.add_parser('restore-drill', help='恢复演练')
    p_drill.add_argument('--file', required=True)
    p_drill.add_argument('--dsn', default=None)
    p_drill.add_argument('--role', default=None)
    p_drill.add_argument('--scratch-db', default='meta_restore_drill')
    p_drill.add_argument('--keep', action='store_true')
    p_drill.add_argument('--backend', default=None)

    args = parser.parse_args(argv)

    try:
        if args.command == 'backend':
            print(dispatch_backend())
            return 0

        if args.command == 'mask-dsn':
            provider = provider_for(args.backend)
            value = args.dsn
            if value is None:
                print(provider.default_mask_dsn())
            else:
                print(provider.mask_dsn(value))
            return 0

        if args.command == 'health':
            report = health_checks(
                backend=args.backend, dsn=args.dsn, role=args.role)
            if args.json:
                print(json.dumps(report, ensure_ascii=False))
            else:
                print('OVERALL %s (%s)' % (report['overall'], report['dsn']))
                for name, item in report['checks'].items():
                    print('%s|%s|%s' % (name, item['status'], item['detail']))
            if report['overall'] == 'unhealthy':
                return 1
            if report['overall'] == 'degraded':
                return 2
            return 0

        if args.command == 'backup':
            provider = provider_for(args.backend)
            result = provider.backup_to(
                output_path=args.output, dsn=args.dsn, role=args.role)
            print(json.dumps(result, ensure_ascii=False))
            return 0

        if args.command == 'verify-backup':
            result = verify_backup(
                backend=args.backend, backup_path=args.file)
            print(json.dumps(result, ensure_ascii=False))
            return 0 if result.get('valid') else 1

        if args.command == 'restore-drill':
            result = restore_drill(
                backend=args.backend, backup_path=args.file, dsn=args.dsn,
                role=args.role, scratch_db=args.scratch_db, keep=args.keep)
            print(json.dumps(result, ensure_ascii=False))
            return 0 if result.get('ok') else 1
    except Exception as exc:  # noqa: BLE001
        print('ERROR: %s' % exc, file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(_cli_main())
