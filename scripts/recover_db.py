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
import gzip
import json
import os
import shutil
import sqlite3
import sys
import tempfile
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
    for unit in ['B', 'KB', 'MB', 'GB']:
        if size_bytes < 1024:
            return f'{size_bytes:.1f}{unit}'
        size_bytes /= 1024
    return f'{size_bytes:.1f}TB'


def diagnose(db_path: str) -> dict:
    """诊断 DB 健康状态

    Returns: {
        'healthy': bool,
        'checks': { check_name: {'status': 'pass'|'warn'|'fail', 'detail': str} },
        'recommendation': 'recover_from_backup' | 'checkpoint' | 'none'
    }
    """
    if not os.path.exists(db_path):
        return {
            'healthy': False,
            'checks': {'file_exists': {'status': 'fail', 'detail': f'文件不存在: {db_path}'}},
            'recommendation': 'recover_from_backup',
        }

    result = {
        'healthy': True,
        'checks': {},
        'recommendation': 'none',
    }

    # Check 1: file_exists
    result['checks']['file_exists'] = {'status': 'pass', 'detail': f'{_format_size(os.path.getsize(db_path))}'}

    # Check 2-5: 需连接
    conn = sqlite3.connect(db_path, timeout=10)
    try:
        # Check 2: integrity_check
        try:
            integrity = conn.execute('PRAGMA integrity_check').fetchone()[0]
            if integrity == 'ok':
                result['checks']['integrity_check'] = {'status': 'pass', 'detail': integrity}
            else:
                result['checks']['integrity_check'] = {'status': 'fail', 'detail': integrity}
                result['healthy'] = False
                result['recommendation'] = 'recover_from_backup'
        except Exception as e:
            result['checks']['integrity_check'] = {'status': 'fail', 'detail': str(e)}
            result['healthy'] = False
            result['recommendation'] = 'recover_from_backup'

        # Check 3: quick_check (更快, 不彻底)
        try:
            quick = conn.execute('PRAGMA quick_check').fetchone()[0]
            if quick == 'ok':
                result['checks']['quick_check'] = {'status': 'pass', 'detail': quick}
            else:
                result['checks']['quick_check'] = {'status': 'fail', 'detail': quick}
                if result['healthy']:
                    result['healthy'] = False
                    result['recommendation'] = 'recover_from_backup'
        except Exception as e:
            result['checks']['quick_check'] = {'status': 'fail', 'detail': str(e)}
            if result['healthy']:
                result['healthy'] = False
                result['recommendation'] = 'recover_from_backup'

        # Check 4: journal_mode
        try:
            journal = conn.execute('PRAGMA journal_mode').fetchone()[0]
            if journal.lower() == 'wal':
                result['checks']['journal_mode'] = {'status': 'pass', 'detail': journal}
            else:
                result['checks']['journal_mode'] = {'status': 'warn', 'detail': f'{journal} (推荐 WAL)'}
                if result['recommendation'] == 'none':
                    result['recommendation'] = 'checkpoint'
        except Exception as e:
            result['checks']['journal_mode'] = {'status': 'fail', 'detail': str(e)}

        # Check 5: basic read
        try:
            r = conn.execute('SELECT 1').fetchone()
            if r and r[0] == 1:
                result['checks']['basic_read'] = {'status': 'pass', 'detail': 'SELECT 1 OK'}
            else:
                result['checks']['basic_read'] = {'status': 'fail', 'detail': f'结果异常: {r}'}
                if result['healthy']:
                    result['healthy'] = False
                    result['recommendation'] = 'recover_from_backup'
        except Exception as e:
            result['checks']['basic_read'] = {'status': 'fail', 'detail': str(e)}
            if result['healthy']:
                result['healthy'] = False
                result['recommendation'] = 'recover_from_backup'

        # Check 6: data_version
        try:
            dv = conn.execute('PRAGMA data_version').fetchone()[0]
            result['checks']['data_version'] = {'status': 'pass', 'detail': str(dv)}
        except Exception as e:
            result['checks']['data_version'] = {'status': 'warn', 'detail': str(e)}
    finally:
        conn.close()

    return result


