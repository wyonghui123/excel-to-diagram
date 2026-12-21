# -*- coding: utf-8 -*-
"""[B15] 升级安全门禁：fresh（全新初始化）vs upgrade（基线快照 + 迁移）等价校验

用法:
  python -m meta.tools.migration_equivalence --check
  python -m meta.tools.migration_equivalence --write-baseline
  python -m meta.tools.migration_equivalence --check --db-fresh A.db --db-upgrade B.db

对比维度:
  - schema: 表/列/索引/外键/CHECK/视图/触发器
  - seed:   权限码/菜单/权限集/状态枚举等种子表行
  - config: 关键平台配置表行
  - migrations: schema_migrations 已执行迁移集合

基线与豁免:
  meta/core/_migration_baseline/baseline.sql.gz  冻结的上一发布基线快照（仅 schema + 种子/配置行）
  meta/core/_migration_baseline/allowlist.json   已知可接受差异登记（必须 owner + 到期日，只减不增）
"""
from __future__ import annotations

import argparse
import contextlib
import fnmatch
import gzip
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from datetime import date, datetime
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BASELINE_DIR = PROJECT_ROOT / 'meta' / 'core' / '_migration_baseline'
BASELINE_SQL_GZ = BASELINE_DIR / 'baseline.sql.gz'
BASELINE_MANIFEST = BASELINE_DIR / 'manifest.json'
ALLOWLIST_FILE = BASELINE_DIR / 'allowlist.json'
CACHE_VERSION = 1

SEED_TABLES: Tuple[str, ...] = (
    'permissions',
    'menus',
    'menu_permissions',
    'permission_sets',
    'permission_set_permissions',
    'permission_set_dimension_scopes',
    'enum_types',
    'enum_values',
)
CONFIG_TABLES: Tuple[str, ...] = (
    'control_parameter_defs',
    'control_parameter_values',
)
CONTROL_TABLES: Tuple[str, ...] = ('schema_migrations',)
DUMP_DATA_TABLES: Tuple[str, ...] = SEED_TABLES + CONFIG_TABLES + CONTROL_TABLES
#: 构建期自动写入的时间戳列：fresh/upgrade 各自生成于不同时刻，不作为行等价判据
VOLATILE_ROW_COLUMNS: Tuple[str, ...] = ('created_at', 'updated_at')
#: CHECK 表达式中的 IN 值列表（值域相同仅顺序不同时视为等价）
_IN_CLAUSE_RE = re.compile(r'\bin\s*\(([^()]*)\)')


# ------------------------------------------------------------------ git / tracked

