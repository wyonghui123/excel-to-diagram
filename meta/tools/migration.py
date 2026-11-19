# -*- coding: utf-8 -*-
"""统一迁移 CLI（M4-02 / FR-001）。

用法::

    python -m meta.tools.migration <kind> <mode> --target <t> \\
        [--options '<json>'] [--tenant-id N] [--plan-hash H] [--env E] \\
        [--db <sqlite path>]

  · kind ∈ schema|config|data；mode ∈ plan|compare|simulate|apply|verify|rollback；
  · `compare` 当前仅 config 轨支持（生成 compare.json 工件供后续 apply）；
  · `python -m meta.tools.migration maintenance [--staging-ttl 7] [--artifact-days 30]`
    清理过期 staging（错误批次永久保留）与迁移工件，供 cron / CI 调度；
  · `python -m meta.tools.migration profile set|list|show|delete ...`
    管理 `migration_profiles`（显式 rename 等覆盖项）；`--tenant-id` 此处指
    **profile 行所属租户**（默认 1），与顶层操作者租户含义不同；
  · `--tenant-id` 是**操作者租户**（写入 `task_runs.tenant_id`）；平台租户（0）
    跨租户执行时，目标租户通过 `options.tenant_id` 显式传入
    （如 `--tenant-id 0 --options '{"tenant_id": 5}'`）。

退出码: 0 成功 / 1 迁移失败（含 `ok=False` 的默认 fail 策略）/ 2 参数或用法错误。
"""

import argparse
import json
import os
import sys
import threading
import time
import traceback
import uuid

from meta.core.job_executor_registry import JobContext
from meta.core.job_run_store import JobRunStore
from meta.core.migration import errors
from meta.core.migration.kernel import make_migration_executor

KINDS = ('schema', 'config', 'data')
MODES = ('plan', 'compare', 'simulate', 'apply', 'verify', 'rollback')
JOB_CODE = 'migration.run'


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='python -m meta.tools.migration',
        description='统一迁移平台 CLI（schema / config / data 三轨）')
    parser.add_argument('kind', help='迁移轨道: %s' % '|'.join(KINDS))
    parser.add_argument('mode', help='执行模式: %s' % '|'.join(MODES))
    parser.add_argument('--target', required=True, help='迁移目标（表/对象/scope/文件）')
    parser.add_argument('--options', default=None,
                        help='JSON 对象字符串（如 options 参数）')
    parser.add_argument('--tenant-id', type=int, default=None,
                        help='操作者租户（平台=0）')
    parser.add_argument('--plan-hash', default=None,
                        help='plan 阶段输出的 plan_hash（apply/verify 必填）')
    parser.add_argument('--env', default=None, help='配置轨环境名（写入 options.env）')
    parser.add_argument('--db', default=None,
                        help='SQLite 数据库路径（默认平台库）')
    return parser


def _usage_error(message: str) -> int:
    print('用法错误: %s' % message, file=sys.stderr)
    return 2


def _parse_options(raw) -> dict:
    if not raw:
        return {}
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError('--options 必须是 JSON 对象')
    return data


def _build_data_source(db_path):
    from meta.core.datasource import get_data_source, get_platform_data_source

    if db_path:
        return get_data_source('sqlite', database=str(db_path))
    return get_platform_data_source()


def _run_key(kind: str, target: str, options: dict) -> str:
    plan_hash = str(options.get('plan_hash') or '').strip()
    key = 'migration:%s:%s' % (kind, target)
    return key + (':' + plan_hash if plan_hash else '')


def _create_run(store, params, run_key, tenant_id):
    """创建 run；`run_key` 命中终态行时追加随机后缀，避免 CLI 重跑失效。"""
    run_id = store.create_run(JOB_CODE, params=params, run_key=run_key,
                              tenant_id=tenant_id)
    if run_id is None:
        return None
    worker_id = 'cli:%s' % os.getpid()
    if store.claim(run_id, worker_id):
        return run_id, worker_id
    alt_key = '%s:%s' % (run_key, uuid.uuid4().hex[:8])
    run_id = store.create_run(JOB_CODE, params=params, run_key=alt_key,
                              tenant_id=tenant_id)
    if run_id is None or not store.claim(run_id, worker_id):
        return None
    return run_id, worker_id


def _context(run_id, params, store, worker_id) -> JobContext:
    return JobContext(
        run_id=run_id, job_code=JOB_CODE, params=params, attempt=1,
        deadline_monotonic=time.monotonic() + 3600,
        cancel_event=threading.Event(), store=store, worker_id=worker_id)