_SQLITE_BACKUP_SUFFIXES = (
    '.bak', '.db', '.sqlite', '.sqlite3', '.sql', '.db.gz', '.sql.gz', '.sqlite.gz',
)


def _iter_scan_dirs(backup_dir: str) -> list:
    """备份文件可能位于给定目录本身或其 db 子目录（拓扑 backup_root/db）。"""
    dirs = []
    if backup_dir and os.path.isdir(backup_dir):
        dirs.append(backup_dir)
    db_sub = os.path.join(backup_dir, 'db') if backup_dir else ''
    if db_sub and os.path.isdir(db_sub):
        dirs.append(db_sub)
    return dirs


def list_backups(backup_dir: str = DEFAULT_BACKUP_DIR) -> list:
    """列出所有 SQLite 备份 (按时间倒序, 兼容 .bak 与 backup.sh 产物命名)"""
    backups = []
    for scan_dir in _iter_scan_dirs(backup_dir):
        for f in os.listdir(scan_dir):
            full = os.path.join(scan_dir, f)
            if not os.path.isfile(full):
                continue
            if not f.lower().endswith(_SQLITE_BACKUP_SUFFIXES):
                continue
            backups.append({
                'filename': f,
                'path': full,
                'mtime': os.path.getmtime(full),
                'size': os.path.getsize(full),
            })
    backups.sort(key=lambda b: b['mtime'], reverse=True)
    return backups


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


def _sqlite_drill(backup_path: str) -> dict:
    """从备份文件恢复到临时副本并校验（不触碰现网 DB）。"""
    steps = []
    temp_dir = tempfile.mkdtemp(prefix='recover_drill_')
    started = time.perf_counter()
    restored_path = os.path.join(temp_dir, 'restored.db')
    try:
        if backup_path.endswith('.gz'):
            steps.append(f'解压备份: {os.path.basename(backup_path)}')
            with gzip.open(backup_path, 'rb') as src, open(restored_path, 'wb') as dst:
                shutil.copyfileobj(src, dst)
        else:
            steps.append(f'复制备份到临时库: {os.path.basename(backup_path)}')
            shutil.copy2(backup_path, restored_path)

        conn = sqlite3.connect(restored_path)
        try:
            integrity = conn.execute('PRAGMA integrity_check').fetchone()[0]
            tables = [r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()]
            steps.append(f'恢复后 integrity_check: {integrity} (tables={len(tables)})')
            # AI-L9r：恢复后交付账本表/plan_hash 列校验（非平台最小库 not_applicable）
            from tools.lib.package_delivery_ops import inspect_restored_ledgers
            ledger_check = inspect_restored_ledgers(conn)
            steps.append(
                '恢复后交付账本校验: %s (applicable=%s)'
                % (ledger_check.get('status'), ledger_check.get('applicable')))
        finally:
            conn.close()
        elapsed_ms = int(round((time.perf_counter() - started) * 1000))
        ledger_ok = bool(ledger_check.get('ok', True))
        ok = integrity == 'ok' and ledger_ok
        checks = {
            'integrity_check': integrity,
            'table_count': len(tables),
            'ledger_tables': ledger_check,
        }
        error = None
        if integrity != 'ok':
            error = f'integrity_check 失败: {integrity}'
        elif not ledger_ok:
            error = ('恢复后交付账本表校验失败: missing_tables=%s '
                     'missing_columns=%s' % (
                         ledger_check.get('missing_tables'),
                         ledger_check.get('missing_columns')))
        return {
            'ok': ok,
            'restore_duration_ms': elapsed_ms,
            'checks': checks,
            'steps': steps,
            'error': error,
        }
    except Exception as exc:
        elapsed_ms = int(round((time.perf_counter() - started) * 1000))
        return {
            'ok': False,
            'restore_duration_ms': elapsed_ms,
            'checks': {},
            'steps': steps,
            'error': str(exc),
        }
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def _print_report_summary(report: dict, report_path: str = None) -> None:
    print(f'  演练结果: ok={report.get("ok")} backend={report.get("backend")}')
    print(f'  RTO 实测: {report.get("rto_seconds")}s (目标 <= {report.get("rto_target_seconds")}s, '
          f'ok={report.get("rto_ok")})')
    print(f'  RPO 实测: {report.get("rpo_seconds")}s (目标 <= {report.get("rpo_target_seconds")}s, '
          f'ok={report.get("rpo_ok")})')
    if report_path:
        print(f'  演练报告: {report_path}')