def _git_ls_files(pathspec: str) -> Optional[List[str]]:
    try:
        out = subprocess.check_output(
            ['git', '-C', str(PROJECT_ROOT), 'ls-files', '-z', pathspec],
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        return None
    return sorted(p for p in out.decode('utf-8').split('\0') if p)


def tracked_schema_files() -> List[Path]:
    rel_names = _git_ls_files('meta/schemas')
    if rel_names is None:
        return sorted((PROJECT_ROOT / 'meta' / 'schemas').glob('*.yaml'))
    return [PROJECT_ROOT / p for p in rel_names if p.endswith('.yaml')]


def tracked_migration_files() -> List[Path]:
    """tracked 迁移目录下的全部文件（含 data/ 等子目录资源）。"""
    rel_names = _git_ls_files('meta/migrations')
    if rel_names is None:
        base = PROJECT_ROOT / 'meta' / 'migrations'
        return sorted(p for p in base.rglob('*') if p.is_file())
    result: List[Path] = []
    for rel in rel_names:
        p = PROJECT_ROOT / rel
        if p.is_file():
            result.append(p)
    return sorted(result)


#: 迁移脚本按 `Path(__file__).parents[2]` 定位仓库根并读取的只读资源目录
_MIGRATION_RESOURCE_DIRS: Tuple[str, ...] = ('meta/schemas', 'meta/config', 'meta/seeds')


def prepare_tracked_migrations_dir(tmp_root: Path) -> Path:
    """在 ``tmp_root/meta/...`` 下构造 tracked-only 的仓库镜像布局。

    迁移脚本普遍用 ``Path(__file__).parents[2] / 'meta' / ...`` 定位资源，
    因此必须保持 ``<tmp_root>/meta/migrations/<file>.py`` 的层级，并同步
    ``meta/schemas``、``meta/config``；这样既能排除并行会话未跟踪 WIP 迁移，
    又不会让历史迁移因相对路径失效而静默失败。
    """
    tmp_root = Path(tmp_root)
    mig_dir = tmp_root / 'meta' / 'migrations'
    mig_dir.mkdir(parents=True, exist_ok=True)
    rels = list(_git_ls_files('meta/migrations') or [])
    for sub in _MIGRATION_RESOURCE_DIRS:
        rels.extend(_git_ls_files(sub) or [])
    for rel in rels:
        src = PROJECT_ROOT / rel
        if not src.is_file():
            continue
        dst = tmp_root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(str(src), str(dst))
    return mig_dir


def _meta_objects(tracked_only: bool = True):
    from meta.tools.sync_schema import get_all_meta_objects
    if tracked_only:
        try:
            objs = get_all_meta_objects(tracked_only=True)
            if objs:
                return objs
        except Exception:
            pass
    return get_all_meta_objects()


# ------------------------------------------------------------------ build DBs

def _evict_cached_datasource(db_path: Path) -> None:
    """从 datasource 缓存剔除临时库实例，避免临时目录删除时句柄仍被持有。"""
    try:
        from meta.core import datasource as _dsmod
        for key in list(getattr(_dsmod, '_data_source_cache', {})):
            if key and str(key[-1]) == str(db_path):
                with _dsmod._data_source_cache_lock:
                    _dsmod._data_source_cache.pop(key, None)
    except Exception:
        pass


def build_fresh_database(db_path: Path, migrations_dir: Path,
                         tracked_only: bool = True) -> Path:
    """全新初始化：YAML 建表 → 全量迁移 → 建视图（与 conftest 新装路径一致）。"""
    from meta.core.datasource import get_data_source
    from meta.core.migration_runner import run_all_migrations
    from meta.core.schema_generator import sync_schema_from_meta

    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()
    objects = _meta_objects(tracked_only=tracked_only)
    ds = get_data_source('sqlite', database=str(db_path))
    try:
        sync_schema_from_meta(ds, objects, include_views=False)
        run_all_migrations(ds, migrations_dir=str(migrations_dir))
        sync_schema_from_meta(ds, objects)
    finally:
        _disconnect_ds(ds)
        _evict_cached_datasource(db_path)
        try:
            from meta.core.datasource import _clear_data_source_cache_for_testing
            _clear_data_source_cache_for_testing()
        except Exception:
            pass
    return db_path


def _fresh_cache_key(tracked_only: bool = True) -> str:
    h = hashlib.sha256()
    h.update(('equiv-cache-v%d:%s' % (CACHE_VERSION, tracked_only)).encode())
    for p in tracked_schema_files():
        h.update(str(p).encode())
        h.update(p.read_bytes())
    for p in tracked_migration_files():
        h.update(p.name.encode())
        h.update(p.read_bytes())
    return h.hexdigest()[:24]


def _cache_dir() -> Path:
    env = os.environ.get('MIGRATION_EQUIVALENCE_CACHE_DIR')
    base = Path(env) if env else PROJECT_ROOT / 'test_temp' / 'migration_equivalence_cache'
    base.mkdir(parents=True, exist_ok=True)
    return base


def _prepare_fresh_db(fresh_path: Path, migrations_dir: Path,
                      use_cache: bool, tracked_only: bool = True) -> Path:
    if use_cache:
        cache_file = _cache_dir() / ('fresh_%s.db' % _fresh_cache_key(tracked_only))
        if cache_file.exists():
            shutil.copy2(str(cache_file), str(fresh_path))
            return fresh_path
        tmp_build = cache_file.with_suffix('.building.db')
        build_fresh_database(tmp_build, migrations_dir, tracked_only=tracked_only)
        os.replace(str(tmp_build), str(cache_file))
        shutil.copy2(str(cache_file), str(fresh_path))
        return fresh_path
    return build_fresh_database(fresh_path, migrations_dir, tracked_only=tracked_only)


# ------------------------------------------------------------------ snapshot dump/load

def _quote_value(v) -> str:
    if v is None:
        return 'NULL'
    if isinstance(v, bool):
        return '1' if v else '0'
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        return repr(v)
    if isinstance(v, bytes):
        return "X'%s'" % v.hex()
    s = str(v)
    return "'" + s.replace("'", "''") + "'"


def _sort_key_for_row(row: Sequence) -> Tuple:
    def key(v):
        if v is None:
            return (0, '')
        if isinstance(v, (int, float)):
            return (1, v)
        if isinstance(v, bytes):
            return (2, v)
        return (3, str(v))
    return tuple(key(v) for v in row)


def _dump_sql(conn: sqlite3.Connection) -> str:
    cur = conn.cursor()
    lines: List[str] = ['-- [B15] frozen baseline snapshot (schema + seed/config rows)']
    entries = cur.execute(
        "SELECT type, name, tbl_name, sql FROM sqlite_master "
        "WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%' "
        # 视图必须先于触发器（存在 INSTEAD OF 触发器挂在视图上的表）；索引只依赖表。
        "ORDER BY CASE type WHEN 'table' THEN 0 WHEN 'view' THEN 1 "
        "WHEN 'index' THEN 2 WHEN 'trigger' THEN 3 ELSE 4 END, name"
    ).fetchall()
    for _type, _name, _tbl, sql in entries:
        lines.append(sql.rstrip(';') + ';')

    existing_tables = {
        r[0] for r in cur.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
    }
    # 升级前基线是「已发布库」的完整快照：必须保留全部表数据（总行数约 1 万，
    # 体积可接受），否则升级库会缺种子/目录数据，完备性检查直接 160 ERROR。
    # 比较时仍只对 SEED_TABLES / CONFIG_TABLES / schema_migrations 做逐行等价。
    for table in sorted(existing_tables):
        if table in CONTROL_TABLES and table != 'schema_migrations':
            continue
        cols = [r[1] for r in cur.execute('PRAGMA table_info("%s")' % table).fetchall()]
        if not cols:
            continue
        rows = cur.execute('SELECT * FROM "%s"' % table).fetchall()
        rows.sort(key=_sort_key_for_row)
        col_sql = ', '.join('"%s"' % c for c in cols)
        for row in rows:
            vals = ', '.join(_quote_value(v) for v in row)
            lines.append('INSERT INTO "%s" (%s) VALUES (%s);' % (table, col_sql, vals))
    return '\n'.join(lines) + '\n'


def write_snapshot(db_path: Path, out_gz: Path = BASELINE_SQL_GZ,
                   manifest_path: Path = BASELINE_MANIFEST,
                   manifest_extra: Optional[dict] = None) -> dict:
    conn = sqlite3.connect(str(db_path))
    try:
        sql_text = _dump_sql(conn)
        mig_rows = conn.execute(
            'SELECT migration_name FROM schema_migrations ORDER BY migration_name'
        ).fetchall() if _table_exists(conn, 'schema_migrations') else []
    finally:
        conn.close()
    out_gz = Path(out_gz)
    out_gz.parent.mkdir(parents=True, exist_ok=True)
    raw = sql_text.encode('utf-8')
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode='wb', mtime=0) as gz:
        gz.write(raw)
    data = buf.getvalue()
    out_gz.write_bytes(data)

    mig_names = [r[0] for r in mig_rows]
    manifest = {
        'baseline_id': 'equiv-' + datetime.now().strftime('%Y%m%d'),
        'created_at': datetime.now().isoformat(timespec='seconds'),
        'latest_migration': mig_names[-1] if mig_names else None,
        'migration_count': len(mig_names),
        'seed_tables': list(SEED_TABLES),
        'config_tables': list(CONFIG_TABLES),
        'control_tables': list(CONTROL_TABLES),
        'dump_scope': 'all_tables_rows_plus_schema',
        'sql_gz_sha256': hashlib.sha256(data).hexdigest(),
        'sql_plain_sha256': hashlib.sha256(raw).hexdigest(),
    }
    if manifest_extra:
        manifest.update(manifest_extra)
    manifest_path = Path(manifest_path)
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + '\n',
        encoding='utf-8',
    )
    return manifest


