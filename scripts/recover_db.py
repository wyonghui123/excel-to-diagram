# -*- coding: utf-8 -*-
"""
[DECORATIVE] v3.16: DB 异常恢复脚本
===========================

自动检测 DB 损坏并从最新备份恢复。

Usage:
    # 干跑 (检测 + 推荐, 不执行)
    python scripts/recover_db.py

    # 自动恢复 (从最新备份)
    python scripts/recover_db.py --auto

    # 从指定备份恢复
    python scripts/recover_db.py --from-backup architecture.db.backup-20260606-150000.bak

    # 仅诊断
    python scripts/recover_db.py --diagnose

诊断 5 步:
    1. PRAGMA integrity_check
    2. PRAGMA quick_check
    3. journal_mode (应是 WAL)
    4. data_version (PRAGMA data_version)
    5. 尝试 SELECT 1 (基本可读性)

退出码:
    0 - 健康, 无需恢复
    1 - 损坏, 但未恢复
    2 - 损坏, 已自动恢复
    3 - 损坏, 恢复失败
"""
import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone

# [DECORATIVE] v3.16: 找项目根
_HERE = os.path.dirname(os.path.abspath(__file__))
_PROJECT_ROOT = os.path.dirname(_HERE)
sys.path.insert(0, _PROJECT_ROOT)

DEFAULT_DB = os.path.join(_PROJECT_ROOT, 'meta', 'architecture.db')
DEFAULT_BACKUP_DIR = os.path.join(_PROJECT_ROOT, 'meta', 'backups')
DEFAULT_DRILL_REPORT_DIR = os.path.join(_PROJECT_ROOT, 'var', 'drills')

# [A9] 演练目标 (O7 过渡期): RTO <= 4h, RPO <= 1h
RTO_TARGET_SEC = 4 * 3600
RPO_TARGET_SEC = 1 * 3600


def _format_size(size_bytes: int) -> str:
    size = float(size_bytes)
    for unit in ['B', 'KB', 'MB', 'GB']:
        if size < 1024:
            return '%.1f%s' % (size, unit)
        size /= 1024
    return '%.1fTB' % size


def _provider_info() -> dict:
    from meta.core.db_ops import provider_info
    return provider_info()


def diagnose(db_path: str) -> dict:
    """诊断 DB 健康状态

    Returns: {
        'healthy': bool,
        'checks': { check_name: {'status': 'pass'|'warn'|'fail', 'detail': str} },
        'recommendation': 'recover_from_backup' | 'checkpoint' | 'none'
    }
    """
    from meta.core import db_ops
    return db_ops.diagnose(db_path=db_path)


def list_backups(backup_dir: str = DEFAULT_BACKUP_DIR) -> list:
    """列出所有备份 (按时间倒序, 经 provider 后缀能力过滤)"""
    from meta.core import db_ops
    return db_ops.list_backups(backup_dir=backup_dir)


def _resolve_report_path(report_arg, backend: str, environment: str) -> str:
    if report_arg:
        return os.path.abspath(report_arg)
    day = datetime.now().strftime('%Y-%m-%d')
    return os.path.join(DEFAULT_DRILL_REPORT_DIR, f'{day}-{environment}-{backend}.json')


