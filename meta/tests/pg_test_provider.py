# -*- coding: utf-8 -*-
"""PostgreSQL 测试隔离 provider（由 meta.tests.test_db_support 按后端分派）。

多后端契约真源：``meta/core/db_backends.py``（本模块不重复声明 env 名/兼容对象/DSN 守卫）。

职责（均为 P0-1 约定的 provider 接口）：
- :func:`preflight`：DSN/驱动/版本校验 + 清扫超过 TTL 的孤儿测试 schema；
- :func:`make_ds`：每用例独立 schema（前缀取 profile.test_schema_prefix），适配器通过
  ``options='-c search_path=<schema> -c statement_timeout=<ms>'`` 隔离；
- :func:`make_seed`：会话级种子模板 schema（全量 YAML + PG 基线 + 迁移，内容哈希命名）；
- :func:`clone_seed`：从模板 schema 克隆一份独立 schema（表结构/数据 + 视图）；
- :func:`cleanup_all`：断连 → 断言 ``pg_stat_activity`` 无残留连接 → DROP SCHEMA；
- :func:`prepare_test_backend`：测试入口启动准备钩子（DSN/驱动/版本/env 注入）；
- :func:`wrap_platform_data_source`：单库语义下平台数据源与当前用例 PG 数据源同源
  （禁止回落到全局 SQLite 单例）；
- :func:`cleanup_case_state`：重置当前用例标记（供通用守卫 reset 调用）。
"""

from __future__ import annotations

import atexit
import hashlib
import json
import logging
import os
import re
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from meta.core import backend_manifests as _manifests
from meta.core import db_backends as _db

logger = logging.getLogger(__name__)

_TRACKED = []  # [(adapter, schema, app_name)]
_ADMIN = None
_ADMIN_KEY = None
_PG_DS_USED = False  # 当前用例是否创建过 PG 数据源（make_ds / clone_seed）
_ACTIVE_PG_DS = None  # 当前用例最近创建的 PG 数据源（单库语义下的平台库同源）
# [P2 批 51] 会话级持久 PG 数据源：不进入 _TRACKED，用例级 cleanup_all 不回收；
# 用例结束把 _ACTIVE_PG_DS 恢复为本数据源，session teardown 由 release_session_seed 回收。
_SESSION_DS = None
_SESSION_SCHEMA = None
_SESSION_APP_NAME = None

_SCHEMA_CREATED_AT_RE = re.compile(r'created_at=([0-9T:\-+.]+)')


# ---------------------------------------------------------------------------
# 后端/环境解析（统一消费 db_backends）
# ---------------------------------------------------------------------------
def _profile():
    return _db.get_profile(_db.BACKEND_PG)


def _statements_timeout_ms() -> int:
    raw = os.environ.get(_db.ENV_TEST_PG_STATEMENT_TIMEOUT_MS)
    try:
        value = int(raw) if raw not in (None, '') else _db.DEFAULT_PG_STATEMENT_TIMEOUT_MS
    except (TypeError, ValueError):
        value = _db.DEFAULT_PG_STATEMENT_TIMEOUT_MS
    return max(0, value)


def _schema_ttl_hours() -> float:
    raw = os.environ.get(_db.ENV_TEST_PG_SCHEMA_TTL_HOURS)
    try:
        value = float(raw) if raw not in (None, '') else float(_db.DEFAULT_PG_SCHEMA_TTL_HOURS)
    except (TypeError, ValueError):
        value = float(_db.DEFAULT_PG_SCHEMA_TTL_HOURS)
    return max(0.0, value)


def _schema_prefix() -> str:
    """[P1-4] 当前槽位的测试 schema 前缀（slot0='t_'，slotN='t_slotN_'）。"""
    return _db.pg_slot_schema_prefix()


def _app_name_base() -> str:
    base = os.environ.get(_db.ENV_TEST_PG_APP_NAME) or _db.DEFAULT_PG_APP_NAME
    worker = os.environ.get('PYTEST_XDIST_WORKER') or ('pid%s' % os.getpid())
    slot = _db.resolve_slot_id()
    return ('%s-%s-slot%d' % (base, worker, slot))[:52]


def _dsn_parts() -> dict:
    """解析并守卫 PG 测试 DSN（库名必须 ``_test`` 结尾，契约模块负责逃生口）。"""
    dsn = os.environ.get(_db.ENV_TEST_PG_DSN)
    if not dsn:
        for alias in _db.ENV_TEST_PG_DSN_ALIASES:
            dsn = os.environ.get(alias)
            if dsn:
                break
    info = _db.validate_test_dsn(dsn)
    info['application_name'] = _app_name_base() + '-admin'
    return info


def _admin():
    """复用一个 autocommit 管理连接：建/删测试 schema、清扫孤儿、检查残留连接。"""
    global _ADMIN, _ADMIN_KEY
    parts = _dsn_parts()
    key = (parts['dsn'], parts['application_name'], _statements_timeout_ms())
    if _ADMIN is not None and (getattr(_ADMIN, 'closed', 0) or _ADMIN_KEY != key):
        try:
            _ADMIN.close()
        except Exception:  # noqa: BLE001 - 重建连接失败不阻断
            pass
        _ADMIN = None
    if _ADMIN is None:
        import psycopg2

        kwargs = {
            'host': parts['host'],
            'port': parts['port'],
            'user': parts['user'],
            'database': parts['database'],
            'application_name': parts['application_name'],
        }
        if parts['password']:
            kwargs['password'] = parts['password']
        timeout_ms = _statements_timeout_ms()
        opts = '-c synchronous_commit=off -c jit=off'
        if timeout_ms > 0:
            opts += ' -c statement_timeout=%d' % timeout_ms
        kwargs['options'] = opts
        conn = psycopg2.connect(**kwargs)
        conn.autocommit = True
        _ADMIN = conn
        _ADMIN_KEY = key
    return _ADMIN