def load_snapshot(db_path: Path, snapshot_gz: Path = BASELINE_SQL_GZ) -> Path:
    snapshot_gz = Path(snapshot_gz)
    if not snapshot_gz.exists():
        raise FileNotFoundError(
            '基线快照不存在: %s（请先执行 python -m meta.tools.migration_equivalence --write-baseline）'
            % snapshot_gz
        )
    db_path = Path(db_path)
    if db_path.exists():
        db_path.unlink()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    sql_text = gzip.decompress(snapshot_gz.read_bytes()).decode('utf-8')
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(sql_text)
        conn.commit()
    finally:
        conn.close()
    return db_path


def _load_manifest(manifest_path: Path = BASELINE_MANIFEST) -> dict:
    p = Path(manifest_path)
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding='utf-8'))
    except Exception:
        return {}


# ------------------------------------------------------------------ schema structure

def _norm_sql(sql: Optional[str]) -> str:
    return ' '.join((sql or '').split())


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    return bool(row)


def _extract_checks(sql: Optional[str]) -> List[str]:
    if not sql:
        return []
    s = sql
    upper = s.upper()
    checks: List[str] = []
    idx = 0
    while True:
        pos = upper.find('CHECK', idx)
        if pos < 0:
            break
        j = pos + 5
        while j < len(s) and s[j].isspace():
            j += 1
        if j >= len(s) or s[j] != '(':
            idx = pos + 5
            continue
        depth = 0
        k = j
        while k < len(s):
            ch = s[k]
            if ch == '(':
                depth += 1
            elif ch == ')':
                depth -= 1
                if depth == 0:
                    break
            k += 1
        body = s[j + 1:k]
        checks.append(_normalize_check_body(body))
        idx = k + 1
    return sorted(checks)