def _write_drill_report(report_path: str, report: dict) -> None:
    parent = os.path.dirname(os.path.abspath(report_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = report_path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write('\n')
    os.replace(tmp, report_path)


def _read_latest_success(environment: str):
    """读取拓扑 state_root 下 backup_status.json 的最近成功时间（缺失返回 None）。"""
    try:
        from tools.lib.backup_ops import backup_status_path, parse_ts, _read_json
        path = backup_status_path(environment)
        status = _read_json(path)
        ts = status.get('last_db_success_at') or status.get('last_success_at')
        return ts if parse_ts(ts) else None
    except Exception:
        return None


def _build_drill_report(*, backend: str, environment: str, backup_path: str,
                        ok: bool, restore_duration_ms: int, checks: dict,
                        error: str = None, extra: dict = None) -> dict:
    now = time.time()
    mtime = os.path.getmtime(backup_path) if backup_path and os.path.exists(backup_path) else None
    latest_success = _read_latest_success(environment)
    rto_seconds = round(restore_duration_ms / 1000.0, 3)
    rpo_seconds = round(now - mtime, 3) if mtime else None
    report = {
        'schema_version': 1,
        'kind': 'restore_drill',
        'environment': environment,
        'backend': backend,
        'generated_at': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
        'ok': bool(ok),
        'error': error,
        'backup_path': backup_path,
        'backup_filename': os.path.basename(backup_path) if backup_path else None,
        'backup_size_bytes': os.path.getsize(backup_path) if backup_path and os.path.exists(backup_path) else None,
        'backup_mtime': datetime.fromtimestamp(mtime, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ') if mtime else None,
        'latest_success_at': latest_success,
        'checks': checks,
        'restore_duration_ms': restore_duration_ms,
        'rto_seconds': rto_seconds,
        'rto_target_seconds': RTO_TARGET_SEC,
        'rto_ok': rto_seconds <= RTO_TARGET_SEC,
        'rpo_seconds': rpo_seconds,
        'rpo_target_seconds': RPO_TARGET_SEC,
        'rpo_ok': (rpo_seconds is not None and rpo_seconds <= RPO_TARGET_SEC),
    }
    if extra:
        report.update(extra)
    return report


def _print_report_summary(report: dict, report_path: str = None) -> None:
    print(f'  演练结果: ok={report.get("ok")} backend={report.get("backend")}')
    print(f'  RTO 实测: {report.get("rto_seconds")}s (目标 <= {report.get("rto_target_seconds")}s, '
          f'ok={report.get("rto_ok")})')
    print(f'  RPO 实测: {report.get("rpo_seconds")}s (目标 <= {report.get("rpo_target_seconds")}s, '
          f'ok={report.get("rpo_ok")})')
    if report_path:
        print(f'  演练报告: {report_path}')


def recover_from_backup(db_path: str, backup_path: str) -> dict:
    """从备份恢复 DB（经 provider 能力分派；仅文件型后端支持原地恢复）。"""
    from meta.core import db_ops
    return db_ops.recover(db_path=db_path, backup_path=backup_path)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description='DB 异常恢复 - DB 损坏预防方案 3/3',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument('--db', default=None, help=f'SQLite 数据库路径 (默认: {DEFAULT_DB} / 拓扑 db_path)')
    parser.add_argument('--backup-dir', default=None, help=f'备份目录 (默认: {DEFAULT_BACKUP_DIR} / 拓扑 backup_root)')
    parser.add_argument('--diagnose', action='store_true', help='仅诊断, 不恢复')
    parser.add_argument('--auto', action='store_true', help='自动从最新备份恢复')
    parser.add_argument('--from-backup', metavar='FILENAME', help='从指定备份恢复')
    parser.add_argument('--scratch-db', default=None, help='恢复演练临时库名 (默认 meta_restore_drill)')
    parser.add_argument('--keep-scratch', action='store_true', help='演练后保留临时库')
    parser.add_argument('--drill', action='store_true', help='强制执行恢复演练 (SQLite: 临时副本恢复+校验; PG: 临时库演练)')
    parser.add_argument('--report', default=None, help='演练报告 JSON 输出路径 (--drill 缺省写 var/drills/<date>-<env>-<backend>.json)')
    parser.add_argument('--env', default=os.environ.get('DEPLOY_ENV', 'production'),
                        help='拓扑环境 (默认 production / DEPLOY_ENV)')
    args = parser.parse_args(argv)

    explicit_db = args.db is not None
    explicit_backup_dir = args.backup_dir is not None
    args.db = args.db or DEFAULT_DB
    args.backup_dir = args.backup_dir or DEFAULT_BACKUP_DIR
    if args.drill:
        try:
            from tools.lib.deploy_topology import DeployTarget
            target = DeployTarget.from_name(args.env)
            if not explicit_db and target.db_path:
                args.db = target.db_path
            if not explicit_backup_dir:
                backup_root = target.paths.get('backup_root')
                if backup_root:
                    args.backup_dir = backup_root
                    db_sub = os.path.join(backup_root, 'db')
                    if os.path.isdir(db_sub):
                        args.backup_dir = db_sub
        except Exception:
            pass

    print(f'━' * 70)
    print(f'[DECORATIVE] v3.16: DB 异常恢复')
    print(f'━' * 70)
    try:
        info = _provider_info()
    except Exception as e:
        print(f'[X] 后端解析失败: {e}')
        return 1
    backend = info['backend']
    can_in_place = bool(info.get('can_recover_in_place'))
    is_file_based = bool(info.get('is_file_based'))
    print(f'数据库后端: {backend}')

    if is_file_based:
        print(f'数据库: {args.db}')
    print(f'备份目录: {args.backup_dir}')
    print(f'时间: {datetime.now().isoformat()}')
    print()

    # 1. 诊断
    print('━━━ 1. 诊断 ━━━')
    from meta.core import db_ops
    if is_file_based:
        diag = db_ops.diagnose(db_path=args.db)
    else:
        try:
            health = db_ops.health_checks()
        except Exception as e:
            print(f'[X] 健康检查失败: {e}')
            return 1
        healthy = health['overall'] != 'unhealthy'
        diag = {
            'healthy': healthy,
            'checks': health['checks'],
            'recommendation': 'none' if healthy else 'restore_drill',
            'dsn': health['dsn'],
            'overall': health['overall'],
        }
    for name, check in diag['checks'].items():
        icon = {'pass': '[OK]', 'warn': '[WARNING]', 'fail': '[X]'}.get(check['status'], '?')
        print(f'  {icon} {name:20s} {check["status"]:6s} {check["detail"]}')
    print()
    if diag.get('dsn'):
        print(f'后端: {backend} ({diag["dsn"]})')
    print(f'整体: {"[OK] 健康" if diag["healthy"] else "[X] 异常"}')
    if diag.get('recommendation'):
        print(f'推荐: {diag["recommendation"]}')
    print()

    if args.diagnose and not args.drill:
        return 0 if diag['healthy'] else 1

    if diag['healthy'] and not args.drill:
        print('[OK] DB 健康, 无需恢复')
        return 0

    # 2. 选备份
    print('━━━ 2. 选择备份 ━━━')
    backups = list_backups(args.backup_dir)
    if not backups:
        print(f'[X] 备份目录为空: {args.backup_dir}')
        if args.drill or args.report:
            report_path = _resolve_report_path(args.report, backend, args.env)
            report = _build_drill_report(
                backend=backend, environment=args.env, backup_path='',
                ok=False, restore_duration_ms=0,
                checks={'backup_dir': args.backup_dir}, error='no backup found')
            _write_drill_report(report_path, report)
            _print_report_summary(report, report_path)
        return 3

    print(f'  找到 {len(backups)} 个备份 (最新 5):')
    for i, b in enumerate(backups[:5]):
        size_label = b.get('size_label') or _format_size(b.get('size', 0))
        mtime_iso = b.get('mtime_iso') or datetime.fromtimestamp(b.get('mtime', 0)).isoformat()
        print(f'    {i+1}. {b["filename"]} ({size_label}, {mtime_iso})')
    print()

    if args.from_backup:
        target = None
        for b in backups:
            if b['filename'] == args.from_backup:
                target = b
                break
        if not target:
            print(f'[X] 指定备份不存在: {args.from_backup}')
            return 3
        backup_path = target['path']
        print(f'  使用指定备份: {args.from_backup}')
    elif args.auto or args.drill:
        target = backups[0]  # 最新
        backup_path = target['path']
        print(f'  自动使用最新备份: {target["filename"]}')
    else:
        print('  干跑模式 - 不执行恢复')
        print(f'  推荐: 用 --auto 自动恢复, --drill 演练, 或 --from-backup <filename> 指定')
        return 1

    if args.drill or not can_in_place:
        print()
        print(f'━━━ 3. 恢复演练 ({info.get("label", backend)}) ━━━')
        scratch_db = args.scratch_db or 'meta_restore_drill'
        report_path = _resolve_report_path(args.report, backend, args.env)
        started = time.perf_counter()
        try:
            drill = db_ops.restore_drill(
                backend=backend, backup_path=backup_path,
                scratch_db=scratch_db, keep=bool(args.keep_scratch))
        except Exception as e:
            elapsed_ms = int(round((time.perf_counter() - started) * 1000))
            print(f'[X] 恢复演练失败: {e}')
            if args.drill or args.report:
                report = _build_drill_report(
                    backend=backend, environment=args.env, backup_path=backup_path,
                    ok=False, restore_duration_ms=elapsed_ms,
                    checks={'scratch_db': scratch_db, 'dropped': None},
                    error=str(e))
                _write_drill_report(report_path, report)
                _print_report_summary(report, report_path)
            return 3
        duration_ms = drill.get('restore_duration_ms') or int(
            round((time.perf_counter() - started) * 1000))
        for step in drill.get('steps', []):
            print(f'  → {step}')
        report = _build_drill_report(
            backend=backend, environment=args.env, backup_path=backup_path,
            ok=bool(drill.get('ok')), restore_duration_ms=int(duration_ms),
            checks=drill.get('checks', {}), error=drill.get('error'))
        if args.drill or args.report:
            _write_drill_report(report_path, report)
            _print_report_summary(report, report_path)
        if not drill.get('ok'):
            for mm in drill.get('mismatches', []) or (drill.get('checks') or {}).get('mismatches', []):
                print(f'  [X] 不一致: {mm}')
            print(f'[X] 恢复演练失败: {drill.get("error")}')
            return 3
        print(f'[OK] {info.get("label", backend)} 恢复演练通过：备份可恢复且校验通过')
        return 2

    # 3. 恢复
    print()
    print('━━━ 3. 恢复 ━━━')
    result = recover_from_backup(args.db, backup_path)
    for step in result.get('steps', []):
        print(f'  → {step}')
    print()

    if not result.get('success'):
        print(f'[X] 恢复失败: {result.get("error")}')
        if 'safety_path' in result:
            print(f'  之前状态已保存到: {result["safety_path"]}')
        return 3

    print(f'[OK] 恢复成功')
    print(f'  恢复前状态: {result.get("safety_path", "N/A")}')
    print(f'  恢复后完整性: {result.get("integrity_after", "unknown")}')
    return 2


if __name__ == '__main__':
    sys.exit(main())