def _quote_ident(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def _created_at_iso() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S+00:00')


# ---------------------------------------------------------------------------
# 预检：连通性/版本/孤儿 schema 清扫
# ---------------------------------------------------------------------------
def sweep_orphan_schemas() -> int:
    """清扫前缀匹配且创建时间超过 TTL 的孤儿测试 schema（返回清理数量）。

    仅清理带 ``meta_test_created_at`` 注释（本工具创建）的 schema；无注释的历史
    遗留不自动删除，避免误删其他并发会话正在使用的 schema。
    """
    profile = _profile()
    base_prefix = profile.test_schema_prefix or 't_'
    prefix = _schema_prefix()
    ttl_hours = _schema_ttl_hours()
    if ttl_hours <= 0:
        return 0
    # slot0 的 't_' 前缀会匹配到其他槽位的 't_slotN_'，清扫时显式排除
    other_slot_re = re.compile(r'^%s%s\d+_' % (re.escape(base_prefix), 'slot'))
    like = prefix.replace('_', r'\_') + '%'
    now = datetime.now(timezone.utc)
    dropped = 0
    cur = _admin().cursor()
    try:
        cur.execute(
            "SELECT n.nspname, obj_description(n.oid, 'pg_namespace') "
            "FROM pg_namespace n WHERE n.nspname LIKE %s ESCAPE '\\'",
            (like,),
        )
        rows = cur.fetchall()
        for name, comment in rows:
            if prefix == base_prefix and other_slot_re.match(name):
                continue
            m = _SCHEMA_CREATED_AT_RE.search(comment or '')
            if not m:
                continue
            try:
                created = datetime.fromisoformat(m.group(1).replace('Z', '+00:00'))
            except ValueError:
                continue
            if created.tzinfo is None:
                created = created.replace(tzinfo=timezone.utc)
            if (now - created).total_seconds() < ttl_hours * 3600:
                continue
            try:
                _drop_schema(name)
                dropped += 1
            except Exception as e:  # noqa: BLE001 - 单个孤儿清理失败不影响预检
                logger.warning('清扫孤儿测试 schema 失败 %s: %s', name, e)
    finally:
        cur.close()
    if dropped:
        logger.info('已清扫 %d 个过期 PG 测试 schema', dropped)
    return dropped


def preflight() -> None:
    """PG 后端启动预检：DSN 守卫、驱动可用、版本 ≥ min_version、清扫孤儿 schema。"""
    parts = _dsn_parts()
    profile = _profile()
    cur = _admin().cursor()
    try:
        cur.execute('SHOW server_version_num')
        row = cur.fetchone()
        version_num = int(row[0]) if row else 0
    finally:
        cur.close()
    min_version = profile.min_version or 0
    if version_num < min_version * 10000:
        raise RuntimeError(
            'PostgreSQL >= %s required, got server_version_num=%s'
            % (min_version, version_num)
        )
    if parts.get('non_test_acknowledged'):
        logger.warning(
            'PG_TEST_DSN_ALLOW_NON_TEST=1: 正在非 %s 库 %r 上运行 PG 测试（结果不可用于门禁）',
            profile.test_dsn_suffix, parts['database'],
        )
    sweep_orphan_schemas()


# ---------------------------------------------------------------------------
# 隔离 schema 基础设施
# ---------------------------------------------------------------------------
def _schema_exists(schema: str) -> bool:
    cur = _admin().cursor()
    try:
        cur.execute('SELECT 1 FROM pg_namespace WHERE nspname = %s', (schema,))
        return cur.fetchone() is not None
    finally:
        cur.close()


def _create_schema(schema: str) -> None:
    cur = _admin().cursor()
    try:
        cur.execute('CREATE SCHEMA %s' % _quote_ident(schema))
        cur.execute(
            "COMMENT ON SCHEMA %s IS 'meta_test_created_at=%s'"
            % (_quote_ident(schema), _created_at_iso())
        )
    finally:
        cur.close()


_DROP_BATCH_SIZE = 50


def _schema_relations(schema: str, kinds) -> list:
    cur = _admin().cursor()
    try:
        cur.execute(
            'SELECT c.relname FROM pg_class c '
            'JOIN pg_namespace n ON n.oid = c.relnamespace '
            'WHERE n.nspname = %s AND c.relkind IN %s ORDER BY c.relname',
            (schema, tuple(kinds)),
        )
        return [row[0] for row in cur.fetchall()]
    finally:
        cur.close()


def _drop_schema(schema: str) -> None:
    """删除隔离 schema。

    不再对含数百张表的 schema 直接 ``DROP SCHEMA ... CASCADE``：单语句要为全部对象
    加锁，实测会超出 max_locks_per_transaction（out of shared memory）。改为逐批
    DROP VIEW / DROP TABLE（每语句自动提交后释放锁），最后 DROP SCHEMA 收尾
    （兼容函数等少量残留对象）。
    """
    cur = _admin().cursor()
    try:
        for kinds, verb in ((('v',), 'VIEW'), (('m',), 'MATERIALIZED VIEW')):
            for name in _schema_relations(schema, kinds):
                cur.execute(
                    'DROP %s IF EXISTS %s.%s CASCADE'
                    % (verb, _quote_ident(schema), _quote_ident(name))
                )
        tables = _schema_relations(schema, ('r', 'p', 'f'))
        for i in range(0, len(tables), _DROP_BATCH_SIZE):
            batch = tables[i:i + _DROP_BATCH_SIZE]
            cur.execute(
                'DROP TABLE IF EXISTS %s CASCADE' % ', '.join(
                    '%s.%s' % (_quote_ident(schema), _quote_ident(t)) for t in batch
                )
            )
        cur.execute('DROP SCHEMA IF EXISTS %s CASCADE' % _quote_ident(schema))
    finally:
        cur.close()


def _safe_drop_schema(schema: str) -> None:
    """清理路径：删除失败只记录日志，不掩盖原始异常。"""
    try:
        _drop_schema(schema)
    except Exception as e:  # noqa: BLE001 - 清理失败只记录
        logger.warning('DROP SCHEMA %s failed: %s', schema, e)


def _connect_adapter(schema: str):
    """连接到指定隔离 schema（search_path + statement_timeout + 兼容对象）。"""
    from meta.core.sql_adapters import PostgreSQLAdapter

    parts = _dsn_parts()
    app_name = '%s-%s' % (_app_name_base(), schema[-12:])
    adapter = PostgreSQLAdapter()
    timeout_ms = _statements_timeout_ms()
    # 测试 schema 无需落盘持久性（synchronous_commit=off 免每次 autocommit fsync），
    # 且关闭 JIT 编译（简单 SQL 的 JIT 开销远大于收益）。
    options = '-c search_path=%s -c synchronous_commit=off -c jit=off' % schema
    if timeout_ms > 0:
        options += ' -c statement_timeout=%d' % timeout_ms
    ok = adapter.connect(
        host=parts['host'],
        port=parts['port'],
        user=parts['user'],
        password=parts['password'],
        database=parts['database'],
        options=options,
        application_name=app_name,
    )
    if not ok:
        raise RuntimeError('PG 测试适配器连接失败')
    if _db.test_compat_enabled():
        _install_pg_compat(adapter)
    return adapter, app_name


def _install_pg_compat(adapter) -> None:
    """安装测试 schema 兼容对象（清单真源 meta/core/backend_manifests/pg.json）。"""
    for obj in _manifests.compat_objects(_db.BACKEND_PG):
        if obj.get('backend') not in (None, _db.BACKEND_PG):
            continue
        try:
            adapter.execute(obj['statement'])
        except Exception as e:  # noqa: BLE001 - 兼容对象失败不阻断基础用例
            logger.warning('PG 测试兼容对象 %s 创建失败: %s', obj.get('name'), e)


def _create_case_schema():
    """创建一份用例级隔离 schema 并返回 (adapter, schema, app_name)。"""
    global _PG_DS_USED, _ACTIVE_PG_DS
    prefix = _schema_prefix()
    schema = prefix + uuid.uuid4().hex[:12]
    _create_schema(schema)
    try:
        adapter, app_name = _connect_adapter(schema)
    except Exception:
        _safe_drop_schema(schema)
        raise
    _TRACKED.append((adapter, schema, app_name))
    _ACTIVE_PG_DS = adapter
    _PG_DS_USED = True
    return adapter, schema, app_name


# ---------------------------------------------------------------------------
# 测试数据源工厂
# ---------------------------------------------------------------------------
def make_ds(tmp_path, filename: str):
    """返回一个绑定独立 PG schema 的测试数据源。"""
    adapter, _schema, _app_name = _create_case_schema()
    return adapter


# ---------------------------------------------------------------------------
# 会话级种子模板 + 用例克隆（P0-2 / P0-3）
# ---------------------------------------------------------------------------
def _seed_content_hash() -> str:
    """种子模板内容哈希：YAML + 迁移 + 构建器 + PG 基线快照变化即失效。"""
    root = Path(__file__).resolve().parents[2]
    h = hashlib.sha256()
    for sub, pattern in (
            ('meta/schemas', '*.yaml'),
            ('meta/schemas', 'pg_reference_seed.json'),
            ('meta/migrations', '*.py'),
            ('meta/core', 'schema_generator.py'),
            ('meta/core', 'migration_runner.py'),
            ('meta/schemas', 'generated_schema_pg.sql')):
        for p in sorted((root / sub).glob(pattern)):
            h.update(p.name.encode('utf-8'))
            h.update(p.read_bytes())
    return h.hexdigest()[:12]


def _seed_pg_reference_data(schema: str) -> None:
    """[P2 批 78] 向 PG 种子模板导入历史参考数据（菜单/权限/权限集）。

    SQLite 测试库以主库快照为底，包含 <= PG_LEGACY_MAX_VERSION 迁移与启动脚本
    种下的菜单/权限数据；PG 种子只执行新迁移，缺这部分导致菜单可见性等用例
    拿不到基础菜单。快照由 scripts/gen_pg_reference_seed.py 生成并随仓库提交。

    导入策略：按业务键（code / menu_code）比对既有行，仅补缺；新行分配显式 id
    并用 code 重映射权限集-权限关联，避免与已执行迁移写入的行冲突。
    """
    path = Path(__file__).resolve().parents[1] / 'schemas' / 'pg_reference_seed.json'
    if not path.exists():
        return
    tables = json.loads(path.read_text(encoding='utf-8')).get('tables') or {}
    from psycopg2.extras import execute_values

    cur = _admin().cursor()
    try:
        def col_types_of(table):
            cur.execute(
                "SELECT column_name, data_type FROM information_schema.columns "
                "WHERE table_schema=%s AND table_name=%s ORDER BY ordinal_position",
                (schema, table),
            )
            return {name: dtype for name, dtype in cur.fetchall()}

        def snapshot_rows(table):
            meta = tables.get(table) or {}
            cols = meta.get('columns') or []
            return [dict(zip(cols, r)) for r in (meta.get('rows') or [])]

        def existing_map(table, key_col, val_col):
            cur.execute(
                'SELECT %s, %s FROM %s.%s'
                % (_quote_ident(key_col), _quote_ident(val_col), _quote_ident(schema), _quote_ident(table))
            )
            return {row[0]: row[1] for row in cur.fetchall()}

        def max_id(table):
            cur.execute(
                'SELECT COALESCE(MAX(id), 0) FROM %s.%s'
                % (_quote_ident(schema), _quote_ident(table))
            )
            return int(cur.fetchone()[0])

        def insert_rows(table, col_types, pending):
            if not pending:
                return
            cols = list(pending[0].keys())
            tmpl = '(' + ', '.join(
                '%s::jsonb' if col_types.get(c) in ('jsonb', 'json') else '%s'
                for c in cols
            ) + ')'
            sql = 'INSERT INTO %s.%s (%s) VALUES %%s' % (
                _quote_ident(schema), _quote_ident(table),
                ', '.join(_quote_ident(c) for c in cols),
            )
            values = []
            for rec in pending:
                vals = []
                for c in cols:
                    v = rec.get(c)
                    if v is not None and col_types.get(c) == 'boolean':
                        v = bool(v)
                    elif v is not None and col_types.get(c) in ('jsonb', 'json'):
                        if not isinstance(v, str):
                            v = json.dumps(v, ensure_ascii=False)
                    vals.append(v)
                values.append(tuple(vals))
            for i in range(0, len(values), 500):
                execute_values(cur, sql, values[i:i + 500], template=tmpl, page_size=500)

        # 1. permissions：按 code 补充，snapshot id -> code 供后续映射
        perm_types = col_types_of('permissions')
        if not perm_types:
            return
        perm_ids = existing_map('permissions', 'code', 'id')
        snap_perm_codes = {}
        next_id = max_id('permissions') + 1
        pending = []
        for row in snapshot_rows('permissions'):
            code = row.get('code')
            snap_perm_codes[row.get('id')] = code
            if not code or code in perm_ids:
                continue
            rec = {k: v for k, v in row.items() if k in perm_types and k != 'id'}
            rec['id'] = next_id
            next_id += 1
            perm_ids[code] = rec['id']
            pending.append(rec)
        insert_rows('permissions', perm_types, pending)

        # 2. permission_sets：按 code 补充
        set_types = col_types_of('permission_sets')
        set_ids = existing_map('permission_sets', 'code', 'id')
        snap_set_codes = {}
        next_id = max_id('permission_sets') + 1
        pending = []
        for row in snapshot_rows('permission_sets'):
            code = row.get('code')
            snap_set_codes[row.get('id')] = code
            if not code or code in set_ids:
                continue
            rec = {k: v for k, v in row.items() if k in set_types and k != 'id'}
            rec['id'] = next_id
            next_id += 1
            set_ids[code] = rec['id']
            pending.append(rec)
        insert_rows('permission_sets', set_types, pending)

        # 3. menus / menu_permissions：按 menu_code 补充
        menu_types = col_types_of('menus')
        menu_codes = set(existing_map('menus', 'menu_code', 'id'))
        next_id = max_id('menus') + 1
        pending = []
        for row in snapshot_rows('menus'):
            code = row.get('menu_code')
            if not code or code in menu_codes:
                continue
            rec = {k: v for k, v in row.items() if k in menu_types and k != 'id'}
            rec['id'] = next_id
            next_id += 1
            menu_codes.add(code)
            pending.append(rec)
        insert_rows('menus', menu_types, pending)

        mp_types = col_types_of('menu_permissions')
        mp_codes = set(existing_map('menu_permissions', 'menu_code', 'menu_name'))
        pending = []
        for row in snapshot_rows('menu_permissions'):
            code = row.get('menu_code')
            if not code or code in mp_codes:
                continue
            pending.append({k: v for k, v in row.items() if k in mp_types})
            mp_codes.add(code)
        insert_rows('menu_permissions', mp_types, pending)

        # 4. permission_set_permissions：按 (set_code, perm_code) 重映射后补充
        psp_types = col_types_of('permission_set_permissions')
        if psp_types:
            cur.execute(
                'SELECT permission_set_id, permission_id FROM %s.permission_set_permissions'
                % _quote_ident(schema)
            )
            pairs = {(row[0], row[1]) for row in cur.fetchall()}
            next_id = max_id('permission_set_permissions') + 1
            pending = []
            for row in snapshot_rows('permission_set_permissions'):
                set_code = snap_set_codes.get(row.get('permission_set_id'))
                perm_code = snap_perm_codes.get(row.get('permission_id'))
                if not set_code or not perm_code:
                    continue
                set_id = set_ids.get(set_code)
                perm_id = perm_ids.get(perm_code)
                if not set_id or not perm_id or (set_id, perm_id) in pairs:
                    continue
                rec = {k: v for k, v in row.items() if k in psp_types and k != 'id'}
                rec['id'] = next_id
                rec['permission_set_id'] = set_id
                rec['permission_id'] = perm_id
                next_id += 1
                pairs.add((set_id, perm_id))
                pending.append(rec)
            insert_rows('permission_set_permissions', psp_types, pending)

        # 5. case_types：按 code 补充（质量检验等历史案件类型）
        ct_types = col_types_of('case_types')
        ct_codes = set(existing_map('case_types', 'code', 'id'))
        next_id = max_id('case_types') + 1
        pending = []
        for row in snapshot_rows('case_types'):
            code = row.get('code')
            if not code or code in ct_codes:
                continue
            rec = {k: v for k, v in row.items() if k in ct_types and k != 'id'}
            rec['id'] = next_id
            next_id += 1
            ct_codes.add(code)
            pending.append(rec)
        insert_rows('case_types', ct_types, pending)

        # 6. enum_types / enum_values：按枚举类型 id 与 (type, code) 补充
        et_types = col_types_of('enum_types')
        et_ids = set(existing_map('enum_types', 'id', 'name'))
        pending = []
        for row in snapshot_rows('enum_types'):
            type_id = row.get('id')
            if not type_id or type_id in et_ids:
                continue
            pending.append({k: v for k, v in row.items() if k in et_types})
            et_ids.add(type_id)
        insert_rows('enum_types', et_types, pending)

        ev_types = col_types_of('enum_values')
        if ev_types:
            cur.execute(
                'SELECT enum_type_id, code FROM %s.enum_values' % _quote_ident(schema)
            )
            ev_keys = {(row[0], row[1]) for row in cur.fetchall()}
            next_id = max_id('enum_values') + 1
            pending = []
            for row in snapshot_rows('enum_values'):
                key = (row.get('enum_type_id'), row.get('code'))
                if not key[0] or not key[1] or key in ev_keys:
                    continue
                rec = {k: v for k, v in row.items() if k in ev_types and k != 'id'}
                rec['id'] = next_id
                next_id += 1
                ev_keys.add(key)
                pending.append(rec)
            insert_rows('enum_values', ev_types, pending)

        # 7. number_sequences：按 code 补充（质量域迁移依赖 CASE_NO 等历史编号规则）
        ns_types = col_types_of('number_sequences')
        if ns_types:
            ns_codes = set(existing_map('number_sequences', 'code', 'id'))
            next_id = max_id('number_sequences') + 1
            pending = []
            for row in snapshot_rows('number_sequences'):
                code = row.get('code')
                if not code or code in ns_codes:
                    continue
                rec = {k: v for k, v in row.items() if k in ns_types and k != 'id'}
                rec['id'] = next_id
                next_id += 1
                ns_codes.add(code)
                pending.append(rec)
            insert_rows('number_sequences', ns_types, pending)

        # 8. control_parameter_defs：按 code 补充（[P2 批 111] 历史迁移 <= 585 种下的
        # 控制参数定义 PG 不重放，如 v558 招聘域 4 条参数；只补缺不覆盖既有定义）
        cpd_types = col_types_of('control_parameter_defs')
        if cpd_types:
            cpd_ids = existing_map('control_parameter_defs', 'code', 'id')
            next_id = max_id('control_parameter_defs') + 1
            pending = []
            for row in snapshot_rows('control_parameter_defs'):
                code = row.get('code')
                if not code or code in cpd_ids:
                    continue
                rec = {k: v for k, v in row.items() if k in cpd_types and k != 'id'}
                rec['id'] = next_id
                next_id += 1
                cpd_ids[code] = rec['id']
                pending.append(rec)
            insert_rows('control_parameter_defs', cpd_types, pending)

        # 参考数据用显式 id 插入，需把自增序列推进到 MAX(id)+1，否则后续迁移
        # 走默认 id 插入会与已导入行主键冲突（如 v632 写 permission_set_permissions）。
        for table in (
                'permissions', 'permission_sets', 'permission_set_permissions',
                'menus', 'case_types', 'enum_values', 'number_sequences'):
            cur.execute(
                "SELECT setval(pg_get_serial_sequence(%s, 'id'), "
                "COALESCE((SELECT MAX(id) FROM %s.%s), 0) + 1, false)"
                % ('%s', _quote_ident(schema), _quote_ident(table)),
                ('%s.%s' % (schema, table),),
            )
    finally:
        cur.close()


def make_seed(request=None):
    """构建/复用会话级模板 schema（全量 YAML + PG 基线 + 迁移），返回种子句柄。"""
    prefix = _schema_prefix()
    # [P2 批 61] 支持 P2_SEED_HASH_OVERRIDE 固定复用既有模板（多会话并行编辑 yaml/migrations
    # 时内容哈希持续漂移，按需 pin 到已验证模板，避免每轮重建）。
    digest = os.environ.get('P2_SEED_HASH_OVERRIDE') or _seed_content_hash()
    target = '%sseed_%s' % (prefix, digest)
    if _schema_exists(target) and not _template_has_tables(target):
        # 残留的空/损坏模板（构建中断或清理竞态）→ 丢弃重建
        _safe_drop_schema(target)
    if not _schema_exists(target):
        staging = '%sseedbuild_%s' % (prefix, uuid.uuid4().hex[:8])
        _create_schema(staging)
        adapter = None
        try:
            adapter, _app_name = _connect_adapter(staging)
            from meta.core.migration_runner import run_all_migrations
            from meta.core.tenant_context import tenant_scope

            with tenant_scope(1):
                # [P2 批 79] 运行期/迁移拥有 DDL 的 doc_flow 表不在 PG 基线（与 SQLite
                # 由应用启动 ensure 建表对齐），迁移前先补建，否则 v672/v677/v679/v680
                # 等按表已存在执行 ALTER/建视图会失败。
                from meta.core.doc_flow_lookup_store import ensure_doc_flow_lookup_table
                from meta.core.doc_flow_schema import ensure_doc_flow_edge_tables

                ensure_doc_flow_lookup_table(adapter)
                ensure_doc_flow_edge_tables(adapter)
                # PG 种子 = 迁移路径：装载 PG 基线快照（全量 CREATE TABLE → 索引/视图 →
                # ALTER TABLE ADD FOREIGN KEY）后执行 > PG_LEGACY_MAX_VERSION 的待执行迁移。
                # 不走 sync_schema_from_meta 建表：其内联外键按 hierarchy_level 排序，
                # 无法满足 PG 的前向引用校验（基线快照的 FK 已是后置 ALTER）。
                run_all_migrations(adapter)
                _seed_pg_reference_data(staging)
                # 参考数据补齐后重试首轮因缺少历史种子（权限/菜单/案件类型/枚举）
                # 失败而回滚的 PG 迁移（schema_migrations 只记录成功项）。
                run_all_migrations(adapter)
        except Exception:
            if adapter is not None:
                try:
                    adapter.disconnect()
                except Exception:  # noqa: BLE001
                    pass
            _safe_drop_schema(staging)
            raise
        else:
            adapter.disconnect()
        cur = _admin().cursor()
        try:
            cur.execute(
                'ALTER SCHEMA %s RENAME TO %s'
                % (_quote_ident(staging), _quote_ident(target))
            )
        except Exception:
            # 并发 worker 已建成同名模板 → 丢弃本次 staging；否则向上抛
            _safe_drop_schema(staging)
            if not _schema_exists(target):
                raise
        finally:
            cur.close()
    return {'backend': _db.BACKEND_PG, 'schema': target}


def _template_tables(template: str):
    cur = _admin().cursor()
    try:
        cur.execute(
            'SELECT tablename FROM pg_tables WHERE schemaname = %s ORDER BY tablename',
            (template,),
        )
        return [row[0] for row in cur.fetchall()]
    finally:
        cur.close()


def _template_has_tables(template: str) -> bool:
    cur = _admin().cursor()
    try:
        cur.execute(
            'SELECT 1 FROM pg_tables WHERE schemaname = %s LIMIT 1', (template,)
        )
        return cur.fetchone() is not None
    finally:
        cur.close()


_CLONE_SETVAL_BATCH = 100


def _reset_identity_sequences(adapter, schema: str, tables) -> None:
    """克隆后把自增序列推进到 MAX(id)+1，避免后续默认插入撞已复制主键。

    [P2 批 55] 走管理连接直连 + 批量 setval（原实现逐表逐列经 adapter 往返，
    562 张表约 547 列被放大成 1600+ 条翻译后 SQL）。
    """
    cur = _admin().cursor()
    try:
        cur.execute(
            "SELECT table_name, column_name FROM information_schema.columns "
            "WHERE table_schema = %s "
            "AND (is_identity = 'YES' OR column_default LIKE 'nextval(%%') "
            "ORDER BY table_name, ordinal_position",
            (schema,),
        )
        pairs = cur.fetchall()
        for i in range(0, len(pairs), _CLONE_SETVAL_BATCH):
            exprs = []
            for tbl, col in pairs[i:i + _CLONE_SETVAL_BATCH]:
                ref = "'%s'" % ('%s.%s' % (schema, tbl)).replace("'", "''")
                colref = "'%s'" % col.replace("'", "''")
                exprs.append(
                    'setval(pg_get_serial_sequence(%s, %s), '
                    'COALESCE((SELECT MAX(%s) FROM %s.%s), 0) + 1, false)'
                    % (ref, colref, _quote_ident(col), _quote_ident(schema),
                       _quote_ident(tbl))
                )
            cur.execute('SELECT ' + ', '.join(exprs))
    finally:
        cur.close()


def _template_views(template: str):
    cur = _admin().cursor()
    try:
        cur.execute(
            'SELECT viewname, definition FROM pg_views '
            'WHERE schemaname = %s ORDER BY viewname',
            (template,),
        )
        return [(row[0], row[1]) for row in cur.fetchall()]
    finally:
        cur.close()


def _copy_views(adapter, template: str, schema: str) -> None:
    """把模板 schema 的视图复制到用例 schema（剥离模板 schema 限定符）。"""
    views = _template_views(template)
    if not views:
        return
    qualified = (_quote_ident(template) + '.', template + '.')
    pending = []
    for name, definition in views:
        body = definition or ''
        for prefix in qualified:
            body = body.replace(prefix, '')
        pending.append((name, body))
    # 视图间可能有依赖：按轮次重试直到全部创建或无法推进。
    # [P2 批 55] 走管理连接直连；视图体里剥离了模板限定符，需临时把
    # search_path 指向用例 schema 才能解析未限定对象。
    cur = _admin().cursor()
    try:
        cur.execute('SHOW search_path')
        saved_path = cur.fetchone()[0]
        cur.execute('SET search_path TO %s' % _quote_ident(schema))
        try:
            last_error = None
            while pending:
                failed = []
                progressed = False
                for name, body in pending:
                    try:
                        cur.execute(
                            'CREATE OR REPLACE VIEW %s.%s AS %s'
                            % (_quote_ident(schema), _quote_ident(name), body)
                        )
                        progressed = True
                    except Exception as e:  # noqa: BLE001 - 依赖未就绪时下一轮重试
                        failed.append((name, body))
                        last_error = e
                if not progressed:
                    raise RuntimeError(
                        'PG 种子克隆创建视图失败（%d 个未创建，首个错误: %s）'
                        % (len(failed), last_error)
                    )
                pending = failed
        finally:
            cur.execute('SET search_path TO %s' % saved_path)
    finally:
        cur.close()


@contextmanager
def _clone_admin_cursor():
    """[批 109] 克隆窗口内临时放开管理连接的 statement_timeout，退出恢复原值。

    克隆模板是批量基础设施操作（探针实测 605 表逐表克隆约 55s，单表
    CREATE TABLE ... LIKE 最长 1.5s）；默认 PG_TEST_STATEMENT_TIMEOUT_MS=15000
    在并发负载下会误杀单条 DDL（批 109 PG 复跑 2 error：clone_seed →
    QueryCanceled: canceling statement due to statement timeout）。
    序列回填 / 视图复制复用同一管理连接，自带 cursor 也在此窗口内。
    """
    global _ADMIN
    conn = _admin()
    cur = conn.cursor()
    saved = None
    try:
        cur.execute('SHOW statement_timeout')
        row = cur.fetchone()
        saved = row[0] if row else None
        cur.execute('SET statement_timeout = 0')
        yield cur
    finally:
        if saved is not None:
            try:
                cur.execute('SET statement_timeout = %s', (saved,))
            except Exception as e:  # noqa: BLE001 - 恢复失败则丢弃该连接，下次重建
                logger.warning('恢复管理连接 statement_timeout 失败: %s', e)
                try:
                    conn.close()
                finally:
                    _ADMIN = None
        try:
            cur.close()
        except Exception:  # noqa: BLE001 - 连接已关闭时 cursor 不可用
            pass


def _clone_template_into(adapter, template, schema, ensure_runtime=True):
    """把模板 schema 的表/序列/视图克隆到已创建的用例 schema。

    [P2 批 55] 克隆全程走管理连接直连：adapter.execute 每条 SQL 都要过
    SQLite→PG 方言翻译 + 租户改写，1124 条克隆语句实测被放大到 70-190s；
    直连后回到原生耗时（约 15s）。仍保持逐句自动提交（不用单个大事务）：
    562 张表 + 索引一次事务会超出 max_locks_per_transaction。
    [批 109] 克隆窗口内放开 statement_timeout（见 _clone_admin_cursor）。
    """
    tables = _template_tables(template)
    qtpl = _quote_ident(template)
    qsch = _quote_ident(schema)
    with _clone_admin_cursor() as cur:
        batch_size = 50
        for start in range(0, len(tables), batch_size):
            batch = tables[start:start + batch_size]
            cur.execute('BEGIN')
            try:
                for tbl in batch:
                    q = _quote_ident(tbl)
                    cur.execute(
                        'CREATE TABLE %s.%s (LIKE %s.%s INCLUDING ALL)'
                        % (qsch, q, qtpl, q)
                    )
                    cur.execute(
                        'INSERT INTO %s.%s SELECT * FROM %s.%s'
                        % (qsch, q, qtpl, q)
                    )
            except Exception:
                cur.execute('ROLLBACK')
                raise
            cur.execute('COMMIT')
        _reset_identity_sequences(adapter, schema, tables)
        _copy_views(adapter, template, schema)
    if ensure_runtime:
        _ensure_pg_runtime_tables(adapter)


def _ensure_pg_runtime_tables(adapter) -> None:
    """[P2 批 51] 补齐 SQLite 启动脚本创建、但 PG 基线/迁移未覆盖的平台运行表。

    `init_menu_permissions.py` 只在 SQLite 启动分支执行，它创建的
    `permission_set_menu_permissions` 在 PG 模板中缺失，会导致
    `/api/v2/roles/<id>/unified-permissions` 等接口 500。克隆后幂等补建。
    """
    try:
        adapter.execute(
            'CREATE TABLE IF NOT EXISTS permission_set_menu_permissions ('
            'id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY, '
            'permission_set_id INTEGER NOT NULL, '
            'menu_code VARCHAR(200) NOT NULL, '
            'created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, '
            'UNIQUE (permission_set_id, menu_code))'
        )
        adapter.execute(
            'CREATE INDEX IF NOT EXISTS idx_rmp_role '
            'ON permission_set_menu_permissions (permission_set_id)'
        )
        adapter.execute(
            'CREATE INDEX IF NOT EXISTS idx_rmp_menu '
            'ON permission_set_menu_permissions (menu_code)'
        )
        adapter.execute(
            'CREATE TABLE IF NOT EXISTS user_permission_sets ('
            'id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY, '
            'tenant_id INTEGER NOT NULL DEFAULT 1, '
            'user_id INTEGER NOT NULL, '
            'permission_set_id INTEGER NOT NULL, '
            'created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, '
            'UNIQUE (user_id, permission_set_id))'
        )
        adapter.execute(
            'CREATE TABLE IF NOT EXISTS org_permission_sets ('
            'id INTEGER GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY, '
            'tenant_id INTEGER NOT NULL DEFAULT 1, '
            'org_id INTEGER NOT NULL, '
            'permission_set_id INTEGER NOT NULL, '
            'created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, '
            'created_by INTEGER, '
            'UNIQUE (org_id, permission_set_id))'
        )
        # 已存在模板表补列（新种子/旧模板克隆均兼容）
        adapter.execute(
            'ALTER TABLE IF EXISTS user_permission_sets '
            'ADD COLUMN IF NOT EXISTS tenant_id INTEGER NOT NULL DEFAULT 1'
        )
        adapter.execute(
            'ALTER TABLE IF EXISTS org_permission_sets '
            'ADD COLUMN IF NOT EXISTS tenant_id INTEGER NOT NULL DEFAULT 1'
        )
        adapter.execute(
            'CREATE TABLE IF NOT EXISTS feature_flag_overrides ('
            'id BIGSERIAL PRIMARY KEY, '
            'flag_name VARCHAR(128) NOT NULL, '
            "state VARCHAR(8) NOT NULL DEFAULT 'off', "
            "updated_by VARCHAR(64) NOT NULL DEFAULT 'system', "
            "reason VARCHAR(256) NOT NULL DEFAULT '', "
            'updated_at TIMESTAMPTZ)'
        )
        adapter.execute(
            'CREATE UNIQUE INDEX IF NOT EXISTS uq_feature_flag_overrides_flag_name '
            'ON feature_flag_overrides(flag_name)'
        )
        adapter.execute(
            'ALTER TABLE change_events ADD COLUMN IF NOT EXISTS idempotency_key TEXT'
        )
        # [P2 批 62] 固定种子模板早于若干 SQLite 迁移，补齐 audit_logs 运行列
        for _col, _typ in (
                ('retention_until', 'TEXT'),
                ('created_at_epoch', 'INTEGER'),
                ('action_kind', 'TEXT'),
                ('outcome', 'TEXT'),
                ('parent_action_id', 'INTEGER')):
            adapter.execute(
                'ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS %s %s'
                % (_col, _typ)
            )
        # [P2 批 109] v318 审计链列（PG 迁移未覆盖，种子模板为 32 列旧基线）：
        # 缺列时 audit_hash.supports_chain 判定降级为不串链，且 audit_service
        # 主路径写 cascade_root_id 直接 UndefinedColumn。补列类型取 TEXT 口径：
        # audit_service 统一 str() 写入（SQLite 动态类型在整型列上侥幸兼容，
        # PG 强类型必须显式对齐），prev_hash/row_hash 为 64 位 hex 串。
        for _col, _typ in (
                ('cascade_root_id', 'TEXT'),
                ('cascade_root_action', 'TEXT'),
                ('prev_hash', 'CHAR(64)'),
                ('row_hash', 'CHAR(64)')):
            adapter.execute(
                'ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS %s %s'
                % (_col, _typ)
            )
        # [P2 批 109] 审计字符串列放宽：object_id/user_id 等由 audit_service 统一
        # str() 写入，测试夹具（如 change-control 的 'ENABLE_CHANGE_CONTROL_PLANE'）
        # 是非数字字符串，PG integer 列必炸；SQLite 靠动态类型兼容。仅当列仍为整型
        # 时改写（幂等，二轮克隆零代价）；v_audit_all 为 SELECT * 视图会阻塞
        # ALTER COLUMN TYPE，先删（下方既有语句会统一重建）。
        _cur = adapter.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = 'audit_logs' "
            "AND data_type IN ('smallint', 'integer', 'bigint')")
        _int_cols = {row[0] for row in (_cur.fetchall() if _cur is not None else [])}
        _widened = _int_cols & {'object_id', 'parent_object_id', 'user_id',
                                'cascade_root_id'}
        if _widened:
            adapter.execute('DROP VIEW IF EXISTS v_audit_all')
            for _col in sorted(_widened):
                adapter.execute(
                    'ALTER TABLE audit_logs ALTER COLUMN %s TYPE TEXT' % _col)
        adapter.execute(
            'CREATE OR REPLACE VIEW v_audit_all AS SELECT * FROM audit_logs'
        )
        adapter.execute(
            'ALTER TABLE permission_rules ADD COLUMN IF NOT EXISTS id BIGSERIAL'
        )
        adapter.execute(
            'CREATE TABLE IF NOT EXISTS role_permissions ('
            'id BIGSERIAL PRIMARY KEY, '
            'role_id INTEGER NOT NULL, '
            'permission_id INTEGER NOT NULL, '
            'created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)'
        )
        # [P2 批 62] v300 仅实现 sqlite3 直连路径，PG 迁移跳过该表；补齐以对齐 SQLite
        adapter.execute(
            'CREATE TABLE IF NOT EXISTS permission_set_intents ('
            'id BIGSERIAL PRIMARY KEY, '
            'permission_set_id INTEGER NOT NULL, '
            'bo_id VARCHAR(100) NOT NULL, '
            'action_name VARCHAR(100) NOT NULL, '
            'parameters_hash VARCHAR(64), '
            'granted INTEGER NOT NULL DEFAULT 1, '
            "source VARCHAR(50) DEFAULT 'manual', "
            'created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, '
            'updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, '
            'UNIQUE (permission_set_id, bo_id, action_name, parameters_hash))'
        )
        adapter.execute(
            'CREATE INDEX IF NOT EXISTS idx_permission_set_intents_permission_set '
            'ON permission_set_intents (permission_set_id)'
        )
        adapter.execute(
            'CREATE INDEX IF NOT EXISTS idx_permission_set_intents_bo_action '
            'ON permission_set_intents (bo_id, action_name)'
        )
    except Exception as e:  # noqa: BLE001 - 补建失败不阻断克隆
        logger.warning('PG 运行表补建失败: %s', e)
    try:
        # [P2 批 62] SQLite 对 VARCHAR(200) 不截断，holds.reason 存 JSON 载荷会超长；
        # PG 侧同步放宽为 TEXT 以对齐 SQLite 实际行为。
        adapter.execute(
            'ALTER TABLE IF EXISTS holds ALTER COLUMN reason TYPE TEXT')
    except Exception as e:  # noqa: BLE001 - 可选列放宽失败不阻断克隆
        logger.warning('PG holds.reason 放宽失败: %s', e)