def _normalize_check_body(body: str) -> str:
    """CHECK 表达式归一：折叠空白 + 小写 + 排序 IN 值列表。

    迁移会重建表并重写 CHECK（如 v308 用 set 拼接值域），同一值域在不同
    进程里的字面顺序会随 hash 种子变化；归一后只比较值域语义。
    """
    normalized = ' '.join(body.split()).lower()

    def _sorted_in(match):
        items = [item.strip() for item in match.group(1).split(',') if item.strip()]
        return 'in (' + ', '.join(sorted(items)) + ')'

    return _IN_CLAUSE_RE.sub(_sorted_in, normalized)


def _index_signature(conn: sqlite3.Connection, table: str) -> Dict[str, dict]:
    sig: Dict[str, dict] = {}
    for row in conn.execute('PRAGMA index_list("%s")' % table).fetchall():
        # seq, name, unique, origin, partial
        name, unique, origin = row[1], int(row[2]), row[3] if len(row) > 3 else 'c'
        cols = [r[2] for r in conn.execute('PRAGMA index_info("%s")' % name).fetchall()]
        cols = tuple(c for c in cols if c is not None)
        if origin == 'c':
            key = 'idx:' + name
            sig[key] = {'unique': unique, 'cols': cols, 'partial': int(row[4]) if len(row) > 4 else 0}
        else:
            key = 'auto:%s:%s' % (origin, ','.join(cols))
            sig[key] = {'unique': unique, 'cols': cols, 'partial': 0}
    return sig


def _table_signature(conn: sqlite3.Connection, table: str) -> dict:
    cols: Dict[str, tuple] = {}
    for r in conn.execute('PRAGMA table_info("%s")' % table).fetchall():
        # cid, name, type, notnull, dflt_value, pk
        cols[r[1]] = (
            (r[2] or '').strip().upper(),
            int(r[3] or 0),
            _norm_sql(str(r[4])) if r[4] is not None else None,
            int(r[5] or 0),
        )
    fks = sorted(
        (str(r[2]), str(r[3]), str(r[4] or ''), str(r[5] or ''), str(r[6] or ''))
        for r in conn.execute('PRAGMA foreign_key_list("%s")' % table).fetchall()
    )
    sql = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    table_sql = sql[0] if sql else ''
    return {
        'columns': cols,
        'checks': _extract_checks(table_sql),
        'foreign_keys': fks,
        'indexes': _index_signature(conn, table),
    }


def schema_signature(conn: sqlite3.Connection) -> dict:
    tables = [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' "
        "AND name NOT LIKE 'sqlite_%' ORDER BY name"
    ).fetchall()]
    views = {
        r[0]: _norm_sql(r[1]) for r in conn.execute(
            "SELECT name, sql FROM sqlite_master WHERE type='view' ORDER BY name"
        ).fetchall()
    }
    triggers = {
        r[0]: _norm_sql(r[1]) for r in conn.execute(
            "SELECT name, sql FROM sqlite_master WHERE type='trigger' ORDER BY name"
        ).fetchall()
    }
    return {
        'tables': {t: _table_signature(conn, t) for t in tables},
        'views': views,
        'triggers': triggers,
    }


