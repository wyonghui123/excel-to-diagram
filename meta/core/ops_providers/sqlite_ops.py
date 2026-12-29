# -*- coding: utf-8 -*-
"""SQLite 运维 provider（Phase 1.6 WP7.2）。

依据: docs/specs/spec-tenant-pg-rls-2026-12-16/spec.md WP7.2

职责:
- 迁入 SQLite 备份（在线备份 API + integrity_check）、诊断（6 步）、
  恢复演练（临时副本 + 完整性/账本校验）与原地恢复逻辑；
- 通过 ``SqliteOpsProvider`` 暴露统一 OpsProvider 契约，供 ``meta.core.db_ops``
  中性门面消费。

边界:
- 本模块不得 import 任何 PG 专有模块。
"""

from __future__ import annotations

import gzip
import os
import shutil
import sqlite3
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

from meta.core.backend_contracts import BACKEND_SQLITE, get_profile
from meta.core.ops_providers import OpsProvider

_SQLITE_PROFILE = get_profile(BACKEND_SQLITE)
_SQLITE_ENV = _SQLITE_PROFILE.env_constants
PROJECT_ROOT = Path(__file__).resolve().parents[3]
_DEFAULT_DB = PROJECT_ROOT / 'meta' / 'architecture.db'
_DEFAULT_BACKUP_DIR = PROJECT_ROOT / 'meta' / 'backups'

_SQLITE_BACKUP_SUFFIXES = (
    '.bak', '.db', '.sqlite', '.sqlite3', '.sql', '.db.gz', '.sql.gz', '.sqlite.gz',
)


def _format_size(size_bytes: int) -> str:
    size = float(size_bytes)
    for unit in ['B', 'KB', 'MB', 'GB']:
        if size < 1024:
            return '%.1f%s' % (size, unit)
        size /= 1024
    return '%.1fTB' % size


def _resolve_db_path(db_path: Optional[str] = None,
                     env: Optional[Mapping[str, str]] = None) -> str:
    if db_path:
        return str(db_path)
    environ = os.environ if env is None else env
    for key in ('sqlite_path', 'sqlite_path_alias'):
        name = _SQLITE_ENV.get(key)
        if name:
            value = environ.get(name)
            if value:
                return str(value)
    return str(_DEFAULT_DB)


def _iter_scan_dirs(backup_dir: str) -> List[str]:
    """备份文件可能位于给定目录本身或其 db 子目录（拓扑 backup_root/db）。"""
    dirs: List[str] = []
    if backup_dir and os.path.isdir(backup_dir):
        dirs.append(backup_dir)
    db_sub = os.path.join(backup_dir, 'db') if backup_dir else ''
    if db_sub and os.path.isdir(db_sub):
        dirs.append(db_sub)
    return dirs


def _diagnose(db_path: str) -> Dict[str, Any]:
    """诊断 SQLite DB 健康状态。"""
    if not os.path.exists(db_path):
        return {
            'healthy': False,
            'checks': {'file_exists': {'status': 'fail', 'detail': '文件不存在: %s' % db_path}},
            'recommendation': 'recover_from_backup',
        }

    result: Dict[str, Any] = {
        'healthy': True,
        'checks': {},
        'recommendation': 'none',
    }
    result['checks']['file_exists'] = {
        'status': 'pass', 'detail': _format_size(os.path.getsize(db_path)),
    }

    conn = sqlite3.connect(db_path, timeout=10)
    try:
        try:
            integrity = conn.execute('PRAGMA integrity_check').fetchone()[0]
            if integrity == 'ok':
                result['checks']['integrity_check'] = {'status': 'pass', 'detail': integrity}
            else:
                result['checks']['integrity_check'] = {'status': 'fail', 'detail': integrity}
                result['healthy'] = False
                result['recommendation'] = 'recover_from_backup'
        except Exception as exc:  # noqa: BLE001
            result['checks']['integrity_check'] = {'status': 'fail', 'detail': str(exc)}
            result['healthy'] = False
            result['recommendation'] = 'recover_from_backup'

        try:
            quick = conn.execute('PRAGMA quick_check').fetchone()[0]
            if quick == 'ok':
                result['checks']['quick_check'] = {'status': 'pass', 'detail': quick}
            else:
                result['checks']['quick_check'] = {'status': 'fail', 'detail': quick}
                if result['healthy']:
                    result['healthy'] = False
                    result['recommendation'] = 'recover_from_backup'
        except Exception as exc:  # noqa: BLE001
            result['checks']['quick_check'] = {'status': 'fail', 'detail': str(exc)}
            if result['healthy']:
                result['healthy'] = False
                result['recommendation'] = 'recover_from_backup'

        try:
            journal = conn.execute('PRAGMA journal_mode').fetchone()[0]
            if journal.lower() == 'wal':
                result['checks']['journal_mode'] = {'status': 'pass', 'detail': journal}
            else:
                result['checks']['journal_mode'] = {
                    'status': 'warn', 'detail': '%s (推荐 WAL)' % journal,
                }
                if result['recommendation'] == 'none':
                    result['recommendation'] = 'checkpoint'
        except Exception as exc:  # noqa: BLE001
            result['checks']['journal_mode'] = {'status': 'fail', 'detail': str(exc)}

        try:
            row = conn.execute('SELECT 1').fetchone()
            if row and row[0] == 1:
                result['checks']['basic_read'] = {'status': 'pass', 'detail': 'SELECT 1 OK'}
            else:
                result['checks']['basic_read'] = {
                    'status': 'fail', 'detail': '结果异常: %s' % (row,),
                }
                if result['healthy']:
                    result['healthy'] = False
                    result['recommendation'] = 'recover_from_backup'
        except Exception as exc:  # noqa: BLE001
            result['checks']['basic_read'] = {'status': 'fail', 'detail': str(exc)}
            if result['healthy']:
                result['healthy'] = False
                result['recommendation'] = 'recover_from_backup'

        try:
            dv = conn.execute('PRAGMA data_version').fetchone()[0]
            result['checks']['data_version'] = {'status': 'pass', 'detail': str(dv)}
        except Exception as exc:  # noqa: BLE001
            result['checks']['data_version'] = {'status': 'warn', 'detail': str(exc)}
    finally:
        conn.close()
    return result