def _seed_pg_app_parity(adapter) -> None:
    """[P2 批 61] 会话级 app schema 对齐 SQLite base_test.db 的初始业务数据。

    SQLite 下 test.py 以主库快照生成 base_test.db（含 admin 用户 / 产品种子），
    应用启动脚本也会补建认证表并写入 admin；PG 侧跳过 SQLite 启动脚本，
    因此在会话级 schema 克隆后补建等价的最小种子（幂等、失败不阻断）。
    """
    admin_hash = (
        'PBKDF2$100000$0eefa325e7ab752669ffad435746d50f$'
        '2a507a596983f2dac9073258b00b6e0f67f8a4ec6e8645caaa2e598681342093'
    )
    statements = [
        "INSERT INTO users (id, username, email, password_hash, display_name, "
        "status, sso_provider, tenant_id) "
        "SELECT 1, 'admin', 'admin@system.local', '%s', 'Admin', "
        "'active', 'local', 1 "
        "WHERE NOT EXISTS (SELECT 1 FROM users WHERE id = 1)" % admin_hash,
        "INSERT INTO permissions (code, name, resource_type, action, scope) "
        "SELECT '*', '全部权限', '*', '*', 'all' "
        "WHERE NOT EXISTS (SELECT 1 FROM permissions WHERE code = '*')",
        "INSERT INTO permission_sets (code, name, is_active, is_system) "
        "SELECT 'admin', '系统管理员', true, true "
        "WHERE NOT EXISTS (SELECT 1 FROM permission_sets WHERE code = 'admin')",
        "INSERT INTO permission_set_permissions (permission_set_id, permission_id, granted) "
        "SELECT ps.id, p.id, true FROM permission_sets ps, permissions p "
        "WHERE ps.code = 'admin' AND p.code = '*' "
        "AND NOT EXISTS (SELECT 1 FROM permission_set_permissions rp "
        "WHERE rp.permission_set_id = ps.id AND rp.permission_id = p.id)",
        "INSERT INTO user_permission_sets (user_id, permission_set_id) "
        "SELECT 1, ps.id FROM permission_sets ps WHERE ps.code = 'admin' "
        "AND NOT EXISTS (SELECT 1 FROM user_permission_sets ups "
        "WHERE ups.user_id = 1 AND ups.permission_set_id = ps.id)",
        "INSERT INTO orgs (id, name, code, org_type, org_scope, status, tenant_id) "
        "SELECT 1, '系统管理员', 'system_admin', 'team', 'internal', 'active', 1 "
        "WHERE NOT EXISTS (SELECT 1 FROM orgs WHERE id = 1)",
        "INSERT INTO org_members (user_id, org_id, is_manager, tenant_id, source, access_mode) "
        "SELECT 1, 1, true, 1, 'manual', 'write' "
        "WHERE NOT EXISTS (SELECT 1 FROM org_members WHERE user_id = 1 AND org_id = 1)",
        "INSERT INTO org_permission_sets (org_id, permission_set_id) "
        "SELECT 1, ps.id FROM permission_sets ps WHERE ps.code = 'admin' "
        "AND NOT EXISTS (SELECT 1 FROM org_permission_sets ops "
        "WHERE ops.org_id = 1 AND ops.permission_set_id = ps.id)",
        "INSERT INTO products (id, name, code, visibility, is_active, tenant_id) "
        "SELECT 1, '测试产品', 'PRD001', 'private', TRUE, 1 "
        "WHERE NOT EXISTS (SELECT 1 FROM products WHERE id = 1)",
        "INSERT INTO products (id, name, code, visibility, is_active, tenant_id) "
        "SELECT 2, '测试产品2', 'PRD002', 'private', TRUE, 1 "
        "WHERE NOT EXISTS (SELECT 1 FROM products WHERE id = 2)",
        "SELECT setval(pg_get_serial_sequence('users', 'id'), "
        "GREATEST(COALESCE((SELECT MAX(id) FROM users), 1), 1), true)",
        "SELECT setval(pg_get_serial_sequence('products', 'id'), "
        "GREATEST(COALESCE((SELECT MAX(id) FROM products), 1), 1), true)",
        "SELECT setval(pg_get_serial_sequence('orgs', 'id'), "
        "GREATEST(COALESCE((SELECT MAX(id) FROM orgs), 1), 1), true)",
    ]
    for sql in statements:
        try:
            adapter.execute(sql)
        except Exception as e:  # noqa: BLE001 - 对齐种子失败不阻断会话绑定
            logger.warning('PG app 对齐种子失败: %s | %s', str(e)[:160], sql[:80])