def _print_summary(run_id, status, result) -> None:
    payload = result.data or {}
    steps = payload.get('steps')
    summary = {
        'run_id': run_id,
        'status': status,
        'success': bool(result.success),
        'ok': payload.get('ok'),
        'kind': payload.get('kind'),
        'mode': payload.get('mode'),
        'target': payload.get('target'),
        'plan_hash': payload.get('plan_hash'),
        'steps': ([{'object': step.get('object'),
                    'action': step.get('action')} for step in steps]
                  if isinstance(steps, list) else None),
        'by_object': payload.get('by_object'),
        'mismatches_count': payload.get('mismatches_count'),
        'partial': payload.get('partial'),
        'warning': payload.get('warning'),
        'error_code': payload.get('error_code'),
        'detail': payload.get('detail') if not result.success else None,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))


def _print_failure(result) -> None:
    payload = result.data or {}
    print('error_code: %s' % (payload.get('error_code') or 'APPLY_FAILED'),
          file=sys.stderr)
    print('remediation: %s' % (payload.get('remediation') or errors.MANUAL),
          file=sys.stderr)
    print('detail: %s' % (result.error or payload.get('detail') or ''),
          file=sys.stderr)


def _build_maintenance_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='python -m meta.tools.migration maintenance',
        description='清理过期 staging 行与迁移工件（错误批次永久保留）')
    parser.add_argument('--staging-ttl', type=int, default=7,
                        help='staging 保留天数（默认 7）')
    parser.add_argument('--artifact-days', type=int, default=30,
                        help='迁移工件保留天数（默认 30）')
    parser.add_argument('--artifacts-root', default=None,
                        help='工件根目录（默认 .runtime/migration）')
    parser.add_argument('--db', default=None, help='SQLite 数据库路径')
    return parser


def _run_maintenance(argv, data_source=None) -> int:
    from meta.core.migration.artifacts import ArtifactStore
    from meta.services.import_staging_service import ImportStagingService

    args = _build_maintenance_parser().parse_args(argv)
    try:
        ds = data_source if data_source is not None else _build_data_source(args.db)
        staging_rows = ImportStagingService(ds).purge_expired(
            ttl_days=args.staging_ttl)
        store = ArtifactStore(args.artifacts_root)
        runs = store.cleanup(days=args.artifact_days)
    except Exception as exc:  # noqa: BLE001 - CLI 兜底
        traceback.print_exc()
        print('error_code: %s' % errors.APPLY_FAILED, file=sys.stderr)
        print('remediation: %s' % errors.REMEDIATION[errors.APPLY_FAILED],
              file=sys.stderr)
        print('detail: %s' % exc, file=sys.stderr)
        return 1
    print(json.dumps({
        'staging_rows_purged': staging_rows,
        'artifact_runs_cleaned': runs,
        'staging_ttl_days': args.staging_ttl,
        'artifact_days': args.artifact_days,
    }, ensure_ascii=False, indent=2))
    return 0


def _build_profile_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='python -m meta.tools.migration profile',
        description='管理 migration_profiles（按 tenant/object/name/version upsert）')
    sub = parser.add_subparsers(dest='action')

    set_p = sub.add_parser('set', help='新增或更新 profile')
    set_p.add_argument('--object-type', required=True)
    set_p.add_argument('--name', default='default')
    set_p.add_argument('--version', type=int, default=1)
    set_p.add_argument('--tenant-id', type=int, default=1,
                       help='profile 行所属租户（默认 1）')
    set_p.add_argument('--bindings', required=True,
                       help='JSON 数组，如 \'[{"field": "code", '
                            '"rename_from": "领域编码"}]\'')
    set_p.add_argument('--target-structure', default='derived',
                       help='JSON 或 "derived"（默认，执行期现算）')
    set_p.add_argument('--dependencies', default='derived',
                       help='JSON 或 "derived"（默认，执行期现算）')
    set_p.add_argument('--validation-rules', default=None)
    set_p.add_argument('--source-structure', default=None)
    set_p.add_argument('--import-mode', default='upsert',
                       choices=['create', 'upsert', 'update_only', 'delete'])
    set_p.add_argument('--db', default=None, help='SQLite 数据库路径')

    list_p = sub.add_parser('list', help='列出 profile')
    list_p.add_argument('--object-type', default=None)
    list_p.add_argument('--tenant-id', type=int, default=1,
                        help='profile 行所属租户（默认 1）')
    list_p.add_argument('--db', default=None, help='SQLite 数据库路径')

    show_p = sub.add_parser('show', help='查看单个 profile（省略版本取最新）')
    show_p.add_argument('--object-type', required=True)
    show_p.add_argument('--name', default='default')
    show_p.add_argument('--version', type=int, default=None)
    show_p.add_argument('--tenant-id', type=int, default=1,
                        help='profile 行所属租户（默认 1）')
    show_p.add_argument('--db', default=None, help='SQLite 数据库路径')

    delete_p = sub.add_parser('delete', help='删除 profile（省略版本删全部版本）')
    delete_p.add_argument('--object-type', required=True)
    delete_p.add_argument('--name', default='default')
    delete_p.add_argument('--version', type=int, default=None)
    delete_p.add_argument('--tenant-id', type=int, default=1,
                          help='profile 行所属租户（默认 1）')
    delete_p.add_argument('--db', default=None, help='SQLite 数据库路径')
    return parser


