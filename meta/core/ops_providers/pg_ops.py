# -*- coding: utf-8 -*-
"""PostgreSQL 运维 provider（Phase 1.6 WP7.2）。

依据: docs/specs/spec-tenant-pg-rls-2026-12-16/spec.md §3.13 P0 / WP7.2
职责:
- 迁入原 ``meta.core.pg_ops`` 全部 PG 运维实现（备份 / 恢复 / 健康检查 / 恢复演练）；
- 通过 ``PgOpsProvider`` 暴露统一 OpsProvider 契约，供 ``meta.core.db_ops`` 中性门面消费；
- 保留原模块公共函数与 CLI 兼容，避免既有调用方/测试断裂。

边界:
- 本模块属于 PG provider 白名单文件，允许 import PG 专有模块与常量；
- 通用核心不得直接 import 本模块，必须经 profile/provider 或兼容门面。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from meta.core.backend_contracts import get_profile
from meta.core.db_backends import (
    BACKEND_PG,
    BACKEND_PROFILES,
    BackendConfigError,
    ENV_RUNTIME_PG_DSN,
    ENV_RUNTIME_PG_ROLE_DSNS,
    parse_dsn,
    validate_runtime_pg_dsn,
)
from meta.core.ops_providers import OpsProvider

_PG_PROFILE = get_profile(BACKEND_PG)
_PG_ENV = _PG_PROFILE.env_constants
MIN_PG_VERSION = int(_PG_PROFILE.min_version or 0)
ROLE_APP = _PG_ENV['role_app']
ROLE_MIGRATOR = _PG_ENV['role_migrator']
ROLE_OPS = _PG_ENV['role_ops']

PROJECT_ROOT = Path(__file__).resolve().parents[3]
PG_BASELINE_MIGRATION_NAME = _PG_ENV['baseline_migration_name']
PG_RLS_ARTIFACT_REL = Path(_PG_ENV['rls_artifact_rel'])
_DB_NAME_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')


# ---------------------------------------------------------------------------
# DSN / 二进制 / 子进程
# ---------------------------------------------------------------------------

def mask_dsn(dsn: Optional[str]) -> str:
    """脱敏 DSN（隐藏密码），用于日志/返回值。"""
    if not dsn:
        return ''
    try:
        info = parse_dsn(dsn)
    except Exception:  # noqa: BLE001 - 非法 DSN 不泄露原文
        return '***'
    auth = info['user']
    if info['password']:
        auth += ':***'
    return '%s://%s@%s:%s/%s' % (
        info['scheme'], auth, info['host'], info['port'], info['database'],
    )


def resolve_ops_pg_dsn(role: str = ROLE_MIGRATOR,
                       dsn: Optional[str] = None,
                       env: Optional[Mapping[str, str]] = None,
                       allow_runtime_dsn: bool = True) -> Dict[str, Any]:
    """按角色解析 PG DSN：角色专用 env -> 运行时 PG_DSN。"""
    environ = os.environ if env is None else env
    value = dsn
    role_env = ENV_RUNTIME_PG_ROLE_DSNS.get(role)
    if not value and role_env:
        value = environ.get(role_env)
    if not value and allow_runtime_dsn:
        value = environ.get(ENV_RUNTIME_PG_DSN)
    if not value or not str(value).strip():
        names = [n for n in (role_env, ENV_RUNTIME_PG_DSN) if n]
        raise BackendConfigError(
            '缺少 PG 连接串：请设置 %s' % ' 或 '.join(names)
        )
    return validate_runtime_pg_dsn(value, env={ENV_RUNTIME_PG_DSN: value})


def _exe_names(name: str) -> Tuple[str, ...]:
    if os.name == 'nt':
        return (name + '.exe', name)
    return (name,)


def find_pg_binary(name: str, env: Optional[Mapping[str, str]] = None) -> str:
    """定位 PostgreSQL 客户端二进制：PG_BIN_DIR -> PATH -> 本地常见安装路径。"""
    environ = os.environ if env is None else env
    bin_dir = environ.get('PG_BIN_DIR')
    if bin_dir:
        for exe in _exe_names(name):
            candidate = Path(bin_dir) / exe
            if candidate.is_file():
                return str(candidate)
        raise FileNotFoundError(
            'PG_BIN_DIR=%s 下找不到 %s' % (bin_dir, name)
        )
    found = shutil.which(name)
    if found:
        return found
    roots: List[Path] = []
    if os.name == 'nt':
        roots.append(Path('D:/pg'))
        program_files = os.environ.get('ProgramFiles')
        if program_files:
            roots.append(Path(program_files) / 'PostgreSQL')
    for root in roots:
        if not root.is_dir():
            continue
        for child in sorted(root.iterdir(), reverse=True):
            for sub in (child / 'pgsql' / 'bin', child / 'bin'):
                for exe in _exe_names(name):
                    candidate = sub / exe
                    if candidate.is_file():
                        return str(candidate)
    raise FileNotFoundError(
        '找不到 PostgreSQL 客户端 %s：请设置 PG_BIN_DIR 或加入 PATH' % name
    )


def _libpq_env(info: Mapping[str, Any],
               base_env: Optional[Mapping[str, str]] = None) -> Dict[str, str]:
    """构造 libpq 环境变量（口令走 env，不出现在命令行参数）。"""
    env = dict(os.environ if base_env is None else base_env)
    env[_PG_ENV['pghost']] = str(info['host'])
    env[_PG_ENV['pgport']] = str(info['port'])
    env[_PG_ENV['pgdatabase']] = str(info['database'])
    env[_PG_ENV['pguser']] = str(info['user'])
    env['PGCONNECT_TIMEOUT'] = '10'
    env[_PG_ENV['pgappname']] = 'meta-ops'
    if info.get('password'):
        env[_PG_ENV['pgpassword']] = str(info['password'])
    else:
        env.pop(_PG_ENV['pgpassword'], None)
    return env


def _decode_output(raw: Optional[bytes]) -> str:
    if not raw:
        return ''
    try:
        return raw.decode('utf-8')
    except UnicodeDecodeError:
        return raw.decode('gbk', errors='replace')


def _run_cmd(cmd: Sequence[str], env: Mapping[str, str], timeout: int = 600) -> str:
    proc = subprocess.run(
        list(cmd), env=dict(env), capture_output=True, timeout=timeout,
    )
    stdout = _decode_output(proc.stdout)
    stderr = _decode_output(proc.stderr)
    if proc.returncode != 0:
        detail = (stderr or stdout or '').strip()
        raise RuntimeError(
            '命令失败 (exit %s): %s: %s' % (
                proc.returncode, Path(cmd[0]).name,
                detail.splitlines()[-1] if detail else '无输出',
            )
        )
    return stdout


def _format_size(size_bytes: int) -> str:
    size = float(size_bytes)
    for unit in ['B', 'KB', 'MB', 'GB']:
        if size < 1024:
            return '%.1f%s' % (size, unit)
        size /= 1024
    return '%.1fTB' % size


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def _dsn_with_database(dsn: str, database: str) -> str:
    from urllib.parse import urlsplit, urlunsplit
    parts = urlsplit(dsn)
    return urlunsplit((parts.scheme, parts.netloc, '/' + database, parts.query, parts.fragment))


# ---------------------------------------------------------------------------
# 备份 / 校验
# ---------------------------------------------------------------------------

def pg_validate_backup(backup_path: str, env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """用 pg_restore --list 校验自定义格式备份。"""
    path = Path(backup_path)
    if not path.is_file():
        raise FileNotFoundError('备份文件不存在: %s' % path)
    pg_restore = find_pg_binary('pg_restore', env)
    out = _run_cmd([pg_restore, '--list', str(path)], _libpq_env({'host': '127.0.0.1', 'port': 5432, 'database': 'postgres', 'user': 'postgres'}, env), timeout=120)
    entries = [line for line in out.splitlines() if line and not line.startswith(';')]
    if not entries:
        raise RuntimeError('备份清单为空（无效备份）: %s' % path)
    return {
        'valid': True,
        'entries': len(entries),
        'tables': sum(1 for line in entries if ' TABLE ' in line),
        'path': str(path),
    }


def pg_dump_backup(dsn: str, output_path: str,
                   env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """PG 在线备份（custom 格式，含 --no-owner --no-acl 与产出校验）。"""
    info = parse_dsn(dsn)
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + '.partial')
    pg_dump = find_pg_binary('pg_dump', env)
    run_env = _libpq_env(info, env)
    start = datetime.now()
    try:
        _run_cmd(
            [pg_dump, '-Fc', '--no-owner', '--no-acl', '-f', str(tmp)],
            run_env, timeout=1800,
        )
        validation = pg_validate_backup(str(tmp), env)
        os.replace(tmp, out)
    except Exception:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        raise
    size_bytes = out.stat().st_size
    duration_ms = (datetime.now() - start).total_seconds() * 1000
    return {
        'success': True,
        'backend': BACKEND_PG,
        'filename': out.name,
        'path': str(out),
        'size_bytes': size_bytes,
        'size': _format_size(size_bytes),
        'duration_ms': round(duration_ms, 1),
        'format': 'custom',
        'format_flags': ['-Fc', '--no-owner', '--no-acl'],
        'dump_entries': validation['entries'],
        'integrity': 'pg_restore --list ok',
        'checksum_sha256': _sha256_file(out),
        'source': mask_dsn(dsn),
        'created_at': start.isoformat(),
    }


# ---------------------------------------------------------------------------
# 恢复 / 行数校验（SET row_security = off）
# ---------------------------------------------------------------------------

def _connect(dsn: str, database: Optional[str] = None, autocommit: bool = False):
    import psycopg2
    info = parse_dsn(dsn)
    kwargs: Dict[str, Any] = {
        'host': info['host'],
        'port': info['port'],
        'dbname': database or info['database'],
        'user': info['user'],
        'connect_timeout': 10,
        'application_name': 'meta-ops',
    }
    if info['password']:
        kwargs['password'] = info['password']
    conn = psycopg2.connect(**kwargs)
    conn.autocommit = autocommit
    return conn


def _validate_db_name(name: str) -> str:
    if not _DB_NAME_RE.match(name or ''):
        raise BackendConfigError('非法数据库名: %r' % (name,))
    return name


def pg_drop_database(admin_dsn: str, target_db: str) -> None:
    """以管理员连接 DROP DATABASE ... WITH (FORCE)（不存在则忽略）。"""
    _validate_db_name(target_db)
    import psycopg2
    from psycopg2 import sql
    info = parse_dsn(admin_dsn)
    conn = psycopg2.connect(
        host=info['host'], port=info['port'], dbname='postgres',
        user=info['user'], password=info['password'] or None,
        connect_timeout=10, application_name='meta-ops',
    )
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            cur.execute('SELECT 1 FROM pg_database WHERE datname = %s', (target_db,))
            if cur.fetchone() is None:
                return
            cur.execute(sql.SQL('DROP DATABASE {} WITH (FORCE)').format(
                sql.Identifier(target_db)))
    finally:
        conn.close()


def pg_restore_to_database(source_dsn: str, backup_path: str, target_db: str,
                           env: Optional[Mapping[str, str]] = None,
                           drop_existing: bool = True) -> Dict[str, Any]:
    """把 custom 格式备份恢复到一个（新）数据库，返回目标 DSN。"""
    _validate_db_name(target_db)
    validation = pg_validate_backup(backup_path, env)
    info = parse_dsn(source_dsn)
    import psycopg2
    from psycopg2 import sql
    admin = psycopg2.connect(
        host=info['host'], port=info['port'], dbname='postgres',
        user=info['user'], password=info['password'] or None,
        connect_timeout=10, application_name='meta-ops',
    )
    admin.autocommit = True
    try:
        with admin.cursor() as cur:
            cur.execute('SELECT 1 FROM pg_database WHERE datname = %s', (target_db,))
            exists = cur.fetchone() is not None
            if exists and not drop_existing:
                raise RuntimeError('目标库已存在且未允许覆盖: %s' % target_db)
            if exists:
                cur.execute(sql.SQL('DROP DATABASE {} WITH (FORCE)').format(
                    sql.Identifier(target_db)))
            cur.execute(sql.SQL('CREATE DATABASE {} OWNER {}').format(
                sql.Identifier(target_db), sql.Identifier(info['user'])))
    finally:
        admin.close()

    pg_restore = find_pg_binary('pg_restore', env)
    run_env = _libpq_env(info, env)
    run_env[_PG_ENV['pgdatabase']] = target_db
    start = datetime.now()
    _run_cmd(
        [pg_restore, '--no-owner', '--no-acl', '--exit-on-error',
         '-d', target_db, str(backup_path)],
        run_env, timeout=1800,
    )
    return {
        'target_db': target_db,
        'target_dsn': _dsn_with_database(info['dsn'], target_db),
        'dump_entries': validation['entries'],
        'duration_ms': round((datetime.now() - start).total_seconds() * 1000, 1),
    }


def pg_table_row_counts(dsn: str, schema: str = 'public',
                        tables: Optional[Iterable[str]] = None,
                        env: Optional[Mapping[str, str]] = None) -> Dict[str, int]:
    """在 row_security=off 下统计表行数；RLS 无法绕过时报错而非静默少行。"""
    from psycopg2 import sql
    conn = _connect(dsn)
    try:
        with conn.cursor() as cur:
            try:
                cur.execute('SET row_security = off')
            except Exception as exc:  # noqa: BLE001
                raise RuntimeError('设置 row_security=off 失败: %s' % exc)
            if tables is None:
                cur.execute(
                    'SELECT tablename FROM pg_tables WHERE schemaname = %s '
                    'ORDER BY tablename', (schema,),
                )
                names = [row[0] for row in cur.fetchall()]
            else:
                names = list(tables)
            counts: Dict[str, int] = {}
            for table in names:
                try:
                    cur.execute(sql.SQL('SELECT count(*) FROM {}.{}').format(
                        sql.Identifier(schema), sql.Identifier(table)))
                    counts[table] = int(cur.fetchone()[0])
                except Exception as exc:  # noqa: BLE001
                    conn.rollback()
                    raise RuntimeError(
                        '统计 %s.%s 行数失败（疑似 RLS 静默过滤/权限不足）: %s'
                        % (schema, table, exc)
                    )
            conn.commit()
            return counts
    finally:
        conn.close()


def pg_verify_restore(source_dsn: str, restored_dsn: str, backup_path: str,
                      env: Optional[Mapping[str, str]] = None,
                      tables: Optional[Iterable[str]] = None) -> Dict[str, Any]:
    """恢复后校验：备份清单 + row_security=off 源/目标逐表行数比对。"""
    validation = pg_validate_backup(backup_path, env)
    source_counts = pg_table_row_counts(source_dsn, tables=tables, env=env)
    restored_counts = pg_table_row_counts(restored_dsn, tables=tables, env=env)
    mismatches = []
    for table in sorted(source_counts):
        src = source_counts[table]
        dst = restored_counts.get(table)
        if dst != src:
            mismatches.append({'table': table, 'source': src, 'restored': dst})
    for table in sorted(set(restored_counts) - set(source_counts)):
        mismatches.append({'table': table, 'source': None, 'restored': restored_counts[table]})
    return {
        'ok': not mismatches,
        'row_security_off': True,
        'backup_validation': validation,
        'tables_compared': len(source_counts),
        'source_total_rows': sum(source_counts.values()),
        'restored_total_rows': sum(
            v for v in restored_counts.values() if v is not None),
        'mismatches': mismatches,
    }


def pg_restore_drill(source_dsn: str, backup_path: str,
                     scratch_db: str = 'meta_restore_drill',
                     env: Optional[Mapping[str, str]] = None,
                     keep: bool = False) -> Dict[str, Any]:
    """本地/预发恢复演练：建临时库 -> 恢复 -> row_security=off 行数校验 -> 清理。"""
    restore = pg_restore_to_database(
        source_dsn, backup_path, scratch_db, env=env, drop_existing=True)
    try:
        verify = pg_verify_restore(
            source_dsn, restore['target_dsn'], backup_path, env=env)
    finally:
        if not keep:
            try:
                pg_drop_database(source_dsn, scratch_db)
            except Exception:  # noqa: BLE001 - 清理失败不影响校验结果
                pass
    return {
        'ok': verify['ok'],
        'scratch_db': scratch_db,
        'dropped': not keep,
        'restore_duration_ms': restore['duration_ms'],
        **verify,
    }


# ---------------------------------------------------------------------------
# 健康检查
# ---------------------------------------------------------------------------

def _check(status: str, detail: str) -> Dict[str, str]:
    return {'status': status, 'detail': detail}


def pg_health_checks(dsn: Optional[str] = None,
                     role: str = ROLE_OPS,
                     env: Optional[Mapping[str, str]] = None,
                     allow_test_schemas: bool = False) -> Dict[str, Any]:
    """PG 健康检查聚合（pg_isready/版本/连接/事务/锁/基线/RLS/角色/schema）。"""
    info = resolve_ops_pg_dsn(role=role, dsn=dsn, env=env)
    dsn_str = info['dsn']
    checks: Dict[str, Dict[str, str]] = {}

    # 1. pg_isready
    try:
        pg_isready = find_pg_binary('pg_isready', env)
        proc = subprocess.run(
            [pg_isready, '-h', str(info['host']), '-p', str(info['port']),
             '-d', str(info['database']), '-t', '5'],
            env=_libpq_env(info, env), capture_output=True, timeout=10,
        )
        output = (_decode_output(proc.stdout) or _decode_output(proc.stderr)).strip()
        checks['pg_isready'] = _check('pass' if proc.returncode == 0 else 'fail', output)
    except Exception as exc:  # noqa: BLE001
        checks['pg_isready'] = _check('fail', str(exc))

    conn = None
    try:
        conn = _connect(dsn_str)
        with conn.cursor() as cur:
            cur.execute("SELECT current_setting('server_version_num')::int, version()")
            version_num, version_text = cur.fetchone()
            if version_num < MIN_PG_VERSION * 10000:
                checks['server_version'] = _check(
                    'fail', '版本低于最低要求 %s: %s' % (MIN_PG_VERSION, version_text))
            else:
                checks['server_version'] = _check(
                    'pass', version_text.split(',')[0])

            cur.execute('SELECT current_database(), current_user')
            db_name, db_user = cur.fetchone()

            cur.execute("SELECT count(*) FROM pg_stat_activity "
                        "WHERE datname = current_database()")
            active_conns = int(cur.fetchone()[0])
            cur.execute("SELECT current_setting('max_connections')::int")
            max_conns = int(cur.fetchone()[0])
            ratio = active_conns / float(max_conns) if max_conns else 0.0
            conn_status = 'warn' if ratio >= 0.8 else 'pass'
            checks['connections'] = _check(
                conn_status, '%d/%d (%.0f%%)' % (active_conns, max_conns, ratio * 100))

            cur.execute(
                "SELECT count(*) FROM pg_stat_activity "
                "WHERE datname = current_database() AND xact_start IS NOT NULL "
                "AND now() - xact_start > interval '5 minutes'")
            long_tx = int(cur.fetchone()[0])
            checks['long_transactions'] = _check(
                'fail' if long_tx > 0 else 'pass',
                '超过 5 分钟的事务: %d' % long_tx)

            cur.execute('SELECT count(*) FROM pg_locks WHERE NOT granted')
            waiting_locks = int(cur.fetchone()[0])
            checks['locks'] = _check(
                'fail' if waiting_locks > 0 else 'pass',
                '未授予锁等待: %d' % waiting_locks)

            # 基线
            cur.execute("SELECT to_regclass('schema_migrations')")
            reg = cur.fetchone()[0]
            if reg is None:
                checks['baseline'] = _check(
                    'fail', 'schema_migrations 不存在（未装载 PG 基线）')
            else:
                cur.execute(
                    'SELECT 1 FROM schema_migrations WHERE migration_name = %s',
                    (PG_BASELINE_MIGRATION_NAME,),
                )
                installed = cur.fetchone() is not None
                checks['baseline'] = _check(
                    'pass' if installed else 'fail',
                    'schema_migrations 含 %s' % PG_BASELINE_MIGRATION_NAME
                    if installed else
                    'schema_migrations 缺少 %s' % PG_BASELINE_MIGRATION_NAME)

            # RLS 生成物 + 策略
            artifact = PROJECT_ROOT / PG_RLS_ARTIFACT_REL
            cur.execute(
                "SELECT count(*) FROM pg_policies WHERE schemaname NOT IN "
                "('pg_catalog','information_schema')")
            policy_count = int(cur.fetchone()[0])
            if not artifact.exists():
                checks['rls_artifact'] = _check(
                    'warn', '%s 未生成 (Phase 3 前允许); 已安装策略: %d'
                    % (artifact.name, policy_count))
            else:
                checksum = _sha256_file(artifact)[:16]
                checks['rls_artifact'] = _check(
                    'pass', 'sha256=%s... 已安装策略: %d' % (checksum, policy_count))

            # meta_app 角色属性
            cur.execute(
                'SELECT rolcanlogin, rolsuper, rolbypassrls, rolcreatedb, '
                'rolcreaterole FROM pg_roles WHERE rolname = %s', (ROLE_APP,))
            row = cur.fetchone()
            if row is None:
                checks['app_role'] = _check('fail', '角色 %s 不存在' % ROLE_APP)
            else:
                canlogin, superuser, bypassrls, createdb, createrole = row
                cur.execute(
                    'SELECT count(*) FROM pg_tables WHERE tableowner = %s',
                    (ROLE_APP,))
                owned_tables = int(cur.fetchone()[0])
                attr_ok = (
                    bool(canlogin) and not superuser and not bypassrls
                    and not createdb and not createrole and owned_tables == 0
                )
                detail = (
                    'login=%s super=%s bypassrls=%s createdb=%s createrole=%s owned_tables=%d'
                    % (canlogin, superuser, bypassrls, createdb, createrole, owned_tables))
                checks['app_role'] = _check('pass' if attr_ok else 'fail', detail)

            # 孤儿 schema（系统/public 之外）
            cur.execute(
                "SELECT nspname FROM pg_namespace WHERE nspname NOT IN "
                "('pg_catalog','information_schema','public') "
                "AND nspname NOT LIKE 'pg_%' ORDER BY nspname")
            schemas = [r[0] for r in cur.fetchall()]
            test_prefix = BACKEND_PROFILES[BACKEND_PG].test_schema_prefix or 't_'
            test_schemas = [s for s in schemas if s.startswith(test_prefix)]
            other_schemas = [s for s in schemas if not s.startswith(test_prefix)]
            is_test_db = db_name.lower().endswith('_test')
            if other_schemas:
                checks['orphan_schemas'] = _check(
                    'fail', '非预期 schema: %s' % ', '.join(other_schemas))
            elif test_schemas and not is_test_db:
                checks['orphan_schemas'] = _check(
                    'warn', '非测试库存在测试 schema: %s' % ', '.join(test_schemas))
            elif test_schemas and not allow_test_schemas:
                checks['orphan_schemas'] = _check(
                    'pass', '测试库内测试 schema: %d 个' % len(test_schemas))
            else:
                checks['orphan_schemas'] = _check('pass', '无孤儿 schema')

            meta = {'database': db_name, 'current_user': db_user}
    except Exception as exc:  # noqa: BLE001
        checks['connect'] = _check('fail', str(exc))
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass

    statuses = [c['status'] for c in checks.values()]
    failed = sum(1 for s in statuses if s == 'fail')
    warnings = sum(1 for s in statuses if s == 'warn')
    if failed:
        overall = 'unhealthy'
    elif warnings:
        overall = 'degraded'
    else:
        overall = 'healthy'
    return {
        'backend': BACKEND_PG,
        'dsn': mask_dsn(dsn_str),
        'checks': checks,
        'summary': {
            'total': len(statuses),
            'passed': len(statuses) - failed - warnings,
            'failed': failed,
            'warnings': warnings,
        },
        'overall': overall,
        'meta': locals().get('meta', {}),
    }


def dispatch_backend(env: Optional[Mapping[str, str]] = None) -> str:
    """运维脚本后端分派入口（SQLite 为默认过渡 profile）。"""
    from meta.core.db_backends import resolve_runtime_backend
    return resolve_runtime_backend(env=env)


# ---------------------------------------------------------------------------
# OpsProvider 实现
# ---------------------------------------------------------------------------

class PgOpsProvider(OpsProvider):
    """PostgreSQL 运维 provider。"""

    backend = BACKEND_PG
    label = 'PostgreSQL'
    is_file_based = False
    backup_suffixes = ('.dump', '.pgdump')
    can_recover_in_place = False

    def resolve_dsn(self, role=None, dsn=None, env=None, allow_runtime_dsn=True):
        return resolve_ops_pg_dsn(
            role=role or ROLE_MIGRATOR, dsn=dsn, env=env,
            allow_runtime_dsn=allow_runtime_dsn,
        )

    def mask_dsn(self, dsn):
        return mask_dsn(dsn)

    def default_mask_dsn(self, env=None):
        environ = os.environ if env is None else env
        return mask_dsn(environ.get(ENV_RUNTIME_PG_DSN, ''))

    def health_checks(self, dsn=None, role=None, env=None, allow_test_schemas=False):
        return pg_health_checks(
            dsn=dsn, role=role or ROLE_OPS, env=env,
            allow_test_schemas=allow_test_schemas,
        )

    def diagnose(self, db_path=None, env=None):
        try:
            report = pg_health_checks(env=env)
        except Exception as exc:  # noqa: BLE001
            return {
                'healthy': False,
                'overall': 'unhealthy',
                'backend': BACKEND_PG,
                'dsn': '',
                'checks': {'connect': _check('fail', str(exc))},
                'recommendation': 'restore_drill',
            }
        healthy = report['overall'] != 'unhealthy'
        return {
            'healthy': healthy,
            'overall': report['overall'],
            'backend': BACKEND_PG,
            'dsn': report['dsn'],
            'checks': report['checks'],
            'recommendation': 'none' if healthy else 'restore_drill',
        }

    def backup(self, db_path=None, backup_dir=None, keep=24, env=None):
        backup_dir = backup_dir or str(PROJECT_ROOT / 'meta' / 'backups')
        try:
            info = resolve_ops_pg_dsn(role=ROLE_MIGRATOR, env=env)
            os.makedirs(backup_dir, exist_ok=True)
            timestamp = datetime.now().strftime('%Y%m%d-%H%M%S')
            filename = 'meta-%s.pgdump-%s.dump' % (info['database'], timestamp)
            result = pg_dump_backup(
                info['dsn'], os.path.join(backup_dir, filename), env=env)
            result['backend'] = BACKEND_PG
            return result
        except Exception as exc:  # noqa: BLE001
            return {'success': False, 'backend': BACKEND_PG, 'error': str(exc)}

    def backup_to(self, output_path, dsn=None, role=None, env=None):
        info = resolve_ops_pg_dsn(
            role=role or ROLE_MIGRATOR, dsn=dsn, env=env)
        return pg_dump_backup(info['dsn'], output_path, env=env)

    def verify_backup(self, backup_path, env=None):
        return pg_validate_backup(backup_path, env=env)

    def restore_drill(self, backup_path=None, dsn=None, role=None,
                      scratch_db='meta_restore_drill', keep=False, env=None):
        if not backup_path:
            raise ValueError('backup_path required')
        try:
            info = resolve_ops_pg_dsn(
                role=role or ROLE_MIGRATOR, dsn=dsn, env=env)
            result = pg_restore_drill(
                info['dsn'], backup_path, scratch_db=scratch_db,
                env=env, keep=keep,
            )
        except Exception as exc:  # noqa: BLE001
            return {
                'ok': False,
                'backend': BACKEND_PG,
                'restore_duration_ms': 0,
                'checks': {'scratch_db': scratch_db, 'dropped': None},
                'steps': [],
                'error': str(exc),
            }
        checks = {
            'scratch_db': result.get('scratch_db', scratch_db),
            'dropped': result.get('dropped'),
            'tables_compared': result.get('tables_compared'),
            'source_total_rows': result.get('source_total_rows'),
            'restored_total_rows': result.get('restored_total_rows'),
            'row_security_off': result.get('row_security_off'),
            'mismatches': result.get('mismatches', []),
        }
        steps = [
            '目标备份: %s' % os.path.basename(backup_path),
            '临时库: %s (dropped=%s)' % (
                checks['scratch_db'], checks['dropped']),
            '恢复耗时: %sms' % result.get('restore_duration_ms'),
            '比对表数: %s, 源行数: %s, 恢复行数: %s' % (
                checks['tables_compared'], checks['source_total_rows'],
                checks['restored_total_rows']),
            'row_security=off: %s' % checks['row_security_off'],
        ]
        normalized = dict(result)
        normalized.update({
            'backend': BACKEND_PG,
            'checks': checks,
            'steps': steps,
            'error': None if result.get('ok') else 'restore drill verification failed',
        })
        return normalized

    def recover(self, db_path=None, backup_path=None, env=None):
        return {
            'success': False,
            'backend': BACKEND_PG,
            'error': 'PostgreSQL 不支持原地文件恢复，请使用恢复演练 (restore-drill)',
        }

    def list_backups(self, backup_dir):
        if not backup_dir or not os.path.exists(backup_dir):
            return []
        backups = []
        for name in os.listdir(backup_dir):
            if not name.lower().endswith(self.backup_suffixes):
                continue
            full = os.path.join(backup_dir, name)
            if not os.path.isfile(full):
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
             if f.lower().endswith(self.backup_suffixes)],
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
        return 'PostgreSQL (backend=pg, PG_DSN)'

    # -- 维护操作（PG 原生实现） -----------------------------------------
    def maintenance_health_snapshot(self, data_source=None, db_path=None):
        snapshot = {
            'pool_stats': {},
            'write_queue_stats': {},
            'integrity': 'not_supported',
            'wal_info': {'supported': False},
            'db_size': '0B',
            'status': None,
        }
        try:
            if data_source is not None:
                connected = bool(getattr(data_source, 'is_connected', True))
                snapshot['pool_stats'] = {'connected': connected}
                snapshot['write_queue_stats'] = {'supported': False}
        except Exception as exc:  # noqa: BLE001
            snapshot['pool_stats'] = {'error': str(exc)}
        return snapshot

    def maintenance_capabilities(self):
        return {
            'vacuum_force': False,
            'analyze': True,
            'reindex': True,
            'integrity_check': False,
            'wal_checkpoint': False,
            'backup': False,
            'recover': False,
        }

    def maintenance_unsupported_message(self, operation):
        hints = {
            'vacuum_force': '请使用 VACUUM / pg_repack 等数据库原生维护工具',
            'integrity_check': '请使用 pg_amcheck / pg_verify_checksums 等外部工具',
            'wal_checkpoint': '请使用 CHECKPOINT / 归档工具',
            'backup': '请使用 pg_dump / ops provider 的备份 CLI',
            'recover': '请使用 pg_restore / ops provider 的恢复演练',
        }
        base = '{0} 当前后端不支持该维护操作'.format(operation)
        hint = hints.get(operation)
        return '{0}；{1}'.format(base, hint) if hint else base

    def maintenance_analyze(self, data_source):
        # 无表名 ANALYZE 会扫描全库（含系统目录），表多时触发锁溢出；
        # 改为逐表 ANALYZE（仅当前 search_path 可见表）
        tables = data_source.list_tables()
        for table in tables:
            safe = str(table).replace('"', '""')
            data_source.execute('ANALYZE "{0}"'.format(safe))
        return {'action': 'ANALYZE', 'status': 'completed'}

    def maintenance_reindex(self, data_source):
        tables = data_source.list_tables()
        for table in tables:
            safe = str(table).replace('"', '""')
            data_source.execute('REINDEX TABLE "{0}"'.format(safe))
        return {'action': 'REINDEX', 'tables': tables, 'status': 'completed'}


_SINGLETON = PgOpsProvider()


def create_provider() -> PgOpsProvider:
    """profile provider 工厂（meta.core.ops_providers.pg_ops:create_provider）。"""
    return _SINGLETON


# ---------------------------------------------------------------------------
# CLI（兼容旧 meta.core.pg_ops 入口）
# ---------------------------------------------------------------------------

def _cli_main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog='meta.core.pg_ops')
    sub = parser.add_subparsers(dest='command', required=True)

    sub.add_parser('backend', help='输出运行时数据库后端 (sqlite|pg)')

    p_mask = sub.add_parser('mask-dsn', help='DSN 脱敏输出')
    p_mask.add_argument('--dsn', default=None)

    p_health = sub.add_parser('health', help='PG 健康检查')
    p_health.add_argument('--dsn', default=None)
    p_health.add_argument('--role', default=ROLE_OPS)
    p_health.add_argument('--json', action='store_true')

    p_backup = sub.add_parser('backup', help='PG 备份')
    p_backup.add_argument('--output', required=True)
    p_backup.add_argument('--dsn', default=None)
    p_backup.add_argument('--role', default=ROLE_MIGRATOR)

    p_verify = sub.add_parser('verify-backup', help='校验备份清单')
    p_verify.add_argument('--file', required=True)

    p_drill = sub.add_parser('restore-drill', help='恢复演练')
    p_drill.add_argument('--file', required=True)
    p_drill.add_argument('--dsn', default=None)
    p_drill.add_argument('--role', default=ROLE_MIGRATOR)
    p_drill.add_argument('--scratch-db', default='meta_restore_drill')
    p_drill.add_argument('--keep', action='store_true')

    args = parser.parse_args(argv)

    try:
        if args.command == 'backend':
            print(dispatch_backend())
            return 0

        if args.command == 'mask-dsn':
            value = args.dsn
            if value is None:
                value = os.environ.get(ENV_RUNTIME_PG_DSN, '')
            print(mask_dsn(value))
            return 0

        if args.command == 'health':
            report = pg_health_checks(dsn=args.dsn, role=args.role)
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
            info = resolve_ops_pg_dsn(role=args.role, dsn=args.dsn)
            result = pg_dump_backup(info['dsn'], args.output)
            print(json.dumps(result, ensure_ascii=False))
            return 0

        if args.command == 'verify-backup':
            result = pg_validate_backup(args.file)
            print(json.dumps(result, ensure_ascii=False))
            return 0 if result.get('valid') else 1

        if args.command == 'restore-drill':
            info = resolve_ops_pg_dsn(role=args.role, dsn=args.dsn)
            result = pg_restore_drill(
                info['dsn'], args.file, scratch_db=args.scratch_db, keep=args.keep)
            print(json.dumps(result, ensure_ascii=False))
            return 0 if result.get('ok') else 1
    except Exception as exc:  # noqa: BLE001
        print('ERROR: %s' % exc, file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(_cli_main())