def clone_seed(source, tmp_path):
    """按 D-1 方案 B：从模板 schema 克隆一份用例独立 schema 并返回 TestDatabase。"""
    template = source['schema'] if isinstance(source, dict) else str(source)
    if not _schema_exists(template):
        raise RuntimeError('PG 种子模板 schema 不存在: %s' % template)
    adapter, schema, _app_name = _create_case_schema()
    try:
        _clone_template_into(adapter, template, schema)
    except Exception:
        try:
            adapter.disconnect()
        except Exception:  # noqa: BLE001
            pass
        try:
            _TRACKED.remove((adapter, schema, _app_name))
        except ValueError:
            pass
        _safe_drop_schema(schema)
        raise
    from meta.tests.test_db_support import TestDatabase
    return TestDatabase.from_ds(adapter)


def bind_session_seed(source, tmp_path):
    """[P2 批 51] 会话级种子克隆：绑定一份跨用例存活的 PG 数据源。

    与 clone_seed 的差别：schema 不留在 `_TRACKED` 中，用例级 `cleanup_all()`
    不会 disconnect/drop 它；`cleanup_all()` 结束后把 `_ACTIVE_PG_DS` 恢复为
    本数据源。由 session teardown 调 `release_session_seed()` 回收。
    """
    global _SESSION_DS, _SESSION_SCHEMA, _SESSION_APP_NAME, _ACTIVE_PG_DS, _PG_DS_USED
    template = source['schema'] if isinstance(source, dict) else str(source)
    if not _schema_exists(template):
        raise RuntimeError('PG 种子模板 schema 不存在: %s' % template)
    adapter, schema, app_name = _create_case_schema()
    try:
        _TRACKED.remove((adapter, schema, app_name))
    except ValueError:
        pass
    try:
        _clone_template_into(adapter, template, schema)
        _seed_pg_app_parity(adapter)
    except Exception:
        try:
            adapter.disconnect()
        except Exception:  # noqa: BLE001
            pass
        _safe_drop_schema(schema)
        raise
    _SESSION_DS, _SESSION_SCHEMA, _SESSION_APP_NAME = adapter, schema, app_name
    _ACTIVE_PG_DS = adapter
    _PG_DS_USED = True
    from meta.tests.test_db_support import TestDatabase
    return TestDatabase.from_ds(adapter)