def _row_canonical(row: Sequence) -> str:
    def conv(v):
        if isinstance(v, bytes):
            return {'$blob': v.hex()}
        return v
    return json.dumps([conv(v) for v in row], ensure_ascii=False, sort_keys=True, default=str)


def _table_rows(conn: sqlite3.Connection, table: str) -> Tuple[List[str], List[str]]:
    """读取表的语义列与规范化行集合（排除构建期时间戳列）。"""
    cols = [r[1] for r in conn.execute('PRAGMA table_info("%s")' % table).fetchall()]
    if not cols:
        return [], []
    semantic_cols = [c for c in cols if c not in VOLATILE_ROW_COLUMNS]
    if not semantic_cols:
        return [], []
    select_sql = 'SELECT %s FROM "%s"' % (
        ', '.join('"%s"' % c for c in semantic_cols), table)
    rows = conn.execute(select_sql).fetchall()
    return semantic_cols, sorted(_row_canonical(r) for r in rows)


# ------------------------------------------------------------------ compare

def _diff_schema(fresh: dict, upgrade: dict) -> List[dict]:
    diffs: List[dict] = []
    ft, ut = fresh['tables'], upgrade['tables']
    for t in sorted(set(ft) - set(ut)):
        diffs.append({'kind': 'schema', 'target': 'table:%s' % t,
                      'detail': 'fresh 有表，upgrade 缺表'})
    for t in sorted(set(ut) - set(ft)):
        diffs.append({'kind': 'schema', 'target': 'table:%s' % t,
                      'detail': 'upgrade 有表，fresh 缺表'})
    for t in sorted(set(ft) & set(ut)):
        fs, us = ft[t], ut[t]
        fcols, ucols = fs['columns'], us['columns']
        for c in sorted(set(fcols) - set(ucols)):
            diffs.append({'kind': 'schema', 'target': 'column:%s.%s' % (t, c),
                          'detail': 'fresh 有列，upgrade 缺列', 'fresh': str(fcols[c])})
        for c in sorted(set(ucols) - set(fcols)):
            diffs.append({'kind': 'schema', 'target': 'column:%s.%s' % (t, c),
                          'detail': 'upgrade 有列，fresh 缺列', 'upgrade': str(ucols[c])})
        for c in sorted(set(fcols) & set(ucols)):
            if fcols[c] != ucols[c]:
                diffs.append({'kind': 'schema', 'target': 'column:%s.%s' % (t, c),
                              'detail': '列定义不一致',
                              'fresh': str(fcols[c]), 'upgrade': str(ucols[c])})
        if fs['checks'] != us['checks']:
            diffs.append({'kind': 'schema', 'target': 'checks:%s' % t,
                          'detail': 'CHECK 约束不一致',
                          'fresh': fs['checks'], 'upgrade': us['checks']})
        if fs['foreign_keys'] != us['foreign_keys']:
            diffs.append({'kind': 'schema', 'target': 'foreign_keys:%s' % t,
                          'detail': '外键不一致',
                          'fresh': fs['foreign_keys'], 'upgrade': us['foreign_keys']})
        fi, ui = fs['indexes'], us['indexes']
        for k in sorted(set(fi) | set(ui)):
            if fi.get(k) != ui.get(k):
                diffs.append({'kind': 'schema', 'target': 'index:%s.%s' % (t, k),
                              'detail': '索引不一致',
                              'fresh': fi.get(k), 'upgrade': ui.get(k)})
    for name in sorted(set(fresh['views']) | set(upgrade['views'])):
        if fresh['views'].get(name) != upgrade['views'].get(name):
            diffs.append({'kind': 'schema', 'target': 'view:%s' % name,
                          'detail': '视图定义不一致',
                          'fresh': fresh['views'].get(name),
                          'upgrade': upgrade['views'].get(name)})
    for name in sorted(set(fresh['triggers']) | set(upgrade['triggers'])):
        if fresh['triggers'].get(name) != upgrade['triggers'].get(name):
            diffs.append({'kind': 'schema', 'target': 'trigger:%s' % name,
                          'detail': '触发器定义不一致',
                          'fresh': fresh['triggers'].get(name),
                          'upgrade': upgrade['triggers'].get(name)})
    return diffs