def recover_from_backup(db_path: str, backup_path: str) -> dict:
    """从备份恢复 DB

    流程:
    1. 备份当前 DB 到 .recover-backup-{timestamp}.bak (安全网)
    2. 从 backup_path 恢复到 db_path
    3. 验证恢复后完整性
    """
    backup_dir = os.path.dirname(backup_path)
    timestamp = datetime.now().strftime('%Y%m%d-%H%M%S')
    safety_name = f'architecture.db.recover-backup-{timestamp}.bak'
    safety_path = os.path.join(backup_dir, safety_name)

    result = {'steps': []}

    # Step 1: 验证备份完整性
    try:
        check_conn = sqlite3.connect(backup_path, timeout=5)
        try:
            backup_integrity = check_conn.execute('PRAGMA integrity_check').fetchone()[0]
        finally:
            check_conn.close()
        if backup_integrity != 'ok':
            return {
                'success': False,
                'error': f'备份 integrity_check 失败: {backup_integrity}',
                'steps': result['steps'],
            }
        result['steps'].append(f'备份验证 OK: {backup_integrity}')
    except Exception as e:
        return {
            'success': False,
            'error': f'备份验证失败: {e}',
            'steps': result['steps'],
        }

    # Step 2: 备份当前 DB (安全网)
    try:
        source = sqlite3.connect(db_path, timeout=30)
        dest = sqlite3.connect(safety_path, timeout=30)
        try:
            source.backup(dest)
        finally:
            source.close()
            dest.close()
        result['steps'].append(f'当前 DB 备份到: {safety_name}')
    except Exception as e:
        return {
            'success': False,
            'error': f'安全网备份失败: {e}',
            'steps': result['steps'],
        }

    # Step 3: 从备份恢复
    try:
        source = sqlite3.connect(backup_path, timeout=30)
        dest = sqlite3.connect(db_path, timeout=30)
        try:
            source.backup(dest)
        finally:
            source.close()
            dest.close()
        result['steps'].append(f'从 {os.path.basename(backup_path)} 恢复到 {os.path.basename(db_path)}')
    except Exception as e:
        return {
            'success': False,
            'error': f'恢复失败: {e}',
            'safety_path': safety_path,
            'steps': result['steps'],
        }

    # Step 4: 验证恢复后
    try:
        check_conn = sqlite3.connect(db_path, timeout=5)
        try:
            after_integrity = check_conn.execute('PRAGMA integrity_check').fetchone()[0]
        finally:
            check_conn.close()
        result['integrity_after'] = after_integrity
        result['steps'].append(f'恢复后 integrity_check: {after_integrity}')
    except Exception as e:
        return {
            'success': False,
            'error': f'恢复后验证失败: {e}',
            'safety_path': safety_path,
            'steps': result['steps'],
        }

    result['success'] = True
    result['safety_path'] = safety_path
    return result


def _resolve_ops_backend() -> str:
    """后端分派统一入口（DB_BACKEND 默认 sqlite，PG 走 pg_ops）。"""
    from meta.core.pg_ops import dispatch_backend
    return dispatch_backend()