def release_session_seed() -> None:
    """[P2 批 51] session teardown 回收会话级种子 schema。"""
    global _SESSION_DS, _SESSION_SCHEMA, _SESSION_APP_NAME, _ACTIVE_PG_DS, _PG_DS_USED
    adapter, schema, app_name = _SESSION_DS, _SESSION_SCHEMA, _SESSION_APP_NAME
    _SESSION_DS = _SESSION_SCHEMA = _SESSION_APP_NAME = None
    if _ACTIVE_PG_DS is adapter:
        _ACTIVE_PG_DS = None
        _PG_DS_USED = False
    if adapter is None:
        return
    try:
        adapter.disconnect()
    except Exception:  # noqa: BLE001
        pass
    try:
        from meta.core.tenant_sql_guard import reset_tenant_column_cache
        reset_tenant_column_cache()
    except Exception:  # noqa: BLE001
        pass
    try:
        cur = _admin().cursor()
        try:
            _wait_backends_gone(cur, app_name)
            _drop_schema(schema)
        finally:
            cur.close()
    except Exception:  # noqa: BLE001 - 退出清理失败留给 TTL 孤儿清扫
        pass


# ---------------------------------------------------------------------------
# 清理
# ---------------------------------------------------------------------------
def _wait_backends_gone(cur, app_name: str, timeout: float = 2.0) -> list:
    """轮询等待指定 application_name 的连接全部退出；返回残留 pid 列表。"""
    deadline = time.time() + timeout
    while True:
        cur.execute(
            'SELECT pid FROM pg_stat_activity WHERE application_name = %s '
            'AND pid <> pg_backend_pid()',
            (app_name,),
        )
        pids = [row[0] for row in cur.fetchall()]
        if not pids or time.time() >= deadline:
            return pids
        time.sleep(0.05)