def _run_profile(argv, data_source=None) -> int:
    from meta.core.migration import profile as profile_io

    args = _build_profile_parser().parse_args(argv)
    if not getattr(args, 'action', None):
        return _usage_error('profile 需要 set|list|show|delete 之一')

    try:
        ds = data_source if data_source is not None else _build_data_source(args.db)
        if args.action == 'set':
            result = profile_io.upsert_profile(
                ds, args.object_type, profile_name=args.name,
                version=args.version, tenant_id=args.tenant_id,
                bindings=args.bindings,
                target_structure=args.target_structure,
                dependencies=args.dependencies,
                validation_rules=args.validation_rules,
                source_structure=args.source_structure,
                import_mode_default=args.import_mode)
        elif args.action == 'list':
            result = profile_io.list_profiles(
                ds, tenant_id=args.tenant_id, object_type=args.object_type)
        elif args.action == 'show':
            result = profile_io.get_profile_record(
                ds, args.object_type, profile_name=args.name,
                version=args.version, tenant_id=args.tenant_id)
            if result is None:
                print('未找到 profile: object_type=%s profile_name=%s'
                      % (args.object_type, args.name), file=sys.stderr)
                return 1
        else:
            deleted = profile_io.delete_profile(
                ds, args.object_type, profile_name=args.name,
                version=args.version, tenant_id=args.tenant_id)
            result = {'deleted': deleted, 'object_type': args.object_type,
                      'profile_name': args.name, 'version': args.version,
                      'tenant_id': args.tenant_id}
    except ValueError as exc:
        return _usage_error(str(exc))
    except errors.MigrationError as exc:
        print('error_code: %s' % exc.code, file=sys.stderr)
        print('remediation: %s' % exc.remediation, file=sys.stderr)
        print('detail: %s' % exc, file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 - CLI 兜底
        traceback.print_exc()
        print('error_code: %s' % errors.APPLY_FAILED, file=sys.stderr)
        print('remediation: %s' % errors.REMEDIATION[errors.APPLY_FAILED],
              file=sys.stderr)
        print('detail: %s' % exc, file=sys.stderr)
        return 1

    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return 0


def main(argv=None, data_source=None, store=None, registry=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == 'maintenance':
        return _run_maintenance(argv[1:], data_source=data_source)
    if argv and argv[0] == 'profile':
        return _run_profile(argv[1:], data_source=data_source)

    args = _build_parser().parse_args(argv)

    if args.kind not in KINDS:
        return _usage_error('kind=%s 不在 %s' % (args.kind, '|'.join(KINDS)))
    if args.mode not in MODES:
        return _usage_error('mode=%s 不在 %s' % (args.mode, '|'.join(MODES)))
    try:
        options = _parse_options(args.options)
    except ValueError as exc:
        return _usage_error(str(exc))

    if args.plan_hash:
        options['plan_hash'] = args.plan_hash
    if args.env:
        options.setdefault('env', args.env)

    params = {'kind': args.kind, 'mode': args.mode,
              'target': args.target, 'options': options}

    try:
        ds = data_source if data_source is not None else _build_data_source(args.db)
        run_store = store if store is not None else JobRunStore(ds)
        created = _create_run(run_store, params,
                              _run_key(args.kind, args.target, options),
                              args.tenant_id)
        if created is None:
            print('error_code: APPLY_FAILED', file=sys.stderr)
            print('remediation: %s' % errors.REMEDIATION[errors.APPLY_FAILED],
                  file=sys.stderr)
            print('detail: 无法创建 %s run（作业定义缺失或 run 已终结）'
                  % JOB_CODE, file=sys.stderr)
            return 1
        run_id, worker_id = created
        if not run_store.start(run_id, worker_id):
            print('error_code: APPLY_FAILED', file=sys.stderr)
            print('remediation: retry', file=sys.stderr)
            print('detail: run=%s 无法进入 running 状态' % run_id, file=sys.stderr)
            return 1

        executor = make_migration_executor(ds, registry=registry, store=run_store)
        result = executor(_context(run_id, params, run_store, worker_id))
        status = run_store.finish(run_id, worker_id, result.success,
                                  result=result.data, error=result.error)
    except Exception:  # noqa: BLE001 - CLI 兜底：打印完整栈，不吞异常
        traceback.print_exc()
        print('error_code: %s' % errors.APPLY_FAILED, file=sys.stderr)
        print('remediation: %s' % errors.REMEDIATION[errors.APPLY_FAILED],
              file=sys.stderr)
        return 1

    _print_summary(run_id, status, result)
    if not result.success:
        _print_failure(result)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