def _diff_table_rows(conn_f, conn_u, tables: Iterable[str], kind: str) -> List[dict]:
    diffs: List[dict] = []
    for table in tables:
        in_f = _table_exists(conn_f, table)
        in_u = _table_exists(conn_u, table)
        if not in_f and not in_u:
            continue
        if not in_f or not in_u:
            diffs.append({'kind': kind, 'target': '%s:%s' % (kind, table),
                          'detail': '表仅存在于 %s' % ('fresh' if in_f else 'upgrade')})
            continue
        fcols, frows = _table_rows(conn_f, table)
        ucols, urows = _table_rows(conn_u, table)
        if fcols != ucols:
            # schema 差异已覆盖列差异，这里按列名交集比较
            common = sorted(set(fcols) & set(ucols))
            if not common:
                continue
            def rows_for(conn):
                select_cols = ', '.join('"%s"' % c for c in common)
                return sorted(
                    json.dumps(
                        [{'$blob': v.hex()} if isinstance(v, bytes) else v for v in r],
                        ensure_ascii=False, default=str)
                    for r in conn.execute(
                        'SELECT %s FROM "%s"' % (select_cols, table)).fetchall()
                )
            fset = set(rows_for(conn_f))
            uset = set(rows_for(conn_u))
        else:
            fset, uset = set(frows), set(urows)
        if fset == uset:
            continue
        only_f = sorted(fset - uset)
        only_u = sorted(uset - fset)
        diffs.append({
            'kind': kind,
            'target': '%s:%s' % (kind, table),
            'detail': '行不一致：fresh 独有 %d 行，upgrade 独有 %d 行' % (len(only_f), len(only_u)),
            'fresh_only': len(only_f),
            'upgrade_only': len(only_u),
            'sample_fresh_only': only_f[:3],
            'sample_upgrade_only': only_u[:3],
        })
    return diffs


def _diff_migrations(conn_f, conn_u) -> List[dict]:
    def names(conn):
        if not _table_exists(conn, 'schema_migrations'):
            return set()
        return {r[0] for r in conn.execute('SELECT migration_name FROM schema_migrations').fetchall()}
    fs, us = names(conn_f), names(conn_u)
    if fs == us:
        return []
    return [{
        'kind': 'migrations',
        'target': 'migrations:schema_migrations',
        'detail': '已执行迁移集合不一致：fresh 独有 %d，upgrade 独有 %d' % (len(fs - us), len(us - fs)),
        'fresh_only': sorted(fs - us)[:10],
        'upgrade_only': sorted(us - fs)[:10],
    }]


def load_allowlist(path: Path = ALLOWLIST_FILE) -> dict:
    p = Path(path)
    if not p.exists():
        return {'ceiling': 0, 'entries': []}
    data = json.loads(p.read_text(encoding='utf-8'))
    data.setdefault('entries', [])
    data.setdefault('ceiling', len(data['entries']))
    return data


def _match_allow(entry: dict, diff: dict) -> bool:
    if entry.get('kind') != diff.get('kind'):
        return False
    return fnmatch.fnmatch(diff.get('target', ''), str(entry.get('target', '')))