def cleanup_all() -> None:
    """用例结束清理：断连 → 断言连接回收 → 删除隔离 schema。"""
    global _TRACKED, _ACTIVE_PG_DS, _PG_DS_USED
    items, _TRACKED = _TRACKED, []
    # 会话级种子数据源跨用例存活：用例级清理后恢复为当前活动数据源
    _ACTIVE_PG_DS = _SESSION_DS
    _PG_DS_USED = _SESSION_DS is not None
    if not items:
        return
    errors = []
    for adapter, _schema, _app_name in items:
        try:
            adapter.disconnect()
        except Exception as e:  # noqa: BLE001 - 记录后继续清理其余 schema
            errors.append('disconnect failed: %s' % e)
    # 列探针缓存按表名缓存，跨 schema 用例之间清空，避免命中上一用例残留
    try:
        import meta.core.sql_adapters as sa

        with sa._table_columns_lock:
            sa._table_columns_cache.clear()
    except Exception:  # noqa: BLE001
        pass
    try:
        from meta.core.tenant_sql_guard import reset_tenant_column_cache

        reset_tenant_column_cache()
    except Exception:  # noqa: BLE001
        pass
    try:
        cur = _admin().cursor()
        try:
            for _adapter, schema, app_name in items:
                leaked = _wait_backends_gone(cur, app_name)
                if leaked:
                    errors.append(
                        '连接未回收 (application_name=%s, pids=%s)' % (app_name, leaked)
                    )
                    try:
                        cur.execute(
                            'SELECT pg_terminate_backend(pid) FROM pg_stat_activity '
                            'WHERE application_name = %s AND pid <> pg_backend_pid()',
                            (app_name,),
                        )
                    except Exception:  # noqa: BLE001 - 终止失败由断言暴露
                        pass
                try:
                    _drop_schema(schema)
                except Exception as e:  # noqa: BLE001
                    errors.append('DROP SCHEMA %s failed: %s' % (schema, e))
        finally:
            cur.close()
    except Exception as e:  # noqa: BLE001 - 清理连接失败转为断言错误
        errors.append('cleanup admin failed: %s' % e)
    if errors:
        raise AssertionError('PG 测试清理失败: ' + '; '.join(errors))