def _list_pg_backups(backup_dir: str) -> list:
    if not os.path.exists(backup_dir):
        return []
    backups = []
    for f in os.listdir(backup_dir):
        if not (f.endswith('.dump') or f.endswith('.pgdump')):
            continue
        full = os.path.join(backup_dir, f)
        backups.append({
            'filename': f,
            'path': full,
            'mtime': os.path.getmtime(full),
            'size': os.path.getsize(full),
        })
    backups.sort(key=lambda b: b['mtime'], reverse=True)
    return backups


def _main_pg(args) -> int:
    """PG 分支：健康诊断 + 备份选择 + 临时库恢复演练（row_security=off 行数校验）。"""
    from meta.core.db_backends import BACKEND_PG
    from meta.core.pg_ops import pg_health_checks, pg_restore_drill, resolve_ops_pg_dsn
    from meta.core.pg_rls import ROLE_MIGRATOR

    print('━━━ 1. 诊断 (PostgreSQL) ━━━')
    try:
        health = pg_health_checks()
    except Exception as e:
        print(f'[X] PG 健康检查失败: {e}')
        return 1
    for name, check in health['checks'].items():
        icon = {'pass': '[OK]', 'warn': '[WARNING]', 'fail': '[X]'}.get(check['status'], '?')
        print(f'  {icon} {name:20s} {check["status"]:6s} {check["detail"]}')
    healthy = health['overall'] != 'unhealthy'
    print()
    print(f'后端: {BACKEND_PG} ({health["dsn"]})')
    print(f'整体: {"[OK] 健康" if healthy else "[X] 异常"} ({health["overall"]})')
    print()
    if args.diagnose:
        return 0 if healthy else 1
    if healthy and not args.drill:
        print('[OK] DB 健康, 无需恢复')
        return 0

    print('━━━ 2. 选择备份 ━━━')
    backups = _list_pg_backups(args.backup_dir)
    if not backups:
        print(f'[X] 备份目录为空: {args.backup_dir}')
        return 3
    for i, b in enumerate(backups[:5]):
        print(f'    {i+1}. {b["filename"]} ({_format_size(b["size"])}, '
              f'{datetime.fromtimestamp(b["mtime"]).isoformat()})')
    if args.from_backup:
        target = next((b for b in backups if b['filename'] == args.from_backup), None)
        if not target:
            print(f'[X] 指定备份不存在: {args.from_backup}')
            return 3
        backup_path = target['path']
    elif args.auto or args.drill:
        backup_path = backups[0]['path']
    else:
        print('  干跑模式 - 不执行恢复')
        print('  推荐: 用 --auto 或 --from-backup <filename>')
        return 1

    print()
    print('━━━ 3. 恢复演练 (临时库 + row_security=off 行数校验) ━━━')
    scratch_db = args.scratch_db or 'meta_restore_drill'
    report_path = _resolve_report_path(args.report, 'pg', args.env)
    started = time.perf_counter()
    try:
        info = resolve_ops_pg_dsn(role=ROLE_MIGRATOR)
        result = pg_restore_drill(
            info['dsn'], backup_path, scratch_db=scratch_db, keep=bool(args.keep_scratch))
    except Exception as e:
        print(f'[X] PG 恢复演练失败: {e}')
        if args.drill or args.report:
            elapsed_ms = int(round((time.perf_counter() - started) * 1000))
            report = _build_drill_report(
                backend='pg', environment=args.env, backup_path=backup_path,
                ok=False, restore_duration_ms=elapsed_ms,
                checks={'scratch_db': scratch_db, 'dropped': None},
                error=str(e))
            _write_drill_report(report_path, report)
            _print_report_summary(report, report_path)
        return 3
    duration_ms = result.get('restore_duration_ms') or int(round((time.perf_counter() - started) * 1000))
    print(f'  目标备份: {os.path.basename(backup_path)}')
    print(f'  临时库: {scratch_db} (dropped={result.get("dropped")})')
    print(f'  恢复耗时: {duration_ms}ms')
    print(f'  比对表数: {result.get("tables_compared")}, '
          f'源行数: {result.get("source_total_rows")}, '
          f'恢复行数: {result.get("restored_total_rows")}')
    print(f'  row_security=off: {result.get("row_security_off")}')
    report = _build_drill_report(
        backend='pg', environment=args.env, backup_path=backup_path,
        ok=bool(result.get('ok')), restore_duration_ms=int(duration_ms),
        checks={
            'scratch_db': scratch_db,
            'dropped': result.get('dropped'),
            'tables_compared': result.get('tables_compared'),
            'source_total_rows': result.get('source_total_rows'),
            'restored_total_rows': result.get('restored_total_rows'),
            'row_security_off': result.get('row_security_off'),
            'mismatches': result.get('mismatches', []),
        },
        error=None if result.get('ok') else 'restore drill verification failed')
    if args.drill or args.report:
        _write_drill_report(report_path, report)
        _print_report_summary(report, report_path)
    if not result.get('ok'):
        for mm in result.get('mismatches', []):
            print(f'  [X] 行数不一致: {mm}')
        print('[X] 恢复校验失败（疑似 RLS 静默丢行或恢复不完整）')
        return 3
    print('[OK] PG 恢复演练通过：备份可恢复且行数一致')
    return 2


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
    parser.add_argument('--scratch-db', default=None, help='PG 恢复演练临时库名 (默认 meta_restore_drill)')
    parser.add_argument('--keep-scratch', action='store_true', help='PG 演练后保留临时库')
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
        backend = _resolve_ops_backend()
    except Exception as e:
        print(f'[X] 后端解析失败: {e}')
        return 1
    print(f'数据库后端: {backend}')
    if backend == 'pg':
        print(f'备份目录: {args.backup_dir}')
        print(f'时间: {datetime.now().isoformat()}')
        print()
        return _main_pg(args)

    print(f'数据库: {args.db}')
    print(f'备份目录: {args.backup_dir}')
    print(f'时间: {datetime.now().isoformat()}')
    print()

    # 1. 诊断
    print('━━━ 1. 诊断 ━━━')
    diag = diagnose(args.db)
    for name, check in diag['checks'].items():
        icon = {'pass': '[OK]', 'warn': '[WARNING]', 'fail': '[X]'}.get(check['status'], '?')
        print(f'  {icon} {name:20s} {check["status"]:6s} {check["detail"]}')
    print()
    print(f'整体: {"[OK] 健康" if diag["healthy"] else "[X] 异常"}')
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
            report_path = _resolve_report_path(args.report, 'sqlite', args.env)
            report = _build_drill_report(
                backend='sqlite', environment=args.env, backup_path='',
                ok=False, restore_duration_ms=0,
                checks={'backup_dir': args.backup_dir}, error='no backup found')
            _write_drill_report(report_path, report)
            _print_report_summary(report, report_path)
        return 3

    print(f'  找到 {len(backups)} 个备份 (最新 5):')
    for i, b in enumerate(backups[:5]):
        print(f'    {i+1}. {b["filename"]} ({_format_size(b["size"])}, '
              f'{datetime.fromtimestamp(b["mtime"]).isoformat()})')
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

    if args.drill:
        print()
        print('━━━ 3. 恢复演练 (SQLite 临时副本 + integrity_check) ━━━')
        drill = _sqlite_drill(backup_path)
        for step in drill.get('steps', []):
            print(f'  → {step}')
        report = _build_drill_report(
            backend='sqlite', environment=args.env, backup_path=backup_path,
            ok=bool(drill.get('ok')), restore_duration_ms=int(drill.get('restore_duration_ms') or 0),
            checks=drill.get('checks', {}), error=drill.get('error'))
        report_path = _resolve_report_path(args.report, 'sqlite', args.env)
        _write_drill_report(report_path, report)
        _print_report_summary(report, report_path)
        if not drill.get('ok'):
            print(f'[X] SQLite 恢复演练失败: {drill.get("error")}')
            return 3
        print('[OK] SQLite 恢复演练通过：备份可恢复且完整性校验通过')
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