def compare_databases(fresh_path: Path, upgrade_path: Path,
                      allowlist_path: Path = ALLOWLIST_FILE,
                      today: Optional[date] = None) -> dict:
    today = today or date.today()
    conn_f = sqlite3.connect(str(fresh_path))
    conn_u = sqlite3.connect(str(upgrade_path))
    try:
        sf = schema_signature(conn_f)
        su = schema_signature(conn_u)
        diffs = _diff_schema(sf, su)
        diffs.extend(_diff_table_rows(conn_f, conn_u, SEED_TABLES, 'seed'))
        diffs.extend(_diff_table_rows(conn_f, conn_u, CONFIG_TABLES, 'config'))
        diffs.extend(_diff_migrations(conn_f, conn_u))
    finally:
        conn_f.close()
        conn_u.close()

    allow_data = load_allowlist(allowlist_path)
    entries = list(allow_data.get('entries', []))
    valid_entries: List[dict] = []
    warnings: List[str] = []
    for entry in entries:
        if not str(entry.get('owner') or '').strip():
            warnings.append('豁免条目 %s 缺少 owner，已忽略' % entry.get('id'))
            continue
        expires = str(entry.get('expires') or '')
        try:
            exp_date = datetime.strptime(expires, '%Y-%m-%d').date()
        except ValueError:
            warnings.append('豁免条目 %s 到期日格式非法: %r' % (entry.get('id'), expires))
            exp_date = date.min
        if exp_date < today:
            warnings.append('豁免条目 %s 已于 %s 过期' % (entry.get('id'), expires))
        else:
            valid_entries.append(entry)

    # 只减不增（ceiling 棘轮）
    ceiling = int(allow_data.get('ceiling', len(entries)) or 0)
    if len(entries) > ceiling:
        diffs.append({
            'kind': 'allowlist',
            'target': 'allowlist:ceiling',
            'detail': '豁免条目数 %d 超过登记上限 %d（只减不增）' % (len(entries), ceiling),
        })

    kept: List[dict] = []
    allowed: List[dict] = []
    for d in diffs:
        matched = None
        for entry in valid_entries:
            if _match_allow(entry, d):
                matched = entry
                break
        if matched is None:
            kept.append(d)
        else:
            allowed.append({'diff': d, 'entry_id': matched.get('id'),
                            'owner': matched.get('owner'),
                            'expires': matched.get('expires')})
    used_ids = {a['entry_id'] for a in allowed}
    stale = [e.get('id') for e in valid_entries if e.get('id') not in used_ids]
    if stale:
        warnings.append('存在未命中的有效豁免条目（建议清理）: %s' % ', '.join(str(x) for x in stale))

    counts = {
        'schema': sum(1 for d in kept if d['kind'] == 'schema'),
        'seed': sum(1 for d in kept if d['kind'] == 'seed'),
        'config': sum(1 for d in kept if d['kind'] == 'config'),
        'migrations': sum(1 for d in kept if d['kind'] == 'migrations'),
        'allowlist': sum(1 for d in kept if d['kind'] == 'allowlist'),
    }
    return {
        'ok': not kept,
        'diffs': kept,
        'allowed': allowed,
        'warnings': warnings,
        'counts': counts,
    }


# ------------------------------------------------------------------ workspace

def _disconnect_ds(ds) -> None:
    try:
        ds.disconnect()
    except Exception:
        pass
    try:
        getattr(ds, 'close', lambda: None)()
    except Exception:
        pass


@contextlib.contextmanager
def equivalence_workspace(use_cache: bool = True,
                          tracked_only: bool = True,
                          snapshot_gz: Path = BASELINE_SQL_GZ):
    """构建 fresh / upgrade 两份临时库，退出后清理。"""
    from meta.core.datasource import get_data_source
    from meta.core.migration_runner import run_all_migrations

    tmp_root = Path(tempfile.mkdtemp(prefix='mig_equiv_'))
    fresh = tmp_root / 'fresh.db'
    upgrade = tmp_root / 'upgrade.db'
    try:
        from meta.core.schema_generator import sync_schema_from_meta

        mig_dir = prepare_tracked_migrations_dir(tmp_root)
        _prepare_fresh_db(fresh, mig_dir, use_cache=use_cache, tracked_only=tracked_only)

        load_snapshot(upgrade, snapshot_gz=snapshot_gz)
        ds = get_data_source('sqlite', database=str(upgrade))
        try:
            run_all_migrations(ds, migrations_dir=str(mig_dir))
            # 与生产 create_app() 启动后的 guarded_sync_schema 对齐：升级路径同样会做一次
            # 声明式 schema 同步（补齐 YAML 标准索引/缺失列，清理过时唯一索引）。
            sync_schema_from_meta(ds, _meta_objects(tracked_only=tracked_only))
        finally:
            _disconnect_ds(ds)
            _evict_cached_datasource(upgrade)
        yield fresh, upgrade
    finally:
        keep_dir = os.environ.get('MIGRATION_EQUIVALENCE_KEEP_DIR')
        if keep_dir:
            target = Path(keep_dir)
            target.mkdir(parents=True, exist_ok=True)
            for src in (fresh, upgrade):
                if src.exists():
                    shutil.copy2(str(src), str(target / src.name))
        shutil.rmtree(str(tmp_root), ignore_errors=True)