def cleanup_case_state() -> None:
    """重置当前用例标记（通用守卫 reset 调用）。"""
    global _PG_DS_USED
    _PG_DS_USED = _SESSION_DS is not None


def case_ds_used() -> bool:
    """当前用例是否创建过 PG 数据源（仅诊断/兼容用）。"""
    return _PG_DS_USED


# ---------------------------------------------------------------------------
# 平台数据源同源钩子（PG 单库语义）
# ---------------------------------------------------------------------------
def app_data_source(db_path=None):
    """create_app() 在 PG 测试命名空间下的数据源：复用当前用例已绑定的 PG 适配器。

    未被用例/夹具绑定时显式报错（禁止回落 SQLite 造成假绿；session app 的 worker 级
    只读数据源属 M2 工作，见计划 D-2）。
    """
    if _ACTIVE_PG_DS is None:
        raise RuntimeError(
            'PG 测试命名空间下 create_app() 需要先绑定用例数据源：'
            '在用例/夹具中使用 make_ds() 或 db fixture（计划 D-2）'
        )
    return _ACTIVE_PG_DS


def app_scope_key() -> str:
    """app 缓存数据作用域键：绑定当前用例 PG 数据源（未绑定时 none）。"""
    return str(id(_ACTIVE_PG_DS)) if _ACTIVE_PG_DS is not None else 'none'