def _backup_to_file(db_path: str, output_path: str) -> Dict[str, Any]:
    parent = os.path.dirname(os.path.abspath(output_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    start = datetime.now()
    try:
        source = sqlite3.connect(db_path, timeout=30)
        dest = sqlite3.connect(output_path, timeout=30)
        try:
            source.backup(dest)
        finally:
            source.close()
            dest.close()

        check_conn = sqlite3.connect(output_path, timeout=5)
        try:
            integrity = check_conn.execute('PRAGMA integrity_check').fetchone()[0]
        finally:
            check_conn.close()

        duration_ms = (datetime.now() - start).total_seconds() * 1000
        size_bytes = os.path.getsize(output_path)
        if integrity != 'ok':
            try:
                os.remove(output_path)
            except OSError:
                pass
            return {
                'success': False,
                'backend': BACKEND_SQLITE,
                'error': '备份后 integrity_check 失败: %s' % integrity,
                'integrity': integrity,
            }
        return {
            'success': True,
            'backend': BACKEND_SQLITE,
            'filename': os.path.basename(output_path),
            'path': output_path,
            'size_bytes': size_bytes,
            'size': _format_size(size_bytes),
            'duration_ms': round(duration_ms, 1),
            'integrity': integrity,
            'created_at': start.isoformat(),
        }
    except Exception as exc:  # noqa: BLE001
        return {'success': False, 'backend': BACKEND_SQLITE, 'error': str(exc)}


def _sqlite_drill(backup_path: str) -> Dict[str, Any]:
    """从备份文件恢复到临时副本并校验（不触碰现网 DB）。"""
    steps = []
    temp_dir = tempfile.mkdtemp(prefix='recover_drill_')
    started = time.perf_counter()
    restored_path = os.path.join(temp_dir, 'restored.db')
    try:
        if backup_path.endswith('.gz'):
            steps.append('解压备份: %s' % os.path.basename(backup_path))
            with gzip.open(backup_path, 'rb') as src, open(restored_path, 'wb') as dst:
                shutil.copyfileobj(src, dst)
        else:
            steps.append('复制备份到临时库: %s' % os.path.basename(backup_path))
            shutil.copy2(backup_path, restored_path)

        conn = sqlite3.connect(restored_path)
        try:
            integrity = conn.execute('PRAGMA integrity_check').fetchone()[0]
            tables = [r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()]
            steps.append('恢复后 integrity_check: %s (tables=%d)' % (integrity, len(tables)))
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
            error = 'integrity_check 失败: %s' % integrity
        elif not ledger_ok:
            error = ('恢复后交付账本表校验失败: missing_tables=%s '
                     'missing_columns=%s' % (
                         ledger_check.get('missing_tables'),
                         ledger_check.get('missing_columns')))
        return {
            'ok': ok,
            'backend': BACKEND_SQLITE,
            'restore_duration_ms': elapsed_ms,
            'checks': checks,
            'steps': steps,
            'error': error,
        }
    except Exception as exc:  # noqa: BLE001
        elapsed_ms = int(round((time.perf_counter() - started) * 1000))
        return {
            'ok': False,
            'backend': BACKEND_SQLITE,
            'restore_duration_ms': elapsed_ms,
            'checks': {},
            'steps': steps,
            'error': str(exc),
        }
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def _recover_from_backup(db_path: str, backup_path: str) -> Dict[str, Any]:
    """从备份恢复 SQLite DB。"""
    backup_dir = os.path.dirname(backup_path)
    timestamp = datetime.now().strftime('%Y%m%d-%H%M%S')
    safety_name = 'architecture.db.recover-backup-%s.bak' % timestamp
    safety_path = os.path.join(backup_dir, safety_name)
    result: Dict[str, Any] = {'steps': []}

    try:
        check_conn = sqlite3.connect(backup_path, timeout=5)
        try:
            backup_integrity = check_conn.execute('PRAGMA integrity_check').fetchone()[0]
        finally:
            check_conn.close()
        if backup_integrity != 'ok':
            return {
                'success': False,
                'error': '备份 integrity_check 失败: %s' % backup_integrity,
                'steps': result['steps'],
            }
        result['steps'].append('备份验证 OK: %s' % backup_integrity)
    except Exception as exc:  # noqa: BLE001
        return {
            'success': False,
            'error': '备份验证失败: %s' % exc,
            'steps': result['steps'],
        }

    try:
        source = sqlite3.connect(db_path, timeout=30)
        dest = sqlite3.connect(safety_path, timeout=30)
        try:
            source.backup(dest)
        finally:
            source.close()
            dest.close()
        result['steps'].append('当前 DB 备份到: %s' % safety_name)
    except Exception as exc:  # noqa: BLE001
        return {
            'success': False,
            'error': '安全网备份失败: %s' % exc,
            'steps': result['steps'],
        }

    try:
        source = sqlite3.connect(backup_path, timeout=30)
        dest = sqlite3.connect(db_path, timeout=30)
        try:
            source.backup(dest)
        finally:
            source.close()
            dest.close()
        result['steps'].append('从 %s 恢复到 %s' % (
            os.path.basename(backup_path), os.path.basename(db_path)))
    except Exception as exc:  # noqa: BLE001
        return {
            'success': False,
            'error': '恢复失败: %s' % exc,
            'safety_path': safety_path,
            'steps': result['steps'],
        }

    try:
        check_conn = sqlite3.connect(db_path, timeout=5)
        try:
            after_integrity = check_conn.execute('PRAGMA integrity_check').fetchone()[0]
        finally:
            check_conn.close()
        result['integrity_after'] = after_integrity
        result['steps'].append('恢复后 integrity_check: %s' % after_integrity)
    except Exception as exc:  # noqa: BLE001
        return {
            'success': False,
            'error': '恢复后验证失败: %s' % exc,
            'safety_path': safety_path,
            'steps': result['steps'],
        }

    result['success'] = True
    result['safety_path'] = safety_path
    return result


class SqliteOpsProvider(OpsProvider):
    """SQLite 运维 provider。"""

    backend = BACKEND_SQLITE
    label = 'SQLite'
    is_file_based = True
    backup_suffixes = _SQLITE_BACKUP_SUFFIXES
    can_recover_in_place = True

    def resolve_dsn(self, role=None, dsn=None, env=None, allow_runtime_dsn=True):
        path = _resolve_db_path(dsn, env)
        return {
            'backend': BACKEND_SQLITE,
            'dsn': path,
            'path': path,
            'database': os.path.basename(path),
            'role': role,
        }

    def mask_dsn(self, dsn):
        return str(dsn or '')

    def default_mask_dsn(self, env=None):
        return self.mask_dsn(_resolve_db_path(None, env))

    def health_checks(self, dsn=None, role=None, env=None, allow_test_schemas=False):
        path = _resolve_db_path(dsn, env)
        diag = _diagnose(path)
        checks = diag['checks']
        statuses = [c['status'] for c in checks.values()]
        failed = sum(1 for s in statuses if s == 'fail')
        warnings = sum(1 for s in statuses if s == 'warn')
        overall = 'unhealthy' if failed else ('degraded' if warnings else 'healthy')
        return {
            'backend': BACKEND_SQLITE,
            'dsn': path,
            'checks': checks,
            'summary': {
                'total': len(statuses),
                'passed': len(statuses) - failed - warnings,
                'failed': failed,
                'warnings': warnings,
            },
            'overall': overall,
            'healthy': diag['healthy'],
            'recommendation': diag['recommendation'],
            'meta': {'database': os.path.basename(path)},
        }

    def diagnose(self, db_path=None, env=None):
        path = _resolve_db_path(db_path, env)
        diag = _diagnose(path)
        diag.update({
            'backend': BACKEND_SQLITE,
            'dsn': path,
            'overall': 'healthy' if diag['healthy'] else 'unhealthy',
        })
        return diag

    def backup(self, db_path=None, backup_dir=None, keep=24, env=None):
        path = _resolve_db_path(db_path, env)
        backup_dir = backup_dir or str(_DEFAULT_BACKUP_DIR)
        if not os.path.exists(path):
            return {'success': False, 'backend': BACKEND_SQLITE,
                    'error': 'DB 不存在: %s' % path}
        os.makedirs(backup_dir, exist_ok=True)
        timestamp = datetime.now().strftime('%Y%m%d-%H%M%S')
        backup_name = 'architecture.db.backup-%s.bak' % timestamp
        return _backup_to_file(path, os.path.join(backup_dir, backup_name))

    def backup_to(self, output_path, dsn=None, role=None, env=None):
        path = _resolve_db_path(dsn, env)
        if not os.path.exists(path):
            return {'success': False, 'backend': BACKEND_SQLITE,
                    'error': 'DB 不存在: %s' % path}
        return _backup_to_file(path, output_path)

    def verify_backup(self, backup_path, env=None):
        path = Path(backup_path)
        if not path.is_file():
            raise FileNotFoundError('备份文件不存在: %s' % path)
        conn = sqlite3.connect(str(path), timeout=5)
        try:
            integrity = conn.execute('PRAGMA integrity_check').fetchone()[0]
            tables = [r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()]
        finally:
            conn.close()
        return {
            'valid': integrity == 'ok',
            'integrity': integrity,
            'tables': len(tables),
            'path': str(path),
        }

    def restore_drill(self, backup_path=None, dsn=None, role=None,
                      scratch_db='meta_restore_drill', keep=False, env=None):
        if not backup_path:
            raise ValueError('backup_path required')
        result = _sqlite_drill(backup_path)
        result.update({
            'scratch_db': scratch_db,
            'dropped': True,
            'mismatches': [],
        })
        return result

    def recover(self, db_path=None, backup_path=None, env=None):
        if not backup_path:
            return {'success': False, 'backend': BACKEND_SQLITE,
                    'error': '缺少备份路径'}
        path = _resolve_db_path(db_path, env)
        return _recover_from_backup(path, backup_path)

    def list_backups(self, backup_dir):
        if not backup_dir or not os.path.exists(backup_dir):
            return []
        backups = []
        for scan_dir in _iter_scan_dirs(backup_dir):
            for name in os.listdir(scan_dir):
                full = os.path.join(scan_dir, name)
                if not os.path.isfile(full):
                    continue
                if not name.lower().endswith(_SQLITE_BACKUP_SUFFIXES):
                    continue
                mtime = os.path.getmtime(full)
                size = os.path.getsize(full)
                backups.append({
                    'filename': name,
                    'path': full,
                    'mtime': mtime,
                    'mtime_iso': datetime.fromtimestamp(mtime).isoformat(),
                    'size': size,
                    'size_label': _format_size(size),
                })
        backups.sort(key=lambda b: b['mtime'], reverse=True)
        return backups

    def cleanup_old_backups(self, backup_dir, keep=24):
        if not backup_dir or not os.path.exists(backup_dir):
            return 0
        names = sorted(
            [f for f in os.listdir(backup_dir)
             if f.endswith('.bak') or f.endswith('.dump')],
            key=lambda f: os.path.getmtime(os.path.join(backup_dir, f)),
        )
        to_delete = len(names) - keep
        if to_delete <= 0:
            return 0
        deleted = 0
        for old in names[:to_delete]:
            try:
                os.remove(os.path.join(backup_dir, old))
                deleted += 1
            except Exception as exc:  # noqa: BLE001
                print('  [WARNING] 删除失败 %s: %s' % (old, exc))
        return deleted

    def backup_source_label(self, db_path=None):
        return _resolve_db_path(db_path)

    # -- 维护操作（SQLite 原生实现） -------------------------------------
    def maintenance_health_snapshot(self, data_source=None, db_path=None):
        db_path = _resolve_db_path(db_path)
        snapshot = {
            'pool_stats': {},
            'write_queue_stats': {},
            'integrity': 'unknown',
            'wal_info': {},
            'db_size': '0B',
            'status': None,
        }
        try:
            ds = data_source
            if ds is None:
                from meta.core.datasource import get_data_source
                ds = get_data_source('sqlite', path=db_path)
            snapshot['pool_stats'] = ds.get_pool_stats()
            snapshot['write_queue_stats'] = ds.get_write_queue_stats()
        except Exception as exc:  # noqa: BLE001
            snapshot['pool_stats'] = {'error': str(exc)}
            snapshot['status'] = 'critical'

        from meta.core.safe_connect import safe_connect_for_read
        try:
            with safe_connect_for_read(db_path) as conn:
                check = conn.execute('PRAGMA integrity_check').fetchone()[0]
            snapshot['integrity'] = check
        except Exception as exc:  # noqa: BLE001
            snapshot['integrity'] = 'error: %s' % exc
        if snapshot['integrity'] != 'ok':
            snapshot['status'] = 'critical'

        try:
            with safe_connect_for_read(db_path) as conn:
                journal_mode = conn.execute('PRAGMA journal_mode').fetchone()[0]
                wal_info = {'journal_mode': journal_mode}
                if journal_mode.lower() == 'wal':
                    wal_file = db_path + '-wal'
                    wal_info['wal_file_size'] = _format_size(
                        os.path.getsize(wal_file) if os.path.exists(wal_file) else 0)
                    # [V007.39 BUG-FIX] TRUNCATE → PASSIVE
                    busy = conn.execute('PRAGMA wal_checkpoint(PASSIVE)').fetchone()
                    wal_info['checkpoint'] = {
                        'busy': busy[0] if busy else None,
                        'log_pages': busy[1] if busy else None,
                        'checkpointed_pages': busy[2] if busy else None,
                    }
                snapshot['wal_info'] = wal_info
        except Exception as exc:  # noqa: BLE001
            snapshot['wal_info'] = {'error': str(exc)}

        try:
            if os.path.exists(db_path):
                snapshot['db_size'] = _format_size(os.path.getsize(db_path))
        except Exception:  # noqa: BLE001
            pass
        return snapshot

    def maintenance_capabilities(self):
        return {
            'vacuum_force': True,
            'analyze': True,
            'reindex': True,
            'integrity_check': True,
            'wal_checkpoint': True,
            'backup': True,
            'recover': True,
        }

    def maintenance_vacuum_dry_run(self, data_source):
        db_size = 0
        db_path = getattr(data_source, '_db_path', None)
        if db_path and os.path.exists(db_path):
            db_size = os.path.getsize(db_path)
        try:
            freelist = data_source.query("PRAGMA freelist_count")
            page_count = data_source.query("PRAGMA page_count")
            free_count = freelist[0]['freelist_count'] if freelist else 0
            total_pages = page_count[0]['page_count'] if page_count else 0
            free_ratio = round(free_count / total_pages * 100, 1) if total_pages > 0 else 0
        except Exception:  # noqa: BLE001 统计失败不阻断 dry-run
            free_count = 0
            total_pages = 0
            free_ratio = 0
        return {
            'action': 'VACUUM',
            'dry_run': True,
            'current_size_bytes': db_size,
            'page_count': total_pages,
            'freelist_count': free_count,
            'free_ratio_pct': free_ratio,
            'recommendation': 'VACUUM recommended' if free_ratio > 30 else 'No action needed',
        }

    def maintenance_vacuum_force(self, data_source):
        data_source.execute("PRAGMA incremental_vacuum")
        return {'action': 'INCREMENTAL_VACUUM', 'status': 'completed'}

    def maintenance_analyze(self, data_source):
        data_source.execute("ANALYZE")
        return {'action': 'ANALYZE', 'status': 'completed'}

    def maintenance_reindex(self, data_source):
        tables = data_source.list_tables()
        for table in tables:
            safe = str(table).replace('"', '""')
            data_source.execute('REINDEX "{0}"'.format(safe))
        return {'action': 'REINDEX', 'tables': tables, 'status': 'completed'}

    def maintenance_integrity_check(self, data_source):
        return {
            'action': 'integrity_check',
            'result': data_source.query("PRAGMA integrity_check"),
        }

    def maintenance_wal_checkpoint(self, data_source, mode, checkpoint_manager=None):
        if checkpoint_manager:
            return checkpoint_manager.execute_checkpoint(mode)
        data_source.checkpoint(mode)
        return {'action': 'wal_checkpoint', 'mode': mode, 'status': 'completed'}


_SINGLETON = SqliteOpsProvider()


def create_provider() -> SqliteOpsProvider:
    """profile provider 工厂（meta.core.ops_providers.sqlite_ops:create_provider）。"""
    return _SINGLETON