def _write_baseline(force: bool = False, tracked_only: bool = True) -> dict:
    if BASELINE_SQL_GZ.exists() and not force:
        raise SystemExit('基线已存在: %s（如需重建请加 --force）' % BASELINE_SQL_GZ)
    tmp_root = Path(tempfile.mkdtemp(prefix='mig_baseline_'))
    try:
        mig_dir = prepare_tracked_migrations_dir(tmp_root)
        fresh = tmp_root / 'fresh.db'
        _prepare_fresh_db(fresh, mig_dir, use_cache=True, tracked_only=tracked_only)
        extra = {'tracked_only': tracked_only}
        manifest = write_snapshot(fresh, manifest_extra=extra)
        return manifest
    finally:
        shutil.rmtree(str(tmp_root), ignore_errors=True)


# ------------------------------------------------------------------ CLI

def _print_human(result: dict, manifest: dict, fresh_path: Optional[Path] = None) -> None:
    print('=== 迁移等价门禁 (fresh vs upgrade) ===')
    if manifest:
        print('基线: %s  latest_migration=%s  migrations=%s' % (
            manifest.get('baseline_id'), manifest.get('latest_migration'),
            manifest.get('migration_count')))
    if fresh_path:
        print('fresh: %s' % fresh_path)
    print('结果: %s' % ('OK (0 差异)' if result['ok'] else 'FAIL (差异 %d)' % len(result['diffs'])))
    if result.get('allowed'):
        print('已登记豁免: %d' % len(result['allowed']))
    if result['diffs']:
        print('--- 差异 ---')
        for d in result['diffs']:
            print('  [%s] %s: %s' % (d.get('kind'), d.get('target'), d.get('detail')))
    for w in result.get('warnings', []):
        print('  ! %s' % w)


def _cli_main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='升级安全：fresh vs upgrade 等价门禁')
    parser.add_argument('--check', action='store_true', help='执行等价校验（有差异退出 1）')
    parser.add_argument('--write-baseline', action='store_true',
                        help='用当前全新初始化结果重建基线快照（发布时显式执行）')
    parser.add_argument('--force', action='store_true', help='覆盖已存在的基线快照')
    parser.add_argument('--db-fresh', default=None, help='直接指定 fresh 库路径（跳过构建）')
    parser.add_argument('--db-upgrade', default=None, help='直接指定 upgrade 库路径（跳过构建）')
    parser.add_argument('--snapshot', default=str(BASELINE_SQL_GZ), help='基线快照路径')
    parser.add_argument('--allowlist', default=str(ALLOWLIST_FILE), help='豁免登记路径')
    parser.add_argument('--no-cache', action='store_true', help='禁用 fresh 构建缓存')
    parser.add_argument('--include-untracked', action='store_true',
                        help='包含未跟踪 YAML/迁移（默认只用 tracked 文件，隔离并行 WIP）')
    parser.add_argument('--json', action='store_true', help='JSON 输出')
    args = parser.parse_args(argv)

    if args.write_baseline:
        manifest = _write_baseline(force=args.force,
                                   tracked_only=not args.include_untracked)
        if args.json:
            print(json.dumps(manifest, ensure_ascii=False, indent=2))
        else:
            print('基线快照已写入: %s' % BASELINE_SQL_GZ)
            print(json.dumps(manifest, ensure_ascii=False, indent=2))
        return 0

    if not args.check:
        parser.print_help()
        return 0

    tracked_only = not args.include_untracked
    manifest = _load_manifest()
    if args.db_fresh and args.db_upgrade:
        result = compare_databases(Path(args.db_fresh), Path(args.db_upgrade),
                                   allowlist_path=Path(args.allowlist))
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
        else:
            _print_human(result, manifest, Path(args.db_fresh))
        return 0 if result['ok'] else 1

    if not Path(args.snapshot).exists():
        print('! 基线快照不存在: %s；请先执行 --write-baseline' % args.snapshot)
        return 2
    with equivalence_workspace(use_cache=not args.no_cache,
                               tracked_only=tracked_only,
                               snapshot_gz=Path(args.snapshot)) as (fresh, upgrade):
        result = compare_databases(fresh, upgrade, allowlist_path=Path(args.allowlist))
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
        else:
            _print_human(result, manifest, fresh)
    return 0 if result['ok'] else 1


if __name__ == '__main__':
    sys.exit(_cli_main())