def platform_sqlite_redirect_enabled() -> bool:
    """provider 能力声明：平台 sqlite 直连重定向到活动 PG 数据源。"""
    return True


def active_data_source():
    """返回当前活动 PG 数据源（用例级优先，其次 session 级）。"""
    return _ACTIVE_PG_DS or _SESSION_DS


def wrap_platform_data_source(orig_fn, is_active):
    """用例窗口内 ``get_platform_data_source`` 返回当前用例 PG 数据源。"""

    def _pg_platform_data_source():
        # [P2 批 62] 不依赖用例窗口 active 标记：类/模块级夹具在函数级 autouse 守卫激活前
        # 就会取平台数据源，此时也应重定向到活动 PG 数据源，避免误建 SQLiteAdapter。
        if _ACTIVE_PG_DS is not None:
            return _ACTIVE_PG_DS
        return orig_fn()

    return _pg_platform_data_source


# ---------------------------------------------------------------------------
# 测试入口启动准备钩子（P0-9）
# ---------------------------------------------------------------------------
def prepare_test_backend(profile, args) -> int:
    """校验 DSN/驱动/版本并注入 PG profile 环境；成功返回 0，失败返回 2。"""
    try:
        info = _db.validate_test_dsn()
    except _db.BackendConfigError as e:
        print('[DB] %s' % e)
        return 2

    import importlib.util
    if importlib.util.find_spec('psycopg2') is None:
        print('[DB] --db=pg 需要安装 psycopg2 (当前解释器未找到，请先 pip install -r requirements.txt)')
        return 2
    try:
        import psycopg2

        kwargs = {
            'host': info['host'],
            'port': info['port'],
            'user': info['user'],
            'dbname': info['database'],
            'connect_timeout': 5,
        }
        if info['password']:
            kwargs['password'] = info['password']
        conn = psycopg2.connect(**kwargs)
        try:
            cur = conn.cursor()
            cur.execute('SHOW server_version_num')
            version_num = int(cur.fetchone()[0])
            cur.close()
        finally:
            conn.close()
    except Exception as e:  # noqa: BLE001 - 连接失败需 fail-closed 报错
        print('[DB] --db=pg 无法连接 PG 测试库 %s:%s/%s: %s'
              % (info['host'], info['port'], info['database'], e))
        return 2

    min_version = profile.min_version or 0
    if version_num < min_version * 10000:
        print('[DB] PG 测试库版本 %s 低于最低要求 %s+ (security_invoker / 成熟 RLS)'
              % (version_num // 10000, min_version))
        return 2

    # PG profile 默认开关：强制覆盖（真源 meta/core/db_backends.py::BACKEND_PROFILES['pg']）
    for key, value in profile.env_defaults.items():
        os.environ[key] = value
    os.environ[_db.ENV_TEST_BACKEND] = profile.name
    os.environ[_db.ENV_TEST_PG_DSN] = info['dsn']
    for alias in _db.ENV_TEST_PG_DSN_ALIASES:
        os.environ[alias] = info['dsn']
    args.non_test_acknowledged = bool(info.get('non_test_acknowledged'))
    if args.non_test_acknowledged:
        print('!' * 68)
        print('[DB][WARN] %s=1: 正在非 %s 库 %r 上运行 PG 测试！'
              % (_db.ENV_TEST_PG_DSN_ALLOW_NON_TEST, profile.test_dsn_suffix,
                 info['database']))
        print('[DB][WARN] 该库数据可能被测试破坏；结果 JSON 将标记 non_test_acknowledged=true')
        print('!' * 68)
    print('[DB] 测试数据库后端 = postgresql (%s:%s/%s, server %s, profile 默认值已强制生效)'
          % (info['host'], info['port'], info['database'], version_num))
    return 0


@atexit.register
def _close_admin() -> None:
    global _ADMIN, _ADMIN_KEY
    if _ADMIN is not None:
        try:
            _ADMIN.close()
        except Exception:  # noqa: BLE001
            pass
        _ADMIN = None
        _ADMIN_KEY = None
